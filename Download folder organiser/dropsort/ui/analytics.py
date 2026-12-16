"""Detailed Analytics dashboard with 14-day activity chart, category/storage split, and CSV/JSON export."""

from __future__ import annotations

import csv
import json
from pathlib import Path
from typing import Callable, Dict, List, Optional, Tuple

from PySide6.QtCore import QEvent, QRect, QRectF, Qt
from PySide6.QtGui import QColor, QFont, QFontMetrics, QMouseEvent, QPainter, QPen
from PySide6.QtWidgets import (
    QFileDialog,
    QFrame,
    QHBoxLayout,
    QLabel,
    QPushButton,
    QScrollArea,
    QToolTip,
    QVBoxLayout,
    QWidget,
)

from dropsort.ui.theme import Palette, category_color
from dropsort.ui.widgets import StatTile, format_bytes

_FRIENDLY_METHODS = {
    "extension": "File extension",
    "screenshot-detector": "Screenshot detector",
    "rules": "PDF keyword rules",
    "ocr+rules": "OCR + PDF rules",
    "pdf-rules": "PDF keyword rules",
    "pdf-text": "PDF content analysis",
    "custom-keyword": "Custom filename rule",
    "origin-domain": "Download source site",
    "ocr": "Tesseract OCR",
    "ollama": "Local Ollama AI",
    "encrypted": "Encrypted PDF filename",
    "corrupt": "Safe corrupt-PDF fallback",
    "large-pdf": "Large PDF fast-path",
    "fallback": "Fallback rule",
}


class ActivityBarChart(QWidget):
    """Crisp custom-painted 14-day sorting volume chart with hover tooltips."""

    def __init__(self, palette: Palette) -> None:
        super().__init__()
        self.palette = palette
        self._series: List[Tuple[str, int, int]] = []
        self._bar_rects: List[QRect] = []
        self._hover_idx = -1
        self.setMinimumHeight(175)
        self.setMouseTracking(True)

    def set_series(self, series: List[Tuple[str, int, int]]) -> None:
        self._series = list(series)
        self._hover_idx = -1
        self.update()

    def apply_palette(self, palette: Palette) -> None:
        self.palette = palette
        self.update()

    def leaveEvent(self, event) -> None:  # noqa: N802
        if self._hover_idx != -1:
            self._hover_idx = -1
            self.update()
        super().leaveEvent(event)

    def mouseMoveEvent(self, event: QMouseEvent) -> None:  # noqa: N802
        pos = event.position().toPoint()
        hit = -1
        for idx, rect in enumerate(self._bar_rects):
            col_band = QRect(rect.left() - 4, 10, rect.width() + 8, self.height() - 28)
            if col_band.contains(pos):
                hit = idx
                break
        if hit != self._hover_idx:
            self._hover_idx = hit
            self.update()
        super().mouseMoveEvent(event)

    def event(self, event: QEvent) -> bool:
        if event.type() == QEvent.Type.ToolTip and 0 <= self._hover_idx < len(self._series):
            label, count, bsum = self._series[self._hover_idx]
            tip = f"{label}: {count} file(s) • {format_bytes(bsum)}"
            QToolTip.showText(self.mapToGlobal(event.pos()), tip, self)  # type: ignore[attr-defined]
            return True
        return super().event(event)

    def paintEvent(self, event) -> None:  # noqa: N802
        p = QPainter(self)
        p.setRenderHint(QPainter.RenderHint.Antialiasing)
        w, h = self.width(), self.height()
        left_pad, right_pad, top_pad, bot_pad = 10, 10, 14, 28
        plot_w = max(40, w - left_pad - right_pad)
        plot_h = max(40, h - top_pad - bot_pad)
        base_y = top_pad + plot_h

        # Subtle baseline
        p.setPen(QPen(QColor(self.palette.border), 1))
        p.drawLine(left_pad, base_y, w - right_pad, base_y)

        self._bar_rects = []
        if not self._series:
            p.end()
            return

        max_cnt = max((c for _, c, _ in self._series), default=1) or 1
        n = len(self._series)
        step = plot_w / float(n)
        bar_w = max(8, min(26, int(step * 0.52)))

        label_font = QFont(p.font())
        label_font.setPixelSize(10)
        p.setFont(label_font)

        for idx, (day_lbl, count, _bsum) in enumerate(self._series):
            cx = left_pad + int(idx * step + step / 2.0)
            bh = max(4, int((count / float(max_cnt)) * (plot_h - 14))) if count > 0 else 2
            bx = cx - bar_w // 2
            by = base_y - bh
            bar_rect = QRect(bx, by, bar_w, bh)
            self._bar_rects.append(bar_rect)

            if count == 0:
                color = QColor(self.palette.border_subtle)
            elif idx == self._hover_idx:
                color = QColor("#0056D6")
            else:
                color = QColor("#1680FB")

            p.setPen(Qt.PenStyle.NoPen)
            p.setBrush(color)
            p.drawRoundedRect(QRectF(bar_rect), 4.0, 4.0)

            # Value label above hovered bar or peak bar
            if idx == self._hover_idx and count > 0:
                p.setPen(QColor(self.palette.text_primary))
                p.drawText(QRect(cx - 18, by - 16, 36, 14), Qt.AlignmentFlag.AlignCenter, str(count))

            # Draw sparse day ticks so x-axis stays uncluttered
            if idx in (0, n // 2, n - 1) or idx == self._hover_idx:
                p.setPen(QColor(self.palette.text_primary if idx == self._hover_idx else self.palette.text_muted))
                p.drawText(QRect(cx - 26, base_y + 6, 52, 16), Qt.AlignmentFlag.AlignCenter, day_lbl)

        p.end()


class BreakdownBarsWidget(QWidget):
    """Lightweight custom-painted horizontal bar breakdown card content."""

    def __init__(self, palette: Palette) -> None:
        super().__init__()
        self.palette = palette
        self._items: List[Tuple[str, int, str, str]] = []  # (label, value, right_text, hex_color)
        self.setMinimumHeight(140)

    def set_items(self, items: List[Tuple[str, int, str, str]]) -> None:
        self._items = list(items)
        min_h = max(84, len(self._items) * 34 + 8)
        self.setMinimumHeight(min_h)
        self.update()

    def apply_palette(self, palette: Palette) -> None:
        self.palette = palette
        self.update()

    def paintEvent(self, event) -> None:  # noqa: N802
        p = QPainter(self)
        p.setRenderHint(QPainter.RenderHint.Antialiasing)
        if not self._items:
            p.setPen(QColor(self.palette.text_muted))
            p.drawText(self.rect(), Qt.AlignmentFlag.AlignCenter, "No organized data recorded yet.")
            p.end()
            return

        total = sum(v for _, v, _, _ in self._items) or 1
        max_val = max((v for _, v, _, _ in self._items), default=1) or 1
        w = self.width()

        lbl_font = QFont(p.font())
        lbl_font.setPixelSize(12)
        lbl_font.setWeight(QFont.Weight.Medium)
        meta_font = QFont(p.font())
        meta_font.setPixelSize(11)

        y = 4
        for label, val, right_txt, hex_col in self._items:
            pct = int(round((val / float(total)) * 100))
            p.setFont(lbl_font)
            p.setPen(QColor(self.palette.text_primary))
            fm = QFontMetrics(lbl_font)
            left_rect = QRect(0, y, max(80, w - 150), 16)
            p.drawText(
                left_rect,
                Qt.AlignmentFlag.AlignLeft | Qt.AlignmentFlag.AlignVCenter,
                fm.elidedText(label, Qt.TextElideMode.ElideRight, left_rect.width()),
            )

            p.setFont(meta_font)
            p.setPen(QColor(self.palette.text_muted))
            p.drawText(
                QRect(w - 150, y, 150, 16),
                Qt.AlignmentFlag.AlignRight | Qt.AlignmentFlag.AlignVCenter,
                f"{right_txt} ({pct}%)",
            )

            track = QRectF(0, y + 19, w, 6)
            p.setPen(Qt.PenStyle.NoPen)
            p.setBrush(QColor(self.palette.bg_input))
            p.drawRoundedRect(track, 3.0, 3.0)

            fill_w = max(8.0, (val / float(max_val)) * w) if val > 0 else 0.0
            if fill_w > 0:
                p.setBrush(QColor(hex_col))
                p.drawRoundedRect(QRectF(0, y + 19, fill_w, 6), 3.0, 3.0)

            y += 34

        p.end()


class AnalyticsPage(QWidget):
    """Detailed, theme-aware Analytics dashboard for DropSort."""

    def __init__(
        self,
        palette: Palette,
        on_reveal: Callable[[Path], None],
        on_export_notice: Optional[Callable[[str], None]] = None,
        on_open_duplicates: Optional[Callable[[], None]] = None,
    ) -> None:
        super().__init__()
        self.palette = palette
        self._on_reveal = on_reveal
        self._on_export_notice = on_export_notice
        self._on_open_duplicates = on_open_duplicates
        self._last_summary: Dict[str, object] = {}

        outer = QVBoxLayout(self)
        outer.setContentsMargins(0, 0, 0, 0)
        outer.setSpacing(14)

        # Header action bar
        top_bar = QHBoxLayout()
        top_bar.setSpacing(8)
        self.scope_lbl = QLabel("All watched folders • Last 14 days activity")
        self.scope_lbl.setObjectName("SectionSub")
        top_bar.addWidget(self.scope_lbl)
        top_bar.addStretch()

        if on_open_duplicates is not None:
            dup_btn = QPushButton("Duplicate Radar")
            dup_btn.setObjectName("OutlinedBtn")
            dup_btn.setCursor(Qt.CursorShape.PointingHandCursor)
            dup_btn.clicked.connect(on_open_duplicates)
            top_bar.addWidget(dup_btn)

        export_btn = QPushButton("Export Report")
        export_btn.setObjectName("OutlinedBtn")
        export_btn.setCursor(Qt.CursorShape.PointingHandCursor)
        export_btn.clicked.connect(self._export_report)
        top_bar.addWidget(export_btn)
        outer.addLayout(top_bar)

        scroll = QScrollArea()
        scroll.setWidgetResizable(True)
        scroll.setHorizontalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOff)
        body = QWidget()
        body.setObjectName("ScrollContainer")
        b_lay = QVBoxLayout(body)
        b_lay.setContentsMargins(0, 4, 8, 16)
        b_lay.setSpacing(16)

        # KPI Row
        kpi_row = QHBoxLayout()
        kpi_row.setSpacing(14)
        self.kpi_total = StatTile("Total organized", "#0B7A4B", palette, icon_name="latest")
        self.kpi_size = StatTile("Storage sorted", "#1680FB", palette, icon_name="analytics")
        self.kpi_top = StatTile("Top category", "#7B61FF", palette, icon_name="layers")
        self.kpi_conf = StatTile("Avg confidence", "#F24E1E", palette, icon_name="rules")
        for tile in (self.kpi_total, self.kpi_size, self.kpi_top, self.kpi_conf):
            kpi_row.addWidget(tile, stretch=1)
        b_lay.addLayout(kpi_row)

        # 14-day Activity Card
        self.chart_sheet = QFrame()
        self.chart_sheet.setObjectName("SurfaceSheet")
        c_lay = QVBoxLayout(self.chart_sheet)
        c_lay.setContentsMargins(20, 16, 20, 16)
        c_lay.setSpacing(8)
        self.chart_title = QLabel("14-Day Sorting Activity")
        self.chart_title.setStyleSheet("font-size: 14px; font-weight: 600;")
        c_lay.addWidget(self.chart_title)
        self.activity_chart = ActivityBarChart(palette)
        c_lay.addWidget(self.activity_chart)
        b_lay.addWidget(self.chart_sheet)

        # Split Row: Categories vs PDF Subfolders / Methods
        split = QHBoxLayout()
        split.setSpacing(14)

        self.cat_sheet = QFrame()
        self.cat_sheet.setObjectName("SurfaceSheet")
        cat_lay = QVBoxLayout(self.cat_sheet)
        cat_lay.setContentsMargins(20, 16, 20, 16)
        cat_lay.setSpacing(10)
        self.cat_hdr = QLabel("Categories & Storage")
        self.cat_hdr.setStyleSheet("font-size: 14px; font-weight: 600;")
        cat_lay.addWidget(self.cat_hdr)
        self.cat_bars = BreakdownBarsWidget(palette)
        cat_lay.addWidget(self.cat_bars)
        cat_lay.addStretch()
        split.addWidget(self.cat_sheet, stretch=1)

        self.pdf_sheet = QFrame()
        self.pdf_sheet.setObjectName("SurfaceSheet")
        pdf_lay = QVBoxLayout(self.pdf_sheet)
        pdf_lay.setContentsMargins(20, 16, 20, 16)
        pdf_lay.setSpacing(10)
        self.pdf_hdr = QLabel("PDF Topics & Detection Methods")
        self.pdf_hdr.setStyleSheet("font-size: 14px; font-weight: 600;")
        pdf_lay.addWidget(self.pdf_hdr)
        self.pdf_bars = BreakdownBarsWidget(palette)
        pdf_lay.addWidget(self.pdf_bars)
        self.methods_lbl = QLabel("")
        self.methods_lbl.setWordWrap(True)
        pdf_lay.addWidget(self.methods_lbl)
        pdf_lay.addStretch()
        split.addWidget(self.pdf_sheet, stretch=1)
        b_lay.addLayout(split)

        # Bottom Row: Folder Breakdown & Largest Files
        bottom_split = QHBoxLayout()
        bottom_split.setSpacing(14)

        self.folder_sheet = QFrame()
        self.folder_sheet.setObjectName("SurfaceSheet")
        f_lay = QVBoxLayout(self.folder_sheet)
        f_lay.setContentsMargins(20, 16, 20, 16)
        f_lay.setSpacing(10)
        self.folder_hdr = QLabel("Watched Folders")
        self.folder_hdr.setStyleSheet("font-size: 14px; font-weight: 600;")
        f_lay.addWidget(self.folder_hdr)
        self.folder_bars = BreakdownBarsWidget(palette)
        f_lay.addWidget(self.folder_bars)
        f_lay.addStretch()
        bottom_split.addWidget(self.folder_sheet, stretch=1)

        self.large_sheet = QFrame()
        self.large_sheet.setObjectName("SurfaceSheet")
        l_lay = QVBoxLayout(self.large_sheet)
        l_lay.setContentsMargins(20, 16, 20, 16)
        l_lay.setSpacing(10)
        self.large_hdr = QLabel("Largest Organized Files")
        self.large_hdr.setStyleSheet("font-size: 14px; font-weight: 600;")
        l_lay.addWidget(self.large_hdr)
        self.large_rows_layout = QVBoxLayout()
        self.large_rows_layout.setSpacing(6)
        l_lay.addLayout(self.large_rows_layout)
        l_lay.addStretch()
        bottom_split.addWidget(self.large_sheet, stretch=1)
        b_lay.addLayout(bottom_split)

        scroll.setWidget(body)
        outer.addWidget(scroll, stretch=1)
        self.apply_palette(palette)

    def apply_palette(self, palette: Palette) -> None:
        self.palette = palette
        for tile in (self.kpi_total, self.kpi_size, self.kpi_top, self.kpi_conf):
            tile.apply_palette(palette)
        self.activity_chart.apply_palette(palette)
        self.cat_bars.apply_palette(palette)
        self.pdf_bars.apply_palette(palette)
        self.folder_bars.apply_palette(palette)
        for lbl in (self.chart_title, self.cat_hdr, self.pdf_hdr, self.folder_hdr, self.large_hdr):
            lbl.setStyleSheet(f"color: {palette.text_primary}; font-size: 14px; font-weight: 600; background: transparent;")
        self.methods_lbl.setStyleSheet(f"color: {palette.text_muted}; font-size: 11.5px; background: transparent;")

    def update_data(self, summary: Dict[str, object], scope_name: str = "All watched folders") -> None:
        self._last_summary = summary
        self.scope_lbl.setText(f"{scope_name} • Last 14 days activity")

        total_sorted = int(summary.get("total_sorted", 0))  # type: ignore[arg-type]
        total_bytes = int(summary.get("total_bytes", 0))  # type: ignore[arg-type]
        total_restored = int(summary.get("total_restored", 0))  # type: ignore[arg-type]
        avg_conf = float(summary.get("avg_confidence", 0.0))  # type: ignore[arg-type]
        by_cat: List[Tuple[str, int, int]] = summary.get("by_category", [])  # type: ignore[assignment]
        by_pdf: List[Tuple[str, int, int]] = summary.get("by_pdf_subcategory", [])  # type: ignore[assignment]
        by_method: List[Tuple[str, int]] = summary.get("by_method", [])  # type: ignore[assignment]
        by_folder: List[Tuple[str, int, int]] = summary.get("by_folder", [])  # type: ignore[assignment]
        daily: List[Tuple[str, int, int]] = summary.get("daily_series", [])  # type: ignore[assignment]
        largest: List[Tuple[str, str, int, str]] = summary.get("largest_files", [])  # type: ignore[assignment]

        last7_cnt = sum(c for _, c, _ in daily[-7:]) if daily else 0
        prev7_cnt = sum(c for _, c, _ in daily[-14:-7]) if len(daily) > 7 else 0
        if prev7_cnt > 0:
            diff_pct = ((last7_cnt - prev7_cnt) / float(prev7_cnt)) * 100.0
            total_delta = f"▲ {abs(diff_pct):.0f}%" if diff_pct >= 0 else f"▼ {abs(diff_pct):.1f}%"
            total_tone = "up" if diff_pct >= 0 else "down"
            total_sub = f"{total_restored} restored • vs last week"
        elif last7_cnt > 0:
            total_delta = f"▲ {last7_cnt}"
            total_tone = "up"
            total_sub = f"{total_restored} restored • this week"
        else:
            total_delta = "0%"
            total_tone = "neutral"
            total_sub = f"{total_restored} restored/undone"
        self.kpi_total.set_data(total_sorted, total_sub, delta_text=total_delta, delta_tone=total_tone)

        last7_b = sum(b for _, _, b in daily[-7:]) if daily else 0
        prev7_b = sum(b for _, _, b in daily[-14:-7]) if len(daily) > 7 else 0
        self.kpi_size.count_lbl.setText(format_bytes(total_bytes))
        self.kpi_size.sub_lbl.setText(f"{len(by_cat)} active categories")
        self.kpi_size.set_doc_count(len(by_cat))
        if prev7_b > 0:
            b_pct = ((last7_b - prev7_b) / float(prev7_b)) * 100.0
            self.kpi_size.set_trend(
                f"▲ {abs(b_pct):.0f}%" if b_pct >= 0 else f"▼ {abs(b_pct):.1f}%",
                "up" if b_pct >= 0 else "down",
            )
        else:
            self.kpi_size.set_trend(f"{len(by_cat)} types", "neutral")

        if by_cat:
            top_name, top_cnt, top_b = by_cat[0]
            share = int(round((top_cnt / float(total_sorted or 1)) * 100))
            self.kpi_top.count_lbl.setText(top_name)
            self.kpi_top.sub_lbl.setText(f"{top_cnt} file(s) • {format_bytes(top_b)}")
            self.kpi_top.set_trend(f"{share}%", "up")
            self.kpi_top.set_doc_count(top_cnt)
        else:
            self.kpi_top.count_lbl.setText("—")
            self.kpi_top.sub_lbl.setText("No files yet")
            self.kpi_top.set_trend("—", "neutral")
            self.kpi_top.set_doc_count(0)
        conf_pct = int(round(avg_conf * 100)) if total_sorted else 0
        self.kpi_conf.set_data(
            conf_pct,
            "accuracy • Trash-only",
            delta_text=f"▲ {conf_pct}%" if conf_pct >= 75 else (f"{conf_pct}%" if conf_pct else "—"),
            delta_tone="up" if conf_pct >= 75 else "neutral",
        )

        self.activity_chart.set_series(daily)

        cat_items = [
            (cat, cnt, f"{cnt} • {format_bytes(bsum)}", category_color(cat, self.palette.name))
            for cat, cnt, bsum in by_cat[:7]
        ]
        self.cat_bars.set_items(cat_items)

        pdf_items = [
            (sub, cnt, f"{cnt} • {format_bytes(bsum)}", "#E03E2D" if self.palette.name == "light" else "#FF6B5B")
            for sub, cnt, bsum in by_pdf[:6]
        ]
        self.pdf_bars.set_items(pdf_items)

        if by_method:
            parts = [f"{_FRIENDLY_METHODS.get(m, m)}: {cnt}" for m, cnt in by_method[:5]]
            self.methods_lbl.setText("Detection methods: " + "  •  ".join(parts))
        else:
            self.methods_lbl.setText("Detection methods will appear as files are organized.")

        folder_items = [
            (Path(root).name or root or "Downloads", cnt, f"{cnt} • {format_bytes(bsum)}", "#1680FB")
            for root, cnt, bsum in by_folder[:6]
        ]
        self.folder_bars.set_items(folder_items)

        while self.large_rows_layout.count():
            item = self.large_rows_layout.takeAt(0)
            w = item.widget()
            if w is not None:
                w.hide()
                w.setParent(None)
                w.deleteLater()

        if not largest:
            lbl = QLabel("No files organized yet.")
            lbl.setStyleSheet(f"color: {self.palette.text_muted}; font-size: 12px;")
            self.large_rows_layout.addWidget(lbl)
        else:
            for fname, cat_txt, fsize, dest_path_str in largest:
                row_w = QWidget()
                r_lay = QHBoxLayout(row_w)
                r_lay.setContentsMargins(0, 2, 0, 2)
                r_lay.setSpacing(8)
                name_btn = QPushButton(fname)
                name_btn.setObjectName("TextBtn")
                name_btn.setStyleSheet("padding: 2px 4px; font-size: 12px; text-align: left;")
                name_btn.setCursor(Qt.CursorShape.PointingHandCursor)
                name_btn.setToolTip(f"{cat_txt} — Click to show in folder")
                p = Path(dest_path_str)
                name_btn.clicked.connect(lambda _c=False, path=p: self._on_reveal(path))
                r_lay.addWidget(name_btn, stretch=1)
                meta_lbl = QLabel(f"{cat_txt} • {format_bytes(fsize)}")
                meta_lbl.setStyleSheet(f"color: {self.palette.text_muted}; font-size: 11.5px;")
                r_lay.addWidget(meta_lbl)
                self.large_rows_layout.addWidget(row_w)

    def _export_report(self) -> None:
        if not self._last_summary:
            return
        file_path, selected_filter = QFileDialog.getSaveFileName(
            self,
            "Export DropSort Analytics Report",
            str(Path.home() / "dropsort_analytics.json"),
            "JSON Report (*.json);;CSV Category Summary (*.csv)",
        )
        if not file_path:
            return
        target = Path(file_path)
        if target.suffix.lower() == ".csv" or "CSV" in selected_filter:
            with target.open("w", newline="", encoding="utf-8") as fh:
                writer = csv.writer(fh)
                writer.writerow(["Category", "Files Organized", "Bytes"])
                for cat, cnt, bsum in self._last_summary.get("by_category", []):  # type: ignore[arg-type]
                    writer.writerow([cat, cnt, bsum])
        else:
            target.write_text(json.dumps(self._last_summary, indent=2), encoding="utf-8")
        if self._on_export_notice:
            self._on_export_notice(f"Exported analytics report to {target.name}")
