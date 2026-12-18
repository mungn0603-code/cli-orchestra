from __future__ import annotations

import asyncio
import json
import subprocess
from collections.abc import AsyncIterator
from contextlib import asynccontextmanager
from pathlib import Path
from typing import Any

import httpx
import pytest
from httpx import ASGITransport

from backend.app.__main__ import resolve_token
from backend.app.main import FAKE_ENV, TOKEN_ENV, create_app
from backend.app.runners import EventCallback, FakeRunner, RunOptions, RunResult
from backend.app.runners.fake_runner import stage_of
from backend.app.services.run_store import RunStore

TOKEN = "test-token-0123456789abcdef"
AUTH = {"Authorization": f"Bearer {TOKEN}"}
NO_AUTH = {"Authorization": ""}


class _Probe:
    def __init__(self) -> None:
        self.calls = 0

    async def __call__(self, cli: str) -> dict[str, Any]:
        self.calls += 1
        return {
            "found": True,
            "path": f"/bin/{cli}",
            "version": "1.0",
            "error": "",
            "warnings": [],
        }


class _BlockingRunner(FakeRunner):
    """Build edits the project (tracked.txt + new_file.txt), then blocks until cancelled."""

    def __init__(self, name: str, started: asyncio.Event) -> None:
        super().__init__(name)
        self.started = started

    async def run(
        self, prompt: str, options: RunOptions, on_event: EventCallback | None = None
    ) -> RunResult:
        if stage_of(prompt) == "build":
            (options.cwd / "tracked.txt").write_bytes(b"edited by builder\n")
            (options.cwd / "new_file.txt").write_text("new", encoding="utf-8")
            self.started.set()
            await asyncio.Event().wait()
        return await super().run(prompt, options, on_event)


def _blocking(started: asyncio.Event):
    return lambda name: _BlockingRunner(name, started)


@pytest.fixture
def project(tmp_path: Path) -> Path:
    path = tmp_path / "proj"
    path.mkdir()
    return path


@asynccontextmanager
async def _serve(
    tmp_path: Path, runner_factory: Any = FakeRunner, probe: _Probe | None = None
) -> AsyncIterator[httpx.AsyncClient]:
    app = create_app(
        data_dir=tmp_path / "data",
        vault_dir=tmp_path / "vault",
        allowed_root=tmp_path,
        token=TOKEN,
        runner_factory=runner_factory,
        health_probe=probe or _Probe(),
        check_proactor=False,
    )
    async with (
        app.router.lifespan_context(app),
        httpx.AsyncClient(
            transport=ASGITransport(app=app), base_url="http://127.0.0.1", headers=AUTH
        ) as client,
    ):
        yield client


async def _start(client: httpx.AsyncClient, project: Path, **body: Any) -> str:
    body = {"project_dir": str(project), "user_request": "로그인 추가", **body}
    resp = await client.post("/runs", json=body)
    assert resp.status_code == 202, resp.text
    assert resp.json()["status"] == "running"
    return resp.json()["thread_id"]


async def _wait(client: httpx.AsyncClient, thread_id: str, *statuses: str) -> dict[str, Any]:
    for _ in range(500):
        body = (await client.get(f"/runs/{thread_id}")).json()
        if body["status"] in statuses:
            return body
        await asyncio.sleep(0.02)
    raise AssertionError(f"run stayed {body['status']}, expected {statuses}")


def _parse_sse(text: str) -> list[dict[str, Any]]:
    events = []
    for block in text.strip().split("\n\n"):
        fields = dict(
            line.split(": ", 1) for line in block.splitlines() if not line.startswith(":")
        )
        if fields:
            events.append(
                {"id": int(fields["id"]), "event": fields["event"], **json.loads(fields["data"])}
            )
    return events


def _git(repo: Path, *args: str) -> None:
    subprocess.run(["git", *args], cwd=repo, check=True, capture_output=True)


# --- auth / token -----------------------------------------------------------------------------


async def test_auth_required_for_rest_and_sse(tmp_path: Path) -> None:
    async with _serve(tmp_path) as client:
        assert (await client.get("/runs", headers=NO_AUTH)).status_code == 401
        bad = {"Authorization": "Bearer wrong-token-xxxxxxxx"}
        assert (await client.get("/runs", headers=bad)).status_code == 401
        assert (await client.get("/runs")).status_code == 200

        url = "/runs/missing/events"
        assert (await client.get(url, headers=NO_AUTH)).status_code == 401
        assert (await client.get(f"{url}?token=nope", headers=NO_AUTH)).status_code == 401
        # Authenticated via ?token= -> reaches the handler (unknown run).
        assert (await client.get(f"{url}?token={TOKEN}", headers=NO_AUTH)).status_code == 404


def test_resolve_token_env_file_and_minimum_length(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.delenv(TOKEN_ENV, raising=False)
    env = tmp_path / ".env"
    env.write_text(f'# comment\nOTHER=1\n{TOKEN_ENV}="abcdefghijklmnop1234"\n', encoding="utf-8")
    assert resolve_token(env) == ("abcdefghijklmnop1234", False)

    env.write_text(f"{TOKEN_ENV}=short\n", encoding="utf-8")
    with pytest.raises(ValueError):
        resolve_token(env)

    token, generated = resolve_token(tmp_path / "missing.env")
    assert generated and len(token) >= 32

    monkeypatch.setenv(TOKEN_ENV, "x" * 20)  # env var wins over the file
    assert resolve_token(env) == ("x" * 20, False)
    monkeypatch.setenv(TOKEN_ENV, "x" * 15)
    with pytest.raises(ValueError):
        resolve_token(env)


# --- input validation -------------------------------------------------------------------------


async def test_project_boundary_and_input_validation(tmp_path: Path, project: Path) -> None:
    async with _serve(tmp_path) as client:

        async def status(**body: Any) -> int:
            body = {"project_dir": str(project), "user_request": "x", **body}
            return (await client.post("/runs", json=body)).status_code

        assert await status(project_dir=str(tmp_path.parent)) == 400
        assert await status(project_dir=str(tmp_path / "nope")) == 422
        assert await status(project_dir="proj") == 422
        assert await status(role_models={"plan": "opus; rm -rf /"}) == 422
        assert await status(role_models={"plan": "--dangerously-skip-permissions"}) == 422
        assert await status(role_models={"nope": "opus"}) == 422
        assert await status(role_assignments={"build": "bash"}) == 422
        assert await status(max_review_loops=0) == 422
        assert await status(max_review_loops=11) == 422
        assert await status(approval_mode="yolo") == 422
        assert await status(preset_id="missing") == 422
        assert await status(user_request="") == 422
        assert (await client.get("/runs")).json() == []


# --- main flow --------------------------------------------------------------------------------


async def test_pause_approve_complete_then_memory(tmp_path: Path, project: Path) -> None:
    async with _serve(tmp_path) as client:
        tid = await _start(client, project)
        run = await _wait(client, tid, "paused")
        assert run["pending_interrupt"]["type"] == "plan_approval"
        assert run["plan_doc"]["acceptance_criteria"] == ["기존 테스트가 모두 통과한다"]
        assert run["fake"] is False

        resp = await client.post(f"/runs/{tid}/resume", json={"action": "bogus"})
        assert resp.status_code == 422  # D5: only the card's actions (+ cancel)
        resp = await client.post(f"/runs/{tid}/resume", json={"action": "approve"})
        assert resp.status_code == 202

        run = await _wait(client, tid, "completed")
        assert "실측 지표" in run["final_summary"]
        assert run["review_result"] == {"passed": True, "issues": []}
        assert run["pending_interrupt"] is None
        assert run["metrics"]["human_interventions"] == 1
        assert run["metrics"]["wall_duration_ms"] >= 0

        resp = await client.post(f"/runs/{tid}/resume", json={"action": "approve"})
        assert resp.status_code == 409
        assert (await client.post(f"/runs/{tid}/cancel")).status_code == 409

        runs = (await client.get("/runs", params={"project_dir": str(project)})).json()
        assert [r["thread_id"] for r in runs] == [tid]
        assert (await client.get("/runs", params={"project_dir": str(tmp_path)})).json() == []

        memory = (await client.get("/memory", params={"project_dir": str(project)})).json()
        assert memory["context"]["status"].startswith("completed")
        assert len(memory["adrs"]) == 1
        assert memory["troubleshooting"] == []
        bad = await client.get("/memory", params={"project_dir": str(tmp_path.parent)})
        assert bad.status_code == 400


async def test_concurrent_run_on_same_project_is_rejected(tmp_path: Path, project: Path) -> None:
    async with _serve(tmp_path) as client:
        tid = await _start(client, project)
        await _wait(client, tid, "paused")
        resp = await client.post("/runs", json={"project_dir": str(project), "user_request": "y"})
        assert resp.status_code == 409
        assert resp.json()["detail"]["thread_id"] == tid
        resp = await client.post(f"/runs/{tid}/followup", json={"user_request": "z"})
        assert resp.status_code == 409  # parent not finished

        other = tmp_path / "other"
        other.mkdir()
        await _start(client, other, approval_mode="auto")  # other folders are unaffected


# --- cancel -----------------------------------------------------------------------------------


async def test_cancel_running_with_rollback_restores_tree(
    tmp_path: Path, git_repo: Path
) -> None:
    started = asyncio.Event()
    async with _serve(tmp_path, _blocking(started)) as client:
        tid = await _start(client, git_repo, approval_mode="auto")
        await asyncio.wait_for(started.wait(), 10)
        assert (git_repo / "tracked.txt").read_bytes() == b"edited by builder\n"

        resp = await client.post(f"/runs/{tid}/resume", json={"action": "approve"})
        assert resp.status_code == 409  # running

        resp = await client.post(f"/runs/{tid}/cancel", json={"rollback": True})
        assert resp.status_code == 200
        body = resp.json()
        assert (body["status"], body["rolled_back"]) == ("rolled_back", True)
        assert "new_file.txt" in body["remaining_untracked"]
        assert (git_repo / "tracked.txt").read_bytes() == b"line1\n"
        assert (await client.get(f"/runs/{tid}")).json()["status"] == "rolled_back"
        assert (await client.post(f"/runs/{tid}/cancel")).status_code == 409


async def test_cancel_running_without_rollback_aborts(tmp_path: Path, project: Path) -> None:
    started = asyncio.Event()
    async with _serve(tmp_path, _blocking(started)) as client:
        tid = await _start(client, project, approval_mode="auto")
        await asyncio.wait_for(started.wait(), 10)
        resp = await client.post(f"/runs/{tid}/cancel", json={"rollback": False})
        assert resp.json() == {
            "thread_id": tid,
            "status": "aborted",
            "rolled_back": False,
            "remaining_untracked": [],
        }
        assert (project / "tracked.txt").read_bytes() == b"edited by builder\n"


async def test_cancel_paused_runs_finalize(tmp_path: Path, project: Path) -> None:
    async with _serve(tmp_path) as client:
        tid = await _start(client, project)
        await _wait(client, tid, "paused")
        resp = await client.post(f"/runs/{tid}/cancel")
        assert resp.status_code == 200
        assert resp.json()["status"] == "aborted"
        run = (await client.get(f"/runs/{tid}")).json()
        assert run["status"] == "aborted"
        assert "중단" in run["final_summary"]  # finalize ran
        assert (await client.post(f"/runs/{tid}/cancel")).status_code == 409


# --- diff / rollback / followup ---------------------------------------------------------------


async def test_diff_and_rollback_guarded_by_head(tmp_path: Path, git_repo: Path) -> None:
    async with _serve(tmp_path) as client:
        first = await _start(client, git_repo, approval_mode="auto")
        run = await _wait(client, first, "completed")
        assert run["has_snapshot"] is True

        (git_repo / "tracked.txt").write_bytes(b"changed after run\n")
        diff = (await client.get(f"/runs/{first}/diff")).json()
        assert diff["files"] == ["tracked.txt"]
        assert "changed after run" in diff["diff"]

        resp = await client.post(f"/runs/{first}/rollback")
        assert resp.status_code == 200, resp.text
        assert resp.json()["status"] == "rolled_back"
        assert (git_repo / "tracked.txt").read_bytes() == b"line1\n"
        assert (await client.post(f"/runs/{first}/rollback")).status_code == 409

        second = await _start(client, git_repo, approval_mode="auto")
        await _wait(client, second, "completed")
        _git(git_repo, "commit", "--allow-empty", "-q", "-m", "someone else's commit")
        assert (await client.post(f"/runs/{second}/rollback")).status_code == 409  # C4
        assert (await client.post(f"/runs/{first}/rollback")).status_code == 409


async def test_diff_without_snapshot_is_empty(tmp_path: Path, project: Path) -> None:
    async with _serve(tmp_path) as client:
        tid = await _start(client, project, approval_mode="auto")
        await _wait(client, tid, "completed")
        diff = (await client.get(f"/runs/{tid}/diff")).json()
        assert diff == {
            "files": [],
            "numstat": [],
            "diff": "",
            "truncated": False,
            "new_untracked": [],
        }
        assert (await client.post(f"/runs/{tid}/rollback")).status_code == 409


async def test_followup_links_parent_and_skips_research(tmp_path: Path, project: Path) -> None:
    async with _serve(tmp_path) as client:
        parent = await _start(client, project, approval_mode="auto")
        await _wait(client, parent, "completed")
        resp = await client.post(
            f"/runs/{parent}/followup", json={"user_request": "버튼 추가"}
        )
        assert resp.status_code == 202
        child = resp.json()["thread_id"]
        run = await _wait(client, child, "completed")
        assert run["parent_thread_id"] == parent
        assert run["approval_mode"] == "auto"

        text = (await client.get(f"/runs/{child}/events")).text
        stages = [e["stage"] for e in _parse_sse(text) if e["event"] == "node"]
        assert "research" not in stages
        assert stages[0] == "plan"


# --- SSE --------------------------------------------------------------------------------------


async def test_sse_replay_last_event_id_and_204(tmp_path: Path, project: Path) -> None:
    async with _serve(tmp_path) as client:
        tid = await _start(client, project, approval_mode="auto", fake=True)
        await _wait(client, tid, "completed")
        url = f"/runs/{tid}/events?token={TOKEN}"

        resp = await client.get(url, headers=NO_AUTH)
        assert resp.status_code == 200
        assert resp.headers["content-type"].startswith("text/event-stream")
        events = _parse_sse(resp.text)
        ids = [e["id"] for e in events]
        assert ids == sorted(ids) and len(ids) > 5
        assert {e["event"] for e in events} == {"runner", "node", "status"}
        assert events[-1]["event"] == "status"
        assert events[-1]["payload"]["status"] == "completed"

        resp = await client.get(url, headers={**NO_AUTH, "Last-Event-ID": str(ids[2])})
        assert [e["id"] for e in _parse_sse(resp.text)] == ids[3:]

        resp = await client.get(url, headers={**NO_AUTH, "Last-Event-ID": str(ids[-1])})
        assert resp.status_code == 204


# --- metrics / health / projects / presets ----------------------------------------------------


async def test_metrics_summary_excludes_fake_runs(tmp_path: Path, project: Path) -> None:
    async with _serve(tmp_path) as client:
        fake = await _start(client, project, approval_mode="auto", fake=True)
        await _wait(client, fake, "completed")
        real = await _start(client, project, approval_mode="auto")
        run = await _wait(client, real, "completed")

        summary = (await client.get("/metrics/summary")).json()
        metrics = run["metrics"]
        assert summary["total_runs"] == summary["completed_runs"] == 1
        assert summary["cli_duration_ms_total"] == metrics["duration_ms"] == 4
        assert summary["raw_chars_total"] == metrics["raw_chars"] > 0
        assert summary["compacted_chars_total"] == metrics["compacted_chars"] > 0
        assert summary["compression_ratio"] == round(
            metrics["compacted_chars"] / metrics["raw_chars"], 4
        )
        assert summary["human_interventions_total"] == 0
        assert [r["thread_id"] for r in summary["recent_runs"]] == [real]


async def test_health_projects_and_presets(tmp_path: Path, git_repo: Path) -> None:
    probe = _Probe()
    async with _serve(tmp_path, probe=probe) as client:
        health = (await client.get("/health")).json()
        assert health["ok"] is True
        assert health["clis"]["agy"]["version"] == "1.0"
        assert probe.calls == 2
        await client.post("/health/refresh")
        assert probe.calls == 4

        projects = (await client.get("/projects")).json()["projects"]
        repo = next(p for p in projects if p["name"] == "repo")
        assert repo["is_git"] is True and repo["active_thread_id"] is None

        presets = (await client.get("/presets")).json()
        assert [p["id"] for p in presets] == ["quick-fix", "deep-design", "demo"]
        assert (tmp_path / "vault" / "presets.json").exists()

        mine = {
            "id": "mine",
            "name": "내 설정",
            "approval_mode": "auto",
            "role_models": {"plan": "opus"},
        }
        assert (await client.post("/presets", json=mine)).status_code == 201
        assert (await client.post("/presets", json=mine)).status_code == 409
        bad = {**mine, "id": "bad", "role_models": {"plan": "a b"}}
        assert (await client.post("/presets", json=bad)).status_code == 422
        bad = {**mine, "id": "bad", "max_review_loops": 20}
        assert (await client.post("/presets", json=bad)).status_code == 422
        resp = await client.put("/presets/mine", json={**mine, "name": "새 이름"})
        assert resp.json()["name"] == "새 이름"
        assert (await client.put("/presets/none", json=mine)).status_code == 404
        assert (await client.delete("/presets/mine")).status_code == 200
        assert (await client.delete("/presets/mine")).status_code == 404

        # Preset merge (D6): demo = fake + default approval; explicit values win.
        tid = await _start(client, git_repo, preset_id="demo", max_review_loops=5)
        run = await _wait(client, tid, "paused")
        assert run["fake"] is True and run["approval_mode"] == "default"


# --- restart recovery (C7) --------------------------------------------------------------------


async def test_restart_marks_interrupted_and_continue_resumes(
    tmp_path: Path, project: Path
) -> None:
    started = asyncio.Event()
    async with _serve(tmp_path, _blocking(started)) as client:
        tid = await _start(client, project, approval_mode="auto")
        await asyncio.wait_for(started.wait(), 10)
    # Shutdown cancelled the task; pretend the process died instead (row left "running").
    RunStore(tmp_path / "data" / "runs.sqlite").update_run(tid, status="running")

    runners: dict[str, FakeRunner] = {}

    def factory(name: str) -> FakeRunner:
        return runners.setdefault(name, FakeRunner(name))

    async with _serve(tmp_path, factory) as client:
        assert (await client.get(f"/runs/{tid}")).json()["status"] == "interrupted"
        resp = await client.post(f"/runs/{tid}/resume", json={"action": "approve"})
        assert resp.status_code == 422
        resp = await client.post(f"/runs/{tid}/resume", json={"action": "continue"})
        assert resp.status_code == 202
        run = await _wait(client, tid, "completed")

    assert runners["claude"].calls == ["build"]  # resumed at the cut-off node
    assert runners["agy"].calls == ["review"]
    assert run["review_result"]["passed"] is True


# --- CLI_ORCHESTRA_FAKE env var ---------------------------------------------------------------


async def test_cli_orchestra_fake_env_activates_demo_mode(
    tmp_path: Path, project: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    def fail_real_runner(cli: str) -> Any:
        raise AssertionError(f"real runner {cli!r} must not be invoked when fake mode is active")

    for truthy in ("1", "true", " YES "):
        monkeypatch.setenv(FAKE_ENV, truthy)
        sub = tmp_path / f"case_{truthy.strip().lower()}"
        sub.mkdir()
        proj = sub / "proj"
        proj.mkdir()
        async with _serve(sub, runner_factory=fail_real_runner) as client:
            tid = await _start(client, proj, approval_mode="auto")
            run = await _wait(client, tid, "completed")
            assert run["fake"] is True

    # Preset with fake=False still respects CLI_ORCHESTRA_FAKE=1 when body.fake is omitted.
    monkeypatch.setenv(FAKE_ENV, "1")
    preset_dir = tmp_path / "case_preset"
    preset_dir.mkdir()
    preset_proj = preset_dir / "proj"
    preset_proj.mkdir()
    async with _serve(preset_dir, runner_factory=fail_real_runner) as client:
        tid = await _start(client, preset_proj, preset_id="quick-fix")
        run = await _wait(client, tid, "completed")
        assert run["fake"] is True

    # Explicit fake=False overrides CLI_ORCHESTRA_FAKE=1, and falsy env keeps fake=False.
    override_dir = tmp_path / "case_override"
    override_dir.mkdir()
    override_proj = override_dir / "proj"
    override_proj.mkdir()
    async with _serve(override_dir, runner_factory=FakeRunner) as client:
        tid = await _start(client, override_proj, approval_mode="auto", fake=False)
        run = await _wait(client, tid, "completed")
        assert run["fake"] is False

        monkeypatch.setenv(FAKE_ENV, "0")
        tid2 = await _start(client, override_proj, approval_mode="auto")
        run2 = await _wait(client, tid2, "completed")
        assert run2["fake"] is False
