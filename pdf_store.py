"""
Reads and writes pdf_index.json, the pre built cache of every linked
circular PDF's extracted text, chunked and embedded. This is the PDF
equivalent of store.py's sheet_cache.json, but with one real difference,
sheet_cache.json is gitignored and rebuilt automatically on a schedule,
pdf_index.json is committed to the repo instead and only rebuilt by hand
with build_pdf_index.py.

That is deliberate, not an oversight. Building this file costs one
Gemini embedding call per chunk across several hundred PDFs, rebuilding
it on every deploy or every server restart would burn that quota for no
reason, since the underlying PDFs almost never change once a circular is
issued. Shipping the built file in git means the running app only ever
reads it, it never has to rebuild it just to answer a question.
"""

import json
import os
from datetime import datetime, timezone

INDEX_FILE = "pdf_index.json"


def index_exists():
    return os.path.exists(INDEX_FILE) and os.path.getsize(INDEX_FILE) > 0


def load_index():
    if not index_exists():
        return {"built_at": None, "files": {}}
    with open(INDEX_FILE) as f:
        return json.load(f)


def save_index(index):
    index = dict(index)
    index["built_at"] = datetime.now(timezone.utc).isoformat()
    with open(INDEX_FILE, "w") as f:
        json.dump(index, f)
