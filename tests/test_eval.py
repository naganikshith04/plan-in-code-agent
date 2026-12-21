"""T9: statistics, aggregation, the offline --fake pipeline, abort conditions."""

import json
import shutil

import pytest

from pica.eval import aggregate as agg
from pica.eval import run as ev
from pica.eval.report import render
from pica.eval.stats import intervals_overlap, majority, mcnemar_exact, pass_k, wilson
from pica.eval.tasks import TASKS_PATH, TaskHashError, load_tasks
from pica.ollama_client import FakeClient
from pica.store import Store


def test_wilson_known_value():
    lo, hi = wilson(21, 30)
    assert lo == pytest.approx(0.5212, abs=1e-3) and hi == pytest.approx(0.8333, abs=1e-3)
    assert wilson(0, 0) == (0.0, 1.0)
    lo, hi = wilson(30, 30)
    assert hi == pytest.approx(1.0) and lo == pytest.approx(0.8865, abs=1e-3)


def test_mcnemar_exact_hand_computed():
    assert mcnemar_exact(5, 1) == pytest.approx(0.21875)  # 2 * (1 + 6) / 64
    assert mcnemar_exact(8, 0) == pytest.approx(2 / 256)
    assert mcnemar_exact(3, 3) == 1.0
    assert mcnemar_exact(0, 0) == 1.0  # zero discordant pairs


def test_pass_k_majority_and_overlap():
    assert pass_k([True] * 5, 5) and not pass_k([True] * 4, 5) and not pass_k([True, True, True, True, False], 5)
    assert majority([True, True, False]) is True and majority([True, False]) is False and majority([]) is None
    assert intervals_overlap((0.1, 0.5), (0.4, 0.9)) and not intervals_overlap((0.1, 0.3), (0.4, 0.9))


def rec(task, arm, success, kinds=(), status="ok", temp=0.7, rep=0):
    return {"task_id": task, "arm": arm, "temp": temp, "seed": rep, "rep": rep, "status": status,
            "success": None if status != "ok" else success, "kinds": list(kinds), "attempts": 2, "retries": 0,
            "steps": 2, "latency_ms": 10.0}


def test_summary_counts_and_attribution_sum():
    tasks = [{"id": "t1", "split": "dev"}, {"id": "t2", "split": "dev"}]
    records = [rec("t1", "A", True, rep=i) for i in range(5)]
    records += [rec("t2", "A", True, rep=0), rec("t2", "A", True, rep=1)]
    records += [rec("t2", "A", False, ["wrong_value"], rep=2), rec("t2", "A", False, ["loop", "tool_error"], rep=3)]
    records += [rec("t2", "A", None, status="crashed", rep=4)]
    s = agg.summarize(records, "A", tasks, 0.7, 5)
    assert s["task_success"]["k"] == 1 and s["task_success"]["n"] == 2
    assert s["pass_k"] == {"k": 1, "n": 1, "required_runs": 5}  # t2 had a crashed run, excluded from pass^5
    assert s["excluded_runs"] == 1 and s["valid_runs"] == 9
    assert s["errors"]["wrong_value"] == 1 and s["errors"]["loop"] == 1 and s["errors"]["tool_error"] == 1
    assert sum(s["errors"].values()) == s["error_total"] == 3


def test_crashed_tasks_are_excluded_and_flagged():
    tasks = [{"id": "t1", "split": "dev"}, {"id": "t2", "split": "dev"}]
    records = [rec("t1", "A", True), rec("t2", "A", None, status="crashed"),
               rec("t1", "B", True), rec("t2", "B", True)]
    out = agg.aggregate(records, tasks, ["A", "B"], 0.7, 1)
    assert out["per_task"]["A"]["t2"]["outcome"] == "excluded"
    assert out["summaries"]["A"]["all"]["n_excluded_tasks"] == 1
    assert out["summaries"]["A"]["all"]["task_success"]["n"] == 1  # not silently a zero
    comp = out["comparisons"]["all"]
    assert comp == [] or comp[0]["n_paired"] == 1  # only B_vs_* pairs exist; none here without C/D


def test_comparison_uses_paired_majority():
    tasks = [{"id": f"t{i}", "split": "dev"} for i in range(8)]
    records = []
    for i in range(8):
        records.append(rec(f"t{i}", "B", True))
        records.append(rec(f"t{i}", "A", i < 2))  # B wins 6 pairs, A wins none
    out = agg.aggregate(records, tasks, ["A", "B", "C", "D"][:2], 0.7, 1)
    comp = agg.compare(out["per_task"], "B", "A", {t["id"] for t in tasks})
    assert (comp["x_only"], comp["y_only"], comp["n_paired"]) == (6, 0, 8)
    assert comp["p_value"] == pytest.approx(mcnemar_exact(6, 0)) and comp["effect_points"] == pytest.approx(75.0)


def test_fake_pipeline_end_to_end(tmp_path):
    path = ev.main(["--fake", "--out", str(tmp_path), "--runs", "2"])
    results = json.loads(path.read_text(encoding="utf-8"))
    assert results["fake"] is True and results["task_hash"]
    assert (tmp_path / "latest.json").exists()
    assert set(results["arms"]) == {"A", "B", "C", "D"}
    assert all(m["digest"] for m in results["models"].values())
    assert results["router"]["n"] == 30
    for arm in results["arms"].values():
        for split in ("all", "dev", "held_out"):
            s = arm["splits"][split]
            assert sum(s["errors"].values()) == s["error_total"]
    all_b = results["arms"]["B"]["splits"]["all"]["task_success"]
    all_d = results["arms"]["D"]["splits"]["all"]["task_success"]
    assert all_b["k"] == 30 and all_b["k"] >= all_d["k"]
    assert results["arms"]["A"]["splits"]["held_out"]["task_success"]["n"] == 10
    from_runs = sum(len(r["kinds"]) for r in results["runs"] if r["arm"] == "D" and r["temp"] == 0.7 and r["status"] == "ok")
    assert results["arms"]["D"]["splits"]["all"]["error_total"] == from_runs
    assert "Pipeline check only" in render(results)


def test_crashes_during_runs_are_marked_not_zeroed(tmp_path):
    tasks = load_tasks()[:3]
    models = {"subject": {"tag": "s", "digest": "d"}, "large": {"tag": "l", "digest": "d"}}
    store = Store(tmp_path / "e.sqlite3")

    def make_client(spec, task, rep, temp):
        if task["id"] == "t01":
            raise ConnectionError("ollama is down")
        return FakeClient([])  # exhausted immediately: a crash inside the run

    records = ev.evaluate(tasks, ["A", "B"], 2, [0.7], make_client, store, models, log=lambda m: None)
    assert all(r["status"] == "crashed" and r["success"] is None for r in records if r["task_id"] == "t01")
    assert any("ScriptExhausted" in (r["error"] or "") for r in records if r["task_id"] == "t02" and r["arm"] == "A")
    results = ev.build_results(tasks, records, ["A", "B"], models, "hash", 2, [0.7], True)
    assert results["per_task"]["A"]["t01"]["outcome"] == "excluded"
    assert any(o["outcome"] == "excluded" for o in results["per_task"]["B"].values())
    assert store.get_run(records[-1]["run_id"])["status"] == "crashed"


def test_harness_aborts_without_hash_or_digest():
    with pytest.raises(ev.EvalAbort, match="hash"):
        ev.require_ready("", {"subject": {"tag": "x", "digest": "d"}})
    with pytest.raises(ev.EvalAbort, match="digest"):
        ev.require_ready("abc", {"subject": {"tag": "x", "digest": ""}})
    ev.require_ready("abc", {"subject": {"tag": "x", "digest": "d"}})


def test_real_run_refuses_unfrozen_task_file(tmp_path):
    copy = tmp_path / "tasks.jsonl"
    shutil.copyfile(TASKS_PATH, copy)
    with pytest.raises(TaskHashError, match="missing"):
        ev.main(["--tasks", str(copy), "--out", str(tmp_path / "out")])
