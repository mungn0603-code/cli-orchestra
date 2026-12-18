from __future__ import annotations

from pathlib import Path

import pytest

from backend.app.services import (
    add_metrics,
    build_handoff,
    create_snapshot,
    current_head,
    diff_snapshot,
    empty_metrics,
    list_new_untracked,
    restore_snapshot,
)


def test_handoff_has_four_parts_and_clips_long_results() -> None:
    note = build_handoff(
        goal="로그인 추가",
        decisions=["JWT 사용"],
        acceptance_criteria=["테스트 통과"],
        previous_stage="build",
        previous_result="x" * 50,
        next_instruction="검토하라",
        max_result_chars=10,
    )
    for heading in ("## ①", "## ②", "## ③ 직전 단계 결과 (build)", "## ④"):
        assert heading in note
    assert "x" * 11 not in note and "40자 생략" in note


def test_add_metrics_is_pure_and_rejects_unknown_keys() -> None:
    base = empty_metrics()
    merged = add_metrics(base, duration_ms=5, human_interventions=1)
    assert base["duration_ms"] == 0
    assert merged == {
        "duration_ms": 5,
        "total_tokens": 0,
        "human_interventions": 1,
        "troubleshooting_hits": 0,
        "raw_chars": 0,
        "compacted_chars": 0,
    }
    with pytest.raises(ValueError):
        add_metrics(base, compression=1)


def test_compaction_metrics_accumulate() -> None:
    once = add_metrics(None, raw_chars=1000, compacted_chars=300)
    twice = add_metrics(once, raw_chars=500, compacted_chars=200)
    assert (twice["raw_chars"], twice["compacted_chars"]) == (1500, 500)


async def test_git_snapshot_is_noop_outside_a_repo(tmp_path: Path) -> None:
    assert await create_snapshot(tmp_path) is None
    assert await restore_snapshot(tmp_path, {"head": "abc", "stash": ""}) is False
    assert await current_head(tmp_path) == ""
    assert await list_new_untracked(tmp_path, None) == []
    assert await diff_snapshot(tmp_path, None) == {
        "files": [],
        "numstat": [],
        "diff": "",
        "truncated": False,
        "new_untracked": [],
    }


async def test_snapshot_records_untracked_and_diff_reports_changes(git_repo: Path) -> None:
    (git_repo / "old_untracked.txt").write_bytes(b"u")
    snapshot = await create_snapshot(git_repo)
    assert snapshot is not None
    assert snapshot["untracked"] == ["old_untracked.txt"]
    assert snapshot["head"] == await current_head(git_repo)
    assert snapshot["head"]

    (git_repo / "tracked.txt").write_bytes(b"line1\nline2\n")
    (git_repo / "새파일.txt").write_bytes(b"n")
    assert await list_new_untracked(git_repo, snapshot) == ["새파일.txt"]

    diff = await diff_snapshot(git_repo, snapshot)
    assert diff["files"] == ["tracked.txt"]
    assert diff["numstat"] == [{"path": "tracked.txt", "added": 1, "deleted": 0}]
    assert "+line2" in diff["diff"]
    assert diff["truncated"] is False
    assert diff["new_untracked"] == ["새파일.txt"]

    cut = await diff_snapshot(git_repo, snapshot, max_diff_bytes=10)
    assert cut["truncated"] is True
    assert len(cut["diff"].encode("utf-8")) <= 10


async def test_restore_snapshot_undoes_tracked_changes(git_repo: Path) -> None:
    snapshot = await create_snapshot(git_repo)
    (git_repo / "tracked.txt").write_bytes(b"changed\n")
    assert await restore_snapshot(git_repo, snapshot) is True
    assert (git_repo / "tracked.txt").read_bytes() == b"line1\n"


async def test_git_snapshot_timeout_terminates_hung_subprocess(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    import asyncio
    import sys

    from backend.app.services import git_snapshot

    real_exec = asyncio.create_subprocess_exec
    spawned: list[asyncio.subprocess.Process] = []

    async def fake_git_exec(*args: object, **kwargs: object) -> asyncio.subprocess.Process:
        proc = await real_exec(
            sys.executable,
            "-c",
            "import time; time.sleep(30)",
            cwd=kwargs.get("cwd"),
            stdout=kwargs.get("stdout"),
            stderr=kwargs.get("stderr"),
        )
        spawned.append(proc)
        return proc

    monkeypatch.setattr(git_snapshot.asyncio, "create_subprocess_exec", fake_git_exec)

    code, out = await git_snapshot._git(tmp_path, "status", timeout=0.15)
    assert code == 124
    assert out == ""
    assert len(spawned) == 1
    assert spawned[0].returncode is not None


async def test_run_store_cleans_up_conditions_for_terminal_runs(tmp_path: Path) -> None:
    import asyncio

    from backend.app.services.run_store import RunStore

    store = RunStore(tmp_path / "runs.sqlite")

    # 1. Run with no SSE waiters never leaves a condition behind.
    store.create_run(
        thread_id="r1",
        project_dir=str(tmp_path),
        user_request="no waiters",
        approval_mode="auto",
        fake=True,
    )
    await store.append_event("r1", "node", "research", {"ok": True})
    assert "r1" not in store._conditions
    store.update_run("r1", status="completed")
    assert store._conditions == {}
    assert store._condition_waiters == {}

    # 2. Active SSE waiter keeps condition until notified, then cleans up cleanly.
    store.create_run(
        thread_id="r2",
        project_dir=str(tmp_path),
        user_request="active waiter",
        approval_mode="auto",
        fake=True,
    )
    waiter = asyncio.create_task(store.wait_for_events("r2", 0, timeout=5.0))
    await asyncio.sleep(0.02)
    assert "r2" in store._conditions
    assert store._condition_waiters["r2"] == 1

    store.update_run("r2", status="completed")
    assert "r2" in store._conditions  # must stay alive while waiter is listening
    await store.append_event("r2", "status", "", {"status": "completed"})

    received = await asyncio.wait_for(waiter, timeout=2.0)
    assert len(received) == 1
    assert received[0]["payload"]["status"] == "completed"
    assert "r2" not in store._conditions
    assert "r2" not in store._condition_waiters
    # Persisted events remain replayable via Last-Event-ID after condition cleanup.
    assert [e["id"] for e in store.list_events_after("r2", 0)] == [received[0]["id"]]

    # 3. Multiple concurrent waiters all wake up and clean up after the last waiter exits.
    store.create_run(
        thread_id="r3",
        project_dir=str(tmp_path),
        user_request="two waiters",
        approval_mode="auto",
        fake=True,
    )
    w1 = asyncio.create_task(store.wait_for_events("r3", 0, timeout=5.0))
    w2 = asyncio.create_task(store.wait_for_events("r3", 0, timeout=5.0))
    await asyncio.sleep(0.02)
    assert store._condition_waiters["r3"] == 2
    store.update_run("r3", status="aborted")
    await store.append_event("r3", "status", "", {"status": "aborted"})
    res1, res2 = await asyncio.wait_for(asyncio.gather(w1, w2), timeout=2.0)
    assert res1[0]["payload"]["status"] == "aborted"
    assert res2[0]["payload"]["status"] == "aborted"
    assert store._conditions == {}
    assert store._condition_waiters == {}

    # 4. Cancelled waiter before terminal status still allows cleanup on update_run.
    store.create_run(
        thread_id="r4",
        project_dir=str(tmp_path),
        user_request="cancelled waiter",
        approval_mode="auto",
        fake=True,
    )
    w_cancel = asyncio.create_task(store.wait_for_events("r4", 0, timeout=5.0))
    await asyncio.sleep(0.02)
    w_cancel.cancel()
    with pytest.raises(asyncio.CancelledError):
        await w_cancel
    assert "r4" not in store._condition_waiters
    store.update_run("r4", status="failed")
    assert store._conditions == {}
    assert store._condition_waiters == {}


async def test_git_snapshot_cancellation_terminates_in_flight_subprocess(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    import asyncio
    import sys

    from backend.app.services import git_snapshot

    real_exec = asyncio.create_subprocess_exec
    started = asyncio.Event()
    spawned: list[asyncio.subprocess.Process] = []

    async def fake_git_exec(*args: object, **kwargs: object) -> asyncio.subprocess.Process:
        proc = await real_exec(
            sys.executable,
            "-c",
            "import time; time.sleep(30)",
            cwd=kwargs.get("cwd"),
            stdout=kwargs.get("stdout"),
            stderr=kwargs.get("stderr"),
        )
        spawned.append(proc)
        started.set()
        return proc

    monkeypatch.setattr(git_snapshot.asyncio, "create_subprocess_exec", fake_git_exec)

    task = asyncio.create_task(git_snapshot._git(tmp_path, "status", timeout=30.0))
    await asyncio.wait_for(started.wait(), timeout=2.0)
    task.cancel()
    with pytest.raises(asyncio.CancelledError):
        await task
    assert len(spawned) == 1
    assert spawned[0].returncode is not None


async def test_health_default_probe_scrubs_env_and_isolates_session(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    import asyncio
    import os
    import sys

    from backend.app.services import health

    monkeypatch.setenv("CLI_ORCHESTRA_TOKEN", "secret-probe-token-123456")
    monkeypatch.setattr(health, "resolve_command", lambda _cli: [sys.executable, "-c", "pass"])

    captured: dict[str, object] = {}
    real_exec = asyncio.create_subprocess_exec

    async def spy_exec(*args: object, **kwargs: object) -> asyncio.subprocess.Process:
        captured["env"] = kwargs.get("env")
        captured["start_new_session"] = kwargs.get("start_new_session")
        return await real_exec(
            sys.executable,
            "-c",
            "import os; assert 'CLI_ORCHESTRA_TOKEN' not in os.environ; print('1.2.3')",
            stdin=kwargs.get("stdin"),
            stdout=kwargs.get("stdout"),
            stderr=kwargs.get("stderr"),
            env=kwargs.get("env"),
            **({"start_new_session": True} if kwargs.get("start_new_session") else {}),
        )

    monkeypatch.setattr(health.asyncio, "create_subprocess_exec", spy_exec)

    res = await health.default_probe("claude")
    assert res["found"] is True
    assert res["version"] == "1.2.3"
    assert res["error"] == ""
    assert isinstance(captured["env"], dict)
    assert "CLI_ORCHESTRA_TOKEN" not in captured["env"]
    if os.name != "nt":
        assert captured["start_new_session"] is True
