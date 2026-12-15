"""Safe file organization, dry-run planning, lock retries, deduplication, and single/batch undo."""

from __future__ import annotations

import errno
import hashlib
import os
import re
import shutil
import time
import uuid
from dataclasses import dataclass
from pathlib import Path
from typing import Callable, Dict, List, Optional, Tuple, TypeVar

from dropsort.ai_sorter import (
    _SKIP_DIR_NAMES,
    classify_with_ollama_structured,
    discover_existing_folders,
    extract_file_ai_context,
    propose_folder_taxonomy_with_ollama,
)
from dropsort.classifier import ClassificationResult, _combine_content_signals, classify_file, is_ignorable_file
from dropsort.config import DropSortConfig
from dropsort.platform_utils import get_download_origin_domains, move_to_trash
from dropsort.storage import HistoryStore, MoveRecord

_T = TypeVar("_T")


@dataclass
class MovePlan:
    """Preview of a planned file move without touching disk."""

    source_path: Path
    dest_path: Path
    classification: ClassificationResult
    file_size: int
    mtime: float
    is_exact_duplicate: bool = False


@dataclass
class DuplicateCluster:
    """Group of live duplicate organized files sharing an identical SHA-256 hash."""

    file_hash: str
    keep_record: MoveRecord
    redundant_records: List[MoveRecord]
    reclaim_bytes: int


def retry_on_file_lock(
    fn: Callable[[], _T],
    max_attempts: int = 4,
    base_delay: float = 0.12,
) -> _T:
    """Retry transient file-lock errors (PermissionError / BlockingIOError / OSError) with backoff."""
    delay = base_delay
    last_exc: Optional[Exception] = None
    for attempt in range(max_attempts):
        try:
            return fn()
        except FileNotFoundError:
            raise
        except (PermissionError, BlockingIOError, OSError) as exc:
            last_exc = exc
            if attempt + 1 >= max_attempts:
                break
            time.sleep(delay)
            delay *= 2.0
    assert last_exc is not None
    raise last_exc


def compute_sha256(path: Path) -> str:
    """Compute SHA-256 hash of a file in streaming chunks."""
    digest = hashlib.sha256()
    with path.open("rb") as fh:
        while True:
            chunk = fh.read(65536)
            if not chunk:
                break
            digest.update(chunk)
    return digest.hexdigest()


def unique_destination_path(dest_dir: Path, filename: str) -> Path:
    """Return a non-colliding file path inside dest_dir."""
    candidate = dest_dir / filename
    if not candidate.exists():
        return candidate

    stem = Path(filename).stem
    suffix = Path(filename).suffix
    counter = 2
    while True:
        alt = dest_dir / f"{stem} ({counter}){suffix}"
        if not alt.exists():
            return alt
        counter += 1


def safe_move_into(src: Path, dest_dir: Path, filename: str) -> Path:
    """Move src into dest_dir under a collision-free name without ever overwriting a file.

    The destination name is reserved atomically with O_CREAT|O_EXCL before the move, so a
    concurrent move (watcher + batch, or two batches) can never land on the same path.
    """
    dest_dir.mkdir(parents=True, exist_ok=True)
    for _ in range(10000):
        candidate = unique_destination_path(dest_dir, filename)
        try:
            fd = os.open(str(candidate), os.O_CREAT | os.O_EXCL | os.O_WRONLY, 0o600)
        except FileExistsError:
            continue  # Lost the race for this name; pick the next free one
        os.close(fd)
        try:
            try:
                os.replace(str(src), str(candidate))
            except OSError as exc:
                if exc.errno != errno.EXDEV:
                    raise
                # Different volume: copy onto our reserved placeholder, then remove source
                shutil.copy2(str(src), str(candidate))
                os.unlink(str(src))
        except BaseException:
            # Only drop the placeholder if the source was not moved
            if src.exists() or src.is_symlink():
                try:
                    os.unlink(str(candidate))
                except OSError:
                    pass
            raise
        return candidate
    raise FileExistsError(f"No free destination name for {filename} in {dest_dir}")


def wait_for_file_stability(path: Path, wait_seconds: float) -> bool:
    """Verify a file is readable and no longer actively changing across consecutive checks."""
    if wait_seconds <= 0:
        return path.exists()
    try:
        interval = max(0.05, wait_seconds / 2.0)
        st1 = path.stat()
        time.sleep(interval)
        if not path.exists():
            return False
        st2 = path.stat()
        if (st1.st_size, st1.st_mtime_ns) != (st2.st_size, st2.st_mtime_ns):
            time.sleep(interval)
            if not path.exists():
                return False
            st3 = path.stat()
            if (st2.st_size, st2.st_mtime_ns) != (st3.st_size, st3.st_mtime_ns):
                return False

        # Verify file is not exclusively locked for reading
        with path.open("rb") as fh:
            fh.read(1)
        return True
    except OSError:
        return False


_JUNK_FILES = {".DS_Store", "Thumbs.db", "desktop.ini"}


def _remove_empty_dirs(dirs, stop_at: Path) -> int:
    """Remove each directory (and then its parents) that is empty apart from OS junk files,
    never touching ``stop_at`` itself or anything outside it. Returns how many were removed."""
    stop = Path(stop_at).expanduser()
    removed = 0
    # Deepest first, so a parent is checked after its children are gone.
    for d in sorted({Path(x) for x in dirs}, key=lambda p: len(p.parts), reverse=True):
        cur = d
        while cur != stop and stop in cur.parents:
            try:
                entries = list(cur.iterdir())
            except OSError:
                break
            if any(e.name not in _JUNK_FILES for e in entries):
                break
            try:
                for e in entries:
                    e.unlink()
                cur.rmdir()
                removed += 1
            except OSError:
                break
            cur = cur.parent
    return removed


class Organizer:
    """Coordinates classification, safe file moves, lock retries, dry runs, and single/batch undo."""

    def __init__(self, config: DropSortConfig, store: HistoryStore) -> None:
        self.config = config
        self.store = store
        self.last_errors: List[str] = []

    @property
    def watch_dir(self) -> Path:
        return Path(self.config.watch_dir).expanduser()

    @property
    def watch_dirs(self) -> List[Path]:
        dirs = self.config.watch_dirs or [self.config.watch_dir]
        unique: List[Path] = []
        seen = set()
        for raw in dirs:
            p = Path(raw).expanduser()
            key = str(p)
            if key not in seen:
                seen.add(key)
                unique.append(p)
        return unique

    def plan_file(
        self,
        path: Path,
        target_root: Optional[Path] = None,
        existing_folders: Optional[List[str]] = None,
    ) -> Optional[MovePlan]:
        """Compute where a file would move without changing the filesystem."""
        if is_ignorable_file(path, self.config):
            return None

        matched_root: Optional[Path] = target_root
        if matched_root is None:
            try:
                parent_resolved = path.parent.resolve()
                for root in self.watch_dirs:
                    if root.exists() and parent_resolved == root.resolve():
                        matched_root = root
                        break
            except OSError:
                return None
        if matched_root is None:
            return None

        folders_hint = existing_folders
        if folders_hint is None and self.config.ai_smart_nesting:
            folders_hint = discover_existing_folders(matched_root, max_depth=self.config.ai_max_depth)

        classification = classify_file(
            path,
            self.config,
            existing_folders=folders_hint,
            store=self.store,
        )
        if not classification:
            return None

        dest_dir = matched_root / classification.relative_folder
        target_name = classification.suggested_name or path.name
        raw_target = dest_dir / target_name
        is_dup = False
        if raw_target.exists() and self.config.duplicate_policy == "skip_exact":
            try:
                if compute_sha256(path) == compute_sha256(raw_target):
                    is_dup = True
            except OSError:
                pass

        dest_path = raw_target if is_dup else unique_destination_path(dest_dir, target_name)
        try:
            stat = path.stat()
            file_size = stat.st_size
            mtime = stat.st_mtime
        except OSError:
            file_size = 0
            mtime = 0.0

        return MovePlan(
            source_path=path,
            dest_path=dest_path,
            classification=classification,
            file_size=file_size,
            mtime=mtime,
            is_exact_duplicate=is_dup,
        )

    def scan_plans(
        self,
        progress_cb: Optional[Callable[[int, int, str], None]] = None,
    ) -> List[MovePlan]:
        """Scan all configured watch_dirs and return plans sorted newest modified first."""
        entries: List[Tuple[Path, Path]] = []
        folder_hints: Dict[str, List[str]] = {}
        for root in self.watch_dirs:
            if root.exists():
                if self.config.ai_smart_nesting:
                    folder_hints[str(root)] = discover_existing_folders(
                        root, max_depth=self.config.ai_max_depth
                    )
                for e in root.iterdir():
                    if not e.is_dir():
                        entries.append((e, root))
        if not entries:
            return []

        total = len(entries)
        plans: List[MovePlan] = []
        for idx, (entry, root) in enumerate(entries, start=1):
            if progress_cb:
                progress_cb(idx, total, entry.name)
            plan = self.plan_file(
                entry,
                target_root=root,
                existing_folders=folder_hints.get(str(root)),
            )
            if plan:
                plans.append(plan)

        plans.sort(key=lambda p: p.mtime, reverse=True)
        return plans

    def plan_ai_folder_reorganization(
        self,
        folder: Path,
        progress_cb: Optional[Callable[[int, int, str], None]] = None,
        max_files: int = 120,
    ) -> List[MovePlan]:
        """Recursively analyze a cluttered folder with local Ollama and propose nested MovePlans."""
        target = Path(folder).expanduser()
        if not target.exists() or not target.is_dir():
            return []

        files: List[Path] = []
        for item in sorted(target.rglob("*"), key=lambda p: p.name.lower()):
            if any(
                part.startswith(".") or part.lower() in _SKIP_DIR_NAMES or part.lower().endswith(".app")
                for part in item.relative_to(target).parts[:-1]
            ):
                continue
            if item.is_file() and not is_ignorable_file(item, self.config):
                files.append(item)
                if len(files) >= max_files:
                    break

        if not files:
            return []

        existing_folders = discover_existing_folders(target, max_depth=self.config.ai_max_depth)
        contexts: Dict[Path, Tuple[str, str, List[str]]] = {}
        summaries: List[Dict[str, str]] = []
        total = len(files)

        for idx, fpath in enumerate(files, start=1):
            if progress_cb:
                progress_cb(idx, total * 2, f"Inspecting {fpath.name}")
            kind, excerpt = extract_file_ai_context(fpath, use_ocr=self.config.use_ocr_fallback)
            domains = get_download_origin_domains(fpath)
            contexts[fpath] = (kind, excerpt, domains)
            summaries.append(
                {
                    "name": fpath.name,
                    "kind": kind,
                    "domain": ", ".join(domains),
                    "excerpt": excerpt[:260],
                }
            )

        taxonomy = propose_folder_taxonomy_with_ollama(
            summaries,
            self.config,
            existing_folders=existing_folders,
        )

        plans: List[MovePlan] = []
        for idx, fpath in enumerate(files, start=1):
            if progress_cb:
                progress_cb(total + idx, total * 2, f"Planning {fpath.name}")
            kind, excerpt, domains = contexts[fpath]
            decision, _ = classify_with_ollama_structured(
                path=fpath,
                config=self.config,
                existing_folders=taxonomy,
                domains=domains,
                context_override=(kind, excerpt),
                store=self.store,
            )
            classification: Optional[ClassificationResult] = None
            if decision is not None:
                classification = ClassificationResult(
                    category=decision.category,
                    subcategory=decision.subcategory,
                    relative_folder=Path(decision.relative_folder),
                    method="ollama-nested",
                    confidence=decision.confidence,
                    reason=decision.reason,
                    suggested_name=decision.suggested_name,
                    content_text=_combine_content_signals(excerpt, domains),
                )
            else:
                classification = classify_file(
                    fpath,
                    self.config,
                    existing_folders=taxonomy,
                    store=self.store,
                )

            if classification is None:
                continue

            dest_dir = target / classification.relative_folder
            target_name = classification.suggested_name or fpath.name
            try:
                if fpath.parent.resolve() == dest_dir.resolve() and target_name == fpath.name:
                    continue
            except OSError:
                pass

            dest_path = unique_destination_path(dest_dir, target_name)
            try:
                st = fpath.stat()
                fsize, fmtime = st.st_size, st.st_mtime
            except OSError:
                fsize, fmtime = 0, 0.0

            plans.append(
                MovePlan(
                    source_path=fpath,
                    dest_path=dest_path,
                    classification=classification,
                    file_size=fsize,
                    mtime=fmtime,
                    is_exact_duplicate=False,
                )
            )

        plans.sort(key=lambda p: p.mtime, reverse=True)
        return plans

    def execute_plan(
        self,
        plan: MovePlan,
        check_stability: bool = False,
        batch_id: str = "",
    ) -> Optional[MoveRecord]:
        """Execute a single MovePlan with file-lock retry and record it in HistoryStore."""
        src = plan.source_path
        if not src.exists():
            return None

        if check_stability and not wait_for_file_stability(src, self.config.stability_wait_seconds):
            return None

        if plan.is_exact_duplicate and self.config.duplicate_policy == "skip_exact":
            return None

        dest_dir = plan.dest_path.parent
        file_size = retry_on_file_lock(lambda: src.stat().st_size)
        file_hash = retry_on_file_lock(lambda: compute_sha256(src))

        final_dest = retry_on_file_lock(lambda: safe_move_into(src, dest_dir, plan.dest_path.name))

        return self.store.record_move(
            filename=final_dest.name,
            original_path=src,
            dest_path=final_dest,
            category=plan.classification.category,
            subcategory=plan.classification.subcategory,
            method=plan.classification.method,
            confidence=plan.classification.confidence,
            reason=plan.classification.reason,
            file_size=file_size,
            file_hash=file_hash,
            source_root=src.parent,
            batch_id=batch_id,
            content_text=plan.classification.content_text,
        )

    def organize_file(
        self,
        path: Path,
        check_stability: bool = True,
        stage_cb: Optional[Callable[[str, str], None]] = None,
        outcome: Optional[Dict[str, str]] = None,
        should_continue: Optional[Callable[[], bool]] = None,
    ) -> Optional[MoveRecord]:
        """Plan and execute organization for a single newly arrived file.

        If ``outcome`` is given, ``outcome["status"]`` is set to one of: ``ignored``,
        ``unstable`` (still being written; worth retrying), ``unplanned``, ``duplicate``,
        ``cancelled`` (``should_continue`` said stop, e.g. auto-sort was paused),
        ``missing`` or ``moved``.
        """
        def _status(value: str) -> None:
            if outcome is not None:
                outcome["status"] = value

        if is_ignorable_file(path, self.config):
            _status("ignored")
            return None
        if stage_cb:
            stage_cb("starting", path.name)
        if check_stability and not wait_for_file_stability(path, self.config.stability_wait_seconds):
            _status("unstable")
            if stage_cb:
                stage_cb("idle", path.name)
            return None
        if stage_cb:
            stage_cb("analyzing", path.name)
        plan = self.plan_file(path)
        if not plan or (plan.is_exact_duplicate and self.config.duplicate_policy == "skip_exact"):
            _status("duplicate" if plan else "unplanned")
            if stage_cb:
                stage_cb("idle", path.name)
            return None
        dest = (
            f"{plan.classification.category} / {plan.classification.subcategory}"
            if plan.classification.subcategory
            else plan.classification.category
        )
        if should_continue is not None and not should_continue():
            # Paused while this file was being analysed: leave it where it is.
            _status("cancelled")
            if stage_cb:
                stage_cb("idle", path.name)
            return None
        if stage_cb:
            stage_cb("organizing", f"{path.name} → {dest}")
        rec = self.execute_plan(plan, check_stability=False)
        _status("moved" if rec else "missing")
        if stage_cb:
            if rec:
                stage_cb("cleaning", path.name)
            else:
                stage_cb("idle", path.name)
        return rec

    def organize_plans(
        self,
        plans: List[MovePlan],
        progress_cb: Optional[Callable[[int, int, str], None]] = None,
    ) -> List[MoveRecord]:
        """Organize a specific list of MovePlans as a single undoable batch."""
        self.last_errors = []
        if not plans:
            return []

        batch_id = uuid.uuid4().hex[:12]
        total = len(plans)
        records: List[MoveRecord] = []
        for idx, plan in enumerate(reversed(plans), start=1):
            if progress_cb:
                progress_cb(idx, total, plan.source_path.name)
            try:
                rec = self.execute_plan(plan, check_stability=False, batch_id=batch_id)
                if rec:
                    records.append(rec)
            except (FileNotFoundError, PermissionError, OSError) as exc:
                self.last_errors.append(f"{plan.source_path.name}: {exc}")
                continue
        return records

    def organize_all(
        self,
        progress_cb: Optional[Callable[[int, int, str], None]] = None,
    ) -> List[MoveRecord]:
        """Organize all eligible files currently in watch_dirs as a single undoable batch."""
        plans = self.scan_plans(progress_cb=progress_cb)
        return self.organize_plans(plans, progress_cb=progress_cb)

    def organize_dropped_paths(
        self,
        paths: List[Path],
        default_root: Optional[Path] = None,
        progress_cb: Optional[Callable[[int, int, str], None]] = None,
    ) -> List[MoveRecord]:
        """Classify and organize user-dropped files or folders as an undoable batch."""
        fallback_root = default_root or self.watch_dir
        candidates: List[Tuple[Path, Path]] = []
        seen: set[str] = set()

        for raw in paths:
            item = Path(raw).expanduser()
            if not item.exists():
                continue
            if item.is_dir():
                for child in item.iterdir():
                    if child.is_file() or child.is_symlink():
                        key = str(child.resolve()) if child.exists() else str(child)
                        if key not in seen:
                            seen.add(key)
                            candidates.append((child, item))
            else:
                # If file is inside a watched folder, keep its root; otherwise route into fallback_root
                root = None
                try:
                    parent_resolved = item.parent.resolve()
                    for watched in self.watch_dirs:
                        if watched.exists() and parent_resolved == watched.resolve():
                            root = watched
                            break
                except OSError:
                    root = None
                key = str(item)
                if key not in seen:
                    seen.add(key)
                    candidates.append((item, root or fallback_root))

        plans: List[MovePlan] = []
        total = len(candidates)
        for idx, (entry, dest_root) in enumerate(candidates, start=1):
            if progress_cb:
                progress_cb(idx, total, entry.name)
            plan = self.plan_file(entry, target_root=dest_root)
            if plan:
                plans.append(plan)

        return self.organize_plans(plans, progress_cb=progress_cb)

    def reclassify_move(
        self,
        record_id: int,
        new_category: str,
        new_subcategory: Optional[str] = None,
    ) -> Tuple[bool, str]:
        """Move an already-organized file to a user-corrected category/subfolder."""
        rec = self.store.get_record(record_id)
        if not rec or rec.undone:
            return False, "Move record is no longer active."

        src = Path(rec.dest_path)
        if not src.exists():
            return False, f"File no longer exists at {src}."

        root = Path(rec.source_root) if rec.source_root else Path(rec.original_path).parent
        rel = Path(new_category) / new_subcategory if new_subcategory else Path(new_category)
        dest_dir = root / rel

        try:
            final_dest = retry_on_file_lock(lambda: safe_move_into(src, dest_dir, src.name))
        except OSError as exc:
            return False, f"Could not move '{src.name}': {exc}"

        dest_label = f"{new_category} / {new_subcategory}" if new_subcategory else new_category
        self.store.update_record_destination(
            record_id=record_id,
            new_filename=final_dest.name,
            new_dest_path=final_dest,
            new_category=new_category,
            new_subcategory=new_subcategory,
            new_reason=f"Moved manually to {dest_label}",
        )
        return True, f"Moved '{final_dest.name}' to {dest_label}"

    def undo_move(self, record_id: int) -> Tuple[bool, str]:
        """Restore a previously moved file back to its original folder."""
        rec = self.store.get_record(record_id)
        if not rec:
            return False, "Move record not found."
        if rec.undone:
            return False, "This move was already undone."

        src = Path(rec.dest_path)
        if not src.exists():
            return False, f"File no longer exists at {src}."

        orig = Path(rec.original_path)
        try:
            restore_target = retry_on_file_lock(lambda: safe_move_into(src, orig.parent, orig.name))
        except OSError as exc:
            return False, f"Could not restore '{orig.name}': {exc}"
        self.store.mark_undone(record_id)
        return True, f"Restored '{restore_target.name}' to {restore_target.parent}"

    def undo_last(self) -> Tuple[bool, str]:
        """Undo the most recent non-undone move."""
        last = self.store.get_last_undoable()
        if not last:
            return False, "No recent moves to undo."
        return self.undo_move(last.id)

    def undo_batch(
        self,
        batch_id: str,
        progress_cb: Optional[Callable[[int, int, str], None]] = None,
    ) -> Tuple[int, int, str]:
        """Restore all files from a batch back to their original folders."""
        records = self.store.get_batch_records(batch_id)
        if not records:
            return 0, 0, "No pending files found in this batch."

        total = len(records)
        restored = 0
        failed = 0
        for idx, rec in enumerate(records, start=1):
            if progress_cb:
                progress_cb(idx, total, rec.filename)
            ok, _ = self.undo_move(rec.id)
            if ok:
                restored += 1
            else:
                failed += 1

        if failed == 0:
            return restored, 0, f"Restored all {restored} file(s) from the last batch."
        return restored, failed, f"Restored {restored} file(s); {failed} could not be restored."

    def reset_folder(
        self,
        folder: Path,
        progress_cb: Optional[Callable[[int, int, str], None]] = None,
    ) -> Tuple[int, int, str]:
        """Put every file DropSort moved in ``folder`` back where it started, newest move
        first, then remove the sorting subfolders that are left empty.

        Files the user has since deleted or moved elsewhere can't be restored and are
        counted as failed; nothing else is touched.
        """
        folder = Path(folder).expanduser()
        records = self.store.get_undoable_records_under(folder)
        if not records:
            return 0, 0, f"DropSort hasn't moved any files in {folder.name or folder}."
        total = len(records)
        restored = failed = 0
        emptied: set = set()
        for idx, rec in enumerate(records, start=1):
            if progress_cb:
                progress_cb(idx, total, rec.filename)
            dest_parent = Path(rec.dest_path).parent
            ok, _ = self.undo_move(rec.id)
            if ok:
                restored += 1
                emptied.add(dest_parent)
            else:
                failed += 1
        removed = _remove_empty_dirs(emptied, stop_at=folder)
        name = folder.name or str(folder)
        msg = f"{name} is back to how it was: restored {restored} file(s)"
        if removed:
            msg += f" and removed {removed} empty folder(s)"
        msg += "."
        if failed:
            msg += f" {failed} file(s) couldn't be restored because they were moved or deleted since."
        return restored, failed, msg

    def undo_last_batch(
        self,
        progress_cb: Optional[Callable[[int, int, str], None]] = None,
    ) -> Tuple[int, int, str]:
        """Undo the most recent batch organization run."""
        batch_id, _ = self.store.get_last_undoable_batch()
        if not batch_id:
            return 0, 0, "No recent batch to undo."
        return self.undo_batch(batch_id, progress_cb=progress_cb)

    def find_old_installers(self, max_age_days: int = 30) -> List[Path]:
        """Return candidate installer files in 'Tools & Installers' older than max_age_days (read-only)."""
        cutoff = time.time() - (max(1, max_age_days) * 86400)
        candidates: List[Path] = []
        for root in self.watch_dirs:
            tools_dir = root / "Tools & Installers"
            if not tools_dir.exists() or not tools_dir.is_dir():
                continue
            for item in sorted(tools_dir.iterdir()):
                if not item.is_file() or item.name.startswith("."):
                    continue
                try:
                    if item.stat().st_mtime < cutoff:
                        candidates.append(item)
                except OSError:
                    pass
        return candidates

    def cleanup_old_installers(
        self,
        max_age_days: int = 30,
        paths: Optional[List[Path]] = None,
    ) -> Tuple[int, List[str]]:
        """Move approved old installers in 'Tools & Installers' to OS Trash (never permanent delete)."""
        targets = list(paths) if paths is not None else self.find_old_installers(max_age_days=max_age_days)
        trashed = 0
        errors: List[str] = []
        for item in targets:
            ok, msg = move_to_trash(item)
            if ok:
                trashed += 1
            else:
                errors.append(msg)
        return trashed, errors

    def trash_organized_record(self, record_id: int) -> Tuple[bool, str]:
        """Move an organized file to OS Trash (recoverable) and mark record restored/archived."""
        rec = self.store.get_record(record_id)
        if not rec:
            return False, "Record not found."
        target = Path(rec.dest_path)
        if not target.exists():
            return False, f"File no longer exists at {target}."
        ok, msg = move_to_trash(target)
        if ok:
            self.store.mark_undone(record_id)
        return ok, msg

    def find_duplicate_clusters(self, source_root: str = "") -> List[DuplicateCluster]:
        """Inspect organized files on disk sharing identical SHA-256 hashes (read-only)."""
        clusters: List[DuplicateCluster] = []
        numbered_re = re.compile(r" \(\d+\)\.[^.]+$")
        for group in self.store.get_duplicate_groups(source_root=source_root):
            live = [rec for rec in group if Path(rec.dest_path).exists()]
            if len(live) < 2:
                continue
            # Prefer clean original filename over 'file (2).ext', then newest record
            sorted_live = sorted(
                live,
                key=lambda r: (bool(numbered_re.search(r.filename)), -r.id),
            )
            keep = sorted_live[0]
            redundant = sorted_live[1:]
            reclaim = sum(max(0, r.file_size) for r in redundant)
            clusters.append(
                DuplicateCluster(
                    file_hash=keep.file_hash,
                    keep_record=keep,
                    redundant_records=redundant,
                    reclaim_bytes=reclaim,
                )
            )
        clusters.sort(key=lambda c: c.reclaim_bytes, reverse=True)
        return clusters

    def trash_duplicate_records(self, records: List[MoveRecord]) -> Tuple[int, List[str]]:
        """Safely move user-approved redundant duplicate copies to OS Trash (never permanent delete)."""
        trashed = 0
        errors: List[str] = []
        for rec in records:
            target = Path(rec.dest_path)
            if not target.exists():
                self.store.mark_undone(rec.id)
                continue
            ok, msg = move_to_trash(target)
            if ok:
                self.store.mark_undone(rec.id)
                trashed += 1
            else:
                errors.append(msg)
        return trashed, errors
