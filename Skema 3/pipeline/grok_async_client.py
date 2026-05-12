"""
GrokAsyncClient
---------------
Wrapper aiohttp untuk Grok chat/completions (OpenAI-compatible).

Strategi retry per kategori error (spec #5):
    HTTP 429              : exponential backoff (5, 10, 20, 40, 80), max 5x
    HTTP 5xx              : delay tetap 10s, max 3x
    HTTP 400              : pangkas input 50%, max 2x
    Connection error      : delay 5s, max 3x
    Semua habis → return None (caller akan trigger FALLBACK)

Output JSON dipaksa via `response_format={"type":"json_object"}`. Jika model
tetap "bocor" markdown / teks, parse fallback dengan regex.
"""

from __future__ import annotations

import asyncio
import json
import logging
import re
from dataclasses import dataclass
from typing import Any, Dict, Optional, Tuple

import aiohttp

from .budget_tracker import BudgetTracker
from .prompt_builder import build_user_prompt, build_fallback_user_prompt

logger = logging.getLogger(__name__)


@dataclass
class GrokResult:
    sentimen: str
    skor: float
    ringkasan: str
    relevan: bool
    input_tokens: int
    output_tokens: int

    @property
    def total_tokens(self) -> int:
        return self.input_tokens + self.output_tokens


# ---------------------------------------------------------------------------
# Tolerant JSON parsing
# ---------------------------------------------------------------------------
_JSON_BLOCK = re.compile(r"\{.*\}", re.DOTALL)


def _parse_response_text(text: str) -> Dict[str, Any]:
    if not text:
        raise ValueError("Empty model output")
    t = text.strip()
    if t.startswith("```"):
        t = re.sub(r"^```(?:json)?", "", t).strip()
        t = re.sub(r"```$", "", t).strip()
    try:
        return json.loads(t)
    except json.JSONDecodeError:
        m = _JSON_BLOCK.search(t)
        if m:
            return json.loads(m.group(0))  # may raise — caller handles
        raise


def _normalize(data: Dict[str, Any], input_tokens: int, output_tokens: int) -> GrokResult:
    s = str(data.get("sentimen", "Netral")).strip().capitalize()
    if s not in {"Positif", "Negatif", "Netral"}:
        sl = s.lower()
        s = "Positif" if sl.startswith("pos") else "Negatif" if sl.startswith("neg") else "Netral"
    try:
        skor = float(data.get("skor", 0))
    except (TypeError, ValueError):
        skor = 0.0
    if skor < -1: skor = -1.0
    if skor > 1:  skor = 1.0
    ringkasan = str(data.get("ringkasan", "")).strip()[:600]
    relevan = bool(data.get("relevan", True))
    return GrokResult(
        sentimen=s,
        skor=skor,
        ringkasan=ringkasan,
        relevan=relevan,
        input_tokens=int(input_tokens),
        output_tokens=int(output_tokens),
    )


# ---------------------------------------------------------------------------
# Client
# ---------------------------------------------------------------------------
class GrokAsyncClient:
    def __init__(
        self,
        session: aiohttp.ClientSession,
        api_key: str,
        endpoint: str,
        model: str,
        request_timeout: int,
        system_prompt: str,
        max_input_tokens: int,
        chars_per_token: int,
        retry_cfg: Dict[str, Any],
        budget: BudgetTracker,
    ) -> None:
        self._session = session
        self._api_key = api_key
        self._endpoint = endpoint
        self._model = model
        self._timeout = aiohttp.ClientTimeout(total=request_timeout)
        self._system_prompt = system_prompt
        self._max_input_tokens = max_input_tokens
        self._chars_per_token = chars_per_token
        self._rcfg = retry_cfg
        self._budget = budget
        self._headers = {
            "Authorization": f"Bearer {api_key}",
            "Content-Type": "application/json",
        }

    # ------------------------------------------------------------------
    # HTTP execution
    # ------------------------------------------------------------------
    async def _send(self, user_prompt: str) -> Tuple[str, int, int]:
        """Sekali kirim. Return (raw_text, input_tokens, output_tokens).
        Raise aiohttp.ClientResponseError untuk 4xx/5xx."""
        payload = {
            "model": self._model,
            "messages": [
                {"role": "system", "content": self._system_prompt},
                {"role": "user", "content": user_prompt},
            ],
            "temperature": 0.2,
            "response_format": {"type": "json_object"},
        }
        async with self._session.post(
            self._endpoint, headers=self._headers, json=payload, timeout=self._timeout
        ) as resp:
            body = await resp.text()
            if resp.status >= 400:
                raise aiohttp.ClientResponseError(
                    resp.request_info,
                    resp.history,
                    status=resp.status,
                    message=body[:500],
                    headers=resp.headers,
                )
            data = json.loads(body)
            text = data["choices"][0]["message"]["content"]
            usage = data.get("usage") or {}
            in_t = int(usage.get("prompt_tokens", 0))
            out_t = int(usage.get("completion_tokens", 0))
            return text, in_t, out_t

    # ------------------------------------------------------------------
    # High-level: 4-tier retry
    # ------------------------------------------------------------------
    async def call(self, row: Dict[str, Any]) -> Optional[GrokResult]:
        """Coba normal prompt dengan retry penuh. Return None bila semua gagal."""
        prompt = build_user_prompt(
            row, self._max_input_tokens, self._chars_per_token
        )
        return await self._call_with_retry(prompt)

    async def call_fallback(self, row: Dict[str, Any]) -> Optional[GrokResult]:
        """Prompt fallback: hanya judul + deskripsi."""
        prompt = build_fallback_user_prompt(
            row, self._max_input_tokens, self._chars_per_token
        )
        return await self._call_with_retry(prompt)

    async def _call_with_retry(self, prompt: str) -> Optional[GrokResult]:
        cfg = self._rcfg
        rl_max = cfg["rate_limit_429"]["max_attempts"]
        rl_base = cfg["rate_limit_429"]["base_delay_seconds"]
        srv_max = cfg["server_error_5xx"]["max_attempts"]
        srv_delay = cfg["server_error_5xx"]["delay_seconds"]
        br_max = cfg["bad_request_400"]["max_attempts"]
        br_shrink = cfg["bad_request_400"]["shrink_factor"]
        conn_max = cfg["connection_error"]["max_attempts"]
        conn_delay = cfg["connection_error"]["delay_seconds"]

        rl_n = srv_n = br_n = conn_n = 0
        current_prompt = prompt

        while True:
            try:
                raw, in_t, out_t = await self._send(current_prompt)
                await self._budget.record_usage(in_t, out_t)
                try:
                    data = _parse_response_text(raw)
                except (json.JSONDecodeError, ValueError) as e:
                    logger.warning("Output bukan JSON valid: %s; raw=%r", e, raw[:200])
                    return None
                return _normalize(data, in_t, out_t)

            except aiohttp.ClientResponseError as e:
                status = e.status
                if status == 429:
                    rl_n += 1
                    if rl_n > rl_max:
                        logger.error("429 retry habis (%d/%d) — menyerah.", rl_n, rl_max)
                        return None
                    delay = rl_base * (2 ** (rl_n - 1))
                    logger.warning("429 #%d/%d — backoff %.1fs", rl_n, rl_max, delay)
                    await asyncio.sleep(delay)
                    continue
                if 500 <= status < 600:
                    srv_n += 1
                    if srv_n > srv_max:
                        logger.error("5xx retry habis (%d/%d).", srv_n, srv_max)
                        return None
                    logger.warning("HTTP %d #%d/%d — delay %.1fs", status, srv_n, srv_max, srv_delay)
                    await asyncio.sleep(srv_delay)
                    continue
                if status == 400:
                    br_n += 1
                    if br_n > br_max:
                        logger.error("400 retry habis; prompt mungkin invalid.")
                        return None
                    # Shrink prompt by factor (re-truncate user content portion)
                    current_prompt = self._shrink_prompt(current_prompt, br_shrink)
                    logger.warning("HTTP 400 #%d/%d — pangkas %.0f%%",
                                   br_n, br_max, (1 - br_shrink) * 100)
                    continue
                # 401/403 dst → permanen
                logger.error("HTTP %d — permanen: %s", status, e.message)
                return None

            except (aiohttp.ClientError, asyncio.TimeoutError) as e:
                conn_n += 1
                if conn_n > conn_max:
                    logger.error("Connection retry habis: %s", e)
                    return None
                logger.warning("Connection error #%d/%d (%s) — delay %.1fs",
                               conn_n, conn_max, type(e).__name__, conn_delay)
                await asyncio.sleep(conn_delay)
                continue

    @staticmethod
    def _shrink_prompt(prompt: str, factor: float) -> str:
        """Pangkas teks total prompt mengikuti shrink_factor (0<f<1)."""
        target_len = max(200, int(len(prompt) * factor))
        if len(prompt) <= target_len:
            return prompt
        mark = " ...[konten dipangkas]... "
        budget = target_len - len(mark)
        head = budget // 2
        tail = budget - head
        return prompt[:head] + mark + prompt[-tail:]
