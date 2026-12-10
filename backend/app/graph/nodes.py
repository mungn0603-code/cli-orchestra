"""Graph nodes. Execution nodes call a CLI; *_gate nodes only call interrupt() once.

LangGraph re-runs a node from the top when it is resumed with Command(resume=...), so a CLI
call inside the same node as interrupt() would be paid twice. Execution nodes therefore only
record results; gate nodes read them and pause.
"""

from __future__ import annotations

import asyncio
import json
from collections.abc import Callable
from pathlib import Path
from typing import Any, Literal

from langgraph.config import get_stream_writer
from langgraph.types import Command, interrupt

from backend.app.graph.state import OrchestraState
from backend.app.runners import (
    STAGE_TAG,
    CliRunner,
    ErrorKind,
    PermissionMode,
    RunnerEvent,
    RunOptions,
    RunResult,
)
from backend.app.runners.base import extract_last_json_object
from backend.app.services import (
    add_metrics,
    build_handoff,
    create_snapshot,
    current_head,
    restore_snapshot,
)
from mcp_server.store import MemoryStore

RunnerFactory = Callable[[str], CliRunner]  # cli name ("claude" | "agy") -> runner

FALLBACK_KINDS = frozenset(
    {ErrorKind.RATE_LIMIT.value, ErrorKind.AUTH.value, ErrorKind.TIMEOUT.value}
)
ALTERNATIVE_CLI = {"claude": "agy", "agy": "claude"}
AUTO_PLAN_MODES = frozenset({"auto", "turbo"})
# Only these stages loop on the same CLI (plan revisions, review-fix / permission retries).
SESSION_STAGES = frozenset({"plan", "build"})

# Token budget for pre-existing project memory injected into prompts: (label, key, max chars).
_MEMORY_FIELDS = (
    ("상태", "status", 300),
    ("맥락 요약", "context_summary", 800),
    ("합격 기준", "acceptance_criteria", 500),
)
MAX_MEMORY_ADRS = 8

# Turbo builds run claude in auto permission mode; history-changing git commands stay blocked.
# `git -C <dir>` is blocked too because it would slip past the prefix rules above.
READ_ONLY_TOOLS = ["Read", "Glob", "Grep"]

TURBO_DISALLOWED_TOOLS = [
    "Bash(git commit:*)",
    "Bash(git push:*)",
    "Bash(git merge:*)",
    "Bash(git -C:*)",
    "PowerShell(git commit:*)",
    "PowerShell(git push:*)",
    "PowerShell(git merge:*)",
    "PowerShell(git -C:*)",
]

_PLAN_JSON = (
    '{"summary": "비개발자도 이해할 한두 문장 요약", "why": "왜 이 방식인가", '
    '"alternatives": [{"name": "...", "pros": "...", "cons": "..."}], '
    '"acceptance_criteria": ["검증 가능한 합격 기준", "..."], '
    '"adr": {"title": "...", "context": "...", "decision": "...", '
    '"rejected_alternatives": "..."}}'
)
_REVIEW_JSON = '{"passed": true | false, "issues": ["미달 기준과 이유", "..."]}'
_REVIEW_BLOCKED_ISSUE = "읽기 전용 검토 중 허용되지 않은 명령 실행이 차단되었습니다."
# Passed as --json-schema: agy in plan mode otherwise answers in prose without the JSON object.
_REVIEW_SCHEMA = json.dumps(
    {
        "type": "object",
        "properties": {
            "passed": {"type": "boolean"},
            "issues": {"type": "array", "items": {"type": "string"}},
        },
        "required": ["passed", "issues"],
    },
    separators=(",", ":"),
)

_STATUS_LABEL = {
    "completed": "완료 (검토 합격)",
    "accepted_with_issues": "사람 판단으로 마무리 (검토 미달 항목 있음)",
    "rolled_back": "되돌림 (작업 전 상태로 복원)",
    "aborted": "중단",
    "failed": "실패",
}

# Every gate accepts "cancel" (payload {"rollback": true} restores the pre-build snapshot).
_CANCEL_OPTION = {"action": "cancel", "label": "작업 중단"}


def _stream_writer() -> Callable[[Any], None] | None:
    try:
        return get_stream_writer()
    except (RuntimeError, KeyError):  # outside a graph run
        return None


def _action(answer: Any) -> tuple[str, dict[str, Any]]:
    """Resume payload is either "approve" or {"action": "approve", ...}."""
    if isinstance(answer, str):
        return answer, {}
    if isinstance(answer, dict):
        return str(answer.get("action", "")), answer
    return "", {}


def _cancel(payload: dict[str, Any], metrics: dict[str, int]) -> Command[Literal["finalize"]]:
    rollback = bool(payload.get("rollback", False))
    return Command(
        goto="finalize",
        update={"status": "rolled_back" if rollback else "aborted", "metrics": metrics},
    )


def _bullets(items: list[str]) -> str:
    return "\n".join(f"- {item}" for item in items)


def _review_mode(state: OrchestraState) -> bool:
    return state.get("approval_mode") == "request_review"


def _error_route(state: OrchestraState) -> str | None:
    error = state.get("last_error")
    if not error:
        return None
    return "fallback_gate" if error["error_kind"] in FALLBACK_KINDS else "finalize"


# --- conditional edges ------------------------------------------------------------------------


def start_route(state: OrchestraState) -> Literal["research", "plan"]:
    return "plan" if state.get("skip_research") else "research"


def after_research(
    state: OrchestraState,
) -> Literal["plan", "research_gate", "fallback_gate", "finalize"]:
    if route := _error_route(state):
        return route  # type: ignore[return-value]
    return "research_gate" if _review_mode(state) else "plan"


def after_plan(state: OrchestraState) -> Literal["plan_gate", "fallback_gate", "finalize"]:
    return _error_route(state) or "plan_gate"  # type: ignore[return-value]


def after_build(
    state: OrchestraState,
) -> Literal["review", "build_gate", "permission_gate", "fallback_gate", "finalize"]:
    if route := _error_route(state):
        return route  # type: ignore[return-value]
    if state.get("permission_denials"):
        return "permission_gate"
    return "build_gate" if _review_mode(state) else "review"


def after_review(
    state: OrchestraState,
) -> Literal["build", "review_limit_gate", "final_gate", "finalize", "fallback_gate"]:
    if route := _error_route(state):
        return route  # type: ignore[return-value]
    if state["review_result"].get("passed"):
        return "final_gate" if _review_mode(state) else "finalize"
    if state["review_loops"] >= state["max_review_loops"]:
        return "review_limit_gate"
    return "build"


class OrchestraNodes:
    def __init__(self, runner_factory: RunnerFactory, memory_store: MemoryStore) -> None:
        self.runner_factory = runner_factory
        self.memory_store = memory_store

    # --- helpers ------------------------------------------------------------------------

    async def _run(
        self,
        state: OrchestraState,
        stage: str,
        body: str,
        permission_mode: PermissionMode = PermissionMode.PLAN,
        disallowed_tools: list[str] | None = None,
        session_id: str | None = None,
        allowed_tools: list[str] | None = None,
        json_schema: str | None = None,
    ) -> RunResult:
        writer = _stream_writer()

        def on_event(event: RunnerEvent) -> None:
            # Live events go to the custom stream channel only, never into checkpointed state.
            if writer is not None:
                writer({"stage": stage, **event.model_dump(mode="json")})

        runner = self.runner_factory(state["role_assignments"][stage])
        if session_id is None and stage in SESSION_STAGES:
            session_id = (state.get("stage_sessions") or {}).get(stage) or None
        options = RunOptions(
            cwd=Path(state["project_dir"]),
            permission_mode=permission_mode,
            model=(state.get("role_models") or {}).get(stage) or None,
            session_id=session_id,
            tools=list(READ_ONLY_TOOLS) if permission_mode == PermissionMode.PLAN else None,
            disallowed_tools=disallowed_tools,
            allowed_tools=allowed_tools,
            json_schema=json_schema,
        )
        return await runner.run(f"{STAGE_TAG.format(stage)}\n{body}", options, on_event)

    @staticmethod
    def _session_update(
        state: OrchestraState, stage: str, result: RunResult
    ) -> dict[str, dict[str, str]]:
        """Remember a successful plan/build session so the next same-stage run can resume it."""
        if stage not in SESSION_STAGES or not result.session_id:
            return {}
        return {"stage_sessions": {**(state.get("stage_sessions") or {}), stage: result.session_id}}

    async def _existing_memory_block(
        self, project_dir: str, *, include_context: bool = True
    ) -> str:
        """Compact, size-capped view of what project memory already holds ("" when empty)."""
        project = Path(project_dir)
        lines: list[str] = []
        if include_context:
            context = await asyncio.to_thread(self.memory_store.read_project_context, project)
            for label, key, cap in _MEMORY_FIELDS:
                if text := (context.get(key) or "").strip():
                    lines.append(f"- {label}: {text[:cap]}")
        adrs = await asyncio.to_thread(self.memory_store.list_adrs, project)
        if adrs:
            lines.append("- 기존 ADR:")
            lines += [f"  - {a['file_name']}: {a['title']}" for a in adrs[-MAX_MEMORY_ADRS:]]
        if not lines:
            return ""
        return "## 기존 프로젝트 메모리\n" + "\n".join(lines)

    @staticmethod
    def _metrics(state: OrchestraState, result: RunResult, **extra: int) -> dict[str, int]:
        return add_metrics(
            state.get("metrics"),
            duration_ms=result.duration_ms,
            total_tokens=result.usage.total_tokens,
            **extra,
        )

    def _failure(self, state: OrchestraState, stage: str, result: RunResult) -> dict[str, Any]:
        kind = result.error_kind.value
        update: dict[str, Any] = {
            "last_error": {
                "stage": stage,
                "cli": state["role_assignments"][stage],
                "error_kind": kind,
                "message": result.error_message[:500],
            },
            "metrics": self._metrics(state, result),
        }
        if kind not in FALLBACK_KINDS:
            update["status"] = "failed"
        return update

    @staticmethod
    def _handoff(
        state: OrchestraState, stage: str, result_text: str, instruction: str
    ) -> tuple[str, dict[str, int]]:
        """Return the handoff note and its compaction metrics (raw_chars, compacted_chars)."""
        plan = state.get("plan_doc") or {}
        decisions = [
            text
            for text in (plan.get("why", ""), (plan.get("adr") or {}).get("decision", ""))
            if text
        ]
        note = build_handoff(
            goal=state["user_request"],
            decisions=decisions,
            acceptance_criteria=state.get("acceptance_criteria") or plan.get(
                "acceptance_criteria", []
            ),
            previous_stage=stage,
            previous_result=result_text,
            next_instruction=instruction,
        )
        # What the next stage would get without compaction: every accumulated output so far.
        # A set so the same text (e.g. build_summary passed as result_text) counts once.
        raw_parts = {
            state["user_request"],
            state.get("prior_context", ""),
            state.get("research_brief", ""),
            json.dumps(plan, ensure_ascii=False) if plan else "",
            state.get("build_summary", ""),
            result_text,
        }
        return note, {"raw_chars": sum(map(len, raw_parts)), "compacted_chars": len(note)}

    def _retry_build(
        self,
        state: OrchestraState,
        payload: dict[str, Any],
        metrics: dict[str, int],
        **extra: Any,
    ) -> Command[Literal["build"]]:
        """Gate "retry": rebuild; optional payload["feedback"] becomes the builder's handoff."""
        update: dict[str, Any] = {"metrics": metrics, **extra}
        if feedback := str(payload.get("feedback", "")).strip():
            handoff, sizes = self._handoff(
                state, "review", feedback, "사용자 수정 요청을 반영해 고쳐라."
            )
            update["handoff_summary"] = handoff
            update["metrics"] = add_metrics(metrics, **sizes)
        return Command(goto="build", update=update)

    # --- execution nodes ----------------------------------------------------------------

    async def research(self, state: OrchestraState) -> dict[str, Any]:
        notes = await asyncio.to_thread(
            self.memory_store.search_troubleshooting, state["user_request"], 5
        )
        note_lines = [f"{n['title']}: {n['fix']}" for n in notes]
        lines = [
            "역할: 조사자 (읽기 전용).",
            "아래 요청을 구현하기 위한 모범 사례와 주의점을 조사해 짧게 요약하라.",
            f"요청: {state['user_request']}",
        ]
        if prior := state.get("prior_context"):
            lines += ["이전 작업 요약·맥락:", prior]
        if memory := await self._existing_memory_block(state["project_dir"]):
            lines.append(memory)
        lines += [
            "과거 실수 노트 (같은 실수를 반복하지 말 것):",
            _bullets(note_lines) or "- (없음)",
        ]
        result = await self._run(state, "research", "\n".join(lines))
        if not result.ok:
            return self._failure(state, "research", result)
        handoff, sizes = self._handoff(
            state, "research", result.text, "'왜' 중심으로 기획하라."
        )
        return {
            "research_brief": result.text,
            "troubleshooting_notes": note_lines,
            "handoff_summary": handoff,
            "metrics": self._metrics(state, result, troubleshooting_hits=len(notes), **sizes),
            "last_error": {},
        }

    async def plan(self, state: OrchestraState) -> dict[str, Any]:
        parts = [
            "역할: 기획자 (읽기 전용). 아래 전달서를 바탕으로 '왜' 중심 기획을 하라.",
            "대안을 비교하고, 검증 가능한 합격 기준과 ADR 초안을 만든다.",
        ]
        if prior := state.get("prior_context"):
            parts.append(f"## 이전 작업 요약·맥락\n{prior}")
        # With a research handoff, status/summary are not repeated: only existing ADR titles.
        memory = await self._existing_memory_block(
            state["project_dir"], include_context=bool(state.get("skip_research"))
        )
        if memory:
            parts.append(memory)
        # skip_research: no research handoff exists yet, so pass the request itself.
        parts.append(state.get("handoff_summary") or f"요청: {state['user_request']}")
        if feedback := state.get("plan_feedback"):
            previous = (state.get("plan_doc") or {}).get("summary", "")
            parts += [f"직전 기획 요약: {previous}", f"사용자 수정 요청: {feedback}"]
        parts.append(f"마지막 줄에 다음 형식의 JSON 객체 하나만 출력하라:\n{_PLAN_JSON}")
        result = await self._run(state, "plan", "\n\n".join(parts))
        if not result.ok:
            return self._failure(state, "plan", result)
        parsed = extract_last_json_object(result.text) or {}
        plan_doc = {
            "summary": str(parsed.get("summary") or result.text[:300]),
            "why": str(parsed.get("why") or ""),
            "alternatives": list(parsed.get("alternatives") or []),
            "acceptance_criteria": [str(c) for c in parsed.get("acceptance_criteria") or []],
            "adr": {k: str(v) for k, v in (parsed.get("adr") or {}).items()},
        }
        return {
            **self._session_update(state, "plan", result),
            "plan_doc": plan_doc,
            "plan_approved": False,
            "metrics": self._metrics(state, result),
            "last_error": {},
        }

    async def build(self, state: OrchestraState) -> dict[str, Any]:
        snapshot = state.get("git_snapshot")
        if snapshot is None:  # plan_gate normally records it; fallback only
            snapshot = await create_snapshot(state["project_dir"]) or {}
        parts = [
            "역할: 구현자. 아래 전달서의 승인된 기획과 합격 기준대로 구현하라.",
            "커밋·푸시는 하지 않는다.",
            state.get("handoff_summary", ""),
        ]
        if approved := state.get("approved_permissions"):
            parts.append(f"사용자가 승인한 권한 요청:\n{_bullets([str(a) for a in approved])}")
        mode = PermissionMode(state.get("build_permission_mode") or PermissionMode.DEFAULT.value)
        disallowed: list[str] | None = None
        if state.get("approval_mode") == "turbo":
            cli = state["role_assignments"]["build"]
            if cli == "claude":
                mode, disallowed = PermissionMode.AUTO, TURBO_DISALLOWED_TOOLS
            elif (writer := _stream_writer()) is not None:
                # No git-write block list exists for other CLIs, so they never get auto mode.
                writer(
                    {
                        "stage": "build",
                        "runner": cli,
                        "kind": "warning",
                        "message": (
                            f"터보 모드 자동 권한은 claude 전용입니다. "
                            f"{cli}는 {mode.value} 권한으로 구현합니다."
                        ),
                    }
                )
        # Tools the user approved at permission_gate: unique names, in approval order.
        allowed = list(
            dict.fromkeys(
                name
                for item in state.get("approved_permissions") or []
                if isinstance(item, dict)
                and isinstance(name := item.get("tool_name"), str)
                and name
            )
        )
        result = await self._run(
            state,
            "build",
            "\n\n".join(parts),
            mode,
            disallowed,
            allowed_tools=allowed or None,
        )
        head_after = await current_head(state["project_dir"])
        if not result.ok:
            return {
                "git_snapshot": snapshot,
                "head_after": head_after,
                **self._failure(state, "build", result),
            }
        return {
            **self._session_update(state, "build", result),
            "git_snapshot": snapshot,
            "head_after": head_after,
            "build_summary": result.text,
            "permission_denials": result.permission_denials,
            "metrics": self._metrics(state, result),
            "last_error": {},
        }

    async def review(self, state: OrchestraState) -> dict[str, Any]:
        # Built here (not by build_node) so a permission-gated rebuild still receives the
        # builder's handoff, not a reviewer instruction.
        handoff, sizes = self._handoff(
            state, "build", state.get("build_summary", ""), "합격 기준과 1:1로 대조하라."
        )
        body = "\n\n".join(
            [
                "역할: 검토자 (읽기 전용).\n"
                "읽기 전용 모드이므로 셸 명령(pytest 등)을 실행하거나 파일을 수정하지 마라. "
                "소스·테스트 파일을 읽고 구현자가 보고한 테스트 결과만으로 "
                "승인된 합격 기준을 하나씩 대조해 통과 여부를 판정하라.",
                handoff,
                f"마지막 줄에 다음 형식의 JSON 객체 하나만 출력하라:\n{_REVIEW_JSON}",
            ]
        )
        result = await self._run(state, "review", body, json_schema=_REVIEW_SCHEMA)
        if not result.ok:
            return self._failure(state, "review", result)
        parsed = extract_last_json_object(result.text) or {}
        passed = parsed.get("passed") is True
        issues = [str(i) for i in parsed.get("issues") or []]
        if not passed and not issues:
            issues = [
                _REVIEW_BLOCKED_ISSUE
                if not parsed and result.permission_denials
                else "검토 결과 JSON을 해석하지 못했습니다."
            ]
        update: dict[str, Any] = {
            "review_result": {"passed": passed, "issues": issues},
            "review_loops": state.get("review_loops", 0) + (0 if passed else 1),
            "metrics": self._metrics(state, result, **sizes),
            "last_error": {},
        }
        if not passed:
            update["handoff_summary"], more = self._handoff(
                state, "review", _bullets(issues), "검토에서 지적된 문제를 모두 고쳐라."
            )
            update["metrics"] = add_metrics(update["metrics"], **more)
        return update

    async def finalize(self, state: OrchestraState) -> dict[str, Any]:
        status = state.get("status", "running")
        if status == "running":
            status = "completed"
        note = ""
        if status == "rolled_back":
            restored = await restore_snapshot(state["project_dir"], state.get("git_snapshot"))
            note = "작업 전 git 상태로 복원함" if restored else "복원할 git 스냅샷 없음"
        metrics = add_metrics(state.get("metrics"))
        review = state.get("review_result") or {}
        error = state.get("last_error") or {}
        lines = [
            f"# 작업 결과: {_STATUS_LABEL.get(status, status)}",
            "",
            f"- 요청: {state['user_request']}",
            f"- 기획 요약: {(state.get('plan_doc') or {}).get('summary', '(기획 전 종료)')}",
            f"- 구현 결과: {(state.get('build_summary') or '(구현 전 종료)')[:300]}",
        ]
        if review:
            verdict = "합격" if review.get("passed") else "미달"
            lines.append(f"- 검토: {verdict} {'; '.join(review.get('issues') or [])}".rstrip())
        if error:
            lines.append(f"- 오류: {error['stage']} 단계 {error['cli']} {error['error_kind']}")
        if note:
            lines.append(f"- {note}")
        lines += [
            "",
            "## 실측 지표",
            f"- 소요 시간(CLI 합계): {metrics['duration_ms']} ms",
            f"- 토큰(참고값): {metrics['total_tokens']}",
            f"- 사람 개입: {metrics['human_interventions']}회",
            f"- 실수 노트 적중: {metrics['troubleshooting_hits']}건",
            f"- 전달서 압축: 원문 {metrics['raw_chars']}자 → {metrics['compacted_chars']}자",
        ]
        summary = "\n".join(lines)
        # Single writer: only the orchestrator updates project memory, never the CLIs.
        await asyncio.to_thread(
            self.memory_store.update_project_context,
            Path(state["project_dir"]),
            status=f"{status}\n\n{_STATUS_LABEL.get(status, status)}",
            summary=summary,
        )
        return {"status": status, "final_summary": summary, "metrics": metrics}

    # --- gate nodes: one interrupt(), no CLI calls ----------------------------------------
    # An unknown resume action re-enters the same gate and asks again.

    async def research_gate(
        self, state: OrchestraState
    ) -> Command[Literal["plan", "finalize", "research_gate"]]:
        answer = interrupt(
            {
                "type": "research_review",
                "title": "조사 결과 확인",
                "research_brief": state.get("research_brief", ""),
                "troubleshooting_notes": state.get("troubleshooting_notes", []),
                "options": [
                    {"action": "approve", "label": "조사 확인, 기획 진행"},
                    _CANCEL_OPTION,
                ],
            }
        )
        action, payload = _action(answer)
        metrics = add_metrics(state.get("metrics"), human_interventions=1)
        if action == "cancel":
            return _cancel(payload, metrics)
        if action == "approve":
            return Command(goto="plan", update={"metrics": metrics})
        return Command(goto="research_gate")

    async def plan_gate(
        self, state: OrchestraState
    ) -> Command[Literal["build", "plan", "plan_gate", "finalize"]]:
        plan = state["plan_doc"]
        metrics = add_metrics(state.get("metrics"))
        # Auto-approve only a plan that has acceptance criteria; an empty list (e.g. the plan
        # JSON failed to parse) falls through to the human gate instead of building blind.
        if state.get("approval_mode") in AUTO_PLAN_MODES and plan.get("acceptance_criteria"):
            action, payload = "approve", {}  # no human involved: interventions stay unchanged
        else:
            answer = interrupt(
                {
                    "type": "plan_approval",
                    "title": "기획 승인",
                    "summary": plan["summary"],
                    "why": plan["why"],
                    "alternatives": plan["alternatives"],
                    "acceptance_criteria": plan["acceptance_criteria"],
                    "options": [
                        {"action": "approve", "label": "이대로 승인하고 구현 시작"},
                        {"action": "revise", "label": "수정 요청 (feedback에 원하는 방향 입력)"},
                        _CANCEL_OPTION,
                    ],
                }
            )
            action, payload = _action(answer)
            metrics = add_metrics(metrics, human_interventions=1)
        if action == "cancel":
            return _cancel(payload, metrics)
        if action == "revise":
            feedback = str(payload.get("feedback", ""))
            return Command(goto="plan", update={"plan_feedback": feedback, "metrics": metrics})
        if action != "approve":
            return Command(goto="plan_gate")

        # Snapshot BEFORE build starts and commit it with this step's checkpoint, so a crash
        # mid-build still leaves the pre-build state restorable.
        snapshot = state.get("git_snapshot")
        if snapshot is None:
            snapshot = await create_snapshot(state["project_dir"]) or {}
        project = Path(state["project_dir"])
        criteria = plan["acceptance_criteria"]
        await asyncio.to_thread(
            self.memory_store.update_project_context,
            project,
            acceptance_criteria=_bullets(criteria) or "- (합격 기준 없음)",
        )
        adr = plan["adr"]
        adr_file = ""
        if adr.get("title"):
            written = await asyncio.to_thread(
                self.memory_store.write_adr,
                project,
                adr["title"],
                adr.get("context", ""),
                adr.get("decision", ""),
                adr.get("rejected_alternatives", ""),
            )
            adr_file = written["file_path"]
        handoff, sizes = self._handoff(
            {**state, "acceptance_criteria": criteria},
            "plan",
            plan["summary"],
            "승인된 기획대로 구현하라. 합격 기준을 모두 만족시켜라.",
        )
        return Command(
            goto="build",
            update={
                "git_snapshot": snapshot,
                "plan_approved": True,
                "plan_feedback": "",
                "acceptance_criteria": criteria,
                "adr_file": adr_file,
                "handoff_summary": handoff,
                "metrics": add_metrics(metrics, **sizes),
            },
        )

    async def build_gate(
        self, state: OrchestraState
    ) -> Command[Literal["review", "build", "finalize", "build_gate"]]:
        answer = interrupt(
            {
                "type": "build_review",
                "title": "구현 결과 확인",
                "build_summary": state.get("build_summary", ""),
                "options": [
                    {"action": "approve", "label": "구현 확인, 검토 진행"},
                    {"action": "retry", "label": "구현 다시 실행"},
                    _CANCEL_OPTION,
                ],
            }
        )
        action, payload = _action(answer)
        metrics = add_metrics(state.get("metrics"), human_interventions=1)
        if action == "cancel":
            return _cancel(payload, metrics)
        if action == "approve":
            return Command(goto="review", update={"metrics": metrics})
        if action == "retry":
            return self._retry_build(state, payload, metrics)
        return Command(goto="build_gate")

    async def final_gate(
        self, state: OrchestraState
    ) -> Command[Literal["finalize", "build", "final_gate"]]:
        answer = interrupt(
            {
                "type": "final_review",
                "title": "최종 확인",
                "build_summary": state.get("build_summary", ""),
                "review_result": state.get("review_result", {}),
                "options": [
                    {"action": "approve", "label": "최종 확정 및 마무리"},
                    {"action": "retry", "label": "구현 다시 수정"},
                    {"action": "rollback", "label": "작업 전 상태로 되돌리고 마무리"},
                    _CANCEL_OPTION,
                ],
            }
        )
        action, payload = _action(answer)
        metrics = add_metrics(state.get("metrics"), human_interventions=1)
        if action == "cancel":
            return _cancel(payload, metrics)
        if action == "approve":
            return Command(goto="finalize", update={"metrics": metrics})
        if action == "retry":
            return self._retry_build(state, payload, metrics)
        if action == "rollback":
            return Command(goto="finalize", update={"status": "rolled_back", "metrics": metrics})
        return Command(goto="final_gate")

    async def permission_gate(
        self, state: OrchestraState
    ) -> Command[Literal["build", "review", "finalize", "permission_gate"]]:
        denials = state["permission_denials"]
        answer = interrupt(
            {
                "type": "permission_request",
                "title": "권한 승인 요청",
                "denials": denials,
                "options": [
                    {"action": "approve", "label": "허용하고 구현 다시 실행"},
                    {"action": "reject", "label": "거절하고 현재 결과로 검토 진행"},
                    _CANCEL_OPTION,
                ],
            }
        )
        action, payload = _action(answer)
        metrics = add_metrics(state.get("metrics"), human_interventions=1)
        if action == "cancel":
            return _cancel(payload, metrics)
        if action not in ("approve", "reject"):
            return Command(goto="permission_gate")
        update: dict[str, Any] = {"permission_denials": [], "metrics": metrics}
        if action == "reject":
            return Command(goto="review", update=update)
        # Approval widens build to accept_edits; build() passes approved tools via --allowedTools.
        update["build_permission_mode"] = PermissionMode.ACCEPT_EDITS.value
        update["approved_permissions"] = [*state.get("approved_permissions", []), *denials]
        return Command(goto="build", update=update)

    async def review_limit_gate(
        self, state: OrchestraState
    ) -> Command[Literal["build", "finalize", "review_limit_gate"]]:
        answer = interrupt(
            {
                "type": "review_limit",
                "title": f"검토 {state['review_loops']}회 미달 — 판단이 필요합니다",
                "issues": state["review_result"].get("issues", []),
                "options": [
                    {"action": "rollback", "label": "작업 전 상태로 되돌리고 마무리"},
                    {"action": "retry", "label": "한 번 더 구현·검토 반복"},
                    {"action": "accept", "label": "현재 결과로 마무리"},
                    _CANCEL_OPTION,
                ],
            }
        )
        action, payload = _action(answer)
        metrics = add_metrics(state.get("metrics"), human_interventions=1)
        if action == "cancel":
            return _cancel(payload, metrics)
        if action == "retry":
            return self._retry_build(state, payload, metrics, review_loops=0)
        if action == "accept":
            return Command(
                goto="finalize", update={"status": "accepted_with_issues", "metrics": metrics}
            )
        if action == "rollback":
            return Command(goto="finalize", update={"status": "rolled_back", "metrics": metrics})
        return Command(goto="review_limit_gate")

    async def fallback_gate(
        self, state: OrchestraState
    ) -> Command[Literal["research", "plan", "build", "review", "finalize", "fallback_gate"]]:
        error = state["last_error"]
        alternative = ALTERNATIVE_CLI.get(error["cli"], "")
        if not alternative or state["fallback_switches"] >= state["max_fallback_switches"]:
            # Cap reached (e.g. both CLIs rate limited): stop instead of ping-ponging.
            return Command(goto="finalize", update={"status": "aborted"})
        answer = interrupt(
            {
                "type": "cli_fallback",
                "title": f"{error['cli']} 사용 불가 ({error['error_kind']})",
                "stage": error["stage"],
                "failed_cli": error["cli"],
                "alternative_cli": alternative,
                "reason": error["error_kind"],
                "message": error["message"],
                "options": [
                    {"action": "switch", "label": f"{alternative}(으)로 이어가기"},
                    _CANCEL_OPTION,
                ],
            }
        )
        action, payload = _action(answer)
        metrics = add_metrics(state.get("metrics"), human_interventions=1)
        if action in ("cancel", "abort"):  # "abort": Stage 2 name, still accepted
            return _cancel(payload, metrics)
        if action != "switch":
            return Command(goto="fallback_gate")
        stage = error["stage"]
        # A model name / session id belongs to the failed CLI; never hand it to the alternative.
        updated_models = {k: v for k, v in (state.get("role_models") or {}).items() if k != stage}
        updated_sessions = {
            k: v for k, v in (state.get("stage_sessions") or {}).items() if k != stage
        }
        return Command(
            goto=stage,
            update={
                "role_assignments": {**state["role_assignments"], stage: alternative},
                "role_models": updated_models,
                "stage_sessions": updated_sessions,
                "fallback_switches": state["fallback_switches"] + 1,
                "last_error": {},
                "metrics": metrics,
            },
        )
