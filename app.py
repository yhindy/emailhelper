"""Flask web application for Gmail Unsubscribe Helper."""

import logging
import threading
import uuid
from threading import Event

from flask import Flask, redirect, render_template, request, session, url_for, jsonify

import config
import gmail_auth
import scanner
import unsubscriber

logging.basicConfig(level=logging.INFO)
logger = logging.getLogger(__name__)

app = Flask(__name__)
app.secret_key = config.SECRET_KEY

# In-memory store for scan state (keyed by scan_id)
# Each entry: {"progress": {...}, "result": None | {...}, "error": None | str}
_scans = {}


@app.route("/")
def index():
    """Landing page — shows auth status and scan button."""
    creds = gmail_auth.get_credentials()
    authenticated = creds is not None
    scan_id = session.get("scan_id")
    return render_template(
        "index.html",
        authenticated=authenticated,
        scan_id=scan_id,
    )


@app.route("/auth")
def auth():
    """Start OAuth2 flow."""
    redirect_uri = url_for("auth_callback", _external=True)
    flow = gmail_auth.create_auth_flow(redirect_uri)
    auth_url, state = flow.authorization_url(
        access_type="offline",
        include_granted_scopes="true",
        prompt="consent",
    )
    session["oauth_state"] = state
    session["redirect_uri"] = redirect_uri
    return redirect(auth_url)


@app.route("/auth/callback")
def auth_callback():
    """Handle OAuth2 callback."""
    redirect_uri = session.get("redirect_uri", url_for("auth_callback", _external=True))
    flow = gmail_auth.create_auth_flow(redirect_uri)
    flow.state = session.get("oauth_state")
    gmail_auth.complete_auth_flow(flow, request.url)
    return redirect(url_for("index"))


@app.route("/logout")
def logout():
    """Clear credentials and session."""
    gmail_auth.clear_credentials()
    session.clear()
    _scans.clear()
    return redirect(url_for("index"))


@app.route("/scan", methods=["POST"])
def scan():
    """Start a background scan and return a scan_id for polling."""
    creds = gmail_auth.get_credentials()
    if not creds:
        return jsonify({"error": "Not authenticated"}), 401

    days = request.form.get("days", config.DEFAULT_SCAN_DAYS, type=int)

    scan_id = str(uuid.uuid4())
    progress = {}
    cancel_flag = Event()
    _scans[scan_id] = {"progress": progress, "result": None, "error": None, "days": days, "cancel": cancel_flag}
    session["scan_id"] = scan_id

    def _run_scan():
        try:
            service = scanner.build_gmail_service(creds)
            senders, total_scanned = scanner.scan_emails(
                service, days=days, progress=progress,
                cancel_flag=cancel_flag,
            )
            _scans[scan_id]["result"] = {
                "senders": senders,
                "total_scanned": total_scanned,
                "days": days,
            }
        except Exception as e:
            logger.exception("Scan failed")
            _scans[scan_id]["error"] = str(e)
            progress["status"] = "error"

    threading.Thread(target=_run_scan, daemon=True).start()
    return jsonify({"scan_id": scan_id})


@app.route("/scan/status")
def scan_status():
    """Poll for scan progress."""
    scan_id = request.args.get("scan_id") or session.get("scan_id")
    if not scan_id or scan_id not in _scans:
        return jsonify({"status": "none"})

    scan_entry = _scans[scan_id]
    progress = scan_entry["progress"]

    if scan_entry["error"]:
        resp = {"status": "error", "error": scan_entry["error"]}
    elif scan_entry["result"]:
        resp = {"status": "done"}
        resp.update(scan_entry["result"])
    else:
        resp = {
            "status": progress.get("status", "pending"),
            "total_messages": progress.get("total_messages", 0),
            "processed": progress.get("processed", 0),
        }

    return jsonify(resp)


@app.route("/scan/cancel", methods=["POST"])
def scan_cancel():
    """Cancel a running scan."""
    scan_id = request.args.get("scan_id") or session.get("scan_id")
    if scan_id and scan_id in _scans:
        _scans[scan_id]["cancel"].set()
        return jsonify({"status": "cancelled"})
    return jsonify({"status": "not_found"}), 404


@app.route("/unsubscribe", methods=["POST"])
def unsubscribe():
    """Unsubscribe from selected senders."""
    creds = gmail_auth.get_credentials()
    if not creds:
        return jsonify({"error": "Not authenticated"}), 401

    data = request.get_json()
    if not data or "senders" not in data:
        return jsonify({"error": "No senders specified"}), 400

    selected_senders = data["senders"]  # list of sender info dicts
    service = scanner.build_gmail_service(creds)

    results = []
    for sender_info in selected_senders:
        result = unsubscriber.unsubscribe(sender_info)

        # If method is mailto, actually send the email
        if result["method"] == "mailto" and sender_info.get("unsubscribe_mailto"):
            sent = unsubscriber.send_unsubscribe_email(
                service, sender_info["unsubscribe_mailto"]
            )
            if sent:
                result["detail"] = f"Sent unsubscribe email to {sender_info['unsubscribe_mailto']}"
            else:
                result["success"] = False
                result["detail"] = f"Failed to send unsubscribe email to {sender_info['unsubscribe_mailto']}"

        results.append(result)

    return jsonify({"results": results})


if __name__ == "__main__":
    app.run(host=config.HOST, port=config.PORT, debug=True)
