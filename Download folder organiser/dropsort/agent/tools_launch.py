"""Open apps, places, URLs, and paths on this computer — locally, no shell injection.

Sunny can launch what you name; it does not run arbitrary terminal commands.
"""

from __future__ import annotations

import ctypes
import os
import re
import subprocess
import sys
import time
from pathlib import Path
from typing import Any, Dict, List, Optional, Tuple

from dropsort.agent.rules_nlu import APP_NAMES, AgentIntent, normalize
from dropsort.agent.tools import ToolResult, ToolSpec
from dropsort.platform_utils import open_file, reveal_in_file_manager


TOOL_SPECS_LAUNCH = {
    s.name: s
    for s in (
        ToolSpec(
            "launch_thing",
            "Open an application, a common folder (Downloads/Desktop/…), a URL, or a path on this computer.",
            {
                "target": {"type": "string", "description": "App name, place, URL, or path"},
                "kind": {"type": "string", "enum": ["app", "place", "url", "path", "auto"]},
            },
            ("target",),
        ),
        ToolSpec(
            "close_thing",
            "Quit / close an application on this computer (e.g. Chrome, Slack).",
            {
                "target": {"type": "string", "description": "App name to quit"},
            },
            ("target",),
        ),
        ToolSpec(
            "minimize_thing",
            "Minimize an application window. Use this for the app in front, or a named app such as Chrome.",
            {
                "target": {"type": "string", "description": "App name, or this for the app in front"},
            },
            ("target",),
        ),
        ToolSpec(
            "maximize_thing",
            "Maximize an application window so it fills the screen. Use this for the app in front, or a named app such as Terminal.",
            {
                "target": {"type": "string", "description": "App name, or this for the app in front"},
            },
            ("target",),
        ),
    )
}

# Never quit these via voice/command — too easy to brick the session or the desktop.
_CLOSE_BLOCKED = frozenset(
    {
        "finder",
        "dropsort",
        "drop sort",
        "loginwindow",
        "windowserver",
        "dock",
        "systemui server",
        "systemuiserver",
    }
)

# Friendly aliases → real app bundle names (macOS) / exe names.
# Close and open both use this map + a live scan of /Applications.
_APP_ALIASES: Dict[str, str] = {
    **{k: v for k, v in APP_NAMES.items()},
    "google chrome": "Google Chrome",
    "chrome": "Google Chrome",
    "brave": "Brave Browser",
    "brave browser": "Brave Browser",
    "edge": "Microsoft Edge",
    "microsoft edge": "Microsoft Edge",
    "safari": "Safari",
    "firefox": "Firefox",
    "browser": "Google Chrome",
    "spotify": "Spotify",
    "slack": "Slack",
    "discord": "Discord",
    "zoom": "zoom.us",
    "teams": "Microsoft Teams",
    "microsoft teams": "Microsoft Teams",
    "outlook": "Microsoft Outlook",
    "microsoft outlook": "Microsoft Outlook",
    "mail": "Mail",
    "messages": "Messages",
    "facetime": "FaceTime",
    "music": "Music",
    "tv": "TV",
    "podcasts": "Podcasts",
    "maps": "Maps",
    "weather": "Weather",
    "calculator": "Calculator",
    "calendar": "Calendar",
    "reminders": "Reminders",
    "notes": "Notes",
    "terminal": "Terminal",
    "iterm": "iTerm",
    "iterm2": "iTerm",
    "activity monitor": "Activity Monitor",
    "system settings": "System Settings",
    "system preferences": "System Settings",
    "settings": "System Settings",
    "app store": "App Store",
    "xcode": "Xcode",
    "figma": "Figma",
    "notion": "Notion",
    "obsidian": "Obsidian",
    "cursor": "Cursor",
    "claude": "Claude",
    "docker": "Docker",
    "docker desktop": "Docker",
    "ollama": "Ollama",
    "lm studio": "LM Studio",
    "pgadmin": "pgAdmin 4",
    "pg admin": "pgAdmin 4",
    "tailscale": "Tailscale",
    "imovie": "iMovie",
    "garageband": "GarageBand",
    "grok": "Grok",
    "grok build": "Grok",
    "chatgpt": "ChatGPT",
    "whatsapp": "WhatsApp",
    "telegram": "Telegram",
    "signal": "Signal",
    "photoshop": "Adobe Photoshop",
    "illustrator": "Adobe Illustrator",
    "finder": "Finder",
    "preview": "Preview",
    "photos": "Photos",
    "antigravity": "Antigravity IDE",
    "anti gravity": "Antigravity IDE",
    "antigravity ide": "Antigravity IDE",
    "vscode": "Visual Studio Code",
    "vs code": "Visual Studio Code",
    "visual studio code": "Visual Studio Code",
    "code": "Visual Studio Code",
}

_PLACES: Dict[str, str] = {
    "downloads": "~/Downloads",
    "download": "~/Downloads",
    "desktop": "~/Desktop",
    "documents": "~/Documents",
    "docs": "~/Documents",
    "home": "~",
    "home folder": "~",
    "applications": "/Applications",
    "apps": "/Applications",
    "movies": "~/Movies",
    "music": "~/Music",
    "pictures": "~/Pictures",
    "trash": "~/.Trash",
    "bin": "~/.Trash",
}

_BLOCKED = re.compile(r"[;|&`$<>\n\r]|&&|\|\|")
_URL = re.compile(r"^(https?://\S+|www\.\S+)$", re.I)


def _safe_name(text: str) -> bool:
    t = (text or "").strip()
    return bool(t) and not _BLOCKED.search(t) and len(t) < 200


_APP_SCAN_TS = 0.0
_APP_SCAN_CACHE: Dict[str, Path] = {}


def _installed_app_paths() -> Dict[str, Path]:
    """Map lowercased app stem → full .app path under /Applications (macOS). Rescan every 60s."""
    global _APP_SCAN_TS, _APP_SCAN_CACHE
    import time

    now = time.time()
    if _APP_SCAN_CACHE and (now - _APP_SCAN_TS) < 60:
        return _APP_SCAN_CACHE
    found: Dict[str, Path] = {}
    if sys.platform != "darwin":
        _APP_SCAN_CACHE, _APP_SCAN_TS = found, now
        return found
    roots = [Path("/Applications"), Path.home() / "Applications"]
    for root in roots:
        try:
            for p in root.iterdir():
                if p.suffix == ".app" and p.is_dir():
                    found[p.stem.lower()] = p
        except OSError:
            continue
    _APP_SCAN_CACHE, _APP_SCAN_TS = found, now
    return found


def _app_path_for(name: str) -> Optional[Path]:
    """Resolve a display name or alias to an on-disk .app bundle."""
    key = normalize(name).strip()
    key = re.sub(r"^(?:the\s+|my\s+)", "", key)
    key = re.sub(r"\s+(?:app|application)$", "", key).strip()
    if not key:
        return None
    installed = _installed_app_paths()
    # Alias → real stem
    alias = _APP_ALIASES.get(key)
    candidates = [key]
    if alias:
        candidates.append(normalize(alias))
        candidates.append(alias.lower())
    titled = " ".join(w.capitalize() for w in key.split())
    candidates.extend([titled.lower(), titled])
    # Prefer Antigravity IDE over plain Antigravity when user says "antigravity"
    if key in ("antigravity", "anti gravity") and "antigravity ide" in installed:
        return installed["antigravity ide"]
    for c in candidates:
        c = c.strip().lower()
        if c in installed:
            return installed[c]
    # Fuzzy: "chrome" → "google chrome", "brave" → "brave browser"
    hits = [p for k, p in installed.items() if key in k or k.startswith(key)]
    if len(hits) == 1:
        return hits[0]
    # Prefer longer / more specific name (IDE over plain)
    if hits:
        hits.sort(key=lambda p: (-len(p.stem), p.stem.lower()))
        return hits[0]
    return None


def resolve_place(name: str) -> Optional[Path]:
    key = normalize(name).strip()
    key = re.sub(r"^(?:the\s+|my\s+)", "", key)
    key = re.sub(r"\s+(?:folder|directory)$", "", key).strip()
    rel = _PLACES.get(key)
    if not rel:
        return None
    return Path(os.path.expanduser(rel)).resolve()


def suggest_app_names(name: str, limit: int = 2) -> List[str]:
    """Close installed app names for a misspelling such as 'doker'. Empty when the name already matches."""
    import difflib

    key = normalize(name).strip()
    key = re.sub(r"^(?:the\s+|my\s+)", "", key)
    key = re.sub(r"\s+(?:app|application)$", "", key).strip().lower()
    if not key or _app_path_for(key) is not None:
        return []
    installed = _installed_app_paths()
    scored: List[Tuple[float, str]] = []
    for stem, path in installed.items():
        choices = {stem}
        words = stem.split()
        if len(words) > 1:
            choices.add(words[-1])
        score = max(difflib.SequenceMatcher(None, key, choice).ratio() for choice in choices)
        if score >= 0.78:
            scored.append((score, path.stem))
    scored.sort(key=lambda item: (-item[0], item[1].lower()))
    out: List[str] = []
    for _score, stem in scored:
        if stem not in out:
            out.append(stem)
        if len(out) >= limit:
            break
    if len(scored) >= 2 and scored[0][0] - scored[1][0] >= 0.08:
        return out[:1]
    return out


def resolve_app(name: str) -> Optional[str]:
    path = _app_path_for(name)
    if path is not None:
        return path.stem
    key = normalize(name).strip()
    key = re.sub(r"^(?:the\s+|my\s+)", "", key)
    key = re.sub(r"\s+(?:app|application)$", "", key).strip()
    if key in _APP_ALIASES:
        return _APP_ALIASES[key]
    if key in ("system settings", "settings", "system preferences"):
        return "System Settings"
    if not key or not _safe_name(key):
        return None
    return " ".join(w.capitalize() for w in key.split()) if sys.platform == "darwin" else None


def _repair_url(text: str) -> str:
    """Rebuild a URL after normalize() strips ':' (https://x → https //x)."""
    t = (text or "").strip()
    m = re.match(r"^(https?)\s*//\s*(\S+)$", t, re.I)
    if m:
        return f"{m.group(1).lower()}://{m.group(2)}"
    m = re.match(r"^(www\s*\.\s*\S+)$", t, re.I)
    if m:
        return re.sub(r"\s+", "", m.group(1))
    return t


def _resolve_close_target(name: str) -> Optional[str]:
    """Map a spoken app name to a quit-able bundle stem (any installed app, not only Chrome)."""
    part = (name or "").strip()
    part = re.sub(r"^(?:close|quit|kill|exit|stop|force quit|the|my)\s+", "", part, flags=re.I).strip()
    part = re.sub(r"\s+(?:app|application)$", "", part, flags=re.I).strip()
    if not part or not _safe_name(part):
        return None
    path = _app_path_for(part)
    if path is not None:
        return path.stem
    app = resolve_app(part)
    return app if app else None


_THIS_APP = frozenset({
    "this",
    "this app",
    "that",
    "that app",
    "it",
    "the app",
    "the window",
    "this window",
    "front",
    "the front app",
    "the front window",
})


def parse_minimize(cmd: str, raw: str = "") -> Optional[AgentIntent]:
    """Parse 'minimize this app' or 'minimize Chrome'. Combined requests stay for the planner."""
    c = (cmd or "").strip() or (raw or "").strip()
    if not c or re.search(r"\b(?:and|then|after that)\b", c, re.I):
        return None
    m = re.match(
        r"^(?:please\s+)?(?:minimize|minimise)\s+(?:the\s+|my\s+)?(?P<app>.+?)(?:\s+please)?$",
        c,
        re.I,
    )
    if not m:
        return None
    target = m.group("app").strip()
    target = re.sub(r"\s+(?:app|application|window)$", "", target, flags=re.I).strip()
    if not target:
        return None
    if target.lower() in _THIS_APP or m.group("app").strip().lower() in _THIS_APP:
        return AgentIntent("minimize_thing", args={"target": "this", "said": target})
    if re.search(r"\b(?:agent|dropsort|drop sort|sunny|panel|chat)\b", target, re.I):
        return None
    resolved = resolve_app(target) or _resolve_close_target(target)
    if not resolved:
        return None
    return AgentIntent("minimize_thing", args={"target": resolved, "said": target})


def parse_maximize(cmd: str, raw: str = "") -> Optional[AgentIntent]:
    """Parse 'maximize Terminal', 'maximize the screen of Terminal', or 'make Terminal full screen'."""
    c = (cmd or "").strip() or (raw or "").strip()
    if not c or re.search(r"\b(?:and|then|after that)\b", c, re.I):
        return None
    m = re.match(
        r"^(?:please\s+)?(?:maximize|maximise)"
        r"(?:\s+the)?(?:\s+screen)?(?:\s+of)?(?:\s+the)?"
        r"(?:\s+(?P<app>.+?))?$",
        c,
        re.I,
    ) or re.match(
        r"^(?:please\s+)?(?:make\s+)?(?P<app>.+?)\s+full\s*screen$",
        c,
        re.I,
    ) or re.match(
        r"^(?:please\s+)?full\s*screen\s+(?P<app>.+)$",
        c,
        re.I,
    )
    if not m:
        return None
    target = (m.groupdict().get("app") or "").strip()
    target = re.sub(r"\s+(?:app|application|window|screen)$", "", target, flags=re.I).strip()
    if not target or target.lower() in _THIS_APP or target.lower() in {"screen", "the screen"}:
        return AgentIntent("maximize_thing", args={"target": "this", "said": target or "this"})
    if re.search(r"\b(?:agent|dropsort|drop sort|sunny|panel|chat)\b", target, re.I):
        return None
    # "make the readme shorter" and other edits are not a window maximize.
    if re.search(r"\b(?:shorter|longer|clearer|formal)\b", target, re.I):
        return None
    resolved = resolve_app(target) or _resolve_close_target(target)
    if not resolved:
        return None
    return AgentIntent("maximize_thing", args={"target": resolved, "said": target})


def parse_close(cmd: str, raw: str = "") -> Optional[AgentIntent]:
    """Parse 'close Chrome', 'quit Slack', 'force quit Cursor', 'close Safari and Terminal'."""
    c = (cmd or "").strip()
    if not c:
        c = (raw or "").strip()
    if not c:
        return None

    m = re.match(
        r"^(?:force\s+quit|close|quit|kill|exit|stop|shut(?:\s+down)?)\s+(?:the\s+|my\s+)?"
        r"(?P<app>.+?)(?:\s+app|\s+application)?(?:\s+please)?$",
        c,
        re.I,
    )
    if not m:
        return None
    target = m.group("app").strip()
    # Don't steal agent UI closes / file closes
    if re.search(
        r"\b(?:agent|dropsort|drop sort|window|chat|panel|folder|dialog|tab|"
        r"file|document|invoice|this|that|it|them)\b",
        target,
        re.I,
    ):
        return None
    if re.fullmatch(r"agent|dropsort|drop sort", target, re.I):
        return None

    parts = [p.strip() for p in re.split(r"\s+and\s+|\s*&\s*", target) if p.strip()]
    if len(parts) >= 2:
        apps: List[str] = []
        for part in parts:
            resolved = _resolve_close_target(part)
            if not resolved:
                return None
            apps.append(resolved)
        return AgentIntent("close_thing", args={"target": apps[0], "targets": apps, "said": target})

    resolved = _resolve_close_target(target)
    if resolved:
        return AgentIntent("close_thing", args={"target": resolved, "said": target})
    # Still try short unknown names — AppleScript / open -a style quit is forgiving
    if len(target.split()) <= 5 and _safe_name(target):
        titled = " ".join(w.capitalize() for w in target.split())
        return AgentIntent("close_thing", args={"target": titled, "said": target})
    return None


def parse_launch(cmd: str, raw: str = "") -> Optional[AgentIntent]:
    """Parse 'open Chrome', 'launch Slack', 'open Downloads', 'open https://…'."""
    c = (cmd or "").strip()
    raw_l = (raw or "").strip()
    if not c and not raw_l:
        return None

    # Prefer raw text for URLs (normalize eats ':')
    for source in (raw_l, c):
        m = re.match(r"^(?:open|launch|go to|visit|browse)\s+(?P<url>https?://\S+|www\.\S+)$", source, re.I)
        if m:
            return AgentIntent("launch_thing", args={"target": m.group("url"), "kind": "url"})
        if _URL.match(source):
            return AgentIntent("launch_thing", args={"target": source, "kind": "url"})
        # Normalized form: "open https //example.com"
        m = re.match(r"^(?:open|launch|go to|visit|browse)\s+(?P<url>https?\s*//\s*\S+|www\s*\.\s*\S+)$", source, re.I)
        if m:
            return AgentIntent("launch_thing", args={"target": _repair_url(m.group("url")), "kind": "url"})

    if not c:
        return None

    # Places
    m = re.match(
        r"^(?:open|show|launch|go to|take me to)\s+(?:the\s+|my\s+)?"
        r"(?P<place>downloads?|desktop|documents|docs|home(?: folder)?|applications|apps|"
        r"movies|music|pictures|trash|bin)"
        r"(?:\s+folder)?$",
        c,
        re.I,
    )
    if m:
        return AgentIntent("launch_thing", args={"target": m.group("place"), "kind": "place"})

    # Explicit app phrasing
    m = re.match(
        r"^(?:open|launch|start|quit up|bring up)\s+(?:the\s+|my\s+)?"
        r"(?P<app>.+?)(?:\s+app|\s+application)?$",
        c,
        re.I,
    )
    if m:
        target = m.group("app").strip()
        # Don't steal file opens: "open the stripe invoice", "open it", "open last pdf"
        if re.search(
            r"\b(?:invoice|receipt|pdf|file|image|photo|screenshot|recording|doc|document|"
            r"spreadsheet|folder|directory|it|that|this|them|last|latest|newest|recent|"
            r"second|third|first|one|result)\b",
            target,
            re.I,
        ):
            return None
        # Multi-step browser flows ("chrome then youtube") handled by tools_browse
        if re.search(r"\b(?:then|youtube|yt)\b", target, re.I):
            return None
        if re.search(r"\s+(?:in|with|using)\s+", target, re.I):
            return None
        # Path-like
        if target.startswith(("~/", "/", "./")) or re.match(r"^[a-z]:\\", target, re.I):
            return AgentIntent("launch_thing", args={"target": target, "kind": "path"})

        # Several apps: "antigravity and vscode", "chrome and slack"
        parts = [p.strip() for p in re.split(r"\s+and\s+|\s*&\s*", target) if p.strip()]
        if len(parts) >= 2:
            apps: List[str] = []
            for part in parts:
                part = re.sub(r"^(?:open|launch|start|the|my)\s+", "", part, flags=re.I).strip()
                part = re.sub(r"\s+(?:app|application)$", "", part, flags=re.I).strip()
                path = _app_path_for(part)
                if path is None:
                    return None
                apps.append(path.stem)
            return AgentIntent(
                "launch_thing",
                args={"target": apps[0], "targets": apps, "kind": "apps", "said": target},
            )

        path = _app_path_for(target)
        if path is not None:
            return AgentIntent("launch_thing", args={"target": path.stem, "kind": "app", "said": target})
        app = resolve_app(target)
        if app:
            return AgentIntent("launch_thing", args={"target": app, "kind": "app", "said": target})
        # Unknown short name → still try as app (macOS open -a is forgiving)
        if len(target.split()) <= 4 and _safe_name(target):
            return AgentIntent("launch_thing", args={"target": target, "kind": "app", "said": target})

    return None


def _open_url(url: str) -> bool:
    u = url.strip()
    if u.lower().startswith("www."):
        u = "https://" + u
    if not re.match(r"^https?://", u, re.I):
        return False
    if _BLOCKED.search(u):
        return False
    try:
        if sys.platform == "darwin":
            subprocess.Popen(["open", u], stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
        elif sys.platform == "win32":
            os.startfile(u)  # type: ignore[attr-defined]
        else:
            subprocess.Popen(["xdg-open", u], stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
        return True
    except Exception:
        return False


def _open_app(app: str) -> Tuple[bool, str]:
    if not _safe_name(app):
        return False, "That app name looks unsafe."
    try:
        if sys.platform == "darwin":
            if app.lower() in ("system settings", "system preferences", "settings"):
                subprocess.Popen(
                    ["open", "x-apple.systempreferences:"],
                    stdout=subprocess.DEVNULL,
                    stderr=subprocess.DEVNULL,
                )
                return True, "System Settings"
            # Prefer full .app path — more reliable than `open -a` from an .app bundle
            bundle = _app_path_for(app)
            if bundle is not None and bundle.exists():
                res = subprocess.run(
                    ["open", str(bundle)],
                    capture_output=True,
                    text=True,
                    timeout=8,
                )
                if res.returncode == 0:
                    return True, bundle.stem
                err = (res.stderr or "").strip().splitlines()[-1] if res.stderr else "Couldn't open it."
                return False, err[:160]
            # Fall back to Launch Services name
            res = subprocess.run(
                ["open", "-a", app],
                capture_output=True,
                text=True,
                timeout=8,
            )
            if res.returncode == 0:
                return True, app
            err = (res.stderr or "").strip().splitlines()[-1] if res.stderr else f"No app named “{app}” in Applications."
            return False, err[:160]
        if sys.platform == "win32":
            subprocess.Popen(["start", "", app], shell=True)
            return True, app
        subprocess.Popen([app], stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
        return True, app
    except Exception as exc:
        return False, str(exc)[:160]


def _running_app_names() -> List[str]:
    """Visible app names from System Events (macOS), for fuzzy quit matching."""
    if sys.platform != "darwin":
        return []
    try:
        res = subprocess.run(
            [
                "osascript",
                "-e",
                'tell application "System Events" to get name of every process whose background only is false',
            ],
            capture_output=True,
            text=True,
            timeout=8,
        )
        if res.returncode != 0 or not res.stdout.strip():
            return []
        # osascript returns comma-separated names
        return [n.strip() for n in res.stdout.strip().split(",") if n.strip()]
    except Exception:
        return []


def _quit_app(app: str) -> Tuple[bool, str]:
    """Quit any application by name. macOS: AppleScript; elsewhere best-effort."""
    if not _safe_name(app):
        return False, "That app name looks unsafe."
    key = normalize(app).strip().lower()
    key = re.sub(r"\s+(?:app|application)$", "", key).strip()
    if key in _CLOSE_BLOCKED or key in {b for b in _CLOSE_BLOCKED}:
        return False, f"I won't quit {app} — that would mess up your Mac."
    for blocked in _CLOSE_BLOCKED:
        if blocked == key or key.startswith(blocked + " "):
            return False, f"I won't quit {app} — that would mess up your Mac."

    bundle = _app_path_for(app)
    name = bundle.stem if bundle is not None else app
    # Also try matching a running process (e.g. user said "chrome" while process is "Google Chrome")
    candidates = [name]
    alias = _APP_ALIASES.get(key)
    if alias and alias not in candidates:
        candidates.append(alias)
    for running in _running_app_names():
        rl = running.lower()
        if rl == key or key in rl or rl in key or (alias and alias.lower() == rl):
            if running not in candidates:
                candidates.insert(0, running)

    try:
        if sys.platform == "darwin":
            last_err = ""
            for cand in candidates:
                for script in (
                    f'tell application "{cand}" to quit',
                    f'quit app "{cand}"',
                ):
                    res = subprocess.run(
                        ["osascript", "-e", script],
                        capture_output=True,
                        text=True,
                        timeout=12,
                    )
                    if res.returncode == 0:
                        return True, cand
                    tip = (res.stderr or "").strip().splitlines()
                    last_err = tip[-1] if tip else last_err
                    if re.search(r"isn'?t running|not running|connection is invalid", last_err, re.I):
                        return True, cand
            return False, (last_err or f"Couldn't quit “{name}”.")[:160]
        if sys.platform == "win32":
            exe = name if name.lower().endswith(".exe") else f"{name}.exe"
            res = subprocess.run(
                ["taskkill", "/IM", exe, "/F"],
                capture_output=True,
                text=True,
                timeout=12,
            )
            return (res.returncode == 0), (name if res.returncode == 0 else (res.stderr or "Couldn't quit it.")[:160])
        subprocess.run(["pkill", "-f", name], capture_output=True, text=True, timeout=8)
        return True, name
    except Exception as exc:
        return False, str(exc)[:160]


def _front_app_name() -> str:
    """The app in front, skipping DropSort itself."""
    try:
        from dropsort.agent.screen_look import front_window

        window = front_window()
        if window is not None and window.app:
            return window.app
    except Exception:
        pass
    if sys.platform != "darwin":
        return ""
    try:
        res = subprocess.run(
            ["osascript", "-e", 'tell application "System Events" to get name of first process whose frontmost is true'],
            capture_output=True,
            text=True,
            timeout=6,
        )
    except Exception:
        return ""
    name = (res.stdout or "").strip()
    if name.lower() in {"python", "python3", "dropsort"}:
        return ""
    return name


def _match_running_name(want: str, labels: List[str]) -> str:
    """Exact app name, or the only running app whose name contains it."""
    key = (want or "").strip().lower()
    if not key:
        return ""
    exact = [label for label in labels if label.strip().lower() == key]
    if exact:
        return exact[0]
    partial = [
        label
        for label in labels
        if "(" not in label
        and "-" not in label
        and (key in label.strip().lower() or label.strip().lower() in key)
    ]
    if len(partial) == 1:
        return partial[0]
    return ""


def _running_apps() -> List[Tuple[str, int]]:
    """Regular running apps, with helper processes left out."""
    if sys.platform != "darwin":
        return []
    found: List[Tuple[str, int]] = []
    try:
        ctypes.cdll.LoadLibrary("/System/Library/Frameworks/AppKit.framework/AppKit")
        lib = ctypes.cdll.LoadLibrary("/usr/lib/libobjc.A.dylib")
        lib.objc_getClass.restype = ctypes.c_void_p
        lib.objc_getClass.argtypes = [ctypes.c_char_p]
        lib.sel_registerName.restype = ctypes.c_void_p
        lib.sel_registerName.argtypes = [ctypes.c_char_p]
        send = ctypes.CFUNCTYPE(ctypes.c_void_p, ctypes.c_void_p, ctypes.c_void_p)(
            ctypes.cast(lib.objc_msgSend, ctypes.c_void_p).value
        )
        send_idx = ctypes.CFUNCTYPE(ctypes.c_void_p, ctypes.c_void_p, ctypes.c_void_p, ctypes.c_ulong)(
            ctypes.cast(lib.objc_msgSend, ctypes.c_void_p).value
        )
        send_long = ctypes.CFUNCTYPE(ctypes.c_long, ctypes.c_void_p, ctypes.c_void_p)(
            ctypes.cast(lib.objc_msgSend, ctypes.c_void_p).value
        )
        send_int = ctypes.CFUNCTYPE(ctypes.c_int, ctypes.c_void_p, ctypes.c_void_p)(
            ctypes.cast(lib.objc_msgSend, ctypes.c_void_p).value
        )
        workspace = send(lib.objc_getClass(b"NSWorkspace"), lib.sel_registerName(b"sharedWorkspace"))
        apps = send(workspace, lib.sel_registerName(b"runningApplications")) if workspace else None
        if not apps:
            return []
        count = int(send_long(apps, lib.sel_registerName(b"count")))
        name_sel = lib.sel_registerName(b"localizedName")
        utf_sel = lib.sel_registerName(b"UTF8String")
        pid_sel = lib.sel_registerName(b"processIdentifier")
        policy_sel = lib.sel_registerName(b"activationPolicy")
        for i in range(count):
            app = send_idx(apps, lib.sel_registerName(b"objectAtIndex:"), i)
            if not app:
                continue
            raw = send(app, name_sel)
            label = ""
            if raw:
                text = send(raw, utf_sel)
                if text:
                    label = ctypes.cast(text, ctypes.c_char_p).value.decode("utf-8", "replace")
            if label.strip() and int(send_int(app, policy_sel)) == 0:
                found.append((label.strip(), int(send_int(app, pid_sel))))
    except Exception:
        return []
    return found


def _running_pid(app_name: str) -> int:
    """Process id of a running app, matched by its visible name."""
    apps = _running_apps()
    matched = _match_running_name(app_name, [label for label, _pid in apps])
    if not matched:
        return 0
    for label, pid in apps:
        if label == matched:
            return pid
    return 0


def _activate_pid(pid: int) -> None:
    if sys.platform != "darwin" or pid <= 0:
        return
    try:
        ctypes.cdll.LoadLibrary("/System/Library/Frameworks/AppKit.framework/AppKit")
        lib = ctypes.cdll.LoadLibrary("/usr/lib/libobjc.A.dylib")
        lib.objc_getClass.restype = ctypes.c_void_p
        lib.objc_getClass.argtypes = [ctypes.c_char_p]
        lib.sel_registerName.restype = ctypes.c_void_p
        lib.sel_registerName.argtypes = [ctypes.c_char_p]
        send_pid = ctypes.CFUNCTYPE(ctypes.c_void_p, ctypes.c_void_p, ctypes.c_void_p, ctypes.c_int)(
            ctypes.cast(lib.objc_msgSend, ctypes.c_void_p).value
        )
        send_opt = ctypes.CFUNCTYPE(ctypes.c_bool, ctypes.c_void_p, ctypes.c_void_p, ctypes.c_ulong)(
            ctypes.cast(lib.objc_msgSend, ctypes.c_void_p).value
        )
        running = send_pid(
            lib.objc_getClass(b"NSRunningApplication"),
            lib.sel_registerName(b"runningApplicationWithProcessIdentifier:"),
            int(pid),
        )
        if running:
            send_opt(running, lib.sel_registerName(b"activateWithOptions:"), 2)
            time.sleep(0.2)
    except Exception:
        return


def _wait_until(done, timeout: float) -> bool:
    deadline = time.monotonic() + timeout
    while time.monotonic() < deadline:
        if done():
            return True
        time.sleep(0.1)
    return bool(done())


def _minimize_app(app: str) -> Tuple[bool, str]:
    """Minimize every window of ``app`` and confirm the windows actually went down."""
    if not _safe_name(app):
        return False, "That app name looks unsafe."
    if sys.platform != "darwin":
        return False, "Minimizing an app works on this Mac."
    from dropsort.agent.screen_click import (
        _attr_text,
        _appserv,
        accessibility_trusted,
        app_windows,
        minimize_button_center,
        release_windows,
        set_window_flag,
        set_window_minimized,
        window_fullscreen,
        window_minimized,
    )

    name = app.replace('"', "")
    if not accessibility_trusted():
        return False, "I need Accessibility to minimize an app. Turn on DropSort in System Settings → Privacy & Security → Accessibility, then quit and open DropSort."
    apps = _running_apps()
    matched = _match_running_name(name, [label for label, _pid in apps])
    pid = next((item_pid for label, item_pid in apps if label == matched), 0)
    if not pid:
        return False, f"{name} isn't open."
    name = matched
    _activate_pid(pid)
    windows = app_windows(pid)
    try:
        targets = [
            window
            for window in windows
            if _attr_text(_appserv(), window, "AXSubrole") == "AXStandardWindow"
        ] or list(windows)
        if not targets:
            return False, f"{name} has no window to minimize."
        if targets and all(window_minimized(window) is True for window in targets):
            return True, f"already:{name}"
        # A fullscreen window cannot minimize. Leave fullscreen first, then minimize.
        for window in targets:
            if window_fullscreen(window) is True:
                set_window_flag(window, "AXFullScreen", False)
                _wait_until(lambda window=window: window_fullscreen(window) is False, 4.0)
        host = getattr(_minimize_app, "host", None)
        play = getattr(host, "play_agent_click", None)
        if callable(play):
            spot = minimize_button_center(targets[0])
            if spot is not None:
                try:
                    play(spot[0], spot[1])
                except Exception:
                    pass
        for _attempt in range(3):
            for window in targets:
                if window_fullscreen(window) is True:
                    set_window_flag(window, "AXFullScreen", False)
                    _wait_until(lambda window=window: window_fullscreen(window) is False, 4.0)
                if window_minimized(window) is not True and window_fullscreen(window) is not True:
                    set_window_minimized(window, True)
            if _wait_until(lambda: all(window_minimized(window) is True for window in targets), 1.6):
                return True, name
        return False, f"Couldn't minimize {name}."
    finally:
        release_windows(windows)


def _maximize_app(app: str) -> Tuple[bool, str]:
    """Fill the screen with ``app``'s window and confirm it actually went full screen."""
    if not _safe_name(app):
        return False, "That app name looks unsafe."
    if sys.platform != "darwin":
        return False, "Maximizing an app works on this Mac."
    from dropsort.agent.screen_click import (
        _attr_text,
        _appserv,
        accessibility_trusted,
        app_windows,
        click_at,
        release_windows,
        set_window_flag,
        set_window_minimized,
        window_fullscreen,
        window_minimized,
        zoom_button_center,
    )

    name = app.replace('"', "")
    if not accessibility_trusted():
        return False, "I need Accessibility to maximize an app. Turn on DropSort in System Settings → Privacy & Security → Accessibility, then quit and open DropSort."
    apps = _running_apps()
    matched = _match_running_name(name, [label for label, _pid in apps])
    pid = next((item_pid for label, item_pid in apps if label == matched), 0)
    if not pid:
        return False, f"{name} isn't open."
    name = matched
    _activate_pid(pid)
    windows = app_windows(pid)
    try:
        targets = [
            window
            for window in windows
            if _attr_text(_appserv(), window, "AXSubrole") == "AXStandardWindow"
        ] or list(windows)
        if not targets:
            return False, f"{name} has no window to maximize."
        window = targets[0]
        if window_minimized(window) is True:
            set_window_minimized(window, False)
            _wait_until(lambda: window_minimized(window) is False, 1.6)
        if window_fullscreen(window) is True:
            return True, f"already:{name}"
        host = getattr(_maximize_app, "host", None)
        play = getattr(host, "play_agent_click", None)
        spot = zoom_button_center(window)
        if callable(play) and spot is not None:
            try:
                play(spot[0], spot[1])
            except Exception:
                pass
        set_window_flag(window, "AXFullScreen", True)
        if _wait_until(lambda: window_fullscreen(window) is True, 4.0):
            return True, name
        if spot is not None:
            click_at(spot[0], spot[1])
            if _wait_until(lambda: window_fullscreen(window) is True, 4.0):
                return True, name
        return False, f"Couldn't maximize {name}."
    finally:
        release_windows(windows)


def run_maximize_thing(host: Any, intent: AgentIntent, session: Any) -> ToolResult:
    target = str((intent.args or {}).get("target") or "").strip()
    if target.lower() in {"this", ""}:
        target = _front_app_name()
        if not target:
            return ToolResult("I couldn't tell which app is in front.", ok=False)
    _maximize_app.host = host
    try:
        ok, detail = _maximize_app(target)
    finally:
        _maximize_app.host = None
    if ok and detail.startswith("already:"):
        name = detail.split(":", 1)[1]
        reply = f"{name} is already maximized."
        return ToolResult(reply, speak=reply)
    if ok:
        return ToolResult(f"Maximized {detail}.", speak=f"Maximized {detail}.")
    if detail.endswith("isn't open."):
        name = detail[: -len(" isn't open.")]
        return ToolResult(
            detail,
            ok=False,
            speak=detail,
            suggestions=[(f"Open {name}", f"open {name}")],
        )
    return ToolResult(detail, ok=False, speak=detail)


def run_minimize_thing(host: Any, intent: AgentIntent, session: Any) -> ToolResult:
    target = str((intent.args or {}).get("target") or "").strip()
    if target.lower() in {"this", ""}:
        target = _front_app_name()
        if not target:
            return ToolResult("I couldn't tell which app is in front.", ok=False)
    _minimize_app.host = host
    try:
        ok, detail = _minimize_app(target)
    finally:
        _minimize_app.host = None
    if ok and detail.startswith("already:"):
        name = detail.split(":", 1)[1]
        reply = f"{name} is already minimized."
        return ToolResult(reply, speak=reply)
    if ok:
        return ToolResult(f"Minimized {detail}.", speak=f"Minimized {detail}.")
    return ToolResult(detail, ok=False, speak=detail)


def run_close_thing(host: Any, intent: AgentIntent, session: Any) -> ToolResult:
    a = intent.args or {}
    target = str(a.get("target") or "").strip()
    targets = [str(t).strip() for t in (a.get("targets") or []) if str(t).strip()]

    if targets and len(targets) >= 2:
        closed: List[str] = []
        failed: List[str] = []
        for name in targets:
            ok, label = _quit_app(name)
            (closed if ok else failed).append(label if ok else name)
        if closed and not failed:
            joined = " and ".join(closed)
            return ToolResult(f"Closed {joined}.", speak=f"Closing {joined}.")
        if closed and failed:
            return ToolResult(
                f"Closed {', '.join(closed)}. Couldn't close {', '.join(failed)}.",
                ok=False,
            )
        return ToolResult(f"Couldn't close {', '.join(failed) or target}.", ok=False)

    if not target or not _safe_name(target):
        return ToolResult(
            "What should I close? Any app name works — Chrome, Safari, Cursor, Slack…",
            ok=False,
            suggestions=[
                ("Close Chrome", "close chrome"),
                ("Close Safari", "close safari"),
                ("Close Cursor", "close cursor"),
            ],
        )

    ok, name = _quit_app(target)
    if ok:
        return ToolResult(
            f"Closed {name}.",
            speak=f"Closing {name}.",
            suggestions=[("Open " + name, f"open {name.lower()}"), ("Brief Me", "brief me")],
        )
    return ToolResult(
        f"Couldn't close “{target}”. {name}",
        ok=False,
        suggestions=[
            ("Close Chrome", "close chrome"),
            ("Close Safari", "close safari"),
            ("Examples", "help"),
        ],
    )


def run_launch_thing(host: Any, intent: AgentIntent, session: Any) -> ToolResult:
    a = intent.args or {}
    target = str(a.get("target") or "").strip()
    kind = str(a.get("kind") or "auto").lower()
    targets = [str(t).strip() for t in (a.get("targets") or []) if str(t).strip()]

    # Several apps at once: "open antigravity and vscode"
    if kind == "apps" or (targets and len(targets) >= 2):
        opened: List[str] = []
        failed: List[str] = []
        for name in targets or [target]:
            ok, label = _open_app(name)
            (opened if ok else failed).append(label if ok else name)
        if opened and not failed:
            joined = " and ".join(opened)
            return ToolResult(f"Opened {joined}.", speak=f"Opening {joined}.")
        if opened and failed:
            return ToolResult(
                f"Opened {', '.join(opened)}. Couldn't open {', '.join(failed)}.",
                ok=False,
            )
        return ToolResult(f"Couldn't open {', '.join(failed) or target}.", ok=False)

    if not target or not _safe_name(target):
        return ToolResult(
            "What should I open? An app (Chrome), a place (Downloads), or a link.",
            ok=False,
            suggestions=[("Open Downloads", "open downloads"), ("Open Chrome", "open chrome")],
        )

    if kind in ("url", "auto") and (_URL.match(target) or target.lower().startswith("http")):
        if _open_url(target):
            return ToolResult(f"Opened {target}.", speak="Opening that link.")
        return ToolResult("I can only open http or https links.", ok=False)

    if kind in ("place", "auto"):
        path = resolve_place(target)
        if path is not None:
            if not path.exists():
                return ToolResult(f"I couldn't find {path}.", ok=False)
            if open_file(path):
                return ToolResult(f"Opened {path.name or 'Home'}.", speak=f"Opening {path.name or 'your home folder'}.")
            return ToolResult(f"Couldn't open {path}.", ok=False)

    if kind in ("path", "auto") and (target.startswith(("~/", "/", "./")) or re.match(r"^[a-zA-Z]:[\\/]", target)):
        path = Path(os.path.expanduser(target)).resolve()
        home = Path.home().resolve()
        # Stay under the user's home or /Applications for safety
        allowed = False
        try:
            path.relative_to(home)
            allowed = True
        except ValueError:
            if str(path).startswith("/Applications"):
                allowed = True
        if not allowed:
            return ToolResult("For safety I only open folders under your home or Applications.", ok=False)
        if not path.exists():
            return ToolResult(f"Nothing at {path}.", ok=False)
        ok = open_file(path)
        return ToolResult(f"Opened {path.name}." if ok else f"Couldn't open {path.name}.", ok=ok)

    # App
    app = target if kind == "app" else (resolve_app(target) or target)
    ok, name = _open_app(app)
    if ok:
        return ToolResult(
            f"Opened {name}.",
            speak=f"Opening {name}.",
            suggestions=[("Open Downloads", "open downloads"), ("Brief Me", "brief me")],
        )
    return ToolResult(
        f"Couldn't open “{target}”. {name}",
        ok=False,
        suggestions=[("Open Downloads", "open downloads"), ("Examples", "help")],
    )


HANDLERS_LAUNCH: Dict[str, Any] = {
    "launch_thing": run_launch_thing,
    "close_thing": run_close_thing,
    "minimize_thing": run_minimize_thing,
    "maximize_thing": run_maximize_thing,
}
