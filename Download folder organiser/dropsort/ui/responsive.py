"""Responsive typography and layout helpers.

Text scale
----------
DropSort's styles are written in reference pixels for a ~1440x900 (13-14" laptop)
screen. At runtime every ``font-size: Npx`` in any stylesheet, and every
``QFont.setPixelSize`` / ``setPointSize`` call, is multiplied by one app-wide factor:

    factor = screen_factor(screen the window is on) x user "Text size" setting

The screen factor is deliberately gentle (0.92 - 1.15) - Apple and Google keep type
nearly constant across devices and let layout absorb the difference - so text never
outgrows its controls. It is recomputed when the window moves to another display or
the display's resolution changes, and every stylesheet is re-applied live.

Layout
------
``Breakpoint`` names width bands the main window switches between, ``ElidedLabel``
shows "…" instead of clipping, and ``ResizeWatcher`` runs a callback when a widget
changes size (for overflow reflow such as filter chips).
"""

from __future__ import annotations

import re
from enum import Enum
from typing import Callable, Optional

from PySide6.QtCore import QEvent, QObject, QSize, Qt
from PySide6.QtGui import QFont, QGuiApplication, QResizeEvent, QScreen
from PySide6.QtWidgets import QApplication, QLabel, QSizePolicy, QWidget

# Reference logical screen the hand-tuned pixel sizes were designed on.
REFERENCE_SCREEN = QSize(1440, 900)
SCREEN_FACTOR_MIN = 0.92
SCREEN_FACTOR_MAX = 1.15
# Overall clamp once the user's Text size preference is applied on top.
TOTAL_FACTOR_MIN = 0.85
TOTAL_FACTOR_MAX = 1.35
MIN_FONT_PX = 9.0

_RAW_QSS_PROP = "_dsRawQss"
_FONT_SIZE_RE = re.compile(r"(font-size\s*:\s*)(\d+(?:\.\d+)?)(\s*)(px|pt)", re.IGNORECASE)

_state = {"factor": 1.0, "user_pct": 100, "installed": False}
_orig_set_style_sheet = QWidget.setStyleSheet
_orig_set_pixel_size = QFont.setPixelSize
_orig_set_point_size = QFont.setPointSize
_orig_set_point_size_f = QFont.setPointSizeF


# --------------------------------------------------------------------------- factors
def screen_factor(available: QSize) -> float:
    """Gentle type multiplier for a screen's available logical size.

    Uses the limiting dimension against the reference screen and only moves half as
    far as the screen does, so a 1280x720 display gets ~0.92 and a 2560x1440 one ~1.15.
    """
    if available.width() <= 0 or available.height() <= 0:
        return 1.0
    ratio = min(
        available.width() / REFERENCE_SCREEN.width(),
        available.height() / REFERENCE_SCREEN.height(),
    )
    damped = 1.0 + (ratio - 1.0) * 0.5
    return max(SCREEN_FACTOR_MIN, min(SCREEN_FACTOR_MAX, damped))


def total_factor(screen_f: float, user_pct: int) -> float:
    pct = max(50, min(200, int(user_pct or 100)))
    return max(TOTAL_FACTOR_MIN, min(TOTAL_FACTOR_MAX, screen_f * pct / 100.0))


def current_factor() -> float:
    return float(_state["factor"])


def scaled(px: float) -> float:
    """Scale a reference pixel size by the current factor (never below MIN_FONT_PX)."""
    return max(MIN_FONT_PX, px * _state["factor"]) if px > 0 else px


def scale_qss(css: str, factor: Optional[float] = None) -> str:
    """Rewrite every font-size in a stylesheet by ``factor`` (default: current)."""
    f = _state["factor"] if factor is None else factor
    if not css or abs(f - 1.0) < 1e-3 or "font-size" not in css:
        return css

    def _sub(m: "re.Match[str]") -> str:
        value = float(m.group(2))
        new = max(MIN_FONT_PX, value * f)
        return f"{m.group(1)}{round(new, 1):g}{m.group(3)}{m.group(4)}"

    return _FONT_SIZE_RE.sub(_sub, css)


# --------------------------------------------------------------------------- hooks
def _set_style_sheet(self: QWidget, css: str) -> None:
    self.setProperty(_RAW_QSS_PROP, css or "")
    _orig_set_style_sheet(self, scale_qss(css or ""))


def _set_pixel_size(self: QFont, px: int) -> None:
    _orig_set_pixel_size(self, max(1, round(scaled(px))))


def _set_point_size(self: QFont, pt: int) -> None:
    _orig_set_point_size(self, max(1, round(scaled(pt))))


def _set_point_size_f(self: QFont, pt: float) -> None:
    _orig_set_point_size_f(self, max(1.0, scaled(pt)))


def install(user_pct: int = 100, screen: Optional[QScreen] = None) -> float:
    """Install the type-scale hooks. Call once, after QApplication and before any UI."""
    if not _state["installed"]:
        QWidget.setStyleSheet = _set_style_sheet  # type: ignore[method-assign]
        QFont.setPixelSize = _set_pixel_size  # type: ignore[method-assign]
        QFont.setPointSize = _set_point_size  # type: ignore[method-assign]
        QFont.setPointSizeF = _set_point_size_f  # type: ignore[method-assign]
        _state["installed"] = True
    scr = screen or QGuiApplication.primaryScreen()
    sf = screen_factor(scr.availableGeometry().size()) if scr else 1.0
    _state["user_pct"] = int(user_pct or 100)
    _state["factor"] = total_factor(sf, _state["user_pct"])
    return _state["factor"]


def uninstall() -> None:
    """Restore the original Qt methods (used by tests)."""
    QWidget.setStyleSheet = _orig_set_style_sheet  # type: ignore[method-assign]
    QFont.setPixelSize = _orig_set_pixel_size  # type: ignore[method-assign]
    QFont.setPointSize = _orig_set_point_size  # type: ignore[method-assign]
    QFont.setPointSizeF = _orig_set_point_size_f  # type: ignore[method-assign]
    _state.update(factor=1.0, user_pct=100, installed=False)


def update(screen: Optional[QScreen] = None, user_pct: Optional[int] = None) -> bool:
    """Recompute the factor for ``screen`` / a new preference; re-style live if it changed.

    Returns True when the factor changed (callers should repaint custom-drawn widgets).
    """
    if user_pct is not None:
        _state["user_pct"] = int(user_pct)
    if not _state["installed"]:
        return False  # Scaling is opt-in (the app installs it); tests keep exact pixels
    scr = screen or QGuiApplication.primaryScreen()
    sf = screen_factor(scr.availableGeometry().size()) if scr else 1.0
    new = total_factor(sf, _state["user_pct"])
    if abs(new - _state["factor"]) < 1e-3:
        return False
    _state["factor"] = new
    restyle_all()
    return True


def restyle_all() -> None:
    """Re-apply every widget's original stylesheet at the current factor."""
    app = QApplication.instance()
    if app is None:
        return
    for w in app.allWidgets():
        raw = w.property(_RAW_QSS_PROP)
        if raw:
            _orig_set_style_sheet(w, scale_qss(raw))
        w.update()


# --------------------------------------------------------------------------- layout
class Breakpoint(str, Enum):
    COMPACT = "compact"  # < 1080 px window: sidebar rail, icon-only header actions
    REGULAR = "regular"  # 1080 - 1599 px
    WIDE = "wide"  # >= 1600 px

    @staticmethod
    def for_width(width: int) -> "Breakpoint":
        if width < 1080:
            return Breakpoint.COMPACT
        if width < 1600:
            return Breakpoint.REGULAR
        return Breakpoint.WIDE


def initial_window_size(available: QSize, saved: str = "") -> QSize:
    """Pick a launch size: the saved one if it still fits, else ~80% of the screen."""
    max_w, max_h = available.width(), available.height()
    if saved and "x" in saved:
        try:
            w, h = (int(v) for v in saved.lower().split("x", 1))
            if w > 0 and h > 0:
                return QSize(min(w, max_w), min(h, max_h))
        except ValueError:
            pass
    w = max(min(int(max_w * 0.8), 1480), min(900, max_w))
    h = max(min(int(max_h * 0.85), 960), min(600, max_h))
    return QSize(min(w, max_w), min(h, max_h))


def minimum_window_size(available: QSize) -> QSize:
    """Smallest usable window, never larger than the screen itself."""
    return QSize(min(760, available.width()), min(520, available.height()))


class ElidedLabel(QLabel):
    """Single-line label that shows a trailing "…" instead of clipping, with a tooltip."""

    def __init__(self, text: str = "", parent: Optional[QWidget] = None) -> None:
        super().__init__(parent)
        self._full = ""
        self.setSizePolicy(QSizePolicy.Policy.Ignored, QSizePolicy.Policy.Preferred)
        self.setMinimumWidth(0)
        self.setText(text)

    def setText(self, text: str) -> None:  # noqa: N802
        self._full = text or ""
        self._refresh()

    def fullText(self) -> str:  # noqa: N802
        return self._full

    def sizeHint(self) -> QSize:  # noqa: N802
        hint = super().sizeHint()
        return QSize(self.fontMetrics().horizontalAdvance(self._full) + 2, hint.height())

    def resizeEvent(self, event: QResizeEvent) -> None:  # noqa: N802
        super().resizeEvent(event)
        self._refresh()

    def changeEvent(self, event: QEvent) -> None:  # noqa: N802
        super().changeEvent(event)
        if event.type() in (QEvent.Type.FontChange, QEvent.Type.StyleChange):
            self._refresh()

    def _refresh(self) -> None:
        width = max(0, self.width())
        shown = self.fontMetrics().elidedText(self._full, Qt.TextElideMode.ElideRight, width) if width else self._full
        super().setText(shown)
        self.setToolTip(self._full if shown != self._full else "")


class FittingLabel(QLabel):
    """Shows the longest of several phrasings that fits, or nothing (never a cut-off word)."""

    def __init__(self, parent: Optional[QWidget] = None) -> None:
        super().__init__(parent)
        self._variants: list[str] = []
        self.setSizePolicy(QSizePolicy.Policy.Ignored, QSizePolicy.Policy.Preferred)
        self.setMinimumWidth(0)

    def setVariants(self, variants: "list[str]") -> None:  # noqa: N802
        self._variants = [v for v in variants if v]
        self._refresh()

    def variants(self) -> "list[str]":
        return list(self._variants)

    def resizeEvent(self, event: QResizeEvent) -> None:  # noqa: N802
        super().resizeEvent(event)
        self._refresh()

    def changeEvent(self, event: QEvent) -> None:  # noqa: N802
        super().changeEvent(event)
        if event.type() in (QEvent.Type.FontChange, QEvent.Type.StyleChange):
            self._refresh()

    def _refresh(self) -> None:
        fm = self.fontMetrics()
        avail = self.width() - 2
        chosen = next((v for v in self._variants if fm.horizontalAdvance(v) <= avail), "")
        super().setText(chosen)
        self.setToolTip(self._variants[0] if self._variants and chosen != self._variants[0] else "")


class ResizeWatcher(QObject):
    """Calls ``callback(widget)`` whenever ``widget`` is resized or shown."""

    def __init__(self, widget: QWidget, callback: Callable[[QWidget], None]) -> None:
        super().__init__(widget)
        self._cb = callback
        widget.installEventFilter(self)

    def eventFilter(self, obj: QObject, event: QEvent) -> bool:  # noqa: N802
        if event.type() in (QEvent.Type.Resize, QEvent.Type.Show):
            self._cb(obj)  # type: ignore[arg-type]
        return False
