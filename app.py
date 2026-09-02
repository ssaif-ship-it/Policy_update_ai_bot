import os

from flask import Flask, jsonify, request, send_from_directory

import config
import pdf_store
import store
from agent import answer_question
from refresh import refresh_cache
from scheduler import start_scheduler

app = Flask(__name__, static_folder="static", static_url_path="")

_initialized = False


def _startup():
    """
    Runs once when this module is first imported, whether that happens
    through 'python app.py' locally or through gunicorn in production.
    Loads the sheet immediately so the page has something to answer from,
    then starts the twice daily background refresh.
    """
    global _initialized
    if _initialized:
        return

    print("Loading the sheet for the first time")
    count = refresh_cache()
    print(f"Loaded {count if count is not None else 0} rows")

    print("Starting the twice daily refresh schedule")
    start_scheduler()

    _initialized = True


_startup()


@app.route("/")
def index():
    return send_from_directory(app.static_folder, "index.html")


@app.route("/api/status")
def status():
    data = store.load_rows()
    pdf_index = pdf_store.load_index()
    return jsonify(
        {
            "last_refreshed": data.get("last_refreshed"),
            "row_count": len(data.get("rows", [])),
            "pdf_index_built_at": pdf_index.get("built_at"),
            "pdf_index_file_count": len(pdf_index.get("files", {})),
        }
    )


@app.route("/api/ask", methods=["POST"])
def ask():
    payload = request.get_json(silent=True) or {}
    question = (payload.get("question") or "").strip()

    if not question:
        return jsonify({"error": "Ask something first."}), 400

    answer, searched = answer_question(question)
    return jsonify({"answer": answer, "searched": searched})


@app.route("/api/refresh", methods=["POST"])
def refresh():
    count = refresh_cache()
    if count is None:
        return jsonify({"ok": False, "message": "Refresh failed, still using the last good data."}), 500
    return jsonify({"ok": True, "row_count": count})


if __name__ == "__main__":
    port = int(os.environ.get("PORT", 5000))
    app.run(host="0.0.0.0", port=port)
