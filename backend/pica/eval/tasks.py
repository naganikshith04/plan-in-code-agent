"""Frozen task suite: loading, SHA-256 gate and router scoring."""

from __future__ import annotations

import hashlib
import json
from pathlib import Path

from ..config import REPO_ROOT

TASKS_PATH = REPO_ROOT / "tasks" / "tasks.jsonl"
HASH_PATH = REPO_ROOT / "tasks" / "FROZEN.sha256"
REQUIRED = {"id", "text", "split", "kind_label", "sandbox_seed", "expected", "checker", "gold_calls"}


class TaskHashError(RuntimeError):
    pass


def compute_hash(path: Path = TASKS_PATH) -> str:
    data = Path(path).read_bytes().replace(b"\r\n", b"\n")
    return hashlib.sha256(data).hexdigest()


def verify_frozen(path: Path = TASKS_PATH, hash_path: Path = HASH_PATH, require: bool = True) -> str:
    """Return the task hash; raise if the file was modified (or is unfrozen and require=True)."""
    actual = compute_hash(path)
    hash_path = Path(hash_path)
    if not hash_path.exists():
        if require:
            raise TaskHashError(f"{hash_path.name} is missing: run `python -m pica.eval.freeze` first")
        return actual
    expected = hash_path.read_text(encoding="utf-8").split()[0].strip()
    if expected != actual:
        raise TaskHashError(f"task file hash mismatch: frozen {expected[:12]}..., current {actual[:12]}...")
    return actual


def load_tasks(path: Path = TASKS_PATH) -> list[dict]:
    tasks = []
    for line in Path(path).read_text(encoding="utf-8").splitlines():
        if line.strip():
            task = json.loads(line)
            missing = REQUIRED - set(task)
            if missing:
                raise ValueError(f"task {task.get('id')} missing fields {sorted(missing)}")
            tasks.append(task)
    return tasks


def split_tasks(tasks: list[dict], split: str) -> list[dict]:
    if split == "all":
        return list(tasks)
    return [t for t in tasks if t["split"] == split]


def router_report(tasks: list[dict]) -> dict:
    from ..planner import route

    misses = []
    for t in tasks:
        got = route(t["text"]) or "refuse"
        if got != t["kind_label"]:
            misses.append({"id": t["id"], "label": t["kind_label"], "got": got})
    n = len(tasks)
    return {"n": n, "correct": n - len(misses), "accuracy": (n - len(misses)) / n if n else 0.0, "misses": misses}
