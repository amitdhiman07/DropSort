"""Module 04 Analytics Report Generator (PDF, Excel OOXML, CSV) with privacy & formula safety."""

from __future__ import annotations

import csv
import html
import os
import zipfile
from dataclasses import dataclass, field
from datetime import datetime
from pathlib import Path
from typing import Callable, Dict, List, Optional, Sequence, Tuple

from dropsort.storage import MoveRecord
from dropsort.ui.widgets import format_bytes

REPORT_TEMPLATES: Tuple[Tuple[str, str, str], ...] = (
    ("workspace_summary", "Workspace summary", "Complete analytics"),
    ("storage_analysis", "Storage analysis", "File and storage details"),
    ("automation_report", "Automation report", "Rules and performance"),
    ("classification_ai", "Classification & AI", "Methods, topics and OCR"),
    ("activity_recovery", "Activity & recovery", "History and Undo"),
    ("custom", "Custom report", "User-selected sections"),
)

_FORMULA_PREFIXES = ("=", "+", "-", "@", "\t", "\r")


def sanitize_spreadsheet_cell(value: object) -> str:
    """Prevent spreadsheet formula injection in CSV and XLSX cells (ANV-31)."""
    text = str(value if value is not None else "")
    if text and text[0] in _FORMULA_PREFIXES:
        return "'" + text
    return text


def format_pct(val: Optional[float]) -> str:
    if val is None:
        return "N/A"
    return f"{val:.1f}%"


@dataclass
class ReportConfig:
    template: str = "workspace_summary"
    title: str = "Workspace Analytics Report"
    period_label: str = "Last 14 days"
    folder_scope: str = "All folders"
    fmt: str = "pdf"  # "pdf" | "xlsx" | "csv"
    include_paths: bool = False  # Off by default for privacy (AN-042, ANV-30)
    sections: List[str] = field(
        default_factory=lambda: [
            "summary",
            "activity",
            "storage",
            "automation",
            "classification",
            "recovery",
        ]
    )


def build_report_preview_text(
    summary: Dict[str, object],
    cfg: ReportConfig,
) -> str:
    """Build a structured text preview matching exact dashboard metrics & privacy toggles."""
    inv = dict(summary.get("inventory", {}))
    undo = dict(summary.get("undo_stats", {}))
    ai = dict(summary.get("ai_stats", {}))
    lines = [
        f"DropSort — {cfg.title}",
        f"Template: {cfg.template.replace('_', ' ').title()}  •  Period: {cfg.period_label}  •  Scope: {cfg.folder_scope}",
        "",
        "SNAPSHOT METRICS",
        f"• Files Organized: {int(summary.get('files_organized', 0))} (Unique: {int(summary.get('unique_files_organized', 0))})",
        f"• Data Moved (Historical): {format_bytes(int(summary.get('data_moved_bytes', 0)))}",
        f"• Current Storage Footprint: {format_bytes(int(inv.get('storage_footprint_bytes', 0)))} across {int(inv.get('managed_files', 0))} managed files",
        f"• Automation Rate: {format_pct(summary.get('automation_rate'))}  •  Success Rate: {format_pct(summary.get('success_rate'))}",  # type: ignore[arg-type]
        f"• Potential Duplicate Cleanup: {format_bytes(int(inv.get('duplicate_reclaim_bytes', 0)))} ({int(inv.get('duplicate_redundant', 0))} redundant copies)",
        f"• Restored Files: {int(undo.get('files_restored', 0))} across {int(undo.get('undo_batches', 0))} batch(es)",
    ]
    if "classification" in cfg.sections:
        lines.append(
            f"• AI Assisted Events: {int(ai.get('assisted_events', 0))}  •  AI Acceptance: {format_pct(ai.get('acceptance_rate'))}"  # type: ignore[arg-type]
        )
    lines.append("")
    if cfg.include_paths:
        lines.append("Privacy: Detailed filenames and full filesystem paths WILL be included.")
    else:
        lines.append("Privacy: Filenames and full paths are excluded from summary exports.")
    lines.append(f"Generated locally on {datetime.now().strftime('%Y-%m-%d %H:%M')}")
    return "\n".join(lines)


def _summary_rows(summary: Dict[str, object], cfg: ReportConfig) -> List[Tuple[str, str]]:
    inv = dict(summary.get("inventory", {}))
    ai = dict(summary.get("ai_stats", {}))
    ocr = dict(summary.get("ocr_stats", {}))
    undo = dict(summary.get("undo_stats", {}))
    rows: List[Tuple[str, str]] = [
        ("Report Title", cfg.title),
        ("Template", cfg.template),
        ("Period", cfg.period_label),
        ("Folder Scope", cfg.folder_scope),
        ("Storage Basis", "Current verified inventory snapshot + period activity"),
        ("Privacy Mode", "Filenames/paths included (opt-in)" if cfg.include_paths else "Anonymous summary (filenames omitted)"),
        ("Files Organized (Events)", str(int(summary.get("files_organized", 0)))),
        ("Unique Files Organized", str(int(summary.get("unique_files_organized", 0)))),
        ("Historical Data Moved (Bytes)", str(int(summary.get("data_moved_bytes", 0)))),
        ("Current Managed Files", str(int(inv.get("managed_files", 0)))),
        ("Current Storage Footprint (Bytes)", str(int(inv.get("storage_footprint_bytes", 0)))),
        ("Potential Duplicate Cleanup (Bytes)", str(int(inv.get("duplicate_reclaim_bytes", 0)))),
        ("Automation Rate", format_pct(summary.get("automation_rate"))),  # type: ignore[arg-type]
        ("Success Rate", format_pct(summary.get("success_rate"))),  # type: ignore[arg-type]
        ("Automatic Events", str(int(summary.get("automatic_count", 0)))),
        ("Manual / Assisted Events", str(int(summary.get("manual_count", 0)))),
        ("Terminal Failed Operations", str(int(summary.get("failed_count", 0)))),
        ("AI Assisted Events", str(int(ai.get("assisted_events", 0)))),
        ("AI Acceptance Rate", format_pct(ai.get("acceptance_rate"))),  # type: ignore[arg-type]
        ("OCR Successes", str(int(ocr.get("successes", 0)))),
        ("Files Restored", str(int(undo.get("files_restored", 0)))),
        ("Restoration Success Rate", format_pct(undo.get("restoration_success_rate"))),  # type: ignore[arg-type]
    ]
    return rows


def export_report_csv(
    output_path: Path,
    summary: Dict[str, object],
    cfg: ReportConfig,
    records: Optional[Sequence[MoveRecord]] = None,
) -> Path:
    output_path.parent.mkdir(parents=True, exist_ok=True)
    inv = dict(summary.get("inventory", {}))
    with open(output_path, "w", newline="", encoding="utf-8") as fh:
        writer = csv.writer(fh)
        writer.writerow(["Section", "Metric / Category", "Value / Count", "Bytes / Detail"])
        if "summary" in cfg.sections:
            for k, v in _summary_rows(summary, cfg):
                writer.writerow([sanitize_spreadsheet_cell("Summary"), sanitize_spreadsheet_cell(k), sanitize_spreadsheet_cell(v), ""])
        if "storage" in cfg.sections:
            for cat, cnt, bsum in summary.get("by_category", []):  # type: ignore[arg-type]
                writer.writerow([sanitize_spreadsheet_cell("Activity by Category"), sanitize_spreadsheet_cell(cat), cnt, bsum])
            for cat, cnt, bsum in inv.get("by_category", []):
                writer.writerow([sanitize_spreadsheet_cell("Current Inventory by Category"), sanitize_spreadsheet_cell(cat), cnt, bsum])
            for lbl, cnt, bsum in inv.get("size_buckets", []):
                writer.writerow([sanitize_spreadsheet_cell("Size Distribution"), sanitize_spreadsheet_cell(lbl), cnt, bsum])
        if "automation" in cfg.sections:
            for rname, matches, corrs, _ts in summary.get("rule_performance", []):  # type: ignore[arg-type]
                writer.writerow([sanitize_spreadsheet_cell("Rule Performance"), sanitize_spreadsheet_cell(rname), matches, f"{corrs} corrections"])
            for err_code, cnt in summary.get("failure_reasons", []):  # type: ignore[arg-type]
                writer.writerow([sanitize_spreadsheet_cell("Failure Analysis"), sanitize_spreadsheet_cell(err_code), cnt, ""])
        if "classification" in cfg.sections:
            for meth, cnt, bsum in summary.get("method_details", []):  # type: ignore[arg-type]
                writer.writerow([sanitize_spreadsheet_cell("Classification Method"), sanitize_spreadsheet_cell(meth), cnt, bsum])
            for sub, cnt, bsum in summary.get("by_pdf_subcategory", []):  # type: ignore[arg-type]
                writer.writerow([sanitize_spreadsheet_cell("PDF Topics"), sanitize_spreadsheet_cell(sub), cnt, bsum])
        if cfg.include_paths and records:
            writer.writerow([])
            writer.writerow(["Record ID", "Filename", "Category", "Original Path", "Destination Path", "Mode", "Status", "Bytes", "Timestamp"])
            for r in records:
                writer.writerow([
                    r.id,
                    sanitize_spreadsheet_cell(r.filename),
                    sanitize_spreadsheet_cell(f"{r.category}/{r.subcategory}" if r.subcategory else r.category),
                    sanitize_spreadsheet_cell(r.original_path),
                    sanitize_spreadsheet_cell(r.dest_path),
                    sanitize_spreadsheet_cell(r.execution_mode),
                    sanitize_spreadsheet_cell("Restored" if r.undone else r.terminal_status),
                    r.file_size,
                    sanitize_spreadsheet_cell(r.created_at),
                ])
    return output_path


def _xlsx_col_letter(idx: int) -> str:
    res = ""
    n = idx + 1
    while n > 0:
        n, rem = divmod(n - 1, 26)
        res = chr(65 + rem) + res
    return res


def _build_worksheet_xml(rows: List[List[object]]) -> str:
    body_parts = ['<?xml version="1.0" encoding="UTF-8" standalone="yes"?>']
    body_parts.append('<worksheet xmlns="http://schemas.openxmlformats.org/spreadsheetml/2006/main"><sheetData>')
    for r_idx, row in enumerate(rows, start=1):
        body_parts.append(f'<row r="{r_idx}">')
        for c_idx, val in enumerate(row):
            ref = f"{_xlsx_col_letter(c_idx)}{r_idx}"
            if isinstance(val, (int, float)) and not isinstance(val, bool):
                body_parts.append(f'<c r="{ref}" t="n"><v>{val}</v></c>')
            else:
                safe_txt = html.escape(sanitize_spreadsheet_cell(val), quote=False)
                body_parts.append(f'<c r="{ref}" t="inlineStr"><is><t>{safe_txt}</t></is></c>')
        body_parts.append("</row>")
    body_parts.append("</sheetData></worksheet>")
    return "".join(body_parts)


def export_report_xlsx(
    output_path: Path,
    summary: Dict[str, object],
    cfg: ReportConfig,
    records: Optional[Sequence[MoveRecord]] = None,
) -> Path:
    """Write a clean multi-worksheet OOXML Excel (.xlsx) workbook using stdlib zipfile."""
    output_path.parent.mkdir(parents=True, exist_ok=True)
    inv = dict(summary.get("inventory", {}))

    sheets: List[Tuple[str, List[List[object]]]] = []
    sum_rows: List[List[object]] = [["Metric", "Value"]]
    for k, v in _summary_rows(summary, cfg):
        sum_rows.append([k, v])
    sheets.append(("Summary", sum_rows))

    cat_rows: List[List[object]] = [["Scope", "Category", "Files", "Bytes"]]
    for cat, cnt, bsum in summary.get("by_category", []):  # type: ignore[arg-type]
        cat_rows.append(["Historical Period", cat, cnt, bsum])
    for cat, cnt, bsum in inv.get("by_category", []):
        cat_rows.append(["Current Inventory", cat, cnt, bsum])
    sheets.append(("Categories", cat_rows))

    auto_rows: List[List[object]] = [["Group", "Name", "Count", "Detail"]]
    for meth, cnt, bsum in summary.get("method_details", []):  # type: ignore[arg-type]
        auto_rows.append(["Method", meth, cnt, f"{bsum} bytes"])
    for rname, matches, corrs, _ in summary.get("rule_performance", []):  # type: ignore[arg-type]
        auto_rows.append(["Rule", rname, matches, f"{corrs} corrections"])
    for ecode, cnt in summary.get("failure_reasons", []):  # type: ignore[arg-type]
        auto_rows.append(["Failure", ecode, cnt, "terminal failure"])
    sheets.append(("Automation_AI", auto_rows))

    if cfg.include_paths and records:
        rec_rows: List[List[object]] = [
            ["ID", "Filename", "Category", "Original Path", "Destination Path", "Mode", "Status", "Bytes", "Timestamp"]
        ]
        for r in records:
            rec_rows.append([
                r.id,
                r.filename,
                f"{r.category}/{r.subcategory}" if r.subcategory else r.category,
                r.original_path,
                r.dest_path,
                r.execution_mode,
                "Restored" if r.undone else r.terminal_status,
                r.file_size,
                r.created_at,
            ])
        sheets.append(("Detailed_Records", rec_rows))

    content_overrides = [
        f'<Override PartName="/xl/worksheets/sheet{i}.xml" ContentType="application/vnd.openxmlformats-officedocument.spreadsheetml.worksheet+xml"/>'
        for i in range(1, len(sheets) + 1)
    ]
    sheet_tags = [
        f'<sheet name="{html.escape(name[:31])}" sheetId="{i}" r:id="rId{i}"/>'
        for i, (name, _) in enumerate(sheets, start=1)
    ]
    wb_rels = [
        f'<Relationship Id="rId{i}" Type="http://schemas.openxmlformats.org/officeDocument/2006/relationships/worksheet" Target="worksheets/sheet{i}.xml"/>'
        for i in range(1, len(sheets) + 1)
    ]

    with zipfile.ZipFile(output_path, "w", compression=zipfile.ZIP_DEFLATED) as zf:
        zf.writestr(
            "[Content_Types].xml",
            '<?xml version="1.0" encoding="UTF-8" standalone="yes"?>'
            '<Types xmlns="http://schemas.openxmlformats.org/package/2006/content-types">'
            '<Default Extension="rels" ContentType="application/vnd.openxmlformats-package.relationships+xml"/>'
            '<Default Extension="xml" ContentType="application/xml"/>'
            '<Override PartName="/xl/workbook.xml" ContentType="application/vnd.openxmlformats-officedocument.spreadsheetml.sheet.main+xml"/>'
            + "".join(content_overrides)
            + "</Types>",
        )
        zf.writestr(
            "_rels/.rels",
            '<?xml version="1.0" encoding="UTF-8" standalone="yes"?>'
            '<Relationships xmlns="http://schemas.openxmlformats.org/package/2006/relationships">'
            '<Relationship Id="rId1" Type="http://schemas.openxmlformats.org/officeDocument/2006/relationships/officeDocument" Target="xl/workbook.xml"/>'
            "</Relationships>",
        )
        zf.writestr(
            "xl/workbook.xml",
            '<?xml version="1.0" encoding="UTF-8" standalone="yes"?>'
            '<workbook xmlns="http://schemas.openxmlformats.org/spreadsheetml/2006/main" '
            'xmlns:r="http://schemas.openxmlformats.org/officeDocument/2006/relationships">'
            f'<sheets>{"".join(sheet_tags)}</sheets></workbook>',
        )
        zf.writestr(
            "xl/_rels/workbook.xml.rels",
            '<?xml version="1.0" encoding="UTF-8" standalone="yes"?>'
            '<Relationships xmlns="http://schemas.openxmlformats.org/package/2006/relationships">'
            + "".join(wb_rels)
            + "</Relationships>",
        )
        for idx, (_, rows) in enumerate(sheets, start=1):
            zf.writestr(f"xl/worksheets/sheet{idx}.xml", _build_worksheet_xml(rows))
    return output_path


def export_report_pdf(
    output_path: Path,
    summary: Dict[str, object],
    cfg: ReportConfig,
    records: Optional[Sequence[MoveRecord]] = None,
) -> Path:
    """Render a typographic local PDF summary report using PySide6 QPdfWriter."""
    from PySide6.QtCore import QRect, Qt
    from PySide6.QtGui import QColor, QFont, QPageSize, QPainter, QPdfWriter

    output_path.parent.mkdir(parents=True, exist_ok=True)
    writer = QPdfWriter(str(output_path))
    writer.setPageSize(QPageSize(QPageSize.PageSizeId.A4))
    writer.setResolution(96)

    p = QPainter(writer)
    w = writer.width()
    h = writer.height()
    margin = 48
    y = 48

    def _draw_heading(txt: str, size: int = 13) -> None:
        nonlocal y
        f = QFont(p.font())
        f.setPixelSize(size)
        f.setWeight(QFont.Weight.Bold)
        p.setFont(f)
        p.setPen(QColor("#0F172A"))
        p.drawText(QRect(margin, y, w - margin * 2, size + 10), Qt.AlignmentFlag.AlignLeft | Qt.AlignmentFlag.AlignVCenter, txt)
        y += size + 14

    def _draw_line(left: str, right: str) -> None:
        nonlocal y
        if y > h - 80:
            writer.newPage()
            y = 48
        f = QFont(p.font())
        f.setPixelSize(11)
        f.setWeight(QFont.Weight.Normal)
        p.setFont(f)
        p.setPen(QColor("#334155"))
        p.drawText(QRect(margin, y, int((w - margin * 2) * 0.65), 18), Qt.AlignmentFlag.AlignLeft | Qt.AlignmentFlag.AlignVCenter, left)
        p.setPen(QColor("#0F172A"))
        p.drawText(QRect(margin + int((w - margin * 2) * 0.65), y, int((w - margin * 2) * 0.35), 18), Qt.AlignmentFlag.AlignRight | Qt.AlignmentFlag.AlignVCenter, right)
        y += 20

    f_brand = QFont(p.font())
    f_brand.setPixelSize(11)
    f_brand.setWeight(QFont.Weight.Bold)
    p.setFont(f_brand)
    p.setPen(QColor("#1684E8"))
    p.drawText(QRect(margin, y, 220, 16), Qt.AlignmentFlag.AlignLeft, "DropSort Local Analytics Report")
    y += 22

    _draw_heading(cfg.title, size=20)
    f_sub = QFont(p.font())
    f_sub.setPixelSize(11)
    p.setFont(f_sub)
    p.setPen(QColor("#64748B"))
    p.drawText(
        QRect(margin, y, w - margin * 2, 18),
        Qt.AlignmentFlag.AlignLeft,
        f"Period: {cfg.period_label}  •  Scope: {cfg.folder_scope}  •  Generated {datetime.now().strftime('%Y-%m-%d %H:%M')}",
    )
    y += 30

    _draw_heading("Key Summary Metrics", size=13)
    for k, v in _summary_rows(summary, cfg)[6:]:
        _draw_line(k, v)

    cats = list(summary.get("by_category", []))  # type: ignore[arg-type]
    if cats:
        y += 12
        _draw_heading("Category Breakdown (Historical Period)", size=13)
        for cat, cnt, bsum in cats[:12]:
            _draw_line(str(cat), f"{cnt} file(s) • {format_bytes(int(bsum))}")

    if cfg.include_paths and records:
        y += 12
        _draw_heading("Detailed Operation Records (Opt-In)", size=13)
        for rec in list(records)[:80]:
            _draw_line(f"{rec.filename} ({rec.category})", str(Path(rec.dest_path)))

    p.end()
    return output_path


def generate_report(
    output_path: Path,
    summary: Dict[str, object],
    cfg: ReportConfig,
    records: Optional[Sequence[MoveRecord]] = None,
    progress_cb: Optional[Callable[[int, str], None]] = None,
) -> Path:
    if progress_cb:
        progress_cb(25, f"Preparing {cfg.title}...")
    fmt = cfg.fmt.lower().strip()
    if fmt == "xlsx" or output_path.suffix.lower() == ".xlsx":
        out = export_report_xlsx(output_path, summary, cfg, records=records)
    elif fmt == "pdf" or output_path.suffix.lower() == ".pdf":
        out = export_report_pdf(output_path, summary, cfg, records=records)
    else:
        out = export_report_csv(output_path, summary, cfg, records=records)
    if progress_cb:
        progress_cb(100, f"Saved {out.name}")
    return out
