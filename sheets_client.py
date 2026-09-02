import os

from google.auth.transport.requests import Request
from google.oauth2.credentials import Credentials
from googleapiclient.discovery import build

import config

# Read only Sheets access to read the tracker, plus read only Drive
# access to open the PDFs those Link cells point at, for the PDF text
# index. A token saved before Drive was added here will not have that
# scope yet, run authorize.py again to re-consent if get_drive_service()
# in pdf_index.py starts failing with an insufficient scope error.
SCOPES = [
    "https://www.googleapis.com/auth/spreadsheets.readonly",
    "https://www.googleapis.com/auth/drive.readonly",
]


def get_credentials():
    """
    Loads the OAuth token saved by authorize.py and refreshes it if the
    access token has expired. This runs as a real Cashfree Google account
    rather than a service account, since the sheet can only be shared
    with cashfree.com addresses.
    """
    if not os.path.exists(config.GOOGLE_OAUTH_TOKEN_FILE):
        raise RuntimeError(
            f"No OAuth token found at {config.GOOGLE_OAUTH_TOKEN_FILE}. "
            "Run 'python authorize.py' once on a machine with a browser first."
        )

    creds = Credentials.from_authorized_user_file(config.GOOGLE_OAUTH_TOKEN_FILE, SCOPES)

    if creds.expired and creds.refresh_token:
        creds.refresh(Request())
        try:
            with open(config.GOOGLE_OAUTH_TOKEN_FILE, "w") as f:
                f.write(creds.to_json())
        except OSError:
            # The token file may be a read only secret file in production.
            # A refreshed access token still works fine for this process,
            # it just will not be saved back to disk.
            pass

    return creds


def _cell_text(cell):
    return cell.get("formattedValue", "")


def _cell_link(cell):
    """
    Google Sheets keeps a linked file name's actual url separate from its
    displayed text, and it does that in more than one way. values().get()
    only ever returns the displayed text, so a cell showing
    "Circular15.pdf" as a clickable reference loses the link entirely
    through that endpoint, only the file name survives. This reads the
    richer cell data instead, where the real url lives, checking every
    shape that link can take.
    """
    # A Drive file inserted as a smart chip, the little file icon next to
    # the name rather than plain underlined blue text. This is what most
    # of the Link column in this sheet actually is, and it is a
    # completely separate field from a plain hyperlink, missing this one
    # is why the first pass at this fix still showed no link for rows
    # that clearly had one.
    for run in cell.get("chipRuns", []):
        uri = run.get("chip", {}).get("richLinkProperties", {}).get("uri")
        if uri:
            return uri

    # A plain rich text hyperlink applied over the whole cell, or the
    # link a HYPERLINK() formula produces.
    link = cell.get("hyperlink")
    if link:
        return link

    # A cell with more than one distinct link across its text leaves the
    # field above empty, Sheets only fills it in when the whole cell
    # points to one place. Fall back to the first link found in the per
    # character formatting instead of losing it entirely in that case.
    for run in cell.get("textFormatRuns", []):
        run_link = run.get("format", {}).get("link", {}).get("uri")
        if run_link:
            return run_link

    return None


def _merge_continuation_rows(rows):
    """
    A circular with several action items sometimes has them spread across
    multiple sheet rows for readability, only the first row carries a
    Title, Date, and Link, the rest are continuation rows with those left
    blank and just another action item filled in. Left as separate rows,
    a continuation row shows up to the model with no title to anchor it,
    which is easy to lose entirely, and a detail that only appears in one
    of them, a specific MCC number say, gets disconnected from the
    circular it actually belongs to. This folds each continuation row's
    Action Items and Summary into the last row above it that had a real
    title, so the whole circular reads as one entry again, the way a
    person looking at the sheet would understand it.
    """
    merged = []
    current = None

    for row in rows:
        title = (row.get("Title") or "").strip()

        if title:
            current = dict(row)
            merged.append(current)
            continue

        if current is None:
            # A stray continuation row before any titled row was seen,
            # keep it rather than silently dropping it.
            merged.append(row)
            continue

        for field in ("Action Items", "Summary"):
            addition = (row.get(field) or "").strip()
            if not addition:
                continue
            # A continuation row can carry its own applicability status,
            # distinct per action item rather than for the circular as a
            # whole, tag the addition with it when it says something the
            # parent row's own status does not already cover.
            status = (row.get("Applicability status") or "").strip()
            if status and status.upper() != "N/A":
                addition = f"[{status}] {addition}"
            existing = (current.get(field) or "").strip()
            current[field] = f"{existing}\n{addition}" if existing else addition

    return merged


def get_sheet_rows():
    """
    Pulls all rows from the configured sheet and range.
    Returns a list of dicts, one per row, keyed by the header row.

    Uses spreadsheets().get() with a fields filter rather than the plain
    values().get() call, so the Link column keeps the cell's real
    hyperlink (a Drive file link, in this sheet) instead of just the
    file name text it displays.
    """
    creds = get_credentials()
    service = build("sheets", "v4", credentials=creds)

    result = (
        service.spreadsheets()
        .get(
            spreadsheetId=config.SHEET_ID,
            ranges=[config.SHEET_RANGE],
            fields="sheets.data.rowData.values(formattedValue,hyperlink,textFormatRuns.format.link,chipRuns.chip.richLinkProperties.uri)",
        )
        .execute()
    )

    sheets = result.get("sheets", [])
    data = sheets[0].get("data", []) if sheets else []
    row_data = data[0].get("rowData", []) if data else []
    if not row_data:
        return []

    header_cells = row_data[0].get("values", [])
    headers = [_cell_text(cell) for cell in header_cells]
    link_index = headers.index("Link") if "Link" in headers else None

    rows = []
    for raw_row in row_data[1:]:
        cells = raw_row.get("values", [])
        padded_cells = cells + [{}] * (len(headers) - len(cells))

        row = {header: _cell_text(cell) for header, cell in zip(headers, padded_cells)}

        if link_index is not None:
            link = _cell_link(padded_cells[link_index])
            if link:
                row["Link"] = link

        rows.append(row)

    return _merge_continuation_rows(rows)
