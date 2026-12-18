"""Agent tool registry: every capability the DropSort agent can perform.

Each tool has a JSON-schema (for Ollama tool-calling), a ``risky`` flag (risky tools
ask for confirmation first) and a handler that runs against the host window,
reusing DropSort's existing organizer / storage / UI methods.
"""

from __future__ import annotations

import re
from collections import Counter
from dataclasses import dataclass, field
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import TYPE_CHECKING, Any, Callable, Dict, List, Optional, Tuple

from dropsort.agent.rules_nlu import FILE_TYPES, HELP_TEXT, AgentIntent, file_type_label, normalize

if TYPE_CHECKING:  # pragma: no cover
    from dropsort.storage import MoveRecord


@dataclass
class ToolResult:
    reply: str
    records: List["MoveRecord"] = field(default_factory=list)  # remembered for "open it" / "move those"
    undo: Optional[Callable[[], str]] = None  # agent-level undo for this action ("undo that")
    speak: Optional[str] = None  # text for TTS; None = read the reply, "" = stay silent
    ok: bool = True
    suggestions: List[Tuple[str, str]] = field(default_factory=list)  # (button label, command) follow-ups


@dataclass
class ToolSpec:
    name: str
    description: str
    params: Dict[str, Dict[str, Any]] = field(default_factory=dict)
    required: Tuple[str, ...] = ()
    risky: bool = False
    always_confirm: bool = False  # ask even when "Ask before moving files" is off (e.g. trash)


_P_DAYS = {"period_days": {"type": "number", "description": "Look-back window in days (today=1, last week=7). 0 = all time."}}
_P_TYPE = {"file_type": {"type": "string", "enum": list(FILE_TYPES.keys()), "description": "Kind of file"}}
_P_MONTH = {"month": {"type": "string", "description": "Calendar month name, e.g. 'November'"}}

TOOL_SPECS: Dict[str, ToolSpec] = {
    s.name: s
    for s in (
        ToolSpec("pause", "Pause auto-sorting, optionally for N minutes.", {"minutes": {"type": "integer", "description": "0 = until resumed"}}),
        ToolSpec("resume", "Resume auto-sorting of the watched folders."),
        ToolSpec("organize", "Sort all pending files right now."),
        ToolSpec("ai_organize", "Run a deep AI reorganization of the watched folder."),
        ToolSpec("undo", "Undo the most recent action or move."),
        ToolSpec("status", "Report whether auto-sort is running and how many files are pending."),
        ToolSpec("open_window", "Open the main DropSort window."),
        ToolSpec("hide_agent", "Collapse the floating agent."),
        ToolSpec("help", "Explain what the agent can do."),
        ToolSpec(
            "search",
            "Find previously sorted files by name, content, or tags.",
            {"query": {"type": "string"}, **_P_DAYS, **_P_TYPE},
            ("query",),
        ),
        ToolSpec("recent_activity", "Summarize what was sorted in a time window.", dict(_P_DAYS)),
        ToolSpec(
            "open_last",
            "Open (or reveal in Finder/Explorer) the most recent sorted file, optionally matching a query or type.",
            {"query": {"type": "string"}, **_P_TYPE, "reveal": {"type": "boolean"}},
        ),
        ToolSpec(
            "move_files",
            "Move already-sorted files matching filters into a destination folder/category.",
            {
                "query": {"type": "string", "description": "Name/content keywords, may be empty"},
                **_P_DAYS,
                **_P_TYPE,
                "destination": {"type": "string", "description": "Target folder or category name"},
                "use_last_result": {"type": "boolean", "description": "Move the files from the previous answer ('those')"},
            },
            ("destination",),
            risky=True,
        ),
        ToolSpec(
            "create_rule",
            "Create a permanent sorting rule: files whose name contains keyword go to destination.",
            {"keyword": {"type": "string"}, "destination": {"type": "string"}},
            ("keyword", "destination"),
            risky=True,
        ),
        ToolSpec("duplicates", "Find duplicate files among sorted folders."),
        ToolSpec("pending_review", "Report files waiting for the user's review."),
        ToolSpec("show_results", "Show the full list of the last search results in the main window."),
        ToolSpec(
            "ask_total",
            "Add up the totals written inside invoices/receipts/bills (reads file contents).",
            {"query": {"type": "string", "description": "e.g. vendor name; empty for all invoices"}, **_P_DAYS, **_P_MONTH},
        ),
        ToolSpec("summarize", "Summarize the text inside a file (the last one mentioned, or one matching query).", {"query": {"type": "string"}, **_P_TYPE}),
        ToolSpec(
            "bundle_files",
            "Copy matching files into one folder or zip on the Desktop (originals untouched).",
            {"query": {"type": "string"}, **_P_DAYS, **_P_MONTH, **_P_TYPE, "zip": {"type": "boolean"}, "name": {"type": "string"}},
            risky=True,
        ),
        ToolSpec("space_report", "Report how much disk space could be freed (duplicates, old installers, big files)."),
        ToolSpec(
            "trash_files",
            "Move matching sorted files to the OS Trash (recoverable).",
            {"query": {"type": "string"}, **_P_TYPE, **_P_DAYS, "older_than_days": {"type": "integer"}},
            risky=True,
            always_confirm=True,
        ),
        ToolSpec("trash_duplicates", "Trash redundant duplicate copies, keeping one of each.", risky=True, always_confirm=True),
        ToolSpec("rename_file", "Rename a sorted file.", {"query": {"type": "string"}, **_P_TYPE, "new_name": {"type": "string"}}, ("new_name",)),
        ToolSpec("open_with", "Open a file in a specific application.", {"query": {"type": "string"}, **_P_TYPE, "app": {"type": "string"}}, ("app",)),
        ToolSpec("share_file", "Start an email with the file attached.", {"query": {"type": "string"}, **_P_TYPE}),
        ToolSpec("watch_for", "Notify the user when a matching file is downloaded.", {"query": {"type": "string"}, **_P_TYPE}),
        ToolSpec(
            "count_files",
            "Answer 'how many files' questions: count organized files, optionally filtered by type, period, keyword or folder.",
            {"query": {"type": "string"}, **_P_TYPE, **_P_DAYS, **_P_MONTH, "folder": {"type": "string", "description": "Category or watched folder name"}},
        ),
        ToolSpec(
            "folder_info",
            "Answer questions about folders on disk: how many folders, list them, which has the most files or is largest, or what is inside one folder.",
            {
                "kind": {"type": "string", "enum": ["count", "list", "rank_files", "rank_size", "contents"]},
                "folder": {"type": "string", "description": "Folder name, e.g. Downloads or Invoices; empty = all watched folders"},
            },
        ),
        ToolSpec("open_folder", "Open a folder by name in Finder/Explorer.", {"folder": {"type": "string"}}, ("folder",)),
        ToolSpec("open_file", "Open a file by name or description, e.g. 'the car image' or 'the Stripe invoice'.", {"query": {"type": "string"}, **_P_TYPE}, ("query",)),
        ToolSpec("pending_files", "Say how many files are waiting to be sorted (pending), and where they will go."),
        ToolSpec("show_pending", "Open the Preview page listing the pending files."),
        ToolSpec("mute_replies", "Turn off spoken replies (answers appear on screen only)."),
        ToolSpec("unmute_replies", "Turn spoken replies back on."),
        ToolSpec("stop_speaking", "Stop reading the current reply aloud."),
    )
}


def ollama_tool_schemas() -> List[Dict[str, Any]]:
    out = []
    for spec in TOOL_SPECS.values():
        out.append(
            {
                "type": "function",
                "function": {
                    "name": spec.name,
                    "description": spec.description,
                    "parameters": {"type": "object", "properties": spec.params, "required": list(spec.required)},
                },
            }
        )
    return out


def is_risky(action: str) -> bool:
    spec = TOOL_SPECS.get(action)
    return bool(spec and spec.risky)


def always_confirm(action: str) -> bool:
    spec = TOOL_SPECS.get(action)
    return bool(spec and spec.always_confirm)


# ----------------------------------------------------------------------------- helpers


def _plural(n: int, word: str) -> str:
    return f"{n} {word}" if n == 1 else f"{n} {word}s"


def _cutoff(days: float) -> Optional[datetime]:
    if not days or days <= 0:
        return None
    now = datetime.now().astimezone()
    if days <= 1:
        # "today" means since local midnight, not the last 24 h
        return now.replace(hour=0, minute=0, second=0, microsecond=0)
    if days <= 2:
        return (now - timedelta(days=1)).replace(hour=0, minute=0, second=0, microsecond=0)
    return now - timedelta(days=days)


def _parse_ts(raw: str) -> Optional[datetime]:
    try:
        dt = datetime.fromisoformat(raw.replace("Z", "+00:00"))
    except Exception:
        return None
    if dt.tzinfo is None:
        dt = dt.replace(tzinfo=timezone.utc)
    return dt


def _matches_type(rec: "MoveRecord", ftype: str) -> bool:
    if not ftype:
        return True
    spec = FILE_TYPES.get(ftype)
    if not spec:
        return True
    name = rec.filename.lower()
    if not name.endswith(tuple(spec["exts"])):  # type: ignore[arg-type]
        return False
    hints = spec.get("name_hint")
    if hints:
        return any(h in name for h in hints) or "screenshot" in (rec.subcategory or "").lower() or "screenshot" in rec.category.lower()
    return True


def _record_haystack(rec: "MoveRecord") -> str:
    raw = " ".join([rec.filename, rec.category, rec.subcategory or "", rec.ai_tags or "", rec.content_snippet or "", rec.reason or ""])
    return re.sub(r"[_\-.]+", " ", raw.lower())


def _word_variants(word: str) -> List[str]:
    out = [word]
    if word.endswith("ies") and len(word) > 4:
        out.append(word[:-3] + "y")
    elif word.endswith("es") and len(word) > 4:
        out.extend([word[:-2], word[:-1]])
    elif word.endswith("s") and len(word) > 3:
        out.append(word[:-1])
    return out


def query_records(
    host: Any,
    *,
    query: str = "",
    days: float = 0,
    file_type: str = "",
    limit: int = 400,
    start: str = "",
    end: str = "",
    older_than_days: int = 0,
    keywords: Optional[List[str]] = None,
) -> List["MoveRecord"]:
    """Active sorted records filtered by text search, time window and file type (newest first).

    Multi-word queries match every word anywhere in the name, folder, tags or indexed content
    ("stripe invoice" finds "Stripe_Invoice_42.pdf"), with simple plural handling.
    """
    store = host.store
    lookback = int(days) + 1 if days and days > 0 else 0
    words = [w for w in (query or "").lower().split() if w]
    recs = store.get_latest(limit=limit, search=query or "", status="sorted", days=lookback)
    if not recs and words:
        anchor = max(words, key=len)
        seen: Dict[int, "MoveRecord"] = {}
        for variant in _word_variants(anchor):
            for r in store.get_latest(limit=limit, search=variant, status="sorted", days=lookback):
                seen.setdefault(r.id, r)
        others = [w for w in words if w != anchor]
        recs = [
            r for r in sorted(seen.values(), key=lambda x: x.id, reverse=True)
            if all(any(v in _record_haystack(r) for v in _word_variants(w)) for w in others)
        ]
    if keywords and not query:
        seen_kw: Dict[int, "MoveRecord"] = {}
        for kw in keywords:
            for r in store.get_latest(limit=limit, search=kw, status="sorted", days=lookback):
                seen_kw.setdefault(r.id, r)
        recs = sorted(seen_kw.values(), key=lambda x: x.id, reverse=True)
    cutoff = _cutoff(days)
    win_start = _local_date_dt(start)
    win_end = _local_date_dt(end)
    old_cut = datetime.now().astimezone() - timedelta(days=older_than_days) if older_than_days else None
    out = []
    for r in recs:
        if cutoff is not None or win_start or win_end or old_cut is not None:
            ts = _parse_ts(r.created_at)
            if ts is None:
                continue
            if cutoff is not None and ts < cutoff:
                continue
            if win_start and ts < win_start:
                continue
            if win_end and ts >= win_end:
                continue
            if old_cut is not None and ts > old_cut:
                continue
        if not _matches_type(r, file_type):
            continue
        out.append(r)
    return out


def _local_date_dt(iso_day: str) -> Optional[datetime]:
    if not iso_day:
        return None
    try:
        return datetime.fromisoformat(iso_day).astimezone()
    except Exception:
        return None


def filter_records(host: Any, a: Dict[str, Any], session: Any = None, limit: int = 500) -> List["MoveRecord"]:
    """query_records driven by an intent's args (falls back to the last answer for 'it/those')."""
    has_filter = any(a.get(k) for k in ("query", "file_type", "days", "start", "older_than_days", "keywords"))
    if not has_filter and session is not None and session.last_records:
        fresh = []
        for r in session.last_records:
            cur = host.store.get_record(r.id) if hasattr(host.store, "get_record") else r
            if cur is not None and not cur.undone:
                fresh.append(cur)
        return fresh
    return query_records(
        host,
        query=str(a.get("query") or ""),
        days=float(a.get("days") or 0),
        file_type=str(a.get("file_type") or ""),
        start=str(a.get("start") or ""),
        end=str(a.get("end") or ""),
        older_than_days=int(a.get("older_than_days") or 0),
        keywords=list(a.get("keywords") or []) or None,
        limit=limit,
    )


def _reveal_label() -> str:
    import sys

    if sys.platform == "darwin":
        return "Show in Finder"
    return "Show in Explorer" if sys.platform == "win32" else "Show in Folder"


def _describe_filter(query: str, file_type: str, label: str, count: int = 2) -> str:
    noun = file_type_label(file_type, count) if file_type else ("file" if count == 1 else "files")
    bits = [noun]
    if query:
        bits.append(f"matching {query}")
    if label:
        bits.append(label)
    return " ".join(bits)


def _dest_label(rec: "MoveRecord") -> str:
    return f"{rec.category} / {rec.subcategory}" if rec.subcategory else rec.category


# ----------------------------------------------------------------------------- handlers


def run_pause(host: Any, intent: AgentIntent, session: Any) -> ToolResult:
    host._snooze_watching(intent.arg_seconds)
    return ToolResult(intent.reply or "Paused auto-sorting.")


def run_resume(host: Any, intent: AgentIntent, session: Any) -> ToolResult:
    host._resume_watching()
    return ToolResult(intent.reply or "Resumed auto-sorting.")


def run_organize(host: Any, intent: AgentIntent, session: Any) -> ToolResult:
    pending = len(host._filtered_plans(host._all_plans)) if hasattr(host, "_all_plans") else 0
    host._organize_now()
    if pending:
        return ToolResult(f"Sorting {_plural(pending, 'pending file')}.", speak=f"Sorting {pending} files.")
    return ToolResult("Nothing to sort. All folders are up to date.", speak="Nothing to sort.")


def run_ai_organize(host: Any, intent: AgentIntent, session: Any) -> ToolResult:
    host._ai_reorganize_from_agent()
    return ToolResult(intent.reply or "Starting deep clean.")


def run_undo(host: Any, intent: AgentIntent, session: Any) -> ToolResult:
    agent_undo = session.pop_agent_undo() if session is not None else None
    if agent_undo is not None:
        return ToolResult(agent_undo() or "Undone.")
    host._undo_last_action()
    return ToolResult(intent.reply or "Undid the last action.")


def run_status(host: Any, intent: AgentIntent, session: Any) -> ToolResult:
    pending = len(host._filtered_plans(host._all_plans))
    running = bool(host.watcher.is_running)
    state_txt = "Active" if running else "Paused"
    review = len(getattr(host, "_pending_review_paths", []) or [])
    reply = f"Auto-sort: {state_txt}. {_plural(pending, 'file')} pending."
    if review:
        reply += f" {review} awaiting review."
    speak = f"Auto sort is {'on' if running else 'paused'}. {pending} files pending."
    return ToolResult(reply, speak=speak)


def run_open_window(host: Any, intent: AgentIntent, session: Any) -> ToolResult:
    host._show_window()
    return ToolResult(intent.reply or "Opened DropSort.")


def run_hide_agent(host: Any, intent: AgentIntent, session: Any) -> ToolResult:
    host.floating_folder.set_expanded(False)
    return ToolResult(intent.reply or "")


def run_help(host: Any, intent: AgentIntent, session: Any) -> ToolResult:
    return ToolResult(
        HELP_TEXT,
        speak="You can ask me to find a file, total your invoices, move or bundle files, free up space, or pause sorting.",
        suggestions=[("This Week", "what did you sort this week"), ("Free Up Space", "how much space can i free")],
    )


def run_search(host: Any, intent: AgentIntent, session: Any) -> ToolResult:
    a = intent.args or {}
    query = str(a.get("query", intent.query) or "")
    ftype = str(a.get("file_type") or "")
    days = float(a.get("days") or 0)
    recs = query_records(host, query=query, days=days, file_type=ftype, limit=200)
    if not recs and query and (ftype or days):
        # maybe the slots already describe the file and the leftover words are noise
        recs = query_records(host, query="", days=days, file_type=ftype, limit=200)
        if recs:
            recs = [r for r in recs if any(w in r.filename.lower() for w in query.lower().split())] or recs[:0]
    desc = _describe_filter(query, ftype, str(a.get("period_label") or ""), len(recs) or 2)
    if not recs and (query or ftype) and not days:
        # Not in DropSort's history: look at the files actually sitting in the watched folders
        from dropsort.agent.tools_folders import disk_search_result

        found = disk_search_result(host, session, query, ftype, str(a.get("period_label") or ""))
        if found is not None:
            return found
    if not recs:
        return ToolResult(f"No {desc} found.\nSearched file names, folders and indexed text in your watched folders.", speak=f"No {desc} found.", ok=False)
    top = recs[0]
    where = _dest_label(top)
    file_actions = [("Open", "open it"), (_reveal_label(), "show it in finder")]
    if len(recs) == 1:
        reply = f"{top.filename}\nin {where}"
        speak = f"Found {top.filename}, in {where}."
        sugg = file_actions
    else:
        reply = f"{len(recs)} {desc}. Most recent:\n{top.filename}, in {where}"
        speak = f"Found {len(recs)}. The most recent is {top.filename}."
        sugg = file_actions + [("Show All", "show all")]
    return ToolResult(reply, records=recs, speak=speak, suggestions=sugg)


def run_show_results(host: Any, intent: AgentIntent, session: Any) -> ToolResult:
    q = session.last_query if session is not None else ""
    host._show_window()
    host._switch_page(0)
    if q and hasattr(host, "search_bar"):
        host.search_bar.input.setText(q)
    return ToolResult("Results are open in DropSort.")


def run_recent_activity(host: Any, intent: AgentIntent, session: Any) -> ToolResult:
    a = intent.args or {}
    days = float(a.get("days") or 1)
    label = str(a.get("label") or "today")
    recs = query_records(host, days=days, limit=2000)
    review = len(getattr(host, "_pending_review_paths", []) or [])
    if not recs:
        extra = f" {_plural(review, 'file')} awaiting review." if review else ""
        return ToolResult(f"Nothing sorted {label}.{extra}", speak=f"Nothing sorted {label}.")
    cats = Counter(_dest_label(r).split(" / ")[-1] for r in recs)
    top = ", ".join(f"{c} ({n})" for c, n in cats.most_common(3))
    total_mb = sum(max(0, r.file_size) for r in recs) / (1024 * 1024)
    reply = f"{_plural(len(recs), 'file')} sorted {label} ({total_mb:.0f} MB).\nTop folders: {top}."
    if review:
        reply += f"\n{_plural(review, 'file')} awaiting review."
    biggest = cats.most_common(1)[0]
    speak = f"{len(recs)} files sorted {label}, mostly {biggest[0]}."
    return ToolResult(reply, records=recs, speak=speak)


def run_open_last(host: Any, intent: AgentIntent, session: Any) -> ToolResult:
    from dropsort.platform_utils import open_file, reveal_in_file_manager

    a = intent.args or {}
    query = str(a.get("query") or "")
    ftype = str(a.get("file_type") or "")
    reveal = bool(a.get("reveal"))
    index = a.get("index")
    last_paths = [p for p in (getattr(session, "last_paths", None) or []) if Path(p).exists()]
    if index is not None and not last_paths:
        recs = [r for r in (getattr(session, "last_records", None) or []) if Path(r.dest_path).exists()]
        if not recs:
            return ToolResult("There's no list to pick from yet. Search first, for example: find invoices.", ok=False)
        if not -len(recs) <= int(index) < len(recs):
            return ToolResult(f"The last answer only had {_plural(len(recs), 'file')}.", ok=False)
        rec = recs[int(index)]
        path = Path(rec.dest_path)
        ok = reveal_in_file_manager(path) if reveal else open_file(path)
        if not ok:
            return ToolResult(f"Couldn't open {rec.filename}.", ok=False)
        return ToolResult(f"{'Revealed' if reveal else 'Opened'} {rec.filename}.", speak="")
    if last_paths and not query and not ftype:
        if index is not None:
            if not -len(last_paths) <= int(index) < len(last_paths):
                return ToolResult(f"The last answer only had {_plural(len(last_paths), 'file')}.", ok=False)
            last_paths = [last_paths[int(index)]]
        path = Path(last_paths[0])
        ok = reveal_in_file_manager(path) if reveal else open_file(path)
        if not ok:
            return ToolResult(f"Couldn't open {path.name}.", ok=False)
        return ToolResult(f"{'Revealed' if reveal else 'Opened'} {path.name}.", speak="")
    candidates = filter_records(host, {"query": query, "file_type": ftype}, session, limit=50)
    candidates = [r for r in candidates if Path(r.dest_path).exists()]
    if not candidates:
        return ToolResult("No file selected. Find one first, for example: find the Stripe invoice.", ok=False)
    rec = candidates[0]
    path = Path(rec.dest_path)
    ok = reveal_in_file_manager(path) if reveal else open_file(path)
    verb = "Revealed" if reveal else "Opened"
    if not ok:
        return ToolResult(f"Couldn't open {rec.filename}.", ok=False)
    return ToolResult(f"{verb} {rec.filename}.", records=[rec], speak="")


def _move_targets(host: Any, intent: AgentIntent, session: Any) -> List["MoveRecord"]:
    a = intent.args or {}
    if a.get("use_last_result") and session is not None:
        return list(session.last_records)
    return query_records(
        host,
        query=str(a.get("query") or ""),
        days=float(a.get("days") or 0),
        file_type=str(a.get("file_type") or ""),
        limit=500,
    )


def preview_move_files(host: Any, intent: AgentIntent, session: Any) -> Tuple[str, List["MoveRecord"]]:
    """Return (confirmation question, records) without moving anything."""
    a = intent.args or {}
    cat = str(a.get("category") or "")
    sub = a.get("subcategory")
    dest = f"{cat} / {sub}" if sub else cat
    recs = [r for r in _move_targets(host, intent, session) if _dest_label(r) != dest]
    if not recs:
        return "", []
    n = len(recs)
    desc = file_type_label(str(a.get("file_type") or ""), n) if a.get("file_type") else ("file" if n == 1 else "files")
    new_note = ", a new folder" if not a.get("existing") else ""
    q = f"Move {n} {desc} to {dest}{new_note}?"
    return q, recs


def run_move_files(host: Any, intent: AgentIntent, session: Any) -> ToolResult:
    a = intent.args or {}
    cat = str(a.get("category") or "")
    sub = a.get("subcategory") or None
    if not cat:
        return ToolResult("Destination missing. For example: move those to Taxes.", ok=False)
    recs = intent.args.get("_records") if isinstance(intent.args.get("_records"), list) else None
    if recs is None:
        _q, recs = preview_move_files(host, intent, session)
    if not recs:
        desc = _describe_filter(str(a.get("query") or ""), str(a.get("file_type") or ""), str(a.get("period_label") or ""))
        return ToolResult(f"No {desc} to move.", ok=False)

    moved: List[Tuple[int, str, Optional[str]]] = []
    failures = 0
    for r in recs:
        ok, _msg = host.organizer.reclassify_move(r.id, cat, sub)
        if ok:
            moved.append((r.id, r.category, r.subcategory))
        else:
            failures += 1
    if hasattr(host, "_mark_views_dirty_and_refresh_active"):
        host._mark_views_dirty_and_refresh_active()
    dest = f"{cat} / {sub}" if sub else cat

    def _undo() -> str:
        back = 0
        for rid, old_cat, old_sub in reversed(moved):
            ok2, _m = host.organizer.reclassify_move(rid, old_cat, old_sub)
            back += 1 if ok2 else 0
        if hasattr(host, "_mark_views_dirty_and_refresh_active"):
            host._mark_views_dirty_and_refresh_active()
        return f"Restored {_plural(back, 'file')} to their previous folders."

    reply = f"Moved {_plural(len(moved), 'file')} to {dest}."
    if failures:
        reply += f" {failures} couldn't be moved."
    pass
    moved_recs = [host.store.get_record(rid) for rid, _c, _s in moved]
    return ToolResult(
        reply,
        records=[r for r in moved_recs if r],
        undo=_undo if moved else None,
        speak=f"Moved {len(moved)} files to {dest}.",
        suggestions=[("Undo", "undo that")] if moved else [],
    )


def run_create_rule(host: Any, intent: AgentIntent, session: Any) -> ToolResult:
    a = intent.args or {}
    kw = str(a.get("keyword") or "").strip().lower()
    cat = str(a.get("category") or "")
    sub = a.get("subcategory") or None
    if not kw or not cat:
        return ToolResult("Rule needs a match and a folder. For example: always put Zoom recordings in Meetings.", ok=False)
    if "." in kw and " " not in kw:
        dest = f"{cat}/{sub}" if sub else cat
        host._learn_domain_rule(kw, dest)

        def _undo_domain() -> str:
            host.config.domain_rules.pop(kw, None)
            host.config.save()
            return f"Removed the rule for {kw}."

        return ToolResult(f"Rule added. Downloads from {kw} go to {dest}.", undo=_undo_domain, suggestions=[("Undo", "undo that")])

    host._learn_rule_keyword(cat, sub, kw)
    dest = f"{cat} / {sub}" if sub else cat

    def _undo_rule() -> str:
        cfg = host.config
        target = cfg.pdf_rules.get(sub, []) if (cat == cfg.pdfs_folder and sub) else cfg.custom_keyword_rules.get(cat, [])
        if kw in target:
            target.remove(kw)
            cfg.save()
        return f"Removed the rule for {kw}."

    return ToolResult(f"Rule added. Files named with {kw} go to {dest}.", undo=_undo_rule, suggestions=[("Undo", "undo that")])


def preview_create_rule(host: Any, intent: AgentIntent, session: Any) -> str:
    a = intent.args or {}
    cat = str(a.get("category") or "")
    sub = a.get("subcategory")
    dest = f"{cat} / {sub}" if sub else cat
    new_note = ", a new folder" if not a.get("existing") else ""
    return f"Always sort files named with {a.get('keyword')} into {dest}{new_note}?"


def run_duplicates(host: Any, intent: AgentIntent, session: Any) -> ToolResult:
    scope = "" if getattr(host, "_active_folder", "All") == "All" else host._active_folder
    clusters = host.organizer.find_duplicate_clusters(source_root=scope)
    if not clusters:
        return ToolResult("No duplicates found.")
    n_files = sum(len(c.redundant_records) for c in clusters)
    mb = sum(c.reclaim_bytes for c in clusters) / (1024 * 1024)
    host._review_global_duplicates()
    extra = f": {n_files} extra copies, {mb:.0f} MB" if n_files else ""
    return ToolResult(
        f"{_plural(len(clusters), 'duplicate group')}{extra}. Opened Duplicate Radar.",
        suggestions=[("Trash Duplicates", "clear out duplicates")],
    )


def run_pending_review(host: Any, intent: AgentIntent, session: Any) -> ToolResult:
    review = list(getattr(host, "_pending_review_paths", []) or [])
    pending = len(host._filtered_plans(host._all_plans)) if hasattr(host, "_all_plans") else 0
    if not review and not pending:
        return ToolResult("Nothing needs your review right now.")
    host._show_window()
    host._switch_page(1)
    if review:
        names = ", ".join(Path(p).name for p in review[:2])
        more = f" and {len(review) - 2} more" if len(review) > 2 else ""
        return ToolResult(f"{_plural(len(review), 'file')} awaiting review: {names}{more}. Opened Preview.", speak=f"{len(review)} files need review. Preview is open.")
    return ToolResult(f"{_plural(pending, 'file')} pending in Preview. Opened Preview.")


def _fmt_size(n_bytes: float) -> str:
    mb = n_bytes / (1024 * 1024)
    if mb >= 1024:
        return f"{mb / 1024:.1f} GB"
    return f"{mb:.1f} MB" if mb < 10 else f"{mb:.0f} MB"


def _watch_root_for(host: Any, place: str) -> str:
    """'downloads' -> the watched folder whose name matches, else ''."""
    want = normalize(place)
    for d in list(getattr(host.config, "watch_dirs", []) or []):
        name = normalize(Path(d).name)
        if want in (name, name.rstrip("s"), name + "s"):
            return str(d)
    return ""


def run_count_files(host: Any, intent: AgentIntent, session: Any) -> ToolResult:
    a = dict(intent.args or {})
    category = str(a.get("category") or "")
    sub = a.get("subcategory")
    place = str(a.get("place") or "")
    root = _watch_root_for(host, place) if place else ""
    if place and not root:  # unknown folder name: treat it as a keyword
        a["query"] = " ".join(x for x in (str(a.get("query") or ""), place) if x)
    has_filter = any(a.get(k) for k in ("query", "file_type", "days", "start", "older_than_days")) or category or root
    pending = len(host._filtered_plans(host._all_plans)) if hasattr(host, "_filtered_plans") else 0
    pending_line = f"{_plural(pending, 'file')} waiting to be sorted." if pending else ""
    chips = [("This Week", "what did you sort this week"), ("Free Up Space", "how much space can i free")]

    if not has_filter:
        counts = host.store.get_category_counts()
        total = sum(counts.values())
        if not total:
            reply = "No files organized yet." + (f"\n{pending_line}" if pending else "")
            return ToolResult(reply, suggestions=[("Sort Now", "sort now")] if pending else [])
        ranked = sorted(counts.items(), key=lambda kv: -kv[1])
        top = ", ".join(f"{c} ({n:,})" for c, n in ranked[:3])
        lines = [f"{total:,} {'file' if total == 1 else 'files'} organized", f"Top folders: {top}."]
        if pending_line:
            lines.append(pending_line)
        speak = f"{total} files organized, mostly {ranked[0][0]}." + (f" {pending} waiting to be sorted." if pending else "")
        return ToolResult("\n".join(lines), speak=speak, suggestions=chips)

    recs = filter_records(host, a, None, limit=100000)
    if category:
        recs = [
            r for r in recs
            if (r.category or "").lower() == category.lower() and (not sub or (r.subcategory or "").lower() == str(sub).lower())
        ]
    if root:
        rp = str(Path(root))
        recs = [r for r in recs if str(r.source_root or "") == rp or str(r.original_path or "").startswith(rp)]
    n = len(recs)
    desc = _describe_filter(str(a.get("query") or ""), str(a.get("file_type") or ""), str(a.get("period_label") or ""), n or 2)
    where = f" in {category}{' / ' + str(sub) if sub else ''}" if category else (f" from {Path(root).name}" if root else "")
    if not n:
        return ToolResult(f"No {desc}{where}.", speak=f"None. No {desc}{where}.", ok=True)
    size = sum(int(getattr(r, "file_size", 0) or 0) for r in recs)
    lines = [f"{n:,} {desc}{where}"]
    detail = []
    if not category:
        cats = Counter(_dest_label(r) for r in recs)
        if len(cats) > 1:
            detail.append("Mostly in " + ", ".join(f"{c} ({k:,})" for c, k in cats.most_common(2)))
        else:
            detail.append(f"All in {next(iter(cats))}")
    if size:
        detail.append(_fmt_size(size))
    if detail:
        lines.append(". ".join(detail) + ".")
    return ToolResult(
        "\n".join(lines),
        records=recs[:500],
        speak=f"{n} {desc}{where}.",
        suggestions=[("Show All", "show all"), ("Create Zip", "zip them up")],
    )


def run_pending_files(host: Any, intent: AgentIntent, session: Any) -> ToolResult:
    plans = host._filtered_plans(host._all_plans) if hasattr(host, "_filtered_plans") else []
    n = len(plans)
    if not n:
        return ToolResult("Nothing waiting. Every file is sorted.", speak="Nothing waiting. Every file is sorted.")
    cats = Counter()
    for p in plans:
        cls = getattr(p, "classification", None)
        cat = str(getattr(cls, "category", "") or getattr(p, "category", "") or "")
        if cat:
            cats[cat] += 1
    lines = [f"{n:,} {'file' if n == 1 else 'files'} waiting to be sorted"]
    if cats:
        lines.append("Going to " + ", ".join(f"{c} ({k:,})" for c, k in cats.most_common(3)) + ".")
    running = bool(getattr(getattr(host, "watcher", None), "is_running", False))
    if not running:
        lines.append("Auto-sort is paused.")
    speak = f"{n} {'file is' if n == 1 else 'files are'} waiting to be sorted."
    return ToolResult("\n".join(lines), speak=speak, suggestions=[("Sort Now", "sort now"), ("Review", "review pending files")])


def run_show_pending(host: Any, intent: AgentIntent, session: Any) -> ToolResult:
    host._show_window()
    if hasattr(host, "_switch_page"):
        host._switch_page(1)
    return ToolResult("Opened Preview.", speak="")


def run_open_file(host: Any, intent: AgentIntent, session: Any) -> ToolResult:
    """'open the car image': find the best match (sorted history first, then the folders on disk) and open it."""
    from dropsort.platform_utils import open_file

    a = intent.args or {}
    query = str(a.get("query") or "")
    ftype = str(a.get("file_type") or "")
    days = float(a.get("days") or 0)
    recs = [r for r in query_records(host, query=query, days=days, file_type=ftype, limit=50) if Path(r.dest_path).exists()]
    label = _describe_filter(query, ftype, "", 1)
    if recs:
        top = recs[0]
        if not open_file(Path(top.dest_path)):
            return ToolResult(f"Couldn't open {top.filename}.", ok=False)
        reply = f"Opened {top.filename}\nfrom {_dest_label(top)}."
        sugg = [(_reveal_label(), "show it in finder")]
        if len(recs) > 1:
            reply += f" {_plural(len(recs) - 1, 'other match')}: say “open the second one”."
            sugg.append(("Show All", "show all"))
        return ToolResult(reply, records=[top] + recs[1:], speak=f"Opening {top.filename}.", suggestions=sugg)
    from dropsort.agent.tools_folders import _rel_label, find_on_disk

    paths = find_on_disk(host, query, ftype)
    if paths:
        if session is not None:
            session.last_paths = list(paths)
            session.last_records = []
        top = paths[0]
        if not open_file(top):
            return ToolResult(f"Couldn't open {top.name}.", ok=False)
        reply = f"Opened {top.name}\nfrom {_rel_label(host, top.parent)}."
        if len(paths) > 1:
            reply += f" {_plural(len(paths) - 1, 'other match')}: say “open the second one”."
        return ToolResult(reply, speak=f"Opening {top.name}.", suggestions=[(_reveal_label(), "show it in finder")])
    return ToolResult(
        f"I couldn't find {('a ' + label) if not label.endswith('s') else label} to open.\nTry another word from the file name, or ask “where is …”.",
        speak=f"I couldn't find {query or label}.",
        ok=False,
        suggestions=[("Recent Files", "what did you sort this week")],
    )


def run_small_talk(host: Any, intent: AgentIntent, session: Any) -> ToolResult:
    kind = str((intent.args or {}).get("kind") or "")
    try:
        pending = len(host._filtered_plans(host._all_plans))
        running = bool(host.watcher.is_running)
    except Exception:
        pending, running = 0, True
    if pending:
        state = f"{_plural(pending, 'file')} {'is' if pending == 1 else 'are'} waiting to be sorted."
        chips = [("Sort Now", "sort now"), ("Show Pending", "how many pending files")]
    elif running:
        state = "Everything is sorted and I'm watching for new downloads."
        chips = [("This Week", "what did you sort this week")]
    else:
        state = "Auto-sort is paused right now."
        chips = [("Resume", "resume")]
    if kind == "greeting":
        hour = datetime.now().hour
        hello = "Good morning." if hour < 12 else ("Good afternoon." if hour < 18 else "Good evening.")
        reply = f"{hello} {state}"
    elif kind == "how_are_you":
        reply = f"All good. {state}"
    elif kind == "who":
        reply = "I'm DropSort. I keep your downloads organized, and I can find, open, count, move or summarize your files. Just ask."
        chips = [("Examples", "help")]
    elif kind == "presence":
        reply = f"I'm here. {state}"
    elif kind == "time":
        now = datetime.now()
        reply = "It's " + now.strftime("%I:%M %p").lstrip("0") + "."
        chips = []
    elif kind == "date":
        now = datetime.now()
        reply = "Today is " + now.strftime("%A, %B ") + str(now.day) + "."
        chips = [("Today's Files", "what did you sort today")]
    elif kind == "praise":
        reply = "Thanks. Anything else?"
        chips = []
    else:
        reply = state
    return ToolResult(reply, suggestions=chips)


def _set_voice_replies(host: Any, enabled: bool) -> None:
    host.config.voice_replies_enabled = bool(enabled)
    try:
        host.config.safe_save()
    except Exception:
        pass
    sw = getattr(host, "sw_voice_replies", None)
    if sw is not None:
        sw.blockSignals(True)
        sw.setChecked(bool(enabled))
        sw.blockSignals(False)


def run_mute_replies(host: Any, intent: AgentIntent, session: Any) -> ToolResult:
    speaker = getattr(host, "agent_speaker", None)
    if speaker is not None:
        speaker.stop()
    _set_voice_replies(host, False)
    return ToolResult(
        "Spoken replies off\nAnswers will appear here only. Say “drop, unmute” to turn them back on.",
        speak="",
        suggestions=[("Unmute", "unmute")],
    )


def run_unmute_replies(host: Any, intent: AgentIntent, session: Any) -> ToolResult:
    _set_voice_replies(host, True)
    return ToolResult("Spoken replies on.", suggestions=[("Mute", "mute")])


def run_stop_speaking(host: Any, intent: AgentIntent, session: Any) -> ToolResult:
    speaker = getattr(host, "agent_speaker", None)
    if speaker is not None:
        speaker.stop()
    return ToolResult("Stopped.", speak="", suggestions=[("Mute Replies", "mute")])


HANDLERS: Dict[str, Callable[[Any, AgentIntent, Any], ToolResult]] = {
    "count_files": run_count_files,
    "open_file": run_open_file,
    "small_talk": run_small_talk,
    "pending_files": run_pending_files,
    "show_pending": run_show_pending,
    "mute_replies": run_mute_replies,
    "unmute_replies": run_unmute_replies,
    "stop_speaking": run_stop_speaking,
    "pause": run_pause,
    "resume": run_resume,
    "organize": run_organize,
    "ai_organize": run_ai_organize,
    "undo": run_undo,
    "status": run_status,
    "open_window": run_open_window,
    "hide_agent": run_hide_agent,
    "help": run_help,
    "search": run_search,
    "show_results": run_show_results,
    "recent_activity": run_recent_activity,
    "open_last": run_open_last,
    "move_files": run_move_files,
    "create_rule": run_create_rule,
    "duplicates": run_duplicates,
    "pending_review": run_pending_review,
}
