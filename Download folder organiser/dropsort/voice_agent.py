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
from pathlib import Path
from typing import Callable, Dict, List, Optional, Tuple

from PySide6.QtCore import QObject, Signal

from dropsort.config import DropSortConfig

WAKE_PHRASES: Tuple[str, ...] = (
    "drop",
    "drops",
    "drop folder",
    "drop a folder",
    "drop an folder",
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


from dropsort.agent import rules_nlu as _rules_nlu  # noqa: E402
from dropsort.agent.rules_nlu import AgentIntent  # noqa: E402,F401  (re-exported for callers)


def _parse_duration_seconds(text: str) -> int:
    return _rules_nlu.parse_duration_seconds(text)


def parse_agent_command(raw_text: str, require_wake_word: bool = False, categories: Tuple[str, ...] = ()) -> AgentIntent:
    """Deterministically parse a natural or voice command (fuzzy wake word, slots, no LLM)."""
    return _rules_nlu.parse(raw_text, require_wake_word=require_wake_word, categories=categories)


def parse_agent_command_with_ai(raw_text: str, config: DropSortConfig, timeout: float = 8.0) -> AgentIntent:
    """Resolve a command with rules first, falling back to local Ollama tool-calling if permitted."""
    fast = parse_agent_command(raw_text, require_wake_word=False)
    if fast.action != "unknown":
        return fast
    llm = make_ollama_parser(config, timeout=timeout)
    if llm is None:
        return fast
    res = llm(raw_text)
    return res if res is not None else fast


def agent_ai_enabled(config: DropSortConfig) -> bool:
    """The agent may use local Ollama when the endpoint is allowed and any AI switch is on."""
    allowed, _reason = config.is_ai_endpoint_allowed(config.ollama_url)
    return bool(allowed) and bool(
        getattr(config, "agent_local_ai", True) or config.use_ollama_fallback or config.ai_smart_nesting
    )


def make_ollama_converser(config: DropSortConfig) -> Optional[Callable[..., Optional[str]]]:
    """Return a short conversational reply generator backed by local Ollama, or None."""
    if not agent_ai_enabled(config):
        return None
    from dropsort.agent.llm_nlu import converse_with_ollama

    def _call(text: str, facts: str = "", history=()) -> Optional[str]:
        return converse_with_ollama(text, facts=facts, history=history, url=config.ollama_url, model=config.ollama_model)

    return _call


def make_ollama_parser(config: DropSortConfig, timeout: float = 8.0) -> Optional[Callable[..., Optional[AgentIntent]]]:
    """Return a callable that asks local Ollama to pick an agent tool, or None if not allowed."""
    if not agent_ai_enabled(config):
        return None
    from dropsort.agent.llm_nlu import parse_with_ollama

    def _call(text: str, categories=(), state_summary: str = "", history=()) -> Optional[AgentIntent]:
        return parse_with_ollama(
            text,
            url=config.ollama_url,
            model=config.ollama_model,
            categories=categories,
            state_summary=state_summary,
            history=history,
            timeout=timeout,
        )

    return _call


def make_ollama_summarizer(config: DropSortConfig) -> Optional[Callable[[str, str], Optional[str]]]:
    """Return a document summarizer backed by local Ollama, or None if not allowed."""
    if not agent_ai_enabled(config):
        return None
    from dropsort.agent.llm_nlu import summarize_with_ollama

    return lambda text, filename: summarize_with_ollama(text, filename, url=config.ollama_url, model=config.ollama_model)


class UtteranceSegmenter:
    """Turn a stream of growing partial transcripts into complete utterances, each emitted once.

    Speech engines re-send the whole session transcript on every partial ("drop", "drop un",
    "drop undo", "drop undo", ...). Acting on partials fires commands early and repeatedly.
    The segmenter waits until the words stop changing (``stable_secs``) or the engine marks a
    result final, emits only the words not yet consumed in this session, then remembers them.
    """

    def __init__(self, stable_secs: float = 0.9) -> None:
        self.stable_secs = stable_secs
        self._session: object = None
        self._words: List[str] = []
        self._consumed = 0
        self._last_change = 0.0
        self._wake_seen = False  # "drop" was heard in this utterance, even if the engine later revised it away

    def reset(self) -> None:
        self._words = []
        self._consumed = 0
        self._wake_seen = False

    def _note_wake(self) -> None:
        from dropsort.agent.rules_nlu import has_leading_wake

        head = " ".join(self._words[self._consumed : self._consumed + 3])
        if head and has_leading_wake(head):
            self._wake_seen = True

    def _emit(self) -> Optional[str]:
        from dropsort.agent.rules_nlu import has_leading_wake, split_wake, normalize

        out = self.pending_text().strip()
        self._consumed = len(self._words)
        if out and self._wake_seen and not has_leading_wake(out) and not split_wake(normalize(out), anywhere=True)[0]:
            out = "drop " + out  # the engine dropped the wake word it had already heard
        self._wake_seen = False
        return out or None

    def discard_pending(self) -> None:
        """Forget anything heard so far (e.g. the agent's own voice while it was speaking)."""
        self._consumed = len(self._words)

    def pending_text(self) -> str:
        return " ".join(self._words[self._consumed :])

    def _looks_like_restart(self, words: List[str]) -> bool:
        """Engines without session ids: a transcript that no longer starts like the consumed one."""
        if len(words) < self._consumed:
            return True
        if not self._consumed:
            return False
        import difflib

        old = " ".join(self._words[: self._consumed]).lower()
        new = " ".join(words[: self._consumed]).lower()
        return difflib.SequenceMatcher(None, old, new).ratio() < 0.6

    def feed(self, text: str, final: bool, now: float, session: object = None) -> Optional[str]:
        words = (text or "").split()
        if session is not None and session != self._session:
            self._session = session
            self._consumed = 0
        elif self._looks_like_restart(words):
            self._consumed = 0
        if words != self._words:
            self._words = words
            self._last_change = now
            self._note_wake()
        if final:
            return self._emit()  # repeats of this final text are ignored (consumed)
        return None

    def tick(self, now: float) -> Optional[str]:
        if self._consumed >= len(self._words):
            return None
        if now - self._last_change < self.stable_secs:
            return None
        return self._emit()


def build_voice_vocabulary(categories: Tuple[str, ...] = ()) -> List[str]:
    """Phrases to bias the recognizer toward (commands + the user's own folder names)."""
    verbs = [
        "pause", "resume", "sort", "organize", "undo", "status", "how many pending files", "how many files",
        "pending", "mute", "unmute", "stop talking", "open", "find", "search", "move",
        "show", "help", "recap", "duplicates", "review", "always put", "yes", "no", "cancel",
        "screenshots", "PDFs", "invoices", "downloads", "last week", "today", "yesterday",
        "summarize", "total", "collect", "zip", "trash", "rename", "email it", "open it in Preview",
        "how much space", "tell me when", "older than", "then", "when I say",
    ]
    out: List[str] = ["drop", "hey drop", "dropsort", "drop folder"]
    for c in categories:  # the user's own folder names matter most
        for part in str(c).split("/"):
            part = part.strip()
            if part and part not in out:
                out.append(part)
    for v in verbs[:20]:
        out.append(f"drop {v}")
    for v in verbs:
        if v not in out:
            out.append(v)
    for ph in WAKE_PHRASES:
        if ph not in out:
            out.append(ph)
    return out[:100]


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

    command_heard = Signal(str)  # one complete utterance (full text, wake word included)
    partial_heard = Signal(str)  # live caption of what is being said right now
    hearing_changed = Signal(bool, float)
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
        self._suppressed = False
        self._suppress_until = 0.0
        self._discard_flag = False
        self._vocab: List[str] = list(WAKE_PHRASES)

    @property
    def is_listening(self) -> bool:
        return self._running

    @property
    def last_detail(self) -> str:
        return self._last_detail

    def set_vocabulary(self, phrases: List[str]) -> None:
        """Extra words (folder names, commands) to bias recognition; applied on next start()."""
        self._vocab = [p for p in phrases if p]

    def set_suppressed(self, suppressed: bool) -> None:
        """Ignore the microphone (e.g. while the agent itself is speaking)."""
        self._suppressed = bool(suppressed)
        self._discard_flag = True
        if not suppressed:
            self._suppress_until = time.monotonic() + 0.7

    def _is_muted(self) -> bool:
        return self._suppressed or time.monotonic() < self._suppress_until

    def _emit_utterance(self, text: str) -> None:
        if text and self._running and not self._is_muted():
            self.command_heard.emit(text)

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

        vocab = tuple(phrases or self._vocab or WAKE_PHRASES)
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
        vocab_path = log_path.with_suffix(".vocab.txt")
        try:
            vocab_path.write_text("\n".join(phrases), encoding="utf-8")
        except OSError:
            pass

        try:
            subprocess.Popen(
                [
                    "open",
                    "-n",
                    "-g",
                    str(helper_app),
                    "--args",
                    "--out",
                    str(log_path),
                    "--parent-pid",
                    str(os.getpid()),
                    "--vocab",
                    str(vocab_path),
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
            seg = UtteranceSegmenter()
            last_caption = ""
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
                        elif etype == "hearing" and self._running:
                            self.hearing_changed.emit(bool(ev.get("active")), float(ev.get("level") or 0.0))
                        elif etype == "transcript" and self._running:
                            if self._discard_flag:
                                self._discard_flag = False
                                seg.discard_pending()
                            if self._is_muted():
                                seg.feed(str(ev.get("text") or ""), False, time.monotonic(), ev.get("session"))
                                seg.discard_pending()
                                continue
                            self.hearing_changed.emit(True, 0.85)
                            done = seg.feed(
                                str(ev.get("text") or ""),
                                bool(ev.get("final")),
                                time.monotonic(),
                                ev.get("session"),
                            )
                            if done:
                                self._emit_utterance(done)
                                last_caption = ""
                                self.partial_heard.emit("")
                            else:
                                cap = seg.pending_text()
                                if cap != last_caption:
                                    last_caption = cap
                                    self.partial_heard.emit(cap)
                        elif etype == "utterance" and self._running:
                            # newer helper builds segment on-device; trust them directly
                            seg.reset()
                            self._emit_utterance(str(ev.get("text") or "").strip())
                            last_caption = ""
                            self.partial_heard.emit("")
                    done = seg.tick(time.monotonic())
                    if done:
                        self._emit_utterance(done)
                        if last_caption:
                            last_caption = ""
                            self.partial_heard.emit("")
                except OSError:
                    break
                time.sleep(0.08)

        t = threading.Thread(target=_reader, daemon=True)
        self._mac_reader_thread = t
        t.start()

        status_ready.wait(timeout=3.5)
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
                "$gram.Name = 'cmd'; $gram.Weight = 1.0; $gram.Priority = 1; "
                "$eng.LoadGrammar($gram); "
                # Free dictation so 'drop pause for 20 minutes' / 'drop find invoice' are heard in full.
                "try { $dict = New-Object System.Speech.Recognition.DictationGrammar; $dict.Name = 'dict'; "
                "$dict.Weight = 0.6; $eng.LoadGrammar($dict) } catch {} ; "
                "$eng.RecognizeAsync([System.Speech.Recognition.RecognizeMode]::Multiple); "
                "Register-ObjectEvent -InputObject $eng -EventName SpeechRecognized -Action { "
                "  $r = $EventArgs.Result; $t = $r.Text; "
                "  $min = 0.55; if ($r.Grammar.Name -eq 'dict') { $min = 0.30 }; "
                "  if ($r.Confidence -ge $min) { [Console]::Out.WriteLine($t); [Console]::Out.Flush() } "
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
                        self._emit_utterance(txt)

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
