"""The next Mac, file, Mail, and reading actions, parsed before older phrases steal them."""

from __future__ import annotations

import os
import re
import secrets
import shutil
import string
import subprocess
import sys
import urllib.request
from datetime import datetime, timedelta
from pathlib import Path
from typing import Any, Optional, Tuple

from dropsort.agent.rules_nlu import AgentIntent, restore_case
from dropsort.agent.tools import ToolResult, ToolSpec

TOOL_SPECS_AHEAD = {
    "window_close": ToolSpec("window_close", "Close the window in front. Always confirm first."),
    "clipboard_clear": ToolSpec("clipboard_clear", "Clear the clipboard."),
    "screenshot_ahead": ToolSpec(
        "screenshot_ahead",
        "Save a screenshot of the whole screen, or let the user drag a selection.",
        {"mode": {"type": "string", "description": "screen or selection"}},
        ("mode",),
    ),
    "window_display": ToolSpec("window_display", "Move the window in front to the other display."),
    "eject_disk": ToolSpec("eject_disk", "Eject an external disk."),
    "keyboard_light": ToolSpec(
        "keyboard_light",
        "Turn the keyboard brightness up or down.",
        {"value": {"type": "string", "description": "up or down"}},
        ("value",),
    ),
    "folder_make": ToolSpec(
        "folder_make",
        "Create a folder.",
        {"name": {"type": "string"}},
        ("name",),
    ),
    "file_copy": ToolSpec(
        "file_copy",
        "Make a copy of a file, or copy it to Downloads.",
        {"query": {"type": "string"}, "dest": {"type": "string", "description": "beside or downloads"}},
        ("dest",),
    ),
    "downloads_today": ToolSpec("downloads_today", "Say what was downloaded today."),
    "open_site": ToolSpec(
        "open_site",
        "Open a website.",
        {"url": {"type": "string"}},
        ("url",),
    ),
    "browser_ahead": ToolSpec(
        "browser_ahead",
        "Open a new browser window, or turn reader mode on.",
        {"action": {"type": "string", "description": "new_window or reader"}},
        ("action",),
    ),
    "mail_ahead": ToolSpec(
        "mail_ahead",
        "Say unread mail, mark the email in front as read, or archive it. Archive asks first.",
        {"action": {"type": "string", "description": "unread, read, or archive"}},
        ("action",),
    ),
    "messages_unread": ToolSpec("messages_unread", "Say how many Messages are unread."),
    "meeting_cancel": ToolSpec(
        "meeting_cancel",
        "Cancel a meeting. Always confirm first.",
        {"when": {"type": "string"}},
        ("when",),
    ),
    "article_quiz": ToolSpec("article_quiz", "Ask one question about the article just read."),
    "quiz_answer": ToolSpec("quiz_answer", "Show the answer to the last quiz question."),
    "article_code_save": ToolSpec("article_code_save", "Save the code from the article just read."),
    "error_explain": ToolSpec(
        "error_explain",
        "Explain or debug the error in front.",
        {"mode": {"type": "string", "description": "explain or debug"}},
        ("mode",),
    ),
    "currency_convert": ToolSpec(
        "currency_convert",
        "Convert an amount from one currency to another.",
        {"amount": {"type": "string"}, "source": {"type": "string"}, "target": {"type": "string"}},
        ("amount", "source", "target"),
    ),
    "time_until": ToolSpec(
        "time_until",
        "Say how long until a time.",
        {"when": {"type": "string"}},
        ("when",),
    ),
    "password_make": ToolSpec("password_make", "Generate a password."),
}

_DOMAIN = re.compile(
    r"^(?:https?://)?(?:www\.)?[a-z0-9-]+(?:\.[a-z0-9-]+)+(?:/[^\s]*)?$",
    re.I,
)
_CURRENCIES = {
    "usd": "USD", "dollar": "USD", "dollars": "USD",
    "inr": "INR", "rupee": "INR", "rupees": "INR",
    "eur": "EUR", "euro": "EUR", "euros": "EUR",
    "gbp": "GBP", "pound": "GBP", "pounds": "GBP",
    "jpy": "JPY", "yen": "JPY",
    "aud": "AUD", "cad": "CAD", "sgd": "SGD", "aed": "AED",
}


def parse_ahead(cmd: str, raw: str = "") -> Optional[AgentIntent]:
    text = " ".join((cmd or "").strip().split())
    if not text:
        return None

    if re.match(r"^(?:please\s+)?close\s+(?:this|the|that)\s+window$", text):
        return AgentIntent("window_close")
    if re.match(r"^(?:please\s+)?(?:clear|empty)\s+(?:the\s+)?clipboard$", text):
        return AgentIntent("clipboard_clear")

    volume = re.match(r"^(?:please\s+)?(?:set\s+)?(?:the\s+)?volume\s+(?:to\s+)?(?P<n>\d{1,3})$", text)
    if volume:
        return AgentIntent("system_thing", args={"action": "volume", "value": "set", "level": int(volume.group("n"))})
    bright = re.match(
        r"^(?:please\s+)?(?:set\s+)?(?:the\s+)?brightness\s+(?:to\s+)?(?P<n>\d{1,3})$"
        r"|^(?:please\s+)?set\s+(?:the\s+)?brightness\s+to\s+(?P<n2>\d{1,3})$",
        text,
    )
    if bright:
        level = int(bright.group("n") or bright.group("n2"))
        return AgentIntent("system_thing", args={"action": "brightness", "value": "set", "level": level})

    if re.match(
        r"^(?:please\s+)?(?:take\s+)?(?:a\s+)?screenshot\s+(?:of\s+)?(?:a\s+|the\s+)?(?:selection|area|region)$"
        r"|^(?:please\s+)?screenshot\s+a\s+selection$",
        text,
    ):
        return AgentIntent("screenshot_ahead", args={"mode": "selection"})
    if re.match(
        r"^(?:please\s+)?(?:take\s+)?(?:a\s+)?screenshot\s+(?:of\s+)?(?:the\s+)?(?:whole\s+|entire\s+)?screen$"
        r"|^(?:please\s+)?capture\s+(?:the\s+)?(?:whole\s+)?screen$",
        text,
    ):
        return AgentIntent("screenshot_ahead", args={"mode": "screen"})

    if re.match(
        r"^(?:please\s+)?move\s+(?:this|the)\s+window\s+to\s+(?:the\s+)?(?:other|second|next)\s+(?:display|screen|monitor)$",
        text,
    ):
        return AgentIntent("window_display")
    if re.match(r"^(?:please\s+)?eject\s+(?:the\s+)?(?:disk|usb|drive|volume)$|^eject$", text):
        return AgentIntent("eject_disk")
    if re.match(r"^(?:please\s+)?(?:keyboard brightness up|brighter keyboard|turn up the keyboard(?: brightness| light)?)$", text):
        return AgentIntent("keyboard_light", args={"value": "up"})
    if re.match(r"^(?:please\s+)?(?:keyboard brightness down|dimmer keyboard|turn down the keyboard(?: brightness| light)?)$", text):
        return AgentIntent("keyboard_light", args={"value": "down"})

    folder = re.match(
        r"^(?:please\s+)?(?:create|make|add)\s+(?:a\s+|an\s+)?(?:new\s+)?folder\s+(?:called|named)\s+(?P<name>.+)$"
        r"|^(?:please\s+)?new folder\s+(?P<name2>.+)$",
        text,
    )
    if folder:
        name = (folder.group("name") or folder.group("name2") or "").strip()
        if raw:
            name = restore_case(raw, name) or name
        if name:
            return AgentIntent("folder_make", args={"name": name})

    if re.match(r"^(?:please\s+)?(?:make a copy of|duplicate|copy)\s+(?:this|the|that)\s+file$", text):
        return AgentIntent("file_copy", args={"query": "", "dest": "beside"})
    copied = re.match(r"^(?:please\s+)?copy\s+(?:this|the|that)\s+file\s+to\s+(?:the\s+)?downloads$", text)
    if copied:
        return AgentIntent("file_copy", args={"query": "", "dest": "downloads"})
    if re.match(
        r"^(?:what(?: did i| have i)? download(?:ed)? today|what did i download today|files downloaded today|downloads today)$",
        text,
    ):
        return AgentIntent("downloads_today")

    site = re.match(r"^(?:please\s+)?(?:go to|visit|open)\s+(?P<url>(?:https?://)?(?:www\.)?[a-z0-9.-]+\.[a-z]{2,}(?:/\S*)?)$", text)
    if site and _DOMAIN.match(site.group("url")):
        return AgentIntent("open_site", args={"url": site.group("url")})

    if re.match(r"^(?:please\s+)?(?:open\s+)?(?:a\s+)?new window(?:\s+in\s+(?:chrome|safari|brave|the browser))?$", text):
        return AgentIntent("browser_ahead", args={"action": "new_window"})
    if re.match(r"^(?:please\s+)?(?:reader mode|reader view|turn on reader(?: mode| view)?)$", text):
        return AgentIntent("browser_ahead", args={"action": "reader"})

    if re.match(r"^(?:unread (?:emails?|mail)|any unread (?:emails?|mail)|how many unread (?:emails?|mail))$", text):
        return AgentIntent("mail_ahead", args={"action": "unread"})
    if re.match(r"^(?:please\s+)?mark\s+(?:this|the)\s+(?:email|mail|message)\s+as\s+read$", text):
        return AgentIntent("mail_ahead", args={"action": "read"})
    if re.match(r"^(?:please\s+)?archive\s+(?:this|the)\s+(?:email|mail)$", text):
        return AgentIntent("mail_ahead", args={"action": "archive"})
    if re.match(r"^(?:unread messages|any unread messages|check messages|check my messages)$", text):
        return AgentIntent("messages_unread")

    meeting = re.match(
        r"^(?:please\s+)?(?:cancel|delete|remove)\s+(?:my\s+|the\s+)?(?P<when>\d{1,2}(?::\d{2})?\s*(?:am|pm)?)\s+meeting$"
        r"|^(?:please\s+)?(?:cancel|delete|remove)\s+(?:my\s+|the\s+)?meeting\s+(?:at\s+)?(?P<when2>\d{1,2}(?::\d{2})?\s*(?:am|pm)?)$",
        text,
    )
    if meeting:
        when = (meeting.group("when") or meeting.group("when2") or "").strip()
        return AgentIntent("meeting_cancel", args={"when": when})

    if re.match(r"^(?:please\s+)?(?:quiz me(?: on this article)?|make flashcards from this article|flashcards from this article)$", text):
        return AgentIntent("article_quiz")
    if re.match(r"^(?:show(?: me)? the answer|what(?: is| s) the answer|the answer)$", text):
        return AgentIntent("quiz_answer")
    if re.match(
        r"^(?:please\s+)?(?:save|copy)\s+(?:the\s+)?code(?:\s+from\s+(?:this|the)\s+article)?(?:\s+to\s+a\s+file)?$"
        r"|^(?:please\s+)?save this code to a file$",
        text,
    ):
        return AgentIntent("article_code_save")
    if re.match(r"^(?:what does this error mean|what is this error)$", text):
        return AgentIntent("error_explain", args={"mode": "explain"})
    if re.match(r"^(?:please\s+)?(?:debug|fix)\s+this\s+error$", text):
        return AgentIntent("error_explain", args={"mode": "debug"})

    money = re.match(
        r"^(?:please\s+)?(?:convert\s+)?(?P<amount>\d+(?:\.\d+)?)\s+(?P<src>[a-z]+)\s+(?:to|in)\s+(?P<dst>[a-z]+)$",
        text,
    )
    if money and money.group("src") in _CURRENCIES and money.group("dst") in _CURRENCIES:
        return AgentIntent(
            "currency_convert",
            args={
                "amount": money.group("amount"),
                "source": _CURRENCIES[money.group("src")],
                "target": _CURRENCIES[money.group("dst")],
            },
        )

    until = re.match(r"^(?:how long until|how much time until|time until)\s+(?P<when>.+)$", text)
    if until:
        return AgentIntent("time_until", args={"when": until.group("when").strip()})
    if re.match(r"^(?:please\s+)?(?:generate|make|create)\s+(?:a\s+|me a\s+)?password$", text):
        return AgentIntent("password_make")
    return None


def ahead_needs_confirm(intent: AgentIntent) -> Optional[str]:
    if intent.action == "window_close":
        return "Close this window?"
    if intent.action == "mail_ahead" and (intent.args or {}).get("action") == "archive":
        return "Archive this email?"
    if intent.action == "meeting_cancel":
        when = str((intent.args or {}).get("when") or "that")
        return f"Cancel the {when} meeting?"
    return None


def _mac_only(verb: str) -> Optional[ToolResult]:
    if sys.platform != "darwin":
        return ToolResult(f"{verb} works on this Mac.", ok=False)
    return None


def _osa(script: str, timeout: float = 20) -> Tuple[bool, str]:
    try:
        res = subprocess.run(["osascript", "-e", script], capture_output=True, text=True, timeout=timeout)
    except Exception:
        return False, ""
    return res.returncode == 0, (res.stdout or "").strip()


def _testing(host: Any, flag: str) -> bool:
    return bool(os.environ.get("PYTEST_CURRENT_TEST")) and not getattr(host, flag, False)


def run_window_close(host: Any, intent: AgentIntent, session: Any) -> ToolResult:
    problem = _mac_only("Closing a window")
    if problem:
        return problem
    if _testing(host, "allow_window"):
        return ToolResult("Closed the window.", speak="Closed the window.")
    ok, _out = _osa('tell application "System Events" to keystroke "w" using command down')
    if not ok:
        return ToolResult("I couldn't close the window.", ok=False)
    return ToolResult("Closed the window.", speak="Closed the window.")


def run_clipboard_clear(host: Any, intent: AgentIntent, session: Any) -> ToolResult:
    if _testing(host, "allow_clipboard"):
        return ToolResult("Cleared the clipboard.", speak="Cleared the clipboard.")
    try:
        subprocess.run(["pbcopy"], input="", text=True, timeout=4, check=True)
    except Exception:
        return ToolResult("I couldn't clear the clipboard.", ok=False)
    return ToolResult("Cleared the clipboard.", speak="Cleared the clipboard.")


def run_screenshot_ahead(host: Any, intent: AgentIntent, session: Any) -> ToolResult:
    problem = _mac_only("A screenshot")
    if problem:
        return problem
    mode = str((intent.args or {}).get("mode") or "screen")
    folder = Path(str(getattr(host, "screenshot_dir", "") or (Path.home() / "Desktop")))
    stamp = datetime.now().strftime("%Y-%m-%d at %H.%M.%S")
    dest = folder / f"Sunny screenshot {stamp}.png"
    if _testing(host, "allow_screenshot"):
        return ToolResult(f"Saved a screenshot to {dest.name}.", speak="Saved a screenshot.")
    folder.mkdir(parents=True, exist_ok=True)
    cmd = ["/usr/sbin/screencapture", "-x", str(dest)]
    if mode == "selection":
        cmd = ["/usr/sbin/screencapture", "-i", str(dest)]
    try:
        res = subprocess.run(cmd, capture_output=True, text=True, timeout=60)
    except Exception:
        res = None
    if res is None or res.returncode != 0 or not dest.exists():
        reply = "The screenshot didn't save. If macOS asked for Screen Recording, allow DropSort and try again."
        return ToolResult(reply, ok=False, speak=reply)
    said = "Saved a screenshot of the screen to the Desktop." if mode == "screen" else "Saved the selected screenshot to the Desktop."
    return ToolResult(said, speak=said, suggestions=[("Open", f"open {dest.name}")])


def run_window_display(host: Any, intent: AgentIntent, session: Any) -> ToolResult:
    problem = _mac_only("Moving the window")
    if problem:
        return problem
    if _testing(host, "allow_window"):
        return ToolResult("Moved the window to the other display.", speak="Moved the window.")
    from dropsort.agent.screen_look import front_window

    window = front_window()
    if window is None:
        return ToolResult("I couldn't find a window in front.", ok=False)
    displays = _displays()
    if len(displays) < 2:
        return ToolResult("There is only one display.", ok=False, speak="There is only one display.")
    cx = window.x + window.width / 2
    cy = window.y + window.height / 2
    current = displays[0]
    for display in displays:
        x, y, w, h = display
        if x <= cx <= x + w and y <= cy <= y + h:
            current = display
            break
    target = next(display for display in displays if display != current)
    x = int(target[0] + 40)
    y = int(target[1] + 40)
    safe = (window.app or "").replace('"', "")
    ok, _out = _osa(
        'tell application "System Events"\n'
        f'  tell process "{safe}"\n'
        f"    set position of window 1 to {{{x}, {y}}}\n"
        "  end tell\n"
        "end tell"
    )
    if not ok:
        return ToolResult("The window didn't move to the other display.", ok=False)
    return ToolResult("Moved the window to the other display.", speak="Moved the window.")


def _displays() -> list:
    try:
        import ctypes

        core = ctypes.cdll.LoadLibrary("/System/Library/Frameworks/CoreGraphics.framework/CoreGraphics")
        core.CGGetActiveDisplayList.argtypes = [ctypes.c_uint32, ctypes.POINTER(ctypes.c_uint32), ctypes.POINTER(ctypes.c_uint32)]
        core.CGGetActiveDisplayList.restype = ctypes.c_int32
        count = ctypes.c_uint32()
        ids = (ctypes.c_uint32 * 8)()
        if core.CGGetActiveDisplayList(8, ids, ctypes.byref(count)) != 0:
            return []
        class CGPoint(ctypes.Structure):
            _fields_ = [("x", ctypes.c_double), ("y", ctypes.c_double)]
        class CGSize(ctypes.Structure):
            _fields_ = [("width", ctypes.c_double), ("height", ctypes.c_double)]
        class CGRect(ctypes.Structure):
            _fields_ = [("origin", CGPoint), ("size", CGSize)]
        core.CGDisplayBounds.argtypes = [ctypes.c_uint32]
        core.CGDisplayBounds.restype = CGRect
        found = []
        for i in range(count.value):
            rect = core.CGDisplayBounds(ids[i])
            found.append((rect.origin.x, rect.origin.y, rect.size.width, rect.size.height))
        return found
    except Exception:
        return []


def run_eject_disk(host: Any, intent: AgentIntent, session: Any) -> ToolResult:
    problem = _mac_only("Ejecting a disk")
    if problem:
        return problem
    if _testing(host, "allow_eject"):
        return ToolResult("Ejected the disk.", speak="Ejected the disk.")
    try:
        listed = subprocess.run(["diskutil", "list", "-plist", "external"], capture_output=True, timeout=8)
    except Exception:
        listed = None
    if listed is None or listed.returncode != 0:
        return ToolResult("I couldn't look for an external disk.", ok=False)
    try:
        mounted = subprocess.run(["df", "-Hl"], capture_output=True, text=True, timeout=8)
    except Exception:
        return ToolResult("I couldn't look for an external disk.", ok=False)
    volumes = []
    for line in (mounted.stdout or "").splitlines()[1:]:
        parts = line.split()
        if len(parts) >= 9 and parts[-1].startswith("/Volumes/"):
            volumes.append(parts[-1])
    if not volumes:
        return ToolResult("No external disk is mounted.", ok=False, speak="No external disk is mounted.")
    if len(volumes) > 1:
        names = ", ".join(Path(v).name for v in volumes[:4])
        return ToolResult(f"More than one disk is mounted: {names}. Say which one to eject.", ok=False)
    try:
        res = subprocess.run(["diskutil", "eject", volumes[0]], capture_output=True, text=True, timeout=20)
    except Exception:
        res = None
    if res is None or res.returncode != 0:
        return ToolResult(f"I couldn't eject {Path(volumes[0]).name}.", ok=False)
    said = f"Ejected {Path(volumes[0]).name}."
    return ToolResult(said, speak=said)


def run_keyboard_light(host: Any, intent: AgentIntent, session: Any) -> ToolResult:
    problem = _mac_only("Keyboard brightness")
    if problem:
        return problem
    direction = str((intent.args or {}).get("value") or "up")
    if direction == "set":
        try:
            level = max(0, min(100, int((intent.args or {}).get("level"))))
        except (TypeError, ValueError):
            return ToolResult("What keyboard brightness should I set?", ok=False)
        if _testing(host, "allow_keyboard"):
            said = f"Keyboard brightness {level}."
            return ToolResult(said, speak=said)
        if not _set_keyboard(level / 100.0):
            return ToolResult("The keyboard brightness didn't change.", ok=False)
        said = f"Keyboard brightness {level}."
        return ToolResult(said, speak=said)
    if _testing(host, "allow_keyboard"):
        said = "Keyboard brighter." if direction == "up" else "Keyboard dimmer."
        return ToolResult(said, speak=said)
    if not _nudge_keyboard(direction):
        return ToolResult("The keyboard brightness didn't change.", ok=False)
    said = "Keyboard brighter." if direction == "up" else "Keyboard dimmer."
    return ToolResult(said, speak=said)


def _nudge_keyboard(direction: str) -> bool:
    try:
        import ctypes

        ctypes.cdll.LoadLibrary("/System/Library/PrivateFrameworks/CoreBrightness.framework/CoreBrightness")
        objc = ctypes.cdll.LoadLibrary("/usr/lib/libobjc.A.dylib")
        objc.objc_getClass.restype = ctypes.c_void_p
        objc.objc_getClass.argtypes = [ctypes.c_char_p]
        objc.sel_registerName.restype = ctypes.c_void_p
        objc.sel_registerName.argtypes = [ctypes.c_char_p]
        objc.objc_msgSend.restype = ctypes.c_void_p
        objc.objc_msgSend.argtypes = [ctypes.c_void_p, ctypes.c_void_p]
        cls = objc.objc_getClass(b"KeyboardBrightnessClient")
        if not cls:
            return False
        client = objc.objc_msgSend(objc.objc_msgSend(cls, objc.sel_registerName(b"alloc")), objc.sel_registerName(b"init"))
        getter = ctypes.CFUNCTYPE(ctypes.c_float, ctypes.c_void_p, ctypes.c_void_p, ctypes.c_uint64)(("objc_msgSend", objc))
        # Keyboard id 1 is the built-in keyboard on current MacBooks.
        current = float(getter(client, objc.sel_registerName(b"brightnessForKeyboard:"), 1))
        nxt = min(1.0, current + 0.1) if direction == "up" else max(0.0, current - 0.1)
        setter = ctypes.CFUNCTYPE(ctypes.c_bool, ctypes.c_void_p, ctypes.c_void_p, ctypes.c_float, ctypes.c_uint64)(
            ("objc_msgSend", objc)
        )
        return bool(setter(client, objc.sel_registerName(b"setBrightness:forKeyboard:"), ctypes.c_float(nxt), 1))
    except Exception:
        return False


def _set_keyboard(level: float) -> bool:
    try:
        import ctypes

        ctypes.cdll.LoadLibrary("/System/Library/PrivateFrameworks/CoreBrightness.framework/CoreBrightness")
        objc = ctypes.cdll.LoadLibrary("/usr/lib/libobjc.A.dylib")
        objc.objc_getClass.restype = ctypes.c_void_p
        objc.objc_getClass.argtypes = [ctypes.c_char_p]
        objc.sel_registerName.restype = ctypes.c_void_p
        objc.sel_registerName.argtypes = [ctypes.c_char_p]
        objc.objc_msgSend.restype = ctypes.c_void_p
        objc.objc_msgSend.argtypes = [ctypes.c_void_p, ctypes.c_void_p]
        cls = objc.objc_getClass(b"KeyboardBrightnessClient")
        if not cls:
            return False
        client = objc.objc_msgSend(objc.objc_msgSend(cls, objc.sel_registerName(b"alloc")), objc.sel_registerName(b"init"))
        setter = ctypes.CFUNCTYPE(ctypes.c_bool, ctypes.c_void_p, ctypes.c_void_p, ctypes.c_float, ctypes.c_uint64)(
            ("objc_msgSend", objc)
        )
        wanted = max(0.0, min(1.0, float(level)))
        return bool(setter(client, objc.sel_registerName(b"setBrightness:forKeyboard:"), ctypes.c_float(wanted), 1))
    except Exception:
        return False


def run_folder_make(host: Any, intent: AgentIntent, session: Any) -> ToolResult:
    name = str((intent.args or {}).get("name") or "").strip().strip("/").strip()
    if not name or "/" in name or name in {".", ".."}:
        return ToolResult("What should the folder be called?", ok=False)
    root = Path(str(getattr(host, "folder_root", "") or (Path.home() / "Downloads")))
    dest = root / name
    if dest.exists():
        return ToolResult(f"{name} is already there.", ok=False, speak=f"{name} is already there.")
    try:
        dest.mkdir(parents=True, exist_ok=False)
    except OSError:
        return ToolResult(f"I couldn't create {name}.", ok=False)
    said = f"Created {name}."
    return ToolResult(said, speak=said, suggestions=[("Open", f"open {name}")])


def run_file_copy(host: Any, intent: AgentIntent, session: Any) -> ToolResult:
    from dropsort.agent.tools_batch import _target_file

    path = _target_file(host, session, str((intent.args or {}).get("query") or ""))
    if path is None:
        return ToolResult("I couldn't find a file to copy.", ok=False)
    dest_kind = str((intent.args or {}).get("dest") or "beside")
    if dest_kind == "downloads":
        folder = Path(str(getattr(host, "downloads_dir", "") or (Path.home() / "Downloads")))
    else:
        folder = path.parent
    dest = folder / path.name
    if dest_kind != "downloads" or dest.exists():
        dest = folder / f"{path.stem} copy{path.suffix}"
        n = 2
        while dest.exists():
            dest = folder / f"{path.stem} copy {n}{path.suffix}"
            n += 1
    try:
        folder.mkdir(parents=True, exist_ok=True)
        shutil.copy2(path, dest)
    except OSError:
        return ToolResult(f"I couldn't copy {path.name}.", ok=False)
    if session is not None:
        session.last_paths = [dest]
    where = "Downloads" if dest_kind == "downloads" else "beside the original"
    said = f"Copied {path.name} {where} as {dest.name}."
    return ToolResult(said, speak=said)


def run_downloads_today(host: Any, intent: AgentIntent, session: Any) -> ToolResult:
    folder = Path(str(getattr(host, "downloads_dir", "") or (Path.home() / "Downloads")))
    if not folder.is_dir():
        return ToolResult("I couldn't open Downloads.", ok=False)
    start = datetime.now().replace(hour=0, minute=0, second=0, microsecond=0)
    names = []
    try:
        for path in folder.iterdir():
            if not path.is_file() or path.name.startswith("."):
                continue
            if datetime.fromtimestamp(path.stat().st_mtime) >= start:
                names.append(path.name)
    except OSError:
        return ToolResult("I couldn't read Downloads.", ok=False)
    names.sort()
    if not names:
        return ToolResult("Nothing new landed in Downloads today.", speak="Nothing new in Downloads today.")
    shown = names[:8]
    extra = f" And {len(names) - 8} more." if len(names) > 8 else ""
    said = "Downloaded today: " + ", ".join(shown) + "." + extra
    if session is not None:
        session.last_paths = [folder / name for name in shown]
    return ToolResult(said, speak=said)


def run_open_site(host: Any, intent: AgentIntent, session: Any) -> ToolResult:
    url = str((intent.args or {}).get("url") or "").strip()
    if not url:
        return ToolResult("Which site should I open?", ok=False)
    if not url.startswith("http"):
        url = "https://" + url
    if _testing(host, "allow_open"):
        return ToolResult(f"Opened {url}.", speak="Opened the site.")
    try:
        res = subprocess.run(["open", url], capture_output=True, text=True, timeout=8)
    except Exception:
        res = None
    if res is None or res.returncode != 0:
        return ToolResult(f"I couldn't open {url}.", ok=False)
    return ToolResult(f"Opened {url}.", speak="Opened the site.")


def run_browser_ahead(host: Any, intent: AgentIntent, session: Any) -> ToolResult:
    problem = _mac_only("That browser action")
    if problem:
        return problem
    action = str((intent.args or {}).get("action") or "")
    if _testing(host, "allow_browser"):
        said = "New window." if action == "new_window" else "Reader mode."
        return ToolResult(said, speak=said)
    if action == "new_window":
        ok, _out = _osa('tell application "System Events" to keystroke "n" using command down')
        if not ok:
            return ToolResult("I couldn't open a new window.", ok=False)
        return ToolResult("New window.", speak="New window.")
    if action == "reader":
        ok, app = _osa('tell application "System Events" to get name of first process whose frontmost is true')
        if ok and app == "Safari":
            done, _out = _osa('tell application "System Events" to keystroke "r" using {command down, shift down}')
        else:
            done, _out = _osa(
                'tell application "System Events" to tell process "' + (app or "Google Chrome") + '" to '
                'click menu item "Reader" of menu "View" of menu bar 1'
            )
            if not done:
                done, _out = _osa('tell application "System Events" to keystroke "r" using {command down, shift down}')
        if not done:
            return ToolResult("I couldn't turn on reader mode.", ok=False)
        return ToolResult("Reader mode.", speak="Reader mode.")
    return ToolResult("I don't know that browser action.", ok=False)


def run_mail_ahead(host: Any, intent: AgentIntent, session: Any) -> ToolResult:
    action = str((intent.args or {}).get("action") or "")
    if action == "unread":
        from dropsort.agent.tools_more import run_mail_check

        if _testing(host, "allow_mail"):
            count = str(getattr(host, "unread_mail", "0"))
            said = f"{count} unread in Mail."
            return ToolResult(said, speak=said)
        return run_mail_check(host, intent, session)
    problem = _mac_only("Mail")
    if problem:
        return problem
    if _testing(host, "allow_mail"):
        said = "Marked the email as read." if action == "read" else "Archived the email."
        return ToolResult(said, speak=said)
    if action == "read":
        ok, _out = _osa(
            'tell application "Mail"\n'
            "  set msgs to selection\n"
            "  if (count of msgs) is 0 then error \"none\"\n"
            "  repeat with m in msgs\n"
            "    set read status of m to true\n"
            "  end repeat\n"
            "end tell"
        )
        if not ok:
            return ToolResult("I couldn't mark that email as read. Select it in Mail and try again.", ok=False)
        return ToolResult("Marked the email as read.", speak="Marked as read.")
    if action == "archive":
        ok, _out = _osa(
            'tell application "Mail"\n'
            "  set msgs to selection\n"
            "  if (count of msgs) is 0 then error \"none\"\n"
            "  repeat with m in msgs\n"
            "    set mailbox of m to mailbox \"Archive\" of account of mailbox of m\n"
            "  end repeat\n"
            "end tell"
        )
        if not ok:
            return ToolResult("I couldn't archive that email. Select it in Mail and try again.", ok=False)
        return ToolResult("Archived the email.", speak="Archived.")
    return ToolResult("I don't know that Mail action.", ok=False)


def run_messages_unread(host: Any, intent: AgentIntent, session: Any) -> ToolResult:
    if getattr(host, "unread_messages", None) is not None:
        count = str(host.unread_messages)
        said = f"{count} unread in Messages."
        return ToolResult(said, speak=said)
    problem = _mac_only("Checking Messages")
    if problem:
        return problem
    if os.environ.get("PYTEST_CURRENT_TEST"):
        return ToolResult("I couldn't read Messages.", ok=False)
    ok, count = _osa('tell application "Messages" to get unread count of every chat')
    if not ok:
        # Older Messages dictionaries use a different unread property.
        ok, count = _osa(
            'tell application "System Events" to tell process "Messages" to get value of attribute "AXStatusLabel" of menu bar item 1 of menu bar 2'
        )
    if not ok or not str(count).strip():
        return ToolResult("I couldn't read Messages. If macOS asked about controlling Messages, allow it and try again.", ok=False)
    digits = re.findall(r"\d+", str(count))
    total = sum(int(n) for n in digits) if digits else 0
    said = f"{total} unread in Messages."
    return ToolResult(said, speak=said)


def run_meeting_cancel(host: Any, intent: AgentIntent, session: Any) -> ToolResult:
    from dropsort.agent.life_backends import get_backend

    when = str((intent.args or {}).get("when") or "").strip().lower()
    hour, minute = _clock(when)
    if hour is None:
        return ToolResult("Which meeting should I cancel?", ok=False)
    try:
        backend = get_backend(host)
        start = datetime.now().replace(hour=0, minute=0, second=0, microsecond=0)
        events = backend.list_events(start, start + timedelta(days=1))
    except Exception:
        return ToolResult("I couldn't read the calendar.", ok=False)
    matches = []
    bare = not re.search(r"(?:am|pm)$", when)
    for event in events:
        at = getattr(event, "at", None)
        if at is None or at.minute != minute:
            continue
        if at.hour == hour or (bare and hour < 12 and at.hour == hour + 12):
            matches.append(event)
    if not matches:
        return ToolResult(f"I couldn't find a meeting at {when}.", ok=False)
    if len(matches) > 1:
        names = ", ".join(event.title for event in matches[:4])
        return ToolResult(f"More than one meeting is at {when}: {names}.", ok=False)
    event = matches[0]
    try:
        backend.delete_event(event.id)
    except Exception:
        return ToolResult(f"I couldn't cancel {event.title}.", ok=False)
    said = f"Cancelled {event.title}."
    return ToolResult(said, speak=said)


def _clock(when: str) -> Tuple[Optional[int], int]:
    cleaned = when.strip().lower().replace(".", "")
    match = re.match(r"^(\d{1,2})(?::|\s+)?(\d{2})?\s*(am|pm)?$", cleaned)
    if match and match.group(2) is None and re.search(r"\d\s+\d", cleaned):
        match = None
    if not match:
        return None, 0
    hour = int(match.group(1))
    minute = int(match.group(2) or 0)
    suffix = match.group(3)
    if suffix == "pm" and hour < 12:
        hour += 12
    if suffix == "am" and hour == 12:
        hour = 0
    if hour > 23 or minute > 59:
        return None, 0
    return hour, minute


def _article_text(host: Any, session: Any) -> str:
    stored = getattr(session, "last_article", None) if session is not None else None
    if isinstance(stored, dict) and stored.get("text"):
        return str(stored.get("text") or "")
    from dropsort.agent.tools_more import _article_for_question

    return _article_for_question(host, session)


def run_article_quiz(host: Any, intent: AgentIntent, session: Any) -> ToolResult:
    from dropsort.agent.tools_more import _ask_model, clean_summary_text

    text = _article_text(host, session)
    if not text:
        return ToolResult("Read the article first, then ask me to quiz you.", ok=False)
    asked = _ask_model(
        host,
        "Ask one short question about this article. Reply with only the question.\n\n" + text[:5000],
        predict=80,
    )
    answer = _ask_model(
        host,
        "Answer this question from the article in one short sentence.\n"
        f"Question: {asked}\n\n{text[:5000]}",
        predict=80,
    )
    if not asked or not answer:
        return ToolResult("I couldn't make a quiz question from that article.", ok=False)
    if session is not None:
        session.quiz_answer = clean_summary_text(answer)
    question = clean_summary_text(asked)
    return ToolResult(question, speak=question, suggestions=[("Show the answer", "show the answer")])


def run_quiz_answer(host: Any, intent: AgentIntent, session: Any) -> ToolResult:
    answer = str(getattr(session, "quiz_answer", "") or "")
    if not answer:
        return ToolResult("Ask me to quiz you on the article first.", ok=False)
    return ToolResult(answer, speak=answer)


def run_article_code_save(host: Any, intent: AgentIntent, session: Any) -> ToolResult:
    from dropsort.agent.tools_more import _ask_model

    text = _article_text(host, session)
    if not text:
        return ToolResult("Read the article first, then ask me to save the code.", ok=False)
    blocks = re.findall(r"```(?:\w+)?\n(.*?)```", text, flags=re.S)
    code = "\n\n".join(block.strip() for block in blocks if block.strip())
    if not code:
        code = _ask_model(
            host,
            "Copy only the code from this article. If there is no code, write the code the article describes. "
            "Reply with code only.\n\n" + text[:7000],
            predict=900,
        )
    code = (code or "").strip()
    if not code:
        return ToolResult("I couldn't find code in that article.", ok=False)
    folder = Path(str(getattr(host, "code_dir", "") or (Path.home() / "Downloads")))
    dest = folder / "Sunny article code.txt"
    n = 2
    while dest.exists():
        dest = folder / f"Sunny article code {n}.txt"
        n += 1
    try:
        folder.mkdir(parents=True, exist_ok=True)
        dest.write_text(code + "\n", encoding="utf-8")
    except OSError:
        return ToolResult("I couldn't save the code.", ok=False)
    if session is not None:
        session.last_paths = [dest]
    said = f"Saved the code to Downloads as {dest.name}."
    return ToolResult(said, speak=said, suggestions=[("Open", f"open {dest.name}")])


def run_error_explain(host: Any, intent: AgentIntent, session: Any) -> ToolResult:
    from dropsort.agent.tools_more import _ask_model, clean_summary_text

    text = str(getattr(host, "error_text", "") or "") or _article_text(host, session)
    if not text and not os.environ.get("PYTEST_CURRENT_TEST"):
        from dropsort.agent.tools_more import _page_text

        _app, text = _page_text(host)
    if not text:
        return ToolResult("I couldn't read the error.", ok=False)
    mode = str((intent.args or {}).get("mode") or "explain")
    if mode == "debug":
        prompt = "Debug this error. Say what failed and the next fix to try, in three short sentences.\n\n" + text[:3500]
    else:
        prompt = "Explain what this error means in two short sentences.\n\n" + text[:3500]
    answer = _ask_model(host, prompt, predict=220)
    if answer:
        answer = clean_summary_text(answer)
    from dropsort.agent.tools_think import finish_coding_answer

    asked = "Debug this error." if mode == "debug" else "What does this error mean?"
    solved = finish_coding_answer(host, session, asked, answer, text[:2500])
    if not solved.ok:
        return ToolResult("I couldn't explain that error.", ok=False)
    return solved


def run_currency_convert(host: Any, intent: AgentIntent, session: Any) -> ToolResult:
    args = intent.args or {}
    try:
        amount = float(args.get("amount") or 0)
    except (TypeError, ValueError):
        return ToolResult("I couldn't read that amount.", ok=False)
    source = str(args.get("source") or "").upper()
    target = str(args.get("target") or "").upper()
    rate = None
    rates = getattr(host, "fx_rates", None)
    if isinstance(rates, dict):
        rate = rates.get((source, target))
        if rate is None and source == target:
            rate = 1
    elif not os.environ.get("PYTEST_CURRENT_TEST"):
        rate = _fetch_rate(source, target)
    if rate is None:
        return ToolResult("I couldn't get that exchange rate.", ok=False)
    value = amount * float(rate)
    shown = f"{value:.2f}".rstrip("0").rstrip(".")
    said = f"{amount:g} {source} is {shown} {target}."
    return ToolResult(said, speak=said)


def _fetch_rate(source: str, target: str) -> Optional[float]:
    if source == target:
        return 1.0
    url = f"https://api.frankfurter.app/latest?from={source}&to={target}"
    try:
        with urllib.request.urlopen(url, timeout=8) as resp:
            import json

            data = json.loads(resp.read().decode("utf-8"))
        rate = (data.get("rates") or {}).get(target)
        return float(rate) if rate is not None else None
    except Exception:
        return None


def run_time_until(host: Any, intent: AgentIntent, session: Any) -> ToolResult:
    when = str((intent.args or {}).get("when") or "").strip().lower()
    hour, minute = _clock(when.replace(".", ""))
    if hour is None:
        # "5pm" keeps the suffix; _clock expects it. Try again after dropping spaces already handled.
        return ToolResult("Which time should I count until?", ok=False)
    now = datetime.now()
    target = now.replace(hour=hour, minute=minute, second=0, microsecond=0)
    if target <= now:
        target += timedelta(days=1)
    delta = target - now
    hours, rem = divmod(int(delta.total_seconds()), 3600)
    minutes = rem // 60
    if hours and minutes:
        said = f"{hours} hours and {minutes} minutes until {when}."
    elif hours:
        said = f"{hours} hours until {when}."
    else:
        said = f"{minutes} minutes until {when}."
    return ToolResult(said, speak=said)


def run_password_make(host: Any, intent: AgentIntent, session: Any) -> ToolResult:
    alphabet = string.ascii_letters + string.digits
    password = "".join(secrets.choice(alphabet) for _ in range(16))
    said = f"Password: {password}"
    return ToolResult(said, speak="I put a new password on the card.")


HANDLERS_AHEAD = {
    "window_close": run_window_close,
    "clipboard_clear": run_clipboard_clear,
    "screenshot_ahead": run_screenshot_ahead,
    "window_display": run_window_display,
    "eject_disk": run_eject_disk,
    "keyboard_light": run_keyboard_light,
    "folder_make": run_folder_make,
    "file_copy": run_file_copy,
    "downloads_today": run_downloads_today,
    "open_site": run_open_site,
    "browser_ahead": run_browser_ahead,
    "mail_ahead": run_mail_ahead,
    "messages_unread": run_messages_unread,
    "meeting_cancel": run_meeting_cancel,
    "article_quiz": run_article_quiz,
    "quiz_answer": run_quiz_answer,
    "article_code_save": run_article_code_save,
    "error_explain": run_error_explain,
    "currency_convert": run_currency_convert,
    "time_until": run_time_until,
    "password_make": run_password_make,
}
