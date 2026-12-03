#!/bin/bash
# Double-click to run a Bluetooth diagnostic. Copy everything it prints and send it to Claude.
cd "$(dirname "$0")"
if [ ! -f .venv/.ready ]; then
  echo "Please run 'Start Stagg Kettle.command' once first (it sets things up), then close it and run this."
  read -n 1 -s -r -p "Press any key to close."; exit 1
fi
./.venv/bin/python diagnose.py
echo
read -n 1 -s -r -p "Done. Copy the text above, then press any key to close."
