"""T2: tool registry, validation, sandbox."""

import json
import os

import pytest
from jsonschema import Draft202012Validator

from pica.tools import RegistrationError, Tool, ToolContext, ToolError, ToolTimeout, build_registry
from pica.tools.registry import Registry, object_schema


def test_all_tools_register_with_valid_schemas(registry):
    assert set(registry.names()) == {
        "calc", "convert_units", "date_add", "date_diff", "read_file", "write_file", "list_files",
        "kv_get", "kv_set", "search_notes",
    }
    for tool in registry.ollama_schemas():
        Draft202012Validator.check_schema(tool["function"]["parameters"])


def test_invalid_schema_rejected_at_registration():
    reg = Registry()
    with pytest.raises(RegistrationError):
        reg.register(Tool("bad", "x", {"type": "object", "properties": {"a": {"type": "nonsense"}}}, lambda c, a: {}))
    with pytest.raises(RegistrationError):
        reg.register(Tool("nested", "x", object_schema({"a": {"type": "object"}}), lambda c, a: {}))


def test_ollama_export_shape_round_trips(registry):
    exported = registry.ollama_schemas()
    again = json.loads(json.dumps(exported))
    assert again == exported
    for item in again:
        assert item["type"] == "function"
        assert set(item["function"]) == {"name", "description", "parameters"}


def test_sandbox_escapes_rejected():
    with ToolContext() as ctx:
        for bad in ["../x", "a/../../x", "/etc/passwd", "C:\\Windows\\x", "C:/x", "\\\\server\\share\\x", "d:x"]:
            with pytest.raises(ToolError):
                ctx.sandbox.resolve(bad)


def test_symlink_rejected(tmp_path):
    with ToolContext() as ctx:
        target = tmp_path / "outside.txt"
        target.write_text("secret", encoding="utf-8")
        link = ctx.sandbox.root / "link.txt"
        try:
            os.symlink(target, link)
        except (OSError, NotImplementedError):
            pytest.skip("symlinks unavailable")
        with pytest.raises(ToolError, match="symlink"):
            ctx.sandbox.read("link.txt")


def test_calc_rejects_non_arithmetic(registry):
    with ToolContext() as ctx:
        for bad in ['__import__("os")', "(1).__class__", "[1,2]", "a + 1", "'x' * 3", "2 ** 9999"]:
            with pytest.raises(ToolError):
                registry.call("calc", {"expression": bad}, ctx)
        assert registry.call("calc", {"expression": "(10 + 20) / 2"}, ctx)["value"] == 15


def test_tool_results_are_structured_effects(registry):
    with ToolContext() as ctx:
        out = registry.call("write_file", {"path": "a.txt", "content": "hi"}, ctx)
        assert out["changed"] is True and "diff" in out and out["value"] == "hi"
        again = registry.call("write_file", {"path": "a.txt", "content": "hi"}, ctx)
        assert again["changed"] is False
        assert registry.call("kv_set", {"key": "k", "value": "v"}, ctx)["changed"] is True
        assert registry.call("list_files", {}, ctx)["value"] == ["a.txt"]


def test_unit_and_date_tools(registry):
    with ToolContext() as ctx:
        assert registry.call("convert_units", {"value": 10, "from_unit": "mi", "to_unit": "km"}, ctx)["value"] == 16.09344
        assert registry.call("convert_units", {"value": 100, "from_unit": "c", "to_unit": "f"}, ctx)["value"] == 212
        assert registry.call("date_add", {"date": "2024-01-15", "days": 45}, ctx)["value"] == "2024-02-29"
        assert registry.call("date_diff", {"start": "2024-02-01", "end": "2024-02-29"}, ctx)["value"] == 28
        assert "58 floors" in registry.call("search_notes", {"query": "Meridian Tower"}, ctx)["value"]


def test_validation_error_kinds(registry):
    missing = registry.validate_args("write_file", {"path": "a.txt"})
    assert [(i.path, i.kind) for i in missing.errors] == [("content", "missing_required")]
    wrong = registry.validate_args("date_add", {"date": "2024-01-01", "days": "many"})
    assert wrong.errors[0].kind == "wrong_type" and wrong.errors[0].path == "days"
    extra = registry.validate_args("kv_get", {"key": "a", "bonus": 1})
    assert [(i.path, i.kind) for i in extra.errors] == [("bonus", "extra_field")]
    bad_value = registry.validate_args("convert_units", {"value": 1, "from_unit": "parsec", "to_unit": "m"})
    assert bad_value.errors[0].kind == "invalid_value"
    assert registry.validate_args("nope", {}).errors[0].kind == "unknown_tool"


def test_retry_message_names_the_field(registry):
    msg = registry.validate_args("write_file", {"path": "a.txt"}).retry_message()
    assert "`content`" in msg and "required" in msg and "\n" not in msg


def test_coercion_is_logged_and_not_clean(registry):
    result = registry.validate_args("date_add", {"date": "2024-01-01", "days": "5"})
    assert result.ok and result.args["days"] == 5
    assert result.coercions and result.coercions[0]["path"] == "days"
    assert not result.clean
    assert registry.validate_args("date_add", {"date": "2024-01-01", "days": 5}).clean


def test_output_is_truncated_at_cap():
    reg = Registry(output_cap=100)
    reg.register(Tool("big", "x", object_schema({}), lambda ctx, a: {"value": "x" * 5000}))
    out = reg.call("big", {}, None)
    assert out["truncated"] is True and len(out["value"]) <= 100


def test_timeout_stops_waiting_for_slow_tool():
    import time

    reg = Registry(timeout_s=0.1)
    reg.register(Tool("slow", "x", object_schema({}), lambda ctx, a: time.sleep(1) or {"value": 1}))
    with pytest.raises(ToolTimeout):
        reg.call("slow", {}, None)
