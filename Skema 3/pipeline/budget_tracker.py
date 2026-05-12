"""
BudgetTracker
-------------
Memantau biaya kumulatif Grok API dengan dua mode:

1) ESTIMASI PRA-REQUEST
   - Berdasarkan panjang teks input (char/token rasio dari config)
   - Dipakai untuk pre-check sebelum mengirim request

2) AKTUAL POST-RESPONSE
   - Dari field `usage.prompt_tokens` dan `usage.completion_tokens` di response
   - Inilah angka yang dipakai untuk pengambilan keputusan WARNING / HALT

Persistence:
  - File JSON (`budget_tracker.json`) di-flush setiap N request (default 100)
  - Saat startup, file otomatis dibaca → bisa lanjut tracking lintas run

Threshold:
  - warning_threshold_usd: log WARNING ke stderr (sekali per ambang)
  - hard_limit_usd: set `must_halt=True`. BatchProcessor akan menghentikan
    proses dan minta konfirmasi user via callback.
"""

from __future__ import annotations

import asyncio
import json
import logging
import sys
import time
from dataclasses import asdict, dataclass, field
from pathlib import Path
from typing import Optional

logger = logging.getLogger(__name__)


@dataclass
class BudgetState:
    total_input_tokens: int = 0
    total_output_tokens: int = 0
    total_requests: int = 0
    estimated_cost_usd: float = 0.0
    started_at: float = field(default_factory=time.time)
    updated_at: float = field(default_factory=time.time)


class BudgetTracker:
    def __init__(
        self,
        state_file: str,
        price_per_million_input_usd: float,
        price_per_million_output_usd: float,
        warning_threshold_usd: float,
        hard_limit_usd: float,
        total_credit_usd: float,
        persist_every_n_requests: int = 100,
    ) -> None:
        self._state_file = Path(state_file)
        self._price_in = price_per_million_input_usd
        self._price_out = price_per_million_output_usd
        self._warn = warning_threshold_usd
        self._hard = hard_limit_usd
        self._total_credit = total_credit_usd
        self._persist_every = max(1, persist_every_n_requests)
        self._lock = asyncio.Lock()
        self._warning_emitted = False
        self.must_halt = False
        self._state = self._load_state()

    # ------------------------------------------------------------------
    # Persistence
    # ------------------------------------------------------------------
    def _load_state(self) -> BudgetState:
        if not self._state_file.exists():
            return BudgetState()
        try:
            data = json.loads(self._state_file.read_text(encoding="utf-8"))
            state = BudgetState(**{k: data[k] for k in data if k in BudgetState.__annotations__})
            logger.info(
                "BudgetTracker resumed: $%.4f, %d tokens, %d req",
                state.estimated_cost_usd,
                state.total_input_tokens + state.total_output_tokens,
                state.total_requests,
            )
            return state
        except (json.JSONDecodeError, KeyError, TypeError) as e:
            logger.warning("Gagal load budget state (%s); mulai dari 0.", e)
            return BudgetState()

    async def _flush(self) -> None:
        self._state.updated_at = time.time()
        tmp = self._state_file.with_suffix(self._state_file.suffix + ".tmp")
        tmp.write_text(
            json.dumps(asdict(self._state), indent=2),
            encoding="utf-8",
        )
        tmp.replace(self._state_file)

    # ------------------------------------------------------------------
    # Estimation helpers
    # ------------------------------------------------------------------
    @staticmethod
    def estimate_tokens(text: str, chars_per_token: int = 4) -> int:
        """Estimasi kasar 1 token ≈ 4 karakter."""
        if not text:
            return 0
        return max(1, len(text) // max(1, chars_per_token))

    def estimate_cost_usd(self, input_tokens: int, output_tokens: int) -> float:
        return (
            input_tokens * self._price_in / 1_000_000
            + output_tokens * self._price_out / 1_000_000
        )

    # ------------------------------------------------------------------
    # Recording actual usage
    # ------------------------------------------------------------------
    async def record_usage(
        self, input_tokens: int, output_tokens: int
    ) -> None:
        """Catat usage aktual dari `usage` field Grok response."""
        async with self._lock:
            self._state.total_input_tokens += int(input_tokens)
            self._state.total_output_tokens += int(output_tokens)
            self._state.total_requests += 1
            self._state.estimated_cost_usd = self.estimate_cost_usd(
                self._state.total_input_tokens, self._state.total_output_tokens
            )
            self._check_thresholds_locked()
            if self._state.total_requests % self._persist_every == 0:
                await self._flush()

    def _check_thresholds_locked(self) -> None:
        cost = self._state.estimated_cost_usd
        if cost >= self._hard and not self.must_halt:
            self.must_halt = True
            msg = (
                f"\n[BUDGET HALT] Estimasi biaya ${cost:.4f} "
                f">= hard_limit ${self._hard:.2f}. "
                f"Pipeline akan dihentikan dan meminta konfirmasi user.\n"
            )
            print(msg, file=sys.stderr, flush=True)
            logger.error(msg.strip())
        elif cost >= self._warn and not self._warning_emitted:
            self._warning_emitted = True
            msg = (
                f"\n[BUDGET WARNING] Estimasi biaya ${cost:.4f} "
                f">= ambang ${self._warn:.2f} "
                f"(hard_limit ${self._hard:.2f}, kredit total ${self._total_credit:.2f}).\n"
            )
            print(msg, file=sys.stderr, flush=True)
            logger.warning(msg.strip())

    # ------------------------------------------------------------------
    # Halt acknowledgement
    # ------------------------------------------------------------------
    def clear_halt_after_user_confirmation(self, raise_limit_to_usd: Optional[float] = None) -> None:
        """Dipanggil setelah user mengkonfirmasi melanjutkan."""
        self.must_halt = False
        if raise_limit_to_usd is not None:
            self._hard = float(raise_limit_to_usd)
            logger.warning("hard_limit dinaikkan menjadi $%.2f", self._hard)

    # ------------------------------------------------------------------
    # Snapshots
    # ------------------------------------------------------------------
    def snapshot(self) -> dict:
        cost = self._state.estimated_cost_usd
        return {
            "total_requests": self._state.total_requests,
            "input_tokens": self._state.total_input_tokens,
            "output_tokens": self._state.total_output_tokens,
            "total_tokens": self._state.total_input_tokens + self._state.total_output_tokens,
            "estimated_cost_usd": round(cost, 6),
            "remaining_budget_usd": round(self._total_credit - cost, 6),
            "warning_threshold_usd": self._warn,
            "hard_limit_usd": self._hard,
            "must_halt": self.must_halt,
        }

    async def force_flush(self) -> None:
        async with self._lock:
            await self._flush()
