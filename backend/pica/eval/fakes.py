"""Scripted FakeClient responses for the offline pipeline check (`--fake`).

These are scripted from each task's gold calls, with deterministic injected mistakes. They exist
only to exercise the harness in CI. Numbers from a fake run are never results.
"""

from __future__ import annotations

import zlib

from ..planner import Unbound, plan_for
from ..ollama_client import ChatResult, FakeClient, tool_call


def _final_text(task: dict) -> str:
    if task["checker"] == "refusal":
        return "REFUSE: nothing in the available tools can do this"
    if "answer" not in task["expected"]:
        return "ANSWER: done"
    return f"ANSWER: {task['expected']['answer']}"


def build_fake_client(spec, task: dict, rep: int, model: str, digest: str) -> FakeClient:
    noise = zlib.crc32(f"{task['id']}:{rep}:{spec.key}".encode())
    gold = task["gold_calls"]
    script: list = []
    if spec.owner == "code":
        plan = plan_for(task["text"])
        for step, call in zip(plan.steps, gold):
            unbound = [k for k, v in step.inputs.items() if isinstance(v, Unbound)]
            if unbound:
                script.append({k: call["arguments"][k] for k in unbound})
        if script and noise % 5 == 0:
            script.insert(0, "Sure, here you go!")
    else:
        if noise % (5 if spec.role == "subject" else 10) == 0:
            script.append(ChatResult(tool_calls=[tool_call("calculate", {"expression": "1+1"})]))
        for call in gold:
            script.append(ChatResult(tool_calls=[tool_call(call["tool"], call["arguments"])]))
        script.append(ChatResult(content=_final_text(task)))
    return FakeClient(script, model=model, digest=digest)
