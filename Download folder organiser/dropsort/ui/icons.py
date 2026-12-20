"""Material-style vector SVG icon helpers for DropSort."""

from __future__ import annotations

from PySide6.QtCore import QByteArray, QRectF, Qt
from PySide6.QtGui import QIcon, QPainter, QPixmap
from PySide6.QtSvg import QSvgRenderer

_SVG_PATHS = {
    "logo": """
        <rect x="2.5" y="2.5" width="19" height="19" rx="5.5" fill="{accent}" fill-opacity="0.14"/>
        <path d="M12 6.8v7.4m0 0l-3.1-3.1M12 14.2l3.1-3.1M7.2 17h9.6" stroke="{color}" stroke-width="1.9" stroke-linecap="round" stroke-linejoin="round"/>
    """,
    "tray": """
        <path d="M12 4.5v10m0 0l-3.8-3.8M12 14.5l3.8-3.8M5.5 18.5h13" stroke="{color}" stroke-width="2.1" stroke-linecap="round" stroke-linejoin="round"/>
    """,
    "organize": """
        <path d="M4 7h16M7 12h10M10 17h4" stroke="{color}" stroke-width="1.9" stroke-linecap="round"/>
    """,
    "search": """
        <circle cx="11" cy="11" r="6.5" stroke="{color}" stroke-width="1.8"/>
        <path d="M16 16l4 4" stroke="{color}" stroke-width="1.8" stroke-linecap="round"/>
    """,
    "latest": """
        <circle cx="12" cy="12" r="8.2" stroke="{color}" stroke-width="1.8"/>
        <path d="M12 7.8v4.5l3 1.8" stroke="{color}" stroke-width="1.8" stroke-linecap="round" stroke-linejoin="round"/>
    """,
    "history": """
        <path d="M3.8 12a8.2 8.2 0 102.2-5.6L3.8 8.6" stroke="{color}" stroke-width="1.8" stroke-linecap="round" stroke-linejoin="round"/>
        <path d="M3.8 4.6v4h4M12 8v4.2l2.8 1.6" stroke="{color}" stroke-width="1.8" stroke-linecap="round" stroke-linejoin="round"/>
    """,
    "preview": """
        <path d="M3 12s3.5-5.8 9-5.8S21 12 21 12s-3.5 5.8-9 5.8S3 12 3 12z" stroke="{color}" stroke-width="1.8" stroke-linejoin="round"/>
        <circle cx="12" cy="12" r="2.5" stroke="{color}" stroke-width="1.8"/>
    """,
    "rules": """
        <path d="M4.5 6.5h15M4.5 12h9M4.5 17.5h12" stroke="{color}" stroke-width="1.8" stroke-linecap="round"/>
        <circle cx="17.5" cy="12" r="2" stroke="{color}" stroke-width="1.8"/>
    """,
    "settings": """
        <circle cx="12" cy="12" r="2.8" stroke="{color}" stroke-width="1.8"/>
        <path d="M12 3.2v2m0 13.6v2M5.8 5.8l1.4 1.4m9.6 9.6l1.4 1.4M3.2 12h2m13.6 0h2M5.8 18.2l1.4-1.4m9.6-9.6l1.4-1.4" stroke="{color}" stroke-width="1.8" stroke-linecap="round"/>
    """,
    "Screenshots": """
        <path d="M4.5 8.5V6.5a2 2 0 012-2h2m7 0h2a2 2 0 012 2v2m0 7v2a2 2 0 01-2 2h-2m-7 0h-2a2 2 0 01-2-2v-2" stroke="{color}" stroke-width="1.8" stroke-linecap="round"/>
        <rect x="8.2" y="8.2" width="7.6" height="7.6" rx="1.4" stroke="{color}" stroke-width="1.7"/>
    """,
    "Images": """
        <rect x="4" y="4.5" width="16" height="15" rx="2.5" stroke="{color}" stroke-width="1.8"/>
        <circle cx="8.8" cy="9.2" r="1.3" fill="{color}"/>
        <path d="M4.8 16.8l4.2-4.2 3.2 3.2 2.8-2.8 4.2 3.8" stroke="{color}" stroke-width="1.7" stroke-linecap="round" stroke-linejoin="round"/>
    """,
    "PDFs": """
        <path d="M6.5 3.5h7.2l4.3 4.3v12.2a1.5 1.5 0 01-1.5 1.5h-10A1.5 1.5 0 015 20V5a1.5 1.5 0 011.5-1.5z" stroke="{color}" stroke-width="1.8" stroke-linejoin="round"/>
        <path d="M13.5 3.5V8H18M8.5 12.8h7M8.5 16.2h4.5" stroke="{color}" stroke-width="1.7" stroke-linecap="round"/>
    """,
    "Music": """
        <path d="M9.5 17.2V6.8l9-1.8v10.2" stroke="{color}" stroke-width="1.8" stroke-linecap="round" stroke-linejoin="round"/>
        <circle cx="7.3" cy="17.2" r="2.2" stroke="{color}" stroke-width="1.8"/>
        <circle cx="16.3" cy="15.2" r="2.2" stroke="{color}" stroke-width="1.8"/>
    """,
    "Videos": """
        <rect x="3.5" y="5.8" width="13" height="12.4" rx="2.2" stroke="{color}" stroke-width="1.8"/>
        <path d="M16.5 10l4-2.2v8.4l-4-2.2" stroke="{color}" stroke-width="1.8" stroke-linejoin="round"/>
    """,
    "Tools & Installers": """
        <path d="M12 3.8l8 4.4v7.6l-8 4.4-8-4.4V8.2l8-4.4z" stroke="{color}" stroke-width="1.8" stroke-linejoin="round"/>
        <path d="M4.2 8.4L12 12.8l7.8-4.4M12 12.8v7.4" stroke="{color}" stroke-width="1.7" stroke-linejoin="round"/>
    """,
    "Documents": """
        <path d="M6.5 3.5h7.2l4.3 4.3V20a1.5 1.5 0 01-1.5 1.5h-10A1.5 1.5 0 015 20V5a1.5 1.5 0 011.5-1.5z" stroke="{color}" stroke-width="1.8"/>
        <path d="M8.5 11.5h7M8.5 14.8h7M8.5 18h4.5" stroke="{color}" stroke-width="1.7" stroke-linecap="round"/>
    """,
    "Code & Data": """
        <path d="M8.5 8.2L4.8 12l3.7 3.8M15.5 8.2L19.2 12l-3.7 3.8M13.2 6.8l-2.4 10.4" stroke="{color}" stroke-width="1.8" stroke-linecap="round" stroke-linejoin="round"/>
    """,
    "default": """
        <path d="M6.5 3.5h7.2l4.3 4.3V20a1.5 1.5 0 01-1.5 1.5h-10A1.5 1.5 0 015 20V5a1.5 1.5 0 011.5-1.5z" stroke="{color}" stroke-width="1.8"/>
    """,
    "folder": """
        <path d="M3.8 6.8a2 2 0 012-2h4l1.8 1.9h6.6a2 2 0 012 2v8.3a2 2 0 01-2 2H5.8a2 2 0 01-2-2V6.8z" stroke="{color}" stroke-width="1.8" stroke-linejoin="round"/>
    """,
    "layers": """
        <path d="M12 4L4.2 8.2 12 12.4l7.8-4.2L12 4z" stroke="{color}" stroke-width="1.8" stroke-linejoin="round"/>
        <path d="M4.2 12.2L12 16.4l7.8-4.2M4.2 16.2L12 20.4l7.8-4.2" stroke="{color}" stroke-width="1.8" stroke-linecap="round" stroke-linejoin="round"/>
    """,
    "downloads": """
        <path d="M12 4.5v9.5m0 0l-3.5-3.5M12 14l3.5-3.5" stroke="{color}" stroke-width="1.8" stroke-linecap="round" stroke-linejoin="round"/>
        <path d="M4.5 14.5v3a2 2 0 002 2h11a2 2 0 002-2v-3" stroke="{color}" stroke-width="1.8" stroke-linecap="round" stroke-linejoin="round"/>
    """,
    "desktop": """
        <rect x="3.5" y="4.5" width="17" height="12" rx="2" stroke="{color}" stroke-width="1.8"/>
        <path d="M9 19.5h6M12 16.5v3" stroke="{color}" stroke-width="1.8" stroke-linecap="round"/>
    """,
    "undo": """
        <path d="M9 13.5L4.5 9 9 4.5" stroke="{color}" stroke-width="1.8" stroke-linecap="round" stroke-linejoin="round"/>
        <path d="M4.5 9h9.8a5.2 5.2 0 010 10.4H11" stroke="{color}" stroke-width="1.8" stroke-linecap="round"/>
    """,
    "open": """
        <path d="M14 4.8h5.2V10M11 13l8.2-8.2M19.2 14v4a1.5 1.5 0 01-1.5 1.5H6A1.5 1.5 0 014.5 18V6.3A1.5 1.5 0 016 4.8h4" stroke="{color}" stroke-width="1.8" stroke-linecap="round" stroke-linejoin="round"/>
    """,
    "sun": """
        <circle cx="12" cy="12" r="4" stroke="{color}" stroke-width="1.8"/>
        <path d="M12 2.8v2M12 19.2v2M5.5 5.5l1.4 1.4M17.1 17.1l1.4 1.4M2.8 12h2M19.2 12h2M5.5 18.5l1.4-1.4M17.1 6.9l1.4-1.4" stroke="{color}" stroke-width="1.8" stroke-linecap="round"/>
    """,
    "moon": """
        <path d="M19.5 14.5A7.5 7.5 0 019.5 4.5a7.5 7.5 0 1010 10z" stroke="{color}" stroke-width="1.8" stroke-linejoin="round"/>
    """,
    "pause": """
        <path d="M9.5 6.5v11M14.5 6.5v11" stroke="{color}" stroke-width="2" stroke-linecap="round"/>
    """,
    "play": """
        <path d="M8 6l10 6-10 6V6z" stroke="{color}" stroke-width="1.8" stroke-linejoin="round"/>
    """,
    "sidebar": """
        <rect x="3.5" y="4.5" width="17" height="15" rx="2.5" stroke="{color}" stroke-width="1.8"/>
        <path d="M9.5 4.5v15" stroke="{color}" stroke-width="1.8"/>
    """,
    "chevron_left": """
        <path d="M14.5 6.5L9 12l5.5 5.5" stroke="{color}" stroke-width="2.1" stroke-linecap="round" stroke-linejoin="round"/>
    """,
    "chevron_right": """
        <path d="M9.5 6.5L15 12l-5.5 5.5" stroke="{color}" stroke-width="2.1" stroke-linecap="round" stroke-linejoin="round"/>
    """,
    "thumb_up": """
        <path d="M7.2 10.6v8.6H5.2A1.7 1.7 0 013.5 17.5v-5.2A1.7 1.7 0 015.2 10.6h2zm0 0l2.8-5.4A1.8 1.8 0 0111.6 4c1.1 0 1.9.9 1.7 2l-.5 2.8H18a1.8 1.8 0 011.8 2.1l-1.1 5.6A2 2 0 0116.7 19.2H7.2" stroke="{color}" stroke-width="1.7" stroke-linecap="round" stroke-linejoin="round"/>
    """,
    "thumb_down": """
        <path d="M16.8 13.4V4.8h2A1.7 1.7 0 0120.5 6.5v5.2a1.7 1.7 0 01-1.7 1.7h-2zm0 0l-2.8 5.4A1.8 1.8 0 0112.4 20c-1.1 0-1.9-.9-1.7-2l.5-2.8H6a1.8 1.8 0 01-1.8-2.1l1.1-5.6A2 2 0 017.3 4.8h9.5" stroke="{color}" stroke-width="1.7" stroke-linecap="round" stroke-linejoin="round"/>
    """,
    "chevron_down": """
        <path d="M6.5 9.5L12 15l5.5-5.5" stroke="{color}" stroke-width="2.1" stroke-linecap="round" stroke-linejoin="round"/>
    """,
    "check": """
        <path d="M5.5 12.5l4.2 4.2 8.8-9.4" stroke="{color}" stroke-width="2" stroke-linecap="round" stroke-linejoin="round"/>
    """,
    "blank": """
    """,
    "plus": """
        <path d="M12 5.5v13M5.5 12h13" stroke="{color}" stroke-width="1.9" stroke-linecap="round"/>
    """,
    "analytics": """
        <path d="M4.5 19.5h15M7 16v-5m5 5V7m5 9v-7" stroke="{color}" stroke-width="1.9" stroke-linecap="round" stroke-linejoin="round"/>
    """,
    "trash": """
        <path d="M5 7h14M9.5 7V5a1 1 0 011-1h3a1 1 0 011 1v2m-7.5 0l.8 11.2a1.5 1.5 0 001.5 1.3h5.4a1.5 1.5 0 001.5-1.3L17 7" stroke="{color}" stroke-width="1.8" stroke-linecap="round" stroke-linejoin="round"/>
    """,
    "coffee": """
        <path d="M5 10.5h11v4.2a4.8 4.8 0 01-4.8 4.8H9.8A4.8 4.8 0 015 14.7v-4.2z" stroke="{color}" stroke-width="1.8" stroke-linejoin="round"/>
        <path d="M16 11.2h1.6a2.3 2.3 0 010 4.6H16M8.5 7.2c0-1.1 1-1.6 1-2.7M12.5 7.2c0-1.1 1-1.6 1-2.7" stroke="{color}" stroke-width="1.8" stroke-linecap="round" stroke-linejoin="round"/>
    """,
    "lightbulb": """
        <path d="M9.5 16.5h5M10.2 19.2h3.6M12 4.8a5.2 5.2 0 00-3.5 9c.7.7 1.1 1.3 1.2 2h4.6c.1-.7.5-1.3 1.2-2A5.2 5.2 0 0012 4.8z" stroke="{color}" stroke-width="1.8" stroke-linecap="round" stroke-linejoin="round"/>
        <path d="M18.6 5.2v2.2M17.5 6.3h2.2M20.2 9.2v1.4M19.5 9.9h1.4" stroke="{color}" stroke-width="1.6" stroke-linecap="round"/>
    """,
    "mic": """
        <rect x="9" y="3.8" width="6" height="10.4" rx="3" stroke="{color}" stroke-width="1.8"/>
        <path d="M6 11.2a6 6 0 0012 0M12 17.2v3" stroke="{color}" stroke-width="1.8" stroke-linecap="round"/>
    """,
    "mic_off": """
        <rect x="9" y="3.8" width="6" height="10.4" rx="3" stroke="{color}" stroke-width="1.8"/>
        <path d="M6 11.2a6 6 0 0012 0M12 17.2v3M4.5 4.5l15 15" stroke="{color}" stroke-width="1.8" stroke-linecap="round"/>
    """,
    "speaker": """
        <path d="M4.5 9.5h3l4.5-3.8v12.6l-4.5-3.8h-3z" stroke="{color}" stroke-width="1.8" stroke-linejoin="round"/>
        <path d="M15.5 9.2a4 4 0 010 5.6M18 6.8a7.5 7.5 0 010 10.4" stroke="{color}" stroke-width="1.8" stroke-linecap="round"/>
    """,
    "speaker_off": """
        <path d="M4.5 9.5h3l4.5-3.8v12.6l-4.5-3.8h-3z" stroke="{color}" stroke-width="1.8" stroke-linejoin="round"/>
        <path d="M15.5 9.5l5 5M20.5 9.5l-5 5" stroke="{color}" stroke-width="1.8" stroke-linecap="round"/>
    """,
    "minus": """
        <path d="M6.5 12h11" stroke="{color}" stroke-width="1.9" stroke-linecap="round"/>
    """,
    "return": """
        <path d="M18.5 6.5v5a2.5 2.5 0 01-2.5 2.5H6.5M10 10.5L6.5 14l3.5 3.5" stroke="{color}" stroke-width="1.9" stroke-linecap="round" stroke-linejoin="round"/>
    """,
    "close": """
        <path d="M7.5 7.5l9 9M16.5 7.5l-9 9" stroke="{color}" stroke-width="1.9" stroke-linecap="round"/>
    """,
}


_PIXMAP_CACHE: dict[tuple[str, str, int, str], QPixmap] = {}
_ICON_CACHE: dict[tuple[str, str, int, str], QIcon] = {}


_ICON_ALIASES: dict[str, str] = {
    "Music & Audio": "Music",
    "Archives": "folder",
    "Emails": "Documents",
    "Design & Creative": "Images",
    "Fonts": "Documents",
    "eBooks & Publications": "PDFs",
    "Web Files": "Code & Data",
    "Other / Unclassified": "default",
    "Databases": "layers",
    "Finance & Accounting": "PDFs",
    "Engineering & CAD": "rules",
    "3D Models & Printing": "layers",
    "GIS & Mapping": "folder",
    "Virtual Machines & Disk Images": "Tools & Installers",
    "Scientific & Research": "analytics",
    "Backups": "history",
}


def render_svg_pixmap(name: str, color: str, size: int = 20, accent: str = "#0B57D0") -> QPixmap:
    """Render an inline SVG icon at 2x DPI into a cached crisp QPixmap."""
    resolved = _ICON_ALIASES.get(name, name)
    key = (resolved, color, size, accent)
    cached = _PIXMAP_CACHE.get(key)
    if cached is not None:
        return cached
    body = _SVG_PATHS.get(resolved, _SVG_PATHS["default"]).format(color=color, accent=accent)
    svg = (
        f'<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 24 24" fill="none">'
        f"{body}</svg>"
    )
    renderer = QSvgRenderer(QByteArray(svg.encode("utf-8")))
    scale = 2
    pixmap = QPixmap(size * scale, size * scale)
    pixmap.fill(Qt.GlobalColor.transparent)
    painter = QPainter(pixmap)
    renderer.render(painter, QRectF(0, 0, size * scale, size * scale))
    painter.end()
    pixmap.setDevicePixelRatio(scale)
    _PIXMAP_CACHE[key] = pixmap
    return pixmap


def render_svg_icon(name: str, color: str, size: int = 18, accent: str = "#0B57D0") -> QIcon:
    """Return a cached QIcon backed by a crisp SVG rendering."""
    key = (name, color, size, accent)
    cached = _ICON_CACHE.get(key)
    if cached is not None:
        return cached
    icon = QIcon(render_svg_pixmap(name, color=color, size=size, accent=accent))
    _ICON_CACHE[key] = icon
    return icon
