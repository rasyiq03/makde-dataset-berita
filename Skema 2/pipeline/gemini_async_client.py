"""
GeminiAsyncClient
-----------------
Wrapper aiohttp untuk Gemini generateContent dengan strategi retry berlapis:

    Level 1: Retry pada key yang SAMA (max same_key_max_attempts, delay 2s)
    Level 2: Rotasi ke key lain dan retry (max rotate_key_max_attempts)
    Level 3: Fallback prompt (judul + deskripsi saja) — dipicu dari BatchProcessor
    Level 4: FAILED_PERMANENT — ditangani BatchProcessor

Output AI diparsing sebagai JSON dengan schema:
    {"sentimen": "Positif|Negatif|Netral",
     "skor": -1|0|1,
     "ringkasan": "<=2 kalimat",
     "relevan": true|false}
"""

from __future__ import annotations

import asyncio
import json
import logging
import re
from dataclasses import dataclass
from typing import Any, Dict, Optional, Tuple

import aiohttp

from .api_key_manager import ApiKeyManager, _KeyState
from .error_logger import ErrorLogger

logger = logging.getLogger(__name__)


class QuotaExceededError(Exception):
    """Raised pada HTTP 429 atau body mengindikasi quota exceeded."""


class TransientError(Exception):
    """Network / 5xx / timeout — retry layak."""


class PermanentError(Exception):
    """4xx non-429 — request tidak akan sembuh dengan retry biasa."""


@dataclass
class GeminiResult:
    sentimen: str
    skor: int
    ringkasan: str
    relevan: bool
    raw_text: str
    key_used: str

    def as_row(self) -> Dict[str, Any]:
        return {
            "sentimen": self.sentimen,
            "skor_sentimen": self.skor,
            "ringkasan_ai": self.ringkasan,
        }


# ---------------------------------------------------------------------------
# Prompt builder
# ---------------------------------------------------------------------------

def build_prompt(row: Dict[str, Any], system_instruction: str, fallback: bool = False) -> str:
    """Susun user-prompt. Saat fallback=True, hanya gunakan judul+deskripsi."""
    if fallback:
        body = (
            f"Judul: {row.get('judul', '')}\n"
            f"Deskripsi: {row.get('deskripsi', '')}\n"
        )
    else:
        body = (
            f"Ticker: {row.get('ticker', '')}\n"
            f"Keyword: {row.get('keyword', '')}\n"
            f"Tanggal: {row.get('tanggal', '')}\n"
            f"Penerbit: {row.get('penerbit', '')}\n"
            f"Judul: {row.get('judul', '')}\n"
            f"Deskripsi: {row.get('deskripsi', '')}\n"
            f"URL: {row.get('url', '')}\n"
        )

    schema = (
        '{"sentimen":"Positif|Negatif|Netral",'
        '"skor":-1|0|1,'
        '"ringkasan":"max 2 kalimat",'
        '"relevan":true|false}'
    )
    return (
        f"{system_instruction}\n\n"
        f"Data berita:\n{body}\n"
        f"Tugas:\n"
        f"1) Tentukan sentimen berita terhadap saham ticker tsb.\n"
        f"2) Beri skor: -1 (Negatif), 0 (Netral), 1 (Positif).\n"
        f"3) Tulis ringkasan maksimal 2 kalimat dalam Bahasa Indonesia.\n"
        f"4) Tentukan relevan=true jika berita berkaitan dengan ticker, "
        f"   selain itu false.\n\n"
        f"Balas HANYA JSON valid sesuai schema berikut tanpa markdown:\n{schema}"
    )


# ---------------------------------------------------------------------------
# JSON parsing toleran
# ---------------------------------------------------------------------------

_JSON_REGEX = re.compile(r"\{.*\}", re.DOTALL)


def _parse_model_output(text: str) -> Dict[str, Any]:
    """Coba parse langsung; jika gagal, ekstrak via regex blok JSON."""
    text = (text or "").strip()
    # Strip markdown fences jika ada
    if text.startswith("```"):
        text = re.sub(r"^```(?:json)?", "", text).strip()
        text = re.sub(r"```$", "", text).strip()
    try:
        return json.loads(text)
    except json.JSONDecodeError:
        m = _JSON_REGEX.search(text)
        if m:
            try:
                return json.loads(m.group(0))
            except json.JSONDecodeError as e:
                raise PermanentError(f"JSON tidak valid setelah regex: {e}") from e
        raise PermanentError("Model tidak mengembalikan JSON yang bisa diparse")


def _normalize_result(data: Dict[str, Any], key_used: str, raw_text: str) -> GeminiResult:
    sentimen_raw = str(data.get("sentimen", "Netral")).strip().capitalize()
    if sentimen_raw not in {"Positif", "Negatif", "Netral"}:
        # Toleransi variasi: "positive", "negative", "neutral"
        s = sentimen_raw.lower()
        sentimen_raw = (
            "Positif" if s.startswith("pos")
            else "Negatif" if s.startswith("neg")
            else "Netral"
        )
    try:
        skor = int(data.get("skor", 0))
    except (TypeError, ValueError):
        skor = 0
    skor = max(-1, min(1, skor))
    ringkasan = str(data.get("ringkasan", "")).strip()[:600]
    relevan = bool(data.get("relevan", True))
    return GeminiResult(
        sentimen=sentimen_raw,
        skor=skor,
        ringkasan=ringkasan,
        relevan=relevan,
        raw_text=raw_text,
        key_used=key_used,
    )


# ---------------------------------------------------------------------------
# Client
# ---------------------------------------------------------------------------

class GeminiAsyncClient:
    def __init__(
        self,
        session: aiohttp.ClientSession,
        key_manager: ApiKeyManager,
        error_logger: ErrorLogger,
        endpoint: str,
        model: str,
        request_timeout: int,
        same_key_max_attempts: int,
        same_key_delay: float,
        rotate_key_max_attempts: int,
        rotate_key_delay: float,
        system_instruction: str,
    ) -> None:
        self._session = session
        self._km = key_manager
        self._err = error_logger
        self._endpoint = endpoint.rstrip("/")
        self._model = model
        self._timeout = request_timeout
        self._lvl1 = same_key_max_attempts
        self._lvl1_delay = same_key_delay
        self._lvl2 = rotate_key_max_attempts
        self._lvl2_delay = rotate_key_delay
        self._system_instruction = system_instruction

    async def _do_request(
        self, state: _KeyState, prompt: str
    ) -> Tuple[str, str]:
        """Eksekusi 1 HTTP request. Return (raw_text, key_used_masked)."""
        url = f"{self._endpoint}/{self._model}:generateContent?key={state.key}"
        payload = {
            "contents": [{"parts": [{"text": prompt}]}],
            "generationConfig": {
                "responseMimeType": "application/json",
                "temperature": 0.2,
                "maxOutputTokens": 512,
            },
        }
        timeout = aiohttp.ClientTimeout(total=self._timeout)
        try:
            async with self._session.post(url, json=payload, timeout=timeout) as resp:
                body_text = await resp.text()
                if resp.status == 429:
                    raise QuotaExceededError(f"HTTP 429: {body_text[:200]}")
                if resp.status >= 500:
                    raise TransientError(f"HTTP {resp.status}: {body_text[:200]}")
                if resp.status >= 400:
                    # Deteksi quota di body 4xx non-429
                    low = body_text.lower()
                    if "quota" in low or "rate" in low and "limit" in low:
                        raise QuotaExceededError(f"HTTP {resp.status}: {body_text[:200]}")
                    raise PermanentError(f"HTTP {resp.status}: {body_text[:200]}")
                data = json.loads(body_text)
        except asyncio.TimeoutError as e:
            raise TransientError(f"Timeout: {e}") from e
        except aiohttp.ClientError as e:
            raise TransientError(f"Network error: {e}") from e

        # Ekstrak teks dari response Gemini
        try:
            candidates = data.get("candidates") or []
            if not candidates:
                # Bisa karena safety filter — tangani sebagai permanent
                feedback = data.get("promptFeedback") or {}
                raise PermanentError(f"No candidates. promptFeedback={feedback}")
            parts = candidates[0].get("content", {}).get("parts", [])
            text = "".join(p.get("text", "") for p in parts)
            if not text:
                raise PermanentError("Candidate kosong (tidak ada text)")
            return text, state.masked
        except (KeyError, IndexError, TypeError) as e:
            raise PermanentError(f"Struktur response tak terduga: {e}") from e

    async def analyze(
        self,
        row_index: int,
        row: Dict[str, Any],
    ) -> Optional[GeminiResult]:
        """
        Coba normal prompt dengan layer 1+2. Tidak melakukan fallback prompt;
        fallback dipicu eksplisit oleh BatchProcessor agar transparan.
        Return GeminiResult atau None jika seluruh layer gagal.
        """
        return await self._analyze_with_prompt(
            row_index, build_prompt(row, self._system_instruction, fallback=False)
        )

    async def analyze_fallback(
        self, row_index: int, row: Dict[str, Any]
    ) -> Optional[GeminiResult]:
        return await self._analyze_with_prompt(
            row_index, build_prompt(row, self._system_instruction, fallback=True)
        )

    async def _analyze_with_prompt(
        self, row_index: int, prompt: str
    ) -> Optional[GeminiResult]:
        rotate_attempts_left = self._lvl2

        while True:  # Loop rotasi
            state = await self._km.acquire()
            # ---- Level 1: retry pada key sama ----
            for attempt in range(1, self._lvl1 + 1):
                try:
                    raw_text, key_masked = await self._do_request(state, prompt)
                    data = _parse_model_output(raw_text)
                    return _normalize_result(data, key_masked, raw_text)
                except QuotaExceededError as e:
                    await self._km.report_quota_error(state)
                    await self._err.log(row_index, state.masked, "429_QUOTA", str(e))
                    break  # langsung lompat ke rotasi key (level 2)
                except TransientError as e:
                    await self._km.report_generic_failure(state)
                    await self._err.log(
                        row_index, state.masked, "TRANSIENT",
                        f"attempt{attempt}: {e}",
                    )
                    if attempt < self._lvl1:
                        await asyncio.sleep(self._lvl1_delay)
                        continue
                    break  # habis attempt → rotasi key
                except PermanentError as e:
                    await self._km.report_generic_failure(state)
                    await self._err.log(row_index, state.masked, "PERMANENT", str(e))
                    break  # tak ada gunanya retry — coba rotate key sekali

            # ---- Level 2: rotasi key ----
            if rotate_attempts_left <= 0:
                return None
            rotate_attempts_left -= 1
            await asyncio.sleep(self._lvl2_delay)
            # loop lanjut, acquire() akan ambil key berikutnya (round-robin)
