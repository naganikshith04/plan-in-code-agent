"""LLM client protocol with a real Ollama client and a scripted FakeClient."""

from __future__ import annotations

import json
import time
from dataclasses import dataclass, field
from typing import Any, Protocol, runtime_checkable


class ScriptExhausted(RuntimeError):
    """The FakeClient was asked for more responses than were scripted."""


class ModelDigestMissing(RuntimeError):
    """Ollama did not report a digest for the model."""


@dataclass
class ChatResult:
    content: str = ""
    tool_calls: list[dict] = field(default_factory=list)  # [{"name": str, "arguments": dict|str}]
    latency_ms: float = 0.0


def tool_call(name: str, arguments: Any) -> dict:
    return {"name": name, "arguments": arguments}


@runtime_checkable
class LLMClient(Protocol):
    model: str

    def structured(self, messages: list[dict], schema: dict, options: dict) -> ChatResult: ...

    def chat_tools(self, messages: list[dict], tools: list[dict], options: dict) -> ChatResult: ...

    def digest(self) -> str: ...


class FakeClient:
    """Replays scripted responses in order. Never touches the network.

    Script items: ``str`` (raw model text, may be malformed), ``dict`` (JSON-encoded as the
    structured output), ``ChatResult`` (returned as is, for tool-call turns) or an exception
    instance (raised, to simulate a crash).
    """

    def __init__(self, script: list | None = None, model: str = "fake:model", digest: str = "fake-digest"):
        self.script = list(script or [])
        self.model = model
        self._digest = digest
        self.calls: list[dict] = []

    def _next(self, kind: str, messages: list[dict], payload: Any) -> ChatResult:
        self.calls.append({"kind": kind, "messages": json.loads(json.dumps(messages, default=str)), "payload": payload})
        if not self.script:
            raise ScriptExhausted(
                f"FakeClient script exhausted: {kind} call #{len(self.calls)} has no scripted response"
            )
        item = self.script.pop(0)
        if isinstance(item, BaseException):
            raise item
        if isinstance(item, ChatResult):
            return item
        if isinstance(item, str):
            return ChatResult(content=item)
        return ChatResult(content=json.dumps(item))

    def structured(self, messages: list[dict], schema: dict, options: dict) -> ChatResult:
        return self._next("structured", messages, schema)

    def chat_tools(self, messages: list[dict], tools: list[dict], options: dict) -> ChatResult:
        return self._next("chat_tools", messages, [t["function"]["name"] for t in tools])

    def digest(self) -> str:
        return self._digest


class OllamaClient:
    """Real client over the official ``ollama`` package (structured output + native tools)."""

    def __init__(self, model: str, host: str | None = None):
        import ollama

        from .config import Settings

        self.model = model
        self._client = ollama.Client(host=host or Settings.from_env().ollama_url)

    @staticmethod
    def _opts(options: dict) -> dict:
        keys = ("temperature", "seed", "num_ctx", "num_predict")
        return {k: options[k] for k in keys if options.get(k) is not None}

    def structured(self, messages: list[dict], schema: dict, options: dict) -> ChatResult:
        start = time.perf_counter()
        resp = self._client.chat(
            model=self.model, messages=messages, format=schema, options=self._opts(options), stream=False
        )
        return ChatResult(
            content=resp.message.content or "", latency_ms=(time.perf_counter() - start) * 1000
        )

    def chat_tools(self, messages: list[dict], tools: list[dict], options: dict) -> ChatResult:
        start = time.perf_counter()
        resp = self._client.chat(
            model=self.model, messages=messages, tools=tools, options=self._opts(options), stream=False
        )
        calls = []
        for tc in resp.message.tool_calls or []:
            args = tc.function.arguments
            calls.append({"name": tc.function.name, "arguments": dict(args) if args is not None else {}})
        return ChatResult(
            content=resp.message.content or "",
            tool_calls=calls,
            latency_ms=(time.perf_counter() - start) * 1000,
        )

    def digest(self) -> str:
        """Digest recorded from /api/show, falling back to the model list."""
        info = self._client.show(self.model)
        found = getattr(info, "digest", None)
        if not found:
            for entry in self._client.list().models:
                if entry.model in (self.model, f"{self.model}:latest"):
                    found = entry.digest
        if not found:
            raise ModelDigestMissing(f"no digest reported for model {self.model!r}")
        return str(found)
