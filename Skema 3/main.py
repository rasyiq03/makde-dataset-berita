"""
============================================================================
Skema 3 — Grok Sentiment Pipeline (Budget-Aware, Single API Key)
============================================================================

INSTALASI:
    pip install -r requirements.txt

PERSIAPAN API KEY:
    cp .env.example .env
    # Lalu isi XAI_API_KEY dengan key dari https://console.x.ai

PERSIAPAN DATA:
    Letakkan CSV di path yang dikonfigurasi (default sample_data.csv).
    Kolom wajib: bulan, ticker, keyword, judul, penerbit, tanggal, deskripsi, url

MENJALANKAN:
    python main.py                            # pakai config.yaml default
    python main.py --config myconf.yaml
    python main.py --input data.csv --concurrency 30 --batch-size 500
    python main.py --reset                    # hapus progress.db, mulai dari awal
    python main.py --yes-on-halt              # auto-konfirmasi saat budget halt
                                              # (HATI-HATI: tetap akan hentikan
                                              #  saat hard_limit lagi-lagi terlewati)

HASIL:
    - dataset_enriched.csv     CSV + kolom sentimen/skor/ringkasan/status/token
    - final_report.txt         Distribusi sentimen per ticker + USD + IDR
    - monitoring_log.jsonl     Log ringkasan setiap N row (default 1000)
    - budget_tracker.json      State budget (di-flush tiap 100 request)
    - progress.db              SQLite checkpoint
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

from pipeline.batch_processor import BatchProcessor
from pipeline.budget_tracker import BudgetTracker
from pipeline.checkpoint_db import CheckpointDB
from pipeline.config_validator import ConfigError, validate_config
from pipeline.csv_handler import (
    load_input_csv,
    merge_results_to_csv,
    write_final_report,
)
from pipeline.grok_async_client import GrokAsyncClient
from pipeline.monitor import Monitor


def setup_logging(level: str = "INFO") -> None:
    logging.basicConfig(
        level=getattr(logging, level.upper(), logging.INFO),
        format="%(asctime)s | %(levelname)-7s | %(name)s | %(message)s",
        datefmt="%H:%M:%S",
    )
    logging.getLogger("aiohttp").setLevel(logging.WARNING)


def load_config(path: str) -> dict:
    p = Path(path)
    if not p.exists():
        raise FileNotFoundError(f"Config tidak ditemukan: {path}")
    with p.open("r", encoding="utf-8") as f:
        cfg = yaml.safe_load(f)
    validate_config(cfg)
    return cfg


def apply_cli_overrides(cfg: dict, args: argparse.Namespace) -> dict:
    if args.input:
        cfg["input"]["csv_path"] = args.input
    if args.concurrency:
        cfg["processing"]["concurrency"] = args.concurrency
    if args.batch_size:
        cfg["processing"]["batch_size"] = args.batch_size
    return cfg


# ---------------------------------------------------------------------------
# Halt confirmation: stdin prompt (non-interaktif via --yes-on-halt)
# ---------------------------------------------------------------------------
def make_halt_handler(auto_yes: bool):
    async def handler(budget: BudgetTracker) -> bool:
        snap = budget.snapshot()
        msg = (
            f"\n>>> BUDGET HARD LIMIT TERLEWAT <<<\n"
            f"  Estimasi biaya  : ${snap['estimated_cost_usd']:.4f}\n"
            f"  Hard limit      : ${snap['hard_limit_usd']:.2f}\n"
            f"  Sisa kredit     : ${snap['remaining_budget_usd']:.4f}\n"
        )
        print(msg, flush=True)
        if auto_yes:
            print("--yes-on-halt aktif → lanjutkan otomatis.\n", flush=True)
            return True
        try:
            ans = await asyncio.get_running_loop().run_in_executor(
                None, lambda: input("Lanjutkan? [y/N]: ")
            )
        except (EOFError, KeyboardInterrupt):
            return False
        return ans.strip().lower() in {"y", "yes"}
    return handler


# ---------------------------------------------------------------------------
# Pipeline
# ---------------------------------------------------------------------------
async def run_pipeline(cfg: dict, auto_yes: bool) -> None:
    log = logging.getLogger("main")

    api_key = os.environ.get("XAI_API_KEY", "").strip()
    if not api_key:
        raise RuntimeError(
            "XAI_API_KEY tidak ditemukan. Buat file .env dengan XAI_API_KEY=..."
        )

    df = load_input_csv(
        cfg["input"]["csv_path"], encoding=cfg["input"].get("encoding", "utf-8")
    )
    log.info("Loaded %d baris dari %s", len(df), cfg["input"]["csv_path"])

    db = CheckpointDB(cfg["database"]["path"])
    await db.connect()

    budget = BudgetTracker(
        state_file=cfg["logging"]["budget_state"],
        price_per_million_input_usd=cfg["api"]["price_per_million_input_usd"],
        price_per_million_output_usd=cfg["api"]["price_per_million_output_usd"],
        warning_threshold_usd=cfg["budget"]["warning_threshold_usd"],
        hard_limit_usd=cfg["budget"]["hard_limit_usd"],
        total_credit_usd=cfg["budget"]["total_credit_usd"],
        persist_every_n_requests=cfg["budget"]["persist_every_n_requests"],
    )

    connector = aiohttp.TCPConnector(limit=cfg["processing"]["concurrency"] * 2)
    async with aiohttp.ClientSession(connector=connector) as session:
        client = GrokAsyncClient(
            session=session,
            api_key=api_key,
            endpoint=cfg["api"]["endpoint"],
            model=cfg["api"]["model"],
            request_timeout=cfg["api"]["request_timeout_seconds"],
            system_prompt=cfg["prompt"]["system_prompt"],
            max_input_tokens=cfg["prompt"]["max_input_tokens"],
            chars_per_token=cfg["prompt"]["chars_per_token"],
            retry_cfg=cfg["retry"],
            budget=budget,
        )

        already = await db.get_processed_indices()
        monitor = Monitor(
            total=len(df),
            initial=len(already),
            summary_every_n=cfg["processing"]["summary_every_n_rows"],
            jsonl_path=cfg["logging"]["monitoring_log"],
            budget=budget,
        )

        processor = BatchProcessor(
            df=df,
            client=client,
            db=db,
            monitor=monitor,
            budget=budget,
            batch_size=cfg["processing"]["batch_size"],
            concurrency=cfg["processing"]["concurrency"],
            inter_batch_delay=cfg["processing"]["inter_batch_delay_seconds"],
            fallback_failure_limit=cfg["retry"]["fallback_circuit_breaker"]["consecutive_failure_limit"],
            fallback_pause_seconds=cfg["retry"]["fallback_circuit_breaker"]["pause_seconds"],
            on_halt=make_halt_handler(auto_yes),
        )

        try:
            await processor.run()
        finally:
            monitor.close()
            await budget.force_flush()

    # Finalisasi
    log.info("Mengekspor hasil dari SQLite ke CSV final...")
    results = await db.fetch_all_results()
    breakdown = await db.stats_breakdown()
    total_tokens = await db.total_tokens_used()
    snap = budget.snapshot()
    merge_results_to_csv(df, results, cfg["output"]["enriched_csv"])
    write_final_report(
        df=df,
        results=results,
        breakdown=breakdown,
        total_tokens=total_tokens,
        estimated_cost_usd=snap["estimated_cost_usd"],
        usd_to_idr=cfg["currency"]["usd_to_idr"],
        output_path=cfg["output"]["final_report"],
    )
    await db.close()
    log.info(
        "Selesai. Status: %s | biaya estimasi: $%.4f",
        ", ".join(f"{k}={v}" for k, v in sorted(breakdown.items())),
        snap["estimated_cost_usd"],
    )


# ---------------------------------------------------------------------------
def parse_args() -> argparse.Namespace:
    p = argparse.ArgumentParser(description="Skema 3 — Grok Sentiment Pipeline")
    p.add_argument("--config", default="config.yaml", help="Path config.yaml")
    p.add_argument("--input", help="Override CSV input")
    p.add_argument("--concurrency", type=int, help="Override concurrency")
    p.add_argument("--batch-size", type=int, help="Override batch size")
    p.add_argument("--log-level", default="INFO", help="DEBUG/INFO/WARNING/ERROR")
    p.add_argument("--reset", action="store_true", help="Hapus progress.db + budget state")
    p.add_argument("--yes-on-halt", action="store_true",
                   help="Lanjutkan otomatis saat hard_limit terlewat (HATI-HATI)")
    return p.parse_args()


def main() -> int:
    load_dotenv()
    args = parse_args()
    setup_logging(args.log_level)
    log = logging.getLogger("main")

    try:
        cfg = load_config(args.config)
    except ConfigError as e:
        log.error("Validasi config GAGAL:\n%s", e)
        return 2

    cfg = apply_cli_overrides(cfg, args)

    if args.reset:
        for p in (cfg["database"]["path"], cfg["logging"]["budget_state"]):
            f = Path(p)
            if f.exists():
                f.unlink()
                log.warning("Dihapus: %s", p)

    try:
        asyncio.run(run_pipeline(cfg, args.yes_on_halt))
        return 0
    except KeyboardInterrupt:
        log.warning("Dibatalkan user. Progress aman di progress.db.")
        return 130
    except Exception as e:
        log.exception("Pipeline gagal: %s", e)
        return 1


if __name__ == "__main__":
    sys.exit(main())
