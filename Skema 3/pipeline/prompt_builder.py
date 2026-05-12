"""
PromptBuilder
-------------
Menyusun prompt user dengan SMART TRUNCATION:
- Jika estimasi token > max_input_tokens, potong DARI TENGAH konten.
- Yang dipertahankan: awal (judul + lead) dan akhir (penutup) — bagian tengah
  biasanya berisi pengulangan / detail teknis yang kurang penting untuk
  penilaian sentimen.
- Penanda potong: "...[konten dipangkas]..."
"""

from __future__ import annotations

from typing import Any, Dict


_USER_TEMPLATE = (
    'Emiten: {ticker}\n'
    'Judul: {judul}\n'
    'Konten: {konten}\n\n'
    'Format jawaban: '
    '{{"sentimen": "Positif/Negatif/Netral", "skor": -1/0/1, '
    '"ringkasan": "maks 2 kalimat", "relevan": true/false}}'
)

_TRUNC_MARK = " ...[konten dipangkas]... "


def estimate_tokens(text: str, chars_per_token: int = 4) -> int:
    if not text:
        return 0
    return max(1, len(text) // max(1, chars_per_token))


def truncate_middle(text: str, max_chars: int) -> str:
    """Potong bagian tengah text. Pertahankan awal dan akhir agar judul +
    penutup tetap utuh."""
    if not text:
        return ""
    if len(text) <= max_chars:
        return text
    mark = _TRUNC_MARK
    budget = max_chars - len(mark)
    if budget <= 0:
        return text[:max_chars]
    head_len = budget // 2
    tail_len = budget - head_len
    return text[:head_len].rstrip() + mark + text[-tail_len:].lstrip()


def build_user_prompt(
    row: Dict[str, Any],
    max_input_tokens: int,
    chars_per_token: int = 4,
    shrink_factor: float = 1.0,
) -> str:
    """
    Susun prompt user. shrink_factor < 1.0 dipakai oleh retry path saat
    HTTP 400 — memangkas konten 50% lalu coba ulang.
    """
    ticker = str(row.get("ticker", "")).strip()
    judul = str(row.get("judul", "")).strip()
    deskripsi = str(row.get("deskripsi", "")).strip()
    keyword = str(row.get("keyword", "")).strip()
    penerbit = str(row.get("penerbit", "")).strip()
    tanggal = str(row.get("tanggal", "")).strip()

    # "Konten" gabungan: kita beri konteks tanggal/penerbit/keyword + deskripsi
    konten = (
        f"[Tanggal: {tanggal}] [Penerbit: {penerbit}] [Keyword: {keyword}]\n"
        f"{deskripsi}"
    )

    effective_token_budget = int(max_input_tokens * max(0.1, shrink_factor))
    max_chars = effective_token_budget * max(1, chars_per_token)
    konten_clipped = truncate_middle(konten, max_chars)

    return _USER_TEMPLATE.format(
        ticker=ticker,
        judul=judul,
        konten=konten_clipped,
    )


def build_fallback_user_prompt(
    row: Dict[str, Any],
    max_input_tokens: int,
    chars_per_token: int = 4,
) -> str:
    """Fallback: hanya pakai judul + deskripsi (tanpa metadata)."""
    ticker = str(row.get("ticker", "")).strip()
    judul = str(row.get("judul", "")).strip()
    deskripsi = str(row.get("deskripsi", "")).strip()
    max_chars = max_input_tokens * max(1, chars_per_token)
    return _USER_TEMPLATE.format(
        ticker=ticker,
        judul=judul,
        konten=truncate_middle(deskripsi, max_chars),
    )
