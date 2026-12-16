"""Custom Apple-editorial confirmation & notice dialogs for DropSort."""

from __future__ import annotations

import sys
from pathlib import Path
from typing import Callable, Dict, List, Optional, Tuple

from PySide6.QtCore import QEasingCurve, QPropertyAnimation, QRectF, Qt
from PySide6.QtGui import QColor, QPainter
from PySide6.QtWidgets import (
    QCheckBox,
    QDialog,
    QFrame,
    QGraphicsDropShadowEffect,
    QGridLayout,
    QHBoxLayout,
    QLabel,
    QLineEdit,
    QPushButton,
    QScrollArea,
    QVBoxLayout,
    QWidget,
)

from dropsort.organizer import MovePlan
from dropsort.ui.icons import render_svg_pixmap
from dropsort.ui.macos_native import configure_macos_frameless_dialog
from dropsort.ui.theme import Palette
from dropsort.ui.widgets import ModernDropdown, draw_glossy_folder_shell, folder_status_colors


class _FolderDialogCard(QFrame):
    """3D glossy folder dialog shell (green for success, red for warning/error, cobalt for info)."""

    def __init__(self, palette: Palette, tone: str) -> None:
        super().__init__()
        self._palette = palette
        self._tone = tone
        self.setObjectName("ConfirmCard")
        self.setFrameShape(QFrame.Shape.NoFrame)

    def folder_palette_for(self):
        return folder_status_colors(self._tone, dark=(self._palette.name == "dark"))

    def paintEvent(self, _event) -> None:  # noqa: N802
        p = QPainter(self)
        p.setRenderHint(QPainter.RenderHint.Antialiasing)
        box = QRectF(self.rect()).adjusted(2.0, 2.0, -2.0, -3.0)
        back_col, flap_top_col, flap_bot_col = self.folder_palette_for()
        draw_glossy_folder_shell(
            p,
            box,
            back_col=back_col,
            flap_top_col=flap_top_col,
            flap_bot_col=flap_bot_col,
            doc_count=2 if self._tone in ("warning", "error") else 3,
            color_t=1.0,
            hover_t=0.12,
            dark=(self._palette.name == "dark"),
            tab_h=14.0,
            pocket_gap=20.0,
            radius=18.0,
        )
        p.end()


class ConfirmDialog(QDialog):
    """Smooth, rounded Apple-style confirmation and information dialog."""

    def __init__(
        self,
        parent: Optional[QWidget],
        palette: Palette,
        title: str,
        message: str,
        confirm_text: str = "Confirm",
        cancel_text: str = "Cancel",
        detail_pill: str = "",
        tone: str = "info",  # "info", "success", "warning"
        show_cancel: bool = True,
        input_placeholder: str = "",
    ) -> None:
        super().__init__(parent)
        self.palette = palette
        self._mac_dialog_configured = False
        self.setModal(True)
        self.setWindowFlags(
            Qt.WindowType.Dialog
            | Qt.WindowType.FramelessWindowHint
            | Qt.WindowType.NoDropShadowWindowHint
        )
        self.setAttribute(Qt.WidgetAttribute.WA_TranslucentBackground)
        self.setMinimumWidth(420)

        outer = QVBoxLayout(self)
        outer.setContentsMargins(18, 18, 18, 18)

        self.card = _FolderDialogCard(palette, tone)
        self.card.setStyleSheet("#ConfirmCard { background: transparent; border: none; }")
        shadow = QGraphicsDropShadowEffect(self.card)
        shadow.setBlurRadius(32)
        shadow.setOffset(0, 10)
        shadow.setColor(QColor(0, 0, 0, 75))
        self.card.setGraphicsEffect(shadow)

        lay = QVBoxLayout(self.card)
        lay.setContentsMargins(24, 46, 24, 22)
        lay.setSpacing(12)

        # Tone Icon Badge (white pill contrasts cleanly on green, red, and blue folder flaps)
        tone_map = {
            "info": ("organize", "#1D4ED8"),
            "success": ("latest", "#065F46"),
            "warning": ("undo", "#991B1B"),
            "error": ("undo", "#991B1B"),
        }
        icon_name, fg_col = tone_map.get(tone, tone_map["info"])

        icon_badge = QLabel()
        icon_badge.setFixedSize(42, 42)
        icon_badge.setAlignment(Qt.AlignmentFlag.AlignCenter)
        icon_badge.setPixmap(render_svg_pixmap(icon_name, color=fg_col, size=20))
        icon_badge.setStyleSheet("background-color: rgba(255, 255, 255, 0.92); border-radius: 12px;")
        lay.addWidget(icon_badge, alignment=Qt.AlignmentFlag.AlignLeft)

        title_lbl = QLabel(title)
        title_lbl.setWordWrap(True)
        title_lbl.setStyleSheet(
            "color: #FFFFFF; font-size: 17px; font-weight: 700; "
            "letter-spacing: -0.3px; background: transparent;"
        )
        lay.addWidget(title_lbl)

        msg_lbl = QLabel(message)
        msg_lbl.setWordWrap(True)
        msg_lbl.setStyleSheet(
            "color: rgba(255, 255, 255, 0.90); font-size: 13px; background: transparent;"
        )
        lay.addWidget(msg_lbl)

        if detail_pill:
            pill = QLabel(detail_pill)
            pill.setWordWrap(True)
            pill.setStyleSheet(
                "background-color: rgba(255, 255, 255, 0.16); color: #FFFFFF; "
                "border: 1px solid rgba(255, 255, 255, 0.30); border-radius: 10px; "
                "padding: 8px 12px; font-size: 12px; font-weight: 500;"
            )
            lay.addWidget(pill)

        self.line_edit: Optional[QLineEdit] = None
        if input_placeholder:
            self.line_edit = QLineEdit()
            self.line_edit.setPlaceholderText(input_placeholder)
            self.line_edit.setStyleSheet(
                "QLineEdit { background-color: rgba(255, 255, 255, 0.94); color: #0F172A; "
                "border: 1px solid rgba(255, 255, 255, 0.65); border-radius: 10px; padding: 8px 12px; font-size: 13px; } "
                "QLineEdit:focus { background-color: #FFFFFF; border-color: #FFFFFF; }"
            )
            self.line_edit.returnPressed.connect(self.accept)
            lay.addWidget(self.line_edit)

        lay.addSpacing(4)

        btn_row = QHBoxLayout()
        btn_row.setSpacing(10)
        btn_row.addStretch()

        if show_cancel:
            cancel_btn = QPushButton(cancel_text)
            cancel_btn.setCursor(Qt.CursorShape.PointingHandCursor)
            cancel_btn.setStyleSheet(
                "QPushButton { background-color: rgba(255, 255, 255, 0.16); color: #FFFFFF; "
                "border: 1px solid rgba(255, 255, 255, 0.36); border-radius: 17px; padding: 8px 18px; "
                "font-size: 13px; font-weight: 600; } "
                "QPushButton:hover { background-color: rgba(255, 255, 255, 0.28); }"
            )
            cancel_btn.clicked.connect(self.reject)
            btn_row.addWidget(cancel_btn)

        confirm_btn = QPushButton(confirm_text)
        confirm_btn.setDefault(True)
        confirm_btn.setCursor(Qt.CursorShape.PointingHandCursor)
        confirm_btn.setStyleSheet(
            "QPushButton { background-color: rgba(255, 255, 255, 0.94); color: #0F172A; "
            "border: 1px solid rgba(255, 255, 255, 0.65); border-radius: 16px; padding: 8px 20px; "
            "font-size: 13px; font-weight: 700; } "
            "QPushButton:hover { background-color: #FFFFFF; }"
        )
        confirm_btn.clicked.connect(self.accept)
        btn_row.addWidget(confirm_btn)

        lay.addLayout(btn_row)
        outer.addWidget(self.card)

        self.setWindowOpacity(0.0)
        self._fade = QPropertyAnimation(self, b"windowOpacity", self)
        self._fade.setDuration(150)
        self._fade.setStartValue(0.0)
        self._fade.setEndValue(1.0)
        self._fade.setEasingCurve(QEasingCurve.Type.OutCubic)

    def showEvent(self, event) -> None:  # noqa: N802
        super().showEvent(event)
        if not self._mac_dialog_configured and sys.platform == "darwin":
            self._mac_dialog_configured = configure_macos_frameless_dialog(int(self.winId()))
        self._fade.start()

    @classmethod
    def ask(
        cls,
        parent: Optional[QWidget],
        palette: Palette,
        title: str,
        message: str,
        confirm_text: str = "Confirm",
        cancel_text: str = "Cancel",
        detail_pill: str = "",
        tone: str = "info",
    ) -> bool:
        dlg = cls(
            parent=parent,
            palette=palette,
            title=title,
            message=message,
            confirm_text=confirm_text,
            cancel_text=cancel_text,
            detail_pill=detail_pill,
            tone=tone,
            show_cancel=True,
        )
        return dlg.exec() == QDialog.DialogCode.Accepted

    @classmethod
    def notify(
        cls,
        parent: Optional[QWidget],
        palette: Palette,
        title: str,
        message: str,
        detail_pill: str = "",
        tone: str = "info",
    ) -> None:
        dlg = cls(
            parent=parent,
            palette=palette,
            title=title,
            message=message,
            confirm_text="OK",
            detail_pill=detail_pill,
            tone=tone,
            show_cancel=False,
        )
        dlg.exec()

    @classmethod
    def prompt_text(
        cls,
        parent: Optional[QWidget],
        palette: Palette,
        title: str,
        message: str,
        placeholder: str = "Folder name",
        confirm_text: str = "Create",
        cancel_text: str = "Cancel",
    ) -> Optional[str]:
        """Prompt for a short single-line text value using a themed modal dialog."""
        dlg = cls(
            parent=parent,
            palette=palette,
            title=title,
            message=message,
            confirm_text=confirm_text,
            cancel_text=cancel_text,
            tone="info",
            show_cancel=True,
            input_placeholder=placeholder,
        )
        if dlg.line_edit is not None:
            dlg.line_edit.setFocus()
        if dlg.exec() == QDialog.DialogCode.Accepted and dlg.line_edit is not None:
            return dlg.line_edit.text().strip()
        return None


class FileDetailsDialog(QDialog):
    """Themed modal inspecting an organized file's metadata, status, and safe actions."""

    def __init__(
        self,
        parent: Optional[QWidget],
        palette: Palette,
        record,
        exists_on_disk: bool,
        size_text: str,
        time_text: str,
        actions: Dict[str, Callable[[], None]],
    ) -> None:
        super().__init__(parent)
        self._mac_dialog_configured = False
        self.setModal(True)
        self.setWindowFlags(
            Qt.WindowType.Dialog
            | Qt.WindowType.FramelessWindowHint
            | Qt.WindowType.NoDropShadowWindowHint
        )
        self.setAttribute(Qt.WidgetAttribute.WA_TranslucentBackground)
        self.setMinimumWidth(480)

        outer = QVBoxLayout(self)
        outer.setContentsMargins(18, 18, 18, 18)

        tone = "error" if not exists_on_disk else "info"
        self.card = _FolderDialogCard(palette, tone)
        self.card.setStyleSheet("#ConfirmCard { background: transparent; border: none; }")
        shadow = QGraphicsDropShadowEffect(self.card)
        shadow.setBlurRadius(32)
        shadow.setOffset(0, 10)
        shadow.setColor(QColor(0, 0, 0, 75))
        self.card.setGraphicsEffect(shadow)

        lay = QVBoxLayout(self.card)
        lay.setContentsMargins(24, 46, 24, 22)
        lay.setSpacing(10)

        hdr = QHBoxLayout()
        hdr.setSpacing(8)
        title_col = QVBoxLayout()
        title_col.setSpacing(2)
        title_lbl = QLabel(record.filename)
        title_lbl.setWordWrap(True)
        title_lbl.setStyleSheet("color: #FFFFFF; font-size: 16px; font-weight: 700; background: transparent;")
        status_label = "Missing on disk" if not exists_on_disk else ("Restored" if record.undone else "Organized")
        sub_lbl = QLabel(f"{size_text}  •  {status_label}")
        sub_lbl.setStyleSheet("color: rgba(255, 255, 255, 0.85); font-size: 12px; background: transparent;")
        title_col.addWidget(title_lbl)
        title_col.addWidget(sub_lbl)
        hdr.addLayout(title_col, stretch=1)

        pin_text = "★ Pinned" if getattr(record, "favorite", False) else "☆ Pin"
        self.pin_btn = QPushButton(pin_text)
        self.pin_btn.setCursor(Qt.CursorShape.PointingHandCursor)
        self.pin_btn.setStyleSheet(
            "QPushButton { background: rgba(255,255,255,0.18); color: #FFFFFF; "
            "border: 1px solid rgba(255,255,255,0.36); border-radius: 14px; padding: 5px 12px; font-size: 12px; font-weight: 600; } "
            "QPushButton:hover { background: rgba(255,255,255,0.30); }"
        )
        if "pin" in actions:
            def _on_pin() -> None:
                actions["pin"]()
                cur = self.pin_btn.text()
                self.pin_btn.setText("☆ Pin" if cur.startswith("★") else "★ Pinned")
            self.pin_btn.clicked.connect(_on_pin)
        hdr.addWidget(self.pin_btn, alignment=Qt.AlignmentFlag.AlignTop)
        lay.addLayout(hdr)

        dest_lbl = f"{record.category} / {record.subcategory}" if record.subcategory else record.category
        rows = [
            ("Source", record.original_path),
            ("Destination", record.dest_path),
            ("Category", dest_lbl),
            ("Rule", record.reason),
            ("Method", f"{record.method} ({int(record.confidence * 100)}%)"),
            ("Sorted", time_text),
        ]
        if getattr(record, "batch_id", ""):
            rows.append(("Batch ID", f"#{record.batch_id}"))
        if getattr(record, "restored_path", ""):
            rows.append(("Restored to", record.restored_path))
        if getattr(record, "restore_error", "") and not record.undone:
            rows.append(("Restore status", record.restore_error))
        grid_card = QFrame()
        grid_card.setStyleSheet(
            "background-color: rgba(255, 255, 255, 0.14); border: 1px solid rgba(255, 255, 255, 0.25); "
            "border-radius: 12px;"
        )
        gl = QGridLayout(grid_card)
        gl.setContentsMargins(14, 12, 14, 12)
        gl.setHorizontalSpacing(14)
        gl.setVerticalSpacing(6)
        for r_idx, (k, v) in enumerate(rows):
            kl = QLabel(k)
            kl.setStyleSheet("color: rgba(255, 255, 255, 0.78); font-size: 11.5px; font-weight: 600; border: none; background: transparent;")
            vl = QLabel(v)
            vl.setWordWrap(True)
            vl.setStyleSheet("color: #FFFFFF; font-size: 12px; font-weight: 500; border: none; background: transparent;")
            gl.addWidget(kl, r_idx, 0, alignment=Qt.AlignmentFlag.AlignTop)
            gl.addWidget(vl, r_idx, 1)
        gl.setColumnStretch(1, 1)
        lay.addWidget(grid_card)

        # Action bar
        btn_grid = QGridLayout()
        btn_grid.setSpacing(8)
        btn_specs = [
            ("Open file", "open", exists_on_disk),
            ("Open folder", "reveal", exists_on_disk),
            ("Copy path", "copy", True),
            ("Rename…", "rename", exists_on_disk and not record.undone),
            ("Change destination…", "reclassify", exists_on_disk and not record.undone),
            ("Create rule…", "rule", True),
            ("Exclude", "ignore", True),
            ("Undo move", "undo", exists_on_disk and not record.undone),
        ]
        for idx, (lbl, key, enabled) in enumerate(btn_specs):
            btn = QPushButton(lbl)
            btn.setEnabled(enabled and key in actions)
            btn.setCursor(Qt.CursorShape.PointingHandCursor)
            btn.setStyleSheet(
                "QPushButton { background: rgba(255, 255, 255, 0.18); color: #FFFFFF; "
                "border: 1px solid rgba(255, 255, 255, 0.34); border-radius: 12px; padding: 6px 10px; font-size: 12px; font-weight: 600; } "
                "QPushButton:hover { background: rgba(255, 255, 255, 0.30); } "
                "QPushButton:disabled { opacity: 0.45; color: rgba(255, 255, 255, 0.45); border-color: rgba(255, 255, 255, 0.15); }"
            )
            if key in actions:
                cb = actions[key]
                btn.clicked.connect(lambda _c=False, f=cb, k=key: (self.accept() if k not in ("copy",) else None, f()))
            btn_grid.addWidget(btn, idx // 4, idx % 4)
        lay.addLayout(btn_grid)

        foot = QHBoxLayout()
        foot.addStretch()
        if exists_on_disk and not record.undone and "trash" in actions:
            trash_btn = QPushButton("Move to Trash…")
            trash_btn.setCursor(Qt.CursorShape.PointingHandCursor)
            trash_btn.setStyleSheet(
                "QPushButton { background: rgba(239, 68, 68, 0.85); color: #FFFFFF; "
                "border: 1px solid rgba(255, 255, 255, 0.4); border-radius: 16px; padding: 7px 14px; font-size: 12px; font-weight: 700; }"
            )
            trash_btn.clicked.connect(lambda: (self.accept(), actions["trash"]()))
            foot.addWidget(trash_btn)

        close_btn = QPushButton("Close")
        close_btn.setCursor(Qt.CursorShape.PointingHandCursor)
        close_btn.setStyleSheet(
            "QPushButton { background: rgba(255, 255, 255, 0.94); color: #0F172A; "
            "border: 1px solid rgba(255, 255, 255, 0.65); border-radius: 16px; padding: 7px 18px; font-size: 12.5px; font-weight: 700; }"
        )
        close_btn.clicked.connect(self.accept)
        foot.addWidget(close_btn)
        lay.addLayout(foot)

        outer.addWidget(self.card)

    def showEvent(self, event) -> None:  # noqa: N802
        super().showEvent(event)
        if not self._mac_dialog_configured and sys.platform == "darwin":
            self._mac_dialog_configured = configure_macos_frameless_dialog(int(self.winId()))


class NeedsAttentionDialog(QDialog):
    """Themed modal listing unresolved file/folder issues with per-issue actions."""

    def __init__(
        self,
        parent: Optional[QWidget],
        palette: Palette,
        issues: List[Dict[str, object]],
        on_action: Callable[[Dict[str, object]], None],
    ) -> None:
        super().__init__(parent)
        self._mac_dialog_configured = False
        self.setModal(True)
        self.setWindowFlags(
            Qt.WindowType.Dialog
            | Qt.WindowType.FramelessWindowHint
            | Qt.WindowType.NoDropShadowWindowHint
        )
        self.setAttribute(Qt.WidgetAttribute.WA_TranslucentBackground)
        self.setMinimumWidth(520)

        outer = QVBoxLayout(self)
        outer.setContentsMargins(18, 18, 18, 18)

        tone = "warning" if issues else "success"
        self.card = _FolderDialogCard(palette, tone)
        self.card.setStyleSheet("#ConfirmCard { background: transparent; border: none; }")
        shadow = QGraphicsDropShadowEffect(self.card)
        shadow.setBlurRadius(32)
        shadow.setOffset(0, 10)
        shadow.setColor(QColor(0, 0, 0, 75))
        self.card.setGraphicsEffect(shadow)

        lay = QVBoxLayout(self.card)
        lay.setContentsMargins(24, 46, 24, 22)
        lay.setSpacing(10)

        title = f"Needs Attention ({len(issues)} issue{'s' if len(issues) != 1 else ''})" if issues else "All clear — no unresolved issues"
        title_lbl = QLabel(title)
        title_lbl.setStyleSheet("color: #FFFFFF; font-size: 16.5px; font-weight: 700; background: transparent;")
        lay.addWidget(title_lbl)

        scroll = QScrollArea()
        scroll.setWidgetResizable(True)
        scroll.setFrameShape(QFrame.Shape.NoFrame)
        scroll.setMaximumHeight(290)
        scroll.setStyleSheet("background: transparent;")
        holder = QWidget()
        holder.setStyleSheet("background: transparent;")
        hlay = QVBoxLayout(holder)
        hlay.setContentsMargins(0, 0, 0, 0)
        hlay.setSpacing(8)

        if not issues:
            ok_lbl = QLabel("All monitored folders are accessible and no locked, conflicting, or unrouted files remain.")
            ok_lbl.setWordWrap(True)
            ok_lbl.setStyleSheet("color: rgba(255, 255, 255, 0.90); font-size: 13px; padding: 12px 0px;")
            hlay.addWidget(ok_lbl)
        else:
            for issue in issues:
                row = QFrame()
                row.setStyleSheet(
                    "background-color: rgba(255, 255, 255, 0.16); border: 1px solid rgba(255, 255, 255, 0.28); "
                    "border-radius: 12px;"
                )
                rl = QHBoxLayout(row)
                rl.setContentsMargins(12, 10, 12, 10)
                rl.setSpacing(10)
                tcol = QVBoxLayout()
                tcol.setSpacing(2)
                it_title = QLabel(str(issue.get("title", "Issue")))
                it_title.setStyleSheet("color: #FFFFFF; font-size: 13px; font-weight: 700; border: none; background: transparent;")
                it_sub = QLabel(str(issue.get("detail", "")))
                it_sub.setWordWrap(True)
                it_sub.setStyleSheet("color: rgba(255, 255, 255, 0.86); font-size: 11.5px; border: none; background: transparent;")
                tcol.addWidget(it_title)
                tcol.addWidget(it_sub)
                rl.addLayout(tcol, stretch=1)

                act_btn = QPushButton(str(issue.get("action_label", "Resolve")))
                act_btn.setCursor(Qt.CursorShape.PointingHandCursor)
                act_btn.setStyleSheet(
                    "QPushButton { background: rgba(255, 255, 255, 0.94); color: #0F172A; "
                    "border: 1px solid rgba(255, 255, 255, 0.65); border-radius: 12px; padding: 6px 12px; font-size: 12px; font-weight: 700; }"
                )
                act_btn.clicked.connect(lambda _c=False, iss=issue: (self.accept(), on_action(iss)))
                rl.addWidget(act_btn, alignment=Qt.AlignmentFlag.AlignVCenter)
                hlay.addWidget(row)

        hlay.addStretch()
        scroll.setWidget(holder)
        lay.addWidget(scroll)

        foot = QHBoxLayout()
        foot.addStretch()
        close_btn = QPushButton("Close")
        close_btn.setCursor(Qt.CursorShape.PointingHandCursor)
        close_btn.setStyleSheet(
            "QPushButton { background: rgba(255, 255, 255, 0.94); color: #0F172A; "
            "border: 1px solid rgba(255, 255, 255, 0.65); border-radius: 16px; padding: 7px 18px; font-size: 12.5px; font-weight: 700; }"
        )
        close_btn.clicked.connect(self.accept)
        foot.addWidget(close_btn)
        lay.addLayout(foot)

        outer.addWidget(self.card)

    def showEvent(self, event) -> None:  # noqa: N802
        super().showEvent(event)
        if not self._mac_dialog_configured and sys.platform == "darwin":
            self._mac_dialog_configured = configure_macos_frameless_dialog(int(self.winId()))


class PlanReviewDialog(QDialog):
    """Editable destination & filename review dialog for a pending MovePlan."""

    def __init__(
        self,
        palette: Palette,
        plan: MovePlan,
        target_options: List[Tuple[str, str]],
        parent: Optional[QWidget] = None,
    ) -> None:
        super().__init__(parent)
        self.setModal(True)
        self.setWindowFlags(Qt.WindowType.Dialog | Qt.WindowType.FramelessWindowHint)
        self.setAttribute(Qt.WidgetAttribute.WA_TranslucentBackground)
        self._palette = palette
        self._plan = plan
        self._mac_dialog_configured = False
        self.result_action: str = "cancel"  # "approve" | "reset" | "ignore_once" | "ignore_24h" | "ignore_always"
        self.selected_category: str = plan.classification.category
        self.selected_subcategory: str = plan.classification.subcategory
        self.selected_filename: str = plan.dest_path.name
        self.create_rule: bool = False

        self._orig_category = plan.classification.category
        self._orig_subcategory = plan.classification.subcategory
        self._orig_filename = plan.dest_path.name

        outer = QVBoxLayout(self)
        outer.setContentsMargins(16, 16, 16, 16)

        self.card = _FolderDialogCard(palette, "info")
        self.card.setMinimumWidth(480)
        self.card.setMaximumWidth(560)
        shadow = QGraphicsDropShadowEffect(self.card)
        shadow.setBlurRadius(34)
        shadow.setOffset(0, 12)
        shadow.setColor(QColor(0, 0, 0, 80 if palette.name == "light" else 155))
        self.card.setGraphicsEffect(shadow)

        lay = QVBoxLayout(self.card)
        lay.setContentsMargins(24, 34, 24, 22)
        lay.setSpacing(12)

        hdr = QHBoxLayout()
        hdr.setSpacing(10)
        icon_lbl = QLabel()
        icon_lbl.setFixedSize(36, 36)
        icon_lbl.setAlignment(Qt.AlignmentFlag.AlignCenter)
        icon_lbl.setStyleSheet(
            "background: rgba(255, 255, 255, 0.22); border-radius: 11px; border: 1px solid rgba(255, 255, 255, 0.36);"
        )
        icon_lbl.setPixmap(render_svg_pixmap("folder", color="#FFFFFF", size=18))
        hdr.addWidget(icon_lbl)

        title_col = QVBoxLayout()
        title_col.setSpacing(2)
        t_lbl = QLabel("Review Proposed Move")
        t_lbl.setStyleSheet("color: #FFFFFF; font-size: 16px; font-weight: 700; background: transparent; border: none;")
        s_lbl = QLabel(f"{plan.source_path.name}  •  {plan.classification.reason}")
        s_lbl.setWordWrap(True)
        s_lbl.setStyleSheet("color: rgba(255, 255, 255, 0.88); font-size: 12px; background: transparent; border: none;")
        title_col.addWidget(t_lbl)
        title_col.addWidget(s_lbl)
        hdr.addLayout(title_col, stretch=1)
        lay.addLayout(hdr)

        form_frame = QFrame()
        form_frame.setStyleSheet(
            "background: rgba(255, 255, 255, 0.14); border: 1px solid rgba(255, 255, 255, 0.24); border-radius: 12px;"
        )
        form = QVBoxLayout(form_frame)
        form.setContentsMargins(14, 12, 14, 12)
        form.setSpacing(10)

        dest_lbl = QLabel("Destination folder")
        dest_lbl.setStyleSheet("color: rgba(255, 255, 255, 0.92); font-size: 11.5px; font-weight: 700; border: none; background: transparent;")
        form.addWidget(dest_lbl)

        self.dest_combo = ModernDropdown(palette, placeholder="Select destination", compact=True, parent=self)
        current_key = (
            f"{plan.classification.category}/{plan.classification.subcategory}"
            if plan.classification.subcategory
            else plan.classification.category
        )
        seen_keys = set()
        for label, val in target_options:
            if val in seen_keys:
                continue
            seen_keys.add(val)
            self.dest_combo.addItem(label, val)
        if current_key and current_key not in seen_keys:
            self.dest_combo.addItem(current_key.replace("/", " / "), current_key)
        idx = self.dest_combo.findData(current_key)
        if idx >= 0:
            self.dest_combo.setCurrentIndex(idx)
        form.addWidget(self.dest_combo)

        name_lbl = QLabel("Target filename")
        name_lbl.setStyleSheet("color: rgba(255, 255, 255, 0.92); font-size: 11.5px; font-weight: 700; border: none; background: transparent;")
        form.addWidget(name_lbl)

        self.name_input = QLineEdit(plan.dest_path.name)
        self.name_input.setStyleSheet(
            f"QLineEdit {{ background: {palette.bg_surface}; color: {palette.text_primary}; "
            f"border: 1px solid {palette.border}; border-radius: 10px; padding: 7px 10px; font-size: 12.5px; }}"
        )
        form.addWidget(self.name_input)

        self.preview_path_lbl = QLabel("")
        self.preview_path_lbl.setWordWrap(True)
        self.preview_path_lbl.setStyleSheet("color: rgba(255, 255, 255, 0.9); font-size: 11.5px; border: none; background: transparent;")
        form.addWidget(self.preview_path_lbl)

        self.learn_rule_chk = QCheckBox("Create a rule for similar files (only when checked)")
        self.learn_rule_chk.setChecked(False)
        self.learn_rule_chk.setStyleSheet("QCheckBox { color: #FFFFFF; font-size: 12px; font-weight: 600; border: none; background: transparent; }")
        form.addWidget(self.learn_rule_chk)
        lay.addWidget(form_frame)

        self.dest_combo.currentIndexChanged.connect(lambda _i: self._update_preview_path())
        self.name_input.textChanged.connect(lambda _t: self._update_preview_path())
        self._update_preview_path()

        ignore_row = QHBoxLayout()
        ignore_row.setSpacing(8)
        self.ignore_once_btn = QPushButton("Ignore once")
        self.ignore_24h_btn = QPushButton("Ignore 24h")
        self.ignore_always_btn = QPushButton("Always ignore")
        self.reset_btn = QPushButton("Reset proposal")
        for b in (self.ignore_once_btn, self.ignore_24h_btn, self.ignore_always_btn, self.reset_btn):
            b.setCursor(Qt.CursorShape.PointingHandCursor)
            b.setStyleSheet(
                "QPushButton { background: rgba(255, 255, 255, 0.16); color: #FFFFFF; "
                "border: 1px solid rgba(255, 255, 255, 0.30); border-radius: 10px; padding: 5px 10px; font-size: 11.5px; font-weight: 600; }"
                "QPushButton:hover { background: rgba(255, 255, 255, 0.26); }"
            )
            ignore_row.addWidget(b)
        lay.addLayout(ignore_row)

        self.ignore_once_btn.clicked.connect(lambda: self._finish("ignore_once"))
        self.ignore_24h_btn.clicked.connect(lambda: self._finish("ignore_24h"))
        self.ignore_always_btn.clicked.connect(lambda: self._finish("ignore_always"))
        self.reset_btn.clicked.connect(self._reset_proposal)

        foot = QHBoxLayout()
        foot.setSpacing(10)
        foot.addStretch()
        cancel_btn = QPushButton("Cancel")
        cancel_btn.setCursor(Qt.CursorShape.PointingHandCursor)
        cancel_btn.setStyleSheet(
            "QPushButton { background: rgba(255, 255, 255, 0.18); color: #FFFFFF; "
            "border: 1px solid rgba(255, 255, 255, 0.32); border-radius: 15px; padding: 7px 16px; font-size: 12.5px; font-weight: 600; }"
        )
        cancel_btn.clicked.connect(self.reject)
        self.approve_btn = QPushButton("Approve Move")
        self.approve_btn.setCursor(Qt.CursorShape.PointingHandCursor)
        self.approve_btn.setStyleSheet(
            "QPushButton { background: rgba(255, 255, 255, 0.95); color: #0F172A; "
            "border: 1px solid rgba(255, 255, 255, 0.72); border-radius: 15px; padding: 7px 18px; font-size: 12.5px; font-weight: 700; }"
        )
        self.approve_btn.clicked.connect(lambda: self._finish("approve"))
        foot.addWidget(cancel_btn)
        foot.addWidget(self.approve_btn)
        lay.addLayout(foot)

        outer.addWidget(self.card)

    def _reset_proposal(self) -> None:
        orig_key = (
            f"{self._orig_category}/{self._orig_subcategory}"
            if self._orig_subcategory
            else self._orig_category
        )
        idx = self.dest_combo.findData(orig_key)
        if idx >= 0:
            self.dest_combo.setCurrentIndex(idx)
        self.name_input.setText(self._orig_filename)
        self.learn_rule_chk.setChecked(False)
        self._update_preview_path()

    def _update_preview_path(self) -> None:
        raw = str(self.dest_combo.currentData() or self._orig_category)
        if "/" in raw:
            cat, sub = raw.split("/", 1)
        else:
            cat, sub = raw, ""
        name = self.name_input.text().strip() or self._orig_filename
        root_dir = self._plan.source_root or self._plan.source_path.parent
        target_dir = root_dir / cat / sub if sub else root_dir / cat
        self.preview_path_lbl.setText(f"Final path: {target_dir / name}")

    def _finish(self, action: str) -> None:
        self.result_action = action
        raw = str(self.dest_combo.currentData() or self._orig_category)
        if "/" in raw:
            self.selected_category, self.selected_subcategory = [s.strip() for s in raw.split("/", 1)]
        else:
            self.selected_category, self.selected_subcategory = raw.strip(), ""
        self.selected_filename = self.name_input.text().strip() or self._orig_filename
        self.create_rule = self.learn_rule_chk.isChecked()
        self.accept()

    def showEvent(self, event) -> None:  # noqa: N802
        super().showEvent(event)
        if not self._mac_dialog_configured and sys.platform == "darwin":
            self._mac_dialog_configured = configure_macos_frameless_dialog(int(self.winId()))


class ConflictResolutionDialog(QDialog):
    """Conflict resolution dialog for destination collisions before moving."""

    def __init__(
        self,
        palette: Palette,
        plan: MovePlan,
        on_open_duplicate_radar: Optional[Callable[[], None]] = None,
        parent: Optional[QWidget] = None,
    ) -> None:
        super().__init__(parent)
        self.setModal(True)
        self.setWindowFlags(Qt.WindowType.Dialog | Qt.WindowType.FramelessWindowHint)
        self.setAttribute(Qt.WidgetAttribute.WA_TranslucentBackground)
        self._palette = palette
        self._plan = plan
        self._mac_dialog_configured = False
        self.choice: str = "cancel"  # "keep_both" | "choose_dest" | "skip" | "duplicate_radar"

        outer = QVBoxLayout(self)
        outer.setContentsMargins(16, 16, 16, 16)

        self.card = _FolderDialogCard(palette, "warning")
        self.card.setMinimumWidth(450)
        self.card.setMaximumWidth(530)
        shadow = QGraphicsDropShadowEffect(self.card)
        shadow.setBlurRadius(34)
        shadow.setOffset(0, 12)
        shadow.setColor(QColor(0, 0, 0, 80 if palette.name == "light" else 155))
        self.card.setGraphicsEffect(shadow)

        lay = QVBoxLayout(self.card)
        lay.setContentsMargins(24, 34, 24, 22)
        lay.setSpacing(12)

        t_lbl = QLabel("Destination Conflict Detected")
        t_lbl.setStyleSheet("color: #FFFFFF; font-size: 16px; font-weight: 700; background: transparent; border: none;")
        lay.addWidget(t_lbl)

        existing = str(plan.conflict_existing_path or plan.dest_path)
        detail = QLabel(
            f"A file already exists at:\n{existing}\n\n"
            f"Proposed safe rename: {plan.dest_path.name}\n"
            "Existing files are never silently overwritten."
        )
        detail.setWordWrap(True)
        detail.setStyleSheet("color: rgba(255, 255, 255, 0.9); font-size: 12.5px; background: transparent; border: none;")
        lay.addWidget(detail)

        btns = QVBoxLayout()
        btns.setSpacing(8)
        self.keep_both_btn = QPushButton(f"Keep both (rename to '{plan.dest_path.name}')")
        self.choose_dest_btn = QPushButton("Choose different destination…")
        self.skip_btn = QPushButton("Skip this file (uncheck)")
        self.radar_btn = QPushButton("Open Duplicate Radar")

        for btn, primary in (
            (self.keep_both_btn, True),
            (self.choose_dest_btn, False),
            (self.skip_btn, False),
            (self.radar_btn, False),
        ):
            btn.setCursor(Qt.CursorShape.PointingHandCursor)
            if primary:
                btn.setStyleSheet(
                    "QPushButton { background: rgba(255, 255, 255, 0.95); color: #0F172A; "
                    "border: 1px solid rgba(255, 255, 255, 0.72); border-radius: 12px; padding: 9px 14px; font-size: 12.5px; font-weight: 700; }"
                )
            else:
                btn.setStyleSheet(
                    "QPushButton { background: rgba(255, 255, 255, 0.16); color: #FFFFFF; "
                    "border: 1px solid rgba(255, 255, 255, 0.30); border-radius: 12px; padding: 8px 14px; font-size: 12.5px; font-weight: 600; }"
                    "QPushButton:hover { background: rgba(255, 255, 255, 0.26); }"
                )
            btns.addWidget(btn)

        self.radar_btn.setVisible(on_open_duplicate_radar is not None)
        self.keep_both_btn.clicked.connect(lambda: self._pick("keep_both"))
        self.choose_dest_btn.clicked.connect(lambda: self._pick("choose_dest"))
        self.skip_btn.clicked.connect(lambda: self._pick("skip"))
        self.radar_btn.clicked.connect(lambda: (self._pick("duplicate_radar"), on_open_duplicate_radar() if on_open_duplicate_radar else None))
        lay.addLayout(btns)

        foot = QHBoxLayout()
        foot.addStretch()
        close_btn = QPushButton("Cancel")
        close_btn.setCursor(Qt.CursorShape.PointingHandCursor)
        close_btn.setStyleSheet(
            "QPushButton { background: rgba(255, 255, 255, 0.18); color: #FFFFFF; "
            "border: 1px solid rgba(255, 255, 255, 0.32); border-radius: 14px; padding: 6px 14px; font-size: 12px; font-weight: 600; }"
        )
        close_btn.clicked.connect(self.reject)
        foot.addWidget(close_btn)
        lay.addLayout(foot)

        outer.addWidget(self.card)

    def _pick(self, choice: str) -> None:
        self.choice = choice
        self.accept()

    def showEvent(self, event) -> None:  # noqa: N802
        super().showEvent(event)
        if not self._mac_dialog_configured and sys.platform == "darwin":
            self._mac_dialog_configured = configure_macos_frameless_dialog(int(self.winId()))


class UndoConflictDialog(QDialog):
    """Module 03 Restoration conflict dialog (never overwrites existing files at original path)."""

    def __init__(
        self,
        palette: Palette,
        conflicts: List[Tuple[object, Dict[str, object]]],
        parent: Optional[QWidget] = None,
    ) -> None:
        super().__init__(parent)
        self.setModal(True)
        self.setWindowFlags(Qt.WindowType.Dialog | Qt.WindowType.FramelessWindowHint)
        self.setAttribute(Qt.WidgetAttribute.WA_TranslucentBackground)
        self._palette = palette
        self._mac_dialog_configured = False
        self.choice: str = "cancel"  # "keep_both" | "skip" | "cancel"

        outer = QVBoxLayout(self)
        outer.setContentsMargins(16, 16, 16, 16)

        self.card = _FolderDialogCard(palette, "warning")
        self.card.setMinimumWidth(470)
        self.card.setMaximumWidth(560)
        shadow = QGraphicsDropShadowEffect(self.card)
        shadow.setBlurRadius(34)
        shadow.setOffset(0, 12)
        shadow.setColor(QColor(0, 0, 0, 80 if palette.name == "light" else 155))
        self.card.setGraphicsEffect(shadow)

        lay = QVBoxLayout(self.card)
        lay.setContentsMargins(24, 34, 24, 22)
        lay.setSpacing(12)

        t_lbl = QLabel(f"Restoration Conflict ({len(conflicts)} file{'s' if len(conflicts) != 1 else ''})")
        t_lbl.setStyleSheet("color: #FFFFFF; font-size: 16px; font-weight: 700; background: transparent; border: none;")
        lay.addWidget(t_lbl)

        first_rec, first_meta = conflicts[0]
        same_content = bool(first_meta.get("same_content", False))
        diff_note = (
            "Content matches the file currently at the original path."
            if same_content
            else "Different content — existing files are never overwritten."
        )
        names_preview = ", ".join(getattr(r, "filename", "file") for r, _m in conflicts[:4])
        if len(conflicts) > 4:
            names_preview += f", +{len(conflicts) - 4} more"
        detail = QLabel(
            f"Another file already exists at the original location for:\n{names_preview}\n\n{diff_note}"
        )
        detail.setWordWrap(True)
        detail.setStyleSheet("color: rgba(255, 255, 255, 0.9); font-size: 12.5px; background: transparent; border: none;")
        lay.addWidget(detail)

        btns = QVBoxLayout()
        btns.setSpacing(8)
        self.keep_both_btn = QPushButton("Keep both — rename restored file(s) to '...(Restored)'")
        self.skip_btn = QPushButton("Skip conflicting file(s) and continue restoring the rest")
        self.stop_btn = QPushButton("Stop remaining restoration safely")
        for btn, primary in (
            (self.keep_both_btn, True),
            (self.skip_btn, False),
            (self.stop_btn, False),
        ):
            btn.setCursor(Qt.CursorShape.PointingHandCursor)
            if primary:
                btn.setStyleSheet(
                    "QPushButton { background: rgba(255, 255, 255, 0.95); color: #0F172A; "
                    "border: 1px solid rgba(255, 255, 255, 0.72); border-radius: 12px; padding: 9px 14px; font-size: 12.5px; font-weight: 700; }"
                )
            else:
                btn.setStyleSheet(
                    "QPushButton { background: rgba(255, 255, 255, 0.16); color: #FFFFFF; "
                    "border: 1px solid rgba(255, 255, 255, 0.30); border-radius: 12px; padding: 8px 14px; font-size: 12.5px; font-weight: 600; }"
                    "QPushButton:hover { background: rgba(255, 255, 255, 0.26); }"
                )
            btns.addWidget(btn)

        self.keep_both_btn.clicked.connect(lambda: self._pick("keep_both"))
        self.skip_btn.clicked.connect(lambda: self._pick("skip"))
        self.stop_btn.clicked.connect(self.reject)
        lay.addLayout(btns)

        outer.addWidget(self.card)

    def _pick(self, choice: str) -> None:
        self.choice = choice
        self.accept()

    def showEvent(self, event) -> None:  # noqa: N802
        super().showEvent(event)
        if not self._mac_dialog_configured and sys.platform == "darwin":
            self._mac_dialog_configured = configure_macos_frameless_dialog(int(self.winId()))


class RestorationProtectionsDialog(QDialog):
    """View and lift automatic re-sorting protections on restored files."""

    def __init__(
        self,
        palette: Palette,
        protections: List[Dict[str, object]],
        on_remove_one: Callable[[str], None],
        on_clear_all: Callable[[], None],
        parent: Optional[QWidget] = None,
    ) -> None:
        super().__init__(parent)
        self.setModal(True)
        self.setWindowFlags(Qt.WindowType.Dialog | Qt.WindowType.FramelessWindowHint)
        self.setAttribute(Qt.WidgetAttribute.WA_TranslucentBackground)
        self._palette = palette
        self._mac_dialog_configured = False

        outer = QVBoxLayout(self)
        outer.setContentsMargins(16, 16, 16, 16)

        self.card = _FolderDialogCard(palette, "info")
        self.card.setMinimumWidth(480)
        self.card.setMaximumWidth(580)
        shadow = QGraphicsDropShadowEffect(self.card)
        shadow.setBlurRadius(34)
        shadow.setOffset(0, 12)
        shadow.setColor(QColor(0, 0, 0, 80 if palette.name == "light" else 155))
        self.card.setGraphicsEffect(shadow)

        lay = QVBoxLayout(self.card)
        lay.setContentsMargins(24, 34, 24, 22)
        lay.setSpacing(12)

        t_lbl = QLabel("Restored File Protection")
        t_lbl.setStyleSheet("color: #FFFFFF; font-size: 16px; font-weight: 700; background: transparent; border: none;")
        s_lbl = QLabel(
            f"{len(protections)} restored file(s) are excluded from background auto-sorting."
        )
        s_lbl.setWordWrap(True)
        s_lbl.setStyleSheet("color: rgba(255, 255, 255, 0.88); font-size: 12px; background: transparent; border: none;")
        lay.addWidget(t_lbl)
        lay.addWidget(s_lbl)

        scroll = QScrollArea()
        scroll.setWidgetResizable(True)
        scroll.setMaximumHeight(240)
        scroll.setFrameShape(QFrame.Shape.NoFrame)
        scroll.setStyleSheet("background: transparent;")
        holder = QWidget()
        holder.setStyleSheet("background: transparent;")
        hlay = QVBoxLayout(holder)
        hlay.setContentsMargins(0, 0, 0, 0)
        hlay.setSpacing(6)

        if not protections:
            empty = QLabel("No restored files currently have auto-sort protection.")
            empty.setStyleSheet("color: rgba(255, 255, 255, 0.85); font-size: 12px; background: transparent;")
            hlay.addWidget(empty)
        else:
            for item in protections:
                row = QFrame()
                row.setStyleSheet(
                    "background: rgba(255, 255, 255, 0.14); border: 1px solid rgba(255, 255, 255, 0.24); border-radius: 10px;"
                )
                rl = QHBoxLayout(row)
                rl.setContentsMargins(10, 8, 10, 8)
                rl.setSpacing(8)
                fpath = str(item.get("file_path", ""))
                fname = str(item.get("filename") or Path(fpath).name)
                mode = str(item.get("mode", "until_manual"))
                lbl = QLabel(f"{fname}  ({mode})")
                lbl.setStyleSheet("color: #FFFFFF; font-size: 12px; font-weight: 600; border: none; background: transparent;")
                rl.addWidget(lbl, stretch=1)
                rm_btn = QPushButton("Allow sort")
                rm_btn.setCursor(Qt.CursorShape.PointingHandCursor)
                rm_btn.setStyleSheet(
                    "QPushButton { background: rgba(255, 255, 255, 0.92); color: #0F172A; "
                    "border-radius: 10px; padding: 4px 10px; font-size: 11px; font-weight: 700; border: none; }"
                )
                rm_btn.clicked.connect(lambda _c=False, p=fpath, rw=row: (on_remove_one(p), rw.hide()))
                rl.addWidget(rm_btn)
                hlay.addWidget(row)
        hlay.addStretch()
        scroll.setWidget(holder)
        lay.addWidget(scroll)

        foot = QHBoxLayout()
        foot.setSpacing(10)
        if protections:
            clear_btn = QPushButton("Clear all protections")
            clear_btn.setCursor(Qt.CursorShape.PointingHandCursor)
            clear_btn.setStyleSheet(
                "QPushButton { background: rgba(255, 255, 255, 0.18); color: #FFFFFF; "
                "border: 1px solid rgba(255, 255, 255, 0.32); border-radius: 14px; padding: 6px 14px; font-size: 12px; font-weight: 600; }"
            )
            clear_btn.clicked.connect(lambda: (on_clear_all(), self.accept()))
            foot.addWidget(clear_btn)
        foot.addStretch()
        close_btn = QPushButton("Close")
        close_btn.setCursor(Qt.CursorShape.PointingHandCursor)
        close_btn.setStyleSheet(
            "QPushButton { background: rgba(255, 255, 255, 0.95); color: #0F172A; "
            "border-radius: 14px; padding: 6px 18px; font-size: 12px; font-weight: 700; border: none; }"
        )
        close_btn.clicked.connect(self.accept)
        foot.addWidget(close_btn)
        lay.addLayout(foot)

        outer.addWidget(self.card)

    def showEvent(self, event) -> None:  # noqa: N802
        super().showEvent(event)
        if not self._mac_dialog_configured and sys.platform == "darwin":
            self._mac_dialog_configured = configure_macos_frameless_dialog(int(self.winId()))



class VisualRuleBuilderDialog(QDialog):
    """Module 05 Visual Rule Builder supporting Basic & Advanced modes without data loss."""

    def __init__(
        self,
        palette: Palette,
        watch_dirs: Sequence[str],
        existing_rule: Optional[object] = None,
        max_depth: int = 4,
        parent: Optional[QWidget] = None,
    ) -> None:
        super().__init__(parent)
        from dropsort.rules_engine import AutomationRule, ConditionGroup, RuleCondition

        self.setModal(True)
        self.setWindowFlags(Qt.WindowType.Dialog | Qt.WindowType.FramelessWindowHint)
        self.setAttribute(Qt.WidgetAttribute.WA_TranslucentBackground)
        self._palette = palette
        self._max_depth = max_depth
        self._mac_dialog_configured = False
        self._advanced_mode = False
        self.built_rule: Optional[AutomationRule] = None

        if isinstance(existing_rule, AutomationRule):
            self._rule = AutomationRule.from_dict(existing_rule.to_dict())
            self._is_edit = True
        else:
            self._rule = AutomationRule(
                rule_id="",
                name="New organization rule",
                priority=20,
                enabled=True,
                condition_group=ConditionGroup(
                    match="ALL",
                    conditions=[
                        RuleCondition(field="extension", operator="is", value=".pdf"),
                        RuleCondition(field="filename", operator="contains", value=""),
                    ],
                ),
                dest_template="Documents",
            )
            self._is_edit = False

        # Preserve all advanced conditions/subgroups even when user works in Basic mode (RU-005)
        conds = list(self._rule.condition_group.conditions)
        self._primary_ext = next((c for c in conds if c.field == "extension" and not c.negate), RuleCondition("extension", "is", ""))
        self._primary_fn = next((c for c in conds if c.field == "filename" and not c.negate), RuleCondition("filename", "contains", ""))
        self._extra_conditions: List[RuleCondition] = [
            c for c in conds if c is not self._primary_ext and c is not self._primary_fn
        ]
        self._preserved_groups = list(self._rule.condition_group.groups)

        outer = QVBoxLayout(self)
        outer.setContentsMargins(16, 16, 16, 16)

        self.card = _FolderDialogCard(palette, "info")
        self.card.setMinimumWidth(560)
        self.card.setMaximumWidth(640)
        shadow = QGraphicsDropShadowEffect(self.card)
        shadow.setBlurRadius(34)
        shadow.setOffset(0, 12)
        shadow.setColor(QColor(0, 0, 0, 80 if palette.name == "light" else 155))
        self.card.setGraphicsEffect(shadow)

        lay = QVBoxLayout(self.card)
        lay.setContentsMargins(24, 34, 24, 22)
        lay.setSpacing(10)

        hdr = QHBoxLayout()
        t_lbl = QLabel("Edit Organization Rule" if self._is_edit else "Create Organization Rule")
        t_lbl.setStyleSheet("color: #FFFFFF; font-size: 16px; font-weight: 700; background: transparent; border: none;")
        hdr.addWidget(t_lbl)
        hdr.addStretch()
        self.mode_toggle_btn = QPushButton("Basic mode")
        self.mode_toggle_btn.setCursor(Qt.CursorShape.PointingHandCursor)
        self.mode_toggle_btn.setStyleSheet(
            "QPushButton { background: rgba(255, 255, 255, 0.22); color: #FFFFFF; "
            "border: 1px solid rgba(255, 255, 255, 0.4); border-radius: 12px; padding: 4px 12px; font-size: 11.5px; font-weight: 700; }"
        )
        self.mode_toggle_btn.clicked.connect(self._toggle_mode)
        hdr.addWidget(self.mode_toggle_btn)
        lay.addLayout(hdr)

        form_frame = QFrame()
        form_frame.setStyleSheet(
            "background: rgba(255, 255, 255, 0.14); border: 1px solid rgba(255, 255, 255, 0.24); border-radius: 12px;"
        )
        form = QVBoxLayout(form_frame)
        form.setContentsMargins(14, 12, 14, 12)
        form.setSpacing(8)

        input_qss = (
            f"QLineEdit {{ background: {palette.bg_surface}; color: {palette.text_primary}; "
            f"border: 1px solid {palette.border}; border-radius: 9px; padding: 6px 10px; font-size: 12.5px; }}"
        )
        lbl_qss = "color: rgba(255, 255, 255, 0.92); font-size: 11px; font-weight: 700; border: none; background: transparent;"

        nl = QLabel("Rule name")
        nl.setStyleSheet(lbl_qss)
        form.addWidget(nl)
        self.name_input = QLineEdit(self._rule.name)
        self.name_input.setStyleSheet(input_qss)
        form.addWidget(self.name_input)

        sl = QLabel("01 WHERE (Watched folder scope)")
        sl.setStyleSheet(lbl_qss)
        form.addWidget(sl)
        self.scope_combo = ModernDropdown(palette, placeholder="All watched folders", compact=True, parent=self)
        self.scope_combo.addItem("All watched folders", "")
        for d in watch_dirs:
            self.scope_combo.addItem(Path(d).name or str(d), str(d))
        if self._rule.scope_folders:
            idx = self.scope_combo.findData(self._rule.scope_folders[0])
            if idx >= 0:
                self.scope_combo.setCurrentIndex(idx)
        form.addWidget(self.scope_combo)

        il = QLabel("02 IF (Conditions)")
        il.setStyleSheet(lbl_qss)
        form.addWidget(il)
        cond_row = QHBoxLayout()
        cond_row.setSpacing(8)
        self.ext_input = QLineEdit(self._primary_ext.value)
        self.ext_input.setPlaceholderText("Extensions (e.g. .pdf, .xlsx)")
        self.ext_input.setStyleSheet(input_qss)
        self.fn_op_combo = ModernDropdown(palette, placeholder="Operator", compact=True, parent=self)
        for olbl, ok in (("Filename contains", "contains"), ("Starts with", "starts_with"), ("Wildcard", "wildcard"), ("Regex", "regex")):
            self.fn_op_combo.addItem(olbl, ok)
        op_i = self.fn_op_combo.findData(self._primary_fn.operator)
        if op_i >= 0:
            self.fn_op_combo.setCurrentIndex(op_i)
        self.fn_input = QLineEdit(self._primary_fn.value)
        self.fn_input.setPlaceholderText("Keyword / pattern (optional)")
        self.fn_input.setStyleSheet(input_qss)
        cond_row.addWidget(self.ext_input, stretch=1)
        cond_row.addWidget(self.fn_op_combo)
        cond_row.addWidget(self.fn_input, stretch=1)
        form.addLayout(cond_row)

        # Advanced container (hidden in Basic mode without discarding advanced state!)
        self.adv_panel = QWidget()
        self.adv_panel.setStyleSheet("background: transparent; border: none;")
        adv_lay = QVBoxLayout(self.adv_panel)
        adv_lay.setContentsMargins(0, 4, 0, 0)
        adv_lay.setSpacing(6)

        adv_top = QHBoxLayout()
        self.match_combo = ModernDropdown(palette, placeholder="Logic", compact=True, parent=self)
        self.match_combo.addItem("Match ALL (AND)", "ALL")
        self.match_combo.addItem("Match ANY (OR)", "ANY")
        mi = self.match_combo.findData(self._rule.condition_group.match.upper())
        if mi >= 0:
            self.match_combo.setCurrentIndex(mi)
        self.prio_input = QLineEdit(str(self._rule.priority))
        self.prio_input.setFixedWidth(90)
        self.prio_input.setStyleSheet(input_qss)
        self.policy_combo = ModernDropdown(palette, placeholder="Policy", compact=True, parent=self)
        self.policy_combo.addItem("Follow folder mode", "folder_mode")
        self.policy_combo.addItem("Always require approval", "review")
        self.policy_combo.addItem("Auto-execute when allowed", "auto")
        pi = self.policy_combo.findData(self._rule.policy)
        if pi >= 0:
            self.policy_combo.setCurrentIndex(pi)
        adv_top.addWidget(self.match_combo)
        adv_top.addWidget(self.policy_combo)
        adv_top.addWidget(self.prio_input)
        adv_lay.addLayout(adv_top)

        self.not_input = QLineEdit(
            ", ".join(c.value for c in self._extra_conditions if c.field == "filename" and c.negate)
        )
        self.not_input.setPlaceholderText("Exclude filenames containing (NOT condition, e.g. draft, temp)")
        self.not_input.setStyleSheet(input_qss)
        adv_lay.addWidget(self.not_input)

        self.rename_input = QLineEdit(self._rule.rename_template)
        self.rename_input.setPlaceholderText("Optional rename template (e.g. {year}-{month}_{original_name})")
        self.rename_input.setStyleSheet(input_qss)
        adv_lay.addWidget(self.rename_input)

        self.extra_note_lbl = QLabel(
            f"Preserving {len(self._extra_conditions)} extra condition(s) & {len(self._preserved_groups)} nested group(s)."
            if (self._extra_conditions or self._preserved_groups)
            else "Tip: Dynamic variables allowed: {category}, {year}, {month}, {month_name}"
        )
        self.extra_note_lbl.setStyleSheet("color: rgba(255, 255, 255, 0.85); font-size: 11px; border: none; background: transparent;")
        adv_lay.addWidget(self.extra_note_lbl)

        self.adv_panel.setVisible(False)
        form.addWidget(self.adv_panel)

        dl = QLabel("03 THEN (Destination relative to watched folder)")
        dl.setStyleSheet(lbl_qss)
        form.addWidget(dl)
        self.dest_input = QLineEdit(self._rule.dest_template)
        self.dest_input.setPlaceholderText("e.g. Finance/Invoices/{year} or Documents")
        self.dest_input.setStyleSheet(input_qss)
        form.addWidget(self.dest_input)

        self.test_sample_input = QLineEdit("Client_Invoice_2026.pdf")
        self.test_sample_input.setStyleSheet(input_qss)
        form.addWidget(self.test_sample_input)

        self.live_preview_lbl = QLabel("")
        self.live_preview_lbl.setWordWrap(True)
        self.live_preview_lbl.setStyleSheet("color: #FFFFFF; font-size: 11.5px; font-weight: 600; border: none; background: transparent;")
        form.addWidget(self.live_preview_lbl)

        for w in (self.name_input, self.ext_input, self.fn_input, self.dest_input, self.test_sample_input, self.not_input, self.rename_input):
            w.textChanged.connect(lambda _t: self._update_live_preview())
        self._update_live_preview()
        lay.addWidget(form_frame)

        foot = QHBoxLayout()
        foot.setSpacing(10)
        foot.addStretch()
        cancel_btn = QPushButton("Cancel")
        cancel_btn.setCursor(Qt.CursorShape.PointingHandCursor)
        cancel_btn.setStyleSheet(
            "QPushButton { background: rgba(255, 255, 255, 0.18); color: #FFFFFF; "
            "border: 1px solid rgba(255, 255, 255, 0.32); border-radius: 14px; padding: 7px 16px; font-size: 12px; font-weight: 600; }"
        )
        cancel_btn.clicked.connect(self.reject)
        self.save_btn = QPushButton("Validate & save rule")
        self.save_btn.setCursor(Qt.CursorShape.PointingHandCursor)
        self.save_btn.setStyleSheet(
            "QPushButton { background: rgba(255, 255, 255, 0.95); color: #0F172A; "
            "border-radius: 14px; padding: 7px 18px; font-size: 12px; font-weight: 700; border: none; }"
        )
        self.save_btn.clicked.connect(self._on_save)
        foot.addWidget(cancel_btn)
        foot.addWidget(self.save_btn)
        lay.addLayout(foot)

        outer.addWidget(self.card)

    def _toggle_mode(self) -> None:
        self._advanced_mode = not self._advanced_mode
        self.adv_panel.setVisible(self._advanced_mode)
        self.mode_toggle_btn.setText("Advanced mode" if self._advanced_mode else "Basic mode")

    def _assemble_rule(self):
        from dropsort.rules_engine import AutomationRule, ConditionGroup, RuleCondition

        conds: List[RuleCondition] = []
        if self.ext_input.text().strip():
            conds.append(RuleCondition(field="extension", operator="is", value=self.ext_input.text().strip()))
        if self.fn_input.text().strip():
            conds.append(
                RuleCondition(
                    field="filename",
                    operator=str(self.fn_op_combo.currentData() or "contains"),
                    value=self.fn_input.text().strip(),
                )
            )
        # Preserve non-filename-negate extra conditions
        kept_extra = [c for c in self._extra_conditions if not (c.field == "filename" and c.negate)]
        conds.extend(kept_extra)
        if self.not_input.text().strip():
            conds.append(
                RuleCondition(field="filename", operator="contains", value=self.not_input.text().strip(), negate=True)
            )

        try:
            prio = int(self.prio_input.text().strip() or "20")
        except ValueError:
            prio = 20
        dest = self.dest_input.text().strip() or "Documents"
        parts = dest.split("/", 1)
        scope_val = str(self.scope_combo.currentData() or "").strip()

        r = AutomationRule(
            rule_id=self._rule.rule_id or __import__("uuid").uuid4().hex[:10],
            name=self.name_input.text().strip() or "Custom rule",
            priority=prio,
            enabled=self._rule.enabled if self._is_edit else False,  # Safe default or preserve edit state
            version=(self._rule.version + 1) if self._is_edit else 1,
            scope_folders=[scope_val] if scope_val else [],
            condition_group=ConditionGroup(
                match=str(self.match_combo.currentData() or "ALL"),
                conditions=conds,
                groups=list(self._preserved_groups),
            ),
            action_type="move_and_rename" if self.rename_input.text().strip() else "move",
            dest_template=dest,
            rename_template=self.rename_input.text().strip(),
            category=parts[0],
            subcategory=parts[1] if len(parts) > 1 else "",
            policy=str(self.policy_combo.currentData() or "folder_mode"),
            versions=list(self._rule.versions),
            created_at=self._rule.created_at or __import__("datetime").datetime.now().isoformat(),
            updated_at=__import__("datetime").datetime.now().isoformat(),
        )
        if self._is_edit:
            r.versions.append(self._rule.snapshot_version())
        return r

    def _update_live_preview(self) -> None:
        from dropsort.rules_engine import VAL_TRUE, evaluate_condition_group, resolve_dynamic_template, validate_rule

        r = self._assemble_rule()
        ok, msg = validate_rule(r, max_depth=self._max_depth)
        if not ok:
            self.live_preview_lbl.setText(f"Validation error: {msg}")
            return
        sample = Path(self.test_sample_input.text().strip() or "Sample.pdf")
        ev = evaluate_condition_group(r.condition_group, sample, allow_disk_read=False)
        rel, err = resolve_dynamic_template(r.dest_template, sample, r.category, r.subcategory, allow_disk_read=False, max_depth=self._max_depth)
        dest_txt = str(rel) if rel is not None else (err or "Pending metadata")
        self.live_preview_lbl.setText(f"Match check: {ev}  •  Proposed: {dest_txt}")

    def _on_save(self) -> None:
        from dropsort.rules_engine import validate_rule

        r = self._assemble_rule()
        ok, msg = validate_rule(r, max_depth=self._max_depth)
        if not ok:
            self.live_preview_lbl.setText(f"Validation error: {msg}")
            return
        self.built_rule = r
        self.accept()

    def showEvent(self, event) -> None:  # noqa: N802
        super().showEvent(event)
        if not self._mac_dialog_configured and sys.platform == "darwin":
            self._mac_dialog_configured = configure_macos_frameless_dialog(int(self.winId()))


class ExtensionConflictDialog(QDialog):
    """Conflict prompt when mapping an extension already assigned to another active category (RU-018)."""

    def __init__(
        self,
        palette: Palette,
        extension: str,
        current_category: str,
        new_category: str,
        parent: Optional[QWidget] = None,
    ) -> None:
        super().__init__(parent)
        self.setModal(True)
        self.setWindowFlags(Qt.WindowType.Dialog | Qt.WindowType.FramelessWindowHint)
        self.setAttribute(Qt.WidgetAttribute.WA_TranslucentBackground)
        self._palette = palette
        self._mac_dialog_configured = False
        self.choice: str = "keep"  # "transfer" | "keep" | "conditional"

        outer = QVBoxLayout(self)
        outer.setContentsMargins(16, 16, 16, 16)
        self.card = _FolderDialogCard(palette, "warning")
        self.card.setMinimumWidth(440)
        lay = QVBoxLayout(self.card)
        lay.setContentsMargins(24, 34, 24, 22)
        lay.setSpacing(10)

        t_lbl = QLabel(f"Extension '{extension}' Already Assigned")
        t_lbl.setStyleSheet("color: #FFFFFF; font-size: 16px; font-weight: 700; background: transparent;")
        s_lbl = QLabel(
            f"'{extension}' currently defaults to '{current_category}'.\n"
            f"Choose how to handle mapping it to '{new_category}' (existing files are never moved silently):"
        )
        s_lbl.setWordWrap(True)
        s_lbl.setStyleSheet("color: rgba(255,255,255,0.9); font-size: 12px; background: transparent;")
        lay.addWidget(t_lbl)
        lay.addWidget(s_lbl)

        self.transfer_btn = QPushButton(f"Transfer {extension} to {new_category}")
        self.keep_btn = QPushButton(f"Keep existing mapping ({current_category})")
        self.cond_btn = QPushButton("Create conditional rule instead")
        for b, primary in ((self.transfer_btn, True), (self.keep_btn, False), (self.cond_btn, False)):
            b.setCursor(Qt.CursorShape.PointingHandCursor)
            b.setStyleSheet(
                "QPushButton { background: rgba(255,255,255,0.94); color: #0F172A; border-radius: 11px; padding: 8px 14px; font-weight: 700; border: none; }"
                if primary
                else "QPushButton { background: rgba(255,255,255,0.16); color: #FFFFFF; border: 1px solid rgba(255,255,255,0.32); border-radius: 11px; padding: 8px 14px; font-weight: 600; }"
            )
            lay.addWidget(b)
        self.transfer_btn.clicked.connect(lambda: self._pick("transfer"))
        self.keep_btn.clicked.connect(lambda: self._pick("keep"))
        self.cond_btn.clicked.connect(lambda: self._pick("conditional"))
        outer.addWidget(self.card)

    def _pick(self, c: str) -> None:
        self.choice = c
        self.accept()

    def showEvent(self, event) -> None:  # noqa: N802
        super().showEvent(event)
        if not self._mac_dialog_configured and sys.platform == "darwin":
            self._mac_dialog_configured = configure_macos_frameless_dialog(int(self.winId()))
