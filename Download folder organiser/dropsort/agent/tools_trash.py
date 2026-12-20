"""Deleting files, safely: everything goes to the Trash (never deleted outright), always after a yes.

* Targets: "delete it / those" (the conversation), "delete the document you made", "delete development"
  (by name, anywhere: Sunny's documents, the history, the watched folders), or filters such as
  "trash installers older than 30 days" (the sorting history).
* Ambiguous names are never guessed: Sunny lists the candidates and asks which one.
* Undo: a private safety copy (files up to 200 MB, kept 30 days) is put back where the file was.
  macOS doesn't let apps read the Trash, so bigger files are recovered with Finder's Put Back.
* Only files in your home folder, outside system and app folders, are ever touched.
* "Permanently delete" and "empty the Trash" are refused: Sunny only moves things to the Trash.
"""

from __future__ import annotations

import shutil
import time
from pathlib import Path
from typing import Any, Dict, List, Optional, Tuple

from dropsort.agent.rules_nlu import AgentIntent
from dropsort.agent.tools import ToolResult, _plural, agent_doc_paths, find_files_to_open, name_match_quality

SAFETY_COPY_MAX = 200 * 1024 * 1024
SAFETY_TOTAL_MAX = 1024 * 1024 * 1024
_PROTECTED = ("Library", "Applications", "System", ".Trash")


def _mb(n: float) -> str:
    mb = n / (1024 * 1024)
    if mb >= 1024:
        return f"{mb / 1024:.1f} GB"
    return f"{mb:.1f} MB" if mb < 10 else f"{mb:.0f} MB"


def _size(p: Path) -> int:
    try:
        if p.is_dir():
            return sum(f.stat().st_size for f in p.rglob("*") if f.is_file())
        return p.stat().st_size
    except OSError:
        return 0


def _safe_to_trash(p: Path, host: Any = None) -> Optional[str]:
    """None if the path may be trashed, else the reason it may not."""
    try:
        rp = p.resolve()
    except OSError:
        return f"I can't reach {p.name}."
    cfg = getattr(host, "config", None)
    allowed_roots = [Path(w).expanduser() for w in (getattr(cfg, "watch_dirs", []) or [])]
    docs_folder = str(getattr(cfg, "agent_docs_folder", "") or "")
    if docs_folder:
        allowed_roots.append(Path(docs_folder).expanduser())
    for root in allowed_roots:  # watched folders (even on another drive) and Sunny's documents folder
        try:
            rr = root.resolve()
            inside = str(rp).startswith(str(rr).rstrip("/") + "/")  # strictly inside, never the root itself
            if inside:
                return None
        except OSError:
            continue
    if host is not None and str(p) in {str(x) for x in agent_doc_paths(host)}:
        return None
    try:
        home = Path.home().resolve()
        rel = rp.relative_to(home)
    except ValueError:
        return f"{p.name} is outside your home folder, so I won't delete it."
    if not rel.parts:
        return "I won't delete your home folder."
    if rel.parts[0] in _PROTECTED or rel.parts[0].startswith("."):
        return f"{p.name} is in a system folder, so I won't delete it."
    if rp in (home / "Desktop", home / "Documents", home / "Downloads", home / "Pictures", home / "Music", home / "Movies"):
        return f"I won't delete your whole {p.name} folder."
    watched = list(getattr(getattr(host, "config", None), "watch_dirs", []) or [])
    if p.is_dir() and any(rp == Path(w).expanduser().resolve() for w in watched):
        return "That's a folder DropSort watches, so I won't delete it."
    return None


def _targets(host: Any, a: Dict[str, Any], session: Any) -> Tuple[List[Path], str, List[Path]]:
    """(paths to trash, problem, ambiguous candidates to choose from)."""
    if a.get("made"):
        made = [p for p in agent_doc_paths(host) if p.exists()]
        return (made[:1], "" if made else "I haven't made any documents yet.", [])
    index = a.get("index")
    recent = [Path(p) for p in (getattr(session, "last_paths", None) or [])]
    recent += [Path(r.dest_path) for r in (getattr(session, "last_records", None) or [])]
    recent = [p for i, p in enumerate(recent) if p.exists() and p not in recent[:i]]
    if index is not None:
        if not recent:
            return [], "There's no list to pick from yet.", []
        i = int(index)
        if not -len(recent) <= i < len(recent):
            return [], f"The last answer only had {_plural(len(recent), 'file')}.", []
        return [recent[i]], "", []
    if a.get("refers_last"):
        if not recent:
            return [], "Which file? Find it first, or name it, for example “delete development.docx”.", []
        return (recent if a.get("plural") else recent[:1]), "", []
    query = str(a.get("query") or "")
    ranked = find_files_to_open(host, query, str(a.get("file_type") or ""), float(a.get("days") or 0), session)
    named = [(p, q) for p, _r, q in ranked if q >= 1]
    if not named:
        return [], f"I couldn't find a file called “{query}”.", []
    top_q = named[0][1]
    best = [p for p, q in named if q == top_q]
    if top_q >= 3 and len(best) == 1:
        return [best[0]], "", []
    return [], "", [p for p, _q in named[:4]]  # several close names: ask, never guess


def preview_delete(host: Any, intent: AgentIntent, session: Any) -> Tuple[str, List[Any]]:
    a = intent.args
    if a.get("permanent_only"):
        a["_error"] = ("I don't delete files permanently, so nothing is ever lost by mistake.\n"
                       "To delete for good, empty the Trash in Finder.")
        return "", []
    filters = any(a.get(k) for k in ("file_type", "days", "start", "older_than_days", "keywords")) and not (
        a.get("query") or a.get("refers_last") or a.get("made") or a.get("index") is not None
    )
    if filters:  # "trash installers older than 30 days": the sorting history
        from dropsort.agent.tools_files import preview_trash

        q, recs = preview_trash(host, intent, session)
        a["_paths"] = [str(r.dest_path) for r in recs]
        a["_records_by_path"] = {str(r.dest_path): r.id for r in recs}
        if not recs:
            a["_error"] = "Nothing matches that, so nothing would be deleted."
        return q, recs
    paths, problem, choices = _targets(host, a, session)
    if choices:
        if session is not None:
            session.last_paths, session.last_records = list(choices), []
        lines = "\n".join(f"{i}. {p.name} (in {p.parent.name})" for i, p in enumerate(choices, 1))
        a["_error"] = f"Which one should go to the Trash?\n{lines}\nSay “delete the first one”, or the exact name."
        a["_question"] = True
        return "", []
    if problem:
        a["_error"] = problem
        return "", []
    for p in paths:
        bad = _safe_to_trash(p, host)
        if bad:
            a["_error"] = bad
            return "", []
    a["_paths"] = [str(p) for p in paths]
    total = sum(_size(p) for p in paths)
    note = "\nThat's permanent in Finder only after you empty the Trash; until then you can undo." if a.get("permanent") else "\nYou can undo this."
    if len(paths) == 1:
        p = paths[0]
        what = f"the folder {p.name} and everything in it" if p.is_dir() else p.name
        return f"Move {what} ({_mb(total)}) to the Trash?{note}", paths
    sample = ", ".join(p.name for p in paths[:2]) + (f" and {len(paths) - 2} more" if len(paths) > 2 else "")
    return f"Move {len(paths)} files ({_mb(total)}) to the Trash? {sample}.{note}", paths


def run_delete(host: Any, intent: AgentIntent, session: Any) -> ToolResult:
    from dropsort.agent.tools_edit import backups_dir
    from dropsort.platform_utils import move_to_trash

    a = intent.args or {}
    if a.get("_error"):
        return ToolResult(str(a["_error"]), ok=not a.get("_question"), speak="Which one?" if a.get("_question") else None)
    paths = [Path(p) for p in (a.get("_paths") or [])]
    if not paths:
        return ToolResult("Files are only moved to the Trash after you confirm.", ok=False)
    records = dict(a.get("_records_by_path") or {})
    made = {str(p) for p in agent_doc_paths(host)}
    stamp = time.strftime("%Y-%m-%d %H.%M.%S")
    safe_dir: Optional[Path] = None
    budget = SAFETY_TOTAL_MAX
    moved: List[Tuple[Path, Optional[Path], Optional[Dict[str, Any]]]] = []
    failed: List[str] = []
    freed = 0
    for p in paths:
        if not p.exists():
            failed.append(p.name)
            continue
        size = _size(p)
        copy = None
        if p.is_file() and size <= SAFETY_COPY_MAX and size <= budget:
            if safe_dir is None:
                safe_dir = backups_dir() / f"{stamp} trash"
                safe_dir.mkdir(parents=True, exist_ok=True)
            copy = safe_dir / f"{len(moved)}-{p.name}"
            try:
                shutil.copy2(p, copy)
                budget -= size
            except OSError:
                copy = None
        doc_info = None
        if str(p) in made:
            from dropsort.agent.tools_docs import DocRegistry

            doc_info = DocRegistry(host.store).get(p)
            gone = getattr(host, "on_agent_doc_removed", None)
            if callable(gone):
                gone(p)  # close it on screen first, so nothing saves it back
        rid = records.get(str(p))
        if rid is None:
            rid = _record_id(host, p)
        if rid is not None and hasattr(host, "organizer") and hasattr(host.organizer, "trash_organized_record"):
            ok, _msg = host.organizer.trash_organized_record(rid)
        else:
            ok, _msg = move_to_trash(p)
        if ok:
            freed += size
            moved.append((p, copy, doc_info))
            if doc_info is not None:
                from dropsort.agent.tools_docs import DocRegistry

                DocRegistry(host.store).remove(p)
        else:
            failed.append(p.name)
    if hasattr(host, "_mark_views_dirty_and_refresh_active"):
        host._mark_views_dirty_and_refresh_active()
    if session is not None:
        session.last_paths = [p for p in (getattr(session, "last_paths", None) or []) if Path(p).exists()]
        session.last_records = [r for r in (getattr(session, "last_records", None) or []) if Path(r.dest_path).exists()]
    if not moved:
        return ToolResult(f"Couldn't move {', '.join(failed[:3])} to the Trash.", ok=False)

    def undo() -> str:
        back, finder = [], []
        for p, copy, doc_info in moved:
            if p.exists():
                continue
            if copy is not None and copy.exists():
                p.parent.mkdir(parents=True, exist_ok=True)
                shutil.copy2(copy, p)
                back.append(p.name)
                if doc_info is not None:
                    from dropsort.agent.tools_docs import DocRegistry

                    DocRegistry(host.store).put(p, doc_info["kind"], doc_info["title"], doc_info.get("purpose", ""), doc_info["model"])
            else:
                finder.append(p.name)
        msg = f"Put back {back[0] if len(back) == 1 else _plural(len(back), 'file')}." if back else ""
        if finder:
            msg += (" " if msg else "") + f"{', '.join(finder[:2])} {'is' if len(finder) == 1 else 'are'} in the Trash: open it in Finder and choose Put Back."
        return msg or "Nothing to put back."

    what = moved[0][0].name if len(moved) == 1 else _plural(len(moved), "file")
    reply = f"Moved {what} to the Trash. {_mb(freed)} freed.\nSay “undo” to put it back." if len(moved) == 1 else (
        f"Moved {what} to the Trash. {_mb(freed)} freed.\nSay “undo” to put them back.")
    if failed:
        reply += f"\nCouldn't move: {', '.join(failed[:3])}."
    return ToolResult(reply, undo=undo, speak=f"Moved {Path(what).stem if len(moved) == 1 else what} to the Trash.",
                      suggestions=[("Undo", "undo that")])


def _record_id(host: Any, path: Path) -> Optional[int]:
    try:
        for r in host.store.get_latest(limit=30, search=path.name, status="sorted"):
            if Path(r.dest_path) == path:
                return int(r.id)
    except Exception:
        return None
    return None


def run_refuse(host: Any, intent: AgentIntent, session: Any) -> ToolResult:
    kind = str((intent.args or {}).get("kind") or "")
    if kind == "empty_trash":
        return ToolResult("I don't empty the Trash, so anything I moved there can still be recovered.\n"
                          "To empty it, right-click the Trash in the Dock and choose Empty Trash.", speak="I'll leave emptying the Trash to you.")
    if kind == "restore":
        undo = session.pop_agent_undo() if session is not None else None
        if undo is not None:
            return ToolResult(undo())
        return ToolResult("To get a file back from the Trash, open the Trash in Finder, select it, and choose Put Back.\n"
                          "I can only put back what I deleted in the last 10 minutes.")
    return ToolResult("I can't do that.", ok=False)


HANDLERS_TRASH = {"trash_files": run_delete, "trash_refuse": run_refuse}
PREVIEWS_TRASH = {"trash_files": preview_delete}
