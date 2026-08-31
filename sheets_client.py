import os

from google.auth.transport.requests import Request
from google.oauth2.credentials import Credentials
from googleapiclient.discovery import build

import config

SCOPES = ["https://www.googleapis.com/auth/spreadsheets.readonly"]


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


def get_sheet_rows():
    """
    Pulls all rows from the configured sheet and range.
    Returns a list of dicts, one per row, keyed by the header row.
    """
    creds = get_credentials()
    service = build("sheets", "v4", credentials=creds)

    result = (
        service.spreadsheets()
        .values()
        .get(spreadsheetId=config.SHEET_ID, range=config.SHEET_RANGE)
        .execute()
    )

    values = result.get("values", [])
    if not values:
        return []

    headers = values[0]
    rows = []
    for raw_row in values[1:]:
        padded_row = raw_row + [""] * (len(headers) - len(raw_row))
        rows.append(dict(zip(headers, padded_row)))

    return rows
