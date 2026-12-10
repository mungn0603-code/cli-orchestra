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

_CLAUDE_PERMISSION_MAP: dict[PermissionMode, str] = {
    PermissionMode.PLAN: "plan",
    PermissionMode.DEFAULT: "manual",
    PermissionMode.ACCEPT_EDITS: "acceptEdits",
    PermissionMode.AUTO: "auto",
}


class ClaudeCliRunner(CliRunner):
    name = "claude"
    # claude.cmd runs through cmd.exe: argv prompts break on & | " % and the 8191-char limit,
    # and the variadic --mcp-config <configs...> would swallow a trailing positional prompt.
    prompt_via_stdin = True

    def __init__(self, executable: str = "claude") -> None:
        super().__init__(executable=executable)

    def build_args(self, prompt: str, options: RunOptions) -> list[str]:
        argv = resolve_command(self.executable)
        argv.extend(
            [
                "-p",
                "--permission-prompts",
                "none",
                # claude -p rejects stream-json without --verbose.
                "--output-format",
                "stream-json",
                "--verbose",
                "--permission-mode",
                _CLAUDE_PERMISSION_MAP[options.permission_mode],
            ]
        )
        if options.mcp_config_path is not None:
            argv.extend(
                [
                    "--mcp-config",
                    str(options.mcp_config_path),
                    "--strict-mcp-config",
                    "--disable-slash-commands",
                ]
            )
        elif options.minimal_context:
            # Strip global plugins, hooks, skills and third-party MCP servers while keeping
            # claude.ai OAuth auth, model selection and built-in tools intact.
            argv.append("--safe-mode")
        if options.json_schema:
            argv.extend(["--json-schema", options.json_schema])
        if options.model:
            argv.extend(["--model", options.model])
        if options.tools is not None:
            argv.extend(["--tools", ",".join(options.tools)])
        if options.allowed_tools:
            argv.extend(["--allowedTools", ",".join(options.allowed_tools)])
        if options.disallowed_tools:
            argv.extend(["--disallowedTools", ",".join(options.disallowed_tools)])
        if options.session_id:
            argv.extend(["--resume", options.session_id])
        return argv

    def stream_events(self, payload: dict[str, Any]) -> list[RunnerEvent]:
        if payload.get("type") != "assistant":
            return []
        events: list[RunnerEvent] = []
        for block in (payload.get("message") or {}).get("content") or []:
            if not isinstance(block, dict):
                continue
            if block.get("type") == "text" and block.get("text"):
                events.append(
                    RunnerEvent(runner=self.name, kind=EventKind.TEXT_DELTA, message=block["text"])
                )
            elif block.get("type") == "tool_use":
                events.append(
                    RunnerEvent(
                        runner=self.name,
                        kind=EventKind.TOOL_USE,
                        message=str(block.get("name") or ""),
                        raw=block,
                    )
                )
        return events

    def result_from_payload(
        self,
        payload: dict[str, Any],
        stderr: str,
        exit_code: int,
        elapsed_ms: int,
    ) -> RunResult:
        usage_raw: dict[str, Any] = payload.get("usage") or {}
        usage = TokenUsage(
            input_tokens=int(usage_raw.get("input_tokens") or 0),
            output_tokens=int(usage_raw.get("output_tokens") or 0),
            cache_read_tokens=int(usage_raw.get("cache_read_input_tokens") or 0),
            cache_creation_tokens=int(usage_raw.get("cache_creation_input_tokens") or 0),
            thinking_tokens=int(
                (usage_raw.get("output_tokens_details") or {}).get("thinking_tokens") or 0
            ),
        )

        is_error = bool(payload.get("is_error"))
        api_error_status = payload.get("api_error_status")
        if not isinstance(api_error_status, int):
            api_error_status = None

        result_text = str(payload.get("result") or "")
        denials_raw = payload.get("permission_denials") or []
        denials = [item for item in denials_raw if isinstance(item, dict)]

        error_kind = ErrorKind.NONE
        error_message = ""
        if is_error or exit_code != 0:
            error_message = result_text or stderr.strip() or f"Claude CLI exited with {exit_code}"
            error_kind = classify_error(
                f"{error_message}\n{stderr}",
                exit_code=exit_code if exit_code != 0 else 1,
                api_error_status=api_error_status,
            )

        return RunResult(
            runner=self.name,
            text=result_text,
            session_id=payload.get("session_id"),
            duration_ms=int(payload.get("duration_ms") or elapsed_ms),
            usage=usage,
            permission_denials=denials,
            error_kind=error_kind,
            error_message=error_message,
            exit_code=exit_code,
            raw_json=payload,
        )
