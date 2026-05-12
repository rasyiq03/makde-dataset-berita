"""
CheckpointDB
------------
Async SQLite checkpoint store.

Skema tabel:
    processed_rows(
        row_index   INTEGER PRIMARY KEY,
        status      TEXT NOT NULL,        -- SUCCESS / FAILED_PERMANENT / FALLBACK
        sentimen    TEXT,
        skor        INTEGER,
        ringkasan   TEXT,
        processed_at TEXT NOT NULL        -- ISO-8601 UTC
    )
"""

from __future__ import annotations

import logging
from datetime import datetime, timezone
from typing import Dict, Iterable, Optional, Set

import aiosqlite

logger = logging.getLogger(__name__)


class CheckpointDB:
    SCHEMA = """
        CREATE TABLE IF NOT EXISTS processed_rows (
            row_index    INTEGER PRIMARY KEY,
            status       TEXT NOT NULL,
            sentimen     TEXT,
            skor         INTEGER,
            ringkasan    TEXT,
            processed_at TEXT NOT NULL
        );
        CREATE INDEX IF NOT EXISTS idx_status ON processed_rows(status);
    """

    def __init__(self, db_path: str) -> None:
        self.db_path = db_path
        self._conn: Optional[aiosqlite.Connection] = None

    async def connect(self) -> None:
        self._conn = await aiosqlite.connect(self.db_path)
        await self._conn.executescript(self.SCHEMA)
        await self._conn.commit()
        logger.info("CheckpointDB connected: %s", self.db_path)

    async def close(self) -> None:
        if self._conn:
            await self._conn.close()
            self._conn = None

    async def get_processed_indices(self) -> Set[int]:
        """Return semua row_index yang status-nya SUCCESS atau FAILED_PERMANENT.
        FAILED_PERMANENT juga dianggap final agar tidak retry infinit."""
        assert self._conn is not None
        cursor = await self._conn.execute(
            "SELECT row_index FROM processed_rows "
            "WHERE status IN ('SUCCESS', 'FALLBACK', 'FAILED_PERMANENT')"
        )
        rows = await cursor.fetchall()
        await cursor.close()
        return {r[0] for r in rows}

    async def get_pending_count(self, total_rows: int) -> int:
        processed = await self.get_processed_indices()
        return max(0, total_rows - len(processed))

    async def upsert(
        self,
        row_index: int,
        status: str,
        sentimen: Optional[str],
        skor: Optional[int],
        ringkasan: Optional[str],
    ) -> None:
        assert self._conn is not None
        await self._conn.execute(
            """
            INSERT INTO processed_rows (row_index, status, sentimen, skor, ringkasan, processed_at)
            VALUES (?, ?, ?, ?, ?, ?)
            ON CONFLICT(row_index) DO UPDATE SET
                status=excluded.status,
                sentimen=excluded.sentimen,
                skor=excluded.skor,
                ringkasan=excluded.ringkasan,
                processed_at=excluded.processed_at
            """,
            (
                row_index,
                status,
                sentimen,
                skor,
                ringkasan,
                datetime.now(timezone.utc).isoformat(),
            ),
        )
        await self._conn.commit()

    async def fetch_all(self) -> Dict[int, dict]:
        """Untuk export ke CSV final."""
        assert self._conn is not None
        cursor = await self._conn.execute(
            "SELECT row_index, status, sentimen, skor, ringkasan FROM processed_rows"
        )
        rows = await cursor.fetchall()
        await cursor.close()
        return {
            r[0]: {
                "status_proses": r[1],
                "sentimen": r[2],
                "skor_sentimen": r[3],
                "ringkasan_ai": r[4],
            }
            for r in rows
        }

    async def stats_breakdown(self) -> Dict[str, int]:
        assert self._conn is not None
        cursor = await self._conn.execute(
            "SELECT status, COUNT(*) FROM processed_rows GROUP BY status"
        )
        rows = await cursor.fetchall()
        await cursor.close()
        return {r[0]: r[1] for r in rows}
