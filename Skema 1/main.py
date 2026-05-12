"""
SENTIMENT ANALYSIS PIPELINE UNTUK BERITA SAHAM MENGGUNAKAN GEMINI BATCH API

INSTALASI:
    1. Install dependencies:
       pip install -r requirements.txt
    
    2. Setup Google Gemini API:
       - Dapatkan API key dari https://aistudio.google.com/app/apikey
       - Export ke environment variable:
         Windows: set GEMINI_API_KEY=your_api_key
         Linux/Mac: export GEMINI_API_KEY=your_api_key

CARA MENJALANKAN:
    1. Siapkan file CSV input dengan nama 'data_berita.csv' berisi kolom:
       [bulan, ticker, keyword, judul, penerbit, tanggal, deskripsi, url]
    
    2. Jalankan program:
       python main.py
    
    3. Monitor progress di:
       - pipeline.log (log file)
       - progress.json (tracking progress)
       - batches/ (directory dengan .jsonl files)
       - dataset_enriched.csv (output akhir)

FITUR:
    ✓ Batch processing hingga 50,000 requests per file
    ✓ Checkpoint & Resume capability
    ✓ Polling status job setiap 60 detik
    ✓ Retry logic dengan exponential backoff
    ✓ Error handling untuk HTTP 429, 500, 503
    ✓ Fallback ke CSV data jika URL tidak accessible
    ✓ Comprehensive logging
"""

import os
import sys
import yaml
import logging
import time
from pathlib import Path
from datetime import datetime

from pipeline.logger_setup import setup_logger
from pipeline.batch_processor import BatchProcessor
from pipeline.csv_handler import CSVHandler


def load_config(config_file: str = "config.yaml") -> dict:
    """
    Load configuration dari YAML file.
    
    Args:
        config_file: path ke config file
    
    Returns:
        Configuration dictionary
    """
    config_path = Path(config_file)
    if not config_path.exists():
        raise FileNotFoundError(f"Config file tidak ditemukan: {config_file}")
    
    with open(config_path, 'r', encoding='utf-8') as f:
        config = yaml.safe_load(f)
    
    return config


def get_api_key() -> str:
    """
    Get Gemini API key dari environment variable.
    
    Returns:
        API key string
    
    Raises:
        ValueError: jika API key tidak ditemukan
    """
    api_key = os.environ.get('GEMINI_API_KEY')
    if not api_key:
        raise ValueError(
            "GEMINI_API_KEY environment variable tidak ditemukan.\n"
            "Set di command line:\n"
            "  Windows: set GEMINI_API_KEY=your_key\n"
            "  Linux/Mac: export GEMINI_API_KEY=your_key"
        )
    return api_key


def validate_input_csv(csv_file: str) -> bool:
    """
    Validate bahwa input CSV ada dan memiliki struktur yang benar.
    
    Args:
        csv_file: path ke CSV file
    
    Returns:
        True jika valid, False sebaliknya
    """
    if not Path(csv_file).exists():
        print(f"ERROR: Input CSV file tidak ditemukan: {csv_file}")
        return False
    
    try:
        handler = CSVHandler(csv_file, "dummy.csv")
        handler.load_csv()
        return True
    except Exception as e:
        print(f"ERROR: Invalid CSV file: {e}")
        return False


def main():
    """Main entry point untuk pipeline."""
    
    try:
        # Load configuration
        print("Loading configuration...")
        config = load_config("config.yaml")
        
        # Setup logging
        log_level = getattr(logging, config['logging']['level'])
        logger = setup_logger(
            name='gemini_pipeline',
            log_file=config['files']['pipeline_log'],
            level=log_level,
            log_format=config['logging']['format'],
            date_format=config['logging']['date_format']
        )
        
        logger.info("=" * 70)
        logger.info("SENTIMENT ANALYSIS PIPELINE - START")
        logger.info("=" * 70)
        logger.info(f"Timestamp: {datetime.now().isoformat()}")
        logger.info(f"Configuration: {config['files']['input_csv']}")
        
        # Get API key
        logger.info("Validating API key...")
        api_key = get_api_key()
        
        # Validate input CSV
        logger.info(f"Validating input CSV: {config['files']['input_csv']}")
        if not validate_input_csv(config['files']['input_csv']):
            logger.error("Input CSV validation failed")
            sys.exit(1)
        
        # Initialize batch processor
        logger.info("Initializing batch processor...")
        processor = BatchProcessor(
            config=config,
            csv_file=config['files']['input_csv'],
            api_key=api_key
        )
        
        # Prepare batches
        logger.info("Preparing data batches...")
        batches = processor.prepare_batches()
        
        if not batches:
            logger.warning("No data to process")
            return
        
        # Create batch files
        logger.info("Creating batch files...")
        batch_files = processor.create_batch_files(batches)
        
        # Submit batches
        logger.info("Submitting batches to Gemini API...")
        job_ids = processor.submit_batches(batch_files)
        
        if not job_ids:
            logger.error("No jobs submitted successfully")
            sys.exit(1)
        
        # Poll and wait for completion
        logger.info(f"Polling {len(job_ids)} jobs...")
        processor.poll_and_wait(job_ids)
        
        # Download and merge results
        logger.info("Downloading and merging results...")
        processor.download_and_merge_results(job_ids)
        
        logger.info("=" * 70)
        logger.info("SENTIMENT ANALYSIS PIPELINE - COMPLETED")
        logger.info("=" * 70)
        logger.info(f"Output CSV: {config['files']['output_csv']}")
        logger.info(f"Timestamp: {datetime.now().isoformat()}")
        
    except FileNotFoundError as e:
        print(f"ERROR: {e}")
        sys.exit(1)
    except ValueError as e:
        print(f"ERROR: {e}")
        sys.exit(1)
    except KeyboardInterrupt:
        logger.warning("Pipeline interrupted by user")
        logger.info("Progress saved. You can resume by running the script again.")
        sys.exit(0)
    except Exception as e:
        logger.error(f"Unexpected error: {e}", exc_info=True)
        sys.exit(1)


if __name__ == "__main__":
    main()
