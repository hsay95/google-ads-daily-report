"""One-time OAuth installed-app flow to obtain a refresh_token for google-ads.yaml.

Usage:
  python scripts/get_refresh_token.py
Then paste the printed refresh_token into google-ads.yaml.

Prereqs (Google Cloud Console > APIs & Services > Credentials):
  1. Create an OAuth 2.0 Client ID of type "Desktop app".
  2. Enable the Google Ads API for your project.
  3. Copy the client_id + client_secret here or pass via env:
       OAUTH_CLIENT_ID, OAUTH_CLIENT_SECRET
"""
from __future__ import annotations

import os
import sys

# Project root on path
sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

CLIENT_ID = os.getenv("OAUTH_CLIENT_ID", "PASTE_CLIENT_ID")
CLIENT_SECRET = os.getenv("OAUTH_CLIENT_SECRET", "PASTE_CLIENT_SECRET")
SCOPE = "https://www.googleapis.com/auth/adwords"


def main() -> int:
    if "PASTE" in CLIENT_ID or "PASTE" in CLIENT_SECRET:
        print("Set OAUTH_CLIENT_ID and OAUTH_CLIENT_SECRET env vars first.")
        print("  export OAUTH_CLIENT_ID=....apps.googleusercontent.com")
        print("  export OAUTH_CLIENT_SECRET=....")
        return 1

    try:
        from google_auth_oauthlib.flow import InstalledAppFlow
    except ImportError:
        print("Install auth deps: pip install google-auth-oauthlib")
        return 1

    client_config = {
        "installed": {
            "client_id": CLIENT_ID,
            "client_secret": CLIENT_SECRET,
            "auth_uri": "https://accounts.google.com/o/oauth2/auth",
            "token_uri": "https://oauth2.googleapis.com/token",
            "redirect_uris": ["http://localhost"],
        }
    }
    flow = InstalledAppFlow.from_client_config(client_config, scopes=[SCOPE])
    flow.run_local_server(port=0, prompt="consent", access_type="offline")
    creds = flow.credentials

    print("\n================ DONE ================")
    print("Put these into google-ads.yaml:")
    print(f"  client_id:     {CLIENT_ID}")
    print(f"  client_secret: {CLIENT_SECRET}")
    print(f"  refresh_token: {creds.refresh_token}")
    print("=====================================\n")
    return 0


if __name__ == "__main__":
    sys.exit(main())
