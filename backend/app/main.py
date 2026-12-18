"""FastAPI server: runs the LangGraph pipeline in background tasks and streams events (SSE).

Importing this module has no side effects; every DB, checkpointer and health check is opened
in the app lifespan. Start it with `python -m backend.app`.
"""

from __future__ import annotations

import asyncio
import json
import logging
import os
import secrets
import sys
import uuid
from collections.abc import AsyncIterator
from contextlib import asynccontextmanager
from pathlib import Path
from types import SimpleNamespace
from typing import Annotated, Any

from fastapi import APIRouter, Depends, FastAPI, Header, HTTPException, Query, Response
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import StreamingResponse
from langgraph.checkpoint.sqlite.aio import AsyncSqliteSaver
from langgraph.types import Command
from pydantic import BaseModel, Field
from starlette.middleware.trustedhost import TrustedHostMiddleware

from backend.app.graph import ProjectLockRegistry, RunnerFactory, build_workflow, initial_state
from backend.app.runners import AgyCliRunner, ClaudeCliRunner, CliRunner, FakeRunner
from backend.app.services import current_head, diff_snapshot, list_new_untracked, restore_snapshot
from backend.app.services.health import Probe, check_health, default_probe
from backend.app.services.presets import (
    PresetStore,
    validate_approval_mode,
    validate_max_review_loops,
    validate_role_assignments,
    validate_role_models,
)
from backend.app.services.run_store import TERMINAL_STATUSES, RunStore
from mcp_server.store import REPO_ROOT, MemoryStore

TOKEN_ENV = "CLI_ORCHESTRA_TOKEN"
ORIGIN_ENV = "CLI_ORCHESTRA_DASHBOARD_ORIGIN"
VAULT_ENV = "CLI_ORCHESTRA_VAULT_DIR"
FAKE_ENV = "CLI_ORCHESTRA_FAKE"
PING_INTERVAL_S = 15.0

log = logging.getLogger(__name__)


def _env_flag(name: str) -> bool:
    return os.environ.get(name, "").strip().lower() in ("1", "true", "yes")


def default_runner_factory(cli: str) -> CliRunner:
    return {"claude": ClaudeCliRunner, "agy": AgyCliRunner}[cli]()


class RunIn(BaseModel):
    project_dir: str
    user_request: str = Field(min_length=1, max_length=20_000)
    preset_id: str | None = None
    approval_mode: str | None = None
    role_assignments: dict[str, str] | None = None
    role_models: dict[str, str] | None = None
    fake: bool | None = None
    max_review_loops: int | None = None


class ResumeIn(BaseModel):
    action: str
    feedback: str | None = None
    rollback: bool = False


class CancelIn(BaseModel):
    rollback: bool = False


class FollowupIn(BaseModel):
    user_request: str = Field(min_length=1, max_length=20_000)
    approval_mode: str | None = None
    skip_research: bool = True


class PresetIn(BaseModel):
    id: str | None = None
    name: str
    role_assignments: dict[str, str] = Field(default_factory=dict)
    role_models: dict[str, str] = Field(default_factory=dict)
    approval_mode: str = "default"
    fake: bool = False
    max_review_loops: int = 3


def _cfg(thread_id: str) -> dict[str, Any]:
    return {"configurable": {"thread_id": thread_id}}


def _bearer(authorization: str | None) -> str | None:
    if authorization and authorization[:7].lower() == "bearer ":
        return authorization[7:].strip()
    return None


def _sse(event: dict[str, Any]) -> str:
    data = json.dumps(event, ensure_ascii=False)
    return f"id: {event['id']}\nevent: {event['type']}\ndata: {data}\n\n"


def create_app(
    *,
    data_dir: Path | None = None,
    vault_dir: Path | None = None,
    allowed_root: Path | None = None,
    token: str | None = None,
    dashboard_origin: str | None = None,
    runner_factory: RunnerFactory | None = None,
    health_probe: Probe | None = None,
    allowed_hosts: list[str] | None = None,
    check_proactor: bool = True,
) -> FastAPI:
    api_token = token or os.environ.get(TOKEN_ENV, "")
    if not api_token:
        raise ValueError(f"an API token is required (argument or {TOKEN_ENV})")
    data_dir = Path(data_dir or REPO_ROOT / ".data")
    vault_dir = Path(vault_dir or os.environ.get(VAULT_ENV) or REPO_ROOT / "memory_vault")
    origin = dashboard_origin or os.environ.get(ORIGIN_ENV, "")

    # Filled in by lifespan; route handlers only run while it is active.
    rt = SimpleNamespace(store=None, presets=None, runs=None, graphs=None, health=None)
    tasks: dict[str, asyncio.Task[None]] = {}
    locks = ProjectLockRegistry()

    @asynccontextmanager
    async def lifespan(app: FastAPI) -> AsyncIterator[None]:
        if check_proactor and sys.platform == "win32":
            if not isinstance(asyncio.get_running_loop(), asyncio.ProactorEventLoop):
                raise RuntimeError(
                    "Windows needs the Proactor event loop to start CLI subprocesses; "
                    "run uvicorn with loop='asyncio' and without --reload/--workers."
                )
        data_dir.mkdir(parents=True, exist_ok=True)
        rt.store = MemoryStore(vault_dir, allowed_root=allowed_root)
        rt.presets = PresetStore(vault_dir)
        rt.runs = RunStore(data_dir / "runs.sqlite")
        if recovered := rt.runs.mark_running_as_interrupted():
            log.warning("%d run(s) left running by a previous process -> interrupted", recovered)
        rt.health = await check_health(health_probe or default_probe)
        checkpoints = str(data_dir / "checkpoints.sqlite")
        async with AsyncSqliteSaver.from_conn_string(checkpoints) as saver:
            rt.graphs = {
                False: build_workflow(runner_factory or default_runner_factory, rt.store, saver),
                True: build_workflow(FakeRunner, rt.store, saver),
            }
            try:
                yield
            finally:
                # C7: cancelling a run task kills its CLI process tree (CliRunner.run).
                pending = list(tasks.values())
                for task in pending:
                    task.cancel()
                if pending:
                    await asyncio.wait(pending)
                rt.runs.mark_running_as_interrupted()

    app = FastAPI(title="cli-orchestra", lifespan=lifespan)
    if origin:
        app.add_middleware(
            CORSMiddleware,
            allow_origins=[origin],
            allow_methods=["GET", "POST", "PUT", "DELETE"],
            allow_headers=["Authorization", "Content-Type", "Last-Event-ID"],
        )
    app.add_middleware(
        TrustedHostMiddleware, allowed_hosts=allowed_hosts or ["127.0.0.1", "localhost"]
    )

    # --- auth -----------------------------------------------------------------------------

    def check_token(supplied: str | None) -> None:
        if not supplied or not secrets.compare_digest(supplied.encode(), api_token.encode()):
            raise HTTPException(
                401, "invalid or missing token", headers={"WWW-Authenticate": "Bearer"}
            )

    async def require_token(authorization: Annotated[str | None, Header()] = None) -> None:
        check_token(_bearer(authorization))

    async def require_token_sse(
        authorization: Annotated[str | None, Header()] = None,
        query_token: Annotated[str | None, Query(alias="token")] = None,
    ) -> None:
        # EventSource cannot set headers, so SSE also accepts ?token=.
        check_token(_bearer(authorization) or query_token)

    router = APIRouter(dependencies=[Depends(require_token)])

    # --- helpers --------------------------------------------------------------------------

    def get_run(thread_id: str) -> dict[str, Any]:
        run = rt.runs.get_run(thread_id)
        if run is None:
            raise HTTPException(404, "run not found")
        return run

    async def state_of(run: dict[str, Any]) -> tuple[dict[str, Any], Any]:
        """(checkpointed values, pending interrupt payload or None)."""
        snap = await rt.graphs[run["fake"]].aget_state(_cfg(run["thread_id"]))
        pending = snap.interrupts[0].value if snap.interrupts else None
        return snap.values or {}, pending

    def project_or_error(project_dir: str) -> Path:
        path = Path(project_dir)
        if not path.is_absolute():
            raise HTTPException(422, "project_dir must be an absolute path")
        root = rt.store.allowed_root
        if not path.resolve().is_relative_to(root):
            raise HTTPException(400, f"project_dir is outside allowed root {root}")
        try:
            return rt.store.resolve_project_dir(path)
        except ValueError as exc:
            raise HTTPException(422, str(exc)) from exc

    def with_wall(
        thread_id: str, started: float, graph_metrics: dict[str, int] | None = None
    ) -> dict[str, Any]:
        prev = rt.runs.get_run(thread_id)["metrics"]
        elapsed = int((asyncio.get_running_loop().time() - started) * 1000)
        return {
            **prev,
            **(graph_metrics or {}),
            "wall_duration_ms": int(prev.get("wall_duration_ms", 0)) + elapsed,
        }

    async def drive(thread_id: str, inp: Any) -> None:
        """One execution segment: run the graph until it pauses, finishes or fails."""
        run = rt.runs.get_run(thread_id)
        graph = rt.graphs[run["fake"]]
        config = _cfg(thread_id)
        started = asyncio.get_running_loop().time()
        append = rt.runs.append_event
        try:
            async with locks.get(run["project_dir"]):
                async for mode, chunk in graph.astream(
                    inp, config, stream_mode=["custom", "updates"]
                ):
                    if mode == "custom":
                        await append(thread_id, "runner", str(chunk.get("stage", "")), chunk)
                        continue
                    for node, update in chunk.items():
                        if node != "__interrupt__":
                            await append(thread_id, "node", node, update)
                            continue
                        for item in update:
                            value = item.value
                            kind = value.get("type", "") if isinstance(value, dict) else ""
                            await append(
                                thread_id, "interrupt", kind, {"id": item.id, "value": value}
                            )
                snap = await graph.aget_state(config)
        except asyncio.CancelledError:
            rt.runs.update_run(thread_id, metrics=with_wall(thread_id, started))
            raise  # the canceller (cancel endpoint / shutdown) sets the status
        except Exception as exc:
            log.exception("run %s failed", thread_id)
            metrics = with_wall(thread_id, started)
            rt.runs.update_run(thread_id, status="failed", metrics=metrics)
            await append(
                thread_id,
                "status",
                "",
                {"status": "failed", "error": f"{type(exc).__name__}: {exc}", "metrics": metrics},
            )
            return
        values = snap.values or {}
        metrics = with_wall(thread_id, started, values.get("metrics"))
        if snap.interrupts:
            status, extra = "paused", {"pending_interrupt": snap.interrupts[0].value}
        else:
            status = values.get("status", "")
            if status not in TERMINAL_STATUSES:
                status = "failed"
            extra = {"final_summary": values.get("final_summary", "")}
        rt.runs.update_run(thread_id, status=status, metrics=metrics)
        await append(thread_id, "status", "", {"status": status, "metrics": metrics, **extra})

    def launch(thread_id: str, inp: Any) -> asyncio.Task[None]:
        rt.runs.update_run(thread_id, status="running")
        task = asyncio.create_task(drive(thread_id, inp), name=f"run-{thread_id}")
        tasks[thread_id] = task

        def forget(done: asyncio.Task[None]) -> None:
            if tasks.get(thread_id) is done:
                del tasks[thread_id]

        task.add_done_callback(forget)
        return task

    def start_run(
        *,
        project: Path,
        user_request: str,
        approval_mode: str,
        fake: bool,
        role_assignments: dict[str, str],
        role_models: dict[str, str],
        max_review_loops: int,
        prior_context: str = "",
        skip_research: bool = False,
        parent_thread_id: str | None = None,
    ) -> dict[str, Any]:
        # No await between the check and create_run: two requests cannot both pass (C4).
        if active := rt.runs.has_active_run(project):
            raise HTTPException(
                409,
                {"message": "this project already has an active run", "thread_id": active},
            )
        thread_id = uuid.uuid4().hex
        state = initial_state(
            thread_id=thread_id,
            project_dir=str(project),
            user_request=user_request,
            approval_mode=approval_mode,  # type: ignore[arg-type]
            max_review_loops=max_review_loops,
            role_assignments=role_assignments,
            role_models=role_models,
            prior_context=prior_context,
            skip_research=skip_research,
        )
        rt.runs.create_run(
            thread_id=thread_id,
            project_dir=str(project),
            user_request=user_request,
            approval_mode=approval_mode,
            fake=fake,
            parent_thread_id=parent_thread_id,
        )
        launch(thread_id, state)
        return {"thread_id": thread_id, "status": "running"}

    async def close_cancelled(
        run: dict[str, Any], rollback: bool
    ) -> dict[str, Any]:
        """Finish a run whose graph is not running (cancelled task or interrupted run)."""
        thread_id, project = run["thread_id"], run["project_dir"]
        values, _ = await state_of(run)
        snapshot = values.get("git_snapshot")
        rolled_back, remaining = False, []
        if rollback:
            async with locks.get(project):
                rolled_back = await restore_snapshot(project, snapshot)
            if rolled_back:
                remaining = await list_new_untracked(project, snapshot)
        status = "rolled_back" if rolled_back else "aborted"
        rt.runs.update_run(thread_id, status=status)
        await rt.runs.append_event(
            thread_id,
            "status",
            "",
            {"status": status, "rolled_back": rolled_back, "remaining_untracked": remaining},
        )
        return {
            "thread_id": thread_id,
            "status": status,
            "rolled_back": rolled_back,
            "remaining_untracked": remaining,
        }

    # --- runs -----------------------------------------------------------------------------

    @router.post("/runs", status_code=202)
    async def create_run(body: RunIn) -> dict[str, Any]:
        project = project_or_error(body.project_dir)
        preset: dict[str, Any] = {}
        if body.preset_id:
            preset = rt.presets.get(body.preset_id) or {}
            if not preset:
                raise HTTPException(422, f"unknown preset {body.preset_id!r}")
        # D6: explicit value > preset > default.
        loops = body.max_review_loops
        try:
            approval_mode = validate_approval_mode(
                body.approval_mode or preset.get("approval_mode") or "default"
            )
            role_assignments = validate_role_assignments(
                {**preset.get("role_assignments", {}), **(body.role_assignments or {})}
            )
            role_models = validate_role_models(
                {**preset.get("role_models", {}), **(body.role_models or {})}
            )
            loops = validate_max_review_loops(
                loops if loops is not None else preset.get("max_review_loops", 3)
            )
        except ValueError as exc:
            raise HTTPException(422, str(exc)) from exc
        fake = (
            body.fake
            if body.fake is not None
            else (bool(preset.get("fake", False)) or _env_flag(FAKE_ENV))
        )
        return start_run(
            project=project,
            user_request=body.user_request,
            approval_mode=approval_mode,
            fake=fake,
            role_assignments=role_assignments,
            role_models=role_models,
            max_review_loops=loops,
        )

    @router.get("/runs")
    async def list_runs(
        limit: Annotated[int, Query(ge=1, le=500)] = 50, project_dir: str | None = None
    ) -> list[dict[str, Any]]:
        return rt.runs.list_runs(limit=limit, project_dir=project_dir)

    @router.get("/runs/{thread_id}")
    async def run_detail(thread_id: str) -> dict[str, Any]:
        run = get_run(thread_id)
        values, pending = await state_of(run)
        return {
            **run,
            "metrics": {**run["metrics"], **(values.get("metrics") or {})},
            "pending_interrupt": pending,
            "plan_doc": values.get("plan_doc"),
            "review_result": values.get("review_result"),
            "build_summary": values.get("build_summary", ""),
            "last_error": values.get("last_error") or {},
            "final_summary": values.get("final_summary", ""),
            "has_snapshot": bool((values.get("git_snapshot") or {}).get("head")),
        }

    @router.post("/runs/{thread_id}/resume", status_code=202)
    async def resume_run(thread_id: str, body: ResumeIn) -> dict[str, Any]:
        run = get_run(thread_id)
        if run["status"] == "interrupted":
            if body.action == "continue":
                launch(thread_id, None)  # re-runs the node that was cut off
                return {"thread_id": thread_id, "status": "running"}
            if body.action == "cancel":
                return await close_cancelled(run, body.rollback)
            raise HTTPException(422, "an interrupted run accepts only 'continue' or 'cancel'")
        if run["status"] != "paused":
            raise HTTPException(409, f"run is {run['status']}, not paused")
        _, pending = await state_of(run)
        allowed = {o.get("action") for o in (pending or {}).get("options", [])} | {"cancel"}
        if body.action not in allowed:  # D5
            raise HTTPException(422, f"action must be one of {sorted(allowed)}")
        if rt.runs.get_run(thread_id)["status"] != "paused":  # changed while awaiting
            raise HTTPException(409, "run is no longer paused")
        payload: dict[str, Any] = {"action": body.action, "rollback": body.rollback}
        if body.feedback:
            payload["feedback"] = body.feedback
        launch(thread_id, Command(resume=payload))
        return {"thread_id": thread_id, "status": "running"}

    @router.post("/runs/{thread_id}/cancel")
    async def cancel_run(thread_id: str, body: CancelIn | None = None) -> dict[str, Any]:
        rollback = bool(body and body.rollback)
        run = get_run(thread_id)
        if run["status"] == "running":
            # Cancel this run's task only; never runner.cancel(), which would hit every run.
            if task := tasks.get(thread_id):
                task.cancel()
                await asyncio.wait({task})
            run = get_run(thread_id)
            if run["status"] == "running":
                return await close_cancelled(run, rollback)
        if run["status"] == "paused":
            task = launch(thread_id, Command(resume={"action": "cancel", "rollback": rollback}))
            await asyncio.wait({task})  # finalize runs before we answer
            run = get_run(thread_id)
            rolled_back = run["status"] == "rolled_back"
            remaining: list[str] = []
            if rolled_back:
                values, _ = await state_of(run)
                snapshot = values.get("git_snapshot")
                remaining = await list_new_untracked(run["project_dir"], snapshot)
            return {
                "thread_id": thread_id,
                "status": run["status"],
                "rolled_back": rolled_back,
                "remaining_untracked": remaining,
            }
        if run["status"] == "interrupted":
            return await close_cancelled(run, rollback)
        raise HTTPException(409, f"run is already {run['status']}")

    @router.post("/runs/{thread_id}/rollback")
    async def rollback_run(thread_id: str) -> dict[str, Any]:
        run = get_run(thread_id)
        project = run["project_dir"]
        if run["status"] not in TERMINAL_STATUSES or run["status"] == "rolled_back":
            raise HTTPException(409, f"cannot roll back a run that is {run['status']}")
        values, _ = await state_of(run)
        snapshot = values.get("git_snapshot") or {}
        if not snapshot.get("head"):
            raise HTTPException(409, "this run has no git snapshot")
        # C4: only the newest run of the project, and only if nobody moved HEAD since.
        if not rt.runs.is_latest_run(project, thread_id):
            raise HTTPException(409, "a newer run exists for this project")
        head = await current_head(project)
        if not head or head not in (snapshot["head"], values.get("head_after")):
            raise HTTPException(409, "HEAD moved since this run; refusing to reset")
        async with locks.get(project):
            restored = await restore_snapshot(project, snapshot)
        if not restored:
            raise HTTPException(409, "git restore failed")
        remaining = await list_new_untracked(project, snapshot)
        rt.runs.update_run(thread_id, status="rolled_back")
        await rt.runs.append_event(
            thread_id,
            "status",
            "",
            {"status": "rolled_back", "rolled_back": True, "remaining_untracked": remaining},
        )
        return {
            "thread_id": thread_id,
            "status": "rolled_back",
            "rolled_back": True,
            "remaining_untracked": remaining,
        }

    @router.get("/runs/{thread_id}/diff")
    async def run_diff(thread_id: str) -> dict[str, Any]:
        run = get_run(thread_id)
        values, _ = await state_of(run)
        snapshot = values.get("git_snapshot") or {}
        if not snapshot.get("head"):
            return {
                "files": [],
                "numstat": [],
                "diff": "",
                "truncated": False,
                "new_untracked": [],
            }
        return await diff_snapshot(run["project_dir"], snapshot)

    @router.post("/runs/{thread_id}/followup", status_code=202)
    async def followup_run(thread_id: str, body: FollowupIn) -> dict[str, Any]:
        parent = get_run(thread_id)
        if parent["status"] not in TERMINAL_STATUSES:
            raise HTTPException(409, f"parent run is {parent['status']}, not finished")
        values, _ = await state_of(parent)
        try:
            project = rt.store.resolve_project_dir(parent["project_dir"])
            approval_mode = validate_approval_mode(body.approval_mode or parent["approval_mode"])
        except ValueError as exc:
            raise HTTPException(422, str(exc)) from exc
        parts = [f"## 이전 요청\n{parent['user_request']}"]
        if summary := values.get("final_summary"):
            parts.append(f"## 이전 작업 결과\n{summary}")
        if criteria := values.get("acceptance_criteria"):
            parts.append("## 이전 합격 기준\n" + "\n".join(f"- {c}" for c in criteria))
        if adr := values.get("adr_file"):
            parts.append(f"## 이전 ADR\n{adr}")
        return start_run(
            project=project,
            user_request=body.user_request,
            approval_mode=approval_mode,
            fake=parent["fake"],
            role_assignments=values.get("role_assignments") or {},
            role_models=values.get("role_models") or {},
            max_review_loops=values.get("max_review_loops", 3),
            prior_context="\n\n".join(parts),
            skip_research=body.skip_research,
            parent_thread_id=thread_id,
        )

    # --- SSE ------------------------------------------------------------------------------

    @app.get("/runs/{thread_id}/events", dependencies=[Depends(require_token_sse)])
    async def run_events(
        thread_id: str, last_event_id: Annotated[str | None, Header()] = None
    ) -> Response:
        get_run(thread_id)
        try:
            cursor = int(last_event_id) if last_event_id else 0
        except ValueError as exc:
            raise HTTPException(422, "Last-Event-ID must be an integer") from exc
        first = rt.runs.list_events_after(thread_id, cursor)
        if not first and rt.runs.get_run(thread_id)["status"] in TERMINAL_STATUSES:
            return Response(status_code=204)  # tells EventSource to stop reconnecting

        async def stream() -> AsyncIterator[str]:
            last, events = cursor, first
            while True:
                for event in events:
                    last = event["id"]
                    yield _sse(event)
                if rt.runs.get_run(thread_id)["status"] in TERMINAL_STATUSES:
                    events = rt.runs.list_events_after(thread_id, last)
                    if not events:
                        return
                    continue
                events = await rt.runs.wait_for_events(thread_id, last, PING_INTERVAL_S)
                if not events:
                    yield ": ping\n\n"

        return StreamingResponse(
            stream(),
            media_type="text/event-stream",
            headers={"Cache-Control": "no-cache", "X-Accel-Buffering": "no"},
        )

    # --- memory / health / projects / metrics ---------------------------------------------

    @router.get("/memory")
    async def memory(project_dir: str, q: str = "") -> dict[str, Any]:
        project = project_or_error(project_dir)
        return {
            "context": rt.store.read_project_context(project),
            "adrs": rt.store.list_adrs(project),
            "troubleshooting": rt.store.search_troubleshooting(q, 5),
        }

    @router.get("/health")
    async def health() -> dict[str, Any]:
        return rt.health

    @router.post("/health/refresh")
    async def health_refresh() -> dict[str, Any]:
        rt.health = await check_health(health_probe or default_probe)
        return rt.health

    @router.get("/projects")
    async def projects() -> dict[str, Any]:
        root: Path = rt.store.allowed_root
        items = [
            {
                "name": path.name,
                "path": str(path),
                "is_git": (path / ".git").exists(),
                "active_thread_id": rt.runs.has_active_run(path),
            }
            for path in sorted(root.iterdir(), key=lambda p: p.name.lower())
            if path.is_dir() and not path.name.startswith(".")
        ]
        return {"allowed_root": str(root), "projects": items}

    @router.get("/metrics/summary")
    async def metrics_summary() -> dict[str, Any]:
        return rt.runs.metrics_summary()

    # --- presets --------------------------------------------------------------------------

    @router.get("/presets")
    async def list_presets() -> list[dict[str, Any]]:
        return rt.presets.list_presets()

    @router.post("/presets", status_code=201)
    async def create_preset(body: PresetIn) -> dict[str, Any]:
        try:
            return rt.presets.create(body.model_dump())
        except KeyError as exc:
            raise HTTPException(409, f"preset {body.id!r} already exists") from exc
        except ValueError as exc:
            raise HTTPException(422, str(exc)) from exc

    @router.put("/presets/{preset_id}")
    async def update_preset(preset_id: str, body: PresetIn) -> dict[str, Any]:
        try:
            preset = rt.presets.update(preset_id, body.model_dump())
        except ValueError as exc:
            raise HTTPException(422, str(exc)) from exc
        if preset is None:
            raise HTTPException(404, "preset not found")
        return preset

    @router.delete("/presets/{preset_id}")
    async def delete_preset(preset_id: str) -> dict[str, Any]:
        if not rt.presets.delete(preset_id):
            raise HTTPException(404, "preset not found")
        return {"deleted": preset_id}

    app.include_router(router)
    return app
