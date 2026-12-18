from __future__ import annotations

import asyncio
from pathlib import Path
from typing import Any

GIT_TIMEOUT_SECONDS = 30.0


async def _terminate_proc(proc: asyncio.subprocess.Process) -> None:
    if proc.returncode is not None:
        return
    try:
        proc.terminate()
    except ProcessLookupError:
        pass
    try:
        await asyncio.wait_for(proc.wait(), timeout=3.0)
    except TimeoutError:
        try:
            proc.kill()
        except ProcessLookupError:
            pass
        await proc.wait()


async def _git(cwd: Path, *args: str, timeout: float = GIT_TIMEOUT_SECONDS) -> tuple[int, str]:
    try:
        proc = await asyncio.create_subprocess_exec(
            "git",
            *args,
            cwd=str(cwd),
            stdout=asyncio.subprocess.PIPE,
            stderr=asyncio.subprocess.PIPE,
        )
    except (FileNotFoundError, NotADirectoryError):
        return 127, ""
    try:
        stdout, _ = await asyncio.wait_for(proc.communicate(), timeout=timeout)
    except TimeoutError:
        await _terminate_proc(proc)
        return 124, ""
    except BaseException:
        await _terminate_proc(proc)
        raise
    return proc.returncode or 0, stdout.decode("utf-8", errors="replace").strip()


async def _repo_root(project_dir: Path) -> Path | None:
    """Only the repo whose top level IS project_dir; never reset a parent repo by accident."""
    code, top = await _git(project_dir, "rev-parse", "--show-toplevel")
    if code != 0 or not top or Path(top).resolve() != project_dir.resolve():
        return None
    return project_dir


async def _untracked(root: Path) -> list[str]:
    # -z: raw paths (no quoting of non-ASCII names), NUL separated.
    code, out = await _git(root, "ls-files", "--others", "--exclude-standard", "-z")
    return [p for p in out.split("\0") if p] if code == 0 else []


async def current_head(project_dir: str | Path) -> str:
    """HEAD commit of the repo rooted at project_dir, "" for non-git folders / unborn repos."""
    root = await _repo_root(Path(project_dir))
    if root is None:
        return ""
    code, head = await _git(root, "rev-parse", "HEAD")
    return head if code == 0 else ""


async def create_snapshot(project_dir: str | Path) -> dict[str, Any] | None:
    """Record HEAD, a dangling stash commit of uncommitted tracked changes, and the list of
    untracked files.

    Returns None (no-op) for non-git folders, unborn repos, or when git is missing.
    Nothing is committed and the working tree / stash list are left untouched.
    """
    root = await _repo_root(Path(project_dir))
    if root is None:
        return None
    head = await current_head(root)
    if not head:
        return None
    # `stash create` prints nothing when the tree is clean.
    code, stash = await _git(root, "stash", "create")
    return {
        "head": head,
        "stash": stash if code == 0 else "",
        "untracked": await _untracked(root),
    }


async def list_new_untracked(
    project_dir: str | Path, snapshot: dict[str, Any] | None
) -> list[str]:
    """Untracked files that did not exist (as untracked) when `snapshot` was taken."""
    root = await _repo_root(Path(project_dir))
    if root is None:
        return []
    before = set((snapshot or {}).get("untracked") or [])
    return [p for p in await _untracked(root) if p not in before]


async def diff_snapshot(
    project_dir: str | Path,
    snapshot: dict[str, Any] | None,
    max_diff_bytes: int = 200_000,
) -> dict[str, Any]:
    """Tracked-file diff of the working tree against the snapshot HEAD, plus new untracked
    files. `diff` is cut at `max_diff_bytes` (UTF-8 safe) and `truncated` says so.
    """
    out: dict[str, Any] = {
        "files": [],
        "numstat": [],
        "diff": "",
        "truncated": False,
        "new_untracked": await list_new_untracked(project_dir, snapshot),
    }
    head = (snapshot or {}).get("head")
    root = await _repo_root(Path(project_dir))
    if not head or root is None:
        return out
    base = ("-c", "core.quotePath=false", "diff", "--no-renames")
    code, numstat = await _git(root, *base, "--numstat", head)
    if code == 0:
        for line in numstat.splitlines():
            added, deleted, path = line.split("\t", 2)
            out["numstat"].append(
                {
                    "path": path,
                    # "-" = binary file
                    "added": int(added) if added.isdigit() else None,
                    "deleted": int(deleted) if deleted.isdigit() else None,
                }
            )
        out["files"] = [item["path"] for item in out["numstat"]]
    code, diff = await _git(root, *base, head)
    if code == 0:
        raw = diff.encode("utf-8")
        if len(raw) > max_diff_bytes:
            diff = raw[:max_diff_bytes].decode("utf-8", errors="ignore")
            out["truncated"] = True
        out["diff"] = diff
    return out


async def restore_snapshot(project_dir: str | Path, snapshot: dict[str, Any] | None) -> bool:
    """Return the working tree to `snapshot`. The current state is first saved to the stash
    list ("cli-orchestra pre-restore backup") so nothing is lost. False if nothing was done.
    """
    if not snapshot or not snapshot.get("head"):
        return False
    root = await _repo_root(Path(project_dir))
    if root is None:
        return False
    code, backup = await _git(root, "stash", "create")
    if code == 0 and backup:
        await _git(root, "stash", "store", "-m", "cli-orchestra pre-restore backup", backup)
    code, _ = await _git(root, "reset", "--hard", snapshot["head"])
    if code != 0:
        return False
    if snapshot.get("stash"):
        code, _ = await _git(root, "stash", "apply", snapshot["stash"])
    return code == 0
