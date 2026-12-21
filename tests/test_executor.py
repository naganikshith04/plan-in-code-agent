"""T4: executor — retries, repair prompts, loop detection, failure classes, ablations."""

from pica.ollama_client import ScriptExhausted
from pica.planner import Plan, Step, Unbound
from pica.tools import ToolContext


def kv_plan():
    return Plan(steps=[Step(id="s1", tool="kv_set", inputs={"key": Unbound(), "value": Unbound()})])


def run(executor, plan, seed=None):
    with ToolContext(seed) as ctx:
        outcome = executor.run("store a value", plan, ctx)
        return outcome, ctx.snapshot()


def test_success_on_third_attempt_after_two_bad_outputs(make_exec):
    executor, rec, client = make_exec(["not json at all", '{"key": "a"}', '{"key": "a", "value": "1"}'])
    outcome, state = run(executor, kv_plan())
    assert outcome.status == "ok" and state["kv"] == {"a": "1"}
    done = [e for e in rec.events if e["type"] == "step_done"][0]
    assert done["attempts"] == 3
    assert [f["kind"] for f in outcome.failures] == ["invalid_json", "schema_violation"]


def test_exhausted_retries_fail_the_step_with_classification(make_exec):
    executor, rec, _ = make_exec(['{"key": "a"}'] * 3)
    outcome, state = run(executor, kv_plan())
    assert outcome.status == "failed" and state["kv"] == {}
    assert [f["kind"] for f in outcome.failures] == ["schema_violation", "schema_violation", "exhausted_retries"]
    assert outcome.failures[-1]["underlying"] == "schema_violation"
    assert [e for e in rec.events if e["type"] == "step_failed"][0]["kind"] == "exhausted_retries"


def test_fenced_json_and_trailing_prose_are_repaired(make_exec):
    executor, _, _ = make_exec(['```json\n{"key": "a", "value": "1"}\n```'])
    assert run(executor, kv_plan())[0].status == "ok"
    executor, _, _ = make_exec(['{"key": "b", "value": "2"} Hope that helps!'])
    outcome, state = run(executor, kv_plan())
    assert outcome.status == "ok" and state["kv"] == {"b": "2"}


def test_retry_prompt_names_the_failing_field(make_exec):
    executor, _, client = make_exec(['{"key": "a"}', '{"key": "a", "value": "1"}'])
    run(executor, kv_plan())
    retry_prompt = client.calls[1]["messages"][-1]["content"]
    assert "`value`" in retry_prompt and "required" in retry_prompt


def test_loop_is_interrupted_on_third_identical_call(make_exec):
    plan = Plan(steps=[Step(id=f"s{i}", tool="read_file", inputs={"path": "a.txt"}) for i in (1, 2, 3)])
    executor, rec, _ = make_exec([])
    outcome, _ = run(executor, plan, {"files": {"a.txt": "x"}})
    assert outcome.status == "failed" and outcome.failures[-1]["kind"] == "loop"
    assert len([e for e in rec.events if e["type"] == "step_done"]) == 2


def test_failure_kinds_classified(make_exec):
    ex, _, _ = make_exec(["nope"], retries=0)
    assert run(ex, kv_plan())[0].failures[0]["kind"] == "invalid_json"
    ex, _, _ = make_exec(['{"key": "a"}'], retries=0)
    assert run(ex, kv_plan())[0].failures[0]["kind"] == "schema_violation"
    ex, _, _ = make_exec([])
    missing = Plan(steps=[Step(id="s1", tool="read_file", inputs={"path": "ghost.txt"})])
    assert run(ex, missing)[0].failures[0]["kind"] == "tool_error"
    ex, _, _ = make_exec([])
    bogus = Plan(steps=[Step(id="s1", tool="teleport", inputs={})])
    assert run(ex, bogus)[0].failures[0]["kind"] == "wrong_tool"


def test_retries_zero_means_a_single_attempt(make_exec):
    executor, _, client = make_exec(["bad", '{"key": "a", "value": "1"}'], retries=0)
    outcome, _ = run(executor, kv_plan())
    assert outcome.status == "failed" and len(client.calls) == 1


def test_validate_false_skips_schema_and_coercion(make_exec):
    on, _, _ = make_exec(['{"key": "a", "value": 5}'])
    _, state = run(on, kv_plan())
    assert state["kv"] == {"a": "5"}  # coerced (and logged)
    off, _, _ = make_exec(['{"key": "a", "value": 5}'], validate=False)
    _, state = run(off, kv_plan())
    assert state["kv"] == {"a": 5}  # passed straight through


def test_coercion_logged_in_attempt_event(make_exec):
    executor, rec, _ = make_exec(['{"key": "a", "value": 5}'])
    run(executor, kv_plan())
    attempt = [e for e in rec.events if e["type"] == "attempt"][0]
    assert attempt["coercions"][0]["path"] == "value"


def test_refuse_plan_makes_no_calls(make_exec):
    from pica.planner import plan_for

    executor, rec, client = make_exec([])
    outcome, state = run(executor, plan_for("Tell me a joke."))
    assert outcome.answer == "REFUSE" and client.calls == [] and state == {"files": {}, "kv": {}}


def test_exhausted_script_surfaces_as_clear_error(make_exec):
    import pytest

    executor, _, _ = make_exec([])
    with pytest.raises(ScriptExhausted):
        run(executor, kv_plan())
