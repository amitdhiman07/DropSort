#!/usr/bin/env bash
set -e

PROJECT_DIR="$(cd "$(dirname "$0")" && pwd)"
cd "$PROJECT_DIR"

echo "=========================================="
echo "  DropSort - Linux Setup & Launcher"
echo "=========================================="

if ! command -v python3 >/dev/null 2>&1; then
    echo "Error: Python 3.9+ is required. Install python3 and python3-venv first."
    exit 1
fi

if [ ! -x "$PROJECT_DIR/.venv/bin/python3" ]; then
    echo "[1/3] Creating virtual environment..."
    python3 -m venv "$PROJECT_DIR/.venv"
    echo "[2/3] Installing DropSort dependencies..."
    "$PROJECT_DIR/.venv/bin/pip" install --upgrade pip >/dev/null 2>&1 || true
    "$PROJECT_DIR/.venv/bin/pip" install -r "$PROJECT_DIR/requirements.txt"
fi

echo "[3/3] Installing application menu shortcut..."
APP_DIR="$HOME/.local/share/applications"
mkdir -p "$APP_DIR"
DESKTOP_FILE="$APP_DIR/dropsort.desktop"

cat > "$DESKTOP_FILE" <<EOF
[Desktop Entry]
Type=Application
Name=DropSort
Comment=Smart Downloads Organiser
Path=$PROJECT_DIR
Exec=$PROJECT_DIR/.venv/bin/python3 -m dropsort
Icon=$PROJECT_DIR/dropsort/ui/dropsort_icon.png
Terminal=false
Categories=Utility;
StartupNotify=true
EOF

chmod +x "$DESKTOP_FILE"
update-desktop-database "$APP_DIR" >/dev/null 2>&1 || true

echo "Launching DropSort..."
nohup "$PROJECT_DIR/.venv/bin/python3" -m dropsort >/tmp/dropsort.log 2>&1 &
echo "Done! You can now launch DropSort anytime from your Application Menu."
