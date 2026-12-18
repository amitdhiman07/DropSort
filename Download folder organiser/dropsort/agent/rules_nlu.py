"""Deterministic (no-LLM) natural-language understanding for the DropSort agent.

Handles fuzzy wake words ("drawp pause"), durations, time periods ("last week"),
file types ("screenshots", "PDFs"), destinations ("to Taxes") and maps the text
to one agent tool with arguments.
"""

from __future__ import annotations

import difflib
import re
from dataclasses import dataclass, field
from typing import Dict, Iterable, List, Optional, Sequence, Tuple


@dataclass
class AgentIntent:
    """Structured action parsed from typed text or a spoken command."""

    action: str  # see TOOL names in dropsort.agent.tools, plus activate | ignored | unknown | confirm | cancel
    arg_seconds: int = 0
    query: str = ""
    reply: str = ""
    args: Dict[str, object] = field(default_factory=dict)
    confidence: float = 1.0
    had_wake: bool = False
    source: str = "rules"  # rules | llm


# ----------------------------------------------------------------------------- wake word

_WAKE_EXACT = {
    "drop", "drops", "dropped", "dropping", "dropsort", "drob", "drawp", "drap", "drup",
    "drope", "droop",
}
_BARE_WAKE_PHRASES = {
    "drop", "drops", "drop folder", "drop a folder", "drop an folder", "hey drop", "dropsort",
    "hey dropsort", "hi drop", "ok drop", "okay drop",
}
_WAKE_LEADERS = {"hey", "hi", "ok", "okay", "yo", "please"}
# What speech engines often hear instead of "drop". Only trusted as the first word, and only when
# a real command follows (see parse), so "true story" or "drew a picture" never wake the agent.
_WAKE_SOUNDALIKES = {"true", "drew", "troop", "trope", "drub", "dr", "draw", "drug", "drum", "trap", "strap", "jobs", "drops", "dropbox"}


def leading_soundalike(norm: str) -> bool:
    toks = norm.split()
    i = 0
    while i < len(toks) and toks[i] in _WAKE_LEADERS:
        i += 1
    return i < len(toks) - 1 and toks[i] in _WAKE_SOUNDALIKES and not _is_wake_token(toks[i])


def has_leading_wake(text: str) -> bool:
    """True when the first words of ``text`` are the wake word (exact or fuzzy)."""
    return split_wake(normalize(text), anywhere=False)[0]


def normalize(text: str) -> str:
    """Lower-case, strip punctuation (keeping apostrophes out), collapse whitespace."""
    t = (text or "").lower().replace("’", "'")
    t = re.sub(r"'s\b", "", t)  # possessives / contractions: "last week's" -> "last week", "where's" -> "where"
    t = re.sub(r"[^\w\s/.]", " ", t)
    t = re.sub(r"(?<!\w)\.|\.(?!\w)", " ", t)  # keep dots only inside tokens like stripe.com
    return " ".join(t.split()).strip()


def _is_wake_token(tok: str) -> bool:
    if tok in _WAKE_EXACT:
        return True
    if len(tok) in (3, 4, 5) and tok.startswith("dr"):
        return difflib.SequenceMatcher(None, tok, "drop").ratio() >= 0.75
    return False


def split_wake(norm: str, anywhere: bool = True) -> Tuple[bool, str]:
    """Find a (fuzzy) wake word. Returns (had_wake, command_text_after_wake).

    Accepts the wake word at the start ("drop pause", "hey drawp pause") and, when
    ``anywhere`` is set (voice), later in the sentence ("okay please drop pause for 10 min"),
    returning the text after the *last* wake word.
    """
    toks = norm.split()
    if not toks:
        return False, ""
    wake_idx = -1
    if anywhere:
        for i, tok in enumerate(toks):
            if _is_wake_token(tok):
                wake_idx = i
    else:
        i = 0
        while i < len(toks) and toks[i] in _WAKE_LEADERS:
            i += 1
        if i < len(toks) and _is_wake_token(toks[i]):
            wake_idx = i
    if wake_idx < 0:
        return False, norm
    rest = toks[wake_idx + 1 :]
    # "drop folder" / "drop a folder" are just the wake phrase
    if rest[:1] == ["folder"]:
        rest = rest[1:]
    elif rest[:2] in (["a", "folder"], ["an", "folder"]):
        rest = rest[2:]
    return True, " ".join(rest).strip()


# ----------------------------------------------------------------------------- slots

_NUM_WORDS = {
    "a": 1, "an": 1, "one": 1, "two": 2, "three": 3, "four": 4, "five": 5, "six": 6, "seven": 7,
    "eight": 8, "nine": 9, "ten": 10, "fifteen": 15, "twenty": 20, "thirty": 30, "forty": 40,
    "forty five": 45, "sixty": 60, "ninety": 90,
}


def _num(tok: str) -> Optional[int]:
    if tok.isdigit():
        return int(tok)
    return _NUM_WORDS.get(tok)


def parse_duration_seconds(text: str) -> int:
    """'for 20 minutes' -> 1200, 'half an hour' -> 1800, 'an hour' -> 3600, 'till tomorrow' -> 8h."""
    t = normalize(text)
    if "half an hour" in t or "half hour" in t:
        return 1800
    if "quarter of an hour" in t or "quarter hour" in t:
        return 900
    m = re.search(r"\b(\d+|a|an|one|two|three|four|five|six|seven|eight|nine|ten|fifteen|twenty|thirty|forty|sixty|ninety)\s*(hour|hours|hr|hrs|h)\b", t)
    if m:
        n = _num(m.group(1)) or 1
        return max(60, n * 3600)
    m = re.search(r"\b(\d+|a|one|two|three|four|five|six|seven|eight|nine|ten|fifteen|twenty|thirty|forty|sixty|ninety)\s*(minute|minutes|min|mins|m)\b", t)
    if m:
        n = _num(m.group(1)) or 1
        return max(60, n * 60)
    if "tomorrow" in t:
        return 8 * 3600
    return 0


_PERIODS: Sequence[Tuple[str, float, str]] = (
    (r"\btoday\b|\bthis morning\b|\bthis afternoon\b|\btonight\b", 1, "today"),
    (r"\byesterday\b", 2, "since yesterday"),
    (r"\bthis week\b", 7, "this week"),
    (r"\b(last|past) week\b|\blast 7 days\b", 7, "in the last week"),
    (r"\bthis month\b", 30, "this month"),
    (r"\b(last|past) month\b|\blast 30 days\b", 30, "in the last month"),
    (r"\bthis year\b", 365, "this year"),
    (r"\b(last|past) year\b", 365, "in the last year"),
)


def parse_period_days(text: str) -> Tuple[float, str]:
    """Return (days, human label); 0 when no period was mentioned. 'today' is 1 day window."""
    t = normalize(text)
    m = re.search(r"\b(last|past)\s+(\d+|two|three|four|five|six|seven|ten|fourteen|thirty)\s+(day|days|week|weeks|hour|hours)\b", t)
    if m:
        n = _num(m.group(2)) or {"fourteen": 14}.get(m.group(2), 1)
        unit = m.group(3)
        if unit.startswith("week"):
            return float(n * 7), f"in the last {n} weeks"
        if unit.startswith("hour"):
            return n / 24.0, f"in the last {n} hours"
        return float(n), f"in the last {n} days"
    for pat, days, label in _PERIODS:
        if re.search(pat, t):
            return float(days), label
    return 0.0, ""


_MONTHS = {
    "january": 1, "jan": 1, "february": 2, "feb": 2, "march": 3, "april": 4, "apr": 4, "may": 5,
    "june": 6, "july": 7, "august": 8, "aug": 8, "september": 9, "sept": 9, "sep": 9, "october": 10,
    "oct": 10, "november": 11, "nov": 11, "december": 12, "dec": 12,
}


def parse_month_window(text: str, today: Optional[object] = None) -> Tuple[str, str, str]:
    """'from November' -> (start_iso, end_iso, 'from November'). Most recent past occurrence."""
    from datetime import date as _d

    t = normalize(text)
    today = today or _d.today()
    m = re.search(r"\b(?:in|from|for|during|of)?\s*(" + "|".join(sorted(_MONTHS, key=len, reverse=True)) + r")\b(?:\s+(\d{4}))?", t)
    if not m:
        if re.search(r"\blast month\b|\bprevious month\b", t):
            first_this = today.replace(day=1)
            prev_last = first_this.toordinal() - 1
            pm = _d.fromordinal(prev_last)
            return pm.replace(day=1).isoformat(), first_this.isoformat(), "last month"
        return "", "", ""
    month = _MONTHS[m.group(1)]
    # "may" is also a verb: only accept it with a preposition or year
    if m.group(1) == "may" and not re.search(r"\b(in|from|for|during|of)\s+may\b|\bmay\s+\d{4}", t):
        return "", "", ""
    year = int(m.group(2)) if m.group(2) else (today.year if month <= today.month else today.year - 1)
    start = _d(year, month, 1)
    end = _d(year + (month == 12), (month % 12) + 1, 1)
    name = start.strftime("%B")
    return start.isoformat(), end.isoformat(), f"from {name}"


def parse_older_than_days(text: str) -> int:
    """'older than 30 days' -> 30, 'older than 6 months' -> 180, 'over a year old' -> 365."""
    t = normalize(text)
    m = re.search(r"\b(?:older than|over|more than|at least)\s+(\d+|a|an|one|two|three|four|five|six|seven|eight|nine|ten|twelve|thirty)\s*(day|days|week|weeks|month|months|year|years)\b", t)
    if not m:
        return 0
    n = _num(m.group(1)) or {"twelve": 12}.get(m.group(1), 1)
    unit = m.group(2)
    mult = 1 if unit.startswith("day") else 7 if unit.startswith("week") else 30 if unit.startswith("month") else 365
    return n * mult


FILE_TYPES: Dict[str, Dict[str, object]] = {
    "pdf": {"words": ("pdf", "pdfs"), "exts": (".pdf",), "label": "PDFs"},
    "screenshot": {
        "words": ("screenshot", "screenshots", "screen shot", "screen shots", "screengrab", "screengrabs"),
        "exts": (".png", ".jpg", ".jpeg", ".heic"),
        "name_hint": ("screenshot", "screen shot", "screen_shot", "screenshot_", "capture"),
        "label": "screenshots",
    },
    "image": {
        "words": ("image", "images", "photo", "photos", "picture", "pictures", "pics", "pic", "jpg", "jpgs", "png", "pngs"),
        "exts": (".png", ".jpg", ".jpeg", ".gif", ".heic", ".webp", ".bmp", ".tiff", ".svg"),
        "label": "images",
    },
    "video": {"words": ("video", "videos", "movie", "movies", "clip", "clips"), "exts": (".mp4", ".mov", ".mkv", ".avi", ".webm", ".m4v"), "label": "videos"},
    "audio": {"words": ("audio", "music", "song", "songs", "mp3", "mp3s", "voice memo", "voice memos"), "exts": (".mp3", ".wav", ".m4a", ".aac", ".flac", ".ogg"), "label": "audio files"},
    "archive": {"words": ("zip", "zips", "zip file", "zip files", "archive", "archives", "compressed"), "exts": (".zip", ".rar", ".7z", ".tar", ".gz", ".tgz", ".bz2"), "label": "archives"},
    "installer": {"words": ("installer", "installers", "dmg", "dmgs", "setup files", "exe", "exes", "pkg"), "exts": (".dmg", ".pkg", ".exe", ".msi", ".appimage", ".deb"), "label": "installers"},
    "spreadsheet": {"words": ("spreadsheet", "spreadsheets", "excel", "excel files", "sheets", "csv", "csvs"), "exts": (".xlsx", ".xls", ".csv", ".numbers", ".ods"), "label": "spreadsheets"},
    "document": {"words": ("document", "documents", "docs", "doc", "word files", "word documents"), "exts": (".doc", ".docx", ".pages", ".odt", ".rtf", ".txt", ".md"), "label": "documents"},
    "presentation": {"words": ("presentation", "presentations", "slides", "decks", "powerpoint", "keynote"), "exts": (".ppt", ".pptx", ".key", ".odp"), "label": "presentations"},
}


def parse_file_type(text: str) -> str:
    t = f" {normalize(text)} "
    # Longest words first so "screenshots" beats "shots"
    best = ""
    best_len = 0
    for key, spec in FILE_TYPES.items():
        for w in spec["words"]:  # type: ignore[union-attr]
            if f" {w} " in t and len(w) > best_len:
                best, best_len = key, len(w)
    return best


def file_type_label(ftype: str, count: int = 2) -> str:
    """'PDFs' / 'screenshots'; singular when count == 1 ('PDF', 'screenshot', 'audio file')."""
    label = str(FILE_TYPES.get(ftype, {}).get("label", "files"))
    if count != 1:
        return label
    if label.endswith("ies"):
        return label[:-3] + "y"
    return label[:-1] if label.endswith("s") else label


_STOP_QUERY_WORDS = {
    "the", "a", "an", "my", "me", "for", "file", "files", "that", "which", "i", "downloaded", "download",
    "got", "saved", "received", "from", "of", "some", "all", "any", "please", "can", "you", "is", "was",
    "were", "it", "where", "s", "did", "put", "this", "those", "these", "last", "latest", "recent", "newest",
    "most", "recently", "one", "ones",
}


def strip_slot_words(text: str) -> str:
    """Remove period/file-type/filler words so what remains is the free-text query."""
    t = normalize(text)
    t = re.sub(r"\b(?:older than|over|more than|at least)\s+\w+\s*(?:day|days|week|weeks|month|months|year|years)(?:\s+old)?\b", " ", t)
    t = re.sub(r"\b(?:in|from|for|during|of)?\s*(?:" + "|".join(k for k in _MONTHS if k != "may") + r")\b(?:\s+\d{4})?", " ", t)
    t = re.sub(r"\b(last|past)\s+\w+\s+(day|days|week|weeks|hour|hours)\b", " ", t)
    for pat, _d, _l in _PERIODS:
        t = re.sub(pat, " ", t)
    words = [w for w in t.split() if w not in _STOP_QUERY_WORDS]
    return " ".join(words).strip()


def match_destination(raw: str, known: Iterable[str]) -> Tuple[str, Optional[str], bool]:
    """Map spoken destination text onto a known category (optionally 'Cat/Sub').

    Returns (category, subcategory, matched_existing). Unknown names become a new
    top-level folder in Title Case.
    """
    clean = normalize(raw)
    clean = re.sub(r"^(the|my|a|an)\s+", "", clean)
    clean = re.sub(r"\s+(folder|directory|category)$", "", clean).strip()
    if not clean:
        return "", None, False
    known_list = [k for k in known if k]
    lowered = {k.lower(): k for k in known_list}
    if clean in lowered:
        return _split_cat(lowered[clean]) + (True,)
    # match the last path segment ("invoices" -> "PDFs/Invoices & Receipts")
    for k in known_list:
        segs = [normalize(s) for s in k.split("/")]
        if clean == segs[-1] or clean in [normalize(x) for x in k.replace("&", " ").split()]:
            return _split_cat(k) + (True,)
    close = difflib.get_close_matches(clean, list(lowered.keys()), n=1, cutoff=0.78)
    if close:
        return _split_cat(lowered[close[0]]) + (True,)
    for k in known_list:
        if clean and clean in normalize(k):
            return _split_cat(k) + (True,)
    title = " ".join(w.capitalize() if not w.isupper() else w for w in clean.split("/")[0].split())
    sub = None
    if "/" in clean:
        sub = " ".join(w.capitalize() for w in clean.split("/", 1)[1].split())
    return title, sub, False


def _split_cat(spec: str) -> Tuple[str, Optional[str]]:
    if "/" in spec:
        a, b = spec.split("/", 1)
        return a.strip(), b.strip() or None
    return spec.strip(), None


# ----------------------------------------------------------------------------- intents

ACTIVATE_REPLY = "Listening."

_YES = {"yes", "yeah", "yep", "yup", "sure", "do it", "go ahead", "confirm", "ok", "okay", "please do", "yes please", "correct", "affirmative", "go for it"}
_NO = {"no", "nope", "nah", "cancel", "stop", "never mind", "nevermind", "don't", "dont", "forget it", "no thanks", "abort"}


def _starts(cmd: str, words: Iterable[str]) -> Optional[str]:
    for w in sorted(words, key=len, reverse=True):
        if cmd == w or cmd.startswith(w + " "):
            return w
    return None


def _filter_args(text: str) -> Dict[str, object]:
    """Shared slots for 'which files': period, month, age, type and leftover keywords."""
    days, label = parse_period_days(text)
    start, end, mlabel = parse_month_window(text)
    if start:
        days, label = 0.0, mlabel
    ftype = parse_file_type(text)
    q = strip_slot_words(text)
    for fw in FILE_TYPES.get(ftype, {}).get("words", ()):  # type: ignore[union-attr]
        q = re.sub(rf"\b{re.escape(str(fw))}\b", " ", q)
    q = re.sub(r"\b(old|older|than|everything|stuff|things)\b", " ", q)
    return {
        "days": days, "period_label": label, "start": start, "end": end,
        "file_type": ftype, "query": " ".join(q.split()), "older_than_days": parse_older_than_days(text),
    }


# Speech recognizers often hear "pending" as one of these
_PENDING_SOUNDALIKES = r"(?:pending|ending|spending|bending|depending|tending|penning|pinning|pending s|pen ding|pendin|pendings)"
_PENDING_WORDS = rf"(?:{_PENDING_SOUNDALIKES}|waiting|queued|unsorted|not sorted|left to sort|left|to sort|to be sorted|need sorting|needs sorting|need to be sorted|in the queue|in queue|outstanding)"


def _is_pending_question(cmd: str) -> bool:
    asks = r"^(?:how many|how much|count|number of|any|are there any|is there any|anything|what s|what is|what are|what|whats|tell me|do i have any|do we have any|got any)\b"
    if not re.match(asks, cmd):
        return False
    if re.search(rf"\b{_PENDING_WORDS}\b", cmd):
        # "how many files did you sort" is activity, not pending: require a pending word other than plain "sort"
        return bool(re.search(rf"\b(?:{_PENDING_SOUNDALIKES}|waiting|queued|unsorted|not sorted|left|to sort|to be sorted|need sorting|needs sorting|need to be sorted|queue|outstanding)\b", cmd))
    return False


_COUNT_FILLER = re.compile(
    r"\b(?:do we have|do i have|have we got|have i got|have we|have i|are there|is there|there are|there is|"
    r"do you have|have you got|does drop(?:sort)? have|in drop(?:sort)?|in total|altogether|overall|all together|"
    r"so far|right now|currently|at the moment|stored|kept|saved|in here|in there|on here|we|us|our|ours|you|"
    r"are|is|do|does|have|has|got|total|exactly|roughly|about|all|of|the|my|there)\b"
)


def _count_args(rest: str, categories: Sequence[str]) -> Dict[str, object]:
    """Slots for a counting question: filters plus an optional folder ('in Invoices', 'in Downloads')."""
    text = re.sub(r"\b(?:in total|in drop(?:sort)?|in here|in there)\b", " ", rest)
    place, category, sub = "", "", None
    pm = re.search(r"\b(?:in|inside|under|within)\s+(?:the\s+|my\s+|our\s+)?([a-z0-9& ]+?)(?:\s+(?:folder|directory|category))?\s*$", text)
    if pm:
        cand = pm.group(1).strip()
        is_time = parse_period_days("in " + cand)[0] or parse_month_window("in " + cand)[0] or re.search(r"\b(day|days|week|weeks|month|months|year|years)\b", cand)
        if cand and not is_time:
            cat, sb, existing = match_destination(cand, categories)
            if existing:
                category, sub = cat, sb
            else:
                place = cand
            text = text[: pm.start()]
    fa = _filter_args(_COUNT_FILLER.sub(" ", text))
    fa.update(category=category, subcategory=sub, place=place)
    return fa


_REF_WORDS = r"(?:it|that|this|them|those|these|the file|that file|this file)"

APP_NAMES = {
    "preview": "Preview", "acrobat": "Adobe Acrobat", "adobe": "Adobe Acrobat", "adobe reader": "Adobe Acrobat Reader",
    "word": "Microsoft Word", "excel": "Microsoft Excel", "powerpoint": "Microsoft PowerPoint", "numbers": "Numbers",
    "pages": "Pages", "keynote": "Keynote", "photoshop": "Adobe Photoshop", "photos": "Photos", "quicktime": "QuickTime Player",
    "vlc": "VLC", "chrome": "Google Chrome", "safari": "Safari", "firefox": "Firefox", "vs code": "Visual Studio Code",
    "vscode": "Visual Studio Code", "code": "Visual Studio Code", "textedit": "TextEdit", "notes": "Notes", "finder": "Finder",
}


def _split_move(cmd: str) -> Tuple[str, str]:
    """'move last week's pdfs to taxes' -> ('last weeks pdfs', 'taxes')."""
    m = re.search(r"^(?:\w+)\s+(.*?)\s+(?:to|into|in|under|inside)\s+(?:the\s+|my\s+)?(.+)$", cmd)
    if not m:
        return cmd, ""
    return m.group(1).strip(), m.group(2).strip()


def parse(
    raw_text: str,
    require_wake_word: bool = False,
    categories: Sequence[str] = (),
    aliases: Optional[Dict[str, str]] = None,
) -> AgentIntent:
    """Parse a typed or spoken command into an AgentIntent (no LLM)."""
    norm = normalize(raw_text)
    if not norm:
        return AgentIntent("ignored" if require_wake_word else "unknown", confidence=0.0)

    if norm in _BARE_WAKE_PHRASES:
        return AgentIntent("activate", reply=ACTIVATE_REPLY, had_wake=True)

    had_wake, cmd = split_wake(norm, anywhere=require_wake_word)
    soundalike = False
    if require_wake_word and not had_wake and leading_soundalike(norm):
        toks = norm.split()
        i = 0
        while toks[i] in _WAKE_LEADERS:
            i += 1
        had_wake, cmd, soundalike = True, " ".join(toks[i + 1 :]), True
    if require_wake_word and not had_wake:
        return AgentIntent("ignored", confidence=0.0)
    if had_wake and not cmd:
        return AgentIntent("activate", reply=ACTIVATE_REPLY, had_wake=True)

    # typed form keeps punctuation: 'when I say "lights out", pause'
    raw_l = (raw_text or "").lower().replace("’", "'")
    tm = re.search(r"when i say\s+[\"“']?(.+?)[\"”']?\s*(?:,|:|-|\bthen\b)\s*(.+)$", raw_l)
    if tm and not re.search(r"\b(i mean|that means|it means)\b", raw_l):
        return AgentIntent("teach_alias", args={"phrase": normalize(tm.group(1)), "command": normalize(tm.group(2))}, had_wake=had_wake)

    alias_cmd = (aliases or {}).get(cmd)
    intent = _parse_command(normalize(alias_cmd) if alias_cmd else cmd, categories)
    intent.had_wake = had_wake
    if soundalike and intent.action in ("unknown", "small_talk", "confirm", "cancel"):
        return AgentIntent("ignored", confidence=0.0)  # "true story": not a misheard "drop"
    if intent.action == "unknown":
        if require_wake_word and not split_wake(norm, anywhere=False)[0]:
            # "I dropped my coffee": a wake-like word mid-sentence with no command after it
            return AgentIntent("ignored", confidence=0.0)
        intent.query = raw_text.strip()
    return intent


_POLITE_PREFIX = re.compile(
    r"^(?:(?:hey|hi|ok|okay|so|um|uh|well|please|kindly|quick question)\s+)+"
    r"|^(?:can|could|would|will) you (?:please |kindly )?(?:tell me |show me |let me know |check |find out )?"
    r"|^(?:do you know|i want to know|i d like to know|i would like to know|i wonder|i need to know|any idea|tell me|let me know|show me)\s+(?=(?:where|how|what|which|if|whether|who|in which|in what)\b)"
    r"|^(?:i need|i want|help me|i m looking for|i am looking for)\s+(?:to\s+)?(?=(?:find|locate|see|know|open)\b)"
)
_POLITE_SUFFIX = re.compile(
    r"\s+(?:please|thanks|thank you|for me|right now|real quick)$"
    r"|\s+(?:in )?(?:which|what) folder(?: is it(?: in)?| it is(?: in)?| are they(?: in)?| they are(?: in)?)?$"
    r"|\s+(?:which|what) folder (?:is it|are they) in$"
)


_UI_TARGETS = (
    r"(?:dropsort|drop sort|the app|app|window|the window|dashboard|preview|settings|history|results|the results|"
    r"it|that|this|them|those|up|the agent|agent|main window|everything|all|stats|analytics|help)"
)
_ORDINAL_WORDS = {
    "first": 0, "1st": 0, "second": 1, "2nd": 1, "third": 2, "3rd": 2, "fourth": 3, "4th": 3, "fifth": 4, "5th": 4,
    "one": 0, "two": 1, "three": 2, "four": 3, "five": 4, "last": -1, "previous": -1,
}
_ORDINALS = "first|1st|second|2nd|third|3rd|fourth|4th|fifth|5th|last"


def _ordinal_index(cmd: str) -> Optional[int]:
    m = re.search(r"\b(?:number|no|result|file)\s+(\d+)\b", cmd)
    if m:
        return max(0, int(m.group(1)) - 1)
    for w in cmd.split():
        if w in _ORDINAL_WORDS and w not in ("one",):
            return _ORDINAL_WORDS[w]
    m = re.search(r"\b(?:number|no|result|file)\s+(one|two|three|four|five)\b", cmd)
    return _ORDINAL_WORDS[m.group(1)] if m else None


def _small_talk_kind(cmd: str) -> str:
    if re.match(r"^(?:hi|hello|hey|hiya|yo|good (?:morning|afternoon|evening)|morning|evening)(?: there| drop| dropsort)?$", cmd):
        return "greeting"
    if re.match(r"^(?:how are you|how are you doing|how s it going|how is it going|how are things going|you good|how do you do|what s up with you)$", cmd):
        return "how_are_you"
    if re.match(r"^(?:who are you|what are you|what is your name|what s your name|who made you|what is dropsort|what s dropsort|introduce yourself)$", cmd):
        return "who"
    if re.match(r"^(?:are you there|you there|are you listening|can you hear me|do you hear me|hello are you there)$", cmd):
        return "presence"
    if re.match(r"^(?:what time is it|what(?: s| is)? the time|time please|tell me the time|current time)$", cmd):
        return "time"
    if re.match(r"^(?:what(?: s| is)? the date|what day is it|what(?: s| is)? today(?: s)? date|today(?: s)? date|what(?: s| is)? today)$", cmd):
        return "date"
    if re.match(r"^(?:good job|nice|great|awesome|perfect|well done|cool|nice work|good work|you re great|love it)$", cmd):
        return "praise"
    return ""


def tidy_request(cmd: str) -> str:
    """Drop politeness and question framing: 'can you tell me where is the car image in which folder' -> 'where is the car image'."""
    prev = None
    out = cmd.strip()
    while prev != out:
        prev = out
        out = _POLITE_PREFIX.sub("", out).strip()
        out = _POLITE_SUFFIX.sub("", out).strip()
    out = re.sub(r"^(?:if|whether)\s+(?=(?:i|we)\s+(?:have|got)\b)", "do ", out)  # "if i have any..." -> "do i have any..."
    out = re.sub(r"^do (?:i|we) (?:have|got)\s+(?=how many\b)", "", out)
    return out or cmd


_FOLDER_WORD = r"\b(?:folders?|directories|directory|sub ?folders?)\b"
_FOLDER_RE = re.compile(_FOLDER_WORD)
_FOLDER_STOP = r"(?:how|many|much|folders?|subfolders?|directories|directory|do|does|i|we|you|have|has|are|is|there|what|which|got|exist|altogether|total|in|inside|right|now)"


def _folder_place(cmd: str) -> str:
    m = re.search(
        rf"\b(?:in|inside|under|within|of)\s+(?:the\s+|my\s+|our\s+)?((?:(?!{_FOLDER_STOP}\b)[a-z0-9&]+\s*){{1,4}})",
        cmd,
    )
    if not m:
        return ""
    place = re.sub(r"\s+(?:folder|directory)$", "", m.group(1).strip())
    if re.fullmatch(r"(?:each|every|all|total|here|there|it|them)", place):
        return ""
    return place


def _folder_intent(cmd: str) -> Optional[AgentIntent]:
    """Questions about the folders themselves (counts, sizes, contents)."""
    if re.search(r"\b(?:each|every|per) folder\b|\bfolder by folder\b", cmd):
        return AgentIntent("folder_info", args={"kind": "list", "place": _folder_place(re.sub(r"\b(?:each|every|per) folder\b", " ", cmd))})
    if re.search(r"\b(?:which|what) folder\b.*\b(?:most|biggest|largest|heaviest|fullest|space|size)\b|\b(?:biggest|largest|heaviest|fullest) folders?\b", cmd):
        kind = "rank_size" if re.search(r"\b(?:biggest|largest|heaviest|space|size)\b", cmd) and not re.search(r"\bmost files\b", cmd) else "rank_files"
        return AgentIntent("folder_info", args={"kind": kind, "place": _folder_place(cmd)})
    m = re.match(r"^(?:what s|what is|whats|what|show|list)\s+(?:in|inside)\s+(?:the\s+|my\s+)?(.+?)\s+(?:folder|directory)$", cmd) or re.match(
        r"^(?:what s|what is|whats|what|show me|list|open up)\s+(?:in|inside)\s+(?:the\s+|my\s+)?(downloads|desktop|documents)$", cmd
    )
    if m:
        return AgentIntent("folder_info", args={"kind": "contents", "place": m.group(1).strip()})
    if not re.search(_FOLDER_WORD, cmd):
        return None
    if re.match(r"^(?:move|put|send|file|sort|organi[sz]e|trash|delete|remove|rename|zip|collect|bundle|always|open|reveal)\b", cmd):
        return None
    if re.search(r"\b(?:how many|count|number of|total number of)\b", cmd):
        return AgentIntent("folder_info", args={"kind": "count", "place": _folder_place(cmd)})
    if re.match(r"^(?:what|which|list|show|give me|name|tell me)\b|\b(?:do i have|do we have|are there)\b", cmd):
        return AgentIntent("folder_info", args={"kind": "list", "place": _folder_place(cmd)})
    return None


def clean_query(query: str, file_type: str = "") -> str:
    """'the car image' -> 'car' (drops filler and the words that name the file type)."""
    q = strip_slot_words(query or "")
    ftype = file_type or parse_file_type(query or "")
    for fw in FILE_TYPES.get(ftype, {}).get("words", ()):  # type: ignore[union-attr]
        q = re.sub(rf"\b{re.escape(str(fw))}\b", " ", q)
    return " ".join(q.split())


def _search_intent(text: str) -> Optional[AgentIntent]:
    days, label = parse_period_days(text)
    ftype = parse_file_type(text)
    q = strip_slot_words(text)
    if ftype:
        for fw in FILE_TYPES[ftype]["words"]:  # type: ignore[union-attr]
            q = re.sub(rf"\b{re.escape(str(fw))}\b", " ", q)
    q = " ".join(q.split())
    if q or ftype or days:
        return AgentIntent(
            "search",
            query=q or text.strip(),
            args={"query": q, "days": days, "period_label": label, "file_type": ftype},
            reply="",
        )
    return None


def _parse_command(cmd: str, categories: Sequence[str]) -> AgentIntent:
    cmd = tidy_request(cmd)
    # --- confirmations (meaningful only when the agent is awaiting one)
    if cmd in _YES:
        return AgentIntent("confirm")
    if cmd in _NO:
        return AgentIntent("cancel")

    # --- help
    if _starts(cmd, ("help", "what can you do", "what can i say", "commands", "how do i use you")):
        return AgentIntent("help")

    # --- "where is X / which folder has X": locate a file
    m = re.match(
        r"^(?:(?:in )?(?:which|what) folder (?:has|have|contains|holds|is|are|did you put|did you move|has got)(?: the| my)?\s+(.+?)(?:\s+in)?"
        r"|what folder is (.+?) in|where (?:is|are|s|did you put|did you move|can i find|do i find|would i find|d i find) (.+?)(?: kept| stored| saved| located| now)?)$",
        cmd,
    )
    if m:
        text = next(g for g in m.groups() if g)
        if not re.search(r"\b(?:most|biggest|largest|heaviest|fullest)\b", text):
            found = _search_intent(text)
            if found is not None:
                return found

    # "show me the car image" / "pull up the lease" (but not "show me the dashboard / results / it")
    m = re.match(r"^(?:show me|pull up|bring up)\s+(?:the\s+|my\s+|a\s+)?(.+)$", cmd)
    if m and not re.fullmatch(
        r"(?:dropsort|drop sort|the app|app|window|dashboard|preview|results|the results|all|everything|it|that|this|them|those|more|"
        r"help|examples|settings|history|status|duplicates|pending|pending files|review|stats|analytics)", m.group(1).strip()
    ) and not _FOLDER_RE.search(m.group(1)):
        found = _search_intent(m.group(1))
        if found is not None:
            return found

    # --- questions about folders themselves
    fi = _folder_intent(cmd)
    if fi is not None:
        return fi

    # "open the Invoices folder" (not "open the folder", which means the last file's folder)
    m = re.match(r"^(?:open|show|reveal|go to)\s+(?:the\s+|my\s+)?(.+?)\s+(?:folder|directory)(?:\s+in (?:finder|explorer))?$", cmd)
    if m and not re.fullmatch(r"(?:its|it s|that|this|the|containing|parent|enclosing|same|file s|files)", m.group(1).strip()):
        return AgentIntent("open_folder", args={"place": m.group(1).strip()})

    # --- teach a phrase (spoken form, no comma): "when I say lights out I mean pause"
    m = re.match(r"^when i say\s+(.+?)\s+(?:i mean|that means|it means|means|you should|do)\s+(.+)$", cmd)
    if m:
        return AgentIntent("teach_alias", args={"phrase": m.group(1).strip(), "command": m.group(2).strip()})

    # --- open with a specific app: "open it in preview", "open the latest invoice with acrobat"
    m = re.match(r"^open\s+(.+?)\s+(?:in|with|using)\s+(.+)$", cmd)
    if m and (m.group(2).strip() in APP_NAMES or re.search(r"\b(app|application)\b", m.group(2))):
        target = m.group(1)
        fa = _filter_args(re.sub(rf"\b{_REF_WORDS}\b", " ", target))
        app_key = re.sub(r"\s*(app|application)$", "", m.group(2).strip())
        return AgentIntent("open_with", args={"app": APP_NAMES.get(app_key, app_key.title()), "query": fa["query"], "file_type": fa["file_type"]})

    # --- share / email a file
    m = re.match(r"^(?:share|email|e mail|mail|attach)\s+(.+?)(?:\s+(?:by|via|over|in|on)\s+(?:email|mail|e mail))?$", cmd) or re.match(
        r"^send\s+(.+?)\s+(?:by|via|over)\s+(?:email|mail|e mail)$", cmd
    )
    if m:
        target = re.sub(r"\b(to\s+\w+)$", "", m.group(1))
        fa = _filter_args(re.sub(rf"\b{_REF_WORDS}\b", " ", target))
        return AgentIntent("share_file", args={"query": fa["query"], "file_type": fa["file_type"]})

    # --- rename: "rename it to acme contract", "rename the latest pdf as tax return 2026"
    m = re.match(r"^rename\s+(.+?)\s+(?:to|as|into)\s+(.+)$", cmd)
    if m:
        fa = _filter_args(re.sub(rf"\b{_REF_WORDS}\b", " ", m.group(1)))
        return AgentIntent("rename_file", args={"query": fa["query"], "file_type": fa["file_type"], "new_name": m.group(2).strip()})

    # --- watch for a download: "tell me when the bank statement arrives"
    m = re.match(
        r"^(?:tell me|let me know|notify me|alert me|ping me|remind me)\s+(?:when|once|as soon as|if)\s+(.+?)\s+(?:arrives?|downloads?|is downloaded|gets downloaded|comes in|shows up|lands|appears|is here)\b",
        cmd,
    )
    if m:
        fa = _filter_args(m.group(1))
        if fa["query"] or fa["file_type"]:
            return AgentIntent("watch_for", args={"query": fa["query"], "file_type": fa["file_type"]})

    # --- totals from file contents: "what's the total on last month's invoices"
    if re.search(r"\b(total|sum|add up|how much)\b", cmd) and re.search(r"\b(invoice|invoices|receipt|receipts|bill|bills|spent|spend|paid|pay|owe|expenses?|statements?)\b", cmd):
        fa = _filter_args(re.sub(r"\b(what|whats|is|the|total|sum|add|up|how|much|on|did|i|spend|spent|pay|paid|owe|do|across|of|all|my)\b", " ", cmd))
        if not fa["query"] or fa["query"] in ("invoice", "invoices", "receipt", "receipts", "bill", "bills", "expense", "expenses"):
            fa["query"] = ""
            fa["keywords"] = ["invoice", "receipt", "bill", "statement"]
        return AgentIntent("ask_total", args=fa)

    # --- summarize a file
    m = re.match(r"^(?:summari[sz]e|sum up|tldr|tl dr|give me a summary of|give me the gist of|what does|what is in|whats in)\s+(.+?)(?:\s+say)?$", cmd)
    if m:
        fa = _filter_args(re.sub(rf"\b{_REF_WORDS}\b", " ", m.group(1)))
        return AgentIntent("summarize", args={"query": fa["query"], "file_type": fa["file_type"], "days": fa["days"], "start": fa["start"], "end": fa["end"]})

    # --- content search: "which pdf mentions policy 4471"
    m = re.match(r"^(?:which|what|any)\s+(?:files?|pdfs?|documents?|docs?|invoices?)\s+(?:mention|mentions|contain|contains|say|says|talk about|talks about|have|has|include|includes)\s+(.+)$", cmd)
    if m:
        q = m.group(1).strip()
        return AgentIntent("search", query=q, args={"query": q, "days": 0, "period_label": "", "file_type": parse_file_type(cmd)}, reply="")

    # --- disk space
    if re.search(r"\bhow much (space|storage|room)\b|\bfree (up )?(some )?(space|storage)\b|\b(disk|storage) (space|report|usage)\b|\bwhat s taking (up )?space\b|\bbiggest files\b", cmd):
        return AgentIntent("space_report")

    # --- trash duplicates: "clear out duplicates, keep the newest"
    if re.match(r"^(?:trash|delete|remove|clear out|clean out|clean up|get rid of|bin)\s+(?:the\s+|all\s+|my\s+)?(?:duplicates?|dupes?|duplicate files)", cmd):
        return AgentIntent("trash_duplicates")

    # --- trash files: "trash installers older than 30 days"
    m = re.match(r"^(?:trash|delete|remove|clear out|clean out|get rid of|bin|throw away|throw out)\s+(.+)$", cmd)
    if m and not re.search(r"\brule\b", cmd):
        fa = _filter_args(m.group(1))
        if fa["file_type"] or fa["query"] or fa["older_than_days"]:
            return AgentIntent("trash_files", args=fa)

    # --- bundle: "collect all november invoices into a zip on my desktop"
    m = re.match(r"^(?:collect|gather|bundle|zip up|zip|pack|compile|put together|round up)\s+(.+?)(?:\s+(?:into|in|to|as)\s+(.+))?$", cmd)
    if m:
        what, dest = m.group(1), (m.group(2) or "")
        what = re.sub(r"\b(them|those|these|it|that|this|up|all|everything)\b", " ", what)
        make_zip = bool(re.search(r"\bzip|archive|compress", cmd))
        name = re.sub(r"\b(a|an|the|one|single|my|zip|zip file|archive|folder|on|desktop|the desktop|file|called|named|titled)\b", " ", normalize(dest))
        name = " ".join(w.capitalize() for w in name.split())
        fa = _filter_args(what)
        return AgentIntent("bundle_files", args={**fa, "zip": make_zip, "name": name})

    # --- rules: "always put stripe invoices in finance", "from now on move zoom recordings to meetings"
    m = re.match(r"^(?:always|from now on|in future|in the future|whenever)\s+(?:put|move|send|file|sort)?\s*(.+?)\s+(?:to|into|in|under)\s+(.+)$", cmd)
    if m:
        keyword = strip_slot_words(m.group(1))
        cat, sub, existing = match_destination(m.group(2), categories)
        if keyword and cat:
            dest = f"{cat}/{sub}" if sub else cat
            return AgentIntent(
                "create_rule",
                args={"keyword": keyword, "category": cat, "subcategory": sub, "existing": existing},
                reply="",
            )

    # --- AI organize must come before organize
    if _starts(cmd, ("ai organize", "ai organise", "ai sort", "smart sort", "deep tidy", "ai clean", "deep clean", "smart organize")):
        return AgentIntent("ai_organize", reply="Starting deep clean.")

    # --- recap / activity questions
    # "How many pending files?", "what's waiting", "files that need sorting" (and common mishearings of "pending")
    if re.match(r"^(?:review|show|open|see|list|view)\s+(?:me\s+)?(?:the\s+|my\s+|all\s+)?(?:pending|waiting|unsorted|queued)(?:\s+files?)?$", cmd):
        return AgentIntent("show_pending")
    if _is_pending_question(cmd) and not re.search(r"\breview\b", cmd):
        return AgentIntent("pending_files")

    if re.search(r"\b(what|which|how many)\b.*\b(sort|sorted|organi[sz]ed|moved|clean|cleaned|did you do|done)\b", cmd) or _starts(
        cmd, ("recap", "summary", "summarize", "report", "how was my day", "how was today", "daily recap", "weekly recap", "how was my week", "week in review", "activity", "what happened", "what new", "whats new")
    ):
        days, label = parse_period_days(cmd)
        if re.search(r"\bweek", cmd) and not days:
            days, label = 7, "this week"
        if cmd.startswith("how many") and not days and not parse_month_window(cmd)[0]:
            # "how many files have you sorted" with no period means all time
            return AgentIntent("count_files", args=_count_args(re.sub(r"\b(sort|sorted|organi[sz]ed|moved|done|for me|so far)\b", " ", cmd[8:]), categories))
        return AgentIntent("recent_activity", args={"days": days or 1, "label": label or "today"})

    # --- review queue
    if re.search(r"\b(need|needs|waiting|awaiting|pending)\b.*\breview\b|\breview queue\b|\banything to review\b|\bneeds attention\b", cmd):
        return AgentIntent("pending_review")

    # --- duplicates
    if re.search(r"\bduplicates?\b|\bdupes?\b|\bsame files?\b", cmd):
        return AgentIntent("duplicates")

    # --- pause / snooze
    # Spoken replies: cut off, mute, unmute (before "pause", which also starts with "stop")
    if re.match(r"^(?:stop talking|stop speaking|stop reading|shush|hush|sh+|ok stop|okay stop|enough|that s enough|cut it out)$", cmd):
        return AgentIntent("stop_speaking")
    if re.match(
        r"^(?:unmute|un mute|talk to me|speak to me|you can talk|you can speak|talk again|speak again|voice on|sound on)\b", cmd
    ) or re.search(r"\b(?:turn on|switch on|enable|start)\s+(?:the\s+|your\s+)?(?:voice|spoken|audio|talking)\s*(?:replies|reply|responses|answers)?\b", cmd):
        return AgentIntent("unmute_replies")
    if (
        re.match(r"^(?:mute|be quiet|quiet|keep quiet|stay quiet|silence|silent|silent mode|go silent|no talking|no more talking|text only|voice off|sound off)\b", cmd)
        and not re.search(r"\b(mic|microphone|listening)\b", cmd)
    ) or re.search(r"\b(?:turn off|switch off|disable|stop)\s+(?:the\s+|your\s+)?(?:voice|spoken|audio|talking)\s*(?:replies|reply|responses|answers)?\b", cmd) or re.search(
        r"\b(?:don t|dont|do not|stop)\s+(?:talk|talking|speak|speaking|answer out loud|reply out loud|read out)\b", cmd
    ):
        return AgentIntent("mute_replies")

    # Counting questions: "how many files do we have", "count my screenshots", "how many PDFs in Invoices"
    count_m = re.match(
        r"^(?:how many|count(?: up)?|number of|the number of|total number of|what s the number of|what is the number of|"
        r"how much (?:stuff|things|files|data)|tell me how many)\b\s*(.*)$",
        cmd,
    )
    if count_m:
        rest = count_m.group(1)
        if re.search(r"\b(pending|waiting|left|queued|unsorted|to sort|to be sorted|in the queue)\b", rest):
            return AgentIntent("pending_files")
        return AgentIntent("count_files", args=_count_args(rest, categories))

    w = _starts(cmd, ("pause", "stop", "snooze", "hold", "wait", "take a break", "hold on", "stop sorting", "stop watching"))
    if w:
        secs = parse_duration_seconds(cmd)
        if secs > 0:
            mins = max(1, secs // 60)
            nice = f"{mins // 60} h" if mins % 60 == 0 and mins >= 60 else f"{mins} min"
            return AgentIntent("pause", arg_seconds=secs, reply=f"Auto-sort paused for {nice}.")
        return AgentIntent("pause", reply="Auto-sort paused.")

    if _starts(cmd, ("resume", "start", "unpause", "continue", "wake up", "watch", "go", "keep going", "start sorting", "start watching")):
        return AgentIntent("resume", reply="Auto-sort resumed.")

    # --- undo
    if _starts(cmd, ("undo", "revert", "restore last", "take that back", "put it back", "put them back", "undo that", "reverse")):
        return AgentIntent("undo", reply="Undid the last action.")

    # --- moves: "move last week's pdfs to taxes" / "put those in work"
    w = _starts(cmd, ("move", "put", "send", "file", "shift", "relocate"))
    if w:
        what, dest = _split_move(cmd)
        if dest:
            cat, sub, existing = match_destination(dest, categories)
            days, label = parse_period_days(what)
            ftype = parse_file_type(what)
            query = strip_slot_words(what)
            for fw in FILE_TYPES.get(ftype, {}).get("words", ()):  # type: ignore[union-attr]
                query = re.sub(rf"\b{re.escape(str(fw))}\b", " ", query)
            query = " ".join(query.split())
            refers_last = bool(re.search(r"\b(those|these|them|that|it|this)\b", what))
            if query in ("those", "these", "them", "that", "it", "this"):
                query = ""
            return AgentIntent(
                "move_files",
                args={
                    "days": days,
                    "period_label": label,
                    "file_type": ftype,
                    "query": query,
                    "category": cat,
                    "subcategory": sub,
                    "existing": existing,
                    "use_last_result": refers_last and not (days or ftype or query),
                },
            )

    # --- organize now
    if _starts(cmd, ("organize", "organise", "sort", "clean", "clean up", "tidy", "tidy up", "run", "sort now", "sort my downloads", "sort everything")):
        return AgentIntent("organize")

    # --- open the last file / the found file
    # "open the second one", "number 3", "the last one" (picks from the previous answer)
    om = re.match(rf"^(?:(open|show|reveal|play)\s+)?(?:the\s+)?(?:{_ORDINALS})(?:\s+(?:one|file|result|match))?(?:\s+in (?:finder|explorer))?$", cmd) or re.match(
        r"^(?:(open|show|reveal|play)\s+)?(?:number|no|result|file)\s+(\d+|one|two|three|four|five)$", cmd
    )
    if om:
        idx = _ordinal_index(cmd)
        if idx is not None:
            reveal = bool(re.search(r"\b(?:show|reveal|finder|explorer)\b", cmd))
            return AgentIntent("open_last", args={"query": "", "file_type": "", "reveal": reveal, "index": idx})

    if re.match(r"^(open|show|reveal)\s+(it|that|this|them|the file|the first one|first one|the folder|in finder|in explorer)\b", cmd) or re.match(
        r"^(open|show|reveal|play)\s+(the\s+|my\s+)?(last|latest|newest|recent|most recent|new)\b", cmd
    ):
        rest = re.sub(r"^(open|show|reveal|play)\s+", "", cmd)
        reveal = bool(re.search(r"\b(folder|finder|explorer|reveal|where)\b", cmd)) or cmd.startswith("reveal")
        rest = re.sub(r"\b(?:i just downloaded|i downloaded|just downloaded|i just got|i got|i saved|that came in|that arrived|just|new|recently)\b", " ", rest)
        q = strip_slot_words(re.sub(r"\b(it|that|this|them|the file|first|folder|in finder|in explorer|show|one)\b", " ", rest))
        ftype = parse_file_type(rest)
        for fw in FILE_TYPES.get(ftype, {}).get("words", ()):  # type: ignore[union-attr]
            q = re.sub(rf"\b{re.escape(str(fw))}\b", " ", q)
        return AgentIntent("open_last", args={"query": " ".join(q.split()), "file_type": ftype, "reveal": reveal})

    # --- show all results
    if re.match(r"^(show|see|list)\s+(?:me\s+)?(all|everything|them all|all of them|results|the results|more)\b", cmd):
        return AgentIntent("show_results")

    # --- open window
    # "open the car image", "open the Stripe invoice", "play the interview recording"
    m = re.match(r"^(?:open|play|launch|view|read|watch|start|bring up)\s+(?:up\s+)?(?:the\s+|my\s+|a\s+|that\s+|this\s+)?(.+)$", cmd)
    if m and not re.fullmatch(_UI_TARGETS, m.group(1).strip()):
        found = _search_intent(m.group(1))
        if found is not None:
            return AgentIntent("open_file", query=found.query, args=dict(found.args))

    if _starts(cmd, ("open", "show", "dashboard", "window", "preview", "open app", "open dropsort", "show dropsort")):
        return AgentIntent("open_window", reply="Opened DropSort.")

    # --- status
    if _starts(cmd, ("status", "how many", "pending", "info", "check", "are you running", "are you on", "what up", "whats up", "how are things")):
        return AgentIntent("status")

    # --- hide
    if _starts(cmd, ("sleep", "collapse", "hide", "close agent", "minimize", "go away", "bye", "goodbye", "that all", "thats all", "thanks", "thank you")):
        return AgentIntent("hide_agent")

    # --- find / search
    m = re.match(r"^(?:find|search(?: for)?|locate|look for|where is|where|where are|where did you put|get me|do i have|show me|pull up|i need)\s+(.+)$", cmd)
    if m:
        found = _search_intent(m.group(1))
        if found is not None:
            return found

    kind = _small_talk_kind(cmd)
    if kind:
        return AgentIntent("small_talk", args={"kind": kind})

    return AgentIntent("unknown", reply=UNKNOWN_REPLY, confidence=0.0)


UNKNOWN_REPLY = "Not a command I recognize. Try: find the Stripe invoice, or pause for 30 minutes."

HELP_TEXT = (
    "Examples\n"
    "Find the Stripe invoice from last week\n"
    "How many PDFs do we have?\n"
    "What's the total on November's invoices?\n"
    "Collect this month's receipts into a zip\n"
    "Move today's screenshots to Archive\n"
    "How much space can I free?\n"
    "Pause for 30 minutes\n"
    "Mute (turns off spoken replies)"
)
