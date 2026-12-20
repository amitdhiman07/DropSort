"""Lock, quit, files, Mail, Notes, and short asks that older phrases still steal."""

from __future__ import annotations

import os
import re
import secrets
import shutil
import subprocess
import sys
import time
import zipfile
from datetime import datetime, timedelta
from pathlib import Path
from typing import Any, Optional, Tuple

from dropsort.agent.rules_nlu import AgentIntent, restore_case
from dropsort.agent.tools import ToolResult, ToolSpec

TOOL_SPECS_STEP = {
    "quit_front": ToolSpec("quit_front", "Quit the app in front. Always confirm first."),
    "display_off": ToolSpec("display_off", "Turn the display off."),
    "open_launchpad": ToolSpec("open_launchpad", "Open Launchpad."),
    "notification_center": ToolSpec("notification_center", "Open Notification Center."),
    "hidden_files": ToolSpec("hidden_files", "Show or hide hidden files in Finder."),
    "stopwatch": ToolSpec(
        "stopwatch",
        "Start or stop a stopwatch.",
        {"action": {"type": "string", "description": "start or stop"}},
        ("action",),
    ),
    "radio_status": ToolSpec(
        "radio_status",
        "Say whether Bluetooth or Wi-Fi is on.",
        {"which": {"type": "string", "description": "bluetooth or wifi"}},
        ("which",),
    ),
    "cpu_users": ToolSpec("cpu_users", "Say which apps are using the CPU."),
    "rename_ask": ToolSpec("rename_ask", "Ask for the new name of the file in front."),
    "where_file": ToolSpec("where_file", "Say where the file in front is, and reveal it."),
    "compress_file": ToolSpec("compress_file", "Zip the file in front."),
    "copy_documents": ToolSpec("copy_documents", "Copy the file in front to Documents."),
    "downloads_yesterday": ToolSpec("downloads_yesterday", "Say what was downloaded yesterday."),
    "save_image": ToolSpec("save_image", "Save the image in front to Downloads."),
    "image_ocr": ToolSpec("image_ocr", "Read the text in the image in front."),
    "image_rotate": ToolSpec("image_rotate", "Rotate the image in front and save a copy."),
    "page_title": ToolSpec("page_title", "Say the title of the page or window in front."),
    "page_html": ToolSpec("page_html", "Save the page in front as HTML."),
    "text_bigger": ToolSpec("text_bigger", "Make the text in front bigger."),
    "mail_blank": ToolSpec("mail_blank", "Open a blank email draft."),
    "mail_delete": ToolSpec("mail_delete", "Delete the selected email. Always confirm first."),
    "message_ask": ToolSpec(
        "message_ask",
        "Ask what to say before messaging someone.",
        {"who": {"type": "string"}},
        ("who",),
    ),
    "meeting_move": ToolSpec(
        "meeting_move",
        "Move a meeting to another time. Always confirm first.",
        {"when": {"type": "string"}},
        ("when",),
    ),
    "selection_note": ToolSpec("selection_note", "Save the selected text to Notes. Always confirm first."),
    "code_explain": ToolSpec("code_explain", "Say what the code in front does."),
    "article_steps": ToolSpec("article_steps", "Extract the steps from the article just read."),
    "code_run": ToolSpec("code_run", "Run the Python code in front. Always confirm first."),
    "days_until": ToolSpec(
        "days_until",
        "Say how many days until a day.",
        {"when": {"type": "string"}},
        ("when",),
    ),
    "define_word": ToolSpec(
        "define_word",
        "Define a word.",
        {"word": {"type": "string"}},
        ("word",),
    ),
    "translate_text": ToolSpec(
        "translate_text",
        "Translate a short phrase.",
        {"text": {"type": "string"}, "lang": {"type": "string"}},
        ("text", "lang"),
    ),
    "coin_flip": ToolSpec("coin_flip", "Flip a coin."),
}

_DAYS = {
    "monday": 0, "tuesday": 1, "wednesday": 2, "thursday": 3,
    "friday": 4, "saturday": 5, "sunday": 6,
}


def parse_step(cmd: str, raw: str = "") -> Optional[AgentIntent]:
    text = " ".join((cmd or "").strip().split())
    if not text:
        return None
    if text in {"lock", "lock it", "lock now"}:
        return AgentIntent("system_thing", args={"action": "lock"})
    if re.match(r"^(?:please\s+)?(?:quit|close)\s+(?:this|the app in front|the front app)$|^quit this$", text):
        return AgentIntent("quit_front")
    if re.match(r"^(?:please\s+)?(?:turn|switch)\s+(?:the\s+)?display\s+off$|^display off$|^turn off the display$", text):
        return AgentIntent("display_off")
    if text in {"launchpad", "open launchpad", "show launchpad"}:
        return AgentIntent("open_launchpad")
    if re.match(r"^(?:notification center|open notification center|show notification center|show notifications)$", text):
        return AgentIntent("notification_center")
    if re.match(r"^(?:please\s+)?(?:show|reveal)\s+hidden files(?:\s+in finder)?$", text):
        return AgentIntent("hidden_files", args={"value": "on"})
    if re.match(r"^(?:please\s+)?hide hidden files$", text):
        return AgentIntent("hidden_files", args={"value": "off"})
    if re.match(r"^(?:please\s+)?(?:start|begin)\s+(?:a\s+|the\s+)?stopwatch$|^stopwatch$", text):
        return AgentIntent("stopwatch", args={"action": "start"})
    if re.match(r"^(?:please\s+)?(?:stop|end|pause)\s+(?:the\s+)?stopwatch$", text):
        return AgentIntent("stopwatch", args={"action": "stop"})
    if re.match(r"^(?:is bluetooth on|bluetooth status|is bluetooth off)$", text):
        return AgentIntent("radio_status", args={"which": "bluetooth"})
    if re.match(r"^(?:is wi fi on|is wifi on|wifi status|is wi-fi on)$", text):
        return AgentIntent("radio_status", args={"which": "wifi"})
    if re.match(r"^(?:what(?: is| s) using the cpu|who is using the cpu|cpu usage|top cpu)$", text):
        return AgentIntent("cpu_users")
    if re.match(r"^(?:please\s+)?rename\s+(?:this|the|that)\s+file$", text):
        return AgentIntent("rename_ask")
    if re.match(r"^(?:where is this file|where is the file|where is this)$", text):
        return AgentIntent("where_file")
    if re.match(r"^(?:please\s+)?(?:compress|zip)\s+(?:this|the|that)\s+file$", text):
        return AgentIntent("compress_file")
    if re.match(r"^(?:please\s+)?copy\s+(?:this|the|that)\s+file\s+to\s+(?:the\s+)?documents$", text):
        return AgentIntent("copy_documents")
    if re.match(r"^(?:what did i download yesterday|downloads yesterday|files downloaded yesterday)$", text):
        return AgentIntent("downloads_yesterday")
    if re.match(
        r"^(?:please\s+)?(?:download|save)\s+(?:this|the|that)\s+image(?:\s+to\s+(?:the\s+)?downloads)?$",
        text,
    ):
        return AgentIntent("save_image")
    if re.match(r"^(?:please\s+)?(?:ocr|read the text in)\s+(?:this|the|that)?\s*(?:image|screenshot|picture)?$", text) or text == "ocr this":
        return AgentIntent("image_ocr")
    if re.match(r"^(?:please\s+)?rotate\s+(?:this|the|that)\s+(?:image|picture|photo)$", text):
        return AgentIntent("image_rotate")
    if re.match(r"^(?:what(?: is| s) the page title|copy the page title|page title)$", text):
        return AgentIntent("page_title")
    if re.match(r"^(?:please\s+)?save\s+(?:this|the)\s+page\s+as\s+(?:html|an html file)$", text):
        return AgentIntent("page_html")
    if re.match(r"^(?:please\s+)?(?:make the text bigger|increase(?: the)? text size|bigger text)$", text):
        return AgentIntent("text_bigger")
    if re.match(r"^(?:please\s+)?(?:write|compose|start|new)\s+(?:an?\s+)?(?:email|mail)$", text):
        return AgentIntent("mail_blank")
    if re.match(r"^(?:please\s+)?(?:delete|trash)\s+(?:this|the)\s+(?:email|mail)$", text):
        return AgentIntent("mail_delete")
    message = re.match(r"^(?:please\s+)?(?:message|text)\s+(?P<who>[a-z][a-z'-]{0,30})$", text)
    if message and message.group("who") not in {"me", "them", "him", "her"}:
        who = message.group("who").strip()
        if raw:
            who = restore_case(raw, who) or who
        return AgentIntent("message_ask", args={"who": who})
    moved = re.match(
        r"^(?:please\s+)?(?:move|reschedule)\s+(?:the\s+|my\s+)?meeting\s+to\s+(?P<when>\d{1,2}(?::\d{2}|\s+\d{2})?\s*(?:am|pm)?)$",
        text,
    )
    if moved:
        return AgentIntent("meeting_move", args={"when": moved.group("when").strip()})
    if re.match(
        r"^(?:please\s+)?(?:save|send|put)\s+(?:the\s+|this\s+)?selection\s+to\s+(?:my\s+)?notes$",
        text,
    ):
        return AgentIntent("selection_note")
    added = re.match(r"^(?:please\s+)?add\s+(?P<item>.+?)\s+to\s+(?:my\s+)?reminders$", text)
    if added:
        item = added.group("item").strip()
        if raw:
            item = restore_case(raw, item) or item
        return AgentIntent("reminder_add", args={"title": item[:1].upper() + item[1:]})
    if re.match(r"^(?:what does this code do|what does the code do)$", text):
        return AgentIntent("code_explain")
    if re.match(r"^(?:please\s+)?(?:extract|list|show)\s+(?:the\s+)?steps\s+from\s+(?:this|the)\s+article$", text):
        return AgentIntent("article_steps")
    if re.match(r"^(?:please\s+)?(?:run|execute)\s+(?:this|the)\s+code$", text):
        return AgentIntent("code_run")
    days = re.match(
        r"^(?:how many\s+)?days until\s+(?P<when>monday|tuesday|wednesday|thursday|friday|saturday|sunday|tomorrow)$",
        text,
    )
    if days:
        return AgentIntent("days_until", args={"when": days.group("when")})
    defined = re.match(r"^(?:please\s+)?(?:define|definition of|what does)\s+(?P<word>[a-z][a-z'-]{1,40})(?:\s+mean)?$", text)
    if defined and defined.group("word") not in {"this", "that", "it"}:
        return AgentIntent("define_word", args={"word": defined.group("word")})
    translated = re.match(
        r"^(?:please\s+)?translate\s+(?P<text>.+?)\s+(?:to|into)\s+(?P<lang>english|spanish|french|german|hindi|italian|portuguese|japanese|korean|chinese)$",
        text,
    )
    if translated and translated.group("text") not in {"this", "the page", "the selection", "the selected text", "this page"}:
        phrase = translated.group("text").strip()
        if raw:
            phrase = restore_case(raw, phrase) or phrase
        return AgentIntent("translate_text", args={"text": phrase, "lang": translated.group("lang").title()})
    if re.match(r"^(?:please\s+)?(?:flip a coin|flip the coin|toss a coin)$", text):
        return AgentIntent("coin_flip")
    return None


def step_needs_confirm(intent: AgentIntent) -> Optional[str]:
    if intent.action == "quit_front":
        return "Quit this app?"
    if intent.action == "mail_delete":
        return "Delete this email?"
    if intent.action == "meeting_move":
        when = str((intent.args or {}).get("when") or "that time")
        return f"Move the meeting to {when}?"
    if intent.action == "selection_note":
        return "Save the selection to Notes?"
    if intent.action == "code_run":
        return "Run this code?"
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


def run_quit_front(host: Any, intent: AgentIntent, session: Any) -> ToolResult:
    problem = _mac_only("Quitting an app")
    if problem:
        return problem
    if _testing(host, "allow_quit"):
        return ToolResult("Quit the app in front.", speak="Quit.")
    ok, app = _osa('tell application "System Events" to get name of first process whose frontmost is true')
    if not ok or not app or app.lower() in {"dropsort", "python"}:
        return ToolResult("I couldn't tell which app is in front.", ok=False)
    quit_ok, _out = _osa(f'tell application "{app}" to quit')
    if not quit_ok:
        return ToolResult(f"I couldn't quit {app}.", ok=False)
    return ToolResult(f"Quit {app}.", speak=f"Quit {app}.")


def run_display_off(host: Any, intent: AgentIntent, session: Any) -> ToolResult:
    problem = _mac_only("Turning the display off")
    if problem:
        return problem
    if _testing(host, "allow_display"):
        return ToolResult("Display off.", speak="Display off.")
    try:
        res = subprocess.run(["pmset", "displaysleepnow"], capture_output=True, text=True, timeout=6)
    except Exception:
        res = None
    if res is None or res.returncode != 0:
        return ToolResult("I couldn't turn the display off.", ok=False)
    return ToolResult("Display off.", speak="Display off.")


def run_open_launchpad(host: Any, intent: AgentIntent, session: Any) -> ToolResult:
    if _testing(host, "allow_open"):
        return ToolResult("Launchpad.", speak="Launchpad.")
    ok = subprocess.run(["open", "-a", "Launchpad"], capture_output=True, timeout=8).returncode == 0
    return ToolResult("Launchpad." if ok else "I couldn't open Launchpad.", ok=ok, speak="Launchpad.")


def run_notification_center(host: Any, intent: AgentIntent, session: Any) -> ToolResult:
    if _testing(host, "allow_open"):
        return ToolResult("Notification Center.", speak="Notification Center.")
    ok, _out = _osa(
        'tell application "System Events" to tell process "ControlCenter" to click menu bar item "Notification Center" of menu bar 1'
    )
    if not ok:
        ok, _out = _osa(
            'tell application "System Events" to tell process "ControlCenter" to click menu bar item 1 of menu bar 1 whose description contains "Notification"'
        )
    if not ok:
        return ToolResult("I couldn't open Notification Center.", ok=False)
    return ToolResult("Notification Center.", speak="Notification Center.")


def run_hidden_files(host: Any, intent: AgentIntent, session: Any) -> ToolResult:
    show = str((intent.args or {}).get("value") or "on") != "off"
    if _testing(host, "allow_finder"):
        said = "Showing hidden files." if show else "Hidden files are hidden."
        return ToolResult(said, speak=said)
    flag = "true" if show else "false"
    try:
        subprocess.run(["defaults", "write", "com.apple.finder", "AppleShowAllFiles", "-bool", flag], check=True, timeout=6)
        subprocess.run(["killall", "Finder"], capture_output=True, timeout=6)
    except Exception:
        return ToolResult("I couldn't change hidden files.", ok=False)
    said = "Showing hidden files." if show else "Hidden files are hidden."
    return ToolResult(said, speak=said)


def run_stopwatch(host: Any, intent: AgentIntent, session: Any) -> ToolResult:
    action = str((intent.args or {}).get("action") or "start")
    if action == "start":
        if session is not None:
            session.stopwatch_started = time.time()
        return ToolResult("Stopwatch started.", speak="Stopwatch started.")
    started = getattr(session, "stopwatch_started", None) if session is not None else None
    if not started:
        return ToolResult("The stopwatch isn't running.", ok=False, speak="The stopwatch isn't running.")
    elapsed = max(0, int(time.time() - float(started)))
    if session is not None:
        session.stopwatch_started = None
    minutes, seconds = divmod(elapsed, 60)
    said = f"Stopwatch stopped at {minutes} minutes and {seconds} seconds."
    return ToolResult(said, speak=said)


def run_radio_status(host: Any, intent: AgentIntent, session: Any) -> ToolResult:
    which = str((intent.args or {}).get("which") or "wifi")
    override = getattr(host, "bluetooth_on" if which == "bluetooth" else "wifi_on", None)
    if override is not None:
        state = "on" if override else "off"
        label = "Bluetooth" if which == "bluetooth" else "Wi-Fi"
        said = f"{label} is {state}."
        return ToolResult(said, speak=said)
    if which == "bluetooth":
        try:
            import ctypes

            lib = ctypes.cdll.LoadLibrary("/System/Library/Frameworks/IOBluetooth.framework/IOBluetooth")
            lib.IOBluetoothPreferenceGetControllerPowerState.restype = ctypes.c_int
            on = int(lib.IOBluetoothPreferenceGetControllerPowerState()) == 1
        except Exception:
            return ToolResult("I couldn't read Bluetooth.", ok=False)
        said = "Bluetooth is on." if on else "Bluetooth is off."
        return ToolResult(said, speak=said)
    try:
        res = subprocess.run(["networksetup", "-getairportpower", "en0"], capture_output=True, text=True, timeout=6)
    except Exception:
        return ToolResult("I couldn't read Wi-Fi.", ok=False)
    on = " on" in (res.stdout or "").lower()
    said = "Wi-Fi is on." if on else "Wi-Fi is off."
    return ToolResult(said, speak=said)


def run_cpu_users(host: Any, intent: AgentIntent, session: Any) -> ToolResult:
    if getattr(host, "cpu_text", None):
        return ToolResult(str(host.cpu_text), speak=str(host.cpu_text))
    try:
        res = subprocess.run(["ps", "-Ao", "pcpu,comm", "-r"], capture_output=True, text=True, timeout=6)
    except Exception:
        return ToolResult("I couldn't read CPU use.", ok=False)
    rows = []
    for line in (res.stdout or "").splitlines()[1:]:
        parts = line.strip().split(None, 1)
        if len(parts) != 2:
            continue
        try:
            cpu = float(parts[0])
        except ValueError:
            continue
        name = Path(parts[1]).name
        if cpu < 1:
            continue
        rows.append(f"{name} {cpu:.0f}%")
        if len(rows) == 5:
            break
    if not rows:
        return ToolResult("Nothing is using much CPU.", speak="CPU is quiet.")
    said = "Using the CPU: " + ", ".join(rows) + "."
    return ToolResult(said, speak=said)


def _file(host: Any, session: Any) -> Optional[Path]:
    from dropsort.agent.tools_batch import _target_file

    return _target_file(host, session, "")


def run_rename_ask(host: Any, intent: AgentIntent, session: Any) -> ToolResult:
    path = _file(host, session)
    name = path.name if path is not None else "this file"
    reply = f"What should I rename {name} to?"
    return ToolResult(reply, speak=reply, suggestions=[("Cancel", "no")])


def run_where_file(host: Any, intent: AgentIntent, session: Any) -> ToolResult:
    path = _file(host, session)
    if path is None:
        return ToolResult("I couldn't find that file.", ok=False)
    if not _testing(host, "allow_reveal"):
        try:
            subprocess.run(["open", "-R", str(path)], capture_output=True, timeout=6)
        except Exception:
            pass
    said = f"{path.name} is in {path.parent}."
    return ToolResult(said, speak=said)


def run_compress_file(host: Any, intent: AgentIntent, session: Any) -> ToolResult:
    path = _file(host, session)
    if path is None:
        return ToolResult("I couldn't find a file to compress.", ok=False)
    dest = path.with_suffix(path.suffix + ".zip")
    n = 2
    while dest.exists():
        dest = path.with_name(f"{path.stem} {n}.zip")
        n += 1
    try:
        with zipfile.ZipFile(dest, "w", compression=zipfile.ZIP_DEFLATED) as archive:
            archive.write(path, path.name)
    except OSError:
        return ToolResult(f"I couldn't compress {path.name}.", ok=False)
    said = f"Compressed {path.name} to {dest.name}."
    return ToolResult(said, speak=said)


def run_copy_documents(host: Any, intent: AgentIntent, session: Any) -> ToolResult:
    path = _file(host, session)
    if path is None:
        return ToolResult("I couldn't find a file to copy.", ok=False)
    folder = Path(str(getattr(host, "documents_dir", "") or (Path.home() / "Documents")))
    dest = folder / path.name
    if dest.exists():
        dest = folder / f"{path.stem} copy{path.suffix}"
    try:
        folder.mkdir(parents=True, exist_ok=True)
        shutil.copy2(path, dest)
    except OSError:
        return ToolResult("I couldn't copy that file to Documents.", ok=False)
    said = f"Copied {path.name} to Documents as {dest.name}."
    return ToolResult(said, speak=said)


def run_downloads_yesterday(host: Any, intent: AgentIntent, session: Any) -> ToolResult:
    folder = Path(str(getattr(host, "downloads_dir", "") or (Path.home() / "Downloads")))
    start = datetime.now().replace(hour=0, minute=0, second=0, microsecond=0) - timedelta(days=1)
    end = start + timedelta(days=1)
    names = []
    try:
        for path in folder.iterdir():
            if path.is_file() and start <= datetime.fromtimestamp(path.stat().st_mtime) < end:
                names.append(path.name)
    except OSError:
        return ToolResult("I couldn't read Downloads.", ok=False)
    if not names:
        return ToolResult("Nothing in Downloads is from yesterday.", speak="Nothing from yesterday.")
    said = "Downloaded yesterday: " + ", ".join(sorted(names)[:8]) + "."
    return ToolResult(said, speak=said)


def _image(host: Any, session: Any) -> Optional[Path]:
    override = str(getattr(host, "image_path", "") or "")
    if override and Path(override).is_file():
        return Path(override)
    return _file(host, session) if _file(host, session) and _file(host, session).suffix.lower() in {".png", ".jpg", ".jpeg", ".webp", ".gif"} else None


def run_save_image(host: Any, intent: AgentIntent, session: Any) -> ToolResult:
    path = _image(host, session)
    if path is None:
        return ToolResult("I couldn't find an image to save.", ok=False)
    folder = Path(str(getattr(host, "downloads_dir", "") or (Path.home() / "Downloads")))
    dest = folder / path.name
    if dest.exists() and dest.resolve() != path.resolve():
        dest = folder / f"{path.stem} copy{path.suffix}"
    try:
        folder.mkdir(parents=True, exist_ok=True)
        if dest.resolve() != path.resolve():
            shutil.copy2(path, dest)
    except OSError:
        return ToolResult("I couldn't save that image.", ok=False)
    said = f"Saved {dest.name} to Downloads."
    return ToolResult(said, speak=said)


def run_image_ocr(host: Any, intent: AgentIntent, session: Any) -> ToolResult:
    text = str(getattr(host, "image_text", "") or "")
    if not text:
        path = _image(host, session)
        if path is None:
            return ToolResult("I couldn't find an image to read.", ok=False)
        if os.environ.get("PYTEST_CURRENT_TEST"):
            return ToolResult("I couldn't read that image.", ok=False)
        from dropsort.agent.screen_look import read_image

        text = read_image(getattr(host, "config", None), path)
    text = (text or "").strip()
    if not text:
        return ToolResult("I couldn't read text in that image.", ok=False)
    return ToolResult(text[:1200], speak=text[:280])


def run_image_rotate(host: Any, intent: AgentIntent, session: Any) -> ToolResult:
    path = _image(host, session)
    if path is None:
        return ToolResult("I couldn't find an image to rotate.", ok=False)
    dest = path.with_name(f"{path.stem} rotated{path.suffix}")
    try:
        from PIL import Image

        with Image.open(path) as image:
            image.rotate(-90, expand=True).save(dest)
    except Exception:
        return ToolResult("I couldn't rotate that image.", ok=False)
    said = f"Saved a rotated copy as {dest.name}."
    return ToolResult(said, speak=said)


def run_page_title(host: Any, intent: AgentIntent, session: Any) -> ToolResult:
    title = str(getattr(host, "page_title", "") or "")
    if not title and not os.environ.get("PYTEST_CURRENT_TEST"):
        from dropsort.agent.screen_look import front_window

        window = front_window()
        title = (window.title or window.app or "") if window is not None else ""
    if not title:
        return ToolResult("I couldn't read the page title.", ok=False)
    return ToolResult(title, speak=title)


def run_page_html(host: Any, intent: AgentIntent, session: Any) -> ToolResult:
    html = str(getattr(host, "page_html", "") or "")
    title = str(getattr(host, "page_title", "") or "Page")
    if not html and not os.environ.get("PYTEST_CURRENT_TEST"):
        from dropsort.agent.tools_more import _page_text

        title, text = _page_text(host)
        html = f"<!doctype html><meta charset='utf-8'><title>{title}</title><pre>{text}</pre>"
    if not html:
        return ToolResult("I couldn't read the page.", ok=False)
    folder = Path(str(getattr(host, "downloads_dir", "") or (Path.home() / "Downloads")))
    dest = folder / "Sunny page.html"
    n = 2
    while dest.exists():
        dest = folder / f"Sunny page {n}.html"
        n += 1
    try:
        folder.mkdir(parents=True, exist_ok=True)
        dest.write_text(html, encoding="utf-8")
    except OSError:
        return ToolResult("I couldn't save the page.", ok=False)
    said = f"Saved the page to Downloads as {dest.name}."
    return ToolResult(said, speak=said)


def run_text_bigger(host: Any, intent: AgentIntent, session: Any) -> ToolResult:
    if _testing(host, "allow_keys"):
        return ToolResult("Made the text bigger.", speak="Made the text bigger.")
    ok, _out = _osa('tell application "System Events" to keystroke "=" using command down')
    if not ok:
        return ToolResult("I couldn't make the text bigger.", ok=False)
    return ToolResult("Made the text bigger.", speak="Made the text bigger.")


def run_mail_blank(host: Any, intent: AgentIntent, session: Any) -> ToolResult:
    if _testing(host, "allow_mail"):
        return ToolResult("Opened a blank email.", speak="Opened a blank email.")
    ok, _out = _osa('tell application "Mail" to make new outgoing message with properties {visible:true}')
    if not ok:
        return ToolResult("I couldn't open a new email.", ok=False)
    _osa('tell application "Mail" to activate')
    return ToolResult("Opened a blank email.", speak="Opened a blank email.")


def run_mail_delete(host: Any, intent: AgentIntent, session: Any) -> ToolResult:
    if _testing(host, "allow_mail"):
        return ToolResult("Deleted the email.", speak="Deleted the email.")
    ok, _out = _osa(
        'tell application "Mail"\n'
        "  set msgs to selection\n"
        "  if (count of msgs) is 0 then error \"none\"\n"
        "  delete msgs\n"
        "end tell"
    )
    if not ok:
        return ToolResult("I couldn't delete that email. Select it in Mail and try again.", ok=False)
    return ToolResult("Deleted the email.", speak="Deleted the email.")


def run_message_ask(host: Any, intent: AgentIntent, session: Any) -> ToolResult:
    who = str((intent.args or {}).get("who") or "them")
    reply = f"What should I tell {who}?"
    return ToolResult(reply, speak=reply)


def run_meeting_move(host: Any, intent: AgentIntent, session: Any) -> ToolResult:
    from dropsort.agent.life_backends import get_backend
    from dropsort.agent.tools_ahead import _clock

    when = str((intent.args or {}).get("when") or "")
    hour, minute = _clock(when)
    if hour is None:
        return ToolResult("What time should I move the meeting to?", ok=False)
    if hour < 8 and not re.search(r"(?:am|pm)$", when):
        hour += 12
    try:
        backend = get_backend(host)
        start = datetime.now().replace(hour=0, minute=0, second=0, microsecond=0)
        events = [event for event in backend.list_events(start, start + timedelta(days=1)) if getattr(event, "at", None)]
    except Exception:
        return ToolResult("I couldn't read the calendar.", ok=False)
    upcoming = [event for event in events if event.at >= datetime.now() - timedelta(minutes=5)]
    choices = upcoming or events
    if not choices:
        return ToolResult("I couldn't find a meeting to move.", ok=False)
    if len(choices) > 1:
        names = ", ".join(event.title for event in choices[:4])
        return ToolResult(f"More than one meeting is on today: {names}.", ok=False)
    event = choices[0]
    new_start = event.at.replace(hour=hour, minute=minute, second=0, microsecond=0)
    duration = (event.end - event.at) if event.end and event.at else timedelta(hours=1)
    mover = getattr(backend, "move_event", None)
    try:
        if callable(mover):
            mover(event.id, new_start, new_start + duration)
        else:
            return ToolResult("I couldn't move that meeting.", ok=False)
    except Exception:
        return ToolResult(f"I couldn't move {event.title}.", ok=False)
    said = f"Moved {event.title} to {when}."
    return ToolResult(said, speak=said)


def run_selection_note(host: Any, intent: AgentIntent, session: Any) -> ToolResult:
    from dropsort.agent.life_backends import get_backend

    text = str(getattr(host, "selection_text", "") or "").strip()
    if not text and not os.environ.get("PYTEST_CURRENT_TEST"):
        from dropsort.agent.tools_next import _read_selection

        selected = _read_selection()
        if not selected.ok:
            return selected
        text = selected.reply
    if not text:
        return ToolResult("Nothing is selected.", ok=False)
    try:
        backend = get_backend(host)
        backend.add_note(text.splitlines()[0][:60], text)
    except Exception:
        return ToolResult("I couldn't save the selection to Notes.", ok=False)
    return ToolResult("Saved the selection to Notes.", speak="Saved the selection to Notes.")


def _article(session: Any) -> str:
    stored = getattr(session, "last_article", None) if session is not None else None
    if isinstance(stored, dict):
        return str(stored.get("text") or "")
    return ""


def run_code_explain(host: Any, intent: AgentIntent, session: Any) -> ToolResult:
    from dropsort.agent.tools_more import _ask_model, clean_summary_text

    text = str(getattr(host, "code_text", "") or "") or _article(session)
    if not text:
        return ToolResult("I couldn't read the code.", ok=False)
    answer = _ask_model(host, "Say what this code does in three short sentences.\n\n" + text[:4000], predict=220)
    if answer:
        answer = clean_summary_text(answer)
    from dropsort.agent.tools_think import finish_coding_answer

    solved = finish_coding_answer(host, session, "What does this code do?", answer, text[:2500])
    if not solved.ok:
        return ToolResult("I couldn't explain that code.", ok=False)
    return solved


def run_article_steps(host: Any, intent: AgentIntent, session: Any) -> ToolResult:
    text = _article(session)
    if not text:
        return ToolResult("Read the article first, then ask for the steps.", ok=False)
    lines = []
    for line in text.splitlines():
        stripped = line.strip()
        if re.match(r"^(?:\d+[\).]|step\s+\d+|[-*])\s+\S", stripped, re.I):
            lines.append(stripped)
    if not lines:
        from dropsort.agent.tools_more import _ask_model, clean_summary_text

        answer = _ask_model(host, "List the steps in this article, one per line.\n\n" + text[:5000], predict=400)
        if not answer:
            return ToolResult("I couldn't find steps in that article.", ok=False)
        return ToolResult(clean_summary_text(answer), speak="Here are the steps.")
    said = "\n".join(lines[:12])
    return ToolResult(said, speak="Here are the steps.")


def run_code_run(host: Any, intent: AgentIntent, session: Any) -> ToolResult:
    code = str(getattr(host, "code_text", "") or "")
    if not code:
        text = _article(session)
        blocks = re.findall(r"```(?:python)?\n(.*?)```", text, flags=re.S)
        code = blocks[0] if blocks else ""
    if not code.strip():
        return ToolResult("I couldn't find Python code to run.", ok=False)
    if re.search(r"\b(?:import\s+os|subprocess|socket|open\(|eval\(|exec\()", code):
        return ToolResult("I won't run that code.", ok=False)
    try:
        res = subprocess.run(
            [sys.executable, "-c", code],
            capture_output=True,
            text=True,
            timeout=8,
        )
    except Exception:
        return ToolResult("The code didn't finish.", ok=False)
    output = ((res.stdout or "") + (res.stderr or "")).strip() or "The code finished with no output."
    return ToolResult(output[:800], ok=res.returncode == 0, speak="The code finished.")


def run_days_until(host: Any, intent: AgentIntent, session: Any) -> ToolResult:
    when = str((intent.args or {}).get("when") or "").lower()
    today = datetime.now().date()
    if when == "tomorrow":
        days = 1
    elif when in _DAYS:
        days = (_DAYS[when] - today.weekday()) % 7
        if days == 0:
            days = 7
    elif when in {"christmas", "new year"}:
        if when == "christmas":
            target = today.replace(month=12, day=25)
            if target < today:
                target = target.replace(year=today.year + 1)
        else:
            target = today.replace(month=1, day=1)
            if target < today:
                target = target.replace(year=today.year + 1)
        days = (target - today).days
        if days == 0:
            said = f"{when.title()} is today."
            return ToolResult(said, speak=said)
    else:
        return ToolResult("Which day should I count until?", ok=False)
    label = "day" if days == 1 else "days"
    said = f"{days} {label} until {when}."
    return ToolResult(said, speak=said)


def run_define_word(host: Any, intent: AgentIntent, session: Any) -> ToolResult:
    from dropsort.agent.tools_more import _ask_model, clean_summary_text

    word = str((intent.args or {}).get("word") or "").strip()
    if not word:
        return ToolResult("Which word should I define?", ok=False)
    answer = _ask_model(host, f"Define {word} in one short sentence.", predict=60)
    if not answer:
        return ToolResult(f"I couldn't define {word}.", ok=False)
    answer = clean_summary_text(answer)
    return ToolResult(answer, speak=answer)


def run_translate_text(host: Any, intent: AgentIntent, session: Any) -> ToolResult:
    from dropsort.agent.tools_more import _ask_model, clean_summary_text

    text = str((intent.args or {}).get("text") or "").strip()
    lang = str((intent.args or {}).get("lang") or "English")
    if not text:
        return ToolResult("What should I translate?", ok=False)
    answer = _ask_model(host, f"Translate this into {lang}. Reply with only the translation.\n\n{text}", predict=80)
    if not answer:
        return ToolResult("I couldn't translate that.", ok=False)
    answer = clean_summary_text(answer)
    return ToolResult(answer, speak=answer)


def run_coin_flip(host: Any, intent: AgentIntent, session: Any) -> ToolResult:
    side = secrets.choice(("Heads", "Tails"))
    return ToolResult(side + ".", speak=side + ".")


HANDLERS_STEP = {
    "quit_front": run_quit_front,
    "display_off": run_display_off,
    "open_launchpad": run_open_launchpad,
    "notification_center": run_notification_center,
    "hidden_files": run_hidden_files,
    "stopwatch": run_stopwatch,
    "radio_status": run_radio_status,
    "cpu_users": run_cpu_users,
    "rename_ask": run_rename_ask,
    "where_file": run_where_file,
    "compress_file": run_compress_file,
    "copy_documents": run_copy_documents,
    "downloads_yesterday": run_downloads_yesterday,
    "save_image": run_save_image,
    "image_ocr": run_image_ocr,
    "image_rotate": run_image_rotate,
    "page_title": run_page_title,
    "page_html": run_page_html,
    "text_bigger": run_text_bigger,
    "mail_blank": run_mail_blank,
    "mail_delete": run_mail_delete,
    "message_ask": run_message_ask,
    "meeting_move": run_meeting_move,
    "selection_note": run_selection_note,
    "code_explain": run_code_explain,
    "article_steps": run_article_steps,
    "code_run": run_code_run,
    "days_until": run_days_until,
    "define_word": run_define_word,
    "translate_text": run_translate_text,
    "coin_flip": run_coin_flip,
}
