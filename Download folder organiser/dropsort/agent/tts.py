"""Offline spoken replies and audio cues for the DropSort agent (no extra dependencies)."""

from __future__ import annotations

import os
import re
import subprocess
import sys
from typing import List, Optional

from PySide6.QtCore import QObject, QTimer, Signal

_MAC_CUES = {
    "wake": "/System/Library/Sounds/Tink.aiff",
    "ok": "/System/Library/Sounds/Pop.aiff",
    "error": "/System/Library/Sounds/Basso.aiff",
}


def clean_for_speech(text: str, max_chars: int = 220) -> str:
    """Strip symbols that sound bad when read aloud and keep replies short."""
    t = (text or "").replace("“", "").replace("”", "").replace("…", ".").replace("•", ",")
    t = t.replace(" / ", " ").replace("—", ",")
    t = re.sub(r"[^\w\s.,!?'%:-]", " ", t)
    t = re.sub(r"\s+", " ", t).strip()
    if len(t) > max_chars:
        cut = t[:max_chars]
        t = cut[: cut.rfind(".") + 1] if "." in cut else cut
    return t


class AgentSpeaker(QObject):
    """Speaks replies with the OS voice (macOS `say`, Windows System.Speech) and plays cues.

    ``speaking_changed`` lets the voice listener ignore the microphone while the agent talks,
    so it never reacts to its own voice.
    """

    speaking_changed = Signal(bool)

    def __init__(self, parent: Optional[QObject] = None) -> None:
        super().__init__(parent)
        self._proc: Optional[subprocess.Popen] = None
        self._poll = QTimer(self)
        self._poll.setInterval(120)
        self._poll.timeout.connect(self._check_done)
        self._speaking = False

    @staticmethod
    def available() -> bool:
        if os.environ.get("QT_QPA_PLATFORM") == "offscreen":
            return False
        return sys.platform in ("darwin", "win32")

    @property
    def is_speaking(self) -> bool:
        return self._speaking

    def _cmd_for(self, text: str) -> Optional[List[str]]:
        if sys.platform == "darwin":
            return ["say", "-r", "200", text]
        if sys.platform == "win32":
            esc = text.replace("'", "''")
            return [
                "powershell", "-NoProfile", "-NonInteractive", "-Command",
                "Add-Type -AssemblyName System.Speech; "
                "$s = New-Object System.Speech.Synthesis.SpeechSynthesizer; $s.Rate = 1; "
                f"$s.Speak('{esc}')",
            ]
        return None

    def speak(self, text: str) -> None:
        if not self.available():
            return
        clean = clean_for_speech(text)
        if not clean:
            return
        self.stop()
        cmd = self._cmd_for(clean)
        if not cmd:
            return
        try:
            flags = getattr(subprocess, "CREATE_NO_WINDOW", 0) if sys.platform == "win32" else 0
            self._proc = subprocess.Popen(cmd, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL, creationflags=flags)
        except Exception:
            self._proc = None
            return
        self._set_speaking(True)
        self._poll.start()

    def stop(self) -> None:
        proc = self._proc
        self._proc = None
        if proc is not None and proc.poll() is None:
            try:
                proc.terminate()
            except Exception:
                pass
        self._poll.stop()
        self._set_speaking(False)

    def _check_done(self) -> None:
        if self._proc is None or self._proc.poll() is not None:
            self._proc = None
            self._poll.stop()
            self._set_speaking(False)

    def _set_speaking(self, val: bool) -> None:
        if val != self._speaking:
            self._speaking = val
            self.speaking_changed.emit(val)

    def play_cue(self, kind: str) -> None:
        """Short non-blocking earcon: 'wake' (heard you), 'ok' (done), 'error'."""
        if not self.available():
            return
        try:
            if sys.platform == "darwin":
                path = _MAC_CUES.get(kind)
                if path and os.path.exists(path):
                    subprocess.Popen(["afplay", "-v", "0.5", path], stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
            elif sys.platform == "win32":
                import winsound  # type: ignore

                tone = {"wake": winsound.MB_OK, "ok": winsound.MB_ICONASTERISK, "error": winsound.MB_ICONHAND}.get(kind, winsound.MB_OK)
                winsound.MessageBeep(tone)
        except Exception:
            pass
