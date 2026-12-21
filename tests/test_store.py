"""T6: SQLite run log and replay."""

import threading

from pica.planner import Plan, Step, Unbound
from pica.recorder import Recorder
from pica.store import Store
from pica.tools import ToolContext


def test_running_row_exists_mid_step_and_final_row_matches(store):
    run_id = store.create_run("t", "code", "m", "d", 0.0, 0)
    rec = Recorder(store, run_id)
    rec.step_started("s1", 0, "calc", {})
    assert store.list_steps(run_id)[0]["status"] == "running"
    rec.attempt("s1", 1, 3, "{}", {"expression": "1+1"}, None, {"value": 2}, 1.5)
    rec.step_done("s1", "calc", 1, {"expression": "1+1"}, {"value": 2})
    step = store.list_steps(run_id)[0]
    assert (step["status"], step["attempts"], step["tool"]) == ("done", 1, "calc")
    call = store.list_tool_calls(run_id)[0]
    assert call["attempt"] == 1 and call["latency_ms"] == 1.5 and '"value": 2' in call["result"]


def test_failures_and_validation_errors_persist(store, make_exec):
    executor, rec, _ = make_exec(['{"key": "a"}', '{"key": "a", "value": "1"}'])
    plan = Plan(steps=[Step(id="s1", tool="kv_set", inputs={"key": Unbound(), "value": Unbound()})])
    with ToolContext() as ctx:
        executor.run("t", plan, ctx)
    calls = store.list_tool_calls(rec.run_id)
    assert len(calls) == 2 and "value" in calls[0]["validation_error"] and calls[1]["validation_error"] is None
    assert [f["kind"] for f in store.list_failures(rec.run_id)] == ["schema_violation"]


def test_replay_equals_live_stream(store, make_exec):
    executor, rec, _ = make_exec(['{"key": "a"}', '{"key": "a", "value": "1"}'])
    live = []
    rec.listeners.append(live.append)
    plan = Plan(steps=[Step(id="s1", tool="kv_set", inputs={"key": Unbound(), "value": Unbound()})])
    with ToolContext() as ctx:
        executor.run("t", plan, ctx)
    assert live and list(store.replay(rec.run_id)) == live == rec.events


def test_crash_leaves_running_rows_and_sweep_marks_them(store):
    run_id = store.create_run("t", "code", "m", "d", 0.0, 0)
    Recorder(store, run_id).step_started("s1", 0, "calc", {})
    assert store.list_steps(run_id)[0]["status"] == "running"
    assert store.mark_crashed(stale_after_s=3600) == 0  # not stale yet
    assert store.mark_crashed(0.0) == 1
    assert store.list_steps(run_id)[0]["status"] == "crashed"
    assert store.get_run(run_id)["status"] == "crashed"


def test_concurrent_writers_both_persist(tmp_path):
    shared = Store(tmp_path / "c.sqlite3")
    ids = [shared.create_run("t", "code", "m", "d", 0.0, i) for i in range(2)]

    def work(run_id):
        rec = Recorder(shared, run_id)
        for i in range(40):
            rec.emit("tick", n=i)
        shared.close()

    threads = [threading.Thread(target=work, args=(i,)) for i in ids]
    [t.start() for t in threads]
    [t.join() for t in threads]
    for run_id in ids:
        assert [e["n"] for e in shared.replay(run_id)] == list(range(40))
