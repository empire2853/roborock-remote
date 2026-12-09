#!/usr/bin/env bash
# One command to put the laptop page online:   bash web_setup.sh
# Asks a few questions, signs in to Google Cloud, then deploys. Safe to run again.
set -euo pipefail
cd "$(dirname "$0")"

if [[ ! -f roborock_user_data.json ]]; then
  echo "First run:  bash check.sh   (it logs in to Roborock), then run this again."
  exit 1
fi

# 1. Google Cloud tools
if ! command -v gcloud >/dev/null 2>&1; then
  if [[ ! -x "$HOME/google-cloud-sdk/bin/gcloud" ]]; then
    echo "==> Installing Google Cloud tools (about a minute)..."
    curl -fsSL https://dl.google.com/dl/cloudsdk/channels/rapid/downloads/google-cloud-cli-linux-x86_64.tar.gz | tar xz -C "$HOME"
  fi
  export PATH="$HOME/google-cloud-sdk/bin:$PATH"
fi

# 2. Sign in to Google
if [[ -z "$(gcloud auth list --filter=status:ACTIVE --format='value(account)' 2>/dev/null)" ]]; then
  echo
  echo "==> Sign in to Google."
  echo "    1. Click the long link below (or Ctrl+click it). It opens a Google sign-in page."
  echo "    2. Sign in with YOUR Gmail (the one that has the Google Cloud trial) and click Allow."
  echo "    3. Google shows a code. Copy it, come back here, paste it (Ctrl+V) and press Enter."
  echo
  gcloud auth login --no-launch-browser
fi

# 3. Settings
if [[ ! -f .env ]]; then
  echo
  read -rp "Google Cloud Project ID (e.g. robot-vacuum-517206): " project
  read -rp "Your Roborock email: " robo_email
  while true; do
    read -rp "Choose a password for her page (at least 6 characters): " web_password
    [[ ${#web_password} -ge 6 ]] && break
    echo "Too short, try again."
  done
  cat > .env <<EOF
GCP_PROJECT=$project
GCP_REGION=us-east1
ROBOROCK_EMAIL=$robo_email
ROBOROCK_DEVICE_NAME=
ROOM_NAMES=
WEB_PASSWORD=$web_password
ALLOWED_NUMBERS=
GMAIL_CLIENT_ID=
GMAIL_CLIENT_SECRET=
GMAIL_REFRESH_TOKEN=
EOF
  chmod 600 .env
  echo "Saved. (To change these later, edit the .env file, or delete it and run this again.)"
fi

# 4. Deploy
echo
bash deploy.sh
