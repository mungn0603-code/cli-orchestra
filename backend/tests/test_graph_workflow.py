from __future__ import annotations

import json
from pathlib import Path
from typing import Any

import pytest
from langgraph.checkpoint.sqlite.aio import AsyncSqliteSaver
from langgraph.types import Command

from backend.app.graph import ProjectLockRegistry, build_workflow, initial_state
from backend.app.graph.nodes import TURBO_DISALLOWED_TOOLS, OrchestraNodes
from backend.app.runners import (
    ErrorKind,
    EventCallback,
    FakeResponse,
    FakeRunner,
    PermissionMode,
    RunOptions,
    RunResult,
)
from backend.app.runners.fake_runner import stage_of
from mcp_server.store import MemoryStore

REQUEST = "로그인 기능 추가"


class _RecordingRunner(FakeRunner):
    """FakeRunner that also keeps the last prompt and RunOptions of every stage."""

    def __init__(self, name: str, script: dict[str, Any] | None = None) -> None:
        super().__init__(name, script)
        self.prompts: dict[str, str] = {}
        self.options: dict[str, RunOptions] = {}
        self.history: dict[str, list[RunOptions]] = {}  # every RunOptions per stage, in order

    async def run(
        self, prompt: str, options: RunOptions, on_event: EventCallback | None = None
    ) -> RunResult:
        stage = stage_of(prompt)
        self.prompts[stage] = prompt
        self.options[stage] = options
        self.history.setdefault(stage, []).append(options)
        return await super().run(prompt, options, on_event)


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
) -> dict[str, _RecordingRunner]:
    return {"claude": _RecordingRunner("claude", claude), "agy": _RecordingRunner("agy", agy)}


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
        assert [o["action"] for o in card["options"]] == ["approve", "revise", "cancel"]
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
    metrics = final["metrics"]
    assert {k: metrics[k] for k in ("duration_ms", "total_tokens")} == {
        "duration_ms": 4,
        "total_tokens": 60,
    }
    assert (metrics["human_interventions"], metrics["troubleshooting_hits"]) == (1, 1)
    # research, plan_gate and review each built one handoff note.
    assert metrics["raw_chars"] > 0 and metrics["compacted_chars"] > 0
    assert "전달서 압축" in final["final_summary"]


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
        assert [o["action"] for o in card["options"]] == ["rollback", "retry", "accept", "cancel"]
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
    first_build, retried_build = runners["claude"].history["build"]
    assert first_build.allowed_tools is None
    assert retried_build.allowed_tools == ["Bash"]
    assert retried_build.permission_mode == PermissionMode.ACCEPT_EDITS


async def test_review_prompt_forbids_shell_commands(
    tmp_path: Path, store: MemoryStore, project: Path
) -> None:
    runners = _runners()
    async with _saver(tmp_path) as saver:
        graph = build_workflow(runners.__getitem__, store, saver)
        await graph.ainvoke(_start(project, "rp"), _cfg("rp"))
        await graph.ainvoke(Command(resume="approve"), _cfg("rp"))

    prompt = runners["agy"].prompts["review"]
    assert "읽기 전용 모드" in prompt
    assert "셸 명령(pytest 등)을 실행하거나 파일을 수정하지 마라" in prompt


async def test_review_blocked_action_reports_clear_issue(
    tmp_path: Path, store: MemoryStore, project: Path
) -> None:
    denial = {"tool": "run_command", "command": "pytest"}
    blocked = FakeResponse(text="", permission_denials=[denial])
    runners = _runners(agy={"review": blocked})
    async with _saver(tmp_path) as saver:
        graph = build_workflow(runners.__getitem__, store, saver)
        await graph.ainvoke(_start(project, "rb", max_review_loops=1), _cfg("rb"))
        out = await graph.ainvoke(Command(resume="approve"), _cfg("rb"))
        card = _card(out)

    assert card["type"] == "review_limit"
    assert card["issues"] == ["읽기 전용 검토 중 허용되지 않은 명령 실행이 차단되었습니다."]


async def test_review_empty_text_without_denials_keeps_parse_error(
    tmp_path: Path, store: MemoryStore, project: Path
) -> None:
    runners = _runners(agy={"review": FakeResponse(text="산문만 있음")})
    async with _saver(tmp_path) as saver:
        graph = build_workflow(runners.__getitem__, store, saver)
        await graph.ainvoke(_start(project, "re", max_review_loops=1), _cfg("re"))
        out = await graph.ainvoke(Command(resume="approve"), _cfg("re"))

    assert _card(out)["issues"] == ["검토 결과 JSON을 해석하지 못했습니다."]


async def test_review_requests_structured_json_via_schema(
    tmp_path: Path, store: MemoryStore, project: Path
) -> None:
    runners = _runners()
    async with _saver(tmp_path) as saver:
        graph = build_workflow(runners.__getitem__, store, saver)
        await graph.ainvoke(_start(project, "js"), _cfg("js"))
        out = await graph.ainvoke(Command(resume="approve"), _cfg("js"))

    assert out["status"] == "completed"
    schema = json.loads(runners["agy"].options["review"].json_schema or "")
    assert schema["required"] == ["passed", "issues"]
    assert set(schema["properties"]) == {"passed", "issues"}
    # Only review is schema-constrained; other stages keep free-form output.
    assert runners["agy"].options["research"].json_schema is None
    assert runners["claude"].options["plan"].json_schema is None


@pytest.mark.parametrize(
    ("mode", "expected_cards"),
    [
        ("request_review", ["research_review", "plan_approval", "build_review", "final_review"]),
        ("default", ["plan_approval"]),
        ("auto", []),
        ("turbo", []),
    ],
)
async def test_approval_modes_route_through_their_gates(
    tmp_path: Path, store: MemoryStore, project: Path, mode: str, expected_cards: list[str]
) -> None:
    runners = _runners()
    async with _saver(tmp_path) as saver:
        graph = build_workflow(runners.__getitem__, store, saver)
        out = await graph.ainvoke(_start(project, mode, approval_mode=mode), _cfg(mode))
        cards: list[str] = []
        while "__interrupt__" in out:
            cards.append(_card(out)["type"])
            assert len(cards) <= 5, "gate loop did not terminate"
            out = await graph.ainvoke(Command(resume="approve"), _cfg(mode))

    assert cards == expected_cards
    assert out["status"] == "completed"
    # auto/turbo pass plan_gate without a human: no intervention is counted.
    assert out["metrics"]["human_interventions"] == len(expected_cards)
    assert out["plan_approved"] is True
    assert runners["agy"].calls == ["research", "review"]
    assert runners["claude"].calls == ["plan", "build"]


@pytest.mark.parametrize("mode", ["auto", "turbo"])
async def test_auto_and_turbo_pause_at_plan_gate_when_acceptance_criteria_empty(
    tmp_path: Path, store: MemoryStore, project: Path, mode: str
) -> None:
    # Prose without a JSON object parses to acceptance_criteria == [].
    runners = _runners(claude={"plan": FakeResponse(text="산문으로만 쓴 기획")})
    async with _saver(tmp_path) as saver:
        graph = build_workflow(runners.__getitem__, store, saver)
        out = await graph.ainvoke(_start(project, mode, approval_mode=mode), _cfg(mode))
        card = _card(out)
        snapshot = await graph.aget_state(_cfg(mode))

    assert card["type"] == "plan_approval"
    assert card["acceptance_criteria"] == []
    assert snapshot.next == ("plan_gate",)
    assert runners["claude"].calls == ["plan"]  # build never started


def test_initial_state_rejects_unknown_approval_mode(project: Path) -> None:
    with pytest.raises(ValueError):
        _start(project, "x", approval_mode="gate")
    assert _start(project, "x")["approval_mode"] == "default"


async def test_plan_gate_checkpoints_snapshot_before_build(
    tmp_path: Path, store: MemoryStore, git_repo: Path
) -> None:
    runners = _runners()
    async with _saver(tmp_path) as saver:
        graph = build_workflow(runners.__getitem__, store, saver)
        await graph.ainvoke(_start(git_repo, "g"), _cfg("g"))
        out = await graph.ainvoke(Command(resume="approve"), _cfg("g"))
        history = [s async for s in graph.aget_state_history(_cfg("g"))]

    assert out["status"] == "completed"
    # The checkpoint written right after plan_gate (build not yet run) already holds it.
    before_build = next(s for s in history if s.next == ("build",))
    snapshot = before_build.values["git_snapshot"]
    assert snapshot["head"]
    assert "untracked" in snapshot
    assert "build_summary" not in before_build.values
    assert out["git_snapshot"] == snapshot  # build reused it instead of re-snapshotting
    assert out["head_after"] == snapshot["head"]


async def test_cancel_at_research_gate_aborts(
    tmp_path: Path, store: MemoryStore, project: Path
) -> None:
    runners = _runners()
    async with _saver(tmp_path) as saver:
        graph = build_workflow(runners.__getitem__, store, saver)
        out = await graph.ainvoke(
            _start(project, "h1", approval_mode="request_review"), _cfg("h1")
        )
        card = _card(out)
        assert card["type"] == "research_review"
        assert [o["action"] for o in card["options"]] == ["approve", "cancel"]
        out = await graph.ainvoke(Command(resume={"action": "cancel"}), _cfg("h1"))

    assert out["status"] == "aborted"
    assert out["metrics"]["human_interventions"] == 1
    assert runners["claude"].calls == []


async def test_cancel_with_rollback_at_build_gate_restores_tree(
    tmp_path: Path, store: MemoryStore, git_repo: Path
) -> None:
    runners = _runners()
    async with _saver(tmp_path) as saver:
        graph = build_workflow(runners.__getitem__, store, saver)
        out = await graph.ainvoke(
            _start(git_repo, "h2", approval_mode="request_review"), _cfg("h2")
        )
        out = await graph.ainvoke(Command(resume="approve"), _cfg("h2"))
        out = await graph.ainvoke(Command(resume="approve"), _cfg("h2"))
        card = _card(out)
        assert card["type"] == "build_review"
        assert [o["action"] for o in card["options"]] == ["approve", "retry", "cancel"]
        (git_repo / "tracked.txt").write_bytes(b"changed by builder\n")  # simulated edit
        out = await graph.ainvoke(
            Command(resume={"action": "cancel", "rollback": True}), _cfg("h2")
        )

    assert out["status"] == "rolled_back"
    assert (git_repo / "tracked.txt").read_bytes() == b"line1\n"
    assert "작업 전 git 상태로 복원함" in out["final_summary"]
    assert runners["agy"].calls == ["research"]  # review never ran


async def test_final_gate_options_and_retry(
    tmp_path: Path, store: MemoryStore, project: Path
) -> None:
    runners = _runners()
    async with _saver(tmp_path) as saver:
        graph = build_workflow(runners.__getitem__, store, saver)
        out = await graph.ainvoke(
            _start(project, "h3", approval_mode="request_review"), _cfg("h3")
        )
        for _ in range(3):
            out = await graph.ainvoke(Command(resume="approve"), _cfg("h3"))
        card = _card(out)
        assert card["type"] == "final_review"
        assert [o["action"] for o in card["options"]] == [
            "approve",
            "retry",
            "rollback",
            "cancel",
        ]
        out = await graph.ainvoke(
            Command(resume={"action": "retry", "feedback": "버튼 문구 수정"}), _cfg("h3")
        )
        assert _card(out)["type"] == "build_review"
        assert "버튼 문구 수정" in runners["claude"].prompts["build"]
        out = await graph.ainvoke(Command(resume={"action": "cancel"}), _cfg("h3"))

    assert out["status"] == "aborted"
    assert runners["claude"].calls == ["plan", "build", "build"]


async def test_turbo_claude_build_uses_auto_mode_with_git_writes_blocked(
    tmp_path: Path, store: MemoryStore, project: Path
) -> None:
    runners = _runners()
    async with _saver(tmp_path) as saver:
        graph = build_workflow(runners.__getitem__, store, saver)
        out = await graph.ainvoke(
            _start(project, "t1", approval_mode="turbo", role_models={"plan": "opus"}),
            _cfg("t1"),
        )

    assert out["status"] == "completed"
    build = runners["claude"].options["build"]
    assert build.permission_mode == PermissionMode.AUTO
    assert build.disallowed_tools == TURBO_DISALLOWED_TOOLS
    assert build.model is None
    plan = runners["claude"].options["plan"]
    assert plan.permission_mode == PermissionMode.PLAN
    assert plan.disallowed_tools is None
    assert plan.model == "opus"


async def test_turbo_non_claude_build_is_demoted_with_warning(
    tmp_path: Path, store: MemoryStore, project: Path
) -> None:
    runners = _runners()
    events: list[dict[str, Any]] = []
    final: dict[str, Any] = {}
    async with _saver(tmp_path) as saver:
        graph = build_workflow(runners.__getitem__, store, saver)
        state = _start(project, "t2", approval_mode="turbo", role_assignments={"build": "agy"})
        async for mode, chunk in graph.astream(
            state, _cfg("t2"), stream_mode=["custom", "values"]
        ):
            if mode == "custom":
                events.append(chunk)
            else:
                final = chunk

    assert final["status"] == "completed"
    build = runners["agy"].options["build"]
    assert build.permission_mode == PermissionMode.DEFAULT
    assert build.disallowed_tools is None
    warnings = [e for e in events if e.get("kind") == "warning"]
    assert len(warnings) == 1
    assert (warnings[0]["stage"], warnings[0]["runner"]) == ("build", "agy")


async def test_followup_skips_research_and_passes_prior_context(
    tmp_path: Path, store: MemoryStore, project: Path
) -> None:
    prior = "지난 작업: 세션 기반 로그인 구현 완료"
    runners = _runners()
    async with _saver(tmp_path) as saver:
        graph = build_workflow(runners.__getitem__, store, saver)
        out = await graph.ainvoke(
            _start(
                project, "s1", approval_mode="auto", skip_research=True, prior_context=prior
            ),
            _cfg("s1"),
        )
        assert out["status"] == "completed"
        assert runners["agy"].calls == ["review"]
        assert runners["claude"].calls == ["plan", "build"]
        plan_prompt = runners["claude"].prompts["plan"]
        assert "이전 작업 요약·맥락" in plan_prompt
        assert prior in plan_prompt and REQUEST in plan_prompt

        out = await graph.ainvoke(
            _start(project, "s2", approval_mode="auto", prior_context=prior), _cfg("s2")
        )

    assert out["status"] == "completed"
    assert prior in runners["agy"].prompts["research"]


async def test_fallback_switch_drops_stage_model_and_session_only_for_that_stage(
    tmp_path: Path, store: MemoryStore, project: Path
) -> None:
    runners = _runners(claude={"plan": FakeResponse(error_kind=ErrorKind.RATE_LIMIT)})
    state = _start(
        project,
        "fb",
        role_models={"research": "gemini", "plan": "opus", "build": "opus"},
    )
    state["stage_sessions"] = {"plan": "old-plan", "build": "old-build"}
    async with _saver(tmp_path) as saver:
        graph = build_workflow(runners.__getitem__, store, saver)
        out = await graph.ainvoke(state, _cfg("fb"))
        card = _card(out)
        assert (card["type"], card["stage"], card["alternative_cli"]) == (
            "cli_fallback",
            "plan",
            "agy",
        )
        # The failed claude call was still allowed to resume its own session with its model.
        failed = runners["claude"].options["plan"]
        assert (failed.model, failed.session_id) == ("opus", "old-plan")

        out = await graph.ainvoke(Command(resume="switch"), _cfg("fb"))
        assert _card(out)["type"] == "plan_approval"
        # agy never receives claude's model name or session id.
        switched = runners["agy"].options["plan"]
        assert switched.model is None and switched.session_id is None
        out = await graph.ainvoke(Command(resume="approve"), _cfg("fb"))

    assert out["status"] == "completed"
    assert out["role_models"] == {"research": "gemini", "build": "opus"}
    assert out["role_assignments"]["plan"] == "agy"
    # Other stages keep their model and session.
    assert runners["agy"].options["research"].model == "gemini"
    build = runners["claude"].options["build"]
    assert (build.model, build.session_id) == ("opus", "old-build")
    # The new plan session belongs to agy now.
    assert out["stage_sessions"]["plan"].startswith("fake-agy-")


async def test_existing_project_memory_is_injected_into_research_and_plan(
    tmp_path: Path, store: MemoryStore, project: Path
) -> None:
    store.update_project_context(
        project,
        status="STATUS-MARK 진행 중",
        summary="SUMMARY-MARK 지난 작업 요약",
        acceptance_criteria="- CRITERIA-MARK 로그인 성공",
    )
    store.write_adr(project, "ADR-TITLE-MARK 세션 방식", "ctx", "dec", "rej")
    runners = _runners()
    async with _saver(tmp_path) as saver:
        graph = build_workflow(runners.__getitem__, store, saver)
        out = await graph.ainvoke(_start(project, "m1"), _cfg("m1"))
        assert _card(out)["type"] == "plan_approval"

    research = runners["agy"].prompts["research"]
    for mark in ("STATUS-MARK", "SUMMARY-MARK", "CRITERIA-MARK", "ADR-TITLE-MARK"):
        assert mark in research
    # plan follows a research handoff: only ADR titles, no repeated status/summary/criteria.
    plan = runners["claude"].prompts["plan"]
    assert "ADR-TITLE-MARK" in plan
    for mark in ("STATUS-MARK", "SUMMARY-MARK", "CRITERIA-MARK"):
        assert mark not in plan


async def test_plan_without_research_gets_full_memory_and_empty_project_adds_nothing(
    tmp_path: Path, store: MemoryStore, project: Path
) -> None:
    empty = tmp_path / "empty"
    empty.mkdir()
    store.update_project_context(project, status="STATUS-MARK", summary="SUMMARY-MARK")
    runners = _runners()
    async with _saver(tmp_path) as saver:
        graph = build_workflow(runners.__getitem__, store, saver)
        await graph.ainvoke(_start(project, "m2", skip_research=True), _cfg("m2"))
        plan = runners["claude"].prompts["plan"]
        assert "STATUS-MARK" in plan and "SUMMARY-MARK" in plan

        await graph.ainvoke(_start(empty, "m3"), _cfg("m3"))

    assert "기존 프로젝트 메모리" not in runners["agy"].prompts["research"]
    assert "기존 프로젝트 메모리" not in runners["claude"].prompts["plan"]


async def test_existing_memory_block_caps_size_and_adr_count(
    store: MemoryStore, project: Path
) -> None:
    nodes = OrchestraNodes(lambda name: FakeRunner(name), store)
    assert await nodes._existing_memory_block(str(project)) == ""

    store.update_project_context(
        project, status="s" * 1000, summary="m" * 2000, acceptance_criteria="c" * 2000
    )
    for i in range(10):
        store.write_adr(project, f"adr-{i:02d}", "c", "d", "r")
    block = await nodes._existing_memory_block(str(project))
    assert "s" * 300 in block and "s" * 301 not in block
    assert "m" * 800 in block and "m" * 801 not in block
    assert "c" * 500 in block and "c" * 501 not in block
    assert block.count(".md:") == 8  # latest 8 of 10 ADRs
    assert "adr-09" in block and "adr-01" not in block

    adrs_only = await nodes._existing_memory_block(str(project), include_context=False)
    assert "m" * 10 not in adrs_only and "adr-09" in adrs_only


async def test_plan_revision_and_build_fix_loop_resume_previous_session(
    tmp_path: Path, store: MemoryStore, project: Path
) -> None:
    review = [
        FakeResponse(text=json.dumps({"passed": False, "issues": ["기준1 미달"]})),
        FakeResponse(text=json.dumps({"passed": True, "issues": []})),
    ]
    runners = _runners(agy={"review": review})
    async with _saver(tmp_path) as saver:
        graph = build_workflow(runners.__getitem__, store, saver)
        await graph.ainvoke(_start(project, "ss"), _cfg("ss"))
        await graph.ainvoke(
            Command(resume={"action": "revise", "feedback": "JWT로"}), _cfg("ss")
        )
        out = await graph.ainvoke(Command(resume="approve"), _cfg("ss"))

    assert out["status"] == "completed"
    plans = runners["claude"].history["plan"]
    assert [o.session_id for o in plans] == [None, "fake-claude-1"]
    builds = runners["claude"].history["build"]
    assert [o.session_id for o in builds] == [None, "fake-claude-3"]  # after 2 plans + 1 build
    # Stages that never loop on the same CLI never resume.
    assert all(o.session_id is None for o in runners["agy"].history["review"])
    assert all(o.session_id is None for o in runners["agy"].history["research"])
    assert out["stage_sessions"] == {"plan": "fake-claude-2", "build": "fake-claude-4"}


async def test_permission_retry_build_resumes_previous_session(
    tmp_path: Path, store: MemoryStore, project: Path
) -> None:
    denial = {"tool_name": "Bash", "tool_input": {"command": "npm install"}}
    builds = [FakeResponse(text="일부", permission_denials=[denial]), FakeResponse(text="완료")]
    runners = _runners(claude={"build": builds})
    async with _saver(tmp_path) as saver:
        graph = build_workflow(runners.__getitem__, store, saver)
        await graph.ainvoke(_start(project, "ps"), _cfg("ps"))
        await graph.ainvoke(Command(resume="approve"), _cfg("ps"))
        await graph.ainvoke(Command(resume="approve"), _cfg("ps"))

    assert [o.session_id for o in runners["claude"].history["build"]] == [None, "fake-claude-2"]


def test_project_lock_registry_normalizes_paths(project: Path) -> None:
    registry = ProjectLockRegistry()
    assert registry.get(project) is registry.get(project / "." / ".." / project.name)
    assert registry.get(project) is not registry.get(project.parent)
