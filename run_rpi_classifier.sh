#!/bin/sh

set -eu

SCRIPT_DIR="$(CDPATH= cd -- "$(dirname "$0")" && pwd)"
PYTHON_BIN="${PYTHON_BIN:-$SCRIPT_DIR/venv/bin/python}"

exec "$PYTHON_BIN" "$SCRIPT_DIR/live_usb_classifier.py" \
  --camera-mode local \
  --camera-path /dev/video0 \
  --center-zone \
  --center-zone-scale 0.6 \
  --min-confidence 0.95 \
  --min-margin 0.35 \
  --stable-frames 6 \
  --min-average-confidence 0.96 \
  --min-average-margin 0.35 \
  --cooldown 5 \
  --fast-trigger-confidence 0.985 \
  --fast-trigger-margin 0.55 \
  --fast-trigger-frames 2 \
  "$@"
