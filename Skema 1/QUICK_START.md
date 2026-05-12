# ⚡ Quick Start Guide

Panduan cepat untuk memulai sentiment analysis pipeline dalam 5 menit.

## 1️⃣ Setup Awal (2 menit)

### Install Dependencies
```bash
pip install -r requirements.txt
```

### Setup API Key
**Windows (Command Prompt):**
```bash
set GEMINI_API_KEY=your_api_key_from_https://aistudio.google.com/app/apikey
```

**Windows (PowerShell):**
```powershell
$env:GEMINI_API_KEY="your_api_key"
```

**Linux/Mac:**
```bash
export GEMINI_API_KEY="your_api_key"
```

## 2️⃣ Prepare Data (1 menit)

### Option A: Gunakan Sample Data
```bash
# Already ada: sample_data.csv
# Just copy ke data_berita.csv
copy sample_data.csv data_berita.csv
```

### Option B: Gunakan Data Anda Sendiri
Pastikan CSV memiliki kolom:
```
bulan, ticker, keyword, judul, penerbit, tanggal, deskripsi, url
```

## 3️⃣ Validate Setup (1 menit)

```bash
# Run validation tests
python test_and_validate.py --all
```

Expected output:
```
✓ CSV Structure ...................... ✓ PASS
✓ Gemini API ....................... ✓ PASS
✓ Configuration .................... ✓ PASS
✓ Batch Creation ................... ✓ PASS

✓ All tests passed! Ready untuk run main.py
```

## 4️⃣ Run Pipeline (1 menit)

```bash
python main.py
```

Monitor output:
```
[2024-01-20 10:30:00][INFO] Loading configuration...
[2024-01-20 10:30:01][INFO] CSV loaded: 1000 rows, 8 columns
[2024-01-20 10:30:05][INFO] Batch file created: batches/batch_0000.jsonl (1000 requests)
[2024-01-20 10:30:10][INFO] Batch submitted: projects/123/batches/abc
[2024-01-20 10:30:70][INFO] Job status: JOB_STATE_RUNNING
...
[2024-01-20 10:45:30][INFO] SENTIMENT ANALYSIS PIPELINE - COMPLETED
[2024-01-20 10:45:30][INFO] Output CSV: dataset_enriched.csv
```

## 5️⃣ Check Results (immediately)

Output file tersedia sebagai: `dataset_enriched.csv`

Lihat beberapa baris:
```bash
# Windows
type dataset_enriched.csv | head -5

# Linux/Mac
head -5 dataset_enriched.csv
```

Kolom output:
- `sentimen`: Positif | Negatif | Netral
- `skor_sentimen`: 1 | 0 | -1
- `ringkasan_ai`: AI summary dampak berita
- `status_proses`: SUCCESS | SUCCESS_FALLBACK | FAILED | NO_OUTPUT

---

## 🔄 Resume Processing (jika interrupted)

Jika program di-stop (Ctrl+C):
```bash
python main.py
```

Program akan:
✓ Baca `progress.json`  
✓ Skip rows dengan status `SUCCESS`  
✓ Lanjut batch yang pending  

---

## 📊 Monitoring

### Real-time Log
```bash
# Watch log file
tail -f pipeline.log

# Or di Windows
Get-Content pipeline.log -Wait
```

### Check Progress
```bash
# View progress.json
type progress.json | more

# View failed batches
type failed_batches.log
```

### Statistics
Final stats tampil di console dan log:
```
============================================================
FINAL STATISTICS
============================================================
Total rows: 1000
Success: 980
Success (Fallback): 15
Failed: 3
No Output: 2
Pending: 0
============================================================
```

---

## ⚙️ Common Configurations

### Process Lebih Banyak Data Sekaligus
Edit `config.yaml`:
```yaml
batch:
  max_requests_per_file: 100000  # Default 50000, naik ke 100000
  polling_interval_seconds: 30   # Polling lebih cepat (default 60)
```

### Disable URL Fetch (gunakan CSV data only)
Edit `config.yaml`:
```yaml
fallback:
  use_csv_fallback: true  # Keep true
  min_content_length: 0   # Set 0 untuk accept semua content
```

### Debug Mode
Edit `config.yaml`:
```yaml
logging:
  level: "DEBUG"  # Default INFO, change ke DEBUG
```

---

## ❓ FAQ

### Q: Berapa lama processing?
A: Depends on:
- Data volume: 1000 rows ≈ 20-30 menit
- Network: Polling setiap 60 detik
- Gemini queue: Bisa lambat jika banyak request

### Q: API key tidak valid
A:
```bash
# Re-check environment variable
echo %GEMINI_API_KEY%  # Windows
echo $GEMINI_API_KEY   # Linux/Mac

# Get new key from: https://aistudio.google.com/app/apikey
```

### Q: CSV file tidak ditemukan
A:
```bash
# Pastikan data_berita.csv ada di folder yang sama dengan main.py
# Or ganti nama di config.yaml:
# files:
#   input_csv: "your_file_name.csv"
```

### Q: Batch stuck di "RUNNING"
A: Normal! Gemini API bisa lambat. Program terus polling. Tunggu atau:
```bash
Ctrl+C  # Stop program
python main.py  # Resume - tidak akan re-process sukses rows
```

### Q: CPU/Memory usage tinggi
A: Normal untuk batch file parsing. Bukan memory leak - bersih after completion.

---

## 📈 Data Pipeline Stages

```
1. LOAD CSV
   └─> Validate struktur
   └─> Prepare rows to process

2. CREATE BATCHES
   └─> Split data ke batch files (.jsonl)
   └─> Fetch URL content (optional)
   └─> Create batch requests

3. SUBMIT
   └─> Upload ke Gemini API
   └─> Track job IDs

4. POLL
   └─> Check status setiap 60 detik
   └─> Handle failures & retries

5. DOWNLOAD
   └─> Get results saat job selesai

6. MERGE & SAVE
   └─> Combine results ke CSV
   └─> Save output file

7. LOG STATISTICS
   └─> Print summary to console & log
```

---

## 🚀 Next Steps

1. **More Documentation**: Baca [README.md](README.md) untuk detail lengkap
2. **Advanced Config**: Edit [config.yaml](config.yaml) sesuai kebutuhan
3. **Custom Logic**: Modify [pipeline/](pipeline/) modules untuk custom behavior
4. **Production**: Deploy dengan error handling & monitoring

---

**Ready?** → `python main.py` 🎯
