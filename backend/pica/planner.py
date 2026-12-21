"""Code owns the plan: typed step graph, generic templates, keyword router.

Tool results are data. Nothing in this module (or the executor) ever edits a plan
based on what a tool returned.
"""

from __future__ import annotations

import re
from typing import Any, Callable, Literal, Union

from jsonschema import Draft202012Validator
from pydantic import BaseModel, Field

from .tools.registry import Registry

REF_RE = re.compile(r"^\$[A-Za-z][A-Za-z0-9_]*(?:\.[A-Za-z0-9_]+)*$")


class PlanError(ValueError):
    def __init__(self, kind: str, message: str):
        super().__init__(f"{kind}: {message}")
        self.kind = kind
        self.message = message


class RefError(PlanError):
    def __init__(self, message: str):
        super().__init__("bad_ref", message)


class Unbound(BaseModel):
    """An argument the model must fill in from the task text."""

    unbound: Literal[True] = True
    hint: str = ""


InputValue = Union[Unbound, str, int, float, bool]


class Step(BaseModel):
    id: str
    tool: str
    inputs: dict[str, InputValue] = Field(default_factory=dict)
    depends_on: list[str] = Field(default_factory=list)


class Plan(BaseModel):
    template: str = ""
    steps: list[Step] = Field(default_factory=list)


def is_ref(value: Any) -> bool:
    return isinstance(value, str) and bool(REF_RE.match(value))


def ref_source(ref: str) -> str:
    return ref[1:].split(".")[0]


def deps_of(step: Step) -> list[str]:
    seen = list(step.depends_on)
    for value in step.inputs.values():
        if is_ref(value) and ref_source(value) not in seen:
            seen.append(ref_source(value))
    return seen


def resolve_ref(ref: str, results: dict[str, dict]) -> Any:
    parts = ref[1:].split(".")
    if parts[0] not in results:
        raise RefError(f"{ref} points at a step with no result")
    cur: Any = results[parts[0]]
    for part in parts[1:]:
        try:
            cur = cur[int(part)] if isinstance(cur, list) else cur[part]
        except (KeyError, IndexError, ValueError, TypeError) as exc:
            raise RefError(f"{ref}: path segment {part!r} not found") from exc
    return cur


def topo_order(plan: Plan) -> list[Step]:
    by_id = {s.id: s for s in plan.steps}
    indeg = {s.id: len([d for d in deps_of(s) if d in by_id]) for s in plan.steps}
    order: list[Step] = []
    ready = [s.id for s in plan.steps if indeg[s.id] == 0]
    while ready:
        sid = ready.pop(0)
        order.append(by_id[sid])
        for s in plan.steps:
            if sid in deps_of(s):
                indeg[s.id] -= 1
                if indeg[s.id] == 0:
                    ready.append(s.id)
    if len(order) != len(plan.steps):
        stuck = sorted(i for i, n in indeg.items() if n > 0)
        raise PlanError("cycle", f"dependency cycle among steps {stuck}")
    return order


def validate_plan(plan: Plan, registry: Registry) -> None:
    ids = [s.id for s in plan.steps]
    if len(set(ids)) != len(ids):
        raise PlanError("duplicate_id", "step ids must be unique")
    known = set(ids)
    for s in plan.steps:
        if registry.get(s.tool) is None:
            raise PlanError("unknown_tool", f"step {s.id}: unknown tool `{s.tool}`")
    for s in plan.steps:
        for dep in deps_of(s):
            if dep not in known:
                raise PlanError("dangling_ref", f"step {s.id}: `{dep}` does not resolve to any step")
    topo_order(plan)
    pos = {sid: i for i, sid in enumerate(ids)}
    for s in plan.steps:
        for dep in deps_of(s):
            if pos[dep] >= pos[s.id]:
                raise PlanError("dangling_ref", f"step {s.id}: `{dep}` is not an earlier step")
    for s in plan.steps:
        schema = registry.get(s.tool).schema
        props = schema["properties"]
        for key, value in s.inputs.items():
            if key not in props:
                raise PlanError("schema", f"step {s.id}: `{key}` is not an input of `{s.tool}`")
            if isinstance(value, Unbound) or is_ref(value):
                continue
            errors = list(Draft202012Validator(props[key]).iter_errors(value))
            if errors:
                raise PlanError("schema", f"step {s.id}: literal for `{key}` violates the schema: {errors[0].message}")
        for req in schema.get("required", []):
            if req not in s.inputs:
                raise PlanError("schema", f"step {s.id}: required input `{req}` is neither bound nor unbound")


def _u(hint: str) -> Unbound:
    return Unbound(hint=hint)


def _t(name: str, steps: list[Step]) -> Callable[[], Plan]:
    return lambda: Plan(template=name, steps=[s.model_copy(deep=True) for s in steps])


TEMPLATES: dict[str, Callable[[], Plan]] = {
    "lookup-then-compute": _t("lookup-then-compute", [
        Step(id="s1", tool="kv_get", inputs={"key": _u("the key named in the task")}),
        Step(id="s2", tool="calc", depends_on=["s1"],
             inputs={"expression": _u("arithmetic expression using the looked-up value")}),
    ]),
    "read-transform-write": _t("read-transform-write", [
        Step(id="s1", tool="read_file", inputs={"path": _u("the file to read")}),
        Step(id="s2", tool="write_file", depends_on=["s1"], inputs={
            "path": _u("the file to write"),
            "content": _u("the transformed text to write, derived from the file just read"),
        }),
    ]),
    "multi-read-aggregate": _t("multi-read-aggregate", [
        Step(id="s1", tool="read_file", inputs={"path": _u("the first file path named in the task")}),
        Step(id="s2", tool="read_file", inputs={"path": _u("the second file path named in the task")}),
        Step(id="s3", tool="calc", depends_on=["s1", "s2"],
             inputs={"expression": _u("arithmetic expression combining the contents of both files")}),
    ]),
    "convert-chain": _t("convert-chain", [
        Step(id="s1", tool="convert_units", inputs={
            "value": _u("the starting number"), "from_unit": _u("the starting unit"),
            "to_unit": _u("the first target unit")}),
        Step(id="s2", tool="convert_units", inputs={
            "value": "$s1.value", "from_unit": _u("the first target unit"),
            "to_unit": _u("the final target unit")}),
    ]),
    "date-arithmetic": _t("date-arithmetic", [
        Step(id="s1", tool="date_add", inputs={"date": _u("the starting date"), "days": _u("days to add")}),
        Step(id="s2", tool="date_diff", inputs={"start": _u("the reference start date"), "end": "$s1.value"}),
    ]),
    "kv-roundtrip": _t("kv-roundtrip", [
        Step(id="s1", tool="kv_set", inputs={"key": _u("the key named in the task"), "value": _u("the value to store")}),
        Step(id="s2", tool="kv_get", inputs={"key": "$s1.key"}),
    ]),
    "search-then-calc": _t("search-then-calc", [
        Step(id="s1", tool="search_notes", inputs={"query": _u("keywords naming the note to find")}),
        Step(id="s2", tool="calc", depends_on=["s1"],
             inputs={"expression": _u("arithmetic expression using numbers from the note")}),
    ]),
    "refuse": _t("refuse", []),
}

_DATE = re.compile(r"\b\d{4}-\d{2}-\d{2}\b")
_FILE = re.compile(r"\b[\w.-]+\.(?:txt|csv|json|md)\b")


def route(text: str) -> str | None:
    """Deterministic keyword/regex router. Returns a template name or None."""
    t = text.lower()
    nfiles = len(set(_FILE.findall(t)))
    if _DATE.search(t) and re.search(r"\bdays?\b", t):
        return "date-arithmetic"
    if re.search(r"\bconvert\b", t) and re.search(r"\d", t) and re.search(r"\bthen\b", t):
        return "convert-chain"
    if re.search(r"\bnotes?\b", t) and re.search(r"\b(find|search|look up)\b", t):
        return "search-then-calc"
    if re.search(r"\b(store|save)\b", t) and re.search(r"\bkey\b", t) and re.search(r"\bback\b", t):
        return "kv-roundtrip"
    if re.search(r"\b(stored under|value (?:of|for|under) the key|look up the key|read the key)\b", t):
        return "lookup-then-compute"
    if nfiles >= 1 and re.search(r"\b(save|write)\b", t):
        return "read-transform-write"
    if nfiles >= 2:
        return "multi-read-aggregate"
    return None


def plan_for(text: str) -> Plan:
    return TEMPLATES[route(text) or "refuse"]()
