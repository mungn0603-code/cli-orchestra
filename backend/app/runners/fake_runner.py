from __future__ import annotations

import json
import re
from dataclasses import dataclass, field
from typing import Any

from backend.app.runners.base import (
    CliRunner,
    ErrorKind,
    EventCallback,
    EventKind,
    RunnerEvent,
    RunOptions,
    RunResult,
    TokenUsage,
    emit_event,
)

# Graph nodes prefix every prompt with this tag; FakeRunner reads it to pick the scripted reply.
STAGE_TAG = "[cli-orchestra stage={}]"
_STAGE_RE = re.compile(r"\[cli-orchestra stage=(\w+)\]")


@dataclass
class FakeResponse:
    text: str = ""
    usage: dict[str, int] = field(default_factory=lambda: {"input_tokens": 10, "output_tokens": 5})
    error_kind: ErrorKind = ErrorKind.NONE
    permission_denials: list[dict[str, Any]] = field(default_factory=list)
    duration_ms: int = 1


_DEFAULT_PLAN = {
    "summary": "요청을 작은 단위로 나눠 구현합니다.",
    "why": "변경 범위를 좁혀야 검토와 되돌리기가 쉽습니다.",
    "alternatives": [{"name": "한 번에 전체 구현", "pros": "빠름", "cons": "검토 어려움"}],
    "acceptance_criteria": ["기존 테스트가 모두 통과한다"],
    "adr": {
        "title": "작은 단위 구현",
        "context": "요청 범위가 넓다.",
        "decision": "작은 단위로 나눠 구현한다.",
        "rejected_alternatives": "한 번에 전체 구현: 검토가 어렵다.",
    },
}

# Demo mode works out of the box: plan/review replies are valid JSON the nodes can parse.
DEFAULT_SCRIPT: dict[str, FakeResponse] = {
    "research": FakeResponse(text="조사 요약: 관련 모범 사례를 정리했습니다."),
    "plan": FakeResponse(text=json.dumps(_DEFAULT_PLAN, ensure_ascii=False)),
    "build": FakeResponse(text="구현 완료: 요청한 변경을 적용했습니다."),
    "review": FakeResponse(text=json.dumps({"passed": True, "issues": []})),
}


def stage_of(prompt: str) -> str:
    match = _STAGE_RE.search(prompt)
    return match.group(1) if match else ""


class FakeRunner(CliRunner):
    """Deterministic CliRunner for demos, CI and graph tests; never starts a process.

    `script` maps a stage to one response or a queue of responses. A queue is consumed in
    order and its last item repeats once exhausted (e.g. "always rate limited").
    """

    def __init__(
        self,
        name: str = "fake",
        script: dict[str, FakeResponse | list[FakeResponse]] | None = None,
    ) -> None:
        super().__init__(executable=name)
        self.name = name
        self._script = {
            k: list(v) if isinstance(v, list) else [v] for k, v in (script or {}).items()
        }
        self.calls: list[str] = []  # stage of every run() call, in order

    def build_args(self, prompt: str, options: RunOptions) -> list[str]:
        return [self.name]

    def result_from_payload(
        self,
        payload: dict[str, Any],
        stderr: str,
        exit_code: int,
        elapsed_ms: int,
    ) -> RunResult:
        raise NotImplementedError("FakeRunner builds RunResult directly in run()")

    def _next(self, stage: str) -> FakeResponse:
        queue = self._script.get(stage)
        if not queue:
            return DEFAULT_SCRIPT.get(stage, FakeResponse(text=f"[{self.name}] {stage} ok"))
        return queue.pop(0) if len(queue) > 1 else queue[0]

    async def run(
        self,
        prompt: str,
        options: RunOptions,
        on_event: EventCallback | None = None,
    ) -> RunResult:
        stage = stage_of(prompt)
        self.calls.append(stage)
        reply = self._next(stage)
        await emit_event(
            on_event,
            RunnerEvent(
                runner=self.name,
                kind=EventKind.STARTED,
                message=f"Starting {self.name} ({options.permission_mode.value})",
                raw={"cwd": str(options.cwd), "fake": True},
            ),
        )
        ok = reply.error_kind == ErrorKind.NONE
        if ok:
            for line in reply.text.splitlines(keepends=True):
                await emit_event(
                    on_event, RunnerEvent(runner=self.name, kind=EventKind.TEXT_DELTA, message=line)
                )
        result = RunResult(
            runner=self.name,
            text=reply.text if ok else "",
            session_id=f"fake-{self.name}-{len(self.calls)}",
            duration_ms=reply.duration_ms,
            usage=TokenUsage(**reply.usage),
            permission_denials=list(reply.permission_denials),
            error_kind=reply.error_kind,
            error_message="" if ok else f"fake {reply.error_kind.value}",
            exit_code=0 if ok else 1,
        )
        return await self._finish(result, on_event)
