"""Run registry + event log (.data/runs.sqlite) feeding the REST API and the SSE stream.

Every call opens a short-lived connection (closing() releases the file handle so Windows can
move/delete the DB). Calls are synchronous and tiny; they run on the event loop on purpose so
"check then insert" sequences (e.g. has_active_run -> create_run) stay atomic.
"""

from __future__ import annotations

import asyncio
import json
import os
import sqlite3
from collections.abc import Iterator
from contextlib import closing, contextmanager
from datetime import datetime
from pathlib import Path
from typing import Any

ACTIVE_STATUSES = ("running", "paused", "interrupted")
TERMINAL_STATUSES = frozenset(
    {"completed", "accepted_with_issues", "rolled_back", "aborted", "failed"}
)
EVENT_TYPES = frozenset({"runner", "node", "interrupt", "status"})

_SCHEMA = """
CREATE TABLE IF NOT EXISTS runs (
    thread_id TEXT PRIMARY KEY,
    parent_thread_id TEXT,
    project_dir TEXT NOT NULL,
    user_request TEXT NOT NULL,
    approval_mode TEXT NOT NULL,
    status TEXT NOT NULL,
    fake INTEGER NOT NULL DEFAULT 0,
    metrics_json TEXT NOT NULL DEFAULT '{}',
    created_at TEXT NOT NULL,
    updated_at TEXT NOT NULL
);
CREATE INDEX IF NOT EXISTS runs_project ON runs(project_dir, created_at);
CREATE TABLE IF NOT EXISTS events (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    thread_id TEXT NOT NULL,
    ts TEXT NOT NULL,
    type TEXT NOT NULL,
    stage TEXT NOT NULL DEFAULT '',
    payload_json TEXT NOT NULL
);
CREATE INDEX IF NOT EXISTS events_thread ON events(thread_id, id);
"""


def _now() -> str:
    return datetime.now().isoformat(timespec="microseconds")


def project_key(project_dir: str | Path) -> str:
    """Same folder -> same key (resolved, case-folded on Windows)."""
    return os.path.normcase(str(Path(project_dir).resolve()))


def _run_row(row: sqlite3.Row) -> dict[str, Any]:
    run = dict(row)
    run["fake"] = bool(run["fake"])
    run["metrics"] = json.loads(run.pop("metrics_json") or "{}")
    return run


def _event_row(row: sqlite3.Row) -> dict[str, Any]:
    event = dict(row)
    event["payload"] = json.loads(event.pop("payload_json"))
    return event


class RunStore:
    def __init__(self, db_path: Path) -> None:
        self.db_path = Path(db_path)
        self.db_path.parent.mkdir(parents=True, exist_ok=True)
        self._conditions: dict[str, asyncio.Condition] = {}
        self._condition_waiters: dict[str, int] = {}
        with self._connect() as conn:
            conn.execute("PRAGMA journal_mode=WAL")
            conn.executescript(_SCHEMA)

    @contextmanager
    def _connect(self) -> Iterator[sqlite3.Connection]:
        with closing(sqlite3.connect(self.db_path)) as conn, conn:
            conn.row_factory = sqlite3.Row
            conn.create_function("normcase", 1, os.path.normcase, deterministic=True)
            yield conn

    # --- runs -----------------------------------------------------------------------------

    def create_run(
        self,
        *,
        thread_id: str,
        project_dir: str,
        user_request: str,
        approval_mode: str,
        fake: bool,
        parent_thread_id: str | None = None,
        status: str = "running",
    ) -> dict[str, Any]:
        now = _now()
        with self._connect() as conn:
            conn.execute(
                "INSERT INTO runs (thread_id, parent_thread_id, project_dir, user_request,"
                " approval_mode, status, fake, metrics_json, created_at, updated_at)"
                " VALUES (?, ?, ?, ?, ?, ?, ?, '{}', ?, ?)",
                (
                    thread_id,
                    parent_thread_id,
                    str(Path(project_dir).resolve()),
                    user_request,
                    approval_mode,
                    status,
                    int(fake),
                    now,
                    now,
                ),
            )
        run = self.get_run(thread_id)
        assert run is not None
        return run

    def get_run(self, thread_id: str) -> dict[str, Any] | None:
        with self._connect() as conn:
            row = conn.execute("SELECT * FROM runs WHERE thread_id = ?", (thread_id,)).fetchone()
        return _run_row(row) if row else None

    def list_runs(self, limit: int = 50, project_dir: str | None = None) -> list[dict[str, Any]]:
        sql, args = "SELECT * FROM runs", []
        if project_dir:
            sql += " WHERE normcase(project_dir) = ?"
            args.append(project_key(project_dir))
        sql += " ORDER BY created_at DESC, rowid DESC LIMIT ?"
        with self._connect() as conn:
            rows = conn.execute(sql, (*args, limit)).fetchall()
        return [_run_row(r) for r in rows]

    def update_run(
        self,
        thread_id: str,
        *,
        status: str | None = None,
        metrics: dict[str, Any] | None = None,
    ) -> None:
        sets, args = ["updated_at = ?"], [_now()]
        if status is not None:
            sets.append("status = ?")
            args.append(status)
        if metrics is not None:
            sets.append("metrics_json = ?")
            args.append(json.dumps(metrics))
        with self._connect() as conn:
            conn.execute(
                f"UPDATE runs SET {', '.join(sets)} WHERE thread_id = ?", (*args, thread_id)
            )
        if status in TERMINAL_STATUSES and self._condition_waiters.get(thread_id, 0) == 0:
            self._conditions.pop(thread_id, None)

    def has_active_run(self, project_dir: str | Path) -> str | None:
        """thread_id of a running/paused/interrupted run on the same folder, else None (C4)."""
        marks = ", ".join("?" * len(ACTIVE_STATUSES))
        with self._connect() as conn:
            row = conn.execute(
                f"SELECT thread_id FROM runs WHERE normcase(project_dir) = ?"
                f" AND status IN ({marks}) ORDER BY created_at DESC LIMIT 1",
                (project_key(project_dir), *ACTIVE_STATUSES),
            ).fetchone()
        return row["thread_id"] if row else None

    def is_latest_run(self, project_dir: str | Path, thread_id: str) -> bool:
        with self._connect() as conn:
            row = conn.execute(
                "SELECT thread_id FROM runs WHERE normcase(project_dir) = ?"
                " ORDER BY created_at DESC, rowid DESC LIMIT 1",
                (project_key(project_dir),),
            ).fetchone()
        return bool(row) and row["thread_id"] == thread_id

    def mark_running_as_interrupted(self) -> int:
        """Server restart recovery (C7): runs left 'running' by a dead process."""
        with self._connect() as conn:
            cur = conn.execute(
                "UPDATE runs SET status = 'interrupted', updated_at = ?"
                " WHERE status = 'running'",
                (_now(),),
            )
            return cur.rowcount

    # --- events ---------------------------------------------------------------------------

    def _condition(self, thread_id: str) -> asyncio.Condition:
        return self._conditions.setdefault(thread_id, asyncio.Condition())

    def _is_terminal(self, thread_id: str) -> bool:
        run = self.get_run(thread_id)
        return run is None or run["status"] in TERMINAL_STATUSES

    def _cleanup_condition(
        self, thread_id: str, cond: asyncio.Condition | None = None
    ) -> None:
        if self._condition_waiters.get(thread_id, 0) == 0 and self._is_terminal(thread_id):
            if cond is None or self._conditions.get(thread_id) is cond:
                self._conditions.pop(thread_id, None)

    async def append_event(
        self, thread_id: str, event_type: str, stage: str, payload: Any
    ) -> dict[str, Any]:
        if event_type not in EVENT_TYPES:
            raise ValueError(f"unknown event type {event_type!r}")
        ts = _now()
        payload_json = json.dumps(payload, ensure_ascii=False, default=str)
        with self._connect() as conn:
            cur = conn.execute(
                "INSERT INTO events (thread_id, ts, type, stage, payload_json)"
                " VALUES (?, ?, ?, ?, ?)",
                (thread_id, ts, event_type, stage or "", payload_json),
            )
            event_id = cur.lastrowid
        cond = self._conditions.get(thread_id)
        if cond is not None:
            async with cond:
                cond.notify_all()
        return {
            "id": event_id,
            "thread_id": thread_id,
            "ts": ts,
            "type": event_type,
            "stage": stage or "",
            "payload": json.loads(payload_json),
        }

    def list_events_after(self, thread_id: str, last_id: int) -> list[dict[str, Any]]:
        with self._connect() as conn:
            rows = conn.execute(
                "SELECT * FROM events WHERE thread_id = ? AND id > ? ORDER BY id",
                (thread_id, last_id),
            ).fetchall()
        return [_event_row(r) for r in rows]

    async def wait_for_events(
        self, thread_id: str, last_id: int, timeout: float
    ) -> list[dict[str, Any]]:
        """Events after last_id, waiting up to `timeout` s for one if there are none yet.

        Query and wait happen under the condition lock, so an append between them cannot be
        missed (append_event notifies under the same lock).
        """
        cond = self._condition(thread_id)
        self._condition_waiters[thread_id] = self._condition_waiters.get(thread_id, 0) + 1
        try:
            async with cond:
                events = self.list_events_after(thread_id, last_id)
                if events:
                    return events
                try:
                    await asyncio.wait_for(cond.wait(), timeout)
                except TimeoutError:
                    return []
            return self.list_events_after(thread_id, last_id)
        finally:
            remaining = self._condition_waiters.get(thread_id, 0) - 1
            if remaining <= 0:
                self._condition_waiters.pop(thread_id, None)
                self._cleanup_condition(thread_id, cond)
            else:
                self._condition_waiters[thread_id] = remaining

    # --- metrics --------------------------------------------------------------------------

    def metrics_summary(self) -> dict[str, Any]:
        """Measured numbers from real (fake=0) runs only."""
        with self._connect() as conn:
            rows = conn.execute(
                "SELECT * FROM runs WHERE fake = 0 ORDER BY created_at DESC, rowid DESC"
            ).fetchall()
        runs = [_run_row(r) for r in rows]

        def total(key: str) -> int:
            return sum(int(r["metrics"].get(key, 0) or 0) for r in runs)

        def avg(key: str) -> float:
            return round(total(key) / len(runs), 1) if runs else 0.0

        raw, compacted = total("raw_chars"), total("compacted_chars")
        return {
            "total_runs": len(runs),
            "completed_runs": sum(r["status"] == "completed" for r in runs),
            "human_interventions_total": total("human_interventions"),
            "human_interventions_avg": avg("human_interventions"),
            "raw_chars_total": raw,
            "compacted_chars_total": compacted,
            "compression_ratio": round(compacted / raw, 4) if raw else None,
            "cli_duration_ms_total": total("duration_ms"),
            "cli_duration_ms_avg": avg("duration_ms"),
            "wall_duration_ms_avg": avg("wall_duration_ms"),
            "troubleshooting_hits_total": total("troubleshooting_hits"),
            "recent_runs": [
                {k: r[k] for k in ("thread_id", "project_dir", "status", "created_at", "metrics")}
                for r in runs[:10]
            ],
        }
