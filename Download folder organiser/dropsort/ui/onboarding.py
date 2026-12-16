"""Editorial Apple-inspired Onboarding: Animated Logo, Modern Spinner, and Multi-Folder Picker."""

from __future__ import annotations

from pathlib import Path
from typing import Callable, Dict, List, Optional, Tuple

from PySide6.QtCore import (
    QEasingCurve,
    QPointF,
    QRectF,
    Qt,
    QThread,
    QTimer,
    QVariantAnimation,
    Signal,
)
from PySide6.QtGui import (
    QColor,
    QFont,
    QFontMetrics,
    QLinearGradient,
    QMouseEvent,
    QPainter,
    QPainterPath,
    QPen,
    QPixmap,
)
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
    """The DropSort app icon, drawn crisply at any DPI.

    (Name kept for compatibility; it is intentionally static.)
    """

    _ICON_PATH = Path(__file__).resolve().parent / "dropsort_icon.png"

    def __init__(self, palette: Palette, icon_size: int = 64) -> None:
        super().__init__()
        self.palette = palette
        self._icon_size = icon_size
        self._pixmap = QPixmap(str(self._ICON_PATH))
        self.setFixedSize(icon_size + 8, icon_size + 8)

    def stop_animation(self) -> None:
        return

    def apply_palette(self, palette: Palette) -> None:
        self.palette = palette
        self.update()

    def paintEvent(self, event) -> None:  # noqa: N802
        if self._pixmap.isNull():
            return
        p = QPainter(self)
        p.setRenderHint(QPainter.RenderHint.Antialiasing)
        p.setRenderHint(QPainter.RenderHint.SmoothPixmapTransform)
        side = self._icon_size
        x = (self.width() - side) / 2.0
        y = (self.height() - side) / 2.0
        p.drawPixmap(QRectF(x, y, side, side), self._pixmap, QRectF(self._pixmap.rect()))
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


_FOLDER_PALETTES: Tuple[Tuple[str, str, str], ...] = (
    ("#3B82F6", "#60A5FA", "#1D4ED8"),  # Royal Blue (Downloads)
    ("#7C3AED", "#9D7BFF", "#5B3BE8"),  # Glossy Violet (Desktop)
    ("#059669", "#34D399", "#047857"),  # Emerald (Documents)
    ("#D97706", "#FBBF24", "#EA580C"),  # Sunset Amber (Pictures)
    ("#0E8A9C", "#22D3EE", "#0284C7"),  # Cyan Teal
    ("#E11D48", "#FB7185", "#BE123C"),  # Rose
)


def _lerp_color(c0: QColor, c1: QColor, t: float) -> QColor:
    clamped = max(0.0, min(1.0, float(t)))
    return QColor(
        int(c0.red() + (c1.red() - c0.red()) * clamped),
        int(c0.green() + (c1.green() - c0.green()) * clamped),
        int(c0.blue() + (c1.blue() - c0.blue()) * clamped),
        int(c0.alpha() + (c1.alpha() - c0.alpha()) * clamped),
    )


def _folder_accent_for(label: str, path: Path) -> Tuple[QColor, QColor, QColor]:
    low = label.lower()
    if "download" in low:
        b, t, bot = _FOLDER_PALETTES[0]
    elif "desktop" in low:
        b, t, bot = _FOLDER_PALETTES[1]
    elif "document" in low:
        b, t, bot = _FOLDER_PALETTES[2]
    elif "picture" in low or "photo" in low or "image" in low:
        b, t, bot = _FOLDER_PALETTES[3]
    else:
        b, t, bot = _FOLDER_PALETTES[4 + (abs(hash(str(path))) % 2)]
    return QColor(b), QColor(t), QColor(bot)


class _FolderOptionRow(QFrame):
    """Interactive 3D glossy folder card: gray unselected -> colorful animated with item-driven doc stack."""

    changed = Signal()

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
        self.item_count = max(0, int(item_count))
        self.palette = palette
        self.setCursor(Qt.CursorShape.PointingHandCursor)
        self.setFixedHeight(148)
        self.setMinimumWidth(220)
        self.setSizePolicy(QSizePolicy.Policy.Expanding, QSizePolicy.Policy.Fixed)
        self.setAttribute(Qt.WidgetAttribute.WA_Hover, True)

        self.checkbox = ModernCheckBox(checked, palette)
        self.checkbox.setParent(self)
        self.checkbox.hide()
        self.checkbox.toggled.connect(self._on_checkbox_toggled)
        self.changed.connect(self._sync_anim_from_checkbox)

        self._color_t = 1.0 if checked else 0.0
        self._target_color_t = self._color_t
        self._hover_t = 0.0

        self._color_anim = QVariantAnimation(self)
        self._color_anim.setDuration(320)
        self._color_anim.setEasingCurve(QEasingCurve.Type.OutCubic)
        self._color_anim.valueChanged.connect(self._on_color_tick)

        self._hover_anim = QVariantAnimation(self)
        self._hover_anim.setDuration(180)
        self._hover_anim.setEasingCurve(QEasingCurve.Type.OutCubic)
        self._hover_anim.valueChanged.connect(self._on_hover_tick)

        self.setToolTip(f"{label} ({path}) — {self._count_text()}")

    def visible_doc_count(self) -> int:
        if self.item_count <= 0:
            return 0
        return min(5, self.item_count)

    def _count_text(self) -> str:
        if not self.path.exists():
            return "Will create"
        noun = "item" if self.item_count == 1 else "items"
        return f"{self.item_count} {noun}"

    def _short_path_text(self) -> str:
        try:
            home = Path.home()
            if self.path == home or home in self.path.parents:
                return f"~/{self.path.relative_to(home).as_posix()}"
        except Exception:
            pass
        return str(self.path)

    def _on_color_tick(self, val) -> None:
        self._color_t = float(val)
        self.update()

    def _on_hover_tick(self, val) -> None:
        self._hover_t = float(val)
        self.update()

    def _animate_color(self, target: float) -> None:
        self._target_color_t = target
        self._color_anim.stop()
        self._color_anim.setStartValue(self._color_t)
        self._color_anim.setEndValue(target)
        self._color_anim.start()

    def _sync_anim_from_checkbox(self) -> None:
        target = 1.0 if self.checkbox.isChecked() else 0.0
        if abs(target - self._target_color_t) > 0.01:
            self._animate_color(target)

    def _on_checkbox_toggled(self, checked: bool) -> None:
        self._animate_color(1.0 if checked else 0.0)
        self.changed.emit()

    def is_selected(self) -> bool:
        return self.checkbox.isChecked()

    def mouseReleaseEvent(self, event: QMouseEvent) -> None:
        if event.button() == Qt.MouseButton.LeftButton:
            new_val = not self.checkbox.isChecked()
            self.checkbox.setChecked(new_val)
            self._animate_color(1.0 if new_val else 0.0)
            self.changed.emit()
        super().mouseReleaseEvent(event)

    def _update_style(self, hovered: bool = False) -> None:
        target = 1.0 if hovered else 0.0
        self._hover_anim.stop()
        self._hover_anim.setStartValue(self._hover_t)
        self._hover_anim.setEndValue(target)
        self._hover_anim.start()
        self._sync_anim_from_checkbox()
        self.update()

    def enterEvent(self, event) -> None:  # noqa: N802
        self._update_style(hovered=True)
        super().enterEvent(event)

    def leaveEvent(self, event) -> None:  # noqa: N802
        self._update_style(hovered=False)
        super().leaveEvent(event)

    def paintEvent(self, event) -> None:  # noqa: N802
        p = QPainter(self)
        p.setRenderHint(QPainter.RenderHint.Antialiasing)

        dark = self.palette.name == "dark"
        t = self._color_t
        ht = self._hover_t

        box = QRectF(self.rect()).adjusted(6.0, 10.0, -6.0, -6.0)
        left, top, right, bottom = box.left(), box.top(), box.right(), box.bottom()
        w = box.width()
        tab_w = min(98.0, w * 0.37)
        tab_h = 13.0
        r = 14.0

        # Folder gray vs colorful stops
        gray_back = QColor("#2D3340") if dark else QColor("#B9C2CF")
        gray_top = QColor("#3A4252") if dark else QColor("#DCE2EA")
        gray_bot = QColor("#272C37") if dark else QColor("#C1CAD6")

        col_back, col_top, col_bot = _folder_accent_for(self.label, self.path)
        back_col = _lerp_color(gray_back, col_back, t)
        flap_top_col = _lerp_color(gray_top, col_top, t)
        flap_bot_col = _lerp_color(gray_bot, col_bot, t)

        # Soft ambient drop shadow
        sh_alpha = int((14 + 16 * t + 10 * ht) if not dark else (22 + 20 * t + 10 * ht))
        p.setPen(Qt.PenStyle.NoPen)
        p.setBrush(QColor(0, 0, 0, sh_alpha))
        p.drawRoundedRect(QRectF(left + 2.0, top + tab_h + 5.0, w - 4.0, box.height() - tab_h), r, r)

        # 1. Folder back plate with smooth rounded tab
        back_path = QPainterPath()
        shoulder_top = top + tab_h
        back_path.moveTo(left + r, top)
        back_path.lineTo(left + tab_w - 14.0, top)
        back_path.cubicTo(
            left + tab_w - 4.0,
            top,
            left + tab_w,
            shoulder_top,
            left + tab_w + 12.0,
            shoulder_top,
        )
        back_path.lineTo(right - r, shoulder_top)
        back_path.arcTo(QRectF(right - 2 * r, shoulder_top, 2 * r, 2 * r), 90.0, -90.0)
        back_path.lineTo(right, bottom - r)
        back_path.arcTo(QRectF(right - 2 * r, bottom - 2 * r, 2 * r, 2 * r), 0.0, -90.0)
        back_path.lineTo(left + r, bottom)
        back_path.arcTo(QRectF(left, bottom - 2 * r, 2 * r, 2 * r), 270.0, -90.0)
        back_path.lineTo(left, top + r)
        back_path.arcTo(QRectF(left, top, 2 * r, 2 * r), 180.0, -90.0)
        back_path.closeSubpath()

        p.setBrush(back_col)
        p.drawPath(back_path)

        # 2. Fanned document sheets inside folder based on item_count
        pocket_top = shoulder_top + 19.0
        doc_n = self.visible_doc_count()
        if doc_n > 0:
            p.save()
            # Clip documents cleanly above the bottom of the folder and within horizontal pocket
            inner_clip = QPainterPath()
            inner_clip.addRoundedRect(QRectF(left + 8.0, top + 2.0, w - 16.0, bottom - top - 4.0), 10.0, 10.0)
            p.setClipPath(inner_clip)

            lift = 4.5 * t + 3.0 * ht
            sheet_w = min(132.0, w * 0.56)
            sheet_h = 46.0
            cx_docs = left + w * 0.50

            for i in range(doc_n):
                frac = (i / max(1, doc_n - 1)) - 0.5 if doc_n > 1 else 0.0
                angle = frac * (13.0 + 3.0 * t + 2.0 * ht) - 3.0
                dx = frac * (24.0 + 6.0 * doc_n)
                dy = abs(frac) * 3.5 - lift - (doc_n - 1 - i) * 1.1

                p.save()
                p.translate(cx_docs + dx, pocket_top + 4.0 + dy)
                p.rotate(angle)
                doc_rect = QRectF(-sheet_w * 0.5, -20.0, sheet_w, sheet_h)
                sheet_col = QColor("#E5E7EB") if (dark and t < 0.3) else QColor("#FFFFFF")
                sheet_tint = sheet_col.darker(100 + (doc_n - 1 - i) * 3)
                p.setBrush(sheet_tint)
                p.setPen(QPen(QColor(15, 23, 42, 34), 0.9))
                p.drawRoundedRect(doc_rect, 8.0, 8.0)
                p.restore()
            p.restore()

        # 3. Glossy front pocket flap
        flap_rect = QRectF(left, pocket_top, w, bottom - pocket_top)
        flap_path = QPainterPath()
        flap_path.addRoundedRect(flap_rect, r, r)

        flap_grad = QLinearGradient(flap_rect.topLeft(), flap_rect.bottomRight())
        flap_grad.setColorAt(0.0, flap_top_col)
        flap_grad.setColorAt(1.0, flap_bot_col)
        p.setPen(Qt.PenStyle.NoPen)
        p.setBrush(flap_grad)
        p.drawPath(flap_path)

        # Diagonal specular gloss reflection across front flap
        p.save()
        p.setClipPath(flap_path)
        sheen = QPainterPath()
        sheen.moveTo(left + w * 0.25, bottom)
        sheen.lineTo(left + w * 0.68, pocket_top)
        sheen.lineTo(right, pocket_top)
        sheen.lineTo(right - w * 0.14, bottom)
        sheen.closeSubpath()
        p.setBrush(QColor(255, 255, 255, int(20 + 26 * t)))
        p.drawPath(sheen)
        p.restore()

        # Crisp top edge rim
        rim_col = QColor(255, 255, 255, int(65 + 75 * t) if not dark else int(35 + 65 * t))
        p.setPen(QPen(rim_col, 1.1))
        p.setBrush(Qt.BrushStyle.NoBrush)
        p.drawPath(flap_path)

        # 4. Typography & select indicator on front pocket
        gray_title = QColor("#E2E8F0") if dark else QColor("#1F2937")
        gray_sub = QColor("#94A3B8") if dark else QColor("#4B5563")
        title_col = _lerp_color(gray_title, QColor("#FFFFFF"), t)
        sub_col = _lerp_color(gray_sub, QColor(255, 255, 255, 225), t)
        meta_col = _lerp_color(gray_sub, QColor(255, 255, 255, 195), t)

        pad_x = left + 16.0
        # Top-right circular selection badge
        badge_cx = right - 22.0
        badge_cy = pocket_top + 20.0
        if t > 0.08:
            chk_bg = _lerp_color(QColor(255, 255, 255, 0), QColor(255, 255, 255, 235), t)
            p.setBrush(chk_bg)
            p.setPen(QPen(QColor(255, 255, 255, int(140 + 115 * t)), 1.4))
            p.drawEllipse(QPointF(badge_cx, badge_cy), 9.0, 9.0)
            if t > 0.35:
                chk_pen = QPen(col_back, 2.0, Qt.PenStyle.SolidLine, Qt.PenCapStyle.RoundCap, Qt.PenJoinStyle.RoundJoin)
                p.setPen(chk_pen)
                chk = QPainterPath()
                chk.moveTo(badge_cx - 3.6, badge_cy + 0.3)
                chk.lineTo(badge_cx - 1.0, badge_cy + 3.0)
                chk.lineTo(badge_cx + 4.0, badge_cy - 2.6)
                p.drawPath(chk)
        else:
            p.setBrush(Qt.BrushStyle.NoBrush)
            p.setPen(QPen(QColor(255, 255, 255, 110) if dark else QColor(75, 85, 99, 120), 1.4))
            p.drawEllipse(QPointF(badge_cx, badge_cy), 9.0, 9.0)

        title_font = QFont(self.font())
        title_font.setPointSize(14)
        title_font.setBold(True)
        p.setFont(title_font)
        p.setPen(title_col)
        fm_t = QFontMetrics(title_font)
        elided_title = fm_t.elidedText(self.label, Qt.TextElideMode.ElideRight, int(w - 56))
        p.drawText(QRectF(pad_x, pocket_top + 11.0, w - 56.0, 22.0), Qt.AlignmentFlag.AlignLeft | Qt.AlignmentFlag.AlignVCenter, elided_title)

        sub_font = QFont(self.font())
        sub_font.setPointSize(11)
        sub_font.setWeight(QFont.Weight.Medium)
        p.setFont(sub_font)
        p.setPen(sub_col)
        p.drawText(QRectF(pad_x, pocket_top + 32.0, w - 36.0, 18.0), Qt.AlignmentFlag.AlignLeft | Qt.AlignmentFlag.AlignVCenter, self._count_text())

        meta_font = QFont(self.font())
        meta_font.setPointSize(10)
        p.setFont(meta_font)
        p.setPen(meta_col)
        fm_m = QFontMetrics(meta_font)
        elided_path = fm_m.elidedText(self._short_path_text(), Qt.TextElideMode.ElideMiddle, int(w - 32))
        p.drawText(QRectF(pad_x, bottom - 24.0, w - 32.0, 16.0), Qt.AlignmentFlag.AlignLeft | Qt.AlignmentFlag.AlignVCenter, elided_path)
        p.end()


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
        self._welcome_done = False  # True when privacy was already accepted in DropSort Setup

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

        self.stack.currentChanged.connect(self._sync_back_button)
        self.apply_palette(palette)
        self._sync_profile_state()

    def selected_name(self) -> str:
        return self.name_input.text().strip()

    def start_after_consent(self) -> None:
        """Open on the profile step: privacy consent was already given in DropSort Setup."""
        self._welcome_done = True
        self.stack.setCurrentIndex(1)
        self._sync_back_button(1)
        QTimer.singleShot(140, lambda: self.name_input.setFocus())

    def _sync_back_button(self, idx: int) -> None:
        first_step = 1 if self._welcome_done else 0
        self.back_btn.setVisible(idx > first_step)

    def _on_back(self) -> None:
        idx = self.stack.currentIndex()
        if idx == 1 and self._welcome_done:
            return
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

        lay.addSpacing(4)

        self.welcome_title = QLabel("Welcome to DropSort")
        self.welcome_title.setAlignment(Qt.AlignmentFlag.AlignCenter)
        lay.addWidget(self.welcome_title)

        self.welcome_sub = QLabel(
            "DropSort moves new downloads into tidy subfolders as soon as they arrive. "
            "Next, you'll choose which folders it looks after."
        )
        self.welcome_sub.setAlignment(Qt.AlignmentFlag.AlignCenter)
        self.welcome_sub.setWordWrap(True)
        self.welcome_sub.setFixedWidth(480)
        lay.addWidget(self.welcome_sub, alignment=Qt.AlignmentFlag.AlignCenter)

        lay.addSpacing(10)

        # Privacy summary and consent
        self.privacy_card = QFrame()
        self.privacy_card.setObjectName("PrivacyCard")
        self.privacy_card.setFixedWidth(480)
        pc_lay = QVBoxLayout(self.privacy_card)
        pc_lay.setContentsMargins(20, 18, 20, 18)
        pc_lay.setSpacing(6)

        self.privacy_title = QLabel("Your files stay on this computer")
        pc_lay.addWidget(self.privacy_title)

        self.privacy_body = QLabel(
            "DropSort reads and moves files only on this device, and nothing from your files is "
            "uploaded. It goes online only to check for updates, which you can turn off in Settings."
        )
        self.privacy_body.setWordWrap(True)
        pc_lay.addWidget(self.privacy_body)
        pc_lay.addSpacing(6)

        consent_row = QFrame()
        consent_row.setCursor(Qt.CursorShape.PointingHandCursor)
        consent_lay = QHBoxLayout(consent_row)
        consent_lay.setContentsMargins(0, 0, 0, 0)
        consent_lay.setSpacing(10)

        self.privacy_consent_chk = ModernCheckBox(self._initial_consent, self.palette)
        self.privacy_consent_chk.toggled.connect(self._on_consent_toggled)
        consent_lay.addWidget(self.privacy_consent_chk, alignment=Qt.AlignmentFlag.AlignTop)

        self.privacy_consent_lbl = QLabel(
            "Allow DropSort to sort files in the folders I choose"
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

        self.consent_hint_lbl = QLabel("Tick the box above to continue")
        self.consent_hint_lbl.setAlignment(Qt.AlignmentFlag.AlignCenter)
        lay.addWidget(self.consent_hint_lbl, alignment=Qt.AlignmentFlag.AlignCenter)

        lay.addSpacing(6)

        self.get_started_btn = QPushButton("Get started")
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
        self.name_input.textChanged.connect(lambda _: self._sync_profile_state())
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

    def _sync_profile_state(self) -> None:
        has_name = bool(self.selected_name())
        self.profile_next_btn.setEnabled(has_name)
        self.profile_next_btn.setToolTip("" if has_name else "Enter your name to continue")

    def _on_profile_continue(self) -> None:
        if not self.selected_name():
            self._sync_profile_state()
            self.name_input.setFocus()
            return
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
        container.setFixedWidth(620)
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
        scroll.setMinimumHeight(315)
        scroll.setMaximumHeight(370)
        list_holder = QWidget()
        list_holder.setObjectName("ScrollContainer")
        self.folder_list_lay = QGridLayout(list_holder)
        self.folder_list_lay.setContentsMargins(2, 6, 2, 6)
        self.folder_list_lay.setHorizontalSpacing(14)
        self.folder_list_lay.setVerticalSpacing(14)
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
        tip = "" if accepted else "Tick the box above to continue"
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

        for idx, (label, path, count) in enumerate(results):
            checked = str(path) in self.initial_dirs
            row = _FolderOptionRow(label, path, count, checked, self.palette)
            row.changed.connect(self._sync_finish_state)
            self._folder_rows.append(row)
            self.folder_list_lay.addWidget(row, idx // 2, idx % 2)
        self._sync_finish_state()

    def _add_custom_folder(self) -> None:
        chosen = QFileDialog.getExistingDirectory(self, "Select Folder to Organize", str(Path.home()))
        if not chosen:
            return
        p = Path(chosen)
        for row in self._folder_rows:
            if row.path == p:
                row.checkbox.setChecked(True)
                row._update_style()
                self._sync_finish_state()
                return
        count = 0
        if p.exists():
            count = sum(1 for e in p.iterdir() if not e.is_dir() and not e.name.startswith("."))
        row = _FolderOptionRow(p.name, p, count, True, self.palette)
        row.changed.connect(self._sync_finish_state)
        idx = len(self._folder_rows)
        self._folder_rows.append(row)
        self.folder_list_lay.addWidget(row, idx // 2, idx % 2)
        self._sync_finish_state()

    def _sync_finish_state(self) -> None:
        any_selected = any(r.is_selected() for r in self._folder_rows)
        self.finish_btn.setEnabled(any_selected)
        self.finish_btn.setToolTip("" if any_selected else "Select at least one folder")

    def _finish_selection(self) -> None:
        selected = [str(r.path) for r in self._folder_rows if r.is_selected()]
        if not selected:
            self._sync_finish_state()
            return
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
        self.welcome_title.setStyleSheet(
            f"color: {palette.text_primary}; font-size: 30px; font-weight: 700; letter-spacing: -0.6px;"
        )
        self.welcome_sub.setStyleSheet(
            f"color: {palette.text_secondary}; font-size: 14.5px; line-height: 140%;"
        )
        # Scoped by objectName so the border doesn't cascade onto child frames
        self.privacy_card.setStyleSheet(
            f"QFrame#PrivacyCard {{ background-color: {palette.bg_surface}; border: 1px solid {palette.border}; "
            "border-radius: 12px; } "
            "QFrame#PrivacyCard QFrame { background: transparent; border: none; }"
        )
        self.privacy_title.setStyleSheet(
            f"color: {palette.text_primary}; font-size: 14px; font-weight: 600; "
            "background: transparent; border: none;"
        )
        self.privacy_body.setStyleSheet(
            f"color: {palette.text_secondary}; font-size: 13px; background: transparent; border: none;"
        )
        self.privacy_consent_chk.apply_palette(palette)
        self.privacy_consent_lbl.setStyleSheet(
            f"color: {palette.text_primary}; font-size: 13.5px; font-weight: 500; "
            "background: transparent; border: none;"
        )
        self.consent_hint_lbl.setStyleSheet(
            f"color: {palette.text_muted}; font-size: 12px;"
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
