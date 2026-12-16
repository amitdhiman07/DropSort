"""Cross-platform background filesystem watcher for Downloads."""

from __future__ import annotations

import os
import queue
import sys
import threading
import time
from pathlib import Path
from typing import Callable, Dict, Optional, Set

from watchdog.events import FileSystemEvent, FileSystemEventHandler
from watchdog.observers import Observer

from dropsort.organizer import Organizer
from dropsort.storage import MoveRecord


class _DownloadsEventHandler(FileSystemEventHandler):
    """Forwards new, modified, or renamed top-level files to the debounce queue."""

    def __init__(
        self,
        watch_dirs: list[Path],
        ignore_extensions: list[str],
        enqueue_fn: Callable[[Path], None],
    ) -> None:
        super().__init__()
        self.watch_dirs = set()
        for d in watch_dirs:
            if d.exists():
                self.watch_dirs.add(d)
                try:
                    self.watch_dirs.add(d.resolve())
                except OSError:
                    pass
        self._ignore_exts = {ext.lower() for ext in ignore_extensions}
        self.enqueue_fn = enqueue_fn

    def _maybe_enqueue(self, raw_path: str) -> None:
        if not raw_path:
            return
        path = Path(raw_path)
        name_low = path.name.lower()
        if name_low.startswith(".") or path.suffix.lower() in self._ignore_exts:
            return
        if path.is_symlink():
            return  # e.g. the link DropSort leaves behind for the browser
        try:
            parent_ok = path.parent in self.watch_dirs or path.parent.resolve() in self.watch_dirs
        except OSError:
            return
        if not parent_ok:
            return
        self.enqueue_fn(path)

    def on_created(self, event: FileSystemEvent) -> None:
        if not event.is_directory:
            self._maybe_enqueue(event.src_path)

    def on_modified(self, event: FileSystemEvent) -> None:
        if not event.is_directory:
            self._maybe_enqueue(event.src_path)

    def on_moved(self, event: FileSystemEvent) -> None:
        # Browsers download to .crdownload/.part and rename on completion
        if not event.is_directory and hasattr(event, "dest_path"):
            self._maybe_enqueue(event.dest_path)


def file_arrival_time(path: Path) -> float:
    """When a file appeared in its folder, as well as the OS can tell.

    macOS and Windows keep a creation time that a download or copy sets, but a plain
    move (for example DropSort putting a file back) does not change. Linux usually has
    no creation time, so the last-modified time stands in.
    """
    st = path.stat()
    birth = getattr(st, "st_birthtime", None)
    if birth:
        return float(birth)
    if sys.platform.startswith("win"):
        return float(st.st_ctime)
    return float(st.st_mtime)


class DownloadsWatcher:
    """Manages a watchdog Observer and background worker queue."""

    def __init__(
        self,
        organizer: Organizer,
        on_organized: Optional[Callable[[MoveRecord], None]] = None,
        on_error: Optional[Callable[[str], None]] = None,
        on_stage: Optional[Callable[[str, str], None]] = None,
        on_review_needed: Optional[Callable[[Path, str], None]] = None,
    ) -> None:
        self.organizer = organizer
        self.on_organized = on_organized
        self.on_error = on_error
        self.on_stage = on_stage
        self.on_review_needed = on_review_needed

        self._queue: queue.Queue[Optional[Path]] = queue.Queue()
        self._pending: Set[str] = set()
        self._suppressed_until: Dict[str, float] = {}
        self._retry_counts: Dict[str, int] = {}
        self._pending_lock = threading.Lock()
        self._observer: Optional[Observer] = None
        self._worker: Optional[threading.Thread] = None
        self._running = False

    @property
    def is_running(self) -> bool:
        return self._running

    def suppress_path(self, path: Path, seconds: float = 8.0) -> None:
        """Temporarily ignore watcher events for a path (e.g. just restored via Undo)."""
        expiry = time.monotonic() + max(1.0, seconds)
        with self._pending_lock:
            self._suppressed_until[str(path)] = expiry
            try:
                self._suppressed_until[str(path.resolve())] = expiry
            except OSError:
                pass

    def _enqueue(self, path: Path) -> None:
        if not self._running:
            return  # paused: late filesystem events must not queue work
        key = str(path)
        now = time.monotonic()
        with self._pending_lock:
            expiry = self._suppressed_until.get(key)
            if expiry is None:
                try:
                    expiry = self._suppressed_until.get(str(path.resolve()))
                except OSError:
                    expiry = None
            if expiry is not None:
                if now < expiry:
                    return
                self._suppressed_until.pop(key, None)
            if key in self._pending:
                return
            self._pending.add(key)
        self._queue.put(path)

    def _worker_loop(self, work: "Optional[queue.Queue[Optional[Path]]]" = None) -> None:
        # ``work`` is this run's own queue: after a stop, nothing left in it is processed,
        # and a later start() gets a fresh one.
        if work is None:
            work = self._queue
        while self._running:
            item = work.get()
            if item is None:
                break

            try:
                # Brief initial pause for OS/browser rename flush
                time.sleep(0.25)
                if not self._running:
                    continue  # paused while this file was waiting
                outcome: Dict[str, str] = {}
                record = self.organizer.organize_file(
                    item,
                    check_stability=True,
                    stage_cb=self.on_stage,
                    outcome=outcome,
                    should_continue=lambda: self._running,
                    respect_mode=True,
                )
                key = str(item)
                if record:
                    self._retry_counts.pop(key, None)
                    if self.on_organized:
                        self.on_organized(record)
                elif outcome.get("status") == "review_required":
                    self._retry_counts.pop(key, None)
                    if self.on_review_needed:
                        self.on_review_needed(item, "Needs Review")
                elif self._running and outcome.get("status") == "unstable" and item.exists():
                    # Browser/OS is still writing/flushing; schedule a bounded retry.
                    # Intentional skips (duplicates, ignored, unmatched) are never retried.
                    attempts = self._retry_counts.get(key, 0)
                    if attempts < 12:
                        self._retry_counts[key] = attempts + 1
                        t = threading.Timer(1.5, lambda p=item: self._running and self._enqueue(p))
                        t.daemon = True
                        t.start()
                    else:
                        self._retry_counts.pop(key, None)
                else:
                    self._retry_counts.pop(key, None)
            except Exception as exc:
                self._retry_counts.pop(str(item), None)
                if self.on_error:
                    self.on_error(str(exc))
            finally:
                with self._pending_lock:
                    self._pending.discard(str(item))
                work.task_done()

    def catch_up(self, since: float) -> int:
        """Queue files that arrived in the watched folders at or after ``since`` (while
        auto-sort was off). Files that were already there are left alone. Returns how many
        were queued; they go through the same checks as a live download."""
        if not self._running:
            return 0
        queued = 0
        for wd in self.organizer.watch_dirs:
            try:
                entries = list(os.scandir(wd))
            except OSError:
                continue
            for entry in entries:
                if entry.name.startswith(".") or not entry.is_file(follow_symlinks=False):
                    continue
                path = Path(entry.path)
                try:
                    if file_arrival_time(path) < since - 1.0:
                        continue
                except OSError:
                    continue
                self._enqueue(path)
                queued += 1
        return queued

    def start(self) -> None:
        if self._running:
            return
        watch_dirs = self.organizer.watch_dirs
        for wd in watch_dirs:
            wd.mkdir(parents=True, exist_ok=True)

        with self._pending_lock:
            self._queue = queue.Queue()
            self._pending.clear()
            self._retry_counts.clear()
        self._running = True
        self._worker = threading.Thread(
            target=self._worker_loop, args=(self._queue,), daemon=True, name="dropsort-worker"
        )
        self._worker.start()

        handler = _DownloadsEventHandler(
            watch_dirs,
            self.organizer.config.ignore_extensions,
            self._enqueue,
        )
        observer = Observer()
        for wd in watch_dirs:
            observer.schedule(handler, str(wd), recursive=False)
        observer.start()
        self._observer = observer

    def stop(self) -> None:
        if not self._running:
            return
        self._running = False
        self._queue.put(None)
        if self._observer:
            self._observer.stop()
            self._observer.join(timeout=3.0)
            self._observer = None
        if self._worker:
            self._worker.join(timeout=3.0)
            self._worker = None

    def restart(self) -> None:
        self.stop()
        self.start()
