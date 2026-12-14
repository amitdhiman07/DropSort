#!/bin/bash
set -e

PROJECT_DIR="$(cd "$(dirname "$0")" && pwd)"
cd "$PROJECT_DIR"

if [ ! -x "$PROJECT_DIR/.venv/bin/python3" ]; then
    echo "Setting up DropSort for first launch..."
    python3 -m venv "$PROJECT_DIR/.venv"
    "$PROJECT_DIR/.venv/bin/pip" install -r "$PROJECT_DIR/requirements.txt"
fi

export PYTHONPATH="$PROJECT_DIR"
nohup "$PROJECT_DIR/.venv/bin/python3" -m dropsort >/tmp/dropsort.log 2>&1 &
echo "DropSort launched! You can close this window."
