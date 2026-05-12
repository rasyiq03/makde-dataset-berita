"""
Monitor (CLI + JSONL)
---------------------
Progress bar via tqdm. Setiap N row, cetak ringkasan ke stdout DAN append
satu baris JSON ke `monitoring_log.jsonl` agar bisa dianalisis ulang.
"""

from __future__ import annotations

import asyncio
import json
import logging
from dataclasses import dataclass
from datetime import datetime, timezone
from pathlib import Path
from typing import Optional

from tqdm import tqdm

from .budget_tracker import BudgetTracker

logger = logging.getLogger(__name__)


@dataclass
class RunStats:
    success: int = 0
    fallback: int = 0
    failed: int = 0
    last_summary_at: int = 0

    @property
    def total(self) -> int:
        return self.success + self.fallback + self.failed


class Monitor:
    def __init__(
        self,
        total: int,
        initial: int,
        summary_every_n: int,
        jsonl_path: str,
        budget: BudgetTracker,
    ) -> None:
        self._budget = budget
        self._summary_every_n = summary_every_n
        self._jsonl = Path(jsonl_path)
        self._jsonl.parent.mkdir(parents=True, exist_ok=True)
        self._lock = asyncio.Lock()
        self.stats = RunStats()
        self._pbar: Optional[tqdm] = tqdm(
            total=total,
            initial=initial,
            unit="row",
            desc="Sentimen",
            dynamic_ncols=True,
        )

    async def update(self, status: str) -> None:
        if status == "SUCCESS":
            self.stats.success += 1
        elif status == "SUCCESS_FALLBACK":
            self.stats.fallback += 1
        else:
            self.stats.failed += 1
        if self._pbar:
            self._pbar.update(1)
            snap = self._budget.snapshot()
            self._pbar.set_postfix(
                ok=self.stats.success,
                fb=self.stats.fallback,
                fail=self.stats.failed,
                cost=f"${snap['estimated_cost_usd']:.2f}",
                refresh=False,
            )
        if self.stats.total - self.stats.last_summary_at >= self._summary_every_n:
            self.stats.last_summary_at = self.stats.total
            await self._emit_summary()

    async def _emit_summary(self) -> None:
        snap = self._budget.snapshot()
        record = {
            "timestamp": datetime.now(timezone.utc).isoformat(),
            "selesai": self.stats.total,
            "berhasil": self.stats.success,
            "fallback": self.stats.fallback,
            "gagal": self.stats.failed,
            "estimasi_biaya_saat_ini_usd": snap["estimated_cost_usd"],
            "sisa_budget_usd": snap["remaining_budget_usd"],
            "total_tokens": snap["total_tokens"],
            "total_requests": snap["total_requests"],
        }
        line = json.dumps(record, ensure_ascii=False)
        async with self._lock:
            with self._jsonl.open("a", encoding="utf-8") as f:
                f.write(line + "\n")
        msg = (
            f"\n[SUMMARY @ {record['selesai']} rows] "
            f"ok={record['berhasil']} fb={record['fallback']} fail={record['gagal']} | "
            f"cost=${record['estimasi_biaya_saat_ini_usd']:.4f} "
            f"sisa=${record['sisa_budget_usd']:.2f}"
        )
        if self._pbar:
            self._pbar.write(msg)
        else:
            print(msg)

    def close(self) -> None:
        if self._pbar:
            self._pbar.close()
            self._pbar = None
