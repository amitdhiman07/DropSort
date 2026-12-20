"""Mac, browser, file, and everyday asks that older phrases still miss or steal."""

from __future__ import annotations

import os
import re
import secrets
import string
import subprocess
import sys
from datetime import datetime, timedelta
from pathlib import Path
from typing import Any, Optional, Tuple

from dropsort.agent.rules_nlu import AgentIntent, restore_case
from dropsort.agent.tools import ToolResult, ToolSpec

TOOL_SPECS_LATER = {
    "mac_name": ToolSpec("mac_name", "Say this Mac's name."),
    "mac_uptime": ToolSpec("mac_uptime", "Say how long this Mac has been on."),
    "memory_users": ToolSpec("memory_users", "Say which apps are using memory."),
    "usb_devices": ToolSpec("usb_devices", "Say which USB devices are connected."),
    "airpods_status": ToolSpec("airpods_status", "Say whether AirPods are connected."),
    "display_wake": ToolSpec("display_wake", "Wake the display."),
    "force_quit": ToolSpec("force_quit", "Force quit the app in front. Always confirm first."),
    "log_out": ToolSpec("log_out", "Log out of this Mac. Always confirm first."),
    "finder_window": ToolSpec("finder_window", "Open a new Finder window."),
    "emoji_picker": ToolSpec("emoji_picker", "Open the emoji picker."),
    "app_switcher": ToolSpec("app_switcher", "Open the app switcher."),
    "activity_monitor": ToolSpec("activity_monitor", "Open Activity Monitor."),
    "wifi_settings": ToolSpec("wifi_settings", "Open Wi-Fi settings."),
    "downloads_recent": ToolSpec("downloads_recent", "Say the most recent downloads."),
    "downloads_reveal": ToolSpec("downloads_reveal", "Reveal the Downloads folder."),
    "download_rename": ToolSpec("download_rename", "Name the latest download so it can be renamed."),
    "alarm_cancel": ToolSpec("alarm_cancel", "Cancel the alarm."),
    "pomodoro": ToolSpec("pomodoro", "Start a 25 minute focus session."),
    "text_smaller": ToolSpec("text_smaller", "Make the text in front smaller."),
    "speak_selection": ToolSpec("speak_selection", "Speak the selected text."),
    "music_extra": ToolSpec(
        "music_extra",
        "Shuffle or repeat Music.",
        {"action": {"type": "string", "description": "shuffle or repeat"}},
        ("action",),
    ),
    "browser_later": ToolSpec(
        "browser_later",
        "Open a private window, reset zoom, or hard reload.",
        {"action": {"type": "string", "description": "private, reset_zoom, or hard_reload"}},
        ("action",),
    ),
    "record_stop": ToolSpec("record_stop", "Stop a screen recording."),
    "dictation_start": ToolSpec("dictation_start", "Start dictation."),
    "image_edit": ToolSpec(
        "image_edit",
        "Crop, resize, or convert the image in front.",
        {"action": {"type": "string", "description": "crop, resize, pdf, or jpeg"}},
        ("action",),
    ),
    "pdf_merge_these": ToolSpec("pdf_merge_these", "Merge the two newest PDFs."),
    "pdf_lock": ToolSpec("pdf_lock", "Save a password-protected copy of the PDF."),
    "mail_search": ToolSpec(
        "mail_search",
        "Search Mail.",
        {"query": {"type": "string"}},
        ("query",),
    ),
    "mail_mark_all": ToolSpec("mail_mark_all", "Mark unread Mail as read."),
    "note_latest": ToolSpec("note_latest", "Read the latest note."),
    "note_delete_last": ToolSpec("note_delete_last", "Delete the last note. Always confirm first."),
    "reminder_delete": ToolSpec(
        "reminder_delete",
        "Delete a reminder. Always confirm first.",
        {"query": {"type": "string"}},
        ("query",),
    ),
    "open_preview": ToolSpec("open_preview", "Open the file in front with Preview."),
    "image_translate": ToolSpec("image_translate", "Translate the text in the image in front."),
    "show_dock": ToolSpec("show_dock", "Show the Dock."),
    "show_sunny": ToolSpec("show_sunny", "Show Sunny."),
    "count_to": ToolSpec(
        "count_to",
        "Count up to a number.",
        {"n": {"type": "integer"}},
        ("n",),
    ),
    "open_place": ToolSpec(
        "open_place",
        "Open Desktop, Calculator, or Clock.",
        {"place": {"type": "string"}},
        ("place",),
    ),
    "date_ask": ToolSpec(
        "date_ask",
        "Say the date, tomorrow, or yesterday.",
        {"when": {"type": "string", "description": "today, tomorrow, or yesterday"}},
        ("when",),
    ),
    "meeting_cancel_next": ToolSpec("meeting_cancel_next", "Cancel the next meeting. Always confirm first."),
    "mail_forward": ToolSpec("mail_forward", "Open a forward draft for the email in front."),
    "mail_flag": ToolSpec("mail_flag", "Flag the email in front."),
    "tip_calc": ToolSpec(
        "tip_calc",
        "Say a 15 percent tip.",
        {"amount": {"type": "number"}},
        ("amount",),
    ),
}


def parse_later(cmd: str, raw: str = "") -> Optional[AgentIntent]:
    text = " ".join((cmd or "").strip().split())
    if not text:
        return None
    if re.match(r"^(?:what(?: is| s) my mac name|mac name|computer name|what is this mac called)$", text):
        return AgentIntent("mac_name")
    if re.match(r"^(?:how long has (?:this|the) mac been on|uptime|mac uptime)$", text):
        return AgentIntent("mac_uptime")
    if re.match(r"^(?:what(?: is| s) using memory|what(?: is| s) using the memory|memory usage|what is using memory)$", text):
        return AgentIntent("memory_users")
    if re.match(r"^(?:what usb devices are connected|usb devices|connected usb devices)$", text):
        return AgentIntent("usb_devices")
    if re.match(r"^(?:are my airpods connected|are airpods connected|airpods)$", text):
        return AgentIntent("airpods_status")
    if re.match(r"^(?:please\s+)?(?:wake|wake up)\s+(?:the\s+)?display$|^wake display$", text):
        return AgentIntent("display_wake")
    if re.match(r"^(?:please\s+)?sleep\s+(?:the\s+)?display$", text):
        return AgentIntent("display_off")
    if re.match(r"^(?:please\s+)?force quit(?: this app| the app in front)?$", text):
        return AgentIntent("force_quit")
    if re.match(r"^(?:please\s+)?(?:log out|sign out|log me out)$", text):
        return AgentIntent("log_out")
    if re.match(r"^(?:please\s+)?(?:new finder window|open a new finder window)$", text):
        return AgentIntent("finder_window")
    if re.match(r"^(?:please\s+)?(?:emoji picker|show emoji|show the emoji picker|open the emoji picker)$", text):
        return AgentIntent("emoji_picker")
    if re.match(r"^(?:please\s+)?(?:app switcher|show the app switcher|open the app switcher)$", text):
        return AgentIntent("app_switcher")
    if text in {"activity monitor", "open activity monitor"}:
        return AgentIntent("activity_monitor")
    if re.match(r"^(?:please\s+)?(?:wi fi settings|wifi settings|open wi fi settings|open wifi settings)$", text):
        return AgentIntent("wifi_settings")
    if re.match(r"^(?:recent downloads|show recent downloads|what are my recent downloads)$", text):
        return AgentIntent("downloads_recent")
    if re.match(r"^(?:please\s+)?(?:reveal downloads|reveal the downloads folder|show downloads in finder)$", text):
        return AgentIntent("downloads_reveal")
    if re.match(r"^(?:please\s+)?rename\s+(?:the\s+)?(?:latest|last)\s+download$", text):
        return AgentIntent("download_rename")
    if re.match(r"^(?:what timers are running|which timers are running|timers running)$", text):
        return AgentIntent("timer_status")
    if re.match(r"^(?:please\s+)?cancel\s+(?:the\s+|my\s+)?alarm$", text):
        return AgentIntent("alarm_cancel")
    dnd = re.match(
        r"^(?:please\s+)?(?:do not disturb|dnd)\s+for\s+(?P<n>\d+)\s+minutes?$",
        text,
    )
    if dnd:
        return AgentIntent("dnd_until", args={"when": f"{dnd.group('n')} minutes"})
    if re.match(
        r"^(?:please\s+)?(?:start\s+)?(?:a\s+)?pomodoro$|^(?:please\s+)?start\s+(?:a\s+)?focus session$|^(?:please\s+)?focus for 25 minutes$",
        text,
    ):
        return AgentIntent("pomodoro")
    if text in {"battery saver", "turn on battery saver"}:
        return AgentIntent("mac_next", args={"action": "lowpower", "value": "on"})
    if re.match(r"^(?:please\s+)?(?:take\s+)?(?:a\s+)?screenshot\s+(?:of\s+)?(?:this|the)\s+window$", text):
        return AgentIntent("screenshot_thing")
    if re.match(r"^(?:please\s+)?(?:make the text smaller|make text smaller|smaller text|decrease(?: the)? text size)$", text):
        return AgentIntent("text_smaller")
    if re.match(r"^(?:please\s+)?(?:speak|read aloud)\s+(?:the\s+)?(?:selection|selected text)$|^speak selection$", text):
        return AgentIntent("speak_selection")
    if re.match(r"^(?:what(?: is| s)? playing|what is playing|now playing)$", text):
        return AgentIntent("music_thing", args={"action": "now"})
    if re.match(r"^(?:please\s+)?(?:shuffle(?: music)?|turn on shuffle)$", text):
        return AgentIntent("music_extra", args={"action": "shuffle"})
    if re.match(r"^(?:please\s+)?(?:repeat(?: music| the song| this song)?|turn on repeat)$", text):
        return AgentIntent("music_extra", args={"action": "repeat"})
    if re.match(r"^(?:please\s+)?(?:private window|new private window|incognito(?: window)?)$", text):
        return AgentIntent("browser_later", args={"action": "private"})
    if re.match(r"^(?:please\s+)?(?:reset(?: the)? zoom|actual size)$", text):
        return AgentIntent("browser_later", args={"action": "reset_zoom"})
    if re.match(r"^(?:please\s+)?(?:hard reload|force reload|reload without cache)$", text):
        return AgentIntent("browser_later", args={"action": "hard_reload"})
    if text in {"scroll to top", "scroll to bottom"}:
        return AgentIntent("scroll_screen", args={"direction": "top" if text.endswith("top") else "bottom", "amount": "edge"})
    if re.match(r"^(?:please\s+)?start\s+(?:a\s+|the\s+)?screen recording$", text):
        return AgentIntent("screen_next", args={"action": "record"})
    if re.match(r"^(?:please\s+)?stop\s+(?:the\s+)?(?:screen\s+)?recording$", text):
        return AgentIntent("record_stop")
    if re.match(r"^(?:please\s+)?(?:start dictation|dictation|start dictating)$", text):
        return AgentIntent("dictation_start")
    if re.match(r"^(?:please\s+)?crop\s+(?:this|the|that)\s+(?:image|picture|photo)$", text):
        return AgentIntent("image_edit", args={"action": "crop"})
    if re.match(r"^(?:please\s+)?resize\s+(?:this|the|that)\s+(?:image|picture|photo)$", text):
        return AgentIntent("image_edit", args={"action": "resize"})
    if re.match(r"^(?:please\s+)?convert\s+(?:this|the|that)\s+(?:image|picture|photo)\s+to\s+(?:a\s+)?pdf$", text):
        return AgentIntent("image_edit", args={"action": "pdf"})
    if re.match(r"^(?:please\s+)?convert\s+(?:this|the|that)\s+(?:image|picture|photo)\s+to\s+(?:a\s+)?jpe?g$", text):
        return AgentIntent("image_edit", args={"action": "jpeg"})
    if re.match(r"^(?:please\s+)?(?:merge|combine)\s+(?:these|the)\s+pdfs$", text):
        return AgentIntent("pdf_merge_these")
    if re.match(r"^(?:please\s+)?(?:password protect|lock)\s+(?:this|the|that)\s+pdf$", text):
        return AgentIntent("pdf_lock")
    web = re.match(r"^(?:please\s+)?(?:search the web|google|search google)\s+(?:for\s+)?(?P<q>.+)$", text)
    if web:
        query = web.group("q").strip()
        if raw:
            query = restore_case(raw, query) or query
        return AgentIntent("browse_web", args={"browser": "Google Chrome", "site": "google", "query": query, "home_only": False})
    mail = re.match(r"^(?:please\s+)?search\s+(?:my\s+)?(?:mail|email)\s+(?:for\s+)?(?P<q>.+)$", text)
    if mail:
        query = mail.group("q").strip()
        if raw:
            query = restore_case(raw, query) or query
        return AgentIntent("mail_search", args={"query": query})
    if re.match(r"^(?:please\s+)?mark all(?: mail| emails)? as read$", text):
        return AgentIntent("mail_mark_all")
    if text in {"captions", "show captions"}:
        return AgentIntent("video_extra", args={"action": "captions"})
    if re.match(r"^(?:please\s+)?save\s+(?:the\s+)?page\s+as\s+html$", text):
        return AgentIntent("page_html")
    if re.match(r"^(?:please\s+)?make text bigger$", text):
        return AgentIntent("text_bigger")
    marked = re.match(r"^(?:please\s+)?mark\s+(?P<q>.+?)\s+as\s+done$", text)
    if marked and marked.group("q") not in {"all", "it", "this", "that"}:
        return AgentIntent("reminder_done", args={"query": marked.group("q").strip()})
    if re.match(r"^(?:please\s+)?delete\s+(?:the\s+)?last note$", text):
        return AgentIntent("note_delete_last")
    reminder = re.match(r"^(?:please\s+)?delete\s+(?:the\s+)?reminder\s+(?P<q>.+)$", text)
    if reminder:
        return AgentIntent("reminder_delete", args={"query": reminder.group("q").strip()})
    if re.match(r"^(?:please\s+)?open\s+(?:this|it|the file)?\s*with preview$|^open with preview$", text):
        return AgentIntent("open_preview")
    if re.match(r"^(?:please\s+)?translate\s+(?:this|the|that)\s+(?:image|picture|photo|screenshot)$", text):
        return AgentIntent("image_translate")
    if re.match(r"^(?:please\s+)?read\s+(?:my\s+)?(?:latest|last)\s+note$", text):
        return AgentIntent("note_latest")
    if re.match(r"^(?:please\s+)?show\s+(?:the\s+)?dock$", text):
        return AgentIntent("show_dock")
    if text in {"show sunny", "show the agent"}:
        return AgentIntent("show_sunny")
    counted = re.match(r"^(?:please\s+)?count to\s+(?P<n>\d{1,3})$", text)
    if counted:
        return AgentIntent("count_to", args={"n": int(counted.group("n"))})
    if re.match(r"^(?:please\s+)?go to\s+(?:the\s+)?desktop$", text):
        return AgentIntent("open_place", args={"place": "desktop"})
    if text in {"calculator", "open calculator"}:
        return AgentIntent("open_place", args={"place": "calculator"})
    if text in {"clock", "open clock"}:
        return AgentIntent("open_place", args={"place": "clock"})
    if re.match(r"^(?:what(?: is| s) the date|what date is it|what is the date)$", text):
        return AgentIntent("date_ask", args={"when": "today"})
    if re.match(r"^(?:what day is tomorrow|what is tomorrow)$", text):
        return AgentIntent("date_ask", args={"when": "tomorrow"})
    if re.match(r"^(?:what day was yesterday|what was yesterday)$", text):
        return AgentIntent("date_ask", args={"when": "yesterday"})
    if text in {"next meeting", "what's next meeting"}:
        now = datetime.now()
        return AgentIntent(
            "calendar_list",
            args={"start": now.isoformat(), "end": (now + timedelta(days=14)).isoformat(), "label": "next", "next_only": True},
        )
    if re.match(r"^(?:please\s+)?cancel\s+(?:the\s+|my\s+)?(?:next\s+)?meeting$", text):
        return AgentIntent("meeting_cancel_next")
    if re.match(r"^(?:please\s+)?forward\s+(?:this|the)\s+(?:email|mail)$|^forward this$", text):
        return AgentIntent("mail_forward")
    if re.match(r"^(?:please\s+)?flag\s+(?:this|the)\s+(?:email|mail)$", text):
        return AgentIntent("mail_flag")
    tip = re.match(r"^(?:please\s+)?(?:tip on|what(?: is| s) the tip on)\s+(?P<amount>\d+(?:\.\d+)?)$", text)
    if tip:
        return AgentIntent("tip_calc", args={"amount": float(tip.group("amount"))})
    return None


def later_needs_confirm(intent: AgentIntent) -> Optional[str]:
    if intent.action == "force_quit":
        return "Force quit this app?"
    if intent.action == "log_out":
        return "Log out?"
    if intent.action == "note_delete_last":
        return "Delete the last note?"
    if intent.action == "reminder_delete":
        query = str((intent.args or {}).get("query") or "that")
        return f"Delete the reminder {query}?"
    if intent.action == "meeting_cancel_next":
        return "Cancel the next meeting?"
    return None


def _testing(host: Any, flag: str) -> bool:
    return bool(os.environ.get("PYTEST_CURRENT_TEST")) and not getattr(host, flag, False)


def _osa(script: str, timeout: float = 20) -> Tuple[bool, str]:
    try:
        res = subprocess.run(["osascript", "-e", script], capture_output=True, text=True, timeout=timeout)
    except Exception:
        return False, ""
    return res.returncode == 0, (res.stdout or "").strip()


def _mac_only(verb: str) -> Optional[ToolResult]:
    if sys.platform != "darwin":
        return ToolResult(f"{verb} works on this Mac.", ok=False)
    return None


def _key(letter: str, command: bool = False, shift: bool = False, option: bool = False, control: bool = False) -> bool:
    mods = []
    if command:
        mods.append("command down")
    if shift:
        mods.append("shift down")
    if option:
        mods.append("option down")
    if control:
        mods.append("control down")
    using = " using {" + ", ".join(mods) + "}" if mods else ""
    ok, _out = _osa(f'tell application "System Events" to keystroke "{letter}"{using}')
    return ok


def _open(target: str) -> bool:
    try:
        return subprocess.run(["open", target], capture_output=True, timeout=8).returncode == 0
    except Exception:
        return False


def run_mac_name(host: Any, intent: AgentIntent, session: Any) -> ToolResult:
    override = str(getattr(host, "mac_name", "") or "")
    if override:
        said = f"This Mac is {override}."
        return ToolResult(said, speak=said)
    if os.environ.get("PYTEST_CURRENT_TEST"):
        return ToolResult("I couldn't read this Mac's name.", ok=False)
    try:
        name = subprocess.run(["scutil", "--get", "ComputerName"], capture_output=True, text=True, timeout=4).stdout.strip()
    except Exception:
        name = ""
    if not name:
        return ToolResult("I couldn't read this Mac's name.", ok=False)
    said = f"This Mac is {name}."
    return ToolResult(said, speak=said)


def run_mac_uptime(host: Any, intent: AgentIntent, session: Any) -> ToolResult:
    override = str(getattr(host, "mac_uptime", "") or "")
    if override:
        return ToolResult(override, speak=override)
    if os.environ.get("PYTEST_CURRENT_TEST"):
        return ToolResult("I couldn't read how long this Mac has been on.", ok=False)
    try:
        raw = subprocess.run(["sysctl", "-n", "kern.boottime"], capture_output=True, text=True, timeout=4).stdout
    except Exception:
        return ToolResult("I couldn't read how long this Mac has been on.", ok=False)
    match = re.search(r"sec = (\d+)", raw or "")
    if not match:
        return ToolResult("I couldn't read how long this Mac has been on.", ok=False)
    seconds = max(0, int(datetime.now().timestamp()) - int(match.group(1)))
    hours, rem = divmod(seconds, 3600)
    minutes = rem // 60
    if hours:
        said = f"This Mac has been on for {hours} hours and {minutes} minutes."
    else:
        said = f"This Mac has been on for {minutes} minutes."
    return ToolResult(said, speak=said)


def run_memory_users(host: Any, intent: AgentIntent, session: Any) -> ToolResult:
    override = str(getattr(host, "memory_text", "") or "")
    if override:
        return ToolResult(override, speak=override)
    if os.environ.get("PYTEST_CURRENT_TEST"):
        return ToolResult("I couldn't read memory use.", ok=False)
    try:
        res = subprocess.run(["ps", "-axo", "rss=,comm="], capture_output=True, text=True, timeout=6)
    except Exception:
        return ToolResult("I couldn't read memory use.", ok=False)
    rows = []
    for line in (res.stdout or "").splitlines():
        parts = line.strip().split(None, 1)
        if len(parts) != 2 or not parts[0].isdigit():
            continue
        rows.append((int(parts[0]), Path(parts[1]).name))
    rows.sort(reverse=True)
    if not rows:
        return ToolResult("I couldn't read memory use.", ok=False)
    lines = [f"{name} {rss / 1024:.0f} MB" for rss, name in rows[:5]]
    said = "Using the most memory: " + ", ".join(lines) + "."
    return ToolResult(said, speak=said)


def run_usb_devices(host: Any, intent: AgentIntent, session: Any) -> ToolResult:
    override = getattr(host, "usb_devices", None)
    if override is not None:
        names = list(override)
        said = "No USB devices are connected." if not names else "USB devices: " + ", ".join(names) + "."
        return ToolResult(said, speak=said)
    if os.environ.get("PYTEST_CURRENT_TEST"):
        return ToolResult("I couldn't read USB devices.", ok=False)
    try:
        res = subprocess.run(["system_profiler", "SPUSBDataType"], capture_output=True, text=True, timeout=12)
    except Exception:
        return ToolResult("I couldn't read USB devices.", ok=False)
    names = []
    for line in (res.stdout or "").splitlines():
        stripped = line.strip()
        if stripped.endswith(":") and not stripped.startswith("USB") and "Bus" not in stripped:
            names.append(stripped[:-1])
    names = [name for name in names if name and name not in {"USB"}][:6]
    said = "No USB devices are connected." if not names else "USB devices: " + ", ".join(names) + "."
    return ToolResult(said, speak=said)


def run_airpods_status(host: Any, intent: AgentIntent, session: Any) -> ToolResult:
    override = getattr(host, "airpods_on", None)
    if override is not None:
        said = "AirPods are connected." if override else "AirPods are not connected."
        return ToolResult(said, speak=said)
    if os.environ.get("PYTEST_CURRENT_TEST"):
        return ToolResult("I couldn't tell if AirPods are connected.", ok=False)
    try:
        res = subprocess.run(["system_profiler", "SPBluetoothDataType"], capture_output=True, text=True, timeout=12)
    except Exception:
        return ToolResult("I couldn't tell if AirPods are connected.", ok=False)
    text = res.stdout or ""
    connected = "AirPods" in text and "Connected: Yes" in text
    said = "AirPods are connected." if connected else "AirPods are not connected."
    return ToolResult(said, speak=said)


def run_display_wake(host: Any, intent: AgentIntent, session: Any) -> ToolResult:
    problem = _mac_only("Waking the display")
    if problem:
        return problem
    if _testing(host, "allow_display"):
        return ToolResult("Display awake.", speak="Display awake.")
    try:
        res = subprocess.run(["caffeinate", "-u", "-t", "2"], capture_output=True, timeout=6)
    except Exception:
        res = None
    if res is None or res.returncode != 0:
        return ToolResult("I couldn't wake the display.", ok=False)
    return ToolResult("Display awake.", speak="Display awake.")


def run_force_quit(host: Any, intent: AgentIntent, session: Any) -> ToolResult:
    problem = _mac_only("Force quit")
    if problem:
        return problem
    if _testing(host, "allow_quit"):
        return ToolResult("Force quit the app in front.", speak="Force quit.")
    ok, app = _osa('tell application "System Events" to get name of first process whose frontmost is true')
    if not ok or not app or app.lower() in {"dropsort", "python"}:
        return ToolResult("I couldn't tell which app is in front.", ok=False)
    try:
        res = subprocess.run(["killall", app], capture_output=True, text=True, timeout=6)
    except Exception:
        res = None
    if res is None or res.returncode != 0:
        return ToolResult(f"I couldn't force quit {app}.", ok=False)
    return ToolResult(f"Force quit {app}.", speak=f"Force quit {app}.")


def run_log_out(host: Any, intent: AgentIntent, session: Any) -> ToolResult:
    problem = _mac_only("Logging out")
    if problem:
        return problem
    if _testing(host, "allow_logout"):
        return ToolResult("Logged out.", speak="Logged out.")
    ok, _out = _osa('tell application "System Events" to log out')
    if not ok:
        return ToolResult("I couldn't log out.", ok=False)
    return ToolResult("Logging out.", speak="Logging out.")


def run_finder_window(host: Any, intent: AgentIntent, session: Any) -> ToolResult:
    if _testing(host, "allow_open"):
        return ToolResult("Opened a Finder window.", speak="Opened a Finder window.")
    ok, _out = _osa('tell application "Finder" to make new Finder window')
    if ok:
        _osa('tell application "Finder" to activate')
        return ToolResult("Opened a Finder window.", speak="Opened a Finder window.")
    return ToolResult("I couldn't open a Finder window.", ok=False)


def run_emoji_picker(host: Any, intent: AgentIntent, session: Any) -> ToolResult:
    if _testing(host, "allow_keys"):
        return ToolResult("Emoji picker.", speak="Emoji picker.")
    ok, _out = _osa('tell application "System Events" to keystroke space using {control down, command down}')
    if not ok:
        return ToolResult("I couldn't open the emoji picker.", ok=False)
    return ToolResult("Emoji picker.", speak="Emoji picker.")


def run_app_switcher(host: Any, intent: AgentIntent, session: Any) -> ToolResult:
    if _testing(host, "allow_keys"):
        return ToolResult("App switcher.", speak="App switcher.")
    ok, _out = _osa('tell application "System Events" to key code 48 using command down')
    if not ok:
        return ToolResult("I couldn't open the app switcher.", ok=False)
    return ToolResult("App switcher.", speak="App switcher.")


def run_activity_monitor(host: Any, intent: AgentIntent, session: Any) -> ToolResult:
    if _testing(host, "allow_open"):
        return ToolResult("Activity Monitor.", speak="Activity Monitor.")
    try:
        ok = subprocess.run(["open", "-a", "Activity Monitor"], capture_output=True, timeout=8).returncode == 0
    except Exception:
        ok = False
    return ToolResult("Activity Monitor." if ok else "I couldn't open Activity Monitor.", ok=ok, speak="Activity Monitor.")


def run_wifi_settings(host: Any, intent: AgentIntent, session: Any) -> ToolResult:
    if _testing(host, "allow_open"):
        return ToolResult("Wi-Fi settings.", speak="Wi-Fi settings.")
    if _open("x-apple.systempreferences:com.apple.wifi-settings-extension") or _open("/System/Library/PreferencePanes/Network.prefPane"):
        return ToolResult("Wi-Fi settings.", speak="Wi-Fi settings.")
    return ToolResult("I couldn't open Wi-Fi settings.", ok=False)


def _downloads(host: Any) -> Optional[Path]:
    folder = str(getattr(host, "downloads_dir", "") or "")
    if folder:
        return Path(folder)
    if os.environ.get("PYTEST_CURRENT_TEST"):
        return None
    return Path.home() / "Downloads"


def run_downloads_recent(host: Any, intent: AgentIntent, session: Any) -> ToolResult:
    folder = _downloads(host)
    if folder is None or not folder.is_dir():
        return ToolResult("I couldn't read Downloads.", ok=False)
    files = [path for path in folder.iterdir() if path.is_file()]
    files.sort(key=lambda path: path.stat().st_mtime, reverse=True)
    if not files:
        return ToolResult("Downloads is empty.", speak="Downloads is empty.")
    names = [path.name for path in files[:5]]
    said = "Recent downloads: " + ", ".join(names) + "."
    return ToolResult(said, speak=said)


def run_downloads_reveal(host: Any, intent: AgentIntent, session: Any) -> ToolResult:
    folder = _downloads(host)
    if folder is None:
        return ToolResult("I couldn't find Downloads.", ok=False)
    if _testing(host, "allow_open"):
        return ToolResult("Downloads is open.", speak="Downloads is open.")
    if not _open(str(folder)):
        return ToolResult("I couldn't reveal Downloads.", ok=False)
    return ToolResult("Downloads is open.", speak="Downloads is open.")


def _latest_download(host: Any) -> Optional[Path]:
    folder = _downloads(host)
    if folder is None or not folder.is_dir():
        return None
    files = [path for path in folder.iterdir() if path.is_file()]
    if not files:
        return None
    return max(files, key=lambda path: path.stat().st_mtime)


def run_download_rename(host: Any, intent: AgentIntent, session: Any) -> ToolResult:
    path = _latest_download(host)
    if path is None:
        return ToolResult("I couldn't find a recent download.", ok=False)
    if session is not None:
        session.last_paths = [path]
    said = f"The latest download is {path.name}. Say rename this file to a new name."
    return ToolResult(said, speak=said, suggestions=[("Where is it", "where is this file")])


def run_alarm_cancel(host: Any, intent: AgentIntent, session: Any) -> ToolResult:
    from dropsort.agent.life_backends import get_backend

    if os.environ.get("PYTEST_CURRENT_TEST") and getattr(host, "life_backend", None) is None:
        return ToolResult("I couldn't read alarms.", ok=False)
    try:
        backend = get_backend(host)
        items = backend.list_reminders(None, None)
    except Exception:
        return ToolResult("I couldn't read alarms.", ok=False)
    alarms = [item for item in items if (item.title or "").strip().lower() == "alarm"]
    if not alarms:
        return ToolResult("There is no alarm to cancel.", ok=False, speak="There is no alarm to cancel.")
    try:
        for item in alarms:
            backend.delete_reminder(item.id)
    except Exception:
        return ToolResult("I couldn't cancel the alarm.", ok=False)
    said = "Cancelled the alarm."
    return ToolResult(said, speak=said)


def run_pomodoro(host: Any, intent: AgentIntent, session: Any) -> ToolResult:
    from dropsort.agent.tools_extra import run_dnd_until
    from dropsort.agent.tools_life import run_timer_start

    timer = run_timer_start(host, AgentIntent("timer_start", args={"seconds": 25 * 60, "label": "Pomodoro"}), session)
    quiet = run_dnd_until(host, AgentIntent("dnd_until", args={"when": "25 minutes"}), session)
    if not timer.ok:
        return timer
    said = "Pomodoro started. 25 minutes, and Do Not Disturb is on."
    if not quiet.ok:
        said = "Pomodoro started. 25 minutes."
    return ToolResult(said, speak=said)


def run_text_smaller(host: Any, intent: AgentIntent, session: Any) -> ToolResult:
    if _testing(host, "allow_keys"):
        return ToolResult("Made the text smaller.", speak="Made the text smaller.")
    ok, _out = _osa('tell application "System Events" to keystroke "-" using command down')
    if not ok:
        return ToolResult("I couldn't make the text smaller.", ok=False)
    return ToolResult("Made the text smaller.", speak="Made the text smaller.")


def run_speak_selection(host: Any, intent: AgentIntent, session: Any) -> ToolResult:
    text = str(getattr(host, "selection_text", "") or "")
    if not text and not os.environ.get("PYTEST_CURRENT_TEST"):
        from dropsort.agent.tools_next import _read_selection

        read = _read_selection()
        text = read.reply if read.ok else ""
    if not text:
        return ToolResult("Select some text first.", ok=False)
    return ToolResult(text, speak=text)


def run_music_extra(host: Any, intent: AgentIntent, session: Any) -> ToolResult:
    problem = _mac_only("Music")
    if problem:
        return problem
    action = str((intent.args or {}).get("action") or "shuffle")
    if _testing(host, "allow_music"):
        said = "Shuffle is on." if action == "shuffle" else "Repeat is on."
        return ToolResult(said, speak=said)
    script = 'tell application "Music" to set shuffle enabled to true' if action == "shuffle" else 'tell application "Music" to set song repeat to all'
    ok, _out = _osa(script)
    if not ok:
        return ToolResult("Music didn't respond.", ok=False)
    said = "Shuffle is on." if action == "shuffle" else "Repeat is on."
    return ToolResult(said, speak=said)


def run_browser_later(host: Any, intent: AgentIntent, session: Any) -> ToolResult:
    problem = _mac_only("That browser action")
    if problem:
        return problem
    action = str((intent.args or {}).get("action") or "")
    if _testing(host, "allow_browser"):
        said = {"private": "Private window.", "reset_zoom": "Zoom reset.", "hard_reload": "Reloaded."}.get(action, "Done.")
        return ToolResult(said, speak=said)
    if action == "private":
        ok = _key("n", command=True, shift=True)
        said = "Private window."
    elif action == "reset_zoom":
        ok = _key("0", command=True)
        said = "Zoom reset."
    else:
        ok = _key("r", command=True, shift=True)
        said = "Reloaded."
    if not ok:
        return ToolResult("That browser action didn't work.", ok=False)
    return ToolResult(said, speak=said)


def run_record_stop(host: Any, intent: AgentIntent, session: Any) -> ToolResult:
    problem = _mac_only("Stopping the recording")
    if problem:
        return problem
    if _testing(host, "allow_record"):
        return ToolResult("Stopped the recording.", speak="Stopped the recording.")
    try:
        res = subprocess.run(["killall", "screencapture"], capture_output=True, text=True, timeout=6)
    except Exception:
        res = None
    if res is None or res.returncode != 0:
        return ToolResult("Nothing is recording.", ok=False, speak="Nothing is recording.")
    return ToolResult("Stopped the recording.", speak="Stopped the recording.")


def run_dictation_start(host: Any, intent: AgentIntent, session: Any) -> ToolResult:
    problem = _mac_only("Dictation")
    if problem:
        return problem
    if _testing(host, "allow_keys"):
        return ToolResult("Dictation is on.", speak="Dictation is on.")
    ok, _out = _osa(
        'tell application "System Events"\n'
        "  key code 63\n"
        "  delay 0.1\n"
        "  key code 63\n"
        "end tell"
    )
    if not ok:
        return ToolResult("I couldn't start dictation.", ok=False)
    return ToolResult("Dictation is on.", speak="Dictation is on.")


def _image(host: Any, session: Any) -> Optional[Path]:
    from dropsort.agent.tools_step import _image as find_image

    return find_image(host, session)


def run_image_edit(host: Any, intent: AgentIntent, session: Any) -> ToolResult:
    path = _image(host, session)
    if path is None:
        return ToolResult("I couldn't find an image.", ok=False)
    action = str((intent.args or {}).get("action") or "")
    try:
        from PIL import Image

        with Image.open(path) as image:
            image = image.convert("RGB") if action in {"pdf", "jpeg"} else image.copy()
            if action == "crop":
                width, height = image.size
                side = min(width, height)
                left = (width - side) // 2
                top = (height - side) // 2
                image = image.crop((left, top, left + side, top + side))
                dest = path.with_name(f"{path.stem} cropped{path.suffix}")
                image.save(dest)
            elif action == "resize":
                image = image.resize((max(1, image.size[0] // 2), max(1, image.size[1] // 2)))
                dest = path.with_name(f"{path.stem} smaller{path.suffix}")
                image.save(dest)
            elif action == "jpeg":
                dest = path.with_suffix(".jpg")
                image.save(dest, "JPEG")
            else:
                dest = path.with_suffix(".pdf")
                image.save(dest, "PDF")
    except Exception:
        return ToolResult("I couldn't change that image.", ok=False)
    said = f"Saved {dest.name}."
    return ToolResult(said, speak=said)


def run_pdf_merge_these(host: Any, intent: AgentIntent, session: Any) -> ToolResult:
    folder = _downloads(host)
    pdfs = []
    for raw in list(getattr(session, "last_paths", []) or []):
        path = Path(raw)
        if path.suffix.lower() == ".pdf" and path.is_file():
            pdfs.append(path)
    if len(pdfs) < 2 and folder is not None and folder.is_dir():
        found = [path for path in folder.iterdir() if path.suffix.lower() == ".pdf" and path.is_file()]
        found.sort(key=lambda path: path.stat().st_mtime, reverse=True)
        pdfs = found[:2]
    if len(pdfs) < 2:
        return ToolResult("I need two PDFs to merge.", ok=False)
    left, right = pdfs[0], pdfs[1]
    dest = left.with_name(f"{left.stem} and {right.stem}.pdf")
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
    said = f"Merged them into {dest.name}."
    return ToolResult(said, speak=said)


def run_pdf_lock(host: Any, intent: AgentIntent, session: Any) -> ToolResult:
    from dropsort.agent.tools_more import _pdf_for_request

    path = _pdf_for_request(host, session, "")
    if path is None:
        from dropsort.agent.tools_batch import _target_file

        found = _target_file(host, session, "")
        if found is not None and found.suffix.lower() == ".pdf":
            path = found
    if path is None:
        return ToolResult("I couldn't find a PDF to protect.", ok=False)
    alphabet = string.ascii_letters + string.digits
    password = "".join(secrets.choice(alphabet) for _ in range(10))
    dest = path.with_name(f"{path.stem} locked.pdf")
    try:
        from pypdf import PdfReader, PdfWriter

        reader = PdfReader(str(path))
        writer = PdfWriter()
        for page in reader.pages:
            writer.add_page(page)
        writer.encrypt(password)
        with dest.open("wb") as handle:
            writer.write(handle)
    except Exception:
        return ToolResult("I couldn't password protect that PDF.", ok=False)
    said = f"Saved {dest.name}. The password is {password}."
    return ToolResult(said, speak=f"Saved a password protected copy as {dest.name}.")


def run_mail_search(host: Any, intent: AgentIntent, session: Any) -> ToolResult:
    query = str((intent.args or {}).get("query") or "").strip()
    override = getattr(host, "mail_hits", None)
    if override is not None:
        hits = list(override)
        said = "No mail matched." if not hits else "Mail: " + ", ".join(hits[:5]) + "."
        return ToolResult(said, speak=said)
    if os.environ.get("PYTEST_CURRENT_TEST"):
        return ToolResult("I couldn't search Mail.", ok=False)
    safe = query.replace('"', "")
    ok, found = _osa(
        'tell application "Mail"\n'
        '  set out to ""\n'
        f'  set msgs to (messages of inbox whose subject contains "{safe}" or content contains "{safe}")\n'
        "  set n to count of msgs\n"
        "  if n > 5 then set n to 5\n"
        "  repeat with i from 1 to n\n"
        "    set out to out & subject of item i of msgs & linefeed\n"
        "  end repeat\n"
        "  return out\n"
        "end tell",
        timeout=25,
    )
    if not ok:
        return ToolResult("I couldn't search Mail.", ok=False)
    lines = [line.strip() for line in (found or "").splitlines() if line.strip()]
    said = "No mail matched." if not lines else "Mail: " + ", ".join(lines) + "."
    return ToolResult(said, speak=said)


def run_mail_mark_all(host: Any, intent: AgentIntent, session: Any) -> ToolResult:
    if _testing(host, "allow_mail"):
        return ToolResult("Marked unread mail as read.", speak="Marked unread mail as read.")
    ok, _out = _osa('tell application "Mail" to set read status of (every message of inbox whose read status is false) to true')
    if not ok:
        return ToolResult("I couldn't mark Mail as read.", ok=False)
    return ToolResult("Marked unread mail as read.", speak="Marked unread mail as read.")


def _life(host: Any):
    if os.environ.get("PYTEST_CURRENT_TEST") and getattr(host, "life_backend", None) is None:
        return None
    from dropsort.agent.life_backends import get_backend

    return get_backend(host)


def run_note_latest(host: Any, intent: AgentIntent, session: Any) -> ToolResult:
    backend = _life(host)
    if backend is None:
        return ToolResult("I couldn't read Notes.", ok=False)
    try:
        notes = backend.find_notes("")
    except Exception:
        notes = []
    if not notes and not os.environ.get("PYTEST_CURRENT_TEST"):
        ok, text = _osa(
            'tell application "Notes"\n'
            "  if (count of notes) is 0 then return \"\"\n"
            "  set n to note 1\n"
            "  return (name of n) & linefeed & (plaintext of n)\n"
            "end tell"
        )
        if ok and text:
            return ToolResult(text, speak=text.splitlines()[0])
    if not notes:
        return ToolResult("There is no note to read.", ok=False)
    note = notes[0]
    body = note.notes or note.title
    said = f"{note.title}\n{body}".strip()
    return ToolResult(said, speak=note.title)


def run_note_delete_last(host: Any, intent: AgentIntent, session: Any) -> ToolResult:
    backend = _life(host)
    if backend is None:
        return ToolResult("I couldn't read Notes.", ok=False)
    try:
        notes = backend.find_notes("")
    except Exception:
        notes = []
    note_id = notes[0].id if notes else ""
    title = notes[0].title if notes else "the last note"
    if not note_id and not os.environ.get("PYTEST_CURRENT_TEST"):
        ok, found = _osa('tell application "Notes" to if (count of notes) > 0 then get id of note 1')
        note_id = found if ok else ""
    if not note_id:
        return ToolResult("There is no note to delete.", ok=False)
    try:
        backend.delete_note(note_id)
    except Exception:
        return ToolResult("I couldn't delete that note.", ok=False)
    said = f"Deleted {title}."
    return ToolResult(said, speak=said)


def run_reminder_delete(host: Any, intent: AgentIntent, session: Any) -> ToolResult:
    query = str((intent.args or {}).get("query") or "").strip().lower()
    backend = _life(host)
    if backend is None or not query:
        return ToolResult("Which reminder should I delete?", ok=False)
    try:
        items = backend.list_reminders(None, None)
    except Exception:
        return ToolResult("I couldn't read Reminders.", ok=False)
    matches = [item for item in items if query in (item.title or "").lower()]
    if not matches:
        return ToolResult(f"I couldn't find a reminder about {query}.", ok=False)
    try:
        backend.delete_reminder(matches[0].id)
    except Exception:
        return ToolResult("I couldn't delete that reminder.", ok=False)
    said = f"Deleted the reminder {matches[0].title}."
    return ToolResult(said, speak=said)


def run_open_preview(host: Any, intent: AgentIntent, session: Any) -> ToolResult:
    from dropsort.agent.tools_batch import _target_file

    path = _target_file(host, session, "")
    if path is None:
        return ToolResult("I couldn't find a file to open.", ok=False)
    if _testing(host, "allow_open"):
        return ToolResult(f"Opened {path.name} in Preview.", speak="Opened in Preview.")
    try:
        ok = subprocess.run(["open", "-a", "Preview", str(path)], capture_output=True, timeout=8).returncode == 0
    except Exception:
        ok = False
    if not ok:
        return ToolResult("I couldn't open that file in Preview.", ok=False)
    return ToolResult(f"Opened {path.name} in Preview.", speak="Opened in Preview.")


def run_image_translate(host: Any, intent: AgentIntent, session: Any) -> ToolResult:
    from dropsort.agent.tools_more import _ask_model, clean_summary_text, run_image_read

    read = run_image_read(host, AgentIntent("image_read", args={"action": "read", "request": "read this image"}), session)
    if not read.ok:
        return read
    text = read.reply.split("\n", 1)[-1].strip()
    if not text:
        return ToolResult("I couldn't read text in that image.", ok=False)
    answer = _ask_model(host, f"Translate this into English. Reply with only the translation.\n\n{text}", predict=120)
    if not answer:
        return ToolResult("I couldn't translate that image.", ok=False)
    answer = clean_summary_text(answer)
    return ToolResult(answer, speak=answer)


def run_show_dock(host: Any, intent: AgentIntent, session: Any) -> ToolResult:
    if _testing(host, "allow_dock"):
        return ToolResult("The Dock is showing.", speak="The Dock is showing.")
    try:
        subprocess.run(["defaults", "write", "com.apple.dock", "autohide", "-bool", "false"], capture_output=True, timeout=4)
        subprocess.run(["killall", "Dock"], capture_output=True, timeout=4)
    except Exception:
        return ToolResult("I couldn't show the Dock.", ok=False)
    return ToolResult("The Dock is showing.", speak="The Dock is showing.")


def run_show_sunny(host: Any, intent: AgentIntent, session: Any) -> ToolResult:
    shower = getattr(host, "show_sunny", None)
    if callable(shower):
        shower()
    return ToolResult("Sunny is here.", speak="Sunny is here.")


def run_count_to(host: Any, intent: AgentIntent, session: Any) -> ToolResult:
    try:
        count = int((intent.args or {}).get("n") or 0)
    except (TypeError, ValueError):
        count = 0
    if count < 1 or count > 30:
        return ToolResult("Count to a number from 1 to 30.", ok=False)
    said = ", ".join(str(n) for n in range(1, count + 1)) + "."
    return ToolResult(said, speak=said)


def run_open_place(host: Any, intent: AgentIntent, session: Any) -> ToolResult:
    place = str((intent.args or {}).get("place") or "")
    if _testing(host, "allow_open"):
        said = {"desktop": "Desktop.", "calculator": "Calculator.", "clock": "Clock."}.get(place, "Opened.")
        return ToolResult(said, speak=said)
    if place == "desktop":
        ok = _open(str(Path.home() / "Desktop"))
        said = "Desktop."
    elif place == "calculator":
        try:
            ok = subprocess.run(["open", "-a", "Calculator"], capture_output=True, timeout=8).returncode == 0
        except Exception:
            ok = False
        said = "Calculator."
    else:
        try:
            ok = subprocess.run(["open", "-a", "Clock"], capture_output=True, timeout=8).returncode == 0
        except Exception:
            ok = False
        said = "Clock."
    if not ok:
        return ToolResult(f"I couldn't open {place}.", ok=False)
    return ToolResult(said, speak=said)


def run_date_ask(host: Any, intent: AgentIntent, session: Any) -> ToolResult:
    when = str((intent.args or {}).get("when") or "today")
    day = datetime.now().date()
    if when == "tomorrow":
        day = day + timedelta(days=1)
    elif when == "yesterday":
        day = day - timedelta(days=1)
    said = day.strftime("%A, %B %-d.")
    return ToolResult(said, speak=said)


def run_meeting_cancel_next(host: Any, intent: AgentIntent, session: Any) -> ToolResult:
    backend = _life(host)
    if backend is None:
        return ToolResult("I couldn't read the calendar.", ok=False)
    now = datetime.now()
    try:
        events = backend.list_events(now, now + timedelta(days=14))
    except Exception:
        return ToolResult("I couldn't read the calendar.", ok=False)
    upcoming = [event for event in events if getattr(event, "at", None) and event.at >= now]
    if not upcoming:
        return ToolResult("There is no upcoming meeting to cancel.", ok=False)
    event = upcoming[0]
    try:
        backend.delete_event(event.id)
    except Exception:
        return ToolResult(f"I couldn't cancel {event.title}.", ok=False)
    said = f"Cancelled {event.title}."
    return ToolResult(said, speak=said)


def run_mail_forward(host: Any, intent: AgentIntent, session: Any) -> ToolResult:
    if _testing(host, "allow_mail"):
        return ToolResult("Forward draft ready in Mail. I haven't sent it.", speak="The forward is ready. I haven't sent it.")
    ok, _out = _osa(
        'tell application "Mail"\n'
        "  set chosen to missing value\n"
        "  try\n"
        "    set chosen to item 1 of (get selection)\n"
        "  end try\n"
        "  if chosen is missing value then error \"none\"\n"
        "  forward chosen with opening window\n"
        "end tell"
    )
    if not ok:
        return ToolResult("I couldn't open a forward in Mail.", ok=False)
    return ToolResult("Forward draft ready in Mail. I haven't sent it.", speak="The forward is ready. I haven't sent it.")


def run_mail_flag(host: Any, intent: AgentIntent, session: Any) -> ToolResult:
    if _testing(host, "allow_mail"):
        return ToolResult("Flagged the email.", speak="Flagged.")
    ok, _out = _osa(
        'tell application "Mail"\n'
        "  set chosen to missing value\n"
        "  try\n"
        "    set chosen to item 1 of (get selection)\n"
        "  end try\n"
        "  if chosen is missing value then error \"none\"\n"
        "  set flagged status of chosen to true\n"
        "end tell"
    )
    if not ok:
        return ToolResult("I couldn't flag that email.", ok=False)
    return ToolResult("Flagged the email.", speak="Flagged.")


def run_tip_calc(host: Any, intent: AgentIntent, session: Any) -> ToolResult:
    try:
        amount = float((intent.args or {}).get("amount"))
    except (TypeError, ValueError):
        return ToolResult("What amount should I tip on?", ok=False)
    tip = amount * 0.15
    said = f"A 15% tip on {amount:g} is {tip:.2f}."
    return ToolResult(said, speak=said)


HANDLERS_LATER = {
    "mac_name": run_mac_name,
    "mac_uptime": run_mac_uptime,
    "memory_users": run_memory_users,
    "usb_devices": run_usb_devices,
    "airpods_status": run_airpods_status,
    "display_wake": run_display_wake,
    "force_quit": run_force_quit,
    "log_out": run_log_out,
    "finder_window": run_finder_window,
    "emoji_picker": run_emoji_picker,
    "app_switcher": run_app_switcher,
    "activity_monitor": run_activity_monitor,
    "wifi_settings": run_wifi_settings,
    "downloads_recent": run_downloads_recent,
    "downloads_reveal": run_downloads_reveal,
    "download_rename": run_download_rename,
    "alarm_cancel": run_alarm_cancel,
    "pomodoro": run_pomodoro,
    "text_smaller": run_text_smaller,
    "speak_selection": run_speak_selection,
    "music_extra": run_music_extra,
    "browser_later": run_browser_later,
    "record_stop": run_record_stop,
    "dictation_start": run_dictation_start,
    "image_edit": run_image_edit,
    "pdf_merge_these": run_pdf_merge_these,
    "pdf_lock": run_pdf_lock,
    "mail_search": run_mail_search,
    "mail_mark_all": run_mail_mark_all,
    "note_latest": run_note_latest,
    "note_delete_last": run_note_delete_last,
    "reminder_delete": run_reminder_delete,
    "open_preview": run_open_preview,
    "image_translate": run_image_translate,
    "show_dock": run_show_dock,
    "show_sunny": run_show_sunny,
    "count_to": run_count_to,
    "open_place": run_open_place,
    "date_ask": run_date_ask,
    "meeting_cancel_next": run_meeting_cancel_next,
    "mail_forward": run_mail_forward,
    "mail_flag": run_mail_flag,
    "tip_calc": run_tip_calc,
}
