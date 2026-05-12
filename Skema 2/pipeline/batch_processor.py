"""
BatchProcessor
--------------
Mengorkestrasi pemrosesan asinkron:

  1. Filter row yang sudah ada di CheckpointDB (resume support)
  2. Iterasi batch (default 100)
  3. Untuk tiap row: jalankan worker async dibatasi Semaphore
  4. Layer fallback (judul + deskripsi saja) → status FALLBACK
  5. Tandai FAILED_PERMANENT jika fallback gagal
  6. Tulis hasil ke CheckpointDB segera (atomic per row)
  7. Update Monitor untuk progress bar dan summary
"""

from __future__ import annotations

import asyncio
import logging
import random
from typing import Any, Dict, List

import pandas as pd

from .api_key_manager import ApiKeyManager
from .checkpoint_db import CheckpointDB
from .error_logger import ErrorLogger
from .gemini_async_client import GeminiAsyncClient
from .monitor import Monitor

logger = logging.getLogger(__name__)


class BatchProcessor:
    def __init__(
        self,
        df: pd.DataFrame,
        client: GeminiAsyncClient,
        db: CheckpointDB,
        err_logger: ErrorLogger,
        monitor: Monitor,
        key_manager: ApiKeyManager,
        batch_size: int,
        concurrency: int,
        jitter_min: float,
        jitter_max: float,
    ) -> None:
        self._df = df
        self._client = client
        self._db = db
        self._err = err_logger
        self._monitor = monitor
        self._km = key_manager
        self._batch_size = batch_size
        self._sem = asyncio.Semaphore(concurrency)
        self._jitter_min = jitter_min
        self._jitter_max = jitter_max

    # ------------------------------------------------------------------
    # Worker per row
    # ------------------------------------------------------------------
    async def _process_row(self, row_index: int, row: Dict[str, Any]) -> None:
        async with self._sem:
            # Jitter agar tidak meledak serentak
            await asyncio.sleep(random.uniform(self._jitter_min, self._jitter_max))

            # === Level 1+2: prompt normal ===
            result = await self._client.analyze(row_index, row)
            if result is not None:
                await self._db.upsert(
                    row_index=row_index,
                    status="SUCCESS",
                    sentimen=result.sentimen,
                    skor=result.skor,
                    ringkasan=result.ringkasan,
                )
                self._monitor.update("SUCCESS")
                return

            # === Level 3: fallback prompt (judul+deskripsi saja) ===
            logger.info("Row %d: fallback prompt", row_index)
            result_fb = await self._client.analyze_fallback(row_index, row)
            if result_fb is not None:
                await self._db.upsert(
                    row_index=row_index,
                    status="FALLBACK",
                    sentimen=result_fb.sentimen,
                    skor=result_fb.skor,
                    ringkasan=result_fb.ringkasan,
                )
                self._monitor.update("FALLBACK")
                return

            # === Level 4: FAILED_PERMANENT ===
            logger.warning("Row %d: FAILED_PERMANENT setelah fallback", row_index)
            await self._err.log(
                row_index, None, "FAILED_PERMANENT",
                "Semua layer retry+rotate+fallback gagal",
            )
            await self._db.upsert(
                row_index=row_index,
                status="FAILED_PERMANENT",
                sentimen=None,
                skor=None,
                ringkasan=None,
            )
            self._monitor.update("FAILED_PERMANENT")

    # ------------------------------------------------------------------
    # Driver
    # ------------------------------------------------------------------
    async def run(self) -> None:
        processed = await self._db.get_processed_indices()
        all_indices = list(range(len(self._df)))
        pending: List[int] = [i for i in all_indices if i not in processed]

        logger.info(
            "Total %d baris | sudah diproses: %d | pending: %d",
            len(all_indices),
            len(processed),
            len(pending),
        )
        if not pending:
            return

        # Iterasi batch
        for start in range(0, len(pending), self._batch_size):
            chunk = pending[start : start + self._batch_size]
            tasks = []
            for idx in chunk:
                row = self._df.iloc[idx].to_dict()
                tasks.append(asyncio.create_task(self._process_row(idx, row)))
            await asyncio.gather(*tasks, return_exceptions=False)
