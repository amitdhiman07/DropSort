"""Smooth 60fps animations: Startup Splash screen and zero-flicker widget transitions."""

from __future__ import annotations

import math
import sys
from typing import Optional

from PySide6.QtCore import (
    QEasingCurve,
    QPoint,
    QPropertyAnimation,
    QRectF,
    Qt,
    QVariantAnimation,
    Signal,
)
from PySide6.QtGui import QColor, QPainter, QPainterPath, QPen
from PySide6.QtWidgets import (
    QGraphicsOpacityEffect,
    QLabel,
    QProgressBar,
    QStackedWidget,
    QVBoxLayout,
    QWidget,
)

from dropsort import __app_name__
from dropsort.ui.theme import Palette


class AnimatedStackedWidget(QStackedWidget):
    """QStackedWidget with zero-overlay, flicker-free vertical glide transition."""

    def __init__(self, parent: Optional[QWidget] = None) -> None:
        super().__init__(parent)
        self._anim: Optional[QPropertyAnimation] = None
        self._active_widget: Optional[QWidget] = None
        self._animations_enabled: bool = True

    def set_animations_enabled(self, enabled: bool) -> None:
        self._animations_enabled = bool(enabled)
        if not self._animations_enabled:
            self._finish_active_transition()

    def set_transition_bg(self, hex_color: str) -> None:
        # Kept for API compatibility; widget inherits theme canvas cleanly
        # Scoped to this class: a bare "QStackedWidget" rule would cascade into every
        # stacked widget inside the pages and paint the canvas colour over white cards.
        self.setStyleSheet(f"AnimatedStackedWidget {{ background-color: {hex_color}; border: none; }}")

    def _finish_active_transition(self) -> None:
        if self._anim:
            self._anim.stop()
            self._anim = None
        if self._active_widget:
            self._active_widget.setGraphicsEffect(None)
            self._active_widget.move(0, 0)
            self._active_widget = None

    def setCurrentIndexAnimated(self, index: int, duration_ms: int = 280) -> None:
        if index == self.currentIndex() or index < 0 or index >= self.count():
            return
        if (
            not self._animations_enabled
            or sys.platform == "win32"
            or not self.isVisible()
            or self.width() <= 0
            or self.height() <= 0
        ):
            self.setCurrentIndex(index)
            return

        self._finish_active_transition()
        super().setCurrentIndex(index)

        new_widget = self.currentWidget()
        if not new_widget:
            return

        # Fade the incoming page. Moving a laid-out widget fights the layout and stutters.
        new_widget.resize(self.size())
        new_widget.move(0, 0)
        effect = QGraphicsOpacityEffect(new_widget)
        effect.setOpacity(0.0)
        new_widget.setGraphicsEffect(effect)
        anim = QPropertyAnimation(effect, b"opacity", self)
        anim.setDuration(duration_ms)
        anim.setStartValue(0.0)
        anim.setEndValue(1.0)
        anim.setEasingCurve(QEasingCurve.Type.OutCubic)
        anim.finished.connect(self._finish_active_transition)

        self._active_widget = new_widget
        self._anim = anim
        anim.start()


class _StartupEmblem(QWidget):
    """Animated geometric DropSort emblem with scale-in spring and floating arrow."""

    def __init__(self) -> None:
        super().__init__()
        self._progress = 0.0
        self._pulse = 0.0
        self.setFixedSize(112, 112)

        self._intro = QVariantAnimation(self)
        self._intro.setStartValue(0.0)
        self._intro.setEndValue(1.0)
        self._intro.setDuration(520)
        self._intro.setEasingCurve(QEasingCurve.Type.OutBack)
        self._intro.valueChanged.connect(self._on_intro)

        self._loop = QVariantAnimation(self)
        self._loop.setStartValue(0.0)
        self._loop.setEndValue(2.0 * math.pi)
        self._loop.setDuration(2200)
        self._loop.setLoopCount(-1)
        self._loop.valueChanged.connect(self._on_pulse)

    def start(self) -> None:
        self._intro.start()
        self._loop.start()

    def stop(self) -> None:
        self._intro.stop()
        self._loop.stop()

    def _on_intro(self, v) -> None:
        self._progress = float(v)
        self.update()

    def _on_pulse(self, v) -> None:
        self._pulse = float(v)
        self.update()

    def paintEvent(self, event) -> None:  # noqa: N802
        p = QPainter(self)
        p.setRenderHint(QPainter.RenderHint.Antialiasing)

        cx, cy = self.width() / 2.0, self.height() / 2.0
        scale = max(0.05, self._progress)

        p.translate(cx, cy)
        p.scale(scale, scale)
        p.translate(-cx, -cy)

        halo = 44.0 + math.sin(self._pulse) * 3.0
        p.setPen(Qt.PenStyle.NoPen)
        p.setBrush(QColor(22, 128, 251, 24))
        p.drawEllipse(QRectF(cx - halo, cy - halo, halo * 2, halo * 2))

        p.setBrush(QColor("#1680FB"))
        p.drawRoundedRect(QRectF(cx - 30, cy - 30, 60, 60), 17, 17)

        p.setBrush(QColor("#F24E1E"))
        p.drawEllipse(QRectF(cx + 15, cy - 34, 15, 15))
        p.setBrush(QColor("#0B7A4B"))
        p.drawEllipse(QRectF(cx - 34, cy + 17, 12, 12))

        shift = math.sin(self._pulse) * 2.5
        pen = QPen(QColor("#FFFFFF"), 3.4, Qt.PenStyle.SolidLine, Qt.PenCapStyle.RoundCap, Qt.PenJoinStyle.RoundJoin)
        p.setPen(pen)
        path = QPainterPath()
        path.moveTo(cx, cy - 13 + shift)
        path.lineTo(cx, cy + 6 + shift)
        path.moveTo(cx - 8, cy - 1 + shift)
        path.lineTo(cx, cy + 6.5 + shift)
        path.lineTo(cx + 8, cy - 1 + shift)
        p.drawPath(path)
        p.drawLine(int(cx - 12), int(cy + 15), int(cx + 12), int(cy + 15))
        p.end()


class StartupSplashView(QWidget):
    """Polished launch animation shown briefly when DropSort opens."""

    finished = Signal()

    def __init__(self, palette: Palette) -> None:
        super().__init__()
        self.palette = palette
        self._bar_anim: Optional[QPropertyAnimation] = None

        lay = QVBoxLayout(self)
        lay.setAlignment(Qt.AlignmentFlag.AlignCenter)
        lay.setSpacing(12)

        self.emblem = _StartupEmblem()
        lay.addWidget(self.emblem, alignment=Qt.AlignmentFlag.AlignCenter)

        self.title = QLabel(__app_name__)
        self.title.setAlignment(Qt.AlignmentFlag.AlignCenter)
        lay.addWidget(self.title)

        self.subtitle = QLabel("Preparing your smart workspace…")
        self.subtitle.setAlignment(Qt.AlignmentFlag.AlignCenter)
        lay.addWidget(self.subtitle)

        lay.addSpacing(8)
        self.progress = QProgressBar()
        self.progress.setTextVisible(False)
        self.progress.setFixedSize(210, 4)
        self.progress.setRange(0, 100)
        self.progress.setValue(0)
        lay.addWidget(self.progress, alignment=Qt.AlignmentFlag.AlignCenter)

        self.apply_palette(palette)

    def start_sequence(self, duration_ms: int = 800) -> None:
        self.emblem.start()
        anim = QPropertyAnimation(self.progress, b"value", self)
        anim.setDuration(duration_ms)
        anim.setStartValue(0)
        anim.setEndValue(100)
        anim.setEasingCurve(QEasingCurve.Type.InOutCubic)
        anim.finished.connect(self._on_done)
        self._bar_anim = anim
        anim.start()

    def _on_done(self) -> None:
        self.emblem.stop()
        self.finished.emit()

    def stop(self) -> None:
        self.emblem.stop()
        if self._bar_anim:
            self._bar_anim.stop()

    def apply_palette(self, palette: Palette) -> None:
        self.palette = palette
        self.title.setStyleSheet(
            f"color: {palette.text_primary}; font-size: 26px; font-weight: 700; letter-spacing: -0.6px;"
        )
        self.subtitle.setStyleSheet(f"color: {palette.text_muted}; font-size: 13px;")
        self.progress.setStyleSheet(
            f"QProgressBar {{ background-color: {palette.bg_input}; border: none; border-radius: 2px; }} "
            "QProgressBar::chunk { background-color: #1680FB; border-radius: 2px; }"
        )
