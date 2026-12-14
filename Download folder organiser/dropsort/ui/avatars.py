"""Crisp vector cartoon avatars with normal, happy, and sad animated moods (2x DPI cached SVG)."""

from __future__ import annotations

from typing import Dict, List, Tuple

from PySide6.QtCore import QByteArray, QRectF, Qt
from PySide6.QtGui import QIcon, QPainter, QPixmap
from PySide6.QtSvg import QSvgRenderer

AVATAR_SPECS: List[Tuple[str, str, str]] = [
    ("fox", "Sunny Fox", "#FFE8D6"),
    ("panda", "Mint Panda", "#DCF7EA"),
    ("cat", "Sky Kitty", "#DFF0FF"),
    ("owl", "Cozy Owl", "#FFF2CC"),
    ("bunny", "Lilac Bunny", "#EFE5FF"),
    ("robot", "Cobalt Bot", "#E0F7FA"),
    ("bear", "Honey Bear", "#FFE3DC"),
    ("koala", "Berry Koala", "#FCE4EC"),
]

# Base head + ears + fur without eyes/mouth so every character adapts to normal/happy/sad cleanly
_AVATAR_BASES: Dict[str, str] = {
    "fox": """
        <circle cx="32" cy="32" r="30" fill="#FFE8D6"/>
        <path d="M13 28 L17 11 L27 21 Z" fill="#F97316"/>
        <path d="M51 28 L47 11 L37 21 Z" fill="#F97316"/>
        <path d="M16 25 L18.5 14.5 L24.5 21 Z" fill="#FED7AA"/>
        <path d="M48 25 L45.5 14.5 L39.5 21 Z" fill="#FED7AA"/>
        <ellipse cx="32" cy="36" rx="18" ry="16" fill="#F97316"/>
        <path d="M14 37 Q22 33 32 45 Q42 33 50 37 Q47 52 32 52 Q17 52 14 37 Z" fill="#FFF7ED"/>
        <ellipse cx="20.5" cy="37.5" rx="3" ry="1.6" fill="#FDA4AF" opacity="0.8"/>
        <ellipse cx="43.5" cy="37.5" rx="3" ry="1.6" fill="#FDA4AF" opacity="0.8"/>
        <ellipse cx="32" cy="40.5" rx="3.2" ry="2.3" fill="#1D1D1F"/>
    """,
    "panda": """
        <circle cx="32" cy="32" r="30" fill="#DCF7EA"/>
        <circle cx="17" cy="18" r="7" fill="#27272A"/>
        <circle cx="47" cy="18" r="7" fill="#27272A"/>
        <ellipse cx="32" cy="36" rx="18.5" ry="16.5" fill="#FFFFFF"/>
        <ellipse cx="24" cy="34" rx="5" ry="6" transform="rotate(-15 24 34)" fill="#27272A"/>
        <ellipse cx="40" cy="34" rx="5" ry="6" transform="rotate(15 40 34)" fill="#27272A"/>
        <ellipse cx="19" cy="40" rx="3.2" ry="1.8" fill="#FDA4AF" opacity="0.75"/>
        <ellipse cx="45" cy="40" rx="3.2" ry="1.8" fill="#FDA4AF" opacity="0.75"/>
        <ellipse cx="32" cy="39.5" rx="3.2" ry="2.2" fill="#27272A"/>
    """,
    "cat": """
        <circle cx="32" cy="32" r="30" fill="#DFF0FF"/>
        <path d="M14 29 L17 12 L27 21 Z" fill="#FBBF24"/>
        <path d="M50 29 L47 12 L37 21 Z" fill="#FBBF24"/>
        <path d="M17 25 L19 15.5 L24.5 21 Z" fill="#FBCFE8"/>
        <path d="M47 25 L45 15.5 L39.5 21 Z" fill="#FBCFE8"/>
        <ellipse cx="32" cy="36" rx="18" ry="16" fill="#FCD34D"/>
        <path d="M30 20 L32 25 L34 20 M25 22 L27 26 M39 22 L37 26" stroke="#D97706" stroke-width="2" stroke-linecap="round"/>
        <polygon points="32,41 29,37.5 35,37.5" fill="#FB7185"/>
        <path d="M12 37 L20 38.5 M12 41 L20 40.5 M52 37 L44 38.5 M52 41 L44 40.5" stroke="#B45309" stroke-width="1.4" stroke-linecap="round"/>
    """,
    "owl": """
        <circle cx="32" cy="32" r="30" fill="#FFF2CC"/>
        <path d="M15 24 Q20 14 32 19 Q44 14 49 24 L47 44 Q32 53 17 44 Z" fill="#8B5CF6"/>
        <ellipse cx="32" cy="41" rx="11" ry="9" fill="#DDD6FE"/>
        <circle cx="24" cy="31" r="7" fill="#FFFFFF" stroke="#4C1D95" stroke-width="2"/>
        <circle cx="40" cy="31" r="7" fill="#FFFFFF" stroke="#4C1D95" stroke-width="2"/>
        <line x1="31" y1="31" x2="33" y2="31" stroke="#4C1D95" stroke-width="2.2"/>
    """,
    "bunny": """
        <circle cx="32" cy="32" r="30" fill="#EFE5FF"/>
        <ellipse cx="23" cy="18" rx="5.5" ry="12" transform="rotate(-10 23 18)" fill="#FFFFFF"/>
        <ellipse cx="41" cy="18" rx="5.5" ry="12" transform="rotate(10 41 18)" fill="#FFFFFF"/>
        <ellipse cx="23" cy="19" rx="3" ry="8" transform="rotate(-10 23 19)" fill="#FBCFE8"/>
        <ellipse cx="41" cy="19" rx="3" ry="8" transform="rotate(10 41 19)" fill="#FBCFE8"/>
        <ellipse cx="32" cy="38" rx="17" ry="14.5" fill="#FFFFFF"/>
        <ellipse cx="20.5" cy="39" rx="3" ry="1.7" fill="#FDA4AF" opacity="0.8"/>
        <ellipse cx="43.5" cy="39" rx="3" ry="1.7" fill="#FDA4AF" opacity="0.8"/>
        <ellipse cx="32" cy="39" rx="2.6" ry="1.9" fill="#FB7185"/>
    """,
    "robot": """
        <circle cx="32" cy="32" r="30" fill="#E0F7FA"/>
        <line x1="32" y1="11" x2="32" y2="18" stroke="#0284C7" stroke-width="2.6" stroke-linecap="round"/>
        <circle cx="32" cy="10" r="3" fill="#1680FB"/>
        <rect x="13" y="29" width="5" height="11" rx="2.5" fill="#0284C7"/>
        <rect x="46" y="29" width="5" height="11" rx="2.5" fill="#0284C7"/>
        <rect x="16" y="18" width="32" height="30" rx="10" fill="#2563EB"/>
        <rect x="20" y="24" width="24" height="12" rx="6" fill="#0F172A"/>
    """,
    "bear": """
        <circle cx="32" cy="32" r="30" fill="#FFE3DC"/>
        <circle cx="17" cy="20" r="6.8" fill="#B45309"/>
        <circle cx="47" cy="20" r="6.8" fill="#B45309"/>
        <circle cx="17" cy="20" r="3.6" fill="#FDE68A"/>
        <circle cx="47" cy="20" r="3.6" fill="#FDE68A"/>
        <ellipse cx="32" cy="36" rx="18" ry="16" fill="#D97706"/>
        <ellipse cx="32" cy="41.5" rx="8.5" ry="6.5" fill="#FEF3C7"/>
        <ellipse cx="32" cy="39" rx="3.2" ry="2.2" fill="#451A03"/>
    """,
    "koala": """
        <circle cx="32" cy="32" r="30" fill="#FCE4EC"/>
        <circle cx="15" cy="27" r="8.5" fill="#64748B"/>
        <circle cx="49" cy="27" r="8.5" fill="#64748B"/>
        <circle cx="15" cy="27" r="4.8" fill="#FBCFE8"/>
        <circle cx="49" cy="27" r="4.8" fill="#FBCFE8"/>
        <ellipse cx="32" cy="36" rx="16.5" ry="15.5" fill="#94A3B8"/>
        <ellipse cx="32" cy="37.5" rx="4.2" ry="5.5" fill="#1E293B"/>
    """,
}

# Per-character eye & mouth geometry: (eye_x_left, eye_x_right, eye_y, mouth_y, line_color, pupil_color, is_light_eye)
_FACE_METRICS: Dict[str, Tuple[float, float, float, float, str, str, bool]] = {
    "fox": (24.0, 40.0, 33.0, 44.5, "#1D1D1F", "#1D1D1F", False),
    "panda": (24.5, 39.5, 33.5, 43.5, "#27272A", "#FFFFFF", True),
    "cat": (24.0, 40.0, 34.0, 43.5, "#78350F", "#1D1D1F", False),
    "owl": (24.0, 40.0, 31.0, 38.0, "#4C1D95", "#1D1D1F", False),
    "bunny": (25.0, 39.0, 35.0, 43.0, "#52525B", "#1D1D1F", False),
    "robot": (26.5, 37.5, 30.0, 41.0, "#93C5FD", "#38BDF8", True),
    "bear": (24.0, 40.0, 33.0, 43.0, "#451A03", "#1D1D1F", False),
    "koala": (24.5, 39.5, 33.0, 45.5, "#1E293B", "#1E293B", False),
}

_AVATAR_CACHE: Dict[Tuple[str, int, str], QPixmap] = {}


def get_avatar_ids() -> List[str]:
    return [aid for aid, _, _ in AVATAR_SPECS]


def get_avatar_label(avatar_id: str) -> str:
    for aid, label, _ in AVATAR_SPECS:
        if aid == avatar_id:
            return label
    return "Sunny Fox"


def _build_face_svg(avatar_id: str, mood: str) -> str:
    ex1, ex2, ey, my, line_col, eye_col, light_eye = _FACE_METRICS[avatar_id]

    if mood == "happy":
        arc_col = eye_col if light_eye else line_col
        eyes = (
            f'<path d="M{ex1 - 2.6} {ey + 0.8} Q{ex1} {ey - 2.8} {ex1 + 2.6} {ey + 0.8}" '
            f'stroke="{arc_col}" stroke-width="2.1" stroke-linecap="round" fill="none"/>'
            f'<path d="M{ex2 - 2.6} {ey + 0.8} Q{ex2} {ey - 2.8} {ex2 + 2.6} {ey + 0.8}" '
            f'stroke="{arc_col}" stroke-width="2.1" stroke-linecap="round" fill="none"/>'
        )
        if avatar_id == "owl":
            mouth = f'<polygon points="32,{my + 1.5} 28,{my - 3.5} 36,{my - 3.5}" fill="#F59E0B"/>'
        elif avatar_id == "robot":
            mouth = f'<path d="M25.5 {my - 0.5} Q32 {my + 5.5} 38.5 {my - 0.5}" stroke="#38BDF8" stroke-width="2.4" stroke-linecap="round" fill="none"/>'
        else:
            mouth = (
                f'<path d="M27.5 {my - 0.5} Q32 {my + 5.8} 36.5 {my - 0.5} Z" fill="#FB7185" '
                f'stroke="{line_col}" stroke-width="1.4" stroke-linejoin="round"/>'
            )
        fx = (
            '<circle cx="32" cy="32" r="30.5" stroke="#10B981" stroke-width="2" opacity="0.65" fill="none"/>'
            '<path d="M10 14 L11.4 10.5 L12.8 14 L16 15.4 L12.8 16.8 L11.4 20 L10 16.8 L6.8 15.4 Z" fill="#FBBF24"/>'
            '<path d="M51 9 L52 6.5 L53 9 L55.5 10 L53 11 L52 13.5 L51 11 L48.5 10 Z" fill="#FBBF24"/>'
        )
        return eyes + mouth + fx

    if mood == "sad":
        brow_col = eye_col if light_eye else line_col
        eyes = (
            f'<circle cx="{ex1}" cy="{ey}" r="2.6" fill="{eye_col}"/>'
            f'<circle cx="{ex2}" cy="{ey}" r="2.6" fill="{eye_col}"/>'
            f'<circle cx="{ex1 + 0.8}" cy="{ey - 0.8}" r="0.9" fill="#FFFFFF"/>'
            f'<circle cx="{ex2 + 0.8}" cy="{ey - 0.8}" r="0.9" fill="#FFFFFF"/>'
            f'<path d="M{ex1 - 3.2} {ey - 3.4} L{ex1 + 2.5} {ey - 5.2}" stroke="{brow_col}" stroke-width="1.7" stroke-linecap="round"/>'
            f'<path d="M{ex2 + 3.2} {ey - 3.4} L{ex2 - 2.5} {ey - 5.2}" stroke="{brow_col}" stroke-width="1.7" stroke-linecap="round"/>'
            f'<path d="M{ex1 - 1.5} {ey + 3.4} Q{ex1 - 3.8} {ey + 7.2} {ex1 - 1.5} {ey + 8.6} Q{ex1 + 0.8} {ey + 7.2} {ex1 - 1.5} {ey + 3.4} Z" fill="#38BDF8"/>'
        )
        if avatar_id == "owl":
            mouth = f'<polygon points="32,{my + 1.5} 28.5,{my - 2.5} 35.5,{my - 2.5}" fill="#D97706"/>'
        else:
            sad_stroke = "#93C5FD" if avatar_id == "robot" else line_col
            mouth = f'<path d="M28 {my + 2.8} Q32 {my - 1.4} 36 {my + 2.8}" stroke="{sad_stroke}" stroke-width="1.9" stroke-linecap="round" fill="none"/>'
        fx = '<circle cx="32" cy="32" r="30.5" stroke="#EF4444" stroke-width="2" opacity="0.55" fill="none"/>'
        return eyes + mouth + fx

    # "normal" mood
    eyes = (
        f'<circle cx="{ex1}" cy="{ey}" r="2.6" fill="{eye_col}"/>'
        f'<circle cx="{ex2}" cy="{ey}" r="2.6" fill="{eye_col}"/>'
    )
    if avatar_id == "panda":
        eyes += (
            f'<circle cx="{ex1}" cy="{ey}" r="1.2" fill="#18181B"/>'
            f'<circle cx="{ex2}" cy="{ey}" r="1.2" fill="#18181B"/>'
        )
    else:
        eyes += (
            f'<circle cx="{ex1 + 0.8}" cy="{ey - 0.9}" r="0.95" fill="#FFFFFF"/>'
            f'<circle cx="{ex2 + 0.8}" cy="{ey - 0.9}" r="0.95" fill="#FFFFFF"/>'
        )
    if avatar_id == "owl":
        mouth = f'<polygon points="32,{my + 1} 28.5,{my - 3.5} 35.5,{my - 3.5}" fill="#F59E0B"/>'
    else:
        mouth = f'<path d="M28 {my} Q32 {my + 3.2} 36 {my}" stroke="{line_col}" stroke-width="1.8" stroke-linecap="round" fill="none"/>'
    return eyes + mouth


def render_cartoon_avatar(avatar_id: str, size: int = 56, mood: str = "normal") -> QPixmap:
    """Render an illustrated cartoon avatar in 'normal', 'happy', or 'sad' mood at 2x DPI."""
    resolved = avatar_id if avatar_id in _AVATAR_BASES else "fox"
    norm_mood = mood if mood in ("normal", "happy", "sad") else "normal"
    key = (resolved, size, norm_mood)
    cached = _AVATAR_CACHE.get(key)
    if cached is not None:
        return cached

    body = _AVATAR_BASES[resolved] + _build_face_svg(resolved, norm_mood)
    svg = f'<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 64 64" fill="none">{body}</svg>'
    renderer = QSvgRenderer(QByteArray(svg.encode("utf-8")))
    scale = 2
    pm = QPixmap(size * scale, size * scale)
    pm.fill(Qt.GlobalColor.transparent)
    p = QPainter(pm)
    renderer.render(p, QRectF(0, 0, size * scale, size * scale))
    p.end()
    pm.setDevicePixelRatio(scale)
    _AVATAR_CACHE[key] = pm
    return pm


def render_cartoon_avatar_icon(avatar_id: str, size: int = 44, mood: str = "normal") -> QIcon:
    return QIcon(render_cartoon_avatar(avatar_id, size=size, mood=mood))
