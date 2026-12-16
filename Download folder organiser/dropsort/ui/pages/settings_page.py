"""Searchable 12-section Settings & Personalization page for DropSort (Module 06)."""

from __future__ import annotations

from typing import TYPE_CHECKING, Dict, List, Tuple

from PySide6.QtCore import QSize, Qt
from PySide6.QtWidgets import (
    QFrame,
    QHBoxLayout,
    QLabel,
    QLineEdit,
    QPushButton,
    QScrollArea,
    QStackedWidget,
    QVBoxLayout,
    QWidget,
)

from dropsort import __app_name__, __version__
from dropsort.extension_registry import get_extension_registry
from dropsort.ui.avatars import AVATAR_SPECS, render_cartoon_avatar_icon
from dropsort.ui.shortcuts import SHORTCUT_DESCRIPTIONS, shortcut_label, shortcuts_summary
from dropsort.ui.widgets import HintBadgeButton, MaterialSwitch, SettingRow

if TYPE_CHECKING:
    from dropsort.ui.main_window import DropSortMainWindow


SETTINGS_SECTION_SPECS: List[Tuple[str, str, str]] = [
    ("general", "General", "startup tray window background launch watch"),
    ("appearance", "Profile & Appearance", "theme dark light system font scale density avatar name coffee"),
    ("folders", "Watched Folders", "folders paths downloads desktop documents safe mode smart folder"),
    ("organization", "Organization", "mode duplicates rename nested depth extensions custom rules ignore"),
    ("ai_ocr", "AI & OCR", "ollama llama model tesseract ocr scan local endpoint language pages"),
    ("notifications", "Notifications", "popup toast alert quiet hours dnd silent sound group"),
    ("privacy", "Privacy & Safety", "local only remote index purge redact paths protection retention trash"),
    ("performance", "Performance & Storage", "cpu memory workers threads cache disk space guard stability compact"),
    ("backup", "Backup & Recovery", "backup restore snapshot zip reset factory checkpoint import export"),
    ("shortcuts", "Keyboard Shortcuts", "keybinding hotkey cmd ctrl undo find organize preview"),
    ("health", "System Health", "diagnostics status logs export health watcher sqlite disk ocr"),
    ("about", "About & Updates", "version github release channel beta stable updates license"),
]


def _build_section_scroll(rows: List[SettingRow], extra_widgets: List[QWidget] | None = None) -> QWidget:
    scroll = QScrollArea()
    scroll.setWidgetResizable(True)
    scroll.setHorizontalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOff)
    body = QWidget()
    body.setObjectName("ScrollContainer")
    lay = QVBoxLayout(body)
    lay.setContentsMargins(0, 2, 8, 16)
    lay.setSpacing(12)

    if rows:
        for i, row in enumerate(rows):
            row.setProperty("is_last", i == len(rows) - 1)
        sheet = QFrame()
        sheet.setObjectName("SurfaceSheet")
        s_lay = QVBoxLayout(sheet)
        s_lay.setContentsMargins(0, 0, 0, 0)
        s_lay.setSpacing(0)
        for row in rows:
            s_lay.addWidget(row)
        lay.addWidget(sheet)

    for w in extra_widgets or []:
        lay.addWidget(w)

    lay.addStretch()
    scroll.setWidget(body)
    return scroll


def build_settings_page(win: DropSortMainWindow) -> QWidget:
    """Build the searchable 12-section Settings hub while preserving all legacy attributes."""
    page = QWidget()
    outer = QVBoxLayout(page)
    outer.setContentsMargins(0, 0, 0, 0)
    outer.setSpacing(10)

    # Top search & contextual utilities bar
    top_bar = QFrame()
    top_bar.setObjectName("SurfaceSheet")
    tb_lay = QHBoxLayout(top_bar)
    tb_lay.setContentsMargins(14, 10, 14, 10)
    tb_lay.setSpacing(10)

    win.settings_search_input = QLineEdit()
    win.settings_search_input.setPlaceholderText("Search settings, AI, OCR, quiet hours, backups, shortcuts…")
    win.settings_search_input.setClearButtonEnabled(True)
    win.settings_search_input.textChanged.connect(win._filter_settings_search)
    tb_lay.addWidget(win.settings_search_input, stretch=1)

    win.settings_search_count_lbl = QLabel("12 sections")
    win.settings_search_count_lbl.setObjectName("SettingDesc")
    tb_lay.addWidget(win.settings_search_count_lbl)

    reset_sec_btn = QPushButton("Reset section")
    reset_sec_btn.setObjectName("OutlinedBtn")
    reset_sec_btn.setCursor(Qt.CursorShape.PointingHandCursor)
    reset_sec_btn.clicked.connect(win._reset_active_settings_section)
    tb_lay.addWidget(reset_sec_btn)
    outer.addWidget(top_bar)

    # Main split: Vertical Section List (left) + Active Section Stack (right)
    split = QHBoxLayout()
    split.setContentsMargins(0, 0, 0, 0)
    split.setSpacing(14)

    nav_panel = QFrame()
    nav_panel.setObjectName("SurfaceSheet")
    nav_panel.setFixedWidth(214)
    win.settings_nav_panel = nav_panel
    nav_panel_lay = QVBoxLayout(nav_panel)
    nav_panel_lay.setContentsMargins(0, 0, 0, 0)
    # The section list scrolls on short windows instead of squashing its buttons
    nav_scroll = QScrollArea()
    nav_scroll.setObjectName("SettingsNavScroll")
    nav_scroll.setWidgetResizable(True)
    nav_scroll.setFrameShape(QFrame.Shape.NoFrame)
    nav_scroll.setHorizontalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOff)
    nav_scroll.setStyleSheet(
        "QScrollArea#SettingsNavScroll, QScrollArea#SettingsNavScroll > QWidget > QWidget "
        "{ background: transparent; border: none; }"
        "QScrollArea#SettingsNavScroll QScrollBar:vertical { width: 6px; background: transparent; margin: 2px; }"
        "QScrollArea#SettingsNavScroll QScrollBar::handle:vertical { background: rgba(128,128,128,0.35);"
        " border-radius: 3px; min-height: 24px; }"
        "QScrollArea#SettingsNavScroll QScrollBar::add-line, QScrollArea#SettingsNavScroll QScrollBar::sub-line"
        " { height: 0px; }"
    )
    nav_body = QWidget()
    nav_scroll.setWidget(nav_body)
    nav_panel_lay.addWidget(nav_scroll)
    nav_lay = QVBoxLayout(nav_body)
    nav_lay.setContentsMargins(8, 10, 8, 10)
    nav_lay.setSpacing(4)

    win.settings_nav_buttons = []
    win.settings_stack = QStackedWidget()
    win._settings_section_rows: Dict[int, List[Tuple[SettingRow, str]]] = {}

    for idx, (_key, title, _kw) in enumerate(SETTINGS_SECTION_SPECS):
        btn = QPushButton(title.replace("&", "&&"))  # "&" is a mnemonic marker in Qt
        btn.setObjectName("SubTabBtn")
        btn.setToolTip(title)
        btn.setCursor(Qt.CursorShape.PointingHandCursor)
        btn.setStyleSheet("text-align: left; padding: 8px 12px;")
        btn.clicked.connect(lambda _c=False, i=idx: win._switch_settings_section(i))
        nav_lay.addWidget(btn)
        win.settings_nav_buttons.append(btn)
    nav_lay.addStretch()
    split.addWidget(nav_panel)

    def _add_row(sec_idx: int, rows_list: List[SettingRow], title: str, desc: str, ctrl: QWidget, keywords: str = "", is_last: bool = False) -> SettingRow:
        row = SettingRow(title, desc, ctrl, win.palette, is_last=is_last)
        win._setting_rows.append(row)
        rows_list.append(row)
        searchable = f"{title} {desc} {keywords} {SETTINGS_SECTION_SPECS[sec_idx][1]} {SETTINGS_SECTION_SPECS[sec_idx][2]}".lower()
        win._settings_section_rows.setdefault(sec_idx, []).append((row, searchable))
        return row

    # =========================================================================
    # 0. GENERAL
    # =========================================================================
    sec0_rows: List[SettingRow] = []
    win.sw_auto_watch = MaterialSwitch(win.config.auto_watch, win.palette)
    _add_row(0, sec0_rows, "Auto-sort in background", "Watch for new files and organize them automatically.", win.sw_auto_watch, "watcher background monitor")

    win.sw_startup_org = MaterialSwitch(win.config.organize_on_startup, win.palette)
    _add_row(0, sec0_rows, "Organize on launch", "Automatically sort pending files when DropSort opens.", win.sw_startup_org, "launch startup")

    autostart_ctrl = QWidget()
    autostart_h = QHBoxLayout(autostart_ctrl)
    autostart_h.setContentsMargins(0, 0, 0, 0)
    autostart_h.setSpacing(10)
    win.autostart_status_lbl = QLabel("")
    win.autostart_status_lbl.setObjectName("SettingDesc")
    win.autostart_status_lbl.setAlignment(Qt.AlignmentFlag.AlignRight | Qt.AlignmentFlag.AlignVCenter)
    win.autostart_repair_btn = QPushButton("Repair")
    win.autostart_repair_btn.setObjectName("OutlinedBtn")
    win.autostart_repair_btn.setCursor(Qt.CursorShape.PointingHandCursor)
    win.autostart_repair_btn.setVisible(False)
    win.autostart_repair_btn.clicked.connect(win._repair_autostart)
    win.sw_autostart = MaterialSwitch(win.config.start_at_login, win.palette)
    autostart_h.addWidget(win.autostart_status_lbl)
    autostart_h.addWidget(win.autostart_repair_btn)
    autostart_h.addWidget(win.sw_autostart)
    _add_row(0, sec0_rows, "Start at OS login", "Launch silently in your menu bar / tray when your computer starts.", autostart_ctrl, "autostart login boot")

    win.sw_launch_tray = MaterialSwitch(getattr(win.config, "launch_in_tray", False), win.palette)
    _add_row(0, sec0_rows, "Launch minimized in tray", "Open silently in the menu bar / system tray without popping up a window.", win.sw_launch_tray, "tray hidden silent launch")

    win.sw_minimize_tray = MaterialSwitch(getattr(win.config, "minimize_to_tray", True), win.palette)
    _add_row(0, sec0_rows, "Keep running in tray on close", "Hide window to menu bar / tray instead of quitting when closing.", win.sw_minimize_tray, "close tray minimize")

    win.sw_remember_geometry = MaterialSwitch(getattr(win.config, "remember_window_geometry", True), win.palette)
    _add_row(0, sec0_rows, "Remember window size", "Restore your preferred DropSort window dimensions between launches.", win.sw_remember_geometry, "window size geometry")

    win.default_page_combo = win._make_combo()
    win.default_page_combo.setFixedWidth(220)
    for pidx, plabel in ((0, "Home"), (1, "Review & Organize"), (2, "History"), (3, "Analytics"), (4, "Rules"), (5, "Settings")):
        win.default_page_combo.addItem(plabel, pidx)
    dp_idx = win.default_page_combo.findData(int(getattr(win.config, "default_opening_page", 0)))
    if dp_idx >= 0:
        win.default_page_combo.setCurrentIndex(dp_idx)
    _add_row(0, sec0_rows, "Default opening page", "Choose which workspace view opens first when DropSort launches.", win.default_page_combo, "start page view tab", is_last=True)

    win._switches.extend([win.sw_auto_watch, win.sw_startup_org, win.sw_autostart, win.sw_launch_tray, win.sw_minimize_tray, win.sw_remember_geometry])
    win.settings_stack.addWidget(_build_section_scroll(sec0_rows))

    # =========================================================================
    # 1. PROFILE & APPEARANCE
    # =========================================================================
    sec1_rows: List[SettingRow] = []
    win.user_name_input = QLineEdit(win.config.user_name)
    win.user_name_input.setFixedSize(232, 32)
    win.user_name_input.setPlaceholderText("Your name")
    _add_row(1, sec1_rows, "Display name", "Shown in your workspace sidebar and personalized greetings.", win.user_name_input, "profile name user")

    av_ctrl = QWidget()
    av_h = QHBoxLayout(av_ctrl)
    av_h.setContentsMargins(0, 0, 0, 0)
    av_h.setSpacing(6)
    win._settings_avatar_btns = {}
    for aid, label, _bg in AVATAR_SPECS:
        abtn = QPushButton()
        abtn.setFixedSize(34, 34)
        abtn.setIconSize(QSize(26, 26))
        abtn.setIcon(render_cartoon_avatar_icon(aid, size=26))
        abtn.setToolTip(label)
        abtn.setCursor(Qt.CursorShape.PointingHandCursor)
        abtn.clicked.connect(lambda _c=False, a=aid: win._set_profile_avatar(a))
        win._settings_avatar_btns[aid] = abtn
        av_h.addWidget(abtn)
    _add_row(1, sec1_rows, "Cartoon avatar", "Pick an illustrated avatar for your DropSort profile.", av_ctrl, "avatar icon portrait")

    win.theme_combo = win._make_combo()
    win.theme_combo.setFixedWidth(232)
    win.theme_combo.addItem("Light (Apple Bright)", "light")
    win.theme_combo.addItem("Dark (Obsidian)", "dark")
    win.theme_combo.addItem("System (Match OS)", "system")
    t_idx = win.theme_combo.findData(win.config.theme)
    if t_idx >= 0:
        win.theme_combo.setCurrentIndex(t_idx)
    _add_row(1, sec1_rows, "Appearance", "Adapts cleanly to macOS, Windows 11, and Linux.", win.theme_combo, "dark light system theme")

    win.text_scale_combo = win._make_combo()
    win.text_scale_combo.setFixedWidth(200)
    for pct, lbl in ((90, "Compact (90%)"), (100, "Standard (100%)"), (110, "Large (110%)"), (120, "Extra Large (120%)")):
        win.text_scale_combo.addItem(lbl, pct)
    ts_idx = win.text_scale_combo.findData(int(getattr(win.config, "text_scale_pct", 100)))
    if ts_idx >= 0:
        win.text_scale_combo.setCurrentIndex(ts_idx)
    _add_row(1, sec1_rows, "Text size", "Text already adapts to your screen; fine-tune it here. Applies instantly.", win.text_scale_combo, "font size zoom accessibility")

    win.density_combo = win._make_combo()
    win.density_combo.setFixedWidth(200)
    win.density_combo.addItem("Comfortable", "comfortable")
    win.density_combo.addItem("Compact", "compact")
    dn_idx = win.density_combo.findData(getattr(win.config, "display_density", "comfortable"))
    if dn_idx >= 0:
        win.density_combo.setCurrentIndex(dn_idx)
    _add_row(1, sec1_rows, "Display density", "Balance whitespace or compact list rows.", win.density_combo, "spacing padding density")

    win.sw_reduce_animations = MaterialSwitch(getattr(win.config, "reduce_animations", False), win.palette)
    _add_row(1, sec1_rows, "Reduce motion & transitions", "Disable page glide animations for instant focus switches.", win.sw_reduce_animations, "motion accessibility animation")

    coffee_ctrl = QWidget()
    coffee_h = QHBoxLayout(coffee_ctrl)
    coffee_h.setContentsMargins(0, 0, 0, 0)
    coffee_h.setSpacing(8)
    win.settings_coffee_lbl = QLabel(f"{max(0, int(win.config.coffee_count))} brewed today")
    win.settings_coffee_lbl.setObjectName("SettingDesc")
    win.coffee_url_input = QLineEdit(win.config.coffee_url)
    win.coffee_url_input.setFixedSize(164, 32)
    win.coffee_url_input.setPlaceholderText("Sponsor URL (optional)")
    coffee_open_btn = QPushButton("Open studio")
    coffee_open_btn.setObjectName("OutlinedBtn")
    coffee_open_btn.setCursor(Qt.CursorShape.PointingHandCursor)
    coffee_open_btn.clicked.connect(win._open_coffee_studio)
    coffee_h.addWidget(win.settings_coffee_lbl)
    coffee_h.addWidget(win.coffee_url_input)
    coffee_h.addWidget(coffee_open_btn)
    _add_row(1, sec1_rows, "Support DropSort", "Gift a coffee, watch the studio diorama break, and track today's coffees (resets daily).", coffee_ctrl, "sponsor coffee studio", is_last=True)

    win._switches.append(win.sw_reduce_animations)
    win.settings_stack.addWidget(_build_section_scroll(sec1_rows))

    # =========================================================================
    # 2. WATCHED FOLDERS
    # =========================================================================
    sec2_rows: List[SettingRow] = []
    dir_ctrl = QWidget()
    dir_h = QHBoxLayout(dir_ctrl)
    dir_h.setContentsMargins(0, 0, 0, 0)
    dir_h.setSpacing(10)
    win.watch_dirs_summary = QLabel(win._format_watch_dirs_summary())
    win.watch_dirs_summary.setAlignment(Qt.AlignmentFlag.AlignRight | Qt.AlignmentFlag.AlignVCenter)
    choose_dirs_btn = QPushButton("Choose folders")
    choose_dirs_btn.setObjectName("OutlinedBtn")
    choose_dirs_btn.setCursor(Qt.CursorShape.PointingHandCursor)
    choose_dirs_btn.clicked.connect(win._reopen_folder_picker)
    dir_h.addWidget(win.watch_dirs_summary)
    dir_h.addWidget(choose_dirs_btn)
    _add_row(2, sec2_rows, "Watched folders", "DropSort monitors and organizes all selected folders.", dir_ctrl, "downloads desktop directories")

    win.sw_safe_mode = MaterialSwitch(win.config.safe_desktop_documents_mode, win.palette)
    _add_row(2, sec2_rows, "Safe mode for Desktop & Documents", "Leave personal notes and code untouched on Desktop & Documents while sorting media, PDFs, and installers.", win.sw_safe_mode, "safe protect desktop documents")

    smart_btn = QPushButton("Create Smart Folder")
    smart_btn.setObjectName("OutlinedBtn")
    smart_btn.setCursor(Qt.CursorShape.PointingHandCursor)
    smart_btn.clicked.connect(win._create_smart_folder)
    _add_row(2, sec2_rows, "Latest Smart Folder", "Create a native Finder / Explorer view showing recently sorted files newest first.", smart_btn, "finder explorer smart folder", is_last=True)

    win._switches.append(win.sw_safe_mode)
    win.settings_stack.addWidget(_build_section_scroll(sec2_rows))

    # =========================================================================
    # 3. ORGANIZATION
    # =========================================================================
    sec3_rows: List[SettingRow] = []
    win.org_mode_combo = win._make_combo()
    win.org_mode_combo.setFixedWidth(232)
    win.org_mode_combo.addItem("Smart Review (Recommended)", "smart_review")
    win.org_mode_combo.addItem("Fully Automatic", "automatic")
    win.org_mode_combo.addItem("Manual Approval", "manual")
    om_idx = win.org_mode_combo.findData(getattr(win.config, "organization_mode", "smart_review"))
    if om_idx >= 0:
        win.org_mode_combo.setCurrentIndex(om_idx)
    _add_row(3, sec3_rows, "Organization mode", "Choose whether files sort automatically, pause uncertain ones for review, or require approval.", win.org_mode_combo, "smart review automatic manual")

    win.sw_nested_category_folders = MaterialSwitch(win.config.nested_category_folders, win.palette)
    _add_row(3, sec3_rows, "Nested category subfolders", "Create organized Category / Subcategory folders (e.g. Documents/Excel spreadsheets, Images/Camera RAW images).", win.sw_nested_category_folders, "subfolders taxonomy nested")

    win.dup_combo = win._make_combo()
    win.dup_combo.setFixedWidth(232)
    win.dup_combo.addItem("Rename safely (file (2).ext)", "rename")
    win.dup_combo.addItem("Skip exact SHA-256 duplicates", "skip_exact")
    idx = win.dup_combo.findData(win.config.duplicate_policy)
    if idx >= 0:
        win.dup_combo.setCurrentIndex(idx)
    _add_row(3, sec3_rows, "Duplicate files", "Choose how matching filenames in destination folders are handled.", win.dup_combo, "duplicate collision sha256")

    win.sw_smart_rename = MaterialSwitch(win.config.smart_pdf_rename, win.palette)
    _add_row(3, sec3_rows, "Smart PDF filename cleanup", "Rename generic downloads like 'document(1).pdf' using the PDF title when available.", win.sw_smart_rename, "rename pdf title")

    win.confirm_thresh_combo = win._make_combo()
    win.confirm_thresh_combo.setFixedWidth(232)
    for val, lbl in ((1, "Always ask before organizing"), (10, "Ask for 10+ files"), (15, "Ask for 15+ files"), (25, "Ask for 25+ files"), (50, "Ask for 50+ files")):
        win.confirm_thresh_combo.addItem(lbl, val)
    ct_idx = win.confirm_thresh_combo.findData(win.config.confirm_large_batch_threshold)
    if ct_idx >= 0:
        win.confirm_thresh_combo.setCurrentIndex(ct_idx)
    _add_row(3, sec3_rows, "Batch confirmation threshold", "Ask confirmation before organizing batches above this size.", win.confirm_thresh_combo, "confirm prompt batch")

    win.confirm_large_file_combo = win._make_combo()
    win.confirm_large_file_combo.setFixedWidth(232)
    for mb, lbl in ((0, "Never ask for single large files"), (250, "Ask for files ≥ 250 MB"), (500, "Ask for files ≥ 500 MB"), (1024, "Ask for files ≥ 1 GB"), (2048, "Ask for files ≥ 2 GB")):
        win.confirm_large_file_combo.addItem(lbl, mb)
    lf_idx = win.confirm_large_file_combo.findData(int(getattr(win.config, "confirm_large_file_mb", 1024)))
    if lf_idx >= 0:
        win.confirm_large_file_combo.setCurrentIndex(lf_idx)
    _add_row(3, sec3_rows, "Large file confirmation", "Prompt before moving huge single installers, ISOs, or video archives.", win.confirm_large_file_combo, "large file iso gigabyte size")

    win.screenshots_dir_input = QLineEdit(win.config.screenshots_folder)
    win.screenshots_dir_input.setFixedSize(210, 32)
    _add_row(3, sec3_rows, "Screenshots folder name", "Destination folder created for detected screen captures.", win.screenshots_dir_input, "screenshots destination")

    win.pdfs_dir_input = QLineEdit(win.config.pdfs_folder)
    win.pdfs_dir_input.setFixedSize(210, 32)
    _add_row(3, sec3_rows, "PDFs folder name", "Root folder holding content-sorted PDF subfolders.", win.pdfs_dir_input, "pdfs destination")

    win.other_dir_input = QLineEdit(win.config.other_folder)
    win.other_dir_input.setFixedSize(210, 32)
    win.other_dir_input.setPlaceholderText("Leave empty to keep in root")
    _add_row(3, sec3_rows, "Unmatched files folder", "Optional folder for unrecognized extensions (blank leaves them untouched).", win.other_dir_input, "unmatched other")

    win.ignore_patterns_input = QLineEdit(", ".join(win.config.ignore_filenames))
    win.ignore_patterns_input.setFixedSize(232, 32)
    win.ignore_patterns_input.setPlaceholderText("e.g. *.tmp, *draft*")
    _add_row(3, sec3_rows, "Ignore filename patterns", "Comma-separated filenames or wildcards skipped across all folders.", win.ignore_patterns_input, "ignore exclude wildcard")

    ign_ctrl = QWidget()
    ign_h = QHBoxLayout(ign_ctrl)
    ign_h.setContentsMargins(0, 0, 0, 0)
    ign_h.setSpacing(10)
    win.ignored_lbl = QLabel(f"{len(win.config.ignore_filenames)} ignored")
    win.ignored_lbl.setAlignment(Qt.AlignmentFlag.AlignRight | Qt.AlignmentFlag.AlignVCenter)
    clear_ign_btn = QPushButton("Clear")
    clear_ign_btn.setObjectName("OutlinedBtn")
    clear_ign_btn.setCursor(Qt.CursorShape.PointingHandCursor)
    clear_ign_btn.clicked.connect(win._clear_ignored_files)
    ign_h.addWidget(win.ignored_lbl)
    ign_h.addWidget(clear_ign_btn)
    _add_row(3, sec3_rows, "Ignored files list", "Files ignored from Preview are skipped during sorting.", ign_ctrl, "clear ignored")

    reg = get_extension_registry()
    pro_enabled = any(win.config.is_category_enabled(cid) for cid in reg.professional_category_ids)
    win.sw_pro_categories = MaterialSwitch(pro_enabled, win.palette)
    _add_row(3, sec3_rows, f"Professional categories ({len(reg.extensions)} formats • 8 families)", "Enable Databases, Finance & Tax, CAD, 3D Models, GIS, VM Disks, Scientific & Backups.", win.sw_pro_categories, "extension database formats")

    cust_ctrl = QWidget()
    cust_h = QHBoxLayout(cust_ctrl)
    cust_h.setContentsMargins(0, 0, 0, 0)
    cust_h.setSpacing(8)
    win.custom_ext_input = QLineEdit()
    win.custom_ext_input.setFixedSize(112, 32)
    win.custom_ext_input.setPlaceholderText(".example")
    win.custom_ext_cat_combo = win._make_combo("Choose category")
    win.custom_ext_cat_combo.setFixedWidth(200)
    for cat in reg.categories:
        win.custom_ext_cat_combo.addItem(cat.name, cat.id)
    add_ext_btn = QPushButton("Add")
    add_ext_btn.setObjectName("OutlinedBtn")
    add_ext_btn.setCursor(Qt.CursorShape.PointingHandCursor)
    add_ext_btn.clicked.connect(win._add_custom_extension_rule)
    cust_h.addWidget(win.custom_ext_input)
    cust_h.addWidget(win.custom_ext_cat_combo)
    cust_h.addWidget(add_ext_btn)
    _add_row(3, sec3_rows, "Custom extension mapping", "Add an extension to any category without code changes (conflicts rejected safely).", cust_ctrl, "custom extension", is_last=True)

    win._switches.extend([win.sw_nested_category_folders, win.sw_smart_rename, win.sw_pro_categories])
    win.settings_stack.addWidget(_build_section_scroll(sec3_rows))

    # =========================================================================
    # 4. AI & OCR
    # =========================================================================
    ai_status_sheet = QFrame()
    ai_status_sheet.setObjectName("SurfaceSheet")
    ass_lay = QHBoxLayout(ai_status_sheet)
    ass_lay.setContentsMargins(16, 12, 16, 12)
    ass_lay.setSpacing(10)
    win.ai_ocr_live_status_lbl = QLabel("Checking Ollama & Tesseract readiness…")
    win.ai_ocr_live_status_lbl.setWordWrap(True)
    win.ai_ocr_live_status_lbl.setObjectName("SettingDesc")
    ai_hint_btn = HintBadgeButton(
        "Local AI & Privacy",
        "Requested vs Available: Ollama & OCR run strictly on this machine unless explicitly authorized.",
        win.palette,
    )
    win._hint_badges.append(ai_hint_btn)
    ass_lay.addWidget(ai_hint_btn)
    ass_lay.addWidget(win.ai_ocr_live_status_lbl, stretch=1)
    ai_probe_btn = QPushButton("Refresh Status")
    ai_probe_btn.setObjectName("OutlinedBtn")
    ai_probe_btn.clicked.connect(win._refresh_ai_ocr_readiness)
    ass_lay.addWidget(ai_probe_btn)

    sec4_rows: List[SettingRow] = []
    win.sw_ocr = MaterialSwitch(win.config.use_ocr_fallback, win.palette)
    _add_row(4, sec4_rows, "OCR for scanned PDFs", "Use open-source Tesseract OCR when a PDF has no embedded text.", win.sw_ocr, "tesseract scanned pdf ocr")

    ocr_cfg_ctrl = QWidget()
    oc_h = QHBoxLayout(ocr_cfg_ctrl)
    oc_h.setContentsMargins(0, 0, 0, 0)
    oc_h.setSpacing(8)
    win.ocr_lang_input = QLineEdit(getattr(win.config, "ocr_languages", "eng"))
    win.ocr_lang_input.setFixedSize(110, 32)
    win.ocr_lang_input.setPlaceholderText("eng")
    win.ocr_page_limit_combo = win._make_combo()
    win.ocr_page_limit_combo.setFixedWidth(135)
    for pg in (2, 5, 10, 20):
        win.ocr_page_limit_combo.addItem(f"Up to {pg} pages", pg)
    op_idx = win.ocr_page_limit_combo.findData(int(getattr(win.config, "ocr_page_limit", 10)))
    if op_idx >= 0:
        win.ocr_page_limit_combo.setCurrentIndex(op_idx)
    oc_h.addWidget(win.ocr_lang_input)
    oc_h.addWidget(win.ocr_page_limit_combo)
    _add_row(4, sec4_rows, "OCR language & page cap", "Tesseract language codes (e.g. eng, eng+deu) and max PDF pages per scan.", ocr_cfg_ctrl, "language pack pages")

    win.sw_ollama = MaterialSwitch(win.config.use_ollama_fallback, win.palette)
    _add_row(4, sec4_rows, "Local Ollama AI fallback", "Use an offline Ollama model when keyword rules are uncertain.", win.sw_ollama, "ollama ai fallback")

    win.sw_ai_nesting = MaterialSwitch(win.config.ai_smart_nesting, win.palette)
    _add_row(4, sec4_rows, "Smart AI nested sorting", "Use local Ollama AI to route PDFs, docs, archives & OCR screenshots into multi-level nested folders.", win.sw_ai_nesting, "ai nesting")

    win.ai_depth_combo = win._make_combo()
    win.ai_depth_combo.setFixedWidth(232)
    win.ai_depth_combo.addItem("2 levels (Category / Topic)", 2)
    win.ai_depth_combo.addItem("3 levels (Category / Topic / Subtopic)", 3)
    win.ai_depth_combo.addItem("4 levels (Category / Topic / Subtopic / Year)", 4)
    d_idx = win.ai_depth_combo.findData(win.config.ai_max_depth)
    if d_idx >= 0:
        win.ai_depth_combo.setCurrentIndex(d_idx)
    _add_row(4, sec4_rows, "Nested folder depth", "Maximum subfolder depth local AI can create or reuse.", win.ai_depth_combo, "depth levels")

    win.sw_ai_rename = MaterialSwitch(win.config.ai_smart_rename, win.palette)
    _add_row(4, sec4_rows, "AI smart filename cleanup", "Let local Ollama propose readable, dated filenames for messy downloads.", win.sw_ai_rename, "ai rename")

    ol_ctrl = QWidget()
    ol_h = QHBoxLayout(ol_ctrl)
    ol_h.setContentsMargins(0, 0, 0, 0)
    ol_h.setSpacing(8)
    win.ollama_url_input = QLineEdit(win.config.ollama_url)
    win.ollama_url_input.setFixedSize(176, 32)
    win.ollama_model_input = QLineEdit(win.config.ollama_model)
    win.ollama_model_input.setFixedSize(104, 32)
    test_ol_btn = QPushButton("Test")
    test_ol_btn.setObjectName("OutlinedBtn")
    test_ol_btn.setCursor(Qt.CursorShape.PointingHandCursor)
    test_ol_btn.clicked.connect(win._test_ollama)
    ol_h.addWidget(win.ollama_url_input)
    ol_h.addWidget(win.ollama_model_input)
    ol_h.addWidget(test_ol_btn)
    _add_row(4, sec4_rows, "Ollama endpoint & model", "Local server URL and model name (e.g. llama3.2).", ol_ctrl, "ollama url model test")

    ai_reorg_btn = QPushButton("Reorganize folder…")
    ai_reorg_btn.setObjectName("OutlinedBtn")
    ai_reorg_btn.setCursor(Qt.CursorShape.PointingHandCursor)
    ai_reorg_btn.clicked.connect(win._ai_reorganize_folder_dialog)
    _add_row(4, sec4_rows, "AI folder reorganizer", "Analyze a cluttered folder with local Ollama and preview a clean nested folder plan.", ai_reorg_btn, "reorganize folder", is_last=True)

    win._switches.extend([win.sw_ocr, win.sw_ollama, win.sw_ai_nesting, win.sw_ai_rename])
    win.settings_stack.addWidget(_build_section_scroll(sec4_rows, [ai_status_sheet]))

    # =========================================================================
    # 5. NOTIFICATIONS
    # =========================================================================
    sec5_rows: List[SettingRow] = []
    pop_ctrl = QWidget()
    pop_h = QHBoxLayout(pop_ctrl)
    pop_h.setContentsMargins(0, 0, 0, 0)
    pop_h.setSpacing(8)
    test_happy_btn = QPushButton("Test Happy")
    test_happy_btn.setObjectName("OutlinedBtn")
    test_happy_btn.setCursor(Qt.CursorShape.PointingHandCursor)
    test_happy_btn.clicked.connect(
        lambda: win._show_avatar_popup(
            "happy",
            f"All sorted{', ' + win.config.user_name.strip() if win.config.user_name.strip() else ''}!",
            "Moved 3 new downloads into Screenshots, PDFs/Invoices, and Images.",
            action_label="Undo",
            action_cb=lambda: win._show_toast("Preview action: Undo clicked"),
            force=True,
        )
    )
    test_sad_btn = QPushButton("Test Sad")
    test_sad_btn.setObjectName("OutlinedBtn")
    test_sad_btn.setCursor(Qt.CursorShape.PointingHandCursor)
    test_sad_btn.clicked.connect(
        lambda: win._show_avatar_popup(
            "sad",
            "Couldn't move Invoice_Q4.pdf",
            "File is still open in another app — DropSort left it safely in Downloads.",
            action_label="Retry",
            action_cb=lambda: win._organize_now(),
            force=True,
        )
    )
    win.sw_popup_widget = MaterialSwitch(win.config.show_popup_widget, win.palette)
    pop_h.addWidget(test_happy_btn)
    pop_h.addWidget(test_sad_btn)
    pop_h.addWidget(win.sw_popup_widget)
    _add_row(5, sec5_rows, "Bottom-right avatar popup", "Shows happy celebration or sad error alert in the corner, then auto-closes.", pop_ctrl, "popup notification alert test")

    qh_ctrl = QWidget()
    qh_h = QHBoxLayout(qh_ctrl)
    qh_h.setContentsMargins(0, 0, 0, 0)
    qh_h.setSpacing(8)
    win.quiet_start_input = QLineEdit(getattr(win.config, "quiet_hours_start", "22:00"))
    win.quiet_start_input.setFixedSize(68, 30)
    win.quiet_end_input = QLineEdit(getattr(win.config, "quiet_hours_end", "07:00"))
    win.quiet_end_input.setFixedSize(68, 30)
    win.sw_quiet_hours = MaterialSwitch(getattr(win.config, "quiet_hours_enabled", False), win.palette)
    qh_h.addWidget(win.quiet_start_input)
    qh_h.addWidget(QLabel("to"))
    qh_h.addWidget(win.quiet_end_input)
    qh_h.addWidget(win.sw_quiet_hours)
    _add_row(5, sec5_rows, "Quiet Hours schedule", "Silence routine move popups during focus or overnight hours (e.g. 22:00 to 07:00).", qh_ctrl, "dnd silent schedule quiet")

    ev_map = getattr(win.config, "notification_events", {})
    win.sw_notif_moved = MaterialSwitch(bool(ev_map.get("file_moved", True)), win.palette)
    _add_row(5, sec5_rows, "File organized alerts", "Notify when DropSort sorts arriving files.", win.sw_notif_moved, "moved organized alert")

    win.sw_notif_batch = MaterialSwitch(bool(ev_map.get("batch_complete", True)), win.palette)
    _add_row(5, sec5_rows, "Batch completion summary", "Show grouped summary notifications for multi-file batches.", win.sw_notif_batch, "batch summary")

    win.sw_notif_errors = MaterialSwitch(bool(ev_map.get("errors", True)), win.palette)
    _add_row(5, sec5_rows, "Failure & attention alerts", "Notify immediately if a file is locked, unreadable, or fails verification.", win.sw_notif_errors, "error warning locked")

    win.sw_notif_group = MaterialSwitch(getattr(win.config, "notification_group_batch", True), win.palette)
    _add_row(5, sec5_rows, "Group burst notifications", "Collapse rapid multi-file drops into a single clean notification.", win.sw_notif_group, "group burst debounce", is_last=True)

    win._switches.extend([win.sw_popup_widget, win.sw_quiet_hours, win.sw_notif_moved, win.sw_notif_batch, win.sw_notif_errors, win.sw_notif_group])
    win.settings_stack.addWidget(_build_section_scroll(sec5_rows))

    # =========================================================================
    # 6. PRIVACY & SAFETY
    # =========================================================================
    sec6_rows: List[SettingRow] = []
    loc_ctrl = QWidget()
    loc_h = QHBoxLayout(loc_ctrl)
    loc_h.setContentsMargins(0, 0, 0, 0)
    loc_h.setSpacing(8)
    win.authorized_endpoints_input = QLineEdit(", ".join(getattr(win.config, "authorized_remote_endpoints", [])))
    win.authorized_endpoints_input.setFixedSize(190, 30)
    win.authorized_endpoints_input.setPlaceholderText("Explicit remote URL allowlist")
    win.sw_local_only_ai = MaterialSwitch(getattr(win.config, "local_only_ai", True), win.palette)
    loc_h.addWidget(win.authorized_endpoints_input)
    loc_h.addWidget(win.sw_local_only_ai)
    _add_row(6, sec6_rows, "Strict Local-Only AI boundary", "Block remote non-loopback AI endpoints unless explicitly disabled and allowlisted.", loc_ctrl, "privacy remote endpoint block local")

    idx_ctrl = QWidget()
    idx_h = QHBoxLayout(idx_ctrl)
    idx_h.setContentsMargins(0, 0, 0, 0)
    idx_h.setSpacing(8)
    win.purge_index_btn = QPushButton("Purge Content Index")
    win.purge_index_btn.setObjectName("OutlinedBtn")
    win.purge_index_btn.setCursor(Qt.CursorShape.PointingHandCursor)
    win.purge_index_btn.clicked.connect(win._purge_content_index)
    win.sw_persistent_indexing = MaterialSwitch(getattr(win.config, "persistent_content_indexing", True), win.palette)
    idx_h.addWidget(win.purge_index_btn)
    idx_h.addWidget(win.sw_persistent_indexing)
    _add_row(6, sec6_rows, "Persistent content text index", "Store extracted PDF/image snippets in local FTS search. Disable or purge to stop persisting contents.", idx_ctrl, "content index purge wipe privacy")

    win.sw_notif_include_paths = MaterialSwitch(getattr(win.config, "notification_include_paths", False), win.palette)
    _add_row(6, sec6_rows, "Show full paths in notifications", "Off by default to keep usernames and folder paths redacted on desktop alerts.", win.sw_notif_include_paths, "redact privacy path notification")

    prot_ctrl = QWidget()
    prot_h = QHBoxLayout(prot_ctrl)
    prot_h.setContentsMargins(0, 0, 0, 0)
    prot_h.setSpacing(8)
    win.restore_prot_combo = win._make_combo()
    win.restore_prot_combo.setFixedWidth(210)
    win.restore_prot_combo.addItem("Until manually organized", "until_manual")
    win.restore_prot_combo.addItem("1 hour", "1h")
    win.restore_prot_combo.addItem("24 hours", "24h")
    win.restore_prot_combo.addItem("Permanent", "permanent")
    win.restore_prot_combo.addItem("No protection (allow re-sort)", "none")
    rp_idx = win.restore_prot_combo.findData(getattr(win.config, "restoration_protection_mode", "until_manual"))
    if rp_idx >= 0:
        win.restore_prot_combo.setCurrentIndex(rp_idx)
    win.manage_prot_btn = QPushButton("Manage…")
    win.manage_prot_btn.setObjectName("OutlinedBtn")
    win.manage_prot_btn.setCursor(Qt.CursorShape.PointingHandCursor)
    win.manage_prot_btn.clicked.connect(win._open_restoration_protections_dialog)
    prot_h.addWidget(win.restore_prot_combo)
    prot_h.addWidget(win.manage_prot_btn)
    _add_row(6, sec6_rows, "Restored-file protection", "Prevent background auto-sorting from immediately re-moving files you undid.", prot_ctrl, "undo protect restore")

    ret_ctrl = QWidget()
    ret_h = QHBoxLayout(ret_ctrl)
    ret_h.setContentsMargins(0, 0, 0, 0)
    ret_h.setSpacing(8)
    win.history_retention_combo = win._make_combo()
    win.history_retention_combo.setFixedWidth(185)
    win.history_retention_combo.addItem("Unlimited (Recommended)", 0)
    win.history_retention_combo.addItem("Keep last 500 events", 500)
    win.history_retention_combo.addItem("Keep last 2,000 events", 2000)
    win.history_retention_combo.addItem("Keep last 5,000 events", 5000)
    hr_idx = win.history_retention_combo.findData(int(getattr(win.config, "history_retention_limit", 0)))
    if hr_idx >= 0:
        win.history_retention_combo.setCurrentIndex(hr_idx)
    win.clear_history_btn = QPushButton("Clear history…")
    win.clear_history_btn.setObjectName("OutlinedBtn")
    win.clear_history_btn.setCursor(Qt.CursorShape.PointingHandCursor)
    win.clear_history_btn.clicked.connect(win._clear_all_history_dialog)
    ret_h.addWidget(win.history_retention_combo)
    ret_h.addWidget(win.clear_history_btn)
    _add_row(6, sec6_rows, "History retention", "Keep full local Undo records or configure an explicit retention cap.", ret_ctrl, "retention prune history")

    win.installer_clean_combo = win._make_combo()
    win.installer_clean_combo.setFixedWidth(232)
    win.installer_clean_combo.addItem("Manual only", 0)
    win.installer_clean_combo.addItem("Ask on launch (30d+ old)", 30)
    win.installer_clean_combo.addItem("Ask on launch (60d+ old)", 60)
    c_idx = win.installer_clean_combo.findData(win.config.auto_clean_installers_days)
    if c_idx >= 0:
        win.installer_clean_combo.setCurrentIndex(c_idx)
    _add_row(6, sec6_rows, "Old installer prompt", "Checks Tools & Installers on launch and asks permission before sending old files to Trash.", win.installer_clean_combo, "installer cleanup trash")

    clean_dup_ctrl = QWidget()
    cd_h = QHBoxLayout(clean_dup_ctrl)
    cd_h.setContentsMargins(0, 0, 0, 0)
    cd_h.setSpacing(8)
    clean_now_btn = QPushButton("Review 30d+ installers")
    clean_now_btn.setObjectName("OutlinedBtn")
    clean_now_btn.setCursor(Qt.CursorShape.PointingHandCursor)
    clean_now_btn.clicked.connect(win._clean_installers_now)
    dup_btn = QPushButton("Scan duplicates")
    dup_btn.setObjectName("OutlinedBtn")
    dup_btn.setCursor(Qt.CursorShape.PointingHandCursor)
    dup_btn.clicked.connect(win._review_global_duplicates)
    cd_h.addWidget(clean_now_btn)
    cd_h.addWidget(dup_btn)
    _add_row(6, sec6_rows, "Safe Trash & Duplicate Radar", "Review old installers or duplicate SHA-256 files and move approved items safely to OS Trash.", clean_dup_ctrl, "duplicates radar trash", is_last=True)

    win._switches.extend([win.sw_local_only_ai, win.sw_persistent_indexing, win.sw_notif_include_paths])
    win.settings_stack.addWidget(_build_section_scroll(sec6_rows))

    # =========================================================================
    # 7. PERFORMANCE & STORAGE
    # =========================================================================
    sec7_rows: List[SettingRow] = []
    win.perf_profile_combo = win._make_combo()
    win.perf_profile_combo.setFixedWidth(210)
    win.perf_profile_combo.addItem("Low Resource (Battery / Quiet)", "low_resource")
    win.perf_profile_combo.addItem("Balanced (Default)", "balanced")
    win.perf_profile_combo.addItem("High Throughput", "high_throughput")
    pp_idx = win.perf_profile_combo.findData(getattr(win.config, "performance_profile", "balanced"))
    if pp_idx >= 0:
        win.perf_profile_combo.setCurrentIndex(pp_idx)
    _add_row(7, sec7_rows, "Performance profile", "Tune scan pacing and background worker concurrency.", win.perf_profile_combo, "cpu performance battery")

    win.worker_conc_combo = win._make_combo()
    win.worker_conc_combo.setFixedWidth(180)
    for wc in (1, 2, 4, 6):
        win.worker_conc_combo.addItem(f"{wc} worker{'s' if wc > 1 else ''}", wc)
    wc_idx = win.worker_conc_combo.findData(int(getattr(win.config, "worker_concurrency", 2)))
    if wc_idx >= 0:
        win.worker_conc_combo.setCurrentIndex(wc_idx)
    _add_row(7, sec7_rows, "Background worker concurrency", "Maximum concurrent indexing & classification tasks.", win.worker_conc_combo, "workers threads concurrency")

    win.cache_limit_combo = win._make_combo()
    win.cache_limit_combo.setFixedWidth(180)
    for mb in (100, 250, 500, 1024):
        win.cache_limit_combo.addItem(f"{mb} MB" if mb < 1024 else "1 GB", mb)
    cl_idx = win.cache_limit_combo.findData(int(getattr(win.config, "cache_limit_mb", 250)))
    if cl_idx >= 0:
        win.cache_limit_combo.setCurrentIndex(cl_idx)
    _add_row(7, sec7_rows, "Local AI & thumbnail cache limit", "Cap local database cache footprint before cleanup.", win.cache_limit_combo, "cache size storage")

    win.min_disk_combo = win._make_combo()
    win.min_disk_combo.setFixedWidth(200)
    for mb, lbl in ((0, "Disabled"), (256, "256 MB minimum"), (512, "512 MB minimum"), (1024, "1 GB minimum"), (2048, "2 GB minimum")):
        win.min_disk_combo.addItem(lbl, mb)
    md_idx = win.min_disk_combo.findData(int(getattr(win.config, "min_free_disk_mb", 512)))
    if md_idx >= 0:
        win.min_disk_combo.setCurrentIndex(md_idx)
    _add_row(7, sec7_rows, "Low-disk safety guard", "Pause heavy batch moves automatically if free disk space falls below threshold.", win.min_disk_combo, "disk space guard free", is_last=True)

    win.settings_stack.addWidget(_build_section_scroll(sec7_rows))

    # =========================================================================
    # 8. BACKUP & RECOVERY
    # =========================================================================
    sec8_rows: List[SettingRow] = []
    win.sw_auto_backup = MaterialSwitch(getattr(win.config, "auto_backup_enabled", True), win.palette)
    _add_row(8, sec8_rows, "Verified automatic backups", "Create checksummed SQLite online backups before major operations.", win.sw_auto_backup, "auto backup")

    win.backup_retention_combo = win._make_combo()
    win.backup_retention_combo.setFixedWidth(180)
    for rc in (3, 7, 14, 30):
        win.backup_retention_combo.addItem(f"Keep last {rc} backups", rc)
    br_idx = win.backup_retention_combo.findData(int(getattr(win.config, "backup_retention", 7)))
    if br_idx >= 0:
        win.backup_retention_combo.setCurrentIndex(br_idx)
    _add_row(8, sec8_rows, "Backup retention count", "Number of rolling verified backup archives retained locally.", win.backup_retention_combo, "retention backup")

    bk_actions = QWidget()
    bk_h = QHBoxLayout(bk_actions)
    bk_h.setContentsMargins(0, 0, 0, 0)
    bk_h.setSpacing(8)
    win.create_backup_btn = QPushButton("Create Verified Backup")
    win.create_backup_btn.setObjectName("PrimaryBtn")
    win.create_backup_btn.setCursor(Qt.CursorShape.PointingHandCursor)
    win.create_backup_btn.clicked.connect(win._create_backup_now)
    win.restore_backup_btn = QPushButton("Restore Backup…")
    win.restore_backup_btn.setObjectName("OutlinedBtn")
    win.restore_backup_btn.setCursor(Qt.CursorShape.PointingHandCursor)
    win.restore_backup_btn.clicked.connect(win._restore_backup_dialog)
    bk_h.addWidget(win.create_backup_btn)
    bk_h.addWidget(win.restore_backup_btn)
    _add_row(8, sec8_rows, "Manual backup & restore", "Uses SQLite Online Backup API + SHA-256 verification. Never alters your sorted files.", bk_actions, "create restore zip")

    win.factory_reset_btn = QPushButton("Factory Reset Settings…")
    win.factory_reset_btn.setObjectName("OutlinedBtn")
    win.factory_reset_btn.setCursor(Qt.CursorShape.PointingHandCursor)
    win.factory_reset_btn.clicked.connect(win._factory_reset_settings)
    _add_row(8, sec8_rows, "Factory reset preferences", "Reset settings cleanly after backing up. Your files on disk and history are untouched.", win.factory_reset_btn, "factory reset default", is_last=True)

    win.backups_status_lbl = QLabel("Checking backups…")
    win.backups_status_lbl.setObjectName("SettingDesc")
    win.backups_status_lbl.setWordWrap(True)
    bk_sheet = QFrame()
    bk_sheet.setObjectName("SurfaceSheet")
    bk_s_lay = QVBoxLayout(bk_sheet)
    bk_s_lay.setContentsMargins(16, 12, 16, 12)
    bk_s_lay.addWidget(win.backups_status_lbl)

    win._switches.append(win.sw_auto_backup)
    win.settings_stack.addWidget(_build_section_scroll(sec8_rows, [bk_sheet]))

    # =========================================================================
    # 9. KEYBOARD SHORTCUTS
    # =========================================================================
    sec9_rows: List[SettingRow] = []
    sc_edit_ctrl = QWidget()
    se_h = QHBoxLayout(sc_edit_ctrl)
    se_h.setContentsMargins(0, 0, 0, 0)
    se_h.setSpacing(8)
    win.shortcut_action_combo = win._make_combo()
    win.shortcut_action_combo.setFixedWidth(185)
    for aid, desc in SHORTCUT_DESCRIPTIONS.items():
        win.shortcut_action_combo.addItem(desc, aid)
    win.shortcut_key_input = QLineEdit()
    win.shortcut_key_input.setFixedSize(115, 32)
    win.shortcut_key_input.setPlaceholderText("e.g. Ctrl+Shift+K")
    apply_sc_btn = QPushButton("Bind")
    apply_sc_btn.setObjectName("OutlinedBtn")
    apply_sc_btn.clicked.connect(win._apply_custom_shortcut)
    reset_sc_btn = QPushButton("Reset All")
    reset_sc_btn.setObjectName("OutlinedBtn")
    reset_sc_btn.clicked.connect(win._reset_all_shortcuts)
    se_h.addWidget(win.shortcut_action_combo)
    se_h.addWidget(win.shortcut_key_input)
    se_h.addWidget(apply_sc_btn)
    se_h.addWidget(reset_sc_btn)
    _add_row(9, sec9_rows, "Customize shortcut binding", "Assign a non-conflicting keybinding adapted to macOS (⌘) or Windows/Linux (Ctrl).", sc_edit_ctrl, "shortcut hotkey keybinding", is_last=True)

    sc_sheet = QFrame()
    sc_sheet.setObjectName("SurfaceSheet")
    sc_lay = QVBoxLayout(sc_sheet)
    sc_lay.setContentsMargins(18, 14, 18, 14)
    sc_lay.setSpacing(8)
    win.shortcuts_summary_lbl = QLabel(shortcuts_summary())
    win.shortcuts_summary_lbl.setObjectName("SettingDesc")
    win.shortcuts_summary_lbl.setWordWrap(True)
    sc_lay.addWidget(win.shortcuts_summary_lbl)
    win.shortcuts_table_lbl = QLabel("")
    win.shortcuts_table_lbl.setObjectName("SettingDesc")
    win.shortcuts_table_lbl.setWordWrap(True)
    sc_lay.addWidget(win.shortcuts_table_lbl)

    win.settings_stack.addWidget(_build_section_scroll(sec9_rows, [sc_sheet]))

    # =========================================================================
    # 10. SYSTEM HEALTH
    # =========================================================================
    health_top = QFrame()
    health_top.setObjectName("SurfaceSheet")
    ht_lay = QHBoxLayout(health_top)
    ht_lay.setContentsMargins(18, 14, 18, 14)
    ht_lay.setSpacing(14)

    win.health_folders_lbl = QLabel("Folders: checking…")
    win.health_autostart_lbl = QLabel("Login: checking…")
    win.health_search_lbl = QLabel("Content Index: 0")
    win.health_ocr_lbl = QLabel("OCR: checking…")
    for cap, hlbl in (
        ("WATCHED FOLDERS", win.health_folders_lbl),
        ("OS LOGIN", win.health_autostart_lbl),
        ("CONTENT MEMORY", win.health_search_lbl),
        ("OCR ENGINE", win.health_ocr_lbl),
    ):
        col_lay = QVBoxLayout()
        col_lay.setContentsMargins(0, 0, 0, 0)
        col_lay.setSpacing(3)
        cap_lbl = QLabel(cap)
        cap_lbl.setObjectName("SidebarHeading")
        hlbl.setObjectName("SettingTitle")
        col_lay.addWidget(cap_lbl)
        col_lay.addWidget(hlbl)
        ht_lay.addLayout(col_lay, stretch=1)

    health_refresh_btn = QPushButton("Refresh")
    health_refresh_btn.setObjectName("OutlinedBtn")
    health_refresh_btn.setCursor(Qt.CursorShape.PointingHandCursor)
    health_refresh_btn.clicked.connect(win._refresh_system_health)
    win.export_diag_btn = QPushButton("Export Sanitized Diagnostics…")
    win.export_diag_btn.setObjectName("OutlinedBtn")
    win.export_diag_btn.setCursor(Qt.CursorShape.PointingHandCursor)
    win.export_diag_btn.clicked.connect(win._export_sanitized_diagnostics_dialog)
    ht_lay.addWidget(health_refresh_btn)
    ht_lay.addWidget(win.export_diag_btn)

    diag_sheet = QFrame()
    diag_sheet.setObjectName("SurfaceSheet")
    diag_lay = QVBoxLayout(diag_sheet)
    diag_lay.setContentsMargins(18, 12, 18, 12)
    diag_lay.setSpacing(6)
    win.health_diagnostics_list_layout = diag_lay

    win.settings_stack.addWidget(_build_section_scroll([], [health_top, diag_sheet]))

    # =========================================================================
    # 11. ABOUT & UPDATES
    # =========================================================================
    sec11_rows: List[SettingRow] = []
    win.release_channel_combo = win._make_combo()
    win.release_channel_combo.setFixedWidth(190)
    win.release_channel_combo.addItem("Stable Releases", "stable")
    win.release_channel_combo.addItem("Beta Preview Channel", "beta")
    rc_idx = win.release_channel_combo.findData(getattr(win.config, "release_channel", "stable"))
    if rc_idx >= 0:
        win.release_channel_combo.setCurrentIndex(rc_idx)
    _add_row(11, sec11_rows, "Release channel", "Choose between verified Stable releases or early Beta previews.", win.release_channel_combo, "beta stable update channel")

    upd_ctrl = QWidget()
    upd_h = QHBoxLayout(upd_ctrl)
    upd_h.setContentsMargins(0, 0, 0, 0)
    upd_h.setSpacing(8)
    win.update_status_lbl = QLabel("Up to date")
    win.update_status_lbl.setObjectName("SettingDesc")
    win.update_status_lbl.setAlignment(Qt.AlignmentFlag.AlignRight | Qt.AlignmentFlag.AlignVCenter)
    win.check_updates_btn = QPushButton("Check now")
    win.check_updates_btn.setObjectName("OutlinedBtn")
    win.check_updates_btn.setCursor(Qt.CursorShape.PointingHandCursor)
    win.check_updates_btn.clicked.connect(lambda: win._check_for_updates(manual=True))
    win.install_update_btn = QPushButton("Update now")
    win.install_update_btn.setObjectName("PrimaryBtn")
    win.install_update_btn.setCursor(Qt.CursorShape.PointingHandCursor)
    win.install_update_btn.setVisible(False)
    win.install_update_btn.clicked.connect(win._apply_pending_update)
    win.sw_auto_updates = MaterialSwitch(win.config.auto_check_updates, win.palette)
    upd_h.addWidget(win.update_status_lbl)
    upd_h.addWidget(win.check_updates_btn)
    upd_h.addWidget(win.install_update_btn)
    upd_h.addWidget(win.sw_auto_updates)
    _add_row(11, sec11_rows, "App updates", "Check GitHub for new features and update in-place without re-cloning.", upd_ctrl, "update github check now")

    ver_lbl = QLabel(f"{__app_name__} v{__version__} • Local-First Privacy Architecture")
    ver_lbl.setObjectName("SettingDesc")
    _add_row(11, sec11_rows, "Version & philosophy", "Zero telemetry, zero cloud uploads, undoable file operations.", ver_lbl, "about version license", is_last=True)

    win._switches.append(win.sw_auto_updates)
    win.settings_stack.addWidget(_build_section_scroll(sec11_rows))

    split.addWidget(win.settings_stack, stretch=1)
    outer.addLayout(split, stretch=1)

    # Auto-save signals for legacy & new controls
    win.sw_auto_watch.toggled.connect(lambda _v: win._save_settings(toast_text="Auto-sort updated"))
    win.org_mode_combo.activated.connect(lambda _i: win._save_settings(toast_text="Organization mode updated"))
    win.sw_safe_mode.toggled.connect(lambda _v: win._save_settings(toast_text="Safe mode updated"))
    win.sw_nested_category_folders.toggled.connect(lambda _v: win._save_settings(toast_text="Nested folder structure updated"))
    win.sw_pro_categories.toggled.connect(win._on_pro_categories_toggled)
    win.sw_smart_rename.toggled.connect(lambda _v: win._save_settings(toast_text="Smart PDF rename updated"))
    win.sw_startup_org.toggled.connect(lambda _v: win._save_settings(toast_text="Launch preference updated"))
    win.sw_autostart.toggled.connect(lambda _v: win._save_settings(toast_text="Login startup updated"))
    win.sw_launch_tray.toggled.connect(lambda _v: win._save_settings(toast_text="Tray launch preference saved"))
    win.sw_minimize_tray.toggled.connect(lambda _v: win._save_settings(toast_text="Close behavior updated"))
    win.sw_remember_geometry.toggled.connect(lambda _v: win._save_settings(toast_text="Window preference saved"))
    win.default_page_combo.activated.connect(lambda _i: win._save_settings(toast_text="Default page saved"))

    win.sw_auto_updates.toggled.connect(lambda _v: win._save_settings(toast_text="Update preference saved"))
    win.release_channel_combo.activated.connect(lambda _i: win._save_settings(toast_text="Release channel updated"))
    win.sw_ocr.toggled.connect(lambda _v: win._save_settings(toast_text="OCR preference updated"))
    win.ocr_lang_input.editingFinished.connect(lambda: win._save_settings(toast_text="OCR languages saved"))
    win.ocr_page_limit_combo.activated.connect(lambda _i: win._save_settings(toast_text="OCR page limit saved"))
    win.sw_ollama.toggled.connect(lambda _v: win._save_settings(toast_text="Ollama fallback updated"))
    win.sw_ai_nesting.toggled.connect(lambda _v: win._save_settings(toast_text="Smart AI nesting updated"))
    win.sw_ai_rename.toggled.connect(lambda _v: win._save_settings(toast_text="AI smart rename updated"))
    win.ai_depth_combo.activated.connect(lambda _i: win._save_settings(toast_text="Nested folder depth updated"))
    win.dup_combo.activated.connect(lambda _i: win._save_settings(toast_text="Duplicate policy updated"))
    win.restore_prot_combo.activated.connect(lambda _i: win._save_settings(toast_text="Restoration protection updated"))
    win.history_retention_combo.activated.connect(lambda _i: win._save_settings(toast_text="History retention updated"))
    win.theme_combo.activated.connect(lambda _i: win._save_settings(toast_text="Theme updated"))
    win.text_scale_combo.activated.connect(lambda _i: win._save_settings(toast_text="Text scale updated"))
    win.density_combo.activated.connect(lambda _i: win._save_settings(toast_text="Display density updated"))
    win.sw_reduce_animations.toggled.connect(lambda _v: win._save_settings(toast_text="Motion preference updated"))
    win.installer_clean_combo.activated.connect(lambda _i: win._save_settings(toast_text="Installer cleanup updated"))
    win.confirm_thresh_combo.activated.connect(lambda _i: win._save_settings(toast_text="Confirmation threshold updated"))
    win.confirm_large_file_combo.activated.connect(lambda _i: win._save_settings(toast_text="Large file confirmation updated"))
    win.ollama_url_input.editingFinished.connect(lambda: win._save_settings(toast_text="Ollama URL saved"))
    win.ollama_model_input.editingFinished.connect(lambda: win._save_settings(toast_text="Ollama model saved"))
    win.screenshots_dir_input.editingFinished.connect(lambda: win._save_settings(toast_text="Folder name updated"))
    win.pdfs_dir_input.editingFinished.connect(lambda: win._save_settings(toast_text="Folder name updated"))
    win.other_dir_input.editingFinished.connect(lambda: win._save_settings(toast_text="Unmatched folder updated"))
    win.ignore_patterns_input.editingFinished.connect(lambda: win._save_settings(toast_text="Ignore patterns saved"))
    win.user_name_input.editingFinished.connect(lambda: win._save_settings(toast_text="Profile name updated"))
    win.coffee_url_input.editingFinished.connect(lambda: win._save_settings(toast_text="Support link saved"))

    win.sw_popup_widget.toggled.connect(lambda _v: win._save_settings(toast_text="Popup widget updated"))
    win.sw_quiet_hours.toggled.connect(lambda _v: win._save_settings(toast_text="Quiet hours updated"))
    win.quiet_start_input.editingFinished.connect(lambda: win._save_settings(toast_text="Quiet hours schedule saved"))
    win.quiet_end_input.editingFinished.connect(lambda: win._save_settings(toast_text="Quiet hours schedule saved"))
    win.sw_notif_moved.toggled.connect(lambda _v: win._save_settings(toast_text="Notification triggers updated"))
    win.sw_notif_batch.toggled.connect(lambda _v: win._save_settings(toast_text="Notification triggers updated"))
    win.sw_notif_errors.toggled.connect(lambda _v: win._save_settings(toast_text="Notification triggers updated"))
    win.sw_notif_group.toggled.connect(lambda _v: win._save_settings(toast_text="Notification grouping updated"))

    win.sw_local_only_ai.toggled.connect(lambda _v: win._save_settings(toast_text="AI privacy boundary updated"))
    win.authorized_endpoints_input.editingFinished.connect(lambda: win._save_settings(toast_text="Authorized endpoints updated"))
    win.sw_persistent_indexing.toggled.connect(lambda _v: win._save_settings(toast_text="Content indexing preference updated"))
    win.sw_notif_include_paths.toggled.connect(lambda _v: win._save_settings(toast_text="Notification path redaction updated"))

    win.perf_profile_combo.activated.connect(lambda _i: win._save_settings(toast_text="Performance profile updated"))
    win.worker_conc_combo.activated.connect(lambda _i: win._save_settings(toast_text="Worker concurrency updated"))
    win.cache_limit_combo.activated.connect(lambda _i: win._save_settings(toast_text="Cache limit updated"))
    win.min_disk_combo.activated.connect(lambda _i: win._save_settings(toast_text="Low-disk guard updated"))

    win.sw_auto_backup.toggled.connect(lambda _v: win._save_settings(toast_text="Auto-backup updated"))
    win.backup_retention_combo.activated.connect(lambda _i: win._save_settings(toast_text="Backup retention updated"))

    win._switch_settings_section(int(getattr(win.config, "settings_active_section", 0)))
    win._refresh_ai_ocr_readiness()
    win._refresh_backups_list_ui()
    win._refresh_shortcuts_ui()
    return page
