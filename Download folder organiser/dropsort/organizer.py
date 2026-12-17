"""Safe file organization, dry-run planning, lock retries, deduplication, and single/batch undo."""

from __future__ import annotations

import errno
import hashlib
import os
import re
import shutil
import threading
import time
import uuid
from dataclasses import dataclass, field
from pathlib import Path
from typing import Callable, Dict, List, Optional, Tuple, TypeVar

from dropsort.browser_links import BrowserLinks
from dropsort.ai_sorter import (
    _SKIP_DIR_NAMES,
    classify_batch_with_ollama_structured,
    classify_with_ollama_structured,
    discover_existing_folders,
    extract_file_ai_context,
    propose_folder_taxonomy_with_ollama,
)
from dropsort.classifier import (
    ClassificationResult,
    _combine_content_signals,
    classify_file,
    inspect_file_route,
    is_ignorable_file,
)
from dropsort.config import DropSortConfig
from dropsort.extension_registry import (
    RelatedGroupMatch,
    detect_related_groups,
    get_extension_registry,
)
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
    group_id: str = ""
    group_name: str = ""
    status: str = "ready"  # "ready" | "needs_review" | "conflict" | "duplicate" | "blocked"
    approved: bool = False
    plan_signature: str = ""
    conflict_existing_path: str = ""
    source_root: Optional[Path] = None
    ai_decision: str = ""


def compute_plan_signature(plan: MovePlan) -> str:
    """Fingerprint source file stats and target path to detect stale approvals."""
    payload = f"{plan.source_path}|{plan.mtime:.6f}|{plan.file_size}|{plan.dest_path}"
    return hashlib.sha256(payload.encode("utf-8")).hexdigest()[:16]


@dataclass
class ReviewItem:
    """Non-auto-sorted item held for safety, ambiguity, incomplete group, or disabled category."""

    source_path: Path
    action: str  # "review" | "protect" | "wait" | "disabled_category" | "unmatched"
    reason: str
    candidates: str = ""
    group_name: str = ""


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
                # Different volume: copy onto our reserved placeholder, verify before unlinking source
                src_size = src.stat().st_size
                shutil.copy2(str(src), str(candidate))
                if not candidate.exists() or candidate.stat().st_size != src_size:
                    raise OSError("Cross-drive copy verification failed; source preserved")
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


def _remove_created_empty_dirs(created_dirs: List[str]) -> int:
    """Remove only empty directories created by a specific batch, deepest to shallowest."""
    removed = 0
    unique_dirs = sorted({Path(d) for d in created_dirs if d}, key=lambda p: len(p.parts), reverse=True)
    for cur in unique_dirs:
        if not cur.exists() or not cur.is_dir():
            continue
        try:
            entries = list(cur.iterdir())
        except OSError:
            continue
        if any(e.name not in _JUNK_FILES for e in entries):
            continue
        try:
            for e in entries:
                e.unlink()
            cur.rmdir()
            removed += 1
        except OSError:
            continue
    return removed


class Organizer:
    """Coordinates classification, safe file moves, lock retries, dry runs, and single/batch undo."""

    def __init__(self, config: DropSortConfig, store: HistoryStore) -> None:
        self.config = config
        self.store = store
        self.last_errors: List[str] = []
        self.last_error_paths: List[Tuple[Path, str]] = []
        self.last_review_items: List[ReviewItem] = []
        self.last_batch_stats: Dict[str, int] = {"processed": 0, "organized": 0, "skipped": 0, "failed": 0}
        self._undo_lock = threading.Lock()
        self._active_undo_batches: set = set()
        self._active_undo_records: set = set()
        self.last_undo_summary: Dict[str, object] = {}
        db_path = getattr(store, "db_path", None)
        links_dir = Path(db_path).parent if db_path else Path.home()
        self.browser_links = BrowserLinks(links_dir / ".dropsort-browser-links.json")
        self._last_link_prune = 0.0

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

    def _is_internal_store_file(self, path: Path) -> bool:
        """Never move DropSort's own SQLite history database, WAL/SHM sidecars, or config."""
        try:
            cand = path.resolve()
            db_resolved = Path(self.store.db_path).resolve()
            if cand == db_resolved:
                return True
            for tail in ("-wal", "-shm", "-journal"):
                if cand == Path(f"{db_resolved}{tail}"):
                    return True
            if cand == self.config.config_path().resolve():
                return True
        except OSError:
            pass
        return False

    def plan_file(
        self,
        path: Path,
        target_root: Optional[Path] = None,
        existing_folders: Optional[List[str]] = None,
    ) -> Optional[MovePlan]:
        """Compute where a file would move without changing the filesystem."""
        if self._is_internal_store_file(path) or is_ignorable_file(path, self.config):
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
        has_name_conflict = raw_target.exists()
        if has_name_conflict and self.config.duplicate_policy == "skip_exact":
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

        auto_ok, _why = self.can_auto_organize(path, classification)
        if is_dup:
            status = "duplicate"
        elif has_name_conflict:
            status = "conflict"
        elif not auto_ok:
            status = "needs_review"
        else:
            status = "ready"

        plan = MovePlan(
            source_path=path,
            dest_path=dest_path,
            classification=classification,
            file_size=file_size,
            mtime=mtime,
            is_exact_duplicate=is_dup,
            status=status,
            approved=False,
            conflict_existing_path=str(raw_target) if has_name_conflict else "",
        )
        plan.plan_signature = compute_plan_signature(plan)
        return plan

    def _build_plan_for_classification(
        self,
        path: Path,
        matched_root: Path,
        classification: ClassificationResult,
        *,
        group_id: str = "",
        group_name: str = "",
    ) -> MovePlan:
        dest_dir = matched_root / classification.relative_folder
        target_name = classification.suggested_name or path.name
        raw_target = dest_dir / target_name
        is_dup = False
        has_name_conflict = raw_target.exists()
        if has_name_conflict and self.config.duplicate_policy == "skip_exact":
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

        auto_ok, _why = self.can_auto_organize(path, classification)
        if is_dup:
            status = "duplicate"
        elif has_name_conflict:
            status = "conflict"
        elif not auto_ok:
            status = "needs_review"
        else:
            status = "ready"

        plan = MovePlan(
            source_path=path,
            dest_path=dest_path,
            classification=classification,
            file_size=file_size,
            mtime=mtime,
            is_exact_duplicate=is_dup,
            group_id=group_id,
            group_name=group_name,
            status=status,
            approved=False,
            conflict_existing_path=str(raw_target) if has_name_conflict else "",
        )
        plan.plan_signature = compute_plan_signature(plan)
        return plan

    def _plan_related_group(
        self,
        grp: RelatedGroupMatch,
        matched_root: Path,
        folder_hints: Optional[List[str]] = None,
    ) -> List[MovePlan]:
        """Resolve a related-file group into coordinated MovePlans or record ReviewItem holds."""
        if grp.protected:
            self.last_review_items.append(
                ReviewItem(
                    source_path=grp.primary_path,
                    action="protect",
                    reason=grp.reason,
                    candidates=grp.category_name,
                    group_name=grp.group_name,
                )
            )
            return []
        if not grp.complete or grp.group_id == "GRP-009":
            self.last_review_items.append(
                ReviewItem(
                    source_path=grp.primary_path,
                    action="review",
                    reason=grp.reason,
                    candidates=grp.category_name,
                    group_name=grp.group_name,
                )
            )
            return []

        if self.config.use_extension_registry and not self.config.is_category_enabled(grp.category_id):
            self.last_review_items.append(
                ReviewItem(
                    source_path=grp.primary_path,
                    action="disabled_category",
                    reason=f"Group '{grp.group_name}' requires category '{grp.category_name}' enabled",
                    candidates=grp.category_name,
                    group_name=grp.group_name,
                )
            )
            return []

        # Sidecar groups (photo/video) adopt exact destination of their primary file
        if grp.group_id in ("GRP-006", "GRP-007"):
            primary_cls, hold_act, hold_rsn = inspect_file_route(
                grp.primary_path,
                self.config,
                existing_folders=folder_hints,
                store=self.store,
            )
            if primary_cls is None:
                self.last_review_items.append(
                    ReviewItem(
                        source_path=grp.primary_path,
                        action=hold_act or "review",
                        reason=hold_rsn or grp.reason,
                        candidates=grp.category_name,
                        group_name=grp.group_name,
                    )
                )
                return []
            plans: List[MovePlan] = []
            for member in grp.members:
                if not member.exists() or member.is_dir():
                    continue
                cls = primary_cls
                if member != grp.primary_path:
                    cls = ClassificationResult(
                        category=primary_cls.category,
                        subcategory=primary_cls.subcategory,
                        relative_folder=primary_cls.relative_folder,
                        method=f"group-{grp.group_id.lower()}",
                        confidence=primary_cls.confidence,
                        reason=f"{grp.group_name} with {grp.primary_path.name}",
                    )
                plans.append(
                    self._build_plan_for_classification(
                        member,
                        matched_root,
                        cls,
                        group_id=grp.group_id,
                        group_name=grp.group_name,
                    )
                )
            return plans

        # Multipart archives & GIS shapefiles move together into Category(/Subcategory)
        sub = grp.subcategory if self.config.nested_category_folders else None
        rel = Path(grp.category_name) / sub if sub else Path(grp.category_name)
        plans = []
        for member in grp.members:
            if not member.exists() or member.is_dir():
                continue
            cls = ClassificationResult(
                category=grp.category_name,
                subcategory=sub,
                relative_folder=rel,
                method=f"group-{grp.group_id.lower()}",
                confidence=0.95,
                reason=f"{grp.group_name} ({grp.primary_path.name})",
            )
            plans.append(
                self._build_plan_for_classification(
                    member,
                    matched_root,
                    cls,
                    group_id=grp.group_id,
                    group_name=grp.group_name,
                )
            )
        return plans

    def scan_plans(
        self,
        progress_cb: Optional[Callable[[int, int, str], None]] = None,
    ) -> List[MovePlan]:
        """Scan all configured watch_dirs and return plans sorted newest modified first."""
        self.last_review_items = []
        folder_hints: Dict[str, List[str]] = {}
        root_listings: List[Tuple[Path, List[Path], object]] = []
        total_files = 0
        managed_low = {name.lower() for name in self.config.managed_root_folders()}

        for root in self.watch_dirs:
            if not root.exists():
                continue
            if self.config.ai_smart_nesting:
                folder_hints[str(root)] = discover_existing_folders(
                    root, max_depth=self.config.ai_max_depth
                )
            raw_entries = [
                e for e in root.iterdir()
                if e.name.lower() not in managed_low and not self._is_internal_store_file(e)
            ]
            group_scan = (
                detect_related_groups(raw_entries)
                if self.config.use_extension_registry
                else None
            )
            file_entries = [e for e in raw_entries if not e.is_dir()]
            total_files += len(file_entries)
            root_listings.append((root, file_entries, group_scan))

        if total_files == 0:
            return []

        learning_examples = (
            self.store.get_ai_learning_examples(limit=10)
            if (self.config.ai_smart_nesting or self.config.use_ollama_fallback)
            else []
        )
        plans: List[MovePlan] = []
        handled_groups: set = set()
        seen_idx = 0

        for root, file_entries, group_scan in root_listings:
            hints = folder_hints.get(str(root))
            for entry in file_entries:
                seen_idx += 1
                if progress_cb:
                    progress_cb(seen_idx, total_files, entry.name)

                if group_scan is not None and entry in group_scan.member_to_group:
                    grp = group_scan.member_to_group[entry]
                    key = id(grp)
                    if key not in handled_groups:
                        handled_groups.add(key)
                        plans.extend(self._plan_related_group(grp, root, hints))
                    continue

                cls, hold_action, hold_reason = inspect_file_route(
                    entry,
                    self.config,
                    existing_folders=hints,
                    store=self.store,
                    learning_examples=learning_examples,
                )
                if cls is not None:
                    plans.append(self._build_plan_for_classification(entry, root, cls))
                elif hold_action in ("review", "protect", "wait", "disabled_category", "unmatched"):
                    self.last_review_items.append(
                        ReviewItem(
                            source_path=entry,
                            action=hold_action,
                            reason=hold_reason or hold_action,
                        )
                    )

        plans.sort(key=lambda p: p.mtime, reverse=True)
        return plans

    def scan_review_items(self) -> List[ReviewItem]:
        """Scan watch_dirs and return items held for Review / Protection / Disabled categories."""
        self.scan_plans()
        return list(self.last_review_items)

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

        learning_examples = self.store.get_ai_learning_examples(limit=10)
        taxonomy = propose_folder_taxonomy_with_ollama(
            summaries,
            self.config,
            existing_folders=existing_folders,
            learning_examples=learning_examples,
        )

        batch_items = [
            (fp, contexts[fp][0], contexts[fp][1], contexts[fp][2])
            for fp in files
        ]
        batch_decisions = classify_batch_with_ollama_structured(
            batch_items,
            self.config,
            existing_folders=taxonomy,
            store=self.store,
            learning_examples=learning_examples,
            progress_cb=(
                (lambda c, t, msg: progress_cb(total + c, total * 2, msg))
                if progress_cb
                else None
            ),
        )

        plans: List[MovePlan] = []
        for idx, fpath in enumerate(files, start=1):
            if progress_cb:
                progress_cb(total + idx, total * 2, f"Planning {fpath.name}")
            kind, excerpt, domains = contexts[fpath]
            decision = batch_decisions.get(fpath)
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
                    content_text=_combine_content_signals(
                        excerpt,
                        domains,
                        tags=decision.tags,
                        summary=decision.reason,
                    ),
                    tags=list(decision.tags),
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
                    source_root=target,
                )
            )

        plans.sort(key=lambda p: p.mtime, reverse=True)
        return plans

    def can_auto_organize(
        self,
        path: Path,
        classification: ClassificationResult,
    ) -> Tuple[bool, str]:
        """Enforce Organization mode & restoration protection before automatic execution."""
        if self.store.is_restoration_protected(path):
            return False, "Restored file protected until manually organized"
        mode = self.config.get_effective_mode(path.parent)
        if mode == "manual":
            return False, "Manual Approval mode — waiting in Review"
        if mode == "smart_review":
            if classification.method == "ambiguity-review":
                return False, "Ambiguous classification — needs review"
            if classification.method == "fallback" and classification.category != self.config.pdfs_folder:
                return False, "Fallback classification — needs review"
            if (
                classification.method.startswith("ollama")
                and classification.confidence < float(self.config.ai_confidence_threshold)
            ):
                return False, f"AI confidence {int(classification.confidence * 100)}% below threshold"
        return True, "Approved by mode policy"

    def revalidate_plan(self, plan: MovePlan) -> Tuple[bool, str]:
        """VAL-01..VAL-25: Revalidate source, filename safety, scope, and stale approvals right before moving."""
        src = plan.source_path
        if not src.exists():
            return False, "Source file no longer exists"
        if src.is_symlink():
            return False, "Symbolic links are blocked from movement"
        if self.config.is_temporarily_ignored(src.name) or src.name in self.config.ignore_filenames:
            return False, "File is currently ignored"
        if not plan.group_id and is_ignorable_file(src, self.config):
            return False, "File is currently ignored or protected"
        bad_name = plan.dest_path.name
        if not bad_name or bad_name in (".", "..") or any(ch in bad_name for ch in ("/", "\\", "\x00")):
            return False, f"Invalid destination filename '{bad_name}'"
        try:
            st = src.stat()
            if plan.approved and (
                abs(st.st_mtime - plan.mtime) > 1e-3
                or st.st_size != plan.file_size
                or (plan.plan_signature and plan.plan_signature != compute_plan_signature(plan))
            ):
                plan.approved = False
                return False, "File modified after approval — review again"
        except OSError as exc:
            return False, str(exc)
        try:
            dest_parent_res = plan.dest_path.parent.resolve()
            if self._is_internal_store_file(plan.dest_path):
                return False, "Destination points to internal DropSort data"
            allowed = False
            for r in self.watch_dirs:
                rr = r.resolve()
                if dest_parent_res == rr or rr in dest_parent_res.parents:
                    allowed = True
                    break
            if not allowed:
                root_res = (plan.source_root or src.parent).resolve()
                src_in_watch = any(r.resolve() == src.parent.resolve() for r in self.watch_dirs if r.exists())
                if not src_in_watch and (dest_parent_res == root_res or root_res in dest_parent_res.parents):
                    allowed = True
            if not allowed:
                return False, "Destination is outside authorized folder scope"
            if plan.dest_path.resolve() == src.resolve():
                return False, "Source and destination are identical"
        except OSError:
            return False, "Unable to validate destination scope"
        return True, "Valid"

    def execute_plan(
        self,
        plan: MovePlan,
        check_stability: bool = False,
        batch_id: str = "",
        created_dirs_out: Optional[List[str]] = None,
        clear_protection: bool = True,
        execution_mode: str = "manual",
    ) -> Optional[MoveRecord]:
        """Execute a single MovePlan with pre-move validation, file-lock retry, and HistoryStore logging."""
        src = plan.source_path
        if not src.exists():
            return None

        if check_stability and not wait_for_file_stability(src, self.config.stability_wait_seconds):
            return None

        if plan.is_exact_duplicate and self.config.duplicate_policy == "skip_exact":
            return None

        ok, why = self.revalidate_plan(plan)
        if not ok:
            if why == "Source and destination are identical":
                return None
            raise PermissionError(why)

        if clear_protection:
            self.store.remove_restoration_protection(src)

        dest_dir = plan.dest_path.parent
        # Record only folders not already present before this operation so batch Undo removes only them
        if created_dirs_out is not None:
            stop = (plan.source_root or src.parent).resolve()
            cur = dest_dir
            missing_chain: List[str] = []
            try:
                while cur.resolve() != stop and stop in cur.resolve().parents:
                    if not cur.exists():
                        missing_chain.append(str(cur))
                    cur = cur.parent
            except OSError:
                pass
            for d_str in reversed(missing_chain):
                if d_str not in created_dirs_out:
                    created_dirs_out.append(d_str)

        file_size = retry_on_file_lock(lambda: src.stat().st_size)
        file_hash = retry_on_file_lock(lambda: compute_sha256(src))
        leave_link = self._should_leave_browser_link(src, plan)

        # Re-resolve destination right before moving so approved plans never silently overwrite
        target_name = plan.dest_path.name
        if (dest_dir / target_name).exists() and not plan.approved:
            target_name = unique_destination_path(dest_dir, target_name).name
        final_dest = retry_on_file_lock(lambda: safe_move_into(src, dest_dir, target_name))
        if leave_link:
            self.browser_links.create(src, final_dest)
        self.prune_browser_links()

        ai_dec = plan.ai_decision
        if not ai_dec and plan.classification.method.startswith("ollama"):
            ai_dec = "accepted" if execution_mode == "automatic" or plan.approved else "pending"
        idx_enabled = bool(getattr(self.config, "persistent_content_indexing", True))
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
            source_root=plan.source_root or src.parent,
            batch_id=batch_id,
            content_text=plan.classification.content_text if idx_enabled else "",
            operation_type="ai_reorg" if plan.classification.method == "ollama-nested" else "move",
            execution_mode=execution_mode,
            rule_name=plan.classification.reason[:60] if plan.classification.reason else plan.classification.method,
            ai_decision=ai_dec,
            ocr_used=("ocr" in plan.classification.method.lower()),
            ai_tags=", ".join(getattr(plan.classification, "tags", []) or []),
            ai_summary=(
                plan.classification.reason
                if idx_enabled and plan.classification.method.startswith("ollama")
                else ""
            ),
        )

    # ------------------------------------------------------------------ browser links
    def _browser_link_window(self) -> float:
        try:
            return max(0.0, float(getattr(self.config, "browser_link_hours", 1))) * 3600.0
        except (TypeError, ValueError):
            return 0.0

    def _should_leave_browser_link(self, src: Path, plan: MovePlan) -> bool:
        """Only for recent downloads sitting directly in a watched folder (where browsers save)."""
        window = self._browser_link_window()
        if window <= 0:
            return False
        try:
            parent = src.parent.resolve()
            if not any(parent == w.resolve() for w in self.watch_dirs):
                return False
            st = src.stat()
            born = getattr(st, "st_birthtime", None) or (st.st_ctime if os.name == "nt" else st.st_mtime)
            return time.time() - float(born) <= window
        except OSError:
            return False

    def prune_browser_links(self, force: bool = False) -> int:
        """Remove expired links. Cheap; runs at most every 10 minutes unless forced."""
        now = time.time()
        if not force and now - self._last_link_prune < 600:
            return 0
        self._last_link_prune = now
        return self.browser_links.prune(self._browser_link_window(), now=now)

    def organize_file(
        self,
        path: Path,
        check_stability: bool = True,
        stage_cb: Optional[Callable[[str, str], None]] = None,
        outcome: Optional[Dict[str, str]] = None,
        should_continue: Optional[Callable[[], bool]] = None,
        respect_mode: bool = False,
    ) -> Optional[MoveRecord]:
        """Plan and execute organization for a single newly arrived file.

        If ``outcome`` is given, ``outcome["status"]`` is set to one of: ``ignored``,
        ``unstable`` (still being written; worth retrying), ``unplanned``, ``duplicate``,
        ``review_required``, ``cancelled`` (``should_continue`` said stop),
        ``missing`` or ``moved``.
        """
        def _status(value: str) -> None:
            if outcome is not None:
                outcome["status"] = value

        if respect_mode and self.store.is_restoration_protected(path):
            _status("ignored")
            return None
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
        if respect_mode:
            permitted, _why = self.can_auto_organize(path, plan.classification)
            if not permitted:
                _status("review_required")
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
        rec = self.execute_plan(
            plan,
            check_stability=False,
            execution_mode="automatic" if respect_mode else "manual",
        )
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
        should_continue: Optional[Callable[[], bool]] = None,
        trigger_type: str = "manual",
    ) -> List[MoveRecord]:
        """Organize a specific list of MovePlans as a single undoable batch."""
        self.last_errors = []
        self.last_error_paths = []
        held_cnt = len(getattr(self, "last_review_items", []))
        if not plans:
            self.last_batch_stats = {"processed": 0, "organized": 0, "skipped": held_cnt, "failed": 0}
            return []

        batch_id = uuid.uuid4().hex[:12]
        min_free_mb = int(getattr(self.config, "min_free_disk_mb", 0) or 0)
        if min_free_mb > 0:
            from dropsort.settings_service import check_low_disk_guard

            roots_to_check = list({str(p.source_root or p.source_path.parent) for p in plans})
            disk_ok, disk_msg = check_low_disk_guard(roots_to_check, min_free_mb)
            if not disk_ok:
                self.last_errors = [disk_msg]
                self.last_batch_stats = {"processed": 0, "organized": 0, "skipped": held_cnt, "failed": 0}
                return []
        total = len(plans)
        records: List[MoveRecord] = []
        created_dirs: List[str] = []
        processed = 0
        skipped = held_cnt
        failed = 0
        for idx, plan in enumerate(reversed(plans), start=1):
            if should_continue is not None and not should_continue():
                break
            processed += 1
            if progress_cb:
                progress_cb(idx, total, plan.source_path.name)
            try:
                rec = self.execute_plan(
                    plan,
                    check_stability=False,
                    batch_id=batch_id,
                    created_dirs_out=created_dirs,
                    execution_mode="automatic" if trigger_type == "auto" else "manual",
                )
                if rec:
                    records.append(rec)
                else:
                    skipped += 1
            except (FileNotFoundError, PermissionError, OSError) as exc:
                failed += 1
                msg_low = str(exc).lower()
                err_code = (
                    "locked"
                    if ("lock" in msg_low or "in use" in msg_low)
                    else (
                        "permission"
                        if isinstance(exc, PermissionError) or "permission" in msg_low
                        else ("missing" if isinstance(exc, FileNotFoundError) else "unavailable")
                    )
                )
                self.store.record_failed_operation(
                    filename=plan.source_path.name,
                    original_path=plan.source_path,
                    error_code=err_code,
                    error_detail=str(exc),
                    source_root=plan.source_root or plan.source_path.parent,
                    batch_id=batch_id,
                    execution_mode="automatic" if trigger_type == "auto" else "manual",
                    category=plan.classification.category,
                    method=plan.classification.method,
                )
                self.last_errors.append(f"{plan.source_path.name}: {exc}")
                self.last_error_paths.append((plan.source_path, str(exc)))
                continue

        if records or failed:
            op_type = (
                "ai_reorg"
                if any(p.classification.method == "ollama-nested" for p in plans)
                else "move"
            )
            src_names = ", ".join(sorted({(p.source_root or p.source_path.parent).name or "Folder" for p in plans})[:3])
            dst_names = ", ".join(sorted({p.classification.category for p in plans})[:3])
            self.store.record_batch_operation(
                batch_id=batch_id,
                operation_type=op_type,
                trigger_type=trigger_type,
                status="completed_with_issues" if failed else "completed",
                source_scope=src_names,
                dest_scope=dst_names,
                total_count=total,
                success_count=len(records),
                failed_count=failed,
                total_bytes=sum(r.file_size for r in records),
                created_folders=created_dirs,
            )

        self.last_batch_stats = {
            "processed": processed,
            "organized": len(records),
            "skipped": skipped,
            "failed": failed,
        }
        return records

    def organize_all(
        self,
        progress_cb: Optional[Callable[[int, int, str], None]] = None,
        respect_restoration_protection: bool = False,
        trigger_type: str = "manual",
    ) -> List[MoveRecord]:
        """Organize all eligible files currently in watch_dirs as a single undoable batch."""
        plans = self.scan_plans(progress_cb=progress_cb)
        if respect_restoration_protection:
            plans = [p for p in plans if not self.store.is_restoration_protected(p.source_path)]
        return self.organize_plans(plans, progress_cb=progress_cb, trigger_type=trigger_type)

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
        self.browser_links.retarget(src, final_dest)

        dest_label = f"{new_category} / {new_subcategory}" if new_subcategory else new_category
        self.store.update_record_destination(
            record_id=record_id,
            new_filename=final_dest.name,
            new_dest_path=final_dest,
            new_category=new_category,
            new_subcategory=new_subcategory,
            new_reason=f"Moved manually to {dest_label}",
            mark_corrected=True,
        )
        return True, f"Moved '{final_dest.name}' to {dest_label}"

    def rename_organized_record(self, record_id: int, new_name: str) -> Tuple[bool, str]:
        """Safely rename an organized file on disk (no overwriting) and update DB + search index."""
        rec = self.store.get_record(record_id)
        if not rec or rec.undone:
            return False, "Move record is no longer active."
        src = Path(rec.dest_path)
        if not src.exists():
            self.store.mark_file_missing(record_id, True)
            return False, f"File no longer exists at {src}."
        clean_name = Path((new_name or "").strip()).name
        if not clean_name or clean_name in (".", ".."):
            return False, "Please enter a valid filename."
        if not Path(clean_name).suffix and src.suffix:
            clean_name = f"{clean_name}{src.suffix}"
        if clean_name == src.name:
            return True, f"Kept '{clean_name}'"
        target = unique_destination_path(src.parent, clean_name)
        try:
            retry_on_file_lock(lambda: src.rename(target))
        except OSError as exc:
            return False, f"Could not rename '{src.name}': {exc}"
        self.browser_links.retarget(src, target)
        self.store.update_record_destination(
            record_id=record_id,
            new_filename=target.name,
            new_dest_path=target,
            new_category=rec.category,
            new_subcategory=rec.subcategory,
            new_reason=f"Renamed to '{target.name}'",
            operation_type="rename",
        )
        return True, f"Renamed '{src.name}' → '{target.name}'"

    def validate_undo_record(self, rec: MoveRecord) -> Tuple[str, str, Dict[str, object]]:
        """Validate safety, path authorization, later dependencies, missing files, and conflicts before Undo."""
        if rec.undone:
            return "already_restored", "This move was already restored.", {}
        if rec.operation_type == "trash":
            return "unavailable", "Trashed files must be recovered from your OS Trash.", {}

        deps = self.store.find_dependent_later_operations(rec)
        if deps:
            dep_ref = f"Batch #{deps[0].batch_id}" if deps[0].batch_id else f"operation #{deps[0].id}"
            return (
                "dependency",
                f"Later operation on '{rec.filename}' ({dep_ref}) must be undone first.",
                {"dependent_ids": [d.id for d in deps]},
            )

        src = Path(rec.dest_path)
        if not src.exists():
            self.store.mark_restoration_result(rec.id, undone=False, restore_status="missing", restore_error="File missing at destination")
            return "missing", f"File no longer exists at {src}.", {}
        if src.is_symlink():
            return "blocked", "Symbolic links are blocked from restoration.", {}

        orig = Path(rec.original_path)
        orig_root = Path(rec.source_root) if rec.source_root else orig.parent
        # Authorized scope check: must restore into watched folders or the recorded source_root
        try:
            orig_parent_norm = orig.parent.resolve(strict=False)
            allowed = False
            for r in self.watch_dirs:
                rr = r.resolve(strict=False)
                if orig_parent_norm == rr or rr in orig_parent_norm.parents:
                    allowed = True
                    break
            if not allowed and rec.source_root:
                rr = orig_root.resolve(strict=False)
                if orig_parent_norm == rr or rr in orig_parent_norm.parents:
                    allowed = True
            if not allowed:
                return "blocked", f"Restore destination outside authorized scope: {orig.parent}", {}
        except OSError:
            return "blocked", "Unable to validate original restore destination.", {}

        # Disconnected external volume/drive check (parent mount missing)
        drive, _ = os.path.splitdrive(str(orig_root))
        if drive and not Path(drive + os.sep).exists():
            return "unavailable", f"Original drive is disconnected ({drive}).", {}
        parts = orig_root.parts
        if len(parts) >= 3 and parts[0] == "/" and parts[1] == "Volumes":
            vol_mount = Path("/Volumes") / parts[2]
            if not vol_mount.exists():
                return "unavailable", f"Original volume '{parts[2]}' is disconnected.", {}
        if not orig_root.parent.exists():
            return "unavailable", f"Original parent location is unavailable ({orig_root.parent}).", {}

        edited_after_sort = False
        try:
            st = src.stat()
            if st.st_size != rec.file_size or (rec.file_hash and compute_sha256(src) != rec.file_hash):
                edited_after_sort = True
        except OSError:
            pass

        if (orig.exists() or orig.is_symlink()) and not self.browser_links.owns(orig):
            same_content = False
            try:
                same_content = compute_sha256(src) == compute_sha256(orig)
            except OSError:
                pass
            return (
                "conflict",
                f"Another file already exists at {orig}.",
                {"same_content": same_content, "existing_path": str(orig), "edited_after_sort": edited_after_sort},
            )

        return "ready", "Ready to restore", {"edited_after_sort": edited_after_sort}

    def plan_undo_batch(self, batch_id: str) -> Dict[str, object]:
        """Inspect a batch prior to Undo to report size, conflicts, missing files, and dependencies."""
        all_recs = self.store.get_all_batch_records(batch_id)
        active = self.store.get_batch_records(batch_id)
        conflicts: List[Tuple[MoveRecord, Dict[str, object]]] = []
        missing: List[MoveRecord] = []
        dependencies: List[Tuple[MoveRecord, str]] = []
        blocked: List[Tuple[MoveRecord, str]] = []
        ready: List[MoveRecord] = []
        total_bytes = 0
        for rec in active:
            total_bytes += max(0, rec.file_size)
            st, reason, details = self.validate_undo_record(rec)
            if st == "conflict":
                conflicts.append((rec, details))
            elif st == "missing":
                missing.append(rec)
            elif st == "dependency":
                dependencies.append((rec, reason))
            elif st in ("blocked", "unavailable"):
                blocked.append((rec, reason))
            elif st == "ready":
                ready.append(rec)
        return {
            "batch_id": batch_id,
            "total_records": len(all_recs),
            "active_count": len(active),
            "already_restored": max(0, len(all_recs) - len(active)),
            "total_bytes": total_bytes,
            "ready": ready,
            "conflicts": conflicts,
            "missing": missing,
            "dependencies": dependencies,
            "blocked": blocked,
        }

    def _apply_restoration_protection(self, restored_path: Path, batch_id: str = "") -> None:
        mode = getattr(self.config, "restoration_protection_mode", "until_manual")
        if mode != "none":
            self.store.add_restoration_protection(restored_path, mode=mode, batch_id=batch_id)

    def undo_move(
        self,
        record_id: int,
        conflict_policy: str = "block",
        custom_dest_dir: Optional[Path] = None,
    ) -> Tuple[bool, str]:
        """Restore a previously moved file safely to its original path without overwriting."""
        with self._undo_lock:
            if record_id in self._active_undo_records:
                return False, "Restoration is already in progress for this file."
            self._active_undo_records.add(record_id)
        try:
            rec = self.store.get_record(record_id)
            if not rec:
                return False, "Move record not found."
            status, reason, _details = self.validate_undo_record(rec)
            if status == "already_restored":
                return False, reason
            if status in ("dependency", "missing", "blocked", "unavailable"):
                self.store.mark_restoration_result(rec.id, undone=False, restore_status=status, restore_error=reason)
                return False, reason

            src = Path(rec.dest_path)
            orig = Path(rec.original_path)
            target_dir = orig.parent
            target_name = orig.name
            if status == "conflict":
                if conflict_policy == "keep_both":
                    target_name = f"{orig.stem} (Restored){orig.suffix}"
                elif conflict_policy == "custom_dir" and custom_dest_dir is not None:
                    target_dir = Path(custom_dest_dir).expanduser()
                else:
                    self.store.mark_restoration_result(rec.id, undone=False, restore_status="conflict", restore_error=reason)
                    return False, reason

            # The link DropSort left for the browser sits at the original path: clear it first
            link_cleared = self.browser_links.remove(orig)
            j_id = self.store.log_recovery_entry(rec.batch_id, rec.id, "restore", str(src), str(target_dir / target_name))
            # Persist protection BEFORE file reaches watched directory so watcher cannot re-sort it
            predicted_target = unique_destination_path(target_dir, target_name) if target_dir.exists() else (target_dir / target_name)
            self._apply_restoration_protection(predicted_target, batch_id=rec.batch_id)

            try:
                restore_target = retry_on_file_lock(lambda: safe_move_into(src, target_dir, target_name))
            except OSError as exc:
                if link_cleared:
                    self.browser_links.create(orig, src)
                self.store.remove_restoration_protection(predicted_target)
                self.store.mark_restoration_result(rec.id, undone=False, restore_status="error", restore_error=str(exc))
                self.store.update_recovery_entry(j_id, "failed", error_msg=str(exc))
                return False, f"Could not restore '{orig.name}': {exc}"

            if restore_target != predicted_target:
                self.store.remove_restoration_protection(predicted_target)
                self._apply_restoration_protection(restore_target, batch_id=rec.batch_id)

            self.store.mark_restoration_result(
                record_id,
                undone=True,
                restored_path=str(restore_target),
                restore_status="restored",
            )
            self.store.update_recovery_entry(j_id, "completed", actual_path=str(restore_target))
            self.browser_links.remove_for_target(src)
            return True, f"Restored '{restore_target.name}' to {restore_target.parent}"
        finally:
            with self._undo_lock:
                self._active_undo_records.discard(record_id)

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
        conflict_policy: str = "block",
        should_continue: Optional[Callable[[], bool]] = None,
    ) -> Tuple[int, int, str]:
        """Restore remaining files from a batch back to their original folders cleanly."""
        with self._undo_lock:
            if batch_id in self._active_undo_batches:
                return 0, 0, "Undo is already running for this batch."
            self._active_undo_batches.add(batch_id)
        try:
            records = self.store.get_batch_records(batch_id)
            if not records:
                self.last_undo_summary = {
                    "batch_id": batch_id,
                    "restored": 0,
                    "failed": 0,
                    "conflicts": 0,
                    "missing": 0,
                    "dependencies": 0,
                    "removed_dirs": 0,
                    "cancelled": False,
                }
                return 0, 0, "No pending files left to restore in this batch."

            total = len(records)
            restored = 0
            failed = 0
            conflicts = 0
            missing = 0
            dependencies = 0
            cancelled = False
            errors: List[str] = []

            for idx, rec in enumerate(records, start=1):
                if should_continue is not None and not should_continue():
                    cancelled = True
                    break
                if progress_cb:
                    progress_cb(idx, total, rec.filename)
                ok, msg = self.undo_move(rec.id, conflict_policy=conflict_policy)
                if ok:
                    restored += 1
                else:
                    failed += 1
                    errors.append(msg)
                    st_rec = self.store.get_record(rec.id)
                    rs = st_rec.restore_status if st_rec else ""
                    if rs == "conflict":
                        conflicts += 1
                    elif rs == "missing":
                        missing += 1
                    elif rs == "dependency":
                        dependencies += 1

            # Only clean up empty folders explicitly created by this batch (never unrelated or pre-existing folders)
            created_dirs = self.store.get_batch_created_folders(batch_id)
            removed_dirs = _remove_created_empty_dirs(created_dirs) if created_dirs else 0

            remaining = len(self.store.get_batch_records(batch_id))
            if cancelled:
                batch_status = "partial_restore" if restored else "cancelled"
            elif remaining == 0 and failed == 0:
                batch_status = "restored"
            elif restored > 0:
                batch_status = "partial_restore"
            else:
                batch_status = "restore_failed"
            self.store.update_batch_restoration(batch_id, batch_status, restored, failed)

            if cancelled:
                summary_msg = f"Cancelled after restoring {restored} of {total} file(s); {remaining} remaining."
            elif failed == 0:
                summary_msg = f"Restored all {restored} file(s) from the last batch."
            else:
                summary_msg = f"Restored {restored} file(s); {failed} could not be restored."

            self.last_undo_summary = {
                "batch_id": batch_id,
                "restored": restored,
                "failed": failed,
                "conflicts": conflicts,
                "missing": missing,
                "dependencies": dependencies,
                "removed_dirs": removed_dirs,
                "remaining": remaining,
                "cancelled": cancelled,
                "errors": errors,
                "message": summary_msg,
            }
            return restored, failed, summary_msg
        finally:
            with self._undo_lock:
                self._active_undo_batches.discard(batch_id)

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
            for item in sorted(tools_dir.rglob("*")):
                if not item.is_file() or item.is_symlink() or item.name.startswith("."):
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
                self.browser_links.remove_for_target(Path(item))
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
            self.store.mark_trashed(record_id)
            self.browser_links.remove_for_target(target)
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
                self.browser_links.remove_for_target(target)
                trashed += 1
            else:
                errors.append(msg)
        return trashed, errors
