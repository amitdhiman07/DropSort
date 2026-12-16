"""Bottom-right animated cartoon avatar popup notification widget (glass card, particles, spring motion)."""

from __future__ import annotations

import math
from typing import Callable, Optional

from PySide6.QtCore import (
    QEasingCurve,
    QPoint,
    QPointF,
    QPropertyAnimation,
    QRect,
    QRectF,
    Qt,
    QTimer,
    QVariantAnimation,
    Signal,
)
from PySide6.QtGui import (
    QColor,
    QCursor,
    QLinearGradient,
    QPainter,
    QPainterPath,
    QPen,
    QRadialGradient,
)
from PySide6.QtWidgets import (
    QApplication,
    QFrame,
    QHBoxLayout,
    QLabel,
    QPushButton,
    QVBoxLayout,
    QWidget,
)

from dropsort.platform_utils import get_os_name
from dropsort.ui.avatars import render_cartoon_avatar
from dropsort.ui.macos_native import configure_macos_floating_popup
from dropsort.ui.theme import Palette


class AnimatedMoodAvatar(QWidget):
    """Animated cartoon avatar with ambient aura, pulsing halo, and mood particle effects."""

    def __init__(self, avatar_id: str = "fox", mood: str = "happy", size: int = 44) -> None:
        super().__init__()
        self._avatar_id = avatar_id
        self._mood = mood
        self._is_live_stage = False
        self._phase = 0.0
        self.setFixedSize(size, size)

        self._anim = QVariantAnimation(self)
        self._anim.setStartValue(0.0)
        self._anim.setEndValue(2.0 * math.pi)
        self._anim.setDuration(1400)
        self._anim.setLoopCount(-1)
        self._anim.valueChanged.connect(self._on_tick)

    def _on_tick(self, val) -> None:
        self._phase = float(val)
        self.update()

    def set_state(self, avatar_id: str, mood: str, is_live_stage: bool = False) -> None:
        self._avatar_id = avatar_id
        self._mood = mood
        self._is_live_stage = is_live_stage
        self._anim.setDuration(1150 if is_live_stage else (1300 if mood == "happy" else 1600))
        if self.isVisible() and self._anim.state() != QVariantAnimation.State.Running:
            self._anim.start()
        self.update()

    def showEvent(self, event) -> None:  # noqa: N802
        super().showEvent(event)
        if self._anim.state() != QVariantAnimation.State.Running:
            self._anim.start()

    def hideEvent(self, event) -> None:  # noqa: N802
        self._anim.stop()
        super().hideEvent(event)

    def stop(self) -> None:
        self._anim.stop()

    def paintEvent(self, event) -> None:  # noqa: N802
        p = QPainter(self)
        p.setRenderHint(QPainter.RenderHint.Antialiasing)
        p.setRenderHint(QPainter.RenderHint.SmoothPixmapTransform)

        scale = min(self.width(), self.height()) / 76.0
        p.scale(scale, scale)
        cx = 38.0
        cy = 38.0
        pulse = 0.5 + 0.5 * math.sin(self._phase)

        # Ambient radial glow behind avatar
        if self._is_live_stage:
            aura_col = QColor("#1680FB")
        elif self._mood == "coffee":
            aura_col = QColor("#D97706")
        elif self._mood == "happy":
            aura_col = QColor("#10B981")
        else:
            aura_col = QColor("#F97316")

        glow = QRadialGradient(cx, cy, 36.0)
        glow_c1 = QColor(aura_col)
        glow_c1.setAlpha(int(48 + 26 * pulse))
        glow_c2 = QColor(aura_col)
        glow_c2.setAlpha(0)
        glow.setColorAt(0.0, glow_c1)
        glow.setColorAt(1.0, glow_c2)
        p.setPen(Qt.PenStyle.NoPen)
        p.setBrush(glow)
        p.drawEllipse(QPointF(cx, cy), 36.0, 36.0)

        # Mood-specific orbital/halo rings + particles
        if self._is_live_stage:
            # Smooth orbital scanner arc
            p.setBrush(Qt.BrushStyle.NoBrush)
            ring_col = QColor("#1680FB")
            ring_col.setAlpha(190)
            p.setPen(QPen(ring_col, 2.2, Qt.PenStyle.SolidLine, Qt.PenCapStyle.RoundCap))
            arc_rect = QRectF(cx - 30.0, cy - 30.0, 60.0, 60.0)
            start_deg = (self._phase / (2.0 * math.pi)) * 360.0
            p.drawArc(arc_rect, int(start_deg * 16), int(125 * 16))
            rad = math.radians(-start_deg)
            dot_x = cx + 30.0 * math.cos(rad)
            dot_y = cy + 30.0 * math.sin(rad)
            p.setPen(Qt.PenStyle.NoPen)
            p.setBrush(QColor("#60A5FA"))
            p.drawEllipse(QPointF(dot_x, dot_y), 3.0, 3.0)
        elif self._mood == "coffee":
            # Warm espresso glow + floating steam/heart motes
            ripple_t = (self._phase / (2.0 * math.pi)) % 1.0
            ripple_r = 25.0 + 10.0 * ripple_t
            ripple_col = QColor("#F59E0B")
            ripple_col.setAlpha(int(125 * (1.0 - ripple_t)))
            p.setBrush(Qt.BrushStyle.NoBrush)
            p.setPen(QPen(ripple_col, 1.7))
            p.drawEllipse(QPointF(cx, cy), ripple_r, ripple_r)

            coffee_specs = [
                (0.0, -27.0, "#FBBF24", 2.9),
                (1.4, 26.0, "#FB7185", 2.8),
                (2.9, -22.0, "#FDE68A", 2.5),
                (4.3, 22.0, "#F59E0B", 2.6),
            ]
            p.setPen(Qt.PenStyle.NoPen)
            for offset, base_dx, col_hex, radius in coffee_specs:
                prog = ((self._phase + offset) / (2.0 * math.pi)) % 1.0
                px = cx + base_dx + math.sin(prog * 2.0 * math.pi + offset) * 2.8
                py = cy + 16.0 - prog * 44.0
                c = QColor(col_hex)
                c.setAlpha(int(230 * math.sin(prog * math.pi)))
                p.setBrush(c)
                p.drawEllipse(QPointF(px, py), radius, radius)
        elif self._mood == "happy":
            # Expanding gentle celebration ripple
            ripple_t = (self._phase / (2.0 * math.pi)) % 1.0
            ripple_r = 25.0 + 11.0 * ripple_t
            ripple_col = QColor("#10B981")
            ripple_col.setAlpha(int(120 * (1.0 - ripple_t)))
            p.setBrush(Qt.BrushStyle.NoBrush)
            p.setPen(QPen(ripple_col, 1.6))
            p.drawEllipse(QPointF(cx, cy), ripple_r, ripple_r)

            # Floating multi-color celebration sparkles
            confetti_specs = [
                (0.0, -29.0, "#FBBF24", 3.1),
                (1.3, 27.0, "#34D399", 2.7),
                (2.6, -24.0, "#38BDF8", 2.8),
                (3.9, 25.0, "#FB7185", 2.5),
                (5.1, -12.0, "#A78BFA", 2.4),
            ]
            p.setPen(Qt.PenStyle.NoPen)
            for offset, base_dx, col_hex, radius in confetti_specs:
                prog = ((self._phase + offset) / (2.0 * math.pi)) % 1.0
                px = cx + base_dx + math.sin(prog * 2.0 * math.pi + offset) * 3.0
                py = cy + 16.0 - prog * 46.0
                c = QColor(col_hex)
                c.setAlpha(int(235 * math.sin(prog * math.pi)))
                p.setBrush(c)
                p.drawEllipse(QPointF(px, py), radius, radius)
        else:
            # Soft pulse + gently falling mist/teardrop motes
            pulse_col = QColor("#EF4444")
            pulse_col.setAlpha(int(55 + 45 * pulse))
            p.setBrush(Qt.BrushStyle.NoBrush)
            p.setPen(QPen(pulse_col, 1.5))
            p.drawEllipse(QPointF(cx, cy), 28.0 + pulse * 2.0, 28.0 + pulse * 2.0)

            drop_specs = [
                (0.2, -25.0, 2.3),
                (2.1, 25.0, 2.5),
                (4.0, -17.0, 2.0),
                (5.2, 19.0, 2.1),
            ]
            p.setPen(Qt.PenStyle.NoPen)
            for offset, base_dx, rad in drop_specs:
                prog = ((self._phase + offset) / (2.0 * math.pi)) % 1.0
                px = cx + base_dx
                py = cy - 22.0 + prog * 44.0
                c = QColor("#60A5FA")
                c.setAlpha(int(200 * math.sin(prog * math.pi)))
                p.setBrush(c)
                p.drawEllipse(QPointF(px, py), rad * 0.85, rad * 1.25)

        # Avatar sprite transform (playful tilt+bounce when happy, tremor when sad, float when live)
        sprite_mood = "happy" if self._mood == "coffee" else self._mood
        pm = render_cartoon_avatar(self._avatar_id, size=54, mood=sprite_mood)
        dx = 0.0
        dy = 0.0
        rot = 0.0
        if self._is_live_stage:
            dy = math.sin(self._phase) * 2.5
        elif self._mood in ("happy", "coffee"):
            dy = -abs(math.sin(self._phase)) * 5.0
            rot = math.sin(self._phase) * 4.2
        elif self._mood == "sad":
            dx = math.sin(self._phase * 2.2) * 2.2
            dy = 1.8
            rot = math.sin(self._phase * 2.2) * 2.0

        p.save()
        p.translate(cx + dx, cy + dy)
        if abs(rot) > 0.01:
            p.rotate(rot)
        p.drawPixmap(QRectF(-27.0, -27.0, 54.0, 54.0), pm, QRectF(0.0, 0.0, pm.width(), pm.height()))
        p.restore()

        if self._mood == "coffee":
            mx, my = cx + 19.0, cy + 18.0
            p.setPen(Qt.PenStyle.NoPen)
            p.setBrush(QColor("#FFFBEB"))
            p.drawRoundedRect(QRectF(mx - 8.0, my - 7.0, 15.0, 13.0), 4.0, 4.0)
            p.setBrush(QColor("#92400E"))
            p.drawEllipse(QPointF(mx - 0.5, my - 5.8), 6.0, 2.0)
            p.setPen(QPen(QColor("#D97706"), 1.6))
            p.setBrush(Qt.BrushStyle.NoBrush)
            p.drawRoundedRect(QRectF(mx - 8.0, my - 7.0, 15.0, 13.0), 4.0, 4.0)
            p.drawArc(QRectF(mx + 4.5, my - 4.5, 6.0, 7.0), -90 * 16, 180 * 16)
        p.end()


class _GlassNotificationCard(QFrame):
    """Floating notification card with custom shadow, mood ambient glow, and live timer bar."""

    def __init__(self, palette: Palette) -> None:
        super().__init__()
        self.palette = palette
        self._mood = "happy"
        self._is_live_stage = False
        self._progress = 1.0
        self._paused = False

    def set_visual_state(self, mood: str, is_live_stage: bool) -> None:
        self._mood = mood
        self._is_live_stage = is_live_stage
        self.update()

    def set_countdown(self, value: float, paused: bool = False) -> None:
        self._progress = max(0.0, min(1.0, float(value)))
        self._paused = paused
        self.update()

    def paintEvent(self, event) -> None:  # noqa: N802
        p = QPainter(self)
        p.setRenderHint(QPainter.RenderHint.Antialiasing)

        rect = QRectF(self.rect()).adjusted(8.0, 6.0, -8.0, -10.0)
        radius = 28.0

        # Soft layered ambient shadow
        for i, alpha in enumerate((18, 12, 7), start=1):
            sh = rect.adjusted(-i * 1.1, i * 1.6, i * 1.1, i * 2.4)
            p.setPen(Qt.PenStyle.NoPen)
            p.setBrush(QColor(0, 0, 0, alpha if self.palette.name == "light" else alpha + 18))
            p.drawRoundedRect(sh, radius + i, radius + i)

        # Card body fill clipped cleanly for pastel iridescence + countdown ribbon
        card_path = QPainterPath()
        card_path.addRoundedRect(rect, radius, radius)

        dark = self.palette.name == "dark"
        bg_col = QColor("#16181D") if dark else QColor("#FCFCFA")
        bg_col.setAlpha(252)
        p.setPen(Qt.PenStyle.NoPen)
        p.setBrush(bg_col)
        p.drawPath(card_path)

        p.save()
        p.setClipPath(card_path)

        if self._is_live_stage:
            accent_c1, accent_c2 = QColor("#1680FB"), QColor("#60A5FA")
        elif self._mood == "coffee":
            accent_c1, accent_c2 = QColor("#D97706"), QColor("#F59E0B")
        elif self._mood == "happy":
            accent_c1, accent_c2 = QColor("#65A30D"), QColor("#10B981")
        else:
            accent_c1, accent_c2 = QColor("#F59E0B"), QColor("#EF4444")

        # Soft pastel multi-corner radial wash matching editorial card
        washes = (
            (rect.left() + 42.0, rect.bottom() - 28.0, 210.0, QColor("#E9F2B0") if not dark else QColor("#365314"), 115 if not dark else 48),
            (rect.right() - 40.0, rect.top() + 36.0, 190.0, QColor("#D5F3E6") if not dark else QColor("#064E3B"), 95 if not dark else 40),
            (rect.right() - 50.0, rect.bottom() - 20.0, 175.0, QColor("#F5DFDA") if not dark else QColor("#4338CA"), 80 if not dark else 34),
        )
        for wx, wy, wr, wcol, walpha in washes:
            wg = QRadialGradient(wx, wy, wr)
            c1 = QColor(wcol)
            c1.setAlpha(walpha)
            c2 = QColor(wcol)
            c2.setAlpha(0)
            wg.setColorAt(0.0, c1)
            wg.setColorAt(1.0, c2)
            p.setBrush(wg)
            p.drawRect(rect)

        # Bottom countdown progress ribbon inset cleanly inside rounded base
        if self._progress > 0.005:
            bar_h = 2.6
            bar_y = rect.bottom() - bar_h - 1.0
            bar_x = rect.left() + 26.0
            bar_w = max(20.0, rect.width() - 52.0)
            track_col = QColor(255, 255, 255, 22) if dark else QColor(15, 23, 42, 16)
            p.setBrush(track_col)
            p.drawRoundedRect(QRectF(bar_x, bar_y, bar_w, bar_h), 1.3, 1.3)

            fill_w = bar_w * self._progress
            grad = QLinearGradient(bar_x, bar_y, bar_x + max(20.0, fill_w), bar_y)
            c_left = QColor("#94A3B8") if self._paused else accent_c1
            c_right = QColor("#CBD5E1") if self._paused else accent_c2
            grad.setColorAt(0.0, c_left)
            grad.setColorAt(1.0, c_right)
            p.setBrush(grad)
            p.drawRoundedRect(QRectF(bar_x, bar_y, fill_w, bar_h), 1.3, 1.3)

        p.restore()

        # Crisp border rim + soft glass highlight
        border_col = QColor(255, 255, 255, 26) if dark else QColor(15, 23, 42, 18)
        p.setBrush(Qt.BrushStyle.NoBrush)
        p.setPen(QPen(border_col, 1.0))
        p.drawPath(card_path)

        rim_col = QColor("#FFFFFF")
        rim_col.setAlpha(185 if not dark else 30)
        p.setPen(QPen(rim_col, 1.0))
        p.drawLine(
            QPointF(rect.left() + radius, rect.top() + 1.0),
            QPointF(rect.right() - radius, rect.top() + 1.0),
        )
        p.end()


class AvatarNotificationWidget(QWidget):
    """Floating bottom-right desktop notification widget showing animated cartoon avatar."""

    open_app_requested = Signal()

    def __init__(self, palette: Palette, host_window: Optional[QWidget] = None) -> None:
        super().__init__(
            None,
            Qt.WindowType.Window
            | Qt.WindowType.FramelessWindowHint
            | Qt.WindowType.WindowStaysOnTopHint
            | Qt.WindowType.NoDropShadowWindowHint,
        )
        self.setAttribute(Qt.WidgetAttribute.WA_TranslucentBackground, True)
        self.setAttribute(Qt.WidgetAttribute.WA_ShowWithoutActivating, True)
        self._host_window = host_window
        self._mac_popup_configured = False

        self.palette = palette
        self._action_cb: Optional[Callable[[], None]] = None
        self._secondary_cb: Optional[Callable[[], None]] = None
        self._persistent = False
        self._current_duration_ms = 4400
        self._slide_anim: Optional[QPropertyAnimation] = None
        self._fade_anim: Optional[QPropertyAnimation] = None

        self._countdown_anim = QVariantAnimation(self)
        self._countdown_anim.setEasingCurve(QEasingCurve.Type.Linear)
        self._countdown_anim.valueChanged.connect(self._on_countdown_tick)

        self.setFixedWidth(366)
        outer = QVBoxLayout(self)
        outer.setContentsMargins(0, 0, 0, 0)

        self.card = _GlassNotificationCard(palette)
        self.card.setFrameShape(QFrame.Shape.NoFrame)
        self.card.setAttribute(Qt.WidgetAttribute.WA_TranslucentBackground, True)
        c_lay = QVBoxLayout(self.card)
        c_lay.setContentsMargins(24, 20, 24, 24)
        c_lay.setSpacing(10)

        top_line = QHBoxLayout()
        top_line.setSpacing(8)
        self.mood_avatar = AnimatedMoodAvatar("fox", "happy", size=38)
        top_line.addWidget(self.mood_avatar, alignment=Qt.AlignmentFlag.AlignVCenter)

        self.mood_badge = QLabel("Happy • Organized")
        top_line.addWidget(self.mood_badge, alignment=Qt.AlignmentFlag.AlignVCenter)

        self.timer_state_lbl = QLabel("")
        top_line.addWidget(self.timer_state_lbl, alignment=Qt.AlignmentFlag.AlignVCenter)
        top_line.addStretch()

        self.close_btn = QPushButton("×")
        self.close_btn.setFixedSize(32, 32)
        self.close_btn.setCursor(Qt.CursorShape.PointingHandCursor)
        self.close_btn.setToolTip("Dismiss notification")
        self.close_btn.clicked.connect(self._on_auto_dismiss)
        top_line.addWidget(self.close_btn, alignment=Qt.AlignmentFlag.AlignVCenter)
        c_lay.addLayout(top_line)

        self.title_lbl = QLabel("All sorted!")
        self.title_lbl.setWordWrap(True)
        c_lay.addWidget(self.title_lbl)

        self.body_lbl = QLabel("")
        self.body_lbl.setWordWrap(True)
        c_lay.addWidget(self.body_lbl)

        c_lay.addSpacing(4)
        btn_line = QHBoxLayout()
        btn_line.setSpacing(8)
        self.action_btn = QPushButton("Undo")
        self.action_btn.setCursor(Qt.CursorShape.PointingHandCursor)
        self.action_btn.clicked.connect(self._on_action_clicked)
        self.action_btn.hide()
        btn_line.addWidget(self.action_btn, stretch=1)

        self.secondary_btn = QPushButton("Later")
        self.secondary_btn.setCursor(Qt.CursorShape.PointingHandCursor)
        self.secondary_btn.clicked.connect(self._on_secondary_clicked)
        self.secondary_btn.hide()
        btn_line.addWidget(self.secondary_btn)

        self.open_btn = QPushButton("Open DropSort  →")
        self.open_btn.setCursor(Qt.CursorShape.PointingHandCursor)
        self.open_btn.clicked.connect(self._on_open_clicked)
        btn_line.addWidget(self.open_btn, stretch=1)
        c_lay.addLayout(btn_line)

        outer.addWidget(self.card)

        self._dismiss_timer = QTimer(self)
        self._dismiss_timer.setSingleShot(True)
        self._dismiss_timer.setInterval(4400)
        self._dismiss_timer.timeout.connect(self._on_auto_dismiss)

        self.apply_palette(palette)

    def _on_countdown_tick(self, val) -> None:
        self.card.set_countdown(float(val), paused=False)

    def apply_palette(self, palette: Palette) -> None:
        self.palette = palette
        self.card.palette = palette
        self.card.update()
        if self._mac_popup_configured and get_os_name() == "macos":
            from dropsort.ui.macos_native import sync_macos_appearance

            sync_macos_appearance(int(self.winId()), dark_mode=(palette.name == "dark"))
        dark = palette.name == "dark"
        title_col = "#F9FAFB" if dark else "#111827"
        body_col = "#A1A1AA" if dark else "#6B7280"
        close_bg = "#252932" if dark else "#FFFFFF"
        close_hover = "#2E333F" if dark else "#F1F5F9"
        close_fg = "#E5E7EB" if dark else "#374151"
        close_border = "rgba(255, 255, 255, 0.12)" if dark else "rgba(15, 23, 42, 0.08)"
        pill_bg = "#252932" if dark else "#FFFFFF"
        pill_hover = "#2E333F" if dark else "#F8FAFC"
        pill_fg = "#FFFFFF" if dark else "#111827"
        pill_border = "rgba(255, 255, 255, 0.12)" if dark else "rgba(15, 23, 42, 0.08)"

        self.title_lbl.setStyleSheet(
            f"color: {title_col}; font-size: 16px; font-weight: 700; letter-spacing: -0.3px; background: transparent;"
        )
        self.body_lbl.setStyleSheet(
            f"color: {body_col}; font-size: 12.5px; background: transparent;"
        )
        self.timer_state_lbl.setStyleSheet(
            f"color: {palette.text_muted}; font-size: 10.5px; font-weight: 500; background: transparent;"
        )
        self.close_btn.setStyleSheet(
            f"QPushButton {{ background-color: {close_bg}; color: {close_fg}; border: 1px solid {close_border}; "
            "border-radius: 16px; font-size: 16px; font-weight: 500; padding-bottom: 1px; } "
            f"QPushButton:hover {{ background-color: {close_hover}; }}"
        )
        self.action_btn.setStyleSheet(
            f"QPushButton {{ background-color: {pill_bg}; color: {pill_fg}; border: 1px solid {pill_border}; "
            "border-radius: 20px; min-height: 40px; max-height: 40px; font-size: 13px; font-weight: 600; padding: 0px 16px; } "
            f"QPushButton:hover {{ background-color: {pill_hover}; border-color: {palette.accent}; }}"
        )
        self.secondary_btn.setStyleSheet(
            f"QPushButton {{ background-color: transparent; color: {body_col}; border: 1px solid {pill_border}; "
            "border-radius: 20px; min-height: 40px; max-height: 40px; font-size: 12.5px; font-weight: 600; padding: 0px 16px; } "
            f"QPushButton:hover {{ background-color: {pill_hover}; color: {pill_fg}; }}"
        )
        self.open_btn.setStyleSheet(
            f"QPushButton {{ background-color: {pill_bg}; color: {pill_fg}; border: 1px solid {pill_border}; "
            "border-radius: 20px; min-height: 40px; max-height: 40px; font-size: 13px; font-weight: 600; padding: 0px 18px; } "
            f"QPushButton:hover {{ background-color: {pill_hover}; }}"
        )

    def _target_geometry(self) -> QRect:
        screen = None
        active = QApplication.activeWindow()
        if active is not None and active.screen() is not None:
            screen = active.screen()
        if screen is None:
            screen = QApplication.screenAt(QCursor.pos())
        if screen is None and self._host_window is not None and self._host_window.isVisible():
            screen = self._host_window.screen()
        if screen is None:
            screen = QApplication.primaryScreen()
        avail = screen.availableGeometry() if screen is not None else QRect(0, 0, 1280, 800)
        self.adjustSize()
        w = self.width()
        h = max(124, self.sizeHint().height())
        x = avail.right() - w - 16
        y = avail.bottom() - h - 16
        return QRect(x, y, w, h)

    def show_notification(
        self,
        avatar_id: str,
        mood: str,
        title: str,
        message: str,
        action_label: str = "",
        action_cb: Optional[Callable[[], None]] = None,
        duration_ms: int = 4400,
        stage_badge: str = "",
        persistent: bool = False,
        secondary_label: str = "",
        secondary_cb: Optional[Callable[[], None]] = None,
    ) -> None:
        self._dismiss_timer.stop()
        self._countdown_anim.stop()
        if self._fade_anim:
            self._fade_anim.stop()
        if self._slide_anim:
            self._slide_anim.stop()

        self._persistent = bool(persistent)
        is_live = bool(stage_badge) and mood != "coffee"
        norm_mood = mood if mood in ("happy", "sad", "coffee") else "happy"
        self.mood_avatar.set_state(avatar_id, norm_mood, is_live_stage=is_live)
        self.card.set_visual_state(norm_mood, is_live_stage=is_live)

        if norm_mood == "coffee":
            self.mood_badge.setText(stage_badge or "Developer Coffee • Brewed!")
            self.mood_badge.setStyleSheet(
                "background-color: #FEF3C7; color: #92400E; "
                "border-radius: 11px; padding: 4px 11px; font-size: 11px; font-weight: 700;"
                if self.palette.name == "light"
                else "background-color: #3D2B14; color: #FBBF24; "
                "border-radius: 11px; padding: 4px 11px; font-size: 11px; font-weight: 700;"
            )
            self.timer_state_lbl.setText("")
        elif stage_badge:
            self.mood_badge.setText(stage_badge)
            self.mood_badge.setStyleSheet(
                "background-color: #E2FFB3; color: #1A3A00; "
                "border-radius: 11px; padding: 4px 11px; font-size: 11px; font-weight: 700;"
                if self.palette.name == "light" and stage_badge == "UPDATE"
                else f"background-color: {self.palette.bg_pill_active}; color: {self.palette.text_pill_active}; "
                "border-radius: 11px; padding: 4px 11px; font-size: 11px; font-weight: 700;"
            )
            self.timer_state_lbl.setText("Live")
        elif norm_mood == "happy":
            self.mood_badge.setText("Happy • Organized")
            self.mood_badge.setStyleSheet(
                "background-color: #E2FFB3; color: #1A3A00; "
                "border-radius: 11px; padding: 4px 11px; font-size: 11px; font-weight: 700;"
                if self.palette.name == "light"
                else f"background-color: {self.palette.success_bg}; color: {self.palette.success}; "
                "border-radius: 11px; padding: 4px 11px; font-size: 11px; font-weight: 700;"
            )
            self.timer_state_lbl.setText("")
        else:
            self.mood_badge.setText("Sad • Needs attention")
            self.mood_badge.setStyleSheet(
                f"background-color: {self.palette.warning_bg}; color: {self.palette.warning}; "
                "border-radius: 11px; padding: 4px 11px; font-size: 11px; font-weight: 700;"
            )
            self.timer_state_lbl.setText("")

        self.title_lbl.setText(title)
        self.body_lbl.setText(message)
        self._action_cb = action_cb
        self._secondary_cb = secondary_cb

        self.apply_palette(self.palette)
        if stage_badge == "UPDATE":
            self.action_btn.setStyleSheet(
                "QPushButton { "
                "background: qlineargradient(x1:0, y1:0, x2:0, y2:1, "
                "stop:0 #FEF08A, stop:0.45 #FACC15, stop:1 #EAB308); "
                "color: #3F2000; border: 1px solid #CA8A04; border-top-color: #FEF9C3; "
                "border-radius: 20px; min-height: 40px; max-height: 40px; "
                "font-size: 13px; font-weight: 700; padding: 0px 18px; } "
                "QPushButton:hover { "
                "background: qlineargradient(x1:0, y1:0, x2:0, y2:1, "
                "stop:0 #FEF9C3, stop:0.45 #FDE047, stop:1 #FACC15); }"
            )

        has_action = bool(action_cb and action_label)
        has_secondary = bool(secondary_cb and secondary_label)
        if has_action:
            self.action_btn.setText(action_label.replace("&", "&&"))
            self.action_btn.show()
        else:
            self.action_btn.hide()

        if has_secondary:
            self.secondary_btn.setText(secondary_label.replace("&", "&&"))
            self.secondary_btn.show()
            self.open_btn.hide()
        else:
            self.secondary_btn.hide()
            self.open_btn.setText("Open  →" if has_action else "Open DropSort  →")
            self.open_btn.show()

        was_visible = self.isVisible()
        target = self._target_geometry()
        self.setWindowOpacity(1.0)
        if was_visible:
            self.setGeometry(target)
            if get_os_name() == "macos":
                self._mac_popup_configured = configure_macos_floating_popup(int(self.winId()), order_front=True)
            else:
                self.raise_()
        else:
            start_x = target.x()
            start_y = target.y() + 20
            self.setGeometry(start_x, start_y, target.width(), target.height())
            if get_os_name() == "macos":
                # Configure FullScreenAuxiliary & level before mapping into WindowServer Space
                configure_macos_floating_popup(int(self.winId()), order_front=False)
            self.show()
            if get_os_name() == "macos":
                self._mac_popup_configured = configure_macos_floating_popup(int(self.winId()), order_front=True)
            else:
                self.raise_()

            slide = QPropertyAnimation(self, b"pos", self)
            slide.setDuration(260)
            slide.setStartValue(QPoint(start_x, start_y))
            slide.setEndValue(QPoint(target.x(), target.y()))
            curve = QEasingCurve(QEasingCurve.Type.OutBack)
            curve.setOvershoot(1.08)
            slide.setEasingCurve(curve)
            self._slide_anim = slide
            slide.start()

        self._current_duration_ms = 15000 if self._persistent else max(1200, duration_ms)
        self._dismiss_timer.setInterval(self._current_duration_ms)
        self._dismiss_timer.start()

        if self._persistent:
            self.card.set_countdown(1.0, paused=False)
        else:
            self._countdown_anim.setDuration(self._current_duration_ms)
            self._countdown_anim.setStartValue(1.0)
            self._countdown_anim.setEndValue(0.0)
            self._countdown_anim.start()

    def _on_auto_dismiss(self) -> None:
        cb = self._secondary_cb
        self._action_cb = None
        self._secondary_cb = None
        self.dismiss()
        if cb:
            cb()

    def dismiss(self) -> None:
        self._dismiss_timer.stop()
        self._countdown_anim.stop()
        if not self.isVisible():
            self.mood_avatar.stop()
            return
        if self._slide_anim:
            self._slide_anim.stop()
        cur_pos = self.pos()
        slide = QPropertyAnimation(self, b"pos", self)
        slide.setDuration(170)
        slide.setStartValue(cur_pos)
        slide.setEndValue(QPoint(cur_pos.x(), cur_pos.y() + 28))
        slide.setEasingCurve(QEasingCurve.Type.InCubic)
        slide.finished.connect(self._finish_dismiss)
        self._slide_anim = slide
        slide.start()

    def _finish_dismiss(self) -> None:
        self._countdown_anim.stop()
        self.mood_avatar.stop()
        self.hide()

    def enterEvent(self, event) -> None:  # noqa: N802
        self._dismiss_timer.stop()
        if self._countdown_anim.state() == QVariantAnimation.State.Running:
            self._countdown_anim.pause()
        self.card.set_countdown(self.card._progress, paused=True)
        if not self._persistent:
            self.timer_state_lbl.setText("Paused")
        super().enterEvent(event)

    def leaveEvent(self, event) -> None:  # noqa: N802
        if self.isVisible() and not self._persistent:
            remaining_ms = max(600, int(self.card._progress * self._current_duration_ms))
            self._dismiss_timer.start(remaining_ms)
            if self._countdown_anim.state() == QVariantAnimation.State.Paused:
                self._countdown_anim.resume()
            self.card.set_countdown(self.card._progress, paused=False)
            self.timer_state_lbl.setText("")
        super().leaveEvent(event)

    def _on_action_clicked(self) -> None:
        cb = self._action_cb
        self._action_cb = None
        self._secondary_cb = None
        self.dismiss()
        if cb:
            cb()

    def _on_secondary_clicked(self) -> None:
        cb = self._secondary_cb
        self._action_cb = None
        self._secondary_cb = None
        self.dismiss()
        if cb:
            cb()

    def _on_open_clicked(self) -> None:
        self.dismiss()
        self.open_app_requested.emit()

    def shutdown(self) -> None:
        self._dismiss_timer.stop()
        self._countdown_anim.stop()
        if self._fade_anim:
            self._fade_anim.stop()
        if self._slide_anim:
            self._slide_anim.stop()
        self.mood_avatar.stop()
        self.hide()
