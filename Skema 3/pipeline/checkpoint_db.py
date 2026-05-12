"""
CheckpointDB — SQLite async dengan dua tabel:

    processed_rows(
        row_index    INTEGER PRIMARY KEY,
        status       TEXT NOT NULL,        -- SUCCESS / SUCCESS_FALLBACK / FAILED_PERMANENT
        sentimen     TEXT,
        skor         REAL,
        ringkasan    TEXT,
        token_used   INTEGER,
        processed_at TEXT NOT NULL
    )

    budget_log(
        checkpoint_time   TEXT,
        total_tokens      INTEGER,
        estimated_cost_usd REAL
    )
"""

from __future__ import annotations

import logging
from datetime import datetime, timezone
from typing import Dict, Optional, Set

import aiosqlite

logger = logging.getLogger(__name__)


class CheckpointDB:
    SCHEMA = """
        CREATE TABLE IF NOT EXISTS processed_rows (
            row_index    INTEGER PRIMARY KEY,
            status       TEXT NOT NULL,
            sentimen     TEXT,
            skor         REAL,
            ringkasan    TEXT,
            token_used   INTEGER,
            processed_at TEXT NOT NULL
        );
        CREATE INDEX IF NOT EXISTS idx_status ON processed_rows(status);

        CREATE TABLE IF NOT EXISTS budget_log (
            checkpoint_time    TEXT NOT NULL,
            total_tokens       INTEGER NOT NULL,
            estimated_cost_usd REAL NOT NULL
        );
    """

    FINAL_STATUSES = ("SUCCESS", "SUCCESS_FALLBACK", "FAILED_PERMANENT")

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
        assert self._conn is not None
        placeholders = ",".join("?" * len(self.FINAL_STATUSES))
        cursor = await self._conn.execute(
            f"SELECT row_index FROM processed_rows WHERE status IN ({placeholders})",
            self.FINAL_STATUSES,
        )
        rows = await cursor.fetchall()
        await cursor.close()
        return {r[0] for r in rows}

    async def upsert_row(
        self,
        row_index: int,
        status: str,
        sentimen: Optional[str],
        skor: Optional[float],
        ringkasan: Optional[str],
        token_used: Optional[int],
    ) -> None:
        assert self._conn is not None
        await self._conn.execute(
            """
            INSERT INTO processed_rows
                (row_index, status, sentimen, skor, ringkasan, token_used, processed_at)
            VALUES (?, ?, ?, ?, ?, ?, ?)
            ON CONFLICT(row_index) DO UPDATE SET
                status=excluded.status,
                sentimen=excluded.sentimen,
                skor=excluded.skor,
                ringkasan=excluded.ringkasan,
                token_used=excluded.token_used,
                processed_at=excluded.processed_at
            """,
            (
                row_index,
                status,
                sentimen,
                skor,
                ringkasan,
                token_used,
                datetime.now(timezone.utc).isoformat(),
            ),
        )
        await self._conn.commit()

    async def log_budget_checkpoint(
        self, total_tokens: int, estimated_cost_usd: float
    ) -> None:
        assert self._conn is not None
        await self._conn.execute(
            "INSERT INTO budget_log (checkpoint_time, total_tokens, estimated_cost_usd) "
            "VALUES (?, ?, ?)",
            (
                datetime.now(timezone.utc).isoformat(),
                int(total_tokens),
                float(estimated_cost_usd),
            ),
        )
        await self._conn.commit()

    async def fetch_all_results(self) -> Dict[int, dict]:
        assert self._conn is not None
        cursor = await self._conn.execute(
            "SELECT row_index, status, sentimen, skor, ringkasan, token_used "
            "FROM processed_rows"
        )
        rows = await cursor.fetchall()
        await cursor.close()
        return {
            r[0]: {
                "status_proses": r[1],
                "sentimen": r[2],
                "skor_sentimen": r[3],
                "ringkasan_ai": r[4],
                "token_used": r[5],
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

    async def total_tokens_used(self) -> int:
        assert self._conn is not None
        cursor = await self._conn.execute(
            "SELECT COALESCE(SUM(token_used), 0) FROM processed_rows"
        )
        row = await cursor.fetchone()
        await cursor.close()
        return int(row[0] if row else 0)
