"""Editorial Apple-inspired Onboarding: Animated Logo, Modern Spinner, and Multi-Folder Picker."""

from __future__ import annotations

import math
from pathlib import Path
from typing import Callable, List, Optional, Tuple

from PySide6.QtCore import (
    QEasingCurve,
    QRectF,
    Qt,
    QThread,
    QTimer,
    QVariantAnimation,
    Signal,
)
from PySide6.QtGui import QColor, QMouseEvent, QPainter, QPainterPath, QPen
from PySide6.QtWidgets import (
    QFileDialog,
    QFrame,
    QGridLayout,
    QHBoxLayout,
    QLabel,
    QLineEdit,
    QPushButton,
    QScrollArea,
    QSizePolicy,
    QStackedWidget,
    QVBoxLayout,
    QWidget,
)

from dropsort import __app_name__
from dropsort.platform_utils import get_os_name, get_suggested_watch_folders
from dropsort.ui.animations import AnimatedStackedWidget
from dropsort.ui.avatars import (
    AVATAR_SPECS,
    get_avatar_label,
    render_cartoon_avatar,
    render_cartoon_avatar_icon,
)
from dropsort.ui.theme import Palette


class AnimatedLogoWidget(QWidget):
    """Crisp vector DropSort emblem with gentle breathing & floating arrow motion."""

    def __init__(self, palette: Palette) -> None:
        super().__init__()
        self.palette = palette
        self._phase = 0.0
        self.setFixedSize(96, 96)

        self._anim = QVariantAnimation(self)
        self._anim.setStartValue(0.0)
        self._anim.setEndValue(2.0 * math.pi)
        self._anim.setDuration(2600)
        self._anim.setLoopCount(-1)
        self._anim.valueChanged.connect(self._on_tick)

    def showEvent(self, event) -> None:  # noqa: N802
        super().showEvent(event)
        if self._anim.state() != QVariantAnimation.State.Running:
            self._anim.start()

    def hideEvent(self, event) -> None:  # noqa: N802
        self._anim.stop()
        super().hideEvent(event)

    def _on_tick(self, value) -> None:
        self._phase = float(value)
        self.update()

    def stop_animation(self) -> None:
        self._anim.stop()

    def apply_palette(self, palette: Palette) -> None:
        self.palette = palette
        self.update()

    def paintEvent(self, event) -> None:  # noqa: N802
        p = QPainter(self)
        p.setRenderHint(QPainter.RenderHint.Antialiasing)

        cx, cy = self.width() / 2.0, self.height() / 2.0
        pulse = math.sin(self._phase)

        # Soft halo
        halo_r = 40.0 + pulse * 2.5
        p.setPen(Qt.PenStyle.NoPen)
        p.setBrush(QColor(22, 128, 251, 22))
        p.drawEllipse(QRectF(cx - halo_r, cy - halo_r, halo_r * 2, halo_r * 2))

        # Editorial rounded card base (subtle dark or Cobalt accent cluster)
        card_rect = QRectF(cx - 28, cy - 28, 56, 56)
        p.setBrush(QColor("#1680FB"))
        p.drawRoundedRect(card_rect, 16, 16)

        # Small vibrant corner accents inspired by editorial geometric badges
        p.setBrush(QColor("#F24E1E"))
        p.drawEllipse(QRectF(cx + 14, cy - 32, 14, 14))
        p.setBrush(QColor("#0B7A4B"))
        p.drawEllipse(QRectF(cx - 32, cy + 16, 11, 11))

        # Animated downward sort arrow + tray bar
        y_shift = pulse * 2.2
        pen = QPen(QColor("#FFFFFF"), 3.2, Qt.PenStyle.SolidLine, Qt.PenCapStyle.RoundCap, Qt.PenJoinStyle.RoundJoin)
        p.setPen(pen)

        arrow = QPainterPath()
        arrow.moveTo(cx, cy - 12 + y_shift)
        arrow.lineTo(cx, cy + 5 + y_shift)
        arrow.moveTo(cx - 7.5, cy - 2 + y_shift)
        arrow.lineTo(cx, cy + 5.5 + y_shift)
        arrow.lineTo(cx + 7.5, cy - 2 + y_shift)
        p.drawPath(arrow)

        p.drawLine(int(cx - 11), int(cy + 13), int(cx + 11), int(cy + 13))
        p.end()


class ModernSpinnerWidget(QWidget):
    """Smooth Apple/Figma style rotating arc spinner."""

    def __init__(self, palette: Palette) -> None:
        super().__init__()
        self.palette = palette
        self._angle = 0.0
        self.setFixedSize(56, 56)

        self._anim = QVariantAnimation(self)
        self._anim.setStartValue(0.0)
        self._anim.setEndValue(360.0)
        self._anim.setDuration(950)
        self._anim.setLoopCount(-1)
        self._anim.valueChanged.connect(self._on_tick)

    def start(self) -> None:
        self._anim.start()

    def stop(self) -> None:
        self._anim.stop()

    def hideEvent(self, event) -> None:  # noqa: N802
        self._anim.stop()
        super().hideEvent(event)

    def _on_tick(self, val) -> None:
        self._angle = float(val)
        self.update()

    def apply_palette(self, palette: Palette) -> None:
        self.palette = palette
        self.update()

    def paintEvent(self, event) -> None:  # noqa: N802
        p = QPainter(self)
        p.setRenderHint(QPainter.RenderHint.Antialiasing)

        rect = QRectF(6, 6, self.width() - 12, self.height() - 12)
        track_pen = QPen(QColor(self.palette.border), 4.0, Qt.PenStyle.SolidLine, Qt.PenCapStyle.RoundCap)
        p.setPen(track_pen)
        p.drawEllipse(rect)

        arc_pen = QPen(QColor("#1680FB"), 4.2, Qt.PenStyle.SolidLine, Qt.PenCapStyle.RoundCap)
        p.setPen(arc_pen)
        start_angle = int(-self._angle * 16)
        span_angle = int(115 * 16)
        p.drawArc(rect, start_angle, span_angle)
        p.end()


class ModernCheckBox(QWidget):
    """Crisp circular/rounded Apple-style animated checkbox."""

    toggled = Signal(bool)

    def __init__(self, checked: bool, palette: Palette) -> None:
        super().__init__()
        self._checked = checked
        self.palette = palette
        self.setFixedSize(24, 24)
        self.setCursor(Qt.CursorShape.PointingHandCursor)

    def isChecked(self) -> bool:
        return self._checked

    def setChecked(self, val: bool) -> None:
        self._checked = val
        self.update()

    def apply_palette(self, palette: Palette) -> None:
        self.palette = palette
        self.update()

    def mouseReleaseEvent(self, event: QMouseEvent) -> None:
        if event.button() == Qt.MouseButton.LeftButton:
            self._checked = not self._checked
            self.update()
            self.toggled.emit(self._checked)
        super().mouseReleaseEvent(event)

    def paintEvent(self, event) -> None:  # noqa: N802
        p = QPainter(self)
        p.setRenderHint(QPainter.RenderHint.Antialiasing)
        rect = QRectF(2, 2, 20, 20)

        if self._checked:
            p.setBrush(QColor("#1680FB"))
            p.setPen(Qt.PenStyle.NoPen)
            p.drawEllipse(rect)

            pen = QPen(QColor("#FFFFFF"), 2.2, Qt.PenStyle.SolidLine, Qt.PenCapStyle.RoundCap, Qt.PenJoinStyle.RoundJoin)
            p.setPen(pen)
            path = QPainterPath()
            path.moveTo(7.2, 12.2)
            path.lineTo(10.4, 15.2)
            path.lineTo(16.8, 8.8)
            p.drawPath(path)
        else:
            p.setBrush(QColor(self.palette.bg_surface))
            p.setPen(QPen(QColor(self.palette.switch_off_border), 1.6))
            p.drawEllipse(rect)
        p.end()


class _FolderProbeWorker(QThread):
    """Counts non-hidden files in suggested user folders off the UI thread."""

    finished_counts = Signal(list)

    def __init__(self, folders: List[Tuple[str, Path]]) -> None:
        super().__init__()
        self.folders = folders

    def run(self) -> None:
        results: List[Tuple[str, Path, int]] = []
        for label, path in self.folders:
            count = 0
            if path.exists() and path.is_dir():
                try:
                    for entry in path.iterdir():
                        if not entry.is_dir() and not entry.name.startswith("."):
                            count += 1
                except OSError:
                    count = 0
            results.append((label, path, count))
        self.finished_counts.emit(results)


class _FolderOptionRow(QFrame):
    """Clean selectable folder card for Desktop, Downloads, Documents, etc."""

    def __init__(
        self,
        label: str,
        path: Path,
        item_count: int,
        checked: bool,
        palette: Palette,
    ) -> None:
        super().__init__()
        self.label = label
        self.path = path
        self.palette = palette
        self.setCursor(Qt.CursorShape.PointingHandCursor)

        lay = QHBoxLayout(self)
        lay.setContentsMargins(16, 12, 16, 12)
        lay.setSpacing(12)

        self.checkbox = ModernCheckBox(checked, palette)
        self.checkbox.toggled.connect(lambda _: self._update_style())
        lay.addWidget(self.checkbox)

        text_col = QVBoxLayout()
        text_col.setSpacing(2)
        self._title = QLabel(label)
        self._path_lbl = QLabel(str(path))
        self._path_lbl.setMinimumWidth(120)
        self._path_lbl.setSizePolicy(QSizePolicy.Policy.Ignored, QSizePolicy.Policy.Preferred)
        text_col.addWidget(self._title)
        text_col.addWidget(self._path_lbl)
        lay.addLayout(text_col, stretch=1)

        count_text = f"{item_count} item(s)" if path.exists() else "Will create"
        self._count_lbl = QLabel(count_text)
        self._count_lbl.setMinimumWidth(75)
        self._count_lbl.setAlignment(Qt.AlignmentFlag.AlignRight | Qt.AlignmentFlag.AlignVCenter)
        lay.addWidget(self._count_lbl)

        self._update_style()

    def is_selected(self) -> bool:
        return self.checkbox.isChecked()

    def mouseReleaseEvent(self, event: QMouseEvent) -> None:
        if event.button() == Qt.MouseButton.LeftButton:
            self.checkbox.setChecked(not self.checkbox.isChecked())
            self._update_style()
        super().mouseReleaseEvent(event)

    def _update_style(self, hovered: bool = False) -> None:
        sel = self.checkbox.isChecked()
        border = "#1680FB" if (sel or hovered) else self.palette.border
        bg = self.palette.bg_pill_active if sel else (self.palette.bg_hover if hovered else self.palette.bg_surface)
        self.setStyleSheet(
            f"QFrame {{ background-color: {bg}; border: 1.5px solid {border}; border-radius: 14px; }}"
        )
        self._title.setStyleSheet(
            f"color: {self.palette.text_primary}; font-size: 14px; font-weight: 600; background: transparent; border: none;"
        )
        self._path_lbl.setStyleSheet(
            f"color: {self.palette.text_muted}; font-size: 11.5px; background: transparent; border: none;"
        )
        self._count_lbl.setStyleSheet(
            f"color: {self.palette.text_secondary}; font-size: 12px; font-weight: 500; background: transparent; border: none;"
        )

    def enterEvent(self, event) -> None:  # noqa: N802
        self._update_style(hovered=True)
        super().enterEvent(event)

    def leaveEvent(self, event) -> None:  # noqa: N802
        self._update_style(hovered=False)
        super().leaveEvent(event)


class OnboardingView(QWidget):
    """Multi-step editorial welcome, privacy consent, profile personalization & folder-selection experience."""

    completed = Signal(list)
    profile_selected = Signal(str, str)
    consent_accepted = Signal(bool)
    skipped = Signal()

    def __init__(
        self,
        palette: Palette,
        initial_dirs: List[str],
        initial_name: str = "",
        initial_avatar: str = "fox",
        initial_consent: bool = False,
    ) -> None:
        super().__init__()
        self.palette = palette
        self.initial_dirs = {str(Path(d).expanduser()) for d in initial_dirs}
        self._initial_name = initial_name
        self._initial_consent = initial_consent
        self.selected_avatar = initial_avatar or "fox"
        self._avatar_buttons: Dict[str, QPushButton] = {}
        self._folder_rows: List[_FolderOptionRow] = []
        self._probe_worker: Optional[_FolderProbeWorker] = None
        self._probe_results: Optional[List[Tuple[str, Path, int]]] = None
        self._min_spin_elapsed = False

        root = QVBoxLayout(self)
        top_margin = 44 if get_os_name() == "macos" else 24
        root.setContentsMargins(28, top_margin, 28, 28)
        root.setSpacing(0)

        # Top Bar with Back Circle Button (hidden on step 0)
        top_row = QHBoxLayout()
        self.back_btn = QPushButton("‹")
        self.back_btn.setFixedSize(36, 36)
        self.back_btn.setCursor(Qt.CursorShape.PointingHandCursor)
        self.back_btn.clicked.connect(self._on_back)
        self.back_btn.hide()
        top_row.addWidget(self.back_btn)
        top_row.addStretch()
        root.addLayout(top_row)

        self.stack = AnimatedStackedWidget()
        self.stack.addWidget(self._build_welcome_step())
        self.stack.addWidget(self._build_profile_step())
        self.stack.addWidget(self._build_spinner_step())
        self.stack.addWidget(self._build_folders_step())
        root.addWidget(self.stack, stretch=1)

        self.stack.currentChanged.connect(lambda idx: self.back_btn.setVisible(idx > 0))
        self.apply_palette(palette)

    def selected_name(self) -> str:
        return self.name_input.text().strip()

    def _on_back(self) -> None:
        idx = self.stack.currentIndex()
        if idx == 3:
            self.stack.setCurrentIndexAnimated(1)
        elif idx == 2:
            self.spinner.stop()
            self.stack.setCurrentIndexAnimated(1)
        else:
            self.stack.setCurrentIndexAnimated(0)

    def _build_welcome_step(self) -> QWidget:
        page = QWidget()
        lay = QVBoxLayout(page)
        lay.setAlignment(Qt.AlignmentFlag.AlignCenter)
        lay.setSpacing(14)

        self.anim_logo = AnimatedLogoWidget(self.palette)
        lay.addWidget(self.anim_logo, alignment=Qt.AlignmentFlag.AlignCenter)

        self.badge_lbl = QLabel(f"{__app_name__.upper()}  •  SMART ORGANISER")
        lay.addWidget(self.badge_lbl, alignment=Qt.AlignmentFlag.AlignCenter)

        self.welcome_title = QLabel("Order, effortlessly.")
        self.welcome_title.setAlignment(Qt.AlignmentFlag.AlignCenter)
        lay.addWidget(self.welcome_title)

        self.welcome_sub = QLabel(
            "Keep your Downloads, Desktop, and Documents spotless automatically.\n"
            "Screenshots, images, music, tools, and content-sorted PDFs — newest always first."
        )
        self.welcome_sub.setAlignment(Qt.AlignmentFlag.AlignCenter)
        self.welcome_sub.setWordWrap(True)
        self.welcome_sub.setFixedWidth(520)
        lay.addWidget(self.welcome_sub, alignment=Qt.AlignmentFlag.AlignCenter)

        lay.addSpacing(8)

        # Local-first Privacy Disclaimer & Explicit User Consent Card
        self.privacy_card = QFrame()
        self.privacy_card.setFixedWidth(540)
        pc_lay = QVBoxLayout(self.privacy_card)
        pc_lay.setContentsMargins(18, 14, 18, 14)
        pc_lay.setSpacing(8)

        self.privacy_title = QLabel("100% Local & Private — Your Data Stays on This Device")
        pc_lay.addWidget(self.privacy_title)

        self.privacy_body = QLabel(
            "DropSort processes files, PDFs, OCR text, optional local Ollama AI, and history purely "
            "on this computer. No files, filenames, folder structures, or personal data are ever "
            "uploaded to external servers."
        )
        self.privacy_body.setWordWrap(True)
        pc_lay.addWidget(self.privacy_body)

        consent_row = QFrame()
        consent_row.setCursor(Qt.CursorShape.PointingHandCursor)
        consent_lay = QHBoxLayout(consent_row)
        consent_lay.setContentsMargins(0, 4, 0, 0)
        consent_lay.setSpacing(10)

        self.privacy_consent_chk = ModernCheckBox(self._initial_consent, self.palette)
        self.privacy_consent_chk.toggled.connect(self._on_consent_toggled)
        consent_lay.addWidget(self.privacy_consent_chk, alignment=Qt.AlignmentFlag.AlignTop)

        self.privacy_consent_lbl = QLabel(
            "I understand my data remains strictly local on this device, and I consent to DropSort "
            "scanning and organizing the folders I select."
        )
        self.privacy_consent_lbl.setWordWrap(True)
        consent_lay.addWidget(self.privacy_consent_lbl, stretch=1)

        def _toggle_consent_row(ev: QMouseEvent) -> None:
            if ev.button() == Qt.MouseButton.LeftButton:
                new_val = not self.privacy_consent_chk.isChecked()
                self.privacy_consent_chk.setChecked(new_val)
                self._on_consent_toggled(new_val)
            QFrame.mouseReleaseEvent(consent_row, ev)

        consent_row.mouseReleaseEvent = _toggle_consent_row  # type: ignore[method-assign]
        pc_lay.addWidget(consent_row)
        lay.addWidget(self.privacy_card, alignment=Qt.AlignmentFlag.AlignCenter)

        self.consent_hint_lbl = QLabel("Please confirm consent above before continuing.")
        self.consent_hint_lbl.setAlignment(Qt.AlignmentFlag.AlignCenter)
        lay.addWidget(self.consent_hint_lbl, alignment=Qt.AlignmentFlag.AlignCenter)

        lay.addSpacing(6)

        self.get_started_btn = QPushButton("Get Started")
        self.get_started_btn.setFixedSize(220, 44)
        self.get_started_btn.setCursor(Qt.CursorShape.PointingHandCursor)
        self.get_started_btn.clicked.connect(self._on_get_started)
        lay.addWidget(self.get_started_btn, alignment=Qt.AlignmentFlag.AlignCenter)

        self.skip_btn = QPushButton("Skip setup")
        self.skip_btn.setObjectName("TextBtn")
        self.skip_btn.setCursor(Qt.CursorShape.PointingHandCursor)
        self.skip_btn.clicked.connect(self._on_skip_setup)
        lay.addWidget(self.skip_btn, alignment=Qt.AlignmentFlag.AlignCenter)

        self._sync_consent_state()
        return page

    def _build_profile_step(self) -> QWidget:
        page = QWidget()
        outer = QVBoxLayout(page)
        outer.setAlignment(Qt.AlignmentFlag.AlignCenter)
        outer.setSpacing(0)

        container = QWidget()
        container.setFixedWidth(480)
        lay = QVBoxLayout(container)
        lay.setAlignment(Qt.AlignmentFlag.AlignCenter)
        lay.setContentsMargins(0, 4, 0, 4)
        lay.setSpacing(10)

        self.avatar_preview_lbl = QLabel()
        self.avatar_preview_lbl.setFixedSize(84, 84)
        self.avatar_preview_lbl.setAlignment(Qt.AlignmentFlag.AlignCenter)
        self.avatar_preview_lbl.setPixmap(render_cartoon_avatar(self.selected_avatar, size=78))
        lay.addWidget(self.avatar_preview_lbl, alignment=Qt.AlignmentFlag.AlignCenter)

        self.avatar_name_pill = QLabel(get_avatar_label(self.selected_avatar))
        self.avatar_name_pill.setAlignment(Qt.AlignmentFlag.AlignCenter)
        lay.addWidget(self.avatar_name_pill, alignment=Qt.AlignmentFlag.AlignCenter)

        self.profile_title = QLabel("Personalize your workspace")
        self.profile_title.setAlignment(Qt.AlignmentFlag.AlignCenter)
        lay.addWidget(self.profile_title)

        self.profile_sub = QLabel("Choose your cartoon avatar and enter your name to get started.")
        self.profile_sub.setAlignment(Qt.AlignmentFlag.AlignCenter)
        self.profile_sub.setWordWrap(True)
        lay.addWidget(self.profile_sub)

        lay.addSpacing(4)
        grid_wrap = QWidget()
        grid = QGridLayout(grid_wrap)
        grid.setContentsMargins(0, 4, 0, 4)
        grid.setHorizontalSpacing(12)
        grid.setVerticalSpacing(10)
        self._avatar_buttons.clear()
        for idx, (aid, label, _bg) in enumerate(AVATAR_SPECS):
            btn = QPushButton()
            btn.setFixedSize(64, 64)
            btn.setIconSize(btn.size() * 0.80)
            btn.setIcon(render_cartoon_avatar_icon(aid, size=50))
            btn.setToolTip(label)
            btn.setCursor(Qt.CursorShape.PointingHandCursor)
            btn.clicked.connect(lambda _c=False, a=aid: self._select_avatar(a))
            self._avatar_buttons[aid] = btn
            grid.addWidget(btn, idx // 4, idx % 4)
        lay.addWidget(grid_wrap, alignment=Qt.AlignmentFlag.AlignCenter)

        lay.addSpacing(6)
        self.name_input = QLineEdit(self._initial_name)
        self.name_input.setFixedSize(320, 42)
        self.name_input.setAlignment(Qt.AlignmentFlag.AlignCenter)
        self.name_input.setPlaceholderText("Your name (e.g. Amit)")
        self.name_input.returnPressed.connect(self._on_profile_continue)
        lay.addWidget(self.name_input, alignment=Qt.AlignmentFlag.AlignCenter)

        lay.addSpacing(6)
        self.profile_next_btn = QPushButton("Continue")
        self.profile_next_btn.setFixedSize(220, 44)
        self.profile_next_btn.setCursor(Qt.CursorShape.PointingHandCursor)
        self.profile_next_btn.clicked.connect(self._on_profile_continue)
        lay.addWidget(self.profile_next_btn, alignment=Qt.AlignmentFlag.AlignCenter)

        outer.addWidget(container)
        return page

    def _select_avatar(self, avatar_id: str) -> None:
        self.selected_avatar = avatar_id
        self.avatar_preview_lbl.setPixmap(render_cartoon_avatar(avatar_id, size=78))
        self.avatar_name_pill.setText(get_avatar_label(avatar_id))
        self._refresh_avatar_styles()

    def _refresh_avatar_styles(self) -> None:
        for aid, btn in self._avatar_buttons.items():
            selected = aid == self.selected_avatar
            if selected:
                btn.setStyleSheet(
                    f"QPushButton {{ background-color: {self.palette.bg_pill_active}; "
                    "border: 2.5px solid #1680FB; border-radius: 32px; padding: 3px; }"
                )
            else:
                btn.setStyleSheet(
                    f"QPushButton {{ background-color: {self.palette.bg_surface_alt}; "
                    f"border: 1px solid {self.palette.border}; border-radius: 32px; padding: 3px; }} "
                    f"QPushButton:hover {{ border-color: #1680FB; background-color: {self.palette.bg_hover}; }}"
                )

    def _on_profile_continue(self) -> None:
        self.profile_selected.emit(self.selected_name(), self.selected_avatar)
        self._start_folder_probe()

    def _build_spinner_step(self) -> QWidget:
        page = QWidget()
        lay = QVBoxLayout(page)
        lay.setAlignment(Qt.AlignmentFlag.AlignCenter)
        lay.setSpacing(16)

        self.spinner = ModernSpinnerWidget(self.palette)
        lay.addWidget(self.spinner, alignment=Qt.AlignmentFlag.AlignCenter)

        self.spin_title = QLabel("Checking your folders…")
        self.spin_title.setAlignment(Qt.AlignmentFlag.AlignCenter)
        lay.addWidget(self.spin_title)

        self.spin_sub = QLabel("Preparing Downloads, Desktop, and Documents for smart sorting.")
        self.spin_sub.setAlignment(Qt.AlignmentFlag.AlignCenter)
        lay.addWidget(self.spin_sub)
        return page

    def _build_folders_step(self) -> QWidget:
        page = QWidget()
        outer = QVBoxLayout(page)
        outer.setAlignment(Qt.AlignmentFlag.AlignCenter)
        outer.setSpacing(0)

        container = QWidget()
        container.setFixedWidth(560)
        lay = QVBoxLayout(container)
        lay.setContentsMargins(0, 8, 0, 8)
        lay.setSpacing(10)

        self.folder_title = QLabel("Select folders to organize")
        self.folder_title.setAlignment(Qt.AlignmentFlag.AlignCenter)
        lay.addWidget(self.folder_title)

        self.folder_sub = QLabel(
            "Choose all the folders you want DropSort to monitor and organize."
        )
        self.folder_sub.setAlignment(Qt.AlignmentFlag.AlignCenter)
        self.folder_sub.setWordWrap(True)
        lay.addWidget(self.folder_sub)
        lay.addSpacing(8)

        scroll = QScrollArea()
        scroll.setWidgetResizable(True)
        scroll.setHorizontalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOff)
        scroll.setMinimumHeight(250)
        scroll.setMaximumHeight(320)
        list_holder = QWidget()
        list_holder.setObjectName("ScrollContainer")
        self.folder_list_lay = QVBoxLayout(list_holder)
        self.folder_list_lay.setContentsMargins(0, 4, 0, 4)
        self.folder_list_lay.setSpacing(8)
        scroll.setWidget(list_holder)
        lay.addWidget(scroll)
        lay.addSpacing(8)

        btn_row = QHBoxLayout()
        btn_row.setSpacing(10)
        self.add_custom_btn = QPushButton("+ Add custom folder")
        self.add_custom_btn.setObjectName("OutlinedBtn")
        self.add_custom_btn.setCursor(Qt.CursorShape.PointingHandCursor)
        self.add_custom_btn.clicked.connect(self._add_custom_folder)
        btn_row.addWidget(self.add_custom_btn)

        btn_row.addStretch()

        self.finish_btn = QPushButton("Start Organizing")
        self.finish_btn.setFixedSize(190, 44)
        self.finish_btn.setCursor(Qt.CursorShape.PointingHandCursor)
        self.finish_btn.clicked.connect(self._finish_selection)
        btn_row.addWidget(self.finish_btn)
        lay.addLayout(btn_row)

        outer.addWidget(container)
        return page

    def _on_consent_toggled(self, accepted: bool) -> None:
        self._sync_consent_state()
        self.consent_accepted.emit(bool(accepted))

    def _sync_consent_state(self) -> None:
        accepted = self.privacy_consent_chk.isChecked()
        self.get_started_btn.setEnabled(accepted)
        self.skip_btn.setEnabled(accepted)
        self.consent_hint_lbl.setVisible(not accepted)
        tip = "" if accepted else "Please acknowledge the local data privacy disclaimer above to proceed."
        self.get_started_btn.setToolTip(tip)
        self.skip_btn.setToolTip(tip)

    def _on_get_started(self) -> None:
        if not self.privacy_consent_chk.isChecked():
            self._sync_consent_state()
            return
        self.consent_accepted.emit(True)
        self.stack.setCurrentIndexAnimated(1)
        QTimer.singleShot(140, lambda: self.name_input.setFocus())

    def _on_skip_setup(self) -> None:
        if not self.privacy_consent_chk.isChecked():
            self._sync_consent_state()
            return
        self.consent_accepted.emit(True)
        self.skipped.emit()

    def open_folder_picker(self) -> None:
        """Jump straight into checking and selecting watched folders."""
        self._start_folder_probe()

    def _start_folder_probe(self) -> None:
        self.stack.setCurrentIndexAnimated(2)
        self._probe_results = None
        self._min_spin_elapsed = False
        self.spinner.start()

        QTimer.singleShot(650, self._on_min_spin_done)
        folders = get_suggested_watch_folders()
        self._probe_worker = _FolderProbeWorker(folders)
        self._probe_worker.finished_counts.connect(self._on_probe_done)
        self._probe_worker.start()

    def _on_min_spin_done(self) -> None:
        self._min_spin_elapsed = True
        self._maybe_show_folders()

    def _on_probe_done(self, results: list) -> None:
        self._probe_results = results
        self._maybe_show_folders()

    def _maybe_show_folders(self) -> None:
        if not self._min_spin_elapsed or self._probe_results is None:
            return
        self.spinner.stop()
        self._populate_folder_rows(self._probe_results)
        self.stack.setCurrentIndexAnimated(3)

    def _populate_folder_rows(self, results: List[Tuple[str, Path, int]]) -> None:
        while self.folder_list_lay.count():
            item = self.folder_list_lay.takeAt(0)
            w = item.widget()
            if w is not None:
                w.hide()
                w.setParent(None)
                w.deleteLater()
        self._folder_rows.clear()

        for label, path, count in results:
            checked = str(path) in self.initial_dirs or (not self.initial_dirs and label == "Downloads")
            row = _FolderOptionRow(label, path, count, checked, self.palette)
            self._folder_rows.append(row)
            self.folder_list_lay.addWidget(row)

    def _add_custom_folder(self) -> None:
        chosen = QFileDialog.getExistingDirectory(self, "Select Folder to Organize", str(Path.home()))
        if not chosen:
            return
        p = Path(chosen)
        for row in self._folder_rows:
            if row.path == p:
                row.checkbox.setChecked(True)
                row._update_style()
                return
        count = 0
        if p.exists():
            count = sum(1 for e in p.iterdir() if not e.is_dir() and not e.name.startswith("."))
        row = _FolderOptionRow(p.name, p, count, True, self.palette)
        self._folder_rows.append(row)
        self.folder_list_lay.addWidget(row)

    def _finish_selection(self) -> None:
        selected = [str(r.path) for r in self._folder_rows if r.is_selected()]
        if not selected and self._folder_rows:
            selected = [str(self._folder_rows[0].path)]
        self.profile_selected.emit(self.selected_name(), self.selected_avatar)
        self.completed.emit(selected)

    def stop_background(self) -> None:
        self.anim_logo.stop_animation()
        self.spinner.stop()
        if self._probe_worker and self._probe_worker.isRunning():
            self._probe_worker.wait(1000)

    def apply_palette(self, palette: Palette) -> None:
        self.palette = palette
        self.anim_logo.apply_palette(palette)
        self.spinner.apply_palette(palette)

        self.back_btn.setStyleSheet(
            f"QPushButton {{ background-color: {palette.bg_surface}; color: {palette.text_primary}; "
            f"border: 1px solid {palette.border}; border-radius: 18px; font-size: 20px; padding-bottom: 2px; }} "
            f"QPushButton:hover {{ background-color: {palette.bg_hover}; }}"
        )
        self.badge_lbl.setStyleSheet(
            f"background-color: {palette.text_primary}; color: {palette.bg_canvas}; "
            "border-radius: 10px; padding: 4px 11px; font-size: 10px; font-weight: 700; letter-spacing: 0.7px;"
        )
        self.welcome_title.setStyleSheet(
            f"color: {palette.text_primary}; font-size: 32px; font-weight: 700; letter-spacing: -0.8px;"
        )
        self.welcome_sub.setStyleSheet(
            f"color: {palette.text_muted}; font-size: 14px;"
        )
        self.privacy_card.setStyleSheet(
            f"QFrame {{ background-color: {palette.bg_surface}; border: 1.5px solid {palette.border}; "
            "border-radius: 14px; }"
        )
        self.privacy_title.setStyleSheet(
            f"color: {palette.text_primary}; font-size: 13.5px; font-weight: 700; "
            "background: transparent; border: none;"
        )
        self.privacy_body.setStyleSheet(
            f"color: {palette.text_secondary}; font-size: 12px; background: transparent; border: none;"
        )
        self.privacy_consent_chk.apply_palette(palette)
        self.privacy_consent_lbl.setStyleSheet(
            f"color: {palette.text_primary}; font-size: 12.5px; font-weight: 600; "
            "background: transparent; border: none;"
        )
        self.consent_hint_lbl.setStyleSheet(
            f"color: {palette.warning}; font-size: 11.5px; font-weight: 600;"
        )
        pill_cta = (
            f"QPushButton {{ background-color: {palette.accent}; color: {palette.accent_text_on}; "
            "border: none; border-radius: 22px; font-size: 14px; font-weight: 600; } "
            f"QPushButton:hover {{ background-color: {palette.accent_hover}; }} "
            f"QPushButton:disabled {{ background-color: {palette.border}; color: {palette.text_muted}; }}"
        )
        self.get_started_btn.setStyleSheet(pill_cta)
        self.profile_next_btn.setStyleSheet(pill_cta)
        self.finish_btn.setStyleSheet(pill_cta)
        self.avatar_name_pill.setStyleSheet(
            f"background-color: {palette.bg_pill_active}; color: {palette.text_pill_active}; "
            "border-radius: 10px; padding: 3px 10px; font-size: 11px; font-weight: 600;"
        )
        self.profile_title.setStyleSheet(
            f"color: {palette.text_primary}; font-size: 24px; font-weight: 700; letter-spacing: -0.5px;"
        )
        self.profile_sub.setStyleSheet(f"color: {palette.text_muted}; font-size: 13px;")
        self.name_input.setStyleSheet(
            f"QLineEdit {{ background-color: {palette.bg_input}; color: {palette.text_primary}; "
            f"border: 1.5px solid {palette.border}; border-radius: 21px; padding: 0px 16px; "
            "font-size: 14px; font-weight: 500; } "
            "QLineEdit:focus { border-color: #1680FB; }"
        )
        self._refresh_avatar_styles()
        self.spin_title.setStyleSheet(
            f"color: {palette.text_primary}; font-size: 19px; font-weight: 600;"
        )
        self.spin_sub.setStyleSheet(f"color: {palette.text_muted}; font-size: 13px;")
        self.folder_title.setStyleSheet(
            f"color: {palette.text_primary}; font-size: 23px; font-weight: 700; letter-spacing: -0.4px;"
        )
        self.folder_sub.setStyleSheet(f"color: {palette.text_muted}; font-size: 13px;")
        for row in self._folder_rows:
            row.palette = palette
            row.checkbox.apply_palette(palette)
            row._update_style()
