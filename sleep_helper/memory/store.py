"""Persistent async SQLite store for sleep check-ins, preferences, and consolidated memory."""

from __future__ import annotations

import json
import os
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

import aiosqlite

from ..config import DEFAULT_JOURNAL_DB_PATH, DEFAULT_VOICE
from ..observability.pii_redactor import redact_payload, redact_text


def resolve_db_path(db_path: str | None = None) -> Path:
    """Resolve the persistent SQLite database path and ensure parent folders exist."""
    raw = db_path or os.getenv("SLEEP_JOURNAL_DB_PATH", DEFAULT_JOURNAL_DB_PATH)
    path = Path(raw)
    path.parent.mkdir(parents=True, exist_ok=True)
    return path


class SleepMemoryStore:
    """Async SQLite persistence layer with mandatory PII redaction before write."""

    def __init__(self, db_path: str | None = None) -> None:
        self._db_path = db_path

    @property
    def db_path(self) -> Path:
        return resolve_db_path(self._db_path)

    async def initialize(self) -> None:
        """Create schema tables if they do not already exist."""
        async with aiosqlite.connect(self.db_path) as db:
            await db.execute(
                """
                CREATE TABLE IF NOT EXISTS sleep_checkins (
                    id INTEGER PRIMARY KEY AUTOINCREMENT,
                    user_id TEXT NOT NULL,
                    session_id TEXT NOT NULL,
                    wake_reason TEXT NOT NULL,
                    restlessness_score INTEGER NOT NULL,
                    notes TEXT NOT NULL,
                    preferred_voice TEXT NOT NULL,
                    preferred_pace TEXT NOT NULL,
                    created_at TEXT NOT NULL
                )
                """
            )
            await db.execute(
                """
                CREATE TABLE IF NOT EXISTS consolidated_memories (
                    user_id TEXT PRIMARY KEY,
                    summary TEXT NOT NULL,
                    top_wake_reasons_json TEXT NOT NULL,
                    effective_audio_kinds_json TEXT NOT NULL,
                    preferred_voice TEXT NOT NULL,
                    preferred_pace TEXT NOT NULL,
                    total_checkins INTEGER NOT NULL,
                    updated_at TEXT NOT NULL
                )
                """
            )
            await db.execute(
                """
                CREATE TABLE IF NOT EXISTS bedtime_schedules (
                    user_id TEXT PRIMARY KEY,
                    wake_up_time_24h TEXT NOT NULL,
                    enable_do_not_disturb INTEGER NOT NULL,
                    wind_down_minutes_before_bed INTEGER NOT NULL,
                    updated_at TEXT NOT NULL
                )
                """
            )
            await db.commit()

    async def add_checkin(
        self,
        *,
        user_id: str,
        session_id: str,
        wake_reason: str,
        restlessness_score: int,
        notes: str,
        preferred_voice: str,
        preferred_pace: str,
    ) -> tuple[int, bool]:
        """Persist a PII-scrubbed sleep check-in entry.

        Returns:
            Tuple of ``(entry_id, pii_was_redacted)``.
        """
        await self.initialize()
        scrubbed_notes, was_redacted = redact_text(notes)
        now = datetime.now(timezone.utc).isoformat()
        async with aiosqlite.connect(self.db_path) as db:
            cursor = await db.execute(
                """
                INSERT INTO sleep_checkins (
                    user_id, session_id, wake_reason, restlessness_score,
                    notes, preferred_voice, preferred_pace, created_at
                )
                VALUES (?, ?, ?, ?, ?, ?, ?, ?)
                """,
                (
                    user_id,
                    session_id,
                    wake_reason,
                    restlessness_score,
                    scrubbed_notes,
                    preferred_voice or DEFAULT_VOICE,
                    preferred_pace or "slow",
                    now,
                ),
            )
            await db.commit()
            return int(cursor.lastrowid), was_redacted

    async def get_recent_checkins(
        self, *, user_id: str, limit: int = 10
    ) -> list[dict[str, Any]]:
        """Retrieve the most recent sleep check-ins for a user."""
        await self.initialize()
        async with aiosqlite.connect(self.db_path) as db:
            db.row_factory = aiosqlite.Row
            cursor = await db.execute(
                """
                SELECT id, session_id, wake_reason, restlessness_score, notes,
                       preferred_voice, preferred_pace, created_at
                FROM sleep_checkins
                WHERE user_id = ?
                ORDER BY id DESC
                LIMIT ?
                """,
                (user_id, limit),
            )
            rows = await cursor.fetchall()
            return [dict(row) for row in rows]

    async def upsert_consolidated_memory(
        self,
        *,
        user_id: str,
        summary: str,
        top_wake_reasons: list[str],
        effective_audio_kinds: list[str],
        preferred_voice: str,
        preferred_pace: str,
        total_checkins: int,
    ) -> None:
        """Upsert a PII-scrubbed long-term sleep profile for a user."""
        await self.initialize()
        clean_summary, _ = redact_text(summary)
        clean_reasons = redact_payload(top_wake_reasons)
        clean_audio = redact_payload(effective_audio_kinds)
        now = datetime.now(timezone.utc).isoformat()

        async with aiosqlite.connect(self.db_path) as db:
            await db.execute(
                """
                INSERT INTO consolidated_memories (
                    user_id, summary, top_wake_reasons_json, effective_audio_kinds_json,
                    preferred_voice, preferred_pace, total_checkins, updated_at
                )
                VALUES (?, ?, ?, ?, ?, ?, ?, ?)
                ON CONFLICT(user_id) DO UPDATE SET
                    summary = excluded.summary,
                    top_wake_reasons_json = excluded.top_wake_reasons_json,
                    effective_audio_kinds_json = excluded.effective_audio_kinds_json,
                    preferred_voice = excluded.preferred_voice,
                    preferred_pace = excluded.preferred_pace,
                    total_checkins = excluded.total_checkins,
                    updated_at = excluded.updated_at
                """,
                (
                    user_id,
                    clean_summary,
                    json.dumps(clean_reasons),
                    json.dumps(clean_audio),
                    preferred_voice or DEFAULT_VOICE,
                    preferred_pace or "slow",
                    total_checkins,
                    now,
                ),
            )
            await db.commit()

    async def get_consolidated_memory(self, *, user_id: str) -> dict[str, Any] | None:
        """Fetch consolidated long-term sleep memory for a user, if present."""
        await self.initialize()
        async with aiosqlite.connect(self.db_path) as db:
            db.row_factory = aiosqlite.Row
            cursor = await db.execute(
                "SELECT * FROM consolidated_memories WHERE user_id = ?",
                (user_id,),
            )
            row = await cursor.fetchone()
            if not row:
                return None
            return {
                "user_id": row["user_id"],
                "summary": row["summary"],
                "top_wake_reasons": json.loads(row["top_wake_reasons_json"]),
                "effective_audio_kinds": json.loads(row["effective_audio_kinds_json"]),
                "preferred_voice": row["preferred_voice"],
                "preferred_pace": row["preferred_pace"],
                "total_checkins": row["total_checkins"],
                "updated_at": row["updated_at"],
            }

    async def save_bedtime_schedule(
        self,
        *,
        user_id: str,
        wake_up_time_24h: str,
        enable_do_not_disturb: bool,
        wind_down_minutes_before_bed: int,
    ) -> None:
        """Persist a confirmed bedtime alarm and Do-Not-Disturb schedule."""
        await self.initialize()
        now = datetime.now(timezone.utc).isoformat()
        async with aiosqlite.connect(self.db_path) as db:
            await db.execute(
                """
                INSERT INTO bedtime_schedules (
                    user_id, wake_up_time_24h, enable_do_not_disturb,
                    wind_down_minutes_before_bed, updated_at
                )
                VALUES (?, ?, ?, ?, ?)
                ON CONFLICT(user_id) DO UPDATE SET
                    wake_up_time_24h = excluded.wake_up_time_24h,
                    enable_do_not_disturb = excluded.enable_do_not_disturb,
                    wind_down_minutes_before_bed = excluded.wind_down_minutes_before_bed,
                    updated_at = excluded.updated_at
                """,
                (
                    user_id,
                    wake_up_time_24h,
                    1 if enable_do_not_disturb else 0,
                    wind_down_minutes_before_bed,
                    now,
                ),
            )
            await db.commit()

    async def get_bedtime_schedule(self, *, user_id: str) -> dict[str, Any] | None:
        """Fetch the saved bedtime schedule for a user, if any."""
        await self.initialize()
        async with aiosqlite.connect(self.db_path) as db:
            db.row_factory = aiosqlite.Row
            cursor = await db.execute(
                "SELECT * FROM bedtime_schedules WHERE user_id = ?",
                (user_id,),
            )
            row = await cursor.fetchone()
            if not row:
                return None
            return {
                "wake_up_time_24h": row["wake_up_time_24h"],
                "enable_do_not_disturb": bool(row["enable_do_not_disturb"]),
                "wind_down_minutes_before_bed": row["wind_down_minutes_before_bed"],
                "updated_at": row["updated_at"],
            }

    async def purge_user_records(self, *, user_id: str) -> int:
        """Permanently delete all sleep check-ins and consolidated memory for a user."""
        await self.initialize()
        async with aiosqlite.connect(self.db_path) as db:
            cursor = await db.execute(
                "DELETE FROM sleep_checkins WHERE user_id = ?", (user_id,)
            )
            deleted = cursor.rowcount if cursor.rowcount and cursor.rowcount > 0 else 0
            await db.execute(
                "DELETE FROM consolidated_memories WHERE user_id = ?", (user_id,)
            )
            await db.execute(
                "DELETE FROM bedtime_schedules WHERE user_id = ?", (user_id,)
            )
            await db.commit()
            return deleted
