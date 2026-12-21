"""Evaluation harness.

    python -m pica.eval.run --fake                     # offline pipeline check (CI)
    python -m pica.eval.run --arms A,B,C,D --runs 5    # real run against local Ollama
"""

from __future__ import annotations

import argparse
import json
import shutil
import subprocess
from dataclasses import dataclass
from datetime import datetime, timezone
from pathlib import Path
from typing import Callable

from ..baseline import ModelOwnedLoop
from ..config import REPO_ROOT, ArmConfig, Settings
from ..executor import CodeOwnedExecutor
from ..planner import plan_for
from ..recorder import Recorder
from ..store import Store
from ..tools import ToolContext, build_registry
from . import aggregate as agg
from .checkers import check
from .fakes import build_fake_client
from .tasks import TASKS_PATH, load_tasks, router_report, verify_frozen

SEED_BASE = 1000


class EvalAbort(RuntimeError):
    pass


@dataclass(frozen=True)
class ArmSpec:
    key: str
    label: str
    owner: str  # "model" | "code"
    role: str  # "subject" | "large"
    validate: bool = True
    retries: bool = True


ARMS = {
    "A": ArmSpec("A", "Subject model, model-owned loop", "model", "subject"),
    "B": ArmSpec("B", "Subject model, code-owned plan", "code", "subject"),
    "C": ArmSpec("C", "Larger model, model-owned loop", "model", "large"),
    "D": ArmSpec("D", "Subject model, code-owned plan, no validation/retries", "code", "subject", False, False),
    "E": ArmSpec("E", "Larger model, code-owned plan", "code", "large"),
}


def run_one(spec: ArmSpec, task: dict, temp: float, seed: int, rep: int, client, store: Store,
            model_tag: str, digest: str) -> dict:
    cfg = ArmConfig(temperature=temp, seed=seed)
    registry = build_registry(cfg)
    run_id = store.create_run(task["id"], spec.key, model_tag, digest, temp, seed, task["text"])
    rec = Recorder(store, run_id)
    base = {"task_id": task["id"], "arm": spec.key, "temp": temp, "seed": seed, "rep": rep, "run_id": run_id}
    with ToolContext(task["sandbox_seed"]) as ctx:
        try:
            if spec.owner == "code":
                executor = CodeOwnedExecutor(client, registry, cfg, rec, validate=spec.validate,
                                             retries=None if spec.retries else 0)
                outcome = executor.run(task["text"], plan_for(task["text"]), ctx)
            else:
                outcome = ModelOwnedLoop(client, registry, cfg, rec).run(task["text"], ctx)
        except Exception as exc:  # noqa: BLE001 - a crashed run is excluded, never scored as a failure
            store.crash_run(run_id)
            return {**base, "status": "crashed", "success": None, "kinds": [], "attempts": 0, "retries": 0,
                    "steps": 0, "latency_ms": 0.0, "answer": None, "error": f"{type(exc).__name__}: {exc}"}
        state = ctx.snapshot()
    verdict = check(task, state, outcome.answer)
    success = outcome.status == "ok" and verdict.ok
    kinds = ["loop" if f["underlying"] == "exhausted_retries" else f["underlying"] for f in outcome.failures]
    if outcome.status == "ok" and not verdict.ok:
        kinds.append("wrong_value")
        rec.failure(None, "wrong_value", verdict.reason)
    return {**base, "status": "ok", "success": success, "kinds": kinds, "attempts": outcome.attempts,
            "retries": outcome.retries, "steps": outcome.steps, "latency_ms": round(outcome.latency_ms, 2),
            "answer": outcome.answer, "error": None}


def evaluate(tasks: list[dict], arm_keys: list[str], runs: int, temps: list[float],
             make_client: Callable, store: Store, models: dict, log: Callable[[str], None] = print) -> list[dict]:
    records = []
    for arm in arm_keys:
        spec = ARMS[arm]
        info = models[spec.role]
        for task in tasks:
            for temp in temps:
                for rep in range(1 if temp == 0 else runs):
                    seed = 0 if temp == 0 else SEED_BASE + rep
                    try:
                        client = make_client(spec, task, rep, temp)
                        records.append(run_one(spec, task, temp, seed, rep, client, store, info["tag"], info["digest"]))
                    except Exception as exc:  # noqa: BLE001 - client construction failure counts as a crash
                        records.append({"task_id": task["id"], "arm": arm, "temp": temp, "seed": seed, "rep": rep,
                                        "run_id": None, "status": "crashed", "success": None, "kinds": [],
                                        "attempts": 0, "retries": 0, "steps": 0, "latency_ms": 0.0,
                                        "answer": None, "error": f"{type(exc).__name__}: {exc}"})
        ok = [r for r in records if r["arm"] == arm and r["status"] == "ok"]
        log(f"arm {arm}: {len(ok)} valid runs, {sum(1 for r in records if r['arm'] == arm and r['status'] != 'ok')} crashed")
    return records


def require_ready(task_hash: str | None, models: dict) -> None:
    if not task_hash:
        raise EvalAbort("task hash missing")
    for role, info in models.items():
        if not info.get("digest"):
            raise EvalAbort(f"model digest missing for {role} ({info.get('tag')})")


def git_sha() -> str:
    try:
        out = subprocess.run(["git", "rev-parse", "HEAD"], cwd=REPO_ROOT, capture_output=True, text=True, timeout=10)
        return out.stdout.strip() or "unknown"
    except (OSError, subprocess.SubprocessError):
        return "unknown"


def build_results(tasks, records, arm_keys, models, task_hash, runs, temps, fake) -> dict:
    primary = max(temps)
    result = agg.aggregate(records, tasks, arm_keys, primary, runs)
    arms = {}
    for key in arm_keys:
        spec = ARMS[key]
        info = models[spec.role]
        arms[key] = {"label": spec.label, "owner": spec.owner, "role": spec.role, "tag": info["tag"],
                     "digest": info["digest"], "validate": spec.validate, "retries": spec.retries,
                     "splits": result["summaries"][key]}
    return {
        "schema": 1,
        "timestamp": datetime.now(timezone.utc).isoformat(),
        "git_sha": git_sha(),
        "fake": fake,
        "task_hash": task_hash,
        "config": {"limits": ArmConfig().limits(), "runs_per_task": runs, "temps": temps,
                   "primary_temp": primary, "seed_base": SEED_BASE},
        "models": models,
        "router": router_report(tasks),
        "arms": arms,
        "comparisons": result["comparisons"],
        "per_task": result["per_task"],
        "runs": records,
    }


def write_results(results: dict, out_dir: Path) -> Path:
    out_dir.mkdir(parents=True, exist_ok=True)
    stamp = datetime.fromisoformat(results["timestamp"]).strftime("%Y%m%dT%H%M%SZ")
    path = out_dir / f"{stamp}.json"
    path.write_text(json.dumps(results, indent=2) + "\n", encoding="utf-8")
    shutil.copyfile(path, out_dir / "latest.json")
    return path


def main(argv: list[str] | None = None) -> Path:
    parser = argparse.ArgumentParser(prog="pica.eval.run")
    parser.add_argument("--arms", default="A,B,C,D")
    parser.add_argument("--runs", type=int, default=5, help="repeats per task at the non-zero temperature")
    parser.add_argument("--temps", default="0,0.7")
    parser.add_argument("--fake", action="store_true", help="offline pipeline check with scripted FakeClient")
    parser.add_argument("--out", default=None)
    parser.add_argument("--subject", default=None)
    parser.add_argument("--large", default=None, help="tag of the larger model (record any fallback you made)")
    parser.add_argument("--tasks", default=str(TASKS_PATH))
    parser.add_argument("--limit", type=int, default=None, help="only the first N tasks (smoke runs)")
    args = parser.parse_args(argv)

    settings = Settings.from_env()
    arm_keys = [a.strip().upper() for a in args.arms.split(",") if a.strip()]
    unknown = [a for a in arm_keys if a not in ARMS]
    if unknown:
        raise EvalAbort(f"unknown arms {unknown}")
    temps = [float(t) for t in args.temps.split(",")]
    tasks_path = Path(args.tasks)
    task_hash = verify_frozen(tasks_path, tasks_path.with_name("FROZEN.sha256"), require=not args.fake)
    tasks = load_tasks(tasks_path)
    if args.limit:
        tasks = tasks[: args.limit]
    subject, large = args.subject or settings.subject_model, args.large or settings.large_model
    out_dir = Path(args.out) if args.out else (settings.results_dir / "fake" if args.fake else settings.results_dir)
    out_dir.mkdir(parents=True, exist_ok=True)
    store = Store(out_dir / "runs.sqlite3")

    if args.fake:
        models = {"subject": {"tag": subject, "digest": f"fake-digest-{subject}"},
                  "large": {"tag": large, "digest": f"fake-digest-{large}"}}

        def make_client(spec, task, rep, temp):
            info = models[spec.role]
            return build_fake_client(spec, task, rep, info["tag"], info["digest"])
    else:
        from ..ollama_client import OllamaClient

        clients = {"subject": OllamaClient(subject, settings.ollama_url), "large": OllamaClient(large, settings.ollama_url)}
        models = {role: {"tag": c.model, "digest": c.digest()} for role, c in clients.items()}

        def make_client(spec, task, rep, temp):
            return clients[spec.role]

    require_ready(task_hash, models)
    records = evaluate(tasks, arm_keys, args.runs, temps, make_client, store, models)
    results = build_results(tasks, records, arm_keys, models, task_hash, args.runs, temps, args.fake)
    path = write_results(results, out_dir)
    print("wrote", path)
    return path


if __name__ == "__main__":
    main()
