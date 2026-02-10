"""Flask web application for Gmail Unsubscribe Helper."""

import json
import logging

from flask import Flask, redirect, render_template, request, session, url_for, jsonify

import config
import gmail_auth
import scanner
import unsubscriber

logging.basicConfig(level=logging.INFO)
logger = logging.getLogger(__name__)

app = Flask(__name__)
app.secret_key = config.SECRET_KEY

# In-memory store for scan results (keyed by session)
_scan_cache = {}


@app.route("/")
def index():
    """Landing page — shows auth status and scan button."""
    creds = gmail_auth.get_credentials()
    authenticated = creds is not None
    scan_data = _scan_cache.get(session.get("scan_id"))
    return render_template(
        "index.html",
        authenticated=authenticated,
        scan_data=scan_data,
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
    _scan_cache.clear()
    return redirect(url_for("index"))


@app.route("/scan", methods=["POST"])
def scan():
    """Scan emails and return sender analysis."""
    creds = gmail_auth.get_credentials()
    if not creds:
        return jsonify({"error": "Not authenticated"}), 401

    days = request.form.get("days", config.DEFAULT_SCAN_DAYS, type=int)

    try:
        service = scanner.build_gmail_service(creds)
        senders, total_scanned = scanner.scan_emails(service, days=days)

        scan_id = f"scan_{id(senders)}"
        _scan_cache[scan_id] = {
            "senders": senders,
            "total_scanned": total_scanned,
            "days": days,
        }
        session["scan_id"] = scan_id

        return jsonify({
            "senders": senders,
            "total_scanned": total_scanned,
            "days": days,
        })

    except Exception as e:
        logger.exception("Scan failed")
        return jsonify({"error": str(e)}), 500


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
