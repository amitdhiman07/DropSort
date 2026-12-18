"""Always-on-top Floating Folder Agent widget (drag-and-drop folder + voice/text command bar)."""

from __future__ import annotations

import math
from pathlib import Path
from typing import List, Optional

from PySide6.QtCore import (
    QEasingCurve,
    QPoint,
    QPointF,
    QRectF,
    QSize,
    Qt,
    QTimer,
    QVariantAnimation,
    Signal,
)
from PySide6.QtGui import QColor, QFont, QPainter, QPen, QRadialGradient
from PySide6.QtWidgets import (
    QApplication,
    QFrame,
    QHBoxLayout,
    QLabel,
    QLineEdit,
    QProgressBar,
    QPushButton,
    QVBoxLayout,
    QWidget,
)

from dropsort.ui.dialogs import _apply_dialog_card_shadow
from dropsort.ui.macos_native import configure_macos_floating_popup
from dropsort.ui.theme import Palette
from dropsort.ui.widgets import draw_glossy_folder_shell


class FloatingFolderOrb(QWidget):
    """Draggable, droppable 3D glossy folder icon representing DropSort's desktop agent."""

    clicked = Signal()
    drag_moved = Signal(QPoint)
    drag_finished = Signal()
    files_dropped = Signal(list)

    def __init__(self, palette: Palette, parent: Optional[QWidget] = None) -> None:
        super().__init__(parent)
        self._palette = palette
        self._watching = True
        self._organizing = False
        self._voice_active = False
        self._activated = False
        self._drag_hover = False
        self._hovered = False
        self._pending_count = 0
        self._pulse = 0.0
        self._drag_origin: Optional[QPoint] = None
        self._moved_far = False

        self.setFixedSize(88, 76)
        self.setCursor(Qt.CursorShape.PointingHandCursor)
        self.setAcceptDrops(True)
        self.setAttribute(Qt.WidgetAttribute.WA_Hover, True)
        self.setToolTip("DropSort Floating Folder Agent\nDrop files here to organize • Click for commands")

        self._pulse_anim = QVariantAnimation(self)
        self._pulse_anim.setStartValue(0.0)
        self._pulse_anim.setEndValue(2.0 * math.pi)
        self._pulse_anim.setDuration(1500)
        self._pulse_anim.setLoopCount(-1)
        self._pulse_anim.valueChanged.connect(self._on_pulse)

    def _on_pulse(self, val) -> None:
        self._pulse = float(val)
        self.update()

    def set_palette(self, palette: Palette) -> None:
        self._palette = palette
        self.update()

    def set_visual_state(
        self,
        *,
        watching: bool,
        organizing: bool,
        voice_active: bool,
        activated: bool,
        pending_count: int,
    ) -> None:
        self._watching = watching
        self._organizing = organizing
        self._voice_active = voice_active
        self._activated = activated
        self._pending_count = max(0, int(pending_count))
        should_animate = organizing or voice_active or activated or self._drag_hover
        if should_animate and self.isVisible():
            if self._pulse_anim.state() != QVariantAnimation.State.Running:
                self._pulse_anim.start()
        elif not should_animate:
            self._pulse_anim.stop()
        self.update()

    def stop(self) -> None:
        self._pulse_anim.stop()

    def showEvent(self, event) -> None:  # noqa: N802
        super().showEvent(event)
        if self._organizing or self._voice_active or self._activated or self._drag_hover:
            if self._pulse_anim.state() != QVariantAnimation.State.Running:
                self._pulse_anim.start()

    def hideEvent(self, event) -> None:  # noqa: N802
        self._pulse_anim.stop()
        super().hideEvent(event)

    def enterEvent(self, event) -> None:  # noqa: N802
        self._hovered = True
        self.update()
        super().enterEvent(event)

    def leaveEvent(self, event) -> None:  # noqa: N802
        self._hovered = False
        self.update()
        super().leaveEvent(event)

    def mousePressEvent(self, event) -> None:  # noqa: N802
        if event.button() == Qt.MouseButton.LeftButton:
            self._drag_origin = event.globalPosition().toPoint()
            self._moved_far = False
            event.accept()
            return
        super().mousePressEvent(event)

    def mouseMoveEvent(self, event) -> None:  # noqa: N802
        if self._drag_origin is not None and (event.buttons() & Qt.MouseButton.LeftButton):
            cur = event.globalPosition().toPoint()
            delta = cur - self._drag_origin
            if not self._moved_far and (abs(delta.x()) >= 5 or abs(delta.y()) >= 5):
                self._moved_far = True
            if self._moved_far:
                self._drag_origin = cur
                self.drag_moved.emit(delta)
            event.accept()
            return
        super().mouseMoveEvent(event)

    def mouseReleaseEvent(self, event) -> None:  # noqa: N802
        if event.button() == Qt.MouseButton.LeftButton and self._drag_origin is not None:
            was_drag = self._moved_far
            self._drag_origin = None
            self._moved_far = False
            if was_drag:
                self.drag_finished.emit()
            else:
                self.clicked.emit()
            event.accept()
            return
        super().mouseReleaseEvent(event)

    def dragEnterEvent(self, event) -> None:  # noqa: N802
        mime = event.mimeData()
        if mime and mime.hasUrls() and any(u.isLocalFile() for u in mime.urls()):
            self._drag_hover = True
            if self._pulse_anim.state() != QVariantAnimation.State.Running:
                self._pulse_anim.start()
            self.update()
            event.acceptProposedAction()
            return
        super().dragEnterEvent(event)

    def dragLeaveEvent(self, event) -> None:  # noqa: N802
        self._drag_hover = False
        self.update()
        super().dragLeaveEvent(event)

    def dropEvent(self, event) -> None:  # noqa: N802
        self._drag_hover = False
        self.update()
        mime = event.mimeData()
        if mime and mime.hasUrls():
            paths = [Path(u.toLocalFile()) for u in mime.urls() if u.isLocalFile() and u.toLocalFile()]
            if paths:
                event.acceptProposedAction()
                self.files_dropped.emit(paths)
                return
        super().dropEvent(event)

    def paintEvent(self, event) -> None:  # noqa: N802
        p = QPainter(self)
        p.setRenderHint(QPainter.RenderHint.Antialiasing)
        dark = self._palette.name == "dark"

        pulse_v = 0.5 + 0.5 * math.sin(self._pulse)
        if self._drag_hover:
            back_c = QColor("#0E9F6E")
            top_c = QColor("#34D399")
            bot_c = QColor("#059669")
            aura_c = QColor("#10B981")
            badge_txt = "DROP"
        elif self._organizing:
            back_c = QColor("#0D9488")
            top_c = QColor("#2DD4BF")
            bot_c = QColor("#0F766E")
            aura_c = QColor("#14B8A6")
            badge_txt = "SORT…"
        elif self._activated:
            back_c = QColor("#4F46E5")
            top_c = QColor("#818CF8")
            bot_c = QColor("#4338CA")
            aura_c = QColor("#6366F1")
            badge_txt = "AGENT"
        elif not self._watching:
            back_c = QColor("#B45309")
            top_c = QColor("#FBBF24")
            bot_c = QColor("#D97706")
            aura_c = QColor("#F59E0B")
            badge_txt = "PAUSED"
        else:
            back_c = QColor("#5B47D6")
            top_c = QColor("#9C8FF9")
            bot_c = QColor("#6C5BE4")
            aura_c = QColor("#7C6DF2")
            badge_txt = "ACTIVE"

        if self._drag_hover or self._organizing or self._voice_active or self._activated:
            cx, cy = self.width() / 2.0, self.height() / 2.0 + 2.0
            grad = QRadialGradient(cx, cy, 42.0)
            c0 = QColor(aura_c)
            c0.setAlpha(int(65 + 45 * pulse_v))
            c1 = QColor(aura_c)
            c1.setAlpha(0)
            grad.setColorAt(0.0, c0)
            grad.setColorAt(1.0, c1)
            p.setPen(Qt.PenStyle.NoPen)
            p.setBrush(grad)
            p.drawEllipse(QPointF(cx, cy), 42.0, 38.0)

        box = QRectF(8.0, 8.0, self.width() - 16.0, self.height() - 14.0)
        pocket_y = draw_glossy_folder_shell(
            p,
            box,
            back_col=back_c,
            flap_top_col=top_c,
            flap_bot_col=bot_c,
            doc_count=max(1 if self._organizing else 0, min(6, self._pending_count)),
            color_t=1.0,
            hover_t=1.0 if (self._hovered or self._drag_hover) else 0.0,
            dark=dark,
            tab_h=8.0,
            pocket_gap=11.0,
            radius=9.0,
        )

        # Centered folder state title on front plate
        front_rect = QRectF(box.left() + 4.0, pocket_y + 2.0, box.width() - 8.0, box.bottom() - pocket_y - 4.0)
        f = QFont(self.font())
        f.setPixelSize(10)
        f.setWeight(QFont.Weight.Bold)
        p.setFont(f)
        p.setPen(QColor("#FFFFFF"))
        p.drawText(front_rect, int(Qt.AlignmentFlag.AlignCenter), badge_txt)

        # Pending badge pill on top-right corner when files are waiting
        if self._pending_count > 0:
            cnt_txt = str(min(99, self._pending_count)) + ("+" if self._pending_count > 99 else "")
            pw = max(18.0, len(cnt_txt) * 7.0 + 9.0)
            pill = QRectF(self.width() - pw - 2.0, 2.0, pw, 16.0)
            p.setPen(QPen(QColor("#FFFFFF"), 1.3))
            p.setBrush(QColor("#EF4444"))
            p.drawRoundedRect(pill, 8.0, 8.0)
            pf = QFont(self.font())
            pf.setPixelSize(9)
            pf.setWeight(QFont.Weight.Bold)
            p.setFont(pf)
            p.setPen(QColor("#FFFFFF"))
            p.drawText(pill, int(Qt.AlignmentFlag.AlignCenter), cnt_txt)

        # Live voice microphone indicator dot
        if self._voice_active:
            mic_r = QRectF(4.0, 3.0, 14.0, 14.0)
            p.setPen(QPen(QColor("#FFFFFF"), 1.3))
            p.setBrush(QColor("#10B981"))
            p.drawEllipse(mic_r)
            p.setPen(Qt.PenStyle.NoPen)
            p.setBrush(QColor("#FFFFFF"))
            p.drawEllipse(QPointF(mic_r.center()), 2.8, 2.8)
        p.end()


class FloatingFolderAgentWindow(QWidget):
    """Always-on-top desktop Floating Folder Agent with collapsible command panel."""

    command_submitted = Signal(str)
    files_dropped = Signal(list)
    voice_toggled = Signal(bool)
    pause_resume_requested = Signal()
    organize_requested = Signal()
    undo_requested = Signal()
    ai_organize_requested = Signal()
    open_app_requested = Signal()
    restart_requested = Signal()
    mic_settings_requested = Signal()
    position_changed = Signal(int, int)

    def __init__(self, palette: Palette, parent: Optional[QWidget] = None) -> None:
        super().__init__(
            parent,
            Qt.WindowType.Tool
            | Qt.WindowType.FramelessWindowHint
            | Qt.WindowType.WindowStaysOnTopHint
            | Qt.WindowType.NoDropShadowWindowHint,
        )
        self._palette = palette
        self._expanded = False
        self._watching = True
        self._organizing = False
        self._voice_active = False
        self._activated = False
        self._pending_count = 0
        self._mac_configured = False
        self._hdr_drag_origin: Optional[QPoint] = None

        self.setObjectName("FloatingFolderAgent")
        self.setAttribute(Qt.WidgetAttribute.WA_TranslucentBackground)
        self.setAcceptDrops(True)

        self._wake_flash_timer = QTimer(self)
        self._wake_flash_timer.setSingleShot(True)
        self._wake_flash_timer.setInterval(2000)
        self._wake_flash_timer.timeout.connect(self._clear_wake_flash)

        root = QVBoxLayout(self)
        root.setContentsMargins(6, 6, 6, 6)
        root.setSpacing(6)

        top_row = QHBoxLayout()
        top_row.setContentsMargins(0, 0, 0, 0)
        top_row.setSpacing(6)
        self.orb = FloatingFolderOrb(palette, self)
        self.orb.clicked.connect(self._toggle_expanded)
        self.orb.drag_moved.connect(self._move_by_delta)
        self.orb.drag_finished.connect(self._emit_clamped_position)
        self.orb.files_dropped.connect(self.files_dropped.emit)
        top_row.addWidget(self.orb, alignment=Qt.AlignmentFlag.AlignLeft)
        top_row.addStretch(1)
        root.addLayout(top_row)

        self.agent_card = QFrame(self)
        self.agent_card.setObjectName("FloatingAgentCard")
        self.agent_card.setFixedWidth(374)
        _apply_dialog_card_shadow(self.agent_card, blur=26, y_offset=8, alpha=70)
        card_lay = QVBoxLayout(self.agent_card)
        card_lay.setContentsMargins(12, 10, 12, 12)
        card_lay.setSpacing(8)

        hdr = QHBoxLayout()
        hdr.setSpacing(6)
        self.title_lbl = QLabel("DropSort Agent")
        self.title_lbl.setMinimumWidth(98)
        self.status_pill = QLabel("Active")
        self.status_pill.setAlignment(Qt.AlignmentFlag.AlignCenter)
        self.voice_btn = QPushButton("Mic Off")
        self.voice_btn.setFixedHeight(24)
        self.voice_btn.setCursor(Qt.CursorShape.PointingHandCursor)
        self.voice_btn.setToolTip("Toggle hands-free 'drop ...' voice commands")
        self.voice_btn.clicked.connect(lambda: self.voice_toggled.emit(not self._voice_active))
        self.open_btn = QPushButton("Open")
        self.open_btn.setFixedHeight(24)
        self.open_btn.setCursor(Qt.CursorShape.PointingHandCursor)
        self.open_btn.clicked.connect(self.open_app_requested.emit)
        self.collapse_btn = QPushButton("–")
        self.collapse_btn.setFixedSize(24, 24)
        self.collapse_btn.setCursor(Qt.CursorShape.PointingHandCursor)
        self.collapse_btn.setToolTip("Collapse back to floating folder")
        self.collapse_btn.clicked.connect(lambda: self.set_expanded(False))

        hdr.addWidget(self.title_lbl)
        hdr.addWidget(self.status_pill)
        hdr.addStretch(1)
        hdr.addWidget(self.voice_btn)
        hdr.addWidget(self.open_btn)
        hdr.addWidget(self.collapse_btn)
        card_lay.addLayout(hdr)

        cmd_row = QHBoxLayout()
        cmd_row.setSpacing(6)
        self.command_input = QLineEdit()
        self.command_input.setFixedHeight(32)
        self.command_input.setPlaceholderText("Type command: drop, pause, resume, sort, undo…")
        self.command_input.returnPressed.connect(self._submit_input)
        self.run_btn = QPushButton("Run")
        self.run_btn.setFixedHeight(32)
        self.run_btn.setCursor(Qt.CursorShape.PointingHandCursor)
        self.run_btn.clicked.connect(self._submit_input)
        cmd_row.addWidget(self.command_input, stretch=1)
        cmd_row.addWidget(self.run_btn)
        card_lay.addLayout(cmd_row)

        self.reply_lbl = QLabel("Drop files on the folder, or say 'drop pause' / 'drop resume'.")
        self.reply_lbl.setWordWrap(True)
        card_lay.addWidget(self.reply_lbl)

        self.voice_progress_wrap = QWidget()
        vp_lay = QVBoxLayout(self.voice_progress_wrap)
        vp_lay.setContentsMargins(0, 2, 0, 2)
        vp_lay.setSpacing(4)
        vp_top = QHBoxLayout()
        vp_top.setContentsMargins(0, 0, 0, 0)
        vp_top.setSpacing(6)
        self.voice_progress_lbl = QLabel("")
        self.voice_progress_lbl.setWordWrap(True)
        self.voice_restart_btn = QPushButton("Restart")
        self.voice_restart_btn.setFixedHeight(22)
        self.voice_restart_btn.setCursor(Qt.CursorShape.PointingHandCursor)
        self.voice_restart_btn.setToolTip("Restart DropSort once the macOS speech pack finishes downloading")
        self.voice_restart_btn.clicked.connect(self.restart_requested.emit)
        self.voice_restart_btn.setVisible(False)
        self.mic_settings_btn = QPushButton("Mic Settings")
        self.mic_settings_btn.setFixedHeight(22)
        self.mic_settings_btn.setCursor(Qt.CursorShape.PointingHandCursor)
        self.mic_settings_btn.setToolTip("Open system Microphone & Speech privacy settings")
        self.mic_settings_btn.clicked.connect(self.mic_settings_requested.emit)
        self.mic_settings_btn.setVisible(False)
        vp_top.addWidget(self.voice_progress_lbl, stretch=1)
        vp_top.addWidget(self.mic_settings_btn)
        vp_top.addWidget(self.voice_restart_btn)
        self.voice_progress_bar = QProgressBar()
        self.voice_progress_bar.setFixedHeight(6)
        self.voice_progress_bar.setTextVisible(False)
        self.voice_progress_bar.setRange(0, 100)
        vp_lay.addLayout(vp_top)
        vp_lay.addWidget(self.voice_progress_bar)
        self.voice_progress_wrap.setVisible(False)
        card_lay.addWidget(self.voice_progress_wrap)

        quick_row = QHBoxLayout()
        quick_row.setSpacing(6)
        self.pause_resume_btn = QPushButton("Pause")
        self.organize_btn = QPushButton("Sort Now")
        self.undo_btn = QPushButton("Undo")
        self.ai_org_btn = QPushButton("AI Clean")
        for btn, sig in (
            (self.pause_resume_btn, self.pause_resume_requested),
            (self.organize_btn, self.organize_requested),
            (self.undo_btn, self.undo_requested),
            (self.ai_org_btn, self.ai_organize_requested),
        ):
            btn.setCursor(Qt.CursorShape.PointingHandCursor)
            btn.setFixedHeight(27)
            btn.clicked.connect(sig.emit)
            quick_row.addWidget(btn, stretch=1)
        card_lay.addLayout(quick_row)

        self.agent_card.setVisible(False)
        root.addWidget(self.agent_card)

        self.apply_palette(palette)
        self.adjustSize()

    def apply_palette(self, palette: Palette) -> None:
        self._palette = palette
        self.orb.set_palette(palette)
        dark = palette.name == "dark"
        card_bg = "#1A202D" if dark else "#FFFFFF"
        card_border = "#2E374B" if dark else "#DCE3EE"
        inp_bg = "#232B3B" if dark else "#F3F6FA"
        btn_bg = "#242C3D" if dark else "#EFF3F8"
        btn_hover = "#2E384E" if dark else "#E2E8F0"
        self.agent_card.setStyleSheet(
            f"QFrame#FloatingAgentCard {{"
            f"  background-color: {card_bg};"
            f"  border: 1px solid {card_border};"
            f"  border-radius: 16px;"
            f"}}"
        )
        self.title_lbl.setStyleSheet(
            f"color: {palette.text_primary}; font-size: 13px; font-weight: 700; background: transparent; border: none;"
        )
        self.reply_lbl.setStyleSheet(
            f"color: {palette.text_secondary}; font-size: 11.5px; background: transparent; border: none;"
        )
        self.voice_progress_lbl.setStyleSheet(
            f"color: {palette.text_secondary}; font-size: 11px; background: transparent; border: none;"
        )
        self.voice_progress_bar.setStyleSheet(
            "QProgressBar { background-color: rgba(148,163,184,0.22); border: none; border-radius: 3px; }"
            "QProgressBar::chunk { background-color: #1680FB; border-radius: 3px; }"
        )
        self.command_input.setStyleSheet(
            f"QLineEdit {{"
            f"  background-color: {inp_bg}; color: {palette.text_primary};"
            f"  border: 1px solid {card_border}; border-radius: 16px; padding: 0px 12px; font-size: 12px;"
            f"}}"
            f"QLineEdit:focus {{ border: 1.5px solid #3B66F5; }}"
        )
        self.run_btn.setStyleSheet(
            "QPushButton { background-color: #1680FB; color: #FFFFFF; border: none; "
            "border-radius: 16px; padding: 0px 14px; font-size: 12px; font-weight: 600; }"
            "QPushButton:hover { background-color: #258BFF; }"
        )
        pill_css = (
            f"QPushButton {{ background-color: {btn_bg}; color: {palette.text_primary}; "
            f"border: 1px solid {card_border}; border-radius: 12px; padding: 0px 9px; font-size: 11px; font-weight: 600; }}"
            f"QPushButton:hover {{ background-color: {btn_hover}; }}"
        )
        for b in (self.open_btn, self.collapse_btn, self.voice_restart_btn, self.mic_settings_btn, self.pause_resume_btn, self.organize_btn, self.undo_btn, self.ai_org_btn):
            b.setStyleSheet(pill_css)
        self.collapse_btn.setStyleSheet(
            f"QPushButton {{ background-color: {btn_bg}; color: {palette.text_primary}; "
            f"border: 1px solid {card_border}; border-radius: 12px; padding: 0px; font-size: 12px; font-weight: 700; }}"
            f"QPushButton:hover {{ background-color: {btn_hover}; }}"
        )
        self._refresh_status_pills()

    def _refresh_status_pills(self) -> None:
        dark = self._palette.name == "dark"
        if self._organizing:
            pill_bg, pill_fg, pill_txt = "#0D9488", "#FFFFFF", "Organizing"
        elif not self._watching:
            pill_bg = "#FEF3C7" if not dark else "#452A06"
            pill_fg = "#B45309" if not dark else "#FBBF24"
            pill_txt = "Paused"
        else:
            pill_bg = "#DCFCE7" if not dark else "#0B3B28"
            pill_fg = "#15803D" if not dark else "#34D399"
            pill_txt = "Active"
        self.status_pill.setText(pill_txt)
        self.status_pill.setStyleSheet(
            f"background-color: {pill_bg}; color: {pill_fg}; border-radius: 9px; "
            f"padding: 2px 8px; font-size: 10.5px; font-weight: 700;"
        )
        if self._voice_active:
            self.voice_btn.setText("Mic On")
            self.voice_btn.setStyleSheet(
                "QPushButton { background-color: #10B981; color: #FFFFFF; border: none; "
                "border-radius: 12px; padding: 0px 10px; font-size: 11px; font-weight: 700; }"
            )
        else:
            btn_bg = "#242C3D" if dark else "#EFF3F8"
            border = "#2E374B" if dark else "#DCE3EE"
            self.voice_btn.setText("Mic Off")
            self.voice_btn.setStyleSheet(
                f"QPushButton {{ background-color: {btn_bg}; color: {self._palette.text_secondary}; "
                f"border: 1px solid {border}; border-radius: 12px; padding: 0px 10px; font-size: 11px; font-weight: 600; }}"
            )
        self.pause_resume_btn.setText("Resume" if not self._watching else "Pause")

    def is_expanded(self) -> bool:
        return self._expanded

    def set_expanded(self, expanded: bool) -> None:
        self._expanded = bool(expanded)
        self.agent_card.setVisible(self._expanded)
        self.adjustSize()
        self._clamp_to_screen()
        if self._expanded:
            self.command_input.setFocus(Qt.FocusReason.ShortcutFocusReason)

    def _toggle_expanded(self) -> None:
        self.set_expanded(not self._expanded)

    def activate_expanded(self, message: str = "") -> None:
        """Expand the folder agent and pulse its aura when triggered by wake word or hotkey."""
        self._activated = True
        self._wake_flash_timer.start()
        if message:
            self.reply_lbl.setText(message)
        self.set_expanded(True)
        if self.isVisible():
            self.raise_()
            self.activateWindow()
        self._sync_orb()

    def set_reply_text(self, text: str) -> None:
        self.reply_lbl.setText(text)

    def set_voice_download_state(
        self,
        visible: bool,
        text: str = "",
        percent: int = -1,
        show_restart: bool = False,
        show_mic_settings: bool = False,
    ) -> None:
        """Show live macOS speech-pack download progress or permission helper inside agent card."""
        self.voice_progress_wrap.setVisible(bool(visible))
        if visible:
            self.voice_progress_lbl.setText(text or "Preparing macOS offline speech recognition…")
            if percent < 0:
                self.voice_progress_bar.setRange(0, 0)  # indeterminate busy indicator
                self.voice_progress_bar.setVisible(True)
            elif percent == 0:
                self.voice_progress_bar.setVisible(False)
            else:
                self.voice_progress_bar.setVisible(True)
                self.voice_progress_bar.setRange(0, 100)
                self.voice_progress_bar.setValue(max(0, min(100, int(percent))))
            self.voice_restart_btn.setVisible(bool(show_restart))
            self.mic_settings_btn.setVisible(bool(show_mic_settings))
        self.adjustSize()
        self._clamp_to_screen()

    def _clear_wake_flash(self) -> None:
        self._activated = False
        self._sync_orb()

    def set_agent_state(
        self,
        *,
        watching: Optional[bool] = None,
        organizing: Optional[bool] = None,
        pending_count: Optional[int] = None,
        voice_active: Optional[bool] = None,
        voice_detail: str = "",
    ) -> None:
        if watching is not None:
            self._watching = bool(watching)
        if organizing is not None:
            self._organizing = bool(organizing)
        if pending_count is not None:
            self._pending_count = max(0, int(pending_count))
        if voice_active is not None:
            self._voice_active = bool(voice_active)
        if voice_detail:
            self.voice_btn.setToolTip(voice_detail)
        self._refresh_status_pills()
        self._sync_orb()

    def _sync_orb(self) -> None:
        self.orb.set_visual_state(
            watching=self._watching,
            organizing=self._organizing,
            voice_active=self._voice_active,
            activated=self._activated,
            pending_count=self._pending_count,
        )

    def _submit_input(self) -> None:
        txt = self.command_input.text().strip()
        if not txt:
            return
        self.command_input.clear()
        self.command_submitted.emit(txt)

    def _move_by_delta(self, delta: QPoint) -> None:
        self.move(self.pos() + delta)

    def _clamp_to_screen(self) -> None:
        app = QApplication.instance()
        scr = QApplication.screenAt(self.pos()) or (app.primaryScreen() if app else None)
        if scr is None:
            return
        avail = scr.availableGeometry()
        x = max(avail.left() + 8, min(avail.right() - self.width() - 8, self.x()))
        y = max(avail.top() + 8, min(avail.bottom() - self.height() - 8, self.y()))
        self.move(x, y)

    def _emit_clamped_position(self) -> None:
        self._clamp_to_screen()
        self.position_changed.emit(self.x(), self.y())

    def place_default_or_saved(self, saved_pos: str = "") -> None:
        placed = False
        if saved_pos and "," in saved_pos:
            try:
                xs, ys = saved_pos.split(",", 1)
                self.move(int(xs.strip()), int(ys.strip()))
                self._clamp_to_screen()
                placed = True
            except ValueError:
                placed = False
        if not placed:
            app = QApplication.instance()
            scr = app.primaryScreen() if app else None
            if scr is not None:
                avail = scr.availableGeometry()
                self.move(avail.right() - self.width() - 28, avail.bottom() - self.height() - 96)

    def mousePressEvent(self, event) -> None:  # noqa: N802
        if event.button() == Qt.MouseButton.LeftButton and self._expanded:
            self._hdr_drag_origin = event.globalPosition().toPoint()
        super().mousePressEvent(event)

    def mouseMoveEvent(self, event) -> None:  # noqa: N802
        if self._hdr_drag_origin is not None and (event.buttons() & Qt.MouseButton.LeftButton):
            cur = event.globalPosition().toPoint()
            self.move(self.pos() + (cur - self._hdr_drag_origin))
            self._hdr_drag_origin = cur
            event.accept()
            return
        super().mouseMoveEvent(event)

    def mouseReleaseEvent(self, event) -> None:  # noqa: N802
        if self._hdr_drag_origin is not None:
            self._hdr_drag_origin = None
            self._emit_clamped_position()
        super().mouseReleaseEvent(event)

    def dragEnterEvent(self, event) -> None:  # noqa: N802
        self.orb.dragEnterEvent(event)

    def dragLeaveEvent(self, event) -> None:  # noqa: N802
        self.orb.dragLeaveEvent(event)

    def dropEvent(self, event) -> None:  # noqa: N802
        self.orb.dropEvent(event)

    def showEvent(self, event) -> None:  # noqa: N802
        super().showEvent(event)
        if not self._mac_configured:
            self._mac_configured = True
            configure_macos_floating_popup(int(self.winId()), order_front=False)

    def shutdown(self) -> None:
        self._wake_flash_timer.stop()
        self.orb.stop()
        self.close()
