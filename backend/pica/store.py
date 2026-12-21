"""SQLite run log (stdlib sqlite3, WAL, one connection per thread) with exact replay."""

from __future__ import annotations

import json
import sqlite3
import threading
from datetime import datetime, timezone
from pathlib import Path
from typing import Iterator

SCHEMA = """
CREATE TABLE IF NOT EXISTS runs(
  id INTEGER PRIMARY KEY AUTOINCREMENT, task_id TEXT, arm TEXT, model TEXT, digest TEXT,
  temp REAL, seed INTEGER, status TEXT, started TEXT, ended TEXT, task_text TEXT, answer TEXT);
CREATE TABLE IF NOT EXISTS steps(
  id INTEGER PRIMARY KEY AUTOINCREMENT, run INTEGER, idx INTEGER, tool TEXT,
  status TEXT, attempts INTEGER DEFAULT 0, label TEXT);
CREATE TABLE IF NOT EXISTS tool_calls(
  id INTEGER PRIMARY KEY AUTOINCREMENT, step INTEGER, attempt INTEGER, raw_output TEXT,
  parsed_args TEXT, validation_error TEXT, result TEXT, latency_ms REAL);
CREATE TABLE IF NOT EXISTS failures(
  id INTEGER PRIMARY KEY AUTOINCREMENT, run INTEGER, step INTEGER, kind TEXT, detail TEXT);
CREATE TABLE IF NOT EXISTS events(
  run INTEGER, seq INTEGER, type TEXT, payload TEXT, PRIMARY KEY(run, seq));
"""

RUN_COLUMNS = {"digest", "model", "status", "answer", "task_text"}


def _now() -> str:
    return datetime.now(timezone.utc).isoformat()


class Store:
    def __init__(self, path: Path | str):
        self.path = Path(path)
        self.path.parent.mkdir(parents=True, exist_ok=True)
        self._local = threading.local()
        with self._conn() as conn:
            conn.executescript(SCHEMA)

    def _conn(self) -> sqlite3.Connection:
        conn = getattr(self._local, "conn", None)
        if conn is None:
            conn = sqlite3.connect(self.path, timeout=30)
            conn.row_factory = sqlite3.Row
            conn.execute("PRAGMA journal_mode=WAL")
            conn.execute("PRAGMA synchronous=NORMAL")
            conn.execute("PRAGMA busy_timeout=30000")
            self._local.conn = conn
        return conn

    def close(self) -> None:
        conn = getattr(self._local, "conn", None)
        if conn is not None:
            conn.close()
            self._local.conn = None

    def _exec(self, sql: str, params: tuple = ()) -> int:
        conn = self._conn()
        with conn:
            cur = conn.execute(sql, params)
        return cur.lastrowid or 0

    def _all(self, sql: str, params: tuple = ()) -> list[dict]:
        return [dict(r) for r in self._conn().execute(sql, params).fetchall()]

    # runs
    def create_run(self, task_id, arm, model, digest, temp, seed, task_text="") -> int:
        return self._exec(
            "INSERT INTO runs(task_id,arm,model,digest,temp,seed,status,started,task_text) VALUES(?,?,?,?,?,?,?,?,?)",
            (task_id, arm, model, digest, temp, seed, "running", _now(), task_text),
        )

    def set_run(self, run_id: int, **cols) -> None:
        bad = set(cols) - RUN_COLUMNS
        if bad:
            raise ValueError(f"cannot set run columns {sorted(bad)}")
        sets = ", ".join(f"{c}=?" for c in cols)
        self._exec(f"UPDATE runs SET {sets} WHERE id=?", (*cols.values(), run_id))

    def finish_run(self, run_id: int, status: str, answer: str | None = None) -> None:
        self._exec("UPDATE runs SET status=?, ended=?, answer=? WHERE id=?", (status, _now(), answer, run_id))

    def get_run(self, run_id: int) -> dict | None:
        rows = self._all("SELECT * FROM runs WHERE id=?", (run_id,))
        return rows[0] if rows else None

    # steps
    def start_step(self, run_id: int, idx: int, tool: str, label: str = "") -> int:
        return self._exec(
            "INSERT INTO steps(run,idx,tool,status,attempts,label) VALUES(?,?,?,?,0,?)",
            (run_id, idx, tool, "running", label),
        )

    def finish_step(self, step_db_id: int, status: str, attempts: int) -> None:
        self._exec("UPDATE steps SET status=?, attempts=? WHERE id=?", (status, attempts, step_db_id))

    def list_steps(self, run_id: int) -> list[dict]:
        return self._all("SELECT * FROM steps WHERE run=? ORDER BY idx, id", (run_id,))

    def add_tool_call(self, step_db_id, attempt, raw_output, parsed_args, validation_error, result, latency_ms) -> None:
        self._exec(
            "INSERT INTO tool_calls(step,attempt,raw_output,parsed_args,validation_error,result,latency_ms)"
            " VALUES(?,?,?,?,?,?,?)",
            (step_db_id, attempt, raw_output, parsed_args, validation_error, result, latency_ms),
        )

    def list_tool_calls(self, run_id: int) -> list[dict]:
        return self._all(
            "SELECT tc.* FROM tool_calls tc JOIN steps s ON s.id=tc.step WHERE s.run=? ORDER BY s.idx, tc.attempt",
            (run_id,),
        )

    def add_failure(self, run_id: int, step_db_id: int | None, kind: str, detail: str) -> None:
        self._exec("INSERT INTO failures(run,step,kind,detail) VALUES(?,?,?,?)", (run_id, step_db_id, kind, detail))

    def list_failures(self, run_id: int) -> list[dict]:
        return self._all("SELECT * FROM failures WHERE run=? ORDER BY id", (run_id,))

    # events (the exact stream)
    def add_event(self, run_id: int, seq: int, type_: str, payload: str) -> None:
        self._exec("INSERT INTO events(run,seq,type,payload) VALUES(?,?,?,?)", (run_id, seq, type_, payload))

    def events_after(self, run_id: int, seq: int) -> list[dict]:
        rows = self._all("SELECT payload FROM events WHERE run=? AND seq>? ORDER BY seq", (run_id, seq))
        return [json.loads(r["payload"]) for r in rows]

    def replay(self, run_id: int) -> Iterator[dict]:
        yield from self.events_after(run_id, -1)

    # recovery
    def mark_crashed(self, stale_after_s: float = 0.0) -> int:
        """Mark runs and steps left 'running' longer than stale_after_s as crashed."""
        cutoff = datetime.now(timezone.utc).timestamp() - stale_after_s
        count = 0
        for run in self._all("SELECT id, started FROM runs WHERE status='running'"):
            if datetime.fromisoformat(run["started"]).timestamp() <= cutoff:
                self._exec("UPDATE steps SET status='crashed' WHERE run=? AND status='running'", (run["id"],))
                self._exec("UPDATE runs SET status='crashed', ended=? WHERE id=?", (_now(), run["id"]))
                count += 1
        return count

    def crash_run(self, run_id: int) -> None:
        self._exec("UPDATE steps SET status='crashed' WHERE run=? AND status='running'", (run_id,))
        self._exec("UPDATE runs SET status='crashed', ended=? WHERE id=?", (_now(), run_id))
