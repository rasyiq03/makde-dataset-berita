"""
Config validator — dijalankan PADA STARTUP sebelum proses data apapun.
Memastikan semua kunci ada, tipe benar, dan nilai berada dalam rentang aman.
"""

from __future__ import annotations

from typing import Any, Dict, List, Tuple


class ConfigError(ValueError):
    """Konfigurasi tidak valid; dilempar dari validate_config()."""


# Skema: path titik-titik → (tipe diterima, validator opsional, deskripsi)
_REQUIRED: List[Tuple[str, type, Any, str]] = [
    ("input.csv_path",                       str,   None,                          "path CSV input"),
    ("input.encoding",                       str,   None,                          "encoding CSV"),
    ("output.enriched_csv",                  str,   None,                          "path CSV output"),
    ("output.final_report",                  str,   None,                          "path laporan akhir"),
    ("database.path",                        str,   None,                          "path SQLite"),
    ("logging.monitoring_log",               str,   None,                          "path JSONL monitor"),
    ("logging.budget_state",                 str,   None,                          "path JSON budget state"),
    ("api.endpoint",                         str,   lambda v: v.startswith("http"), "endpoint URL"),
    ("api.model",                            str,   None,                          "nama model Grok"),
    ("api.request_timeout_seconds",          (int, float), lambda v: v > 0,        "timeout request"),
    ("api.price_per_million_input_usd",      (int, float), lambda v: v >= 0,       "harga input/1M token"),
    ("api.price_per_million_output_usd",     (int, float), lambda v: v >= 0,       "harga output/1M token"),
    ("budget.total_credit_usd",              (int, float), lambda v: v > 0,        "total kredit USD"),
    ("budget.warning_threshold_usd",         (int, float), lambda v: v > 0,        "ambang peringatan USD"),
    ("budget.hard_limit_usd",                (int, float), lambda v: v > 0,        "hard limit USD"),
    ("budget.persist_every_n_requests",      int,   lambda v: v >= 1,              "interval persist budget"),
    ("prompt.max_input_tokens",              int,   lambda v: 100 <= v <= 100000,  "maks token input"),
    ("prompt.chars_per_token",               int,   lambda v: 1 <= v <= 10,        "rasio char/token"),
    ("prompt.system_prompt",                 str,   lambda v: len(v.strip()) > 0,  "isi system prompt"),
    ("processing.concurrency",               int,   lambda v: 1 <= v <= 200,       "concurrency"),
    ("processing.batch_size",                int,   lambda v: 1 <= v <= 10000,     "batch size"),
    ("processing.inter_batch_delay_seconds", (int, float), lambda v: v >= 0,       "delay antar batch"),
    ("processing.summary_every_n_rows",      int,   lambda v: v >= 1,              "interval summary"),
    ("retry.rate_limit_429.max_attempts",    int,   lambda v: 1 <= v <= 20,        "max retry 429"),
    ("retry.rate_limit_429.base_delay_seconds", (int, float), lambda v: v > 0,     "base delay 429"),
    ("retry.server_error_5xx.max_attempts",  int,   lambda v: 1 <= v <= 20,        "max retry 5xx"),
    ("retry.server_error_5xx.delay_seconds", (int, float), lambda v: v > 0,        "delay 5xx"),
    ("retry.bad_request_400.max_attempts",   int,   lambda v: 1 <= v <= 5,         "max retry 400"),
    ("retry.bad_request_400.shrink_factor",  (int, float), lambda v: 0 < v < 1,    "shrink factor 400"),
    ("retry.connection_error.max_attempts",  int,   lambda v: 1 <= v <= 20,        "max retry koneksi"),
    ("retry.connection_error.delay_seconds", (int, float), lambda v: v > 0,        "delay koneksi"),
    ("retry.fallback_circuit_breaker.consecutive_failure_limit", int, lambda v: v >= 1, "limit fallback gagal"),
    ("retry.fallback_circuit_breaker.pause_seconds",             (int, float), lambda v: v > 0, "pause circuit breaker"),
    ("currency.usd_to_idr",                  (int, float), lambda v: v > 0,        "kurs USD→IDR"),
]


def _get_nested(cfg: Dict[str, Any], dotted: str) -> Any:
    cur: Any = cfg
    for part in dotted.split("."):
        if not isinstance(cur, dict) or part not in cur:
            raise ConfigError(f"Konfigurasi hilang: '{dotted}'")
        cur = cur[part]
    return cur


def validate_config(cfg: Dict[str, Any]) -> None:
    """Validasi struktur + tipe + rentang. Raise ConfigError saat invalid."""
    if not isinstance(cfg, dict):
        raise ConfigError("config harus berupa mapping/dict top-level.")

    errors: List[str] = []
    for path, expected_type, predicate, desc in _REQUIRED:
        try:
            value = _get_nested(cfg, path)
        except ConfigError as e:
            errors.append(str(e))
            continue
        if not isinstance(value, expected_type):
            errors.append(
                f"'{path}' ({desc}) harus bertipe {expected_type}, "
                f"didapat {type(value).__name__}"
            )
            continue
        if predicate is not None and not predicate(value):
            errors.append(f"'{path}' ({desc}) tidak lolos validasi: nilai={value!r}")

    # Cross-field validations
    try:
        warn = _get_nested(cfg, "budget.warning_threshold_usd")
        hard = _get_nested(cfg, "budget.hard_limit_usd")
        total = _get_nested(cfg, "budget.total_credit_usd")
        if warn >= hard:
            errors.append("budget.warning_threshold_usd harus < hard_limit_usd")
        if hard > total:
            errors.append("budget.hard_limit_usd tidak boleh melebihi total_credit_usd")
    except ConfigError:
        pass  # akan tertangkap di pengecekan utama

    if errors:
        joined = "\n  - ".join(errors)
        raise ConfigError(
            f"Konfigurasi tidak valid ({len(errors)} masalah):\n  - {joined}"
        )
