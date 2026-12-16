"""Settings & personalization page builder for DropSort."""

from __future__ import annotations

from typing import TYPE_CHECKING, Dict

from PySide6.QtCore import QSize, Qt
from PySide6.QtWidgets import (
    QFrame,
    QHBoxLayout,
    QLabel,
    QLineEdit,
    QPushButton,
    QScrollArea,
    QVBoxLayout,
    QWidget,
)

from dropsort.ui.avatars import AVATAR_SPECS, render_cartoon_avatar_icon
from dropsort.ui.shortcuts import shortcuts_summary
from dropsort.ui.widgets import HintBadgeButton, MaterialSwitch, SettingRow

if TYPE_CHECKING:
    from dropsort.ui.main_window import DropSortMainWindow


def build_settings_page(win: DropSortMainWindow) -> QWidget:
    """Build the scrollable Settings & Personalization page."""
    page = QWidget()
    outer = QVBoxLayout(page)
    outer.setContentsMargins(0, 0, 0, 0)
    outer.setSpacing(12)

    scroll = QScrollArea()
    scroll.setWidgetResizable(True)
    scroll.setHorizontalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOff)
    body = QWidget()
    body.setObjectName("ScrollContainer")
    b_lay = QVBoxLayout(body)
    b_lay.setContentsMargins(0, 4, 8, 16)
    b_lay.setSpacing(12)

    def _section_hdr(title: str) -> QLabel:
        lbl = QLabel(title)
        lbl.setObjectName("SidebarHeading")
        lbl.setContentsMargins(2, 10, 0, 2)
        return lbl

    b_lay.addWidget(_section_hdr("SYSTEM HEALTH"))
    health_sheet = QFrame()
    health_sheet.setObjectName("SurfaceSheet")
    h_lay = QHBoxLayout(health_sheet)
    h_lay.setContentsMargins(20, 16, 20, 16)
    h_lay.setSpacing(18)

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
        col_lay.setSpacing(4)
        cap_lbl = QLabel(cap)
        cap_lbl.setObjectName("SidebarHeading")
        hlbl.setObjectName("SettingTitle")
        col_lay.addWidget(cap_lbl)
        col_lay.addWidget(hlbl)
        h_lay.addLayout(col_lay, stretch=1)

    health_refresh_btn = QPushButton("Refresh")
    health_refresh_btn.setObjectName("OutlinedBtn")
    health_refresh_btn.setCursor(Qt.CursorShape.PointingHandCursor)
    health_refresh_btn.clicked.connect(win._refresh_system_health)
    h_lay.addWidget(health_refresh_btn, alignment=Qt.AlignmentFlag.AlignVCenter)
    b_lay.addWidget(health_sheet)

    b_lay.addWidget(_section_hdr("PROFILE & NOTIFICATIONS"))
    profile_sheet = QFrame()
    profile_sheet.setObjectName("SurfaceSheet")
    p_lay = QVBoxLayout(profile_sheet)
    p_lay.setContentsMargins(0, 0, 0, 0)
    p_lay.setSpacing(0)

    win.user_name_input = QLineEdit(win.config.user_name)
    win.user_name_input.setFixedSize(232, 32)
    win.user_name_input.setPlaceholderText("Your name")
    rp1 = SettingRow(
        "Display name",
        "Shown in your workspace sidebar and personalized greetings.",
        win.user_name_input,
        win.palette,
    )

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
    rp2 = SettingRow(
        "Cartoon avatar",
        "Pick an illustrated avatar for your DropSort profile.",
        av_ctrl,
        win.palette,
    )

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
    win.sw_popup_widget.toggled.connect(lambda _v: win._save_settings(toast_text="Popup widget updated"))
    pop_h.addWidget(test_happy_btn)
    pop_h.addWidget(test_sad_btn)
    pop_h.addWidget(win.sw_popup_widget)
    rp3 = SettingRow(
        "Bottom-right avatar popup",
        "Shows happy celebration or sad error alert in the corner, then auto-closes.",
        pop_ctrl,
        win.palette,
    )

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
    rp4 = SettingRow(
        "Support DropSort",
        "Gift a coffee, watch the studio diorama break, and track today's coffees (resets daily).",
        coffee_ctrl,
        win.palette,
        is_last=True,
    )

    for row in (rp1, rp2, rp3, rp4):
        p_lay.addWidget(row)
        win._setting_rows.append(row)
    win._switches.append(win.sw_popup_widget)
    b_lay.addWidget(profile_sheet)

    b_lay.addWidget(_section_hdr("ORGANIZATION & STARTUP"))
    general_sheet = QFrame()
    general_sheet.setObjectName("SurfaceSheet")
    g_lay = QVBoxLayout(general_sheet)
    g_lay.setContentsMargins(0, 0, 0, 0)
    g_lay.setSpacing(0)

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
    r1 = SettingRow("Watched folders", "DropSort monitors and organizes all selected folders.", dir_ctrl, win.palette)

    win.sw_auto_watch = MaterialSwitch(win.config.auto_watch, win.palette)
    r2 = SettingRow("Auto-sort in background", "Watch for new files and organize them automatically.", win.sw_auto_watch, win.palette)

    win.org_mode_combo = win._make_combo()
    win.org_mode_combo.setFixedWidth(232)
    win.org_mode_combo.addItem("Smart Review (Recommended)", "smart_review")
    win.org_mode_combo.addItem("Fully Automatic", "automatic")
    win.org_mode_combo.addItem("Manual Approval", "manual")
    om_idx = win.org_mode_combo.findData(getattr(win.config, "organization_mode", "smart_review"))
    if om_idx >= 0:
        win.org_mode_combo.setCurrentIndex(om_idx)
    r_org_mode = SettingRow(
        "Organization mode",
        "Choose whether files sort automatically, pause uncertain ones for review, or require approval.",
        win.org_mode_combo,
        win.palette,
    )

    win.sw_safe_mode = MaterialSwitch(win.config.safe_desktop_documents_mode, win.palette)
    r_safe = SettingRow("Safe mode for Desktop & Documents", "Leave personal notes and code untouched on Desktop & Documents while sorting media, PDFs, and installers.", win.sw_safe_mode, win.palette)

    win.sw_nested_category_folders = MaterialSwitch(win.config.nested_category_folders, win.palette)
    r_nest_cat = SettingRow(
        "Nested category subfolders",
        "Create organized Category / Subcategory folders (e.g. Documents/Excel spreadsheets, Images/Camera RAW images).",
        win.sw_nested_category_folders,
        win.palette,
    )

    win.sw_smart_rename = MaterialSwitch(win.config.smart_pdf_rename, win.palette)
    r_ren = SettingRow("Smart PDF filename cleanup", "Rename generic downloads like 'document(1).pdf' using the PDF title when available.", win.sw_smart_rename, win.palette)

    win.sw_startup_org = MaterialSwitch(win.config.organize_on_startup, win.palette)
    r3 = SettingRow("Organize on launch", "Automatically sort pending files when DropSort opens.", win.sw_startup_org, win.palette)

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
    r4 = SettingRow("Start at OS login", "Launch silently in your menu bar / tray when your computer starts.", autostart_ctrl, win.palette)

    win.dup_combo = win._make_combo()
    win.dup_combo.setFixedWidth(232)
    win.dup_combo.addItem("Rename safely (file (2).ext)", "rename")
    win.dup_combo.addItem("Skip exact SHA-256 duplicates", "skip_exact")
    idx = win.dup_combo.findData(win.config.duplicate_policy)
    if idx >= 0:
        win.dup_combo.setCurrentIndex(idx)
    r5 = SettingRow("Duplicate files", "Choose how matching filenames in destination folders are handled.", win.dup_combo, win.palette)

    win.theme_combo = win._make_combo()
    win.theme_combo.setFixedWidth(232)
    win.theme_combo.addItem("Light (Apple Bright)", "light")
    win.theme_combo.addItem("Dark (Obsidian)", "dark")
    t_idx = win.theme_combo.findData(win.config.theme)
    if t_idx >= 0:
        win.theme_combo.setCurrentIndex(t_idx)
    r6 = SettingRow("Appearance", "Adapts cleanly to macOS, Windows 11, and Linux.", win.theme_combo, win.palette)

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
    r_ign = SettingRow("Ignored files", "Files ignored from Preview are skipped during sorting.", ign_ctrl, win.palette)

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
    r_prot = SettingRow(
        "Restored-file protection",
        "Prevent background auto-sorting from immediately re-moving files you undid.",
        prot_ctrl,
        win.palette,
    )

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
    r_hist_ret = SettingRow(
        "History retention",
        "Keep full local Undo records or configure an explicit retention cap.",
        ret_ctrl,
        win.palette,
    )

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
    r_upd = SettingRow(
        "App updates",
        "Check GitHub for new features and update in-place without re-cloning.",
        upd_ctrl,
        win.palette,
        is_last=True,
    )

    for row in (r1, r2, r_org_mode, r_safe, r_nest_cat, r_ren, r3, r4, r5, r6, r_ign, r_prot, r_hist_ret, r_upd):
        g_lay.addWidget(row)
        win._setting_rows.append(row)
    win._switches.extend([
        win.sw_auto_watch,
        win.sw_safe_mode,
        win.sw_nested_category_folders,
        win.sw_smart_rename,
        win.sw_startup_org,
        win.sw_autostart,
        win.sw_auto_updates,
    ])
    b_lay.addWidget(general_sheet)

    ai_hdr_row = QHBoxLayout()
    ai_hdr_row.setContentsMargins(0, 0, 0, 0)
    ai_hdr_row.setSpacing(8)
    ai_hdr_row.addWidget(_section_hdr("LOCAL AI, NESTING & OCR"))
    ai_hint_btn = HintBadgeButton(
        "Local AI & Privacy",
        "All PDFs, OCR, and Ollama AI models run offline on your machine. Nothing leaves this device.",
        win.palette,
    )
    win._hint_badges.append(ai_hint_btn)
    ai_hdr_row.addWidget(ai_hint_btn)
    ai_hdr_row.addStretch()
    b_lay.addLayout(ai_hdr_row)
    ai_sheet = QFrame()
    ai_sheet.setObjectName("SurfaceSheet")
    a_lay = QVBoxLayout(ai_sheet)
    a_lay.setContentsMargins(0, 0, 0, 0)
    a_lay.setSpacing(0)

    win.sw_ocr = MaterialSwitch(win.config.use_ocr_fallback, win.palette)
    ra1 = SettingRow("OCR for scanned PDFs", "Use open-source Tesseract OCR when a PDF has no embedded text.", win.sw_ocr, win.palette)

    win.sw_ollama = MaterialSwitch(win.config.use_ollama_fallback, win.palette)
    ra2 = SettingRow("Local Ollama AI fallback", "Use an offline Ollama model when keyword rules are uncertain.", win.sw_ollama, win.palette)

    win.sw_ai_nesting = MaterialSwitch(win.config.ai_smart_nesting, win.palette)
    ra_nest = SettingRow(
        "Smart AI nested sorting",
        "Use local Ollama AI to route PDFs, docs, archives & OCR screenshots into multi-level nested folders.",
        win.sw_ai_nesting,
        win.palette,
    )

    win.ai_depth_combo = win._make_combo()
    win.ai_depth_combo.setFixedWidth(232)
    win.ai_depth_combo.addItem("2 levels (Category / Topic)", 2)
    win.ai_depth_combo.addItem("3 levels (Category / Topic / Subtopic)", 3)
    win.ai_depth_combo.addItem("4 levels (Category / Topic / Subtopic / Year)", 4)
    d_idx = win.ai_depth_combo.findData(win.config.ai_max_depth)
    if d_idx >= 0:
        win.ai_depth_combo.setCurrentIndex(d_idx)
    ra_depth = SettingRow(
        "Nested folder depth",
        "Maximum subfolder depth local AI can create or reuse.",
        win.ai_depth_combo,
        win.palette,
    )

    win.sw_ai_rename = MaterialSwitch(win.config.ai_smart_rename, win.palette)
    ra_ren = SettingRow(
        "AI smart filename cleanup",
        "Let local Ollama propose readable, dated filenames for messy downloads.",
        win.sw_ai_rename,
        win.palette,
    )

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
    ra3 = SettingRow("Ollama endpoint & model", "Local server URL and model name (e.g. llama3.2).", ol_ctrl, win.palette)

    ai_reorg_btn = QPushButton("Reorganize folder…")
    ai_reorg_btn.setObjectName("OutlinedBtn")
    ai_reorg_btn.setCursor(Qt.CursorShape.PointingHandCursor)
    ai_reorg_btn.clicked.connect(win._ai_reorganize_folder_dialog)
    ra4 = SettingRow(
        "AI folder reorganizer",
        "Analyze a cluttered folder with local Ollama and preview a clean nested folder plan.",
        ai_reorg_btn,
        win.palette,
        is_last=True,
    )

    for row in (ra1, ra2, ra_nest, ra_depth, ra_ren, ra3, ra4):
        a_lay.addWidget(row)
        win._setting_rows.append(row)
    win._switches.extend([win.sw_ocr, win.sw_ollama, win.sw_ai_nesting, win.sw_ai_rename])
    b_lay.addWidget(ai_sheet)

    from dropsort.extension_registry import get_extension_registry

    reg = get_extension_registry()
    pro_enabled = any(win.config.is_category_enabled(cid) for cid in reg.professional_category_ids)
    b_lay.addWidget(_section_hdr(f"EXTENSION DATABASE ({len(reg.extensions)} FORMATS • {len(reg.subcategories)} SUBFOLDERS)"))
    reg_sheet = QFrame()
    reg_sheet.setObjectName("SurfaceSheet")
    reg_lay = QVBoxLayout(reg_sheet)
    reg_lay.setContentsMargins(0, 0, 0, 0)
    reg_lay.setSpacing(0)

    win.sw_pro_categories = MaterialSwitch(pro_enabled, win.palette)
    r_pro = SettingRow(
        "Professional categories (8 families)",
        "Enable Databases, Finance & Tax, CAD, 3D Models, GIS, VM Disks, Scientific & Backups.",
        win.sw_pro_categories,
        win.palette,
    )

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
    r_cust = SettingRow(
        "Custom extension mapping",
        "Add an extension to any category without code changes (conflicts rejected safely).",
        cust_ctrl,
        win.palette,
        is_last=True,
    )
    for row in (r_pro, r_cust):
        reg_lay.addWidget(row)
        win._setting_rows.append(row)
    win._switches.append(win.sw_pro_categories)
    b_lay.addWidget(reg_sheet)

    b_lay.addWidget(_section_hdr("MAINTENANCE & SAFETY"))
    tools_sheet = QFrame()
    tools_sheet.setObjectName("SurfaceSheet")
    t_lay = QVBoxLayout(tools_sheet)
    t_lay.setContentsMargins(0, 0, 0, 0)
    t_lay.setSpacing(0)

    smart_btn = QPushButton("Create Smart Folder")
    smart_btn.setObjectName("OutlinedBtn")
    smart_btn.setCursor(Qt.CursorShape.PointingHandCursor)
    smart_btn.clicked.connect(win._create_smart_folder)
    rt1 = SettingRow(
        "Latest Smart Folder",
        "Create a native Finder / Explorer view showing recently sorted files newest first.",
        smart_btn,
        win.palette,
    )

    win.installer_clean_combo = win._make_combo()
    win.installer_clean_combo.setFixedWidth(232)
    win.installer_clean_combo.addItem("Manual only", 0)
    win.installer_clean_combo.addItem("Ask on launch (30d+ old)", 30)
    win.installer_clean_combo.addItem("Ask on launch (60d+ old)", 60)
    c_idx = win.installer_clean_combo.findData(win.config.auto_clean_installers_days)
    if c_idx >= 0:
        win.installer_clean_combo.setCurrentIndex(c_idx)
    rt2 = SettingRow(
        "Old installer prompt",
        "Checks Tools & Installers on launch and asks permission before sending old files to Trash.",
        win.installer_clean_combo,
        win.palette,
    )

    clean_now_btn = QPushButton("Review 30d+ installers")
    clean_now_btn.setObjectName("OutlinedBtn")
    clean_now_btn.setCursor(Qt.CursorShape.PointingHandCursor)
    clean_now_btn.clicked.connect(win._clean_installers_now)
    rt3 = SettingRow(
        "Safe Trash hygiene (no permanent delete)",
        "Never deletes anything automatically or permanently — approved items go to OS Trash.",
        clean_now_btn,
        win.palette,
    )

    dup_btn = QPushButton("Scan duplicates")
    dup_btn.setObjectName("OutlinedBtn")
    dup_btn.setCursor(Qt.CursorShape.PointingHandCursor)
    dup_btn.clicked.connect(win._review_global_duplicates)
    rt4 = SettingRow(
        "Duplicate Radar",
        "Find exact SHA-256 duplicate copies across sorted folders and safely move extras to OS Trash.",
        dup_btn,
        win.palette,
        is_last=True,
    )

    for row in (rt1, rt2, rt3, rt4):
        t_lay.addWidget(row)
        win._setting_rows.append(row)
    b_lay.addWidget(tools_sheet)

    b_lay.addWidget(_section_hdr("CUSTOM PATHS & THRESHOLDS"))
    custom_sheet = QFrame()
    custom_sheet.setObjectName("SurfaceSheet")
    c_lay = QVBoxLayout(custom_sheet)
    c_lay.setContentsMargins(0, 0, 0, 0)
    c_lay.setSpacing(0)

    win.confirm_thresh_combo = win._make_combo()
    win.confirm_thresh_combo.setFixedWidth(232)
    win.confirm_thresh_combo.addItem("Always ask before organizing", 1)
    win.confirm_thresh_combo.addItem("Ask for 10+ files", 10)
    win.confirm_thresh_combo.addItem("Ask for 15+ files", 15)
    win.confirm_thresh_combo.addItem("Ask for 25+ files", 25)
    win.confirm_thresh_combo.addItem("Ask for 50+ files", 50)
    ct_idx = win.confirm_thresh_combo.findData(win.config.confirm_large_batch_threshold)
    if ct_idx >= 0:
        win.confirm_thresh_combo.setCurrentIndex(ct_idx)
    rc1 = SettingRow(
        "Batch confirmation threshold",
        "Ask confirmation before organizing batches above this size.",
        win.confirm_thresh_combo,
        win.palette,
    )

    win.screenshots_dir_input = QLineEdit(win.config.screenshots_folder)
    win.screenshots_dir_input.setFixedSize(210, 32)
    rc2 = SettingRow(
        "Screenshots folder name",
        "Destination folder created for detected screen captures.",
        win.screenshots_dir_input,
        win.palette,
    )

    win.pdfs_dir_input = QLineEdit(win.config.pdfs_folder)
    win.pdfs_dir_input.setFixedSize(210, 32)
    rc3 = SettingRow(
        "PDFs folder name",
        "Root folder holding content-sorted PDF subfolders.",
        win.pdfs_dir_input,
        win.palette,
    )

    win.other_dir_input = QLineEdit(win.config.other_folder)
    win.other_dir_input.setFixedSize(210, 32)
    win.other_dir_input.setPlaceholderText("Leave empty to keep in root")
    rc4 = SettingRow(
        "Unmatched files folder",
        "Optional folder for unrecognized extensions (blank leaves them untouched).",
        win.other_dir_input,
        win.palette,
    )

    win.ignore_patterns_input = QLineEdit(", ".join(win.config.ignore_filenames))
    win.ignore_patterns_input.setFixedSize(232, 32)
    win.ignore_patterns_input.setPlaceholderText("e.g. *.tmp, *draft*")
    rc5 = SettingRow(
        "Ignore filename patterns",
        "Comma-separated filenames or wildcards skipped across all folders.",
        win.ignore_patterns_input,
        win.palette,
        is_last=True,
    )

    for row in (rc1, rc2, rc3, rc4, rc5):
        c_lay.addWidget(row)
        win._setting_rows.append(row)
    b_lay.addWidget(custom_sheet)

    b_lay.addWidget(_section_hdr("KEYBOARD SHORTCUTS"))
    sc_sheet = QFrame()
    sc_sheet.setObjectName("SurfaceSheet")
    sc_lay = QHBoxLayout(sc_sheet)
    sc_lay.setContentsMargins(18, 12, 18, 12)
    sc_lbl = QLabel(shortcuts_summary())
    sc_lbl.setObjectName("SettingDesc")
    sc_lbl.setWordWrap(True)
    sc_lay.addWidget(sc_lbl)
    b_lay.addWidget(sc_sheet)
    b_lay.addStretch()

    scroll.setWidget(body)
    outer.addWidget(scroll, stretch=1)

    # Auto-save all settings immediately on interaction
    win.sw_auto_watch.toggled.connect(lambda _v: win._save_settings(toast_text="Auto-sort updated"))
    win.org_mode_combo.activated.connect(lambda _i: win._save_settings(toast_text="Organization mode updated"))
    win.sw_safe_mode.toggled.connect(lambda _v: win._save_settings(toast_text="Safe mode updated"))
    win.sw_nested_category_folders.toggled.connect(
        lambda _v: win._save_settings(toast_text="Nested folder structure updated")
    )
    win.sw_pro_categories.toggled.connect(win._on_pro_categories_toggled)
    win.sw_smart_rename.toggled.connect(lambda _v: win._save_settings(toast_text="Smart PDF rename updated"))
    win.sw_startup_org.toggled.connect(lambda _v: win._save_settings(toast_text="Launch preference updated"))
    win.sw_autostart.toggled.connect(lambda _v: win._save_settings(toast_text="Login startup updated"))
    win.sw_auto_updates.toggled.connect(lambda _v: win._save_settings(toast_text="Update preference saved"))
    win.sw_ocr.toggled.connect(lambda _v: win._save_settings(toast_text="OCR preference updated"))
    win.sw_ollama.toggled.connect(lambda _v: win._save_settings(toast_text="Ollama fallback updated"))
    win.sw_ai_nesting.toggled.connect(lambda _v: win._save_settings(toast_text="Smart AI nesting updated"))
    win.sw_ai_rename.toggled.connect(lambda _v: win._save_settings(toast_text="AI smart rename updated"))
    win.ai_depth_combo.activated.connect(lambda _i: win._save_settings(toast_text="Nested folder depth updated"))
    win.dup_combo.activated.connect(lambda _i: win._save_settings(toast_text="Duplicate policy updated"))
    win.restore_prot_combo.activated.connect(lambda _i: win._save_settings(toast_text="Restoration protection updated"))
    win.history_retention_combo.activated.connect(lambda _i: win._save_settings(toast_text="History retention updated"))
    win.theme_combo.activated.connect(lambda _i: win._save_settings(toast_text="Theme updated"))
    win.installer_clean_combo.activated.connect(
        lambda _i: win._save_settings(toast_text="Installer cleanup updated")
    )
    win.confirm_thresh_combo.activated.connect(
        lambda _i: win._save_settings(toast_text="Confirmation threshold updated")
    )
    win.ollama_url_input.editingFinished.connect(lambda: win._save_settings(toast_text="Ollama URL saved"))
    win.ollama_model_input.editingFinished.connect(lambda: win._save_settings(toast_text="Ollama model saved"))
    win.screenshots_dir_input.editingFinished.connect(lambda: win._save_settings(toast_text="Folder name updated"))
    win.pdfs_dir_input.editingFinished.connect(lambda: win._save_settings(toast_text="Folder name updated"))
    win.other_dir_input.editingFinished.connect(lambda: win._save_settings(toast_text="Unmatched folder updated"))
    win.ignore_patterns_input.editingFinished.connect(lambda: win._save_settings(toast_text="Ignore patterns saved"))
    win.user_name_input.editingFinished.connect(lambda: win._save_settings(toast_text="Profile name updated"))
    win.coffee_url_input.editingFinished.connect(lambda: win._save_settings(toast_text="Support link saved"))
    return page
