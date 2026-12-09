"""Run this once on your own computer to let the app read and reply to the robot's Gmail inbox.

You need the OAuth "Desktop app" client file from Google Cloud (see README, step 4),
saved as client_secret.json next to this project.

    python scripts/gmail_setup.py client_secret.json

A browser opens: sign in with the *robot's* Gmail account (not your personal one).
It prints the three values to store as secrets.
"""

from __future__ import annotations

import json
import sys

from google_auth_oauthlib.flow import InstalledAppFlow

SCOPES = ["https://www.googleapis.com/auth/gmail.modify"]


def main() -> None:
    if len(sys.argv) != 2:
        sys.exit("Usage: python scripts/gmail_setup.py client_secret.json")
    flow = InstalledAppFlow.from_client_secrets_file(sys.argv[1], SCOPES)
    creds = flow.run_local_server(port=0, prompt="consent", access_type="offline")
    client = json.load(open(sys.argv[1]))["installed"]
    print("\nStore these as secrets (see README):")
    print(f"GMAIL_CLIENT_ID={client['client_id']}")
    print(f"GMAIL_CLIENT_SECRET={client['client_secret']}")
    print(f"GMAIL_REFRESH_TOKEN={creds.refresh_token}")


if __name__ == "__main__":
    main()
