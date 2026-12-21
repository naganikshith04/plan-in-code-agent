import socket
import sys
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "backend"))

_LOOPBACK = {"127.0.0.1", "::1", "localhost"}
_real_connect = socket.socket.connect


@pytest.fixture(autouse=True)
def no_network(monkeypatch):
    """Tests are fully offline: any non-loopback connect fails loudly."""

    def guarded(self, address):
        host = address[0] if isinstance(address, tuple) else address
        if isinstance(host, str) and host not in _LOOPBACK and not host.startswith("/"):
            raise RuntimeError(f"network access attempted in a test: {address!r}")
        return _real_connect(self, address)

    monkeypatch.setattr(socket.socket, "connect", guarded)


@pytest.fixture
def registry():
    from pica.tools import build_registry

    return build_registry()


@pytest.fixture
def store(tmp_path):
    from pica.store import Store

    s = Store(tmp_path / "log.sqlite3")
    yield s
    s.close()


@pytest.fixture
def make_exec(store, registry):
    """Build (executor, recorder, client) around a scripted FakeClient."""
    from pica.config import ArmConfig
    from pica.executor import CodeOwnedExecutor
    from pica.ollama_client import FakeClient
    from pica.recorder import Recorder

    def build(script, **kwargs):
        run_id = store.create_run("t", "code", "fake", "d", 0.0, 0)
        rec = Recorder(store, run_id)
        client = FakeClient(script)
        return CodeOwnedExecutor(client, registry, ArmConfig(), rec, **kwargs), rec, client

    return build


@pytest.fixture
def make_loop(store, registry):
    from pica.baseline import ModelOwnedLoop
    from pica.config import ArmConfig
    from pica.ollama_client import FakeClient
    from pica.recorder import Recorder

    def build(script):
        run_id = store.create_run("t", "model", "fake", "d", 0.0, 0)
        rec = Recorder(store, run_id)
        client = FakeClient(script)
        return ModelOwnedLoop(client, registry, ArmConfig(), rec), rec, client

    return build
