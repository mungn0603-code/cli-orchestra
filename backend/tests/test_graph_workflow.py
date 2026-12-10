from __future__ import annotations

import json
from pathlib import Path
from typing import Any

import pytest
from langgraph.checkpoint.sqlite.aio import AsyncSqliteSaver
from langgraph.types import Command

from backend.app.graph import ProjectLockRegistry, build_workflow, initial_state
from backend.app.runners import ErrorKind, FakeResponse, FakeRunner
from mcp_server.store import MemoryStore

REQUEST = "로그인 기능 추가"


@pytest.fixture
def store(tmp_path: Path) -> MemoryStore:
    return MemoryStore(tmp_path / "vault", allowed_root=tmp_path)


@pytest.fixture
def project(tmp_path: Path) -> Path:
    path = tmp_path / "proj"
    path.mkdir()
    return path


def _runners(
    claude: dict[str, Any] | None = None, agy: dict[str, Any] | None = None
) -> dict[str, FakeRunner]:
    return {"claude": FakeRunner("claude", claude), "agy": FakeRunner("agy", agy)}


def _cfg(thread_id: str) -> dict[str, Any]:
    return {"configurable": {"thread_id": thread_id}}


def _start(project: Path, thread_id: str, **kwargs: Any) -> dict[str, Any]:
    return initial_state(
        thread_id=thread_id, project_dir=str(project), user_request=REQUEST, **kwargs
    )


def _card(out: dict[str, Any]) -> dict[str, Any]:
    return out["__interrupt__"][0].value


def _saver(tmp_path: Path):
    return AsyncSqliteSaver.from_conn_string(str(tmp_path / "checkpoints.sqlite"))


async def test_full_success_path(tmp_path: Path, store: MemoryStore, project: Path) -> None:
    store.record_troubleshooting("로그인 세션 만료 버그", "끊김", "갱신 누락", "갱신", "테스트")
    runners = _runners()
    async with _saver(tmp_path) as saver:
        graph = build_workflow(runners.__getitem__, store, saver)
        out = await graph.ainvoke(_start(project, "a"), _cfg("a"))
        card = _card(out)
        assert card["type"] == "plan_approval"
        assert [o["action"] for o in card["options"]] == ["approve", "revise"]
        assert card["acceptance_criteria"] == ["기존 테스트가 모두 통과한다"]

        events: list[dict[str, Any]] = []
        final: dict[str, Any] = {}
        async for mode, chunk in graph.astream(
            Command(resume="approve"), _cfg("a"), stream_mode=["custom", "values"]
        ):
            if mode == "custom":
                events.append(chunk)
            else:
                final = chunk

    assert "__interrupt__" not in final
    assert final["status"] == "completed"
    assert final["review_result"] == {"passed": True, "issues": []}
    assert runners["agy"].calls == ["research", "review"]
    assert runners["claude"].calls == ["plan", "build"]
    # Live runner events arrive on the custom channel, not in checkpointed state.
    assert [e["kind"] for e in events if e["stage"] == "build"] == [
        "started",
        "text_delta",
        "result",
    ]

    context = store.read_project_context(project)
    assert context["status"].startswith("completed")
    assert "기존 테스트가 모두 통과한다" in context["acceptance_criteria"]
    assert "실측 지표" in context["context_summary"]
    adrs = store.list_adrs(project)
    assert len(adrs) == 1 and "작은 단위 구현" in adrs[0]["title"]
    assert final["adr_file"] == adrs[0]["file_path"]
    assert final["metrics"] == {
        "duration_ms": 4,
        "total_tokens": 60,
        "human_interventions": 1,
        "troubleshooting_hits": 1,
    }


async def test_plan_revision_loop_does_not_rerun_plan_on_approve(
    tmp_path: Path, store: MemoryStore, project: Path
) -> None:
    runners = _runners()
    async with _saver(tmp_path) as saver:
        graph = build_workflow(runners.__getitem__, store, saver)
        out = await graph.ainvoke(_start(project, "b"), _cfg("b"))
        assert _card(out)["type"] == "plan_approval"
        assert runners["claude"].calls == ["plan"]

        feedback = {"action": "revise", "feedback": "세션 대신 JWT로"}
        out = await graph.ainvoke(Command(resume=feedback), _cfg("b"))
        assert _card(out)["type"] == "plan_approval"
        assert runners["claude"].calls == ["plan", "plan"]

        out = await graph.ainvoke(Command(resume={"action": "approve"}), _cfg("b"))

    assert out["status"] == "completed"
    # Approving resumes plan_gate only: the plan CLI was called exactly twice, not three times.
    assert runners["claude"].calls == ["plan", "plan", "build"]
    assert out["metrics"]["human_interventions"] == 2


async def test_resume_after_process_restart(
    tmp_path: Path, store: MemoryStore, project: Path
) -> None:
    runners = _runners()
    async with _saver(tmp_path) as saver:
        graph = build_workflow(runners.__getitem__, store, saver)
        out = await graph.ainvoke(_start(project, "c"), _cfg("c"))
        assert _card(out)["type"] == "plan_approval"
    # The first connection is closed: nothing survives in memory except via the sqlite file.

    fresh = _runners()
    async with _saver(tmp_path) as saver:
        graph = build_workflow(fresh.__getitem__, store, saver)
        snapshot = await graph.aget_state(_cfg("c"))
        assert snapshot.next == ("plan_gate",)
        out = await graph.ainvoke(Command(resume="approve"), _cfg("c"))

    assert out["status"] == "completed"
    assert fresh["claude"].calls == ["build"]
    assert fresh["agy"].calls == ["review"]


async def test_rate_limit_fallback_switches_cli(
    tmp_path: Path, store: MemoryStore, project: Path
) -> None:
    runners = _runners(agy={"research": FakeResponse(error_kind=ErrorKind.RATE_LIMIT)})
    async with _saver(tmp_path) as saver:
        graph = build_workflow(runners.__getitem__, store, saver)
        out = await graph.ainvoke(_start(project, "d1"), _cfg("d1"))
        card = _card(out)
        assert card["type"] == "cli_fallback"
        assert (card["failed_cli"], card["alternative_cli"]) == ("agy", "claude")
        assert card["reason"] == "rate_limit"

        out = await graph.ainvoke(Command(resume="switch"), _cfg("d1"))
        assert _card(out)["type"] == "plan_approval"
        out = await graph.ainvoke(Command(resume="approve"), _cfg("d1"))

    assert out["status"] == "completed"
    assert out["role_assignments"]["research"] == "claude"
    assert out["fallback_switches"] == 1
    assert runners["claude"].calls == ["research", "plan", "build"]
    assert runners["agy"].calls == ["research", "review"]


async def test_fallback_cap_stops_ping_pong(
    tmp_path: Path, store: MemoryStore, project: Path
) -> None:
    limited = {"research": FakeResponse(error_kind=ErrorKind.RATE_LIMIT)}
    runners = _runners(claude=limited, agy=limited)
    async with _saver(tmp_path) as saver:
        graph = build_workflow(runners.__getitem__, store, saver)
        out = await graph.ainvoke(_start(project, "d2", max_fallback_switches=2), _cfg("d2"))
        resumes = 0
        while "__interrupt__" in out:
            assert _card(out)["type"] == "cli_fallback"
            resumes += 1
            assert resumes <= 5, "fallback loop did not terminate"
            out = await graph.ainvoke(Command(resume="switch"), _cfg("d2"))

    assert resumes == 2
    assert out["status"] == "aborted"
    assert out["fallback_switches"] == 2
    assert runners["agy"].calls == ["research", "research"]
    assert runners["claude"].calls == ["research"]
    assert "rate_limit" in out["final_summary"]


async def test_review_limit_gate_after_max_loops(
    tmp_path: Path, store: MemoryStore, project: Path
) -> None:
    failing = FakeResponse(text=json.dumps({"passed": False, "issues": ["기준1 미달"]}))
    runners = _runners(agy={"review": failing})
    async with _saver(tmp_path) as saver:
        graph = build_workflow(runners.__getitem__, store, saver)
        await graph.ainvoke(_start(project, "e", max_review_loops=2), _cfg("e"))
        out = await graph.ainvoke(Command(resume="approve"), _cfg("e"))
        card = _card(out)
        assert card["type"] == "review_limit"
        assert card["issues"] == ["기준1 미달"]
        assert runners["claude"].calls.count("build") == 2
        assert runners["agy"].calls.count("review") == 2

        out = await graph.ainvoke(Command(resume="accept"), _cfg("e"))

    assert out["status"] == "accepted_with_issues"
    assert out["metrics"]["human_interventions"] == 2


async def test_permission_denial_gate_reruns_build_once_approved(
    tmp_path: Path, store: MemoryStore, project: Path
) -> None:
    denial = {"tool_name": "Bash", "tool_input": {"command": "npm install"}}
    builds = [
        FakeResponse(text="일부 구현", permission_denials=[denial]),
        FakeResponse(text="완료"),
    ]
    runners = _runners(claude={"build": builds})
    async with _saver(tmp_path) as saver:
        graph = build_workflow(runners.__getitem__, store, saver)
        await graph.ainvoke(_start(project, "f"), _cfg("f"))
        out = await graph.ainvoke(Command(resume="approve"), _cfg("f"))
        card = _card(out)
        assert card["type"] == "permission_request"
        assert card["denials"] == [denial]

        out = await graph.ainvoke(Command(resume="approve"), _cfg("f"))

    assert out["status"] == "completed"
    assert out["build_permission_mode"] == "accept_edits"
    assert runners["claude"].calls == ["plan", "build", "build"]


def test_project_lock_registry_normalizes_paths(project: Path) -> None:
    registry = ProjectLockRegistry()
    assert registry.get(project) is registry.get(project / "." / ".." / project.name)
    assert registry.get(project) is not registry.get(project.parent)
