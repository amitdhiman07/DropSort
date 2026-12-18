"""Always-on-top Floating Folder Agent widget (drag-and-drop folder + modern AI command card)."""

from __future__ import annotations

import math
from pathlib import Path
from typing import Optional

from PySide6.QtCore import (
    QPoint,
    QPointF,
    QRectF,
    Qt,
    QTimer,
    QVariantAnimation,
    Signal,
)
from PySide6.QtGui import QColor, QFont, QLinearGradient, QPainter, QPainterPath, QPen, QRadialGradient
from PySide6.QtWidgets import (
    QApplication,
    QFrame,
    QHBoxLayout,
    QLabel,
    QLineEdit,
    QProgressBar,
    QPushButton,
    QSizePolicy,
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
        self.setToolTip("DropSort AI Folder Agent\nDrop files here to organize • Click for commands")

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
            back_c, top_c, bot_c, aura_c, badge_txt = (
                QColor("#0E9F6E"), QColor("#34D399"), QColor("#059669"), QColor("#10B981"), "DROP"
            )
        elif self._organizing:
            back_c, top_c, bot_c, aura_c, badge_txt = (
                QColor("#0D9488"), QColor("#2DD4BF"), QColor("#0F766E"), QColor("#14B8A6"), "SORT…"
            )
        elif self._activated:
            back_c, top_c, bot_c, aura_c, badge_txt = (
                QColor("#4F46E5"), QColor("#818CF8"), QColor("#4338CA"), QColor("#6366F1"), "AGENT"
            )
        elif not self._watching:
            back_c, top_c, bot_c, aura_c, badge_txt = (
                QColor("#B45309"), QColor("#FBBF24"), QColor("#D97706"), QColor("#F59E0B"), "PAUSED"
            )
        else:
            back_c, top_c, bot_c, aura_c, badge_txt = (
                QColor("#5B47D6"), QColor("#9C8FF9"), QColor("#6C5BE4"), QColor("#7C6DF2"), "ACTIVE"
            )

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

        front_rect = QRectF(box.left() + 4.0, pocket_y + 2.0, box.width() - 8.0, box.bottom() - pocket_y - 4.0)
        f = QFont(self.font())
        f.setPixelSize(10)
        f.setWeight(QFont.Weight.Bold)
        p.setFont(f)
        p.setPen(QColor("#FFFFFF"))
        p.drawText(front_rect, int(Qt.AlignmentFlag.AlignCenter), badge_txt)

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

        if self._voice_active:
            mic_r = QRectF(4.0, 3.0, 14.0, 14.0)
            p.setPen(QPen(QColor("#FFFFFF"), 1.3))
            p.setBrush(QColor("#10B981"))
            p.drawEllipse(mic_r)
            p.setPen(Qt.PenStyle.NoPen)
            p.setBrush(QColor("#FFFFFF"))
            p.drawEllipse(QPointF(mic_r.center()), 2.8, 2.8)
        p.end()


class _AgentHeaderEmblem(QWidget):
    """Crisp mini AI glowing folder emblem embedded seamlessly in the expanded header."""

    def __init__(self, parent: Optional[QWidget] = None) -> None:
        super().__init__(parent)
        self.setFixedSize(30, 28)
        self._watching = True
        self._organizing = False
        self._activated = False

    def set_state(self, *, watching: bool, organizing: bool, activated: bool) -> None:
        self._watching = watching
        self._organizing = organizing
        self._activated = activated
        self.update()

    def paintEvent(self, event) -> None:  # noqa: N802
        p = QPainter(self)
        p.setRenderHint(QPainter.RenderHint.Antialiasing)
        if self._organizing:
            c1, c2 = QColor("#14B8A6"), QColor("#0284C7")
        elif self._activated:
            c1, c2 = QColor("#6366F1"), QColor("#3B82F6")
        elif not self._watching:
            c1, c2 = QColor("#F59E0B"), QColor("#D97706")
        else:
            c1, c2 = QColor("#6366F1"), QColor("#8B5CF6")

        grad = QLinearGradient(0, 0, self.width(), self.height())
        grad.setColorAt(0.0, c1)
        grad.setColorAt(1.0, c2)
        bg = QPainterPath()
        bg.addRoundedRect(QRectF(1, 1, self.width() - 2, self.height() - 2), 9.0, 9.0)
        p.fillPath(bg, grad)

        # Mini clean white folder glyph centered inside the glowing AI badge
        f_path = QPainterPath()
        f_path.moveTo(7.5, 9.5)
        f_path.lineTo(12.2, 9.5)
        f_path.lineTo(13.8, 11.3)
        f_path.lineTo(22.5, 11.3)
        f_path.lineTo(22.5, 20.0)
        f_path.lineTo(7.5, 20.0)
        f_path.closeSubpath()
        p.setPen(Qt.PenStyle.NoPen)
        p.setBrush(QColor(255, 255, 255, 235))
        p.drawPath(f_path)

        # Subtle sparkle dot on top-right
        p.setBrush(QColor(255, 255, 255, 210))
        p.drawEllipse(QPointF(23.0, 6.8), 1.6, 1.6)
        p.end()


class FloatingFolderAgentWindow(QWidget):
    """Always-on-top desktop Floating Folder Agent with modern Raycast/Apple-Intelligence UI."""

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
        root.setContentsMargins(8, 8, 8, 8)
        root.setSpacing(0)

        self.orb = FloatingFolderOrb(palette, self)
        self.orb.clicked.connect(self._toggle_expanded)
        self.orb.drag_moved.connect(self._move_by_delta)
        self.orb.drag_finished.connect(self._emit_clamped_position)
        self.orb.files_dropped.connect(self.files_dropped.emit)
        root.addWidget(self.orb, alignment=Qt.AlignmentFlag.AlignLeft)

        self.agent_card = QFrame(self)
        self.agent_card.setObjectName("FloatingAgentCard")
        self.agent_card.setFixedWidth(464)
        _apply_dialog_card_shadow(self.agent_card, blur=34, y_offset=10, alpha=85)
        card_lay = QVBoxLayout(self.agent_card)
        card_lay.setContentsMargins(16, 14, 16, 14)
        card_lay.setSpacing(12)

        # 1. Cohesive Header Bar
        hdr = QHBoxLayout()
        hdr.setSpacing(6)
        self.emblem = _AgentHeaderEmblem(self.agent_card)
        self.title_lbl = QLabel("DropSort AI")
        self.title_lbl.setSizePolicy(QSizePolicy.Policy.Minimum, QSizePolicy.Policy.Fixed)
        self.status_pill = QLabel("Active")
        self.status_pill.setAlignment(Qt.AlignmentFlag.AlignCenter)
        self.status_pill.setSizePolicy(QSizePolicy.Policy.Minimum, QSizePolicy.Policy.Fixed)
        self.voice_btn = QPushButton("Mic Off")
        self.voice_btn.setFixedHeight(28)
        self.voice_btn.setSizePolicy(QSizePolicy.Policy.Minimum, QSizePolicy.Policy.Fixed)
        self.voice_btn.setCursor(Qt.CursorShape.PointingHandCursor)
        self.voice_btn.setToolTip("Toggle hands-free 'drop ...' voice commands")
        self.voice_btn.clicked.connect(lambda: self.voice_toggled.emit(not self._voice_active))
        self.open_btn = QPushButton("Open")
        self.open_btn.setFixedHeight(28)
        self.open_btn.setSizePolicy(QSizePolicy.Policy.Minimum, QSizePolicy.Policy.Fixed)
        self.open_btn.setCursor(Qt.CursorShape.PointingHandCursor)
        self.open_btn.clicked.connect(self.open_app_requested.emit)
        self.collapse_btn = QPushButton("–")
        self.collapse_btn.setFixedSize(28, 28)
        self.collapse_btn.setCursor(Qt.CursorShape.PointingHandCursor)
        self.collapse_btn.setToolTip("Collapse back to floating folder")
        self.collapse_btn.clicked.connect(lambda: self.set_expanded(False))

        hdr.addWidget(self.emblem)
        hdr.addWidget(self.title_lbl)
        hdr.addWidget(self.status_pill)
        hdr.addStretch(1)
        hdr.addWidget(self.voice_btn)
        hdr.addWidget(self.open_btn)
        hdr.addWidget(self.collapse_btn)
        card_lay.addLayout(hdr)

        # 2. Integrated Command Bar Shell
        self.cmd_shell = QFrame(self.agent_card)
        self.cmd_shell.setObjectName("AgentCommandShell")
        self.cmd_shell.setFixedHeight(42)
        cmd_row = QHBoxLayout(self.cmd_shell)
        cmd_row.setContentsMargins(12, 5, 6, 5)
        cmd_row.setSpacing(8)
        self.sparkle_lbl = QLabel("✦")
        self.sparkle_lbl.setAlignment(Qt.AlignmentFlag.AlignCenter)
        self.command_input = QLineEdit()
        self.command_input.setPlaceholderText("Command: drop, pause 30m, resume, sort, undo…")
        self.command_input.returnPressed.connect(self._submit_input)
        self.run_btn = QPushButton("Run")
        self.run_btn.setFixedHeight(30)
        self.run_btn.setCursor(Qt.CursorShape.PointingHandCursor)
        self.run_btn.clicked.connect(self._submit_input)
        cmd_row.addWidget(self.sparkle_lbl)
        cmd_row.addWidget(self.command_input, stretch=1)
        cmd_row.addWidget(self.run_btn)
        card_lay.addWidget(self.cmd_shell)

        # 3. Clean Assistant Status / Setup Panel (no overlapping or clipped text)
        self.response_box = QFrame(self.agent_card)
        self.response_box.setObjectName("AgentResponseBox")
        self.response_box.setSizePolicy(QSizePolicy.Policy.Preferred, QSizePolicy.Policy.Minimum)
        rb_lay = QVBoxLayout(self.response_box)
        rb_lay.setContentsMargins(12, 10, 12, 12)
        rb_lay.setSpacing(8)

        self.reply_lbl = QLabel("Drop files onto the folder, or type a command above.")
        self.reply_lbl.setWordWrap(True)
        self.reply_lbl.setSizePolicy(QSizePolicy.Policy.Preferred, QSizePolicy.Policy.Minimum)
        rb_lay.addWidget(self.reply_lbl)

        self.voice_progress_wrap = QWidget()
        self.voice_progress_wrap.setSizePolicy(QSizePolicy.Policy.Preferred, QSizePolicy.Policy.Minimum)
        vp_lay = QVBoxLayout(self.voice_progress_wrap)
        vp_lay.setContentsMargins(0, 2, 0, 2)
        vp_lay.setSpacing(8)

        self.voice_progress_lbl = QLabel("")
        self.voice_progress_lbl.setWordWrap(True)
        self.voice_progress_lbl.setSizePolicy(QSizePolicy.Policy.Preferred, QSizePolicy.Policy.Minimum)
        vp_lay.addWidget(self.voice_progress_lbl)

        self.voice_progress_bar = QProgressBar()
        self.voice_progress_bar.setFixedHeight(6)
        self.voice_progress_bar.setTextVisible(False)
        self.voice_progress_bar.setRange(0, 100)
        vp_lay.addWidget(self.voice_progress_bar)

        vp_actions = QHBoxLayout()
        vp_actions.setContentsMargins(0, 2, 0, 0)
        vp_actions.setSpacing(8)
        vp_actions.addStretch(1)
        self.mic_settings_btn = QPushButton("Mic Settings")
        self.mic_settings_btn.setFixedHeight(28)
        self.mic_settings_btn.setSizePolicy(QSizePolicy.Policy.Minimum, QSizePolicy.Policy.Fixed)
        self.mic_settings_btn.setCursor(Qt.CursorShape.PointingHandCursor)
        self.mic_settings_btn.setToolTip("Open system Microphone & Speech privacy settings")
        self.mic_settings_btn.clicked.connect(self.mic_settings_requested.emit)
        self.mic_settings_btn.setVisible(False)
        self.voice_restart_btn = QPushButton("Restart")
        self.voice_restart_btn.setFixedHeight(28)
        self.voice_restart_btn.setSizePolicy(QSizePolicy.Policy.Minimum, QSizePolicy.Policy.Fixed)
        self.voice_restart_btn.setCursor(Qt.CursorShape.PointingHandCursor)
        self.voice_restart_btn.setToolTip("Restart DropSort once Microphone or Speech access is enabled")
        self.voice_restart_btn.clicked.connect(self.restart_requested.emit)
        self.voice_restart_btn.setVisible(False)
        vp_actions.addWidget(self.mic_settings_btn)
        vp_actions.addWidget(self.voice_restart_btn)
        vp_lay.addLayout(vp_actions)

        self.voice_progress_wrap.setVisible(False)
        rb_lay.addWidget(self.voice_progress_wrap)
        card_lay.addWidget(self.response_box)

        # 4. Modern Quick Action Pills
        quick_row = QHBoxLayout()
        quick_row.setSpacing(8)
        self.pause_resume_btn = QPushButton("Pause")
        self.organize_btn = QPushButton("Sort Now")
        self.undo_btn = QPushButton("Undo")
        self.ai_org_btn = QPushButton("✦ AI Clean")
        for btn, sig in (
            (self.pause_resume_btn, self.pause_resume_requested),
            (self.organize_btn, self.organize_requested),
            (self.undo_btn, self.undo_requested),
            (self.ai_org_btn, self.ai_organize_requested),
        ):
            btn.setCursor(Qt.CursorShape.PointingHandCursor)
            btn.setFixedHeight(30)
            btn.clicked.connect(sig.emit)
            quick_row.addWidget(btn, stretch=1)
        card_lay.addLayout(quick_row)

        self.agent_card.setVisible(False)
        root.addWidget(self.agent_card)

        self.apply_palette(palette)
        self._refit_card_height()

    def apply_palette(self, palette: Palette) -> None:
        self._palette = palette
        self.orb.set_palette(palette)
        dark = palette.name == "dark"
        card_bg = "#151A25" if dark else "#FFFFFF"
        card_border = "#283247" if dark else "#E2E8F2"
        shell_bg = "#1D2434" if dark else "#F8FAFD"
        resp_bg = "#1B2130" if dark else "#F4F7FB"
        btn_bg = "#21293A" if dark else "#FFFFFF"
        btn_hover = "#2B354B" if dark else "#F1F5FA"
        btn_border = "#313D55" if dark else "#DCE3EE"

        self.agent_card.setStyleSheet(
            f"QFrame#FloatingAgentCard {{"
            f"  background-color: {card_bg};"
            f"  border: 1px solid {card_border};"
            f"  border-radius: 18px;"
            f"}}"
        )
        self.title_lbl.setStyleSheet(
            f"color: {palette.text_primary}; font-size: 14px; font-weight: 700; background: transparent; border: none;"
        )
        self.sparkle_lbl.setStyleSheet(
            "color: #6366F1; font-size: 14px; font-weight: 700; background: transparent; border: none;"
        )
        self.cmd_shell.setStyleSheet(
            f"QFrame#AgentCommandShell {{"
            f"  background-color: {shell_bg};"
            f"  border: 1px solid {btn_border};"
            f"  border-radius: 13px;"
            f"}}"
        )
        self.command_input.setStyleSheet(
            f"QLineEdit {{ background: transparent; border: none; color: {palette.text_primary}; font-size: 12.5px; padding: 0px; }}"
        )
        self.run_btn.setStyleSheet(
            "QPushButton { background-color: qlineargradient(x1:0,y1:0,x2:1,y2:1, stop:0 #4F46E5, stop:1 #2563EB);"
            " color: #FFFFFF; border: none; border-radius: 10px; padding: 0px 14px; font-size: 12px; font-weight: 600; }"
            "QPushButton:hover { background-color: #4338CA; }"
        )
        self.response_box.setStyleSheet(
            f"QFrame#AgentResponseBox {{"
            f"  background-color: {resp_bg};"
            f"  border: 1px solid {card_border};"
            f"  border-radius: 12px;"
            f"}}"
        )
        self.reply_lbl.setStyleSheet(
            f"color: {palette.text_primary}; font-size: 12px; line-height: 1.35; background: transparent; border: none;"
        )
        self.voice_progress_lbl.setStyleSheet(
            f"color: {palette.text_secondary}; font-size: 11.5px; background: transparent; border: none;"
        )
        self.voice_progress_bar.setStyleSheet(
            "QProgressBar { background-color: rgba(148,163,184,0.22); border: none; border-radius: 2px; }"
            "QProgressBar::chunk { background-color: #4F46E5; border-radius: 2px; }"
        )

        pill_css = (
            f"QPushButton {{ background-color: {btn_bg}; color: {palette.text_primary}; "
            f"border: 1px solid {btn_border}; border-radius: 14px; padding: 0px 12px; font-size: 11.5px; font-weight: 600; }}"
            f"QPushButton:hover {{ background-color: {btn_hover}; }}"
        )
        for b in (self.open_btn, self.voice_restart_btn, self.mic_settings_btn):
            b.setStyleSheet(pill_css)
        self.collapse_btn.setStyleSheet(
            f"QPushButton {{ background-color: {btn_bg}; color: {palette.text_secondary}; "
            f"border: 1px solid {btn_border}; border-radius: 14px; padding: 0px; font-size: 13px; font-weight: 700; }}"
            f"QPushButton:hover {{ background-color: {btn_hover}; color: {palette.text_primary}; }}"
        )

        action_css = (
            f"QPushButton {{ background-color: {btn_bg}; color: {palette.text_primary}; "
            f"border: 1px solid {btn_border}; border-radius: 15px; padding: 0px 10px; font-size: 12px; font-weight: 600; }}"
            f"QPushButton:hover {{ background-color: {btn_hover}; }}"
        )
        for b in (self.organize_btn, self.undo_btn):
            b.setStyleSheet(action_css)

        ai_bg = "rgba(99, 102, 241, 0.14)" if dark else "#EEF2FF"
        ai_fg = "#A5B4FC" if dark else "#4338CA"
        ai_bd = "#4F46E5" if dark else "#C7D2FE"
        self.ai_org_btn.setStyleSheet(
            f"QPushButton {{ background-color: {ai_bg}; color: {ai_fg}; "
            f"border: 1px solid {ai_bd}; border-radius: 15px; padding: 0px 10px; font-size: 12px; font-weight: 600; }}"
            f"QPushButton:hover {{ background-color: rgba(99, 102, 241, 0.24); }}"
        )
        self._refresh_status_pills()

    def _refresh_status_pills(self) -> None:
        dark = self._palette.name == "dark"
        if self._organizing:
            pill_bg, pill_fg, pill_txt = "#0D9488", "#FFFFFF", "● Sorting"
        elif not self._watching:
            pill_bg = "#FEF3C7" if not dark else "#452A06"
            pill_fg = "#B45309" if not dark else "#FBBF24"
            pill_txt = "● Paused"
        else:
            pill_bg = "#DCFCE7" if not dark else "#0B3B28"
            pill_fg = "#15803D" if not dark else "#34D399"
            pill_txt = "● Active"
        if self._pending_count > 0:
            pill_txt = f"{pill_txt} · {self._pending_count}"
        self.status_pill.setText(pill_txt)
        self.status_pill.setStyleSheet(
            f"background-color: {pill_bg}; color: {pill_fg}; border-radius: 10px; "
            f"padding: 3px 9px; font-size: 11px; font-weight: 700;"
        )
        self.title_lbl.setMinimumWidth(self.title_lbl.sizeHint().width())
        self.status_pill.setMinimumWidth(self.status_pill.sizeHint().width())

        if self._voice_active:
            self.voice_btn.setText("Mic On")
            self.voice_btn.setStyleSheet(
                "QPushButton { background-color: #10B981; color: #FFFFFF; border: none; "
                "border-radius: 14px; padding: 0px 11px; font-size: 11.5px; font-weight: 700; }"
            )
        else:
            btn_bg = "#21293A" if dark else "#F3F6FA"
            border = "#313D55" if dark else "#DCE3EE"
            self.voice_btn.setText("Mic Off")
            self.voice_btn.setStyleSheet(
                f"QPushButton {{ background-color: {btn_bg}; color: {self._palette.text_secondary}; "
                f"border: 1px solid {border}; border-radius: 14px; padding: 0px 11px; font-size: 11.5px; font-weight: 600; }}"
            )
        self.voice_btn.setMinimumWidth(self.voice_btn.sizeHint().width())
        self.open_btn.setMinimumWidth(self.open_btn.sizeHint().width())

        btn_bg = "#21293A" if dark else "#FFFFFF"
        border = "#313D55" if dark else "#DCE3EE"
        if not self._watching:
            self.pause_resume_btn.setText("Resume")
            res_bg = "#059669" if not dark else "#10B981"
            self.pause_resume_btn.setStyleSheet(
                f"QPushButton {{ background-color: {res_bg}; color: #FFFFFF; border: none; "
                f"border-radius: 15px; padding: 0px 10px; font-size: 12px; font-weight: 700; }}"
                f"QPushButton:hover {{ background-color: #047857; }}"
            )
        else:
            self.pause_resume_btn.setText("Pause")
            self.pause_resume_btn.setStyleSheet(
                f"QPushButton {{ background-color: {btn_bg}; color: {self._palette.text_primary}; "
                f"border: 1px solid {border}; border-radius: 15px; padding: 0px 10px; font-size: 12px; font-weight: 600; }}"
            )
        self.emblem.set_state(watching=self._watching, organizing=self._organizing, activated=self._activated)

    def is_expanded(self) -> bool:
        return self._expanded

    def _refit_card_height(self) -> None:
        """Idempotently compute exact widths & wrapped heights so the card never clips or grows across polls."""
        card_w = 464
        wrap_w = card_w - 56  # card horizontal margins (32) + response_box horizontal margins (24)
        self.agent_card.setFixedWidth(card_w)

        # Reset label + container constraints before measuring so repeated polls NEVER ratchet height.
        for widget in (
            self.reply_lbl,
            self.voice_progress_lbl,
            self.voice_progress_wrap,
            self.response_box,
            self.agent_card,
        ):
            widget.setMinimumHeight(0)
            widget.setMaximumHeight(16777215)

        reply_txt = self.reply_lbl.text()
        self.reply_lbl.setFixedWidth(wrap_w)
        reply_h = max(18, self.reply_lbl.heightForWidth(wrap_w)) if reply_txt else 0
        self.reply_lbl.setFixedHeight(reply_h)

        show_vp = not self.voice_progress_wrap.isHidden()
        vp_txt = self.voice_progress_lbl.text() if show_vp else ""
        self.voice_progress_lbl.setFixedWidth(wrap_w)
        vp_lbl_h = max(18, self.voice_progress_lbl.heightForWidth(wrap_w)) if vp_txt else 0
        self.voice_progress_lbl.setFixedHeight(vp_lbl_h)

        for container in (self.voice_progress_wrap, self.response_box, self.agent_card, self):
            lay = container.layout()
            if lay is not None:
                lay.invalidate()
                lay.activate()

        if show_vp and self.voice_progress_wrap.layout() is not None:
            vp_h = self.voice_progress_wrap.layout().sizeHint().height()
            self.voice_progress_wrap.setFixedHeight(vp_h)
        else:
            self.voice_progress_wrap.setFixedHeight(0)

        if self.response_box.layout() is not None:
            self.response_box.layout().invalidate()
            self.response_box.layout().activate()
            self.response_box.setFixedHeight(self.response_box.layout().sizeHint().height())

        if self._expanded:
            if self.agent_card.layout() is not None:
                self.agent_card.layout().invalidate()
                self.agent_card.layout().activate()
            card_h = self.agent_card.layout().sizeHint().height()
            self.agent_card.setFixedSize(card_w, card_h)
            self.setFixedSize(card_w + 16, card_h + 16)
        else:
            orb_sz = self.orb.sizeHint()
            self.setFixedSize(orb_sz.width() + 16, orb_sz.height() + 16)

    def set_expanded(self, expanded: bool) -> None:
        self._expanded = bool(expanded)
        self.orb.setVisible(not self._expanded)
        self.agent_card.setVisible(self._expanded)
        self._refit_card_height()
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
        self._refit_card_height()
        self._clamp_to_screen()

    def set_voice_download_state(
        self,
        visible: bool,
        text: str = "",
        percent: int = -1,
        show_restart: bool = False,
        show_mic_settings: bool = False,
    ) -> None:
        """Show live macOS speech-pack download progress or permission helper cleanly."""
        self.voice_progress_wrap.setVisible(bool(visible))
        if visible:
            self.voice_progress_lbl.setText(text or "Preparing offline speech recognition…")
            if percent < 0:
                self.voice_progress_bar.setRange(0, 0)
                self.voice_progress_bar.setVisible(True)
            elif percent == 0:
                self.voice_progress_bar.setVisible(False)
            else:
                self.voice_progress_bar.setVisible(True)
                self.voice_progress_bar.setRange(0, 100)
                self.voice_progress_bar.setValue(max(0, min(100, int(percent))))
            self.voice_restart_btn.setVisible(bool(show_restart))
            self.mic_settings_btn.setVisible(bool(show_mic_settings))
        self._refit_card_height()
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
