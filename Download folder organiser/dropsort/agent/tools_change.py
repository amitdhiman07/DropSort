"""Changing a document by conversation.

"drop, I want to make a change in it" -> "What would you like to change in development.docx?"
-> "add a section about testing" -> "Update development.docx? 1 section and 4 items added." -> "yes"

* Simple changes go to the tools that already do them safely: add / remove / tick items, rename,
  find & replace, spreadsheet edits.
* Sunny-made docs and editable text/code/docx files can be rewritten by the local AI from an
  instruction; Sunny says what will change and asks before applying. A backup is kept; "undo" works.
* "Edit together" opens the document in Sunny's shared page so you can type in it yourself.
* If the file is open in Word, Sunny says so: saving in Word would overwrite the change.
"""

from __future__ import annotations

import json
import os
import re
import urllib.request
import zipfile
from pathlib import Path
from typing import Any, Dict, List, Optional, Tuple

from dropsort.agent.rules_nlu import AgentIntent, normalize, restore_case
from dropsort.agent.tools import ToolResult, agent_doc_paths, find_files_to_open

_TARGET = r"(?P<target>it|that|this|the doc|the document|the file|this file|that file|this document|that document|the checklist|the list|the notes|the letter|the plan|the report|the agenda|[\w .&'-]+?)"
_CHANGE_NOUN = r"(?:a\s+|some\s+|few\s+|a few\s+|one\s+)?(?:small\s+|quick\s+|little\s+|couple of\s+)?(?:changes?|edits?|updates?|modifications?|tweaks?|corrections?)"

# Instruction rewrites are allowed for these suffixes (PDF/images stay unsupported).
FILE_REVISE_SUFFIXES = frozenset(
    {
        ".txt",
        ".md",
        ".markdown",
        ".csv",
        ".tsv",
        ".json",
        ".py",
        ".js",
        ".jsx",
        ".ts",
        ".tsx",
        ".html",
        ".htm",
        ".css",
        ".scss",
        ".yaml",
        ".yml",
        ".toml",
        ".ini",
        ".cfg",
        ".conf",
        ".sh",
        ".rb",
        ".go",
        ".rs",
        ".java",
        ".kt",
        ".swift",
        ".c",
        ".h",
        ".cpp",
        ".hpp",
        ".xml",
        ".sql",
        ".r",
        ".docx",
    }
)
FILE_REVISE_MAX_CHARS = 120_000
_QUALITY = (
    r"(?:shorter|longer|more \w+|less \w+|simpler|clearer|friendlier|formal|casual|"
    r"professional|concise|detailed|polite|funnier|better|nicer|tighter)"
)


def is_file_revisable(path: Path) -> bool:
    return path.suffix.lower() in FILE_REVISE_SUFFIXES


def parse_change(cmd: str, raw: str = "") -> Optional[AgentIntent]:
    """Requests to change a document, with or without saying what the change is."""
    # "edit it and add a food section": the change said in the same breath
    m = re.match(
        rf"^(?:edit|change|update|revise)\s+(?:it|that|this|the doc|the document)\s+"
        rf"(?:and|to|so that|so)\s+(?P<instr>.+)$",
        cmd,
    )
    if m:
        return AgentIntent("doc_change", args={"target": "it", "instruction": restore_case(raw, m.group("instr"))})
    if re.match(
        r"^(?:edit it with you|edit (?:it )?together|let me edit(?: it)?|i ll edit it|i will edit it|open (?:it )?in sunny|"
        r"open the editor|edit it here|open it for editing|let me type(?: in it)?|i want to type in it)$",
        cmd,
    ):
        return AgentIntent("doc_open_editor", args={"target": "it"})

    # "edit the readme to add install steps" / "revise notes.md so the intro is clearer"
    # Avoid bare "change X to Y" (find & replace). Prefer edit/revise/fix/improve/update.
    m = re.match(
        rf"^(?:edit|revise|fix|improve|update|rewrite)\s+(?:the\s+|my\s+|a\s+)?"
        rf"(?P<target>[\w .&'_-]+?(?:\.\w{{1,8}})?)\s+"
        rf"(?:to|so that|so|and|:)\s+(?P<instr>.+)$",
        cmd,
    )
    if m:
        target = m.group("target").strip()
        if not re.search(r"\b(?:to|with|into)\b", target):
            return AgentIntent(
                "doc_change",
                args={
                    "target": target,
                    "instruction": restore_case(raw, m.group("instr")),
                },
            )

    # "in the readme, make the intro clearer" / "in notes.txt fix the typos"
    # normalize() strips commas, so allow plain whitespace after the target too
    m = re.match(
        rf"^(?:in|inside|within)\s+(?:the\s+|my\s+)?"
        rf"(?P<target>[\w.&'_-]+(?:\.\w{{1,8}})?|[\w .&'_-]{{2,40}}?)\s+"
        rf"(?P<instr>(?:make|fix|add|remove|rewrite|shorten|expand|update|change|tidy|clean|proofread|polish|improve).+)$",
        cmd,
    )
    if m:
        return AgentIntent(
            "doc_change",
            args={
                "target": m.group("target").strip(),
                "instruction": restore_case(raw, m.group("instr")),
            },
        )

    # "make the readme shorter"
    m = re.match(
        rf"^make\s+(?:the\s+|my\s+|this\s+|that\s+)?"
        rf"(?P<target>[\w .&'_-]+?(?:\.\w{{1,8}})?)\s+"
        rf"(?:a bit\s+|a little\s+|much\s+|more\s+|less\s+)?{_QUALITY}\b.*$",
        cmd,
    )
    if m:
        target = m.group("target").strip()
        if target not in ("it", "this", "that") and not re.fullmatch(
            r"(?:doc|document|letter|list|notes|file)", target
        ):
            return AgentIntent(
                "doc_change",
                args={"target": target, "instruction": restore_case(raw, cmd)},
            )

    m = re.match(
        rf"^(?:i want to|i d like to|i would like to|i need to|let me|can i|could i|let s|help me|i wanna|i want)?\s*"
        rf"(?:make|do|add|have)?\s*{_CHANGE_NOUN}\s+(?:in|to|on|for)\s+{_TARGET}(?:\s+(?:please|now|for me))*$",
        cmd,
    ) or re.match(
        rf"^(?:i want to|i d like to|i would like to|i need to|let me|can i|can you|could you|help me|please)?\s*"
        rf"(?:edit|change|update|modify|revise|fix|improve|work on)\s+{_TARGET}(?:\s+(?:please|now|a bit|a little|for me|with me))*$",
        cmd,
    )
    if m:
        target = m.group("target").strip()
        if re.search(r"\b(?:to|with|into)\b", target):  # "change Acme to Acme Corp": find & replace, not this
            return None
        return AgentIntent("doc_change", args={"target": target, "instruction": ""})
    if re.match(
        r"^make\s+(?:it|this|that|the doc|the document|the letter|the list|the notes)\s+"
        rf"(?:a bit\s+|a little\s+|much\s+|more\s+|less\s+)?{_QUALITY}\b",
        cmd,
    ) or re.match(
        r"^(?:rewrite|rephrase|reword|shorten|lengthen|expand|simplify|tidy up|clean up|proofread|polish|translate)\s+"
        r"(?:it|this|that|the doc|the document|the letter|the notes|the intro|the introduction|the ending|the conclusion|the first|the last|the opening)",
        cmd,
    ) or re.match(
        r"^add\s+(?:a\s+|another\s+|one more\s+)?(?:new\s+)?(?:section|heading|part|paragraph|chapter)\b",
        cmd,
    ):
        return AgentIntent("doc_change", args={"target": "it", "instruction": restore_case(raw, cmd)})
    return None


# ---------------------------------------------------------------------------- which file
def resolve_target(host: Any, a: Dict[str, Any], session: Any) -> Tuple[Optional[Path], str]:
    target = normalize(str(a.get("target") or "it"))
    pronoun = re.fullmatch(r"(?:it|that|this|the doc|the document|the file|this file|that file|this document|that document|"
                           r"the checklist|the list|the notes|the letter|the plan|the report|the agenda)", target)
    if a.get("path"):
        p = Path(str(a["path"]))
        return (p, "") if p.exists() else (None, f"{p.name} isn't there any more.")
    if pronoun:
        recent = [Path(p) for p in (getattr(session, "last_paths", None) or [])]
        recent += [Path(r.dest_path) for r in (getattr(session, "last_records", None) or [])]
        recent = [p for p in recent if p.exists()]
        if not recent:
            made = [p for p in agent_doc_paths(host) if p.exists()]
            if made:
                return made[0], ""
            return None, "Which document? Open or find it first, for example “open development”."
        return recent[0], ""
    ranked = find_files_to_open(host, target, "", 0, session)
    named = [p for p, _r, q in ranked if q >= 2]
    if not named:
        return None, f"I couldn't find a document called “{a.get('target')}”."
    return named[0], ""


def open_in_word(path: Path) -> bool:
    """Word keeps a lock file next to an open document ("~$velopment.docx")."""
    n = path.name
    return any((path.parent / cand).exists() for cand in ("~$" + n[2:], "~$" + n[1:], "~$" + n)) if n else False


def _registry_doc(host: Any, path: Path) -> Optional[Dict[str, Any]]:
    try:
        from dropsort.agent.tools_docs import DocRegistry

        return DocRegistry(host.store).get(path)
    except Exception:
        return None


def change_question(host: Any, a: Dict[str, Any], session: Any) -> Optional[Tuple[str, str, List[Tuple[str, str]]]]:
    if a.get("instruction"):
        return None
    path = Path(a["path"])
    made = _registry_doc(host, path) is not None
    q = f"What would you like to change in {path.name}?\n"
    if made:
        q += "Tell me in your own words, like “add a section about testing” or “remove the last item”, or edit it together with me."
        chips = [("Edit Together", "edit it with you"), ("Make It Shorter", "make it shorter")]
    elif is_file_revisable(path):
        q += "Tell me in your own words, like “make the intro clearer” or “add install steps”, or replace one word with another."
        chips = [("Make It Shorter", "make it shorter"), ("Proofread It", "proofread it")]
    elif path.suffix.lower() in (".csv", ".tsv", ".xlsx", ".xls"):
        q += "For example: sort it by date, remove duplicate rows, or rename a column."
        chips = [("Remove Duplicates", "remove duplicate rows from it")]
    else:
        q += "For example: rename it, or replace one word with another."
        chips = []
    if open_in_word(path):
        q += "\nIt's open in Word: close it there first, or saving in Word will undo my change."
    return ("instruction", q, chips)


# ---------------------------------------------------------------------------- routing the change
_DOC_EDIT_ACTIONS = {"doc_add_item", "doc_remove_item", "doc_check_item"}
_FILE_EDIT_ACTIONS = {"rename_file", "edit_replace", "sheet_sort", "sheet_dedupe", "sheet_delete_column", "sheet_rename_column",
                      "sheet_filter", "sheet_convert", "trash_files"}


def route_change(host: Any, a: Dict[str, Any], session: Any, categories=(), aliases=None) -> AgentIntent:
    """Turn 'what to change' into the intent that does it, aimed at this document."""
    from dropsort.agent import rules_nlu

    path = Path(a["path"])
    if session is not None:
        session.last_paths, session.last_records = [path], []
    instr = str(a.get("instruction") or "").strip()
    sub = rules_nlu.parse(instr, require_wake_word=False, categories=categories, aliases=aliases)
    if sub.action == "doc_add_item" and re.search(r"\b(?:section|heading|part|paragraph|chapter)\b", normalize(sub.args.get("item", ""))):
        sub = AgentIntent("unknown")  # "add a section about testing" is a rewrite, not one list item
    if sub.action in _DOC_EDIT_ACTIONS:
        sub.args["target"] = ""
        sub.args["path"] = str(path)
        return sub
    if sub.action in _FILE_EDIT_ACTIONS:
        sub.args.pop("query", None) if sub.action != "trash_files" else None
        if sub.action == "trash_files":
            sub.args = {"refers_last": True}
        return sub
    if sub.action == "doc_open_editor":
        return sub
    if _registry_doc(host, path) is not None:
        return AgentIntent("doc_revise", args={"path": str(path), "instruction": instr})
    if is_file_revisable(path):
        return AgentIntent("file_revise", args={"path": str(path), "instruction": instr})
    return AgentIntent("doc_change_unsupported", args={"path": str(path), "instruction": instr})


# ---------------------------------------------------------------------------- AI rewrite
def _as_lines(model: Dict[str, Any]) -> str:
    if model.get("paragraphs"):
        return "\n\n".join(model["paragraphs"])
    out = []
    for sec in model.get("sections", []):
        out.append(f"## {sec['heading']}")
        out += [f"- [{'x' if it.get('done') else ' '}] {it['text']}" if model.get("style") == "check" else f"- {it['text']}" for it in sec["items"]]
    return "\n".join(out)


def _parse_revision(text: str, old: Dict[str, Any]) -> Dict[str, Any]:
    from dropsort.agent.tools_docs import _HEADING, _ITEM, _clean_item

    model = {k: old.get(k) for k in ("title", "kind", "style", "subtitle")}
    lines = [ln.rstrip() for ln in (text or "").strip().splitlines()]
    if old.get("style") == "prose":
        paras, cur = [], []
        for ln in lines:
            if not ln.strip():
                if cur:
                    paras.append(" ".join(cur))
                    cur = []
            elif not ln.lstrip().startswith("#"):
                cur.append(ln.strip())
        if cur:
            paras.append(" ".join(cur))
        model["paragraphs"] = [p for p in paras if p]
        return model
    old_done = {normalize(it["text"]): it.get("done", False) for s in old.get("sections", []) for it in s["items"]}
    sections: List[Dict[str, Any]] = []
    for ln in lines:
        m_head = _HEADING.match(ln)
        m_item = None if m_head and not re.match(r"^\s*[-*•]\s", ln) else _ITEM.match(ln)
        if m_item:
            raw_item = m_item.group("t")
            done = bool(re.match(r"^\[[xX]\]", raw_item.strip()))
            text = _clean_item(raw_item)
            if text:
                if not sections:
                    sections.append({"heading": "Items", "items": []})
                sections[-1]["items"].append({"text": text, "done": done or old_done.get(normalize(text), False)})
        elif m_head:
            sections.append({"heading": _clean_item(next(g for g in m_head.groups() if g)).rstrip(":"), "items": []})
    model["sections"] = [s for s in sections if s["items"]]
    return model


def revise_with_ai(host: Any, model: Dict[str, Any], instruction: str) -> Optional[Dict[str, Any]]:
    from dropsort.agent.tools_docs import KINDS, _ai

    url, llm = _ai(host)
    if not url:
        return None
    label = KINDS.get(model.get("kind") or "notes", {}).get("label", "document").lower()
    shape = ("plain paragraphs separated by a blank line" if model.get("style") == "prose"
             else "'## Section' lines and '- item' lines" + (" ('- [x] item' for done items)" if model.get("style") == "check" else ""))
    prompt = (
        f"Here is a {label} titled \"{model.get('title')}\":\n\n{_as_lines(model)}\n\n"
        f"Change it as follows: {instruction}\n"
        f"Return the complete updated document as {shape}, and nothing else. Keep everything the change doesn't affect. No emoji."
    )
    from dropsort.agent.learned import with_learned

    prompt = with_learned(host, f"{model.get('title') or ''} {instruction}", prompt)
    payload = {"model": llm, "prompt": prompt, "stream": False, "think": False, "keep_alive": "10m", "options": {"temperature": 0.2, "num_predict": 1200}}
    try:
        req = urllib.request.Request(url + "/api/generate", data=json.dumps(payload).encode("utf-8"),
                                     headers={"Content-Type": "application/json"}, method="POST")
        with urllib.request.urlopen(req, timeout=90) as resp:
            text = str(json.loads(resp.read().decode("utf-8")).get("response") or "")
    except Exception:
        return None
    new = _parse_revision(text, model)
    return new if (new.get("sections") or new.get("paragraphs")) else None


def describe_change(old: Dict[str, Any], new: Dict[str, Any]) -> str:
    if old.get("style") == "prose":
        o, n = old.get("paragraphs", []), new.get("paragraphs", [])
        changed = sum(1 for a, b in zip(o, n) if a != b) + abs(len(o) - len(n))
        words_o, words_n = sum(len(p.split()) for p in o), sum(len(p.split()) for p in n)
        delta = words_n - words_o
        size = f"{abs(delta)} words {'longer' if delta > 0 else 'shorter'}" if abs(delta) >= 5 else "about the same length"
        return f"{changed} of {max(len(o), len(n))} paragraphs change; {size}."
    o_items = [normalize(it["text"]) for s in old.get("sections", []) for it in s["items"]]
    n_items = [normalize(it["text"]) for s in new.get("sections", []) for it in s["items"]]
    o_secs = {normalize(s["heading"]) for s in old.get("sections", [])}
    n_secs = {normalize(s["heading"]) for s in new.get("sections", [])}
    parts = []
    sa, sr = len(n_secs - o_secs), len(o_secs - n_secs)
    ia, ir = len(set(n_items) - set(o_items)), len(set(o_items) - set(n_items))
    if sa:
        parts.append(f"{sa} {'section' if sa == 1 else 'sections'} added")
    if sr:
        parts.append(f"{sr} {'section' if sr == 1 else 'sections'} removed")
    if ia:
        parts.append(f"{ia} {'item' if ia == 1 else 'items'} added")
    if ir:
        parts.append(f"{ir} {'item' if ir == 1 else 'items'} removed")
    return (", ".join(parts) + ".").capitalize() if parts else ""


def preview_revise(host: Any, intent: AgentIntent, session: Any) -> Tuple[str, List[Any]]:
    a = intent.args
    path = Path(a["path"])
    doc = _registry_doc(host, path)
    if doc is None:
        a["_error"] = f"I can only rewrite documents I made. For {path.name}, I can rename it or replace words."
        return "", []
    new = revise_with_ai(host, doc["model"], str(a.get("instruction") or ""))
    if new is None:
        a["_error"] = ("That kind of change needs the local AI model, and it isn't available right now.\n"
                       "I can still add, remove or tick items, rename it, or replace words.")
        return "", []
    summary = describe_change(doc["model"], new)
    if not summary:
        a["_error"] = "I couldn't see anything to change for that. Try saying it another way."
        return "", []
    a["_new_model"] = new
    q = f"Update {path.name}?\n{summary}"
    if open_in_word(path):
        q += "\nClose it in Word first, or saving there will undo this."
    return q, [path]


def run_revise(host: Any, intent: AgentIntent, session: Any) -> ToolResult:
    from dropsort.agent.tools_docs import _save_doc, _undo_restore

    a = intent.args or {}
    if a.get("_error"):
        return ToolResult(str(a["_error"]), ok=False)
    new = a.get("_new_model")
    path = Path(a["path"])
    doc = _registry_doc(host, path)
    if not new or doc is None:
        return ToolResult("Nothing to apply.", ok=False)
    old = json.loads(json.dumps(doc["model"]))
    saved, backup = _save_doc(host, doc, new)
    if session is not None:
        session.last_paths, session.last_records = [saved], []
    return ToolResult(f"Updated {saved.name}.\n{describe_change(old, new)} Say “undo” to change it back.",
                      undo=_undo_restore(host, doc, old, backup), speak="Done. I've updated it.",
                      suggestions=[("Open", "open it"), ("Edit Together", "edit it with you"), ("Undo", "undo that")])


def run_open_editor(host: Any, intent: AgentIntent, session: Any) -> ToolResult:
    a = intent.args or {}
    path, err = resolve_target(host, a, session)
    if path is None:
        return ToolResult(err, ok=False)
    if _registry_doc(host, path) is None:
        return ToolResult(f"I can only edit documents I made together with you. {path.name} opens in its own app.",
                          suggestions=[("Open", "open it")])
    opener = getattr(host, "open_document_editor", None)
    if not callable(opener):
        return ToolResult("Editing together needs the DropSort window.", ok=False)
    opener(path)
    note = " It's also open in Word: close it there so your edits don't clash." if open_in_word(path) else ""
    return ToolResult(f"Opened {path.name} for editing.\nType in the page, or tell me what to change.{note}", speak="Here it is. Type away.")


_OWN_APP_SUFFIXES = {".pdf", ".png", ".jpg", ".jpeg", ".heic", ".gif", ".webp", ".tif", ".tiff"}


def run_unsupported(host: Any, intent: AgentIntent, session: Any) -> ToolResult:
    path = Path((intent.args or {}).get("path") or "")
    if path.suffix.lower() in _OWN_APP_SUFFIXES and path.exists():
        from dropsort.platform_utils import open_file

        if open_file(path):
            reply = f"Opened {path.name} in its own app. Edit it there."
            return ToolResult(reply, speak=reply, suggestions=[("Open", "open it")])
        reply = f"I couldn't open {path.name}."
        return ToolResult(reply, ok=False, speak=reply)
    return ToolResult(
        f"I can't rewrite {path.name} itself (PDF, images, and most binaries stay in their own apps).\n"
        "I can rewrite text, markdown, code, and Word (.docx), or rename / find-and-replace in many files.",
        suggestions=[("Open", "open it")],
    )


# ---------------------------------------------------------------------------- arbitrary file AI rewrite
def _read_docx_text(path: Path) -> str:
    with zipfile.ZipFile(path) as z:
        xml = z.read("word/document.xml").decode("utf-8")
    # Soft paragraph breaks where Word marks them
    xml = re.sub(r"</w:p>", "\n", xml)
    text = re.sub(r"<[^>]+>", "", xml)
    text = text.replace("\r", "")
    lines = [" ".join(ln.split()) for ln in text.splitlines()]
    return "\n".join(ln for ln in lines if ln).strip() + ("\n" if lines else "")


def _write_docx_prose(path: Path, text: str, title: str = "") -> None:
    from dropsort.agent.tools_docs import write_docx

    paras = [p.strip() for p in re.split(r"\n\s*\n", text.strip()) if p.strip()]
    if not paras:
        paras = [ln.strip() for ln in text.splitlines() if ln.strip()] or [""]
    model = {
        "title": title or path.stem,
        "kind": "document",
        "style": "prose",
        "paragraphs": paras,
    }
    write_docx(path, model)


def read_revisable_text(path: Path) -> Tuple[Optional[str], str]:
    """Return (text, error). error is empty on success."""
    if not path.exists():
        return None, f"{path.name} isn't there any more."
    if not is_file_revisable(path):
        return None, f"I can't rewrite {path.suffix or 'this'} files."
    try:
        size = path.stat().st_size
    except OSError as exc:
        return None, str(exc)[:160]
    if size > FILE_REVISE_MAX_CHARS * 4:  # rough bytes ceiling
        return None, f"{path.name} is too large for me to rewrite safely ({size:,} bytes)."
    try:
        if path.suffix.lower() == ".docx":
            text = _read_docx_text(path)
        else:
            raw = path.read_bytes()
            for enc in ("utf-8", "utf-8-sig", "utf-16", "latin-1"):
                try:
                    text = raw.decode(enc)
                    break
                except UnicodeDecodeError:
                    text = ""
            else:
                return None, f"{path.name} isn't plain text I can read."
            if "\x00" in text[:4000]:
                return None, f"{path.name} looks binary — I won't rewrite it."
    except Exception as exc:
        return None, str(exc)[:160]
    if len(text) > FILE_REVISE_MAX_CHARS:
        return None, (
            f"{path.name} is too long for a full rewrite ({len(text):,} characters). "
            "Try a smaller file, or ask me to replace specific words."
        )
    if not text.strip():
        return None, f"{path.name} is empty."
    return text, ""


def write_revisable_text(path: Path, text: str) -> None:
    if path.suffix.lower() == ".docx":
        _write_docx_prose(path, text, title=path.stem)
        return
    tmp = path.with_name(path.name + ".dropsort-tmp")
    tmp.write_text(text if text.endswith("\n") else text + "\n", encoding="utf-8")
    os.replace(tmp, path)


def _strip_ai_fences(text: str) -> str:
    t = (text or "").strip()
    m = re.match(r"^```(?:\w+)?\s*\n([\s\S]*?)\n```\s*$", t)
    if m:
        return m.group(1).rstrip() + "\n"
    # Leading/trailing fence lines without a clean block
    lines = t.splitlines()
    if lines and lines[0].startswith("```"):
        lines = lines[1:]
    if lines and lines[-1].strip() == "```":
        lines = lines[:-1]
    return "\n".join(lines).rstrip() + "\n"


def revise_file_with_ai(host: Any, path: Path, original: str, instruction: str) -> Optional[str]:
    from dropsort.agent.tools_docs import _ai

    url, llm = _ai(host)
    if not url:
        return None
    kind = path.suffix.lower().lstrip(".") or "text"
    prompt = (
        f"Here is the full contents of {path.name} ({kind} file):\n\n"
        f"----- BEGIN FILE -----\n{original}\n----- END FILE -----\n\n"
        f"Change it as follows: {instruction}\n\n"
        "Return the complete updated file contents only — no explanation, no markdown fences, "
        "no preamble. Keep everything the change doesn't affect."
    )
    from dropsort.agent.learned import with_learned

    prompt = with_learned(host, f"{path.name} {instruction} {original[:400]}", prompt)
    payload = {
        "model": llm,
        "prompt": prompt,
        "stream": False,
        "think": False,
        "keep_alive": "10m",
        "options": {"temperature": 0.2, "num_predict": 4000},
    }
    try:
        req = urllib.request.Request(
            url + "/api/generate",
            data=json.dumps(payload).encode("utf-8"),
            headers={"Content-Type": "application/json"},
            method="POST",
        )
        with urllib.request.urlopen(req, timeout=120) as resp:
            text = str(json.loads(resp.read().decode("utf-8")).get("response") or "")
    except Exception:
        return None
    new = _strip_ai_fences(text)
    return new if new.strip() else None


def describe_text_diff(old: str, new: str) -> str:
    o_lines = old.splitlines()
    n_lines = new.splitlines()
    o_set, n_set = set(o_lines), set(n_lines)
    added = len(n_set - o_set)
    removed = len(o_set - n_set)
    # Count changed positions roughly
    changed = sum(1 for a, b in zip(o_lines, n_lines) if a != b) + abs(len(o_lines) - len(n_lines))
    words_o, words_n = len(old.split()), len(new.split())
    delta = words_n - words_o
    size = (
        f"{abs(delta)} words {'longer' if delta > 0 else 'shorter'}"
        if abs(delta) >= 5
        else "about the same length"
    )
    parts = [f"about {changed} line{'s' if changed != 1 else ''} touched"]
    if added:
        parts.append(f"{added} new")
    if removed:
        parts.append(f"{removed} removed")
    return f"{', '.join(parts)}; {size}."


def _file_revise_undo(path: Path, backup: Path):
    from dropsort.agent.tools_edit import _restore_undo

    return _restore_undo(path, backup)


def preview_file_revise(host: Any, intent: AgentIntent, session: Any) -> Tuple[str, List[Any]]:
    a = intent.args
    path = Path(a["path"])
    if not is_file_revisable(path):
        a["_error"] = f"I can't rewrite {path.name}."
        return "", []
    original, err = read_revisable_text(path)
    if original is None:
        a["_error"] = err
        return "", []
    new = revise_file_with_ai(host, path, original, str(a.get("instruction") or ""))
    if new is None:
        a["_error"] = (
            "That kind of change needs the local AI model, and it isn't available right now.\n"
            "I can still rename the file or replace specific words."
        )
        return "", []
    if new.strip() == original.strip():
        a["_error"] = "I couldn't see anything to change for that. Try saying it another way."
        return "", []
    summary = describe_text_diff(original, new)
    try:
        from dropsort.agent.learned import learned_for

        learned_for(host).remember(path.name, path.name, f"{a.get('instruction') or 'change'}. {summary}")
    except Exception:
        pass
    a["_new_text"] = new
    a["_old_text"] = original
    q = f"Update {path.name}?\n{summary}"
    # Show a short peek of the first differing region
    o_lines, n_lines = original.splitlines(), new.splitlines()
    for i, (ol, nl) in enumerate(zip(o_lines, n_lines)):
        if ol != nl:
            peek_old = ol[:100] + ("…" if len(ol) > 100 else "")
            peek_new = nl[:100] + ("…" if len(nl) > 100 else "")
            q += f"\n≈ line {i + 1}: “{peek_old}” → “{peek_new}”"
            break
    else:
        if len(n_lines) != len(o_lines):
            q += f"\n({len(o_lines)} → {len(n_lines)} lines)"
    if open_in_word(path):
        q += "\nClose it in Word first, or saving there will undo this."
    return q, [path]


def run_file_revise(host: Any, intent: AgentIntent, session: Any) -> ToolResult:
    from dropsort.agent.tools_edit import make_backup

    a = intent.args or {}
    if a.get("_error"):
        return ToolResult(str(a["_error"]), ok=False)
    path = Path(a["path"])
    new = a.get("_new_text")
    old = a.get("_old_text")
    if not isinstance(new, str) or not path.exists():
        return ToolResult("Nothing to apply.", ok=False)
    # Re-check the file wasn't swapped under us
    current, err = read_revisable_text(path)
    if current is None:
        return ToolResult(err, ok=False)
    if isinstance(old, str) and current != old:
        return ToolResult(
            f"{path.name} changed since I previewed it. Ask me again so I can re-read it.",
            ok=False,
        )
    backup = make_backup(path)
    try:
        write_revisable_text(path, new)
    except Exception as exc:
        return ToolResult(f"Couldn't write {path.name}: {exc}", ok=False)
    if session is not None:
        session.last_paths, session.last_records = [path], []
    summary = describe_text_diff(old if isinstance(old, str) else "", new)
    return ToolResult(
        f"Updated {path.name}.\n{summary} Say “undo” to change it back.",
        undo=_file_revise_undo(path, backup),
        speak="Done. I've updated it.",
        suggestions=[("Open", "open it"), ("Undo", "undo that")],
    )


HANDLERS_CHANGE = {
    "doc_revise": run_revise,
    "doc_open_editor": run_open_editor,
    "doc_change_unsupported": run_unsupported,
    "file_revise": run_file_revise,
}
PREVIEWS_CHANGE = {"doc_revise": preview_revise, "file_revise": preview_file_revise}
