"""CLI availability check: is the executable on PATH and does `--version` answer?"""

from __future__ import annotations

import asyncio
import os
import sys
from collections.abc import Awaitable, Callable
from datetime import datetime
from typing import Any

from backend.app.runners.base import _kill_tree, build_subprocess_env, resolve_command

CLIS = ("claude", "agy")
PROBE_TIMEOUT_S = 5.0

Probe = Callable[[str], Awaitable[dict[str, Any]]]

_AGY_CMD_WARNING = (
    "agy가 .cmd 래퍼로 실행됩니다. "
    "프롬프트가 명령줄 인자로 전달되므로 "
    "cmd.exe가 % ^ & 같은 특수문자를 바꾸거나 8191자 제한에 걸릴 수 있습니다. "
    "가능하면 .exe 설치를 권장합니다."
)


async def default_probe(cli: str) -> dict[str, Any]:
    argv = resolve_command(cli)
    result: dict[str, Any] = {
        "found": argv != [cli],
        "path": argv[-1] if argv != [cli] else "",
        "version": "",
        "error": "",
        "warnings": [],
    }
    if not result["found"]:
        result["error"] = f"{cli} 실행 파일을 PATH에서 찾지 못했습니다."
        return result
    if sys.platform == "win32" and cli == "agy" and result["path"].lower().endswith(".cmd"):
        result["warnings"].append(_AGY_CMD_WARNING)
    spawn_kwargs: dict[str, Any] = {}
    if os.name != "nt":
        spawn_kwargs["start_new_session"] = True
    try:
        proc = await asyncio.create_subprocess_exec(
            *argv,
            "--version",
            stdin=asyncio.subprocess.DEVNULL,
            stdout=asyncio.subprocess.PIPE,
            stderr=asyncio.subprocess.STDOUT,
            env=build_subprocess_env(),
            **spawn_kwargs,
        )
    except OSError as exc:
        result["error"] = str(exc)
        return result
    try:
        out, _ = await asyncio.wait_for(proc.communicate(), PROBE_TIMEOUT_S)
    except TimeoutError:
        await _kill_tree(proc)
        result["error"] = f"--version이 {PROBE_TIMEOUT_S:.0f}초 안에 끝나지 않았습니다."
        return result
    except BaseException:
        await _kill_tree(proc)
        raise
    text = out.decode("utf-8", errors="replace").strip()
    if proc.returncode == 0:
        result["version"] = text.splitlines()[0] if text else ""
    else:
        result["error"] = text[:500] or f"exit code {proc.returncode}"
    return result


async def check_health(probe: Probe = default_probe) -> dict[str, Any]:
    results = await asyncio.gather(*(probe(cli) for cli in CLIS))
    clis = dict(zip(CLIS, results, strict=True))
    return {
        "checked_at": datetime.now().isoformat(timespec="seconds"),
        "ok": all(r.get("found") and not r.get("error") for r in results),
        "clis": clis,
    }
