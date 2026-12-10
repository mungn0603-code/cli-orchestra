from __future__ import annotations

from pathlib import Path

import pytest

from backend.app.services import (
    add_metrics,
    build_handoff,
    create_snapshot,
    empty_metrics,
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
    }
    with pytest.raises(ValueError):
        add_metrics(base, compression=1)


async def test_git_snapshot_is_noop_outside_a_repo(tmp_path: Path) -> None:
    assert await create_snapshot(tmp_path) is None
    assert await restore_snapshot(tmp_path, {"head": "abc", "stash": ""}) is False
