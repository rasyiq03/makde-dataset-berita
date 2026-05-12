# Skema 2 — Async Gemini Sentiment Pipeline

Pipeline asinkron untuk melabeli sentimen berita saham Indonesia memakai Gemini
API dengan **rotasi multi-key**, **token bucket per-key**, **checkpoint SQLite**,
dan **retry berlapis 4-level**.

Berbeda dengan **Skema 1** yang bersifat sekuensial/batch sederhana, Skema 2:

| Aspek | Skema 1 | **Skema 2** |
|---|---|---|
| Concurrency | sync / threaded | `asyncio` + `aiohttp` + `Semaphore` |
| Key rotation | manual | round-robin + token-bucket + cooldown |
| Resume | per-file | per-row via SQLite |
| Fallback | tidak ada | 4-level (retry → rotate → fallback prompt → permanent) |
| Output | CSV saja | CSV + JSONL error log + statistics report |

---

## 1. Instalasi

```bash
pip install -r requirements.txt
```

Dependensi inti: `aiohttp`, `aiosqlite`, `pandas`, `python-dotenv`, `PyYAML`, `tqdm`.

## 2. Konfigurasi API key

Pilih salah satu:

**Opsi A — `.env`** (disarankan):
```bash
cp .env.example .env
# edit .env:
GEMINI_API_KEYS=AIza...key1,AIza...key2,AIza...key3
```

**Opsi B — `api_keys.txt`** (satu key per baris):
```bash
cp api_keys.txt.example api_keys.txt
# edit isinya
```

Program otomatis membaca env dulu; jika kosong, fallback ke file.

## 3. Konfigurasi pipeline

Edit `config.yaml`:

```yaml
api:
  model: gemini-1.5-flash
  rpm_limit_per_key: 15        # free-tier 1.5-flash ≈ 15 RPM
  rpm_safe_threshold: 0.8      # rotasi early di 80% RPM
  cooldown_seconds: 60

processing:
  concurrency: 10              # asyncio.Semaphore
  batch_size: 100              # baris per gather()
  jitter_min_seconds: 1.0      # delay random per request
  jitter_max_seconds: 3.0
  summary_every_n_rows: 500
```

## 4. Menjalankan

```bash
# normal run (lanjut dari checkpoint terakhir)
python main.py

# pakai config lain
python main.py --config experiments.yaml

# override CLI
python main.py --input my_data.csv --concurrency 20 --batch-size 200

# mulai ulang dari awal
python main.py --reset
```

## 5. Output

| File | Isi |
|---|---|
| `dataset_enriched.csv` | CSV input + kolom `sentimen, skor_sentimen, ringkasan_ai, status_proses` |
| `statistics_report.txt` | Distribusi sentimen per ticker + breakdown status |
| `error_log.jsonl` | Satu error per baris JSON (timestamp, row_index, key, error) |
| `progress.db` | SQLite checkpoint — hapus untuk reset |

## 6. Arsitektur

```
                 ┌────────────────────┐
                 │   main.py (CLI)    │
                 └─────────┬──────────┘
                           │
                  ┌────────▼─────────┐
                  │ BatchProcessor   │  ── async-gather per batch 100
                  └────────┬─────────┘
              Semaphore(N) │  jitter 1–3s
                  ┌────────▼─────────┐
                  │ GeminiAsyncClient│ ── Level 1: retry same key (×2)
                  └────────┬─────────┘    Level 2: rotate key (×2)
                           │              Level 3: fallback prompt
                           │              Level 4: FAILED_PERMANENT
        ┌──────────────────┼──────────────────┐
        │                  │                  │
┌───────▼──────┐  ┌────────▼──────┐  ┌────────▼─────┐
│ApiKeyManager │  │ CheckpointDB  │  │ ErrorLogger  │
│ round-robin  │  │   (aiosqlite) │  │  (JSONL)     │
│ token bucket │  │ resume per row│  │              │
│ cooldown 60s │  └───────────────┘  └──────────────┘
└──────────────┘
```

### Algoritma kunci

**Token bucket per key.** Setiap key punya `tokens = rpm_limit`, terisi ulang
dengan laju `rpm_limit / 60` token per detik. Request mengkonsumsi 1 token.
Saat token tersisa < `(1 − rpm_safe_threshold) × rpm_limit` (default 20%), key
dianggap **tidak tersedia** sementara dan rotator melompat ke key lain — ini
**early rotation**, mencegah 429.

**Cooldown.** Saat 429/quota exceeded terdeteksi:
- `is_exhausted = True`
- `cooldown_until = now + 60s`
- Saat semua key exhausted, `acquire()` **tidur** sampai cooldown terdekat
  selesai (bukan crash).

**Resume.** `CheckpointDB.get_processed_indices()` mengembalikan
`row_index` yang sudah `SUCCESS / FALLBACK / FAILED_PERMANENT`. Run berikutnya
skip otomatis.

## 7. Skema JSON output AI

Tiap baris dipaksa memakai `generationConfig.responseMimeType = "application/json"`:

```json
{
  "sentimen": "Positif | Negatif | Netral",
  "skor": -1 | 0 | 1,
  "ringkasan": "maksimal 2 kalimat",
  "relevan": true | false
}
```

Jika model bocor markdown / teks lain, parser akan:
1. Strip code-fence ```` ``` ````.
2. Mencoba `json.loads` langsung.
3. Mengekstrak blok `{...}` dengan regex.
4. Jika tetap gagal → `PermanentError` → naik ke layer fallback.

## 8. Tuning untuk dataset besar (>100k baris)

- Tambah `concurrency` selama RPM total (`rpm_limit_per_key × jumlah_key`) lebih
  besar dari `concurrency / jitter_rata2`. Contoh: 10 key × 15 RPM = 150 RPM,
  jitter rata-rata 2s → throughput aman ≈ 30 req/s, jadi concurrency 20–30 OK.
- Naikkan `batch_size` (mis. 500) untuk mengurangi overhead orkestrasi.
- `summary_every_n_rows` 2000 di prod, 100 di debugging.
- Pantau `error_log.jsonl` dengan `tail -f error_log.jsonl | jq`.

## 9. Reset & re-run

```bash
# reset penuh (hapus DB dan log)
python main.py --reset
rm error_log.jsonl

# atau re-run hanya yang FAILED_PERMANENT
sqlite3 progress.db "DELETE FROM processed_rows WHERE status='FAILED_PERMANENT';"
python main.py
```
