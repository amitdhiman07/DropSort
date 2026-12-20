"""Offline spoken replies and audio cues for the DropSort agent (no extra dependencies)."""

from __future__ import annotations

import os
import re
import subprocess
import sys
from typing import List, Optional, Tuple

from PySide6.QtCore import QObject, QTimer, Signal

_MAC_CUES = {
    "wake": "/System/Library/Sounds/Tink.aiff",
    "ok": "/System/Library/Sounds/Pop.aiff",
    "error": "/System/Library/Sounds/Basso.aiff",
    "alarm": "/System/Library/Sounds/Glass.aiff",  # timers and due reminders
}


# ---------------------------------------------------------------------------- voices
# Novelty and old formant voices that sound robotic; never picked automatically.
_ROBOTIC = re.compile(
    r"^(?:Albert|Bad News|Bahh|Bells|Boing|Bubbles|Cellos|Wobble|Good News|Jester|Organ|Superstar|Trinoids|Whisper|Zarvox|"
    r"Fred|Junior|Ralph|Kathy|Eddy|Flo|Grandma|Grandpa|Reed|Rocko|Sandy|Shelley|Deranged|Hysterical|Pipe Organ)\b"
)
# Clear, natural-sounding built-in English voices, best first (Premium / Enhanced downloads beat all of these)
_GOOD = ("Samantha", "Karen", "Daniel", "Moira", "Tara", "Rishi", "Aman", "Tessa", "Fiona", "Serena", "Alex")
_VOICE_CACHE: dict = {}


def list_mac_voices() -> List[Tuple[str, str]]:
    """[(name, locale)] for installed English voices, from `say -v ?`."""
    if "voices" in _VOICE_CACHE:
        return _VOICE_CACHE["voices"]
    out: List[Tuple[str, str]] = []
    try:
        res = subprocess.run(["say", "-v", "?"], capture_output=True, text=True, timeout=5)
        for line in res.stdout.splitlines():
            m = re.match(r"^(?P<name>.+?)\s+(?P<loc>[a-z]{2}[_-][A-Z0-9]{2,3})\s+#", line)
            if m and m.group("loc").startswith("en"):
                out.append((m.group("name").strip(), m.group("loc")))
    except Exception:
        out = []
    _VOICE_CACHE["voices"] = out
    return out


def voice_quality(name: str) -> int:
    """Higher is more natural. Premium > Enhanced > good built-ins > others; robotic voices score 0."""
    if "(Premium)" in name:
        return 4
    if "(Enhanced)" in name:
        return 3
    base = name.split(" (")[0]
    if _ROBOTIC.match(base):
        return 0
    return 2 if base in _GOOD else 1


def _region() -> str:
    try:
        loc = subprocess.run(["defaults", "read", "-g", "AppleLocale"], capture_output=True, text=True, timeout=3).stdout
        m = re.search(r"rg=([a-z]{2})", loc) or re.search(r"_([A-Z]{2})", loc)
        return (m.group(1) if m else "").upper()
    except Exception:
        return ""


def pick_mac_voice(preferred: str = "") -> str:
    """The voice to speak with: the user's choice if installed, else the most natural one available."""
    voices = list_mac_voices()
    names = [n for n, _l in voices]
    if preferred and preferred in names:
        return preferred
    if not voices:
        return ""
    region = _VOICE_CACHE.setdefault("region", _region())
    order = {n: i for i, n in enumerate(_GOOD)}

    def score(v: Tuple[str, str]) -> Tuple[int, int, int]:
        name, loc = v
        return (voice_quality(name), 1 if region and loc.upper().endswith(region) else 0, -order.get(name.split(" (")[0], 99))

    best = max(voices, key=score)
    return best[0] if voice_quality(best[0]) > 0 else ""


def humanize(text: str) -> str:
    """Make a reply sound spoken rather than printed: 'Create X.docx (Word) in Docs?' -> 'Shall I create X in Docs?'"""
    first = (text or "").strip().split("\n")[0].strip()
    m = re.match(r"^(Create|Move|Sort|Remove|Delete|Rename|Replace|Save|Trash|Run|Bundle|Collect|Convert|Add)\b(.*\?)$", first)
    if m:
        first = f"Shall I {m.group(1).lower()}{m.group(2)}"
    rest = "\n".join((text or "").strip().split("\n")[1:]) if not m else ""
    return (first + ("\n" + rest if rest else "")).strip()


def clean_for_speech(text: str, max_chars: int = 220) -> str:
    """Strip symbols that sound bad when read aloud and keep replies short."""
    t = re.sub(r"\s*\((?:Word|Excel|Markdown|text|PDF|CSV)\)", "", text or "")
    t = re.sub(r"(\w)\.(?:docx|xlsx|xls|csv|tsv|md|txt|pdf|png|jpe?g|heic|zip|dmg)\b", r"\1", t, flags=re.I)  # "Goa.docx" -> "Goa"
    t = re.sub(r"\s*\([^)]{0,40}\)", "", t)  # asides in brackets aren't worth reading out
    t = re.sub(r"(?<=\w)[_]+(?=\w)", " ", t)  # "red_car" -> "red car"
    t = re.sub(r"\s*\n\s*(?=[a-z])", ", ", t)  # "red car\nin Downloads" -> "red car, in Downloads"
    t = t.replace("\n", ". ").replace(".. ", ". ").replace("?. ", "? ")
    t = t.replace("“", "").replace("”", "").replace("…", ".").replace("•", ",")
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
        self.current_text = ""  # what is being said right now (so the mic can tell our voice from yours)
        self.voice = ""  # "" = pick the most natural installed voice
        self.rate = 178  # words per minute: calm, conversational (macOS default is ~175-200)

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
            cmd = ["say", "-r", str(int(self.rate))]
            voice = pick_mac_voice(self.voice)
            if voice:
                cmd += ["-v", voice]
            # a short breath between sentences sounds far less mechanical
            return cmd + [re.sub(r"([.!?])\s+(?=\S)", r"\1 [[slnc 180]] ", text)]
        if sys.platform == "win32":
            esc = text.replace("'", "''")
            return [
                "powershell", "-NoProfile", "-NonInteractive", "-Command",
                "Add-Type -AssemblyName System.Speech; "
                "$s = New-Object System.Speech.Synthesis.SpeechSynthesizer; $s.Rate = 1; "
                f"$s.Speak('{esc}')",
            ]
        return None

    def speak(self, text: str, max_chars: int = 220) -> None:
        if not self.available():
            return
        clean = clean_for_speech(text, max_chars=max_chars)
        if not clean:
            return
        self.stop()
        self.current_text = clean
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
