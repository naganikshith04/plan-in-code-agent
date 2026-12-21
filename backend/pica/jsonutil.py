"""Small helpers for model text: JSON extraction and the ANSWER/REFUSE protocol."""

from __future__ import annotations

import json
import re
from typing import Any


def extract_json(raw: str) -> dict:
    """Strip code fences and trailing prose, return the first JSON object."""
    text = (raw or "").strip()
    fenced = re.search(r"```(?:json)?\s*(.*?)```", text, re.S | re.I)
    if fenced:
        text = fenced.group(1).strip()
    start = text.find("{")
    if start < 0:
        raise ValueError("no JSON object found in the reply")
    try:
        obj, _ = json.JSONDecoder().raw_decode(text[start:])
    except json.JSONDecodeError as exc:
        raise ValueError(f"invalid JSON: {exc.msg}") from exc
    if not isinstance(obj, dict):
        raise ValueError("the JSON reply must be an object")
    return obj


def fmt_answer(value: Any) -> str:
    if isinstance(value, bool):
        return str(value).lower()
    if isinstance(value, float):
        value = round(value, 10)
        if value.is_integer():
            return str(int(value))
        return str(value)
    if isinstance(value, (dict, list)):
        return json.dumps(value, sort_keys=True)
    return str(value)


def parse_answer(content: str) -> str | None:
    """Parse the last ``ANSWER:`` / ``REFUSE:`` line. Returns None when neither is present."""
    found = re.findall(r"^\s*(ANSWER|REFUSE)\s*:\s*(.*)$", content or "", re.M | re.I)
    if not found:
        return None
    marker, rest = found[-1]
    if marker.upper() == "REFUSE":
        return "REFUSE"
    value = rest.strip().strip("`\"'")
    if re.fullmatch(r"-?\d+(\.\d+)?\.", value):
        value = value[:-1]
    return value
