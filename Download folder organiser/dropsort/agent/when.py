"""Understanding when: "tomorrow at 5", "next Friday 9am", "in 2 hours", "on the 25th at 3:30 pm", "tonight".

``parse_when(text, now)`` finds a date and/or time in a request and returns it with the rest of the
text (the reminder's title, the event's name). Rules that matter for reminders:
* "at 5" with no am/pm means the next 5 o'clock that's still ahead (5 pm if it's already past 5 am).
* A time that has already passed today, with no day given, means tomorrow.
* A weekday means the next one ("Friday" on a Friday means today if the time is still ahead).
* A date with no time gets ``has_time = False`` (callers pick a sensible default, e.g. 9 am).
"""

from __future__ import annotations

import re
from dataclasses import dataclass
from datetime import date, datetime, time, timedelta
from typing import Optional, Tuple

_WEEKDAYS = {"monday": 0, "mon": 0, "tuesday": 1, "tue": 1, "tues": 1, "wednesday": 2, "wed": 2, "thursday": 3, "thu": 3,
             "thur": 3, "thurs": 3, "friday": 4, "fri": 4, "saturday": 5, "sat": 5, "sunday": 6, "sun": 6}
_MONTHS = {"january": 1, "jan": 1, "february": 2, "feb": 2, "march": 3, "mar": 3, "april": 4, "apr": 4, "may": 5, "june": 6,
           "jun": 6, "july": 7, "jul": 7, "august": 8, "aug": 8, "september": 9, "sep": 9, "sept": 9, "october": 10, "oct": 10,
           "november": 11, "nov": 11, "december": 12, "dec": 12}
_NUM_WORDS = {"one": 1, "two": 2, "three": 3, "four": 4, "five": 5, "six": 6, "seven": 7, "eight": 8, "nine": 9, "ten": 10,
              "eleven": 11, "twelve": 12, "fifteen": 15, "twenty": 20, "thirty": 30, "forty five": 45, "forty": 40, "fifty": 50,
              "a": 1, "an": 1, "half an": 0.5, "a couple of": 2, "couple of": 2, "a few": 3, "few": 3}
_PARTS_OF_DAY = {"morning": time(9, 0), "this morning": time(9, 0), "afternoon": time(14, 0), "this afternoon": time(14, 0),
                 "evening": time(18, 0), "this evening": time(18, 0), "tonight": time(20, 0), "noon": time(12, 0),
                 "midday": time(12, 0), "lunchtime": time(12, 30), "lunch time": time(12, 30), "midnight": time(23, 59),
                 "end of day": time(17, 0), "end of the day": time(17, 0), "eod": time(17, 0)}


@dataclass
class When:
    at: Optional[datetime]
    has_date: bool = False
    has_time: bool = False
    rest: str = ""  # the text without the date / time words
    duration: Optional[timedelta] = None  # "for an hour", "for 30 minutes"
    in_past: bool = False  # an explicit time that has already gone ("today at 5" said at 9 pm): ask, don't guess


def _num(s: str) -> Optional[float]:
    s = s.strip().lower()
    if s in _NUM_WORDS:
        return float(_NUM_WORDS[s])
    try:
        return float(s)
    except ValueError:
        return None


def _cut(text: str, m: "re.Match[str]") -> str:
    return (text[: m.start()] + " " + text[m.end():]).strip()


def parse_duration(text: str) -> Tuple[Optional[timedelta], str]:
    """'for an hour', 'for 30 minutes', 'for 1.5 hours' -> (duration, text without it)."""
    m = re.search(r"\bfor\s+(?P<n>\d+(?:\.\d+)?|an?|half an|one|two|three|four|five|ten|fifteen|twenty|thirty|forty five|ninety)\s*"
                  r"(?P<u>hours?|hrs?|h|minutes?|mins?|m)\b", text, re.I)
    if not m:
        m2 = re.search(r"\bfor\s+(?:half an hour|an hour and a half)\b", text, re.I)
        if m2:
            return (timedelta(minutes=30) if "half an hour" in m2.group(0).lower() else timedelta(minutes=90)), _cut(text, m2)
        return None, text
    n = _num(m.group("n")) if m.group("n").lower() != "ninety" else 90.0
    if n is None:
        return None, text
    unit = m.group("u").lower()
    d = timedelta(hours=n) if unit.startswith("h") else timedelta(minutes=n)
    return d, _cut(text, m)


def parse_when(text: str, now: Optional[datetime] = None) -> When:
    now = now or datetime.now()
    t = " " + re.sub(r"\s+", " ", text or "").strip() + " "
    low = t.lower()
    day: Optional[date] = None
    clock: Optional[time] = None
    from_weekday = False
    default_clock = False  # "tonight", "this evening": a typical time, not one the user said
    ambiguous_hour = False  # "at 5": am/pm not said
    duration, t = parse_duration(t)
    low = t.lower()

    # --- relative: "in 2 hours", "in 10 minutes", "in a week", "in 3 days"
    m = re.search(r"\bin\s+(?P<n>\d+(?:\.\d+)?|an?|half an|a couple of|couple of|a few|few|one|two|three|four|five|six|seven|eight|nine|ten|fifteen|twenty|thirty|forty five)\s*"
                  r"(?P<u>minutes?|mins?|hours?|hrs?|days?|weeks?)\b", low)
    if m:
        n = _num(m.group("n")) or 1
        u = m.group("u")
        delta = (timedelta(minutes=n) if u.startswith("m") else timedelta(hours=n) if u.startswith("h")
                 else timedelta(days=n) if u.startswith("d") else timedelta(weeks=n))
        at = now + delta
        has_time = u.startswith(("m", "h"))
        rest = _cut(t, m)
        return When(at.replace(second=0, microsecond=0) if has_time else datetime.combine(at.date(), time(9, 0)),
                    has_date=True, has_time=has_time, rest=_tidy(rest), duration=duration)

    # --- day words
    for pat, fn in (
        (r"\b(?:today|tonight|this (?:morning|afternoon|evening))\b", lambda: now.date()),
        (r"\b(?:tomorrow|tmrw|tmr)\b", lambda: now.date() + timedelta(days=1)),
        (r"\bday after tomorrow\b", lambda: now.date() + timedelta(days=2)),
    ):
        m = re.search(pat, low)
        if m:
            if "day after" in m.group(0):
                day = now.date() + timedelta(days=2)
            else:
                day = fn()
            if not re.search(r"\btonight|this (?:morning|afternoon|evening)\b", m.group(0)):
                t = _cut(t, m)
                low = t.lower()
            break
    if day is None:
        m = re.search(r"\b(?:(?P<next>next|this|coming|on)\s+)?(?P<wd>monday|tuesday|wednesday|thursday|friday|saturday|sunday|mon|tues|tue|wed|thurs|thur|thu|fri|sat|sun)\b", low)
        if m:
            ahead = (_WEEKDAYS[m.group("wd")] - now.weekday()) % 7
            if ahead == 0 and m.group("next") == "next":
                ahead = 7  # "next Friday" said on a Friday: a week from today
            day = now.date() + timedelta(days=ahead)
            from_weekday = True
            t = _cut(t, m)
            low = t.lower()
    if day is None:
        # "on the 25th", "on 25 december", "december 25", "25/12", "next week", "next month"
        m = (re.search(r"\b(?:on\s+)?(?:the\s+)?(?P<d>\d{1,2})(?:st|nd|rd|th)?\s+(?:of\s+)?(?P<mo>january|february|march|april|may|june|july|august|september|october|november|december|jan|feb|mar|apr|jun|jul|aug|sept|sep|oct|nov|dec)\b", low)
             or re.search(r"\b(?:on\s+)?(?P<mo>january|february|march|april|june|july|august|september|october|november|december|jan|feb|mar|apr|jun|jul|aug|sept|sep|oct|nov|dec)\s+(?P<d>\d{1,2})(?:st|nd|rd|th)?\b", low))
        if m:
            mo, d = _MONTHS[m.group("mo")], int(m.group("d"))
            try:
                cand = date(now.year, mo, d)
                if cand < now.date():
                    cand = date(now.year + 1, mo, d)
                day = cand
                t = _cut(t, m)
                low = t.lower()
            except ValueError:
                pass
        if day is None:
            m = re.search(r"\b(?:on\s+)?the\s+(?P<d>\d{1,2})(?:st|nd|rd|th)\b", low)
            if m:
                d = int(m.group("d"))
                y, mo = now.year, now.month
                try:
                    cand = date(y, mo, d)
                    if cand < now.date():
                        y, mo = (y + 1, 1) if mo == 12 else (y, mo + 1)
                        cand = date(y, mo, d)
                    day = cand
                    t = _cut(t, m)
                    low = t.lower()
                except ValueError:
                    pass
        if day is None:
            m = re.search(r"\bnext week\b", low)
            if m:
                day = now.date() + timedelta(days=(7 - now.weekday()))  # next Monday
                t = _cut(t, m)
                low = t.lower()

    # --- time of day: "at 5", "at 5:30 pm", "17:00", "5pm", "noon", "in the morning"
    m = re.search(r"\b(?:at\s+|@\s*|by\s+|around\s+|about\s+)?(?P<h>\d{1,2})(?::|\.)(?P<mi>\d{2})\s*(?P<ap>a\.?m\.?|p\.?m\.?)?(?=\W|$)", low)
    if not m:
        m = re.search(r"\b(?:at\s+|@\s*|by\s+|around\s+|about\s+)?(?P<h>\d{1,2})\s*(?P<ap>a\.?m\.?|p\.?m\.?|o'?clock|oclock)(?=\W|$)", low)
    if not m:
        m = re.search(r"\b(?:at|by|around)\s+(?P<h>\d{1,2})(?P<mi>)(?P<ap>)\b(?!\s*(?:minutes?|mins?|hours?|days?|%|files?|items?))", low)
    if m:
        h = int(m.group("h"))
        mi = int(m.group("mi")) if m.groupdict().get("mi") else 0
        ap = (m.group("ap") or "").replace(".", "").lower()
        if h <= 23 and mi <= 59:
            if ap.startswith("p") and h < 12:
                h += 12
            elif ap.startswith("a") and h == 12:
                h = 0
            elif not ap.startswith(("a", "p")) and h <= 12 and ":" not in m.group(0) and h != 0:
                ambiguous_hour = True
            elif not ap.startswith(("a", "p")) and ":" in m.group(0) and h < 12:
                ambiguous_hour = True
            clock = time(h % 24, mi)
            t = _cut(t, m)
            low = t.lower()
    for word, tm in sorted(_PARTS_OF_DAY.items(), key=lambda kv: -len(kv[0])):
        m = re.search(rf"\b(?:in the |at |this |by )?{re.escape(word)}\b", low)
        if m:
            if clock is None:
                clock = tm
                default_clock = True
            elif ambiguous_hour and word in ("evening", "this evening", "tonight", "afternoon", "this afternoon") and clock.hour < 12:
                clock = time(clock.hour + 12, clock.minute)
                ambiguous_hour = False
            elif ambiguous_hour and word in ("morning", "this morning"):
                ambiguous_hour = False
            t = _cut(t, m)
            low = t.lower()
            if word == "tonight" and day is None:
                day = now.date()
            break

    if day is None and clock is None:
        return When(None, rest=_tidy(t), duration=duration)
    if clock is not None and ambiguous_hour:
        # "at 5" with no am/pm: the next 5 o'clock from now, preferring daytime hours (7 am to 9 pm)
        base_day = day or now.date()
        am = datetime.combine(base_day, clock)
        pm = datetime.combine(base_day, time((clock.hour + 12) % 24, clock.minute)) if clock.hour < 12 else am
        candidates = [c for c in (am, pm) if 7 <= c.hour <= 21] or [am, pm]
        past = False
        if day is None:
            future = [c for c in sorted(candidates) if c > now]
            at = future[0] if future else datetime.combine(now.date() + timedelta(days=1), sorted(candidates)[0].time())
        else:
            at = sorted(candidates)[0] if clock.hour >= 7 else sorted(candidates)[-1]
            if at <= now:
                if from_weekday:
                    at += timedelta(days=7)  # "Friday at 1" said on Friday night: next Friday
                else:
                    past = True
        return When(at, has_date=True, has_time=True, rest=_tidy(t), duration=duration, in_past=past)
    if clock is not None:
        base_day = day or now.date()
        at = datetime.combine(base_day, clock)
        past = False
        if at <= now:
            if day is None:
                at += timedelta(days=1)  # a time that's passed today, with no day said, means tomorrow
            elif from_weekday:
                at += timedelta(days=7)  # "Friday at 9" said on Friday at 10: next Friday
            elif default_clock and base_day == now.date():
                # "tonight" / "this evening" after that time: soon, on the next quarter hour
                q = (now + timedelta(minutes=15)).replace(second=0, microsecond=0)
                at = q.replace(minute=(q.minute // 15) * 15) + (timedelta(minutes=15) if q.minute % 15 else timedelta(0))
            else:
                past = True  # "today at 5" at 9 pm: the caller asks rather than setting it in the past
        return When(at, has_date=day is not None, has_time=True, rest=_tidy(t), duration=duration, in_past=past)
    at = datetime.combine(day, time(9, 0))
    if from_weekday and day == now.date() and now.hour >= 12:
        at += timedelta(days=7)  # "pay rent on Friday" said Friday evening: next Friday
    return When(at, has_date=True, has_time=False, rest=_tidy(t), duration=duration)


def _tidy(text: str) -> str:
    t = re.sub(r"\s+", " ", text).strip(" ,.")
    t = re.sub(r"\b(?:on|at|by|for|in|this|next|the)\s*$", "", t, flags=re.I).strip(" ,.")
    t = re.sub(r"^(?:on|at|by|to)\s+", "", t, flags=re.I).strip(" ,.")
    return t


def say_when(at: datetime, now: Optional[datetime] = None, has_time: bool = True) -> str:
    """'today at 5:00 PM', 'tomorrow at 9:30 AM', 'Friday at 1:00 PM', 'Dec 25 at 3:00 PM'."""
    now = now or datetime.now()
    clock = at.strftime("%I:%M %p").lstrip("0") if has_time else ""
    d = at.date()
    if d == now.date():
        day = "today"
    elif d == now.date() + timedelta(days=1):
        day = "tomorrow"
    elif 0 < (d - now.date()).days < 7:
        day = at.strftime("%A")
    else:
        day = at.strftime("%b ") + str(at.day) + (f", {at.year}" if at.year != now.year else "")
    return f"{day} at {clock}" if clock else day
