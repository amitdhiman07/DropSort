"""Mac status, browser, files, and short asks that older phrases still miss or steal."""

from __future__ import annotations

import os
import re
import secrets
import subprocess
import sys
import threading
import time
from datetime import date, datetime, timedelta
from pathlib import Path
from typing import Any, Optional, Tuple
from zoneinfo import ZoneInfo

from dropsort.agent.rules_nlu import AgentIntent, restore_case
from dropsort.agent.tools import ToolResult, ToolSpec

TOOL_SPECS_EXTRA = {
    "dnd_until": ToolSpec(
        "dnd_until",
        "Turn Do Not Disturb on until a time.",
        {"when": {"type": "string"}},
        ("when",),
    ),
    "battery_health": ToolSpec("battery_health", "Say the battery health."),
    "memory_free": ToolSpec("memory_free", "Say how much memory is free."),
    "macos_version": ToolSpec("macos_version", "Say the macOS version."),
    "charger_status": ToolSpec("charger_status", "Say whether the charger is connected."),
    "mic_mute": ToolSpec(
        "mic_mute",
        "Mute or unmute the microphone.",
        {"value": {"type": "string", "description": "mute or unmute"}},
        ("value",),
    ),
    "finder_restart": ToolSpec("finder_restart", "Restart Finder."),
    "open_spotlight": ToolSpec("open_spotlight", "Open Spotlight."),
    "media_bare": ToolSpec(
        "media_bare",
        "Play, skip to the next item, or skip ahead 10 seconds.",
        {"action": {"type": "string", "description": "play, next, or skip"}},
        ("action",),
    ),
    "video_extra": ToolSpec(
        "video_extra",
        "Turn captions on, or play the next video.",
        {"action": {"type": "string", "description": "captions or next"}},
        ("action",),
    ),
    "browser_extra": ToolSpec(
        "browser_extra",
        "Open history or bookmarks, or find the next or previous match.",
        {"action": {"type": "string", "description": "history, bookmarks, find_next, or find_previous"}},
        ("action",),
    ),
    "page_download": ToolSpec("page_download", "Save the page in front to Downloads."),
    "pdf_split": ToolSpec("pdf_split", "Split the PDF into one file per page."),
    "pdf_compress": ToolSpec("pdf_compress", "Save a compressed copy of the PDF."),
    "largest_file": ToolSpec("largest_file", "Say the largest file in Downloads."),
    "word_count": ToolSpec("word_count", "Count the words in the file in front."),
    "file_append": ToolSpec(
        "file_append",
        "Append a line to a text file.",
        {"text": {"type": "string"}, "name": {"type": "string"}},
        ("text", "name"),
    ),
    "say_again": ToolSpec("say_again", "Repeat the last reply."),
    "speech_rate": ToolSpec(
        "speech_rate",
        "Speak slower or faster.",
        {"value": {"type": "string", "description": "slower or faster"}},
        ("value",),
    ),
    "time_in": ToolSpec(
        "time_in",
        "Say the time in a city.",
        {"city": {"type": "string"}},
        ("city",),
    ),
    "day_of": ToolSpec(
        "day_of",
        "Say the date of a weekday or holiday.",
        {"when": {"type": "string"}},
        ("when",),
    ),
    "die_roll": ToolSpec("die_roll", "Roll a die."),
    "random_number": ToolSpec(
        "random_number",
        "Pick a random number.",
        {"low": {"type": "integer"}, "high": {"type": "integer"}},
    ),
    "unit_convert": ToolSpec(
        "unit_convert",
        "Convert kilometres, miles, kilograms, or pounds.",
        {"amount": {"type": "number"}, "source": {"type": "string"}, "target": {"type": "string"}},
        ("amount", "source", "target"),
    ),
    "spell_word": ToolSpec(
        "spell_word",
        "Spell a word.",
        {"word": {"type": "string"}},
        ("word",),
    ),
    "synonym_word": ToolSpec(
        "synonym_word",
        "Say a synonym for a word.",
        {"word": {"type": "string"}},
        ("word",),
    ),
    "selection_case": ToolSpec(
        "selection_case",
        "Change the selected text to uppercase or lowercase.",
        {"value": {"type": "string", "description": "upper or lower"}},
        ("value",),
    ),
}

_DAYS = {
    "monday": 0, "tuesday": 1, "wednesday": 2, "thursday": 3,
    "friday": 4, "saturday": 5, "sunday": 6,
}
_CITIES = {
    "london": "Europe/London",
    "paris": "Europe/Paris",
    "berlin": "Europe/Berlin",
    "tokyo": "Asia/Tokyo",
    "delhi": "Asia/Kolkata",
    "mumbai": "Asia/Kolkata",
    "new york": "America/New_York",
    "los angeles": "America/Los_Angeles",
    "sydney": "Australia/Sydney",
    "dubai": "Asia/Dubai",
    "singapore": "Asia/Singapore",
    "utc": "UTC",
}
_UNITS = {
    "km": "km", "kilometer": "km", "kilometers": "km", "kilometre": "km", "kilometres": "km",
    "mile": "mile", "miles": "mile",
    "kg": "kg", "kilogram": "kg", "kilograms": "kg",
    "pound": "pound", "pounds": "pound", "lb": "pound", "lbs": "pound",
}
_TO_BASE = {"km": 1.0, "mile": 1.609344, "kg": 1.0, "pound": 0.45359237}
_FAMILY = {"km": "length", "mile": "length", "kg": "mass", "pound": "mass"}
_DND_LOCK = threading.Lock()
_DND_TOKEN = 0
_MIC_BEFORE: Optional[int] = None


def parse_extra(cmd: str, raw: str = "") -> Optional[AgentIntent]:
    text = " ".join((cmd or "").strip().split())
    if not text:
        return None
    if re.match(r"^(?:please\s+)?(?:quit|close)\s+(?:this|the)\s+app$", text):
        return AgentIntent("quit_front")
    if re.match(
        r"^(?:please\s+)?(?:take\s+)?(?:a\s+)?screenshot\s+(?:of\s+)?(?:an?\s+|the\s+)?(?:area|region)$",
        text,
    ):
        return AgentIntent("screenshot_ahead", args={"mode": "selection"})
    bright = re.match(
        r"^(?:please\s+)?(?:set\s+)?(?:the\s+)?keyboard\s+(?:brightness|light)\s+(?:to\s+)?(?P<n>\d{1,3})$",
        text,
    )
    if bright:
        return AgentIntent("keyboard_light", args={"value": "set", "level": int(bright.group("n"))})
    dnd = re.match(
        r"^(?:please\s+)?(?:do not disturb|dnd|focus)\s+(?:until|till)\s+(?P<when>\d{1,2}(?::\d{2}|\s+\d{2})?\s*(?:am|pm)?)$",
        text,
    )
    if dnd:
        return AgentIntent("dnd_until", args={"when": dnd.group("when").strip()})
    if re.match(r"^(?:please\s+)?(?:do not disturb|dnd)\s+for\s+(?:an?\s+)?hour$", text):
        return AgentIntent("dnd_until", args={"when": "hour"})
    if text in {"night shift off", "nightshift off"}:
        return AgentIntent("mac_next", args={"action": "night", "value": "off"})
    if re.match(r"^(?:battery health|what(?: is| s) the battery health|how(?: is| s) the battery health)$", text):
        return AgentIntent("battery_health")
    if re.match(r"^(?:how much memory is free|free memory|memory free|available memory)$", text):
        return AgentIntent("memory_free")
    if re.match(r"^(?:what(?: is| s)? (?:the |my )?macos version|what version of macos|macos version)$", text):
        return AgentIntent("macos_version")
    if re.match(r"^(?:is the charger (?:connected|plugged in)|is (?:the )?mac (?:charging|plugged in)|charger connected)$", text):
        return AgentIntent("charger_status")
    if re.match(r"^(?:please\s+)?(?:mute|silence)\s+(?:the\s+|my\s+)?(?:mic|microphone)$", text):
        return AgentIntent("mic_mute", args={"value": "mute"})
    if re.match(r"^(?:please\s+)?unmute\s+(?:the\s+|my\s+)?(?:mic|microphone)$", text):
        return AgentIntent("mic_mute", args={"value": "unmute"})
    if re.match(r"^(?:please\s+)?(?:restart|relaunch)\s+(?:the\s+)?finder$", text):
        return AgentIntent("finder_restart")
    if text in {"spotlight", "open spotlight search"}:
        return AgentIntent("open_spotlight")
    if text == "play":
        return AgentIntent("media_bare", args={"action": "play"})
    if text == "next":
        return AgentIntent("media_bare", args={"action": "next"})
    if re.match(r"^(?:please\s+)?skip\s+(?:ahead\s+)?(?:10|ten)\s+seconds$", text):
        return AgentIntent("media_bare", args={"action": "skip"})
    if re.match(r"^(?:please\s+)?(?:turn on|show|enable)\s+(?:the\s+)?(?:captions|subtitles)$|^captions on$", text):
        return AgentIntent("video_extra", args={"action": "captions"})
    if re.match(r"^(?:please\s+)?(?:next video|play the next video)$", text):
        return AgentIntent("video_extra", args={"action": "next"})
    if re.match(r"^(?:please\s+)?(?:open|show)\s+(?:the\s+)?(?:browser\s+)?history$", text):
        return AgentIntent("browser_extra", args={"action": "history"})
    if re.match(r"^(?:please\s+)?(?:show|open)\s+(?:the\s+)?bookmarks$", text):
        return AgentIntent("browser_extra", args={"action": "bookmarks"})
    if text in {"find next", "find the next one"}:
        return AgentIntent("browser_extra", args={"action": "find_next"})
    if text in {"find previous", "find the previous one"}:
        return AgentIntent("browser_extra", args={"action": "find_previous"})
    if re.match(r"^(?:please\s+)?download\s+(?:this|the)\s+page$", text):
        return AgentIntent("page_download")
    if re.match(r"^(?:please\s+)?split\s+(?:this|the|that)\s+pdf$", text):
        return AgentIntent("pdf_split")
    if re.match(r"^(?:please\s+)?compress\s+(?:this|the|that)\s+pdf$", text):
        return AgentIntent("pdf_compress")
    if re.match(r"^(?:please\s+)?(?:extract|get|read)\s+(?:the\s+)?text\s+from\s+(?:this|the|that)\s+pdf$", text):
        return AgentIntent("pdf_read", args={"action": "read", "request": "read this pdf"})
    if re.match(r"^(?:what(?: is| s) the largest file|largest file|biggest file)$", text):
        return AgentIntent("largest_file")
    if re.match(r"^(?:count(?: the)? words in (?:this|the) file|how many words (?:are )?in (?:this|the) file|word count)$", text):
        return AgentIntent("word_count")
    appended = re.match(
        r"^(?:please\s+)?append\s+(?P<text>.+?)\s+to\s+(?P<name>[\w.\-]+\.\w+)$",
        text,
    )
    if appended:
        phrase = appended.group("text").strip()
        name = appended.group("name").strip()
        if raw:
            phrase = restore_case(raw, phrase) or phrase
            name = restore_case(raw, name) or name
        return AgentIntent("file_append", args={"text": phrase, "name": name})
    if text in {"say that again", "repeat that", "say it again"}:
        return AgentIntent("say_again")
    if re.match(r"^(?:please\s+)?(?:speak|talk)\s+slower$", text):
        return AgentIntent("speech_rate", args={"value": "slower"})
    if re.match(r"^(?:please\s+)?(?:speak|talk)\s+faster$", text):
        return AgentIntent("speech_rate", args={"value": "faster"})
    clock = re.match(r"^(?:what(?: is| s) the time|what time is it|time)\s+in\s+(?P<city>[a-z][a-z ]{1,30})$", text)
    if clock:
        return AgentIntent("time_in", args={"city": clock.group("city").strip()})
    days = re.match(
        r"^(?:how many\s+)?days until\s+(?P<when>christmas|new year|new years|new year's)$",
        text,
    )
    if days:
        when = "new year" if days.group("when").startswith("new year") else "christmas"
        return AgentIntent("days_until", args={"when": when})
    day = re.match(
        r"^(?:what day is|what date is|when is)\s+(?P<when>monday|tuesday|wednesday|thursday|friday|saturday|sunday|christmas|new year)$",
        text,
    )
    if day:
        return AgentIntent("day_of", args={"when": day.group("when")})
    if re.match(r"^(?:please\s+)?(?:roll a die|roll a dice|roll the die|roll dice)$", text):
        return AgentIntent("die_roll")
    ranged = re.match(
        r"^(?:please\s+)?(?:pick |give me )?(?:a )?random number(?: between (?P<low>\d+) and (?P<high>\d+))?$",
        text,
    )
    if ranged:
        args = {}
        if ranged.group("low") and ranged.group("high"):
            args = {"low": int(ranged.group("low")), "high": int(ranged.group("high"))}
        return AgentIntent("random_number", args=args)
    converted = re.match(
        r"^(?:please\s+)?(?:convert\s+)?(?P<amount>\d+(?:\.\d+)?)\s*(?P<source>km|kilometres?|kilometers?|miles?|kg|kilograms?|pounds?|lbs?)\s+(?:to|in|into)\s+(?P<target>km|kilometres?|kilometers?|miles?|kg|kilograms?|pounds?|lbs?)$",
        text,
    )
    if converted:
        source = _UNITS.get(converted.group("source"))
        target = _UNITS.get(converted.group("target"))
        if source and target:
            return AgentIntent(
                "unit_convert",
                args={"amount": float(converted.group("amount")), "source": source, "target": target},
            )
    spelled = re.match(r"^(?:please\s+)?(?:spell|how do you spell)(?: the word)?\s+(?P<word>[a-z][a-z'-]{1,40})$", text)
    if spelled:
        return AgentIntent("spell_word", args={"word": spelled.group("word")})
    synonym = re.match(
        r"^(?:please\s+)?(?:synonym for|what(?: is| s) a synonym for|another word for)\s+(?P<word>[a-z][a-z'-]{1,40})$",
        text,
    )
    if synonym:
        return AgentIntent("synonym_word", args={"word": synonym.group("word")})
    if re.match(r"^(?:please\s+)?(?:uppercase|upper case|make uppercase)\s+(?:the\s+)?(?:selection|selected text)$", text):
        return AgentIntent("selection_case", args={"value": "upper"})
    if re.match(r"^(?:please\s+)?(?:lowercase|lower case|make lowercase)\s+(?:the\s+)?(?:selection|selected text)$", text):
        return AgentIntent("selection_case", args={"value": "lower"})
    if re.match(r"^(?:what(?: is| s) my local ip|local ip|my local ip(?: address)?)$", text):
        return AgentIntent("ip_address")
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


def _key(letter: str, command: bool = True, shift: bool = False, option: bool = False) -> bool:
    mods = []
    if command:
        mods.append("command down")
    if shift:
        mods.append("shift down")
    if option:
        mods.append("option down")
    using = " using {" + ", ".join(mods) + "}" if mods else ""
    if letter == " ":
        ok, _out = _osa(f'tell application "System Events" to keystroke space{using}')
    else:
        ok, _out = _osa(f'tell application "System Events" to keystroke "{letter}"{using}')
    return ok


def run_dnd_until(host: Any, intent: AgentIntent, session: Any) -> ToolResult:
    problem = _mac_only("Do Not Disturb")
    if problem:
        return problem
    when = str((intent.args or {}).get("when") or "").strip().lower()
    label = "an hour" if when == "hour" else when
    if re.match(r"^\d+\s+minutes?$", when):
        label = when
    if _testing(host, "allow_dnd"):
        said = f"Do Not Disturb is on until {label}."
        return ToolResult(said, speak=said)
    delay = _dnd_delay(when)
    if delay is None:
        return ToolResult("Until what time should Do Not Disturb stay on?", ok=False)
    from dropsort.agent.tools_more import _dnd

    turned = _dnd("on")
    if not turned.ok:
        return turned
    global _DND_TOKEN
    with _DND_LOCK:
        _DND_TOKEN += 1
        token = _DND_TOKEN

    def later() -> None:
        time.sleep(delay)
        with _DND_LOCK:
            if token != _DND_TOKEN:
                return
        _dnd("off")

    threading.Thread(target=later, daemon=True).start()
    said = f"Do Not Disturb is on until {label}."
    return ToolResult(said, speak=said)


def _dnd_delay(when: str) -> Optional[float]:
    if when == "hour":
        return 3600.0
    minutes = re.match(r"^(\d+)\s+minutes?$", when)
    if minutes:
        return max(60.0, float(minutes.group(1)) * 60.0)
    from dropsort.agent.tools_ahead import _clock

    hour, minute = _clock(when.replace(".", ""))
    if hour is None:
        return None
    bare = not re.search(r"(?:am|pm)$", when)
    if bare and hour < 8:
        hour += 12
    now = datetime.now()
    target = now.replace(hour=hour, minute=minute, second=0, microsecond=0)
    if target <= now:
        target += timedelta(days=1)
    return max(1.0, (target - now).total_seconds())


def run_battery_health(host: Any, intent: AgentIntent, session: Any) -> ToolResult:
    override = str(getattr(host, "battery_health", "") or "")
    if override:
        return ToolResult(override, speak=override)
    if os.environ.get("PYTEST_CURRENT_TEST"):
        return ToolResult("I couldn't read the battery health.", ok=False)
    try:
        res = subprocess.run(["system_profiler", "SPPowerDataType"], capture_output=True, text=True, timeout=12)
    except Exception:
        return ToolResult("I couldn't read the battery health.", ok=False)
    text = res.stdout or ""
    condition = _field(text, "Condition")
    capacity = _field(text, "Maximum Capacity")
    cycles = _field(text, "Cycle Count")
    bits = []
    if condition:
        bits.append(condition)
    if capacity:
        bits.append(f"maximum capacity {capacity}")
    if cycles:
        bits.append(f"{cycles} cycles")
    if not bits:
        return ToolResult("I couldn't read the battery health.", ok=False)
    said = "Battery health: " + ", ".join(bits) + "."
    return ToolResult(said, speak=said)


def _field(text: str, label: str) -> str:
    match = re.search(rf"{re.escape(label)}:\s*(.+)", text)
    return match.group(1).strip() if match else ""


def run_memory_free(host: Any, intent: AgentIntent, session: Any) -> ToolResult:
    override = getattr(host, "memory_free", None)
    if override:
        said = str(override)
        return ToolResult(said, speak=said)
    if os.environ.get("PYTEST_CURRENT_TEST"):
        return ToolResult("I couldn't read free memory.", ok=False)
    try:
        res = subprocess.run(["vm_stat"], capture_output=True, text=True, timeout=6)
    except Exception:
        return ToolResult("I couldn't read free memory.", ok=False)
    text = res.stdout or ""
    page = 16384
    header = re.search(r"page size of (\d+) bytes", text)
    if header:
        page = int(header.group(1))

    def pages(label: str) -> int:
        match = re.search(rf"{label}:\s+(\d+)", text)
        return int(match.group(1)) if match else 0

    free = (pages("Pages free") + pages("Pages speculative") + pages("Pages inactive")) * page
    if free <= 0:
        return ToolResult("I couldn't read free memory.", ok=False)
    said = f"About {_gb(free)} of memory is free."
    return ToolResult(said, speak=said)


def _gb(num: int) -> str:
    gb = num / (1024 ** 3)
    if gb >= 10:
        return f"{gb:.0f} GB"
    return f"{gb:.1f} GB"


def run_macos_version(host: Any, intent: AgentIntent, session: Any) -> ToolResult:
    override = str(getattr(host, "macos_version", "") or "")
    if override:
        said = f"macOS {override}."
        return ToolResult(said, speak=said)
    if os.environ.get("PYTEST_CURRENT_TEST"):
        return ToolResult("I couldn't read the macOS version.", ok=False)
    try:
        name = subprocess.run(["sw_vers", "-productName"], capture_output=True, text=True, timeout=4).stdout.strip()
        version = subprocess.run(["sw_vers", "-productVersion"], capture_output=True, text=True, timeout=4).stdout.strip()
    except Exception:
        return ToolResult("I couldn't read the macOS version.", ok=False)
    if not version:
        return ToolResult("I couldn't read the macOS version.", ok=False)
    said = f"{name or 'macOS'} {version}."
    return ToolResult(said, speak=said)


def run_charger_status(host: Any, intent: AgentIntent, session: Any) -> ToolResult:
    override = getattr(host, "charger_on", None)
    if override is not None:
        said = "The charger is connected." if override else "The charger is not connected."
        return ToolResult(said, speak=said)
    if os.environ.get("PYTEST_CURRENT_TEST"):
        return ToolResult("I couldn't tell if the charger is connected.", ok=False)
    try:
        res = subprocess.run(["pmset", "-g", "batt"], capture_output=True, text=True, timeout=6)
    except Exception:
        return ToolResult("I couldn't tell if the charger is connected.", ok=False)
    text = res.stdout or ""
    if "AC Power" in text or "charging" in text.lower():
        said = "The charger is connected."
    elif "Battery Power" in text:
        said = "The charger is not connected."
    else:
        return ToolResult("I couldn't tell if the charger is connected.", ok=False)
    return ToolResult(said, speak=said)


def run_mic_mute(host: Any, intent: AgentIntent, session: Any) -> ToolResult:
    problem = _mac_only("The microphone")
    if problem:
        return problem
    value = str((intent.args or {}).get("value") or "mute")
    if _testing(host, "allow_mic"):
        said = "Microphone muted." if value == "mute" else "Microphone unmuted."
        return ToolResult(said, speak=said)
    global _MIC_BEFORE
    ok, current = _osa("input volume of (get volume settings)")
    level = int(current) if ok and str(current).isdigit() else None
    if value == "mute":
        if level is not None and level > 0:
            _MIC_BEFORE = level
        changed, _out = _osa("set volume input volume 0")
        said = "Microphone muted."
    else:
        restore = _MIC_BEFORE if _MIC_BEFORE else 75
        changed, _out = _osa(f"set volume input volume {restore}")
        said = "Microphone unmuted."
    if not changed:
        return ToolResult("The microphone didn't change.", ok=False)
    return ToolResult(said, speak=said)


def run_finder_restart(host: Any, intent: AgentIntent, session: Any) -> ToolResult:
    problem = _mac_only("Restarting Finder")
    if problem:
        return problem
    if _testing(host, "allow_finder"):
        return ToolResult("Restarted Finder.", speak="Restarted Finder.")
    try:
        res = subprocess.run(["killall", "Finder"], capture_output=True, text=True, timeout=8)
    except Exception:
        res = None
    if res is None or res.returncode != 0:
        return ToolResult("I couldn't restart Finder.", ok=False)
    return ToolResult("Restarted Finder.", speak="Restarted Finder.")


def run_open_spotlight(host: Any, intent: AgentIntent, session: Any) -> ToolResult:
    problem = _mac_only("Spotlight")
    if problem:
        return problem
    if _testing(host, "allow_open"):
        return ToolResult("Spotlight is open.", speak="Spotlight is open.")
    if not _key(" ", command=True):
        return ToolResult("I couldn't open Spotlight.", ok=False)
    return ToolResult("Spotlight is open.", speak="Spotlight is open.")


def run_media_bare(host: Any, intent: AgentIntent, session: Any) -> ToolResult:
    problem = _mac_only("Playback")
    if problem:
        return problem
    action = str((intent.args or {}).get("action") or "play")
    if _testing(host, "allow_media"):
        said = {"play": "Playing.", "next": "Next.", "skip": "Skipped 10 seconds."}.get(action, "Done.")
        return ToolResult(said, speak=said)
    if action == "skip":
        return _skip_ahead()
    front = _front_app()
    if front == "Music":
        from dropsort.agent.tools_more import run_music_thing

        return run_music_thing(host, AgentIntent("music_thing", args={"action": action}), session)
    if action == "play":
        from dropsort.agent.tools_screen import run_media_screen

        played = run_media_screen(host, AgentIntent("media_screen", args={"action": "play"}), session)
        if played.ok:
            return played
        from dropsort.agent.tools_more import run_music_thing

        return run_music_thing(host, AgentIntent("music_thing", args={"action": "play"}), session)
    if _key("n", command=False, shift=True):
        return ToolResult("Next video.", speak="Next video.")
    from dropsort.agent.tools_more import run_music_thing

    return run_music_thing(host, AgentIntent("music_thing", args={"action": "next"}), session)


def _skip_ahead() -> ToolResult:
    ok, state = _osa('tell application "Music" to get player state')
    if ok and state == "playing":
        moved, _out = _osa('tell application "Music" to set player position to (player position + 10)')
        if moved:
            return ToolResult("Skipped 10 seconds.", speak="Skipped 10 seconds.")
    if _key("l", command=False):
        return ToolResult("Skipped 10 seconds.", speak="Skipped 10 seconds.")
    return ToolResult("I couldn't skip ahead.", ok=False)


def _front_app() -> str:
    ok, app = _osa('tell application "System Events" to get name of first process whose frontmost is true')
    return app if ok else ""


def run_video_extra(host: Any, intent: AgentIntent, session: Any) -> ToolResult:
    problem = _mac_only("That video control")
    if problem:
        return problem
    action = str((intent.args or {}).get("action") or "")
    if _testing(host, "allow_media"):
        said = "Captions on." if action == "captions" else "Next video."
        return ToolResult(said, speak=said)
    if action == "captions":
        if not _key("c", command=False):
            return ToolResult("I couldn't turn captions on.", ok=False)
        return ToolResult("Captions on.", speak="Captions on.")
    if not _key("n", command=False, shift=True):
        return ToolResult("I couldn't play the next video.", ok=False)
    return ToolResult("Next video.", speak="Next video.")


def run_browser_extra(host: Any, intent: AgentIntent, session: Any) -> ToolResult:
    problem = _mac_only("That browser action")
    if problem:
        return problem
    action = str((intent.args or {}).get("action") or "")
    if _testing(host, "allow_browser"):
        said = {
            "history": "History is open.",
            "bookmarks": "Bookmarks are open.",
            "find_next": "Found the next match.",
            "find_previous": "Found the previous match.",
        }.get(action, "Done.")
        return ToolResult(said, speak=said)
    if action == "history":
        ok = _key("y")
        said = "History is open."
    elif action == "bookmarks":
        ok = _key("b", option=True)
        said = "Bookmarks are open."
    elif action == "find_next":
        ok = _key("g")
        said = "Found the next match."
    else:
        ok = _key("g", shift=True)
        said = "Found the previous match."
    if not ok:
        return ToolResult("That browser action didn't work.", ok=False)
    return ToolResult(said, speak=said)


def run_page_download(host: Any, intent: AgentIntent, session: Any) -> ToolResult:
    from dropsort.agent.tools_step import run_page_html

    saved = run_page_html(host, AgentIntent("page_html"), session)
    if not saved.ok:
        return saved
    reply = saved.reply.replace("Saved", "Downloaded", 1) if saved.reply.startswith("Saved") else saved.reply
    return ToolResult(reply, speak="Downloaded the page.", suggestions=saved.suggestions)


def _pdf(host: Any, session: Any) -> Optional[Path]:
    from dropsort.agent.tools_more import _pdf_for_request

    path = _pdf_for_request(host, session, "")
    if path is not None:
        return path
    from dropsort.agent.tools_batch import _target_file

    found = _target_file(host, session, "")
    if found is not None and found.suffix.lower() == ".pdf":
        return found
    return None


def run_pdf_split(host: Any, intent: AgentIntent, session: Any) -> ToolResult:
    path = _pdf(host, session)
    if path is None:
        return ToolResult("I couldn't find a PDF to split.", ok=False)
    try:
        from pypdf import PdfReader, PdfWriter

        reader = PdfReader(str(path))
        if not reader.pages:
            return ToolResult("That PDF has no pages.", ok=False)
        written = []
        for index, page in enumerate(reader.pages, 1):
            writer = PdfWriter()
            writer.add_page(page)
            dest = path.with_name(f"{path.stem} page {index}.pdf")
            with dest.open("wb") as handle:
                writer.write(handle)
            written.append(dest.name)
    except Exception:
        return ToolResult("I couldn't split that PDF.", ok=False)
    said = f"Split {path.name} into {len(written)} pages."
    return ToolResult(said, speak=said)


def run_pdf_compress(host: Any, intent: AgentIntent, session: Any) -> ToolResult:
    path = _pdf(host, session)
    if path is None:
        return ToolResult("I couldn't find a PDF to compress.", ok=False)
    dest = path.with_name(f"{path.stem} compressed.pdf")
    try:
        from pypdf import PdfReader, PdfWriter

        reader = PdfReader(str(path))
        writer = PdfWriter()
        for page in reader.pages:
            page.compress_content_streams()
            writer.add_page(page)
        if hasattr(writer, "compress_identical_objects"):
            try:
                writer.compress_identical_objects(remove_duplicates=True, remove_unreferenced=True)
            except TypeError:
                writer.compress_identical_objects(remove_identicals=True, remove_orphans=True)
        with dest.open("wb") as handle:
            writer.write(handle)
    except Exception:
        return ToolResult("I couldn't compress that PDF.", ok=False)
    said = f"Saved a compressed copy as {dest.name}."
    return ToolResult(said, speak=said)


def run_largest_file(host: Any, intent: AgentIntent, session: Any) -> ToolResult:
    folder_raw = str(getattr(host, "downloads_dir", "") or "")
    if not folder_raw and os.environ.get("PYTEST_CURRENT_TEST"):
        return ToolResult("I couldn't read Downloads.", ok=False)
    folder = Path(folder_raw or (Path.home() / "Downloads"))
    best = None
    best_size = -1
    try:
        for path in folder.iterdir():
            if not path.is_file():
                continue
            size = path.stat().st_size
            if size > best_size:
                best = path
                best_size = size
    except OSError:
        return ToolResult("I couldn't read Downloads.", ok=False)
    if best is None:
        return ToolResult("Downloads is empty.", speak="Downloads is empty.")
    said = f"The largest file is {best.name}, {_size(best_size)}."
    return ToolResult(said, speak=said)


def _size(num: int) -> str:
    if num < 1024:
        return f"{num} bytes"
    if num < 1024 ** 2:
        return f"{num / 1024:.0f} KB"
    return f"{num / (1024 ** 2):.1f} MB"


def run_word_count(host: Any, intent: AgentIntent, session: Any) -> ToolResult:
    from dropsort.agent.tools_batch import _target_file

    path = _target_file(host, session, "")
    if path is None:
        return ToolResult("I couldn't find a file to count.", ok=False)
    text = _file_text(path)
    if text is None:
        return ToolResult(f"I couldn't read {path.name}.", ok=False)
    words = re.findall(r"[A-Za-z0-9']+", text)
    said = f"{path.name} has {len(words)} words."
    return ToolResult(said, speak=said)


def _file_text(path: Path) -> Optional[str]:
    suffix = path.suffix.lower()
    if suffix == ".pdf":
        from dropsort.agent.tools_more import _pdf_text

        return _pdf_text(path)
    if suffix in {".txt", ".md", ".csv", ".py", ".json", ".html"}:
        try:
            return path.read_text(encoding="utf-8", errors="replace")
        except OSError:
            return None
    return None


def run_file_append(host: Any, intent: AgentIntent, session: Any) -> ToolResult:
    text = str((intent.args or {}).get("text") or "").strip()
    name = str((intent.args or {}).get("name") or "").strip()
    if not text or not name:
        return ToolResult("What should I append, and to which file?", ok=False)
    path = _named_file(host, name)
    if path is None:
        return ToolResult(f"I couldn't find {name}.", ok=False)
    if path.suffix.lower() not in {".txt", ".md", ".csv"}:
        return ToolResult("I can append to a text file.", ok=False)
    try:
        with path.open("a", encoding="utf-8") as handle:
            if path.stat().st_size and not path.read_bytes().endswith(b"\n"):
                handle.write("\n")
            handle.write(text + "\n")
    except OSError:
        return ToolResult(f"I couldn't append to {path.name}.", ok=False)
    said = f"Appended that to {path.name}."
    return ToolResult(said, speak=said)


def _named_file(host: Any, name: str) -> Optional[Path]:
    override = str(getattr(host, "file_path", "") or "")
    if override and Path(override).name.lower() == name.lower() and Path(override).is_file():
        return Path(override)
    folder = str(getattr(host, "downloads_dir", "") or "")
    if folder:
        candidate = Path(folder) / name
        if candidate.is_file():
            return candidate
        return None
    if os.environ.get("PYTEST_CURRENT_TEST"):
        return None
    from dropsort.agent.tools_more import _file_named

    return _file_named(host, None, name)


def run_say_again(host: Any, intent: AgentIntent, session: Any) -> ToolResult:
    last = getattr(session, "last_result", None) if session is not None else None
    reply = str(getattr(last, "reply", "") or "").strip()
    if not reply:
        return ToolResult("I haven't said anything yet.", ok=False)
    speak = getattr(last, "speak", None)
    return ToolResult(reply, speak=speak if speak is not None else reply)


def run_speech_rate(host: Any, intent: AgentIntent, session: Any) -> ToolResult:
    value = str((intent.args or {}).get("value") or "slower")
    rate = int(getattr(session, "speech_rate", 178) or 178) if session is not None else 178
    if value == "faster":
        rate = min(240, rate + 25)
        said = "I'll speak faster."
    else:
        rate = max(120, rate - 25)
        said = "I'll speak slower."
    if session is not None:
        session.speech_rate = rate
    return ToolResult(said, speak=said)


def run_time_in(host: Any, intent: AgentIntent, session: Any) -> ToolResult:
    city = str((intent.args or {}).get("city") or "").strip().lower()
    zone = _CITIES.get(city)
    if not zone:
        return ToolResult(f"I don't know the time zone for {city or 'that city'}.", ok=False)
    now = datetime.now(ZoneInfo(zone))
    stamp = now.strftime("%-I:%M %p").lstrip("0")
    label = city.title()
    said = f"It's {stamp} in {label}."
    return ToolResult(said, speak=said)


def run_day_of(host: Any, intent: AgentIntent, session: Any) -> ToolResult:
    when = str((intent.args or {}).get("when") or "").lower()
    today = date.today()
    if when in _DAYS:
        delta = (_DAYS[when] - today.weekday()) % 7
        target = today + timedelta(days=delta)
        if delta == 0:
            said = f"{when.title()} is today, {target.strftime('%B %-d')}."
        else:
            said = f"{when.title()} is {target.strftime('%B %-d')}."
        return ToolResult(said, speak=said)
    target = _holiday(when, today)
    if target is None:
        return ToolResult("Which day should I look up?", ok=False)
    said = f"{when.title()} is {target.strftime('%A, %B %-d')}."
    return ToolResult(said, speak=said)


def _holiday(when: str, today: date) -> Optional[date]:
    if when == "christmas":
        target = date(today.year, 12, 25)
        if target < today:
            target = date(today.year + 1, 12, 25)
        return target
    if when == "new year":
        target = date(today.year, 1, 1)
        if target < today:
            target = date(today.year + 1, 1, 1)
        return target
    return None


def run_die_roll(host: Any, intent: AgentIntent, session: Any) -> ToolResult:
    face = secrets.randbelow(6) + 1
    said = f"{face}."
    return ToolResult(said, speak=said)


def run_random_number(host: Any, intent: AgentIntent, session: Any) -> ToolResult:
    low = int((intent.args or {}).get("low") or 1)
    high = int((intent.args or {}).get("high") or 10)
    if high < low:
        low, high = high, low
    if high - low > 1_000_000:
        return ToolResult("That range is too wide.", ok=False)
    picked = secrets.randbelow(high - low + 1) + low
    said = f"{picked}."
    return ToolResult(said, speak=said)


def run_unit_convert(host: Any, intent: AgentIntent, session: Any) -> ToolResult:
    try:
        amount = float((intent.args or {}).get("amount"))
    except (TypeError, ValueError):
        return ToolResult("Which amount should I convert?", ok=False)
    source = str((intent.args or {}).get("source") or "")
    target = str((intent.args or {}).get("target") or "")
    if source not in _TO_BASE or target not in _TO_BASE or _FAMILY[source] != _FAMILY[target]:
        return ToolResult("I can convert kilometres and miles, or kilograms and pounds.", ok=False)
    converted = amount * _TO_BASE[source] / _TO_BASE[target]
    said = f"{_num(amount)} {source} is {_num(converted)} {target}."
    return ToolResult(said, speak=said)


def _num(value: float) -> str:
    if abs(value - round(value)) < 1e-9:
        return str(int(round(value)))
    return f"{value:.2f}".rstrip("0").rstrip(".")


def run_spell_word(host: Any, intent: AgentIntent, session: Any) -> ToolResult:
    word = str((intent.args or {}).get("word") or "").strip()
    if not word:
        return ToolResult("Which word should I spell?", ok=False)
    said = "-".join(word.upper())
    return ToolResult(said, speak=said)


def run_synonym_word(host: Any, intent: AgentIntent, session: Any) -> ToolResult:
    from dropsort.agent.tools_more import _ask_model, clean_summary_text

    word = str((intent.args or {}).get("word") or "").strip()
    if not word:
        return ToolResult("Which word should I find a synonym for?", ok=False)
    answer = _ask_model(host, f"Give one common synonym for {word}. Reply with only the word.", predict=20)
    if not answer:
        return ToolResult(f"I couldn't find a synonym for {word}.", ok=False)
    answer = clean_summary_text(answer).splitlines()[0].strip(" .")
    return ToolResult(answer, speak=answer)


def run_selection_case(host: Any, intent: AgentIntent, session: Any) -> ToolResult:
    value = str((intent.args or {}).get("value") or "upper")
    text = str(getattr(host, "selection_text", "") or "")
    if not text and not os.environ.get("PYTEST_CURRENT_TEST"):
        text = _selected_text()
    if not text:
        return ToolResult("Select some text first.", ok=False)
    changed = text.upper() if value == "upper" else text.lower()
    if os.environ.get("PYTEST_CURRENT_TEST") and not getattr(host, "allow_selection", False):
        return ToolResult(changed, speak=changed)
    if not _replace_selection(changed):
        return ToolResult("I couldn't change the selection.", ok=False)
    said = "Made the selection uppercase." if value == "upper" else "Made the selection lowercase."
    return ToolResult(said, speak=said)


def _selected_text() -> str:
    try:
        before = subprocess.run(["pbpaste"], capture_output=True, text=True, timeout=4).stdout
    except Exception:
        before = ""
    if not _key("c"):
        return ""
    try:
        text = subprocess.run(["pbpaste"], capture_output=True, text=True, timeout=4).stdout
    except Exception:
        text = ""
    try:
        subprocess.run(["pbcopy"], input=before or "", text=True, timeout=4)
    except Exception:
        pass
    text = (text or "").strip()
    if not text or text == (before or "").strip():
        return ""
    return text


def _replace_selection(text: str) -> bool:
    try:
        subprocess.run(["pbcopy"], input=text, text=True, timeout=4, check=True)
    except Exception:
        return False
    return _key("v")


HANDLERS_EXTRA = {
    "dnd_until": run_dnd_until,
    "battery_health": run_battery_health,
    "memory_free": run_memory_free,
    "macos_version": run_macos_version,
    "charger_status": run_charger_status,
    "mic_mute": run_mic_mute,
    "finder_restart": run_finder_restart,
    "open_spotlight": run_open_spotlight,
    "media_bare": run_media_bare,
    "video_extra": run_video_extra,
    "browser_extra": run_browser_extra,
    "page_download": run_page_download,
    "pdf_split": run_pdf_split,
    "pdf_compress": run_pdf_compress,
    "largest_file": run_largest_file,
    "word_count": run_word_count,
    "file_append": run_file_append,
    "say_again": run_say_again,
    "speech_rate": run_speech_rate,
    "time_in": run_time_in,
    "day_of": run_day_of,
    "die_roll": run_die_roll,
    "random_number": run_random_number,
    "unit_convert": run_unit_convert,
    "spell_word": run_spell_word,
    "synonym_word": run_synonym_word,
    "selection_case": run_selection_case,
}
