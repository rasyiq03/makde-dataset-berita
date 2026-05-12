"""
Batch processor untuk orchestrate pipeline processing.
"""

import json
import logging
import time
import requests
from pathlib import Path
from typing import Dict, List, Optional, Tuple
from datetime import datetime
import pandas as pd

from .csv_handler import CSVHandler
from .gemini_client import GeminiClient


logger = logging.getLogger(__name__)


class ProgressTracker:
    """Tracker untuk progress processing."""
    
    def __init__(self, progress_file: str):
        """
        Initialize progress tracker.
        
        Args:
            progress_file: path ke file progress.json
        """
        self.progress_file = Path(progress_file)
        self.data = self._load()
    
    def _load(self) -> Dict:
        """Load progress dari file."""
        if self.progress_file.exists():
            try:
                with open(self.progress_file, 'r') as f:
                    return json.load(f)
            except Exception as e:
                logger.warning(f"Error loading progress file: {e}")
        
        return {
            'batch_jobs': [],
            'total_rows': 0,
            'processed_rows': 0,
            'last_updated': None
        }
    
    def save(self):
        """Save progress ke file."""
        self.data['last_updated'] = datetime.now().isoformat()
        try:
            with open(self.progress_file, 'w') as f:
                json.dump(self.data, f, indent=2)
        except Exception as e:
            logger.error(f"Error saving progress: {e}")
    
    def add_job(self, job_id: str, batch_index: int, request_count: int, status: str = "SUBMITTED"):
        """Add batch job ke progress."""
        self.data['batch_jobs'].append({
            'job_id': job_id,
            'batch_index': batch_index,
            'request_count': request_count,
            'status': status,
            'submitted_at': datetime.now().isoformat(),
            'completed_at': None
        })
        self.save()
    
    def update_job_status(self, job_id: str, status: str):
        """Update status batch job."""
        for job in self.data['batch_jobs']:
            if job['job_id'] == job_id:
                job['status'] = status
                if status == 'JOB_STATE_SUCCEEDED':
                    job['completed_at'] = datetime.now().isoformat()
                break
        self.save()
    
    def get_pending_jobs(self) -> List[Dict]:
        """Get list of pending jobs."""
        return [job for job in self.data['batch_jobs'] 
                if job['status'] in ['SUBMITTED', 'JOB_STATE_RUNNING']]


class BatchProcessor:
    """Main processor untuk batch gemini."""
    
    def __init__(self, config: Dict, csv_file: str, api_key: str):
        """
        Initialize batch processor.
        
        Args:
            config: configuration dictionary
            csv_file: path ke CSV input
            api_key: Gemini API key
        """
        self.config = config
        self.csv_handler = CSVHandler(csv_file, config['files']['output_csv'])
        self.gemini_client = GeminiClient(api_key, config['api']['model'])
        self.progress = ProgressTracker(config['files']['progress_file'])
        self.batches_dir = Path(config['files']['batches_dir'])
        self.batches_dir.mkdir(exist_ok=True)
        
        # Initialize failed batches log
        self.failed_log = config['files']['failed_log']
    
    def prepare_batches(self) -> List[List[Tuple[int, Dict]]]:
        """
        Prepare data ke batch requests.
        
        Returns:
            List of batches, setiap batch adalah list of (index, row_dict)
        """
        # Load CSV
        self.csv_handler.load_csv()
        
        # Get rows yang perlu diproses
        rows = self.csv_handler.get_rows_to_process()
        
        # Split into batches
        max_per_batch = self.config['batch']['max_requests_per_file']
        batches = []
        for i in range(0, len(rows), max_per_batch):
            batch = rows[i:i + max_per_batch]
            batches.append(batch)
        
        logger.info(f"Data prepared: {len(batches)} batches")
        return batches
    
    def create_batch_files(self, batches: List[List[Tuple[int, Dict]]]) -> List[str]:
        """
        Create .jsonl files dari batches.
        
        Args:
            batches: list of batches
        
        Returns:
            List of .jsonl file paths
        """
        batch_files = []
        
        for batch_idx, batch in enumerate(batches):
            requests = []
            
            for row_idx, row_data in batch:
                try:
                    # Coba fetch content dari URL
                    url = row_data.get('url', '')
                    content = self._fetch_url_content(url) if url else None
                    
                    # Create batch request
                    request = self.gemini_client.create_batch_request(
                        custom_id=f"row_{row_idx}",
                        ticker=row_data.get('ticker', ''),
                        judul=row_data.get('judul', ''),
                        deskripsi=row_data.get('deskripsi', ''),
                        content=content
                    )
                    requests.append(request)
                except Exception as e:
                    logger.error(f"Error creating request untuk row {row_idx}: {e}")
                    # Mark as failed but continue
                    self.csv_handler.update_row(row_idx, None, None, str(e), 'FAILED')
            
            # Create batch file
            batch_file = self.batches_dir / f"batch_{batch_idx:04d}.jsonl"
            self.gemini_client.create_batch_file(requests, str(batch_file))
            batch_files.append(str(batch_file))
        
        logger.info(f"Batch files created: {len(batch_files)}")
        return batch_files
    
    def submit_batches(self, batch_files: List[str]) -> List[str]:
        """
        Submit batch files ke Gemini API.
        
        Args:
            batch_files: list of .jsonl file paths
        
        Returns:
            List of job IDs
        """
        job_ids = []
        
        for batch_idx, batch_file in enumerate(batch_files):
            try:
                # Count requests dalam file
                with open(batch_file, 'r') as f:
                    request_count = sum(1 for _ in f)
                
                # Submit batch
                job_id = self.gemini_client.submit_batch(batch_file)
                job_ids.append(job_id)
                
                # Track progress
                self.progress.add_job(job_id, batch_idx, request_count)
                
                logger.info(f"Batch {batch_idx} submitted: {job_id}")
                
                # Small delay between submissions
                if batch_idx < len(batch_files) - 1:
                    time.sleep(2)
            
            except Exception as e:
                logger.error(f"Error submitting batch {batch_idx}: {e}")
                self._log_failed_batch(batch_file, str(e))
                # Lanjut ke batch berikutnya
        
        return job_ids
    
    def poll_and_wait(self, job_ids: List[str], max_wait_hours: float = 24):
        """
        Poll status dari batch jobs dan tunggu completion.
        
        Args:
            job_ids: list of job IDs
            max_wait_hours: max wait time dalam jam
        """
        polling_interval = self.config['batch']['polling_interval_seconds']
        max_retries = self.config['batch']['max_retries']
        retry_delays = self.config['batch']['retry_delays']
        
        start_time = time.time()
        max_wait_seconds = max_wait_hours * 3600
        
        pending_jobs = {jid: 0 for jid in job_ids}  # Track retry count
        
        while pending_jobs and (time.time() - start_time) < max_wait_seconds:
            for job_id in list(pending_jobs.keys()):
                try:
                    # Get job status
                    status_info = self.gemini_client.get_batch_status(job_id)
                    status = status_info['status']
                    
                    logger.info(f"Job {job_id}: {status}")
                    self.progress.update_job_status(job_id, status)
                    
                    if status == 'JOB_STATE_SUCCEEDED':
                        # Job succeeded
                        del pending_jobs[job_id]
                        logger.info(f"Job {job_id} completed successfully")
                    
                    elif status == 'JOB_STATE_FAILED':
                        # Job failed - retry
                        retry_count = pending_jobs[job_id]
                        if retry_count < max_retries:
                            retry_delay = retry_delays[retry_count]
                            logger.warning(
                                f"Job {job_id} failed. Retrying in {retry_delay}s "
                                f"(attempt {retry_count + 1}/{max_retries})"
                            )
                            pending_jobs[job_id] += 1
                            time.sleep(retry_delay)
                        else:
                            logger.error(f"Job {job_id} failed after {max_retries} retries")
                            self._log_failed_batch(job_id, "Max retries exceeded")
                            del pending_jobs[job_id]
                    
                    # Handle HTTP errors separately
                    elif status == 'ERROR_429':
                        logger.warning(f"Rate limit (429) untuk job {job_id}, waiting...")
                        time.sleep(60)  # Wait sebelum retry
                    
                    elif status in ['ERROR_500', 'ERROR_503']:
                        logger.warning(f"Server error ({status}) untuk job {job_id}, waiting...")
                        time.sleep(30)
                
                except Exception as e:
                    logger.error(f"Error polling job {job_id}: {e}")
                    self._log_failed_batch(job_id, str(e))
                    if job_id in pending_jobs:
                        del pending_jobs[job_id]
            
            # Wait sebelum polling berikutnya
            if pending_jobs:
                logger.info(f"Waiting {polling_interval}s untuk polling berikutnya...")
                time.sleep(polling_interval)
        
        if pending_jobs:
            logger.error(f"Timeout waiting untuk jobs: {list(pending_jobs.keys())}")
    
    def download_and_merge_results(self, job_ids: List[str]):
        """
        Download hasil dari completed jobs dan merge ke CSV.
        
        Args:
            job_ids: list of job IDs
        """
        for batch_idx, job_id in enumerate(job_ids):
            try:
                # Download results
                output_file = self.batches_dir / f"results_{batch_idx:04d}.jsonl"
                self.gemini_client.get_batch_results(job_id, str(output_file))
                
                # Parse dan merge results
                self._merge_results(str(output_file), batch_idx)
                
            except Exception as e:
                logger.error(f"Error downloading results untuk job {job_id}: {e}")
                self._log_failed_batch(job_id, str(e))
        
        # Save final CSV
        self.csv_handler.save_csv()
        self._log_statistics()
    
    def _merge_results(self, results_file: str, batch_idx: int):
        """
        Merge hasil JSONL ke CSV.
        
        Args:
            results_file: path ke file results .jsonl
            batch_idx: index batch
        """
        try:
            with open(results_file, 'r', encoding='utf-8') as f:
                for line in f:
                    if not line.strip():
                        continue
                    
                    result = json.loads(line)
                    custom_id = result.get('custom_id', '')
                    response = result.get('response', {})
                    
                    # Extract row index dari custom_id
                    if not custom_id.startswith('row_'):
                        logger.warning(f"Invalid custom_id: {custom_id}")
                        continue
                    
                    row_idx = int(custom_id.split('_')[1])
                    
                    # Parse response
                    if response:
                        try:
                            # Response mungkin berupa JSON string atau object
                            if isinstance(response, str):
                                response = json.loads(response)
                            
                            sentimen = response.get('sentimen', 'Netral')
                            skor = response.get('skor', 0)
                            ringkasan = response.get('ringkasan', '')
                            relevan = response.get('relevan', True)
                            
                            # Check relevance
                            status = 'SUCCESS' if relevan else 'SUCCESS_FALLBACK'
                            
                            # Update CSV
                            self.csv_handler.update_row(
                                row_idx, 
                                sentimen, 
                                skor, 
                                ringkasan, 
                                status
                            )
                            
                        except Exception as e:
                            logger.error(f"Error parsing response untuk row {row_idx}: {e}")
                            self.csv_handler.update_row(row_idx, None, None, str(e), 'FAILED')
                    else:
                        logger.warning(f"No response untuk row {row_idx}")
                        self.csv_handler.update_row(row_idx, None, None, 'No output', 'NO_OUTPUT')
        
        except Exception as e:
            logger.error(f"Error merging results: {e}")
            raise
    
    def _fetch_url_content(self, url: str, timeout: int = 10) -> Optional[str]:
        """
        Fetch content dari URL dengan fallback ke CSV data.
        
        Args:
            url: URL untuk di-fetch
            timeout: timeout dalam detik
        
        Returns:
            Content text atau None jika gagal
        """
        if not url:
            return None
        
        max_retries = self.config['http']['max_retries_url']
        
        for attempt in range(max_retries):
            try:
                response = requests.get(url, timeout=timeout)
                response.raise_for_status()
                
                # Extract text content dari HTML/JSON
                content = response.text
                
                # Validate content length
                if len(content) < self.config['fallback']['min_content_length']:
                    logger.debug(f"Content terlalu pendek dari {url}")
                    return None
                
                # Return first 500 chars
                return content[:500]
            
            except requests.exceptions.Timeout:
                logger.debug(f"Timeout fetching {url} (attempt {attempt + 1})")
            except requests.exceptions.RequestException as e:
                logger.debug(f"Error fetching {url}: {e} (attempt {attempt + 1})")
            except Exception as e:
                logger.debug(f"Unexpected error fetching {url}: {e}")
            
            if attempt < max_retries - 1:
                time.sleep(2)
        
        return None
    
    def _log_failed_batch(self, batch_ref: str, error: str):
        """Log failed batch ke file."""
        try:
            with open(self.failed_log, 'a', encoding='utf-8') as f:
                timestamp = datetime.now().isoformat()
                f.write(f"[{timestamp}] {batch_ref}: {error}\n")
        except Exception as e:
            logger.error(f"Error logging failed batch: {e}")
    
    def _log_statistics(self):
        """Log final statistics."""
        stats = self.csv_handler.get_statistics()
        
        logger.info("=" * 60)
        logger.info("FINAL STATISTICS")
        logger.info("=" * 60)
        logger.info(f"Total rows: {stats['total_rows']}")
        logger.info(f"Success: {stats['success']}")
        logger.info(f"Success (Fallback): {stats['success_fallback']}")
        logger.info(f"Failed: {stats['failed']}")
        logger.info(f"No Output: {stats['no_output']}")
        logger.info(f"Pending: {stats['pending']}")
        logger.info("=" * 60)
