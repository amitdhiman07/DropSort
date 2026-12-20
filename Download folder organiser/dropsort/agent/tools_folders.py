"""Agent tools that look at the real folders on disk: folder counts, sizes, contents, opening a folder,
and finding files DropSort never sorted itself ("where is the car image?")."""

from __future__ import annotations

import os
import re
import time
from dataclasses import dataclass
from pathlib import Path
from typing import Any, Dict, Iterable, List, Optional, Tuple

from dropsort.agent.rules_nlu import FILE_TYPES, AgentIntent, normalize
from dropsort.agent.tools import ToolResult, _describe_filter, _fmt_size, _reveal_label, _word_variants

# Bundles that look like folders but are really single items
_PACKAGE_SUFFIXES = (".app", ".photoslibrary", ".bundle", ".framework", ".pkg", ".rtfd", ".pages", ".numbers", ".key", ".band")
_SCAN_BUDGET = 60000  # max entries visited per question
_SCAN_SECONDS = 2.5


@dataclass
class FolderStats:
    path: Path
    files: int = 0
    subfolders: int = 0
    size: int = 0
    truncated: bool = False


def _is_hidden(name: str) -> bool:
    return name.startswith(".") or name in ("$RECYCLE.BIN", "System Volume Information", "desktop.ini")


def _is_package(name: str) -> bool:
    return name.lower().endswith(_PACKAGE_SUFFIXES)


def _roots(host: Any) -> List[Path]:
    out = []
    for d in list(getattr(host.config, "watch_dirs", []) or []):
        p = Path(d).expanduser()
        if p.is_dir() and p not in out:
            out.append(p)
    return out


def _name_key(name: str) -> str:
    return " ".join(normalize(name.replace("&", " and ").replace("_", " ").replace("-", " ")).split())


def _name_matches(want: str, name: str) -> int:
    """0 = no match, 3 = exact, 2 = singular/plural, 1 = all words contained."""
    have = _name_key(name)
    if not want or not have:
        return 0
    if want == have:
        return 3
    if want.rstrip("s") == have.rstrip("s"):
        return 2
    words = want.split()
    if words and all(any(v in have.split() for v in _word_variants(w)) for w in words):
        return 1
    return 0


def resolve_folder(host: Any, place: str, max_depth: int = 4) -> Optional[Path]:
    """'downloads' -> the watched folder; 'invoices' -> .../PDFs/Invoices & Receipts (best name match)."""
    roots = _roots(host)
    want = _name_key(re.sub(r"\b(folder|folders|directory|the|my)\b", " ", place))
    if not want:
        return None
    for r in roots:
        if _name_matches(want, r.name) >= 2:
            return r
    best_score, best_depth, best_path = 0, 99, None
    start = time.monotonic()
    queue: List[Tuple[Path, int]] = [(r, 0) for r in roots]
    seen = 0
    while queue and seen < _SCAN_BUDGET and time.monotonic() - start < _SCAN_SECONDS:
        d, depth = queue.pop(0)
        try:
            entries = list(os.scandir(d))
        except OSError:
            continue
        for e in entries:
            seen += 1
            if _is_hidden(e.name) or _is_package(e.name):
                continue
            try:
                if not e.is_dir(follow_symlinks=False):
                    continue
            except OSError:
                continue
            score = _name_matches(want, e.name)
            # prefer better matches, then shallower folders
            if score > best_score or (score and score == best_score and depth < best_depth):
                best_score, best_depth, best_path = score, depth, Path(e.path)
            if depth + 1 < max_depth:
                queue.append((Path(e.path), depth + 1))
    return best_path


def scan_folder(path: Path, deadline: float, budget: List[int]) -> FolderStats:
    st = FolderStats(path)
    stack = [path]
    while stack:
        if budget[0] <= 0 or time.monotonic() > deadline:
            st.truncated = True
            break
        d = stack.pop()
        try:
            it = os.scandir(d)
        except OSError:
            continue
        with it:
            for e in it:
                budget[0] -= 1
                if _is_hidden(e.name):
                    continue
                try:
                    is_dir = e.is_dir(follow_symlinks=False)
                    if is_dir and not _is_package(e.name):
                        st.subfolders += 1
                        stack.append(Path(e.path))
                    else:
                        st.files += 1
                        if not is_dir:
                            st.size += e.stat(follow_symlinks=False).st_size
                except OSError:
                    continue
    return st


def _top_level(base: Path) -> Tuple[List[Path], List[Path]]:
    dirs, files = [], []
    try:
        entries = sorted(os.scandir(base), key=lambda e: e.name.lower())
    except OSError:
        return dirs, files
    for e in entries:
        if _is_hidden(e.name):
            continue
        try:
            if e.is_dir(follow_symlinks=False) and not _is_package(e.name):
                dirs.append(Path(e.path))
            else:
                files.append(Path(e.path))
        except OSError:
            continue
    return dirs, files


def _files_word(n: int) -> str:
    return f"{n:,} file" if n == 1 else f"{n:,} files"


def _folders_word(n: int) -> str:
    return f"{n:,} folder" if n == 1 else f"{n:,} folders"


def _rel_label(host: Any, path: Path) -> str:
    """'Downloads / PDFs / Invoices & Receipts' for display."""
    for r in _roots(host):
        try:
            rel = path.relative_to(r)
        except ValueError:
            continue
        parts = [r.name] + [p for p in rel.parts]
        return " / ".join(parts)
    return str(path)


def _open_chip(label_path: Path) -> Tuple[str, str]:
    return (_reveal_label(), f"open the {label_path.name} folder")


def run_folder_info(host: Any, intent: AgentIntent, session: Any) -> ToolResult:
    a = intent.args or {}
    kind = str(a.get("kind") or "count")  # count | list | rank_files | rank_size | contents
    place = str(a.get("place") or "")
    roots = _roots(host)
    if not roots:
        return ToolResult("No watched folders are set up yet. Add one in Settings.", ok=False)

    if place:
        base = resolve_folder(host, place)
        if base is None:
            return ToolResult(f"No folder named “{place}” in your watched folders.", ok=False)
        bases = [base]
    else:
        bases = roots

    deadline = time.monotonic() + _SCAN_SECONDS * 2
    budget = [_SCAN_BUDGET * 2]

    if kind == "contents":
        base = bases[0]
        st = scan_folder(base, deadline, budget)
        dirs, files = _top_level(base)
        newest = sorted(
            (f for f in files if f.is_file()), key=lambda f: f.stat().st_mtime if f.exists() else 0, reverse=True
        )[:3]
        head = _rel_label(host, base)
        bits = [_files_word(st.files), _fmt_size(st.size)]
        if st.subfolders:
            bits.append(_folders_word(len(dirs)) if len(dirs) == st.subfolders else f"{_folders_word(len(dirs))} ({st.subfolders:,} including subfolders)")
        lines = [head, ", ".join(bits) + ("+" if st.truncated else "") + "."]
        if dirs:
            lines.append("Folders: " + ", ".join(d.name for d in dirs[:5]) + (f", and {len(dirs) - 5} more" if len(dirs) > 5 else "") + ".")
        if newest:
            lines.append("Newest: " + ", ".join(f.name for f in newest) + ".")
        speak = f"{base.name} has {st.files} files" + (f" in {len(dirs)} folders" if dirs else "") + "."
        return ToolResult("\n".join(lines), speak=speak, suggestions=[_open_chip(base)])

    # Folder overview of one or more bases
    rows: List[Tuple[Path, FolderStats]] = []
    loose = 0
    total_sub = 0
    for b in bases:
        dirs, files = _top_level(b)
        loose += len(files)
        for d in dirs:
            st = scan_folder(d, deadline, budget)
            rows.append((d, st))
            total_sub += st.subfolders
    truncated = any(st.truncated for _d, st in rows)
    where = bases[0].name if len(bases) == 1 else f"your {len(bases)} watched folders"
    if not rows:
        msg = f"No folders in {where}."
        if loose:
            msg += f"\n{_files_word(loose)} at the top level."
        return ToolResult(msg)

    by_files = sorted(rows, key=lambda r: -r[1].files)
    by_size = sorted(rows, key=lambda r: -r[1].size)
    approx = "+" if truncated else ""

    def label(d: Path) -> str:
        return d.name if len(bases) == 1 else f"{d.parent.name} / {d.name}"

    if kind in ("rank_files", "rank_size"):
        ranked = by_size if kind == "rank_size" else by_files
        top_d, top_s = ranked[0]
        if kind == "rank_size":
            head = f"{label(top_d)} is the largest folder"
            detail = f"{_fmt_size(top_s.size)} across {_files_word(top_s.files)}."
            nxt = ", ".join(f"{label(d)} ({_fmt_size(s.size)})" for d, s in ranked[1:3])
        else:
            head = f"{label(top_d)} has the most files"
            detail = f"{_files_word(top_s.files)}{approx}, {_fmt_size(top_s.size)}."
            nxt = ", ".join(f"{label(d)} ({s.files:,})" for d, s in ranked[1:3])
        lines = [head, detail + (f" Next: {nxt}." if nxt else "")]
        return ToolResult("\n".join(lines), speak=f"{head}, with {top_s.files} files.", suggestions=[_open_chip(top_d), ("All Folders", "list my folders")])

    if kind == "list":
        lines = [f"Folders in {where}"]
        for d, s in by_files[:8]:
            lines.append(f"{label(d)}: {_files_word(s.files)}{approx}, {_fmt_size(s.size)}")
        if len(rows) > 8:
            lines.append(f"and {len(rows) - 8} more")
        speak = f"{len(rows)} folders. The biggest are " + ", ".join(label(d) for d, _s in by_files[:3]) + "."
        return ToolResult("\n".join(lines), speak=speak, suggestions=[("Largest Folder", "which folder is the biggest")])

    # count
    lines = [f"{_folders_word(len(rows))} in {where}"]
    detail = []
    if total_sub:
        detail.append(f"{len(rows) + total_sub:,}{approx} including subfolders")
    detail.append("Most files: " + ", ".join(f"{label(d)} ({s.files:,})" for d, s in by_files[:3]))
    lines.append(". ".join(detail) + ".")
    if loose:
        lines.append(f"{_files_word(loose)} not in any folder.")
    speak = f"{len(rows)} folders in {where}" + (f", {len(rows) + total_sub} including subfolders" if total_sub else "") + "."
    return ToolResult("\n".join(lines), speak=speak, suggestions=[("List Folders", "list my folders"), ("Largest Folder", "which folder is the biggest")])


def run_open_folder(host: Any, intent: AgentIntent, session: Any) -> ToolResult:
    from dropsort.platform_utils import open_file

    place = str((intent.args or {}).get("place") or "")
    target = resolve_folder(host, place) if place else None
    if target is None:
        return ToolResult(f"No folder named “{place}” in your watched folders.", ok=False)
    if not open_file(target):
        return ToolResult(f"Couldn't open {target.name}.", ok=False)
    return ToolResult(f"Opened {_rel_label(host, target)}.", speak="")


def _type_ok(name: str, ftype: str) -> bool:
    if not ftype:
        return True
    spec = FILE_TYPES.get(ftype) or {}
    low = name.lower()
    if not low.endswith(tuple(spec.get("exts", ()))):  # type: ignore[arg-type]
        return False
    hints = spec.get("name_hint")
    return not hints or any(h in low for h in hints)  # type: ignore[union-attr]


def find_on_disk(host: Any, query: str, ftype: str, limit: int = 25) -> List[Path]:
    """Files in the watched folders whose name contains every query word (newest first)."""
    words = [w for w in _name_key(query).split() if w]
    if not words and not ftype:
        return []
    hits: List[Tuple[float, Path]] = []
    deadline = time.monotonic() + _SCAN_SECONDS
    left = _SCAN_BUDGET
    stack = list(_roots(host))
    while stack and left > 0 and time.monotonic() < deadline:
        d = stack.pop()
        try:
            it = os.scandir(d)
        except OSError:
            continue
        with it:
            for e in it:
                left -= 1
                if _is_hidden(e.name):
                    continue
                try:
                    if e.is_dir(follow_symlinks=False) and not _is_package(e.name):
                        stack.append(Path(e.path))
                        continue
                except OSError:
                    continue
                key = _name_key(Path(e.name).stem)
                if words and not all(any(v in key for v in _word_variants(w)) for w in words):
                    continue
                if not _type_ok(e.name, ftype):
                    continue
                try:
                    hits.append((e.stat().st_mtime, Path(e.path)))
                except OSError:
                    continue
    hits.sort(key=lambda h: -h[0])
    return [p for _t, p in hits[:limit]]


def disk_search_result(host: Any, session: Any, query: str, ftype: str, label: str) -> Optional[ToolResult]:
    paths = find_on_disk(host, query, ftype)
    if not paths:
        return None
    if session is not None:
        session.last_paths = list(paths)
        session.last_records = []
    top = paths[0]
    where = _rel_label(host, top.parent)
    chips = [("Open", "open it"), (_reveal_label(), "show it in finder")]
    if len(paths) == 1:
        return ToolResult(f"{top.name}\nin {where}", speak=f"Found {top.name}, in {top.parent.name}.", suggestions=chips)
    desc = _describe_filter(query, ftype, label, len(paths))
    others = sorted({_rel_label(host, p.parent) for p in paths[1:4]} - {where})
    lines = [f"{len(paths)}{'+' if len(paths) >= 25 else ''} {desc}. Most recent:", f"{top.name}, in {where}"]
    if others:
        lines.append("Also in: " + "; ".join(others) + ".")
    return ToolResult("\n".join(lines), speak=f"Found {len(paths)}. The most recent is {top.name}, in {top.parent.name}.", suggestions=chips)


def _short(text: str, limit: int = 90) -> str:
    t = re.split(r"(?<=[.!?])\s", " ".join(text.split()), maxsplit=1)[0].rstrip(".")
    if len(t) > limit:
        t = t[:limit].rsplit(" ", 1)[0].rstrip(",;:") + "…"
    return t


def _why(hit) -> str:
    """One short line saying why a file matched its content."""
    if hit.description:
        d = _short(hit.description)
        if hit.kind == "image":
            return f"Shows {d[:1].lower()}{d[1:]}" + ("" if d.endswith("…") else ".")
        return f"“{d}”" if d else ""
    return "Matched by meaning." if hit.kind == "doc" else ""


def smart_search_result(host: Any, session: Any, query: str, ftype: str, label: str) -> Optional[ToolResult]:
    """Last resort: what's *inside* the files (image descriptions and meaning), via the local index."""
    try:
        from dropsort.agent.smart_index import smart_search

        hits = smart_search(host, query, ftype)
    except Exception:
        hits = []
    if not hits:
        return None
    paths = [h.path for h in hits]
    if session is not None:
        session.last_paths = list(paths)
        session.last_records = []
    top = hits[0]
    where = _rel_label(host, top.path.parent)
    chips = [("Open", "open it"), (_reveal_label(), "show it in finder")]
    why = _why(top)
    if len(hits) == 1:
        lines = [top.path.name, f"in {where}"] + ([why] if why else [])
        return ToolResult("\n".join(lines), speak=f"Found {top.path.name}, in {top.path.parent.name}.", suggestions=chips)
    desc = _describe_filter(query, ftype, label, len(hits))
    lines = [f"{len(hits)} {desc}. Best match:", f"{top.path.name}, in {where}"] + ([why] if why else [])
    return ToolResult("\n".join(lines), speak=f"Found {len(hits)}. The best match is {top.path.name}.", suggestions=chips)


HANDLERS_FOLDERS = {
    "folder_info": run_folder_info,
    "open_folder": run_open_folder,
}
