"""Email scanning engine - fetches and analyzes Gmail messages."""

import base64
import email
import logging
import re
from collections import defaultdict
from datetime import datetime, timedelta, timezone

from googleapiclient.discovery import build

import config

logger = logging.getLogger(__name__)


def build_gmail_service(credentials):
    """Build a Gmail API service instance."""
    return build("gmail", "v1", credentials=credentials)


def scan_emails(service, days=None, progress=None, cancel_flag=None):
    """Scan emails from the past N days and return sender analysis.

    All filter-relevant fields (unread_pct, never_replied, is_bulk, going_stale)
    are computed per-sender so the frontend can filter client-side.

    If progress dict is provided, it will be updated in-place with:
        total_messages, processed, status, error
    cancel_flag: threading.Event that, when set, aborts the scan
    """
    if days is None:
        days = config.DEFAULT_SCAN_DAYS
    if progress is None:
        progress = {}

    progress.update({"total_messages": 0, "processed": 0, "status": "listing", "error": None})

    # Get the authenticated user's email so we can exclude it from results
    try:
        profile = service.users().getProfile(userId="me").execute()
        user_email = profile.get("emailAddress", "").lower()
    except Exception:
        user_email = ""

    after_date = datetime.now(timezone.utc) - timedelta(days=days)
    query = f"after:{after_date.strftime('%Y/%m/%d')}"

    logger.info("Gmail query: %s", query)

    # First, collect all message IDs
    all_message_ids = []
    page_token = None

    while True:
        if cancel_flag and cancel_flag.is_set():
            progress["status"] = "cancelled"
            return [], 0

        results = service.users().messages().list(
            userId="me",
            q=query,
            maxResults=500,
            pageToken=page_token,
        ).execute()

        messages = results.get("messages", [])
        if not messages:
            break

        all_message_ids.extend(msg["id"] for msg in messages)
        progress["total_messages"] = len(all_message_ids)

        page_token = results.get("nextPageToken")
        if not page_token:
            break

    logger.info("Found %d messages to scan", len(all_message_ids))
    progress["status"] = "scanning"

    senders = defaultdict(lambda: {
        "email": "",
        "name": "",
        "count": 0,
        "subject_sample": "",
        "unsubscribe_link": None,
        "unsubscribe_mailto": None,
        "has_unsubscribe": False,
        "message_ids": [],
        "unread_count": 0,
        "is_bulk": False,
        "latest_message_ts": 0,
        "latest_read_ts": 0,
    })

    total_fetched = 0

    # Batch fetch message headers (up to 100 per batch)
    for i in range(0, len(all_message_ids), 100):
        if cancel_flag and cancel_flag.is_set():
            progress["status"] = "cancelled"
            return [], 0

        chunk = all_message_ids[i:i + 100]
        batch = service.new_batch_http_request()

        def _make_callback(msg_id):
            def _callback(request_id, response, exception):
                nonlocal total_fetched
                if exception or not response:
                    total_fetched += 1
                    progress["processed"] = total_fetched
                    return

                headers = {h["name"].lower(): h["value"] for h in response.get("payload", {}).get("headers", [])}

                from_header = headers.get("from", "")
                sender_email = _extract_email(from_header)
                sender_name = _extract_name(from_header)

                if not sender_email:
                    total_fetched += 1
                    progress["processed"] = total_fetched
                    return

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

                # Track unread status
                label_ids = response.get("labelIds", [])
                if "UNREAD" in label_ids:
                    entry["unread_count"] += 1

                # Track bulk/automated sender
                precedence = headers.get("precedence", "").lower()
                if precedence in ("bulk", "list") or headers.get("list-id"):
                    entry["is_bulk"] = True

                # Track timestamps for going_stale filter
                internal_date = int(response.get("internalDate", 0))
                if internal_date > entry["latest_message_ts"]:
                    entry["latest_message_ts"] = internal_date
                if "UNREAD" not in label_ids and internal_date > entry["latest_read_ts"]:
                    entry["latest_read_ts"] = internal_date

                total_fetched += 1
                progress["processed"] = total_fetched
            return _callback

        for msg_id in chunk:
            batch.add(
                service.users().messages().get(
                    userId="me",
                    id=msg_id,
                    format="metadata",
                    metadataHeaders=["From", "Subject", "List-Unsubscribe", "Precedence", "List-Id"],
                ),
                callback=_make_callback(msg_id),
            )

        batch.execute()

    # Filter to bulk senders, exclude the user's own email, and sort by count
    result = [
        s for s in senders.values()
        if s["count"] >= config.MIN_EMAIL_THRESHOLD
        and s["email"] != user_email
    ]

    # Compute derived fields for client-side filtering
    progress["status"] = "checking_replies"
    replied_to = _get_replied_addresses(service, after_date)

    now_ms = int(datetime.now(timezone.utc).timestamp() * 1000)
    thirty_days_ms = 30 * 24 * 60 * 60 * 1000

    for s in result:
        s["unread_pct"] = round(100 * s["unread_count"] / s["count"]) if s["count"] else 0
        s["never_replied"] = s["email"] not in replied_to
        s["going_stale"] = (
            s["latest_message_ts"] > 0
            and (now_ms - s["latest_message_ts"]) < thirty_days_ms
            and (s["latest_read_ts"] == 0 or (now_ms - s["latest_read_ts"]) > thirty_days_ms)
        )
        s["is_personal"] = _is_personal_domain(s["email"])

    result.sort(key=lambda x: x["count"], reverse=True)

    # Trim message_ids to save memory (keep at most 5 for reference)
    for s in result:
        s["message_ids"] = s["message_ids"][:5]

    return result, total_fetched


def _get_replied_addresses(service, after_date):
    """Get the set of email addresses we've sent mail to in the given window."""
    query = f"in:sent after:{after_date.strftime('%Y/%m/%d')}"
    addresses = set()
    page_token = None

    while True:
        results = service.users().messages().list(
            userId="me", q=query, maxResults=500, pageToken=page_token,
        ).execute()

        messages = results.get("messages", [])
        if not messages:
            break

        for i in range(0, len(messages), 100):
            chunk = messages[i:i + 100]
            batch = service.new_batch_http_request()

            def _make_cb(batch_addresses):
                def _cb(request_id, response, exception):
                    if exception or not response:
                        return
                    headers = {h["name"].lower(): h["value"] for h in response.get("payload", {}).get("headers", [])}
                    for field in ("to", "cc"):
                        for addr in _extract_all_emails(headers.get(field, "")):
                            batch_addresses.add(addr.lower())
                return _cb

            for msg_stub in chunk:
                batch.add(
                    service.users().messages().get(
                        userId="me", id=msg_stub["id"], format="metadata",
                        metadataHeaders=["To", "Cc"],
                    ),
                    callback=_make_cb(addresses),
                )
            batch.execute()

        page_token = results.get("nextPageToken")
        if not page_token:
            break

    return addresses


def _extract_all_emails(header_value):
    """Extract all email addresses from a header like 'Name <a@b.com>, Name2 <c@d.com>'."""
    return re.findall(r"[\w.+-]+@[\w.-]+\.\w+", header_value)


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


_PERSONAL_DOMAINS = {
    "gmail.com", "googlemail.com",
    "hotmail.com", "outlook.com", "live.com", "msn.com",
    "yahoo.com", "ymail.com", "rocketmail.com",
    "icloud.com", "me.com", "mac.com",
    "aol.com",
    "protonmail.com", "proton.me", "pm.me",
    "zoho.com", "zohomail.com",
    "mail.com", "email.com",
    "fastmail.com",
    "tutanota.com", "tuta.com",
    "gmx.com", "gmx.net",
    "yandex.com", "yandex.ru",
    "hey.com",
    "comcast.net", "att.net", "verizon.net", "sbcglobal.net",
    "cox.net", "charter.net", "earthlink.net",
}


def _is_personal_domain(email_address):
    """Check if an email address is from a personal/consumer email provider."""
    domain = email_address.rsplit("@", 1)[-1].lower() if "@" in email_address else ""
    return domain in _PERSONAL_DOMAINS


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
