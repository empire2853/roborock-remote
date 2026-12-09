#!/usr/bin/env bash
# Shortcut for phones: installs what's needed, then runs the robot check.
cd "$(dirname "$0")"
echo "Installing (about a minute)..."
pip install -q -r requirements-dev.txt >/dev/null 2>&1 || pip install -r requirements-dev.txt
python scripts/roborock_setup.py
