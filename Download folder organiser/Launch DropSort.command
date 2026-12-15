#!/bin/bash
set -euo pipefail

PROJECT_DIR="$(cd "$(dirname "$0")" && pwd)"
cd "$PROJECT_DIR"

export PATH="/opt/homebrew/bin:/usr/local/bin:/Library/Frameworks/Python.framework/Versions/Current/bin:/Library/Frameworks/Python.framework/Versions/3.12/bin:/Library/Frameworks/Python.framework/Versions/3.11/bin:/Library/Frameworks/Python.framework/Versions/3.10/bin:/Library/Frameworks/Python.framework/Versions/3.9/bin:$PATH"

SETUP_ONLY=0
NON_INTERACTIVE=0
for arg in "$@"; do
    case "$arg" in
        --setup-only) SETUP_ONLY=1 ;;
        --non-interactive) NON_INTERACTIVE=1 ;;
    esac
done

# Clear Gatekeeper quarantine so DropSort.app opens cleanly on macOS 15+ Sequoia
if command -v xattr >/dev/null 2>&1; then
    xattr -dr com.apple.quarantine "$PROJECT_DIR/DropSort.app" "$PROJECT_DIR/Launch DropSort.command" 2>/dev/null || true
fi
chmod +x "$PROJECT_DIR/DropSort.app/Contents/MacOS/DropSort" 2>/dev/null || true
chmod +x "$PROJECT_DIR/Launch DropSort.command" 2>/dev/null || true

venv_is_healthy() {
    [ -x "$PROJECT_DIR/.venv/bin/python3" ] || return 1
    "$PROJECT_DIR/.venv/bin/python3" -c "import sys, PySide6, watchdog, pypdf, PIL; raise SystemExit(0 if sys.version_info >= (3, 9) else 1)" >/dev/null 2>&1
}

is_usable_python() {
    local py="$1"
    [ -x "$py" ] || return 1
    # Avoid triggering macOS Xcode CLT install popup when probing /usr/bin/python3
    if [ "$py" = "/usr/bin/python3" ] && ! xcode-select -p >/dev/null 2>&1; then
        return 1
    fi
    "$py" -c "import sys, venv, ensurepip; raise SystemExit(0 if sys.version_info >= (3, 9) else 1)" >/dev/null 2>&1
}

find_python3() {
    local candidates=(
        "/opt/homebrew/bin/python3.13"
        "/opt/homebrew/bin/python3.12"
        "/opt/homebrew/bin/python3.11"
        "/opt/homebrew/bin/python3.10"
        "/opt/homebrew/bin/python3.9"
        "/opt/homebrew/bin/python3"
        "/usr/local/bin/python3.13"
        "/usr/local/bin/python3.12"
        "/usr/local/bin/python3.11"
        "/usr/local/bin/python3.10"
        "/usr/local/bin/python3.9"
        "/usr/local/bin/python3"
        "/Library/Frameworks/Python.framework/Versions/3.13/bin/python3"
        "/Library/Frameworks/Python.framework/Versions/3.12/bin/python3"
        "/Library/Frameworks/Python.framework/Versions/3.11/bin/python3"
        "/Library/Frameworks/Python.framework/Versions/3.10/bin/python3"
        "/Library/Frameworks/Python.framework/Versions/3.9/bin/python3"
        "$HOME/.pyenv/shims/python3"
    )
    local py
    for py in "${candidates[@]}"; do
        if is_usable_python "$py"; then
            echo "$py"
            return 0
        fi
    done
    local path_py
    path_py="$(command -v python3 2>/dev/null || true)"
    if [ -n "$path_py" ] && is_usable_python "$path_py"; then
        echo "$path_py"
        return 0
    fi
    return 1
}

install_python_macos() {
    if command -v brew >/dev/null 2>&1; then
        echo "[DropSort] Installing Python 3.12 via Homebrew..."
        brew install python@3.12 && return 0
    fi

    echo "[DropSort] Downloading official universal macOS Python 3.12 installer..."
    local pkg_path="/tmp/python-3.12.10-macos11.pkg"
    if ! curl -fSL --connect-timeout 15 -o "$pkg_path" "https://www.python.org/ftp/python/3.12.10/python-3.12.10-macos11.pkg"; then
        echo "[DropSort] Failed to download Python installer. Check your internet connection or install Python 3.12 from https://www.python.org/downloads/macos/"
        return 1
    fi

    echo "[DropSort] Launching macOS Python installer (approve prompt if asked)..."
    if ! open -W "$pkg_path"; then
        rm -f "$pkg_path"
        return 1
    fi
    rm -f "$pkg_path"
    return 0
}

if ! venv_is_healthy; then
    if [ "$NON_INTERACTIVE" -eq 0 ] && [ "$SETUP_ONLY" -eq 0 ] && [ -t 0 ] && [ ! -f "$PROJECT_DIR/.venv/.consent_accepted" ]; then
        echo "------------------------------------------------------------"
        echo "  PRIVACY & LOCAL DATA DISCLAIMER"
        echo "------------------------------------------------------------"
        echo "  DropSort runs 100% locally on your Mac."
        echo "  All file sorting, PDF/OCR analysis, history, and optional"
        echo "  local AI stay strictly on your device — no files or user"
        echo "  data are ever uploaded or shared with external servers."
        echo "------------------------------------------------------------"
        echo ""
        printf "Do you understand and consent to proceed with local setup? (Y/N): "
        read -r CONSENT_REPLY
        case "$CONSENT_REPLY" in
            [Yy]|[Yy][Ee][Ss]) ;;
            *)
                echo ""
                echo "Setup cancelled because consent was not provided."
                exit 1
                ;;
        esac
        echo ""
    fi

    LOG_FILE="/tmp/dropsort_setup.log"
    if [ "$NON_INTERACTIVE" -eq 1 ]; then
        exec > "$LOG_FILE" 2>&1
    else
        exec > >(tee "$LOG_FILE") 2>&1
    fi
    if [ -r /etc/ssl/cert.pem ]; then
        export SSL_CERT_FILE="${SSL_CERT_FILE:-/etc/ssl/cert.pem}"
    fi

    echo "[DropSort] Checking Python 3.9+..."
    PYTHON_BIN="$(find_python3 || true)"

    if [ -z "$PYTHON_BIN" ]; then
        if [ "$NON_INTERACTIVE" -eq 1 ]; then
            echo "[DropSort] No Python 3.9+ found in non-interactive mode."
            exit 2
        fi
        install_python_macos || exit 1
        PYTHON_BIN="$(find_python3 || true)"
        if [ -z "$PYTHON_BIN" ]; then
            echo "[DropSort] Python 3.9+ still not found after install. Please reopen Launch DropSort.command once Python finishes installing."
            exit 1
        fi
    fi

    echo "[DropSort] Setting up virtual environment using $PYTHON_BIN..."
    rm -rf "$PROJECT_DIR/.venv"
    "$PYTHON_BIN" -m venv "$PROJECT_DIR/.venv"
    "$PROJECT_DIR/.venv/bin/python3" -m pip install --upgrade pip
    "$PROJECT_DIR/.venv/bin/python3" -m pip install -r "$PROJECT_DIR/requirements.txt"

    if ! venv_is_healthy; then
        echo "[DropSort] Dependency verification failed. See $LOG_FILE for details."
        exit 1
    fi
    touch "$PROJECT_DIR/.venv/.consent_accepted" 2>/dev/null || true
    echo "[DropSort] Environment ready!"
fi

if [ "$SETUP_ONLY" -eq 1 ]; then
    exit 0
fi

export PYTHONPATH="$PROJECT_DIR"
export PYTHONUNBUFFERED=1

nohup "$PROJECT_DIR/.venv/bin/python3" -m dropsort >/tmp/dropsort.log 2>&1 &
APP_PID=$!

sleep 1.5
if kill -0 "$APP_PID" 2>/dev/null; then
    echo "DropSort launched! You can close this window."
    exit 0
fi

if wait "$APP_PID" 2>/dev/null; then
    echo "DropSort is already running (brought existing window to front)."
    exit 0
fi

echo ""
echo "[DropSort] DropSort exited unexpectedly. Error log (/tmp/dropsort.log):"
echo "------------------------------------------------------------------------"
cat /tmp/dropsort.log 2>/dev/null || true
exit 1
