"""Always-on-top Sunny: a quiet tile on the desktop, and a top bar while Sunny is working."""

from __future__ import annotations

import html
import math
import os
import re
import time
from pathlib import Path
from typing import List, Optional, Tuple

from PySide6.QtCore import (
    QEasingCurve,
    QEvent,
    QPoint,
    QPointF,
    QRectF,
    Qt,
    QTimer,
    QVariantAnimation,
    Signal,
)
from PySide6.QtGui import (
    QBrush,
    QColor,
    QConicalGradient,
    QFont,
    QImage,
    QLinearGradient,
    QPainter,
    QPainterPath,
    QPen,
    QPixmap,
    QRadialGradient,
)
from PySide6.QtWidgets import (
    QApplication,
    QFrame,
    QHBoxLayout,
    QLabel,
    QLineEdit,
    QProgressBar,
    QPushButton,
    QScrollArea,
    QSizePolicy,
    QVBoxLayout,
    QWidget,
)

from dropsort.ui.dialogs import _apply_dialog_card_shadow
from dropsort.ui.icons import render_svg_icon, render_svg_pixmap
from dropsort.ui.macos_native import configure_macos_floating_popup
from dropsort.ui.mascot import (
    MASCOT_GREETING,
    MASCOT_NAME,
    MASCOT_SUBTITLE,
    MASCOT_TAGLINE,
    SOFT_MUTED,
    AnimatedSunnyWidget,
    draw_sunny_mascot,
    motion_for_state,
    sky_magic_color,
    soft_card_stylesheet,
    soft_holo_button_qss,
)
from dropsort.ui.theme import Palette, bar_chrome

# Stage colors — readable at a glance on the floating mascot.
LISTEN_BLUE = "#0A84FF"
THINK_INDIGO = "#5E5CE6"
SORT_TEAL = "#30B0C7"
PAUSE_AMBER = "#FF9F0A"


def _orb_reduces_motion() -> bool:
    from dropsort.ui.notch import system_reduces_motion

    return system_reduces_motion()
DROP_GREEN = "#34C759"
READY_GRAY = "#8E8E93"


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
    """Draggable Sunny tile with stage-colored rings: listen / think / sort / done / paused."""

    clicked = Signal()
    drag_moved = Signal(QPoint)
    drag_finished = Signal()
    files_dropped = Signal(list)

    # stage -> (hex color, short label for tooltip)
    STAGE_META = {
        "drop": (DROP_GREEN, "Drop files to sort"),
        "listening": (LISTEN_BLUE, "Listening"),
        "thinking": (THINK_INDIGO, "Thinking"),
        "sorting": (SORT_TEAL, "Sorting"),
        "done": (DROP_GREEN, "Done"),
        "paused": (PAUSE_AMBER, "Paused"),
        "ready": (DROP_GREEN, "Ready"),
        "idle": (READY_GRAY, "Idle"),
    }

    def __init__(self, palette: Palette, parent: Optional[QWidget] = None) -> None:
        super().__init__(parent)
        self._palette = palette
        self._watching = True
        self._organizing = False
        self._thinking = False
        self._voice_active = False
        self._activated = False
        self._hearing = False
        self._hearing_level = 0.0
        self._level_smooth = 0.0
        self._drag_hover = False
        self._hovered = False
        self._pending_count = 0
        self._done_left = 0.0  # seconds of green "done" flash remaining
        self._t = 0.0
        self._eye_open = 1.0
        self._blink_gap = 2.5
        self._drag_origin: Optional[QPoint] = None
        self._moved_far = False
        self._last_stage = "idle"

        self.setFixedSize(88, 88)
        self.setCursor(Qt.CursorShape.PointingHandCursor)
        self.setAcceptDrops(True)
        self.setAttribute(Qt.WidgetAttribute.WA_Hover, True)
        self._refresh_stage_tooltip()

        # ~60fps clock for smooth motion (smoothed mic level + multi-harmonic breath)
        self._clock = QTimer(self)
        self._clock.setInterval(16)
        self._clock.timeout.connect(self._on_frame)

        self._blink_anim = QVariantAnimation(self)
        self._blink_anim.setDuration(220)
        self._blink_anim.setEasingCurve(QEasingCurve.Type.InOutSine)
        self._blink_anim.setKeyValueAt(0.0, 1.0)
        self._blink_anim.setKeyValueAt(0.45, 0.06)
        self._blink_anim.setKeyValueAt(1.0, 1.0)
        self._blink_anim.valueChanged.connect(self._on_blink_val)

    def _on_frame(self) -> None:
        stage = self.stage()
        speed = {
            "listening": 1.65,
            "thinking": 1.45,
            "sorting": 1.40,
            "done": 1.20,
            "drop": 1.30,
        }.get(stage, 0.85)
        self._t += 0.016 * speed * math.pi
        if self._done_left > 0:
            self._done_left = max(0.0, self._done_left - 0.016)
        target = self._hearing_level if self._hearing else (0.45 if self._thinking else 0.0)
        self._level_smooth += (target - self._level_smooth) * (0.22 if self._hearing or self._thinking else 0.12)
        if abs(self._level_smooth - target) < 0.002:
            self._level_smooth = target
        if self._blink_anim.state() != QVariantAnimation.State.Running and stage in ("idle", "ready", "paused"):
            self._blink_gap -= 0.016
            if self._blink_gap <= 0:
                self.trigger_blink()
                self._blink_gap = 3.6 + 2.2 * (0.5 + 0.5 * math.sin(self._t))
        if stage != self._last_stage:
            self._last_stage = stage
            self._refresh_stage_tooltip()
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
        thinking: bool = False,
    ) -> None:
        was_busy = self._organizing or self._thinking
        self._watching = watching
        self._organizing = organizing
        self._thinking = bool(thinking)
        self._voice_active = voice_active
        self._activated = activated
        self._pending_count = max(0, int(pending_count))
        # Leaving a busy state → brief green "done" beat
        if was_busy and not (self._organizing or self._thinking) and self._done_left <= 0:
            self.flash_done()
        self._sync_animations()
        self._refresh_stage_tooltip()
        self.update()

    def set_hearing_state(self, hearing: bool, level: float = 0.0) -> None:
        was_hearing = self._hearing
        self._hearing = bool(hearing)
        self._hearing_level = max(0.0, min(1.0, float(level)))
        if self._hearing and not was_hearing:
            self.trigger_blink()
            self._done_left = 0.0
        self._sync_animations()
        self._refresh_stage_tooltip()
        self.update()

    def flash_done(self, seconds: float = 1.8) -> None:
        """Green completed pulse so the collapsed orb clearly says 'finished'."""
        self._done_left = max(0.4, float(seconds))
        self.trigger_blink()
        self._sync_animations()
        self._refresh_stage_tooltip()
        self.update()

    def stage(self) -> str:
        """Current high-level agent stage for color + animation."""
        if self._drag_hover:
            return "drop"
        if self._done_left > 0 and not (self._hearing or self._thinking or self._organizing):
            return "done"
        if self._organizing:
            return "sorting"
        if self._thinking:
            return "thinking"
        if self._hearing or self._activated:
            return "listening"
        if not self._watching:
            return "paused"
        if self._voice_active:
            return "ready"
        return "idle"

    def stage_color(self) -> QColor:
        stage = self.stage()
        if stage in ("thinking", "sorting"):
            return sky_magic_color(self._t)
        hex_c, _ = self.STAGE_META.get(stage, (READY_GRAY, "Idle"))
        return QColor(hex_c)

    def _refresh_stage_tooltip(self) -> None:
        stage = self.stage()
        _, label = self.STAGE_META.get(stage, (READY_GRAY, stage.title()))
        self.setToolTip(
            f"{MASCOT_NAME} · {label}\n"
            f"Click to hide or show chat · Drag to move · Drop files to sort"
        )

    def _sync_animations(self) -> None:
        if self.isVisible() and not self._clock.isActive():
            self._clock.start()

    def stop(self) -> None:
        self._clock.stop()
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

    def note_agent_touch(self) -> None:
        host = self.window()
        note = getattr(host, "note_agent_touch", None)
        if callable(note):
            note()

    def mousePressEvent(self, event) -> None:  # noqa: N802
        if event.button() == Qt.MouseButton.LeftButton:
            self.note_agent_touch()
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

    def _mascot_mood(self) -> str:
        stage = self.stage()
        if stage == "drop":
            return "happy"
        if stage == "thinking":
            return "thinking"
        if stage == "sorting":
            return "sorting"
        if stage == "listening":
            return "listening"
        if stage == "done":
            return "happy"
        if stage == "paused":
            return "paused"
        return "idle"

    def _paint_stage_chrome(self, p: QPainter, tile: QRectF, stage: str, color: QColor) -> None:
        """Bold stage ring / aura so collapsed Sunny is readable without opening chat."""
        ring = tile.adjusted(-5.0, -5.0, 5.0, 5.0)
        breath = 0.5 + 0.5 * math.sin(self._t * 1.4)
        level = self._level_smooth

        # Soft colored halo behind the tile for active stages
        if stage in ("listening", "thinking", "sorting", "done", "drop", "paused"):
            glow = QColor(color)
            glow.setAlpha(int(28 + 36 * breath + 40 * level) if stage != "paused" else 40)
            rad = tile.width() * (0.62 + 0.04 * breath + 0.05 * level)
            rg = QRadialGradient(tile.center(), rad)
            rg.setColorAt(0.55, QColor(0, 0, 0, 0))
            rg.setColorAt(0.82, glow)
            fade = QColor(color)
            fade.setAlpha(0)
            rg.setColorAt(1.0, fade)
            p.setPen(Qt.PenStyle.NoPen)
            p.setBrush(rg)
            p.drawEllipse(tile.center(), rad, rad)

        p.setBrush(Qt.BrushStyle.NoBrush)
        if stage == "listening":
            # Pulsing blue ring + mic-energy arcs
            c = QColor(color)
            c.setAlpha(int(150 + 90 * breath + 60 * level))
            pen = QPen(c, 2.6 + 1.2 * level)
            pen.setCapStyle(Qt.PenCapStyle.RoundCap)
            p.setPen(pen)
            p.drawEllipse(ring)
            # Outer echo ring
            echo = QColor(color)
            echo.setAlpha(int(50 + 70 * (1.0 - breath)))
            p.setPen(QPen(echo, 1.6))
            p.drawEllipse(ring.adjusted(-3.0 - 2.0 * level, -3.0 - 2.0 * level, 3.0 + 2.0 * level, 3.0 + 2.0 * level))
        elif stage in ("thinking", "sorting"):
            # Sky magic ring while Sunny looks, clicks, or otherwise works.
            magic = QConicalGradient(tile.center(), math.degrees(self._t) % 360.0)
            magic.setColorAt(0.00, QColor(64, 200, 255, 235))
            magic.setColorAt(0.22, QColor(90, 140, 255, 235))
            magic.setColorAt(0.45, QColor(168, 110, 255, 235))
            magic.setColorAt(0.68, QColor(255, 146, 168, 230))
            magic.setColorAt(0.86, QColor(255, 186, 112, 230))
            magic.setColorAt(1.00, QColor(64, 200, 255, 235))
            pen = QPen(QBrush(magic), 2.8)
            pen.setCapStyle(Qt.PenCapStyle.RoundCap)
            p.setPen(pen)
            p.drawEllipse(ring)
            echo = QColor(color)
            echo.setAlpha(70)
            p.setPen(QPen(echo, 1.4))
            p.drawEllipse(ring.adjusted(-2.4, -2.4, 2.4, 2.4))
            # Three small lights orbit the ring while Sunny works.
            if not _orb_reduces_motion():
                p.setPen(Qt.PenStyle.NoPen)
                radius = ring.width() / 2.0
                for i, rgb in enumerate(((64, 200, 255), (168, 110, 255), (255, 186, 112))):
                    ang = self._t * 1.7 + i * (2.0 * math.pi / 3.0)
                    dot = QColor(*rgb, 230)
                    p.setBrush(dot)
                    p.drawEllipse(
                        QPointF(
                            tile.center().x() + math.cos(ang) * radius,
                            tile.center().y() + math.sin(ang) * radius,
                        ),
                        2.3,
                        2.3,
                    )
        elif stage == "done":
            # Full green ring that softens as the flash ends
            fade = max(0.15, min(1.0, self._done_left / 1.8))
            c = QColor(color)
            c.setAlpha(int(220 * fade))
            pen = QPen(c, 3.0)
            pen.setCapStyle(Qt.PenCapStyle.RoundCap)
            p.setPen(pen)
            p.drawEllipse(ring)
            # Tiny checkmark
            if fade > 0.25:
                check = QColor(color)
                check.setAlpha(int(230 * fade))
                pen_c = QPen(check, 2.4)
                pen_c.setCapStyle(Qt.PenCapStyle.RoundCap)
                pen_c.setJoinStyle(Qt.PenJoinStyle.RoundJoin)
                p.setPen(pen_c)
                cx, cy = tile.center().x(), tile.center().y() + tile.height() * 0.34
                p.drawLine(QPointF(cx - 5, cy), QPointF(cx - 1.5, cy + 4))
                p.drawLine(QPointF(cx - 1.5, cy + 4), QPointF(cx + 6.5, cy - 5))
        elif stage == "drop":
            c = QColor(color)
            c.setAlpha(int(160 + 70 * breath))
            p.setPen(QPen(c, 2.6))
            p.drawEllipse(ring)
        elif stage == "paused":
            c = QColor(color)
            c.setAlpha(200)
            p.setPen(QPen(c, 2.2))
            p.drawEllipse(ring)
            # Pause bars inside the dot area feel — small bars near bottom of ring
            bar = QColor(color)
            bar.setAlpha(220)
            p.setPen(Qt.PenStyle.NoPen)
            p.setBrush(bar)
            bx = tile.center().x()
            by = tile.bottom() + 1.0
            p.drawRoundedRect(QRectF(bx - 5.0, by - 1.0, 2.4, 7.0), 1.0, 1.0)
            p.drawRoundedRect(QRectF(bx + 2.6, by - 1.0, 2.4, 7.0), 1.0, 1.0)
        elif stage == "ready":
            # Quiet green breath — voice on, waiting for wake word
            c = QColor(color)
            c.setAlpha(int(70 + 50 * breath))
            p.setPen(QPen(c, 1.8))
            p.drawEllipse(ring)

    def paintEvent(self, event) -> None:  # noqa: N802
        p = QPainter(self)
        p.setRenderHint(QPainter.RenderHint.Antialiasing)
        pal = self._palette
        dark = pal.name == "dark"
        stage = self.stage()
        stage_c = self.stage_color()
        press = 1.0 - 0.04 * (1.0 - self._eye_open)
        hover_lift = 1.04 if (self._hovered or self._drag_hover) else 1.0

        size = min(self.width(), self.height()) * (66.0 / 88.0) * press * hover_lift
        cx, cy = self.width() / 2.0, self.height() / 2.0
        tile = QRectF(cx - size / 2.0, cy - size / 2.0, size, size)

        # Soft layered shadow under the elevated tile
        p.setPen(Qt.PenStyle.NoPen)
        for i, a in enumerate((14, 9, 5) if not dark else (50, 32, 18)):
            spread = 2.2 + i * 2.0
            p.setBrush(QColor(0, 0, 0, a))
            p.drawEllipse(tile.adjusted(-spread, -spread + 2.2, spread, spread + 3.2))

        # Modern surface: soft vertical wash
        if dark:
            wash = QLinearGradient(tile.topLeft(), tile.bottomLeft())
            wash.setColorAt(0.0, QColor("#22252E"))
            wash.setColorAt(1.0, QColor("#171920"))
            p.setBrush(wash)
        else:
            wash = QLinearGradient(tile.topLeft(), tile.bottomLeft())
            wash.setColorAt(0.0, QColor("#FFFFFF"))
            wash.setColorAt(1.0, QColor("#F3F4F7"))
            p.setBrush(wash)
        border = QColor(pal.border)
        if stage not in ("idle",):
            border = QColor(stage_c)
            border.setAlpha(180 if stage != "ready" else 120)
        elif self._hovered:
            border = QColor(pal.text_muted)
        p.setPen(QPen(border, 1.15 if stage == "idle" else 1.4))
        p.drawEllipse(tile)

        mood = self._mascot_mood()
        # Floor the energy so Sunny visibly listens / works even with a quiet mic
        if stage == "listening":
            level = max(0.55, self._level_smooth)
        elif stage == "thinking":
            level = max(0.5, self._level_smooth)
        elif stage == "sorting":
            level = max(0.45, self._level_smooth)
        else:
            level = self._level_smooth
        hearingish = stage == "listening"
        bounce, squash, pulse, arm, sway = motion_for_state(
            t=self._t, mood=mood, level=level, hearing=hearingish
        )

        mark = tile.adjusted(size * 0.06, size * 0.04, -size * 0.06, -size * 0.05)
        draw_sunny_mascot(
            p,
            mark,
            mood=mood,
            eye_open=self._eye_open,
            with_glow=True,
            pulse=pulse,
            listen_level=level if stage in ("listening", "thinking", "sorting") else 0.0,
            bounce=bounce,
            squash=squash,
            arm_phase=arm,
            sway=sway,
        )

        self._paint_stage_chrome(p, tile, stage, stage_c)

        # Pending count: soft capsule, top-right
        if self._pending_count > 0:
            txt = str(min(99, self._pending_count)) + ("+" if self._pending_count > 99 else "")
            f = QFont(self.font())
            f.setPixelSize(10)
            f.setWeight(QFont.Weight.DemiBold)
            p.setFont(f)
            pw = max(18.0, p.fontMetrics().horizontalAdvance(txt) + 10.0)
            pill = QRectF(tile.right() - pw + 4.0, tile.top() - 2.0, pw, 18.0)
            p.setPen(QPen(QColor(pal.bg_surface), 2.0))
            p.setBrush(QColor("#1C1C1E") if not dark else QColor("#E5E5EA"))
            p.drawRoundedRect(pill, 9.0, 9.0)
            p.setPen(QColor("#FFFFFF") if not dark else QColor("#1C1C1E"))
            p.drawText(pill, int(Qt.AlignmentFlag.AlignCenter), txt)

        # Always-on stage color dot (bottom-right) — readable even when ring is subtle
        d = 11.0 if stage not in ("idle",) else 8.0
        pulse_d = d + (1.5 * (0.5 + 0.5 * math.sin(self._t * 2.0)) if stage in ("listening", "thinking", "sorting") else 0.0)
        dot = QRectF(tile.right() - pulse_d + 2.0, tile.bottom() - pulse_d + 2.0, pulse_d, pulse_d)
        rim = QColor("#FFFFFF" if not dark else "#171920")
        p.setPen(QPen(rim, 2.0))
        p.setBrush(stage_c)
        p.drawEllipse(dot)
        p.end()


class _AgentHeaderEmblem(AnimatedSunnyWidget):
    """Tiny Sunny in the panel header; mood follows agent state."""

    def __init__(self, parent: Optional[QWidget] = None) -> None:
        super().__init__(size=28, parent=parent)
        self.set_with_glow(False)
        self._watching = True
        self._organizing = False
        self._activated = False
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
        self._eye_open = float(eye_open)
        if organizing:
            self.set_mood("sorting")
            self.set_hearing(False, 0.0)
        elif hearing or activated:
            self.set_hearing(True, max(0.35, getattr(self, "_level_target", 0.35) or 0.35))
        elif not watching:
            self.set_mood("paused")
            self.set_hearing(False, 0.0)
        else:
            self.set_mood("idle")
            self.set_hearing(False, 0.0)


class FloatingFolderAgentWindow(QWidget):
    """Always-on-top desktop agent: a quiet Sunny tile, and a top bar when Sunny is working."""

    command_submitted = Signal(str)
    feedback_given = Signal(bool)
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
    stop_requested = Signal()
    position_changed = Signal(int, int)
    expanded_changed = Signal(bool)

    DEFAULT_PLACEHOLDER = "Talk or type"
    CARD_W = 740
    MAX_CHIPS = 3
    ORB_IDLE = 88
    ORB_BAR = 40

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
        self._thinking = False
        self._chip_primary = False
        self._home_pos: Optional[QPoint] = None
        self._input_hint = ""
        self._step = ""
        self._reply_plain = ""
        self._reply_images: List[str] = []
        self._note_open = True
        self._note_accordion = False
        self._note_dismissed = False
        self._note_press: Optional[QPoint] = None
        self._reduce_motion = False
        self._notch_session = False
        self._bar_dragged = False
        self._reveal = None
        self._reveal_collapsing = False
        self._reveal_skipping = False
        self._focus_after_expand = True
        self._summoned_at = 0.0
        self._touched_at = 0.0

        self.setObjectName("FloatingFolderAgent")
        self.setAttribute(Qt.WidgetAttribute.WA_TranslucentBackground)
        self.setAttribute(Qt.WidgetAttribute.WA_ShowWithoutActivating)
        self.setAcceptDrops(True)
        self.setFocusPolicy(Qt.FocusPolicy.StrongFocus)

        self._wake_flash_timer = QTimer(self)
        self._wake_flash_timer.setSingleShot(True)
        self._wake_flash_timer.setInterval(2000)
        self._wake_flash_timer.timeout.connect(self._clear_wake_flash)

        self._hearing_decay_timer = QTimer(self)
        self._hearing_decay_timer.setSingleShot(True)
        self._hearing_decay_timer.setInterval(700)
        self._hearing_decay_timer.timeout.connect(lambda: self.set_hearing_state(False, 0.0))

        self._root = QVBoxLayout(self)
        self._root.setContentsMargins(8, 8, 8, 8)
        self._root.setSpacing(8)

        self.orb = FloatingFolderOrb(palette, self)
        self.orb.clicked.connect(self._toggle_expanded)
        self.orb.drag_moved.connect(self._move_by_delta)
        self.orb.drag_finished.connect(self._emit_clamped_position)
        self.orb.files_dropped.connect(self.files_dropped.emit)
        self.orb._blink_anim.valueChanged.connect(lambda val: self._sync_emblem(float(val)))
        self._root.addWidget(self.orb, alignment=Qt.AlignmentFlag.AlignLeft)

        # The open agent is the bar. The card keeps the reply, chips, and speech-pack helper.
        self.agent_card = QFrame(self)
        self.agent_card.setObjectName("FloatingAgentCard")
        self.agent_card.setFixedWidth(self.CARD_W)
        card_lay = QVBoxLayout(self.agent_card)
        card_lay.setContentsMargins(0, 0, 0, 0)
        card_lay.setSpacing(8)

        self.bar = QFrame(self.agent_card)
        self.bar.setObjectName("SunnyBar")
        self.bar.setFixedHeight(56)
        _apply_dialog_card_shadow(self.bar, blur=28, y_offset=8, alpha=48)
        self._bar_lay = QHBoxLayout(self.bar)
        self._bar_lay.setContentsMargins(10, 8, 10, 8)
        self._bar_lay.setSpacing(8)
        self._bar_lay.setAlignment(Qt.AlignmentFlag.AlignVCenter)

        self.title_lbl = QLabel("Ready")
        self.title_lbl.setObjectName("SunnyBarState")
        self.title_lbl.setAlignment(Qt.AlignmentFlag.AlignVCenter | Qt.AlignmentFlag.AlignLeft)
        self.title_lbl.setFixedHeight(32)
        self.status_chip = QFrame(self.bar)
        self.status_chip.setObjectName("AgentStatusChip")
        self.status_chip.setFixedHeight(32)
        status_chip_lay = QHBoxLayout(self.status_chip)
        status_chip_lay.setContentsMargins(0, 0, 0, 0)
        status_chip_lay.setSpacing(0)
        status_chip_lay.setAlignment(Qt.AlignmentFlag.AlignVCenter)
        self.status_pill = QLabel("")
        self.status_pill.setTextFormat(Qt.TextFormat.PlainText)
        self.status_pill.setAlignment(Qt.AlignmentFlag.AlignVCenter | Qt.AlignmentFlag.AlignLeft)
        self.status_pill.setFixedHeight(32)
        self.status_pill.setSizePolicy(QSizePolicy.Policy.Minimum, QSizePolicy.Policy.Fixed)
        status_chip_lay.addWidget(self.status_pill)

        self.command_input = QLineEdit()
        self.command_input.setPlaceholderText(self.DEFAULT_PLACEHOLDER)
        self.command_input.setMinimumWidth(210)
        self.command_input.setFixedHeight(32)
        self.command_input.setAlignment(Qt.AlignmentFlag.AlignVCenter)
        self.command_input.returnPressed.connect(self._submit_input)

        self.voice_btn = QPushButton("Mic")
        self.speaker_btn = QPushButton("")
        self.stop_btn = QPushButton("Stop")
        self.open_btn = QPushButton("")
        self.collapse_btn = QPushButton("")
        self.run_btn = QPushButton("")
        self.voice_btn.setFixedHeight(32)
        self.voice_btn.setCursor(Qt.CursorShape.PointingHandCursor)
        self.voice_btn.setToolTip("Voice commands")
        self.speaker_btn.setFixedSize(28, 28)
        self.speaker_btn.setCursor(Qt.CursorShape.PointingHandCursor)
        self.speaker_btn.setToolTip("Spoken replies")
        self.stop_btn.setFixedHeight(32)
        self.stop_btn.setCursor(Qt.CursorShape.PointingHandCursor)
        self.stop_btn.setToolTip("Stop Sunny")
        for hidden in (self.open_btn, self.collapse_btn, self.run_btn):
            hidden.setFixedSize(1, 1)
            hidden.setVisible(False)
        self.voice_btn.clicked.connect(lambda: self.voice_toggled.emit(not self._voice_active))
        self.speaker_btn.clicked.connect(lambda: self.replies_toggled.emit(not self._replies_on))
        self.stop_btn.clicked.connect(self.stop_requested.emit)
        self.open_btn.clicked.connect(self.open_app_requested.emit)
        self.collapse_btn.clicked.connect(lambda: self.set_expanded(False))
        self.run_btn.clicked.connect(self._submit_input)

        self._bar_lay.addWidget(self.title_lbl, 0, Qt.AlignmentFlag.AlignVCenter)
        self._bar_lay.addWidget(self.status_chip, 0, Qt.AlignmentFlag.AlignVCenter)
        self._bar_lay.addWidget(self.command_input, 1, Qt.AlignmentFlag.AlignVCenter)
        self._bar_lay.addWidget(self.voice_btn, 0, Qt.AlignmentFlag.AlignVCenter)
        self._bar_lay.addWidget(self.speaker_btn, 0, Qt.AlignmentFlag.AlignVCenter)
        self._bar_lay.addWidget(self.stop_btn, 0, Qt.AlignmentFlag.AlignVCenter)
        card_lay.addWidget(self.bar)
        self.learn_lbl = QLabel("Learning · 0/8 rated")
        self.learn_lbl.setObjectName("SunnyLearn")
        self.learn_lbl.setWordWrap(True)
        card_lay.addWidget(self.learn_lbl)

        # Kept so existing state updates still have a mascot to talk to. The bar uses the orb.
        self.welcome_row = QFrame(self.agent_card)
        self.welcome_row.setVisible(False)
        self.emblem = _AgentHeaderEmblem(self.agent_card)
        self.emblem.setVisible(False)
        self.sunny_avatar = AnimatedSunnyWidget(28, self.agent_card)
        self.sunny_avatar.setVisible(False)
        self.subtitle_lbl = QLabel(MASCOT_SUBTITLE, self.agent_card)
        self.subtitle_lbl.setVisible(False)
        self.start_chat_btn = QPushButton(f"Ask {MASCOT_NAME}", self.agent_card)
        self.start_chat_btn.setVisible(False)
        self.start_chat_btn.clicked.connect(self._focus_chat)
        self.agent_eyebrow = QLabel("Sunny", self.agent_card)
        self.agent_eyebrow.setVisible(False)
        self.sparkle_lbl = QLabel(self.agent_card)
        self.sparkle_lbl.setVisible(False)
        self.cmd_shell = QFrame(self.agent_card)
        self.cmd_shell.setVisible(False)
        self.tagline_lbl = QLabel(MASCOT_TAGLINE, self.agent_card)
        self.tagline_lbl.setVisible(False)
        self.divider = QFrame(self.agent_card)
        self.divider.setVisible(False)

        self.response_box = QFrame(self.agent_card)
        self.response_box.setObjectName("AgentResponseBox")
        self.response_box.setSizePolicy(QSizePolicy.Policy.Preferred, QSizePolicy.Policy.Minimum)
        rb_lay = QVBoxLayout(self.response_box)
        rb_lay.setContentsMargins(2, 0, 2, 0)
        rb_lay.setSpacing(8)

        self.note = QFrame(self.response_box)
        self.note.setObjectName("SunnyNote")
        self.note.setCursor(Qt.CursorShape.PointingHandCursor)
        self.note.installEventFilter(self)
        note_lay = QVBoxLayout(self.note)
        note_lay.setContentsMargins(14, 10, 14, 10)
        note_lay.setSpacing(8)
        self.note_head = QWidget(self.note)
        self.note_head.setCursor(Qt.CursorShape.PointingHandCursor)
        self.note_head.installEventFilter(self)
        head_lay = QHBoxLayout(self.note_head)
        head_lay.setContentsMargins(0, 0, 0, 0)
        head_lay.setSpacing(6)
        self.reply_head = QLabel("")
        self.reply_head.setWordWrap(True)
        self.reply_head.setTextFormat(Qt.TextFormat.PlainText)
        self.reply_head.setSizePolicy(QSizePolicy.Policy.Expanding, QSizePolicy.Policy.Minimum)
        self.reply_head.installEventFilter(self)
        head_lay.addWidget(self.reply_head, 1)
        self.note_toggle = QPushButton("")
        self.note_toggle.setFixedSize(22, 22)
        self.note_toggle.setCursor(Qt.CursorShape.PointingHandCursor)
        self.note_toggle.setFocusPolicy(Qt.FocusPolicy.NoFocus)
        self.note_toggle.clicked.connect(self._toggle_note)
        head_lay.addWidget(self.note_toggle, 0, Qt.AlignmentFlag.AlignTop)
        self.note_head.setVisible(False)
        note_lay.addWidget(self.note_head)
        self.reply_images = QWidget(self.note)
        self.reply_images.setVisible(False)
        self.reply_images_lay = QVBoxLayout(self.reply_images)
        self.reply_images_lay.setContentsMargins(0, 2, 0, 4)
        self.reply_images_lay.setSpacing(8)
        note_lay.addWidget(self.reply_images)
        self.reply_lbl = QLabel("")
        self.reply_lbl.setWordWrap(True)
        self.reply_lbl.setTextFormat(Qt.TextFormat.RichText)
        self.reply_lbl.setTextInteractionFlags(Qt.TextInteractionFlag.TextSelectableByMouse)
        self.reply_lbl.setCursor(Qt.CursorShape.IBeamCursor)
        self.reply_lbl.installEventFilter(self)
        self.reply_lbl.setSizePolicy(QSizePolicy.Policy.Preferred, QSizePolicy.Policy.Minimum)
        self.reply_scroll = QScrollArea(self.note)
        self.reply_scroll.setObjectName("SunnyReplyScroll")
        self.reply_scroll.setWidgetResizable(True)
        self.reply_scroll.setFrameShape(QFrame.Shape.NoFrame)
        self.reply_scroll.setHorizontalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOff)
        self.reply_scroll.setVerticalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAsNeeded)
        self.reply_scroll.setWidget(self.reply_lbl)
        self.reply_scroll.setSizePolicy(QSizePolicy.Policy.Preferred, QSizePolicy.Policy.Minimum)
        note_lay.addWidget(self.reply_scroll)

        self.feedback_wrap = QWidget()
        feedback_lay = QHBoxLayout(self.feedback_wrap)
        feedback_lay.setContentsMargins(0, 0, 0, 0)
        feedback_lay.setSpacing(6)
        self.thumb_up_btn = QPushButton("")
        self.thumb_down_btn = QPushButton("")
        for btn, tip in ((self.thumb_up_btn, "That worked"), (self.thumb_down_btn, "That missed")):
            btn.setFixedSize(28, 28)
            btn.setCursor(Qt.CursorShape.PointingHandCursor)
            btn.setFocusPolicy(Qt.FocusPolicy.NoFocus)
            btn.setToolTip(tip)
            btn.setAccessibleName(tip)
        self.thumb_up_btn.clicked.connect(lambda: self._on_feedback(True))
        self.thumb_down_btn.clicked.connect(lambda: self._on_feedback(False))
        feedback_lay.addWidget(self.thumb_up_btn)
        feedback_lay.addWidget(self.thumb_down_btn)
        feedback_lay.addStretch(1)
        self.feedback_wrap.setVisible(False)
        self._feedback_on = False
        note_lay.addWidget(self.feedback_wrap)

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
        note_lay.addWidget(self.chips_wrap)
        self.note.setVisible(False)
        rb_lay.addWidget(self.note, alignment=Qt.AlignmentFlag.AlignLeft)

        self.voice_progress_wrap = QWidget()
        self.voice_progress_wrap.setSizePolicy(QSizePolicy.Policy.Preferred, QSizePolicy.Policy.Minimum)
        vp_lay = QVBoxLayout(self.voice_progress_wrap)
        vp_lay.setContentsMargins(12, 8, 12, 8)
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
        self.mic_settings_btn.setCursor(Qt.CursorShape.PointingHandCursor)
        self.mic_settings_btn.setToolTip("Open system Microphone and Speech privacy settings")
        self.mic_settings_btn.clicked.connect(self.mic_settings_requested.emit)
        self.mic_settings_btn.setVisible(False)
        self.voice_restart_btn = QPushButton("Restart")
        self.voice_restart_btn.setFixedHeight(28)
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

        # Sorter actions stay available to voice and tests; the bar itself stays quiet.
        self.pause_resume_btn = QPushButton("Pause", self.agent_card)
        self.organize_btn = QPushButton("Sort Now", self.agent_card)
        self.undo_btn = QPushButton("Undo", self.agent_card)
        self.ai_org_btn = QPushButton("Deep Clean", self.agent_card)
        self.ai_org_btn.setToolTip("Reorganize the watched folder into a nested structure")
        for btn, sig in (
            (self.pause_resume_btn, self.pause_resume_requested),
            (self.organize_btn, self.organize_requested),
            (self.undo_btn, self.undo_requested),
            (self.ai_org_btn, self.ai_organize_requested),
        ):
            btn.setVisible(False)
            btn.clicked.connect(sig.emit)

        self.agent_card.setVisible(False)
        self._root.addWidget(self.agent_card)

        self.apply_palette(palette)
        self._refit_card_height()

    def set_reduce_motion(self, reduced: bool) -> None:
        self._reduce_motion = bool(reduced)

    def apply_palette(self, palette: Palette) -> None:
        self._palette = palette
        if self._reveal is not None:
            self._reveal.apply_palette(palette)
        self.orb.set_palette(palette)
        dark = palette.name == "dark"
        self.emblem.set_dark(dark)
        font = palette.font_family
        chrome = bar_chrome(palette)
        self.agent_card.setStyleSheet("QFrame#FloatingAgentCard { background: transparent; border: none; }")
        self.bar.setAttribute(Qt.WidgetAttribute.WA_Hover, True)
        self.bar.setStyleSheet(
            f"QFrame#SunnyBar {{ background-color: {chrome.bg}; border: {chrome.border}; "
            f"border-radius: {chrome.radius_bar}px; }}"
            f"QFrame#SunnyBar:hover {{ background-color: {chrome.bg_hover}; }}"
        )
        self.title_lbl.setStyleSheet(
            f"color: {chrome.text}; font-family: {font}; font-size: 13px; font-weight: 650; "
            f"background: transparent; border: none;"
        )
        self.status_chip.setStyleSheet("QFrame#AgentStatusChip { background: transparent; border: none; }")
        self.status_pill.setStyleSheet(
            f"background: transparent; border: none; color: {chrome.text_muted}; "
            f"font-family: {font}; font-size: 13px;"
        )
        self.command_input.setStyleSheet(
            f"QLineEdit {{ background: {chrome.field}; border: 1px solid transparent; "
            f"border-radius: {chrome.radius_ctl}px; color: {chrome.text}; font-family: {font}; "
            f"font-size: 13px; padding: 6px 12px; selection-background-color: {chrome.focus}; }}"
            f"QLineEdit:hover {{ background: {chrome.button_hover}; }}"
            f"QLineEdit:focus {{ border: 1px solid {chrome.focus}; background: {chrome.field}; }}"
            f"QLineEdit::placeholder {{ color: {chrome.placeholder}; }}"
        )
        self.voice_btn.setStyleSheet(
            f"QPushButton {{ background-color: {chrome.button}; color: {chrome.text}; border: none; "
            f"border-radius: {chrome.radius_ctl}px; padding: 0px 12px; font-size: 12px; font-weight: 600; }}"
            f"QPushButton:hover {{ background-color: {chrome.button_hover}; }}"
            f"QPushButton:pressed {{ background-color: {chrome.button_pressed}; }}"
        )
        self.stop_btn.setStyleSheet(
            f"QPushButton {{ background-color: {chrome.primary}; color: {chrome.primary_text}; border: none; "
            f"border-radius: {chrome.radius_ctl}px; padding: 0px 12px; font-size: 12px; font-weight: 650; }}"
            f"QPushButton:hover {{ background-color: {chrome.primary_hover}; }}"
            f"QPushButton:pressed {{ background-color: {chrome.primary_pressed}; }}"
        )
        self.learn_lbl.setStyleSheet(
            f"color: {chrome.text_muted}; font-family: {font}; font-size: 11px; "
            f"background: transparent; border: none; padding: 0px 4px;"
        )
        self.note.setStyleSheet(
            f"QFrame#SunnyNote {{ background-color: {chrome.bg}; border: {chrome.border}; "
            f"border-radius: {chrome.radius_note}px; }}"
        )
        self.reply_lbl.setStyleSheet(
            f"color: {chrome.text}; font-family: {font}; font-size: 14px; background: transparent; border: none;"
        )
        self.reply_scroll.setStyleSheet(
            "QScrollArea#SunnyReplyScroll { background: transparent; border: none; }"
            "QScrollArea#SunnyReplyScroll > QWidget > QWidget { background: transparent; }"
            f"QScrollBar:vertical {{ background: transparent; width: 8px; margin: 2px; }}"
            f"QScrollBar::handle:vertical {{ background: {chrome.text_muted}; border-radius: 4px; min-height: 24px; }}"
            "QScrollBar::add-line:vertical, QScrollBar::sub-line:vertical { height: 0px; }"
        )
        self.reply_head.setStyleSheet(
            f"color: {chrome.text}; font-family: {font}; font-size: 16px; font-weight: 650; "
            f"background: transparent; border: none;"
        )
        self.note_toggle.setStyleSheet(
            "QPushButton { background: transparent; border: none; padding: 0px; }"
        )
        self._sync_note_toggle()
        self.response_box.setStyleSheet("QFrame#AgentResponseBox { background: transparent; border: none; }")
        self.voice_progress_wrap.setStyleSheet(
            f"background-color: {chrome.bg}; border: {chrome.border}; border-radius: {chrome.radius_note}px;"
        )
        self.voice_progress_lbl.setStyleSheet(
            f"color: {chrome.text_muted}; font-family: {font}; font-size: 12px; background: transparent; border: none;"
        )
        self.voice_progress_bar.setStyleSheet(
            f"QProgressBar {{ background-color: {chrome.field}; border: none; border-radius: 2px; }}"
            f"QProgressBar::chunk {{ background-color: {chrome.focus}; border-radius: 2px; }}"
        )
        self._ghost_css = (
            f"QPushButton {{ background-color: {chrome.button}; color: {chrome.text}; "
            f"border: none; border-radius: {chrome.radius_ctl}px; padding: 0px 10px; font-size: 12px; font-weight: 500; }}"
            f"QPushButton:hover {{ background-color: {chrome.button_hover}; }}"
            f"QPushButton:pressed {{ background-color: {chrome.button_pressed}; }}"
        )
        self._primary_css = (
            f"QPushButton {{ background-color: {chrome.primary}; color: {chrome.primary_text}; border: none; "
            f"border-radius: {chrome.radius_ctl}px; padding: 0px 12px; font-size: 12px; font-weight: 600; }}"
            f"QPushButton:hover {{ background-color: {chrome.primary_hover}; }}"
            f"QPushButton:pressed {{ background-color: {chrome.primary_pressed}; }}"
        )
        for b in (self.undo_btn, self.ai_org_btn, self.voice_restart_btn, self.mic_settings_btn, self.pause_resume_btn, self.organize_btn):
            b.setStyleSheet(self._ghost_css)
        self._icon_css = (
            f"QPushButton {{ background-color: transparent; border: none; border-radius: {chrome.radius_ctl}px; }}"
            f"QPushButton:hover {{ background-color: {chrome.button_hover}; }}"
            f"QPushButton:pressed {{ background-color: {chrome.button_pressed}; }}"
        )
        self.speaker_btn.setStyleSheet(self._icon_css)
        for btn, icon in ((self.thumb_up_btn, "thumb_up"), (self.thumb_down_btn, "thumb_down")):
            btn.setStyleSheet(self._icon_css)
            btn.setIcon(render_svg_icon(icon, chrome.text, size=16))
            btn.setIconSize(btn.size())
        self._apply_chip_styles()
        self._set_leading_glyph()
        self._refresh_status_pills()
        if self._reply_plain:
            self._show_reply(self._reply_plain)

    def _focus_chat(self) -> None:
        self.set_expanded(True)
        self.command_input.setFocus(Qt.FocusReason.ShortcutFocusReason)

    def _set_leading_glyph(self) -> None:
        return

    def _apply_chip_styles(self) -> None:
        for i, b in enumerate(self.chip_btns):
            b.setStyleSheet(self._primary_css if (self._chip_primary and i == 0) else self._ghost_css)

    def _phase_word(self) -> str:
        step = (self._step or "").lower()
        for word in ("Researching", "Coding", "Implementing", "Reviewing", "Finalizing", "Working"):
            if word.lower() in step:
                return word
        return "Working"

    def _plain_step(self, text: str) -> str:
        raw = " ".join((text or "").replace("<", " <").split())
        # Drop tags if a reply was already formatted.
        while "<" in raw and ">" in raw:
            start = raw.find("<")
            end = raw.find(">", start)
            if end < 0:
                break
            raw = (raw[:start] + raw[end + 1 :]).strip()
        raw = " ".join(raw.split())
        if len(raw) > 42:
            raw = raw[:41].rstrip() + "…"
        return raw

    def _refresh_status_pills(self) -> None:
        stage = self.orb.stage()
        if self._thinking or self._organizing:
            state = self._phase_word()
        elif self._hearing or self._activated:
            state = "Listening"
        elif not self._watching:
            state = "Paused"
        elif stage == "done":
            state = "Done"
        else:
            state = "Ready"
        self.title_lbl.setText(state)

        step = self._step
        if not step:
            if self._thinking:
                step = "Working on it"
            elif self._organizing:
                step = "Sorting"
            elif self._hearing:
                step = "Listening"
            elif self._pending_count > 0:
                step = f"{self._pending_count} pending"
            elif self._watching:
                step = "Watching"
            else:
                step = "Paused"
        self.status_pill.setText(f"· {step}")
        pill_w = self.status_pill.sizeHint().width()
        self.status_pill.setMinimumWidth(pill_w)
        self.status_pill.setFixedWidth(pill_w)
        self.status_chip.setMinimumWidth(pill_w)
        self.title_lbl.setMinimumWidth(self.title_lbl.sizeHint().width())
        self.status_chip.adjustSize()

        if self._voice_active:
            self.voice_btn.setText("Mic")
            self.voice_btn.setToolTip("Voice commands are on. Click to turn off.")
        else:
            self.voice_btn.setText("Mic")
            self.voice_btn.setToolTip("Voice commands are off. Click to turn on.")

        from dropsort.ui.theme import bar_chrome

        chrome = bar_chrome(self._palette)
        if self._replies_on:
            self.speaker_btn.setIcon(render_svg_icon("speaker", chrome.text, size=15))
            self.speaker_btn.setToolTip("Spoken replies are on. Click to mute.")
        else:
            self.speaker_btn.setIcon(render_svg_icon("speaker_off", chrome.text_muted, size=15))
            self.speaker_btn.setToolTip("Spoken replies are muted. Click to unmute.")

        if not self._watching:
            self.pause_resume_btn.setText("Resume")
        else:
            self.pause_resume_btn.setText("Pause")
        self._sync_emblem(self.orb._eye_open)

    def _format_reply(self, text: str) -> str:
        """Plain text -> rich text: first line as a heading when the reply has several lines."""
        if not text:
            return ""
        if text.lstrip().startswith("<"):
            return text
        lines = [ln for ln in text.split("\n")]
        if len(lines) == 1:
            return self._rich_line(lines[0])
        parts = []
        for ln in lines[1:]:
            if not ln.strip():
                parts.append('<div style="height: 8px;"></div>')
                continue
            parts.append(f'<div style="margin: 0 0 6px 0;">{self._rich_line(ln)}</div>')
        rest = "".join(parts)
        body = bar_chrome(self._palette).text
        return f'<div style="color:{body}; line-height:155%;">{rest}</div>'

    def _rich_line(self, line: str) -> str:
        raw = line.strip()
        escaped = html.escape(raw, quote=False)
        escaped = re.sub(r"\*\*(.+?)\*\*", r"<b>\1</b>", escaped)
        if raw.startswith("#"):
            title = re.sub(r"^#{1,3}\s*", "", escaped)
            muted = bar_chrome(self._palette).text
            return (
                f'<div style="font-size: 15px; font-weight: 650; margin: 12px 0 2px 0; color: {muted};">'
                f"{title}</div>"
            )
        numbered = re.match(r"^(\d+)\.\s+(.*)$", raw)
        if numbered:
            item = re.sub(r"\*\*(.+?)\*\*", r"<b>\1</b>", html.escape(numbered.group(2), quote=False))
            return (
                f'<div style="margin: 10px 0 2px 0;"><b>{numbered.group(1)}.</b> {item}</div>'
            )
        bullet = re.match(r"^([-*•])\s+(.*)$", raw)
        if bullet:
            item = re.sub(r"\*\*(.+?)\*\*", r"<b>\1</b>", html.escape(bullet.group(2), quote=False))
            return f'<div style="margin: 0 0 4px 8px;">• {item}</div>'
        if raw in {"Brief", "Researched"}:
            return f'<div style="margin: 8px 0 2px 0; font-weight: 650;">{escaped}</div>'
        return escaped

    def _reply_lines(self, text: str) -> tuple[str, str]:
        lines = [ln for ln in (text or "").split("\n")]
        if len(lines) <= 1:
            return (text or "").strip(), ""
        head = lines[0].strip()
        body = "\n".join(lines[1:]).strip()
        return head, body

    def _show_reply(self, text: str) -> None:
        head, body = self._reply_lines(text)
        accordion = bool(head and body)
        self._note_dismissed = False
        self._note_accordion = accordion
        self.note_head.setVisible(accordion)
        self.reply_head.setText(head if accordion else "")
        shown = self._format_reply(text)
        self.reply_lbl.setText(shown)
        self._show_reply_images()
        self._sync_note_toggle()

    def _sync_note_toggle(self) -> None:
        if not hasattr(self, "note_toggle"):
            return
        chrome = bar_chrome(self._palette)
        icon = "chevron_down" if self._note_open else "chevron_right"
        # SVG icons need a solid color. The muted chrome color is rgba and paints nothing.
        self.note_toggle.setIcon(render_svg_icon(icon, chrome.text, size=14))
        self.note_toggle.setIconSize(self.note_toggle.size())
        self.note_toggle.setToolTip("Hide details" if self._note_open else "Show details")
        self.note_head.setToolTip(self.note_toggle.toolTip())

    def _toggle_note(self) -> None:
        if not self._note_accordion:
            return
        self._note_open = not self._note_open
        self._sync_note_toggle()
        self._refit_card_height()
        self._clamp_to_screen()

    def _show_reply_images(self) -> None:
        while self.reply_images_lay.count():
            item = self.reply_images_lay.takeAt(0)
            widget = item.widget()
            if widget is not None:
                widget.deleteLater()
        paths = [path for path in getattr(self, "_reply_images", []) if path and Path(path).is_file()]
        self.reply_images.setVisible(bool(paths))
        width = max(160, self.note.width() - 28 if self.note.width() > 40 else 280)
        for path in paths:
            image = QImage(str(path))
            if image.isNull() or image.width() <= 0:
                continue
            pixmap = QPixmap.fromImage(image).scaled(
                width,
                160,
                Qt.AspectRatioMode.KeepAspectRatio,
                Qt.TransformationMode.SmoothTransformation,
            )
            label = QLabel(self.reply_images)
            label.setPixmap(pixmap)
            label.setAlignment(Qt.AlignmentFlag.AlignLeft | Qt.AlignmentFlag.AlignVCenter)
            label.setFixedSize(pixmap.width(), pixmap.height())
            self.reply_images_lay.addWidget(label)

    def _reply_images_height(self, width: int) -> int:
        if not getattr(self, "reply_images", None) or not self.reply_images.isVisible():
            return 0
        extra = 8
        for index in range(self.reply_images_lay.count()):
            widget = self.reply_images_lay.itemAt(index).widget()
            if widget is not None:
                extra += max(72, widget.height()) + 8
        return extra

    def _reply_is_long(self) -> bool:
        text = self._reply_plain or ""
        return len(text) > 420 or text.count("\n") > 10 or bool(getattr(self, "_reply_images", []))

    def _collapse_note(self) -> None:
        """A click on the reply card under the bar puts that card away."""
        if self._note_dismissed or not self.note.isVisible():
            return
        if self._reply_is_long():
            return
        self._note_dismissed = True
        self._refit_card_height()
        self._clamp_to_screen()

    def _note_click_target(self, watched) -> bool:
        return watched in (
            getattr(self, "note", None),
            getattr(self, "reply_lbl", None),
            getattr(self, "note_head", None),
            getattr(self, "reply_head", None),
        )

    def eventFilter(self, watched, event) -> bool:  # noqa: N802
        if self._note_click_target(watched):
            if event.type() == QEvent.Type.MouseButtonPress and event.button() == Qt.MouseButton.LeftButton:
                self._note_press = event.globalPosition().toPoint()
                return False
            if event.type() == QEvent.Type.MouseButtonRelease and event.button() == Qt.MouseButton.LeftButton:
                start = self._note_press
                self._note_press = None
                if start is not None:
                    delta = event.globalPosition().toPoint() - start
                    if abs(delta.x()) < 5 and abs(delta.y()) < 5:
                        self._collapse_note()
                        return True
                return False
        return super().eventFilter(watched, event)

    def set_thinking(self, thinking: bool) -> None:
        """Working on a slow answer: the bar says Working and names the current step."""
        if bool(thinking) == self._thinking:
            if thinking and self._reply_plain:
                self._step = self._plain_step(self._reply_plain)
                self._refresh_status_pills()
            return
        self._thinking = bool(thinking)
        if self._thinking:
            self.orb._done_left = 0.0
            if self._reply_plain:
                self._step = self._plain_step(self._reply_plain)
        else:
            self._step = ""
        self.orb.set_visual_state(
            watching=self._watching,
            organizing=self._organizing,
            voice_active=self._voice_active,
            activated=self._activated,
            pending_count=self._pending_count,
            thinking=self._thinking,
        )
        if self._thinking:
            self.sunny_avatar.set_mood("thinking")
        elif not self._hearing and not self._organizing:
            self.sunny_avatar.set_mood("happy" if self.orb.stage() == "done" else "idle")
        self._refresh_status_pills()
        self._sync_orb()

    def set_replies_enabled(self, enabled: bool) -> None:
        if bool(enabled) != self._replies_on:
            self._replies_on = bool(enabled)
            self._refresh_status_pills()

    def set_feedback_visible(self, visible: bool) -> None:
        self._feedback_on = bool(visible)
        self.feedback_wrap.setVisible(self._feedback_on and not self._note_dismissed)
        self._sync_note()
        self._refit_card_height()
        self._clamp_to_screen()

    def _on_feedback(self, worked: bool) -> None:
        self.set_feedback_visible(False)
        self.feedback_given.emit(bool(worked))

    def set_suggestions(self, suggestions: List[Tuple[str, str]], primary_first: bool = False) -> None:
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
        if items:
            self._note_dismissed = False
        self.chips_wrap.setVisible(bool(items))
        self._sync_note()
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

    def _sync_note(self) -> None:
        text = self._reply_plain or self.reply_lbl.text()
        chips = self.chips_wrap.isVisible() or self._feedback_on
        accordion = self._note_accordion
        # While Sunny is working, the bar already names the step. The note is for the answer.
        progress_only = (
            self._thinking
            and bool(text)
            and not accordion
            and "<br" not in (self.reply_lbl.text() or "")
            and not chips
            and len(self._plain_step(text)) <= 42
        )
        chips_on = bool(self._chip_cmds)
        # Putting the reply away keeps the suggestions. Those are the next step.
        show = (bool(text) or chips) and not progress_only and (not self._note_dismissed or chips_on)
        self.note.setVisible(show)
        body_open = ((not accordion) or self._note_open) and not self._note_dismissed
        body_visible = bool(self.reply_lbl.text()) and show and body_open
        self.reply_lbl.setVisible(body_visible)
        self.reply_scroll.setVisible(body_visible)
        self.note_head.setVisible(show and accordion and not self._note_dismissed)
        self.feedback_wrap.setVisible(show and self._feedback_on and not self._note_dismissed)
        self.chips_wrap.setVisible(show and chips_on)
        self.response_box.setVisible(show or not self.voice_progress_wrap.isHidden())

    def _dock_orb(self, expanded: bool) -> None:
        """Collapsed: the tile sits alone. Expanded: the same tile leads the bar."""
        if expanded:
            if self.orb.parent() is self.bar:
                self.orb.setFixedSize(self.ORB_BAR, self.ORB_BAR)
                return
            self._root.removeWidget(self.orb)
            self.orb.setParent(self.bar)
            self._bar_lay.insertWidget(0, self.orb, 0, Qt.AlignmentFlag.AlignVCenter)
            self.orb.setFixedSize(self.ORB_BAR, self.ORB_BAR)
        else:
            if self.orb.parent() is self:
                self.orb.setFixedSize(self.ORB_IDLE, self.ORB_IDLE)
                return
            self._bar_lay.removeWidget(self.orb)
            self.orb.setParent(self)
            self._root.insertWidget(0, self.orb, 0, Qt.AlignmentFlag.AlignLeft)
            self.orb.setFixedSize(self.ORB_IDLE, self.ORB_IDLE)
        self.orb.setVisible(True)
        self.orb.show()

    def _refit_card_height(self) -> None:
        """Measure the bar and the note so repeated updates never ratchet the height."""
        card_w = self.CARD_W
        wrap_w = card_w - 32
        self.agent_card.setFixedWidth(card_w)
        note_w = card_w - 8 if self._reply_is_long() else min(420, card_w)
        self.note.setFixedWidth(note_w)
        if getattr(self, "_reply_images", None):
            self._show_reply_images()

        for widget in (
            self.reply_head,
            self.note_head,
            self.reply_images,
            self.reply_lbl,
            self.reply_scroll,
            self.voice_progress_lbl,
            self.voice_progress_wrap,
            self.response_box,
            self.note,
            self.agent_card,
        ):
            widget.setMinimumHeight(0)
            widget.setMaximumHeight(16777215)

        reply_txt = self.reply_lbl.text()
        note_inner = self.note.width() - 28
        accordion = self._note_accordion
        head_w = max(96, note_inner - 28) if accordion else max(120, note_inner)
        self.reply_head.setFixedWidth(head_w)
        head_h = max(18, self.reply_head.heightForWidth(head_w)) if accordion and self.reply_head.text() else 0
        self.reply_head.setFixedHeight(head_h)
        self.note_head.setFixedHeight(max(head_h, 22) if accordion else 0)
        body_w = max(120, note_inner - (12 if self._reply_is_long() else 0))
        self.reply_lbl.setFixedWidth(body_w)
        body_open = ((not accordion) or self._note_open) and not self._note_dismissed
        reply_h = max(18, self.reply_lbl.heightForWidth(body_w)) if reply_txt and body_open else 0
        if reply_h and body_open:
            reply_h = max(reply_h, self._reply_images_height(body_w) + (18 if self._reply_plain else 0))
        self.reply_lbl.setMinimumHeight(reply_h)
        self.reply_lbl.setMaximumHeight(16777215)
        self.reply_lbl.resize(body_w, reply_h)
        cap = 300 if self._reply_is_long() else reply_h
        view_h = min(reply_h, cap) if reply_h else 0
        self.reply_images.setFixedWidth(max(120, note_inner))
        image_h = self._reply_images_height(note_inner) if body_open else 0
        self.reply_images.setFixedHeight(image_h)
        self.reply_images.setVisible(bool(image_h))
        self.reply_scroll.setFixedWidth(max(120, note_inner))
        self.reply_scroll.setFixedHeight(view_h)
        self.reply_scroll.verticalScrollBar().setValue(0)
        self._sync_note()

        show_vp = not self.voice_progress_wrap.isHidden()
        vp_txt = self.voice_progress_lbl.text() if show_vp else ""
        self.voice_progress_lbl.setFixedWidth(wrap_w)
        vp_lbl_h = max(18, self.voice_progress_lbl.heightForWidth(wrap_w)) if vp_txt else 0
        self.voice_progress_lbl.setFixedHeight(vp_lbl_h)

        for container in (self.note, self.voice_progress_wrap, self.response_box, self.agent_card, self):
            lay = container.layout()
            if lay is not None:
                lay.invalidate()
                lay.activate()

        if self.note.layout() is not None and self.note.isVisible():
            self.note.layout().invalidate()
            self.note.layout().activate()
            self.note.setFixedHeight(self.note.layout().sizeHint().height())
        elif not self.note.isVisible():
            self.note.setFixedHeight(0)

        if show_vp and self.voice_progress_wrap.layout() is not None:
            vp_h = self.voice_progress_wrap.layout().sizeHint().height()
            self.voice_progress_wrap.setFixedHeight(vp_h)
        else:
            self.voice_progress_wrap.setFixedHeight(0)

        if self.response_box.layout() is not None:
            self.response_box.layout().invalidate()
            self.response_box.layout().activate()
            self.response_box.setFixedHeight(self.response_box.layout().sizeHint().height())

        orb_w = self.ORB_IDLE
        orb_h = self.ORB_IDLE
        if self._expanded:
            if self.agent_card.layout() is not None:
                self.agent_card.layout().invalidate()
                self.agent_card.layout().activate()
            card_h = self.agent_card.layout().sizeHint().height()
            self.agent_card.setFixedSize(card_w, card_h)
            self.setFixedSize(card_w + 16, card_h + 16)
        else:
            self.setFixedSize(orb_w + 16, orb_h + 16)
        self._sync_orb_tooltip()

    def _sync_orb_tooltip(self) -> None:
        if self._expanded:
            self.orb.setToolTip(f"{MASCOT_NAME} · Click to hide\nDrag to move · Drop files to sort")
        else:
            self.orb.setToolTip(f"{MASCOT_NAME} · Click to talk or type\nDrag to move · Drop files to sort")

    def _float_mac(self, order_front: bool = True) -> None:
        if os.environ.get("QT_QPA_PLATFORM") == "offscreen":
            return
        configure_macos_floating_popup(int(self.winId()), order_front=order_front, nonactivating=True)

    def _keep_mascot_afloat(self) -> None:
        self.orb.setVisible(True)
        self.orb.raise_()
        self.orb._sync_animations()
        self.show()
        if os.environ.get("QT_QPA_PLATFORM") != "offscreen":
            self.raise_()
            self._float_mac(order_front=True)

    def set_step(self, text: str) -> None:
        """Name the current step on the bar, without opening a reply note."""
        self._step = self._plain_step(text)
        self._refresh_status_pills()

    def _animate_bar_in(self) -> None:
        """Ease the bar into place. Skipped offscreen so tests see the settled layout."""
        if os.environ.get("QT_QPA_PLATFORM") == "offscreen":
            self.setWindowOpacity(1.0)
            return
        from PySide6.QtCore import QPropertyAnimation

        end = self.pos()
        self.move(end.x(), end.y() + 10)
        self.setWindowOpacity(0.0)
        fade = QPropertyAnimation(self, b"windowOpacity", self)
        fade.setDuration(200)
        fade.setStartValue(0.0)
        fade.setEndValue(1.0)
        fade.setEasingCurve(QEasingCurve.Type.OutCubic)
        rise = QPropertyAnimation(self, b"pos", self)
        rise.setDuration(200)
        rise.setStartValue(self.pos())
        rise.setEndValue(end)
        rise.setEasingCurve(QEasingCurve.Type.OutCubic)
        self._bar_fade = fade
        self._bar_rise = rise
        fade.start()
        rise.start()

    def _place_bar(self) -> None:
        app = QApplication.instance()
        scr = QApplication.screenAt(self.pos()) or (app.primaryScreen() if app else None)
        if scr is None:
            return
        avail = scr.availableGeometry()
        x = avail.left() + max(8, (avail.width() - self.width()) // 2)
        y = avail.top() + 10
        self.move(x, y)

    def _motion_allowed(self) -> bool:
        if os.environ.get("QT_QPA_PLATFORM") == "offscreen":
            return False
        if self._reduce_motion:
            return False
        from dropsort.ui.notch import system_reduces_motion

        return not system_reduces_motion()

    def _bar_screen_rect(self):
        from PySide6.QtCore import QRect

        top_left = self.bar.mapToGlobal(self.bar.rect().topLeft())
        return QRect(top_left, self.bar.size())

    def _ensure_reveal(self):
        if self._reveal is None:
            from dropsort.ui.notch_reveal import NotchReveal

            self._reveal = NotchReveal(self._palette)
            self._reveal.finished.connect(self._on_notch_reveal_finished)
        return self._reveal

    def _begin_notch_reveal(self) -> None:
        """Drop Sunny out of the notch. The bar is already expanded underneath."""
        if not self._motion_allowed():
            self._animate_bar_in()
            return
        self._notch_session = True
        self._bar_dragged = False
        bar_rect = self._bar_screen_rect()
        self.setWindowOpacity(0.0)
        self.hide()
        reveal = self._ensure_reveal()
        if not reveal.play_in(bar_rect):
            self._finish_notch_reveal()

    def _finish_notch_reveal(self) -> None:
        self.setWindowOpacity(1.0)
        self.show()
        self._keep_mascot_afloat()
        if self._focus_after_expand:
            self.command_input.setFocus(Qt.FocusReason.ShortcutFocusReason)

    def _on_notch_reveal_finished(self) -> None:
        if getattr(self, "_reveal_skipping", False):
            return
        if self._reveal_collapsing:
            self._reveal_collapsing = False
            self._collapse_now()
            return
        if self._expanded:
            self._finish_notch_reveal()

    def _collapse_now(self) -> None:
        self._notch_session = False
        self._bar_dragged = False
        self.agent_card.setVisible(False)
        self._dock_orb(False)
        self._refit_card_height()
        if self._home_pos is not None:
            self.move(self._home_pos)
        self._clamp_to_screen()
        self.orb.trigger_blink()
        self._sync_orb_tooltip()
        self.setWindowOpacity(1.0)
        self._keep_mascot_afloat()

    def set_expanded(self, expanded: bool, *, notch_reveal: bool = False, focus_input: bool = True) -> None:
        want = bool(expanded)
        self._focus_after_expand = bool(focus_input)
        if want == self._expanded and self.agent_card.isVisible() == want:
            if want and focus_input:
                self.command_input.setFocus(Qt.FocusReason.ShortcutFocusReason)
            self._keep_mascot_afloat()
            return
        if self._reveal is not None and self._reveal.isVisible():
            self._reveal_skipping = True
            self._reveal.skip()
            self._reveal_skipping = False
        bar_rect = self._bar_screen_rect() if self._expanded else None
        if want and not self._expanded:
            self._home_pos = self.pos()
        self._expanded = want
        self._dock_orb(want)
        self.orb.setVisible(True)
        self.expanded_changed.emit(want)
        if self._expanded:
            self.agent_card.setVisible(True)
            self._refit_card_height()
            self._place_bar()
            self._clamp_to_screen()
            self.sunny_avatar._ensure_running()
            if focus_input:
                self.command_input.setFocus(Qt.FocusReason.ShortcutFocusReason)
            self.orb.trigger_blink()
            if notch_reveal:
                self._begin_notch_reveal()
            else:
                self._animate_bar_in()
        else:
            if (
                self._notch_session
                and not self._bar_dragged
                and self._motion_allowed()
                and bar_rect is not None
            ):
                self._reveal_collapsing = True
                self.setWindowOpacity(0.0)
                self.hide()
                if not self._ensure_reveal().play_out(bar_rect):
                    self._reveal_collapsing = False
                    self._collapse_now()
                return
            self._collapse_now()
            return
        self._sync_orb_tooltip()
        if self._reveal is None or not self._reveal.isVisible():
            self._keep_mascot_afloat()

    def note_agent_touch(self) -> None:
        """A click on Sunny is not a request to open the DropSort window."""
        self._touched_at = time.monotonic()

    def _toggle_expanded(self) -> None:
        self.note_agent_touch()
        self.set_expanded(not self._expanded)

    def show_minimized_cartoon(self) -> None:
        self.set_expanded(False)
        self.orb.trigger_blink()
        self.show()
        if os.environ.get("QT_QPA_PLATFORM") != "offscreen":
            self.raise_()
            self._float_mac(order_front=True)
        self.orb._sync_animations()

    def activate_expanded(self, message: str = "", *, focus_input: bool = False) -> None:
        self._activated = True
        self._summoned_at = time.monotonic()
        self._wake_flash_timer.start()
        if message:
            self._reply_plain = message
            self._note_open = True
            self._show_reply(message)
            if self._thinking:
                self._step = self._plain_step(message)
        opening = not self._expanded
        self.set_expanded(True, notch_reveal=opening, focus_input=focus_input)
        self.orb.trigger_blink()
        revealing = self._reveal is not None and self._reveal.isVisible()
        if os.environ.get("QT_QPA_PLATFORM") != "offscreen" and not revealing:
            self.raise_()
            self._float_mac(order_front=True)
        self._sync_orb()
        self._sync_emblem(self.orb._eye_open)
        self._refresh_status_pills()
        self._refit_card_height()

    def set_learning_text(self, text: str) -> None:
        self.learn_lbl.setText(text or "")
        self.learn_lbl.setVisible(bool(text))
        self._refit_card_height()

    def set_reply_images(self, paths: List[str]) -> None:
        self._reply_images = [str(path) for path in paths if path and Path(path).is_file()]
        self._show_reply(self._reply_plain)
        self._refit_card_height()
        self._clamp_to_screen()

    def set_reply_text(self, text: str) -> None:
        cleaned = text or ""
        if cleaned and not cleaned.lstrip().startswith("<"):
            try:
                from dropsort.agent.tools_more import clean_summary_text

                cleaned = clean_summary_text(cleaned) or cleaned
            except Exception:
                cleaned = text or ""
        self._reply_plain = cleaned
        self._reply_images = []
        self._note_open = True
        self._show_reply(self._reply_plain)
        if self._thinking and text:
            self._step = self._plain_step(text)
            self._refresh_status_pills()
        elif not self._thinking:
            self._step = ""
            self._refresh_status_pills()
        self._refit_card_height()
        self._clamp_to_screen()

    def set_input_hint(self, hint: str) -> None:
        self._input_hint = hint or ""
        if not self._captioning:
            self.command_input.setPlaceholderText(self._input_hint or self.DEFAULT_PLACEHOLDER)

    def set_caption(self, text: str) -> None:
        txt = " ".join((text or "").split())
        self._captioning = bool(txt)
        if txt:
            if len(txt) > 56:
                txt = "…" + txt[-55:]
            self.command_input.setPlaceholderText(txt[:1].upper() + txt[1:])
        else:
            self.command_input.setPlaceholderText(self._input_hint or self.DEFAULT_PLACEHOLDER)

    def set_voice_download_state(
        self,
        visible: bool,
        text: str = "",
        percent: int = -1,
        show_restart: bool = False,
        show_mic_settings: bool = False,
    ) -> None:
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
        changed = bool(hearing) != self._hearing
        self._hearing = bool(hearing)
        self._hearing_level = max(0.0, min(1.0, float(level)))
        if self._hearing:
            self._hearing_decay_timer.start()
        else:
            self._hearing_decay_timer.stop()
        self.orb.set_hearing_state(self._hearing, self._hearing_level)
        self.sunny_avatar.set_hearing(self._hearing, self._hearing_level)
        self.emblem.set_hearing(self._hearing, self._hearing_level)
        if changed:
            self._refresh_status_pills()

    def _clear_wake_flash(self) -> None:
        self._activated = False
        self._sync_orb()
        self._sync_emblem(self.orb._eye_open)
        self._refresh_status_pills()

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
        if self._thinking:
            self.sunny_avatar.set_mood("thinking")
        elif self._organizing:
            self.sunny_avatar.set_mood("sorting")
        elif self._hearing or self._activated:
            self.sunny_avatar.set_hearing(True, self._hearing_level)
        elif not self._watching:
            self.sunny_avatar.set_mood("paused")
        else:
            self.sunny_avatar.set_mood("idle")
        self._refresh_status_pills()
        self._sync_orb()

    def _sync_orb(self) -> None:
        self.orb.set_visual_state(
            watching=self._watching,
            organizing=self._organizing,
            voice_active=self._voice_active,
            activated=self._activated,
            pending_count=self._pending_count,
            thinking=self._thinking,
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
        if not self._expanded:
            self._home_pos = self.pos()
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
        self._home_pos = self.pos()

    def mousePressEvent(self, event) -> None:  # noqa: N802
        if event.button() == Qt.MouseButton.LeftButton:
            self.note_agent_touch()
        if event.button() == Qt.MouseButton.LeftButton and self._expanded:
            self._hdr_drag_origin = event.globalPosition().toPoint()
        super().mousePressEvent(event)

    def mouseMoveEvent(self, event) -> None:  # noqa: N802
        if self._hdr_drag_origin is not None and (event.buttons() & Qt.MouseButton.LeftButton):
            cur = event.globalPosition().toPoint()
            self.move(self.pos() + (cur - self._hdr_drag_origin))
            self._hdr_drag_origin = cur
            self._bar_dragged = True
            event.accept()
            return
        super().mouseMoveEvent(event)

    def mouseReleaseEvent(self, event) -> None:  # noqa: N802
        if self._hdr_drag_origin is not None:
            self._hdr_drag_origin = None
            self._clamp_to_screen()
        super().mouseReleaseEvent(event)

    def keyPressEvent(self, event) -> None:  # noqa: N802
        if event.key() == Qt.Key.Key_Escape and self._expanded:
            self.set_expanded(False)
            event.accept()
            return
        super().keyPressEvent(event)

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
            self._float_mac(order_front=False)

    def shutdown(self) -> None:
        self._wake_flash_timer.stop()
        self._hearing_decay_timer.stop()
        if self._reveal is not None:
            self._reveal.skip()
            self._reveal.close()
        self.orb.stop()
        self.sunny_avatar.stop()
        self.emblem.stop()
        self.close()
