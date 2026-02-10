"""Email scanning engine - fetches and analyzes Gmail messages."""

import base64
import email
import re
from collections import defaultdict
from datetime import datetime, timedelta, timezone

from googleapiclient.discovery import build

import config


def build_gmail_service(credentials):
    """Build a Gmail API service instance."""
    return build("gmail", "v1", credentials=credentials)


def scan_emails(service, days=None):
    """Scan emails from the past N days and return sender analysis.

    Returns a list of sender dicts sorted by email count (descending):
    [
        {
            "email": "noreply@example.com",
            "name": "Example Store",
            "count": 42,
            "subject_sample": "Your weekly digest",
            "unsubscribe_link": "https://example.com/unsub",
            "unsubscribe_mailto": "unsub@example.com",
            "has_unsubscribe": True,
            "message_ids": ["abc123", ...],
        },
        ...
    ]
    """
    if days is None:
        days = config.DEFAULT_SCAN_DAYS

    after_date = datetime.now(timezone.utc) - timedelta(days=days)
    query = f"after:{after_date.strftime('%Y/%m/%d')}"

    senders = defaultdict(lambda: {
        "email": "",
        "name": "",
        "count": 0,
        "subject_sample": "",
        "unsubscribe_link": None,
        "unsubscribe_mailto": None,
        "has_unsubscribe": False,
        "message_ids": [],
    })

    page_token = None
    total_fetched = 0

    while True:
        results = service.users().messages().list(
            userId="me",
            q=query,
            maxResults=500,
            pageToken=page_token,
        ).execute()

        messages = results.get("messages", [])
        if not messages:
            break

        # Batch fetch message headers
        for msg_stub in messages:
            msg_id = msg_stub["id"]
            msg = service.users().messages().get(
                userId="me",
                id=msg_id,
                format="metadata",
                metadataHeaders=["From", "Subject", "List-Unsubscribe"],
            ).execute()

            headers = {h["name"].lower(): h["value"] for h in msg.get("payload", {}).get("headers", [])}

            from_header = headers.get("from", "")
            sender_email = _extract_email(from_header)
            sender_name = _extract_name(from_header)

            if not sender_email:
                continue

            key = sender_email.lower()
            entry = senders[key]
            entry["email"] = sender_email.lower()
            entry["name"] = sender_name or entry["name"]
            entry["count"] += 1
            entry["message_ids"].append(msg_id)

            if not entry["subject_sample"]:
                entry["subject_sample"] = headers.get("subject", "(no subject)")

            # Parse List-Unsubscribe header
            unsub_header = headers.get("list-unsubscribe", "")
            if unsub_header and not entry["has_unsubscribe"]:
                link, mailto = _parse_unsubscribe_header(unsub_header)
                if link:
                    entry["unsubscribe_link"] = link
                    entry["has_unsubscribe"] = True
                if mailto:
                    entry["unsubscribe_mailto"] = mailto
                    entry["has_unsubscribe"] = True

            total_fetched += 1

        page_token = results.get("nextPageToken")
        if not page_token:
            break

    # Filter to bulk senders and sort by count
    result = [
        s for s in senders.values()
        if s["count"] >= config.MIN_EMAIL_THRESHOLD
    ]
    result.sort(key=lambda x: x["count"], reverse=True)

    # Trim message_ids to save memory (keep at most 5 for reference)
    for s in result:
        s["message_ids"] = s["message_ids"][:5]

    return result, total_fetched


def _extract_email(from_header):
    """Extract email address from a From header like 'Name <email@example.com>'."""
    match = re.search(r"<([^>]+)>", from_header)
    if match:
        return match.group(1).strip()
    # Bare email address
    match = re.search(r"[\w.+-]+@[\w.-]+\.\w+", from_header)
    if match:
        return match.group(0).strip()
    return from_header.strip()


def _extract_name(from_header):
    """Extract display name from a From header."""
    match = re.match(r'^"?([^"<]*)"?\s*<', from_header)
    if match:
        name = match.group(1).strip().strip('"')
        return name if name else None
    return None


def _parse_unsubscribe_header(header_value):
    """Parse List-Unsubscribe header into (http_link, mailto).

    The header looks like: <https://example.com/unsub>, <mailto:unsub@example.com>
    """
    http_link = None
    mailto = None

    parts = re.findall(r"<([^>]+)>", header_value)
    for part in parts:
        part = part.strip()
        if part.startswith("http://") or part.startswith("https://"):
            http_link = part
        elif part.startswith("mailto:"):
            mailto = part[7:]  # strip "mailto:"

    return http_link, mailto
