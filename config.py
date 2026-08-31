import os
from dotenv import load_dotenv

load_dotenv()

# Google Sheet access, OAuth as a real Cashfree Google account instead of a
# service account. Workspace sharing here only allows cashfree.com
# addresses, and a service account's email does not qualify, so the app
# authenticates as an actual account that already has access to the sheet.
GOOGLE_OAUTH_CLIENT_FILE = os.environ.get("GOOGLE_OAUTH_CLIENT_FILE", "client_secret.json")
GOOGLE_OAUTH_TOKEN_FILE = os.environ.get("GOOGLE_OAUTH_TOKEN_FILE", "token.json")
SHEET_ID = os.environ.get("SHEET_ID")
SHEET_RANGE = os.environ.get("SHEET_RANGE", "Sheet1!A:F")

# Gemini API, genuinely free through Google AI Studio, no card required
GEMINI_API_KEY = os.environ.get("GEMINI_API_KEY")
GEMINI_MODEL = os.environ.get("GEMINI_MODEL", "gemini-2.5-flash")

# Refresh schedule, 24 hour times, twice a day by default
REFRESH_TIMES = ["09:00", "18:00"]
