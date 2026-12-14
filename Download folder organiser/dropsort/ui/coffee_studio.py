"""Minimal editorial developer studio diorama & coffee support dialog."""

from __future__ import annotations

import math
from typing import Callable, Optional

from PySide6.QtCore import (
    QEasingCurve,
    QPointF,
    QRectF,
    QSize,
    Qt,
    QUrl,
    QVariantAnimation,
    Signal,
)
from PySide6.QtGui import (
    QColor,
    QDesktopServices,
    QFont,
    QLinearGradient,
    QPainter,
    QPainterPath,
    QPen,
    QRadialGradient,
)
from PySide6.QtWidgets import (
    QDialog,
    QFrame,
    QHBoxLayout,
    QLabel,
    QPushButton,
    QVBoxLayout,
    QWidget,
)

from dropsort.ui.icons import render_svg_icon
from dropsort.ui.theme import Palette


class CoffeeRoomCanvas(QWidget):
    """Restrained architectural studio diorama where the developer brews gifted coffee."""

    stage_changed = Signal(str)

    def __init__(self, palette: Palette, parent: Optional[QWidget] = None) -> None:
        super().__init__(parent)
        self.palette = palette
        self.setFixedHeight(232)
        self.setMinimumWidth(460)

        self._idle_phase = 0.0
        self._trip_progress = -1.0
        self._last_stage = "idle"
        self._pending_cups = 1
        self._mug_on_desk = False

        self._idle_anim = QVariantAnimation(self)
        self._idle_anim.setStartValue(0.0)
        self._idle_anim.setEndValue(2.0 * math.pi)
        self._idle_anim.setDuration(2600)
        self._idle_anim.setLoopCount(-1)
        self._idle_anim.valueChanged.connect(self._on_idle_tick)

        self._trip_anim = QVariantAnimation(self)
        self._trip_anim.setStartValue(0.0)
        self._trip_anim.setEndValue(1.0)
        self._trip_anim.setDuration(4800)
        self._trip_anim.setEasingCurve(QEasingCurve.Type.Linear)
        self._trip_anim.valueChanged.connect(self._on_trip_tick)
        self._trip_anim.finished.connect(self._on_trip_finished)

    def showEvent(self, event) -> None:  # noqa: N802
        super().showEvent(event)
        if self._idle_anim.state() != QVariantAnimation.State.Running:
            self._idle_anim.start()

    def hideEvent(self, event) -> None:  # noqa: N802
        self._idle_anim.stop()
        super().hideEvent(event)

    def stop(self) -> None:
        self._idle_anim.stop()
        self._trip_anim.stop()

    def _on_idle_tick(self, val) -> None:
        self._idle_phase = float(val)
        self.update()

    def _on_trip_tick(self, val) -> None:
        self._trip_progress = float(val)
        stage = self.current_stage()
        if stage != self._last_stage:
            self._last_stage = stage
            self.stage_changed.emit(self.stage_caption())
        self.update()

    def _on_trip_finished(self) -> None:
        self._trip_progress = -1.0
        self._mug_on_desk = True
        self._last_stage = "idle"
        self.stage_changed.emit("Back at the workstation")
        self.update()

    def current_stage(self) -> str:
        t = self._trip_progress
        if t < 0:
            return "idle"
        if t < 0.14:
            return "getting_up"
        if t < 0.42:
            return "walking_to"
        if t < 0.70:
            return "brewing"
        if t < 0.88:
            return "walking_back"
        return "sipping"

    def stage_caption(self) -> str:
        stage = self.current_stage()
        captions = {
            "idle": "Working at desk",
            "getting_up": "Stepping away from the desk",
            "walking_to": "Walking to the espresso bar",
            "brewing": "Pulling a fresh shot",
            "walking_back": "Returning to the workstation",
            "sipping": f"Added +{self._pending_cups} to the desk",
        }
        return captions.get(stage, captions["idle"])

    def trigger_coffee_trip(self, cups: int = 1) -> None:
        self._pending_cups = max(1, cups)
        self._trip_anim.stop()
        self._trip_progress = 0.0
        self._last_stage = "getting_up"
        self.stage_changed.emit(self.stage_caption())
        if self._idle_anim.state() != QVariantAnimation.State.Running:
            self._idle_anim.start()
        self._trip_anim.start()
        self.update()

    def paintEvent(self, event) -> None:  # noqa: N802
        p = QPainter(self)
        p.setRenderHint(QPainter.RenderHint.Antialiasing)

        w = float(self.width())
        h = float(self.height())
        is_dark = self.palette.name == "dark"

        clip = QPainterPath()
        clip.addRoundedRect(QRectF(1.0, 1.0, w - 2.0, h - 2.0), 14.0, 14.0)
        p.setClipPath(clip)

        floor_y = h * 0.76

        # Calm studio wall & floor separation
        wall_bg = QColor("#181A20" if is_dark else "#F6F7F9")
        p.fillRect(QRectF(0, 0, w, floor_y), wall_bg)

        floor_grad = QLinearGradient(0, floor_y, 0, h)
        if is_dark:
            floor_grad.setColorAt(0.0, QColor("#1F222A"))
            floor_grad.setColorAt(1.0, QColor("#16181E"))
        else:
            floor_grad.setColorAt(0.0, QColor("#EAECEF"))
            floor_grad.setColorAt(1.0, QColor("#DFE3E8"))
        p.fillRect(QRectF(0, floor_y, w, h - floor_y), floor_grad)

        p.setPen(QPen(QColor("#2A2E38" if is_dark else "#D8DCE3"), 1.0))
        p.drawLine(QPointF(0, floor_y), QPointF(w, floor_y))

        # Subtle architectural framed print on studio wall
        frame_r = QRectF(w * 0.45, 34, 48, 34)
        p.setPen(QPen(QColor("#2D323D" if is_dark else "#D4D8E0"), 1.2))
        p.setBrush(QColor("#1F232C" if is_dark else "#FFFFFF"))
        p.drawRoundedRect(frame_r, 4.0, 4.0)
        p.setPen(Qt.PenStyle.NoPen)
        p.setBrush(QColor("#38BDF8" if is_dark else "#1680FB"))
        p.drawEllipse(QPointF(frame_r.left() + 16, frame_r.top() + 14), 5, 5)
        p.setBrush(QColor("#374151" if is_dark else "#E5E7EB"))
        p.drawRoundedRect(QRectF(frame_r.left() + 10, frame_r.bottom() - 11, 28, 3), 1.5, 1.5)

        desk_x = w * 0.21
        coffee_x = w * 0.78

        # Subtle warm radial wash only above the espresso bar
        wash = QRadialGradient(coffee_x, floor_y - 58, 84)
        w1 = QColor("#D97706")
        w1.setAlpha(28 if is_dark else 16)
        w2 = QColor("#D97706")
        w2.setAlpha(0)
        wash.setColorAt(0.0, w1)
        wash.setColorAt(1.0, w2)
        p.setBrush(wash)
        p.drawEllipse(QPointF(coffee_x, floor_y - 58), 84, 84)

        stage = self.current_stage()
        self._draw_workstation(p, desk_x, floor_y, is_dark)
        self._draw_coffee_counter(p, coffee_x, floor_y, is_dark, stage)
        self._draw_developer(p, desk_x, coffee_x, floor_y, is_dark, stage)

        p.setClipping(False)
        p.setPen(QPen(QColor(self.palette.border), 1.0))
        p.setBrush(Qt.BrushStyle.NoBrush)
        p.drawRoundedRect(QRectF(0.5, 0.5, w - 1.0, h - 1.0), 14.0, 14.0)
        p.end()

    def _draw_workstation(self, p: QPainter, desk_x: float, floor_y: float, is_dark: bool) -> None:
        p.setPen(Qt.PenStyle.NoPen)
        p.setBrush(QColor(0, 0, 0, 36 if is_dark else 16))
        p.drawEllipse(QPointF(desk_x, floor_y + 4), 56, 7)

        # Minimalist desk & matte legs
        p.setBrush(QColor("#323642" if is_dark else "#D1D5DB"))
        p.drawRoundedRect(QRectF(desk_x - 44, floor_y - 36, 4, 38), 1.5, 1.5)
        p.drawRoundedRect(QRectF(desk_x + 42, floor_y - 36, 4, 38), 1.5, 1.5)

        p.setBrush(QColor("#434957" if is_dark else "#FFFFFF"))
        p.setPen(QPen(QColor("#4F5666" if is_dark else "#CBD5E1"), 1.0))
        p.drawRoundedRect(QRectF(desk_x - 50, floor_y - 41, 102, 7), 3.0, 3.0)

        # Aluminum studio display
        p.setPen(Qt.PenStyle.NoPen)
        p.setBrush(QColor("#64748B" if is_dark else "#94A3B8"))
        p.drawRect(QRectF(desk_x - 14, floor_y - 49, 6, 8))
        p.drawRoundedRect(QRectF(desk_x - 21, floor_y - 42, 20, 2), 1.0, 1.0)

        mon = QRectF(desk_x - 36, floor_y - 84, 50, 35)
        p.setBrush(QColor("#0F1117"))
        p.setPen(QPen(QColor("#334155" if is_dark else "#1E293B"), 1.5))
        p.drawRoundedRect(mon, 4.5, 4.5)

        scr = mon.adjusted(3.5, 3.5, -3.5, -3.5)
        p.setPen(Qt.PenStyle.NoPen)
        p.setBrush(QColor("#181D27"))
        p.drawRoundedRect(scr, 2.0, 2.0)

        scroll_offset = (self._idle_phase / (2.0 * math.pi)) * 7.0
        for row_i in range(4):
            ly = scr.top() + 5 + ((row_i * 6.5 + scroll_offset) % 21)
            col = QColor("#60A5FA" if row_i % 2 == 0 else "#64748B")
            p.setBrush(col)
            p.drawRoundedRect(QRectF(scr.left() + 4, ly, 14 + (row_i * 7) % 18, 2.0), 1.0, 1.0)

        if self._mug_on_desk or self.current_stage() == "sipping":
            self._draw_ceramic_cup(p, desk_x + 32, floor_y - 41, scale=0.82)

        # Minimal task chair
        chair_shift = 0.0 if self.current_stage() == "idle" else -8.0
        cx = desk_x + 16 + chair_shift
        p.setPen(Qt.PenStyle.NoPen)
        p.setBrush(QColor("#475569" if is_dark else "#64748B"))
        p.drawRect(QRectF(cx - 1.5, floor_y - 17, 3, 18))
        p.drawRoundedRect(QRectF(cx - 11, floor_y, 22, 3), 1.5, 1.5)
        p.setBrush(QColor("#2A2F3D" if is_dark else "#334155"))
        p.drawRoundedRect(QRectF(cx - 12, floor_y - 22, 24, 6), 3.0, 3.0)
        p.drawRoundedRect(QRectF(cx + 7, floor_y - 48, 6, 28), 3.0, 3.0)

    def _draw_coffee_counter(
        self,
        p: QPainter,
        cx: float,
        floor_y: float,
        is_dark: bool,
        stage: str,
    ) -> None:
        p.setPen(Qt.PenStyle.NoPen)
        p.setBrush(QColor(0, 0, 0, 36 if is_dark else 16))
        p.drawEllipse(QPointF(cx, floor_y + 4), 52, 7)

        # Architectural espresso bar counter
        p.setBrush(QColor("#2B303B" if is_dark else "#E5E7EB"))
        p.drawRoundedRect(QRectF(cx - 46, floor_y - 36, 92, 38), 5.0, 5.0)
        p.setBrush(QColor("#434957" if is_dark else "#FFFFFF"))
        p.setPen(QPen(QColor("#4F5666" if is_dark else "#CBD5E1"), 1.0))
        p.drawRoundedRect(QRectF(cx - 50, floor_y - 42, 100, 7), 3.0, 3.0)

        # Espresso machine (matte charcoal & brushed silver)
        vib = math.sin(self._idle_phase * 8.0) * 0.8 if stage == "brewing" else 0.0
        mx = cx + 8 + vib
        my = floor_y - 42

        p.setPen(Qt.PenStyle.NoPen)
        p.setBrush(QColor("#3B4252" if is_dark else "#334155"))
        p.drawRoundedRect(QRectF(mx - 18, my - 38, 36, 38), 5.0, 5.0)
        p.setBrush(QColor("#94A3B8" if not is_dark else "#64748B"))
        p.drawRoundedRect(QRectF(mx - 18, my - 38, 36, 8), 4.0, 4.0)
        p.setBrush(QColor("#111318"))
        p.drawRoundedRect(QRectF(mx - 11, my - 22, 22, 20), 2.5, 2.5)

        led_col = QColor("#10B981") if stage == "brewing" else QColor("#D97706")
        p.setBrush(led_col)
        p.drawEllipse(QPointF(mx + 12, my - 34), 2.0, 2.0)

        if stage == "brewing":
            p.setBrush(QColor("#B45309"))
            p.drawRect(QRectF(mx - 1.0, my - 21, 2.2, 12))
            self._draw_ceramic_cup(p, mx + 0.5, my - 2, scale=0.82)
        elif stage in ("idle", "getting_up", "walking_to"):
            p.setBrush(QColor("#F8FAFC" if not is_dark else "#CBD5E1"))
            p.drawRoundedRect(QRectF(mx - 10, my - 46, 9, 8), 2.0, 2.0)

    def _draw_ceramic_cup(self, p: QPainter, x: float, y: float, scale: float = 1.0) -> None:
        p.save()
        p.translate(x, y)
        p.scale(scale, scale)
        p.setPen(QPen(QColor("#CBD5E1" if self.palette.name == "light" else "#64748B"), 1.1))
        p.setBrush(QColor("#FFFFFF"))
        p.drawRoundedRect(QRectF(-6.5, -9.5, 13, 10), 2.8, 2.8)
        p.setPen(Qt.PenStyle.NoPen)
        p.setBrush(QColor("#92400E"))
        p.drawEllipse(QPointF(0, -8.5), 4.8, 1.5)
        p.setPen(QPen(QColor("#94A3B8"), 1.2))
        p.setBrush(Qt.BrushStyle.NoBrush)
        p.drawArc(QRectF(3.5, -7.5, 5, 6), -90 * 16, 180 * 16)
        # Subtle translucent steam wisps
        for i in range(2):
            prog = ((self._idle_phase / (2.0 * math.pi)) + i * 0.5) % 1.0
            sx = -1.8 + i * 3.6 + math.sin(prog * 2.0 * math.pi) * 1.6
            sy = -12.5 - prog * 11.0
            sc = QColor("#94A3B8")
            sc.setAlpha(int(150 * math.sin(prog * math.pi)))
            p.setPen(Qt.PenStyle.NoPen)
            p.setBrush(sc)
            p.drawEllipse(QPointF(sx, sy), 1.6, 1.6)
        p.restore()

    def _draw_developer(
        self,
        p: QPainter,
        desk_x: float,
        coffee_x: float,
        floor_y: float,
        is_dark: bool,
        stage: str,
    ) -> None:
        t = self._trip_progress
        sit_x = desk_x + 15.0
        stand_x = desk_x + 34.0
        counter_stand_x = coffee_x - 34.0

        facing = -1.0
        walk_cycle = 0.0
        carrying_mug = False
        sitting = False

        if stage == "idle":
            cx = sit_x
            sitting = True
            facing = -1.0
        elif stage == "getting_up":
            local = t / 0.14
            cx = sit_x + (stand_x - sit_x) * local
            facing = 1.0 if local > 0.45 else -1.0
        elif stage == "walking_to":
            local = (t - 0.14) / 0.28
            cx = stand_x + (counter_stand_x - stand_x) * local
            facing = 1.0
            walk_cycle = local * 4.0 * 2.0 * math.pi
        elif stage == "brewing":
            cx = counter_stand_x
            facing = 1.0
        elif stage == "walking_back":
            local = (t - 0.70) / 0.18
            cx = counter_stand_x + (sit_x - counter_stand_x) * local
            facing = -1.0
            walk_cycle = local * 3.0 * 2.0 * math.pi
            carrying_mug = True
        else:
            cx = sit_x
            sitting = True
            facing = -1.0
            carrying_mug = True

        bob = -abs(math.sin(walk_cycle)) * 2.6 if walk_cycle else (math.sin(self._idle_phase * 2.0) * 0.9 if sitting else 0.0)
        foot_y = floor_y + 2.0
        hip_y = (floor_y - 19.0) if sitting else (floor_y - 24.0 + bob)

        p.setPen(Qt.PenStyle.NoPen)
        p.setBrush(QColor(0, 0, 0, 38 if is_dark else 20))
        p.drawEllipse(QPointF(cx, foot_y + 1), 13, 4)

        # Clean trouser legs
        leg_pen = QPen(QColor("#334155" if not is_dark else "#475569"), 5.5, Qt.PenStyle.SolidLine, Qt.PenCapStyle.RoundCap)
        p.setPen(leg_pen)
        if sitting:
            p.drawLine(QPointF(cx - 3, hip_y), QPointF(cx - 12, hip_y + 2))
            p.drawLine(QPointF(cx - 12, hip_y + 2), QPointF(cx - 12, foot_y - 1))
            p.drawLine(QPointF(cx + 3, hip_y), QPointF(cx - 7, hip_y + 2))
            p.drawLine(QPointF(cx - 7, hip_y + 2), QPointF(cx - 7, foot_y - 1))
        else:
            stride = math.sin(walk_cycle) * 6.5
            p.drawLine(QPointF(cx - 2.5, hip_y), QPointF(cx - 2.5 + stride, foot_y))
            p.drawLine(QPointF(cx + 2.5, hip_y), QPointF(cx + 2.5 - stride, foot_y))

        # Torso sweater
        torso_rect = QRectF(cx - 10.0, hip_y - 22, 20, 23)
        sweater = QLinearGradient(torso_rect.topLeft(), torso_rect.bottomRight())
        sweater.setColorAt(0.0, QColor("#2563EB"))
        sweater.setColorAt(1.0, QColor("#1D4ED8"))
        p.setPen(Qt.PenStyle.NoPen)
        p.setBrush(sweater)
        p.drawRoundedRect(torso_rect, 7.0, 7.0)

        # Head + hair + subtle rim shade
        head_cy = hip_y - 33.0
        head_grad = QRadialGradient(cx - 3 * facing, head_cy - 3, 14)
        head_grad.setColorAt(0.0, QColor("#FCE3CA"))
        head_grad.setColorAt(1.0, QColor("#E7B48A"))
        p.setBrush(head_grad)
        p.drawEllipse(QPointF(cx, head_cy), 11.0, 11.0)

        p.setBrush(QColor("#1E293B" if not is_dark else "#0F172A"))
        p.drawChord(QRectF(cx - 11.5, head_cy - 12.5, 23, 14), 10 * 16, 160 * 16)

        eye_x = cx + 4.2 * facing
        p.setBrush(QColor("#0F172A"))
        p.drawEllipse(QPointF(eye_x, head_cy), 1.5, 1.7)

        # Arm
        arm_pen = QPen(QColor("#60A5FA"), 4.6, Qt.PenStyle.SolidLine, Qt.PenCapStyle.RoundCap)
        p.setPen(arm_pen)
        sh_x = cx + 2.5 * facing
        sh_y = hip_y - 16.5
        if stage == "idle":
            tap = math.sin(self._idle_phase * 6.0) * 1.6
            p.drawLine(QPointF(sh_x, sh_y), QPointF(desk_x + 2, hip_y - 13 + tap))
        elif carrying_mug:
            hand_x = cx + 13.0 * facing
            hand_y = hip_y - 12.0
            p.drawLine(QPointF(sh_x, sh_y), QPointF(hand_x, hand_y))
            if stage == "walking_back":
                self._draw_ceramic_cup(p, hand_x + 3.5 * facing, hand_y - 1.5, scale=0.75)
        elif stage == "brewing":
            p.drawLine(QPointF(sh_x, sh_y), QPointF(cx + 13.5, hip_y - 15.0))
        else:
            arm_swing = math.cos(walk_cycle) * 5.8
            p.drawLine(QPointF(sh_x, sh_y), QPointF(cx + arm_swing, hip_y - 4.0))

        # Quiet minimal +N cue only on arrival back at desk
        if stage == "sipping":
            f = QFont(self.font())
            f.setPixelSize(11)
            f.setWeight(QFont.Weight.DemiBold)
            p.setFont(f)
            badge = f"+{self._pending_cups}"
            p.setPen(Qt.PenStyle.NoPen)
            p.setBrush(QColor("#D97706"))
            pill_r = QRectF(cx - 16, head_cy - 32, 32, 18)
            p.drawRoundedRect(pill_r, 9.0, 9.0)
            p.setPen(QColor("#FFFFFF"))
            p.drawText(pill_r, Qt.AlignmentFlag.AlignCenter, badge)


class CoffeeSupportDialog(QDialog):
    """Restrained, clean developer support dialog with animated studio room."""

    def __init__(
        self,
        palette: Palette,
        coffee_count: int,
        coffee_url: str,
        on_donate: Callable[[int], int],
        parent: Optional[QWidget] = None,
    ) -> None:
        super().__init__(parent)
        self.palette = palette
        self.coffee_url = coffee_url
        self._on_donate = on_donate
        self._selected_cups = 1

        self.setWindowTitle("Support DropSort")
        self.setFixedWidth(536)
        self.setModal(True)

        root = QVBoxLayout(self)
        root.setContentsMargins(20, 18, 20, 18)
        root.setSpacing(12)

        hdr = QHBoxLayout()
        hdr.setSpacing(10)
        title_col = QVBoxLayout()
        title_col.setSpacing(2)
        title_lbl = QLabel("Support DropSort")
        title_lbl.setStyleSheet(f"color: {palette.text_primary}; font-size: 16.5px; font-weight: 700;")
        sub_lbl = QLabel("Independent open-source software — gift a coffee to trigger the studio break.")
        sub_lbl.setStyleSheet(f"color: {palette.text_muted}; font-size: 12px;")
        title_col.addWidget(title_lbl)
        title_col.addWidget(sub_lbl)
        hdr.addLayout(title_col, stretch=1)

        self.count_pill = QLabel("")
        hdr.addWidget(self.count_pill)
        root.addLayout(hdr)

        self.room_canvas = CoffeeRoomCanvas(palette, self)
        self.room_canvas.stage_changed.connect(self._on_stage_changed)
        root.addWidget(self.room_canvas)

        self.stage_lbl = QLabel(self.room_canvas.stage_caption())
        self.stage_lbl.setStyleSheet(f"color: {palette.text_muted}; font-size: 12px; font-weight: 500;")
        self.stage_lbl.setAlignment(Qt.AlignmentFlag.AlignCenter)
        root.addWidget(self.stage_lbl)

        # Clean segmented tier buttons
        tiers_row = QHBoxLayout()
        tiers_row.setSpacing(6)
        self._tier_btns: dict[int, QPushButton] = {}
        for cups, label in ((1, "1 cup"), (2, "2 cups"), (5, "5 cups")):
            b = QPushButton(label)
            b.setObjectName("CategoryChip")
            b.setCursor(Qt.CursorShape.PointingHandCursor)
            b.clicked.connect(lambda _c=False, n=cups: self._select_tier(n))
            tiers_row.addWidget(b)
            self._tier_btns[cups] = b
        tiers_row.addStretch()

        if self.coffee_url.strip():
            ext_btn = QPushButton("Open sponsor page")
            ext_btn.setObjectName("TextBtn")
            ext_btn.setCursor(Qt.CursorShape.PointingHandCursor)
            ext_btn.clicked.connect(lambda: QDesktopServices.openUrl(QUrl(self.coffee_url.strip())))
            tiers_row.addWidget(ext_btn)
        root.addLayout(tiers_row)

        div = QFrame()
        div.setFrameShape(QFrame.Shape.HLine)
        div.setStyleSheet(f"background-color: {palette.border_subtle}; border: none; max-height: 1px;")
        root.addWidget(div)

        btn_row = QHBoxLayout()
        btn_row.setSpacing(8)
        close_btn = QPushButton("Close")
        close_btn.setObjectName("OutlinedBtn")
        close_btn.setCursor(Qt.CursorShape.PointingHandCursor)
        close_btn.clicked.connect(self.accept)
        btn_row.addWidget(close_btn)
        btn_row.addStretch()

        self.brew_btn = QPushButton("Send 1 cup")
        self.brew_btn.setObjectName("PrimaryBtn")
        self.brew_btn.setIcon(render_svg_icon("coffee", color=palette.accent_text_on, size=15))
        self.brew_btn.setIconSize(QSize(15, 15))
        self.brew_btn.setCursor(Qt.CursorShape.PointingHandCursor)
        self.brew_btn.clicked.connect(self._on_brew_clicked)
        btn_row.addWidget(self.brew_btn)
        root.addLayout(btn_row)

        self._update_count_pill(coffee_count)
        self._select_tier(1)

    def _on_stage_changed(self, caption: str) -> None:
        self.stage_lbl.setText(caption)

    def _select_tier(self, cups: int) -> None:
        self._selected_cups = cups
        noun = "cup" if cups == 1 else "cups"
        self.brew_btn.setText(f"Send {cups} {noun}")
        for n, btn in self._tier_btns.items():
            btn.setProperty("active", "true" if n == cups else "false")
            btn.style().unpolish(btn)
            btn.style().polish(btn)

    def _update_count_pill(self, count: int) -> None:
        noun = "coffee" if count == 1 else "coffees"
        self.count_pill.setText(f"{count} {noun} today")
        self.count_pill.setStyleSheet(
            f"background-color: {self.palette.bg_surface_alt}; color: {self.palette.text_secondary}; "
            f"border: 1px solid {self.palette.border}; border-radius: 12px; padding: 4px 11px; "
            "font-size: 11.5px; font-weight: 600;"
        )

    def _on_brew_clicked(self) -> None:
        new_total = self._on_donate(self._selected_cups)
        self._update_count_pill(new_total)
        self.room_canvas.trigger_coffee_trip(self._selected_cups)

    def closeEvent(self, event) -> None:  # noqa: N802
        self.room_canvas.stop()
        super().closeEvent(event)
