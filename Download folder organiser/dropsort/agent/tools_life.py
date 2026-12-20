"""Everyday help: reminders, calendar, timers and quick notes.

Reminders, events and notes go to Apple's Reminders, Calendar and Notes on a Mac (see life_backends),
or DropSort's own store elsewhere. Timers run inside DropSort with a sound and a spoken alert.
Adding things happens straight away and is read back exactly ("Reminder set: Call the bank,
tomorrow at 5:00 PM"); "undo" removes it. A missing or already-passed time is asked about, never guessed.
"""

from __future__ import annotations

import re
import time as _time
from datetime import datetime, timedelta
from pathlib import Path
from typing import Any, Dict, List, Optional, Tuple

from dropsort.agent.life_backends import AppUnavailable, Item, NeedsPermission, get_backend
from dropsort.agent.rules_nlu import AgentIntent, normalize, restore_case
from dropsort.agent.tools import ToolResult
from dropsort.agent.when import parse_duration, parse_when, say_when

_EVENT_NOUNS = r"(?:meeting|call|appointment|appt|lunch|dinner|breakfast|coffee|event|interview|session|class|catch ?up|standup|stand up|review|party|flight|demo|sync|1:1|one on one|doctor|dentist|gym|workout|webinar)"
_NO_TIME = re.compile(r"^(?:no time|no due date|anytime|any time|whenever|doesn t matter|it doesn t matter|no|none|skip|later)$")


# ============================================================================ parsing
def parse_life(cmd: str, raw: str = "") -> Optional[AgentIntent]:
    # --- open the apps
    m = re.match(r"^(?:open|show|launch|go to)\s+(?:the\s+|my\s+)?(?:apple\s+)?(reminders|calendar|notes)(?:\s+app)?$", cmd)
    if m:
        return AgentIntent("life_open_app", args={"app": m.group(1).capitalize()})
    m = re.match(r"^open\s+(?:the\s+)?privacy settings(?:\s+for\s+(?P<app>reminders|calendar|notes))?$", cmd)
    if m:
        return AgentIntent("life_privacy", args={"app": (m.group("app") or "").capitalize()})

    # --- "what does my day look like tomorrow", "is my afternoon free tomorrow"
    m = re.match(r"^(?:what does|how does|what will|how will)\s+(?:my\s+)?(?P<span>day|week|weekend|schedule|calendar|morning|afternoon|evening)\s+look(?:\s+like)?(?:\s+(?P<when>.+))?$", cmd)
    if m:
        when = m.group("when") or ("this week" if m.group("span") == "week" else "this weekend" if m.group("span") == "weekend" else "today")
        start, end, label = _window(when, default_today=True)
        return AgentIntent("calendar_list", args={"start": start.isoformat(), "end": end.isoformat(), "label": label})
    m = re.match(r"^(?:is|am)\s+(?:my\s+|i\s+)?(?P<part>morning|afternoon|evening|day|schedule|calendar)?\s*(?:free|clear|open|busy|available)(?:\s+(?P<when>.+))?$", cmd) or re.match(
        r"^(?:is|am)\s+my\s+(?P<part>morning|afternoon|evening|day)\s+(?P<when>today|tomorrow|monday|tuesday|wednesday|thursday|friday|saturday|sunday)\s+(?:free|clear|open|busy)$", cmd)
    if m and m.group("part"):
        start, _end, _label = _window(m.group("when") or "today", default_today=True)
        hours = {"morning": (8, 12), "afternoon": (12, 17), "evening": (17, 21)}.get(m.group("part"), (0, 24))
        s0 = start.replace(hour=hours[0], minute=0)
        e0 = s0 + timedelta(hours=hours[1] - hours[0])
        return AgentIntent("calendar_free", args={"start": s0.isoformat(), "end": e0.isoformat(), "has_time": False, "part": m.group("part")})

    # --- timers
    num = r"\d+(?:\.\d+)?|a|an|one|two|three|four|five|six|seven|eight|nine|ten|fifteen|twenty|thirty|forty five|half an?"
    m = (re.match(rf"^(?:set|start|create|put on|begin|run)?\s*(?:me\s+)?(?:a|an)?\s*(?P<n>{num})\s*(?P<u>seconds?|secs?|minutes?|mins?|hours?|hrs?)\s+timer(?:\s+(?:for|called|named)\s+(?P<label>.+))?$", cmd)
         or re.match(rf"^(?:set|start|create|put on)\s+(?:me\s+)?(?:a\s+)?timer\s+(?:for\s+)?(?P<n>{num})\s*(?P<u>seconds?|secs?|minutes?|mins?|hours?|hrs?)(?:\s+(?:for|called|named)\s+(?P<label>.+))?$", cmd)
         or re.match(rf"^timer\s+(?:for\s+)?(?P<n>{num})\s*(?P<u>seconds?|secs?|minutes?|mins?|hours?|hrs?)(?:\s+(?:for|called)\s+(?P<label>.+))?$", cmd)
         or re.match(rf"^(?:count ?down|countdown)\s+(?:from\s+)?(?P<n>{num})\s*(?P<u>seconds?|secs?|minutes?|mins?|hours?|hrs?)(?:\s+(?:for|until)\s+(?P<label>.+))?$", cmd))
    if m:
        n = _num(m.group("n"))
        u = m.group("u")
        secs = n * (1 if u.startswith("s") else 60 if u.startswith("m") else 3600)
        return AgentIntent("timer_start", args={"seconds": int(secs), "label": restore_case(raw, (m.group("label") or "").strip())})
    if re.match(r"^(?:how (?:long|much time)(?: is| s)? (?:left|remaining)(?: on (?:the |my )?timers?)?|check (?:the |my )?timers?|time left(?: on the timer)?|timer status|what s left on (?:the |my )?timer)$", cmd):
        return AgentIntent("timer_status")
    m = re.match(r"^(?:cancel|stop|clear|end|kill|turn off|delete)\s+(?:the\s+|my\s+|all\s+(?:the\s+)?|all of the\s+)?(?:(?P<label>.+?)\s+)?timers?$", cmd)
    if m:
        return AgentIntent("timer_cancel", args={"label": (m.group("label") or "").strip(), "all": cmd.split()[1:2] == ["all"]})

    # --- reminders
    m = re.match(r"^(?:remind me|set (?:a |me a )?reminder|add (?:a )?reminder|create (?:a )?reminder|make (?:a )?reminder|new reminder|reminder|"
                 r"don t let me forget|dont let me forget|don t forget|do not let me forget)\b\s*(?P<body>.*)$", cmd)
    if m:
        body = m.group("body").strip(" ,:")
        w = parse_when(body)
        title = re.sub(r"^(?:to|about|that|of|me to|me about)\s+", "", w.rest, flags=re.I).strip(" ,.")
        title = restore_case(raw, title) if title else ""
        args: Dict[str, Any] = {"title": title[:1].upper() + title[1:] if title else ""}
        if w.at is not None:
            args.update(at=w.at.isoformat(), has_time=w.has_time, in_past=w.in_past)
        return AgentIntent("reminder_add", args=args)
    m = re.match(r"^(?:what are|what s|whats|show(?: me)?|list|read(?: me)?|tell me|check|any|do i have any)\s+(?:my\s+|the\s+)?reminders?(?:\s+(?:for|due|on)?\s*(?P<when>.+))?$", cmd) or re.match(
        r"^(?:what do i (?:need|have) to do|what s on my (?:to do|todo) list|what are my to ?dos?)(?:\s+(?P<when>today|tomorrow|this week|tonight))?$", cmd
    )
    if m:
        start, end, label = _window(m.groupdict().get("when") or "")
        return AgentIntent("reminder_list", args={"start": start.isoformat() if start else "", "end": end.isoformat() if end else "", "label": label})
    m = re.match(r"^(?:mark|tick off|check off|complete|finish|close)\s+(?:the\s+)?reminder\s+(?:to\s+|about\s+)?(?P<q>.+?)(?:\s+as)?(?:\s+(?:done|complete|completed|finished))?$", cmd) or re.match(
        r"^(?:mark|tick off|check off|complete)\s+(?P<q>.+?)\s+(?:as\s+)?(?:done|complete|completed)\s+in\s+(?:my\s+)?reminders$", cmd
    )
    if m:
        return AgentIntent("reminder_done", args={"query": m.group("q").strip()})

    # --- calendar: reading
    m = re.match(r"^(?:what s|whats|what is|what|what do i have|show(?: me)?|tell me|read(?: me)?|check)\s+(?:on\s+)?(?:my\s+)?(?:calendar|schedule|agenda|plans?)?\s*(?:for\s+|on\s+)?(?P<when>today|tonight|tomorrow|this week|next week|this weekend|the weekend|monday|tuesday|wednesday|thursday|friday|saturday|sunday)$", cmd) or re.match(
        r"^(?:what s|whats|what is|what)\s+(?:on\s+)?(?:my\s+)?(?:calendar|schedule|agenda)(?:\s+(?:for\s+|on\s+)?(?P<when>.+))?$", cmd) or re.match(
        r"^(?:do i have|have i got|are there)\s+(?:any\s+)?(?:meetings?|events?|plans|appointments?|calls?)(?:\s+(?P<when>.+))?$", cmd) or re.match(
        r"^(?:what s|what|whats) on(?:\s+(?P<when>today|tonight|tomorrow|this week|next week|monday|tuesday|wednesday|thursday|friday|saturday|sunday))$", cmd)
    if m:
        start, end, label = _window(m.groupdict().get("when") or "today", default_today=True)
        return AgentIntent("calendar_list", args={"start": start.isoformat(), "end": end.isoformat(), "label": label})
    if re.match(r"^(?:when s|when is|when|what s|what is|what)\s+(?:my\s+)?next\s+(?:meeting|event|appointment|call)$", cmd):
        now = datetime.now()
        return AgentIntent("calendar_list", args={"start": now.isoformat(), "end": (now + timedelta(days=14)).isoformat(), "label": "next", "next_only": True})
    m = re.match(r"^am i (?:free|busy|available)(?P<rest>.*)$", cmd)
    if m:
        w = parse_when(m.group("rest") or "today")
        at = w.at or datetime.now()
        if w.has_time:
            start, end = at, at + (w.duration or timedelta(hours=1))
        else:
            start = at.replace(hour=0, minute=0)
            end = start + timedelta(days=1)
        return AgentIntent("calendar_free", args={"start": start.isoformat(), "end": end.isoformat(), "has_time": w.has_time})

    # --- calendar: adding
    m = (re.match(r"^(?:add|put|schedule|book|create|set up|make|pencil in)\s+(?P<what>.+?)\s+(?:to|in|on|into)\s+(?:my\s+|the\s+)?calendar(?P<rest>.*)$", cmd)
         or re.match(rf"^(?:schedule|book|set up|arrange|plan|pencil in)\s+(?P<what>.+)$", cmd)
         or re.match(rf"^(?:add|create|make|put)\s+(?:an?\s+)?(?P<what>(?:.+\s)?{_EVENT_NOUNS}\b.*)$", cmd))
    if m:
        text = (m.group("what") + " " + (m.groupdict().get("rest") or "")).strip()
        w = parse_when(text)
        is_event = bool(re.search(rf"\b{_EVENT_NOUNS}\b", text)) or "calendar" in cmd
        names_a_document = bool(re.search(r"\b(?:notes|checklist|check list|list|document|doc|letter|agenda|plan|budget|spreadsheet|sheet|report|memo|meeting minutes)\b", text))
        if "calendar" in cmd or (w.at is not None and is_event and not names_a_document):
            title = re.sub(r"^(?:an?|the|my)\s+", "", w.rest).strip(" ,.")
            title = restore_case(raw, title) if title else "Event"
            args = {"title": title[:1].upper() + title[1:]}
            if w.at is not None:
                args.update(at=w.at.isoformat(), has_time=w.has_time, in_past=w.in_past,
                            minutes=int((w.duration or timedelta(hours=1)).total_seconds() // 60))
            return AgentIntent("event_add", args=args)

    # --- quick notes ("make a note that …"; plural "notes for …" is a document)
    m = re.match(r"^(?:make|take|create|write|add|save|leave)\s+(?:me\s+)?(?:a\s+)?(?:quick\s+)?note\b\s*(?:that|saying|to say|reading|about|:|of)?\s*(?P<body>.+)$", cmd) or re.match(
        r"^(?:note down|jot down|note that|write down)\s+(?:that\s+)?(?P<body>(?!(?:meeting )?notes\b).+)$", cmd)
    if m and not re.match(r"^(?:for|on)\s", m.group("body")):
        body = restore_case(raw, m.group("body").strip(" ,:"))
        return AgentIntent("note_add", args={"body": body[:1].upper() + body[1:]})
    m = re.match(r"^(?:find|show(?: me)?|open|search|look up|read(?: me)?|what s in|what did i (?:write|note))\s+(?:my\s+|the\s+)?notes?\s+(?:about|on|for|with|called|named|titled)\s+(?P<q>.+)$", cmd)
    if m:
        return AgentIntent("note_find", args={"query": restore_case(raw, m.group("q").strip())})
    return None


def _num(s: str) -> float:
    words = {"a": 1, "an": 1, "one": 1, "two": 2, "three": 3, "four": 4, "five": 5, "six": 6, "seven": 7, "eight": 8, "nine": 9,
             "ten": 10, "fifteen": 15, "twenty": 20, "thirty": 30, "forty five": 45, "half a": 0.5, "half an": 0.5}
    s = s.strip().lower()
    return float(words.get(s, s)) if s in words else float(s)


def _window(text: str, default_today: bool = False) -> Tuple[Optional[datetime], Optional[datetime], str]:
    """'today' / 'tomorrow' / 'this week' / 'friday' -> (start, end, label)."""
    now = datetime.now()
    sod = now.replace(hour=0, minute=0, second=0, microsecond=0)
    t = normalize(text or "")
    if not t:
        return (sod, sod + timedelta(days=1), "today") if default_today else (None, None, "")
    if t in ("today", "tonight"):
        return (sod if t == "today" else now, sod + timedelta(days=1), t)
    if t == "tomorrow":
        return sod + timedelta(days=1), sod + timedelta(days=2), "tomorrow"
    if t in ("this week", "the week"):
        return now, sod + timedelta(days=7 - now.weekday()), "this week"
    if t == "next week":
        start = sod + timedelta(days=7 - now.weekday())
        return start, start + timedelta(days=7), "next week"
    if t in ("this weekend", "the weekend", "weekend"):
        sat = sod + timedelta(days=(5 - now.weekday()) % 7)
        return sat, sat + timedelta(days=2), "this weekend"
    w = parse_when(t)
    if w.at is not None:
        day = w.at.replace(hour=0, minute=0, second=0, microsecond=0)
        return day, day + timedelta(days=1), say_when(w.at, now, False)
    return (sod, sod + timedelta(days=1), "today") if default_today else (None, None, "")


# ============================================================================ dialog: asking for the time
def life_question(a: Dict[str, Any], action: str) -> Optional[Tuple[str, str, List[Tuple[str, str]]]]:
    if action == "reminder_add" and not a.get("title"):
        return ("title", "What should I remind you about?", [])
    if action == "event_add" and not a.get("title"):
        return ("title", "What's the event?", [])
    if a.get("in_past") and a.get("at"):
        at = datetime.fromisoformat(a["at"])
        tomorrow = at + timedelta(days=1)
        return ("when", f"{say_when(at)} has already passed. When should it be instead?",
                [(f"Tomorrow {tomorrow.strftime('%I:%M %p').lstrip('0')}", f"tomorrow at {tomorrow.strftime('%I:%M %p').lstrip('0')}")])
    if action == "reminder_add" and not a.get("at") and not a.get("no_time"):
        return ("when", f"When should I remind you to {_lower_first(a['title'])}?",
                [("In 1 Hour", "in 1 hour"), ("Tonight", "tonight"), ("Tomorrow 9 AM", "tomorrow at 9am"), ("No Time", "no time")])
    if action == "event_add" and (not a.get("at") or not a.get("has_time")):
        day = f" on {say_when(datetime.fromisoformat(a['at']), has_time=False)}" if a.get("at") else ""
        return ("when", f"When is {_lower_first(a['title'])}{day}?", [])
    return None


def fill_life(a: Dict[str, Any], slot: str, answer: str) -> str:
    text = normalize(answer)
    text = re.sub(r"^(?:(?:hey|ok|okay)\s+)?(?:drop|sunny)\s+", "", text)
    if slot == "title":
        t = re.sub(r"^(?:to|about|that)\s+", "", answer.strip()).strip(" .")
        if not t:
            return "Tell me in a few words."
        w = parse_when(t)
        if w.at is not None:
            a.update(at=w.at.isoformat(), has_time=w.has_time, in_past=w.in_past)
            t = w.rest or t
        a["title"] = t[:1].upper() + t[1:]
        return ""
    if slot == "when":
        if _NO_TIME.match(text):
            a.update(no_time=True, at="", in_past=False)
            return ""
        old = datetime.fromisoformat(a["at"]) if a.get("at") else None
        w = parse_when(text)
        if w.at is None:
            return "I didn't catch a time. Try “tomorrow at 9 am” or “in 2 hours”."
        at = w.at
        if old is not None and not w.has_date and w.has_time and a.get("has_time") is False:
            at = old.replace(hour=w.at.hour, minute=w.at.minute)  # "at 3" for an event already on Friday
        a.update(at=at.isoformat(), has_time=w.has_time or bool(a.get("has_time")), in_past=w.in_past)
        if w.duration:
            a["minutes"] = int(w.duration.total_seconds() // 60)
        return ""
    return ""


def _cap(s: str) -> str:
    return s[:1].upper() + s[1:] if s else s


def _lower_first(s: str) -> str:
    return s[:1].lower() + s[1:] if s and not s[:2].isupper() else s


# ============================================================================ handlers
def _permission_reply(app: str) -> ToolResult:
    return ToolResult(
        f"macOS needs your OK for DropSort to use {app}.\n"
        f"Open System Settings › Privacy & Security › Automation and allow DropSort to control {app}"
        + (f", and turn on DropSort under {app}." if app in ("Reminders", "Calendar") else "."),
        ok=False, speak=f"I need your permission to use {app}. I've put the steps on screen.",
        suggestions=[("Open Settings", f"open privacy settings for {app.lower()}")],
    )


def _call(fn, app: str):
    try:
        return fn(), None
    except NeedsPermission:
        return None, _permission_reply(app)
    except AppUnavailable as exc:
        return None, ToolResult(f"{app} didn't respond: {str(exc)[:160]}", ok=False)


def _attach_context(title: str, session: Any) -> Tuple[str, str]:
    """'pay it' right after finding a file: name the file in the reminder and keep its path in the notes."""
    paths = [Path(p) for p in (getattr(session, "last_paths", None) or [])]
    paths += [Path(r.dest_path) for r in (getattr(session, "last_records", None) or [])]
    paths = [p for p in paths if p.exists()]
    if not paths or not re.search(r"\b(?:it|this|that|them|those)\b", title, re.I):
        return title, ""
    name = re.sub(r"[_\-]+", " ", paths[0].stem).strip()
    new = re.sub(r"\b(?:it|this|that)\b", f"the {name}", title, count=1, flags=re.I)
    return new, "File: " + "\n".join(str(p) for p in paths[:3])


def run_reminder_add(host: Any, intent: AgentIntent, session: Any) -> ToolResult:
    a = intent.args or {}
    title, notes = _attach_context(_cap(str(a.get("title") or "")), session)
    due = datetime.fromisoformat(a["at"]) if a.get("at") else None
    if due is not None and not a.get("has_time"):
        due = due.replace(hour=9, minute=0)
    be = get_backend(host)
    rid, err = _call(lambda: be.add_reminder(title, due, notes), "Reminders")
    if err:
        return err

    def undo() -> str:
        _ok, e = _call(lambda: be.delete_reminder(rid), "Reminders")
        return f"Removed the reminder “{title}”." if not e else e.reply

    when = say_when(due, has_time=True) if due else "no time set"
    where = "in Reminders" if be.name == "apple" else "in DropSort"
    return ToolResult(f"Reminder set: {title}\n{when[:1].upper() + when[1:]}, {where}.",
                      undo=undo, speak=f"Okay, I'll remind you to {_lower_first(title)} {when}." if due else f"Okay, added {title} to your reminders.",
                      suggestions=[("Undo", "undo that"), ("My Reminders", "what are my reminders")])


def run_reminder_list(host: Any, intent: AgentIntent, session: Any) -> ToolResult:
    a = intent.args or {}
    start = datetime.fromisoformat(a["start"]) if a.get("start") else None
    end = datetime.fromisoformat(a["end"]) if a.get("end") else None
    be = get_backend(host)
    items, err = _call(lambda: be.list_reminders(start, end), "Reminders")
    if err:
        return err
    label = str(a.get("label") or "")
    if not items:
        return ToolResult(f"No reminders{' ' + label if label else ''}.", speak=f"Nothing{' ' + label if label else ''}. You're all clear.")
    lines = [f"{len(items)} {'reminder' if len(items) == 1 else 'reminders'}{' ' + label if label else ''}"]
    for it in items[:8]:
        lines.append(f"{it.title}" + (f", {say_when(it.at)}" if it.at else ""))
    if len(items) > 8:
        lines.append(f"and {len(items) - 8} more")
    spoken = ", ".join(it.title for it in items[:3])
    return ToolResult("\n".join(lines), speak=f"You have {len(items)}: {spoken}{' and more' if len(items) > 3 else ''}.",
                      suggestions=[("Open Reminders", "open reminders")])


def run_reminder_done(host: Any, intent: AgentIntent, session: Any) -> ToolResult:
    q = str((intent.args or {}).get("query") or "").strip()
    be = get_backend(host)
    out, err = _call(lambda: be.complete_reminder(q), "Reminders")
    if err:
        return err
    if not out:
        return ToolResult(f"I couldn't find an open reminder about “{q}”.", ok=False)
    rid, name = (out.split("\t", 1) + [q])[:2]

    def undo() -> str:
        _ok, e = _call(lambda: be.uncomplete_reminder(rid), "Reminders")
        return f"“{name}” is open again." if not e else e.reply

    return ToolResult(f"Marked done: {name}.", undo=undo, suggestions=[("Undo", "undo that")])


def _event_line(it: Item) -> str:
    if it.all_day:
        return f"{it.title} (all day)"
    if it.at is None:
        return it.title
    t = it.at.strftime("%I:%M %p").lstrip("0")
    e = it.end.strftime("%I:%M %p").lstrip("0") if it.end else ""
    return f"{t}{'–' + e if e else ''}  {it.title}"


def run_calendar_list(host: Any, intent: AgentIntent, session: Any) -> ToolResult:
    a = intent.args or {}
    start, end = datetime.fromisoformat(a["start"]), datetime.fromisoformat(a["end"])
    be = get_backend(host)
    items, err = _call(lambda: be.list_events(start, end), "Calendar")
    if err:
        return err
    label = str(a.get("label") or "")
    if a.get("next_only"):
        upcoming = [i for i in items if i.at and i.at >= datetime.now()]
        if not upcoming:
            return ToolResult("Nothing on your calendar in the next two weeks.")
        nxt = upcoming[0]
        return ToolResult(f"Next: {nxt.title}\n{say_when(nxt.at)}" + (f" ({nxt.where})" if nxt.where else "") + ".",
                          speak=f"Your next one is {nxt.title}, {say_when(nxt.at)}.", suggestions=[("Open Calendar", "open calendar")])
    if not items:
        return ToolResult(f"Nothing on your calendar {label}.", speak=f"Your calendar is clear {label}.", suggestions=[("Open Calendar", "open calendar")])
    multi_day = (end - start) > timedelta(days=1)
    lines = [f"{len(items)} {'event' if len(items) == 1 else 'events'} {label}"]
    last_day = None
    for it in items[:10]:
        if multi_day and it.at and it.at.date() != last_day:
            last_day = it.at.date()
            lines.append(say_when(it.at, has_time=False).capitalize() + ":")
        lines.append(_event_line(it))
    if len(items) > 10:
        lines.append(f"and {len(items) - 10} more")
    first = items[0]
    spoken = f"You have {len(items)} {label}. First, {first.title}" + (f" at {first.at.strftime('%I:%M %p').lstrip('0')}" if first.at and not first.all_day else "") + "."
    return ToolResult("\n".join(lines), speak=spoken, suggestions=[("Open Calendar", "open calendar")])


def run_calendar_free(host: Any, intent: AgentIntent, session: Any) -> ToolResult:
    a = intent.args or {}
    start, end = datetime.fromisoformat(a["start"]), datetime.fromisoformat(a["end"])
    be = get_backend(host)
    items, err = _call(lambda: be.list_events(start, end), "Calendar")
    if err:
        return err
    busy = [i for i in items if not i.all_day]
    when = say_when(start, has_time=bool(a.get("has_time")))
    if a.get("part"):
        day = say_when(start, has_time=False)
        when = f"{day} {a['part']}" if a["part"] != "day" else day
    if not busy:
        return ToolResult(f"You're free {when}.", speak=f"Yes, you're free {when}.")
    return ToolResult(f"You're busy {when}:\n" + "\n".join(_event_line(i) for i in busy[:5]),
                      speak=f"No. You have {busy[0].title} then.", suggestions=[("Open Calendar", "open calendar")])


def run_event_add(host: Any, intent: AgentIntent, session: Any) -> ToolResult:
    a = intent.args or {}
    title = _cap(str(a.get("title") or "Event"))
    if not a.get("at"):
        return ToolResult("When is it? For example: tomorrow at 3 pm.", ok=False)
    start = datetime.fromisoformat(a["at"])
    end = start + timedelta(minutes=int(a.get("minutes") or 60))
    be = get_backend(host)
    out, err = _call(lambda: be.add_event(title, start, end, str(a.get("notes") or "")), "Calendar")
    if err:
        return err
    uid, cal = (str(out).split("\t", 1) + [""])[:2]

    def undo() -> str:
        _ok, e = _call(lambda: be.delete_event(uid), "Calendar")
        return f"Removed “{title}” from your calendar." if not e else e.reply

    mins = int((end - start).total_seconds() // 60)
    length = f"{mins // 60} hour{'s' if mins >= 120 else ''}" if mins % 60 == 0 else f"{mins} minutes"
    return ToolResult(f"Added to your calendar: {title}\n{say_when(start)[:1].upper() + say_when(start)[1:]}, {length}" + (f" ({cal})" if cal else "") + ".",
                      undo=undo, speak=f"Added {title}, {say_when(start)}.",
                      suggestions=[("Undo", "undo that"), ("Open Calendar", "open calendar")])


def run_note_add(host: Any, intent: AgentIntent, session: Any) -> ToolResult:
    body = _cap(str((intent.args or {}).get("body") or "").strip())
    if not body:
        return ToolResult("What should the note say?", ok=False)
    words = body.split()
    title = " ".join(words[:7]).rstrip(",.;:") + ("…" if len(words) > 7 else "")
    be = get_backend(host)
    nid, err = _call(lambda: be.add_note(title, body), "Notes")
    if err:
        return err

    def undo() -> str:
        _ok, e = _call(lambda: be.delete_note(nid), "Notes")
        return "Removed the note." if not e else e.reply

    where = "in Notes" if be.name == "apple" else "in DropSort"
    return ToolResult(f"Noted {where}:\n{body[:200]}", undo=undo, speak="Got it, noted.",
                      suggestions=[("Undo", "undo that"), ("Open Notes", "open notes")])


def run_note_find(host: Any, intent: AgentIntent, session: Any) -> ToolResult:
    q = str((intent.args or {}).get("query") or "").strip()
    be = get_backend(host)
    items, err = _call(lambda: be.find_notes(q), "Notes")
    if err:
        return err
    if not items:
        return ToolResult(f"No notes about “{q}”.", ok=False)
    lines = [f"{len(items)} {'note' if len(items) == 1 else 'notes'} about “{q}”"] + [
        it.title + (f", {say_when(it.at, has_time=False)}" if it.at else "") for it in items[:6]]
    return ToolResult("\n".join(lines), speak=f"I found {len(items)}. The first is {items[0].title}.", suggestions=[("Open Notes", "open notes")])


def run_open_app(host: Any, intent: AgentIntent, session: Any) -> ToolResult:
    app = str((intent.args or {}).get("app") or "Reminders")
    be = get_backend(host)
    if be.name != "apple":
        return ToolResult(f"{app} isn't available here. Ask me, for example “what are my reminders”.", ok=False)
    be.open_app(app)
    return ToolResult(f"Opened {app}.", speak="")


def run_privacy(host: Any, intent: AgentIntent, session: Any) -> ToolResult:
    import subprocess
    import sys

    if sys.platform == "darwin":
        subprocess.Popen(["open", "x-apple.systempreferences:com.apple.preference.security?Privacy_Automation"])
        return ToolResult("Opened Privacy & Security › Automation. Turn on DropSort for the app, then ask me again.", speak="")
    return ToolResult("Privacy settings are only needed on a Mac.", ok=False)


# ---------------------------------------------------------------------------- timers
class _SessionTimers:
    """Used when there's no app around (tests): timers are tracked but never ring."""

    def __init__(self) -> None:
        self.items: List[Dict[str, Any]] = []

    def start_timer(self, seconds: int, label: str) -> str:
        tid = str(len(self.items) + 1)
        self.items.append({"id": tid, "label": label, "ends": _time.time() + seconds})
        return tid

    def timers(self) -> List[Tuple[str, str, float]]:
        now = _time.time()
        self.items = [t for t in self.items if t["ends"] > now]
        return [(t["id"], t["label"], t["ends"] - now) for t in self.items]

    def cancel_timer(self, tid: str) -> bool:
        before = len(self.items)
        self.items = [t for t in self.items if t["id"] != tid]
        return len(self.items) < before


def _timer_host(host: Any, session: Any):
    if all(callable(getattr(host, n, None)) for n in ("start_timer", "timers", "cancel_timer")):
        return host
    if session is not None and not hasattr(session, "_timers"):
        session._timers = _SessionTimers()
    return getattr(session, "_timers", _SessionTimers())


def _say_secs(secs: float) -> str:
    secs = int(round(secs))
    h, rem = divmod(secs, 3600)
    m, s = divmod(rem, 60)
    parts = []
    if h:
        parts.append(f"{h} hour{'s' if h != 1 else ''}")
    if m:
        parts.append(f"{m} minute{'s' if m != 1 else ''}")
    if s and not h and m < 5:
        parts.append(f"{s} second{'s' if s != 1 else ''}")
    return " and ".join(parts) or "a moment"


def run_timer_start(host: Any, intent: AgentIntent, session: Any) -> ToolResult:
    a = intent.args or {}
    secs = int(a.get("seconds") or 0)
    if secs <= 0 or secs > 24 * 3600:
        return ToolResult("Timers can run from a second up to 24 hours.", ok=False)
    label = str(a.get("label") or "").strip()
    th = _timer_host(host, session)
    tid = th.start_timer(secs, label)

    def undo() -> str:
        th.cancel_timer(tid)
        return "Timer cancelled."

    what = f"{_say_secs(secs)} timer" + (f" for {label}" if label else "")
    return ToolResult(f"Timer set: {_say_secs(secs)}" + (f"\nFor {label}." if label else "."), undo=undo,
                      speak=f"{what[:1].upper() + what[1:]}, starting now.", suggestions=[("Cancel", "cancel the timer"), ("Time Left", "how long is left")])


def run_timer_status(host: Any, intent: AgentIntent, session: Any) -> ToolResult:
    running = _timer_host(host, session).timers()
    if not running:
        return ToolResult("No timers running.")
    lines = [f"{_say_secs(left)} left" + (f" ({label})" if label else "") for _tid, label, left in sorted(running, key=lambda t: t[2])]
    return ToolResult("\n".join(lines), speak=lines[0] + ".")


def run_timer_cancel(host: Any, intent: AgentIntent, session: Any) -> ToolResult:
    a = intent.args or {}
    th = _timer_host(host, session)
    running = th.timers()
    if not running:
        return ToolResult("No timers running.")
    label = normalize(str(a.get("label") or ""))
    targets = running if a.get("all") or len(running) == 1 or not label else [t for t in running if label in normalize(t[1])]
    if not targets:
        return ToolResult(f"No timer called “{a.get('label')}”.", ok=False)
    if len(targets) > 1 and not a.get("all") and not label:
        targets = sorted(targets, key=lambda t: t[2])[:1]  # "cancel the timer" with several: the one ending soonest
    for tid, _l, _left in targets:
        th.cancel_timer(tid)
    return ToolResult("Timer cancelled." if len(targets) == 1 else f"Cancelled {len(targets)} timers.")


HANDLERS_LIFE = {
    "reminder_add": run_reminder_add, "reminder_list": run_reminder_list, "reminder_done": run_reminder_done,
    "calendar_list": run_calendar_list, "calendar_free": run_calendar_free, "event_add": run_event_add,
    "note_add": run_note_add, "note_find": run_note_find, "life_open_app": run_open_app, "life_privacy": run_privacy,
    "timer_start": run_timer_start, "timer_status": run_timer_status, "timer_cancel": run_timer_cancel,
}
LIFE_DIALOG_ACTIONS = frozenset({"reminder_add", "event_add"})
