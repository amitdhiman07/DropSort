"""Phase 4 — everyday life + work assistant: daily brief and catch-up.

All data stays on this Mac (Calendar/Reminders apps or DropSort's local store,
plus local file history and Sunny memory). Nothing is uploaded.
"""

from __future__ import annotations

import re
from datetime import datetime, timedelta
from typing import Any, Dict, List, Optional, Tuple

from dropsort.agent.life_backends import AppUnavailable, NeedsPermission
from dropsort.agent.rules_nlu import AgentIntent
from dropsort.agent.tools import ToolResult, ToolSpec
from dropsort.agent.when import say_when


TOOL_SPECS_ASSISTANT = {
    s.name: s
    for s in (
        ToolSpec(
            "assistant_brief",
            "Give a short everyday brief: today's calendar, open reminders, files waiting, and useful memories.",
            {"when": {"type": "string", "description": "today, tomorrow, or this week"}},
        ),
    )
}


def parse_assistant(cmd: str) -> Optional[AgentIntent]:
    """Catch-up / daily brief phrases. ``cmd`` is already normalized."""
    c = (cmd or "").strip()
    if not c:
        return None

    # Explicit brief / day overview (accept raw "what's" or normalized "what s")
    _what = r"what(?:'s|s| s| is)"
    _how = r"how(?:'s|s| s| is)"
    if re.match(
        rf"^(?:brief me|catch me up|give me (?:a |my )?(?:brief|rundown|overview|summary)|"
        rf"{_what} (?:on )?(?:my )?(?:plate|agenda|schedule|day)(?: (?:look like|looking like))?|"
        rf"{_what} (?:on )?today|{_what} coming up|"
        rf"{_how} my day(?: looking)?|plan my day|"
        rf"what do i (?:have|need)(?: to do)?(?: today)?|"
        rf"start (?:my )?day|ready for (?:the |my )?day)\??$",
        c,
    ):
        return AgentIntent("assistant_brief", args={"when": "today"})

    if re.match(
        rf"^(?:{_what} (?:on )?(?:for )?tomorrow|brief me (?:on |for )?tomorrow|"
        rf"{_how} tomorrow(?: looking)?)\??$",
        c,
    ):
        return AgentIntent("assistant_brief", args={"when": "tomorrow"})

    if re.match(
        rf"^(?:{_what} (?:on )?(?:this )?week|brief me (?:on |for )?(?:this )?week|"
        rf"{_how} (?:my |the )?week(?: looking)?)\??$",
        c,
    ):
        return AgentIntent("assistant_brief", args={"when": "week"})

    # Warm openers that should feel like an assistant, not empty small talk
    if re.match(
        r"^(?:good morning|morning sunny|hey sunny(?: good morning)?|"
        r"good afternoon|good evening)(?:[,.]?\s*(?:sunny|dropsort)?)?$",
        c,
    ):
        return AgentIntent("assistant_brief", args={"when": "today", "greeting": True})

    return None


def _pending_count(host: Any) -> int:
    try:
        plans = getattr(host, "_all_plans", None) or []
        filtered = host._filtered_plans(plans) if hasattr(host, "_filtered_plans") else plans
        return len(filtered)
    except Exception:
        return 0


def _window(when: str) -> Tuple[datetime, datetime, str]:
    now = datetime.now().replace(second=0, microsecond=0)
    start = now.replace(hour=0, minute=0)
    w = (when or "today").lower()
    if w in ("tomorrow", "tmr", "tmrw"):
        start = start + timedelta(days=1)
        end = start + timedelta(days=1)
        return start, end, "tomorrow"
    if w in ("week", "this week"):
        end = start + timedelta(days=7)
        return start, end, "this week"
    end = start + timedelta(days=1)
    return start, end, "today"


def _event_line(it: Any) -> str:
    if getattr(it, "all_day", False):
        return f"{it.title} (all day)"
    if it.at is None:
        return it.title
    t = it.at.strftime("%I:%M %p").lstrip("0")
    e = it.end.strftime("%I:%M %p").lstrip("0") if it.end else ""
    return f"{t}{'–' + e if e else ''}  {it.title}"


def _list_safe(be: Any, kind: str, start: datetime, end: datetime) -> Tuple[List[Any], str]:
    """Fetch calendar/reminders with a short timeout; never hang the agent."""
    # Brief must stay snappy — don't wait on stuck AppleScript permission dialogs.
    timeout = 8.0
    try:
        if kind == "events":
            return list(be.list_events(start, end, timeout=timeout) or []), ""
        return list(be.list_reminders(start, end, timeout=timeout) or []), ""
    except TypeError:
        # Older backends / fakes without timeout kwarg
        try:
            if kind == "events":
                return list(be.list_events(start, end) or []), ""
            return list(be.list_reminders(start, end) or []), ""
        except NeedsPermission as exc:
            return [], f"need_permission:{exc.app}"
        except AppUnavailable as exc:
            return [], str(exc)[:120] or "unavailable"
        except Exception as exc:
            return [], exc.__class__.__name__
    except NeedsPermission as exc:
        return [], f"need_permission:{exc.app}"
    except AppUnavailable as exc:
        return [], str(exc)[:120] or "unavailable"
    except Exception as exc:
        return [], exc.__class__.__name__


def run_assistant_brief(host: Any, intent: AgentIntent, session: Any) -> ToolResult:
    from dropsort.agent.life_backends import get_backend
    from dropsort.agent.memory import memory_for

    args = intent.args or {}
    start, end, label = _window(str(args.get("when") or "today"))
    greeting = bool(args.get("greeting"))
    hour = datetime.now().hour
    hello = "Good morning" if hour < 12 else ("Good afternoon" if hour < 18 else "Good evening")

    sections: List[str] = []
    speak_bits: List[str] = []
    chips: List[Tuple[str, str]] = []

    if greeting:
        sections.append(f"{hello}. Here's your {label}.")
    else:
        sections.append(f"Here's your {label}.")

    be = get_backend(host)

    events, ev_err = _list_safe(be, "events", start, end)
    if ev_err.startswith("need_permission:"):
        app = ev_err.split(":", 1)[1]
        sections.append(f"Calendar: needs permission for {app}.")
        chips.append(("Open Settings", f"open privacy settings for {app.lower()}"))
    elif ev_err:
        sections.append("Calendar: couldn't read it right now.")
    elif not events:
        sections.append(f"Calendar: clear {label}.")
        speak_bits.append(f"Your calendar is clear {label}")
    else:
        sections.append(f"Calendar ({len(events)}):")
        for it in events[:6]:
            sections.append(f"  • {_event_line(it)}")
        if len(events) > 6:
            sections.append(f"  • and {len(events) - 6} more")
        first = events[0]
        speak_bits.append(
            f"{len(events)} event{'s' if len(events) != 1 else ''}, starting with {first.title}"
        )
        chips.append(("Open Calendar", "open calendar"))

    reminders, rem_err = _list_safe(be, "reminders", start, end)
    if rem_err.startswith("need_permission:"):
        app = rem_err.split(":", 1)[1]
        sections.append(f"Reminders: needs permission for {app}.")
        chips.append(("Open Settings", f"open privacy settings for {app.lower()}"))
    elif rem_err:
        sections.append("Reminders: couldn't read them right now.")
    elif not reminders:
        sections.append("Reminders: nothing due.")
    else:
        sections.append(f"Reminders ({len(reminders)}):")
        for it in reminders[:6]:
            when = f", {say_when(it.at)}" if it.at else ""
            sections.append(f"  • {it.title}{when}")
        if len(reminders) > 6:
            sections.append(f"  • and {len(reminders) - 6} more")
        speak_bits.append(f"{len(reminders)} reminder{'s' if len(reminders) != 1 else ''}")
        chips.append(("My Reminders", "what are my reminders"))

    pending = _pending_count(host)
    if pending:
        sections.append(f"Files: {pending} waiting to be sorted.")
        speak_bits.append(f"{pending} file{'s' if pending != 1 else ''} waiting")
        chips.append(("Sort Now", "sort now"))
    else:
        sections.append("Files: watched folders look tidy.")

    try:
        mem = memory_for(host)
        items = mem.relevant(f"schedule work {label}", limit=3) or mem.list_active()[:3]
        if items:
            sections.append("Remembered:")
            for m in items:
                sections.append(f"  • {m.label}")
            chips.append(("What do you remember?", "what do you remember"))
    except Exception:
        pass

    chips.extend([("Brief Tomorrow", "brief me for tomorrow"), ("Examples", "help")])
    seen = set()
    uniq: List[Tuple[str, str]] = []
    for lab, cmd in chips:
        if lab not in seen:
            seen.add(lab)
            uniq.append((lab, cmd))

    reply = "\n".join(sections)
    if speak_bits:
        speak = f"{hello}. " + "; ".join(speak_bits) + "."
    else:
        speak = f"{hello}. Here's your {label}."
    return ToolResult(reply, speak=speak, suggestions=uniq[:6])


HANDLERS_ASSISTANT: Dict[str, Any] = {
    "assistant_brief": run_assistant_brief,
}
