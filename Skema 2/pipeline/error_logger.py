"""
JSONL error logger. Format per baris:
{"timestamp": ISO8601, "row_index": int, "key_used": masked, "error_code": str, "error_message": str}
"""

from __future__ import annotations

import asyncio
import json
from datetime import datetime, timezone
from pathlib import Path
from typing import Optional


class ErrorLogger:
    def __init__(self, path: str) -> None:
        self._path = Path(path)
        self._path.parent.mkdir(parents=True, exist_ok=True)
        self._lock = asyncio.Lock()

    async def log(
        self,
        row_index: int,
        key_used: Optional[str],
        error_code: str,
        error_message: str,
    ) -> None:
        record = {
            "timestamp": datetime.now(timezone.utc).isoformat(),
            "row_index": row_index,
            "key_used": key_used or "N/A",
            "error_code": str(error_code),
            "error_message": (error_message or "")[:1000],
        }
        line = json.dumps(record, ensure_ascii=False) + "\n"
        async with self._lock:
            # Append sinkron singkat dilindungi lock; ukuran payload kecil.
            with self._path.open("a", encoding="utf-8") as f:
                f.write(line)
