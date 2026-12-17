"""Module 05 Rules & Smart Automation 6-tab page builder for DropSort."""

from __future__ import annotations

from typing import TYPE_CHECKING

from PySide6.QtCore import Qt
from PySide6.QtWidgets import (
    QFrame,
    QHBoxLayout,
    QLabel,
    QLineEdit,
    QListWidget,
    QPlainTextEdit,
    QPushButton,
    QScrollArea,
    QStackedWidget,
    QVBoxLayout,
    QWidget,
)

from dropsort.rules_engine import BUILTIN_RULE_TEMPLATES
from dropsort.ui.widgets import ChipBar, ChipButton, CollapsiblePanel, StatTile

if TYPE_CHECKING:
    from dropsort.ui.main_window import DropSortMainWindow


def build_rules_page(win: DropSortMainWindow) -> QWidget:
    """Build the 6-tab Rules & Smart Automation page preserving all legacy rule controls."""
    page = QWidget()
    layout = QVBoxLayout(page)
    layout.setContentsMargins(0, 0, 0, 0)
    layout.setSpacing(10)

    # Top 6-tab navigation bar (minimum width set cleanly to avoid clipping RU-001)
    top_bar = QHBoxLayout()
    top_bar.setSpacing(12)
    win.rules_tab_buttons = []
    win.rules_chip_bar = ChipBar(win.palette)
    for idx, lbl in enumerate(("All Rules", "Categories", "Smart Automation", "Exclusions", "Rule Tester", "Templates")):
        btn = ChipButton(lbl)
        btn.clicked.connect(lambda _c=False, i=idx: win._switch_rules_section(i))
        win.rules_chip_bar.add_chip(btn)
        win.rules_tab_buttons.append(btn)
    top_bar.addWidget(win.rules_chip_bar, stretch=1)

    create_rule_btn = QPushButton("+ Create rule")
    create_rule_btn.setObjectName("PrimaryBtn")
    create_rule_btn.setCursor(Qt.CursorShape.PointingHandCursor)
    create_rule_btn.clicked.connect(lambda: win._open_visual_rule_builder(None))
    top_bar.addWidget(create_rule_btn)
    layout.addLayout(top_bar)

    win.rules_stack = QStackedWidget()

    # ------------------------------------------------------------------ Tab 0: All Rules
    tab_all = QWidget()
    ta_lay = QVBoxLayout(tab_all)
    ta_lay.setContentsMargins(0, 0, 0, 0)
    ta_lay.setSpacing(10)

    kpi_row = QHBoxLayout()
    kpi_row.setSpacing(12)
    win.rule_kpi_total = StatTile("Total rules", "#1684E8", win.palette, icon_name="rules", compact=True)
    win.rule_kpi_active = StatTile("Active rules", "#16805B", win.palette, icon_name="latest", compact=True)
    win.rule_kpi_conflicts = StatTile("Conflicts", "#D3A040", win.palette, icon_name="analytics", compact=True)
    win.rule_kpi_suggestions = StatTile("Suggestions", "#7867DD", win.palette, icon_name="layers", compact=True)
    for t in (win.rule_kpi_total, win.rule_kpi_active, win.rule_kpi_conflicts, win.rule_kpi_suggestions):
        kpi_row.addWidget(t, stretch=1)
    ta_lay.addLayout(kpi_row)

    bar_all = QHBoxLayout()
    bar_all.setSpacing(8)
    win.rules_search_input = QLineEdit()
    win.rules_search_input.setFixedHeight(32)
    win.rules_search_input.setPlaceholderText("Search custom rules by name, condition, or destination...")
    win.rules_search_input.textChanged.connect(lambda _t: win._refresh_custom_rules_ui())
    bar_all.addWidget(win.rules_search_input, stretch=1)

    imp_btn = QPushButton("Import JSON")
    imp_btn.setObjectName("OutlinedBtn")
    imp_btn.setCursor(Qt.CursorShape.PointingHandCursor)
    imp_btn.clicked.connect(win._import_rules_json_dialog)
    exp_btn = QPushButton("Export JSON")
    exp_btn.setObjectName("OutlinedBtn")
    exp_btn.setCursor(Qt.CursorShape.PointingHandCursor)
    exp_btn.clicked.connect(win._export_rules_json_dialog)
    bar_all.addWidget(imp_btn)
    bar_all.addWidget(exp_btn)
    ta_lay.addLayout(bar_all)

    ai_rule_card = QFrame()
    ai_rule_card.setObjectName("SubPanel")
    ar_lay = QHBoxLayout(ai_rule_card)
    ar_lay.setContentsMargins(12, 8, 12, 8)
    ar_lay.setSpacing(8)
    win.ai_rule_prompt_input = QLineEdit()
    win.ai_rule_prompt_input.setFixedHeight(32)
    win.ai_rule_prompt_input.setPlaceholderText(
        "Describe a rule in plain English (e.g. Move Stripe PDFs over 50 KB to PDFs/Finance/Invoices)…"
    )
    win.ai_rule_prompt_input.returnPressed.connect(win._generate_rule_from_english)
    win.ai_rule_generate_btn = QPushButton("AI Draft Rule")
    win.ai_rule_generate_btn.setObjectName("PrimaryBtn")
    win.ai_rule_generate_btn.setCursor(Qt.CursorShape.PointingHandCursor)
    win.ai_rule_generate_btn.setToolTip(
        "Use local Ollama AI to turn plain English into an editable rule preview"
    )
    win.ai_rule_generate_btn.clicked.connect(win._generate_rule_from_english)
    ar_lay.addWidget(win.ai_rule_prompt_input, stretch=1)
    ar_lay.addWidget(win.ai_rule_generate_btn)
    ta_lay.addWidget(ai_rule_card)

    all_sheet = QFrame()
    all_sheet.setObjectName("SurfaceSheet")
    as_lay = QVBoxLayout(all_sheet)
    as_lay.setContentsMargins(16, 14, 16, 14)
    win.custom_rules_scroll = QScrollArea()
    win.custom_rules_scroll.setWidgetResizable(True)
    win.custom_rules_scroll.setFrameShape(QFrame.Shape.NoFrame)
    win.custom_rules_holder = QWidget()
    win.custom_rules_list_layout = QVBoxLayout(win.custom_rules_holder)
    win.custom_rules_list_layout.setContentsMargins(0, 0, 0, 0)
    win.custom_rules_list_layout.setSpacing(8)
    win.custom_rules_scroll.setWidget(win.custom_rules_holder)
    as_lay.addWidget(win.custom_rules_scroll)
    ta_lay.addWidget(all_sheet, stretch=1)
    win.rules_stack.addWidget(tab_all)

    # ------------------------------------------------------------------ Tab 1: Categories & Built-ins (Legacy Compatible!)
    tab_cat = QFrame()
    tab_cat.setObjectName("SurfaceSheet")
    split = QHBoxLayout(tab_cat)
    split.setContentsMargins(0, 0, 0, 0)
    split.setSpacing(0)

    left_col = QFrame()
    left_col.setFixedWidth(370)
    left_col.setObjectName("SplitLeftCol")
    l_lay = QVBoxLayout(left_col)
    l_lay.setContentsMargins(14, 16, 14, 14)
    l_lay.setSpacing(8)

    mode_row = QHBoxLayout()
    mode_row.setSpacing(5)
    win.rule_mode_pdf_btn = QPushButton("PDFs")
    win.rule_mode_custom_btn = QPushButton("Keywords")
    win.rule_mode_ext_btn = QPushButton("Extensions")
    win.rule_mode_domains_btn = QPushButton("Sources")
    for b, mkey, tip in (
        (win.rule_mode_pdf_btn, "pdf", "PDF content & filename subfolder rules"),
        (win.rule_mode_custom_btn, "custom", "Custom filename keyword routing rules"),
        (win.rule_mode_ext_btn, "extensions", "File extension routing rules per category"),
        (win.rule_mode_domains_btn, "domains", "Website origin domain routing rules"),
    ):
        b.setObjectName("CategoryChip")
        b.setMinimumWidth(72)
        b.setProperty("active", "true" if mkey == "pdf" else "false")
        b.setToolTip(tip)
        b.setCursor(Qt.CursorShape.PointingHandCursor)
        b.clicked.connect(lambda _c=False, m=mkey: win._switch_rule_mode(m))
        mode_row.addWidget(b)
    l_lay.addLayout(mode_row)

    win.rule_list_hdr = QLabel("PDF SUBFOLDERS")
    win.rule_list_hdr.setObjectName("ColHeader")
    l_lay.addWidget(win.rule_list_hdr)

    win.rule_cat_list = QListWidget()
    win.rule_cat_list.currentTextChanged.connect(win._load_rule_keywords)
    l_lay.addWidget(win.rule_cat_list, stretch=1)

    add_row = QHBoxLayout()
    add_row.setSpacing(6)
    win.new_cat_input = QLineEdit()
    win.new_cat_input.setFixedHeight(32)
    win.new_cat_input.setPlaceholderText("New subfolder...")
    add_row.addWidget(win.new_cat_input, stretch=1)
    add_btn = QPushButton("Add")
    add_btn.setObjectName("OutlinedBtn")
    add_btn.setCursor(Qt.CursorShape.PointingHandCursor)
    add_btn.clicked.connect(win._add_rule_category)
    add_row.addWidget(add_btn)
    del_btn = QPushButton("Remove")
    del_btn.setObjectName("OutlinedBtn")
    del_btn.setCursor(Qt.CursorShape.PointingHandCursor)
    del_btn.clicked.connect(win._remove_rule_category)
    add_row.addWidget(del_btn)
    l_lay.addLayout(add_row)
    split.addWidget(left_col)

    right_col = QWidget()
    r_lay = QVBoxLayout(right_col)
    r_lay.setContentsMargins(24, 20, 24, 20)
    r_lay.setSpacing(10)

    win.selected_rule_title = QLabel("Invoices & Receipts")
    win.selected_rule_title.setStyleSheet("font-size: 16px; font-weight: 600;")
    r_lay.addWidget(win.selected_rule_title)

    win.rule_kw_hint = QLabel("Keywords matched inside PDF text and filename (comma-separated):")
    win.rule_kw_hint.setObjectName("SectionSub")
    r_lay.addWidget(win.rule_kw_hint)

    win.rule_keywords_input = QPlainTextEdit()
    win.rule_keywords_input.setFixedHeight(104)
    r_lay.addWidget(win.rule_keywords_input)

    save_row = QHBoxLayout()
    save_row.addStretch()
    save_rules_btn = QPushButton("Save rules")
    save_rules_btn.setObjectName("PrimaryBtn")
    save_rules_btn.setCursor(Qt.CursorShape.PointingHandCursor)
    save_rules_btn.clicked.connect(win._save_rule_keywords)
    save_row.addWidget(save_rules_btn)
    r_lay.addLayout(save_row)

    # Embedded quick tester panel collapsed by default so Tab 1 focuses on editing rules
    win.rule_quick_test_panel = CollapsiblePanel(
        "Quick filename & PDF test",
        win.palette,
        subtitle="Test where one file goes",
        expanded=False,
    )
    win._collapsible_panels.append(win.rule_quick_test_panel)
    t_lay = QVBoxLayout()
    t_lay.setContentsMargins(16, 4, 16, 14)
    t_lay.setSpacing(8)
    t_top = QHBoxLayout()
    t_title = QLabel("Try a filename or pick a PDF")
    t_title.setStyleSheet("font-size: 12.5px; font-weight: 600; background: transparent;")
    t_top.addWidget(t_title)
    t_top.addStretch()
    test_pdf_btn = QPushButton("Choose PDF...")
    test_pdf_btn.setObjectName("OutlinedBtn")
    test_pdf_btn.setCursor(Qt.CursorShape.PointingHandCursor)
    test_pdf_btn.clicked.connect(win._test_pdf_dialog)
    t_top.addWidget(test_pdf_btn)
    t_lay.addLayout(t_top)

    win.rule_test_filename_input = QLineEdit()
    win.rule_test_filename_input.setFixedHeight(32)
    win.rule_test_filename_input.setPlaceholderText(
        "Type any filename (e.g. client_invoice.pdf, setup.dmg, Screenshot 2026.png)..."
    )
    win.rule_test_filename_input.textChanged.connect(win._test_filename_rule)
    t_lay.addWidget(win.rule_test_filename_input)

    win.pdf_test_label = QLabel("Type a filename above or choose a PDF to inspect its destination folder.")
    win.pdf_test_label.setObjectName("SectionSub")
    win.pdf_test_label.setWordWrap(True)
    t_lay.addWidget(win.pdf_test_label)
    win.rule_quick_test_panel.content_layout.addLayout(t_lay)
    r_lay.addWidget(win.rule_quick_test_panel)
    r_lay.addStretch()
    split.addWidget(right_col, stretch=1)
    win.rules_stack.addWidget(tab_cat)

    # ------------------------------------------------------------------ Tab 2: Smart Automation
    tab_smart = QFrame()
    tab_smart.setObjectName("SurfaceSheet")
    sm_lay = QVBoxLayout(tab_smart)
    sm_lay.setContentsMargins(20, 18, 20, 18)
    sm_lay.setSpacing(12)
    win.smart_status_lbl = QLabel("")
    win.smart_status_lbl.setWordWrap(True)
    win.smart_status_lbl.setObjectName("SectionSub")
    sm_lay.addWidget(win.smart_status_lbl)
    sugg_hdr = QLabel("Suggested Rules (Learned from consistent corrections — inactive until approved)")
    sugg_hdr.setStyleSheet("font-size: 14px; font-weight: 600;")
    sm_lay.addWidget(sugg_hdr)
    win.suggestions_layout = QVBoxLayout()
    win.suggestions_layout.setSpacing(8)
    sm_lay.addLayout(win.suggestions_layout)
    sm_lay.addStretch()
    win.rules_stack.addWidget(tab_smart)

    # ------------------------------------------------------------------ Tab 3: Exclusions
    tab_excl = QFrame()
    tab_excl.setObjectName("SurfaceSheet")
    ex_lay = QVBoxLayout(tab_excl)
    ex_lay.setContentsMargins(20, 18, 20, 18)
    ex_lay.setSpacing(10)
    ex_hdr = QLabel("Mandatory system protections cannot be bypassed; custom & temporary exclusions are editable.")
    ex_hdr.setWordWrap(True)
    ex_hdr.setObjectName("SectionSub")
    ex_lay.addWidget(ex_hdr)
    win.exclusions_summary_lbl = QLabel("")
    win.exclusions_summary_lbl.setWordWrap(True)
    ex_lay.addWidget(win.exclusions_summary_lbl)
    ex_btns = QHBoxLayout()
    prot_mgr_btn = QPushButton("Manage Undo protections…")
    prot_mgr_btn.setObjectName("OutlinedBtn")
    prot_mgr_btn.setCursor(Qt.CursorShape.PointingHandCursor)
    prot_mgr_btn.clicked.connect(win._open_restoration_protections_dialog)
    ex_btns.addWidget(prot_mgr_btn)
    ex_btns.addStretch()
    ex_lay.addLayout(ex_btns)
    ex_lay.addStretch()
    win.rules_stack.addWidget(tab_excl)

    # ------------------------------------------------------------------ Tab 4: Rule Tester
    tab_test = QFrame()
    tab_test.setObjectName("SurfaceSheet")
    rt_lay = QVBoxLayout(tab_test)
    rt_lay.setContentsMargins(20, 18, 20, 18)
    rt_lay.setSpacing(10)
    rt_row = QHBoxLayout()
    rt_row.setSpacing(8)
    win.tester_path_input = QLineEdit()
    win.tester_path_input.setFixedHeight(32)
    win.tester_path_input.setPlaceholderText("Enter filename or select a file/folder to simulate (dry-run only)...")
    win.tester_path_input.textChanged.connect(win._on_tester_path_changed)
    rt_row.addWidget(win.tester_path_input, stretch=1)
    sim_run_btn = QPushButton("Run simulation")
    sim_run_btn.setObjectName("PrimaryBtn")
    sim_run_btn.setCursor(Qt.CursorShape.PointingHandCursor)
    sim_run_btn.clicked.connect(win._run_rule_tester_simulation)
    sim_folder_btn = QPushButton("Test watched folder")
    sim_folder_btn.setObjectName("OutlinedBtn")
    sim_folder_btn.setCursor(Qt.CursorShape.PointingHandCursor)
    sim_folder_btn.clicked.connect(win._run_watched_folder_simulation)
    rt_row.addWidget(sim_run_btn)
    rt_row.addWidget(sim_folder_btn)
    rt_lay.addLayout(rt_row)

    # Restrained 3-step visual trace + 1-click "teach a rule" confirmation
    win.tester_visual_card = QFrame()
    win.tester_visual_card.setObjectName("SubPanel")
    tv_lay = QVBoxLayout(win.tester_visual_card)
    tv_lay.setContentsMargins(14, 10, 14, 10)
    tv_lay.setSpacing(8)
    trace_row = QHBoxLayout()
    trace_row.setSpacing(8)
    win.tester_step_file = QLabel("Type a filename above to see where DropSort sends it")
    win.tester_step_file.setObjectName("SectionSub")
    win.tester_arrow1 = QLabel("→")
    win.tester_step_reason = QLabel("")
    win.tester_arrow2 = QLabel("→")
    win.tester_step_dest_btn = QPushButton("Destination ▾")
    win.tester_step_dest_btn.setObjectName("OutlinedBtn")
    win.tester_step_dest_btn.setCursor(Qt.CursorShape.PointingHandCursor)
    win.tester_step_dest_btn.setToolTip("Wrong folder? Click to pick another destination and save a rule")
    win.tester_step_dest_btn.clicked.connect(win._open_tester_dest_menu)
    for w in (win.tester_arrow1, win.tester_step_reason, win.tester_arrow2, win.tester_step_dest_btn):
        w.hide()
    trace_row.addWidget(win.tester_step_file)
    trace_row.addWidget(win.tester_arrow1)
    trace_row.addWidget(win.tester_step_reason, stretch=1)
    trace_row.addWidget(win.tester_arrow2)
    trace_row.addWidget(win.tester_step_dest_btn)
    tv_lay.addLayout(trace_row)

    win.tester_teach_bar = QWidget()
    tb_lay = QHBoxLayout(win.tester_teach_bar)
    tb_lay.setContentsMargins(0, 2, 0, 0)
    tb_lay.setSpacing(8)
    win.tester_teach_lbl = QLabel("")
    win.tester_teach_lbl.setWordWrap(True)
    win.tester_teach_save_btn = QPushButton("Save rule")
    win.tester_teach_save_btn.setObjectName("PrimaryBtn")
    win.tester_teach_save_btn.setCursor(Qt.CursorShape.PointingHandCursor)
    win.tester_teach_save_btn.clicked.connect(win._save_tester_learned_rule)
    win.tester_teach_dismiss_btn = QPushButton("Just testing")
    win.tester_teach_dismiss_btn.setObjectName("TextBtn")
    win.tester_teach_dismiss_btn.setCursor(Qt.CursorShape.PointingHandCursor)
    win.tester_teach_dismiss_btn.clicked.connect(lambda: win.tester_teach_bar.hide())
    tb_lay.addWidget(win.tester_teach_lbl, stretch=1)
    tb_lay.addWidget(win.tester_teach_save_btn)
    tb_lay.addWidget(win.tester_teach_dismiss_btn)
    win.tester_teach_bar.hide()
    tv_lay.addWidget(win.tester_teach_bar)
    rt_lay.addWidget(win.tester_visual_card)

    win.tester_trace_output = QPlainTextEdit()
    win.tester_trace_output.setReadOnly(True)
    win.tester_trace_output.setPlaceholderText("Simulation trace and decision explanations will appear here (zero files moved).")
    rt_lay.addWidget(win.tester_trace_output, stretch=1)
    win.rules_stack.addWidget(tab_test)

    # ------------------------------------------------------------------ Tab 5: Templates
    tab_tpl = QFrame()
    tab_tpl.setObjectName("SurfaceSheet")
    tp_lay = QVBoxLayout(tab_tpl)
    tp_lay.setContentsMargins(20, 18, 20, 18)
    tp_lay.setSpacing(10)
    tp_hdr = QLabel("Local template packs import rules as inactive drafts so you can review and test safely before enabling.")
    tp_hdr.setWordWrap(True)
    tp_hdr.setObjectName("SectionSub")
    tp_lay.addWidget(tp_hdr)
    for tpl in BUILTIN_RULE_TEMPLATES:
        row = QFrame()
        row.setObjectName("SubPanel")
        rl = QHBoxLayout(row)
        rl.setContentsMargins(12, 8, 12, 8)
        t_lbl = QLabel(f"{tpl['title']}  —  {tpl['subtitle']} ({len(tpl['rules'])} rules)")
        t_lbl.setWordWrap(True)
        rl.addWidget(t_lbl, stretch=1)
        imp_t_btn = QPushButton("Import as drafts")
        imp_t_btn.setObjectName("OutlinedBtn")
        imp_t_btn.setCursor(Qt.CursorShape.PointingHandCursor)
        imp_t_btn.clicked.connect(lambda _c=False, t=tpl: win._import_builtin_template(t))
        rl.addWidget(imp_t_btn)
        tp_lay.addWidget(row)
    tp_lay.addStretch()
    win.rules_stack.addWidget(tab_tpl)

    layout.addWidget(win.rules_stack, stretch=1)

    win._populate_rule_list()
    win._switch_rules_section(int(getattr(win.config, "rules_active_tab", 0)))
    win._refresh_custom_rules_ui()
    return page
