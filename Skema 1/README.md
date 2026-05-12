# Sentiment Analysis Pipeline - Berita Saham dengan Gemini Batch API

Program Python production-ready untuk memproses sentimen berita saham menggunakan Google Gemini Batch API dengan sistem tahan gangguan dan fault-tolerant.

## 🎯 Fitur Utama

- **Batch Processing**: Memproses hingga 50,000 request per file JSONL
- **Checkpoint & Resume**: Otomatis melanjutkan dari titik terakhir jika program dihentikan
- **Fault-Tolerant**: Error handling lengkap dengan retry logic exponential backoff
- **Fallback Logic**: Menggunakan CSV data sebagai fallback jika URL tidak accessible
- **Comprehensive Logging**: Tracking detail ke file log dan console
- **Production-Ready**: Konfigurasi external, error handling, validasi data

## 📋 Requirements

### System Requirements
- Python 3.8+
- Internet connection untuk Gemini API
- ~100MB disk space untuk batch files (tergantung volume data)

### Data Requirements
Input CSV harus memiliki kolom:
- `bulan`: Bulan dalam format YYYY-MM
- `ticker`: Kode saham (misal: BBRI, TLKM, ASII)
- `keyword`: Kata kunci untuk klasifikasi
- `judul`: Judul berita
- `penerbit`: Nama penerbit
- `tanggal`: Tanggal publikasi
- `deskripsi`: Deskripsi singkat
- `url`: URL berita (optional, akan di-fetch)

## 🚀 Setup & Instalasi

### 1. Clone/Setup Project
```bash
cd labelisasi_data
```

### 2. Install Dependencies
```bash
pip install -r requirements.txt
```

### 3. Setup Google Gemini API
- Buka https://aistudio.google.com/app/apikey
- Generate API key baru
- Set environment variable:

**Windows (Command Prompt):**
```bash
set GEMINI_API_KEY=your_api_key_here
```

**Windows (PowerShell):**
```powershell
$env:GEMINI_API_KEY="your_api_key_here"
```

**Linux/Mac:**
```bash
export GEMINI_API_KEY=your_api_key_here
```

### 4. Siapkan Data
```bash
# Copy sample data atau siapkan CSV Anda sendiri
cp sample_data.csv data_berita.csv
```

### 5. (Optional) Customize Configuration
Edit `config.yaml` sesuai kebutuhan:
```yaml
batch:
  max_requests_per_file: 50000  # Ubah sesuai preferensi
  polling_interval_seconds: 60  # Interval polling status
  max_retries: 3  # Max retry attempts
```

## 📊 Cara Menjalankan

### Basic Usage
```bash
python main.py
```

### Resume dari Interrupted Process
Jika program dihentikan, jalankan kembali command yang sama:
```bash
python main.py
```
Program akan otomatis:
- Membaca `progress.json`
- Melanjutkan dari batch yang belum selesai
- Skip rows yang sudah memiliki status `SUCCESS`

### Full Workflow
1. **Load Data**: Program membaca `data_berita.csv`
2. **Prepare Batches**: Mengelompokkan data ke batch files (.jsonl)
3. **Submit**: Upload batch ke Gemini Batch API
4. **Poll**: Monitor status job setiap 60 detik
5. **Download**: Ambil hasil saat job selesai
6. **Merge**: Gabung hasil ke CSV output dengan kolom tambahan
7. **Save**: Simpan ke `dataset_enriched.csv`

## 📁 File Structure

```
labelisasi_data/
├── main.py                    # Entry point
├── config.yaml                # Konfigurasi
├── requirements.txt           # Dependencies
├── .env.example               # Environment template
├── sample_data.csv            # Contoh data input
├── README.md                  # Dokumentasi ini
│
├── pipeline/
│   ├── __init__.py
│   ├── logger_setup.py        # Setup logging
│   ├── csv_handler.py         # CSV read/write
│   ├── gemini_client.py       # Gemini API client
│   └── batch_processor.py     # Main processor
│
├── batches/                   # Generated batch files
│   ├── batch_0000.jsonl
│   ├── batch_0001.jsonl
│   ├── results_0000.jsonl
│   └── results_0001.jsonl
│
├── progress.json              # Generated tracking file
├── pipeline.log               # Generated log file
├── failed_batches.log         # Generated error log
└── dataset_enriched.csv       # Generated output
```

## 📤 Input & Output

### Input (data_berita.csv)
```csv
bulan,ticker,keyword,judul,penerbit,tanggal,deskripsi,url
2024-01,BBRI,merger,PT Bank Rakyat Indonesia Merger dengan XYZ Bank,Kontan,2024-01-15,Merger strategis antara dua bank terkemuka untuk ekspansi pasar regional,https://example.com/news1
2024-01,TLKM,5G,Telkom Luncurkan Layanan 5G di Jakarta,Bisnis.com,2024-01-16,Telkom telah meluncurkan layanan 5G komersial,https://example.com/news2
```

### Output (dataset_enriched.csv)
Input CSV + 4 kolom baru:
- `sentimen`: Positif | Negatif | Netral
- `skor_sentimen`: -1 (Negatif) | 0 (Netral) | 1 (Positif)
- `ringkasan_ai`: Penjelasan singkat dampak berita
- `status_proses`: SUCCESS | SUCCESS_FALLBACK | FAILED | NO_OUTPUT

```csv
bulan,ticker,keyword,judul,penerbit,tanggal,deskripsi,url,sentimen,skor_sentimen,ringkasan_ai,status_proses
2024-01,BBRI,merger,PT Bank Rakyat Indonesia Merger...,Kontan,2024-01-15,...,https://example.com/news1,Positif,1,Merger ekspansi akan meningkatkan reach pasar,SUCCESS
```

## 📊 Monitoring

### Log Files
- **pipeline.log**: Seluruh log eksekusi dengan timestamp
- **failed_batches.log**: Log batch yang gagal dengan error detail
- **progress.json**: Status tracking dalam format JSON

### Progress Tracking
```json
{
  "batch_jobs": [
    {
      "job_id": "projects/1234/locations/us-central1/batches/5678",
      "batch_index": 0,
      "request_count": 50000,
      "status": "JOB_STATE_SUCCEEDED",
      "submitted_at": "2024-01-20T10:30:00",
      "completed_at": "2024-01-20T10:45:00"
    }
  ],
  "total_rows": 50000,
  "processed_rows": 50000,
  "last_updated": "2024-01-20T10:45:30"
}
```

## ⚙️ Configuration Details

### Batch Settings
```yaml
batch:
  max_requests_per_file: 50000     # Jumlah request per file JSONL
  polling_interval_seconds: 60     # Interval polling (detik)
  max_retries: 3                   # Max retry untuk failed jobs
  retry_delays: [30, 60, 120]     # Exponential backoff (detik)
```

### API Settings
```yaml
api:
  model: "gemini-1.5-flash"        # Model Gemini yang digunakan
```

### Fallback Settings
```yaml
fallback:
  min_content_length: 100           # Min char untuk valid URL content
  use_csv_fallback: true            # Gunakan CSV data sebagai fallback
```

## 🔄 Error Handling & Retry Logic

### Retry Strategy
- **Exponential Backoff**: 30s → 60s → 120s untuk job failures
- **HTTP Errors**: 
  - 429 (Rate Limit): Wait 60s
  - 500/503 (Server Error): Wait 30s
  - Other: Logged sebagai failed batch

### Fallback Logic
Jika URL fetch gagal atau content terlalu pendek (<100 char):
- Program menggunakan `judul` + `deskripsi` dari CSV
- Row ditandai `status_proses = SUCCESS_FALLBACK`
- Mudah diidentifikasi saat evaluasi

### Recovery
Jika program dihentikan:
1. Jalankan command yang sama sekali lagi
2. Program baca `progress.json`
3. Skip rows dengan status `SUCCESS`
4. Lanjutkan batch yang pending
5. Resume automatic

## 🎯 Output Interpretation

### Sentimen Values
- **Positif**: Berita bullish, good news untuk saham
- **Negatif**: Berita bearish, bad news untuk saham
- **Netral**: Tidak ada dampak signifikan

### Status Proses
- **SUCCESS**: Berhasil diproses, output dari API valid
- **SUCCESS_FALLBACK**: Diproses dengan fallback CSV data
- **FAILED**: Error selama processing
- **NO_OUTPUT**: API tidak memberikan output

## 📈 Performance Optimization

### Volume Data
- **100 baris**: ~5 menit
- **1,000 baris**: ~30 menit (1 batch)
- **50,000 baris**: ~1-2 jam (1 batch)
- **200,000 baris**: ~3-4 jam (4 batches)

### Tips Optimization
1. Batches diproses parallel oleh Gemini, tunggu polling status
2. Network stable penting untuk polling updates
3. URL fetch timeout 10s, disesuaikan di config
4. Gunakan `DEBUG` level logging hanya untuk troubleshooting

## 🐛 Troubleshooting

### "GEMINI_API_KEY not found"
```bash
# Windows
set GEMINI_API_KEY=your_key
python main.py

# Linux/Mac
export GEMINI_API_KEY=your_key
python main.py
```

### "Input CSV file not found"
Pastikan file `data_berita.csv` ada di direktori yang sama dengan `main.py`

### Job stuck di "JOB_STATE_RUNNING"
Program akan terus polling setiap 60 detik. Gemini batch process bisa lambat tergantung queue. Tunggu atau interupsi (Ctrl+C) dan jalankan ulang.

### "Error submitting batch"
Cek:
- API key valid dan masih aktif
- Internet connection stabil
- File .jsonl tidak corrupt (cek manual di batches/)
- Gemini API quota tidak exceeded

### HTTP 429 (Rate Limit)
Program sudah handle dengan wait 60s. Jika terus terjadi, kurangi batch size di config.

## 📝 API Cost Estimation

Google Gemini Batch API memiliki harga lebih murah dari regular API (~50% discount).

Estimasi untuk gemini-1.5-flash:
- Input: $0.075 / 1M tokens
- Output: $0.30 / 1M tokens

Contoh: 50,000 news items ≈ $5-15 (tergantung panjang content)

## 📚 Advanced Usage

### Custom System Instruction
Edit `gemini_client.py`, bagian `SYSTEM_INSTRUCTION` untuk customize output format.

### Multiple Input Files
Sesuaikan nama file di `config.yaml`:
```yaml
files:
  input_csv: "data_berita_2024_01.csv"
  output_csv: "dataset_enriched_2024_01.csv"
```

### Batch Size Tuning
Untuk dataset besar (>1M rows), split manual ke beberapa run dengan batch_index berbeda.

## 📞 Support

Untuk issues/questions:
1. Check `pipeline.log` untuk error detail
2. Check `failed_batches.log` untuk batch failures
3. Verify `progress.json` untuk tracking status
4. Review configuration di `config.yaml`

## 📄 License

Project ini untuk tujuan analisis data saham Indonesia.

## ✅ Checklist

Sebelum run production:
- [ ] Gemini API key sudah set di environment
- [ ] Input CSV sudah siap dengan format benar
- [ ] Disk space cukup (terutama untuk batch files)
- [ ] Network connection stable
- [ ] Config sudah di-review dan sesuai kebutuhan
- [ ] Test dengan sample_data.csv terlebih dahulu

---

**Last Updated**: 2024-01-20  
**Version**: 1.0.0  
**Status**: Production Ready
