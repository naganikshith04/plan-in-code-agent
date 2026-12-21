"""The ten built-in tools. Handlers take (ctx, args) and return a structured effect."""

from __future__ import annotations

import ast
import difflib
import operator
import re
from datetime import date, timedelta

from ..config import ArmConfig
from .corpus import NOTES
from .registry import Registry, Tool, object_schema
from .sandbox import ToolError

_BIN = {
    ast.Add: operator.add,
    ast.Sub: operator.sub,
    ast.Mult: operator.mul,
    ast.Div: operator.truediv,
    ast.FloorDiv: operator.floordiv,
    ast.Mod: operator.mod,
    ast.Pow: operator.pow,
}


def norm_number(v):
    if isinstance(v, float):
        v = round(v, 10)
        if v.is_integer() and abs(v) < 1e15:
            return int(v)
    return v


def _eval(node, depth=0):
    if depth > 20:
        raise ToolError("expression is too deeply nested")
    if isinstance(node, ast.Expression):
        return _eval(node.body, depth + 1)
    if isinstance(node, ast.Constant) and type(node.value) in (int, float):
        return node.value
    if isinstance(node, ast.UnaryOp) and type(node.op) in (ast.UAdd, ast.USub):
        val = _eval(node.operand, depth + 1)
        return val if isinstance(node.op, ast.UAdd) else -val
    if isinstance(node, ast.BinOp) and type(node.op) in _BIN:
        left, right = _eval(node.left, depth + 1), _eval(node.right, depth + 1)
        if isinstance(node.op, ast.Pow) and (abs(right) > 64 or abs(left) > 1e6):
            raise ToolError("exponent too large")
        return _BIN[type(node.op)](left, right)
    raise ToolError(f"disallowed expression element: {type(node).__name__}")


def safe_calc(expression: str):
    if len(expression) > 200:
        raise ToolError("expression too long")
    try:
        tree = ast.parse(expression.strip(), mode="eval")
    except SyntaxError as exc:
        raise ToolError(f"invalid expression: {exc.msg}") from exc
    return norm_number(_eval(tree))


def calc(ctx, args):
    return {"value": safe_calc(args["expression"]), "changed": False, "diff": None}


_LEN = {"mm": 0.001, "cm": 0.01, "m": 1.0, "km": 1000.0, "in": 0.0254, "ft": 0.3048, "mi": 1609.344}
_MASS = {"g": 0.001, "kg": 1.0, "oz": 0.028349523125, "lb": 0.45359237}
_VOL = {"ml": 0.001, "l": 1.0, "gal": 3.785411784}
_TEMP = {"c", "f", "k"}
UNITS = sorted({*_LEN, *_MASS, *_VOL, *_TEMP})


def _to_kelvin(v, u):
    return {"c": v + 273.15, "f": (v - 32) * 5 / 9 + 273.15, "k": v}[u]


def _from_kelvin(k, u):
    return {"c": k - 273.15, "f": (k - 273.15) * 9 / 5 + 32, "k": k}[u]


def convert_units(ctx, args):
    value, src, dst = args["value"], args["from_unit"], args["to_unit"]
    for table in (_LEN, _MASS, _VOL):
        if src in table and dst in table:
            out = value * table[src] / table[dst]
            break
    else:
        if src in _TEMP and dst in _TEMP:
            out = _from_kelvin(_to_kelvin(value, src), dst)
        else:
            raise ToolError(f"cannot convert {src} to {dst}")
    return {"value": norm_number(round(out, 6)), "changed": False, "diff": None}


def _parse_date(text: str) -> date:
    try:
        return date.fromisoformat(text)
    except ValueError as exc:
        raise ToolError(f"invalid date {text!r}") from exc


def date_add(ctx, args):
    try:
        out = _parse_date(args["date"]) + timedelta(days=int(args["days"]))
    except OverflowError as exc:
        raise ToolError("date out of range") from exc
    return {"value": out.isoformat(), "changed": False, "diff": None}


def date_diff(ctx, args):
    days = (_parse_date(args["end"]) - _parse_date(args["start"])).days
    return {"value": days, "changed": False, "diff": None}


def read_file(ctx, args):
    return {"value": ctx.sandbox.read(args["path"]), "path": args["path"], "changed": False, "diff": None}


def write_file(ctx, args):
    old = ctx.sandbox.write(args["path"], args["content"])
    diff = "\n".join(
        difflib.unified_diff((old or "").splitlines(), args["content"].splitlines(), "before", "after", lineterm="")
    )
    return {"value": args["content"], "path": args["path"], "changed": old != args["content"], "diff": diff[:500]}


def list_files(ctx, args):
    return {"value": ctx.sandbox.list(), "changed": False, "diff": None}


def kv_get(ctx, args):
    if args["key"] not in ctx.kv:
        raise ToolError(f"key not found: {args['key']}")
    return {"value": ctx.kv[args["key"]], "key": args["key"], "changed": False, "diff": None}


def kv_set(ctx, args):
    key, value = args["key"], args["value"]
    old = ctx.kv.get(key)
    ctx.kv[key] = value
    return {"value": value, "key": key, "changed": old != value, "diff": f"{key}: {old!r} -> {value!r}"}


_STOP = {"the", "and", "for", "about", "note", "notes", "find", "search", "with", "that", "its"}


def search_notes(ctx, args):
    words = {w for w in re.findall(r"[a-z0-9]+", args["query"].lower()) if len(w) >= 3 and w not in _STOP}
    best, best_score = None, 0
    for note in NOTES:
        score = len(words & set(re.findall(r"[a-z0-9]+", note["text"].lower())))
        if score > best_score:
            best, best_score = note, score
    if best is None:
        raise ToolError("no matching note")
    return {"value": best["text"], "note_id": best["id"], "changed": False, "diff": None}


_PATH = {"type": "string", "minLength": 1, "maxLength": 200}
_DATE = {"type": "string", "pattern": r"^\d{4}-\d{2}-\d{2}$"}


def build_registry(cfg: ArmConfig | None = None) -> Registry:
    cfg = cfg or ArmConfig()
    reg = Registry(timeout_s=cfg.tool_timeout_s, output_cap=cfg.tool_output_cap)
    unit = {"type": "string", "enum": UNITS}
    for name, desc, schema, fn in [
        ("calc", "Evaluate an arithmetic expression (+ - * / // % **, parentheses, numbers).",
         object_schema({"expression": {"type": "string", "minLength": 1, "maxLength": 200}}), calc),
        ("convert_units", "Convert a number between units (length, mass, volume, temperature c/f/k).",
         object_schema({"value": {"type": "number"}, "from_unit": unit, "to_unit": unit}), convert_units),
        ("date_add", "Add a number of days to an ISO date (YYYY-MM-DD) and return the new date.",
         object_schema({"date": _DATE, "days": {"type": "integer", "minimum": -36500, "maximum": 36500}}), date_add),
        ("date_diff", "Return the number of days from start to end (both ISO dates).",
         object_schema({"start": _DATE, "end": _DATE}), date_diff),
        ("read_file", "Read a text file from the sandbox.", object_schema({"path": _PATH}), read_file),
        ("write_file", "Write (create or overwrite) a text file in the sandbox.",
         object_schema({"path": _PATH, "content": {"type": "string", "maxLength": 10000}}), write_file),
        ("list_files", "List files in the sandbox.", object_schema({}), list_files),
        ("kv_get", "Read a value from the key-value store.",
         object_schema({"key": {"type": "string", "minLength": 1, "maxLength": 100}}), kv_get),
        ("kv_set", "Store a string value under a key in the key-value store.",
         object_schema({"key": {"type": "string", "minLength": 1, "maxLength": 100},
                        "value": {"type": "string", "maxLength": 1000}}), kv_set),
        ("search_notes", "Search the bundled local notes and return the best matching note text.",
         object_schema({"query": {"type": "string", "minLength": 2, "maxLength": 200}}), search_notes),
    ]:
        reg.register(Tool(name, desc, schema, fn))
    return reg
