"""Find the MacBook notch, or the top-center of a display that has none."""

from __future__ import annotations

import ctypes
import os
import sys
from dataclasses import dataclass
from typing import Optional

from PySide6.QtCore import QRect
from PySide6.QtGui import QCursor
from PySide6.QtWidgets import QApplication


@dataclass(frozen=True)
class NotchAnchor:
    """Where Sunny should drop from, in Qt screen coordinates."""

    screen: QRect
    notch: QRect
    has_notch: bool
    menu_bottom: int

    @property
    def center_x(self) -> int:
        return self.notch.center().x()


def anchor_from_areas(
    screen: QRect,
    menu_bottom: int,
    left: Optional[QRect],
    right: Optional[QRect],
    safe_top: int,
) -> NotchAnchor:
    """Build an anchor from the menu-bar areas on either side of a notch."""
    if left is not None and right is not None and safe_top >= 24:
        gap_left = left.right() + 1
        gap_right = right.left()
        width = gap_right - gap_left
        if width >= 80:
            notch = QRect(gap_left, screen.top(), width, max(safe_top, left.height()))
            return NotchAnchor(screen, notch, True, menu_bottom)
    # No camera housing: a short capsule at the top center, not a fake notch.
    width = 72
    height = 10
    x = screen.left() + (screen.width() - width) // 2
    notch = QRect(x, screen.top() + 6, width, height)
    return NotchAnchor(screen, notch, False, menu_bottom)


def system_reduces_motion() -> bool:
    """True when macOS Reduce Motion is on."""
    if sys.platform != "darwin" or os.environ.get("QT_QPA_PLATFORM") == "offscreen":
        return False
    try:
        lib = ctypes.cdll.LoadLibrary("/usr/lib/libobjc.A.dylib")
        lib.objc_getClass.restype = ctypes.c_void_p
        lib.objc_getClass.argtypes = [ctypes.c_char_p]
        lib.sel_registerName.restype = ctypes.c_void_p
        lib.sel_registerName.argtypes = [ctypes.c_char_p]
        send = ctypes.CFUNCTYPE(ctypes.c_void_p, ctypes.c_void_p, ctypes.c_void_p)(
            ctypes.cast(lib.objc_msgSend, ctypes.c_void_p).value
        )
        workspace = send(lib.objc_getClass(b"NSWorkspace"), lib.sel_registerName(b"sharedWorkspace"))
        if not workspace:
            return False
        flag = ctypes.CFUNCTYPE(ctypes.c_bool, ctypes.c_void_p, ctypes.c_void_p)(
            ctypes.cast(lib.objc_msgSend, ctypes.c_void_p).value
        )
        return bool(flag(workspace, lib.sel_registerName(b"accessibilityDisplayShouldReduceMotion")))
    except Exception:
        return False


def current_anchor() -> Optional[NotchAnchor]:
    """Anchor for the screen under the pointer, else the main screen."""
    app = QApplication.instance()
    if app is None:
        return None
    screen = app.screenAt(QCursor.pos()) or app.primaryScreen()
    if screen is None:
        return None
    geo = screen.geometry()
    menu_bottom = screen.availableGeometry().top()
    measured = _measure_macos_notch(geo, menu_bottom)
    if measured is not None:
        return measured
    return anchor_from_areas(geo, menu_bottom, None, None, 0)


class _NSPoint(ctypes.Structure):
    _fields_ = [("x", ctypes.c_double), ("y", ctypes.c_double)]


class _NSSize(ctypes.Structure):
    _fields_ = [("width", ctypes.c_double), ("height", ctypes.c_double)]


class _NSRect(ctypes.Structure):
    _fields_ = [("origin", _NSPoint), ("size", _NSSize)]


class _NSEdgeInsets(ctypes.Structure):
    _fields_ = [
        ("top", ctypes.c_double),
        ("left", ctypes.c_double),
        ("bottom", ctypes.c_double),
        ("right", ctypes.c_double),
    ]


def _measure_macos_notch(qt_screen: QRect, menu_bottom: int) -> Optional[NotchAnchor]:
    if sys.platform != "darwin" or os.environ.get("QT_QPA_PLATFORM") == "offscreen":
        return None
    try:
        lib = ctypes.cdll.LoadLibrary("/usr/lib/libobjc.A.dylib")
        lib.objc_getClass.restype = ctypes.c_void_p
        lib.objc_getClass.argtypes = [ctypes.c_char_p]
        lib.sel_registerName.restype = ctypes.c_void_p
        lib.sel_registerName.argtypes = [ctypes.c_char_p]
        msg_obj = ctypes.CFUNCTYPE(ctypes.c_void_p, ctypes.c_void_p, ctypes.c_void_p)(
            ctypes.cast(lib.objc_msgSend, ctypes.c_void_p).value
        )
        msg_rect = ctypes.CFUNCTYPE(_NSRect, ctypes.c_void_p, ctypes.c_void_p)(
            ctypes.cast(lib.objc_msgSend, ctypes.c_void_p).value
        )
        msg_insets = ctypes.CFUNCTYPE(_NSEdgeInsets, ctypes.c_void_p, ctypes.c_void_p)(
            ctypes.cast(lib.objc_msgSend, ctypes.c_void_p).value
        )
        screen_cls = lib.objc_getClass(b"NSScreen")
        screens = msg_obj(screen_cls, lib.sel_registerName(b"screens"))
        if not screens:
            return None
        count_fn = ctypes.CFUNCTYPE(ctypes.c_ulong, ctypes.c_void_p, ctypes.c_void_p)(
            ctypes.cast(lib.objc_msgSend, ctypes.c_void_p).value
        )
        at_fn = ctypes.CFUNCTYPE(ctypes.c_void_p, ctypes.c_void_p, ctypes.c_void_p, ctypes.c_ulong)(
            ctypes.cast(lib.objc_msgSend, ctypes.c_void_p).value
        )
        count = int(count_fn(screens, lib.sel_registerName(b"count")))
        chosen = None
        chosen_frame = None
        for i in range(count):
            ns = at_fn(screens, lib.sel_registerName(b"objectAtIndex:"), i)
            frame = msg_rect(ns, lib.sel_registerName(b"frame"))
            if int(round(frame.size.width)) == qt_screen.width() and int(round(frame.size.height)) == qt_screen.height():
                chosen = ns
                chosen_frame = frame
                break
        if chosen is None:
            chosen = msg_obj(screen_cls, lib.sel_registerName(b"mainScreen"))
            if not chosen:
                return None
            chosen_frame = msg_rect(chosen, lib.sel_registerName(b"frame"))
        insets = msg_insets(chosen, lib.sel_registerName(b"safeAreaInsets"))
        left = msg_rect(chosen, lib.sel_registerName(b"auxiliaryTopLeftArea"))
        right = msg_rect(chosen, lib.sel_registerName(b"auxiliaryTopRightArea"))
        left_q = _cocoa_rect_to_qt(left, chosen_frame, qt_screen) if left.size.width > 1 else None
        right_q = _cocoa_rect_to_qt(right, chosen_frame, qt_screen) if right.size.width > 1 else None
        return anchor_from_areas(qt_screen, menu_bottom, left_q, right_q, int(round(insets.top)))
    except Exception:
        return None


def _cocoa_rect_to_qt(rect: _NSRect, screen_frame: _NSRect, qt_screen: QRect) -> QRect:
    """Cocoa origin is bottom-left. Qt origin is top-left."""
    local_x = rect.origin.x - screen_frame.origin.x
    local_top = (screen_frame.origin.y + screen_frame.size.height) - (rect.origin.y + rect.size.height)
    return QRect(
        qt_screen.left() + int(round(local_x)),
        qt_screen.top() + int(round(local_top)),
        int(round(rect.size.width)),
        int(round(rect.size.height)),
    )
