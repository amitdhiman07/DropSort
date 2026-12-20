"""Stop a screen action when the person at the Mac moves the mouse or starts typing.

Sunny's own clicks update the expected pointer spot, so her movement is not treated as a takeover.
"""

from __future__ import annotations

import ctypes
import sys
from typing import Optional, Tuple

TAKEOVER_REPLY = "You took over, so I stopped."

_armed = False
_expected: Optional[Tuple[float, float]] = None
_MOVE = 28.0
# Letter and digit keys, space, and return. Modifiers alone are not a takeover.
_WATCH_KEYS = tuple(range(0, 50))


class _Point(ctypes.Structure):
    _fields_ = [("x", ctypes.c_double), ("y", ctypes.c_double)]


def begin() -> None:
    """Remember where the pointer is before Sunny acts."""
    global _armed, _expected
    _armed = True
    _expected = pointer()


def note_pointer(x: float, y: float) -> None:
    """Sunny moved the pointer herself. Later checks measure from here."""
    global _expected
    if _armed:
        _expected = (float(x), float(y))


def end() -> None:
    global _armed, _expected
    _armed = False
    _expected = None


def taken_over() -> bool:
    if not _armed or sys.platform != "darwin":
        return False
    now = pointer()
    if now is not None and _expected is not None:
        dx = now[0] - _expected[0]
        dy = now[1] - _expected[1]
        if (dx * dx + dy * dy) ** 0.5 > _MOVE:
            return True
    return _key_held()


def pointer() -> Optional[Tuple[float, float]]:
    if sys.platform != "darwin":
        return None
    try:
        cg = _graphics()
        event = cg.CGEventCreate(None)
        if not event:
            return None
        try:
            point = cg.CGEventGetLocation(event)
            return float(point.x), float(point.y)
        finally:
            _foundation().CFRelease(event)
    except Exception:
        return None


def _key_held() -> bool:
    try:
        cg = _graphics()
        for code in _WATCH_KEYS:
            if cg.CGEventSourceKeyState(1, int(code)):
                return True
    except Exception:
        return False
    return False


_cg = None
_cf = None


def _graphics():
    global _cg
    if _cg is None:
        lib = ctypes.cdll.LoadLibrary("/System/Library/Frameworks/CoreGraphics.framework/CoreGraphics")
        lib.CGEventCreate.restype = ctypes.c_void_p
        lib.CGEventCreate.argtypes = [ctypes.c_void_p]
        lib.CGEventGetLocation.restype = _Point
        lib.CGEventGetLocation.argtypes = [ctypes.c_void_p]
        lib.CGEventSourceKeyState.restype = ctypes.c_bool
        lib.CGEventSourceKeyState.argtypes = [ctypes.c_int, ctypes.c_uint16]
        _cg = lib
    return _cg


def _foundation():
    global _cf
    if _cf is None:
        lib = ctypes.cdll.LoadLibrary("/System/Library/Frameworks/CoreFoundation.framework/CoreFoundation")
        lib.CFRelease.argtypes = [ctypes.c_void_p]
        _cf = lib
    return _cf
