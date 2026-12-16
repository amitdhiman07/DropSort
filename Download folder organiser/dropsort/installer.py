"""Interactive cross-platform terminal installer & setup wizard for DropSort (pure stdlib)."""

from __future__ import annotations

import argparse
import ctypes
import json
import os
import platform
import re
import shutil
import subprocess
import sys
import tempfile
import threading
import time
import urllib.error
import urllib.request
from pathlib import Path
from typing import Callable, List, Optional, Tuple

from dropsort import __app_name__, __creators__, __version__
from dropsort.config import DropSortConfig
from dropsort.platform_utils import get_os_name

OLLAMA_DEFAULT_URL = "http://localhost:11434"
AI_MODEL_CHOICES = {
    "1": ("llama3.2", "Llama 3.2 (3B)", "~2.0 GB"),
    "2": ("llama3.2:1b", "Llama 3.2 Lite (1B)", "~1.3 GB"),
    "3": ("", "Skip AI (Rules + PDF/OCR only)", "0 MB"),
}
INSTALLER_AVATAR_CHOICES: List[Tuple[str, str, str]] = [
    ("fox", "Sunny Fox", "#FFE8D6"),
    ("panda", "Mint Panda", "#DCF7EA"),
    ("cat", "Sky Kitty", "#DFF0FF"),
    ("owl", "Cozy Owl", "#FFF2CC"),
    ("bunny", "Lilac Bunny", "#EFE5FF"),
    ("robot", "Cobalt Bot", "#E0F7FA"),
    ("bear", "Honey Bear", "#FFE3DC"),
    ("koala", "Berry Koala", "#FCE4EC"),
]
VALID_AVATAR_IDS = {aid for aid, _, _ in INSTALLER_AVATAR_CHOICES}


# Optional observer for progress events, used by the browser-based setup UI (setup_web.py).
# Signature: sink(kind, value, message) where kind is "progress" (value=pct int)
# or "finish" (value=ok bool).
_PROGRESS_SINK: Optional[Callable[[str, object, str], None]] = None


def set_progress_sink(sink: Optional[Callable[[str, object, str], None]]) -> None:
    """Route installer progress updates to a callback (None restores terminal-only output)."""
    global _PROGRESS_SINK
    _PROGRESS_SINK = sink


def _emit(kind: str, value: object, message: str) -> None:
    sink = _PROGRESS_SINK
    if sink is not None:
        try:
            sink(kind, value, message)
        except Exception:
            pass


class _Ansi:
    """Adaptive ANSI formatting enabled on macOS, Linux, and Windows 10/11 consoles."""

    def __init__(self, enabled: bool) -> None:
        self.enabled = enabled

    def _w(self, code: str, text: str) -> str:
        return f"\033[{code}m{text}\033[0m" if self.enabled else text

    def bold(self, text: str) -> str:
        return self._w("1", text)

    def dim(self, text: str) -> str:
        return self._w("2", text)

    def blue(self, text: str) -> str:
        return self._w("94", text)

    def cyan(self, text: str) -> str:
        return self._w("96", text)

    def green(self, text: str) -> str:
        return self._w("92", text)

    def yellow(self, text: str) -> str:
        return self._w("93", text)

    def red(self, text: str) -> str:
        return self._w("91", text)


def _enable_windows_ansi() -> bool:
    if sys.platform != "win32":
        return True
    try:
        kernel32 = ctypes.windll.kernel32
        handle = kernel32.GetStdHandle(-11)  # STD_OUTPUT_HANDLE
        mode = ctypes.c_uint32()
        if kernel32.GetConsoleMode(handle, ctypes.byref(mode)):
            # ENABLE_VIRTUAL_TERMINAL_PROCESSING = 0x0004
            return bool(kernel32.SetConsoleMode(handle, mode.value | 0x0004))
    except Exception:
        pass
    return False


def _supports_tty() -> bool:
    try:
        if not sys.stdout.isatty():
            return False
        if sys.platform == "win32":
            return _enable_windows_ansi()
        return True
    except Exception:
        return False


def _detect_ram_gb() -> Optional[float]:
    """Return physical system memory in GiB across macOS, Windows, and Linux."""
    try:
        if sys.platform == "win32":
            class _MemStatus(ctypes.Structure):
                _fields_ = [
                    ("dwLength", ctypes.c_uint32),
                    ("dwMemoryLoad", ctypes.c_uint32),
                    ("ullTotalPhys", ctypes.c_uint64),
                    ("ullAvailPhys", ctypes.c_uint64),
                    ("ullTotalPageFile", ctypes.c_uint64),
                    ("ullAvailPageFile", ctypes.c_uint64),
                    ("ullTotalVirtual", ctypes.c_uint64),
                    ("ullAvailVirtual", ctypes.c_uint64),
                    ("sullAvailExtendedVirtual", ctypes.c_uint64),
                ]

            stat = _MemStatus()
            stat.dwLength = ctypes.sizeof(_MemStatus)
            if ctypes.windll.kernel32.GlobalMemoryStatusEx(ctypes.byref(stat)):
                return stat.ullTotalPhys / (1024**3)
        elif hasattr(os, "sysconf"):
            pages = os.sysconf("SC_PHYS_PAGES")
            page_sz = os.sysconf("SC_PAGE_SIZE")
            if pages > 0 and page_sz > 0:
                return (pages * page_sz) / (1024**3)
    except Exception:
        pass
    return None


def _platform_summary() -> str:
    os_name = get_os_name()
    arch = platform.machine() or "unknown"
    py_ver = platform.python_version()
    if os_name == "macos":
        mac_ver = platform.mac_ver()[0] or platform.release()
        os_label = f"macOS {mac_ver}"
    elif os_name == "windows":
        os_label = f"Windows {platform.release()}"
    else:
        os_label = f"Linux ({platform.release()})"
    ram = _detect_ram_gb()
    ram_txt = f"  •  {ram:.0f} GB RAM" if ram else ""
    return f"{os_label} ({arch})  •  Python {py_ver}{ram_txt}"


def _venv_python(project_root: Path) -> Path:
    if sys.platform == "win32":
        return project_root / ".venv" / "Scripts" / "python.exe"
    return project_root / ".venv" / "bin" / "python3"


def _venv_is_healthy(project_root: Path) -> bool:
    vpy = _venv_python(project_root)
    if not vpy.exists():
        return False
    try:
        res = subprocess.run(
            [
                str(vpy),
                "-c",
                "import sys, PySide6, watchdog, pypdf, PIL; raise SystemExit(0 if sys.version_info >= (3, 9) else 1)",
            ],
            capture_output=True,
            timeout=15,
            check=False,
        )
        return res.returncode == 0
    except Exception:
        return False


def _format_bar(pct: int, width: int = 24) -> str:
    clamped = max(0, min(100, pct))
    filled = int(round((clamped / 100.0) * width))
    return f"[{'#' * filled}{'-' * (width - filled)}] {clamped:3d}%"


def _render_progress_line(
    ansi: _Ansi,
    pct: int,
    status: str,
    elapsed_s: float,
    spinner_idx: int,
    tty: bool,
) -> None:
    _emit("progress", pct, status)
    frames = ("|", "/", "-", "\\")
    spin = frames[spinner_idx % len(frames)]
    bar = _format_bar(pct)
    mins, secs = divmod(int(elapsed_s), 60)
    clean_status = (status or "Working...")[:46]
    line = f"  {ansi.cyan(spin)} {ansi.blue(bar)}  {clean_status:<46} {ansi.dim(f'{mins:02d}:{secs:02d}')}"
    if tty:
        sys.stdout.write(f"\r{line}\033[K")
        sys.stdout.flush()


def _finish_progress_line(ansi: _Ansi, ok: bool, msg: str, elapsed_s: float, tty: bool) -> None:
    _emit("finish", ok, msg)
    mins, secs = divmod(int(elapsed_s), 60)
    badge = ansi.green("[OK]") if ok else ansi.red("[FAIL]")
    tail = ansi.dim(f"({mins:02d}:{secs:02d})")
    if tty:
        sys.stdout.write(f"\r  {badge} {msg:<58} {tail}\033[K\n")
        sys.stdout.flush()
    else:
        print(f"  {badge} {msg} ({mins:02d}:{secs:02d})")


def _run_with_progress(
    cmd: List[str],
    label: str,
    ansi: _Ansi,
    log_path: Path,
    progress_parser: Optional[Callable[[str, int], Tuple[int, str]]] = None,
    cwd: Optional[Path] = None,
    env: Optional[dict] = None,
) -> Tuple[bool, List[str]]:
    """Run subprocess while displaying a clean animated progress bar and saving full output to log_path."""
    tty = ansi.enabled
    state = {"pct": 5, "msg": label, "done": False}
    tail_lines: List[str] = []
    start_ts = time.monotonic()

    if not tty:
        print(f"  -> {label}...")

    try:
        proc = subprocess.Popen(
            cmd,
            cwd=str(cwd) if cwd else None,
            env=env,
            stdout=subprocess.PIPE,
            stderr=subprocess.STDOUT,
            text=True,
            encoding="utf-8",
            errors="replace",
            bufsize=1,
        )
    except Exception as exc:
        _finish_progress_line(ansi, False, f"{label}: {exc}", 0.0, tty)
        return False, [str(exc)]

    def _reader() -> None:
        assert proc.stdout is not None
        with log_path.open("a", encoding="utf-8", errors="replace") as log_f:
            log_f.write(f"\n=== {label}: {' '.join(cmd)} ===\n")
            for raw in proc.stdout:
                log_f.write(raw)
                stripped = raw.strip()
                if not stripped:
                    continue
                tail_lines.append(stripped)
                if len(tail_lines) > 25:
                    del tail_lines[0]
                if progress_parser:
                    new_pct, new_msg = progress_parser(stripped, state["pct"])
                    state["pct"] = max(state["pct"], min(99, new_pct))
                    if new_msg:
                        state["msg"] = new_msg
        state["done"] = True

    t = threading.Thread(target=_reader, daemon=True)
    t.start()

    tick = 0
    while not state["done"] or proc.poll() is None:
        if tick > 0 and state["pct"] < 92 and tick % 12 == 0:
            state["pct"] += 1
        _render_progress_line(ansi, state["pct"], state["msg"], time.monotonic() - start_ts, tick, tty)
        tick += 1
        time.sleep(0.1)

    t.join(timeout=2.0)
    rc = proc.wait()
    elapsed = time.monotonic() - start_ts
    ok = rc == 0
    _finish_progress_line(ansi, ok, label if ok else f"{label} failed", elapsed, tty)
    return ok, tail_lines


def _pip_progress_parser(line: str, cur_pct: int) -> Tuple[int, str]:
    low = line.lower()
    if low.startswith("collecting "):
        pkg = line[11:].split()[0].split(">")[0].split("=")[0]
        return min(68, cur_pct + 7), f"Resolving {pkg}..."
    if low.startswith("downloading "):
        pkg = Path(line[12:].split()[0]).name
        return min(82, cur_pct + 8), f"Downloading {pkg}..."
    if "installing collected packages" in low:
        return 88, "Installing packages into .venv..."
    if low.startswith("successfully installed"):
        return 98, "Finalizing packages..."
    return cur_pct, ""


def ensure_venv_and_deps(project_root: Path, ansi: _Ansi, log_path: Path) -> Tuple[bool, str]:
    """Create or repair .venv and install DropSort packages cleanly without terminal spam."""
    if _venv_is_healthy(project_root):
        _finish_progress_line(ansi, True, "Runtime environment ready (.venv verified)", 0.0, ansi.enabled)
        return True, "Runtime verified"

    venv_dir = project_root / ".venv"
    if venv_dir.exists():
        shutil.rmtree(venv_dir, ignore_errors=True)

    ok, tail = _run_with_progress(
        [sys.executable, "-m", "venv", str(venv_dir)],
        "Creating isolated Python environment (.venv)",
        ansi,
        log_path,
    )
    if not ok:
        return False, "\n".join(tail[-8:]) or "Failed to create .venv"

    vpy = _venv_python(project_root)
    env = os.environ.copy()
    env.setdefault("PIP_DISABLE_PIP_VERSION_CHECK", "1")
    mac_pem = Path("/etc/ssl/cert.pem")
    if sys.platform == "darwin" and mac_pem.exists():
        env.setdefault("SSL_CERT_FILE", str(mac_pem))

    # Best-effort pip upgrade (non-fatal if offline cache or proxy restriction)
    _run_with_progress(
        [str(vpy), "-m", "pip", "install", "--upgrade", "pip"],
        "Updating package installer (pip)",
        ansi,
        log_path,
        cwd=project_root,
        env=env,
    )

    req_file = project_root / "requirements.txt"
    ok, tail = _run_with_progress(
        [str(vpy), "-m", "pip", "install", "-r", str(req_file)],
        "Installing DropSort dependencies (PySide6, watchdog, pypdf, Pillow)",
        ansi,
        log_path,
        progress_parser=_pip_progress_parser,
        cwd=project_root,
        env=env,
    )
    if not ok or not _venv_is_healthy(project_root):
        shutil.rmtree(venv_dir, ignore_errors=True)
        return False, "\n".join(tail[-10:]) or f"Dependency install failed. See {log_path}"
    return True, "Dependencies installed"


def find_ollama_binary() -> Optional[str]:
    direct = shutil.which("ollama")
    if direct:
        return direct
    candidates = [
        Path("/Applications/Ollama.app/Contents/Resources/ollama"),
        Path("/opt/homebrew/bin/ollama"),
        Path("/usr/local/bin/ollama"),
    ]
    if sys.platform == "win32":
        local_app = os.environ.get("LOCALAPPDATA", "")
        if local_app:
            candidates.append(Path(local_app) / "Programs" / "Ollama" / "ollama.exe")
    for cand in candidates:
        if cand.exists():
            return str(cand)
    return None


def is_ollama_running(base_url: str = OLLAMA_DEFAULT_URL, timeout: float = 2.0) -> bool:
    try:
        req = urllib.request.Request(f"{base_url.rstrip('/')}/api/tags", method="GET")
        with urllib.request.urlopen(req, timeout=timeout) as resp:
            return resp.status == 200
    except Exception:
        return False


def start_ollama_service(ollama_bin: Optional[str] = None, base_url: str = OLLAMA_DEFAULT_URL) -> bool:
    if is_ollama_running(base_url):
        return True
    exe = ollama_bin or find_ollama_binary()
    if not exe:
        return False
    kwargs: dict = {"stdout": subprocess.DEVNULL, "stderr": subprocess.DEVNULL}
    if sys.platform == "win32":
        kwargs["creationflags"] = getattr(subprocess, "DETACHED_PROCESS", 0x00000008)
    else:
        kwargs["start_new_session"] = True
    try:
        if sys.platform == "darwin" and Path("/Applications/Ollama.app").exists():
            subprocess.Popen(["open", "-g", "-a", "Ollama"], **kwargs)
        else:
            subprocess.Popen([exe, "serve"], **kwargs)
    except Exception:
        return False

    for _ in range(25):
        if is_ollama_running(base_url, timeout=1.0):
            return True
        time.sleep(0.4)
    return False


def install_ollama_binary(ansi: _Ansi, log_path: Path) -> Tuple[bool, str]:
    """Install Ollama across macOS, Windows, or Linux."""
    os_name = get_os_name()
    if os_name == "macos":
        if shutil.which("brew"):
            ok, tail = _run_with_progress(
                ["brew", "install", "--cask", "ollama"],
                "Installing Ollama via Homebrew",
                ansi,
                log_path,
            )
            if ok and find_ollama_binary():
                return True, "Installed via Homebrew"
        zip_path = Path(tempfile.gettempdir()) / "Ollama-darwin.zip"
        ok, tail = _run_with_progress(
            ["curl", "-fSL", "https://ollama.com/download/Ollama-darwin.zip", "-o", str(zip_path)],
            "Downloading Ollama for macOS",
            ansi,
            log_path,
        )
        if not ok:
            return False, "\n".join(tail[-6:]) or "Download failed"
        ok, tail = _run_with_progress(
            ["/usr/bin/ditto", "-xk", str(zip_path), "/Applications"],
            "Installing Ollama.app into /Applications",
            ansi,
            log_path,
        )
        try:
            zip_path.unlink(missing_ok=True)
        except Exception:
            pass
        return ok and bool(find_ollama_binary()), "\n".join(tail[-6:])

    if os_name == "windows":
        if shutil.which("winget"):
            ok, tail = _run_with_progress(
                [
                    "winget",
                    "install",
                    "-e",
                    "--id",
                    "Ollama.Ollama",
                    "--accept-package-agreements",
                    "--accept-source-agreements",
                ],
                "Installing Ollama via winget",
                ansi,
                log_path,
            )
            if ok and find_ollama_binary():
                return True, "Installed via winget"
        inst_exe = Path(tempfile.gettempdir()) / "OllamaSetup.exe"
        ok, tail = _run_with_progress(
            ["curl.exe", "-fSL", "https://ollama.com/download/OllamaSetup.exe", "-o", str(inst_exe)],
            "Downloading OllamaSetup.exe",
            ansi,
            log_path,
        )
        if not ok:
            return False, "\n".join(tail[-6:]) or "Download failed"
        ok, tail = _run_with_progress(
            [str(inst_exe), "/VERYSILENT", "/NORESTART"],
            "Installing Ollama on Windows",
            ansi,
            log_path,
        )
        try:
            inst_exe.unlink(missing_ok=True)
        except Exception:
            pass
        return ok and bool(find_ollama_binary()), "\n".join(tail[-6:])

    # Linux
    ok, tail = _run_with_progress(
        ["/bin/sh", "-c", "curl -fsSL https://ollama.com/install.sh | sh"],
        "Installing Ollama on Linux",
        ansi,
        log_path,
    )
    return ok and bool(find_ollama_binary()), "\n".join(tail[-6:])


def pull_ollama_model(
    model: str,
    ansi: _Ansi,
    log_path: Path,
    base_url: str = OLLAMA_DEFAULT_URL,
) -> Tuple[bool, str]:
    """Pull an Ollama model using streaming /api/pull JSON progress, falling back to CLI."""
    tty = ansi.enabled
    start_ts = time.monotonic()
    label = f"Downloading AI model ({model})"
    if not tty:
        print(f"  -> {label}...")

    try:
        payload = json.dumps({"name": model, "stream": True}).encode("utf-8")
        req = urllib.request.Request(
            f"{base_url.rstrip('/')}/api/pull",
            data=payload,
            headers={"Content-Type": "application/json"},
            method="POST",
        )
        tick = 0
        with urllib.request.urlopen(req, timeout=1800) as resp:
            for raw_line in resp:
                line = raw_line.decode("utf-8", errors="replace").strip()
                if not line:
                    continue
                obj = json.loads(line)
                if obj.get("error"):
                    _finish_progress_line(ansi, False, str(obj["error"]), time.monotonic() - start_ts, tty)
                    return False, str(obj["error"])
                status = str(obj.get("status") or "Pulling model...")
                total = int(obj.get("total") or 0)
                completed = int(obj.get("completed") or 0)
                pct = int((completed / total) * 100) if total > 0 else min(95, tick * 5)
                if total > 0:
                    mb_done = completed / (1024 * 1024)
                    mb_tot = total / (1024 * 1024)
                    msg = f"{model}: {mb_done:.0f}/{mb_tot:.0f} MB"
                else:
                    msg = f"{model}: {status}"
                _render_progress_line(ansi, pct, msg, time.monotonic() - start_ts, tick, tty)
                tick += 1
        _finish_progress_line(ansi, True, f"AI model {model} ready", time.monotonic() - start_ts, tty)
        return True, f"{model} ready"
    except Exception:
        exe = find_ollama_binary()
        if not exe:
            return False, "Ollama CLI not found"
        ok, tail = _run_with_progress([exe, "pull", model], label, ansi, log_path)
        return ok, ("\n".join(tail[-6:]) if not ok else f"{model} ready")


def apply_installer_preferences(
    privacy_consent: bool,
    ollama_model: Optional[str],
    config_path: Optional[Path] = None,
    user_name: Optional[str] = None,
    user_avatar: Optional[str] = None,
) -> None:
    """Persist installer consent, profile name/avatar, and optional AI model into DropSortConfig."""
    cfg = DropSortConfig.load(config_path)
    if privacy_consent:
        cfg.privacy_consent_accepted = True
    if user_name is not None:
        cfg.user_name = str(user_name).strip()
    if user_avatar is not None and str(user_avatar).strip() in VALID_AVATAR_IDS:
        cfg.user_avatar = str(user_avatar).strip()
    if ollama_model:
        cfg.use_ollama_fallback = True
        cfg.ai_smart_nesting = True
        cfg.ollama_model = ollama_model
    cfg.save(config_path)


def setup_os_shortcuts(project_root: Path, ansi: _Ansi) -> Tuple[bool, str]:
    """Create Desktop / Application Menu shortcut or clear macOS quarantine cleanly."""
    os_name = get_os_name()
    if os_name == "macos":
        app_bundle = project_root / "DropSort.app"
        cmd_file = project_root / "Launch DropSort.command"
        if shutil.which("xattr"):
            subprocess.run(
                ["xattr", "-dr", "com.apple.quarantine", str(app_bundle), str(cmd_file)],
                capture_output=True,
                check=False,
            )
        for exe in (app_bundle / "Contents" / "MacOS" / "DropSort", cmd_file):
            if exe.exists():
                try:
                    exe.chmod(exe.stat().st_mode | 0o755)
                except OSError:
                    pass
        _finish_progress_line(ansi, True, "macOS app bundle & launcher ready", 0.0, ansi.enabled)
        return True, "DropSort.app & Launch DropSort.command"

    if os_name == "windows":
        vbs_launcher = project_root / "Launch DropSort.vbs"
        icon_file = project_root / "dropsort" / "ui" / "dropsort_icon.ico"
        shortcut_script = Path(tempfile.gettempdir()) / f"dropsort_shortcut_{os.getpid()}.vbs"
        lines = [
            'Set ws = CreateObject("WScript.Shell")',
            'Set fso = CreateObject("Scripting.FileSystemObject")',
            f'rootDir = "{str(project_root)}"',
            'desktopDir = ws.SpecialFolders("Desktop")',
            'Set sc = ws.CreateShortcut(desktopDir & "\\DropSort.lnk")',
            f'sc.TargetPath = "{str(vbs_launcher)}"',
            'sc.WorkingDirectory = rootDir',
            f'sc.IconLocation = "{str(icon_file)},0"',
            'sc.Description = "DropSort - Smart Downloads Organizer"',
            'sc.Save',
        ]
        try:
            shortcut_script.write_text("\n".join(lines), encoding="utf-8")
            res = subprocess.run(
                ["cscript", "//nologo", str(shortcut_script)],
                capture_output=True,
                text=True,
                timeout=10,
                check=False,
            )
            shortcut_script.unlink(missing_ok=True)
            ok = res.returncode == 0
            _finish_progress_line(
                ansi,
                ok,
                "Desktop shortcut created (DropSort.lnk)" if ok else "Desktop shortcut skipped",
                0.0,
                ansi.enabled,
            )
            return ok, "Desktop\\DropSort.lnk"
        except Exception as exc:
            _finish_progress_line(ansi, False, f"Shortcut skipped ({exc})", 0.0, ansi.enabled)
            return False, str(exc)

    # Linux .desktop menu entry
    app_dir = Path.home() / ".local" / "share" / "applications"
    app_dir.mkdir(parents=True, exist_ok=True)
    desktop_file = app_dir / "dropsort.desktop"
    vpy = _venv_python(project_root)
    icon_file = project_root / "dropsort" / "ui" / "dropsort_icon.png"
    desktop_file.write_text(
        "\n".join(
            [
                "[Desktop Entry]",
                "Type=Application",
                "Name=DropSort",
                "Comment=Smart Downloads Organiser",
                f"Path={project_root}",
                f"Exec={vpy} -m dropsort",
                f"Icon={icon_file}",
                "Terminal=false",
                "Categories=Utility;",
                "StartupNotify=true",
                "",
            ]
        ),
        encoding="utf-8",
    )
    desktop_file.chmod(0o755)
    if shutil.which("update-desktop-database"):
        subprocess.run(["update-desktop-database", str(app_dir)], capture_output=True, check=False)
    _finish_progress_line(ansi, True, "Application menu shortcut installed", 0.0, ansi.enabled)
    return True, str(desktop_file)


def launch_dropsort_app(project_root: Path) -> bool:
    """Start DropSort detached in background and confirm it did not immediately crash."""
    vpy = _venv_python(project_root)
    exe = str(vpy)
    env = os.environ.copy()
    env["PYTHONPATH"] = str(project_root)
    env["PYTHONUNBUFFERED"] = "1"
    log_path = Path(tempfile.gettempdir()) / "dropsort.log"
    kwargs: dict = {"cwd": str(project_root), "env": env}
    if sys.platform == "win32":
        pyw = vpy.with_name("pythonw.exe")
        if pyw.exists():
            exe = str(pyw)
        kwargs["creationflags"] = getattr(subprocess, "DETACHED_PROCESS", 0x00000008)
    else:
        kwargs["start_new_session"] = True
        log_fh = log_path.open("wb")
        kwargs["stdout"] = log_fh
        kwargs["stderr"] = subprocess.STDOUT

    proc = subprocess.Popen([exe, "-m", "dropsort"], **kwargs)
    time.sleep(1.4)
    rc = proc.poll()
    # rc == 0 happens if another single-instance DropSort window was focused and exited cleanly
    return rc is None or rc == 0


def _prompt_consent(ansi: _Ansi) -> bool:
    print(ansi.bold("  [1/5] Privacy & Local Data Consent"))
    print(ansi.dim("  ------------------------------------------------------------"))
    print("  DropSort runs 100% locally on your device.")
    print("  Files, PDFs, OCR text, history, and optional local AI never")
    print("  leave your computer or get uploaded to any external server.")
    print(ansi.dim("  ------------------------------------------------------------"))
    while True:
        reply = input(ansi.bold("  Do you understand and consent to proceed? [y/N]: ")).strip().lower()
        if reply in ("y", "yes"):
            print()
            return True
        if reply in ("", "n", "no"):
            print(ansi.yellow("\n  Setup cancelled — consent is required to continue."))
            return False
        print(ansi.dim("  Please enter Y to consent or N to cancel."))


def _prompt_ai_choice(ansi: _Ansi) -> str:
    ram = _detect_ram_gb()
    rec_key = "1" if (ram is None or ram >= 14.0) else "2"
    ollama_state = (
        ansi.green("Installed") if find_ollama_binary() else ansi.dim("Will install automatically")
    )
    print(ansi.bold("  [2/5] Local AI Smart Sorting (Optional)"))
    print(f"  Ollama status: {ollama_state}")
    for key in ("1", "2", "3"):
        model_id, label, size_txt = AI_MODEL_CHOICES[key]
        rec_tag = ansi.green(" (Recommended)") if key == rec_key else ""
        print(f"    {ansi.bold(f'[{key}]')} {label:<30} {ansi.dim(size_txt)}{rec_tag}")
    while True:
        reply = input(ansi.bold(f"  Select option [1/2/3] (default {rec_key}): ")).strip() or rec_key
        if reply in AI_MODEL_CHOICES:
            print()
            return AI_MODEL_CHOICES[reply][0]
        print(ansi.dim("  Please choose 1, 2, or 3."))


def _prompt_profile_choice(ansi: _Ansi) -> Tuple[Optional[str], Optional[str]]:
    print(ansi.bold("  Personalize Profile (Optional)"))
    try:
        name_val = input(ansi.bold("  Your display name (press Enter to set later): ")).strip()
        opts = ", ".join(f"[{i + 1}] {label}" for i, (_aid, label, _bg) in enumerate(INSTALLER_AVATAR_CHOICES))
        print(f"  Avatars: {opts}")
        av_raw = input(ansi.bold("  Choose avatar [1-8] (default 1 Sunny Fox): ")).strip()
    except (EOFError, StopIteration):
        print()
        return None, None
    print()
    chosen_avatar: Optional[str] = "fox"
    if av_raw.isdigit() and 1 <= int(av_raw) <= len(INSTALLER_AVATAR_CHOICES):
        chosen_avatar = INSTALLER_AVATAR_CHOICES[int(av_raw) - 1][0]
    return (name_val if name_val else None), chosen_avatar


def run_installer(
    project_root: Path,
    non_interactive: bool = False,
    no_launch: bool = False,
) -> int:
    ansi = _Ansi(_supports_tty())
    log_path = Path(tempfile.gettempdir()) / "dropsort_setup.log"
    try:
        log_path.write_text("", encoding="utf-8")
    except OSError:
        pass

    print()
    print(ansi.bold(f"  {__app_name__} Installer  v{__version__}"))
    print(ansi.dim(f"  Created by {__creators__}"))
    print(ansi.dim(f"  {_platform_summary()}"))
    print()

    consent_marker = project_root / ".venv" / ".consent_accepted"
    selected_model = ""
    chosen_name: Optional[str] = None
    chosen_avatar: Optional[str] = None

    if not non_interactive:
        if not consent_marker.exists():
            if not _prompt_consent(ansi):
                return 1
        selected_model = _prompt_ai_choice(ansi)
        chosen_name, chosen_avatar = _prompt_profile_choice(ansi)

    print(ansi.bold("  [3/5] Installing DropSort Runtime & Dependencies"))
    ok, err_msg = ensure_venv_and_deps(project_root, ansi, log_path)
    if not ok:
        print(ansi.red("\n  Setup failed while installing Python dependencies:"))
        for ln in err_msg.splitlines():
            print(f"    {ln}")
        print(ansi.dim(f"\n  Full log saved at: {log_path}"))
        return 1

    consent_marker.parent.mkdir(parents=True, exist_ok=True)
    if not non_interactive:
        consent_marker.write_text("accepted\n", encoding="utf-8")

    print()
    print(ansi.bold("  [4/5] Configuring Local AI (Ollama)"))
    if selected_model:
        if not find_ollama_binary():
            ok_ol, ol_err = install_ollama_binary(ansi, log_path)
            if not ok_ol:
                print(ansi.yellow(f"  [!] Could not install Ollama automatically ({ol_err}). You can enable it later in Settings."))
                selected_model = ""
        if selected_model and not start_ollama_service():
            print(ansi.yellow("  [!] Ollama service did not respond in time. Start Ollama later and pull the model from Settings."))
            selected_model = ""
        if selected_model:
            ok_pull, pull_err = pull_ollama_model(selected_model, ansi, log_path)
            if not ok_pull:
                print(ansi.yellow(f"  [!] Model download paused ({pull_err}). You can retry anytime from Settings."))
                selected_model = ""
    else:
        _finish_progress_line(ansi, True, "Skipped AI model (Rules + PDF/OCR sorting enabled)", 0.0, ansi.enabled)

    apply_installer_preferences(
        privacy_consent=not non_interactive,
        ollama_model=selected_model or None,
        user_name=chosen_name,
        user_avatar=chosen_avatar,
    )

    print()
    print(ansi.bold("  [5/5] Finalizing Shortcuts & Launcher"))
    _, shortcut_desc = setup_os_shortcuts(project_root, ansi)

    print()
    print(ansi.green(ansi.bold("  DropSort setup complete.")))
    print(f"    Runtime : {project_root / '.venv'}")
    print(f"    AI Mode : {selected_model if selected_model else 'Rules + OCR (enable Ollama anytime in Settings)'}")
    print(f"    Launch  : {shortcut_desc}")
    print()

    if no_launch:
        return 0

    if not non_interactive:
        ans = input(ansi.bold("  Launch DropSort now? [Y/n]: ")).strip().lower()
        if ans in ("n", "no"):
            return 0

    if launch_dropsort_app(project_root):
        print(ansi.green("  DropSort is now running!"))
        return 0
    print(ansi.red("  DropSort exited unexpectedly. Check /tmp/dropsort.log (or %TEMP%\\dropsort.log) for details."))
    return 1


def main(argv: Optional[List[str]] = None) -> int:
    parser = argparse.ArgumentParser(description="DropSort interactive installer")
    parser.add_argument("--project-root", default=str(Path(__file__).resolve().parent.parent))
    parser.add_argument("--non-interactive", action="store_true", help="Install runtime without interactive prompts")
    parser.add_argument("--no-launch", action="store_true", help="Setup only without launching GUI afterward")
    parser.add_argument(
        "--ui",
        choices=("web", "terminal"),
        default="web",
        help="Interactive setup style: polished browser page (default) or plain terminal prompts",
    )
    args = parser.parse_args(argv)
    if args.ui == "web" and not args.non_interactive:
        from dropsort.setup_web import run_web_setup

        rc = run_web_setup(project_root=Path(args.project_root).resolve(), no_launch=args.no_launch)
        if rc is not None:
            return rc
        # Browser unavailable: fall through to the terminal installer
    return run_installer(
        project_root=Path(args.project_root).resolve(),
        non_interactive=args.non_interactive,
        no_launch=args.no_launch,
    )


if __name__ == "__main__":
    raise SystemExit(main())
