"""Sunny's own pointer. It travels to a control and clicks, without moving the user's mouse."""

from __future__ import annotations

import math
import time
from typing import Callable, Optional, Tuple

from PySide6.QtCore import QEasingCurve, QPointF, Qt, QVariantAnimation
from PySide6.QtGui import QColor, QPainter, QPainterPath, QPen, QRadialGradient
from PySide6.QtWidgets import QWidget

from dropsort.ui.macos_native import configure_macos_floating_popup
from dropsort.ui.mascot import sky_magic_color

# Tip of the drawn arrow, inside the widget.
TIP = QPointF(16, 12)
SIZE = 92


def travel_ms(distance: float) -> int:
    """Farther targets take a little longer, and every trip stays easy to follow."""
    return int(max(420, min(780, 280 + distance * 0.45)))


class AgentCursor(QWidget):
    """Click-through overlay pointer in Sunny's sky colors."""

    def __init__(self) -> None:
        super().__init__(
            None,
            Qt.WindowType.Tool
            | Qt.WindowType.FramelessWindowHint
            | Qt.WindowType.WindowStaysOnTopHint
            | Qt.WindowType.WindowTransparentForInput
            | Qt.WindowType.NoDropShadowWindowHint,
        )
        self.setAttribute(Qt.WidgetAttribute.WA_TranslucentBackground)
        self.setAttribute(Qt.WidgetAttribute.WA_ShowWithoutActivating)
        self.setAttribute(Qt.WidgetAttribute.WA_TransparentForMouseEvents)
        self.setFocusPolicy(Qt.FocusPolicy.NoFocus)
        self.resize(SIZE, SIZE)
        self._press = 0.0
        self._ring = 0.0
        self._clock = 0.0
        self._mac_ready = False
        self._done: Optional[Callable[[], None]] = None
        self._travel = QVariantAnimation(self)
        self._travel.setEasingCurve(QEasingCurve.Type.InOutCubic)
        self._travel.valueChanged.connect(self._on_travel)
        self._travel.finished.connect(self._on_arrived)
        self._pointing = False
        self._pulse = QVariantAnimation(self)
        self._pulse.setDuration(220)
        self._pulse.setStartValue(0.0)
        self._pulse.setEndValue(1.0)
        self._pulse.valueChanged.connect(self._on_pulse)
        self._pulse.finished.connect(self._on_clicked)
        self._from = QPointF()
        self._to = QPointF()
        self._tip = QPointF(TIP)
        self._trail: list[QPointF] = []
        self._reduced = False

    def play(self, x: float, y: float, origin: Tuple[float, float], done: Optional[Callable[[], None]] = None) -> None:
        """Move the tip to screen point ``(x, y)``, click, then call ``done``."""
        self._pointing = False
        self._start_trip(x, y, origin, done)

    def point(self, x: float, y: float, origin: Tuple[float, float], done: Optional[Callable[[], None]] = None) -> None:
        """Move the tip to screen point ``(x, y)`` and hold a mark there, without clicking."""
        self._pointing = True
        self._start_trip(x, y, origin, done)

    def _start_trip(self, x: float, y: float, origin: Tuple[float, float], done: Optional[Callable[[], None]]) -> None:
        self._done = done
        self._to = QPointF(float(x), float(y))
        self._from = QPointF(float(origin[0]), float(origin[1]))
        self._press = 0.0
        self._ring = 0.0
        self._trail = []
        from dropsort.ui.notch import system_reduces_motion

        self._reduced = system_reduces_motion()
        distance = math.hypot(self._to.x() - self._from.x(), self._to.y() - self._from.y())
        self._place(self._from if not self._reduced else self._to)
        self.show()
        self.raise_()
        self._float()
        self._travel.stop()
        self._pulse.stop()
        if self._reduced:
            self._on_arrived()
            return
        self._travel.setDuration(travel_ms(distance))
        self._travel.setStartValue(0.0)
        self._travel.setEndValue(1.0)
        self._travel.start()

    def _float(self) -> None:
        if self._mac_ready:
            return
        self._mac_ready = True
        configure_macos_floating_popup(int(self.winId()), order_front=True, nonactivating=True)
        _ignore_mouse(int(self.winId()))

    def _place(self, tip: QPointF) -> None:
        self._tip = QPointF(tip)
        if not self._reduced:
            self._trail.append(QPointF(tip))
            if len(self._trail) > 9:
                self._trail.pop(0)
        points = self._trail or [self._tip]
        left = min(p.x() for p in points) - TIP.x() - 8
        top = min(p.y() for p in points) - TIP.y() - 8
        right = max(p.x() for p in points) + (SIZE - TIP.x())
        bottom = max(p.y() for p in points) + (SIZE - TIP.y())
        self.setGeometry(
            int(round(left)),
            int(round(top)),
            max(SIZE, int(round(right - left))),
            max(SIZE, int(round(bottom - top))),
        )
        self.update()

    def _on_travel(self, value) -> None:
        t = float(value)
        self._clock = time.monotonic()
        point = QPointF(
            self._from.x() + (self._to.x() - self._from.x()) * t,
            self._from.y() + (self._to.y() - self._from.y()) * t,
        )
        self._place(point)

    def _on_arrived(self) -> None:
        self._trail = []
        self._place(self._to)
        self._pulse.stop()
        self._pulse.setDuration(1400 if self._pointing else 220)
        self._pulse.start()

    def _on_pulse(self, value) -> None:
        t = float(value)
        if self._pointing:
            self._press = 0.0
            self._ring = 0.35 + 0.45 * abs(t * 2.0 - 1.0)
        else:
            self._press = 1.0 - abs(t * 2.0 - 1.0)
            self._ring = t
        self._clock = time.monotonic()
        self.update()

    def _on_clicked(self) -> None:
        self._press = 0.0
        self._ring = 0.0
        self._pointing = False
        self.hide()
        done = self._done
        self._done = None
        if done is not None:
            done()

    def paintEvent(self, event) -> None:  # noqa: N802
        painter = QPainter(self)
        painter.setRenderHint(QPainter.RenderHint.Antialiasing)
        color = sky_magic_color(self._clock or time.monotonic())
        local = QPointF(self._tip.x() - self.x(), self._tip.y() - self.y())
        if len(self._trail) > 1 and self._ring <= 0.0:
            painter.setPen(Qt.PenStyle.NoPen)
            for i, point in enumerate(self._trail[:-1]):
                fade = (i + 1) / len(self._trail)
                speck = QColor(color)
                speck.setAlpha(int(28 + 90 * fade))
                painter.setBrush(speck)
                painter.drawEllipse(
                    QPointF(point.x() - self.x(), point.y() - self.y()),
                    2.2 + 2.4 * fade,
                    2.2 + 2.4 * fade,
                )
        tip = QPointF(local.x(), local.y() + self._press * 3.0)
        if self._ring > 0.0:
            radius = 8.0 + self._ring * 22.0
            ring = QColor(color)
            ring.setAlpha(int(180 * (1.0 - self._ring)))
            painter.setPen(QPen(ring, 2.4))
            painter.setBrush(Qt.BrushStyle.NoBrush)
            painter.drawEllipse(tip, radius, radius)
        glow = QRadialGradient(tip + QPointF(10, 14), 28)
        glow_color = QColor(color)
        glow_color.setAlpha(90)
        glow.setColorAt(0.0, glow_color)
        glow.setColorAt(1.0, QColor(color.red(), color.green(), color.blue(), 0))
        painter.setPen(Qt.PenStyle.NoPen)
        painter.setBrush(glow)
        painter.drawEllipse(tip + QPointF(10, 14), 28, 28)
        arrow = _arrow(tip)
        painter.setPen(QPen(QColor(255, 255, 255, 230), 1.6))
        painter.setBrush(color)
        painter.drawPath(arrow)
        painter.end()


def _arrow(tip: QPointF) -> QPainterPath:
    path = QPainterPath()
    path.moveTo(tip)
    path.lineTo(tip + QPointF(0, 28))
    path.lineTo(tip + QPointF(7, 22))
    path.lineTo(tip + QPointF(13, 34))
    path.lineTo(tip + QPointF(18, 32))
    path.lineTo(tip + QPointF(12, 20))
    path.lineTo(tip + QPointF(22, 20))
    path.closeSubpath()
    return path


def _ignore_mouse(win_id: int) -> None:
    """The pointer must never sit between the user and the page."""
    import ctypes
    import os
    import sys

    if sys.platform != "darwin" or os.environ.get("QT_QPA_PLATFORM") == "offscreen" or not win_id:
        return
    try:
        from dropsort.ui.macos_native import _fn, _load_objc, _nswindow_from_win_id

        lib = _load_objc()
        if lib is None:
            return
        nswin = _nswindow_from_win_id(lib, win_id)
        if not nswin:
            return
        sel = lib.sel_registerName(b"setIgnoresMouseEvents:")
        _fn(lib, None, ctypes.c_bool)(nswin, sel, True)
    except Exception:
        return
