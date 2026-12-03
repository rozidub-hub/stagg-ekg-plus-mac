#!/bin/bash
# Launcher for Stagg Kettle.app (self-contained: works from any location).
RES="$(cd "$(dirname "$0")/../Resources" && pwd)"
SUPPORT="$HOME/Library/Application Support/Stagg Kettle"
LOG="$HOME/Library/Logs/Stagg Kettle.log"
mkdir -p "$SUPPORT" "$HOME/Library/Logs"
cd "$SUPPORT" || exit 1

say_dialog() {
  osascript -e "display dialog \"$1\" with title \"Stagg Kettle\" buttons {\"OK\"} default button \"OK\"" >/dev/null 2>&1
}

if ! command -v python3 >/dev/null 2>&1 || ! python3 -c 'pass' >/dev/null 2>&1; then
  say_dialog "Python 3 is needed. macOS will offer to install the Command Line Tools — accept, then open Stagg Kettle again."
  xcode-select --install 2>/dev/null
  exit 1
fi

if [ ! -f .venv/.ready ]; then
  osascript -e 'display notification "Setting things up — this takes about a minute the first time." with title "Stagg Kettle"' >/dev/null 2>&1
  if python3 -c 'import sys; sys.exit(0 if sys.version_info >= (3, 10) else 1)'; then
    PKGS="bleak"
  else
    PKGS="bleak<1.2 pyobjc-core<12 pyobjc-framework-CoreBluetooth<12 pyobjc-framework-libdispatch<12"
  fi
  rm -rf .venv
  if python3 -m venv .venv >>"$LOG" 2>&1 \
     && ./.venv/bin/pip install --quiet --upgrade pip >>"$LOG" 2>&1 \
     && ./.venv/bin/pip install --quiet --only-binary=:all: $PKGS >>"$LOG" 2>&1; then
    touch .venv/.ready
  else
    rm -rf .venv
    say_dialog "Setup failed. Check your internet connection and try again. Details are in your Library/Logs folder (Stagg Kettle.log)."
    exit 1
  fi
fi

exec ./.venv/bin/python "$RES/stagg_kettle.py" >>"$LOG" 2>&1
