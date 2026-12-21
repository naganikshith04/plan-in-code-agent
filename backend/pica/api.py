"""FastAPI service: start runs, stream the live trace over SSE, serve eval results."""

from __future__ import annotations

import asyncio
import json
from concurrent.futures import ThreadPoolExecutor
from typing import Callable, Literal

from fastapi import Depends, FastAPI, Query, Request
from fastapi.exceptions import RequestValidationError
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import JSONResponse
from pydantic import BaseModel, Field
from sse_starlette.sse import EventSourceResponse

from .baseline import ModelOwnedLoop
from .config import ArmConfig, Settings
from .eval.tasks import load_tasks
from .executor import CodeOwnedExecutor
from .ollama_client import LLMClient, OllamaClient
from .planner import plan_for
from .recorder import Recorder
from .store import Store
from .tools import ToolContext, build_registry

MAX_BODY_BYTES = 16_384
HEARTBEAT_S = 10.0
POLL_S = 0.05


class ApiError(Exception):
    def __init__(self, status: int, code: str, message: str):
        self.status, self.code, self.message = status, code, message


class RunRequest(BaseModel):
    task: str | None = Field(default=None, min_length=3, max_length=2000)
    task_id: str | None = Field(default=None, max_length=32)
    arm: Literal["code", "model"]
    model: str = Field(min_length=1, max_length=100)
    temperature: float = Field(default=0.0, ge=0.0, le=1.5)
    seed: int = Field(default=0, ge=0, le=2**31 - 1)


def envelope(status: int, code: str, message: str, details=None) -> JSONResponse:
    body = {"error": {"code": code, "message": message}}
    if details is not None:
        body["error"]["details"] = details
    return JSONResponse(status_code=status, content=body)


async def event_stream(store: Store, run_id: int, heartbeat_s: float = HEARTBEAT_S, poll_s: float = POLL_S):
    """Yield stored events as they appear; a heartbeat when idle; stop after run_done."""
    last, idle = -1, 0.0

    def frame(ev: dict) -> dict:
        return {"id": str(ev["seq"]), "event": ev["type"], "data": json.dumps(ev)}

    try:
        while True:
            events = store.events_after(run_id, last)
            for ev in events:
                last, idle = ev["seq"], 0.0
                yield frame(ev)
            if events and events[-1]["type"] == "run_done":
                return
            run = store.get_run(run_id)
            if run is None or run["status"] != "running":
                for ev in store.events_after(run_id, last):  # events written just before the status flipped
                    yield frame(ev)
                return
            await asyncio.sleep(poll_s)
            idle += poll_s
            if idle >= heartbeat_s:
                idle = 0.0
                yield {"event": "heartbeat", "data": "{}"}
    finally:
        pass  # client disconnects cancel this generator; the run itself continues in its worker thread


def create_app(settings: Settings | None = None, client_factory: Callable[..., LLMClient] | None = None,
               db_path=None) -> FastAPI:
    settings = settings or Settings.from_env()
    store = Store(db_path or settings.db_path)
    store.mark_crashed(0.0)  # anything still 'running' at startup belongs to a dead process
    pool = ThreadPoolExecutor(max_workers=4, thread_name_prefix="pica-run")
    factory = client_factory or (lambda model, temperature, seed: OllamaClient(model, settings.ollama_url))

    app = FastAPI(title="pica", version="0.1.0")
    app.state.store, app.state.pool, app.state.settings = store, pool, settings
    app.add_middleware(
        CORSMiddleware, allow_origins=[settings.cors_origin], allow_methods=["GET", "POST"], allow_headers=["Content-Type"]
    )

    async def limit_body(request: Request) -> None:
        length = request.headers.get("content-length")
        if length and length.isdigit() and int(length) > MAX_BODY_BYTES:
            raise ApiError(413, "payload_too_large", f"request body exceeds {MAX_BODY_BYTES} bytes")

    @app.exception_handler(ApiError)
    async def _api_error(_: Request, exc: ApiError):
        return envelope(exc.status, exc.code, exc.message)

    @app.exception_handler(RequestValidationError)
    async def _validation(_: Request, exc: RequestValidationError):
        details = [{"loc": [str(p) for p in e["loc"]], "msg": e["msg"]} for e in exc.errors()]
        return envelope(422, "validation_error", "request validation failed", details)

    def job(run_id: int, req: RunRequest, text: str, seed_state: dict) -> None:
        rec = Recorder(store, run_id)
        try:
            client = factory(req.model, req.temperature, req.seed)
            store.set_run(run_id, digest=client.digest())
            cfg = ArmConfig(temperature=req.temperature, seed=req.seed)
            registry = build_registry(cfg)
            with ToolContext(seed_state) as ctx:
                if req.arm == "code":
                    CodeOwnedExecutor(client, registry, cfg, rec).run(text, plan_for(text), ctx)
                else:
                    ModelOwnedLoop(client, registry, cfg, rec).run(text, ctx)
        except Exception as exc:  # noqa: BLE001 - surface any failure as a crashed run
            rec.emit("run_done", status="crashed", answer=None, error=f"{type(exc).__name__}: {exc}")
            store.crash_run(run_id)

    @app.post("/runs", status_code=202, dependencies=[Depends(limit_body)])
    async def start_run(req: RunRequest):
        if req.model not in settings.allowed_models:
            raise ApiError(422, "unknown_model", f"model {req.model!r} is not in the allowlist")
        text, seed_state = req.task, {}
        if req.task_id:
            match = next((t for t in load_tasks(settings.tasks_path) if t["id"] == req.task_id), None)
            if match is None:
                raise ApiError(404, "unknown_task", f"no task {req.task_id!r}")
            text, seed_state = match["text"], match["sandbox_seed"]
        if not text:
            raise ApiError(422, "missing_task", "provide `task` text or a `task_id`")
        run_id = store.create_run(req.task_id, req.arm, req.model, "", req.temperature, req.seed, text)
        pool.submit(job, run_id, req, text, seed_state)
        return {"run_id": run_id, "status": "running"}

    @app.get("/runs/{run_id}")
    async def get_run(run_id: int):
        run = store.get_run(run_id)
        if run is None:
            raise ApiError(404, "unknown_run", f"no run {run_id}")
        return {"run": run, "steps": store.list_steps(run_id), "tool_calls": store.list_tool_calls(run_id),
                "failures": store.list_failures(run_id)}

    @app.get("/runs/{run_id}/events")
    async def run_events(run_id: int, replay: int = Query(default=0, ge=0, le=1)):
        run = store.get_run(run_id)
        if run is None:
            raise ApiError(404, "unknown_run", f"no run {run_id}")
        if replay and run["status"] != "running":
            async def replayed():
                for ev in store.replay(run_id):
                    yield {"id": str(ev["seq"]), "event": ev["type"], "data": json.dumps(ev)}

            return EventSourceResponse(replayed(), ping=HEARTBEAT_S)
        return EventSourceResponse(event_stream(store, run_id), ping=HEARTBEAT_S)

    @app.get("/models")
    async def list_models():
        return {"models": list(settings.allowed_models)}

    @app.get("/tasks")
    async def list_tasks():
        return [{"id": t["id"], "text": t["text"], "split": t["split"], "kind_label": t["kind_label"]}
                for t in load_tasks(settings.tasks_path)]

    @app.get("/eval/summary")
    async def eval_summary():
        path = settings.results_dir / "latest.json"
        if not path.exists():
            raise ApiError(404, "no_results", "No eval results. Run the eval.")
        return json.loads(path.read_text(encoding="utf-8"))

    return app


def main() -> None:
    import uvicorn

    settings = Settings.from_env()
    uvicorn.run("pica.api:create_app", factory=True, host=settings.api_host, port=settings.api_port)


if __name__ == "__main__":
    main()
