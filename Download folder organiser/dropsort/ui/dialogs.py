"""Custom Apple-editorial confirmation & notice dialogs for DropSort."""

from __future__ import annotations

import sys
from typing import Optional

from PySide6.QtCore import QEasingCurve, QPropertyAnimation, Qt
from PySide6.QtGui import QColor
from PySide6.QtWidgets import (
    QDialog,
    QFrame,
    QGraphicsDropShadowEffect,
    QHBoxLayout,
    QLabel,
    QLineEdit,
    QPushButton,
    QVBoxLayout,
    QWidget,
)

from dropsort.ui.icons import render_svg_pixmap
from dropsort.ui.macos_native import configure_macos_frameless_dialog
from dropsort.ui.theme import Palette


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

        card = QFrame()
        card.setObjectName("ConfirmCard")
        card.setStyleSheet(
            f"#ConfirmCard {{ background-color: {palette.bg_surface}; "
            f"border: 1px solid {palette.border}; border-radius: 18px; }}"
        )
        shadow = QGraphicsDropShadowEffect(card)
        shadow.setBlurRadius(32)
        shadow.setOffset(0, 10)
        shadow.setColor(QColor(0, 0, 0, 55))
        card.setGraphicsEffect(shadow)

        lay = QVBoxLayout(card)
        lay.setContentsMargins(24, 24, 24, 20)
        lay.setSpacing(12)

        # Tone Icon Badge
        tone_map = {
            "info": ("organize", "#1680FB", "#EBF3FF" if palette.name == "light" else "#1B2D47"),
            "success": ("latest", palette.success, palette.success_bg),
            "warning": ("undo", "#F24E1E", "#FFF0EC" if palette.name == "light" else "#36201A"),
        }
        icon_name, fg_col, bg_col = tone_map.get(tone, tone_map["info"])

        icon_badge = QLabel()
        icon_badge.setFixedSize(44, 44)
        icon_badge.setAlignment(Qt.AlignmentFlag.AlignCenter)
        icon_badge.setPixmap(render_svg_pixmap(icon_name, color=fg_col, size=22))
        icon_badge.setStyleSheet(f"background-color: {bg_col}; border-radius: 12px;")
        lay.addWidget(icon_badge, alignment=Qt.AlignmentFlag.AlignLeft)

        title_lbl = QLabel(title)
        title_lbl.setWordWrap(True)
        title_lbl.setStyleSheet(
            f"color: {palette.text_primary}; font-size: 17px; font-weight: 700; "
            "letter-spacing: -0.3px; background: transparent;"
        )
        lay.addWidget(title_lbl)

        msg_lbl = QLabel(message)
        msg_lbl.setWordWrap(True)
        msg_lbl.setStyleSheet(
            f"color: {palette.text_muted}; font-size: 13px; background: transparent;"
        )
        lay.addWidget(msg_lbl)

        if detail_pill:
            pill = QLabel(detail_pill)
            pill.setWordWrap(True)
            pill.setStyleSheet(
                f"background-color: {palette.bg_surface_alt}; color: {palette.text_secondary}; "
                f"border: 1px solid {palette.border_subtle}; border-radius: 10px; "
                "padding: 8px 12px; font-size: 12px; font-weight: 500;"
            )
            lay.addWidget(pill)

        self.line_edit: Optional[QLineEdit] = None
        if input_placeholder:
            self.line_edit = QLineEdit()
            self.line_edit.setPlaceholderText(input_placeholder)
            self.line_edit.setStyleSheet(
                f"QLineEdit {{ background-color: {palette.bg_surface_alt}; color: {palette.text_primary}; "
                f"border: 1px solid {palette.border}; border-radius: 10px; padding: 8px 12px; font-size: 13px; }} "
                f"QLineEdit:focus {{ border-color: {palette.accent}; }}"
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
                f"QPushButton {{ background-color: {palette.bg_surface}; color: {palette.text_primary}; "
                f"border: 1px solid {palette.border}; border-radius: 17px; padding: 8px 18px; "
                "font-size: 13px; font-weight: 500; } "
                f"QPushButton:hover {{ background-color: {palette.bg_hover}; }}"
            )
            cancel_btn.clicked.connect(self.reject)
            btn_row.addWidget(cancel_btn)

        confirm_btn = QPushButton(confirm_text)
        confirm_btn.setDefault(True)
        confirm_btn.setCursor(Qt.CursorShape.PointingHandCursor)
        confirm_btn.setStyleSheet(
            f"QPushButton {{ background-color: {palette.accent}; color: {palette.accent_text_on}; "
            "border: 1px solid transparent; border-radius: 16px; padding: 8px 20px; "
            "font-size: 13px; font-weight: 600; } "
            f"QPushButton:hover {{ background-color: {palette.accent_hover}; }}"
        )
        confirm_btn.clicked.connect(self.accept)
        btn_row.addWidget(confirm_btn)

        lay.addLayout(btn_row)
        outer.addWidget(card)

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
