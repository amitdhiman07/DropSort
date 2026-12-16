"""Reusable Light/Dark FilterableDataTable with search, multi-facet filter, sort, selection & pagination."""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import Any, Callable, Dict, List, Optional, Sequence, Tuple

from PySide6.QtCore import QEvent, QPoint, QPointF, QRectF, QSize, Qt, QTimer, Signal
from PySide6.QtGui import QColor, QMouseEvent, QPainter, QPainterPath, QPen
from PySide6.QtWidgets import (
    QFrame,
    QHBoxLayout,
    QLabel,
    QLineEdit,
    QPushButton,
    QScrollArea,
    QSizePolicy,
    QVBoxLayout,
    QWidget,
)

from dropsort.ui.icons import render_svg_icon, render_svg_pixmap
from dropsort.ui.theme import Palette, category_color
from dropsort.ui.widgets import FloatingDropdownPopup, ModernDropdown, sync_lineedit_clear_icon


@dataclass
class TableColumn:
    """Column specification for FilterableDataTable."""

    key: str
    title: str
    sortable: bool = True
    width: int = 0
    stretch: int = 1
    kind: str = "text"  # "text" | "name" | "status" | "actions"


@dataclass
class TableRow:
    """Row payload and cell values for FilterableDataTable."""

    row_id: str
    cells: Dict[str, str]
    status_tone: str = "success"  # "success" | "warning" | "danger" | "neutral"
    filter_group: str = ""
    icon_name: str = "default"
    icon_color: str = ""
    payload: Any = None
    sort_keys: Dict[str, Any] = field(default_factory=dict)
    actions: Tuple[str, ...] = ("Open", "Undo")


class _SquareCheckBox(QWidget):
    """Crisp 18x18 rounded-square table checkbox."""

    toggled = Signal(bool)

    def __init__(self, checked: bool, palette: Palette, parent: Optional[QWidget] = None) -> None:
        super().__init__(parent)
        self._checked = checked
        self._palette = palette
        self.setFixedSize(18, 18)
        self.setCursor(Qt.CursorShape.PointingHandCursor)

    def isChecked(self) -> bool:
        return self._checked

    def setChecked(self, val: bool) -> None:
        if self._checked != bool(val):
            self._checked = bool(val)
            self.update()

    def apply_palette(self, palette: Palette) -> None:
        self._palette = palette
        self.update()

    def mouseReleaseEvent(self, event: QMouseEvent) -> None:  # noqa: N802
        if event.button() == Qt.MouseButton.LeftButton:
            self._checked = not self._checked
            self.update()
            self.toggled.emit(self._checked)
        super().mouseReleaseEvent(event)

    def paintEvent(self, event) -> None:  # noqa: N802
        p = QPainter(self)
        p.setRenderHint(QPainter.RenderHint.Antialiasing)
        rect = QRectF(1.0, 1.0, 16.0, 16.0)
        dark = self._palette.name == "dark"
        if self._checked:
            fill = QColor("#1680FB") if dark else QColor("#111827")
            p.setPen(Qt.PenStyle.NoPen)
            p.setBrush(fill)
            p.drawRoundedRect(rect, 5.0, 5.0)
            pen = QPen(QColor("#FFFFFF"), 2.0, Qt.PenStyle.SolidLine, Qt.PenCapStyle.RoundCap, Qt.PenJoinStyle.RoundJoin)
            p.setPen(pen)
            path = QPainterPath()
            path.moveTo(4.8, 9.2)
            path.lineTo(7.8, 12.2)
            path.lineTo(13.2, 6.2)
            p.drawPath(path)
        else:
            p.setBrush(QColor("#202634") if dark else QColor("#FFFFFF"))
            p.setPen(QPen(QColor("#475569") if dark else QColor("#CBD5E1"), 1.3))
            p.drawRoundedRect(rect, 5.0, 5.0)
        p.end()


class _ElidedLabel(QLabel):
    """Single-line label that elides overflow cleanly without pushing column widths."""

    def __init__(self, text: str, parent: Optional[QWidget] = None) -> None:
        super().__init__(text, parent)
        self._full_text = text
        self.setTextFormat(Qt.TextFormat.PlainText)

    def fullText(self) -> str:
        return self._full_text

    def eventFilter(self, watched, event) -> bool:  # noqa: N802
        if watched is self.scroll.viewport() and event.type() == QEvent.Type.Resize:
            self._sync_header_margin()
        return super().eventFilter(watched, event)

    def resizeEvent(self, event) -> None:  # noqa: N802
        super().resizeEvent(event)
        self._sync_elide()

    def showEvent(self, event) -> None:  # noqa: N802
        super().showEvent(event)
        self._sync_elide()

    def _sync_elide(self) -> None:
        avail = self.contentsRect().width()
        if avail <= 4:
            return
        elided = self.fontMetrics().elidedText(self._full_text, Qt.TextElideMode.ElideRight, avail)
        if elided != self.text():
            super().setText(elided)


class _TableRowWidget(QFrame):
    """Rendered table row with selection, avatar/icon cell, status pill, and inline actions."""

    def __init__(
        self,
        row: TableRow,
        columns: Sequence[TableColumn],
        checked: bool,
        palette: Palette,
        on_toggle: Callable[[str, bool], None],
        on_action: Callable[[str, str], None],
        on_context: Optional[Callable[[str, QPoint], None]] = None,
    ) -> None:
        super().__init__()
        self._row = row
        self._on_context = on_context
        self._palette = palette
        self.setObjectName("DataTableRow")
        self.setFixedHeight(48)

        lay = QHBoxLayout(self)
        lay.setContentsMargins(16, 0, 16, 0)
        lay.setSpacing(12)

        self.chk = _SquareCheckBox(checked, palette, self)
        self.chk.toggled.connect(lambda val, rid=row.row_id: on_toggle(rid, val))
        lay.addWidget(self.chk, alignment=Qt.AlignmentFlag.AlignVCenter)

        dark = palette.name == "dark"
        text_main = "#F9FAFB" if dark else "#111827"
        text_sub = "#94A3B8" if dark else "#4B5563"

        for col in columns:
            val = row.cells.get(col.key, "")
            if col.kind == "name":
                cell = QWidget()
                c_lay = QHBoxLayout(cell)
                c_lay.setContentsMargins(0, 0, 0, 0)
                c_lay.setSpacing(9)
                icon_col = row.icon_color or category_color(row.filter_group or "", palette.name)
                badge = QLabel()
                badge.setFixedSize(26, 26)
                badge.setAlignment(Qt.AlignmentFlag.AlignCenter)
                badge.setStyleSheet(
                    f"background-color: {'#252C3B' if dark else '#F1F5F9'}; "
                    "border-radius: 13px; border: none;"
                )
                badge.setPixmap(render_svg_pixmap(row.icon_name or "default", color=icon_col, size=14))
                c_lay.addWidget(badge)

                lbl = _ElidedLabel(val)
                lbl.setStyleSheet(
                    f"color: {text_main}; font-size: 12.5px; font-weight: 600; background: transparent;"
                )
                lbl.setMinimumWidth(0)
                lbl.setSizePolicy(QSizePolicy.Policy.Ignored, QSizePolicy.Policy.Preferred)
                c_lay.addWidget(lbl, stretch=1)
                self._apply_col_sizing(cell, col)
                lay.addWidget(cell, stretch=col.stretch)
            elif col.kind == "status":
                wrap = QWidget()
                w_lay = QHBoxLayout(wrap)
                w_lay.setContentsMargins(0, 0, 0, 0)
                w_lay.setSpacing(0)
                pill = QLabel(f"● {val}")
                bg, fg = self._status_colors(row.status_tone, dark)
                pill.setStyleSheet(
                    f"background-color: {bg}; color: {fg}; border-radius: 10px; "
                    "padding: 3px 9px; font-size: 11px; font-weight: 600;"
                )
                w_lay.addWidget(pill, alignment=Qt.AlignmentFlag.AlignLeft | Qt.AlignmentFlag.AlignVCenter)
                w_lay.addStretch()
                self._apply_col_sizing(wrap, col)
                lay.addWidget(wrap, stretch=col.stretch)
            elif col.kind == "actions":
                wrap = QWidget()
                a_lay = QHBoxLayout(wrap)
                a_lay.setContentsMargins(0, 0, 0, 0)
                a_lay.setSpacing(6)
                for act_label in row.actions:
                    btn = QPushButton(act_label)
                    btn.setObjectName("TableRowActionBtn")
                    btn.setCursor(Qt.CursorShape.PointingHandCursor)
                    btn.clicked.connect(lambda _c=False, rid=row.row_id, a=act_label: on_action(rid, a))
                    a_lay.addWidget(btn)
                a_lay.addStretch()
                self._apply_col_sizing(wrap, col)
                lay.addWidget(wrap, stretch=col.stretch)
            else:
                lbl = _ElidedLabel(val)
                lbl.setStyleSheet(
                    f"color: {text_sub}; font-size: 12px; font-weight: 500; background: transparent;"
                )
                self._apply_col_sizing(lbl, col)
                lay.addWidget(lbl, stretch=col.stretch)

    def contextMenuEvent(self, event) -> None:  # noqa: N802
        if self._on_context is not None:
            self._on_context(self._row.row_id, event.globalPos())
            event.accept()
            return
        super().contextMenuEvent(event)

    @staticmethod
    def _apply_col_sizing(w: QWidget, col: TableColumn) -> None:
        if col.width > 0 and col.stretch == 0:
            w.setFixedWidth(col.width)
            w.setSizePolicy(QSizePolicy.Policy.Fixed, QSizePolicy.Policy.Preferred)
        else:
            w.setSizePolicy(QSizePolicy.Policy.Ignored, QSizePolicy.Policy.Preferred)
            w.setMinimumWidth(col.width if col.width > 0 else 0)

    @staticmethod
    def _status_colors(tone: str, dark: bool) -> Tuple[str, str]:
        if tone == "success":
            return ("#143324", "#4ADE80") if dark else ("#DCFCE7", "#15803D")
        if tone == "warning":
            return ("#3D2B14", "#FBBF24") if dark else ("#FEF3C7", "#B45309")
        if tone == "danger":
            return ("#3A181D", "#FB7185") if dark else ("#FEE2E2", "#DC2626")
        return ("#252B3B", "#CBD5E1") if dark else ("#F1F5F9", "#475569")


class FilterableDataTable(QFrame):
    """Editorial Light/Dark table with search, status/group filter menu, sort, selection & pagination."""

    action_triggered = Signal(str, str)  # row_id, action_label
    context_menu_requested = Signal(str, QPoint)  # row_id, global position
    bulk_action_triggered = Signal(list)  # list[row_id]
    cta_triggered = Signal()
    selection_changed = Signal(int)

    def __init__(
        self,
        columns: Sequence[TableColumn],
        palette: Palette,
        item_noun: str = "items",
        search_placeholder: str = "Search items…",
        cta_label: str = "",
        bulk_label: str = "Undo selected",
        parent: Optional[QWidget] = None,
    ) -> None:
        super().__init__(parent)
        self.setObjectName("FilterableDataTable")
        self._palette = palette
        self._columns = list(columns)
        self._item_noun = item_noun
        self._cta_label = cta_label
        self._bulk_label = bulk_label

        self._all_rows: List[TableRow] = []
        self._filtered_rows: List[TableRow] = []
        self._selected_ids: set[str] = set()
        self._status_filter: str = "All"
        self._group_filter: str = "All"
        self._sort_key: str = ""
        self._sort_desc: bool = False
        self._page: int = 1
        self._page_size: int = 10
        self._header_btns: Dict[str, QPushButton] = {}

        root = QVBoxLayout(self)
        root.setContentsMargins(0, 0, 0, 0)
        root.setSpacing(0)

        # Top Toolbar
        self.toolbar = QFrame()
        self.toolbar.setObjectName("DataTableToolbar")
        tb_lay = QHBoxLayout(self.toolbar)
        tb_lay.setContentsMargins(18, 14, 18, 12)
        tb_lay.setSpacing(10)

        self.selection_lbl = QLabel(f"0 {self._item_noun}")
        tb_lay.addWidget(self.selection_lbl)

        self.bulk_btn = QPushButton(self._bulk_label)
        self.bulk_btn.setObjectName("OutlinedBtn")
        self.bulk_btn.setCursor(Qt.CursorShape.PointingHandCursor)
        self.bulk_btn.clicked.connect(lambda: self.bulk_action_triggered.emit(list(self._selected_ids)))
        self.bulk_btn.hide()
        tb_lay.addWidget(self.bulk_btn)
        tb_lay.addStretch()

        self.search_input = QLineEdit()
        self.search_input.setObjectName("TableSearchInput")
        self.search_input.setPlaceholderText(search_placeholder)
        self.search_input.setClearButtonEnabled(True)
        self.search_input.setFixedSize(220, 34)
        self.search_input.textChanged.connect(self._on_search_changed)
        tb_lay.addWidget(self.search_input)

        self.filter_btn = QPushButton("Filter")
        self.filter_btn.setObjectName("TableFilterBtn")
        self.filter_btn.setCursor(Qt.CursorShape.PointingHandCursor)
        self.filter_btn.setFixedHeight(34)
        self.filter_btn.clicked.connect(self._open_filter_menu)
        tb_lay.addWidget(self.filter_btn)

        self.cta_btn = QPushButton(cta_label)
        self.cta_btn.setObjectName("TableCtaBtn")
        self.cta_btn.setCursor(Qt.CursorShape.PointingHandCursor)
        self.cta_btn.setFixedHeight(34)
        self.cta_btn.clicked.connect(self.cta_triggered.emit)
        self.cta_btn.setVisible(bool(cta_label))
        tb_lay.addWidget(self.cta_btn)
        root.addWidget(self.toolbar)

        # Column Header Strip
        self.header_bar = QFrame()
        self.header_bar.setObjectName("DataTableHeader")
        self._hdr_lay = QHBoxLayout(self.header_bar)
        self._hdr_lay.setContentsMargins(16, 9, 16, 9)
        self._hdr_lay.setSpacing(12)

        self.select_all_chk = _SquareCheckBox(False, palette, self)
        self.select_all_chk.toggled.connect(self._on_toggle_all)
        self._hdr_lay.addWidget(self.select_all_chk, alignment=Qt.AlignmentFlag.AlignVCenter)

        for col in self._columns:
            btn = QPushButton(f"{col.title}  ↕" if col.sortable else col.title)
            btn.setObjectName("DataTableColBtn")
            btn.setProperty("col_title", col.title)
            btn.setProperty("sortable", "true" if col.sortable else "false")
            if col.sortable:
                btn.setCursor(Qt.CursorShape.PointingHandCursor)
                btn.clicked.connect(lambda _c=False, k=col.key: self.sort_by(k))
            _TableRowWidget._apply_col_sizing(btn, col)
            self._hdr_lay.addWidget(btn, stretch=col.stretch)
            self._header_btns[col.key] = btn
        root.addWidget(self.header_bar)
        self.header_bar.installEventFilter(self)

        # Scrollable Page Rows
        self.scroll = QScrollArea()
        self.scroll.setWidgetResizable(True)
        self.scroll.setHorizontalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOff)
        self.scroll.setFrameShape(QFrame.Shape.NoFrame)
        self._rows_holder = QWidget()
        self._rows_holder.setObjectName("ScrollContainer")
        self._rows_lay = QVBoxLayout(self._rows_holder)
        self._rows_lay.setContentsMargins(0, 0, 0, 0)
        self._rows_lay.setSpacing(0)
        self.scroll.setWidget(self._rows_holder)
        self.scroll.viewport().installEventFilter(self)
        self.scroll.verticalScrollBar().rangeChanged.connect(lambda _a, _b: self._sync_header_margin())
        root.addWidget(self.scroll, stretch=1)

        # Pagination Footer
        self.footer = QFrame()
        self.footer.setObjectName("DataTableFooter")
        f_lay = QHBoxLayout(self.footer)
        f_lay.setContentsMargins(18, 10, 18, 12)
        f_lay.setSpacing(8)

        self.show_lbl = QLabel("Show")
        f_lay.addWidget(self.show_lbl)

        self.page_size_combo = ModernDropdown(palette, compact=True)
        self.page_size_combo.addItem("10", 10)
        self.page_size_combo.addItem("25", 25)
        self.page_size_combo.addItem("50", 50)
        self.page_size_combo.setFixedSize(70, 28)
        self.page_size_combo.currentIndexChanged.connect(self._on_page_size_changed)
        f_lay.addWidget(self.page_size_combo)

        self.per_page_lbl = QLabel(f"{self._item_noun} per page")
        f_lay.addWidget(self.per_page_lbl)
        f_lay.addStretch()

        self.pager_layout = QHBoxLayout()
        self.pager_layout.setContentsMargins(0, 0, 0, 0)
        self.pager_layout.setSpacing(4)
        f_lay.addLayout(self.pager_layout)
        root.addWidget(self.footer)

        self.apply_palette(palette)

    def set_rows(self, rows: Sequence[TableRow]) -> None:
        self._all_rows = list(rows)
        valid_ids = {r.row_id for r in self._all_rows}
        self._selected_ids &= valid_ids
        self._page = 1
        self._recompute()

    def selected_row_ids(self) -> List[str]:
        return [r.row_id for r in self._all_rows if r.row_id in self._selected_ids]

    def set_filter(self, status: Optional[str] = None, group: Optional[str] = None) -> None:
        if status is not None:
            self._status_filter = status
        if group is not None:
            self._group_filter = group
        self._page = 1
        self._update_filter_btn_text()
        self._recompute()

    def sort_by(self, key: str) -> None:
        if self._sort_key == key:
            self._sort_desc = not self._sort_desc
        else:
            self._sort_key = key
            self._sort_desc = False
        for k, btn in self._header_btns.items():
            title = str(btn.property("col_title") or k)
            if btn.property("sortable") != "true":
                continue
            if k == self._sort_key:
                arrow = "↓" if self._sort_desc else "↑"
                btn.setText(f"{title}  {arrow}")
            else:
                btn.setText(f"{title}  ↕")
        self._page = 1
        self._recompute()

    def set_page(self, page_num: int) -> None:
        total_pages = max(1, (len(self._filtered_rows) + self._page_size - 1) // self._page_size)
        self._page = max(1, min(int(page_num), total_pages))
        self._render_current_page()

    def _on_search_changed(self, _txt: str) -> None:
        self._page = 1
        self._recompute()

    def _on_page_size_changed(self, _idx: int) -> None:
        self._page_size = int(self.page_size_combo.currentData() or 10)
        self._page = 1
        self._render_current_page()

    def _on_toggle_all(self, checked: bool) -> None:
        if checked:
            for r in self._filtered_rows:
                self._selected_ids.add(r.row_id)
        else:
            for r in self._filtered_rows:
                self._selected_ids.discard(r.row_id)
        self._sync_selection_ui()
        self._render_current_page()

    def _on_row_toggled(self, row_id: str, checked: bool) -> None:
        if checked:
            self._selected_ids.add(row_id)
        else:
            self._selected_ids.discard(row_id)
        self._sync_selection_ui()

    def _open_filter_menu(self) -> None:
        """Status and Category filters in one dropdown, current choice checkmarked."""
        status_vals = list(dict.fromkeys(r.cells.get("status", "") for r in self._all_rows if r.cells.get("status")))
        group_vals = sorted({r.filter_group for r in self._all_rows if r.filter_group})

        popup = FloatingDropdownPopup(self._palette, compact=True, parent=self)
        popup.add_header("Status")
        popup.add_option("All statuses", userData=("status", "All"), checked=self._status_filter == "All")
        for sv in status_vals:
            popup.add_option(sv, userData=("status", sv), checked=self._status_filter == sv)
        popup.add_header("Category")
        popup.add_option("All categories", userData=("group", "All"), checked=self._group_filter == "All")
        for gv in group_vals:
            popup.add_option(gv, userData=("group", gv), checked=self._group_filter == gv)
        if self._status_filter != "All" or self._group_filter != "All":
            popup.add_separator()
            popup.add_option("Clear filters", userData=("clear",), checked=False)  # aligned with rows above

        def _chosen(_idx: int, data: object) -> None:
            if not isinstance(data, tuple) or not data:
                return
            if data[0] == "status":
                self.set_filter(status=data[1])
            elif data[0] == "group":
                self.set_filter(group=data[1])
            elif data[0] == "clear":
                self.set_filter("All", "All")

        popup.item_selected.connect(_chosen)
        self._filter_popup = popup  # keep alive while open
        popup.popup_below(self.filter_btn, min_width=220)

    def _update_filter_btn_text(self) -> None:
        active_cnt = int(self._status_filter != "All") + int(self._group_filter != "All")
        self.filter_btn.setText(f"Filter ({active_cnt})" if active_cnt else "Filter")

    def _recompute(self) -> None:
        q = self.search_input.text().strip().lower()
        rows: List[TableRow] = []
        for r in self._all_rows:
            if self._status_filter != "All" and r.cells.get("status", "") != self._status_filter:
                continue
            if self._group_filter != "All" and r.filter_group != self._group_filter:
                continue
            if q:
                hay = " ".join(str(v) for v in r.cells.values()).lower()
                if q not in hay:
                    continue
            rows.append(r)

        if self._sort_key:
            def _sort_val(item: TableRow):
                if self._sort_key in item.sort_keys:
                    return item.sort_keys[self._sort_key]
                return item.cells.get(self._sort_key, "").lower()

            rows.sort(key=_sort_val, reverse=self._sort_desc)

        self._filtered_rows = rows
        self._sync_selection_ui()
        self._render_current_page()

    def _sync_selection_ui(self) -> None:
        filtered_ids = {r.row_id for r in self._filtered_rows}
        sel_in_view = len(self._selected_ids & filtered_ids)
        if sel_in_view > 0:
            self.selection_lbl.setText(f"{sel_in_view} {self._item_noun} selected")
        else:
            self.selection_lbl.setText(f"{len(self._filtered_rows)} {self._item_noun}")
        all_checked = bool(self._filtered_rows) and sel_in_view == len(self._filtered_rows)
        self.select_all_chk.setChecked(all_checked)
        self.bulk_btn.setVisible(sel_in_view > 0 and bool(self._bulk_label))
        self.selection_changed.emit(sel_in_view)

    def _render_current_page(self) -> None:
        while self._rows_lay.count():
            item = self._rows_lay.takeAt(0)
            w = item.widget()
            if w is not None:
                w.hide()
                w.setParent(None)
                w.deleteLater()

        total = len(self._filtered_rows)
        total_pages = max(1, (total + self._page_size - 1) // self._page_size)
        if self._page > total_pages:
            self._page = total_pages
        start = (self._page - 1) * self._page_size
        page_slice = self._filtered_rows[start : start + self._page_size]

        if not page_slice:
            empty = QLabel("No matching items.")
            empty.setAlignment(Qt.AlignmentFlag.AlignCenter)
            empty.setStyleSheet(
                f"color: {self._palette.text_muted}; padding: 36px; font-size: 13px; background: transparent;"
            )
            self._rows_lay.addWidget(empty)
        else:
            for r in page_slice:
                row_w = _TableRowWidget(
                    r,
                    self._columns,
                    checked=r.row_id in self._selected_ids,
                    palette=self._palette,
                    on_toggle=self._on_row_toggled,
                    on_action=self.action_triggered.emit,
                    on_context=self.context_menu_requested.emit,
                )
                self._rows_lay.addWidget(row_w)
        self._rows_lay.addStretch()
        self._render_pager(total_pages)
        self._sync_header_margin()
        QTimer.singleShot(0, self._sync_header_margin)

    def _sync_header_margin(self) -> None:
        vp = self.scroll.viewport()
        hdr_w = self.header_bar.width()
        vp_w = vp.width()
        if hdr_w <= 0 or vp_w <= 0:
            return
        hdr_x = self.header_bar.mapTo(self, QPoint(0, 0)).x()
        vp_x = vp.mapTo(self, QPoint(0, 0)).x()
        left_off = max(0, vp_x - hdr_x)
        right_off = max(0, (hdr_x + hdr_w) - (vp_x + vp_w))
        cur = self._hdr_lay.contentsMargins()
        target = (16 + left_off, 9, 16 + right_off, 9)
        if (cur.left(), cur.top(), cur.right(), cur.bottom()) != target:
            self._hdr_lay.setContentsMargins(*target)
            self._hdr_lay.activate()

    def eventFilter(self, watched, event) -> bool:  # noqa: N802
        if watched in (self.scroll.viewport(), self.header_bar) and event.type() == QEvent.Type.Resize:
            self._sync_header_margin()
        return super().eventFilter(watched, event)

    def resizeEvent(self, event) -> None:  # noqa: N802
        super().resizeEvent(event)
        self._sync_header_margin()

    def showEvent(self, event) -> None:  # noqa: N802
        super().showEvent(event)
        self._sync_header_margin()
        QTimer.singleShot(0, self._sync_header_margin)

    def _render_pager(self, total_pages: int) -> None:
        while self.pager_layout.count():
            item = self.pager_layout.takeAt(0)
            w = item.widget()
            if w is not None:
                w.hide()
                w.setParent(None)
                w.deleteLater()

        pages: List[Optional[int]] = []
        if total_pages <= 6:
            pages = list(range(1, total_pages + 1))
        else:
            pages = [1]
            if self._page > 3:
                pages.append(None)
            for p in range(max(2, self._page - 1), min(total_pages, self._page + 2)):
                pages.append(p)
            if self._page < total_pages - 2:
                pages.append(None)
            pages.append(total_pages)

        for p_num in pages:
            if p_num is None:
                dots = QLabel("…")
                dots.setStyleSheet(f"color: {self._palette.text_muted}; padding: 0px 4px;")
                self.pager_layout.addWidget(dots)
                continue
            btn = QPushButton(str(p_num))
            btn.setObjectName("TablePageBtn")
            btn.setFixedSize(28, 28)
            btn.setProperty("active", "true" if p_num == self._page else "false")
            btn.setCursor(Qt.CursorShape.PointingHandCursor)
            btn.clicked.connect(lambda _c=False, target=p_num: self.set_page(target))
            self.pager_layout.addWidget(btn)

    def apply_palette(self, palette: Palette) -> None:
        self._palette = palette
        dark = palette.name == "dark"
        card_bg = "#1C2029" if dark else "#FFFFFF"
        hdr_bg = "#232834" if dark else "#F8FAFC"
        border = "#2D3342" if dark else "#E5E7EB"
        row_hover = "#252B39" if dark else "#F8FAFC"
        text_main = "#F9FAFB" if dark else "#111827"
        text_muted = "#94A3B8" if dark else "#64748B"
        cta_bg = "#1680FB" if dark else "#111827"
        cta_hover = "#3B95FF" if dark else "#1F2937"
        input_bg = "#252B39" if dark else "#F8FAFC"
        page_active_bg = "#1680FB" if dark else "#111827"

        self.setStyleSheet(
            f"#FilterableDataTable {{ background-color: {card_bg}; border: 1px solid {border}; border-radius: 16px; }} "
            f"#DataTableToolbar {{ background: transparent; border-bottom: 1px solid {border}; }} "
            f"#DataTableHeader {{ background-color: {hdr_bg}; border-bottom: 1px solid {border}; }} "
            f"#DataTableRow {{ background: transparent; border-bottom: 1px solid {border}; }} "
            f"#DataTableRow:hover {{ background-color: {row_hover}; }} "
            f"#DataTableFooter {{ background: transparent; border-top: 1px solid {border}; }} "
            f"QPushButton#DataTableColBtn {{ background: transparent; border: none; color: {text_muted}; "
            "font-size: 11.5px; font-weight: 600; text-align: left; padding: 2px 0px; } "
            f"QPushButton#DataTableColBtn:hover {{ color: {text_main}; }} "
            f"QLineEdit#TableSearchInput {{ background-color: {input_bg}; color: {text_main}; "
            f"border: 1px solid {border}; border-radius: 9px; padding: 0px 10px; font-size: 12px; }} "
            f"QPushButton#TableFilterBtn {{ background-color: {card_bg}; color: {text_main}; "
            f"border: 1px solid {border}; border-radius: 9px; padding: 0px 12px; font-size: 12px; font-weight: 600; }} "
            f"QPushButton#TableFilterBtn:hover {{ background-color: {row_hover}; }} "
            f"QPushButton#TableCtaBtn {{ background-color: {cta_bg}; color: #FFFFFF; border: none; "
            "border-radius: 9px; padding: 0px 14px; font-size: 12px; font-weight: 600; } "
            f"QPushButton#TableCtaBtn:hover {{ background-color: {cta_hover}; }} "
            f"QPushButton#TableRowActionBtn {{ background-color: {card_bg}; color: {text_muted}; "
            f"border: 1px solid {border}; border-radius: 8px; padding: 3px 9px; font-size: 11px; font-weight: 600; }} "
            f"QPushButton#TableRowActionBtn:hover {{ background-color: {row_hover}; color: {text_main}; }} "
            f"QPushButton#TablePageBtn {{ background: transparent; border: 1px solid transparent; "
            f"border-radius: 7px; color: {text_muted}; font-size: 11.5px; font-weight: 600; }} "
            f"QPushButton#TablePageBtn:hover {{ background-color: {row_hover}; color: {text_main}; }} "
            f"QPushButton#TablePageBtn[active=\"true\"] {{ background-color: {page_active_bg}; color: #FFFFFF; }}"
        )
        self.selection_lbl.setStyleSheet(f"color: {text_muted}; font-size: 12px; font-weight: 500;")
        self.show_lbl.setStyleSheet(f"color: {text_muted}; font-size: 11.5px;")
        self.per_page_lbl.setStyleSheet(f"color: {text_muted}; font-size: 11.5px;")
        self.page_size_combo.apply_palette(palette)
        self.select_all_chk.apply_palette(palette)
        sync_lineedit_clear_icon(self.search_input, palette)
        self._render_current_page()
