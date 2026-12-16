"""Translucent drag-and-drop overlay displayed when files are dragged onto DropSort."""

from __future__ import annotations

from PySide6.QtCore import QRect, Qt
from PySide6.QtGui import QColor, QPainter, QPaintEvent, QPen
from PySide6.QtWidgets import QLabel, QVBoxLayout, QWidget

from dropsort.ui.icons import render_svg_pixmap
from dropsort.ui.theme import Palette


class DropOverlay(QWidget):
    """Crisp glass/dashed drop-target overlay shown during external file/folder drags."""

    def __init__(self, palette: Palette, parent: QWidget) -> None:
        super().__init__(parent)
        self.palette = palette
        self.setAttribute(Qt.WidgetAttribute.WA_TransparentForMouseEvents)
        self.setVisible(False)

        lay = QVBoxLayout(self)
        lay.setAlignment(Qt.AlignmentFlag.AlignCenter)
        lay.setSpacing(10)

        self._icon = QLabel()
        self._icon.setFixedSize(48, 48)
        self._icon.setAlignment(Qt.AlignmentFlag.AlignCenter)
        self._icon.setStyleSheet("background: transparent;")
        lay.addWidget(self._icon, alignment=Qt.AlignmentFlag.AlignCenter)

        self._title = QLabel("Drop files or folders to organize")
        self._title.setAlignment(Qt.AlignmentFlag.AlignCenter)
        lay.addWidget(self._title)

        self._sub = QLabel("PDFs, screenshots, images, music, tools & installers — safely undoable")
        self._sub.setAlignment(Qt.AlignmentFlag.AlignCenter)
        lay.addWidget(self._sub)

        self.apply_palette(palette)

    def apply_palette(self, palette: Palette) -> None:
        self.palette = palette
        icon_col = palette.text_pill_active if palette.name == "dark" else palette.accent
        self._icon.setPixmap(render_svg_pixmap("downloads", color=icon_col, size=44))
        self._title.setStyleSheet(
            f"color: {palette.text_primary}; font-size: 19px; font-weight: 700; background: transparent;"
        )
        self._sub.setStyleSheet(
            f"color: {palette.text_secondary}; font-size: 13px; font-weight: 500; background: transparent;"
        )

    def show_over(self, bounds: QRect, count: int = 1) -> None:
        noun = "item" if count == 1 else "items"
        self._title.setText(f"Drop {count} {noun} to organize now")
        self.setGeometry(bounds)
        self.raise_()
        self.show()

    def paintEvent(self, event: QPaintEvent) -> None:  # type: ignore[override]
        painter = QPainter(self)
        painter.setRenderHint(QPainter.RenderHint.Antialiasing)

        scrim = QColor(self.palette.bg_canvas)
        scrim.setAlpha(224)
        painter.fillRect(self.rect(), scrim)

        card_rect = self.rect().adjusted(24, 24, -24, -24)
        fill = QColor(self.palette.bg_pill_active)
        fill.setAlpha(185)
        painter.setBrush(fill)
        pen = QPen(QColor(self.palette.accent), 2.0, Qt.PenStyle.DashLine)
        painter.setPen(pen)
        painter.drawRoundedRect(card_rect, 18, 18)
