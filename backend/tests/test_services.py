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
