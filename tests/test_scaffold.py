"""T1: scaffold, config, clients, offline guarantees."""

import socket

import pytest

from pica.config import ArmConfig, Settings
from pica.ollama_client import ChatResult, FakeClient, LLMClient, ScriptExhausted, tool_call


def test_package_imports():
    import pica
    import pica.api
    import pica.baseline
    import pica.eval.run
    import pica.executor
    import pica.planner
    import pica.store  # noqa: F401

    assert pica.__version__


def test_config_defaults_match_spec():
    cfg = ArmConfig()
    assert (cfg.num_ctx, cfg.retry_cap, cfg.loop_threshold, cfg.max_steps) == (8192, 3, 3, 12)
    settings = Settings.from_env()
    assert settings.ollama_url.startswith("http://127.0.0.1")
    assert settings.allowed_models[0] == settings.subject_model


def test_fake_client_replays_in_order_and_errors_when_exhausted():
    client = FakeClient(["first", {"a": 1}, ChatResult(tool_calls=[tool_call("calc", {"expression": "1+1"})])])
    assert isinstance(client, LLMClient)
    assert client.structured([], {}, {}).content == "first"
    assert client.structured([], {}, {}).content == '{"a": 1}'
    assert client.chat_tools([], [{"function": {"name": "calc"}}], {}).tool_calls[0]["name"] == "calc"
    with pytest.raises(ScriptExhausted, match="exhausted"):
        client.structured([], {}, {})


def test_fake_client_can_script_malformed_and_crashes():
    client = FakeClient(["```json\n{oops", ConnectionError("down")])
    assert client.structured([], {}, {}).content.startswith("```json")
    with pytest.raises(ConnectionError):
        client.structured([], {}, {})


def test_network_is_blocked_in_tests():
    with pytest.raises(RuntimeError, match="network access"):
        socket.socket().connect(("93.184.216.34", 80))


def test_live_marker_is_deselected_by_default():
    from configparser import ConfigParser
    from pathlib import Path

    cp = ConfigParser()
    cp.read(Path(__file__).resolve().parents[1] / "pytest.ini", encoding="utf-8")
    assert "not live" in cp["pytest"]["addopts"]
    assert "live" in cp["pytest"]["markers"]


@pytest.mark.live
def test_live_placeholder_never_runs_by_default():
    raise AssertionError("live tests must be deselected unless -m live is passed")
