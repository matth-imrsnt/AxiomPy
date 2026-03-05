from __future__ import annotations

import csv
from pathlib import Path


def detect_delimiter(path: Path, filename: str) -> str:
    lower = filename.lower()
    if lower.endswith(".csv") or lower.endswith(".txt"):
        sample = path.read_text(encoding="utf-8", errors="ignore")[:4096]
        try:
            dialect = csv.Sniffer().sniff(sample, delimiters=",;|\t")
            return dialect.delimiter
        except Exception:  # noqa: BLE001
            return ","
    return ","
