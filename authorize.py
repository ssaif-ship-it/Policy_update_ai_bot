"""
One time setup script. Run this once on a machine with a browser,
python authorize.py, sign in with a Cashfree Google account that already
has access to the tracking sheet, and approve the read only Sheets scope.

This saves a token file that the app then uses on every run after that,
refreshing itself automatically. You do not need to run this again unless
the token file is deleted or access is revoked.
"""

from google_auth_oauthlib.flow import InstalledAppFlow

import config

SCOPES = ["https://www.googleapis.com/auth/spreadsheets.readonly"]


def main():
    flow = InstalledAppFlow.from_client_secrets_file(config.GOOGLE_OAUTH_CLIENT_FILE, SCOPES)
    creds = flow.run_local_server(port=0)

    with open(config.GOOGLE_OAUTH_TOKEN_FILE, "w") as f:
        f.write(creds.to_json())

    print(f"Saved a token to {config.GOOGLE_OAUTH_TOKEN_FILE}. The app can now read the sheet.")


if __name__ == "__main__":
    main()
