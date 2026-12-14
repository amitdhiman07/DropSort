"""Clean Duplicate Radar review dialog (safe ask-before-OS-Trash reclaim)."""

from __future__ import annotations

from pathlib import Path
from typing import List, Optional, Tuple

from PySide6.QtCore import Qt
from PySide6.QtWidgets import (
    QCheckBox,
    QDialog,
    QFrame,
    QHBoxLayout,
    QLabel,
    QPushButton,
    QScrollArea,
    QVBoxLayout,
    QWidget,
)

from dropsort.organizer import DuplicateCluster
from dropsort.storage import MoveRecord
from dropsort.ui.theme import Palette
from dropsort.ui.widgets import format_bytes


class DuplicateRadarDialog(QDialog):
    """Review exact SHA-256 duplicates across sorted folders and safely move extras to OS Trash."""

    def __init__(
        self,
        palette: Palette,
        clusters: List[DuplicateCluster],
        parent: Optional[QWidget] = None,
    ) -> None:
        super().__init__(parent)
        self.palette = palette
        self.clusters = clusters
        self._checks: List[Tuple[QCheckBox, MoveRecord]] = []

        self.setWindowTitle("Duplicate Radar")
        self.setFixedWidth(560)
        self.setMaximumHeight(640)
        self.setModal(True)

        root = QVBoxLayout(self)
        root.setContentsMargins(20, 18, 20, 18)
        root.setSpacing(12)

        total_redundant = sum(len(c.redundant_records) for c in clusters)
        total_bytes = sum(c.reclaim_bytes for c in clusters)

        hdr = QHBoxLayout()
        hdr_col = QVBoxLayout()
        hdr_col.setSpacing(2)
        title = QLabel("Duplicate Radar")
        title.setStyleSheet(f"color: {palette.text_primary}; font-size: 16.5px; font-weight: 700;")
        sub = QLabel(
            f"{total_redundant} exact duplicate copy(s) across {len(clusters)} group(s) — "
            "DropSort keeps one clean copy and moves checked extras safely to OS Trash."
        )
        sub.setWordWrap(True)
        sub.setStyleSheet(f"color: {palette.text_muted}; font-size: 12px;")
        hdr_col.addWidget(title)
        hdr_col.addWidget(sub)
        hdr.addLayout(hdr_col, stretch=1)

        self.reclaim_pill = QLabel(f"Recoverable: {format_bytes(total_bytes)}")
        self.reclaim_pill.setStyleSheet(
            f"background-color: {palette.bg_pill_active}; color: {palette.text_pill_active}; "
            "border-radius: 12px; padding: 5px 12px; font-size: 11.5px; font-weight: 700;"
        )
        hdr.addWidget(self.reclaim_pill, alignment=Qt.AlignmentFlag.AlignTop)
        root.addLayout(hdr)

        scroll = QScrollArea()
        scroll.setWidgetResizable(True)
        scroll.setHorizontalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOff)
        body = QWidget()
        body.setObjectName("ScrollContainer")
        b_lay = QVBoxLayout(body)
        b_lay.setContentsMargins(0, 0, 4, 0)
        b_lay.setSpacing(10)

        for cluster in clusters:
            card = QFrame()
            card.setObjectName("SurfaceSheet")
            c_lay = QVBoxLayout(card)
            c_lay.setContentsMargins(14, 12, 14, 12)
            c_lay.setSpacing(6)

            keep = cluster.keep_record
            keep_dest = Path(keep.dest_path).parent.name
            keep_lbl = QLabel(f"Keep:  {keep.filename}  •  {keep_dest}  ({format_bytes(keep.file_size)})")
            keep_lbl.setStyleSheet(f"color: {palette.success}; font-size: 12px; font-weight: 600;")
            keep_lbl.setWordWrap(True)
            c_lay.addWidget(keep_lbl)

            for dup in cluster.redundant_records:
                dup_dest = Path(dup.dest_path).parent.name
                chk = QCheckBox(f"Move to Trash:  {dup.filename}  •  {dup_dest}  ({format_bytes(dup.file_size)})")
                chk.setChecked(True)
                chk.stateChanged.connect(self._update_selected_summary)
                chk.setStyleSheet(f"color: {palette.text_primary}; font-size: 12.5px;")
                c_lay.addWidget(chk)
                self._checks.append((chk, dup))

            b_lay.addWidget(card)

        b_lay.addStretch()
        scroll.setWidget(body)
        root.addWidget(scroll, stretch=1)

        btn_row = QHBoxLayout()
        btn_row.setSpacing(8)
        toggle_btn = QPushButton("Toggle all")
        toggle_btn.setObjectName("TextBtn")
        toggle_btn.setCursor(Qt.CursorShape.PointingHandCursor)
        toggle_btn.clicked.connect(self._toggle_all)
        btn_row.addWidget(toggle_btn)

        btn_row.addStretch()
        cancel_btn = QPushButton("Cancel")
        cancel_btn.setObjectName("OutlinedBtn")
        cancel_btn.setCursor(Qt.CursorShape.PointingHandCursor)
        cancel_btn.clicked.connect(self.reject)
        btn_row.addWidget(cancel_btn)

        self.trash_btn = QPushButton("")
        self.trash_btn.setObjectName("PrimaryBtn")
        self.trash_btn.setCursor(Qt.CursorShape.PointingHandCursor)
        self.trash_btn.clicked.connect(self.accept)
        btn_row.addWidget(self.trash_btn)
        root.addLayout(btn_row)

        self._update_selected_summary()

    def _toggle_all(self) -> None:
        any_unchecked = any(not chk.isChecked() for chk, _ in self._checks)
        for chk, _ in self._checks:
            chk.setChecked(any_unchecked)

    def _update_selected_summary(self) -> None:
        sel = self.selected_records()
        total_b = sum(max(0, r.file_size) for r in sel)
        self.reclaim_pill.setText(f"Recoverable: {format_bytes(total_b)}")
        self.trash_btn.setText(f"Move {len(sel)} to OS Trash" if sel else "No copies selected")
        self.trash_btn.setEnabled(bool(sel))

    def selected_records(self) -> List[MoveRecord]:
        return [rec for chk, rec in self._checks if chk.isChecked()]
