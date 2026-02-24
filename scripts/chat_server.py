"""
chat_server.py — Flask web server for DNA Chat

Routes:
  GET  /                     → index.html (upload screen if no DB, chat if ready)
  POST /chat                 → SSE stream of answer chunks
  POST /upload               → Accept genome CSV upload
  GET  /build                → SSE stream of database build progress
  GET  /source/<rsid>/<type> → JSON tooltip data
  GET  /session/new          → create new session_id
  GET  /db/status            → database stats

Run: python scripts/chat_server.py
Then open http://localhost:5000
"""

import json
import queue
import sys
import threading
import time
from pathlib import Path

from flask import Flask, Response, jsonify, render_template, request

# Allow importing from same scripts/ directory
sys.path.insert(0, str(Path(__file__).parent))
import llm_interface
import build_database

# ─── Flask app ────────────────────────────────────────────────────────────────
ROOT = Path(__file__).parent.parent.resolve()
UPLOAD_DIR = ROOT / "data" / "raw"

app = Flask(
    __name__,
    template_folder=str(ROOT / "templates"),
    static_folder=str(ROOT / "static"),
)
app.secret_key = "dna-chat-secret-2025"
app.config["MAX_CONTENT_LENGTH"] = 200 * 1024 * 1024  # 200 MB max upload

# Track build state to prevent concurrent builds
_build_lock = threading.Lock()
_build_in_progress = False


# ─── Routes ───────────────────────────────────────────────────────────────────

@app.route("/")
def index():
    return render_template("index.html")


@app.route("/session/new")
def new_session():
    sid = llm_interface.new_session()
    return jsonify({"session_id": sid})


@app.route("/db/status")
def db_status():
    import sqlite3
    db_path = ROOT / "db" / "dna_analysis.db"
    if not db_path.exists():
        # Check if there's a genome CSV available (previously uploaded or default)
        has_csv = any(UPLOAD_DIR.glob("*.csv")) or any(UPLOAD_DIR.glob("*.txt"))
        return jsonify({
            "ready": False,
            "has_csv": has_csv,
            "building": _build_in_progress,
            "message": "Database not built yet.",
        })
    try:
        conn = sqlite3.connect(db_path)
        stats = {}
        for table in ["genome", "my_clinvar", "my_snpedia", "my_clinpgx", "my_variants"]:
            stats[table] = conn.execute(f"SELECT COUNT(*) FROM {table}").fetchone()[0]
        conn.close()
        return jsonify({"ready": True, "stats": stats})
    except Exception as e:
        return jsonify({"ready": False, "message": str(e)})


@app.route("/upload", methods=["POST"])
def upload_genome():
    """Accept genome CSV upload, save to data/raw/."""
    if "file" not in request.files:
        return jsonify({"error": "No file uploaded"}), 400

    f = request.files["file"]
    if not f.filename:
        return jsonify({"error": "No file selected"}), 400

    # Validate extension
    ext = Path(f.filename).suffix.lower()
    if ext not in (".csv", ".txt", ".tsv"):
        return jsonify({"error": f"Unsupported file type: {ext}. Use .csv or .txt"}), 400

    UPLOAD_DIR.mkdir(parents=True, exist_ok=True)

    # Save with original name; handle locked/existing files
    save_path = UPLOAD_DIR / f.filename
    try:
        if save_path.exists():
            save_path.unlink()
        f.save(str(save_path))
    except PermissionError:
        # File is locked — save with timestamp suffix
        stem = Path(f.filename).stem
        ext = Path(f.filename).suffix
        save_path = UPLOAD_DIR / f"{stem}_{int(time.time())}{ext}"
        f.save(str(save_path))

    return jsonify({
        "ok": True,
        "filename": f.filename,
        "size_mb": round(save_path.stat().st_size / 1_048_576, 1),
        "path": str(save_path),
    })


@app.route("/build")
def build_database_sse():
    """Run database build, stream progress via SSE."""
    global _build_in_progress

    if _build_in_progress:
        return jsonify({"error": "Build already in progress"}), 409

    # Find the genome CSV (most recently uploaded)
    csv_files = sorted(UPLOAD_DIR.glob("*.csv"), key=lambda p: p.stat().st_mtime, reverse=True)
    txt_files = sorted(UPLOAD_DIR.glob("*.txt"), key=lambda p: p.stat().st_mtime, reverse=True)
    all_files = sorted(csv_files + txt_files, key=lambda p: p.stat().st_mtime, reverse=True)

    if not all_files:
        return jsonify({"error": "No genome CSV found. Upload a file first."}), 400

    genome_csv = all_files[0]

    # Use a queue to pass log messages from build thread to SSE stream
    msg_queue = queue.Queue()

    def log_callback(message: str):
        msg_queue.put(message)

    def build_worker():
        global _build_in_progress
        try:
            _build_in_progress = True
            build_database.run_build(
                genome_csv=genome_csv,
                skip_pubmed=False,
                log=log_callback,
            )
        except Exception as e:
            msg_queue.put(f"BUILD_ERROR: {e}")
        finally:
            _build_in_progress = False
            msg_queue.put(None)  # sentinel to end SSE stream

    def generate():
        # Start build in background thread
        t = threading.Thread(target=build_worker, daemon=True)
        t.start()

        while True:
            try:
                msg = msg_queue.get(timeout=60)
                if msg is None:
                    yield f"data: {json.dumps({'type': 'done'})}\n\n"
                    break
                yield f"data: {json.dumps({'type': 'log', 'message': msg})}\n\n"
            except queue.Empty:
                # Keep-alive
                yield f"data: {json.dumps({'type': 'keepalive'})}\n\n"

    return Response(
        generate(),
        mimetype="text/event-stream",
        headers={
            "Cache-Control": "no-cache",
            "X-Accel-Buffering": "no",
        },
    )


@app.route("/chat", methods=["POST"])
def chat():
    data = request.get_json(force=True)
    question   = data.get("question", "").strip()
    session_id = data.get("session_id", "default")

    if not question:
        return jsonify({"error": "No question provided"}), 400

    def generate():
        try:
            for chunk in llm_interface.stream_answer(question, session_id):
                yield f"data: {json.dumps(chunk)}\n\n"
        except Exception as e:
            yield f"data: {json.dumps({'type': 'error', 'message': str(e)})}\n\n"
        yield "data: [DONE]\n\n"

    return Response(
        generate(),
        mimetype="text/event-stream",
        headers={
            "Cache-Control": "no-cache",
            "X-Accel-Buffering": "no",
        }
    )


@app.route("/source/<rsid>/<src_type>")
def source_detail(rsid: str, src_type: str):
    detail = llm_interface.get_source_detail(rsid, src_type)
    return jsonify(detail)


# ─── Main ─────────────────────────────────────────────────────────────────────

if __name__ == "__main__":
    print("=" * 50)
    print("  DNA Chat — Personal Genome Analysis")
    print("=" * 50)
    print(f"  Open: http://localhost:5000")
    print()

    db_path = ROOT / "db" / "dna_analysis.db"
    if db_path.exists():
        print("  ✓ Database found — chat ready")
    else:
        print("  ⚠ No database — upload your genome CSV in the browser")
    print()

    app.run(debug=False, host="0.0.0.0", port=5000, threaded=True)
