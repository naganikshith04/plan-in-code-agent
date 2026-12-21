"""Baseline control arm: a plain model-owned loop with native Ollama tool calling."""

from __future__ import annotations

import json
import time
from collections import Counter

from .config import ArmConfig
from .executor import RunOutcome
from .jsonutil import extract_json, parse_answer
from .ollama_client import LLMClient
from .recorder import Recorder
from .tools.registry import Registry
from .tools.sandbox import ToolError


class ModelOwnedLoop:
    def __init__(self, client: LLMClient, registry: Registry, cfg: ArmConfig, recorder: Recorder):
        self.client, self.registry, self.cfg, self.rec = client, registry, cfg, recorder

    def describe(self) -> dict:
        return {"limits": self.cfg.limits(), "tools": self.registry.descriptions()}

    def run(self, task: str, ctx) -> RunOutcome:
        rec, cfg = self.rec, self.cfg
        started = time.perf_counter()
        rec.run_started(task, "model", None, cfg.limits())
        messages = [{"role": "system", "content": cfg.system_prompt}, {"role": "user", "content": task}]
        tools = self.registry.ollama_schemas()
        seen: Counter = Counter()
        n_steps = consecutive = 0
        answer: str | None = None
        status = "failed"
        finished = False
        while n_steps < cfg.max_steps and not finished:
            res = self.client.chat_tools(messages, tools, cfg.options())
            if not res.tool_calls:
                answer, status, finished = parse_answer(res.content), "ok", True
                break
            messages.append({"role": "assistant", "content": res.content,
                             "tool_calls": [{"function": {"name": c.get("name"), "arguments": c.get("arguments")}}
                                            for c in res.tool_calls if isinstance(c.get("arguments"), dict)]})
            for call in res.tool_calls:
                if n_steps >= cfg.max_steps:
                    break
                n_steps += 1
                outcome, feedback = self._call(call, n_steps, seen, ctx)
                messages.append({"role": "tool", "tool_name": str(call.get("name")), "content": feedback})
                if outcome == "ok":
                    consecutive = 0
                    continue
                rec.retries += 1
                consecutive += 1
                if outcome == "loop":
                    finished = True
                    break
                if consecutive >= cfg.retry_cap:  # the last bad call already carries its own failure row
                    finished = True
                    break
        if not finished:
            rec.failure(None, "exhausted_retries", f"step budget of {cfg.max_steps} exhausted", underlying="exhausted_retries")
        rec.run_done(status if finished and status == "ok" else "failed", answer if status == "ok" and finished else None)
        return RunOutcome(
            "ok" if finished and status == "ok" else "failed",
            answer if finished and status == "ok" else None,
            list(rec.failures), n_steps, rec.attempts, rec.retries, (time.perf_counter() - started) * 1000,
        )

    def _call(self, call: dict, n: int, seen: Counter, ctx) -> tuple[str, str]:
        rec = self.rec
        sid, name, raw_args = f"c{n}", str(call.get("name")), call.get("arguments")
        tool = self.registry.get(name)
        rec.step_started(sid, n - 1, name, tool.schema if tool else {})
        raw = raw_args if isinstance(raw_args, str) else json.dumps(raw_args, default=str)

        def fail(kind: str, message: str, errors=None, result=None) -> tuple[str, str]:
            rec.attempt(sid, 1, 1, raw, None, {"message": message, "errors": errors or []}, result, 0.0)
            rec.failure(sid, kind, message)
            rec.step_failed(sid, kind, message, 1)
            return kind, json.dumps({"error": message})

        if tool is None:
            return fail("wrong_tool", f"unknown tool `{name}`; available: {', '.join(self.registry.names())}")
        args = raw_args
        if isinstance(args, str):
            try:
                args = extract_json(args)
            except ValueError as exc:
                return fail("invalid_json", str(exc))
        vr = self.registry.validate_args(name, args)
        if not vr.ok:
            return fail("schema_violation", vr.retry_message(), vr.error_dicts())
        key = (name, json.dumps(vr.args, sort_keys=True, default=str))
        seen[key] += 1
        if seen[key] >= self.cfg.loop_threshold:
            return fail("loop", f"identical call to `{name}` repeated {seen[key]} times")
        t0 = time.perf_counter()
        try:
            result = self.registry.call(name, vr.args, ctx)
        except ToolError as exc:
            return fail("tool_error", str(exc), result={"error": str(exc)})
        latency = (time.perf_counter() - t0) * 1000
        rec.attempt(sid, 1, 1, raw, vr.args, None, result, latency, vr.coercions)
        rec.step_done(sid, name, 1, vr.args, result)
        return "ok", json.dumps(result, default=str)
