"""Local Floating Folder Agent command intent parser & OS-native offline voice listener."""

from __future__ import annotations

import ctypes
import json
import os
import re
import subprocess
import sys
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


def inspect_macos_speech_pack_status() -> Dict[str, object]:
    """Inspect whether macOS's offline ~390 MB Speech Recognition pack is downloaded, downloading, or pending."""
    if sys.platform != "darwin" or os.environ.get("QT_QPA_PLATFORM") == "offscreen":
        return {"status": "ready", "downloaded_mb": 0.0, "expected_mb": 390.0, "percent": 100, "detail": "Ready"}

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

    # Check AssetsV2 speech folders / downloadDir activity while macOS fetches the pack silently
    uaf_dir = Path("/System/Library/AssetsV2/com_apple_MobileAsset_UAF_Speech_AutomaticSpeechRecognition")
    dl_dir = Path("/System/Library/AssetsV2/downloadDir")
    staging_dir = Path("/System/Library/AssetsV2/staging")
    dl_active = False
    newest_mtime = 0.0
    total_bytes = 0

    for probe_dir in (dl_dir, staging_dir, uaf_dir):
        try:
            if not probe_dir.exists():
                continue
            st = probe_dir.stat()
            newest_mtime = max(newest_mtime, st.st_mtime)
            if probe_dir == dl_dir and any(probe_dir.iterdir()):
                dl_active = True
        except OSError:
            pass

    try:
        if uaf_dir.exists():
            for p in uaf_dir.rglob("*"):
                if p.is_file():
                    total_bytes += p.stat().st_size
                    newest_mtime = max(newest_mtime, p.stat().st_mtime)
    except OSError:
        pass

    mb = round(total_bytes / (1024.0 * 1024.0), 1)
    recently_updated = newest_mtime > 0 and (time.time() - newest_mtime) < 180.0
    if dl_active or (mb > 0 and mb < 360.0 and recently_updated):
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

    return {
        "status": "downloading" if recently_updated else "pending",
        "downloaded_mb": mb,
        "expected_mb": 390.0,
        "percent": -1,
        "detail": "macOS downloads ~390 MB silently after clicking 'Download Now'; restart DropSort when finished.",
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

    # ---- macOS NSSpeechRecognizer (ctypes / AppKit, offline grammar) -----
    def _start_macos(self, phrases: Tuple[str, ...]) -> Tuple[bool, str]:
        try:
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
                if pack.get("status") == "ready":
                    return False, "Microphone or Speech permission blocked in macOS System Settings."
                return (
                    False,
                    "macOS needs the 390 MB Speech Recognition download or Microphone permission in System Settings.",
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
