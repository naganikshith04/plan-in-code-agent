"""Render docs/RESULTS.md from a results JSON. Nothing in the output is typed by hand.

    python -m pica.eval.report results/latest.json > docs/RESULTS.md
"""

from __future__ import annotations

import json
import sys
from pathlib import Path

from .aggregate import KINDS


def pct(x: float | None) -> str:
    return "n/a" if x is None else f"{x * 100:.1f}%"


def num(x: float | None, digits: int = 2) -> str:
    return "n/a" if x is None else f"{x:.{digits}f}"


def reading(comp: dict) -> str:
    if comp["n_paired"] == 0:
        return f"{comp['pair']}: no paired tasks."
    side = "overlap" if comp["intervals_overlap"] else "do not overlap"
    sig = "p < 0.05" if comp["p_value"] < 0.05 else "p >= 0.05"
    note = " Treat this as noise." if comp["intervals_overlap"] else ""
    return (f"{comp['pair']}: effect {comp['effect_points']:+.1f} points over {comp['n_paired']} paired tasks "
            f"(McNemar exact p = {comp['p_value']:.4f}, {sig}). Wilson intervals {side}.{note}")


def render(results: dict) -> str:
    out = ["# Results", ""]
    if results.get("fake"):
        out += ["> **Pipeline check only.** This file was produced with scripted FakeClient responses. "
                "It says nothing about model quality.", ""]
    cfg = results["config"]
    out += [
        f"- Timestamp: {results['timestamp']}",
        f"- Git SHA: `{results['git_sha']}`",
        f"- Task file SHA-256: `{results['task_hash']}`",
        f"- Repeats per task at temperature {cfg['primary_temp']}: {cfg['runs_per_task']}; "
        f"temperatures run: {', '.join(str(t) for t in cfg['temps'])}",
        f"- Limits: num_ctx {cfg['limits']['num_ctx']}, retry cap {cfg['limits']['retry_cap']}, "
        f"loop threshold {cfg['limits']['loop_threshold']}, max steps {cfg['limits']['max_steps']}",
        "",
        "## Models", "",
        "| Role | Tag | Digest |", "|---|---|---|",
    ]
    for role, info in results["models"].items():
        out.append(f"| {role} | `{info['tag']}` | `{info['digest']}` |")
    router = results["router"]
    out += ["", f"Router accuracy against hand labels: {router['correct']}/{router['n']} ({pct(router['accuracy'])}).", ""]
    for miss in router["misses"]:
        out.append(f"- router miss {miss['id']}: label `{miss['label']}`, routed `{miss['got']}`")
    for split, title in (("all", "All tasks"), ("dev", "Dev split"), ("held_out", "Held-out split")):
        out += ["", f"## {title}", "",
                "| Arm | Model | Task success (majority) | 95% Wilson | pass^k | Run success | Temp 0 | "
                + " | ".join(KINDS) + " | Error rate | Retries | Steps | Latency ms | Excluded runs |",
                "|---|---|---|---|---|---|---|" + "---|" * len(KINDS) + "---|---|---|---|---|"]
        for key, arm in results["arms"].items():
            s = arm["splits"][split]
            ts = s["task_success"]
            out.append(
                f"| {key} {arm['label']} | `{arm['tag']}` | {ts['k']}/{ts['n']} ({pct(ts['rate'])}) | "
                f"{pct(ts['ci'][0])} to {pct(ts['ci'][1])} | {s['pass_k']['k']}/{s['pass_k']['n']} | "
                f"{pct(s['run_success_rate'])} | {s['temp0']['k']}/{s['temp0']['n']} | "
                + " | ".join(str(s["errors"][k]) for k in KINDS)
                + f" | {pct(s['error_rate'])} | {num(s['retries_mean'])} | {num(s['steps_mean'])} | "
                f"{num(s['latency_ms_mean'], 0)} | {s['excluded_runs']} |")
        out += ["", "Paired comparisons (McNemar exact, per-task majority outcome):", ""]
        for comp in results["comparisons"][split]:
            out.append(f"- {reading(comp)}")
    excluded = [(a, t) for a, tasks in results["per_task"].items() for t, o in tasks.items() if o["outcome"] == "excluded"]
    out += ["", "## Excluded tasks", ""]
    out += [f"- arm {a}, task {t}: every run crashed, excluded (not scored as a failure)" for a, t in excluded] or ["None."]
    return "\n".join(out) + "\n"


def main(argv: list[str] | None = None) -> None:
    argv = sys.argv[1:] if argv is None else argv
    results = json.loads(Path(argv[0]).read_text(encoding="utf-8"))
    sys.stdout.buffer.write(render(results).encode("utf-8"))


if __name__ == "__main__":
    main()
