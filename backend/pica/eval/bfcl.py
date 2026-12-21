"""Loader for BFCL JSONL files (Apache-2.0, Berkeley Function Calling Leaderboard).

The files are never committed. Field names are inspected first, lines are read one by one
with json.loads, malformed lines are skipped with a warning, and `load_dataset` is never used.
"""

from __future__ import annotations

import json
import warnings
from pathlib import Path


def inspect_fields(path: Path, limit: int = 5) -> set[str]:
    fields: set[str] = set()
    with Path(path).open(encoding="utf-8") as fh:
        for i, line in enumerate(fh):
            if i >= limit:
                break
            try:
                obj = json.loads(line)
            except json.JSONDecodeError:
                continue
            if isinstance(obj, dict):
                fields |= set(obj)
    return fields


def load_bfcl(path: Path) -> list[dict]:
    items: list[dict] = []
    with Path(path).open(encoding="utf-8") as fh:
        for number, line in enumerate(fh, 1):
            if not line.strip():
                continue
            try:
                obj = json.loads(line)
            except json.JSONDecodeError:
                warnings.warn(f"{path}:{number}: skipping malformed JSON line", UserWarning, stacklevel=2)
                continue
            if not isinstance(obj, dict):
                warnings.warn(f"{path}:{number}: skipping non-object line", UserWarning, stacklevel=2)
                continue
            items.append(obj)
    return items
