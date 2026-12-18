from __future__ import annotations

import asyncio
import json
import os
import shutil
import signal
import sys
from abc import ABC, abstractmethod
from collections.abc import Awaitable, Callable, Mapping
from enum import StrEnum
from pathlib import Path
from typing import Any

from pydantic import BaseModel, Field

# stream-json lines (tool results, long assistant turns) easily exceed asyncio's 64 KiB default.
_STREAM_LIMIT = 16 * 1024 * 1024
_SCRUBBED_ENV_PREFIXES = ("CLI_ORCHESTRA_",)


def build_subprocess_env(base_env: Mapping[str, str] | None = None) -> dict[str, str]:
    """Return child subprocess env with cli-orchestra server secrets/config scrubbed."""
    source = os.environ if base_env is None else base_env
    env = {
        key: value
        for key, value in source.items()
        if not any(key.upper().startswith(prefix) for prefix in _SCRUBBED_ENV_PREFIXES)
    }
    env.setdefault("PYTHONUTF8", "1")
    return env


class PermissionMode(StrEnum):
    PLAN = "plan"
    DEFAULT = "default"
    ACCEPT_EDITS = "accept_edits"
    AUTO = "auto"


class ErrorKind(StrEnum):
    NONE = "none"
    AUTH = "auth"
    RATE_LIMIT = "rate_limit"
    TIMEOUT = "timeout"
    CANCELLED = "cancelled"
    UNKNOWN = "unknown"


class EventKind(StrEnum):
    """Normalized event contract shared by every runner (consumed by graph nodes and SSE)."""

    STARTED = "started"
    TEXT_DELTA = "text_delta"
    TOOL_USE = "tool_use"
    RESULT = "result"  # terminal, success
    ERROR = "error"  # terminal, failure; raw["error_kind"] holds the ErrorKind


class TokenUsage(BaseModel):
    input_tokens: int = 0
    output_tokens: int = 0
    cache_read_tokens: int = 0
    cache_creation_tokens: int = 0
    thinking_tokens: int = 0

    @property
    def total_tokens(self) -> int:
        return self.input_tokens + self.output_tokens + self.thinking_tokens


class RunnerEvent(BaseModel):
    runner: str
    kind: EventKind
    message: str = ""
    raw: dict[str, Any] = Field(default_factory=dict)


class RunOptions(BaseModel):
    cwd: Path
    permission_mode: PermissionMode = PermissionMode.PLAN
    mcp_config_path: Path | None = None
    json_schema: str | None = None
    model: str | None = None
    tools: list[str] | None = None  # claude --tools allowlist (drops unused schemas)
    disallowed_tools: list[str] | None = None  # claude --disallowedTools rules
    allowed_tools: list[str] | None = None  # claude --allowedTools rules
    minimal_context: bool = True  # skip global plugins/hooks/MCPs when no MCP config is set
    timeout_seconds: float = 300.0
    session_id: str | None = None


class RunResult(BaseModel):
    runner: str
    text: str = ""
    session_id: str | None = None
    duration_ms: int = 0
    usage: TokenUsage = Field(default_factory=TokenUsage)
    permission_denials: list[dict[str, Any]] = Field(default_factory=list)
    error_kind: ErrorKind = ErrorKind.NONE
    error_message: str = ""
    exit_code: int = 0
    raw_json: dict[str, Any] = Field(default_factory=dict)

    @property
    def ok(self) -> bool:
        return self.error_kind == ErrorKind.NONE and self.exit_code == 0


EventCallback = Callable[[RunnerEvent], Awaitable[None] | None]


async def emit_event(callback: EventCallback | None, event: RunnerEvent) -> None:
    if callback is None:
        return
    maybe_coro = callback(event)
    if maybe_coro is not None:
        await maybe_coro


def resolve_command(executable: str) -> list[str]:
    """Resolve an executable name into an argv prefix safe for create_subprocess_exec."""
    if sys.platform == "win32":
        # Prefer native .exe/.cmd/.bat over .ps1 so subprocess_exec can invoke directly.
        for candidate in (f"{executable}.exe", f"{executable}.cmd", f"{executable}.bat"):
            found = shutil.which(candidate)
            if found:
                return [found]
    found = shutil.which(executable)
    if not found:
        return [executable]
    if sys.platform == "win32" and found.lower().endswith(".ps1"):
        return ["powershell", "-NoProfile", "-ExecutionPolicy", "Bypass", "-File", found]
    return [found]


def _parse_json_line(line: str) -> dict[str, Any] | None:
    line = line.strip()
    if not (line.startswith("{") and line.endswith("}")):
        return None
    try:
        parsed = json.loads(line)
    except json.JSONDecodeError:
        return None
    return parsed if isinstance(parsed, dict) else None


def extract_last_json_object(text: str) -> dict[str, Any] | None:
    """Parse the final JSON object from CLI stdout even if warning lines precede it."""
    stripped = text.strip()
    if not stripped:
        return None
    try:
        parsed = json.loads(stripped)
        if isinstance(parsed, dict):
            return parsed
    except json.JSONDecodeError:
        pass

    for line in reversed(stripped.splitlines()):
        parsed = _parse_json_line(line)
        if parsed is not None:
            return parsed

    decoder = json.JSONDecoder()
    last_obj: dict[str, Any] | None = None
    idx = 0
    while idx < len(stripped):
        brace = stripped.find("{", idx)
        if brace == -1:
            break
        try:
            obj, end_idx = decoder.raw_decode(stripped, brace)
            if isinstance(obj, dict):
                last_obj = obj
            idx = end_idx
        except json.JSONDecodeError:
            idx = brace + 1
    return last_obj


# Phrases only, no bare words: model output quoting "quota"/"credential" must not flip the kind.
_RATE_LIMIT_PHRASES = (
    "rate limit",
    "rate_limit",
    "usage limit",
    "quota exceeded",
    "too many requests",
    "hit your limit",
    "resource_exhausted",
)
_AUTH_PHRASES = (
    "unauthorized",
    "not logged in",
    "please log in",
    "authentication failed",
    "authentication_error",
    "invalid api key",
)


def classify_error(
    text: str,
    exit_code: int,
    api_error_status: int | None = None,
) -> ErrorKind:
    lowered = text.lower()
    if api_error_status == 429 or any(p in lowered for p in _RATE_LIMIT_PHRASES):
        return ErrorKind.RATE_LIMIT
    if api_error_status in (401, 403) or any(p in lowered for p in _AUTH_PHRASES):
        return ErrorKind.AUTH
    if exit_code != 0:
        return ErrorKind.UNKNOWN
    return ErrorKind.NONE


async def _kill_tree(proc: asyncio.subprocess.Process, grace_seconds: float = 3.0) -> None:
    """Kill the process and its child tree (taskkill on Windows, process group on POSIX)."""
    if proc.returncode is not None:
        return
    if sys.platform == "win32":
        try:
            killer = await asyncio.create_subprocess_exec(
                "taskkill",
                "/T",
                "/F",
                "/PID",
                str(proc.pid),
                stdout=asyncio.subprocess.DEVNULL,
                stderr=asyncio.subprocess.DEVNULL,
            )
            await killer.wait()
            await asyncio.wait_for(proc.wait(), timeout=grace_seconds)
        except (ProcessLookupError, TimeoutError):
            try:
                proc.kill()
                await proc.wait()
            except ProcessLookupError:
                pass
        return

    # POSIX: only signal the process group when the child owns a distinct pgid
    # (spawned with start_new_session=True); never kill our own process group.
    try:
        raw_pgid = os.getpgid(proc.pid)
        pgid: int | None = raw_pgid if raw_pgid != os.getpgrp() else None
    except ProcessLookupError:
        pgid = None

    try:
        if pgid is not None:
            os.killpg(pgid, signal.SIGTERM)
        else:
            proc.terminate()
        await asyncio.wait_for(proc.wait(), timeout=grace_seconds)
    except (ProcessLookupError, TimeoutError):
        if pgid is not None:
            try:
                os.killpg(pgid, signal.SIGKILL)
            except ProcessLookupError:
                pass
        try:
            proc.kill()
        except ProcessLookupError:
            pass
        try:
            await proc.wait()
        except ProcessLookupError:
            pass


class CliRunner(ABC):
    name: str
    # True: prompt is written to stdin (no argv quoting / cmd.exe / 8191-char limits).
    prompt_via_stdin: bool = False

    def __init__(self, executable: str) -> None:
        self.executable = executable
        # Per-call state lives in run(); these sets only let cancel() reach every live call.
        self._active: set[asyncio.subprocess.Process] = set()
        self._cancelled: set[asyncio.subprocess.Process] = set()

    @abstractmethod
    def build_args(self, prompt: str, options: RunOptions) -> list[str]:
        """Build full argv list for non-interactive invocation."""

    @abstractmethod
    def result_from_payload(
        self,
        payload: dict[str, Any],
        stderr: str,
        exit_code: int,
        elapsed_ms: int,
    ) -> RunResult:
        """Convert the CLI's final result object into a normalized RunResult."""

    def is_result_event(self, payload: dict[str, Any]) -> bool:
        return payload.get("type") == "result"

    def stream_events(self, payload: dict[str, Any]) -> list[RunnerEvent]:
        """Map one intermediate stream-json object to text_delta / tool_use events."""
        return []

    def parse_output(
        self,
        stdout: str,
        stderr: str,
        exit_code: int,
        elapsed_ms: int,
    ) -> RunResult:
        """Fallback when no result event was streamed: scan stdout for the last JSON object."""
        payload = extract_last_json_object(stdout)
        if payload is not None:
            return self.result_from_payload(payload, stderr, exit_code, elapsed_ms)
        combined = "\n".join(part for part in (stderr.strip(), stdout.strip()) if part)
        error_kind = classify_error(combined, exit_code)
        return RunResult(
            runner=self.name,
            text=stdout.strip(),
            duration_ms=elapsed_ms,
            error_kind=error_kind if exit_code != 0 else ErrorKind.UNKNOWN,
            error_message=combined or f"{self.name} CLI did not return valid JSON output",
            exit_code=exit_code,
        )

    async def run(
        self,
        prompt: str,
        options: RunOptions,
        on_event: EventCallback | None = None,
    ) -> RunResult:
        argv = self.build_args(prompt, options)
        await emit_event(
            on_event,
            RunnerEvent(
                runner=self.name,
                kind=EventKind.STARTED,
                message=f"Starting {self.name} ({options.permission_mode.value})",
                raw={"cwd": str(options.cwd)},
            ),
        )

        loop = asyncio.get_running_loop()
        start = loop.time()
        env = build_subprocess_env()
        spawn_kwargs: dict[str, Any] = {}
        if os.name != "nt":
            spawn_kwargs["start_new_session"] = True

        try:
            proc = await asyncio.create_subprocess_exec(
                *argv,
                cwd=str(options.cwd),
                stdin=asyncio.subprocess.PIPE,
                stdout=asyncio.subprocess.PIPE,
                stderr=asyncio.subprocess.PIPE,
                env=env,
                limit=_STREAM_LIMIT,
                **spawn_kwargs,
            )
        except (FileNotFoundError, NotADirectoryError) as exc:
            result = RunResult(
                runner=self.name,
                duration_ms=int((loop.time() - start) * 1000),
                error_kind=ErrorKind.UNKNOWN,
                error_message=f"Cannot start {self.executable}: {exc}",
                exit_code=127,
            )
            return await self._finish(result, on_event)

        self._active.add(proc)
        try:
            stdout_text, stderr_text, final = await asyncio.wait_for(
                self._stream(proc, prompt, on_event),
                timeout=options.timeout_seconds,
            )
        except TimeoutError:
            await _kill_tree(proc)
            result = RunResult(
                runner=self.name,
                duration_ms=int((loop.time() - start) * 1000),
                error_kind=ErrorKind.TIMEOUT,
                error_message=f"{self.name} timed out after {options.timeout_seconds:.1f}s",
                exit_code=124,
            )
            return await self._finish(result, on_event)
        except BaseException:
            # Task cancellation (CancelledError) or a failing on_event callback: never leave
            # the CLI tree running behind us.
            await _kill_tree(proc)
            raise
        finally:
            self._active.discard(proc)
            was_cancelled = proc in self._cancelled
            self._cancelled.discard(proc)

        elapsed_ms = int((loop.time() - start) * 1000)
        exit_code = proc.returncode if proc.returncode is not None else 1

        if was_cancelled:
            result = RunResult(
                runner=self.name,
                duration_ms=elapsed_ms,
                error_kind=ErrorKind.CANCELLED,
                error_message=f"{self.name} execution was cancelled by user",
                exit_code=exit_code,
            )
        elif final is not None:
            result = self.result_from_payload(final, stderr_text, exit_code, elapsed_ms)
        else:
            result = self.parse_output(stdout_text, stderr_text, exit_code, elapsed_ms)
        return await self._finish(result, on_event)

    async def _stream(
        self,
        proc: asyncio.subprocess.Process,
        prompt: str,
        on_event: EventCallback | None,
    ) -> tuple[str, str, dict[str, Any] | None]:
        assert proc.stdin and proc.stdout and proc.stderr

        async def feed_stdin() -> None:
            try:
                if self.prompt_via_stdin:
                    proc.stdin.write(prompt.encode("utf-8"))
                    await proc.stdin.drain()
                proc.stdin.close()
            except (BrokenPipeError, ConnectionResetError):
                pass  # child exited without reading stdin; its exit code tells the story

        lines: list[str] = []
        final: dict[str, Any] | None = None
        # stdin, stdout and stderr are all serviced concurrently so no pipe buffer can fill up.
        async with asyncio.TaskGroup() as tg:
            tg.create_task(feed_stdin())
            stderr_task = tg.create_task(proc.stderr.read())
            while raw_line := await proc.stdout.readline():
                line = raw_line.decode("utf-8", errors="replace")
                lines.append(line)
                payload = _parse_json_line(line)
                if payload is None:
                    continue
                if self.is_result_event(payload):
                    final = payload
                    continue
                for event in self.stream_events(payload):
                    await emit_event(on_event, event)
        await proc.wait()
        stderr_text = stderr_task.result().decode("utf-8", errors="replace")
        return "".join(lines), stderr_text, final

    async def _finish(self, result: RunResult, on_event: EventCallback | None) -> RunResult:
        await emit_event(
            on_event,
            RunnerEvent(
                runner=self.name,
                kind=EventKind.RESULT if result.ok else EventKind.ERROR,
                message=result.error_message or result.text,
                raw={
                    "exit_code": result.exit_code,
                    "duration_ms": result.duration_ms,
                    "error_kind": result.error_kind.value,
                    "session_id": result.session_id,
                },
            ),
        )
        return result

    async def cancel(self) -> None:
        """Stop every in-flight call of this runner; each returns an ErrorKind.CANCELLED result.

        To stop a single call, cancel its asyncio task instead (the process tree is killed and
        CancelledError propagates).
        """
        for proc in list(self._active):
            self._cancelled.add(proc)
            await _kill_tree(proc)
