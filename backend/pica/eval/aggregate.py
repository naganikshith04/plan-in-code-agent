"""Turn raw run records into per-arm summaries, per-task outcomes and paired comparisons."""

from __future__ import annotations

from collections import Counter

from .stats import intervals_overlap, majority, mcnemar_exact, pass_k, wilson

KINDS = ["invalid_json", "schema_violation", "wrong_tool", "wrong_value", "tool_error", "loop"]
SPLITS = {"all": None, "dev": "dev", "held_out": "held_out"}
PAIRS = [("B", "A"), ("B", "C"), ("B", "D")]


def _mean(values: list[float]) -> float | None:
    return sum(values) / len(values) if values else None


def task_outcomes(records: list[dict], arm: str, tasks: list[dict], primary: float, required_runs: int) -> dict:
    out = {}
    for task in tasks:
        prim = [r for r in records if r["arm"] == arm and r["task_id"] == task["id"] and r["temp"] == primary]
        valid = [r for r in prim if r["status"] == "ok"]
        wins = [bool(r["success"]) for r in valid]
        verdict = majority(wins)
        kinds = Counter(k for r in valid for k in r["kinds"])
        out[task["id"]] = {
            "split": task["split"],
            "outcome": "excluded" if verdict is None else ("success" if verdict else "fail"),
            "successes": sum(wins),
            "valid": len(valid),
            "excluded_runs": len(prim) - len(valid),
            "pass_k": pass_k(wins, required_runs) if len(prim) == len(valid) and prim else None,
            "kinds": {k: kinds.get(k, 0) for k in KINDS},
        }
    return out


def summarize(records: list[dict], arm: str, tasks: list[dict], primary: float, required_runs: int) -> dict:
    outcomes = task_outcomes(records, arm, tasks, primary, required_runs)
    ids = {t["id"] for t in tasks}
    prim = [r for r in records if r["arm"] == arm and r["task_id"] in ids and r["temp"] == primary]
    valid = [r for r in prim if r["status"] == "ok"]
    scored = [o for o in outcomes.values() if o["outcome"] != "excluded"]
    k = sum(1 for o in scored if o["outcome"] == "success")
    lo, hi = wilson(k, len(scored))
    passable = [o for o in outcomes.values() if o["pass_k"] is not None]
    zero = [r for r in records if r["arm"] == arm and r["task_id"] in ids and r["temp"] == 0 and r["status"] == "ok"]
    errors = Counter(kind for r in valid for kind in r["kinds"])
    error_counts = {kind: errors.get(kind, 0) for kind in KINDS}
    calls = sum(r["attempts"] for r in valid)
    total = sum(error_counts.values())
    return {
        "n_tasks": len(tasks),
        "n_excluded_tasks": len(outcomes) - len(scored),
        "valid_runs": len(valid),
        "excluded_runs": len(prim) - len(valid),
        "task_success": {"k": k, "n": len(scored), "rate": k / len(scored) if scored else None, "ci": [lo, hi]},
        "run_success_rate": _mean([1.0 if r["success"] else 0.0 for r in valid]),
        "pass_k": {"k": sum(1 for o in passable if o["pass_k"]), "n": len(passable), "required_runs": required_runs},
        "temp0": {"k": sum(1 for r in zero if r["success"]), "n": len(zero)},
        "errors": error_counts,
        "error_total": total,
        "tool_calls": calls,
        "error_rate": total / calls if calls else None,
        "retries_mean": _mean([float(r["retries"]) for r in valid]),
        "steps_mean": _mean([float(r["steps"]) for r in valid]),
        "latency_ms_mean": _mean([r["latency_ms"] for r in valid]),
    }


def compare(per_task: dict, x: str, y: str, task_ids: set[str]) -> dict:
    x_only = y_only = both = neither = 0
    for tid in task_ids:
        a, b = per_task[x][tid]["outcome"], per_task[y][tid]["outcome"]
        if "excluded" in (a, b):
            continue
        if a == "success" and b == "success":
            both += 1
        elif a == "success":
            x_only += 1
        elif b == "success":
            y_only += 1
        else:
            neither += 1
    n = x_only + y_only + both + neither
    x_rate = (x_only + both) / n if n else None
    y_rate = (y_only + both) / n if n else None
    return {
        "pair": f"{x}_vs_{y}", "x": x, "y": y, "n_paired": n, "x_only": x_only, "y_only": y_only,
        "p_value": mcnemar_exact(x_only, y_only),
        "effect_points": (x_rate - y_rate) * 100 if n else None,
        "x_rate": x_rate, "y_rate": y_rate,
    }


def aggregate(records: list[dict], tasks: list[dict], arm_keys: list[str], primary: float, required_runs: int) -> dict:
    per_task = {arm: task_outcomes(records, arm, tasks, primary, required_runs) for arm in arm_keys}
    summaries: dict = {}
    comparisons: dict = {}
    for arm in arm_keys:
        summaries[arm] = {}
    for split, key in SPLITS.items():
        subset = [t for t in tasks if key is None or t["split"] == key]
        for arm in arm_keys:
            summaries[arm][split] = summarize(records, arm, subset, primary, required_runs)
        ids = {t["id"] for t in subset}
        comparisons[split] = [
            {**compare(per_task, x, y, ids),
             "intervals_overlap": intervals_overlap(
                 tuple(summaries[x][split]["task_success"]["ci"]), tuple(summaries[y][split]["task_success"]["ci"]))}
            for x, y in PAIRS if x in arm_keys and y in arm_keys
        ]
    return {"summaries": summaries, "comparisons": comparisons, "per_task": per_task}
