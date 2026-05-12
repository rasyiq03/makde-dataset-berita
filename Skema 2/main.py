"""
============================================================================
Skema 2 — Async Sentiment Pipeline (Gemini Multi-Key)
============================================================================

INSTALASI:
    pip install -r requirements.txt

PERSIAPAN API KEY (pilih salah satu):
    1) Buat file .env dari .env.example dan isi GEMINI_API_KEYS (dipisah koma)
    2) Buat file api_keys.txt (satu key per baris)

PERSIAPAN DATA:
    Letakkan file CSV di path yang dikonfigurasi pada config.yaml
    (default: sample_data.csv). Kolom wajib:
        bulan, ticker, keyword, judul, penerbit, tanggal, deskripsi, url

MENJALANKAN:
    python main.py                       # pakai config.yaml default
    python main.py --config myconfig.yaml
    python main.py --input data.csv --concurrency 20
    python main.py --reset               # hapus progress.db dan mulai ulang

HASIL:
    - dataset_enriched.csv     CSV input + kolom sentimen/skor/ringkasan/status
    - statistics_report.txt    distribusi sentimen per ticker + summary
    - error_log.jsonl          satu error per baris (JSONL)
    - progress.db              SQLite checkpoint (resume otomatis)
============================================================================
"""

from __future__ import annotations

import argparse
import asyncio
import logging
import os
import sys
from pathlib import Path

import aiohttp
import yaml
from dotenv import load_dotenv

from pipeline.api_key_manager import ApiKeyManager
from pipeline.batch_processor import BatchProcessor
from pipeline.checkpoint_db import CheckpointDB
from pipeline.csv_handler import (
    load_input_csv,
    merge_results_to_csv,
    write_statistics_report,
)
from pipeline.error_logger import ErrorLogger
from pipeline.gemini_async_client import GeminiAsyncClient
from pipeline.monitor import Monitor


# ---------------------------------------------------------------------------
# Logging setup
# ---------------------------------------------------------------------------
def setup_logging(level: str = "INFO") -> None:
    logging.basicConfig(
        level=getattr(logging, level.upper(), logging.INFO),
        format="%(asctime)s | %(levelname)-7s | %(name)s | %(message)s",
        datefmt="%H:%M:%S",
    )
    # tqdm dan aiohttp jangan terlalu cerewet
    logging.getLogger("aiohttp").setLevel(logging.WARNING)


# ---------------------------------------------------------------------------
# Config helpers
# ---------------------------------------------------------------------------
def load_config(path: str) -> dict:
    p = Path(path)
    if not p.exists():
        raise FileNotFoundError(f"Config tidak ditemukan: {path}")
    with p.open("r", encoding="utf-8") as f:
        return yaml.safe_load(f)


def apply_cli_overrides(cfg: dict, args: argparse.Namespace) -> dict:
    if args.input:
        cfg["input"]["csv_path"] = args.input
    if args.concurrency:
        cfg["processing"]["concurrency"] = args.concurrency
    if args.batch_size:
        cfg["processing"]["batch_size"] = args.batch_size
    return cfg


# ---------------------------------------------------------------------------
# Pipeline runner
# ---------------------------------------------------------------------------
async def run_pipeline(cfg: dict) -> None:
    log = logging.getLogger("main")

    # 1) Load CSV
    df = load_input_csv(
        cfg["input"]["csv_path"], encoding=cfg["input"].get("encoding", "utf-8")
    )

    # 2) Key manager
    km = ApiKeyManager.from_environment(
        env_var="GEMINI_API_KEYS",
        fallback_file="api_keys.txt",
        rpm_limit_per_key=cfg["api"]["rpm_limit_per_key"],
        rpm_safe_threshold=cfg["api"]["rpm_safe_threshold"],
        cooldown_seconds=cfg["api"]["cooldown_seconds"],
    )
    log.info("ApiKeyManager siap dengan %d key", km.total_keys)

    # 3) Checkpoint DB
    db = CheckpointDB(cfg["database"]["path"])
    await db.connect()

    # 4) Error logger
    err_logger = ErrorLogger(cfg["logging"]["error_log"])

    # 5) Aiohttp session + Gemini client
    connector = aiohttp.TCPConnector(limit=cfg["processing"]["concurrency"] * 2)
    async with aiohttp.ClientSession(connector=connector) as session:
        client = GeminiAsyncClient(
            session=session,
            key_manager=km,
            error_logger=err_logger,
            endpoint=cfg["api"]["endpoint"],
            model=cfg["api"]["model"],
            request_timeout=cfg["api"]["request_timeout_seconds"],
            same_key_max_attempts=cfg["retry"]["same_key_max_attempts"],
            same_key_delay=cfg["retry"]["same_key_delay_seconds"],
            rotate_key_max_attempts=cfg["retry"]["rotate_key_max_attempts"],
            rotate_key_delay=cfg["retry"]["rotate_key_delay_seconds"],
            system_instruction=cfg["prompt"]["system_instruction"],
        )

        # 6) Monitor
        already = await db.get_processed_indices()
        monitor = Monitor(
            total=len(df),
            initial=len(already),
            summary_every_n=cfg["processing"]["summary_every_n_rows"],
            key_manager=km,
        )

        # 7) Batch processor
        processor = BatchProcessor(
            df=df,
            client=client,
            db=db,
            err_logger=err_logger,
            monitor=monitor,
            key_manager=km,
            batch_size=cfg["processing"]["batch_size"],
            concurrency=cfg["processing"]["concurrency"],
            jitter_min=cfg["processing"]["jitter_min_seconds"],
            jitter_max=cfg["processing"]["jitter_max_seconds"],
        )
        try:
            await processor.run()
        finally:
            monitor.close()

    # 8) Finalisasi: export CSV + statistics
    log.info("Mengekspor hasil dari SQLite ke CSV final...")
    results = await db.fetch_all()
    breakdown = await db.stats_breakdown()
    merge_results_to_csv(df, results, cfg["output"]["enriched_csv"])
    write_statistics_report(
        df=df,
        results=results,
        breakdown=breakdown,
        most_used_key=km.most_used_key() or "N/A",
        output_path=cfg["output"]["statistics_report"],
    )
    await db.close()

    log.info(
        "Selesai. Status: %s",
        ", ".join(f"{k}={v}" for k, v in sorted(breakdown.items())),
    )


# ---------------------------------------------------------------------------
# CLI
# ---------------------------------------------------------------------------
def parse_args() -> argparse.Namespace:
    p = argparse.ArgumentParser(description="Skema 2 — Async Sentiment Pipeline")
    p.add_argument("--config", default="config.yaml", help="Path ke config.yaml")
    p.add_argument("--input", help="Override CSV input path")
    p.add_argument("--concurrency", type=int, help="Override concurrency")
    p.add_argument("--batch-size", type=int, help="Override batch size")
    p.add_argument("--log-level", default="INFO", help="DEBUG/INFO/WARNING/ERROR")
    p.add_argument(
        "--reset",
        action="store_true",
        help="Hapus progress.db sebelum mulai (mulai dari awal)",
    )
    return p.parse_args()


def main() -> int:
    load_dotenv()  # baca .env jika ada
    args = parse_args()
    setup_logging(args.log_level)
    log = logging.getLogger("main")

    cfg = load_config(args.config)
    cfg = apply_cli_overrides(cfg, args)

    if args.reset:
        db_path = Path(cfg["database"]["path"])
        if db_path.exists():
            db_path.unlink()
            log.warning("progress.db dihapus (--reset)")

    try:
        asyncio.run(run_pipeline(cfg))
        return 0
    except KeyboardInterrupt:
        log.warning("Dibatalkan oleh user. Progress tetap tersimpan di progress.db.")
        return 130
    except Exception as e:
        log.exception("Pipeline gagal: %s", e)
        return 1


if __name__ == "__main__":
    sys.exit(main())
