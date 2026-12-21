"""Tool registry: flat JSON Schemas, structured validation, bounded execution."""

from __future__ import annotations

import json
import re
import threading
from dataclasses import asdict, dataclass, field
from typing import Any, Callable

from jsonschema import Draft202012Validator
from jsonschema.exceptions import SchemaError

from ..config import TOOL_OUTPUT_CAP, TOOL_TIMEOUT_S
from .sandbox import ToolError

PRIMITIVES = {"string", "number", "integer", "boolean"}


class RegistrationError(ValueError):
    pass


class ToolTimeout(ToolError):
    pass


@dataclass(frozen=True)
class Tool:
    name: str
    description: str
    schema: dict
    handler: Callable[[Any, dict], dict]


@dataclass
class Issue:
    path: str
    message: str
    kind: str  # missing_required | wrong_type | extra_field | invalid_value | unknown_tool


@dataclass
class ValidationResult:
    ok: bool
    args: dict
    errors: list[Issue] = field(default_factory=list)
    coercions: list[dict] = field(default_factory=list)
    tool: str = ""

    @property
    def clean(self) -> bool:
        return self.ok and not self.coercions

    def retry_message(self) -> str:
        parts = [f"`{i.path}` {i.message}" if i.path else i.message for i in self.errors]
        return f"Invalid arguments for `{self.tool}`: " + "; ".join(parts) + ". Reply with corrected JSON only."

    def error_dicts(self) -> list[dict]:
        return [asdict(i) for i in self.errors]


def object_schema(properties: dict, required: list[str] | None = None) -> dict:
    return {
        "type": "object",
        "properties": properties,
        "required": list(required if required is not None else properties),
        "additionalProperties": False,
    }


def _coerce(value: Any, expected: Any) -> tuple[Any, bool]:
    types = [expected] if isinstance(expected, str) else list(expected)
    if isinstance(value, bool):
        return value, False
    for t in types:
        if t == "integer":
            if isinstance(value, str) and re.fullmatch(r"\s*-?\d+\s*", value):
                return int(value), True
            if isinstance(value, float) and value.is_integer():
                return int(value), True
        elif t == "number" and isinstance(value, str):
            try:
                num = float(value)
            except ValueError:
                continue
            return (int(num) if re.fullmatch(r"\s*-?\d+\s*", value) else num), True
        elif t == "string" and isinstance(value, (int, float)):
            return json.dumps(value), True
    return value, False


def _run_with_timeout(fn: Callable[[], Any], timeout_s: float) -> Any:
    box: dict = {}

    def target() -> None:
        try:
            box["result"] = fn()
        except BaseException as exc:  # noqa: BLE001 - re-raised in the caller thread
            box["error"] = exc

    thread = threading.Thread(target=target, daemon=True)
    thread.start()
    thread.join(timeout_s)
    if thread.is_alive():
        raise ToolTimeout(f"tool timed out after {timeout_s:g}s")
    if "error" in box:
        raise box["error"]
    return box["result"]


class Registry:
    def __init__(self, timeout_s: float = TOOL_TIMEOUT_S, output_cap: int = TOOL_OUTPUT_CAP):
        self._tools: dict[str, Tool] = {}
        self.timeout_s = timeout_s
        self.output_cap = output_cap

    def register(self, tool: Tool) -> None:
        if tool.name in self._tools:
            raise RegistrationError(f"tool {tool.name!r} is already registered")
        try:
            Draft202012Validator.check_schema(tool.schema)
        except SchemaError as exc:
            raise RegistrationError(f"invalid schema for {tool.name!r}: {exc.message}") from exc
        if tool.schema.get("type") != "object" or tool.schema.get("additionalProperties") is not False:
            raise RegistrationError(f"{tool.name!r}: schema must be an object with additionalProperties=false")
        for key, prop in tool.schema.get("properties", {}).items():
            if prop.get("type") not in PRIMITIVES:
                raise RegistrationError(f"{tool.name!r}: property {key!r} must be a flat primitive type")
        self._tools[tool.name] = tool

    def get(self, name: str) -> Tool | None:
        return self._tools.get(name)

    def names(self) -> list[str]:
        return list(self._tools)

    def descriptions(self) -> dict[str, str]:
        return {t.name: t.description for t in self._tools.values()}

    def ollama_schemas(self) -> list[dict]:
        return [
            {"type": "function", "function": {"name": t.name, "description": t.description, "parameters": t.schema}}
            for t in self._tools.values()
        ]

    def fill_schema(self, name: str, keys: list[str]) -> dict:
        props = self._tools[name].schema["properties"]
        return object_schema({k: props[k] for k in keys}, list(keys))

    def validate_args(self, name: str, args: Any) -> ValidationResult:
        tool = self.get(name)
        if tool is None:
            return ValidationResult(False, {}, [Issue("", f"unknown tool `{name}`", "unknown_tool")], [], name)
        if not isinstance(args, dict):
            return ValidationResult(False, {}, [Issue("", "arguments must be a JSON object", "wrong_type")], [], name)
        args = dict(args)
        validator = Draft202012Validator(tool.schema)
        coercions: list[dict] = []
        for _ in range(3):
            changed = False
            for err in validator.iter_errors(args):
                if err.validator == "type" and len(err.path) == 1:
                    key = err.path[0]
                    new, ok = _coerce(args[key], err.validator_value)
                    if ok:
                        coercions.append({"path": str(key), "from": repr(args[key]), "to": repr(new)})
                        args[key] = new
                        changed = True
            if not changed:
                break
        issues: dict[tuple[str, str], Issue] = {}
        props = tool.schema.get("properties", {})
        for err in validator.iter_errors(args):
            path = ".".join(str(p) for p in err.path)
            if err.validator == "required":
                for key in err.validator_value:
                    if key not in args:
                        issues[(key, "missing_required")] = Issue(key, "is required", "missing_required")
            elif err.validator == "additionalProperties":
                for key in args:
                    if key not in props:
                        issues[(key, "extra_field")] = Issue(key, "is not an allowed field", "extra_field")
            elif err.validator == "type":
                got = type(err.instance).__name__
                issues[(path, "wrong_type")] = Issue(path, f"must be {err.validator_value}, got {got}", "wrong_type")
            else:
                issues[(path, "invalid_value")] = Issue(path, err.message, "invalid_value")
        errors = sorted(issues.values(), key=lambda i: (i.path, i.kind))
        return ValidationResult(not errors, args, errors, coercions, name)

    def _cap(self, result: dict) -> dict:
        if len(json.dumps(result, default=str)) <= self.output_cap:
            return result
        return {
            "value": str(result.get("value", ""))[: self.output_cap],
            "changed": bool(result.get("changed", False)),
            "diff": None,
            "truncated": True,
        }

    def call(self, name: str, args: dict, ctx: Any) -> dict:
        tool = self.get(name)
        if tool is None:
            raise ToolError(f"unknown tool `{name}`")
        try:
            result = _run_with_timeout(lambda: tool.handler(ctx, args), self.timeout_s)
        except ToolError:
            raise
        except Exception as exc:  # noqa: BLE001 - any handler failure becomes a tool_error
            raise ToolError(f"{type(exc).__name__}: {exc}") from exc
        if not isinstance(result, dict) or "value" not in result:
            raise ToolError("tool returned a malformed result")
        result.setdefault("changed", False)
        result.setdefault("diff", None)
        return self._cap(result)
