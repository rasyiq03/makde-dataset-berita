"""
Setup logging untuk pipeline.
"""

import logging
import sys
from pathlib import Path


def setup_logger(name, log_file, level=logging.INFO, log_format=None, date_format=None):
    """
    Setup logger dengan output ke file dan console.
    
    Args:
        name: nama logger
        log_file: path file log
        level: logging level
        log_format: format string untuk logging
        date_format: format string untuk timestamp
    
    Returns:
        logger instance
    """
    if log_format is None:
        log_format = "[%(asctime)s][%(levelname)s] %(message)s"
    if date_format is None:
        date_format = "%Y-%m-%d %H:%M:%S"
    
    logger = logging.getLogger(name)
    logger.setLevel(level)
    
    # Clear existing handlers
    logger.handlers.clear()
    
    # Formatter
    formatter = logging.Formatter(log_format, datefmt=date_format)
    
    # File handler
    file_handler = logging.FileHandler(log_file, encoding='utf-8')
    file_handler.setLevel(level)
    file_handler.setFormatter(formatter)
    logger.addHandler(file_handler)
    
    # Console handler
    console_handler = logging.StreamHandler(sys.stdout)
    console_handler.setLevel(level)
    console_handler.setFormatter(formatter)
    logger.addHandler(console_handler)
    
    return logger
