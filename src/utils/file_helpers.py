# src/utils/file_helpers.py
import os
from pathlib import Path

def ensure_folders(*folders):
    for f in folders:
        Path(f).mkdir(parents=True, exist_ok=True)

def list_pdfs(folder):
    p = Path(folder)
    return sorted([str(x) for x in p.glob("*.pdf") if x.is_file()])

