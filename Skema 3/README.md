# Skema 3 — Grok Sentiment Pipeline (Budget-Aware)

Pipeline asinkron untuk melabeli sentimen berita saham menggunakan **Grok API
(xAI)** dengan **single API key** dan kontrol biaya ketat. Dibandingkan Skema 1
& 2 yang fokus rotasi multi-key, Skema 3 fokus pada **budget guardrails**:
estimasi biaya pra-request, tracking aktual via `usage`, threshold WARNING/HALT,
dan IDR conversion di laporan akhir.

| Aspek                | Skema 2 (Gemini)              | **Skema 3 (Grok)**                        |
|----------------------|-------------------------------|-------------------------------------------|
| API                  | Gemini multi-key              | Grok single-key (xAI)                     |
| Auth                 | `?key=` di URL                | `Authorization: Bearer ...`               |
| Concurrency          | 10                            | 20                                        |
| Batch size           | 100                           | 200                                       |
| Delay                | jitter per request            | delay per batch                           |
| Biaya                | tidak ditrack                 | **BudgetTracker + WARNING/HALT**          |
| Truncation           | tidak                         | **middle-truncation (judul+penutup utuh)**|
| Schema validation    | implisit                      | `validate_config()` di startup            |
| Final report         | distribusi per ticker         | + total token + USD + **IDR**             |

---

## 1. Instalasi

```bash
pip install -r requirements.txt
```

Dependensi: `aiohttp`, `aiosqlite`, `pandas`, `python-dotenv`, `PyYAML`, `tqdm`.

## 2. Konfigurasi API key

```bash
cp .env.example .env
# isi:
XAI_API_KEY=xai-XXXXXXXXXXXXXXXXXXXXXXXXXXXXXXXXXXXX
```

Atau set environment variable langsung sebelum menjalankan.

## 3. Konfigurasi pipeline (`config.yaml`)

Bagian yang paling sering diubah:

```yaml
api:
  model: grok-3-mini-fast
  price_per_million_input_usd: 0.60
  price_per_million_output_usd: 4.00

budget:
  total_credit_usd: 150.00
  warning_threshold_usd: 7.00
  hard_limit_usd: 140.00
  persist_every_n_requests: 100

processing:
  concurrency: 20
  batch_size: 200
  inter_batch_delay_seconds: 0.5
  summary_every_n_rows: 1000

prompt:
  max_input_tokens: 800
  chars_per_token: 4

currency:
  usd_to_idr: 16200
```

`validate_config()` akan menolak startup jika ada nilai invalid (mis.
`warning_threshold >= hard_limit`, `hard_limit > total_credit`).

## 4. Menjalankan

```bash
python main.py                              # default
python main.py --config my.yaml             # config lain
python main.py --input data.csv --concurrency 40 --batch-size 500
python main.py --reset                      # hapus progress.db + budget_tracker.json
python main.py --yes-on-halt                # auto-konfirmasi saat budget halt
```

## 5. Output

| File                     | Isi |
|--------------------------|-----|
| `dataset_enriched.csv`   | CSV input + kolom `sentimen, skor_sentimen, ringkasan_ai, status_proses, token_used` |
| `final_report.txt`       | Distribusi sentimen per ticker, total token, biaya USD & **IDR** |
| `monitoring_log.jsonl`   | Snapshot ringkasan setiap N row (default 1000) |
| `budget_tracker.json`    | State budget kumulatif (di-flush tiap 100 request) |
| `progress.db`            | SQLite checkpoint (tabel `processed_rows` + `budget_log`) |

## 6. Arsitektur

```
                ┌────────────────────────┐
                │   main.py + CLI args   │
                │   validate_config()    │
                └───────────┬────────────┘
                            │
                    ┌───────▼────────┐
                    │ BatchProcessor │ ── async-gather per 200 row
                    └───────┬────────┘    delay 0.5s antar batch
            Semaphore(20)   │             circuit breaker (3 fb gagal → 5 mnt)
                    ┌───────▼────────┐
                    │ GrokAsyncClient│ ── 4-tier retry:
                    └───────┬────────┘    429→exp backoff 5,10,20,40,80 (×5)
                            │              5xx→delay 10s (×3)
                            │              400→shrink 50% (×2)
                            │              conn→delay 5s (×3)
       ┌────────────────────┼────────────────────┐
       │                    │                    │
┌──────▼───────┐  ┌─────────▼────────┐  ┌────────▼────────┐
│BudgetTracker │  │  CheckpointDB    │  │     Monitor     │
│ per-request  │  │  processed_rows  │  │  tqdm + jsonl   │
│ WARN/HALT    │  │  budget_log      │  │  summary/1000   │
│ persist 100  │  └──────────────────┘  └─────────────────┘
└──────────────┘
```

## 7. Strategi biaya

**Estimasi pra-request** (`BudgetTracker.estimate_tokens`):
`tokens ≈ len(text) / chars_per_token`. Dipakai sebelum kirim untuk sanity-check.

**Aktual post-response**: ambil `usage.prompt_tokens` + `usage.completion_tokens`
dari body Grok → masukkan ke `record_usage()` → hitung biaya:

```
cost_usd = in_tokens * price_in / 1e6 + out_tokens * price_out / 1e6
```

**Threshold**:
- `>= warning_threshold_usd` → cetak WARNING ke stderr (sekali).
- `>= hard_limit_usd` → set `must_halt=True`. BatchProcessor cek flag ini
  **sebelum tiap batch** baru. Kalau halt, pipeline berhenti dan minta
  konfirmasi user via stdin (atau auto-yes dengan `--yes-on-halt`).

## 8. Smart middle truncation

Bagian "Konten" prompt diiris dari tengah saat melebihi `max_input_tokens`:

```
[Tanggal: ...][Penerbit: ...][Keyword: ...]
Paragraf 1, Paragraf 2 (judul + lead)
...[konten dipangkas]...
Paragraf penutup, kesimpulan
```

Rasionalisasi: pada berita bursa, pembukaan dan kesimpulan biasanya membawa
sinyal terkuat; pengulangan / kutipan tengah sering kali tidak bertambah nilai.

## 9. Kebijakan retry

| Kategori     | Pola                                         | Source |
|--------------|----------------------------------------------|---|
| 429          | Exponential backoff `base × 2^n`, max 5      | [grok_async_client.py:172-181](pipeline/grok_async_client.py#L172-L181) |
| 5xx          | Delay tetap 10s, max 3                       | [grok_async_client.py:182-189](pipeline/grok_async_client.py#L182-L189) |
| 400          | Pangkas prompt 50%, max 2                    | [grok_async_client.py:190-198](pipeline/grok_async_client.py#L190-L198) |
| Connection   | Delay 5s, max 3                              | [grok_async_client.py:205-213](pipeline/grok_async_client.py#L205-L213) |
| Semua habis  | → fallback prompt; jika gagal lagi → `FAILED_PERMANENT` |   |
| 3× berturut  | Tidur 5 menit (`fallback_circuit_breaker`)   | [batch_processor.py:91-100](pipeline/batch_processor.py#L91-L100) |

## 10. Reset / inspeksi

```bash
# reset bersih
python main.py --reset

# lihat progress
sqlite3 progress.db "SELECT status, COUNT(*) FROM processed_rows GROUP BY status;"

# trail biaya
sqlite3 progress.db "SELECT * FROM budget_log ORDER BY checkpoint_time DESC LIMIT 10;"

# stream summary live
tail -f monitoring_log.jsonl | jq
```
