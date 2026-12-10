from __future__ import annotations

import os
import re
import sqlite3
from collections.abc import Iterator
from contextlib import closing, contextmanager
from datetime import datetime
from pathlib import Path
from typing import Any

_WORKSPACE_DIR = ".ai_workspace"
REPO_ROOT = Path(__file__).resolve().parent.parent
ALLOWED_ROOT_ENV = "CLI_ORCHESTRA_ALLOWED_ROOT"
# Default boundary: sibling projects of this repo (e.g. C:\dev\*), never the whole drive.
DEFAULT_ALLOWED_ROOT = REPO_ROOT.parent

# Markdown section heading keyword -> column; matched case-insensitively for re-indexing.
_SECTION_KEYS = {
    "symptom": "symptom",
    "root cause": "root_cause",
    "fix": "fix",
    "prevention": "prevention",
}


def _slugify(text: str, max_length: int = 48) -> str:
    cleaned = re.sub(r"[^\w\s-]", "", text.strip().lower(), flags=re.UNICODE)
    collapsed = re.sub(r"[-\s]+", "-", cleaned).strip("-_")
    return (collapsed or "entry")[:max_length]


def _read_text_or_empty(path: Path) -> str:
    if not path.exists():
        return ""
    return path.read_text(encoding="utf-8")


class MemoryStore:
    """Markdown-first memory store backed by a lightweight SQLite FTS5 search index."""

    def __init__(
        self,
        vault_dir: Path,
        db_path: Path | None = None,
        allowed_root: Path | None = None,
    ) -> None:
        self.vault_dir = Path(vault_dir)
        self.troubleshooting_dir = self.vault_dir / "troubleshooting"
        self.troubleshooting_dir.mkdir(parents=True, exist_ok=True)
        self.db_path = Path(db_path) if db_path is not None else self.vault_dir / "memory.sqlite"
        root = allowed_root or os.environ.get(ALLOWED_ROOT_ENV) or DEFAULT_ALLOWED_ROOT
        self.allowed_root = Path(root).resolve()
        self._init_db()

    @contextmanager
    def _connect(self) -> Iterator[sqlite3.Connection]:
        # `with sqlite3.connect()` only commits; closing() releases the file handle so Windows
        # can delete/move the DB (tmp dirs, vault sync) right after use.
        with closing(sqlite3.connect(self.db_path)) as conn, conn:
            conn.row_factory = sqlite3.Row
            yield conn

    def resolve_project_dir(self, project_dir: Path | str) -> Path:
        """Trust boundary: tool callers (LLMs) may only touch existing dirs under allowed_root."""
        resolved = Path(project_dir).resolve()
        if not resolved.is_relative_to(self.allowed_root):
            raise ValueError(f"project_dir {resolved} is outside allowed root {self.allowed_root}")
        if not resolved.is_dir():
            raise ValueError(f"project_dir {resolved} is not an existing directory")
        return resolved

    def _init_db(self) -> None:
        with self._connect() as conn:
            conn.execute(
                """
                CREATE TABLE IF NOT EXISTS troubleshooting_entries (
                    id INTEGER PRIMARY KEY AUTOINCREMENT,
                    slug TEXT UNIQUE NOT NULL,
                    title TEXT NOT NULL,
                    symptom TEXT NOT NULL,
                    root_cause TEXT NOT NULL,
                    fix TEXT NOT NULL,
                    prevention TEXT NOT NULL,
                    file_path TEXT NOT NULL,
                    created_at TEXT NOT NULL
                )
                """
            )
            conn.execute(
                """
                CREATE VIRTUAL TABLE IF NOT EXISTS troubleshooting_fts USING fts5(
                    title,
                    symptom,
                    root_cause,
                    fix,
                    prevention,
                    content='troubleshooting_entries',
                    content_rowid='id',
                    tokenize='unicode61'
                )
                """
            )
            conn.execute(
                """
                CREATE TRIGGER IF NOT EXISTS troubleshooting_ai
                AFTER INSERT ON troubleshooting_entries BEGIN
                    INSERT INTO troubleshooting_fts(
                        rowid, title, symptom, root_cause, fix, prevention
                    )
                    VALUES (
                        new.id, new.title, new.symptom,
                        new.root_cause, new.fix, new.prevention
                    );
                END
                """
            )
            conn.execute(
                """
                CREATE TRIGGER IF NOT EXISTS troubleshooting_ad
                AFTER DELETE ON troubleshooting_entries BEGIN
                    INSERT INTO troubleshooting_fts(
                        troubleshooting_fts, rowid, title,
                        symptom, root_cause, fix, prevention
                    )
                    VALUES (
                        'delete', old.id, old.title, old.symptom,
                        old.root_cause, old.fix, old.prevention
                    );
                END
                """
            )

    def record_troubleshooting(
        self,
        title: str,
        symptom: str,
        root_cause: str,
        fix: str,
        prevention: str,
    ) -> dict[str, Any]:
        now = datetime.now()
        date_prefix = now.strftime("%Y%m%d")
        base_slug = f"{date_prefix}-{_slugify(title)}"
        slug = base_slug
        counter = 2
        while (self.troubleshooting_dir / f"{slug}.md").exists():
            slug = f"{base_slug}-{counter}"
            counter += 1

        file_path = self.troubleshooting_dir / f"{slug}.md"
        markdown = "\n".join(
            [
                f"# {title}",
                "",
                f"- **기록 시각:** {now.isoformat(timespec='seconds')}",
                "",
                "## 증상 (Symptom)",
                symptom.strip(),
                "",
                "## 원인 (Root Cause)",
                root_cause.strip(),
                "",
                "## 해결 방법 (Fix)",
                fix.strip(),
                "",
                "## 재발 방지 체크 (Prevention)",
                prevention.strip(),
                "",
            ]
        )
        file_path.write_text(markdown, encoding="utf-8")

        created_at = now.isoformat(timespec="seconds")
        with self._connect() as conn:
            conn.execute(
                """
                INSERT INTO troubleshooting_entries
                    (slug, title, symptom, root_cause, fix, prevention, file_path, created_at)
                VALUES (?, ?, ?, ?, ?, ?, ?, ?)
                """,
                (
                    slug,
                    title,
                    symptom,
                    root_cause,
                    fix,
                    prevention,
                    str(file_path),
                    created_at,
                ),
            )

        return {
            "slug": slug,
            "title": title,
            "file_path": str(file_path),
            "created_at": created_at,
        }

    def search_troubleshooting(self, query: str, limit: int = 5) -> list[dict[str, Any]]:
        cleaned = query.strip()
        if not cleaned:
            with self._connect() as conn:
                rows = conn.execute(
                    """
                    SELECT slug, title, symptom, root_cause, fix, prevention, file_path, created_at
                    FROM troubleshooting_entries
                    ORDER BY id DESC
                    LIMIT ?
                    """,
                    (limit,),
                ).fetchall()
            return [dict(row) for row in rows]

        tokens = [tok for tok in re.findall(r"[\w-]+", cleaned, flags=re.UNICODE) if tok]
        results: list[dict[str, Any]] = []

        if tokens:
            fts_query = " OR ".join(f'"{tok}"*' for tok in tokens)
            try:
                with self._connect() as conn:
                    rows = conn.execute(
                        """
                        SELECT e.slug, e.title, e.symptom, e.root_cause,
                               e.fix, e.prevention, e.file_path, e.created_at
                        FROM troubleshooting_fts f
                        JOIN troubleshooting_entries e ON e.id = f.rowid
                        WHERE troubleshooting_fts MATCH ?
                        ORDER BY bm25(troubleshooting_fts)
                        LIMIT ?
                        """,
                        (fts_query, limit),
                    ).fetchall()
                results = [dict(row) for row in rows]
            except sqlite3.OperationalError:
                results = []

        if results:
            return results

        # Fallback substring search for Korean compound terms or punctuation queries.
        pattern = f"%{cleaned}%"
        with self._connect() as conn:
            rows = conn.execute(
                """
                SELECT slug, title, symptom, root_cause, fix, prevention, file_path, created_at
                FROM troubleshooting_entries
                WHERE title LIKE ?
                   OR symptom LIKE ?
                   OR root_cause LIKE ?
                   OR fix LIKE ?
                   OR prevention LIKE ?
                ORDER BY id DESC
                LIMIT ?
                """,
                (pattern, pattern, pattern, pattern, pattern, limit),
            ).fetchall()
        return [dict(row) for row in rows]

    def reindex_troubleshooting(self) -> int:
        """Rebuild the index from the markdown files (the source of truth) after external edits.

        Returns the number of indexed notes.
        """
        rows: list[tuple[str, ...]] = []
        for md_file in sorted(self.troubleshooting_dir.glob("*.md")):
            text = md_file.read_text(encoding="utf-8")
            fields = dict.fromkeys(_SECTION_KEYS.values(), "")
            title = md_file.stem
            current: str | None = None
            buffer: list[str] = []
            for line in [*text.splitlines(), "## <end>"]:
                if line.startswith("# ") and title == md_file.stem:
                    title = line[2:].strip()
                elif line.startswith("## "):
                    if current:
                        fields[current] = "\n".join(buffer).strip()
                    heading = line[3:].lower()
                    current = next((v for k, v in _SECTION_KEYS.items() if k in heading), None)
                    buffer = []
                elif current:
                    buffer.append(line)
            created_at = datetime.fromtimestamp(md_file.stat().st_mtime).isoformat(
                timespec="seconds"
            )
            rows.append(
                (
                    md_file.stem,
                    title,
                    fields["symptom"],
                    fields["root_cause"],
                    fields["fix"],
                    fields["prevention"],
                    str(md_file),
                    created_at,
                )
            )

        with self._connect() as conn:
            conn.execute("DELETE FROM troubleshooting_entries")
            conn.executemany(
                """
                INSERT INTO troubleshooting_entries
                    (slug, title, symptom, root_cause, fix, prevention, file_path, created_at)
                VALUES (?, ?, ?, ?, ?, ?, ?, ?)
                """,
                rows,
            )
            # Resync FTS from the content table in case it drifted before this rebuild.
            conn.execute("INSERT INTO troubleshooting_fts(troubleshooting_fts) VALUES('rebuild')")
        return len(rows)

    def _workspace_dir(self, project_dir: Path) -> Path:
        workspace = self.resolve_project_dir(project_dir) / _WORKSPACE_DIR
        workspace.mkdir(parents=True, exist_ok=True)
        return workspace

    def read_project_context(self, project_dir: Path) -> dict[str, str]:
        project_dir = self.resolve_project_dir(project_dir)
        workspace = project_dir / _WORKSPACE_DIR
        return {
            "project_dir": str(project_dir),
            "status": _read_text_or_empty(workspace / "status.md"),
            "context_summary": _read_text_or_empty(workspace / "context_summary.md"),
            "acceptance_criteria": _read_text_or_empty(workspace / "acceptance_criteria.md"),
        }

    def update_project_context(
        self,
        project_dir: Path,
        status: str | None = None,
        summary: str | None = None,
        acceptance_criteria: str | None = None,
    ) -> dict[str, Any]:
        workspace = self._workspace_dir(project_dir)
        updated_files: list[str] = []

        if status is not None:
            path = workspace / "status.md"
            path.write_text(status.rstrip() + "\n", encoding="utf-8")
            updated_files.append(str(path))
        if summary is not None:
            path = workspace / "context_summary.md"
            path.write_text(summary.rstrip() + "\n", encoding="utf-8")
            updated_files.append(str(path))
        if acceptance_criteria is not None:
            path = workspace / "acceptance_criteria.md"
            path.write_text(acceptance_criteria.rstrip() + "\n", encoding="utf-8")
            updated_files.append(str(path))

        return {"project_dir": str(project_dir), "updated_files": updated_files}

    def list_adrs(self, project_dir: Path) -> list[dict[str, str]]:
        adr_dir = self.resolve_project_dir(project_dir) / _WORKSPACE_DIR / "adr"
        if not adr_dir.exists():
            return []

        items: list[dict[str, str]] = []
        for md_file in sorted(adr_dir.glob("*.md")):
            lines = md_file.read_text(encoding="utf-8").splitlines()
            heading = next(
                (line.lstrip("# ").strip() for line in lines if line.startswith("#")),
                "",
            )
            items.append(
                {
                    "file_name": md_file.name,
                    "title": heading or md_file.stem,
                    "file_path": str(md_file),
                }
            )
        return items

    def write_adr(
        self,
        project_dir: Path,
        title: str,
        context: str,
        decision: str,
        rejected_alternatives: str,
    ) -> dict[str, str]:
        adr_dir = self._workspace_dir(project_dir) / "adr"
        adr_dir.mkdir(parents=True, exist_ok=True)

        existing = sorted(adr_dir.glob("*.md"))
        next_num = 1
        for path in existing:
            match = re.match(r"^(\d+)-", path.name)
            if match:
                next_num = max(next_num, int(match.group(1)) + 1)

        file_name = f"{next_num:04d}-{_slugify(title)}.md"
        file_path = adr_dir / file_name
        today = datetime.now().strftime("%Y-%m-%d")

        markdown = "\n".join(
            [
                f"# ADR-{next_num:04d}: {title}",
                "",
                "- **상태:** 확정 (Accepted)",
                f"- **작성일:** {today}",
                "",
                "## 배경 (왜 이 결정이 필요한가)",
                context.strip(),
                "",
                "## 확정된 결정",
                decision.strip(),
                "",
                "## 검토 후 버린 대안",
                rejected_alternatives.strip(),
                "",
            ]
        )
        file_path.write_text(markdown, encoding="utf-8")

        return {
            "adr_number": f"{next_num:04d}",
            "file_name": file_name,
            "file_path": str(file_path),
            "title": title,
        }
