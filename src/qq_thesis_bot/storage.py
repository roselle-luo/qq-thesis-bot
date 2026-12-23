"""SQLite persistence for message deduplication, tasks, and multi-round revisions."""

from __future__ import annotations

import sqlite3
from dataclasses import dataclass
from datetime import UTC, datetime
from pathlib import Path


def _utc_now() -> str:
    return datetime.now(UTC).isoformat()


@dataclass(slots=True)
class TaskRecord:
    """Represents a thesis task tracked across generation and revisions."""

    id: int
    project_id: str
    group_id: int
    teacher_qq: int
    main_qq: int
    teacher_message: str
    task_summary: str
    task_type: str
    status: str
    version: int
    latest_reply: str
    latest_notes: str
    agy_conversation_id: str | None
    created_at: str
    updated_at: str


@dataclass(slots=True)
class RevisionRecord:
    """Represents a single versioned draft or user revision of a task."""

    id: int
    task_id: int
    version: int
    user_feedback: str
    reply_text: str
    notes_text: str
    created_at: str


class TaskStorage:
    """Thread-safe SQLite wrapper using WAL mode for bot state persistence."""

    def __init__(self, db_path: Path | str) -> None:
        self.db_path = Path(db_path)
        self.db_path.parent.mkdir(parents=True, exist_ok=True)
        self._conn = sqlite3.connect(self.db_path, check_same_thread=False)
        self._conn.row_factory = sqlite3.Row
        self._conn.execute("PRAGMA journal_mode=WAL;")
        self._init_schema()

    def close(self) -> None:
        """Close the underlying SQLite connection."""
        self._conn.close()

    def _init_schema(self) -> None:
        with self._conn:
            self._conn.executescript(
                """
                CREATE TABLE IF NOT EXISTS processed_messages (
                    message_id TEXT PRIMARY KEY,
                    group_id INTEGER NOT NULL,
                    sender_id INTEGER NOT NULL,
                    created_at TEXT NOT NULL
                );

                CREATE TABLE IF NOT EXISTS tasks (
                    id INTEGER PRIMARY KEY AUTOINCREMENT,
                    project_id TEXT NOT NULL,
                    group_id INTEGER NOT NULL,
                    teacher_qq INTEGER NOT NULL,
                    main_qq INTEGER NOT NULL,
                    teacher_message TEXT NOT NULL,
                    task_summary TEXT NOT NULL,
                    task_type TEXT NOT NULL,
                    status TEXT NOT NULL,
                    version INTEGER NOT NULL DEFAULT 0,
                    latest_reply TEXT NOT NULL DEFAULT '',
                    latest_notes TEXT NOT NULL DEFAULT '',
                    agy_conversation_id TEXT,
                    created_at TEXT NOT NULL,
                    updated_at TEXT NOT NULL
                );

                CREATE TABLE IF NOT EXISTS task_revisions (
                    id INTEGER PRIMARY KEY AUTOINCREMENT,
                    task_id INTEGER NOT NULL,
                    version INTEGER NOT NULL,
                    user_feedback TEXT NOT NULL,
                    reply_text TEXT NOT NULL,
                    notes_text TEXT NOT NULL,
                    created_at TEXT NOT NULL,
                    FOREIGN KEY (task_id) REFERENCES tasks(id)
                );
                """
            )

    def is_message_processed(self, message_id: str) -> bool:
        """Return True if the OneBot message_id has already been recorded."""
        row = self._conn.execute(
            "SELECT 1 FROM processed_messages WHERE message_id = ?",
            (message_id,),
        ).fetchone()
        return row is not None

    def mark_message_processed(self, message_id: str, group_id: int, sender_id: int) -> None:
        """Record a OneBot message_id to prevent duplicate processing."""
        with self._conn:
            self._conn.execute(
                """
                INSERT OR IGNORE INTO processed_messages (
                    message_id, group_id, sender_id, created_at
                )
                VALUES (?, ?, ?, ?)
                """,
                (message_id, group_id, sender_id, _utc_now()),
            )

    def create_task(
        self,
        *,
        project_id: str,
        group_id: int,
        teacher_qq: int,
        main_qq: int,
        teacher_message: str,
        task_summary: str,
        task_type: str,
        status: str = "queued",
    ) -> TaskRecord:
        """Insert a new task and return its TaskRecord."""
        now = _utc_now()
        with self._conn:
            cur = self._conn.execute(
                """
                INSERT INTO tasks (
                    project_id, group_id, teacher_qq, main_qq,
                    teacher_message, task_summary, task_type, status,
                    version, latest_reply, latest_notes, agy_conversation_id,
                    created_at, updated_at
                )
                VALUES (?, ?, ?, ?, ?, ?, ?, ?, 0, '', '', NULL, ?, ?)
                """,
                (
                    project_id,
                    group_id,
                    teacher_qq,
                    main_qq,
                    teacher_message,
                    task_summary,
                    task_type,
                    status,
                    now,
                    now,
                ),
            )
            task_id = cur.lastrowid
        assert task_id is not None
        task = self.get_task(task_id)
        assert task is not None
        return task

    def update_task_result(
        self,
        task_id: int,
        *,
        reply_text: str,
        notes_text: str,
        agy_conversation_id: str | None = None,
        user_feedback: str = "",
        status: str = "ready",
    ) -> TaskRecord:
        """Increment task version, save revision history, and update latest draft."""
        task = self.get_task(task_id)
        if task is None:
            raise ValueError(f"Task #{task_id} not found")

        new_version = task.version + 1
        conv_id = agy_conversation_id or task.agy_conversation_id
        now = _utc_now()
        with self._conn:
            self._conn.execute(
                """
                UPDATE tasks
                SET version = ?,
                    latest_reply = ?,
                    latest_notes = ?,
                    agy_conversation_id = ?,
                    status = ?,
                    updated_at = ?
                WHERE id = ?
                """,
                (new_version, reply_text, notes_text, conv_id, status, now, task_id),
            )
            self._conn.execute(
                """
                INSERT INTO task_revisions (
                    task_id, version, user_feedback, reply_text, notes_text, created_at
                )
                VALUES (?, ?, ?, ?, ?, ?)
                """,
                (task_id, new_version, user_feedback, reply_text, notes_text, now),
            )
        updated = self.get_task(task_id)
        assert updated is not None
        return updated

    def update_task_status(self, task_id: int, status: str) -> None:
        """Update only the status and updated_at timestamp of a task."""
        with self._conn:
            self._conn.execute(
                "UPDATE tasks SET status = ?, updated_at = ? WHERE id = ?",
                (status, _utc_now(), task_id),
            )

    def get_task(self, task_id: int) -> TaskRecord | None:
        """Fetch a single task by ID."""
        row = self._conn.execute("SELECT * FROM tasks WHERE id = ?", (task_id,)).fetchone()
        return self._row_to_task(row) if row is not None else None

    def get_latest_active_task(self, main_qq: int) -> TaskRecord | None:
        """Return the most recently updated non-done task for the given main QQ."""
        row = self._conn.execute(
            """
            SELECT * FROM tasks
            WHERE main_qq = ? AND status != 'done'
            ORDER BY updated_at DESC, id DESC
            LIMIT 1
            """,
            (main_qq,),
        ).fetchone()
        return self._row_to_task(row) if row is not None else None

    def list_recent_tasks(self, main_qq: int, limit: int = 5) -> list[TaskRecord]:
        """Return the most recent tasks for the given main QQ."""
        rows = self._conn.execute(
            """
            SELECT * FROM tasks
            WHERE main_qq = ?
            ORDER BY id DESC
            LIMIT ?
            """,
            (main_qq, limit),
        ).fetchall()
        return [self._row_to_task(r) for r in rows]

    def get_task_revisions(self, task_id: int) -> list[RevisionRecord]:
        """Return all saved revisions for a task in ascending version order."""
        rows = self._conn.execute(
            "SELECT * FROM task_revisions WHERE task_id = ? ORDER BY version ASC",
            (task_id,),
        ).fetchall()
        return [
            RevisionRecord(
                id=r["id"],
                task_id=r["task_id"],
                version=r["version"],
                user_feedback=r["user_feedback"],
                reply_text=r["reply_text"],
                notes_text=r["notes_text"],
                created_at=r["created_at"],
            )
            for r in rows
        ]

    @staticmethod
    def _row_to_task(row: sqlite3.Row) -> TaskRecord:
        return TaskRecord(
            id=row["id"],
            project_id=row["project_id"],
            group_id=row["group_id"],
            teacher_qq=row["teacher_qq"],
            main_qq=row["main_qq"],
            teacher_message=row["teacher_message"],
            task_summary=row["task_summary"],
            task_type=row["task_type"],
            status=row["status"],
            version=row["version"],
            latest_reply=row["latest_reply"],
            latest_notes=row["latest_notes"],
            agy_conversation_id=row["agy_conversation_id"],
            created_at=row["created_at"],
            updated_at=row["updated_at"],
        )
