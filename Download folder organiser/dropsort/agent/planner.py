"""Multi-step requests: turn "find last month's invoices, put them in a spreadsheet and email it to
my accountant" into a short plan of real tool calls, shown to the user before anything runs.

* Fast path (no AI): split on "then / and / after that" when every part is a known command.
* AI path: the local model writes the plan, using only DropSort's tools. Every step is validated
  against the tool registry; one bad step and the whole plan is dropped (nothing half-understood runs).
* Steps pass results along through the conversation context: a search's files become "them" for the
  next step (zip them, put them in a spreadsheet, attach them to an email).
"""

from __future__ import annotations

import json
import re
import urllib.request
from typing import Any, Dict, List, Optional, Sequence, Tuple

from dropsort.agent import rules_nlu
from dropsort.agent.rules_nlu import AgentIntent

MAX_STEPS = 6

_CONNECTOR = re.compile(r"\s*(?:,\s*)?\b(?:and then|then|after that|afterwards|and also|and)\b\s*,?\s*|\s*[;,]\s*")
_ACTION_START = re.compile(
    r"^(?:please\s+)?(?:find|search|look for|get|grab|pull|collect|gather|total|add up|sum|count|make|create|build|put|list|save|export|"
    r"zip|bundle|move|send|email|e mail|mail|draft|write|rename|delete|trash|remove|open|show|sort|organi[sz]e|summari[sz]e|"
    r"pause|resume|undo|check|tell|remind|share|attach|convert|filter|copy|clean|tidy|watch|notify|archive|"
    r"minimize|minimise)\b"
)


def looks_multi_step(text: str) -> bool:
    """Two or more actions joined by and / then / commas."""
    t = rules_nlu.normalize(text)
    _w, t = rules_nlu.split_wake(t, anywhere=True)
    t = rules_nlu.tidy_request(t) if t else t
    parts = [p.strip() for p in _CONNECTOR.split(t or "") if p and p.strip()]
    return sum(1 for p in parts if _ACTION_START.match(p)) >= 2


def rule_steps(text: str, categories: Sequence[str] = (), aliases: Optional[Dict[str, str]] = None) -> Optional[List[AgentIntent]]:
    """Each part understood by the rules ("find invoices and zip them") -> steps, else None."""
    t = rules_nlu.normalize(text)
    _w, t = rules_nlu.split_wake(t, anywhere=True)
    parts = [p.strip() for p in _CONNECTOR.split(t or "") if p and p.strip()]
    if len(parts) < 2 or len(parts) > MAX_STEPS:
        return None
    steps = [rules_nlu.parse(p, categories=categories, aliases=aliases) for p in parts]
    bad = {"unknown", "ignored", "confirm", "cancel", "activate", "teach_alias", "small_talk", "chat"}
    if any(s.action in bad for s in steps):
        return None
    return steps


def _catalog() -> str:
    from dropsort.agent.tools import TOOL_SPECS

    skip = {"help", "trash_refuse", "doc_change_unsupported", "hide_agent", "open_window"}
    lines = []
    for name, spec in sorted(TOOL_SPECS.items()):
        if name in skip:
            continue
        params = ", ".join(spec.params.keys())
        lines.append(f"- {name}({params}): {spec.description}")
    return "\n".join(lines)


PLANNER_PROMPT = (
    "You plan tasks for DropSort, a file assistant on the user's computer. Break the request into 2 to {max} steps, "
    "in order, using ONLY these tools:\n{catalog}\n\n"
    "Steps share results: after a search, the next step can act on those files. To do that, leave its query empty "
    "(bundle_files, trash_files), use create_document with from_results=true for a spreadsheet of them, or draft_email "
    "with attach_results=true to attach them (or the document just created). draft_email never sends.\n"
    "Use period_days for time ranges (last month = 30, last week = 7) or month for a named month.\n"
    "Return only JSON: {{\"steps\": [{{\"tool\": \"...\", \"args\": {{...}}, \"say\": \"short description of the step\"}}]}}"
)


def plan_with_ai(host: Any, text: str, categories: Sequence[str] = (), state: str = "", timeout: float = 60.0) -> Optional[List[AgentIntent]]:
    from dropsort.agent.llm_nlu import _intent_from_call
    from dropsort.agent.tools_docs import _ai

    url, model = _ai(host)
    if not url:
        return None
    prompt = PLANNER_PROMPT.format(max=MAX_STEPS, catalog=_catalog())
    if state:
        prompt += f"\nCurrent state: {state}"
    if categories:
        prompt += "\nExisting folders: " + ", ".join(list(categories)[:30])
    payload = {
        "model": model,
        "messages": [{"role": "system", "content": prompt}, {"role": "user", "content": text.strip()}],
        "stream": False, "format": "json", "think": False, "keep_alive": "30m",
        "options": {"temperature": 0.0, "num_predict": 500, "num_ctx": 8192},  # the tool catalogue must fit, never be cut
    }
    try:
        req = urllib.request.Request(url + "/api/chat", data=json.dumps(payload).encode("utf-8"),
                                     headers={"Content-Type": "application/json"}, method="POST")
        with urllib.request.urlopen(req, timeout=timeout) as resp:
            content = (json.loads(resp.read().decode("utf-8")).get("message") or {}).get("content") or ""
        raw_steps = json.loads(content).get("steps") or []
    except Exception:
        return None
    return validate_plan(raw_steps, categories, _intent_from_call, request=text)


_EMAIL = re.compile(r"[\w.+-]+@[\w-]+(?:\.[\w-]+)+")
_RESULT_USERS = {"bundle_files", "trash_files", "summarize", "share_file", "open_last"}
_FINDERS = {"search", "count_files", "ask_total", "open_file"}
_FORMAT_WORDS = re.compile(r"\b(?:word|docx|markdown|md|text file|txt|plain text|excel|xlsx)\b", re.I)


def _repair(intent: AgentIntent, prev: Optional[AgentIntent], request: str) -> AgentIntent:
    """Correct what models get wrong, using the user's own words. These are safety rules, not style."""
    a = intent.args
    req = request or ""
    if intent.action == "draft_email":
        to = str(a.get("to") or "")
        if "@" in to and to.lower() not in req.lower():
            # never email an address the user didn't say (models invent "accountant@example.com")
            m = re.search(r"\bto\s+(?:my|our|the)\s+([a-z][\w-]*)", req, re.I) or re.search(r"\bto\s+([A-Z][\w-]+)", req)
            a["to"] = ("my " + m.group(1)) if m and re.match(r"\bto\s+(?:my|our|the)", m.group(0), re.I) else (m.group(1) if m else "")
    if intent.action == "pause" and not intent.arg_seconds:
        intent.arg_seconds = rules_nlu.parse_duration_seconds(rules_nlu.normalize(req)) or 0
    if intent.action == "create_document" and a.get("format") and not _FORMAT_WORDS.search(req):
        a.pop("format", None)  # a format only when the user named one
    if intent.action == "trash_files":
        q = str(a.get("query") or "")
        if re.search(r"\b(?:old|older|stale|outdated)\b", req, re.I) or re.search(r"\bold\b", q):
            # "old installers" means older than N days, never "from the last N days"
            if not a.get("older_than_days"):
                a["older_than_days"] = int(a.get("days") or 30)
            a["days"] = 0
            a["query"] = re.sub(r"\b(?:old|older|stale|outdated)\b", " ", q).strip()
            a.pop("_say", None)
    if prev is not None and prev.action in _FINDERS and intent.action in _RESULT_USERS:
        # "find X, then zip/delete them": act on exactly what was found, not a fresh, broader search
        for k in ("query", "file_type", "days", "start", "end", "period_label", "keywords"):
            a.pop(k, None)
        if intent.action == "trash_files":
            a.update(refers_last=True, plural=True)
            a.pop("older_than_days", None)
    if intent.action in _RISKY_LABELS:
        a.pop("_say", None)  # risky steps are described from their real arguments, never the model's wording
    return intent


def validate_plan(raw_steps: Any, categories: Sequence[str], to_intent, request: str = "") -> Optional[List[AgentIntent]]:
    """Every step must be a real tool with usable arguments, or there is no plan."""
    if not isinstance(raw_steps, list) or not 1 <= len(raw_steps) <= MAX_STEPS:
        return None
    steps: List[AgentIntent] = []
    for st in raw_steps:
        if not isinstance(st, dict):
            return None
        args = st.get("args") if isinstance(st.get("args"), dict) else {}
        intent = to_intent(str(st.get("tool") or ""), args, categories)
        if intent is None or intent.action in ("unknown", "ignored", "help"):
            return None
        say = re.sub(r"\s+", " ", str(st.get("say") or "")).strip().rstrip(".")
        if say:
            intent.args["_say"] = say[:80]
        steps.append(_repair(intent, steps[-1] if steps else None, request))
    return steps


# Steps that change or remove things: the plan always describes these from their actual arguments
_RISKY_LABELS = {"trash_files", "trash_duplicates", "move_files", "rename_file", "bundle_files", "edit_replace",
                 "sheet_sort", "sheet_dedupe", "sheet_delete_column", "sheet_filter", "create_rule", "doc_revise",
                 "file_revise", "draft_email"}


def step_label(intent: AgentIntent) -> str:
    """'Find last month's invoices' for the plan shown to the user."""
    a = intent.args or {}
    if a.get("_say"):
        s = str(a["_say"])
        return s[:1].upper() + s[1:]
    q = str(a.get("query") or a.get("file_type") or "").strip()
    period = str(a.get("period_label") or "").strip()
    act = intent.action
    if act == "search":
        return f"Find {q or 'the files'}{' ' + period if period else ''}".strip()
    if act == "create_document" and a.get("from_results"):
        return "Put them in a spreadsheet"
    if act == "create_document":
        return f"Create a {str(a.get('kind') or 'document').replace('todo', 'to-do list')}{' for ' + str(a.get('purpose')) if a.get('purpose') else ''}"
    if act == "draft_email":
        who = str(a.get("to") or "").strip()
        return f"Draft an email{' to ' + who if who else ''}{' with it attached' if a.get('attach_results') else ''} (you press Send)"
    if act == "bundle_files":
        return "Collect them into a zip" if not q else f"Collect {q}{' into a zip' if a.get('zip') else ''}"
    if act == "rename_file":
        return f"Rename {'it' if not q else q} to {a.get('new_name')}"
    if act == "move_files":
        return f"Move {q or 'them'} to {a.get('category') or 'a folder'}"
    if act == "trash_files":
        from dropsort.agent.rules_nlu import file_type_label

        if a.get("refers_last") or a.get("index") is not None:
            return "Move them to the Trash" if a.get("plural") else "Move it to the Trash"
        what = file_type_label(str(a["file_type"])) if a.get("file_type") else (q or "the matching files")
        age = f" older than {a['older_than_days']} days" if a.get("older_than_days") else ""
        return f"Move {what}{age}{' ' + period if period else ''} to the Trash"
    if act == "ask_total":
        return f"Add up the totals{' of ' + q if q else ''}"
    from dropsort.agent.agent import _step_label

    s = _step_label(intent)
    return s[:1].upper() + s[1:]
