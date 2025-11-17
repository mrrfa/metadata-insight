#!/usr/bin/env python3
"""
metadata_extractor.py
Recursively walk a directory and extract metadata:
 - filesystem metadata (size, timestamps)
 - SHA256 hash (optional --skip-hash)
 - image EXIF (if image)
 - PDF metadata (if pdf)
 - DOCX core properties (if docx)
Outputs results to a CSV.

"""

import os
import sys
import csv
import hashlib
import argparse
from datetime import datetime, timezone
from pathlib import Path
import platform
from typing import List, Dict, Any

# optional libs (install via pip if you need them)
try:
    import exifread               # pip install exifread
except Exception:
    exifread = None

try:
    from PyPDF2 import PdfReader  # pip install PyPDF2
except Exception:
    PdfReader = None

try:
    import docx                   # pip install python-docx
except Exception:
    docx = None

try:
    from tqdm import tqdm         # pip install tqdm
except Exception:
    # fallback progress behavior
    def tqdm(x, **kw): return x


# -------------------------
# Helpers & mappings
# -------------------------
def bytes_to_human(n) -> str:
    """Convert bytes to human-readable string."""
    try:
        n = int(n)
    except Exception:
        return ""
    if n < 1024:
        return f"{n} B"
    for unit in ("KB", "MB", "GB", "TB"):
        n /= 1024.0
        if n < 1024.0:
            if unit == "KB":
                return f"{n:.0f} {unit}"
            return f"{n:.1f} {unit}"
    return f"{n:.1f} PB"


EXT_TO_CATEGORY = {
    # images
    ".jpg":"Images", ".jpeg":"Images", ".png":"Images", ".tiff":"Images",
    ".bmp":"Images", ".gif":"Images", ".heic":"Images", ".heif":"Images",
    # documents
    ".pdf":"Documents", ".doc":"Documents", ".docx":"Documents", ".ppt":"Documents",
    ".pptx":"Documents", ".xls":"Documents", ".xlsx":"Documents", ".txt":"Documents",
    ".rtf":"Documents",
    # code
    ".py":"Code", ".js":"Code", ".ts":"Code", ".java":"Code", ".c":"Code", ".cpp":"Code",
    ".cs":"Code", ".go":"Code", ".rb":"Code", ".php":"Code", ".html":"Code", ".css":"Code",
    # audio
    ".mp3":"Audio", ".wav":"Audio", ".m4a":"Audio", ".flac":"Audio", ".aac":"Audio",
    # video
    ".mp4":"Video", ".mkv":"Video", ".mov":"Video", ".avi":"Video", ".wmv":"Video",
    # archives
    ".zip":"Archive", ".tar":"Archive", ".gz":"Archive", ".rar":"Archive", ".7z":"Archive"
}


# -------------------------
# File-type extractors
# -------------------------
def compute_sha256(path: Path, chunk_size: int = 8192) -> str:
    h = hashlib.sha256()
    with open(path, "rb") as f:
        while True:
            chunk = f.read(chunk_size)
            if not chunk:
                break
            h.update(chunk)
    return h.hexdigest()


def fs_timestamps(path: Path):
    """Return created, modified, accessed as ISO strings (best-effort)."""
    try:
        st = path.stat()
    except Exception:
        return "", "", ""
    try:
        created = datetime.fromtimestamp(st.st_ctime, tz=timezone.utc).isoformat()
    except Exception:
        created = ""
    try:
        modified = datetime.fromtimestamp(st.st_mtime, tz=timezone.utc).isoformat()
    except Exception:
        modified = ""
    try:
        accessed = datetime.fromtimestamp(st.st_atime, tz=timezone.utc).isoformat()
    except Exception:
        accessed = ""
    return created, modified, accessed


def _convert_to_degrees(value):
    # value from exifread is like [deg, min, sec]
    try:
        d = [float(x.num) / float(x.den) for x in value.values]
        return d[0] + d[1] / 60.0 + d[2] / 3600.0
    except Exception:
        return None


def extract_exif(path: Path) -> Dict[str, Any]:
    results = {}
    if exifread is None:
        return results

    try:
        with open(path, "rb") as f:
            tags = exifread.process_file(f, details=False)

        # list of EXIF tags we want
        wanted_tags = [
            "EXIF DateTimeOriginal",
            "Image Make",
            "Image Model",
            "GPS GPSLatitude",
            "GPS GPSLongitude",
            "GPS GPSLatitudeRef",
            "GPS GPSLongitudeRef",
            "EXIF LensModel",
        ]

        for tag in wanted_tags:
            if tag in tags:
                # sanitize key names
                clean_key = tag.replace(" ", "_")
                results[clean_key] = str(tags[tag])

        # ---- GPS conversion to decimal degrees ----
        lat_val = tags.get("GPS GPSLatitude")
        lon_val = tags.get("GPS GPSLongitude")

        if lat_val and lon_val:
            lat_ref = str(tags.get("GPS GPSLatitudeRef", "")).upper()
            lon_ref = str(tags.get("GPS GPSLongitudeRef", "")).upper()

            lat = _convert_to_degrees(lat_val)
            lon = _convert_to_degrees(lon_val)

            if lat is not None and lon is not None:
                if lat_ref == "S":
                    lat = -lat
                if lon_ref == "W":
                    lon = -lon

                results["gps_lat"] = lat
                results["gps_lon"] = lon

    except Exception as e:
        # do not crash if EXIF is incomplete
        pass

    return results



def extract_pdf_metadata(path: Path) -> Dict[str, Any]:
    results = {}
    if PdfReader is None:
        return results
    try:
        reader = PdfReader(str(path))
        meta = getattr(reader, "metadata", None) or getattr(reader, "getDocumentInfo", None)
        if meta:
            # PdfReader.metadata is dict-like; older PyPDF uses getDocumentInfo()
            try:
                for k, v in meta.items():
                    clean_k = str(k).lstrip("/")
                    results[f"pdf_{clean_k}"] = str(v)
            except Exception:
                # fallback: convert entire meta object to string
                results["pdf_metadata"] = str(meta)
    except Exception:
        pass
    return results


def extract_docx_properties(path: Path) -> Dict[str, Any]:
    results = {}
    if docx is None:
        return results
    try:
        d = docx.Document(str(path))
        props = d.core_properties
        mapping = {
            "author": props.author,
            "created": props.created,
            "last_modified_by": props.last_modified_by,
            "title": props.title,
            "subject": props.subject,
            "keywords": props.keywords,
        }
        for k, v in mapping.items():
            if v:
                results[f"docx_{k}"] = str(v)
    except Exception:
        pass
    return results


# -------------------------
# Process single file
# -------------------------
def process_file(path: Path, skip_hash=False) -> Dict[str, Any]:
    record: Dict[str, Any] = {}
    record["path"] = str(path)
    record["filename"] = path.name
    record["extension"] = path.suffix.lower()

    try:
        record["size_bytes"] = int(path.stat().st_size)
    except Exception:
        record["size_bytes"] = 0

    created, modified, accessed = fs_timestamps(path)
    record["created"] = created
    record["modified"] = modified
    record["accessed"] = accessed

    # SHA256 (optional)
    if skip_hash:
        record["sha256"] = ""
    else:
        try:
            record["sha256"] = compute_sha256(path)
        except Exception:
            record["sha256"] = ""

    # type-specific metadata
    ext = record["extension"]
    if ext in [".jpg", ".jpeg", ".png", ".tiff", ".heic", ".heif"]:
        record.update(extract_exif(path))
    elif ext == ".pdf":
        record.update(extract_pdf_metadata(path))
    elif ext == ".docx":
        record.update(extract_docx_properties(path))

    # provenance: collected_by, collection_time, collected_on_host
    try:
        record["collected_by"] = os.getlogin()
    except Exception:
        record["collected_by"] = os.environ.get("USERNAME") or os.environ.get("USER") or ""

    try:
        record["collection_time"] = datetime.now(timezone.utc).isoformat()
    except Exception:
        record["collection_time"] = ""

    try:
        record["collected_on_host"] = platform.node()
    except Exception:
        record["collected_on_host"] = ""

    return record


# -------------------------
# Gather files
# -------------------------
def gather_files(root_dir: Path, include_hidden: bool = False) -> List[Path]:
    files: List[Path] = []
    for p in root_dir.rglob("*"):
        if p.is_file():
            if not include_hidden:
                # skip if any path part starts with dot
                if any(part.startswith(".") for part in p.parts):
                    continue
            files.append(p)
    return files


# -------------------------
# Main
# -------------------------
def main():
    parser = argparse.ArgumentParser(description="Extract metadata from files into CSV.")
    parser.add_argument("root", help="Root directory to scan")
    parser.add_argument("-o", "--output", default="metadata_report.csv", help="CSV output file")
    parser.add_argument("--no-hidden", action="store_true", help="Include hidden files")
    parser.add_argument("--skip-hash", action="store_true", help="Skip SHA256 hashing (faster)")
    parser.add_argument("--collected-by", default=None, help="Override collected_by value (optional)")
    args = parser.parse_args()

    # override collected_by if requested
    if args.collected_by:
        try:
            os.environ["USERNAME"] = args.collected_by
        except Exception:
            pass

    root = Path(args.root).expanduser().resolve()
    if not root.exists():
        print("Root not found:", root)
        sys.exit(1)

    print(f"Scanning {root} ...")
    files = gather_files(root, include_hidden=args.no_hidden)
    print(f"Found {len(files)} files. Processing...")

    rows: List[Dict[str, Any]] = []
    all_keys = set([
        "path", "filename", "extension", "size_bytes",
        "created", "modified", "accessed", "sha256",
        "collected_by", "collection_time", "collected_on_host"
    ])

    for f in tqdm(files, unit="file"):
        try:
            rec = process_file(f, skip_hash=args.skip_hash)
            rows.append(rec)
            all_keys.update(rec.keys())
        except Exception as e:
            # don't stop entire run for one failing file
            print(f"Warning: failed to process {f}: {e}")

    # ----------------------------
    # Normalize each row (must run before sorting/writing)
    # ----------------------------
    for r in rows:
        # parent_folder
        try:
            p = Path(r.get("path", "") or "")
            r["parent_folder"] = p.parent.name or ""
        except Exception:
            r["parent_folder"] = ""

        # extension normalized
        r["extension"] = (r.get("extension") or "").lower()

        # size numeric
        try:
            r["size_bytes"] = int(r.get("size_bytes") or 0)
        except Exception:
            r["size_bytes"] = 0

        # timestamps -> string
        for tkey in ("created", "modified", "accessed", "collection_time"):
            val = r.get(tkey)
            if val is None:
                r[tkey] = ""
            else:
                # if datetime-like has isoformat, otherwise str()
                try:
                    if hasattr(val, "isoformat"):
                        r[tkey] = val.isoformat()
                    else:
                        r[tkey] = str(val)
                except Exception:
                    r[tkey] = str(val)

        # human readable size & file category
        r["size_readable"] = bytes_to_human(r.get("size_bytes", 0))
        r["file_category"] = EXT_TO_CATEGORY.get(r.get("extension", ""), "Other")

    # Recompute columns including extra metadata keys collected earlier
    base_cols = [
        "path", "parent_folder", "filename", "extension", "size_bytes",
        "size_readable", "file_category",
        "created", "modified", "accessed", "sha256",
        "collected_by", "collection_time", "collected_on_host"
    ]

    all_keys = set()
    for r in rows:
        all_keys.update(r.keys())
    extra_cols = sorted(k for k in all_keys if k not in base_cols)
    columns = base_cols + extra_cols

    # ----------------------------
    # Sort rows: parent_folder asc, extension asc, size_bytes desc, modified desc
    # We'll use stable sorts in reverse order of priority.
    # ----------------------------
    rows_sorted = list(rows)
    # 1) newest modified first (desc)
    rows_sorted.sort(key=lambda rr: rr.get("modified", ""), reverse=True)
    # 2) size descending
    rows_sorted.sort(key=lambda rr: int(rr.get("size_bytes", 0)), reverse=True)
    # 3) extension ascending
    rows_sorted.sort(key=lambda rr: (rr.get("extension") or "").lower())
    # 4) parent_folder ascending
    rows_sorted.sort(key=lambda rr: (rr.get("parent_folder") or "").lower())

    # ----------------------------
    # Write CSV
    # ----------------------------
    out_path = Path(args.output).expanduser().resolve()
    try:
        out_path.parent.mkdir(parents=True, exist_ok=True)
    except Exception:
        pass

    try:
        with open(out_path, "w", newline="", encoding="utf-8") as csvf:
            writer = csv.DictWriter(csvf, fieldnames=columns)
            writer.writeheader()
            for r in rows_sorted:
                safe_row = {}
                for k in columns:
                    v = r.get(k, "")
                    if v is None:
                        safe_row[k] = ""
                    else:
                        # convert to string safely
                        safe_row[k] = str(v)
                writer.writerow(safe_row)
        print(f"Done. CSV written to: {out_path}")
    except Exception as e:
        print("Failed to write CSV:", e)
        sys.exit(1)


if __name__ == "__main__":
    main()

