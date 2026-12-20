"""The next Mac, mail, page, and file capabilities Sunny can do when asked.

Risky actions only name the request here. The agent asks before lock, Wi-Fi off,
a message, a Terminal command, or putting a file back from the Trash.
"""

from __future__ import annotations

import difflib
import json
import os
import re
import subprocess
import sys
import tempfile
import urllib.request
from urllib.parse import urljoin
from datetime import datetime
from pathlib import Path
from typing import Any, List, Optional, Tuple

from dropsort.agent.rules_nlu import AgentIntent, restore_case
from dropsort.agent.tools import ToolResult, ToolSpec

TOOL_SPECS_MORE = {
    "find_page": ToolSpec(
        "find_page",
        "Find text on the page in front.",
        {"query": {"type": "string", "description": "Text to find"}},
        ("query",),
    ),
    "hide_thing": ToolSpec(
        "hide_thing",
        "Hide an app without quitting it.",
        {"target": {"type": "string", "description": "App name, or this"}},
        ("target",),
    ),
    "window_thing": ToolSpec(
        "window_thing",
        "Move or resize the window in front.",
        {"action": {"type": "string", "description": "left, right, bigger, smaller, or center"}},
        ("action",),
    ),
    "screenshot_thing": ToolSpec("screenshot_thing", "Save a screenshot of the window in front to the Desktop."),
    "system_thing": ToolSpec(
        "system_thing",
        "Mac controls: volume, brightness, Wi-Fi, Do Not Disturb, battery, or lock.",
        {
            "action": {"type": "string"},
            "value": {"type": "string"},
            "steps": {"type": "integer", "description": "Brightness notches, 1 when they say by one"},
        },
        ("action",),
    ),
    "mail_check": ToolSpec("mail_check", "Say what is unread in Mail."),
    "mail_reply": ToolSpec(
        "mail_reply",
        "Open a reply draft for the email in front. Does not send.",
        {"body": {"type": "string"}},
    ),
    "send_message": ToolSpec(
        "send_message",
        "Send a Messages text. Always confirm first.",
        {"to": {"type": "string"}, "body": {"type": "string"}},
        ("to", "body"),
    ),
    "music_thing": ToolSpec(
        "music_thing",
        "Play, pause, skip, or name the song in Music.",
        {"action": {"type": "string", "description": "play, pause, next, previous, or now"}},
        ("action",),
    ),
    "doc_read": ToolSpec(
        "doc_read",
        "Read or summarize the document in front, or a named Word, text, or markdown file.",
        {"action": {"type": "string", "description": "read or summarize"}, "query": {"type": "string"}, "focus": {"type": "string"}, "request": {"type": "string"}},
        ("action",),
    ),
    "image_read": ToolSpec(
        "image_read",
        "Read or summarize the image or screenshot in front, or a named image.",
        {"action": {"type": "string", "description": "read or summarize"}, "query": {"type": "string"}, "focus": {"type": "string"}, "request": {"type": "string"}},
        ("action",),
    ),
    "pdf_read": ToolSpec(
        "pdf_read",
        "Read or summarize the PDF in front, or a named PDF.",
        {"action": {"type": "string", "description": "read or summarize"}, "query": {"type": "string"}, "focus": {"type": "string"}, "request": {"type": "string"}},
        ("action",),
    ),
    "page_ask": ToolSpec(
        "page_ask",
        "Answer a question about the article or summary just read.",
        {"question": {"type": "string", "description": "The question about the article"}},
        ("question",),
    ),
    "page_think": ToolSpec(
        "page_think",
        "Summarize, translate, or explain the page or error in front. A summary follows the ask: how it works, examples, steps, or the whole piece.",
        {"action": {"type": "string", "description": "summarize, translate, or explain"}, "focus": {"type": "string", "description": "full, working, examples, or steps"}},
        ("action",),
    ),
    "fill_form": ToolSpec(
        "fill_form",
        "Type a value into a named field on the page in front.",
        {"field": {"type": "string"}, "text": {"type": "string"}},
        ("field", "text"),
    ),
    "compare_files": ToolSpec(
        "compare_files",
        "Compare two files and say how they differ.",
        {"left": {"type": "string"}, "right": {"type": "string"}},
        ("left", "right"),
    ),
    "restore_trash": ToolSpec(
        "restore_trash",
        "Put a named file back from the Trash. Always confirm first.",
        {"query": {"type": "string"}},
    ),
    "terminal_run": ToolSpec(
        "terminal_run",
        "Type a command into Terminal and run it. Always confirm first.",
        {"command": {"type": "string"}},
        ("command",),
    ),
}

_FIND = re.compile(
    r"^(?:please\s+)?(?:find|search(?: for)?)\s+(?P<query>.+?)\s+(?:on|in)\s+(?:this|the)\s+(?:page|screen|window)$"
    r"|^(?:please\s+)?find on (?:this|the) page\s+(?P<query2>.+)$"
)
_HIDE = re.compile(
    r"^(?:please\s+)?hide\s+(?:the\s+|my\s+)?(?P<app>.+?)(?:\s+app|\s+window)?$"
)
_WINDOW = re.compile(
    r"^(?:please\s+)?(?:"
    r"(?:move|put)\s+(?:the\s+|this\s+)?window\s+(?:to\s+the\s+)?(?P<side>left|right|center|centre)"
    r"|(?:make|resize)\s+(?:the\s+|this\s+)?window\s+(?P<size>bigger|smaller|larger)"
    r"|tile\s+(?:the\s+)?windows?"
    r")$"
)
_SHOT = re.compile(r"^(?:please\s+)?(?:take\s+)?(?:a\s+)?screenshot(?:\s+(?:this|the window|the screen))?$")
_BRIGHT = re.compile(
    r"^(?:please\s+)?(?:"
    r"(?P<down>reduce|lower|decrease|dim|turn down|bring down)\s+(?:the\s+)?(?:screen\s+)?brightness"
    r"|(?P<up>increase|raise|boost|turn up|bring up)\s+(?:the\s+)?(?:screen\s+)?brightness"
    r"|(?:make\s+)?(?:the\s+)?(?:screen|display)\s+(?P<adj>brighter|dimmer)"
    r"|brightness\s+(?P<dir>up|down)"
    r"|turn\s+(?P<turn>up|down)\s+(?:the\s+)?brightness"
    r"|(?P<word>brighter|dimmer)"
    r")"
    r"(?:\s+(?:by\s+)?(?P<n>\d+|one|two|three|four|a bit|a little)(?:\s+(?:step|steps|notch|notches))?)?$"
)
_STEP_WORDS = {"one": 1, "two": 2, "three": 3, "four": 4, "a bit": 1, "a little": 1}
_SYSTEM = re.compile(
    r"^(?:please\s+)?(?:"
    r"(?P<vol>volume up|turn up the volume|louder|volume down|turn down the volume|quieter|mute the sound|unmute the sound)"
    r"|(?P<bright>brightness up|turn up the brightness|brighter|brightness down|turn down the brightness|dimmer)"
    r"|(?:turn\s+)?(?P<wifi>wi fi|wifi|wi-fi)\s+(?P<wifi_on>on|off)"
    r"|(?P<dnd>do not disturb|focus on|focus off)"
    r"|(?P<batt>battery|what is the battery|how much battery|battery level)"
    r"|(?P<lock>lock the screen|lock the mac|lock my mac)"
    r")$"
)
_MAIL_CHECK = re.compile(
    r"^(?:please\s+)?(?:check|read|open)\s+(?:my\s+)?(?:mail|email|inbox|e mail)$"
    r"|^(?:any|what)\s+(?:new\s+)?(?:mail|email)$"
)
_MAIL_REPLY = re.compile(
    r"^(?:please\s+)?reply(?:\s+to)?(?:\s+(?:this|the))?\s+(?:email|mail|message)(?:\s+(?:with|saying)\s+(?P<body>.+))?$"
)
_MESSAGE = re.compile(
    r"^(?:please\s+)?(?:send\s+)?(?:a\s+)?(?:message|text|imessage)\s+(?:to\s+)?(?P<to>.+?)\s+(?:saying|that says|:)\s+(?P<body>.+)$"
    r"|^(?:please\s+)?text\s+(?P<to2>.+?)\s+(?P<body2>.+)$"
)
_MUSIC = re.compile(
    r"^(?:please\s+)?(?:"
    r"(?P<pause>pause|stop)\s+(?:the\s+)?(?:music|song|track)"
    r"|(?P<play>play|resume)\s+(?:the\s+)?(?:music|song|track)"
    r"|(?P<next>next song|next track|skip(?: this)?(?: song| track)?)"
    r"|(?P<prev>previous song|previous track|last song)"
    r"|(?P<now>what song is playing|what(?: s| is) playing|what song is this)"
    r")$"
)
_PAGE = re.compile(
    r"^(?:please\s+)?(?:"
    r"(?P<sum>summarize|summarise|summary of)\s+(?:this|the)\s+(?:page|screen|window|article|code|function|file)"
    r"|(?P<tr>translate)\s+(?:this|the)\s+(?:page|screen|window|article)(?:\s+(?:to|into)\s+(?P<lang>\w+))?"
    r"|(?P<err>explain)\s+(?:this|the)\s+(?:error|screen|page|window|code|function|bug)"
    r")$"
)
_FILL = re.compile(
    r"^(?:please\s+)?(?:fill|type)\s+(?:in\s+)?(?:the\s+)?(?P<field>.+?)\s+(?:with|as)\s+(?P<text>.+)$"
)
_COMPARE = re.compile(
    r"^(?:please\s+)?(?:compare|diff)\s+(?P<left>.+?)\s+(?:and|with|to)\s+(?P<right>.+)$"
)
_RESTORE = re.compile(
    r"^(?:please\s+)?(?:restore|put back|recover)\s+(?P<query>.+?)\s+from\s+(?:the\s+)?trash$"
    r"|^(?:please\s+)?restore from trash(?:\s+(?P<query2>.+))?$"
)
_TERMINAL = re.compile(
    r"^(?:please\s+)?(?:run|type)\s+(?P<command>.+?)\s+in\s+(?:the\s+)?terminal$"
)
_BLOCKED_CMD = re.compile(
    r"(?:^|[;&|]\s*)(?:rm\s+-rf\s+/|mkfs|diskutil\s+erase|shutdown|reboot|halt)\b",
    re.I,
)


def _focused_summary(text: str) -> Optional[AgentIntent]:
    focus = summary_focus(text)
    if focus == "full":
        return None
    if not re.search(r"\b(summarize|summarise|summary)\b", text) and not (
        focus == "examples" and re.search(r"\bexamples? from\b", text)
    ):
        return None
    if re.search(r"\b(file|folder|downloads|document|pdf|contract)\b", text) and not re.search(
        r"\b(article|page|post|screen|window)\b", text
    ):
        return None
    if focus == "examples" and not re.search(r"\b(article|page|post|screen|this)\b", text):
        return None
    return AgentIntent("page_think", args={"action": "summarize", "focus": focus, "request": text})


def parse_doc_read(text: str) -> Optional[AgentIntent]:
    asked = " ".join((text or "").strip().split())
    noun = r"(?:document|docx|word file|word document|text file|markdown|md file)"
    if re.match(rf"^(?:please\s+)?(?:read|read out)\s+(?:this|the|that)\s+{noun}$", asked):
        return AgentIntent("doc_read", args={"action": "read", "request": asked})
    summary = re.match(
        rf"^(?:please\s+)?(?:summarize|summarise|summary of)\s+(?:this|the|that)\s+{noun}"
        r"(?:\s+and)?(?:\s+only)?(?:\s+(?:how it works|the working|the examples|the steps))?$",
        asked,
    )
    if summary:
        focus = summary_focus(asked)
        args = {"action": "summarize", "request": asked}
        if focus != "full":
            args["focus"] = focus
        return AgentIntent("doc_read", args=args)
    return None


def parse_image_read(text: str) -> Optional[AgentIntent]:
    asked = " ".join((text or "").strip().split())
    if re.match(
        r"^(?:please\s+)?(?:read|read out)\s+(?:this|the|that)\s+(?:image|screenshot|picture|photo)(?:\s+file)?$"
        r"|^(?:what(?: s| is)? in|describe|ocr)\s+(?:this|the|that)\s+(?:image|screenshot|picture|photo)$",
        asked,
    ):
        return AgentIntent("image_read", args={"action": "read", "request": asked})
    summary = re.match(
        r"^(?:please\s+)?(?:summarize|summarise|summary of)\s+(?:this|the|that)\s+(?:image|screenshot|picture|photo)"
        r"(?:\s+and)?(?:\s+only)?(?:\s+(?:how it works|the working|the examples|the steps))?$",
        asked,
    )
    if summary:
        focus = summary_focus(asked)
        args = {"action": "summarize", "request": asked}
        if focus != "full":
            args["focus"] = focus
        return AgentIntent("image_read", args=args)
    return None


def parse_pdf_read(text: str) -> Optional[AgentIntent]:
    asked = " ".join((text or "").strip().split())
    if re.match(r"^(?:please\s+)?(?:read|read out)\s+(?:this|the|that)\s+pdf(?:\s+file)?$", asked):
        return AgentIntent("pdf_read", args={"action": "read", "request": asked})
    summary = re.match(
        r"^(?:please\s+)?(?:summarize|summarise|summary of)\s+(?:this|the|that)\s+pdf(?:\s+file)?"
        r"(?:\s+and)?(?:\s+only)?(?:\s+(?:how it works|the working|the examples|the steps))?$",
        asked,
    )
    if summary:
        focus = summary_focus(asked)
        args = {"action": "summarize", "request": asked}
        if focus != "full":
            args["focus"] = focus
        return AgentIntent("pdf_read", args=args)
    return None


def parse_page_ask(text: str) -> Optional[AgentIntent]:
    asked = " ".join((text or "").strip().split())
    if not asked:
        return None
    if re.search(r"\b(summarize|summarise|summary of)\b", asked):
        return None
    patterns = (
        r"^(?:what|which)\s+(?:did|does|do)\s+(?:the\s+|this\s+)?(?:article|page|pdf|image|screenshot|document|summary)\s+say(?:\s+about\s+.+)?$",
        r"^according to the\s+(?:article|page|summary),?\s+.+$",
        r"^(?:what|which)\s+(?:were|are)\s+the\s+examples(?:\s+in\s+(?:this|the)\s+(?:article|page))?$",
        r"^explain the\s+(?:first|second|third|fourth|fifth|\d+)(?:st|nd|rd|th)?\s+step$",
        r"^what was the\s+(?:first|second|third|fourth|fifth|\d+)(?:st|nd|rd|th)?\s+step$",
        r"^from the\s+(?:article|page|summary),?\s+.+$",
    )
    if any(re.match(pattern, asked) for pattern in patterns):
        return AgentIntent("page_ask", args={"question": asked})
    return None


def parse_more(cmd: str, raw: str = "") -> Optional[AgentIntent]:
    text = " ".join((cmd or "").strip().split())
    if not text:
        return None
    from dropsort.agent.tools_batch import parse_batch

    batch = parse_batch(text, raw=raw or "")
    if batch is not None:
        return batch
    asked = parse_page_ask(text)
    if asked is not None:
        return asked
    pdf = parse_pdf_read(text)
    if pdf is not None:
        return pdf
    image = parse_image_read(text)
    if image is not None:
        return image
    doc = parse_doc_read(text)
    if doc is not None:
        return doc
    found = _FIND.match(text)
    if found:
        query = (found.group("query") or found.group("query2") or "").strip()
        if query:
            return AgentIntent("find_page", args={"query": restore_case(raw, query) if raw else query})
    hidden = _HIDE.match(text)
    if hidden:
        app = hidden.group("app").strip()
        if app and app not in {"sunny", "agent", "dropsort", "yourself", "the agent"}:
            return AgentIntent("hide_thing", args={"target": app})
    window = _WINDOW.match(text)
    if window:
        if window.group("side"):
            action = "center" if window.group("side") in {"center", "centre"} else window.group("side")
        elif window.group("size"):
            action = "bigger" if window.group("size") in {"bigger", "larger"} else "smaller"
        else:
            action = "left"
        return AgentIntent("window_thing", args={"action": action})
    if _SHOT.match(text):
        return AgentIntent("screenshot_thing")
    bright = _BRIGHT.match(text)
    if bright:
        up = bool(bright.group("up") or bright.group("adj") == "brighter" or bright.group("dir") == "up" or bright.group("turn") == "up" or bright.group("word") == "brighter")
        steps = 1
        raw_steps = bright.group("n") or ""
        if raw_steps.isdigit():
            steps = max(1, min(8, int(raw_steps)))
        elif raw_steps in _STEP_WORDS:
            steps = _STEP_WORDS[raw_steps]
        return AgentIntent("system_thing", args={"action": "brightness", "value": "up" if up else "down", "steps": steps})
    system = _SYSTEM.match(text)
    if system:
        return AgentIntent("system_thing", args=_system_args(system))
    if _MAIL_CHECK.match(text):
        return AgentIntent("mail_check")
    reply = _MAIL_REPLY.match(text)
    if reply:
        body = (reply.group("body") or "").strip()
        return AgentIntent("mail_reply", args={"body": restore_case(raw, body) if raw and body else body})
    message = _MESSAGE.match(text)
    if message:
        to = (message.group("to") or message.group("to2") or "").strip()
        body = (message.group("body") or message.group("body2") or "").strip()
        if to and body and to not in {"me", "them"}:
            return AgentIntent("send_message", args={"to": to, "body": body})
    music = _MUSIC.match(text)
    if music:
        if music.group("pause"):
            action = "pause"
        elif music.group("play"):
            action = "play"
        elif music.group("next"):
            action = "next"
        elif music.group("prev"):
            action = "previous"
        else:
            action = "now"
        return AgentIntent("music_thing", args={"action": action})
    focused = _focused_summary(text)
    if focused is not None:
        return focused
    page = _PAGE.match(text)
    if page:
        if page.group("sum"):
            action = "summarize"
        elif page.group("tr"):
            action = "translate"
        else:
            action = "explain"
        args = {"action": action, "request": text}
        if page.groupdict().get("lang"):
            args["lang"] = page.group("lang")
        return AgentIntent("page_think", args=args)
    filled = _FILL.match(text)
    if filled and filled.group("field").strip() not in {"it", "this", "that"}:
        field = filled.group("field").strip()
        value = filled.group("text").strip()
        if raw:
            value = restore_case(raw, value) or value
        return AgentIntent("fill_form", args={"field": field, "text": value})
    compared = _COMPARE.match(text)
    if compared:
        return AgentIntent("compare_files", args={"left": compared.group("left").strip(), "right": compared.group("right").strip()})
    restored = _RESTORE.match(text)
    if restored:
        query = (restored.group("query") or restored.group("query2") or "").strip()
        return AgentIntent("restore_trash", args={"query": query})
    terminal = _TERMINAL.match(text)
    if terminal:
        command = terminal.group("command").strip()
        if raw:
            command = restore_case(raw, command) or command
        return AgentIntent("terminal_run", args={"command": command})
    return None


def _system_args(match: re.Match) -> dict:
    if match.group("vol"):
        word = match.group("vol")
        if word in {"volume up", "turn up the volume", "louder"}:
            return {"action": "volume", "value": "up"}
        if word in {"volume down", "turn down the volume", "quieter"}:
            return {"action": "volume", "value": "down"}
        if word == "unmute the sound":
            return {"action": "volume", "value": "unmute"}
        return {"action": "volume", "value": "mute"}
    if match.group("bright"):
        word = match.group("bright")
        up = word in {"brightness up", "turn up the brightness", "brighter"}
        return {"action": "brightness", "value": "up" if up else "down", "steps": 1}
    if match.group("wifi"):
        return {"action": "wifi", "value": match.group("wifi_on")}
    if match.group("dnd"):
        return {"action": "dnd", "value": "off" if match.group("dnd") == "focus off" else "on"}
    if match.group("batt"):
        return {"action": "battery"}
    return {"action": "lock"}


def more_needs_confirm(intent: AgentIntent) -> Optional[str]:
    action = intent.action
    args = intent.args or {}
    if action == "system_thing" and args.get("action") == "lock":
        return "Lock the screen?"
    if action == "system_thing" and args.get("action") == "wifi" and args.get("value") == "off":
        return "Turn Wi-Fi off?"
    if action == "send_message":
        return f"Send that message to {args.get('to') or 'them'}?"
    if action == "terminal_run":
        command = str(args.get("command") or "")
        return f"Run this in Terminal?\n{command}"
    if action == "restore_trash":
        query = str(args.get("query") or "that file")
        return f"Put {query} back from the Trash?"
    return None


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


def run_find_page(host: Any, intent: AgentIntent, session: Any) -> ToolResult:
    from dropsort.agent.screen_look import front_window
    from dropsort.agent.screen_type import type_into_front
    from dropsort.agent.tools_screen import _chord

    problem = _mac_only("Finding text")
    if problem:
        return problem
    query = str((intent.args or {}).get("query") or "").strip()
    if not query:
        return ToolResult("What should I find on the page?", ok=False)
    window = front_window()
    if window is None:
        return ToolResult("I couldn't find a window in front.", ok=False)
    if not _chord(window.pid, 3, command=True):  # F
        return ToolResult("The find bar didn't open.", ok=False)
    ok, reply = type_into_front(query, "Find", replace=True)
    if not ok:
        return ToolResult(reply, ok=False, speak=reply)
    said = f"Looking for {query} in {window.app}."
    return ToolResult(said, speak=said, suggestions=[("What's on my screen", "what's on my screen")])


def run_hide_thing(host: Any, intent: AgentIntent, session: Any) -> ToolResult:
    from dropsort.agent.tools_launch import _activate_pid, _app_path_for, _front_app_name, _running_pid

    problem = _mac_only("Hiding an app")
    if problem:
        return problem
    target = str((intent.args or {}).get("target") or "this").strip()
    if target.lower() in {"this", "this app", "it"}:
        target = _front_app_name()
    bundle = _app_path_for(target)
    name = bundle.stem if bundle is not None else target
    pid = _running_pid(name) or _running_pid(target)
    if pid <= 0:
        reply = f"{name} isn't open."
        return ToolResult(reply, ok=False, speak=reply)
    _activate_pid(pid)
    ok, _out = _osa(f'tell application "System Events" to set visible of process "{name}" to false')
    if not ok:
        reply = f"I couldn't hide {name}."
        return ToolResult(reply, ok=False, speak=reply)
    reply = f"Hid {name}."
    return ToolResult(reply, speak=reply, suggestions=[(f"Switch to {name}", f"switch to {name}")])


def run_window_thing(host: Any, intent: AgentIntent, session: Any) -> ToolResult:
    from dropsort.agent.screen_look import front_window

    problem = _mac_only("Moving the window")
    if problem:
        return problem
    window = front_window()
    if window is None:
        return ToolResult("I couldn't find a window in front.", ok=False)
    action = str((intent.args or {}).get("action") or "left")
    width = max(window.width, 400)
    height = max(window.height, 300)
    x = int(window.x)
    y = int(window.y)
    if action == "left":
        x, width = 0, max(640, width)
    elif action == "right":
        x = max(0, width // 2)
    elif action == "center":
        x = max(0, x)
    elif action == "bigger":
        width = int(width * 1.15)
        height = int(height * 1.15)
    elif action == "smaller":
        width = max(480, int(width * 0.85))
        height = max(320, int(height * 0.85))
    script = (
        'tell application "System Events"\n'
        f'  tell process "{window.app}"\n'
        f"    set position of window 1 to {{{x}, {y}}}\n"
        f"    set size of window 1 to {{{width}, {height}}}\n"
        "  end tell\n"
        "end tell"
    )
    ok, _out = _osa(script)
    if not ok:
        reply = "The window didn't move."
        return ToolResult(reply, ok=False, speak=reply)
    said = {
        "left": "Moved the window left.",
        "right": "Moved the window right.",
        "center": "Centered the window.",
        "bigger": "Made the window bigger.",
        "smaller": "Made the window smaller.",
    }.get(action, "Moved the window.")
    return ToolResult(f"{said[:-1]} in {window.app}.", speak=said)


def run_screenshot_thing(host: Any, intent: AgentIntent, session: Any) -> ToolResult:
    from dropsort.agent.screen_look import capture_window, front_window

    problem = _mac_only("A screenshot")
    if problem:
        return problem
    window = front_window()
    if window is None:
        return ToolResult("I couldn't find a window in front.", ok=False)
    stamp = datetime.now().strftime("%Y-%m-%d at %H.%M.%S")
    dest = Path.home() / "Desktop" / f"Sunny screenshot {stamp}.png"
    if not capture_window(window, dest):
        reply = "The screenshot didn't save."
        return ToolResult(reply, ok=False, speak=reply)
    reply = f"Saved a screenshot of {window.app} to the Desktop."
    return ToolResult(reply, speak=reply, suggestions=[("Open", f"open {dest.name}")])


def run_system_thing(host: Any, intent: AgentIntent, session: Any) -> ToolResult:
    problem = _mac_only("That Mac control")
    if problem:
        return problem
    action = str((intent.args or {}).get("action") or "")
    value = str((intent.args or {}).get("value") or "")
    if action == "volume":
        if value == "set":
            return _volume_set((intent.args or {}).get("level"))
        steps = 1
        try:
            steps = max(1, min(8, int((intent.args or {}).get("steps") or 1)))
        except (TypeError, ValueError):
            steps = 1
        return _volume(value, steps)
    if action == "brightness":
        if value == "set":
            return _brightness_set((intent.args or {}).get("level"))
        steps = 1
        try:
            steps = max(1, min(8, int((intent.args or {}).get("steps") or 1)))
        except (TypeError, ValueError):
            steps = 1
        return _brightness(value, steps)
    if action == "wifi":
        return _wifi(value)
    if action == "dnd":
        return _dnd(value)
    if action == "battery":
        return _battery()
    if action == "lock":
        try:
            subprocess.run(
                ["/System/Library/CoreServices/Menu Extras/User.menu/Contents/Resources/CGSession", "-suspend"],
                capture_output=True,
                timeout=8,
            )
        except Exception:
            return ToolResult("I couldn't lock the screen.", ok=False)
        return ToolResult("Locked the screen.", speak="Locked.")
    return ToolResult("I don't know that Mac control.", ok=False)


def _volume_set(level: Any) -> ToolResult:
    try:
        want = max(0, min(100, int(level)))
    except (TypeError, ValueError):
        return ToolResult("What volume should I set?", ok=False)
    _osa(f"set volume output volume {want}")
    ok, current = _osa("output volume of (get volume settings)")
    try:
        now = int(float(current)) if ok and current else None
    except ValueError:
        now = None
    if now is None or abs(now - want) > 1:
        return ToolResult("The volume didn't change.", ok=False)
    said = f"Volume {now}."
    return ToolResult(said, speak=said)


def _brightness_set(level: Any) -> ToolResult:
    try:
        want = max(0, min(100, int(level)))
    except (TypeError, ValueError):
        return ToolResult("What brightness should I set?", ok=False)
    if not _set_brightness(want / 100.0):
        return ToolResult("The brightness didn't change.", ok=False)
    after = _brightness_level()
    if after is None or abs(after * 100 - want) > 8:
        return ToolResult("The brightness didn't change.", ok=False)
    said = f"Brightness {round(after * 100)}%."
    return ToolResult(said, speak=said)


def _volume(value: str, steps: int = 1) -> ToolResult:
    ok, current = _osa("output volume of (get volume settings)")
    try:
        level = int(float(current)) if ok and current else 50
    except ValueError:
        level = 50
    if value == "mute":
        _osa("set volume with output muted")
        ok_muted, muted = _osa("output muted of (get volume settings)")
        if ok_muted and muted.lower() not in {"true", "yes"}:
            return ToolResult("The Mac didn't mute.", ok=False, speak="The Mac didn't mute.")
        return ToolResult("Muted the Mac.", speak="Muted.")
    if value == "unmute":
        _osa("set volume without output muted")
        ok_muted, muted = _osa("output muted of (get volume settings)")
        if ok_muted and muted.lower() in {"true", "yes"}:
            return ToolResult("The sound is still muted.", ok=False, speak="The sound is still muted.")
        return ToolResult("Sound is on.", speak="Sound is on.")
    jump = 6 * max(1, steps)
    level = min(100, level + jump) if value == "up" else max(0, level - jump)
    _osa(f"set volume output volume {level}")
    said = f"Volume {level}."
    return ToolResult(said, speak=said)


def _brightness_level() -> Optional[float]:
    try:
        import ctypes
        from ctypes import POINTER, byref, c_float, c_int

        display_services = ctypes.cdll.LoadLibrary(
            "/System/Library/PrivateFrameworks/DisplayServices.framework/DisplayServices"
        )
        core = ctypes.cdll.LoadLibrary("/System/Library/Frameworks/CoreGraphics.framework/CoreGraphics")
        core.CGMainDisplayID.restype = ctypes.c_uint32
        get_brightness = display_services.DisplayServicesGetBrightness
        get_brightness.argtypes = [ctypes.c_uint32, POINTER(c_float)]
        get_brightness.restype = c_int
        level = c_float()
        if get_brightness(core.CGMainDisplayID(), byref(level)) != 0:
            return None
        return float(level.value)
    except Exception:
        return None


def _set_brightness(level: float) -> bool:
    try:
        import ctypes
        from ctypes import c_float, c_int

        display_services = ctypes.cdll.LoadLibrary(
            "/System/Library/PrivateFrameworks/DisplayServices.framework/DisplayServices"
        )
        core = ctypes.cdll.LoadLibrary("/System/Library/Frameworks/CoreGraphics.framework/CoreGraphics")
        core.CGMainDisplayID.restype = ctypes.c_uint32
        set_brightness = display_services.DisplayServicesSetBrightness
        set_brightness.argtypes = [ctypes.c_uint32, c_float]
        set_brightness.restype = c_int
        clamped = max(0.0, min(1.0, float(level)))
        return set_brightness(core.CGMainDisplayID(), c_float(clamped)) == 0
    except Exception:
        return False


def _brightness(value: str, steps: int = 1) -> ToolResult:
    before = _brightness_level()
    if before is None:
        reply = "I couldn't read the brightness."
        return ToolResult(reply, ok=False, speak=reply)
    # A Mac brightness key moves the screen by one sixteenth.
    delta = (1.0 / 16.0) * max(1, steps)
    target = min(1.0, before + delta) if value == "up" else max(0.0, before - delta)
    if abs(target - before) < 0.01:
        reply = "Brightness is already at the highest." if value == "up" else "Brightness is already at the lowest."
        return ToolResult(reply, speak=reply)
    if not _set_brightness(target):
        reply = "The brightness didn't change."
        return ToolResult(reply, ok=False, speak=reply)
    after = _brightness_level()
    if after is None or (value == "up" and after <= before + 0.01) or (value == "down" and after >= before - 0.01):
        reply = "The brightness didn't change."
        return ToolResult(reply, ok=False, speak=reply)
    direction = "up" if value == "up" else "down"
    said = f"Brightness {direction}."
    if steps == 1:
        said = f"Brightness {direction} one step."
    return ToolResult(said, speak=said)


def _wifi_device() -> str:
    try:
        res = subprocess.run(["networksetup", "-listallhardwareports"], capture_output=True, text=True, timeout=8)
    except Exception:
        return "en0"
    lines = (res.stdout or "").splitlines()
    for i, line in enumerate(lines):
        if "Wi-Fi" in line or "AirPort" in line:
            for follow in lines[i : i + 3]:
                if follow.startswith("Device:"):
                    return follow.split(":", 1)[1].strip() or "en0"
    return "en0"


def _wifi(value: str) -> ToolResult:
    device = _wifi_device()
    state = "on" if value == "on" else "off"
    try:
        res = subprocess.run(
            ["networksetup", "-setairportpower", device, state],
            capture_output=True,
            text=True,
            timeout=8,
        )
    except Exception:
        return ToolResult("Wi-Fi didn't change.", ok=False)
    if res.returncode != 0:
        return ToolResult("Wi-Fi didn't change.", ok=False)
    try:
        check = subprocess.run(
            ["networksetup", "-getairportpower", device],
            capture_output=True,
            text=True,
            timeout=8,
        )
        power = (check.stdout or "").lower()
    except Exception:
        power = ""
    if power and ((" on" in power) != (state == "on")):
        return ToolResult("Wi-Fi didn't change.", ok=False)
    said = f"Wi-Fi {state}."
    return ToolResult(said, speak=said)


def _dnd_state() -> Optional[bool]:
    ok, desc = _osa(
        'tell application "System Events" to tell process "ControlCenter" to get description of menu bar item "Focus" of menu bar 1'
    )
    text = (desc or "").strip().lower()
    if ok and text:
        if any(word in text for word in ("do not disturb", "dnd on", "focus on", " on")):
            if " off" in text and " on" not in text:
                return False
            return True
        if any(word in text for word in ("focus off", "dnd off", " off")):
            return False
    return None


def _dnd(value: str) -> ToolResult:
    want_on = value != "off"
    before = _dnd_state()
    if before is not None and before == want_on:
        said = "Do Not Disturb is on." if want_on else "Do Not Disturb is off."
        return ToolResult(said, speak=said)
    ok, _out = _osa(
        'tell application "System Events" to tell process "ControlCenter" to click menu bar item "Focus" of menu bar 1'
    )
    if not ok:
        reply = "I couldn't change Do Not Disturb."
        return ToolResult(reply, ok=False, speak=reply)
    after = _dnd_state()
    if after is not None and after != want_on:
        _osa(
            'tell application "System Events" to tell process "ControlCenter" to click menu bar item "Focus" of menu bar 1'
        )
        after = _dnd_state()
    if after is not None and after != want_on:
        reply = "Do Not Disturb didn't change."
        return ToolResult(reply, ok=False, speak=reply)
    said = "Do Not Disturb is on." if want_on else "Do Not Disturb is off."
    return ToolResult(said, speak=said)


def _battery() -> ToolResult:
    try:
        res = subprocess.run(["pmset", "-g", "batt"], capture_output=True, text=True, timeout=6)
    except Exception:
        return ToolResult("I couldn't read the battery.", ok=False)
    match = re.search(r"(\d+)%", res.stdout or "")
    if not match:
        return ToolResult("I couldn't read the battery.", ok=False)
    said = f"Battery {match.group(1)}%."
    charging = "charging" in (res.stdout or "").lower() or "AC Power" in (res.stdout or "")
    if charging:
        said = f"Battery {match.group(1)}%, charging."
    return ToolResult(said, speak=said)


def run_mail_check(host: Any, intent: AgentIntent, session: Any) -> ToolResult:
    problem = _mac_only("Checking Mail")
    if problem:
        return problem
    ok, unread = _osa('tell application "Mail" to get unread count of inbox')
    if not ok:
        return ToolResult("I couldn't read Mail. If macOS asked about controlling Mail, allow it and try again.", ok=False)
    ok2, subjects = _osa(
        'tell application "Mail"\n'
        "  set out to \"\"\n"
        "  set msgs to messages of inbox\n"
        "  set n to count of msgs\n"
        "  if n > 5 then set n to 5\n"
        "  repeat with i from 1 to n\n"
        "    set out to out & subject of item i of msgs & linefeed\n"
        "  end repeat\n"
        "  return out\n"
        "end tell"
    )
    lines = [line.strip() for line in (subjects or "").splitlines() if line.strip()] if ok2 else []
    reply = f"{unread or '0'} unread in Mail."
    if lines:
        reply += "\n" + "\n".join(lines[:5])
    return ToolResult(reply, speak=f"{unread or '0'} unread in Mail.", suggestions=[("Reply to this email", "reply to this email")])


def run_mail_reply(host: Any, intent: AgentIntent, session: Any) -> ToolResult:
    problem = _mac_only("Replying in Mail")
    if problem:
        return problem
    body = str((intent.args or {}).get("body") or "").strip()
    script = (
        'tell application "Mail"\n'
        "  set chosen to missing value\n"
        "  try\n"
        "    set chosen to item 1 of (get selection)\n"
        "  end try\n"
        "  if chosen is missing value then\n"
        "    if (count of messages of inbox) is 0 then return \"none\"\n"
        "    set chosen to message 1 of inbox\n"
        "  end if\n"
        "  set r to reply chosen with opening window\n"
    )
    if body:
        quoted = body.replace("\\", "\\\\").replace('"', '\\"')
        script += f'  set content of r to "{quoted}"\n'
    script += '  return "ok"\nend tell'
    ok, said = _osa(script, timeout=25)
    if not ok or said == "none":
        reply = "I couldn't open a reply in Mail."
        return ToolResult(reply, ok=False, speak=reply)
    return ToolResult(
        "Reply draft ready in Mail. I haven't sent it.",
        speak="The reply is ready in Mail. I haven't sent it.",
        suggestions=[("Send the email", "send the email")],
    )


def run_send_message(host: Any, intent: AgentIntent, session: Any) -> ToolResult:
    problem = _mac_only("Sending a message")
    if problem:
        return problem
    to = str((intent.args or {}).get("to") or "").replace('"', "")
    body = str((intent.args or {}).get("body") or "").replace("\\", "\\\\").replace('"', '\\"')
    if not to or not body:
        return ToolResult("Who should I message, and what should I say?", ok=False)
    script = (
        'tell application "Messages"\n'
        "  set targetService to 1st service whose service type = iMessage\n"
        f'  set targetBuddy to buddy "{to}" of targetService\n'
        f'  send "{body}" to targetBuddy\n'
        "end tell"
    )
    ok, _out = _osa(script, timeout=20)
    if not ok:
        reply = f"I couldn't send that message to {to}."
        return ToolResult(reply, ok=False, speak=reply)
    reply = f"Sent the message to {to}."
    return ToolResult(reply, speak="Sent.")


def run_music_thing(host: Any, intent: AgentIntent, session: Any) -> ToolResult:
    problem = _mac_only("Music")
    if problem:
        return problem
    action = str((intent.args or {}).get("action") or "now")
    if action == "now":
        ok, name = _osa('tell application "Music" to get name of current track')
        artist_ok, artist = _osa('tell application "Music" to get artist of current track')
        if not ok or not name:
            return ToolResult("Nothing is playing in Music.", ok=False)
        said = f"{name} by {artist}." if artist_ok and artist else name
        return ToolResult(said, speak=said)
    verb = {"play": "play", "pause": "pause", "next": "next track", "previous": "previous track"}.get(action, "playpause")
    ok, _out = _osa(f'tell application "Music" to {verb}')
    if not ok:
        reply = "Music didn't respond."
        return ToolResult(reply, ok=False, speak=reply)
    said = {
        "play": "Playing.",
        "pause": "Paused the music.",
        "next": "Next song.",
        "previous": "Previous song.",
    }.get(action, "Done.")
    return ToolResult(said, speak=said)


def _page_text(host: Any) -> Tuple[str, str]:
    from dropsort.agent.screen_look import front_window
    from dropsort.agent.tools_screen import front_article_text

    window = front_window()
    app = window.app if window is not None else "the window"
    text = front_article_text(host, window) if window is not None else ""
    return app, text


_HTML_TAG = re.compile(
    r"</?(?:br|p|div|span|b|i|strong|em|ul|ol|li|h[1-6]|table|thead|tbody|tr|td|th|code|pre|hr|a)\b[^>]*>",
    re.I,
)


def summary_focus(request: str) -> str:
    text = " ".join((request or "").lower().split())
    if re.search(r"\bexamples?\b", text):
        return "examples"
    if re.search(r"\b(working|how (?:it|this|that) works|how the .+ works)\b", text):
        return "working"
    if re.search(r"\b(steps?|setup|set up|install)\b", text) and re.search(r"\b(only|just|summary|summarize|summarise)\b", text):
        return "steps"
    return "full"


def summary_title(focus: str) -> str:
    return {"working": "How it works", "examples": "Examples", "steps": "Steps"}.get(focus, "Summary")


def clean_summary_text(text: str) -> str:
    """Turn model markup into plain lines the card can show."""
    import html as html_lib

    raw = html_lib.unescape(text or "")
    raw = re.sub(r"<br\s*/?>", " · ", raw, flags=re.I)
    raw = _HTML_TAG.sub("", raw)
    raw = raw.replace("```", "")
    lines = []
    for line in raw.splitlines():
        stripped = line.strip()
        if not stripped or stripped in {"---", "***", "___"}:
            if lines and lines[-1] != "":
                lines.append("")
            continue
        if re.fullmatch(r"\|?[\s:|-]+\|?", stripped):
            continue
        if stripped.startswith("|") and stripped.count("|") >= 2:
            cells = [re.sub(r"\*\*", "", cell).replace("`", "").strip() for cell in stripped.strip("|").split("|")]
            cells = [cell for cell in cells if cell]
            if not cells:
                continue
            if all(len(cell) <= 22 and "." not in cell and "•" not in cell for cell in cells):
                continue
            if cells[0].isdigit() and len(cells) > 1:
                cells = cells[1:]
            joined = " — ".join(cell.lstrip("• ").strip() for cell in cells)
            lines.append("- " + joined)
            continue
        plain = stripped.replace("`", "")
        if plain.startswith("•"):
            plain = "- " + plain.lstrip("• ").strip()
        lines.append(plain)
    cleaned = "\n".join(lines)
    cleaned = cleaned.replace(" · ", "\n")
    cleaned = re.sub(r"(?m)^•\s*", "- ", cleaned)
    cleaned = re.sub(r"\n{3,}", "\n\n", cleaned)
    return cleaned.strip()


def _summary_instruction(request: str, focus: str) -> str:
    asked = request.strip() or "Summarize this."
    if focus == "working":
        aim = (
            "The user asked only how it works. Summarize only the working: what happens, in order, and why. "
            "Leave out setup, install steps, examples, and side notes unless they are required to explain the working."
        )
    elif focus == "examples":
        aim = (
            "The user asked for the examples. Give only the examples from the article, each with what it shows. "
            "Leave out setup and the general explanation unless an example needs one short line of context."
        )
    elif focus == "steps":
        aim = "The user asked for the steps. Give only the steps, in order. Leave out background and examples."
    else:
        aim = "The user asked for a summary. Cover the article, and match any narrower ask in their words."
    return (
        f"The user asked: {asked}\n{aim}\n"
        "Write plain text only. No HTML, no <br>, no markdown tables, no code fences. "
        "Use a short heading and lines that start with '- '.\n\n"
    )


def _detailed_summary(host: Any, text: str, request: str = "", focus: str = "full") -> str:
    body = " ".join((text or "").split())
    if not body:
        return ""
    instruction = _summary_instruction(request, focus)
    chunks = [body[i : i + 3500] for i in range(0, min(len(body), 21000), 3500)]
    notes = []
    for chunk in chunks:
        note = _ask_model(
            host,
            instruction + "Use only this part of the article.\n\n" + chunk,
            predict=450,
        )
        if note:
            notes.append(note)
    if not notes:
        return ""
    if len(notes) == 1:
        return clean_summary_text(notes[0])
    combined = _ask_model(
        host,
        instruction
        + "Combine these notes into one answer to the user's request. Keep the points that answer it. Do not add sections they did not ask for.\n\n"
        + "\n\n".join(notes),
        predict=700,
    )
    return clean_summary_text(combined or "\n".join(notes))


def _ask_model(host: Any, prompt: str, predict: int = 280) -> str:
    try:
        from dropsort.agent.tools_docs import _ai

        url, model = _ai(host)
    except Exception:
        return ""
    if not url or not model:
        return ""
    payload = {
        "model": model,
        "prompt": prompt,
        "stream": False,
        "think": False,
        "options": {"temperature": 0.2, "num_predict": predict},
    }
    try:
        req = urllib.request.Request(
            url.rstrip("/") + "/api/generate",
            data=json.dumps(payload).encode("utf-8"),
            headers={"Content-Type": "application/json"},
            method="POST",
        )
        with urllib.request.urlopen(req, timeout=60) as resp:
            data = json.loads(resp.read().decode("utf-8"))
        return str(data.get("response") or "").strip()
    except Exception:
        return ""


def run_page_think(host: Any, intent: AgentIntent, session: Any) -> ToolResult:
    action = str((intent.args or {}).get("action") or "summarize")
    app, text = _page_text(host)
    if text and session is not None:
        session.last_article = {"title": app, "text": text}
    if not text:
        reply = f"I couldn't read {app}."
        return ToolResult(reply, ok=False, speak=reply)
    if action == "translate":
        lang = str((intent.args or {}).get("lang") or "English")
        prompt = f"Translate this into {lang}. Reply with only the translation.\n\n{text[:3500]}"
    elif action == "explain":
        earlier = ""
        try:
            from dropsort.agent.learned import learned_for

            earlier = learned_for(host).context_for(text[:500])
        except Exception:
            earlier = ""
        prompt = "Explain the error or problem on this screen in two or three short sentences.\n\n" + text[:3500]
        if earlier:
            prompt = earlier + "\n\n" + prompt
    else:
        prompt = ""
    request = str((intent.args or {}).get("request") or "")
    focus = str((intent.args or {}).get("focus") or "") or summary_focus(request)
    if action == "summarize":
        answer = _detailed_summary(host, text, request=request, focus=focus)
    else:
        answer = _ask_model(host, prompt)
    coding = action == "explain" and bool(
        re.search(r"\b(?:code|function|bug|error)\b", request + " " + text[:400], re.I)
        or re.search(r"\b(?:def |class |import |Traceback|Error:|Exception)\b", text[:800])
    )
    if coding and (not answer or answer.strip().upper() == "UNSURE"):
        from dropsort.agent.tools_think import finish_coding_answer

        solved = finish_coding_answer(host, session, request or "Explain this code.", answer or "", text[:2500])
        if solved.ok:
            answer = solved.reply
    if not answer:
        from dropsort.agent.tools_files import extractive_summary

        answer = extractive_summary(text, max_lines=8) if action == "summarize" else text[:500]
    if action == "summarize":
        answer = clean_summary_text(answer)
    images: List[str] = []
    title = summary_title(focus) if action == "summarize" else app
    if action == "summarize":
        try:
            from dropsort.agent.learned import learned_for

            learned_for(host).remember(title, title, answer)
        except Exception:
            pass
        images = _summary_pictures(app, text, answer)
        if session is not None:
            session.last_summary = {"title": title, "text": answer, "images": images}
    reply = f"{title}\n{answer}" if action == "summarize" else f"{app}.\n{answer}"
    suggestions = (
        [("Download", "download the summary"), ("Save to Notes", "save the summary to notes"), ("Read this page", "read this page")]
        if action == "summarize"
        else [("Read this page", "read this page")]
    )
    return ToolResult(
        reply,
        speak=answer[:240],
        suggestions=suggestions,
        images=images,
    )


def _summary_pictures(app: str, article: str, summary: str) -> List[str]:
    folder = Path(tempfile.mkdtemp(prefix="sunny-summary-"))
    pictures = []
    if not os.environ.get("PYTEST_CURRENT_TEST"):
        shot = _article_picture(app, folder / "article")
        if shot:
            pictures.append(str(shot))
    chart = _flow_chart(summary or article, folder / "flow.png")
    if chart:
        pictures.append(str(chart))
    return pictures


def _save_image_bytes(data: bytes, dest: Path) -> Optional[Path]:
    if len(data) < 800:
        return None
    try:
        from PIL import Image
        from io import BytesIO

        image = Image.open(BytesIO(data))
        image.load()
        kind = (image.format or "PNG").upper()
    except Exception:
        return None
    suffix = { "JPEG": ".jpg", "PNG": ".png", "WEBP": ".webp", "GIF": ".gif" }.get(kind, ".png")
    path = dest.with_suffix(suffix)
    if suffix == ".png" and kind != "PNG":
        image.convert("RGB").save(path)
    else:
        path.write_bytes(data)
    return path if path.is_file() else None


def _article_picture(app: str, dest: Path) -> Optional[Path]:
    url = _largest_image_url(app)
    if url and not url.startswith("http"):
        url = urljoin(_page_address(app), url)
    if url.startswith("http"):
        try:
            req = urllib.request.Request(url, headers={"User-Agent": "Sunny"})
            with urllib.request.urlopen(req, timeout=12) as resp:
                data = resp.read(2_000_000)
            saved = _save_image_bytes(data, dest)
            if saved:
                return saved
        except Exception:
            pass
    try:
        from dropsort.agent.screen_look import discard_capture, look_once

        _window, image, error = look_once()
        try:
            if not error and image is not None:
                saved = _save_image_bytes(Path(image).read_bytes(), dest)
                if saved:
                    return saved
        finally:
            discard_capture(image)
    except Exception:
        return None
    return None


def _page_address(app: str) -> str:
    scripts = {
        "Google Chrome": 'tell application "Google Chrome" to get URL of active tab of front window',
        "Safari": 'tell application "Safari" to get URL of current tab of front window',
        "Brave Browser": 'tell application "Brave Browser" to get URL of active tab of front window',
        "Microsoft Edge": 'tell application "Microsoft Edge" to get URL of active tab of front window',
    }
    script = scripts.get(app or "")
    if not script:
        return ""
    ok, url = _osa(script)
    return url if ok else ""


def _largest_image_url(app: str) -> str:
    scripts = {
        "Google Chrome": 'tell application "Google Chrome" to execute active tab of front window javascript "(() => { const imgs=[...document.images].filter(i=>i.naturalWidth>240); imgs.sort((a,b)=>b.naturalWidth*b.naturalHeight-a.naturalWidth*a.naturalHeight); return imgs[0] ? imgs[0].src : \'\'; })()"',
        "Safari": 'tell application "Safari" to do JavaScript "(() => { const imgs=[...document.images].filter(i=>i.naturalWidth>240); imgs.sort((a,b)=>b.naturalWidth*b.naturalHeight-a.naturalWidth*a.naturalHeight); return imgs[0] ? imgs[0].src : \'\'; })()" in current tab of front window',
    }
    script = scripts.get(app or "")
    if not script:
        return ""
    ok, url = _osa(script)
    return url if ok else ""


def _flow_steps(text: str) -> List[str]:
    steps = []
    skip = {"summary", "how it works", "examples", "steps"}
    for line in (text or "").splitlines():
        raw = line.strip()
        if not raw or raw.startswith("#"):
            continue
        cleaned = re.sub(r"^[-*•\d\.\)\s]+", "", raw).strip(" *")
        cleaned = re.sub(r"\*\*", "", cleaned)
        if " — " in cleaned:
            label, detail = cleaned.split(" — ", 1)
            cleaned = detail if len(detail) >= 12 else label
        cleaned = cleaned.strip(" •-")
        if cleaned.lower() in skip:
            continue
        if 12 <= len(cleaned) <= 90:
            steps.append(cleaned)
        if len(steps) >= 6:
            break
    if len(steps) < 2:
        bits = [part.strip() for part in re.split(r"[.!?]\s+", text or "") if 12 <= len(part.strip()) <= 90]
        steps = bits[:5]
    return steps


def _flow_chart(text: str, dest: Path) -> Optional[Path]:
    steps = _flow_steps(text)
    if len(steps) < 2:
        return None
    try:
        from PIL import Image, ImageDraw, ImageFont
    except Exception:
        return None
    width = 720
    box_h = 54
    gap = 28
    height = 24 + len(steps) * (box_h + gap)
    image = Image.new("RGB", (width, height), "#F7F7F8")
    draw = ImageDraw.Draw(image)
    try:
        font = ImageFont.truetype("/System/Library/Fonts/SFNS.ttf", 18)
    except Exception:
        font = ImageFont.load_default()
    y = 16
    for index, step in enumerate(steps):
        draw.rounded_rectangle((40, y, width - 40, y + box_h), radius=12, fill="#FFFFFF", outline="#1D1D1F", width=2)
        label = step if len(step) <= 64 else step[:61] + "..."
        draw.text((58, y + 16), label, fill="#1D1D1F", font=font)
        if index < len(steps) - 1:
            mid = width // 2
            draw.line((mid, y + box_h, mid, y + box_h + gap - 6), fill="#1D1D1F", width=2)
            draw.polygon([(mid - 6, y + box_h + gap - 12), (mid + 6, y + box_h + gap - 12), (mid, y + box_h + gap - 2)], fill="#1D1D1F")
        y += box_h + gap
    image.save(dest)
    return dest


def run_summary_download(host: Any, intent: AgentIntent, session: Any) -> ToolResult:
    bundle = getattr(session, "last_summary", None) if session is not None else None
    if not bundle:
        return ToolResult("There is no summary to download yet.", ok=False)
    downloads = Path(getattr(host, "summary_dir", "") or (Path.home() / "Downloads"))
    downloads.mkdir(parents=True, exist_ok=True)
    dest = downloads / "Sunny summary.html"
    n = 2
    while dest.exists():
        dest = downloads / f"Sunny summary {n}.html"
        n += 1
    pictures = []
    for index, src in enumerate(bundle.get("images") or []):
        path = Path(src)
        if not path.is_file():
            continue
        copied = dest.with_name(f"{dest.stem}-{index + 1}{path.suffix or '.png'}")
        copied.write_bytes(path.read_bytes())
        pictures.append(copied.name)
    body = html_escape(str(bundle.get("text") or "")).replace("\n", "<br>\n")
    imgs = "".join(f'<p><img src="{name}" style="max-width:100%"></p>' for name in pictures)
    dest.write_text(
        "<!doctype html><meta charset='utf-8'><title>Sunny summary</title>"
        f"<h1>{html_escape(str(bundle.get('title') or 'Summary'))}</h1>"
        f"<div>{body}</div>{imgs}",
        encoding="utf-8",
    )
    reply = f"Saved the summary to Downloads as {dest.name}."
    return ToolResult(reply, speak=reply, suggestions=[("Open", f"open {dest.name}")])


def html_escape(text: str) -> str:
    return (
        text.replace("&", "&amp;")
        .replace("<", "&lt;")
        .replace(">", "&gt;")
    )


def _article_for_question(host: Any, session: Any) -> str:
    stored = getattr(session, "last_article", None) if session is not None else None
    text = str((stored or {}).get("text") or "")
    if text:
        return text
    summary = getattr(session, "last_summary", None) if session is not None else None
    text = str((summary or {}).get("text") or "")
    if text:
        return text
    if os.environ.get("PYTEST_CURRENT_TEST"):
        return ""
    _app, text = _page_text(host)
    if text and session is not None:
        session.last_article = {"title": _app, "text": text}
    return text


def _lines_about(question: str, text: str) -> str:
    stop = {"what", "were", "the", "about", "article", "page", "summary", "does", "this", "that", "from", "explain", "step", "examples"}
    words = [word for word in re.findall(r"[a-z0-9]{4,}", question.lower()) if word not in stop]
    hits = []
    for line in (text or "").splitlines():
        low = line.lower()
        if words and any(word in low for word in words):
            hits.append(line.strip())
        elif not words and line.strip():
            hits.append(line.strip())
        if len(hits) >= 6:
            break
    return "\n".join(hits)


def _front_pdf_path() -> Optional[Path]:
    if os.environ.get("PYTEST_CURRENT_TEST"):
        return None
    try:
        from dropsort.agent.screen_look import front_window
    except Exception:
        return None
    window = front_window()
    if window is None:
        return None
    app = (window.app or "").strip()
    scripts = {
        "Preview": 'tell application "Preview" to if (count of documents) > 0 then get path of document 1',
        "Adobe Acrobat": 'tell application "Adobe Acrobat" to if (count of documents) > 0 then get path of document 1',
    }
    script = scripts.get(app)
    if script:
        ok, path = _osa(script)
        if ok and path and Path(path).is_file():
            return Path(path)
    title = (window.title or "").strip()
    if title.lower().endswith(".pdf"):
        return _named_pdf(title)
    return None


def _named_pdf(name: str) -> Optional[Path]:
    want = Path(name).name.lower()
    roots = [Path.home() / "Downloads", Path.home() / "Desktop", Path.home() / "Documents"]
    for root in roots:
        if not root.is_dir():
            continue
        direct = root / Path(name).name
        if direct.is_file():
            return direct
        try:
            for path in root.rglob("*.pdf"):
                if path.name.lower() == want:
                    return path
        except OSError:
            continue
    return None


def _pdf_for_request(host: Any, session: Any, query: str = "") -> Optional[Path]:
    override = str(getattr(host, "pdf_path", "") or "")
    if override and Path(override).is_file():
        return Path(override)
    if query:
        found = _file_named(host, session, query)
        if found is not None and found.suffix.lower() == ".pdf":
            return found
    if os.environ.get("PYTEST_CURRENT_TEST"):
        return None
    front = _front_pdf_path()
    if front is not None:
        return front
    for raw in list(getattr(session, "last_paths", []) or []):
        path = Path(raw)
        if path.suffix.lower() == ".pdf" and path.is_file():
            return path
    return None


def _pdf_text(path: Path) -> str:
    from dropsort.pdf_analyzer import extract_pdf_text, extract_pdf_text_with_ocr

    text = extract_pdf_text(path, max_pages=20, max_chars=20000)
    if len(text.strip()) < 40 and not os.environ.get("PYTEST_CURRENT_TEST"):
        text = extract_pdf_text_with_ocr(path, max_pages=4) or text
    return text.strip()


_IMAGE_SUFFIXES = {".png", ".jpg", ".jpeg", ".webp", ".gif", ".tif", ".tiff", ".bmp", ".heic"}


def _image_for_request(host: Any, session: Any, query: str = "") -> Optional[Path]:
    override = str(getattr(host, "image_path", "") or "")
    if override and Path(override).is_file():
        return Path(override)
    if query:
        found = _file_named(host, session, query)
        if found is not None and found.suffix.lower() in _IMAGE_SUFFIXES:
            return found
    if os.environ.get("PYTEST_CURRENT_TEST"):
        return None
    try:
        from dropsort.agent.screen_look import front_window
    except Exception:
        front_window = None
    window = front_window() if front_window else None
    if window is not None and (window.app or "") == "Preview":
        ok, path = _osa('tell application "Preview" to if (count of documents) > 0 then get path of document 1')
        if ok and path and Path(path).suffix.lower() in _IMAGE_SUFFIXES and Path(path).is_file():
            return Path(path)
    title = (window.title or "").strip() if window is not None else ""
    if Path(title).suffix.lower() in _IMAGE_SUFFIXES:
        named = _named_image(title)
        if named is not None:
            return named
    for raw in list(getattr(session, "last_paths", []) or []):
        path = Path(raw)
        if path.suffix.lower() in _IMAGE_SUFFIXES and path.is_file():
            return path
    return None


def _named_image(name: str) -> Optional[Path]:
    want = Path(name).name.lower()
    roots = [Path.home() / "Downloads", Path.home() / "Desktop", Path.home() / "Documents"]
    for root in roots:
        if not root.is_dir():
            continue
        direct = root / Path(name).name
        if direct.is_file():
            return direct
        try:
            for path in root.rglob("*"):
                if path.is_file() and path.name.lower() == want and path.suffix.lower() in _IMAGE_SUFFIXES:
                    return path
        except OSError:
            continue
    return None


_DOC_SUFFIXES = {".docx", ".txt", ".md", ".markdown", ".rtf"}


def _doc_for_request(host: Any, session: Any, query: str = "") -> Optional[Path]:
    override = str(getattr(host, "doc_path", "") or "")
    if override and Path(override).is_file():
        return Path(override)
    if query:
        found = _file_named(host, session, query)
        if found is not None and found.suffix.lower() in _DOC_SUFFIXES:
            return found
    if os.environ.get("PYTEST_CURRENT_TEST"):
        return None
    try:
        from dropsort.agent.screen_look import front_window
    except Exception:
        front_window = None
    window = front_window() if front_window else None
    app = (window.app or "").strip() if window is not None else ""
    scripts = {
        "TextEdit": 'tell application "TextEdit" to if (count of documents) > 0 then get path of document 1',
        "Microsoft Word": 'tell application "Microsoft Word" to if (count of documents) > 0 then get posix full name of active document',
        "Pages": 'tell application "Pages" to if (count of documents) > 0 then get file of document 1 as string',
    }
    script = scripts.get(app)
    if script:
        ok, path = _osa(script)
        cleaned = (path or "").replace("file://", "").strip()
        if ok and cleaned and Path(cleaned).suffix.lower() in _DOC_SUFFIXES and Path(cleaned).is_file():
            return Path(cleaned)
    title = (window.title or "").strip() if window is not None else ""
    if Path(title).suffix.lower() in _DOC_SUFFIXES:
        named = _named_doc(title)
        if named is not None:
            return named
    for raw in list(getattr(session, "last_paths", []) or []):
        path = Path(raw)
        if path.suffix.lower() in _DOC_SUFFIXES and path.is_file():
            return path
    return None


def _named_doc(name: str) -> Optional[Path]:
    want = Path(name).name.lower()
    roots = [Path.home() / "Downloads", Path.home() / "Desktop", Path.home() / "Documents"]
    for root in roots:
        if not root.is_dir():
            continue
        direct = root / Path(name).name
        if direct.is_file() and direct.suffix.lower() in _DOC_SUFFIXES:
            return direct
    return None


def _doc_text(path: Path) -> str:
    suffix = path.suffix.lower()
    if suffix == ".docx":
        from dropsort.agent.tools_change import _read_docx_text

        return _read_docx_text(path).strip()
    try:
        return path.read_text(encoding="utf-8", errors="replace").strip()
    except OSError:
        return ""


def run_doc_read(host: Any, intent: AgentIntent, session: Any) -> ToolResult:
    args = intent.args or {}
    action = str(args.get("action") or "read")
    path = _doc_for_request(host, session, str(args.get("query") or ""))
    if path is None:
        reply = "Open the document, or name the file, then ask me to read it."
        return ToolResult(reply, ok=False, speak=reply)
    text = _doc_text(path)
    if not text:
        reply = f"I couldn't read text from {path.name}."
        return ToolResult(reply, ok=False, speak=reply)
    if session is not None:
        session.last_article = {"title": path.name, "text": text}
        session.last_paths = [path]
    try:
        from dropsort.agent.learned import remember_reading

        remember_reading(host, path.name, path.stem, text)
    except Exception:
        pass
    if action != "summarize":
        shown = text if len(text) <= 12000 else text[:12000].rstrip() + "\nThe rest of the document is longer than this card."
        return ToolResult(
            f"{path.name}\n{shown}",
            speak=f"I read {path.name}.",
            suggestions=[("Summarize", "summarize this document"), ("How it works", "summarize this document how it works")],
        )
    request = str(args.get("request") or "summarize this document")
    focus = str(args.get("focus") or "") or summary_focus(request)
    answer = _detailed_summary(host, text, request=request, focus=focus)
    if not answer:
        from dropsort.agent.tools_files import extractive_summary

        answer = extractive_summary(text, max_lines=8)
    answer = clean_summary_text(answer)
    title = summary_title(focus)
    chart_dir = Path(tempfile.mkdtemp(prefix="sunny-doc-"))
    chart = _flow_chart(answer or text, chart_dir / "flow.png")
    images = [str(chart)] if chart else []
    if session is not None:
        session.last_summary = {"title": title, "text": answer, "images": images}
    return ToolResult(
        f"{title}\n{answer}",
        speak=answer[:240],
        suggestions=[("Download", "download the summary"), ("Save to Notes", "save the summary to notes"), ("Ask about it", "what did the document say")],
        images=images,
    )


def run_image_read(host: Any, intent: AgentIntent, session: Any) -> ToolResult:
    args = intent.args or {}
    action = str(args.get("action") or "read")
    path = _image_for_request(host, session, str(args.get("query") or ""))
    if path is None:
        reply = "Open the image, or name the file, then ask me to read it."
        return ToolResult(reply, ok=False, speak=reply)
    if os.environ.get("PYTEST_CURRENT_TEST") and getattr(host, "image_text", None):
        text = str(host.image_text)
    else:
        from dropsort.agent.screen_look import read_image

        text = read_image(getattr(host, "config", None), path)
    text = clean_summary_text(text)
    if not text:
        reply = f"I couldn't read {path.name}."
        return ToolResult(reply, ok=False, speak=reply, images=[str(path)])
    if session is not None:
        session.last_article = {"title": path.name, "text": text}
        session.last_paths = [path]
    try:
        from dropsort.agent.learned import remember_reading

        remember_reading(host, path.name, path.stem, text)
    except Exception:
        pass
    if action != "summarize":
        return ToolResult(
            f"{path.name}\n{text}",
            speak=f"I read {path.name}.",
            suggestions=[("Summarize", "summarize this image"), ("How it works", "summarize this image how it works")],
            images=[str(path)],
        )
    request = str(args.get("request") or "summarize this image")
    focus = str(args.get("focus") or "") or summary_focus(request)
    answer = _detailed_summary(host, text, request=request, focus=focus)
    if not answer:
        from dropsort.agent.tools_files import extractive_summary

        answer = extractive_summary(text, max_lines=8)
    answer = clean_summary_text(answer)
    title = summary_title(focus)
    chart_dir = Path(tempfile.mkdtemp(prefix="sunny-image-"))
    chart = _flow_chart(answer or text, chart_dir / "flow.png")
    images = [str(path)] + ([str(chart)] if chart else [])
    if session is not None:
        session.last_summary = {"title": title, "text": answer, "images": images}
    return ToolResult(
        f"{title}\n{answer}",
        speak=answer[:240],
        suggestions=[("Download", "download the summary"), ("Save to Notes", "save the summary to notes"), ("Ask about it", "what did the image say")],
        images=images,
    )


def run_pdf_read(host: Any, intent: AgentIntent, session: Any) -> ToolResult:
    args = intent.args or {}
    action = str(args.get("action") or "read")
    path = _pdf_for_request(host, session, str(args.get("query") or ""))
    if path is None:
        reply = "Open the PDF, or name the file, then ask me to read it."
        return ToolResult(reply, ok=False, speak=reply)
    text = _pdf_text(path)
    if not text:
        reply = f"I couldn't read text from {path.name}."
        return ToolResult(reply, ok=False, speak=reply)
    if session is not None:
        session.last_article = {"title": path.name, "text": text}
        session.last_paths = [path]
    try:
        from dropsort.agent.learned import remember_reading

        remember_reading(host, path.name, path.stem, text)
    except Exception:
        pass
    if action != "summarize":
        shown = text if len(text) <= 12000 else text[:12000].rstrip() + "\nThe rest of the PDF is longer than this card."
        return ToolResult(
            f"{path.name}\n{shown}",
            speak=f"I read {path.name}.",
            suggestions=[("Summarize", "summarize this pdf"), ("How it works", "summarize this pdf how it works")],
        )
    request = str(args.get("request") or "summarize this pdf")
    focus = str(args.get("focus") or "") or summary_focus(request)
    answer = _detailed_summary(host, text, request=request, focus=focus)
    if not answer:
        from dropsort.agent.tools_files import extractive_summary

        answer = extractive_summary(text, max_lines=8)
    answer = clean_summary_text(answer)
    title = summary_title(focus)
    chart_dir = Path(tempfile.mkdtemp(prefix="sunny-pdf-"))
    chart = _flow_chart(answer or text, chart_dir / "flow.png")
    images = [str(chart)] if chart else []
    if session is not None:
        session.last_summary = {"title": title, "text": answer, "images": images}
    try:
        from dropsort.agent.learned import learned_for

        learned_for(host).remember(path.name, title, answer)
    except Exception:
        pass
    return ToolResult(
        f"{title}\n{answer}",
        speak=answer[:240],
        suggestions=[("Download", "download the summary"), ("Save to Notes", "save the summary to notes"), ("Ask about it", "what were the examples")],
        images=images,
    )


def run_page_ask(host: Any, intent: AgentIntent, session: Any) -> ToolResult:
    question = str((intent.args or {}).get("question") or "").strip()
    if not question:
        return ToolResult("What should I look up in the article?", ok=False)
    text = _article_for_question(host, session)
    if not text:
        reply = "Read the article first, then ask about it."
        return ToolResult(reply, ok=False, speak=reply, suggestions=[("Read this article", "read this article")])
    answer = _ask_model(
        host,
        "Answer the question using only this article. If the article does not say, say that. "
        "Write plain text only. No HTML, no <br>, no markdown tables.\n\n"
        f"Question: {question}\n\nArticle:\n{text[:12000]}",
        predict=320,
    )
    answer = clean_summary_text(answer) if answer else _lines_about(question, text)
    if not answer:
        reply = "The article does not say that."
        return ToolResult(reply, speak=reply)
    return ToolResult(
        f"From the article.\n{answer}",
        speak=answer[:240],
        suggestions=[("Summarize how it works", "summarize how it works"), ("Download", "download the summary"), ("Save to Notes", "save the summary to notes")],
    )


def run_fill_form(host: Any, intent: AgentIntent, session: Any) -> ToolResult:
    from dropsort.agent.screen_type import type_into_front

    field = str((intent.args or {}).get("field") or "").strip()
    text = str((intent.args or {}).get("text") or "").strip()
    if not field or not text:
        return ToolResult("Which field, and what should I type?", ok=False)
    ok, reply = type_into_front(text, field, replace=True)
    return ToolResult(reply, ok=ok, speak=reply)


def _file_named(host: Any, session: Any, query: str) -> Optional[Path]:
    from dropsort.agent.tools import find_files_to_open

    try:
        ranked = find_files_to_open(host, query, "", 0, session)
    except Exception:
        ranked = []
    for path, _rec, quality in ranked:
        if quality >= 1 and Path(path).is_file():
            return Path(path)
    direct = Path(query).expanduser()
    if direct.is_file():
        return direct
    want = query.lower()
    for root in list(getattr(getattr(host, "config", None), "watch_dirs", []) or []):
        folder = Path(root)
        if not folder.is_dir():
            continue
        for path in folder.rglob("*"):
            if path.is_file() and want in path.stem.lower():
                return path
    return None


def run_compare_files(host: Any, intent: AgentIntent, session: Any) -> ToolResult:
    left_q = str((intent.args or {}).get("left") or "")
    right_q = str((intent.args or {}).get("right") or "")
    left = _file_named(host, session, left_q)
    right = _file_named(host, session, right_q)
    if left is None or right is None:
        missing = left_q if left is None else right_q
        return ToolResult(f"I couldn't find {missing}.", ok=False)
    try:
        a = left.read_text(encoding="utf-8", errors="replace").splitlines()
        b = right.read_text(encoding="utf-8", errors="replace").splitlines()
    except OSError:
        return ToolResult("I couldn't read those files.", ok=False)
    if a == b:
        reply = f"{left.name} and {right.name} are the same."
        return ToolResult(reply, speak=reply)
    diff = list(difflib.unified_diff(a, b, fromfile=left.name, tofile=right.name, lineterm="", n=1))
    changed = [line for line in diff if line.startswith(("+", "-")) and not line.startswith(("+++", "---"))]
    reply = f"{left.name} and {right.name} differ in {len(changed)} lines.\n" + "\n".join(changed[:12])
    return ToolResult(reply, speak=f"{left.name} and {right.name} are different.")


def run_restore_trash(host: Any, intent: AgentIntent, session: Any) -> ToolResult:
    query = str((intent.args or {}).get("query") or "").strip().lower()
    trash = Path.home() / ".Trash"
    try:
        items = list(trash.iterdir())
    except OSError:
        items = []
    match = None
    for item in items:
        if not query or query in item.name.lower():
            match = item
            if query and item.name.lower() == query:
                break
    if match is None:
        undo = session.pop_agent_undo() if session is not None and not query else None
        if undo is not None:
            return ToolResult(undo())
        return ToolResult(
            "I couldn't see that file in the Trash. Open the Trash in Finder, select it, and choose Put Back.",
            ok=False,
        )
    dest = Path.home() / "Desktop" / match.name
    if dest.exists():
        dest = Path.home() / "Desktop" / f"{match.stem} restored{match.suffix}"
    try:
        match.rename(dest)
    except OSError:
        return ToolResult(
            "macOS didn't let me move that file out of the Trash. Open the Trash in Finder and choose Put Back.",
            ok=False,
        )
    reply = f"Put {match.name} back on the Desktop."
    return ToolResult(reply, speak=reply)


def run_terminal_run(host: Any, intent: AgentIntent, session: Any) -> ToolResult:
    from dropsort.agent.screen_type import press_front_key, type_into_front
    from dropsort.agent.tools_launch import _activate_pid, _running_pid

    command = str((intent.args or {}).get("command") or "").strip()
    if not command:
        return ToolResult("What should I run in Terminal?", ok=False)
    if _BLOCKED_CMD.search(command):
        return ToolResult("I won't run that command.", ok=False)
    pid = _running_pid("Terminal")
    if pid <= 0:
        return ToolResult("Terminal isn't open.", ok=False, suggestions=[("Open Terminal", "open terminal")])
    _activate_pid(pid)
    ok, reply = type_into_front(command, "", replace=False)
    if not ok:
        return ToolResult(reply, ok=False, speak=reply)
    pressed, key_reply = press_front_key("return")
    if not pressed:
        return ToolResult(key_reply or "The command didn't run.", ok=False)
    said = f"Ran {command} in Terminal."
    return ToolResult(said, speak="Ran it in Terminal.")


HANDLERS_MORE = {
    "find_page": run_find_page,
    "hide_thing": run_hide_thing,
    "window_thing": run_window_thing,
    "screenshot_thing": run_screenshot_thing,
    "system_thing": run_system_thing,
    "mail_check": run_mail_check,
    "mail_reply": run_mail_reply,
    "send_message": run_send_message,
    "music_thing": run_music_thing,
    "doc_read": run_doc_read,
    "image_read": run_image_read,
    "pdf_read": run_pdf_read,
    "page_ask": run_page_ask,
    "page_think": run_page_think,
    "summary_download": run_summary_download,
    "fill_form": run_fill_form,
    "compare_files": run_compare_files,
    "restore_trash": run_restore_trash,
    "terminal_run": run_terminal_run,
}
