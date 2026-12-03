#!/bin/bash
# Double-click to start the Stagg EKG+ controller.
cd "$(dirname "$0")"
if ! command -v python3 >/dev/null 2>&1; then
  echo "Python 3 is needed. macOS will offer to install it (Command Line Tools) — accept, then double-click this again."
  xcode-select --install 2>/dev/null
  read -n 1 -s -r -p "Press any key to close."
  exit 1
fi

# Older Pythons (like macOS's built-in 3.9) need older, compatible package versions.
if python3 -c 'import sys; sys.exit(0 if sys.version_info >= (3, 10) else 1)'; then
  PKGS="bleak"
else
  PKGS="bleak<1.2 pyobjc-core<12 pyobjc-framework-CoreBluetooth<12 pyobjc-framework-libdispatch<12"
fi

if [ ! -f .venv/.ready ]; then
  echo "First run: setting things up (takes a minute)…"
  rm -rf .venv
  if python3 -m venv .venv \
     && ./.venv/bin/pip install --quiet --upgrade pip \
     && ./.venv/bin/pip install --quiet --only-binary=:all: $PKGS; then
    touch .venv/.ready
  else
    rm -rf .venv
    echo
    echo "Setup failed. Copy the messages above and send them to Claude."
    read -n 1 -s -r -p "Press any key to close."
    exit 1
  fi
fi
exec ./.venv/bin/python stagg_kettle.py
