"""Click one named control in the window in front. Sunny does this only when asked.

The click uses macOS Accessibility. It does not type, scroll, or watch the screen.
"""

from __future__ import annotations

import ctypes
import re
import sys
from dataclasses import dataclass
from typing import Iterable, List, Optional, Sequence, Tuple

PERMISSION_REPLY = (
    "I need Accessibility to click in other apps. "
    "Turn on DropSort in System Settings → Privacy & Security → Accessibility, then quit DropSort and open it again."
)

_CLICKABLE_ROLES = {
    "AXButton",
    "AXLink",
    "AXCheckBox",
    "AXRadioButton",
    "AXMenuItem",
    "AXMenuButton",
    "AXPopUpButton",
    "AXTab",
    "AXDisclosureTriangle",
    "AXComboBox",
}
_DESTRUCTIVE = re.compile(
    r"\b(?:delete|trash|remove|send|submit|quit|close|discard|empty|purchase|buy|pay|"
    r"sign out|log out|don't save|dont save|move to trash)\b",
    re.I,
)
_MAX_NODES = 8000
_MAX_DEPTH = 64
_CHILD_ATTRS = ("AXChildren", "AXVisibleChildren", "AXContents")


@dataclass
class Control:
    name: str
    role: str
    x: float
    y: float
    width: float
    height: float
    enabled: bool = True
    pressable: bool = True
    handle: int = 0
    hint: str = ""
    checked: Optional[bool] = None


def _toggle_control(role: str, name: str, hint: str) -> bool:
    if role in {"AXCheckBox", "AXRadioButton"}:
        return True
    return bool(re.search(r"\b(?:unlike|like|dislike)\b", f"{name} {hint}", re.I))


def normalize_label(text: str) -> str:
    cleaned = re.sub(r"[^a-z0-9]+", " ", (text or "").lower())
    return " ".join(cleaned.split())


def destructive_target(name: str) -> bool:
    return bool(_DESTRUCTIVE.search(name or ""))


def control_label(control: Control) -> str:
    """Spoken text for a control: the visible name plus any accessibility hint."""
    parts = []
    for part in (control.name, control.hint):
        text = normalize_label(part)
        if text and text not in parts:
            parts.append(text)
    return " ".join(parts)


def phrase_in_label(label: str, want: str) -> bool:
    """True when ``want`` is a whole word in ``label``, including likes for like."""
    if not label or not want:
        return False
    if label == want or f" {want} " in f" {label} ":
        return True
    if " " in want or len(want) < 3:
        return False
    return any(token == want or token.startswith(want) for token in label.split())


def match_control(controls: Sequence[Control], query: str) -> Optional[Control]:
    """Best enabled control for a spoken name. Exact labels beat partial ones."""
    want = normalize_label(query)
    if not want:
        return None
    best: Optional[Control] = None
    best_score = 0
    for control in controls:
        if not control.enabled:
            continue
        label = control_label(control)
        if not label:
            continue
        if label == want or normalize_label(control.name) == want:
            score = 100
        elif label.startswith(want) or normalize_label(control.name).startswith(want) or want.startswith(label):
            score = 80
        elif phrase_in_label(label, want):
            score = 60
        else:
            continue
        if control.role in _CLICKABLE_ROLES or control.pressable:
            score += 5
        # Prefer the tighter label when two controls both contain the words.
        # A long page label such as "like this video" still has to stay matchable.
        score -= min(20, max(0, len(label) - len(want)))
        if score < 60:
            score = 60
        if score > best_score:
            best = control
            best_score = score
    if best is None or best_score < 60:
        return None
    return best


def nearby_names(controls: Sequence[Control], limit: int = 4, query: str = "") -> List[str]:
    want = normalize_label(query)
    preferred: List[str] = []
    rest: List[str] = []
    for control in controls:
        name = " ".join((control.name or "").split())
        if not name:
            continue
        if control.role not in _CLICKABLE_ROLES and not control.pressable:
            continue
        bucket = preferred if want and phrase_in_label(control_label(control), want) else rest
        if name not in bucket:
            bucket.append(name)
    names: List[str] = []
    for name in preferred + rest:
        if name in names:
            continue
        names.append(name)
        if len(names) >= limit:
            break
    return names


def accessibility_trusted(prompt: bool = False) -> bool:
    if sys.platform != "darwin":
        return False
    try:
        api = _appserv()
        if not prompt:
            api.AXIsProcessTrusted.restype = ctypes.c_bool
            return bool(api.AXIsProcessTrusted())
        return _prompt_accessibility(api)
    except Exception:
        return False


def list_controls(pid: int, window_title: str = "") -> List[Control]:
    """Visible named controls in ``pid``'s front window. Empty when Accessibility is off."""
    if sys.platform != "darwin" or pid <= 0 or not accessibility_trusted():
        return []
    api = _appserv()
    app = api.AXUIElementCreateApplication(int(pid))
    if not app:
        return []
    found: List[Control] = []
    try:
        # Chrome and other web apps hide page controls until an assistive client asks.
        _enable_web_accessibility(api, app)
        window = _pick_window(api, app, window_title)
        root = window or app
        try:
            seen = {}
            try:
                _walk(api, root, found, depth=0, budget=[_MAX_NODES], seen=seen)
            finally:
                for held in seen:
                    _cf().CFRelease(held)
        finally:
            if window:
                _cf().CFRelease(window)
        return found
    finally:
        _cf().CFRelease(app)


def window_flag(window: int, name: str) -> Optional[bool]:
    if sys.platform != "darwin" or not window:
        return None
    ref = _attr(_appserv(), int(window), name)
    if not ref:
        return None
    try:
        if _cf().CFGetTypeID(ref) != _cf().CFBooleanGetTypeID():
            return None
        return bool(_cf().CFBooleanGetValue(ref))
    finally:
        _cf().CFRelease(ref)


def set_window_flag(window: int, name: str, value: bool) -> bool:
    if sys.platform != "darwin" or not window:
        return False
    key = _cf_string(name)
    if not key:
        return False
    flag = ctypes.c_void_p.in_dll(_cf(), "kCFBooleanTrue" if value else "kCFBooleanFalse")
    try:
        return _appserv().AXUIElementSetAttributeValue(int(window), key, flag) == 0
    finally:
        _cf().CFRelease(key)


def window_minimized(window: int) -> Optional[bool]:
    return window_flag(window, "AXMinimized")


def set_window_minimized(window: int, minimized: bool) -> bool:
    return set_window_flag(window, "AXMinimized", minimized)


def window_fullscreen(window: int) -> Optional[bool]:
    return window_flag(window, "AXFullScreen")


def zoom_button_center(window: int) -> Optional[tuple]:
    """Screen point of the window's zoom button, if it has one."""
    if sys.platform != "darwin" or not window:
        return None
    api = _appserv()
    button = _attr(api, int(window), "AXZoomButton")
    if not button:
        return None
    try:
        point = _attr_point(api, button)
        size = _attr_size(api, button)
        if point is None or size is None or size.width < 2 or size.height < 2:
            return None
        return (point.x + size.width / 2.0, point.y + size.height / 2.0)
    finally:
        _cf().CFRelease(button)


def minimize_button_center(window: int) -> Optional[tuple]:
    """Screen point of the window's minimize button, if it has one."""
    if sys.platform != "darwin" or not window:
        return None
    api = _appserv()
    button = _attr(api, int(window), "AXMinimizeButton")
    if not button:
        return None
    try:
        point = _attr_point(api, button)
        size = _attr_size(api, button)
        if point is None or size is None or size.width < 2 or size.height < 2:
            return None
        return (point.x + size.width / 2.0, point.y + size.height / 2.0)
    finally:
        _cf().CFRelease(button)


def app_windows(pid: int) -> List[int]:
    """Retained AX windows for ``pid``. The caller releases them."""
    if sys.platform != "darwin" or pid <= 0:
        return []
    api = _appserv()
    app = api.AXUIElementCreateApplication(int(pid))
    if not app:
        return []
    windows = 0
    found: List[int] = []
    try:
        windows = _attr(api, app, "AXWindows")
        if not windows:
            return []
        for i in range(int(_cf().CFArrayGetCount(windows))):
            item = int(_cf().CFArrayGetValueAtIndex(windows, i) or 0)
            if item:
                _cf().CFRetain(item)
                found.append(item)
        return found
    finally:
        if windows:
            _cf().CFRelease(windows)
        _cf().CFRelease(app)


def release_windows(windows: Iterable[int]) -> None:
    for window in windows:
        if window:
            _cf().CFRelease(int(window))


def press_control(control: Control) -> bool:
    """Press the control, or click its center when it has no press action."""
    if sys.platform != "darwin":
        return False
    if control.handle and _press(control.handle):
        return True
    if control.width < 2 or control.height < 2:
        return False
    return click_at(control.x + control.width / 2.0, control.y + control.height / 2.0)


def click_at(x: float, y: float) -> bool:
    """Click a screen point. Used when the control has no Accessibility name."""
    if sys.platform != "darwin":
        return False
    return _click_point(float(x), float(y))


def drag_between(start: Tuple[float, float], end: Tuple[float, float]) -> bool:
    """Drag from one screen point to another."""
    if sys.platform != "darwin":
        return False
    cg = _core_graphics()
    origin = _Point(float(start[0]), float(start[1]))
    dest = _Point(float(end[0]), float(end[1]))
    down = cg.CGEventCreateMouseEvent(None, 1, origin, 0)
    if not down:
        return False
    try:
        cg.CGEventPost(0, down)
    finally:
        _cf().CFRelease(down)
    steps = 8
    for i in range(1, steps + 1):
        x = start[0] + (end[0] - start[0]) * i / steps
        y = start[1] + (end[1] - start[1]) * i / steps
        dragged = cg.CGEventCreateMouseEvent(None, 6, _Point(float(x), float(y)), 0)
        if not dragged:
            return False
        try:
            cg.CGEventPost(0, dragged)
        finally:
            _cf().CFRelease(dragged)
    up = cg.CGEventCreateMouseEvent(None, 2, dest, 0)
    if not up:
        return False
    try:
        cg.CGEventPost(0, up)
    finally:
        _cf().CFRelease(up)
    try:
        from dropsort.agent.screen_guard import note_pointer

        note_pointer(end[0], end[1])
    except Exception:
        pass
    return True


def page_text(pid: int, window_title: str = "", limit: int = 1800) -> str:
    """Visible text in the front window, from Accessibility. Empty when the page exposes none."""
    if sys.platform != "darwin" or pid <= 0 or not accessibility_trusted():
        return ""
    api = _appserv()
    app = api.AXUIElementCreateApplication(int(pid))
    if not app:
        return ""
    lines: List[str] = []
    try:
        _enable_web_accessibility(api, app)
        window = _pick_window(api, app, window_title)
        root = window or app
        seen = {}
        try:
            _walk_text(api, root, lines, depth=0, budget=[_MAX_NODES], seen=seen, limit=limit)
        finally:
            for held in seen:
                _cf().CFRelease(held)
            if window:
                _cf().CFRelease(window)
    finally:
        _cf().CFRelease(app)
    text = "\n".join(lines).strip()
    return text[:limit]


def focused_point(pid: int, window_title: str = "") -> Optional[Tuple[float, float]]:
    """Center of the focused control, when the app exposes one."""
    if sys.platform != "darwin" or pid <= 0 or not accessibility_trusted():
        return None
    api = _appserv()
    app = api.AXUIElementCreateApplication(int(pid))
    if not app:
        return None
    try:
        focused = _attr(api, app, "AXFocusedUIElement")
        if not focused:
            return None
        try:
            point = _attr_point(api, focused)
            size = _attr_size(api, focused)
            if not point or not size or size.width < 2 or size.height < 2:
                return None
            return float(point.x) + float(size.width) / 2.0, float(point.y) + float(size.height) / 2.0
        finally:
            _cf().CFRelease(focused)
    finally:
        _cf().CFRelease(app)


def release_controls(controls: Iterable[Control]) -> None:
    cf = _cf()
    for control in controls:
        if control.handle:
            cf.CFRelease(control.handle)
            control.handle = 0


# ------------------------------------------------------------------ matching helpers used by tests stay above


_cf_lib = None
_ax_lib = None
_cg_lib = None


def _cf():
    global _cf_lib
    if _cf_lib is None:
        lib = ctypes.cdll.LoadLibrary("/System/Library/Frameworks/CoreFoundation.framework/CoreFoundation")
        lib.CFRelease.argtypes = [ctypes.c_void_p]
        lib.CFRetain.restype = ctypes.c_void_p
        lib.CFRetain.argtypes = [ctypes.c_void_p]
        lib.CFArrayGetCount.restype = ctypes.c_long
        lib.CFArrayGetCount.argtypes = [ctypes.c_void_p]
        lib.CFArrayGetValueAtIndex.restype = ctypes.c_void_p
        lib.CFArrayGetValueAtIndex.argtypes = [ctypes.c_void_p, ctypes.c_long]
        lib.CFStringCreateWithCString.restype = ctypes.c_void_p
        lib.CFStringCreateWithCString.argtypes = [ctypes.c_void_p, ctypes.c_char_p, ctypes.c_uint32]
        lib.CFStringGetCString.restype = ctypes.c_bool
        lib.CFStringGetCString.argtypes = [ctypes.c_void_p, ctypes.c_char_p, ctypes.c_long, ctypes.c_uint32]
        lib.CFGetTypeID.restype = ctypes.c_ulong
        lib.CFGetTypeID.argtypes = [ctypes.c_void_p]
        lib.CFStringGetTypeID.restype = ctypes.c_ulong
        lib.CFBooleanGetTypeID.restype = ctypes.c_ulong
        lib.CFBooleanGetValue.restype = ctypes.c_bool
        lib.CFBooleanGetValue.argtypes = [ctypes.c_void_p]
        lib.CFNumberGetTypeID.restype = ctypes.c_ulong
        lib.CFNumberGetValue.restype = ctypes.c_bool
        lib.CFNumberGetValue.argtypes = [ctypes.c_void_p, ctypes.c_int, ctypes.c_void_p]
        _cf_lib = lib
    return _cf_lib


def _appserv():
    global _ax_lib
    if _ax_lib is None:
        lib = ctypes.cdll.LoadLibrary("/System/Library/Frameworks/ApplicationServices.framework/ApplicationServices")
        lib.AXUIElementCreateApplication.restype = ctypes.c_void_p
        lib.AXUIElementCreateApplication.argtypes = [ctypes.c_int]
        lib.AXUIElementCopyAttributeValue.restype = ctypes.c_int
        lib.AXUIElementCopyAttributeValue.argtypes = [ctypes.c_void_p, ctypes.c_void_p, ctypes.POINTER(ctypes.c_void_p)]
        lib.AXUIElementSetAttributeValue.restype = ctypes.c_int
        lib.AXUIElementSetAttributeValue.argtypes = [ctypes.c_void_p, ctypes.c_void_p, ctypes.c_void_p]
        lib.AXUIElementCopyActionNames.restype = ctypes.c_int
        lib.AXUIElementCopyActionNames.argtypes = [ctypes.c_void_p, ctypes.POINTER(ctypes.c_void_p)]
        lib.AXUIElementPerformAction.restype = ctypes.c_int
        lib.AXUIElementPerformAction.argtypes = [ctypes.c_void_p, ctypes.c_void_p]
        lib.AXValueGetType.restype = ctypes.c_int
        lib.AXValueGetType.argtypes = [ctypes.c_void_p]
        lib.AXValueGetValue.restype = ctypes.c_bool
        lib.AXValueGetValue.argtypes = [ctypes.c_void_p, ctypes.c_int, ctypes.c_void_p]
        lib.AXIsProcessTrusted.restype = ctypes.c_bool
        _ax_lib = lib
    return _ax_lib


def _cf_string(text: str) -> int:
    return int(_cf().CFStringCreateWithCString(None, text.encode("utf-8"), 0x08000100) or 0)


def _cf_text(ref: int) -> str:
    if not ref:
        return ""
    buf = ctypes.create_string_buffer(1024)
    if _cf().CFStringGetCString(ref, buf, 1024, 0x08000100):
        return buf.value.decode("utf-8", "replace")
    return ""


def _attr(api, element: int, name: str) -> int:
    key = _cf_string(name)
    if not key:
        return 0
    out = ctypes.c_void_p()
    try:
        err = api.AXUIElementCopyAttributeValue(element, key, ctypes.byref(out))
    finally:
        _cf().CFRelease(key)
    if err != 0 or not out.value:
        return 0
    return int(out.value)


def _attr_text(api, element: int, name: str) -> str:
    ref = _attr(api, element, name)
    if not ref:
        return ""
    try:
        if _cf().CFGetTypeID(ref) != _cf().CFStringGetTypeID():
            return ""
        return _cf_text(ref).strip()
    finally:
        _cf().CFRelease(ref)


def _attr_checked(api, element: int) -> Optional[bool]:
    """Checkbox state. YouTube Like is a checkbox: 1 means already liked."""
    text = _attr_text(api, element, "AXValue").lower()
    if text in {"0", "1", "true", "false", "on", "off"}:
        return text in {"1", "true", "on"}
    ref = _attr(api, element, "AXValue")
    if not ref:
        return None
    try:
        kind = _cf().CFGetTypeID(ref)
        if kind == _cf().CFBooleanGetTypeID():
            return bool(_cf().CFBooleanGetValue(ref))
        if kind == _cf().CFNumberGetTypeID():
            number = ctypes.c_long(0)
            if _cf().CFNumberGetValue(ref, 9, ctypes.byref(number)):
                return int(number.value) != 0
    finally:
        _cf().CFRelease(ref)
    return None


def control_checked(handle: int) -> Optional[bool]:
    if sys.platform != "darwin" or not handle:
        return None
    return _attr_checked(_appserv(), int(handle))


def _attr_bool(api, element: int, name: str, default: bool = True) -> bool:
    ref = _attr(api, element, name)
    if not ref:
        return default
    try:
        if _cf().CFGetTypeID(ref) != _cf().CFBooleanGetTypeID():
            return default
        return bool(_cf().CFBooleanGetValue(ref))
    finally:
        _cf().CFRelease(ref)


class _Point(ctypes.Structure):
    _fields_ = [("x", ctypes.c_double), ("y", ctypes.c_double)]


class _Size(ctypes.Structure):
    _fields_ = [("width", ctypes.c_double), ("height", ctypes.c_double)]


def _attr_point(api, element: int) -> Optional[_Point]:
    ref = _attr(api, element, "AXPosition")
    if not ref:
        return None
    point = _Point()
    try:
        if api.AXValueGetType(ref) != 1:
            return None
        if not api.AXValueGetValue(ref, 1, ctypes.byref(point)):
            return None
        return point
    finally:
        _cf().CFRelease(ref)


def _attr_size(api, element: int) -> Optional[_Size]:
    ref = _attr(api, element, "AXSize")
    if not ref:
        return None
    size = _Size()
    try:
        if api.AXValueGetType(ref) != 2:
            return None
        if not api.AXValueGetValue(ref, 2, ctypes.byref(size)):
            return None
        return size
    finally:
        _cf().CFRelease(ref)


def _actions(api, element: int) -> List[str]:
    out = ctypes.c_void_p()
    if api.AXUIElementCopyActionNames(element, ctypes.byref(out)) != 0 or not out.value:
        return []
    names: List[str] = []
    try:
        for i in range(int(_cf().CFArrayGetCount(out.value))):
            item = _cf().CFArrayGetValueAtIndex(out.value, i)
            text = _cf_text(item)
            if text:
                names.append(text)
        return names
    finally:
        _cf().CFRelease(out.value)


def _enable_web_accessibility(api, app: int) -> None:
    """Ask Chrome-style apps to expose the page, not only the toolbar."""
    yes = ctypes.c_void_p.in_dll(_cf(), "kCFBooleanTrue")
    for name in ("AXManualAccessibility", "AXEnhancedUserInterface"):
        key = _cf_string(name)
        if not key:
            continue
        try:
            api.AXUIElementSetAttributeValue(app, key, yes)
        finally:
            _cf().CFRelease(key)


def _pick_window(api, app: int, title: str) -> int:
    focused = _attr(api, app, "AXFocusedWindow")
    windows = _attr(api, app, "AXWindows")
    if not windows:
        return focused
    chosen = 0
    want = normalize_label(title)
    try:
        count = int(_cf().CFArrayGetCount(windows))
        for i in range(count):
            item = int(_cf().CFArrayGetValueAtIndex(windows, i) or 0)
            if not item:
                continue
            name = _attr_text(api, item, "AXTitle")
            if want and want in normalize_label(name):
                chosen = item
                _cf().CFRetain(chosen)
                break
        if chosen:
            if focused:
                _cf().CFRelease(focused)
            return chosen
        if focused:
            return focused
        if count:
            item = int(_cf().CFArrayGetValueAtIndex(windows, 0) or 0)
            if item:
                _cf().CFRetain(item)
                return item
        return 0
    finally:
        _cf().CFRelease(windows)


def _control_text(api, element: int) -> tuple:
    title = _attr_text(api, element, "AXTitle")
    description = _attr_text(api, element, "AXDescription")
    help_text = _attr_text(api, element, "AXHelp")
    labels = []
    for text in (title, description, help_text):
        if text and text not in labels:
            labels.append(text)
    if not labels:
        value = _attr_text(api, element, "AXValue")
        if value and len(value) <= 80:
            labels.append(value)
    if not labels:
        return "", ""
    # A count such as 13K is the visible title. The like label is often the description.
    display = next((text for text in labels if re.search(r"[A-Za-z]", text)), labels[0])
    hint = " ".join(text for text in labels if text != display)
    return display, hint


def _children(api, element: int) -> int:
    for name in _CHILD_ATTRS:
        children = _attr(api, element, name)
        if children and int(_cf().CFArrayGetCount(children)) > 0:
            return children
        if children:
            _cf().CFRelease(children)
    return 0


def _walk(api, element: int, found: List[Control], depth: int, budget: List[int], seen: dict) -> None:
    # Retain each visited element. A raw pointer can be reused after its parent array is released,
    # and treating that reused address as already seen skips real controls such as YouTube Like.
    if not element or depth > _MAX_DEPTH or budget[0] <= 0 or element in seen:
        return
    _cf().CFRetain(element)
    seen[element] = True
    budget[0] -= 1
    role = _attr_text(api, element, "AXRole")
    name, hint = _control_text(api, element)
    actions = _actions(api, element)
    pressable = "AXPress" in actions
    if name and (pressable or role in _CLICKABLE_ROLES):
        point = _attr_point(api, element)
        size = _attr_size(api, element)
        _cf().CFRetain(element)
        found.append(
            Control(
                name=name,
                role=role,
                x=float(point.x) if point else 0.0,
                y=float(point.y) if point else 0.0,
                width=float(size.width) if size else 0.0,
                height=float(size.height) if size else 0.0,
                enabled=_attr_bool(api, element, "AXEnabled", True),
                pressable=pressable,
                handle=int(element),
                hint=hint,
                checked=_attr_checked(api, element) if _toggle_control(role, name, hint) else None,
            )
        )
    children = _children(api, element)
    if not children:
        return
    try:
        for i in range(int(_cf().CFArrayGetCount(children))):
            child = int(_cf().CFArrayGetValueAtIndex(children, i) or 0)
            if child:
                _walk(api, child, found, depth + 1, budget, seen)
    finally:
        _cf().CFRelease(children)


_TEXT_ROLES = {"AXStaticText", "AXHeading", "AXTextArea", "AXTextField"}


def _walk_text(api, element: int, lines: List[str], depth: int, budget: List[int], seen: dict, limit: int) -> None:
    if not element or depth > _MAX_DEPTH or budget[0] <= 0 or element in seen:
        return
    if sum(len(line) for line in lines) >= limit:
        return
    _cf().CFRetain(element)
    seen[element] = True
    budget[0] -= 1
    role = _attr_text(api, element, "AXRole")
    if role in _TEXT_ROLES:
        value = _attr_text(api, element, "AXValue") or _attr_text(api, element, "AXTitle")
        cleaned = " ".join((value or "").split())
        if cleaned and cleaned not in lines and len(cleaned) > 1:
            lines.append(cleaned)
    children = _children(api, element)
    if not children:
        return
    try:
        for i in range(int(_cf().CFArrayGetCount(children))):
            child = int(_cf().CFArrayGetValueAtIndex(children, i) or 0)
            if child:
                _walk_text(api, child, lines, depth + 1, budget, seen, limit)
    finally:
        _cf().CFRelease(children)


def _press(handle: int) -> bool:
    action = _cf_string("AXPress")
    if not action:
        return False
    try:
        return _appserv().AXUIElementPerformAction(handle, action) == 0
    finally:
        _cf().CFRelease(action)


def _click_point(x: float, y: float) -> bool:
    cg = _core_graphics()
    point = _Point(float(x), float(y))
    down = cg.CGEventCreateMouseEvent(None, 1, point, 0)
    up = cg.CGEventCreateMouseEvent(None, 2, point, 0)
    if not down or not up:
        if down:
            _cf().CFRelease(down)
        if up:
            _cf().CFRelease(up)
        return False
    try:
        cg.CGEventPost(0, down)
        cg.CGEventPost(0, up)
        try:
            from dropsort.agent.screen_guard import note_pointer

            note_pointer(x, y)
        except Exception:
            pass
        return True
    finally:
        _cf().CFRelease(down)
        _cf().CFRelease(up)


def _core_graphics():
    global _cg_lib
    if _cg_lib is None:
        lib = ctypes.cdll.LoadLibrary("/System/Library/Frameworks/CoreGraphics.framework/CoreGraphics")
        lib.CGEventCreateMouseEvent.restype = ctypes.c_void_p
        lib.CGEventCreateMouseEvent.argtypes = [ctypes.c_void_p, ctypes.c_uint32, _Point, ctypes.c_uint32]
        lib.CGEventPost.argtypes = [ctypes.c_uint32, ctypes.c_void_p]
        _cg_lib = lib
    return _cg_lib


def _prompt_accessibility(api) -> bool:
    """Ask macOS to show the Accessibility prompt once. Returns whether DropSort is already trusted."""
    try:
        api.AXIsProcessTrustedWithOptions.restype = ctypes.c_bool
        api.AXIsProcessTrustedWithOptions.argtypes = [ctypes.c_void_p]
        key = ctypes.c_void_p.in_dll(api, "kAXTrustedCheckOptionPrompt")
        objc = ctypes.cdll.LoadLibrary("/usr/lib/libobjc.A.dylib")
        objc.objc_getClass.restype = ctypes.c_void_p
        objc.objc_getClass.argtypes = [ctypes.c_char_p]
        objc.sel_registerName.restype = ctypes.c_void_p
        objc.sel_registerName.argtypes = [ctypes.c_char_p]
        msg = ctypes.CFUNCTYPE(ctypes.c_void_p, ctypes.c_void_p, ctypes.c_void_p, ctypes.c_void_p, ctypes.c_void_p)(
            ctypes.cast(objc.objc_msgSend, ctypes.c_void_p).value
        )
        yes = ctypes.c_void_p.in_dll(_cf(), "kCFBooleanTrue")
        dictionary = msg(
            objc.objc_getClass(b"NSDictionary"),
            objc.sel_registerName(b"dictionaryWithObject:forKey:"),
            yes,
            key,
        )
        return bool(api.AXIsProcessTrustedWithOptions(dictionary))
    except Exception:
        api.AXIsProcessTrusted.restype = ctypes.c_bool
        return bool(api.AXIsProcessTrusted())
