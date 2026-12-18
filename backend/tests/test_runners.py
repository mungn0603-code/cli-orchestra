from __future__ import annotations

import asyncio
import json
import os
import sys
from pathlib import Path

import pytest

from backend.app.graph.nodes import TURBO_DISALLOWED_TOOLS
from backend.app.runners import (
    AgyCliRunner,
    ClaudeCliRunner,
    ErrorKind,
    EventKind,
    PermissionMode,
    RunnerEvent,
    RunOptions,
)
from backend.app.runners.base import _kill_tree, build_subprocess_env, classify_error

windows_only = pytest.mark.skipif(sys.platform != "win32", reason="Windows cmd.exe / taskkill")
posix_only = pytest.mark.skipif(os.name == "nt", reason="POSIX process groups")


class _ScriptedClaudeRunner(ClaudeCliRunner):
    """Real ClaudeCliRunner pipeline (stdin prompt, stream parsing) with a fake executable."""

    def __init__(self, argv: list[str]) -> None:
        super().__init__(executable=argv[0])
        self._argv = argv

    def build_args(self, prompt: str, options: RunOptions) -> list[str]:
        return list(self._argv)


class _ScriptedAgyRunner(AgyCliRunner):
    def __init__(self, script_path: Path) -> None:
        super().__init__(executable=sys.executable)
        self._script_path = script_path

    def build_args(self, prompt: str, options: RunOptions) -> list[str]:
        return [sys.executable, str(self._script_path), prompt]


def _script(tmp_path: Path, name: str, body: str) -> Path:
    path = tmp_path / name
    path.write_text(body, encoding="utf-8")
    return path


def _pid_alive(pid: int) -> bool:
    if sys.platform == "win32":
        import ctypes

        kernel32 = ctypes.windll.kernel32
        handle = kernel32.OpenProcess(0x1000, False, pid)  # PROCESS_QUERY_LIMITED_INFORMATION
        if not handle:
            return False
        code = ctypes.c_ulong()
        kernel32.GetExitCodeProcess(handle, ctypes.byref(code))
        kernel32.CloseHandle(handle)
        return code.value == 259  # STILL_ACTIVE
    try:
        os.kill(pid, 0)
    except ProcessLookupError:
        return False
    return True


# Echoes stdin back as a claude-style result event.
_ECHO_STDIN = """
import json, sys
prompt = sys.stdin.read()
print(json.dumps({"type": "result", "result": prompt, "session_id": "s1",
                  "duration_ms": 42, "is_error": False,
                  "usage": {"input_tokens": 5, "output_tokens": 3}}))
"""


def test_claude_build_args_prompt_not_in_argv_and_strict_mcp(tmp_path: Path) -> None:
    runner = ClaudeCliRunner(executable="claude")
    mcp_file = tmp_path / "mcp.json"
    options = RunOptions(
        cwd=tmp_path,
        permission_mode=PermissionMode.PLAN,
        mcp_config_path=mcp_file,
        model="sonnet",
    )
    argv = runner.build_args("Analyze architecture", options)

    assert "Analyze architecture" not in argv
    assert runner.prompt_via_stdin
    assert "-p" in argv
    assert argv[argv.index("--permission-prompts") + 1] == "none"
    assert argv[argv.index("--permission-mode") + 1] == "plan"
    assert argv[argv.index("--output-format") + 1] == "stream-json"
    assert "--verbose" in argv
    assert argv[argv.index("--mcp-config") + 1] == str(mcp_file)
    assert "--strict-mcp-config" in argv
    assert "--disable-slash-commands" in argv
    assert "--safe-mode" not in argv


def test_claude_build_args_minimal_context_and_tools(tmp_path: Path) -> None:
    runner = ClaudeCliRunner(executable="claude")
    argv = runner.build_args(
        "x",
        RunOptions(cwd=tmp_path, permission_mode=PermissionMode.PLAN, tools=["Read", "Glob"]),
    )
    assert "--safe-mode" in argv
    assert argv[argv.index("--tools") + 1] == "Read,Glob"

    full_argv = runner.build_args("x", RunOptions(cwd=tmp_path, minimal_context=False))
    assert "--safe-mode" not in full_argv
    assert "--tools" not in full_argv


def test_claude_build_args_turbo_disallowed_tools(tmp_path: Path) -> None:
    runner = ClaudeCliRunner(executable="claude")
    options = RunOptions(
        cwd=tmp_path,
        permission_mode=PermissionMode.AUTO,
        disallowed_tools=TURBO_DISALLOWED_TOOLS,
    )
    argv = runner.build_args("x", options)

    assert argv[argv.index("--permission-mode") + 1] == "auto"
    assert argv[argv.index("--disallowedTools") + 1] == ",".join(TURBO_DISALLOWED_TOOLS)
    assert "Bash(git push:*)" in argv[argv.index("--disallowedTools") + 1]
    assert "--disallowedTools" not in runner.build_args("x", RunOptions(cwd=tmp_path))


def test_claude_build_args_allowed_tools(tmp_path: Path) -> None:
    runner = ClaudeCliRunner(executable="claude")
    argv = runner.build_args("x", RunOptions(cwd=tmp_path, allowed_tools=["Bash", "Edit"]))
    assert argv[argv.index("--allowedTools") + 1] == "Bash,Edit"
    assert "--allowedTools" not in runner.build_args("x", RunOptions(cwd=tmp_path))


def test_agy_build_args_inner_timeout_shorter_than_outer(tmp_path: Path) -> None:
    runner = AgyCliRunner(executable="agy")
    options = RunOptions(
        cwd=tmp_path,
        permission_mode=PermissionMode.PLAN,
        timeout_seconds=90,
        session_id="conv-123",
    )
    argv = runner.build_args("Survey benchmarks", options)

    assert argv[argv.index("-p") + 1] == "Survey benchmarks"
    assert argv[argv.index("--output-format") + 1] == "stream-json"
    assert argv[argv.index("--mode") + 1] == "plan"
    assert argv[argv.index("--print-timeout") + 1] == "81s"
    assert argv[argv.index("--conversation") + 1] == "conv-123"

    tiny = runner.build_args("x", RunOptions(cwd=tmp_path, timeout_seconds=1))
    assert "--print-timeout" not in tiny


def test_claude_parse_output_extracts_usage_and_denials() -> None:
    runner = ClaudeCliRunner()
    stdout = "\n".join(
        [
            "Warning: no stdin data received in 3s",
            json.dumps(
                {
                    "result": "Done",
                    "session_id": "sess-1",
                    "duration_ms": 1200,
                    "is_error": False,
                    "permission_denials": [{"tool_name": "Bash", "reason": "denied"}],
                    "usage": {
                        "input_tokens": 100,
                        "output_tokens": 25,
                        "cache_read_input_tokens": 500,
                        "cache_creation_input_tokens": 50,
                    },
                }
            ),
        ]
    )
    res = runner.parse_output(stdout=stdout, stderr="", exit_code=0, elapsed_ms=1500)

    assert res.ok
    assert res.text == "Done"
    assert res.session_id == "sess-1"
    assert res.duration_ms == 1200
    assert res.usage.input_tokens == 100
    assert res.usage.output_tokens == 25
    assert res.usage.cache_read_tokens == 500
    assert len(res.permission_denials) == 1


def test_claude_parse_output_classifies_rate_limit() -> None:
    runner = ClaudeCliRunner()
    stdout = json.dumps(
        {
            "result": "You have hit your 5-hour usage limit.",
            "is_error": True,
            "api_error_status": 429,
        }
    )
    res = runner.parse_output(stdout=stdout, stderr="", exit_code=1, elapsed_ms=300)

    assert not res.ok
    assert res.error_kind == ErrorKind.RATE_LIMIT


def test_classify_error_ignores_bare_keywords() -> None:
    # Ordinary failure text mentioning these words must stay UNKNOWN, not RATE_LIMIT/AUTH.
    text = "Test failed: credential store quota field missing during authentication setup"
    assert classify_error(text, exit_code=1) == ErrorKind.UNKNOWN
    assert classify_error("Error: Quota exceeded", exit_code=1) == ErrorKind.RATE_LIMIT
    assert classify_error("Error: not logged in", exit_code=1) == ErrorKind.AUTH


def test_agy_parse_output_normalizes_success_and_error() -> None:
    runner = AgyCliRunner()
    ok_stdout = json.dumps(
        {
            "conversation_id": "conv-99",
            "status": "SUCCESS",
            "response": "OK\n",
            "duration_seconds": 2.5,
            "usage": {
                "input_tokens": 1000,
                "output_tokens": 30,
                "thinking_tokens": 20,
                "cache_read_tokens": 200,
            },
        }
    )
    ok_res = runner.parse_output(stdout=ok_stdout, stderr="", exit_code=0, elapsed_ms=2600)
    assert ok_res.ok
    assert ok_res.text == "OK"
    assert ok_res.session_id == "conv-99"
    assert ok_res.duration_ms == 2500
    assert ok_res.usage.thinking_tokens == 20
    assert ok_res.permission_denials == []

    denied = {"tool": "run_command", "command": "pytest"}
    blocked_stdout = json.dumps(
        {
            "conversation_id": "conv-100",
            "status": "SUCCESS",
            "response": "",
            "denied_actions": [denied, "not-a-dict"],
        }
    )
    blocked = runner.parse_output(stdout=blocked_stdout, stderr="", exit_code=0, elapsed_ms=10)
    assert blocked.ok and blocked.text == ""
    assert blocked.permission_denials == [denied]

    err_res = runner.parse_output(
        stdout="",
        stderr="Error: Quota exceeded for your account",
        exit_code=1,
        elapsed_ms=200,
    )
    assert not err_res.ok
    assert err_res.error_kind == ErrorKind.RATE_LIMIT


async def test_stream_json_events_in_order_without_pipe_deadlock(tmp_path: Path) -> None:
    script = _script(
        tmp_path,
        "fake_stream.py",
        """
import json, sys
sys.stdin.read()
sys.stderr.write("x" * 1_000_000)  # would deadlock if stderr were not drained concurrently
sys.stderr.flush()
for obj in [
    {"type": "system", "subtype": "init", "session_id": "s1"},
    {"type": "assistant", "message": {"content": [{"type": "text", "text": "Hel"}]}},
    {"type": "assistant", "message": {"content": [
        {"type": "tool_use", "name": "Read", "input": {"file_path": "a.py"}}]}},
    {"type": "assistant", "message": {"content": [{"type": "text", "text": "lo"}]}},
    {"type": "result", "result": "Hello", "session_id": "s1", "is_error": False,
     "usage": {"input_tokens": 1, "output_tokens": 2}},
]:
    print(json.dumps(obj), flush=True)
""",
    )
    events: list[RunnerEvent] = []
    runner = _ScriptedClaudeRunner([sys.executable, str(script)])
    res = await runner.run("hi", RunOptions(cwd=tmp_path, timeout_seconds=30), events.append)

    assert res.ok, res.error_message
    assert res.text == "Hello"
    assert res.session_id == "s1"
    assert [e.kind for e in events] == [
        EventKind.STARTED,
        EventKind.TEXT_DELTA,
        EventKind.TOOL_USE,
        EventKind.TEXT_DELTA,
        EventKind.RESULT,
    ]
    assert "".join(e.message for e in events if e.kind == EventKind.TEXT_DELTA) == "Hello"
    assert events[2].message == "Read"


async def test_runner_stdin_prompt_and_timeout(tmp_path: Path) -> None:
    script = _script(tmp_path, "echo.py", _ECHO_STDIN)
    events: list[RunnerEvent] = []
    runner = _ScriptedClaudeRunner([sys.executable, str(script)])
    res = await runner.run("hello", RunOptions(cwd=tmp_path, timeout_seconds=10), events.append)
    assert res.ok
    assert res.text == "hello"
    assert [e.kind for e in events] == ["started", "result"]

    slow_script = _script(tmp_path, "slow_agy.py", "import time; time.sleep(5)\n")
    events.clear()
    timeout_res = await _ScriptedAgyRunner(slow_script).run(
        "slow", RunOptions(cwd=tmp_path, timeout_seconds=0.3), events.append
    )
    assert timeout_res.error_kind == ErrorKind.TIMEOUT
    assert events[-1].kind == EventKind.ERROR
    assert events[-1].raw["error_kind"] == "timeout"


async def test_missing_executable_returns_error(tmp_path: Path) -> None:
    runner = _ScriptedClaudeRunner([str(tmp_path / "no-such-cli.exe")])
    res = await runner.run("x", RunOptions(cwd=tmp_path, timeout_seconds=5))
    assert res.exit_code == 127
    assert not res.ok


@windows_only
async def test_cmd_wrapper_roundtrips_metacharacters_via_stdin(tmp_path: Path) -> None:
    script = _script(tmp_path, "echo.py", _ECHO_STDIN)
    wrapper = tmp_path / "fake-claude.cmd"
    wrapper.write_text(f'@"{sys.executable}" "{script}" %*\r\n', encoding="utf-8")
    prompt = 'a & b "c" %PATH% | d > e ^ 한글'

    res = await _ScriptedClaudeRunner([str(wrapper)]).run(
        prompt, RunOptions(cwd=tmp_path, timeout_seconds=30)
    )
    assert res.ok, res.error_message
    assert res.text == prompt
    assert not (tmp_path / "e").exists()  # '>' was not interpreted as a redirect


async def test_concurrent_runs_on_one_runner_do_not_mix(tmp_path: Path) -> None:
    script = _script(tmp_path, "echo.py", "import time\ntime.sleep(0.3)\n" + _ECHO_STDIN)
    runner = _ScriptedClaudeRunner([sys.executable, str(script)])
    opts = RunOptions(cwd=tmp_path, timeout_seconds=30)
    a, b = await asyncio.gather(runner.run("first", opts), runner.run("second", opts))
    assert (a.text, b.text) == ("first", "second")
    assert not runner._active


_SPAWN_GRANDCHILD = """
import subprocess, sys, time
child = subprocess.Popen([sys.executable, "-c", "import time; time.sleep(60)"])
open(sys.argv[1], "w").write(str(child.pid))
time.sleep(60)
"""


async def _wait_for_pid(pid_file: Path) -> int:
    for _ in range(200):
        if pid_file.exists() and pid_file.read_text():
            return int(pid_file.read_text())
        await asyncio.sleep(0.05)
    raise AssertionError("fake CLI never wrote its child pid")


async def _assert_dies(pid: int) -> None:
    for _ in range(60):
        if not _pid_alive(pid):
            return
        await asyncio.sleep(0.05)
    raise AssertionError(f"pid {pid} survived")


async def test_task_cancel_kills_process_tree_and_reraises(tmp_path: Path) -> None:
    script = _script(tmp_path, "spawner.py", _SPAWN_GRANDCHILD)
    pid_file = tmp_path / "child.pid"
    runner = _ScriptedClaudeRunner([sys.executable, str(script), str(pid_file)])
    task = asyncio.create_task(runner.run("x", RunOptions(cwd=tmp_path, timeout_seconds=60)))

    grandchild = await _wait_for_pid(pid_file)
    assert _pid_alive(grandchild)
    task.cancel()
    with pytest.raises(asyncio.CancelledError):
        await task
    await _assert_dies(grandchild)
    assert not runner._active


async def test_runner_cancel_returns_cancelled_result(tmp_path: Path) -> None:
    script = _script(tmp_path, "spawner.py", _SPAWN_GRANDCHILD)
    pid_file = tmp_path / "child.pid"
    runner = _ScriptedClaudeRunner([sys.executable, str(script), str(pid_file)])
    task = asyncio.create_task(runner.run("x", RunOptions(cwd=tmp_path, timeout_seconds=60)))

    grandchild = await _wait_for_pid(pid_file)
    await runner.cancel()
    res = await asyncio.wait_for(task, timeout=10)
    assert res.error_kind == ErrorKind.CANCELLED
    await _assert_dies(grandchild)


def test_build_subprocess_env_scrubs_cli_orchestra_vars() -> None:
    scrubbed = build_subprocess_env(
        {
            "PATH": "/usr/bin",
            "CLI_ORCHESTRA_TOKEN": "super-secret-token-value",
            "CLI_ORCHESTRA_FAKE": "1",
            "cli_orchestra_vault_dir": "/tmp/vault",
            "KEEP_ME": "ok",
        }
    )
    assert "CLI_ORCHESTRA_TOKEN" not in scrubbed
    assert "CLI_ORCHESTRA_FAKE" not in scrubbed
    assert "cli_orchestra_vault_dir" not in scrubbed
    assert scrubbed["PATH"] == "/usr/bin"
    assert scrubbed["KEEP_ME"] == "ok"
    assert scrubbed["PYTHONUTF8"] == "1"


async def test_runner_strips_cli_orchestra_token_from_child_env(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setenv("CLI_ORCHESTRA_TOKEN", "secret-host-token-123456")
    monkeypatch.setenv("CLI_ORCHESTRA_FAKE", "1")
    monkeypatch.setenv("CLI_ORCHESTRA_TEST_KEEP", "scrub-me-too")
    monkeypatch.setenv("SAFE_CHILD_ENV", "visible")

    script = _script(
        tmp_path,
        "dump_env.py",
        """
import json, os, sys
sys.stdin.read()
payload = {
    "has_token": "CLI_ORCHESTRA_TOKEN" in os.environ,
    "has_fake": "CLI_ORCHESTRA_FAKE" in os.environ,
    "has_extra": "CLI_ORCHESTRA_TEST_KEEP" in os.environ,
    "safe": os.environ.get("SAFE_CHILD_ENV"),
}
print(json.dumps({"type": "result", "result": json.dumps(payload), "is_error": False}))
""",
    )
    runner = _ScriptedClaudeRunner([sys.executable, str(script)])
    res = await runner.run("x", RunOptions(cwd=tmp_path, timeout_seconds=10))
    assert res.ok, res.error_message
    seen = json.loads(res.text)
    assert seen == {
        "has_token": False,
        "has_fake": False,
        "has_extra": False,
        "safe": "visible",
    }


@posix_only
async def test_posix_kill_tree_falls_back_to_sigkill_for_process_group(tmp_path: Path) -> None:
    script = _script(
        tmp_path,
        "ignore_sigterm.py",
        """
import signal, subprocess, sys, time
signal.signal(signal.SIGTERM, signal.SIG_IGN)
code = "import signal, time; signal.signal(signal.SIGTERM, signal.SIG_IGN); time.sleep(60)"
child = subprocess.Popen([sys.executable, "-c", code])
open(sys.argv[1], "w").write(str(child.pid))
time.sleep(60)
""",
    )
    pid_file = tmp_path / "stubborn.pid"
    proc = await asyncio.create_subprocess_exec(
        sys.executable,
        str(script),
        str(pid_file),
        start_new_session=True,
    )
    grandchild = await _wait_for_pid(pid_file)
    assert _pid_alive(grandchild)

    await _kill_tree(proc, grace_seconds=0.2)
    assert proc.returncode is not None
    await _assert_dies(grandchild)


@posix_only
async def test_posix_kill_tree_same_process_group_does_not_signal_parent(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    real_killpg = os.killpg
    killpg_calls: list[tuple[int, int]] = []

    def guarded_killpg(pgid: int, sig: int) -> None:
        killpg_calls.append((pgid, sig))
        if pgid == os.getpgrp():
            raise AssertionError(f"must not signal parent process group {pgid}")
        real_killpg(pgid, sig)

    monkeypatch.setattr(os, "killpg", guarded_killpg)

    # 1. Normal child in same process group (start_new_session=False) -> SIGTERM via proc.terminate
    proc = await asyncio.create_subprocess_exec(
        sys.executable,
        "-c",
        "import time; time.sleep(60)",
        start_new_session=False,
    )
    assert os.getpgid(proc.pid) == os.getpgrp()
    await _kill_tree(proc, grace_seconds=1.0)
    assert proc.returncode is not None
    assert killpg_calls == []

    # 2. SIGTERM-ignoring child in same process group -> SIGKILL fallback via proc.kill, no killpg
    stubborn = await asyncio.create_subprocess_exec(
        sys.executable,
        "-c",
        "import signal, time; signal.signal(signal.SIGTERM, signal.SIG_IGN); time.sleep(60)",
        start_new_session=False,
    )
    assert os.getpgid(stubborn.pid) == os.getpgrp()
    await _kill_tree(stubborn, grace_seconds=0.2)
    assert stubborn.returncode is not None
    assert killpg_calls == []


@pytest.mark.live
async def test_live_claude_and_agy_smoke(tmp_path: Path) -> None:
    events: list[RunnerEvent] = []
    claude = ClaudeCliRunner()
    claude_res = await claude.run(
        "Reply with exactly: OK",
        RunOptions(cwd=tmp_path, permission_mode=PermissionMode.PLAN, timeout_seconds=60),
        events.append,
    )
    assert claude_res.ok, claude_res.error_message
    assert "OK" in claude_res.text
    assert events[-1].kind == EventKind.RESULT

    agy_events: list[RunnerEvent] = []
    agy = AgyCliRunner()
    agy_res = await agy.run(
        "Reply with exactly: OK",
        RunOptions(cwd=tmp_path, permission_mode=PermissionMode.PLAN, timeout_seconds=60),
        agy_events.append,
    )
    assert agy_res.ok, agy_res.error_message
    assert "OK" in agy_res.text
    assert agy_res.session_id
    assert agy_res.usage.input_tokens > 0
    assert agy_events[-1].kind == EventKind.RESULT
    assert any(e.kind == EventKind.TEXT_DELTA for e in agy_events)
