"""Cross-platform OS helpers for macOS, Windows, and Linux."""

from __future__ import annotations

import os
import shutil
import subprocess
import sys
from pathlib import Path
from typing import Dict, Iterable, List, Optional, Tuple
from xml.sax.saxutils import escape as xml_escape


def _norm_path_key(path: Path | str) -> str:
    return os.path.normcase(os.path.normpath(str(path)))


def batch_paths_exist(paths: Iterable[Path | str], scandir_threshold: int = 4) -> Dict[str, bool]:
    """Check existence of many paths with minimal filesystem syscalls (batches via os.scandir)."""
    by_parent: Dict[str, List[Tuple[str, Path]]] = {}
    unique: Dict[str, Path] = {}
    for raw in paths:
        p = Path(raw)
        key = _norm_path_key(p)
        if key not in unique:
            unique[key] = p
            parent_key = _norm_path_key(p.parent)
            by_parent.setdefault(parent_key, []).append((key, p))

    results: Dict[str, bool] = {}
    for entries in by_parent.values():
        if len(entries) >= scandir_threshold:
            parent_dir = entries[0][1].parent
            try:
                with os.scandir(parent_dir) as it:
                    present = {os.path.normcase(e.name) for e in it}
                for key, p in entries:
                    results[key] = os.path.normcase(p.name) in present
                continue
            except OSError:
                pass
        for key, p in entries:
            try:
                results[key] = p.exists()
            except OSError:
                results[key] = False
    return results


def batch_path_sizes(paths: Iterable[Path | str], scandir_threshold: int = 4) -> Dict[str, Optional[int]]:
    """Return file size in bytes (or None if missing) using os.scandir batching on Windows/POSIX."""
    by_parent: Dict[str, List[Tuple[str, Path]]] = {}
    unique: Dict[str, Path] = {}
    for raw in paths:
        p = Path(raw)
        key = _norm_path_key(p)
        if key not in unique:
            unique[key] = p
            parent_key = _norm_path_key(p.parent)
            by_parent.setdefault(parent_key, []).append((key, p))

    results: Dict[str, Optional[int]] = {}
    for entries in by_parent.values():
        if len(entries) >= scandir_threshold:
            parent_dir = entries[0][1].parent
            try:
                wanted = {os.path.normcase(p.name) for _k, p in entries}
                sizes_by_name: Dict[str, Optional[int]] = {}
                with os.scandir(parent_dir) as it:
                    for e in it:
                        ename = os.path.normcase(e.name)
                        if ename in wanted:
                            try:
                                sizes_by_name[ename] = int(e.stat(follow_symlinks=True).st_size)
                            except OSError:
                                sizes_by_name[ename] = 0
                for key, p in entries:
                    results[key] = sizes_by_name.get(os.path.normcase(p.name))
                continue
            except OSError:
                pass
        for key, p in entries:
            try:
                results[key] = int(p.stat().st_size)
            except OSError:
                results[key] = None
    return results


def get_os_name() -> str:
    """Return normalized OS identifier: 'macos', 'windows', or 'linux'."""
    if sys.platform == "darwin":
        return "macos"
    if sys.platform.startswith("win"):
        return "windows"
    return "linux"


def get_downloads_dir() -> Path:
    """Resolve the user's Downloads directory across macOS, Windows, and Linux."""
    os_name = get_os_name()

    if os_name == "linux":
        xdg_config = Path.home() / ".config" / "user-dirs.dirs"
        if xdg_config.exists():
            try:
                for line in xdg_config.read_text(encoding="utf-8", errors="ignore").splitlines():
                    line = line.strip()
                    if line.startswith("XDG_DOWNLOAD_DIR="):
                        raw = line.split("=", 1)[1].strip().strip('"')
                        expanded = raw.replace("$HOME", str(Path.home()))
                        candidate = Path(os.path.expandvars(expanded)).expanduser()
                        if candidate.exists():
                            return candidate
            except OSError:
                pass

    if os_name == "windows":
        try:
            import winreg

            subkey = r"Software\Microsoft\Windows\CurrentVersion\Explorer\User Shell Folders"
            with winreg.OpenKey(winreg.HKEY_CURRENT_USER, subkey) as key:
                value, _ = winreg.QueryValueEx(key, "{374DE290-123F-4565-9164-39C4925E467B}")
                candidate = Path(os.path.expandvars(value)).expanduser()
                if candidate.exists():
                    return candidate
        except Exception:
            pass

    return Path.home() / "Downloads"


def get_suggested_watch_folders() -> list[tuple[str, Path]]:
    """Return common user folders available for DropSort monitoring."""
    home = Path.home()
    candidates = [
        ("Downloads", get_downloads_dir()),
        ("Desktop", home / "Desktop"),
        ("Documents", home / "Documents"),
        ("Pictures", home / "Pictures"),
    ]
    seen = set()
    result = []
    for label, path in candidates:
        key = str(path)
        if key not in seen:
            seen.add(key)
            result.append((label, path))
    return result


def get_app_data_dir(app_name: str = "DropSort") -> Path:
    """Return the platform-appropriate persistent config/data directory."""
    os_name = get_os_name()
    if os_name == "macos":
        base = Path.home() / "Library" / "Application Support"
    elif os_name == "windows":
        appdata = os.environ.get("APPDATA")
        base = Path(appdata) if appdata else Path.home() / "AppData" / "Roaming"
    else:
        xdg_data = os.environ.get("XDG_CONFIG_HOME")
        base = Path(xdg_data) if xdg_data else Path.home() / ".config"
    target = base / app_name
    target.mkdir(parents=True, exist_ok=True)
    return target


def open_file(path: Path) -> bool:
    """Open a file or folder with the system's default application."""
    target = Path(path).expanduser()
    if not target.exists():
        return False
    os_name = get_os_name()
    try:
        if os_name == "macos":
            opened = subprocess.run(["open", str(target)], capture_output=True, text=True, timeout=20)
            return opened.returncode == 0
        if os_name == "windows":
            os.startfile(os.path.normpath(str(target)))  # type: ignore[attr-defined]
        else:
            opened = subprocess.run(["xdg-open", str(target)], capture_output=True, text=True, timeout=20)
            return opened.returncode == 0
        return True
    except Exception:
        return False


def reveal_in_file_manager(path: Path) -> bool:
    """Reveal and highlight a file in Finder, Explorer, or Linux file manager."""
    target = Path(path).expanduser()
    if not target.exists():
        return False
    os_name = get_os_name()
    try:
        if os_name == "macos":
            subprocess.Popen(["open", "-R", str(target)])
            return True
        if os_name == "windows":
            subprocess.Popen(["explorer", f"/select,{os.path.normpath(str(target))}"])
            return True

        # Linux: try freedesktop FileManager1 D-Bus interface to highlight exact file
        if shutil.which("dbus-send"):
            uri = target.resolve().as_uri()
            result = subprocess.run(
                [
                    "dbus-send",
                    "--session",
                    "--dest=org.freedesktop.FileManager1",
                    "--type=method_call",
                    "/org/freedesktop/FileManager1",
                    "org.freedesktop.FileManager1.ShowItems",
                    f"array:string:{uri}",
                    "string:",
                ],
                stdout=subprocess.DEVNULL,
                stderr=subprocess.DEVNULL,
                timeout=2,
            )
            if result.returncode == 0:
                return True

        subprocess.Popen(["xdg-open", str(target.parent)])
        return True
    except Exception:
        return False


def is_macos_screen_capture(path: Path) -> Optional[bool]:
    """Query macOS Spotlight metadata for kMDItemIsScreenCapture when on macOS."""
    if get_os_name() != "macos" or not shutil.which("mdls"):
        return None
    try:
        result = subprocess.run(
            ["mdls", "-raw", "-name", "kMDItemIsScreenCapture", str(path)],
            capture_output=True,
            text=True,
            timeout=2,
        )
        if result.returncode != 0:
            return None
        val = result.stdout.strip()
        if val == "1":
            return True
        if val == "0":
            return False
    except Exception:
        return None
    return None


def _find_macos_app_bundle(project_root: Path) -> Optional[Path]:
    """Locate DropSort.app in the workspace or /Applications if present."""
    for candidate in (project_root / "DropSort.app", Path("/Applications/DropSort.app")):
        if candidate.exists():
            return candidate
    return None


def _sync_macos_login_item(enabled: bool, app_bundle: Optional[Path]) -> None:
    """Best-effort sync of macOS System Settings -> Login Items for DropSort.app."""
    if app_bundle is None or not app_bundle.exists():
        return
    try:
        escaped_path = str(app_bundle).replace('"', '\\"')
        if enabled:
            script = (
                'tell application "System Events"\n'
                'if not (exists login item "DropSort") then\n'
                f'make login item at end with properties {{path:"{escaped_path}", hidden:true, name:"DropSort"}}\n'
                "end if\n"
                "end tell"
            )
        else:
            script = (
                'tell application "System Events"\n'
                'if exists login item "DropSort" then delete login item "DropSort"\n'
                "end tell"
            )
        subprocess.run(
            ["osascript", "-e", script],
            stdout=subprocess.DEVNULL,
            stderr=subprocess.DEVNULL,
            timeout=3,
            check=False,
        )
    except Exception:
        pass


def _reload_macos_launch_agent(plist_path: Path) -> bool:
    """Reload a macOS LaunchAgent into launchd for the active GUI session."""
    try:
        subprocess.run(
            ["launchctl", "unload", str(plist_path)],
            stdout=subprocess.DEVNULL,
            stderr=subprocess.DEVNULL,
            timeout=3,
            check=False,
        )
        res = subprocess.run(
            ["launchctl", "load", "-w", str(plist_path)],
            stdout=subprocess.DEVNULL,
            stderr=subprocess.DEVNULL,
            timeout=3,
            check=False,
        )
        if res.returncode == 0:
            return True
        uid = str(os.getuid()) if hasattr(os, "getuid") else ""
        if uid:
            subprocess.run(
                ["launchctl", "bootout", f"gui/{uid}", str(plist_path)],
                stdout=subprocess.DEVNULL,
                stderr=subprocess.DEVNULL,
                timeout=3,
                check=False,
            )
            boot = subprocess.run(
                ["launchctl", "bootstrap", f"gui/{uid}", str(plist_path)],
                stdout=subprocess.DEVNULL,
                stderr=subprocess.DEVNULL,
                timeout=3,
                check=False,
            )
            return boot.returncode == 0
    except Exception:
        pass
    return False


def set_autostart(enabled: bool, command: Optional[str] = None, start_in_tray: bool = True) -> Tuple[bool, str]:
    """Configure or remove OS login autostart for macOS, Windows, or Linux."""
    os_name = get_os_name()
    project_root = Path(__file__).resolve().parent.parent
    python_exe = sys.executable
    if os_name == "windows" and python_exe.lower().endswith("python.exe"):
        pythonw = Path(python_exe).with_name("pythonw.exe")
        if pythonw.exists():
            python_exe = str(pythonw)
    tray_arg = " --tray" if start_in_tray else ""
    cmd = command or f'"{python_exe}" -m dropsort{tray_arg}'

    try:
        if os_name == "macos":
            plist_dir = Path.home() / "Library" / "LaunchAgents"
            plist_dir.mkdir(parents=True, exist_ok=True)
            plist_path = plist_dir / "com.dropsort.agent.plist"
            app_bundle = _find_macos_app_bundle(project_root)

            if not enabled:
                if plist_path.exists():
                    subprocess.run(
                        ["launchctl", "unload", str(plist_path)],
                        stdout=subprocess.DEVNULL,
                        stderr=subprocess.DEVNULL,
                        timeout=3,
                        check=False,
                    )
                    plist_path.unlink()
                _sync_macos_login_item(False, app_bundle)
                return True, "Removed macOS LaunchAgent and Login Item."

            if command is None and app_bundle is not None:
                prog_args = ["/usr/bin/open", "-g", "-a", str(app_bundle)]
                if start_in_tray:
                    prog_args.extend(["--args", "--tray"])
            else:
                prog_args = [python_exe, "-m", "dropsort"]
                if start_in_tray:
                    prog_args.append("--tray")

            args_xml = "\n".join(f"        <string>{xml_escape(arg)}</string>" for arg in prog_args)
            log_path = xml_escape(str(get_app_data_dir() / "launchd.log"))
            root_xml = xml_escape(str(project_root))

            plist_content = f"""<?xml version="1.0" encoding="UTF-8"?>
<!DOCTYPE plist PUBLIC "-//Apple//DTD PLIST 1.0//EN" "http://www.apple.com/DTDs/PropertyList-1.0.dtd">
<plist version="1.0">
<dict>
    <key>Label</key>
    <string>com.dropsort.agent</string>
    <key>WorkingDirectory</key>
    <string>{root_xml}</string>
    <key>ProgramArguments</key>
    <array>
{args_xml}
    </array>
    <key>EnvironmentVariables</key>
    <dict>
        <key>PYTHONPATH</key>
        <string>{root_xml}</string>
        <key>PYTHONUNBUFFERED</key>
        <string>1</string>
    </dict>
    <key>LimitLoadToSessionType</key>
    <string>Aqua</string>
    <key>ProcessType</key>
    <string>Interactive</string>
    <key>RunAtLoad</key>
    <true/>
    <key>StandardOutPath</key>
    <string>{log_path}</string>
    <key>StandardErrorPath</key>
    <string>{log_path}</string>
</dict>
</plist>
"""
            plist_path.write_text(plist_content, encoding="utf-8")
            loaded = _reload_macos_launch_agent(plist_path)
            _sync_macos_login_item(True, app_bundle)
            if loaded:
                return True, f"Registered macOS login autostart ({plist_path.name})."
            return True, f"Saved LaunchAgent at {plist_path} (will run at login)."

        if os_name == "windows":
            import winreg

            subkey = r"Software\Microsoft\Windows\CurrentVersion\Run"
            win_cmd = command or f'cmd /c cd /d "{project_root}" && "{python_exe}" -m dropsort{tray_arg}'
            with winreg.OpenKey(winreg.HKEY_CURRENT_USER, subkey, 0, winreg.KEY_SET_VALUE) as key:
                if enabled:
                    winreg.SetValueEx(key, "DropSort", 0, winreg.REG_SZ, win_cmd)
                    return True, "Added DropSort to Windows Startup."
                try:
                    winreg.DeleteValue(key, "DropSort")
                except FileNotFoundError:
                    pass
                return True, "Removed DropSort from Windows Startup."

        # Linux XDG autostart
        autostart_dir = Path.home() / ".config" / "autostart"
        autostart_dir.mkdir(parents=True, exist_ok=True)
        desktop_file = autostart_dir / "dropsort.desktop"
        if not enabled:
            if desktop_file.exists():
                desktop_file.unlink()
            return True, "Removed Linux autostart entry."

        desktop_content = f"""[Desktop Entry]
Type=Application
Name=DropSort
Comment=Smart Downloads Organiser
Path={project_root}
Exec={cmd}
Terminal=false
Categories=Utility;
X-GNOME-Autostart-enabled=true
"""
        desktop_file.write_text(desktop_content, encoding="utf-8")
        return True, f"Created autostart entry at {desktop_file}"
    except Exception as exc:
        return False, str(exc)


def get_autostart_status() -> Tuple[bool, str]:
    """Check whether OS login autostart is currently registered and up to date."""
    os_name = get_os_name()
    try:
        if os_name == "macos":
            plist_path = Path.home() / "Library" / "LaunchAgents" / "com.dropsort.agent.plist"
            if not plist_path.exists():
                return False, "Not registered for macOS login"
            content = plist_path.read_text(encoding="utf-8", errors="ignore")
            if "<string>Aqua</string>" not in content:
                return False, "Outdated LaunchAgent (click Repair to update)"
            project_root = Path(__file__).resolve().parent.parent
            if _find_macos_app_bundle(project_root) is not None and "DropSort.app" not in content:
                return False, "LaunchAgent needs update for DropSort.app"
            res = subprocess.run(
                ["launchctl", "list", "com.dropsort.agent"],
                stdout=subprocess.DEVNULL,
                stderr=subprocess.DEVNULL,
                timeout=2,
                check=False,
            )
            if res.returncode == 0:
                return True, "Active in macOS LaunchAgents (Aqua session)"
            return True, "LaunchAgent saved (will start on next login)"

        if os_name == "windows":
            import winreg

            subkey = r"Software\Microsoft\Windows\CurrentVersion\Run"
            try:
                with winreg.OpenKey(winreg.HKEY_CURRENT_USER, subkey, 0, winreg.KEY_READ) as key:
                    winreg.QueryValueEx(key, "DropSort")
                    return True, "Active in Windows Startup"
            except FileNotFoundError:
                return False, "Not registered in Windows Startup"

        desktop_file = Path.home() / ".config" / "autostart" / "dropsort.desktop"
        if desktop_file.exists():
            return True, "Active in XDG autostart"
        return False, "Not registered in XDG autostart"
    except Exception as exc:
        return False, f"Unable to verify autostart ({exc})"


def ensure_autostart_registered(enabled: bool) -> None:
    """Silently ensure OS login autostart matches config on startup when permitted."""
    if not enabled:
        return
    try:
        active, reason = get_autostart_status()
        if not active and "Unable to verify" not in reason:
            set_autostart(True)
    except Exception:
        pass


def preview_file(path: Path) -> bool:
    """Quick-preview a file using macOS Quick Look or the system default viewer."""
    target = Path(path)
    if not target.exists():
        return False
    if get_os_name() == "macos" and shutil.which("qlmanage"):
        try:
            subprocess.Popen(
                ["qlmanage", "-p", str(target)],
                stdout=subprocess.DEVNULL,
                stderr=subprocess.DEVNULL,
            )
            return True
        except Exception:
            pass
    return open_file(target)


def move_to_trash(path: Path) -> Tuple[bool, str]:
    """Move a file to the OS Trash / Recycle Bin safely."""
    target = Path(path)
    if not target.exists():
        return False, f"File does not exist: {target}"

    os_name = get_os_name()
    try:
        if os_name == "macos":
            escaped = str(target.resolve()).replace("\\", "\\\\").replace('"', '\\"')
            res = subprocess.run(
                [
                    "osascript",
                    "-e",
                    f'tell application "Finder" to delete POSIX file "{escaped}"',
                ],
                stdout=subprocess.DEVNULL,
                stderr=subprocess.PIPE,
                text=True,
                timeout=8,
            )
            if res.returncode == 0 and not target.exists():
                return True, f"Moved '{target.name}' to Trash."

            # Fallback to ~/.Trash when Finder automation isn't available (e.g., headless CI)
            trash_dir = Path.home() / ".Trash"
            trash_dir.mkdir(parents=True, exist_ok=True)
            dest = trash_dir / target.name
            counter = 1
            while dest.exists():
                dest = trash_dir / f"{target.stem} ({counter}){target.suffix}"
                counter += 1
            shutil.move(str(target), str(dest))
            return True, f"Moved '{target.name}' to Trash."

        if os_name == "windows":
            escaped_win = str(target.resolve()).replace("'", "''")
            ps_cmd = (
                "Add-Type -AssemblyName Microsoft.VisualBasic; "
                "[Microsoft.VisualBasic.FileIO.FileSystem]::DeleteFile("
                f"'{escaped_win}', 'OnlyErrorDialogs', 'SendToRecycleBin')"
            )
            res = subprocess.run(
                ["powershell", "-NoProfile", "-Command", ps_cmd],
                stdout=subprocess.DEVNULL,
                stderr=subprocess.PIPE,
                text=True,
                timeout=10,
            )
            if res.returncode == 0 and not target.exists():
                return True, f"Moved '{target.name}' to Recycle Bin."
            return False, res.stderr.strip() or "Could not move file to Recycle Bin."

        # Linux: gio trash or Freedesktop Trash spec
        if shutil.which("gio"):
            res = subprocess.run(
                ["gio", "trash", str(target)],
                stdout=subprocess.DEVNULL,
                stderr=subprocess.PIPE,
                text=True,
                timeout=8,
            )
            if res.returncode == 0 and not target.exists():
                return True, f"Moved '{target.name}' to Trash."

        from datetime import datetime
        from urllib.parse import quote

        trash_root = Path(os.environ.get("XDG_DATA_HOME") or (Path.home() / ".local" / "share")) / "Trash"
        files_dir = trash_root / "files"
        info_dir = trash_root / "info"
        files_dir.mkdir(parents=True, exist_ok=True)
        info_dir.mkdir(parents=True, exist_ok=True)

        dest = files_dir / target.name
        counter = 1
        while dest.exists():
            dest = files_dir / f"{target.stem} ({counter}){target.suffix}"
            counter += 1
        info_path = info_dir / f"{dest.name}.trashinfo"
        del_date = datetime.now().strftime("%Y-%m-%dT%H:%M:%S")
        info_path.write_text(
            f"[Trash Info]\nPath={quote(str(target.resolve()))}\nDeletionDate={del_date}\n",
            encoding="utf-8",
        )
        shutil.move(str(target), str(dest))
        return True, f"Moved '{target.name}' to Trash."
    except Exception as exc:
        return False, str(exc)


def create_latest_smart_folder(
    watch_dirs: List[Path],
    target_dir: Optional[Path] = None,
) -> Tuple[bool, str]:
    """Create a native OS 'Latest Sorted' smart folder / search view for watched folders."""
    roots = [Path(p).expanduser().resolve() for p in watch_dirs if Path(p).exists()]
    if not roots:
        return False, "No existing watched folders to index."

    out_dir = Path(target_dir) if target_dir else roots[0]
    out_dir.mkdir(parents=True, exist_ok=True)
    os_name = get_os_name()

    try:
        if os_name == "macos":
            smart_path = out_dir / "DropSort Latest.savedSearch"
            scope_items = "\n".join(
                f"                    <string>{xml_escape(str(r))}</string>" for r in roots
            )
            plist_xml = f"""<?xml version="1.0" encoding="UTF-8"?>
<!DOCTYPE plist PUBLIC "-//Apple//DTD PLIST 1.0//EN" "http://www.apple.com/DTDs/PropertyList-1.0.dtd">
<plist version="1.0">
<dict>
    <key>CompatibleVersion</key>
    <integer>1</integer>
    <key>RawQuery</key>
    <string>(kMDItemFSContentChangeDate &gt;= $time.today(-30)) &amp;&amp; (kMDItemContentType != 'public.folder')</string>
    <key>RawQueryDict</key>
    <dict>
        <key>FinderFilesOnly</key>
        <true/>
        <key>RawQuery</key>
        <string>(kMDItemFSContentChangeDate &gt;= $time.today(-30)) &amp;&amp; (kMDItemContentType != 'public.folder')</string>
        <key>SearchScopes</key>
        <array>
{scope_items}
        </array>
    </dict>
    <key>SearchCriteria</key>
    <dict>
        <key>FXScopeArrayOfPaths</key>
        <array>
{scope_items}
        </array>
    </dict>
    <key>ViewSettings</key>
    <dict>
        <key>WindowState</key>
        <dict>
            <key>ViewStyle</key>
            <string>Nlsv</string>
        </dict>
    </dict>
</dict>
</plist>
"""
            smart_path.write_text(plist_xml, encoding="utf-8")
            return True, str(smart_path)

        if os_name == "windows":
            smart_path = out_dir / "DropSort Latest.search-ms"
            include_nodes = "\n".join(
                f'        <include path="{xml_escape(str(r))}" />' for r in roots
            )
            search_xml = f"""<?xml version="1.0"?>
<persistedQuery version="1.0">
  <viewInfo viewMode="details" iconSize="16" stackIconSize="0" displayName="DropSort Latest">
    <sortList>
      <sort viewField="System.DateModified" direction="descending" />
    </sortList>
  </viewInfo>
  <query>
    <kindList>
      <kind name="item" />
    </kindList>
    <scope>
{include_nodes}
    </scope>
  </query>
</persistedQuery>
"""
            smart_path.write_text(search_xml, encoding="utf-8")
            return True, str(smart_path)

        # Linux: create _DropSort Latest symlink directory pointing to newest files
        smart_dir = out_dir / "_DropSort Latest"
        smart_dir.mkdir(parents=True, exist_ok=True)
        for existing in list(smart_dir.iterdir()):
            if existing.is_symlink():
                existing.unlink()

        collected = []
        for root in roots:
            for item in root.rglob("*"):
                if item.is_file() and not item.name.startswith(".") and smart_dir not in item.parents:
                    try:
                        collected.append((item.stat().st_mtime, item))
                    except OSError:
                        pass
        collected.sort(key=lambda pair: pair[0], reverse=True)
        for idx, (_, file_path) in enumerate(collected[:50], start=1):
            link_path = smart_dir / f"{idx:02d}_{file_path.name}"
            if not link_path.exists():
                link_path.symlink_to(file_path)
        return True, str(smart_dir)
    except Exception as exc:
        return False, str(exc)


_LIBSYSTEM_HANDLE = None


def _read_macos_xattr(path: Path, attr: str) -> Optional[bytes]:
    """Read a macOS extended attribute via libSystem without spawning a subprocess."""
    if get_os_name() != "macos":
        return None
    global _LIBSYSTEM_HANDLE
    try:
        import ctypes

        if _LIBSYSTEM_HANDLE is None:
            lib = ctypes.CDLL("/usr/lib/libSystem.B.dylib")
            lib.getxattr.argtypes = [
                ctypes.c_char_p,
                ctypes.c_char_p,
                ctypes.c_void_p,
                ctypes.c_size_t,
                ctypes.c_uint32,
                ctypes.c_int,
            ]
            lib.getxattr.restype = ctypes.c_ssize_t
            _LIBSYSTEM_HANDLE = lib

        p_bytes = os.fsencode(str(path))
        a_bytes = attr.encode("utf-8")
        size = _LIBSYSTEM_HANDLE.getxattr(p_bytes, a_bytes, None, 0, 0, 0)
        if size <= 0 or size > 65536:
            return None
        buf = ctypes.create_string_buffer(size)
        got = _LIBSYSTEM_HANDLE.getxattr(p_bytes, a_bytes, buf, size, 0, 0)
        if got <= 0:
            return None
        return buf.raw[:got]
    except Exception:
        return None


def get_download_origin_domains(path: Path) -> List[str]:
    """Extract clean source domain names from macOS kMDItemWhereFroms metadata."""
    if get_os_name() != "macos" or not path.exists():
        return []
    raw = _read_macos_xattr(path, "com.apple.metadata:kMDItemWhereFroms")
    if not raw:
        return []
    try:
        import plistlib
        from urllib.parse import urlparse

        urls = plistlib.loads(raw)
        if not isinstance(urls, list):
            return []
        domains: List[str] = []
        for item in urls:
            if not isinstance(item, str) or not item.strip():
                continue
            netloc = urlparse(item.strip()).netloc.lower()
            if netloc.startswith("www."):
                netloc = netloc[4:]
            host = netloc.split(":")[0]
            if host and host not in domains:
                domains.append(host)
        return domains
    except Exception:
        return []


# Keep Tuple imported for Python 3.9 runtime safety when needed
from typing import Tuple
