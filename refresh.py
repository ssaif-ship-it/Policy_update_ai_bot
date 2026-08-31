from sheets_client import get_sheet_rows
import store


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
        return len(rows)
    except Exception as error:
        print(f"Refresh failed, keeping the previous cache. Reason: {error}")
        return None
