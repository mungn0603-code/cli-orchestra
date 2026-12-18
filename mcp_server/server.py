from __future__ import annotations

import logging
import os
import sys
from pathlib import Path
from typing import Any

from mcp.server.mcpserver import MCPServer
from mcp.types import ToolAnnotations

from mcp_server.store import REPO_ROOT, MemoryStore

logger = logging.getLogger("cli_orchestra.mcp")

# Absolute: CLIs spawn this server with arbitrary cwd, a relative vault would scatter DBs.
DEFAULT_VAULT_DIR = Path(
    os.environ.get("CLI_ORCHESTRA_VAULT_DIR") or REPO_ROOT / "memory_vault"
).resolve()


def create_server(vault_dir: Path | None = None, allowed_root: Path | None = None) -> MCPServer:
    store = MemoryStore(vault_dir=vault_dir or DEFAULT_VAULT_DIR, allowed_root=allowed_root)
    # Pick up notes edited/deleted by hand (Obsidian etc.) since the last run.
    store.reindex_troubleshooting()
    mcp = MCPServer("cli-orchestra-memory")

    @mcp.tool(
        annotations=ToolAnnotations(
            readOnlyHint=True,
            destructiveHint=False,
            idempotentHint=True,
            openWorldHint=False,
        )
    )
    def search_troubleshooting(query: str, limit: int = 5) -> list[dict[str, Any]]:
        """과거 실수 노트에서 비슷한 문제·원인·해결법을 검색합니다."""
        return store.search_troubleshooting(query=query, limit=limit)

    @mcp.tool(
        annotations=ToolAnnotations(
            readOnlyHint=False,
            destructiveHint=False,
            idempotentHint=False,
            openWorldHint=False,
        )
    )
    def record_troubleshooting(
        title: str,
        symptom: str,
        root_cause: str,
        fix: str,
        prevention: str,
    ) -> dict[str, Any]:
        """새로운 트러블슈팅 사례를 실수 노트 마크다운으로 저장하고 검색 색인에 등록합니다."""
        return store.record_troubleshooting(
            title=title,
            symptom=symptom,
            root_cause=root_cause,
            fix=fix,
            prevention=prevention,
        )

    @mcp.tool(
        annotations=ToolAnnotations(
            readOnlyHint=True,
            destructiveHint=False,
            idempotentHint=True,
            openWorldHint=False,
        )
    )
    def read_project_context(project_dir: str) -> dict[str, str]:
        """프로젝트의 진행 상태, 압축 맥락, 승인된 합격 기준 문서를 읽어옵니다."""
        return store.read_project_context(project_dir=Path(project_dir))

    @mcp.tool(
        annotations=ToolAnnotations(
            readOnlyHint=False,
            destructiveHint=False,
            idempotentHint=True,
            openWorldHint=False,
        )
    )
    def update_project_context(
        project_dir: str,
        status: str | None = None,
        summary: str | None = None,
        acceptance_criteria: str | None = None,
    ) -> dict[str, Any]:
        """프로젝트 진행 상태, 압축 맥락, 승인된 합격 기준 문서를 갱신합니다."""
        return store.update_project_context(
            project_dir=Path(project_dir),
            status=status,
            summary=summary,
            acceptance_criteria=acceptance_criteria,
        )

    @mcp.tool(
        annotations=ToolAnnotations(
            readOnlyHint=True,
            destructiveHint=False,
            idempotentHint=True,
            openWorldHint=False,
        )
    )
    def list_adrs(project_dir: str) -> list[dict[str, str]]:
        """프로젝트에 기록된 설계 결정 기록(ADR) 목록을 조회합니다."""
        return store.list_adrs(project_dir=Path(project_dir))

    @mcp.tool(
        annotations=ToolAnnotations(
            readOnlyHint=False,
            destructiveHint=False,
            idempotentHint=False,
            openWorldHint=False,
        )
    )
    def write_adr(
        project_dir: str,
        title: str,
        context: str,
        decision: str,
        rejected_alternatives: str,
    ) -> dict[str, str]:
        """새 설계 결정 기록(ADR) 마크다운 문서를 프로젝트에 생성합니다."""
        return store.write_adr(
            project_dir=Path(project_dir),
            title=title,
            context=context,
            decision=decision,
            rejected_alternatives=rejected_alternatives,
        )

    return mcp


if __name__ == "__main__":
    # stdio MCP servers must never write diagnostic output to stdout.
    logging.basicConfig(stream=sys.stderr, level=logging.INFO)
    logger.info("Starting cli-orchestra MCP memory server (vault=%s)", DEFAULT_VAULT_DIR)
    create_server().run()
