"""Module 04 Analytics: 5 interactive dashboards, custom charts, dependency states, and Report Center."""

from __future__ import annotations

import math
from datetime import date, datetime, timedelta
from pathlib import Path
from typing import Callable, Dict, List, Optional, Sequence, Tuple

from PySide6.QtCore import QEvent, QRect, QRectF, Qt, Signal
from PySide6.QtGui import QColor, QFont, QFontMetrics, QMouseEvent, QPainter, QPen
from PySide6.QtWidgets import (
    QApplication,
    QCheckBox,
    QFileDialog,
    QFrame,
    QHBoxLayout,
    QLabel,
    QLineEdit,
    QPushButton,
    QScrollArea,
    QStackedWidget,
    QToolTip,
    QVBoxLayout,
    QWidget,
)

from dropsort.reports import (
    REPORT_TEMPLATES,
    ReportConfig,
    build_report_preview_text,
    format_pct,
    generate_report,
)
from dropsort.storage import MoveRecord
from dropsort.ui.theme import Palette, category_color
from dropsort.ui.widgets import ChipBar, ChipButton, CollapsiblePanel, ModernDropdown, StatTile, format_bytes

_COLOR_BLUE = "#1684E8"
_COLOR_TEAL = "#188B83"
_COLOR_PURPLE = "#7867DD"
_COLOR_GREEN = "#16805B"
_COLOR_AMBER = "#D3A040"
_COLOR_RED = "#DC5555"

_FRIENDLY_METHODS = {
    "extension": "Extension rules",
    "screenshot-detector": "Screenshot detector",
    "rules": "PDF keyword rules",
    "ocr+rules": "OCR + PDF rules",
    "pdf-rules": "PDF keyword rules",
    "pdf-text": "PDF content analysis",
    "custom-keyword": "Custom filename rule",
    "origin-domain": "Download source site",
    "ocr": "Tesseract OCR",
    "ollama": "Local Ollama AI",
    "ollama-nested": "Local Ollama AI (Nested)",
    "encrypted": "Encrypted PDF filename",
    "corrupt": "Corrupt-PDF fallback",
    "large-pdf": "Large PDF fast-path",
    "fallback": "Fallback rule",
    "manual": "Manual override",
}

_FRIENDLY_ERRORS = {
    "locked": "File locked / in use",
    "permission": "Permission denied",
    "missing": "Source file missing",
    "unavailable": "Destination unavailable",
    "other": "Other failures",
}


class ActivityBarChart(QWidget):
    """Interactive stacked Automatic vs Manual organization bar chart."""

    bar_clicked = Signal(str, str)  # iso_date, label

    def __init__(self, palette: Palette) -> None:
        super().__init__()
        self.palette = palette
        # [(label, iso_date, auto_cnt, manual_cnt, bytes_sum)]
        self._series: List[Tuple[str, str, int, int, int]] = []
        self._bar_rects: List[QRect] = []
        self._hover_idx = -1
        self.setMinimumHeight(175)
        self.setMouseTracking(True)
        self.setCursor(Qt.CursorShape.PointingHandCursor)

    def set_series(self, series: Sequence[Tuple[object, ...]]) -> None:
        norm: List[Tuple[str, str, int, int, int]] = []
        for item in series:
            if len(item) >= 5:
                norm.append((str(item[0]), str(item[1]), int(item[2]), int(item[3]), int(item[4])))
            elif len(item) >= 3:
                norm.append((str(item[0]), "", int(item[1]), 0, int(item[2])))
        self._series = norm
        self._hover_idx = -1
        self.update()

    def apply_palette(self, palette: Palette) -> None:
        self.palette = palette
        self.update()

    def leaveEvent(self, event) -> None:  # noqa: N802
        if self._hover_idx != -1:
            self._hover_idx = -1
            self.update()
        super().leaveEvent(event)

    def mouseMoveEvent(self, event: QMouseEvent) -> None:  # noqa: N802
        pos = event.position().toPoint()
        hit = -1
        for idx, rect in enumerate(self._bar_rects):
            band = QRect(rect.left() - 4, 8, rect.width() + 8, self.height() - 24)
            if band.contains(pos):
                hit = idx
                break
        if hit != self._hover_idx:
            self._hover_idx = hit
            self.update()
        super().mouseMoveEvent(event)

    def mouseReleaseEvent(self, event: QMouseEvent) -> None:  # noqa: N802
        if event.button() == Qt.MouseButton.LeftButton and 0 <= self._hover_idx < len(self._series):
            lbl, iso_d, _, _, _ = self._series[self._hover_idx]
            self.bar_clicked.emit(iso_d, lbl)
            event.accept()
            return
        super().mouseReleaseEvent(event)

    def event(self, event: QEvent) -> bool:
        if event.type() == QEvent.Type.ToolTip and 0 <= self._hover_idx < len(self._series):
            lbl, _iso, auto_c, man_c, bsum = self._series[self._hover_idx]
            total = auto_c + man_c
            tip = f"{lbl}: {total} file(s) ({auto_c} auto, {man_c} manual) • {format_bytes(bsum)}"
            QToolTip.showText(self.mapToGlobal(event.pos()), tip, self)  # type: ignore[attr-defined]
            return True
        return super().event(event)

    def paintEvent(self, event) -> None:  # noqa: N802
        p = QPainter(self)
        p.setRenderHint(QPainter.RenderHint.Antialiasing)
        w, h = self.width(), self.height()
        left_pad, right_pad, top_pad, bot_pad = 10, 10, 18, 28
        plot_w = max(40, w - left_pad - right_pad)
        plot_h = max(40, h - top_pad - bot_pad)
        base_y = top_pad + plot_h

        p.setPen(QPen(QColor(self.palette.border), 1))
        p.drawLine(left_pad, base_y, w - right_pad, base_y)

        self._bar_rects = []
        if not self._series:
            p.end()
            return

        max_cnt = max(((a + m) for _, _, a, m, _ in self._series), default=1) or 1
        n = len(self._series)
        step = plot_w / float(n)
        bar_w = max(8, min(28, int(step * 0.54)))

        label_font = QFont(p.font())
        label_font.setPixelSize(10)
        p.setFont(label_font)

        for idx, (day_lbl, _iso, auto_c, man_c, _bsum) in enumerate(self._series):
            total = auto_c + man_c
            cx = left_pad + int(idx * step + step / 2.0)
            total_h = max(4, int((total / float(max_cnt)) * (plot_h - 14))) if total > 0 else 2
            bx = cx - bar_w // 2
            by = base_y - total_h
            bar_rect = QRect(bx, by, bar_w, total_h)
            self._bar_rects.append(bar_rect)

            p.setPen(Qt.PenStyle.NoPen)
            if total == 0:
                p.setBrush(QColor(self.palette.border_subtle))
                p.drawRoundedRect(QRectF(bar_rect), 3.0, 3.0)
            else:
                auto_h = int(round(total_h * (auto_c / float(total)))) if auto_c > 0 else 0
                man_h = max(0, total_h - auto_h)
                if auto_h > 0:
                    p.setBrush(QColor("#0F6AD0" if idx == self._hover_idx else _COLOR_BLUE))
                    p.drawRoundedRect(QRectF(bx, base_y - auto_h, bar_w, auto_h), 3.0, 3.0)
                if man_h > 0:
                    p.setBrush(QColor("#624ED4" if idx == self._hover_idx else _COLOR_PURPLE))
                    p.drawRoundedRect(QRectF(bx, by, bar_w, man_h + (2 if auto_h > 0 else 0)), 3.0, 3.0)

            if idx == self._hover_idx and total > 0:
                p.setPen(QColor(self.palette.text_primary))
                p.drawText(QRect(cx - 20, by - 16, 40, 14), Qt.AlignmentFlag.AlignCenter, str(total))

            if idx in (0, n // 2, n - 1) or idx == self._hover_idx:
                p.setPen(QColor(self.palette.text_primary if idx == self._hover_idx else self.palette.text_muted))
                p.drawText(QRect(cx - 26, base_y + 6, 52, 16), Qt.AlignmentFlag.AlignCenter, day_lbl)

        p.end()


class BreakdownBarsWidget(QWidget):
    """Lightweight horizontal bar breakdown card with hover & optional click drill-down."""

    item_clicked = Signal(str)

    def __init__(self, palette: Palette) -> None:
        super().__init__()
        self.palette = palette
        self._items: List[Tuple[str, int, str, str]] = []  # (label, value, right_text, hex_color)
        self._row_rects: List[QRect] = []
        self._hover_idx = -1
        self.setMinimumHeight(130)
        self.setMouseTracking(True)

    def set_items(self, items: List[Tuple[str, int, str, str]]) -> None:
        self._items = list(items)
        min_h = max(84, len(self._items) * 34 + 8)
        self.setMinimumHeight(min_h)
        self._hover_idx = -1
        self.update()

    def apply_palette(self, palette: Palette) -> None:
        self.palette = palette
        self.update()

    def mouseMoveEvent(self, event: QMouseEvent) -> None:  # noqa: N802
        pos = event.position().toPoint()
        hit = -1
        for i, rc in enumerate(self._row_rects):
            if rc.contains(pos):
                hit = i
                break
        if hit != self._hover_idx:
            self._hover_idx = hit
            self.update()
        super().mouseMoveEvent(event)

    def leaveEvent(self, event) -> None:  # noqa: N802
        if self._hover_idx != -1:
            self._hover_idx = -1
            self.update()
        super().leaveEvent(event)

    def mouseReleaseEvent(self, event: QMouseEvent) -> None:  # noqa: N802
        if event.button() == Qt.MouseButton.LeftButton and 0 <= self._hover_idx < len(self._items):
            self.item_clicked.emit(self._items[self._hover_idx][0])
            event.accept()
            return
        super().mouseReleaseEvent(event)

    def paintEvent(self, event) -> None:  # noqa: N802
        p = QPainter(self)
        p.setRenderHint(QPainter.RenderHint.Antialiasing)
        self._row_rects = []
        if not self._items:
            p.setPen(QColor(self.palette.text_muted))
            p.drawText(self.rect(), Qt.AlignmentFlag.AlignCenter, "No organized data recorded yet.")
            p.end()
            return

        total = sum(v for _, v, _, _ in self._items) or 1
        max_val = max((v for _, v, _, _ in self._items), default=1) or 1
        w = self.width()

        lbl_font = QFont(p.font())
        lbl_font.setPixelSize(12)
        lbl_font.setWeight(QFont.Weight.Medium)
        meta_font = QFont(p.font())
        meta_font.setPixelSize(11)

        y = 4
        for idx, (label, val, right_txt, hex_col) in enumerate(self._items):
            row_rc = QRect(0, y - 2, w, 30)
            self._row_rects.append(row_rc)
            if idx == self._hover_idx:
                p.setPen(Qt.PenStyle.NoPen)
                p.setBrush(QColor(self.palette.bg_hover))
                p.drawRoundedRect(QRectF(row_rc), 6.0, 6.0)

            pct = int(round((val / float(total)) * 100))
            p.setFont(lbl_font)
            p.setPen(QColor(self.palette.text_primary))
            fm = QFontMetrics(lbl_font)
            left_rect = QRect(4, y, max(80, w - 165), 16)
            p.drawText(
                left_rect,
                Qt.AlignmentFlag.AlignLeft | Qt.AlignmentFlag.AlignVCenter,
                fm.elidedText(label, Qt.TextElideMode.ElideRight, left_rect.width()),
            )

            p.setFont(meta_font)
            p.setPen(QColor(self.palette.text_muted))
            p.drawText(
                QRect(w - 160, y, 156, 16),
                Qt.AlignmentFlag.AlignRight | Qt.AlignmentFlag.AlignVCenter,
                f"{right_txt} ({pct}%)",
            )

            track = QRectF(4, y + 19, max(20, w - 8), 6)
            p.setPen(Qt.PenStyle.NoPen)
            p.setBrush(QColor(self.palette.bg_input))
            p.drawRoundedRect(track, 3.0, 3.0)

            fill_w = max(8.0, (val / float(max_val)) * max(20, w - 8)) if val > 0 else 0.0
            if fill_w > 0:
                p.setBrush(QColor(hex_col))
                p.drawRoundedRect(QRectF(4, y + 19, fill_w, 6), 3.0, 3.0)

            y += 34

        p.end()


class DonutChartWidget(QWidget):
    """Crisp donut ring chart with center metric label and clean side legend."""

    segment_clicked = Signal(str)

    def __init__(self, palette: Palette) -> None:
        super().__init__()
        self.palette = palette
        self._slices: List[Tuple[str, float, str, str]] = []  # (label, value, display_right, hex_color)
        self._center_title = "0"
        self._center_sub = ""
        self.setMinimumHeight(156)

    def set_data(
        self,
        slices: List[Tuple[str, float, str, str]],
        center_title: str,
        center_sub: str = "",
    ) -> None:
        self._slices = [s for s in slices if s[1] > 0]
        self._center_title = center_title
        self._center_sub = center_sub
        self.update()

    def apply_palette(self, palette: Palette) -> None:
        self.palette = palette
        self.update()

    def paintEvent(self, event) -> None:  # noqa: N802
        p = QPainter(self)
        p.setRenderHint(QPainter.RenderHint.Antialiasing)
        w, h = self.width(), self.height()
        ring_d = min(132, max(84, h - 18))
        ring_rect = QRectF(8, (h - ring_d) / 2.0, ring_d, ring_d)

        total = sum(v for _, v, _, _ in self._slices)
        if total <= 0:
            pen = QPen(QColor(self.palette.border), 14.0)
            pen.setCapStyle(Qt.PenCapStyle.FlatCap)
            p.setPen(pen)
            p.drawArc(ring_rect.adjusted(10, 10, -10, -10), 0, 360 * 16)
        else:
            start_deg = 90.0 * 16.0
            for _lbl, val, _disp, hex_col in self._slices:
                span = -(val / float(total)) * 360.0 * 16.0
                pen = QPen(QColor(hex_col), 15.0)
                pen.setCapStyle(Qt.PenCapStyle.FlatCap)
                p.setPen(pen)
                p.drawArc(ring_rect.adjusted(10, 10, -10, -10), int(start_deg), int(span))
                start_deg += span

        # Center text
        f_big = QFont(p.font())
        f_big.setPixelSize(18)
        f_big.setWeight(QFont.Weight.Bold)
        p.setFont(f_big)
        p.setPen(QColor(self.palette.text_primary))
        p.drawText(
            QRectF(ring_rect.left(), ring_rect.center().y() - 18, ring_rect.width(), 22),
            Qt.AlignmentFlag.AlignCenter,
            self._center_title,
        )
        if self._center_sub:
            f_sub = QFont(p.font())
            f_sub.setPixelSize(10)
            p.setFont(f_sub)
            p.setPen(QColor(self.palette.text_muted))
            p.drawText(
                QRectF(ring_rect.left(), ring_rect.center().y() + 4, ring_rect.width(), 16),
                Qt.AlignmentFlag.AlignCenter,
                self._center_sub,
            )

        # Legend rows
        leg_x = int(ring_rect.right() + 18)
        leg_w = max(80, w - leg_x - 6)
        row_y = max(12, int((h - min(len(self._slices), 6) * 23) / 2))
        f_lbl = QFont(p.font())
        f_lbl.setPixelSize(12)
        fm = QFontMetrics(f_lbl)
        for lbl, _v, right_txt, hex_col in self._slices[:6]:
            p.setPen(Qt.PenStyle.NoPen)
            p.setBrush(QColor(hex_col))
            p.drawEllipse(QRectF(leg_x, row_y + 5, 8, 8))
            p.setFont(f_lbl)
            p.setPen(QColor(self.palette.text_primary))
            p.drawText(
                QRect(leg_x + 14, row_y, max(40, leg_w - 86), 18),
                Qt.AlignmentFlag.AlignLeft | Qt.AlignmentFlag.AlignVCenter,
                fm.elidedText(lbl, Qt.TextElideMode.ElideRight, max(40, leg_w - 86)),
            )
            p.setPen(QColor(self.palette.text_muted))
            p.drawText(
                QRect(leg_x + leg_w - 84, row_y, 84, 18),
                Qt.AlignmentFlag.AlignRight | Qt.AlignmentFlag.AlignVCenter,
                right_txt,
            )
            row_y += 23
        p.end()


class TreemapWidget(QWidget):
    """Proportional rectangular storage treemap with hover tooltip and click drill-down."""

    tile_clicked = Signal(str)

    def __init__(self, palette: Palette) -> None:
        super().__init__()
        self.palette = palette
        self._items: List[Tuple[str, int, str, str]] = []  # (label, bytes, detail, hex_color)
        self._tile_rects: List[QRectF] = []
        self._hover_idx = -1
        self.setMinimumHeight(156)
        self.setMouseTracking(True)
        self.setCursor(Qt.CursorShape.PointingHandCursor)

    def set_items(self, items: List[Tuple[str, int, str, str]]) -> None:
        self._items = [it for it in items if it[1] > 0][:8]
        self._hover_idx = -1
        self.update()

    def apply_palette(self, palette: Palette) -> None:
        self.palette = palette
        self.update()

    def _compute_rects(self) -> List[Tuple[QRectF, Tuple[str, int, str, str]]]:
        rect = QRectF(4, 4, max(40, self.width() - 8), max(40, self.height() - 8))
        if not self._items:
            return []
        total = float(sum(x[1] for x in self._items)) or 1.0
        out: List[Tuple[QRectF, Tuple[str, int, str, str]]] = []
        rem = QRectF(rect)
        items = list(self._items)
        rem_total = total
        for i, item in enumerate(items):
            if i == len(items) - 1:
                out.append((rem.adjusted(2, 2, -2, -2), item))
                break
            frac = max(0.08, min(0.85, item[1] / max(1.0, rem_total)))
            if rem.width() >= rem.height():
                w_slice = rem.width() * frac
                sub = QRectF(rem.left(), rem.top(), w_slice, rem.height())
                rem = QRectF(rem.left() + w_slice, rem.top(), rem.width() - w_slice, rem.height())
            else:
                h_slice = rem.height() * frac
                sub = QRectF(rem.left(), rem.top(), rem.width(), h_slice)
                rem = QRectF(rem.left(), rem.top() + h_slice, rem.width(), rem.height() - h_slice)
            rem_total -= item[1]
            out.append((sub.adjusted(2, 2, -2, -2), item))
        return out

    def mouseMoveEvent(self, event: QMouseEvent) -> None:  # noqa: N802
        pos = event.position()
        hit = -1
        for i, rc in enumerate(self._tile_rects):
            if rc.contains(pos):
                hit = i
                break
        if hit != self._hover_idx:
            self._hover_idx = hit
            self.update()
        super().mouseMoveEvent(event)

    def leaveEvent(self, event) -> None:  # noqa: N802
        if self._hover_idx != -1:
            self._hover_idx = -1
            self.update()
        super().leaveEvent(event)

    def mouseReleaseEvent(self, event: QMouseEvent) -> None:  # noqa: N802
        if event.button() == Qt.MouseButton.LeftButton and 0 <= self._hover_idx < len(self._items):
            self.tile_clicked.emit(self._items[self._hover_idx][0])
            event.accept()
            return
        super().mouseReleaseEvent(event)

    def event(self, event: QEvent) -> bool:
        if event.type() == QEvent.Type.ToolTip and 0 <= self._hover_idx < len(self._items):
            lbl, bval, det, _ = self._items[self._hover_idx]
            QToolTip.showText(self.mapToGlobal(event.pos()), f"{lbl}: {format_bytes(bval)} • {det}", self)  # type: ignore[attr-defined]
            return True
        return super().event(event)

    def paintEvent(self, event) -> None:  # noqa: N802
        p = QPainter(self)
        p.setRenderHint(QPainter.RenderHint.Antialiasing)
        pairs = self._compute_rects()
        self._tile_rects = [rc for rc, _ in pairs]
        if not pairs:
            p.setPen(QColor(self.palette.text_muted))
            p.drawText(self.rect(), Qt.AlignmentFlag.AlignCenter, "No managed storage yet.")
            p.end()
            return

        f_title = QFont(p.font())
        f_title.setPixelSize(11)
        f_title.setWeight(QFont.Weight.DemiBold)
        f_size = QFont(p.font())
        f_size.setPixelSize(14)
        f_size.setWeight(QFont.Weight.Bold)

        for idx, (rc, (lbl, bval, _det, hex_col)) in enumerate(pairs):
            col = QColor(hex_col)
            if idx == self._hover_idx:
                col = col.darker(112)
            p.setPen(Qt.PenStyle.NoPen)
            p.setBrush(col)
            p.drawRoundedRect(rc, 8.0, 8.0)

            if rc.width() >= 58 and rc.height() >= 34:
                p.setPen(QColor("#FFFFFF"))
                p.setFont(f_title)
                p.drawText(
                    QRectF(rc.left() + 8, rc.top() + 6, rc.width() - 16, 16),
                    Qt.AlignmentFlag.AlignLeft | Qt.AlignmentFlag.AlignVCenter,
                    QFontMetrics(f_title).elidedText(lbl, Qt.TextElideMode.ElideRight, int(rc.width() - 16)),
                )
            if rc.width() >= 68 and rc.height() >= 54:
                p.setFont(f_size)
                p.drawText(
                    QRectF(rc.left() + 8, rc.top() + 24, rc.width() - 16, 20),
                    Qt.AlignmentFlag.AlignLeft | Qt.AlignmentFlag.AlignVCenter,
                    format_bytes(bval),
                )
        p.end()


class ActivityHeatmapWidget(QWidget):
    """14-week daily organization heatmap in local timezone (AN-022)."""

    day_clicked = Signal(str)

    def __init__(self, palette: Palette) -> None:
        super().__init__()
        self.palette = palette
        self._days: List[Tuple[str, int]] = []
        self._cells: List[Tuple[QRectF, str, int]] = []
        self._hover_idx = -1
        self.setMinimumHeight(118)
        self.setMouseTracking(True)

    def set_days(self, days_98: List[Tuple[str, int]]) -> None:
        self._days = list(days_98)
        self._hover_idx = -1
        self.update()

    def apply_palette(self, palette: Palette) -> None:
        self.palette = palette
        self.update()

    def mouseMoveEvent(self, event: QMouseEvent) -> None:  # noqa: N802
        pos = event.position()
        hit = -1
        for i, (rc, _d, _c) in enumerate(self._cells):
            if rc.contains(pos):
                hit = i
                break
        if hit != self._hover_idx:
            self._hover_idx = hit
            self.update()
        super().mouseMoveEvent(event)

    def event(self, event: QEvent) -> bool:
        if event.type() == QEvent.Type.ToolTip and 0 <= self._hover_idx < len(self._cells):
            _rc, d_iso, cnt = self._cells[self._hover_idx]
            QToolTip.showText(self.mapToGlobal(event.pos()), f"{d_iso}: {cnt} file(s)", self)  # type: ignore[attr-defined]
            return True
        return super().event(event)

    def mouseReleaseEvent(self, event: QMouseEvent) -> None:  # noqa: N802
        if event.button() == Qt.MouseButton.LeftButton and 0 <= self._hover_idx < len(self._cells):
            self.day_clicked.emit(self._cells[self._hover_idx][1])
            event.accept()
            return
        super().mouseReleaseEvent(event)

    def paintEvent(self, event) -> None:  # noqa: N802
        p = QPainter(self)
        p.setRenderHint(QPainter.RenderHint.Antialiasing)
        self._cells = []
        if not self._days:
            p.end()
            return
        cols = 14
        rows = 7
        left_pad = 28
        cell = min(14, max(8, int((self.width() - left_pad - 8) / cols) - 4))
        gap = 4
        max_c = max((c for _, c in self._days), default=1) or 1

        f_lbl = QFont(p.font())
        f_lbl.setPixelSize(9)
        p.setFont(f_lbl)
        day_names = ["M", "T", "W", "T", "F", "S", "S"]
        for r in range(rows):
            p.setPen(QColor(self.palette.text_muted))
            p.drawText(QRect(2, r * (cell + gap) + 4, 20, cell), Qt.AlignmentFlag.AlignLeft | Qt.AlignmentFlag.AlignVCenter, day_names[r])

        dark = self.palette.name == "dark"
        empty_col = "#242A36" if dark else "#EEF2F7"
        shades = ["#1E3A5F", "#1D4ED8", "#3B82F6", "#60A5FA"] if dark else ["#BFDBFE", "#60A5FA", "#2563EB", "#1D4ED8"]

        for idx, (d_iso, cnt) in enumerate(self._days[:98]):
            col_i = idx // 7
            row_i = idx % 7
            x = left_pad + col_i * (cell + gap)
            y = row_i * (cell + gap) + 4
            rc = QRectF(x, y, cell, cell)
            self._cells.append((rc, d_iso, cnt))
            if cnt <= 0:
                c = QColor(empty_col)
            else:
                bucket = min(3, int((cnt / float(max_c)) * 3.99))
                c = QColor(shades[bucket])
            p.setPen(QPen(QColor(self.palette.text_primary), 1.2) if idx == self._hover_idx else Qt.PenStyle.NoPen)
            p.setBrush(c)
            p.drawRoundedRect(rc, 3.0, 3.0)
        p.end()


class AnalyticsPage(QWidget):
    """Module 04 Analytics: 5 interactive dashboards with accurate shared telemetry and Report Center."""

    tab_changed = Signal(int)
    filters_changed = Signal()
    drill_requested = Signal(str, str)  # kind ("history"|"issues"|"restored"|"category"), value

    def __init__(
        self,
        palette: Palette,
        on_reveal: Callable[[Path], None],
        on_export_notice: Optional[Callable[[str], None]] = None,
        on_open_duplicates: Optional[Callable[[], None]] = None,
        on_open_ai_settings: Optional[Callable[[], None]] = None,
        on_open_rules: Optional[Callable[[], None]] = None,
        on_organize_now: Optional[Callable[[], None]] = None,
        on_record_report: Optional[Callable[[ReportConfig, Path], None]] = None,
        on_remove_report: Optional[Callable[[int], None]] = None,
    ) -> None:
        super().__init__()
        self.palette = palette
        self._on_reveal = on_reveal
        self._on_export_notice = on_export_notice
        self._on_open_duplicates = on_open_duplicates
        self._on_open_ai_settings = on_open_ai_settings
        self._on_open_rules = on_open_rules
        self._on_organize_now = on_organize_now
        self._on_record_report = on_record_report
        self._on_remove_report = on_remove_report

        self._last_summary: Dict[str, object] = {}
        self._records_snapshot: Sequence[MoveRecord] = ()
        self._report_history: List[Dict[str, object]] = []
        self._ai_runtime_state: Dict[str, object] = {}
        self._cat_toggle_mode = "count"  # "count" | "size"
        self._storage_mode = "inventory"  # "inventory" | "historical"
        self._storage_metric = "size"  # "size" | "count"
        self._report_template = "workspace_summary"
        self._report_format = "pdf"

        outer = QVBoxLayout(self)
        outer.setContentsMargins(0, 0, 0, 0)
        outer.setSpacing(10)

        # Secondary 5-tab bar + global filter strip
        nav_row = QHBoxLayout()
        nav_row.setSpacing(8)
        self.tab_buttons: List[QPushButton] = []
        self.tab_chip_bar = ChipBar(palette)
        for idx, label in enumerate(("Overview", "Storage & Files", "Automation", "Classification & AI", "Reports")):
            btn = ChipButton(label)
            btn.clicked.connect(lambda _c=False, i=idx: self.set_active_tab(i))
            self.tab_chip_bar.add_chip(btn)
            self.tab_buttons.append(btn)
        nav_row.addWidget(self.tab_chip_bar, stretch=1)

        self.period_combo = ModernDropdown(palette, placeholder="Period", compact=True, parent=self)
        self.period_combo.setFixedWidth(134)
        for lbl, dval in (
            ("Today", 1),
            ("Yesterday", -1),
            ("Last 7 days", 7),
            ("Last 14 days", 14),
            ("Last 30 days", 30),
            ("Last 90 days", 90),
            ("All time", 0),
        ):
            self.period_combo.addItem(lbl, dval)
        p_idx = self.period_combo.findData(14)
        if p_idx >= 0:
            self.period_combo.setCurrentIndex(p_idx)
        self.period_combo.activated.connect(lambda _i: self.filters_changed.emit())
        nav_row.addWidget(self.period_combo)

        self.mode_filter_combo = ModernDropdown(palette, placeholder="All modes", compact=True, parent=self)
        self.mode_filter_combo.setFixedWidth(120)
        self.mode_filter_combo.addItem("All modes", "All")
        self.mode_filter_combo.addItem("Automatic", "automatic")
        self.mode_filter_combo.addItem("Manual", "manual")
        self.mode_filter_combo.activated.connect(lambda _i: self.filters_changed.emit())
        nav_row.addWidget(self.mode_filter_combo)

        self.export_quick_btn = QPushButton("Export report")
        self.export_quick_btn.setObjectName("OutlinedBtn")
        self.export_quick_btn.setCursor(Qt.CursorShape.PointingHandCursor)
        self.export_quick_btn.clicked.connect(lambda: self.set_active_tab(4))
        nav_row.addWidget(self.export_quick_btn)
        outer.addLayout(nav_row)

        meta_row = QHBoxLayout()
        meta_row.setSpacing(8)
        self.scope_lbl = QLabel("All watched folders • Last 14 days")
        self.scope_lbl.setObjectName("SectionSub")
        meta_row.addWidget(self.scope_lbl)
        meta_row.addStretch()
        self.comparison_lbl = QLabel("")
        self.comparison_lbl.setObjectName("SectionSub")
        meta_row.addWidget(self.comparison_lbl)
        outer.addLayout(meta_row)

        # Compact UI State Banner (First-Time User / Error / No Activity / Loading / Export Done)
        self.state_banner = QFrame()
        self.state_banner.setObjectName("SurfaceSheet")
        sb_lay = QHBoxLayout(self.state_banner)
        sb_lay.setContentsMargins(14, 10, 14, 10)
        sb_lay.setSpacing(10)
        self.state_banner_title = QLabel("")
        self.state_banner_sub = QLabel("")
        self.state_banner_btn = QPushButton("Action")
        self.state_banner_btn.setObjectName("OutlinedBtn")
        self.state_banner_btn.setCursor(Qt.CursorShape.PointingHandCursor)
        self._state_cb: Optional[Callable[[], None]] = None
        self.state_banner_btn.clicked.connect(lambda: self._state_cb() if self._state_cb else None)
        sb_lay.addWidget(self.state_banner_title)
        sb_lay.addWidget(self.state_banner_sub, stretch=1)
        sb_lay.addWidget(self.state_banner_btn)
        self.state_banner.hide()
        outer.addWidget(self.state_banner)

        # 5-Tab Stack
        self.tab_stack = QStackedWidget()
        self.tab_stack.addWidget(self._build_overview_tab())
        self.tab_stack.addWidget(self._build_storage_tab())
        self.tab_stack.addWidget(self._build_automation_tab())
        self.tab_stack.addWidget(self._build_ai_tab())
        self.tab_stack.addWidget(self._build_reports_tab())
        outer.addWidget(self.tab_stack, stretch=1)

        self.set_active_tab(0, emit_signal=False)
        self.apply_palette(palette)

    # ------------------------------------------------------------------ Builders
    def _wrap_scroll(self, layout_fn: Callable[[QVBoxLayout], None]) -> QScrollArea:
        scroll = QScrollArea()
        scroll.setWidgetResizable(True)
        scroll.setHorizontalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOff)
        body = QWidget()
        body.setObjectName("ScrollContainer")
        b_lay = QVBoxLayout(body)
        b_lay.setContentsMargins(0, 4, 8, 16)
        b_lay.setSpacing(14)
        layout_fn(b_lay)
        b_lay.addStretch()
        scroll.setWidget(body)
        return scroll

    def _build_overview_tab(self) -> QWidget:
        def _fill(b_lay: QVBoxLayout) -> None:
            kpi_row = QHBoxLayout()
            kpi_row.setSpacing(12)
            self.kpi_total = StatTile("Files organized", _COLOR_BLUE, self.palette, icon_name="latest")
            self.kpi_size = StatTile("Data moved", _COLOR_TEAL, self.palette, icon_name="analytics")
            self.kpi_top = StatTile("Top category", _COLOR_PURPLE, self.palette, icon_name="layers")
            self.kpi_conf = StatTile("Avg confidence", _COLOR_GREEN, self.palette, icon_name="rules")
            for tile in (self.kpi_total, self.kpi_size, self.kpi_top, self.kpi_conf):
                kpi_row.addWidget(tile, stretch=1)
            b_lay.addLayout(kpi_row)

            # Secondary live summary rates pill bar
            self.ov_rates_lbl = QLabel("Automation rate: N/A  •  Success rate: N/A")
            self.ov_rates_lbl.setObjectName("SectionSub")
            b_lay.addWidget(self.ov_rates_lbl)

            mid = QHBoxLayout()
            mid.setSpacing(12)
            self.ov_act_sheet = QFrame()
            self.ov_act_sheet.setObjectName("SurfaceSheet")
            al = QVBoxLayout(self.ov_act_sheet)
            al.setContentsMargins(18, 14, 18, 14)
            al.setSpacing(8)
            self.ov_act_hdr = QLabel("Automatic vs manual organization")
            al.addWidget(self.ov_act_hdr)
            self.activity_chart = ActivityBarChart(self.palette)
            self.activity_chart.bar_clicked.connect(lambda d, _l: self.drill_requested.emit("date", d))
            al.addWidget(self.activity_chart)
            mid.addWidget(self.ov_act_sheet, stretch=3)

            self.ov_meth_sheet = QFrame()
            self.ov_meth_sheet.setObjectName("SurfaceSheet")
            ml = QVBoxLayout(self.ov_meth_sheet)
            ml.setContentsMargins(18, 14, 18, 14)
            ml.setSpacing(8)
            self.ov_meth_hdr = QLabel("Organization method")
            ml.addWidget(self.ov_meth_hdr)
            self.ov_method_donut = DonutChartWidget(self.palette)
            ml.addWidget(self.ov_method_donut)
            mid.addWidget(self.ov_meth_sheet, stretch=2)
            b_lay.addLayout(mid)

            bot = QHBoxLayout()
            bot.setSpacing(12)
            self.cat_sheet = QFrame()
            self.cat_sheet.setObjectName("SurfaceSheet")
            cl = QVBoxLayout(self.cat_sheet)
            cl.setContentsMargins(18, 14, 18, 14)
            cl.setSpacing(8)
            cat_top = QHBoxLayout()
            self.cat_hdr = QLabel("File categories")
            cat_top.addWidget(self.cat_hdr)
            cat_top.addStretch()
            self.cat_mode_btn = QPushButton("Count / Size")
            self.cat_mode_btn.setObjectName("OutlinedBtn")
            self.cat_mode_btn.setCursor(Qt.CursorShape.PointingHandCursor)
            self.cat_mode_btn.clicked.connect(self._toggle_cat_mode)
            cat_top.addWidget(self.cat_mode_btn)
            cl.addLayout(cat_top)
            self.cat_bars = BreakdownBarsWidget(self.palette)
            self.cat_bars.item_clicked.connect(lambda cat: self.drill_requested.emit("category", cat))
            cl.addWidget(self.cat_bars)
            bot.addWidget(self.cat_sheet, stretch=1)

            self.ins_sheet = QFrame()
            self.ins_sheet.setObjectName("SurfaceSheet")
            il = QVBoxLayout(self.ins_sheet)
            il.setContentsMargins(18, 14, 18, 14)
            il.setSpacing(8)
            self.ins_hdr = QLabel("Workspace insights")
            il.addWidget(self.ins_hdr)
            self.insights_layout = QVBoxLayout()
            self.insights_layout.setSpacing(6)
            il.addLayout(self.insights_layout)
            self.heatmap_widget = ActivityHeatmapWidget(self.palette)
            self.heatmap_widget.day_clicked.connect(lambda d: self.drill_requested.emit("date", d))
            il.addWidget(self.heatmap_widget)
            bot.addWidget(self.ins_sheet, stretch=1)
            b_lay.addLayout(bot)

        return self._wrap_scroll(_fill)

    def _build_storage_tab(self) -> QWidget:
        def _fill(b_lay: QVBoxLayout) -> None:
            top = QHBoxLayout()
            self.storage_mode_btn = QPushButton("Mode: Current Inventory")
            self.storage_mode_btn.setObjectName("OutlinedBtn")
            self.storage_mode_btn.setCursor(Qt.CursorShape.PointingHandCursor)
            self.storage_mode_btn.clicked.connect(self._toggle_storage_mode)
            self.storage_verified_lbl = QLabel("")
            self.storage_verified_lbl.setObjectName("SectionSub")
            top.addWidget(self.storage_mode_btn)
            top.addStretch()
            top.addWidget(self.storage_verified_lbl)
            b_lay.addLayout(top)

            kr = QHBoxLayout()
            kr.setSpacing(12)
            self.kpi_managed = StatTile("Managed files", _COLOR_BLUE, self.palette, icon_name="folder")
            self.kpi_footprint = StatTile("Storage footprint", _COLOR_TEAL, self.palette, icon_name="analytics")
            self.kpi_dups = StatTile("Duplicate copies", _COLOR_PURPLE, self.palette, icon_name="layers")
            self.kpi_cleanup = StatTile("Potential cleanup", _COLOR_AMBER, self.palette, icon_name="latest")
            for tile in (self.kpi_managed, self.kpi_footprint, self.kpi_dups, self.kpi_cleanup):
                kr.addWidget(tile, stretch=1)
            b_lay.addLayout(kr)

            mid = QHBoxLayout()
            mid.setSpacing(12)
            self.st_dist_sheet = QFrame()
            self.st_dist_sheet.setObjectName("SurfaceSheet")
            dl = QVBoxLayout(self.st_dist_sheet)
            dl.setContentsMargins(18, 14, 18, 14)
            dh = QHBoxLayout()
            self.st_dist_hdr = QLabel("File category distribution")
            dh.addWidget(self.st_dist_hdr)
            dh.addStretch()
            self.st_metric_btn = QPushButton("Size / Count")
            self.st_metric_btn.setObjectName("OutlinedBtn")
            self.st_metric_btn.setCursor(Qt.CursorShape.PointingHandCursor)
            self.st_metric_btn.clicked.connect(self._toggle_storage_metric)
            dh.addWidget(self.st_metric_btn)
            dl.addLayout(dh)
            self.storage_donut = DonutChartWidget(self.palette)
            dl.addWidget(self.storage_donut)
            mid.addWidget(self.st_dist_sheet, stretch=1)

            self.st_tree_sheet = QFrame()
            self.st_tree_sheet.setObjectName("SurfaceSheet")
            tl = QVBoxLayout(self.st_tree_sheet)
            tl.setContentsMargins(18, 14, 18, 14)
            self.st_tree_hdr = QLabel("Storage footprint treemap")
            tl.addWidget(self.st_tree_hdr)
            self.treemap = TreemapWidget(self.palette)
            self.treemap.tile_clicked.connect(lambda cat: self.drill_requested.emit("category", cat))
            tl.addWidget(self.treemap)
            mid.addWidget(self.st_tree_sheet, stretch=1)
            b_lay.addLayout(mid)

            mid2 = QHBoxLayout()
            mid2.setSpacing(12)
            self.size_dist_sheet = QFrame()
            self.size_dist_sheet.setObjectName("SurfaceSheet")
            sdl = QVBoxLayout(self.size_dist_sheet)
            sdl.setContentsMargins(18, 14, 18, 14)
            self.size_dist_hdr = QLabel("File size distribution")
            sdl.addWidget(self.size_dist_hdr)
            self.size_bars = BreakdownBarsWidget(self.palette)
            sdl.addWidget(self.size_bars)
            mid2.addWidget(self.size_dist_sheet, stretch=1)

            self.folder_sheet = QFrame()
            self.folder_sheet.setObjectName("SurfaceSheet")
            fl = QVBoxLayout(self.folder_sheet)
            fl.setContentsMargins(18, 14, 18, 14)
            self.folder_hdr = QLabel("Storage by watched folder (deduplicated)")
            fl.addWidget(self.folder_hdr)
            self.folder_bars = BreakdownBarsWidget(self.palette)
            fl.addWidget(self.folder_bars)
            mid2.addWidget(self.folder_sheet, stretch=1)
            b_lay.addLayout(mid2)

            bot = QHBoxLayout()
            bot.setSpacing(12)
            self.large_sheet = QFrame()
            self.large_sheet.setObjectName("SurfaceSheet")
            ll = QVBoxLayout(self.large_sheet)
            ll.setContentsMargins(18, 14, 18, 14)
            self.large_hdr = QLabel("Largest managed files")
            ll.addWidget(self.large_hdr)
            self.large_rows_layout = QVBoxLayout()
            self.large_rows_layout.setSpacing(4)
            ll.addLayout(self.large_rows_layout)
            bot.addWidget(self.large_sheet, stretch=3)

            self.opt_sheet = QFrame()
            self.opt_sheet.setObjectName("SurfaceSheet")
            ol = QVBoxLayout(self.opt_sheet)
            ol.setContentsMargins(18, 14, 18, 14)
            ol.setSpacing(8)
            self.opt_hdr = QLabel("Storage optimization")
            self.opt_value_lbl = QLabel("0 B")
            self.opt_desc_lbl = QLabel("Potentially reclaimable from duplicate copies")
            self.opt_desc_lbl.setWordWrap(True)
            ol.addWidget(self.opt_hdr)
            ol.addWidget(self.opt_value_lbl)
            ol.addWidget(self.opt_desc_lbl)
            if self._on_open_duplicates is not None:
                dup_btn = QPushButton("Open Duplicate Radar")
                dup_btn.setObjectName("PrimaryBtn")
                dup_btn.setCursor(Qt.CursorShape.PointingHandCursor)
                dup_btn.clicked.connect(self._on_open_duplicates)
                ol.addWidget(dup_btn)
            ol.addStretch()
            bot.addWidget(self.opt_sheet, stretch=2)
            b_lay.addLayout(bot)

        return self._wrap_scroll(_fill)

    def _build_automation_tab(self) -> QWidget:
        def _fill(b_lay: QVBoxLayout) -> None:
            kr = QHBoxLayout()
            kr.setSpacing(12)
            self.kpi_auto_cnt = StatTile("Automatic files", _COLOR_BLUE, self.palette, icon_name="latest")
            self.kpi_manual_cnt = StatTile("Manual / assisted", _COLOR_PURPLE, self.palette, icon_name="layers")
            self.kpi_success_rate = StatTile("Success rate", _COLOR_GREEN, self.palette, icon_name="rules")
            self.kpi_failed_cnt = StatTile("Failed operations", _COLOR_RED, self.palette, icon_name="analytics")
            for tile in (self.kpi_auto_cnt, self.kpi_manual_cnt, self.kpi_success_rate, self.kpi_failed_cnt):
                kr.addWidget(tile, stretch=1)
            b_lay.addLayout(kr)

            mid = QHBoxLayout()
            mid.setSpacing(12)
            self.auto_trend_sheet = QFrame()
            self.auto_trend_sheet.setObjectName("SurfaceSheet")
            atl = QVBoxLayout(self.auto_trend_sheet)
            atl.setContentsMargins(18, 14, 18, 14)
            self.auto_trend_hdr = QLabel("Automatic vs manual organization trend")
            atl.addWidget(self.auto_trend_hdr)
            self.auto_activity_chart = ActivityBarChart(self.palette)
            atl.addWidget(self.auto_activity_chart)
            mid.addWidget(self.auto_trend_sheet, stretch=3)

            self.rel_sheet = QFrame()
            self.rel_sheet.setObjectName("SurfaceSheet")
            rl = QVBoxLayout(self.rel_sheet)
            rl.setContentsMargins(18, 14, 18, 14)
            self.rel_hdr = QLabel("Processing reliability")
            rl.addWidget(self.rel_hdr)
            self.reliability_donut = DonutChartWidget(self.palette)
            rl.addWidget(self.reliability_donut)
            mid.addWidget(self.rel_sheet, stretch=2)
            b_lay.addLayout(mid)

            bot = QHBoxLayout()
            bot.setSpacing(12)
            self.rules_sheet = QFrame()
            self.rules_sheet.setObjectName("SurfaceSheet")
            rul = QVBoxLayout(self.rules_sheet)
            rul.setContentsMargins(18, 14, 18, 14)
            self.rules_hdr = QLabel("Top-performing rules")
            rul.addWidget(self.rules_hdr)
            self.rule_bars = BreakdownBarsWidget(self.palette)
            rul.addWidget(self.rule_bars)
            bot.addWidget(self.rules_sheet, stretch=1)

            self.fail_sheet = QFrame()
            self.fail_sheet.setObjectName("SurfaceSheet")
            fl = QVBoxLayout(self.fail_sheet)
            fl.setContentsMargins(18, 14, 18, 14)
            self.fail_hdr = QLabel("Failure analysis & Recovery")
            fl.addWidget(self.fail_hdr)
            self.fail_bars = BreakdownBarsWidget(self.palette)
            fl.addWidget(self.fail_bars)
            self.undo_recovery_lbl = QLabel("")
            self.undo_recovery_lbl.setWordWrap(True)
            fl.addWidget(self.undo_recovery_lbl)
            bot.addWidget(self.fail_sheet, stretch=1)
            b_lay.addLayout(bot)

        return self._wrap_scroll(_fill)

    def _build_ai_tab(self) -> QWidget:
        def _fill(b_lay: QVBoxLayout) -> None:
            kr = QHBoxLayout()
            kr.setSpacing(12)
            self.kpi_classified = StatTile("Classified events", _COLOR_BLUE, self.palette, icon_name="latest")
            self.kpi_ai_assisted = StatTile("AI-assisted files", _COLOR_PURPLE, self.palette, icon_name="layers")
            self.kpi_ocr_files = StatTile("OCR-processed files", _COLOR_TEAL, self.palette, icon_name="analytics")
            self.kpi_ai_accept = StatTile("AI acceptance rate", _COLOR_GREEN, self.palette, icon_name="rules")
            for tile in (self.kpi_classified, self.kpi_ai_assisted, self.kpi_ocr_files, self.kpi_ai_accept):
                kr.addWidget(tile, stretch=1)
            b_lay.addLayout(kr)

            mid = QHBoxLayout()
            mid.setSpacing(12)
            self.meth_sheet = QFrame()
            self.meth_sheet.setObjectName("SurfaceSheet")
            ml = QVBoxLayout(self.meth_sheet)
            ml.setContentsMargins(18, 14, 18, 14)
            self.meth_hdr = QLabel("Primary classification methods")
            ml.addWidget(self.meth_hdr)
            self.method_bars = BreakdownBarsWidget(self.palette)
            ml.addWidget(self.method_bars)
            mid.addWidget(self.meth_sheet, stretch=1)

            self.pdf_sheet = QFrame()
            self.pdf_sheet.setObjectName("SurfaceSheet")
            pl = QVBoxLayout(self.pdf_sheet)
            pl.setContentsMargins(18, 14, 18, 14)
            self.pdf_hdr = QLabel("PDF topics breakdown")
            pl.addWidget(self.pdf_hdr)
            self.pdf_donut = DonutChartWidget(self.palette)
            pl.addWidget(self.pdf_donut)
            mid.addWidget(self.pdf_sheet, stretch=1)
            b_lay.addLayout(mid)

            bot = QHBoxLayout()
            bot.setSpacing(12)
            self.ai_perf_sheet = QFrame()
            self.ai_perf_sheet.setObjectName("SurfaceSheet")
            apl = QVBoxLayout(self.ai_perf_sheet)
            apl.setContentsMargins(18, 14, 18, 14)
            self.ai_perf_hdr = QLabel("Local AI acceptance vs confidence")
            self.ai_perf_lbl = QLabel("")
            self.ai_perf_lbl.setWordWrap(True)
            apl.addWidget(self.ai_perf_hdr)
            apl.addWidget(self.ai_perf_lbl)
            bot.addWidget(self.ai_perf_sheet, stretch=1)

            self.ai_status_sheet = QFrame()
            self.ai_status_sheet.setObjectName("SurfaceSheet")
            asl = QVBoxLayout(self.ai_status_sheet)
            asl.setContentsMargins(18, 14, 18, 14)
            asl.setSpacing(8)
            self.ai_status_hdr = QLabel("Intelligence & OCR live status")
            self.ai_status_lbl = QLabel("")
            self.ai_status_lbl.setWordWrap(True)
            asl.addWidget(self.ai_status_hdr)
            asl.addWidget(self.ai_status_lbl)
            if self._on_open_ai_settings is not None:
                cfg_btn = QPushButton("Manage AI & OCR settings →")
                cfg_btn.setObjectName("OutlinedBtn")
                cfg_btn.setCursor(Qt.CursorShape.PointingHandCursor)
                cfg_btn.clicked.connect(self._on_open_ai_settings)
                asl.addWidget(cfg_btn)
            bot.addWidget(self.ai_status_sheet, stretch=1)
            b_lay.addLayout(bot)

        return self._wrap_scroll(_fill)

    def _build_reports_tab(self) -> QWidget:
        def _fill(b_lay: QVBoxLayout) -> None:
            tpl_row = QHBoxLayout()
            tpl_row.setSpacing(10)
            self.template_btns: Dict[str, QPushButton] = {}
            for key, title, sub in REPORT_TEMPLATES:
                btn = QPushButton(f"{title}\n{sub}")
                btn.setObjectName("ChipBtn")
                btn.setCursor(Qt.CursorShape.PointingHandCursor)
                btn.clicked.connect(lambda _c=False, k=key, t=title: self._select_template(k, t))
                tpl_row.addWidget(btn)
                self.template_btns[key] = btn
            b_lay.addLayout(tpl_row)

            split = QHBoxLayout()
            split.setSpacing(12)

            self.rep_cfg_sheet = QFrame()
            self.rep_cfg_sheet.setObjectName("SurfaceSheet")
            rcl = QVBoxLayout(self.rep_cfg_sheet)
            rcl.setContentsMargins(18, 14, 18, 14)
            rcl.setSpacing(8)
            self.rep_cfg_hdr = QLabel("Configure report")
            rcl.addWidget(self.rep_cfg_hdr)

            self.report_title_input = QLineEdit("Workspace Analytics Report")
            self.report_title_input.textChanged.connect(lambda _t: self._refresh_report_preview())
            rcl.addWidget(QLabel("Report title"))
            rcl.addWidget(self.report_title_input)

            self.rep_sections_panel = CollapsiblePanel(
                "Customize included sections",
                self.palette,
                subtitle="5 sections + privacy toggle",
                expanded=False,
            )
            sec_chk_lay = QVBoxLayout()
            sec_chk_lay.setContentsMargins(14, 4, 14, 10)
            sec_chk_lay.setSpacing(6)
            self.section_checks: Dict[str, QCheckBox] = {}
            for skey, slbl in (
                ("summary", "Executive summary"),
                ("storage", "Storage and file categories"),
                ("automation", "Automation & rule performance"),
                ("classification", "Classification, AI & reading"),
                ("recovery", "Undo and recovery"),
            ):
                chk = QCheckBox(slbl)
                chk.setChecked(True)
                chk.toggled.connect(lambda _v: self._refresh_report_preview())
                sec_chk_lay.addWidget(chk)
                self.section_checks[skey] = chk

            self.include_paths_chk = QCheckBox("Include filenames and full paths (off by default for privacy)")
            self.include_paths_chk.setChecked(False)
            self.include_paths_chk.toggled.connect(lambda _v: self._refresh_report_preview())
            sec_chk_lay.addWidget(self.include_paths_chk)
            self.rep_sections_panel.content_layout.addLayout(sec_chk_lay)
            rcl.addWidget(self.rep_sections_panel)

            fmt_row = QHBoxLayout()
            self.fmt_btns: Dict[str, QPushButton] = {}
            for fk, fl in (("pdf", "PDF"), ("xlsx", "Excel (.xlsx)"), ("csv", "CSV")):
                fb = ChipButton(fl)
                fb.clicked.connect(lambda _c=False, k=fk: self._select_report_format(k))
                fmt_row.addWidget(fb)
                self.fmt_btns[fk] = fb
            fmt_row.addStretch()
            self.generate_report_btn = QPushButton("Generate report")
            self.generate_report_btn.setObjectName("PrimaryBtn")
            self.generate_report_btn.setCursor(Qt.CursorShape.PointingHandCursor)
            self.generate_report_btn.clicked.connect(self._export_report)
            fmt_row.addWidget(self.generate_report_btn)
            rcl.addLayout(fmt_row)
            split.addWidget(self.rep_cfg_sheet, stretch=1)

            self.rep_prev_sheet = QFrame()
            self.rep_prev_sheet.setObjectName("SurfaceSheet")
            rpl = QVBoxLayout(self.rep_prev_sheet)
            rpl.setContentsMargins(18, 14, 18, 14)
            self.rep_prev_hdr = QLabel("Report preview")
            self.report_preview_lbl = QLabel("")
            self.report_preview_lbl.setWordWrap(True)
            rpl.addWidget(self.rep_prev_hdr)
            rpl.addWidget(self.report_preview_lbl)
            rpl.addStretch()
            split.addWidget(self.rep_prev_sheet, stretch=1)
            b_lay.addLayout(split)

            self.rep_hist_sheet = QFrame()
            self.rep_hist_sheet.setObjectName("SurfaceSheet")
            rhl = QVBoxLayout(self.rep_hist_sheet)
            rhl.setContentsMargins(18, 14, 18, 14)
            self.rep_hist_hdr = QLabel("Recently generated reports")
            rhl.addWidget(self.rep_hist_hdr)
            self.report_history_layout = QVBoxLayout()
            self.report_history_layout.setSpacing(6)
            rhl.addLayout(self.report_history_layout)
            b_lay.addWidget(self.rep_hist_sheet)

        return self._wrap_scroll(_fill)

    # ------------------------------------------------------------------ Interactions
    def set_active_tab(self, index: int, emit_signal: bool = True) -> None:
        idx = max(0, min(4, int(index)))
        self.tab_stack.setCurrentIndex(idx)
        for i, btn in enumerate(self.tab_buttons):
            btn.setProperty("active", "true" if i == idx else "false")
            btn.style().unpolish(btn)
            btn.style().polish(btn)
        if emit_signal:
            self.tab_changed.emit(idx)

    def _toggle_cat_mode(self) -> None:
        self._cat_toggle_mode = "size" if self._cat_toggle_mode == "count" else "count"
        self.cat_mode_btn.setText("Showing: Size" if self._cat_toggle_mode == "size" else "Showing: Count")
        self._render_category_bars()

    def _toggle_storage_metric(self) -> None:
        self._storage_metric = "count" if self._storage_metric == "size" else "size"
        self.st_metric_btn.setText("Showing: Count" if self._storage_metric == "count" else "Showing: Size")
        self._render_storage_tab()

    def _toggle_storage_mode(self) -> None:
        self._storage_mode = "historical" if self._storage_mode == "inventory" else "inventory"
        self.storage_mode_btn.setText(
            "Mode: Historical Activity" if self._storage_mode == "historical" else "Mode: Current Inventory"
        )
        self._render_storage_tab()

    def _select_template(self, key: str, title: str) -> None:
        self._report_template = key
        self.report_title_input.setText(f"{title} Report")
        for k, btn in self.template_btns.items():
            btn.setProperty("active", "true" if k == key else "false")
            btn.style().unpolish(btn)
            btn.style().polish(btn)
        self._refresh_report_preview()

    def _select_report_format(self, fmt: str) -> None:
        self._report_format = fmt
        for k, btn in self.fmt_btns.items():
            btn.setProperty("active", "true" if k == fmt else "false")
            btn.style().unpolish(btn)
            btn.style().polish(btn)

    def current_report_config(self) -> ReportConfig:
        sections = [k for k, chk in self.section_checks.items() if chk.isChecked()]
        return ReportConfig(
            template=self._report_template,
            title=self.report_title_input.text().strip() or "Workspace Analytics Report",
            period_label=self.period_combo.currentText(),
            folder_scope=self.scope_lbl.text().split("•")[0].strip(),
            fmt=self._report_format,
            include_paths=self.include_paths_chk.isChecked(),
            sections=sections,
        )

    def _refresh_report_preview(self) -> None:
        if not hasattr(self, "report_preview_lbl"):
            return
        cfg = self.current_report_config()
        self.report_preview_lbl.setText(build_report_preview_text(self._last_summary, cfg))

    def set_ui_state(self, state_key: str, title: str, detail: str, btn_text: str = "", cb: Optional[Callable[[], None]] = None) -> None:
        if state_key == "data_available" or not title:
            self.state_banner.hide()
            return
        self.state_banner_title.setText(f"• {title}")
        self.state_banner_sub.setText(detail)
        self._state_cb = cb
        self.state_banner_btn.setVisible(bool(btn_text and cb is not None))
        self.state_banner_btn.setText(btn_text or "Action")
        self.state_banner.show()

    # ------------------------------------------------------------------ Theming & Data
    def apply_palette(self, palette: Palette) -> None:
        if hasattr(self, "tab_chip_bar"):
            self.tab_chip_bar.apply_palette(palette)
        if hasattr(self, "rep_sections_panel"):
            self.rep_sections_panel.apply_palette(palette)
        self.palette = palette
        for tile in (
            self.kpi_total, self.kpi_size, self.kpi_top, self.kpi_conf,
            self.kpi_managed, self.kpi_footprint, self.kpi_dups, self.kpi_cleanup,
            self.kpi_auto_cnt, self.kpi_manual_cnt, self.kpi_success_rate, self.kpi_failed_cnt,
            self.kpi_classified, self.kpi_ai_assisted, self.kpi_ocr_files, self.kpi_ai_accept,
        ):
            tile.apply_palette(palette)
        for dd in (self.period_combo, self.mode_filter_combo):
            dd.apply_palette(palette)
        for w in (
            self.activity_chart, self.ov_method_donut, self.cat_bars, self.heatmap_widget,
            self.storage_donut, self.treemap, self.size_bars, self.folder_bars,
            self.auto_activity_chart, self.reliability_donut, self.rule_bars, self.fail_bars,
            self.method_bars, self.pdf_donut,
        ):
            w.apply_palette(palette)
        hdr_qss = f"color: {palette.text_primary}; font-size: 14px; font-weight: 600; background: transparent;"
        for lbl in (
            self.ov_act_hdr, self.ov_meth_hdr, self.cat_hdr, self.ins_hdr,
            self.st_dist_hdr, self.st_tree_hdr, self.size_dist_hdr, self.folder_hdr, self.large_hdr, self.opt_hdr,
            self.auto_trend_hdr, self.rel_hdr, self.rules_hdr, self.fail_hdr,
            self.meth_hdr, self.pdf_hdr, self.ai_perf_hdr, self.ai_status_hdr,
            self.rep_cfg_hdr, self.rep_prev_hdr, self.rep_hist_hdr, self.state_banner_title,
        ):
            lbl.setStyleSheet(hdr_qss)
        self.opt_value_lbl.setStyleSheet(f"color: {palette.text_primary}; font-size: 24px; font-weight: 700; background: transparent;")
        muted_qss = f"color: {palette.text_muted}; font-size: 12px; background: transparent;"
        for lbl in (self.opt_desc_lbl, self.undo_recovery_lbl, self.ai_perf_lbl, self.ai_status_lbl, self.report_preview_lbl, self.state_banner_sub):
            lbl.setStyleSheet(muted_qss)
        self._select_template(self._report_template, "Workspace summary")
        self._select_report_format(self._report_format)

    def update_data(
        self,
        summary: Dict[str, object],
        scope_name: str = "All watched folders",
        records: Optional[Sequence[MoveRecord]] = None,
        report_history: Optional[List[Dict[str, object]]] = None,
        ai_runtime_state: Optional[Dict[str, object]] = None,
    ) -> None:
        self._last_summary = summary
        if records is not None:
            self._records_snapshot = records
        if report_history is not None:
            self._report_history = report_history
        if ai_runtime_state is not None:
            self._ai_runtime_state = ai_runtime_state

        self.scope_lbl.setText(f"{scope_name} • {self.period_combo.currentText()}")
        inc_note = "Today may be incomplete" if summary.get("period_incomplete_today") else "Completed window"
        self.comparison_lbl.setText(f"Compared with previous period • {inc_note}")

        files_org = int(summary.get("files_organized", summary.get("total_sorted", 0)))  # type: ignore[arg-type]
        data_moved = int(summary.get("data_moved_bytes", 0))  # type: ignore[arg-type]
        total_restored = int(summary.get("total_restored", 0))  # type: ignore[arg-type]
        avg_conf = float(summary.get("avg_confidence", 0.0))  # type: ignore[arg-type]
        auto_cnt = int(summary.get("automatic_count", 0))  # type: ignore[arg-type]
        man_cnt = int(summary.get("manual_count", 0))  # type: ignore[arg-type]
        fail_cnt = int(summary.get("failed_count", 0))  # type: ignore[arg-type]
        auto_rate = summary.get("automation_rate")
        succ_rate = summary.get("success_rate")
        prev = dict(summary.get("prev_period", {}))  # type: ignore[arg-type]

        by_cat: List[Tuple[str, int, int]] = summary.get("by_category", [])  # type: ignore[assignment]
        daily_stacked = summary.get("daily_stacked") or summary.get("daily_series", [])

        # UI state banner routing
        has_any = bool(summary.get("has_any_history", files_org > 0))
        if not has_any and files_org == 0:
            self.set_ui_state("first_time", "Your analytics start here", "Organize your first files to build activity, storage, and AI metrics.", "Organize files", self._on_organize_now)
        elif files_org == 0 and fail_cnt == 0:
            self.set_ui_state("no_activity", "No activity in selected filters", "Adjust your date range, folder, or mode filter.", "All time", lambda: (self.period_combo.setCurrentIndex(6), self.filters_changed.emit()))
        else:
            self.set_ui_state("data_available", "", "")

        # Overview KPIs (keeps compatibility with StatTile structure)
        prev_files = int(prev.get("files_organized", 0) or 0)
        if prev_files > 0:
            dp = ((files_org - prev_files) / float(prev_files)) * 100.0
            delta_txt = f"▲ {abs(dp):.1f}%" if dp >= 0 else f"▼ {abs(dp):.1f}%"
            delta_tone = "up" if dp >= 0 else "down"
        elif files_org > 0:
            delta_txt = f"▲ {files_org}"
            delta_tone = "up"
        else:
            delta_txt = "N/A"
            delta_tone = "neutral"
        self.kpi_total.set_data(files_org, f"{total_restored} restored • {int(summary.get('unique_files_organized', files_org))} unique", delta_text=delta_txt, delta_tone=delta_tone)

        self.kpi_size.count_lbl.setText(format_bytes(data_moved))
        self.kpi_size.sub_lbl.setText(f"{len(by_cat)} active categories")
        self.kpi_size.set_doc_count(len(by_cat))
        self.kpi_size.set_trend(f"{len(by_cat)} types", "neutral")

        if by_cat:
            top_name, top_cnt, top_b = by_cat[0]
            share = int(round((top_cnt / float(files_org or 1)) * 100))
            self.kpi_top.count_lbl.setText(top_name)
            self.kpi_top.sub_lbl.setText(f"{top_cnt} file(s) • {format_bytes(top_b)}")
            self.kpi_top.set_trend(f"{share}%", "up")
            self.kpi_top.set_doc_count(top_cnt)
        else:
            self.kpi_top.count_lbl.setText("—")
            self.kpi_top.sub_lbl.setText("No files yet")
            self.kpi_top.set_trend("N/A", "neutral")
            self.kpi_top.set_doc_count(0)

        conf_pct = int(round(avg_conf * 100)) if files_org else 0
        self.kpi_conf.set_data(conf_pct, "estimated confidence (not accuracy)", delta_text=f"▲ {conf_pct}%" if conf_pct else "N/A", delta_tone="up" if conf_pct >= 75 else "neutral")
        self.ov_rates_lbl.setText(
            f"Automation rate: {format_pct(auto_rate)} ({auto_cnt} auto / {man_cnt} manual)  •  Success rate: {format_pct(succ_rate)} ({files_org} of {files_org + fail_cnt} attempts)"  # type: ignore[arg-type]
        )

        self.activity_chart.set_series(daily_stacked)  # type: ignore[arg-type]
        self.ov_method_donut.set_data(
            [
                ("Automatic", float(auto_cnt), str(auto_cnt), _COLOR_BLUE),
                ("Manual / assisted", float(man_cnt), str(man_cnt), _COLOR_PURPLE),
            ],
            format_pct(auto_rate),  # type: ignore[arg-type]
            "Automated",
        )
        self._render_category_bars()
        self.heatmap_widget.set_days(list(summary.get("heatmap_98d", [])))  # type: ignore[arg-type]
        self._render_insights(list(summary.get("smart_insights", [])))  # type: ignore[arg-type]

        # Storage & Files tab
        self._render_storage_tab()

        # Automation tab
        self.kpi_auto_cnt.set_data(auto_cnt, f"{format_pct(auto_rate)} of events", delta_text=format_pct(auto_rate), delta_tone="up" if (auto_rate or 0) >= 50 else "neutral")  # type: ignore[arg-type]
        self.kpi_manual_cnt.set_data(man_cnt, "user-triggered or reviewed", delta_text=str(man_cnt), delta_tone="neutral")
        succ_disp = int(round(float(succ_rate))) if succ_rate is not None else 0
        self.kpi_success_rate.set_data(succ_disp, f"{files_org} of {files_org + fail_cnt} attempts", delta_text=format_pct(succ_rate), delta_tone="up" if (succ_rate or 0) >= 90 else "neutral")  # type: ignore[arg-type]
        self.kpi_failed_cnt.set_data(fail_cnt, "terminal failures", delta_text="0" if fail_cnt == 0 else f"! {fail_cnt}", delta_tone="up" if fail_cnt == 0 else "down")
        self.auto_activity_chart.set_series(daily_stacked)  # type: ignore[arg-type]
        self.reliability_donut.set_data(
            [
                ("Successful", float(files_org), str(files_org), _COLOR_GREEN),
                ("Failed", float(fail_cnt), str(fail_cnt), _COLOR_RED),
            ],
            format_pct(succ_rate),  # type: ignore[arg-type]
            "Success",
        )
        self.rule_bars.set_items([
            (str(rn), int(m), f"{m} matches • {c} corr", _COLOR_BLUE)
            for rn, m, c, _ts in list(summary.get("rule_performance", []))[:6]  # type: ignore[arg-type]
        ])
        self.fail_bars.set_items([
            (_FRIENDLY_ERRORS.get(str(ec), str(ec)), int(c), str(c), _COLOR_RED)
            for ec, c in list(summary.get("failure_reasons", []))[:6]  # type: ignore[arg-type]
        ])
        undo = dict(summary.get("undo_stats", {}))
        self.undo_recovery_lbl.setText(
            f"Recovery & Undo: {int(undo.get('undo_batches', 0))} batch(es) • {int(undo.get('files_restored', 0))} restored "
            f"({int(undo.get('alt_restores', 0))} renamed/alt, {int(undo.get('failures', 0))} issues) • Success: {format_pct(undo.get('restoration_success_rate'))}"  # type: ignore[arg-type]
        )

        # Classification & AI tab
        ai = dict(summary.get("ai_stats", {}))
        ocr = dict(summary.get("ocr_stats", {}))
        self.kpi_classified.set_data(files_org, "one primary method per event", delta_text=str(files_org), delta_tone="neutral")
        self.kpi_ai_assisted.set_data(int(ai.get("assisted_events", 0)), f"{int(ai.get('primary_ai_events', 0))} primary AI", delta_text=str(int(ai.get("assisted_events", 0))), delta_tone="neutral")
        self.kpi_ocr_files.set_data(int(ocr.get("successes", 0)), f"{int(ocr.get('failures', 0))} OCR failures", delta_text=str(int(ocr.get("uses", 0))), delta_tone="neutral")
        acc_rate = ai.get("acceptance_rate")
        acc_num = int(round(float(acc_rate))) if acc_rate is not None else 0
        self.kpi_ai_accept.set_data(
            acc_num,
            f"{int(ai.get('accepted_unchanged', 0))} of {int(ai.get('decided_count', 0))} reviewed",
            delta_text=format_pct(acc_rate),  # type: ignore[arg-type]
            delta_tone="up" if (acc_rate or 0) >= 80 else "neutral",
        )
        self.method_bars.set_items([
            (_FRIENDLY_METHODS.get(str(m), str(m)), int(c), f"{c} • {format_bytes(int(b))}", _COLOR_BLUE)
            for m, c, b in list(summary.get("method_details", []))[:6]  # type: ignore[arg-type]
        ])
        pdf_cols = [_COLOR_BLUE, _COLOR_TEAL, _COLOR_PURPLE, _COLOR_AMBER, _COLOR_RED]
        pdf_rows = list(summary.get("by_pdf_subcategory", []))  # type: ignore[arg-type]
        self.pdf_donut.set_data(
            [(str(sub), float(c), str(c), pdf_cols[i % len(pdf_cols)]) for i, (sub, c, _b) in enumerate(pdf_rows[:5])],
            str(sum(int(c) for _, c, _ in pdf_rows)),
            "PDF topics",
        )
        self.ai_perf_lbl.setText(
            f"User acceptance: {format_pct(acc_rate)} ({int(ai.get('accepted_unchanged', 0))} accepted, "  # type: ignore[arg-type]
            f"{int(ai.get('corrected', 0))} corrected, {int(ai.get('rejected', 0))} rejected, "
            f"{int(ai.get('pending_review', 0))} pending excluded)\n"
            f"Estimated avg confidence: {conf_pct}% (separate from verified accuracy)  •  Fallback events: {int(ai.get('fallback_events', 0))}"
        )
        ol_state = "Enabled" if self._ai_runtime_state.get("ollama_enabled") else "Disabled in Settings"
        ol_model = str(self._ai_runtime_state.get("ollama_model", "llama3.2"))
        ocr_state = "Available" if self._ai_runtime_state.get("ocr_available", True) else "Setup Required"
        self.ai_status_lbl.setText(
            f"Local AI (Ollama): {ol_state} ({ol_model})\nOCR Engine: {ocr_state}\n"
            "All analysis remains 100% offline on this device."
        )

        self._refresh_report_preview()
        self._render_report_history()

    def _render_category_bars(self) -> None:
        by_cat: List[Tuple[str, int, int]] = self._last_summary.get("by_category", [])  # type: ignore[assignment]
        items = [
            (
                cat,
                bsum if self._cat_toggle_mode == "size" else cnt,
                f"{format_bytes(bsum)} • {cnt}" if self._cat_toggle_mode == "size" else f"{cnt} • {format_bytes(bsum)}",
                category_color(cat, self.palette.name),
            )
            for cat, cnt, bsum in by_cat[:7]
        ]
        self.cat_bars.set_items(items)

    def _render_insights(self, insights: List[Dict[str, str]]) -> None:
        self._clear_vbox(self.insights_layout)
        if not insights:
            lbl = QLabel("No standout anomalies detected in this period.")
            lbl.setStyleSheet(f"color: {self.palette.text_muted}; font-size: 12px;")
            self.insights_layout.addWidget(lbl)
            return
        for ins in insights[:4]:
            btn = QPushButton(f"• {ins.get('title', '')} — {ins.get('detail', '')}")
            btn.setObjectName("TextBtn")
            btn.setStyleSheet("padding: 3px 4px; font-size: 12px; text-align: left;")
            btn.setCursor(Qt.CursorShape.PointingHandCursor)
            act = ins.get("action", "")
            if act == "storage":
                btn.clicked.connect(lambda: self.set_active_tab(1))
            elif act == "duplicates" and self._on_open_duplicates:
                btn.clicked.connect(self._on_open_duplicates)
            elif act in ("history_issues", "history_restored"):
                btn.clicked.connect(lambda _c=False, a=act: self.drill_requested.emit(a, ""))
            self.insights_layout.addWidget(btn)

    def _render_storage_tab(self) -> None:
        inv = dict(self._last_summary.get("inventory", {}))
        managed = int(inv.get("managed_files", 0))
        footprint = int(inv.get("storage_footprint_bytes", 0))
        dups = int(inv.get("duplicate_redundant", 0))
        dup_groups = int(inv.get("duplicate_groups", 0))
        reclaim = int(inv.get("duplicate_reclaim_bytes", 0))
        self.storage_verified_lbl.setText(f"Last verified: {inv.get('last_verified_at', 'Just now')}")

        self.kpi_managed.set_data(managed, "distinct live files", delta_text=str(len(inv.get("by_category", []))) + " cats", delta_tone="neutral")
        self.kpi_footprint.count_lbl.setText(format_bytes(footprint))
        self.kpi_footprint.sub_lbl.setText("verified current inventory")
        self.kpi_footprint.set_trend("Live", "neutral")
        self.kpi_dups.set_data(dups, f"across {dup_groups} groups (excludes kept copy)", delta_text=str(dup_groups) + " grp", delta_tone="neutral")
        self.kpi_cleanup.count_lbl.setText(format_bytes(reclaim))
        self.kpi_cleanup.sub_lbl.setText("review before removing")
        self.kpi_cleanup.set_trend("Reclaim" if reclaim > 0 else "Clean", "up" if reclaim == 0 else "down")
        self.opt_value_lbl.setText(format_bytes(reclaim))

        cats = inv.get("by_category", []) if self._storage_mode == "inventory" else self._last_summary.get("by_category", [])
        use_size = self._storage_metric == "size"
        slices = [
            (
                str(c),
                float(bsum if use_size else cnt),
                format_bytes(int(bsum)) if use_size else str(cnt),
                category_color(str(c), self.palette.name),
            )
            for c, cnt, bsum in cats  # type: ignore[misc]
        ]
        center_lbl = format_bytes(footprint) if self._storage_mode == "inventory" else format_bytes(int(self._last_summary.get("data_moved_bytes", 0)))  # type: ignore[arg-type]
        self.storage_donut.set_data(slices, center_lbl, "Inventory" if self._storage_mode == "inventory" else "Data moved")
        self.treemap.set_items([
            (str(c), int(bsum), f"{cnt} file(s)", category_color(str(c), self.palette.name))
            for c, cnt, bsum in cats  # type: ignore[misc]
        ])
        self.size_bars.set_items([
            (str(lbl), int(cnt), f"{cnt} • {format_bytes(int(bsum))}", _COLOR_BLUE)
            for lbl, cnt, bsum in inv.get("size_buckets", [])
        ])
        self.folder_bars.set_items([
            (Path(str(r)).name or str(r) or "Downloads", int(b), f"{format_bytes(int(b))} • {c}", _COLOR_TEAL)
            for r, c, b in inv.get("by_folder", [])
        ])

        self._clear_vbox(self.large_rows_layout)
        largest: List[Tuple[str, str, int, str]] = self._last_summary.get("largest_files", [])  # type: ignore[assignment]
        if not largest:
            lbl = QLabel("No managed files recorded yet.")
            lbl.setStyleSheet(f"color: {self.palette.text_muted}; font-size: 12px;")
            self.large_rows_layout.addWidget(lbl)
        else:
            for fname, cat_txt, fsize, dest_path_str in largest[:7]:
                row_w = QWidget()
                rl = QHBoxLayout(row_w)
                rl.setContentsMargins(0, 1, 0, 1)
                name_btn = QPushButton(fname)
                name_btn.setObjectName("TextBtn")
                name_btn.setStyleSheet("padding: 2px 4px; font-size: 12px; text-align: left;")
                name_btn.setCursor(Qt.CursorShape.PointingHandCursor)
                p = Path(dest_path_str)
                name_btn.clicked.connect(lambda _c=False, path=p: self._on_reveal(path))
                rl.addWidget(name_btn, stretch=1)
                ml = QLabel(f"{cat_txt} • {format_bytes(fsize)}")
                ml.setStyleSheet(f"color: {self.palette.text_muted}; font-size: 11.5px;")
                rl.addWidget(ml)
                self.large_rows_layout.addWidget(row_w)

    def _render_report_history(self) -> None:
        self._clear_vbox(self.report_history_layout)
        if not self._report_history:
            lbl = QLabel("No reports generated yet.")
            lbl.setStyleSheet(f"color: {self.palette.text_muted}; font-size: 12px;")
            self.report_history_layout.addWidget(lbl)
            return
        for rep in self._report_history[:8]:
            row = QWidget()
            rl = QHBoxLayout(row)
            rl.setContentsMargins(0, 2, 0, 2)
            rl.setSpacing(8)
            exists = bool(rep.get("exists", True))
            out_p = Path(str(rep.get("output_path", "")))
            title_lbl = QLabel(f"{rep.get('title', 'Report')} ({str(rep.get('fmt', '')).upper()})")
            title_lbl.setStyleSheet(f"color: {self.palette.text_primary}; font-size: 12px; font-weight: 600;")
            rl.addWidget(title_lbl, stretch=1)
            if exists:
                loc_btn = QPushButton("Show folder")
                loc_btn.setObjectName("TextBtn")
                loc_btn.clicked.connect(lambda _c=False, p=out_p: self._on_reveal(p))
                rl.addWidget(loc_btn)
            else:
                miss_lbl = QLabel("File Unavailable")
                miss_lbl.setStyleSheet(f"color: {_COLOR_RED}; font-size: 11.5px;")
                rl.addWidget(miss_lbl)
            if self._on_remove_report is not None:
                rm_btn = QPushButton("Remove entry")
                rm_btn.setObjectName("TextBtn")
                rid = int(rep.get("id", 0))
                rm_btn.clicked.connect(lambda _c=False, i=rid: self._on_remove_report(i))
                rl.addWidget(rm_btn)
            self.report_history_layout.addWidget(row)

    @staticmethod
    def _clear_vbox(layout: QVBoxLayout) -> None:
        while layout.count():
            item = layout.takeAt(0)
            w = item.widget()
            if w is not None:
                w.hide()
                w.setParent(None)
                w.deleteLater()

    def _export_report(self) -> None:
        cfg = self.current_report_config()
        ext_map = {
            "pdf": ("DropSort_Analytics_Report.pdf", "PDF Summary Report (*.pdf)"),
            "xlsx": ("DropSort_Analytics_Report.xlsx", "Excel Workbook (*.xlsx)"),
            "csv": ("DropSort_Analytics_Report.csv", "CSV Data Export (*.csv)"),
        }
        def_name, filt = ext_map.get(cfg.fmt, ext_map["pdf"])
        file_path, _sel = QFileDialog.getSaveFileName(
            self,
            "Export DropSort Analytics Report",
            str(Path.home() / def_name),
            filt,
        )
        if not file_path:
            return
        target = Path(file_path)
        self.set_ui_state("exporting", "Generating report", f"Writing {target.name}…")
        try:
            generate_report(target, self._last_summary, cfg, records=self._records_snapshot)
            if self._on_record_report is not None:
                self._on_record_report(cfg, target)
            self.set_ui_state("export_done", "Your report is ready", target.name, "Show folder", lambda p=target: self._on_reveal(p))
            if self._on_export_notice:
                self._on_export_notice(f"Exported analytics report to {target.name}")
        except OSError as exc:
            self.set_ui_state("error", "Report export failed", str(exc))
