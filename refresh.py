from sheets_client import get_sheet_rows
import store


def _count_real_links(rows):
    return sum(
        1
        for row in rows
        if (row.get("Link") or "").strip().lower().startswith(("http://", "https://"))
    )


def refresh_cache():
    """
    Pulls fresh rows from the sheet and overwrites the local cache.
    Returns the number of rows loaded, or None if the pull failed.
    A failed pull leaves the previous cache in place, so the bot keeps
    answering from the last good data instead of going blank.
    """
    try:
        rows = get_sheet_rows()
        store.save_rows(rows)
        with_links = _count_real_links(rows)
        print(f"Loaded {len(rows)} rows, {with_links} of them with a real hyperlink on file")
        return len(rows)
    except Exception as error:
        print(f"Refresh failed, keeping the previous cache. Reason: {error}")
        return None
