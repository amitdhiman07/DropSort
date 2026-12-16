"""Keep the browser's download list working after DropSort sorts a file.

Browsers remember the exact path they saved each download to. Once DropSort moves the
file, "Open" and "Show in folder" in Chrome, Safari, Edge or Firefox point at nothing.

So after sorting a fresh download, DropSort leaves a small link at the old path that
points to the file's new home. On macOS the link is hidden, so Downloads still looks
tidy, while the browser can still open the file. Links are removed when they expire,
and straight away when the file is restored, moved again, renamed or trashed (they are
re-pointed instead of removed when the file is moved or renamed).

Only links DropSort made itself are ever touched: each one is recorded in a small
registry, and is removed only while it is still a symlink to the recorded target.
Regular files are never deleted here.
"""

from __future__ import annotations

import json
import os
import stat
import sys
import threading
import time
from pathlib import Path
from typing import Dict, List, Optional


def _hide(link: Path) -> None:
    """Hide the link in Finder (macOS). Elsewhere it stays visible; that's harmless."""
    if sys.platform == "darwin" and hasattr(os, "lchflags"):
        try:
            os.lchflags(str(link), stat.UF_HIDDEN)
        except OSError:
            pass


def _same(a: str, b: str) -> bool:
    return os.path.normcase(os.path.abspath(a)) == os.path.normcase(os.path.abspath(b))


class BrowserLinks:
    """Registry of the links DropSort created, keyed by link path."""

    def __init__(self, registry_path: Path) -> None:
        self.registry_path = Path(registry_path)
        self._lock = threading.RLock()
        self._entries: Dict[str, Dict[str, object]] = {}
        self._load()

    # ------------------------------------------------------------------ persistence
    def _load(self) -> None:
        try:
            data = json.loads(self.registry_path.read_text(encoding="utf-8"))
            if isinstance(data, dict):
                self._entries = {
                    str(k): v for k, v in data.items()
                    if isinstance(v, dict) and isinstance(v.get("target"), str)
                }
        except (OSError, ValueError):
            self._entries = {}

    def _save(self) -> None:
        try:
            self.registry_path.parent.mkdir(parents=True, exist_ok=True)
            # Small file; a damaged copy just loads as empty (links then expire as unknown)
            self.registry_path.write_text(json.dumps(self._entries, indent=1), encoding="utf-8")
        except OSError:
            pass

    # ------------------------------------------------------------------ queries
    def owns(self, link: Path) -> bool:
        """True if ``link`` is a link DropSort made and it still points where we left it."""
        with self._lock:
            entry = self._entries.get(str(link))
            if not entry:
                return False
            try:
                return link.is_symlink() and _same(os.readlink(str(link)), str(entry["target"]))
            except OSError:
                return False

    def links(self) -> List[Path]:
        with self._lock:
            return [Path(k) for k in self._entries]

    # ------------------------------------------------------------------ changes
    def create(self, link: Path, target: Path) -> bool:
        """Leave a link at ``link`` (the old path) pointing to ``target`` (the new one)."""
        with self._lock:
            if link.exists() or link.is_symlink():
                return False  # something new already took the name; never overwrite
            try:
                os.symlink(str(target), str(link))
            except (OSError, NotImplementedError):
                return False  # e.g. Windows without symlink permission
            _hide(link)
            self._entries[str(link)] = {"target": str(target), "created": time.time()}
            self._save()
            return True

    def remove(self, link: Path) -> bool:
        """Remove one of our links (only if it is still ours)."""
        with self._lock:
            removed = False
            if self.owns(link):
                try:
                    os.unlink(str(link))
                    removed = True
                except OSError:
                    return False
            if self._entries.pop(str(link), None) is not None:
                self._save()
            return removed

    def _links_to(self, target: Path) -> List[Path]:
        return [Path(k) for k, v in self._entries.items() if _same(str(v["target"]), str(target))]

    def remove_for_target(self, target: Path) -> int:
        """Remove every link pointing at ``target`` (file restored or trashed)."""
        with self._lock:
            return sum(1 for link in self._links_to(target) if self.remove(link))

    def retarget(self, old_target: Path, new_target: Path) -> int:
        """Point links at a file's new path after it was moved again or renamed."""
        with self._lock:
            changed = 0
            for link in self._links_to(old_target):
                if not self.owns(link):
                    self._entries.pop(str(link), None)
                    continue
                created = self._entries[str(link)].get("created", time.time())
                try:
                    os.unlink(str(link))
                    os.symlink(str(new_target), str(link))
                except OSError:
                    self._entries.pop(str(link), None)
                    continue
                _hide(link)
                self._entries[str(link)] = {"target": str(new_target), "created": created}
                changed += 1
            self._save()
            return changed

    def prune(self, max_age_seconds: float, now: Optional[float] = None) -> int:
        """Remove links older than ``max_age_seconds`` and links whose file is gone.

        ``max_age_seconds <= 0`` removes all of them (feature turned off).
        """
        now = time.time() if now is None else now
        with self._lock:
            removed = 0
            for key, entry in list(self._entries.items()):
                link = Path(key)
                expired = max_age_seconds <= 0 or now - float(entry.get("created", 0)) >= max_age_seconds
                broken = not Path(str(entry["target"])).exists()
                if not self.owns(link):
                    self._entries.pop(key, None)  # user removed or replaced it
                elif expired or broken:
                    if self.remove(link):
                        removed += 1
            self._save()
            return removed
