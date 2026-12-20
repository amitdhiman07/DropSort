"""Settings backend services: AI/OCR probes, SQLite verified backup/restore, resets & diagnostics."""

from __future__ import annotations

import getpass
import hashlib
import json
import os
import platform
import re
import shutil
import sqlite3
import subprocess
import sys
import tempfile
import urllib.error
import urllib.request
import zipfile
from dataclasses import asdict
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Callable, Dict, List, Optional, Tuple

from dropsort import __version__
from dropsort.config import DropSortConfig
from dropsort.platform_utils import get_app_data_dir, get_autostart_status, get_os_name


def _sha256_file(path: Path) -> str:
    h = hashlib.sha256()
    with path.open("rb") as fh:
        for chunk in iter(lambda: fh.read(65536), b""):
            h.update(chunk)
    return h.hexdigest()


LOCAL_MODEL_PRESETS: List[Tuple[str, str, str]] = [
    ("qwen2.5:0.5b", "Qwen 2.5 Nano (0.5B · ~400 MB) — Low RAM / older laptops", "text"),
    ("gemma3:1b", "Gemma 3 Lite (1B · ~815 MB) — Fast compact sorting", "text"),
    ("qwen2.5:1.5b", "Qwen 2.5 Mini (1.5B · ~1.0 GB) — High JSON accuracy", "text"),
    ("llama3.2:1b", "Llama 3.2 Lite (1B · ~1.3 GB) — Balanced 8 GB laptops", "text"),
    ("llama3.2", "Llama 3.2 Standard (3B · ~2.0 GB) — Best 16 GB+ laptops", "text"),
    ("gemma4:12b", "Gemma 4 12B (~8 GB) — Daily Sunny model, tools and vision", "text"),
    ("gpt-oss:20b", "GPT-OSS 20B (~14 GB) — Middle model for hard text when memory is tight", "text"),
    ("qwen3.8:27b", "Qwen3.8 27B (~18 GB) — Smart model for coding, writing, maths", "text"),
    ("moondream", "Moondream Vision (1.8B · ~1.7 GB) — Light image & screenshot AI", "vision"),
    ("llama3.2-vision", "Llama 3.2 Vision (11B · ~7.9 GB) — Detailed vision (16 GB+)", "vision"),
]


def recommend_local_model_for_hardware() -> Tuple[str, Optional[float]]:
    """Suggest the best local Ollama model tag based on detected system RAM."""
    from dropsort.installer import _detect_ram_gb

    ram = _detect_ram_gb()
    if ram is None:
        return "llama3.2:1b", None
    if ram < 6.0:
        return "qwen2.5:0.5b", ram
    if ram < 14.0:
        return "llama3.2:1b", ram
    return "llama3.2", ram


def pull_ollama_model_with_progress(
    model: str,
    ollama_url: str = "http://localhost:11434",
    local_only_ai: bool = True,
    authorized_endpoints: Optional[List[str]] = None,
    progress_cb: Optional[Callable[[int, str], None]] = None,
    is_interrupted: Optional[Callable[[], bool]] = None,
) -> Tuple[bool, str]:
    """Download/pull a local Ollama model with live 0..100% progress callbacks."""
    tag = (model or "").strip()
    if not tag or not re.match(r"^[A-Za-z0-9._:/-]+$", tag):
        return False, "Enter a valid model name (for example: qwen2.5:0.5b or llama3.2:1b)."

    probe_cfg = DropSortConfig(
        ollama_url=ollama_url,
        local_only_ai=local_only_ai,
        authorized_remote_endpoints=list(authorized_endpoints or []),
    )
    allowed, reason = probe_cfg.is_ai_endpoint_allowed(ollama_url)
    if not allowed:
        return False, reason

    base_url = (ollama_url or "http://localhost:11434").strip().rstrip("/")
    if progress_cb:
        progress_cb(2, f"Connecting to Ollama for '{tag}'…")

    # Ensure local Ollama service is awake before pulling if running locally
    try:
        urllib.request.urlopen(urllib.request.Request(f"{base_url}/api/tags", method="GET"), timeout=2.0)
    except Exception:
        try:
            from dropsort.installer import _Ansi, ensure_ollama_running, find_ollama_binary

            if find_ollama_binary():
                if progress_cb:
                    progress_cb(4, "Starting local Ollama service…")
                ensure_ollama_running(_Ansi(False), Path(tempfile.gettempdir()) / "dropsort_ollama.log")
        except Exception:
            pass

    def _invalidate_cache() -> None:
        try:
            from dropsort.ai_sorter import _VISION_TAGS_CACHE

            _VISION_TAGS_CACHE.clear()
        except Exception:
            pass

    try:
        payload = json.dumps({"name": tag, "stream": True}).encode("utf-8")
        req = urllib.request.Request(
            f"{base_url}/api/pull",
            data=payload,
            headers={"Content-Type": "application/json"},
            method="POST",
        )
        tick = 0
        last_pct = 4
        with urllib.request.urlopen(req, timeout=1800) as resp:
            for raw_line in resp:
                if is_interrupted and is_interrupted():
                    return False, f"Cancelled downloading '{tag}'."
                line = raw_line.decode("utf-8", errors="replace").strip()
                if not line:
                    continue
                obj = json.loads(line)
                if obj.get("error"):
                    return False, str(obj["error"])
                status = str(obj.get("status") or "Downloading…")
                total = int(obj.get("total") or 0)
                completed = int(obj.get("completed") or 0)
                if total > 0:
                    pct = max(last_pct, min(99, int((completed / total) * 100)))
                    last_pct = pct
                    mb_done = completed / (1024 * 1024)
                    mb_tot = total / (1024 * 1024)
                    detail = f"{status.capitalize()} {tag} • {mb_done:.0f} / {mb_tot:.0f} MB ({pct}%)"
                elif status.lower() == "success":
                    pct = 100
                    detail = f"Installed '{tag}' locally!"
                else:
                    pct = min(92, max(last_pct, 6 + tick * 2))
                    last_pct = pct
                    detail = f"{tag}: {status}"
                if progress_cb:
                    progress_cb(pct, detail)
                tick += 1
        if progress_cb:
            progress_cb(100, f"Installed '{tag}' locally!")
        _invalidate_cache()
        return True, f"Model '{tag}' installed and ready."
    except Exception as http_exc:
        # CLI fallback when HTTP streaming is unavailable
        try:
            from dropsort.installer import find_ollama_binary

            exe = find_ollama_binary()
            if not exe:
                return False, f"Cannot reach Ollama at {base_url}: {http_exc}"
            if progress_cb:
                progress_cb(10, f"Pulling '{tag}' via Ollama CLI…")
            sub_kwargs = {"creationflags": getattr(subprocess, "CREATE_NO_WINDOW", 0x08000000)} if sys.platform == "win32" else {}
            proc = subprocess.Popen(
                [exe, "pull", tag],
                stdout=subprocess.PIPE,
                stderr=subprocess.STDOUT,
                text=True,
                **sub_kwargs,
            )
            last_lines: List[str] = []
            assert proc.stdout is not None
            for raw in proc.stdout:
                if is_interrupted and is_interrupted():
                    proc.terminate()
                    return False, f"Cancelled downloading '{tag}'."
                clean = raw.strip()
                if not clean:
                    continue
                last_lines.append(clean)
                m = re.search(r"(\d{1,3})%", clean)
                pct = min(99, max(10, int(m.group(1)))) if m else 25
                if progress_cb:
                    progress_cb(pct, f"{tag}: {clean[-80:]}")
            rc = proc.wait()
            if rc == 0:
                if progress_cb:
                    progress_cb(100, f"Installed '{tag}' locally!")
                _invalidate_cache()
                return True, f"Model '{tag}' installed and ready."
            return False, (last_lines[-1] if last_lines else f"Ollama exited with code {rc}")
        except Exception as cli_exc:
            return False, f"Failed installing '{tag}': {cli_exc}"


def resolve_effective_theme(theme_name: str) -> str:
    """Resolve 'light', 'dark', or 'system' into concrete 'light' or 'dark'."""
    t = (theme_name or "light").strip().lower()
    if t in {"light", "dark"}:
        return t
    if get_os_name() == "windows":
        try:
            import winreg

            subkey = r"Software\Microsoft\Windows\CurrentVersion\Themes\Personalize"
            with winreg.OpenKey(winreg.HKEY_CURRENT_USER, subkey, 0, winreg.KEY_READ) as key:
                val, _ = winreg.QueryValueEx(key, "AppsUseLightTheme")
                return "light" if int(val) != 0 else "dark"
        except Exception:
            pass
    if get_os_name() == "macos":
        try:
            res = subprocess.run(
                ["defaults", "read", "-g", "AppleInterfaceStyle"],
                capture_output=True,
                text=True,
                timeout=1.5,
                check=False,
            )
            if "dark" in (res.stdout or "").lower():
                return "dark"
            return "light"
        except Exception:
            pass
    try:
        from PySide6.QtCore import Qt
        from PySide6.QtWidgets import QApplication

        app = QApplication.instance()
        if app is not None and hasattr(app, "styleHints"):
            hints = app.styleHints()
            if hasattr(hints, "colorScheme"):
                scheme = hints.colorScheme()
                if scheme == Qt.ColorScheme.Dark:
                    return "dark"
                if scheme == Qt.ColorScheme.Light:
                    return "light"
    except Exception:
        pass
    return "light"


def inspect_ollama_status(config: DropSortConfig, timeout: float = 2.0) -> Dict[str, Any]:
    """Return Requested vs Available vs Effective state for Ollama AI."""
    requested = bool(config.use_ollama_fallback or config.ai_smart_nesting or config.ai_smart_rename)
    allowed, boundary_msg = config.is_ai_endpoint_allowed(config.ollama_url)
    if not allowed:
        return {
            "requested": requested,
            "available": False,
            "effective": False,
            "state": "Blocked Remote",
            "detail": boundary_msg,
            "models": [],
        }

    probe_url = config.ollama_url.rstrip("/")
    # On Windows, 'localhost' often resolves via IPv6 ::1 first and stalls ~1s before IPv4 fallback
    if probe_url.startswith("http://localhost:"):
        probe_url = probe_url.replace("http://localhost:", "http://127.0.0.1:", 1)
    endpoint = probe_url + "/api/tags"
    req = urllib.request.Request(endpoint, method="GET")
    models: List[str] = []
    try:
        with urllib.request.urlopen(req, timeout=min(timeout, 0.45) if sys.platform == "win32" else timeout) as resp:
            data = json.loads(resp.read().decode("utf-8"))
            models = [str(m.get("name", "")).strip() for m in data.get("models", []) if m.get("name")]
    except Exception as exc:
        return {
            "requested": requested,
            "available": False,
            "effective": False,
            "state": "Unreachable" if requested else "Disabled",
            "detail": f"Offline / unreachable at {config.ollama_url} ({exc})",
            "models": [],
        }

    target_model = (config.ollama_model or "llama3.2").strip()
    has_model = any(m == target_model or m.startswith(f"{target_model}:") for m in models)
    if not requested:
        return {
            "requested": False,
            "available": True,
            "effective": False,
            "state": "Disabled",
            "detail": f"Connected ({len(models)} models ready) • disabled in Settings.",
            "models": models,
        }
    if not has_model:
        return {
            "requested": True,
            "available": True,
            "effective": False,
            "state": "Model Missing",
            "detail": f"Connected, but '{target_model}' not installed (available: {', '.join(models[:4]) or 'none'}).",
            "models": models,
        }
    return {
        "requested": True,
        "available": True,
        "effective": True,
        "state": "Connected",
        "detail": f"Connected • '{target_model}' ready ({len(models)} installed).",
        "models": models,
    }


def inspect_ocr_status(config: DropSortConfig) -> Dict[str, Any]:
    """Return Requested vs Available vs Effective state for Tesseract + Poppler OCR."""
    requested = bool(config.use_ocr_fallback)
    tess = shutil.which("tesseract")
    pdftoppm = shutil.which("pdftoppm")
    installed_langs: List[str] = []
    if tess:
        try:
            sub_kwargs = {"creationflags": getattr(subprocess, "CREATE_NO_WINDOW", 0x08000000)} if sys.platform == "win32" else {}
            res = subprocess.run(
                [tess, "--list-langs"],
                capture_output=True,
                text=True,
                timeout=3.0,
                check=False,
                **sub_kwargs,
            )
            for line in (res.stdout or "").splitlines()[1:]:
                lang = line.strip()
                if lang:
                    installed_langs.append(lang)
        except Exception:
            pass

    req_langs = [x.strip() for x in str(config.ocr_languages or "eng").split("+") if x.strip()]
    missing_langs = [l for l in req_langs if installed_langs and l not in installed_langs]

    if not requested:
        avail = bool(tess and pdftoppm)
        detail = "Tesseract installed • disabled in Settings." if avail else "Disabled in Settings (OCR binaries not installed)."
        return {
            "requested": False,
            "available": avail,
            "effective": False,
            "state": "Disabled",
            "detail": detail,
            "installed_langs": installed_langs,
            "missing_langs": missing_langs,
        }
    if not tess or not pdftoppm:
        missing_bins = [b for b, p in (("tesseract", tess), ("pdftoppm", pdftoppm)) if not p]
        return {
            "requested": True,
            "available": False,
            "effective": False,
            "state": "Setup Required",
            "detail": f"Missing binary: {', '.join(missing_bins)}",
            "installed_langs": installed_langs,
            "missing_langs": missing_langs,
        }
    if missing_langs:
        return {
            "requested": True,
            "available": False,
            "effective": False,
            "state": "Missing Language",
            "detail": f"Missing OCR pack(s): {', '.join(missing_langs)}",
            "installed_langs": installed_langs,
            "missing_langs": missing_langs,
        }
    return {
        "requested": True,
        "available": True,
        "effective": True,
        "state": "Ready",
        "detail": f"Ready ({'+'.join(req_langs)}; max {config.ocr_page_limit} pages)",
        "installed_langs": installed_langs,
        "missing_langs": [],
    }


def get_disk_free_mb(path: Path) -> float:
    """Return available free disk space in MiB for ``path`` (walking up to nearest existing parent)."""
    probe = path
    while not probe.exists() and probe != probe.parent:
        probe = probe.parent
    usage = shutil.disk_usage(str(probe))
    return usage.free / (1024.0 * 1024.0)


def check_low_disk_guard(watch_dirs: List[str], min_free_disk_mb: int) -> Tuple[bool, str]:
    """Return (ok, message). Blocks heavy moves when free disk drops below ``min_free_disk_mb`` (SVAL-28)."""
    threshold = max(0, int(min_free_disk_mb))
    if threshold <= 0:
        return True, "Disk guard disabled."
    for raw in watch_dirs:
        p = Path(raw).expanduser()
        try:
            free_mb = get_disk_free_mb(p)
            if free_mb < threshold:
                return (
                    False,
                    f"Low disk space on {p}: {free_mb:.1f} MiB free < {threshold} MiB required.",
                )
        except OSError:
            continue
    return True, "Disk space healthy."


def default_backup_dir(app_data_dir: Optional[Path] = None) -> Path:
    return (app_data_dir or get_app_data_dir()) / "backups"


def create_verified_backup(
    db_path: Path,
    config_path: Path,
    backup_dir: Optional[Path] = None,
    label: str = "manual",
    retention: int = 7,
) -> Tuple[bool, Optional[Path], str]:
    """Create a checksummed zip containing an online SQLite backup & config.json (SVAL-32)."""
    dest_root = backup_dir or default_backup_dir()
    dest_root.mkdir(parents=True, exist_ok=True)
    ts = datetime.now(timezone.utc).strftime("%Y%m%dT%H%M%SZ")
    safe_lbl = re.sub(r"[^a-zA-Z0-9_-]+", "_", label).strip("_") or "backup"
    out_zip = dest_root / f"dropsort-{safe_lbl}-{ts}.zip"
    if out_zip.exists():
        out_zip = dest_root / f"dropsort-{safe_lbl}-{ts}-{int(os.getpid())}.zip"

    with tempfile.TemporaryDirectory(dir=str(dest_root)) as tmpdir:
        tmp = Path(tmpdir)
        staged_db = tmp / "history.db"
        if db_path.exists():
            src_conn = sqlite3.connect(str(db_path), timeout=15.0)
            dst_conn = sqlite3.connect(str(staged_db))
            try:
                src_conn.backup(dst_conn)
                row = dst_conn.execute("PRAGMA integrity_check").fetchone()
                if not row or str(row[0]).lower() != "ok":
                    return False, None, f"SQLite backup integrity check failed: {row}"
            finally:
                dst_conn.close()
                src_conn.close()
        else:
            return False, None, f"Database not found at {db_path}"

        staged_cfg = tmp / "config.json"
        if config_path.exists():
            shutil.copy2(config_path, staged_cfg)
        else:
            DropSortConfig().save(staged_cfg)

        manifest = {
            "format_version": 1,
            "app_version": __version__,
            "created_at": datetime.now(timezone.utc).isoformat(),
            "label": safe_lbl,
            "files": {
                "history.db": _sha256_file(staged_db),
                "config.json": _sha256_file(staged_cfg),
            },
        }
        manifest_path = tmp / "manifest.json"
        manifest_path.write_text(json.dumps(manifest, indent=2), encoding="utf-8")

        tmp_zip = tmp / "bundle.zip"
        with zipfile.ZipFile(tmp_zip, "w", compression=zipfile.ZIP_DEFLATED) as zf:
            zf.write(manifest_path, "manifest.json")
            zf.write(staged_db, "history.db")
            zf.write(staged_cfg, "config.json")

        shutil.move(str(tmp_zip), str(out_zip))

    # Enforce retention (keep manual/pre-restore up to retention limit)
    if retention > 0:
        archives = sorted(dest_root.glob("dropsort-*.zip"), key=lambda p: p.stat().st_mtime, reverse=True)
        for stale in archives[retention:]:
            try:
                stale.unlink()
            except OSError:
                pass
    return True, out_zip, f"Verified backup created: {out_zip.name}"


def verify_backup_bundle(bundle_path: Path) -> Tuple[bool, str, Dict[str, Any]]:
    """Verify archive integrity, manifest checksums, JSON validity, and SQLite PRAGMA integrity_check."""
    if not bundle_path.exists() or not bundle_path.is_file():
        return False, "Backup archive not found.", {}
    try:
        with zipfile.ZipFile(bundle_path, "r") as zf:
            names = set(zf.namelist())
            for req in ("manifest.json", "history.db", "config.json"):
                if req not in names:
                    return False, f"Corrupt backup: missing '{req}'.", {}
            manifest = json.loads(zf.read("manifest.json").decode("utf-8"))
            cfg_raw = json.loads(zf.read("config.json").decode("utf-8"))
            if not isinstance(cfg_raw, dict):
                return False, "Corrupt backup: config.json is not a JSON object.", {}
            expected_hashes = manifest.get("files", {})
            with tempfile.TemporaryDirectory() as tmpdir:
                tmp = Path(tmpdir)
                for fname in ("history.db", "config.json"):
                    zf.extract(fname, tmp)
                    actual = _sha256_file(tmp / fname)
                    expected = str(expected_hashes.get(fname, ""))
                    if not expected or actual != expected:
                        return False, f"Checksum mismatch in '{fname}'.", {}
                conn = sqlite3.connect(str(tmp / "history.db"))
                try:
                    row = conn.execute("PRAGMA integrity_check").fetchone()
                    if not row or str(row[0]).lower() != "ok":
                        return False, f"Corrupt SQLite database inside backup: {row}", {}
                finally:
                    conn.close()
            return True, "Backup verified cleanly.", manifest
    except Exception as exc:
        return False, f"Invalid or unreadable backup archive: {exc}", {}


def list_verified_backups(backup_dir: Optional[Path] = None) -> List[Dict[str, Any]]:
    dest_root = backup_dir or default_backup_dir()
    if not dest_root.exists():
        return []
    out: List[Dict[str, Any]] = []
    for p in sorted(dest_root.glob("dropsort-*.zip"), key=lambda x: x.stat().st_mtime, reverse=True):
        ok, msg, manifest = verify_backup_bundle(p)
        out.append(
            {
                "path": str(p),
                "name": p.name,
                "size_bytes": p.stat().st_size,
                "created_at": str(manifest.get("created_at") or datetime.fromtimestamp(p.stat().st_mtime, tz=timezone.utc).isoformat()),
                "label": str(manifest.get("label") or "backup"),
                "valid": ok,
                "status_msg": msg,
            }
        )
    return out


def restore_verified_backup(
    bundle_path: Path,
    target_db_path: Path,
    target_config_path: Path,
    pause_watcher_cb: Optional[Callable[[], None]] = None,
    backup_dir: Optional[Path] = None,
) -> Tuple[bool, str, Optional[Path]]:
    """Verify backup, pause watcher, take pre-restore checkpoint, and restore DB & config safely (SVAL-33, SVAL-34)."""
    ok, msg, _manifest = verify_backup_bundle(bundle_path)
    if not ok:
        return False, msg, None

    if pause_watcher_cb is not None:
        pause_watcher_cb()

    checkpoint_path: Optional[Path] = None
    if target_db_path.exists():
        cp_ok, cp_path, cp_msg = create_verified_backup(
            db_path=target_db_path,
            config_path=target_config_path,
            backup_dir=backup_dir or default_backup_dir(),
            label="pre_restore_checkpoint",
            retention=12,
        )
        if not cp_ok:
            return False, f"Aborted restore because pre-restore checkpoint failed: {cp_msg}", None
        checkpoint_path = cp_path

    with tempfile.TemporaryDirectory() as tmpdir:
        tmp = Path(tmpdir)
        with zipfile.ZipFile(bundle_path, "r") as zf:
            zf.extract("history.db", tmp)
            zf.extract("config.json", tmp)

        # Atomic SQLite online restore into target_db_path
        target_db_path.parent.mkdir(parents=True, exist_ok=True)
        src_conn = sqlite3.connect(str(tmp / "history.db"))
        dst_conn = sqlite3.connect(str(target_db_path), timeout=20.0)
        try:
            src_conn.backup(dst_conn)
        finally:
            dst_conn.close()
            src_conn.close()

        # Atomic config restore
        target_config_path.parent.mkdir(parents=True, exist_ok=True)
        cfg_tmp = target_config_path.with_name(f".restore_{target_config_path.name}.tmp")
        shutil.copy2(tmp / "config.json", cfg_tmp)
        os.replace(cfg_tmp, target_config_path)

    return True, f"Restored from {bundle_path.name} (your organized files on disk were untouched).", checkpoint_path


SECTION_RESET_FIELDS: Dict[str, Tuple[str, ...]] = {
    "general": (
        "auto_watch",
        "organize_on_startup",
        "start_at_login",
        "launch_in_tray",
        "minimize_to_tray",
        "remember_window_geometry",
        "default_opening_page",
    ),
    "appearance": ("theme", "text_scale_pct", "display_density", "reduce_animations", "sidebar_collapsed"),
    "organization": (
        "organization_mode",
        "safe_desktop_documents_mode",
        "nested_category_folders",
        "smart_pdf_rename",
        "duplicate_policy",
        "browser_link_hours",
        "confirm_large_batch_threshold",
        "confirm_large_file_mb",
        "screenshots_folder",
        "pdfs_folder",
        "other_folder",
    ),
    "ai_ocr": (
        "use_ocr_fallback",
        "ocr_languages",
        "ocr_page_limit",
        "use_ollama_fallback",
        "ai_smart_nesting",
        "ai_max_depth",
        "ai_smart_rename",
        "ollama_url",
        "ollama_model",
        "ollama_mid_model",
        "ollama_smart_model",
        "local_only_ai",
    ),
    "notifications": (
        "show_popup_widget",
        "quiet_hours_enabled",
        "quiet_hours_start",
        "quiet_hours_end",
        "notification_events",
        "notification_group_batch",
    ),
    "privacy": (
        "local_only_ai",
        "authorized_remote_endpoints",
        "persistent_content_indexing",
        "notification_include_paths",
        "restoration_protection_mode",
        "history_retention_limit",
    ),
    "performance": (
        "performance_profile",
        "worker_concurrency",
        "cache_limit_mb",
        "min_free_disk_mb",
        "stability_wait_seconds",
    ),
    "shortcuts": ("custom_shortcuts",),
}


def reset_settings_section(config: DropSortConfig, section_key: str) -> Tuple[bool, List[str]]:
    """Reset only the specified section's fields to factory defaults without touching files or history (SVAL-35)."""
    fields = SECTION_RESET_FIELDS.get(section_key)
    if not fields:
        return False, []
    fresh = DropSortConfig()
    fresh_dict = asdict(fresh)
    changed: List[str] = []
    for fname in fields:
        if hasattr(config, fname) and fname in fresh_dict:
            setattr(config, fname, fresh_dict[fname])
            changed.append(fname)
    return True, changed


def factory_reset_config(config: DropSortConfig, preserve_watch_dirs: bool = True) -> DropSortConfig:
    """Return a clean default DropSortConfig while keeping watch_dirs & user files intact (SVAL-36)."""
    fresh = DropSortConfig()
    if preserve_watch_dirs and config.watch_dirs:
        fresh.watch_dirs = list(config.watch_dirs)
        fresh.watch_dir = fresh.watch_dirs[0]
    return fresh


def collect_system_health_diagnostics(
    config: DropSortConfig,
    store: Any,
    watcher_running: bool = False,
) -> Dict[str, Any]:
    """Inspect all 12 core subsystems and return structured health statuses (no raw sensitive contents)."""
    watch_dirs = [Path(d).expanduser() for d in config.watch_dirs]
    ready_dirs = sum(1 for d in watch_dirs if d.exists() and d.is_dir())
    login_ok, login_msg = get_autostart_status() if config.start_at_login else (True, "Disabled by user")
    ollama_info = inspect_ollama_status(config, timeout=1.2)
    ocr_info = inspect_ocr_status(config)
    disk_ok, disk_msg = check_low_disk_guard(config.watch_dirs, config.min_free_disk_mb)
    free_mb = min((get_disk_free_mb(d) for d in watch_dirs), default=0.0)
    db_path = Path(getattr(store, "db_path", get_app_data_dir() / "history.db"))
    db_integrity = "ok"
    try:
        conn = sqlite3.connect(str(db_path))
        row = conn.execute("PRAGMA integrity_check").fetchone()
        db_integrity = str(row[0]) if row else "unknown"
        conn.close()
    except Exception as exc:
        db_integrity = f"error: {exc}"

    backups = list_verified_backups(default_backup_dir(db_path.parent))
    indexed_count = store.get_content_index_count() if hasattr(store, "get_content_index_count") else 0
    prots_count = len(store.list_restoration_protections()) if hasattr(store, "list_restoration_protections") else 0

    from dropsort.ui.shortcuts import detect_shortcut_conflicts

    conflicts = detect_shortcut_conflicts(config.custom_shortcuts, os_name=get_os_name())

    checks = [
        {
            "component": "Watched Folders",
            "status": "OK" if ready_dirs == len(watch_dirs) and ready_dirs > 0 else "Warning",
            "detail": f"{ready_dirs}/{len(watch_dirs)} watched directories accessible",
        },
        {
            "component": "Background Watcher",
            "status": "Active" if watcher_running else ("Paused" if config.auto_watch else "Manual"),
            "detail": "Monitoring arrivals" if watcher_running else "Idle / manual mode",
        },
        {
            "component": "OS Login Autostart",
            "status": "OK" if login_ok else "Needs Repair",
            "detail": login_msg,
        },
        {
            "component": "History SQLite DB",
            "status": "OK" if db_integrity.lower() == "ok" else "Error",
            "detail": f"Integrity: {db_integrity}",
        },
        {
            "component": "Content Search Index",
            "status": "Active" if config.persistent_content_indexing else "Disabled (Privacy)",
            "detail": f"{indexed_count} indexed records",
        },
        {
            "component": "Local AI (Ollama)",
            "status": ollama_info["state"],
            "detail": ollama_info["detail"],
        },
        {
            "component": "OCR Engine (Tesseract)",
            "status": ocr_info["state"],
            "detail": ocr_info["detail"],
        },
        {
            "component": "Disk Guard",
            "status": "OK" if disk_ok else "Low Disk",
            "detail": f"{free_mb:.0f} MiB free (guard min {config.min_free_disk_mb} MiB)",
        },
        {
            "component": "Verified Backups",
            "status": "Ready" if any(b["valid"] for b in backups) else "None yet",
            "detail": f"{len(backups)} archive(s) in backups/",
        },
        {
            "component": "Restore Protection",
            "status": f"Active ({config.restoration_protection_mode})",
            "detail": f"{prots_count} active protected record(s)",
        },
        {
            "component": "Keyboard Shortcuts",
            "status": "Clean" if not conflicts else f"{len(conflicts)} conflict(s)",
            "detail": f"OS profile: {get_os_name()}",
        },
        {
            "component": "Privacy Boundaries",
            "status": "Local-Only" if config.local_only_ai else "Custom Remote Allowed",
            "detail": f"Notification paths: {'shown' if config.notification_include_paths else 'redacted'}",
        },
    ]
    return {
        "app_version": __version__,
        "os_name": get_os_name(),
        "platform": platform.platform(),
        "python_version": platform.python_version(),
        "checks": checks,
        "ollama": ollama_info,
        "ocr": ocr_info,
        "disk_free_mb": round(free_mb, 1),
        "backup_count": len(backups),
        "shortcut_conflicts": conflicts,
    }


def sanitize_diagnostic_text(text: str) -> str:
    """Redact local usernames, home paths, emails, and query/auth tokens from diagnostic strings (SVAL-29)."""
    out = str(text or "")
    try:
        user = getpass.getuser()
        if user and len(user) >= 2:
            out = re.sub(re.escape(user), "<USER>", out, flags=re.IGNORECASE)
    except Exception:
        pass
    home_str = str(Path.home())
    if home_str:
        out = out.replace(home_str, "<HOME>")
    out = re.sub(r"/Users/[^/\s\"']+", "/Users/<USER>", out)
    out = re.sub(r"/home/[^/\s\"']+", "/home/<USER>", out)
    out = re.sub(r"[A-Za-z]:\\\\Users\\\\[^\\\\\s\"']+", r"<HOME>", out)
    out = re.sub(r"[A-Za-z]:/Users/[^/\s\"']+", "<HOME>", out)
    out = re.sub(r"[A-Za-z0-9._%+-]+@[A-Za-z0-9.-]+\.[A-Za-z]{2,}", "<EMAIL>", out)
    out = re.sub(r"(?i)(token|key|secret|auth|password)=([^&\s\"']+)", r"\1=<REDACTED>", out)
    return out


def export_sanitized_diagnostics(
    dest_path: Path,
    config: DropSortConfig,
    store: Any,
    watcher_running: bool = False,
) -> Path:
    """Write a redacted diagnostic bundle suitable for bug reports without personal paths/contents (SVAL-29)."""
    diag = collect_system_health_diagnostics(config, store, watcher_running=watcher_running)
    safe_payload = {
        "generated_at": datetime.now(timezone.utc).isoformat(),
        "app_version": diag["app_version"],
        "os_name": diag["os_name"],
        "python_version": diag["python_version"],
        "settings_flags": {
            "organization_mode": config.organization_mode,
            "local_only_ai": bool(config.local_only_ai),
            "persistent_content_indexing": bool(config.persistent_content_indexing),
            "performance_profile": config.performance_profile,
            "release_channel": config.release_channel,
            "quiet_hours_enabled": bool(config.quiet_hours_enabled),
            "auto_backup_enabled": bool(config.auto_backup_enabled),
            "theme": config.theme,
            "watch_dir_count": len(config.watch_dirs),
            "custom_rule_count": len(config.custom_rules),
        },
        "checks": [
            {
                "component": c["component"],
                "status": sanitize_diagnostic_text(c["status"]),
                "detail": sanitize_diagnostic_text(c["detail"]),
            }
            for c in diag["checks"]
        ],
    }
    raw_json = sanitize_diagnostic_text(json.dumps(safe_payload, indent=2))
    dest_path.parent.mkdir(parents=True, exist_ok=True)
    dest_path.write_text(raw_json, encoding="utf-8")
    return dest_path
