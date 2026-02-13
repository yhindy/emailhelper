# Gmail Unsubscribe Helper

Scan your Gmail inbox, find bulk senders, and mass unsubscribe with one click.

## How It Works

1. **Authenticate** with your Gmail account via OAuth2
2. **Scan** your inbox for the past N days (default: 3 months)
3. **Review** a table of bulk senders sorted by email count
4. **Select** senders with checkboxes and click "Unsubscribe"
5. The tool uses `List-Unsubscribe` headers (HTTP links and mailto) to opt you out

## Setup

### 1. Create Google Cloud OAuth Credentials

1. Go to [Google Cloud Console](https://console.cloud.google.com/)
2. Create a new project (or select an existing one)
3. Enable the **Gmail API** under APIs & Services
4. Go to **Credentials** > **Create Credentials** > **OAuth client ID**
5. Choose **Web application** as the application type
6. Add `http://127.0.0.1:5000/auth/callback` as an **Authorized redirect URI**
7. Download the JSON file and save it as `credentials.json` in this directory

### 2. Install Dependencies

```bash
pip install -r requirements.txt
```

### 3. Run

```bash
python app.py
```

Open [http://127.0.0.1:5000](http://127.0.0.1:5000) in your browser.

## Configuration

Set via environment variables or edit `config.py`:

| Variable | Default | Description |
|---|---|---|
| `SCAN_DAYS` | `90` | Default time window for scanning |
| `MIN_EMAIL_THRESHOLD` | `3` | Minimum emails to surface a sender |
| `GMAIL_CREDENTIALS_FILE` | `credentials.json` | Path to OAuth credentials |
| `PORT` | `5000` | Server port |

## Project Structure

```
app.py              — Flask web server and routes
config.py           — Configuration constants
gmail_auth.py       — OAuth2 authentication flow
scanner.py          — Email scanning and sender analysis
unsubscriber.py     — Unsubscribe logic (HTTP + mailto)
templates/index.html — Web UI
```

## How Unsubscribe Works

The tool uses two standard mechanisms:

- **List-Unsubscribe HTTP links**: Visits the unsubscribe URL and attempts to confirm any forms
- **List-Unsubscribe mailto**: Sends an unsubscribe email via your Gmail account

Not all senders provide `List-Unsubscribe` headers. Senders without them are shown but marked as "None" in the unsubscribe column.

## Privacy

- All processing happens locally on your machine
- OAuth tokens are stored in `token.json` (gitignored)
- No data is sent to any third party beyond Gmail API and unsubscribe endpoints
