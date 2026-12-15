#!/usr/bin/env bash
set -euo pipefail

PROJECT_DIR="$(cd "$(dirname "$0")" && pwd)"
cd "$PROJECT_DIR"

if ! command -v python3 >/dev/null 2>&1; then
    echo "Python 3.9+ is required. Install python3 and python3-venv using your package manager first."
    exit 1
fi

if ! python3 -c "import sys, venv, ensurepip; raise SystemExit(0 if sys.version_info >= (3, 9) else 1)" >/dev/null 2>&1; then
    echo "Python 3.9+ with 'venv' / 'ensurepip' support is required."
    echo "  Debian/Ubuntu: sudo apt update && sudo apt install -y python3 python3-venv python3-pip"
    echo "  Fedora:        sudo dnf install -y python3 python3-pip"
    echo "  Arch:          sudo pacman -S python python-pip"
    exit 1
fi

export PYTHONPATH="$PROJECT_DIR"
python3 -m dropsort.installer --project-root "$PROJECT_DIR" "$@"
