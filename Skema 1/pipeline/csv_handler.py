"""
Handler untuk CSV operations.
"""

import pandas as pd
import logging
from pathlib import Path
from typing import List, Dict, Tuple


logger = logging.getLogger(__name__)


class CSVHandler:
    """Handler untuk membaca, proses, dan write CSV files."""
    
    REQUIRED_COLUMNS = ['bulan', 'ticker', 'keyword', 'judul', 'penerbit', 'tanggal', 'deskripsi', 'url']
    OUTPUT_COLUMNS = ['sentimen', 'skor_sentimen', 'ringkasan_ai', 'status_proses']
    
    def __init__(self, input_file: str, output_file: str):
        """
        Initialize CSV handler.
        
        Args:
            input_file: path ke file CSV input
            output_file: path ke file CSV output
        """
        self.input_file = Path(input_file)
        self.output_file = Path(output_file)
        self.df = None
    
    def load_csv(self) -> pd.DataFrame:
        """
        Load CSV file dan validasi struktur.
        
        Returns:
            DataFrame dengan data dari CSV
        
        Raises:
            FileNotFoundError: jika file tidak ditemukan
            ValueError: jika struktur CSV tidak valid
        """
        if not self.input_file.exists():
            raise FileNotFoundError(f"File CSV tidak ditemukan: {self.input_file}")
        
        try:
            self.df = pd.read_csv(self.input_file, encoding='utf-8')
            logger.info(f"CSV loaded: {len(self.df)} rows, {len(self.df.columns)} columns")
        except Exception as e:
            logger.error(f"Error loading CSV: {e}")
            raise
        
        # Validasi kolom required
        missing_cols = [col for col in self.REQUIRED_COLUMNS if col not in self.df.columns]
        if missing_cols:
            raise ValueError(f"Kolom yang hilang di CSV: {missing_cols}")
        
        # Inisialisasi output columns jika belum ada
        for col in self.OUTPUT_COLUMNS:
            if col not in self.df.columns:
                self.df[col] = None
        
        return self.df
    
    def get_rows_to_process(self) -> List[Tuple[int, Dict]]:
        """
        Ambil rows yang belum diproses (status_proses != 'SUCCESS').
        
        Returns:
            List of (index, row_dict) untuk rows yang perlu diproses
        """
        if self.df is None:
            raise ValueError("CSV belum di-load")
        
        # Rows dengan status_proses bukan SUCCESS
        to_process = []
        for idx, row in self.df.iterrows():
            status = row.get('status_proses')
            if pd.isna(status) or status != 'SUCCESS':
                to_process.append((idx, row.to_dict()))
        
        logger.info(f"Rows to process: {len(to_process)} dari {len(self.df)}")
        return to_process
    
    def update_row(self, idx: int, sentimen: str, skor: int, ringkasan: str, status: str):
        """
        Update satu row dengan hasil processing.
        
        Args:
            idx: index row di DataFrame
            sentimen: nilai sentimen (Positif/Negatif/Netral)
            skor: skor sentimen (-1/0/1)
            ringkasan: ringkasan AI
            status: status proses (SUCCESS/SUCCESS_FALLBACK/FAILED/NO_OUTPUT)
        """
        if self.df is None:
            raise ValueError("CSV belum di-load")
        
        self.df.at[idx, 'sentimen'] = sentimen
        self.df.at[idx, 'skor_sentimen'] = skor
        self.df.at[idx, 'ringkasan_ai'] = ringkasan
        self.df.at[idx, 'status_proses'] = status
    
    def save_csv(self):
        """
        Simpan DataFrame ke file CSV output.
        """
        if self.df is None:
            raise ValueError("CSV belum di-load")
        
        try:
            self.df.to_csv(self.output_file, index=False, encoding='utf-8')
            logger.info(f"CSV saved: {self.output_file}")
        except Exception as e:
            logger.error(f"Error saving CSV: {e}")
            raise
    
    def get_statistics(self) -> Dict:
        """
        Get statistik dari hasil processing.
        
        Returns:
            Dictionary dengan statistik
        """
        if self.df is None:
            raise ValueError("CSV belum di-load")
        
        return {
            'total_rows': len(self.df),
            'success': len(self.df[self.df['status_proses'] == 'SUCCESS']),
            'success_fallback': len(self.df[self.df['status_proses'] == 'SUCCESS_FALLBACK']),
            'failed': len(self.df[self.df['status_proses'] == 'FAILED']),
            'no_output': len(self.df[self.df['status_proses'] == 'NO_OUTPUT']),
            'pending': len(self.df[self.df['status_proses'].isna() | (self.df['status_proses'] == 'PENDING')])
        }
