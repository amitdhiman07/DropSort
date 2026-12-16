"""GitHub Releases update checker and safe in-place updater (preserves .venv and user data).

Users are only offered an update when a GitHub *Release* is published with a version
newer than the one they run. Ordinary pushes to main are never shipped to users.

Each release must carry two assets, built by .github/workflows/release.yml:
  dropsort-update.zip          the app source
  dropsort-update.zip.sha256   its SHA-256, verified before anything is installed
"""

from __future__ import annotations

import hashlib
import json
import os
import shutil
import ssl
import subprocess
import sys
import tempfile
import urllib.error
import urllib.request
import zipfile
from dataclasses import dataclass
from pathlib import Path
from typing import Callable, Optional, Tuple

from dropsort import __version__

DEFAULT_GITHUB_REPO = "amitdhiman07/DropSort"
# DropSort's update service: answers "what's the latest release?" with GitHub's own reply
# and keeps an anonymous count of daily check-ins (see the Publisher's counter/worker.js).
# The request is the same one the app always made; if the service can't be reached, the
# app asks GitHub directly. Empty means "ask GitHub directly".
UPDATE_SERVICE_URL = ""
UPDATE_SHA_FILENAME = ".dropsort_update_sha"  # records the installed release tag
UPDATE_ASSET_NAME = "dropsort-update.zip"
CHECKSUM_ASSET_NAME = UPDATE_ASSET_NAME + ".sha256"
MAX_UPDATE_BYTES = 200 * 1024 * 1024
CHECK_INTERVAL_SECONDS = 6 * 60 * 60
_ETAG_CACHE: dict[str, str] = {}
_JSON_CACHE: dict[str, dict] = {}


@dataclass
class UpdateInfo:
    """Describes an available DropSort update on GitHub."""

    available: bool
    remote_id: str  # release tag
    short_id: str
    title: str
    summary: str
    download_url: str
    source: str  # always "release"
    published_at: str = ""
    checksum_url: str = ""


def _parse_semver(raw: str) -> Tuple[int, ...]:
    clean = (raw or "").strip().lstrip("vV")
    nums = []
    for part in clean.split("."):
        digits = "".join(ch for ch in part if ch.isdigit())
        if not digits:
            break
        nums.append(int(digits))
    return tuple(nums) if nums else (0,)


def _find_git_root(project_root: Path) -> Optional[Path]:
    for candidate in (project_root, project_root.parent):
        if (candidate / ".git").exists():
            return candidate
    return None


def _ssl_context() -> ssl.SSLContext:
    """Build a reliable TLS context on macOS (python.org) and Windows."""
    try:
        import certifi  # type: ignore

        return ssl.create_default_context(cafile=certifi.where())
    except Exception:
        pass
    mac_pem = Path("/etc/ssl/cert.pem")
    if mac_pem.exists():
        try:
            return ssl.create_default_context(cafile=str(mac_pem))
        except Exception:
            pass
    return ssl.create_default_context()


def _fetch_json(url: str, timeout: float = 5.0, use_etag: bool = True) -> Optional[dict]:
    headers = {
        "Accept": "application/vnd.github+json",
        "User-Agent": f"DropSort/{__version__}",
    }
    if use_etag and url in _ETAG_CACHE:
        headers["If-None-Match"] = _ETAG_CACHE[url]
    req = urllib.request.Request(url, headers=headers, method="GET")
    try:
        with urllib.request.urlopen(req, timeout=timeout, context=_ssl_context()) as resp:
            etag = resp.headers.get("ETag")
            data = json.loads(resp.read().decode("utf-8"))
            if isinstance(data, dict):
                if etag:
                    _ETAG_CACHE[url] = etag
                    _JSON_CACHE[url] = data
                return data
            return None
    except urllib.error.HTTPError as exc:
        if exc.code == 304 and url in _JSON_CACHE:
            return _JSON_CACHE[url]
        if exc.code == 404:
            return {}  # e.g. no release published yet: reachable, nothing to install
        return None
    except Exception:
        return None


def _release_summary(body: str, tag: str) -> str:
    """First readable line of the release notes (skips Markdown headings and bullets)."""
    for line in (body or "").splitlines():
        text = line.strip().lstrip("-*• ").strip()
        if text and not text.startswith("#"):
            return text[:120]
    return f"DropSort {tag} is available"


def _asset_url(release: dict, name: str, repo: str = DEFAULT_GITHUB_REPO) -> str:
    """Download link for a release asset, only if it points at this repo's GitHub releases.

    The release info may come through the update service, so links elsewhere are refused:
    the package and its checksum are always fetched from GitHub itself.
    """
    allowed = f"https://github.com/{repo}/releases/download/"
    for asset in release.get("assets") or []:
        if isinstance(asset, dict) and asset.get("name") == name:
            url = str(asset.get("browser_download_url") or "")
            return url if url.startswith(allowed) and ".." not in url else ""
    return ""


def _fetch_latest_release(repo: str, timeout: float) -> Optional[dict]:
    """Ask the update service first (when set up for this repo), then GitHub directly."""
    if UPDATE_SERVICE_URL and repo == DEFAULT_GITHUB_REPO:
        via_service = _fetch_json(UPDATE_SERVICE_URL.rstrip("/") + "/v1/releases/latest", timeout=timeout)
        if via_service is not None:
            return via_service
    return _fetch_json(f"https://api.github.com/repos/{repo}/releases/latest", timeout=timeout)


def check_for_updates(
    project_root: Path,
    repo: str = DEFAULT_GITHUB_REPO,
    current_version: str = __version__,
    timeout: float = 5.0,
) -> Optional[UpdateInfo]:
    """Check the latest published GitHub Release.

    Returns UpdateInfo (available=True/False), or None if GitHub couldn't be reached.
    Drafts and pre-releases are ignored (GitHub's /releases/latest skips them).
    """
    release = _fetch_latest_release(repo, timeout)
    if release is None:
        return None

    up_to_date = UpdateInfo(
        available=False,
        remote_id=current_version,
        short_id=f"v{current_version.lstrip('vV')}",
        title="Up to date",
        summary=f"DropSort v{current_version.lstrip('vV')} is the latest version.",
        download_url="",
        source="release",
    )
    tag = str(release.get("tag_name") or "").strip()
    if not tag or _parse_semver(tag) <= _parse_semver(current_version):
        return up_to_date

    zip_url = _asset_url(release, UPDATE_ASSET_NAME, repo)
    sum_url = _asset_url(release, CHECKSUM_ASSET_NAME, repo)
    if not zip_url or not sum_url:
        # Release published without the verified package (e.g. made by hand): don't offer it.
        up_to_date.summary = f"DropSort {tag} was released without an update package."
        return up_to_date

    return UpdateInfo(
        available=True,
        remote_id=tag,
        short_id=tag,
        title=f"DropSort {tag} available",
        summary=_release_summary(str(release.get("body") or ""), tag),
        download_url=zip_url,
        source="release",
        published_at=str(release.get("published_at") or ""),
        checksum_url=sum_url,
    )


def _file_sha256(path: Path) -> str:
    if not path.exists() or not path.is_file():
        return ""
    h = hashlib.sha256()
    with path.open("rb") as fh:
        while True:
            chunk = fh.read(65536)
            if not chunk:
                break
            h.update(chunk)
    return h.hexdigest()


def _locate_extracted_project_root(extract_dir: Path) -> Optional[Path]:
    for marker in extract_dir.rglob("dropsort/__init__.py"):
        return marker.parent.parent
    return None


def _copy_update_tree(src_root: Path, dst_root: Path) -> int:
    """Overlay updated source/launcher files onto dst_root while preserving .venv and .git."""
    copied = 0
    sync_dirs = ("dropsort", "tests", "packaging", "launchers", "DropSort.app", ".github")
    sync_files = (
        "requirements.txt",
        "pyproject.toml",
        "README.md",
        "LICENSE",
        "Setup DropSort.bat",
        "Launch DropSort.vbs",
        "Launch DropSort.command",
        "install_linux.sh",
    )

    for rel_dir in sync_dirs:
        sdir = src_root / rel_dir
        if not sdir.exists() or not sdir.is_dir():
            continue
        for item in sdir.rglob("*"):
            if item.is_dir():
                continue
            if "__pycache__" in item.parts or item.suffix == ".pyc":
                continue
            rel = item.relative_to(src_root)
            target = dst_root / rel
            target.parent.mkdir(parents=True, exist_ok=True)
            shutil.copy2(item, target)
            copied += 1

    # Remove files that were deleted upstream, but only inside the app's own code folders
    for rel_dir in sync_dirs:
        sdir, ddir = src_root / rel_dir, dst_root / rel_dir
        if not sdir.is_dir() or not ddir.is_dir():
            continue
        for item in list(ddir.rglob("*")):
            if item.is_dir() or "__pycache__" in item.parts or item.suffix == ".pyc":
                continue
            if not (src_root / item.relative_to(dst_root)).exists():
                try:
                    item.unlink()
                except OSError:
                    pass

    for rel_file in sync_files:
        sfile = src_root / rel_file
        if sfile.exists() and sfile.is_file():
            shutil.copy2(sfile, dst_root / rel_file)
            copied += 1

    for exec_rel in (
        "Launch DropSort.command",
        "install_linux.sh",
        "DropSort.app/Contents/MacOS/DropSort",
    ):
        exec_path = dst_root / exec_rel
        if exec_path.exists():
            try:
                exec_path.chmod(exec_path.stat().st_mode | 0o755)
            except OSError:
                pass
    return copied


def apply_in_place_update(
    project_root: Path,
    update_info: UpdateInfo,
    progress_cb: Optional[Callable[[str], None]] = None,
    timeout: float = 30.0,
) -> Tuple[bool, str]:
    """Update DropSort in place without re-cloning or deleting .venv/settings.

    Returns (ok, status_message).
    """
    req_before = _file_sha256(project_root / "requirements.txt")
    tag = update_info.remote_id
    git_root = _find_git_root(project_root)

    # A Git checkout is updated with Git (fast-forward to the release tag), never overwritten.
    if git_root is not None:
        return _update_git_checkout(git_root, project_root, tag, req_before, progress_cb, timeout)

    if not update_info.download_url or not update_info.checksum_url:
        return False, "This release has no verified update package."

    if progress_cb:
        progress_cb("Downloading update…")
    try:
        expected = _download(update_info.checksum_url, timeout, 4096).decode("ascii", "replace").split()
        expected_sha = expected[0].lower() if expected else ""
        if len(expected_sha) != 64:
            return False, "Update checksum file is invalid; nothing was changed."
        data = _download(update_info.download_url, timeout, MAX_UPDATE_BYTES)
        if hashlib.sha256(data).hexdigest() != expected_sha:
            return False, "Downloaded update failed its checksum check; nothing was changed."

        with tempfile.TemporaryDirectory() as tmpdir:
            tmp_path = Path(tmpdir)
            zip_path = tmp_path / UPDATE_ASSET_NAME
            zip_path.write_bytes(data)

            if progress_cb:
                progress_cb("Installing update…")
            extract_dir = (tmp_path / "extracted").resolve()
            with zipfile.ZipFile(zip_path, "r") as zf:
                for member in zf.namelist():
                    if not (extract_dir / member).resolve().is_relative_to(extract_dir):
                        return False, "Update package contains unsafe paths; nothing was changed."
                zf.extractall(extract_dir)

            src_root = _locate_extracted_project_root(extract_dir)
            if src_root is None:
                return False, "Update package did not contain DropSort; nothing was changed."

            copied = _copy_update_tree(src_root, project_root)
            if copied <= 0:
                return False, "No files were updated."
            (project_root / UPDATE_SHA_FILENAME).write_text(tag, encoding="utf-8")
    except Exception as exc:
        return False, f"Update failed: {exc}"

    return _maybe_install_deps(project_root, req_before, progress_cb, f"Updated to {update_info.short_id}.")


def _download(url: str, timeout: float, max_bytes: int) -> bytes:
    req = urllib.request.Request(url, headers={"User-Agent": f"DropSort/{__version__}"}, method="GET")
    with urllib.request.urlopen(req, timeout=timeout, context=_ssl_context()) as resp:
        data = resp.read(max_bytes + 1)
    if len(data) > max_bytes:
        raise ValueError("update package is too large")
    return data


def _update_git_checkout(
    git_root: Path,
    project_root: Path,
    tag: str,
    req_before: str,
    progress_cb: Optional[Callable[[str], None]],
    timeout: float,
) -> Tuple[bool, str]:
    manual = f"This copy of DropSort is a Git checkout. Update it with: git pull && git checkout {tag}"
    if not shutil.which("git"):
        return False, manual
    if progress_cb:
        progress_cb(f"Updating Git checkout to {tag}…")

    def git(*args: str) -> subprocess.CompletedProcess:
        return subprocess.run(
            ["git", "-c", "core.fileMode=false", "-C", str(git_root), *args],
            capture_output=True,
            text=True,
            timeout=timeout,
            check=False,
        )

    try:
        # Fetching a tag never touches the working tree, so it is safe even with local edits.
        if git("fetch", "--no-tags", "origin", f"refs/tags/{tag}:refs/tags/{tag}").returncode != 0:
            return False, manual
        # Already contains this release (e.g. the developer's own checkout that just
        # published it): nothing to merge, so local edits are irrelevant. Just relaunch.
        if git("merge-base", "--is-ancestor", f"refs/tags/{tag}", "HEAD").returncode == 0:
            return True, f"Already on {tag}. Restarting to load it."
        if git("status", "--porcelain", "--untracked-files=no").stdout.strip():
            return False, "Your DropSort folder has local changes, so it wasn't updated. " + manual
        if git("merge", "--ff-only", f"refs/tags/{tag}").returncode != 0:
            return False, manual
    except Exception:
        return False, manual
    return _maybe_install_deps(project_root, req_before, progress_cb, f"Updated to {tag}.")


def _maybe_install_deps(
    project_root: Path,
    req_before: str,
    progress_cb: Optional[Callable[[str], None]],
    base_msg: str,
) -> Tuple[bool, str]:
    req_path = project_root / "requirements.txt"
    req_after = _file_sha256(req_path)
    if req_after and req_after != req_before:
        if progress_cb:
            progress_cb("Installing updated dependencies…")
        try:
            res = subprocess.run(
                [sys.executable, "-m", "pip", "install", "-r", str(req_path)],
                capture_output=True,
                text=True,
                timeout=120,
                check=False,
            )
            if res.returncode != 0:
                err = (res.stderr or res.stdout or "").strip().splitlines()[-1:] or ["pip error"]
                return False, f"Code updated, but dependency install failed: {err[0]}"
        except Exception as exc:
            return False, f"Code updated, but dependency install failed: {exc}"
    return True, base_msg


def relaunch_dropsort(project_root: Path) -> None:
    """Spawn a fresh DropSort process cleanly after an in-place update."""
    env = os.environ.copy()
    env["PYTHONPATH"] = str(project_root)
    cmd = [sys.executable, "-m", "dropsort"]
    kwargs: dict = {"cwd": str(project_root), "env": env}
    if sys.platform == "win32":
        pythonw = Path(sys.executable).with_name("pythonw.exe")
        if pythonw.exists():
            cmd[0] = str(pythonw)
        kwargs["creationflags"] = getattr(subprocess, "DETACHED_PROCESS", 0x00000008)
    else:
        kwargs["start_new_session"] = True
    subprocess.Popen(cmd, **kwargs)
