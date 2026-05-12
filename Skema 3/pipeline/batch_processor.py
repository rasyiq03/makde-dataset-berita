"""
BatchProcessor — orkestrasi async dengan:
  - asyncio.Semaphore(concurrency)
  - Iterasi per batch (default 200) dengan delay 0.5s antar batch
  - Fallback prompt jika prompt utama mengembalikan None
  - Circuit breaker: setelah N fallback berturut-turut gagal → tidur 5 menit
  - Pre-check BudgetTracker.must_halt sebelum tiap batch
  - Setiap N request (persist_every) → flush budget_tracker.json + log ke DB
"""

from __future__ import annotations

import asyncio
import logging
from typing import Any, Awaitable, Callable, Dict, List

import pandas as pd

from .budget_tracker import BudgetTracker
from .checkpoint_db import CheckpointDB
from .grok_async_client import GrokAsyncClient
from .monitor import Monitor

logger = logging.getLogger(__name__)

HaltConfirm = Callable[[BudgetTracker], Awaitable[bool]]


class BatchProcessor:
    def __init__(
        self,
        df: pd.DataFrame,
        client: GrokAsyncClient,
        db: CheckpointDB,
        monitor: Monitor,
        budget: BudgetTracker,
        batch_size: int,
        concurrency: int,
        inter_batch_delay: float,
        fallback_failure_limit: int,
        fallback_pause_seconds: float,
        on_halt: HaltConfirm,
    ) -> None:
        self._df = df
        self._client = client
        self._db = db
        self._monitor = monitor
        self._budget = budget
        self._batch_size = batch_size
        self._sem = asyncio.Semaphore(concurrency)
        self._inter_batch_delay = inter_batch_delay
        self._fail_limit = fallback_failure_limit
        self._pause_sec = fallback_pause_seconds
        self._on_halt = on_halt
        self._consecutive_fallback_failures = 0
        self._fb_lock = asyncio.Lock()

    # ------------------------------------------------------------------
    async def _process_row(self, row_index: int, row: Dict[str, Any]) -> None:
        async with self._sem:
            # Coba prompt utama
            result = await self._client.call(row)
            if result is not None:
                async with self._fb_lock:
                    self._consecutive_fallback_failures = 0
                await self._db.upsert_row(
                    row_index=row_index,
                    status="SUCCESS",
                    sentimen=result.sentimen,
                    skor=result.skor,
                    ringkasan=result.ringkasan,
                    token_used=result.total_tokens,
                )
                await self._monitor.update("SUCCESS")
                return

            # Fallback: judul + deskripsi saja
            logger.info("Row %d: jalur fallback", row_index)
            fb = await self._client.call_fallback(row)
            if fb is not None:
                async with self._fb_lock:
                    self._consecutive_fallback_failures = 0
                await self._db.upsert_row(
                    row_index=row_index,
                    status="SUCCESS_FALLBACK",
                    sentimen=fb.sentimen,
                    skor=fb.skor,
                    ringkasan=fb.ringkasan,
                    token_used=fb.total_tokens,
                )
                await self._monitor.update("SUCCESS_FALLBACK")
                return

            # Fallback juga gagal → FAILED_PERMANENT + circuit breaker
            async with self._fb_lock:
                self._consecutive_fallback_failures += 1
                trigger = self._consecutive_fallback_failures >= self._fail_limit
                if trigger:
                    self._consecutive_fallback_failures = 0
            await self._db.upsert_row(
                row_index=row_index,
                status="FAILED_PERMANENT",
                sentimen=None,
                skor=None,
                ringkasan=None,
                token_used=0,
            )
            await self._monitor.update("FAILED_PERMANENT")

            if trigger:
                logger.error(
                    "%d fallback gagal berturut-turut → tidur %.0f detik.",
                    self._fail_limit, self._pause_sec,
                )
                await asyncio.sleep(self._pause_sec)

    # ------------------------------------------------------------------
    async def run(self) -> None:
        processed = await self._db.get_processed_indices()
        all_idx = list(range(len(self._df)))
        pending: List[int] = [i for i in all_idx if i not in processed]
        logger.info(
            "Total %d | sudah diproses %d | pending %d",
            len(all_idx), len(processed), len(pending),
        )
        if not pending:
            return

        for start in range(0, len(pending), self._batch_size):
            # Pre-check budget
            if self._budget.must_halt:
                logger.error("Budget halt aktif — minta konfirmasi user.")
                ok = await self._on_halt(self._budget)
                if not ok:
                    logger.error("User membatalkan. Berhenti.")
                    return
                self._budget.clear_halt_after_user_confirmation()

            chunk = pending[start : start + self._batch_size]
            tasks = [
                asyncio.create_task(
                    self._process_row(idx, self._df.iloc[idx].to_dict())
                )
                for idx in chunk
            ]
            await asyncio.gather(*tasks, return_exceptions=False)

            # Checkpoint budget ke DB
            snap = self._budget.snapshot()
            await self._db.log_budget_checkpoint(
                total_tokens=snap["total_tokens"],
                estimated_cost_usd=snap["estimated_cost_usd"],
            )
            await self._budget.force_flush()

            # Delay antar batch (bukan antar request)
            if start + self._batch_size < len(pending):
                await asyncio.sleep(self._inter_batch_delay)
