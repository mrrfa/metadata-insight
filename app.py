# app.py
from flask import (
    Flask,
    request,
    render_template,
    send_file,
    url_for,
    flash,
    jsonify,
    redirect,
)
from werkzeug.utils import secure_filename
from pathlib import Path
import csv
import zipfile
import io
import json
from extractor import metadata_for_file
from datetime import datetime
from typing import List, Dict, Any

app = Flask(__name__)
app.secret_key = "dev-secret"  # change for production

BASE_DIR = Path(__file__).parent
UPLOAD_DIR = BASE_DIR / "uploads"
OUTPUT_DIR = BASE_DIR / "outputs"

UPLOAD_DIR.mkdir(exist_ok=True)
OUTPUT_DIR.mkdir(exist_ok=True)

ALLOWED = {".jpg", ".jpeg", ".png", ".tiff", ".heic", ".heif", ".pdf", ".docx", ".txt"}


def allowed_file(name: str) -> bool:
    return Path(name).suffix.lower() in ALLOWED


# Render main upload page (client-side handles drag/drop and shows results)
@app.route("/", methods=["GET"])
def index():
    return render_template("upload.html")


# Server-side view for a saved CSV (optional fallback)
@app.route("/results/<csvname>")
def results_page(csvname: str):
    csv_path = OUTPUT_DIR / csvname
    rows: List[Dict[str, Any]] = []
    columns: List[str] = []
    if csv_path.exists():
        with open(csv_path, newline="", encoding="utf-8") as f:
            reader = csv.DictReader(f)
            columns = reader.fieldnames or []
            for r in reader:
                rows.append(r)
    # render result_batch.html with both rows and columns (so front-end can build a table)
    return render_template(
        "result_batch.html",
        metadata_list=rows,
        csv_url=url_for("download_file", name=csvname),
        columns=columns,
    )


# Download a CSV file from outputs folder
@app.route("/outputs/<name>")
def download_file(name: str):
    return send_file(OUTPUT_DIR / name, as_attachment=True)


# API endpoint for AJAX uploads (drag & drop). Returns JSON with metadata + CSV info.
@app.route("/api/upload", methods=["POST"])
def api_upload():
    files = request.files.getlist("file")
    if not files:
        return jsonify({"error": "no files"}), 400

    all_metadata: List[Dict[str, Any]] = []
    timestamp = datetime.utcnow().isoformat().replace(":", "-")
    outfile = OUTPUT_DIR / f"batch_metadata_{timestamp}.csv"

    for uploaded in files:
        fname = secure_filename(uploaded.filename)
        if not fname:
            # ignore nameless uploads
            continue

        # handle zip (in-memory)
        if fname.lower().endswith(".zip"):
            try:
                z = zipfile.ZipFile(io.BytesIO(uploaded.read()))
            except zipfile.BadZipFile:
                # skip invalid zip file
                continue

            for zi in z.infolist():
                if zi.is_dir():
                    continue
                if allowed_file(zi.filename):
                    dest = UPLOAD_DIR / secure_filename(Path(zi.filename).name)
                    with open(dest, "wb") as out:
                        out.write(z.read(zi.filename))
                    meta = metadata_for_file(str(dest))
                    all_metadata.append(meta)
        else:
            # normal file
            dest = UPLOAD_DIR / fname
            uploaded.save(dest)
            if allowed_file(fname):
                meta = metadata_for_file(str(dest))
                all_metadata.append(meta)

    # write combined CSV (handle variable keys)
    if not all_metadata:
        return jsonify({"error": "no valid files processed"}), 400

    # collect column names across all metadata dicts
    all_keys = set()
    for r in all_metadata:
        all_keys.update(r.keys())
    columns = sorted(all_keys)

    with open(outfile, "w", newline="", encoding="utf-8") as f:
        writer = csv.DictWriter(f, fieldnames=columns)
        writer.writeheader()
        for r in all_metadata:
            # ensure every column exists in the row
            row = {k: ("" if r.get(k) is None else r.get(k)) for k in columns}
            writer.writerow(row)

    return jsonify(
        {
            "metadata_list": all_metadata,
            "columns": columns,
            "csv_url": url_for("download_file", name=outfile.name),
            "csv_name": outfile.name,
        }
    )


if __name__ == "__main__":
    app.run(debug=True, port=5000)


