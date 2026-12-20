"""Searchable 13-section Settings page for DropSort."""

from __future__ import annotations

import sys
from typing import TYPE_CHECKING, Dict, List, Tuple

from PySide6.QtCore import QSize, Qt
from PySide6.QtWidgets import (
    QFrame,
    QHBoxLayout,
    QLabel,
    QLineEdit,
    QProgressBar,
    QPushButton,
    QScrollArea,
    QStackedWidget,
    QVBoxLayout,
    QWidget,
)

from dropsort import __app_name__, __creators__, __version__
from dropsort.extension_registry import get_extension_registry
from dropsort.settings_service import LOCAL_MODEL_PRESETS, recommend_local_model_for_hardware
from dropsort.ui.avatars import AVATAR_SPECS, render_cartoon_avatar_icon
from dropsort.ui.shortcuts import SHORTCUT_DESCRIPTIONS, shortcut_label, shortcuts_summary
from dropsort.ui.widgets import CollapsiblePanel, HintBadgeButton, MaterialSwitch, ModePresetCard, SettingRow

if TYPE_CHECKING:
    from dropsort.ui.main_window import DropSortMainWindow


SETTINGS_SECTION_SPECS: List[Tuple[str, str, str]] = [
    ("general", "General", "startup tray window background launch watch"),
    ("appearance", "Profile & Appearance", "theme dark light system font text size scale density avatar name motion"),
    ("folders", "Watched Folders", "folders paths downloads desktop documents safe mode smart folder"),
    ("organization", "Sorting", "organization mode duplicates rename nested subfolders depth extensions file types custom rules ignore"),
    ("ai_ocr", "AI & Text Recognition", "ai ocr ollama llama model tesseract scan scanned local endpoint language pages"),
    ("notifications", "Notifications", "popup toast alert quiet hours dnd silent sound group"),
    ("privacy", "Privacy & Safety", "local only remote index purge redact paths protection retention trash"),
    ("memory", "Memory", "sunny remember forget personal people places projects preferences routines"),
    ("performance", "Performance", "cpu memory workers threads cache disk space guard stability compact"),
    ("backup", "Backup & Restore", "backup restore snapshot zip reset factory checkpoint import export"),
    ("shortcuts", "Keyboard Shortcuts", "keybinding hotkey cmd ctrl undo find organize preview"),
    ("health", "Diagnostics", "system health status logs export health watcher sqlite disk ocr"),
    ("about", "About & Updates", "version github release channel beta stable updates license"),
]


def _build_section_scroll(
    rows: List[SettingRow],
    extra_widgets: List[QWidget] | None = None,
    advanced_rows: List[SettingRow] | None = None,
    advanced_panel: CollapsiblePanel | None = None,
    top_widgets: List[QWidget] | None = None,
) -> QWidget:
    scroll = QScrollArea()
    scroll.setWidgetResizable(True)
    scroll.setHorizontalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOff)
    body = QWidget()
    body.setObjectName("ScrollContainer")
    lay = QVBoxLayout(body)
    lay.setContentsMargins(0, 2, 8, 16)
    lay.setSpacing(12)

    for tw in top_widgets or []:
        lay.addWidget(tw)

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

    if advanced_panel is not None and advanced_rows:
        for i, row in enumerate(advanced_rows):
            row.setProperty("is_last", i == len(advanced_rows) - 1)
            advanced_panel.content_layout.addWidget(row)
        lay.addWidget(advanced_panel)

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
    win.settings_search_input.setPlaceholderText("Search settings")
    win.settings_search_input.setClearButtonEnabled(True)
    win.settings_search_input.textChanged.connect(win._filter_settings_search)
    tb_lay.addWidget(win.settings_search_input, stretch=1)

    win.settings_search_count_lbl = QLabel("13 sections")
    win.settings_search_count_lbl.setObjectName("SettingDesc")
    tb_lay.addWidget(win.settings_search_count_lbl)

    reset_sec_btn = QPushButton("Reset section…")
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
    win._settings_collapsible_map: Dict[int, List[Tuple[CollapsiblePanel, List[Tuple[SettingRow, str]]]]] = {}
    win._settings_adv_indices = (8, 9, 10, 11)
    win._settings_adv_nav_expanded = False
    win._settings_adv_user_toggled = False

    win._settings_adv_nav_toggle = QPushButton("▸  Advanced")
    win._settings_adv_nav_toggle.setCursor(Qt.CursorShape.PointingHandCursor)
    win._settings_adv_nav_toggle.setFocusPolicy(Qt.FocusPolicy.TabFocus)
    win._settings_adv_nav_toggle.clicked.connect(
        lambda: win._set_settings_advanced_nav_expanded(
            not getattr(win, "_settings_adv_nav_expanded", False), user_triggered=True
        )
    )
    win._settings_adv_nav_container = QWidget()
    adv_nav_lay = QVBoxLayout(win._settings_adv_nav_container)
    adv_nav_lay.setContentsMargins(0, 0, 0, 0)
    adv_nav_lay.setSpacing(4)
    win._settings_adv_nav_container.setVisible(False)

    for idx, (_key, title, _kw) in enumerate(SETTINGS_SECTION_SPECS):
        if idx == 8:
            nav_lay.addSpacing(6)
            nav_lay.addWidget(win._settings_adv_nav_toggle)
            nav_lay.addWidget(win._settings_adv_nav_container)
        btn = QPushButton(title.replace("&", "&&"))  # "&" is a mnemonic marker in Qt
        btn.setObjectName("SubTabBtn")
        btn.setToolTip(title)
        btn.setCursor(Qt.CursorShape.PointingHandCursor)
        # Tab-only focus: the focus ring shows for keyboard users, not after a click
        btn.setFocusPolicy(Qt.FocusPolicy.TabFocus)
        btn.setProperty("active", "false")
        btn.setAccessibleName(title)
        btn.clicked.connect(lambda _c=False, i=idx: win._switch_settings_section(i))
        if idx in win._settings_adv_indices:
            adv_nav_lay.addWidget(btn)
        else:
            nav_lay.addWidget(btn)
        win.settings_nav_buttons.append(btn)
    win._style_settings_adv_nav_toggle()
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
    preset_row_wrap = QWidget()
    pr_lay = QHBoxLayout(preset_row_wrap)
    pr_lay.setContentsMargins(0, 0, 0, 0)
    pr_lay.setSpacing(10)
    win._preset_cards = {}
    for pkey, ptitle, psub in (
        ("careful", "Careful", "Holds unsure files, protects Desktop & Documents, asks on big batches."),
        ("autopilot", "Autopilot", "Sorts new downloads automatically and quietly in the background."),
        ("deep_tidy", "Deep Tidy", "Uses local AI for smart topic subfolders and file renaming."),
    ):
        card = ModePresetCard(pkey, ptitle, psub, win.palette)
        card.clicked.connect(win._apply_behavior_preset)
        pr_lay.addWidget(card, stretch=1)
        win._preset_cards[pkey] = card

    sec0_rows: List[SettingRow] = []
    win.sw_auto_watch = MaterialSwitch(win.config.auto_watch, win.palette)
    _add_row(0, sec0_rows, "Sort new files automatically", "Watch your folders and sort new files as soon as they finish downloading.", win.sw_auto_watch, "watcher background monitor")

    win.sw_startup_org = MaterialSwitch(win.config.organize_on_startup, win.palette)
    _add_row(0, sec0_rows, "Sort when DropSort opens", "Sort any files that arrived while DropSort was closed.", win.sw_startup_org, "launch startup")

    autostart_ctrl = QWidget()
    autostart_h = QHBoxLayout(autostart_ctrl)
    autostart_h.setContentsMargins(0, 0, 0, 0)
    autostart_h.setSpacing(10)
    win.autostart_status_lbl = QLabel("")
    win.autostart_status_lbl.setObjectName("SettingDesc")
    win.autostart_status_lbl.setAlignment(Qt.AlignmentFlag.AlignRight | Qt.AlignmentFlag.AlignVCenter)
    win.autostart_repair_btn = QPushButton("Fix")
    win.autostart_repair_btn.setObjectName("OutlinedBtn")
    win.autostart_repair_btn.setCursor(Qt.CursorShape.PointingHandCursor)
    win.autostart_repair_btn.setVisible(False)
    win.autostart_repair_btn.clicked.connect(win._repair_autostart)
    win.sw_autostart = MaterialSwitch(win.config.start_at_login, win.palette)
    autostart_h.addWidget(win.autostart_status_lbl)
    autostart_h.addWidget(win.autostart_repair_btn)
    autostart_h.addWidget(win.sw_autostart)
    _add_row(0, sec0_rows, "Open at login", "Start DropSort in the menu bar or system tray when you sign in.", autostart_ctrl, "autostart login boot")

    win.sw_launch_tray = MaterialSwitch(getattr(win.config, "launch_in_tray", False), win.palette)
    _add_row(0, sec0_rows, "Start hidden", "Open in the menu bar or system tray without showing the window.", win.sw_launch_tray, "tray hidden silent launch")

    win.sw_minimize_tray = MaterialSwitch(getattr(win.config, "minimize_to_tray", True), win.palette)
    _add_row(0, sec0_rows, "Keep running when closed", "Closing the window keeps DropSort running in the menu bar or system tray.", win.sw_minimize_tray, "close tray minimize")

    win.sw_floating_folder = MaterialSwitch(getattr(win.config, "floating_folder_enabled", False), win.palette)
    _add_row(0, sec0_rows, "Floating Folder Agent", "Show Sunny on your desktop. Click the tile to talk or type. Drop files on it to sort (off by default).", win.sw_floating_folder, "floating folder desktop agent drop enable disable sunny")

    voice_ctrl = QWidget()
    vc_h = QHBoxLayout(voice_ctrl)
    vc_h.setContentsMargins(0, 0, 0, 0)
    vc_h.setSpacing(8)
    win.voice_pack_status_lbl = QLabel("")
    win.voice_pack_status_lbl.setObjectName("SettingDesc")
    win.voice_pack_bar = QProgressBar()
    win.voice_pack_bar.setFixedSize(76, 6)
    win.voice_pack_bar.setTextVisible(False)
    win.voice_pack_bar.setVisible(False)
    win.voice_pack_restart_btn = QPushButton("Restart")
    win.voice_pack_restart_btn.setObjectName("OutlinedBtn")
    win.voice_pack_restart_btn.setCursor(Qt.CursorShape.PointingHandCursor)
    win.voice_pack_restart_btn.setVisible(False)
    win.voice_pack_restart_btn.clicked.connect(win._relaunch_app)
    win.sw_voice_agent = MaterialSwitch(getattr(win.config, "voice_agent_enabled", False), win.palette)
    vc_h.addWidget(win.voice_pack_status_lbl)
    vc_h.addWidget(win.voice_pack_bar)
    vc_h.addWidget(win.voice_pack_restart_btn)
    vc_h.addWidget(win.sw_voice_agent)
    _add_row(0, sec0_rows, "Enable Voice Agent ('drop …')", "Say “drop” or “Hey Sunny” followed by a request, for example “Hey Sunny, find the Stripe invoice”. Speech is processed on this device.", voice_ctrl, "voice agent speech wake drop mic enable disable")

    win.sw_voice_replies = MaterialSwitch(getattr(win.config, "voice_replies_enabled", True), win.palette)
    _add_row(0, sec0_rows, "Spoken replies", "Read replies aloud using the system voice. The microphone is ignored while DropSort is speaking.", win.sw_voice_replies, "voice speak reply tts talk back sound")
    win.sw_voice_followup = MaterialSwitch(getattr(win.config, "voice_followup_enabled", True), win.palette)
    _add_row(0, sec0_rows, "Follow-up without wake word", "For a few seconds after Sunny answers, say a follow-up (“edit it”, “add React”) without “drop”. Only real requests count; chatter is ignored.", win.sw_voice_followup, "follow up conversation wake word drop sunny continue")
    win.voice_pause_combo = win._make_combo()
    win.voice_pause_combo.setFixedWidth(220)
    for plabel, secs in (("Short (1 second)", 1.0), ("Normal (1.5 seconds)", 1.5), ("Long (2.2 seconds)", 2.2), ("Very long (3 seconds)", 3.0)):
        win.voice_pause_combo.addItem(plabel, secs)
    _vp = float(getattr(win.config, "voice_pause_secs", 1.5) or 1.5)
    win.voice_pause_combo.setCurrentIndex(win.voice_pause_combo.findData(_vp) if win.voice_pause_combo.findData(_vp) >= 0 else 1)
    _add_row(0, sec0_rows, "Wait before answering", "How long Sunny waits after you stop talking. Choose Long if Sunny answers before you've finished.", win.voice_pause_combo, "pause wait finish sentence interrupt cut off listening speech end")
    if sys.platform == "darwin":
        from dropsort.agent.tts import list_mac_voices, voice_quality

        win.agent_voice_combo = win._make_combo()
        win.agent_voice_combo.setFixedWidth(240)
        win.agent_voice_combo.addItem("Automatic (most natural)", "")
        tiers = {4: " · Premium", 3: " · Enhanced"}
        for vname, vloc in sorted(list_mac_voices(), key=lambda v: (-voice_quality(v[0]), v[0])):
            q = voice_quality(vname)
            if q > 0:
                region = vloc.replace("_", "-").split("-")[-1]
                win.agent_voice_combo.addItem(f"{vname.split(' (')[0]} ({region}){tiers.get(q, '')}", vname)
        vi = win.agent_voice_combo.findData(str(getattr(win.config, "agent_voice", "") or ""))
        win.agent_voice_combo.setCurrentIndex(vi if vi >= 0 else 0)
        win.agent_voice_combo.activated.connect(lambda _i: win._preview_agent_voice())
        _add_row(0, sec0_rows, "Sunny's voice", "The voice used for spoken replies. Premium and Enhanced voices sound the most natural.", win.agent_voice_combo, "voice speech tts natural human sound sunny")
        win.get_voices_btn = QPushButton("Get Natural Voices")
        win.get_voices_btn.setObjectName("OutlinedBtn")
        win.get_voices_btn.setCursor(Qt.CursorShape.PointingHandCursor)
        win.get_voices_btn.clicked.connect(win._open_voice_downloads)
        _add_row(0, sec0_rows, "More natural voices", "Download a Premium voice such as Ava, Zoe or Isha in System Settings › Accessibility › Spoken Content › System Voice › Manage Voices. Sunny picks it up automatically.", win.get_voices_btn, "download premium enhanced voice natural siri")

    win.sw_agent_local_ai = MaterialSwitch(getattr(win.config, "agent_local_ai", True), win.palette)
    _add_row(0, sec0_rows, "Smart understanding", "When a request isn't a known command, ask the local AI model (Ollama) on this computer to understand it and answer naturally.", win.sw_agent_local_ai, "ollama local ai smart understanding agent llm natural")
    if sys.platform == "darwin":
        win.sw_agent_apple_apps = MaterialSwitch(getattr(win.config, "agent_use_apple_apps", True), win.palette)
        _add_row(0, sec0_rows, "Use Reminders, Calendar and Notes", "Sunny adds and reads reminders, events and notes in Apple's apps on this Mac. Off: they're kept inside DropSort.", win.sw_agent_apple_apps, "reminders calendar notes apple everyday schedule")
    win.sw_agent_smart_index = MaterialSwitch(getattr(win.config, "agent_smart_index", True), win.palette)
    _add_row(0, sec0_rows, "Understand images and documents", "Describe photos and index document text with local AI models (Ollama on this computer), so you can ask for “the photo of my car” or “the letter about my insurance”.", win.sw_agent_smart_index, "vision image photo describe semantic meaning embed index search local ai")
    win.sw_agent_confirm = MaterialSwitch(getattr(win.config, "agent_confirm_risky", True), win.palette)
    win.sw_agent_hotkey = MaterialSwitch(getattr(win.config, "agent_global_hotkey", True), win.palette)
    _add_row(0, sec0_rows, "Talk hotkey (Ctrl+Shift+Space)", "Press Ctrl+Shift+Space in any app, then speak. No wake word needed. Recommended in noisy rooms.", win.sw_agent_hotkey, "hotkey push to talk shortcut global agent voice")

    win.sw_agent_recap = MaterialSwitch(getattr(win.config, "agent_weekly_recap", True), win.palette)
    _add_row(0, sec0_rows, "Weekly recap", "Show a summary of the past week every Monday, with cleanup suggestions.", win.sw_agent_recap, "weekly recap summary report agent")

    _add_row(0, sec0_rows, "Ask before moving files", "Confirm before the agent moves files, creates bundles or adds rules. Moving to the Trash always asks.", win.sw_agent_confirm, "agent confirm ask move rule safety")

    win.sw_remember_geometry = MaterialSwitch(getattr(win.config, "remember_window_geometry", True), win.palette)
    _add_row(0, sec0_rows, "Remember window size", "Reopen DropSort at the size you last used.", win.sw_remember_geometry, "window size geometry")

    win.default_page_combo = win._make_combo()
    win.default_page_combo.setFixedWidth(220)
    for pidx, plabel in ((0, "Latest"), (1, "Preview"), (2, "History"), (3, "Analytics"), (4, "Rules"), (5, "Settings")):
        win.default_page_combo.addItem(plabel, pidx)
    dp_idx = win.default_page_combo.findData(int(getattr(win.config, "default_opening_page", 0)))
    if dp_idx >= 0:
        win.default_page_combo.setCurrentIndex(dp_idx)
    _add_row(0, sec0_rows, "Start page", "The page shown when DropSort opens.", win.default_page_combo, "start page view tab", is_last=True)

    win._switches.extend([win.sw_auto_watch, win.sw_startup_org, win.sw_autostart, win.sw_launch_tray, win.sw_minimize_tray, win.sw_floating_folder, win.sw_voice_agent, win.sw_voice_replies, win.sw_voice_followup, win.sw_agent_local_ai, *( [win.sw_agent_apple_apps] if hasattr(win, 'sw_agent_apple_apps') else [] ), win.sw_agent_smart_index, win.sw_agent_confirm, win.sw_agent_hotkey, win.sw_agent_recap, win.sw_remember_geometry])
    win.settings_stack.addWidget(_build_section_scroll(sec0_rows, top_widgets=[preset_row_wrap]))
    win._sync_settings_preset_cards()

    # =========================================================================
    # 1. PROFILE & APPEARANCE
    # =========================================================================
    sec1_rows: List[SettingRow] = []
    win.user_name_input = QLineEdit(win.config.user_name)
    win.user_name_input.setFixedSize(232, 32)
    win.user_name_input.setPlaceholderText("Your name")
    _add_row(1, sec1_rows, "Display name", "Shown in the sidebar and in notifications.", win.user_name_input, "profile name user")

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
    _add_row(1, sec1_rows, "Avatar", "The picture shown in the sidebar and in notifications.", av_ctrl, "avatar icon portrait")

    win.theme_combo = win._make_combo()
    win.theme_combo.setFixedWidth(232)
    win.theme_combo.addItem("Light", "light")
    win.theme_combo.addItem("Dark", "dark")
    win.theme_combo.addItem("Match system", "system")
    t_idx = win.theme_combo.findData(win.config.theme)
    if t_idx >= 0:
        win.theme_combo.setCurrentIndex(t_idx)
    _add_row(1, sec1_rows, "Theme", "Use a light or dark look, or follow your system setting.", win.theme_combo, "dark light system theme")

    win.text_scale_combo = win._make_combo()
    win.text_scale_combo.setFixedWidth(200)
    for pct, lbl in ((90, "Small (90%)"), (100, "Default (100%)"), (110, "Large (110%)"), (120, "Larger (120%)")):
        win.text_scale_combo.addItem(lbl, pct)
    ts_idx = win.text_scale_combo.findData(int(getattr(win.config, "text_scale_pct", 100)))
    if ts_idx >= 0:
        win.text_scale_combo.setCurrentIndex(ts_idx)
    _add_row(1, sec1_rows, "Text size", "Text adjusts to your screen automatically. Make it smaller or larger here.", win.text_scale_combo, "font size zoom accessibility")

    win.density_combo = win._make_combo()
    win.density_combo.setFixedWidth(200)
    win.density_combo.addItem("Comfortable", "comfortable")
    win.density_combo.addItem("Compact", "compact")
    dn_idx = win.density_combo.findData(getattr(win.config, "display_density", "comfortable"))
    if dn_idx >= 0:
        win.density_combo.setCurrentIndex(dn_idx)
    _add_row(1, sec1_rows, "List density", "Comfortable adds more space between rows. Compact fits more on screen.", win.density_combo, "spacing padding density")

    win.sw_reduce_animations = MaterialSwitch(getattr(win.config, "reduce_animations", False), win.palette)
    _add_row(1, sec1_rows, "Reduce motion", "Turn off page transitions and other animations.", win.sw_reduce_animations, "motion accessibility animation", is_last=True)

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
    # Support / "Buy coffee" row is hidden for now; its widgets stay so settings still save.
    coffee_ctrl.setParent(win)  # keep it alive (Qt owns it) while hidden
    coffee_ctrl.hide()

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
    choose_dirs_btn = QPushButton("Choose folders…")
    choose_dirs_btn.setObjectName("OutlinedBtn")
    choose_dirs_btn.setCursor(Qt.CursorShape.PointingHandCursor)
    choose_dirs_btn.clicked.connect(win._reopen_folder_picker)
    dir_h.addWidget(win.watch_dirs_summary)
    dir_h.addWidget(choose_dirs_btn)
    _add_row(2, sec2_rows, "Watched folders", "DropSort watches these folders and sorts new files in them.", dir_ctrl, "downloads desktop directories")

    win.sw_safe_mode = MaterialSwitch(win.config.safe_desktop_documents_mode, win.palette)
    _add_row(2, sec2_rows, "Protect Desktop and Documents", "In these folders, only media, PDFs, and installers are sorted. Notes, code, and other personal files stay where they are.", win.sw_safe_mode, "safe protect desktop documents")

    smart_btn = QPushButton("Create view")
    smart_btn.setObjectName("OutlinedBtn")
    smart_btn.setCursor(Qt.CursorShape.PointingHandCursor)
    smart_btn.clicked.connect(win._create_smart_folder)
    _add_row(2, sec2_rows, "Recently sorted view", "Add a Finder or File Explorer view that lists recently sorted files, newest first.", smart_btn, "finder explorer smart folder", is_last=True)

    win._switches.append(win.sw_safe_mode)
    win.settings_stack.addWidget(_build_section_scroll(sec2_rows))

    # =========================================================================
    # 3. ORGANIZATION
    # =========================================================================
    sec3_rows: List[SettingRow] = []
    sec3_adv_rows: List[SettingRow] = []
    win.org_mode_combo = win._make_combo()
    win.org_mode_combo.setFixedWidth(250)
    win.org_mode_combo.addItem("Smart review (recommended)", "smart_review")
    win.org_mode_combo.addItem("Automatic", "automatic")
    win.org_mode_combo.addItem("Ask every time", "manual")
    om_idx = win.org_mode_combo.findData(getattr(win.config, "organization_mode", "smart_review"))
    if om_idx >= 0:
        win.org_mode_combo.setCurrentIndex(om_idx)
    _add_row(3, sec3_rows, "Sorting mode", "Auto-sort confident matches, hold unsure ones for review, or ask every time.", win.org_mode_combo, "smart review automatic manual")

    win.sw_nested_category_folders = MaterialSwitch(win.config.nested_category_folders, win.palette)
    _add_row(3, sec3_rows, "Use subfolders", "Sort files into topic subfolders like Documents/Spreadsheets.", win.sw_nested_category_folders, "subfolders taxonomy nested")

    win.dup_combo = win._make_combo()
    win.dup_combo.setFixedWidth(232)
    win.dup_combo.addItem("Keep both (adds a number)", "rename")
    win.dup_combo.addItem("Skip identical copies", "skip_exact")
    idx = win.dup_combo.findData(win.config.duplicate_policy)
    if idx >= 0:
        win.dup_combo.setCurrentIndex(idx)
    _add_row(3, sec3_rows, "When a file already exists", "Choose whether duplicates are numbered or skipped.", win.dup_combo, "duplicate collision sha256")

    win.browser_link_combo = win._make_combo()
    win.browser_link_combo.setFixedWidth(160)
    win.browser_link_combo.addItem("For 1 hour", 1)
    win.browser_link_combo.addItem("For 1 day", 24)
    win.browser_link_combo.addItem("For 1 week", 168)
    win.browser_link_combo.addItem("Off", 0)
    bl_idx = win.browser_link_combo.findData(int(getattr(win.config, "browser_link_hours", 1)))
    win.browser_link_combo.setCurrentIndex(bl_idx if bl_idx >= 0 else 0)
    _add_row(
        3, sec3_rows, "Keep browser downloads openable",
        "Keep recent downloads clickable directly from your browser bar.",
        win.browser_link_combo, "chrome safari edge firefox browser download open link shortcut alias",
    )

    win.sw_smart_rename = MaterialSwitch(win.config.smart_pdf_rename, win.palette)
    _add_row(3, sec3_rows, "Rename generic PDF names", "Use a document's internal title instead of generic names like doc(1).pdf.", win.sw_smart_rename, "rename pdf title")

    win.confirm_thresh_combo = win._make_combo()
    win.confirm_thresh_combo.setFixedWidth(232)
    for val, lbl in ((1, "Always ask"), (10, "10 or more files"), (15, "15 or more files"), (25, "25 or more files"), (50, "50 or more files")):
        win.confirm_thresh_combo.addItem(lbl, val)
    ct_idx = win.confirm_thresh_combo.findData(win.config.confirm_large_batch_threshold)
    if ct_idx >= 0:
        win.confirm_thresh_combo.setCurrentIndex(ct_idx)
    _add_row(3, sec3_rows, "Confirm large batches", "Ask before sorting many files at once.", win.confirm_thresh_combo, "confirm prompt batch")

    win.confirm_large_file_combo = win._make_combo()
    win.confirm_large_file_combo.setFixedWidth(232)
    for mb, lbl in ((0, "Never ask"), (250, "250 MB or larger"), (500, "500 MB or larger"), (1024, "1 GB or larger"), (2048, "2 GB or larger")):
        win.confirm_large_file_combo.addItem(lbl, mb)
    lf_idx = win.confirm_large_file_combo.findData(int(getattr(win.config, "confirm_large_file_mb", 1024)))
    if lf_idx >= 0:
        win.confirm_large_file_combo.setCurrentIndex(lf_idx)
    _add_row(3, sec3_adv_rows, "Confirm large files", "Ask before moving single oversized files.", win.confirm_large_file_combo, "large file iso gigabyte size")

    win.screenshots_dir_input = QLineEdit(win.config.screenshots_folder)
    win.screenshots_dir_input.setFixedSize(210, 32)
    _add_row(3, sec3_adv_rows, "Screenshots folder", "Destination folder name for screenshots.", win.screenshots_dir_input, "screenshots destination")

    win.pdfs_dir_input = QLineEdit(win.config.pdfs_folder)
    win.pdfs_dir_input.setFixedSize(210, 32)
    _add_row(3, sec3_adv_rows, "PDFs folder", "Destination folder name for PDF documents.", win.pdfs_dir_input, "pdfs destination")

    win.other_dir_input = QLineEdit(win.config.other_folder)
    win.other_dir_input.setFixedSize(210, 32)
    win.other_dir_input.setPlaceholderText("Leave blank to skip")
    _add_row(3, sec3_adv_rows, "Folder for other files", "Optional folder for unrecognized files.", win.other_dir_input, "unmatched other")

    win.ignore_patterns_input = QLineEdit(", ".join(win.config.ignore_filenames))
    win.ignore_patterns_input.setFixedSize(232, 32)
    win.ignore_patterns_input.setPlaceholderText("e.g. *.tmp, *draft*")
    _add_row(3, sec3_adv_rows, "Never move files named", "Comma-separated wildcard patterns left untouched.", win.ignore_patterns_input, "ignore exclude wildcard")

    ign_ctrl = QWidget()
    ign_h = QHBoxLayout(ign_ctrl)
    ign_h.setContentsMargins(0, 0, 0, 0)
    ign_h.setSpacing(10)
    win.ignored_lbl = QLabel(f"{len(win.config.ignore_filenames)} ignored")
    win.ignored_lbl.setAlignment(Qt.AlignmentFlag.AlignRight | Qt.AlignmentFlag.AlignVCenter)
    clear_ign_btn = QPushButton("Clear list")
    clear_ign_btn.setObjectName("OutlinedBtn")
    clear_ign_btn.setCursor(Qt.CursorShape.PointingHandCursor)
    clear_ign_btn.clicked.connect(win._clear_ignored_files)
    ign_h.addWidget(win.ignored_lbl)
    ign_h.addWidget(clear_ign_btn)
    _add_row(3, sec3_adv_rows, "Ignored files", "Clear files you skipped in Preview.", ign_ctrl, "clear ignored")

    reg = get_extension_registry()
    pro_enabled = any(win.config.is_category_enabled(cid) for cid in reg.professional_category_ids)
    win.sw_pro_categories = MaterialSwitch(pro_enabled, win.palette)
    _add_row(3, sec3_adv_rows, "Specialist file types", f"Enable {len(reg.extensions)} formats including design, finance, scientific, and developer files.", win.sw_pro_categories, "extension database formats")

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
    _add_row(3, sec3_adv_rows, "Custom file types", "Route any custom file extension to a folder.", cust_ctrl, "custom extension", is_last=True)

    sec3_adv_panel = CollapsiblePanel(
        "Folder names & custom file types",
        win.palette,
        subtitle="8 advanced sorting options",
        expanded=False,
    )
    win._collapsible_panels.append(sec3_adv_panel)
    win._settings_collapsible_map.setdefault(3, []).append(
        (sec3_adv_panel, win._settings_section_rows[3][-len(sec3_adv_rows):])
    )
    win._switches.extend([win.sw_nested_category_folders, win.sw_smart_rename, win.sw_pro_categories])
    win.settings_stack.addWidget(_build_section_scroll(sec3_rows, advanced_rows=sec3_adv_rows, advanced_panel=sec3_adv_panel))

    # =========================================================================
    # 4. AI & OCR
    # =========================================================================
    ai_status_sheet = QFrame()
    ai_status_sheet.setObjectName("SurfaceSheet")
    ass_outer = QVBoxLayout(ai_status_sheet)
    ass_outer.setContentsMargins(16, 12, 16, 12)
    ass_outer.setSpacing(8)
    ass_lay = QHBoxLayout()
    ass_lay.setContentsMargins(0, 0, 0, 0)
    ass_lay.setSpacing(10)
    win.ai_ocr_live_status_lbl = QLabel("Checking local AI and text reader…")
    win.ai_ocr_live_status_lbl.setWordWrap(True)
    win.ai_ocr_live_status_lbl.setObjectName("SettingDesc")
    ai_hint_btn = HintBadgeButton(
        "Local AI & Privacy",
        "AI and text reading stay completely on this computer unless you allow another server.",
        win.palette,
    )
    win._hint_badges.append(ai_hint_btn)
    ass_lay.addWidget(ai_hint_btn)
    ass_lay.addWidget(win.ai_ocr_live_status_lbl, stretch=1)
    ai_probe_btn = QPushButton("Check again")
    ai_probe_btn.setObjectName("OutlinedBtn")
    ai_probe_btn.clicked.connect(win._refresh_ai_ocr_readiness)
    ass_lay.addWidget(ai_probe_btn)
    ass_outer.addLayout(ass_lay)

    win.ai_pull_progress_wrap = QWidget()
    pull_lay = QVBoxLayout(win.ai_pull_progress_wrap)
    pull_lay.setContentsMargins(0, 2, 0, 0)
    pull_lay.setSpacing(4)
    win.ai_pull_status_lbl = QLabel("")
    win.ai_pull_status_lbl.setObjectName("SettingDesc")
    win.ai_pull_progress_bar = QProgressBar()
    win.ai_pull_progress_bar.setRange(0, 100)
    win.ai_pull_progress_bar.setValue(0)
    win.ai_pull_progress_bar.setFixedHeight(8)
    win.ai_pull_progress_bar.setTextVisible(False)
    pull_lay.addWidget(win.ai_pull_status_lbl)
    pull_lay.addWidget(win.ai_pull_progress_bar)
    win.ai_pull_progress_wrap.setVisible(False)
    ass_outer.addWidget(win.ai_pull_progress_wrap)

    sec4_rows: List[SettingRow] = []
    sec4_adv_rows: List[SettingRow] = []
    win.sw_ocr = MaterialSwitch(win.config.use_ocr_fallback, win.palette)
    _add_row(4, sec4_rows, "Read scanned PDFs", "Extract text from scanned documents and screenshots.", win.sw_ocr, "tesseract scanned pdf ocr")

    win.sw_ollama = MaterialSwitch(win.config.use_ollama_fallback, win.palette)
    _add_row(4, sec4_rows, "Use local AI when unsure", "Ask your local assistant when filename rules are ambiguous.", win.sw_ollama, "ollama ai fallback")

    win.sw_ai_nesting = MaterialSwitch(win.config.ai_smart_nesting, win.palette)
    _add_row(4, sec4_rows, "AI subfolders", "Organize files into smart topic subfolders automatically.", win.sw_ai_nesting, "ai nesting")

    win.sw_ai_rename = MaterialSwitch(win.config.ai_smart_rename, win.palette)
    _add_row(4, sec4_rows, "AI file renaming", "Suggest clean, dated filenames for messy downloads.", win.sw_ai_rename, "ai rename")

    rec_tag, ram_gb = recommend_local_model_for_hardware()
    rec_note = f"Recommended for this PC ({ram_gb:.0f} GB RAM): {rec_tag}." if ram_gb else f"Recommended lighter model: {rec_tag}."
    inst_ctrl = QWidget()
    inst_h = QHBoxLayout(inst_ctrl)
    inst_h.setContentsMargins(0, 0, 0, 0)
    inst_h.setSpacing(8)
    win.ai_install_model_combo = win._make_combo()
    win.ai_install_model_combo.setFixedWidth(258)
    for m_tag, m_label, _m_kind in LOCAL_MODEL_PRESETS:
        win.ai_install_model_combo.addItem(m_label, m_tag)
    win.ai_install_model_combo.addItem("Custom Ollama model tag…", "__custom__")
    rec_idx = win.ai_install_model_combo.findData(rec_tag)
    if rec_idx >= 0:
        win.ai_install_model_combo.setCurrentIndex(rec_idx)
    win.ai_custom_model_input = QLineEdit()
    win.ai_custom_model_input.setFixedSize(136, 32)
    win.ai_custom_model_input.setPlaceholderText("e.g. phi3:mini")
    win.ai_custom_model_input.setVisible(False)
    win.ai_install_model_btn = QPushButton("Install & Use")
    win.ai_install_model_btn.setObjectName("PrimaryBtn")
    win.ai_install_model_btn.setCursor(Qt.CursorShape.PointingHandCursor)
    win.ai_install_model_combo.activated.connect(lambda _i: win._on_install_model_choice_changed())
    win.ai_install_model_btn.clicked.connect(win._start_install_local_model)
    inst_h.addWidget(win.ai_install_model_combo)
    inst_h.addWidget(win.ai_custom_model_input)
    inst_h.addWidget(win.ai_install_model_btn)
    _add_row(
        4,
        sec4_rows,
        "Install lighter or custom AI model",
        f"Download smaller models locally for low-RAM laptops, with live progress. {rec_note}",
        inst_ctrl,
        "install download model light lite ram qwen llama gemma moondream progress",
    )

    ai_reorg_btn = QPushButton("Choose folder…")
    ai_reorg_btn.setObjectName("OutlinedBtn")
    ai_reorg_btn.setCursor(Qt.CursorShape.PointingHandCursor)
    ai_reorg_btn.clicked.connect(win._ai_reorganize_folder_dialog)
    _add_row(4, sec4_rows, "Reorganize a folder", "Preview an AI-organized folder structure before moving files.", ai_reorg_btn, "reorganize folder")

    win.sw_voice_agent_ai = MaterialSwitch(getattr(win.config, "voice_agent_enabled", False), win.palette)
    _add_row(
        4,
        sec4_rows,
        "Enable Voice Agent ('drop …')",
        "Enable or disable hands-free voice wake commands on the Floating Folder Agent.",
        win.sw_voice_agent_ai,
        "voice agent speech wake drop mic enable disable",
        is_last=True,
    )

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
    _add_row(4, sec4_adv_rows, "Language and page limit", "Language code (e.g. eng) and max PDF pages to read.", ocr_cfg_ctrl, "language pack pages")

    win.ai_depth_combo = win._make_combo()
    win.ai_depth_combo.setFixedWidth(232)
    win.ai_depth_combo.addItem("2 levels (Category / Topic)", 2)
    win.ai_depth_combo.addItem("3 levels (Category / Topic / Subtopic)", 3)
    win.ai_depth_combo.addItem("4 levels (Category / Topic / Subtopic / Year)", 4)
    d_idx = win.ai_depth_combo.findData(win.config.ai_max_depth)
    if d_idx >= 0:
        win.ai_depth_combo.setCurrentIndex(d_idx)
    _add_row(4, sec4_adv_rows, "Maximum folder depth", "How deep AI can nest subfolders.", win.ai_depth_combo, "depth levels")

    ol_ctrl = QWidget()
    ol_h = QHBoxLayout(ol_ctrl)
    ol_h.setContentsMargins(0, 0, 0, 0)
    ol_h.setSpacing(8)
    win.ollama_url_input = QLineEdit(win.config.ollama_url)
    win.ollama_url_input.setFixedSize(150, 32)
    win.ollama_model_input = QLineEdit(win.config.ollama_model)
    win.ollama_model_input.setFixedSize(108, 32)
    win.ollama_model_input.setPlaceholderText("gemma4:12b")
    win.ollama_mid_model_input = QLineEdit(str(getattr(win.config, "ollama_mid_model", "") or ""))
    win.ollama_mid_model_input.setFixedSize(108, 32)
    win.ollama_mid_model_input.setPlaceholderText("gpt-oss:20b")
    win.ollama_smart_model_input = QLineEdit(str(getattr(win.config, "ollama_smart_model", "") or ""))
    win.ollama_smart_model_input.setFixedSize(108, 32)
    win.ollama_smart_model_input.setPlaceholderText("qwen3.8:27b")
    test_ol_btn = QPushButton("Test connection")
    test_ol_btn.setObjectName("OutlinedBtn")
    test_ol_btn.setCursor(Qt.CursorShape.PointingHandCursor)
    test_ol_btn.clicked.connect(win._test_ollama)
    ol_h.addWidget(win.ollama_url_input)
    ol_h.addWidget(win.ollama_model_input)
    ol_h.addWidget(win.ollama_mid_model_input)
    ol_h.addWidget(win.ollama_smart_model_input)
    ol_h.addWidget(test_ol_btn)
    _add_row(4, sec4_adv_rows, "Ollama server and models", "Daily model for commands, middle model for hard questions when memory is tight, then the smart model when memory is free.", ol_ctrl, "ollama url model middle smart test")

    win.sw_ai_vision = MaterialSwitch(win.palette)
    win.sw_ai_vision.setChecked(bool(getattr(win.config, "ai_vision_enabled", True)))
    win.ai_vision_model_input = QLineEdit(str(getattr(win.config, "ai_vision_model", "") or ""))
    win.ai_vision_model_input.setFixedSize(188, 32)
    win.ai_vision_model_input.setPlaceholderText("auto (e.g. llama3.2-vision)")
    vis_ctrl = QWidget()
    vis_h = QHBoxLayout(vis_ctrl)
    vis_h.setContentsMargins(0, 0, 0, 0)
    vis_h.setSpacing(8)
    vis_h.addWidget(win.ai_vision_model_input)
    vis_h.addWidget(win.sw_ai_vision)
    _add_row(4, sec4_adv_rows, "Visual image understanding", "Inspect screenshots and photos using a local vision model when available.", vis_ctrl, "vision image llava screenshot")

    win.ai_rename_template_combo = win._make_combo()
    win.ai_rename_template_combo.setFixedWidth(250)
    win.ai_rename_template_combo.addItem("Auto (descriptive AI name)", "")
    win.ai_rename_template_combo.addItem("{YYYY-MM}_{Entity}_{Type}", "{YYYY-MM}_{Entity}_{Type}")
    win.ai_rename_template_combo.addItem("{Entity}_{Subject}", "{Entity}_{Subject}")
    win.ai_rename_template_combo.addItem("{YYYY}_{Subject}", "{YYYY}_{Subject}")
    rt_idx = win.ai_rename_template_combo.findData(str(getattr(win.config, "ai_rename_template", "") or ""))
    if rt_idx >= 0:
        win.ai_rename_template_combo.setCurrentIndex(rt_idx)
    _add_row(4, sec4_adv_rows, "AI rename format", "Optional structured pattern when AI or smart PDF renaming is active.", win.ai_rename_template_combo, "rename template format filename", is_last=True)

    sec4_adv_panel = CollapsiblePanel(
        "Connection & recognition tuning",
        win.palette,
        subtitle="Server URL, model, language",
        expanded=False,
    )
    win._collapsible_panels.append(sec4_adv_panel)
    win._settings_collapsible_map.setdefault(4, []).append(
        (sec4_adv_panel, win._settings_section_rows[4][-len(sec4_adv_rows):])
    )
    win._switches.extend([win.sw_ocr, win.sw_ollama, win.sw_ai_nesting, win.sw_ai_rename, win.sw_ai_vision, win.sw_voice_agent_ai])
    win.settings_stack.addWidget(
        _build_section_scroll(sec4_rows, [ai_status_sheet], advanced_rows=sec4_adv_rows, advanced_panel=sec4_adv_panel)
    )

    # =========================================================================
    # 5. NOTIFICATIONS
    # =========================================================================
    sec5_rows: List[SettingRow] = []
    pop_ctrl = QWidget()
    pop_h = QHBoxLayout(pop_ctrl)
    pop_h.setContentsMargins(0, 0, 0, 0)
    pop_h.setSpacing(8)
    test_happy_btn = QPushButton("Preview success")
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
    test_sad_btn = QPushButton("Preview error")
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
    _add_row(5, sec5_rows, "Pop-up notifications", "Show a brief notification in the corner of the screen when files are sorted or something goes wrong.", pop_ctrl, "popup notification alert test")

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
    _add_row(5, sec5_rows, "Quiet hours", "Silence routine notifications during these hours, for example 22:00 to 07:00.", qh_ctrl, "dnd silent schedule quiet")

    ev_map = getattr(win.config, "notification_events", {})
    win.sw_notif_moved = MaterialSwitch(bool(ev_map.get("file_moved", True)), win.palette)
    _add_row(5, sec5_rows, "Files sorted", "Notify me when DropSort sorts new files.", win.sw_notif_moved, "moved organized alert")

    win.sw_notif_batch = MaterialSwitch(bool(ev_map.get("batch_complete", True)), win.palette)
    _add_row(5, sec5_rows, "Batch summaries", "Show one summary when several files are sorted together.", win.sw_notif_batch, "batch summary")

    win.sw_notif_errors = MaterialSwitch(bool(ev_map.get("errors", True)), win.palette)
    _add_row(5, sec5_rows, "Problems", "Notify me right away if a file is locked, can't be read, or can't be moved safely.", win.sw_notif_errors, "error warning locked")

    win.sw_notif_group = MaterialSwitch(getattr(win.config, "notification_group_batch", True), win.palette)
    _add_row(5, sec5_rows, "Group notifications", "Combine notifications into one when many files arrive at once.", win.sw_notif_group, "group burst debounce", is_last=True)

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
    win.authorized_endpoints_input.setPlaceholderText("Allowed server URLs")
    win.sw_local_only_ai = MaterialSwitch(getattr(win.config, "local_only_ai", True), win.palette)
    loc_h.addWidget(win.authorized_endpoints_input)
    loc_h.addWidget(win.sw_local_only_ai)
    _add_row(6, sec6_rows, "Keep AI on this computer", "Block AI servers that aren't on this computer, unless you turn this off and list them as allowed.", loc_ctrl, "privacy remote endpoint block local")

    idx_ctrl = QWidget()
    idx_h = QHBoxLayout(idx_ctrl)
    idx_h.setContentsMargins(0, 0, 0, 0)
    idx_h.setSpacing(8)
    win.purge_index_btn = QPushButton("Clear index…")
    win.purge_index_btn.setObjectName("OutlinedBtn")
    win.purge_index_btn.setCursor(Qt.CursorShape.PointingHandCursor)
    win.purge_index_btn.clicked.connect(win._purge_content_index)
    win.sw_persistent_indexing = MaterialSwitch(getattr(win.config, "persistent_content_indexing", True), win.palette)
    idx_h.addWidget(win.purge_index_btn)
    idx_h.addWidget(win.sw_persistent_indexing)
    _add_row(6, sec6_rows, "Search inside files", "Save text from PDFs and images on this computer so you can search their contents. Turn off or clear it at any time.", idx_ctrl, "content index purge wipe privacy")

    win.sw_notif_include_paths = MaterialSwitch(getattr(win.config, "notification_include_paths", False), win.palette)
    _add_row(6, sec6_rows, "Show file locations in notifications", "Off by default, so your user name and folder names stay out of notifications.", win.sw_notif_include_paths, "redact privacy path notification")

    prot_ctrl = QWidget()
    prot_h = QHBoxLayout(prot_ctrl)
    prot_h.setContentsMargins(0, 0, 0, 0)
    prot_h.setSpacing(8)
    win.restore_prot_combo = win._make_combo()
    win.restore_prot_combo.setFixedWidth(210)
    win.restore_prot_combo.addItem("Until I sort them myself", "until_manual")
    win.restore_prot_combo.addItem("1 hour", "1h")
    win.restore_prot_combo.addItem("24 hours", "24h")
    win.restore_prot_combo.addItem("Always", "permanent")
    win.restore_prot_combo.addItem("Off", "none")
    rp_idx = win.restore_prot_combo.findData(getattr(win.config, "restoration_protection_mode", "until_manual"))
    if rp_idx >= 0:
        win.restore_prot_combo.setCurrentIndex(rp_idx)
    win.manage_prot_btn = QPushButton("Manage…")
    win.manage_prot_btn.setObjectName("OutlinedBtn")
    win.manage_prot_btn.setCursor(Qt.CursorShape.PointingHandCursor)
    win.manage_prot_btn.clicked.connect(win._open_restoration_protections_dialog)
    prot_h.addWidget(win.restore_prot_combo)
    prot_h.addWidget(win.manage_prot_btn)
    _add_row(6, sec6_rows, "Protect restored files", "Files you undo aren't sorted again automatically for this long.", prot_ctrl, "undo protect restore")

    ret_ctrl = QWidget()
    ret_h = QHBoxLayout(ret_ctrl)
    ret_h.setContentsMargins(0, 0, 0, 0)
    ret_h.setSpacing(8)
    win.history_retention_combo = win._make_combo()
    win.history_retention_combo.setFixedWidth(185)
    win.history_retention_combo.addItem("Forever (recommended)", 0)
    win.history_retention_combo.addItem("Last 500 actions", 500)
    win.history_retention_combo.addItem("Last 2,000 actions", 2000)
    win.history_retention_combo.addItem("Last 5,000 actions", 5000)
    hr_idx = win.history_retention_combo.findData(int(getattr(win.config, "history_retention_limit", 0)))
    if hr_idx >= 0:
        win.history_retention_combo.setCurrentIndex(hr_idx)
    win.clear_history_btn = QPushButton("Clear history…")
    win.clear_history_btn.setObjectName("OutlinedBtn")
    win.clear_history_btn.setCursor(Qt.CursorShape.PointingHandCursor)
    win.clear_history_btn.clicked.connect(win._clear_all_history_dialog)
    ret_h.addWidget(win.history_retention_combo)
    ret_h.addWidget(win.clear_history_btn)
    _add_row(6, sec6_rows, "Keep history", "How much sorting history to keep. You can only undo moves that are still in history.", ret_ctrl, "retention prune history")

    win.installer_clean_combo = win._make_combo()
    win.installer_clean_combo.setFixedWidth(232)
    win.installer_clean_combo.addItem("Never", 0)
    win.installer_clean_combo.addItem("Older than 30 days", 30)
    win.installer_clean_combo.addItem("Older than 60 days", 60)
    c_idx = win.installer_clean_combo.findData(win.config.auto_clean_installers_days)
    if c_idx >= 0:
        win.installer_clean_combo.setCurrentIndex(c_idx)
    _add_row(6, sec6_rows, "Clean up old installers", "When DropSort opens, offer to move old installers to the Trash. Nothing is removed without asking.", win.installer_clean_combo, "installer cleanup trash")

    clean_dup_ctrl = QWidget()
    cd_h = QHBoxLayout(clean_dup_ctrl)
    cd_h.setContentsMargins(0, 0, 0, 0)
    cd_h.setSpacing(8)
    clean_now_btn = QPushButton("Review installers…")
    clean_now_btn.setObjectName("OutlinedBtn")
    clean_now_btn.setCursor(Qt.CursorShape.PointingHandCursor)
    clean_now_btn.clicked.connect(win._clean_installers_now)
    dup_btn = QPushButton("Find duplicates…")
    dup_btn.setObjectName("OutlinedBtn")
    dup_btn.setCursor(Qt.CursorShape.PointingHandCursor)
    dup_btn.clicked.connect(win._review_global_duplicates)
    cd_h.addWidget(clean_now_btn)
    cd_h.addWidget(dup_btn)
    _add_row(6, sec6_rows, "Installers and duplicates", "Find installers older than 30 days and identical copies, then move the ones you approve to the Trash.", clean_dup_ctrl, "duplicates radar trash", is_last=True)

    win._switches.extend([win.sw_local_only_ai, win.sw_persistent_indexing, win.sw_notif_include_paths])
    win.settings_stack.addWidget(_build_section_scroll(sec6_rows))

    # =========================================================================
    # 7. MEMORY (Sunny personal facts — local only)
    # =========================================================================
    sec7_rows: List[SettingRow] = []
    mem_actions = QWidget()
    mem_h = QHBoxLayout(mem_actions)
    mem_h.setContentsMargins(0, 0, 0, 0)
    mem_h.setSpacing(8)
    win.refresh_memory_btn = QPushButton("Refresh")
    win.refresh_memory_btn.setObjectName("OutlinedBtn")
    win.refresh_memory_btn.setCursor(Qt.CursorShape.PointingHandCursor)
    win.refresh_memory_btn.clicked.connect(win._refresh_memory_list_ui)
    win.forget_all_memory_btn = QPushButton("Forget everything…")
    win.forget_all_memory_btn.setObjectName("OutlinedBtn")
    win.forget_all_memory_btn.setCursor(Qt.CursorShape.PointingHandCursor)
    win.forget_all_memory_btn.clicked.connect(win._forget_all_memories_dialog)
    win.undo_forget_all_memory_btn = QPushButton("Undo forget-all")
    win.undo_forget_all_memory_btn.setObjectName("OutlinedBtn")
    win.undo_forget_all_memory_btn.setCursor(Qt.CursorShape.PointingHandCursor)
    win.undo_forget_all_memory_btn.clicked.connect(win._undo_forget_all_memories)
    win.undo_forget_all_memory_btn.setEnabled(False)
    mem_h.addWidget(win.refresh_memory_btn)
    mem_h.addWidget(win.forget_all_memory_btn)
    mem_h.addWidget(win.undo_forget_all_memory_btn)
    _add_row(
        7,
        sec7_rows,
        "Sunny's memory",
        "Facts you asked Sunny to remember (people, folders, projects, preferences, routines). Stored only on this Mac — never uploaded.",
        mem_actions,
        "sunny remember forget memory personal",
        is_last=True,
    )

    mem_sheet = QFrame()
    mem_sheet.setObjectName("SurfaceSheet")
    mem_s_lay = QVBoxLayout(mem_sheet)
    mem_s_lay.setContentsMargins(16, 12, 16, 12)
    mem_s_lay.setSpacing(8)
    win.improve_status_lbl = QLabel("Learning status shows up after Sunny has finished a few requests.")
    win.improve_status_lbl.setObjectName("SettingDesc")
    win.improve_status_lbl.setWordWrap(True)
    mem_s_lay.addWidget(win.improve_status_lbl)
    win.memory_empty_lbl = QLabel("Nothing saved yet. Tell Sunny “remember that my accountant is Priya”.")
    win.memory_empty_lbl.setObjectName("SettingDesc")
    win.memory_empty_lbl.setWordWrap(True)
    mem_s_lay.addWidget(win.memory_empty_lbl)
    win.memory_list_host = QWidget()
    win.memory_list_layout = QVBoxLayout(win.memory_list_host)
    win.memory_list_layout.setContentsMargins(0, 0, 0, 0)
    win.memory_list_layout.setSpacing(6)
    mem_s_lay.addWidget(win.memory_list_host)

    win.settings_stack.addWidget(_build_section_scroll(sec7_rows, [mem_sheet]))

    # =========================================================================
    # 8. PERFORMANCE & STORAGE
    # =========================================================================
    sec8_rows: List[SettingRow] = []
    win.perf_profile_combo = win._make_combo()
    win.perf_profile_combo.setFixedWidth(210)
    win.perf_profile_combo.addItem("Low power", "low_resource")
    win.perf_profile_combo.addItem("Balanced (default)", "balanced")
    win.perf_profile_combo.addItem("Maximum speed", "high_throughput")
    pp_idx = win.perf_profile_combo.findData(getattr(win.config, "performance_profile", "balanced"))
    if pp_idx >= 0:
        win.perf_profile_combo.setCurrentIndex(pp_idx)
    _add_row(8, sec8_rows, "Performance mode", "Balance sorting speed against battery life and system load.", win.perf_profile_combo, "cpu performance battery")

    win.worker_conc_combo = win._make_combo()
    win.worker_conc_combo.setFixedWidth(180)
    for wc in (1, 2, 4, 6):
        win.worker_conc_combo.addItem(f"{wc} worker{'s' if wc > 1 else ''}", wc)
    wc_idx = win.worker_conc_combo.findData(int(getattr(win.config, "worker_concurrency", 2)))
    if wc_idx >= 0:
        win.worker_conc_combo.setCurrentIndex(wc_idx)
    _add_row(8, sec8_rows, "Parallel tasks", "How many files DropSort analyzes at the same time.", win.worker_conc_combo, "workers threads concurrency")

    win.cache_limit_combo = win._make_combo()
    win.cache_limit_combo.setFixedWidth(180)
    for mb in (100, 250, 500, 1024):
        win.cache_limit_combo.addItem(f"{mb} MB" if mb < 1024 else "1 GB", mb)
    cl_idx = win.cache_limit_combo.findData(int(getattr(win.config, "cache_limit_mb", 250)))
    if cl_idx >= 0:
        win.cache_limit_combo.setCurrentIndex(cl_idx)
    _add_row(8, sec8_rows, "Cache size", "Space for cached AI results and thumbnails. Older entries are removed when it's full.", win.cache_limit_combo, "cache size storage")

    win.min_disk_combo = win._make_combo()
    win.min_disk_combo.setFixedWidth(200)
    for mb, lbl in ((0, "Off"), (256, "Below 256 MB"), (512, "Below 512 MB"), (1024, "Below 1 GB"), (2048, "Below 2 GB")):
        win.min_disk_combo.addItem(lbl, mb)
    md_idx = win.min_disk_combo.findData(int(getattr(win.config, "min_free_disk_mb", 512)))
    if md_idx >= 0:
        win.min_disk_combo.setCurrentIndex(md_idx)
    _add_row(8, sec8_rows, "Low disk space", "Pause large moves when free space drops below this amount.", win.min_disk_combo, "disk space guard free", is_last=True)

    win.settings_stack.addWidget(_build_section_scroll(sec8_rows))

    # =========================================================================
    # 9. BACKUP & RECOVERY
    # =========================================================================
    sec9_rows: List[SettingRow] = []
    win.sw_auto_backup = MaterialSwitch(getattr(win.config, "auto_backup_enabled", True), win.palette)
    _add_row(9, sec9_rows, "Automatic backups", "Back up DropSort's history and settings before major changes. Every backup is verified.", win.sw_auto_backup, "auto backup")

    win.backup_retention_combo = win._make_combo()
    win.backup_retention_combo.setFixedWidth(180)
    for rc in (3, 7, 14, 30):
        win.backup_retention_combo.addItem(f"Keep last {rc} backups", rc)
    br_idx = win.backup_retention_combo.findData(int(getattr(win.config, "backup_retention", 7)))
    if br_idx >= 0:
        win.backup_retention_combo.setCurrentIndex(br_idx)
    _add_row(9, sec9_rows, "Backups to keep", "Older backups are removed automatically.", win.backup_retention_combo, "retention backup")

    bk_actions = QWidget()
    bk_h = QHBoxLayout(bk_actions)
    bk_h.setContentsMargins(0, 0, 0, 0)
    bk_h.setSpacing(8)
    win.create_backup_btn = QPushButton("Back up now")
    win.create_backup_btn.setObjectName("PrimaryBtn")
    win.create_backup_btn.setCursor(Qt.CursorShape.PointingHandCursor)
    win.create_backup_btn.clicked.connect(win._create_backup_now)
    win.restore_backup_btn = QPushButton("Restore…")
    win.restore_backup_btn.setObjectName("OutlinedBtn")
    win.restore_backup_btn.setCursor(Qt.CursorShape.PointingHandCursor)
    win.restore_backup_btn.clicked.connect(win._restore_backup_dialog)
    bk_h.addWidget(win.create_backup_btn)
    bk_h.addWidget(win.restore_backup_btn)
    _add_row(9, sec9_rows, "Back up or restore", "Backups contain DropSort's own data. Your files are never changed.", bk_actions, "create restore zip")

    win.factory_reset_btn = QPushButton("Reset all settings…")
    win.factory_reset_btn.setObjectName("OutlinedBtn")
    win.factory_reset_btn.setCursor(Qt.CursorShape.PointingHandCursor)
    win.factory_reset_btn.clicked.connect(win._factory_reset_settings)
    _add_row(9, sec9_rows, "Reset all settings", "Restore default settings. A backup is made first, and your files and history are kept.", win.factory_reset_btn, "factory reset default", is_last=True)

    win.backups_status_lbl = QLabel("Checking backups…")
    win.backups_status_lbl.setObjectName("SettingDesc")
    win.backups_status_lbl.setWordWrap(True)
    bk_sheet = QFrame()
    bk_sheet.setObjectName("SurfaceSheet")
    bk_s_lay = QVBoxLayout(bk_sheet)
    bk_s_lay.setContentsMargins(16, 12, 16, 12)
    bk_s_lay.addWidget(win.backups_status_lbl)

    win._switches.append(win.sw_auto_backup)
    win.settings_stack.addWidget(_build_section_scroll(sec9_rows, [bk_sheet]))

    # =========================================================================
    # 10. KEYBOARD SHORTCUTS
    # =========================================================================
    sec10_rows: List[SettingRow] = []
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
    apply_sc_btn = QPushButton("Apply")
    apply_sc_btn.setObjectName("OutlinedBtn")
    apply_sc_btn.clicked.connect(win._apply_custom_shortcut)
    reset_sc_btn = QPushButton("Reset to defaults")
    reset_sc_btn.setObjectName("OutlinedBtn")
    reset_sc_btn.clicked.connect(win._reset_all_shortcuts)
    se_h.addWidget(win.shortcut_action_combo)
    se_h.addWidget(win.shortcut_key_input)
    se_h.addWidget(apply_sc_btn)
    se_h.addWidget(reset_sc_btn)
    _add_row(10, sec10_rows, "Change a shortcut", "Choose an action and enter a new key combination. Shortcuts already in use are rejected.", sc_edit_ctrl, "shortcut hotkey keybinding", is_last=True)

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

    win.settings_stack.addWidget(_build_section_scroll(sec10_rows, [sc_sheet]))

    # =========================================================================
    # 11. SYSTEM HEALTH
    # =========================================================================
    health_top = QFrame()
    health_top.setObjectName("SurfaceSheet")
    ht_lay = QHBoxLayout(health_top)
    ht_lay.setContentsMargins(18, 14, 18, 14)
    ht_lay.setSpacing(14)

    win.health_folders_lbl = QLabel("Checking…")
    win.health_autostart_lbl = QLabel("Checking…")
    win.health_search_lbl = QLabel("Checking…")
    win.health_ocr_lbl = QLabel("Checking…")
    for cap, hlbl in (
        ("WATCHED FOLDERS", win.health_folders_lbl),
        ("OPEN AT LOGIN", win.health_autostart_lbl),
        ("SEARCH INDEX", win.health_search_lbl),
        ("TEXT RECOGNITION", win.health_ocr_lbl),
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
    win.export_diag_btn = QPushButton("Export diagnostics…")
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
    # 12. ABOUT & UPDATES
    # =========================================================================
    sec12_rows: List[SettingRow] = []
    win.release_channel_combo = win._make_combo()
    win.release_channel_combo.setFixedWidth(190)
    win.release_channel_combo.addItem("Stable", "stable")
    win.release_channel_combo.addItem("Beta", "beta")
    rc_idx = win.release_channel_combo.findData(getattr(win.config, "release_channel", "stable"))
    if rc_idx >= 0:
        win.release_channel_combo.setCurrentIndex(rc_idx)
    _add_row(12, sec12_rows, "Update channel", "Stable gets tested releases. Beta gets new features earlier.", win.release_channel_combo, "beta stable update channel")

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
    _add_row(12, sec12_rows, "Software update", "Check for new versions and install them in place.", upd_ctrl, "update github check now")

    ver_lbl = QLabel(f"{__app_name__} v{__version__} • Local-First Privacy Architecture")
    ver_lbl.setObjectName("SettingDesc")
    _add_row(12, sec12_rows, "Version", "No tracking, no cloud uploads, and every file move can be undone.", ver_lbl, "about version license")

    creators_lbl = QLabel(__creators__)
    creators_lbl.setObjectName("SettingTitle")
    _add_row(12, sec12_rows, "Created by", "Designed and built locally with focus on privacy and safety.", creators_lbl, "creators authors credits amit dhiman athul", is_last=True)

    win._switches.append(win.sw_auto_updates)
    win.settings_stack.addWidget(_build_section_scroll(sec12_rows))

    split.addWidget(win.settings_stack, stretch=1)
    outer.addLayout(split, stretch=1)

    # Auto-save signals for legacy & new controls
    win.sw_auto_watch.toggled.connect(lambda _v: win._save_settings(toast_text="Automatic sorting updated"))
    win.sw_floating_folder.toggled.connect(lambda v: win._on_floating_folder_setting_toggled(v))
    win.sw_voice_agent.toggled.connect(lambda v: win._on_voice_agent_setting_toggled(v))
    win.sw_voice_agent_ai.toggled.connect(lambda v: win._on_voice_agent_setting_toggled(v))
    win.org_mode_combo.activated.connect(lambda _i: win._save_settings(toast_text="Sorting mode updated"))
    win.sw_safe_mode.toggled.connect(lambda _v: win._save_settings(toast_text="Desktop and Documents protection updated"))
    win.sw_nested_category_folders.toggled.connect(lambda _v: win._save_settings(toast_text="Subfolders updated"))
    win.sw_pro_categories.toggled.connect(win._on_pro_categories_toggled)
    win.sw_smart_rename.toggled.connect(lambda _v: win._save_settings(toast_text="PDF renaming updated"))
    win.sw_startup_org.toggled.connect(lambda _v: win._save_settings(toast_text="Sort on open updated"))
    win.sw_autostart.toggled.connect(lambda _v: win._save_settings(toast_text="Open at login updated"))
    win.sw_launch_tray.toggled.connect(lambda _v: win._save_settings(toast_text="Start hidden updated"))
    win.sw_minimize_tray.toggled.connect(lambda _v: win._save_settings(toast_text="Close behavior updated"))
    win.sw_remember_geometry.toggled.connect(lambda _v: win._save_settings(toast_text="Window size preference saved"))
    win.default_page_combo.activated.connect(lambda _i: win._save_settings(toast_text="Start page saved"))

    win.sw_auto_updates.toggled.connect(lambda _v: win._save_settings(toast_text="Update preference saved"))
    win.release_channel_combo.activated.connect(lambda _i: win._save_settings(toast_text="Update channel updated"))
    win.sw_ocr.toggled.connect(lambda _v: win._save_settings(toast_text="Scanned PDF reading updated"))
    win.ocr_lang_input.editingFinished.connect(lambda: win._save_settings(toast_text="Recognition languages saved"))
    win.ocr_page_limit_combo.activated.connect(lambda _i: win._save_settings(toast_text="Page limit saved"))
    win.sw_ollama.toggled.connect(lambda _v: win._save_settings(toast_text="Local AI updated"))
    win.sw_ai_nesting.toggled.connect(lambda _v: win._save_settings(toast_text="AI subfolders updated"))
    win.sw_ai_rename.toggled.connect(lambda _v: win._save_settings(toast_text="AI file renaming updated"))
    win.ai_depth_combo.activated.connect(lambda _i: win._save_settings(toast_text="Folder depth updated"))
    win.dup_combo.activated.connect(lambda _i: win._save_settings(toast_text="Duplicate handling updated"))
    win.restore_prot_combo.activated.connect(lambda _i: win._save_settings(toast_text="Restored file protection updated"))
    win.history_retention_combo.activated.connect(lambda _i: win._save_settings(toast_text="History retention updated"))
    win.theme_combo.activated.connect(lambda _i: win._save_settings(toast_text="Theme updated"))
    win.text_scale_combo.activated.connect(lambda _i: win._save_settings(toast_text="Text size updated"))
    win.density_combo.activated.connect(lambda _i: win._save_settings(toast_text="List density updated"))
    win.sw_reduce_animations.toggled.connect(lambda _v: win._save_settings(toast_text="Motion preference updated"))
    win.installer_clean_combo.activated.connect(lambda _i: win._save_settings(toast_text="Installer cleanup updated"))
    win.confirm_thresh_combo.activated.connect(lambda _i: win._save_settings(toast_text="Batch confirmation updated"))
    win.confirm_large_file_combo.activated.connect(lambda _i: win._save_settings(toast_text="Large file confirmation updated"))
    win.ollama_url_input.editingFinished.connect(lambda: win._save_settings(toast_text="Ollama URL saved"))
    win.ollama_model_input.editingFinished.connect(lambda: win._save_settings(toast_text="Daily model saved"))
    win.ollama_mid_model_input.editingFinished.connect(lambda: win._save_settings(toast_text="Middle model saved"))
    win.ollama_smart_model_input.editingFinished.connect(lambda: win._save_settings(toast_text="Smart model saved"))
    win.sw_ai_vision.toggled.connect(lambda _v: win._save_settings(toast_text="Visual image AI updated"))
    win.ai_vision_model_input.editingFinished.connect(lambda: win._save_settings(toast_text="Vision model saved"))
    win.ai_rename_template_combo.activated.connect(lambda _i: win._save_settings(toast_text="AI rename format updated"))
    win.screenshots_dir_input.editingFinished.connect(lambda: win._save_settings(toast_text="Folder name updated"))
    win.pdfs_dir_input.editingFinished.connect(lambda: win._save_settings(toast_text="Folder name updated"))
    win.other_dir_input.editingFinished.connect(lambda: win._save_settings(toast_text="Folder for other files updated"))
    win.ignore_patterns_input.editingFinished.connect(lambda: win._save_settings(toast_text="Ignore patterns saved"))
    win.user_name_input.editingFinished.connect(lambda: win._save_settings(toast_text="Profile name updated"))
    win.coffee_url_input.editingFinished.connect(lambda: win._save_settings(toast_text="Support link saved"))

    win.sw_popup_widget.toggled.connect(lambda _v: win._save_settings(toast_text="Pop-up notifications updated"))
    win.sw_quiet_hours.toggled.connect(lambda _v: win._save_settings(toast_text="Quiet hours updated"))
    win.quiet_start_input.editingFinished.connect(lambda: win._save_settings(toast_text="Quiet hours schedule saved"))
    win.quiet_end_input.editingFinished.connect(lambda: win._save_settings(toast_text="Quiet hours schedule saved"))
    win.sw_notif_moved.toggled.connect(lambda _v: win._save_settings(toast_text="Notifications updated"))
    win.sw_notif_batch.toggled.connect(lambda _v: win._save_settings(toast_text="Notifications updated"))
    win.sw_notif_errors.toggled.connect(lambda _v: win._save_settings(toast_text="Notifications updated"))
    win.sw_notif_group.toggled.connect(lambda _v: win._save_settings(toast_text="Notification grouping updated"))

    win.sw_local_only_ai.toggled.connect(lambda _v: win._save_settings(toast_text="AI privacy updated"))
    win.authorized_endpoints_input.editingFinished.connect(lambda: win._save_settings(toast_text="Allowed servers updated"))
    win.sw_persistent_indexing.toggled.connect(lambda _v: win._save_settings(toast_text="Search inside files updated"))
    win.sw_notif_include_paths.toggled.connect(lambda _v: win._save_settings(toast_text="Notification privacy updated"))

    win.perf_profile_combo.activated.connect(lambda _i: win._save_settings(toast_text="Performance mode updated"))
    win.worker_conc_combo.activated.connect(lambda _i: win._save_settings(toast_text="Parallel tasks updated"))
    win.cache_limit_combo.activated.connect(lambda _i: win._save_settings(toast_text="Cache size updated"))
    win.min_disk_combo.activated.connect(lambda _i: win._save_settings(toast_text="Low disk space setting updated"))

    win.sw_auto_backup.toggled.connect(lambda _v: win._save_settings(toast_text="Automatic backups updated"))
    win.backup_retention_combo.activated.connect(lambda _i: win._save_settings(toast_text="Backups to keep updated"))

    win._switch_settings_section(int(getattr(win.config, "settings_active_section", 0)))
    win._refresh_shortcuts_ui()
    win._refresh_memory_list_ui()
    return page
