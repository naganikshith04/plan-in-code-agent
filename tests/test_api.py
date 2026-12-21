"""T7: FastAPI + SSE, offline with FakeClient."""

import asyncio
import json
import re

import httpx
import pytest

from pica.api import create_app, event_stream
from pica.config import Settings
from pica.ollama_client import FakeClient

TASK = "Store the value 42 under the key 'answer' and then read it back."
SCRIPT = ['{"key": "answer"}', '{"key": "answer", "value": "42"}']


def make_app(tmp_path, script=SCRIPT):
    settings = Settings.from_env()
    return create_app(settings, lambda model, temperature, seed: FakeClient(list(script)), tmp_path / "api.sqlite3")


def client_for(app):
    return httpx.AsyncClient(transport=httpx.ASGITransport(app=app), base_url="http://test")


def parse_sse(text):
    events = []
    for block in re.split(r"\r?\n\r?\n", text):
        fields = dict(line.split(": ", 1) for line in block.splitlines() if ": " in line)
        if "event" in fields:
            events.append((fields["event"], json.loads(fields["data"])))
    return events


async def start(c, **extra):
    body = {"task": TASK, "arm": "code", "model": Settings.from_env().subject_model, **extra}
    resp = await c.post("/runs", json=body)
    assert resp.status_code == 202, resp.text
    return resp.json()["run_id"]


async def wait_done(c, run_id):
    for _ in range(200):
        if (await c.get(f"/runs/{run_id}")).json()["run"]["status"] != "running":
            return
        await asyncio.sleep(0.02)
    raise AssertionError("run did not finish")


async def test_stream_order_and_log_match(tmp_path):
    app = make_app(tmp_path)
    async with client_for(app) as c:
        run_id = await start(c)
        resp = await c.get(f"/runs/{run_id}/events")
        events = parse_sse(resp.text)
        types = [t for t, _ in events if t != "heartbeat"]
        assert types == ["run_started", "step_started", "attempt", "validation_error", "attempt", "step_done",
                         "step_started", "attempt", "step_done", "run_done"]
        assert events[-1][1]["status"] == "ok" and events[-1][1]["answer"] == "42"
        await wait_done(c, run_id)
        detail = (await c.get(f"/runs/{run_id}")).json()
        assert len(detail["tool_calls"]) == 3 and detail["failures"][0]["kind"] == "schema_violation"


async def test_replay_equals_live(tmp_path):
    app = make_app(tmp_path)
    async with client_for(app) as c:
        run_id = await start(c)
        live = parse_sse((await c.get(f"/runs/{run_id}/events")).text)
        await wait_done(c, run_id)
        replay = parse_sse((await c.get(f"/runs/{run_id}/events?replay=1")).text)
        assert replay == live and replay


async def test_heartbeat_emitted_while_idle(tmp_path):
    app = make_app(tmp_path)
    store = app.state.store
    run_id = store.create_run(None, "code", "m", "", 0.0, 0)  # stays 'running': nothing is executing it
    stream = event_stream(store, run_id, heartbeat_s=0.05, poll_s=0.01)
    first = await asyncio.wait_for(stream.__anext__(), timeout=2)
    assert first["event"] == "heartbeat"
    await stream.aclose()
    store.crash_run(run_id)


async def test_closed_client_does_not_leak_the_run(tmp_path):
    app = make_app(tmp_path)
    async with client_for(app) as c:
        run_id = await start(c)
        # read nothing from the stream, then go away
        await wait_done(c, run_id)
        assert (await c.get(f"/runs/{run_id}")).json()["run"]["status"] == "ok"
    assert app.state.store.get_run(run_id)["status"] != "running"


async def test_errors_use_typed_envelope(tmp_path):
    app = make_app(tmp_path)
    async with client_for(app) as c:
        missing = await c.get("/runs/999")
        assert missing.status_code == 404 and missing.json()["error"]["code"] == "unknown_run"
        bad_model = await c.post("/runs", json={"task": TASK, "arm": "code", "model": "not-a-model"})
        assert bad_model.status_code == 422 and bad_model.json()["error"]["code"] == "unknown_model"
        bad_arm = await c.post("/runs", json={"task": TASK, "arm": "wizard", "model": "x"})
        assert bad_arm.status_code == 422 and bad_arm.json()["error"]["code"] == "validation_error"
        events_404 = await c.get("/runs/999/events")
        assert events_404.status_code == 404


async def test_cors_only_for_allowed_origin(tmp_path):
    app = make_app(tmp_path)
    async with client_for(app) as c:
        ok = await c.get("/tasks", headers={"Origin": "http://localhost:3000"})
        assert ok.headers["access-control-allow-origin"] == "http://localhost:3000"
        other = await c.get("/tasks", headers={"Origin": "http://evil.example"})
        assert "access-control-allow-origin" not in other.headers


async def test_tasks_and_summary_endpoints(tmp_path):
    app = make_app(tmp_path)
    async with client_for(app) as c:
        tasks = (await c.get("/tasks")).json()
        assert len(tasks) == 30 and "expected" not in tasks[0] and "gold_calls" not in tasks[0]
        summary = await c.get("/eval/summary")
        assert summary.status_code in (200, 404)


async def test_request_size_limit(tmp_path):
    app = make_app(tmp_path)
    async with client_for(app) as c:
        resp = await c.post("/runs", json={"task": "x" * 20000, "arm": "code", "model": "m"})
        assert resp.status_code == 413 and resp.json()["error"]["code"] == "payload_too_large"
