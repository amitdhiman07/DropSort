"""The agent creates documents in a short conversation, then keeps editing them.

"drop, create a document" -> "What's it for?" -> "a checklist for my Goa trip"
-> "What should I call it? I'd suggest Goa Trip Checklist." -> "that's fine"
-> "Create Goa Trip Checklist.docx in Documents? 20 items in 4 sections …" -> "yes"

* Content comes from the local AI model (Ollama) for the user's purpose, or built-in templates.
* Formats: Word (.docx, written directly, no extra packages), Markdown, plain text, Excel (.xlsx).
* Guardrails: asks before creating, never overwrites, "undo" removes the file; edits keep a backup.
* Learning: items the user keeps adding come back next time; removed items stay out; the format
  and folder the user chose are remembered per kind of document.
"""

from __future__ import annotations

import json
import os
import re
import shutil
import time
import urllib.request
import zipfile
from datetime import date, datetime
from pathlib import Path
from typing import Any, Dict, Iterator, List, Optional, Sequence, Tuple
from xml.sax.saxutils import escape

from dropsort.agent.rules_nlu import AgentIntent, normalize, restore_case
from dropsort.agent.tools import ToolResult, _reveal_label

# ============================================================================ kinds
KINDS: Dict[str, Dict[str, Any]] = {
    "checklist": {"words": ("checklist", "check list", "checklists"), "label": "Checklist", "style": "check", "fmt": ".docx"},
    "todo": {"words": ("to do list", "todo list", "to do", "todo", "to dos", "todos", "task list", "tasks list", "list", "lists"), "label": "To-Do List", "style": "check", "fmt": ".docx"},
    "shopping": {"words": ("shopping list", "grocery list", "groceries list", "groceries"), "label": "Shopping List", "style": "check", "fmt": ".docx"},
    "packing": {"words": ("packing list", "packing checklist"), "label": "Packing List", "style": "check", "fmt": ".docx"},
    "agenda": {"words": ("meeting agenda", "agenda"), "label": "Agenda", "style": "numbered", "fmt": ".docx"},
    "notes": {"words": ("meeting notes", "notes", "note"), "label": "Notes", "style": "bullets", "fmt": ".docx"},
    "plan": {"words": ("project plan", "action plan", "study plan", "plan", "itinerary", "schedule", "outline", "roadmap", "timeline"), "label": "Plan", "style": "bullets", "fmt": ".docx"},
    "letter": {"words": ("cover letter", "letter", "memo", "email draft"), "label": "Letter", "style": "prose", "fmt": ".docx"},
    "report": {"words": ("report", "proposal", "brief"), "label": "Report", "style": "prose", "fmt": ".docx"},
    "budget": {"words": ("budget", "expense tracker", "expenses sheet", "expenses"), "label": "Budget", "style": "table", "fmt": ".xlsx"},
    "tracker": {"words": ("tracker", "spreadsheet", "inventory", "contact list", "log sheet"), "label": "Tracker", "style": "table", "fmt": ".xlsx"},
    "document": {"words": ("word document", "word file", "document", "doc", "file", "page"), "label": "Document", "style": "bullets", "fmt": ".docx"},
}
_KIND_PHRASES = sorted(((w, k) for k, v in KINDS.items() for w in v["words"]), key=lambda t: -len(t[0]))
FORMATS = {"word": ".docx", "docx": ".docx", "doc": ".docx", "markdown": ".md", "md": ".md", "text": ".txt", "txt": ".txt",
           "plain text": ".txt", "excel": ".xlsx", "xlsx": ".xlsx", "spreadsheet": ".xlsx"}
# "that's fine" arrives as "that fine" (the parser drops 's), so both spellings are listed
OK_WORDS = re.compile(r"^(?:(?:that|it|this)(?: s| is)? (?:fine|good|ok|okay|great|perfect)|thats fine|fine|ok|okay|sure|yes|yeah|yep|yup|"
                      r"sounds (?:good|fine|great)|good|perfect|use that|use it|use the suggestion|go with that|go with it|default|keep it|"
                      r"(?:that|it) works|works|great|go ahead|do it|looks good|that one|the suggestion|suggested one|whatever you suggest)$")

# Domains: pick a template and key what the user has taught us
DOMAINS: Sequence[Tuple[str, str]] = (
    ("travel", r"\b(?:trip|travel|vacation|holiday|flight|goa|beach|tour|journey|camping|hike|hiking)\b"),
    ("moving", r"\b(?:mov(?:e|ing)|relocat\w*|new (?:house|home|apartment|flat)|shifting)\b"),
    ("groceries", r"\b(?:grocer\w*|supermarket|food shopping|weekly shop)\b"),
    ("meeting", r"\b(?:meeting|standup|stand up|sync|review|one on one|1:1|call)\b"),
    ("event", r"\b(?:party|wedding|birthday|event|celebration|anniversary)\b"),
    ("job", r"\b(?:new job|onboarding|interview|first day|job hunt|job search)\b"),
    ("study", r"\b(?:exam|study|studying|revision|course|semester|assignment)\b"),
    ("cleaning", r"\b(?:clean\w*|chores|declutter\w*|housework)\b"),
    ("launch", r"\b(?:launch|release|website|product|startup|business)\b"),
    ("baby", r"\b(?:baby|newborn|nursery)\b"),
)

TEMPLATES: Dict[str, List[Tuple[str, List[str]]]] = {
    "travel": [("Documents", ["Passport or ID", "Tickets and booking confirmations", "Travel insurance", "Cards and some cash"]),
               ("Clothes", ["Everyday outfits", "Sleepwear", "Swimwear", "Comfortable shoes", "A light jacket"]),
               ("Toiletries", ["Toothbrush and toothpaste", "Sunscreen", "Medicines", "Deodorant"]),
               ("Electronics", ["Phone and charger", "Power bank", "Earphones", "Travel adapter"]),
               ("Before leaving", ["Check the weather", "Lock windows and doors", "Take out the trash"])],
    "moving": [("Weeks before", ["Book movers or a van", "Declutter and donate", "Collect boxes and tape", "Update your address"]),
               ("Packing", ["Label every box by room", "Pack an essentials bag", "Photograph electronics wiring"]),
               ("Moving day", ["Take meter readings", "Check every room and cupboard", "Hand over the keys"]),
               ("After the move", ["Set up internet", "Register with local services", "Unpack the kitchen first"])],
    "groceries": [("Fresh", ["Fruit", "Vegetables", "Milk", "Eggs", "Bread"]),
                  ("Pantry", ["Rice", "Pasta", "Cooking oil", "Spices"]), ("Household", ["Dish soap", "Paper towels"])],
    "meeting": [("Agenda", ["Welcome and goals", "Updates from last time", "Main discussion", "Decisions needed", "Action items and owners", "Next meeting"])],
    "event": [("Planning", ["Set the date and budget", "Make the guest list", "Book the venue"]),
              ("Details", ["Send invitations", "Arrange food and drinks", "Decorations", "Music"]),
              ("On the day", ["Set up early", "Welcome guests", "Thank-you messages afterwards"])],
    "job": [("Before", ["Read up on the company", "Prepare questions", "Plan the route and timing"]),
            ("First week", ["Meet the team", "Set up accounts and tools", "Learn the main processes", "Agree goals with your manager"])],
    "study": [("Plan", ["List every topic", "Make a timetable", "Gather notes and past papers"]),
              ("Revision", ["Summarise each topic", "Practice questions", "Review weak areas"]), ("Exam day", ["Sleep well", "Pack ID and pens"])],
    "cleaning": [("Kitchen", ["Wipe counters", "Clean the fridge", "Take out recycling"]), ("Living areas", ["Dust surfaces", "Vacuum floors"]),
                 ("Bathroom", ["Scrub sink and shower", "Replace towels"])],
    "launch": [("Prepare", ["Define the goal and audience", "Finish and test", "Write the announcement"]),
               ("Launch", ["Publish", "Share on channels", "Watch for issues"]), ("After", ["Collect feedback", "Plan the next steps"])],
    "baby": [("Essentials", ["Diapers and wipes", "Clothes and blankets", "Car seat", "Feeding supplies"]), ("Nursery", ["Crib and mattress", "Night light"])],
    "_generic": [("To do", ["First step", "Second step", "Third step"]), ("Later", ["Review and follow up"])],
}
BUDGET_TEMPLATES: Dict[str, List[str]] = {
    "event": ["Venue", "Food and drinks", "Decorations", "Invitations", "Music", "Gifts"],
    "travel": ["Flights", "Accommodation", "Food", "Local transport", "Activities", "Shopping"],
    "moving": ["Movers", "Packing supplies", "Deposit", "Cleaning", "New furniture"],
    "_generic": ["Rent", "Groceries", "Utilities", "Transport", "Eating out", "Savings"],
}


def detect_kind(text: str) -> str:
    t = normalize(text)
    for phrase, kind in _KIND_PHRASES:
        if re.search(rf"\b{re.escape(phrase)}\b", t):
            return kind
    return ""


def detect_domain(text: str) -> str:
    t = normalize(text)
    for name, pat in DOMAINS:
        if re.search(pat, t):
            return name
    return ""


# ============================================================================ parsing ("create a …")
_CREATE = re.compile(
    r"^(?:(?:can you|could you|please|i want to|i d like to|i would like to|help me|let s)\s+)?"
    r"(?:create|make|start|write|draft|prepare|set up|build|generate|put together|draw up|give me|i need|new)\s+"
    r"(?:me\s+|us\s+)?(?:a\s+|an\s+|the\s+|new\s+|another\s+|some\s+)*(?P<rest>.*)$"
)
_NOT_DOCS = re.compile(r"\b(?:folder|rule|zip|backup|shortcut|alias|bundle|copy of|archive)\b")
_CODE_WRITE = re.compile(
    r"\b(?:python|javascript|typescript|java|rust|swift|sql|function|script|program|code|bug|refactor)\b"
)


def parse_create(cmd: str, raw: str = "") -> Optional[AgentIntent]:
    m = _CREATE.match(cmd)
    if not m:
        return None
    rest = m.group("rest").strip()
    if _CODE_WRITE.search(rest):
        return None
    kind = detect_kind(rest)
    if not kind or _NOT_DOCS.search(rest) and kind == "document":
        return None
    args: Dict[str, Any] = {"kind": kind}
    nm = re.search(r"\b(?:called|named|titled|name it|call it)\s+(?P<name>.+?)(?=\s+(?:for|about|in|as|with|on|to)\b|$)", rest)
    if nm:
        args["name"] = restore_case(raw, nm.group("name").strip())
        rest = (rest[: nm.start()] + " " + rest[nm.end():]).strip()
    fm = re.search(r"\b(?:as|in)\s+(?:a\s+|an\s+)?(word|docx|markdown|md|plain text|text|txt|excel|xlsx)(?:\s+(?:file|document|doc))?\b", rest)
    if fm:
        args["format"] = FORMATS[fm.group(1)]
        rest = (rest[: fm.start()] + " " + rest[fm.end():]).strip()
    pm = re.search(r"\b(?:in|on|to|into)\s+(?:my\s+|the\s+)?(desktop|documents|downloads)(?:\s+folder)?\b", rest)
    if pm:
        args["place"] = pm.group(1)
        rest = (rest[: pm.start()] + " " + rest[pm.end():]).strip()
    for phrase, _k in _KIND_PHRASES:  # "to do list for X": the "to" in "to do" isn't "for"
        if re.search(rf"\b{re.escape(phrase)}\b", rest):
            rest = re.sub(rf"\b{re.escape(phrase)}\b", " ", rest, count=1)
            break
    rest = " ".join(rest.split())
    pu = re.search(r"\b(?:for|about|regarding|on|to)\s+(?P<p>.+)$", rest)
    if pu:
        args["purpose"] = restore_case(raw, _clean_purpose(pu.group("p")))
    else:
        # "a moving checklist", "a Goa packing list": words before the kind word describe it
        words_before = rest
        for phrase, _k in _KIND_PHRASES:
            words_before = re.sub(rf"\b{re.escape(phrase)}\b", " ", words_before)
        desc = _clean_purpose(words_before)
        if desc and len(desc.split()) <= 6:
            args["purpose"] = restore_case(raw, desc)
    return AgentIntent("create_document", args=args)


def _clean_purpose(text: str) -> str:
    t = re.sub(r"^(?:it s |it is |its |this is |that s |for |about |to |my |the |a |an |our )+", "", text.strip())
    t = re.sub(r"\b(?:please|thanks|thank you)\b", " ", t)
    t = " ".join(t.split()).strip(" .")
    return "" if t in ("a", "an", "the", "my", "our", "some", "for", "to", "new") else t


# ============================================================================ dialog (what to ask next)
def suggested_name(a: Dict[str, Any]) -> str:
    kind = a.get("kind") or "document"
    label = KINDS[kind]["label"]
    purpose = str(a.get("purpose") or "")
    words = [w for w in re.sub(r"[^\w\s'-]", " ", purpose).split() if w.lower() not in ("my", "the", "a", "an", "our", "for", "to", "of", "and")]
    core = " ".join(w if any(c.isupper() for c in w) else w.capitalize() for w in words[:5])
    if kind == "document" or not core:
        return core or label
    if normalize(label) in normalize(core):
        return core
    return f"{core} {label}"


def next_question(a: Dict[str, Any]) -> Optional[Tuple[str, str, List[Tuple[str, str]]]]:
    """(slot, question, chips) for the next missing detail, or None when ready to create."""
    kind = a.get("kind") or "document"
    if not a.get("purpose") and a.get("name") and kind != "document":
        a["purpose"] = str(a["name"])  # "a shopping list called Weekly Shop" says enough
    if not a.get("purpose"):
        if kind == "document":
            return ("purpose", "What's it for?\nTell me in your own words, like “a checklist for moving house” or “notes for Monday's meeting”, or pick one:",
                    [("Checklist", "a checklist"), ("Notes", "notes"), ("Budget", "a budget")])
        label = KINDS[kind]["label"].lower()
        return ("purpose", f"What's the {label} for?\nTell me in your own words, like “my Goa trip” or “moving house”.", [])
    if not a.get("name"):
        sug = suggested_name(a)
        a["_suggested"] = sug
        return ("name", f"What should I call it?\nSay or type any name, or use my suggestion: “{sug}”.", [(f"Use “{sug[:24]}”", "that's fine")])
    return None


def fill_slot(a: Dict[str, Any], slot: str, answer: str, raw: str = "") -> str:
    """Store an answer. Returns "" or a short problem to re-ask."""
    t = normalize(answer)
    t = re.sub(r"^(?:drop\s+)?", "", t)
    if slot == "purpose":
        kind = detect_kind(t)
        if kind and (a.get("kind") in (None, "", "document") or kind != "document"):
            a["kind"] = kind if kind != "document" else a.get("kind") or "document"
        purpose = t
        for phrase, _k in _KIND_PHRASES:
            purpose = re.sub(rf"\b{re.escape(phrase)}\b", " ", purpose)
        purpose = _clean_purpose(" ".join(purpose.split()))  # "a  for development" -> "development"
        if not purpose and kind and kind != "document":
            purpose = "general"
        if not purpose:
            return "Tell me in a few words what it's for."
        a["purpose"] = restore_case(raw or answer, purpose) if purpose != "general" else ""
        if not a["purpose"]:
            a["purpose"] = KINDS[a["kind"]]["label"]
        if a.get("kind") == "document":
            a["kind"] = "notes"
        return ""
    if slot == "name":
        if OK_WORDS.match(t) or not t:
            a["name"] = a.get("_suggested") or suggested_name(a)
            return ""
        name = re.sub(r"^(?:call it|name it|it s called|it should be called|let s call it|title it|called|named)\s+", "", t)
        a["name"] = restore_case(raw or answer, name).strip(" .\"'“”")
        return ""
    return ""


# ============================================================================ content
def _ai(host: Any) -> Tuple[str, str]:
    try:
        from dropsort.voice_agent import agent_ai_enabled

        cfg = host.config
        if agent_ai_enabled(cfg):
            from dropsort.agent.model_pick import choose_answer_model

            model = choose_answer_model(cfg, prefer_smart=True)
            return str(cfg.ollama_url).rstrip("/"), str(model)
    except Exception:
        pass
    return "", ""


def _clean_item(s: Any) -> str:
    t = " ".join(str(s or "").split())
    t = re.sub(r"^(?:[-*•☐☑✓✔]|\[\s?[xX]?\s?\]|\d+[.)])\s*", "", t).strip()
    if t[:1].islower():
        t = t[:1].upper() + t[1:]  # "passport and visa" -> "Passport and visa"
    return t[:120]


def generate_with_ai(host: Any, kind: str, purpose: str, title: str) -> Optional[Dict[str, Any]]:
    url, model = _ai(host)
    if not url:
        return None
    style = KINDS[kind]["style"]
    if kind == "budget":
        shape = '{"categories": [{"name": "...", "planned": 0}]}  (6 to 12 spending categories; planned is a rough amount as a number, or 0 if unknown; no total row)'
    elif style == "table":
        shape = '{"columns": ["..."], "rows": [["..."]]}  (3 to 6 columns, 3 to 10 example rows; numbers as numbers; no total row)'
    elif style == "prose":
        shape = '{"paragraphs": ["...", "..."]}  (3 to 6 short paragraphs, plain and professional; use [Name]-style placeholders for unknown details)'
    else:
        shape = '{"sections": [{"heading": "...", "items": ["...", "..."]}]}  (3 to 5 sections, 3 to 6 short items each; never repeat an item)'
    prompt = (
        f"Write the content of a {KINDS[kind]['label'].lower()} titled \"{title}\" for: {purpose}.\n"
        f"Return only JSON shaped like {shape}.\n"
        "Be specific to the purpose, practical and concise. Items are short phrases without numbering or checkboxes. No emoji."
    )
    from dropsort.agent.model_pick import think_setting

    payload = {"model": model, "prompt": prompt, "stream": False, "format": "json", "think": think_setting(model, False), "keep_alive": "10m",
               "options": {"temperature": 0.3, "num_predict": 520}}
    try:
        req = urllib.request.Request(url + "/api/generate", data=json.dumps(payload).encode("utf-8"),
                                     headers={"Content-Type": "application/json"}, method="POST")
        with urllib.request.urlopen(req, timeout=120) as resp:
            data = json.loads(json.loads(resp.read().decode("utf-8")).get("response") or "{}")
    except Exception:
        return None
    return _validate(kind, data)


def _validate(kind: str, data: Any) -> Optional[Dict[str, Any]]:
    if not isinstance(data, dict):
        return None
    style = KINDS[kind]["style"]
    if kind == "budget":
        rows = []
        for c in (data.get("categories") or [])[:20]:
            name = _clean_item(c.get("name") if isinstance(c, dict) else c)
            if not name or re.match(r"(?i)^(?:grand )?totals?$", name):
                continue
            planned = _number(c.get("planned")) if isinstance(c, dict) else None
            rows.append([name, planned if planned else None, None, ""])
        return {"columns": ["Category", "Planned", "Actual", "Notes"], "rows": rows} if len(rows) >= 2 else None
    if style == "table":
        cols = [_clean_item(c) for c in (data.get("columns") or []) if _clean_item(c)][:8]
        rows = []
        for r in (data.get("rows") or [])[:30]:
            if isinstance(r, list) and r and not re.match(r"(?i)^(?:grand )?totals?$", str(r[0]).strip()):
                rows.append([_number(x) if _number(x) is not None else _clean_item(x) for x in r][: len(cols)])
        return {"columns": cols, "rows": rows} if len(cols) >= 2 else None
    if style == "prose":
        paras = [" ".join(str(p).split())[:1200] for p in (data.get("paragraphs") or []) if str(p).strip()][:8]
        return {"paragraphs": paras} if paras else None
    sections = []
    total = 0
    seen: List[str] = []
    for sec in (data.get("sections") or [])[:8]:
        if not isinstance(sec, dict):
            continue
        items = []
        for raw_item in (sec.get("items") or [])[:12]:
            it = _clean_item(raw_item)
            if it and not _is_repeat(it, seen):
                items.append(it)
                seen.append(it)
        if items and total < 50:
            sections.append({"heading": _clean_item(sec.get("heading")) or "Items", "items": [{"text": i, "done": False} for i in items[: 50 - total]]})
            total += len(items)
    return {"sections": sections} if sections else None


def _number(x: Any) -> Optional[float]:
    if isinstance(x, bool):
        return None
    if isinstance(x, (int, float)):
        return float(x) if not float(x).is_integer() else int(x)
    s = re.sub(r"[,\s$€£₹¥]", "", str(x or ""))
    if re.fullmatch(r"-?\d+(?:\.\d+)?", s):
        f = float(s)
        return int(f) if f.is_integer() else f
    return None


_REPEAT_STOP = {"and", "or", "the", "a", "an", "your", "for", "of", "to", "with", "some", "any"}


def _is_repeat(item: str, seen: Sequence[str]) -> bool:
    """'Sunscreen and sun hat' repeats 'Bring sunscreen and insect repellent'? Same main words -> yes."""
    words = {w.rstrip("s") for w in normalize(item).split() if w not in _REPEAT_STOP}
    if not words:
        return False
    for s in seen:
        other = {w.rstrip("s") for w in normalize(s).split() if w not in _REPEAT_STOP}
        if words == other or (len(words) >= 2 and words <= other) or (len(other) >= 2 and other <= words):
            return True
        # one-word item vs a short phrase around it: "Sunscreen" / "Wear sunscreen" / "Use sunscreen regularly"
        small, big = (words, other) if len(words) <= len(other) else (other, words)
        if len(small) == 1 and small <= big and len(big) <= 3:
            return True
        overlap = len(words & other) / max(1, min(len(words), len(other)))
        if overlap >= 0.75 and min(len(words), len(other)) >= 2:
            return True
    return False


def generate_from_template(kind: str, purpose: str, title: str) -> Dict[str, Any]:
    domain = detect_domain(purpose) or ("meeting" if kind == "agenda" else ("groceries" if kind == "shopping" else ("travel" if kind == "packing" else "")))
    style = KINDS[kind]["style"]
    if style == "table":
        if kind == "budget":
            cats = BUDGET_TEMPLATES.get(domain) or BUDGET_TEMPLATES["_generic"]
            return {"columns": ["Category", "Planned", "Actual", "Notes"], "rows": [[c, None, None, ""] for c in cats]}
        return {"columns": ["Item", "Status", "Owner", "Due date", "Notes"], "rows": [["", "", "", "", ""] for _ in range(5)]}
    if style == "prose":
        return {"paragraphs": [f"Re: {purpose}" if purpose else title, "Dear [Name],",
                               f"I am writing about {purpose or 'this matter'}. [Add the main point here.]",
                               "[Add any details, dates or next steps.]", "Kind regards,", "[Your name]"]}
    secs = TEMPLATES.get(domain) or TEMPLATES["_generic"]
    return {"sections": [{"heading": h, "items": [{"text": i, "done": False} for i in items]} for h, items in secs]}


# ============================================================================ learning
def _prefs(host: Any) -> Dict[str, Any]:
    p = getattr(host.config, "agent_doc_prefs", None)
    if not isinstance(p, dict):
        p = {}
        try:
            host.config.agent_doc_prefs = p
        except Exception:
            pass
    return p


def _save_prefs(host: Any) -> None:
    try:
        host.config.safe_save()
    except Exception:
        try:
            host.config.save()
        except Exception:
            pass


def learn_key(kind: str, purpose: str) -> str:
    """What a lesson applies to. Every kind of list (checklist, packing list, to-do) about the same topic
    shares one memory: an item added to a Goa trip checklist comes back on a Paris packing list."""
    group = "list" if KINDS.get(kind, {}).get("style") == "check" else kind
    return f"{group}:{detect_domain(purpose) or 'general'}"


def remember_item(host: Any, key: str, item: str, added: bool) -> None:
    p = _prefs(host)
    book = p.setdefault("added" if added else "removed", {}).setdefault(key, {})
    norm = normalize(item)
    book[norm] = [book.get(norm, [0, item])[0] + 1, item]
    other = p.setdefault("removed" if added else "added", {}).get(key, {})
    other.pop(norm, None)
    _save_prefs(host)


def apply_learning(host: Any, kind: str, purpose: str, model: Dict[str, Any]) -> List[str]:
    """Add items the user keeps adding; drop ones they removed. Returns the added item texts."""
    if "sections" not in model:
        return []
    p = _prefs(host)
    key = learn_key(kind, purpose)
    removed = set(p.get("removed", {}).get(key, {}).keys())
    present = set()
    for sec in model["sections"]:
        sec["items"] = [it for it in sec["items"] if normalize(it["text"]) not in removed]
        present.update(normalize(it["text"]) for it in sec["items"])
    usual = [txt for n, (cnt, txt) in sorted(p.get("added", {}).get(key, {}).items(), key=lambda kv: -kv[1][0]) if n not in present][:10]
    if usual:
        model["sections"].append({"heading": "Your usual items", "items": [{"text": u, "done": False} for u in usual]})
    model["sections"] = [s for s in model["sections"] if s["items"]]
    return usual


# ============================================================================ writers
def _docx_para(text: str, *, bold: bool = False, size: int = 0, strike: bool = False, color: str = "", space_after: int = 80) -> str:
    rpr = ""
    if bold:
        rpr += "<w:b/>"
    if strike:
        rpr += "<w:strike/>"
    if color:
        rpr += f'<w:color w:val="{color}"/>'
    if size:
        rpr += f'<w:sz w:val="{size}"/><w:szCs w:val="{size}"/>'
    run = f'<w:r>{"<w:rPr>" + rpr + "</w:rPr>" if rpr else ""}<w:t xml:space="preserve">{escape(text)}</w:t></w:r>'
    return f'<w:p><w:pPr><w:spacing w:after="{space_after}"/></w:pPr>{run}</w:p>'


def write_docx(path: Path, model: Dict[str, Any]) -> None:
    body = [_docx_para(model["title"], bold=True, size=40, space_after=120)]
    meta = model.get("subtitle")
    if meta:
        body.append(_docx_para(meta, size=20, color="6B6B70", space_after=240))
    style = model.get("style", "bullets")
    if "paragraphs" in model:
        body += [_docx_para(p, size=22, space_after=200) for p in model["paragraphs"]]
    for sec in model.get("sections", []):
        body.append(_docx_para(sec["heading"], bold=True, size=26, space_after=100))
        for n, it in enumerate(sec["items"], 1):
            if style == "check":
                mark = "☑" if it.get("done") else "☐"
                body.append(_docx_para(f"{mark}  {it['text']}", size=22, strike=bool(it.get("done")), color="8E8E93" if it.get("done") else ""))
            elif style == "numbered":
                body.append(_docx_para(f"{n}.  {it['text']}", size=22))
            else:
                body.append(_docx_para(f"•  {it['text']}", size=22))
        body.append(_docx_para("", space_after=60))
    document = (
        '<?xml version="1.0" encoding="UTF-8" standalone="yes"?>'
        '<w:document xmlns:w="http://schemas.openxmlformats.org/wordprocessingml/2006/main"><w:body>'
        + "".join(body)
        + '<w:sectPr><w:pgSz w:w="11906" w:h="16838"/><w:pgMar w:top="1440" w:right="1440" w:bottom="1440" w:left="1440" w:header="708" w:footer="708" w:gutter="0"/></w:sectPr>'
        "</w:body></w:document>"
    )
    content_types = (
        '<?xml version="1.0" encoding="UTF-8" standalone="yes"?>'
        '<Types xmlns="http://schemas.openxmlformats.org/package/2006/content-types">'
        '<Default Extension="rels" ContentType="application/vnd.openxmlformats-package.relationships+xml"/>'
        '<Default Extension="xml" ContentType="application/xml"/>'
        '<Override PartName="/word/document.xml" ContentType="application/vnd.openxmlformats-officedocument.wordprocessingml.document.main+xml"/>'
        '<Override PartName="/docProps/core.xml" ContentType="application/vnd.openxmlformats-package.core-properties+xml"/>'
        "</Types>"
    )
    rels = (
        '<?xml version="1.0" encoding="UTF-8" standalone="yes"?>'
        '<Relationships xmlns="http://schemas.openxmlformats.org/package/2006/relationships">'
        '<Relationship Id="rId1" Type="http://schemas.openxmlformats.org/officeDocument/2006/relationships/officeDocument" Target="word/document.xml"/>'
        '<Relationship Id="rId2" Type="http://schemas.openxmlformats.org/package/2006/relationships/metadata/core-properties" Target="docProps/core.xml"/>'
        "</Relationships>"
    )
    now = datetime.utcnow().strftime("%Y-%m-%dT%H:%M:%SZ")
    core = (
        '<?xml version="1.0" encoding="UTF-8" standalone="yes"?>'
        '<cp:coreProperties xmlns:cp="http://schemas.openxmlformats.org/package/2006/metadata/core-properties" '
        'xmlns:dc="http://purl.org/dc/elements/1.1/" xmlns:dcterms="http://purl.org/dc/terms/" '
        'xmlns:xsi="http://www.w3.org/2001/XMLSchema-instance">'
        f"<dc:title>{escape(model['title'])}</dc:title><dc:creator>DropSort</dc:creator>"
        f'<dcterms:created xsi:type="dcterms:W3CDTF">{now}</dcterms:created>'
        f'<dcterms:modified xsi:type="dcterms:W3CDTF">{now}</dcterms:modified>'
        "</cp:coreProperties>"
    )
    tmp = path.with_name(path.name + ".dropsort-tmp")
    with zipfile.ZipFile(tmp, "w", zipfile.ZIP_DEFLATED) as z:
        z.writestr("[Content_Types].xml", content_types)
        z.writestr("_rels/.rels", rels)
        z.writestr("word/document.xml", document)
        z.writestr("docProps/core.xml", core)
    os.replace(tmp, path)


def render_text(model: Dict[str, Any], markdown: bool) -> str:
    out = [("# " if markdown else "") + model["title"]]
    if model.get("subtitle"):
        out.append(("_" + model["subtitle"] + "_") if markdown else model["subtitle"])
    out.append("")
    if "paragraphs" in model:
        out += [p + "\n" for p in model["paragraphs"]]
    style = model.get("style", "bullets")
    for sec in model.get("sections", []):
        out.append(("## " if markdown else "") + sec["heading"])
        if not markdown:
            out.append("-" * len(sec["heading"]))
        for n, it in enumerate(sec["items"], 1):
            if style == "check":
                out.append(f"- [{'x' if it.get('done') else ' '}] {it['text']}" if markdown else f"[{'x' if it.get('done') else ' '}] {it['text']}")
            elif style == "numbered":
                out.append(f"{n}. {it['text']}")
            else:
                out.append(f"- {it['text']}")
        out.append("")
    return "\n".join(out).rstrip() + "\n"


def write_xlsx(path: Path, model: Dict[str, Any]) -> None:
    import openpyxl
    from openpyxl.styles import Font, PatternFill

    wb = openpyxl.Workbook()
    ws = wb.active
    ws.title = re.sub(r"[\[\]:*?/\\]", " ", model["title"])[:31] or "Sheet1"
    cols = model.get("columns") or ["Item", "Notes"]
    ws.append(cols)
    for c in ws[1]:
        c.font = Font(bold=True)
        c.fill = PatternFill("solid", fgColor="F2F2F5")
    for r in model.get("rows", []):
        ws.append(list(r) + [None] * (len(cols) - len(r)))
    money = [i for i, c in enumerate(cols, 1) if re.search(r"(?i)planned|actual|amount|cost|price|total|budget|spent|difference", c)]
    last = ws.max_row
    for ci in money:
        for r in range(2, max(last, 2) + 1):
            ws.cell(row=r, column=ci).number_format = "#,##0.00"
    if (model.get("kind") == "budget" or model.get("total_row")) and money and last >= 2:
        ws.append(["Total"] + [None] * (len(cols) - 1))
        tr = ws.max_row
        ws.cell(row=tr, column=1).font = Font(bold=True)
        for ci in money:
            col = openpyxl.utils.get_column_letter(ci)
            cell = ws.cell(row=tr, column=ci, value=f"=SUM({col}2:{col}{tr - 1})")
            cell.font = Font(bold=True)
            cell.number_format = "#,##0.00"
    for i, c in enumerate(cols, 1):
        width = max([len(str(c))] + [len(str(r[i - 1])) for r in model.get("rows", []) if len(r) >= i and r[i - 1] is not None])
        ws.column_dimensions[openpyxl.utils.get_column_letter(i)].width = min(48, max(12, width + 3))
    ws.freeze_panes = "A2"
    tmp = path.with_name(path.name + ".dropsort-tmp.xlsx")
    wb.save(tmp)
    os.replace(tmp, path)


def write_document(path: Path, model: Dict[str, Any]) -> None:
    ext = path.suffix.lower()
    if ext == ".docx":
        write_docx(path, model)
    elif ext in (".md", ".txt"):
        tmp = path.with_name(path.name + ".dropsort-tmp")
        tmp.write_text(render_text(model, markdown=ext == ".md"), encoding="utf-8")
        os.replace(tmp, path)
    elif ext == ".xlsx":
        write_xlsx(path, model)
    else:
        raise ValueError(f"Can't write {ext} files")


# ============================================================================ registry of documents the agent made
class DocRegistry:
    def __init__(self, store: Any) -> None:
        self.store = store
        with store._lock:
            store._conn.execute(
                "CREATE TABLE IF NOT EXISTS agent_docs (path TEXT PRIMARY KEY, kind TEXT NOT NULL, title TEXT NOT NULL,"
                " purpose TEXT NOT NULL DEFAULT '', model TEXT NOT NULL, created REAL NOT NULL, updated REAL NOT NULL)"
            )
            store._conn.commit()

    def put(self, path: Path, kind: str, title: str, purpose: str, model: Dict[str, Any]) -> None:
        now = time.time()
        with self.store._lock:
            self.store._conn.execute(
                "INSERT INTO agent_docs (path, kind, title, purpose, model, created, updated) VALUES (?, ?, ?, ?, ?, ?, ?)"
                " ON CONFLICT(path) DO UPDATE SET kind=excluded.kind, title=excluded.title, purpose=excluded.purpose,"
                " model=excluded.model, updated=excluded.updated",
                (str(path), kind, title, purpose, json.dumps(model), now, now),
            )
            self.store._conn.commit()

    def get(self, path: Path) -> Optional[Dict[str, Any]]:
        with self.store._lock:
            row = self.store._conn.execute("SELECT * FROM agent_docs WHERE path = ?", (str(path),)).fetchone()
        if not row:
            return None
        d = dict(row)
        d["model"] = json.loads(d["model"])
        return d

    def remove(self, path: Path) -> None:
        with self.store._lock:
            self.store._conn.execute("DELETE FROM agent_docs WHERE path = ?", (str(path),))
            self.store._conn.commit()

    def move(self, old: Path, new: Path) -> None:
        with self.store._lock:
            self.store._conn.execute("UPDATE agent_docs SET path = ? WHERE path = ?", (str(new), str(old)))
            self.store._conn.commit()

    def recent(self, limit: int = 30) -> List[Dict[str, Any]]:
        with self.store._lock:
            rows = self.store._conn.execute("SELECT * FROM agent_docs ORDER BY updated DESC LIMIT ?", (limit,)).fetchall()
        out = []
        for r in rows:
            d = dict(r)
            if os.path.exists(d["path"]):
                d["model"] = json.loads(d["model"])
                out.append(d)
        return out


# ============================================================================ create
def _docs_folder(host: Any, a: Dict[str, Any]) -> Path:
    place = str(a.get("place") or "")
    home = Path.home()
    if place == "desktop":
        return home / "Desktop"
    if place == "downloads":
        return home / "Downloads"
    if place == "documents":
        return home / "Documents"
    configured = str(getattr(host.config, "agent_docs_folder", "") or "")
    if configured:
        return Path(configured).expanduser()
    remembered = _prefs(host).get("folder", {}).get(a.get("kind") or "", "")
    if remembered and Path(remembered).is_dir():
        return Path(remembered)
    return home / "Documents" if (home / "Documents").is_dir() else home


def _safe_filename(name: str) -> str:
    n = re.sub(r'[\\/:*?"<>|\x00-\x1f]', " ", name)
    return " ".join(n.split()).strip(" .")[:120] or "Untitled"


def _unique(path: Path) -> Path:
    if not path.exists():
        return path
    n = 2
    while True:
        cand = path.with_name(f"{path.stem} {n}{path.suffix}")
        if not cand.exists():
            return cand
        n += 1


def _count_items(model: Dict[str, Any]) -> int:
    if "sections" in model:
        return sum(len(s["items"]) for s in model["sections"])
    if "rows" in model:
        return len(model["rows"])
    return len(model.get("paragraphs", []))


def _describe(model: Dict[str, Any]) -> str:
    if "sections" in model:
        n = _count_items(model)
        heads = [s["heading"] for s in model["sections"]]
        shown = ", ".join(heads[:4]) + (f", and {len(heads) - 4} more" if len(heads) > 4 else "")
        return f"{n} items in {len(heads)} {'section' if len(heads) == 1 else 'sections'}: {shown}."
    if "rows" in model:
        return f"Columns: {', '.join(model['columns'][:6])}; {len(model['rows'])} starter rows."
    return f"{len(model.get('paragraphs', []))} paragraphs, with [placeholders] for details to fill in."


def prepare_spec(host: Any, a: Dict[str, Any]) -> Dict[str, Any]:
    """Everything about the document except its content: kind, title, purpose, format, destination."""
    kind = a.get("kind") or "notes"
    if kind == "document":
        kind = "notes"
    title = str(a.get("name") or suggested_name(a))
    purpose = str(a.get("purpose") or title)
    fmt = str(a.get("format") or _prefs(host).get("format", {}).get(kind) or KINDS[kind]["fmt"])
    if KINDS[kind]["style"] == "table":
        fmt = ".xlsx"
    elif fmt == ".xlsx":
        fmt = ".docx"
    dest = _unique(_docs_folder(host, a) / (_safe_filename(title) + fmt))
    today = f"{date.today().strftime('%B')} {date.today().day}, {date.today().year}"
    return {"kind": kind, "title": title, "purpose": purpose, "dest": str(dest), "style": KINDS[kind]["style"],
            "subtitle": today if KINDS[kind]["style"] == "prose" else f"Created {today}"}


def _learning_sets(host: Any, spec: Dict[str, Any]) -> Tuple[set, List[str]]:
    p = _prefs(host)
    key = learn_key(spec["kind"], spec["purpose"])
    removed = set(p.get("removed", {}).get(key, {}).keys())
    usual = [txt for _n, (_c, txt) in sorted(p.get("added", {}).get(key, {}).items(), key=lambda kv: -kv[1][0])][:10]
    return removed, usual


def _stream_lines(host: Any, spec: Dict[str, Any], should_stop) -> Iterator[str]:
    """Lines of text from the local model as it writes them (empty when no model is available)."""
    url, model = _ai(host)
    if not url:
        return
    label = KINDS[spec["kind"]]["label"].lower()
    if spec["style"] == "prose":
        fmt = ("Write it as plain paragraphs separated by a blank line: a greeting, 3 to 5 short body paragraphs, "
               "and a sign-off. Use [Name]-style placeholders for unknown details. No title, no markdown.")
    else:
        fmt = ("Use exactly this plain-text format and nothing else:\n## Section heading\n- item\n- item\n## Next section\n- item\n"
               "3 to 5 sections, 3 to 6 short items each. Never repeat an item. No numbering, no checkboxes, no intro or closing text.")
    prompt = (f"Write a {label} titled \"{spec['title']}\" for: {spec['purpose']}.\n{fmt}\n"
              "Be specific to the purpose, practical and concise. No emoji.")
    from dropsort.agent.learned import with_learned

    prompt = with_learned(host, f"{spec.get('title') or ''} {spec.get('purpose') or ''}", prompt)
    from dropsort.agent.model_pick import think_setting

    payload = {"model": model, "prompt": prompt, "stream": True, "think": think_setting(model, False), "keep_alive": "10m", "options": {"temperature": 0.3, "num_predict": 600}}
    req = urllib.request.Request(url + "/api/generate", data=json.dumps(payload).encode("utf-8"),
                                 headers={"Content-Type": "application/json"}, method="POST")
    buf = ""
    with urllib.request.urlopen(req, timeout=60) as resp:
        for raw in resp:
            if should_stop():
                return
            try:
                chunk = json.loads(raw.decode("utf-8"))
            except ValueError:
                continue
            buf += str(chunk.get("response") or "")
            while "\n" in buf:
                line, buf = buf.split("\n", 1)
                yield line
            if chunk.get("done"):
                break
    if buf.strip():
        yield buf


_HEADING = re.compile(r"^\s*(?:#{1,4}\s+(?P<h>.+?)\s*#*|\*\*(?P<b>[^*]+)\*\*:?|(?P<c>[A-Z][^.!?]{1,48}):)\s*$")
_ITEM = re.compile(r"^\s*(?:[-*•]|\d+[.)]|\[\s?[xX]?\s?\]|☐|☑)\s*(?P<t>.+)$")


def iter_content(host: Any, spec: Dict[str, Any], should_stop=lambda: False) -> Iterator[Tuple[str, Any]]:
    """The document as a stream of events: ("source", "ai"|"template"), ("heading", text), ("item", text),
    ("paragraph", text) or ("table", {...}). Learning (skip removed items, add the usual ones) is applied here,
    so what the user watches is exactly what gets saved."""
    kind, style = spec["kind"], spec["style"]
    if style == "table":
        content = generate_with_ai(host, kind, spec["purpose"], spec["title"])
        yield ("source", "ai" if content else "template")
        yield ("table", content or generate_from_template(kind, spec["purpose"], spec["title"]))
        return
    removed, usual = _learning_sets(host, spec) if style != "prose" else (set(), [])
    seen: List[str] = []
    n_items, n_sections, emitted = 0, 0, False
    pending_heading = ""

    def accept_item(text: str) -> bool:
        return bool(text) and normalize(text) not in removed and not _is_repeat(text, seen) and n_items < 50

    try:
        for line in _stream_lines(host, spec, should_stop):
            if not emitted:
                yield ("source", "ai")
            line = line.rstrip()
            if style == "prose":
                para = " ".join(line.split())
                if para and not para.startswith("#"):
                    emitted = True
                    yield ("paragraph", para[:1200])
                continue
            m_head = _HEADING.match(line)
            m_item = None if m_head and not re.match(r"^\s*[-*•]\s", line) else _ITEM.match(line)
            if m_item:
                m_head = None
            if m_head and n_sections < 8:
                pending_heading = _clean_item(next(g for g in m_head.groups() if g)).rstrip(":")
                emitted = True
                continue
            if m_item:
                text = _clean_item(m_item.group("t"))
                if accept_item(text):
                    if pending_heading or n_sections == 0:
                        yield ("heading", pending_heading or "To do")
                        n_sections += 1
                        pending_heading = ""
                    seen.append(text)
                    n_items += 1
                    emitted = True
                    yield ("item", text)
    except Exception:
        pass  # model unavailable or interrupted: fall back below if nothing was written yet
    if not emitted and not should_stop():
        yield ("source", "template")
        content = generate_from_template(kind, spec["purpose"], spec["title"])
        if style == "prose":
            for para in content["paragraphs"]:
                yield ("paragraph", para)
        else:
            for sec in content["sections"]:
                items = [it["text"] for it in sec["items"] if accept_item(it["text"])]
                if items:
                    yield ("heading", sec["heading"])
                    for it in items:
                        seen.append(it)
                        n_items += 1
                        yield ("item", it)
    extra = [u for u in usual if not any(normalize(u) == normalize(x) for x in seen)]
    if extra and not should_stop():
        yield ("heading", "Your usual items")
        for u in extra:
            yield ("item", u)


def model_from_events(spec: Dict[str, Any], events: Sequence[Tuple[str, Any]]) -> Dict[str, Any]:
    model: Dict[str, Any] = {"title": spec["title"], "kind": spec["kind"], "style": spec["style"], "subtitle": spec["subtitle"]}
    for ev, val in events:
        if ev == "table":
            model.update(val)
        elif ev == "paragraph":
            model.setdefault("paragraphs", []).append(val)
        elif ev == "heading":
            model.setdefault("sections", []).append({"heading": val, "items": []})
        elif ev == "item":
            if not model.get("sections"):
                model.setdefault("sections", []).append({"heading": "To do", "items": []})
            model["sections"][-1]["items"].append({"text": val, "done": False})
    if "sections" in model:
        model["sections"] = [s for s in model["sections"] if s["items"]]
    return model


def finalize_document(host: Any, spec: Dict[str, Any], model: Dict[str, Any]) -> Path:
    """Write the file (never over an existing one), remember it, and learn the format and folder used."""
    dest = _unique(Path(spec["dest"]))
    dest.parent.mkdir(parents=True, exist_ok=True)
    write_document(dest, model)
    DocRegistry(host.store).put(dest, model["kind"], model["title"], spec["purpose"], model)
    prefs = _prefs(host)
    prefs.setdefault("format", {})[model["kind"]] = dest.suffix.lower()
    prefs.setdefault("folder", {})[model["kind"]] = str(dest.parent)
    _save_prefs(host)
    return dest


def removal_undo(host: Any, dest: Path):
    def undo() -> str:
        gone = getattr(host, "on_agent_doc_removed", None)
        if callable(gone):
            gone(dest)  # close it on screen first, so nothing saves it back
        if dest.exists():
            dest.unlink()
        DocRegistry(host.store).remove(dest)
        return f"Removed {dest.name}."

    return undo


def summary_line(dest: Path, model: Dict[str, Any]) -> str:
    n = _count_items(model)
    noun = {"prose": "paragraph", "table": "row"}.get(str(model.get("style")), "item")
    return f"in {dest.parent.name}, {n} {noun if n == 1 else noun + 's'}."


def build_document(host: Any, a: Dict[str, Any]) -> Tuple[Dict[str, Any], Path, List[str], bool]:
    """Synchronous creation (no UI): (model, destination, usual items added, written by AI)."""
    spec = prepare_spec(host, a)
    events = list(iter_content(host, spec))
    model = model_from_events(spec, events)
    _removed, usual = _learning_sets(host, spec)
    learned = [u for u in usual if any(it["text"] == u for s in model.get("sections", []) if s["heading"] == "Your usual items" for it in s["items"])]
    return model, Path(spec["dest"]), learned, ("source", "ai") in events


WATCH_CHIPS = [("Watch Live", "watch"), ("Create", "yes"), ("Cancel", "no")]
WATCH_RE = re.compile(
    r"^(?:(?:yes|yeah|ok|okay|sure|yep)\s+)?(?:watch|watch it|watch live|watch it live|live|show me|show me now|show me live|"
    r"let me see|let me watch|i want to see|i want to watch|i d like to watch|i would like to watch|while you write|right now|"
    r"see it|show it|open it now)(?:\s+(?:please|it|live|now|being written|you write))*$"
)


def results_table(host: Any, session: Any) -> Tuple[Dict[str, Any], int]:
    """The files from the previous step as a table: file, folder, date and (for invoices) the total."""
    from dropsort.agent.tools_files import extract_total, record_text

    recs = list(getattr(session, "last_records", None) or [])
    paths = [Path(p) for p in (getattr(session, "last_paths", None) or [])]
    rows: List[List[Any]] = []
    amounts = 0
    for r in recs:
        total = extract_total(record_text(host, r)) if r is not None else None
        when = str(getattr(r, "created_at", "") or "")[:10]
        rows.append([r.filename, f"{r.category}{' / ' + r.subcategory if r.subcategory else ''}", when, total[1] if total else None])
        amounts += bool(total)
    for p in paths:
        if any(row[0] == p.name for row in rows):
            continue
        try:
            when = datetime.fromtimestamp(p.stat().st_mtime).strftime("%Y-%m-%d")
        except OSError:
            when = ""
        rows.append([p.name, p.parent.name, when, None])
    cols = ["File", "Folder", "Date", "Amount"]
    if not amounts:  # no totals found: leave the empty column out
        cols, rows = cols[:3], [r[:3] for r in rows]
    return {"columns": cols, "rows": rows}, len(rows)


def preview_create(host: Any, intent: AgentIntent, session: Any) -> Tuple[str, List[Any]]:
    """Instant question (content is written after the answer): watch it live, or be told when it's done."""
    a = intent.args
    if a.get("from_results"):
        table, n = results_table(host, session)
        if not n:
            a["_error"] = "There's nothing to put in a spreadsheet yet. Find some files first, for example: find this month's invoices."
            return "", []
        if not a.get("name"):
            q = str(getattr(session, "last_query", "") or "").strip()
            a["name"] = (q[:1].upper() + q[1:] if q else "Results") + " list"
        a["kind"] = "tracker"
        spec = prepare_spec(host, a)
        a["_spec"], a["_table"] = spec, table
        return f"Create {Path(spec['dest']).name} (Excel) with {n} {'row' if n == 1 else 'rows'}: {', '.join(table['columns'])}?", [Path(spec["dest"])]
    try:
        spec = prepare_spec(host, a)
    except Exception as exc:
        a["_error"] = f"Couldn't prepare the document: {exc}"
        return "", []
    a["_spec"] = spec
    a["_chips"] = WATCH_CHIPS
    dest = Path(spec["dest"])
    where = dest.parent.name if dest.parent != Path.home() else "your home folder"
    fmt_word = {".docx": "Word", ".md": "Markdown", ".txt": "text", ".xlsx": "Excel"}[dest.suffix.lower()]
    q = f"Create {dest.name} ({fmt_word}) in {where}?\nWatch me write it now, or I'll let you know when it's done."
    _removed, usual = _learning_sets(host, spec)
    if usual and spec["style"] == "check":
        q += f"\nI'll include your usual: {', '.join(usual[:4])}."
    return q, [dest]


def run_create_document(host: Any, intent: AgentIntent, session: Any) -> ToolResult:
    a = intent.args or {}
    if a.get("_error"):
        return ToolResult(str(a["_error"]), ok=False)
    if a.get("from_results"):  # a spreadsheet of the previous step's files: no writing to wait for
        if not a.get("_table"):
            preview_create(host, intent, session)
            if a.get("_error"):
                return ToolResult(str(a["_error"]), ok=False)
        spec = a["_spec"]
        model = {"title": spec["title"], "kind": "tracker", "style": "table", "subtitle": spec["subtitle"], **a["_table"],
                 "total_row": "Amount" in a["_table"]["columns"]}
        dest = finalize_document(host, spec, model)
        if session is not None:
            session.last_paths, session.last_records = [dest], []
        n = len(model["rows"])
        total_note = ""
        if "Amount" in model["columns"]:
            vals = [r[3] for r in model["rows"] if isinstance(r[3], (int, float))]
            total_note = f" Total: {sum(vals):,.2f} across {len(vals)} with an amount."
        return ToolResult(f"Created {dest.name}\nin {dest.parent.name}, {n} {'row' if n == 1 else 'rows'}.{total_note}",
                          undo=removal_undo(host, dest), speak=f"Made the spreadsheet with {n} rows.",
                          suggestions=[("Open", "open it"), (_reveal_label(), "show it in finder"), ("Undo", "undo that")])
    spec = a.get("_spec") or prepare_spec(host, a)
    watch = bool(a.get("_watch"))
    starter = None if a.get("_sync") else getattr(host, "start_document_writer", None)
    if callable(starter):
        # The app writes it on a background thread (the model takes a few seconds): live or quietly
        starter(spec, watch, session)
        if watch:
            return ToolResult(f"Writing {spec['title']} now.\nWatch it take shape in the new window.", speak="Okay, watch this.")
        return ToolResult(f"Writing {spec['title']}.\nI'll let you know when it's done.", speak="Okay. I'll let you know when it's ready.")
    # No UI (tests, scripts): write it right here
    try:
        model = model_from_events(spec, list(iter_content(host, spec)))
        dest = finalize_document(host, spec, model)
    except Exception as exc:
        return ToolResult(f"Couldn't create the document: {exc}", ok=False)
    if session is not None:
        session.last_paths, session.last_records = [dest], []
    tips = "Say “add … to it”, or “mark … as done”." if model.get("style") == "check" else "Say “add … to it” to extend it."
    if model.get("style") in ("prose", "table"):
        tips = "Open it to fill in the details."
    return ToolResult(
        f"Created {dest.name}\n{summary_line(dest, model)} {tips}",
        undo=removal_undo(host, dest),
        speak=f"Created {model['title']}.",
        suggestions=[("Open", "open it"), (_reveal_label(), "show it in finder"), ("Undo", "undo that")],
    )


# ============================================================================ editing documents the agent made
def _target_doc(host: Any, a: Dict[str, Any], session: Any) -> Tuple[Optional[Dict[str, Any]], str]:
    reg = DocRegistry(host.store)
    if a.get("path"):  # already resolved (e.g. "what would you like to change in X?")
        d = reg.get(Path(str(a["path"])))
        if d is not None and Path(d["path"]).exists():
            return d, ""
        return None, f"{Path(str(a['path'])).name} isn't a document I made, so I can't edit its items."
    target = normalize(str(a.get("target") or ""))
    target = re.sub(r"\b(?:the|my|this|that|it|list|document|doc|file)\b", " ", target).strip()
    if not target:
        for p in list(getattr(session, "last_paths", None) or []):
            d = reg.get(Path(p))
            if d and Path(d["path"]).exists():
                return d, ""
        recent = reg.recent(1)
        if recent:
            return recent[0], ""
        return None, "There's no document of mine to edit yet. Try: create a checklist for moving house."
    best, best_score = None, 0.0
    import difflib

    for d in reg.recent(50):
        hay = normalize(d["title"] + " " + d["kind"] + " " + d.get("purpose", ""))
        words = target.split()
        hit = sum(1 for w in words if w in hay or w.rstrip("s") in hay)
        score = hit / max(1, len(words)) + difflib.SequenceMatcher(None, target, normalize(d["title"])).ratio() * 0.3
        if score > best_score:
            best, best_score = d, score
    if best is None or best_score < 0.5:
        return None, f"I couldn't find a document of mine called “{a.get('target')}”."
    return best, ""


def _find_item(model: Dict[str, Any], text: str) -> Optional[Tuple[int, int]]:
    import difflib

    want = normalize(text)
    best, best_score = None, 0.0
    for si, sec in enumerate(model.get("sections", [])):
        for ii, it in enumerate(sec["items"]):
            have = normalize(it["text"])
            if want == have:
                return si, ii
            score = difflib.SequenceMatcher(None, want, have).ratio()
            if want and (want in have.split() or re.search(rf"\b{re.escape(want)}\b", have)):
                score = max(score, 0.9)
            if score > best_score:
                best, best_score = (si, ii), score
    return best if best_score >= 0.6 else None


def _save_doc(host: Any, doc: Dict[str, Any], model: Dict[str, Any]) -> Tuple[Path, Optional[Path]]:
    path = Path(doc["path"])
    from dropsort.agent.tools_edit import make_backup

    backup = make_backup(path) if path.exists() else None
    write_document(path, model)
    DocRegistry(host.store).put(path, doc["kind"], doc["title"], doc.get("purpose", ""), model)
    notify = getattr(host, "on_agent_doc_saved", None)
    if callable(notify):
        notify(path, model)  # the document may be open on screen: show the change there
    return path, backup


def _undo_restore(host: Any, doc: Dict[str, Any], old_model: Dict[str, Any], backup: Optional[Path]):
    def undo() -> str:
        path = Path(doc["path"])
        if backup is not None and backup.exists():
            shutil.copy2(backup, path)
        else:
            write_document(path, old_model)
        DocRegistry(host.store).put(path, doc["kind"], doc["title"], doc.get("purpose", ""), old_model)
        notify = getattr(host, "on_agent_doc_saved", None)
        if callable(notify):
            notify(path, old_model)
        return f"Restored {path.name}."

    return undo


def run_doc_add(host: Any, intent: AgentIntent, session: Any) -> ToolResult:
    a = intent.args or {}
    doc, err = _target_doc(host, a, session)
    if doc is None:
        return ToolResult(err, ok=False)
    model = doc["model"]
    if "sections" not in model:
        return ToolResult(f"{Path(doc['path']).name} isn't a list. Open it to edit.", ok=False)
    items = [i.strip(" .") for i in re.split(r",\s*|\s+and\s+", str(a.get("item") or "")) if i.strip(" .")]
    if not items:
        return ToolResult("What should I add?", ok=False)
    old = json.loads(json.dumps(model))
    sec_name = normalize(str(a.get("section") or ""))
    sec = next((s for s in model["sections"] if sec_name and sec_name in normalize(s["heading"])), None) or model["sections"][-1]
    added = []
    for it in items:
        text = it[:1].upper() + it[1:]
        if _find_item(model, text) is not None and normalize(model["sections"][_find_item(model, text)[0]]["items"][_find_item(model, text)[1]]["text"]) == normalize(text):
            continue
        sec["items"].append({"text": text, "done": False})
        added.append(text)
        remember_item(host, learn_key(doc["kind"], doc.get("purpose", "") or doc["title"]), text, added=True)
    if not added:
        return ToolResult("That's already on the list.")
    path, backup = _save_doc(host, doc, model)
    if session is not None:
        session.last_paths, session.last_records = [path], []
    what = added[0] if len(added) == 1 else f"{len(added)} items"
    return ToolResult(f"Added {what} to {path.name}" + (f" under {sec['heading']}" if len(model['sections']) > 1 else "") + ".\nI'll include it next time too.",
                      undo=_undo_restore(host, doc, old, backup), suggestions=[("Undo", "undo that"), ("Open", "open it")])


def preview_doc_remove(host: Any, intent: AgentIntent, session: Any) -> Tuple[str, List[Any]]:
    a = intent.args
    doc, err = _target_doc(host, a, session)
    if doc is None:
        a["_error"] = err
        return "", []
    loc = _find_item(doc["model"], str(a.get("item") or ""))
    if loc is None:
        a["_error"] = f"I couldn't find “{a.get('item')}” in {Path(doc['path']).name}."
        return "", []
    text = doc["model"]["sections"][loc[0]]["items"][loc[1]]["text"]
    a["_doc_path"], a["_loc"] = doc["path"], loc
    return f"Remove “{text}” from {Path(doc['path']).name}?", [Path(doc["path"])]


def run_doc_remove(host: Any, intent: AgentIntent, session: Any) -> ToolResult:
    a = intent.args or {}
    if a.get("_error"):
        return ToolResult(str(a["_error"]), ok=False)
    doc = DocRegistry(host.store).get(Path(a["_doc_path"])) if a.get("_doc_path") else None
    if doc is None:
        doc, err = _target_doc(host, a, session)
        if doc is None:
            return ToolResult(err, ok=False)
    model = doc["model"]
    loc = _find_item(model, str(a.get("item") or ""))
    if loc is None:
        return ToolResult(f"“{a.get('item')}” isn't in {Path(doc['path']).name} any more.", ok=False)
    old = json.loads(json.dumps(model))
    text = model["sections"][loc[0]]["items"].pop(loc[1])["text"]
    model["sections"] = [s for s in model["sections"] if s["items"]]
    remember_item(host, learn_key(doc["kind"], doc.get("purpose", "") or doc["title"]), text, added=False)
    path, backup = _save_doc(host, doc, model)
    return ToolResult(f"Removed “{text}” from {path.name}.\nI'll leave it out next time.",
                      undo=_undo_restore(host, doc, old, backup), suggestions=[("Undo", "undo that"), ("Open", "open it")])


def run_doc_check(host: Any, intent: AgentIntent, session: Any) -> ToolResult:
    a = intent.args or {}
    doc, err = _target_doc(host, a, session)
    if doc is None:
        return ToolResult(err, ok=False)
    model = doc["model"]
    if model.get("style") != "check":
        return ToolResult(f"{Path(doc['path']).name} doesn't have checkboxes.", ok=False)
    done = bool(a.get("done", True))
    names = [i.strip(" .") for i in re.split(r",\s*|\s+and\s+", str(a.get("item") or "")) if i.strip(" .")]
    if names and normalize(names[0]) in ("everything", "all", "all items", "all of them"):
        hits = [(si, ii) for si, s in enumerate(model["sections"]) for ii in range(len(s["items"]))]
    else:
        hits = [loc for loc in (_find_item(model, n) for n in names) if loc is not None]
    if not hits:
        return ToolResult(f"I couldn't find “{a.get('item')}” in {Path(doc['path']).name}.", ok=False)
    old = json.loads(json.dumps(model))
    for si, ii in hits:
        model["sections"][si]["items"][ii]["done"] = done
    path, backup = _save_doc(host, doc, model)
    total = _count_items(model)
    done_n = sum(1 for s in model["sections"] for it in s["items"] if it.get("done"))
    first = model["sections"][hits[0][0]]["items"][hits[0][1]]["text"]
    what = first if len(hits) == 1 else f"{len(hits)} items"
    verb = "Checked off" if done else "Unchecked"
    status = "Everything is done." if done_n == total else f"{done_n} of {total} done."
    return ToolResult(f"{verb} {what}.\n{status}", undo=_undo_restore(host, doc, old, backup),
                      speak=f"{verb} {what}. {status}", suggestions=[("Undo", "undo that"), ("Open", "open it")])


# ============================================================================ parsing edits
_DOC_TARGET = r"(?P<target>it|that|this|the list|my list|the checklist|my checklist|the document|the doc|the agenda|the notes|the plan|the to do list|my to do list|the shopping list|the packing list|the [\w ]+? (?:list|checklist|notes|agenda|plan|document|doc))"


def parse_doc_edit(cmd: str, raw: str = "") -> Optional[AgentIntent]:
    m = re.match(rf"^(?:add|put|include|append|also add)\s+(?P<item>.+?)\s+(?:to|on|onto|in|into)\s+{_DOC_TARGET}(?:\s+under\s+(?P<section>.+))?$", cmd)
    if m:
        if re.search(r"\b(?:section|heading|chapter|paragraph|part)\b", m.group("item")):
            # "add a section about testing to it": a rewrite of the document, not one more list item
            return AgentIntent("doc_change", args={"target": m.group("target"), "instruction": restore_case(raw, cmd)})
        return AgentIntent("doc_add_item", args={"item": restore_case(raw, m.group("item")), "target": m.group("target"), "section": m.group("section") or ""})
    # "add React" on its own: an item for the document in front of us (checked by the tool)
    m = re.match(r"^(?:add|also add|include|and add)\s+(?P<item>(?!(?:a |an |the )?(?:rule|shortcut|alias|folder|watch|section|heading|paragraph|chapter)\b).+)$", cmd)
    if m and not re.search(r"\s(?:to|into|in|on|onto)\s", m.group("item")):
        return AgentIntent("doc_add_item", args={"item": restore_case(raw, m.group("item")), "target": "", "section": ""})
    m = re.match(rf"^(?:remove|delete|take|drop|cross out|scratch)\s+(?P<item>.+?)\s+(?:from|off|out of)\s+{_DOC_TARGET}$", cmd)
    if m:
        return AgentIntent("doc_remove_item", args={"item": m.group("item"), "target": m.group("target")})
    m = re.match(rf"^(?:mark|set)\s+(?P<item>.+?)\s+(?:as\s+)?(?P<state>done|complete|completed|finished|packed|bought|ticked|not done|undone|incomplete|unfinished)(?:\s+(?:on|in)\s+{_DOC_TARGET})?$", cmd) or re.match(
        rf"^(?P<state>check off|tick off|tick|cross off|uncheck|untick)\s+(?P<item>.+?)(?:\s+(?:on|in|from)\s+{_DOC_TARGET})?$", cmd
    )
    if m:
        state = m.group("state")
        done = not re.match(r"^(?:not done|undone|incomplete|unfinished|uncheck|untick)$", state)
        return AgentIntent("doc_check_item", args={"item": m.group("item"), "done": done, "target": m.groupdict().get("target") or ""})
    return None


HANDLERS_DOCS = {
    "create_document": run_create_document,
    "doc_add_item": run_doc_add,
    "doc_remove_item": run_doc_remove,
    "doc_check_item": run_doc_check,
}
PREVIEWS_DOCS = {"create_document": preview_create, "doc_remove_item": preview_doc_remove}
