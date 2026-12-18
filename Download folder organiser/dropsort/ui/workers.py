"""Background QThread workers for DropSort scanning, sorting, drag-drop, and undo."""

from __future__ import annotations

from pathlib import Path
from typing import List, Optional

from PySide6.QtCore import QThread, Signal

from dropsort.classifier import _combine_content_signals, _extract_plain_text_snippet
from dropsort.organizer import MovePlan, Organizer
from dropsort.pdf_analyzer import extract_image_text_with_ocr, extract_pdf_text
from dropsort.platform_utils import get_download_origin_domains
from dropsort.storage import HistoryStore
from dropsort.updater import UpdateInfo, apply_in_place_update, check_for_updates


class WorkerInterrupted(Exception):
    """Raised from a progress callback when the app asks a worker to stop (e.g. on quit)."""


def _interruptible_progress(worker: QThread, signal):
    """Build a progress callback that emits progress and stops cleanly between items.

    Organizer loops call progress_cb *before* handling each item, so raising here never
    leaves a file half-moved: completed moves are already recorded in the history store.
    """

    def _cb(current: int, total: int, name: str) -> None:
        if worker.isInterruptionRequested():
            raise WorkerInterrupted()
        signal.emit(current, total, name)

    return _cb


class ScanWorker(QThread):
    """Runs dry-run scanning across all watched folders off the UI thread."""

    progress = Signal(int, int, str)
    finished_plans = Signal(list)

    def __init__(self, organizer: Organizer) -> None:
        super().__init__()
        self.organizer = organizer

    def run(self) -> None:
        try:
            self._run()
        except WorkerInterrupted:
            pass  # App is quitting; finished moves are already in history

    def _run(self) -> None:
        plans = self.organizer.scan_plans(
            progress_cb=_interruptible_progress(self, self.progress)
        )
        self.finished_plans.emit(plans)


class OrganizeWorker(QThread):
    """Runs batch organization across selected MovePlans off the UI thread."""

    progress = Signal(int, int, str)
    stage = Signal(str, str)
    finished_records = Signal(list)

    def __init__(
        self,
        organizer: Organizer,
        plans: Optional[List[MovePlan]] = None,
        respect_restoration_protection: bool = False,
    ) -> None:
        super().__init__()
        self.organizer = organizer
        self.plans = plans
        self.respect_restoration_protection = respect_restoration_protection

    def run(self) -> None:
        try:
            self._run()
        except WorkerInterrupted:
            pass  # App is quitting; finished moves are already in history

    def _run(self) -> None:
        self.stage.emit("starting", "watched folders")
        if self.plans is not None:
            self.stage.emit("analyzing", f"{len(self.plans)} selected file(s)")
            records = self.organizer.organize_plans(
                self.plans,
                progress_cb=_interruptible_progress(self, self.progress),
                should_continue=lambda: not self.isInterruptionRequested(),
            )
        else:
            self.stage.emit("analyzing", "files & PDF content")
            plans = self.organizer.scan_plans(
                progress_cb=_interruptible_progress(self, self.progress)
            )
            if self.respect_restoration_protection:
                plans = [p for p in plans if not self.organizer.store.is_restoration_protected(p.source_path)]
            if plans:
                self.stage.emit("organizing", f"{len(plans)} pending file(s)")
            records = self.organizer.organize_plans(
                plans,
                progress_cb=_interruptible_progress(self, self.progress),
                should_continue=lambda: not self.isInterruptionRequested(),
                trigger_type="auto" if self.respect_restoration_protection else "manual",
            )
        self.stage.emit("cleaning", "Updating Latest index")
        self.finished_records.emit(records)


class DropOrganizeWorker(QThread):
    """Runs classification and organization for user-dropped files/folders off the UI thread."""

    progress = Signal(int, int, str)
    stage = Signal(str, str)
    finished_records = Signal(list)

    def __init__(
        self,
        organizer: Organizer,
        paths: List[Path],
        default_root: Optional[Path] = None,
    ) -> None:
        super().__init__()
        self.organizer = organizer
        self.paths = paths
        self.default_root = default_root

    def run(self) -> None:
        try:
            self._run()
        except WorkerInterrupted:
            pass  # App is quitting; finished moves are already in history

    def _run(self) -> None:
        self.stage.emit("starting", f"{len(self.paths)} dropped item(s)")
        self.stage.emit("analyzing", "dropped files & PDF content")
        records = self.organizer.organize_dropped_paths(
            self.paths,
            default_root=self.default_root,
            progress_cb=_interruptible_progress(self, self.progress),
        )
        self.stage.emit("cleaning", "Updating Latest index")
        self.finished_records.emit(records)


class UndoBatchWorker(QThread):
    """Restores an entire organization batch off the UI thread."""

    progress = Signal(int, int, str)
    finished_batch = Signal(int, int, str)

    def __init__(self, organizer: Organizer, batch_id: str, conflict_policy: str = "block") -> None:
        super().__init__()
        self.organizer = organizer
        self.batch_id = batch_id
        self.conflict_policy = conflict_policy

    def run(self) -> None:
        try:
            self._run()
        except WorkerInterrupted:
            pass  # App is quitting; finished moves are already in history

    def _run(self) -> None:
        restored, failed, msg = self.organizer.undo_batch(
            self.batch_id,
            progress_cb=_interruptible_progress(self, self.progress),
            conflict_policy=self.conflict_policy,
            should_continue=lambda: not self.isInterruptionRequested(),
        )
        self.finished_batch.emit(restored, failed, msg)


class ResetFolderWorker(QThread):
    """Puts every file DropSort moved in one folder back where it started, off the UI thread."""

    progress = Signal(int, int, str)
    finished_reset = Signal(int, int, str)

    def __init__(self, organizer: Organizer, folder: Path) -> None:
        super().__init__()
        self.organizer = organizer
        self.folder = folder

    def run(self) -> None:
        try:
            restored, failed, msg = self.organizer.reset_folder(
                self.folder, progress_cb=_interruptible_progress(self, self.progress)
            )
        except WorkerInterrupted:
            return  # App is quitting; finished restores are already in history
        self.finished_reset.emit(restored, failed, msg)


class AIFolderReorgWorker(QThread):
    """Runs two-pass local Ollama folder taxonomy & nested move planning off the UI thread."""

    progress = Signal(int, int, str)
    finished_reorg = Signal(str, list)

    def __init__(self, organizer: Organizer, folder: Path, max_files: int = 120) -> None:
        super().__init__()
        self.organizer = organizer
        self.folder = Path(folder)
        self.max_files = max_files

    def run(self) -> None:
        try:
            self._run()
        except WorkerInterrupted:
            pass  # App is quitting; finished moves are already in history

    def _run(self) -> None:
        plans = self.organizer.plan_ai_folder_reorganization(
            self.folder,
            progress_cb=_interruptible_progress(self, self.progress),
            max_files=self.max_files,
        )
        self.finished_reorg.emit(str(self.folder), plans)


class UpdateCheckWorker(QThread):
    """Checks GitHub in the background for a newer published DropSort release."""

    finished_check = Signal(bool, object)  # (manual_check, UpdateInfo | None)

    def __init__(self, project_root: Path, manual: bool = False) -> None:
        super().__init__()
        self.project_root = Path(project_root)
        self.manual = manual

    def run(self) -> None:
        info = check_for_updates(self.project_root)
        self.finished_check.emit(self.manual, info)


class UpdateApplyWorker(QThread):
    """Applies an in-place DropSort update without touching .venv or user config."""

    progress_msg = Signal(str)
    finished_apply = Signal(bool, str)

    def __init__(self, project_root: Path, update_info: UpdateInfo) -> None:
        super().__init__()
        self.project_root = Path(project_root)
        self.update_info = update_info

    def run(self) -> None:
        ok, msg = apply_in_place_update(
            self.project_root,
            self.update_info,
            progress_cb=lambda m: self.progress_msg.emit(m),
        )
        self.finished_apply.emit(ok, msg)


class ContentBackfillWorker(QThread):
    """Silently indexes existing sorted PDFs and text files for FTS5 content search."""

    finished_index = Signal(int)

    def __init__(self, store: HistoryStore, limit: int = 80, enabled: bool = True) -> None:
        super().__init__()
        self.store = store
        self.limit = limit
        self.enabled = enabled

    def run(self) -> None:
        if not self.enabled:
            self.finished_index.emit(0)
            return
        indexed = 0
        for rec in self.store.get_unindexed_records(limit=self.limit):
            if self.isInterruptionRequested():
                break
            p = Path(rec.dest_path)
            content = ""
            if p.exists() and p.is_file():
                domains = get_download_origin_domains(p)
                try:
                    if p.suffix.lower() == ".pdf" and p.stat().st_size <= 25 * 1024 * 1024:
                        base_txt = extract_pdf_text(p)
                    elif p.suffix.lower() in {".png", ".jpg", ".jpeg", ".webp", ".heic", ".tiff", ".bmp"}:
                        base_txt = extract_image_text_with_ocr(p)
                    else:
                        base_txt = _extract_plain_text_snippet(p)
                except OSError:
                    base_txt = ""
                content = _combine_content_signals(base_txt, domains)
            self.store.index_record_content(rec.id, rec.filename, content)
            if content:
                indexed += 1
        self.finished_index.emit(indexed)


class AIRuleGeneratorWorker(QThread):
    """Generates a draft AutomationRule from plain English via local Ollama off the UI thread."""

    finished_rule = Signal(object, str)

    def __init__(self, instruction: str, config, existing_folders: Optional[List[str]] = None) -> None:
        super().__init__()
        self.instruction = instruction
        self.config = config
        self.existing_folders = list(existing_folders or [])

    def run(self) -> None:
        from dropsort.rules_engine import generate_rule_from_english

        rule, err = generate_rule_from_english(
            self.instruction,
            self.config,
            existing_folders=self.existing_folders,
        )
        self.finished_rule.emit(rule, err)


class OllamaModelPullWorker(QThread):
    """Downloads/pulls a local Ollama model in the background with live progress."""

    progress = Signal(int, str)
    finished_pull = Signal(bool, str, str)

    def __init__(
        self,
        model: str,
        ollama_url: str,
        local_only_ai: bool = True,
        authorized_endpoints: Optional[List[str]] = None,
    ) -> None:
        super().__init__()
        self.model = (model or "").strip()
        self.ollama_url = ollama_url
        self.local_only_ai = bool(local_only_ai)
        self.authorized_endpoints = list(authorized_endpoints or [])

    def run(self) -> None:
        from dropsort.settings_service import pull_ollama_model_with_progress

        ok, msg = pull_ollama_model_with_progress(
            self.model,
            ollama_url=self.ollama_url,
            local_only_ai=self.local_only_ai,
            authorized_endpoints=self.authorized_endpoints,
            progress_cb=lambda pct, txt: self.progress.emit(int(pct), str(txt)),
            is_interrupted=self.isInterruptionRequested,
        )
        self.finished_pull.emit(ok, self.model, msg)
