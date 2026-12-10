from __future__ import annotations

from typing import Any

from backend.app.runners.base import (
    CliRunner,
    ErrorKind,
    EventKind,
    PermissionMode,
    RunnerEvent,
    RunOptions,
    RunResult,
    TokenUsage,
    classify_error,
    resolve_command,
)

_AGY_MODE_MAP: dict[PermissionMode, str | None] = {
    PermissionMode.PLAN: "plan",
    PermissionMode.DEFAULT: None,
    PermissionMode.ACCEPT_EDITS: "accept-edits",
    PermissionMode.AUTO: "auto",
}

# agy's own --print-timeout must fire before the runner's outer wait_for, so agy gets to emit
# a structured error result instead of being hard-killed mid-write.
_INNER_TIMEOUT_RATIO = 0.9


class AgyCliRunner(CliRunner):
    name = "agy"
    # ponytail: agy -p takes the prompt as its value; stdin prompt support is unverified.
    # Switch to prompt_via_stdin once `agy -p` reading stdin is confirmed.
    prompt_via_stdin = False

    def __init__(self, executable: str = "agy") -> None:
        super().__init__(executable=executable)

    def build_args(self, prompt: str, options: RunOptions) -> list[str]:
        argv = resolve_command(self.executable)
        argv.extend(["-p", prompt, "--output-format", "stream-json"])

        mode = _AGY_MODE_MAP[options.permission_mode]
        if mode is not None:
            argv.extend(["--mode", mode])
        inner_timeout = int(options.timeout_seconds * _INNER_TIMEOUT_RATIO)
        if inner_timeout >= 1:
            argv.extend(["--print-timeout", f"{inner_timeout}s"])
        if options.json_schema:
            argv.extend(["--json-schema", options.json_schema])
        if options.model:
            argv.extend(["--model", options.model])
        if options.session_id:
            argv.extend(["--conversation", options.session_id])
        return argv

    def is_result_event(self, payload: dict[str, Any]) -> bool:
        return (
            payload.get("event") == "result"
            or payload.get("type") == "result"
            or "status" in payload
        )

    def stream_events(self, payload: dict[str, Any]) -> list[RunnerEvent]:
        if payload.get("event") == "step_update":
            step = payload.get("step_update")
            if isinstance(step, dict):
                delta = step.get("text_delta")
                if isinstance(delta, str) and delta:
                    return [
                        RunnerEvent(
                            runner=self.name,
                            kind=EventKind.TEXT_DELTA,
                            message=delta,
                        )
                    ]
                step_type = str(step.get("step_type") or "")
                tool_name = step.get("tool_name") or step.get("name")
                if tool_name or "tool" in step_type:
                    return [
                        RunnerEvent(
                            runner=self.name,
                            kind=EventKind.TOOL_USE,
                            message=str(tool_name or step_type),
                            raw=step,
                        )
                    ]
            return []

        kind = str(payload.get("type") or "")
        if kind in ("tool_use", "tool_call"):
            name = str(payload.get("name") or payload.get("tool_name") or "")
            return [
                RunnerEvent(runner=self.name, kind=EventKind.TOOL_USE, message=name, raw=payload)
            ]
        text = payload.get("text") or payload.get("delta") or payload.get("content")
        if isinstance(text, str) and text:
            return [RunnerEvent(runner=self.name, kind=EventKind.TEXT_DELTA, message=text)]
        return []

    def result_from_payload(
        self,
        payload: dict[str, Any],
        stderr: str,
        exit_code: int,
        elapsed_ms: int,
    ) -> RunResult:
        # stream-json wraps the final object inside {"event": "result", "result": {...}}.
        data: dict[str, Any] = (
            payload["result"] if isinstance(payload.get("result"), dict) else payload
        )

        usage_raw: dict[str, Any] = data.get("usage") or {}
        usage = TokenUsage(
            input_tokens=int(usage_raw.get("input_tokens") or 0),
            output_tokens=int(usage_raw.get("output_tokens") or 0),
            cache_read_tokens=int(usage_raw.get("cache_read_tokens") or 0),
            thinking_tokens=int(usage_raw.get("thinking_tokens") or 0),
        )

        status = str(data.get("status") or "").upper()
        response_text = str(data.get("response") or "")
        duration_seconds = data.get("duration_seconds")
        duration_ms = (
            int(float(duration_seconds) * 1000)
            if isinstance(duration_seconds, int | float)
            else elapsed_ms
        )

        error_kind = ErrorKind.NONE
        error_message = ""
        if exit_code != 0 or (status and status != "SUCCESS"):
            error_detail = str(data.get("error") or response_text or stderr.strip())
            error_message = error_detail or f"agy CLI exited with status={status or exit_code}"
            error_kind = classify_error(
                f"{error_message}\n{stderr}",
                exit_code=exit_code if exit_code != 0 else 1,
            )

        # A read-only run that tried a blocked action still exits SUCCESS with an empty response.
        denials_raw = data.get("denied_actions") or []
        denials = [item for item in denials_raw if isinstance(item, dict)]

        return RunResult(
            runner=self.name,
            text=response_text.strip(),
            session_id=data.get("conversation_id"),
            duration_ms=duration_ms,
            usage=usage,
            permission_denials=denials,
            error_kind=error_kind,
            error_message=error_message,
            exit_code=exit_code,
            raw_json=payload,
        )
