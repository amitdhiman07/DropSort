"""OS-adaptive native palettes (Apple macOS, Windows 11 Fluent, Linux) & QSS."""

from __future__ import annotations

from dataclasses import dataclass
from typing import Dict, Optional

from dropsort.platform_utils import get_os_name


@dataclass(frozen=True)
class Palette:
    name: str
    os_style: str
    font_family: str
    radius_card: int
    radius_btn: int
    radius_nav: int
    bg_canvas: str
    bg_surface: str
    bg_surface_alt: str
    bg_hover: str
    bg_input: str
    bg_pill_active: str
    text_pill_active: str
    border: str
    border_subtle: str
    text_primary: str
    text_secondary: str
    text_muted: str
    accent: str
    accent_hover: str
    accent_text_on: str
    success: str
    success_bg: str
    warning: str
    warning_bg: str
    switch_off_bg: str
    switch_off_border: str


MACOS_LIGHT = Palette(
    name="light",
    os_style="macos",
    font_family='".AppleSystemUIFont", "SF Pro Text", "Helvetica Neue", "Arial"',
    radius_card=14,
    radius_btn=9,
    radius_nav=9,
    bg_canvas="#F7F8FA",
    bg_surface="#FFFFFF",
    bg_surface_alt="#F5F5F7",
    bg_hover="#EAECEF",
    bg_input="#EFEFF3",
    bg_pill_active="#E6EFFE",
    text_pill_active="#0066F5",
    border="#E2E5EB",
    border_subtle="#ECEDF2",
    text_primary="#14151A",
    text_secondary="#3F424A",
    text_muted="#737884",
    accent="#16181D",
    accent_hover="#2A2D36",
    accent_text_on="#FFFFFF",
    success="#0B7A4B",
    success_bg="#E8F7EF",
    warning="#C25100",
    warning_bg="#FFF3E8",
    switch_off_bg="#D8DADF",
    switch_off_border="#A1A6B2",
)

MACOS_DARK = Palette(
    name="dark",
    os_style="macos",
    font_family='".AppleSystemUIFont", "SF Pro Text", "Helvetica Neue", "Arial"',
    radius_card=14,
    radius_btn=9,
    radius_nav=9,
    bg_canvas="#0F1014",
    bg_surface="#171920",
    bg_surface_alt="#13151B",
    bg_hover="#21242F",
    bg_input="#1D2029",
    bg_pill_active="#1B2E4E",
    text_pill_active="#60A5FA",
    border="#262A36",
    border_subtle="#1E212B",
    text_primary="#F4F5F8",
    text_secondary="#C9CED8",
    text_muted="#878D9B",
    accent="#3765F6",
    accent_hover="#4B76FF",
    accent_text_on="#FFFFFF",
    success="#70FC8E",
    success_bg="#163223",
    warning="#FF9F0A",
    warning_bg="#362612",
    switch_off_bg="#343842",
    switch_off_border="#606E80",
)

WINDOWS_LIGHT = Palette(
    name="light",
    os_style="windows",
    font_family='"Segoe UI Variable", "Inter", "Segoe UI", "Arial"',
    radius_card=12,
    radius_btn=8,
    radius_nav=8,
    bg_canvas="#FFFFFF",
    bg_surface="#FFFFFF",
    bg_surface_alt="#F7F7F8",
    bg_hover="#F1F2F5",
    bg_input="#F4F5F7",
    bg_pill_active="#EBF3FC",
    text_pill_active="#0067C0",
    border="#E6E6EA",
    border_subtle="#EFEFF3",
    text_primary="#1A1A1A",
    text_secondary="#3F3F46",
    text_muted="#71717A",
    accent="#1C1C1E",
    accent_hover="#2E2E32",
    accent_text_on="#FFFFFF",
    success="#0B7A4B",
    success_bg="#E8F7EF",
    warning="#C25100",
    warning_bg="#FFF3E8",
    switch_off_bg="#DEDEE4",
    switch_off_border="#707070",
)

WINDOWS_DARK = Palette(
    name="dark",
    os_style="windows",
    font_family='"Segoe UI Variable", "Segoe UI", "Arial"',
    radius_card=8,
    radius_btn=6,
    radius_nav=6,
    bg_canvas="#202020",
    bg_surface="#2B2B2B",
    bg_surface_alt="#323232",
    bg_hover="#353535",
    bg_input="#303030",
    bg_pill_active="#1B3A57",
    text_pill_active="#60CDFF",
    border="#3D3D3D",
    border_subtle="#333333",
    text_primary="#FFFFFF",
    text_secondary="#D6D6D6",
    text_muted="#9E9E9E",
    accent="#60CDFF",
    accent_hover="#4CC2FF",
    accent_text_on="#001F33",
    success="#6CCB5F",
    success_bg="#1F331D",
    warning="#FCE100",
    warning_bg="#332E14",
    switch_off_bg="#3A3A3A",
    switch_off_border="#8A8A8A",
)

LINUX_LIGHT = Palette(
    name="light",
    os_style="linux",
    font_family='"Inter", "Ubuntu", "Cantarell", "Roboto", "Arial"',
    radius_card=12,
    radius_btn=8,
    radius_nav=10,
    bg_canvas="#F4F5F7",
    bg_surface="#FFFFFF",
    bg_surface_alt="#FAFBFD",
    bg_hover="#EBEEF2",
    bg_input="#ECEEF2",
    bg_pill_active="#DCEBFF",
    text_pill_active="#1A5FB4",
    border="#DCDFE4",
    border_subtle="#EAECEF",
    text_primary="#1E1E1E",
    text_secondary="#45484E",
    text_muted="#6E737D",
    accent="#3584E4",
    accent_hover="#1C71D8",
    accent_text_on="#FFFFFF",
    success="#26A269",
    success_bg="#E4F5EC",
    warning="#AE7B03",
    warning_bg="#FDF4DB",
    switch_off_bg="#D5D8DD",
    switch_off_border="#7C8089",
)

LINUX_DARK = Palette(
    name="dark",
    os_style="linux",
    font_family='"Inter", "Ubuntu", "Cantarell", "Roboto", "Arial"',
    radius_card=12,
    radius_btn=8,
    radius_nav=10,
    bg_canvas="#1A1B1E",
    bg_surface="#242529",
    bg_surface_alt="#2B2D32",
    bg_hover="#31343A",
    bg_input="#2B2D33",
    bg_pill_active="#1C3D63",
    text_pill_active="#78AEF9",
    border="#383B42",
    border_subtle="#2E3036",
    text_primary="#F1F2F4",
    text_secondary="#C9CCD1",
    text_muted="#8F949E",
    accent="#62A0EA",
    accent_hover="#4B91E6",
    accent_text_on="#0A2342",
    success="#57E389",
    success_bg="#1A3324",
    warning="#F8E45C",
    warning_bg="#332E16",
    switch_off_bg="#3B3E46",
    switch_off_border="#828792",
)

CATEGORY_COLORS_LIGHT: Dict[str, str] = {
    "Screenshots": "#F24E1E",
    "Images": "#1680FB",
    "PDFs": "#E03E2D",
    "Music": "#7B61FF",
    "Videos": "#F97316",
    "Tools & Installers": "#0B7A4B",
    "Documents": "#0E8A9C",
    "Code & Data": "#C47D00",
}

CATEGORY_COLORS_DARK: Dict[str, str] = {
    "Screenshots": "#FF6961",
    "Images": "#64B5FF",
    "PDFs": "#FF6B5B",
    "Music": "#CA8EFF",
    "Videos": "#FFB347",
    "Tools & Installers": "#5CD675",
    "Documents": "#5AD2E6",
    "Code & Data": "#FFD452",
}


def get_palette(theme_name: str, os_name: Optional[str] = None) -> Palette:
    os_id = os_name or get_os_name()
    dark = theme_name == "dark"
    if os_id == "macos":
        return MACOS_DARK if dark else MACOS_LIGHT
    if os_id == "windows":
        return WINDOWS_DARK if dark else WINDOWS_LIGHT
    return LINUX_DARK if dark else LINUX_LIGHT


def category_color(category: str, theme_name: str = "light") -> str:
    table = CATEGORY_COLORS_DARK if theme_name == "dark" else CATEGORY_COLORS_LIGHT
    return table.get(category, "#6E6E73" if theme_name == "light" else "#98989D")


def build_stylesheet(p: Palette) -> str:
    """Build an OS-native feeling Light/Dark Qt stylesheet with consistent popups."""
    from pathlib import Path

    ui_dir = Path(__file__).resolve().parent
    chevron_name = "chevron_dark.png" if p.name == "dark" else "chevron_light.png"
    chevron_path = (ui_dir / chevron_name).as_posix()
    win_active_border = f"border-left: 3px solid {p.accent}; padding-left: 8px;" if p.os_style == "windows" else ""
    return f"""
    QMainWindow, QDialog, QWidget#CentralRoot {{
        background-color: {p.bg_canvas};
        color: {p.text_primary};
        font-family: {p.font_family};
        font-size: 13px;
    }}

    QLabel {{
        color: {p.text_primary};
        background: transparent;
    }}

    QWidget#Sidebar {{
        background-color: {p.bg_surface_alt};
        border-right: 1px solid {p.border_subtle};
    }}

    QLabel#BrandTitle {{
        color: {p.text_primary};
        font-size: 15.5px;
        font-weight: 700;
        letter-spacing: -0.3px;
    }}

    QLabel#SectionTitle {{
        color: {p.text_primary};
        font-size: 22px;
        font-weight: 700;
        letter-spacing: -0.55px;
    }}

    QLabel#SectionSub {{
        color: {p.text_muted};
        font-size: 13px;
    }}

    QLabel#SidebarHeading {{
        color: {p.text_muted};
        font-size: 10.5px;
        font-weight: 700;
        letter-spacing: 0.7px;
        padding: 0px 8px;
    }}

    QLabel#SettingTitle {{
        color: {p.text_primary};
        font-size: 13px;
        font-weight: 600;
        background: transparent;
    }}

    QLabel#SettingDesc {{
        color: {p.text_muted};
        font-size: 12px;
        background: transparent;
    }}

    QFrame#SidebarDivider {{
        background-color: {p.border_subtle};
        border: none;
        min-height: 1px;
        max-height: 1px;
    }}

    QPushButton#SidebarToggleBtn {{
        background-color: transparent;
        border: 1px solid transparent;
        border-radius: 8px;
        padding: 0px;
        text-align: center;
    }}
    QPushButton#SidebarToggleBtn:hover {{
        background-color: {p.bg_hover};
        border-color: {p.border_subtle};
    }}
    QPushButton#SidebarToggleBtn:pressed {{
        background-color: {p.bg_input};
    }}

    QPushButton#SidebarAddBtn {{
        background-color: transparent;
        color: {p.text_muted};
        border: 1px solid transparent;
        border-radius: 7px;
        min-height: 22px;
        max-height: 22px;
        padding: 0px 8px;
        font-size: 11.5px;
        font-weight: 600;
    }}
    QPushButton#SidebarAddBtn:hover {{
        background-color: {p.bg_hover};
        color: {p.text_primary};
    }}
    QPushButton#SidebarAddBtn[collapsed="true"] {{
        border: none;
        min-width: 40px;
        max-width: 40px;
        min-height: 30px;
        max-height: 30px;
        padding: 0px;
        border-radius: 9px;
        text-align: center;
    }}

    /* Primary Sidebar Action */
    QPushButton#FabBtn {{
        background-color: {p.accent};
        color: {p.accent_text_on};
        border: none;
        border-radius: 10px;
        min-height: 36px;
        max-height: 36px;
        padding: 0px 14px;
        font-size: 13px;
        font-weight: 600;
        text-align: center;
    }}
    QPushButton#FabBtn:hover {{
        background-color: {p.accent_hover};
    }}
    QPushButton#FabBtn:pressed {{
        background-color: #1680FB;
    }}
    QPushButton#FabBtn[collapsed="true"] {{
        min-width: 40px;
        max-width: 40px;
        min-height: 40px;
        max-height: 40px;
        border-radius: 10px;
        text-align: center;
        padding: 0px;
    }}
    QPushButton#FabBtn:disabled {{
        opacity: 0.65;
    }}

    /* OS-Adaptive Primary Navigation Items */
    QPushButton#NavBtn {{
        text-align: left;
        padding: 0px 10px;
        min-height: 34px;
        max-height: 34px;
        border-radius: {p.radius_nav}px;
        border: 1px solid transparent;
        background-color: transparent;
        color: {p.text_secondary};
        font-size: 13px;
        font-weight: 500;
    }}
    QPushButton#NavBtn:hover {{
        background-color: {p.bg_hover};
        color: {p.text_primary};
    }}
    QPushButton#NavBtn:pressed {{
        background-color: {p.bg_input};
    }}
    QPushButton#NavBtn[active="true"] {{
        background-color: {p.bg_pill_active};
        color: {p.text_pill_active};
        font-weight: 600;
        {win_active_border}
    }}
    QPushButton#NavBtn[collapsed="true"] {{
        border: none;
        min-width: 40px;
        max-width: 40px;
        min-height: 36px;
        max-height: 36px;
        text-align: center;
        padding: 0px;
        border-radius: 10px;
    }}
    QPushButton#NavBtn[collapsed="true"][active="true"] {{
        border: none;
        padding: 0px;
    }}

    /* Watched Folder Scope Rows */
    QPushButton#FolderNavBtn {{
        text-align: left;
        padding: 0px 8px;
        min-height: 32px;
        max-height: 32px;
        border-radius: 8px;
        border: 1px solid transparent;
        background-color: transparent;
    }}
    QPushButton#FolderNavBtn:hover {{
        background-color: {p.bg_hover};
    }}
    QPushButton#FolderNavBtn:pressed {{
        background-color: {p.bg_input};
    }}
    QPushButton#FolderNavBtn[active="true"] {{
        background-color: {p.bg_surface};
        border: 1px solid {p.border};
    }}
    QPushButton#FolderNavBtn[collapsed="true"] {{
        min-width: 38px;
        max-width: 38px;
        min-height: 32px;
        max-height: 32px;
        padding: 0px;
        border-radius: 10px;
        text-align: center;
    }}
    QLabel#FolderNavLabel {{
        color: {p.text_secondary};
        font-size: 12.5px;
        font-weight: 500;
        background: transparent;
    }}
    QLabel#FolderNavLabel[active="true"] {{
        color: {p.text_primary};
        font-weight: 600;
    }}
    QLabel#FolderCountBadge {{
        background-color: {p.bg_hover};
        color: {p.text_muted};
        border-radius: 7px;
        padding: 1px 6px;
        font-size: 11px;
        font-weight: 600;
    }}
    QLabel#FolderCountBadge[active="true"] {{
        background-color: {p.bg_pill_active};
        color: {p.text_pill_active};
    }}
    QLabel#NavCountBadge {{
        background-color: {p.bg_hover};
        color: {p.text_muted};
        border-radius: 7px;
        padding: 1px 6px;
        font-size: 11px;
        font-weight: 600;
    }}
    QLabel#NavCountBadge[active="true"] {{
        background-color: {p.accent};
        color: {p.accent_text_on};
    }}

    /* Sidebar Profile Footer */
    QPushButton#SidebarProfileBtn {{
        text-align: left;
        padding: 0px 10px;
        min-height: 38px;
        max-height: 38px;
        border-radius: 10px;
        border: 1px solid {p.border_subtle};
        background-color: {p.bg_surface};
        color: {p.text_primary};
        font-size: 13px;
        font-weight: 600;
    }}
    QPushButton#SidebarProfileBtn:hover {{
        background-color: {p.bg_hover};
        border-color: {p.border};
    }}
    QPushButton#SidebarProfileBtn[collapsed="true"] {{
        min-width: 38px;
        max-width: 38px;
        min-height: 38px;
        max-height: 38px;
        padding: 0px;
        border-radius: 10px;
        text-align: center;
    }}

    /* Buttons — unified 9px squircle & 34px control rhythm */
    QPushButton#PrimaryBtn {{
        background-color: {p.accent};
        color: {p.accent_text_on};
        border: 1px solid transparent;
        border-radius: {p.radius_btn}px;
        min-height: 34px;
        max-height: 34px;
        padding: 0px 16px;
        font-size: 13px;
        font-weight: 600;
    }}
    QPushButton#PrimaryBtn:hover {{
        background-color: {p.accent_hover};
    }}
    QPushButton#PrimaryBtn:pressed {{
        background-color: #1680FB;
    }}
    QPushButton#PrimaryBtn:disabled {{
        opacity: 0.55;
    }}

    QPushButton#TextBtn {{
        background: transparent;
        color: {p.accent};
        border: none;
        border-radius: {p.radius_btn - 1}px;
        min-height: 30px;
        padding: 0px 10px;
        font-size: 13px;
        font-weight: 600;
    }}
    QPushButton#TextBtn:hover {{
        background-color: {p.bg_hover};
    }}
    QPushButton#TextBtn:pressed {{
        background-color: {p.bg_input};
    }}

    QPushButton#OutlinedBtn {{
        background-color: {p.bg_surface};
        color: {p.text_primary};
        border: 1px solid {p.border};
        border-radius: {p.radius_btn}px;
        min-height: 34px;
        max-height: 34px;
        padding: 0px 14px;
        font-size: 12.5px;
        font-weight: 500;
    }}
    QPushButton#OutlinedBtn:hover {{
        background-color: {p.bg_surface_alt};
        border-color: {p.text_muted};
    }}
    QPushButton#OutlinedBtn:pressed {{
        background-color: {p.bg_hover};
    }}

    QPushButton#IconCircleBtn {{
        background: transparent;
        border: 1px solid transparent;
        border-radius: {p.radius_btn}px;
        padding: 5px;
    }}
    QPushButton#IconCircleBtn:hover {{
        background-color: {p.bg_hover};
        border-color: {p.border_subtle};
    }}
    QPushButton#IconCircleBtn:pressed {{
        background-color: {p.bg_input};
    }}

    /* Quiet Segmented Filter Tabs */
    QPushButton#ChipBtn, QPushButton#CategoryChip {{
        background-color: transparent;
        color: {p.text_muted};
        border: 1px solid transparent;
        border-radius: 8px;
        min-height: 29px;
        max-height: 29px;
        padding: 0px 11px;
        font-size: 12.5px;
        font-weight: 500;
    }}
    QPushButton#ChipBtn:hover, QPushButton#CategoryChip:hover {{
        background-color: {p.bg_hover};
        color: {p.text_primary};
    }}
    QPushButton#ChipBtn[active="true"], QPushButton#CategoryChip[active="true"] {{
        background-color: {p.bg_surface};
        color: {p.text_primary};
        border: 1px solid {p.border};
        font-weight: 600;
    }}

    /* Search Bar */
    QFrame#SearchBar {{
        background-color: {p.bg_surface};
        border: 1px solid {p.border};
        border-radius: {p.radius_btn + 1}px;
        min-height: 34px;
        max-height: 34px;
    }}
    QFrame#SearchBar:focus-within {{
        background-color: {p.bg_surface};
        border: 1px solid #1680FB;
    }}
    QLineEdit#SearchInput {{
        background: transparent;
        border: none;
        color: {p.text_primary};
        font-size: 13px;
        padding: 2px 4px;
    }}

    /* Inputs & Consistent Theme-Aware Dropdowns */
    QLineEdit, QPlainTextEdit {{
        background-color: {p.bg_surface};
        color: {p.text_primary};
        border: 1px solid {p.border};
        border-radius: {p.radius_btn}px;
        padding: 7px 11px;
        font-size: 13px;
    }}
    QLineEdit:focus, QPlainTextEdit:focus {{
        border: 1.5px solid #1680FB;
    }}

    QComboBox {{
        background-color: {p.bg_surface};
        color: {p.text_primary};
        border: 1px solid {p.border};
        border-radius: {p.radius_btn}px;
        padding: 0px 28px 0px 12px;
        min-height: 34px;
        max-height: 34px;
        font-size: 13px;
    }}
    QComboBox:hover {{
        background-color: {p.bg_surface_alt};
        border-color: {p.text_muted};
    }}
    QComboBox::drop-down {{
        subcontrol-origin: padding;
        subcontrol-position: top right;
        width: 24px;
        border: none;
        background: transparent;
    }}
    QComboBox::down-arrow {{
        image: url("{chevron_path}");
        width: 13px;
        height: 13px;
        margin-right: 6px;
    }}
    QComboBox QAbstractItemView,
    QComboBox QListView {{
        background-color: {p.bg_surface};
        color: {p.text_primary};
        border: 1px solid {p.border};
        border-radius: {p.radius_btn}px;
        padding: 4px;
        outline: none;
        selection-background-color: {p.bg_pill_active};
        selection-color: {p.text_pill_active};
    }}
    QComboBox QAbstractItemView::item,
    QComboBox QListView::item {{
        min-height: 28px;
        padding: 4px 10px;
        border-radius: 6px;
        color: {p.text_primary};
        background-color: transparent;
    }}
    QComboBox QAbstractItemView::item:hover,
    QComboBox QListView::item:hover {{
        background-color: {p.bg_hover};
        color: {p.text_primary};
    }}
    QComboBox QAbstractItemView::item:selected,
    QComboBox QListView::item:selected {{
        background-color: {p.bg_pill_active};
        color: {p.text_pill_active};
    }}

    /* List Widgets & Menus */
    QListView#VirtualList {{
        background-color: transparent;
        border: none;
        outline: none;
    }}

    QListWidget {{
        background-color: transparent;
        color: {p.text_primary};
        border: none;
        outline: none;
    }}
    QListWidget::item {{
        padding: 8px 10px;
        border-radius: 7px;
        color: {p.text_secondary};
    }}
    QListWidget::item:hover {{
        background-color: {p.bg_hover};
        color: {p.text_primary};
    }}
    QListWidget::item:selected {{
        background-color: {p.bg_pill_active};
        color: {p.text_pill_active};
        font-weight: 600;
    }}

    QMenu {{
        background-color: {p.bg_surface};
        color: {p.text_primary};
        border: 1px solid {p.border};
        padding: 5px;
    }}
    QMenu::item {{
        background-color: {p.bg_surface};
        color: {p.text_primary};
        padding: 7px 22px 7px 14px;
        border-radius: 6px;
    }}
    QMenu::item:selected {{
        background-color: {p.bg_pill_active};
        color: {p.text_pill_active};
    }}
    QMenu::separator {{
        height: 1px;
        background-color: {p.border_subtle};
        margin: 4px 8px;
    }}

    QToolTip {{
        background-color: #1D1D1F;
        color: #FFFFFF;
        border: 1px solid #3A3A3C;
        padding: 5px 9px;
        font-size: 12px;
    }}

    /* Smooth Progress Bar */
    QFrame#ProgressStrip {{
        background-color: {p.bg_surface_alt};
        border: 1px solid {p.border_subtle};
        border-radius: {p.radius_btn + 4}px;
    }}
    QProgressBar {{
        background-color: {p.bg_input};
        border: none;
        border-radius: 3px;
        height: 6px;
        text-align: center;
    }}
    QProgressBar::chunk {{
        background-color: #1680FB;
        border-radius: 3px;
    }}

    /* Split Panel & Elevated Surface Sheet */
    QFrame#SurfaceSheet {{
        background-color: {p.bg_surface};
        border: 1px solid {p.border};
        border-radius: {p.radius_card}px;
    }}

    QFrame#SubPanel {{
        background-color: {p.bg_surface_alt};
        border: 1px solid {p.border_subtle};
        border-radius: {p.radius_card - 2}px;
    }}

    QFrame#SplitLeftCol {{
        background-color: transparent;
        border: none;
        border-right: 1px solid {p.border_subtle};
    }}

    QFrame#ListRow {{
        background-color: transparent;
        border: none;
        border-bottom: 1px solid {p.border_subtle};
    }}
    QFrame#ListRow:hover {{
        background-color: {p.bg_hover};
    }}

    QFrame#LastListRow {{
        background-color: transparent;
        border: none;
    }}

    QFrame#TableHeader {{
        background-color: {p.bg_surface};
        border: none;
        border-bottom: 1px solid {p.border};
        border-top-left-radius: {p.radius_card}px;
        border-top-right-radius: {p.radius_card}px;
    }}

    QLabel#ColHeader {{
        color: {p.text_muted};
        font-size: 11.5px;
        font-weight: 600;
    }}

    QScrollArea {{
        border: none;
        background: transparent;
    }}
    QWidget#ScrollContainer {{
        background: transparent;
    }}

    QScrollBar:vertical {{
        background: transparent;
        width: 8px;
        margin: 6px 2px;
    }}
    QScrollBar::handle:vertical {{
        background: {p.border};
        border-radius: 4px;
        min-height: 32px;
    }}
    QScrollBar::add-line:vertical, QScrollBar::sub-line:vertical {{
        height: 0px;
    }}
    """
