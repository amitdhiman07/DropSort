"""Sunny drops out of the MacBook notch, becomes the mascot, then opens the bar."""

from __future__ import annotations

from typing import Optional

from PySide6.QtCore import QEasingCurve, QRect, QRectF, Qt, QVariantAnimation, Signal
from PySide6.QtGui import QColor, QPainter, QPainterPath, QRadialGradient, QRegion
from PySide6.QtWidgets import QApplication, QWidget

from dropsort.ui.macos_native import configure_macos_floating_popup
from dropsort.ui.mascot import draw_sunny_mascot
from dropsort.ui.notch import NotchAnchor, current_anchor
from dropsort.ui.theme import Palette, bar_chrome

# One continuous motion, a little over half a second.
IN_MS = 620
OUT_MS = 460


def _lerp(a: float, b: float, t: float) -> float:
    return a + (b - a) * t


def _smooth(t: float) -> float:
    t = max(0.0, min(1.0, t))
    return t * t * (3.0 - 2.0 * t)


def _phase(t: float, start: float, end: float) -> float:
    if t <= start:
        return 0.0
    if t >= end:
        return 1.0
    return _smooth((t - start) / (end - start))


class NotchReveal(QWidget):
    """Top-level overlay that morphs the notch into Sunny and back."""

    finished = Signal()

    def __init__(self, palette: Palette) -> None:
        super().__init__(
            None,
            Qt.WindowType.Tool
            | Qt.WindowType.FramelessWindowHint
            | Qt.WindowType.WindowStaysOnTopHint
            | Qt.WindowType.NoDropShadowWindowHint,
        )
        self._palette = palette
        self._anchor: Optional[NotchAnchor] = None
        self._bar = QRect()
        self._t = 0.0
        self._closing = False
        self._mac_ready = False
        self.setAttribute(Qt.WidgetAttribute.WA_TranslucentBackground)
        self.setAttribute(Qt.WidgetAttribute.WA_ShowWithoutActivating)
        self.setFocusPolicy(Qt.FocusPolicy.NoFocus)
        self._anim = QVariantAnimation(self)
        self._anim.setEasingCurve(QEasingCurve.Type.Linear)
        self._anim.valueChanged.connect(self._on_tick)
        self._anim.finished.connect(self._on_finished)

    def apply_palette(self, palette: Palette) -> None:
        self._palette = palette
        self.update()

    def play_in(self, bar: QRect) -> bool:
        return self._play(bar, closing=False, duration=IN_MS)

    def play_out(self, bar: QRect) -> bool:
        return self._play(bar, closing=True, duration=OUT_MS)

    def skip(self) -> None:
        if self._anim.state() == QVariantAnimation.State.Running:
            self._anim.stop()
        self._t = 0.0 if self._closing else 1.0
        self.hide()
        self.finished.emit()

    def _play(self, bar: QRect, closing: bool, duration: int) -> bool:
        anchor = current_anchor()
        if anchor is None or bar.width() < 40:
            return False
        self._anchor = anchor
        self._bar = QRect(bar)
        self._closing = closing
        travel = QRect(
            min(anchor.notch.left(), bar.left()) - 16,
            anchor.screen.top(),
            max(anchor.notch.right(), bar.right()) - min(anchor.notch.left(), bar.left()) + 32,
            max(anchor.menu_bottom, bar.bottom()) - anchor.screen.top() + 18,
        )
        self.setGeometry(travel)
        self._t = 1.0 if closing else 0.0
        self._sync_mask()
        self.show()
        self.raise_()
        if not self._mac_ready:
            self._mac_ready = True
            configure_macos_floating_popup(int(self.winId()), order_front=True, nonactivating=True)
        self._anim.stop()
        self._anim.setDuration(duration)
        self._anim.setStartValue(1.0 if closing else 0.0)
        self._anim.setEndValue(0.0 if closing else 1.0)
        self._anim.start()
        return True

    def _on_tick(self, value) -> None:
        self._t = float(value)
        self._sync_mask()
        self.update()

    def _on_finished(self) -> None:
        self.hide()
        self.finished.emit()

    def _shape(self) -> tuple[QRectF, float, float, float]:
        """Return shape rect, corner radius, mascot opacity, and bar opacity."""
        anchor = self._anchor
        bar = self._bar
        assert anchor is not None
        notch = QRectF(anchor.notch)
        t = self._t

        widen = _phase(t, 0.0, 0.18)
        drop = _phase(t, 0.16, 0.48)
        face = _phase(t, 0.42, 0.62)
        open_bar = _phase(t, 0.62, 1.0)

        mascot = 54.0
        # Attached to the bezel, then a short drop, then the bar.
        w = _lerp(notch.width(), notch.width() + 18.0, widen)
        h = _lerp(notch.height(), notch.height() + 10.0, widen)
        w = _lerp(w, mascot, drop)
        h = _lerp(h, mascot, drop)
        w = _lerp(w, float(bar.width()), open_bar)
        h = _lerp(h, float(bar.height()), open_bar)

        cx = _lerp(notch.center().x(), float(bar.center().x()), open_bar)
        top = _lerp(notch.top(), float(bar.top()), max(drop, open_bar))
        # Stay glued to the top until the drop starts.
        if drop <= 0.0:
            top = notch.top()
        radius = _lerp(10.0 if anchor.has_notch else h / 2.0, h / 2.0, max(widen, drop))
        radius = _lerp(radius, float(bar_chrome(self._palette).radius_bar), open_bar)
        # Top corners stay square while the shape is still the notch.
        if drop <= 0.0 and anchor.has_notch:
            radius = min(radius, 12.0)
        rect = QRectF(cx - w / 2.0, top, w, h)
        return rect, radius, face * (1.0 - open_bar), open_bar

    def _sync_mask(self) -> None:
        if self._anchor is None:
            return
        rect, _radius, face, _bar = self._shape()
        # Room for the soft sky glow while Sunny's face is showing.
        glow = 16 if face > 0.02 else 0
        local = rect.translated(-self.x(), -self.y()).adjusted(-8 - glow, -4 - glow, 8 + glow, 10 + glow)
        self.setMask(QRegion(local.toAlignedRect()))

    def paintEvent(self, event) -> None:  # noqa: N802
        if self._anchor is None:
            return
        rect, radius, face, bar_t = self._shape()
        local = rect.translated(-self.x(), -self.y())
        chrome = bar_chrome(self._palette)
        p = QPainter(self)
        p.setRenderHint(QPainter.RenderHint.Antialiasing, True)

        path = QPainterPath()
        if self._anchor.has_notch and self._t < 0.18 and not self._closing:
            # Hardware notch: square against the bezel, round only at the bottom.
            path.moveTo(local.left(), local.top())
            path.lineTo(local.right(), local.top())
            path.lineTo(local.right(), local.bottom() - radius)
            path.quadTo(local.right(), local.bottom(), local.right() - radius, local.bottom())
            path.lineTo(local.left() + radius, local.bottom())
            path.quadTo(local.left(), local.bottom(), local.left(), local.bottom() - radius)
            path.closeSubpath()
        else:
            path.addRoundedRect(local, radius, radius)

        fill = QColor("#000000")
        if bar_t > 0.0:
            bar_col = QColor(chrome.bg if chrome.bg.startswith("#") else "#F5F5F7")
            if chrome.bg.startswith("rgba"):
                bar_col = QColor("#2C2C2E" if self._palette.name == "dark" else "#FFFFFF")
            fill = QColor(
                int(_lerp(0, bar_col.red(), bar_t)),
                int(_lerp(0, bar_col.green(), bar_t)),
                int(_lerp(0, bar_col.blue(), bar_t)),
            )
        if face > 0.02:
            glow = QColor(64, 200, 255, int(90 * face))
            halo = QRadialGradient(local.center(), max(local.width(), local.height()) * 0.85)
            halo.setColorAt(0.35, glow)
            halo.setColorAt(1.0, QColor(168, 110, 255, 0))
            p.setPen(Qt.PenStyle.NoPen)
            p.setBrush(halo)
            reach = max(local.width(), local.height()) * 0.85
            p.drawEllipse(local.center(), reach, reach)

        p.setPen(Qt.PenStyle.NoPen)
        p.setBrush(fill)
        p.drawPath(path)

        if face > 0.02:
            p.setOpacity(face)
            inset = local.adjusted(6, 5, -6, -5)
            draw_sunny_mascot(p, inset, mood="listening", with_glow=False)
        p.end()

    def mousePressEvent(self, event) -> None:  # noqa: N802
        self.skip()
        event.accept()

    def showEvent(self, event) -> None:  # noqa: N802
        super().showEvent(event)
        configure_macos_floating_popup(int(self.winId()), order_front=True)
