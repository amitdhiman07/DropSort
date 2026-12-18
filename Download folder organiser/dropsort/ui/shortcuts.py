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
    "activate_agent": (["Ctrl+Shift+Space"], ["Ctrl+Shift+Space"], ["Ctrl+Shift+Space"]),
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


SHORTCUT_DESCRIPTIONS: Dict[str, str] = {
    "organize": "Organize all folders now",
    "check_folders": "Check folders now",
    "open_folder": "Open active folder",
    "undo": "Undo last action",
    "undo_file": "Undo last file only",
    "undo_batch": "Undo last batch",
    "find": "Focus global search",
    "toggle_sidebar": "Toggle sidebar",
    "toggle_theme": "Toggle Light / Dark theme",
    "activate_agent": "Activate Floating Folder Agent",
    "settings": "Open Settings",
    "close_window": "Close window (keep running if tray active)",
    "quit": "Quit DropSort",
}
for _pi in range(1, 7):
    _page_names = ("Home", "Review & Organize", "History", "Analytics", "Rules", "Settings")
    SHORTCUT_DESCRIPTIONS[f"page_{_pi}"] = f"Switch to {_page_names[_pi - 1]}"


_OS_RESERVED_SPECS: Dict[int, set[str]] = {
    0: {"Ctrl+Q", "Ctrl+W", "Ctrl+C", "Ctrl+V", "Ctrl+X", "Ctrl+A", "Ctrl+H"},
    1: {"Alt+F4", "Ctrl+C", "Ctrl+V", "Ctrl+X", "Ctrl+A"},
    2: {"Ctrl+Q", "Ctrl+C", "Ctrl+V", "Ctrl+X", "Ctrl+A"},
}


def normalize_shortcut_spec(spec: str) -> str:
    """Normalize a key sequence string into canonical Qt portable form (e.g. 'Ctrl+O')."""
    raw = str(spec or "").strip()
    if not raw:
        return ""
    # Allow user to write 'Cmd+O' on macOS or 'Command+O' -> Qt 'Ctrl+O'
    cleaned = raw.replace("Command+", "Ctrl+").replace("Cmd+", "Ctrl+")
    seq = QKeySequence(cleaned)
    return seq.toString(QKeySequence.SequenceFormat.PortableText).strip()


def format_shortcut_for_os(spec: str, os_name: Optional[str] = None) -> str:
    """Render a normalized shortcut spec in native OS notation ('⌘O' on macOS, 'Ctrl+O' elsewhere)."""
    norm = normalize_shortcut_spec(spec)
    if not norm:
        return ""
    if _os_index(os_name) != 0:
        return norm
    symbols = {"Ctrl": "⌘", "Shift": "⇧", "Alt": "⌥", "Meta": "⌃"}
    parts = norm.split("+")
    order = ["Meta", "Alt", "Shift", "Ctrl"]
    mods = [p for p in parts[:-1] if p in symbols]
    if len(mods) != len(parts) - 1:
        return norm
    mods_sorted = sorted(mods, key=order.index)
    return "".join(symbols[m] for m in mods_sorted) + parts[-1]


def effective_shortcut_specs(
    action: str,
    custom_shortcuts: Optional[Dict[str, str]] = None,
    os_name: Optional[str] = None,
) -> List[str]:
    """Return active key specs for ``action`` taking validated custom overrides into account."""
    custom_val = (custom_shortcuts or {}).get(action, "")
    norm = normalize_shortcut_spec(custom_val)
    if norm:
        return [norm]
    return list(_TABLE.get(action, ([], [], []))[ _os_index(os_name) ])


def detect_shortcut_conflicts(
    custom_shortcuts: Optional[Dict[str, str]] = None,
    os_name: Optional[str] = None,
) -> List[Dict[str, str]]:
    """Detect collisions across DropSort actions and OS-reserved shortcuts (SVAL-41)."""
    idx = _os_index(os_name)
    reserved = _OS_RESERVED_SPECS.get(idx, set())
    used: Dict[str, str] = {}
    conflicts: List[Dict[str, str]] = []
    overrides = custom_shortcuts or {}

    for action in sorted(_TABLE.keys()):
        specs = effective_shortcut_specs(action, custom_shortcuts=overrides, os_name=os_name)
        for sp in specs:
            norm = normalize_shortcut_spec(sp)
            if not norm:
                continue
            if action in overrides and norm in reserved and action not in ("quit", "close_window"):
                conflicts.append({"action": action, "spec": norm, "conflict_with": "OS Reserved Shortcut"})
            if norm in used:
                conflicts.append({"action": action, "spec": norm, "conflict_with": used[norm]})
            else:
                used[norm] = action
    return conflicts
