"""Apple/Editorial-inspired main window with multi-folder management, batch History, and tray."""

from __future__ import annotations

from datetime import date, datetime, timedelta
import os
from pathlib import Path
import shutil
import sys
import time
from typing import Callable, Dict, List, Optional, Tuple

from PySide6.QtCore import (
    QEasingCurve,
    QEvent,
    QPoint,
    QPropertyAnimation,
    QSize,
    Qt,
    QThread,
    QTimer,
    Signal,
)
from PySide6.QtGui import QAction, QCloseEvent, QColor, QIcon, QKeySequence, QPalette, QPixmap
from PySide6.QtWidgets import (
    QApplication,
    QComboBox,
    QDialog,
    QFileDialog,
    QFrame,
    QHBoxLayout,
    QLabel,
    QLineEdit,
    QListView,
    QListWidget,
    QListWidgetItem,
    QMainWindow,
    QMenu,
    QPlainTextEdit,
    QPushButton,
    QScrollArea,
    QSizePolicy,
    QStackedWidget,
    QSystemTrayIcon,
    QTextEdit,
    QVBoxLayout,
    QWidget,
)

from dropsort import __app_name__, __creators__, __version__
from dropsort.classifier import preview_filename_route, suggest_keyword_from_filename
from dropsort.config import DEFAULT_CATEGORY_EXTENSIONS, DropSortConfig
from dropsort.extension_registry import evaluate_protection, get_extension_registry, resolve_extension
from dropsort.organizer import MovePlan, Organizer, compute_plan_signature, unique_destination_path
from dropsort.pdf_analyzer import classify_pdf, test_ollama_connection
from dropsort.platform_utils import (
    batch_paths_exist,
    create_latest_smart_folder,
    ensure_autostart_registered,
    get_autostart_status,
    get_download_origin_domains,
    get_os_name,
    move_to_trash,
    open_file,
    preview_file,
    reveal_in_file_manager,
    set_autostart,
)
from dropsort.settings_service import (
    check_low_disk_guard,
    collect_system_health_diagnostics,
    create_verified_backup,
    default_backup_dir,
    export_sanitized_diagnostics,
    factory_reset_config,
    inspect_ocr_status,
    inspect_ollama_status,
    list_verified_backups,
    reset_settings_section,
    resolve_effective_theme,
    restore_verified_backup,
    sanitize_diagnostic_text,
)
from dropsort.storage import HistoryStore, MoveRecord
from dropsort.updater import CHECK_INTERVAL_SECONDS as UPDATE_CHECK_INTERVAL_SECONDS, UpdateInfo
from dropsort.ui.analytics import AnalyticsPage
from dropsort.ui.animations import AnimatedStackedWidget
from dropsort.ui.avatars import AVATAR_SPECS, render_cartoon_avatar, render_cartoon_avatar_icon
from dropsort.ui.coffee_studio import CoffeeSupportDialog
from dropsort.ui.data_table import FilterableDataTable, TableColumn, TableRow
from dropsort.rules_engine import (
    AutomationRule,
    ConditionGroup,
    RuleCondition,
    build_rule_from_template_entry,
    detect_rule_conflicts,
    export_rules_json,
    import_rules_json,
    record_correction_pattern,
    simulate_path,
)
from dropsort.ui.dialogs import (
    ConfirmDialog,
    ConflictResolutionDialog,
    ExtensionConflictDialog,
    FileDetailsDialog,
    NeedsAttentionDialog,
    PlanReviewDialog,
    RestorationProtectionsDialog,
    UndoConflictDialog,
    VisualRuleBuilderDialog,
)
from dropsort.ui.drop_overlay import DropOverlay
from dropsort.ui.duplicate_radar import DuplicateRadarDialog
from dropsort.ui.floating_agent import FloatingFolderAgentWindow
from dropsort.ui.icons import render_svg_icon, render_svg_pixmap
from dropsort.ui.list_views import (
    HistoryEntry,
    HistoryListView,
    LatestListView,
    PreviewListView,
)
from dropsort.ui.macos_native import (
    activate_macos_app,
    apply_native_macos_window,
    sync_macos_appearance,
)
from dropsort.ui.onboarding import AnimatedLogoWidget, OnboardingView
from dropsort.ui.shortcuts import (
    detect_shortcut_conflicts,
    effective_shortcut_specs,
    key_sequences,
    normalize_shortcut_spec,
    shortcut_label,
    shortcuts_summary,
)
from dropsort.ui.pages import build_rules_page, build_settings_page
from dropsort.ui.popup_widget import AvatarNotificationWidget
from dropsort.agent import AgentSession
from dropsort.agent.agent import BACKGROUND_SAFE as AGENT_BACKGROUND_SAFE


class _AgentWorker(QThread):
    """Runs the slow half of an agent request (local AI, PDF reading, folder scans) off the UI thread."""

    done = Signal(object)

    def __init__(self, fn, parent=None) -> None:
        super().__init__(parent)
        self._fn = fn

    def run(self) -> None:
        try:
            out = self._fn()
        except Exception as exc:  # reported on the UI thread
            out = exc
        self.done.emit(out)
from dropsort.agent.hotkey import GlobalHotkey
from dropsort.agent.tts import AgentSpeaker
from dropsort.voice_agent import (
    AgentIntent,
    VoiceCommandListener,
    build_voice_vocabulary,
    inspect_macos_speech_pack_status,
    make_ollama_parser,
    make_ollama_converser,
    make_ollama_summarizer,
    open_voice_privacy_settings,
)
from dropsort.ui.theme import build_stylesheet, category_color, get_palette
from dropsort.ui import responsive
from dropsort.ui.responsive import Breakpoint, ElidedLabel, FittingLabel, ResizeWatcher
from dropsort.ui.widgets import (
    ChipBar,
    ChipButton,
    CollapsiblePanel,
    populate_move_destinations,
    FloatingDropdownPopup,
    GoogleSearchBar,
    HintBadgeButton,
    MaterialSwitch,
    ModernDropdown,
    PrimaryActionButton,
    ProgressStrip,
    RichTooltipManager,
    SettingRow,
    SidebarHoverPill,
    StatTile,
    StatusBadge,
    ToastBanner,
    UpdatePinnedBanner,
    format_bytes,
    format_clock_time,
    format_day_group,
    sync_lineedit_clear_icon,
)
from dropsort.ui.workers import (
    AIFolderReorgWorker,
    AIRuleGeneratorWorker,
    ContentBackfillWorker,
    DropOrganizeWorker,
    OllamaModelPullWorker,
    OrganizeWorker,
    ScanWorker,
    ResetFolderWorker,
    UndoBatchWorker,
    UpdateApplyWorker,
    UpdateCheckWorker,
)
from dropsort.watcher import DownloadsWatcher


class DropSortMainWindow(QMainWindow):
    """Primary DropSort window paired with a persistent System Tray / Menu Bar icon."""

    file_organized_signal = Signal(object)
    watcher_error_signal = Signal(str)
    # Sunny edits documents on worker threads too: windows are refreshed on the UI thread via these
    _doc_saved_signal = Signal(str, object)
    _doc_removed_signal = Signal(str)
    _ui_call_signal = Signal(object)  # a plan step running in the background that must touch the UI
    _agent_progress_signal = Signal(str)
    watcher_stage_signal = Signal(str, str)
    review_needed_signal = Signal(str, str)

    def __init__(
        self,
        config: DropSortConfig,
        store: HistoryStore,
        start_in_tray: bool = False,
        skip_splash: bool = True,
    ) -> None:
        super().__init__()
        self.config = config
        self.store = store
        from dropsort.agent.memory import MemoryStore

        # Keep Sunny's memory next to history.db (tests + app-data share one folder)
        self.memory_store = MemoryStore(db_path=Path(store.db_path).parent / "sunny_memory.db")
        self._start_in_tray = bool(start_in_tray or getattr(config, "launch_in_tray", False))
        self._first_show = True
        self.organizer = Organizer(self.config, self.store)
        self.palette = get_palette(resolve_effective_theme(self.config.theme))
        self._quitting = False
        self._tray_hint_shown = False
        self._active_category = "All"
        self._favorites_only = False
        self._active_folder = "All"
        self._history_status = "all"
        self._switches: List[MaterialSwitch] = []
        self._setting_rows: List[SettingRow] = []
        self._combos: List[ModernDropdown] = []
        self._collapsible_panels: List[CollapsiblePanel] = []
        self._all_plans: List[MovePlan] = []
        self._latest_records: List[MoveRecord] = []
        self._rule_mode = "pdf"
        self._override_signal_counts: Dict[Tuple[str, str, str], int] = {}
        self._sidebar_collapsed = bool(self.config.sidebar_collapsed)
        self._latest_dirty = True
        self._latest_table_dirty = True
        self._history_dirty = True
        self._preview_dirty = True
        self._analytics_dirty = True
        self._onboarding_palette_dirty = False
        self._managing_folders = False
        self._folder_controls_sig: Optional[Tuple[object, ...]] = None
        self._last_styled_palette_name: str = ""
        self._applying_theme = False
        self._tester_pending_rule_data: Optional[Tuple[str, str, Optional[str]]] = None
        self._last_reconcile_ts: float = 0.0
        self._ocr_which_cache: Optional[Tuple[float, bool]] = None
        self._last_stage_popup_ts = 0.0
        self._last_stage_name = ""
        self._scan_worker: Optional[ScanWorker] = None
        self._org_worker: Optional[OrganizeWorker] = None
        self._drop_worker: Optional[DropOrganizeWorker] = None
        self._undo_batch_worker: Optional[UndoBatchWorker] = None
        self._reset_worker: Optional[ResetFolderWorker] = None
        self._backfill_worker: Optional[ContentBackfillWorker] = None
        self._ai_reorg_worker: Optional[AIFolderReorgWorker] = None
        self._ai_reorg_folder: Optional[Path] = None
        self._ai_rule_worker: Optional[AIRuleGeneratorWorker] = None
        self._ollama_pull_worker: Optional[OllamaModelPullWorker] = None
        self._update_check_worker: Optional[UpdateCheckWorker] = None
        self._update_apply_worker: Optional[UpdateApplyWorker] = None
        self._pending_update: Optional[UpdateInfo] = None
        self._relaunch_on_quit = False
        self._floating_shown_by_minimize = False
        self.setAcceptDrops(True)

        self._snooze_remaining_secs = 0
        # True while the user has paused auto-sort (timed or until resumed). Nothing may
        # restart the watcher while this is set, except Resume.
        self._paused = bool(self.config.auto_sort_paused)
        self._caught_up = 0
        self._snooze_timer = QTimer(self)
        self._snooze_timer.setInterval(30_000)
        self._snooze_timer.timeout.connect(self._on_snooze_tick)

        self._search_timer = QTimer(self)
        self._search_timer.setSingleShot(True)
        self._search_timer.setInterval(120)
        self._search_timer.timeout.connect(self._refresh_active_data_view)

        self._pending_review_paths: List[str] = []
        self._collapsed_history_batches: set[str] = set()
        self.store.reconcile_recovery_journal()
        self._review_notify_timer = QTimer(self)
        self._review_notify_timer.setSingleShot(True)
        self._review_notify_timer.setInterval(650)
        self._review_notify_timer.timeout.connect(self._flush_grouped_review_notification)

        self.watcher = DownloadsWatcher(
            organizer=self.organizer,
            on_organized=lambda rec: self.file_organized_signal.emit(rec),
            on_error=lambda msg: self.watcher_error_signal.emit(msg),
            on_stage=lambda st, detail: self.watcher_stage_signal.emit(st, detail),
            on_review_needed=lambda p, why: self.review_needed_signal.emit(str(p), why),
        )
        self.file_organized_signal.connect(self._on_file_organized)
        self.watcher_error_signal.connect(self._on_watcher_error)
        self.watcher_stage_signal.connect(self._on_organize_stage)
        self.review_needed_signal.connect(self._on_watcher_review_needed)

        self.setWindowTitle(__app_name__)
        self._mac_chrome_applied = False
        self.sidebar_hover_pill = SidebarHoverPill(self.palette, self)
        self.tooltip_manager = RichTooltipManager(self.palette, self)
        self._hint_badges: List[HintBadgeButton] = []
        app_inst = QApplication.instance()
        if app_inst is not None:
            app_inst.installEventFilter(self.tooltip_manager)
            hints = app_inst.styleHints() if hasattr(app_inst, "styleHints") else None
            if hints is not None and hasattr(hints, "colorSchemeChanged"):
                hints.colorSchemeChanged.connect(self._on_system_color_scheme_changed)
        self.popup_widget = AvatarNotificationWidget(self.palette, host_window=self)
        self.popup_widget.open_app_requested.connect(self._show_window)
        self.floating_folder = FloatingFolderAgentWindow(self.palette)
        self.floating_folder.place_default_or_saved(getattr(self.config, "floating_folder_pos", ""))
        self.floating_folder.command_submitted.connect(lambda txt: self.execute_agent_command(txt, from_voice=False))
        self.floating_folder.feedback_given.connect(self._on_agent_feedback)
        self.floating_folder.files_dropped.connect(self._organize_dropped_paths)
        self.floating_folder.voice_toggled.connect(self._on_voice_agent_setting_toggled)
        self.floating_folder.replies_toggled.connect(
            lambda on: self.execute_agent_command("unmute" if on else "mute")
        )
        self.floating_folder.set_replies_enabled(bool(getattr(self.config, "voice_replies_enabled", True)))
        self.floating_folder.pause_resume_requested.connect(
            lambda: (
                self._agent_learn("pause" if self.watcher.is_running else "resume"),
                self._snooze_watching(0) if self.watcher.is_running else self._resume_watching(),
            )
        )
        self.floating_folder.organize_requested.connect(lambda: (self._agent_learn("organize"), self._organize_now()))
        self.floating_folder.undo_requested.connect(lambda: (self._agent_learn("undo"), self.execute_agent_command("undo")))
        self.floating_folder.ai_organize_requested.connect(lambda: (self._agent_learn("ai organize"), self._ai_reorganize_from_agent()))
        self.floating_folder.open_app_requested.connect(lambda: (self._agent_learn("open"), self._show_window()))
        self.floating_folder.restart_requested.connect(self._relaunch_app)
        self.floating_folder.mic_settings_requested.connect(open_voice_privacy_settings)
        self.floating_folder.stop_requested.connect(self._stop_agent_work)
        self.floating_folder.position_changed.connect(self._on_floating_folder_moved)
        self.floating_folder.expanded_changed.connect(self._on_sunny_bar_expanded)
        self._agent_stop_requested = False
        self.voice_listener = VoiceCommandListener(self)
        self.voice_listener.set_pause(float(getattr(self.config, "voice_pause_secs", 1.5) or 1.5))
        self.voice_listener.command_heard.connect(lambda txt: self.execute_agent_command(txt, from_voice=True))
        # The mic stays on to catch "drop", but the UI only shows listening once you've said it
        self.voice_listener.partial_heard.connect(self._on_voice_partial)
        self.voice_listener.hearing_changed.connect(self._on_voice_hearing)
        self._voice_awake_until = 0.0
        self._doc_saved_signal.connect(self._refresh_doc_window)
        self._doc_removed_signal.connect(self._close_doc_window)
        self._ui_call_signal.connect(self._do_ui_call)
        self._agent_progress_signal.connect(self._show_agent_progress)
        self._agent_worker: Optional[_AgentWorker] = None
        self._agent_queue: List[Tuple[str, bool]] = []
        self._voice_awake_timer = QTimer(self)
        self._voice_awake_timer.setInterval(500)
        self._voice_awake_timer.timeout.connect(self._check_voice_awake)
        self.voice_listener.state_changed.connect(self._on_voice_state_changed)
        # Agent brain: rules first, local Ollama tool-calling when allowed (re-read each call
        # so Settings changes apply immediately).
        self.agent_session = AgentSession(
            self, llm=self._agent_llm, summarizer=self._agent_summarize, converse=self._agent_converse
        )
        self._refresh_learning_status()
        self.agent_speaker = AgentSpeaker(self)
        self.agent_speaker.speaking_changed.connect(
            lambda speaking: self.voice_listener.set_suppressed(speaking, self.agent_speaker.current_text)
        )
        self.agent_speaker.voice = str(getattr(self.config, "agent_voice", "") or "")
        self._agent_followup_pending = False
        self.agent_speaker.speaking_changed.connect(lambda speaking: (not speaking) and self._maybe_open_followup())
        # Clicking the folder while it's talking cuts the reply off (the mic is muted during speech)
        self.floating_folder.orb.clicked.connect(lambda: self.agent_speaker.is_speaking and self.agent_speaker.stop())
        self._agent_nudge_timer = QTimer(self)
        self._agent_nudge_timer.setInterval(20 * 60 * 1000)
        self._agent_nudge_timer.timeout.connect(self._agent_proactive_nudge)
        self._agent_nudge_timer.start()
        self._agent_recap_timer = QTimer(self)
        self._agent_recap_timer.setInterval(60 * 60 * 1000)
        self._agent_recap_timer.timeout.connect(self._agent_weekly_recap)
        self._agent_recap_timer.start()
        QTimer.singleShot(90 * 1000, self._agent_weekly_recap)
        # Understand what's inside images and documents (local models), so the agent can find by content
        from dropsort.agent.smart_index import BackgroundIndexer

        self.smart_indexer = BackgroundIndexer(self.store, self.config)
        self._smart_index_timer = QTimer(self)
        self._smart_index_timer.setInterval(20 * 60 * 1000)
        self._smart_index_timer.timeout.connect(self._run_smart_index)
        self._smart_index_timer.start()
        self._smart_index_soon = QTimer(self)
        self._smart_index_soon.setSingleShot(True)
        self._smart_index_soon.setInterval(30 * 1000)  # batch a burst of new downloads into one pass
        self._smart_index_soon.timeout.connect(self._run_smart_index)
        if os.environ.get("QT_QPA_PLATFORM") != "offscreen":
            QTimer.singleShot(45 * 1000, self._run_smart_index)
            QTimer.singleShot(8 * 1000, self._warm_up_agent_model)
            self._local_reminder_timer = QTimer(self)
            self._local_reminder_timer.setInterval(30 * 1000)
            self._local_reminder_timer.timeout.connect(self._check_local_reminders)
            self._local_reminder_timer.start()
        # System-wide push-to-talk: Ctrl+Shift+Space from any app
        self.agent_hotkey = GlobalHotkey(self)
        self.agent_hotkey.activated.connect(self._agent_push_to_talk)
        if getattr(self.config, "agent_global_hotkey", True):
            self.agent_hotkey.register()
        self._voice_pack_timer = QTimer(self)
        self._voice_pack_timer.setInterval(1500)
        self._voice_pack_timer.timeout.connect(self._poll_voice_pack_status)
        icon_name = "dropsort_icon.ico" if get_os_name() == "windows" else "dropsort_icon.png"
        icon_file = Path(__file__).resolve().parent / icon_name
        if icon_file.exists():
            self.setWindowIcon(QIcon(str(icon_file)))
        self._breakpoint: Optional[Breakpoint] = None
        self._sidebar_auto_collapsed = False
        self._screen_hooked = False
        scr = QApplication.primaryScreen()
        avail = scr.availableGeometry().size() if scr else QSize(1440, 900)
        saved = self.config.window_geometry if getattr(self.config, "remember_window_geometry", True) else ""
        self.setMinimumSize(responsive.minimum_window_size(avail))
        self.resize(responsive.initial_window_size(avail, saved))

        self._shortcut_actions: Dict[str, QAction] = {}
        self._build_ui()
        self.drop_overlay = DropOverlay(self.palette, self)
        self._build_macos_menubar()
        self._setup_shortcuts()
        self._build_tray()
        self._apply_theme()
        if getattr(self.config, "floating_folder_enabled", False) and os.environ.get("QT_QPA_PLATFORM") != "offscreen":
            self.floating_folder.show()
        if getattr(self.config, "voice_agent_enabled", False) and os.environ.get("QT_QPA_PLATFORM") != "offscreen":
            self._start_voice_with_feedback(auto_expand_on_issue=False)
        self._refresh_latest()
        self._history_dirty = True

        ensure_autostart_registered(self.config.start_at_login)
        self._refresh_autostart_status()

        QTimer.singleShot(60, self._start_background_scan)
        self._backfill_timer = QTimer(self)
        self._backfill_timer.setSingleShot(True)
        self._backfill_timer.setInterval(900)
        self._backfill_timer.timeout.connect(self._start_content_backfill)
        self._backfill_timer.start()

        # Remove expired browser links even when nothing new is being sorted
        self._browser_link_timer = QTimer(self)
        self._browser_link_timer.setInterval(10 * 60_000)
        self._browser_link_timer.timeout.connect(lambda: self.organizer.prune_browser_links(force=True))
        self._browser_link_timer.start()
        QTimer.singleShot(4000, lambda: self.organizer.prune_browser_links(force=True))

        self._coffee_day_timer = QTimer(self)
        self._coffee_day_timer.setInterval(60_000)
        self._coffee_day_timer.timeout.connect(self._check_coffee_day_rollover)
        self._coffee_day_timer.start()
        if self.config.organize_on_startup and not self._paused:
            QTimer.singleShot(300, lambda: self._run_organize_worker(respect_restoration_protection=True))
        if self.config.auto_clean_installers_days > 0:
            QTimer.singleShot(1800, self._run_auto_installer_cleanup)
        if self.config.auto_check_updates:
            QTimer.singleShot(2500, lambda: self._check_for_updates(manual=False))
        self._update_check_timer = QTimer(self)
        self._update_check_timer.setInterval(UPDATE_CHECK_INTERVAL_SECONDS * 1000)
        self._update_check_timer.timeout.connect(
            lambda: self._check_for_updates(manual=False) if self.config.auto_check_updates else None
        )
        self._update_check_timer.start()

        self._apply_watch_state()

    # ------------------------------------------------------------------ UI Setup
    def _build_ui(self) -> None:
        self.root_stack = AnimatedStackedWidget()
        self.root_stack.setObjectName("CentralRoot")
        self.setCentralWidget(self.root_stack)

        self.onboarding_view = OnboardingView(
            self.palette,
            self.config.watch_dirs if self.config.onboarding_completed else [],
            initial_name=self.config.user_name,
            initial_avatar=self.config.user_avatar,
            initial_consent=self.config.privacy_consent_accepted,
        )
        self.onboarding_view.profile_selected.connect(self._on_profile_updated)
        self.onboarding_view.consent_accepted.connect(self._on_privacy_consent_updated)
        self.onboarding_view.completed.connect(self._on_onboarding_completed)
        self.onboarding_view.cancelled.connect(self._on_manage_folders_cancelled)
        self.onboarding_view.skipped.connect(self._on_onboarding_skipped)
        if not self.config.onboarding_completed and self.config.privacy_consent_accepted:
            # Privacy was already accepted in DropSort Setup: don't ask again
            self.onboarding_view.start_after_consent()
        self.root_stack.addWidget(self.onboarding_view)

        workspace = QWidget()
        workspace.setObjectName("CentralRoot")
        shell = QHBoxLayout(workspace)
        shell.setContentsMargins(0, 0, 0, 0)
        shell.setSpacing(0)

        # Left Collapsible Navigation Rail
        self.sidebar = QWidget()
        self.sidebar.setObjectName("Sidebar")
        init_side_w = 68 if self._sidebar_collapsed else 236
        self.sidebar.setMinimumWidth(init_side_w)
        self.sidebar.setMaximumWidth(init_side_w)
        side_outer = QVBoxLayout(self.sidebar)
        side_outer.setContentsMargins(0, 0, 0, 0)
        side_outer.setSpacing(0)
        self.sidebar_scroll = QScrollArea()
        self.sidebar_scroll.setObjectName("SidebarScroll")
        self.sidebar_scroll.setWidgetResizable(True)
        self.sidebar_scroll.setFrameShape(QFrame.Shape.NoFrame)
        self.sidebar_scroll.setHorizontalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOff)
        self.sidebar_scroll.setVerticalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAsNeeded)
        self.sidebar_scroll.setStyleSheet(
            "QScrollArea#SidebarScroll, QScrollArea#SidebarScroll > QWidget > QWidget "
            "{ background: transparent; border: none; }"
            "QScrollArea#SidebarScroll QScrollBar:vertical { width: 6px; background: transparent; margin: 2px; }"
            "QScrollArea#SidebarScroll QScrollBar::handle:vertical { background: rgba(128,128,128,0.35);"
            " border-radius: 3px; min-height: 24px; }"
            "QScrollArea#SidebarScroll QScrollBar::add-line, QScrollArea#SidebarScroll QScrollBar::sub-line"
            " { height: 0px; }"
        )
        self.sidebar_body = QWidget()
        self.sidebar_body.setObjectName("SidebarBody")
        self.sidebar_scroll.setWidget(self.sidebar_body)
        side_outer.addWidget(self.sidebar_scroll)
        side = QVBoxLayout(self.sidebar_body)
        side_top = 42 if get_os_name() == "macos" else 18
        side.setContentsMargins(14, side_top, 14, 16)
        side.setSpacing(4)

        self.brand_row = QHBoxLayout()
        self.brand_row.setContentsMargins(2, 0, 0, 8)
        self.brand_row.setSpacing(9)
        self.logo_lbl = QLabel()
        self.logo_lbl.setFixedSize(28, 28)
        self.logo_lbl.setAlignment(Qt.AlignmentFlag.AlignCenter)
        self.brand_row.addWidget(self.logo_lbl)

        self.brand_title_lbl = QLabel(__app_name__)
        self.brand_title_lbl.setObjectName("BrandTitle")
        self.brand_row.addWidget(self.brand_title_lbl)
        self.brand_spacer = QWidget()
        self.brand_spacer.setSizePolicy(QSizePolicy.Policy.Expanding, QSizePolicy.Policy.Preferred)
        self.brand_spacer.setStyleSheet("background: transparent;")
        self.brand_row.addWidget(self.brand_spacer)

        self.sidebar_toggle_btn = QPushButton()
        self.sidebar_toggle_btn.setObjectName("SidebarToggleBtn")
        self.sidebar_toggle_btn.setFixedSize(30, 30)
        self.sidebar_toggle_btn.setIconSize(QSize(14, 14))
        self.sidebar_toggle_btn.setProperty("hover_label", "Expand sidebar")
        self.sidebar_toggle_btn.installEventFilter(self)
        self.sidebar_toggle_btn.setCursor(Qt.CursorShape.PointingHandCursor)
        self.sidebar_toggle_btn.clicked.connect(self._toggle_sidebar)
        self.brand_row.addWidget(self.sidebar_toggle_btn)
        side.addLayout(self.brand_row)
        side.addSpacing(4)

        self.views_heading = QLabel("MENU")
        self.views_heading.setObjectName("SidebarHeading")
        side.addWidget(self.views_heading)

        self.nav_buttons: List[QPushButton] = []
        nav_specs = [
            ("Latest", "latest", 0, "Latest — Newest organized files appear first"),
            ("Preview", "preview", 1, "Preview — Review, select, or ignore pending files"),
            ("History", "history", 2, "History — Chronological timeline & batch undo"),
            ("Analytics", "analytics", 3, "Analytics — Storage sorted, trends, and category insights"),
            ("Rules", "rules", 4, "Rules — Customize PDF topics, filename rules & extensions"),
            ("Settings", "settings", 5, "Settings — Folders, safety, Trash policy & local AI"),
        ]
        for label, icon_name, idx, tip in nav_specs[:4]:
            btn = QPushButton(f" {label}")
            btn.setObjectName("NavBtn")
            btn.setIconSize(QSize(17, 17))
            btn.setProperty("icon_name", icon_name)
            btn.setProperty("full_label", label)
            btn.setProperty("hover_label", label)
            btn.installEventFilter(self)
            btn.setToolTip(tip)
            btn.setCursor(Qt.CursorShape.PointingHandCursor)
            btn.clicked.connect(lambda checked=False, i=idx: self._switch_page(i))
            if idx == 1:
                badge_lay = QHBoxLayout(btn)
                badge_lay.setContentsMargins(0, 0, 8, 0)
                badge_lay.addStretch()
                self.preview_count_badge = QLabel("")
                self.preview_count_badge.setObjectName("NavCountBadge")
                self.preview_count_badge.setAlignment(Qt.AlignmentFlag.AlignCenter)
                self.preview_count_badge.setAttribute(Qt.WidgetAttribute.WA_TransparentForMouseEvents)
                self.preview_count_badge.setVisible(False)
                badge_lay.addWidget(self.preview_count_badge)
            side.addWidget(btn)
            self.nav_buttons.append(btn)

        side.addSpacing(8)
        self.div_folders = QFrame()
        self.div_folders.setObjectName("SidebarDivider")
        side.addWidget(self.div_folders)
        side.addSpacing(8)

        folders_hdr_row = QHBoxLayout()
        folders_hdr_row.setContentsMargins(0, 0, 0, 4)
        folders_hdr_row.setSpacing(4)
        self.folders_heading = QLabel("FOLDERS")
        self.folders_heading.setObjectName("SidebarHeading")
        folders_hdr_row.addWidget(self.folders_heading)
        self.folders_spacer = QWidget()
        self.folders_spacer.setSizePolicy(QSizePolicy.Policy.Expanding, QSizePolicy.Policy.Preferred)
        self.folders_spacer.setStyleSheet("background: transparent;")
        folders_hdr_row.addWidget(self.folders_spacer)
        side.addLayout(folders_hdr_row)

        self.folders_card = QWidget()
        self.folders_card.setObjectName("SidebarFoldersCard")
        self.folders_card.setAttribute(Qt.WidgetAttribute.WA_StyledBackground, True)
        self.folders_card.setProperty("collapsed", "true" if self._sidebar_collapsed else "false")
        self.folders_card_layout = QVBoxLayout(self.folders_card)
        if self._sidebar_collapsed:
            self.folders_card_layout.setContentsMargins(0, 6, 0, 6)
        else:
            self.folders_card_layout.setContentsMargins(6, 6, 6, 8)
        self.folders_card_layout.setSpacing(6)

        self.sidebar_folders_layout = QVBoxLayout()
        self.sidebar_folders_layout.setContentsMargins(0, 0, 0, 0)
        self.sidebar_folders_layout.setSpacing(3)
        self.folders_card_layout.addLayout(self.sidebar_folders_layout)

        self.side_add_btn = QPushButton("+ Add folder")
        self.side_add_btn.setObjectName("SidebarAddBtn")
        self.side_add_btn.setProperty("hover_label", "Add folder")
        self.side_add_btn.installEventFilter(self)
        self.side_add_btn.setToolTip("Add a new folder to watch and organize")
        self.side_add_btn.setCursor(Qt.CursorShape.PointingHandCursor)
        self.side_add_btn.clicked.connect(self._quick_add_folder)
        self.folders_card_layout.addWidget(self.side_add_btn, alignment=Qt.AlignmentFlag.AlignCenter)
        side.addWidget(self.folders_card)
        side.addStretch()

        self.div_footer = QFrame()
        self.div_footer.setObjectName("SidebarDivider")
        side.addWidget(self.div_footer)
        side.addSpacing(6)

        for label, icon_name, idx, tip in nav_specs[4:]:
            btn = QPushButton(f" {label}")
            btn.setObjectName("NavBtn")
            btn.setIconSize(QSize(17, 17))
            btn.setProperty("icon_name", icon_name)
            btn.setProperty("full_label", label)
            btn.setProperty("hover_label", label)
            btn.installEventFilter(self)
            btn.setToolTip(tip)
            btn.setCursor(Qt.CursorShape.PointingHandCursor)
            btn.clicked.connect(lambda checked=False, i=idx: self._switch_page(i))
            side.addWidget(btn)
            self.nav_buttons.append(btn)

        side.addSpacing(4)
        self.coffee_btn = QPushButton(" Buy coffee")
        self.coffee_btn.setObjectName("NavBtn")
        self.coffee_btn.setIconSize(QSize(17, 17))
        self.coffee_btn.setProperty("hover_label", "Buy coffee")
        self.coffee_btn.installEventFilter(self)
        self.coffee_btn.setCursor(Qt.CursorShape.PointingHandCursor)
        self.coffee_btn.clicked.connect(self._open_coffee_studio)
        coffee_badge_lay = QHBoxLayout(self.coffee_btn)
        coffee_badge_lay.setContentsMargins(0, 0, 8, 0)
        coffee_badge_lay.addStretch()
        self.coffee_count_badge = QLabel("")
        self.coffee_count_badge.setObjectName("FolderCountBadge")
        self.coffee_count_badge.setAttribute(Qt.WidgetAttribute.WA_TransparentForMouseEvents)
        self.coffee_count_badge.setVisible(False)
        coffee_badge_lay.addWidget(self.coffee_count_badge)
        # "Buy coffee" is hidden for now; the widget is kept (not in the layout) so the
        # support flow can return by adding it back here.
        self.coffee_btn.setParent(self.sidebar_body)
        self.coffee_btn.hide()

        side.addSpacing(6)
        self.profile_btn = QPushButton()
        self.profile_btn.setObjectName("SidebarProfileBtn")
        self.profile_btn.setIconSize(QSize(24, 24))
        self.profile_btn.setProperty("hover_label", "Profile & Settings")
        self.profile_btn.installEventFilter(self)
        self.profile_btn.setCursor(Qt.CursorShape.PointingHandCursor)
        self.profile_btn.clicked.connect(lambda: self._switch_page(5))
        side.addWidget(self.profile_btn)

        self.creators_footer_lbl = QLabel(f"Created by {__creators__}")
        self.creators_footer_lbl.setObjectName("SidebarCredits")
        self.creators_footer_lbl.setAlignment(Qt.AlignmentFlag.AlignCenter)
        self.creators_footer_lbl.setToolTip(f"{__app_name__} — Created by {__creators__}")
        self.creators_footer_lbl.setVisible(not self._sidebar_collapsed)
        side.addWidget(self.creators_footer_lbl)

        shell.addWidget(self.sidebar)

        # Main Canvas
        main_col = QWidget()
        main_layout = QVBoxLayout(main_col)
        main_layout.setContentsMargins(28, 22, 28, 18)
        main_layout.setSpacing(16)

        # Pinned Yellow Glossy Update Banner (shown when update deferred via 'Later')
        self.update_banner = UpdatePinnedBanner(self.palette)
        self.update_banner.update_clicked.connect(self._apply_pending_update)
        main_layout.addWidget(self.update_banner)

        # Skydive-style status: the window names what DropSort is doing right now.
        self.sky_bar = QFrame()
        self.sky_bar.setObjectName("DropSortSkyBar")
        self.sky_bar.setFixedHeight(46)
        sky_lay = QHBoxLayout(self.sky_bar)
        sky_lay.setContentsMargins(8, 7, 14, 7)
        sky_lay.setSpacing(10)
        sky_lay.setAlignment(Qt.AlignmentFlag.AlignVCenter)
        self.sky_icon = QLabel()
        self.sky_icon.setFixedSize(32, 32)
        self.sky_icon.setAlignment(Qt.AlignmentFlag.AlignCenter)
        sky_lay.addWidget(self.sky_icon)
        self.sky_state = QLabel("Watching")
        self.sky_state.setObjectName("DropSortSkyState")
        self.sky_state.setAlignment(Qt.AlignmentFlag.AlignVCenter | Qt.AlignmentFlag.AlignLeft)
        self.sky_state.setFixedHeight(32)
        sky_lay.addWidget(self.sky_state, 0, Qt.AlignmentFlag.AlignVCenter)
        self.sky_step = QLabel("· Latest")
        self.sky_step.setObjectName("DropSortSkyStep")
        self.sky_step.setAlignment(Qt.AlignmentFlag.AlignVCenter | Qt.AlignmentFlag.AlignLeft)
        self.sky_step.setFixedHeight(32)
        sky_lay.addWidget(self.sky_step, 1, Qt.AlignmentFlag.AlignVCenter)
        self._sky_working = ""
        self.sky_bar.setMinimumWidth(320)
        self.sky_bar.setMaximumWidth(460)
        sky_row = QHBoxLayout()
        sky_row.setContentsMargins(0, 0, 0, 0)
        sky_row.addStretch(1)
        sky_row.addWidget(self.sky_bar)
        sky_row.addStretch(1)
        main_layout.addLayout(sky_row)
        self.sky_bar.setAttribute(Qt.WidgetAttribute.WA_Hover, True)
        self.sky_bar.setCursor(Qt.CursorShape.PointingHandCursor)
        self.sky_bar.setToolTip("Open Sunny")
        self.sky_bar.installEventFilter(self)
        self.sky_state.setCursor(Qt.CursorShape.PointingHandCursor)
        self.sky_step.setCursor(Qt.CursorShape.PointingHandCursor)
        self.sky_icon.setCursor(Qt.CursorShape.PointingHandCursor)
        self._style_sky_bar()

        # Top Command Bar
        top_bar = QHBoxLayout()
        top_bar.setSpacing(10)

        self.search_bar = GoogleSearchBar(
            self.palette,
            f"Search files, contents, or history… ({shortcut_label('find')})",
        )
        self.search_bar.textChanged.connect(self._on_search_changed)
        top_bar.addWidget(self.search_bar, stretch=1)

        self.status_badge = StatusBadge(self.palette)
        self.status_badge.hide()
        top_bar.addWidget(self.status_badge)

        self.toggle_watch_btn = QPushButton()
        self.toggle_watch_btn.setObjectName("IconCircleBtn")
        self.toggle_watch_btn.setFixedSize(34, 34)
        self.toggle_watch_btn.setIconSize(QSize(18, 18))
        self.toggle_watch_btn.setToolTip("Pause / Snooze or Resume watching")
        self.toggle_watch_btn.setCursor(Qt.CursorShape.PointingHandCursor)
        self.toggle_watch_btn.clicked.connect(self._on_pause_btn_clicked)
        top_bar.addWidget(self.toggle_watch_btn)

        self.undo_last_btn = QPushButton("Undo last")
        self.undo_last_btn.setObjectName("TextBtn")
        self.undo_last_btn.setCursor(Qt.CursorShape.PointingHandCursor)
        self.undo_last_btn.setToolTip("Undo the last action, one file, or reset a folder")
        self.undo_last_btn.clicked.connect(self._on_undo_btn_clicked)
        top_bar.addWidget(self.undo_last_btn)

        self.theme_toggle_btn = QPushButton()
        self.theme_toggle_btn.setObjectName("IconCircleBtn")
        self.theme_toggle_btn.setFixedSize(34, 34)
        self.theme_toggle_btn.setIconSize(QSize(18, 18))
        self.theme_toggle_btn.setToolTip("Switch Light / Dark theme (right-click for Match system)")
        self.theme_toggle_btn.setCursor(Qt.CursorShape.PointingHandCursor)
        self.theme_toggle_btn.setContextMenuPolicy(Qt.ContextMenuPolicy.CustomContextMenu)
        self.theme_toggle_btn.customContextMenuRequested.connect(self._open_theme_menu)
        self.theme_toggle_btn.clicked.connect(self._toggle_theme_quick)
        top_bar.addWidget(self.theme_toggle_btn)

        self.workspace_hint_btn = HintBadgeButton(
            "Smart DropSort Tips",
            "Drop files anywhere to preview and organize locally, or hover controls for instant tips.",
            self.palette,
        )
        self._hint_badges.append(self.workspace_hint_btn)
        top_bar.addWidget(self.workspace_hint_btn)
        main_layout.addLayout(top_bar)

        # Animated Progress Strip
        self.progress_strip = ProgressStrip(self.palette)
        self.progress_strip.set_status_callback(self._on_sky_progress)
        main_layout.addWidget(self.progress_strip)

        # Page Header
        hdr = QHBoxLayout()
        hdr.setContentsMargins(0, 2, 0, 2)
        hdr.setSpacing(12)

        self.desk_avatar_btn = QPushButton()
        self.desk_avatar_btn.setFixedSize(38, 38)
        self.desk_avatar_btn.setIconSize(QSize(30, 30))
        self.desk_avatar_btn.setCursor(Qt.CursorShape.PointingHandCursor)
        self.desk_avatar_btn.setToolTip("Your DropSort avatar — click to customize")
        self.desk_avatar_btn.clicked.connect(lambda: self._switch_page(5))
        # Sidebar profile_btn is the single clear profile affordance; keep desk_avatar_btn synced off-bar
        self.desk_avatar_btn.hide()
        hdr.addWidget(self.desk_avatar_btn)

        hdr_text = QVBoxLayout()
        hdr_text.setSpacing(2)
        self.page_title = QLabel("Latest")
        self.page_title.setObjectName("SectionTitle")
        self.page_subtitle = ElidedLabel("Newest organized files across your folders appear first.")
        self.page_subtitle.setObjectName("SectionSub")
        hdr_text.addWidget(self.page_title)
        hdr_text.addWidget(self.page_subtitle)
        hdr.addLayout(hdr_text, stretch=1)

        self.manage_folders_btn = QPushButton("Manage folders")
        self.manage_folders_btn.setObjectName("OutlinedBtn")
        self.manage_folders_btn.setCursor(Qt.CursorShape.PointingHandCursor)
        self.manage_folders_btn.clicked.connect(self._reopen_folder_picker)
        self.manage_folders_btn.setProperty("full_label", "Manage folders")
        self.manage_folders_btn.setProperty("icon_name", "folder")
        hdr.addWidget(self.manage_folders_btn)

        self.open_dl_btn = QPushButton("Open folder")
        self.open_dl_btn.setObjectName("OutlinedBtn")
        self.open_dl_btn.setCursor(Qt.CursorShape.PointingHandCursor)
        self.open_dl_btn.clicked.connect(self._open_active_folder)
        self.open_dl_btn.setProperty("full_label", "Open folder")
        self.open_dl_btn.setProperty("icon_name", "open")
        hdr.addWidget(self.open_dl_btn)

        self.fab_btn = PrimaryActionButton("Organize now", "organize", self.palette)
        self.fab_btn.setSizePolicy(QSizePolicy.Policy.Preferred, QSizePolicy.Policy.Fixed)
        self.fab_btn.setMinimumWidth(148)
        self.fab_btn.setMaximumWidth(260)
        self.fab_btn.setToolTip("Organize pending files across all watched folders")
        self.fab_btn.clicked.connect(self._organize_now)
        hdr.addWidget(self.fab_btn)
        main_layout.addLayout(hdr)

        # Stacked Pages (animated)
        self.pages = AnimatedStackedWidget()
        self.pages.addWidget(self._build_latest_page())
        self.pages.addWidget(self._build_dry_run_page())
        self.pages.addWidget(self._build_history_page())
        self.analytics_page = AnalyticsPage(
            palette=self.palette,
            on_reveal=reveal_in_file_manager,
            on_export_notice=lambda m: self._show_toast(m),
            on_open_duplicates=self._review_global_duplicates,
            on_open_ai_settings=lambda: self._switch_page(5),
            on_open_rules=lambda: self._switch_page(4),
            on_organize_now=self._organize_now,
            on_record_report=self._record_analytics_report,
            on_remove_report=self._remove_analytics_report,
        )
        saved_tab = int(getattr(self.config, "analytics_active_tab", 0))
        self.analytics_page.set_active_tab(saved_tab, emit_signal=False)
        saved_days = int(getattr(self.config, "analytics_period_days", 14))
        p_idx = self.analytics_page.period_combo.findData(saved_days)
        if p_idx >= 0:
            self.analytics_page.period_combo.setCurrentIndex(p_idx)
        self.analytics_page.tab_changed.connect(self._on_analytics_tab_changed)
        self.analytics_page.filters_changed.connect(self._on_analytics_filters_changed)
        self.analytics_page.drill_requested.connect(self._on_analytics_drill)
        self.pages.addWidget(self.analytics_page)
        self.pages.addWidget(build_rules_page(self))
        self.pages.addWidget(build_settings_page(self))
        main_layout.addWidget(self.pages, stretch=1)

        # Floating Toast Banner (centered at bottom)
        toast_row = QHBoxLayout()
        toast_row.addStretch()
        self.toast = ToastBanner(self.palette)
        toast_row.addWidget(self.toast)
        toast_row.addStretch()
        main_layout.addLayout(toast_row)

        shell.addWidget(main_col, stretch=1)
        self.root_stack.addWidget(workspace)
        self.root_stack.setCurrentIndex(1 if self.config.onboarding_completed else 0)
        self._refresh_nav_styles()

    def _build_latest_page(self) -> QWidget:
        page = QWidget()
        layout = QVBoxLayout(page)
        layout.setContentsMargins(0, 0, 0, 0)
        layout.setSpacing(14)

        # Summary Metric Tiles (scoped cleanly to Latest only)
        tiles_row = QHBoxLayout()
        tiles_row.setSpacing(14)
        self.tile_organized = StatTile("Organized files", "#0B7A4B", self.palette, clickable=True, icon_name="latest", compact=True)
        self.tile_organized.clicked.connect(lambda: self._switch_page(2))
        self.tile_pending = StatTile("Pending to sort", "#1680FB", self.palette, clickable=True, icon_name="preview", compact=True)
        self.tile_pending.clicked.connect(lambda: self._switch_page(1))
        self.tile_folders = StatTile("Watched folders", "#F24E1E", self.palette, clickable=True, icon_name="folder", compact=True)
        self.tile_folders.clicked.connect(self._reopen_folder_picker)
        tiles_row.addWidget(self.tile_organized, stretch=1)
        tiles_row.addWidget(self.tile_pending, stretch=1)
        tiles_row.addWidget(self.tile_folders, stretch=1)
        layout.addLayout(tiles_row)

        self.chips_bar_widget = QWidget()
        self.chips_bar_widget.setObjectName("ChipsBar")
        self.chips_bar_widget.setSizePolicy(QSizePolicy.Policy.Ignored, QSizePolicy.Policy.Preferred)
        chips_bar = QHBoxLayout(self.chips_bar_widget)
        chips_bar.setContentsMargins(0, 0, 0, 0)
        chips_bar.setSpacing(8)
        self._overflow_chip_cats: List[str] = []
        self.chips_row = QHBoxLayout()
        self.chips_row.setContentsMargins(0, 0, 0, 0)
        self.chips_row.setSpacing(7)
        self.chip_buttons: Dict[str, QPushButton] = {}
        for cat in self._primary_chip_categories():
            btn = ChipButton(cat)
            btn.clicked.connect(lambda checked=False, c=cat: self._select_category_filter(c))
            self.chips_row.addWidget(btn)
            self.chip_buttons[cat] = btn
        chips_bar.addLayout(self.chips_row)

        self.more_chips_popup = FloatingDropdownPopup(self.palette, parent=self)
        self.more_chips_popup.item_selected.connect(self._on_more_chip_selected)
        self.more_chips_btn = ChipButton("More ›")
        self.more_chips_btn.setProperty("active", "false")
        self.more_chips_btn.setIconSize(QSize(14, 14))
        self.more_chips_btn.setCursor(Qt.CursorShape.PointingHandCursor)
        self.more_chips_btn.setToolTip("Show more folders & create a new folder")
        self.more_chips_btn.clicked.connect(self._open_more_chips_menu)
        chips_bar.addWidget(self.more_chips_btn)
        chips_bar.addStretch(1)

        self.latest_view_feed_btn = ChipButton("Feed")
        self.latest_view_feed_btn.setProperty("active", "true")
        self.latest_view_feed_btn.setCursor(Qt.CursorShape.PointingHandCursor)
        self.latest_view_feed_btn.clicked.connect(lambda: self._set_latest_view_mode("feed"))
        chips_bar.addWidget(self.latest_view_feed_btn, alignment=Qt.AlignmentFlag.AlignVCenter)

        self.latest_view_table_btn = ChipButton("Table")
        self.latest_view_table_btn.setProperty("active", "false")
        self.latest_view_table_btn.setCursor(Qt.CursorShape.PointingHandCursor)
        self.latest_view_table_btn.clicked.connect(lambda: self._set_latest_view_mode("table"))
        chips_bar.addWidget(self.latest_view_table_btn, alignment=Qt.AlignmentFlag.AlignVCenter)
        layout.addWidget(self.chips_bar_widget)
        # Chips that don't fit move into "More ›" instead of being clipped
        self._chips_watcher = ResizeWatcher(self.chips_bar_widget, lambda _w: self._reflow_chips())

        self.latest_sheet = QFrame()
        self.latest_sheet.setObjectName("SurfaceSheet")
        sheet_layout = QVBoxLayout(self.latest_sheet)
        sheet_layout.setContentsMargins(0, 0, 0, 0)
        sheet_layout.setSpacing(0)

        self.latest_tbl_hdr = QFrame()
        self.latest_tbl_hdr.setObjectName("TableHeader")
        th_lay = QHBoxLayout(self.latest_tbl_hdr)
        th_lay.setContentsMargins(20, 11, 18, 11)
        th_lay.setSpacing(14)

        spacer_icon = QLabel()
        spacer_icon.setFixedWidth(24)
        th_lay.addWidget(spacer_icon)

        for text, stretch, width, align in (
            ("File", 3, 0, Qt.AlignmentFlag.AlignLeft),
            ("Destination", 2, 185, Qt.AlignmentFlag.AlignLeft),
            ("Size", 0, 64, Qt.AlignmentFlag.AlignRight),
            ("Sorted", 0, 68, Qt.AlignmentFlag.AlignRight),
            ("", 0, 94, Qt.AlignmentFlag.AlignRight),
        ):
            lbl = QLabel(text)
            lbl.setObjectName("ColHeader")
            lbl.setAlignment(align | Qt.AlignmentFlag.AlignVCenter)
            if width and not stretch:
                lbl.setFixedWidth(width)
            elif width:
                lbl.setMinimumWidth(width)
            if stretch:
                th_lay.addWidget(lbl, stretch=stretch)
            else:
                th_lay.addWidget(lbl)
        sheet_layout.addWidget(self.latest_tbl_hdr)

        self.latest_body_stack = QStackedWidget()
        self.latest_list_view = LatestListView(self.palette)
        self.latest_list_view.open_requested.connect(open_file)
        self.latest_list_view.reveal_requested.connect(reveal_in_file_manager)
        self.latest_list_view.undo_requested.connect(self._undo_move)
        self.latest_list_view.move_menu_requested.connect(self._open_move_menu_for_record)
        self.latest_list_view.context_menu_requested.connect(self._open_latest_context_menu)
        self.latest_list_view.details_requested.connect(self._open_file_details)
        self.latest_body_stack.addWidget(self.latest_list_view)

        # Clean empty state
        empty_clean = QWidget()
        ec_lay = QVBoxLayout(empty_clean)
        ec_lay.setContentsMargins(32, 42, 32, 42)
        ec_lay.setSpacing(10)
        ec_lay.setAlignment(Qt.AlignmentFlag.AlignCenter)
        self.latest_empty_logo = AnimatedLogoWidget(self.palette)
        ec_lay.addWidget(self.latest_empty_logo, alignment=Qt.AlignmentFlag.AlignCenter)
        self.latest_empty_title = QLabel("Everything is ready")
        self.latest_empty_title.setAlignment(Qt.AlignmentFlag.AlignCenter)
        self.latest_empty_hint = QLabel(
            "New files in watched folders sort automatically — or drag & drop files or folders anywhere onto DropSort."
        )
        self.latest_empty_hint.setAlignment(Qt.AlignmentFlag.AlignCenter)
        self.latest_empty_hint.setWordWrap(True)
        self.latest_empty_hint.setMaximumWidth(440)
        cta = QPushButton("Organize folders now")
        cta.setObjectName("PrimaryBtn")
        cta.setCursor(Qt.CursorShape.PointingHandCursor)
        cta.clicked.connect(self._organize_now)
        ec_lay.addWidget(self.latest_empty_title)
        ec_lay.addWidget(self.latest_empty_hint)
        ec_lay.addSpacing(4)
        ec_lay.addWidget(cta, alignment=Qt.AlignmentFlag.AlignCenter)
        self.latest_body_stack.addWidget(empty_clean)
        # On short windows drop the illustration rather than overlapping the text
        self._empty_watcher = ResizeWatcher(
            empty_clean, lambda w: self._fit_empty_state(w, self.latest_empty_logo)
        )

        # No-search-match empty state
        empty_nomatch = QWidget()
        en_lay = QVBoxLayout(empty_nomatch)
        en_lay.setContentsMargins(32, 52, 32, 52)
        en_lay.setAlignment(Qt.AlignmentFlag.AlignCenter)
        self.latest_nomatch_title = QLabel("No matching files found")
        self.latest_nomatch_title.setAlignment(Qt.AlignmentFlag.AlignCenter)
        self.latest_nomatch_hint = QLabel("Try clearing the search query, category chip, or folder filter.")
        self.latest_nomatch_hint.setAlignment(Qt.AlignmentFlag.AlignCenter)
        en_lay.addWidget(self.latest_nomatch_title)
        en_lay.addWidget(self.latest_nomatch_hint)
        self.latest_body_stack.addWidget(empty_nomatch)

        sheet_layout.addWidget(self.latest_body_stack, stretch=1)

        self.latest_table = FilterableDataTable(
            columns=[
                TableColumn("name", "File", sortable=True, stretch=3, kind="name"),
                TableColumn("category", "Category", sortable=True, stretch=2),
                TableColumn("status", "Status", sortable=True, width=106, stretch=0, kind="status"),
                TableColumn("folder", "Folder", sortable=True, stretch=1),
                TableColumn("date", "Sorted", sortable=True, width=104, stretch=0),
                TableColumn("actions", "Actions", sortable=False, width=136, stretch=0, kind="actions"),
            ],
            palette=self.palette,
            item_noun="files",
            search_placeholder="Search table files…",
            cta_label="+ Organize now",
            bulk_label="Undo selected",
        )
        self.latest_table.action_triggered.connect(self._on_latest_table_action)
        self.latest_table.context_menu_requested.connect(
            lambda rid, pos: self._open_latest_context_menu(int(rid), pos) if str(rid).isdigit() else None
        )
        self.latest_table.bulk_action_triggered.connect(self._on_latest_table_bulk_undo)
        self.latest_table.cta_triggered.connect(self._organize_now)

        self.latest_mode_stack = QStackedWidget()
        self.latest_mode_stack.addWidget(self.latest_sheet)
        self.latest_mode_stack.addWidget(self.latest_table)
        layout.addWidget(self.latest_mode_stack, stretch=1)
        return page

    def _build_dry_run_page(self) -> QWidget:
        page = QWidget()
        layout = QVBoxLayout(page)
        layout.setContentsMargins(0, 0, 0, 0)
        layout.setSpacing(10)

        top_bar = QHBoxLayout()
        self.dry_run_summary = QLabel("Scanning folders...")
        self.dry_run_summary.setObjectName("SectionSub")
        self.dry_run_summary.setMinimumWidth(0)
        self.dry_run_summary.setSizePolicy(QSizePolicy.Policy.Ignored, QSizePolicy.Policy.Preferred)
        top_bar.addWidget(self.dry_run_summary, stretch=1)

        self.select_all_btn = QPushButton("Select all")
        self.select_all_btn.setObjectName("TextBtn")
        self.select_all_btn.setCursor(Qt.CursorShape.PointingHandCursor)
        self.select_all_btn.clicked.connect(self._toggle_select_all_preview)
        top_bar.addWidget(self.select_all_btn)

        self.trash_selected_btn = QPushButton("Trash selected")
        self.trash_selected_btn.setObjectName("OutlinedBtn")
        self.trash_selected_btn.setToolTip("Move checked files to OS Trash (asks confirmation first)")
        self.trash_selected_btn.setCursor(Qt.CursorShape.PointingHandCursor)
        self.trash_selected_btn.clicked.connect(self._trash_selected_preview)
        top_bar.addWidget(self.trash_selected_btn)

        rescan_btn = QPushButton("Rescan")
        rescan_btn.setObjectName("OutlinedBtn")
        rescan_btn.setCursor(Qt.CursorShape.PointingHandCursor)
        rescan_btn.clicked.connect(self._start_background_scan)
        top_bar.addWidget(rescan_btn)

        self.ai_reorg_btn = QPushButton("AI Organize…")
        self.ai_reorg_btn.setObjectName("OutlinedBtn")
        self.ai_reorg_btn.setToolTip("Use local Ollama AI to cluster a messy folder into clean nested subfolders")
        self.ai_reorg_btn.setCursor(Qt.CursorShape.PointingHandCursor)
        self.ai_reorg_btn.clicked.connect(self._ai_reorganize_folder_dialog)
        top_bar.addWidget(self.ai_reorg_btn)

        self.apply_selected_btn = QPushButton("Organize selected")
        self.apply_selected_btn.setObjectName("PrimaryBtn")
        self.apply_selected_btn.setCursor(Qt.CursorShape.PointingHandCursor)
        self.apply_selected_btn.clicked.connect(self._organize_selected_preview)
        top_bar.addWidget(self.apply_selected_btn)
        layout.addLayout(top_bar)

        self.preview_issues_banner = QFrame()
        self.preview_issues_banner.setObjectName("PreviewIssuesBanner")
        pib_lay = QHBoxLayout(self.preview_issues_banner)
        pib_lay.setContentsMargins(14, 10, 14, 10)
        pib_lay.setSpacing(10)
        self.preview_issues_lbl = QLabel("")
        self.preview_issues_lbl.setWordWrap(True)
        pib_lay.addWidget(self.preview_issues_lbl, stretch=1)
        self.preview_quick_fix_btn = QPushButton("Retry")
        self.preview_quick_fix_btn.setObjectName("PrimaryBtn")
        self.preview_quick_fix_btn.setCursor(Qt.CursorShape.PointingHandCursor)
        self.preview_quick_fix_btn.clicked.connect(self._run_top_preview_issue_fix)
        self.preview_quick_fix_btn.hide()
        pib_lay.addWidget(self.preview_quick_fix_btn)
        self.preview_issues_btn = QPushButton("Resolve issues…")
        self.preview_issues_btn.setObjectName("OutlinedBtn")
        self.preview_issues_btn.setCursor(Qt.CursorShape.PointingHandCursor)
        self.preview_issues_btn.clicked.connect(self._open_needs_attention)
        pib_lay.addWidget(self.preview_issues_btn)
        self.preview_issues_banner.hide()
        layout.addWidget(self.preview_issues_banner)

        sheet = QFrame()
        sheet.setObjectName("SurfaceSheet")
        sheet_layout = QVBoxLayout(sheet)
        sheet_layout.setContentsMargins(0, 0, 0, 0)
        sheet_layout.setSpacing(0)

        tbl_hdr = QFrame()
        tbl_hdr.setObjectName("TableHeader")
        th_lay = QHBoxLayout(tbl_hdr)
        th_lay.setContentsMargins(20, 11, 18, 11)
        th_lay.setSpacing(12)
        sp_chk = QLabel()
        sp_chk.setFixedWidth(20)
        th_lay.addWidget(sp_chk)
        sp_icon = QLabel()
        sp_icon.setFixedWidth(22)
        th_lay.addWidget(sp_icon)
        for text, stretch, width, align in (
            ("Pending file", 3, 0, Qt.AlignmentFlag.AlignLeft),
            ("Planned destination", 2, 175, Qt.AlignmentFlag.AlignLeft),
            ("Size", 0, 68, Qt.AlignmentFlag.AlignRight),
            ("", 0, 56, Qt.AlignmentFlag.AlignRight),
        ):
            lbl = QLabel(text)
            lbl.setObjectName("ColHeader")
            lbl.setAlignment(align | Qt.AlignmentFlag.AlignVCenter)
            if width and not stretch:
                lbl.setFixedWidth(width)
            elif width:
                lbl.setMinimumWidth(width)
            if stretch:
                th_lay.addWidget(lbl, stretch=stretch)
            else:
                th_lay.addWidget(lbl)
        sheet_layout.addWidget(tbl_hdr)

        self.preview_body_stack = QStackedWidget()
        self.preview_list_view = PreviewListView(self.palette)
        self.preview_list_view.ignore_requested.connect(self._ignore_filename)
        self.preview_list_view.selection_changed.connect(self._update_preview_selection_count)
        self.preview_list_view.edit_plan_requested.connect(self._open_plan_review_dialog)
        self.preview_list_view.fix_approve_requested.connect(self._inline_fix_approve_plan)
        self.preview_list_view.edit_dest_requested.connect(self._open_plan_review_dialog)
        self.preview_list_view.context_menu_requested.connect(self._open_preview_context_menu)
        self.preview_body_stack.addWidget(self.preview_list_view)

        preview_empty = QWidget()
        pe_lay = QVBoxLayout(preview_empty)
        pe_lay.setContentsMargins(32, 56, 32, 56)
        self.preview_empty_lbl = QLabel("No pending files — everything is clean.")
        self.preview_empty_lbl.setAlignment(Qt.AlignmentFlag.AlignCenter)
        pe_lay.addWidget(self.preview_empty_lbl)
        self.preview_body_stack.addWidget(preview_empty)

        sheet_layout.addWidget(self.preview_body_stack, stretch=1)

        layout.addWidget(sheet, stretch=1)
        self._update_preview_selection_count()  # nothing scanned yet: selection actions start disabled
        return page

    def _build_history_page(self) -> QWidget:
        page = QWidget()
        layout = QVBoxLayout(page)
        layout.setContentsMargins(0, 0, 0, 0)
        layout.setSpacing(10)

        filter_row = QHBoxLayout()
        filter_row.setContentsMargins(0, 0, 0, 0)
        filter_row.setSpacing(8)
        self.history_status_btns: Dict[str, QPushButton] = {}
        self.history_chip_bar = ChipBar(self.palette)
        for key, label in (
            ("all", "All activity"),
            ("sorted", "Sorted"),
            ("restored", "Restored"),
            ("renamed", "Renamed"),
            ("issues", "Issues"),
            ("trashed", "Trashed"),
        ):
            btn = ChipButton(label)
            btn.clicked.connect(lambda checked=False, k=key: self._select_history_status(k))
            self.history_chip_bar.add_chip(btn)
            self.history_status_btns[key] = btn
        filter_row.addWidget(self.history_chip_bar, stretch=3)
        filter_row.addSpacing(8)
        # Takes the free space and elides, so the buttons never get squeezed
        self.history_summary_lbl = FittingLabel()
        self.history_summary_lbl.setObjectName("SectionSub")
        self.history_summary_lbl.setAlignment(Qt.AlignmentFlag.AlignRight | Qt.AlignmentFlag.AlignVCenter)
        filter_row.addWidget(self.history_summary_lbl, stretch=1)

        self.export_history_btn = QPushButton("Export CSV")
        self.export_history_btn.setProperty("full_label", "Export CSV")
        self.export_history_btn.setProperty("short_label", "Export")
        self.export_history_btn.setObjectName("OutlinedBtn")
        self.export_history_btn.setCursor(Qt.CursorShape.PointingHandCursor)
        self.export_history_btn.clicked.connect(self._export_history_csv)
        filter_row.addWidget(self.export_history_btn)

        self.undo_batch_btn = QPushButton("Undo last batch")
        self.undo_batch_btn.setObjectName("OutlinedBtn")
        self.undo_batch_btn.setCursor(Qt.CursorShape.PointingHandCursor)
        self.undo_batch_btn.clicked.connect(self._undo_last_batch)
        self.undo_batch_btn.hide()
        filter_row.addWidget(self.undo_batch_btn)
        layout.addLayout(filter_row)

        sheet = QFrame()
        sheet.setObjectName("SurfaceSheet")
        sheet_layout = QVBoxLayout(sheet)
        sheet_layout.setContentsMargins(1, 1, 1, 1)  # keep the rounded border visible
        sheet_layout.setSpacing(0)

        self.history_body_stack = QStackedWidget()
        self.history_list_view = HistoryListView(self.palette)
        self.history_list_view.reveal_requested.connect(reveal_in_file_manager)
        self.history_list_view.undo_requested.connect(self._undo_move)
        self.history_list_view.undo_batch_requested.connect(self._undo_specific_batch)
        self.history_list_view.toggle_batch_requested.connect(self._toggle_history_batch_collapse)
        self.history_list_view.details_requested.connect(self._open_file_details)
        self.history_body_stack.addWidget(self.history_list_view)

        history_empty = QWidget()
        he_lay = QVBoxLayout(history_empty)
        he_lay.setContentsMargins(32, 56, 32, 56)
        self.history_empty_lbl = QLabel(
            "No organization history yet — sorted and restored moves will appear here with exact timestamps."
        )
        self.history_empty_lbl.setAlignment(Qt.AlignmentFlag.AlignCenter)
        self.history_empty_lbl.setWordWrap(True)
        he_lay.addWidget(self.history_empty_lbl)
        self.history_body_stack.addWidget(history_empty)

        sheet_layout.addWidget(self.history_body_stack, stretch=1)

        layout.addWidget(sheet, stretch=1)
        return page

    def _make_combo(self, placeholder: str = "Select option") -> ModernDropdown:
        combo = ModernDropdown(self.palette, placeholder=placeholder)
        self._combos.append(combo)
        return combo

    def _build_macos_menubar(self) -> None:
        if get_os_name() != "macos":
            return
        menubar = self.menuBar()
        menubar.setNativeMenuBar(True)

        app_menu = menubar.addMenu(__app_name__)
        about_act = QAction(f"About {__app_name__}", self)
        about_act.setMenuRole(QAction.MenuRole.AboutRole)
        about_act.triggered.connect(
            lambda: ConfirmDialog.notify(
                self,
                self.palette,
                f"About {__app_name__}",
                f"{__app_name__} v{__version__}\nOpen-source smart folder organiser (MIT License).",
                tone="info",
            )
        )
        app_menu.addAction(about_act)

        prefs_act = self._shortcut_action("settings", "Settings…", lambda: self._switch_page(5))
        prefs_act.setMenuRole(QAction.MenuRole.PreferencesRole)
        app_menu.addAction(prefs_act)

        app_menu.addSeparator()
        quit_act = self._shortcut_action("quit", f"Quit {__app_name__}", self._quit_app)
        quit_act.setMenuRole(QAction.MenuRole.QuitRole)
        app_menu.addAction(quit_act)

        file_menu = menubar.addMenu("File")
        org_act = self._shortcut_action("organize", "Organize All Folders Now", self._organize_now)
        file_menu.addAction(org_act)

        scan_act = self._shortcut_action("check_folders", "Check Folders Now", self._start_background_scan)
        file_menu.addAction(scan_act)

        add_dir_act = QAction("Add Watched Folder…", self)
        add_dir_act.triggered.connect(self._quick_add_folder)
        file_menu.addAction(add_dir_act)

        open_dir_act = self._shortcut_action("open_folder", "Open Active Folder", self._open_active_folder)
        file_menu.addAction(open_dir_act)

        smart_act = QAction("Create Latest Smart Folder", self)
        smart_act.triggered.connect(self._create_smart_folder)
        file_menu.addAction(smart_act)

        file_menu.addSeparator()
        close_act = self._shortcut_action("close_window", "Close Window", self.close)
        file_menu.addAction(close_act)

        edit_menu = menubar.addMenu("Edit")
        undo_act = self._shortcut_action("undo", "Undo Last Action", self._undo_last_action)
        edit_menu.addAction(undo_act)
        edit_menu.addAction(self._shortcut_action("undo_file", "Undo Last File Only", self._undo_last))
        undo_batch_act = self._shortcut_action("undo_batch", "Undo Last Batch", self._undo_last_batch)
        edit_menu.addAction(undo_batch_act)
        self._edit_reset_menu = edit_menu.addMenu("Reset Folder to How It Was")
        self._edit_reset_menu.aboutToShow.connect(lambda: self._fill_reset_menu(self._edit_reset_menu))

        edit_menu.addSeparator()
        find_act = self._shortcut_action("find", "Find…", self._focus_search)
        edit_menu.addAction(find_act)

        view_menu = menubar.addMenu("View")
        for idx, title in enumerate(("Latest", "Preview", "History", "Analytics", "Rules", "Settings"), start=1):
            nav_act = self._shortcut_action(f"page_{idx}", title, lambda p=idx - 1: self._switch_page(p))
            view_menu.addAction(nav_act)

        view_menu.addSeparator()
        side_act = self._shortcut_action("toggle_sidebar", "Toggle Sidebar", self._toggle_sidebar)
        view_menu.addAction(side_act)

        theme_act = self._shortcut_action("toggle_theme", "Toggle Dark / Light Appearance", self._toggle_theme_quick)
        view_menu.addAction(theme_act)

        win_menu = menubar.addMenu("Window")
        min_act = self._shortcut_action("minimize", "Minimize", self.showMinimized)
        win_menu.addAction(min_act)

        front_act = QAction("Show DropSort", self)
        front_act.triggered.connect(self._show_window)
        win_menu.addAction(front_act)

    def _shortcut_action(self, action_id: str, text: str, slot: Callable[[], object]) -> QAction:
        """One QAction per shortcut, attached to the window so it works with or without a menu bar.

        Keys come from dropsort.ui.shortcuts, which adapts them per OS (Cmd on macOS, Ctrl elsewhere).
        """
        act = self._shortcut_actions.get(action_id)
        if act is not None:
            return act
        act = QAction(text, self)
        specs = effective_shortcut_specs(action_id, getattr(self.config, "custom_shortcuts", None))
        act.setShortcuts([QKeySequence(s) for s in specs] if specs else key_sequences(action_id))
        act.setShortcutContext(Qt.ShortcutContext.WindowShortcut)
        if action_id == "undo":
            act.triggered.connect(lambda _checked=False: self._handle_undo_shortcut(slot))
        else:
            act.triggered.connect(lambda _checked=False: slot())
        self.addAction(act)
        self._shortcut_actions[action_id] = act
        return act

    def _handle_undo_shortcut(self, slot: Callable[[], object]) -> None:
        """Let active text inputs handle Ctrl+Z / Cmd+Z while editing text (SVAL-42)."""
        fw = QApplication.focusWidget()
        if isinstance(fw, QLineEdit) and not fw.isReadOnly() and fw.isUndoAvailable():
            fw.undo()
            return
        if isinstance(fw, (QTextEdit, QPlainTextEdit)) and not fw.isReadOnly():
            fw.undo()
            return
        slot()

    def _setup_shortcuts(self) -> None:
        # On macOS the menu bar has already created most of these; Windows and Linux
        # have no menu bar, so this is where their shortcuts get registered.
        page_titles = ("Latest", "Preview", "History", "Analytics", "Rules", "Settings")
        actions: List[Tuple[str, str, Callable[[], object]]] = [
            ("settings", "Settings", lambda: self._switch_page(5)),
            ("organize", "Organize All Folders Now", self._organize_now),
            ("check_folders", "Check Folders Now", self._start_background_scan),
            ("open_folder", "Open Active Folder", self._open_active_folder),
            ("close_window", "Close Window", self.close),
            ("undo", "Undo Last Action", self._undo_last_action),
            ("undo_file", "Undo Last File Only", self._undo_last),
            ("undo_batch", "Undo Last Batch", self._undo_last_batch),
            ("find", "Find", self._focus_search),
            ("toggle_sidebar", "Toggle Sidebar", self._toggle_sidebar),
            ("toggle_theme", "Toggle Dark / Light Appearance", self._toggle_theme_quick),
            ("activate_agent", "Activate Floating Folder Agent", self._activate_floating_folder_agent),
            ("minimize", "Minimize", self.showMinimized),
            ("preview", "Quick Look", self._preview_selected_latest),
            ("quit", f"Quit {__app_name__}", self._quit_app),
        ]
        actions += [
            (f"page_{i}", title, (lambda p=i - 1: self._switch_page(p)))
            for i, title in enumerate(page_titles, start=1)
        ]
        for action_id, text, slot in actions:
            if key_sequences(action_id):
                self._shortcut_action(action_id, text, slot)

    def _focus_search(self) -> None:
        self.search_bar.input.setFocus()
        self.search_bar.input.selectAll()

    # ------------------------------------------------------------------ Tray & Lifecycle
    def _build_tray(self) -> None:
        self.tray = QSystemTrayIcon(self)
        self._update_tray_icon()

        menu = QMenu()
        show_act = QAction("Open DropSort", self)
        show_act.triggered.connect(self._show_window)
        menu.addAction(show_act)

        self.tray_watch_act = QAction("Pause Auto-Sort", self)
        self.tray_watch_act.triggered.connect(lambda: self._snooze_watching(0) if self.watcher.is_running else self._resume_watching())
        menu.addAction(self.tray_watch_act)

        self.tray_floating_act = QAction(
            "Hide Floating Folder" if getattr(self.config, "floating_folder_enabled", False) else "Show Floating Folder",
            self,
        )
        self.tray_floating_act.triggered.connect(self._toggle_floating_folder_from_tray)
        menu.addAction(self.tray_floating_act)

        self.tray_voice_act = QAction(
            "Disable Voice Agent ('drop …')"
            if getattr(self.config, "voice_agent_enabled", False)
            else "Enable Voice Agent ('drop …')",
            self,
        )
        self.tray_voice_act.triggered.connect(
            lambda: self._on_voice_agent_setting_toggled(not bool(getattr(self.config, "voice_agent_enabled", False)))
        )
        menu.addAction(self.tray_voice_act)

        snooze_menu = menu.addMenu("Pause for…")
        snooze_menu.addAction("15 minutes").triggered.connect(lambda: self._snooze_watching(15 * 60))
        snooze_menu.addAction("30 minutes").triggered.connect(lambda: self._snooze_watching(30 * 60))
        snooze_menu.addAction("1 hour").triggered.connect(lambda: self._snooze_watching(60 * 60))
        snooze_menu.addAction("Until tomorrow").triggered.connect(lambda: self._snooze_watching(self._seconds_until_tomorrow()))

        org_act = QAction("Organize All Folders Now", self)
        org_act.triggered.connect(self._organize_now)
        menu.addAction(org_act)

        undo_act = QAction("Undo Last Action", self)
        undo_act.triggered.connect(self._undo_last_action)
        menu.addAction(undo_act)

        undo_file_act = QAction("Undo Last File Only", self)
        undo_file_act.triggered.connect(self._undo_last)
        menu.addAction(undo_file_act)

        undo_batch_act = QAction("Undo Last Batch", self)
        undo_batch_act.triggered.connect(self._undo_last_batch)
        menu.addAction(undo_batch_act)

        tray_reset_menu = menu.addMenu("Reset Folder to How It Was")
        tray_reset_menu.aboutToShow.connect(lambda m=tray_reset_menu: self._fill_reset_menu(m))

        open_dl_act = QAction("Open Primary Folder", self)
        open_dl_act.triggered.connect(self._open_active_folder)
        menu.addAction(open_dl_act)

        check_upd_act = QAction("Check for Updates", self)
        check_upd_act.triggered.connect(lambda: self._check_for_updates(manual=True))
        menu.addAction(check_upd_act)

        self.tray_install_upd_act = QAction("Install Update", self)
        self.tray_install_upd_act.triggered.connect(self._apply_pending_update)
        self.tray_install_upd_act.setVisible(False)
        menu.addAction(self.tray_install_upd_act)

        menu.addSeparator()
        quit_act = QAction("Quit DropSort", self)
        quit_act.triggered.connect(self._quit_app)
        menu.addAction(quit_act)

        self.tray.setContextMenu(menu)
        self.tray.activated.connect(self._on_tray_activated)
        self.tray.show()

    def _update_tray_icon(self) -> None:
        if get_os_name() == "macos":
            icon = render_svg_icon("tray", color="#000000", size=18)
            icon.setIsMask(True)
            self.tray.setIcon(icon)
        else:
            icon_color = "#FFFFFF" if self.palette.name == "dark" else "#1D1D1F"
            self.tray.setIcon(render_svg_icon("tray", color=icon_color, size=20))
        self.tray.setToolTip(f"{__app_name__} — {'Watching' if self.watcher.is_running else 'Paused'}")

    def _on_tray_activated(self, reason: QSystemTrayIcon.ActivationReason) -> None:
        if reason in (
            QSystemTrayIcon.ActivationReason.Trigger,
            QSystemTrayIcon.ActivationReason.DoubleClick,
        ):
            if self.isVisible() and self.isActiveWindow():
                self.hide()
            else:
                self._show_window()

    def _show_window(self) -> None:
        win_fade = getattr(self, "_win_fade", None)
        if win_fade is not None:
            win_fade.stop()
        if self.windowOpacity() < 0.99:
            self.setWindowOpacity(1.0)
        if self.isMinimized():
            self.setWindowState(self.windowState() & ~Qt.WindowState.WindowMinimized)
            self.showNormal()
        screens = QApplication.screens()
        if screens:
            fg = self.frameGeometry()
            if not any(s.availableGeometry().intersects(fg) for s in screens):
                avail = screens[0].availableGeometry()
                nx = avail.x() + max(0, (avail.width() - self.width()) // 2)
                ny = avail.y() + max(0, (avail.height() - self.height()) // 2)
                self.move(nx, ny)
        self.show()
        self.raise_()
        self.activateWindow()
        self._restore_cartoon_after_unminimize()
        if get_os_name() == "macos":
            activate_macos_app()
        self._refresh_active_data_view()

    def _show_cartoon_for_minimize(self) -> None:
        if self._quitting or not hasattr(self, "floating_folder"):
            return
        if not self.floating_folder.isVisible():
            self._floating_shown_by_minimize = True
        self.floating_folder.show_minimized_cartoon()

    def _restore_cartoon_after_unminimize(self) -> None:
        if getattr(self, "_floating_shown_by_minimize", False):
            self._floating_shown_by_minimize = False
            if (
                not getattr(self.config, "floating_folder_enabled", False)
                and hasattr(self, "floating_folder")
                and not self.floating_folder.is_expanded()
            ):
                self.floating_folder.hide()

    def changeEvent(self, event) -> None:  # noqa: N802
        super().changeEvent(event)
        if event.type() == QEvent.Type.WindowStateChange and not self._quitting:
            if self.isMinimized():
                self._show_cartoon_for_minimize()
            else:
                self._restore_cartoon_after_unminimize()

    def showEvent(self, event) -> None:  # noqa: N802
        super().showEvent(event)
        if not self._mac_chrome_applied and get_os_name() == "macos":
            self._mac_chrome_applied = apply_native_macos_window(
                int(self.winId()),
                dark_mode=(self.palette.name == "dark"),
            )
        if not self._screen_hooked and self.windowHandle() is not None:
            self._screen_hooked = True
            self.windowHandle().screenChanged.connect(self._on_screen_changed)
            self._on_screen_changed()
        self._apply_breakpoint(force=True)
        if self._first_show:
            self._first_show = False
            reduce_anim = bool(getattr(self.config, "reduce_animations", False))
            if sys.platform == "win32" or reduce_anim:
                self.setWindowOpacity(1.0)
            else:
                self.setWindowOpacity(0.0)
                self._win_fade = QPropertyAnimation(self, b"windowOpacity", self)
                self._win_fade.setDuration(200)
                self._win_fade.setStartValue(0.0)
                self._win_fade.setEndValue(1.0)
                self._win_fade.setEasingCurve(QEasingCurve.Type.OutCubic)
                self._win_fade.start()

    def mousePressEvent(self, event) -> None:  # noqa: N802
        if (
            get_os_name() == "macos"
            and event.button() == Qt.MouseButton.LeftButton
            and event.position().y() <= 68
            and self.windowHandle() is not None
        ):
            if self.windowHandle().startSystemMove():
                event.accept()
                return
        super().mousePressEvent(event)

    def _stop_workers(self) -> None:
        self._snooze_timer.stop()
        if hasattr(self, "tooltip_manager"):
            self.tooltip_manager.hide()
        if hasattr(self, "_update_check_timer"):
            self._update_check_timer.stop()
        if hasattr(self, "_coffee_day_timer"):
            self._coffee_day_timer.stop()
        if hasattr(self, "_backfill_timer"):
            self._backfill_timer.stop()
        if hasattr(self, "popup_widget"):
            self.popup_widget.shutdown()
        if hasattr(self, "_voice_pack_timer"):
            self._voice_pack_timer.stop()
        if hasattr(self, "voice_listener"):
            self.voice_listener.stop()
        if hasattr(self, "floating_folder"):
            self.floating_folder.shutdown()
        if hasattr(self, "onboarding_view"):
            self.onboarding_view.stop_background()
        workers = [
            w
            for w in (
                self._scan_worker,
                self._org_worker,
                self._drop_worker,
                self._undo_batch_worker,
                self._reset_worker,
                self._backfill_worker,
                self._ai_reorg_worker,
                self._ai_rule_worker,
                self._ollama_pull_worker,
                self._update_check_worker,
                self._update_apply_worker,
            )
            if w and w.isRunning()
        ]
        if not workers:
            return
        # Hide UI first so a slow in-flight step (OCR / Ollama / network) never looks like a hang.
        self.hide()
        if hasattr(self, "tray"):
            self.tray.hide()
        QApplication.processEvents()
        for worker in workers:
            worker.requestInterruption()
        for worker in workers:
            # Workers stop at the next file boundary; allow one in-flight Ollama/OCR/network
            # call (<=20s timeout) to finish rather than destroying a running QThread, which
            # Qt reports as "Destroyed while thread is still running" and can crash on exit.
            worker.wait(25000)

    def closeEvent(self, event: QCloseEvent) -> None:
        if (
            not self._quitting
            and getattr(self.config, "minimize_to_tray", True)
            and QSystemTrayIcon.isSystemTrayAvailable()
        ):
            event.ignore()
            self.hide()
            self._show_cartoon_for_minimize()
            if not self._tray_hint_shown:
                self._tray_hint_shown = True
                self.tray.showMessage(
                    __app_name__,
                    "Running in your menu bar. Click the tray icon anytime to reopen DropSort.",
                    QSystemTrayIcon.MessageIcon.Information,
                    2800,
                )
            return
        if getattr(self.config, "remember_window_geometry", True):
            self.config.window_geometry = f"{self.width()}x{self.height()}"
            self.config.safe_save()
        self._stop_workers()
        if hasattr(self, "tooltip_manager"):
            app_inst = QApplication.instance()
            if app_inst is not None:
                app_inst.removeEventFilter(self.tooltip_manager)
        self.watcher.stop()
        self.store.close()
        if hasattr(self, "memory_store"):
            try:
                self.memory_store.close()
            except Exception:
                pass
        if hasattr(self, "improve_store"):
            try:
                self.improve_store.close()
            except Exception:
                pass
        event.accept()

    def _quit_app(self) -> None:
        self._quitting = True
        self._stop_workers()
        if hasattr(self, "tooltip_manager"):
            app_inst = QApplication.instance()
            if app_inst is not None:
                app_inst.removeEventFilter(self.tooltip_manager)
        self.watcher.stop()
        if hasattr(self, "smart_indexer"):
            self.smart_indexer.stop(wait=2.0)
        if getattr(self, "_agent_worker", None) is not None:
            self._agent_queue.clear()
            self._agent_worker.wait(3000)  # let a local-AI answer finish (bounded by its own timeout)
        if hasattr(self, "agent_hotkey"):
            self.agent_hotkey.unregister()
        if hasattr(self, "agent_speaker"):
            self.agent_speaker.stop()
        if hasattr(self, "memory_store"):
            try:
                self.memory_store.close()
            except Exception:
                pass
        if hasattr(self, "improve_store"):
            try:
                self.improve_store.close()
            except Exception:
                pass
        self.tray.hide()
        QApplication.quit()

    # ------------------------------------------------------------------ Pause / Snooze
    @staticmethod
    def _seconds_until_tomorrow() -> int:
        now = datetime.now().astimezone()
        tomorrow = (now + timedelta(days=1)).replace(hour=0, minute=0, second=0, microsecond=0)
        return max(60, int((tomorrow - now).total_seconds()))

    def _on_pause_btn_clicked(self) -> None:
        if not self.watcher.is_running:
            self._resume_watching()
            return
        popup = self._action_popup()
        popup.add_header("Pause automatic sorting")
        popup.add_action("For 15 minutes", lambda: self._snooze_watching(15 * 60))
        popup.add_action("For 30 minutes", lambda: self._snooze_watching(30 * 60))
        popup.add_action("For 1 hour", lambda: self._snooze_watching(60 * 60))
        popup.add_action("Until tomorrow", lambda: self._snooze_watching(self._seconds_until_tomorrow()))
        popup.add_action("Until I resume", lambda: self._snooze_watching(0))
        popup.popup_below(self.toggle_watch_btn, min_width=200)

    def _watch_should_run(self) -> bool:
        return bool(self.config.auto_watch) and not self._paused

    def _apply_watch_state(self, restart: bool = False) -> None:
        """Start or stop the watcher to match the settings and the pause state.

        Every code path that might (re)start auto-sort goes through here, so a pause
        can't be undone by saving a setting or adding a folder.
        """
        was_running = self.watcher.is_running
        if self._watch_should_run():
            if restart and was_running:
                self.watcher.restart()
            else:
                self.watcher.start()
            since = self.config.auto_sort_stopped_at
            if not was_running and since and self.watcher.is_running:
                # Coming back on: sort what arrived while auto-sort was off.
                self.config.auto_sort_stopped_at = 0.0
                self.config.save()
                self._caught_up = self.watcher.catch_up(since)
        else:
            self.watcher.stop()
            if not self.config.auto_sort_stopped_at:
                self.config.auto_sort_stopped_at = time.time()
                self.config.save()
        self._sync_watch_state()

    def _set_paused(self, paused: bool, remember: bool) -> None:
        self._paused = paused
        if self.config.auto_sort_paused != (paused and remember):
            self.config.auto_sort_paused = paused and remember
            self.config.save()

    def _action_popup(self) -> FloatingDropdownPopup:
        """App-styled dropdown for command lists (context menus and button menus)."""
        popup = FloatingDropdownPopup(self.palette, compact=True, parent=self)
        self._active_action_popup = popup  # keep alive while open
        return popup

    def _snooze_watching(self, seconds: int) -> None:
        self._set_paused(True, remember=seconds <= 0)
        self._apply_watch_state()  # stops the watcher and records when, for the catch-up on resume
        self._snooze_remaining_secs = seconds
        if seconds > 0:
            self._snooze_timer.start()
            mins = max(1, seconds // 60)
            self._show_toast(f"Auto-sort paused for {mins} min", undo_cb=self._resume_watching)
        else:
            self._snooze_timer.stop()
            self._show_toast("Auto-sort paused")
        self._sync_watch_state()

    def _resume_watching(self) -> None:
        self._snooze_timer.stop()
        self._snooze_remaining_secs = 0
        self._set_paused(False, remember=False)
        if not self.config.auto_watch:
            # Resume is an explicit "sort my files": turn auto-sort back on to match.
            self.config.auto_watch = True
            self.config.save()
            if hasattr(self, "sw_auto_watch"):
                self.sw_auto_watch.blockSignals(True)
                self.sw_auto_watch.setChecked(True)
                self.sw_auto_watch.blockSignals(False)
        self._caught_up = 0
        self._apply_watch_state()
        if self._caught_up:
            n = self._caught_up
            self._show_toast(f"Auto-sort resumed · sorting {n} file{'' if n == 1 else 's'} that arrived while paused")
        else:
            self._show_toast("Auto-sort resumed")

    def _on_snooze_tick(self) -> None:
        if self._snooze_remaining_secs <= 0:
            self._snooze_timer.stop()
            return
        self._snooze_remaining_secs = max(0, self._snooze_remaining_secs - 30)
        if self._snooze_remaining_secs == 0:
            self._resume_watching()
        else:
            self._sync_watch_state()

    # ------------------------------------------------------------------ Multi-Folder Controls
    def _format_watch_dirs_summary(self) -> str:
        names = [Path(d).name or d for d in self.config.watch_dirs]
        return ", ".join(names)

    def _quick_add_folder(self) -> None:
        chosen = QFileDialog.getExistingDirectory(self, "Add Folder to Organize", str(Path.home()))
        if not chosen:
            return
        norm = str(Path(chosen).expanduser())
        if norm not in self.config.watch_dirs:
            self.config.watch_dirs.append(norm)
            self.config.save()
            self.watch_dirs_summary.setText(self._format_watch_dirs_summary())
            self._apply_watch_state(restart=True)
            self._show_toast(f"Added '{Path(norm).name}' to watched folders")
        self._select_folder_filter(norm)
        self._start_background_scan()

    def _open_folder_target(self, target: Path) -> None:
        resolved = Path(target).expanduser()
        if not resolved.exists():
            ConfirmDialog.notify(
                self,
                self.palette,
                "Folder Not Found",
                f"'{resolved}' no longer exists on disk.",
                tone="warning",
            )
            return
        if not open_file(resolved):
            ConfirmDialog.notify(
                self,
                self.palette,
                "Could Not Open Folder",
                f"Unable to open '{resolved}' in your file manager.",
                tone="warning",
            )

    def _open_active_folder(self) -> None:
        if self._active_folder != "All":
            self._open_folder_target(Path(self._active_folder))
            return

        dirs = self.organizer.watch_dirs
        if len(dirs) > 1 and hasattr(self, "open_dl_btn") and self.sender() is self.open_dl_btn:
            popup = self._action_popup()
            for p in dirs:
                popup.add_action(
                    p.name or str(p),
                    lambda path=p: self._open_folder_target(path),
                    icon=render_svg_icon(self._folder_icon_name(str(p), p.name), color=self.palette.text_secondary, size=16),
                    tooltip=str(p),
                )
            popup.popup_below(self.open_dl_btn, min_width=200)
            return

        target = dirs[0] if dirs else self.organizer.watch_dir
        self._open_folder_target(target)

    def _reopen_folder_picker(self) -> None:
        if self._onboarding_palette_dirty:
            self.onboarding_view.apply_palette(self.palette)
            self.onboarding_view.stack.set_transition_bg(self.palette.bg_canvas)
            self._onboarding_palette_dirty = False
        self._last_stage_popup_ts = 0.0
        self._last_stage_name = ""
        self._managing_folders = True
        self.onboarding_view.initial_dirs = {str(Path(d).expanduser()) for d in self.config.watch_dirs}
        self.root_stack.setCurrentIndexAnimated(0)
        self.onboarding_view.open_folder_picker()

    def _on_manage_folders_cancelled(self) -> None:
        self._managing_folders = False
        self.root_stack.setCurrentIndexAnimated(1)

    def _on_profile_updated(self, name: str, avatar: str) -> None:
        self.config.user_name = name.strip()
        self.config.user_avatar = avatar or "fox"
        self.config.save()
        if hasattr(self, "user_name_input"):
            self.user_name_input.setText(self.config.user_name)
        self._refresh_profile_ui()

    def _set_profile_avatar(self, avatar_id: str) -> None:
        self.config.user_avatar = avatar_id
        self.config.save()
        if hasattr(self, "onboarding_view"):
            self.onboarding_view._select_avatar(avatar_id)
        self._refresh_profile_ui()
        self._show_toast("Cartoon avatar updated")

    def _refresh_profile_ui(self) -> None:
        display_name = self.config.user_name.strip() or "Personalize"
        avatar_size = 26
        self.profile_btn.setIcon(QIcon(render_cartoon_avatar(self.config.user_avatar, size=avatar_size)))
        self.profile_btn.setIconSize(QSize(avatar_size, avatar_size))
        self.profile_btn.setProperty("collapsed", "true" if self._sidebar_collapsed else "false")
        self.profile_btn.setProperty("hover_label", display_name)
        self.profile_btn.setToolTip(f"{display_name} — Profile & Preferences")
        self.profile_btn.style().unpolish(self.profile_btn)
        self.profile_btn.style().polish(self.profile_btn)
        if self._sidebar_collapsed:
            self.profile_btn.setText("")
            self.profile_btn.setFixedSize(40, 40)
        else:
            self.profile_btn.setMinimumSize(0, 40)
            self.profile_btn.setMaximumSize(16777215, 40)
            self.profile_btn.setText(f" {display_name}")

        if hasattr(self, "_settings_avatar_btns"):
            for aid, btn in self._settings_avatar_btns.items():
                sel = aid == self.config.user_avatar
                if sel:
                    btn.setStyleSheet(
                        f"QPushButton {{ background-color: {self.palette.bg_pill_active}; "
                        "border: 2px solid #1680FB; border-radius: 17px; padding: 2px; }"
                    )
                else:
                    btn.setStyleSheet(
                        f"QPushButton {{ background-color: {self.palette.bg_surface_alt}; "
                        f"border: 1px solid {self.palette.border}; border-radius: 17px; padding: 2px; }} "
                        f"QPushButton:hover {{ border-color: #1680FB; }}"
                    )

        if hasattr(self, "desk_avatar_btn"):
            self.desk_avatar_btn.setIcon(render_cartoon_avatar_icon(self.config.user_avatar, size=30))
            self.desk_avatar_btn.setStyleSheet(
                f"QPushButton {{ background-color: {self.palette.bg_surface}; "
                f"border: 1px solid {self.palette.border}; border-radius: 19px; padding: 2px; }} "
                f"QPushButton:hover {{ border-color: {self.palette.text_muted}; }}"
            )

        if self.pages.currentIndex() == 0:
            self.page_subtitle.setText(self._latest_subtitle())

    def _latest_subtitle(self) -> str:
        name = self.config.user_name.strip()
        if name:
            return f"Welcome back, {name} — newest organized files appear first."
        return "Newest organized files across your folders appear first."

    def _on_privacy_consent_updated(self, accepted: bool) -> None:
        self.config.privacy_consent_accepted = bool(accepted)
        self.config.save()

    def _on_onboarding_completed(self, selected_dirs: List[str]) -> None:
        was_manage_mode = self._managing_folders
        self._managing_folders = False
        self.config.watch_dirs = selected_dirs
        self.config.watch_dir = selected_dirs[0]
        self.config.privacy_consent_accepted = True
        self.config.onboarding_completed = True
        self.config.save()
        self.watch_dirs_summary.setText(self._format_watch_dirs_summary())
        self._active_folder = "All"

        self._apply_watch_state(restart=True)

        self.setUpdatesEnabled(False)
        try:
            self._apply_theme()
            self.root_stack.setCurrentIndexAnimated(1)
        finally:
            self.setUpdatesEnabled(True)
        if was_manage_mode:
            self._refresh_folder_controls()
            self._mark_views_dirty_and_refresh_active()
            self._refresh_system_health()
            self._start_background_scan()
            self._show_toast(f"Watching {len(selected_dirs)} folder(s)")
        else:
            self._run_organize_worker()

    def _on_onboarding_skipped(self) -> None:
        self.config.privacy_consent_accepted = True
        self.config.onboarding_completed = True
        self.config.save()
        self.setUpdatesEnabled(False)
        try:
            self._apply_theme()
            self._refresh_latest()
            self.root_stack.setCurrentIndexAnimated(1)
        finally:
            self.setUpdatesEnabled(True)

    def _select_folder_filter(self, folder_path: str) -> None:
        self._active_folder = folder_path
        self._refresh_folder_controls()
        self._mark_views_dirty_and_refresh_active()

    def _toggle_sidebar(self) -> None:
        # An explicit choice wins over the automatic compact-width collapse
        self._sidebar_auto_collapsed = False
        self._set_sidebar_collapsed(not self._sidebar_collapsed, persist=True)

    def _set_sidebar_collapsed(self, collapsed: bool, persist: bool) -> None:
        self._sidebar_collapsed = collapsed
        if persist:
            self.config.sidebar_collapsed = collapsed
            self.config.save()

        target_w = 68 if self._sidebar_collapsed else 236
        self.setUpdatesEnabled(False)
        try:
            self.sidebar.setFixedWidth(target_w)
            self._apply_sidebar_collapsed_content(self._sidebar_collapsed)
        finally:
            self.setUpdatesEnabled(True)
        if hasattr(self, "folders_card_layout"):
            self.folders_card_layout.activate()
        if self.sidebar.layout() is not None:
            self.sidebar.layout().activate()

    @staticmethod
    def _folder_icon_name(key: str, label: str) -> str:
        if key == "All":
            return "layers"
        low = label.lower()
        if "download" in low:
            return "downloads"
        if "desktop" in low:
            return "desktop"
        if "document" in low:
            return "Documents"
        if "picture" in low or "photo" in low or "image" in low:
            return "Images"
        return "folder"

    def eventFilter(self, watched, event) -> bool:  # noqa: N802
        if watched is getattr(self, "sky_bar", None) and event.type() == QEvent.Type.MouseButtonRelease:
            if hasattr(self, "floating_folder"):
                self.floating_folder.set_expanded(True)
                self.floating_folder.command_input.setFocus()
            return True
        if hasattr(self, "sidebar_hover_pill"):
            ev_t = event.type()
            if self._sidebar_collapsed and ev_t == QEvent.Type.Enter:
                hover_label = watched.property("hover_label")
                if hover_label and hasattr(watched, "isVisible") and watched.isVisible():
                    self.sidebar_hover_pill.show_for_widget(watched, str(hover_label))
            elif ev_t in (QEvent.Type.Leave, QEvent.Type.Hide, QEvent.Type.MouseButtonPress):
                self.sidebar_hover_pill.hide()
        return super().eventFilter(watched, event)

    def _apply_sidebar_collapsed_content(self, collapsed: bool) -> None:
        if hasattr(self, "sidebar_hover_pill"):
            self.sidebar_hover_pill.hide()
        self.brand_title_lbl.setVisible(not collapsed)
        self.logo_lbl.setVisible(not collapsed)
        self.brand_spacer.setVisible(not collapsed)
        self.views_heading.setVisible(not collapsed)
        self.folders_heading.setVisible(not collapsed)
        self.folders_spacer.setVisible(not collapsed)
        side_key = shortcut_label("toggle_sidebar")
        self.sidebar_toggle_btn.setToolTip(
            f"Expand sidebar ({side_key})" if collapsed else f"Collapse sidebar ({side_key})"
        )
        self.sidebar_toggle_btn.setProperty("collapsed", "true" if collapsed else "false")
        self.sidebar_toggle_btn.style().unpolish(self.sidebar_toggle_btn)
        self.sidebar_toggle_btn.style().polish(self.sidebar_toggle_btn)
        self.sidebar_toggle_btn.setIcon(
            render_svg_icon(
                "chevron_right" if collapsed else "chevron_left",
                color=self.palette.text_primary,
                size=14,
            )
        )
        self.brand_row.setContentsMargins(0 if collapsed else 2, 0, 0, 8)
        self.sidebar_toggle_btn.setFixedSize(40 if collapsed else 30, 34 if collapsed else 30)

        if hasattr(self, "folders_card"):
            self.folders_card.setProperty("collapsed", "true" if collapsed else "false")
            self.folders_card.style().unpolish(self.folders_card)
            self.folders_card.style().polish(self.folders_card)
            if collapsed:
                self.folders_card_layout.setContentsMargins(0, 6, 0, 6)
            else:
                self.folders_card_layout.setContentsMargins(6, 6, 6, 8)

        self.side_add_btn.setProperty("collapsed", "true" if collapsed else "false")
        self.side_add_btn.style().unpolish(self.side_add_btn)
        self.side_add_btn.style().polish(self.side_add_btn)

        if collapsed:
            self.side_add_btn.setText("")
            self.side_add_btn.setIcon(render_svg_icon("plus", color="#FFFFFF", size=15))
            self.side_add_btn.setFixedSize(40, 30)
        else:
            self.side_add_btn.setMinimumSize(0, 24)
            self.side_add_btn.setMaximumSize(16777215, 24)
            self.side_add_btn.setText("+ Add folder")
            self.side_add_btn.setIcon(QIcon())

        for btn in self.nav_buttons:
            label = btn.property("full_label")
            btn.setProperty("collapsed", "true" if collapsed else "false")
            btn.style().unpolish(btn)
            btn.style().polish(btn)
            if collapsed:
                btn.setText("")
                btn.setFixedSize(40, 36)
                btn.setIconSize(QSize(18, 18))
            else:
                btn.setMinimumSize(0, 36)
                btn.setMaximumSize(16777215, 36)
                btn.setText(f" {label}")
                btn.setIconSize(QSize(17, 17))

        if hasattr(self, "creators_footer_lbl"):
            self.creators_footer_lbl.setVisible(not collapsed)

        self._refresh_folder_controls()
        self._refresh_profile_ui()
        self._update_preview_badge()
        self._update_coffee_badge()

    def _check_coffee_day_rollover(self) -> None:
        if self.config.sync_daily_coffee():
            self.config.save()
            self._update_coffee_badge()

    def _update_coffee_badge(self) -> None:
        if not hasattr(self, "coffee_btn"):
            return
        if self.config.sync_daily_coffee():
            self.config.save()
        cnt = max(0, int(self.config.coffee_count))
        noun = "coffee" if cnt == 1 else "coffees"
        self.coffee_btn.setToolTip(f"Support DropSort — {cnt} {noun} brewed today (resets daily)")
        coffee_col = "#8A94A6" if self.palette.name == "light" else "#B4BCD0"
        self.coffee_btn.setIcon(
            render_svg_icon("coffee", color=coffee_col, size=17 if not self._sidebar_collapsed else 18)
        )
        self.coffee_btn.setProperty("collapsed", "true" if self._sidebar_collapsed else "false")
        self.coffee_btn.style().unpolish(self.coffee_btn)
        self.coffee_btn.style().polish(self.coffee_btn)
        if self._sidebar_collapsed:
            self.coffee_btn.setText("")
            self.coffee_btn.setFixedSize(40, 36)
            self.coffee_btn.setIconSize(QSize(18, 18))
            self.coffee_count_badge.setVisible(False)
        else:
            self.coffee_btn.setMinimumSize(0, 36)
            self.coffee_btn.setMaximumSize(16777215, 36)
            self.coffee_btn.setText(" Buy coffee")
            self.coffee_btn.setIconSize(QSize(17, 17))
            if cnt > 0:
                self.coffee_count_badge.setText(str(cnt))
                self.coffee_count_badge.setVisible(True)
            else:
                self.coffee_count_badge.setVisible(False)
        if hasattr(self, "settings_coffee_lbl"):
            self.settings_coffee_lbl.setText(f"{cnt} brewed today")

    def _handle_coffee_donation(self, cups: int = 1) -> int:
        self.config.sync_daily_coffee()
        self.config.coffee_count = max(0, int(self.config.coffee_count)) + max(1, int(cups))
        self.config.save()
        self._update_coffee_badge()
        who = self.config.user_name.strip()
        noun = "coffee" if cups == 1 else "coffees"
        self._show_avatar_popup(
            "coffee",
            f"Thank you{', ' + who if who else ''} for {cups} {noun}",
            f"Cup #{self.config.coffee_count} today brewed at the espresso bar — back to building DropSort.",
            action_label="Open studio",
            action_cb=self._open_coffee_studio,
            stage_badge=f"Developer Support • #{self.config.coffee_count}",
            force=True,
        )
        return self.config.coffee_count

    def _open_coffee_studio(self) -> None:
        if self.config.sync_daily_coffee():
            self.config.save()
            self._update_coffee_badge()
        dlg = CoffeeSupportDialog(
            palette=self.palette,
            coffee_count=self.config.coffee_count,
            coffee_url=self.config.coffee_url,
            on_donate=self._handle_coffee_donation,
            parent=self,
        )
        dlg.exec()

    def _update_preview_badge(self) -> None:
        if not hasattr(self, "preview_count_badge"):
            return
        pending = len(self._filtered_plans(self._all_plans))
        nav_btn = self.nav_buttons[1]
        if pending > 0:
            nav_btn.setToolTip(f"Preview — {pending} pending file(s) awaiting review")
        else:
            nav_btn.setToolTip("Preview — Review, select, or ignore pending files")
        if self._sidebar_collapsed or pending <= 0:
            self.preview_count_badge.setVisible(False)
        else:
            self.preview_count_badge.setText(str(pending) if pending < 100 else "99+")
            self.preview_count_badge.setVisible(True)
            self.preview_count_badge.setProperty(
                "active", "true" if self.pages.currentIndex() == 1 else "false"
            )
            self.preview_count_badge.style().unpolish(self.preview_count_badge)
            self.preview_count_badge.style().polish(self.preview_count_badge)

    def _refresh_folder_controls(self, force: bool = False) -> None:
        folder_counts = self.store.get_folder_counts()
        sig = (
            tuple(self.config.watch_dirs),
            tuple(sorted(folder_counts.items())),
            self._active_folder,
            self._sidebar_collapsed,
            self.palette.name,
        )
        if not force and sig == self._folder_controls_sig:
            return
        self._folder_controls_sig = sig

        while self.sidebar_folders_layout.count():
            item = self.sidebar_folders_layout.takeAt(0)
            w = item.widget()
            if w is not None:
                w.hide()
                w.setParent(None)
                w.deleteLater()

        entries: List[Tuple[str, str]] = [("All", "All folders")]
        for raw in self.config.watch_dirs:
            p = Path(raw).expanduser()
            entries.append((str(p), p.name or str(p)))

        for key, label in entries:
            active = key == self._active_folder
            cnt = sum(folder_counts.values()) if key == "All" else folder_counts.get(key, 0)
            icon_name = self._folder_icon_name(key, label)
            active_col = self.palette.text_pill_active if self.palette.name == "dark" else self.palette.accent
            icon_col = active_col if active else self.palette.text_secondary

            s_btn = QPushButton("")
            s_btn.setObjectName("FolderNavBtn")
            s_btn.setProperty("active", "true" if active else "false")
            s_btn.setProperty("collapsed", "true" if self._sidebar_collapsed else "false")
            s_btn.setProperty("hover_label", label)
            s_btn.installEventFilter(self)
            s_btn.setToolTip(
                f"{label} ({cnt} organized)" if key == "All" else f"{label} ({key}) — {cnt} organized"
            )
            s_btn.setCursor(Qt.CursorShape.PointingHandCursor)
            s_btn.clicked.connect(lambda checked=False, k=key: self._select_folder_filter(k))

            if self._sidebar_collapsed:
                s_btn.setFixedSize(40, 34)
                s_btn.setIcon(render_svg_icon(icon_name, color=icon_col, size=17))
                s_btn.setIconSize(QSize(17, 17))
            else:
                s_btn.setMinimumSize(0, 34)
                s_btn.setMaximumSize(16777215, 34)
                row_lay = QHBoxLayout(s_btn)
                row_lay.setContentsMargins(6, 0, 8, 0)
                row_lay.setSpacing(8)

                avatar_bg = (
                    ("#E8F1FF" if active else "#F1F5F9")
                    if self.palette.name == "light"
                    else ("#1E3A5F" if active else "#2A3244")
                )
                icon_lbl = QLabel()
                icon_lbl.setFixedSize(22, 22)
                icon_lbl.setAlignment(Qt.AlignmentFlag.AlignCenter)
                icon_lbl.setPixmap(render_svg_pixmap(icon_name, color=icon_col, size=13))
                icon_lbl.setAttribute(Qt.WidgetAttribute.WA_TransparentForMouseEvents)
                icon_lbl.setStyleSheet(
                    f"background-color: {avatar_bg}; border-radius: 11px; border: none;"
                )
                row_lay.addWidget(icon_lbl)

                text_lbl = QLabel(label)
                text_lbl.setObjectName("FolderNavLabel")
                text_lbl.setProperty("active", "true" if active else "false")
                text_lbl.setAttribute(Qt.WidgetAttribute.WA_TransparentForMouseEvents)
                row_lay.addWidget(text_lbl, stretch=1)

                if cnt > 0:
                    badge_lbl = QLabel(str(cnt))
                    badge_lbl.setObjectName("FolderCountBadge")
                    badge_lbl.setAlignment(Qt.AlignmentFlag.AlignCenter)
                    badge_lbl.setProperty("active", "true" if active else "false")
                    badge_lbl.setAttribute(Qt.WidgetAttribute.WA_TransparentForMouseEvents)
                    row_lay.addWidget(badge_lbl)

            self.sidebar_folders_layout.addWidget(s_btn)
            s_btn.show()

    # ------------------------------------------------------------------ Async Workers
    def _start_content_backfill(self) -> None:
        if self._quitting:
            return  # Deferred timers must not spawn workers during shutdown
        if not getattr(self.config, "persistent_content_indexing", True):
            return
        if self._backfill_worker and self._backfill_worker.isRunning():
            return
        self._backfill_worker = ContentBackfillWorker(self.store, limit=80, enabled=True)
        self._backfill_worker.start()

    def _start_background_scan(self) -> None:
        if self._quitting:
            return  # Deferred timers must not spawn workers during shutdown
        if self._scan_worker and self._scan_worker.isRunning():
            return
        self._ai_reorg_folder = None
        self.dry_run_summary.setText("Scanning your watched folders...")
        self.progress_strip.update_progress("Scanning folders", 0, 0, "")
        self._scan_worker = ScanWorker(self.organizer)
        self._scan_worker.progress.connect(
            lambda c, t, fn: self.progress_strip.update_progress("Scanning", c, t, fn)
        )
        self._scan_worker.finished_plans.connect(self._on_scan_finished)
        self._scan_worker.start()

    def _ai_reorganize_folder_dialog(self) -> None:
        if self._ai_reorg_worker and self._ai_reorg_worker.isRunning():
            return
        chosen = QFileDialog.getExistingDirectory(
            self,
            "Select Folder to Reorganize with Local AI",
            str(self.organizer.watch_dir),
        )
        if not chosen:
            return
        self._start_ai_folder_reorg(Path(chosen))

    def _start_ai_folder_reorg(self, folder: Path) -> None:
        if self._quitting:
            return
        if self._ai_reorg_worker and self._ai_reorg_worker.isRunning():
            return
        self.dry_run_summary.setText(f"Analyzing {folder.name} with local AI...")
        self.progress_strip.update_progress("AI Organizing", 0, 0, folder.name)
        self._ai_reorg_worker = AIFolderReorgWorker(self.organizer, folder)
        self._ai_reorg_worker.progress.connect(
            lambda c, t, fn: self.progress_strip.update_progress("AI Organizing", c, t, fn)
        )
        self._ai_reorg_worker.finished_reorg.connect(self._on_ai_reorg_finished)
        self._ai_reorg_worker.start()

    def _on_ai_reorg_finished(self, folder_str: str, plans: List[MovePlan]) -> None:
        self.progress_strip.finish()
        folder = Path(folder_str)
        if not plans:
            self._ai_reorg_folder = None
            ConfirmDialog.notify(
                self,
                self.palette,
                "AI Folder Reorganizer",
                f"No reorganizable moves found in '{folder.name}'. Make sure Ollama is running or check that the folder contains eligible files.",
                tone="info",
            )
            self._render_dry_run_plans(self._all_plans)
            return
        self._ai_reorg_folder = folder
        self._all_plans = plans
        self._switch_page(1)
        self._render_dry_run_plans(plans)
        self._update_summary_tiles()
        self._update_preview_badge()
        self._show_toast(f"AI proposed {len(plans)} nested move(s) for {folder.name}")
        self._show_avatar_popup(
            "happy",
            f"AI plan ready for {folder.name}",
            f"Proposed {len(plans)} nested move(s) — review and apply in Preview.",
        )

    def _on_scan_finished(self, plans: List[MovePlan]) -> None:
        if self._quitting:
            return
        self.progress_strip.finish()
        self._all_plans = plans
        if self.pages.currentIndex() == 1:
            self._render_dry_run_plans(plans)
        else:
            self._preview_dirty = True
            n_pending = len(self._filtered_plans(plans))
            self.dry_run_summary.setText(
                "No pending files" if n_pending == 0 else f"{n_pending} pending {'file' if n_pending == 1 else 'files'}"
            )
        self._update_summary_tiles()
        self._update_preview_badge()

    def _organize_now(self) -> None:
        if self._quitting:
            return  # Deferred timers must not spawn workers during shutdown
        if self._org_worker and self._org_worker.isRunning():
            return
        pending = len(self._all_plans)
        large_mb = int(getattr(self.config, "confirm_large_file_mb", 0) or 0)
        huge_files = []
        if large_mb > 0:
            limit_b = large_mb * 1024 * 1024
            for p in self._all_plans:
                try:
                    if p.source_path.exists() and p.source_path.stat().st_size >= limit_b:
                        huge_files.append(p.source_path.name)
                except OSError:
                    pass
        if pending >= self.config.confirm_large_batch_threshold or huge_files:
            folders = ", ".join(Path(d).name or d for d in self.config.watch_dirs)
            msg = "Files will be sorted into clean subfolders inside each watched folder. You can undo the entire batch anytime."
            if huge_files:
                msg = f"Includes large file(s) ≥ {large_mb} MB ({', '.join(huge_files[:3])}).\n\n" + msg
            ok = ConfirmDialog.ask(
                parent=self,
                palette=self.palette,
                title=f"Organize {pending} pending files?",
                message=msg,
                confirm_text=f"Organize {pending} files",
                cancel_text="Cancel",
                detail_pill=f"Folders: {folders}",
                tone="info",
            )
            if not ok:
                return
        self._run_organize_worker()

    def _organize_selected_preview(self) -> None:
        selected_rows = [row for row in self._preview_rows if row.is_checked() and not row.plan.is_exact_duplicate]
        if not selected_rows:
            ConfirmDialog.notify(
                self,
                self.palette,
                "No files selected",
                "Check one or more pending files in Preview to organize them.",
                tone="info",
            )
            return
        for row_idx, entry in enumerate(self.preview_list_view.model_ref.entries):
            if entry.checked and entry.plan.status == "conflict" and not entry.plan.approved:
                if not self._open_conflict_dialog(row_idx):
                    return
                selected_rows = [r for r in self._preview_rows if r.is_checked() and not r.plan.is_exact_duplicate]
                break
        selected = [row.plan for row in selected_rows if not (row.plan.status == "conflict" and not row.plan.approved)]
        if not selected:
            return
        if self._ai_reorg_folder is not None:
            new_folders = len({str(p.dest_path.parent) for p in selected if not p.dest_path.parent.exists()})
            ok = ConfirmDialog.ask(
                parent=self,
                palette=self.palette,
                title=f"Apply AI reorganization to {len(selected)} file(s)?",
                message=(
                    f"DropSort will move {len(selected)} file(s) inside '{self._ai_reorg_folder.name}' "
                    f"and create {new_folders} new subfolder(s)."
                ),
                confirm_text=f"Apply {len(selected)} moves",
                cancel_text="Review more",
                detail_pill=f"{len(selected)} moves · {new_folders} new folders · 0 deletions",
                tone="info",
            )
            if not ok:
                return
        elif len(selected) >= self.config.confirm_large_batch_threshold:
            ok = ConfirmDialog.ask(
                parent=self,
                palette=self.palette,
                title=f"Organize {len(selected)} selected files?",
                message="Selected files will be moved safely into their reviewed folders.",
                confirm_text=f"Organize {len(selected)} files",
                cancel_text="Cancel",
                detail_pill=f"{len(selected)} moves · 0 deletions",
                tone="info",
            )
            if not ok:
                return
        for plan in selected:
            plan.approved = True
            plan.plan_signature = compute_plan_signature(plan)
        self._run_organize_worker(plans=selected)

    def _run_organize_worker(
        self,
        plans: Optional[List[MovePlan]] = None,
        respect_restoration_protection: bool = False,
    ) -> None:
        if self._quitting:
            return
        if self._org_worker and self._org_worker.isRunning():
            return
        self.fab_btn.set_loading(True)
        if hasattr(self, "floating_folder"):
            self.floating_folder.set_agent_state(organizing=True)
        self.apply_selected_btn.setEnabled(False)
        self.progress_strip.update_progress("Organizing folders", 0, 0, "")
        self._org_worker = OrganizeWorker(
            self.organizer,
            plans=plans,
            respect_restoration_protection=respect_restoration_protection,
        )
        self._org_worker.progress.connect(self._on_organize_worker_progress)
        self._org_worker.stage.connect(self._on_organize_stage)
        self._org_worker.finished_records.connect(self._on_organize_finished)
        self._org_worker.start()

    def _on_organize_worker_progress(self, c: int, t: int, fn: str) -> None:
        self.progress_strip.update_progress("Organizing", c, t, fn)
        self._on_organize_stage("organizing", f"({c}/{t}) {fn}" if t else fn)

    def _on_organize_finished(self, records: List[MoveRecord]) -> None:
        self.fab_btn.set_loading(False)
        if hasattr(self, "floating_folder"):
            self.floating_folder.set_agent_state(organizing=False)
        # Re-derive from the preview list: re-enabling blindly left "Organize selected"
        # clickable with nothing pending.
        self._update_preview_selection_count()
        self.progress_strip.finish()
        errors = list(getattr(self.organizer, "last_errors", []))
        if not errors and records:
            done_lbl = f"Sorted {len(records)}" if len(records) < 100 else "Organized!"
            self.fab_btn.set_success(True, label=done_lbl, auto_reset_ms=1800)
        stats = dict(getattr(self.organizer, "last_batch_stats", {}))
        skipped = int(stats.get("skipped", 0))
        who = self.config.user_name.strip()
        if errors:
            self._show_toast(
                f"Organized {len(records)} · Skipped {skipped} · Failed {len(errors)}",
                action_label="Review issues",
                undo_cb=self._open_needs_attention,
                tone="error",
            )
            self._show_avatar_popup(
                "sad",
                f"Completed with issues ({len(errors)} failed)",
                f"Organized {len(records)} · Skipped {skipped} · {errors[0]}",
                action_label="Review issues",
                action_cb=self._open_needs_attention,
            )
        elif records:
            undo_cb = self._undo_last_batch_direct if len(records) > 1 else self._undo_last_direct
            skip_note = f" · {skipped} skipped" if skipped else ""
            self._show_toast(
                f"Organized {len(records)} file(s){skip_note} • Latest shown first",
                undo_cb=undo_cb,
            )
            self._show_avatar_popup(
                "happy",
                f"All sorted{', ' + who if who else ''}!",
                f"Organized {len(records)} file(s){skip_note} — newest files shown first.",
                action_label="Undo",
                action_cb=undo_cb,
            )
        else:
            self._show_toast("Watched folders are already clean")
            self._show_avatar_popup(
                "happy",
                f"Everything is clean{', ' + who if who else ''}!",
                "No pending files left to organize right now.",
            )
        self._mark_views_dirty_and_refresh_active()
        self._start_background_scan()

    # ------------------------------------------------------------------ Preview Selection & Ignore
    @property
    def _preview_rows(self):
        return self.preview_list_view.model_ref.proxies()

    def _toggle_select_all_preview(self) -> None:
        entries = self.preview_list_view.model_ref.entries
        if not entries:
            return
        any_unchecked = any(not e.checked for e in entries)
        self.preview_list_view.model_ref.set_all_checked(any_unchecked)

    def _update_preview_selection_count(self) -> None:
        entries = self.preview_list_view.model_ref.entries
        selected = sum(1 for e in entries if e.checked and not e.plan.is_exact_duplicate)
        checked_any = sum(1 for e in entries if e.checked)
        self.apply_selected_btn.setText(f"Organize selected ({selected})" if selected else "Organize selected")
        self.apply_selected_btn.setEnabled(selected > 0)
        self.trash_selected_btn.setText(f"Trash selected ({checked_any})" if checked_any else "Trash selected")
        self.trash_selected_btn.setEnabled(checked_any > 0)
        all_checked = bool(entries) and all(e.checked for e in entries)
        self.select_all_btn.setText("Select none" if all_checked else "Select all")
        # Selection actions only make sense when there is something to select
        has_rows = bool(entries)
        self.select_all_btn.setEnabled(has_rows)
        self.select_all_btn.setCursor(
            Qt.CursorShape.PointingHandCursor if has_rows else Qt.CursorShape.ArrowCursor
        )
        for btn, tip_on in (
            (self.apply_selected_btn, "Sort the checked files into their planned folders"),
            (self.trash_selected_btn, "Move the checked files to the Trash (asks first)"),
            (self.select_all_btn, "Check or uncheck every pending file"),
        ):
            if btn.isEnabled():
                btn.setToolTip(tip_on)
            else:
                btn.setToolTip("No pending files" if not has_rows else "Check one or more files first")
            if btn is not self.select_all_btn:
                btn.setCursor(Qt.CursorShape.PointingHandCursor if btn.isEnabled() else Qt.CursorShape.ArrowCursor)

    def _trash_selected_preview(self) -> None:
        targets = [e.plan.source_path for e in self.preview_list_view.model_ref.entries if e.checked and e.plan.source_path.exists()]
        if not targets:
            return
        total_b = sum(p.stat().st_size for p in targets if p.exists())
        preview_names = ", ".join(p.name for p in targets[:4])
        if len(targets) > 4:
            preview_names += f", +{len(targets) - 4} more"
        confirmed = ConfirmDialog.ask(
            parent=self,
            palette=self.palette,
            title=f"Move {len(targets)} file(s) to OS Trash?",
            message=f"Selected: {preview_names}\n\nNothing is permanently deleted — files are moved to your OS Trash and can be restored anytime.",
            confirm_text="Move to Trash",
            cancel_text="Keep files",
            detail_pill=f"Recoverable space: {format_bytes(total_b)}",
            tone="warning",
        )
        if not confirmed:
            return
        trashed = 0
        for p in targets:
            ok, _ = move_to_trash(p)
            if ok:
                trashed += 1
        self._show_toast(f"Moved {trashed} file(s) to OS Trash")
        self._start_background_scan()

    def _ignore_filename(self, filename: str) -> None:
        if filename not in self.config.ignore_filenames:
            self.config.ignore_filenames.append(filename)
            self.config.save()
        self.ignored_lbl.setText(f"{len(self.config.ignore_filenames)} ignored")
        self.ignore_patterns_input.setText(", ".join(self.config.ignore_filenames))
        self._show_toast(f"Ignored '{filename}'", undo_cb=lambda: self._unignore_filename(filename))
        self._start_background_scan()

    def _ignore_once_plan(self, row_idx: int) -> None:
        entries = self.preview_list_view.model_ref.entries
        if not (0 <= row_idx < len(entries)):
            return
        target_plan = entries[row_idx].plan
        self._all_plans = [p for p in self._all_plans if p.source_path != target_plan.source_path]
        self._render_dry_run_plans(self._all_plans)
        self._update_summary_tiles()
        self._update_preview_badge()
        self._show_toast(f"Skipped '{target_plan.source_path.name}' once for this scan")

    def _ignore_temporarily(self, filename: str, hours: float = 24.0) -> None:
        self.config.add_temporary_ignore(filename, hours=hours)
        self.config.save()
        self._show_toast(
            f"Ignored '{filename}' for {int(hours)}h",
            undo_cb=lambda: self._remove_ignored_item(filename),
        )
        self._start_background_scan()

    def _remove_ignored_item(self, filename: str) -> None:
        self.config.remove_ignore(filename)
        self.config.save()
        self.ignored_lbl.setText(f"{len(self.config.ignore_filenames)} ignored")
        self.ignore_patterns_input.setText(", ".join(self.config.ignore_filenames))
        self._show_toast(f"Removed ignore for '{filename}' — scanning without auto-moving")
        self._start_background_scan()

    def _destination_dropdown_options(self) -> List[Tuple[str, str]]:
        options: List[Tuple[str, str]] = []
        for cat_name, sub_list in self._move_targets():
            options.append((cat_name, cat_name))
            for sub_name in sub_list:
                options.append((f"{cat_name} / {sub_name}", f"{cat_name}/{sub_name}"))
        return options

    def _open_plan_review_dialog(self, row_idx: int) -> bool:
        entries = self.preview_list_view.model_ref.entries
        if not (0 <= row_idx < len(entries)):
            return False
        plan = entries[row_idx].plan
        dlg = PlanReviewDialog(
            palette=self.palette,
            plan=plan,
            target_options=self._destination_dropdown_options(),
            parent=self,
        )
        if dlg.exec() != QDialog.DialogCode.Accepted:
            return False
        if dlg.result_action == "ignore_once":
            self._ignore_once_plan(row_idx)
            return False
        if dlg.result_action == "ignore_24h":
            self._ignore_temporarily(plan.source_path.name, hours=24.0)
            return False
        if dlg.result_action == "ignore_always":
            self._ignore_filename(plan.source_path.name)
            return False
        if dlg.result_action == "approve":
            orig_cat = plan.classification.category
            orig_sub = plan.classification.subcategory
            plan.classification.category = dlg.selected_category
            plan.classification.subcategory = dlg.selected_subcategory
            root_dir = plan.source_root or self._ai_reorg_folder or plan.source_path.parent
            target_dir = (
                root_dir / dlg.selected_category / dlg.selected_subcategory
                if dlg.selected_subcategory
                else root_dir / dlg.selected_category
            )
            chosen_name = dlg.selected_filename or plan.dest_path.name
            plan.dest_path = unique_destination_path(target_dir, chosen_name)
            plan.status = "ready"
            plan.approved = True
            if plan.classification.method.startswith("ollama"):
                changed = (
                    dlg.selected_category != orig_cat
                    or (dlg.selected_subcategory or "") != (orig_sub or "")
                )
                plan.ai_decision = "corrected" if changed else "accepted"
            plan.plan_signature = compute_plan_signature(plan)
            if dlg.create_rule and (dlg.selected_category != orig_cat or dlg.selected_subcategory != orig_sub):
                kw = suggest_keyword_from_filename(plan.source_path.stem)
                if kw:
                    self._learn_rule_keyword(dlg.selected_category, dlg.selected_subcategory or None, kw)
            self.preview_list_view.model_ref.refresh_row(row_idx, checked=True)
            self._show_toast(f"Updated move for '{plan.source_path.name}'")
            return True
        return False

    def _open_conflict_dialog(self, row_idx: int) -> bool:
        entries = self.preview_list_view.model_ref.entries
        if not (0 <= row_idx < len(entries)):
            return False
        plan = entries[row_idx].plan
        dlg = ConflictResolutionDialog(
            palette=self.palette,
            plan=plan,
            on_open_duplicate_radar=self._review_global_duplicates,
            parent=self,
        )
        if dlg.exec() != QDialog.DialogCode.Accepted:
            return False
        if dlg.choice == "keep_both":
            plan.status = "ready"
            plan.approved = True
            if plan.classification.method.startswith("ollama"):
                changed = (
                    dlg.selected_category != orig_cat
                    or (dlg.selected_subcategory or "") != (orig_sub or "")
                )
                plan.ai_decision = "corrected" if changed else "accepted"
            plan.plan_signature = compute_plan_signature(plan)
            self.preview_list_view.model_ref.refresh_row(row_idx, checked=True)
            return True
        if dlg.choice == "choose_dest":
            return self._open_plan_review_dialog(row_idx)
        if dlg.choice == "skip":
            self.preview_list_view.model_ref.refresh_row(row_idx, checked=False)
            return True
        return False

    def _open_preview_context_menu(self, row_idx: int, global_pos: QPoint) -> None:
        entries = self.preview_list_view.model_ref.entries
        if not (0 <= row_idx < len(entries)):
            return
        plan = entries[row_idx].plan
        popup = self._action_popup()
        popup.add_action("Review destination…", lambda: self._open_plan_review_dialog(row_idx))
        if plan.status == "conflict":
            popup.add_action("Resolve conflict…", lambda: self._open_conflict_dialog(row_idx))
        popup.add_header("Ignore")
        popup.add_action("This time only", lambda: self._ignore_once_plan(row_idx))
        popup.add_action("For 24 hours", lambda: self._ignore_temporarily(plan.source_path.name, hours=24.0))
        popup.add_action("Always", lambda: self._ignore_filename(plan.source_path.name))
        popup.popup_at(global_pos, min_width=220)

    def _unignore_filename(self, filename: str) -> None:
        self.config.ignore_filenames = [f for f in self.config.ignore_filenames if f != filename]
        self.config.save()
        self.ignored_lbl.setText(f"{len(self.config.ignore_filenames)} ignored")
        self.ignore_patterns_input.setText(", ".join(self.config.ignore_filenames))
        self._start_background_scan()

    def _clear_ignored_files(self) -> None:
        self.config.ignore_filenames = []
        self.config.save()
        self.ignored_lbl.setText("0 ignored")
        self.ignore_patterns_input.clear()
        self._show_toast("Cleared all ignored files")
        self._start_background_scan()

    # ------------------------------------------------------------------ Move-to Reclassification
    def _move_targets(self) -> List[Tuple[str, List[str]]]:
        targets: List[Tuple[str, List[str]]] = [
            (self.config.screenshots_folder, []),
            ("Images", []),
            (self.config.pdfs_folder, list(self.config.pdf_rules.keys()) + [self.config.pdf_fallback_folder]),
        ]
        seen = {t[0].lower() for t in targets}
        for cat in self.config.category_extensions.keys():
            if cat.lower() not in seen:
                targets.append((cat, []))
                seen.add(cat.lower())
        custom_list, req_list, _counts = self._discover_overflow_categories()
        for folder in custom_list + req_list:
            if folder.lower() not in seen:
                targets.append((folder, []))
                seen.add(folder.lower())
        return targets

    def _open_move_menu_for_record(self, record_id: int, global_pos: QPoint) -> None:
        rec = self.store.get_record(record_id)
        popup = FloatingDropdownPopup(self.palette, compact=True, parent=self)
        populate_move_destinations(
            popup,
            self._move_targets(),
            current_category=rec.category if rec else None,
            current_subcategory=rec.subcategory if rec else None,
            include_trash=True,
        )

        def _chosen(_idx: int, data: object) -> None:
            if not isinstance(data, tuple) or not data:
                return
            if data[0] == "trash":
                self._trash_organized_record(record_id)
            elif data[0] == "move" and not (rec and data[1] == rec.category and data[2] == rec.subcategory):
                self._reclassify_record(record_id, data[1], data[2])

        popup.item_selected.connect(_chosen)
        self._move_popup = popup  # keep alive while open
        popup.popup_at(global_pos, min_width=240)

    def _trash_organized_record(self, record_id: int) -> None:
        rec = self.store.get_record(record_id)
        if not rec:
            return
        confirmed = ConfirmDialog.ask(
            parent=self,
            palette=self.palette,
            title=f"Move '{rec.filename}' to OS Trash?",
            message="DropSort never permanently deletes files. You can restore this file anytime from your OS Trash.",
            confirm_text="Move to Trash",
            cancel_text="Keep file",
            detail_pill=f"Size: {format_bytes(rec.file_size)}",
            tone="warning",
        )
        if not confirmed:
            return
        ok, msg = self.organizer.trash_organized_record(record_id)
        if ok:
            self._show_toast(msg)
        else:
            ConfirmDialog.notify(self, self.palette, "Trash Notice", msg, tone="warning")
        self._mark_views_dirty_and_refresh_active()

    def _reclassify_record(self, record_id: int, new_cat: str, new_sub: Optional[str]) -> None:
        rec = self.store.get_record(record_id)
        domains = get_download_origin_domains(Path(rec.dest_path)) if rec else []
        ok, msg = self.organizer.reclassify_move(record_id, new_cat, new_sub)
        if ok:
            dest_spec = f"{new_cat}/{new_sub}" if new_sub else new_cat
            learned_automatically = False

            if rec is not None:
                sugg = record_correction_pattern(
                    self.config,
                    rec.filename,
                    Path(rec.filename).suffix,
                    new_cat,
                    new_sub,
                )
                if sugg is not None:
                    self.config.save()
                    if hasattr(self, "rule_kpi_suggestions"):
                        self._refresh_custom_rules_ui()

            # Check if download origin domain is unlearned and repeat-corrected
            new_domain = next(
                (d for d in domains if d not in self.config.domain_rules),
                None,
            )
            kw = suggest_keyword_from_filename(rec.filename) if rec else None
            learned_target: Optional[List[str]] = None
            if kw and new_cat == self.config.pdfs_folder and new_sub and new_sub != self.config.pdf_fallback_folder:
                learned_target = self.config.pdf_rules.get(new_sub, [])
            elif kw and new_cat != self.config.pdfs_folder:
                learned_target = self.config.custom_keyword_rules.get(new_cat, [])
            else:
                kw = None

            sig_kind, sig_val = (
                ("domain", new_domain)
                if new_domain
                else (("keyword", kw) if (kw and learned_target is not None and kw not in [x.lower() for x in learned_target]) else ("", ""))
            )
            if sig_kind and sig_val:
                ck = (sig_kind, sig_val, dest_spec)
                self._override_signal_counts[ck] = self._override_signal_counts.get(ck, 0) + 1
                if self._override_signal_counts[ck] >= 2:
                    if sig_kind == "domain":
                        self._learn_domain_rule(sig_val, dest_spec)
                    else:
                        self._learn_rule_keyword(new_cat, new_sub, sig_val)
                    learned_automatically = True

            if not learned_automatically and new_domain:
                self._show_toast(
                    msg,
                    undo_cb=lambda d=new_domain, target=dest_spec: self._learn_domain_rule(d, target),
                    action_label=f"Always {new_domain}",
                )
            elif not learned_automatically and kw and learned_target is not None and kw not in [x.lower() for x in learned_target]:
                self._show_toast(
                    msg,
                    undo_cb=lambda c=new_cat, s=new_sub, k=kw: self._learn_rule_keyword(c, s, k),
                    action_label=f"Remember '{kw}'",
                )
            elif not learned_automatically:
                self._show_toast(msg)
        else:
            ConfirmDialog.notify(self, self.palette, "Move Failed", msg, tone="warning")
        self._mark_views_dirty_and_refresh_active()

    def _learn_domain_rule(self, domain: str, dest_spec: str) -> None:
        clean_dom = domain.strip().lower().lstrip(".")
        if not clean_dom or not dest_spec:
            return
        self.config.domain_rules[clean_dom] = dest_spec
        self.config.save()
        if self._rule_mode == "domains":
            self._populate_rule_list(select_name=dest_spec)
        self._show_toast(f"Learned source rule: {clean_dom} → {dest_spec}")
        self._start_background_scan()

    def _mark_views_dirty_and_refresh_active(self) -> None:
        """Refresh only the visible tab now and defer hidden tabs until visited."""
        self._latest_dirty = True
        self._history_dirty = True
        self._preview_dirty = True
        self._analytics_dirty = True
        cur = self.pages.currentIndex()
        if cur == 0:
            self._refresh_latest()
        elif cur == 1:
            self._render_dry_run_plans(self._all_plans)
        elif cur == 2:
            self._refresh_history()
        elif cur == 3:
            self._refresh_analytics()
        else:
            self._update_summary_tiles()

    def _learn_rule_keyword(self, category: str, subcategory: Optional[str], keyword: str) -> None:
        clean_kw = keyword.strip().lower()
        if not clean_kw:
            return
        if category == self.config.pdfs_folder and subcategory:
            target_list = self.config.pdf_rules.setdefault(subcategory, [])
            if clean_kw not in [x.lower() for x in target_list]:
                target_list.append(clean_kw)
            self.config.save()
            if self._rule_mode == "pdf":
                self._populate_rule_list(select_name=subcategory)
            self._show_toast(f"Learned '{clean_kw}' → PDFs / {subcategory}")
        else:
            target_list = self.config.custom_keyword_rules.setdefault(category, [])
            if clean_kw not in [x.lower() for x in target_list]:
                target_list.append(clean_kw)
            self.config.save()
            if self._rule_mode == "custom":
                self._populate_rule_list(select_name=category)
            self._show_toast(f"Learned '{clean_kw}' → {category}")
        self._start_background_scan()

    # ------------------------------------------------------------------ Theme & Views
    def _apply_theme(self) -> None:
        if self._applying_theme:
            return
        self._applying_theme = True
        try:
            effective = resolve_effective_theme(self.config.theme)
            self.palette = get_palette(effective)
            reduce_anim = bool(getattr(self.config, "reduce_animations", False))
            if hasattr(self, "root_stack") and hasattr(self.root_stack, "set_animations_enabled"):
                self.root_stack.set_animations_enabled(not reduce_anim)
            if hasattr(self, "pages") and hasattr(self.pages, "set_animations_enabled"):
                self.pages.set_animations_enabled(not reduce_anim)
            self.setUpdatesEnabled(False)
            try:
                app = QApplication.instance()
                if app is not None:
                    app_pal = app.palette()
                    app_pal.setColor(QPalette.ColorRole.Window, QColor(self.palette.bg_canvas))
                    app_pal.setColor(QPalette.ColorRole.WindowText, QColor(self.palette.text_primary))
                    app_pal.setColor(QPalette.ColorRole.Base, QColor(self.palette.bg_surface))
                    app_pal.setColor(QPalette.ColorRole.AlternateBase, QColor(self.palette.bg_surface_alt))
                    app_pal.setColor(QPalette.ColorRole.Text, QColor(self.palette.text_primary))
                    app_pal.setColor(QPalette.ColorRole.Button, QColor(self.palette.bg_surface))
                    app_pal.setColor(QPalette.ColorRole.ButtonText, QColor(self.palette.text_primary))
                    app_pal.setColor(QPalette.ColorRole.PlaceholderText, QColor(self.palette.text_muted))
                    tip_bg = QColor("#1D1D1F") if self.palette.name == "light" else QColor("#2B303B")
                    app_pal.setColor(QPalette.ColorRole.ToolTipBase, tip_bg)
                    app_pal.setColor(QPalette.ColorRole.ToolTipText, QColor("#FFFFFF"))
                    app.setPalette(app_pal)
                self.setStyleSheet(build_stylesheet(self.palette))
                logo_bg = "#0F172A" if self.palette.name == "light" else self.palette.accent
                self.logo_lbl.setStyleSheet(
                    f"background-color: {logo_bg}; border-radius: 14px; border: none;"
                )
                self.logo_lbl.setPixmap(
                    render_svg_pixmap("logo", color="#FFFFFF", size=17, accent="#FFFFFF")
                )
                self.fab_btn.set_palette(self.palette)
                for bar in (getattr(self, "history_chip_bar", None), getattr(self, "rules_chip_bar", None)):
                    if bar is not None:
                        bar.apply_palette(self.palette)
                if hasattr(self, "sidebar_hover_pill"):
                    self.sidebar_hover_pill.apply_palette(self.palette)
                if hasattr(self, "tooltip_manager"):
                    self.tooltip_manager.apply_palette(self.palette)
                for hb in getattr(self, "_hint_badges", []):
                    hb.apply_palette(self.palette)
                self._apply_sidebar_collapsed_content(self._sidebar_collapsed)
                self._apply_header_density(self._breakpoint == Breakpoint.COMPACT)
                theme_icon = "sun" if self.palette.name == "dark" else "moon"
                self.theme_toggle_btn.setIcon(render_svg_icon(theme_icon, color=self.palette.text_secondary, size=18))
                if (self.config.theme or "").strip().lower() in {"system", "auto"}:
                    self.theme_toggle_btn.setToolTip(
                        f"Theme: Match system ({effective.title()}) — click to switch, right-click for options"
                    )
                else:
                    self.theme_toggle_btn.setToolTip(
                        f"Theme: {effective.title()} — click to switch, right-click to Match system"
                    )
                self.search_bar.apply_palette(self.palette)
                for le in (getattr(self, "settings_search_input", None), getattr(self, "rules_search_input", None)):
                    if le is not None:
                        sync_lineedit_clear_icon(le, self.palette)
                self.progress_strip.apply_palette(self.palette)
                self._style_sky_bar()
                self.toast.apply_palette(self.palette)
                self.popup_widget.apply_palette(self.palette)
                if hasattr(self, "floating_folder"):
                    self.floating_folder.apply_palette(self.palette)
                    self.floating_folder.set_reduce_motion(reduce_anim)
                if hasattr(self, "drop_overlay"):
                    self.drop_overlay.apply_palette(self.palette)

                for tile in (self.tile_organized, self.tile_pending, self.tile_folders):
                    tile.apply_palette(self.palette)
                if hasattr(self, "rule_kpi_total"):
                    for tile in (self.rule_kpi_total, self.rule_kpi_active, self.rule_kpi_conflicts, self.rule_kpi_suggestions):
                        tile.apply_palette(self.palette)
                for sw in self._switches:
                    sw.set_palette(self.palette)
                for row in self._setting_rows:
                    row.apply_palette(self.palette)
                for combo in self._combos:
                    combo.apply_palette(self.palette)
                for panel in getattr(self, "_collapsible_panels", []):
                    panel.apply_palette(self.palette)
                if hasattr(self, "_settings_adv_nav_toggle"):
                    self._style_settings_adv_nav_toggle()
                if hasattr(self, "more_chips_popup"):
                    self.more_chips_popup.apply_palette(self.palette)
                for card in getattr(self, "_preset_cards", {}).values():
                    card.apply_palette(self.palette)
                self._style_preview_issues_banner()
                self._style_tester_visual_card()
                self.root_stack.set_transition_bg(self.palette.bg_canvas)
                self.pages.set_transition_bg(self.palette.bg_canvas)
                if self._mac_chrome_applied and get_os_name() == "macos":
                    sync_macos_appearance(int(self.winId()), dark_mode=(self.palette.name == "dark"))
                if hasattr(self, "onboarding_view"):
                    if self.root_stack.currentIndex() == 0:
                        self.onboarding_view.apply_palette(self.palette)
                        self.onboarding_view.stack.set_transition_bg(self.palette.bg_canvas)
                        self._onboarding_palette_dirty = False
                    else:
                        self._onboarding_palette_dirty = True

                self.latest_list_view.apply_palette(self.palette)
                if hasattr(self, "latest_table"):
                    self.latest_table.apply_palette(self.palette)
                if hasattr(self, "update_banner"):
                    self.update_banner.apply_palette(self.palette)
                self.preview_list_view.apply_palette(self.palette)
                self.history_list_view.apply_palette(self.palette)
                self.analytics_page.apply_palette(self.palette)
                self.latest_empty_logo.apply_palette(self.palette)
                self.latest_empty_title.setStyleSheet(
                    f"color: {self.palette.text_primary}; font-size: 16px; font-weight: 600;"
                )
                self.latest_empty_hint.setStyleSheet(f"color: {self.palette.text_muted}; font-size: 12.5px;")
                self.latest_nomatch_title.setStyleSheet(
                    f"color: {self.palette.text_primary}; font-size: 15px; font-weight: 500;"
                )
                self.latest_nomatch_hint.setStyleSheet(f"color: {self.palette.text_muted}; font-size: 12.5px;")
                self.preview_empty_lbl.setStyleSheet(f"color: {self.palette.text_muted}; font-size: 13px;")
                self.history_empty_lbl.setStyleSheet(f"color: {self.palette.text_muted}; font-size: 13px;")

                self._refresh_nav_styles(force=True)
                self._refresh_chip_styles(force=True)
                self._refresh_history_chips()
                self._refresh_folder_controls(force=True)
                self._refresh_profile_ui()
                self._sync_watch_state()
                self._update_tray_icon()
                self._last_styled_palette_name = self.palette.name
            finally:
                self.setUpdatesEnabled(True)
        finally:
            self._applying_theme = False

    def _on_system_color_scheme_changed(self, _scheme=None) -> None:
        if (self.config.theme or "").strip().lower() in {"system", "auto"}:
            self._apply_theme()

    def _set_theme_mode(self, mode: str) -> None:
        clean = mode if mode in ("light", "dark", "system") else "light"
        self.config.theme = clean
        self.config.save()
        if hasattr(self, "theme_combo"):
            idx = self.theme_combo.findData(clean)
            if idx >= 0:
                self.theme_combo.setCurrentIndex(idx)
        self._apply_theme()

    def _open_theme_menu(self, _pos=None) -> None:
        pop = FloatingDropdownPopup(self.palette, parent=self)
        self._active_action_popup = pop
        cur = (self.config.theme or "light").strip().lower()
        for mode, lbl in (("light", "Light"), ("dark", "Dark"), ("system", "Match system")):
            pop.add_option(lbl, userData=mode, checked=(cur == mode))
        pop.item_selected.connect(lambda _idx, data: self._set_theme_mode(str(data)))
        pop.popup_below(self.theme_toggle_btn, min_width=165)

    def _toggle_theme_quick(self) -> None:
        next_mode = "dark" if self.palette.name == "light" else "light"
        self._set_theme_mode(next_mode)

    def _on_analytics_tab_changed(self, idx: int) -> None:
        self.config.analytics_active_tab = idx
        self.config.save()

    def _on_analytics_filters_changed(self) -> None:
        days = int(self.analytics_page.period_combo.currentData() or 0)
        self.config.analytics_period_days = days
        self.config.save()
        self._refresh_analytics()

    def _on_analytics_drill(self, kind: str, value: str) -> None:
        if kind == "category" and value:
            self._select_category_filter(value)
            self._switch_page(0)
        elif kind == "history_issues":
            self._select_history_status("issues")
            self._switch_page(2)
        elif kind == "history_restored":
            self._select_history_status("restored")
            self._switch_page(2)
        elif kind == "date":
            self._select_history_status("all")
            self._switch_page(2)

    def _record_analytics_report(self, rcfg, out_path: Path) -> None:
        self.store.record_report(
            template=rcfg.template,
            title=rcfg.title,
            period_label=rcfg.period_label,
            folder_scope=rcfg.folder_scope,
            fmt=rcfg.fmt,
            output_path=out_path,
            include_paths=rcfg.include_paths,
        )
        # Protect generated report file if saved inside a watched directory
        self.store.add_restoration_protection(out_path, mode="until_manual")
        self._refresh_analytics()

    def _remove_analytics_report(self, report_id: int) -> None:
        self.store.remove_report_entry(report_id)
        self._refresh_analytics()

    def _refresh_analytics(self) -> None:
        import shutil as _shutil

        self._analytics_dirty = False
        folder_filter = "" if self._active_folder == "All" else self._active_folder
        scope_name = (
            "All watched folders"
            if self._active_folder == "All"
            else (Path(self._active_folder).name or self._active_folder)
        )
        days_raw = self.analytics_page.period_combo.currentData()
        days = int(days_raw) if days_raw is not None else 14
        mode_filter = str(self.analytics_page.mode_filter_combo.currentData() or "All")
        summary = self.store.get_module04_analytics(
            source_root=folder_filter,
            days=days,
            mode_filter=mode_filter,
            watch_dirs=self.config.watch_dirs,
        )
        records_snap = self.store.get_latest(limit=500, status="all", source_root=folder_filter)
        reports_hist = self.store.list_reports()
        ai_runtime = {
            "ollama_enabled": bool(self.config.use_ollama_fallback),
            "ollama_model": self.config.ollama_model,
            "ocr_available": bool(_shutil.which("tesseract")),
        }
        self.analytics_page.update_data(
            summary,
            scope_name=scope_name,
            records=records_snap,
            report_history=reports_hist,
            ai_runtime_state=ai_runtime,
        )

    def _switch_page(self, index: int) -> None:
        if index == 0 and self._latest_dirty:
            self._refresh_latest()
        elif index == 1 and self._preview_dirty:
            self._render_dry_run_plans(self._all_plans)
        elif index == 2 and self._history_dirty:
            self._refresh_history()
        elif index == 3 and self._analytics_dirty:
            self._refresh_analytics()

        self.pages.setCurrentIndexAnimated(index)
        # Keep header actions scoped to file-workflow screens to reduce visual noise
        is_file_page = index in (0, 1, 2)
        if hasattr(self, "manage_folders_btn"):
            self.manage_folders_btn.setVisible(is_file_page)
        if hasattr(self, "open_dl_btn"):
            self.open_dl_btn.setVisible(is_file_page)
        if hasattr(self, "fab_btn"):
            self.fab_btn.setVisible(is_file_page)
        if index == 5 and hasattr(self, "settings_stack"):
            self._switch_settings_section(self.settings_stack.currentIndex())
        titles = [
            ("Latest", self._latest_subtitle()),
            ("Preview", "Select which pending files to sort, ignore, or move to Trash."),
            ("History", "Chronological log of batches and files DropSort organized or restored."),
            ("Analytics", "Detailed storage sorted, 14-day activity trends, PDF topics, and methods."),
            ("Rules", "Customize PDF subfolders, filename keyword rules, and file extensions."),
            ("Settings", "Choose how DropSort watches, sorts, and protects your files."),
        ]
        title, sub = titles[index]
        self.page_title.setText(title)
        self.page_subtitle.setText(sub)
        self._refresh_sky_bar()
        self._refresh_nav_styles()
        if index == 1 and not self._all_plans:
            self._start_background_scan()
        elif index == 5:
            self._refresh_system_health()

    def _on_search_changed(self, _text: str) -> None:
        if self.pages.currentIndex() not in (0, 2):
            self._switch_page(0)
        self._search_timer.start()

    def _refresh_active_data_view(self) -> None:
        if self.pages.currentIndex() == 2:
            self._refresh_history()
        else:
            self._refresh_latest()

    def _refresh_nav_styles(self, force: bool = False) -> None:
        current = self.pages.currentIndex()
        pal_changed = force or (self._last_styled_palette_name != self.palette.name)
        for idx, btn in enumerate(self.nav_buttons):
            active = idx == current
            new_state = "true" if active else "false"
            if not pal_changed and btn.property("active") == new_state:
                continue
            btn.setProperty("active", new_state)
            icon_color = (
                self.palette.text_primary
                if active
                else ("#8A94A6" if self.palette.name == "light" else "#B4BCD0")
            )
            btn.setIcon(render_svg_icon(btn.property("icon_name"), color=icon_color, size=18))
            btn.style().unpolish(btn)
            btn.style().polish(btn)
        self._update_preview_badge()

    # ------------------------------------------------------------------ Responsive layout
    def _reflow_chips(self) -> None:
        """Show as many primary chips as fit; the rest are listed under "More ›"."""
        bar = getattr(self, "chips_bar_widget", None)
        if bar is None or not getattr(self, "chip_buttons", None):
            return
        spacing = bar.layout().spacing()
        fixed = sum(
            w.sizeHint().width() + spacing
            for w in (self.more_chips_btn, self.latest_view_feed_btn, self.latest_view_table_btn)
        ) + 16  # breathing room before the view toggle
        budget = bar.width() - fixed
        chip_spacing = self.chips_row.spacing()
        used = 0
        overflow: List[str] = []
        for i, (cat, btn) in enumerate(self.chip_buttons.items()):
            need = btn.sizeHint().width() + (chip_spacing if i else 0)
            fits = i == 0 or (not overflow and used + need <= budget)  # "All" always stays
            if fits:
                used += need
            else:
                overflow.append(cat)
            if btn.isHidden() == fits:
                btn.setVisible(fits)
        if overflow != self._overflow_chip_cats:
            self._overflow_chip_cats = overflow
            self._refresh_chip_styles()

    @staticmethod
    def _fit_empty_state(container: QWidget, illustration: QWidget) -> None:
        lay = container.layout()
        if lay is None:
            return
        m = lay.contentsMargins()
        needed = m.top() + m.bottom()
        for i in range(lay.count()):
            item = lay.itemAt(i)
            w = item.widget()
            if w is not None and w is not illustration:
                needed += w.sizeHint().height() + lay.spacing()
            elif w is None:
                needed += item.sizeHint().height()
        # Normal margins come from the build; remember them before tightening
        base = container.property("base_margins")
        if base is None:
            base = (m.left(), m.top(), m.right(), m.bottom())
            container.setProperty("base_margins", base)
        text_only = needed - (m.top() + m.bottom()) + base[1] + base[3]
        with_art = text_only + illustration.sizeHint().height() + lay.spacing()
        show = container.height() >= with_art
        if illustration.isVisible() != show and container.isVisible():
            illustration.setVisible(show)
        # Very short: tighten vertical padding so the hint and button never clip
        tight = container.height() < text_only
        lay.setContentsMargins(base[0], 12 if tight else base[1], base[2], 12 if tight else base[3])

    def _apply_breakpoint(self, force: bool = False) -> None:
        """Adapt chrome to the window width (compact rail, icon-only header actions)."""
        if not hasattr(self, "sidebar"):
            return  # resize during construction, before the UI exists
        bp = Breakpoint.for_width(self.width())
        if bp == self._breakpoint and not force:
            return
        previous, self._breakpoint = self._breakpoint, bp
        compact = bp == Breakpoint.COMPACT
        if compact and previous != Breakpoint.COMPACT and not self._sidebar_collapsed:
            self._set_sidebar_collapsed(True, persist=False)
            self._sidebar_auto_collapsed = True
        elif not compact and self._sidebar_auto_collapsed:
            self._sidebar_auto_collapsed = False
            if self._sidebar_collapsed:
                self._set_sidebar_collapsed(False, persist=False)
        self._apply_header_density(compact)

    def _apply_header_density(self, compact: bool) -> None:
        for btn in (getattr(self, "manage_folders_btn", None), getattr(self, "open_dl_btn", None)):
            if btn is None:
                continue
            label = str(btn.property("full_label") or "")
            if compact:
                btn.setText("")
                btn.setIcon(render_svg_icon(str(btn.property("icon_name")), color=self.palette.text_primary, size=16))
                btn.setIconSize(QSize(16, 16))
                btn.setToolTip(label)
                btn.setAccessibleName(label)
                btn.setFixedWidth(38)
            else:
                btn.setText(label)
                btn.setIcon(QIcon())
                btn.setToolTip("")
                btn.setMinimumWidth(0)
                btn.setMaximumWidth(16777215)
        for btn in (getattr(self, "export_history_btn", None), getattr(self, "undo_batch_btn", None)):
            if btn is not None and btn.property("full_label"):
                btn.setText(btn.property("short_label" if compact else "full_label"))
        if hasattr(self, "settings_nav_panel"):
            self.settings_nav_panel.setFixedWidth(196 if compact else 214)
        if hasattr(self, "fab_btn"):
            self.fab_btn.set_compact(compact)
            self.fab_btn.setMinimumWidth(124 if compact else 148)

    def _on_screen_changed(self, screen=None) -> None:
        """Re-fit type and the minimum size when moved to another display."""
        scr = screen or (self.windowHandle().screen() if self.windowHandle() else None)
        if scr is None:
            return
        self.setMinimumSize(responsive.minimum_window_size(scr.availableGeometry().size()))
        if responsive.update(scr):
            self._after_text_scale_change()

    def _after_text_scale_change(self) -> None:
        if hasattr(self, "fab_btn"):
            self.fab_btn.refresh_responsive()
        self._reflow_chips()
        self.update()

    def _primary_chip_categories(self) -> List[str]:
        """Return the 6 primary filter chips displayed directly on the Latest bar."""
        return [
            "All",
            self.config.screenshots_folder,
            "Images",
            self.config.pdfs_folder,
            "Documents",
            "Archives",
        ]

    def _scan_watched_custom_folders(self) -> List[str]:
        """Discover non-system top-level folders created inside active watched directory(ies)."""
        reg = get_extension_registry()
        roots = (
            [Path(self._active_folder).expanduser()]
            if self._active_folder != "All"
            else [Path(d).expanduser() for d in self.config.watch_dirs]
        )
        bundle_suffixes = (".app", ".framework", ".bundle", ".plugin", ".appex")
        found: List[str] = []
        seen: set = set()
        for root in roots:
            if not root.exists() or not root.is_dir():
                continue
            try:
                children = sorted(root.iterdir(), key=lambda p: p.name.lower())
            except OSError:
                continue
            for entry in children:
                if not entry.is_dir() or entry.is_symlink():
                    continue
                name = entry.name
                low = name.lower()
                if not name or name.startswith(".") or any(low.endswith(s) for s in bundle_suffixes):
                    continue
                if low in reg.protected_dir_names or low in reg.project_build_dirs:
                    continue
                try:
                    if any((entry / vcs).is_dir() for vcs in (".git", ".svn", ".hg")):
                        continue
                except OSError:
                    continue
                if low not in seen:
                    seen.add(low)
                    found.append(name)
        return found

    def _discover_overflow_categories(self) -> Tuple[List[str], List[str], Dict[str, int]]:
        """Collect custom/newly created folders and remaining required categories for the More dropdown."""
        reg = get_extension_registry()
        folder_filter = "" if self._active_folder == "All" else self._active_folder
        counts = self.store.get_category_counts(source_root=folder_filter)
        primary = self._primary_chip_categories()
        primary_low = {c.lower() for c in primary}
        registry_names_low = {c.name.lower() for c in reg.categories}

        custom_folders: List[str] = []
        seen: set = set(primary_low)

        def _add_custom(name: str) -> None:
            clean = (name or "").strip()
            low = clean.lower()
            if not clean or low in seen:
                return
            seen.add(low)
            custom_folders.append(clean)

        # 1. User-defined rule folders & extension mappings
        for name in self.config.custom_keyword_rules.keys():
            if name.lower() not in registry_names_low:
                _add_custom(name)
        for dest in self.config.domain_rules.values():
            top = (dest or "").split("/", 1)[0].strip()
            if top and top.lower() not in registry_names_low:
                _add_custom(top)
        for name in self.config.category_extensions.keys():
            if (
                name.lower() not in registry_names_low
                and name != self.config.other_folder
                and (not self.config.use_extension_registry or name not in DEFAULT_CATEGORY_EXTENSIONS)
            ):
                _add_custom(name)

        # 2. Newly created or existing folders on disk in watched folder(s)
        for disk_name in self._scan_watched_custom_folders():
            if disk_name.lower() not in registry_names_low:
                _add_custom(disk_name)

        # 3. Categories present in organized history not in standard registry
        for cat_name in counts.keys():
            if cat_name.lower() not in registry_names_low:
                _add_custom(cat_name)

        # 4. Required enabled registry categories (active/with files first, then remaining enabled)
        enabled_candidates: List[str] = []
        for cat in reg.categories:
            if cat.name.lower() in seen:
                continue
            if self.config.is_category_enabled(cat.id) or counts.get(cat.name, 0) > 0:
                enabled_candidates.append(cat.name)
                seen.add(cat.name.lower())
        for disk_name in self._scan_watched_custom_folders():
            if disk_name.lower() not in seen:
                enabled_candidates.append(disk_name)
                seen.add(disk_name.lower())

        enabled_candidates.sort(key=lambda n: (-counts.get(n, 0), 0 if counts.get(n, 0) > 0 else 1))
        return custom_folders, enabled_candidates, counts

    def _populate_more_chips_menu(self) -> None:
        self.more_chips_popup.clear_items()
        self.more_chips_popup.apply_palette(self.palette)
        custom_list, category_list, counts = self._discover_overflow_categories()
        hidden_primary = [c for c in getattr(self, "_overflow_chip_cats", []) if c not in category_list]
        category_list = hidden_primary + list(category_list)

        def _add_folder_item(cat_name: str) -> None:
            cnt = counts.get(cat_name, 0)
            label = f"{cat_name}  ({cnt})" if cnt > 0 else cat_name
            col = category_color(cat_name, self.palette)
            icon = render_svg_icon("folder", color=col, size=16)
            self.more_chips_popup.add_option(
                label,
                userData=cat_name,
                icon=icon,
                selected=(cat_name == self._active_category),
            )

        if custom_list:
            for cname in custom_list:
                _add_folder_item(cname)
            if category_list:
                self.more_chips_popup.add_separator()

        for cname in category_list:
            _add_folder_item(cname)

        self.more_chips_popup.add_separator()
        self.more_chips_popup.add_option(
            "Pinned (Favorites)",
            userData="__FAVORITES__",
            icon=render_svg_icon(
                "latest",
                color=self.palette.text_pill_active if self.palette.name == "dark" else self.palette.accent,
                size=15,
            ),
            selected=self._favorites_only,
        )
        self.more_chips_popup.add_option(
            "New Folder…",
            userData="__NEW_FOLDER__",
            icon=render_svg_icon("plus", color=self.palette.text_secondary, size=15),
        )

    def _on_more_chip_selected(self, _idx: int, data: object) -> None:
        if data == "__NEW_FOLDER__":
            self._create_custom_folder_from_filter()
            return
        if data == "__FAVORITES__":
            self._favorites_only = True
            self._active_category = "All"
            self._refresh_chip_styles()
            self._refresh_latest()
            return
        if data:
            self._select_category_filter(str(data))

    def _open_more_chips_menu(self) -> None:
        self._populate_more_chips_menu()
        self.more_chips_popup.popup_below(self.more_chips_btn, min_width=220)

    def _create_custom_folder_from_filter(self) -> None:
        raw_name = ConfirmDialog.prompt_text(
            parent=self,
            palette=self.palette,
            title="New Destination Folder",
            message="Create a new folder inside your watched directory and add it to the filter menu.",
            placeholder="e.g. Tax 2026, Client Docs, Invoices",
            confirm_text="Create Folder",
        )
        if not raw_name:
            return
        folder_name = raw_name.strip().replace("/", " ").replace("\\", " ").strip()
        if not folder_name or folder_name.startswith("."):
            ConfirmDialog.notify(
                self,
                self.palette,
                "Invalid Folder Name",
                "Please enter a standard folder name without leading dots or slashes.",
                tone="warning",
            )
            return

        target_root = (
            Path(self._active_folder).expanduser()
            if self._active_folder != "All"
            else Path(self.config.watch_dirs[0]).expanduser()
        )
        try:
            (target_root / folder_name).mkdir(parents=True, exist_ok=True)
        except OSError as exc:
            ConfirmDialog.notify(self, self.palette, "Could Not Create Folder", str(exc), tone="warning")
            return

        if folder_name not in self.config.custom_keyword_rules:
            self.config.custom_keyword_rules[folder_name] = []
            self.config.save()
        if hasattr(self, "_rule_mode") and self._rule_mode == "custom":
            self._populate_rule_list(select_name=folder_name)
        self._select_category_filter(folder_name)
        self._show_toast(f"Created folder '{folder_name}'")

    def _select_category_filter(self, category: str) -> None:
        self._favorites_only = False
        self._active_category = category
        self._refresh_chip_styles()
        self._refresh_latest()

    def _refresh_chip_styles(self, force: bool = False) -> None:
        pal_changed = force or (self._last_styled_palette_name != self.palette.name)
        for cat, btn in self.chip_buttons.items():
            active = (not self._favorites_only) and (cat == self._active_category)
            new_state = "true" if active else "false"
            if not pal_changed and btn.property("active") == new_state:
                continue
            btn.setProperty("active", new_state)
            btn.style().unpolish(btn)
            btn.style().polish(btn)
        if hasattr(self, "more_chips_btn"):
            visible_chips = [c for c in self.chip_buttons if c not in getattr(self, "_overflow_chip_cats", [])]
            overflow_active = self._favorites_only or (self._active_category not in visible_chips)
            if self._favorites_only:
                state_sig = ("pinned", self.palette.name)
                if pal_changed or self.more_chips_btn.property("_chip_sig") != state_sig:
                    self.more_chips_btn.setProperty("_chip_sig", state_sig)
                    self.more_chips_btn.setText("Pinned ›")
                    self.more_chips_btn.setToolTip("Showing pinned/favorite files")
                    self.more_chips_btn.setProperty("active", "true")
                    self.more_chips_btn.setIcon(render_svg_icon("latest", color=self.palette.text_pill_active, size=14))
                    self.more_chips_btn.style().unpolish(self.more_chips_btn)
                    self.more_chips_btn.style().polish(self.more_chips_btn)
            elif overflow_active:
                lbl = self._active_category
                state_sig = ("overflow", lbl, self.palette.name)
                if pal_changed or self.more_chips_btn.property("_chip_sig") != state_sig:
                    self.more_chips_btn.setProperty("_chip_sig", state_sig)
                    short = (lbl[:16] + "…") if len(lbl) > 17 else lbl
                    self.more_chips_btn.setText(f"{short.replace('&', '&&')} ›")
                    self.more_chips_btn.setToolTip(f"Filtering by folder: {lbl}")
                    self.more_chips_btn.setProperty("active", "true")
                    self.more_chips_btn.setIcon(render_svg_icon("folder", color=self.palette.text_pill_active, size=14))
                    self.more_chips_btn.style().unpolish(self.more_chips_btn)
                    self.more_chips_btn.style().polish(self.more_chips_btn)
            else:
                state_sig = ("more", self.palette.name)
                if pal_changed or self.more_chips_btn.property("_chip_sig") != state_sig:
                    self.more_chips_btn.setProperty("_chip_sig", state_sig)
                    self.more_chips_btn.setText("More ›")
                    self.more_chips_btn.setToolTip("Show more folders & create a new folder")
                    self.more_chips_btn.setProperty("active", "false")
                    self.more_chips_btn.setIcon(render_svg_icon("folder", color=self.palette.text_secondary, size=14))
                    self.more_chips_btn.style().unpolish(self.more_chips_btn)
                    self.more_chips_btn.style().polish(self.more_chips_btn)

    # ------------------------------------------------------------------ File Details & Context Actions
    def _copy_record_path(self, record_id: int) -> None:
        rec = self.store.get_record(record_id)
        if not rec:
            return
        target = rec.dest_path if not rec.undone else rec.original_path
        cb = QApplication.clipboard()
        if cb is not None:
            cb.setText(target)
        self._show_toast("Copied file path to clipboard")

    def _toggle_favorite_record(self, record_id: int) -> None:
        pinned = self.store.toggle_favorite(record_id)
        self._show_toast("Pinned to Favorites" if pinned else "Removed from Favorites")
        self._mark_views_dirty_and_refresh_active()

    def _rename_organized_record(self, record_id: int) -> None:
        rec = self.store.get_record(record_id)
        if not rec:
            return
        new_name = ConfirmDialog.prompt_text(
            parent=self,
            palette=self.palette,
            title=f"Rename '{rec.filename}'",
            message="Enter a new filename. Colliding names are kept safe without overwriting.",
            placeholder=rec.filename,
            confirm_text="Rename",
        )
        if not new_name:
            return
        ok, msg = self.organizer.rename_organized_record(record_id, new_name)
        if ok:
            self._show_toast(msg)
            self._mark_views_dirty_and_refresh_active()
        else:
            ConfirmDialog.notify(self, self.palette, "Rename Notice", msg, tone="warning")

    def _create_rule_for_record(self, record_id: int) -> None:
        rec = self.store.get_record(record_id)
        if not rec:
            return
        suggested = suggest_keyword_from_filename(rec.filename) or Path(rec.filename).stem.lower()
        kw = ConfirmDialog.prompt_text(
            parent=self,
            palette=self.palette,
            title=f"Create Rule → {rec.category}",
            message="Files whose name matches this keyword will automatically route to the same destination.",
            placeholder=suggested,
            confirm_text="Save Rule",
        )
        if kw:
            self._learn_rule_keyword(rec.category, rec.subcategory, kw)

    def _open_file_details(self, record_id: int) -> None:
        rec = self.store.get_record(record_id)
        if not rec:
            return
        exists = (
            Path(rec.dest_path).exists()
            if not rec.undone
            else Path(rec.restored_path or rec.original_path).exists()
        )
        if not rec.undone and not exists:
            self.store.mark_file_missing(record_id, True)
        dlg = FileDetailsDialog(
            parent=self,
            palette=self.palette,
            record=rec,
            exists_on_disk=exists,
            size_text=format_bytes(rec.file_size),
            time_text=format_clock_time(rec.created_at),
            actions={
                "open": lambda rid=record_id: open_file(Path(rec.dest_path if not rec.undone else rec.original_path)),
                "reveal": lambda rid=record_id: reveal_in_file_manager(Path(rec.dest_path if not rec.undone else rec.original_path)),
                "copy": lambda rid=record_id: self._copy_record_path(rid),
                "pin": lambda rid=record_id: self._toggle_favorite_record(rid),
                "rename": lambda rid=record_id: self._rename_organized_record(rid),
                "reclassify": lambda rid=record_id: self._open_move_menu_for_record(rid, self.mapToGlobal(self.rect().center())),
                "rule": lambda rid=record_id: self._create_rule_for_record(rid),
                "ignore": lambda fn=rec.filename: self._ignore_filename(fn),
                "undo": lambda rid=record_id: self._undo_move(rid),
                "trash": lambda rid=record_id: self._trash_organized_record(rid),
            },
        )
        dlg.exec()

    def _open_latest_context_menu(self, record_id: int, global_pos: QPoint) -> None:
        rec = self.store.get_record(record_id)
        if not rec:
            return
        target = Path(rec.dest_path if not rec.undone else rec.original_path)
        exists = target.exists()
        live = exists and not rec.undone
        icon = lambda name: render_svg_icon(name, color=self.palette.text_secondary, size=16)  # noqa: E731
        popup = self._action_popup()
        popup.add_action("File details…", lambda: self._open_file_details(record_id), icon=icon("preview"))
        popup.add_separator()
        popup.add_action("Open file", lambda: open_file(target), enabled=exists, icon=icon("open"))
        popup.add_action("Show in folder", lambda: reveal_in_file_manager(target), enabled=exists, icon=icon("folder"))
        popup.add_action("Copy path", lambda: self._copy_record_path(record_id), icon=icon("default"))
        pin_lbl = "Unpin" if getattr(rec, "favorite", False) else "Pin to favorites"
        popup.add_action(pin_lbl, lambda: self._toggle_favorite_record(record_id), icon=icon("latest"))
        popup.add_separator()
        popup.add_action("Rename…", lambda: self._rename_organized_record(record_id), enabled=live, icon=icon("rules"))
        popup.add_action(
            "Move to…", lambda: self._open_move_menu_for_record(record_id, global_pos), enabled=live, icon=icon("layers")
        )
        popup.add_action("Create rule…", lambda: self._create_rule_for_record(record_id), icon=icon("settings"))
        popup.add_action("Never move this file", lambda: self._ignore_filename(rec.filename), icon=icon("pause"))
        popup.add_action("Undo move", lambda: self._undo_move(record_id), enabled=live, icon=icon("undo"))
        if live:
            popup.add_separator()
            popup.add_action(
                "Move to Trash…",
                lambda: self._trash_organized_record(record_id),
                destructive=True,
                icon=render_svg_icon("trash", color=popup._danger_color(), size=16),
            )
        popup.popup_at(global_pos, min_width=230)

    # ------------------------------------------------------------------ Needs Attention
    def _ocr_tools_available(self, force: bool = False) -> bool:
        now = time.monotonic()
        if not force and self._ocr_which_cache is not None:
            ts, ok = self._ocr_which_cache
            if (now - ts) < 20.0:
                return ok
        ok = bool(shutil.which("tesseract") and shutil.which("pdftoppm"))
        self._ocr_which_cache = (now, ok)
        return ok

    def _collect_attention_issues(self) -> List[Dict[str, object]]:
        issues: List[Dict[str, object]] = []
        for d in self.config.watch_dirs:
            p = Path(d).expanduser()
            if not p.exists() or not p.is_dir():
                issues.append(
                    {
                        "kind": "folder",
                        "title": f"Folder unavailable: {p.name or d}",
                        "detail": f"Monitored path '{p}' is missing or inaccessible.",
                        "path": str(p),
                        "action_label": "Check folder",
                    }
                )
        for src_path, err in getattr(self.organizer, "last_error_paths", []):
            issues.append(
                {
                    "kind": "error",
                    "title": f"Move failed: {src_path.name}",
                    "detail": err,
                    "path": str(src_path),
                    "action_label": "Retry",
                }
            )
        for rev in getattr(self.organizer, "last_review_items", []):
            issues.append(
                {
                    "kind": "review",
                    "title": f"Held for review: {rev.source_path.name}",
                    "detail": rev.reason,
                    "path": str(rev.source_path),
                    "action_label": "Review",
                }
            )
        if self.config.use_ocr_fallback and not self._ocr_tools_available():
            issues.append(
                {
                    "kind": "ocr",
                    "title": "OCR not installed",
                    "detail": "Tesseract OCR or Poppler (pdftoppm) is missing; scanned PDFs fall back to filename rules.",
                    "path": "",
                    "action_label": "Set up",
                }
            )
        return issues

    def _open_needs_attention(self) -> None:
        issues = self._collect_attention_issues()
        dlg = NeedsAttentionDialog(
            parent=self,
            palette=self.palette,
            issues=issues,
            on_action=self._resolve_attention_issue,
        )
        dlg.exec()

    def _resolve_attention_issue(self, issue: Dict[str, object]) -> None:
        kind = str(issue.get("kind", ""))
        raw_path = str(issue.get("path", ""))
        if kind == "folder":
            self._reopen_folder_picker()
        elif kind == "ocr":
            self._switch_page(5)
        elif kind == "review":
            self._switch_page(1)
        elif kind == "error" and raw_path:
            p = Path(raw_path)
            if p.exists():
                outcome: Dict[str, str] = {}
                rec = self.organizer.organize_file(p, check_stability=False, outcome=outcome)
                if rec:
                    self.organizer.last_error_paths = [
                        pair for pair in self.organizer.last_error_paths if str(pair[0]) != raw_path
                    ]
                    self.organizer.last_errors = [
                        e for e in self.organizer.last_errors if not e.startswith(f"{p.name}:")
                    ]
                    self._show_toast(f"Retried and sorted '{p.name}'")
                    self._mark_views_dirty_and_refresh_active()
                    return
            self._show_toast(f"Could not sort '{p.name}' yet", tone="error")

    def _select_history_status(self, status: str) -> None:
        self._history_status = status
        self._refresh_history_chips()
        self._refresh_history()

    def _refresh_history_chips(self) -> None:
        for key, btn in self.history_status_btns.items():
            active = key == self._history_status
            btn.setProperty("active", "true" if active else "false")
            btn.style().unpolish(btn)
            btn.style().polish(btn)

    def _style_sky_bar(self) -> None:
        if not hasattr(self, "sky_bar"):
            return
        from dropsort.ui.theme import bar_chrome

        font = self.palette.font_family
        chrome = bar_chrome(self.palette)
        sky_radius = 23 if self.palette.os_style == "macos" else chrome.radius_bar
        self.sky_bar.setStyleSheet(
            f"QFrame#DropSortSkyBar {{ background-color: {chrome.bg}; border: {chrome.border}; "
            f"border-radius: {sky_radius}px; }}"
            f"QFrame#DropSortSkyBar:hover {{ background-color: {chrome.bg_hover}; }}"
        )
        self.sky_state.setStyleSheet(
            f"color: {chrome.text}; font-family: {font}; font-size: 13px; font-weight: 650; background: transparent;"
        )
        self.sky_step.setStyleSheet(
            f"color: {chrome.text_muted}; font-family: {font}; font-size: 13px; background: transparent;"
        )
        icon = Path(__file__).resolve().parent / "dropsort_icon.png"
        pix = QPixmap(str(icon))
        if not pix.isNull():
            self.sky_icon.setPixmap(
                pix.scaled(22, 22, Qt.AspectRatioMode.KeepAspectRatio, Qt.TransformationMode.SmoothTransformation)
            )
        icon_radius = 16 if self.palette.os_style == "macos" else 8
        self.sky_icon.setStyleSheet(
            f"background: {self.palette.bg_surface_alt}; border-radius: {icon_radius}px;"
        )

    def _on_sky_progress(self, detail: str) -> None:
        self._sky_working = detail or ""
        self._refresh_sky_bar()

    def _on_sunny_bar_expanded(self, expanded: bool) -> None:
        """One status bar at a time: the Sunny bar replaces the window bar while it is open."""
        if hasattr(self, "sky_bar"):
            self.sky_bar.setVisible(not bool(expanded))

    def _refresh_sky_bar(self) -> None:
        if not hasattr(self, "sky_state"):
            return
        if self._sky_working:
            self.sky_state.setText("Working")
            step = self._sky_working
        else:
            running = bool(getattr(self, "watcher", None) and self.watcher.is_running)
            self.sky_state.setText("Watching" if running else "Paused")
            step = self.page_title.text() if hasattr(self, "page_title") else "Latest"
            if not running and getattr(self, "_snooze_remaining_secs", 0) > 0:
                mins = max(1, (self._snooze_remaining_secs + 59) // 60)
                step = f"{step} · {mins}m left"
        if len(step) > 48:
            step = step[:47].rstrip() + "…"
        self.sky_step.setText("· " + step)

    def _sync_watch_state(self) -> None:
        running = self.watcher.is_running
        snooze_note = ""
        if not running and self._snooze_remaining_secs > 0:
            mins = max(1, (self._snooze_remaining_secs + 59) // 60)
            snooze_note = f"{mins}m left"
        self.status_badge.set_watching(running, self.palette, snooze_note=snooze_note)
        self._refresh_sky_bar()
        last_ts = self.store.get_last_sorted_timestamp()
        last_txt = f"Last sorted: {format_clock_time(last_ts)}" if last_ts else "No sorted files yet"
        missing_dirs = [d for d in self.config.watch_dirs if not Path(d).expanduser().exists()]
        if missing_dirs:
            self.status_badge.setToolTip(f"Watched folder unavailable ({missing_dirs[0]}) • {last_txt}")
        else:
            state_lbl = "Auto-sorting active" if running else "Auto-sorting paused"
            self.status_badge.setToolTip(f"{state_lbl} • {last_txt}")
        icon_name = "pause" if running else "play"
        self.toggle_watch_btn.setIcon(render_svg_icon(icon_name, color=self.palette.text_secondary, size=18))
        if hasattr(self, "tray_watch_act"):
            self.tray_watch_act.setText("Pause Auto-Sort" if running else "Resume Auto-Sort")
        if hasattr(self, "floating_folder"):
            pending = len(self._filtered_plans(self._all_plans))
            self.floating_folder.set_agent_state(
                watching=running,
                pending_count=pending,
                voice_active=bool(getattr(self, "voice_listener", None) and self.voice_listener.is_listening),
            )
        self._update_tray_icon()

    def _on_floating_folder_moved(self, x: int, y: int) -> None:
        self.config.floating_folder_pos = f"{x},{y}"
        self.config.safe_save()

    def _activate_floating_folder_agent(self) -> None:
        self._agent_push_to_talk()

    def _agent_push_to_talk(self) -> None:
        """Hotkey: open the agent and listen right away — no need to say "drop" first."""
        if not self.floating_folder.isVisible():
            self.floating_folder.show()
        voice_on = bool(getattr(self, "voice_listener", None) and self.voice_listener.is_listening)
        if voice_on:
            self.agent_speaker.stop()
            self.agent_session.listen_once_until = time.monotonic() + 12  # one request, no "drop" needed
            self.agent_speaker.play_cue("wake")
            msg = "Listening. Speak your request, no wake word needed."
        else:
            msg = "Type a request, or drop files on the folder."
        self.floating_folder.activate_expanded(msg, focus_input=True)
        self.floating_folder.command_input.setFocus()

    def _toggle_floating_folder_from_tray(self) -> None:
        next_val = not bool(getattr(self.config, "floating_folder_enabled", False))
        self._on_floating_folder_setting_toggled(next_val)
        if hasattr(self, "sw_floating_folder"):
            self.sw_floating_folder.blockSignals(True)
            self.sw_floating_folder.setChecked(next_val)
            self.sw_floating_folder.blockSignals(False)

    def _on_floating_folder_setting_toggled(self, enabled: bool) -> None:
        self.config.floating_folder_enabled = bool(enabled)
        if hasattr(self, "sw_floating_folder"):
            self.sw_floating_folder.blockSignals(True)
            self.sw_floating_folder.setChecked(bool(enabled))
            self.sw_floating_folder.blockSignals(False)
        if enabled:
            self.floating_folder.place_default_or_saved(getattr(self.config, "floating_folder_pos", ""))
            self.floating_folder.show()
        else:
            self.floating_folder.hide()
        if hasattr(self, "tray_floating_act"):
            self.tray_floating_act.setText("Hide Floating Folder" if enabled else "Show Floating Folder")
        self._save_settings(toast_text="Floating Folder Agent enabled" if enabled else "Floating Folder Agent hidden")

    def _start_voice_with_feedback(self, auto_expand_on_issue: bool = True) -> None:
        try:
            self.voice_listener.set_vocabulary(build_voice_vocabulary(tuple(self.agent_session.categories())))
        except Exception:
            pass
        ok = self.voice_listener.start()
        pack = inspect_macos_speech_pack_status()
        if ok:
            if pack["status"] == "downloading":
                self._apply_voice_pack_indicator(pack, auto_expand=auto_expand_on_issue)
                self._voice_pack_timer.start()
            elif pack["status"] != "ready":
                self._apply_voice_pack_indicator(pack, auto_expand=False, show_ready_restart=False)
            else:
                self._apply_voice_pack_indicator(pack, auto_expand=False, show_ready_restart=False)
                self.floating_folder.set_reply_text("Voice is on. Say “drop” or “Hey Sunny”, then your request.")
            return

        detail = self.voice_listener.last_detail or str(pack.get("detail") or "Microphone or OS Speech Recognition unavailable.")
        is_downloading = pack.get("status") == "downloading"
        pct = int(pack.get("percent", -1)) if is_downloading else 0
        self.floating_folder.set_reply_text("Voice needs microphone access.")
        self.floating_folder.set_voice_download_state(
            True,
            detail,
            percent=pct,
            show_restart=True,
            show_mic_settings=True,
        )
        if is_downloading:
            self._voice_pack_timer.start()
        else:
            self._voice_pack_timer.stop()
        if hasattr(self, "voice_pack_status_lbl"):
            self.voice_pack_status_lbl.setText(
                "Downloading ~390 MB speech pack…" if is_downloading else "Needs macOS mic / speech setup"
            )
            self.voice_pack_bar.setVisible(is_downloading)
            if is_downloading:
                self.voice_pack_bar.setRange(0, 0) if pct < 0 else (
                    self.voice_pack_bar.setRange(0, 100),
                    self.voice_pack_bar.setValue(pct),
                )
            self.voice_pack_restart_btn.setVisible(True)
        if auto_expand_on_issue:
            self.floating_folder.activate_expanded("Voice needs microphone access.")
            self._show_toast(detail, tone="warning")

    def _on_voice_agent_setting_toggled(self, enabled: bool) -> None:
        self.config.voice_agent_enabled = bool(enabled)
        for sw_attr in ("sw_voice_agent", "sw_voice_agent_ai"):
            sw = getattr(self, sw_attr, None)
            if sw is not None:
                sw.blockSignals(True)
                sw.setChecked(bool(enabled))
                sw.blockSignals(False)
        if hasattr(self, "tray_voice_act"):
            self.tray_voice_act.setText(
                "Disable Voice Agent ('drop …')" if enabled else "Enable Voice Agent ('drop …')"
            )
        if enabled:
            if not self.floating_folder.isVisible() and os.environ.get("QT_QPA_PLATFORM") != "offscreen":
                self.floating_folder.show()
            self._start_voice_with_feedback(auto_expand_on_issue=True)
        else:
            self._voice_pack_timer.stop()
            self.voice_listener.stop()
            self.floating_folder.set_voice_download_state(False)
            if hasattr(self, "voice_pack_status_lbl"):
                self.voice_pack_status_lbl.setText("")
                self.voice_pack_bar.setVisible(False)
                self.voice_pack_restart_btn.setVisible(False)
        self._save_settings(toast_text="Voice wake commands updated")

    def _poll_voice_pack_status(self) -> None:
        if self._quitting or (
            not getattr(self.voice_listener, "is_listening", False)
            and not getattr(self.config, "voice_agent_enabled", False)
        ):
            self._voice_pack_timer.stop()
            return
        pack = inspect_macos_speech_pack_status()
        self._apply_voice_pack_indicator(pack, auto_expand=False, show_ready_restart=True)
        if pack["status"] != "downloading":
            self._voice_pack_timer.stop()
        if pack["status"] == "ready":
            # Re-arm recognizer once pack completes in case macOS picks it up cleanly
            self.voice_listener.stop()
            self.voice_listener.start()

    def _apply_voice_pack_indicator(
        self,
        pack: dict,
        auto_expand: bool = False,
        show_ready_restart: bool = False,
    ) -> None:
        status = str(pack.get("status", "ready"))
        pct = int(pack.get("percent", -1))
        detail = str(pack.get("detail", ""))
        if status == "ready":
            if show_ready_restart:
                self.floating_folder.set_voice_download_state(
                    True,
                    "Speech pack ready! Click Restart if voice commands haven't activated yet.",
                    percent=100,
                    show_restart=True,
                )
                if hasattr(self, "voice_pack_status_lbl"):
                    self.voice_pack_status_lbl.setText("Speech ready • Restart if needed")
                    self.voice_pack_bar.setVisible(False)
                    self.voice_pack_restart_btn.setVisible(True)
            else:
                self.floating_folder.set_voice_download_state(False)
                if hasattr(self, "voice_pack_status_lbl"):
                    self.voice_pack_status_lbl.setText("Ready")
                    self.voice_pack_bar.setVisible(False)
                    self.voice_pack_restart_btn.setVisible(False)
            return

        is_downloading = status == "downloading"
        if auto_expand:
            self.floating_folder.activate_expanded(
                "macOS is downloading the ~390 MB offline speech pack silently. Restart DropSort when done."
                if is_downloading
                else "Voice needs microphone access."
            )
        self.floating_folder.set_voice_download_state(
            True,
            detail,
            percent=pct if is_downloading else 0,
            show_restart=True,
            show_mic_settings=not is_downloading,
        )
        if hasattr(self, "voice_pack_status_lbl"):
            self.voice_pack_status_lbl.setText(
                "Downloading ~390 MB speech pack…" if is_downloading else "Needs macOS mic / speech setup"
            )
            self.voice_pack_bar.setVisible(is_downloading)
            if is_downloading:
                self.voice_pack_bar.setRange(0, 0) if pct < 0 else (
                    self.voice_pack_bar.setRange(0, 100),
                    self.voice_pack_bar.setValue(pct),
                )
            self.voice_pack_restart_btn.setVisible(True)

    def _relaunch_app(self) -> None:
        self._relaunch_on_quit = True
        self._quit_app()

    def _on_voice_state_changed(self, active: bool, detail: str) -> None:
        if hasattr(self, "floating_folder"):
            self.floating_folder.set_agent_state(voice_active=active, voice_detail=detail)
            if active:
                self.floating_folder.set_voice_download_state(False)
                self.floating_folder.set_reply_text("Voice is on. Say “drop” or “Hey Sunny”, then your request.")
                if hasattr(self, "voice_pack_status_lbl"):
                    self.voice_pack_status_lbl.setText("Listening offline")
                    self.voice_pack_bar.setVisible(False)
                    self.voice_pack_restart_btn.setVisible(False)

    def _ai_reorganize_from_agent(self) -> None:
        target = Path(self.config.watch_dirs[0]).expanduser() if self.config.watch_dirs else None
        if target and target.exists():
            self._start_ai_folder_reorg(target)
        else:
            self._ai_reorganize_folder_dialog()

    def _agent_llm(self, text: str, **kwargs):
        parser = make_ollama_parser(self.config)
        return parser(text, **kwargs) if parser is not None else None

    agent_background = True  # run slow agent work on a worker thread (tests may switch this off)

    def execute_agent_command(self, raw_text: str, from_voice: bool = False) -> AgentIntent:
        """Execute a typed or voice command through the agent (understand → confirm → act → reply).

        The rules answer instantly on the UI thread. Anything slow (asking local AI, reading PDFs,
        scanning folders) runs on a worker so the app never freezes; results come back here."""
        sess = self.agent_session
        self._flush_doc_windows()
        self._agent_stop_requested = False
        if from_voice and self.agent_speaker.is_speaking:
            self.agent_speaker.stop()  # you spoke over Sunny ("yes", "stop"): stop talking and listen
        if not self.agent_background:
            intent, result = sess.handle(raw_text, from_voice=from_voice)
            return self._present_agent_result(intent, result, from_voice)
        if self._agent_worker is not None:
            self._agent_queue.append((raw_text, from_voice))  # one request at a time, in order
            self.floating_folder.activate_expanded("Got it — I'll do that next.")
            return AgentIntent("queued")
        # Rules-first understand so "open chrome then youtube" isn't sent to the AI planner
        # just because it contains the word "then".
        intent = sess.understand(raw_text, from_voice, use_llm=False)
        if intent.action == "ignored":
            return intent
        # Instant local opens (apps / YouTube) — never wait on a background worker
        if intent.action in ("browse_web", "launch_thing", "close_thing", "minimize_thing", "maximize_thing"):
            intent, result = sess.handle(raw_text, from_voice=from_voice, intent=intent)
            return self._present_agent_result(intent, result, from_voice)
        if sess.is_plan(raw_text) and sess.pending is None and not sess.in_dialog() and intent.action == "unknown":
            if sess._split_steps(raw_text, from_voice) is not None:  # every part is a known command: no AI needed
                intent, result = sess.handle(raw_text, from_voice=from_voice)
                return self._present_agent_result(intent, result, from_voice)
            return self._start_agent_worker(lambda: sess.ai_plan(raw_text, from_voice), raw_text, from_voice)
        if intent.action == "confirm" and sess.pending is not None and sess.pending.plan:
            # an approved plan runs in the background; steps that touch the UI hop back to this thread
            return self._start_agent_worker(lambda: sess.handle(raw_text, from_voice, intent=intent), raw_text, from_voice)
        if intent.action == "confirm" and sess.pending is not None and sess.pending.intent.action in {"build_app", "revise_built"}:
            self.floating_folder.set_thinking(True)
            self._live_lines = []
            label = "Researching, then updating…" if sess.pending.intent.action == "revise_built" else "Researching, then building…"
            self.floating_folder.activate_expanded(label)
            self.floating_folder.set_suggestions([])
            return self._start_agent_worker(lambda: sess.handle(raw_text, from_voice, intent=intent), raw_text, from_voice)
        if intent.action not in AGENT_BACKGROUND_SAFE:
            intent, result = sess.handle(raw_text, from_voice=from_voice, intent=intent)
            return self._present_agent_result(intent, result, from_voice)

        # Instant feedback before Calendar/Reminders AppleScript (can take a few seconds)
        if intent.action == "assistant_brief":
            self.floating_folder.set_thinking(True)
            self.floating_folder.activate_expanded("Gathering your day…")
            self.floating_folder.set_suggestions([])
        if intent.action == "look_screen":
            self.floating_folder.set_thinking(True)
            self.floating_folder.activate_expanded("Looking at your screen…")
            self.floating_folder.set_suggestions([])
        if intent.action == "click_screen":
            self.floating_folder.set_thinking(True)
            self.floating_folder.activate_expanded("Clicking…")
            self.floating_folder.set_suggestions([])
        if intent.action == "point_screen":
            self.floating_folder.set_thinking(True)
            self.floating_folder.activate_expanded("Pointing…")
            self.floating_folder.set_suggestions([])
        if intent.action in ("type_screen", "press_key"):
            self.floating_folder.set_thinking(True)
            self.floating_folder.activate_expanded("Typing…" if intent.action == "type_screen" else "Pressing the key…")
            self.floating_folder.set_suggestions([])
        if intent.action == "scroll_screen":
            self.floating_folder.set_thinking(True)
            self.floating_folder.activate_expanded("Scrolling…")
            self.floating_folder.set_suggestions([])
        if intent.action == "nav_screen":
            self.floating_folder.set_thinking(True)
            self.floating_folder.activate_expanded("Going back…" if (intent.args or {}).get("direction") != "forward" else "Going forward…")
            self.floating_folder.set_suggestions([])
        if intent.action == "reload_screen":
            self.floating_folder.set_thinking(True)
            self.floating_folder.activate_expanded("Reloading…")
            self.floating_folder.set_suggestions([])
        if intent.action == "tab_screen":
            self.floating_folder.set_thinking(True)
            tab_action = (intent.args or {}).get("action")
            tab_status = {
                "close": "Closing the tab…",
                "next": "Next tab…",
                "previous": "Previous tab…",
            }.get(tab_action, "Opening a new tab…")
            self.floating_folder.activate_expanded(tab_status)
            self.floating_folder.set_suggestions([])
        if intent.action == "switch_screen":
            self.floating_folder.set_thinking(True)
            self.floating_folder.activate_expanded("Switching…")
            self.floating_folder.set_suggestions([])
        if intent.action == "read_screen":
            self.floating_folder.set_thinking(True)
            self.floating_folder.activate_expanded("Reading the page…")
            self.floating_folder.set_suggestions([])
        if intent.action == "build_app":
            self.floating_folder.set_thinking(True)
            self.floating_folder.activate_expanded("Building the app…")
            self.floating_folder.set_suggestions([])
        if intent.action == "think_task":
            self.floating_folder.set_thinking(True)
            kind = str((intent.args or {}).get("kind") or "")
            self.floating_folder.activate_expanded("Researching…" if kind == "research" else "Working it out…")
            self.floating_folder.set_suggestions([])
        if intent.action in ("edit_screen", "view_screen", "media_screen", "drag_screen"):
            self.floating_folder.set_thinking(True)
            labels = {
                "edit_screen": "Working in the page…",
                "view_screen": "Changing the view…",
                "media_screen": "Using the video…",
                "drag_screen": "Dragging…",
            }
            self.floating_folder.activate_expanded(labels[intent.action])
            self.floating_folder.set_suggestions([])

        return self._start_agent_worker(lambda: sess.resolve_in_background(intent, raw_text, from_voice), raw_text, from_voice)

    def _start_agent_worker(self, fn, raw_text: str, from_voice: bool) -> AgentIntent:
        worker = _AgentWorker(fn, self)
        self._agent_worker = worker
        worker.done.connect(lambda out, rt=raw_text, fv=from_voice: self._on_agent_worker_done(out, rt, fv))
        worker.finished.connect(worker.deleteLater)
        QTimer.singleShot(300, lambda w=worker, fv=from_voice: self._agent_show_thinking(w, fv))
        worker.start()
        return AgentIntent("working")

    def play_agent_click(self, x: float, y: float) -> None:
        """Show Sunny's pointer travelling to a screen point and clicking. Called from the click worker."""
        import threading

        finished = threading.Event()

        def start() -> None:
            cursor = getattr(self, "_agent_cursor", None)
            if cursor is None:
                from dropsort.ui.agent_cursor import AgentCursor

                cursor = AgentCursor()
                self._agent_cursor = cursor
            folder = getattr(self, "floating_folder", None)
            if folder is not None and folder.isVisible():
                center = folder.frameGeometry().center()
                origin = (float(center.x()), float(center.y()))
            else:
                from PySide6.QtGui import QCursor

                pos = QCursor.pos()
                origin = (float(pos.x()), float(pos.y()))
            cursor.play(x, y, origin, finished.set)

        if threading.current_thread() is threading.main_thread():
            start()
            return
        started = threading.Event()
        box = {"done": started}
        self._ui_call_signal.emit((start, box))
        if not started.wait(2):
            return
        finished.wait(2.5)

    def play_agent_point(self, x: float, y: float) -> None:
        """Show Sunny's pointer travelling to a control and holding a mark, without clicking."""
        import threading

        finished = threading.Event()

        def start() -> None:
            cursor = getattr(self, "_agent_cursor", None)
            if cursor is None:
                from dropsort.ui.agent_cursor import AgentCursor

                cursor = AgentCursor()
                self._agent_cursor = cursor
            folder = getattr(self, "floating_folder", None)
            if folder is not None and folder.isVisible():
                center = folder.frameGeometry().center()
                origin = (float(center.x()), float(center.y()))
            else:
                from PySide6.QtGui import QCursor

                pos = QCursor.pos()
                origin = (float(pos.x()), float(pos.y()))
            cursor.point(x, y, origin, finished.set)

        if threading.current_thread() is threading.main_thread():
            start()
            return
        started = threading.Event()
        box = {"done": started}
        self._ui_call_signal.emit((start, box))
        if not started.wait(2):
            return
        finished.wait(4.0)

    def run_on_ui(self, fn):
        """Run ``fn`` on the UI thread and return its result (called by plan steps on the worker thread)."""
        import threading

        if threading.current_thread() is threading.main_thread():
            return fn()
        box = {"done": threading.Event()}
        self._ui_call_signal.emit((fn, box))
        if not box["done"].wait(120):
            raise TimeoutError("The app didn't respond in time.")
        if "error" in box:
            raise box["error"]
        return box.get("result")

    def _do_ui_call(self, payload) -> None:
        fn, box = payload
        try:
            box["result"] = fn()
        except Exception as exc:  # handed back to the worker
            box["error"] = exc
        finally:
            box["done"].set()

    def agent_progress(self, text: str) -> None:
        """'Step 2 of 3: …' while a plan runs (safe from any thread)."""
        self._agent_progress_signal.emit(text)

    def _show_agent_progress(self, text: str) -> None:
        if self._agent_worker is None:
            return
        self.floating_folder.set_thinking(True)
        self.floating_folder.set_feedback_visible(False)
        lines = list(getattr(self, "_live_lines", []) or [])
        if text and (not lines or lines[-1] != text):
            lines.append(text)
        self._live_lines = lines[-16:]
        shown = "\n".join(self._live_lines)
        self.floating_folder.set_reply_text(shown)
        self.floating_folder.set_step(self._live_lines[0] if self._live_lines else text)
        self.floating_folder.set_suggestions([])

    def _agent_show_thinking(self, worker, from_voice: bool) -> None:
        if self._agent_worker is not worker:
            return  # already answered: no flicker
        self.floating_folder.set_thinking(True)
        if from_voice:
            self.floating_folder.activate_expanded("")
        current = str(getattr(self.floating_folder, "_step", "") or "")
        shown = str(getattr(self.floating_folder, "_reply_plain", "") or "")
        if shown and shown not in {"Thinking", "Working"}:
            self.floating_folder.set_step(shown)
        elif current and current not in {"Thinking", "Working"}:
            self.floating_folder.set_step(current)
        else:
            self.floating_folder.set_step("Thinking")
            if not shown:
                self.floating_folder.set_reply_text("Thinking about what to do next.")
        self.floating_folder.set_suggestions([])

    def _stop_agent_work(self) -> None:
        """Stop on the bar: cut speech, drop the queued request, and ignore a late answer."""
        speaking = bool(getattr(self, "agent_speaker", None) and self.agent_speaker.is_speaking)
        working = self._agent_worker is not None or bool(getattr(self.floating_folder, "_thinking", False))
        if getattr(self, "agent_speaker", None):
            self.agent_speaker.stop()
        if working or speaking or self._agent_queue:
            self._agent_stop_requested = True
            self._agent_queue.clear()
            self.floating_folder.set_thinking(False)
            self.floating_folder.set_suggestions([])
            self.floating_folder.set_reply_text("Stopped.")
            return
        self.floating_folder.set_expanded(False)

    def _on_agent_worker_done(self, out, raw_text: str, from_voice: bool) -> None:
        self._agent_worker = None
        self.floating_folder.set_thinking(False)
        if getattr(self, "_agent_stop_requested", False):
            self._agent_stop_requested = False
            self._agent_queue.clear()
            return
        if not self._quitting:
            if isinstance(out, Exception):
                from dropsort.agent.tools import ToolResult

                intent, result = AgentIntent("error"), ToolResult(f"That didn't work: {out}", ok=False)
            else:
                intent, result = out
                if result is None:  # understood in the background, but the action needs the UI thread
                    intent, result = self.agent_session.handle(raw_text, from_voice=from_voice, intent=intent)
            self._present_agent_result(intent, result, from_voice)
        if self._agent_queue and not self._quitting:
            nxt_text, nxt_voice = self._agent_queue.pop(0)
            QTimer.singleShot(0, lambda: self.execute_agent_command(nxt_text, from_voice=nxt_voice))

    def _present_agent_result(self, intent: AgentIntent, result, from_voice: bool) -> AgentIntent:
        self.floating_folder.set_replies_enabled(bool(getattr(self.config, "voice_replies_enabled", True)))
        if result is None:
            return intent

        reply = result.reply
        if intent.action == "hide_agent":
            return intent  # the tool already collapsed the panel
        # Always expand so typed replies (brief me, help, …) aren't invisible on a collapsed card
        if from_voice or intent.action in (
            "activate", "confirm_needed", "question", "assistant_brief", "help",
            "memory_list", "launch_thing", "close_thing", "minimize_thing", "maximize_thing", "browse_web", "look_screen", "click_screen",
            "type_screen", "press_key", "scroll_screen", "point_screen", "nav_screen", "reload_screen", "tab_screen", "switch_screen",
            "read_screen", "edit_screen", "view_screen", "media_screen", "drag_screen",
            "find_page", "hide_thing", "window_thing", "screenshot_thing", "system_thing",
            "mail_check", "mail_reply", "music_thing", "page_think", "fill_form", "compare_files",
            "mac_next", "browser_next", "screen_next", "file_next", "alarm_set", "call_person",
            "spotlight_find", "learned_recall", "summary_download", "summary_note", "page_ask", "pdf_read", "image_read", "doc_read",
            "article_code", "redo_thing", "page_aloud", "desktop_thing", "calculate_thing", "ip_address",
            "translate_selection", "print_document", "copy_desktop", "airdrop_file",
            "window_close", "clipboard_clear", "screenshot_ahead", "window_display", "eject_disk",
            "keyboard_light", "folder_make", "file_copy", "downloads_today", "open_site", "browser_ahead",
            "mail_ahead", "messages_unread", "meeting_cancel", "article_quiz", "quiz_answer",
            "article_code_save", "error_explain", "currency_convert", "time_until", "password_make",
            "quit_front", "display_off", "open_launchpad", "notification_center", "hidden_files", "stopwatch",
            "radio_status", "cpu_users", "rename_ask", "where_file", "compress_file", "copy_documents",
            "downloads_yesterday", "save_image", "image_ocr", "image_rotate", "page_title", "page_html",
            "text_bigger", "mail_blank", "mail_delete", "message_ask", "meeting_move", "selection_note",
            "code_explain", "article_steps", "code_run", "days_until", "define_word", "translate_text", "coin_flip",
            "dnd_until", "battery_health", "memory_free", "macos_version", "charger_status", "mic_mute", "finder_restart",
            "open_spotlight", "media_bare", "video_extra", "browser_extra", "page_download", "pdf_split", "pdf_compress",
            "largest_file", "word_count", "file_append", "say_again", "speech_rate", "time_in", "day_of", "die_roll",
            "random_number", "unit_convert", "spell_word", "synonym_word", "selection_case",
            "mac_name", "mac_uptime", "memory_users", "usb_devices", "airpods_status", "display_wake", "force_quit",
            "log_out", "finder_window", "emoji_picker", "app_switcher", "activity_monitor", "wifi_settings",
            "downloads_recent", "downloads_reveal", "download_rename", "alarm_cancel", "pomodoro", "text_smaller",
            "speak_selection", "music_extra", "browser_later", "record_stop", "dictation_start", "image_edit",
            "pdf_merge_these", "pdf_lock", "mail_search", "mail_mark_all", "note_latest", "note_delete_last",
            "reminder_delete", "open_preview", "image_translate", "show_dock", "show_sunny", "count_to", "open_place",
            "date_ask", "meeting_cancel_next", "mail_forward", "mail_flag", "tip_calc", "think_task", "build_app", "open_built", "revise_built", "choose_design",
        ):
            self.floating_folder.activate_expanded(reply)
        else:
            self.floating_folder.set_expanded(True)
        self.floating_folder.set_reply_text(reply)
        self.floating_folder.set_reply_images(list(getattr(result, "images", []) or []))
        self._refresh_learning_status()
        scored = bool(getattr(self.agent_session, "_outcome_fresh", False))
        self.floating_folder.set_feedback_visible(scored)
        self.floating_folder.set_suggestions(
            result.suggestions,
            primary_first=intent.action == "confirm_needed" or (
                bool(result.suggestions) and result.suggestions[0][0] == "Download"
            ),
        )

        if intent.action == "question":
            # a conversation: make clear any answer works, not only the buttons
            self.floating_folder.set_input_hint("Type your own answer, or tap a suggestion")
            self.floating_folder.command_input.setFocus()
        elif intent.action == "confirm_needed" and result.suggestions:
            self.floating_folder.set_input_hint("Tap a suggestion")
        else:
            self.floating_folder.set_input_hint("")
        if from_voice and intent.action not in ("ignored", "queued"):
            self._agent_followup_pending = True  # opens once Sunny has finished speaking (below)
            self._screen_followup = intent.action in (
                "look_screen", "click_screen", "point_screen", "type_screen", "press_key", "scroll_screen", "nav_screen", "reload_screen", "tab_screen", "switch_screen", "read_screen", "edit_screen", "view_screen", "media_screen", "drag_screen", "confirm_needed",
            )
        aloud = intent.action in {"page_aloud", "say_again", "speak_selection"}
        rate = getattr(self.agent_session, "speech_rate", None)
        if rate:
            self.agent_speaker.rate = int(rate)
        if from_voice or aloud:
            speak = bool(getattr(self.config, "voice_replies_enabled", True)) and self.agent_speaker.available()
            if intent.action == "activate":
                self.agent_speaker.play_cue("wake")
            spoken = result.speak if result.speak is not None else reply
            if from_voice:
                QTimer.singleShot(150, self._maybe_open_followup)  # no speech (muted / silent reply): open right away
            if spoken and intent.action in ("confirm_needed", "question"):
                from dropsort.agent.tts import humanize

                spoken = humanize(spoken)
            if speak and spoken:
                self.agent_speaker.speak(spoken, max_chars=4000 if aloud else 220)
            elif from_voice and intent.action != "activate":
                self.agent_speaker.play_cue("ok" if result.ok else "error")
        return intent

    VOICE_AWAKE_SECONDS = 6.0  # listening UI stays up this long after the last words addressed to us

    def _maybe_open_followup(self) -> None:
        """After an answer (and after Sunny stops talking), listen briefly for a follow-up without the wake word."""
        if not self._agent_followup_pending or self.agent_speaker.is_speaking:
            return
        self._agent_followup_pending = False
        if not self.agent_session.followups_enabled() or not getattr(self, "voice_listener", None) or not self.voice_listener.is_listening:
            return
        follow = 20.0 if getattr(self, "_screen_followup", False) else None
        self._screen_followup = False
        self.agent_session.open_conversation(follow)
        self.floating_folder.set_input_hint("Still listening: say a follow-up, no wake word needed")
        if not self._voice_awake_timer.isActive():
            self._voice_awake_timer.start()

    def _voice_is_awake(self) -> bool:
        return time.monotonic() < self._voice_awake_until or self.agent_session.in_followup() or self.agent_session.in_app_followup()

    def _wake_voice_ui(self) -> None:
        first = time.monotonic() >= self._voice_awake_until and not self.agent_session.in_followup()
        self._voice_awake_until = time.monotonic() + self.VOICE_AWAKE_SECONDS
        if first:
            self.agent_speaker.play_cue("wake")
            self.floating_folder.orb.trigger_blink()
        if not self._voice_awake_timer.isActive():
            self._voice_awake_timer.start()

    def _on_voice_partial(self, text: str) -> None:
        """Live caption only for speech addressed to DropSort ("drop …", or during a conversation)."""
        from dropsort.agent.rules_nlu import has_leading_wake, leading_soundalike, normalize

        self.agent_session.note_speech(text)
        if text and (has_leading_wake(text) or leading_soundalike(normalize(text))):
            self._wake_voice_ui()
        if self._voice_is_awake():
            if text:
                self._voice_awake_until = max(self._voice_awake_until, time.monotonic() + self.VOICE_AWAKE_SECONDS)
            self.floating_folder.set_caption(text)
            if not self._voice_awake_timer.isActive():
                self._voice_awake_timer.start()

    def _on_voice_hearing(self, hearing: bool, level: float = 0.0) -> None:
        if self._voice_is_awake():
            self.floating_folder.set_hearing_state(hearing, level)

    def _check_voice_awake(self) -> None:
        if self._voice_is_awake():
            return
        self._voice_awake_timer.stop()
        if not self.agent_session.in_dialog():
            self.floating_folder.set_input_hint("")
        self.floating_folder.set_caption("")
        self.floating_folder.set_hearing_state(False, 0.0)

    def start_document_writer(self, spec, watch: bool, session) -> None:
        """Write an agent document on a background thread: together with you in a live page, or quietly."""
        from dropsort.agent import tools_docs
        from dropsort.platform_utils import open_file, reveal_in_file_manager
        from dropsort.ui.live_writer import DocumentWriterJob, LiveWriterWindow

        job = DocumentWriterJob(self, spec, self)
        self._doc_jobs = [j for j in getattr(self, "_doc_jobs", []) if j.running()] + [job]
        reveal = tools_docs._reveal_label()
        chips = [("Open", "open it"), (reveal, "show it in finder"), ("Undo", "undo that")]

        def saved_first(dest: Path, model) -> None:
            session.last_paths, session.last_records = [dest], []
            session.add_undo(tools_docs.removal_undo(self, dest))
            return None

        if watch:
            window = None

            def save_fn(model, first: bool):
                if first:
                    dest = tools_docs.finalize_document(self, spec, model)
                    saved_first(dest, model)
                    self._doc_windows[str(dest)] = window
                    summary = tools_docs.summary_line(dest, model)
                    window.set_summary(f"Saved {summary} Keep typing, or say “add … to it”.")
                    self.floating_folder.set_reply_text(f"Created {dest.name}\n{summary}")
                    self.floating_folder.set_suggestions(chips)
                    return dest
                dest = window.done_path
                tools_docs.write_document(dest, model)
                tools_docs.DocRegistry(self.store).put(dest, model["kind"], model["title"], spec["purpose"], model)
                return dest

            window = LiveWriterWindow(self.palette, spec, save_fn=save_fn)
            window.setAttribute(Qt.WidgetAttribute.WA_DeleteOnClose, True)
            job.event.connect(window.add_event)
            job.finished.connect(lambda _events: window.stream_finished())
            job.failed.connect(window.fail)
            window.stop_requested.connect(job.stop)
            window.open_requested.connect(lambda p: open_file(Path(p)))
            window.reveal_requested.connect(lambda p: reveal_in_file_manager(Path(p)))
            window.destroyed.connect(lambda *_: self._forget_doc_window(window))
            window.show()
            window.raise_()
            window.activateWindow()
            job.start()
            return

        def done(events) -> None:
            try:
                model = tools_docs.model_from_events(spec, events)
                dest = tools_docs.finalize_document(self, spec, model)
            except Exception as exc:
                self._agent_announce("Document not created", f"Couldn't create {spec['title']}: {exc}", suggestions=[])
                return
            saved_first(dest, model)
            self._agent_announce("Document ready", f"{dest.name} is ready\n{tools_docs.summary_line(dest, model)}", suggestions=chips)

        def failed(msg: str) -> None:
            if msg != "stopped":
                self._agent_announce("Document not created", f"Couldn't write {spec['title']}.\n{msg[:160]}", suggestions=[])

        job.finished.connect(done)
        job.failed.connect(failed)
        job.start()

    @property
    def _doc_windows(self):
        if not hasattr(self, "_doc_windows_map"):
            self._doc_windows_map = {}
        return self._doc_windows_map

    def _forget_doc_window(self, window) -> None:
        for k, w in list(self._doc_windows.items()):
            if w is window:
                self._doc_windows.pop(k, None)

    def _flush_doc_windows(self) -> None:
        """Save any typing in open documents before Sunny edits them by voice."""
        for w in list(self._doc_windows.values()):
            try:
                if w is not None and w._autosave.isActive():
                    w._autosave.stop()
                    w._save(first=False)
            except RuntimeError:
                pass  # window already gone

    def on_agent_doc_removed(self, path) -> None:
        """A document was removed (undo / trash): close its window without saving. Safe from any thread."""
        self._doc_removed_signal.emit(str(path))

    def on_agent_doc_saved(self, path, model) -> None:
        """Sunny edited a document: if it's open on screen, show the change there. Safe from any thread."""
        self._doc_saved_signal.emit(str(path), model)

    def _close_doc_window(self, path: str) -> None:
        w = self._doc_windows.pop(str(path), None)
        if w is not None:
            try:
                w._save_fn = None
                w._autosave.stop()
                w.close()
            except RuntimeError:
                pass

    def _refresh_doc_window(self, path: str, model) -> None:
        w = self._doc_windows.get(str(path))
        if w is not None:
            try:
                w.load_model(model)
            except RuntimeError:
                self._doc_windows.pop(str(path), None)

    def open_document_editor(self, path) -> None:
        """'Edit together': open a document Sunny made in the shared page (or bring it forward)."""
        from dropsort.agent import tools_docs
        from dropsort.platform_utils import open_file, reveal_in_file_manager
        from dropsort.ui.live_writer import LiveWriterWindow

        path = Path(path)
        w = self._doc_windows.get(str(path))
        if w is not None:
            try:
                w.show()
                w.raise_()
                w.activateWindow()
                return
            except RuntimeError:
                self._doc_windows.pop(str(path), None)
        doc = tools_docs.DocRegistry(self.store).get(path)
        if doc is None:
            return
        model = doc["model"]
        spec = {"title": model.get("title", path.stem), "kind": doc["kind"], "style": model.get("style", "bullets"),
                "subtitle": model.get("subtitle", ""), "dest": str(path), "purpose": doc.get("purpose", "")}

        def save_fn(new_model, _first: bool):
            tools_docs.write_document(path, new_model)
            tools_docs.DocRegistry(self.store).put(path, doc["kind"], new_model.get("title", spec["title"]), spec["purpose"], new_model)
            return path

        window = LiveWriterWindow(self.palette, spec, save_fn=save_fn)
        window.setAttribute(Qt.WidgetAttribute.WA_DeleteOnClose, True)
        window.open_existing(path, model)
        window.open_requested.connect(lambda p: open_file(Path(p)))
        window.reveal_requested.connect(lambda p: reveal_in_file_manager(Path(p)))
        window.destroyed.connect(lambda *_: self._forget_doc_window(window))
        self._doc_windows[str(path)] = window
        window.show()
        window.raise_()
        window.activateWindow()

    def _preview_agent_voice(self) -> None:
        """Let the user hear the voice they just picked."""
        voice = str(self.agent_voice_combo.currentData() or "") if hasattr(self, "agent_voice_combo") else ""
        self.agent_speaker.voice = voice
        self.config.agent_voice = voice
        self.config.safe_save()
        self.agent_speaker.speak("Hi, I'm Sunny. This is how I'll sound when I answer you.")

    def _open_voice_downloads(self) -> None:
        """Open System Settings where Apple's natural (Premium) voices are downloaded."""
        import subprocess as _sp

        for url in (
            "x-apple.systempreferences:com.apple.Accessibility-Settings.extension?SpokenContent",
            "x-apple.systempreferences:com.apple.preference.universalaccess?SpeakableItems",
        ):
            try:
                if _sp.run(["open", url], timeout=5).returncode == 0:
                    break
            except Exception:
                continue
        self._show_toast("In Spoken Content, open System Voice › Manage Voices and download a Premium voice.")

    def _agent_converse(self, text: str, **kwargs):
        converser = make_ollama_converser(self.config)
        return converser(text, **kwargs) if converser is not None else None

    def _agent_summarize(self, text: str, filename: str):
        summarizer = make_ollama_summarizer(self.config)
        return summarizer(text, filename) if summarizer is not None else None

    def _agent_learn(self, command: str) -> None:
        """A button click right after a phrase the agent didn't understand teaches it that phrase."""
        msg = self.agent_session.learn_from_ui(command)
        if msg:
            self.floating_folder.set_reply_text(msg)
            self._show_toast(msg)

    def _agent_announce(
        self, title: str, message: str, speak: bool = True, suggestions: Optional[List[Tuple[str, str]]] = None
    ) -> None:
        self.floating_folder.activate_expanded(message)
        self.floating_folder.set_reply_text(message)
        self.floating_folder.set_suggestions(suggestions or [])
        if (
            speak
            and bool(getattr(self.config, "voice_replies_enabled", True))
            and getattr(self.config, "voice_agent_enabled", False)
            and self.agent_speaker.available()
        ):
            self.agent_speaker.speak(message)
        self._show_avatar_popup("happy", title, message.replace("\n", " "), force=True)

    def _agent_check_watches(self, record: MoveRecord) -> None:
        try:
            msg = self.agent_session.check_new_file(record)
        except Exception:
            msg = None
        if msg:
            from dropsort.agent.tools import _reveal_label

            reveal = _reveal_label()
            self._agent_announce("File arrived", msg, suggestions=[("Open", "open it"), (reveal, "show it in finder")])

    def _agent_weekly_recap(self) -> None:
        """Once a week (Mondays, or 7+ days since the last one) show a recap of what was sorted."""
        if self._quitting or not getattr(self.config, "agent_weekly_recap", True):
            return
        today = date.today()
        last = str(getattr(self.config, "agent_last_weekly_recap", "") or "")
        try:
            days_since = (today - date.fromisoformat(last)).days if last else 999
        except ValueError:
            days_since = 999
        if days_since < 7 and not (today.weekday() == 0 and days_since >= 1 and last != today.isoformat()):
            return
        if days_since < 1:
            return
        from dropsort.agent.tools import run_recent_activity

        res = run_recent_activity(self, AgentIntent("recent_activity", args={"days": 7, "label": "this week"}), self.agent_session)
        if not res.records:
            self.config.agent_last_weekly_recap = today.isoformat()
            self.config.safe_save()
            return
        extra = ""
        chips: List[Tuple[str, str]] = [("Free Up Space", "how much space can i free")]
        try:
            clusters = self.organizer.find_duplicate_clusters(source_root="")
            if clusters:
                n_dup = sum(len(c.redundant_records) for c in clusters)
                extra = f"\n{n_dup} duplicate {'copy' if n_dup == 1 else 'copies'} found."
                chips = [("Review Duplicates", "clear out duplicates")] + chips
        except Exception:
            pass
        self.agent_session.last_records = list(res.records)
        self.config.agent_last_weekly_recap = today.isoformat()
        self.config.safe_save()
        self._agent_announce("Weekly summary", "This week\n" + res.reply.replace("\n", " ") + extra, speak=False, suggestions=chips)

    def _agent_proactive_nudge(self) -> None:
        """Offer to sort when files pile up while auto-sort is paused (answer by voice or typing 'yes')."""
        if self._quitting or not getattr(self.config, "floating_folder_enabled", False):
            return
        if self.watcher.is_running or self.agent_session.pending is not None:
            return
        pending = len(self._filtered_plans(self._all_plans))
        if pending < 10:
            return
        question = f"{pending} files are waiting while auto-sort is paused. Sort them now?"
        self.agent_session.offer(AgentIntent("organize"), question)
        self.floating_folder.activate_expanded(question)
        self.floating_folder.set_reply_text(question)
        self.floating_folder.set_suggestions([("Sort Now", "yes"), ("Not Now", "no")], primary_first=True)

    # ------------------------------------------------------------------ timers and DropSort's own reminders
    def start_timer(self, seconds: int, label: str) -> str:
        """A countdown that rings with a sound, an alert in the panel and (if replies are on) Sunny's voice."""
        if not hasattr(self, "_timers"):
            self._timers = {}
            self._timer_seq = 0
        self._timer_seq += 1
        tid = str(self._timer_seq)
        qt = QTimer(self)
        qt.setSingleShot(True)
        qt.timeout.connect(lambda tid=tid: self._timer_done(tid))
        qt.start(int(seconds * 1000))
        self._timers[tid] = {"label": label, "ends": time.monotonic() + seconds, "secs": seconds, "qt": qt}
        return tid

    def timers(self):
        now = time.monotonic()
        return [(tid, t["label"], max(0.0, t["ends"] - now)) for tid, t in getattr(self, "_timers", {}).items()]

    def cancel_timer(self, tid: str) -> bool:
        t = getattr(self, "_timers", {}).pop(tid, None)
        if t is None:
            return False
        t["qt"].stop()
        return True

    def _timer_done(self, tid: str) -> None:
        from dropsort.agent.tools_life import _say_secs

        t = getattr(self, "_timers", {}).pop(tid, None)
        if t is None:
            return
        self.agent_speaker.play_cue("alarm")
        what = f"Your {t['label']} timer is done." if t["label"] else f"Your {_say_secs(t['secs'])} timer is done."
        self._agent_announce("Timer done", what, suggestions=[("Another 5 Minutes", f"set a timer for 5 minutes{' for ' + t['label'] if t['label'] else ''}")])

    def _check_local_reminders(self) -> None:
        """Reminders kept inside DropSort (no Apple Reminders): show them when they're due."""
        from dropsort.agent.life_backends import LocalBackend, get_backend
        from datetime import datetime as _dt

        if self._quitting:
            return
        be = get_backend(self)
        if not isinstance(be, LocalBackend):
            return
        for it in be.due_unnotified(_dt.now()):
            self.agent_speaker.play_cue("alarm")
            self._agent_announce("Reminder", f"Reminder: {it.title}", suggestions=[("Done", f"mark the reminder {it.title} as done")])

    def _warm_up_agent_model(self) -> None:
        """Load the local model and cache its instructions in the background, so the first request is fast."""
        import threading

        if self._quitting:
            return
        threading.Thread(target=lambda: self._agent_llm("status", categories=[], state_summary=""), daemon=True,
                         name="dropsort-model-warmup").start()

    def _run_smart_index(self) -> None:
        if self._quitting or not getattr(self.config, "agent_smart_index", True):
            return
        if os.environ.get("QT_QPA_PLATFORM") == "offscreen":
            return  # headless runs (tests, CI) never call local models in the background
        self.smart_indexer.start()  # no-op while a pass is already running

    def _on_file_organized(self, record: MoveRecord) -> None:
        self._agent_check_watches(record)
        if hasattr(self, "_smart_index_soon"):
            self._smart_index_soon.start()
        dest = f"{record.category} / {record.subcategory}" if record.subcategory else record.category
        undo_cb = lambda rid=record.id: self._undo_move_direct(rid)
        self._show_toast(
            f"Sorted '{record.filename}' → {dest}",
            undo_cb=undo_cb,
        )
        self._show_avatar_popup(
            "happy",
            f"Sorted into {dest}",
            f"'{record.filename}' was organized on your desk.",
            action_label="Undo",
            action_cb=undo_cb,
        )
        self._mark_views_dirty_and_refresh_active()
        self._start_background_scan()

    def _on_watcher_review_needed(self, path_str: str, _reason: str) -> None:
        if path_str not in self._pending_review_paths:
            self._pending_review_paths.append(path_str)
        self._review_notify_timer.start()

    def _flush_grouped_review_notification(self) -> None:
        pending = list(self._pending_review_paths)
        self._pending_review_paths.clear()
        if not pending:
            return
        count = len(pending)
        title = f"{count} file(s) need your attention" if count > 1 else "1 file needs your review"
        detail = (
            f"Held {count} file(s) in Preview for review."
            if count > 1
            else f"'{Path(pending[0]).name}' is awaiting your approval in Preview."
        )
        self._show_toast(
            title,
            action_label="Open Preview",
            undo_cb=lambda: self._switch_page(1),
        )
        self._show_avatar_popup(
            "thinking",
            title,
            detail,
            action_label="Review",
            action_cb=lambda: self._switch_page(1),
        )
        self._start_background_scan()

    def _on_watcher_error(self, message: str) -> None:
        self._show_toast(f"Watcher notice: {message}", tone="error")
        self._show_avatar_popup(
            "sad",
            "Organize failed",
            message,
        )

    def _on_organize_stage(self, stage: str, detail: str) -> None:
        import time as _time

        if stage == "idle":
            self._last_stage_name = ""
            if self.popup_widget.isVisible() and self.popup_widget._persistent:
                self.popup_widget.dismiss()
            return

        now = _time.monotonic()
        if stage == self._last_stage_name and stage == "organizing" and (now - self._last_stage_popup_ts) < 0.08:
            return
        self._last_stage_name = stage
        self._last_stage_popup_ts = now

        who = self.config.user_name.strip()
        stage_map = {
            "starting": ("Starting…", f"Starting{', ' + who if who else ''}…", f"Preparing {detail}"),
            "analyzing": ("Analyzing…", "Analyzing…", f"Inspecting {detail}"),
            "organizing": ("Organizing…", "Organizing…", f"Moving {detail}"),
            "cleaning": ("Cleaning up…", "Cleaning up…", f"Finishing up & updating Latest ({detail})"),
        }
        badge, title, msg = stage_map.get(stage, ("Working…", "Organizing…", detail))
        self.progress_strip._label.setText(f"{badge} {detail}" if detail else badge)
        self._show_avatar_popup(
            "happy",
            title,
            msg,
            stage_badge=badge,
            persistent=True,
        )

    def _show_avatar_popup(
        self,
        mood: str,
        title: str,
        message: str,
        action_label: str = "",
        action_cb: Optional[Callable[[], None]] = None,
        force: bool = False,
        stage_badge: str = "",
        persistent: bool = False,
        secondary_label: str = "",
        secondary_cb: Optional[Callable[[], None]] = None,
    ) -> None:
        if not force:
            ev_type = "errors" if mood == "sad" else "file_moved"
            if not self.config.is_notification_allowed(ev_type):
                return
        safe_msg = message if getattr(self.config, "notification_include_paths", False) else sanitize_diagnostic_text(message)
        if not force and not self.config.show_popup_widget:
            if not persistent and hasattr(self, "tray") and self.tray.isVisible():
                icon = (
                    QSystemTrayIcon.MessageIcon.Warning
                    if mood == "sad"
                    else QSystemTrayIcon.MessageIcon.Information
                )
                self.tray.showMessage(title, safe_msg, icon, 3500)
            return
        self.popup_widget.show_notification(
            avatar_id=self.config.user_avatar,
            mood=mood,
            title=title,
            message=safe_msg,
            action_label=action_label,
            action_cb=action_cb,
            stage_badge=stage_badge,
            persistent=persistent,
            secondary_label=secondary_label,
            secondary_cb=secondary_cb,
        )

    def _undo_move_direct(
        self,
        record_id: int,
        conflict_policy: str = "block",
        custom_dest_dir: Optional[Path] = None,
    ) -> None:
        rec = self.store.get_record(record_id)
        if rec is not None:
            self.watcher.suppress_path(Path(rec.original_path))
            self.watcher.suppress_path(Path(rec.dest_path))
        ok, msg = self.organizer.undo_move(
            record_id,
            conflict_policy=conflict_policy,
            custom_dest_dir=custom_dest_dir,
        )
        if ok:
            self._show_toast(msg)
            if not self.isVisible():
                self._show_avatar_popup("happy", "Restored file", msg)
        else:
            if self.isVisible():
                ConfirmDialog.notify(self, self.palette, "Undo Failed", msg, tone="warning")
            else:
                self._show_avatar_popup("sad", "Undo failed", msg)
        self._mark_views_dirty_and_refresh_active()
        self._start_background_scan()

    def _undo_last_direct(self) -> None:
        last = self.store.get_last_undoable()
        if last is not None:
            self.watcher.suppress_path(Path(last.original_path))
            self.watcher.suppress_path(Path(last.dest_path))
        ok, msg = self.organizer.undo_last()
        self._show_toast(msg)
        if ok and not self.isVisible():
            self._show_avatar_popup("happy", "Restored file", msg)
        self._mark_views_dirty_and_refresh_active()
        self._start_background_scan()

    def _undo_move(self, record_id: int) -> None:
        rec = self.store.get_record(record_id)
        if not rec:
            return
        status, reason, details = self.organizer.validate_undo_record(rec)
        if status in ("already_restored", "dependency", "missing", "blocked", "unavailable"):
            ConfirmDialog.notify(self, self.palette, "Cannot Restore File", reason, tone="warning")
            self._mark_views_dirty_and_refresh_active()
            return
        conflict_policy = "block"
        if status == "conflict":
            cdlg = UndoConflictDialog(self.palette, [(rec, details)], parent=self)
            if cdlg.exec() != QDialog.DialogCode.Accepted:
                return
            if cdlg.choice == "keep_both":
                conflict_policy = "keep_both"
            else:
                return
        else:
            confirmed = ConfirmDialog.ask(
                parent=self,
                palette=self.palette,
                title=f"Restore '{rec.filename}'?",
                message=f"This will move the file back to {Path(rec.original_path).parent}.",
                confirm_text="Restore file",
                cancel_text="Keep organized",
                detail_pill=f"From: {rec.category}" + (f" / {rec.subcategory}" if rec.subcategory else ""),
                tone="warning",
            )
            if not confirmed:
                return
        self._undo_move_direct(record_id, conflict_policy=conflict_policy)

    def _undo_last(self) -> None:
        last = self.store.get_last_undoable()
        if not last:
            ConfirmDialog.notify(
                self,
                self.palette,
                "Nothing to undo",
                "No recent organized moves are available to restore.",
                tone="info",
            )
            return
        self._undo_move(last.id)

    # ------------------------------------------------------------------ Undo menu & folder reset
    def _on_undo_btn_clicked(self) -> None:
        popup = self._action_popup()
        action = self.store.get_last_action()
        if action:
            if len(action) > 1:
                label = f"Undo last action  ·  {len(action)} files"
            else:
                label = f"Undo last action  ·  {self._short_name(action[0].filename)}"
            popup.add_action(label, self._undo_last_action)
            if len(action) > 1:
                last = self.store.get_last_undoable()
                if last is not None:
                    popup.add_action(f"Undo last file only  ·  {self._short_name(last.filename)}", self._undo_last)
        else:
            popup.add_action("Nothing to undo", lambda: None, enabled=False)
        popup.add_header("Reset a folder to how it was")
        if not self.config.watch_dirs:
            popup.add_action("No watched folders", lambda: None, enabled=False)
        for d in self.config.watch_dirs:
            folder = Path(d).expanduser()
            count = len(self.store.get_undoable_records_under(folder))
            name = folder.name or str(folder)
            label = f"{name}  ·  {count} file{'' if count == 1 else 's'} sorted" if count else f"{name}  ·  nothing to reset"
            popup.add_action(label, lambda f=folder: self._reset_folder(f), enabled=count > 0, tooltip=str(folder))
        popup.popup_below(self.undo_last_btn, min_width=260)

    @staticmethod
    def _short_name(name: str, limit: int = 32) -> str:
        return name if len(name) <= limit else name[: limit - 1] + "…"

    def _fill_reset_menu(self, menu: QMenu) -> None:
        menu.clear()
        for d in self.config.watch_dirs:
            folder = Path(d).expanduser()
            count = len(self.store.get_undoable_records_under(folder))
            label = f"{folder.name or folder}  ·  {count} file{'' if count == 1 else 's'} sorted" if count else f"{folder.name or folder}  ·  nothing to reset"
            act = menu.addAction(label)
            act.setEnabled(count > 0)
            act.triggered.connect(lambda _=False, f=folder: self._reset_folder(f))
        if not self.config.watch_dirs:
            menu.addAction("No watched folders").setEnabled(False)

    def _undo_last_action(self) -> None:
        records = self.store.get_last_action()
        if not records:
            ConfirmDialog.notify(
                self, self.palette, "Nothing to undo",
                "No recent organized moves are available to restore.", tone="info",
            )
            return
        if len(records) == 1:
            self._undo_move(records[0].id)
        else:
            self._undo_specific_batch(records[0].batch_id)

    def _reset_folder(self, folder: Path) -> None:
        if self._reset_worker and self._reset_worker.isRunning():
            return
        records = self.store.get_undoable_records_under(folder)
        name = folder.name or str(folder)
        if not records:
            ConfirmDialog.notify(
                self, self.palette, "Nothing to reset",
                f"DropSort hasn't moved any files in {name}.", tone="info",
            )
            return
        confirmed = ConfirmDialog.ask(
            parent=self,
            palette=self.palette,
            title=f"Reset {name} to how it was?",
            message=(
                f"All {len(records)} file{'' if len(records) == 1 else 's'} DropSort sorted in this folder go back to where they "
                "started, and the sorting folders left empty are removed. Auto-sort is paused "
                "so they stay put; press Resume when you want sorting again."
            ),
            confirm_text=f"Reset {len(records)} file{'' if len(records) == 1 else 's'}",
            cancel_text="Cancel",
            detail_pill=f"Folder: {folder}",
            tone="warning",
        )
        if not confirmed:
            return
        # Pause first, so the watcher can't re-sort files as they're put back.
        self._snooze_watching(0)
        self.progress_strip.update_progress("Resetting folder", 0, len(records), "")
        self._reset_worker = ResetFolderWorker(self.organizer, folder)
        self._reset_worker.progress.connect(
            lambda c, t, fn: self.progress_strip.update_progress("Restoring", c, t, fn)
        )
        self._reset_worker.finished_reset.connect(self._on_reset_finished)
        self._reset_worker.start()

    def _on_reset_finished(self, restored: int, failed: int, msg: str) -> None:
        self.progress_strip.finish()
        self._show_toast(msg, undo_cb=None)
        if failed > 0:
            ConfirmDialog.notify(self, self.palette, "Folder reset finished", msg, tone="warning")
        self._mark_views_dirty_and_refresh_active()
        self._start_background_scan()

    def _undo_last_batch_direct(self) -> None:
        bid, _ = self.store.get_last_undoable_batch()
        if bid:
            self._run_undo_batch(bid)

    def _undo_last_batch(self) -> None:
        if self._undo_batch_worker and self._undo_batch_worker.isRunning():
            return
        batch_id, records = self.store.get_last_undoable_batch()
        if not batch_id or not records:
            ConfirmDialog.notify(
                self,
                self.palette,
                "No batch to undo",
                "There are no active batch organization runs available to restore.",
                tone="info",
            )
            return
        self._undo_specific_batch(batch_id)

    def _undo_specific_batch(self, batch_id: str) -> None:
        records = self.store.get_batch_records(batch_id)
        if not records:
            ConfirmDialog.notify(
                self,
                self.palette,
                "Already Restored",
                "This batch has already been restored. No additional Undo action required.",
                tone="info",
            )
            return
        plan = self.organizer.plan_undo_batch(batch_id)
        dependencies = list(plan.get("dependencies", []))
        if dependencies and not plan.get("ready") and not plan.get("conflicts"):
            _rec, dep_reason = dependencies[0]
            ConfirmDialog.notify(
                self,
                self.palette,
                "Later Operation Must Be Undone First",
                dep_reason,
                tone="warning",
            )
            return
        conflict_policy = "block"
        conflicts = list(plan.get("conflicts", []))
        if conflicts:
            cdlg = UndoConflictDialog(self.palette, conflicts, parent=self)
            if cdlg.exec() != QDialog.DialogCode.Accepted:
                return
            conflict_policy = "keep_both" if cdlg.choice == "keep_both" else "block"
        total_b = int(plan.get("total_bytes", 0) or 0)
        missing_cnt = len(plan.get("missing", []))
        extra = f"\n{missing_cnt} file(s) already missing on disk will be skipped." if missing_cnt else ""
        confirmed = ConfirmDialog.ask(
            parent=self,
            palette=self.palette,
            title=f"Undo batch #{batch_id[:6]} ({len(records)} file(s))?",
            message=(
                f"Restore {len(records)} file(s) ({format_bytes(total_b)}) to their original folders and filenames."
                f"{extra}"
            ),
            confirm_text=f"Restore {len(records)} file(s)",
            cancel_text="Cancel",
            detail_pill=f"Batch ID: {batch_id} · Protected from auto re-sort",
            tone="warning",
        )
        if confirmed:
            self._run_undo_batch(batch_id, conflict_policy=conflict_policy)

    def _run_undo_batch(self, batch_id: str, conflict_policy: str = "block") -> None:
        records = self.store.get_batch_records(batch_id)
        if not records or (self._undo_batch_worker and self._undo_batch_worker.isRunning()):
            return
        for rec in records:
            self.watcher.suppress_path(Path(rec.original_path))
            self.watcher.suppress_path(Path(rec.dest_path))
        self.undo_batch_btn.setEnabled(False)
        self.progress_strip.update_progress("Restoring batch", 0, len(records), "")
        self._undo_batch_worker = UndoBatchWorker(self.organizer, batch_id, conflict_policy=conflict_policy)
        self._undo_batch_worker.progress.connect(
            lambda c, t, fn: self.progress_strip.update_progress("Restoring", c, t, fn)
        )
        self._undo_batch_worker.finished_batch.connect(self._on_undo_batch_finished)
        self._undo_batch_worker.start()

    def _on_undo_batch_finished(self, restored: int, failed: int, msg: str) -> None:
        self.undo_batch_btn.setEnabled(True)
        self.progress_strip.finish()
        summary = dict(getattr(self.organizer, "last_undo_summary", {}))
        remaining = int(summary.get("remaining", 0) or 0)
        batch_id = str(summary.get("batch_id", ""))
        if failed > 0 and remaining > 0 and batch_id:
            self._show_toast(
                msg,
                action_label=f"Retry ({remaining})",
                undo_cb=lambda bid=batch_id: self._undo_specific_batch(bid),
                tone="error",
            )
            ConfirmDialog.notify(self, self.palette, "Partial Batch Restoration", msg, tone="warning")
        else:
            self._show_toast(msg)
        self._mark_views_dirty_and_refresh_active()
        self._start_background_scan()

    def _clear_layout(self, layout: QVBoxLayout) -> None:
        while layout.count():
            item = layout.takeAt(0)
            widget = item.widget()
            if widget is not None:
                widget.hide()
                widget.setParent(None)
                widget.deleteLater()

    def _filtered_plans(self, plans: List[MovePlan]) -> List[MovePlan]:
        if self._ai_reorg_folder is not None:
            return plans
        if self._active_folder == "All":
            return plans
        target_res = str(Path(self._active_folder).expanduser())
        return [p for p in plans if str(p.source_path.parent) == target_res]

    def _update_summary_tiles(self) -> None:
        folder_filter = "" if self._active_folder == "All" else self._active_folder
        now_m = time.monotonic()
        # Avoid blocking every filter/search click on Windows NTFS with 250 synchronous stat() calls.
        if self._last_reconcile_ts <= 0.0:
            self._last_reconcile_ts = now_m
        elif (now_m - self._last_reconcile_ts) >= 45.0:
            self._last_reconcile_ts = now_m
            self.store.reconcile_missing_files(limit=250)
        analytics = self.store.get_analytics_summary(source_root=folder_filter)
        cat_counts = self.store.get_category_counts(source_root=folder_filter)
        total_sorted = sum(cat_counts.values())
        total_bytes = int(analytics.get("total_bytes", 0) or 0)
        storage_str = format_bytes(total_bytes) if total_bytes > 0 else "0 B"
        top_cats = ", ".join(list(cat_counts.keys())[:2]) if cat_counts else "Ready to sort"
        self.tile_organized.set_data(
            total_sorted,
            f"{storage_str} · {top_cats}" if total_sorted > 0 else top_cats,
            delta_text=storage_str if total_sorted > 0 else "Live",
            delta_tone="up" if total_sorted > 0 else "neutral",
        )

        scoped_plans = self._filtered_plans(self._all_plans)
        pending = len(scoped_plans)
        issues = self._collect_attention_issues()
        actionable_issues = [i for i in issues if i.get("kind") in ("error", "review", "folder")]
        plan_issue_reasons: List[str] = []
        for pl in scoped_plans:
            if pl.status == "conflict" and not pl.approved:
                plan_issue_reasons.append(f"Conflict: {pl.dest_path.name} already exists")
            elif pl.status == "needs_review" and not pl.approved:
                plan_issue_reasons.append(f"Needs review: {pl.source_path.name} ({pl.classification.reason})")
            elif pl.is_exact_duplicate:
                plan_issue_reasons.append(f"Duplicate: {pl.source_path.name} already sorted")

        issue_cnt = len(actionable_issues) + len(plan_issue_reasons)
        if actionable_issues:
            first = actionable_issues[0]
            detail_txt = str(first.get("detail") or "").strip()
            title_txt = str(first.get("title") or "").strip()
            # Keep tile subtitle focused on the concrete reason (delta_pill already shows issue count)
            pending_sub = detail_txt or title_txt
        elif plan_issue_reasons:
            pending_sub = plan_issue_reasons[0]
        else:
            pending_sub = "Ready to review" if pending > 0 else "All tidy"

        tip_lines = [f"• {i['title']} — {i['detail']}" for i in actionable_issues[:4]]
        tip_lines.extend(f"• {r}" for r in plan_issue_reasons[: max(0, 4 - len(tip_lines))])
        self.tile_pending.setToolTip("\n".join(tip_lines) if tip_lines else "Click to preview pending files")
        self.tile_pending.set_data(
            pending,
            pending_sub,
            delta_text=f"! {issue_cnt} {'issue' if issue_cnt == 1 else 'issues'}" if issue_cnt > 0 else (f"▼ {pending} queued" if pending > 0 else "✓ Clear"),
            delta_tone="down" if (pending > 0 or issue_cnt > 0) else "up",
        )

        folder_names = [Path(d).name or d for d in self.config.watch_dirs]
        if hasattr(self, "undo_last_btn"):
            action = self.store.get_last_action()
            if action:
                self.undo_last_btn.setEnabled(True)
                self.undo_last_btn.setText(f"Undo last ({len(action)})")
                self.undo_last_btn.setToolTip(
                    f"Undo last operation ({len(action)} file(s)) without re-sorting"
                )
            else:
                self.undo_last_btn.setEnabled(False)
                self.undo_last_btn.setText("Undo last")
                self.undo_last_btn.setToolTip("No undoable operations currently available")
        missing_dirs = [d for d in self.config.watch_dirs if not Path(d).expanduser().exists()]
        self.tile_folders.set_data(
            len(folder_names),
            ", ".join(folder_names[:3]) + ("…" if len(folder_names) > 3 else ""),
            delta_text="Check folder" if missing_dirs else ("Watching" if self.watcher.is_running else "Paused"),
            delta_tone="down" if missing_dirs else ("up" if self.watcher.is_running else "neutral"),
        )
        self._sync_watch_state()

    def _refresh_latest(self) -> None:
        self._latest_dirty = False
        search_q = self.search_bar.text().strip()
        folder_filter = "" if self._active_folder == "All" else self._active_folder
        records = self.store.get_latest(
            limit=250,
            search=search_q,
            category=self._active_category,
            source_root=folder_filter,
            status="sorted",
            favorites_only=self._favorites_only,
        )
        self._latest_records = list(records)

        if not records and not search_q and self._active_category == "All":
            self.latest_tbl_hdr.hide()
            scope_name = (
                "your watched folders"
                if self._active_folder == "All"
                else Path(self._active_folder).name
            )
            self.latest_empty_title.setText(f"Everything in {scope_name} is ready")
            self.latest_list_view.set_records([])
            self.latest_body_stack.setCurrentIndex(1)
        elif not records:
            self.latest_tbl_hdr.show()
            self.latest_list_view.set_records([])
            self.latest_body_stack.setCurrentIndex(2)
        else:
            self.latest_tbl_hdr.show()
            self.latest_list_view.set_records(records)
            self.latest_body_stack.setCurrentIndex(0)

        self._refresh_chip_styles()
        self._refresh_folder_controls()
        self._update_summary_tiles()
        self._latest_table_dirty = True
        if hasattr(self, "latest_mode_stack") and self.latest_mode_stack.currentIndex() == 1:
            self._sync_latest_table()

    def _set_latest_view_mode(self, mode: str) -> None:
        is_table = mode == "table"
        if hasattr(self, "latest_mode_stack"):
            self.latest_mode_stack.setCurrentIndex(1 if is_table else 0)
        if hasattr(self, "latest_view_feed_btn") and hasattr(self, "latest_view_table_btn"):
            self.latest_view_feed_btn.setProperty("active", "false" if is_table else "true")
            self.latest_view_table_btn.setProperty("active", "true" if is_table else "false")
            for b in (self.latest_view_feed_btn, self.latest_view_table_btn):
                b.style().unpolish(b)
                b.style().polish(b)
        if is_table and self._latest_table_dirty:
            self._sync_latest_table()

    def _sync_latest_table(self) -> None:
        if not hasattr(self, "latest_table"):
            return
        self._latest_table_dirty = False
        search_q = self.search_bar.text().strip()
        folder_filter = "" if self._active_folder == "All" else self._active_folder
        all_recs = self.store.get_latest(
            limit=500,
            search=search_q,
            category=self._active_category,
            source_root=folder_filter,
            status="all",
            favorites_only=self._favorites_only,
        )
        exist_map = batch_paths_exist(
            (rec.dest_path if not rec.undone else rec.original_path) for rec in all_recs
        )
        rows: List[TableRow] = []
        for rec in all_recs:
            cat_label = f"{rec.category} / {rec.subcategory}" if rec.subcategory else rec.category
            is_sorted = not rec.undone
            folder_name = Path(rec.source_root).name or rec.source_root
            target_key = os.path.normcase(os.path.normpath(rec.dest_path if is_sorted else rec.original_path))
            exists_on_disk = exist_map.get(target_key, False)
            if not exists_on_disk and is_sorted:
                status_txt = "Missing"
                tone = "warning"
                actions = ("Details",)
            elif is_sorted:
                status_txt = "Sorted"
                tone = "success"
                actions = ("Open", "Undo")
            else:
                status_txt = "Restored"
                tone = "danger"
                actions = ("Reveal",)
            rows.append(
                TableRow(
                    row_id=str(rec.id),
                    cells={
                        "name": rec.filename,
                        "category": cat_label,
                        "status": status_txt,
                        "folder": folder_name,
                        "date": format_clock_time(rec.created_at),
                    },
                    status_tone=tone,
                    filter_group=rec.category,
                    icon_name=rec.category,
                    payload=rec,
                    sort_keys={
                        "name": rec.filename.lower(),
                        "category": cat_label.lower(),
                        "status": status_txt.lower(),
                        "folder": folder_name.lower(),
                        "date": rec.created_at,
                    },
                    actions=actions,
                )
            )
        self.latest_table.set_rows(rows)

    def _on_latest_table_action(self, row_id: str, action: str) -> None:
        try:
            rid = int(row_id)
        except ValueError:
            return
        rec = self.store.get_record(rid)
        if rec is None:
            return
        if action == "Open":
            open_file(Path(rec.dest_path))
        elif action == "Reveal":
            target = Path(rec.dest_path) if not rec.undone else Path(rec.original_path)
            reveal_in_file_manager(target)
        elif action == "Undo":
            # Same path as the Feed: validates, handles name clashes, and asks first
            self._undo_move(rid)
        elif action == "Details":
            self._open_file_details(rid)

    def _on_latest_table_bulk_undo(self, row_ids: List[str]) -> None:
        pending = [r for r in row_ids if str(r).isdigit()]
        if not pending:
            return
        n = len(pending)
        if not ConfirmDialog.ask(
            parent=self,
            palette=self.palette,
            title=f"Restore {n} {'file' if n == 1 else 'files'}?",
            message="The selected files will move back to the folders they came from.",
            confirm_text="Restore",
            cancel_text="Keep organized",
        ):
            return
        restored = 0
        for raw in pending:
            try:
                rid = int(raw)
            except ValueError:
                continue
            rec = self.store.get_record(rid)
            if rec is None or rec.undone:
                continue
            self.watcher.suppress_path(Path(rec.original_path))
            self.watcher.suppress_path(Path(rec.dest_path))
            ok, _ = self.organizer.undo_move(rid)
            if ok:
                restored += 1
        if restored:
            self._show_toast(f"Restored {restored} {'file' if restored == 1 else 'files'}")
        if restored < n:
            ConfirmDialog.notify(
                self, self.palette, "Some files weren't restored",
                f"{n - restored} of {n} could not be moved back (already restored, missing, or a file with "
                "the same name is in the way). Use Undo on each file to resolve it.",
                tone="warning",
            )
        self._mark_views_dirty_and_refresh_active()

    def _toggle_history_batch_collapse(self, batch_id: str) -> None:
        if batch_id in self._collapsed_history_batches:
            self._collapsed_history_batches.discard(batch_id)
        else:
            self._collapsed_history_batches.add(batch_id)
        self._refresh_history()

    def _export_history_csv(self) -> None:
        search_q = self.search_bar.text().strip()
        folder_filter = "" if self._active_folder == "All" else self._active_folder
        records = self.store.get_latest(
            limit=0,
            search=search_q,
            source_root=folder_filter,
            status=self._history_status,
        )
        out_path, _ = QFileDialog.getSaveFileName(
            self,
            "Export DropSort History CSV",
            str(Path.home() / "Desktop" / "dropsort_history.csv"),
            "CSV Files (*.csv)",
        )
        if not out_path:
            return
        exported = self.store.export_history_csv(Path(out_path), records=records)
        self._show_toast(f"Exported {exported} history record(s) to CSV")

    def _open_restoration_protections_dialog(self) -> None:
        prots = self.store.list_restoration_protections()
        dlg = RestorationProtectionsDialog(
            palette=self.palette,
            protections=prots,
            on_remove_one=lambda p: (
                self.store.remove_restoration_protection(p),
                self._show_toast(f"Allowed re-sorting for '{Path(p).name}'"),
                self._start_background_scan(),
            ),
            on_clear_all=lambda: (
                self.store.clear_restoration_protections(),
                self._show_toast("Cleared all restored-file protections"),
                self._start_background_scan(),
            ),
            parent=self,
        )
        dlg.exec()

    def _clear_all_history_dialog(self) -> None:
        total = self.store.get_total_count(include_undone=True)
        confirmed = ConfirmDialog.ask(
            parent=self,
            palette=self.palette,
            title=f"Clear all {total} history record(s)?",
            message=(
                "Clearing history removes DropSort's local movement log and permanently disables "
                "Undo for past batches. Your actual files on disk will not be moved or deleted."
            ),
            confirm_text="Clear history",
            cancel_text="Keep history",
            detail_pill="Irreversible: past batch Undo will be unavailable",
            tone="warning",
        )
        if not confirmed:
            return
        self.store.clear_all_history()
        self._mark_views_dirty_and_refresh_active()
        self._show_toast("Cleared local organization history")

    def _refresh_history(self) -> None:
        self._history_dirty = False
        search_q = self.search_bar.text().strip()
        folder_filter = "" if self._active_folder == "All" else self._active_folder
        records = self.store.get_latest(
            limit=300,
            search=search_q,
            source_root=folder_filter,
            status=self._history_status,
        )
        cards = self.store.get_history_summary_cards(source_root=folder_filter)
        sorted_n, restored_n = cards["files_organized"], cards["files_restored"]
        self.history_summary_lbl.setVariants([
            f"{sorted_n} sorted · {restored_n} restored · showing {len(records)}",
            f"{sorted_n} sorted · {restored_n} restored",
            f"{sorted_n} sorted",
        ])
        _, batch_records = self.store.get_last_undoable_batch()
        if batch_records:
            self.undo_batch_btn.setProperty("full_label", f"Undo last batch ({len(batch_records)})")
            self.undo_batch_btn.setProperty("short_label", f"Undo batch ({len(batch_records)})")
            compact = getattr(self, "_breakpoint", None) == Breakpoint.COMPACT
            self.undo_batch_btn.setText(
                self.undo_batch_btn.property("short_label" if compact else "full_label")
            )
            self.undo_batch_btn.show()
        else:
            self.undo_batch_btn.hide()

        if not records:
            self.history_list_view.set_entries([])
            self.history_body_stack.setCurrentIndex(1)
            return

        last_day = ""
        batch_counts: Dict[str, int] = {}
        batch_active_counts: Dict[str, int] = {}
        batch_ops: Dict[str, str] = {}
        for r in records:
            if r.batch_id:
                batch_counts[r.batch_id] = batch_counts.get(r.batch_id, 0) + 1
                if not r.undone:
                    batch_active_counts[r.batch_id] = batch_active_counts.get(r.batch_id, 0) + 1
                if r.batch_id not in batch_ops:
                    batch_ops[r.batch_id] = getattr(r, "operation_type", "move")

        history_check_paths: List[str] = []
        for rec in records:
            is_collapsed = bool(rec.batch_id and rec.batch_id in self._collapsed_history_batches)
            if is_collapsed and batch_counts.get(rec.batch_id, 0) > 1:
                continue
            history_check_paths.append(rec.dest_path)
            if rec.undone:
                history_check_paths.append(rec.restored_path or rec.original_path)
        history_exist_map = batch_paths_exist(history_check_paths)

        seen_batches = set()
        entries: List[HistoryEntry] = []
        for rec in records:
            day_label = format_day_group(rec.created_at)
            if day_label != last_day:
                last_day = day_label
                entries.append(HistoryEntry(kind="day", day_label=day_label))

            collapsed = bool(rec.batch_id and rec.batch_id in self._collapsed_history_batches)
            if rec.batch_id and batch_counts.get(rec.batch_id, 0) > 1 and rec.batch_id not in seen_batches:
                seen_batches.add(rec.batch_id)
                total_c = batch_counts[rec.batch_id]
                rem_c = batch_active_counts.get(rec.batch_id, 0)
                if rem_c == 0:
                    st_lbl = "Restored"
                elif rem_c < total_c:
                    st_lbl = "Partial restore"
                else:
                    st_lbl = "Completed"
                op_lbl = "AI folder reorg" if batch_ops.get(rec.batch_id) == "ai_reorg" else "Batch organize"
                entries.append(
                    HistoryEntry(
                        kind="batch",
                        batch_id=rec.batch_id,
                        time_str=format_clock_time(rec.created_at),
                        count=total_c,
                        remaining_count=rem_c,
                        has_undoable=rem_c > 0,
                        status_label=st_lbl,
                        operation_label=op_lbl,
                        collapsed=collapsed,
                    )
                )

            if collapsed and batch_counts.get(rec.batch_id, 0) > 1:
                continue

            src_folder_name = Path(rec.source_root).name or "Downloads"
            dest_txt = f"{rec.category} / {rec.subcategory}" if rec.subcategory else rec.category
            dest_key = os.path.normcase(os.path.normpath(rec.dest_path))
            orig_key = os.path.normcase(os.path.normpath(rec.restored_path or rec.original_path))
            reveal_key = orig_key if rec.undone else dest_key
            route_base = f"{src_folder_name}  →  {dest_txt}  •  {rec.reason}"
            if rec.content_snippet:
                route_base = f'{src_folder_name}  →  {dest_txt}  •  "{rec.content_snippet}"'
            entries.append(
                HistoryEntry(
                    kind="record",
                    record=rec,
                    time_str=format_clock_time(rec.created_at),
                    route_text=route_base,
                    reveal_exists=history_exist_map.get(reveal_key, False),
                    undo_exists=history_exist_map.get(dest_key, False),
                    in_batch=bool(rec.batch_id) and batch_counts.get(rec.batch_id, 0) > 1,
                )
            )

        # Mark where each batch's run of rows ends (for the grouping rail)
        for i, e in enumerate(entries):
            if e.kind == "record" and e.in_batch:
                nxt = entries[i + 1] if i + 1 < len(entries) else None
                e.batch_end = not (
                    nxt is not None and nxt.kind == "record" and nxt.in_batch
                    and nxt.record is not None and e.record is not None
                    and nxt.record.batch_id == e.record.batch_id
                )

        self.history_list_view.set_entries(entries)
        self.history_body_stack.setCurrentIndex(0)

    def _style_preview_issues_banner(self) -> None:
        if not hasattr(self, "preview_issues_banner"):
            return
        dark = self.palette.name == "dark"
        bg = "#2A1F18" if dark else "#FFF7ED"
        border = "#7C3D12" if dark else "#FED7AA"
        fg = "#FDBA74" if dark else "#9A3412"
        self.preview_issues_banner.setStyleSheet(
            f"QFrame#PreviewIssuesBanner {{ background-color: {bg}; border: 1px solid {border}; border-radius: 10px; }}"
        )
        self.preview_issues_lbl.setStyleSheet(
            f"color: {fg}; font-size: 12.5px; font-weight: 500; background: transparent; border: none;"
        )

    def _sync_preview_issues_banner(self, scoped_plans: List[MovePlan]) -> List[str]:
        issues = [
            i for i in self._collect_attention_issues()
            if i.get("kind") in ("error", "review", "folder")
        ]
        lines = [f"{i['title']} — {i['detail']}" for i in issues]
        for pl in scoped_plans:
            if pl.status == "conflict" and not pl.approved:
                existing_name = Path(pl.conflict_existing_path).name if pl.conflict_existing_path else pl.dest_path.name
                lines.append(f"Conflict: {pl.source_path.name} — '{existing_name}' already exists in destination")
            elif pl.status == "needs_review" and not pl.approved:
                lines.append(f"Needs review: {pl.source_path.name} — {pl.classification.reason}")
            elif pl.is_exact_duplicate:
                lines.append(f"Duplicate: {pl.source_path.name} — exact match already in destination")

        if hasattr(self, "preview_issues_banner"):
            if lines:
                preview_lines = lines[:3]
                extra = f" (+{len(lines) - 3} more)" if len(lines) > 3 else ""
                header = f"{len(lines)} issue{'s' if len(lines) != 1 else ''} needing attention:\n"
                self.preview_issues_lbl.setText(header + "\n".join(f"• {ln}" for ln in preview_lines) + extra)
                self._top_preview_attention_issue = issues[0] if issues else None
                if hasattr(self, "preview_quick_fix_btn"):
                    if issues and issues[0].get("action_label"):
                        self.preview_quick_fix_btn.setText(str(issues[0]["action_label"]))
                        self.preview_quick_fix_btn.show()
                    else:
                        self.preview_quick_fix_btn.hide()
                self.preview_issues_btn.setVisible(bool(issues))
                self._style_preview_issues_banner()
                self.preview_issues_banner.show()
            else:
                self._top_preview_attention_issue = None
                if hasattr(self, "preview_quick_fix_btn"):
                    self.preview_quick_fix_btn.hide()
                self.preview_issues_banner.hide()
        return lines

    def _run_top_preview_issue_fix(self) -> None:
        issue = getattr(self, "_top_preview_attention_issue", None)
        if issue is not None:
            self._resolve_attention_issue(issue)
            self._render_dry_run_plans(self._all_plans)

    def _inline_fix_approve_plan(self, row_idx: int) -> None:
        entries = self.preview_list_view.model_ref.entries
        if not (0 <= row_idx < len(entries)):
            return
        plan = entries[row_idx].plan
        if plan.status == "conflict":
            plan.dest_path = unique_destination_path(plan.dest_path.parent, plan.dest_path.name)
        plan.status = "ready"
        plan.approved = True
        plan.plan_signature = compute_plan_signature(plan)
        self.preview_list_view.model_ref.refresh_row(row_idx, checked=True)
        scoped = self._filtered_plans(self._all_plans)
        self._sync_preview_issues_banner(scoped)
        self._update_preview_selection_count()
        self._update_summary_tiles()
        self._show_toast(f"Approved move for '{plan.source_path.name}'")

    def _render_dry_run_plans(self, plans: List[MovePlan]) -> None:
        self._preview_dirty = False
        scoped = self._filtered_plans(plans)
        issue_lines = self._sync_preview_issues_banner(scoped)
        if self._ai_reorg_folder is not None:
            scope_label = f"AI plan: {self._ai_reorg_folder.name}"
        elif self._active_folder == "All":
            scope_label = "all watched folders"
        else:
            scope_label = Path(self._active_folder).name
        count = len(scoped)
        self.dry_run_summary.setText(
            f"No pending files in {scope_label}" if count == 0
            else f"{count} pending {'file' if count == 1 else 'files'} in {scope_label}"
        )
        if not scoped:
            if issue_lines:
                self.preview_empty_lbl.setText(
                    f"No auto-ready files in {scope_label}, but {len(issue_lines)} item(s) have issues:\n"
                    + "\n".join(f"• {ln}" for ln in issue_lines[:4])
                )
            else:
                self.preview_empty_lbl.setText(f"No pending files in {scope_label} — everything is clean.")
            self.preview_list_view.set_plans([])
            self.preview_body_stack.setCurrentIndex(1)
        else:
            self.preview_list_view.set_plans(scoped)
            self.preview_body_stack.setCurrentIndex(0)
        self._update_preview_selection_count()

    def _domains_by_destination(self) -> Dict[str, List[str]]:
        grouped: Dict[str, List[str]] = {}
        for dom, dest in self.config.domain_rules.items():
            grouped.setdefault(dest, []).append(dom)
        return grouped

    def _active_rule_map(self) -> Dict[str, List[str]]:
        if self._rule_mode == "pdf":
            return self.config.pdf_rules
        if self._rule_mode == "extensions":
            return self.config.category_extensions
        if self._rule_mode == "domains":
            return self._domains_by_destination()
        return self.config.custom_keyword_rules

    def _switch_rule_mode(self, mode: str) -> None:
        self._rule_mode = mode
        btn_states = (
            (self.rule_mode_pdf_btn, mode == "pdf"),
            (self.rule_mode_custom_btn, mode == "custom"),
            (self.rule_mode_ext_btn, mode == "extensions"),
            (self.rule_mode_domains_btn, mode == "domains"),
        )
        for btn, active in btn_states:
            btn.setProperty("active", "true" if active else "false")
            btn.style().unpolish(btn)
            btn.style().polish(btn)

        if mode == "pdf":
            self.rule_list_hdr.setText("PDF SUBFOLDERS")
            self.new_cat_input.setPlaceholderText("New subfolder...")
            self.rule_kw_hint.setText("Keywords matched inside PDF text and filename (comma-separated):")
        elif mode == "extensions":
            self.rule_list_hdr.setText("FILE EXTENSION CATEGORIES")
            self.new_cat_input.setPlaceholderText("New category...")
            self.rule_kw_hint.setText("File extensions routed to this folder (comma-separated, e.g. .stl, .obj):")
        elif mode == "domains":
            self.rule_list_hdr.setText("DESTINATION FOLDERS")
            self.new_cat_input.setPlaceholderText("e.g. PDFs/Research")
            self.rule_kw_hint.setText("Website domains routed to this folder (comma-separated, e.g. stripe.com, github.com):")
        else:
            self.rule_list_hdr.setText("DESTINATION CATEGORIES")
            self.new_cat_input.setPlaceholderText("New category...")
            self.rule_kw_hint.setText("Filename keywords routed directly to this category (comma-separated):")
        self._populate_rule_list()

    def _populate_rule_list(self, select_name: Optional[str] = None) -> None:
        self.rule_cat_list.blockSignals(True)
        self.rule_cat_list.clear()
        rules_map = self._active_rule_map()
        if self._rule_mode == "custom" and not rules_map:
            for cat in self.config.category_extensions.keys():
                self.rule_cat_list.addItem(QListWidgetItem(cat))
        else:
            for cat in rules_map.keys():
                self.rule_cat_list.addItem(QListWidgetItem(cat))
        self.rule_cat_list.blockSignals(False)

        if self.rule_cat_list.count() > 0:
            if select_name:
                matches = self.rule_cat_list.findItems(select_name, Qt.MatchFlag.MatchExactly)
                if matches:
                    self.rule_cat_list.setCurrentItem(matches[0])
                    return
            self.rule_cat_list.setCurrentRow(0)
        else:
            self.selected_rule_title.setText("No category selected")
            self.rule_keywords_input.clear()

    def _load_rule_keywords(self, category: str) -> None:
        if not category:
            return
        self.selected_rule_title.setText(category)
        kws = self._active_rule_map().get(category, [])
        self.rule_keywords_input.setPlainText(", ".join(kws))

    def _add_rule_category(self) -> None:
        name = self.new_cat_input.text().strip()
        if not name:
            return
        if self._rule_mode == "domains":
            if not self.rule_cat_list.findItems(name, Qt.MatchFlag.MatchExactly):
                self.rule_cat_list.addItem(QListWidgetItem(name))
        else:
            rules_map = self._active_rule_map()
            if name not in rules_map:
                rules_map[name] = []
                if not self.rule_cat_list.findItems(name, Qt.MatchFlag.MatchExactly):
                    self.rule_cat_list.addItem(QListWidgetItem(name))
                self.config.save()
        items = self.rule_cat_list.findItems(name, Qt.MatchFlag.MatchExactly)
        if items:
            self.rule_cat_list.setCurrentItem(items[0])
        self.new_cat_input.clear()
        self._refresh_chip_styles()

    def _remove_rule_category(self) -> None:
        item = self.rule_cat_list.currentItem()
        if not item:
            return
        cat = item.text()
        rules_map = self._active_rule_map()
        if cat not in rules_map:
            return
        confirmed = ConfirmDialog.ask(
            parent=self,
            palette=self.palette,
            title=f"Remove '{cat}' rule?",
            message="This removes the routing rule from DropSort settings. No existing files are modified.",
            confirm_text="Remove rule",
            cancel_text="Keep rule",
            tone="warning",
        )
        if not confirmed:
            return
        if self._rule_mode == "domains":
            for dom in [d for d, dest in self.config.domain_rules.items() if dest == cat]:
                del self.config.domain_rules[dom]
        else:
            del rules_map[cat]
        self.config.save()
        self._populate_rule_list()
        self._show_toast(f"Removed rule '{cat}'")
        self._start_background_scan()

    def _save_rule_keywords(self) -> None:
        item = self.rule_cat_list.currentItem()
        if not item:
            return
        cat = item.text()
        raw_items = [k.strip() for k in self.rule_keywords_input.toPlainText().split(",") if k.strip()]
        if self._rule_mode == "extensions":
            keywords = [k if k.startswith(".") else f".{k}" for k in (x.lower() for x in raw_items)]
        elif self._rule_mode == "domains":
            keywords = [x.lower().lstrip(".") for x in raw_items]
            for dom in [d for d, dest in self.config.domain_rules.items() if dest == cat]:
                del self.config.domain_rules[dom]
            for dom in keywords:
                self.config.domain_rules[dom] = cat
            self.config.save()
            self._show_toast(f"Saved {len(keywords)} domain(s) for {cat}")
            self._start_background_scan()
            return
        else:
            keywords = raw_items
        rules_map = self._active_rule_map()
        if keywords or self._rule_mode in ("pdf", "extensions") or cat in rules_map:
            rules_map[cat] = keywords
        self.config.save()
        prefix = "PDFs / " if self._rule_mode == "pdf" else ""
        label_unit = "extension(s)" if self._rule_mode == "extensions" else "keyword(s)"
        self._show_toast(f"Saved {len(keywords)} {label_unit} for {prefix}{cat}")
        self._start_background_scan()

    def _test_filename_rule(self, text: str) -> None:
        clean = (text or "").strip()
        if clean and hasattr(self, "rule_quick_test_panel") and not self.rule_quick_test_panel.is_expanded():
            self.rule_quick_test_panel.set_expanded(True)
        if not clean:
            self.pdf_test_label.setText(
                "Type a filename above or choose a PDF to inspect its exact destination folder."
            )
            return
        res = preview_filename_route(clean, self.config)
        if res is None:
            pseudo = Path(clean)
            hit = evaluate_protection(
                pseudo,
                ignore_globs=self.config.ignore_filenames,
                ignore_extensions=self.config.ignore_extensions,
                allow_disk_metadata=False,
            )
            if hit is not None:
                self.pdf_test_label.setText(
                    f"{hit.action}: {hit.reason} ({hit.rule_id}) — left untouched"
                )
                return
            ext_res = resolve_extension(
                pseudo,
                enabled_category_ids=set(self.config.enabled_categories),
                custom_mappings=self.config.custom_extensions,
                allow_disk_metadata=False,
            )
            if ext_res.decision in ("review", "disabled_category"):
                self.pdf_test_label.setText(ext_res.reason)
                return
            self.pdf_test_label.setText(
                f"'{clean}' will be skipped or left untouched in root based on your current ignore/unmatched rules."
            )
            return
        dest = str(res.relative_folder).replace("\\", "/")
        self.pdf_test_label.setText(
            f"Destination: {dest}  •  Confidence: {int(res.confidence * 100)}%  •  {res.reason}"
        )

    def _test_pdf_dialog(self) -> None:
        file_path, _ = QFileDialog.getOpenFileName(
            self,
            "Select PDF to Test",
            str(self.organizer.watch_dir),
            "PDF Files (*.pdf)",
        )
        if not file_path:
            return
        res = classify_pdf(
            path=Path(file_path),
            rules=self.config.pdf_rules,
            fallback_folder=self.config.pdf_fallback_folder,
            use_ocr_fallback=self.config.use_ocr_fallback,
            use_ollama_fallback=self.config.use_ollama_fallback,
            ollama_url=self.config.ollama_url,
            ollama_model=self.config.ollama_model,
        )
        signals = ", ".join(res.matched_signals) if res.matched_signals else (res.note or "none")
        self.pdf_test_label.setText(
            f"Destination: PDFs / {res.subcategory}  •  Confidence: {int(res.confidence * 100)}%  •  "
            f"Method: {res.method}  •  Signals: {signals}"
        )

    # ------------------------------------------------------------------ Module 05 Rules & Smart Automation
    def _switch_rules_section(self, idx: int) -> None:
        if not hasattr(self, "rules_stack"):
            return
        safe_idx = max(0, min(5, int(idx)))
        self.rules_stack.setCurrentIndex(safe_idx)
        for i, btn in enumerate(getattr(self, "rules_tab_buttons", [])):
            btn.setProperty("active", "true" if i == safe_idx else "false")
            btn.style().unpolish(btn)
            btn.style().polish(btn)
        if getattr(self.config, "rules_active_tab", 0) != safe_idx:
            self.config.rules_active_tab = safe_idx
            self.config.save()
        self._refresh_custom_rules_ui()

    def _refresh_custom_rules_ui(self) -> None:
        if not hasattr(self, "rule_kpi_total"):
            return
        rules = [AutomationRule.from_dict(r) for r in getattr(self.config, "custom_rules", []) if isinstance(r, dict)]
        active_cnt = sum(1 for r in rules if r.enabled)
        conflicts = detect_rule_conflicts(rules)
        suggs = list(getattr(self.config, "rule_suggestions", []))

        self.rule_kpi_total.set_data(len(rules), "configured custom rules", delta_text=str(len(rules)), delta_tone="neutral")
        self.rule_kpi_active.set_data(active_cnt, "enabled for evaluation", delta_text=str(active_cnt), delta_tone="up" if active_cnt else "neutral")
        self.rule_kpi_conflicts.set_data(len(conflicts), "equal-priority overlaps", delta_text="Clean" if not conflicts else f"! {len(conflicts)}", delta_tone="up" if not conflicts else "down")
        self.rule_kpi_suggestions.set_data(len(suggs), "awaiting user approval", delta_text=str(len(suggs)), delta_tone="neutral")

        if hasattr(self, "custom_rules_list_layout"):
            while self.custom_rules_list_layout.count():
                it = self.custom_rules_list_layout.takeAt(0)
                w = it.widget()
                if w is not None:
                    w.hide()
                    w.setParent(None)
                    w.deleteLater()
            q = (self.rules_search_input.text().strip().lower() if hasattr(self, "rules_search_input") else "")
            filtered = [r for r in rules if not q or q in r.name.lower() or q in r.dest_template.lower()]
            if not filtered:
                empty_lbl = QLabel("No custom rules yet — click '+ Create rule' or import a template pack.")
                empty_lbl.setStyleSheet(f"color: {self.palette.text_muted}; font-size: 12.5px;")
                self.custom_rules_list_layout.addWidget(empty_lbl)
            else:
                for rule in sorted(filtered, key=lambda x: (x.priority, x.name.lower())):
                    row = QFrame()
                    row.setObjectName("SubPanel")
                    rl = QHBoxLayout(row)
                    rl.setContentsMargins(12, 8, 12, 8)
                    rl.setSpacing(8)
                    scope_txt = Path(rule.scope_folders[0]).name if rule.scope_folders else "All folders"
                    state_txt = "Active" if rule.enabled else "Draft"
                    lbl = QLabel(f"[P{rule.priority}] {rule.name}  •  → {rule.dest_template}  ({scope_txt}, v{rule.version}, {state_txt})")
                    lbl.setWordWrap(True)
                    rl.addWidget(lbl, stretch=1)

                    tog_btn = QPushButton("Disable" if rule.enabled else "Enable")
                    tog_btn.setObjectName("OutlinedBtn")
                    tog_btn.setCursor(Qt.CursorShape.PointingHandCursor)
                    tog_btn.clicked.connect(lambda _c=False, rid=rule.rule_id: self._toggle_custom_rule(rid))
                    rl.addWidget(tog_btn)

                    ed_btn = QPushButton("Edit")
                    ed_btn.setObjectName("OutlinedBtn")
                    ed_btn.setCursor(Qt.CursorShape.PointingHandCursor)
                    ed_btn.clicked.connect(lambda _c=False, rl_obj=rule: self._open_visual_rule_builder(rl_obj))
                    rl.addWidget(ed_btn)

                    if rule.versions:
                        rb_btn = QPushButton("Rollback")
                        rb_btn.setObjectName("OutlinedBtn")
                        rb_btn.setCursor(Qt.CursorShape.PointingHandCursor)
                        rb_btn.clicked.connect(lambda _c=False, rid=rule.rule_id: self._rollback_custom_rule(rid))
                        rl.addWidget(rb_btn)

                    del_btn = QPushButton("Delete")
                    del_btn.setObjectName("OutlinedBtn")
                    del_btn.setCursor(Qt.CursorShape.PointingHandCursor)
                    del_btn.clicked.connect(lambda _c=False, rid=rule.rule_id: self._delete_custom_rule(rid))
                    rl.addWidget(del_btn)
                    self.custom_rules_list_layout.addWidget(row)
                self.custom_rules_list_layout.addStretch()

        if hasattr(self, "smart_status_lbl"):
            import shutil as _sh
            ol = "Connected/Enabled" if self.config.use_ollama_fallback else "Disabled"
            ocr = "Available" if _sh.which("tesseract") else "Setup Required"
            mid = str(getattr(self.config, "ollama_mid_model", "") or "").strip()
            smart = str(getattr(self.config, "ollama_smart_model", "") or "").strip()
            models = self.config.ollama_model
            if mid:
                models += f" + {mid}"
            if smart:
                models += f" + {smart}"
            self.smart_status_lbl.setText(f"Local AI: {ol} ({models})  •  OCR Engine: {ocr}  •  Learning threshold: {getattr(self.config, 'learning_threshold', 3)} corrections")
            while self.suggestions_layout.count():
                it = self.suggestions_layout.takeAt(0)
                w = it.widget()
                if w is not None:
                    w.hide()
                    w.setParent(None)
                    w.deleteLater()
            if not suggs:
                sl = QLabel("No pending learning suggestions.")
                sl.setStyleSheet(f"color: {self.palette.text_muted}; font-size: 12px;")
                self.suggestions_layout.addWidget(sl)
            else:
                for sg in suggs:
                    sr = QFrame()
                    sr.setObjectName("SubPanel")
                    srl = QHBoxLayout(sr)
                    srl.setContentsMargins(10, 8, 10, 8)
                    ev_txt = ", ".join(sg.get("evidence", [])[:3])
                    s_lbl = QLabel(f"{sg.get('name', 'Suggested rule')}  (Evidence: {ev_txt})")
                    s_lbl.setWordWrap(True)
                    srl.addWidget(s_lbl, stretch=1)
                    sid = str(sg.get("suggestion_id", ""))
                    app_b = QPushButton("Approve")
                    app_b.setObjectName("PrimaryBtn")
                    app_b.clicked.connect(lambda _c=False, i=sid: self._approve_rule_suggestion(i))
                    dis_b = QPushButton("Dismiss")
                    dis_b.setObjectName("OutlinedBtn")
                    dis_b.clicked.connect(lambda _c=False, i=sid: self._dismiss_rule_suggestion(i, never_again=False))
                    nev_b = QPushButton("Never suggest")
                    nev_b.setObjectName("OutlinedBtn")
                    nev_b.clicked.connect(lambda _c=False, i=sid: self._dismiss_rule_suggestion(i, never_again=True))
                    srl.addWidget(app_b)
                    srl.addWidget(dis_b)
                    srl.addWidget(nev_b)
                    self.suggestions_layout.addWidget(sr)

        if hasattr(self, "exclusions_summary_lbl"):
            prots = self.store.list_restoration_protections()
            self.exclusions_summary_lbl.setText(
                f"System protections: Active (OS/app internals, partial downloads, symlinks, .git repos)\n"
                f"Custom filename exclusions: {len(self.config.ignore_filenames)}  •  "
                f"Temporary 24h ignores: {len(self.config.temporary_ignores)}  •  "
                f"Undo-protected files: {len(prots)}"
            )

    def _open_visual_rule_builder(self, existing_rule: Optional[AutomationRule] = None) -> None:
        dlg = VisualRuleBuilderDialog(
            palette=self.palette,
            watch_dirs=self.config.watch_dirs,
            existing_rule=existing_rule,
            max_depth=max(4, int(self.config.ai_max_depth) + 1),
            parent=self,
        )
        if dlg.exec() != QDialog.DialogCode.Accepted or dlg.built_rule is None:
            return
        new_dict = dlg.built_rule.to_dict()
        updated = [r for r in self.config.custom_rules if str(r.get("rule_id")) != dlg.built_rule.rule_id]
        updated.append(new_dict)
        self.config.custom_rules = updated
        self.config.save()
        self._refresh_custom_rules_ui()
        # Do NOT silently move existing files when saving rule (RVAL-30); rescan Preview only
        self._show_toast(f"Saved rule '{dlg.built_rule.name}' v{dlg.built_rule.version} (existing files untouched)")
        self._start_background_scan()

    def _generate_rule_from_english(self) -> None:
        if self._ai_rule_worker and self._ai_rule_worker.isRunning():
            return
        text = self.ai_rule_prompt_input.text().strip() if hasattr(self, "ai_rule_prompt_input") else ""
        if len(text) < 4:
            self._show_toast("Describe the files to match and destination folder first", tone="warning")
            return
        if hasattr(self, "ai_rule_generate_btn"):
            self.ai_rule_generate_btn.setEnabled(False)
            self.ai_rule_generate_btn.setText("Drafting…")
        folders = self._collect_all_destination_folders() if hasattr(self, "_collect_all_destination_folders") else []
        self._ai_rule_worker = AIRuleGeneratorWorker(text, self.config, existing_folders=folders)
        self._ai_rule_worker.finished_rule.connect(self._on_ai_rule_generated)
        self._ai_rule_worker.start()

    def _on_ai_rule_generated(self, rule_obj: object, err_msg: str) -> None:
        if hasattr(self, "ai_rule_generate_btn"):
            self.ai_rule_generate_btn.setEnabled(True)
            self.ai_rule_generate_btn.setText("AI Draft Rule")
        if self._quitting:
            return
        if rule_obj is None:
            self._show_toast(err_msg or "Could not draft rule from description", tone="warning")
            return
        if hasattr(self, "ai_rule_prompt_input"):
            self.ai_rule_prompt_input.clear()
        self._open_visual_rule_builder(existing_rule=rule_obj)

    def _toggle_custom_rule(self, rule_id: str) -> None:
        for r in self.config.custom_rules:
            if str(r.get("rule_id")) == rule_id:
                r["enabled"] = not bool(r.get("enabled", True))
                break
        self.config.save()
        self._refresh_custom_rules_ui()
        self._start_background_scan()

    def _rollback_custom_rule(self, rule_id: str) -> None:
        """Restore previous rule configuration version without touching organized files (RVAL-38)."""
        for r in self.config.custom_rules:
            if str(r.get("rule_id")) == rule_id:
                versions = list(r.get("versions", []))
                if not versions:
                    return
                prev = versions.pop()
                r["name"] = prev.get("name", r.get("name"))
                r["priority"] = prev.get("priority", r.get("priority"))
                r["dest_template"] = prev.get("dest_template", r.get("dest_template"))
                r["rename_template"] = prev.get("rename_template", r.get("rename_template"))
                r["condition_group"] = prev.get("condition_group", r.get("condition_group"))
                r["scope_folders"] = prev.get("scope_folders", r.get("scope_folders"))
                r["action_type"] = prev.get("action_type", r.get("action_type"))
                r["policy"] = prev.get("policy", r.get("policy"))
                r["version"] = int(prev.get("version", 1))
                r["versions"] = versions
                self.config.save()
                self._refresh_custom_rules_ui()
                self._show_toast(f"Restored configuration for '{r['name']}' to v{r['version']} (files untouched)")
                self._start_background_scan()
                return

    def _delete_custom_rule(self, rule_id: str) -> None:
        confirmed = ConfirmDialog.ask(
            parent=self,
            palette=self.palette,
            title="Delete custom rule?",
            message="This deletes the custom rule configuration. Existing organized files are left untouched.",
            confirm_text="Delete rule",
            cancel_text="Keep rule",
            tone="warning",
        )
        if not confirmed:
            return
        self.config.custom_rules = [r for r in self.config.custom_rules if str(r.get("rule_id")) != rule_id]
        self.config.save()
        self._refresh_custom_rules_ui()
        self._start_background_scan()

    def _import_rules_json_dialog(self) -> None:
        in_path, _ = QFileDialog.getOpenFileName(
            self, "Import DropSort Rules JSON", str(Path.home()), "JSON Files (*.json)"
        )
        if not in_path:
            return
        try:
            imp, rej, notes = import_rules_json(Path(in_path), self.config)
            self.config.save()
            self._refresh_custom_rules_ui()
            msg = f"Imported {imp} rule(s) as inactive drafts."
            if rej:
                msg += f" Rejected {rej}: {notes[0]}"
            self._show_toast(msg)
        except Exception as exc:
            ConfirmDialog.notify(self, self.palette, "Import Failed", str(exc), tone="warning")

    def _export_rules_json_dialog(self) -> None:
        out_path, _ = QFileDialog.getSaveFileName(
            self, "Export DropSort Rules JSON", str(Path.home() / "dropsort_rules.json"), "JSON Files (*.json)"
        )
        if not out_path:
            return
        export_rules_json(Path(out_path), self.config)
        self._show_toast(f"Exported {len(self.config.custom_rules)} custom rule(s)")

    def _import_builtin_template(self, tpl: Dict[str, object]) -> None:
        tid = str(tpl.get("id", "tpl"))
        added = 0
        for item in tpl.get("rules", []):  # type: ignore[attr-defined]
            if isinstance(item, dict):
                rule = build_rule_from_template_entry(item, tid)
                self.config.custom_rules.append(rule.to_dict())
                added += 1
        self.config.save()
        self._refresh_custom_rules_ui()
        self._switch_rules_section(0)
        self._show_toast(f"Imported {added} rule(s) from '{tpl.get('title')}' as inactive drafts")

    def _approve_rule_suggestion(self, suggestion_id: str) -> None:
        target = next((s for s in self.config.rule_suggestions if str(s.get("suggestion_id")) == suggestion_id), None)
        if not target:
            return
        rule = build_rule_from_template_entry(
            {
                "name": str(target.get("name", "Learned rule")),
                "extension": str(target.get("extension", "")),
                "keyword": str(target.get("keyword", "")),
                "dest": str(target.get("dest", "Documents")),
                "priority": 18,
            },
            "learned",
        )
        rule.enabled = True  # Explicitly approved by user!
        self.config.custom_rules.append(rule.to_dict())
        self.config.rule_suggestions = [s for s in self.config.rule_suggestions if str(s.get("suggestion_id")) != suggestion_id]
        self.config.save()
        self._refresh_custom_rules_ui()
        self._show_toast(f"Activated learned rule '{rule.name}'")
        self._start_background_scan()

    def _dismiss_rule_suggestion(self, suggestion_id: str, never_again: bool = False) -> None:
        target = next((s for s in self.config.rule_suggestions if str(s.get("suggestion_id")) == suggestion_id), None)
        if target and never_again:
            sig = str(target.get("signature", "")).lower()
            if sig and sig not in self.config.dismissed_learning_patterns:
                self.config.dismissed_learning_patterns.append(sig)
        self.config.rule_suggestions = [s for s in self.config.rule_suggestions if str(s.get("suggestion_id")) != suggestion_id]
        self.config.save()
        self._refresh_custom_rules_ui()

    def _style_tester_visual_card(self) -> None:
        if not hasattr(self, "tester_visual_card"):
            return
        self.tester_step_file.setStyleSheet(
            f"color: {self.palette.text_primary}; font-size: 12.5px; font-weight: 600; background: transparent; border: none;"
        )
        self.tester_step_reason.setStyleSheet(
            f"color: {self.palette.text_secondary}; font-size: 12px; background: transparent; border: none;"
        )
        for arr in (getattr(self, "tester_arrow1", None), getattr(self, "tester_arrow2", None)):
            if arr is not None:
                arr.setStyleSheet(f"color: {self.palette.text_muted}; font-weight: 600; background: transparent; border: none;")
        if hasattr(self, "tester_teach_lbl"):
            self.tester_teach_lbl.setStyleSheet(
                f"color: {self.palette.text_pill_active}; font-size: 12px; font-weight: 600; background: transparent; border: none;"
            )

    def _on_tester_path_changed(self, text: str) -> None:
        clean = (text or "").strip()
        if not clean:
            if hasattr(self, "tester_step_file"):
                self.tester_step_file.setText("Type a filename above to see where DropSort sends it")
                for w in (self.tester_arrow1, self.tester_step_reason, self.tester_arrow2, self.tester_step_dest_btn, self.tester_teach_bar):
                    w.hide()
            return
        self._run_rule_tester_simulation()

    def _update_tester_visual_trace(self, res) -> None:
        if not hasattr(self, "tester_visual_card"):
            return
        self.tester_step_file.setText(f"📄 {res.filename}")
        self.tester_step_reason.setText(res.winning_rule or res.outcome.title())
        self.tester_step_dest_btn.setText(f"📁 {res.proposed_dest} ▾")
        for w in (self.tester_arrow1, self.tester_step_reason, self.tester_arrow2, self.tester_step_dest_btn):
            w.show()
        self.tester_teach_bar.hide()
        self._tester_pending_rule_data = None
        self._style_tester_visual_card()

    def _open_tester_dest_menu(self) -> None:
        if not hasattr(self, "tester_step_dest_btn"):
            return
        pop = FloatingDropdownPopup(self.palette, parent=self)
        self._active_action_popup = pop
        for label, value in self._destination_dropdown_options():
            pop.add_option(label, userData=value, icon_name="folder")
        pop.item_selected.connect(lambda _idx, data: self._on_tester_dest_picked(str(data)))
        pop.popup_below(self.tester_step_dest_btn, min_width=210)

    def _on_tester_dest_picked(self, dest_val: str) -> None:
        raw = self.tester_path_input.text().strip() if hasattr(self, "tester_path_input") else ""
        if not raw or not dest_val:
            return
        parts = dest_val.split("/", 1)
        cat = parts[0]
        sub = parts[1] if len(parts) > 1 else None
        fname = Path(raw).name or raw
        self._tester_pending_rule_data = (fname, cat, sub)
        self.tester_step_dest_btn.setText(f"📁 {dest_val} ▾")
        self.tester_teach_lbl.setText(f"Always send files like '{fname}' to {dest_val}?")
        self.tester_teach_bar.show()

    def _save_tester_learned_rule(self) -> None:
        pending = getattr(self, "_tester_pending_rule_data", None)
        if not pending:
            return
        fname, cat, sub = pending
        stem = Path(fname).stem
        kw = suggest_keyword_from_filename(stem) or stem.lower()
        if sub and cat != self.config.pdfs_folder:
            dest_tmpl = f"{cat}/{sub}"
            cond = RuleCondition("filename", "contains", kw) if kw else RuleCondition("extension", "is", Path(fname).suffix.lower())
            rule = AutomationRule(
                rule_id=f"rule_{int(time.time() * 1000)}",
                name=f"Send '{kw or Path(fname).suffix}' to {dest_tmpl}",
                priority=15,
                enabled=True,
                condition_group=ConditionGroup("AND", [cond]),
                action_type="move",
                dest_template=dest_tmpl,
                category=cat,
                subcategory=sub,
            )
            self.config.custom_rules.append(rule.to_dict())
            self.config.save()
        else:
            self._learn_rule_keyword(cat, sub, kw)
        self.tester_teach_bar.hide()
        self._tester_pending_rule_data = None
        self._refresh_custom_rules_ui()
        self._run_rule_tester_simulation()
        self._show_toast(f"Saved rule for '{kw}'")

    def _run_rule_tester_simulation(self) -> None:
        raw = self.tester_path_input.text().strip() if hasattr(self, "tester_path_input") else ""
        if not raw:
            return
        p = Path(raw).expanduser()
        res = simulate_path(p, self.config, allow_disk_read=p.exists())
        self._update_tester_visual_trace(res)
        lines = [
            f"Simulation Result: {res.outcome.upper()}  (Dry-run only — zero files modified)",
            f"File: {res.filename}",
            f"Proposed Destination: {res.proposed_dest}",
            f"Proposed Name: {res.proposed_name}",
            f"Winning Rule: {res.winning_rule}",
            "",
            "DECISION TRACE:",
        ]
        for step in res.trace:
            lines.append(f"• {step.stage} [{step.status.upper()}]: {step.detail}")
        self.tester_trace_output.setPlainText("\n".join(lines))

    def _run_watched_folder_simulation(self) -> None:
        root = Path(self._active_folder).expanduser() if self._active_folder != "All" else Path(self.config.watch_dirs[0]).expanduser()
        if not root.exists():
            return
        counts = {"ready": 0, "review": 0, "excluded": 0, "conflict": 0, "unmatched": 0}
        sample_lines: List[str] = []
        managed = {m.lower() for m in self.config.managed_root_folders()}
        for item in sorted(root.iterdir()):
            if item.is_dir() or item.name.lower() in managed:
                continue
            sim = simulate_path(item, self.config, allow_disk_read=True)
            counts[sim.outcome] = counts.get(sim.outcome, 0) + 1
            if len(sample_lines) < 30:
                sample_lines.append(f"[{sim.outcome.upper()}] {sim.filename} → {sim.proposed_dest} ({sim.winning_rule})")
        hdr = (
            f"Folder Simulation: {root.name} (Dry-run only — zero files moved)\n"
            f"Ready: {counts['ready']} · Review: {counts['review']} · Excluded: {counts['excluded']} · Conflicts: {counts['conflict']} · Unmatched: {counts['unmatched']}\n\n"
        )
        self.tester_trace_output.setPlainText(hdr + ("\n".join(sample_lines) if sample_lines else "No pending files in folder."))

    def _test_ollama(self) -> None:
        ok, msg = test_ollama_connection(
            self.ollama_url_input.text().strip(),
            self.ollama_model_input.text().strip(),
            local_only_ai=bool(getattr(self.config, "local_only_ai", True)),
            authorized_endpoints=list(getattr(self.config, "authorized_remote_endpoints", [])),
        )
        self._refresh_ai_ocr_readiness()
        if ok:
            ConfirmDialog.notify(self, self.palette, "Ollama Connected", msg, tone="success")
        else:
            ConfirmDialog.notify(self, self.palette, "Ollama Blocked or Unreachable", msg, tone="warning")

    def _on_install_model_choice_changed(self) -> None:
        if not hasattr(self, "ai_install_model_combo") or not hasattr(self, "ai_custom_model_input"):
            return
        is_custom = str(self.ai_install_model_combo.currentData() or "") == "__custom__"
        self.ai_custom_model_input.setVisible(is_custom)
        if is_custom:
            self.ai_custom_model_input.setFocus()

    def _selected_install_model_tag(self) -> str:
        if not hasattr(self, "ai_install_model_combo"):
            return ""
        choice = str(self.ai_install_model_combo.currentData() or "")
        if choice == "__custom__":
            return self.ai_custom_model_input.text().strip() if hasattr(self, "ai_custom_model_input") else ""
        return choice.strip()

    def _start_install_local_model(self) -> None:
        if self._quitting or (self._ollama_pull_worker and self._ollama_pull_worker.isRunning()):
            return
        model_tag = self._selected_install_model_tag()
        if not model_tag:
            self._show_toast("Enter a model tag first (e.g. qwen2.5:0.5b or llama3.2:1b)", tone="warning")
            return
        if hasattr(self, "ai_install_model_btn"):
            self.ai_install_model_btn.setEnabled(False)
            self.ai_install_model_btn.setText("Installing…")
        if hasattr(self, "ai_pull_progress_wrap"):
            self.ai_pull_progress_wrap.setVisible(True)
            self.ai_pull_progress_bar.setValue(2)
            self.ai_pull_status_lbl.setText(f"Preparing download for '{model_tag}'…")

        url = (
            self.ollama_url_input.text().strip()
            if hasattr(self, "ollama_url_input") and self.ollama_url_input.text().strip()
            else self.config.ollama_url
        )
        self._ollama_pull_worker = OllamaModelPullWorker(
            model=model_tag,
            ollama_url=url,
            local_only_ai=bool(getattr(self.config, "local_only_ai", True)),
            authorized_endpoints=list(getattr(self.config, "authorized_remote_endpoints", [])),
        )
        self._ollama_pull_worker.progress.connect(self._on_ollama_pull_progress)
        self._ollama_pull_worker.finished_pull.connect(self._on_ollama_pull_finished)
        self._ollama_pull_worker.start()

    def _on_ollama_pull_progress(self, pct: int, detail: str) -> None:
        if hasattr(self, "ai_pull_progress_wrap"):
            self.ai_pull_progress_wrap.setVisible(True)
            self.ai_pull_progress_bar.setValue(max(0, min(100, int(pct))))
            self.ai_pull_status_lbl.setText(detail)

    def _on_ollama_pull_finished(self, ok: bool, model_tag: str, message: str) -> None:
        if hasattr(self, "ai_install_model_btn"):
            self.ai_install_model_btn.setEnabled(True)
            self.ai_install_model_btn.setText("Install & Use")
        if self._quitting:
            return
        if ok:
            from dropsort.ai_sorter import is_vision_model_name

            if hasattr(self, "ai_pull_progress_bar"):
                self.ai_pull_progress_bar.setValue(100)
                self.ai_pull_status_lbl.setText(f"Installed & activated '{model_tag}'")
            if is_vision_model_name(model_tag):
                self.config.ai_vision_enabled = True
                self.config.ai_vision_model = model_tag
                if hasattr(self, "sw_ai_vision"):
                    self.sw_ai_vision.blockSignals(True)
                    self.sw_ai_vision.setChecked(True)
                    self.sw_ai_vision.blockSignals(False)
                if hasattr(self, "ai_vision_model_input"):
                    self.ai_vision_model_input.setText(model_tag)
            else:
                self.config.ollama_model = model_tag
                if hasattr(self, "ollama_model_input"):
                    self.ollama_model_input.setText(model_tag)
            if not self.config.use_ollama_fallback:
                self.config.use_ollama_fallback = True
                if hasattr(self, "sw_ollama"):
                    self.sw_ollama.blockSignals(True)
                    self.sw_ollama.setChecked(True)
                    self.sw_ollama.blockSignals(False)
            self.config.safe_save()
            self._refresh_ai_ocr_readiness()
            self._show_toast(f"Model '{model_tag}' installed & selected")
        else:
            if hasattr(self, "ai_pull_progress_wrap"):
                self.ai_pull_progress_wrap.setVisible(True)
                self.ai_pull_progress_bar.setValue(0)
                self.ai_pull_status_lbl.setText(f"Failed: {message}")
            self._show_toast(message or f"Failed to install '{model_tag}'", tone="warning")

    def _style_settings_adv_nav_toggle(self) -> None:
        btn = getattr(self, "_settings_adv_nav_toggle", None)
        if btn is None:
            return
        expanded = bool(getattr(self, "_settings_adv_nav_expanded", False))
        arrow = "▾" if expanded else "▸"
        btn.setText(f"{arrow}  Advanced")
        btn.setStyleSheet(
            f"QPushButton {{ background: transparent; border: none; text-align: left; "
            f"padding: 7px 10px; font-size: 11.5px; font-weight: 700; letter-spacing: 0.4px; "
            f"color: {self.palette.text_muted}; }}"
            f"QPushButton:hover {{ color: {self.palette.text_primary}; }}"
        )

    def _set_settings_advanced_nav_expanded(self, expanded: bool, user_triggered: bool = False) -> None:
        self._settings_adv_nav_expanded = bool(expanded)
        if user_triggered:
            self._settings_adv_user_toggled = True
        if hasattr(self, "_settings_adv_nav_container"):
            self._settings_adv_nav_container.setVisible(self._settings_adv_nav_expanded)
        self._style_settings_adv_nav_toggle()

    def _switch_settings_section(self, idx: int) -> None:
        if not hasattr(self, "settings_stack"):
            return
        safe_idx = max(0, min(self.settings_stack.count() - 1, int(idx)))
        if safe_idx in getattr(self, "_settings_adv_indices", ()) and hasattr(self, "_settings_adv_nav_container"):
            self._set_settings_advanced_nav_expanded(True)
        self.settings_stack.setCurrentIndex(safe_idx)
        for i, btn in enumerate(getattr(self, "settings_nav_buttons", [])):
            btn.setProperty("active", "true" if i == safe_idx else "false")
            btn.style().unpolish(btn)
            btn.style().polish(btn)
        if getattr(self.config, "settings_active_section", 0) != safe_idx:
            self.config.settings_active_section = safe_idx
            self.config.safe_save()
        if safe_idx == 4:
            self._refresh_ai_ocr_readiness()
        elif safe_idx == 7:
            self._refresh_memory_list_ui()
        elif safe_idx == 9:
            self._refresh_backups_list_ui()
        elif safe_idx == 10:
            self._refresh_shortcuts_ui()
        elif safe_idx == 11:
            self._refresh_system_health()

    def _filter_settings_search(self, query: str) -> None:
        if not hasattr(self, "_settings_section_rows"):
            return
        q = (query or "").strip().lower()
        matching_sections: List[int] = []
        total_matches = 0
        for sec_idx, items in self._settings_section_rows.items():
            sec_hits = 0
            for row, keywords in items:
                hit = (not q) or (q in keywords)
                row.setVisible(hit)
                if hit:
                    sec_hits += 1
                    total_matches += 1
            if not q or sec_hits > 0:
                matching_sections.append(sec_idx)

        for sec_idx, panel_entries in getattr(self, "_settings_collapsible_map", {}).items():
            for panel, panel_rows in panel_entries:
                if not q:
                    panel.setVisible(True)
                    if getattr(panel, "_auto_opened_by_search", False):
                        panel.set_expanded(False)
                        panel._auto_opened_by_search = False
                else:
                    p_hits = sum(1 for _r, kw in panel_rows if q in kw)
                    panel.setVisible(p_hits > 0)
                    if p_hits > 0 and not panel.is_expanded():
                        panel._auto_opened_by_search = True
                        panel.set_expanded(True)

        adv_indices = set(getattr(self, "_settings_adv_indices", ()))
        if hasattr(self, "_settings_adv_nav_container"):
            if q and any(s in adv_indices for s in matching_sections):
                self._set_settings_advanced_nav_expanded(True)
            elif not q and not getattr(self, "_settings_adv_user_toggled", False):
                cur_idx = self.settings_stack.currentIndex() if hasattr(self, "settings_stack") else 0
                self._set_settings_advanced_nav_expanded(cur_idx in adv_indices)

        for i, btn in enumerate(getattr(self, "settings_nav_buttons", [])):
            if not q:
                btn.setEnabled(True)
                btn.setVisible(True)
            else:
                has_hit = i in matching_sections
                btn.setEnabled(has_hit)
                btn.setVisible(True)
        if hasattr(self, "settings_search_count_lbl"):
            if not q:
                self.settings_search_count_lbl.setText("13 sections")
            else:
                self.settings_search_count_lbl.setText("1 result" if total_matches == 1 else f"{total_matches} results")
        cur = self.settings_stack.currentIndex() if hasattr(self, "settings_stack") else 0
        if q and matching_sections and cur not in matching_sections:
            self._switch_settings_section(matching_sections[0])

    def _refresh_ai_ocr_readiness(self) -> None:
        if not hasattr(self, "ai_ocr_live_status_lbl"):
            return
        ol = inspect_ollama_status(self.config, timeout=0.6)
        ocr = inspect_ocr_status(self.config)
        self.ai_ocr_live_status_lbl.setText(
            f"Ollama AI: {ol['state']} ({ol['detail']})   •   OCR Engine: {ocr['state']} ({ocr['detail']})"
        )

    def _purge_content_index(self) -> None:
        ok = ConfirmDialog.ask(
            parent=self,
            palette=self.palette,
            title="Purge local content search index?",
            message="Clears all stored PDF/image text snippets from DropSort's local search database. Your files and undo history remain untouched.",
            confirm_text="Purge Index",
            cancel_text="Cancel",
            tone="warning",
        )
        if not ok:
            return
        removed = self.store.clear_content_index()
        self._refresh_system_health()
        self._show_toast(f"Purged {removed} indexed content record(s)")

    def _refresh_backups_list_ui(self) -> None:
        if not hasattr(self, "backups_status_lbl"):
            return
        bk_dir = default_backup_dir(self.store.db_path.parent)
        items = list_verified_backups(bk_dir)
        if not items:
            self.backups_status_lbl.setText("No verified backups yet. Click 'Create Verified Backup' before major changes.")
            return
        lines = [f"Latest verified backups ({len(items)} stored cleanly):"]
        for it in items[:5]:
            badge = "VERIFIED" if it["valid"] else "INVALID"
            lines.append(f"• [{badge}] {it['name']}  ({format_bytes(int(it['size_bytes']))})")
        self.backups_status_lbl.setText("\n".join(lines))

    def _create_backup_now(self) -> None:
        ok, out_path, msg = create_verified_backup(
            db_path=self.store.db_path,
            config_path=self.config.config_path(),
            backup_dir=default_backup_dir(self.store.db_path.parent),
            label="manual",
            retention=max(1, int(getattr(self.config, "backup_retention", 7))),
        )
        self._refresh_backups_list_ui()
        self._refresh_system_health()
        if ok:
            self._show_toast(msg)
        else:
            ConfirmDialog.notify(self, self.palette, "Backup Failed", msg, tone="warning")

    def _restore_backup_dialog(self) -> None:
        bk_dir = default_backup_dir(self.store.db_path.parent)
        bk_dir.mkdir(parents=True, exist_ok=True)
        chosen, _ = QFileDialog.getOpenFileName(
            self,
            "Select Verified DropSort Backup",
            str(bk_dir),
            "DropSort Backups (*.zip)",
        )
        if not chosen:
            return
        bundle = Path(chosen)
        confirmed = ConfirmDialog.ask(
            parent=self,
            palette=self.palette,
            title=f"Restore backup '{bundle.name}'?",
            message=(
                "DropSort will verify integrity first, pause background watching, take a pre-restore checkpoint, "
                "and restore settings & history DB. Your organized files on disk are NEVER modified."
            ),
            confirm_text="Verify & Restore",
            cancel_text="Cancel",
            tone="warning",
        )
        if not confirmed:
            return
        self.store.close()
        ok, msg, _cp = restore_verified_backup(
            bundle_path=bundle,
            target_db_path=self.store.db_path,
            target_config_path=self.config.config_path(),
            pause_watcher_cb=lambda: self.watcher.stop(),
            backup_dir=bk_dir,
        )
        self.store = HistoryStore(self.store.db_path)
        self.organizer.store = self.store
        if ok:
            self.config = DropSortConfig.load(self.config.config_path())
            self.organizer.config = self.config
            self._sync_settings_widgets_from_config()
            self._apply_theme()
            self._refresh_backups_list_ui()
            self._refresh_system_health()
            self._mark_views_dirty_and_refresh_active()
            ConfirmDialog.notify(self, self.palette, "Backup Restored", msg, tone="success")
        else:
            ConfirmDialog.notify(self, self.palette, "Restore Rejected", msg, tone="warning")
        self._apply_watch_state()

    def _on_agent_feedback(self, worked: bool) -> None:
        result = self.agent_session.note_feedback(bool(worked))
        self.floating_folder.set_thinking(False)
        self.floating_folder.set_reply_text(result.reply)
        self.floating_folder.set_feedback_visible(False)
        self.floating_folder.set_suggestions([])
        self._refresh_learning_status()
        if not worked:
            self.floating_folder.command_input.setFocus()

    def _refresh_learning_status(self) -> None:
        try:
            from dropsort.agent.improve import improve_for

            report = improve_for(self).report()
        except Exception:
            return
        if hasattr(self, "floating_folder"):
            self.floating_folder.set_learning_text(report.short)
        if hasattr(self, "improve_status_lbl"):
            self.improve_status_lbl.setText(report.detail)

    def _refresh_memory_list_ui(self) -> None:
        if not hasattr(self, "memory_list_layout"):
            return
        from dropsort.agent.memory import KIND_LABELS, memory_for

        while self.memory_list_layout.count():
            item = self.memory_list_layout.takeAt(0)
            w = item.widget()
            if w is not None:
                w.deleteLater()
        self._refresh_learning_status()
        store = memory_for(self)
        items = store.list_active()
        if hasattr(self, "memory_empty_lbl"):
            self.memory_empty_lbl.setVisible(not items)
        if hasattr(self, "forget_all_memory_btn"):
            self.forget_all_memory_btn.setEnabled(bool(items))
        if hasattr(self, "undo_forget_all_memory_btn"):
            self.undo_forget_all_memory_btn.setEnabled(bool(getattr(store, "_forget_all_backup", None)))
        for m in items:
            row = QWidget()
            lay = QHBoxLayout(row)
            lay.setContentsMargins(0, 2, 0, 2)
            lay.setSpacing(8)
            kind = KIND_LABELS.get(m.kind, m.kind)
            text = QLabel(f"{kind} — {m.label}")
            text.setObjectName("SettingDesc")
            text.setWordWrap(True)
            lay.addWidget(text, stretch=1)
            forget_btn = QPushButton("Forget")
            forget_btn.setObjectName("OutlinedBtn")
            forget_btn.setCursor(Qt.CursorShape.PointingHandCursor)
            forget_btn.setFixedWidth(72)
            mid = int(m.id)
            forget_btn.clicked.connect(lambda _c=False, i=mid: self._forget_memory_id(i))
            lay.addWidget(forget_btn)
            self.memory_list_layout.addWidget(row)

    def _forget_memory_id(self, memory_id: int) -> None:
        from dropsort.agent.memory import memory_for

        store = memory_for(self)
        item = store.forget_id(int(memory_id))
        if item:
            self._show_toast(f"Forgot “{item.label}”")
        self._refresh_memory_list_ui()

    def _forget_all_memories_dialog(self) -> None:
        from dropsort.agent.memory import memory_for

        store = memory_for(self)
        n = len(store.list_active())
        if n == 0:
            self._show_toast("Nothing saved to forget")
            return
        ok = ConfirmDialog.ask(
            parent=self,
            palette=self.palette,
            title="Forget everything Sunny remembers?",
            message=(
                f"Removes {n} memor{'y' if n == 1 else 'ies'} stored only on this Mac.\n"
                "You can undo once with “Undo forget-all” right after."
            ),
            confirm_text="Forget everything",
            cancel_text="Cancel",
            tone="warning",
        )
        if not ok:
            return
        store.forget_all()
        self._refresh_memory_list_ui()
        self._show_toast(f"Forgot {n} memor{'y' if n == 1 else 'ies'}")

    def _undo_forget_all_memories(self) -> None:
        from dropsort.agent.memory import memory_for

        store = memory_for(self)
        restored = store.undo_forget_all()
        self._refresh_memory_list_ui()
        if restored:
            self._show_toast(f"Restored {restored} memor{'y' if restored == 1 else 'ies'}")
        else:
            self._show_toast("Nothing to undo")

    def _reset_active_settings_section(self) -> None:
        sec_idx = self.settings_stack.currentIndex() if hasattr(self, "settings_stack") else 0
        key_map = {
            0: "general",
            1: "appearance",
            3: "organization",
            4: "ai_ocr",
            5: "notifications",
            6: "privacy",
            8: "performance",
            10: "shortcuts",
        }
        sec_key = key_map.get(sec_idx)
        if not sec_key:
            self._show_toast("This section has no resettable preferences")
            return
        ok, changed = reset_settings_section(self.config, sec_key)
        if not ok:
            return
        self.config.safe_save()
        self._sync_settings_widgets_from_config()
        self._apply_theme()
        self._refresh_system_health()
        self._show_toast(f"Reset {len(changed)} setting(s) in current section to defaults")

    def _factory_reset_settings(self) -> None:
        confirmed = ConfirmDialog.ask(
            parent=self,
            palette=self.palette,
            title="Factory reset DropSort settings?",
            message=(
                "Creates a verified backup first, then resets preferences to clean defaults.\n"
                "Your Downloads/watched files and Move History remain safely intact."
            ),
            confirm_text="Create Backup & Reset",
            cancel_text="Cancel",
            tone="warning",
        )
        if not confirmed:
            return
        create_verified_backup(
            db_path=self.store.db_path,
            config_path=self.config.config_path(),
            backup_dir=default_backup_dir(self.store.db_path.parent),
            label="pre_factory_reset",
        )
        self.config = factory_reset_config(self.config, preserve_watch_dirs=True)
        self.config.safe_save()
        self.organizer.config = self.config
        self._sync_settings_widgets_from_config()
        self._apply_theme()
        self._refresh_backups_list_ui()
        self._refresh_system_health()
        self._show_toast("Settings reset to factory defaults (backup saved)")

    def _sync_settings_widgets_from_config(self) -> None:
        """Refresh Settings controls cleanly from self.config after reset/restore without firing redundant saves."""
        pairs_sw = [
            ("sw_auto_watch", self.config.auto_watch),
            ("sw_startup_org", self.config.organize_on_startup),
            ("sw_autostart", self.config.start_at_login),
            ("sw_launch_tray", self.config.launch_in_tray),
            ("sw_minimize_tray", self.config.minimize_to_tray),
            ("sw_floating_folder", getattr(self.config, "floating_folder_enabled", False)),
            ("sw_voice_agent", getattr(self.config, "voice_agent_enabled", False)),
            ("sw_voice_agent_ai", getattr(self.config, "voice_agent_enabled", False)),
            ("sw_voice_replies", getattr(self.config, "voice_replies_enabled", True)),
            ("sw_voice_followup", getattr(self.config, "voice_followup_enabled", True)),
            ("sw_agent_local_ai", getattr(self.config, "agent_local_ai", True)),
            ("sw_agent_apple_apps", getattr(self.config, "agent_use_apple_apps", True)),
            ("sw_agent_smart_index", getattr(self.config, "agent_smart_index", True)),
            ("sw_agent_confirm", getattr(self.config, "agent_confirm_risky", True)),
            ("sw_agent_hotkey", getattr(self.config, "agent_global_hotkey", True)),
            ("sw_agent_recap", getattr(self.config, "agent_weekly_recap", True)),
            ("sw_remember_geometry", self.config.remember_window_geometry),
            ("sw_reduce_animations", self.config.reduce_animations),
            ("sw_safe_mode", self.config.safe_desktop_documents_mode),
            ("sw_nested_category_folders", self.config.nested_category_folders),
            ("sw_smart_rename", self.config.smart_pdf_rename),
            ("sw_ocr", self.config.use_ocr_fallback),
            ("sw_ollama", self.config.use_ollama_fallback),
            ("sw_ai_nesting", self.config.ai_smart_nesting),
            ("sw_ai_rename", self.config.ai_smart_rename),
            ("sw_ai_vision", getattr(self.config, "ai_vision_enabled", True)),
            ("sw_popup_widget", self.config.show_popup_widget),
            ("sw_quiet_hours", self.config.quiet_hours_enabled),
            ("sw_local_only_ai", self.config.local_only_ai),
            ("sw_persistent_indexing", self.config.persistent_content_indexing),
            ("sw_notif_include_paths", self.config.notification_include_paths),
            ("sw_auto_backup", self.config.auto_backup_enabled),
            ("sw_auto_updates", self.config.auto_check_updates),
        ]
        for attr, val in pairs_sw:
            w = getattr(self, attr, None)
            if w is not None:
                w.blockSignals(True)
                w.setChecked(bool(val))
                w.blockSignals(False)
        combos = [
            ("theme_combo", self.config.theme),
            ("text_scale_combo", self.config.text_scale_pct),
            ("density_combo", self.config.display_density),
            ("default_page_combo", self.config.default_opening_page),
            ("agent_voice_combo", getattr(self.config, "agent_voice", "")),
            ("voice_pause_combo", float(getattr(self.config, "voice_pause_secs", 1.5) or 1.5)),
            ("org_mode_combo", self.config.organization_mode),
            ("dup_combo", self.config.duplicate_policy),
            ("confirm_thresh_combo", self.config.confirm_large_batch_threshold),
            ("confirm_large_file_combo", self.config.confirm_large_file_mb),
            ("ai_depth_combo", self.config.ai_max_depth),
            ("ai_rename_template_combo", getattr(self.config, "ai_rename_template", "")),
            ("ocr_page_limit_combo", self.config.ocr_page_limit),
            ("restore_prot_combo", self.config.restoration_protection_mode),
            ("browser_link_combo", self.config.browser_link_hours),
            ("history_retention_combo", self.config.history_retention_limit),
            ("installer_clean_combo", self.config.auto_clean_installers_days),
            ("perf_profile_combo", self.config.performance_profile),
            ("worker_conc_combo", self.config.worker_concurrency),
            ("cache_limit_combo", self.config.cache_limit_mb),
            ("min_disk_combo", self.config.min_free_disk_mb),
            ("backup_retention_combo", self.config.backup_retention),
            ("release_channel_combo", self.config.release_channel),
        ]
        for attr, val in combos:
            c = getattr(self, attr, None)
            if c is not None:
                idx = c.findData(val)
                if idx >= 0:
                    c.setCurrentIndex(idx)
        inputs = [
            ("user_name_input", self.config.user_name),
            ("ollama_url_input", self.config.ollama_url),
            ("ollama_model_input", self.config.ollama_model),
            ("ollama_mid_model_input", getattr(self.config, "ollama_mid_model", "")),
            ("ollama_smart_model_input", getattr(self.config, "ollama_smart_model", "")),
            ("ai_vision_model_input", getattr(self.config, "ai_vision_model", "")),
            ("ocr_lang_input", self.config.ocr_languages),
            ("quiet_start_input", self.config.quiet_hours_start),
            ("quiet_end_input", self.config.quiet_hours_end),
            ("screenshots_dir_input", self.config.screenshots_folder),
            ("pdfs_dir_input", self.config.pdfs_folder),
            ("other_dir_input", self.config.other_folder),
        ]
        for attr, val in inputs:
            le = getattr(self, attr, None)
            if le is not None:
                le.setText(str(val or ""))
        self._refresh_shortcuts_ui()
        self._refresh_ai_ocr_readiness()

    def _apply_custom_shortcut(self) -> None:
        action_id = str(self.shortcut_action_combo.currentData() or "")
        raw_spec = self.shortcut_key_input.text().strip()
        norm = normalize_shortcut_spec(raw_spec)
        if not action_id or not norm:
            ConfirmDialog.notify(self, self.palette, "Invalid Shortcut", "Enter a valid key combination like 'Ctrl+Shift+K'.", tone="warning")
            return
        candidate = dict(getattr(self.config, "custom_shortcuts", {}))
        candidate[action_id] = norm
        conflicts = detect_shortcut_conflicts(candidate)
        if conflicts:
            c0 = conflicts[0]
            ConfirmDialog.notify(
                self,
                self.palette,
                "Shortcut Conflict Rejected",
                f"'{c0['spec']}' already conflicts with '{c0['conflict_with']}'. Choose another key sequence.",
                tone="warning",
            )
            return
        self.config.custom_shortcuts = candidate
        self.config.safe_save()
        if action_id in self._shortcut_actions:
            self._shortcut_actions[action_id].setShortcuts([QKeySequence(norm)])
        self.shortcut_key_input.clear()
        self._refresh_shortcuts_ui()
        self._show_toast(f"Bound {action_id} to {norm}")

    def _reset_all_shortcuts(self) -> None:
        self.config.custom_shortcuts = {}
        self.config.safe_save()
        for aid, act in self._shortcut_actions.items():
            act.setShortcuts(key_sequences(aid))
        self._refresh_shortcuts_ui()
        self._show_toast("Restored default OS keyboard shortcuts")

    def _refresh_shortcuts_ui(self) -> None:
        if hasattr(self, "shortcuts_summary_lbl"):
            self.shortcuts_summary_lbl.setText(shortcuts_summary())
        if hasattr(self, "shortcuts_table_lbl"):
            overrides = getattr(self.config, "custom_shortcuts", {})
            lines = []
            from dropsort.ui.shortcuts import SHORTCUT_DESCRIPTIONS, format_shortcut_for_os

            for aid, desc in SHORTCUT_DESCRIPTIONS.items():
                specs = effective_shortcut_specs(aid, overrides)
                badge = format_shortcut_for_os(specs[0]) if specs else "Unassigned"
                tag = " (Custom)" if aid in overrides else ""
                lines.append(f"{badge:<14} —  {desc}{tag}")
            self.shortcuts_table_lbl.setText("\n".join(lines))

    def _export_sanitized_diagnostics_dialog(self) -> None:
        default_out = str(Path.home() / f"DropSort_Diagnostics_{datetime.now().strftime('%Y%m%d_%H%M%S')}.json")
        out_path, _ = QFileDialog.getSaveFileName(
            self,
            "Export Sanitized Diagnostics",
            default_out,
            "JSON Diagnostics (*.json)",
        )
        if not out_path:
            return
        written = export_sanitized_diagnostics(
            Path(out_path),
            self.config,
            self.store,
            watcher_running=self.watcher.is_running,
        )
        self._show_toast(f"Exported sanitized diagnostics to {written.name}")

    def _refresh_system_health(self) -> None:
        if not hasattr(self, "health_folders_lbl"):
            return
        dirs = [Path(d).expanduser() for d in self.config.watch_dirs]
        ok_dirs = sum(1 for d in dirs if d.exists() and d.is_dir())
        self.health_folders_lbl.setText(f"{ok_dirs} of {len(dirs)} available")

        if not self.config.start_at_login:
            self.health_autostart_lbl.setText("Off")
        else:
            active, _ = get_autostart_status()
            self.health_autostart_lbl.setText("On" if active else "Not working. Use Fix in General.")

        indexed = self.store.get_content_index_count()
        self.health_search_lbl.setText("1 file" if indexed == 1 else f"{indexed} files")

        ocr_ready = self._ocr_tools_available()
        self.health_ocr_lbl.setText("Ready" if ocr_ready else "Not installed")

        if hasattr(self, "health_diagnostics_list_layout"):
            sec_idx = self.settings_stack.currentIndex() if hasattr(self, "settings_stack") else -1
            on_health_view = (
                hasattr(self, "pages")
                and self.pages.currentIndex() == 5
                and sec_idx == 10
            )
            if not on_health_view and self.health_diagnostics_list_layout.count() > 0:
                return
            while self.health_diagnostics_list_layout.count():
                it = self.health_diagnostics_list_layout.takeAt(0)
                w = it.widget()
                if w is not None:
                    w.hide()
                    w.setParent(None)
                    w.deleteLater()
            if not on_health_view:
                return
            diag = collect_system_health_diagnostics(self.config, self.store, watcher_running=self.watcher.is_running)
            for chk in diag["checks"]:
                row_lbl = QLabel(f"• {chk['component']}: [{chk['status']}]  {chk['detail']}")
                row_lbl.setWordWrap(True)
                row_lbl.setObjectName("SettingDesc")
                self.health_diagnostics_list_layout.addWidget(row_lbl)

    def _refresh_autostart_status(self) -> None:
        if not self.config.start_at_login:
            self.autostart_status_lbl.setText("Off")
            self.autostart_repair_btn.setVisible(False)
            self._refresh_system_health()
            return
        active, status_msg = get_autostart_status()
        self.autostart_status_lbl.setText(status_msg)
        self.autostart_repair_btn.setVisible(not active)
        self._refresh_system_health()

    def _repair_autostart(self) -> None:
        ok, msg = set_autostart(True)
        self._refresh_autostart_status()
        if ok:
            self._show_toast("Login autostart repaired")
        else:
            ConfirmDialog.notify(self, self.palette, "Autostart Repair Failed", msg, tone="warning")

    def _on_pro_categories_toggled(self, checked: bool) -> None:
        reg = get_extension_registry()
        for cid in reg.professional_category_ids:
            self.config.set_category_enabled(cid, checked)
        self.config.save()
        state = "enabled" if checked else "disabled"
        self._show_toast(f"Professional categories {state} (8 families)")
        self._refresh_chip_styles()
        self._start_background_scan()

    def _add_custom_extension_rule(self) -> None:
        ext_txt = self.custom_ext_input.text().strip()
        cat_id = str(self.custom_ext_cat_combo.currentData() or "")
        ok, msg = self.config.add_custom_extension(ext_txt, cat_id)
        if not ok:
            ConfirmDialog.notify(self, self.palette, "Extension Mapping Rejected", msg, tone="warning")
            return
        self.config.save()
        self.custom_ext_input.clear()
        self._show_toast(msg)
        self._refresh_chip_styles()
        self._start_background_scan()

    def _sync_settings_preset_cards(self) -> None:
        cards = getattr(self, "_preset_cards", None)
        if not cards:
            return
        c = self.config
        if bool(getattr(c, "ai_smart_nesting", False)) and bool(getattr(c, "use_ollama_fallback", False)):
            active = "deep_tidy"
        elif getattr(c, "organization_mode", "smart_review") == "automatic" and bool(getattr(c, "auto_watch", True)):
            active = "autopilot"
        elif (
            getattr(c, "organization_mode", "smart_review") == "smart_review"
            and bool(getattr(c, "safe_desktop_documents_mode", True))
            and not bool(getattr(c, "ai_smart_nesting", False))
        ):
            active = "careful"
        else:
            active = ""
        for k, card in cards.items():
            card.set_selected(k == active)

    def _apply_behavior_preset(self, preset_key: str) -> None:
        presets = {
            "careful": {
                "org_mode": "smart_review",
                "safe": True,
                "batch": 15,
                "nested": True,
                "smart_pdf": True,
                "ollama": False,
                "ai_nest": False,
                "ai_rename": False,
                "label": "Careful",
            },
            "autopilot": {
                "org_mode": "automatic",
                "auto_watch": True,
                "safe": True,
                "batch": 25,
                "nested": True,
                "smart_pdf": True,
                "ollama": False,
                "ai_nest": False,
                "ai_rename": False,
                "label": "Autopilot",
            },
            "deep_tidy": {
                "org_mode": "smart_review",
                "safe": True,
                "batch": 15,
                "nested": True,
                "smart_pdf": True,
                "ollama": True,
                "ai_nest": True,
                "ai_rename": True,
                "label": "Deep Tidy",
            },
        }
        spec = presets.get(preset_key)
        if not spec:
            return
        widgets = [
            getattr(self, n, None)
            for n in (
                "sw_auto_watch", "org_mode_combo", "sw_safe_mode", "confirm_thresh_combo",
                "sw_nested_category_folders", "sw_smart_rename", "sw_ollama", "sw_ai_nesting", "sw_ai_rename",
            )
        ]
        for w in widgets:
            if w is not None:
                w.blockSignals(True)
        try:
            if "auto_watch" in spec and hasattr(self, "sw_auto_watch"):
                self.sw_auto_watch.setChecked(bool(spec["auto_watch"]))
            if hasattr(self, "org_mode_combo"):
                idx = self.org_mode_combo.findData(spec["org_mode"])
                if idx >= 0:
                    self.org_mode_combo.setCurrentIndex(idx)
            if hasattr(self, "sw_safe_mode"):
                self.sw_safe_mode.setChecked(bool(spec["safe"]))
            if hasattr(self, "confirm_thresh_combo"):
                idx = self.confirm_thresh_combo.findData(spec["batch"])
                if idx >= 0:
                    self.confirm_thresh_combo.setCurrentIndex(idx)
            if hasattr(self, "sw_nested_category_folders"):
                self.sw_nested_category_folders.setChecked(bool(spec["nested"]))
            if hasattr(self, "sw_smart_rename"):
                self.sw_smart_rename.setChecked(bool(spec["smart_pdf"]))
            if hasattr(self, "sw_ollama"):
                self.sw_ollama.setChecked(bool(spec["ollama"]))
            if hasattr(self, "sw_ai_nesting"):
                self.sw_ai_nesting.setChecked(bool(spec["ai_nest"]))
            if hasattr(self, "sw_ai_rename"):
                self.sw_ai_rename.setChecked(bool(spec["ai_rename"]))
        finally:
            for w in widgets:
                if w is not None:
                    w.blockSignals(False)
        self._save_settings(toast_text=f"Switched to {spec['label']} mode")

    def _save_settings(self, toast_text: str = "Settings saved") -> None:
        old_autostart = self.config.start_at_login
        old_theme = self.config.theme
        old_auto_watch = self.config.auto_watch

        self.config.auto_watch = self.sw_auto_watch.isChecked()
        if hasattr(self, "org_mode_combo"):
            self.config.organization_mode = str(self.org_mode_combo.currentData() or "smart_review")
        if self.config.auto_watch and not old_auto_watch:
            self._paused = False  # switching auto-sort on is an explicit resume
            self.config.auto_sort_paused = False
            self._snooze_timer.stop()
            self._snooze_remaining_secs = 0
        self.config.safe_desktop_documents_mode = self.sw_safe_mode.isChecked()
        if hasattr(self, "sw_nested_category_folders"):
            self.config.nested_category_folders = self.sw_nested_category_folders.isChecked()
        self.config.smart_pdf_rename = self.sw_smart_rename.isChecked()
        self.config.organize_on_startup = self.sw_startup_org.isChecked()
        self.config.start_at_login = self.sw_autostart.isChecked()
        self.config.use_ocr_fallback = self.sw_ocr.isChecked()
        self.config.theme = str(self.theme_combo.currentData())
        self.config.duplicate_policy = str(self.dup_combo.currentData())
        if hasattr(self, "restore_prot_combo"):
            self.config.restoration_protection_mode = str(self.restore_prot_combo.currentData() or "until_manual")
        if hasattr(self, "browser_link_combo"):
            new_hours = int(self.browser_link_combo.currentData() or 0)
            changed = new_hours != int(getattr(self.config, "browser_link_hours", 1))
            self.config.browser_link_hours = new_hours
            if changed:
                self.organizer.prune_browser_links(force=True)  # Off, or a shorter window, applies now
        if hasattr(self, "history_retention_combo"):
            old_limit = int(getattr(self.config, "history_retention_limit", 0))
            new_limit = int(self.history_retention_combo.currentData() or 0)
            self.config.history_retention_limit = new_limit
            if new_limit > 0 and new_limit != old_limit:
                self.store.prune_old_history(keep_last=new_limit)
        self.config.auto_clean_installers_days = int(self.installer_clean_combo.currentData() or 0)
        self.config.confirm_large_batch_threshold = int(self.confirm_thresh_combo.currentData() or 15)
        if hasattr(self, "confirm_large_file_combo"):
            self.config.confirm_large_file_mb = int(self.confirm_large_file_combo.currentData() or 0)
        self.config.user_name = self.user_name_input.text().strip()
        if hasattr(self, "coffee_url_input"):
            self.config.coffee_url = self.coffee_url_input.text().strip()
        self.config.show_popup_widget = self.sw_popup_widget.isChecked()
        self.config.screenshots_folder = self.screenshots_dir_input.text().strip() or "Screenshots"
        self.config.pdfs_folder = self.pdfs_dir_input.text().strip() or "PDFs"
        self.config.other_folder = self.other_dir_input.text().strip()
        patterns = [p.strip() for p in self.ignore_patterns_input.text().split(",") if p.strip()]
        self.config.ignore_filenames = patterns
        self.ignored_lbl.setText(f"{len(patterns)} ignored")
        self.config.use_ollama_fallback = self.sw_ollama.isChecked()
        self.config.ai_smart_nesting = self.sw_ai_nesting.isChecked()
        self.config.ai_max_depth = int(self.ai_depth_combo.currentData() or 3)
        self.config.ai_smart_rename = self.sw_ai_rename.isChecked()
        if hasattr(self, "ai_rename_template_combo"):
            self.config.ai_rename_template = str(self.ai_rename_template_combo.currentData() or "")
        if hasattr(self, "sw_ai_vision"):
            self.config.ai_vision_enabled = self.sw_ai_vision.isChecked()
        if hasattr(self, "ai_vision_model_input"):
            self.config.ai_vision_model = self.ai_vision_model_input.text().strip()
        self.config.ollama_url = self.ollama_url_input.text().strip() or "http://localhost:11434"
        self.config.ollama_model = self.ollama_model_input.text().strip() or "llama3.2"
        if hasattr(self, "ollama_mid_model_input"):
            self.config.ollama_mid_model = self.ollama_mid_model_input.text().strip()
        if hasattr(self, "ollama_smart_model_input"):
            self.config.ollama_smart_model = self.ollama_smart_model_input.text().strip()
        if hasattr(self, "sw_auto_updates"):
            self.config.auto_check_updates = self.sw_auto_updates.isChecked()

        # Module 06 fields
        if hasattr(self, "sw_launch_tray"):
            self.config.launch_in_tray = self.sw_launch_tray.isChecked()
        if hasattr(self, "sw_minimize_tray"):
            self.config.minimize_to_tray = self.sw_minimize_tray.isChecked()
        if hasattr(self, "sw_floating_folder"):
            self.config.floating_folder_enabled = self.sw_floating_folder.isChecked()
        if hasattr(self, "sw_voice_agent"):
            self.config.voice_agent_enabled = self.sw_voice_agent.isChecked()
        elif hasattr(self, "sw_voice_agent_ai"):
            self.config.voice_agent_enabled = self.sw_voice_agent_ai.isChecked()
        if hasattr(self, "sw_voice_followup"):
            self.config.voice_followup_enabled = self.sw_voice_followup.isChecked()
            if not self.config.voice_followup_enabled:
                self.agent_session.close_conversation()
        if hasattr(self, "sw_voice_replies"):
            self.config.voice_replies_enabled = self.sw_voice_replies.isChecked()
            if hasattr(self, "floating_folder"):
                self.floating_folder.set_replies_enabled(self.config.voice_replies_enabled)
        if hasattr(self, "sw_agent_local_ai"):
            self.config.agent_local_ai = self.sw_agent_local_ai.isChecked()
        if hasattr(self, "sw_agent_apple_apps"):
            self.config.agent_use_apple_apps = self.sw_agent_apple_apps.isChecked()
        if hasattr(self, "sw_agent_smart_index"):
            was = bool(getattr(self.config, "agent_smart_index", True))
            self.config.agent_smart_index = self.sw_agent_smart_index.isChecked()
            if self.config.agent_smart_index and not was and hasattr(self, "smart_indexer"):
                QTimer.singleShot(2000, self._run_smart_index)
            elif not self.config.agent_smart_index and hasattr(self, "smart_indexer"):
                self.smart_indexer.stop(wait=0.1)
        if hasattr(self, "sw_agent_confirm"):
            self.config.agent_confirm_risky = self.sw_agent_confirm.isChecked()
        if hasattr(self, "sw_agent_recap"):
            self.config.agent_weekly_recap = self.sw_agent_recap.isChecked()
        if hasattr(self, "sw_agent_hotkey"):
            self.config.agent_global_hotkey = self.sw_agent_hotkey.isChecked()
            if hasattr(self, "agent_hotkey"):
                if self.config.agent_global_hotkey:
                    self.agent_hotkey.register()
                else:
                    self.agent_hotkey.unregister()
        if hasattr(self, "sw_remember_geometry"):
            self.config.remember_window_geometry = self.sw_remember_geometry.isChecked()
        if hasattr(self, "default_page_combo"):
            self.config.default_opening_page = int(self.default_page_combo.currentData() or 0)
        if hasattr(self, "voice_pause_combo"):
            self.config.voice_pause_secs = float(self.voice_pause_combo.currentData() or 1.5)
            self.voice_listener.set_pause(self.config.voice_pause_secs)
        if hasattr(self, "agent_voice_combo"):
            self.config.agent_voice = str(self.agent_voice_combo.currentData() or "")
            self.agent_speaker.voice = self.config.agent_voice
        if hasattr(self, "text_scale_combo"):
            self.config.text_scale_pct = int(self.text_scale_combo.currentData() or 100)
            if responsive.update(user_pct=self.config.text_scale_pct):
                self._after_text_scale_change()
        if hasattr(self, "density_combo"):
            self.config.display_density = str(self.density_combo.currentData() or "comfortable")
        if hasattr(self, "sw_reduce_animations"):
            self.config.reduce_animations = self.sw_reduce_animations.isChecked()
        if hasattr(self, "ocr_lang_input"):
            self.config.ocr_languages = self.ocr_lang_input.text().strip() or "eng"
        if hasattr(self, "ocr_page_limit_combo"):
            self.config.ocr_page_limit = int(self.ocr_page_limit_combo.currentData() or 10)
        if hasattr(self, "sw_quiet_hours"):
            self.config.quiet_hours_enabled = self.sw_quiet_hours.isChecked()
        if hasattr(self, "quiet_start_input"):
            self.config.quiet_hours_start = self.quiet_start_input.text().strip() or "22:00"
        if hasattr(self, "quiet_end_input"):
            self.config.quiet_hours_end = self.quiet_end_input.text().strip() or "07:00"
        if hasattr(self, "sw_notif_moved"):
            self.config.notification_events = {
                "file_moved": self.sw_notif_moved.isChecked(),
                "batch_complete": self.sw_notif_batch.isChecked(),
                "errors": self.sw_notif_errors.isChecked(),
                "updates": bool(self.config.notification_events.get("updates", True)),
            }
        if hasattr(self, "sw_notif_group"):
            self.config.notification_group_batch = self.sw_notif_group.isChecked()
        if hasattr(self, "sw_local_only_ai"):
            self.config.local_only_ai = self.sw_local_only_ai.isChecked()
        if hasattr(self, "authorized_endpoints_input"):
            self.config.authorized_remote_endpoints = [
                e.strip() for e in self.authorized_endpoints_input.text().split(",") if e.strip()
            ]
        if hasattr(self, "sw_persistent_indexing"):
            self.config.persistent_content_indexing = self.sw_persistent_indexing.isChecked()
        if hasattr(self, "sw_notif_include_paths"):
            self.config.notification_include_paths = self.sw_notif_include_paths.isChecked()
        if hasattr(self, "perf_profile_combo"):
            self.config.performance_profile = str(self.perf_profile_combo.currentData() or "balanced")
        if hasattr(self, "worker_conc_combo"):
            self.config.worker_concurrency = int(self.worker_conc_combo.currentData() or 2)
        if hasattr(self, "cache_limit_combo"):
            self.config.cache_limit_mb = int(self.cache_limit_combo.currentData() or 250)
        if hasattr(self, "min_disk_combo"):
            self.config.min_free_disk_mb = int(self.min_disk_combo.currentData() or 0)
        if hasattr(self, "sw_auto_backup"):
            self.config.auto_backup_enabled = self.sw_auto_backup.isChecked()
        if hasattr(self, "backup_retention_combo"):
            self.config.backup_retention = int(self.backup_retention_combo.currentData() or 7)
        if hasattr(self, "release_channel_combo"):
            self.config.release_channel = str(self.release_channel_combo.currentData() or "stable")

        saved_ok, save_err = self.config.safe_save()
        if not saved_ok:
            ConfirmDialog.notify(
                self,
                self.palette,
                "Failed to Save Settings",
                f"Could not write configuration atomically: {save_err}",
                tone="warning",
            )
            return

        if self.config.start_at_login != old_autostart:
            ok, msg = set_autostart(self.config.start_at_login)
            self._refresh_autostart_status()
            if not ok:
                ConfirmDialog.notify(self, self.palette, "Autostart Notice", msg, tone="warning")

        self._apply_watch_state()

        if self.config.theme != old_theme:
            self._apply_theme()
        self._refresh_profile_ui()
        self._sync_settings_preset_cards()
        self._refresh_system_health()
        self._mark_views_dirty_and_refresh_active()
        if toast_text in (
            "Auto-sort updated",
            "Organization mode updated",
            "Safe mode updated",
            "Nested folder structure updated",
            "Smart PDF rename updated",
            "Duplicate policy updated",
            "OCR preference updated",
            "Ollama fallback updated",
            "Smart AI nesting updated",
            "AI smart rename updated",
            "Nested folder depth updated",
            "Folder name updated",
            "Unmatched folder updated",
            "Ignore patterns saved",
        ):
            self._start_background_scan()
        self._show_toast(toast_text)

    def _create_smart_folder(self) -> None:
        ok, res = create_latest_smart_folder(self.organizer.watch_dirs)
        if not ok:
            ConfirmDialog.notify(self, self.palette, "Smart Folder", res, tone="warning")
            return
        reveal_in_file_manager(Path(res))
        self._show_toast(f"Created Smart Folder at {Path(res).name}")

    def _prompt_installer_trash(self, max_age_days: int, notify_if_empty: bool = False) -> None:
        """Scan for old installers read-only and ALWAYS ask confirmation before moving to OS Trash."""
        candidates = self.organizer.find_old_installers(max_age_days=max_age_days)
        if not candidates:
            if notify_if_empty:
                self._show_toast(f"No installers older than {max_age_days} days found")
            return
        total_b = sum(p.stat().st_size for p in candidates if p.exists())
        sample_names = ", ".join(p.name for p in candidates[:4])
        if len(candidates) > 4:
            sample_names += f", +{len(candidates) - 4} more"
        confirmed = ConfirmDialog.ask(
            parent=self,
            palette=self.palette,
            title=f"Move {len(candidates)} old installer(s) to OS Trash?",
            message=(
                f"Files older than {max_age_days} days in Tools & Installers:\n{sample_names}\n\n"
                "DropSort never permanently deletes data — everything moves safely to OS Trash."
            ),
            confirm_text="Move to Trash",
            cancel_text="Keep installers",
            detail_pill=f"Recoverable: {format_bytes(total_b)}",
            tone="warning",
        )
        if not confirmed:
            return
        trashed, errs = self.organizer.cleanup_old_installers(max_age_days=max_age_days, paths=candidates)
        if trashed > 0:
            self._show_toast(f"Moved {trashed} installer(s) ({max_age_days}d+) to OS Trash")
        elif errs:
            ConfirmDialog.notify(self, self.palette, "Trash Notice", errs[0], tone="warning")

    def _run_auto_installer_cleanup(self) -> None:
        if self._quitting:
            return  # Deferred timers must not spawn workers during shutdown
        days = self.config.auto_clean_installers_days
        if days <= 0:
            return
        self._prompt_installer_trash(max_age_days=days, notify_if_empty=False)

    def _clean_installers_now(self) -> None:
        self._prompt_installer_trash(max_age_days=30, notify_if_empty=True)

    def _review_global_duplicates(self) -> None:
        scope = "" if self._active_folder == "All" else self._active_folder
        clusters = self.organizer.find_duplicate_clusters(source_root=scope)
        if not clusters:
            self._show_toast("No duplicates found — sorted folders are lean")
            return
        dlg = DuplicateRadarDialog(palette=self.palette, clusters=clusters, parent=self)
        if dlg.exec() != QDialog.DialogCode.Accepted:
            return
        selected = dlg.selected_records()
        if not selected:
            return
        trashed, errs = self.organizer.trash_duplicate_records(selected)
        if trashed > 0:
            self._show_toast(f"Moved {trashed} duplicate copy(s) safely to OS Trash")
            self._mark_views_dirty_and_refresh_active()
            self._refresh_system_health()
        elif errs:
            ConfirmDialog.notify(self, self.palette, "Trash Notice", errs[0], tone="warning")

    def _preview_selected_latest(self) -> None:
        rec = self.latest_list_view.target_record()
        if rec is None:
            return
        cand = Path(rec.dest_path)
        if cand.exists():
            preview_file(cand)

    def keyPressEvent(self, event) -> None:  # noqa: N802
        if (
            event.key() == Qt.Key.Key_Space
            and hasattr(self, "pages")
            and self.pages.currentIndex() == 0
        ):
            focus = QApplication.focusWidget()
            if not isinstance(focus, (QLineEdit, QPlainTextEdit, QPushButton, QComboBox, ModernDropdown)):
                self._preview_selected_latest()
                event.accept()
                return
        super().keyPressEvent(event)

    def _show_toast(
        self,
        text: str,
        undo_cb: Optional[Callable[[], None]] = None,
        action_label: str = "Undo",
        tone: str = "auto",
        duration_ms: int = 4500,
    ) -> None:
        self.toast.show_message(
            text,
            undo_cb=undo_cb,
            action_label=action_label,
            tone=tone,
            duration_ms=duration_ms,
        )

    # ------------------------------------------------------------------ Drag & Drop Sorting
    def _default_drop_root(self) -> Path:
        if self._active_folder != "All":
            p = Path(self._active_folder).expanduser()
            if p.exists():
                return p
        return self.organizer.watch_dir

    def _organize_dropped_paths(self, paths: List[Path]) -> None:
        if not paths or (self._drop_worker and self._drop_worker.isRunning()):
            return
        self.fab_btn.set_loading(True)
        if hasattr(self, "floating_folder"):
            self.floating_folder.set_agent_state(organizing=True)
        self.progress_strip.update_progress("Sorting dropped files", 0, 0, "")
        self._drop_worker = DropOrganizeWorker(
            self.organizer,
            paths=paths,
            default_root=self._default_drop_root(),
        )
        self._drop_worker.progress.connect(
            lambda c, t, fn: self.progress_strip.update_progress("Sorting dropped", c, t, fn)
        )
        self._drop_worker.stage.connect(self._on_organize_stage)
        self._drop_worker.finished_records.connect(self._on_drop_organize_finished)
        self._drop_worker.start()

    def _on_drop_organize_finished(self, records: List[MoveRecord]) -> None:
        self.fab_btn.set_loading(False)
        self.progress_strip.finish()
        who = self.config.user_name.strip()
        if records:
            undo_cb = self._undo_last_batch_direct if len(records) > 1 else self._undo_last_direct
            self._show_toast(
                f"Organized {len(records)} dropped file(s) • Latest shown first",
                undo_cb=undo_cb,
            )
            self._show_avatar_popup(
                "happy",
                f"Sorted {len(records)} dropped file(s){', ' + who if who else ''}!",
                "Dragged items organized cleanly — click Undo anytime.",
                action_label="Undo",
                action_cb=undo_cb,
            )
            self._mark_views_dirty_and_refresh_active()
            self._start_background_scan()
        else:
            self._show_toast("No sortable files found in drop")

    def dragEnterEvent(self, event) -> None:  # noqa: N802
        mime = event.mimeData()
        if mime and mime.hasUrls():
            local = [u for u in mime.urls() if u.isLocalFile()]
            if local:
                if hasattr(self, "drop_overlay"):
                    self.drop_overlay.show_over(self.rect(), count=len(local))
                event.acceptProposedAction()
                return
        super().dragEnterEvent(event)

    def dragMoveEvent(self, event) -> None:  # noqa: N802
        mime = event.mimeData()
        if mime and mime.hasUrls() and any(u.isLocalFile() for u in mime.urls()):
            event.acceptProposedAction()
            return
        super().dragMoveEvent(event)

    def dragLeaveEvent(self, event) -> None:  # noqa: N802
        if hasattr(self, "drop_overlay"):
            self.drop_overlay.hide()
        super().dragLeaveEvent(event)

    def dropEvent(self, event) -> None:  # noqa: N802
        if hasattr(self, "drop_overlay"):
            self.drop_overlay.hide()
        mime = event.mimeData()
        if mime and mime.hasUrls():
            paths = [Path(u.toLocalFile()) for u in mime.urls() if u.isLocalFile() and u.toLocalFile()]
            if paths:
                event.acceptProposedAction()
                self._organize_dropped_paths(paths)
                return
        super().dropEvent(event)

    def resizeEvent(self, event) -> None:  # noqa: N802
        super().resizeEvent(event)
        self._apply_breakpoint()
        if hasattr(self, "drop_overlay") and self.drop_overlay.isVisible():
            self.drop_overlay.setGeometry(self.rect())

    # ------------------------------------------------------------------ GitHub In-Place Updates
    def _project_root(self) -> Path:
        return Path(__file__).resolve().parents[2]

    def _check_for_updates(self, manual: bool = False) -> None:
        if self._quitting:
            return  # Deferred timers must not spawn workers during shutdown
        if self._update_apply_worker and self._update_apply_worker.isRunning():
            return
        if self._update_check_worker and self._update_check_worker.isRunning():
            if manual:
                self._show_toast("Already checking for updates...")
            return
        if manual and hasattr(self, "update_status_lbl"):
            self.update_status_lbl.setText("Checking GitHub for updates...")
        if hasattr(self, "check_updates_btn"):
            self.check_updates_btn.setEnabled(False)
        self._update_check_worker = UpdateCheckWorker(self._project_root(), manual=manual)
        self._update_check_worker.finished_check.connect(self._on_update_check_finished)
        self._update_check_worker.start()

    def _on_update_check_finished(self, manual: bool, info_obj: object) -> None:
        if hasattr(self, "check_updates_btn"):
            self.check_updates_btn.setEnabled(True)
        if info_obj is None:
            if hasattr(self, "update_status_lbl"):
                self.update_status_lbl.setText("Could not reach GitHub right now")
            if manual:
                self._show_toast("Unable to reach GitHub — check internet connection", tone="error")
            return
        info: UpdateInfo = info_obj  # type: ignore[assignment]
        if info.available:
            self._pending_update = info
            summary_title = info.title or "New version ready"
            if hasattr(self, "update_status_lbl"):
                self.update_status_lbl.setText(f"Update available ({info.short_id}): {summary_title}")
            if hasattr(self, "install_update_btn"):
                self.install_update_btn.setText(f"Update to {info.short_id}")
                self.install_update_btn.setEnabled(True)
                self.install_update_btn.setVisible(True)
            if hasattr(self, "tray_install_upd_act"):
                self.tray_install_upd_act.setText(f"Install Update ({info.short_id})")
                self.tray_install_upd_act.setVisible(True)
            if manual or info.remote_id != self.config.last_notified_update:
                self.config.last_notified_update = info.remote_id
                self.config.save()
                if not self.config.show_popup_widget and not manual:
                    self._pin_update_banner()
                if not manual:
                    self._show_toast(
                        f"DropSort {info.short_id} available: {summary_title}",
                        undo_cb=lambda: self._apply_pending_update(),
                        action_label="Update now",
                        tone="info",
                        duration_ms=15000,
                    )
                self._show_avatar_popup(
                    "happy",
                    f"DropSort update ready ({info.short_id})",
                    info.summary or summary_title,
                    action_label="Update now",
                    action_cb=lambda: self._apply_pending_update(),
                    force=True,
                    stage_badge="UPDATE",
                    persistent=True,
                    secondary_label="Later",
                    secondary_cb=self._pin_update_banner,
                )
                if manual and self.isVisible():
                    install_now = ConfirmDialog.ask(
                        parent=self,
                        palette=self.palette,
                        title=f"Update Available ({info.short_id})",
                        message=(
                            f"{info.summary or summary_title}\n\n"
                            "Choose Update now to install in-place and restart, or Later to pin a "
                            "yellow reminder bar at the top of DropSort."
                        ),
                        confirm_text="Update now",
                        cancel_text="Later",
                        detail_pill=f"Version {info.short_id}",
                        tone="info",
                    )
                    self.popup_widget.dismiss()
                    if install_now:
                        self._apply_pending_update()
                    else:
                        self._pin_update_banner()
            elif not manual:
                self._pin_update_banner()
        else:
            self._pending_update = None
            rev = info.short_id or __version__
            if hasattr(self, "update_status_lbl"):
                self.update_status_lbl.setText(f"Up to date ({rev})")
            if hasattr(self, "install_update_btn"):
                self.install_update_btn.setVisible(False)
            if hasattr(self, "tray_install_upd_act"):
                self.tray_install_upd_act.setVisible(False)
            if hasattr(self, "update_banner"):
                self.update_banner.hide()
            if manual:
                self._show_toast(f"DropSort is up to date ({rev})")

    def _pin_update_banner(self) -> None:
        if not self._pending_update or not self._pending_update.available:
            return
        if hasattr(self, "update_banner"):
            self.update_banner.show_update(
                self._pending_update.short_id,
                self._pending_update.summary or self._pending_update.title,
            )

    def _apply_pending_update(self) -> None:
        if not self._pending_update or not self._pending_update.available:
            self._check_for_updates(manual=True)
            return
        if self._update_apply_worker and self._update_apply_worker.isRunning():
            return
        if hasattr(self, "install_update_btn"):
            self.install_update_btn.setEnabled(False)
        if hasattr(self, "check_updates_btn"):
            self.check_updates_btn.setEnabled(False)
        if hasattr(self, "update_banner") and self.update_banner.isVisible():
            self.update_banner.set_updating(f"Updating to {self._pending_update.short_id}...")
        if hasattr(self, "update_status_lbl"):
            self.update_status_lbl.setText(f"Updating to {self._pending_update.short_id}...")
        self._show_toast(f"Installing DropSort update {self._pending_update.short_id}...")
        self._update_apply_worker = UpdateApplyWorker(self._project_root(), self._pending_update)
        self._update_apply_worker.progress_msg.connect(self._on_update_apply_progress)
        self._update_apply_worker.finished_apply.connect(self._on_update_apply_finished)
        self._update_apply_worker.start()

    def _on_update_apply_progress(self, msg: str) -> None:
        if hasattr(self, "update_status_lbl"):
            self.update_status_lbl.setText(msg)
        if hasattr(self, "update_banner") and self.update_banner.isVisible():
            self.update_banner.set_updating(msg)

    def _on_update_apply_finished(self, ok: bool, msg: str) -> None:
        if hasattr(self, "check_updates_btn"):
            self.check_updates_btn.setEnabled(True)
        if ok:
            self._pending_update = None
            if hasattr(self, "install_update_btn"):
                self.install_update_btn.setVisible(False)
            if hasattr(self, "tray_install_upd_act"):
                self.tray_install_upd_act.setVisible(False)
            if hasattr(self, "update_banner"):
                self.update_banner.hide()
            if hasattr(self, "update_status_lbl"):
                self.update_status_lbl.setText(msg)
            self._relaunch_on_quit = True
            self._show_avatar_popup(
                "happy",
                "Update installed — restarting",
                msg,
                force=True,
                stage_badge="UPDATED",
            )
            QTimer.singleShot(900, self._quit_app)
        else:
            if hasattr(self, "install_update_btn"):
                self.install_update_btn.setEnabled(True)
            if hasattr(self, "update_banner") and self._pending_update:
                self.update_banner.show_update(
                    self._pending_update.short_id,
                    f"Update failed: {msg}",
                )
            if hasattr(self, "update_status_lbl"):
                self.update_status_lbl.setText(f"Update failed: {msg}")
            ConfirmDialog.notify(self, self.palette, "Update Failed", msg, tone="warning")
