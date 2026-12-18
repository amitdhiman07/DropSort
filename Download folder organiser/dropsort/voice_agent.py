"""Local Floating Folder Agent command intent parser & OS-native offline voice listener."""

from __future__ import annotations

import ctypes
import json
import os
import re
import signal
import subprocess
import sys
import tempfile
import threading
import time
import urllib.request
from dataclasses import dataclass
from pathlib import Path
from typing import Callable, Dict, List, Optional, Tuple

from PySide6.QtCore import QObject, Signal

from dropsort.config import DropSortConfig

WAKE_PHRASES: Tuple[str, ...] = (
    "drop",
    "hey drop",
    "dropsort",
    "drop pause",
    "drop stop",
    "drop snooze",
    "drop resume",
    "drop start",
    "drop continue",
    "drop organize",
    "drop sort",
    "drop sort now",
    "drop ai organize",
    "drop smart sort",
    "drop undo",
    "drop open",
    "drop show",
    "drop status",
    "drop sleep",
)

_WAKE_PREFIXES = ("hey dropsort ", "hey drop ", "dropsort ", "drop ")
_BARE_WAKES = {"drop", "hey drop", "dropsort", "hey dropsort"}


@dataclass
class AgentIntent:
    """Structured action parsed from typed text or spoken wake-phrase command."""

    action: str  # activate | pause | resume | organize | ai_organize | undo | open_window | status | search | hide_agent | ignored | unknown
    arg_seconds: int = 0
    query: str = ""
    reply: str = ""


def _parse_duration_seconds(text: str) -> int:
    m_hr = re.search(r"(\d+)\s*(?:hour|hours|hr|hrs|h)\b", text)
    if m_hr:
        return max(60, int(m_hr.group(1)) * 3600)
    m_min = re.search(r"(\d+)\s*(?:minute|minutes|min|mins|m)\b", text)
    if m_min:
        return max(60, int(m_min.group(1)) * 60)
    if "tomorrow" in text:
        return 8 * 3600
    return 0


def parse_agent_command(raw_text: str, require_wake_word: bool = False) -> AgentIntent:
    """Deterministically parse a natural or voice-grammar agent command."""
    norm = " ".join(re.sub(r"[^\w\s]", " ", (raw_text or "").lower()).split()).strip()
    if not norm:
        return AgentIntent("ignored" if require_wake_word else "unknown")

    if norm in _BARE_WAKES:
        return AgentIntent("activate", reply="Folder agent active — say or type a command, or drop files here.")

    cmd = norm
    had_wake = False
    for pref in _WAKE_PREFIXES:
        if cmd.startswith(pref):
            cmd = cmd[len(pref) :].strip()
            had_wake = True
            break

    if require_wake_word and not had_wake:
        return AgentIntent("ignored")

    if not cmd:
        return AgentIntent("activate", reply="Folder agent active — ready.")

    if cmd.startswith(("ai organize", "ai sort", "smart sort", "deep tidy", "ai clean")):
        return AgentIntent("ai_organize", reply="Starting smart AI folder organization…")

    if cmd.startswith(("pause", "stop", "snooze", "hold", "wait")):
        secs = _parse_duration_seconds(cmd)
        if secs > 0:
            mins = max(1, secs // 60)
            return AgentIntent("pause", arg_seconds=secs, reply=f"Paused auto-sorting for {mins} min.")
        return AgentIntent("pause", arg_seconds=0, reply="Paused auto-sorting until you resume.")

    if cmd.startswith(("resume", "start", "unpause", "continue", "wake", "watch", "go")):
        return AgentIntent("resume", reply="Resumed auto-sorting.")

    if cmd.startswith(("organize", "sort", "clean", "tidy", "run")):
        return AgentIntent("organize", reply="Organizing pending files now…")

    if cmd.startswith(("undo", "revert", "restore last")):
        return AgentIntent("undo", reply="Undoing last action…")

    if cmd.startswith(("open", "show", "dashboard", "window", "preview")):
        return AgentIntent("open_window", reply="Opening DropSort window…")

    if cmd.startswith(("status", "how many", "pending", "info", "check")):
        return AgentIntent("status")

    if cmd.startswith(("sleep", "collapse", "hide", "close agent", "minimize")):
        return AgentIntent("hide_agent", reply="Collapsed back to floating folder.")

    for search_kw in ("find ", "search ", "locate ", "look for "):
        if cmd.startswith(search_kw):
            q = cmd[len(search_kw) :].strip()
            if q:
                return AgentIntent("search", query=q, reply=f"Searching for '{q}'…")

    return AgentIntent("unknown", query=raw_text.strip(), reply="Didn't catch that command — try pause, resume, organize, undo, or find <term>.")


def parse_agent_command_with_ai(raw_text: str, config: DropSortConfig, timeout: float = 8.0) -> AgentIntent:
    """Resolve user agent command deterministically first, falling back to local Ollama if permitted."""
    fast = parse_agent_command(raw_text, require_wake_word=False)
    if fast.action != "unknown":
        return fast

    allowed, _reason = config.is_ai_endpoint_allowed(config.ollama_url)
    if not allowed or not (config.use_ollama_fallback or config.ai_smart_nesting):
        return fast

    prompt = (
        "Map the user's command for the DropSort desktop folder agent into ONE JSON object.\n"
        "Allowed actions: activate, pause, resume, organize, ai_organize, undo, open_window, status, search, hide_agent\n"
        'Return ONLY JSON: {"action": "...", "minutes": 0, "query": "", "reply": "short confirmation"}\n\n'
        f"Command: {raw_text.strip()}"
    )
    payload = json.dumps(
        {
            "model": config.ollama_model,
            "prompt": prompt,
            "format": "json",
            "stream": False,
            "keep_alive": "10m",
            "options": {"temperature": 0.0},
        }
    ).encode("utf-8")
    req = urllib.request.Request(
        config.ollama_url.rstrip("/") + "/api/generate",
        data=payload,
        headers={"Content-Type": "application/json"},
        method="POST",
    )
    try:
        with urllib.request.urlopen(req, timeout=timeout) as resp:
            data = json.loads(resp.read().decode("utf-8"))
            parsed = json.loads(str(data.get("response") or "{}"))
            action = str(parsed.get("action") or "").strip().lower()
            valid = {
                "activate",
                "pause",
                "resume",
                "organize",
                "ai_organize",
                "undo",
                "open_window",
                "status",
                "search",
                "hide_agent",
            }
            if action in valid:
                mins = max(0, int(parsed.get("minutes") or 0))
                return AgentIntent(
                    action=action,
                    arg_seconds=mins * 60,
                    query=str(parsed.get("query") or "").strip(),
                    reply=str(parsed.get("reply") or "").strip(),
                )
    except Exception:
        pass
    return fast


def get_macos_host_app_name() -> str:
    """Identify the macOS app bundle responsible for Microphone TCC attribution."""
    exe_lower = (sys.executable or "").lower()
    if "dropsort.app/contents/" in exe_lower:
        return "DropSort"
    bundle_id = (os.environ.get("__CFBundleIdentifier") or "").strip()
    term_prog = (os.environ.get("TERM_PROGRAM") or "").strip()
    known = {
        "com.dropsort.app": "DropSort",
        "com.dropsort.speech": "DropSort Voice",
        "com.google.antigravity-ide": "Antigravity IDE",
        "com.microsoft.VSCode": "Visual Studio Code",
        "com.microsoft.VSCodeInsiders": "Visual Studio Code",
        "com.todesktop.230313mzl4w4u92": "Cursor",
        "com.apple.Terminal": "Terminal",
        "Apple_Terminal": "Terminal",
        "com.googlecode.iterm2": "iTerm2",
        "iTerm.app": "iTerm2",
        "dev.warp.Warp-Stable": "Warp",
        "WarpTerminal": "Warp",
    }
    if bundle_id in known:
        return known[bundle_id]
    if term_prog in known:
        return known[term_prog]
    if bundle_id.startswith("com.jetbrains."):
        return "JetBrains IDE"
    if term_prog:
        return term_prog.replace(".app", "")
    if bundle_id:
        return bundle_id.rsplit(".", 1)[-1]
    return "Terminal or Python"


def get_microphone_permission_status() -> str:
    """Return 'granted', 'denied', 'undetermined', or 'unknown' via Qt6 QMicrophonePermission."""
    if os.environ.get("QT_QPA_PLATFORM") == "offscreen":
        return "granted"
    try:
        from PySide6.QtCore import QMicrophonePermission, Qt
        from PySide6.QtWidgets import QApplication

        app = QApplication.instance()
        if app is None:
            return "unknown"
        status = app.checkPermission(QMicrophonePermission())
        if status == Qt.PermissionStatus.Granted:
            return "granted"
        if status == Qt.PermissionStatus.Denied:
            return "denied"
        if status == Qt.PermissionStatus.Undetermined:
            return "undetermined"
    except Exception:
        pass
    return "unknown"


def request_microphone_permission(on_done=None) -> str:
    """Ask macOS/Qt for Microphone permission if undetermined; returns current status string."""
    status = get_microphone_permission_status()
    if status != "undetermined":
        return status
    try:
        from PySide6.QtCore import QMicrophonePermission
        from PySide6.QtWidgets import QApplication

        app = QApplication.instance()
        if app is not None:
            app.requestPermission(
                QMicrophonePermission(),
                lambda _perm: on_done() if callable(on_done) else None,
            )
    except Exception:
        pass
    return status


_SPEECH_PROBE_STATE: Dict[str, float] = {"uaf_bytes": -1.0, "last_growth_ts": 0.0}


def _find_macos_speech_helper_app() -> Optional[Path]:
    """Locate the bundled DropSortSpeech.app universal SFSpeechRecognizer helper on macOS."""
    candidates = [
        Path(__file__).resolve().parent.parent / "DropSort.app" / "Contents" / "Helpers" / "DropSortSpeech.app",
    ]
    meipass = getattr(sys, "_MEIPASS", None)
    if meipass:
        candidates.append(Path(meipass) / "DropSort.app" / "Contents" / "Helpers" / "DropSortSpeech.app")
    for p in Path(sys.executable).resolve().parents:
        if p.name == "Contents":
            candidates.append(p / "Helpers" / "DropSortSpeech.app")
    for cand in candidates:
        exe = cand / "Contents" / "MacOS" / "DropSortSpeech"
        if exe.exists() and os.access(exe, os.X_OK):
            return cand
    return None


def inspect_macos_speech_pack_status() -> Dict[str, object]:
    """Inspect whether macOS's offline Speech Recognition model is ready, downloading, or pending."""
    if sys.platform != "darwin" or os.environ.get("QT_QPA_PLATFORM") == "offscreen":
        return {"status": "ready", "downloaded_mb": 0.0, "expected_mb": 390.0, "percent": 100, "detail": "Ready"}

    # Prefer modern Speech.framework UAF on-device model when DropSortSpeech.app helper is bundled
    # so macOS Sequoia never re-prompts for the legacy 390 MB NSSpeechRecognizer pack.
    uaf_dir = Path("/System/Library/AssetsV2/com_apple_MobileAsset_UAF_Speech_AutomaticSpeechRecognition")
    if _find_macos_speech_helper_app() is not None and uaf_dir.exists():
        try:
            if any(uaf_dir.iterdir()):
                return {
                    "status": "ready",
                    "downloaded_mb": 349.0,
                    "expected_mb": 349.0,
                    "percent": 100,
                    "detail": "macOS on-device speech ready (DropSort Voice).",
                }
        except OSError:
            pass

    recognizer_dirs = (
        Path("/System/Library/Speech/Recognizers"),
        Path("/Library/Speech/Recognizers"),
        Path.home() / "Library" / "Speech" / "Recognizers",
    )
    for rdir in recognizer_dirs:
        try:
            if rdir.exists() and any(rdir.iterdir()):
                return {
                    "status": "ready",
                    "downloaded_mb": 390.0,
                    "expected_mb": 390.0,
                    "percent": 100,
                    "detail": "macOS offline speech pack ready.",
                }
        except OSError:
            pass

    # Only report an active download when downloadDir/staging actually contain active transfers
    # OR UAF speech bytes actively grew since the previous poll (avoid fake spinning on idle OS assets).
    uaf_dir = Path("/System/Library/AssetsV2/com_apple_MobileAsset_UAF_Speech_AutomaticSpeechRecognition")
    dl_dir = Path("/System/Library/AssetsV2/downloadDir")
    staging_dir = Path("/System/Library/AssetsV2/staging")
    dl_active = False
    dl_bytes = 0

    for probe_dir in (dl_dir, staging_dir):
        try:
            if not probe_dir.exists():
                continue
            entries = [e for e in probe_dir.iterdir() if not e.name.startswith(".")]
            if entries:
                dl_active = True
                for e in entries:
                    if e.is_file():
                        dl_bytes += e.stat().st_size
        except OSError:
            pass

    uaf_bytes = 0
    try:
        if uaf_dir.exists():
            for p in uaf_dir.rglob("*"):
                if p.is_file():
                    uaf_bytes += p.stat().st_size
    except OSError:
        pass

    now = time.time()
    prev_uaf = _SPEECH_PROBE_STATE["uaf_bytes"]
    if prev_uaf >= 0 and uaf_bytes > prev_uaf:
        _SPEECH_PROBE_STATE["last_growth_ts"] = now
    _SPEECH_PROBE_STATE["uaf_bytes"] = float(uaf_bytes)
    actively_growing = dl_active and (dl_bytes > 0 or (now - _SPEECH_PROBE_STATE["last_growth_ts"]) < 45.0)
    mb = round(dl_bytes / (1024.0 * 1024.0), 1) if dl_bytes > 0 else 0.0

    if dl_active or actively_growing:
        pct = max(5, min(95, int((mb / 390.0) * 100))) if mb > 0 else -1
        detail = (
            f"macOS downloading offline speech pack in background… ({mb:.0f} / 390 MB)"
            if mb > 0
            else "macOS downloading ~390 MB offline speech pack in background…"
        )
        return {
            "status": "downloading",
            "downloaded_mb": mb,
            "expected_mb": 390.0,
            "percent": pct,
            "detail": detail,
        }

    host_app = get_macos_host_app_name()
    mic_perm = get_microphone_permission_status()
    if mic_perm in ("denied", "undetermined"):
        return {
            "status": "permission_denied",
            "downloaded_mb": 0.0,
            "expected_mb": 390.0,
            "percent": 0,
            "detail": (
                f"Microphone is off for {host_app} (macOS lists the host app running DropSort). "
                f"Enable {host_app} in Mic Settings, then click Restart."
            ),
        }

    return {
        "status": "pending",
        "downloaded_mb": 0.0,
        "expected_mb": 390.0,
        "percent": 0,
        "detail": (
            f"Allow {host_app} in Mic Settings and enable Dictation / offline Speech Recognition in macOS System Settings, then click Restart."
        ),
    }


def open_voice_privacy_settings() -> bool:
    """Open macOS/Windows system Microphone / Speech privacy settings."""
    try:
        if sys.platform == "darwin":
            subprocess.Popen(["open", "x-apple.systempreferences:com.apple.preference.security?Privacy_Microphone"])
            return True
        if sys.platform == "win32":
            subprocess.Popen(["cmd", "/c", "start", "", "ms-settings:privacy-microphone"])
            return True
    except Exception:
        pass
    return False


class VoiceCommandListener(QObject):
    """Cross-platform offline OS-native wake-phrase recognizer ('drop pause', 'drop resume', ...).

    Uses macOS AppKit NSSpeechRecognizer or Windows .NET System.Speech without extra pip dependencies.
    """

    command_heard = Signal(str)
    state_changed = Signal(bool, str)

    def __init__(self, parent: Optional[QObject] = None) -> None:
        super().__init__(parent)
        self._running = False
        self._last_detail = ""
        self._win_proc: Optional[subprocess.Popen] = None
        self._win_thread: Optional[threading.Thread] = None
        self._mac_rec: Optional[int] = None
        self._mac_delegate: Optional[int] = None
        self._mac_cb_ref = None
        self._mac_helper_pid: Optional[int] = None
        self._mac_log_path: Optional[Path] = None
        self._mac_gen: int = 0
        self._mac_reader_thread: Optional[threading.Thread] = None

    @property
    def is_listening(self) -> bool:
        return self._running

    @property
    def last_detail(self) -> str:
        return self._last_detail

    @staticmethod
    def is_supported_platform() -> Tuple[bool, str]:
        if os.environ.get("QT_QPA_PLATFORM") == "offscreen":
            return False, "Voice disabled in offscreen mode"
        if sys.platform == "darwin":
            return True, "macOS Speech Recognition"
        if sys.platform == "win32":
            return True, "Windows Speech Recognition"
        return False, "Voice wake-phrases require macOS or Windows"

    def start(self, phrases: Optional[Tuple[str, ...]] = None) -> bool:
        if self._running:
            return True
        ok_plat, desc = self.is_supported_platform()
        if not ok_plat:
            self.state_changed.emit(False, desc)
            return False

        vocab = tuple(phrases or WAKE_PHRASES)
        if sys.platform == "darwin":
            started, detail = self._start_macos(vocab)
        elif sys.platform == "win32":
            started, detail = self._start_windows(vocab)
        else:
            started, detail = False, desc

        self._running = started
        self._last_detail = detail
        self.state_changed.emit(started, detail)
        return started

    def stop(self) -> None:
        self._running = False
        if sys.platform == "darwin":
            self._stop_macos()
        elif sys.platform == "win32":
            self._stop_windows()
        self.state_changed.emit(False, "Voice off")

    @staticmethod
    def _match_wake_phrase(transcript: str, phrases: Tuple[str, ...]) -> str:
        clean = re.sub(r"[^\w\s]", " ", (transcript or "").lower()).strip()
        clean = re.sub(r"\s+", " ", clean)
        if not clean:
            return ""
        # Check longest specific phrases first (e.g. 'drop pause', 'drop resume')
        best = ""
        best_idx = -1
        for p in sorted((ph.lower().strip() for ph in phrases if ph.strip()), key=len, reverse=True):
            idx = clean.rfind(p)
            if idx < 0:
                continue
            # Ensure word boundary matching around phrase
            before_ok = idx == 0 or clean[idx - 1] == " "
            end_i = idx + len(p)
            after_ok = end_i == len(clean) or clean[end_i] == " "
            if before_ok and after_ok:
                if idx > best_idx or (idx == best_idx and len(p) > len(best)):
                    best_idx = idx
                    best = p
        return best

    # ---- macOS SFSpeechRecognizer helper app (DropSort Voice, zero legacy 390 MB prompt) -----
    def _start_macos(self, phrases: Tuple[str, ...]) -> Tuple[bool, str]:
        helper_app = _find_macos_speech_helper_app()
        if helper_app is not None:
            return self._start_macos_speech_helper(helper_app, phrases)
        return self._start_macos_legacy(phrases)

    def _start_macos_speech_helper(self, helper_app: Path, phrases: Tuple[str, ...]) -> Tuple[bool, str]:
        self._stop_macos()
        self._mac_gen += 1
        gen = self._mac_gen

        fd, raw_path = tempfile.mkstemp(prefix="dropsort_speech_", suffix=".jsonl")
        os.close(fd)
        log_path = Path(raw_path)
        self._mac_log_path = log_path

        try:
            subprocess.Popen(
                [
                    "open",
                    "-n",
                    "-g",
                    "-a",
                    str(helper_app),
                    "--args",
                    "--out",
                    str(log_path),
                    "--parent-pid",
                    str(os.getpid()),
                ],
                stdout=subprocess.DEVNULL,
                stderr=subprocess.DEVNULL,
            )
        except Exception as exc:
            self._stop_macos()
            return False, f"Could not launch DropSort Voice helper ({exc})"

        status_ready = threading.Event()
        init_result: Dict[str, object] = {"ok": False, "detail": ""}

        def _reader() -> None:
            offset = 0
            last_cmd = ""
            last_cmd_ts = 0.0
            while gen == self._mac_gen and log_path.exists():
                try:
                    with open(log_path, "r", encoding="utf-8", errors="ignore") as fh:
                        fh.seek(offset)
                        lines = fh.readlines()
                        offset = fh.tell()
                    for line in lines:
                        line = line.strip()
                        if not line:
                            continue
                        try:
                            ev = json.loads(line)
                        except Exception:
                            continue
                        etype = ev.get("type")
                        if etype == "pid":
                            try:
                                self._mac_helper_pid = int(ev.get("pid") or 0) or None
                            except Exception:
                                pass
                        elif etype == "status":
                            st = str(ev.get("state") or "")
                            det = str(ev.get("detail") or "")
                            if st == "listening":
                                init_result["ok"] = True
                                init_result["detail"] = det or "Listening offline for 'drop …' commands"
                                if status_ready.is_set() and gen == self._mac_gen:
                                    self._running = True
                                    self._last_detail = str(init_result["detail"])
                                    self.state_changed.emit(True, self._last_detail)
                                status_ready.set()
                            elif st in ("denied", "error"):
                                init_result["ok"] = False
                                init_result["detail"] = det or (
                                    "Enable DropSort Voice in System Settings → Privacy & Security → Microphone and Speech Recognition, then click Restart."
                                )
                                if status_ready.is_set() and gen == self._mac_gen:
                                    self._running = False
                                    self._last_detail = str(init_result["detail"])
                                    self.state_changed.emit(False, self._last_detail)
                                status_ready.set()
                                return
                        elif etype == "transcript" and self._running:
                            matched = self._match_wake_phrase(str(ev.get("text") or ""), phrases)
                            if matched:
                                now = time.monotonic()
                                if matched != last_cmd or (now - last_cmd_ts) >= 1.5:
                                    last_cmd = matched
                                    last_cmd_ts = now
                                    self.command_heard.emit(matched)
                except OSError:
                    break
                time.sleep(0.12)

        t = threading.Thread(target=_reader, daemon=True)
        self._mac_reader_thread = t
        t.start()

        status_ready.wait(timeout=2.2)
        if status_ready.is_set():
            if not bool(init_result["ok"]):
                self._stop_macos()
            return bool(init_result["ok"]), str(init_result["detail"])

        # Permission dialog likely awaiting user confirmation in macOS TCC; reader thread stays live.
        return (
            False,
            "Allow 'DropSort Voice' in the macOS Microphone & Speech permission prompt (or Mic Settings), then click Restart if needed.",
        )

    def _start_macos_legacy(self, phrases: Tuple[str, ...]) -> Tuple[bool, str]:
        try:
            host_app = get_macos_host_app_name()
            mic_perm = request_microphone_permission()

            objc = ctypes.cdll.LoadLibrary("/usr/lib/libobjc.A.dylib")
            ctypes.cdll.LoadLibrary("/System/Library/Frameworks/AppKit.framework/AppKit")

            objc.objc_getClass.argtypes = [ctypes.c_char_p]
            objc.objc_getClass.restype = ctypes.c_void_p
            objc.sel_registerName.argtypes = [ctypes.c_char_p]
            objc.sel_registerName.restype = ctypes.c_void_p
            objc.objc_allocateClassPair.argtypes = [ctypes.c_void_p, ctypes.c_char_p, ctypes.c_size_t]
            objc.objc_allocateClassPair.restype = ctypes.c_void_p
            objc.objc_registerClassPair.argtypes = [ctypes.c_void_p]
            objc.class_addMethod.argtypes = [ctypes.c_void_p, ctypes.c_void_p, ctypes.c_void_p, ctypes.c_char_p]
            objc.class_addMethod.restype = ctypes.c_bool

            def _send(restype, *argtypes):
                proto = ctypes.CFUNCTYPE(restype, ctypes.c_void_p, ctypes.c_void_p, *argtypes)
                return proto(ctypes.cast(objc.objc_msgSend, ctypes.c_void_p).value)

            rec_cls = objc.objc_getClass(b"NSSpeechRecognizer")
            arr_cls = objc.objc_getClass(b"NSMutableArray")
            str_cls = objc.objc_getClass(b"NSString")
            if not (rec_cls and arr_cls and str_cls):
                return False, "macOS speech framework unavailable"

            rec = _send(ctypes.c_void_p)(rec_cls, objc.sel_registerName(b"alloc"))
            rec = _send(ctypes.c_void_p)(rec, objc.sel_registerName(b"init"))
            if not rec:
                pack = inspect_macos_speech_pack_status()
                if pack.get("status") == "downloading":
                    return False, str(pack.get("detail") or "macOS is downloading the ~390 MB offline speech pack.")
                if mic_perm in ("denied", "undetermined"):
                    return (
                        False,
                        f"Enable Microphone for {host_app} in Privacy & Security → Microphone (macOS lists the host app running DropSort), then click Restart.",
                    )
                if pack.get("status") == "ready":
                    return (
                        False,
                        f"Microphone or Speech permission blocked for {host_app} in macOS System Settings.",
                    )
                return (
                    False,
                    f"Allow {host_app} in Mic Settings and enable Dictation / Speech Recognition in macOS System Settings (390 MB download), then click Restart.",
                )

            arr = _send(ctypes.c_void_p)(arr_cls, objc.sel_registerName(b"array"))
            sel_str = objc.sel_registerName(b"stringWithUTF8String:")
            sel_add = objc.sel_registerName(b"addObject:")
            for p in phrases:
                ns_s = _send(ctypes.c_void_p, ctypes.c_char_p)(str_cls, sel_str, p.encode("utf-8"))
                if ns_s:
                    _send(None, ctypes.c_void_p)(arr, sel_add, ns_s)

            _send(None, ctypes.c_void_p)(rec, objc.sel_registerName(b"setCommands:"), arr)
            _send(None, ctypes.c_bool)(rec, objc.sel_registerName(b"setListensInForegroundOnly:"), False)
            _send(None, ctypes.c_bool)(rec, objc.sel_registerName(b"setBlocksOtherRecognizers:"), False)

            del_cls = objc.objc_getClass(b"DropSortVoiceDelegate")
            if not del_cls:
                ns_obj = objc.objc_getClass(b"NSObject")
                del_cls = objc.objc_allocateClassPair(ns_obj, b"DropSortVoiceDelegate", 0)
                cb_proto = ctypes.CFUNCTYPE(None, ctypes.c_void_p, ctypes.c_void_p, ctypes.c_void_p, ctypes.c_void_p)
                listener_ref = self

                def _did_recognize(_self, _cmd, _sender, cmd_str_ptr) -> None:
                    if not listener_ref._running or not cmd_str_ptr:
                        return
                    try:
                        sel_utf8 = objc.sel_registerName(b"UTF8String")
                        raw_ptr = _send(ctypes.c_char_p)(cmd_str_ptr, sel_utf8)
                        if raw_ptr:
                            text = ctypes.string_at(raw_ptr).decode("utf-8", errors="ignore").strip()
                            if text:
                                listener_ref.command_heard.emit(text)
                    except Exception:
                        pass

                cb_imp = cb_proto(_did_recognize)
                self._mac_cb_ref = cb_imp
                objc.class_addMethod(
                    del_cls,
                    objc.sel_registerName(b"speechRecognizer:didRecognizeCommand:"),
                    ctypes.cast(cb_imp, ctypes.c_void_p),
                    b"v@:@@",
                )
                objc.objc_registerClassPair(del_cls)

            delegate = _send(ctypes.c_void_p)(del_cls, objc.sel_registerName(b"new"))
            _send(None, ctypes.c_void_p)(rec, objc.sel_registerName(b"setDelegate:"), delegate)
            _send(None)(rec, objc.sel_registerName(b"startListening"))

            self._mac_rec = rec
            self._mac_delegate = delegate
            return True, "Listening for 'drop …' commands"
        except Exception as exc:
            return False, f"macOS speech unavailable ({exc})"

    def _stop_macos(self) -> None:
        self._mac_gen += 1
        if self._mac_helper_pid:
            try:
                os.kill(self._mac_helper_pid, signal.SIGTERM)
            except OSError:
                pass
            self._mac_helper_pid = None
        if self._mac_log_path is not None:
            try:
                self._mac_log_path.unlink(missing_ok=True)
            except OSError:
                pass
            self._mac_log_path = None
        if not self._mac_rec:
            return
        try:
            objc = ctypes.cdll.LoadLibrary("/usr/lib/libobjc.A.dylib")
            objc.sel_registerName.argtypes = [ctypes.c_char_p]
            objc.sel_registerName.restype = ctypes.c_void_p
            fn_void = ctypes.CFUNCTYPE(None, ctypes.c_void_p, ctypes.c_void_p)(
                ctypes.cast(objc.objc_msgSend, ctypes.c_void_p).value
            )
            fn_void(self._mac_rec, objc.sel_registerName(b"stopListening"))
            fn_ptr = ctypes.CFUNCTYPE(None, ctypes.c_void_p, ctypes.c_void_p, ctypes.c_void_p)(
                ctypes.cast(objc.objc_msgSend, ctypes.c_void_p).value
            )
            fn_ptr(self._mac_rec, objc.sel_registerName(b"setDelegate:"), None)
        except Exception:
            pass
        self._mac_rec = None
        self._mac_delegate = None

    # ---- Windows System.Speech (Powershell inline grammar, 0 pip deps) ----
    def _start_windows(self, phrases: Tuple[str, ...]) -> Tuple[bool, str]:
        try:
            escaped = ",".join("'" + p.replace("'", "''") + "'" for p in phrases)
            ps_script = (
                "Add-Type -AssemblyName System.Speech; "
                "$eng = New-Object System.Speech.Recognition.SpeechRecognitionEngine; "
                "$eng.SetInputToDefaultAudioDevice(); "
                f"$choices = New-Object System.Speech.Recognition.Choices(@({escaped})); "
                "$gb = New-Object System.Speech.Recognition.GrammarBuilder($choices); "
                "$gram = New-Object System.Speech.Recognition.Grammar($gb); "
                "$eng.LoadGrammar($gram); "
                "$eng.RecognizeAsync([System.Speech.Recognition.RecognizeMode]::Multiple); "
                "Register-ObjectEvent -InputObject $eng -EventName SpeechRecognized -Action { "
                "  $t = $EventArgs.Result.Text; "
                "  if ($EventArgs.Result.Confidence -ge 0.55) { [Console]::Out.WriteLine($t); [Console]::Out.Flush() } "
                "} | Out-Null; "
                "while ($true) { Start-Sleep -Milliseconds 300 }"
            )
            creation_flags = getattr(subprocess, "CREATE_NO_WINDOW", 0x08000000)
            proc = subprocess.Popen(
                ["powershell", "-NoProfile", "-NonInteractive", "-Command", ps_script],
                stdout=subprocess.PIPE,
                stderr=subprocess.DEVNULL,
                text=True,
                creationflags=creation_flags,
            )
            self._win_proc = proc

            def _reader() -> None:
                assert proc.stdout is not None
                for line in proc.stdout:
                    if not self._running:
                        break
                    txt = line.strip()
                    if txt:
                        self.command_heard.emit(txt)

            t = threading.Thread(target=_reader, daemon=True, name="DropSortWinVoice")
            t.start()
            self._win_thread = t
            return True, "Listening for 'drop …' commands"
        except Exception as exc:
            return False, f"Windows speech unavailable ({exc})"

    def _stop_windows(self) -> None:
        proc = self._win_proc
        self._win_proc = None
        if proc is not None:
            try:
                proc.terminate()
                proc.wait(timeout=1.5)
            except Exception:
                try:
                    proc.kill()
                except Exception:
                    pass
