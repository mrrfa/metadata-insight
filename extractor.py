# extractor.py
from pathlib import Path
from metadata_extractor import process_file

def metadata_for_file(file_path: str):
    """
    wrapper that converts the incoming path string to Path and
    calls your heavy extractor (process_file).
    """
    p = Path(file_path)
    rec = process_file(p)
    return rec

