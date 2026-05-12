"""
CSV handler & report writer.
"""

from __future__ import annotations

import logging
from pathlib import Path
from typing import Dict, List

import pandas as pd

logger = logging.getLogger(__name__)

REQUIRED_INPUT_COLUMNS = [
    "bulan", "ticker", "keyword", "judul",
    "penerbit", "tanggal", "deskripsi", "url",
]
OUTPUT_COLUMNS = ["sentimen", "skor_sentimen", "ringkasan_ai", "status_proses"]


def load_input_csv(path: str, encoding: str = "utf-8") -> pd.DataFrame:
    p = Path(path)
    if not p.exists():
        raise FileNotFoundError(f"CSV input tidak ditemukan: {path}")
    df = pd.read_csv(p, encoding=encoding, dtype=str, keep_default_na=False)
    missing = [c for c in REQUIRED_INPUT_COLUMNS if c not in df.columns]
    if missing:
        raise ValueError(f"Kolom wajib hilang di CSV: {missing}")
    # Pastikan kolom output ada (kosong jika belum)
    for col in OUTPUT_COLUMNS:
        if col not in df.columns:
            df[col] = ""
    df = df.reset_index(drop=True)
    logger.info("Loaded CSV: %s baris dari %s", len(df), path)
    return df


def merge_results_to_csv(
    df: pd.DataFrame,
    results: Dict[int, dict],
    output_path: str,
    encoding: str = "utf-8",
) -> str:
    """Gabung hasil dari checkpoint DB ke dataframe lalu tulis ke CSV."""
    df = df.copy()
    for row_index, payload in results.items():
        if row_index >= len(df):
            continue
        for col in ("sentimen", "skor_sentimen", "ringkasan_ai", "status_proses"):
            val = payload.get(col)
            df.at[row_index, col] = "" if val is None else val
    Path(output_path).parent.mkdir(parents=True, exist_ok=True)
    df.to_csv(output_path, index=False, encoding=encoding)
    logger.info("Enriched CSV ditulis: %s", output_path)
    return output_path


def write_statistics_report(
    df: pd.DataFrame,
    results: Dict[int, dict],
    breakdown: Dict[str, int],
    most_used_key: str,
    output_path: str,
) -> str:
    """Tulis laporan teks: distribusi sentimen per ticker + summary status."""
    df = df.copy()
    for row_index, payload in results.items():
        if row_index >= len(df):
            continue
        df.at[row_index, "sentimen"] = payload.get("sentimen") or ""
        df.at[row_index, "status_proses"] = payload.get("status_proses") or ""

    success_df = df[df["status_proses"].isin(["SUCCESS", "FALLBACK"])]

    lines: List[str] = []
    lines.append("=" * 70)
    lines.append("STATISTICS REPORT — Skema 2 Async Sentiment Pipeline")
    lines.append("=" * 70)
    lines.append(f"Total baris input        : {len(df)}")
    lines.append(f"Total baris diproses     : {sum(breakdown.values())}")
    for status, count in sorted(breakdown.items()):
        lines.append(f"  - {status:<20}: {count}")
    lines.append(f"Key paling banyak dipakai: {most_used_key}")
    lines.append("")
    lines.append("Distribusi sentimen per ticker:")
    lines.append("-" * 70)
    if success_df.empty:
        lines.append("  (belum ada data sukses)")
    else:
        grouped = (
            success_df.groupby("ticker")["sentimen"]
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
    logger.info("Statistics report ditulis: %s", output_path)
    return output_path
