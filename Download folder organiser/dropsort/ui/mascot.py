"""Sunny — DropSort's modern soft-form agent mascot.

Champagne ceramic character with a smooth 60fps motion system: layered breath,
listening waveform + soft rings, smoothed mic energy, and springy acknowledgements.
"""

from __future__ import annotations

import math
from pathlib import Path
from typing import Optional

from PySide6.QtCore import QEasingCurve, QPointF, QRectF, Qt, QTimer, QVariantAnimation
from PySide6.QtGui import (
    QColor,
    QLinearGradient,
    QPainter,
    QPainterPath,
    QPen,
    QPixmap,
    QRadialGradient,
)
from PySide6.QtWidgets import QWidget

MASCOT_NAME = "Sunny"
MASCOT_GREETING = "Sunny"
MASCOT_SUBTITLE = "Your DropSort folder agent"
MASCOT_TAGLINE = "Voice & command control for your watched folders."

SOFT_CARD = "#FFFFFF"
SOFT_TITLE = "#6B7280"
SOFT_TEXT = "#14151A"
SOFT_MUTED = "#737884"
SOFT_GLOW = "#EDE6DE"
SUNNY_BODY = "#E8D5C4"
SUNNY_BODY_DEEP = "#C9AE96"
SUNNY_CREST = "#FAF7F3"
SUNNY_TAB = "#D8C6B4"
SUNNY_BLUSH = "#D4A594"
ACCENT = "#16181D"
LISTEN = "#0A84FF"

# Sky magic while Sunny works: cyan, blue, violet, then a warm peach.
_SKY_MAGIC = (
    (64, 200, 255),
    (90, 140, 255),
    (168, 110, 255),
    (255, 146, 168),
    (255, 186, 112),
    (64, 200, 255),
)


def sky_magic_color(t: float) -> QColor:
    """One color from the working sky loop. ``t`` is the orb clock."""
    span = (float(t) / (2.0 * math.pi)) % 1.0
    scaled = span * (len(_SKY_MAGIC) - 1)
    index = min(len(_SKY_MAGIC) - 2, int(scaled))
    blend = scaled - index
    a = _SKY_MAGIC[index]
    b = _SKY_MAGIC[index + 1]
    return QColor(
        int(a[0] + (b[0] - a[0]) * blend),
        int(a[1] + (b[1] - a[1]) * blend),
        int(a[2] + (b[2] - a[2]) * blend),
    )

_ASSET = Path(__file__).resolve().parent / "assets" / "sunny_mascot.png"
_PIX_CACHE: dict[int, QPixmap] = {}


def sunny_asset_path() -> Path:
    return _ASSET


def load_sunny_pixmap(size: int = 88) -> QPixmap:
    key = int(size)
    cached = _PIX_CACHE.get(key)
    if cached is not None and not cached.isNull():
        return cached
    path = _ASSET
    if not path.exists():
        pm = QPixmap(size * 2, size * 2)
        pm.fill(Qt.GlobalColor.transparent)
        p = QPainter(pm)
        p.setRenderHint(QPainter.RenderHint.Antialiasing)
        draw_sunny_mascot(p, QRectF(0, 0, size * 2, size * 2), mood="idle", with_glow=True)
        p.end()
        pm.setDevicePixelRatio(2)
        _PIX_CACHE[key] = pm
        return pm
    src = QPixmap(str(path))
    if src.isNull():
        pm = QPixmap(size, size)
        pm.fill(Qt.GlobalColor.transparent)
        _PIX_CACHE[key] = pm
        return pm
    dpr = 2
    pm = src.scaled(
        size * dpr,
        size * dpr,
        Qt.AspectRatioMode.KeepAspectRatio,
        Qt.TransformationMode.SmoothTransformation,
    )
    pm.setDevicePixelRatio(dpr)
    _PIX_CACHE[key] = pm
    return pm


load_dew_pixmap = load_sunny_pixmap
dew_asset_path = sunny_asset_path


def _lerp(a: float, b: float, t: float) -> float:
    return a + (b - a) * t


def _smoothstep(t: float) -> float:
    t = max(0.0, min(1.0, t))
    return t * t * (3.0 - 2.0 * t)


def _body_colors(mood: str) -> tuple[QColor, QColor]:
    if mood == "listening":
        return QColor("#EDDCCE"), QColor("#B89578")
    if mood == "thinking":
        return QColor("#E4D8F0"), QColor("#9B8AB8")
    if mood == "sorting":
        return QColor("#EADFC8"), QColor("#B89A72")
    if mood == "paused":
        return QColor("#D9D3CD"), QColor("#A8A29E")
    if mood == "happy":
        return QColor("#EFDCCE"), QColor("#C4A28A")
    return QColor(SUNNY_BODY), QColor(SUNNY_BODY_DEEP)


def motion_for_state(
    *,
    t: float,
    mood: str,
    level: float,
    hearing: bool,
) -> tuple[float, float, float, float, float]:
    """Return (bounce, squash, pulse, arm_phase, sway) for a clock ``t`` in radians-ish seconds."""
    # Multi-harmonic idle = less mechanical than a single sine
    breath = math.sin(t) * 0.55 + math.sin(t * 0.47) * 0.30 + math.sin(t * 1.9) * 0.15
    lvl = max(0.0, min(1.0, level))
    if mood == "listening" or hearing:
        bounce = -0.04 - 0.07 * lvl * abs(math.sin(t * 2.1))
        squash = 0.032 * breath + 0.08 * lvl * math.sin(t * 3.4)
        pulse = 0.65 + 0.4 * math.sin(t * 1.7) + 0.55 * lvl
        arm = t * 2.8
        sway = 0.05 * math.sin(t * 1.3) + 0.08 * lvl * math.sin(t * 2.6)
    elif mood == "thinking":
        bounce = -0.025 - 0.04 * abs(math.sin(t * 2.6))
        squash = 0.045 * math.sin(t * 3.1)
        pulse = 0.7 + 0.5 * math.sin(t * 2.0)
        arm = t * 3.2
        sway = 0.06 * math.sin(t * 2.4)
    elif mood == "sorting":
        bounce = -0.04 * abs(math.sin(t * 2.4))
        squash = 0.05 * math.sin(t * 3.0)
        pulse = 0.6 + 0.5 * math.sin(t * 1.7)
        arm = t * 3.1
        sway = 0.06 * math.sin(t * 2.2)
    elif mood == "happy":
        bounce = -0.045 * abs(math.sin(t * 1.8))
        squash = 0.035 * math.sin(t * 2.2)
        pulse = 0.55 + 0.4 * math.sin(t)
        arm = t * 2.0
        sway = 0.03 * math.sin(t * 1.5)
    else:
        bounce = -0.022 * breath
        squash = 0.018 * breath
        pulse = 0.4 + 0.25 * breath
        arm = t * 0.85
        sway = 0.012 * math.sin(t * 0.7)
    return bounce, squash, pulse, arm, sway


def draw_sunny_mascot(
    p: QPainter,
    r: QRectF,
    *,
    mood: str = "idle",
    eye_open: float = 1.0,
    with_glow: bool = True,
    pulse: float = 0.0,
    listen_level: float = 0.0,
    bounce: float = 0.0,
    squash: float = 0.0,
    arm_phase: float = 0.0,
    sway: float = 0.0,
) -> None:
    """Paint Sunny with layered light, soft shadow, and listening feedback."""
    p.save()
    p.setRenderHint(QPainter.RenderHint.Antialiasing, True)
    p.setRenderHint(QPainter.RenderHint.SmoothPixmapTransform, True)
    p.setPen(Qt.PenStyle.NoPen)

    cx = r.center().x()
    cy = r.center().y()
    s = min(r.width(), r.height())
    level = max(0.0, min(1.0, float(listen_level)))
    body_top, body_bot = _body_colors(mood)
    listening = mood == "listening"
    working = mood in ("thinking", "sorting")
    attentive = listening or working or level > 0.03

    # Soft ground shadow (moves with bounce)
    bob = float(bounce) * s
    shadow = QRadialGradient(QPointF(cx, cy + s * 0.38 - bob * 0.35), s * 0.34)
    sh = QColor(0, 0, 0, int(28 + 18 * abs(squash) + 20 * level))
    shadow.setColorAt(0.0, sh)
    shadow.setColorAt(1.0, QColor(0, 0, 0, 0))
    p.setBrush(shadow)
    p.drawEllipse(QPointF(cx, cy + s * 0.40 - bob * 0.3), s * 0.30, s * 0.10)

    # Ambient halo — blue while listening, indigo while thinking, teal while sorting
    if with_glow:
        glow_r = s * (0.48 + 0.04 * abs(pulse) + 0.06 * level)
        rg = QRadialGradient(QPointF(cx, cy + s * 0.02), glow_r)
        if listening:
            glow = QColor("#CFE3FF")
        elif working:
            glow = sky_magic_color(pulse)
        else:
            glow = QColor(SOFT_GLOW)
        glow.setAlpha(int(70 + 40 * abs(pulse) + 55 * level + (70 if working else 0)))
        rg.setColorAt(0.0, glow)
        fade = QColor(glow)
        fade.setAlpha(0)
        rg.setColorAt(1.0, fade)
        p.setBrush(rg)
        p.drawEllipse(QPointF(cx, cy + s * 0.02), glow_r, glow_r * 0.92)

    # Soft expanding listen rings (smooth alpha falloff)
    if listening:
        for i in range(3):
            phase = (pulse * 0.35 + i * 0.33) % 1.0
            rr = s * (0.34 + phase * (0.30 + 0.10 * level))
            alpha = int((1.0 - _smoothstep(phase)) * (55 + 80 * level))
            c = QColor(LISTEN)
            c.setAlpha(max(0, alpha))
            pen = QPen(c, max(1.2, s * 0.018 * (1.0 - 0.4 * phase)))
            pen.setCapStyle(Qt.PenCapStyle.RoundCap)
            p.setBrush(Qt.BrushStyle.NoBrush)
            p.setPen(pen)
            p.drawEllipse(QPointF(cx, cy + s * 0.02), rr, rr * 0.94)
        p.setPen(Qt.PenStyle.NoPen)

        # Compact waveform under the body
        bars = 5
        base_y = cy + s * 0.42
        for i in range(bars):
            mid = (i - (bars - 1) / 2.0) / max(1.0, (bars - 1) / 2.0)
            h = s * (0.04 + 0.10 * level * abs(math.sin(pulse * 2.4 + i * 0.9)))
            w = s * 0.028
            x = cx + mid * s * 0.16 - w / 2
            bar_c = QColor(LISTEN)
            bar_c.setAlpha(int(120 + 100 * level))
            p.setBrush(bar_c)
            p.drawRoundedRect(QRectF(x, base_y - h, w, h), w / 2, w / 2)

    # Working “gear” ticks around the body while thinking / sorting
    if working and not listening:
        for i in range(6):
            ang = pulse * 2.4 + i * (math.pi / 3.0)
            rr = s * 0.30
            x1 = cx + math.cos(ang) * rr * 0.72
            y1 = cy + s * 0.02 + math.sin(ang) * rr * 0.72
            x2 = cx + math.cos(ang) * rr
            y2 = cy + s * 0.02 + math.sin(ang) * rr
            tick = sky_magic_color(pulse + i * 0.7)
            tick.setAlpha(int(120 + 90 * abs(math.sin(pulse + i))))
            pen = QPen(tick, max(1.4, s * 0.022))
            pen.setCapStyle(Qt.PenCapStyle.RoundCap)
            p.setPen(pen)
            p.drawLine(QPointF(x1, y1), QPointF(x2, y2))
        p.setPen(Qt.PenStyle.NoPen)

    # Body transform: squash + bounce + slight sway
    sq = max(-0.14, min(0.16, float(squash)))
    scale_y = 1.0 - sq
    scale_x = 1.0 + sq * 0.85
    feet_y = cy + s * 0.32
    p.translate(cx, feet_y)
    p.rotate(math.degrees(float(sway)) * 8.0)
    p.scale(scale_x, scale_y)
    p.translate(-cx, -feet_y + bob)

    bw, bh = s * 0.58, s * 0.70
    by = cy - bh / 2 + s * 0.05
    body = QPainterPath()
    body.addEllipse(QRectF(cx - bw * 0.38, by + bh * 0.00, bw * 0.76, bh * 0.56))
    body.addEllipse(QRectF(cx - bw * 0.47, by + bh * 0.28, bw * 0.94, bh * 0.62))

    grad = QLinearGradient(QPointF(cx, by), QPointF(cx, by + bh))
    grad.setColorAt(0.0, body_top.lighter(110))
    grad.setColorAt(0.42, body_top)
    grad.setColorAt(1.0, body_bot)
    p.setBrush(grad)
    p.drawPath(body)
    if working:
        # Soft sky wash so the mascot itself changes color while Sunny works.
        wash = sky_magic_color(pulse)
        wash.setAlpha(int(48 + 36 * abs(math.sin(pulse))))
        p.setBrush(wash)
        p.drawPath(body)

    # Rim light
    rim = QPainterPath(body)
    rim_grad = QLinearGradient(QPointF(cx - bw * 0.5, by), QPointF(cx + bw * 0.5, by + bh))
    rim_grad.setColorAt(0.0, QColor(255, 255, 255, 40))
    rim_grad.setColorAt(0.5, QColor(255, 255, 255, 0))
    rim_grad.setColorAt(1.0, QColor(255, 255, 255, 25))
    p.setBrush(rim_grad)
    p.drawPath(rim)

    # Specular
    spec = QRadialGradient(QPointF(cx - s * 0.11, by + s * 0.13), s * 0.26)
    spec.setColorAt(0.0, QColor(255, 255, 255, 120))
    spec.setColorAt(1.0, QColor(255, 255, 255, 0))
    p.setBrush(spec)
    p.drawEllipse(QPointF(cx - s * 0.09, by + s * 0.15), s * 0.16, s * 0.11)

    # Folder crest
    tab_lift = -s * 0.018 * math.sin(arm_phase * 1.2) * (0.45 + 0.55 * level)
    tab = QPainterPath()
    tw, th = s * 0.22, s * 0.11
    tx, ty = cx - tw * 0.14, by - th * 0.45 + tab_lift
    tab.moveTo(tx, ty + th * 0.55)
    tab.lineTo(tx, ty + th * 0.28)
    tab.quadTo(tx, ty, tx + th * 0.28, ty)
    tab.lineTo(tx + tw * 0.52, ty)
    tab.quadTo(tx + tw * 0.70, ty, tx + tw * 0.76, ty + th * 0.34)
    tab.lineTo(tx + tw * 0.94, ty + th * 0.85)
    tab.closeSubpath()
    tab_grad = QLinearGradient(QPointF(tx, ty), QPointF(tx, ty + th))
    tab_grad.setColorAt(0.0, QColor(SUNNY_CREST))
    tab_grad.setColorAt(1.0, QColor(SUNNY_TAB))
    p.setBrush(tab_grad)
    p.drawPath(tab)

    # Arms
    arm = QColor(body_top).darker(104)
    p.setBrush(arm)
    arm_amp = (0.35 + 0.55 * level) if attentive or mood == "happy" else 0.12
    if mood == "thinking":
        arm_amp = max(arm_amp, 0.55)
    elif mood == "sorting":
        arm_amp = max(arm_amp, 0.5)
    left_a = math.sin(arm_phase) * arm_amp
    right_a = math.sin(arm_phase + 0.95) * arm_amp
    for side, ang in ((-1, left_a), (1, right_a)):
        ax = cx + side * (bw * 0.47)
        ay = cy + s * 0.03
        p.save()
        p.translate(ax, ay)
        p.rotate(math.degrees(ang) * side)
        p.drawEllipse(QPointF(side * s * 0.02, 0), s * 0.088, s * 0.07)
        p.restore()

    # Blush
    blush = QColor(SUNNY_BLUSH)
    blush.setAlpha(int(85 + 45 * level) if mood != "paused" else 45)
    p.setBrush(blush)
    p.drawEllipse(QPointF(cx - s * 0.14, cy + s * 0.02), s * 0.05, s * 0.032)
    p.drawEllipse(QPointF(cx + s * 0.14, cy + s * 0.02), s * 0.05, s * 0.032)

    # Face — attentive when listening or working
    look = 0.012 * s * level if attentive else 0.0
    eye_y = cy - s * 0.028
    eye_dx = s * 0.09
    eo = max(0.08, min(1.0, float(eye_open)))
    widen = 1.0 + 0.18 * level if attentive else 1.0
    eye_h = s * 0.042 * eo * widen
    eye_w = s * 0.034 * widen
    p.setBrush(QColor("#1C1917"))
    p.drawEllipse(QPointF(cx - eye_dx + look, eye_y), eye_w, eye_h)
    p.drawEllipse(QPointF(cx + eye_dx + look, eye_y), eye_w, eye_h)
    if eo > 0.35:
        p.setBrush(QColor(255, 255, 255, 210))
        p.drawEllipse(QPointF(cx - eye_dx + look + eye_w * 0.32, eye_y - eye_h * 0.32), eye_w * 0.28, eye_h * 0.28)
        p.drawEllipse(QPointF(cx + eye_dx + look + eye_w * 0.32, eye_y - eye_h * 0.32), eye_w * 0.28, eye_h * 0.28)

    smile_w = s * (0.042 + 0.018 * level if attentive or mood == "happy" else 0.038)
    smile = QPainterPath()
    my = cy + s * 0.055
    smile.moveTo(cx - smile_w, my)
    smile.quadTo(cx, my + s * (0.036 + 0.015 * level), cx + smile_w, my)
    p.setBrush(Qt.BrushStyle.NoBrush)
    p.setPen(QPen(QColor("#1C1917"), max(1.15, s * 0.024)))
    p.drawPath(smile)
    p.restore()


draw_dew_mascot = draw_sunny_mascot


class AnimatedSunnyWidget(QWidget):
    """60fps Sunny with smoothed listening energy and springy blinks."""

    def __init__(self, size: int = 64, parent: Optional[QWidget] = None) -> None:
        super().__init__(parent)
        self.setFixedSize(size, size)
        self.setAttribute(Qt.WidgetAttribute.WA_OpaquePaintEvent, False)
        self._mood = "idle"
        self._hearing = False
        self._level_target = 0.0
        self._level = 0.0
        self._eye_open = 1.0
        self._t = 0.0
        self._with_glow = True

        self._clock = QTimer(self)
        self._clock.setInterval(16)  # ~60fps
        self._clock.timeout.connect(self._on_frame)

        self._blink = QVariantAnimation(self)
        self._blink.setDuration(220)
        self._blink.setEasingCurve(QEasingCurve.Type.InOutSine)
        self._blink.setKeyValueAt(0.0, 1.0)
        self._blink.setKeyValueAt(0.45, 0.06)
        self._blink.setKeyValueAt(1.0, 1.0)
        self._blink.valueChanged.connect(self._on_blink)

        self._blink_gap = 0.0  # seconds until next idle blink

    def _on_frame(self) -> None:
        # Smooth clock in seconds (not discrete animation keys)
        speed = 1.55 if (self._hearing or self._mood == "listening") else 0.85
        if self._mood == "thinking":
            speed = 1.5
        elif self._mood == "sorting":
            speed = 1.35
        self._t += 0.016 * speed * math.pi
        # Critically-damped-ish level follow
        self._level = _lerp(self._level, self._level_target, 0.22 if self._hearing else 0.12)
        if abs(self._level - self._level_target) < 0.002:
            self._level = self._level_target

        # Idle blink schedule
        if self._blink.state() != QVariantAnimation.State.Running and not self._hearing:
            self._blink_gap -= 0.016
            if self._blink_gap <= 0:
                self.trigger_blink()
                self._blink_gap = 3.8 + 2.4 * (0.5 + 0.5 * math.sin(self._t))
        self.update()

    def _on_blink(self, val) -> None:
        self._eye_open = float(val)
        self.update()

    def trigger_blink(self) -> None:
        if self._blink.state() != QVariantAnimation.State.Running:
            self._blink.start()

    def set_mood(self, mood: str) -> None:
        if mood != self._mood:
            self._mood = mood
            self.update()

    def set_hearing(self, hearing: bool, level: float = 0.0) -> None:
        was = self._hearing
        self._hearing = bool(hearing)
        self._level_target = max(0.0, min(1.0, float(level))) if self._hearing else 0.0
        if self._hearing:
            self._mood = "listening"
            if not was:
                self.trigger_blink()
        self.update()

    def set_with_glow(self, on: bool) -> None:
        self._with_glow = bool(on)
        self.update()

    def _ensure_running(self) -> None:
        if self.isVisible() and not self._clock.isActive():
            self._blink_gap = 2.5
            self._clock.start()

    def showEvent(self, event) -> None:  # noqa: N802
        super().showEvent(event)
        self._ensure_running()

    def hideEvent(self, event) -> None:  # noqa: N802
        self._clock.stop()
        self._blink.stop()
        super().hideEvent(event)

    def stop(self) -> None:
        self._clock.stop()
        self._blink.stop()

    def paintEvent(self, event) -> None:  # noqa: N802
        p = QPainter(self)
        p.setRenderHint(QPainter.RenderHint.Antialiasing)
        level = self._level
        bounce, squash, pulse, arm, sway = motion_for_state(
            t=self._t, mood=self._mood, level=level, hearing=self._hearing
        )
        draw_sunny_mascot(
            p,
            QRectF(0, 0, self.width(), self.height()),
            mood=self._mood,
            eye_open=self._eye_open,
            with_glow=self._with_glow,
            pulse=pulse,
            listen_level=level,
            bounce=bounce,
            squash=squash,
            arm_phase=arm,
            sway=sway,
        )
        p.end()


def soft_card_stylesheet(*, dark: bool, radius: int = 20) -> str:
    if dark:
        return (
            f"QFrame#FloatingAgentCard {{"
            f" background: qlineargradient(x1:0,y1:0,x2:0,y2:1,"
            f"  stop:0 #1C1F28, stop:1 #14161D);"
            f" border: 1px solid #2A2F3B;"
            f" border-radius: {radius}px;"
            f"}}"
        )
    return (
        f"QFrame#FloatingAgentCard {{"
        f" background: qlineargradient(x1:0,y1:0,x2:0.15,y2:1,"
        f"  stop:0 #FFFFFF, stop:0.55 #FAFBFD, stop:1 #F4F6FA);"
        f" border: 1px solid #E6E9F0;"
        f" border-radius: {radius}px;"
        f"}}"
    )


def soft_holo_button_qss(*, dark: bool = False) -> str:
    """Modern primary — ink fill with slightly softer pill radius."""
    if dark:
        return (
            "QPushButton#SoftHoloBtn {"
            " background-color: #4B7BFF; color: #FFFFFF; border: none;"
            " border-radius: 12px; font-size: 12.5px; font-weight: 600; padding: 0px 16px;"
            "}"
            "QPushButton#SoftHoloBtn:hover { background-color: #5B88FF; }"
            "QPushButton#SoftHoloBtn:pressed { background-color: #3A66E8; }"
        )
    return (
        "QPushButton#SoftHoloBtn {"
        " background-color: #111827; color: #FFFFFF; border: none;"
        " border-radius: 12px; font-size: 12.5px; font-weight: 600; padding: 0px 16px;"
        "}"
        "QPushButton#SoftHoloBtn:hover { background-color: #1F2937; }"
        "QPushButton#SoftHoloBtn:pressed { background-color: #0B1220; }"
    )
