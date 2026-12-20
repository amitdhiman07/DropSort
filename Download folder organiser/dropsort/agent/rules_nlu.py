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
    # the agent's name, and how speech engines tend to spell it ("Sunday" is left out: too common)
    "sunny", "sonny", "sunnie", "sunni", "suny",
}
_BARE_WAKE_PHRASES = {
    "drop", "drops", "drop folder", "drop a folder", "drop an folder", "hey drop", "dropsort",
    "hey dropsort", "hi drop", "ok drop", "okay drop",
    "sunny", "hey sunny", "hi sunny", "ok sunny", "okay sunny", "hello sunny", "sonny", "hey sonny",
}
_WAKE_LEADERS = {"hey", "hi", "ok", "okay", "yo", "please", "hello"}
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
    t = re.sub(r"(?<=\d):(?=\d{2}\b)", "\x00", t)  # keep clock times: "5:30" stays "5:30"
    t = re.sub(r"[^\w\s/.\x00]", " ", t)
    t = t.replace("\x00", ":")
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
    "most", "recently", "one", "ones", "about", "with", "showing", "shows", "containing", "contains",
    "regarding", "featuring", "having", "has", "there", "letter", "letters", "document", "documents",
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


_YES_RE = re.compile(
    r"^(?:yes|yeah|yea|yep|yup|ya|yah|sure|ok|okay|alright|all right|absolutely|definitely|of course|certainly|correct|"
    r"confirm|confirmed|affirmative|go ahead|go for it|go on|do it|do that|please do|let s do it|let s go|sounds good|"
    r"sounds great|that right|that s right|right|fine|perfect|great|proceed|yes sir|sure thing|why not|"
    r"(?:create|make|sort|move|rename|save|replace|run|send) it)"  # never "delete it": that's a command, not a yes
    r"(?:\s+(?:yes|yeah|sure|ok|okay|please|thanks|thank you|go ahead|do it|then|now|absolutely|of course|sunny|drop))*$"
)
_NO_RE = re.compile(
    r"^(?:no|nope|nah|no way|not now|not yet|not really|don t|dont|do not|don t do it|do not do it|cancel|cancel it|cancel that|"
    r"stop|stop it|wait|hold on|hang on|never ?mind|forget it|no thanks|no thank you|abort|skip|skip it|leave it|negative|"
    r"not this time|maybe later|later)"
    r"(?:\s+(?:no|please|thanks|thank you|then|now|for now|sunny|drop|cancel|stop|don t|wait|not really|not now|thanks though))*$"
)


def yes_no(text: str) -> str:
    """'yeah sure, go ahead' -> 'yes'; 'not now thanks' -> 'no'; anything else -> ''."""
    t = normalize(text)
    t = re.sub(r"^(?:(?:hey|ok|okay|hi)\s+)?(?:sunny|sonny|drop|dropsort)\s+", "", t).strip()
    t = re.sub(r"\s+(?:sunny|drop)$", "", t).strip()
    if not t:
        return ""
    if _NO_RE.match(t):
        return "no"
    if _YES_RE.match(t):
        return "yes"
    return ""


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
    intent = _parse_command(normalize(alias_cmd) if alias_cmd else cmd, categories, raw=raw_text or "")
    intent.had_wake = had_wake
    for key in ("find", "replace", "new_name", "value", "name", "purpose", "item", "instruction", "to", "about", "title", "body", "label", "query"):
        if isinstance(intent.args.get(key), str) and intent.args[key]:
            intent.args[key] = restore_case(raw_text, intent.args[key])
    if soundalike and intent.action in ("unknown", "small_talk", "confirm", "cancel"):
        return AgentIntent("ignored", confidence=0.0)  # "true story": not a misheard "drop"
    if intent.action == "unknown":
        if require_wake_word and not split_wake(norm, anywhere=False)[0]:
            # "I dropped my coffee": a wake-like word mid-sentence with no command after it
            return AgentIntent("ignored", confidence=0.0)
        intent.query = raw_text.strip()
    return intent


_POLITE_PREFIX = re.compile(
    r"^(?:(?:hey|hi|ok|okay|so|um|uh|well|please|kindly|quick question|just)\s+)+"
    r"|^(?:can|could|would|will)\s+you\s+(?:please\s+|kindly\s+|just\s+)?"
    r"(?:(?:tell me|let me know|check|find out)\s+|show me\s+(?=(?:where|how|what|which|if|whether|who|in which|in what)\b))?"
    r"|^(?:i want|i need|i would like|i d like)\s+you\s+to\s+"
    r"|^go ahead and\s+"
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


_CHAT_FILLER = re.compile(
    r"\b(?:today|tonight|this morning|this afternoon|this evening|right now|now|there|again|lately|"
    r"buddy|mate|my friend|friend|dude|bro|man|drop|dropsort|please|so much|very much|a lot|then|anyway|by the way|btw)\b"
)
_GREETING = re.compile(r"^(?:hi|hello|hey|hiya|yo|howdy|greetings|good (?:morning|afternoon|evening|day)|morning|evening)\b\s*")

# Words that mean the request is about files or DropSort's work, not a chat with it
FILE_WORDS = re.compile(
    r"\b(?:files?|folders?|pdfs?|images?|photos?|pictures?|pics?|screenshots?|documents?|docs?|invoices?|receipts?|"
    r"downloads?|downloaded|spreadsheets?|sheets?|excel|csv|xlsx?|videos?|songs?|music|audio|zips?|archives?|installers?|"
    r"sort|sorted|sorting|organi[sz]e|find|open|move|rename|delete|trash|search|show|count|how many|duplicates?|space|"
    r"pause|resume|undo|backup|zip|total|summari[sz]e|recent|pending|rows?|columns?)\b"
)


_SCREEN_REQUEST = re.compile(
    r"\b(?:scroll|scrolling|page down|page up|click|point at|hover|highlight|type|press enter|press return|"
    r"unlike|like this|dislike|next tab|previous tab|read this page|select all|copy that|"
    r"zoom in|zoom out|full screen|pause the video|play the video|mute the video|drag |"
    r"on my screen|on the screen|what do you see|look at (?:my |the )?screen)\b"
)


def is_conversational(text: str) -> bool:
    """Talking *to* DropSort ("how are you", "what are you up to") with nothing about files in it."""
    t = normalize(text)
    if _SCREEN_REQUEST.search(t):
        return False
    return bool(re.search(r"\b(?:you|your|yours|yourself|u|ur)\b", t)) and not FILE_WORDS.search(t)


_SMALL_TALK = (
    ("how_are_you", r"how are you(?: doing| feeling| holding up| keeping)?|how r u|how are u|how(?: s| is) it going|"
                    r"how(?: s| is) your day(?: going| been)?|how was your day|how(?: s| is| has) everything(?: been)?|how(?: s| is) life|"
                    r"you good|you ok(?:ay)?|are you (?:ok(?:ay)?|alright|all right|good|well|fine|doing (?:ok(?:ay)?|well|good))|how have you been|how you doing"),
    ("doing", r"what are you (?:doing|up to|working on)|what(?: s| is)? up|whats up|sup|what(?: s| is) going on|what(?: s| is) new with you"),
    ("who", r"who are you|what are you|what(?: s| is) your name|who made you|who built you|what is dropsort|what s dropsort|introduce yourself|tell me about yourself"),
    ("presence", r"are you (?:there|listening|awake|on)|you there|can you hear me|do you hear me|are you still there"),
    ("praise", r"(?:good|great|nice|awesome|perfect|excellent) (?:job|work)|well done|nice|great|awesome|perfect|cool|amazing|"
               r"you(?: re| are) (?:great|awesome|amazing|the best|brilliant|smart|helpful|a star)|you rock|love you|love it|good (?:boy|girl|bot)"),
    ("meet", r"nice to meet you|pleased to meet you|good to meet you"),
    ("sorry", r"sorry|my bad|my mistake|never ?mind|forget it|ignore that"),
    ("time", r"what time is it|what(?: s| is)? the time|time please|tell me the time|current time"),
    ("date", r"what(?: s| is)? the date|what day is it|what(?: s| is)? today(?: s)? date|today(?: s)? date|what(?: s| is)? today"),
)


def _small_talk_kind(cmd: str) -> str:
    """'how are you today', 'hey good morning, how are you', 'what are you up to' -> a small-talk kind."""
    raw = cmd
    for pat_kind in ("time", "date"):  # "today" matters here, so check before dropping fillers
        pat = dict(_SMALL_TALK)[pat_kind]
        if re.fullmatch(pat, raw):
            return pat_kind
    c = " ".join(_CHAT_FILLER.sub(" ", raw).split())
    greeted = bool(_GREETING.match(c))
    rest = _GREETING.sub("", c).strip() if greeted else c
    if not rest:
        return "greeting" if greeted else ""
    for kind, pat in _SMALL_TALK:
        if re.fullmatch(pat, rest):
            return kind
    return "greeting" if greeted and not FILE_WORDS.search(rest) and len(rest.split()) <= 2 else ""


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


_SHEET_HINT = re.compile(r"\b(?:spreadsheet|sheet|excel|workbook|csv|xlsx|xls|tsv|table)\b|\.(?:csv|xlsx|xls|tsv)\b")
_PRONOUN_FILE = r"(?:it|that|this|them|the file|that file|this file|the sheet|that sheet|this sheet|the spreadsheet|that spreadsheet|this spreadsheet|the table)"


def _file_ref(text: str) -> str:
    """'the budget.xlsx spreadsheet' -> 'budget'; 'it' / 'the sheet' -> '' (the last file)."""
    t = (text or "").strip()
    if re.fullmatch(_PRONOUN_FILE, t):
        return ""
    t = re.sub(r"\.(?:csv|xlsx|tsv|xls|txt|md|pdf|json|html)\b", " ", t)
    t = re.sub(r"\b(?:the|my|our|this|that|spreadsheet|sheet|excel|excel file|workbook|file|csv|csv file|xlsx|table|document|list)\b", " ", t)
    return " ".join(t.split())


def restore_case(raw: str, lowered: str) -> str:
    """The user's own capitalisation for a phrase the parser lower-cased ('acme corp' -> 'Acme Corp')."""
    words = lowered.split()
    if not words:
        return lowered
    pat = r"[\W_]*".join(re.escape(w) for w in words)
    found = [m.group(0) for m in re.finditer(rf"(?<![\w]){pat}(?![\w])", raw or "", flags=re.I)]
    if not found:
        return lowered
    # "the Monday standup called Standup": prefer the spelling the user capitalised
    return next((f for f in found if any(c.isupper() for c in f)), found[0])


_SHEET_WORD = r"(?:sheet|tab|worksheet)"
_SHEET_NAME = r"(?!(?:by|where|to|as|from|of|in|on|with|and|the)\b)[a-z0-9]+(?:\s(?!(?:by|where|to|as|from|of|in|on|with|and)\b)[a-z0-9]+)?"


def extract_sheet(cmd: str) -> Tuple[str, str]:
    """Pull a sheet reference out of a command. Returns (sheet, command without it).

    sheet is a name / number / ordinal, "*" for all sheets, or "" when none was mentioned.
    'sort the Jan sheet of budget.xlsx by date' -> ('jan', 'sort budget.xlsx by date')."""
    patterns = (
        (r"(?P<lead>\b(?:across|in|on|for|from|of)\s+)?(?:all|every|each)(?:\s+of\s+the|\s+the)?\s+(?:sheets?|tabs?|worksheets?)\b(?P<tail>\s+(?:of|in|from)\b)?", "*"),
        (rf"(?P<lead>\b(?:in|on|from|of)\s+)?(?:the\s+)?(?P<s>first|second|third|fourth|fifth|last|1st|2nd|3rd|4th|5th)\s+{_SHEET_WORD}\b(?P<tail>\s+(?:of|in|from)\b)?", None),
        (rf"(?P<lead>\b(?:in|on|from|of)\s+)?(?:the\s+)?{_SHEET_WORD}\s+(?P<s>\d+|{_SHEET_NAME})\b(?P<tail>\s+(?:of|in|from)\b)?", None),
        (rf"(?P<lead>\b(?:in|on|from)\s+)?(?:the\s+)?(?P<s>{_SHEET_NAME})\s+{_SHEET_WORD}\b(?P<tail>\s+(?:of|in|from)\b)", None),
        (rf"(?P<lead>\b(?:in|on|from)\s+)the\s+(?P<s>{_SHEET_NAME})\s+{_SHEET_WORD}\b(?P<tail>)", "needs_file"),
    )
    for pat, mode in patterns:
        m = re.search(pat, cmd)
        if not m:
            continue
        if mode == "needs_file" and not re.search(r"\.(?:xlsx|xls|csv)\b", cmd[: m.start()] + cmd[m.end():]):
            continue
        sheet = "*" if mode == "*" else m.group("s").strip()
        keep = (m.group("lead") or "") if (m.group("lead") and m.group("tail")) else ""
        if keep.strip() in ("across", "for", "of"):
            keep = "in "  # 'total of amount across all sheets in X' -> 'total of amount in X'
        elif mode == "*" and m.group("tail") and not keep:
            keep = m.group("tail").strip() + " "
        rest = (cmd[: m.start()] + " " + keep + " " + cmd[m.end():]).strip()
        return sheet, " ".join(rest.split())
    return "", cmd


def _sheet_intent(cmd: str) -> Optional[AgentIntent]:
    """Spreadsheet reads and edits (CSV / Excel). Checked early so 'remove duplicate rows from X'
    isn't 'trash duplicate files' and 'total of Amount in X' isn't an invoice total."""
    f = r"(?P<file>.+?)"
    m = re.match(rf"^(?:what|which|list|show(?: me)?|tell me|name)\s+(?:the\s+|all\s+)?(?:sheets|tabs|worksheets)\s+(?:are\s+)?(?:in|of|does|do|inside)\s+{f}(?:\s+have)?$", cmd) or re.match(
        rf"^how many\s+(?:sheets|tabs|worksheets)\s+(?:are\s+)?(?:in|does|do)\s+{f}(?:\s+have)?$", cmd
    )
    if m:
        return AgentIntent("sheet_info", args={"query": _file_ref(m.group("file")), "kind": "sheets"})
    sheet, stripped = extract_sheet(cmd)
    out = None
    if sheet:
        out = _sheet_core(stripped)
        if out is not None:
            out.args["sheet"] = sheet
    if out is None:
        out = _sheet_core(cmd)
    if out is not None:
        em = re.search(r"\.(csv|xlsx|xls|tsv|txt|md|json|html)\b", cmd)
        if em:
            out.args["ext"] = "." + em.group(1)  # "ledger.xls" means the .xls, not a newer ledger.xlsx
    return out


def _sheet_core(cmd: str) -> Optional[AgentIntent]:
    f = r"(?P<file>.+?)"
    # sort
    m = re.match(rf"^(?:sort|order|arrange|reorder)\s+{f}\s+by\s+(?P<col>.+?)(?P<dir>\s+(?:descending|desc|newest first|latest first|largest first|highest first|biggest first|most first|z to a|high to low|in reverse|reversed|reverse order))?(?:\s+(?:ascending|asc|oldest first|smallest first|lowest first|a to z|low to high))?$", cmd)
    if m and (_SHEET_HINT.search(m.group("file")) or re.fullmatch(_PRONOUN_FILE, m.group("file"))):
        return AgentIntent("sheet_sort", args={"query": _file_ref(m.group("file")), "column": m.group("col").strip(), "descending": bool(m.group("dir"))})
    # duplicates (rows)
    m = re.match(rf"^(?:remove|delete|drop|get rid of|clean up|clear|strip)\s+(?:the\s+|all\s+|any\s+)?(?:duplicates?|duplicated|repeated|repeating|double)\s*(?P<rows>rows|entries|lines|records|ones|values)?\s+(?:from|in)\s+{f}(?:\s+(?:by|based on|using)\s+(?P<col>.+))?$", cmd) or re.match(
        rf"^(?:dedupe|de dupe|deduplicate)\s+{f}(?:\s+(?:by|based on|using)\s+(?P<col>.+))?$", cmd
    )
    if m and ("rows" not in m.groupdict() or m.group("rows") or _SHEET_HINT.search(m.group("file")) or re.fullmatch(_PRONOUN_FILE, m.group("file"))):
        return AgentIntent("sheet_dedupe", args={"query": _file_ref(m.group("file")), "column": (m.group("col") or "").strip()})
    # delete a column
    m = re.match(rf"^(?:delete|remove|drop|get rid of)\s+(?:the\s+)?(?:column\s+(?P<c1>.+?)|(?P<c2>.+?)\s+column)\s+(?:from|in)\s+{f}$", cmd)
    if m:
        return AgentIntent("sheet_delete_column", args={"query": _file_ref(m.group("file")), "column": (m.group("c1") or m.group("c2")).strip()})
    # rename a column
    m = re.match(rf"^(?:rename|change)\s+(?:the\s+)?(?:column\s+(?P<c1>.+?)|(?P<c2>.+?)\s+column|(?P<c3>.+?)\s+header)\s+(?:to|as|into)\s+(?P<new>.+?)(?:\s+in\s+{f})?$", cmd)
    if m:
        return AgentIntent("sheet_rename_column", args={
            "query": _file_ref(m.group("file") or ""), "column": (m.group("c1") or m.group("c2") or m.group("c3")).strip(), "new_name": m.group("new").strip(),
        })
    # filter rows into a new file
    m = re.match(rf"^(?:show|find|get|filter|list|pull|extract|copy|save|keep)\s+(?:me\s+)?(?:the\s+|all\s+|only\s+)?(?:rows|entries|records|lines)\s+(?:in|from|of)\s+{f}\s+(?:where|with|that have|having|whose)\s+(?P<cond>.+)$", cmd) or re.match(
        rf"^filter\s+{f}\s+(?:where|by|for|to)\s+(?P<cond>.+)$", cmd
    )
    if m:
        cm = re.match(
            r"^(?:the\s+)?(?P<col>.+?)\s+(?P<op>is greater than or equal to|is at least|is less than or equal to|is at most|is greater than|is more than|is over|is above|"
            r"greater than|more than|over|above|after|is after|is less than|is under|is below|less than|under|below|before|is before|contains|includes|has|"
            r"is equal to|equals|is not|is|=|>=|<=|>|<)\s+(?P<val>.+)$",
            m.group("cond"),
        )
        if cm:
            op_word = cm.group("op")
            op = (">=" if "least" in op_word or op_word == ">=" or "or equal" in op_word and "greater" in op_word else
                  "<=" if "most" in op_word or op_word == "<=" or "or equal" in op_word else
                  ">" if re.search(r"greater|more|over|above|after|>", op_word) else
                  "<" if re.search(r"less|under|below|before|<", op_word) else
                  "contains" if re.search(r"contain|include|has", op_word) else "=")
            return AgentIntent("sheet_filter", args={"query": _file_ref(m.group("file")), "column": cm.group("col").strip(), "op": op, "value": cm.group("val").strip()})
    # convert
    m = re.match(rf"^(?:convert|export|save|turn|change)\s+{f}\s+(?:to|as|into)\s+(?:an?\s+)?(?P<fmt>csv|excel|xlsx|spreadsheet)(?:\s+file)?$", cmd)
    if m:
        return AgentIntent("sheet_convert", args={"query": _file_ref(m.group("file")), "format": "csv" if m.group("fmt") == "csv" else "xlsx"})
    # two-column math (read-only): "revenue minus cost in budget", "subtract cost from revenue in it"
    m = re.match(
        rf"^(?:what(?:'?s| is|s)?\s+(?:the\s+)?|tell me\s+(?:the\s+)?|show me\s+(?:the\s+)?|calculate\s+(?:the\s+)?|compute\s+(?:the\s+)?)?"
        rf"(?:subtract|take)\s+(?P<right>.+?)\s+from\s+(?P<left>.+?)\s+(?:in|of|from|on|for)\s+{f}$",
        cmd,
    )
    if m and (_SHEET_HINT.search(m.group("file")) or re.fullmatch(_PRONOUN_FILE, m.group("file"))):
        return AgentIntent(
            "sheet_calc",
            args={
                "query": _file_ref(m.group("file")),
                "op": "subtract",
                "left": m.group("left").strip(),
                "right": m.group("right").strip(),
            },
        )
    m = re.match(
        rf"^(?:what(?:'?s| is|s)?\s+(?:the\s+)?|tell me\s+(?:the\s+)?|show me\s+(?:the\s+)?|calculate\s+(?:the\s+)?|compute\s+(?:the\s+)?)?"
        rf"(?P<left>.+?)\s+(?P<op>minus|plus|times|multiplied by|divided by)\s+(?P<right>.+?)\s+(?:in|of|from|on|for)\s+{f}$",
        cmd,
    )
    if m and (_SHEET_HINT.search(m.group("file")) or re.fullmatch(_PRONOUN_FILE, m.group("file"))):
        raw_op = m.group("op")
        op = (
            "subtract"
            if raw_op == "minus"
            else "add"
            if raw_op == "plus"
            else "multiply"
            if "times" in raw_op or "multipl" in raw_op
            else "divide"
        )
        return AgentIntent(
            "sheet_calc",
            args={
                "query": _file_ref(m.group("file")),
                "op": op,
                "left": m.group("left").strip(),
                "right": m.group("right").strip(),
                "expression": f"{m.group('left').strip()} {raw_op} {m.group('right').strip()}",
            },
        )
    m = re.match(
        rf"^(?:add|sum)\s+(?P<left>.+?)\s+(?:and|to|plus)\s+(?P<right>.+?)\s+(?:in|of|from|on|for)\s+{f}$",
        cmd,
    )
    if m and (_SHEET_HINT.search(m.group("file")) or re.fullmatch(_PRONOUN_FILE, m.group("file"))):
        return AgentIntent(
            "sheet_calc",
            args={"query": _file_ref(m.group("file")), "op": "add", "left": m.group("left").strip(), "right": m.group("right").strip()},
        )
    m = re.match(
        rf"^(?:multiply)\s+(?P<left>.+?)\s+(?:by|and|with)\s+(?P<right>.+?)\s+(?:in|of|from|on|for)\s+{f}$",
        cmd,
    )
    if m and (_SHEET_HINT.search(m.group("file")) or re.fullmatch(_PRONOUN_FILE, m.group("file"))):
        return AgentIntent(
            "sheet_calc",
            args={"query": _file_ref(m.group("file")), "op": "multiply", "left": m.group("left").strip(), "right": m.group("right").strip()},
        )
    m = re.match(
        rf"^(?:divide)\s+(?P<left>.+?)\s+by\s+(?P<right>.+?)\s+(?:in|of|from|on|for)\s+{f}$",
        cmd,
    )
    if m and (_SHEET_HINT.search(m.group("file")) or re.fullmatch(_PRONOUN_FILE, m.group("file"))):
        return AgentIntent(
            "sheet_calc",
            args={"query": _file_ref(m.group("file")), "op": "divide", "left": m.group("left").strip(), "right": m.group("right").strip()},
        )
    # remembered formula: "run profit on budget", "what's the profit in invoices.xlsx"
    m = re.match(
        rf"^(?:run|apply|use|calculate|compute)\s+(?:the\s+)?(?P<name>[\w][\w\s\-']{{0,40}}?)\s+"
        rf"(?:formula\s+)?(?:on|for|in|against)\s+{f}$",
        cmd,
    ) or re.match(
        rf"^(?:what(?:'?s| is|s)?\s+(?:the\s+)?|tell me\s+(?:the\s+)?|show me\s+(?:the\s+)?)"
        rf"(?P<name>[\w][\w\s\-']{{0,40}}?)\s+(?:in|of|for|on)\s+{f}$",
        cmd,
    )
    if m and (_SHEET_HINT.search(m.group("file")) or re.fullmatch(_PRONOUN_FILE, m.group("file"))):
        name = m.group("name").strip()
        # Don't steal single-column stats ("total of amount in X" already handled below with different shape)
        if name.lower() not in (
            "total", "sum", "average", "mean", "maximum", "max", "minimum", "min",
            "highest", "lowest", "largest", "smallest", "biggest", "columns", "rows",
        ):
            return AgentIntent(
                "sheet_calc",
                args={"query": _file_ref(m.group("file")), "formula_name": name},
            )
    # stats (read-only)
    m = re.match(
        rf"^(?:what s |what is |whats |tell me |show me |give me |calculate |find |get |count up |add up |sum up )?(?:the\s+)?(?P<op>total|sum|average|mean|maximum|max|minimum|min|highest|lowest|largest|smallest|biggest)?\b\s*"
        rf"(?:of\s+)?(?:the\s+|all\s+)?(?P<col>.+?)(?:\s+column)?\s+(?:in|of|from|on)\s+{f}$",
        cmd,
    )
    adds_up = bool(re.match(r"^(?:count up|add up|sum up)\b", cmd))
    if m and not m.group("op") and not adds_up:
        m = None  # without "total / average / …", only "count up / add up / sum up X in F" is a calculation
    if m and (_SHEET_HINT.search(m.group("file")) or re.fullmatch(_PRONOUN_FILE, m.group("file")) or (m.group("op") or "sum") not in ("total", "sum") or adds_up):
        op = {"total": "sum", "sum": "sum", "average": "average", "mean": "average", "maximum": "max", "max": "max", "highest": "max",
              "largest": "max", "biggest": "max", "minimum": "min", "min": "min", "lowest": "min", "smallest": "min"}[m.group("op") or "sum"]
        return AgentIntent("sheet_stats", args={"query": _file_ref(m.group("file")), "column": m.group("col").strip(), "op": op})
    # info (read-only)
    m = re.match(rf"^how many\s+(?:rows|lines|entries|records)\s+(?:are\s+)?(?:in|does|do)\s+{f}(?:\s+have)?$", cmd)
    if m:
        return AgentIntent("sheet_info", args={"query": _file_ref(m.group("file")), "kind": "rows"})
    m = re.match(rf"^(?:what|which|list|show(?: me)?|tell me)\s+(?:the\s+)?(?:columns|headers|fields)\s+(?:are\s+)?(?:in|of|does|do)\s+{f}(?:\s+have)?$", cmd)
    if m:
        return AgentIntent("sheet_info", args={"query": _file_ref(m.group("file")), "kind": "columns"})
    # find & replace
    m = re.match(rf"^(?:replace|swap)\s+(?P<a>.+?)\s+(?:with|by|for)\s+(?P<b>.+?)\s+in\s+{f}$", cmd) or re.match(
        rf"^change\s+(?:every\s+|all\s+)?(?P<a>.+?)\s+to\s+(?P<b>.+?)\s+in\s+{f}$", cmd
    )
    if m:
        return AgentIntent("edit_replace", args={"query": _file_ref(m.group("file")), "find": m.group("a").strip().strip("“”\"'"), "replace": m.group("b").strip().strip("“”\"'")})
    return None


_TRASH_PLACE = r"(?:the\s+|my\s+)?(?:trash|trash can|bin|recycle bin|recycling bin|garbage|rubbish|dustbin)"
_TRASH_VERB = r"(?:delete|trash|remove|bin|get rid of|throw away|throw out|toss|discard|erase|scrap|dump|chuck)"


def _trash_target(what: str) -> Optional[Dict[str, object]]:
    w = re.sub(r"\s+(?:please|now|for me|right now)$", "", what.strip())
    w = re.sub(r"^(?:the|my)\s+(?=(?:file|files|doc|document)\b)", "", w)
    if re.search(r"\b(?:columns?|rows?|lines?|entries|records|cells?|duplicates?|duplicated|repeated|dupes?|rules?|shortcuts?)\b", w):
        return None  # spreadsheet edits, duplicate clean-up and rules have their own commands
    if re.fullmatch(r"(?:it|that|this|that file|this file|file|the file|that one|this one|that document|this document|the document)", w):
        return {"refers_last": True}
    if re.fullmatch(r"(?:them|those|these|all of them|these files|those files|them all|all those|all these)", w):
        return {"refers_last": True, "plural": True}
    if re.fullmatch(rf"(?:the\s+)?(?:{_ORDINALS})(?:\s+(?:one|file|result|match))?|(?:number|no)\s+\d+", w):
        idx = _ordinal_index(w)
        if idx is not None:
            return {"index": idx}
    if re.fullmatch(r"(?:the\s+|that\s+|my\s+)?(?:new\s+|latest\s+)?(?:doc|document|file|checklist|list|notes|letter|agenda|plan|budget|report|one|thing)?\s*"
                    r"(?:that\s+|which\s+)?(?:you|u|sunny)\s+(?:just\s+)?(?:made|created|wrote|generated)|what\s+you\s+(?:just\s+)?(?:made|created)", w):
        return {"made": True}
    fa = _filter_args(w)
    if not (fa.get("query") or fa.get("file_type") or fa.get("days") or fa.get("start") or fa.get("older_than_days")):
        return None
    return fa


def _trash_intent(cmd: str) -> Optional[AgentIntent]:
    if re.match(rf"^(?:empty|clear|clean out|clean)\s+{_TRASH_PLACE}$", cmd):
        return AgentIntent("trash_refuse", args={"kind": "empty_trash"})
    if re.match(rf"^(?:restore|recover|undelete|bring back|get back)\s+.+?\s+from\s+{_TRASH_PLACE}$", cmd) or re.match(
        r"^(?:undelete|recover)\s+(?:it|that|them|the file|my file)$", cmd
    ):
        return AgentIntent("trash_refuse", args={"kind": "restore"})
    permanent = bool(re.search(r"\b(?:permanently|forever|for good|completely|for ever)\b", cmd)) or bool(re.match(r"^(?:shred|wipe)\b", cmd))
    c = re.sub(r"\s*\b(?:permanently|forever|for good|completely|for ever)\b\s*", " ", cmd).strip()
    c = re.sub(r"^(?:shred|wipe)\b", "delete", c)
    m = (re.match(rf"^(?:move|put|send|throw|drag|drop|toss|chuck)\s+(?P<what>.+?)\s+(?:to|in|into|in to)\s+{_TRASH_PLACE}$", c)
         or re.match(r"^(?:throw|toss|chuck)\s+(?P<what>.+?)\s+(?:away|out)$", c)
         or re.match(rf"^{_TRASH_VERB}\s+(?P<what>.+)$", c))
    if not m:
        return None
    target = _trash_target(m.group("what"))
    if target is None:
        return None
    if permanent:
        target["permanent"] = True
    return AgentIntent("trash_files", args=target)


def _parse_command(cmd: str, categories: Sequence[str], raw: str = "") -> AgentIntent:
    cmd = tidy_request(cmd)
    # --- confirmations (meaningful only when the agent is awaiting one)
    if cmd in _YES or yes_no(cmd) == "yes":
        return AgentIntent("confirm")
    if cmd in _NO or (yes_no(cmd) == "no" and not re.match(r"^(?:wait|hold on|hang on)\b", cmd)):
        return AgentIntent("cancel")

    # "help me solve …" is a task, not the command list
    if cmd.startswith("help me"):
        from dropsort.agent.tools_think import parse_think

        helped = parse_think(cmd, raw=raw or "")
        if helped is not None:
            return helped

    # --- help
    if _starts(cmd, ("help", "what can you do", "what can i say", "commands", "how do i use you")):
        return AgentIntent("help")
    if _starts(cmd, (
        "are you improving", "are you learning", "are you getting better",
        "how are you improving", "learning status", "improvement status", "did you learn",
    )):
        return AgentIntent("improve_status")

    # --- look at the window in front, only when asked
    from dropsort.agent.screen_scroll import parse_scroll
    from dropsort.agent.screen_type import parse_key, parse_send_click, parse_type, parse_type_correction
    from dropsort.agent.tools_screen import (
        parse_click, parse_drag, parse_edit, parse_like, parse_look, parse_media, parse_nav, parse_point,
        parse_read, parse_reload, parse_save_page, parse_switch, parse_tab, parse_view,
    )

    corrected_type = parse_type_correction(raw or cmd, recent=False)
    if corrected_type is not None:
        return corrected_type

    from dropsort.agent.tools_build import parse_open_built

    opened_built = parse_open_built(cmd, raw=raw or "")
    if opened_built is not None:
        return opened_built
    from dropsort.agent.tools_ahead import parse_ahead

    ahead = parse_ahead(cmd, raw=raw or "")
    if ahead is not None:
        return ahead
    from dropsort.agent.tools_step import parse_step

    step = parse_step(cmd, raw=raw or "")
    if step is not None:
        return step
    from dropsort.agent.tools_extra import parse_extra

    extra = parse_extra(cmd, raw=raw or "")
    if extra is not None:
        return extra
    from dropsort.agent.tools_build import parse_build

    built = parse_build(cmd, raw=raw or "")
    if built is not None:
        return built
    from dropsort.agent.tools_think import parse_think

    # Research that asks for an answer should learn it, not only open a search page.
    researched = parse_think(cmd, raw=raw or "")
    if researched is not None and researched.args.get("kind") == "research":
        return researched
    from dropsort.agent.tools_later import parse_later

    later = parse_later(cmd, raw=raw or "")
    if later is not None:
        return later
    thought = parse_think(cmd, raw=raw or "")
    if thought is not None:
        return thought

    looked = parse_look(cmd)
    if looked is not None:
        return looked
    liked = parse_like(cmd)
    if liked is not None:
        return liked
    media = parse_media(cmd)
    if media is not None:
        return media
    read = parse_read(cmd)
    if read is not None:
        return read
    edited = parse_edit(cmd)
    if edited is not None:
        return edited
    viewed = parse_view(cmd)
    if viewed is not None:
        return viewed
    dragged = parse_drag(cmd)
    if dragged is not None:
        return dragged
    from dropsort.agent.tools_more import parse_more

    more = parse_more(cmd, raw=raw or "")
    if more is not None:
        return more
    from dropsort.agent.tools_next import parse_next

    nxt = parse_next(cmd, raw=raw or "")
    if nxt is not None:
        return nxt
    saved = parse_save_page(cmd)
    if saved is not None:
        return saved
    pointed = parse_point(cmd)
    if pointed is not None:
        return pointed
    keyed = parse_key(cmd)
    if keyed is not None:
        return keyed
    scrolled = parse_scroll(cmd)
    if scrolled is not None:
        return scrolled
    moved = parse_nav(cmd)
    if moved is not None:
        return moved
    reloaded = parse_reload(cmd)
    if reloaded is not None:
        return reloaded
    tabbed = parse_tab(cmd)
    if tabbed is not None:
        return tabbed
    switched = parse_switch(cmd)
    if switched is not None:
        return switched
    sent = parse_send_click(cmd)
    if sent is not None:
        return sent
    typed = parse_type(cmd, raw=raw or "")
    if typed is not None:
        return typed
    clicked = parse_click(cmd)
    if clicked is not None:
        return clicked

    # --- "i want to see UFC video on YouTube": names its website, so it isn't about files
    if re.search(r"\b(?:on|in|from|at)\b", cmd):
        from dropsort.agent.tools_browse import parse_site_search

        named = parse_site_search(cmd)
        if named is not None:
            return named

    # --- Phase 3 memory (before small talk so "forget it" stays cancel-ish via small_talk sorry)
    from dropsort.agent.tools_memory import parse_memory

    mem = parse_memory(cmd)
    if mem is not None:
        return mem

    # --- Phase 4 everyday assistant brief (before greeting small-talk so "good morning" is useful)
    from dropsort.agent.tools_assistant import parse_assistant

    brief = parse_assistant(cmd)
    if brief is not None:
        return brief

    # --- small talk ("how are you today", "what are you up to"): before any rule that could see file words
    kind = _small_talk_kind(cmd)
    if kind:
        return AgentIntent("small_talk", args={"kind": kind})

    # "open the document you just made", "open the new checklist", "where's the doc you created"
    made = re.match(
        r"^(?P<verb>open|show|reveal|where is|where s|where|find)\s+(?:me\s+)?(?:the\s+|that\s+|my\s+)?(?:new\s+|latest\s+|last\s+)?"
        r"(?:doc|document|file|checklist|list|notes|letter|agenda|plan|budget|report|one|thing)?\s*(?:that\s+|which\s+)?"
        r"(?:you|u|sunny)\s+(?:just\s+)?(?:made|created|wrote|did|generated|prepared)(?:\s+(?:for me|now|earlier|today))?$",
        cmd,
    ) or re.match(r"^(?P<verb>open|show|reveal|where is|where s|find)\s+(?:the\s+|my\s+)?(?:new|latest)\s+(?:doc|document|checklist|list|notes|letter|agenda|plan|budget|report)$", cmd) or re.match(
        r"^(?P<verb>open|show|reveal|where is|where s|find)\s+(?:me\s+)?(?:what|whatever|the thing)\s+(?:you|u|sunny)\s+(?:just\s+)?(?:made|created|wrote|did|generated)(?:\s+for me)?$", cmd
    )
    if not made:
        made = re.match(r"^(?P<verb>)(?:what|whatever|the thing|the doc|the document)\s+(?:you|u|sunny)\s+(?:just\s+)?(?:made|created|wrote|generated)(?:\s+for me)?$", cmd)
    if made:
        reveal = made.group("verb") in ("reveal", "where is", "where s", "where", "find")
        return AgentIntent("open_last", args={"query": "", "file_type": "", "reveal": reveal, "made": True})


    # --- everyday life: reminders, calendar, timers, quick notes
    from dropsort.agent.tools_life import parse_life

    life = parse_life(cmd)
    if life is not None:
        return life

    # --- results into a spreadsheet: "put them in a spreadsheet", "make a spreadsheet of those"
    m = re.match(r"^(?:put|list|save|export|turn|collect|add|write)\s+(?:them|those|these|the results|the files|it|all of them|that)\s+"
                 r"(?:in|into|to|as|onto)\s+(?:an?\s+|the\s+)?(?:spreadsheet|sheet|excel(?: file| sheet)?|table|xlsx|tracker)(?:\s+called\s+(?P<name>.+))?$", cmd) or re.match(
        r"^(?:make|create|build|generate|give me)\s+(?:me\s+)?(?:an?\s+)?(?:spreadsheet|sheet|excel(?: file| sheet)?|table|tracker)\s+(?:of|with|from|for|listing)\s+"
        r"(?:them|those|these|the results|the files|it|all of them|that)(?:\s+called\s+(?P<name>.+))?$", cmd)
    if m:
        return AgentIntent("create_document", args={"kind": "tracker", "from_results": True, "name": (m.group("name") or "").strip()})

    # --- email drafts: "draft an email to Priya with them attached" (Sunny never sends)
    from dropsort.agent.tools_mail import parse_email, parse_send_mail

    send_mail = parse_send_mail(cmd)
    if send_mail is not None:
        return send_mail
    em = parse_email(cmd)
    if em is not None:
        return em

    # --- documents: "create a checklist for my trip", "add sunscreen to it", "mark passport as done"
    from dropsort.agent.tools_docs import parse_create, parse_doc_edit

    de = parse_doc_edit(cmd)
    if de is not None:
        return de
    from dropsort.agent.tools_change import parse_change

    dch = parse_change(cmd, raw=raw)
    if dch is not None:
        return dch
    dc = parse_create(cmd)
    if dc is not None:
        return dc

    # --- maximize a window before spreadsheet stats, so "maximize" is not read as "max"
    from dropsort.agent.tools_launch import parse_maximize

    maximized = parse_maximize(cmd, raw=raw or "")
    if maximized is not None:
        return maximized

    # --- spreadsheet reads and edits, file find & replace (before deleting: "remove repeated rows from X")
    si = _sheet_intent(cmd)
    if si is not None:
        return si

    # --- deleting: always to the Trash, always confirmed
    ti = _trash_intent(cmd)
    if ti is not None:
        return ti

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

    if cmd.startswith("go to "):  # "go to youtube" / "go to downloads" is a place, not "go" (resume)
        from dropsort.agent.tools_browse import parse_browse as _browse
        from dropsort.agent.tools_launch import parse_launch as _launch

        going = _browse(cmd, raw=raw or "") or _launch(cmd, raw=raw or "")
        if going is not None:
            return going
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

    # --- YouTube / browser search (before plain "open Chrome" so "open chrome then youtube" is a plan)
    from dropsort.agent.tools_browse import parse_browse

    browsed = parse_browse(cmd, raw=raw or "")
    if browsed is not None:
        return browsed

    # --- close / quit apps on this Mac ("close chrome") before hide-agent / file search
    from dropsort.agent.tools_launch import parse_close, parse_launch

    closed = parse_close(cmd, raw=raw or "")
    if closed is not None:
        return closed

    from dropsort.agent.tools_launch import parse_minimize

    minimized = parse_minimize(cmd, raw=raw or "")
    if minimized is not None:
        return minimized

    # --- open apps / places / URLs on this Mac (before file search so "open Chrome" isn't a filename hunt)
    launched = parse_launch(cmd, raw=raw or "")
    if launched is not None:
        return launched

    # --- open a file by description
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
    if _starts(cmd, ("sleep", "collapse", "hide", "close agent", "go away", "bye", "goodbye", "that all", "thats all", "thanks", "thank you")):
        return AgentIntent("hide_agent")
    # Bare "minimize" still tucks Sunny away. "minimize this app" is handled above.
    if cmd in {"minimize", "minimise", "minimize sunny", "minimize agent", "minimize the agent"}:
        return AgentIntent("hide_agent")

    # --- find / search
    m = re.match(r"^(?:find|search(?: for)?|locate|look for|where is|where|where are|where did you put|get me|do i have|show me|pull up|i need)\s+(.+)$", cmd)
    if m:
        found = _search_intent(m.group(1))
        if found is not None:
            return found

    return AgentIntent("unknown", reply=UNKNOWN_REPLY, confidence=0.0)


UNKNOWN_REPLY = "Not a command I recognize. Try: find the Stripe invoice, or pause for 30 minutes."

HELP_TEXT = (
    "I'm Sunny — your local life & work assistant. Everything stays on this Mac.\n"
    "\n"
    "Day & life\n"
    "Good morning / Brief me\n"
    "Remind me to call the bank tomorrow at 5\n"
    "Remember that my accountant is Priya\n"
    "\n"
    "Open on this Mac\n"
    "What's on my screen\n"
    "Read this page\n"
    "Click Subscribe / Press the Search button\n"
    "Type hello / Type hello into Search / Press Return\n"
    "Scroll down / Scroll up / Page down\n"
    "Next tab / Previous tab / Zoom in / Full screen\n"
    "Select all / Copy that / Drag this to Search\n"
    "Pause the video / Play the video / Mute the video\n"
    "Paste that / Find hello on this page / Hide Chrome\n"
    "Take a screenshot / Volume up / Battery\n"
    "Bluetooth on / Dark mode / Sleep the Mac\n"
    "What have you learned\n"
    "Check my mail / Pause the music / Summarize this page\n"
    "Are you improving\n"
    "Open Chrome / Safari / Cursor / Slack / Calendar\n"
    "Close Chrome / Quit Safari / Force quit Cursor\n"
    "Minimize this app / Minimize Chrome\n"
    "Close Chrome and Slack (several apps)\n"
    "Open Chrome then YouTube (asks what to search, then confirm)\n"
    "Open Downloads / Desktop / Documents\n"
    "Open https://example.com\n"
    "\n"
    "Files & work\n"
    "Find the Stripe invoice from last week\n"
    "Open the Stripe invoice\n"
    "Edit the readme to add install steps\n"
    "Make the contract shorter\n"
    "In notes.txt, fix the typos\n"
    "Revenue minus cost in budget.xlsx\n"
    "Remember that profit is revenue minus cost\n"
    "Run profit on invoices.xlsx\n"
    "Explain this Python error\n"
    "Write a short project update\n"
    "Draft an email to Priya with them attached\n"
    "How much space can I free?\n"
    "\n"
    "Mute (turns off spoken replies)"
)
