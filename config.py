"""Configuration for the Gmail Unsubscribe Helper."""

import os

# Gmail API scopes - readonly for scanning, modify for unsubscribe actions
SCOPES = [
    "https://www.googleapis.com/auth/gmail.readonly",
    "https://www.googleapis.com/auth/gmail.modify",
]

# Path to OAuth2 credentials file downloaded from Google Cloud Console
CREDENTIALS_FILE = os.environ.get("GMAIL_CREDENTIALS_FILE", "credentials.json")

# Path to store the user's OAuth token after authentication
TOKEN_FILE = os.environ.get("GMAIL_TOKEN_FILE", "token.json")

# Default time window for scanning emails (in days)
DEFAULT_SCAN_DAYS = int(os.environ.get("SCAN_DAYS", "90"))

# Minimum number of emails from a sender to surface them as a bulk sender
MIN_EMAIL_THRESHOLD = int(os.environ.get("MIN_EMAIL_THRESHOLD", "3"))

# Flask secret key
SECRET_KEY = os.environ.get("FLASK_SECRET_KEY", os.urandom(32).hex())

# Server settings
HOST = os.environ.get("HOST", "127.0.0.1")
PORT = int(os.environ.get("PORT", "5000"))
