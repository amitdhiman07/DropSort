"""Type into the window in front, or press one key. Sunny does this only when asked.

Typing uses macOS Accessibility to find the field, then sends the characters.
It does not scroll or keep watching the screen.
"""

from __future__ import annotations

import ctypes
import re
import sys
import time
from typing import List, Optional, Sequence, Tuple

from dropsort.agent.rules_nlu import AgentIntent
from dropsort.agent.screen_click import (
    Control,
    _attr,
    _attr_bool,
    _attr_point,
    _attr_size,
    _attr_text,
    _appserv,
    _cf,
    _cf_string,
    _enable_web_accessibility,
    _pick_window,
    accessibility_trusted,
    match_control,
    normalize_label,
)

PERMISSION_REPLY = (
    "I need Accessibility to type in other apps. "
    "Turn on DropSort in System Settings → Privacy & Security → Accessibility, then quit DropSort and open it again."
)

_TEXT_ROLES = {"AXTextField", "AXTextArea", "AXComboBox", "AXSearchField"}
_KEYS = {
    "enter": ("return", 36),
    "return": ("return", 36),
    "tab": ("tab", 48),
    "escape": ("escape", 53),
    "esc": ("escape", 53),
    "delete": ("delete", 51),
    "backspace": ("delete", 51),
}
_MAX_CHARS = 400
_MAX_NODES = 8000
_MAX_DEPTH = 64
_CHILD_ATTRS = ("AXChildren", "AXVisibleChildren", "AXContents")

_KEY = re.compile(
    r"^(?:please\s+)?(?:press|hit|tap)\s+(?:the\s+)?"
    r"(?P<key>enter|return|tab|escape|esc|delete|backspace)(?:\s+key)?$"
)
_BARE_ENTER = re.compile(r"^(?:please\s+)?(?:enter|return)$")
_FIELD = re.compile(
    r"^(?P<text>.+?)\s+(?:into|in)\s+(?:the\s+)?(?P<field>.+?)(?:\s+(?:field|box|bar))?$",
    re.I,
)
_FIELD_FIRST = re.compile(
    r"^(?:into|in)\s+(?:the\s+)?(?P<field>.+?\s+(?:field|box|bar)|search|chat|prompt|message|input)\s+(?P<text>\S.+)$",
    re.I,
)


def parse_key(cmd: str) -> Optional[AgentIntent]:
    text = (cmd or "").strip()
    if _BARE_ENTER.match(text):
        return AgentIntent("press_key", args={"key": "return"})
    match = _KEY.match(text)
    if not match:
        return None
    name, _code = _KEYS[match.group("key")]
    return AgentIntent("press_key", args={"key": name})


def parse_type(cmd: str, raw: str = "") -> Optional[AgentIntent]:
    corrected = parse_type_correction(cmd, raw=raw, recent=False)
    if corrected is not None:
        return corrected
    if not re.match(r"^(?:please\s+)?type\b", (cmd or "").strip()):
        return None
    payload = _payload(cmd, raw)
    if not payload:
        return AgentIntent("type_screen", args={"text": "", "field": ""})
    text, field = _split_field(payload)
    return AgentIntent("type_screen", args={"text": text, "field": field})


def parse_type_correction(cmd: str, raw: str = "", recent: bool = True) -> Optional[AgentIntent]:
    """A correction of the text just typed. 'change it to' waits until a type just happened."""
    source = (raw or cmd or "").strip()
    source = re.sub(r"^(?:please\s+)?", "", source, flags=re.I).strip()
    patterns = [
        r"^(?:no[,.]?\s+)?only\s+type\s+(?P<body>.+)$",
        r"^no[,.]?\s+type\s+(?P<body>.+)$",
        r"^correct\s+(?:it|that|this)\s+to\s+(?P<body>.+)$",
        r"^replace\s+(?:it|that|this)\s+with\s+(?P<body>.+)$",
        r"^(?:i\s+meant|i\s+mean)\s+type\s+(?P<body>.+)$",
    ]
    if recent:
        patterns.extend(
            [
                r"^change\s+(?:it|that|this)\s+to\s+(?P<body>.+)$",
                r"^(?:i\s+meant|i\s+mean)\s+(?P<body>.+)$",
                r"^.*\bonly\s+type\s+(?P<body>.+)$",
                r"^type\s+(?P<body>.+)$",
            ]
        )
    for pattern in patterns:
        match = re.match(pattern, source, flags=re.I)
        if not match:
            continue
        body = match.group("body").strip(" .")
        if not body or body.lower() in {"it", "that", "this"}:
            return None
        text, field = _split_field(body)
        return AgentIntent("type_screen", args={"text": text, "field": field, "replace": True})
    return None


def parse_send_click(cmd: str) -> Optional[AgentIntent]:
    """'click enter' and 'click chat enter' mean press Return, not a control named enter."""
    text = " ".join((cmd or "").lower().split())
    text = re.sub(r"^(?:please\s+)?", "", text)
    if re.match(
        r"^(?:(?:click|press|tap|hit)\s+)?(?:on\s+)?(?:the\s+)?(?:chat\s+)?(?:enter|return|send)(?:\s+button)?$",
        text,
    ):
        return AgentIntent("press_key", args={"key": "return"})
    if re.match(r"^(?:chat\s+)?(?:click|press|tap|hit)\s+(?:the\s+)?(?:chat\s+)?(?:enter|return|send)(?:\s+button)?$", text):
        return AgentIntent("press_key", args={"key": "return"})
    return None


def key_needs_confirm(intent: AgentIntent) -> bool:
    return intent.action == "press_key" and str((intent.args or {}).get("key") or "") in {"return", "delete"}


def _fieldish(name: str) -> bool:
    words = [word for word in re.split(r"\s+", (name or "").lower()) if word and word != "the"]
    if not words or len(words) > 4:
        return False
    markers = {"field", "box", "bar", "search", "chat", "prompt", "input", "message"}
    return any(word in markers for word in words)


def type_into_front(text: str, field: str = "", before=None, replace: bool = False) -> Tuple[bool, str]:
    """Focus the field and type ``text``. Returns ok and a short reason when it fails."""
    if sys.platform != "darwin":
        return False, "Typing on screen works on this Mac."
    if not accessibility_trusted():
        accessibility_trusted(prompt=True)
        if not accessibility_trusted():
            return False, PERMISSION_REPLY
    from dropsort.agent.screen_look import front_window

    window = front_window()
    if window is None:
        return False, "I couldn't find a window in front to type in."
    chosen, fields = _choose_field(window.pid, window.title, field)
    try:
        if chosen is None:
            if field:
                names = _field_names(fields)
                extra = (" I can see " + ", ".join(names) + ".") if names else ""
                return False, f"I couldn't find the {field} field in {window.app}.{extra}"
            return False, f"Click a text field in {window.app} first, or tell me which field."
        if _secure(chosen):
            return False, "That field is a password field. I won't type into it."
        if callable(before):
            try:
                before(chosen)
            except Exception:
                pass
        _activate_pid(window.pid)
        if not _focus(chosen):
            return False, f"I found {chosen.name or 'the field'} in {window.app}, and I couldn't put the cursor there."
        time.sleep(0.18)
        before_value = _value(chosen.handle)
        label = chosen.name or field or "the field"
        search = _search_field(chosen, field)
        if search and _same_text(before_value, text):
            return True, f"{label} already says {text}."
        replacing = replace or (search and _has_other_text(before_value, text))
        if replacing:
            _select_all(window.pid)
        sent = _send_text(text, window.pid)
        if not sent and not replacing:
            return False, "The typing didn't go through."
        after = _wait_for_text(chosen.handle, text, before_value, exact=replacing) if sent else before_value
        if not _typed(text, before_value, after, exact=replacing):
            # Chrome can select the field and still ignore Unicode key events.
            _insert_text(chosen.handle, text, before_value, replace=replacing)
            after = _wait_for_text(chosen.handle, text, before_value, exact=replacing)
        if not _typed(text, before_value, after, exact=replacing):
            if replacing:
                return False, f"{label} still has the old text, and I couldn't replace it."
            return False, f"I selected the field in {window.app}, and the text didn't go in."
        if replace:
            return True, f"Replaced it with {text} in {label}."
        if replacing:
            return True, f"{label} already had {_short(before_value)}. I replaced it with {text}."
        return True, f"Typed in {label} in {window.app}."
    finally:
        _release(fields)


def press_front_key(key: str, field: str = "", expect: str = "") -> Tuple[bool, str]:
    if sys.platform != "darwin":
        return False, "Pressing a key works on this Mac."
    if not accessibility_trusted():
        accessibility_trusted(prompt=True)
        if not accessibility_trusted():
            return False, PERMISSION_REPLY
    from dropsort.agent.screen_look import front_window

    window = front_window()
    if window is None:
        return False, "I couldn't find a window in front."
    code = next((item[1] for item in _KEYS.values() if item[0] == key), None)
    if code is None:
        return False, "That key press didn't go through."
    # The reply card can take focus. Put the key back in the app that was typed into.
    _activate_pid(window.pid)
    chosen = None
    fields: List[Control] = []
    if key == "return" and (field or expect):
        chosen, fields = _choose_field(window.pid, window.title, field)
        if chosen is not None:
            _focus(chosen)
            time.sleep(0.12)
    try:
        if not _send_key(code, window.pid):
            return False, "That key press didn't go through."
        if key == "return" and expect and chosen is not None and not _search_field(chosen, field):
            time.sleep(0.25)
            left = _value(chosen.handle) or ""
            if expect.lower() in left.lower():
                if _click_send(window.pid, window.title):
                    time.sleep(0.25)
                    left = _value(chosen.handle) or ""
                if expect.lower() in left.lower():
                    return False, f"I pressed Return in {window.app}, and the text is still in the field."
                return True, f"Sent it in {window.app}."
        spoken = {"return": "Return", "tab": "Tab", "escape": "Escape", "delete": "Delete"}.get(key, key)
        return True, f"Pressed {spoken} in {window.app}."
    finally:
        _release(fields)


def _click_send(pid: int, title: str) -> bool:
    """Click Send when Return left the chat text sitting in the field."""
    from dropsort.agent.screen_click import list_controls, match_control, press_control, release_controls

    controls = list_controls(pid, title)
    try:
        for name in ("Send", "Send message", "Submit"):
            chosen = match_control(controls, name)
            if chosen is not None and press_control(chosen):
                return True
        return False
    finally:
        release_controls(controls)


def field_center(control: Control) -> Optional[Tuple[float, float]]:
    if control.width < 2 or control.height < 2:
        return None
    return (control.x + control.width / 2.0, control.y + control.height / 2.0)


def _payload(cmd: str, raw: str) -> str:
    source = (raw or "").strip()
    match = re.search(r"(?is)\btype\s+(.+)$", source)
    text = match.group(1).strip() if match else ""
    if not text:
        match = re.match(r"^(?:please\s+)?type\s+(.+)$", (cmd or "").strip())
        text = match.group(1).strip() if match else ""
    if len(text) >= 2 and text[0] == text[-1] and text[0] in {'"', "'", "“", "”"}:
        text = text[1:-1].strip()
    return text.strip(" .")


def _split_field(payload: str) -> Tuple[str, str]:
    first = _FIELD_FIRST.match(payload)
    if first:
        field = " ".join(first.group("field").split())
        text = first.group("text").strip(" .")
        field = re.sub(r"\s+(?:field|box|bar)$", "", field, flags=re.I).strip()
        if text and _fieldish(field):
            return text, field
    match = _FIELD.match(payload)
    if not match:
        return payload, ""
    field = " ".join(match.group("field").split())
    text = match.group("text").strip()
    words = field.split()
    if not text or not words or len(words) > 3 or words[0][:1].isdigit():
        return payload, ""
    # "in the search field" and "into Search" name a field. A bare "in" needs a short name.
    # "type UFC in YouTube search" names the field. A bare "in" still needs a short name.
    if len(words) > 3:
        return payload, ""
    return text, field


_FIELD_ALIASES = {
    "chat": ("chat", "prompt", "message", "ask anything"),
    "prompt": ("prompt", "chat", "message"),
    "message": ("message", "chat", "prompt"),
}


def _alias_field(fields: Sequence[Control], field: str) -> Optional[Control]:
    want = normalize_label(field)
    aliases = _FIELD_ALIASES.get(want) or _FIELD_ALIASES.get(want.split()[-1] if want else "")
    if not aliases:
        return None
    for alias in aliases:
        chosen = match_control(fields, alias)
        if chosen is not None:
            return chosen
    return None


def _choose_field(pid: int, title: str, field: str) -> Tuple[Optional[Control], List[Control]]:
    fields = _list_fields(pid, title)
    if field:
        chosen = match_control(fields, field)
        if chosen is None and " " in field:
            chosen = match_control(fields, field.split()[-1])
        if chosen is None:
            chosen = _alias_field(fields, field)
        return chosen, fields
    focused = _focused_field(pid)
    if focused is not None:
        fields.append(focused)
        return focused, fields
    usable = [item for item in fields if item.enabled and not _secure(item)]
    if len(usable) == 1:
        return usable[0], fields
    return None, fields


def _list_fields(pid: int, window_title: str) -> List[Control]:
    if sys.platform != "darwin" or pid <= 0 or not accessibility_trusted():
        return []
    api = _appserv()
    app = api.AXUIElementCreateApplication(int(pid))
    if not app:
        return []
    found: List[Control] = []
    window = 0
    seen: dict = {}
    try:
        _enable_web_accessibility(api, app)
        window = _pick_window(api, app, window_title)
        _walk_fields(api, window or app, found, 0, [_MAX_NODES], seen)
        return found
    finally:
        for held in seen:
            _cf().CFRelease(held)
        if window:
            _cf().CFRelease(window)
        _cf().CFRelease(app)


def _walk_fields(api, element: int, found: List[Control], depth: int, budget: List[int], seen: dict) -> None:
    if not element or depth > _MAX_DEPTH or budget[0] <= 0 or element in seen:
        return
    _cf().CFRetain(element)
    seen[element] = True
    budget[0] -= 1
    role = _attr_text(api, element, "AXRole")
    subrole = _attr_text(api, element, "AXSubrole")
    if role in _TEXT_ROLES or subrole == "AXSecureTextField":
        name = (
            _attr_text(api, element, "AXTitle")
            or _attr_text(api, element, "AXDescription")
            or _attr_text(api, element, "AXPlaceholderValue")
        )
        point = _attr_point(api, element)
        size = _attr_size(api, element)
        _cf().CFRetain(element)
        found.append(
            Control(
                name=name or "text field",
                role=role or subrole,
                x=float(point.x) if point else 0.0,
                y=float(point.y) if point else 0.0,
                width=float(size.width) if size else 0.0,
                height=float(size.height) if size else 0.0,
                enabled=_attr_bool(api, element, "AXEnabled", True),
                pressable=False,
                handle=int(element),
                hint=subrole,
            )
        )
    children = 0
    for attr in _CHILD_ATTRS:
        children = _attr(api, element, attr)
        if children and int(_cf().CFArrayGetCount(children)) > 0:
            break
        if children:
            _cf().CFRelease(children)
            children = 0
    if not children:
        return
    try:
        for i in range(int(_cf().CFArrayGetCount(children))):
            child = int(_cf().CFArrayGetValueAtIndex(children, i) or 0)
            if child:
                _walk_fields(api, child, found, depth + 1, budget, seen)
    finally:
        _cf().CFRelease(children)


def _focused_field(pid: int) -> Optional[Control]:
    api = _appserv()
    app = api.AXUIElementCreateApplication(int(pid))
    if not app:
        return None
    focused = 0
    try:
        focused = _attr(api, app, "AXFocusedUIElement")
        if not focused:
            return None
        role = _attr_text(api, focused, "AXRole")
        subrole = _attr_text(api, focused, "AXSubrole")
        if role not in _TEXT_ROLES and subrole != "AXSecureTextField":
            return None
        name = (
            _attr_text(api, focused, "AXTitle")
            or _attr_text(api, focused, "AXDescription")
            or _attr_text(api, focused, "AXPlaceholderValue")
            or "text field"
        )
        point = _attr_point(api, focused)
        size = _attr_size(api, focused)
        _cf().CFRetain(focused)
        return Control(
            name=name,
            role=role or subrole,
            x=float(point.x) if point else 0.0,
            y=float(point.y) if point else 0.0,
            width=float(size.width) if size else 0.0,
            height=float(size.height) if size else 0.0,
            enabled=_attr_bool(api, focused, "AXEnabled", True),
            handle=int(focused),
            hint=subrole,
        )
    finally:
        if focused:
            _cf().CFRelease(focused)
        _cf().CFRelease(app)


def _secure(control: Control) -> bool:
    return control.role == "AXSecureTextField" or control.hint == "AXSecureTextField"


def _focus(control: Control) -> bool:
    if not control.handle:
        return False
    key = _cf_string("AXFocused")
    if not key:
        return False
    try:
        yes = ctypes.c_void_p.in_dll(_cf(), "kCFBooleanTrue")
        focused = _appserv().AXUIElementSetAttributeValue(int(control.handle), key, yes) == 0
    finally:
        _cf().CFRelease(key)
    if focused:
        return True
    spot = field_center(control)
    if spot is None:
        return False
    from dropsort.agent.screen_click import _click_point

    return _click_point(spot[0], spot[1])


def _value(handle: int) -> Optional[str]:
    if not handle:
        return None
    text = _attr_text(_appserv(), int(handle), "AXValue")
    return text


def _field_names(fields: Sequence[Control], limit: int = 4) -> List[str]:
    names: List[str] = []
    for control in fields:
        name = " ".join((control.name or "").split())
        if name and name != "text field" and name not in names and not _secure(control):
            names.append(name)
        if len(names) >= limit:
            break
    return names


def _release(fields: Sequence[Control]) -> None:
    for control in fields:
        if control.handle:
            _cf().CFRelease(control.handle)
            control.handle = 0


def _placeholder(value: Optional[str]) -> bool:
    return (value or "").strip().lower() in {"", "search", "search youtube", "search google", "search or type a url"}


def _same_text(value: Optional[str], text: str) -> bool:
    return bool(text) and (value or "").strip().lower() == text.strip().lower()


def _has_other_text(value: Optional[str], text: str) -> bool:
    return not _placeholder(value) and not _same_text(value, text)


def _search_field(control: Control, field: str) -> bool:
    blob = " ".join(
        part for part in (control.role, control.name, control.hint, field) if part
    ).lower()
    return control.role == "AXSearchField" or "search" in blob


def _short(value: Optional[str], limit: int = 40) -> str:
    text = " ".join((value or "").split())
    if len(text) > limit:
        return text[: limit - 1] + "…"
    return text


def _landed(text: str, before: Optional[str], after: Optional[str]) -> bool:
    if not text or after is None:
        return False
    return text.lower() in after.lower()


def _typed(text: str, before: Optional[str], after: Optional[str], exact: bool = False) -> bool:
    if exact:
        return _same_text(after, text)
    return _landed(text, before, after)


def _wait_for_text(handle: int, text: str, before: Optional[str], exact: bool = False) -> Optional[str]:
    after = _value(handle)
    for _ in range(6):
        if _typed(text, before, after, exact=exact):
            return after
        time.sleep(0.08)
        after = _value(handle)
    return after


def _insert_text(handle: int, text: str, before: Optional[str], replace: bool = False) -> bool:
    """Put the text in through Accessibility when key events do not land."""
    if not handle or not text:
        return False
    current = before or ""
    value = text if replace or _placeholder(current) or _same_text(current, text) else current + text
    for name in ("AXSelectedText", "AXValue", "AXValueAttribute", "AXText"):
        chosen = text if name == "AXSelectedText" else value
        if _set_text(handle, name, chosen):
            time.sleep(0.05)
            after = _value(handle)
            if replace and _same_text(after, text):
                return True
            if not replace and after and text.lower() in after.lower():
                return True
    return False


def _set_text(handle: int, name: str, text: str) -> bool:
    key = _cf_string(name)
    value = _cf_string(text)
    if not key or not value:
        if key:
            _cf().CFRelease(key)
        if value:
            _cf().CFRelease(value)
        return False
    try:
        return _appserv().AXUIElementSetAttributeValue(int(handle), key, value) == 0
    finally:
        _cf().CFRelease(key)
        _cf().CFRelease(value)


def _activate_pid(pid: int) -> None:
    """Bring the target app forward so its field keeps the keyboard."""
    if sys.platform != "darwin" or pid <= 0:
        return
    try:
        ctypes.cdll.LoadLibrary("/System/Library/Frameworks/AppKit.framework/AppKit")
        lib = ctypes.cdll.LoadLibrary("/usr/lib/libobjc.A.dylib")
        lib.objc_getClass.restype = ctypes.c_void_p
        lib.objc_getClass.argtypes = [ctypes.c_char_p]
        lib.sel_registerName.restype = ctypes.c_void_p
        lib.sel_registerName.argtypes = [ctypes.c_char_p]
        msg = ctypes.CFUNCTYPE(ctypes.c_void_p, ctypes.c_void_p, ctypes.c_void_p, ctypes.c_int)(
            ctypes.cast(lib.objc_msgSend, ctypes.c_void_p).value
        )
        app = msg(
            lib.objc_getClass(b"NSRunningApplication"),
            lib.sel_registerName(b"runningApplicationWithProcessIdentifier:"),
            int(pid),
        )
        if not app:
            return
        activate = ctypes.CFUNCTYPE(ctypes.c_bool, ctypes.c_void_p, ctypes.c_void_p, ctypes.c_uint64)(
            ctypes.cast(lib.objc_msgSend, ctypes.c_void_p).value
        )
        # NSApplicationActivateIgnoringOtherApps
        activate(app, lib.sel_registerName(b"activateWithOptions:"), 2)
        time.sleep(0.12)
    except Exception:
        return


# US key positions. Chrome accepts these real key codes more reliably than a Unicode payload.
_KEYCODES = {
    "a": 0, "s": 1, "d": 2, "f": 3, "h": 4, "g": 5, "z": 6, "x": 7, "c": 8, "v": 9,
    "b": 11, "q": 12, "w": 13, "e": 14, "r": 15, "y": 16, "t": 17, "1": 18, "2": 19,
    "3": 20, "4": 21, "6": 22, "5": 23, "=": 24, "9": 25, "7": 26, "-": 27, "8": 28,
    "0": 29, "]": 30, "o": 31, "u": 32, "[": 33, "i": 34, "p": 35, "l": 37, "j": 38,
    "'": 39, "k": 40, ";": 41, "\\": 42, ",": 43, "/": 44, "n": 45, "m": 46, ".": 47,
    " ": 49,
}
_SHIFT = {
    "A": "a", "B": "b", "C": "c", "D": "d", "E": "e", "F": "f", "G": "g", "H": "h",
    "I": "i", "J": "j", "K": "k", "L": "l", "M": "m", "N": "n", "O": "o", "P": "p",
    "Q": "q", "R": "r", "S": "s", "T": "t", "U": "u", "V": "v", "W": "w", "X": "x",
    "Y": "y", "Z": "z", "!": "1", "@": "2", "#": "3", "$": "4", "%": "5", "^": "6",
    "&": "7", "*": "8", "(": "9", ")": "0", "_": "-", "+": "=", "{": "[", "}": "]",
    ":": ";", '"': "'", "<": ",", ">": ".", "?": "/",
}


def key_stroke(char: str) -> Optional[Tuple[int, bool]]:
    """Virtual key and whether Shift is needed for one character."""
    if char in _KEYCODES:
        return _KEYCODES[char], False
    base = _SHIFT.get(char)
    if base is None:
        return None
    return _KEYCODES[base], True


def _select_all(pid: int) -> bool:
    """Select the current field so the next characters replace what is already there."""
    cg = _keyboard()
    if not _send_raw_key(cg, 55, True, pid, shift=False, command=True):
        return False
    if not _send_raw_key(cg, 0, True, pid, shift=False, command=True):
        return False
    if not _send_raw_key(cg, 0, False, pid, shift=False, command=True):
        return False
    if not _send_raw_key(cg, 55, False, pid, shift=False, command=False):
        return False
    time.sleep(0.06)
    return True


def _send_text(text: str, pid: int = 0) -> bool:
    if not text or len(text) > _MAX_CHARS:
        return False
    cg = _keyboard()
    for char in text:
        stroke = key_stroke(char)
        sent = _send_keycode(cg, stroke[0], stroke[1], pid) if stroke else _send_unicode(cg, char, pid)
        if not sent:
            return False
        time.sleep(0.02)
    return True


def _send_keycode(cg, code: int, shift: bool, pid: int) -> bool:
    if shift and not _send_raw_key(cg, 56, True, pid, shift=True):
        return False
    if not _send_raw_key(cg, code, True, pid, shift=shift):
        return False
    if not _send_raw_key(cg, code, False, pid, shift=shift):
        return False
    if shift and not _send_raw_key(cg, 56, False, pid, shift=False):
        return False
    return True


def _send_raw_key(cg, code: int, down: bool, pid: int, shift: bool, command: bool = False, control: bool = False) -> bool:
    event = cg.CGEventCreateKeyboardEvent(None, int(code), bool(down))
    if not event:
        return False
    try:
        flags = 0
        if shift:
            flags |= 0x00020000
        if command:
            flags |= 0x00100000
        if control:
            flags |= 0x00040000
        if flags:
            cg.CGEventSetFlags(event, flags)
        _post_key(cg, event, pid)
    finally:
        _cf().CFRelease(event)
    return True


def _send_unicode(cg, char: str, pid: int = 0) -> bool:
    encoded = char.encode("utf-16-le")
    units = (ctypes.c_uint16 * (len(encoded) // 2)).from_buffer_copy(encoded)
    for down in (True, False):
        event = cg.CGEventCreateKeyboardEvent(None, 0, down)
        if not event:
            return False
        try:
            cg.CGEventKeyboardSetUnicodeString(event, len(units), units)
            _post_key(cg, event, pid)
        finally:
            _cf().CFRelease(event)
    return True


def _send_key(code: int, pid: int = 0) -> bool:
    cg = _keyboard()
    for down in (True, False):
        if not _send_raw_key(cg, int(code), down, pid, False):
            return False
    return True


def _post_key(cg, event: int, pid: int) -> None:
    if pid > 0 and hasattr(cg, "CGEventPostToPid"):
        cg.CGEventPostToPid(int(pid), event)
        return
    cg.CGEventPost(0, event)


_kb_lib = None


def _keyboard():
    global _kb_lib
    if _kb_lib is None:
        lib = ctypes.cdll.LoadLibrary("/System/Library/Frameworks/CoreGraphics.framework/CoreGraphics")
        lib.CGEventCreateKeyboardEvent.restype = ctypes.c_void_p
        lib.CGEventCreateKeyboardEvent.argtypes = [ctypes.c_void_p, ctypes.c_uint16, ctypes.c_bool]
        lib.CGEventKeyboardSetUnicodeString.argtypes = [ctypes.c_void_p, ctypes.c_ulong, ctypes.POINTER(ctypes.c_uint16)]
        lib.CGEventSetFlags.argtypes = [ctypes.c_void_p, ctypes.c_uint64]
        lib.CGEventPost.argtypes = [ctypes.c_uint32, ctypes.c_void_p]
        lib.CGEventPostToPid.argtypes = [ctypes.c_int, ctypes.c_void_p]
        _kb_lib = lib
    return _kb_lib
