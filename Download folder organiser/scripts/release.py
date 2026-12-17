#!/usr/bin/env python3
"""Ship a DropSort update to every user with one command.

    python3 scripts/release.py 0.2.0 "Smarter PDF sorting and faster startup"

What it does:
  1. Checks you're on main, everything is committed, and 0.2.0 is newer than now.
  2. Runs the test suite (skip with --skip-tests).
  3. Sets the version in dropsort/__init__.py and pyproject.toml, and commits.
  4. Creates the tag v0.2.0 with your message, and pushes main and the tag.

GitHub then runs .github/workflows/release.yml: tests again, builds the update package
with its checksum, and publishes the Release. Within 6 hours (or at next launch)
every user gets a "DropSort update ready" pop-up showing your message.

Use --dry-run to see what would happen without changing anything.
"""

from __future__ import annotations

import argparse
import os
import re
import subprocess
import sys
import tempfile
from pathlib import Path

APP_DIR = Path(__file__).resolve().parent.parent
INIT_FILE = APP_DIR / "dropsort" / "__init__.py"
PYPROJECT = APP_DIR / "pyproject.toml"
VERSION_RE = re.compile(r"^\d+\.\d+\.\d+$")


def run(*cmd: str, check: bool = True, capture: bool = True) -> str:
    res = subprocess.run(cmd, cwd=APP_DIR, text=True, capture_output=capture)
    if check and res.returncode != 0:
        msg = (res.stderr or res.stdout or "").strip() if capture else ""
        sys.exit(f"✗ {' '.join(cmd)} failed{': ' + msg if msg else ''}")
    return (res.stdout or "").strip() if capture else ""


def as_tuple(v: str) -> tuple:
    return tuple(int(x) for x in v.split("."))


def current_version() -> str:
    m = re.search(r'__version__ = "([^"]+)"', INIT_FILE.read_text(encoding="utf-8"))
    if not m:
        sys.exit("✗ Couldn't find __version__ in dropsort/__init__.py")
    return m.group(1)


def main() -> None:
    ap = argparse.ArgumentParser(description="Publish a DropSort update to all users.")
    ap.add_argument("version", help="new version, e.g. 0.2.0")
    ap.add_argument("notes", help="one line users see in the update pop-up")
    ap.add_argument("--skip-tests", action="store_true", help="don't run the test suite first")
    ap.add_argument("--dry-run", action="store_true", help="check everything, change nothing")
    args = ap.parse_args()

    version = args.version.lstrip("vV")
    tag = f"v{version}"
    notes = args.notes.strip()
    if not VERSION_RE.match(version):
        sys.exit("✗ Version must look like 1.2.3")
    if not notes:
        sys.exit("✗ Release notes can't be empty: users see them in the update pop-up")

    old = current_version()
    if as_tuple(version) <= as_tuple(old):
        sys.exit(f"✗ {version} must be newer than the current version {old}")

    branch = run("git", "rev-parse", "--abbrev-ref", "HEAD")
    if branch != "main":
        sys.exit(f"✗ Switch to main first (you're on {branch})")
    if run("git", "status", "--porcelain"):
        sys.exit("✗ Commit or stash your changes first; a release ships exactly what's committed")
    if run("git", "tag", "--list", tag):
        sys.exit(f"✗ Tag {tag} already exists")
    run("git", "fetch", "--quiet", "origin", "main")
    if run("git", "rev-list", "--count", "HEAD..origin/main") != "0":
        sys.exit("✗ origin/main has commits you don't have; run git pull first")

    print(f"Releasing DropSort {old} → {version}")
    print(f"  Users will see: “{notes}”")

    if not args.skip_tests:
        print("• Running tests…", flush=True)
        venv_py = APP_DIR / ".venv" / ("Scripts/python.exe" if os.name == "nt" else "bin/python")
        py = str(venv_py) if venv_py.exists() else sys.executable
        with tempfile.TemporaryDirectory(prefix="dropsort-release-home-") as test_home:
            env = dict(
                os.environ,
                QT_QPA_PLATFORM="offscreen",
                PYTHONUNBUFFERED="1",
                HOME=test_home,
                USERPROFILE=test_home,
                APPDATA=test_home,
                LOCALAPPDATA=test_home,
            )
            rc = subprocess.run([py, "-m", "pytest", "-q", "-p", "no:cacheprovider"], cwd=APP_DIR, env=env).returncode
        if rc:
            sys.exit("✗ Tests failed; nothing was released")

    if args.dry_run:
        print("✓ Dry run passed. Run again without --dry-run to release.")
        return

    print("• Setting version…")
    INIT_FILE.write_text(
        re.sub(r'__version__ = "[^"]+"', f'__version__ = "{version}"', INIT_FILE.read_text(encoding="utf-8")),
        encoding="utf-8",
    )
    PYPROJECT.write_text(
        re.sub(r'(?m)^version = "[^"]+"', f'version = "{version}"', PYPROJECT.read_text(encoding="utf-8"), count=1),
        encoding="utf-8",
    )
    run("git", "add", str(INIT_FILE), str(PYPROJECT))
    run("git", "commit", "-m", f"Release {tag}", "-m", notes)
    run("git", "tag", "-a", tag, "-m", notes)

    print("• Pushing to GitHub…")
    run("git", "push", "origin", "main", capture=False)
    run("git", "push", "origin", tag, capture=False)

    print(f"✓ {tag} pushed. GitHub is now testing and publishing it:")
    print("  https://github.com/amitdhiman07/DropSort/actions")
    print("  Users get the update pop-up once the Release appears (usually 2–3 minutes).")


if __name__ == "__main__":
    main()
