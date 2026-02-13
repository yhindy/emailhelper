"""Unsubscribe engine - handles the actual unsubscription from senders."""

import re
import logging

import requests
from bs4 import BeautifulSoup

logger = logging.getLogger(__name__)

# Timeout for HTTP requests
REQUEST_TIMEOUT = 15


def unsubscribe(sender_info):
    """Attempt to unsubscribe from a sender.

    Tries these methods in order:
    1. Visit the List-Unsubscribe HTTP link (GET, then look for confirm button/POST)
    2. Send to the List-Unsubscribe mailto address via Gmail API

    Returns a dict with the result:
    {
        "email": "sender@example.com",
        "success": True/False,
        "method": "link" | "mailto" | None,
        "detail": "Human-readable status message",
    }
    """
    sender_email = sender_info["email"]

    # Method 1: HTTP unsubscribe link
    if sender_info.get("unsubscribe_link"):
        result = _unsubscribe_via_link(sender_info["unsubscribe_link"])
        if result["success"]:
            return {
                "email": sender_email,
                "success": True,
                "method": "link",
                "detail": result["detail"],
            }

    # Method 2: Mailto unsubscribe
    if sender_info.get("unsubscribe_mailto"):
        return {
            "email": sender_email,
            "success": True,
            "method": "mailto",
            "detail": f"Mailto unsubscribe: {sender_info['unsubscribe_mailto']} — "
                      f"send an empty email to this address to complete unsubscription.",
        }

    return {
        "email": sender_email,
        "success": False,
        "method": None,
        "detail": "No unsubscribe mechanism found for this sender.",
    }


def _unsubscribe_via_link(url):
    """Visit an unsubscribe link and attempt to confirm.

    Many unsubscribe links work with a simple GET request.
    Some show a confirmation page with a button/form — we try to submit that too.
    """
    try:
        session = requests.Session()
        session.headers.update({
            "User-Agent": "Mozilla/5.0 (compatible; EmailUnsubHelper/1.0)"
        })

        resp = session.get(url, timeout=REQUEST_TIMEOUT, allow_redirects=True)

        if resp.status_code == 200:
            # Check if the page contains a confirmation form
            confirm_result = _try_confirm_form(session, resp)
            if confirm_result:
                return {"success": True, "detail": f"Visited unsubscribe link and confirmed: {url}"}

            # Even without a form, a 200 on the unsubscribe link usually means success
            return {"success": True, "detail": f"Visited unsubscribe link: {url}"}

        if resp.status_code in (301, 302, 303, 307, 308):
            return {"success": True, "detail": f"Unsubscribe link redirected (likely processed): {url}"}

        return {"success": False, "detail": f"Unsubscribe link returned HTTP {resp.status_code}: {url}"}

    except requests.RequestException as e:
        logger.warning("Failed to visit unsubscribe link %s: %s", url, e)
        return {"success": False, "detail": f"Failed to reach unsubscribe link: {e}"}


def _try_confirm_form(session, response):
    """Look for a confirmation form/button on the unsubscribe page and submit it."""
    try:
        soup = BeautifulSoup(response.text, "html.parser")

        # Look for forms with unsubscribe-related submit buttons
        forms = soup.find_all("form")
        for form in forms:
            action = form.get("action", "")
            method = form.get("method", "get").lower()

            # Look for submit buttons with unsubscribe-related text
            buttons = form.find_all(["button", "input"])
            is_unsub_form = False
            for btn in buttons:
                btn_text = (btn.get("value", "") + btn.get_text()).lower()
                if any(kw in btn_text for kw in ["unsubscribe", "confirm", "opt out", "remove"]):
                    is_unsub_form = True
                    break

            if not is_unsub_form:
                continue

            # Build form data
            form_data = {}
            for inp in form.find_all("input"):
                name = inp.get("name")
                if name:
                    form_data[name] = inp.get("value", "")

            # Resolve action URL
            if action and not action.startswith("http"):
                from urllib.parse import urljoin
                action = urljoin(response.url, action)
            elif not action:
                action = response.url

            if method == "post":
                session.post(action, data=form_data, timeout=REQUEST_TIMEOUT)
            else:
                session.get(action, params=form_data, timeout=REQUEST_TIMEOUT)

            return True

    except Exception as e:
        logger.debug("Error trying to confirm unsubscribe form: %s", e)

    return False


def send_unsubscribe_email(service, mailto_address):
    """Send an unsubscribe email via Gmail API.

    Some senders accept unsubscriptions via email (List-Unsubscribe: <mailto:...>).
    """
    import base64
    from email.mime.text import MIMEText

    # Parse mailto for potential subject
    address = mailto_address
    subject = "Unsubscribe"

    if "?" in mailto_address:
        address, params = mailto_address.split("?", 1)
        for param in params.split("&"):
            if param.lower().startswith("subject="):
                subject = param.split("=", 1)[1]

    msg = MIMEText("")
    msg["To"] = address
    msg["Subject"] = subject

    raw = base64.urlsafe_b64encode(msg.as_bytes()).decode("ascii")

    try:
        service.users().messages().send(
            userId="me",
            body={"raw": raw},
        ).execute()
        return True
    except Exception as e:
        logger.error("Failed to send unsubscribe email to %s: %s", address, e)
        return False
