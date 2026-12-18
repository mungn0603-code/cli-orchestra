from __future__ import annotations

import importlib
from pathlib import Path

import pytest

from mcp_server.server import DEFAULT_VAULT_DIR, create_server
from mcp_server.store import ALLOWED_ROOT_ENV, MemoryStore


def test_troubleshooting_record_and_search(tmp_path: Path) -> None:
    store = MemoryStore(vault_dir=tmp_path / "vault", allowed_root=tmp_path)

    saved = store.record_troubleshooting(
        title="Claude CLI stdin 3초 대기 경고",
        symptom="subprocess 호출 시 3초 동안 응답이 멈춘 뒤 경고가 출력됨",
        root_cause="stdin 파이프가 열린 상태로 실행되어 입력을 기다림",
        fix="create_subprocess_exec 호출 시 stdin=DEVNULL 지정",
        prevention="모든 CLI 어댑터 기본 실행기에서 stdin을 DEVNULL로 강제",
    )
    assert Path(saved["file_path"]).exists()

    hits_en = store.search_troubleshooting("DEVNULL")
    assert len(hits_en) == 1
    assert hits_en[0]["slug"] == saved["slug"]

    hits_ko = store.search_troubleshooting("3초 대기")
    assert len(hits_ko) == 1
    assert "stdin" in hits_ko[0]["root_cause"]


def test_reindex_picks_up_external_markdown_edits(tmp_path: Path) -> None:
    store = MemoryStore(vault_dir=tmp_path / "vault", allowed_root=tmp_path)
    keep = store.record_troubleshooting("첫 노트", "증상A", "원인A", "DEVNULL 지정", "체크A")
    gone = store.record_troubleshooting("둘째 노트", "증상B", "원인B", "해결B", "체크B")

    keep_path = Path(keep["file_path"])
    keep_path.write_text(
        keep_path.read_text(encoding="utf-8").replace("DEVNULL 지정", "taskkill 트리 종료"),
        encoding="utf-8",
    )
    Path(gone["file_path"]).unlink()

    assert store.reindex_troubleshooting() == 1
    assert store.search_troubleshooting("DEVNULL") == []
    hits = store.search_troubleshooting("taskkill")
    assert [h["title"] for h in hits] == ["첫 노트"]
    assert hits[0]["symptom"] == "증상A"
    assert store.search_troubleshooting("증상B") == []


def test_sqlite_handle_released_after_use(tmp_path: Path) -> None:
    store = MemoryStore(vault_dir=tmp_path / "vault", allowed_root=tmp_path)
    store.record_troubleshooting("t", "s", "r", "f", "p")
    store.search_troubleshooting("t")
    store.db_path.unlink()  # PermissionError on Windows if any connection leaked


def test_project_context_and_adr_lifecycle(tmp_path: Path) -> None:
    store = MemoryStore(vault_dir=tmp_path / "vault", allowed_root=tmp_path)
    project_dir = tmp_path / "sample_project"
    project_dir.mkdir()

    empty_ctx = store.read_project_context(project_dir)
    assert empty_ctx["status"] == ""
    assert empty_ctx["context_summary"] == ""

    store.update_project_context(
        project_dir=project_dir,
        status="Stage 1 구현 완료",
        summary="CLI 어댑터와 MCP 기억 서버 구현",
        acceptance_criteria="ruff check . 및 pytest 전체 통과",
    )
    ctx = store.read_project_context(project_dir)
    assert "Stage 1" in ctx["status"]
    assert "MCP" in ctx["context_summary"]
    assert "pytest" in ctx["acceptance_criteria"]

    adr1 = store.write_adr(
        project_dir=project_dir,
        title="agy 어댑터 채택",
        context="개인용 구형 gemini CLI 지원 종료",
        decision="Antigravity CLI(agy)를 기본 어댑터로 채택",
        rejected_alternatives="유료 GCP 프로젝트 연동 유지",
    )
    adr2 = store.write_adr(
        project_dir=project_dir,
        title="SSE 스트리밍 채택",
        context="단방향 실시간 로그 전송 필요",
        decision="WebSocket 대신 FastAPI SSE 사용",
        rejected_alternatives="양방향 WebSocket 직접 구현",
    )

    assert adr1["adr_number"] == "0001"
    assert adr2["adr_number"] == "0002"
    adrs = store.list_adrs(project_dir)
    assert len(adrs) == 2
    assert adrs[0]["file_name"].startswith("0001-")
    assert adrs[1]["file_name"].startswith("0002-")


@pytest.mark.parametrize(
    "escape",
    [
        lambda root: root.parent,  # sibling of the root
        lambda root: root / "proj" / ".." / "..",  # traversal
        lambda root: Path(root.anchor),  # drive / filesystem root
    ],
)
def test_project_dir_outside_allowed_root_is_rejected(tmp_path: Path, escape) -> None:
    root = tmp_path / "allowed"
    (root / "proj").mkdir(parents=True)
    store = MemoryStore(vault_dir=tmp_path / "vault", allowed_root=root)
    target = escape(root)

    for call in (
        lambda: store.read_project_context(target),
        lambda: store.update_project_context(target, status="pwned"),
        lambda: store.list_adrs(target),
        lambda: store.write_adr(target, "t", "c", "d", "r"),
    ):
        with pytest.raises(ValueError, match="outside allowed root"):
            call()
    assert not (tmp_path / ".ai_workspace").exists()


def test_project_dir_must_exist(tmp_path: Path) -> None:
    store = MemoryStore(vault_dir=tmp_path / "vault", allowed_root=tmp_path)
    with pytest.raises(ValueError, match="not an existing directory"):
        store.update_project_context(tmp_path / "missing", status="x")


def test_allowed_root_from_env(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv(ALLOWED_ROOT_ENV, str(tmp_path / "only"))
    (tmp_path / "only").mkdir()
    store = MemoryStore(vault_dir=tmp_path / "vault")
    assert store.allowed_root == (tmp_path / "only").resolve()
    with pytest.raises(ValueError):
        store.read_project_context(tmp_path)


def test_server_import_has_no_side_effects_and_vault_is_absolute() -> None:
    import mcp_server.server as server_module

    importlib.reload(server_module)
    assert not hasattr(server_module, "mcp")
    assert DEFAULT_VAULT_DIR.is_absolute()


async def test_mcp_server_registers_six_tools(tmp_path: Path) -> None:
    server = create_server(vault_dir=tmp_path / "vault", allowed_root=tmp_path)
    tools = await server.list_tools()
    tool_map = {tool.name: tool for tool in tools}
    expected_hints = {
        "search_troubleshooting": (True, False, True, False),
        "record_troubleshooting": (False, False, False, False),
        "read_project_context": (True, False, True, False),
        "update_project_context": (False, False, True, False),
        "list_adrs": (True, False, True, False),
        "write_adr": (False, False, False, False),
    }
    assert set(tool_map) == set(expected_hints)
    for name, (read_only, destructive, idempotent, open_world) in expected_hints.items():
        ann = tool_map[name].annotations
        assert ann is not None, f"{name} missing ToolAnnotations"
        assert ann.read_only_hint is read_only
        assert ann.destructive_hint is destructive
        assert ann.idempotent_hint is idempotent
        assert ann.open_world_hint is open_world
        dumped = ann.model_dump(by_alias=True, exclude_none=True)
        assert dumped == {
            "readOnlyHint": read_only,
            "destructiveHint": destructive,
            "idempotentHint": idempotent,
            "openWorldHint": open_world,
        }
