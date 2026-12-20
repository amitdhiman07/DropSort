"""Mac, browser, file, and phone actions that come after the earlier Sunny tools.

Sleep, restart, shut down, a call, printing, and closing other tabs ask first.
"""

from __future__ import annotations

import re
import subprocess
import sys
import zipfile
from pathlib import Path
from typing import Any, Optional, Tuple

from dropsort.agent.rules_nlu import AgentIntent, restore_case
from dropsort.agent.tools import ToolResult, ToolSpec

TOOL_SPECS_NEXT = {
    "mac_next": ToolSpec(
        "mac_next",
        "Mac controls: Bluetooth, dark mode, Night Shift, Low Power Mode, sleep, restart, shut down, Wi-Fi name, open apps, Mission Control, or the current volume and brightness.",
        {"action": {"type": "string"}, "value": {"type": "string"}, "target": {"type": "string"}},
        ("action",),
    ),
    "browser_next": ToolSpec(
        "browser_next",
        "Browser actions: print, save as PDF, download, copy the link, bookmark, reopen a tab, close other tabs, or the address bar.",
        {"action": {"type": "string"}},
        ("action",),
    ),
    "screen_next": ToolSpec(
        "screen_next",
        "Record the screen, read the selection aloud, or say what is on the clipboard.",
        {"action": {"type": "string"}},
        ("action",),
    ),
    "file_next": ToolSpec(
        "file_next",
        "Unzip a file, open a PDF to sign, or merge PDFs.",
        {"action": {"type": "string"}, "query": {"type": "string"}, "other": {"type": "string"}},
        ("action",),
    ),
    "alarm_set": ToolSpec(
        "alarm_set",
        "Set an alarm or reminder for a time.",
        {"when": {"type": "string"}},
        ("when",),
    ),
    "call_person": ToolSpec(
        "call_person",
        "Call a person. Always confirm first.",
        {"who": {"type": "string"}},
        ("who",),
    ),
    "spotlight_find": ToolSpec(
        "spotlight_find",
        "Search this Mac with Spotlight.",
        {"query": {"type": "string"}},
        ("query",),
    ),
    "learned_recall": ToolSpec(
        "learned_recall",
        "Say what Sunny learned from earlier reading and summaries.",
        {"query": {"type": "string"}},
    ),
    "summary_download": ToolSpec("summary_download", "Save the last summary, with its image and flow chart, to Downloads."),
    "summary_note": ToolSpec("summary_note", "Save the last summary to Notes, after asking first."),
}


def parse_next(cmd: str, raw: str = "") -> Optional[AgentIntent]:
    text = " ".join((cmd or "").strip().split())
    if not text:
        return None

    learned = re.match(r"^(?:what did you learn (?:from|about)|what do you remember about)\s+(?P<q>.+)$", text)
    if learned:
        return AgentIntent("learned_recall", args={"query": learned.group("q").strip()})
    if re.match(r"^(?:what have you learned|what did you learn|show what you learned)$", text):
        return AgentIntent("learned_recall", args={"query": ""})
    if re.match(
        r"^(?:save|put|add|keep)\s+(?:the\s+|this\s+)?summary\s+(?:to|in|into)\s+(?:my\s+)?notes$"
        r"|^(?:save|put)\s+(?:the\s+|this\s+)?summary\s+in\s+notes$",
        text,
    ):
        return AgentIntent("summary_note")
    if re.match(r"^(?:download|save|export)\s+(?:the\s+|this\s+)?summary$", text):
        return AgentIntent("summary_download")

    spot = re.match(
        r"^(?:search spotlight(?: for)?|spotlight(?: search)?(?: for)?|find in spotlight)\s+(?P<q>.+)$",
        text,
    )
    if spot:
        query = spot.group("q").strip()
        if raw:
            query = restore_case(raw, query) or query
        return AgentIntent("spotlight_find", args={"query": query})

    if re.match(r"^(?:turn|switch)\s+(?:on\s+)?(?:the\s+)?bluetooth(?:\s+on)?$|^bluetooth on$", text):
        return AgentIntent("mac_next", args={"action": "bluetooth", "value": "on"})
    if re.match(r"^(?:turn|switch)\s+(?:off\s+)?(?:the\s+)?bluetooth(?:\s+off)?$|^bluetooth off$", text):
        return AgentIntent("mac_next", args={"action": "bluetooth", "value": "off"})
    if re.match(r"^(?:turn on |switch to |use )?dark mode$|^(?:turn|switch) dark mode on$", text):
        return AgentIntent("mac_next", args={"action": "dark", "value": "on"})
    if re.match(r"^(?:turn off dark mode|light mode|turn on light mode)$", text):
        return AgentIntent("mac_next", args={"action": "dark", "value": "off"})
    if re.match(r"^(?:turn on |enable )?night shift$|^turn night shift on$", text):
        return AgentIntent("mac_next", args={"action": "night", "value": "on"})
    if re.match(r"^(?:turn off|disable) night shift$|^turn night shift off$", text):
        return AgentIntent("mac_next", args={"action": "night", "value": "off"})
    if re.match(r"^(?:turn on |enable )?low power mode$|^turn low power mode on$", text):
        return AgentIntent("mac_next", args={"action": "lowpower", "value": "on"})
    if re.match(r"^(?:turn off|disable) low power mode$|^turn low power mode off$", text):
        return AgentIntent("mac_next", args={"action": "lowpower", "value": "off"})
    if re.match(r"^(?:sleep (?:the )?(?:mac|computer|macbook)|put (?:the )?(?:mac|computer|macbook) to sleep)$", text):
        return AgentIntent("mac_next", args={"action": "sleep"})
    if re.match(r"^(?:restart|reboot)(?: (?:the )?(?:mac|computer|macbook))?$", text):
        return AgentIntent("mac_next", args={"action": "restart"})
    if re.match(r"^(?:shut down|shutdown)(?: (?:the )?(?:mac|computer|macbook))?$", text):
        return AgentIntent("mac_next", args={"action": "shutdown"})
    if re.match(r"^(?:what wi-?fi(?: am i on)?|which wi-?fi|wi-?fi name|what network am i on)$", text):
        return AgentIntent("mac_next", args={"action": "wifi_name"})
    join = re.match(r"^(?:join|connect(?: to)?)\s+(?:the\s+)?(?:wi-?fi\s+)?(?P<name>.+?)(?:\s+(?:with\s+)?password\s+(?P<pw>.+))?$", text)
    if join and re.search(r"\b(?:wi-?fi|network)\b", text):
        name = re.sub(r"^(?:wi-?fi|network)\s+", "", join.group("name").strip())
        if name and name not in {"wifi", "wi fi", "the wifi", "a network"}:
            args = {"action": "wifi_join", "target": name}
            if join.group("pw"):
                args["value"] = join.group("pw").strip()
            return AgentIntent("mac_next", args=args)
    if re.match(r"^(?:what apps are open|which apps are open|list (?:the )?(?:open )?(?:apps|windows)|what windows are open)$", text):
        return AgentIntent("mac_next", args={"action": "apps"})
    if text in {"mission control", "show mission control", "open mission control"}:
        return AgentIntent("mac_next", args={"action": "mission"})
    if re.match(r"^(?:what(?: is| s)? the volume|current volume|volume level)$", text):
        return AgentIntent("mac_next", args={"action": "volume_now"})
    if re.match(r"^(?:what(?: is| s)? the brightness|current brightness|brightness level)$", text):
        return AgentIntent("mac_next", args={"action": "brightness_now"})
    if re.match(r"^(?:what(?: is| s)?(?: my)? battery|battery percent)$", text):
        return AgentIntent("system_thing", args={"action": "battery"})

    volume = re.match(
        r"^(?:please\s+)?(?:"
        r"(?P<up>increase|raise|turn up|louder)|(?P<down>decrease|lower|reduce|turn down|quieter)"
        r")\s+(?:the\s+)?volume(?:\s+by\s+(?P<n>\d+|one|two|three|four|five))?$"
        r"|^volume\s+(?P<dir>up|down)(?:\s+by\s+(?P<n2>\d+|one|two|three|four|five))?$",
        text,
    )
    if volume and (volume.group("n") or volume.group("n2") or volume.group("up") or volume.group("down") or volume.group("dir")):
        up = bool(volume.group("up") or volume.group("dir") == "up")
        raw_steps = volume.group("n") or volume.group("n2") or "1"
        steps = {"one": 1, "two": 2, "three": 3, "four": 4, "five": 5}.get(raw_steps, int(raw_steps) if raw_steps.isdigit() else 1)
        return AgentIntent("system_thing", args={"action": "volume", "value": "up" if up else "down", "steps": max(1, min(8, steps))})

    browser = (
        (r"^(?:print(?: this| the)?(?: page| window)?)$", "print"),
        (r"^(?:save (?:this |the )?(?:page|window) as (?:a )?pdf|save as pdf)$", "pdf"),
        (r"^(?:download(?: this| it| the file)?)$", "download"),
        (r"^(?:copy (?:the |this )?(?:link|url|address))$", "copy_link"),
        (r"^(?:bookmark(?: this| the)?(?: page)?)$", "bookmark"),
        (r"^(?:reopen (?:the )?(?:last |closed )?tab|restore (?:the )?closed tab)$", "reopen"),
        (r"^(?:close (?:the )?other tabs)$", "close_others"),
        (r"^(?:go to |focus )?(?:the )?address bar$", "address"),
    )
    for pattern, action in browser:
        if re.match(pattern, text):
            return AgentIntent("browser_next", args={"action": action})

    if re.match(r"^(?:record|start recording)(?: the| my)? screen$|^screen record$", text):
        return AgentIntent("screen_next", args={"action": "record"})
    if re.match(r"^(?:read|read out|read aloud)\s+(?:the\s+)?(?:selection|selected text|selected)$", text):
        return AgentIntent("screen_next", args={"action": "selection"})
    if re.match(r"^(?:what(?: is| s)? on the clipboard|read the clipboard|show the clipboard)$", text):
        return AgentIntent("screen_next", args={"action": "clipboard"})

    unzip = re.match(r"^(?:unzip|extract)\s+(?P<q>.+)$", text)
    if unzip:
        return AgentIntent("file_next", args={"action": "unzip", "query": unzip.group("q").strip()})
    if text in {"unzip this", "unzip it", "extract this"}:
        return AgentIntent("file_next", args={"action": "unzip", "query": ""})
    sign = re.match(r"^(?:sign|add (?:my )?signature to)\s+(?:this |the )?(?P<q>.+)?$", text)
    if sign and ("pdf" in text or text in {"sign this", "sign it", "sign this pdf"}):
        return AgentIntent("file_next", args={"action": "sign", "query": (sign.group("q") or "").strip()})
    merge = re.match(r"^(?:merge|combine)\s+(?P<a>.+?)\s+(?:and|with)\s+(?P<b>.+)$", text)
    if merge and ("pdf" in text or text.startswith("merge ")):
        return AgentIntent("file_next", args={"action": "merge", "query": merge.group("a").strip(), "other": merge.group("b").strip()})

    alarm = re.match(r"^(?:set (?:an |a )?alarm(?: for| at)?|wake me(?: up)?(?: at| for)?)\s+(?P<when>.+)$", text)
    if alarm:
        return AgentIntent("alarm_set", args={"when": alarm.group("when").strip()})
    call = re.match(r"^(?:call|phone|facetime)\s+(?P<who>.+)$", text)
    if call:
        return AgentIntent("call_person", args={"who": call.group("who").strip()})
    return None


def next_needs_confirm(intent: AgentIntent) -> Optional[str]:
    action = intent.action
    args = intent.args or {}
    if action == "mac_next" and args.get("action") == "sleep":
        return "Put this Mac to sleep?"
    if action == "mac_next" and args.get("action") == "restart":
        return "Restart this Mac?"
    if action == "mac_next" and args.get("action") == "shutdown":
        return "Shut down this Mac?"
    if action == "mac_next" and args.get("action") == "wifi_join":
        return f"Join {args.get('target') or 'that network'}?"
    if action == "browser_next" and args.get("action") == "print":
        return "Print this page?"
    if action == "browser_next" and args.get("action") == "close_others":
        return "Close the other tabs?"
    if action == "screen_next" and args.get("action") == "record":
        return "Record the screen for 20 seconds?"
    if action == "call_person":
        return f"Call {args.get('who') or 'them'}?"
    if action == "summary_note":
        return "Save this summary to Notes?"
    return None


def _mac_only(verb: str) -> Optional[ToolResult]:
    if sys.platform != "darwin":
        return ToolResult(f"{verb} works on this Mac.", ok=False)
    return None


def _run(cmd: list, timeout: float = 12) -> Tuple[bool, str]:
    try:
        res = subprocess.run(cmd, capture_output=True, text=True, timeout=timeout)
    except Exception:
        return False, ""
    return res.returncode == 0, ((res.stdout or "") + (res.stderr or "")).strip()


def _osa(script: str, timeout: float = 20) -> Tuple[bool, str]:
    return _run(["osascript", "-e", script], timeout=timeout)


def _key(letter: str, command: bool = True, shift: bool = False) -> bool:
    mods = []
    if command:
        mods.append("command down")
    if shift:
        mods.append("shift down")
    using = " using {" + ", ".join(mods) + "}" if mods else ""
    ok, _out = _osa(f'tell application "System Events" to keystroke "{letter}"{using}')
    return ok


def run_mac_next(host: Any, intent: AgentIntent, session: Any) -> ToolResult:
    problem = _mac_only("That Mac control")
    if problem:
        return problem
    args = intent.args or {}
    action = str(args.get("action") or "")
    value = str(args.get("value") or "")
    if action == "bluetooth":
        return _bluetooth(value)
    if action == "dark":
        flag = "true" if value == "on" else "false"
        ok, _out = _osa(f'tell application "System Events" to tell appearance preferences to set dark mode to {flag}')
        if not ok:
            return ToolResult("Dark mode didn't change.", ok=False)
        said = "Dark mode is on." if value == "on" else "Dark mode is off."
        return ToolResult(said, speak=said)
    if action == "night":
        return _night_shift(value == "on")
    if action == "lowpower":
        flag = "1" if value == "on" else "0"
        ok, out = _run(["pmset", "-a", "lowpowermode", flag])
        if not ok:
            reply = "Low Power Mode needs an administrator change, so I left it as it is."
            return ToolResult(reply, ok=False, speak=reply)
        said = "Low Power Mode is on." if value == "on" else "Low Power Mode is off."
        return ToolResult(said, speak=said)
    if action == "sleep":
        ok, _out = _run(["pmset", "sleepnow"])
        return ToolResult("Going to sleep." if ok else "This Mac didn't go to sleep.", ok=ok, speak="Going to sleep." if ok else "Sleep failed.")
    if action == "restart":
        ok, _out = _osa('tell application "System Events" to restart')
        return ToolResult("Restarting." if ok else "I couldn't restart.", ok=ok)
    if action == "shutdown":
        ok, _out = _osa('tell application "System Events" to shut down')
        return ToolResult("Shutting down." if ok else "I couldn't shut down.", ok=ok)
    if action == "wifi_name":
        ok, out = _run(["networksetup", "-getairportnetwork", "en0"])
        if not ok or "not associated" in out.lower() or "not a wi-fi" in out.lower():
            power_ok, power = _run(["networksetup", "-getairportpower", "en0"])
            if power_ok and "Off" in power:
                return ToolResult("Wi-Fi is off.", speak="Wi-Fi is off.")
            return ToolResult("This Mac isn't on a Wi-Fi network.", speak="Not on Wi-Fi.")
        name = out.split(":", 1)[-1].strip()
        said = f"Wi-Fi is {name}."
        return ToolResult(said, speak=said)
    if action == "wifi_join":
        name = str(args.get("target") or "")
        password = str(args.get("value") or "")
        cmd = ["networksetup", "-setairportnetwork", "en0", name]
        if password:
            cmd.append(password)
        ok, out = _run(cmd, timeout=25)
        if not ok:
            return ToolResult(out or f"I couldn't join {name}.", ok=False)
        said = f"Joined {name}."
        return ToolResult(said, speak=said)
    if action == "apps":
        ok, out = _osa(
            'tell application "System Events" to get name of every process whose background only is false'
        )
        if not ok or not out:
            return ToolResult("I couldn't list the open apps.", ok=False)
        names = [part.strip() for part in out.split(",") if part.strip()]
        said = "Open: " + ", ".join(names[:12]) + "."
        return ToolResult(said, speak=said)
    if action == "mission":
        ok, _out = _run(["open", "-a", "Mission Control"])
        return ToolResult("Mission Control." if ok else "I couldn't open Mission Control.", ok=ok)
    if action == "volume_now":
        ok, out = _osa("output volume of (get volume settings)")
        if not ok:
            return ToolResult("I couldn't read the volume.", ok=False)
        said = f"Volume {out}."
        return ToolResult(said, speak=said)
    if action == "brightness_now":
        from dropsort.agent.tools_more import _brightness_level

        level = _brightness_level()
        if level is None:
            return ToolResult("I couldn't read the brightness.", ok=False)
        said = f"Brightness {round(level * 100)}%."
        return ToolResult(said, speak=said)
    return ToolResult("I don't know that Mac control.", ok=False)


def _bluetooth(value: str) -> ToolResult:
    try:
        import ctypes

        lib = ctypes.cdll.LoadLibrary("/System/Library/Frameworks/IOBluetooth.framework/IOBluetooth")
        lib.IOBluetoothPreferenceGetControllerPowerState.restype = ctypes.c_int
        lib.IOBluetoothPreferenceSetControllerPowerState.argtypes = [ctypes.c_int]
        lib.IOBluetoothPreferenceSetControllerPowerState.restype = None
        want = 1 if value == "on" else 0
        lib.IOBluetoothPreferenceSetControllerPowerState(want)
        now = int(lib.IOBluetoothPreferenceGetControllerPowerState())
    except Exception:
        return ToolResult("Bluetooth didn't change.", ok=False)
    if now != want:
        return ToolResult("Bluetooth didn't change.", ok=False)
    said = "Bluetooth is on." if want else "Bluetooth is off."
    return ToolResult(said, speak=said)


def _night_shift(on: bool) -> ToolResult:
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
        cls = objc.objc_getClass(b"CBBlueLightClient")
        if not cls:
            raise RuntimeError("missing")
        client = objc.objc_msgSend(objc.objc_msgSend(cls, objc.sel_registerName(b"alloc")), objc.sel_registerName(b"init"))
        setter = ctypes.CFUNCTYPE(ctypes.c_bool, ctypes.c_void_p, ctypes.c_void_p, ctypes.c_bool)(
            ("objc_msgSend", objc)
        )
        ok = bool(setter(client, objc.sel_registerName(b"setEnabled:"), bool(on)))
    except Exception:
        ok = False
    if not ok:
        return ToolResult("Night Shift didn't change.", ok=False)
    said = "Night Shift is on." if on else "Night Shift is off."
    return ToolResult(said, speak=said)


def run_browser_next(host: Any, intent: AgentIntent, session: Any) -> ToolResult:
    problem = _mac_only("That browser action")
    if problem:
        return problem
    action = str((intent.args or {}).get("action") or "")
    if action == "print":
        if not _key("p"):
            return ToolResult("The print dialog didn't open.", ok=False)
        return ToolResult("The print dialog is open.", speak="Print dialog is open.")
    if action == "pdf":
        ok, app = _osa('tell application "System Events" to get name of first process whose frontmost is true')
        if ok and app == "Safari":
            menu_ok, _out = _osa(
                'tell application "System Events" to tell process "Safari" to click menu item "Export as PDF…" of menu "File" of menu bar 1'
            )
            if menu_ok:
                return ToolResult("Safari is ready to save this page as a PDF.", speak="Save as PDF.")
        if _key("p"):
            return ToolResult("The print dialog is open. Choose Save as PDF.", speak="Choose Save as PDF.")
        return ToolResult("I couldn't save this page as a PDF.", ok=False)
    if action == "download":
        from dropsort.agent.tools_screen import run_click_screen

        clicked = run_click_screen(host, AgentIntent("click_screen", args={"target": "download"}), session)
        if clicked.ok:
            return clicked
        return ToolResult("I couldn't find a Download control.", ok=False)
    if action == "copy_link":
        url = _front_url()
        if not url:
            return ToolResult("I couldn't read the link.", ok=False)
        try:
            subprocess.run(["pbcopy"], input=url, text=True, timeout=4, check=True)
        except Exception:
            return ToolResult("I couldn't copy the link.", ok=False)
        return ToolResult("Copied the link.", speak="Copied the link.")
    if action == "bookmark":
        if not _key("d"):
            return ToolResult("The bookmark didn't save.", ok=False)
        return ToolResult("Bookmark added.", speak="Bookmark added.")
    if action == "reopen":
        if not _key("t", shift=True):
            return ToolResult("The closed tab didn't come back.", ok=False)
        return ToolResult("Reopened the last tab.", speak="Reopened the last tab.")
    if action == "close_others":
        return _close_other_tabs()
    if action == "address":
        if not _key("l"):
            return ToolResult("I couldn't reach the address bar.", ok=False)
        return ToolResult("Address bar.", speak="Address bar.")
    return ToolResult("I don't know that browser action.", ok=False)


def _front_url() -> str:
    for app, script in (
        ("Google Chrome", 'tell application "Google Chrome" to get URL of active tab of front window'),
        ("Safari", 'tell application "Safari" to get URL of current tab of front window'),
        ("Brave Browser", 'tell application "Brave Browser" to get URL of active tab of front window'),
        ("Microsoft Edge", 'tell application "Microsoft Edge" to get URL of active tab of front window'),
    ):
        ok, url = _osa(script)
        if ok and url.startswith("http"):
            return url
    return ""


def _close_other_tabs() -> ToolResult:
    ok, app = _osa('tell application "System Events" to get name of first process whose frontmost is true')
    if ok and app == "Google Chrome":
        done, _out = _osa(
            'tell application "Google Chrome"\n'
            "  set w to front window\n"
            "  set keep to active tab index of w\n"
            "  set n to count of tabs of w\n"
            "  repeat with i from n to 1 by -1\n"
            "    if i is not keep then close tab i of w\n"
            "  end repeat\n"
            "end tell"
        )
        if done:
            return ToolResult("Closed the other tabs.", speak="Closed the other tabs.")
    return ToolResult("I couldn't close the other tabs.", ok=False)


def run_screen_next(host: Any, intent: AgentIntent, session: Any) -> ToolResult:
    problem = _mac_only("That screen action")
    if problem:
        return problem
    action = str((intent.args or {}).get("action") or "")
    if action == "clipboard":
        ok, text = _run(["pbpaste"])
        if not ok or not text:
            return ToolResult("The clipboard is empty.", speak="The clipboard is empty.")
        shown = text.strip()
        if len(shown) > 500:
            shown = shown[:500] + "…"
        return ToolResult(shown, speak=shown[:240])
    if action == "selection":
        return _read_selection()
    if action == "record":
        dest = Path.home() / "Desktop" / "Sunny screen recording.mov"
        ok, out = _run(["screencapture", "-v", "-V", "20", str(dest)], timeout=30)
        if not ok or not dest.exists():
            reply = "The screen recording didn't save. If macOS asked for Screen Recording, allow DropSort and try again."
            return ToolResult(reply, ok=False, speak=reply)
        said = "Saved a 20 second screen recording to the Desktop."
        return ToolResult(said, speak=said)
    return ToolResult("I don't know that screen action.", ok=False)


def _read_selection() -> ToolResult:
    try:
        before = subprocess.run(["pbpaste"], capture_output=True, text=True, timeout=4).stdout
    except Exception:
        before = ""
    if not _key("c"):
        return ToolResult("I couldn't copy the selection.", ok=False)
    try:
        text = subprocess.run(["pbpaste"], capture_output=True, text=True, timeout=4).stdout
    except Exception:
        text = ""
    try:
        subprocess.run(["pbcopy"], input=before, text=True, timeout=4)
    except Exception:
        pass
    text = (text or "").strip()
    if not text or text == (before or "").strip():
        return ToolResult("Nothing is selected.", ok=False, speak="Nothing is selected.")
    return ToolResult(text[:800], speak=text[:280])


def _find_file(host: Any, session: Any, query: str, suffix: str = "") -> Optional[Path]:
    from dropsort.agent.tools_more import _file_named

    if query:
        found = _file_named(host, session, query)
        if found is not None:
            return found
    roots = [Path.home() / "Downloads", Path.home() / "Desktop"]
    roots.extend(Path(p) for p in list(getattr(getattr(host, "config", None), "watch_dirs", []) or []))
    newest = None
    for root in roots:
        if not root.is_dir():
            continue
        for path in root.glob("*"):
            if not path.is_file():
                continue
            if suffix and path.suffix.lower() != suffix:
                continue
            if query and query.lower() not in path.name.lower():
                continue
            if newest is None or path.stat().st_mtime > newest.stat().st_mtime:
                newest = path
    return newest


def run_file_next(host: Any, intent: AgentIntent, session: Any) -> ToolResult:
    args = intent.args or {}
    action = str(args.get("action") or "")
    query = str(args.get("query") or "").strip()
    if action == "unzip":
        path = _find_file(host, session, query, ".zip")
        if path is None:
            return ToolResult("I couldn't find that zip.", ok=False)
        dest = path.with_suffix("")
        if dest.exists():
            dest = path.with_name(path.stem + " unzipped")
        try:
            dest.mkdir(parents=True, exist_ok=False)
            with zipfile.ZipFile(path) as zf:
                zf.extractall(dest)
        except Exception:
            return ToolResult("I couldn't unzip that file.", ok=False)
        said = f"Unzipped {path.name}."
        return ToolResult(said, speak=said, suggestions=[("Open", f"open {dest.name}")])
    if action == "sign":
        path = _find_file(host, session, query.replace("pdf", "").strip(), ".pdf")
        if path is None:
            return ToolResult("I couldn't find that PDF.", ok=False)
        opened, _out = _run(["open", "-a", "Preview", str(path)])
        if not opened:
            return ToolResult("I couldn't open that PDF.", ok=False)
        _osa('tell application "Preview" to activate')
        _osa(
            'tell application "System Events" to tell process "Preview" to click menu item "Show Markup Toolbar" of menu "View" of menu bar 1'
        )
        reply = f"Opened {path.name} in Preview. Use the signature button on the Markup toolbar to sign it."
        return ToolResult(reply, speak="Preview is open. Sign it with Markup.")
    if action == "merge":
        left = _find_file(host, session, str(args.get("query") or ""), ".pdf")
        right = _find_file(host, session, str(args.get("other") or ""), ".pdf")
        if left is None or right is None:
            return ToolResult("I couldn't find both PDFs.", ok=False)
        dest = Path.home() / "Desktop" / f"{left.stem} and {right.stem}.pdf"
        try:
            from pypdf import PdfReader, PdfWriter

            writer = PdfWriter()
            for src in (left, right):
                reader = PdfReader(str(src))
                for page in reader.pages:
                    writer.add_page(page)
            with dest.open("wb") as handle:
                writer.write(handle)
        except Exception:
            return ToolResult("I couldn't merge those PDFs.", ok=False)
        said = f"Merged them into {dest.name} on the Desktop."
        return ToolResult(said, speak=said)
    return ToolResult("I don't know that file action.", ok=False)


def run_alarm_set(host: Any, intent: AgentIntent, session: Any) -> ToolResult:
    when = str((intent.args or {}).get("when") or "").strip()
    if not when:
        return ToolResult("What time should the alarm be?", ok=False)
    from dropsort.agent.tools_life import run_reminder_add
    from dropsort.agent.when import parse_when

    parsed = parse_when(when if re.search(r"\b(?:at|on|in|tomorrow|today)\b", when) else "at " + when)
    args = {"title": "Alarm", "when": when}
    if parsed is not None and parsed.at is not None:
        args.update(at=parsed.at.isoformat(), has_time=parsed.has_time)
    result = run_reminder_add(host, AgentIntent("reminder_add", args=args), session)
    if result.ok:
        said = f"Alarm set for {when}."
        return ToolResult(said, speak=said)
    return result


def run_call_person(host: Any, intent: AgentIntent, session: Any) -> ToolResult:
    problem = _mac_only("Calling")
    if problem:
        return problem
    who = str((intent.args or {}).get("who") or "").strip()
    if not who:
        return ToolResult("Who should I call?", ok=False)
    digits = re.sub(r"[^\d+]", "", who)
    number = digits if len(digits) >= 7 else ""
    if not number:
        safe = who.replace('"', "")
        ok, found = _osa(
            'tell application "Contacts" to get value of first phone of first person whose name contains "' + safe + '"'
        )
        if ok:
            number = re.sub(r"[^\d+]", "", found)
    if not number:
        return ToolResult(f"I couldn't find a phone number for {who}.", ok=False)
    ok, _out = _run(["open", f"tel:{number}"])
    if not ok:
        return ToolResult(f"I couldn't start the call to {who}.", ok=False)
    said = f"Calling {who}."
    return ToolResult(said, speak=said)


def run_spotlight_find(host: Any, intent: AgentIntent, session: Any) -> ToolResult:
    problem = _mac_only("Spotlight")
    if problem:
        return problem
    query = str((intent.args or {}).get("query") or "").strip()
    if not query:
        return ToolResult("What should I search for?", ok=False)
    ok, out = _run(["mdfind", "-name", query], timeout=12)
    names = []
    if ok:
        for line in out.splitlines():
            name = Path(line).name
            if name and name not in names:
                names.append(name)
            if len(names) >= 8:
                break
    if not names:
        return ToolResult(f"Spotlight found nothing named {query}.", ok=False)
    reply = "Spotlight found:\n" + "\n".join(names)
    return ToolResult(reply, speak=f"Spotlight found {names[0]}.")


def run_summary_note(host: Any, intent: AgentIntent, session: Any) -> ToolResult:
    bundle = getattr(session, "last_summary", None) if session is not None else None
    text = str((bundle or {}).get("text") or "").strip()
    if not text:
        reply = "There is no summary to save yet."
        return ToolResult(reply, ok=False, speak=reply)
    title = str((bundle or {}).get("title") or "Summary").strip() or "Summary"
    from dropsort.agent.life_backends import get_backend
    from dropsort.agent.tools_life import _call

    backend = get_backend(host)
    note_id, err = _call(lambda: backend.add_note(title, text), "Notes")
    if err:
        return err

    def undo() -> str:
        _ok, problem = _call(lambda: backend.delete_note(note_id), "Notes")
        return "Removed the note." if not problem else problem.reply

    where = "in Notes" if getattr(backend, "name", "") == "apple" else "in DropSort"
    reply = f"Saved the summary {where}."
    return ToolResult(reply, speak=reply, undo=undo, suggestions=[("Undo", "undo that")])


def run_learned_recall(host: Any, intent: AgentIntent, session: Any) -> ToolResult:
    from dropsort.agent.learned import learned_for

    store = learned_for(host)
    query = str((intent.args or {}).get("query") or "").strip()
    if query:
        found = store.recall(query)
        if not found:
            return ToolResult("I haven't learned that yet.", ok=False)
        title, summary = found
        return ToolResult(f"{title}.\n{summary}", speak=summary[:240])
    listing = store.listing()
    if not listing:
        return ToolResult("I haven't learned anything from reading yet.", speak="Nothing learned yet.")
    return ToolResult(listing, speak="Here is what I learned.")


HANDLERS_NEXT = {
    "mac_next": run_mac_next,
    "browser_next": run_browser_next,
    "screen_next": run_screen_next,
    "file_next": run_file_next,
    "alarm_set": run_alarm_set,
    "call_person": run_call_person,
    "spotlight_find": run_spotlight_find,
    "learned_recall": run_learned_recall,
    "summary_note": run_summary_note,
}
