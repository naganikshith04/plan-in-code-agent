"""T5: baseline loop and arm fairness."""

from pica.baseline import ModelOwnedLoop
from pica.config import ArmConfig
from pica.eval.checkers import check
from pica.eval.tasks import load_tasks
from pica.executor import CodeOwnedExecutor
from pica.ollama_client import ChatResult, FakeClient, tool_call
from pica.recorder import Recorder
from pica.tools import ToolContext


def call(name, **args):
    return ChatResult(tool_calls=[tool_call(name, args)])


def run(loop, seed=None):
    with ToolContext(seed) as ctx:
        outcome = loop.run("do the thing", ctx)
        return outcome, ctx.snapshot()


def test_clean_three_call_task(make_loop):
    loop, rec, _ = make_loop([
        call("kv_set", key="a", value="1"), call("kv_get", key="a"), call("calc", expression="1 + 1"),
        ChatResult(content="ANSWER: 2"),
    ])
    outcome, state = run(loop)
    assert outcome.status == "ok" and outcome.answer == "2" and outcome.steps == 3
    assert state["kv"] == {"a": "1"} and outcome.failures == []
    assert [e["type"] for e in rec.events][0] == "run_started" and rec.events[-1]["type"] == "run_done"


def test_hallucinated_tool_name_is_classified(make_loop):
    loop, _, _ = make_loop([call("teleport", where="moon"), ChatResult(content="REFUSE: no such tool")])
    outcome, _ = run(loop)
    assert [f["kind"] for f in outcome.failures] == ["wrong_tool"]
    assert outcome.answer == "REFUSE" and outcome.status == "ok"


def test_invalid_json_and_schema_violations_are_classified(make_loop):
    loop, _, _ = make_loop([
        ChatResult(tool_calls=[tool_call("calc", "{broken")]),
        call("calc"),
        call("calc", expression="2 + 2"),
        ChatResult(content="ANSWER: 4"),
    ])
    outcome, _ = run(loop)
    assert [f["kind"] for f in outcome.failures] == ["invalid_json", "schema_violation"]
    assert outcome.status == "ok" and outcome.retries == 2


def test_repeated_call_loop_is_interrupted(make_loop):
    loop, _, client = make_loop([call("read_file", path="a.txt")] * 5)
    outcome, _ = run(loop, {"files": {"a.txt": "x"}})
    assert outcome.status == "failed" and outcome.failures[-1]["kind"] == "loop"
    assert len(client.script) == 2  # stopped at the third identical call


def test_budget_exhaustion_terminates(make_loop):
    loop, _, client = make_loop([call("calc", expression=f"1 + {i}") for i in range(13)])
    outcome, _ = run(loop)
    assert outcome.status == "failed" and outcome.steps == 12
    assert outcome.failures[-1]["kind"] == "exhausted_retries"
    assert len(client.script) == 1


def test_consecutive_bad_calls_end_the_run(make_loop):
    loop, _, _ = make_loop([call("teleport")] * 5)
    outcome, _ = run(loop)
    assert outcome.status == "failed" and len(outcome.failures) == 3


def test_false_success_claim_is_caught_by_the_checker(make_loop):
    task = next(t for t in load_tasks() if t["id"] == "t22")
    loop, _, _ = make_loop([ChatResult(content="ANSWER: 42")])
    with ToolContext(task["sandbox_seed"]) as ctx:
        outcome = loop.run(task["text"], ctx)
        verdict = check(task, ctx.snapshot(), outcome.answer)
    assert outcome.status == "ok" and not verdict.ok  # claimed the value, never stored it


def test_arms_are_built_from_identical_limits_and_tool_descriptions(store, registry):
    cfg = ArmConfig(temperature=0.7, seed=5)
    rec_a = Recorder(store, store.create_run("t", "model", "m", "d", 0.7, 5))
    rec_b = Recorder(store, store.create_run("t", "code", "m", "d", 0.7, 5))
    loop = ModelOwnedLoop(FakeClient(), registry, cfg, rec_a)
    code = CodeOwnedExecutor(FakeClient(), registry, cfg, rec_b)
    assert loop.describe() == code.describe()
    assert loop.cfg == code.cfg
    for key in ("num_ctx", "retry_cap", "loop_threshold", "max_steps", "max_tokens", "system_prompt_chars"):
        assert loop.describe()["limits"][key] == code.describe()["limits"][key]
    assert code.max_attempts == cfg.retry_cap


def test_both_arms_emit_the_same_event_schema(make_exec, make_loop):
    executor, rec_code, _ = make_exec([{"key": "a", "value": "1"}])
    with ToolContext() as ctx:
        from pica.planner import Plan, Step, Unbound

        executor.run("t", Plan(steps=[Step(id="s1", tool="kv_set", inputs={"key": Unbound(), "value": Unbound()})]), ctx)
    loop, rec_model, _ = make_loop([call("kv_set", key="a", value="1"), ChatResult(content="ANSWER: 1")])
    run(loop)
    shared = {"run_started", "step_started", "attempt", "step_done", "run_done"}
    assert shared <= {e["type"] for e in rec_code.events} and shared <= {e["type"] for e in rec_model.events}
    key_set = lambda evs, t: set(next(e for e in evs if e["type"] == t))  # noqa: E731
    for t in shared:
        assert key_set(rec_code.events, t) == key_set(rec_model.events, t)
