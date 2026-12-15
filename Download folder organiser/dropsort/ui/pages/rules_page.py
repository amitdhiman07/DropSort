"""Rules editor page builder for DropSort."""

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
    QVBoxLayout,
    QWidget,
)

if TYPE_CHECKING:
    from dropsort.ui.main_window import DropSortMainWindow


def build_rules_page(win: DropSortMainWindow) -> QWidget:
    """Build the Rules page (PDF topics, custom keyword rules, and extensions)."""
    page = QWidget()
    layout = QVBoxLayout(page)
    layout.setContentsMargins(0, 0, 0, 0)
    layout.setSpacing(12)

    sheet = QFrame()
    sheet.setObjectName("SurfaceSheet")
    split = QHBoxLayout(sheet)
    split.setContentsMargins(0, 0, 0, 0)
    split.setSpacing(0)

    left_col = QFrame()
    left_col.setFixedWidth(350)
    left_col.setObjectName("SplitLeftCol")
    l_lay = QVBoxLayout(left_col)
    l_lay.setContentsMargins(14, 16, 14, 14)
    l_lay.setSpacing(8)

    mode_row = QHBoxLayout()
    mode_row.setSpacing(5)
    win.rule_mode_pdf_btn = QPushButton("PDFs")
    win.rule_mode_pdf_btn.setObjectName("CategoryChip")
    win.rule_mode_pdf_btn.setProperty("active", "true")
    win.rule_mode_pdf_btn.setToolTip("PDF content & filename subfolder rules")
    win.rule_mode_pdf_btn.setCursor(Qt.CursorShape.PointingHandCursor)
    win.rule_mode_pdf_btn.clicked.connect(lambda: win._switch_rule_mode("pdf"))

    win.rule_mode_custom_btn = QPushButton("Keywords")
    win.rule_mode_custom_btn.setObjectName("CategoryChip")
    win.rule_mode_custom_btn.setProperty("active", "false")
    win.rule_mode_custom_btn.setToolTip("Custom filename keyword routing rules")
    win.rule_mode_custom_btn.setCursor(Qt.CursorShape.PointingHandCursor)
    win.rule_mode_custom_btn.clicked.connect(lambda: win._switch_rule_mode("custom"))

    win.rule_mode_ext_btn = QPushButton("Extensions")
    win.rule_mode_ext_btn.setObjectName("CategoryChip")
    win.rule_mode_ext_btn.setProperty("active", "false")
    win.rule_mode_ext_btn.setToolTip("File extension routing rules per category")
    win.rule_mode_ext_btn.setCursor(Qt.CursorShape.PointingHandCursor)
    win.rule_mode_ext_btn.clicked.connect(lambda: win._switch_rule_mode("extensions"))

    win.rule_mode_domains_btn = QPushButton("Sources")
    win.rule_mode_domains_btn.setObjectName("CategoryChip")
    win.rule_mode_domains_btn.setProperty("active", "false")
    win.rule_mode_domains_btn.setToolTip("Website origin domain routing rules (e.g. stripe.com, github.com)")
    win.rule_mode_domains_btn.setCursor(Qt.CursorShape.PointingHandCursor)
    win.rule_mode_domains_btn.clicked.connect(lambda: win._switch_rule_mode("domains"))

    mode_row.addWidget(win.rule_mode_pdf_btn)
    mode_row.addWidget(win.rule_mode_custom_btn)
    mode_row.addWidget(win.rule_mode_ext_btn)
    mode_row.addWidget(win.rule_mode_domains_btn)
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
    del_btn.setToolTip("Remove selected custom rule or category (asks confirmation)")
    del_btn.setCursor(Qt.CursorShape.PointingHandCursor)
    del_btn.clicked.connect(win._remove_rule_category)
    add_row.addWidget(del_btn)
    l_lay.addLayout(add_row)
    split.addWidget(left_col)

    right_col = QWidget()
    r_lay = QVBoxLayout(right_col)
    r_lay.setContentsMargins(24, 20, 24, 20)
    r_lay.setSpacing(12)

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
    r_lay.addSpacing(8)

    test_box = QFrame()
    test_box.setObjectName("SubPanel")
    t_lay = QVBoxLayout(test_box)
    t_lay.setContentsMargins(16, 14, 16, 14)
    t_lay.setSpacing(8)

    t_top = QHBoxLayout()
    t_title = QLabel("Test any filename or PDF")
    t_title.setStyleSheet("font-size: 14px; font-weight: 600; background: transparent;")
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

    win.pdf_test_label = QLabel("Type a filename above or choose a PDF to inspect its exact destination folder.")
    win.pdf_test_label.setObjectName("SectionSub")
    win.pdf_test_label.setWordWrap(True)
    t_lay.addWidget(win.pdf_test_label)
    r_lay.addWidget(test_box)
    r_lay.addStretch()

    split.addWidget(right_col, stretch=1)
    layout.addWidget(sheet, stretch=1)

    win._populate_rule_list()
    return page
