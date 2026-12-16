"""Premium browser-based DropSort setup.

Serves a polished, local-only setup page from 127.0.0.1 (standard library only, because it
runs before DropSort's dependencies exist) and drives the same install steps as the terminal
installer in ``dropsort.installer``.

Security model: binds to loopback only, on a random port; every API call needs a random
per-run token; the Host header must be the loopback address (blocks DNS rebinding); state
changes need a custom header, which a cross-site page cannot send without a CORS preflight
(and no CORS headers are ever returned).
"""

from __future__ import annotations

import hmac
import json
import os
import secrets
import sys
import tempfile
import threading
import time
import webbrowser
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from typing import Dict, List, Optional
from urllib.parse import parse_qs, urlparse

from dropsort import __app_name__, __creators__, __version__
from dropsort import installer as inst

_PAGE_PATH = Path(__file__).resolve().parent / "setup_page.html"
_ICON_PATH = Path(__file__).resolve().parent / "ui" / "dropsort_icon.png"

IDLE_EXIT_SECONDS = 15 * 60  # Quit if the page is closed and nobody comes back
TOKEN_HEADER = "X-DropSort-Token"

# (id, title, weight when the step runs)
_STEP_DEFS = (
    ("runtime", "Setting up the DropSort engine", 70),
    ("ai", "Installing on-device AI", 25),
    ("finish", "Adding DropSort to your computer", 5),
)


class SetupSession:
    """Thread-safe state shared by the HTTP handler, the install thread and the page."""

    def __init__(self, project_root: Path, no_launch: bool = False) -> None:
        self.project_root = project_root
        self.no_launch = no_launch
        self.lock = threading.Lock()
        self.exit_event = threading.Event()
        self.phase = "welcome"  # welcome | installing | done | error
        self.model = ""
        self.user_name: Optional[str] = None
        self.user_avatar: Optional[str] = None
        self.error = ""
        self.detail = ""
        self.history: List[str] = []
        self.current: Optional[str] = None
        self.started_at: Optional[float] = None
        self.finished_at: Optional[float] = None
        self.launch_state = "idle"  # idle | launching | running | failed
        self.last_seen = time.monotonic()
        self.log_path = Path(tempfile.gettempdir()) / "dropsort_setup.log"
        self.steps: Dict[str, Dict[str, object]] = {}
        self._reset_steps()

        ram = inst._detect_ram_gb()
        self.system = {
            "os": inst.get_os_name(),
            "summary": inst._platform_summary(),
            "ram_gb": round(ram, 1) if ram else None,
            "recommended_model": "llama3.2" if (ram is None or ram >= 14.0) else "llama3.2:1b",
            "ollama_installed": bool(inst.find_ollama_binary()),
            "version": __version__,
            "app_name": __app_name__,
            "creators": __creators__,
        }
        self.avatars = [
            {"id": aid, "label": label, "bg": bg}
            for aid, label, bg in inst.INSTALLER_AVATAR_CHOICES
        ]
        self.models = [
            {"id": model_id, "label": label, "size": size}
            for model_id, label, size in inst.AI_MODEL_CHOICES.values()
        ]

    # ------------------------------------------------------------------ state helpers
    def _reset_steps(self) -> None:
        self.steps = {
            sid: {"id": sid, "title": title, "weight": weight, "status": "pending", "pct": 0, "note": ""}
            for sid, title, weight in _STEP_DEFS
        }

    def touch(self) -> None:
        with self.lock:
            self.last_seen = time.monotonic()

    def page_closed(self) -> None:
        """Browser tab is going away: exit soon unless the page comes back (e.g. a reload)."""
        with self.lock:
            self.last_seen = time.monotonic() - IDLE_EXIT_SECONDS + 10

    def _note(self, message: str) -> None:
        clean = " ".join(str(message).split())[:160]
        if not clean:
            return
        self.detail = clean
        if not self.history or self.history[-1] != clean:
            self.history.append(clean)
            del self.history[:-40]

    def sink(self, kind: str, value: object, message: str) -> None:
        """Receives progress events from dropsort.installer while a step runs."""
        with self.lock:
            step = self.steps.get(self.current or "")
            if step is not None and kind == "progress":
                step["pct"] = max(int(step["pct"]), min(99, int(value)))  # type: ignore[arg-type]
            self._note(message)

    def _begin(self, sid: str, note: str = "") -> None:
        with self.lock:
            self.current = sid
            self.steps[sid].update(status="active", pct=2, note=note)
            if note:
                self._note(note)

    def _end(self, sid: str, status: str = "done", note: str = "") -> None:
        with self.lock:
            self.steps[sid].update(status=status, pct=100, note=note)
            if note:
                self._note(note)
            if self.current == sid:
                self.current = None

    def overall_pct(self) -> int:
        active = [s for s in self.steps.values() if s["status"] != "skipped"]
        total_w = sum(int(s["weight"]) for s in active) or 1  # type: ignore[arg-type]
        done_w = sum(int(s["weight"]) * int(s["pct"]) / 100.0 for s in active)  # type: ignore[arg-type]
        return int(round(100 * done_w / total_w))

    def snapshot(self) -> dict:
        with self.lock:
            now = time.monotonic()
            elapsed = 0.0
            if self.started_at is not None:
                elapsed = (self.finished_at or now) - self.started_at
            return {
                "phase": self.phase,
                "model": self.model,
                "error": self.error,
                "detail": self.detail,
                "history": list(self.history[-12:]),
                "current": self.current,
                "steps": [dict(self.steps[sid]) for sid, _, _ in _STEP_DEFS],
                "pct": 100 if self.phase == "done" else self.overall_pct(),
                "elapsed": int(elapsed),
                "launch_state": self.launch_state,
                "no_launch": self.no_launch,
                "log_path": str(self.log_path),
                "system": self.system,
                "avatars": self.avatars,
                "models": self.models,
            }

    # ------------------------------------------------------------------ actions
    def start(
        self,
        model: str,
        user_name: Optional[str] = None,
        user_avatar: Optional[str] = None,
    ) -> bool:
        valid = {m["id"] for m in self.models}
        if model not in valid:
            return False
        if user_avatar is not None and user_avatar.strip() and user_avatar.strip() not in inst.VALID_AVATAR_IDS:
            return False
        with self.lock:
            if self.phase not in ("welcome", "error"):
                return False
            self.phase = "installing"
            self.model = model
            self.user_name = user_name.strip() if user_name is not None else None
            self.user_avatar = user_avatar.strip() if user_avatar else None
            self.error = ""
            self.history = []
            self.detail = ""
            self.started_at = time.monotonic()
            self.finished_at = None
            self._reset_steps()
        threading.Thread(target=self._run_install, name="dropsort-setup", daemon=True).start()
        return True

    def _run_install(self) -> None:
        ansi = inst._Ansi(False)
        root = self.project_root
        try:
            self.log_path.write_text("", encoding="utf-8")
        except OSError:
            pass
        inst.set_progress_sink(self.sink)
        try:
            # 1. Python runtime + dependencies
            self._begin("runtime", "Preparing a private Python environment")
            ok, err = inst.ensure_venv_and_deps(root, ansi, self.log_path)
            if not ok:
                self._end("runtime", "failed", "Could not install DropSort's components")
                self._fail(
                    "DropSort couldn't download its components. Check your internet connection "
                    "and try again.",
                    err,
                )
                return
            self._end("runtime", "done", "Engine ready")

            # 2. Optional on-device AI (never fatal: rules-based sorting works without it)
            model = self.model
            if model:
                self._begin("ai", "Checking for Ollama")
                warn = ""
                if not inst.find_ollama_binary():
                    self.sink("progress", 5, "Installing Ollama from ollama.com")
                    ok_ol, _ = inst.install_ollama_binary(ansi, self.log_path)
                    if not ok_ol:
                        warn = "Ollama couldn't be installed. You can turn on AI later in Settings."
                if not warn and not inst.start_ollama_service():
                    warn = "Ollama didn't start in time. You can download the model later in Settings."
                if not warn:
                    ok_pull, _ = inst.pull_ollama_model(model, ansi, self.log_path)
                    if not ok_pull:
                        warn = "The AI model download was interrupted. You can retry from Settings."
                if warn:
                    model = ""
                    self._end("ai", "warning", warn)
                else:
                    self._end("ai", "done", "On-device AI ready")
            else:
                self._end("ai", "skipped", "Rules-based sorting (add AI anytime in Settings)")
            with self.lock:
                self.model = model

            # 3. Preferences + shortcuts
            self._begin("finish", "Saving your preferences")
            inst.apply_installer_preferences(
                privacy_consent=True,
                ollama_model=model or None,
                user_name=self.user_name,
                user_avatar=self.user_avatar,
            )
            marker = root / ".venv" / ".consent_accepted"
            try:
                marker.parent.mkdir(parents=True, exist_ok=True)
                marker.write_text("accepted\n", encoding="utf-8")
            except OSError:
                pass
            self.sink("progress", 60, "Creating shortcuts")
            _, shortcut_desc = inst.setup_os_shortcuts(root, ansi)
            self._end("finish", "done", shortcut_desc)

            with self.lock:
                self.phase = "done"
                self.finished_at = time.monotonic()
        except Exception as exc:  # pragma: no cover - defensive
            self._fail("Something unexpected went wrong during setup.", str(exc))
        finally:
            inst.set_progress_sink(None)

    def _fail(self, message: str, technical: str = "") -> None:
        with self.lock:
            self.phase = "error"
            self.error = message
            self.finished_at = time.monotonic()
            for line in (technical or "").splitlines()[-6:]:
                self._note(line)
            self.current = None

    def launch(self) -> bool:
        with self.lock:
            if self.phase != "done" or self.launch_state in ("launching", "running"):
                return False
            self.launch_state = "launching"

        def _go() -> None:
            ok = inst.launch_dropsort_app(self.project_root)
            with self.lock:
                self.launch_state = "running" if ok else "failed"

        threading.Thread(target=_go, name="dropsort-launch", daemon=True).start()
        return True


class _SetupServer(ThreadingHTTPServer):
    daemon_threads = True
    session: SetupSession
    token: str
    allowed_hosts: set


class _Handler(BaseHTTPRequestHandler):
    server: _SetupServer  # type: ignore[assignment]
    server_version = "DropSortSetup"

    def log_message(self, fmt: str, *args) -> None:  # noqa: D401 - silence default logging
        return

    # ------------------------------------------------------------------ helpers
    def _host_ok(self) -> bool:
        return self.headers.get("Host", "") in self.server.allowed_hosts

    def _token_ok(self, allow_query: bool = False) -> bool:
        supplied = self.headers.get(TOKEN_HEADER, "")
        if not supplied and allow_query:
            supplied = (parse_qs(urlparse(self.path).query).get("t") or [""])[0]
        return bool(supplied) and hmac.compare_digest(supplied, self.server.token)

    def _send(self, code: int, body: bytes, ctype: str) -> None:
        self.send_response(code)
        self.send_header("Content-Type", ctype)
        self.send_header("Content-Length", str(len(body)))
        self.send_header("Cache-Control", "no-store")
        self.send_header("X-Content-Type-Options", "nosniff")
        self.send_header("Referrer-Policy", "no-referrer")
        if ctype.startswith("text/html"):
            self.send_header("X-Frame-Options", "DENY")
            self.send_header(
                "Content-Security-Policy",
                "default-src 'none'; img-src 'self' data:; style-src 'unsafe-inline'; "
                "script-src 'unsafe-inline'; connect-src 'self'; frame-ancestors 'none'",
            )
        self.end_headers()
        self.wfile.write(body)

    def _json(self, code: int, payload: dict) -> None:
        self._send(code, json.dumps(payload).encode("utf-8"), "application/json")

    def _read_json(self) -> dict:
        try:
            length = min(int(self.headers.get("Content-Length") or 0), 4096)
            raw = self.rfile.read(length) if length else b"{}"
            data = json.loads(raw.decode("utf-8") or "{}")
            return data if isinstance(data, dict) else {}
        except (ValueError, OSError):
            return {}

    # ------------------------------------------------------------------ routes
    def do_GET(self) -> None:  # noqa: N802
        if not self._host_ok():
            return self._send(403, b"Forbidden", "text/plain")
        route = urlparse(self.path).path
        session = self.server.session
        if route == "/":
            if not self._token_ok(allow_query=True):
                return self._send(403, b"This setup link has expired. Re-run the DropSort launcher.", "text/plain")
            session.touch()
            page = _PAGE_PATH.read_text(encoding="utf-8").replace("__DROPSORT_TOKEN__", self.server.token)
            return self._send(200, page.encode("utf-8"), "text/html; charset=utf-8")
        if route == "/icon.png" and _ICON_PATH.exists():
            return self._send(200, _ICON_PATH.read_bytes(), "image/png")
        if route == "/api/state":
            if not self._token_ok():
                return self._json(403, {"error": "forbidden"})
            session.touch()
            return self._json(200, session.snapshot())
        return self._send(404, b"Not found", "text/plain")

    def do_POST(self) -> None:  # noqa: N802
        if not self._host_ok():
            return self._send(403, b"Forbidden", "text/plain")
        route = urlparse(self.path).path
        session = self.server.session
        if route == "/api/bye":  # sendBeacon cannot set headers: token travels in the query
            if self._token_ok(allow_query=True):
                session.page_closed()
            return self._send(204, b"", "text/plain")
        if not self._token_ok():
            return self._json(403, {"error": "forbidden"})
        session.touch()
        if route == "/api/start":
            body = self._read_json()
            if body.get("consent") is not True:
                return self._json(400, {"ok": False, "error": "consent required"})
            raw_name = body.get("name")
            raw_avatar = body.get("avatar")
            ok = session.start(
                str(body.get("model", "")),
                user_name=str(raw_name) if raw_name is not None else None,
                user_avatar=str(raw_avatar) if raw_avatar is not None else None,
            )
            return self._json(200 if ok else 409, {"ok": ok})
        if route == "/api/launch":
            return self._json(200, {"ok": session.launch()})
        if route == "/api/quit":
            session.exit_event.set()
            return self._json(200, {"ok": True})
        return self._json(404, {"error": "not found"})


def create_server(session: SetupSession, port: int = 0) -> _SetupServer:
    server = _SetupServer(("127.0.0.1", port), _Handler)
    server.session = session
    server.token = secrets.token_urlsafe(24)
    bound_port = server.server_address[1]
    server.allowed_hosts = {f"127.0.0.1:{bound_port}", f"localhost:{bound_port}"}
    return server


def run_web_setup(project_root: Path, no_launch: bool = False, open_browser: bool = True) -> Optional[int]:
    """Run the browser setup. Returns an exit code, or None if no browser could be opened."""
    session = SetupSession(project_root, no_launch=no_launch)
    server = create_server(session)
    url = f"http://127.0.0.1:{server.server_address[1]}/?t={server.token}"
    threading.Thread(target=server.serve_forever, name="dropsort-setup-http", daemon=True).start()

    if open_browser and not webbrowser.open(url, new=1):
        server.shutdown()
        server.server_close()
        return None

    out = sys.__stdout__ or sys.stdout
    print("", file=out)
    print(f"  {__app_name__} Setup is open in your browser.", file=out)
    print("  Keep this window open until setup finishes.", file=out)
    print(f"  If the page didn't appear, open: {url}", file=out)
    out.flush()

    # Keep raw installer output (pip etc.) out of the terminal; it is saved to the log file.
    devnull = open(os.devnull, "w", encoding="utf-8")  # noqa: SIM115
    saved_stdout = sys.stdout
    sys.stdout = devnull
    try:
        launched_at: Optional[float] = None
        while not session.exit_event.wait(0.5):
            snap_phase = session.phase
            with session.lock:
                idle = time.monotonic() - session.last_seen
                launch_state = session.launch_state
            if launch_state == "running":
                launched_at = launched_at or time.monotonic()
                if time.monotonic() - launched_at > 20:  # let the page show the success state
                    break
            if snap_phase != "installing" and idle > IDLE_EXIT_SECONDS:
                break
    except KeyboardInterrupt:
        pass
    finally:
        sys.stdout = saved_stdout
        devnull.close()
        server.shutdown()
        server.server_close()

    if session.phase == "done":
        print(f"  {__app_name__} is set up. You can close this window.", file=out)
        return 0
    if session.phase == "error":
        print(f"  Setup didn't finish. Details: {session.log_path}", file=out)
    return 1
