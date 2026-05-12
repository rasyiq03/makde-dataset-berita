"""
Monitor (CLI dashboard)
-----------------------
Tipis di atas tqdm. Track counter:
  - success / fallback / failed
  - cumulative completed
Print summary setiap N baris.
"""

from __future__ import annotations

import logging
from dataclasses import dataclass, field
from typing import Optional

from tqdm import tqdm

from .api_key_manager import ApiKeyManager

logger = logging.getLogger(__name__)


@dataclass
class RunStats:
    success: int = 0
    fallback: int = 0
    failed: int = 0
    last_summary_at: int = 0

    @property
    def total_completed(self) -> int:
        return self.success + self.fallback + self.failed


class Monitor:
    def __init__(
        self,
        total: int,
        initial: int,
        summary_every_n: int,
        key_manager: ApiKeyManager,
    ) -> None:
        self._km = key_manager
        self._summary_every_n = summary_every_n
        self.stats = RunStats()
        self._pbar: Optional[tqdm] = tqdm(
            total=total,
            initial=initial,
            unit="row",
            desc="Sentiment",
            dynamic_ncols=True,
        )

    def update(self, status: str) -> None:
        if status == "SUCCESS":
            self.stats.success += 1
        elif status == "FALLBACK":
            self.stats.fallback += 1
        else:
            self.stats.failed += 1
        if self._pbar:
            self._pbar.update(1)
            self._pbar.set_postfix(
                ok=self.stats.success,
                fb=self.stats.fallback,
                fail=self.stats.failed,
                refresh=False,
            )
        if (
            self.stats.total_completed - self.stats.last_summary_at
            >= self._summary_every_n
        ):
            self.stats.last_summary_at = self.stats.total_completed
            self._print_summary()

    def _print_summary(self) -> None:
        snap = self._km.snapshot()
        most_used = self._km.most_used_key() or "N/A"
        msg = (
            f"\n[SUMMARY @ {self.stats.total_completed} rows] "
            f"success={self.stats.success} "
            f"fallback={self.stats.fallback} "
            f"failed={self.stats.failed} | "
            f"keys_exhausted={snap['exhausted']}/{snap['total_keys']} | "
            f"most_used={most_used}"
        )
        if self._pbar:
            self._pbar.write(msg)
        else:
            print(msg)

    def close(self) -> None:
        if self._pbar:
            self._pbar.close()
            self._pbar = None
