"""Agent tools that edit files: renames, spreadsheet (CSV / Excel) operations, find & replace.

Guardrails, applied to every edit:
1. Ask first. Each edit is an always-confirm tool with a precise preview of what will change.
2. Back up. The original is copied to DropSort's "Edit Backups" folder (kept 30 days) before
   anything is written, and "undo" restores it.
3. Stay in bounds. Only files inside the watched folders (or files DropSort sorted) are edited.
4. Re-check before writing. If the file changed after the question was asked, nothing is edited.
5. Never lose Excel features. Workbooks with charts, images or formulas that an edit would break are
   written to a copy ("Name (edited).xlsx") instead of in place.
6. Lossy operations (filter, convert) always write a new file.
Reading (columns, row counts, totals, averages) needs no confirmation.
"""

from __future__ import annotations

import csv
import difflib
import io
import os
import re
import shutil
import time
from dataclasses import dataclass, field
from datetime import date, datetime
from pathlib import Path
from typing import Any, Callable, Dict, List, Optional, Sequence, Tuple

from dropsort.agent.rules_nlu import AgentIntent, normalize
from dropsort.agent.tools import ToolResult, _reveal_label, filter_records

SHEET_EXTS = (".csv", ".tsv", ".xlsx", ".xls")
TEXT_EXTS = (".txt", ".md", ".csv", ".tsv", ".json", ".html", ".xml", ".log")
MAX_EDIT_BYTES = 50 * 1024 * 1024
MAX_ROWS = 200_000
BACKUP_DAYS = 30


# ============================================================================ guardrails
def backups_dir() -> Path:
    try:
        from dropsort.config import DropSortConfig

        base = Path(DropSortConfig.config_path()).parent
    except Exception:
        base = Path.home() / ".dropsort"
    d = base / "Edit Backups"
    d.mkdir(parents=True, exist_ok=True)
    return d


def prune_backups(days: int = BACKUP_DAYS) -> None:
    cutoff = time.time() - days * 86400
    try:
        for d in backups_dir().iterdir():
            if d.is_dir() and d.stat().st_mtime < cutoff:
                shutil.rmtree(d, ignore_errors=True)
    except OSError:
        pass


def make_backup(path: Path) -> Path:
    """Copy ``path`` into a fresh timestamped backup folder; returns the copy."""
    prune_backups()
    stamp = datetime.now().strftime("%Y-%m-%d %H.%M.%S")
    d = backups_dir() / stamp
    n = 1
    while d.exists():
        n += 1
        d = backups_dir() / f"{stamp} ({n})"
    d.mkdir(parents=True)
    dest = d / path.name
    shutil.copy2(path, dest)
    return dest


def _watched_roots(host: Any) -> List[Path]:
    out = []
    for w in list(getattr(host.config, "watch_dirs", []) or []):
        try:
            out.append(Path(w).expanduser().resolve())
        except OSError:
            continue
    return out


def is_editable_location(host: Any, path: Path) -> bool:
    try:
        rp = path.resolve()
    except OSError:
        return False
    for r in _watched_roots(host):
        try:
            rp.relative_to(r)
            return True
        except ValueError:
            continue
    return False


def file_stamp(path: Path) -> Tuple[float, int]:
    st = path.stat()
    return (round(st.st_mtime, 3), st.st_size)


def unique_sibling(path: Path, suffix_label: str, ext: Optional[str] = None) -> Path:
    ext = ext or path.suffix
    cand = path.with_name(f"{path.stem} ({suffix_label}){ext}")
    n = 2
    while cand.exists():
        cand = path.with_name(f"{path.stem} ({suffix_label} {n}){ext}")
        n += 1
    return cand


def _target_file(host: Any, a: Dict[str, Any], session: Any, exts: Sequence[str]) -> Tuple[Optional[Path], str]:
    """Find the file an edit refers to: 'it' (last answer), a name, or a description."""
    query = str(a.get("query") or "")
    cands: List[Path] = []
    if not query:
        for p in list(getattr(session, "last_paths", None) or []):
            cands.append(Path(p))
        for r in list(getattr(session, "last_records", None) or []):
            cands.append(Path(r.dest_path))
    else:
        for r in filter_records(host, {"query": query}, session, limit=30):
            cands.append(Path(r.dest_path))
        from dropsort.agent.tools_folders import find_on_disk

        cands.extend(find_on_disk(host, query, ""))
    seen, usable = set(), []
    for p in cands:
        if str(p) in seen:
            continue
        seen.add(str(p))
        if p.name.startswith(("~$", ".~lock", "._")):
            continue  # Office / LibreOffice lock files and macOS resource forks are never targets
        if p.exists() and p.is_file() and p.suffix.lower() in exts:
            usable.append(p)
    if usable:
        if query:
            want = normalize(query)

            def rank(p: Path) -> int:
                stem = normalize(re.sub(r"[_\-.]+", " ", p.stem))
                return 0 if stem == want else (1 if stem.startswith(want) else 2)

            usable.sort(key=rank)  # stable: keeps newest-first within each rank
        ext = str(a.get("ext") or "").lower()
        if ext:
            exact = [p for p in usable if p.suffix.lower() == ext]
            if not exact:
                return None, f"I couldn't find a {ext} file matching “{query or 'that'}”."
            usable = exact
        return usable[0], ""
    kinds = "spreadsheet" if set(exts) <= set(SHEET_EXTS) else "file"
    if not query:
        return None, f"Which {kinds}? Find it first, or name it, for example “sort budget.xlsx by date”."
    return None, f"I couldn't find a {kinds} matching “{query}”."


def _guard(host: Any, path: Path) -> Optional[str]:
    if not is_editable_location(host, path) and _record_id_for(host, path) is None:
        return f"{path.name} is outside your watched folders, so I won't edit it."
    if path.stat().st_size > MAX_EDIT_BYTES:
        return f"{path.name} is too large to edit safely here ({path.stat().st_size // (1024 * 1024)} MB)."
    if path.name.startswith("~$"):
        return "That's Excel's temporary lock file, not the workbook."
    if path.with_name("~$" + path.name).exists():
        return f"{path.name} looks open in Excel. Close it first so your changes aren't overwritten."
    return None


def _changed_since_preview(a: Dict[str, Any], path: Path) -> bool:
    stamp = a.get("_stamp")
    return bool(stamp) and tuple(stamp) != file_stamp(path)


def _restore_undo(path: Path, backup: Path, created: Sequence[Path] = ()) -> Callable[[], str]:
    def _undo() -> str:
        for c in created:
            try:
                if c.exists():
                    c.unlink()
            except OSError:
                pass
        if backup is not None and backup.exists():
            shutil.copy2(backup, path)
            return f"Restored {path.name} to how it was."
        return f"Removed {', '.join(c.name for c in created)}." if created else "Nothing to undo."

    return _undo


# ============================================================================ tables
@dataclass
class Table:
    path: Path
    header: List[str]
    rows: List[List[Any]]
    delimiter: str = ","
    sheet_name: str = ""
    formulas: bool = False
    rich_features: List[str] = field(default_factory=list)  # charts, images, ... that openpyxl can't keep
    sheet_names: List[str] = field(default_factory=list)  # every sheet in the workbook (empty for CSV)

    @property
    def label(self) -> str:
        """'budget.xlsx' or, in a workbook with several sheets, 'budget.xlsx (sheet Jan)'."""
        if len(self.sheet_names) > 1 and self.sheet_name:
            return f"{self.path.name} (sheet {self.sheet_name})"
        return self.path.name


def _xl():
    try:
        import openpyxl  # noqa: F401

        return openpyxl
    except ImportError:
        return None


def _xlrd():
    try:
        import xlrd  # noqa: F401

        return xlrd
    except ImportError:
        return None


def list_sheets(path: Path) -> List[str]:
    suffix = path.suffix.lower()
    if suffix == ".xlsx":
        openpyxl = _xl()
        if openpyxl is None:
            raise RuntimeError("Excel files need the openpyxl package (CSV files work without it).")
        wb = openpyxl.load_workbook(path, read_only=True)
        try:
            return list(wb.sheetnames)
        finally:
            wb.close()
    if suffix == ".xls":
        xlrd = _xlrd()
        if xlrd is None:
            raise RuntimeError("Old .xls files need the xlrd package.")
        book = xlrd.open_workbook(str(path), on_demand=True)
        try:
            return list(book.sheet_names())
        finally:
            book.release_resources()
    return []


_ORDINAL_SHEETS = {"first": 0, "1st": 0, "second": 1, "2nd": 1, "third": 2, "3rd": 2, "fourth": 3, "4th": 3, "fifth": 4, "5th": 4, "last": -1}


def pick_sheet(names: Sequence[str], spoken: str) -> Optional[str]:
    """'Jan', 'january', '2', 'second', 'last' -> a sheet name from ``names``."""
    want = normalize(str(spoken or "")).replace("sheet", "").replace("tab", "").strip()
    if not names or not want:
        return None
    if want.isdigit():
        i = int(want) - 1
        return names[i] if 0 <= i < len(names) else None
    if want in _ORDINAL_SHEETS:
        i = _ORDINAL_SHEETS[want]
        return names[i] if -len(names) <= i < len(names) else None
    norm = [normalize(n) for n in names]
    for n, k in zip(names, norm):
        if k == want or k.rstrip("s") == want.rstrip("s"):
            return n
    for n, k in zip(names, norm):
        if k.startswith(want) or want.startswith(k) and len(k) >= 3:
            return n
    close = difflib.get_close_matches(want, norm, n=1, cutoff=0.7)
    return names[norm.index(close[0])] if close else None


def _cell_value_xls(cell: Any, datemode: int) -> Any:
    xlrd = _xlrd()
    if cell.ctype == xlrd.XL_CELL_DATE:
        try:
            return xlrd.xldate_as_datetime(cell.value, datemode)
        except Exception:
            return cell.value
    if cell.ctype in (xlrd.XL_CELL_EMPTY, xlrd.XL_CELL_BLANK):
        return None
    if cell.ctype == xlrd.XL_CELL_NUMBER and float(cell.value).is_integer():
        return int(cell.value)
    if cell.ctype == xlrd.XL_CELL_BOOLEAN:
        return bool(cell.value)
    return cell.value


def _as_table(path: Path, data: List[List[Any]], **kw: Any) -> Table:
    data = [r for r in data if any(c not in (None, "") for c in r)][: MAX_ROWS + 1]
    if not data:
        return Table(path, [], [], **kw)
    header = [str(h).strip() if h not in (None, "") else f"Column {i + 1}" for i, h in enumerate(data[0])]
    width = len(header)
    rows = [(list(r) + [None] * width)[:width] for r in data[1:]]
    return Table(path, header, rows, **kw)


def load_table(path: Path, sheet: Optional[str] = None) -> Table:
    """Load a CSV/TSV, or one sheet of an .xlsx / .xls workbook (the first, unless ``sheet`` names one)."""
    suffix = path.suffix.lower()
    if suffix in (".csv", ".tsv"):
        raw = path.read_text(encoding="utf-8-sig", errors="replace")
        delim = "\t" if suffix == ".tsv" else ","
        if suffix == ".csv":
            try:
                delim = csv.Sniffer().sniff(raw[:4096], delimiters=",;\t|").delimiter
            except csv.Error:
                delim = ","
        data = [list(r) for r in csv.reader(io.StringIO(raw), delimiter=delim)]
        t = _as_table(path, [[c for c in r] for r in data], delimiter=delim)
        t.rows = [[("" if v is None else v) for v in r] for r in t.rows]
        return t
    if suffix == ".xls":
        xlrd = _xlrd()
        if xlrd is None:
            raise RuntimeError("Old .xls files need the xlrd package.")
        book = xlrd.open_workbook(str(path))
        names = list(book.sheet_names())
        sh = book.sheet_by_name(sheet) if sheet else book.sheet_by_index(0)
        data = [[_cell_value_xls(sh.cell(r, c), book.datemode) for c in range(sh.ncols)] for r in range(min(sh.nrows, MAX_ROWS + 1))]
        return _as_table(path, data, sheet_name=sh.name, sheet_names=names)
    openpyxl = _xl()
    if openpyxl is None:
        raise RuntimeError("Excel files need the openpyxl package (CSV files work without it).")
    wb = openpyxl.load_workbook(path, data_only=False)
    ws = wb[sheet] if sheet else wb.worksheets[0]
    vals = openpyxl.load_workbook(path, data_only=True)[ws.title]
    rich = []
    if getattr(ws, "_charts", None):
        rich.append("charts")
    if getattr(ws, "_images", None):
        rich.append("images")
    if getattr(ws, "_pivots", None):
        rich.append("pivot tables")
    formulas = False
    data: List[List[Any]] = []
    for r_formula, r_value in zip(ws.iter_rows(values_only=True), vals.iter_rows(values_only=True)):
        if any(isinstance(c, str) and c.startswith("=") for c in r_formula):
            formulas = True
        data.append(list(r_value))
        if len(data) > MAX_ROWS:
            break
    return _as_table(path, data, sheet_name=ws.title, formulas=formulas, rich_features=rich, sheet_names=list(wb.sheetnames))


def load_all_sheets(path: Path) -> List[Table]:
    names = list_sheets(path)
    return [load_table(path, n) for n in names] if names else [load_table(path)]


def _write_ws(ws: Any, t: Table, keep_formats: bool) -> None:
    formats = {}
    if keep_formats and ws.max_row >= 2:
        for c_idx in range(1, ws.max_column + 1):
            formats[c_idx] = ws.cell(row=2, column=c_idx).number_format
    if ws.max_row:
        ws.delete_rows(1, ws.max_row)
    ws.append(t.header)
    for r in t.rows:
        ws.append(r)
    for c_idx, fmt in formats.items():
        if c_idx > len(t.header):
            continue
        for r_idx in range(2, len(t.rows) + 2):
            ws.cell(row=r_idx, column=c_idx).number_format = fmt
    if ws.max_column > len(t.header):
        ws.delete_cols(len(t.header) + 1, ws.max_column - len(t.header))


def _atomic_save_wb(wb: Any, dest: Path) -> None:
    tmp = dest.with_name(dest.name + ".dropsort-tmp.xlsx")
    wb.save(tmp)
    os.replace(tmp, dest)


def save_workbook_tables(tables: Sequence[Table], dest: Path) -> None:
    """A new .xlsx with one sheet per table, in order (used for .xls edits and conversions)."""
    openpyxl = _xl()
    if openpyxl is None:
        raise RuntimeError("Excel files need the openpyxl package.")
    wb = openpyxl.Workbook()
    wb.remove(wb.active)
    for i, t in enumerate(tables):
        ws = wb.create_sheet((t.sheet_name or f"Sheet{i + 1}")[:31])
        ws.append(t.header)
        for r in t.rows:
            ws.append(r)
    _atomic_save_wb(wb, dest)


def save_table(t: Table, dest: Path, source: Optional[Path] = None) -> None:
    """Write ``t``. For a workbook, only ``t``'s sheet changes; every other sheet is carried over.

    ``source`` is the workbook ``t`` came from when writing to a different file (an edited copy)."""
    suffix = dest.suffix.lower()
    if suffix in (".csv", ".tsv"):
        delim = "\t" if suffix == ".tsv" else (t.delimiter if t.delimiter in (",", ";", "\t", "|") else ",")
        buf = io.StringIO()
        w = csv.writer(buf, delimiter=delim, lineterminator="\n")
        w.writerow(t.header)
        for r in t.rows:
            w.writerow(["" if v is None else (v.isoformat() if isinstance(v, (date, datetime)) else v) for v in r])
        tmp = dest.with_name(dest.name + ".dropsort-tmp")
        tmp.write_text(buf.getvalue(), encoding="utf-8")
        os.replace(tmp, dest)
        return
    openpyxl = _xl()
    if openpyxl is None:
        raise RuntimeError("Excel files need the openpyxl package.")
    src = source or t.path
    src_suffix = src.suffix.lower()
    in_place = dest.exists() and dest.resolve() == src.resolve()
    to_copy = source is not None and not in_place
    if src_suffix == ".xlsx" and src.exists() and (in_place or to_copy):
        if to_copy:
            shutil.copy2(src, dest)  # an edited copy keeps every other sheet
        wb = openpyxl.load_workbook(dest)
        ws = wb[t.sheet_name] if t.sheet_name in wb.sheetnames else wb.worksheets[0]
        _write_ws(ws, t, keep_formats=True)
        _atomic_save_wb(wb, dest)
        return
    if src_suffix == ".xls" and source is not None and src.exists():
        tables = [t if s.sheet_name == t.sheet_name else s for s in load_all_sheets(src)]
        save_workbook_tables(tables, dest)
        return
    save_workbook_tables([t], dest)


# ---------------------------------------------------------------------------- values
_NUM_RE = re.compile(r"^[\s(]*[-+]?[$€£₹¥]?\s*[-+]?\d[\d,]*(?:\.\d+)?\s*%?[)\s]*$")


def to_number(v: Any) -> Optional[float]:
    if isinstance(v, bool):
        return None
    if isinstance(v, (int, float)):
        return float(v)
    if not isinstance(v, str):
        return None
    s = v.strip()
    if not s or not _NUM_RE.match(s):
        return None
    neg = s.startswith("(") and s.endswith(")") or "-" in s.split("$")[0]
    digits = re.sub(r"[^\d.]", "", s)
    try:
        n = float(digits)
    except ValueError:
        return None
    return -n if neg else n


_DATE_FORMATS = ("%Y-%m-%d", "%d/%m/%Y", "%m/%d/%Y", "%d-%m-%Y", "%d %b %Y", "%b %d %Y", "%b %d, %Y", "%Y/%m/%d", "%d.%m.%Y")


def to_date(v: Any) -> Optional[datetime]:
    if isinstance(v, datetime):
        return v
    if isinstance(v, date):
        return datetime(v.year, v.month, v.day)
    if not isinstance(v, str):
        return None
    s = v.strip()
    for f in _DATE_FORMATS:
        try:
            return datetime.strptime(s, f)
        except ValueError:
            continue
    return None


def sort_key_for(values: Sequence[Any]) -> Callable[[Any], Tuple]:
    nonblank = [v for v in values if v not in (None, "")]
    if nonblank and all(to_number(v) is not None for v in nonblank):
        return lambda v: (v in (None, ""), to_number(v) or 0.0)
    if nonblank and all(to_date(v) is not None for v in nonblank):
        return lambda v: (v in (None, ""), to_date(v) or datetime.min)
    return lambda v: (v in (None, ""), str(v or "").casefold())


def fmt_num(n: float) -> str:
    if abs(n - round(n)) < 1e-9:
        return f"{int(round(n)):,}"
    return f"{n:,.2f}"


def match_column(header: Sequence[str], spoken: str) -> Optional[int]:
    want = normalize(spoken).replace(" column", "").strip()
    if not want:
        return None
    norm = [normalize(h) for h in header]
    for i, h in enumerate(norm):
        if h == want or h.rstrip("s") == want.rstrip("s"):
            return i
    for i, h in enumerate(norm):
        if want in h.split() or (len(want) > 3 and want in h):
            return i
    close = difflib.get_close_matches(want, norm, n=1, cutoff=0.75)
    return norm.index(close[0]) if close else None


def _cols_list(header: Sequence[str]) -> str:
    shown = ", ".join(header[:8])
    return shown + (f", and {len(header) - 8} more" if len(header) > 8 else "")


# ============================================================================ plans (preview + apply)
@dataclass
class EditPlan:
    question: str
    apply: Callable[[], ToolResult]
    path: Path


def _sheet_list_text(names: Sequence[str]) -> str:
    shown = ", ".join(names[:8])
    return shown + (f", and {len(names) - 8} more" if len(names) > 8 else "")


def _load(host: Any, a: Dict[str, Any], session: Any, allow_all: bool = False) -> Tuple[Optional[Table], str]:
    """Resolve the file and the sheet: a named sheet, the one sheet that has the column, or the first."""
    path, err = _target_file(host, a, session, SHEET_EXTS)
    if path is None:
        return None, err
    bad = _guard(host, path)
    if bad:
        return None, bad
    try:
        names = list_sheets(path)
        want = str(a.get("sheet") or "")
        sheet: Optional[str] = None
        if want == "*":
            if not allow_all:
                return None, f"That works on one sheet at a time. Which sheet of {path.name}? {_sheet_list_text(names)}."
            sheet = names[0] if names else None
        elif want:
            if not names:
                return None, f"{path.name} has no sheets; it's a plain {path.suffix[1:].upper()} file."
            sheet = pick_sheet(names, want)
            if sheet is None:
                return None, f"No sheet called “{want}” in {path.name}. Sheets: {_sheet_list_text(names)}."
        elif len(names) > 1 and a.get("column"):
            having, header_name = [], str(a["column"])
            for n in names:
                hdr = load_table(path, n).header
                ci = match_column(hdr, str(a["column"]))
                if ci is not None:
                    having.append(n)
                    header_name = hdr[ci]
            if len(having) == 1:
                sheet = having[0]
            elif len(having) > 1:
                return None, (
                    f"{header_name} is in {len(having)} sheets of {path.name}: {_sheet_list_text(having)}.\n"
                    f"Say which, for example “… in the {having[0]} sheet”, or “all sheets” for a total."
                )
        t = load_table(path, sheet)
    except Exception as exc:
        return None, f"Couldn't read {path.name}: {exc}"
    if not t.header:
        return None, f"{t.label} looks empty."
    return t, ""


def _write_plan(t: Table, describe: str, transform: Callable[[Table], Table], structural: bool, a: Dict[str, Any]) -> EditPlan:
    """In place with a backup, or to a copy when the workbook has things an edit would break."""
    reasons = list(t.rich_features)
    if structural and t.formulas:
        reasons.append("formulas")
    legacy = t.path.suffix.lower() == ".xls"
    to_copy = bool(reasons) or legacy
    if legacy:
        dest = t.path.with_suffix(".xlsx")
        if dest.exists():
            dest = unique_sibling(t.path, "edited", ".xlsx")
        where = f"\nIt's an old .xls file, so I'll save the result as {dest.name} (all sheets kept) and leave the original as is."
    elif to_copy:
        dest = unique_sibling(t.path, "edited")
        where = f"\nIt has {' and '.join(reasons)}, so I'll save the result as {dest.name} and leave the original as is."
    else:
        dest = t.path
        where = "\nA backup is kept, and you can say “undo”."
    stamp = file_stamp(t.path)

    def apply() -> ToolResult:
        if not t.path.exists():
            return ToolResult(f"{t.path.name} is gone, so nothing was edited.", ok=False)
        if tuple(stamp) != file_stamp(t.path):
            return ToolResult(f"{t.path.name} changed since I asked, so I didn't touch it. Ask again to see the new version.", ok=False)
        fresh = load_table(t.path, t.sheet_name or None)
        new_t = transform(fresh)
        backup = None
        if not to_copy:
            backup = make_backup(t.path)
        save_table(new_t, dest, source=t.path if to_copy else None)
        created = [dest] if to_copy else []
        undo = _restore_undo(t.path, backup, created)  # type: ignore[arg-type]
        head = f"{_past(describe)}."
        tail = f"\nSaved as {dest.name}." if to_copy else "\nBackup kept. Say “undo” to restore."
        return ToolResult(head + tail, undo=undo, speak=f"{_past(describe)}.", suggestions=[("Undo", "undo that"), ("Open", "open it")]), dest

    q = f"{describe[:1].upper()}{describe[1:]}?{where}"
    plan = EditPlan(q, lambda: _finish_apply(apply, a), dest)
    return plan


_PAST = {"sort": "Sorted", "remove": "Removed", "delete": "Deleted", "rename": "Renamed", "replace": "Replaced"}


def _past(describe: str) -> str:
    """'sort 3 rows in x by y' -> 'Sorted 3 rows in x by y'."""
    first, _, rest = describe.partition(" ")
    return f"{_PAST.get(first.lower(), first.capitalize())} {rest}".strip()


def _finish_apply(apply: Callable[[], Any], a: Dict[str, Any]) -> ToolResult:
    out = apply()
    if isinstance(out, tuple):
        res, dest = out
        a["_written"] = str(dest)
        return res
    return out


def plan_sheet_edit(host: Any, intent: AgentIntent, session: Any) -> Tuple[Optional[EditPlan], str]:
    a = intent.args or {}
    op = intent.action
    if op == "rename_file":
        return plan_rename(host, a, session)
    if op == "edit_replace":
        return plan_replace(host, a, session)
    t, err = _load(host, a, session, allow_all=(op == "sheet_convert"))
    if t is None:
        return None, err
    name = t.label
    if op == "sheet_sort":
        ci = match_column(t.header, str(a.get("column") or ""))
        if ci is None:
            return None, f"No column called “{a.get('column')}” in {name}. Columns: {_cols_list(t.header)}."
        desc = bool(a.get("descending"))
        key = sort_key_for([r[ci] for r in t.rows])
        kind_word = _order_words(key, [r[ci] for r in t.rows], desc)

        def tf(x: Table, ci=ci, desc=desc) -> Table:
            k = sort_key_for([r[ci] for r in x.rows])
            blanks = [r for r in x.rows if r[ci] in (None, "")]
            filled = sorted((r for r in x.rows if r[ci] not in (None, "")), key=lambda r: k(r[ci]), reverse=desc)
            x.rows = filled + blanks
            return x

        return _write_plan(t, f"sort {len(t.rows):,} rows in {name} by {t.header[ci]}, {kind_word}", tf, True, a), ""
    if op == "sheet_dedupe":
        ci = match_column(t.header, str(a.get("column") or "")) if a.get("column") else None
        keyf = (lambda r: (str(r[ci]).strip().casefold(),)) if ci is not None else (lambda r: tuple(str(v).strip().casefold() for v in r))
        seen, dupes = set(), 0
        for r in t.rows:
            k = keyf(r)
            if k in seen:
                dupes += 1
            seen.add(k)
        if not dupes:
            return None, f"No duplicate rows in {name}" + (f" by {t.header[ci]}" if ci is not None else "") + "."

        def tf(x: Table, keyf=keyf) -> Table:
            s2, keep = set(), []
            for r in x.rows:
                k = keyf(r)
                if k not in s2:
                    keep.append(r)
                    s2.add(k)
            x.rows = keep
            return x

        by = f" (matching on {t.header[ci]})" if ci is not None else ""
        return _write_plan(t, f"remove {dupes:,} duplicate {'row' if dupes == 1 else 'rows'} from {name}{by}, keeping the first of each", tf, True, a), ""
    if op == "sheet_delete_column":
        ci = match_column(t.header, str(a.get("column") or ""))
        if ci is None:
            return None, f"No column called “{a.get('column')}” in {name}. Columns: {_cols_list(t.header)}."
        filled = sum(1 for r in t.rows if r[ci] not in (None, ""))
        col = t.header[ci]

        def tf(x: Table, col=col) -> Table:
            i = x.header.index(col)
            x.header.pop(i)
            for r in x.rows:
                r.pop(i)
            return x

        return _write_plan(t, f"delete the {col} column from {name} ({filled:,} filled {'cell' if filled == 1 else 'cells'})", tf, True, a), ""
    if op == "sheet_rename_column":
        ci = match_column(t.header, str(a.get("column") or ""))
        new = str(a.get("new_name") or "").strip()
        if ci is None:
            return None, f"No column called “{a.get('column')}” in {name}. Columns: {_cols_list(t.header)}."
        if not new:
            return None, "What should the column be called?"
        new = new[:1].upper() + new[1:]
        old = t.header[ci]

        def tf(x: Table, old=old, new=new) -> Table:
            x.header[x.header.index(old)] = new
            return x

        return _write_plan(t, f"rename the column {old} to {new} in {name}", tf, False, a), ""
    if op == "sheet_filter":
        ci = match_column(t.header, str(a.get("column") or ""))
        if ci is None:
            return None, f"No column called “{a.get('column')}” in {name}. Columns: {_cols_list(t.header)}."
        test, label = _condition(str(a.get("op") or "="), a.get("value"))
        hits = [r for r in t.rows if test(r[ci])]
        if not hits:
            return None, f"No rows in {name} where {t.header[ci]} {label}."
        dest = unique_sibling(t.path, f"{t.header[ci]} {label}".replace("/", "-")[:40], ".xlsx" if t.path.suffix.lower() == ".xls" else None)

        def apply(t=t, hits=hits, dest=dest) -> ToolResult:
            out = Table(dest, list(t.header), [list(r) for r in hits], t.delimiter, t.sheet_name)
            save_table(out, dest)
            a["_written"] = str(dest)
            return ToolResult(
                f"Saved {len(hits):,} matching {'row' if len(hits) == 1 else 'rows'} to {dest.name}.\nThe original is unchanged.",
                undo=_restore_undo(t.path, None, [dest]),  # type: ignore[arg-type]
                suggestions=[("Open", "open it"), ("Undo", "undo that")],
            )

        q = f"Save the {len(hits):,} {'row' if len(hits) == 1 else 'rows'} where {t.header[ci]} {label} to a new file, {dest.name}?\nThe original stays unchanged."
        return EditPlan(q, apply, dest), ""
    if op == "sheet_convert":
        fmt = str(a.get("format") or "").lower()
        ext = ".csv" if fmt == "csv" else ".xlsx"
        src_ext = t.path.suffix.lower()
        if src_ext == ext:
            return None, f"{t.path.name} is already {'a CSV' if ext == '.csv' else 'an Excel'} file."
        if ext == ".xlsx" and _xl() is None:
            return None, "Saving as Excel needs the openpyxl package."
        want = str(a.get("sheet") or "")
        names = t.sheet_names
        if ext == ".csv" and len(names) > 1 and want in ("", "*"):
            chosen = list(names)  # one CSV per sheet
        elif names and want and want != "*":
            chosen = [t.sheet_name]
        else:
            chosen = [t.sheet_name] if names else [""]
        outs: List[Tuple[str, Path]] = []
        taken: set = set()
        for sn in chosen:
            if ext == ".csv" and len(chosen) > 1:
                cand = t.path.with_name(f"{t.path.stem} - {sn}.csv")
            else:
                cand = t.path.with_suffix(ext)
            if cand.exists() or str(cand) in taken:
                cand = unique_sibling(cand, "converted", ext)
            taken.add(str(cand))
            outs.append((sn, cand))
        whole_book = ext == ".xlsx" and src_ext == ".xls"  # every sheet carried into the new workbook
        if ext == ".csv" and src_ext in (".xlsx", ".xls"):
            lost = " Values only (no formatting or formulas)."
        elif whole_book:
            lost = f" All {len(names)} sheets are kept, as values." if len(names) > 1 else " Values are kept; old-format styling may not be."
        else:
            lost = ""

        def apply(t=t, outs=outs, whole_book=whole_book) -> ToolResult:
            made = []
            if whole_book:
                dest = outs[0][1]
                save_workbook_tables(load_all_sheets(t.path), dest)
                made.append(dest)
            else:
                for sn, dest in outs:
                    src_t = t if (not sn or sn == t.sheet_name) else load_table(t.path, sn)
                    save_table(Table(dest, src_t.header, src_t.rows, ",", src_t.sheet_name), dest)
                    made.append(dest)
            a["_written"] = str(made[0])
            listing = made[0].name if len(made) == 1 else f"{len(made)} files: " + ", ".join(m.name for m in made[:4]) + ("…" if len(made) > 4 else "")
            return ToolResult(
                f"Saved {listing}.\nThe original is unchanged.",
                undo=_restore_undo(t.path, None, made),  # type: ignore[arg-type]
                suggestions=[("Open", "open it"), (_reveal_label(), "show it in finder")],
            )

        if len(outs) > 1:
            q = f"Save each of the {len(outs)} sheets of {t.path.name} as its own CSV ({outs[0][1].name}, …)?{lost}\nThe original stays unchanged."
        else:
            q = f"Save {name} as {outs[0][1].name}?{lost}\nThe original stays unchanged."
        return EditPlan(q, apply, outs[0][1]), ""
    return None, "I can't do that edit yet."


def _order_words(key: Callable, values: Sequence[Any], desc: bool) -> str:
    sample = next((v for v in values if v not in (None, "")), None)
    if sample is not None and to_number(sample) is not None:
        return "largest first" if desc else "smallest first"
    if sample is not None and to_date(sample) is not None:
        return "newest first" if desc else "oldest first"
    return "Z to A" if desc else "A to Z"


def _condition(op: str, value: Any) -> Tuple[Callable[[Any], bool], str]:
    v = str(value or "").strip()
    num = to_number(v)
    dt = to_date(v)
    if op in (">", "<", ">=", "<="):
        if num is not None:
            cmp = {">": lambda x: x > num, "<": lambda x: x < num, ">=": lambda x: x >= num, "<=": lambda x: x <= num}[op]
            words = {">": "over", "<": "under", ">=": "at least", "<=": "at most"}[op]
            return (lambda c: (to_number(c) is not None and cmp(to_number(c)))), f"{words} {fmt_num(num)}"
        if dt is not None:
            cmpd = {">": lambda x: x > dt, "<": lambda x: x < dt, ">=": lambda x: x >= dt, "<=": lambda x: x <= dt}[op]
            words = {">": "after", "<": "before", ">=": "on or after", "<=": "on or before"}[op]
            return (lambda c: (to_date(c) is not None and cmpd(to_date(c)))), f"{words} {v}"
    if op == "contains":
        low = v.casefold()
        return (lambda c: low in str(c or "").casefold()), f"contains {v}"
    if num is not None:
        return (lambda c: to_number(c) == num), f"is {fmt_num(num)}"
    low = v.casefold()
    return (lambda c: str(c or "").strip().casefold() == low), f"is {v}"


# ---------------------------------------------------------------------------- rename + replace
_BAD_NAME = re.compile(r'[\\/:*?"<>|\x00-\x1f]')


def plan_rename(host: Any, a: Dict[str, Any], session: Any) -> Tuple[Optional[EditPlan], str]:
    exts = tuple(f".{e}" for e in ("pdf", "png", "jpg", "jpeg", "heic", "gif", "webp", "csv", "tsv", "xlsx", "xls", "docx", "doc",
                                   "pptx", "txt", "md", "zip", "dmg", "pkg", "mp3", "m4a", "wav", "mp4", "mov", "json", "html", "rtf", "key", "pages", "numbers"))
    path, err = _target_file(host, a, session, exts)
    if path is None:
        return None, err.replace("spreadsheet", "file")
    bad = _guard(host, path)
    if bad:
        return None, bad
    raw = " ".join(str(a.get("new_name") or "").split()).strip().strip(".")
    if not raw:
        return None, "What should it be called?"
    if _BAD_NAME.search(raw) or raw in (".", ".."):
        return None, "That name has characters files can't use (like / or :). Try another name."
    pretty = " ".join(w if any(c.isupper() or c.isdigit() for c in w) else w.capitalize() for w in raw.split())
    new_name = pretty if Path(pretty).suffix.lower() == path.suffix.lower() else pretty + path.suffix
    dest = path.with_name(new_name)
    if dest.exists() and dest.resolve() != path.resolve():
        return None, f"There's already a file called {new_name} in that folder."
    if dest.name == path.name:
        return None, f"It's already called {path.name}."
    stamp = file_stamp(path)

    def apply(path=path, dest=dest) -> ToolResult:
        if not path.exists() or tuple(stamp) != file_stamp(path):
            return ToolResult(f"{path.name} changed or moved since I asked, so I didn't rename it.", ok=False)
        if dest.exists():
            return ToolResult(f"{dest.name} appeared in the meantime, so I didn't rename it.", ok=False)
        rec_id = _record_id_for(host, path)
        if rec_id is not None and hasattr(host, "organizer") and hasattr(host.organizer, "rename_organized_record"):
            ok, msg = host.organizer.rename_organized_record(rec_id, dest.stem)
            if not ok:
                return ToolResult(msg, ok=False)
        else:
            os.rename(path, dest)
        a["_written"] = str(dest)

        def undo() -> str:
            if not dest.exists() or path.exists():
                return "Can't undo: the file was moved or a file with the old name exists."
            if rec_id is not None and hasattr(host.organizer, "rename_organized_record"):
                host.organizer.rename_organized_record(rec_id, path.stem)
            else:
                os.rename(dest, path)
            return f"Renamed back to {path.name}."

        if hasattr(host, "_mark_views_dirty_and_refresh_active"):
            host._mark_views_dirty_and_refresh_active()
        return ToolResult(f"Renamed to {dest.name}.", undo=undo, speak=f"Renamed to {dest.stem}.", suggestions=[("Undo", "undo that"), ("Open", "open it")])

    return EditPlan(f"Rename {path.name} to {dest.name}?", apply, dest), ""


def _record_id_for(host: Any, path: Path) -> Optional[int]:
    try:
        for r in host.store.get_latest(limit=50, search=path.name, status="sorted"):
            if Path(r.dest_path) == path:
                return int(r.id)
    except Exception:
        return None
    return None


def replace_pattern(find: str) -> "re.Pattern[str]":
    """Whole words only (so 'Acme' never rewrites ap@acme.test or 'Acmeville'); exact case when the
    user typed capitals, any case when they typed all lower-case."""
    body = re.escape(find)
    if find[:1].isalnum() or find[:1] == "_":
        body = r"(?<![\w@.])" + body
    if find[-1:].isalnum() or find[-1:] == "_":
        body = body + r"(?![\w@]|\.\w)"
    return re.compile(body, 0 if any(c.isupper() for c in find) else re.I)


def plan_replace(host: Any, a: Dict[str, Any], session: Any) -> Tuple[Optional[EditPlan], str]:
    """Find & replace in a text file, a CSV, or a workbook (every sheet unless one is named)."""
    find, repl = str(a.get("find") or ""), str(a.get("replace") or "")
    if not find:
        return None, "What should I replace?"
    path, err = _target_file(host, a, session, tuple(set(TEXT_EXTS) | {".xlsx", ".xls"}))
    if path is None:
        return None, err.replace("spreadsheet", "file")
    bad = _guard(host, path)
    if bad:
        return None, bad
    pat = replace_pattern(find)
    suffix = path.suffix.lower()
    noun = lambda n: "match" if n == 1 else "matches"  # noqa: E731

    if suffix in (".xlsx", ".xls"):
        names = list_sheets(path)
        want = str(a.get("sheet") or "")
        if want and want != "*":
            sn = pick_sheet(names, want)
            if sn is None:
                return None, f"No sheet called “{want}” in {path.name}. Sheets: {_sheet_list_text(names)}."
            targets = [sn]
        else:
            targets = list(names)
        per_sheet: Dict[str, int] = {}
        if suffix == ".xlsx":
            openpyxl = _xl()
            wb = openpyxl.load_workbook(path)
            for sn in targets:
                per_sheet[sn] = sum(
                    len(pat.findall(c.value)) for row in wb[sn].iter_rows() for c in row
                    if isinstance(c.value, str) and not c.value.startswith("=")
                )
        else:
            for sn in targets:
                tt = load_table(path, sn)
                per_sheet[sn] = sum(len(pat.findall(v)) for r in [tt.header] + tt.rows for v in r if isinstance(v, str))
        count = sum(per_sheet.values())
        if not count:
            return None, f"“{find}” doesn't appear in {path.name}."
        hit_sheets = [sn for sn, n in per_sheet.items() if n]
        where_sheets = f" ({len(hit_sheets)} sheets: {_sheet_list_text(hit_sheets)})" if len(names) > 1 and len(hit_sheets) > 1 else (
            f" (sheet {hit_sheets[0]})" if len(names) > 1 else "")
        stamp = file_stamp(path)
        legacy = suffix == ".xls"
        dest = path if not legacy else (path.with_suffix(".xlsx") if not path.with_suffix(".xlsx").exists() else unique_sibling(path, "edited", ".xlsx"))

        def apply(path=path, dest=dest) -> ToolResult:
            if tuple(stamp) != file_stamp(path):
                return ToolResult(f"{path.name} changed since I asked, so I didn't touch it.", ok=False)
            if legacy:
                tables = load_all_sheets(path)
                for tt in tables:
                    if tt.sheet_name in targets:
                        tt.header = [pat.sub(repl, h) for h in tt.header]
                        tt.rows = [[pat.sub(repl, v) if isinstance(v, str) else v for v in r] for r in tt.rows]
                save_workbook_tables(tables, dest)
                a["_written"] = str(dest)
                return ToolResult(f"Replaced {count:,} {noun(count)}. Saved as {dest.name}.\nThe original .xls is unchanged.",
                                  undo=_restore_undo(path, None, [dest]), suggestions=[("Open", "open it"), ("Undo", "undo that")])  # type: ignore[arg-type]
            backup = make_backup(path)
            wb2 = _xl().load_workbook(path)
            for sn in targets:
                for row in wb2[sn].iter_rows():
                    for c in row:
                        if isinstance(c.value, str) and not c.value.startswith("="):
                            c.value = pat.sub(repl, c.value)
            _atomic_save_wb(wb2, path)
            a["_written"] = str(path)
            return ToolResult(f"Replaced {count:,} {noun(count)} in {path.name}{where_sheets}.\nBackup kept. Say “undo” to restore.",
                              undo=_restore_undo(path, backup), suggestions=[("Undo", "undo that"), ("Open", "open it")])

        tail = (f"\nIt's an old .xls file, so I'll save the result as {dest.name} (all sheets kept) and leave the original as is."
                if legacy else "\nFormulas aren't changed. A backup is kept, and you can say “undo”.")
        return EditPlan(f"Replace {count:,} {noun(count)} of “{find}” with “{repl}” in {path.name}{where_sheets}?{tail}", apply, dest), ""

    if suffix in (".csv", ".tsv"):
        t = load_table(path)
        count = sum(len(pat.findall(str(v))) for r in t.rows for v in r if isinstance(v, str))
        if not count:
            return None, f"“{find}” doesn't appear in {path.name}."

        def tf(x: Table) -> Table:
            x.rows = [[pat.sub(repl, v) if isinstance(v, str) else v for v in r] for r in x.rows]
            return x

        return _write_plan(t, f"replace {count:,} {noun(count)} of “{find}” with “{repl}” in {path.name}", tf, False, a), ""

    text = path.read_text(encoding="utf-8", errors="strict") if path.stat().st_size < MAX_EDIT_BYTES else ""
    count = len(pat.findall(text))
    if not count:
        return None, f"“{find}” doesn't appear in {path.name}."
    stamp = file_stamp(path)

    def apply_text(path=path) -> ToolResult:
        if tuple(stamp) != file_stamp(path):
            return ToolResult(f"{path.name} changed since I asked, so I didn't touch it.", ok=False)
        backup = make_backup(path)
        new = pat.sub(repl, path.read_text(encoding="utf-8"))
        tmp = path.with_name(path.name + ".dropsort-tmp")
        tmp.write_text(new, encoding="utf-8")
        os.replace(tmp, path)
        a["_written"] = str(path)
        return ToolResult(f"Replaced {count:,} {noun(count)} in {path.name}.\nBackup kept. Say “undo” to restore.",
                          undo=_restore_undo(path, backup), suggestions=[("Undo", "undo that"), ("Open", "open it")])

    return EditPlan(f"Replace {count:,} {noun(count)} of “{find}” with “{repl}” in {path.name}?\nA backup is kept, and you can say “undo”.", apply_text, path), ""


# ============================================================================ agent glue
EDIT_ACTIONS = ("sheet_sort", "sheet_dedupe", "sheet_delete_column", "sheet_rename_column", "sheet_filter", "sheet_convert", "edit_replace", "rename_file")


def preview_edit(host: Any, intent: AgentIntent, session: Any) -> Tuple[str, List[Any]]:
    """Called before confirmation: builds the plan, stores it on the intent, returns the question."""
    try:
        plan, err = plan_sheet_edit(host, intent, session)
    except Exception as exc:
        plan, err = None, f"Couldn't prepare that edit: {exc}"
    if plan is None:
        intent.args["_error"] = err
        return "", []
    intent.args["_plan"] = plan
    return plan.question, [plan.path]


def run_edit(host: Any, intent: AgentIntent, session: Any) -> ToolResult:
    a = intent.args or {}
    plan: Optional[EditPlan] = a.get("_plan")
    if plan is None:
        if a.get("_error"):
            return ToolResult(str(a["_error"]), ok=False)
        plan, err = plan_sheet_edit(host, intent, session)
        if plan is None:
            return ToolResult(err, ok=False)
    try:
        res = plan.apply()
    except Exception as exc:
        return ToolResult(f"That edit failed and the file was left as it was: {exc}", ok=False)
    written = a.get("_written")
    if written and session is not None:
        session.last_paths = [Path(written)]
        session.last_records = []
    return res


def run_sheet_info(host: Any, intent: AgentIntent, session: Any) -> ToolResult:
    a = intent.args or {}
    kind = str(a.get("kind") or "summary")
    if kind == "sheets":
        path, err = _target_file(host, a, session, SHEET_EXTS)
        if path is None:
            return ToolResult(err, ok=False)
        bad = _guard(host, path)
        if bad:
            return ToolResult(bad, ok=False)
        names = list_sheets(path)
        if session is not None:
            session.last_paths, session.last_records = [path], []
        if not names:
            return ToolResult(f"{path.name} is a single-table {path.suffix[1:].upper()} file (no sheets).")
        lines = [f"{len(names)} {'sheet' if len(names) == 1 else 'sheets'} in {path.name}"]
        for n in names[:10]:
            tt = load_table(path, n)
            lines.append(f"{n}: {len(tt.rows):,} rows, {len(tt.header)} columns")
        if len(names) > 10:
            lines.append(f"and {len(names) - 10} more")
        return ToolResult("\n".join(lines), speak=f"{len(names)} sheets: {', '.join(names[:5])}.")
    t, err = _load(host, a, session)
    if t is None:
        return ToolResult(err, ok=False)
    if session is not None:
        session.last_paths = [t.path]
        session.last_records = []
    name = t.label
    more = f"\nOther sheets: {_sheet_list_text([n for n in t.sheet_names if n != t.sheet_name])}." if len(t.sheet_names) > 1 else ""
    if kind == "rows":
        return ToolResult(f"{len(t.rows):,} rows in {name}\nColumns: {_cols_list(t.header)}.{more}", speak=f"{len(t.rows)} rows.")
    if kind == "columns":
        return ToolResult(f"{len(t.header)} columns in {name}\n{_cols_list(t.header)}.{more}", speak=f"{len(t.header)} columns: {', '.join(t.header[:6])}.")
    return ToolResult(f"{name}\n{len(t.rows):,} rows, {len(t.header)} columns: {_cols_list(t.header)}.{more}")


_STAT_WORD = {"sum": "Total", "average": "Average", "max": "Highest", "min": "Lowest"}
_BIN_OPS = {
    "add": ("+", "plus", lambda a, b: a + b),
    "subtract": ("−", "minus", lambda a, b: a - b),
    "multiply": ("×", "times", lambda a, b: a * b),
    "divide": ("÷", "divided by", lambda a, b: a / b if b != 0 else None),
}


def _stat(op: str, nums: List[float]) -> float:
    return {"sum": sum(nums), "average": sum(nums) / len(nums), "max": max(nums), "min": min(nums)}[op]


def parse_formula_expr(expr: str) -> Optional[Tuple[str, str, str]]:
    """Parse 'revenue minus cost' → ('subtract', 'revenue', 'cost')."""
    t = " ".join((expr or "").strip().split())
    if not t:
        return None
    m = re.match(
        r"^(?:subtract|take)\s+(?P<right>.+?)\s+from\s+(?P<left>.+)$",
        t,
        re.I,
    )
    if m:
        return "subtract", m.group("left").strip(), m.group("right").strip()
    m = re.match(
        r"^(?:add|sum)\s+(?P<left>.+?)\s+(?:and|to|plus|\+)\s+(?P<right>.+)$",
        t,
        re.I,
    )
    if m:
        return "add", m.group("left").strip(), m.group("right").strip()
    m = re.match(
        r"^(?:multiply)\s+(?P<left>.+?)\s+(?:by|and|with|times|\*|x)\s+(?P<right>.+)$",
        t,
        re.I,
    )
    if m:
        return "multiply", m.group("left").strip(), m.group("right").strip()
    m = re.match(
        r"^(?:divide)\s+(?P<left>.+?)\s+by\s+(?P<right>.+)$",
        t,
        re.I,
    )
    if m:
        return "divide", m.group("left").strip(), m.group("right").strip()
    m = re.match(
        r"^(?P<left>.+?)\s+(?P<op>minus|plus|times|multiplied by|divided by|-|\+|\*|x|/)\s+(?P<right>.+)$",
        t,
        re.I,
    )
    if m:
        raw_op = m.group("op").lower()
        op = (
            "subtract"
            if raw_op in ("minus", "-")
            else "add"
            if raw_op in ("plus", "+")
            else "multiply"
            if raw_op in ("times", "multiplied by", "*", "x")
            else "divide"
        )
        return op, m.group("left").strip(), m.group("right").strip()
    return None


def run_sheet_stats(host: Any, intent: AgentIntent, session: Any) -> ToolResult:
    a = intent.args or {}
    op = str(a.get("op") or "sum")
    word = _STAT_WORD[op]
    want_col = str(a.get("column") or "")
    if str(a.get("sheet") or "") == "*":
        path, err = _target_file(host, a, session, SHEET_EXTS)
        if path is None:
            return ToolResult(err, ok=False)
        bad = _guard(host, path)
        if bad:
            return ToolResult(bad, ok=False)
        nums: List[float] = []
        used: List[str] = []
        col = want_col
        for tt in load_all_sheets(path):
            ci = match_column(tt.header, want_col)
            if ci is None:
                continue
            col = tt.header[ci]
            got = [n for n in (to_number(r[ci]) for r in tt.rows) if n is not None]
            if got:
                nums.extend(got)
                used.append(tt.sheet_name)
        if session is not None:
            session.last_paths, session.last_records = [path], []
        if not nums:
            return ToolResult(f"No sheet in {path.name} has numbers in a {want_col} column.", ok=False)
        val = _stat(op, nums)
        return ToolResult(
            f"{fmt_num(val)}\n{word} {col} across {len(used)} {'sheet' if len(used) == 1 else 'sheets'} of {path.name} "
            f"({_sheet_list_text(used)}), {len(nums):,} rows.",
            speak=f"{word} {col} across all sheets is {fmt_num(val)}.",
            suggestions=[("Open", "open it")],
        )
    t, err = _load(host, a, session)
    if t is None:
        return ToolResult(err, ok=False)
    if session is not None:
        session.last_paths = [t.path]
        session.last_records = []
    ci = match_column(t.header, want_col)
    if ci is None:
        return ToolResult(f"No column called “{want_col}” in {t.label}. Columns: {_cols_list(t.header)}.", ok=False)
    nums = [n for n in (to_number(r[ci]) for r in t.rows) if n is not None]
    col = t.header[ci]
    if not nums:
        return ToolResult(f"The {col} column in {t.label} has no numbers.", ok=False)
    val = _stat(op, nums)
    skipped = len(t.rows) - len(nums)
    note = f" {skipped:,} blank or non-number {'cell' if skipped == 1 else 'cells'} skipped." if skipped else ""
    return ToolResult(
        f"{fmt_num(val)}\n{word} {col} across {len(nums):,} {'row' if len(nums) == 1 else 'rows'} in {t.label}.{note}",
        speak=f"{word} {col} is {fmt_num(val)}.",
        suggestions=[("Open", "open it")],
    )


def run_sheet_calc(host: Any, intent: AgentIntent, session: Any) -> ToolResult:
    """Two-column math on a spreadsheet: add / subtract / multiply / divide (row-wise, then total).

    Also resolves a remembered formula name via ``args['formula_name']``.
    """
    a = dict(intent.args or {})
    formula_name = str(a.get("formula_name") or "").strip()
    expr = str(a.get("expression") or "").strip()
    op = str(a.get("op") or "").strip().lower()
    left = str(a.get("left") or a.get("column") or "").strip()
    right = str(a.get("right") or "").strip()

    if formula_name and (not op or not left or not right):
        try:
            from dropsort.agent.memory import find_formula, memory_for

            item = find_formula(memory_for(host), formula_name)
        except Exception:
            item = None
        if item is None:
            return ToolResult(
                f"I don't have a formula called “{formula_name}” yet.\n"
                "Teach me with: remember that profit is revenue minus cost",
                ok=False,
                suggestions=[("What do you remember?", "what do you remember")],
            )
        parsed = parse_formula_expr(item.value)
        if parsed is None:
            return ToolResult(f"I couldn't read the saved formula “{item.value}”.", ok=False)
        op, left, right = parsed
        expr = item.value
        a["formula_name"] = item.key

    if (not op or not left or not right) and expr:
        parsed = parse_formula_expr(expr)
        if parsed:
            op, left, right = parsed

    if op not in _BIN_OPS or not left or not right:
        return ToolResult(
            "Say something like “revenue minus cost in budget.xlsx”, or “add price and quantity in it”.",
            ok=False,
        )

    t, err = _load(host, a, session)
    if t is None:
        return ToolResult(err, ok=False)
    if session is not None:
        session.last_paths = [t.path]
        session.last_records = []

    li = match_column(t.header, left)
    ri = match_column(t.header, right)
    if li is None or ri is None:
        missing = []
        if li is None:
            missing.append(left)
        if ri is None:
            missing.append(right)
        return ToolResult(
            f"No column called “{'” / “'.join(missing)}” in {t.label}. Columns: {_cols_list(t.header)}.",
            ok=False,
        )

    sym, word, fn = _BIN_OPS[op]
    left_name, right_name = t.header[li], t.header[ri]
    pair_vals: List[float] = []
    skipped = 0
    for row in t.rows:
        a_n = to_number(row[li] if li < len(row) else None)
        b_n = to_number(row[ri] if ri < len(row) else None)
        if a_n is None or b_n is None:
            skipped += 1
            continue
        got = fn(a_n, b_n)
        if got is None:
            skipped += 1
            continue
        pair_vals.append(got)

    if not pair_vals:
        return ToolResult(
            f"No numeric row pairs for {left_name} {word} {right_name} in {t.label}.",
            ok=False,
        )

    total = sum(pair_vals)
    avg = total / len(pair_vals)
    note = f" {skipped:,} blank/non-number {'row' if skipped == 1 else 'rows'} skipped." if skipped else ""
    label = str(a.get("formula_name") or "").strip()
    title = f"{label}: " if label else ""
    body = (
        f"{fmt_num(total)}\n"
        f"{title}{left_name} {sym} {right_name} across {len(pair_vals):,} "
        f"{'row' if len(pair_vals) == 1 else 'rows'} in {t.label} "
        f"(row-wise, then summed). Average per row: {fmt_num(avg)}.{note}"
    )
    speak = f"{title or ''}{left_name} {word} {right_name} totals {fmt_num(total)}."

    # Stash for "remember this formula"
    if session is not None:
        session._last_sheet_formula = {  # type: ignore[attr-defined]
            "op": op,
            "left": left_name,
            "right": right_name,
            "expression": expr or f"{left_name} {word} {right_name}",
            "path": str(t.path),
        }

    chips = [("Open", "open it"), ("Columns", f"what columns are in {t.path.stem}")]
    if not label:
        chips.insert(0, ("Remember Formula", f"remember that result is {left_name} {word} {right_name}"))
    return ToolResult(body, speak=speak, suggestions=chips)


HANDLERS_EDIT = {act: run_edit for act in EDIT_ACTIONS}
HANDLERS_EDIT.update({"sheet_info": run_sheet_info, "sheet_stats": run_sheet_stats, "sheet_calc": run_sheet_calc})
PREVIEWS_EDIT = {act: preview_edit for act in EDIT_ACTIONS}
