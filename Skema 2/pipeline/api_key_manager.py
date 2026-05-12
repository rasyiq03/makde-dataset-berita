"""
ApiKeyManager
-------------
Mengelola pool API key Gemini dengan:
- Round-robin rotation thread-safe (asyncio.Lock)
- Token-bucket per key untuk kontrol RPM presisi
- Cooldown otomatis saat 429 / quota exceeded
- Early-rotation saat key mencapai rpm_safe_threshold (default 80% RPM)
- Saat semua key exhausted, caller akan tidur sampai cooldown terdekat selesai
"""

from __future__ import annotations

import asyncio
import logging
import os
import time
from dataclasses import dataclass, field
from datetime import datetime, timezone
from pathlib import Path
from typing import List, Optional

logger = logging.getLogger(__name__)


@dataclass
class _KeyState:
    """Internal state untuk satu API key."""
    key: str
    rpm_limit: int
    # Token bucket
    tokens: float = field(init=False)
    last_refill_ts: float = field(default_factory=time.monotonic)
    # Telemetry
    request_count_today: int = 0
    request_count_total: int = 0
    failure_count: int = 0
    # Cooldown / exhaustion
    is_exhausted: bool = False
    cooldown_until: float = 0.0  # monotonic timestamp

    def __post_init__(self) -> None:
        self.tokens = float(self.rpm_limit)

    @property
    def masked(self) -> str:
        if len(self.key) <= 8:
            return "***"
        return f"{self.key[:4]}...{self.key[-4:]}"

    def refill(self) -> None:
        """Refill token bucket berdasarkan elapsed time."""
        now = time.monotonic()
        elapsed = now - self.last_refill_ts
        if elapsed <= 0:
            return
        refill_amount = elapsed * (self.rpm_limit / 60.0)
        self.tokens = min(float(self.rpm_limit), self.tokens + refill_amount)
        self.last_refill_ts = now

    def is_available(self, safe_threshold: float) -> bool:
        """Tersedia jika tidak cooldown, tidak exhausted, dan token > (1-threshold)*limit."""
        now = time.monotonic()
        if self.is_exhausted and now >= self.cooldown_until:
            # Recover dari cooldown
            self.is_exhausted = False
            self.cooldown_until = 0.0
            self.tokens = float(self.rpm_limit)
        if self.is_exhausted:
            return False
        self.refill()
        # Early-rotate: kalau token tersisa < (1 - 0.8) * limit = 20% limit
        min_tokens = (1.0 - safe_threshold) * self.rpm_limit
        return self.tokens > min_tokens

    def consume(self) -> None:
        self.refill()
        self.tokens = max(0.0, self.tokens - 1.0)
        self.request_count_today += 1
        self.request_count_total += 1

    def mark_exhausted(self, cooldown_seconds: int) -> None:
        self.is_exhausted = True
        self.cooldown_until = time.monotonic() + cooldown_seconds
        self.failure_count += 1


class ApiKeyManager:
    """Pool manager. Aman dipakai dari banyak coroutine."""

    def __init__(
        self,
        keys: List[str],
        rpm_limit_per_key: int = 15,
        rpm_safe_threshold: float = 0.8,
        cooldown_seconds: int = 60,
    ) -> None:
        if not keys:
            raise ValueError("Minimal satu API key wajib disediakan.")
        self._states: List[_KeyState] = [
            _KeyState(key=k.strip(), rpm_limit=rpm_limit_per_key)
            for k in keys
            if k and k.strip()
        ]
        if not self._states:
            raise ValueError("Semua API key kosong setelah trimming.")
        self._rpm_safe_threshold = rpm_safe_threshold
        self._cooldown_seconds = cooldown_seconds
        self._cursor = 0
        self._lock = asyncio.Lock()
        self._usage_by_key: dict[str, int] = {s.key: 0 for s in self._states}

    @classmethod
    def from_environment(
        cls,
        env_var: str = "GEMINI_API_KEYS",
        fallback_file: str = "api_keys.txt",
        **kwargs,
    ) -> "ApiKeyManager":
        """Baca key dari env GEMINI_API_KEYS (koma) atau dari file api_keys.txt."""
        keys: List[str] = []
        raw = os.environ.get(env_var, "").strip()
        if raw:
            keys = [k.strip() for k in raw.split(",") if k.strip()]
            logger.info("Memuat %d key dari env %s", len(keys), env_var)
        else:
            path = Path(fallback_file)
            if path.exists():
                keys = [
                    line.strip()
                    for line in path.read_text(encoding="utf-8").splitlines()
                    if line.strip() and not line.strip().startswith("#")
                ]
                logger.info("Memuat %d key dari file %s", len(keys), fallback_file)
            else:
                raise FileNotFoundError(
                    f"Tidak menemukan env {env_var} maupun file {fallback_file}. "
                    "Sediakan minimal satu sumber API key."
                )
        return cls(keys=keys, **kwargs)

    @property
    def total_keys(self) -> int:
        return len(self._states)

    async def acquire(self) -> _KeyState:
        """
        Ambil key yang tersedia. Jika semua exhausted, tidur sampai cooldown terdekat
        selesai, lalu coba lagi. TIDAK pernah meraise — hanya mungkin tertunda.
        """
        while True:
            async with self._lock:
                n = len(self._states)
                for _ in range(n):
                    state = self._states[self._cursor]
                    self._cursor = (self._cursor + 1) % n
                    if state.is_available(self._rpm_safe_threshold):
                        state.consume()
                        self._usage_by_key[state.key] += 1
                        return state
                # Semua tidak tersedia → cari cooldown terdekat
                now = time.monotonic()
                future_cooldowns = [
                    s.cooldown_until - now
                    for s in self._states
                    if s.is_exhausted and s.cooldown_until > now
                ]
                if future_cooldowns:
                    wait_for = max(0.5, min(future_cooldowns))
                else:
                    # Semua kehabisan token tapi belum cooldown formal → tunggu refill 1 token
                    slowest = min(self._states, key=lambda s: s.tokens)
                    refill_rate = slowest.rpm_limit / 60.0
                    needed = max(0.0, 1.0 - slowest.tokens)
                    wait_for = max(0.5, needed / refill_rate if refill_rate else 1.0)
            logger.warning(
                "Semua %d key sibuk/exhausted. Menunggu %.2f detik...",
                len(self._states),
                wait_for,
            )
            await asyncio.sleep(wait_for)

    async def report_quota_error(self, state: _KeyState) -> None:
        """Panggil ketika dapat 429 / quota exceeded."""
        async with self._lock:
            state.mark_exhausted(self._cooldown_seconds)
            logger.warning(
                "Key %s ditandai EXHAUSTED. Cooldown %ds.",
                state.masked,
                self._cooldown_seconds,
            )

    async def report_generic_failure(self, state: _KeyState) -> None:
        """Failure non-quota; tidak menandai exhausted, hanya counter."""
        async with self._lock:
            state.failure_count += 1

    def snapshot(self) -> dict:
        """Untuk monitoring dashboard."""
        now = time.monotonic()
        return {
            "total_keys": len(self._states),
            "exhausted": sum(1 for s in self._states if s.is_exhausted),
            "keys": [
                {
                    "masked": s.masked,
                    "requests": s.request_count_total,
                    "failures": s.failure_count,
                    "tokens_left": round(s.tokens, 2),
                    "is_exhausted": s.is_exhausted,
                    "cooldown_remaining": max(0.0, round(s.cooldown_until - now, 1)),
                }
                for s in self._states
            ],
            "usage_by_key": dict(self._usage_by_key),
            "snapshot_at": datetime.now(timezone.utc).isoformat(),
        }

    def most_used_key(self) -> Optional[str]:
        if not self._usage_by_key:
            return None
        top = max(self._usage_by_key.items(), key=lambda kv: kv[1])
        masked = top[0][:4] + "..." + top[0][-4:] if len(top[0]) > 8 else "***"
        return f"{masked} ({top[1]} req)"
