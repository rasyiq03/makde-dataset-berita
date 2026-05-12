"""
CSV handler & final report writer.
Skema output: tambahkan kolom sentimen, skor_sentimen, ringkasan_ai,
status_proses, token_used.
"""

from __future__ import annotations

import logging
from pathlib import Path
from typing import Dict, List

import pandas as pd

logger = logging.getLogger(__name__)

REQUIRED_COLUMNS = [
    "bulan", "ticker", "keyword", "judul",
    "penerbit", "tanggal", "deskripsi", "url",
]
OUTPUT_COLUMNS = [
    "sentimen", "skor_sentimen", "ringkasan_ai", "status_proses", "token_used",
]


def load_input_csv(path: str, encoding: str = "utf-8") -> pd.DataFrame:
    p = Path(path)
    if not p.exists():
        raise FileNotFoundError(f"CSV input tidak ditemukan: {path}")
    df = pd.read_csv(p, encoding=encoding, dtype=str, keep_default_na=False)
    missing = [c for c in REQUIRED_COLUMNS if c not in df.columns]
    if missing:
        raise ValueError(f"Kolom wajib hilang: {missing}")
    for col in OUTPUT_COLUMNS:
        if col not in df.columns:
            df[col] = ""
    return df.reset_index(drop=True)


def merge_results_to_csv(
    df: pd.DataFrame,
    results: Dict[int, dict],
    output_path: str,
    encoding: str = "utf-8",
) -> str:
    df = df.copy()
    for row_index, payload in results.items():
        if row_index >= len(df):
            continue
        for col in OUTPUT_COLUMNS:
            v = payload.get(col)
            df.at[row_index, col] = "" if v is None else v
    Path(output_path).parent.mkdir(parents=True, exist_ok=True)
    df.to_csv(output_path, index=False, encoding=encoding)
    logger.info("Enriched CSV: %s", output_path)
    return output_path


def write_final_report(
    df: pd.DataFrame,
    results: Dict[int, dict],
    breakdown: Dict[str, int],
    total_tokens: int,
    estimated_cost_usd: float,
    usd_to_idr: float,
    output_path: str,
) -> str:
    df = df.copy()
    for row_index, payload in results.items():
        if row_index >= len(df):
            continue
        df.at[row_index, "sentimen"] = payload.get("sentimen") or ""
        df.at[row_index, "status_proses"] = payload.get("status_proses") or ""

    ok_df = df[df["status_proses"].isin(["SUCCESS", "SUCCESS_FALLBACK"])]

    lines: List[str] = []
    lines.append("=" * 72)
    lines.append("FINAL REPORT — Skema 3 Grok Sentiment Pipeline")
    lines.append("=" * 72)
    lines.append(f"Total baris input          : {len(df)}")
    lines.append(f"Total baris diproses       : {sum(breakdown.values())}")
    for status, n in sorted(breakdown.items()):
        lines.append(f"  - {status:<22}: {n}")
    lines.append("")
    lines.append("USAGE & BIAYA")
    lines.append("-" * 72)
    lines.append(f"Total token dipakai        : {total_tokens:,}")
    lines.append(f"Estimasi biaya (USD)       : ${estimated_cost_usd:.4f}")
    lines.append(f"Estimasi biaya (IDR)       : Rp {estimated_cost_usd * usd_to_idr:,.0f}")
    lines.append(f"Kurs USD→IDR               : {usd_to_idr:,.0f}")
    lines.append("")
    lines.append("DISTRIBUSI SENTIMEN PER TICKER")
    lines.append("-" * 72)
    if ok_df.empty:
        lines.append("  (belum ada baris sukses)")
    else:
        grouped = (
            ok_df.groupby("ticker")["sentimen"]
            .value_counts()
            .unstack(fill_value=0)
        )
        for col in ("Positif", "Netral", "Negatif"):
            if col not in grouped.columns:
                grouped[col] = 0
        grouped = grouped[["Positif", "Netral", "Negatif"]]
        grouped["Total"] = grouped.sum(axis=1)
        grouped = grouped.sort_values("Total", ascending=False)
        lines.append(
            f"{'Ticker':<10} {'Positif':>8} {'Netral':>8} {'Negatif':>8} {'Total':>8}"
        )
        for ticker, row in grouped.iterrows():
            lines.append(
                f"{str(ticker):<10} {int(row['Positif']):>8} "
                f"{int(row['Netral']):>8} {int(row['Negatif']):>8} "
                f"{int(row['Total']):>8}"
            )
    lines.append("")
    Path(output_path).write_text("\n".join(lines), encoding="utf-8")
    logger.info("Final report: %s", output_path)
    return output_path
