import json
import os
from datetime import datetime, timezone

CACHE_FILE = "sheet_cache.json"


def save_rows(rows):
    data = {
        "last_refreshed": datetime.now(timezone.utc).isoformat(),
        "rows": rows,
    }
    with open(CACHE_FILE, "w") as f:
        json.dump(data, f, indent=2)


def load_rows():
    if not os.path.exists(CACHE_FILE):
        return {"last_refreshed": None, "rows": []}
    with open(CACHE_FILE) as f:
        return json.load(f)
