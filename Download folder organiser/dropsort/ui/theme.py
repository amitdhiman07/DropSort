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
    radius_card=12,
    radius_btn=8,
    radius_nav=8,
    bg_canvas="#F5F5F7",
    bg_surface="#FFFFFF",
    bg_surface_alt="#F5F5F7",
    bg_hover="#E8E8ED",
    bg_input="#E8E8ED",
    bg_pill_active="#E5F1FF",
    text_pill_active="#007AFF",
    border="#D8D8DE",
    border_subtle="#E5E5EA",
    text_primary="#1D1D1F",
    text_secondary="#3A3A3C",
    text_muted="#6E6E73",
    accent="#007AFF",
    accent_hover="#0066D6",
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
    radius_card=12,
    radius_btn=8,
    radius_nav=8,
    bg_canvas="#1C1C1E",
    bg_surface="#2C2C2E",
    bg_surface_alt="#242426",
    bg_hover="#3A3A3C",
    bg_input="#3A3A3C",
    bg_pill_active="#0A3A66",
    text_pill_active="#0A84FF",
    border="#3A3A3C",
    border_subtle="#2C2C2E",
    text_primary="#F5F5F7",
    text_secondary="#EBEBF5",
    text_muted="#8E8E93",
    accent="#0A84FF",
    accent_hover="#409CFF",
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
    radius_card=8,
    radius_btn=4,
    radius_nav=4,
    bg_canvas="#F3F3F3",
    bg_surface="#FFFFFF",
    bg_surface_alt="#F9F9F9",
    bg_hover="#F5F5F5",
    bg_input="#FBFBFB",
    bg_pill_active="#EBF3FC",
    text_pill_active="#0067C0",
    border="#E5E5E5",
    border_subtle="#EDEDED",
    text_primary="#1A1A1A",
    text_secondary="#5C5C5C",
    text_muted="#6B6B6B",
    accent="#0067C0",
    accent_hover="#005A9E",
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
    radius_btn=4,
    radius_nav=4,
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
    radius_btn=9,
    radius_nav=9,
    bg_canvas="#FAFAFA",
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
    radius_btn=9,
    radius_nav=9,
    bg_canvas="#242424",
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
    "Music & Audio": "#7B61FF",
    "Videos": "#F97316",
    "Archives": "#6D28D9",
    "Tools & Installers": "#0B7A4B",
    "Documents": "#0E8A9C",
    "Emails": "#475569",
    "Code & Data": "#C47D00",
    "Design & Creative": "#9333EA",
    "Fonts": "#64748B",
    "eBooks & Publications": "#D97706",
    "Web Files": "#0284C7",
    "Other / Unclassified": "#6E6E73",
    "Databases": "#0F766E",
    "Finance & Accounting": "#15803D",
    "Engineering & CAD": "#475569",
    "3D Models & Printing": "#7C3AED",
    "GIS & Mapping": "#047857",
    "Virtual Machines & Disk Images": "#2563EB",
    "Scientific & Research": "#7E22CE",
    "Backups": "#B45309",
}

CATEGORY_COLORS_DARK: Dict[str, str] = {
    "Screenshots": "#FF6961",
    "Images": "#64B5FF",
    "PDFs": "#FF6B5B",
    "Music": "#CA8EFF",
    "Music & Audio": "#CA8EFF",
    "Videos": "#FFB347",
    "Archives": "#A78BFA",
    "Tools & Installers": "#5CD675",
    "Documents": "#5AD2E6",
    "Emails": "#94A3B8",
    "Code & Data": "#FFD452",
    "Design & Creative": "#D8B4FE",
    "Fonts": "#CBD5E1",
    "eBooks & Publications": "#FBBF24",
    "Web Files": "#38BDF8",
    "Other / Unclassified": "#98989D",
    "Databases": "#2DD4BF",
    "Finance & Accounting": "#4ADE80",
    "Engineering & CAD": "#94A3B8",
    "3D Models & Printing": "#C4B5FD",
    "GIS & Mapping": "#34D399",
    "Virtual Machines & Disk Images": "#60A5FA",
    "Scientific & Research": "#E879F9",
    "Backups": "#F59E0B",
}


def get_palette(theme_name: str, os_name: Optional[str] = None) -> Palette:
    os_id = os_name or get_os_name()
    dark = theme_name == "dark"
    if os_id == "macos":
        return MACOS_DARK if dark else MACOS_LIGHT
    if os_id == "windows":
        return WINDOWS_DARK if dark else WINDOWS_LIGHT
    return LINUX_DARK if dark else LINUX_LIGHT


@dataclass(frozen=True)
class BarChrome:
    """Status-bar and Sunny-bar look for one OS and theme."""

    bg: str
    bg_hover: str
    border: str
    text: str
    text_muted: str
    field: str
    placeholder: str
    button: str
    button_hover: str
    button_pressed: str
    primary: str
    primary_hover: str
    primary_pressed: str
    primary_text: str
    focus: str
    radius_bar: int
    radius_ctl: int
    radius_note: int


def bar_chrome(p: Palette) -> BarChrome:
    """Native bar chrome: macOS material, Windows Fluent, or Linux header bar."""
    dark = p.name == "dark"
    if p.os_style == "macos":
        focus = "#0A84FF" if dark else "#007AFF"
        if dark:
            return BarChrome(
                bg="rgba(44, 44, 46, 236)",
                bg_hover="rgba(58, 58, 60, 242)",
                border="1px solid rgba(255, 255, 255, 0.10)",
                text="#F5F5F7",
                text_muted="rgba(235, 235, 245, 0.62)",
                field="rgba(255, 255, 255, 0.08)",
                placeholder="rgba(235, 235, 245, 0.42)",
                button="rgba(255, 255, 255, 0.10)",
                button_hover="rgba(255, 255, 255, 0.16)",
                button_pressed="rgba(255, 255, 255, 0.22)",
                primary="#F5F5F7",
                primary_hover="#FFFFFF",
                primary_pressed="#D1D1D6",
                primary_text="#1C1C1E",
                focus=focus,
                radius_bar=28,
                radius_ctl=16,
                radius_note=16,
            )
        return BarChrome(
            bg="rgba(255, 255, 255, 236)",
            bg_hover="rgba(245, 245, 247, 246)",
            border="1px solid rgba(0, 0, 0, 0.08)",
            text="#1D1D1F",
            text_muted="rgba(60, 60, 67, 0.62)",
            field="rgba(0, 0, 0, 0.05)",
            placeholder="rgba(60, 60, 67, 0.45)",
            button="rgba(0, 0, 0, 0.05)",
            button_hover="rgba(0, 0, 0, 0.09)",
            button_pressed="rgba(0, 0, 0, 0.14)",
            primary="#1D1D1F",
            primary_hover="#3A3A3C",
            primary_pressed="#000000",
            primary_text="#FFFFFF",
            focus=focus,
            radius_bar=28,
            radius_ctl=16,
            radius_note=16,
        )
    if p.os_style == "windows":
        primary = p.accent if dark else "#0067C0"
        return BarChrome(
            bg=p.bg_surface,
            bg_hover=p.bg_hover,
            border=f"1px solid {p.border}",
            text=p.text_primary,
            text_muted=p.text_muted,
            field=p.bg_input,
            placeholder=p.text_muted,
            button=p.bg_surface_alt,
            button_hover=p.bg_hover,
            button_pressed=p.border,
            primary=primary,
            primary_hover=p.accent_hover if dark else "#005A9E",
            primary_pressed="#004578" if not dark else "#4CC2FF",
            primary_text=p.accent_text_on if dark else "#FFFFFF",
            focus=primary,
            radius_bar=8,
            radius_ctl=6,
            radius_note=8,
        )
    return BarChrome(
        bg=p.bg_surface,
        bg_hover=p.bg_hover,
        border=f"1px solid {p.border}",
        text=p.text_primary,
        text_muted=p.text_muted,
        field=p.bg_input,
        placeholder=p.text_muted,
        button=p.bg_surface_alt,
        button_hover=p.bg_hover,
        button_pressed=p.border,
        primary=p.accent,
        primary_hover=p.accent_hover,
        primary_pressed=p.accent_hover,
        primary_text=p.accent_text_on,
        focus=p.accent,
        radius_bar=12,
        radius_ctl=8,
        radius_note=12,
    )


def category_color(category: str, theme_name: str = "light") -> str:
    table = CATEGORY_COLORS_DARK if theme_name == "dark" else CATEGORY_COLORS_LIGHT
    return table.get(category, "#6E6E73" if theme_name == "light" else "#98989D")


def _rgba(hex_color: str, alpha: float) -> str:
    h = hex_color.lstrip("#")
    r, g, b = int(h[0:2], 16), int(h[2:4], 16), int(h[4:6], 16)
    return f"rgba({r}, {g}, {b}, {int(round(alpha * 255))})"


def build_stylesheet(p: Palette) -> str:
    """Build an OS-native feeling Light/Dark Qt stylesheet with consistent popups."""
    from pathlib import Path

    # Qt stylesheets ignore `opacity`, so disabled states need explicit colours
    dis_text = _rgba(p.text_muted, 0.55)

    ui_dir = Path(__file__).resolve().parent
    chevron_name = "chevron_dark.png" if p.name == "dark" else "chevron_light.png"
    chevron_path = (ui_dir / chevron_name).as_posix()
    win_active_border = f"border-left: 3px solid {p.accent}; padding-left: 8px;" if p.os_style == "windows" else ""
    is_dark = p.name == "dark"
    # Each OS gets its own sidebar material, selection color, and control radius.
    if p.os_style == "macos":
        focus = "#0A84FF" if is_dark else "#007AFF"
        nav_radius = 8
        chip_radius = 8
        cta_radius = 8
        scroll_w = 7
        if is_dark:
            sidebar_bg = "#1C1C1E"
            sidebar_border = "#3A3A3C"
            toggle_bg = "#2C2C2E"
            toggle_border = "#3A3A3C"
            toggle_hover = "#3A3A3C"
            nav_hover = "rgba(255, 255, 255, 0.08)"
            nav_active_bg = "rgba(10, 132, 255, 0.22)"
            nav_active_text = "#FFFFFF"
            nav_inactive_text = "#EBEBF5"
            folders_card_bg = "#2C2C2E"
            folders_card_border = "#3A3A3C"
            folder_active_bg = "rgba(10, 132, 255, 0.18)"
            folder_badge_bg = "#3A3A3C"
            folder_badge_fg = "#EBEBF5"
            profile_bg = "#2C2C2E"
            profile_border = "#3A3A3C"
        else:
            sidebar_bg = "#F5F5F7"
            sidebar_border = "#E5E5EA"
            toggle_bg = "#FFFFFF"
            toggle_border = "#E5E5EA"
            toggle_hover = "#EBEBF0"
            nav_hover = "rgba(0, 0, 0, 0.05)"
            nav_active_bg = "rgba(0, 122, 255, 0.14)"
            nav_active_text = "#007AFF"
            nav_inactive_text = "#3A3A3C"
            folders_card_bg = "#FFFFFF"
            folders_card_border = "#E5E5EA"
            folder_active_bg = "rgba(0, 122, 255, 0.10)"
            folder_badge_bg = "#E5E5EA"
            folder_badge_fg = "#3A3A3C"
            profile_bg = "#FFFFFF"
            profile_border = "#E5E5EA"
    elif p.os_style == "windows":
        focus = p.accent
        nav_radius = 4
        chip_radius = 4
        cta_radius = 4
        scroll_w = 12
        if is_dark:
            sidebar_bg = "#2B2B2B"
            sidebar_border = "#3D3D3D"
            toggle_bg = "#323232"
            toggle_border = "#3D3D3D"
            toggle_hover = "#3A3A3A"
            nav_hover = "#353535"
            nav_active_bg = "#1B3A57"
            nav_active_text = "#FFFFFF"
            nav_inactive_text = "#D6D6D6"
            folders_card_bg = "#323232"
            folders_card_border = "#3D3D3D"
            folder_active_bg = "#1B3A57"
            folder_badge_bg = "#3A3A3A"
            folder_badge_fg = "#D6D6D6"
            profile_bg = "#323232"
            profile_border = "#3D3D3D"
        else:
            sidebar_bg = "#F9F9F9"
            sidebar_border = "#E5E5E5"
            toggle_bg = "#FFFFFF"
            toggle_border = "#E5E5E5"
            toggle_hover = "#F5F5F5"
            nav_hover = "#F0F0F0"
            nav_active_bg = "#EBF3FC"
            nav_active_text = "#0067C0"
            nav_inactive_text = "#1A1A1A"
            folders_card_bg = "#FFFFFF"
            folders_card_border = "#E5E5E5"
            folder_active_bg = "#EBF3FC"
            folder_badge_bg = "#F0F0F0"
            folder_badge_fg = "#5C5C5C"
            profile_bg = "#FFFFFF"
            profile_border = "#E5E5E5"
    else:
        focus = p.accent
        nav_radius = 9
        chip_radius = 9
        cta_radius = 9
        scroll_w = 10
        if is_dark:
            sidebar_bg = "#242424"
            sidebar_border = "#3A3A3A"
            toggle_bg = "#303030"
            toggle_border = "#3A3A3A"
            toggle_hover = "#3A3A3A"
            nav_hover = "#303030"
            nav_active_bg = "#1C3D63"
            nav_active_text = "#FFFFFF"
            nav_inactive_text = "#DEDEDE"
            folders_card_bg = "#2E2E2E"
            folders_card_border = "#3A3A3A"
            folder_active_bg = "#1C3D63"
            folder_badge_bg = "#3A3A3A"
            folder_badge_fg = "#DEDEDE"
            profile_bg = "#2E2E2E"
            profile_border = "#3A3A3A"
        else:
            sidebar_bg = "#EBEBEB"
            sidebar_border = "#D0D0D0"
            toggle_bg = "#FFFFFF"
            toggle_border = "#D0D0D0"
            toggle_hover = "#F6F5F4"
            nav_hover = "#DEDEDE"
            nav_active_bg = "#DCEBFF"
            nav_active_text = "#1A5FB4"
            nav_inactive_text = "#2E3436"
            folders_card_bg = "#FFFFFF"
            folders_card_border = "#D0D0D0"
            folder_active_bg = "#DCEBFF"
            folder_badge_bg = "#DEDEDE"
            folder_badge_fg = "#5E5C64"
            profile_bg = "#FFFFFF"
            profile_border = "#D0D0D0"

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
        background: {sidebar_bg};
        border-right: 1px solid {sidebar_border};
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
        font-size: 10px;
        font-weight: 700;
        letter-spacing: 0.9px;
        padding: 2px 10px;
    }}

    QLabel#SidebarCredits {{
        color: {p.text_muted};
        font-size: 11px;
        font-weight: 500;
        padding: 2px 8px 0px 8px;
        background: transparent;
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
        background-color: {toggle_bg};
        border: 1px solid {toggle_border};
        border-radius: 15px;
        padding: 0px;
        text-align: center;
    }}
    QPushButton#SidebarToggleBtn:hover {{
        background-color: {toggle_hover};
        border-color: {p.accent};
    }}
    QPushButton#SidebarToggleBtn:pressed {{
        background-color: {p.bg_input};
    }}
    QPushButton#SidebarToggleBtn[collapsed="true"] {{
        border-radius: 17px;
    }}

    QPushButton#SidebarAddBtn {{
        background-color: {p.accent};
        color: {p.accent_text_on};
        border: none;
        border-radius: {p.radius_btn}px;
        min-height: 24px;
        max-height: 24px;
        padding: 0px 14px;
        font-size: 11.5px;
        font-weight: 600;
    }}
    QPushButton#SidebarAddBtn:hover {{
        background-color: {p.accent_hover};
        color: {p.accent_text_on};
    }}
    QPushButton#SidebarAddBtn[collapsed="true"] {{
        background-color: {p.accent};
        color: {p.accent_text_on};
        border: none;
        min-width: 40px;
        max-width: 40px;
        min-height: 30px;
        max-height: 30px;
        padding: 0px;
        border-radius: 15px;
        text-align: center;
    }}
    QPushButton#SidebarAddBtn[collapsed="true"]:hover {{
        background-color: {p.accent_hover};
    }}

    /* Responsive 6-state Pill CTA (default, hover, focus, pressed, loading, success) */
    QPushButton#PrimaryActionBtn, QPushButton#PillActionBtn {{
        background-color: {p.accent};
        color: {p.accent_text_on};
        border: 1px solid {p.accent};
        border-radius: {cta_radius}px;
        min-height: 36px;
        max-height: 46px;
        padding: 0px 20px;
        font-size: 13px;
        font-weight: 600;
    }}
    QPushButton#PrimaryActionBtn:hover, QPushButton#PillActionBtn:hover,
    QPushButton#PrimaryActionBtn[uiState="hover"], QPushButton#PillActionBtn[uiState="hover"] {{
        background-color: {"#2C354A" if is_dark else "#E3E9F2"};
        color: {"#FFFFFF" if is_dark else "#0F172A"};
        border: 1px solid {"#5A6884" if is_dark else "#FFFFFF"};
    }}
    QPushButton#PrimaryActionBtn:focus, QPushButton#PillActionBtn:focus,
    QPushButton#PrimaryActionBtn[uiState="focus"], QPushButton#PillActionBtn[uiState="focus"] {{
        background-color: {"#5674F4" if is_dark else "#84A0FF"};
        color: {"#FFFFFF" if is_dark else "#0F172A"};
        border: 1.5px solid {"#839FFF" if is_dark else "#6889FF"};
        outline: none;
    }}
    QPushButton#PrimaryActionBtn:pressed, QPushButton#PillActionBtn:pressed,
    QPushButton#PrimaryActionBtn[uiState="pressed"], QPushButton#PillActionBtn[uiState="pressed"] {{
        background-color: {"#151D2B" if is_dark else "#FFFFFF"};
        color: {"#F8FAFC" if is_dark else "#111827"};
        border: 1.5px solid {"#6088FF" if is_dark else "#3B66F5"};
    }}
    QPushButton#PrimaryActionBtn[uiState="loading"], QPushButton#PillActionBtn[uiState="loading"] {{
        background-color: #1FBFA8;
        color: #FFFFFF;
        border: 1px solid #18A994;
    }}
    QPushButton#PrimaryActionBtn[uiState="success"], QPushButton#PillActionBtn[uiState="success"] {{
        background-color: {"#192534" if is_dark else "#FFFFFF"};
        color: {"#F8FAFC" if is_dark else "#0F172A"};
        border: 1px solid {"#34D399" if is_dark else "#A7F3D0"};
    }}
    QPushButton#PrimaryActionBtn:disabled, QPushButton#PillActionBtn:disabled,
    QPushButton#PrimaryActionBtn[uiState="disabled"], QPushButton#PillActionBtn[uiState="disabled"] {{
        background-color: {"#181E29" if is_dark else "#DCE2EA"};
        color: {"#64748B" if is_dark else "#94A3B8"};
        border: 1px solid {"#252D3D" if is_dark else "#CFD7E2"};
    }}
    QPushButton#PrimaryActionBtn[compact="true"], QPushButton#PillActionBtn[compact="true"] {{
        padding: 0px 14px;
        font-size: 12.5px;
    }}
    QPushButton#PrimaryActionBtn[collapsed="true"], QPushButton#PillActionBtn[collapsed="true"] {{
        min-width: 40px;
        max-width: 40px;
        min-height: 40px;
        max-height: 40px;
        padding: 0px;
        border-radius: 20px;
    }}

    /* OS-Adaptive Editorial Navigation Items */
    QPushButton#NavBtn {{
        text-align: left;
        padding: 0px 10px;
        min-height: 36px;
        max-height: 36px;
        border-radius: {nav_radius}px;
        border: none;
        background-color: transparent;
        color: {nav_inactive_text};
        font-size: 13px;
        font-weight: 500;
    }}
    QPushButton#NavBtn:hover {{
        background-color: {nav_hover};
        color: {nav_active_text};
    }}
    QPushButton#NavBtn:pressed {{
        background-color: {p.bg_input};
    }}
    QPushButton#NavBtn[active="true"] {{
        background-color: {nav_active_bg};
        color: {nav_active_text};
        font-weight: 700;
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
        border-radius: 12px;
    }}
    QPushButton#NavBtn[collapsed="true"][active="true"] {{
        border: none;
        padding: 0px;
    }}

    /* Settings section list: rest, hover, pressed, selected, keyboard focus, disabled */
    QPushButton#SubTabBtn {{
        text-align: left;
        padding: 0px 12px;
        min-height: 34px;
        max-height: 34px;
        border: 1px solid transparent;
        border-radius: {p.radius_nav}px;
        background-color: transparent;
        color: {p.text_secondary};
        font-size: 13px;
        font-weight: 500;
    }}
    QPushButton#SubTabBtn:hover {{
        background-color: {p.bg_hover};
        color: {p.text_primary};
    }}
    QPushButton#SubTabBtn:pressed {{
        background-color: {p.bg_input};
        color: {p.text_primary};
    }}
    QPushButton#SubTabBtn[active="true"] {{
        background-color: {p.bg_pill_active};
        color: {p.text_pill_active};
        font-weight: 600;
        {win_active_border}
    }}
    QPushButton#SubTabBtn[active="true"]:hover {{
        background-color: {p.bg_pill_active};
        color: {p.text_pill_active};
    }}
    QPushButton#SubTabBtn:focus {{
        border: 1px solid {p.text_pill_active};
    }}
    QPushButton#SubTabBtn:disabled {{
        background-color: transparent;
        color: {p.text_muted};
    }}

    /* Elevated Rounded Folders Card (Light white card / Dark slate card) */
    QWidget#SidebarFoldersCard {{
        background-color: {folders_card_bg};
        border: 1px solid {folders_card_border};
        border-radius: 16px;
    }}
    QWidget#SidebarFoldersCard[collapsed="true"] {{
        border: 1px solid {folders_card_border};
        border-radius: 20px;
    }}

    /* Watched Folder Scope Rows inside the elevated card */
    QPushButton#FolderNavBtn {{
        text-align: left;
        padding: 0px 8px;
        min-height: 34px;
        max-height: 34px;
        border-radius: 10px;
        border: 1px solid transparent;
        background-color: transparent;
    }}
    QPushButton#FolderNavBtn:hover {{
        background-color: {nav_hover};
    }}
    QPushButton#FolderNavBtn:pressed {{
        background-color: {p.bg_input};
    }}
    QPushButton#FolderNavBtn[active="true"] {{
        background-color: {folder_active_bg};
        border: 1px solid {folders_card_border};
    }}
    QPushButton#FolderNavBtn[collapsed="true"] {{
        border: none;
        min-width: 40px;
        max-width: 40px;
        min-height: 34px;
        max-height: 34px;
        padding: 0px;
        border-radius: 12px;
        text-align: center;
    }}
    QLabel#FolderNavLabel {{
        color: {nav_inactive_text};
        font-size: 12.5px;
        font-weight: 500;
        background: transparent;
    }}
    QLabel#FolderNavLabel[active="true"] {{
        color: {nav_active_text};
        font-weight: 600;
    }}
    QLabel#FolderCountBadge {{
        background-color: {folder_badge_bg};
        color: {folder_badge_fg};
        border-radius: 9px;
        min-width: 18px;
        padding: 1px 6px;
        font-size: 11px;
        font-weight: 600;
    }}
    QLabel#FolderCountBadge[active="true"] {{
        background-color: {p.accent};
        color: {p.accent_text_on};
    }}
    QLabel#NavCountBadge {{
        background-color: {p.accent};
        color: {p.accent_text_on};
        border-radius: 10px;
        min-width: 20px;
        min-height: 20px;
        padding: 0px 6px;
        font-size: 11px;
        font-weight: 700;
    }}
    QLabel#NavCountBadge[active="true"] {{
        background-color: {p.accent};
        color: {p.accent_text_on};
    }}

    /* Sidebar Profile Footer */
    QPushButton#SidebarProfileBtn {{
        text-align: left;
        padding: 0px 10px;
        min-height: 40px;
        max-height: 40px;
        border-radius: 12px;
        border: 1px solid {profile_border};
        background-color: {profile_bg};
        color: {p.text_primary};
        font-size: 13px;
        font-weight: 600;
    }}
    QPushButton#SidebarProfileBtn:hover {{
        background-color: {p.bg_hover};
        border-color: {p.border};
    }}
    QPushButton#SidebarProfileBtn[collapsed="true"] {{
        min-width: 40px;
        max-width: 40px;
        min-height: 40px;
        max-height: 40px;
        padding: 0px;
        border-radius: 20px;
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
        background-color: {focus};
    }}
    QPushButton#PrimaryBtn:disabled {{
        background-color: {p.bg_input};
        color: {dis_text};
        border-color: transparent;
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
    QPushButton#TextBtn:disabled {{
        background: transparent;
        color: {dis_text};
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
    QPushButton#OutlinedBtn:disabled {{
        background-color: transparent;
        border-color: {p.border_subtle};
        color: {dis_text};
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
        border-radius: {chip_radius}px;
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
        border: 1px solid {focus};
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
        border: 1.5px solid {focus};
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
        background-color: {"#2C2C2E" if p.os_style == "macos" else ("#2B2B2B" if p.os_style == "windows" else "#303030")};
        color: #FFFFFF;
        border: 1px solid {"#3A3A3C" if p.os_style == "macos" else p.border};
        border-radius: {4 if p.os_style == "windows" else 6}px;
        padding: 5px 9px;
        font-size: 12px;
        font-family: {p.font_family};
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
        background-color: {focus};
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
        width: {scroll_w}px;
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
