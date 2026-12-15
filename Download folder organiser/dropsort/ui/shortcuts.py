"""Keyboard shortcuts, defined once and adapted to each OS.

Qt already maps ``Ctrl`` to the Command key on macOS, so ``"Ctrl+O"`` means
Cmd+O on a Mac and Ctrl+O on Windows/Linux. ``Meta`` must NOT be used for
cross-platform shortcuts: it is the Control key on macOS and the Windows/Super
key elsewhere.

Labels shown to the user are generated from the same table, so a Mac shows
``⌘O`` and Windows/Linux show ``Ctrl+O``.
"""

from __future__ import annotations

from typing import Dict, List, Optional, Tuple

from PySide6.QtGui import QKeySequence

from dropsort.platform_utils import get_os_name

# action id -> (macOS keys, Windows keys, Linux keys). The first key is the one shown in labels.
_TABLE: Dict[str, Tuple[List[str], List[str], List[str]]] = {
    "settings": (["Ctrl+,"], ["Ctrl+,"], ["Ctrl+,"]),
    "organize": (["Ctrl+O"], ["Ctrl+O"], ["Ctrl+O"]),
    "check_folders": (["Ctrl+R"], ["F5", "Ctrl+R"], ["F5", "Ctrl+R"]),
    "open_folder": (["Ctrl+Shift+O"], ["Ctrl+Shift+O"], ["Ctrl+Shift+O"]),
    "close_window": (["Ctrl+W"], ["Ctrl+W"], ["Ctrl+W"]),
    "undo": (["Ctrl+Z"], ["Ctrl+Z"], ["Ctrl+Z"]),
    "undo_file": (["Ctrl+Alt+Z"], ["Ctrl+Alt+Z"], ["Ctrl+Alt+Z"]),
    "undo_batch": (["Ctrl+Shift+Z"], ["Ctrl+Shift+Z"], ["Ctrl+Shift+Z"]),
    "find": (["Ctrl+F"], ["Ctrl+F"], ["Ctrl+F"]),
    "toggle_sidebar": (["Ctrl+\\"], ["Ctrl+\\"], ["Ctrl+\\"]),
    "toggle_theme": (["Ctrl+Shift+D"], ["Ctrl+Shift+D"], ["Ctrl+Shift+D"]),
    # Cmd+M / Cmd+Y are macOS conventions with no Windows/Linux equivalent
    # (Ctrl+Y means Redo there), so they're Mac-only.
    "minimize": (["Ctrl+M"], [], []),
    "preview": (["Ctrl+Y"], [], []),
    "quit": (["Ctrl+Q"], [], ["Ctrl+Q"]),
}
for _i in range(1, 7):
    _TABLE[f"page_{_i}"] = ([f"Ctrl+{_i}"], [f"Ctrl+{_i}"], [f"Ctrl+{_i}"])

_OS_INDEX = {"macos": 0, "windows": 1}


def _os_index(os_name: Optional[str]) -> int:
    return _OS_INDEX.get(os_name or get_os_name(), 2)


def key_sequences(action: str, os_name: Optional[str] = None) -> List[QKeySequence]:
    """All key sequences bound to ``action`` on this OS (empty if none)."""
    specs = _TABLE[action][_os_index(os_name)]
    return [QKeySequence(s) for s in specs]


def shortcut_label(action: str, os_name: Optional[str] = None) -> str:
    """Human label for the primary shortcut: ``⌘O`` on macOS, ``Ctrl+O`` elsewhere."""
    specs = _TABLE[action][_os_index(os_name)]
    if not specs:
        return ""
    spec = specs[0]
    if _os_index(os_name) != 0:
        return spec
    # Built by hand (not QKeySequence.NativeText) so it's right when rendering for another OS.
    symbols = {"Ctrl": "⌘", "Shift": "⇧", "Alt": "⌥", "Meta": "⌃"}
    parts = spec.split("+")
    order = ["Meta", "Alt", "Shift", "Ctrl"]  # Apple order: ⌃⌥⇧⌘
    mods = sorted(parts[:-1], key=order.index)
    return "".join(symbols[m] for m in mods) + parts[-1]


def preview_key_label(os_name: Optional[str] = None) -> str:
    """Space previews the selected file; on a Mac that's Quick Look."""
    return "Space  Quick Look" if _os_index(os_name) == 0 else "Space  Preview file"


def shortcuts_summary(os_name: Optional[str] = None) -> str:
    """One-line summary for the Settings page."""
    items = [
        (shortcut_label("organize", os_name), "Organize now"),
        (shortcut_label("find", os_name), "Search filenames & PDF contents"),
        (shortcut_label("undo", os_name), "Undo last action"),
        (shortcut_label("check_folders", os_name), "Check folders"),
        (shortcut_label("toggle_sidebar", os_name), "Toggle sidebar"),
        (shortcut_label("page_1", os_name)[:-1] + "1–6", "Switch views"),
    ]
    text = "   •   ".join(f"{k}  {v}" for k, v in items)
    return f"{text}   •   {preview_key_label(os_name)}"
