from __future__ import annotations

import asyncio
from pathlib import Path


async def _git(cwd: Path, *args: str) -> tuple[int, str]:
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
    stdout, _ = await proc.communicate()
    return proc.returncode or 0, stdout.decode("utf-8", errors="replace").strip()


async def _repo_root(project_dir: Path) -> Path | None:
    """Only the repo whose top level IS project_dir; never reset a parent repo by accident."""
    code, top = await _git(project_dir, "rev-parse", "--show-toplevel")
    if code != 0 or not top or Path(top).resolve() != project_dir.resolve():
        return None
    return project_dir


async def create_snapshot(project_dir: str | Path) -> dict[str, str] | None:
    """Record HEAD plus a dangling stash commit of uncommitted tracked changes.

    Returns None (no-op) for non-git folders, unborn repos, or when git is missing.
    Nothing is committed and the working tree / stash list are left untouched.
    """
    root = await _repo_root(Path(project_dir))
    if root is None:
        return None
    code, head = await _git(root, "rev-parse", "HEAD")
    if code != 0 or not head:
        return None
    # `stash create` prints nothing when the tree is clean.
    # ponytail: untracked files are not captured; snapshot them too if builds create files
    # the user also had untracked before.
    code, stash = await _git(root, "stash", "create")
    return {"head": head, "stash": stash if code == 0 else ""}


async def restore_snapshot(project_dir: str | Path, snapshot: dict[str, str] | None) -> bool:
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
