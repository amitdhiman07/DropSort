"""Everyday Mac actions that were still missing: code from an article, Wi-Fi wording,
Do Not Disturb, mute the Mac, redo, read aloud, desktops, calculate, IP, translate,
print a document, copy to the Desktop, and AirDrop.
"""

from __future__ import annotations

import ast
import operator
import os
import re
import shutil
import socket
import subprocess
import sys
from pathlib import Path
from typing import Any, Optional, Tuple

from dropsort.agent.rules_nlu import AgentIntent
from dropsort.agent.tools import ToolResult, ToolSpec

TOOL_SPECS_BATCH = {
    "article_code": ToolSpec(
        "article_code",
        "Write code from the article Sunny just read.",
        {"request": {"type": "string"}},
    ),
    "redo_thing": ToolSpec("redo_thing", "Redo the last undone edit in the app in front."),
    "page_aloud": ToolSpec("page_aloud", "Read the page or article in front aloud."),
    "desktop_thing": ToolSpec(
        "desktop_thing",
        "Show the desktop, move to the next or previous desktop, or split the screen.",
        {"action": {"type": "string", "description": "show, next, previous, or split"}},
        ("action",),
    ),
    "calculate_thing": ToolSpec(
        "calculate_thing",
        "Calculate a short expression, such as 15% of 240.",
        {"expression": {"type": "string"}},
        ("expression",),
    ),
    "ip_address": ToolSpec("ip_address", "Say this Mac's local IP address."),
    "translate_selection": ToolSpec(
        "translate_selection",
        "Translate the selected text.",
        {"lang": {"type": "string", "description": "Target language, English when none is named"}},
    ),
    "print_document": ToolSpec(
        "print_document",
        "Print the document in front. Always confirm first.",
        {"query": {"type": "string"}},
    ),
    "copy_desktop": ToolSpec(
        "copy_desktop",
        "Copy the file in front, or a named file, to the Desktop.",
        {"query": {"type": "string"}},
    ),
    "airdrop_file": ToolSpec(
        "airdrop_file",
        "AirDrop the file in front, or a named file. Always confirm first.",
        {"query": {"type": "string"}},
    ),
}

_WIFI = r"(?:wi fi|wifi|wi-fi)"
_LANGS = (
    "english|spanish|french|german|hindi|italian|portuguese|japanese|korean|chinese|"
    "arabic|russian|dutch|tamil|telugu|bengali|marathi|gujarati|punjabi|urdu"
)


def parse_batch(cmd: str, raw: str = "") -> Optional[AgentIntent]:
    text = " ".join((cmd or "").strip().split())
    if not text:
        return None
    source = raw or text

    if re.match(
        r"^(?:please\s+)?(?:write|make|create|generate)\s+(?:the\s+|some\s+)?code\s+"
        r"(?:from|using|for|based on)\s+(?:this|the|that)\s+(?:article|page|post|summary)$"
        r"|^(?:please\s+)?use\s+(?:this|the|that)\s+(?:article|page)\s+(?:to\s+)?(?:write|make)\s+(?:the\s+)?code$"
        r"|^(?:please\s+)?use\s+(?:this|the|that)\s+article$"
        r"|^(?:please\s+)?code\s+(?:from|this)\s+(?:this|the)?\s*(?:article|page)$",
        text,
    ):
        return AgentIntent("article_code", args={"request": source.strip()})

    wifi = re.match(
        rf"^(?:please\s+)?(?:turn|switch)\s+(?P<dir>on|off)\s+(?:the\s+)?{_WIFI}$"
        rf"|^(?:please\s+)?(?:turn|switch)\s+(?:the\s+)?{_WIFI}\s+(?P<dir2>on|off)$"
        rf"|^(?:please\s+)?{_WIFI}\s+(?P<dir3>on|off)$",
        text,
    )
    if wifi:
        direction = wifi.group("dir") or wifi.group("dir2") or wifi.group("dir3")
        return AgentIntent("system_thing", args={"action": "wifi", "value": direction})

    dnd = re.match(
        r"^(?:please\s+)?(?:turn|switch)\s+(?P<dir>on|off)\s+(?:the\s+)?(?:do not disturb|dnd|focus)$"
        r"|^(?:please\s+)?(?:turn|switch)\s+(?:the\s+)?(?:do not disturb|dnd|focus)\s+(?P<dir2>on|off)$"
        r"|^(?:please\s+)?(?:enable|start)\s+(?:do not disturb|dnd)$"
        r"|^(?:please\s+)?(?:disable|stop)\s+(?:do not disturb|dnd)$"
        r"|^(?:please\s+)?(?:do not disturb|dnd)\s+(?P<dir3>on|off)$",
        text,
    )
    if dnd:
        if dnd.group("dir") or dnd.group("dir2") or dnd.group("dir3"):
            direction = dnd.group("dir") or dnd.group("dir2") or dnd.group("dir3")
        elif re.search(r"\b(?:disable|stop)\b", text):
            direction = "off"
        else:
            direction = "on"
        return AgentIntent("system_thing", args={"action": "dnd", "value": direction})

    if re.match(
        r"^(?:please\s+)?(?:mute|silence)\s+(?:the\s+|my\s+)?(?:mac|macbook|computer|speakers?|sound output)$"
        r"|^(?:please\s+)?(?:mute|silence)\s+(?:the\s+)?(?:mac|macbook)\s+(?:sound|volume|speakers?)$",
        text,
    ):
        return AgentIntent("system_thing", args={"action": "volume", "value": "mute"})
    if re.match(
        r"^(?:please\s+)?unmute\s+(?:the\s+|my\s+)?(?:mac|macbook|computer|speakers?|sound output)$"
        r"|^(?:please\s+)?unmute\s+(?:the\s+)?(?:mac|macbook)\s+(?:sound|volume|speakers?)$",
        text,
    ):
        return AgentIntent("system_thing", args={"action": "volume", "value": "unmute"})

    if re.match(r"^(?:please\s+)?redo(?:\s+that|\s+it|\s+the last(?:\s+edit)?)?$", text):
        return AgentIntent("redo_thing")

    if re.match(
        r"^(?:please\s+)?(?:read|read out)\s+(?:this|the|that)\s+(?:page|article|post|screen|window|document)\s+aloud$"
        r"|^(?:please\s+)?read\s+aloud\s+(?:this|the|that)\s+(?:page|article|post|screen|window|document)$"
        r"|^(?:please\s+)?read\s+(?:this|the|that)\s+aloud$",
        text,
    ):
        return AgentIntent("page_aloud")

    if re.match(r"^(?:please\s+)?(?:show|reveal)\s+(?:the\s+|my\s+)?desktop$", text):
        return AgentIntent("desktop_thing", args={"action": "show"})
    if re.match(r"^(?:please\s+)?(?:go to\s+)?(?:the\s+)?next desktop$|^(?:please\s+)?switch to the next desktop$", text):
        return AgentIntent("desktop_thing", args={"action": "next"})
    if re.match(
        r"^(?:please\s+)?(?:go to\s+)?(?:the\s+)?(?:previous|last) desktop$|^(?:please\s+)?switch to the previous desktop$",
        text,
    ):
        return AgentIntent("desktop_thing", args={"action": "previous"})
    if re.match(r"^(?:please\s+)?(?:split(?: the)? screen|split screen|tile (?:the )?screen)$", text):
        return AgentIntent("desktop_thing", args={"action": "split"})

    calc = _calc_expression(text, source)
    if calc:
        return AgentIntent("calculate_thing", args={"expression": calc})

    if re.match(
        r"^(?:what(?: s| is)?|whats)\s+(?:my\s+)?(?:ip|ip address)$"
        r"|^(?:my\s+)?ip address$"
        r"|^(?:show|tell me)\s+(?:my\s+)?(?:ip|ip address)$",
        text,
    ):
        return AgentIntent("ip_address")

    translated = re.match(
        rf"^(?:please\s+)?translate\s+(?:the\s+|this\s+)?(?:selection|selected text|selected|highlighted text)"
        rf"(?:\s+(?:to|into)\s+(?P<lang>{_LANGS}))?$",
        text,
    )
    if translated:
        lang = (translated.group("lang") or "english").strip().title()
        return AgentIntent("translate_selection", args={"lang": lang})

    printed = re.match(
        r"^(?:please\s+)?print\s+(?:this|the|that)\s+(?:document|file|pdf|doc)$"
        r"|^(?:please\s+)?print\s+(?P<q>.+\.(?:pdf|docx?|txt|md|rtf|png|jpe?g))$",
        text,
    )
    if printed:
        query = (printed.groupdict().get("q") or "").strip()
        return AgentIntent("print_document", args={"query": query})

    copied = re.match(
        r"^(?:please\s+)?copy\s+(?:this|the|that)\s+(?:file|document|pdf|image)\s+to\s+(?:the\s+)?desktop$"
        r"|^(?:please\s+)?copy\s+(?P<q>.+?)\s+to\s+(?:the\s+)?desktop$",
        text,
    )
    if copied:
        query = (copied.group("q") or "").strip()
        if query in {"this", "the file", "that", "it", "this file", "the document"}:
            query = ""
        return AgentIntent("copy_desktop", args={"query": query})

    dropped = re.match(
        r"^(?:please\s+)?(?:airdrop|air drop)\s+(?:this|the|that)?\s*(?:file|document|pdf|image)?$"
        r"|^(?:please\s+)?(?:airdrop|air drop)\s+(?P<q>.+)$",
        text,
    )
    if dropped:
        query = (dropped.groupdict().get("q") or "").strip()
        if query in {"this", "it", "that", "this file", "the file", "file"}:
            query = ""
        return AgentIntent("airdrop_file", args={"query": query})
    return None


def batch_needs_confirm(intent: AgentIntent) -> Optional[str]:
    if intent.action == "print_document":
        return "Print this document?"
    if intent.action == "airdrop_file":
        return "AirDrop this file?"
    return None


def _calc_expression(text: str, raw: str) -> str:
    raw_norm = " ".join((raw or "").lower().replace("×", "*").replace("÷", "/").split())
    asked = re.match(
        r"^(?:please\s+)?(?:calculate|compute|what(?:'s| is|s)?|whats)\s+(?P<expr>.+)$",
        raw_norm,
    ) or re.match(r"^(?:please\s+)?(?:calculate|compute)\s+(?P<expr>.+)$", text)
    if not asked and not re.match(r"^(?:calculate|compute)\b", text):
        # "15% of 240" on its own
        if not re.search(r"\d", text):
            return ""
        if not re.search(r"(?:%|percent|\+|\-|\*|/|plus|minus|times|divided)", raw_norm + " " + text):
            return ""
        expr = raw_norm or text
    else:
        expr = (asked.group("expr") if asked else text).strip()
    expr = expr.strip(" ?.")
    if not expr or not re.search(r"\d", expr):
        return ""
    # Keep sheet questions and file math out of this calculator.
    if re.search(r"\b(?:column|sheet|spreadsheet|xlsx|csv|invoice|folder|file)\b", expr):
        return ""
    if not re.search(r"(?:%|percent|plus|minus|times|divided|multiplied|\+|\-|\*|/|x\b)", expr) and not re.search(
        r"\d+\s+of\s+\d+", expr
    ):
        return ""
    return expr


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


def run_article_code(host: Any, intent: AgentIntent, session: Any) -> ToolResult:
    from dropsort.agent.learned import with_learned
    from dropsort.agent.tools_more import _article_for_question, _ask_model, clean_summary_text

    text = _article_for_question(host, session)
    if not text:
        reply = "Read the article first, then ask me to write the code."
        return ToolResult(reply, ok=False, speak=reply)
    title = ""
    stored = getattr(session, "last_article", None) if session is not None else None
    if isinstance(stored, dict):
        title = str(stored.get("title") or "")
    request = str((intent.args or {}).get("request") or "Write code from this article.")
    prompt = with_learned(
        host,
        request + " " + title,
        "Write working code that follows this article. "
        "Use the language the article uses. If it does not name one, use Python. "
        "Reply with a short sentence, then the code. Do not invent steps the article does not support.\n\n"
        f"Request: {request}\nArticle: {title}\n\n{text[:7000]}",
    )
    answer = _ask_model(host, prompt, predict=900)
    if not answer:
        reply = "I couldn't write the code from that article."
        return ToolResult(reply, ok=False, speak=reply)
    answer = clean_summary_text(answer)
    return ToolResult(answer, speak="Here is the code from the article.")


def run_redo_thing(host: Any, intent: AgentIntent, session: Any) -> ToolResult:
    problem = _mac_only("Redo")
    if problem:
        return problem
    if os.environ.get("PYTEST_CURRENT_TEST") and not getattr(host, "allow_keys", False):
        return ToolResult("Redid that.", speak="Redid that.")
    ok, _out = _osa('tell application "System Events" to keystroke "z" using {command down, shift down}')
    if not ok:
        reply = "I couldn't redo that."
        return ToolResult(reply, ok=False, speak=reply)
    return ToolResult("Redid that.", speak="Redid that.")


def run_page_aloud(host: Any, intent: AgentIntent, session: Any) -> ToolResult:
    from dropsort.agent.tools_more import _article_for_question

    text = ""
    stored = getattr(session, "last_article", None) if session is not None else None
    if isinstance(stored, dict):
        text = str(stored.get("text") or "")
    if not text:
        text = _article_for_question(host, session)
    text = " ".join((text or "").split())
    if not text:
        reply = "I couldn't read a page to say aloud."
        return ToolResult(reply, ok=False, speak=reply)
    if session is not None and not (isinstance(stored, dict) and stored.get("text")):
        session.last_article = {"title": "Page", "text": text}
    spoken = text[:4000]
    reply = spoken if len(text) <= 900 else spoken[:900].rstrip() + "…"
    return ToolResult(reply, speak=spoken)


def run_desktop_thing(host: Any, intent: AgentIntent, session: Any) -> ToolResult:
    problem = _mac_only("That desktop action")
    if problem:
        return problem
    action = str((intent.args or {}).get("action") or "")
    if os.environ.get("PYTEST_CURRENT_TEST") and not getattr(host, "allow_desktop", False):
        said = {
            "show": "Showing the desktop.",
            "next": "Next desktop.",
            "previous": "Previous desktop.",
            "split": "Split the screen.",
        }.get(action, "Done.")
        return ToolResult(said, speak=said)
    if action == "show":
        return _show_desktop()
    if action == "next":
        return _switch_desktop(124, "Next desktop.")
    if action == "previous":
        return _switch_desktop(123, "Previous desktop.")
    if action == "split":
        return _split_screen()
    return ToolResult("I don't know that desktop action.", ok=False)


def _show_desktop() -> ToolResult:
    ok, _out = _osa(
        'tell application "System Events"\n'
        "  set visible of (every process whose background only is false and name is not \"Finder\") to false\n"
        "end tell"
    )
    if not ok:
        reply = "I couldn't show the desktop."
        return ToolResult(reply, ok=False, speak=reply)
    return ToolResult("Showing the desktop.", speak="Showing the desktop.")


def _switch_desktop(key_code: int, said: str) -> ToolResult:
    ok, _out = _osa(f'tell application "System Events" to key code {key_code} using control down')
    if not ok:
        reply = "I couldn't change the desktop."
        return ToolResult(reply, ok=False, speak=reply)
    return ToolResult(said, speak=said)


def _split_screen() -> ToolResult:
    from dropsort.agent.screen_look import front_window, list_windows

    front = front_window()
    if front is None:
        return ToolResult("I couldn't find a window to split.", ok=False)
    ok, bounds = _osa('tell application "Finder" to get bounds of window of desktop')
    parts = [part.strip() for part in (bounds or "").split(",")]
    try:
        width = int(float(parts[2]))
        height = int(float(parts[3]))
    except (IndexError, ValueError):
        width, height = 1440, 900
    top = 28
    half = max(480, width // 2)
    placed = _place_window(front.app, 0, top, half, max(320, height - top))
    if not placed:
        return ToolResult("I couldn't split the screen.", ok=False)
    other = None
    for win in list_windows():
        if win.pid == front.pid:
            continue
        if (win.app or "").lower() in {"finder", "dropsort"}:
            continue
        other = win
        break
    if other is not None:
        _place_window(other.app, half, top, max(480, width - half), max(320, height - top))
        said = f"Split {front.app} and {other.app}."
        return ToolResult(said, speak="Split the screen.")
    said = f"Moved {front.app} to the left half."
    return ToolResult(said, speak=said)


def _place_window(app: str, x: int, y: int, width: int, height: int) -> bool:
    safe = app.replace('"', "")
    ok, _out = _osa(
        'tell application "System Events"\n'
        f'  tell process "{safe}"\n'
        f"    set position of window 1 to {{{x}, {y}}}\n"
        f"    set size of window 1 to {{{width}, {height}}}\n"
        "  end tell\n"
        "end tell"
    )
    return ok


_BIN = {
    ast.Add: operator.add,
    ast.Sub: operator.sub,
    ast.Mult: operator.mul,
    ast.Div: operator.truediv,
    ast.FloorDiv: operator.floordiv,
    ast.Mod: operator.mod,
    ast.Pow: operator.pow,
}
_UNARY = {ast.UAdd: operator.pos, ast.USub: operator.neg}


def run_calculate_thing(host: Any, intent: AgentIntent, session: Any) -> ToolResult:
    expression = str((intent.args or {}).get("expression") or "").strip()
    try:
        value = _evaluate(expression)
    except ZeroDivisionError:
        return ToolResult("That divides by zero.", ok=False, speak="That divides by zero.")
    except Exception:
        return ToolResult("I couldn't calculate that.", ok=False, speak="I couldn't calculate that.")
    shown = _format_number(value)
    said = f"{shown}."
    return ToolResult(said, speak=said)


def _evaluate(expression: str) -> float:
    text = expression.lower().replace(",", "")
    text = text.replace("percent", "%")
    percent = re.fullmatch(r"\s*(\d+(?:\.\d+)?)\s*%?\s*(?:of)\s*(\d+(?:\.\d+)?)\s*", text)
    raw_percent = "%" in expression or "percent" in expression.lower()
    if percent and (raw_percent or "%" in text):
        return float(percent.group(1)) * float(percent.group(2)) / 100.0
    if percent and not raw_percent:
        # Normalized "15% of 240" becomes "15 of 240".
        return float(percent.group(1)) * float(percent.group(2)) / 100.0
    text = (
        text.replace("plus", "+")
        .replace("minus", "-")
        .replace("times", "*")
        .replace("multiplied by", "*")
        .replace("divided by", "/")
        .replace(" x ", " * ")
    )
    text = re.sub(r"[^0-9+\-*/().% ]", "", text)
    text = text.replace("%", "")
    if not text.strip():
        raise ValueError("empty")
    tree = ast.parse(text, mode="eval")
    return float(_eval_node(tree.body))


def _eval_node(node: ast.AST) -> float:
    if isinstance(node, ast.Constant) and isinstance(node.value, (int, float)):
        return float(node.value)
    if isinstance(node, ast.UnaryOp) and type(node.op) in _UNARY:
        return float(_UNARY[type(node.op)](_eval_node(node.operand)))
    if isinstance(node, ast.BinOp) and type(node.op) in _BIN:
        left = _eval_node(node.left)
        right = _eval_node(node.right)
        if isinstance(node.op, ast.Pow) and (abs(right) > 8 or abs(left) > 1_000_000):
            raise ValueError("too large")
        return float(_BIN[type(node.op)](left, right))
    raise ValueError("unsupported")


def _format_number(value: float) -> str:
    if abs(value - round(value)) < 1e-9:
        return str(int(round(value)))
    return f"{value:.4f}".rstrip("0").rstrip(".")


def run_ip_address(host: Any, intent: AgentIntent, session: Any) -> ToolResult:
    override = str(getattr(host, "ip_address", "") or "")
    address = override or _local_ip()
    if not address:
        reply = "I couldn't read the IP address."
        return ToolResult(reply, ok=False, speak=reply)
    said = f"Your IP address is {address}."
    return ToolResult(said, speak=said)


def _local_ip() -> str:
    if sys.platform == "darwin":
        for iface in ("en0", "en1"):
            try:
                res = subprocess.run(["ipconfig", "getifaddr", iface], capture_output=True, text=True, timeout=4)
            except Exception:
                continue
            found = (res.stdout or "").strip()
            if res.returncode == 0 and found:
                return found
    try:
        host = socket.gethostname()
        found = socket.gethostbyname(host)
        if found and not found.startswith("127."):
            return found
    except Exception:
        return ""
    return ""


def run_translate_selection(host: Any, intent: AgentIntent, session: Any) -> ToolResult:
    from dropsort.agent.tools_more import _ask_model, clean_summary_text

    text = str(getattr(host, "selection_text", "") or "").strip()
    if not text:
        if os.environ.get("PYTEST_CURRENT_TEST"):
            return ToolResult("Nothing is selected.", ok=False, speak="Nothing is selected.")
        from dropsort.agent.tools_next import _read_selection

        selected = _read_selection()
        if not selected.ok:
            return selected
        text = selected.reply
    lang = str((intent.args or {}).get("lang") or "English").strip() or "English"
    answer = _ask_model(
        host,
        f"Translate this into {lang}. Reply with only the translation.\n\n{text[:3500]}",
        predict=500,
    )
    if not answer:
        reply = "I couldn't translate the selection."
        return ToolResult(reply, ok=False, speak=reply)
    answer = clean_summary_text(answer)
    return ToolResult(answer, speak=answer[:280])


def run_print_document(host: Any, intent: AgentIntent, session: Any) -> ToolResult:
    path = _target_file(host, session, str((intent.args or {}).get("query") or ""))
    if path is None:
        reply = "I couldn't find a document to print."
        return ToolResult(reply, ok=False, speak=reply)
    if os.environ.get("PYTEST_CURRENT_TEST") and not getattr(host, "allow_print", False):
        return ToolResult(f"Sent {path.name} to the printer.", speak="Printing.")
    try:
        res = subprocess.run(["lp", str(path)], capture_output=True, text=True, timeout=20)
    except Exception:
        res = None
    if res is None or res.returncode != 0:
        reply = f"I couldn't print {path.name}."
        return ToolResult(reply, ok=False, speak=reply)
    said = f"Sent {path.name} to the printer."
    return ToolResult(said, speak=said)


def run_copy_desktop(host: Any, intent: AgentIntent, session: Any) -> ToolResult:
    path = _target_file(host, session, str((intent.args or {}).get("query") or ""))
    if path is None:
        reply = "I couldn't find a file to copy."
        return ToolResult(reply, ok=False, speak=reply)
    desktop = Path(str(getattr(host, "desktop_dir", "") or (Path.home() / "Desktop")))
    try:
        desktop.mkdir(parents=True, exist_ok=True)
    except OSError:
        return ToolResult("I couldn't open the Desktop.", ok=False)
    dest = desktop / path.name
    if dest.exists():
        dest = desktop / f"{path.stem} copy{path.suffix}"
        n = 2
        while dest.exists():
            dest = desktop / f"{path.stem} copy {n}{path.suffix}"
            n += 1
    try:
        shutil.copy2(path, dest)
    except OSError:
        return ToolResult(f"I couldn't copy {path.name} to the Desktop.", ok=False)
    if session is not None:
        session.last_paths = [dest]
    said = f"Copied {path.name} to the Desktop as {dest.name}."
    return ToolResult(said, speak=f"Copied {path.name} to the Desktop.", suggestions=[("Open", f"open {dest.name}")])


def run_airdrop_file(host: Any, intent: AgentIntent, session: Any) -> ToolResult:
    problem = _mac_only("AirDrop")
    if problem:
        return problem
    path = _target_file(host, session, str((intent.args or {}).get("query") or ""))
    if path is None:
        reply = "I couldn't find a file to AirDrop."
        return ToolResult(reply, ok=False, speak=reply)
    if os.environ.get("PYTEST_CURRENT_TEST") and not getattr(host, "allow_airdrop", False):
        return ToolResult(f"AirDrop is ready for {path.name}.", speak="AirDrop is ready.")
    script = (
        "ObjC.import('Foundation');\n"
        "ObjC.import('AppKit');\n"
        "function run(argv) {\n"
        "  var url = $.NSURL.fileURLWithPath(argv[0]);\n"
        "  var service = $.NSSharingService.sharingServiceNamed('com.apple.share.AirDrop.send');\n"
        "  if (!service) return 'missing';\n"
        "  service.performWithItems($([url]));\n"
        "  $.NSRunLoop.currentRunLoop.runUntilDate($.NSDate.dateWithTimeIntervalSinceNow(1.2));\n"
        "  return 'ok';\n"
        "}\n"
    )
    try:
        res = subprocess.run(
            ["osascript", "-l", "JavaScript", "-e", script, str(path)],
            capture_output=True,
            text=True,
            timeout=12,
        )
    except Exception:
        res = None
    if res is None or res.returncode != 0 or "ok" not in (res.stdout or ""):
        reply = f"I couldn't start AirDrop for {path.name}."
        return ToolResult(reply, ok=False, speak=reply)
    said = f"AirDrop is open for {path.name}. Choose who to send it to."
    return ToolResult(said, speak="AirDrop is open. Choose who to send it to.")


def _target_file(host: Any, session: Any, query: str = "") -> Optional[Path]:
    override = str(getattr(host, "file_path", "") or "")
    if override and Path(override).is_file():
        return Path(override)
    query = (query or "").strip()
    if query:
        from dropsort.agent.tools_more import _file_named

        found = _file_named(host, session, query)
        if found is not None:
            return found
    for raw in list(getattr(session, "last_paths", []) or []):
        path = Path(raw)
        if path.is_file():
            return path
    if os.environ.get("PYTEST_CURRENT_TEST"):
        return None
    return _front_file()


def _front_file() -> Optional[Path]:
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
        "TextEdit": 'tell application "TextEdit" to if (count of documents) > 0 then get path of document 1',
        "Microsoft Word": 'tell application "Microsoft Word" to if (count of documents) > 0 then get posix full name of active document',
    }
    script = scripts.get(app)
    if script:
        ok, path = _osa(script)
        cleaned = (path or "").replace("file://", "").strip()
        if ok and cleaned and Path(cleaned).is_file():
            return Path(cleaned)
    title = (window.title or "").strip()
    if title and Path(title).suffix:
        for root in (Path.home() / "Desktop", Path.home() / "Downloads", Path.home() / "Documents"):
            candidate = root / Path(title).name
            if candidate.is_file():
                return candidate
    return None


HANDLERS_BATCH = {
    "article_code": run_article_code,
    "redo_thing": run_redo_thing,
    "page_aloud": run_page_aloud,
    "desktop_thing": run_desktop_thing,
    "calculate_thing": run_calculate_thing,
    "ip_address": run_ip_address,
    "translate_selection": run_translate_selection,
    "print_document": run_print_document,
    "copy_desktop": run_copy_desktop,
    "airdrop_file": run_airdrop_file,
}
