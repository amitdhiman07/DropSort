"""See the window in front of the user. Capture happens only when Sunny is asked to look.

Screenshots stay in a temporary file and are deleted after the local vision model reads them.
Nothing is uploaded.
"""

from __future__ import annotations

import ctypes
import os
import re
import subprocess
import sys
import tempfile
from dataclasses import dataclass
from pathlib import Path
from typing import Any, List, Optional, Tuple

_OWN_NAMES = {"dropsort", "python", "python3", "python launcher"}
_SKIP_OWNERS = {
    "window server",
    "dock",
    "control center",
    "notification center",
    "notificationcenter",
    "systemuiserver",
    "screenshot",
    "wallpaper",
}
_MIN_SIDE = 160

PERMISSION_REPLY = (
    "I need Screen Recording to see your screen. "
    "The DropSort switch can stay on after the app is updated, while macOS still blocks this copy. "
    "In System Settings → Privacy & Security → Screen Recording, remove DropSort with the minus button, add DropSort again, turn it on, then quit and open DropSort."
)

_asked_for_screen_recording = False


@dataclass
class FrontWindow:
    window_id: int
    app: str
    title: str
    pid: int
    width: int
    height: int
    x: float = 0.0
    y: float = 0.0


def screen_recording_allowed() -> bool:
    if sys.platform != "darwin":
        return False
    try:
        cg = _core_graphics()
        cg.CGPreflightScreenCaptureAccess.restype = ctypes.c_bool
        return bool(cg.CGPreflightScreenCaptureAccess())
    except Exception:
        return False


def request_screen_recording() -> bool:
    """Ask macOS for Screen Recording. The system prompt appears once."""
    if sys.platform != "darwin":
        return False
    if screen_recording_allowed():
        return True
    try:
        cg = _core_graphics()
        cg.CGRequestScreenCaptureAccess.restype = ctypes.c_bool
        cg.CGRequestScreenCaptureAccess()
    except Exception:
        return False
    return screen_recording_allowed()


def list_windows() -> List[FrontWindow]:
    if sys.platform != "darwin":
        return []
    try:
        return _list_windows()
    except Exception:
        return []


def front_window(windows: Optional[List[FrontWindow]] = None) -> Optional[FrontWindow]:
    """The front app window, skipping DropSort, the menu bar, and tiny overlays."""
    own = os.getpid()
    for win in windows if windows is not None else list_windows():
        app = (win.app or "").strip()
        if win.pid == own:
            continue
        if app.lower() in _OWN_NAMES or app.lower() in _SKIP_OWNERS:
            continue
        if win.width < _MIN_SIDE or win.height < _MIN_SIDE:
            continue
        return win
    return None


def capture_window(window: FrontWindow, dest: Path) -> bool:
    """Write a PNG of ``window``. Returns False when Screen Recording is off or the capture fails."""
    if sys.platform != "darwin" or window.window_id <= 0:
        return False
    dest.parent.mkdir(parents=True, exist_ok=True)
    try:
        proc = subprocess.run(
            ["/usr/sbin/screencapture", "-x", "-o", "-l", str(int(window.window_id)), "-t", "png", str(dest)],
            capture_output=True,
            text=True,
            timeout=8,
        )
    except Exception:
        return False
    if proc.returncode != 0 or not dest.is_file() or dest.stat().st_size < 800:
        try:
            dest.unlink(missing_ok=True)
        except Exception:
            pass
        return False
    return _image_looks_real(dest)


def look_once() -> Tuple[Optional[FrontWindow], Optional[Path], str]:
    """Capture the front window into a temp PNG.

    Returns (window, image path, error). The caller deletes the image.
    """
    if sys.platform != "darwin":
        return None, None, "Looking at the screen works on this Mac."
    if not screen_recording_allowed():
        global _asked_for_screen_recording
        if not _asked_for_screen_recording:
            _asked_for_screen_recording = True
            request_screen_recording()
    if not screen_recording_allowed():
        return None, None, PERMISSION_REPLY
    window = front_window()
    if window is None:
        return None, None, "I couldn't find a window in front to look at."
    folder = Path(tempfile.mkdtemp(prefix="sunny-look-"))
    dest = folder / "front.png"
    if not capture_window(window, dest):
        _cleanup(dest)
        if not screen_recording_allowed():
            return window, None, PERMISSION_REPLY
        return window, None, f"I found {window.app} in front, and the capture didn't work."
    return window, dest, ""


def discard_capture(path: Optional[Path]) -> None:
    if path is not None:
        _cleanup(path)


def describe_window(config: Any, image: Path, window: FrontWindow, timeout: float = 90.0) -> str:
    """Short local description of the captured window. Empty when the model cannot answer."""
    if config is None:
        return ""
    model = _screen_vision_model(config)
    if not model:
        return ""
    url = str(getattr(config, "ollama_url", "") or "http://localhost:11434")
    allowed = True
    checker = getattr(config, "is_ai_endpoint_allowed", None)
    if callable(checker):
        allowed, _reason = checker(url)
    if not allowed:
        return ""
    from dropsort.ai_sorter import encode_image_thumbnail_b64

    b64 = encode_image_thumbnail_b64(image, max_dim=1280)
    if not b64:
        return ""
    title = window.title.strip()
    named = window.app + (f" — {title}" if title else "")
    prompt = (
        f"This is a screenshot of the window in front of the user. The app is {named}.\n"
        "Describe what is on screen in two to four short sentences.\n"
        "Name the main content, and any error, dialog, or button that stands out.\n"
        "Quote short visible text when you can read it. Do not guess text you cannot read."
    )
    payload = {
        "model": model,
        "prompt": prompt,
        "images": [b64],
        "stream": False,
        # Gemma spends a short token budget on hidden reasoning and then returns no description.
        "think": False,
        "keep_alive": "10m",
        "options": {"temperature": 0, "num_predict": 280},
    }
    try:
        import json
        import urllib.request

        req = urllib.request.Request(
            url.rstrip("/") + "/api/generate",
            data=json.dumps(payload).encode("utf-8"),
            headers={"Content-Type": "application/json"},
            method="POST",
        )
        with urllib.request.urlopen(req, timeout=timeout) as resp:
            data = json.loads(resp.read().decode("utf-8"))
    except Exception:
        return ""
    return _clean_description(str(data.get("response") or ""))


def read_image(config: Any, image: Path, timeout: float = 90.0) -> str:
    """Read the text in an image with the local vision model. Empty when it cannot answer."""
    if config is None or image is None or not Path(image).is_file():
        return ""
    model = _screen_vision_model(config)
    if not model:
        return ""
    url = str(getattr(config, "ollama_url", "") or "http://localhost:11434")
    checker = getattr(config, "is_ai_endpoint_allowed", None)
    if callable(checker):
        allowed, _reason = checker(url)
        if not allowed:
            return ""
    from dropsort.ai_sorter import encode_image_thumbnail_b64

    b64 = encode_image_thumbnail_b64(Path(image), max_dim=1280)
    if not b64:
        return ""
    prompt = (
        "Read this image. Transcribe the visible text in reading order. "
        "If there is almost no text, describe what the image shows in a few sentences. "
        "Plain text only. No HTML and no markdown table."
    )
    payload = {
        "model": model,
        "prompt": prompt,
        "images": [b64],
        "stream": False,
        "think": False,
        "keep_alive": "10m",
        "options": {"temperature": 0, "num_predict": 500},
    }
    try:
        import json
        import urllib.request

        req = urllib.request.Request(
            url.rstrip("/") + "/api/generate",
            data=json.dumps(payload).encode("utf-8"),
            headers={"Content-Type": "application/json"},
            method="POST",
        )
        with urllib.request.urlopen(req, timeout=timeout) as resp:
            data = json.loads(resp.read().decode("utf-8"))
    except Exception:
        return ""
    return _clean_description(str(data.get("response") or ""))


def locate_control(config: Any, image: Path, window: FrontWindow, target: str, timeout: float = 45.0) -> Optional[Tuple[float, float]]:
    """Screen point for a named control the picture can see. None when the model cannot place it."""
    spot = _locate_percent(config, image, window, target, timeout)
    if spot is None:
        return None
    x = float(window.x) + (spot[0] / 100.0) * float(window.width)
    y = float(window.y) + (spot[1] / 100.0) * float(window.height)
    return x, y


def _locate_percent(config: Any, image: Path, window: FrontWindow, target: str, timeout: float) -> Optional[Tuple[float, float]]:
    if config is None or not target:
        return None
    model = _screen_vision_model(config)
    if not model:
        return None
    url = str(getattr(config, "ollama_url", "") or "http://localhost:11434")
    checker = getattr(config, "is_ai_endpoint_allowed", None)
    if callable(checker):
        allowed, _reason = checker(url)
        if not allowed:
            return None
    from dropsort.ai_sorter import encode_image_thumbnail_b64

    b64 = encode_image_thumbnail_b64(image, max_dim=1280)
    if not b64:
        return None
    prompt = (
        f"This is a screenshot of {window.app}. Find the control named {target}.\n"
        "Reply with only two numbers from 0 to 100: the horizontal and vertical position of its center, "
        "as percentages of the image width and height.\n"
        "If you cannot see that control, reply with none."
    )
    payload = {
        "model": model,
        "prompt": prompt,
        "images": [b64],
        "stream": False,
        "think": False,
        "keep_alive": "10m",
        "options": {"temperature": 0, "num_predict": 40},
    }
    try:
        import json
        import urllib.request

        req = urllib.request.Request(
            url.rstrip("/") + "/api/generate",
            data=json.dumps(payload).encode("utf-8"),
            headers={"Content-Type": "application/json"},
            method="POST",
        )
        with urllib.request.urlopen(req, timeout=timeout) as resp:
            data = json.loads(resp.read().decode("utf-8"))
    except Exception:
        return None
    return parse_percent(str(data.get("response") or ""))


def parse_percent(text: str) -> Optional[Tuple[float, float]]:
    cleaned = " ".join((text or "").lower().split())
    if not cleaned or cleaned.startswith("none") or "cannot" in cleaned:
        return None
    nums = re.findall(r"\d+(?:\.\d+)?", cleaned)
    if len(nums) < 2:
        return None
    x = float(nums[0])
    y = float(nums[1])
    if x > 100 or y > 100:
        return None
    return x, y


def window_label(window: FrontWindow) -> str:
    title = (window.title or "").strip()
    if title and title.lower() != window.app.lower():
        return f"{window.app} — {title}"
    return window.app or "The window in front"


# ------------------------------------------------------------------ macOS window list

_cf = None
_cg = None


def _core_foundation():
    global _cf
    if _cf is None:
        _cf = ctypes.cdll.LoadLibrary("/System/Library/Frameworks/CoreFoundation.framework/CoreFoundation")
        _cf.CFArrayGetCount.restype = ctypes.c_long
        _cf.CFArrayGetCount.argtypes = [ctypes.c_void_p]
        _cf.CFArrayGetValueAtIndex.restype = ctypes.c_void_p
        _cf.CFArrayGetValueAtIndex.argtypes = [ctypes.c_void_p, ctypes.c_long]
        _cf.CFDictionaryGetValue.restype = ctypes.c_void_p
        _cf.CFDictionaryGetValue.argtypes = [ctypes.c_void_p, ctypes.c_void_p]
        _cf.CFStringCreateWithCString.restype = ctypes.c_void_p
        _cf.CFStringCreateWithCString.argtypes = [ctypes.c_void_p, ctypes.c_char_p, ctypes.c_uint32]
        _cf.CFStringGetCString.restype = ctypes.c_bool
        _cf.CFStringGetCString.argtypes = [ctypes.c_void_p, ctypes.c_char_p, ctypes.c_long, ctypes.c_uint32]
        _cf.CFNumberGetValue.restype = ctypes.c_bool
        _cf.CFNumberGetValue.argtypes = [ctypes.c_void_p, ctypes.c_int, ctypes.c_void_p]
        _cf.CFRelease.argtypes = [ctypes.c_void_p]
    return _cf


def _core_graphics():
    global _cg
    if _cg is None:
        _cg = ctypes.cdll.LoadLibrary("/System/Library/Frameworks/CoreGraphics.framework/CoreGraphics")
        _cg.CGWindowListCopyWindowInfo.restype = ctypes.c_void_p
        _cg.CGWindowListCopyWindowInfo.argtypes = [ctypes.c_uint32, ctypes.c_uint32]
    return _cg


def _cf_key(name: str):
    cf = _core_foundation()
    return cf.CFStringCreateWithCString(None, name.encode("utf-8"), 0x08000100)


def _cf_str(ref) -> str:
    if not ref:
        return ""
    buf = ctypes.create_string_buffer(1024)
    if _core_foundation().CFStringGetCString(ref, buf, 1024, 0x08000100):
        return buf.value.decode("utf-8", "replace")
    return ""


def _cf_num(ref) -> float:
    if not ref:
        return 0.0
    cf = _core_foundation()
    dbl = ctypes.c_double()
    if cf.CFNumberGetValue(ref, 13, ctypes.byref(dbl)):
        return float(dbl.value)
    whole = ctypes.c_longlong()
    if cf.CFNumberGetValue(ref, 4, ctypes.byref(whole)):
        return float(whole.value)
    return 0.0


def _list_windows() -> List[FrontWindow]:
    cf = _core_foundation()
    cg = _core_graphics()
    # On-screen windows, front to back, without the desktop.
    arr = cg.CGWindowListCopyWindowInfo(1 | 16, 0)
    if not arr:
        return []
    keys = {name: _cf_key(name) for name in (
        "kCGWindowOwnerName", "kCGWindowName", "kCGWindowNumber", "kCGWindowLayer", "kCGWindowOwnerPID", "kCGWindowBounds",
    )}
    bound_keys = {name: _cf_key(name) for name in ("X", "Y", "Width", "Height")}
    out: List[FrontWindow] = []
    try:
        count = int(cf.CFArrayGetCount(arr))
        for i in range(count):
            item = cf.CFArrayGetValueAtIndex(arr, i)
            if not item:
                continue
            layer = int(_cf_num(cf.CFDictionaryGetValue(item, keys["kCGWindowLayer"])))
            if layer != 0:
                continue
            bounds = cf.CFDictionaryGetValue(item, keys["kCGWindowBounds"])
            width = int(_cf_num(cf.CFDictionaryGetValue(bounds, bound_keys["Width"]))) if bounds else 0
            height = int(_cf_num(cf.CFDictionaryGetValue(bounds, bound_keys["Height"]))) if bounds else 0
            origin_x = float(_cf_num(cf.CFDictionaryGetValue(bounds, bound_keys["X"]))) if bounds else 0.0
            origin_y = float(_cf_num(cf.CFDictionaryGetValue(bounds, bound_keys["Y"]))) if bounds else 0.0
            out.append(
                FrontWindow(
                    window_id=int(_cf_num(cf.CFDictionaryGetValue(item, keys["kCGWindowNumber"]))),
                    app=_cf_str(cf.CFDictionaryGetValue(item, keys["kCGWindowOwnerName"])),
                    title=_cf_str(cf.CFDictionaryGetValue(item, keys["kCGWindowName"])),
                    pid=int(_cf_num(cf.CFDictionaryGetValue(item, keys["kCGWindowOwnerPID"]))),
                    width=width,
                    height=height,
                    x=origin_x,
                    y=origin_y,
                )
            )
    finally:
        for ref in list(keys.values()) + list(bound_keys.values()):
            cf.CFRelease(ref)
        cf.CFRelease(arr)
    return out


def _image_looks_real(path: Path) -> bool:
    try:
        from PIL import Image

        with Image.open(path) as img:
            w, h = img.size
            if w < 80 or h < 80:
                return False
            sample = img.convert("RGB").resize((32, 32))
            colors = sample.getcolors(32 * 32) or []
            # A denied capture can come back as one flat color.
            return len(colors) > 2
    except Exception:
        return False


def _cleanup(path: Path) -> None:
    try:
        path.unlink(missing_ok=True)
    except Exception:
        pass
    try:
        path.parent.rmdir()
    except Exception:
        pass


def _screen_vision_model(config: Any) -> str:
    if not bool(getattr(config, "ai_vision_enabled", True)):
        return ""
    explicit = str(getattr(config, "ai_vision_model", "") or "").strip()
    if explicit:
        return explicit
    names = _installed_models(str(getattr(config, "ollama_url", "") or "http://localhost:11434"))
    for preferred in ("gemma4", "qwen3.8", "qwen3.5", "qwen2.5vl", "llava", "gemma3", "moondream"):
        for name in names:
            if name.lower().startswith(preferred):
                return name
    primary = str(getattr(config, "ollama_model", "") or "").strip()
    if primary and primary in names:
        from dropsort.ai_sorter import is_vision_model_name

        if is_vision_model_name(primary):
            return primary
    return ""


def _installed_models(url: str) -> List[str]:
    try:
        import json
        import urllib.request

        req = urllib.request.Request(url.rstrip("/") + "/api/tags", method="GET")
        with urllib.request.urlopen(req, timeout=1.5) as resp:
            data = json.loads(resp.read().decode("utf-8"))
        return [str(m.get("name") or "").strip() for m in data.get("models", []) if str(m.get("name") or "").strip()]
    except Exception:
        return []


def _clean_description(text: str) -> str:
    cleaned = " ".join((text or "").replace("\n", " ").split())
    if cleaned.lower().startswith("description:"):
        cleaned = cleaned.split(":", 1)[1].strip()
    return cleaned[:600]
