# 🏗️ TECHNICAL IMPLEMENTATION GUIDE

Panduan teknis lengkap untuk memahami arsitektur dan implementasi pipeline.

---

## 📐 Architecture Overview

```
┌─────────────────────────────────────────────────────────────────┐
│                     USER LAYER                                   │
│                   main.py (Entry Point)                          │
└─────────────────────────────────────────────────────────────────┘
                            │
                            ▼
┌─────────────────────────────────────────────────────────────────┐
│                    PROCESSING LAYER                              │
│                  BatchProcessor                                  │
│  ┌─────────────┬──────────────┬─────────────┬────────────────┐  │
│  │  Prepare    │  Create      │  Submit     │  Poll & Wait   │  │
│  │  Batches    │  Batch Files │  to API     │               │  │
│  └─────────────┴──────────────┴─────────────┴────────────────┘  │
│         │             │             │              │             │
└─────────┼─────────────┼─────────────┼──────────────┼─────────────┘
          │             │             │              │
          ▼             ▼             ▼              ▼
┌────────────────┐ ┌──────────────┐ ┌──────────────┐ ┌──────────────┐
│ CSVHandler     │ │GeminiClient  │ │GeminiClient  │ │ProgressTracker
│ - Load CSV     │ │ - Create     │ │ - Submit     │ │ - Track jobs
│ - Validate     │ │   requests   │ │   batch      │ │ - Resume
│ - Get rows     │ │ - Create     │ │ - Get status │ │
│ - Update       │ │   .jsonl     │ │ - Download   │ │
│ - Save CSV     │ │   files      │ │   results    │ │
└────────────────┘ └──────────────┘ └──────────────┘ └──────────────┘
       │                │                  │               │
       └────────────────┼──────────────────┼───────────────┘
                        │
                        ▼
        ┌───────────────────────────────┐
        │    GOOGLE GEMINI BATCH API    │
        │  gemini-1.5-flash model       │
        └───────────────────────────────┘
```

---

## 🔄 Data Flow & Processing Pipeline

### Phase 1: DATA PREPARATION

```
Input: data_berita.csv
    │
    ├─> Load CSV
    │   └─> Validate required columns
    │       └─> Check for null values
    │
    ├─> Identify rows to process
    │   └─> Skip rows with status_proses = "SUCCESS"
    │
    └─> Create batches
        └─> Split into groups (max 50,000 per batch)
            └─> For each batch:
                ├─> For each row:
                │   ├─> Fetch URL content (timeout: 10s)
                │   │   └─> Fallback to CSV data if fail
                │   │
                │   └─> Create Gemini request
                │       ├─> custom_id: row_{index}
                │       ├─> system_instruction: sentiment analysis
                │       ├─> user_message: news content
                │       └─> generation_config: temperature, max_tokens
                │
                └─> Write to .jsonl file
```

### Phase 2: BATCH SUBMISSION

```
Batch Files (.jsonl)
    │
    ├─> Format validation
    │   └─> Each line is valid JSON
    │
    ├─> Submit to Gemini API
    │   ├─> Return: job_id
    │   └─> Track in progress.json
    │
    └─> Record:
        ├─> job_id
        ├─> batch_index
        ├─> request_count
        ├─> status: "SUBMITTED"
        └─> timestamp
```

### Phase 3: JOB POLLING

```
Every 60 seconds:
    │
    ├─> Check job status via API
    │   ├─> JOB_STATE_RUNNING: continue polling
    │   │
    │   ├─> JOB_STATE_SUCCEEDED: download results
    │   │
    │   ├─> JOB_STATE_FAILED: 
    │   │   ├─> Log error
    │   │   ├─> Retry with backoff (30s, 60s, 120s)
    │   │   ├─> Max 3 retries
    │   │   └─> If still fail: mark as failed batch
    │   │
    │   └─> HTTP Errors:
    │       ├─> 429 (Rate Limit): wait 60s, retry
    │       ├─> 500/503 (Server): wait 30s, retry
    │       └─> Other: log as failed batch
    │
    └─> Continue until all jobs complete or timeout
```

### Phase 4: RESULTS PROCESSING

```
Results .jsonl (per batch)
    │
    ├─> Parse JSON lines
    │   └─> Extract custom_id and response
    │
    ├─> For each result:
    │   ├─> Parse custom_id → row_index
    │   ├─> Extract from response:
    │   │   ├─> sentimen (Positif/Negatif/Netral)
    │   │   ├─> skor (-1/0/1)
    │   │   ├─> ringkasan (AI explanation)
    │   │   └─> relevan (true/false)
    │   │
    │   └─> Update CSV row:
    │       ├─> sentimen column
    │       ├─> skor_sentimen column
    │       ├─> ringkasan_ai column
    │       └─> status_proses:
    │           ├─> "SUCCESS" if relevan=true
    │           ├─> "SUCCESS_FALLBACK" if used fallback
    │           ├─> "FAILED" if error
    │           └─> "NO_OUTPUT" if no response
    │
    └─> Save to dataset_enriched.csv
```

---

## 🔐 System Prompt & Output Format

### System Instruction (Gemini Model Instruction)
```
Anda adalah expert analyst untuk menentukan sentimen berita saham.
Analisis berita yang diberikan dan tentukan:
1. Sentimen: Positif/Negatif/Netral
2. Skor: -1/0/1
3. Ringkasan: 1-2 kalimat dampak
4. Relevan: true/false untuk ticker

WAJIB output JSON:
{
    "sentimen": "Positif" | "Negatif" | "Netral",
    "skor": -1 | 0 | 1,
    "ringkasan": "penjelasan dampak",
    "relevan": true | false
}
```

### Output JSON Format
```json
{
  "custom_id": "row_42",
  "response": {
    "sentimen": "Positif",
    "skor": 1,
    "ringkasan": "Merger akan memperluas market share dan meningkatkan profitabilitas",
    "relevan": true
  }
}
```

---

## 📊 Checkpoint & Resume Mechanism

### Progress.json Structure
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
    },
    {
      "job_id": "projects/1234/locations/us-central1/batches/9012",
      "batch_index": 1,
      "request_count": 30000,
      "status": "JOB_STATE_RUNNING",
      "submitted_at": "2024-01-20T10:31:00",
      "completed_at": null
    }
  ],
  "total_rows": 80000,
  "processed_rows": 50000,
  "last_updated": "2024-01-20T10:50:00"
}
```

### Resume Logic
```python
1. Load progress.json
2. For each batch_job:
   - If status != "JOB_STATE_SUCCEEDED":
     └─> Add to pending_jobs for polling
   - If status == "JOB_STATE_SUCCEEDED":
     └─> Skip (already processed)
3. Load CSV
4. For each row:
   - If status_proses == "SUCCESS":
     └─> Skip (already processed)
   - Else:
     └─> Add to rows_to_process
5. Continue from where left off
```

---

## ⚙️ Error Handling & Retry Strategy

### Retry Logic with Exponential Backoff

```
Failed Job Retry Flow:
    │
    ├─> Attempt 1: FAIL
    │   └─> Wait 30 seconds
    │
    ├─> Attempt 2 (60s later): FAIL
    │   └─> Wait 60 seconds
    │
    ├─> Attempt 3 (120s later): FAIL
    │   └─> Wait 120 seconds
    │
    ├─> Attempt 4 (240s later): FAIL
    │   └─> Log as failed_batch
    │       └─> Mark rows as status_proses = "FAILED"
    │           └─> Move to next batch
    │
    └─> Max retries exceeded
```

### Error Categories

| Error | Handling |
|-------|----------|
| HTTP 429 | Rate limit - wait 60s, retry polling |
| HTTP 500/503 | Server error - wait 30s, retry polling |
| Job fails | Max 3 retries with exponential backoff |
| URL timeout | Use CSV data fallback |
| URL fetch error | Use CSV data fallback |
| JSON parse error | Mark as FAILED |
| No API response | Mark as NO_OUTPUT |

### Fallback Logic

```python
For each row:
    try:
        content = fetch_url(url, timeout=10)
        if len(content) < 100:  # Min length check
            content = None
    except:
        content = None
    
    if content is None and config['fallback']['use_csv_fallback']:
        # Use CSV data
        content = judul + " " + deskripsi
        use_fallback_flag = True
    
    # Create request with available content
    request = create_batch_request(..., content=content)
    
    # Later, mark status based on relevance
    if use_fallback_flag:
        status = "SUCCESS_FALLBACK"
    else:
        status = "SUCCESS"
```

---

## 📝 Logging System

### Log Format
```
[TIMESTAMP][LEVEL] message
[2024-01-20 10:30:00][INFO] CSV loaded: 1000 rows
[2024-01-20 10:30:05][ERROR] Failed to fetch URL: https://...
```

### Log Levels
- `DEBUG`: Detailed info untuk debugging
- `INFO`: General pipeline events (default)
- `WARNING`: Recoverable issues (fallbacks, retries)
- `ERROR`: Failures yang impact processing
- `CRITICAL`: Fatal errors

### Log Output
1. **Console**: Real-time monitoring
2. **pipeline.log**: Persistent file logging
3. **failed_batches.log**: Separate error tracking

---

## 🔧 Configuration Management

### config.yaml Hierarchy
```yaml
files:
  input_csv: "data_berita.csv"           # Input file
  output_csv: "dataset_enriched.csv"     # Output file
  progress_file: "progress.json"         # Checkpoint file
  pipeline_log: "pipeline.log"           # Log file
  failed_log: "failed_batches.log"       # Error log
  batches_dir: "batches"                 # Batch files directory

batch:
  max_requests_per_file: 50000           # Batch size
  polling_interval_seconds: 60           # Polling frequency
  max_retries: 3                         # Retry attempts
  retry_delays: [30, 60, 120]           # Backoff delays

api:
  model: "gemini-1.5-flash"              # Model selection

fallback:
  min_content_length: 100                # Min URL content length
  use_csv_fallback: true                 # Enable fallback

logging:
  level: "INFO"                          # Log level
  format: "[%(asctime)s][%(levelname)s]" # Log format
  date_format: "%Y-%m-%d %H:%M:%S"      # Timestamp format

http:
  timeout: 10                            # URL fetch timeout
  max_retries_url: 2                     # URL retry attempts
```

---

## 📦 Module Structure

### pipeline/logger_setup.py
- `setup_logger()`: Configure logging untuk file + console

### pipeline/csv_handler.py
- `CSVHandler`: Handle CSV operations
  - `load_csv()`: Load dan validate CSV
  - `get_rows_to_process()`: Get rows belum diproses
  - `update_row()`: Update row dengan hasil
  - `save_csv()`: Save hasil ke file output
  - `get_statistics()`: Get statistik processing

### pipeline/gemini_client.py
- `GeminiClient`: Interface ke Gemini API
  - `create_batch_request()`: Create single request
  - `create_batch_file()`: Write JSONL file
  - `submit_batch()`: Submit ke API
  - `get_batch_status()`: Check job status
  - `get_batch_results()`: Download results

### pipeline/batch_processor.py
- `ProgressTracker`: Track progress dalam JSON
  - `add_job()`: Track submitted job
  - `update_job_status()`: Update status
  - `get_pending_jobs()`: Get jobs to poll

- `BatchProcessor`: Main orchestrator
  - `prepare_batches()`: Prepare data ke batches
  - `create_batch_files()`: Create .jsonl files
  - `submit_batches()`: Submit ke API
  - `poll_and_wait()`: Poll job status
  - `download_and_merge_results()`: Process results
  - `_fetch_url_content()`: Fetch URL content
  - `_merge_results()`: Merge ke CSV
  - `_log_failed_batch()`: Log failures
  - `_log_statistics()`: Print final stats

---

## 🚀 Performance Characteristics

### Processing Speed
- CSV load: ~1s per 10,000 rows
- Batch file creation: ~5s per 50,000 requests
- API submission: ~1s per batch
- Polling: ~1s per status check (every 60s)
- Results merge: ~5s per 50,000 results

### Memory Usage
- CSV storage: ~1MB per 1,000 rows (typical)
- Batch file: ~2MB per 50,000 requests
- Runtime: ~50-100MB (stable, no growth)

### Network
- Upload per batch: ~2-5MB
- Download per batch: ~1-3MB
- Polling: ~1KB (minimal)

---

## 📊 Example Execution Timeline

```
Time    Action                          Status
────    ──────                          ──────
00:00   Start program
00:02   Load CSV (1000 rows)            ✓
00:03   Validate columns                ✓
00:05   Create batch_0000.jsonl         ✓ 1000 requests
00:06   Submit batch_0000               ✓ job_id = abc123
01:06   Poll job_abc123                 RUNNING
02:06   Poll job_abc123                 RUNNING
03:06   Poll job_abc123                 SUCCEEDED
03:08   Download results                ✓
03:13   Merge to CSV                    ✓ 990 success, 10 fallback
03:14   Save output                     ✓ dataset_enriched.csv
03:14   Log statistics                  ✓
03:15   Complete                        ✓
```

---

## 🔍 Monitoring & Debugging

### Check Progress Real-time
```bash
# Watch log file
tail -f pipeline.log

# Check progress.json
cat progress.json | python -m json.tool

# Check failed batches
cat failed_batches.log
```

### Debug Mode
Set in config.yaml:
```yaml
logging:
  level: "DEBUG"
```

Output akan lebih verbose dengan debug info.

### Common Issues & Solutions

| Issue | Solution |
|-------|----------|
| API key invalid | Re-export env var, verify in aistudio |
| CSV columns missing | Check file encoding (UTF-8), column names exact |
| Batch stuck | Normal - wait for polling or Ctrl+C + resume |
| Memory high | Check physical memory, may need smaller batch size |
| No output | Check internet, check failed_batches.log |

---

**Version**: 1.0.0 | **Last Updated**: 2024-01-20
