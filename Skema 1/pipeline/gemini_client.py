"""
Client untuk Gemini Batch API.
"""

import json
import logging
import time
from pathlib import Path
from typing import Dict, List, Optional
import google.generativeai as genai


logger = logging.getLogger(__name__)


class GeminiClient:
    """Client untuk interact dengan Gemini Batch API."""
    
    SYSTEM_INSTRUCTION = """Anda adalah expert analyst untuk menentukan sentimen berita saham.
Analisis berita yang diberikan dan tentukan:
1. Sentimen: Positif (berita bullish), Negatif (berita bearish), atau Netral (tidak ada dampak)
2. Skor: -1 untuk Negatif, 0 untuk Netral, 1 untuk Positif
3. Ringkasan: Penjelasan singkat (1-2 kalimat) tentang dampak potensial terhadap saham
4. Relevan: true jika berita relevan dengan saham ticker, false jika tidak

WAJIB output JSON valid dengan struktur:
{
    "sentimen": "Positif" | "Negatif" | "Netral",
    "skor": -1 | 0 | 1,
    "ringkasan": "penjelasan dampak",
    "relevan": true | false
}"""
    
    def __init__(self, api_key: str, model: str = "gemini-1.5-flash"):
        """
        Initialize Gemini client.
        
        Args:
            api_key: Google Gemini API key
            model: model name
        """
        self.api_key = api_key
        self.model = model
        genai.configure(api_key=api_key)
        self.client = genai.generative_ai.BatchServiceClient()
        logger.info(f"Gemini client initialized dengan model: {model}")
    
    def create_batch_request(self, custom_id: str, ticker: str, judul: str, 
                            deskripsi: str, content: str = None) -> Dict:
        """
        Create single batch request untuk Gemini API.
        
        Args:
            custom_id: unique ID untuk tracking (format: row_{index})
            ticker: kode saham
            judul: judul berita
            deskripsi: deskripsi berita
            content: konten dari URL (optional)
        
        Returns:
            Dictionary berformat Gemini Batch API request
        """
        # Gabung content dari berbagai sumber
        news_content = f"Ticker: {ticker}\n"
        news_content += f"Judul: {judul}\n"
        news_content += f"Deskripsi: {deskripsi}\n"
        if content:
            news_content += f"Konten URL: {content}\n"
        
        user_message = f"""Analisis sentimen berita saham berikut untuk ticker {ticker}:

{news_content}

Berikan output JSON sesuai instruksi."""
        
        request = {
            "custom_id": custom_id,
            "request_body": {
                "contents": [
                    {
                        "role": "user",
                        "parts": [{"text": user_message}]
                    }
                ],
                "system_instruction": self.SYSTEM_INSTRUCTION,
                "generation_config": {
                    "temperature": 0.3,
                    "top_p": 0.9,
                    "top_k": 40,
                    "max_output_tokens": 200
                }
            }
        }
        
        return request
    
    def create_batch_file(self, requests: List[Dict], output_file: str):
        """
        Create .jsonl file untuk batch submission.
        
        Args:
            requests: list of batch requests
            output_file: path output file .jsonl
        """
        try:
            with open(output_file, 'w', encoding='utf-8') as f:
                for request in requests:
                    f.write(json.dumps(request) + '\n')
            logger.info(f"Batch file created: {output_file} ({len(requests)} requests)")
        except Exception as e:
            logger.error(f"Error creating batch file: {e}")
            raise
    
    def submit_batch(self, jsonl_file: str) -> str:
        """
        Submit batch file ke Gemini API.
        
        Args:
            jsonl_file: path ke file .jsonl
        
        Returns:
            batch job ID
        
        Raises:
            Exception: jika submission gagal
        """
        try:
            with open(jsonl_file, 'rb') as f:
                response = genai.batch.create(
                    requests=self._parse_jsonl(jsonl_file)
                )
            
            job_id = response.name
            logger.info(f"Batch submitted: {job_id}")
            return job_id
        except Exception as e:
            logger.error(f"Error submitting batch: {e}")
            raise
    
    def get_batch_status(self, job_id: str) -> Dict:
        """
        Get status dari batch job.
        
        Args:
            job_id: batch job ID
        
        Returns:
            Dictionary dengan status dan info job
        """
        try:
            job = genai.batch.get(job_id)
            
            status_map = {
                genai.types.BatchJob.State.STATE_UNSPECIFIED: "UNKNOWN",
                genai.types.BatchJob.State.QUEUED: "QUEUED",
                genai.types.BatchJob.State.IN_PROGRESS: "JOB_STATE_RUNNING",
                genai.types.BatchJob.State.SUCCEEDED: "JOB_STATE_SUCCEEDED",
                genai.types.BatchJob.State.FAILED: "JOB_STATE_FAILED",
                genai.types.BatchJob.State.EXPIRED: "EXPIRED",
                genai.types.BatchJob.State.CANCELLED: "CANCELLED"
            }
            
            status = status_map.get(job.state, "UNKNOWN")
            
            return {
                'job_id': job_id,
                'status': status,
                'submitted_at': job.create_time,
                'request_count': job.request_count,
                'error_count': job.error_count if hasattr(job, 'error_count') else 0
            }
        except Exception as e:
            logger.error(f"Error getting batch status: {e}")
            raise
    
    def get_batch_results(self, job_id: str, output_file: str):
        """
        Download dan simpan hasil batch ke file.
        
        Args:
            job_id: batch job ID
            output_file: path output file .jsonl
        """
        try:
            job = genai.batch.get(job_id)
            
            # Check if job succeeded
            if job.state != genai.types.BatchJob.State.SUCCEEDED:
                raise Exception(f"Job not succeeded. Current state: {job.state}")
            
            # Get results
            results = genai.batch.list_results(job_id)
            
            with open(output_file, 'w', encoding='utf-8') as f:
                for result in results:
                    f.write(json.dumps({
                        'custom_id': result.custom_id,
                        'response': json.loads(result.response.text) if hasattr(result.response, 'text') else None
                    }) + '\n')
            
            logger.info(f"Batch results saved: {output_file}")
        except Exception as e:
            logger.error(f"Error getting batch results: {e}")
            raise
    
    def _parse_jsonl(self, jsonl_file: str) -> List[Dict]:
        """
        Parse JSONL file menjadi list of requests.
        
        Args:
            jsonl_file: path ke file .jsonl
        
        Returns:
            List of request dictionaries
        """
        requests = []
        with open(jsonl_file, 'r', encoding='utf-8') as f:
            for line in f:
                if line.strip():
                    requests.append(json.loads(line))
        return requests
