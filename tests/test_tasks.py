"""T8: frozen suite, checkers, hash gate, BFCL loader."""

import copy
import shutil
import warnings
from collections import Counter

import pytest

from pica.eval.bfcl import inspect_fields, load_bfcl
from pica.eval.checkers import check, expected_state
from pica.eval.tasks import (
    HASH_PATH, TASKS_PATH, TaskHashError, compute_hash, load_tasks, router_report, split_tasks, verify_frozen,
)
from pica.jsonutil import fmt_answer
from pica.tools import ToolContext, build_registry

TASKS = load_tasks()
IDS = [t["id"] for t in TASKS]


def test_committed_frozen_hash_matches_task_file():
    assert HASH_PATH.exists(), "tasks/FROZEN.sha256 must be committed"
    assert verify_frozen() == compute_hash(TASKS_PATH)


def gold_run(task):
    registry = build_registry()
    with ToolContext(task["sandbox_seed"]) as ctx:
        last = None
        for step in task["gold_calls"]:
            last = registry.call(step["tool"], step["arguments"], ctx)
        answer = fmt_answer(last["value"]) if last else "REFUSE"
        return ctx.snapshot(), answer


def test_suite_shape():
    assert len(TASKS) == 30 and len(set(IDS)) == 30
    assert Counter(t["split"] for t in TASKS) == {"dev": 20, "held_out": 10}
    assert Counter(t["kind_label"] for t in TASKS)["refuse"] == 4
    assert sum(1 for t in TASKS if t["origin"].startswith("bfcl-style")) == 10
    assert len(split_tasks(TASKS, "held_out")) == 10


@pytest.mark.parametrize("task", TASKS, ids=IDS)
def test_gold_state_passes_and_perturbations_fail(task):
    state, answer = gold_run(task)
    assert check(task, state, answer).ok, check(task, state, answer).reason
    if task["checker"] != "state":  # answer part: a wrong value must fail
        assert not check(task, state, "999999.5").ok
    if task["checker"] != "answer" and task["checker"] != "refusal":  # state part
        broken = copy.deepcopy(state)
        broken["kv"]["zz_extra"] = "1"
        assert not check(task, broken, answer).ok
    if task["checker"] in ("answer", "refusal"):  # these also demand an untouched sandbox
        dirty = copy.deepcopy(state)
        dirty["files"]["stray.txt"] = "x"
        assert not check(task, dirty, answer).ok


@pytest.mark.parametrize("task", TASKS, ids=IDS)
def test_unchanged_state_fails_every_non_refusal_task(task):
    seed = task["sandbox_seed"]
    unchanged = {"files": dict(seed.get("files", {})), "kv": dict(seed.get("kv", {}))}
    if task["checker"] == "refusal":
        assert check(task, unchanged, "REFUSE").ok
        assert not check(task, unchanged, None).ok  # no refusal marker
        assert not check(task, unchanged, "42").ok
    else:
        assert not check(task, unchanged, None).ok


def test_one_wrong_value_in_a_file_fails():
    task = next(t for t in TASKS if t["id"] == "t06")
    state = expected_state(task)
    assert check(task, state, None).ok
    state["files"]["output.txt"] = "HELLO WORLD!"
    assert not check(task, state, None).ok


def test_router_is_scored_against_labels():
    report = router_report(TASKS)
    assert report["n"] == 30 and report["accuracy"] >= 0.9


def test_hash_gate(tmp_path):
    path = tmp_path / "tasks.jsonl"
    shutil.copyfile(TASKS_PATH, path)
    hash_path = tmp_path / "FROZEN.sha256"
    with pytest.raises(TaskHashError, match="missing"):
        verify_frozen(path, hash_path, require=True)
    assert verify_frozen(path, hash_path, require=False) == compute_hash(path)
    hash_path.write_text(compute_hash(path) + "  tasks.jsonl\n", encoding="utf-8")
    assert verify_frozen(path, hash_path) == compute_hash(path)
    path.write_text(path.read_text(encoding="utf-8").replace("12 more", "13 more") + "\n{}\n", encoding="utf-8")
    with pytest.raises(TaskHashError, match="mismatch"):
        verify_frozen(path, hash_path)


def test_committed_hash_matches_if_frozen():
    if HASH_PATH.exists():
        assert verify_frozen() == compute_hash()


def test_bfcl_loader_skips_malformed_lines(tmp_path):
    path = tmp_path / "BFCL_simple.json"
    path.write_text('{"id": "a", "question": "q"}\n{broken\n[1, 2]\n\n{"id": "b"}\n', encoding="utf-8")
    assert inspect_fields(path) == {"id", "question"}
    with pytest.warns(UserWarning, match="malformed"):
        items = load_bfcl(path)
    assert [i["id"] for i in items] == ["a", "b"]
    with warnings.catch_warnings():
        warnings.simplefilter("ignore")
        assert len(load_bfcl(path)) == 2
