"""Virtualized QListView + QStyledItemDelegate components for zero-lag Latest, Preview, and History lists."""

from __future__ import annotations

from dataclasses import dataclass
import os
from pathlib import Path
from typing import Callable, List, Optional, Tuple

from PySide6.QtCore import (
    QAbstractListModel,
    QEvent,
    QModelIndex,
    QPoint,
    QRect,
    QRectF,
    QSize,
    Qt,
    Signal,
)
from PySide6.QtGui import (
    QColor,
    QContextMenuEvent,
    QFont,
    QFontMetrics,
    QMouseEvent,
    QPainter,
    QPainterPath,
    QPen,
)
from PySide6.QtWidgets import (
    QAbstractItemView,
    QListView,
    QStyleOptionViewItem,
    QStyledItemDelegate,
    QToolTip,
    QWidget,
)

from dropsort.organizer import MovePlan
from dropsort.platform_utils import batch_paths_exist
from dropsort.storage import MoveRecord
from dropsort.ui.icons import render_svg_pixmap
from dropsort.ui.theme import Palette, category_color
from dropsort.ui.widgets import format_bytes, format_clock_time, format_relative_time


def _make_font(base: QFont, px: float, weight: QFont.Weight = QFont.Weight.Normal) -> QFont:
    f = QFont(base)
    f.setPixelSize(int(px))
    f.setWeight(weight)
    return f


def _draw_row_separator(painter: QPainter, rect: QRect, palette: Palette) -> None:
    painter.setPen(QPen(QColor(palette.border_subtle), 1))
    painter.drawLine(rect.left(), rect.bottom(), rect.right(), rect.bottom())


def _draw_icon_button(
    painter: QPainter,
    rect: QRect,
    icon_name: str,
    enabled: bool,
    hovered: bool,
    palette: Palette,
    size: int = 16,
) -> None:
    if enabled and hovered:
        painter.save()
        painter.setRenderHint(QPainter.RenderHint.Antialiasing)
        painter.setPen(Qt.PenStyle.NoPen)
        painter.setBrush(QColor(palette.bg_input))
        painter.drawRoundedRect(QRectF(rect), 8.0, 8.0)
        painter.restore()
    color = palette.text_primary if (enabled and hovered) else (palette.text_muted if enabled else palette.border)
    pm = render_svg_pixmap(icon_name, color=color, size=size)
    ix = rect.left() + (rect.width() - size) // 2
    iy = rect.top() + (rect.height() - size) // 2
    painter.save()
    if not enabled:
        painter.setOpacity(0.42)
    painter.drawPixmap(ix, iy, pm)
    painter.restore()


# ==============================================================================
# Base Virtualized Interactive ListView
# ==============================================================================
class _InteractiveListView(QListView):
    """Smooth per-pixel scrolling list view with lightweight hover/hit-test dispatch."""

    def __init__(self, parent: Optional[QWidget] = None) -> None:
        super().__init__(parent)
        self.setObjectName("VirtualList")
        self.setMouseTracking(True)
        self.setFrameShape(QListView.Shape.NoFrame)
        self.setVerticalScrollMode(QAbstractItemView.ScrollMode.ScrollPerPixel)
        self.setHorizontalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOff)
        self.setSelectionMode(QAbstractItemView.SelectionMode.SingleSelection)
        self.setEditTriggers(QAbstractItemView.EditTrigger.NoEditTriggers)
        self.setResizeMode(QListView.ResizeMode.Adjust)
        self.hover_row: int = -1
        self.hover_action: str = ""
        self._hover_tip: str = ""

    def _hit_at(self, pos: QPoint) -> Tuple[int, str, QRect, str]:
        idx = self.indexAt(pos)
        if not idx.isValid():
            return -1, "", QRect(), ""
        delegate = self.itemDelegate()
        if hasattr(delegate, "hit_test"):
            act, arect, tip = delegate.hit_test(self.visualRect(idx), idx, pos)
            return idx.row(), act, arect, tip
        return idx.row(), "", QRect(), ""

    def _clear_hover(self) -> None:
        old_row = self.hover_row
        self.hover_row = -1
        self.hover_action = ""
        self._hover_tip = ""
        self.unsetCursor()
        if old_row >= 0 and self.model() is not None:
            idx = self.model().index(old_row, 0)
            if idx.isValid():
                self.viewport().update(self.visualRect(idx))

    def leaveEvent(self, event) -> None:  # noqa: N802
        self._clear_hover()
        super().leaveEvent(event)

    def mouseMoveEvent(self, event: QMouseEvent) -> None:  # noqa: N802
        pos = event.position().toPoint()
        row, act, _rect, tip = self._hit_at(pos)
        old_row, old_act = self.hover_row, self.hover_action
        if row != old_row or act != old_act:
            self.hover_row = row
            self.hover_action = act
            self._hover_tip = tip
            if act:
                self.setCursor(Qt.CursorShape.PointingHandCursor)
            else:
                self.unsetCursor()
            if self.model() is not None:
                if old_row >= 0:
                    old_idx = self.model().index(old_row, 0)
                    if old_idx.isValid():
                        self.viewport().update(self.visualRect(old_idx))
                if row >= 0 and row != old_row:
                    new_idx = self.model().index(row, 0)
                    if new_idx.isValid():
                        self.viewport().update(self.visualRect(new_idx))
                elif row >= 0:
                    cur_idx = self.model().index(row, 0)
                    if cur_idx.isValid():
                        self.viewport().update(self.visualRect(cur_idx))
        super().mouseMoveEvent(event)

    def viewportEvent(self, event: QEvent) -> bool:
        if event.type() == QEvent.Type.ToolTip:
            pos = event.pos()  # type: ignore[attr-defined]
            _, _, _, tip = self._hit_at(pos)
            if tip:
                QToolTip.showText(self.viewport().mapToGlobal(pos), tip, self.viewport())
            else:
                QToolTip.hideText()
            return True
        return super().viewportEvent(event)


# ==============================================================================
# 1. Latest View (Model + Delegate + ListView)
# ==============================================================================
@dataclass
class LatestEntry:
    record: MoveRecord
    exists: bool
    dest_text: str
    sub_text: str
    size_text: str
    time_text: str


class LatestModel(QAbstractListModel):
    def __init__(self, parent: Optional[QWidget] = None) -> None:
        super().__init__(parent)
        self.entries: List[LatestEntry] = []

    def rowCount(self, parent: QModelIndex = QModelIndex()) -> int:
        return 0 if parent.isValid() else len(self.entries)

    def data(self, index: QModelIndex, role: int = Qt.ItemDataRole.DisplayRole):
        if not index.isValid() or not (0 <= index.row() < len(self.entries)):
            return None
        if role == Qt.ItemDataRole.UserRole:
            return self.entries[index.row()]
        return None

    def set_records(self, records: List[MoveRecord]) -> None:
        self.beginResetModel()
        exist_map = batch_paths_exist(rec.dest_path for rec in records)
        entries: List[LatestEntry] = []
        for rec in records:
            norm_key = os.path.normcase(os.path.normpath(rec.dest_path))
            exists = exist_map.get(norm_key, False)
            src_name = Path(rec.source_root).name or "Downloads"
            if rec.content_snippet:
                sub = f'{src_name} • "{rec.content_snippet}"'
            else:
                sub = f"{src_name} • {rec.reason}"
            if not exists:
                sub = f"{sub} • Moved externally"
            dest_txt = f"{rec.category} / {rec.subcategory}" if rec.subcategory else rec.category
            entries.append(
                LatestEntry(
                    record=rec,
                    exists=exists,
                    dest_text=dest_txt,
                    sub_text=sub,
                    size_text=format_bytes(rec.file_size),
                    time_text=format_relative_time(rec.created_at),
                )
            )
        self.entries = entries
        self.endResetModel()


class LatestDelegate(QStyledItemDelegate):
    ROW_HEIGHT = 64

    def __init__(self, palette: Palette, allow_reclassify: bool = True, parent: Optional[QWidget] = None) -> None:
        super().__init__(parent)
        self.palette = palette
        self.allow_reclassify = allow_reclassify

    def sizeHint(self, option: QStyleOptionViewItem, index: QModelIndex) -> QSize:
        return QSize(max(400, option.rect.width()), self.ROW_HEIGHT)

    def _layout_rects(self, rect: QRect, entry: LatestEntry, font: QFont) -> dict:
        left_pad, right_pad, gap = 20, 18, 14
        icon_w, size_w, time_w, act_w = 24, 64, 68, 94
        fixed = left_pad + right_pad + icon_w + size_w + time_w + act_w + (gap * 5)
        flex = max(265, rect.width() - fixed)
        dest_w = max(185, int(flex * 0.40))
        name_w = max(80, flex - dest_w)

        x = rect.left() + left_pad
        cy = rect.top() + rect.height() // 2
        icon_rect = QRect(x, cy - 12, icon_w, 24)
        x += icon_w + gap

        name_rect = QRect(x, rect.top() + 11, name_w, rect.height() - 22)
        x += name_w + gap

        pill_font = _make_font(font, 11.5, QFont.Weight.Medium)
        fm = QFontMetrics(pill_font)
        suffix = " ▾" if (self.allow_reclassify and entry.exists) else ""
        pill_w = min(dest_w - 4, fm.horizontalAdvance(entry.dest_text + suffix) + 22)
        dest_rect = QRect(x, cy - 12, max(60, pill_w), 24)
        x += dest_w + gap

        size_rect = QRect(x, rect.top(), size_w, rect.height())
        x += size_w + gap

        time_rect = QRect(x, rect.top(), time_w, rect.height())
        x += time_w + gap

        open_rect = QRect(x, cy - 15, 30, 30)
        folder_rect = QRect(x + 32, cy - 15, 30, 30)
        undo_rect = QRect(x + 64, cy - 15, 30, 30)
        return {
            "icon": icon_rect,
            "name": name_rect,
            "dest": dest_rect,
            "size": size_rect,
            "time": time_rect,
            "open": open_rect,
            "folder": folder_rect,
            "undo": undo_rect,
        }

    def hit_test(self, rect: QRect, index: QModelIndex, pos: QPoint) -> Tuple[str, QRect, str]:
        entry: Optional[LatestEntry] = index.data(Qt.ItemDataRole.UserRole)
        if not entry:
            return "", QRect(), ""
        r = self._layout_rects(rect, entry, self.parent().font() if self.parent() else QFont())
        if entry.exists:
            if self.allow_reclassify and r["dest"].contains(pos):
                return "move_menu", r["dest"], "Move to a different category"
            if r["open"].contains(pos):
                return "open", r["open"], "Open file"
            if r["folder"].contains(pos):
                return "reveal", r["folder"], "Show in folder"
            if r["undo"].contains(pos):
                return "undo", r["undo"], "Undo move (restore to folder)"
        return "", QRect(), ""

    def paint(self, painter: QPainter, option: QStyleOptionViewItem, index: QModelIndex) -> None:
        entry: Optional[LatestEntry] = index.data(Qt.ItemDataRole.UserRole)
        if not entry:
            return
        view = self.parent()
        is_row_hover = isinstance(view, _InteractiveListView) and view.hover_row == index.row()
        hover_act = view.hover_action if is_row_hover else ""
        is_selected = bool(option.state & option.state.State_Selected)

        painter.save()
        rect = option.rect
        if is_row_hover or is_selected:
            painter.fillRect(rect, QColor(self.palette.bg_hover))

        r = self._layout_rects(rect, entry, option.font)
        cat_col = category_color(entry.record.category, self.palette.name)
        pm = render_svg_pixmap(entry.record.category, color=cat_col, size=20)
        painter.drawPixmap(r["icon"].left() + 2, r["icon"].top() + 2, pm)

        # Filename & Reason
        title_font = _make_font(option.font, 13.5, QFont.Weight.Medium)
        fm_title = QFontMetrics(title_font)
        painter.setFont(title_font)
        painter.setPen(QColor(self.palette.text_primary))
        title_box = QRect(r["name"].left(), r["name"].top(), r["name"].width(), 21)
        painter.drawText(
            title_box,
            Qt.AlignmentFlag.AlignLeft | Qt.AlignmentFlag.AlignVCenter,
            fm_title.elidedText(entry.record.filename, Qt.TextElideMode.ElideRight, title_box.width()),
        )

        sub_font = _make_font(option.font, 11.5, QFont.Weight.Normal)
        fm_sub = QFontMetrics(sub_font)
        painter.setFont(sub_font)
        painter.setPen(QColor(self.palette.text_muted))
        sub_box = QRect(r["name"].left(), r["name"].top() + 23, r["name"].width(), 18)
        painter.drawText(
            sub_box,
            Qt.AlignmentFlag.AlignLeft | Qt.AlignmentFlag.AlignVCenter,
            fm_sub.elidedText(entry.sub_text, Qt.TextElideMode.ElideRight, sub_box.width()),
        )

        # Destination pill
        dest_rect = r["dest"]
        painter.setRenderHint(QPainter.RenderHint.Antialiasing)
        painter.setBrush(QColor(self.palette.bg_input))
        if hover_act == "move_menu":
            painter.setPen(QPen(QColor("#1680FB"), 1.2))
        else:
            painter.setPen(Qt.PenStyle.NoPen)
        painter.drawRoundedRect(QRectF(dest_rect), 7.0, 7.0)
        painter.setRenderHint(QPainter.RenderHint.Antialiasing, False)

        pill_font = _make_font(option.font, 11.5, QFont.Weight.Medium)
        fm_pill = QFontMetrics(pill_font)
        painter.setFont(pill_font)
        painter.setPen(
            QColor(self.palette.text_primary if hover_act == "move_menu" else self.palette.text_secondary)
        )
        label = f"{entry.dest_text} ▾" if (self.allow_reclassify and entry.exists) else entry.dest_text
        text_box = dest_rect.adjusted(9, 0, -9, 0)
        painter.drawText(
            text_box,
            Qt.AlignmentFlag.AlignLeft | Qt.AlignmentFlag.AlignVCenter,
            fm_pill.elidedText(label, Qt.TextElideMode.ElideRight, text_box.width()),
        )

        # Size & Relative Time
        meta_font = _make_font(option.font, 12.0, QFont.Weight.Normal)
        painter.setFont(meta_font)
        painter.setPen(QColor(self.palette.text_muted))
        painter.drawText(r["size"], Qt.AlignmentFlag.AlignRight | Qt.AlignmentFlag.AlignVCenter, entry.size_text)
        painter.drawText(r["time"], Qt.AlignmentFlag.AlignRight | Qt.AlignmentFlag.AlignVCenter, entry.time_text)

        # Action icons
        _draw_icon_button(painter, r["open"], "open", entry.exists, hover_act == "open", self.palette, 16)
        _draw_icon_button(painter, r["folder"], "folder", entry.exists, hover_act == "reveal", self.palette, 16)
        _draw_icon_button(painter, r["undo"], "undo", entry.exists, hover_act == "undo", self.palette, 16)

        _draw_row_separator(painter, rect, self.palette)
        painter.restore()


class LatestListView(_InteractiveListView):
    """Virtualized Latest organized files list."""

    open_requested = Signal(Path)
    reveal_requested = Signal(Path)
    undo_requested = Signal(int)
    move_menu_requested = Signal(int, QPoint)
    context_menu_requested = Signal(int, QPoint)
    details_requested = Signal(int)

    def __init__(self, palette: Palette, parent: Optional[QWidget] = None) -> None:
        super().__init__(parent)
        self.setUniformItemSizes(True)
        self.model_ref = LatestModel(self)
        self.delegate_ref = LatestDelegate(palette, allow_reclassify=True, parent=self)
        self.setModel(self.model_ref)
        self.setItemDelegate(self.delegate_ref)

    def apply_palette(self, palette: Palette) -> None:
        self.delegate_ref.palette = palette
        self.viewport().update()

    def set_records(self, records: List[MoveRecord]) -> None:
        self._clear_hover()
        self.model_ref.set_records(records)

    def target_record(self) -> Optional[MoveRecord]:
        if 0 <= self.hover_row < len(self.model_ref.entries):
            return self.model_ref.entries[self.hover_row].record
        cur = self.currentIndex()
        if cur.isValid() and 0 <= cur.row() < len(self.model_ref.entries):
            return self.model_ref.entries[cur.row()].record
        return self.model_ref.entries[0].record if self.model_ref.entries else None

    def mouseReleaseEvent(self, event: QMouseEvent) -> None:  # noqa: N802
        if event.button() == Qt.MouseButton.LeftButton:
            pos = event.position().toPoint()
            row, act, rect, _ = self._hit_at(pos)
            if row >= 0 and act:
                entry = self.model_ref.entries[row]
                if act == "move_menu":
                    self.move_menu_requested.emit(
                        entry.record.id,
                        self.viewport().mapToGlobal(rect.bottomLeft() + QPoint(0, 2)),
                    )
                elif act == "open":
                    self.open_requested.emit(Path(entry.record.dest_path))
                elif act == "reveal":
                    self.reveal_requested.emit(Path(entry.record.dest_path))
                elif act == "undo":
                    self.undo_requested.emit(entry.record.id)
                event.accept()
                return
        super().mouseReleaseEvent(event)

    def mouseDoubleClickEvent(self, event: QMouseEvent) -> None:  # noqa: N802
        if event.button() == Qt.MouseButton.LeftButton:
            pos = event.position().toPoint()
            idx = self.indexAt(pos)
            if idx.isValid():
                entry = self.model_ref.entries[idx.row()]
                if entry.exists:
                    self.open_requested.emit(Path(entry.record.dest_path))
                else:
                    self.details_requested.emit(entry.record.id)
                event.accept()
                return
        super().mouseDoubleClickEvent(event)

    def contextMenuEvent(self, event) -> None:  # noqa: N802
        idx = self.indexAt(event.pos())
        if idx.isValid() and 0 <= idx.row() < len(self.model_ref.entries):
            entry = self.model_ref.entries[idx.row()]
            self.context_menu_requested.emit(entry.record.id, event.globalPos())
            event.accept()
            return
        super().contextMenuEvent(event)


# ==============================================================================
# 2. Preview View (Model + Delegate + ListView)
# ==============================================================================
class _PreviewRowProxy:
    """Lightweight compatibility handle for Preview checkbox access without per-row QWidgets."""

    def __init__(self, model: "PreviewModel", row: int) -> None:
        self._model = model
        self._row = row

    @property
    def plan(self) -> MovePlan:
        return self._model.entries[self._row].plan

    def is_checked(self) -> bool:
        return self._model.entries[self._row].checked

    def set_checked(self, val: bool) -> None:
        self._model.set_checked(self._row, val)


@dataclass
class PreviewEntry:
    plan: MovePlan
    checked: bool
    title_text: str
    detail_text: str
    target_text: str
    size_text: str
    issue_reason: str = ""
    issue_tone: str = ""  # "error" | "warning" | ""


class PreviewModel(QAbstractListModel):
    selection_changed = Signal()

    def __init__(self, parent: Optional[QWidget] = None) -> None:
        super().__init__(parent)
        self.entries: List[PreviewEntry] = []

    def rowCount(self, parent: QModelIndex = QModelIndex()) -> int:
        return 0 if parent.isValid() else len(self.entries)

    def data(self, index: QModelIndex, role: int = Qt.ItemDataRole.DisplayRole):
        if not index.isValid() or not (0 <= index.row() < len(self.entries)):
            return None
        if role == Qt.ItemDataRole.UserRole:
            return self.entries[index.row()]
        return None

    @staticmethod
    def _build_entry(plan: MovePlan, checked: Optional[bool] = None) -> PreviewEntry:
        cat = plan.classification.category
        sub = plan.classification.subcategory
        src_name = plan.source_path.parent.name or "Folder"
        rename_note = (
            f" • Renamed from {plan.source_path.name}"
            if plan.dest_path.name != plan.source_path.name and not plan.is_exact_duplicate
            else ""
        )
        issue_reason = ""
        issue_tone = ""
        if plan.status == "conflict" and not plan.approved:
            existing_name = (
                Path(plan.conflict_existing_path).name
                if plan.conflict_existing_path
                else plan.dest_path.name
            )
            issue_reason = f"Conflict: '{existing_name}' already exists in destination"
            issue_tone = "error"
        elif plan.status == "needs_review" and not plan.approved:
            issue_reason = f"Needs review: {plan.classification.reason}"
            issue_tone = "warning"
        elif plan.is_exact_duplicate:
            issue_reason = "Exact duplicate already exists in destination (will skip)"
            issue_tone = "warning"

        if issue_reason:
            detail_text = f"{src_name} • {issue_reason}{rename_note}"
        elif plan.approved:
            detail_text = f"{src_name} • {plan.classification.reason}{rename_note} · Approved"
        else:
            detail_text = f"{src_name} • {plan.classification.reason}{rename_note}"

        if checked is None:
            checked = (not plan.is_exact_duplicate) and (plan.status != "conflict" or plan.approved)
        return PreviewEntry(
            plan=plan,
            checked=checked,
            title_text=plan.dest_path.name,
            detail_text=detail_text,
            target_text=f"→ {cat} / {sub}" if sub else f"→ {cat}",
            size_text=format_bytes(plan.file_size),
            issue_reason=issue_reason,
            issue_tone=issue_tone,
        )

    def set_plans(self, plans: List[MovePlan]) -> None:
        self.beginResetModel()
        self.entries = [self._build_entry(plan) for plan in plans]
        self.endResetModel()
        self.selection_changed.emit()

    def refresh_row(self, row: int, checked: Optional[bool] = None) -> None:
        if 0 <= row < len(self.entries):
            keep_checked = self.entries[row].checked if checked is None else checked
            self.entries[row] = self._build_entry(self.entries[row].plan, checked=keep_checked)
            idx = self.index(row, 0)
            self.dataChanged.emit(idx, idx)
            self.selection_changed.emit()

    def set_checked(self, row: int, val: bool) -> None:
        if 0 <= row < len(self.entries) and self.entries[row].checked != val:
            self.entries[row].checked = val
            idx = self.index(row, 0)
            self.dataChanged.emit(idx, idx, [Qt.ItemDataRole.UserRole])
            self.selection_changed.emit()

    def toggle(self, row: int) -> None:
        if 0 <= row < len(self.entries):
            self.set_checked(row, not self.entries[row].checked)

    def set_all_checked(self, val: bool) -> None:
        if not self.entries:
            return
        for entry in self.entries:
            entry.checked = val
        top = self.index(0, 0)
        bot = self.index(len(self.entries) - 1, 0)
        self.dataChanged.emit(top, bot, [Qt.ItemDataRole.UserRole])
        self.selection_changed.emit()

    def proxies(self) -> List[_PreviewRowProxy]:
        return [_PreviewRowProxy(self, i) for i in range(len(self.entries))]


class PreviewDelegate(QStyledItemDelegate):
    ROW_HEIGHT = 60

    def __init__(self, palette: Palette, parent: Optional[QWidget] = None) -> None:
        super().__init__(parent)
        self.palette = palette

    def sizeHint(self, option: QStyleOptionViewItem, index: QModelIndex) -> QSize:
        return QSize(max(400, option.rect.width()), self.ROW_HEIGHT)

    @staticmethod
    def _inline_fix_label(entry: PreviewEntry) -> str:
        if not entry.issue_tone or entry.plan.approved:
            return ""
        if entry.plan.status == "conflict":
            return "Keep both"
        if entry.plan.status == "needs_review":
            return "Approve"
        return ""

    def _layout_rects(self, rect: QRect, entry: PreviewEntry, font: QFont) -> dict:
        left_pad, right_pad, gap = 20, 18, 12
        chk_w, icon_w, size_w, ign_w = 20, 22, 68, 56
        fix_lbl = self._inline_fix_label(entry)
        fix_w = 78 if fix_lbl else 0
        fixed = left_pad + right_pad + chk_w + icon_w + size_w + ign_w + (gap * 5) + (fix_w + gap if fix_w else 0)
        flex = max(230, rect.width() - fixed)
        dest_w = max(165, int(flex * 0.40))
        name_w = max(80, flex - dest_w)

        x = rect.left() + left_pad
        cy = rect.top() + rect.height() // 2
        chk_rect = QRect(x, cy - 10, chk_w, 20)
        x += chk_w + gap

        icon_rect = QRect(x, cy - 11, icon_w, 22)
        x += icon_w + gap

        name_rect = QRect(x, rect.top() + 10, name_w, rect.height() - 20)
        x += name_w + gap

        pill_font = _make_font(font, 11.5, QFont.Weight.Medium)
        fm = QFontMetrics(pill_font)
        pill_w = min(dest_w - 4, fm.horizontalAdvance(entry.target_text) + 20)
        dest_rect = QRect(x, cy - 12, max(60, pill_w), 24)
        x += dest_w + gap

        size_rect = QRect(x, rect.top(), size_w, rect.height())
        x += size_w + gap

        fix_rect = QRect(x, cy - 13, fix_w, 26) if fix_w else QRect()
        if fix_w:
            x += fix_w + gap

        ign_rect = QRect(x, cy - 14, ign_w, 28)
        return {
            "chk": chk_rect,
            "icon": icon_rect,
            "name": name_rect,
            "dest": dest_rect,
            "size": size_rect,
            "fix": fix_rect,
            "ignore": ign_rect,
        }

    def hit_test(self, rect: QRect, index: QModelIndex, pos: QPoint) -> Tuple[str, QRect, str]:
        entry: Optional[PreviewEntry] = index.data(Qt.ItemDataRole.UserRole)
        if not entry:
            return "", QRect(), ""
        r = self._layout_rects(rect, entry, self.parent().font() if self.parent() else QFont())
        if r["fix"].isValid() and r["fix"].contains(pos):
            lbl = self._inline_fix_label(entry)
            tip = (
                "Keep both files safely (auto-renames incoming file)"
                if lbl == "Keep both"
                else "Approve suggested destination folder"
            )
            return "fix_approve", r["fix"], tip
        if r["dest"].contains(pos):
            return "edit_dest", r["dest"], "Click to choose destination folder or inspect file"
        if r["ignore"].contains(pos):
            return "ignore", r["ignore"], f"Always ignore '{entry.plan.source_path.name}'"
        if r["chk"].adjusted(-6, -8, 6, 8).contains(pos):
            return "toggle", r["chk"], entry.issue_reason or "Toggle selection"
        return "toggle", rect, entry.issue_reason

    def paint(self, painter: QPainter, option: QStyleOptionViewItem, index: QModelIndex) -> None:
        entry: Optional[PreviewEntry] = index.data(Qt.ItemDataRole.UserRole)
        if not entry:
            return
        view = self.parent()
        is_row_hover = isinstance(view, _InteractiveListView) and view.hover_row == index.row()
        hover_act = view.hover_action if is_row_hover else ""

        painter.save()
        rect = option.rect
        if is_row_hover:
            painter.fillRect(rect, QColor(self.palette.bg_hover))

        r = self._layout_rects(rect, entry, option.font)

        # Checkbox (InlineCheck visual parity)
        painter.setRenderHint(QPainter.RenderHint.Antialiasing)
        chk_f = QRectF(r["chk"]).adjusted(1, 1, -1, -1)
        if entry.checked:
            painter.setBrush(QColor("#1680FB"))
            painter.setPen(Qt.PenStyle.NoPen)
            painter.drawRoundedRect(chk_f, 5.0, 5.0)
            pen = QPen(QColor("#FFFFFF"), 2.0, Qt.PenStyle.SolidLine, Qt.PenCapStyle.RoundCap, Qt.PenJoinStyle.RoundJoin)
            painter.setPen(pen)
            path = QPainterPath()
            path.moveTo(chk_f.left() + 4.2, chk_f.top() + 9.2)
            path.lineTo(chk_f.left() + 7.2, chk_f.top() + 12.2)
            path.lineTo(chk_f.left() + 13.5, chk_f.top() + 5.8)
            painter.drawPath(path)
        else:
            painter.setBrush(QColor(self.palette.bg_surface))
            painter.setPen(QPen(QColor(self.palette.switch_off_border), 1.5))
            painter.drawRoundedRect(chk_f, 5.0, 5.0)
        painter.setRenderHint(QPainter.RenderHint.Antialiasing, False)

        cat_col = category_color(entry.plan.classification.category, self.palette.name)
        pm = render_svg_pixmap(entry.plan.classification.category, color=cat_col, size=19)
        painter.drawPixmap(r["icon"].left() + 1, r["icon"].top() + 1, pm)

        # Title & Subtitle
        title_font = _make_font(option.font, 13.5, QFont.Weight.Medium)
        fm_title = QFontMetrics(title_font)
        painter.setFont(title_font)
        painter.setPen(QColor(self.palette.text_primary))
        tbox = QRect(r["name"].left(), r["name"].top(), r["name"].width(), 21)
        painter.drawText(
            tbox,
            Qt.AlignmentFlag.AlignLeft | Qt.AlignmentFlag.AlignVCenter,
            fm_title.elidedText(entry.title_text, Qt.TextElideMode.ElideRight, tbox.width()),
        )

        sub_font = _make_font(option.font, 11.5, QFont.Weight.Medium if entry.issue_reason else QFont.Weight.Normal)
        fm_sub = QFontMetrics(sub_font)
        painter.setFont(sub_font)
        if entry.issue_tone == "error":
            sub_col = "#F87171" if self.palette.name == "dark" else "#DC2626"
        elif entry.issue_tone == "warning":
            sub_col = "#FBBF24" if self.palette.name == "dark" else "#B45309"
        else:
            sub_col = self.palette.text_muted
        painter.setPen(QColor(sub_col))
        sbox = QRect(r["name"].left(), r["name"].top() + 22, r["name"].width(), 17)
        painter.drawText(
            sbox,
            Qt.AlignmentFlag.AlignLeft | Qt.AlignmentFlag.AlignVCenter,
            fm_sub.elidedText(entry.detail_text, Qt.TextElideMode.ElideRight, sbox.width()),
        )

        # Target pill (subtle hover outline when hovered)
        painter.setRenderHint(QPainter.RenderHint.Antialiasing)
        if hover_act == "edit_dest":
            painter.setPen(QPen(QColor("#1680FB"), 1.1))
        else:
            painter.setPen(Qt.PenStyle.NoPen)
        painter.setBrush(QColor(self.palette.bg_input))
        painter.drawRoundedRect(QRectF(r["dest"]), 7.0, 7.0)
        painter.setRenderHint(QPainter.RenderHint.Antialiasing, False)

        pill_font = _make_font(option.font, 11.5, QFont.Weight.Medium)
        fm_pill = QFontMetrics(pill_font)
        painter.setFont(pill_font)
        painter.setPen(QColor(self.palette.text_secondary))
        dbox = r["dest"].adjusted(9, 0, -9, 0)
        painter.drawText(
            dbox,
            Qt.AlignmentFlag.AlignLeft | Qt.AlignmentFlag.AlignVCenter,
            fm_pill.elidedText(entry.target_text, Qt.TextElideMode.ElideRight, dbox.width()),
        )

        # Size
        meta_font = _make_font(option.font, 12.0, QFont.Weight.Normal)
        painter.setFont(meta_font)
        painter.setPen(QColor(self.palette.text_muted))
        painter.drawText(r["size"], Qt.AlignmentFlag.AlignRight | Qt.AlignmentFlag.AlignVCenter, entry.size_text)

        # Inline 1-click fix pill (only on unresolved issue rows)
        fix_lbl = self._inline_fix_label(entry)
        if fix_lbl and r["fix"].isValid():
            fix_rect = r["fix"]
            painter.setRenderHint(QPainter.RenderHint.Antialiasing)
            if hover_act == "fix_approve":
                bg_fix = self.palette.accent
                fg_fix = "#FFFFFF"
                border_fix = self.palette.accent
            else:
                bg_fix = self.palette.bg_pill_active
                fg_fix = self.palette.text_pill_active
                border_fix = self.palette.border
            painter.setBrush(QColor(bg_fix))
            painter.setPen(QPen(QColor(border_fix), 1.0))
            painter.drawRoundedRect(QRectF(fix_rect), 11.0, 11.0)
            painter.setRenderHint(QPainter.RenderHint.Antialiasing, False)
            painter.setFont(_make_font(option.font, 11.0, QFont.Weight.DemiBold))
            painter.setPen(QColor(fg_fix))
            painter.drawText(fix_rect, Qt.AlignmentFlag.AlignCenter, fix_lbl)

        # Ignore action
        ign_rect = r["ignore"]
        if hover_act == "ignore":
            painter.setRenderHint(QPainter.RenderHint.Antialiasing)
            painter.setPen(Qt.PenStyle.NoPen)
            painter.setBrush(QColor(self.palette.bg_input))
            painter.drawRoundedRect(QRectF(ign_rect), 14.0, 14.0)
            painter.setRenderHint(QPainter.RenderHint.Antialiasing, False)
        painter.setFont(_make_font(option.font, 12.0, QFont.Weight.DemiBold))
        painter.setPen(QColor(self.palette.accent))
        painter.drawText(ign_rect, Qt.AlignmentFlag.AlignCenter, "Ignore")

        _draw_row_separator(painter, rect, self.palette)
        painter.restore()


class PreviewListView(_InteractiveListView):
    """Virtualized dry-run Preview list."""

    ignore_requested = Signal(str)
    selection_changed = Signal()
    edit_plan_requested = Signal(int)
    fix_approve_requested = Signal(int)
    edit_dest_requested = Signal(int)
    context_menu_requested = Signal(int, QPoint)

    def __init__(self, palette: Palette, parent: Optional[QWidget] = None) -> None:
        super().__init__(parent)
        self.setUniformItemSizes(True)
        self.model_ref = PreviewModel(self)
        self.delegate_ref = PreviewDelegate(palette, parent=self)
        self.setModel(self.model_ref)
        self.setItemDelegate(self.delegate_ref)
        self.model_ref.selection_changed.connect(self.selection_changed.emit)

    def apply_palette(self, palette: Palette) -> None:
        self.delegate_ref.palette = palette
        self.viewport().update()

    def set_plans(self, plans: List[MovePlan]) -> None:
        self._clear_hover()
        self.model_ref.set_plans(plans)

    def mouseReleaseEvent(self, event: QMouseEvent) -> None:  # noqa: N802
        if event.button() == Qt.MouseButton.LeftButton:
            pos = event.position().toPoint()
            row, act, _, _ = self._hit_at(pos)
            if row >= 0:
                if act == "fix_approve":
                    self.fix_approve_requested.emit(row)
                elif act == "edit_dest":
                    self.edit_dest_requested.emit(row)
                elif act == "ignore":
                    self.ignore_requested.emit(self.model_ref.entries[row].plan.source_path.name)
                else:
                    self.model_ref.toggle(row)
                event.accept()
                return
        super().mouseReleaseEvent(event)

    def mouseDoubleClickEvent(self, event: QMouseEvent) -> None:  # noqa: N802
        if event.button() == Qt.MouseButton.LeftButton:
            idx = self.indexAt(event.position().toPoint())
            if idx.isValid():
                self.edit_plan_requested.emit(idx.row())
                event.accept()
                return
        super().mouseDoubleClickEvent(event)

    def contextMenuEvent(self, event: QContextMenuEvent) -> None:  # noqa: N802
        idx = self.indexAt(event.pos())
        if idx.isValid():
            self.context_menu_requested.emit(idx.row(), event.globalPos())
            event.accept()
            return
        super().contextMenuEvent(event)


# ==============================================================================
# 3. History Timeline View (Day Headers, Batch Cards, Move Events)
# ==============================================================================
@dataclass
class HistoryEntry:
    kind: str  # "day" | "batch" | "record"
    day_label: str = ""
    batch_id: str = ""
    time_str: str = ""
    count: int = 0
    remaining_count: int = 0
    has_undoable: bool = False
    status_label: str = ""
    operation_label: str = "Batch organize"
    collapsed: bool = False
    record: Optional[MoveRecord] = None
    route_text: str = ""
    reveal_exists: bool = False
    undo_exists: bool = False
    in_batch: bool = False  # record belongs to the batch header above it
    batch_end: bool = False  # last visible record of that batch


class HistoryModel(QAbstractListModel):
    def __init__(self, parent: Optional[QWidget] = None) -> None:
        super().__init__(parent)
        self.entries: List[HistoryEntry] = []

    def rowCount(self, parent: QModelIndex = QModelIndex()) -> int:
        return 0 if parent.isValid() else len(self.entries)

    def data(self, index: QModelIndex, role: int = Qt.ItemDataRole.DisplayRole):
        if not index.isValid() or not (0 <= index.row() < len(self.entries)):
            return None
        if role == Qt.ItemDataRole.UserRole:
            return self.entries[index.row()]
        return None

    def set_entries(self, entries: List[HistoryEntry]) -> None:
        self.beginResetModel()
        self.entries = entries
        self.endResetModel()


class HistoryDelegate(QStyledItemDelegate):
    def __init__(self, palette: Palette, parent: Optional[QWidget] = None) -> None:
        super().__init__(parent)
        self.palette = palette

    def sizeHint(self, option: QStyleOptionViewItem, index: QModelIndex) -> QSize:
        entry: Optional[HistoryEntry] = index.data(Qt.ItemDataRole.UserRole)
        w = max(400, option.rect.width())
        if not entry:
            return QSize(w, 60)
        if entry.kind == "day":
            return QSize(w, 36)
        if entry.kind == "batch":
            return QSize(w, 44)
        return QSize(w, 64)

    def _record_rects(self, rect: QRect) -> dict:
        left_pad, right_pad, gap = 20, 18, 14
        clock_w, icon_w, pill_w, btn_w = 64, 20, 68, 30
        fixed = left_pad + right_pad + clock_w + icon_w + pill_w + (btn_w * 2) + (gap * 4) + 6
        info_w = max(80, rect.width() - fixed)

        x = rect.left() + left_pad
        cy = rect.top() + rect.height() // 2
        clock_rect = QRect(x, rect.top(), clock_w, rect.height())
        x += clock_w + gap
        icon_rect = QRect(x, cy - 10, icon_w, 20)
        x += icon_w + gap
        info_rect = QRect(x, rect.top() + 11, info_w, rect.height() - 22)
        x += info_w + gap
        pill_rect = QRect(x, cy - 11, pill_w, 22)
        x += pill_w + gap
        reveal_rect = QRect(x, cy - 15, btn_w, 30)
        undo_rect = QRect(x + btn_w + 4, cy - 15, btn_w, 30)
        return {
            "clock": clock_rect,
            "icon": icon_rect,
            "info": info_rect,
            "pill": pill_rect,
            "reveal": reveal_rect,
            "undo": undo_rect,
        }

    def _batch_btn_rect(self, rect: QRect) -> QRect:
        # Spans the status + actions columns so it lines up with the rows below
        r = self._record_rects(rect)
        left = r["pill"].left()
        return QRect(left, rect.top() + (rect.height() - 28) // 2, r["undo"].right() - left + 1, 28)

    def hit_test(self, rect: QRect, index: QModelIndex, pos: QPoint) -> Tuple[str, QRect, str]:
        entry: Optional[HistoryEntry] = index.data(Qt.ItemDataRole.UserRole)
        if not entry:
            return "", QRect(), ""
        if entry.kind == "batch":
            br = self._batch_btn_rect(rect)
            if entry.has_undoable and br.contains(pos):
                rem = entry.remaining_count or entry.count
                return "undo_batch", br, f"Restore {rem} remaining file(s) from this batch"
            return "", QRect(), ""
        elif entry.kind == "record" and entry.record is not None:
            r = self._record_rects(rect)
            if entry.reveal_exists and r["reveal"].contains(pos):
                return "reveal", r["reveal"], "Show in folder"
            if (not entry.record.undone) and entry.undo_exists and r["undo"].contains(pos):
                return "undo", r["undo"], "Undo move"
            return "", QRect(), ""
        return "", QRect(), ""

    def paint(self, painter: QPainter, option: QStyleOptionViewItem, index: QModelIndex) -> None:
        entry: Optional[HistoryEntry] = index.data(Qt.ItemDataRole.UserRole)
        if not entry:
            return
        view = self.parent()
        is_row_hover = isinstance(view, _InteractiveListView) and view.hover_row == index.row()
        hover_act = view.hover_action if is_row_hover else ""
        rect = option.rect

        painter.save()
        if entry.kind == "day":
            painter.fillRect(rect, QColor(self.palette.bg_surface))
            painter.setFont(_make_font(option.font, 11.5, QFont.Weight.DemiBold))
            painter.setPen(QColor(self.palette.text_muted))
            painter.drawText(
                rect.adjusted(20, 0, -20, 0),
                Qt.AlignmentFlag.AlignLeft | Qt.AlignmentFlag.AlignVCenter,
                entry.day_label.upper(),
            )
            painter.setPen(QPen(QColor(self.palette.border), 1))
            painter.drawLine(rect.left(), rect.bottom(), rect.right(), rect.bottom())
            painter.restore()
            return

        if entry.kind == "batch":
            painter.fillRect(rect, QColor(self.palette.bg_surface_alt))
            cols = self._record_rects(rect)
            cy = rect.top() + rect.height() // 2

            # Time sits in the time column, like every row below it
            painter.setFont(_make_font(option.font, 12.0, QFont.Weight.Medium))
            painter.setPen(QColor(self.palette.text_muted))
            painter.drawText(cols["clock"], Qt.AlignmentFlag.AlignLeft | Qt.AlignmentFlag.AlignVCenter, entry.time_str)

            # Status dot centred in the icon column, chevron just before the title
            painter.setRenderHint(QPainter.RenderHint.Antialiasing)
            painter.setPen(Qt.PenStyle.NoPen)
            dot_col = "#16A34A" if entry.status_label == "Restored" else ("#D97706" if "Partial" in entry.status_label else "#1680FB")
            painter.setBrush(QColor(dot_col))
            icx = cols["icon"].center().x()
            painter.drawEllipse(QRectF(icx - 4, cy - 4, 8, 8))
            painter.setRenderHint(QPainter.RenderHint.Antialiasing, False)

            info = cols["info"]
            chev_w = 16
            painter.setFont(_make_font(option.font, 12.0, QFont.Weight.Bold))
            painter.setPen(QColor(self.palette.text_muted))
            painter.drawText(
                QRect(info.left(), rect.top(), chev_w, rect.height()),
                Qt.AlignmentFlag.AlignLeft | Qt.AlignmentFlag.AlignVCenter,
                "›" if entry.collapsed else "⌄",
            )

            # Title in the filename column; status after it in muted text
            title_rect = QRect(info.left() + chev_w, rect.top(), info.width() - chev_w, rect.height())
            noun = "file" if entry.count == 1 else "files"
            title = f"{entry.operation_label or 'Batch organize'}  ·  {entry.count} {noun}"
            title_font = _make_font(option.font, 12.5, QFont.Weight.DemiBold)
            fm_t = QFontMetrics(title_font)
            title_shown = fm_t.elidedText(title, Qt.TextElideMode.ElideRight, title_rect.width())
            painter.setFont(title_font)
            painter.setPen(QColor(self.palette.text_primary))
            painter.drawText(title_rect, Qt.AlignmentFlag.AlignLeft | Qt.AlignmentFlag.AlignVCenter, title_shown)
            if entry.status_label:
                used = fm_t.horizontalAdvance(title_shown)
                st_rect = title_rect.adjusted(used + 10, 0, 0, 0)
                st_font = _make_font(option.font, 11.5, QFont.Weight.Normal)
                painter.setFont(st_font)
                painter.setPen(QColor(self.palette.text_muted))
                painter.drawText(
                    st_rect,
                    Qt.AlignmentFlag.AlignLeft | Qt.AlignmentFlag.AlignVCenter,
                    QFontMetrics(st_font).elidedText(entry.status_label, Qt.TextElideMode.ElideRight, max(0, st_rect.width())),
                )

            if entry.has_undoable:
                br = self._batch_btn_rect(rect)
                if hover_act == "undo_batch":
                    painter.setRenderHint(QPainter.RenderHint.Antialiasing)
                    painter.setPen(Qt.PenStyle.NoPen)
                    painter.setBrush(QColor(self.palette.bg_hover))
                    painter.drawRoundedRect(QRectF(br), 8.0, 8.0)
                    painter.setRenderHint(QPainter.RenderHint.Antialiasing, False)
                painter.setFont(_make_font(option.font, 11.5, QFont.Weight.DemiBold))
                painter.setPen(QColor(self.palette.text_pill_active))
                btn_lbl = (
                    f"Retry ({entry.remaining_count})"
                    if 0 < entry.remaining_count < entry.count
                    else "Undo batch"
                )
                painter.drawText(br.adjusted(0, 0, -8, 0), Qt.AlignmentFlag.AlignRight | Qt.AlignmentFlag.AlignVCenter, btn_lbl)

            _draw_row_separator(painter, rect, self.palette)
            painter.restore()
            return

        # kind == "record"
        rec = entry.record
        if rec is None:
            painter.restore()
            return

        if is_row_hover:
            painter.fillRect(rect, QColor(self.palette.bg_hover))

        if entry.in_batch:
            # Thin rail ties the rows to their batch header without shifting columns
            rail = QColor(self.palette.text_pill_active)
            rail.setAlpha(110)
            painter.fillRect(
                QRect(rect.left() + 9, rect.top(), 2, rect.height() - (10 if entry.batch_end else 0)), rail
            )

        r = self._record_rects(rect)
        painter.setFont(_make_font(option.font, 12.0, QFont.Weight.Medium))
        painter.setPen(QColor(self.palette.text_muted))
        painter.drawText(r["clock"], Qt.AlignmentFlag.AlignLeft | Qt.AlignmentFlag.AlignVCenter, entry.time_str)

        cat_col = category_color(rec.category, self.palette.name)
        pm = render_svg_pixmap(rec.category, color=cat_col, size=18)
        painter.drawPixmap(r["icon"].left() + 1, r["icon"].top() + 1, pm)

        title_font = _make_font(option.font, 13.0, QFont.Weight.Medium)
        fm_title = QFontMetrics(title_font)
        painter.setFont(title_font)
        painter.setPen(QColor(self.palette.text_primary))
        tbox = QRect(r["info"].left(), r["info"].top(), r["info"].width(), 21)
        painter.drawText(
            tbox,
            Qt.AlignmentFlag.AlignLeft | Qt.AlignmentFlag.AlignVCenter,
            fm_title.elidedText(rec.filename, Qt.TextElideMode.ElideRight, tbox.width()),
        )

        sub_font = _make_font(option.font, 11.5, QFont.Weight.Normal)
        fm_sub = QFontMetrics(sub_font)
        painter.setFont(sub_font)
        painter.setPen(QColor(self.palette.text_muted))
        sbox = QRect(r["info"].left(), r["info"].top() + 23, r["info"].width(), 18)
        painter.drawText(
            sbox,
            Qt.AlignmentFlag.AlignLeft | Qt.AlignmentFlag.AlignVCenter,
            fm_sub.elidedText(entry.route_text, Qt.TextElideMode.ElideRight, sbox.width()),
        )

        # Status badge
        painter.setRenderHint(QPainter.RenderHint.Antialiasing)
        painter.setPen(Qt.PenStyle.NoPen)
        rs = getattr(rec, "restore_status", "")
        op = getattr(rec, "operation_type", "move")
        if rs == "trashed" or op == "trash":
            pill_lbl = "Trashed"
            bg_badge, fg_badge = self.palette.warning_bg, self.palette.warning
        elif rec.undone:
            pill_lbl = "Restored"
            bg_badge, fg_badge = self.palette.bg_input, self.palette.text_muted
        elif rs in ("conflict", "missing", "error", "blocked") or rec.file_missing:
            pill_lbl = "Conflict" if rs == "conflict" else ("Missing" if rs == "missing" or rec.file_missing else "Issue")
            bg_badge, fg_badge = self.palette.danger_bg, self.palette.danger
        elif op == "rename":
            pill_lbl = "Renamed"
            bg_badge, fg_badge = self.palette.success_bg, self.palette.success
        else:
            pill_lbl = "Sorted"
            bg_badge, fg_badge = self.palette.success_bg, self.palette.success
        painter.setBrush(QColor(bg_badge))
        painter.drawRoundedRect(QRectF(r["pill"]), 6.0, 6.0)
        painter.setRenderHint(QPainter.RenderHint.Antialiasing, False)

        painter.setFont(_make_font(option.font, 11.0, QFont.Weight.DemiBold))
        painter.setPen(QColor(fg_badge))
        painter.drawText(r["pill"], Qt.AlignmentFlag.AlignCenter, pill_lbl)

        _draw_icon_button(painter, r["reveal"], "folder", entry.reveal_exists, hover_act == "reveal", self.palette, 15)
        undo_enabled = (not rec.undone) and entry.undo_exists
        _draw_icon_button(painter, r["undo"], "undo", undo_enabled, hover_act == "undo", self.palette, 15)

        _draw_row_separator(painter, rect, self.palette)
        painter.restore()


class HistoryListView(_InteractiveListView):
    """Virtualized History timeline list with Day headers and Batch cards."""

    reveal_requested = Signal(Path)
    undo_requested = Signal(int)
    undo_batch_requested = Signal(str)
    toggle_batch_requested = Signal(str)
    details_requested = Signal(int)

    def __init__(self, palette: Palette, parent: Optional[QWidget] = None) -> None:
        super().__init__(parent)
        self.setUniformItemSizes(False)
        self.model_ref = HistoryModel(self)
        self.delegate_ref = HistoryDelegate(palette, parent=self)
        self.setModel(self.model_ref)
        self.setItemDelegate(self.delegate_ref)

    def apply_palette(self, palette: Palette) -> None:
        self.delegate_ref.palette = palette
        self.viewport().update()

    def set_entries(self, entries: List[HistoryEntry]) -> None:
        self._clear_hover()
        self.model_ref.set_entries(entries)

    def mouseReleaseEvent(self, event: QMouseEvent) -> None:  # noqa: N802
        if event.button() == Qt.MouseButton.LeftButton:
            pos = event.position().toPoint()
            row, act, _, _ = self._hit_at(pos)
            if row >= 0:
                entry = self.model_ref.entries[row]
                if act == "undo_batch" and entry.batch_id:
                    self.undo_batch_requested.emit(entry.batch_id)
                elif entry.kind == "batch" and entry.batch_id:
                    self.toggle_batch_requested.emit(entry.batch_id)
                elif entry.record is not None:
                    if act == "reveal":
                        target = Path(
                            (entry.record.restored_path or entry.record.original_path)
                            if entry.record.undone
                            else entry.record.dest_path
                        )
                        self.reveal_requested.emit(target)
                    elif act == "undo":
                        self.undo_requested.emit(entry.record.id)
                    else:
                        self.details_requested.emit(entry.record.id)
                event.accept()
                return
        super().mouseReleaseEvent(event)
