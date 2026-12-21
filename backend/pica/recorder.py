"""Recorder: persists every step/attempt/failure and emits the event stream."""

from __future__ import annotations

import json
from typing import Any, Callable

from .store import Store


def _j(value: Any) -> str | None:
    return None if value is None else json.dumps(value, default=str)


class Recorder:
    def __init__(self, store: Store, run_id: int):
        self.store = store
        self.run_id = run_id
        self.events: list[dict] = []
        self.failures: list[dict] = []
        self.attempts = 0
        self.retries = 0
        self.listeners: list[Callable[[dict], None]] = []
        self._steps: dict[str, int] = {}

    def emit(self, type_: str, **data: Any) -> dict:
        event = json.loads(json.dumps({"seq": len(self.events), "type": type_, **data}, default=str))
        self.store.add_event(self.run_id, event["seq"], type_, json.dumps(event))
        self.events.append(event)
        for listener in self.listeners:
            listener(event)
        return event

    def run_started(self, task: str, arm: str, plan: list[dict] | None, limits: dict) -> None:
        self.emit("run_started", task=task, arm=arm, plan=plan, limits=limits)

    def step_started(self, sid: str, idx: int, tool: str, schema: dict) -> None:
        self._steps[sid] = self.store.start_step(self.run_id, idx, tool, sid)
        self.emit("step_started", step=sid, idx=idx, tool=tool, schema=schema)

    def attempt(self, sid, n, max_n, raw, parsed, verr, result, latency_ms, coercions=None) -> None:
        self.attempts += 1
        if n > 1:
            self.retries += 1
        self.store.add_tool_call(
            self._steps[sid], n, raw, _j(parsed), _j(verr), _j(result), latency_ms
        )
        self.emit(
            "attempt", step=sid, attempt=n, max_attempts=max_n, raw_output=raw, parsed_args=parsed,
            result=result, latency_ms=round(latency_ms, 2), coercions=coercions or [],
        )
        if verr:
            self.emit("validation_error", step=sid, attempt=n, message=verr["message"], errors=verr.get("errors", []))

    def failure(self, sid: str | None, kind: str, message: str, underlying: str | None = None) -> None:
        underlying = underlying or kind
        self.failures.append({"step": sid, "kind": kind, "underlying": underlying, "message": message})
        self.store.add_failure(
            self.run_id, self._steps.get(sid) if sid else None, kind,
            json.dumps({"message": message, "underlying": underlying}),
        )

    def step_done(self, sid: str, tool: str, attempts: int, args: dict, result: dict) -> None:
        self.store.finish_step(self._steps[sid], "done", attempts)
        self.emit("step_done", step=sid, tool=tool, attempts=attempts, args=args, result=result)

    def step_failed(self, sid: str, kind: str, detail: str, attempts: int) -> None:
        self.store.finish_step(self._steps[sid], "failed", attempts)
        self.emit("step_failed", step=sid, kind=kind, detail=detail, attempts=attempts)

    def run_done(self, status: str, answer: str | None, error: str | None = None) -> None:
        # Event first, status second: a stream reader that sees 'finished' re-reads events.
        self.emit("run_done", status=status, answer=answer, error=error)
        self.store.finish_run(self.run_id, status, answer)
