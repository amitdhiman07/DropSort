"""Optional local-LLM understanding via Ollama native tool-calling.

Only used when the rules parser can't understand a command and the user allowed
the configured Ollama endpoint. Everything stays on the machine.
"""

from __future__ import annotations

import json
import re
import urllib.request
from typing import Dict, List, Optional, Sequence, Tuple

from dropsort.agent.rules_nlu import AgentIntent, match_destination
from dropsort.agent.tools import TOOL_SPECS, ollama_tool_schemas

SYSTEM_PROMPT = (
    "You are the DropSort desktop folder agent. You control a file organizer that auto-sorts the "
    "user's Downloads into category folders. Map the user's request to exactly ONE tool call. "
    "Use period_days for time ranges (today=1, yesterday=2, last week=7). "
    "Use file_type one of: pdf, screenshot, image, video, audio, archive, installer, spreadsheet, document, presentation. "
    "Questions about folders (how many folders, which folder is biggest, what is inside a folder) use folder_info; "
    "'where is X' or 'which folder has X' use search with the file words as query. "
    "If the request is chit-chat or impossible, call the 'help' tool."
)


def _post_json(url: str, payload: Dict[str, object], timeout: float) -> Dict[str, object]:
    req = urllib.request.Request(
        url,
        data=json.dumps(payload).encode("utf-8"),
        headers={"Content-Type": "application/json"},
        method="POST",
    )
    with urllib.request.urlopen(req, timeout=timeout) as resp:
        return json.loads(resp.read().decode("utf-8"))


def _intent_from_call(name: str, args: Dict[str, object], categories: Sequence[str]) -> Optional[AgentIntent]:
    """Validate a tool call against the registry and convert to an AgentIntent."""
    name = (name or "").strip().lower()
    legacy = {"search": "search", "activate": "activate"}
    if name not in TOOL_SPECS and name not in legacy:
        return None
    args = dict(args or {})

    def _f(key: str) -> float:
        try:
            return max(0.0, float(args.get(key) or 0))
        except (TypeError, ValueError):
            return 0.0

    def _s(key: str) -> str:
        return str(args.get(key) or "").strip()

    if name == "pause":
        mins = int(_f("minutes"))
        return AgentIntent("pause", arg_seconds=mins * 60, reply=_s("reply"), source="llm")
    if name == "search":
        from dropsort.agent.rules_nlu import clean_query

        q = clean_query(_s("query"), _s("file_type")) or _s("query")
        if not q:
            return None
        return AgentIntent(
            "search",
            query=q,
            args={"query": q, "days": _f("period_days"), "file_type": _s("file_type"), "period_label": ""},
            source="llm",
        )
    if name == "recent_activity":
        d = _f("period_days") or 1
        return AgentIntent("recent_activity", args={"days": d, "label": "today" if d <= 1 else f"in the last {int(d)} days"}, source="llm")
    if name == "open_last":
        return AgentIntent("open_last", args={"query": _s("query"), "file_type": _s("file_type"), "reveal": bool(args.get("reveal"))}, source="llm")
    if name == "move_files":
        dest = _s("destination")
        if not dest:
            return None
        cat, sub, existing = match_destination(dest, categories)
        return AgentIntent(
            "move_files",
            args={
                "days": _f("period_days"),
                "period_label": "",
                "file_type": _s("file_type"),
                "query": _s("query"),
                "category": cat,
                "subcategory": sub,
                "existing": existing,
                "use_last_result": bool(args.get("use_last_result")),
            },
            source="llm",
        )
    if name == "create_rule":
        kw, dest = _s("keyword"), _s("destination")
        if not kw or not dest:
            return None
        cat, sub, existing = match_destination(dest, categories)
        return AgentIntent("create_rule", args={"keyword": kw.lower(), "category": cat, "subcategory": sub, "existing": existing}, source="llm")
    if name == "open_file" and not (_s("query") or _s("file_type")):
        return None
    if name in ("ask_total", "summarize", "bundle_files", "trash_files", "rename_file", "open_with", "share_file", "watch_for", "open_file"):
        from dropsort.agent.rules_nlu import APP_NAMES, parse_month_window

        out: Dict[str, object] = {
            "query": _s("query"),
            "file_type": _s("file_type"),
            "days": _f("period_days"),
            "period_label": "",
            "start": "",
            "end": "",
            "older_than_days": int(_f("older_than_days")),
        }
        if _s("month"):
            st, en, lab = parse_month_window("in " + _s("month"))
            out.update(start=st, end=en, period_label=lab)
        if name == "bundle_files":
            out.update(zip=bool(args.get("zip")), name=_s("name"))
        if name == "rename_file":
            if not _s("new_name"):
                return None
            out["new_name"] = _s("new_name")
        if name == "open_with":
            app = _s("app")
            if not app:
                return None
            out["app"] = APP_NAMES.get(app.lower(), app)
        if out["query"] and name not in ("rename_file",):
            from dropsort.agent.rules_nlu import clean_query, parse_file_type

            if not out["file_type"]:
                out["file_type"] = parse_file_type(str(out["query"]))
            out["query"] = clean_query(str(out["query"]), str(out["file_type"]))
        if name == "open_file" and not (out["query"] or out["file_type"]):
            return None
        if name == "trash_files" and not (out["query"] or out["file_type"] or out["older_than_days"]):
            return None  # never let the model trash "everything"
        if name == "ask_total" and not out["query"]:
            out["keywords"] = ["invoice", "receipt", "bill", "statement"]
        return AgentIntent(name, args=out, source="llm")
    if name in ("folder_info", "open_folder"):
        kind = _s("kind") or ("contents" if _s("folder") and name == "folder_info" else "count")
        if name == "open_folder" and not _s("folder"):
            return None
        return AgentIntent(name, args={"kind": kind, "place": _s("folder")}, source="llm")
    if name == "count_files":
        from dropsort.agent.rules_nlu import parse_month_window

        out2: Dict[str, object] = {
            "query": _s("query"), "file_type": _s("file_type"), "days": _f("period_days"),
            "period_label": "", "start": "", "end": "", "category": "", "subcategory": None, "place": "",
        }
        if _s("month"):
            st, en, lab = parse_month_window("in " + _s("month"))
            out2.update(start=st, end=en, period_label=lab)
        if _s("folder"):
            cat, sub, existing = match_destination(_s("folder"), categories)
            if existing:
                out2.update(category=cat, subcategory=sub)
            else:
                out2["place"] = _s("folder")
        return AgentIntent("count_files", args=out2, source="llm")
    return AgentIntent(name, reply=_s("reply"), source="llm")


def parse_with_ollama(
    raw_text: str,
    *,
    url: str,
    model: str,
    categories: Sequence[str] = (),
    state_summary: str = "",
    history: Sequence[Tuple[str, str]] = (),
    timeout: float = 8.0,
) -> Optional[AgentIntent]:
    """Ask local Ollama to pick a tool. Returns None on any failure or invalid answer."""
    messages: List[Dict[str, str]] = [{"role": "system", "content": SYSTEM_PROMPT}]
    ctx = []
    if state_summary:
        ctx.append(f"Current state: {state_summary}")
    if categories:
        ctx.append("Existing folders: " + ", ".join(list(categories)[:40]))
    if ctx:
        messages.append({"role": "system", "content": "\n".join(ctx)})
    for user_msg, agent_reply in list(history)[-3:]:
        messages.append({"role": "user", "content": user_msg})
        messages.append({"role": "assistant", "content": agent_reply})
    messages.append({"role": "user", "content": raw_text.strip()})

    payload = {
        "model": model,
        "messages": messages,
        "tools": ollama_tool_schemas(),
        "stream": False,
        "keep_alive": "10m",
        "options": {"temperature": 0.0},
    }
    try:
        data = _post_json(url.rstrip("/") + "/api/chat", payload, timeout)
    except Exception:
        return None

    msg = data.get("message") if isinstance(data, dict) else None
    if isinstance(msg, dict):
        for call in msg.get("tool_calls") or []:
            fn = (call or {}).get("function") or {}
            fargs = fn.get("arguments") or {}
            if isinstance(fargs, str):
                try:
                    fargs = json.loads(fargs)
                except Exception:
                    fargs = {}
            intent = _intent_from_call(str(fn.get("name") or ""), fargs, categories)
            if intent is not None:
                return intent
        content = str(msg.get("content") or "")
    else:
        # Older /api/generate style or models without tool support that answer in JSON
        content = str(data.get("response") or "") if isinstance(data, dict) else ""

    try:
        parsed = json.loads(content or "{}")
    except Exception:
        return None
    if not isinstance(parsed, dict):
        return None
    action = str(parsed.get("action") or parsed.get("tool") or "")
    args = parsed.get("arguments") if isinstance(parsed.get("arguments"), dict) else parsed
    intent = _intent_from_call(action, dict(args), categories)
    if intent is not None and action == "search" and not intent.query:
        return None
    return intent


def summarize_with_ollama(text: str, filename: str, *, url: str, model: str, timeout: float = 25.0) -> Optional[str]:
    """2–3 sentence summary of a document's text using local Ollama; None on failure."""
    prompt = (
        "Summarize this document for a busy person in at most 3 short sentences. "
        "Mention what it is, who it involves, key amounts and dates. No preamble.\n\n"
        f"File name: {filename}\n\n{text[:6000]}"
    )
    payload = {"model": model, "prompt": prompt, "stream": False, "keep_alive": "10m", "options": {"temperature": 0.2}}
    try:
        data = _post_json(url.rstrip("/") + "/api/generate", payload, timeout)
    except Exception:
        return None
    out = str(data.get("response") or "").strip() if isinstance(data, dict) else ""
    return out or None


def converse_with_ollama(
    text: str,
    *,
    facts: str = "",
    history: Sequence[Tuple[str, str]] = (),
    url: str,
    model: str,
    timeout: float = 12.0,
) -> Optional[str]:
    """ONE short natural sentence responding to off-script requests. The app adds a real offer itself,
    so the model never gets to describe (or invent) DropSort's abilities."""
    past = "\n".join(f"User: {u}\nDropSort: {a}" for u, a in list(history)[-2:])
    prompt = (
        "You are DropSort, a friendly assistant that organizes files on the user's computer. "
        "Respond to the user with ONE short, warm sentence (under 14 words) in plain text. "
        "Do not offer help, do not suggest anything, do not ask questions. No emoji, no exclamation marks. "
        "Never say 'I'm not capable' or 'as an AI'. Never invent facts.\n"
        "Examples:\n"
        "User: what's the weather like\nDropSort: I can't check the weather from here.\n"
        "User: tell me a joke\nDropSort: Jokes aren't really my strong suit.\n"
        "User: order me a pizza\nDropSort: Ordering food is outside what I do.\n"
        "User: do you like your job\nDropSort: I do, tidy folders make me happy.\n"
        "User: you're slow\nDropSort: Sorry about that, I'll keep it quick.\n\n"
        f"{past}\nUser: {text}\nDropSort:"
    )
    payload = {"model": model, "prompt": prompt, "stream": False, "keep_alive": "10m", "options": {"temperature": 0.3, "num_predict": 40}}
    try:
        data = _post_json(url.rstrip("/") + "/api/generate", payload, timeout)
    except Exception:
        return None
    out = str(data.get("response") or "").strip() if isinstance(data, dict) else ""
    return tidy_chat_sentence(out)


def tidy_chat_sentence(out: str) -> Optional[str]:
    """Keep only the first sentence, drop any offer the model slipped in, soften stock phrasing."""
    out = out.split("\nUser:")[0].strip().strip('"').replace("!", ".")
    out = re.split(r"(?<=[.?])\s", out, maxsplit=1)[0].strip()
    out = re.sub(r",?\s+(?:but|though|however)\s+I\s+(?:can|could)\b.*$", ".", out, flags=re.I)
    out = re.sub(r"^(?:I'?m|I am) not (?:capable of|able to|designed to|programmed to)\b.*$", "That's outside what I do.", out, flags=re.I)
    out = re.sub(r"\bAs an AI[^,.]*[,.]\s*", "", out, flags=re.I).strip()
    if not out or re.match(r"^(?:I can(?!'t|not| ?not\b)|I could|Would you|Do you|Shall I|Let me)\b", out, flags=re.I) or len(out) > 140:
        return None
    if not out.endswith((".", "?")):
        out += "."
    return out[:1].upper() + out[1:]
