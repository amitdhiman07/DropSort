"""Scroll the window in front. Sunny does this only when asked.

A normal scroll moves in small steps. Page down, page up, top, and bottom stay one jump.
It does not click or keep watching the screen.
"""

from __future__ import annotations

import ctypes
import os
import re
import sys
import tempfile
import time
from pathlib import Path
from typing import Optional, Tuple

from dropsort.agent.rules_nlu import AgentIntent
from dropsort.agent.screen_click import _cf, accessibility_trusted
from dropsort.agent.screen_type import PERMISSION_REPLY, _activate_pid, _keyboard, _send_key

_COUNT = r"once|twice|(?:\d+|one|two|three|four|five|six|seven|eight|nine|ten)\s+times?"
_SCROLL = re.compile(
    r"^scroll"
    r"(?:\s+(?:the|this|that))?"
    r"(?:\s+(?:page|screen|window|document))?"
    r"(?:\s+(?P<dir>all the way up|all the way down|to the top|to the bottom|"
    r"upwards|downwards|upward|downward|down|up|top|bottom))?"
    r"(?:\s+(?:a bit|a little bit|a little|more))?"
    r"(?:\s+(?P<count>" + _COUNT + r"))?$"
)
_PAGE = re.compile(
    r"^(?:scroll\s+)?page\s+(?P<dir>down|up)(?:\s+(?P<count>" + _COUNT + r"))?$"
)
_SCROLL_DIR = re.compile(r"scroll\s+(down|up)")
_SCROLL_FILLER = re.compile(
    r"(?:please\s+)?scroll\s+(?:down|up)|\b(?:a bit|a little|more|the page|the document|and|then)\b"
)
_FRAME = re.compile(
    r"^(?:"
    r"(?:hey|hi|ok|okay|please|just|now)\s+|"
    r"(?:can|could|would|will)\s+you\s+(?:please\s+|kindly\s+)?|"
    r"(?:i want|i need|i would like|i d like)\s+you\s+to\s+|"
    r"go ahead and\s+|"
    r"kindly\s+"
    r")+"
)
_TAIL = re.compile(r"\s+(?:please|thanks|thank you|for me|right now)$")
_COUNTS = {
    "once": 1,
    "twice": 2,
    "one": 1,
    "two": 2,
    "three": 3,
    "four": 4,
    "five": 5,
    "six": 6,
    "seven": 7,
    "eight": 8,
    "nine": 9,
    "ten": 10,
}
_DIRECTIONS = {
    "up": "up",
    "upward": "up",
    "upwards": "up",
    "all the way up": "top",
    "down": "down",
    "downward": "down",
    "downwards": "down",
    "all the way down": "bottom",
    "top": "top",
    "to the top": "top",
    "bottom": "bottom",
    "to the bottom": "bottom",
}

# macOS virtual keys
_PAGE_UP = 116
_PAGE_DOWN = 121
_HOME = 115
_END = 119

# CGEvent fields used to make a wheel event look like a short trackpad gesture.
_SCROLL_CONTINUOUS = 88
_SCROLL_PHASE = 99
_SCROLL_POINT_DELTA = 96
_WINDOW_UNDER_POINTER = 51
_PHASE_BEGAN = 1
_PHASE_CHANGED = 2
_PHASE_ENDED = 4
_MOUSE_MOVED = 5


def parse_scroll(cmd: str) -> Optional[AgentIntent]:
    text = _unwrap_scroll(" ".join((cmd or "").lower().split()))
    page = _PAGE.match(text)
    if page:
        return _scroll_intent(page.group("dir"), "page", page.group("count"))
    match = _SCROLL.match(text)
    if match:
        direction = _DIRECTIONS.get(match.group("dir") or "", "")
        amount = "edge" if direction in {"top", "bottom"} else "step"
        return _scroll_intent(direction, amount, match.group("count"))
    # "scroll down scroll up" is one spoken turn. The last direction is the one to do.
    directions = _SCROLL_DIR.findall(text)
    leftover = " ".join(_SCROLL_FILLER.sub(" ", text).split())
    if directions and not leftover:
        return AgentIntent("scroll_screen", args={"direction": directions[-1], "amount": "step"})
    return None


def _unwrap_scroll(text: str) -> str:
    prev = None
    out = text
    while prev != out:
        prev = out
        out = _FRAME.sub("", out).strip()
        out = _TAIL.sub("", out).strip()
    return out


def _scroll_intent(direction: str, amount: str, count: Optional[str]) -> AgentIntent:
    args = {"direction": direction, "amount": amount}
    times = _times(count)
    if times > 1 and amount != "edge":
        args["times"] = times
    return AgentIntent("scroll_screen", args=args)


def _times(count: Optional[str]) -> int:
    text = " ".join((count or "").lower().split())
    if not text:
        return 1
    if text in _COUNTS:
        return max(1, min(8, _COUNTS[text]))
    word = text.split()[0]
    if word.isdigit():
        return max(1, min(8, int(word)))
    return max(1, min(8, _COUNTS.get(word, 1)))


def scroll_front(direction: str, amount: str = "step") -> Tuple[bool, str]:
    if sys.platform != "darwin":
        return False, "Scrolling works on this Mac."
    if not accessibility_trusted():
        accessibility_trusted(prompt=True)
        if not accessibility_trusted():
            return False, PERMISSION_REPLY
    from dropsort.agent.screen_look import front_window

    window = front_window()
    if window is None:
        return False, "I couldn't find a window in front to scroll."
    if direction not in {"down", "up", "top", "bottom"}:
        return False, "Scroll down, or scroll up?"
    _activate_pid(window.pid)
    time.sleep(0.08)
    before = _capture_page(window)
    saved = _cursor_location()
    spot = _scroll_point(window)
    moved = False
    try:
        if spot is not None:
            _place_cursor(spot)
            time.sleep(0.04)
        if amount == "edge":
            _send_key(_HOME if direction == "top" else _END, window.pid)
        elif amount == "page":
            _scroll_smooth(window, direction, steps=18)
        else:
            _scroll_smooth(window, direction, steps=8)
        time.sleep(0.16)
        seen = _page_shifted(window, before)
        moved = seen is True
        if seen is False:
            # A still page means the wheel missed. Retry once, aimed at the same window.
            _scroll_to_window(window, direction, steps=8 if amount == "step" else 18)
            time.sleep(0.16)
            moved = _page_shifted(window, before) is True
        if not moved and seen is False and amount == "page":
            _send_key(_PAGE_DOWN if direction == "down" else _PAGE_UP, window.pid)
            time.sleep(0.16)
            moved = _page_shifted(window, before) is True
    finally:
        if saved is not None:
            _place_cursor(saved)
        _discard_page(before)
    if not moved:
        return False, f"I tried to scroll {direction} in {window.app}, and the page didn't move."
    if amount == "edge":
        place = "the top" if direction == "top" else "the bottom"
        return True, f"Scrolled to {place} in {window.app}."
    if amount == "page":
        return True, f"Moved one page {direction} in {window.app}."
    return True, f"Scrolled {direction} in {window.app}."


class _Point(ctypes.Structure):
    _fields_ = [("x", ctypes.c_double), ("y", ctypes.c_double)]


def _scroll_smooth(window, direction: str, steps: int = 8) -> bool:
    """A short pixel gesture on the HID tap, aimed at the front window."""
    return _post_wheel(window, direction, steps, to_pid=False)


def _scroll_to_window(window, direction: str, steps: int = 8) -> bool:
    """Same gesture, delivered to the window's process."""
    return _post_wheel(window, direction, steps, to_pid=True)


def _post_wheel(window, direction: str, steps: int, to_pid: bool) -> bool:
    spot = _scroll_point(window)
    # Negative pixel values move the page down.
    delta = -42 if direction in {"down", "bottom"} else 42
    cg = _keyboard()
    _bind_scroll(cg)
    sent = False
    # Chrome treats a phased synthetic scroll as a trackpad gesture and can drop it.
    # A continuous pixel wheel with no phase is what a smooth wheel actually sends.
    for _ in range(max(1, int(steps))):
        event = cg.CGEventCreateScrollWheelEvent2(None, 0, 1, int(delta), 0, 0)
        if not event:
            return sent
        try:
            if spot is not None:
                cg.CGEventSetLocation(event, _Point(spot[0], spot[1]))
            cg.CGEventSetIntegerValueField(event, _SCROLL_CONTINUOUS, 1)
            cg.CGEventSetIntegerValueField(event, _SCROLL_PHASE, 0)
            cg.CGEventSetDoubleValueField(event, _SCROLL_POINT_DELTA, float(delta))
            if to_pid and getattr(window, "window_id", 0):
                cg.CGEventSetIntegerValueField(event, _WINDOW_UNDER_POINTER, int(window.window_id))
            if to_pid and getattr(window, "pid", 0):
                cg.CGEventPostToPid(int(window.pid), event)
            else:
                cg.CGEventPost(0, event)
            sent = True
        finally:
            _cf().CFRelease(event)
        time.sleep(0.016)
    return sent


def _bind_scroll(cg) -> None:
    cg.CGEventCreateScrollWheelEvent2.restype = ctypes.c_void_p
    cg.CGEventCreateScrollWheelEvent2.argtypes = [
        ctypes.c_void_p,
        ctypes.c_uint32,
        ctypes.c_uint32,
        ctypes.c_int32,
        ctypes.c_int32,
        ctypes.c_int32,
    ]
    cg.CGEventSetLocation.argtypes = [ctypes.c_void_p, _Point]
    cg.CGEventSetLocation.restype = None
    cg.CGEventPost.argtypes = [ctypes.c_uint32, ctypes.c_void_p]
    cg.CGEventPost.restype = None
    cg.CGEventPostToPid.argtypes = [ctypes.c_int, ctypes.c_void_p]
    cg.CGEventPostToPid.restype = None
    cg.CGEventSetIntegerValueField.argtypes = [ctypes.c_void_p, ctypes.c_uint32, ctypes.c_int64]
    cg.CGEventSetIntegerValueField.restype = None
    cg.CGEventSetDoubleValueField.argtypes = [ctypes.c_void_p, ctypes.c_uint32, ctypes.c_double]
    cg.CGEventSetDoubleValueField.restype = None


_pointer_lib = None


def _pointer():
    global _pointer_lib
    if _pointer_lib is None:
        lib = ctypes.cdll.LoadLibrary("/System/Library/Frameworks/CoreGraphics.framework/CoreGraphics")
        lib.CGWarpMouseCursorPosition.argtypes = [_Point]
        lib.CGWarpMouseCursorPosition.restype = ctypes.c_int32
        lib.CGEventCreate.restype = ctypes.c_void_p
        lib.CGEventCreate.argtypes = [ctypes.c_void_p]
        lib.CGEventGetLocation.restype = _Point
        lib.CGEventGetLocation.argtypes = [ctypes.c_void_p]
        lib.CGEventCreateMouseEvent.restype = ctypes.c_void_p
        lib.CGEventCreateMouseEvent.argtypes = [ctypes.c_void_p, ctypes.c_uint32, _Point, ctypes.c_uint32]
        lib.CGEventPost.argtypes = [ctypes.c_uint32, ctypes.c_void_p]
        _pointer_lib = lib
    return _pointer_lib


def _cursor_location() -> Optional[Tuple[float, float]]:
    if sys.platform != "darwin":
        return None
    try:
        event = _pointer().CGEventCreate(None)
        if not event:
            return None
        try:
            point = _pointer().CGEventGetLocation(event)
            return (float(point.x), float(point.y))
        finally:
            _cf().CFRelease(event)
    except Exception:
        return None


def _place_cursor(spot: Tuple[float, float]) -> None:
    """Put the pointer on the scroll point. A warp alone does not tell the app the mouse moved."""
    if sys.platform != "darwin":
        return
    point = _Point(float(spot[0]), float(spot[1]))
    cg = _pointer()
    cg.CGWarpMouseCursorPosition(point)
    moved = cg.CGEventCreateMouseEvent(None, _MOUSE_MOVED, point, 0)
    if not moved:
        return
    try:
        cg.CGEventPost(0, moved)
    finally:
        _cf().CFRelease(moved)


def _scroll_point(window) -> Optional[Tuple[float, float]]:
    bounds = _window_bounds(window)
    if bounds is None:
        return None
    x, y, w, h = bounds
    covers = _own_covers()
    # Prefer the middle, then a lower band. Sunny's bar sits along the top.
    candidates = (
        (0.50, 0.55),
        (0.50, 0.72),
        (0.35, 0.55),
        (0.65, 0.55),
        (0.50, 0.38),
    )
    for fx, fy in candidates:
        spot = (x + w * fx, y + h * fy)
        if not _covered(spot, covers):
            return spot
    return (x + w / 2.0, y + h / 2.0)


def _covered(spot: Tuple[float, float], covers) -> bool:
    px, py = spot
    for x, y, w, h in covers:
        if x <= px <= x + w and y <= py <= y + h:
            return True
    return False


def _window_bounds(window) -> Optional[Tuple[float, float, float, float]]:
    if sys.platform != "darwin" or getattr(window, "window_id", 0) <= 0:
        return None
    for item in _window_infos():
        if item[0] == int(window.window_id):
            return item[1]
    return None


def _own_covers():
    own = os.getpid()
    found = []
    for _wid, bounds, pid, _layer in _window_infos(with_owner=True):
        if pid == own and bounds[2] >= 20 and bounds[3] >= 20:
            found.append(bounds)
    return found


def _window_infos(with_owner: bool = False):
    try:
        from dropsort.agent.screen_look import _cf_key, _cf_num, _core_foundation, _core_graphics

        cf = _core_foundation()
        cg = _core_graphics()
        arr = cg.CGWindowListCopyWindowInfo(1 | 16, 0)
        if not arr:
            return []
        keys = {
            name: _cf_key(name)
            for name in ("kCGWindowNumber", "kCGWindowBounds", "kCGWindowOwnerPID", "kCGWindowLayer")
        }
        bound = {name: _cf_key(name) for name in ("X", "Y", "Width", "Height")}
        found = []
        try:
            for i in range(int(cf.CFArrayGetCount(arr))):
                item = cf.CFArrayGetValueAtIndex(arr, i)
                bounds = cf.CFDictionaryGetValue(item, keys["kCGWindowBounds"])
                if not bounds:
                    continue
                box = (
                    _cf_num(cf.CFDictionaryGetValue(bounds, bound["X"])),
                    _cf_num(cf.CFDictionaryGetValue(bounds, bound["Y"])),
                    _cf_num(cf.CFDictionaryGetValue(bounds, bound["Width"])),
                    _cf_num(cf.CFDictionaryGetValue(bounds, bound["Height"])),
                )
                wid = int(_cf_num(cf.CFDictionaryGetValue(item, keys["kCGWindowNumber"])))
                if not with_owner:
                    found.append((wid, box))
                    continue
                pid = int(_cf_num(cf.CFDictionaryGetValue(item, keys["kCGWindowOwnerPID"])))
                layer = int(_cf_num(cf.CFDictionaryGetValue(item, keys["kCGWindowLayer"])))
                found.append((wid, box, pid, layer))
        finally:
            for ref in list(keys.values()) + list(bound.values()):
                cf.CFRelease(ref)
            cf.CFRelease(arr)
        return found
    except Exception:
        return []


def _window_center(window) -> Optional[Tuple[float, float]]:
    bounds = _window_bounds(window)
    if bounds is None:
        return None
    x, y, w, h = bounds
    if w < 2 or h < 2:
        return None
    return (x + w / 2.0, y + h / 2.0)


def _capture_page(window) -> Optional[Path]:
    try:
        from dropsort.agent.screen_look import capture_window

        folder = Path(tempfile.mkdtemp(prefix="sunny-scroll-"))
        dest = folder / "before.png"
        if not capture_window(window, dest):
            _discard_page(dest)
            return None
        return dest
    except Exception:
        return None


def _discard_page(path: Optional[Path]) -> None:
    if path is None:
        return
    try:
        from dropsort.agent.screen_look import discard_capture

        discard_capture(path)
    except Exception:
        pass


def _page_shifted(window, before: Optional[Path]) -> Optional[bool]:
    """True when the window pixels moved vertically. None when the page could not be read."""
    if before is None or not before.is_file():
        return None
    after = None
    try:
        from dropsort.agent.screen_look import capture_window

        after = before.with_name("after.png")
        if not capture_window(window, after):
            return None
        return _images_shifted(before, after)
    except Exception:
        return None
    finally:
        if after is not None:
            try:
                after.unlink(missing_ok=True)
            except Exception:
                pass


def _images_shifted(before: Path, after: Path) -> Optional[bool]:
    from PIL import Image

    with Image.open(before) as left, Image.open(after) as right:
        first = left.convert("L")
        second = right.convert("L")
        if first.size != second.size:
            second = second.resize(first.size)
        width, height = first.size
        if width < 40 or height < 40:
            return None
        # Ignore the window chrome. The page is the middle of the capture.
        box = (int(width * 0.12), int(height * 0.16), int(width * 0.88), int(height * 0.90))
        first = first.crop(box).resize((96, 140))
        second = second.crop(box).resize((96, 140))
        if _region_shifted(first, second) is True:
            return True
        # A playing video changes the middle of the page. The side columns still
        # show a scroll when the page itself moved.
        width, height = first.size
        left = first.crop((0, 0, max(8, width // 5), height))
        left_after = second.crop((0, 0, max(8, width // 5), height))
        right = first.crop((width - max(8, width // 4), 0, width, height))
        right_after = second.crop((width - max(8, width // 4), 0, width, height))
        if _region_shifted(left, left_after) is True or _region_shifted(right, right_after) is True:
            return True
        if _region_shifted(first, second) is False:
            return False
        return None


def _region_shifted(first, second) -> Optional[bool]:
    still = _band_diff(first, second, 0)
    if still < 1.6:
        return False
    best = still
    best_dy = 0
    span = max(8, first.size[1] - 24)
    for dy in range(-span, span + 1):
        if dy == 0:
            continue
        score = _band_diff(first, second, dy)
        if score < best:
            best = score
            best_dy = dy
    if abs(best_dy) >= 2 and best <= still * 0.78:
        return True
    return None


def _band_diff(first, second, dy: int) -> float:
    width, height = first.size
    start = max(0, dy)
    end = min(height, height + dy)
    if end - start < 40:
        return 999.0
    a = first.crop((0, start, width, end))
    b = second.crop((0, start - dy, width, end - dy))
    left = a.tobytes()
    right = b.tobytes()
    total = 0
    for i in range(len(left)):
        total += abs(left[i] - right[i])
    return total / float(len(left))
