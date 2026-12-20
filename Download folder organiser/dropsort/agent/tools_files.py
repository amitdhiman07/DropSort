"""Agent tools that work with file *contents* and the file system.

Totals from invoices, summaries, bundles/zips, disk-space reports, trash, rename,
"tell me when it arrives", open-with-app, share by email, and teaching phrases.
"""

from __future__ import annotations

import re
import shutil
import subprocess
import sys
import time
import zipfile
from collections import Counter, defaultdict
from pathlib import Path
from typing import TYPE_CHECKING, Any, Dict, List, Optional, Tuple

from dropsort.agent.rules_nlu import AgentIntent, file_type_label, normalize
from dropsort.agent.tools import ToolResult, _dest_label, _plural, _record_haystack, _word_variants, filter_records, query_records

if TYPE_CHECKING:  # pragma: no cover
    from dropsort.storage import MoveRecord


def _mb(n_bytes: float) -> str:
    mb = n_bytes / (1024 * 1024)
    return f"{mb / 1024:.1f} GB" if mb >= 1024 else f"{mb:.0f} MB"


def _filter_desc(a: Dict[str, Any]) -> str:
    noun = file_type_label(str(a.get("file_type") or "")) if a.get("file_type") else (str(a.get("query") or "") or "files")
    if a.get("file_type") and a.get("query"):
        noun = f"{a['query']} {noun}"
    bits = [noun]
    if a.get("older_than_days"):
        bits.append(f"older than {a['older_than_days']} days")
    if a.get("period_label"):
        bits.append(str(a["period_label"]))
    return " ".join(bits)


# ----------------------------------------------------------------------------- file text


def record_text(host: Any, rec: "MoveRecord", max_chars: int = 12000) -> str:
    """Indexed text for a record; falls back to reading text/PDF files directly."""
    try:
        txt = host.store.get_content_text(rec.id)
    except Exception:
        txt = ""
    if txt:
        return txt[:max_chars]
    path = Path(rec.dest_path)
    if not path.exists():
        return ""
    suffix = path.suffix.lower()
    try:
        if suffix in (".txt", ".md", ".csv", ".json", ".log", ".html", ".xml"):
            return path.read_text(encoding="utf-8", errors="ignore")[:max_chars]
        cfg = getattr(host, "config", None)
        use_ocr = bool(getattr(cfg, "use_ocr_fallback", True))
        langs = str(getattr(cfg, "ocr_languages", "eng") or "eng")
        if suffix == ".pdf":
            from dropsort.pdf_analyzer import extract_pdf_text, extract_pdf_text_with_ocr

            text = extract_pdf_text(path, max_pages=4, max_chars=max_chars)
            if use_ocr and len(text.strip()) < 40:
                text = extract_pdf_text_with_ocr(path, max_pages=2, languages=langs) or text
            return text[:max_chars]
        if suffix in {".png", ".jpg", ".jpeg", ".webp", ".tif", ".tiff", ".bmp", ".heic"} and use_ocr:
            from dropsort.pdf_analyzer import extract_image_text_with_ocr

            return extract_image_text_with_ocr(path, max_chars=max_chars)[:max_chars]
    except Exception:
        return ""
    return ""


_CURRENCY = r"(?P<cur>[₹$€£¥]|rs\.?|inr|usd|eur|gbp|aud|cad)?"
_AMOUNT = r"(?P<amt>\d{1,3}(?:[,\s]\d{2,3})+(?:\.\d{1,2})?|\d+(?:\.\d{1,2})?)"
_TOTAL_LABELS: Tuple[Tuple[int, str], ...] = (
    (3, r"grand total|total amount due|amount due|balance due|total due|amount payable|net payable|total payable"),
    (2, r"invoice total|total amount|amount paid|total paid|total \(incl|total incl"),
    (1, r"\btotal\b"),
)
_CUR_NORMAL = {"rs": "₹", "rs.": "₹", "inr": "₹", "usd": "$", "eur": "€", "gbp": "£", "aud": "A$", "cad": "C$"}


def extract_total(text: str) -> Optional[Tuple[str, float]]:
    """Best-guess document total: (currency symbol or '', amount)."""
    if not text:
        return None
    best: Optional[Tuple[int, float, str]] = None
    lines = [ln.strip() for ln in text.splitlines() if ln.strip()]
    for i, line in enumerate(lines):
        low = line.lower()
        for prio, label in _TOTAL_LABELS:
            m_lab = re.search(label, low)
            if not m_lab:
                continue
            if prio == 1 and re.search(r"sub\s*-?\s*total|total (items|qty|quantity|pages|hours)", low):
                continue
            window = low[m_lab.end():] + " " + (lines[i + 1].lower() if i + 1 < len(lines) else "")
            for m in re.finditer(_CURRENCY + r"\s*" + _AMOUNT, window):
                raw = m.group("amt").replace(",", "").replace(" ", "")
                try:
                    val = float(raw)
                except ValueError:
                    continue
                if val <= 0 or (val.is_integer() and 1900 <= val <= 2100 and not m.group("cur")):
                    continue  # skip years
                cur = (m.group("cur") or "").strip()
                cand = (prio, val, _CUR_NORMAL.get(cur, cur))
                if best is None or (cand[0], cand[1]) > (best[0], best[1]):
                    best = cand
                break
            break
    if best is None:
        return None
    cur = best[2]
    if not cur:
        m = re.search(r"[₹$€£]", text)
        cur = m.group(0) if m else ""
    return cur, best[1]


def _fmt_money(cur: str, val: float) -> str:
    return f"{cur}{val:,.2f}".replace(".00", "") if cur else f"{val:,.2f}".replace(".00", "")


def run_ask_total(host: Any, intent: AgentIntent, session: Any) -> ToolResult:
    a = intent.args or {}
    recs = filter_records(host, a, session, limit=300)
    if not recs:
        return ToolResult(f"No {_filter_desc(a) if a.get('query') else 'invoices or receipts'} found {a.get('period_label') or ''}".strip() + ".", ok=False)
    by_cur: Dict[str, float] = defaultdict(float)
    counted: List["MoveRecord"] = []
    unread: List[str] = []
    for r in recs[:120]:
        tot = extract_total(record_text(host, r))
        if tot is None:
            unread.append(r.filename)
            continue
        by_cur[tot[0]] += tot[1]
        counted.append(r)
    label = str(a.get("period_label") or "")
    if not counted:
        return ToolResult(f"{_plural(len(recs), 'file')} found {label}, but none has a readable total.", records=recs, ok=False)
    money = " + ".join(_fmt_money(c, v) for c, v in sorted(by_cur.items(), key=lambda kv: -kv[1]))
    reply = f"{money}\nTotal across {_plural(len(counted), 'document')}{' ' + label if label else ''}."
    if unread:
        reply += f" {len(unread)} without a readable total."
    return ToolResult(
        reply,
        records=counted,
        speak=f"{money}, across {len(counted)} documents.",
        suggestions=[("Create Zip", "zip them up"), ("Show All", "show all")],
    )


# ----------------------------------------------------------------------------- summarize


def extractive_summary(text: str, max_lines: int = 3) -> str:
    lines = [re.sub(r"\s+", " ", ln).strip() for ln in re.split(r"[\n\r]+|(?<=[.!?])\s+", text or "")]
    lines = [ln for ln in lines if 20 <= len(ln) <= 240]
    if not lines:
        return ""
    words = Counter(w for ln in lines for w in re.findall(r"[a-z]{4,}", ln.lower()))
    key = re.compile(r"\b(total|due|amount|invoice|agreement|between|parties|date|term|payment|summary|purpose|subject|policy|account|statement)\b", re.I)

    def score(ln: str) -> float:
        ws = re.findall(r"[a-z]{4,}", ln.lower())
        base = sum(words[w] for w in ws) / (len(ws) + 1)
        return base + (3 if key.search(ln) else 0) + (1 if re.search(r"\d", ln) else 0)

    title = lines[0]
    ranked = sorted(lines[1:], key=score, reverse=True)[: max_lines - 1]
    ordered = [title] + [ln for ln in lines[1:] if ln in ranked]
    return " ".join(ordered)


def run_summarize(host: Any, intent: AgentIntent, session: Any) -> ToolResult:
    a = intent.args or {}
    recs = filter_records(host, a, session, limit=20)
    recs = [r for r in recs if Path(r.dest_path).exists()]
    if not recs:
        return ToolResult("No file selected. Find one first, then ask for a summary.", ok=False)
    rec = recs[0]
    text = record_text(host, rec)
    if not text.strip():
        return ToolResult(f"{rec.filename} has no readable text. It may be a scan or an image.", records=[rec], ok=False)
    summary = ""
    summarizer = getattr(session, "summarizer", None) if session is not None else None
    if summarizer is not None:
        try:
            summary = (summarizer(text, rec.filename) or "").strip()
        except Exception:
            summary = ""
    if not summary:
        summary = extractive_summary(text)
        tot = extract_total(text)
        if tot:
            summary += f" Total: {_fmt_money(*tot)}."
    try:
        from dropsort.agent.learned import learned_for

        learned_for(host).remember(rec.filename, rec.filename, summary)
    except Exception:
        pass
    return ToolResult(f"{rec.filename}\n{summary}", records=[rec], speak=summary, suggestions=[("Open", "open it")])


# ----------------------------------------------------------------------------- bundle


def _unique_path(p: Path) -> Path:
    if not p.exists():
        return p
    stem, suf = p.stem, p.suffix
    for i in range(2, 500):
        cand = p.with_name(f"{stem} ({i}){suf}")
        if not cand.exists():
            return cand
    return p.with_name(f"{stem} {int(time.time())}{suf}")


def _bundle_target(a: Dict[str, Any]) -> Path:
    desk = Path.home() / "Desktop"
    base = desk if desk.exists() else Path.home()
    name = str(a.get("name") or "").strip()
    if not name:
        what = _filter_desc(a).replace("from ", "").strip()
        name = f"DropSort - {what[:1].upper() + what[1:]}"
    name = re.sub(r'[\\/:*?"<>|]+', " ", name).strip() or "DropSort Bundle"
    return base / (f"{name}.zip" if a.get("zip") else name)


def preview_bundle(host: Any, intent: AgentIntent, session: Any) -> Tuple[str, List["MoveRecord"]]:
    a = intent.args or {}
    recs = [r for r in filter_records(host, a, session) if Path(r.dest_path).exists()]
    if not recs:
        return "", []
    target = _unique_path(_bundle_target(a))
    kind = "a zip" if a.get("zip") else "a folder"
    size = _mb(sum(max(0, r.file_size) for r in recs))
    return (f"Copy {_plural(len(recs), 'file')} ({size}) into {kind} named {target.name} on your {target.parent.name}? Originals stay in place.", recs)


def run_bundle_files(host: Any, intent: AgentIntent, session: Any) -> ToolResult:
    a = intent.args or {}
    recs = a.get("_records") if isinstance(a.get("_records"), list) else None
    if recs is None:
        _q, recs = preview_bundle(host, intent, session)
    if not recs:
        return ToolResult(f"No {_filter_desc(a)} to collect.", ok=False)
    target = _unique_path(_bundle_target(a))
    names: Counter = Counter()

    def arcname(p: Path) -> str:
        names[p.name] += 1
        return p.name if names[p.name] == 1 else f"{p.stem} ({names[p.name]}){p.suffix}"

    copied = 0
    try:
        if a.get("zip"):
            with zipfile.ZipFile(target, "w", compression=zipfile.ZIP_DEFLATED) as zf:
                for r in recs:
                    src = Path(r.dest_path)
                    if src.exists():
                        zf.write(src, arcname(src))
                        copied += 1
        else:
            target.mkdir(parents=True)
            for r in recs:
                src = Path(r.dest_path)
                if src.exists():
                    shutil.copy2(src, target / arcname(src))
                    copied += 1
    except OSError as exc:
        return ToolResult(f"Couldn't create the bundle: {exc}", ok=False)

    def _undo() -> str:
        try:
            if target.is_dir():
                shutil.rmtree(target)
            elif target.exists():
                target.unlink()
        except OSError as exc:
            return f"Couldn't remove {target.name}: {exc}"
        return f"Removed {target.name}."

    try:
        from dropsort.platform_utils import reveal_in_file_manager

        reveal_in_file_manager(target)
    except Exception:
        pass
    if session is not None:  # "…then email it": the next step works with the new zip / folder
        session.last_paths, session.last_records = [target], []
    return ToolResult(
        f"Copied {_plural(copied, 'file')} into {target.name} on your {target.parent.name}.",
        undo=_undo,
        speak=f"{copied} files copied to {target.stem}.",
        suggestions=[("Undo", "undo that")],
    )


# ----------------------------------------------------------------------------- space & trash


def run_space_report(host: Any, intent: AgentIntent, session: Any) -> ToolResult:
    parts: List[str] = []
    tips: List[str] = []
    total = 0
    try:
        clusters = host.organizer.find_duplicate_clusters(source_root="")
    except Exception:
        clusters = []
    dup_bytes = sum(c.reclaim_bytes for c in clusters)
    if dup_bytes:
        n = sum(len(c.redundant_records) for c in clusters)
        parts.append(f"{_mb(dup_bytes)} in {n} duplicate copies")
        tips.append("clear out duplicates")
        total += dup_bytes
    for ftype in ("installer", "archive"):
        old = [r for r in query_records(host, file_type=ftype, older_than_days=30, limit=2000) if Path(r.dest_path).exists()]
        b = sum(max(0, r.file_size) for r in old)
        if b:
            parts.append(f"{_mb(b)} in {len(old)} {file_type_label(ftype)} older than 30 days")
            tips.append(f"trash {file_type_label(ftype)} older than 30 days")
            total += b
    big = sorted(
        (r for r in query_records(host, limit=3000) if r.file_size >= 200 * 1024 * 1024 and Path(r.dest_path).exists()),
        key=lambda r: r.file_size,
        reverse=True,
    )[:3]
    if not parts and not big:
        return ToolResult("Nothing to clean up. No duplicates, old installers or old archives.")
    lines = [f"About {_mb(total)} can be freed."] if parts else ["No duplicates or old installers."]
    lines += [f"{p[:1].upper()}{p[1:]}" for p in parts]
    if big:
        lines.append("Largest: " + ", ".join(f"{r.filename} ({_mb(r.file_size)})" for r in big))
    speak = f"About {_mb(total)} can be freed." if total else "Nothing large to clean up."
    chip_names = {"clear out duplicates": "Trash Duplicates", "trash installers older than 30 days": "Trash Old Installers", "trash archives older than 30 days": "Trash Old Archives"}
    sugg = [(chip_names.get(t, t.title()), t) for t in tips[:2]]
    return ToolResult("\n".join(lines), records=big, speak=speak, suggestions=sugg)


def preview_trash(host: Any, intent: AgentIntent, session: Any) -> Tuple[str, List["MoveRecord"]]:
    a = intent.args or {}
    recs = [r for r in filter_records(host, a, session, limit=2000) if Path(r.dest_path).exists()]
    if not recs:
        return "", []
    size = _mb(sum(max(0, r.file_size) for r in recs))
    sample = ", ".join(r.filename for r in recs[:2]) + (f" and {len(recs) - 2} more" if len(recs) > 2 else "")
    return (f"Move {_plural(len(recs), 'file')} ({size}) to the Trash? {sample}.", recs)


def run_trash_files(host: Any, intent: AgentIntent, session: Any) -> ToolResult:
    a = intent.args or {}
    recs = a.get("_records") if isinstance(a.get("_records"), list) else None
    if recs is None:
        return ToolResult("Files are only trashed after confirmation.", ok=False)
    if not recs:
        return ToolResult(f"No {_filter_desc(a)} to trash.", ok=False)
    ok_n, freed = 0, 0
    for r in recs:
        ok, _msg = host.organizer.trash_organized_record(r.id)
        if ok:
            ok_n += 1
            freed += max(0, r.file_size)
    if hasattr(host, "_mark_views_dirty_and_refresh_active"):
        host._mark_views_dirty_and_refresh_active()
    fail = len(recs) - ok_n
    reply = f"Moved {_plural(ok_n, 'file')} to the Trash. {_mb(freed)} freed." + (f" {fail} couldn't be moved." if fail else "")
    return ToolResult(reply, speak=f"{_mb(freed)} freed.")


def preview_trash_duplicates(host: Any, intent: AgentIntent, session: Any) -> Tuple[str, List["MoveRecord"]]:
    clusters = host.organizer.find_duplicate_clusters(source_root="")
    redundant = [r for c in clusters for r in c.redundant_records]
    if not redundant:
        return "", []
    size = _mb(sum(c.reclaim_bytes for c in clusters))
    noun = "duplicate copy" if len(redundant) == 1 else "duplicate copies"
    return (f"Trash {len(redundant)} {noun} ({size})? One copy of each file is kept.", redundant)


def run_trash_duplicates(host: Any, intent: AgentIntent, session: Any) -> ToolResult:
    recs = (intent.args or {}).get("_records")
    if not isinstance(recs, list):
        return ToolResult("Duplicates are only trashed after confirmation.", ok=False)
    if not recs:
        return ToolResult("No duplicates found.")
    n, errors = host.organizer.trash_duplicate_records(recs)
    freed = sum(max(0, r.file_size) for r in recs[:n])
    if hasattr(host, "_mark_views_dirty_and_refresh_active"):
        host._mark_views_dirty_and_refresh_active()
    extra = f" {len(errors)} couldn't be moved." if errors else ""
    return ToolResult(f"Trashed {_plural(n, 'duplicate')}. {_mb(freed)} freed.{extra}")


# ----------------------------------------------------------------------------- rename / open / share


def _target(host: Any, a: Dict[str, Any], session: Any) -> Optional["MoveRecord"]:
    sub = {k: a.get(k) for k in ("query", "file_type")}
    recs = [r for r in filter_records(host, sub, session, limit=30) if Path(r.dest_path).exists()]
    return recs[0] if recs else None


def run_rename_file(host: Any, intent: AgentIntent, session: Any) -> ToolResult:
    a = intent.args or {}
    rec = _target(host, a, session)
    if rec is None:
        return ToolResult("No file selected. Find one first, then rename it.", ok=False)
    raw = str(a.get("new_name") or "").strip()
    if not raw:
        return ToolResult("New name missing. For example: rename it to Acme lease.", ok=False)
    pretty = " ".join(w if any(c.isupper() or c.isdigit() for c in w) else w.capitalize() for w in raw.split())
    old_name = rec.filename
    ok, msg = host.organizer.rename_organized_record(rec.id, pretty)
    if not ok:
        return ToolResult(msg, ok=False)
    new_rec = host.store.get_record(rec.id) or rec

    def _undo() -> str:
        ok2, msg2 = host.organizer.rename_organized_record(rec.id, old_name)
        return f"Renamed back to {old_name}." if ok2 else msg2

    if hasattr(host, "_mark_views_dirty_and_refresh_active"):
        host._mark_views_dirty_and_refresh_active()
    return ToolResult(
        f"Renamed to {new_rec.filename}.",
        records=[new_rec],
        undo=_undo,
        speak=f"Renamed to {Path(new_rec.filename).stem}.",
        suggestions=[("Undo", "undo that"), ("Open", "open it")],
    )


def run_open_with(host: Any, intent: AgentIntent, session: Any) -> ToolResult:
    a = intent.args or {}
    rec = _target(host, a, session)
    if rec is None:
        return ToolResult("No file selected. Find one first, for example: find the Stripe invoice.", ok=False)
    app = str(a.get("app") or "").strip()
    path = Path(rec.dest_path)
    if sys.platform == "darwin" and app:
        try:
            res = subprocess.run(["open", "-a", app, str(path)], capture_output=True, timeout=8)
            if res.returncode == 0:
                return ToolResult(f"Opened {rec.filename} in {app}.", records=[rec], speak="")
            return ToolResult(f"{app} isn't installed on this Mac.", records=[rec], ok=False)
        except Exception as exc:
            return ToolResult(f"Couldn't open it in {app}: {exc}", ok=False)
    from dropsort.platform_utils import open_file

    open_file(path)
    return ToolResult(f"Opened {rec.filename}.", records=[rec], speak="")


def run_share_file(host: Any, intent: AgentIntent, session: Any) -> ToolResult:
    a = intent.args or {}
    rec = _target(host, a, session)
    if rec is None:
        return ToolResult("No file selected. Find one first, then share it.", ok=False)
    path = Path(rec.dest_path)
    if sys.platform == "darwin":
        try:
            subprocess.Popen(["open", "-a", "Mail", str(path)], stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
            return ToolResult(f"New email with {rec.filename} attached.", records=[rec], speak="Email draft ready.")
        except Exception:
            pass
    from dropsort.platform_utils import reveal_in_file_manager

    reveal_in_file_manager(path)
    return ToolResult(f"Revealed {rec.filename} for attaching.", records=[rec], speak="")


# ----------------------------------------------------------------------------- watch-for


def watch_matches(watch: Dict[str, Any], rec: "MoveRecord") -> bool:
    from dropsort.agent.tools import _matches_type

    if watch.get("file_type") and not _matches_type(rec, str(watch["file_type"])):
        return False
    words = [w for w in normalize(str(watch.get("query") or "")).split() if len(w) > 1]
    if not words:
        return True
    hay = _record_haystack(rec)
    hits = sum(1 for w in words if any(v in hay for v in _word_variants(w)))
    return hits >= max(1, (len(words) + 1) // 2)


def run_watch_for(host: Any, intent: AgentIntent, session: Any) -> ToolResult:
    a = intent.args or {}
    if session is None:
        return ToolResult("Watching is unavailable.", ok=False)
    session.add_watch(str(a.get("query") or ""), str(a.get("file_type") or ""))
    what = " ".join(x for x in (str(a.get("query") or ""), file_type_label(str(a["file_type"])) if a.get("file_type") else "") if x)
    return ToolResult(f"Watching for {what or 'it'}. You'll be notified when it arrives (next 24 hours).", speak=f"I'll let you know when {what or 'it'} arrives.")


# ----------------------------------------------------------------------------- teaching


def run_teach_alias(host: Any, intent: AgentIntent, session: Any) -> ToolResult:
    from dropsort.agent.rules_nlu import parse

    a = intent.args or {}
    phrase = normalize(str(a.get("phrase") or ""))
    command = normalize(str(a.get("command") or ""))
    test = parse(command)
    if not phrase or test.action in ("unknown", "ignored", "teach_alias", "confirm", "cancel"):
        return ToolResult(f"“{command}” isn't a command I know, so it can't be linked to “{phrase}”.", ok=False)
    cfg = host.config
    aliases = dict(getattr(cfg, "agent_phrase_aliases", {}) or {})
    aliases[phrase] = command
    cfg.agent_phrase_aliases = aliases
    cfg.save()

    def _undo() -> str:
        al = dict(getattr(cfg, "agent_phrase_aliases", {}) or {})
        al.pop(phrase, None)
        cfg.agent_phrase_aliases = al
        cfg.save()
        return f"Removed the shortcut “{phrase}”."

    return ToolResult(f"Shortcut saved. “{phrase}” now means: {command}.", undo=_undo, suggestions=[("Undo", "undo that")])


def remember_alias(host: Any, phrase: str, command: str) -> None:
    cfg = host.config
    aliases = dict(getattr(cfg, "agent_phrase_aliases", {}) or {})
    aliases[normalize(phrase)] = normalize(command)
    cfg.agent_phrase_aliases = aliases
    cfg.save()


HANDLERS_FILES = {
    "ask_total": run_ask_total,
    "summarize": run_summarize,
    "bundle_files": run_bundle_files,
    "space_report": run_space_report,
    "trash_files": run_trash_files,
    "trash_duplicates": run_trash_duplicates,
    "rename_file": run_rename_file,
    "open_with": run_open_with,
    "share_file": run_share_file,
    "watch_for": run_watch_for,
    "teach_alias": run_teach_alias,
}

PREVIEWS_FILES = {
    "bundle_files": preview_bundle,
    "trash_files": preview_trash,
    "trash_duplicates": preview_trash_duplicates,
}

