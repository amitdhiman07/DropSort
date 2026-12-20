"""Email drafts: Sunny writes the draft and attaches files, you press Send.

* macOS: a visible draft in Mail (via Mail's own scripting), with the files attached.
  Sunny never sends anything. The first time, macOS asks whether DropSort may control Mail.
* Elsewhere: the default mail app opens with the subject and body (attachments can't be added
  that way, so the files are shown in the file manager to drag in).
* Attachments: the files from the previous step ("…and email them to Priya"), at most 10.
"""

from __future__ import annotations

import re
import subprocess
import sys
import urllib.parse
from pathlib import Path
from typing import Any, List

from dropsort.agent.rules_nlu import AgentIntent, restore_case
from dropsort.agent.tools import ToolResult

_EMAIL = re.compile(r"[\w.+-]+@[\w-]+(?:\.[\w-]+)+")
MAX_ATTACHMENTS = 10


def parse_send_mail(cmd: str) -> AgentIntent | None:
    text = " ".join((cmd or "").strip().split())
    if re.fullmatch(r"(?:please\s+)?send\s+(?:the\s+|this\s+)?(?:email|e mail|mail|draft)", text):
        return AgentIntent("send_email")
    return None


def parse_email(cmd: str, raw: str = "") -> AgentIntent | None:
    # "email them to priya@acme.com", "mail the spreadsheet to my accountant", "send it to raj by email"
    m2 = re.match(
        r"^(?:email|e mail|mail|send)\s+(?P<att>them|it|that|those|these|the files?|the spreadsheet|the zip|the document|the report)\s+"
        r"(?:to|over to)\s+(?P<to>.+?)(?P<by>\s+(?:by|via|in|over)\s+(?:email|e mail|mail))?$",
        cmd,
    )
    if m2 and (not cmd.startswith("send") or m2.group("by") or "@" in (raw or "") or re.search(r"\.(?:com|org|net|in|io|co)\b", m2.group("to"))):
        return AgentIntent("draft_email", args={"to": restore_case(raw, m2.group("to").strip()), "about": "", "attach_results": True})
    m = re.match(
        r"^(?:draft|write|compose|prepare|create|make|start|send|email|e mail|mail)\s+(?:an?\s+|the\s+)?(?:email|e mail|mail|message|note)?\s*"
        r"(?:to\s+(?P<to>.+?))?(?:\s+(?:about|regarding|re|on)\s+(?P<about>.+?))?"
        r"(?:\s+(?:with|and attach|attaching)\s+(?P<att>them|it|that|those|the files?|the spreadsheet|the zip|the document|everything)(?:\s+attached)?)?$",
        cmd,
    )
    if not m or not (m.group("to") or m.group("about") or m.group("att")):
        return None
    if not re.search(r"\b(?:email|e mail|mail|message)\b", cmd):
        return None
    to = (m.group("to") or "").strip()
    if re.fullmatch(r"(?:it|them|that|those)", to):  # "email them" -> attach, no recipient
        to, att = "", "them"
    else:
        att = m.group("att") or ""
    return AgentIntent("draft_email", args={
        "to": restore_case(raw, to) if to else "",
        "about": restore_case(raw, m.group("about") or "") if m.group("about") else "",
        "attach_results": bool(att) or bool(re.search(r"\battach", cmd)),
    })


def _attachments(session: Any) -> List[Path]:
    paths = [Path(p) for p in (getattr(session, "last_paths", None) or [])]
    paths += [Path(r.dest_path) for r in (getattr(session, "last_records", None) or [])]
    out: List[Path] = []
    for p in paths:
        if p.exists() and p.is_file() and p not in out:
            out.append(p)
    return out[:MAX_ATTACHMENTS]


def _as(s: str) -> str:
    """Quote text for AppleScript."""
    return '"' + s.replace("\\", "\\\\").replace('"', '\\"') + '"'


def compose(to: str, subject: str, body: str, files: List[Path]) -> bool:
    if sys.platform == "darwin":
        lines = [
            'tell application "Mail"',
            f"  set m to make new outgoing message with properties {{subject:{_as(subject)}, content:{_as(body)}, visible:true}}",
        ]
        if to:
            lines.append(f"  tell m to make new to recipient at end of to recipients with properties {{address:{_as(to)}}}")
        for f in files:
            lines.append(f"  tell content of m to make new attachment with properties {{file name:(POSIX file {_as(str(f))})}} at after the last paragraph")
        lines += ["  activate", "end tell"]
        try:
            res = subprocess.run(["osascript", "-e", "\n".join(lines)], capture_output=True, text=True, timeout=20)
            return res.returncode == 0
        except Exception:
            return False
    url = "mailto:" + urllib.parse.quote(to) + "?" + urllib.parse.urlencode({"subject": subject, "body": body}, quote_via=urllib.parse.quote)
    try:
        import webbrowser

        ok = webbrowser.open(url)
        if files:
            from dropsort.platform_utils import reveal_in_file_manager

            reveal_in_file_manager(files[0])
        return bool(ok)
    except Exception:
        return False


def run_draft_email(host: Any, intent: AgentIntent, session: Any) -> ToolResult:
    a = intent.args or {}
    to_raw = str(a.get("to") or "").strip()
    address = (_EMAIL.search(to_raw).group(0) if _EMAIL.search(to_raw) else "")
    who = "" if address else re.sub(r"^(?:my|the|our)\s+", "", to_raw).strip()
    files = _attachments(session) if a.get("attach_results") else []
    about = str(a.get("about") or "").strip()
    if not about and files:
        about = files[0].stem if len(files) == 1 else f"{len(files)} files"
    subject = str(a.get("subject") or "").strip() or (about[:1].upper() + about[1:] if about else "Hello")
    greeting = f"Hi {who.split()[0].capitalize()}," if who and len(who.split()) == 1 and who.lower() not in ("accountant", "boss", "team", "manager", "lawyer") else "Hi,"
    body = str(a.get("body") or "").strip()
    if not body:
        if files:
            names = ", ".join(f.name for f in files[:3]) + (f" and {len(files) - 3} more" if len(files) > 3 else "")
            body = f"{greeting}\n\nPlease find attached {names}.\n\nThanks,"
        else:
            body = f"{greeting}\n\n\n\nThanks,"
    if not compose(address, subject, body, files):
        return ToolResult("Couldn't open a draft in Mail. If macOS asked about controlling Mail, allow it and try again.", ok=False)
    bits = [f"Draft ready in Mail{' to ' + address if address else ''}."]
    if files:
        bits.append(f"Attached {files[0].name if len(files) == 1 else str(len(files)) + ' files'}.")
    if who and not address:
        bits.append(f"Add {who}'s address, then press Send.")
    else:
        bits.append("Check it, then press Send.")
    return ToolResult(
        " ".join(bits[:1]) + "\n" + " ".join(bits[1:]),
        speak="The draft is ready in Mail. I haven't sent it.",
        suggestions=[("Send the email", "send the email")],
    )


def run_send_email(host: Any, intent: AgentIntent, session: Any) -> ToolResult:
    if sys.platform != "darwin":
        return ToolResult("Sending the draft works in Mail on this Mac.", ok=False)
    script = (
        'tell application "Mail"\n'
        "  if (count of outgoing messages) is 0 then return \"none\"\n"
        "  send outgoing message 1\n"
        "  return \"sent\"\n"
        "end tell"
    )
    try:
        res = subprocess.run(["osascript", "-e", script], capture_output=True, text=True, timeout=20)
    except Exception:
        return ToolResult("I couldn't send the email.", ok=False, speak="I couldn't send the email.")
    said = (res.stdout or "").strip()
    if res.returncode != 0:
        return ToolResult(
            "I couldn't send the email. If macOS asked about controlling Mail, allow it and try again.",
            ok=False,
        )
    if said == "none":
        reply = "There isn't a draft open in Mail to send."
        return ToolResult(reply, ok=False, speak=reply, suggestions=[("Draft an email", "draft an email")])
    return ToolResult("Sent the email.", speak="Sent.")


HANDLERS_MAIL = {"draft_email": run_draft_email, "send_email": run_send_email}
