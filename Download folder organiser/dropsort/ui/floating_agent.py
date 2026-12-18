"""Always-on-top Floating Folder Agent: a quiet folder tile on the desktop plus a command panel."""

from __future__ import annotations

import html
import math
import os
from pathlib import Path
from typing import List, Optional, Tuple

from PySide6.QtCore import (
    QPoint,
    QPointF,
    QRectF,
    Qt,
    QTimer,
    QVariantAnimation,
    Signal,
)
from PySide6.QtGui import QColor, QFont, QLinearGradient, QPainter, QPainterPath, QPen
from PySide6.QtWidgets import (
    QApplication,
    QFrame,
    QHBoxLayout,
    QLabel,
    QLineEdit,
    QProgressBar,
    QPushButton,
    QSizePolicy,
    QVBoxLayout,
    QWidget,
)

from dropsort.ui.dialogs import _apply_dialog_card_shadow
from dropsort.ui.icons import render_svg_icon, render_svg_pixmap
from dropsort.ui.macos_native import configure_macos_floating_popup
from dropsort.ui.theme import Palette

# One functional accent for "listening", matching the macOS system blue.
LISTEN_BLUE = "#0A84FF"
SORT_TEAL = "#30B0C7"
PAUSE_AMBER = "#FF9F0A"
DROP_GREEN = "#34C759"


def _folder_path(r: QRectF) -> QPainterPath:
    """Flat folder silhouette (tab + body) inside rect ``r``."""
    w, h = r.width(), r.height()
    rad = min(w, h) * 0.14
    tab_w, tab_h = w * 0.42, h * 0.16
    path = QPainterPath()
    path.moveTo(r.left() + rad, r.top())
    path.lineTo(r.left() + tab_w - rad * 0.6, r.top())
    path.quadTo(r.left() + tab_w, r.top(), r.left() + tab_w + rad * 0.7, r.top() + tab_h)
    path.lineTo(r.right() - rad, r.top() + tab_h)
    path.quadTo(r.right(), r.top() + tab_h, r.right(), r.top() + tab_h + rad)
    path.lineTo(r.right(), r.bottom() - rad)
    path.quadTo(r.right(), r.bottom(), r.right() - rad, r.bottom())
    path.lineTo(r.left() + rad, r.bottom())
    path.quadTo(r.left(), r.bottom(), r.left(), r.bottom() - rad)
    path.lineTo(r.left(), r.top() + rad)
    path.quadTo(r.left(), r.top(), r.left() + rad, r.top())
    path.closeSubpath()
    return path


def draw_folder_mark(p: QPainter, r: QRectF, base: QColor, dark: bool) -> None:
    """Draw the DropSort folder mark: a flat two-tone folder, no faces or glossy effects."""
    p.save()
    p.setPen(Qt.PenStyle.NoPen)
    back = QColor(base)
    back = back.darker(118) if not dark else back.darker(135)
    p.setBrush(back)
    p.drawPath(_folder_path(r))
    front = QRectF(r.left(), r.top() + r.height() * 0.30, r.width(), r.height() * 0.70)
    grad = QLinearGradient(front.topLeft(), front.bottomLeft())
    top = QColor(base).lighter(108)
    grad.setColorAt(0.0, top)
    grad.setColorAt(1.0, base)
    p.setBrush(grad)
    rad = min(r.width(), r.height()) * 0.14
    p.drawRoundedRect(front, rad, rad)
    # hairline highlight on the front lip
    p.setPen(QPen(QColor(255, 255, 255, 70), 1.0))
    p.drawLine(QPointF(front.left() + rad, front.top() + 0.5), QPointF(front.right() - rad, front.top() + 0.5))
    p.restore()


class FloatingFolderOrb(QWidget):
    """Draggable, droppable folder tile with a thin status ring (listening, sorting, paused)."""

    clicked = Signal()
    drag_moved = Signal(QPoint)
    drag_finished = Signal()
    files_dropped = Signal(list)

    def __init__(self, palette: Palette, parent: Optional[QWidget] = None) -> None:
        super().__init__(parent)
        self._palette = palette
        self._watching = True
        self._organizing = False
        self._voice_active = False
        self._activated = False
        self._hearing = False
        self._hearing_level = 0.0
        self._drag_hover = False
        self._hovered = False
        self._pending_count = 0
        self._pulse = 0.0
        self._eye_open = 1.0  # 1.0 = rest; dips briefly on acknowledgement ("tap" animation)
        self._drag_origin: Optional[QPoint] = None
        self._moved_far = False

        self.setFixedSize(76, 76)
        self.setCursor(Qt.CursorShape.PointingHandCursor)
        self.setAcceptDrops(True)
        self.setAttribute(Qt.WidgetAttribute.WA_Hover, True)
        self.setToolTip("DropSort\nDrop files here to sort them. Click for commands.")

        self._pulse_anim = QVariantAnimation(self)
        self._pulse_anim.setStartValue(0.0)
        self._pulse_anim.setEndValue(2.0 * math.pi)
        self._pulse_anim.setDuration(1600)
        self._pulse_anim.setLoopCount(-1)
        self._pulse_anim.valueChanged.connect(self._on_pulse)

        # Short press-in acknowledgement when the agent is woken or hears speech.
        self._blink_anim = QVariantAnimation(self)
        self._blink_anim.setDuration(260)
        self._blink_anim.setKeyValueAt(0.0, 1.0)
        self._blink_anim.setKeyValueAt(0.4, 0.0)
        self._blink_anim.setKeyValueAt(1.0, 1.0)
        self._blink_anim.valueChanged.connect(self._on_blink_val)

    def _on_pulse(self, val) -> None:
        self._pulse = float(val)
        self.update()

    def _on_blink_val(self, val) -> None:
        self._eye_open = float(val)
        self.update()

    def trigger_blink(self) -> None:
        """Play the short acknowledgement animation once."""
        if not self.isVisible():
            return
        if self._blink_anim.state() != QVariantAnimation.State.Running:
            self._blink_anim.start()

    def set_palette(self, palette: Palette) -> None:
        self._palette = palette
        self.update()

    def set_visual_state(
        self,
        *,
        watching: bool,
        organizing: bool,
        voice_active: bool,
        activated: bool,
        pending_count: int,
    ) -> None:
        self._watching = watching
        self._organizing = organizing
        self._voice_active = voice_active
        self._activated = activated
        self._pending_count = max(0, int(pending_count))
        self._sync_animations()
        self.update()

    def set_hearing_state(self, hearing: bool, level: float = 0.0) -> None:
        was_hearing = self._hearing
        self._hearing = bool(hearing)
        self._hearing_level = max(0.0, min(1.0, float(level)))
        if self._hearing and not was_hearing:
            self.trigger_blink()
        self._sync_animations()
        self.update()

    def _sync_animations(self) -> None:
        animate = self._organizing or self._hearing or self._activated or self._drag_hover
        if animate and self.isVisible():
            if self._pulse_anim.state() != QVariantAnimation.State.Running:
                self._pulse_anim.start()
        elif not animate:
            self._pulse_anim.stop()

    def stop(self) -> None:
        self._pulse_anim.stop()
        self._blink_anim.stop()

    def showEvent(self, event) -> None:  # noqa: N802
        super().showEvent(event)
        self._sync_animations()

    def hideEvent(self, event) -> None:  # noqa: N802
        self.stop()
        super().hideEvent(event)

    def enterEvent(self, event) -> None:  # noqa: N802
        self._hovered = True
        self.update()
        super().enterEvent(event)

    def leaveEvent(self, event) -> None:  # noqa: N802
        self._hovered = False
        self.update()
        super().leaveEvent(event)

    def mousePressEvent(self, event) -> None:  # noqa: N802
        if event.button() == Qt.MouseButton.LeftButton:
            self._drag_origin = event.globalPosition().toPoint()
            self._moved_far = False
            event.accept()
            return
        super().mousePressEvent(event)

    def mouseMoveEvent(self, event) -> None:  # noqa: N802
        if self._drag_origin is not None and (event.buttons() & Qt.MouseButton.LeftButton):
            cur = event.globalPosition().toPoint()
            delta = cur - self._drag_origin
            if not self._moved_far and (abs(delta.x()) >= 5 or abs(delta.y()) >= 5):
                self._moved_far = True
            if self._moved_far:
                self._drag_origin = cur
                self.drag_moved.emit(delta)
            event.accept()
            return
        super().mouseMoveEvent(event)

    def mouseReleaseEvent(self, event) -> None:  # noqa: N802
        if event.button() == Qt.MouseButton.LeftButton and self._drag_origin is not None:
            was_drag = self._moved_far
            self._drag_origin = None
            self._moved_far = False
            if was_drag:
                self.drag_finished.emit()
            else:
                self.clicked.emit()
            event.accept()
            return
        super().mouseReleaseEvent(event)

    def dragEnterEvent(self, event) -> None:  # noqa: N802
        mime = event.mimeData()
        if mime and mime.hasUrls() and any(u.isLocalFile() for u in mime.urls()):
            self._drag_hover = True
            self._sync_animations()
            self.update()
            event.acceptProposedAction()
            return
        super().dragEnterEvent(event)

    def dragLeaveEvent(self, event) -> None:  # noqa: N802
        self._drag_hover = False
        self._sync_animations()
        self.update()
        super().dragLeaveEvent(event)

    def dropEvent(self, event) -> None:  # noqa: N802
        self._drag_hover = False
        self._sync_animations()
        self.update()
        mime = event.mimeData()
        if mime and mime.hasUrls():
            paths = [Path(u.toLocalFile()) for u in mime.urls() if u.isLocalFile() and u.toLocalFile()]
            if paths:
                event.acceptProposedAction()
                self.files_dropped.emit(paths)
                return
        super().dropEvent(event)

    def _state_color(self) -> Tuple[QColor, Optional[QColor]]:
        """(folder colour, ring colour or None)."""
        if self._drag_hover:
            return QColor(DROP_GREEN), QColor(DROP_GREEN)
        if self._organizing:
            return QColor("#4A86F7"), QColor(SORT_TEAL)
        if self._hearing or self._activated:
            return QColor("#4A86F7"), QColor(LISTEN_BLUE)
        if not self._watching:
            return QColor("#A1A1AA"), None
        return QColor("#4A86F7"), None

    def paintEvent(self, event) -> None:  # noqa: N802
        p = QPainter(self)
        p.setRenderHint(QPainter.RenderHint.Antialiasing)
        pal = self._palette
        dark = pal.name == "dark"
        wave = 0.5 + 0.5 * math.sin(self._pulse)
        press = 1.0 - 0.05 * (1.0 - self._eye_open)

        size = 54.0 * press
        cx, cy = self.width() / 2.0, self.height() / 2.0
        tile = QRectF(cx - size / 2.0, cy - size / 2.0, size, size)
        radius = 14.0 * press

        # Soft layered shadow
        p.setPen(Qt.PenStyle.NoPen)
        for i, a in enumerate((10, 7, 4) if not dark else (40, 26, 14)):
            spread = 1.5 + i * 1.6
            p.setBrush(QColor(0, 0, 0, a))
            p.drawRoundedRect(tile.adjusted(-spread, -spread + 2.0, spread, spread + 3.0), radius + spread, radius + spread)

        # Tile
        p.setBrush(QColor(pal.bg_surface))
        border = QColor(pal.border)
        if self._hovered or self._drag_hover:
            border = QColor(pal.text_muted)
        p.setPen(QPen(border, 1.0))
        p.drawRoundedRect(tile, radius, radius)

        folder_c, ring_c = self._state_color()
        mark = tile.adjusted(size * 0.22, size * 0.25, -size * 0.22, -size * 0.22)
        draw_folder_mark(p, mark, folder_c, dark)

        # Status ring
        ring_rect = tile.adjusted(-4.5, -4.5, 4.5, 4.5)
        if ring_c is not None:
            if self._organizing:
                pen = QPen(ring_c, 2.0)
                pen.setCapStyle(Qt.PenCapStyle.RoundCap)
                p.setPen(pen)
                p.setBrush(Qt.BrushStyle.NoBrush)
                path = QPainterPath()
                path.addRoundedRect(ring_rect, radius + 4.5, radius + 4.5)
                # rotating segment along the rounded rect
                start = (self._pulse / (2 * math.pi)) % 1.0
                seg = QPainterPath()
                steps = 24
                for i in range(steps + 1):
                    t = (start + 0.28 * i / steps) % 1.0
                    pt = path.pointAtPercent(t)
                    if i == 0:
                        seg.moveTo(pt)
                    else:
                        seg.lineTo(pt)
                p.drawPath(seg)
            else:
                c = QColor(ring_c)
                if self._hearing:
                    c.setAlpha(int(120 + 120 * max(self._hearing_level, wave * 0.6)))
                else:
                    c.setAlpha(int(110 + 90 * wave))
                p.setPen(QPen(c, 2.0))
                p.setBrush(Qt.BrushStyle.NoBrush)
                p.drawRoundedRect(ring_rect, radius + 4.5, radius + 4.5)

        # Pending count: neutral graphite capsule, top-right
        if self._pending_count > 0:
            txt = str(min(99, self._pending_count)) + ("+" if self._pending_count > 99 else "")
            f = QFont(self.font())
            f.setPixelSize(10)
            f.setWeight(QFont.Weight.DemiBold)
            p.setFont(f)
            pw = max(18.0, p.fontMetrics().horizontalAdvance(txt) + 10.0)
            pill = QRectF(tile.right() - pw + 6.0, tile.top() - 6.0, pw, 18.0)
            p.setPen(QPen(QColor(pal.bg_surface), 2.0))
            p.setBrush(QColor("#1C1C1E") if not dark else QColor("#E5E5EA"))
            p.drawRoundedRect(pill, 9.0, 9.0)
            p.setPen(QColor("#FFFFFF") if not dark else QColor("#1C1C1E"))
            p.drawText(pill, int(Qt.AlignmentFlag.AlignCenter), txt)

        # Small state dot, bottom-right: paused (amber) or voice on (green / blue while hearing)
        dot_c: Optional[QColor] = None
        if not self._watching and not self._organizing:
            dot_c = QColor(PAUSE_AMBER)
        elif self._voice_active:
            dot_c = QColor(LISTEN_BLUE) if self._hearing else QColor(DROP_GREEN)
        if dot_c is not None:
            d = 10.0
            dot = QRectF(tile.right() - d + 2.0, tile.bottom() - d + 2.0, d, d)
            p.setPen(QPen(QColor(pal.bg_surface), 2.0))
            p.setBrush(dot_c)
            p.drawEllipse(dot)
        p.end()


class _AgentHeaderEmblem(QWidget):
    """Small folder mark in the panel header; tinted by state."""

    def __init__(self, parent: Optional[QWidget] = None) -> None:
        super().__init__(parent)
        self.setFixedSize(22, 22)
        self._watching = True
        self._organizing = False
        self._activated = False
        self._hearing = False
        self._eye_open = 1.0
        self._dark = False

    def set_dark(self, dark: bool) -> None:
        self._dark = dark
        self.update()

    def set_state(
        self,
        *,
        watching: bool,
        organizing: bool,
        activated: bool,
        hearing: bool = False,
        eye_open: float = 1.0,
    ) -> None:
        self._watching = watching
        self._organizing = organizing
        self._activated = activated
        self._hearing = hearing
        self._eye_open = float(eye_open)
        self.update()

    def paintEvent(self, event) -> None:  # noqa: N802
        p = QPainter(self)
        p.setRenderHint(QPainter.RenderHint.Antialiasing)
        color = QColor("#A1A1AA") if not self._watching and not self._organizing else QColor("#4A86F7")
        draw_folder_mark(p, QRectF(2.0, 4.0, self.width() - 4.0, self.height() - 7.0), color, self._dark)
        p.end()


class FloatingFolderAgentWindow(QWidget):
    """Always-on-top desktop agent: folder tile plus a compact command panel."""

    command_submitted = Signal(str)
    files_dropped = Signal(list)
    voice_toggled = Signal(bool)
    replies_toggled = Signal(bool)
    pause_resume_requested = Signal()
    organize_requested = Signal()
    undo_requested = Signal()
    ai_organize_requested = Signal()
    open_app_requested = Signal()
    restart_requested = Signal()
    mic_settings_requested = Signal()
    position_changed = Signal(int, int)

    DEFAULT_PLACEHOLDER = "Ask DropSort or type a command"
    CARD_W = 452
    MAX_CHIPS = 3

    def __init__(self, palette: Palette, parent: Optional[QWidget] = None) -> None:
        super().__init__(
            parent,
            Qt.WindowType.Tool
            | Qt.WindowType.FramelessWindowHint
            | Qt.WindowType.WindowStaysOnTopHint
            | Qt.WindowType.NoDropShadowWindowHint,
        )
        self._palette = palette
        self._expanded = False
        self._watching = True
        self._organizing = False
        self._voice_active = False
        self._activated = False
        self._hearing = False
        self._hearing_level = 0.0
        self._pending_count = 0
        self._mac_configured = False
        self._hdr_drag_origin: Optional[QPoint] = None
        self._captioning = False
        self._chip_cmds: List[str] = []
        self._replies_on = True
        self._chip_primary = False

        self.setObjectName("FloatingFolderAgent")
        self.setAttribute(Qt.WidgetAttribute.WA_TranslucentBackground)
        self.setAcceptDrops(True)

        self._wake_flash_timer = QTimer(self)
        self._wake_flash_timer.setSingleShot(True)
        self._wake_flash_timer.setInterval(2000)
        self._wake_flash_timer.timeout.connect(self._clear_wake_flash)

        self._hearing_decay_timer = QTimer(self)
        self._hearing_decay_timer.setSingleShot(True)
        self._hearing_decay_timer.setInterval(700)
        self._hearing_decay_timer.timeout.connect(lambda: self.set_hearing_state(False, 0.0))

        root = QVBoxLayout(self)
        root.setContentsMargins(8, 8, 8, 8)
        root.setSpacing(4)

        self.orb = FloatingFolderOrb(palette, self)
        self.orb.clicked.connect(self._toggle_expanded)
        self.orb.drag_moved.connect(self._move_by_delta)
        self.orb.drag_finished.connect(self._emit_clamped_position)
        self.orb.files_dropped.connect(self.files_dropped.emit)
        self.orb._blink_anim.valueChanged.connect(lambda val: self._sync_emblem(float(val)))
        root.addWidget(self.orb, alignment=Qt.AlignmentFlag.AlignLeft)

        self.agent_card = QFrame(self)
        self.agent_card.setObjectName("FloatingAgentCard")
        self.agent_card.setFixedWidth(self.CARD_W)
        _apply_dialog_card_shadow(self.agent_card, blur=28, y_offset=8, alpha=60)
        card_lay = QVBoxLayout(self.agent_card)
        card_lay.setContentsMargins(14, 12, 14, 14)
        card_lay.setSpacing(10)

        # 1. Header: mark, name, status, icon actions
        hdr = QHBoxLayout()
        hdr.setSpacing(8)
        self.emblem = _AgentHeaderEmblem(self.agent_card)
        self.title_lbl = QLabel("DropSort")
        self.title_lbl.setSizePolicy(QSizePolicy.Policy.Minimum, QSizePolicy.Policy.Fixed)
        self.status_pill = QLabel("")
        self.status_pill.setTextFormat(Qt.TextFormat.RichText)
        self.status_pill.setSizePolicy(QSizePolicy.Policy.Minimum, QSizePolicy.Policy.Fixed)
        self.voice_btn = QPushButton("")
        self.speaker_btn = QPushButton("")
        self.open_btn = QPushButton("")
        self.collapse_btn = QPushButton("")
        for b, tip in (
            (self.voice_btn, "Voice commands"),
            (self.speaker_btn, "Spoken replies"),
            (self.open_btn, "Open DropSort"),
            (self.collapse_btn, "Minimize"),
        ):
            b.setFixedSize(28, 28)
            b.setCursor(Qt.CursorShape.PointingHandCursor)
            b.setToolTip(tip)
        self.voice_btn.clicked.connect(lambda: self.voice_toggled.emit(not self._voice_active))
        self.speaker_btn.clicked.connect(lambda: self.replies_toggled.emit(not self._replies_on))
        self.open_btn.clicked.connect(self.open_app_requested.emit)
        self.collapse_btn.clicked.connect(lambda: self.set_expanded(False))

        hdr.addWidget(self.emblem)
        hdr.addWidget(self.title_lbl)
        hdr.addSpacing(2)
        hdr.addWidget(self.status_pill)
        hdr.addStretch(1)
        hdr.addWidget(self.voice_btn)
        hdr.addWidget(self.speaker_btn)
        hdr.addWidget(self.open_btn)
        hdr.addWidget(self.collapse_btn)
        card_lay.addLayout(hdr)

        # 2. Command field
        self.cmd_shell = QFrame(self.agent_card)
        self.cmd_shell.setObjectName("AgentCommandShell")
        self.cmd_shell.setFixedHeight(40)
        cmd_row = QHBoxLayout(self.cmd_shell)
        cmd_row.setContentsMargins(12, 4, 5, 4)
        cmd_row.setSpacing(8)
        self.sparkle_lbl = QLabel()  # leading glyph: search, or microphone while hearing
        self.sparkle_lbl.setFixedSize(16, 16)
        self.sparkle_lbl.setAlignment(Qt.AlignmentFlag.AlignCenter)
        self.command_input = QLineEdit()
        self.command_input.setPlaceholderText(self.DEFAULT_PLACEHOLDER)
        self.command_input.returnPressed.connect(self._submit_input)
        self.run_btn = QPushButton("")
        self.run_btn.setFixedSize(30, 30)
        self.run_btn.setCursor(Qt.CursorShape.PointingHandCursor)
        self.run_btn.setToolTip("Run (Return)")
        self.run_btn.clicked.connect(self._submit_input)
        cmd_row.addWidget(self.sparkle_lbl)
        cmd_row.addWidget(self.command_input, stretch=1)
        cmd_row.addWidget(self.run_btn)
        card_lay.addWidget(self.cmd_shell)

        # 3. Response
        self.response_box = QFrame(self.agent_card)
        self.response_box.setObjectName("AgentResponseBox")
        self.response_box.setSizePolicy(QSizePolicy.Policy.Preferred, QSizePolicy.Policy.Minimum)
        rb_lay = QVBoxLayout(self.response_box)
        rb_lay.setContentsMargins(2, 2, 2, 2)
        rb_lay.setSpacing(10)

        self.reply_lbl = QLabel("")
        self.reply_lbl.setWordWrap(True)
        self.reply_lbl.setTextFormat(Qt.TextFormat.RichText)
        self.reply_lbl.setTextInteractionFlags(Qt.TextInteractionFlag.TextSelectableByMouse)
        self.reply_lbl.setSizePolicy(QSizePolicy.Policy.Preferred, QSizePolicy.Policy.Minimum)
        rb_lay.addWidget(self.reply_lbl)

        # Follow-up chips (Confirm / Cancel, Open, Show in Finder…)
        self.chips_wrap = QWidget()
        chips_lay = QHBoxLayout(self.chips_wrap)
        chips_lay.setContentsMargins(0, 0, 0, 0)
        chips_lay.setSpacing(6)
        self.chip_btns: List[QPushButton] = []
        for i in range(self.MAX_CHIPS):
            cb = QPushButton("")
            cb.setFixedHeight(28)
            cb.setCursor(Qt.CursorShape.PointingHandCursor)
            cb.clicked.connect(lambda _=False, idx=i: self._on_chip(idx))
            cb.setVisible(False)
            chips_lay.addWidget(cb)
            self.chip_btns.append(cb)
        chips_lay.addStretch(1)
        self.chips_wrap.setVisible(False)
        rb_lay.addWidget(self.chips_wrap)

        self.voice_progress_wrap = QWidget()
        self.voice_progress_wrap.setSizePolicy(QSizePolicy.Policy.Preferred, QSizePolicy.Policy.Minimum)
        vp_lay = QVBoxLayout(self.voice_progress_wrap)
        vp_lay.setContentsMargins(0, 2, 0, 2)
        vp_lay.setSpacing(8)

        self.voice_progress_lbl = QLabel("")
        self.voice_progress_lbl.setWordWrap(True)
        self.voice_progress_lbl.setSizePolicy(QSizePolicy.Policy.Preferred, QSizePolicy.Policy.Minimum)
        vp_lay.addWidget(self.voice_progress_lbl)

        self.voice_progress_bar = QProgressBar()
        self.voice_progress_bar.setFixedHeight(4)
        self.voice_progress_bar.setTextVisible(False)
        self.voice_progress_bar.setRange(0, 100)
        vp_lay.addWidget(self.voice_progress_bar)

        vp_actions = QHBoxLayout()
        vp_actions.setContentsMargins(0, 2, 0, 0)
        vp_actions.setSpacing(6)
        vp_actions.addStretch(1)
        self.mic_settings_btn = QPushButton("Microphone Settings")
        self.mic_settings_btn.setFixedHeight(28)
        self.mic_settings_btn.setSizePolicy(QSizePolicy.Policy.Minimum, QSizePolicy.Policy.Fixed)
        self.mic_settings_btn.setCursor(Qt.CursorShape.PointingHandCursor)
        self.mic_settings_btn.setToolTip("Open system Microphone and Speech privacy settings")
        self.mic_settings_btn.clicked.connect(self.mic_settings_requested.emit)
        self.mic_settings_btn.setVisible(False)
        self.voice_restart_btn = QPushButton("Restart")
        self.voice_restart_btn.setFixedHeight(28)
        self.voice_restart_btn.setSizePolicy(QSizePolicy.Policy.Minimum, QSizePolicy.Policy.Fixed)
        self.voice_restart_btn.setCursor(Qt.CursorShape.PointingHandCursor)
        self.voice_restart_btn.setToolTip("Restart DropSort after granting Microphone or Speech access")
        self.voice_restart_btn.clicked.connect(self.restart_requested.emit)
        self.voice_restart_btn.setVisible(False)
        vp_actions.addWidget(self.mic_settings_btn)
        vp_actions.addWidget(self.voice_restart_btn)
        vp_lay.addLayout(vp_actions)

        self.voice_progress_wrap.setVisible(False)
        rb_lay.addWidget(self.voice_progress_wrap)
        card_lay.addWidget(self.response_box)

        # 4. Divider + quick actions
        self.divider = QFrame(self.agent_card)
        self.divider.setFixedHeight(1)
        card_lay.addWidget(self.divider)
        quick_row = QHBoxLayout()
        quick_row.setSpacing(6)
        self.pause_resume_btn = QPushButton("Pause")
        self.organize_btn = QPushButton("Sort Now")
        self.undo_btn = QPushButton("Undo")
        self.ai_org_btn = QPushButton("Deep Clean")
        self.ai_org_btn.setToolTip("Reorganize the watched folder into a nested structure")
        for btn, sig in (
            (self.pause_resume_btn, self.pause_resume_requested),
            (self.organize_btn, self.organize_requested),
            (self.undo_btn, self.undo_requested),
            (self.ai_org_btn, self.ai_organize_requested),
        ):
            btn.setCursor(Qt.CursorShape.PointingHandCursor)
            btn.setFixedHeight(28)
            btn.clicked.connect(sig.emit)
            quick_row.addWidget(btn, stretch=1)
        card_lay.addLayout(quick_row)

        self.agent_card.setVisible(False)
        root.addWidget(self.agent_card)

        self.apply_palette(palette)
        self._refit_card_height()

    # ------------------------------------------------------------------ styling
    def apply_palette(self, palette: Palette) -> None:
        self._palette = palette
        self.orb.set_palette(palette)
        dark = palette.name == "dark"
        self.emblem.set_dark(dark)
        card_bg = palette.bg_surface if not dark else "#1C1C1F"
        card_border = palette.border if not dark else "#2C2C31"
        field_bg = "#F4F4F6" if not dark else "#26262B"
        hover = "#EEEEF1" if not dark else "#2E2E34"
        btn_border = "#E4E4E8" if not dark else "#34343A"
        primary = "#1C1C1E" if not dark else "#F2F2F5"
        primary_fg = "#FFFFFF" if not dark else "#1C1C1E"
        self._styles = {
            "hover": hover,
            "border": btn_border,
            "primary": primary,
            "primary_fg": primary_fg,
            "card_bg": card_bg,
        }
        font = "-apple-system, 'SF Pro Text', 'Segoe UI', 'Helvetica Neue', sans-serif"

        self.agent_card.setStyleSheet(
            f"QFrame#FloatingAgentCard {{ background-color: {card_bg}; border: 1px solid {card_border}; border-radius: 14px; }}"
        )
        self.title_lbl.setStyleSheet(
            f"color: {palette.text_primary}; font-family: {font}; font-size: 13px; font-weight: 600; background: transparent; border: none;"
        )
        self.cmd_shell.setStyleSheet(
            f"QFrame#AgentCommandShell {{ background-color: {field_bg}; border: 1px solid transparent; border-radius: 10px; }}"
        )
        self.command_input.setStyleSheet(
            f"QLineEdit {{ background: transparent; border: none; color: {palette.text_primary}; font-family: {font}; font-size: 13px; padding: 0px; "
            f"selection-background-color: {LISTEN_BLUE}; }}"
        )
        self.run_btn.setIcon(render_svg_icon("return", primary_fg, size=15))
        self.run_btn.setStyleSheet(
            f"QPushButton {{ background-color: {primary}; border: none; border-radius: 8px; }}"
            f"QPushButton:hover {{ background-color: {palette.text_secondary}; }}"
        )
        self.response_box.setStyleSheet("QFrame#AgentResponseBox { background: transparent; border: none; }")
        self.reply_lbl.setStyleSheet(
            f"color: {palette.text_primary}; font-family: {font}; font-size: 13px; background: transparent; border: none;"
        )
        self.voice_progress_lbl.setStyleSheet(
            f"color: {palette.text_muted}; font-family: {font}; font-size: 12px; background: transparent; border: none;"
        )
        self.voice_progress_bar.setStyleSheet(
            f"QProgressBar {{ background-color: {field_bg}; border: none; border-radius: 2px; }}"
            f"QProgressBar::chunk {{ background-color: {LISTEN_BLUE}; border-radius: 2px; }}"
        )
        self.divider.setStyleSheet(f"background-color: {card_border}; border: none;")

        self._ghost_css = (
            f"QPushButton {{ background-color: transparent; color: {palette.text_primary}; font-family: {font}; "
            f"border: 1px solid {btn_border}; border-radius: 8px; padding: 0px 10px; font-size: 12px; font-weight: 500; }}"
            f"QPushButton:hover {{ background-color: {hover}; }}"
            f"QPushButton:pressed {{ background-color: {btn_border}; }}"
        )
        self._primary_css = (
            f"QPushButton {{ background-color: {primary}; color: {primary_fg}; font-family: {font}; "
            f"border: 1px solid {primary}; border-radius: 8px; padding: 0px 12px; font-size: 12px; font-weight: 600; }}"
            f"QPushButton:hover {{ background-color: {palette.text_secondary}; border-color: {palette.text_secondary}; }}"
        )
        for b in (self.organize_btn, self.undo_btn, self.ai_org_btn, self.voice_restart_btn, self.mic_settings_btn):
            b.setStyleSheet(self._ghost_css)

        icon_css = (
            f"QPushButton {{ background-color: transparent; border: none; border-radius: 7px; }}"
            f"QPushButton:hover {{ background-color: {hover}; }}"
        )
        self.open_btn.setStyleSheet(icon_css)
        self.collapse_btn.setStyleSheet(icon_css)
        self.open_btn.setIcon(render_svg_icon("open", palette.text_muted, size=16))
        self.collapse_btn.setIcon(render_svg_icon("minus", palette.text_muted, size=16))
        self._icon_css = icon_css
        self._apply_chip_styles()
        self._set_leading_glyph()
        self._refresh_status_pills()

    def _set_leading_glyph(self) -> None:
        if self._captioning:
            pm = render_svg_pixmap("mic", LISTEN_BLUE, size=15)
        else:
            pm = render_svg_pixmap("search", self._palette.text_muted, size=15)
        self.sparkle_lbl.setPixmap(pm)

    def _apply_chip_styles(self) -> None:
        for i, b in enumerate(self.chip_btns):
            b.setStyleSheet(self._primary_css if (self._chip_primary and i == 0) else self._ghost_css)

    def _refresh_status_pills(self) -> None:
        pal = self._palette
        if self._organizing:
            dot, label = SORT_TEAL, "Sorting"
        elif not self._watching:
            dot, label = PAUSE_AMBER, "Paused"
        elif self._hearing:
            dot, label = LISTEN_BLUE, "Listening"
        else:
            dot, label = DROP_GREEN, "Watching"
        if self._pending_count > 0:
            label = f"{label} · {self._pending_count} pending"
        self.status_pill.setText(
            f'<span style="color:{dot}; font-size:9px;">&#9679;</span>&nbsp;'
            f'<span style="color:{pal.text_muted};">{html.escape(label)}</span>'
        )
        self.status_pill.setStyleSheet("background: transparent; border: none; font-size: 12px;")
        self.title_lbl.setMinimumWidth(self.title_lbl.sizeHint().width())
        self.status_pill.setMinimumWidth(self.status_pill.sizeHint().width())

        if self._voice_active:
            self.voice_btn.setIcon(render_svg_icon("mic", LISTEN_BLUE, size=16))
            self.voice_btn.setToolTip("Voice commands are on. Click to turn off.")
            self.voice_btn.setStyleSheet(
                "QPushButton { background-color: rgba(10,132,255,0.12); border: none; border-radius: 7px; }"
                "QPushButton:hover { background-color: rgba(10,132,255,0.20); }"
            )
        else:
            self.voice_btn.setIcon(render_svg_icon("mic_off", pal.text_muted, size=16))
            self.voice_btn.setToolTip("Voice commands are off. Click to turn on.")
            self.voice_btn.setStyleSheet(self._icon_css)

        if self._replies_on:
            self.speaker_btn.setIcon(render_svg_icon("speaker", pal.text_secondary, size=16))
            self.speaker_btn.setToolTip("Spoken replies are on. Click to mute.")
        else:
            self.speaker_btn.setIcon(render_svg_icon("speaker_off", pal.text_muted, size=16))
            self.speaker_btn.setToolTip("Spoken replies are muted. Click to unmute.")
        self.speaker_btn.setStyleSheet(self._icon_css)

        if not self._watching:
            self.pause_resume_btn.setText("Resume")
            self.pause_resume_btn.setStyleSheet(self._primary_css)
        else:
            self.pause_resume_btn.setText("Pause")
            self.pause_resume_btn.setStyleSheet(self._ghost_css)
        self._sync_emblem(self.orb._eye_open)

    # ------------------------------------------------------------------ reply rendering
    def _format_reply(self, text: str) -> str:
        """Plain text -> rich text: first line as a heading when the reply has several lines."""
        if not text:
            return ""
        if text.lstrip().startswith("<"):
            return text
        pal = self._palette
        lines = [ln for ln in text.split("\n")]
        if len(lines) == 1:
            return html.escape(lines[0], quote=False)
        head = html.escape(lines[0], quote=False)
        rest = "<br>".join(html.escape(ln, quote=False) for ln in lines[1:])
        return (
            f'<div style="font-weight:600; margin-bottom:3px;">{head}</div>'
            f'<div style="color:{pal.text_secondary}; line-height:140%;">{rest}</div>'
        )

    def set_replies_enabled(self, enabled: bool) -> None:
        """Reflect the spoken-replies setting on the speaker button."""
        if bool(enabled) != self._replies_on:
            self._replies_on = bool(enabled)
            self._refresh_status_pills()

    def set_suggestions(self, suggestions: List[Tuple[str, str]], primary_first: bool = False) -> None:
        """Show up to three follow-up buttons under the reply; each runs its command when clicked."""
        items = list(suggestions or [])[: self.MAX_CHIPS]
        self._chip_cmds = [cmd for _label, cmd in items]
        self._chip_primary = bool(primary_first)
        for i, b in enumerate(self.chip_btns):
            if i < len(items):
                b.setText(items[i][0])
                b.setVisible(True)
            else:
                b.setVisible(False)
        self._apply_chip_styles()
        self.chips_wrap.setVisible(bool(items))
        self._refit_card_height()
        self._clamp_to_screen()

    def _on_chip(self, idx: int) -> None:
        if 0 <= idx < len(self._chip_cmds):
            cmd = self._chip_cmds[idx]
            self.set_suggestions([])
            self.command_submitted.emit(cmd)

    def _sync_emblem(self, eye_open: float = 1.0) -> None:
        self.emblem.set_state(
            watching=self._watching,
            organizing=self._organizing,
            activated=self._activated,
            hearing=self._hearing,
            eye_open=eye_open,
        )

    def is_expanded(self) -> bool:
        return self._expanded

    def _refit_card_height(self) -> None:
        """Idempotently compute exact widths & wrapped heights so the card never clips or grows across polls."""
        card_w = self.CARD_W
        wrap_w = card_w - 32  # card horizontal margins (28) + response_box margins (4)
        self.agent_card.setFixedWidth(card_w)

        # Reset label + container constraints before measuring so repeated polls NEVER ratchet height.
        for widget in (
            self.reply_lbl,
            self.voice_progress_lbl,
            self.voice_progress_wrap,
            self.response_box,
            self.agent_card,
        ):
            widget.setMinimumHeight(0)
            widget.setMaximumHeight(16777215)

        reply_txt = self.reply_lbl.text()
        self.reply_lbl.setFixedWidth(wrap_w)
        reply_h = max(18, self.reply_lbl.heightForWidth(wrap_w)) if reply_txt else 0
        self.reply_lbl.setFixedHeight(reply_h)
        self.reply_lbl.setVisible(bool(reply_txt))

        show_vp = not self.voice_progress_wrap.isHidden()
        vp_txt = self.voice_progress_lbl.text() if show_vp else ""
        self.voice_progress_lbl.setFixedWidth(wrap_w)
        vp_lbl_h = max(18, self.voice_progress_lbl.heightForWidth(wrap_w)) if vp_txt else 0
        self.voice_progress_lbl.setFixedHeight(vp_lbl_h)

        for container in (self.voice_progress_wrap, self.response_box, self.agent_card, self):
            lay = container.layout()
            if lay is not None:
                lay.invalidate()
                lay.activate()

        if show_vp and self.voice_progress_wrap.layout() is not None:
            vp_h = self.voice_progress_wrap.layout().sizeHint().height()
            self.voice_progress_wrap.setFixedHeight(vp_h)
        else:
            self.voice_progress_wrap.setFixedHeight(0)

        if self.response_box.layout() is not None:
            self.response_box.layout().invalidate()
            self.response_box.layout().activate()
            self.response_box.setFixedHeight(self.response_box.layout().sizeHint().height())

        if self._expanded:
            if self.agent_card.layout() is not None:
                self.agent_card.layout().invalidate()
                self.agent_card.layout().activate()
            card_h = self.agent_card.layout().sizeHint().height()
            self.agent_card.setFixedSize(card_w, card_h)
            total_h = self.orb.height() + 6 + card_h + 16
            self.setFixedSize(card_w + 16, total_h)
        else:
            orb_sz = self.orb.sizeHint()
            self.setFixedSize(orb_sz.width() + 16, orb_sz.height() + 16)

    def set_expanded(self, expanded: bool) -> None:
        self._expanded = bool(expanded)
        self.orb.setVisible(True)
        self.agent_card.setVisible(self._expanded)
        self._refit_card_height()
        self._clamp_to_screen()
        if self._expanded:
            self.command_input.setFocus(Qt.FocusReason.ShortcutFocusReason)

    def _toggle_expanded(self) -> None:
        self.set_expanded(not self._expanded)

    def show_minimized_cartoon(self) -> None:
        """Show the floating folder tile when the main window minimizes."""
        self.set_expanded(False)
        self.orb.trigger_blink()
        if os.environ.get("QT_QPA_PLATFORM") != "offscreen":
            self.show()
            self.raise_()
            configure_macos_floating_popup(int(self.winId()), order_front=True)
        else:
            self.show()
        self.orb._sync_animations()

    def activate_expanded(self, message: str = "") -> None:
        """Expand the panel and acknowledge on the tile (wake word, hotkey or a notification)."""
        self._activated = True
        self._wake_flash_timer.start()
        if message:
            self.reply_lbl.setText(self._format_reply(message))
        self.set_expanded(True)
        self.orb.trigger_blink()
        if os.environ.get("QT_QPA_PLATFORM") != "offscreen":
            self.show()
            self.raise_()
            self.activateWindow()
        self._sync_orb()
        self._sync_emblem(self.orb._eye_open)

    def set_reply_text(self, text: str) -> None:
        self.reply_lbl.setText(self._format_reply(text))
        self._refit_card_height()
        self._clamp_to_screen()

    def set_caption(self, text: str) -> None:
        """Live caption of what the microphone is hearing, shown in the command box."""
        txt = " ".join((text or "").split())
        self._captioning = bool(txt)
        if txt:
            if len(txt) > 56:
                txt = "…" + txt[-55:]
            self.command_input.setPlaceholderText(txt[:1].upper() + txt[1:])
        else:
            self.command_input.setPlaceholderText(self.DEFAULT_PLACEHOLDER)
        self._set_leading_glyph()

    def set_voice_download_state(
        self,
        visible: bool,
        text: str = "",
        percent: int = -1,
        show_restart: bool = False,
        show_mic_settings: bool = False,
    ) -> None:
        """Show live macOS speech-pack download progress or permission helper cleanly."""
        self.voice_progress_wrap.setVisible(bool(visible))
        if visible:
            self.voice_progress_lbl.setText(text or "Preparing on-device speech recognition.")
            if percent < 0:
                self.voice_progress_bar.setRange(0, 0)
                self.voice_progress_bar.setVisible(True)
            elif percent == 0:
                self.voice_progress_bar.setVisible(False)
            else:
                self.voice_progress_bar.setVisible(True)
                self.voice_progress_bar.setRange(0, 100)
                self.voice_progress_bar.setValue(max(0, min(100, int(percent))))
            self.voice_restart_btn.setVisible(bool(show_restart))
            self.mic_settings_btn.setVisible(bool(show_mic_settings))
        self._refit_card_height()
        self._clamp_to_screen()

    def set_hearing_state(self, hearing: bool, level: float = 0.0) -> None:
        """Reflect live microphone activity on the tile ring and header status."""
        changed = bool(hearing) != self._hearing
        self._hearing = bool(hearing)
        self._hearing_level = max(0.0, min(1.0, float(level)))
        if self._hearing:
            self._hearing_decay_timer.start()
        else:
            self._hearing_decay_timer.stop()
        self.orb.set_hearing_state(self._hearing, self._hearing_level)
        if changed:
            self._refresh_status_pills()

    def _clear_wake_flash(self) -> None:
        self._activated = False
        self._sync_orb()
        self._sync_emblem(self.orb._eye_open)

    def set_agent_state(
        self,
        *,
        watching: Optional[bool] = None,
        organizing: Optional[bool] = None,
        pending_count: Optional[int] = None,
        voice_active: Optional[bool] = None,
        voice_detail: str = "",
    ) -> None:
        if watching is not None:
            self._watching = bool(watching)
        if organizing is not None:
            self._organizing = bool(organizing)
        if pending_count is not None:
            self._pending_count = max(0, int(pending_count))
        if voice_active is not None:
            self._voice_active = bool(voice_active)
        if voice_detail:
            self.voice_btn.setToolTip(voice_detail)
        self._refresh_status_pills()
        self._sync_orb()

    def _sync_orb(self) -> None:
        self.orb.set_visual_state(
            watching=self._watching,
            organizing=self._organizing,
            voice_active=self._voice_active,
            activated=self._activated,
            pending_count=self._pending_count,
        )

    def _submit_input(self) -> None:
        txt = self.command_input.text().strip()
        if not txt:
            return
        self.command_input.clear()
        self.set_suggestions([])
        self.command_submitted.emit(txt)

    def _move_by_delta(self, delta: QPoint) -> None:
        self.move(self.pos() + delta)

    def _clamp_to_screen(self) -> None:
        app = QApplication.instance()
        scr = QApplication.screenAt(self.pos()) or (app.primaryScreen() if app else None)
        if scr is None:
            return
        avail = scr.availableGeometry()
        x = max(avail.left() + 8, min(avail.right() - self.width() - 8, self.x()))
        y = max(avail.top() + 8, min(avail.bottom() - self.height() - 8, self.y()))
        self.move(x, y)

    def _emit_clamped_position(self) -> None:
        self._clamp_to_screen()
        self.position_changed.emit(self.x(), self.y())

    def place_default_or_saved(self, saved_pos: str = "") -> None:
        placed = False
        if saved_pos and "," in saved_pos:
            try:
                xs, ys = saved_pos.split(",", 1)
                self.move(int(xs.strip()), int(ys.strip()))
                self._clamp_to_screen()
                placed = True
            except ValueError:
                placed = False
        if not placed:
            app = QApplication.instance()
            scr = app.primaryScreen() if app else None
            if scr is not None:
                avail = scr.availableGeometry()
                self.move(avail.right() - self.width() - 28, avail.bottom() - self.height() - 96)

    def mousePressEvent(self, event) -> None:  # noqa: N802
        if event.button() == Qt.MouseButton.LeftButton and self._expanded:
            self._hdr_drag_origin = event.globalPosition().toPoint()
        super().mousePressEvent(event)

    def mouseMoveEvent(self, event) -> None:  # noqa: N802
        if self._hdr_drag_origin is not None and (event.buttons() & Qt.MouseButton.LeftButton):
            cur = event.globalPosition().toPoint()
            self.move(self.pos() + (cur - self._hdr_drag_origin))
            self._hdr_drag_origin = cur
            event.accept()
            return
        super().mouseMoveEvent(event)

    def mouseReleaseEvent(self, event) -> None:  # noqa: N802
        if self._hdr_drag_origin is not None:
            self._hdr_drag_origin = None
            self._emit_clamped_position()
        super().mouseReleaseEvent(event)

    def dragEnterEvent(self, event) -> None:  # noqa: N802
        self.orb.dragEnterEvent(event)

    def dragLeaveEvent(self, event) -> None:  # noqa: N802
        self.orb.dragLeaveEvent(event)

    def dropEvent(self, event) -> None:  # noqa: N802
        self.orb.dropEvent(event)

    def showEvent(self, event) -> None:  # noqa: N802
        super().showEvent(event)
        if not self._mac_configured:
            self._mac_configured = True
            configure_macos_floating_popup(int(self.winId()), order_front=False)

    def shutdown(self) -> None:
        self._wake_flash_timer.stop()
        self._hearing_decay_timer.stop()
        self.orb.stop()
        self.close()
