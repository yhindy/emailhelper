"""Gmail OAuth2 authentication helper."""

import os
import json

from google.auth.transport.requests import Request
from google.oauth2.credentials import Credentials
from google_auth_oauthlib.flow import Flow

import config


def get_credentials():
    """Load existing credentials from token file, or return None."""
    if os.path.exists(config.TOKEN_FILE):
        creds = Credentials.from_authorized_user_file(config.TOKEN_FILE, config.SCOPES)
        if creds and creds.valid:
            return creds
        if creds and creds.expired and creds.refresh_token:
            creds.refresh(Request())
            _save_credentials(creds)
            return creds
    return None


def create_auth_flow(redirect_uri):
    """Create an OAuth2 flow for browser-based authentication."""
    flow = Flow.from_client_secrets_file(
        config.CREDENTIALS_FILE,
        scopes=config.SCOPES,
        redirect_uri=redirect_uri,
    )
    return flow


def complete_auth_flow(flow, authorization_response):
    """Complete the OAuth2 flow and save credentials."""
    flow.fetch_token(authorization_response=authorization_response)
    creds = flow.credentials
    _save_credentials(creds)
    return creds


def _save_credentials(creds):
    """Save credentials to the token file."""
    with open(config.TOKEN_FILE, "w") as f:
        f.write(creds.to_json())


def clear_credentials():
    """Remove stored credentials."""
    if os.path.exists(config.TOKEN_FILE):
        os.remove(config.TOKEN_FILE)
