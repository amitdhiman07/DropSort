"""Editorial Apple-inspired custom widgets: Animated Counters, Switches, Rows, Timeline."""

from __future__ import annotations

from datetime import datetime, timezone
from pathlib import Path
import sys
from typing import Any, Callable, Dict, List, Optional, Tuple

from PySide6.QtCore import (
    QEasingCurve,
    QEvent,
    QObject,
    QPoint,
    QPropertyAnimation,
    QRect,
    QRectF,
    QSize,
    Qt,
    QTimer,
    QVariantAnimation,
    Signal,
)
from PySide6.QtGui import (
    QColor,
    QCursor,
    QFont,
    QFontMetrics,
    QIcon,
    QLinearGradient,
    QMouseEvent,
    QPainter,
    QPainterPath,
    QPalette,
    QPen,
)
from PySide6.QtWidgets import (
    QApplication,
    QFrame,
    QGraphicsDropShadowEffect,
    QHBoxLayout,
    QLayout,
    QLayoutItem,
    QLabel,
    QLineEdit,
    QListWidget,
    QListWidgetItem,
    QProgressBar,
    QPushButton,
    QSizePolicy,
    QToolButton,
    QVBoxLayout,
    QWidget,
)

from dropsort.organizer import MovePlan
from dropsort.storage import MoveRecord
from dropsort.ui.icons import render_svg_icon, render_svg_pixmap
from dropsort.ui.theme import Palette, category_color


def format_bytes(size: int) -> str:
    if size < 1024:
        return f"{size} B"
    val = float(size)
    for unit in ("KB", "MB", "GB", "TB"):
        val /= 1024.0
        if val < 1024.0 or unit == "TB":
            return f"{val:.1f} {unit}"
    return f"{size} B"


def format_relative_time(iso_str: str) -> str:
    try:
        dt = datetime.fromisoformat(iso_str)
        if dt.tzinfo is None:
            dt = dt.replace(tzinfo=timezone.utc)
        secs = max(0, int((datetime.now(timezone.utc) - dt).total_seconds()))
        if secs < 45:
            return "Just now"
        if secs < 3600:
            return f"{secs // 60}m ago"
        if secs < 86400:
            return f"{secs // 3600}h ago"
        if secs < 7 * 86400:
            return f"{secs // 86400}d ago"
        return dt.astimezone().strftime("%b %d")
    except Exception:
        return ""


def format_day_group(iso_str: str) -> str:
    try:
        dt = datetime.fromisoformat(iso_str)
        if dt.tzinfo is None:
            dt = dt.replace(tzinfo=timezone.utc)
        local_dt = dt.astimezone()
        today = datetime.now().astimezone().date()
        delta = (today - local_dt.date()).days
        if delta == 0:
            return "Today"
        if delta == 1:
            return "Yesterday"
        return local_dt.strftime("%b %d, %Y")
    except Exception:
        return "Earlier"


def format_clock_time(iso_str: str) -> str:
    try:
        dt = datetime.fromisoformat(iso_str)
        if dt.tzinfo is None:
            dt = dt.replace(tzinfo=timezone.utc)
        return dt.astimezone().strftime("%I:%M %p").lstrip("0")
    except Exception:
        return ""


class AnimatedCounterLabel(QLabel):
    """Smoothly animates integer transitions on summary metric tiles."""

    def __init__(self, initial: int = 0) -> None:
        super().__init__(str(initial))
        self._value = initial
        self._anim = QVariantAnimation(self)
        self._anim.setDuration(320)
        self._anim.setEasingCurve(QEasingCurve.Type.OutCubic)
        self._anim.valueChanged.connect(lambda v: self.setText(str(int(v))))

    def set_count(self, target: int) -> None:
        if target == self._value:
            self.setText(str(target))
            return
        self._anim.stop()
        self._anim.setStartValue(self._value)
        self._anim.setEndValue(target)
        self._value = target
        self._anim.start()


class MiniSpinner(QWidget):
    """Compact 18px rotating Cobalt arc spinner for live activity strips."""

    def __init__(self, color: str = "#1680FB") -> None:
        super().__init__()
        self._color = color
        self._angle = 0.0
        self.setFixedSize(18, 18)
        self._anim = QVariantAnimation(self)
        self._anim.setStartValue(0.0)
        self._anim.setEndValue(360.0)
        self._anim.setDuration(850)
        self._anim.setLoopCount(-1)
        self._anim.valueChanged.connect(self._tick)

    def _tick(self, v) -> None:
        self._angle = float(v)
        self.update()

    def start(self) -> None:
        if self._anim.state() != QVariantAnimation.State.Running:
            self._anim.start()

    def stop(self) -> None:
        self._anim.stop()

    def hideEvent(self, event) -> None:  # noqa: N802
        self._anim.stop()
        super().hideEvent(event)

    def paintEvent(self, event) -> None:  # noqa: N802
        p = QPainter(self)
        p.setRenderHint(QPainter.RenderHint.Antialiasing)
        rect = QRectF(2.5, 2.5, 13, 13)
        p.setPen(QPen(QColor(22, 128, 251, 45), 2.2))
        p.drawEllipse(rect)
        p.setPen(QPen(QColor(self._color), 2.4, Qt.PenStyle.SolidLine, Qt.PenCapStyle.RoundCap))
        p.drawArc(rect, int(-self._angle * 16), int(110 * 16))
        p.end()


class MaterialSwitch(QWidget):
    """Smooth animated pill toggle switch."""

    toggled = Signal(bool)

    def __init__(self, checked: bool = False, palette: Optional[Palette] = None) -> None:
        super().__init__()
        self._checked = checked
        self._palette = palette
        self._pos = 1.0 if checked else 0.0
        self._anim = QVariantAnimation(self)
        self._anim.setDuration(140)
        self._anim.setEasingCurve(QEasingCurve.Type.OutCubic)
        self._anim.valueChanged.connect(self._on_anim_step)
        self.setFixedSize(46, 26)
        self.setCursor(Qt.CursorShape.PointingHandCursor)

    def _on_anim_step(self, val) -> None:
        self._pos = float(val)
        self.update()

    def set_palette(self, palette: Palette) -> None:
        self._palette = palette
        self.update()

    def isChecked(self) -> bool:
        return self._checked

    def setChecked(self, checked: bool) -> None:
        if self._checked != checked:
            self._checked = checked
            self._anim.stop()
            self._anim.setStartValue(self._pos)
            self._anim.setEndValue(1.0 if checked else 0.0)
            self._anim.start()

    def mouseReleaseEvent(self, event: QMouseEvent) -> None:
        if event.button() == Qt.MouseButton.LeftButton:
            self.setChecked(not self._checked)
            self.toggled.emit(self._checked)
        super().mouseReleaseEvent(event)

    def paintEvent(self, event) -> None:  # noqa: N802
        if not self._palette:
            return
        p = QPainter(self)
        p.setRenderHint(QPainter.RenderHint.Antialiasing)

        w, h = self.width(), self.height()
        track_rect = QRectF(1, 1, w - 2, h - 2)
        radius = (h - 2) / 2.0

        off_bg = QColor(self._palette.switch_off_bg)
        on_bg = QColor(self._palette.accent or "#007AFF")
        t = self._pos
        blended = QColor(
            int(off_bg.red() + (on_bg.red() - off_bg.red()) * t),
            int(off_bg.green() + (on_bg.green() - off_bg.green()) * t),
            int(off_bg.blue() + (on_bg.blue() - off_bg.blue()) * t),
        )
        p.setBrush(blended)
        if t < 0.2:
            p.setPen(QColor(self._palette.switch_off_border))
        else:
            p.setPen(Qt.PenStyle.NoPen)
        p.drawRoundedRect(track_rect, radius, radius)

        knob_d = 14.0 + (4.0 * t)
        min_x = 6.0
        max_x = w - knob_d - 4.0
        knob_x = min_x + (max_x - min_x) * t
        knob_y = (h - knob_d) / 2.0
        knob_col = QColor("#FFFFFF") if t > 0.5 else QColor(self._palette.switch_off_border)
        p.setBrush(knob_col)
        p.setPen(Qt.PenStyle.NoPen)
        p.drawEllipse(QRectF(knob_x, knob_y, knob_d, knob_d))
        p.end()


class StatusBadge(QFrame):
    """Minimal status pill."""

    def __init__(self, palette: Palette) -> None:
        super().__init__()
        self.setFixedHeight(32)
        layout = QHBoxLayout(self)
        layout.setContentsMargins(11, 0, 13, 0)
        layout.setSpacing(7)

        self._dot = QLabel()
        self._dot.setFixedSize(8, 8)
        self._text = QLabel("Live")
        layout.addWidget(self._dot)
        layout.addWidget(self._text)
        self.set_watching(True, palette)

    def set_watching(self, active: bool, palette: Palette, snooze_note: str = "") -> None:
        color = palette.success if active else palette.warning
        bg = palette.success_bg if active else palette.warning_bg
        if active:
            label = "Auto-sort live"
        elif snooze_note:
            label = f"Paused • {snooze_note}"
        else:
            label = "Paused"
        self.setStyleSheet(f"QFrame {{ background-color: {bg}; border-radius: 16px; border: none; }}")
        self._dot.setStyleSheet(f"background-color: {color}; border-radius: 4px;")
        self._text.setStyleSheet(f"color: {color}; font-size: 12px; font-weight: 600; background: transparent;")
        self._text.setText(label)


def sync_lineedit_clear_icon(line_edit: QLineEdit, palette: Palette) -> None:
    """Theme internal QLineEdit clear buttons cleanly so '×' stays crisp in light & dark mode."""
    btn = line_edit.findChild(QToolButton)
    if btn is not None:
        btn.setIcon(render_svg_icon("close", color=palette.text_secondary, size=13))


class GoogleSearchBar(QFrame):
    """Clean pill-shaped search input."""

    textChanged = Signal(str)

    def __init__(self, palette: Palette, placeholder: str) -> None:
        super().__init__()
        self.setObjectName("SearchBar")
        self.setFixedHeight(40)

        layout = QHBoxLayout(self)
        layout.setContentsMargins(14, 0, 10, 0)
        layout.setSpacing(8)

        self._icon = QLabel()
        self._icon.setFixedSize(18, 18)
        layout.addWidget(self._icon)

        self.input = QLineEdit()
        self.input.setObjectName("SearchInput")
        self.input.setPlaceholderText(placeholder)
        self.input.setClearButtonEnabled(True)
        self.input.textChanged.connect(self.textChanged.emit)
        layout.addWidget(self.input, stretch=1)

        self.apply_palette(palette)

    def apply_palette(self, palette: Palette) -> None:
        self._icon.setPixmap(render_svg_pixmap("search", color=palette.text_muted, size=17))
        sync_lineedit_clear_icon(self.input, palette)

    def text(self) -> str:
        return self.input.text()


class ProgressStrip(QFrame):
    """Animated inline progress bar + mini spinner with smooth open/close height & value transitions."""

    def __init__(self, palette: Palette) -> None:
        super().__init__()
        self.setObjectName("ProgressStrip")
        self._palette = palette
        self.setMaximumHeight(0)

        layout = QVBoxLayout(self)
        layout.setContentsMargins(14, 10, 14, 10)
        layout.setSpacing(6)

        top = QHBoxLayout()
        top.setSpacing(8)
        self.spinner = MiniSpinner("#1680FB")
        top.addWidget(self.spinner)
        self._label = QLabel("Working...")
        self._pct = QLabel("")
        top.addWidget(self._label, stretch=1)
        top.addWidget(self._pct)
        layout.addLayout(top)

        self.bar = QProgressBar()
        self.bar.setTextVisible(False)
        self.bar.setFixedHeight(5)
        layout.addWidget(self.bar)

        self._height_anim = QPropertyAnimation(self, b"maximumHeight", self)
        self._height_anim.setDuration(180)
        self._height_anim.setEasingCurve(QEasingCurve.Type.OutCubic)
        self._height_anim.finished.connect(self._on_collapsed)
        self._status_cb = None

        self._val_anim = QPropertyAnimation(self.bar, b"value", self)
        self._val_anim.setDuration(150)
        self._val_anim.setEasingCurve(QEasingCurve.Type.OutCubic)

        self.apply_palette(palette)
        self.hide()

    def apply_palette(self, palette: Palette) -> None:
        self._palette = palette
        self._label.setStyleSheet(
            f"color: {palette.text_primary}; font-size: 12.5px; font-weight: 500; background: transparent;"
        )
        self._pct.setStyleSheet(
            f"color: {palette.text_muted}; font-size: 12px; font-weight: 600; background: transparent;"
        )

    def set_status_callback(self, callback) -> None:
        """Notify the window status bar while a scan, sort, or restore is running."""
        self._status_cb = callback

    def _notify_status(self, text: str = "") -> None:
        if self._status_cb is not None:
            self._status_cb(text)

    def update_progress(self, action_label: str, current: int, total: int, filename: str) -> None:
        step = filename or action_label
        self._notify_status(step)
        if self.isHidden() or self.maximumHeight() == 0:
            self.show()
            self._height_anim.stop()
            self._height_anim.setStartValue(self.maximumHeight())
            self._height_anim.setEndValue(64)
            self._height_anim.start()
        self.spinner.start()
        if total <= 0:
            self._val_anim.stop()
            self.bar.setRange(0, 0)
            self._label.setText(action_label)
            self._pct.setText("")
        else:
            if self.bar.maximum() != total:
                self.bar.setRange(0, total)
            self._val_anim.stop()
            self._val_anim.setStartValue(self.bar.value())
            self._val_anim.setEndValue(current)
            self._val_anim.start()
            pct = int((current / total) * 100)
            short_name = filename if len(filename) <= 38 else f"{filename[:35]}…"
            self._label.setText(f"{action_label}: {short_name}")
            self._pct.setText(f"{current}/{total} ({pct}%)")

    def finish(self) -> None:
        self._notify_status("")
        self.spinner.stop()
        self._height_anim.stop()
        self._height_anim.setStartValue(self.maximumHeight() or 64)
        self._height_anim.setEndValue(0)
        self._height_anim.start()
        self.hide()

    def _on_collapsed(self) -> None:
        if self.maximumHeight() == 0:
            self.hide()


def lerp_color(c0: QColor, c1: QColor, t: float) -> QColor:
    """Linearly interpolate between two QColors at fraction ``t`` in [0, 1]."""
    clamped = max(0.0, min(1.0, float(t)))
    return QColor(
        int(c0.red() + (c1.red() - c0.red()) * clamped),
        int(c0.green() + (c1.green() - c0.green()) * clamped),
        int(c0.blue() + (c1.blue() - c0.blue()) * clamped),
        int(c0.alpha() + (c1.alpha() - c0.alpha()) * clamped),
    )


_FOLDER_STATUS_PALETTES = {
    "success": (
        ("#0A6C42", "#1FA96E", "#0B7D4D"),
        ("#0A5434", "#168757", "#09613B"),
    ),
    "error": (
        ("#B91C1C", "#F87171", "#DC2626"),
        ("#991B1B", "#EF4444", "#B91C1C"),
    ),
    "amber": (
        ("#B45309", "#FBBF24", "#D97706"),
        ("#92400E", "#D97706", "#B45309"),
    ),
    "info": (
        ("#1D4ED8", "#4F8CF8", "#2563EB"),
        ("#1A42B5", "#356FE0", "#1E4EC2"),
    ),
}


def folder_status_colors(tone: str, dark: bool = False) -> Tuple[QColor, QColor, QColor]:
    """Return (back, flap_top, flap_bot) glossy folder colors for notification tone."""
    norm = "error" if tone in ("error", "warning", "sad") else ("success" if tone in ("success", "happy") else ("amber" if tone in ("amber", "coffee", "update") else "info"))
    light_cols, dark_cols = _FOLDER_STATUS_PALETTES[norm]
    cols = dark_cols if dark else light_cols
    return QColor(cols[0]), QColor(cols[1]), QColor(cols[2])


def draw_glossy_folder_shell(
    p: QPainter,
    box: QRectF,
    *,
    back_col: QColor,
    flap_top_col: QColor,
    flap_bot_col: QColor,
    doc_count: int = 0,
    color_t: float = 1.0,
    hover_t: float = 0.0,
    dark: bool = False,
    tab_h: float = 13.0,
    pocket_gap: float = 19.0,
    radius: float = 14.0,
) -> float:
    """Paint a 3D glossy folder shell with tab, fanned docs, sheen, and return pocket_top Y."""
    left, top, right, bottom = box.left(), box.top(), box.right(), box.bottom()
    w = box.width()
    tab_w = min(98.0, w * 0.37)
    r = radius
    shoulder_top = top + tab_h
    pocket_top = shoulder_top + pocket_gap

    # Soft ambient drop shadow
    sh_alpha = int((14 + 16 * color_t + 10 * hover_t) if not dark else (22 + 20 * color_t + 10 * hover_t))
    p.setPen(Qt.PenStyle.NoPen)
    p.setBrush(QColor(0, 0, 0, sh_alpha))
    p.drawRoundedRect(QRectF(left + 2.0, shoulder_top + 5.0, w - 4.0, box.height() - tab_h), r, r)

    # 1. Folder back plate with smooth rounded tab
    back_path = QPainterPath()
    back_path.moveTo(left + r, top)
    back_path.lineTo(left + tab_w - 14.0, top)
    back_path.cubicTo(
        left + tab_w - 4.0,
        top,
        left + tab_w,
        shoulder_top,
        left + tab_w + 12.0,
        shoulder_top,
    )
    back_path.lineTo(right - r, shoulder_top)
    back_path.arcTo(QRectF(right - 2 * r, shoulder_top, 2 * r, 2 * r), 90.0, -90.0)
    back_path.lineTo(right, bottom - r)
    back_path.arcTo(QRectF(right - 2 * r, bottom - 2 * r, 2 * r, 2 * r), 0.0, -90.0)
    back_path.lineTo(left + r, bottom)
    back_path.arcTo(QRectF(left, bottom - 2 * r, 2 * r, 2 * r), 270.0, -90.0)
    back_path.lineTo(left, top + r)
    back_path.arcTo(QRectF(left, top, 2 * r, 2 * r), 180.0, -90.0)
    back_path.closeSubpath()

    p.setBrush(back_col)
    p.drawPath(back_path)

    # 2. Fanned document sheets inside folder based on doc_count
    doc_n = max(0, min(5, int(doc_count)))
    if doc_n > 0:
        p.save()
        inner_clip = QPainterPath()
        inner_clip.addRoundedRect(QRectF(left + 8.0, top + 2.0, w - 16.0, bottom - top - 4.0), 10.0, 10.0)
        p.setClipPath(inner_clip)

        lift = 4.5 * color_t + 3.5 * hover_t
        sheet_w = min(132.0, w * 0.56)
        sheet_h = 46.0
        cx_docs = left + w * 0.50

        for i in range(doc_n):
            frac = (i / max(1, doc_n - 1)) - 0.5 if doc_n > 1 else 0.0
            angle = frac * (13.0 + 3.0 * color_t + 2.5 * hover_t) - 3.0
            dx = frac * (24.0 + 6.0 * doc_n)
            dy = abs(frac) * 3.5 - lift - (doc_n - 1 - i) * 1.1

            p.save()
            p.translate(cx_docs + dx, pocket_top + 4.0 + dy)
            p.rotate(angle)
            doc_rect = QRectF(-sheet_w * 0.5, -20.0, sheet_w, sheet_h)
            sheet_col = QColor("#E5E7EB") if (dark and color_t < 0.3) else QColor("#FFFFFF")
            sheet_tint = sheet_col.darker(100 + (doc_n - 1 - i) * 3)
            p.setBrush(sheet_tint)
            p.setPen(QPen(QColor(15, 23, 42, 34), 0.9))
            p.drawRoundedRect(doc_rect, 8.0, 8.0)
            p.restore()
        p.restore()

    # 3. Glossy front pocket flap
    flap_rect = QRectF(left, pocket_top, w, bottom - pocket_top)
    flap_path = QPainterPath()
    flap_path.addRoundedRect(flap_rect, r, r)

    flap_grad = QLinearGradient(flap_rect.topLeft(), flap_rect.bottomRight())
    flap_grad.setColorAt(0.0, flap_top_col)
    flap_grad.setColorAt(1.0, flap_bot_col)
    p.setPen(Qt.PenStyle.NoPen)
    p.setBrush(flap_grad)
    p.drawPath(flap_path)

    # Diagonal specular gloss reflection across front flap
    p.save()
    p.setClipPath(flap_path)
    sheen = QPainterPath()
    sheen.moveTo(left + w * 0.25, bottom)
    sheen.lineTo(left + w * 0.68, pocket_top)
    sheen.lineTo(right, pocket_top)
    sheen.lineTo(right - w * 0.14, bottom)
    sheen.closeSubpath()
    p.setBrush(QColor(255, 255, 255, int(20 + 24 * color_t + 14 * hover_t)))
    p.drawPath(sheen)
    p.restore()

    # Crisp top edge rim
    rim_alpha = int((65 + 75 * color_t + 25 * hover_t) if not dark else (35 + 65 * color_t + 20 * hover_t))
    p.setPen(QPen(QColor(255, 255, 255, min(220, rim_alpha)), 1.1))
    p.setBrush(Qt.BrushStyle.NoBrush)
    p.drawPath(flap_path)
    return pocket_top


_KPI_FOLDER_THEMES = {
    "#0B7A4B": (
        ("#0A6C42", "#1FA96E", "#0B7D4D"),
        ("#0A5434", "#168757", "#09613B"),
    ),
    "#1680FB": (
        ("#1D4ED8", "#4F8CF8", "#2563EB"),
        ("#1A42B5", "#356FE0", "#1E4EC2"),
    ),
    "#7B61FF": (
        ("#5E4AE0", "#8B78FB", "#6551E8"),
        ("#4D3BBF", "#7260E0", "#5340CA"),
    ),
    "#F24E1E": (
        ("#C93E17", "#F37345", "#DC481D"),
        ("#A83414", "#D65C32", "#B83A18"),
    ),
}


class StatTile(QFrame):
    """3D glossy folder KPI metric card with icon badge, animated counter, and trend pill."""

    clicked = Signal()

    def __init__(
        self,
        title: str,
        accent_dot: str,
        palette: Palette,
        clickable: bool = False,
        icon_name: str = "",
        compact: bool = False,
    ) -> None:
        super().__init__()
        self._clickable = clickable
        self._compact = bool(compact)
        self._palette = palette
        self._accent = accent_dot
        self._icon_name = icon_name or self._infer_icon(title)
        self._delta_text = ""
        self._delta_tone = "neutral"
        self._doc_count = 2
        self._hover_t = 0.0
        self.setObjectName("StatTile")
        self.setFixedHeight(118 if self._compact else 156)
        self.setAttribute(Qt.WidgetAttribute.WA_Hover, True)
        if clickable:
            self.setCursor(Qt.CursorShape.PointingHandCursor)

        self._hover_anim = QVariantAnimation(self)
        self._hover_anim.setDuration(180)
        self._hover_anim.setEasingCurve(QEasingCurve.Type.OutCubic)
        self._hover_anim.valueChanged.connect(self._on_hover_tick)

        lay = QVBoxLayout(self)
        if self._compact:
            lay.setContentsMargins(16, 28, 16, 10)
            lay.setSpacing(3)
        else:
            lay.setContentsMargins(18, 38, 18, 14)
            lay.setSpacing(6)

        top = QHBoxLayout()
        top.setSpacing(8)
        self._icon_badge = QLabel()
        self._icon_badge.setFixedSize(26, 26)
        self._icon_badge.setAlignment(Qt.AlignmentFlag.AlignCenter)
        from dropsort.ui.responsive import ElidedLabel

        self._title = ElidedLabel(title)
        top.addWidget(self._icon_badge)
        top.addWidget(self._title, stretch=1)  # takes the free width, elides when tight
        if clickable:
            self._arrow_hint = QLabel("↗")
            self._arrow_hint.setStyleSheet(
                "color: rgba(255, 255, 255, 0.78); font-size: 13px; font-weight: 700; background: transparent;"
            )
            top.addWidget(self._arrow_hint)
        else:
            self._arrow_hint = None
        lay.addLayout(top)

        self.count_lbl = AnimatedCounterLabel(0)
        self.count_lbl.setMinimumWidth(0)
        self.count_lbl.setSizePolicy(QSizePolicy.Policy.Ignored, QSizePolicy.Policy.Preferred)
        lay.addWidget(self.count_lbl)

        bottom = QHBoxLayout()
        bottom.setSpacing(8)
        self.trend_pill = QLabel("")
        self.trend_pill.setObjectName("KpiTrendPill")
        self.trend_pill.setVisible(False)
        bottom.addWidget(self.trend_pill)

        from dropsort.ui.responsive import ElidedLabel

        self.sub_lbl = ElidedLabel("")
        bottom.addWidget(self.sub_lbl, stretch=1)
        lay.addLayout(bottom)

        self.apply_palette(palette)

    @staticmethod
    def _infer_icon(title: str) -> str:
        low = (title or "").lower()
        if "pending" in low or "preview" in low:
            return "preview"
        if "folder" in low:
            return "folder"
        if "storage" in low or "size" in low:
            return "analytics"
        if "category" in low:
            return "layers"
        if "confidence" in low or "rule" in low:
            return "rules"
        return "latest"

    def _on_hover_tick(self, val) -> None:
        self._hover_t = float(val)
        self.update()

    def set_doc_count(self, count: int) -> None:
        target = 0 if count <= 0 else min(5, int(count))
        if target != self._doc_count:
            self._doc_count = target
            self.update()

    def set_data(
        self,
        count: int,
        subtitle: str,
        delta_text: str = "",
        delta_tone: str = "neutral",
    ) -> None:
        self.count_lbl.set_count(count)
        self.sub_lbl.setText(subtitle)
        self.set_trend(delta_text, delta_tone)
        self.set_doc_count(count)

    def set_trend(self, delta_text: str = "", tone: str = "neutral") -> None:
        self._delta_text = (delta_text or "").strip()
        self._delta_tone = tone if tone in ("up", "down", "neutral") else "neutral"
        self.trend_pill.setText(self._delta_text)
        self.trend_pill.setVisible(bool(self._delta_text))
        self._style_trend_pill()

    def _style_trend_pill(self) -> None:
        dark = self._palette.name == "dark"
        if self._delta_tone == "up":
            bg = "#143324" if dark else "#DCFCE7"
            fg = "#4ADE80" if dark else "#15803D"
        elif self._delta_tone == "down":
            bg = "#3A181D" if dark else "#FEE2E2"
            fg = "#FB7185" if dark else "#DC2626"
        else:
            bg = "rgba(15, 23, 42, 0.34)" if dark else "rgba(255, 255, 255, 0.88)"
            fg = "#E2E8F0" if dark else "#1E293B"
        self.trend_pill.setStyleSheet(
            f"background-color: {bg}; color: {fg}; border-radius: 9px; "
            "padding: 2px 8px; font-size: 11px; font-weight: 700;"
        )

    def _folder_colors(self) -> Tuple[QColor, QColor, QColor]:
        dark = self._palette.name == "dark"
        key = (self._accent or "").upper()
        if key in _KPI_FOLDER_THEMES:
            light_s, dark_s = _KPI_FOLDER_THEMES[key]
            b, t, bot = dark_s if dark else light_s
            return QColor(b), QColor(t), QColor(bot)
        base = QColor(self._accent or "#3B82F6")
        return (
            base.darker(125 if dark else 110),
            base.lighter(115 if dark else 130),
            base.darker(135 if dark else 112),
        )

    def apply_palette(self, palette: Palette) -> None:
        self._palette = palette
        dark = palette.name == "dark"
        surface_marker = "#1C2029" if dark else "#FFFFFF"

        self.setStyleSheet(
            f"#StatTile {{ background: transparent; border: none; }} /* {surface_marker} */"
        )
        self._icon_badge.setStyleSheet(
            "background-color: rgba(255, 255, 255, 0.22); "
            "border: 1px solid rgba(255, 255, 255, 0.28); border-radius: 13px;"
        )
        self._icon_badge.setPixmap(render_svg_pixmap(self._icon_name, color="#FFFFFF", size=13))
        self._title.setStyleSheet(
            "color: rgba(255, 255, 255, 0.92); font-size: 12.5px; font-weight: 600; background: transparent;"
        )
        cnt_px = 20 if self._compact else 23
        self.count_lbl.setStyleSheet(
            f"color: #FFFFFF; font-size: {cnt_px}px; font-weight: 700; letter-spacing: -0.6px; background: transparent;"
        )
        self.sub_lbl.setStyleSheet(
            "color: rgba(255, 255, 255, 0.86); font-size: 11.5px; font-weight: 500; background: transparent;"
        )
        self._style_trend_pill()
        self.update()

    def enterEvent(self, event) -> None:  # noqa: N802
        self._hover_anim.stop()
        self._hover_anim.setStartValue(self._hover_t)
        self._hover_anim.setEndValue(1.0)
        self._hover_anim.start()
        super().enterEvent(event)

    def leaveEvent(self, event) -> None:  # noqa: N802
        self._hover_anim.stop()
        self._hover_anim.setStartValue(self._hover_t)
        self._hover_anim.setEndValue(0.0)
        self._hover_anim.start()
        super().leaveEvent(event)

    def paintEvent(self, event) -> None:  # noqa: N802
        p = QPainter(self)
        p.setRenderHint(QPainter.RenderHint.Antialiasing)
        back_col, top_col, bot_col = self._folder_colors()
        draw_glossy_folder_shell(
            p,
            QRectF(self.rect()).adjusted(2.0, 2.0, -2.0, -4.0),
            back_col=back_col,
            flap_top_col=top_col,
            flap_bot_col=bot_col,
            doc_count=self._doc_count,
            color_t=1.0,
            hover_t=self._hover_t,
            dark=self._palette.name == "dark",
            tab_h=10.0 if self._compact else 12.0,
            pocket_gap=14.0 if self._compact else 18.0,
            radius=15.0,
        )
        p.end()

    def mouseReleaseEvent(self, event: QMouseEvent) -> None:
        if self._clickable and event.button() == Qt.MouseButton.LeftButton:
            self.clicked.emit()
        super().mouseReleaseEvent(event)


class SidebarHoverPill(QLabel):
    """Floating Cobalt blue hover pill shown next to collapsed sidebar icons."""

    def __init__(self, palette: Palette, host: Optional[QWidget] = None) -> None:
        super().__init__(host)
        self._palette = palette
        self.setWindowFlags(
            Qt.WindowType.ToolTip
            | Qt.WindowType.FramelessWindowHint
            | Qt.WindowType.NoDropShadowWindowHint
        )
        self.setAttribute(Qt.WidgetAttribute.WA_TransparentForMouseEvents)
        self.setAttribute(Qt.WidgetAttribute.WA_ShowWithoutActivating)
        self.apply_palette(palette)
        self.hide()

    def apply_palette(self, palette: Palette) -> None:
        self._palette = palette
        bg = palette.accent
        border = palette.accent_hover
        radius = 8 if palette.os_style == "macos" else (4 if palette.os_style == "windows" else 9)
        self.setStyleSheet(
            f"QLabel {{ background-color: {bg}; color: {palette.accent_text_on}; border: 1px solid {border}; "
            f"border-radius: {radius}px; padding: 6px 14px; font-size: 12.5px; font-weight: 600; "
            f"font-family: {palette.font_family}; }}"
        )

    def show_for_widget(self, target: QWidget, text: str) -> None:
        clean = (text or "").strip()
        if not clean:
            self.hide()
            return
        self.setText(clean)
        self.adjustSize()
        top_left = target.mapToGlobal(QPoint(target.width() + 10, (target.height() - self.height()) // 2))
        self.move(top_left)
        self.show()
        self.raise_()


class RichTooltipBubble(QWidget):
    """Editorial Light/Dark speech-bubble tooltip with rounded corners and directional pointer."""

    _SHADOW_PAD = 10
    _TAIL_H = 9
    _TAIL_HALF_W = 7
    _RADIUS = 20

    def __init__(self, palette: Palette, host: Optional[QWidget] = None) -> None:
        super().__init__(host)
        self._palette = palette
        self._tail_side = "bottom"  # "bottom" (bubble above target) or "top" (bubble below target)
        self._tail_x = 46
        self._mac_configured = False

        self.setWindowFlags(
            Qt.WindowType.ToolTip
            | Qt.WindowType.FramelessWindowHint
            | Qt.WindowType.NoDropShadowWindowHint
        )
        self.setAttribute(Qt.WidgetAttribute.WA_TranslucentBackground, True)
        self.setAttribute(Qt.WidgetAttribute.WA_TransparentForMouseEvents, True)
        self.setAttribute(Qt.WidgetAttribute.WA_ShowWithoutActivating, True)

        self._lay = QVBoxLayout(self)
        self._lay.setSpacing(5)
        self.setMaximumWidth(316)

        self.title_lbl = QLabel("Tooltip")
        self.title_lbl.setWordWrap(True)
        self.title_lbl.setMaximumWidth(264)
        self._lay.addWidget(self.title_lbl)

        self.body_lbl = QLabel("")
        self.body_lbl.setWordWrap(True)
        self.body_lbl.setMaximumWidth(264)
        self._lay.addWidget(self.body_lbl)

        self._sync_margins()
        self.apply_palette(palette)
        self.hide()

    def _sync_margins(self) -> None:
        top_tail = self._TAIL_H if self._tail_side == "top" else 0
        bot_tail = self._TAIL_H if self._tail_side == "bottom" else 0
        self._lay.setContentsMargins(
            self._SHADOW_PAD + 18,
            self._SHADOW_PAD + 14 + top_tail,
            self._SHADOW_PAD + 18,
            self._SHADOW_PAD + 14 + bot_tail,
        )

    def apply_palette(self, palette: Palette) -> None:
        self._palette = palette
        if palette.name == "light":
            title_col = "#111827"
            body_col = "#6B7280"
        else:
            title_col = "#FFFFFF"
            body_col = "#A1A1AA"
        self.title_lbl.setStyleSheet(
            f"color: {title_col}; font-size: 13.5px; font-weight: 700; "
            "background: transparent; border: none;"
        )
        self.body_lbl.setStyleSheet(
            f"color: {body_col}; font-size: 12px; font-weight: 400; "
            "background: transparent; border: none;"
        )
        self.update()

    @staticmethod
    def split_tooltip_text(raw: str) -> Tuple[str, str]:
        text = (raw or "").strip()
        if not text:
            return "", ""
        if "\n" in text:
            first, rest = text.split("\n", 1)
            return first.strip(), rest.strip()
        if " — " in text:
            first, rest = text.split(" — ", 1)
            return first.strip(), rest.strip()
        return text, ""

    def set_content(self, title: str, body: str = "") -> None:
        self.title_lbl.setText(title.strip())
        clean_body = body.strip()
        self.body_lbl.setText(clean_body)
        self.body_lbl.setVisible(bool(clean_body))
        self.adjustSize()

    def _bubble_path(self) -> QPainterPath:
        pad = float(self._SHADOW_PAD)
        top_tail = float(self._TAIL_H if self._tail_side == "top" else 0)
        bot_tail = float(self._TAIL_H if self._tail_side == "bottom" else 0)
        left = pad
        top = pad + top_tail
        right = float(self.width()) - pad
        bottom = float(self.height()) - pad - bot_tail
        w = max(48.0, right - left)
        h = max(32.0, bottom - top)
        r = min(float(self._RADIUS), w * 0.35, h * 0.45)
        tx = max(left + r + self._TAIL_HALF_W + 2.0, min(float(self._tail_x), right - r - self._TAIL_HALF_W - 2.0))
        hw = float(self._TAIL_HALF_W)
        th = float(self._TAIL_H)

        path = QPainterPath()
        if self._tail_side == "top":
            path.moveTo(left + r, top)
            path.lineTo(tx - hw, top)
            path.lineTo(tx, top - th)
            path.lineTo(tx + hw, top)
            path.lineTo(right - r, top)
        else:
            path.moveTo(left + r, top)
            path.lineTo(right - r, top)

        path.arcTo(QRectF(right - 2 * r, top, 2 * r, 2 * r), 90.0, -90.0)
        path.lineTo(right, bottom - r)
        path.arcTo(QRectF(right - 2 * r, bottom - 2 * r, 2 * r, 2 * r), 0.0, -90.0)

        if self._tail_side == "bottom":
            path.lineTo(tx + hw, bottom)
            path.lineTo(tx, bottom + th)
            path.lineTo(tx - hw, bottom)
            path.lineTo(left + r, bottom)
        else:
            path.lineTo(left + r, bottom)

        path.arcTo(QRectF(left, bottom - 2 * r, 2 * r, 2 * r), 270.0, -90.0)
        path.lineTo(left, top + r)
        path.arcTo(QRectF(left, top, 2 * r, 2 * r), 180.0, -90.0)
        path.closeSubpath()
        return path

    def paintEvent(self, event) -> None:  # noqa: N802
        p = QPainter(self)
        p.setRenderHint(QPainter.RenderHint.Antialiasing)

        bubble_path = self._bubble_path()
        dark = self._palette.name == "dark"

        # Soft layered ambient drop shadow
        for dy, alpha in ((4.0, 14), (2.0, 20), (1.0, 24)):
            p.save()
            p.translate(0.0, dy)
            p.setPen(Qt.PenStyle.NoPen)
            p.setBrush(QColor(0, 0, 0, alpha if not dark else alpha + 12))
            p.drawPath(bubble_path)
            p.restore()

        bg = QColor("#141518") if dark else QColor("#FFFFFF")
        border = QColor(255, 255, 255, 28) if dark else QColor(15, 23, 42, 22)
        p.setBrush(bg)
        p.setPen(QPen(border, 1.0))
        p.drawPath(bubble_path)
        p.end()

    def show_for_widget(
        self,
        target: QWidget,
        raw_text: str = "",
        title: str = "",
        body: str = "",
    ) -> None:
        if title:
            t_txt, b_txt = title, body
        else:
            t_txt, b_txt = self.split_tooltip_text(raw_text)
        if not t_txt:
            self.hide()
            return

        self._tail_side = "bottom"
        self._sync_margins()
        self.set_content(t_txt, b_txt)

        screen = target.screen() or QApplication.screenAt(QCursor.pos()) or QApplication.primaryScreen()
        avail = screen.availableGeometry() if screen is not None else QRect(0, 0, 1280, 800)

        target_tl = target.mapToGlobal(QPoint(0, 0))
        anchor_cx = target_tl.x() + target.width() // 2
        w = self.width()
        h = self.height()

        # Slightly left-weighted speech-bubble balance (tail sits cleanly above target icon)
        preferred_x = anchor_cx - min(52, w // 3)
        x = max(avail.left() + 6, min(preferred_x, avail.right() - w - 6))
        y = target_tl.y() - h + self._SHADOW_PAD - 4

        if y < avail.top() + 4:
            self._tail_side = "top"
            self._sync_margins()
            self.set_content(t_txt, b_txt)
            w = self.width()
            h = self.height()
            x = max(avail.left() + 6, min(preferred_x, avail.right() - w - 6))
            y = target_tl.y() + target.height() - self._SHADOW_PAD + 4

        self._tail_x = anchor_cx - x
        self.move(x, y)
        self.show()
        if not self._mac_configured and sys.platform == "darwin":
            try:
                from dropsort.ui.macos_native import configure_macos_frameless_dialog

                self._mac_configured = configure_macos_frameless_dialog(int(self.winId()))
            except Exception:
                pass
        self.raise_()
        self.update()


class HintBadgeButton(QPushButton):
    """Light/Dark rounded squircle lightbulb hint button paired with RichTooltipBubble."""

    def __init__(
        self,
        title: str,
        body: str,
        palette: Palette,
        parent: Optional[QWidget] = None,
    ) -> None:
        super().__init__(parent)
        self._palette = palette
        self._tip_title = title
        self._tip_body = body
        self.setObjectName("HintBadgeBtn")
        self.setFixedSize(30, 30)
        self.setIconSize(QSize(17, 17))
        self.setCursor(Qt.CursorShape.PointingHandCursor)
        self.setToolTip(f"{title} — {body}" if body else title)
        self.setProperty("rich_tip_title", title)
        self.setProperty("rich_tip_body", body)
        self.apply_palette(palette)

    def apply_palette(self, palette: Palette) -> None:
        self._palette = palette
        if palette.name == "light":
            bg = "#FFFFFF"
            bg_hover = "#F8FAFC"
            border = "#E2E8F0"
            icon_col = "#111827"
        else:
            bg = "#141518"
            bg_hover = "#1F2228"
            border = "#2D3139"
            icon_col = "#FFFFFF"
        self.setIcon(render_svg_icon("lightbulb", color=icon_col, size=17))
        self.setStyleSheet(
            f"QPushButton#HintBadgeBtn {{ background-color: {bg}; border: 1px solid {border}; "
            f"border-radius: 10px; padding: 0px; }} "
            f"QPushButton#HintBadgeBtn:hover {{ background-color: {bg_hover}; border-color: {palette.accent}; }}"
        )


class RichTooltipManager(QObject):
    """Replaces plain OS Qt tooltips app-wide with RichTooltipBubble."""

    def __init__(self, palette: Palette, host: QWidget) -> None:
        super().__init__(host)
        self._host = host
        self.bubble = RichTooltipBubble(palette, host)

    def apply_palette(self, palette: Palette) -> None:
        self.bubble.apply_palette(palette)

    def hide(self) -> None:
        self.bubble.hide()

    def eventFilter(self, watched: QObject, event: QEvent) -> bool:  # noqa: N802
        ev_t = event.type()
        if isinstance(watched, QWidget):
            if ev_t == QEvent.Type.ToolTip:
                if getattr(self._host, "_sidebar_collapsed", False) and watched.property("hover_label"):
                    return True  # Collapsed sidebar uses SidebarHoverPill instead
                tip_title = str(watched.property("rich_tip_title") or "")
                tip_body = str(watched.property("rich_tip_body") or "")
                raw_tip = watched.toolTip()
                if tip_title or raw_tip:
                    self.bubble.show_for_widget(
                        watched,
                        raw_text=raw_tip,
                        title=tip_title,
                        body=tip_body,
                    )
                    return True
            elif isinstance(watched, HintBadgeButton) and ev_t in (
                QEvent.Type.Enter,
                QEvent.Type.MouseButtonRelease,
            ):
                self.bubble.show_for_widget(
                    watched,
                    title=watched._tip_title,
                    body=watched._tip_body,
                )
            elif ev_t in (
                QEvent.Type.Leave,
                QEvent.Type.Hide,
                QEvent.Type.MouseButtonPress,
                QEvent.Type.Wheel,
                QEvent.Type.WindowDeactivate,
            ):
                if self.bubble.isVisible():
                    self.bubble.hide()
        elif ev_t == QEvent.Type.WindowDeactivate and self.bubble.isVisible():
            self.bubble.hide()
        return super().eventFilter(watched, event)


class UpdatePinnedBanner(QFrame):
    """Pinned top 3D glossy amber folder banner shown when user defers an update ('Later')."""

    update_clicked = Signal()
    dismiss_clicked = Signal()

    def __init__(self, palette: Palette) -> None:
        super().__init__()
        self._palette = palette
        self.setObjectName("UpdatePinnedBanner")
        self.setFrameShape(QFrame.Shape.NoFrame)

        lay = QHBoxLayout(self)
        lay.setContentsMargins(18, 22, 14, 12)
        lay.setSpacing(12)

        self.badge_lbl = QLabel("UPDATE")
        lay.addWidget(self.badge_lbl)

        text_col = QVBoxLayout()
        text_col.setSpacing(1)
        self.title_lbl = QLabel("Update available")
        self.sub_lbl = QLabel("A newer version of DropSort is ready to install.")
        self.sub_lbl.setWordWrap(True)
        text_col.addWidget(self.title_lbl)
        text_col.addWidget(self.sub_lbl)
        lay.addLayout(text_col, stretch=1)

        self.update_now_btn = QPushButton("Update now")
        self.update_now_btn.setObjectName("YellowGlossyUpdateBtn")
        self.update_now_btn.setCursor(Qt.CursorShape.PointingHandCursor)
        self.update_now_btn.clicked.connect(self.update_clicked.emit)
        lay.addWidget(self.update_now_btn)

        self.dismiss_btn = QPushButton("×")
        self.dismiss_btn.setFixedSize(24, 24)
        self.dismiss_btn.setCursor(Qt.CursorShape.PointingHandCursor)
        self.dismiss_btn.setToolTip("Hide reminder")
        self.dismiss_btn.clicked.connect(self._on_dismiss)
        lay.addWidget(self.dismiss_btn)

        self.apply_palette(palette)
        self.hide()

    def folder_palette_for(self) -> Tuple[QColor, QColor, QColor]:
        return folder_status_colors("amber", dark=(self._palette.name == "dark"))

    def paintEvent(self, _event) -> None:  # noqa: N802
        p = QPainter(self)
        p.setRenderHint(QPainter.RenderHint.Antialiasing)
        box = QRectF(self.rect()).adjusted(2.0, 2.0, -2.0, -3.0)
        back_col, flap_top_col, flap_bot_col = self.folder_palette_for()
        draw_glossy_folder_shell(
            p,
            box,
            back_col=back_col,
            flap_top_col=flap_top_col,
            flap_bot_col=flap_bot_col,
            doc_count=2,
            color_t=1.0,
            hover_t=0.1,
            dark=(self._palette.name == "dark"),
            tab_h=7.0,
            pocket_gap=8.0,
            radius=14.0,
        )
        p.end()

    def _on_dismiss(self) -> None:
        self.hide()
        self.dismiss_clicked.emit()

    def show_update(self, short_id: str, summary: str) -> None:
        self.title_lbl.setText(f"Update available ({short_id})")
        self.sub_lbl.setText(summary or "New DropSort features and fixes are ready on GitHub.")
        self.update_now_btn.setText("Update now")
        self.update_now_btn.setEnabled(True)
        self.show()

    def set_updating(self, msg: str) -> None:
        self.update_now_btn.setText("Updating…")
        self.update_now_btn.setEnabled(False)
        self.sub_lbl.setText(msg)

    def apply_palette(self, palette: Palette) -> None:
        self._palette = palette
        self.setStyleSheet("#UpdatePinnedBanner { background: transparent; border: none; }")
        self.badge_lbl.setStyleSheet(
            "background-color: rgba(255, 255, 255, 0.92); color: #92400E; border: none; "
            "border-radius: 8px; padding: 3px 8px; font-size: 10px; font-weight: 800; letter-spacing: 0.6px;"
        )
        self.title_lbl.setStyleSheet(
            "color: #FFFFFF; font-size: 13px; font-weight: 700; background: transparent; border: none;"
        )
        self.sub_lbl.setStyleSheet(
            "color: rgba(255, 255, 255, 0.90); font-size: 12px; font-weight: 500; background: transparent; border: none;"
        )
        self.update_now_btn.setStyleSheet(
            "QPushButton { "
            "background: qlineargradient(x1:0, y1:0, x2:0, y2:1, "
            "stop:0 #FEF08A, stop:0.45 #FACC15, stop:1 #EAB308); "
            "color: #3F2000; border: 1px solid #CA8A04; border-top-color: #FEF9C3; "
            "border-radius: 14px; padding: 6px 16px; font-size: 12.5px; font-weight: 700; } "
            "QPushButton:hover { "
            "background: qlineargradient(x1:0, y1:0, x2:0, y2:1, "
            "stop:0 #FEF9C3, stop:0.45 #FDE047, stop:1 #FACC15); } "
            "QPushButton:pressed { background: #EAB308; } "
            "QPushButton:disabled { background: #E5E7EB; color: #6B7280; border-color: #D1D5DB; }"
        )
        self.dismiss_btn.setStyleSheet(
            "QPushButton { background: rgba(255, 255, 255, 0.22); color: #FFFFFF; "
            "border: 1px solid rgba(255, 255, 255, 0.34); "
            "border-radius: 12px; font-size: 15px; font-weight: 700; } "
            "QPushButton:hover { background-color: rgba(255, 255, 255, 0.34); }"
        )
        self.update()


def _infer_toast_tone(text: str, tone: str = "auto") -> str:
    low = (text or "").lower()
    if tone in ("error", "warning"):
        return "error"
    if tone in ("success", "info"):
        return tone
    if any(k in low for k in ("fail", "error", "unable", "rejected", "could not", "not found", "blocked", "unreachable")):
        return "error"
    if any(k in low for k in ("paused", "already checking", "installing ")):
        return "info"
    return "success"


class ToastBanner(QFrame):
    """Floating 3D glossy folder toast (green for success, red for error/failed) with optional Undo."""

    def __init__(self, palette: Palette) -> None:
        super().__init__()
        self._palette = palette
        self._tone = "success"
        self._undo_cb: Optional[Callable[[], None]] = None
        self.setFrameShape(QFrame.Shape.NoFrame)

        lay = QHBoxLayout(self)
        lay.setContentsMargins(16, 18, 12, 10)
        lay.setSpacing(10)

        self._msg = QLabel("")
        lay.addWidget(self._msg)

        self._undo_btn = QPushButton("Undo")
        self._undo_btn.setCursor(Qt.CursorShape.PointingHandCursor)
        self._undo_btn.clicked.connect(self._on_undo)
        lay.addWidget(self._undo_btn)

        self._close_btn = QPushButton("×")
        self._close_btn.setFixedSize(22, 22)
        self._close_btn.setCursor(Qt.CursorShape.PointingHandCursor)
        self._close_btn.clicked.connect(self.hide)
        lay.addWidget(self._close_btn)

        self._timer = QTimer(self)
        self._timer.setSingleShot(True)
        self._timer.setInterval(4500)
        self._timer.timeout.connect(self.hide)

        self.apply_palette(palette)
        self.hide()

    @property
    def folder_tone(self) -> str:
        return self._tone

    def folder_palette_for(self) -> Tuple[QColor, QColor, QColor]:
        return folder_status_colors(self._tone, dark=(self._palette.name == "dark"))

    def paintEvent(self, _event) -> None:  # noqa: N802
        p = QPainter(self)
        p.setRenderHint(QPainter.RenderHint.Antialiasing)
        box = QRectF(self.rect()).adjusted(2.0, 2.0, -2.0, -3.0)
        back_col, flap_top_col, flap_bot_col = self.folder_palette_for()
        draw_glossy_folder_shell(
            p,
            box,
            back_col=back_col,
            flap_top_col=flap_top_col,
            flap_bot_col=flap_bot_col,
            doc_count=1 if self._tone == "error" else 2,
            color_t=1.0,
            hover_t=0.12,
            dark=(self._palette.name == "dark"),
            tab_h=6.0,
            pocket_gap=7.0,
            radius=13.0,
        )
        p.end()

    def apply_palette(self, palette: Palette) -> None:
        self._palette = palette
        self.setObjectName("ToastBanner")
        self.setStyleSheet("#ToastBanner { background: transparent; border: none; }")
        self._msg.setStyleSheet("color: #FFFFFF; font-size: 12.5px; font-weight: 600; background: transparent; border: none;")
        btn_fg = "#991B1B" if self._tone == "error" else ("#1E40AF" if self._tone == "info" else "#065F46")
        self._undo_btn.setStyleSheet(
            f"QPushButton {{ background: rgba(255, 255, 255, 0.92); color: {btn_fg}; "
            "border: 1px solid rgba(255, 255, 255, 0.55); border-radius: 10px; "
            "font-size: 12px; font-weight: 700; padding: 3px 10px; } "
            "QPushButton:hover { background: #FFFFFF; }"
        )
        self._close_btn.setStyleSheet(
            "QPushButton { background: rgba(255, 255, 255, 0.22); color: #FFFFFF; "
            "border: 1px solid rgba(255, 255, 255, 0.34); border-radius: 11px; font-size: 14px; font-weight: 600; } "
            "QPushButton:hover { background: rgba(255, 255, 255, 0.36); color: #FFFFFF; }"
        )
        self.update()

    def show_message(
        self,
        text: str,
        undo_cb: Optional[Callable[[], None]] = None,
        action_label: str = "Undo",
        tone: str = "auto",
        duration_ms: int = 4500,
    ) -> None:
        self._tone = _infer_toast_tone(text, tone)
        self._msg.setText(text)
        self._undo_cb = undo_cb
        self._undo_btn.setText(action_label.replace("&", "&&"))
        self._undo_btn.setVisible(undo_cb is not None)
        self.apply_palette(self._palette)
        self.show()
        self.raise_()
        self._timer.start(max(1200, int(duration_ms)))

    def _on_undo(self) -> None:
        self._timer.stop()
        self.hide()
        if self._undo_cb:
            cb = self._undo_cb
            self._undo_cb = None
            cb()


class InlineCheck(QWidget):
    """Compact 18px Cobalt checkmark toggle used in Preview selection."""

    toggled = Signal(bool)

    def __init__(self, checked: bool, palette: Palette) -> None:
        super().__init__()
        self._checked = checked
        self.palette = palette
        self.setFixedSize(20, 20)
        self.setCursor(Qt.CursorShape.PointingHandCursor)

    def isChecked(self) -> bool:
        return self._checked

    def setChecked(self, val: bool) -> None:
        if self._checked != val:
            self._checked = val
            self.update()

    def mouseReleaseEvent(self, event: QMouseEvent) -> None:
        if event.button() == Qt.MouseButton.LeftButton:
            self._checked = not self._checked
            self.update()
            self.toggled.emit(self._checked)
        super().mouseReleaseEvent(event)

    def paintEvent(self, event) -> None:  # noqa: N802
        p = QPainter(self)
        p.setRenderHint(QPainter.RenderHint.Antialiasing)
        rect = QRectF(2, 2, 16, 16)
        if self._checked:
            p.setBrush(QColor("#1680FB"))
            p.setPen(Qt.PenStyle.NoPen)
            p.drawRoundedRect(rect, 5, 5)
            p.setPen(QPen(QColor("#FFFFFF"), 2.0, Qt.PenStyle.SolidLine, Qt.PenCapStyle.RoundCap, Qt.PenJoinStyle.RoundJoin))
            path = QPainterPath()
            path.moveTo(5.6, 10.2)
            path.lineTo(8.5, 13.0)
            path.lineTo(14.4, 7.2)
            p.drawPath(path)
        else:
            p.setBrush(QColor(self.palette.bg_surface))
            p.setPen(QPen(QColor(self.palette.switch_off_border), 1.5))
            p.drawRoundedRect(rect, 5, 5)
        p.end()


class LatestFileRow(QFrame):
    """Editorial file row showing source folder -> destination, size, time, and Move-to / actions."""

    def __init__(
        self,
        record: MoveRecord,
        palette: Palette,
        on_open: Callable[[Path], None],
        on_reveal: Callable[[Path], None],
        on_undo: Callable[[int], None],
        on_reclassify: Optional[Callable[[int, str, Optional[str]], None]] = None,
        move_targets: Optional[list] = None,
    ) -> None:
        super().__init__()
        self.setObjectName("ListRow")
        self.record = record
        dest_path = Path(record.dest_path)
        exists = dest_path.exists()
        cat_col = category_color(record.category, palette.name)
        src_folder_name = Path(record.source_root).name or "Downloads"

        row = QHBoxLayout(self)
        row.setContentsMargins(16, 11, 14, 11)
        row.setSpacing(12)

        icon_lbl = QLabel()
        icon_lbl.setFixedSize(24, 24)
        icon_lbl.setAlignment(Qt.AlignmentFlag.AlignCenter)
        icon_lbl.setPixmap(render_svg_pixmap(record.category, color=cat_col, size=20))
        row.addWidget(icon_lbl)

        name_col = QVBoxLayout()
        name_col.setSpacing(2)
        name_lbl = QLabel(record.filename)
        name_lbl.setMinimumWidth(80)
        name_lbl.setStyleSheet(
            f"color: {palette.text_primary}; font-size: 13.5px; font-weight: 500; background: transparent;"
        )
        name_lbl.setSizePolicy(QSizePolicy.Policy.Ignored, QSizePolicy.Policy.Preferred)
        name_col.addWidget(name_lbl)

        sub_text = f"{src_folder_name} • {record.reason}"
        if not exists:
            sub_text = f"{sub_text} • Moved externally"
        sub_lbl = QLabel(sub_text)
        sub_lbl.setMinimumWidth(80)
        sub_lbl.setSizePolicy(QSizePolicy.Policy.Ignored, QSizePolicy.Policy.Preferred)
        sub_lbl.setStyleSheet(f"color: {palette.text_muted}; font-size: 11.5px; background: transparent;")
        name_col.addWidget(sub_lbl)
        row.addLayout(name_col, stretch=3)

        dest_wrap = QHBoxLayout()
        dest_wrap.setContentsMargins(0, 0, 0, 0)
        dest_text = f"{record.category} / {record.subcategory}" if record.subcategory else record.category
        if on_reclassify and move_targets and exists:
            safe_dest_text = dest_text.replace("&", "&&")
            dest_btn = QPushButton(f"{safe_dest_text} ▾")
            dest_btn.setCursor(Qt.CursorShape.PointingHandCursor)
            dest_btn.setToolTip("Move to a different category")
            dest_btn.setStyleSheet(
                f"QPushButton {{ background-color: {palette.bg_input}; color: {palette.text_secondary}; "
                "border: 1px solid transparent; border-radius: 7px; padding: 3px 10px; font-size: 11.5px; font-weight: 500; text-align: left; } "
                f"QPushButton:hover {{ border-color: #1680FB; color: {palette.text_primary}; }}"
            )

            def _open_move_menu() -> None:
                popup = FloatingDropdownPopup(palette, compact=True, parent=dest_btn)
                populate_move_destinations(
                    popup,
                    move_targets,
                    current_category=record.category,
                    current_subcategory=record.subcategory,
                )

                def _chosen(_idx: int, data: Any) -> None:
                    if isinstance(data, tuple) and data and data[0] == "move" and (
                        data[1] != record.category or data[2] != record.subcategory
                    ):
                        on_reclassify(record.id, data[1], data[2])

                popup.item_selected.connect(_chosen)
                dest_btn._move_popup = popup  # keep alive while open
                popup.popup_below(dest_btn, min_width=220)

            dest_btn.clicked.connect(_open_move_menu)
            dest_wrap.addWidget(dest_btn)
        else:
            dest_pill = QLabel(dest_text)
            dest_pill.setStyleSheet(
                f"background-color: {palette.bg_input}; color: {palette.text_secondary}; "
                "border-radius: 7px; padding: 3px 9px; font-size: 11.5px; font-weight: 500;"
            )
            dest_wrap.addWidget(dest_pill)
        dest_wrap.addStretch()
        dest_holder = QWidget()
        dest_holder.setMinimumWidth(185)
        dest_holder.setLayout(dest_wrap)
        dest_holder.setStyleSheet("background: transparent;")
        row.addWidget(dest_holder, stretch=2)

        size_lbl = QLabel(format_bytes(record.file_size))
        size_lbl.setFixedWidth(64)
        size_lbl.setAlignment(Qt.AlignmentFlag.AlignRight | Qt.AlignmentFlag.AlignVCenter)
        size_lbl.setStyleSheet(f"color: {palette.text_muted}; font-size: 12px; background: transparent;")
        row.addWidget(size_lbl)

        time_lbl = QLabel(format_relative_time(record.created_at))
        time_lbl.setFixedWidth(68)
        time_lbl.setAlignment(Qt.AlignmentFlag.AlignRight | Qt.AlignmentFlag.AlignVCenter)
        time_lbl.setStyleSheet(f"color: {palette.text_muted}; font-size: 12px; background: transparent;")
        row.addWidget(time_lbl)

        actions_holder = QWidget()
        actions_holder.setFixedWidth(94)
        actions_holder.setStyleSheet("background: transparent;")
        actions = QHBoxLayout(actions_holder)
        actions.setContentsMargins(0, 0, 0, 0)
        actions.setSpacing(2)

        for icon_name, tip, cb in (
            ("open", "Open file", lambda: on_open(dest_path)),
            ("folder", "Show in folder", lambda: on_reveal(dest_path)),
            ("undo", "Undo move (restore to folder)", lambda: on_undo(record.id)),
        ):
            btn = QPushButton()
            btn.setObjectName("IconCircleBtn")
            btn.setFixedSize(30, 30)
            btn.setIconSize(QSize(16, 16))
            btn.setIcon(render_svg_icon(icon_name, palette.text_muted, size=16))
            btn.setToolTip(tip)
            btn.setEnabled(exists)
            btn.setCursor(Qt.CursorShape.PointingHandCursor)
            btn.clicked.connect(cb)
            actions.addWidget(btn)

        row.addWidget(actions_holder)


class HistoryTimelineRow(QFrame):
    """Chronological History row showing exact timestamp, source folder, status, and undo."""

    def __init__(
        self,
        record: MoveRecord,
        palette: Palette,
        on_reveal: Callable[[Path], None],
        on_undo: Callable[[int], None],
    ) -> None:
        super().__init__()
        self.setObjectName("ListRow")
        cat_col = category_color(record.category, palette.name)
        src_folder_name = Path(record.source_root).name or "Downloads"
        dest_path = Path(record.dest_path)
        orig_path = Path(record.original_path)

        row = QHBoxLayout(self)
        row.setContentsMargins(16, 10, 14, 10)
        row.setSpacing(12)

        clock_lbl = QLabel(format_clock_time(record.created_at))
        clock_lbl.setFixedWidth(64)
        clock_lbl.setStyleSheet(f"color: {palette.text_muted}; font-size: 12px; font-weight: 500; background: transparent;")
        row.addWidget(clock_lbl)

        icon_lbl = QLabel()
        icon_lbl.setFixedSize(20, 20)
        icon_lbl.setPixmap(render_svg_pixmap(record.category, color=cat_col, size=18))
        row.addWidget(icon_lbl)

        info = QVBoxLayout()
        info.setSpacing(2)
        title = QLabel(record.filename)
        title.setMinimumWidth(80)
        title.setSizePolicy(QSizePolicy.Policy.Ignored, QSizePolicy.Policy.Preferred)
        title.setStyleSheet(
            f"color: {palette.text_primary}; font-size: 13px; font-weight: 500; background: transparent;"
        )
        dest_txt = f"{record.category} / {record.subcategory}" if record.subcategory else record.category
        route = QLabel(f"{src_folder_name}  →  {dest_txt}  •  {record.reason}")
        route.setMinimumWidth(80)
        route.setSizePolicy(QSizePolicy.Policy.Ignored, QSizePolicy.Policy.Preferred)
        route.setStyleSheet(f"color: {palette.text_muted}; font-size: 11.5px; background: transparent;")
        info.addWidget(title)
        info.addWidget(route)
        row.addLayout(info, stretch=1)

        if record.undone:
            status_pill = QLabel("Restored")
            status_pill.setStyleSheet(
                f"background-color: {palette.bg_input}; color: {palette.text_muted}; "
                "border-radius: 6px; padding: 3px 9px; font-size: 11px; font-weight: 600;"
            )
        else:
            status_pill = QLabel("Sorted")
            status_pill.setStyleSheet(
                f"background-color: {palette.success_bg}; color: {palette.success}; "
                "border-radius: 6px; padding: 3px 9px; font-size: 11px; font-weight: 600;"
            )
        row.addWidget(status_pill)

        reveal_target = orig_path if record.undone else dest_path
        reveal_btn = QPushButton()
        reveal_btn.setObjectName("IconCircleBtn")
        reveal_btn.setFixedSize(30, 30)
        reveal_btn.setIconSize(QSize(15, 15))
        reveal_btn.setIcon(render_svg_icon("folder", palette.text_muted, size=15))
        reveal_btn.setToolTip("Show in folder")
        reveal_btn.setEnabled(reveal_target.exists())
        reveal_btn.setCursor(Qt.CursorShape.PointingHandCursor)
        reveal_btn.clicked.connect(lambda: on_reveal(reveal_target))
        row.addWidget(reveal_btn)

        undo_btn = QPushButton()
        undo_btn.setObjectName("IconCircleBtn")
        undo_btn.setFixedSize(30, 30)
        undo_btn.setIconSize(QSize(15, 15))
        undo_btn.setIcon(render_svg_icon("undo", palette.text_muted, size=15))
        undo_btn.setToolTip("Undo move")
        undo_btn.setEnabled((not record.undone) and dest_path.exists())
        undo_btn.setCursor(Qt.CursorShape.PointingHandCursor)
        undo_btn.clicked.connect(lambda: on_undo(record.id))
        row.addWidget(undo_btn)


class BatchGroupHeader(QFrame):
    """Grouped header card for batch organization runs in History."""

    def __init__(
        self,
        batch_id: str,
        time_str: str,
        count: int,
        has_undoable: bool,
        palette: Palette,
        on_undo_batch: Callable[[str], None],
    ) -> None:
        super().__init__()
        self.setObjectName("ListRow")
        self.setStyleSheet(
            f"QFrame#ListRow {{ background-color: {palette.bg_surface_alt}; border-bottom: 1px solid {palette.border_subtle}; }}"
        )
        row = QHBoxLayout(self)
        row.setContentsMargins(16, 8, 14, 8)
        row.setSpacing(10)

        dot = QLabel()
        dot.setFixedSize(8, 8)
        dot.setStyleSheet("background-color: #1680FB; border-radius: 4px;")
        row.addWidget(dot)

        lbl = QLabel(f"Batch organize  •  {time_str}  •  {count} file(s)")
        lbl.setStyleSheet(f"color: {palette.text_primary}; font-size: 12px; font-weight: 600; background: transparent;")
        row.addWidget(lbl, stretch=1)

        if has_undoable:
            btn = QPushButton("Undo batch")
            btn.setObjectName("TextBtn")
            btn.setStyleSheet("padding: 3px 8px; font-size: 11.5px;")
            btn.setCursor(Qt.CursorShape.PointingHandCursor)
            btn.clicked.connect(lambda: on_undo_batch(batch_id))
            row.addWidget(btn)


class DryRunFileRow(QFrame):
    """Selectable tabular row previewing a pending file move with Ignore option."""

    selection_changed = Signal()

    def __init__(
        self,
        plan: MovePlan,
        palette: Palette,
        on_ignore: Optional[Callable[[str], None]] = None,
    ) -> None:
        super().__init__()
        self.setObjectName("ListRow")
        self.plan = plan
        cat = plan.classification.category
        sub = plan.classification.subcategory
        cat_col = category_color(cat, palette.name)
        src_folder_name = plan.source_path.parent.name or "Folder"

        row = QHBoxLayout(self)
        row.setContentsMargins(16, 10, 14, 10)
        row.setSpacing(10)

        self.checkbox = InlineCheck(not plan.is_exact_duplicate, palette)
        self.checkbox.toggled.connect(lambda _: self.selection_changed.emit())
        row.addWidget(self.checkbox)

        icon_lbl = QLabel()
        icon_lbl.setFixedSize(22, 22)
        icon_lbl.setAlignment(Qt.AlignmentFlag.AlignCenter)
        icon_lbl.setPixmap(render_svg_pixmap(cat, color=cat_col, size=19))
        row.addWidget(icon_lbl)

        name_col = QVBoxLayout()
        name_col.setSpacing(2)
        title = QLabel(plan.dest_path.name)
        title.setMinimumWidth(80)
        title.setSizePolicy(QSizePolicy.Policy.Ignored, QSizePolicy.Policy.Preferred)
        title.setStyleSheet(
            f"color: {palette.text_primary}; font-size: 13.5px; font-weight: 500; background: transparent;"
        )
        name_col.addWidget(title)

        dup_note = " • Exact duplicate (will skip)" if plan.is_exact_duplicate else ""
        rename_note = (
            f" • Renamed from {plan.source_path.name}"
            if plan.dest_path.name != plan.source_path.name and not plan.is_exact_duplicate
            else ""
        )
        detail = QLabel(f"{src_folder_name} • {plan.classification.reason}{rename_note}{dup_note}")
        detail.setMinimumWidth(80)
        detail.setSizePolicy(QSizePolicy.Policy.Ignored, QSizePolicy.Policy.Preferred)
        detail.setStyleSheet(f"color: {palette.text_muted}; font-size: 11.5px; background: transparent;")
        name_col.addWidget(detail)
        row.addLayout(name_col, stretch=3)

        target_text = f"{cat} / {sub}" if sub else cat
        target_pill = QLabel(f"→ {target_text}")
        target_pill.setStyleSheet(
            f"background-color: {palette.bg_input}; color: {palette.text_secondary}; "
            "border-radius: 7px; padding: 3px 9px; font-size: 11.5px; font-weight: 500;"
        )
        wrap = QWidget()
        wrap.setMinimumWidth(175)
        w_lay = QHBoxLayout(wrap)
        w_lay.setContentsMargins(0, 0, 0, 0)
        w_lay.addWidget(target_pill)
        w_lay.addStretch()
        wrap.setStyleSheet("background: transparent;")
        row.addWidget(wrap, stretch=2)

        size_lbl = QLabel(format_bytes(plan.file_size))
        size_lbl.setFixedWidth(68)
        size_lbl.setAlignment(Qt.AlignmentFlag.AlignRight | Qt.AlignmentFlag.AlignVCenter)
        size_lbl.setStyleSheet(f"color: {palette.text_muted}; font-size: 12px; background: transparent;")
        row.addWidget(size_lbl)

        if on_ignore:
            ign_btn = QPushButton("Ignore")
            ign_btn.setObjectName("TextBtn")
            ign_btn.setFixedWidth(56)
            ign_btn.setStyleSheet("padding: 0px 4px; font-size: 12px;")
            ign_btn.setToolTip(f"Always ignore '{plan.source_path.name}'")
            ign_btn.setCursor(Qt.CursorShape.PointingHandCursor)
            ign_btn.clicked.connect(lambda: on_ignore(plan.source_path.name))
            row.addWidget(ign_btn)

    def is_checked(self) -> bool:
        return self.checkbox.isChecked()

    def set_checked(self, checked: bool) -> None:
        self.checkbox.setChecked(checked)


class SettingRow(QFrame):
    """Grouped preference row for Settings."""

    def __init__(
        self,
        title: str,
        subtitle: str,
        control: QWidget,
        palette: Palette,
        is_last: bool = False,
    ) -> None:
        super().__init__()
        self.setObjectName("LastListRow" if is_last else "ListRow")
        self._title = QLabel(title)
        self._title.setWordWrap(True)  # wrap rather than push the control off-screen
        self._title.setMinimumWidth(0)
        self._sub = QLabel(subtitle)
        self._sub.setWordWrap(True)
        self._sub.setMinimumWidth(0)

        row = QHBoxLayout(self)
        row.setContentsMargins(22, 16, 22, 16)
        row.setSpacing(20)

        text_col = QVBoxLayout()
        text_col.setSpacing(2)
        text_col.addWidget(self._title)
        text_col.addWidget(self._sub)
        row.addLayout(text_col, stretch=1)
        row.addWidget(control)

        self.apply_palette(palette)

    def apply_palette(self, palette: Palette) -> None:
        self._title.setStyleSheet(
            f"color: {palette.text_primary}; font-size: 13.5px; font-weight: 500; background: transparent;"
        )
        self._sub.setStyleSheet(
            f"color: {palette.text_muted}; font-size: 12px; background: transparent;"
        )


class FlowLayout(QLayout):
    """Responsive wrapping horizontal layout for category filter chips."""

    def __init__(self, parent: Optional[QWidget] = None, spacing: int = 7) -> None:
        super().__init__(parent)
        self._items: list[QLayoutItem] = []
        self._spacing = spacing

    def addItem(self, item: QLayoutItem) -> None:  # noqa: N802
        self._items.append(item)

    def count(self) -> int:
        return len(self._items)

    def itemAt(self, index: int) -> Optional[QLayoutItem]:  # noqa: N802
        if 0 <= index < len(self._items):
            return self._items[index]
        return None

    def takeAt(self, index: int) -> Optional[QLayoutItem]:  # noqa: N802
        if 0 <= index < len(self._items):
            return self._items.pop(index)
        return None

    def expandingDirections(self) -> Qt.Orientation:  # noqa: N802
        return Qt.Orientation(0)

    def hasHeightForWidth(self) -> bool:  # noqa: N802
        return True

    def heightForWidth(self, width: int) -> int:  # noqa: N802
        return self._do_layout(QRect(0, 0, width, 0), test_only=True)

    def setGeometry(self, rect: QRect) -> None:  # noqa: N802
        super().setGeometry(rect)
        self._do_layout(rect, test_only=False)

    def sizeHint(self) -> QSize:  # noqa: N802
        return self.minimumSize()

    def minimumSize(self) -> QSize:  # noqa: N802
        size = QSize()
        for item in self._items:
            size = size.expandedTo(item.minimumSize())
        m = self.contentsMargins()
        return size + QSize(m.left() + m.right(), m.top() + m.bottom())

    def _do_layout(self, rect: QRect, test_only: bool) -> int:
        m = self.contentsMargins()
        eff = rect.adjusted(m.left(), m.top(), -m.right(), -m.bottom())
        x, y, line_h = eff.x(), eff.y(), 0
        for item in self._items:
            sz = item.sizeHint()
            next_x = x + sz.width()
            if next_x > eff.right() and line_h > 0:
                x = eff.x()
                y += line_h + self._spacing
                next_x = x + sz.width()
                line_h = 0
            if not test_only:
                item.setGeometry(QRect(QPoint(x, y), sz))
            x = next_x + self._spacing
            line_h = max(line_h, sz.height())
        return y + line_h - rect.y() + m.bottom()


def _mix(a: QColor, b: QColor, t: float) -> QColor:
    """Linear blend from a to b (t = 0..1), alpha included."""
    t = max(0.0, min(1.0, t))
    return QColor(
        round(a.red() + (b.red() - a.red()) * t),
        round(a.green() + (b.green() - a.green()) * t),
        round(a.blue() + (b.blue() - a.blue()) * t),
        round(a.alpha() + (b.alpha() - a.alpha()) * t),
    )


class PrimaryActionButton(QPushButton):
    """Responsive 6-state pill action button driven by CSS/QSS + crisp Retina painting.

    States supported: ``default``, ``hover``, ``focus``, ``pressed``, ``loading``,
    ``success``, and ``disabled``. Expanded it renders as a pill CTA with fluid
    width/height scaling; collapsed it becomes a 40px circular button.
    """

    EXPANDED_HEIGHT = 36
    COLLAPSED_SIZE = 40

    def __init__(self, text: str, icon_name: str, palette, parent: Optional[QWidget] = None) -> None:
        super().__init__(parent)
        self._label = text
        self._loading_label = "Organizing…"
        self._success_label = "Organized!"
        self._icon_name = icon_name
        self._palette = palette
        self._collapsed = False
        self._compact = False
        self._loading = False
        self._success = False
        self._focus_visible = False
        self._force_focus_preview = False
        self._hover_t = 0.0
        self._hovered = False
        self._press_t = 0.0
        self._spin = 0.0
        self._last_ui_state = ""

        self.setObjectName("PrimaryActionBtn")
        self.setCursor(Qt.CursorShape.PointingHandCursor)
        self.setFocusPolicy(Qt.FocusPolicy.StrongFocus)
        self.setAttribute(Qt.WidgetAttribute.WA_Hover, True)
        self.setSizePolicy(QSizePolicy.Policy.Preferred, QSizePolicy.Policy.Fixed)
        self.setFixedHeight(self.EXPANDED_HEIGHT)
        self.setAccessibleName(text)

        self._hover_anim = QVariantAnimation(self, duration=140, easingCurve=QEasingCurve.Type.OutCubic)
        self._hover_anim.valueChanged.connect(lambda v: self._set_t("_hover_t", v))
        self._press_anim = QVariantAnimation(self, duration=95, easingCurve=QEasingCurve.Type.OutCubic)
        self._press_anim.valueChanged.connect(lambda v: self._set_t("_press_t", v))
        self._spin_anim = QVariantAnimation(self, startValue=0.0, endValue=360.0, duration=900, loopCount=-1)
        self._spin_anim.valueChanged.connect(lambda v: self._set_t("_spin", v))
        self._success_timer = QTimer(self)
        self._success_timer.setSingleShot(True)
        self._success_timer.timeout.connect(lambda: self.set_success(False))

        self._sync_ui_state()

    # ---- public API -------------------------------------------------
    def ui_state(self) -> str:
        """Return the active semantic state matching CSS [uiState] and painted visual."""
        if not self.isEnabled():
            return "disabled"
        if self._loading:
            return "loading"
        if self._success:
            return "success"
        if self._press_t > 0.35 or self.isDown():
            return "pressed"
        if (self._focus_visible and self.hasFocus()) or self._force_focus_preview:
            return "focus"
        if self._hovered or self._hover_t > 0.35:
            return "hover"
        return "default"

    def _sync_ui_state(self, force: bool = False) -> None:
        state = self.ui_state()
        if not force and state == self._last_ui_state:
            return
        self._last_ui_state = state
        self.setProperty("uiState", state)
        self.setProperty("collapsed", "true" if self._collapsed else "false")
        self.setProperty("compact", "true" if self._compact else "false")
        st = self.style()
        if st is not None:
            st.unpolish(self)
            st.polish(self)

    def _target_height(self) -> int:
        from dropsort.ui import responsive as _resp

        scaled = int(round(self.EXPANDED_HEIGHT * max(1.0, float(_resp.current_factor()))))
        return max(self.EXPANDED_HEIGHT, min(46, scaled))

    def set_palette(self, palette) -> None:
        self._palette = palette
        self._sync_ui_state(force=True)
        self.update()

    def set_text(self, text: str) -> None:
        self._label = text
        if not self._loading and not self._success:
            self.setAccessibleName(text)
        self.updateGeometry()
        self.update()

    def set_compact(self, compact: bool) -> None:
        if self._compact == compact:
            return
        self._compact = bool(compact)
        self._sync_ui_state(force=True)
        self.updateGeometry()
        self.update()

    def refresh_responsive(self) -> None:
        if not self._collapsed:
            h = self._target_height()
            self.setMinimumHeight(h)
            self.setMaximumHeight(h)
            self.resize(max(self.width(), self.sizeHint().width()), h)
        self.updateGeometry()
        self.update()

    def set_collapsed(self, collapsed: bool) -> None:
        self._collapsed = collapsed
        if collapsed:
            self.setFixedSize(self.COLLAPSED_SIZE, self.COLLAPSED_SIZE)
        else:
            h = self._target_height()
            self.setMinimumSize(0, h)
            self.setMaximumSize(16777215, h)
            self.resize(max(self.sizeHint().width(), self.minimumWidth()), h)
        self._sync_ui_state(force=True)
        self.updateGeometry()
        self.update()

    def is_loading(self) -> bool:
        return self._loading

    def is_success(self) -> bool:
        return self._success

    def set_loading(self, loading: bool) -> None:
        if loading == self._loading:
            return
        self._loading = loading
        if loading:
            self._success_timer.stop()
            self._success = False
        self.setAccessibleName(self._loading_label if loading else self._label)
        self.setCursor(Qt.CursorShape.BusyCursor if loading else Qt.CursorShape.PointingHandCursor)
        if loading:
            self._spin_anim.start()
        else:
            self._spin_anim.stop()
        self._sync_ui_state()
        self.updateGeometry()
        self.update()

    def set_success(self, success: bool, label: str = "Organized!", auto_reset_ms: int = 1600) -> None:
        """Enter or exit the transient ``success`` pill state after action completion."""
        self._success_timer.stop()
        self._success = bool(success)
        if success:
            self._loading = False
            self._spin_anim.stop()
            self._success_label = label or "Organized!"
            self.setAccessibleName(self._success_label)
            self.setCursor(Qt.CursorShape.PointingHandCursor)
            if auto_reset_ms > 0:
                self._success_timer.start(int(auto_reset_ms))
        else:
            self.setAccessibleName(self._loading_label if self._loading else self._label)
        self._sync_ui_state()
        self.updateGeometry()
        self.update()

    # ---- animation plumbing -----------------------------------------
    def _set_t(self, attr: str, value) -> None:
        setattr(self, attr, float(value))
        self._sync_ui_state()
        self.update()

    def _animate(self, anim: QVariantAnimation, current: float, target: float) -> None:
        anim.stop()
        anim.setStartValue(current)
        anim.setEndValue(target)
        anim.start()

    # ---- events -----------------------------------------------------
    def enterEvent(self, event) -> None:  # noqa: N802
        self._hovered = True
        self._animate(self._hover_anim, self._hover_t, 1.0)
        self._sync_ui_state()
        super().enterEvent(event)

    def leaveEvent(self, event) -> None:  # noqa: N802
        self._hovered = False
        self._animate(self._hover_anim, self._hover_t, 0.0)
        self._animate(self._press_anim, self._press_t, 0.0)
        self._sync_ui_state()
        super().leaveEvent(event)

    def mousePressEvent(self, event) -> None:  # noqa: N802
        if self._loading:
            event.accept()
            return
        # Pointer interaction hides the keyboard focus ring (focus-visible semantics)
        self._focus_visible = False
        self._force_focus_preview = False
        self._animate(self._press_anim, self._press_t, 1.0)
        self._sync_ui_state()
        super().mousePressEvent(event)

    def mouseReleaseEvent(self, event) -> None:  # noqa: N802
        self._animate(self._press_anim, self._press_t, 0.0)
        self._sync_ui_state()
        if self._loading:
            event.accept()
            return
        super().mouseReleaseEvent(event)

    def keyPressEvent(self, event) -> None:  # noqa: N802
        if self._loading and event.key() in (Qt.Key.Key_Space, Qt.Key.Key_Return, Qt.Key.Key_Enter):
            event.accept()
            return
        if event.key() in (Qt.Key.Key_Return, Qt.Key.Key_Enter):
            self.click()
            event.accept()
            return
        super().keyPressEvent(event)

    def focusInEvent(self, event) -> None:  # noqa: N802
        self._focus_visible = event.reason() in (
            Qt.FocusReason.TabFocusReason,
            Qt.FocusReason.BacktabFocusReason,
            Qt.FocusReason.ShortcutFocusReason,
        )
        self._sync_ui_state()
        self.update()
        super().focusInEvent(event)

    def focusOutEvent(self, event) -> None:  # noqa: N802
        self._focus_visible = False
        self._force_focus_preview = False
        self._sync_ui_state()
        self.update()
        super().focusOutEvent(event)

    def changeEvent(self, event) -> None:  # noqa: N802
        if event.type() == QEvent.Type.EnabledChange:
            self._sync_ui_state()
            self.update()
        super().changeEvent(event)

    def hideEvent(self, event) -> None:  # noqa: N802
        self._spin_anim.stop()
        self._success_timer.stop()
        super().hideEvent(event)

    def showEvent(self, event) -> None:  # noqa: N802
        if self._loading:
            self._spin_anim.start()
        super().showEvent(event)

    def sizeHint(self) -> QSize:  # noqa: N802
        if self._collapsed:
            return QSize(self.COLLAPSED_SIZE, self.COLLAPSED_SIZE)
        h = self._target_height()
        f = QFont(self.font())
        f.setPixelSize(max(12, int(round(13 * (h / float(self.EXPANDED_HEIGHT))))))
        f.setWeight(QFont.Weight.DemiBold)
        fm = QFontMetrics(f)
        max_text_w = max(
            fm.horizontalAdvance(self._label),
            fm.horizontalAdvance(self._loading_label),
            fm.horizontalAdvance(self._success_label),
        )
        # Keep symmetric clearance for the circular hover/loading badge so centered text never clips
        side_clearance = 54 if not self._compact else 44
        min_w = 148 if not self._compact else 124
        return QSize(max(min_w, max_text_w + side_clearance), h)

    # ---- painting ---------------------------------------------------
    def _is_dark(self) -> bool:
        return QColor(self._palette.bg_surface).lightnessF() < 0.45

    def _colors(self):
        dark = self._is_dark()
        pal = self._palette
        rest = QColor(getattr(pal, "accent", "#007AFF"))
        hover = QColor(getattr(pal, "accent_hover", "#0066D6"))
        pressed = QColor(hover).darker(112)
        focus = QColor(getattr(pal, "accent_hover", "#409CFF"))
        loading = QColor("#1FBFA8")
        success = QColor(getattr(pal, "success_bg", "#E8F7EF"))
        on_accent = QColor(getattr(pal, "accent_text_on", "#FFFFFF"))

        if not self.isEnabled():
            fill = QColor(getattr(pal, "bg_input", "#DCE2EA"))
            fg = QColor(getattr(pal, "text_muted", "#94A3B8"))
            return fill, fg

        if self._loading:
            return loading, QColor("#FFFFFF")
        if self._success:
            return success, QColor(getattr(pal, "success", "#0B7A4B"))

        fg = on_accent
        fill = _mix(rest, hover, self._hover_t)
        if (self._focus_visible and self.hasFocus()) or self._force_focus_preview:
            fill = focus
            fg = on_accent
        if self._press_t > 0.0:
            fill = _mix(fill, pressed, self._press_t)
            fg = on_accent
        return fill, fg

    def _draw_diamond_icon(self, p: QPainter, center: QPoint, color: QColor, size: float = 9.0) -> None:
        r = size / 2.0
        pts = [
            QPoint(int(center.x()), int(center.y() - r)),
            QPoint(int(center.x() + r), int(center.y())),
            QPoint(int(center.x()), int(center.y() + r)),
            QPoint(int(center.x() - r), int(center.y())),
        ]
        p.save()
        p.setPen(QPen(color, 1.4, Qt.PenStyle.SolidLine, Qt.PenCapStyle.RoundCap, Qt.PenJoinStyle.RoundJoin))
        p.setBrush(Qt.BrushStyle.NoBrush)
        p.drawPolygon(pts)
        p.restore()

    def _draw_down_arrow(self, p: QPainter, rect: QRectF, color: QColor) -> None:
        cx, cy = rect.center().x(), rect.center().y()
        arm = rect.width() * 0.22
        stem_top = cy - rect.height() * 0.22
        stem_bot = cy + rect.height() * 0.22
        p.save()
        p.setPen(QPen(color, 1.6, Qt.PenStyle.SolidLine, Qt.PenCapStyle.RoundCap, Qt.PenJoinStyle.RoundJoin))
        p.drawLine(int(round(cx)), int(round(stem_top)), int(round(cx)), int(round(stem_bot)))
        p.drawLine(int(round(cx - arm)), int(round(stem_bot - arm)), int(round(cx)), int(round(stem_bot)))
        p.drawLine(int(round(cx + arm)), int(round(stem_bot - arm)), int(round(cx)), int(round(stem_bot)))
        p.restore()

    def paintEvent(self, event) -> None:  # noqa: N802
        p = QPainter(self)
        p.setRenderHint(QPainter.RenderHint.Antialiasing)
        fill, fg = self._colors()
        dark = self._is_dark()
        state = self.ui_state()

        outer = QRectF(self.rect()).adjusted(0.75, 0.75, -0.75, -0.75)
        focus_active = self.isEnabled() and not self._loading and not self._success and (
            (self._focus_visible and self.hasFocus()) or self._force_focus_preview
        )
        # Subtle press compression (≈2%), centred.
        squeeze = 0.02 * self._press_t
        inset = 2.0 if focus_active else 0.0
        body = outer.adjusted(inset, inset, -inset, -inset)
        body = body.adjusted(
            body.width() * squeeze / 2,
            body.height() * squeeze / 2,
            -body.width() * squeeze / 2,
            -body.height() * squeeze / 2,
        )
        os_style = getattr(self._palette, "os_style", "macos")
        if self._collapsed:
            radius = body.height() / 2.0
        elif os_style == "windows":
            radius = 4.0
        elif os_style == "linux":
            radius = 9.0
        else:
            radius = 8.0

        # Outer halo ring on keyboard focus, in the current OS accent.
        if focus_active:
            ring = QColor(getattr(self._palette, "accent", "#007AFF"))
            ring.setAlpha(155)
            p.setPen(QPen(ring, 2.0))
            p.setBrush(Qt.BrushStyle.NoBrush)
            p.drawRoundedRect(outer, radius if not self._collapsed else outer.height() / 2.0, radius if not self._collapsed else outer.height() / 2.0)

        # Pill fill (subtle vertical depth gradient on rest/hover/loading)
        path = QPainterPath()
        path.addRoundedRect(body, radius, radius)
        if self._loading and self.isEnabled():
            grad = QLinearGradient(body.topLeft(), body.bottomRight())
            grad.setColorAt(0.0, QColor("#25C7B0"))
            grad.setColorAt(1.0, QColor("#17AE98"))
            p.fillPath(path, grad)
        elif focus_active:
            grad = QLinearGradient(body.topLeft(), body.bottomRight())
            accent = QColor(getattr(self._palette, "accent_hover", "#409CFF"))
            grad.setColorAt(0.0, accent.lighter(108))
            grad.setColorAt(1.0, accent)
            p.fillPath(path, grad)
        else:
            grad = QLinearGradient(body.topLeft(), body.bottomLeft())
            top_c = fill.lighter(104) if not dark else fill.lighter(108)
            grad.setColorAt(0.0, top_c)
            grad.setColorAt(1.0, fill)
            p.fillPath(path, grad)

        # Crisp state border
        if not self.isEnabled():
            border_c = QColor("#252D3D" if dark else "#CFD7E2")
            border_w = 1.0
        elif self._loading:
            border_c = QColor("#149B87")
            border_w = 1.0
        elif self._success:
            border_c = QColor("#34D399" if dark else "#86EFAC")
            border_w = 1.25
        elif self._press_t > 0.35:
            border_c = QColor(getattr(self._palette, "accent_hover", "#0066D6"))
            border_w = 1.5
        elif focus_active:
            border_c = QColor(getattr(self._palette, "accent", "#007AFF"))
            border_w = 1.2
        elif self._hover_t > 0.35:
            border_c = QColor(getattr(self._palette, "accent_hover", "#409CFF"))
            border_w = 1.2
        else:
            border_c = QColor(getattr(self._palette, "accent", "#007AFF"))
            border_w = 1.0

        p.setPen(QPen(border_c, border_w))
        p.setBrush(Qt.BrushStyle.NoBrush)
        p.drawRoundedRect(body, radius, radius)

        # Hairline inner highlight for frosted elevation
        if self.isEnabled() and not self._loading:
            p.save()
            p.setClipPath(path)
            p.setPen(QPen(QColor(255, 255, 255, 36 if dark else 150), 1.0))
            p.drawLine(
                QPoint(int(body.left() + radius * 0.6), int(body.top()) + 1),
                QPoint(int(body.right() - radius * 0.6), int(body.top()) + 1),
            )
            p.restore()

        font = QFont(self.font())
        px = max(12, int(round(13 * (body.height() / float(self.EXPANDED_HEIGHT)))))
        font.setPixelSize(px)
        font.setWeight(QFont.Weight.DemiBold)
        p.setFont(font)

        if self._collapsed:
            glyph = 18
            glyph_rect = QRectF(body.center().x() - glyph / 2.0, body.center().y() - glyph / 2.0, glyph, glyph)
            if self._loading:
                r = glyph_rect.adjusted(1.5, 1.5, -1.5, -1.5)
                track = QColor(fg)
                track.setAlpha(70)
                p.setPen(QPen(track, 2.0))
                p.drawEllipse(r)
                p.setPen(QPen(fg, 2.0, Qt.PenStyle.SolidLine, Qt.PenCapStyle.RoundCap))
                p.drawArc(r, int(-self._spin * 16), int(105 * 16))
            elif self._success:
                pm = render_svg_pixmap("check", color="#10B981" if not dark else "#34D399", size=glyph)
                p.drawPixmap(glyph_rect.toRect(), pm)
            else:
                pm = render_svg_pixmap(self._icon_name, color=fg.name(), size=glyph)
                p.drawPixmap(glyph_rect.toRect(), pm)
            p.end()
            return

        # Expanded 6-state typography + accessory geometry matching design language
        badge_d = max(22.0, body.height() - 10.0)
        badge_rect = QRectF(
            body.right() - badge_d - 5.0,
            body.center().y() - badge_d / 2.0,
            badge_d,
            badge_d,
        )

        if self._loading:
            text = self._loading_label
            text_zone = body.adjusted(12.0, 0.0, -(badge_d + 10.0), 0.0)
            p.setPen(fg)
            p.drawText(text_zone, int(Qt.AlignmentFlag.AlignVCenter | Qt.AlignmentFlag.AlignCenter), text)

            # White circular right badge with spinner arc + downward arrow
            p.setPen(Qt.PenStyle.NoPen)
            p.setBrush(QColor("#FFFFFF"))
            p.drawEllipse(badge_rect)
            spin_r = badge_rect.adjusted(2.5, 2.5, -2.5, -2.5)
            p.setPen(QPen(QColor(15, 157, 138, 55), 1.6))
            p.drawEllipse(spin_r)
            p.setPen(QPen(QColor("#0F9D8A"), 1.8, Qt.PenStyle.SolidLine, Qt.PenCapStyle.RoundCap))
            p.drawArc(spin_r, int(-self._spin * 16), int(100 * 16))
            self._draw_down_arrow(p, badge_rect, QColor("#0F9D8A"))
        elif self._success:
            text = self._success_label
            glyph = 15
            gap = 7
            tw = p.fontMetrics().horizontalAdvance(text)
            total_w = glyph + gap + tw
            x0 = body.center().x() - total_w / 2.0
            pm = render_svg_pixmap("check", color="#10B981" if not dark else "#34D399", size=glyph)
            p.drawPixmap(QRectF(x0, body.center().y() - glyph / 2.0, glyph, glyph).toRect(), pm)
            p.setPen(fg)
            p.drawText(
                QRectF(x0 + glyph + gap, body.top(), tw + 4, body.height()),
                int(Qt.AlignmentFlag.AlignVCenter | Qt.AlignmentFlag.AlignLeft),
                text,
            )
        elif self._press_t > 0.35 and not focus_active:
            # Pressed state: centered text flanked by left & right crisp icons
            text = self._label
            icon_s = 14
            side_pad = 13.0
            icon_c = fg.name()
            left_pm = render_svg_pixmap(self._icon_name, color=icon_c, size=icon_s)
            right_pm = render_svg_pixmap("downloads", color=icon_c, size=icon_s)
            p.drawPixmap(QRectF(body.left() + side_pad, body.center().y() - icon_s / 2.0, icon_s, icon_s).toRect(), left_pm)
            p.drawPixmap(QRectF(body.right() - side_pad - icon_s, body.center().y() - icon_s / 2.0, icon_s, icon_s).toRect(), right_pm)
            p.setPen(fg)
            p.drawText(
                body.adjusted(side_pad + icon_s + 4.0, 0.0, -(side_pad + icon_s + 4.0), 0.0),
                int(Qt.AlignmentFlag.AlignVCenter | Qt.AlignmentFlag.AlignCenter),
                text,
            )
        elif state == "hover" or (self._hover_t > 0.12 and not focus_active and self.isEnabled()):
            # Hover state: centered label + sliding/fading circular right badge with diamond glyph
            text = self._label
            alpha_t = max(0.0, min(1.0, self._hover_t if self._hover_t > 0.12 else 1.0))
            text_zone = body.adjusted(10.0, 0.0, -(badge_d * alpha_t + 8.0), 0.0)
            p.setPen(fg)
            p.drawText(text_zone, int(Qt.AlignmentFlag.AlignVCenter | Qt.AlignmentFlag.AlignCenter), text)

            p.save()
            p.setOpacity(alpha_t)
            badge_bg = QColor("#151C2B" if dark else "#FFFFFF")
            p.setPen(QPen(QColor("#3E4C66" if dark else "#D8E0EB"), 1.0))
            p.setBrush(badge_bg)
            p.drawEllipse(badge_rect)
            self._draw_diamond_icon(p, badge_rect.center().toPoint(), QColor("#E2E8F0" if dark else "#334155"), size=8.5)
            p.restore()
        else:
            # Default / Focus / Disabled: crisp centered label
            p.setPen(fg)
            p.drawText(
                body.adjusted(12.0, 0.0, -12.0, 0.0),
                int(Qt.AlignmentFlag.AlignVCenter | Qt.AlignmentFlag.AlignCenter),
                self._label,
            )

        p.end()


PillActionButton = PrimaryActionButton


class FloatingDropdownPopup(QFrame):
    """Floating rounded dropdown card with soft ambient shadow, smooth fade, and clean list items."""

    item_selected = Signal(int, object)
    closed = Signal()

    def __init__(self, palette: Palette, compact: bool = False, parent: Optional[QWidget] = None) -> None:
        super().__init__(
            parent,
            Qt.WindowType.Popup
            | Qt.WindowType.FramelessWindowHint
            | Qt.WindowType.NoDropShadowWindowHint,
        )
        self._palette = palette
        self._compact = compact
        self._items: List[Tuple[str, Any]] = []
        self._row_to_item_idx: Dict[int, int] = {}
        self._header_texts: List[str] = []
        self.setAttribute(Qt.WidgetAttribute.WA_TranslucentBackground)

        outer = QVBoxLayout(self)
        outer.setContentsMargins(10, 4, 10, 14)
        outer.setSpacing(0)

        self.card = QFrame()
        self.card.setObjectName("FloatingDropdownCard")
        shadow = QGraphicsDropShadowEffect(self.card)
        shadow.setBlurRadius(26)
        shadow.setOffset(0, 7)
        self._shadow = shadow
        self.card.setGraphicsEffect(shadow)

        card_lay = QVBoxLayout(self.card)
        card_lay.setContentsMargins(6, 6, 6, 6)
        card_lay.setSpacing(0)

        self.list_view = QListWidget(self.card)
        self.list_view.setObjectName("FloatingDropdownList")
        self.list_view.setFrameShape(QFrame.Shape.NoFrame)
        self.list_view.setHorizontalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOff)
        self.list_view.setMouseTracking(True)
        self.list_view.setSpacing(2)
        self.list_view.setIconSize(QSize(16, 16))
        self.list_view.itemClicked.connect(self._on_item_clicked)
        self.list_view.itemActivated.connect(self._on_item_clicked)
        card_lay.addWidget(self.list_view)
        outer.addWidget(self.card)

        self.setWindowOpacity(0.0)
        self._fade = QPropertyAnimation(self, b"windowOpacity", self)
        self._fade.setDuration(140)
        self._fade.setStartValue(0.0)
        self._fade.setEndValue(1.0)
        self._fade.setEasingCurve(QEasingCurve.Type.OutCubic)

        self.apply_palette(palette)

    def apply_palette(self, palette: Palette) -> None:
        self._palette = palette
        dark = palette.name == "dark"
        shadow_col = QColor(0, 0, 0, 115) if dark else QColor(99, 102, 241, 42)
        self._shadow.setColor(shadow_col)
        hover_bg = "#252A38" if dark else "#F4F2FF"
        sel_bg = palette.bg_pill_active
        sel_fg = palette.text_pill_active
        border = palette.border if dark else "#ECEAF6"
        row_h = 30 if self._compact else 38
        font_px = 12 if self._compact else 13
        self.card.setStyleSheet(
            f"#FloatingDropdownCard {{ background-color: {palette.bg_surface}; "
            f"border: 1px solid {border}; border-radius: 14px; }}"
        )
        self.list_view.setStyleSheet(
            f"QListWidget {{ background-color: {palette.bg_surface}; color: {palette.text_primary}; "
            f"border: none; outline: none; font-size: {font_px}px; font-weight: 500; }} "
            f"QListWidget::item {{ padding: 0px 12px; "
            f"height: {row_h}px; border-radius: 9px; margin: 0px; }} "
            f"QListWidget::item:hover {{ background-color: {hover_bg}; }} "
            f"QListWidget::item:selected {{ background-color: {sel_bg}; color: {sel_fg}; font-weight: 600; }}"
            "QScrollBar:vertical { width: 6px; background: transparent; margin: 4px 0px; } "
            "QScrollBar::handle:vertical { background: rgba(128,128,128,0.4); border-radius: 3px; min-height: 24px; } "
            "QScrollBar::add-line:vertical, QScrollBar::sub-line:vertical { height: 0px; } "
            "QScrollBar::add-page:vertical, QScrollBar::sub-page:vertical { background: transparent; }"
        )

    def clear_items(self) -> None:
        self._header_texts.clear()
        self._items.clear()
        self._row_to_item_idx.clear()
        self.list_view.clear()

    def add_option(
        self,
        text: str,
        userData: Any = None,  # noqa: N803
        icon: Optional[QIcon] = None,
        selected: bool = False,
        checked: Optional[bool] = None,
        destructive: bool = False,
        tooltip: str = "",
        enabled: bool = True,
    ) -> None:
        """Add a selectable row.

        ``checked`` shows a leading checkmark (True) or aligned blank space (False) for
        lists where several groups each have a current value. ``destructive`` tints the
        row red for actions such as "Move to Trash…".
        """
        idx = len(self._items)
        self._items.append((text, userData))
        lvi = QListWidgetItem(text)
        if checked is not None:
            check_col = self._palette.text_pill_active
            icon = render_svg_icon("check" if checked else "blank", color=check_col, size=16)
        if icon is not None and not icon.isNull():
            lvi.setIcon(icon)
        if destructive:
            lvi.setForeground(QColor(self._danger_color()))
            lvi.setData(Qt.ItemDataRole.UserRole + 1, "destructive")
        if tooltip:
            lvi.setToolTip(tooltip)
        if not enabled:
            lvi.setFlags(Qt.ItemFlag.NoItemFlags)  # greyed, skipped by keyboard and clicks
            lvi.setForeground(QColor(self._palette.text_muted))
        row_h = 30 if self._compact else 38
        lvi.setSizeHint(QSize(0, row_h))
        row = self.list_view.count()
        self._row_to_item_idx[row] = idx
        self.list_view.addItem(lvi)
        if selected:
            self.list_view.setCurrentRow(row)

    def add_action(
        self,
        text: str,
        callback: Callable[[], None],
        enabled: bool = True,
        destructive: bool = False,
        icon: Optional[QIcon] = None,
        tooltip: str = "",
    ) -> None:
        """A command row: ``callback`` runs after the popup closes."""
        self.add_option(
            text, userData=callback, icon=icon, enabled=enabled, destructive=destructive, tooltip=tooltip
        )

    def _danger_color(self) -> str:
        return "#F28B82" if self._palette.name == "dark" else "#D93025"

    def add_header(self, text: str) -> None:
        """Non-selectable group label (replaces nested submenus with one flat list)."""
        item = QListWidgetItem()
        item.setFlags(Qt.ItemFlag.NoItemFlags)
        item.setSizeHint(QSize(0, 26))
        lbl = QLabel(text.upper())
        lbl.setStyleSheet(
            f"color: {self._palette.text_muted}; font-size: 10.5px; font-weight: 600; "
            "letter-spacing: 0.6px; background: transparent; padding: 8px 12px 0px 12px;"
        )
        self.list_view.addItem(item)
        self.list_view.setItemWidget(item, lbl)
        self._header_texts.append(text.upper())

    def popup_at(self, global_pos: QPoint, min_width: int = 220) -> None:
        """Open at a pointer position (context-triggered lists), kept on screen."""
        self._layout_and_show(global_pos, anchor_w=min_width, anchor_h=0, screen_hint=None)

    def add_separator(self) -> None:
        sep_item = QListWidgetItem()
        sep_item.setFlags(Qt.ItemFlag.NoItemFlags)
        sep_item.setSizeHint(QSize(0, 9))
        holder = QWidget()
        holder.setStyleSheet("background: transparent;")
        hlay = QVBoxLayout(holder)
        hlay.setContentsMargins(8, 4, 8, 4)
        hlay.setSpacing(0)
        line = QFrame()
        line.setFixedHeight(1)
        col = self._palette.border if self._palette.name == "dark" else "#ECEAF6"
        line.setStyleSheet(f"background-color: {col}; border: none;")
        hlay.addWidget(line)
        self.list_view.addItem(sep_item)
        self.list_view.setItemWidget(sep_item, holder)

    def option_values(self) -> List[Any]:
        return [d for _t, d in self._items]

    def set_items(self, items: List[Tuple[str, Any]], selected_index: int = -1) -> None:
        self.clear_items()
        for idx, (text, data) in enumerate(items):
            self.add_option(text, userData=data, selected=(idx == selected_index))

    def _on_item_clicked(self, item: QListWidgetItem) -> None:
        row = self.list_view.row(item)
        idx = self._row_to_item_idx.get(row, -1)
        if 0 <= idx < len(self._items):
            if not (item.flags() & Qt.ItemFlag.ItemIsEnabled):
                return
            self.hide()
            data = self._items[idx][1]
            self.item_selected.emit(idx, data)
            if callable(data):
                data()

    def keyPressEvent(self, event) -> None:  # noqa: N802
        if event.key() == Qt.Key.Key_Escape:
            self.hide()
            event.accept()
            return
        if event.key() in (Qt.Key.Key_Return, Qt.Key.Key_Enter):
            cur = self.list_view.currentItem()
            if cur is not None:
                self._on_item_clicked(cur)
                event.accept()
                return
        super().keyPressEvent(event)

    def hideEvent(self, event) -> None:  # noqa: N802
        super().hideEvent(event)
        self.closed.emit()

    def popup_below(self, anchor: QWidget, min_width: int = 0) -> None:
        below = anchor.mapToGlobal(QPoint(0, anchor.height() + 6))
        self._layout_and_show(
            below,
            anchor_w=max(anchor.width(), min_width),
            anchor_h=anchor.height(),
            screen_hint=anchor,
        )

    def _layout_and_show(self, below: QPoint, anchor_w: int, anchor_h: int, screen_hint: Optional[QWidget]) -> None:
        row_h = 30 if self._compact else 38
        total_h = 0
        has_icons = False
        for i in range(self.list_view.count()):
            it = self.list_view.item(i)
            # QListWidget spacing pads both sides of every row
            total_h += (it.sizeHint().height() or row_h) + 2 * self.list_view.spacing()
            if not it.icon().isNull():
                has_icons = True
        # Grow to fit (up to most of the screen) instead of scrolling a short list
        scr = (screen_hint.screen() if screen_hint is not None else None) or QApplication.screenAt(below) \
            or QApplication.primaryScreen()
        cap = min(560, int(scr.availableGeometry().height() * 0.7)) if scr is not None else 420
        list_h = min(max(row_h, total_h + 4), cap)
        self.list_view.setFixedHeight(list_h)

        # Card width covers trigger or longest label (+ optional icon) comfortably
        fm = self.list_view.fontMetrics()
        max_txt = max((fm.horizontalAdvance(t) for t, _d in self._items), default=80)
        if self._header_texts:
            hf = QFont(self.list_view.font())
            hf.setPixelSize(11)
            hf.setWeight(QFont.Weight.DemiBold)
            hf.setLetterSpacing(QFont.SpacingType.AbsoluteSpacing, 0.6)
            hfm = QFontMetrics(hf)
            header_w = max(hfm.horizontalAdvance(h) for h in self._header_texts)
        else:
            header_w = 0
        pad_w = 72 if has_icons else 48
        # header label: 12px padding each side, list spacing, card insets and scroll gutter
        card_w = max(anchor_w, max_txt + pad_w, header_w + 72)
        outer_w = card_w + 20
        outer_h = list_h + 12 + 20
        self.setFixedSize(outer_w, outer_h)

        screen = (screen_hint.screen() if screen_hint is not None else None) or QApplication.screenAt(below) \
            or QApplication.primaryScreen()
        x = below.x() - 10
        y = below.y() - 4
        if screen is not None:
            avail = screen.availableGeometry()
            if y + outer_h > avail.bottom():
                above_y = below.y() - 6 - anchor_h - outer_h + 8
                if above_y >= avail.top():
                    y = above_y
                else:
                    y = max(avail.top(), avail.bottom() - outer_h)
            x = max(avail.left(), min(x, avail.right() - outer_w))

        self.move(x, y)
        self.setWindowOpacity(0.0)
        self.show()
        self.list_view.setFocus()
        self._fade.stop()
        self._fade.start()


def populate_move_destinations(
    popup: "FloatingDropdownPopup",
    move_targets: List[Tuple[str, List[str]]],
    current_category: Optional[str] = None,
    current_subcategory: Optional[str] = None,
    include_trash: bool = False,
) -> None:
    """Fill ``popup`` with move destinations as one flat, scannable list.

    Categories without subfolders are options; categories with subfolders become a
    header followed by their subfolders (no nested submenus). The current location is
    checkmarked. Selected data is ("move", category, subfolder|None) or ("trash",).
    """
    popup.clear_items()
    flat = [(c, subs) for c, subs in move_targets if not subs]
    grouped = [(c, subs) for c, subs in move_targets if subs]
    has_current = current_category is not None
    for cat, _subs in flat:
        is_cur = has_current and cat == current_category and not current_subcategory
        popup.add_option(cat, userData=("move", cat, None), checked=is_cur if has_current else None)
    for cat, subs in grouped:
        popup.add_header(cat)
        for sub in subs:
            is_cur = has_current and cat == current_category and sub == current_subcategory
            popup.add_option(
                sub,
                userData=("move", cat, sub),
                checked=is_cur if has_current else None,
                tooltip=f"{cat} / {sub}",
            )
    if include_trash:
        popup.add_separator()
        popup.add_option(
            "Move to Trash…",
            userData=("trash",),
            icon=render_svg_icon("trash", color=popup._danger_color(), size=16),
            destructive=True,
        )


class ModernDropdown(QWidget):
    """Floating rounded dropdown selector with animated chevron and QComboBox-compatible API."""

    currentIndexChanged = Signal(int)
    activated = Signal(int)

    def __init__(
        self,
        palette: Palette,
        placeholder: str = "Select option",
        compact: bool = False,
        parent: Optional[QWidget] = None,
    ) -> None:
        super().__init__(parent)
        self._palette = palette
        self._placeholder = placeholder
        self._compact = compact
        self._items: List[Tuple[str, Any]] = []
        self._current_index: int = -1
        self._is_open = False
        self._hovered = False
        self._focus_visible = False
        self._chevron_angle = 0.0  # 0 = down, 180 = up (open)

        h = 28 if compact else 36
        self.setFixedHeight(h)
        self.setCursor(Qt.CursorShape.PointingHandCursor)
        self.setFocusPolicy(Qt.FocusPolicy.StrongFocus)
        self.setAttribute(Qt.WidgetAttribute.WA_Hover, True)
        self.setSizePolicy(QSizePolicy.Policy.Preferred, QSizePolicy.Policy.Fixed)

        self._popup = FloatingDropdownPopup(palette, compact=compact, parent=self)
        self._popup.item_selected.connect(self._on_popup_selected)
        self._popup.closed.connect(self._on_popup_closed)

        self._chevron_anim = QVariantAnimation(self, duration=160, easingCurve=QEasingCurve.Type.OutCubic)
        self._chevron_anim.valueChanged.connect(self._set_chevron_angle)

        # Paint a crisp hairline shadow edge in paintEvent rather than QGraphicsDropShadowEffect,
        # avoiding per-dropdown offscreen CPU blur buffers that stall scrolling & tab switches on Windows.
        self._trigger_shadow = None
        self.apply_palette(palette)

    # ---- QComboBox-compatible API -----------------------------------
    def addItem(self, text: str, userData: Any = None) -> None:  # noqa: N802, N803
        self._items.append((text, userData))
        if self._current_index == -1 and len(self._items) == 1:
            self._current_index = 0
            self.setAccessibleName(text)
        self.update()
        self.updateGeometry()

    def addItems(self, texts: List[str]) -> None:  # noqa: N802
        for t in texts:
            self.addItem(t)

    def clear(self) -> None:
        self._items.clear()
        self._current_index = -1
        self._popup.set_items([], -1)
        self.update()

    def count(self) -> int:
        return len(self._items)

    def currentIndex(self) -> int:  # noqa: N802
        return self._current_index

    def setCurrentIndex(self, index: int) -> None:  # noqa: N802
        if index < -1 or index >= len(self._items):
            return
        if index == self._current_index:
            return
        self._current_index = index
        self.setAccessibleName(self.currentText() or self._placeholder)
        self.update()
        self.currentIndexChanged.emit(index)

    def currentData(self) -> Any:  # noqa: N802
        if 0 <= self._current_index < len(self._items):
            return self._items[self._current_index][1]
        return None

    def currentText(self) -> str:  # noqa: N802
        if 0 <= self._current_index < len(self._items):
            return self._items[self._current_index][0]
        return ""

    def findData(self, data: Any) -> int:  # noqa: N802
        for i, (_t, d) in enumerate(self._items):
            if d == data:
                return i
        return -1

    def itemData(self, index: int) -> Any:  # noqa: N802
        if 0 <= index < len(self._items):
            return self._items[index][1]
        return None

    def itemText(self, index: int) -> str:  # noqa: N802
        if 0 <= index < len(self._items):
            return self._items[index][0]
        return ""

    def setPlaceholderText(self, text: str) -> None:  # noqa: N802
        self._placeholder = text
        self.update()

    def view(self) -> QListWidget:
        """Expose underlying popup list view for palette/style inspection."""
        return self._popup.list_view

    def isOpen(self) -> bool:  # noqa: N802
        return self._is_open

    def apply_palette(self, palette: Palette) -> None:
        self._palette = palette
        self._popup.apply_palette(palette)
        self.update()

    def sizeHint(self) -> QSize:  # noqa: N802
        h = 28 if self._compact else 36
        fm = self.fontMetrics()
        max_w = max((fm.horizontalAdvance(t) for t, _d in self._items), default=80)
        return QSize(max(max_w + 48, 72 if self._compact else 160), h)

    # ---- Popup & Animation ------------------------------------------
    def _set_chevron_angle(self, val) -> None:
        self._chevron_angle = float(val)
        self.update()

    def _animate_chevron(self, target: float) -> None:
        self._chevron_anim.stop()
        self._chevron_anim.setStartValue(self._chevron_angle)
        self._chevron_anim.setEndValue(target)
        self._chevron_anim.start()

    def showPopup(self) -> None:  # noqa: N802
        if not self._items:
            return
        self._popup.set_items(self._items, self._current_index)
        self._is_open = True
        self._animate_chevron(180.0)
        self._popup.popup_below(self, min_width=140 if self._compact else 180)
        self.update()

    def hidePopup(self) -> None:  # noqa: N802
        self._popup.hide()

    def _on_popup_selected(self, idx: int, _data: Any) -> None:
        changed = idx != self._current_index
        self._current_index = idx
        self.setAccessibleName(self.currentText() or self._placeholder)
        self.update()
        if changed:
            self.currentIndexChanged.emit(idx)
        self.activated.emit(idx)

    def _on_popup_closed(self) -> None:
        self._is_open = False
        self._animate_chevron(0.0)
        self.update()

    # ---- Events & Painting ------------------------------------------
    def enterEvent(self, event) -> None:  # noqa: N802
        self._hovered = True
        self.update()
        super().enterEvent(event)

    def leaveEvent(self, event) -> None:  # noqa: N802
        self._hovered = False
        self.update()
        super().leaveEvent(event)

    def mousePressEvent(self, event: QMouseEvent) -> None:  # noqa: N802
        if event.button() == Qt.MouseButton.LeftButton:
            self._focus_visible = False
            if self._is_open:
                self.hidePopup()
            else:
                self.showPopup()
            event.accept()
            return
        super().mousePressEvent(event)

    def keyPressEvent(self, event) -> None:  # noqa: N802
        if event.key() in (Qt.Key.Key_Space, Qt.Key.Key_Return, Qt.Key.Key_Enter, Qt.Key.Key_Down):
            self.showPopup()
            event.accept()
            return
        super().keyPressEvent(event)

    def focusInEvent(self, event) -> None:  # noqa: N802
        self._focus_visible = event.reason() in (
            Qt.FocusReason.TabFocusReason,
            Qt.FocusReason.BacktabFocusReason,
            Qt.FocusReason.ShortcutFocusReason,
        )
        self.update()
        super().focusInEvent(event)

    def focusOutEvent(self, event) -> None:  # noqa: N802
        self._focus_visible = False
        self.update()
        super().focusOutEvent(event)

    def paintEvent(self, _event) -> None:  # noqa: N802
        p = QPainter(self)
        p.setRenderHint(QPainter.RenderHint.Antialiasing)
        dark = self._palette.name == "dark"
        radius = 9.0 if self._compact else 12.0
        rect = QRectF(self.rect()).adjusted(0.75, 0.75, -0.75, -0.75)

        bg = QColor(self._palette.bg_surface)
        if self._hovered and not self._is_open:
            bg = QColor("#1E222D" if dark else "#FCFCFF")

        chevron_col = QColor("#A78BFA" if dark else "#7C5CFC")
        if self._is_open or self._focus_visible:
            border_col = chevron_col
        elif self._hovered:
            border_col = QColor("#3A4154" if dark else "#D6D2F0")
        else:
            border_col = QColor(self._palette.border if dark else "#EAE8F4")

        path = QPainterPath()
        path.addRoundedRect(rect, radius, radius)
        # Subtle bottom rim in place of expensive QGraphicsDropShadowEffect offscreen blur
        rim_col = QColor(0, 0, 0, 55 if dark else 16)
        p.setPen(QPen(rim_col, 1.0))
        p.drawRoundedRect(rect.translated(0.0, 1.0), radius, radius)
        p.fillPath(path, bg)
        p.setPen(QPen(border_col, 1.3 if self._is_open else 1.0))
        p.drawPath(path)

        # Label text or placeholder
        has_val = 0 <= self._current_index < len(self._items)
        label = self._items[self._current_index][0] if has_val else self._placeholder
        text_col = QColor(self._palette.text_primary if has_val else self._palette.text_muted)
        font = self.font()
        font.setPixelSize(12 if self._compact else 13)
        font.setWeight(font.Weight.Medium)
        p.setFont(font)
        p.setPen(text_col)
        left_pad = 10.0 if self._compact else 14.0
        right_pad = 24.0 if self._compact else 30.0
        text_rect = QRectF(
            rect.left() + left_pad,
            rect.top(),
            max(10.0, rect.width() - left_pad - right_pad),
            rect.height(),
        )
        elided = p.fontMetrics().elidedText(label, Qt.TextElideMode.ElideRight, int(text_rect.width()))
        p.drawText(text_rect, int(Qt.AlignmentFlag.AlignVCenter | Qt.AlignmentFlag.AlignLeft), elided)

        # Animated chevron centered on the right (rotates 0 -> 180 on open)
        cx = rect.right() - (13.0 if self._compact else 16.0)
        cy = rect.center().y()
        arm = 3.5 if self._compact else 4.2
        p.save()
        p.translate(cx, cy)
        p.rotate(self._chevron_angle)
        p.setPen(QPen(chevron_col, 1.8, Qt.PenStyle.SolidLine, Qt.PenCapStyle.RoundCap, Qt.PenJoinStyle.RoundJoin))
        chev = QPainterPath()
        chev.moveTo(-arm, -arm * 0.45)
        chev.lineTo(0.0, arm * 0.55)
        chev.lineTo(arm, -arm * 0.45)
        p.drawPath(chev)
        p.restore()
        p.end()


class ChipButton(QPushButton):
    """Filter/tab chip whose width never changes or shrinks.

    The active chip is drawn bold; measuring with the bold font up front means selecting
    a chip can't make its label overflow, and layouts can't squeeze it below its text.
    "&" in labels is shown literally (Qt otherwise treats it as a mnemonic marker).
    """

    H_PADDING = 11  # matches QPushButton#ChipBtn padding in the theme
    BOLD = QFont.Weight.DemiBold

    def __init__(self, text: str = "", parent: Optional[QWidget] = None) -> None:
        super().__init__(parent)
        self.setObjectName("ChipBtn")
        self.setCursor(Qt.CursorShape.PointingHandCursor)
        self.setSizePolicy(QSizePolicy.Policy.Fixed, QSizePolicy.Policy.Fixed)
        self.set_label(text)

    def set_label(self, text: str) -> None:
        self._label = text or ""
        super().setText(self._label.replace("&", "&&"))
        self.setAccessibleName(self._label)
        self.updateGeometry()

    def setText(self, text: str) -> None:  # noqa: N802
        # Callers may pass pre-escaped text ("A && B"); normalise to the plain label
        self.set_label((text or "").replace("&&", "&"))

    def label(self) -> str:
        return self._label

    def _bold_metrics(self) -> QFontMetrics:
        f = QFont(self.font())
        f.setWeight(self.BOLD)
        return QFontMetrics(f)

    def sizeHint(self) -> QSize:  # noqa: N802
        base = super().sizeHint()
        lines = self._label.split("\n") or [""]
        text_w = max(self._bold_metrics().horizontalAdvance(line) for line in lines)
        icon_w = (self.iconSize().width() + 6) if not self.icon().isNull() else 0
        return QSize(text_w + icon_w + 2 * self.H_PADDING + 4, base.height())

    def minimumSizeHint(self) -> QSize:  # noqa: N802
        return self.sizeHint()

    def changeEvent(self, event) -> None:  # noqa: N802
        super().changeEvent(event)
        if event.type() in (QEvent.Type.FontChange, QEvent.Type.StyleChange):
            self.updateGeometry()


class ChipBar(QWidget):
    """A row of chips that never clips: chips that don't fit move into "More ›".

    Works with existing chip buttons (their click handlers and "active" property are
    left to the owner). Picking a hidden chip from the menu clicks it; when the active
    chip is hidden, the More chip shows its label and active state.
    """

    def __init__(self, palette: Palette, spacing: int = 6, parent: Optional[QWidget] = None) -> None:
        super().__init__(parent)
        self._palette = palette
        self._chips: List[QPushButton] = []
        self._hidden: List[QPushButton] = []
        self._lay = QHBoxLayout(self)
        self._lay.setContentsMargins(0, 0, 0, 0)
        self._lay.setSpacing(spacing)
        self.more_btn = ChipButton("More ›")
        self.more_btn.setProperty("active", "false")
        self.more_btn.clicked.connect(self._open_more)
        self.more_btn.hide()
        self._lay.addWidget(self.more_btn)
        self._lay.addStretch(1)
        self.setSizePolicy(QSizePolicy.Policy.Preferred, QSizePolicy.Policy.Fixed)
        self._popup = FloatingDropdownPopup(palette, compact=True, parent=self)
        self._popup.item_selected.connect(self._on_more_selected)
        self._reflowing = False

    def add_chip(self, chip: QPushButton) -> QPushButton:
        self._lay.insertWidget(len(self._chips), chip)
        self._chips.append(chip)
        chip.installEventFilter(self)
        self._reflow()
        return chip

    def chips(self) -> List[QPushButton]:
        return list(self._chips)

    def hidden_chips(self) -> List[QPushButton]:
        return list(self._hidden)

    def apply_palette(self, palette: Palette) -> None:
        self._palette = palette
        self._popup.apply_palette(palette)

    def sizeHint(self) -> QSize:  # noqa: N802
        widths = [c.sizeHint().width() for c in self._chips]
        return QSize(sum(widths) + self._lay.spacing() * max(0, len(widths) - 1), 29)

    def minimumSizeHint(self) -> QSize:  # noqa: N802
        first = self._chips[0].sizeHint().width() if self._chips else 0
        return QSize(first + self._lay.spacing() + self.more_btn.sizeHint().width(), 29)

    def eventFilter(self, obj, event) -> bool:  # noqa: N802
        if event.type() == QEvent.Type.DynamicPropertyChange:
            self._sync_more_state()
        return False

    def resizeEvent(self, event) -> None:  # noqa: N802
        super().resizeEvent(event)
        self._reflow()

    def showEvent(self, event) -> None:  # noqa: N802
        super().showEvent(event)
        self._reflow()

    def _label(self, chip: QPushButton) -> str:
        return chip.label() if isinstance(chip, ChipButton) else chip.text().replace("&&", "&")

    def _reflow(self) -> None:
        if self._reflowing or not self._chips:
            return
        self._reflowing = True
        try:
            sp = self._lay.spacing()
            widths = [c.sizeHint().width() for c in self._chips]
            total = sum(widths) + sp * (len(widths) - 1)
            avail = self.width()
            hidden: List[QPushButton] = []
            if total > avail:
                # Keep a prefix of chips; the More chip's label depends on what's hidden
                # (it shows the active hidden chip), so re-check until everything fits.
                keep = len(self._chips) - 1
                while keep >= 1:
                    hidden = self._chips[keep:]
                    self._hidden = hidden
                    self._sync_more_state()
                    used = sum(widths[:keep]) + sp * (keep - 1)
                    if used + sp + self.more_btn.sizeHint().width() <= avail:
                        break
                    keep -= 1
                hidden = self._chips[max(1, keep):]
            for chip in self._chips:
                want = chip not in hidden
                if chip.isHidden() == want:
                    chip.setVisible(want)
            self.more_btn.setVisible(bool(hidden))
            self._hidden = hidden
            self._sync_more_state()
        finally:
            self._reflowing = False

    def _sync_more_state(self) -> None:
        active_hidden = next((c for c in self._hidden if c.property("active") == "true"), None)
        self.more_btn.set_label(f"{self._label(active_hidden)} ›" if active_hidden else "More ›")
        state = "true" if active_hidden else "false"
        if self.more_btn.property("active") != state:
            self.more_btn.setProperty("active", state)
            self.more_btn.style().unpolish(self.more_btn)
            self.more_btn.style().polish(self.more_btn)

    def _open_more(self) -> None:
        self._popup.clear_items()
        for chip in self._hidden:
            self._popup.add_option(
                self._label(chip),
                userData=self._chips.index(chip),
                checked=chip.property("active") == "true",
                enabled=chip.isEnabled(),
            )
        self._popup.popup_below(self.more_btn, min_width=180)

    def _on_more_selected(self, _idx: int, data: Any) -> None:
        if isinstance(data, int) and 0 <= data < len(self._chips):
            self._chips[data].click()


class CollapsiblePanel(QFrame):
    """Progressive-disclosure card that keeps secondary/power-user controls tucked away cleanly."""

    toggled = Signal(bool)

    def __init__(
        self,
        title: str,
        palette: Palette,
        subtitle: str = "",
        expanded: bool = False,
        parent: Optional[QWidget] = None,
    ) -> None:
        super().__init__(parent)
        self._title = title
        self._subtitle = subtitle
        self._palette = palette
        self._expanded = bool(expanded)
        self.setObjectName("SurfaceSheet")

        outer = QVBoxLayout(self)
        outer.setContentsMargins(0, 0, 0, 0)
        outer.setSpacing(0)

        self.toggle_btn = QPushButton()
        self.toggle_btn.setCursor(Qt.CursorShape.PointingHandCursor)
        self.toggle_btn.setFocusPolicy(Qt.FocusPolicy.TabFocus)
        self.toggle_btn.clicked.connect(self.toggle)
        outer.addWidget(self.toggle_btn)

        self.content_widget = QWidget()
        self.content_layout = QVBoxLayout(self.content_widget)
        self.content_layout.setContentsMargins(0, 0, 0, 0)
        self.content_layout.setSpacing(0)
        self.content_widget.setVisible(self._expanded)
        outer.addWidget(self.content_widget)

        self._sync_header()
        self.apply_palette(palette)

    def _sync_header(self) -> None:
        arrow = "▾" if self._expanded else "▸"
        sub = f"   ·   {self._subtitle}" if self._subtitle else ""
        self.toggle_btn.setText(f"{arrow}  {self._title}{sub}")

    def is_expanded(self) -> bool:
        return self._expanded

    def set_expanded(self, expanded: bool) -> None:
        val = bool(expanded)
        if val == self._expanded:
            return
        self._expanded = val
        self.content_widget.setVisible(val)
        self._sync_header()
        self.toggled.emit(val)

    def toggle(self) -> None:
        self.set_expanded(not self._expanded)

    def apply_palette(self, palette: Palette) -> None:
        self._palette = palette
        self.toggle_btn.setStyleSheet(
            f"QPushButton {{ background: transparent; border: none; text-align: left; "
            f"padding: 11px 16px; font-size: 12.5px; font-weight: 600; color: {palette.text_secondary}; }}"
            f"QPushButton:hover {{ color: {palette.text_primary}; background-color: {palette.bg_hover}; "
            f"border-radius: 10px; }}"
        )


class ModePresetCard(QFrame):
    """Restrained clickable card for Settings behavior presets (Careful, Autopilot, Deep Tidy)."""

    clicked = Signal(str)

    def __init__(
        self,
        key: str,
        title: str,
        subtitle: str,
        palette: Palette,
        selected: bool = False,
        parent: Optional[QWidget] = None,
    ) -> None:
        super().__init__(parent)
        self.key = key
        self._palette = palette
        self._selected = bool(selected)
        self.setObjectName("ModePresetCard")
        self.setCursor(Qt.CursorShape.PointingHandCursor)

        lay = QVBoxLayout(self)
        lay.setContentsMargins(14, 11, 14, 11)
        lay.setSpacing(4)

        top = QHBoxLayout()
        top.setSpacing(6)
        self.title_lbl = QLabel(title)
        self.badge_lbl = QLabel("Active")
        self.badge_lbl.setVisible(self._selected)
        top.addWidget(self.title_lbl)
        top.addStretch()
        top.addWidget(self.badge_lbl)
        lay.addLayout(top)

        self.sub_lbl = QLabel(subtitle)
        self.sub_lbl.setWordWrap(True)
        lay.addWidget(self.sub_lbl)

        self.apply_palette(palette)

    def set_selected(self, selected: bool) -> None:
        val = bool(selected)
        if val != self._selected:
            self._selected = val
            self.badge_lbl.setVisible(val)
            self.apply_palette(self._palette)

    def is_selected(self) -> bool:
        return self._selected

    def apply_palette(self, palette: Palette) -> None:
        self._palette = palette
        dark = palette.name == "dark"
        if self._selected:
            bg = palette.bg_pill_active
            border = palette.text_pill_active if dark else "#1680FB"
            bw = "1.5px"
        else:
            bg = palette.bg_surface
            border = palette.border
            bw = "1px"
        self.setStyleSheet(
            f"QFrame#ModePresetCard {{ background-color: {bg}; border: {bw} solid {border}; border-radius: 11px; }}"
            f"QFrame#ModePresetCard:hover {{ background-color: {palette.bg_hover}; }}"
        )
        self.title_lbl.setStyleSheet(
            f"color: {palette.text_primary}; font-size: 13px; font-weight: 700; background: transparent; border: none;"
        )
        self.sub_lbl.setStyleSheet(
            f"color: {palette.text_muted}; font-size: 11.5px; background: transparent; border: none;"
        )
        badge_bg = "#1680FB"
        self.badge_lbl.setStyleSheet(
            f"background-color: {badge_bg}; color: #FFFFFF; border-radius: 8px; "
            "padding: 1px 7px; font-size: 10.5px; font-weight: 700; border: none;"
        )

    def mouseReleaseEvent(self, event: QMouseEvent) -> None:
        if event.button() == Qt.MouseButton.LeftButton:
            self.clicked.emit(self.key)
            event.accept()
            return
        super().mouseReleaseEvent(event)
