"""GitHub update checker and safe in-place updater (preserves .venv and user data)."""

from __future__ import annotations

import hashlib
import json
import os
import re
import shutil
import ssl
import subprocess
import sys
import tempfile
import urllib.error
import urllib.request
import zipfile
from dataclasses import dataclass
from datetime import datetime, timezone
from pathlib import Path
from typing import Callable, Optional, Tuple

from dropsort import __version__

DEFAULT_GITHUB_REPO = "amitdhiman07/DropSort"
UPDATE_SHA_FILENAME = ".dropsort_update_sha"
_ETAG_CACHE: dict[str, str] = {}
_JSON_CACHE: dict[str, dict] = {}


@dataclass
class UpdateInfo:
    """Describes an available DropSort update on GitHub."""

    available: bool
    remote_id: str  # commit SHA or release tag
    short_id: str
    title: str
    summary: str
    download_url: str
    source: str  # "release" or "branch"
    published_at: str = ""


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


def get_local_revision(project_root: Path) -> Tuple[str, Optional[Path]]:
    """Return (local_sha, git_root_or_none) for the installed DropSort folder."""
    sha_file = project_root / UPDATE_SHA_FILENAME
    git_root = _find_git_root(project_root)
    if git_root is not None:
        try:
            res = subprocess.run(
                ["git", "-C", str(git_root), "rev-parse", "HEAD"],
                capture_output=True,
                text=True,
                timeout=3,
                check=False,
            )
            if res.returncode == 0 and res.stdout.strip():
                return res.stdout.strip(), git_root
        except Exception:
            pass
    if sha_file.exists():
        try:
            txt = sha_file.read_text(encoding="utf-8").strip()
            if txt:
                return txt, None
        except OSError:
            pass
    return "", git_root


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
        return None
    except Exception:
        return None


def _github_http_head_sha(repo: str, timeout: float = 5.0) -> str:
    """Query live refs/heads/main via Git Smart HTTP (no 60s API CDN cache or 60/hr rate limit)."""
    url = f"https://github.com/{repo}.git/info/refs?service=git-upload-pack"
    req = urllib.request.Request(
        url,
        headers={"User-Agent": f"git/2.39 DropSort/{__version__}"},
        method="GET",
    )
    try:
        with urllib.request.urlopen(req, timeout=timeout, context=_ssl_context()) as resp:
            raw = resp.read(65536)
        m = re.search(rb"([0-9a-f]{40})\s+refs/heads/main(?:\x00|\s|$)", raw)
        if m:
            return m.group(1).decode("ascii")
    except Exception:
        pass
    return ""


def _is_ancestor(git_root: Path, remote_sha: str) -> bool:
    if not shutil.which("git"):
        return False
    try:
        anc = subprocess.run(
            ["git", "-C", str(git_root), "merge-base", "--is-ancestor", remote_sha, "HEAD"],
            capture_output=True,
            timeout=3,
            check=False,
        )
        return anc.returncode == 0
    except Exception:
        return False


def _git_remote_head_sha(git_root: Path, timeout: float = 8.0) -> str:
    """Query origin/main via git ls-remote (works for private repos and avoids API rate limits)."""
    if not shutil.which("git"):
        return ""
    try:
        res = subprocess.run(
            ["git", "-C", str(git_root), "ls-remote", "origin", "refs/heads/main"],
            capture_output=True,
            text=True,
            timeout=timeout,
            check=False,
        )
        if res.returncode == 0 and res.stdout.strip():
            first_line = res.stdout.strip().splitlines()[0]
            sha = first_line.split()[0].strip()
            if len(sha) >= 7:
                return sha
    except Exception:
        pass
    return ""


def _parse_iso_ts(raw: str) -> float:
    if not raw:
        return 0.0
    try:
        return datetime.fromisoformat(raw.replace("Z", "+00:00")).timestamp()
    except Exception:
        return 0.0


def check_for_updates(
    project_root: Path,
    repo: str = DEFAULT_GITHUB_REPO,
    current_version: str = __version__,
    timeout: float = 5.0,
) -> Optional[UpdateInfo]:
    """Check GitHub Releases and main branch for newer DropSort updates.

    Returns UpdateInfo (available=True/False), or None if offline/unreachable.
    """
    local_sha, git_root = get_local_revision(project_root)

    # 1. Check latest GitHub Release first (if tagged releases exist)
    rel_data = _fetch_json(f"https://api.github.com/repos/{repo}/releases/latest", timeout=timeout)
    if rel_data and rel_data.get("tag_name"):
        tag = str(rel_data["tag_name"]).strip()
        if _parse_semver(tag) > _parse_semver(current_version):
            body = str(rel_data.get("body") or "").strip().splitlines()
            summary = body[0][:120] if body else f"DropSort {tag} released"
            zip_url = str(
                rel_data.get("zipball_url")
                or f"https://github.com/{repo}/archive/refs/tags/{tag}.zip"
            )
            return UpdateInfo(
                available=True,
                remote_id=tag,
                short_id=tag,
                title=f"DropSort {tag} available",
                summary=summary,
                download_url=zip_url,
                source="release",
                published_at=str(rel_data.get("published_at") or ""),
            )

    # 2. Check live main branch head commit (Git Smart HTTP -> REST API -> git ls-remote)
    live_http_sha = _github_http_head_sha(repo, timeout=timeout)
    commit_data = _fetch_json(
        f"https://api.github.com/repos/{repo}/commits/main",
        timeout=timeout,
        use_etag=not bool(live_http_sha),
    )

    remote_sha = live_http_sha or (
        str(commit_data["sha"]).strip() if commit_data and commit_data.get("sha") else ""
    )
    if not remote_sha:
        # Fallback for private repos or GitHub REST API rate limits when running inside a git clone
        if git_root is not None:
            remote_sha = _git_remote_head_sha(git_root, timeout=max(timeout, 8.0))
            if remote_sha:
                short_sha = remote_sha[:7]
                is_newer = bool(local_sha and local_sha != remote_sha and not _is_ancestor(git_root, remote_sha))
                return UpdateInfo(
                    available=is_newer,
                    remote_id=remote_sha,
                    short_id=short_sha,
                    title=f"DropSort update ({short_sha})" if is_newer else "Up to date",
                    summary=(
                        "New changes pushed to GitHub — click Update now to install."
                        if is_newer
                        else f"Up to date ({short_sha})"
                    ),
                    download_url=f"https://github.com/{repo}/archive/refs/heads/main.zip",
                    source="git",
                )
        if rel_data is not None:
            return UpdateInfo(
                available=False,
                remote_id=current_version,
                short_id=current_version,
                title="Up to date",
                summary=f"DropSort v{current_version} is up to date.",
                download_url="",
                source="release",
            )
        return None

    short_sha = remote_sha[:7]
    commit_obj = (commit_data or {}).get("commit") or {}
    api_sha = str((commit_data or {}).get("sha") or "").strip()
    if api_sha == remote_sha and commit_obj:
        msg_lines = str(commit_obj.get("message") or "New DropSort improvements").strip().splitlines()
        summary = msg_lines[0][:120] if msg_lines else "New DropSort improvements"
        committer = commit_obj.get("committer") or commit_obj.get("author") or {}
        published_at = str(committer.get("date") or "")
    else:
        summary = f"New DropSort changes pushed ({short_sha})"
        published_at = ""

    is_newer = False
    if local_sha:
        if local_sha != remote_sha:
            is_newer = True
            # If running from a git clone that is ahead of origin/main, don't flag as needing update
            if git_root is not None and _is_ancestor(git_root, remote_sha):
                is_newer = False
    else:
        # Fresh ZIP install without .git or .dropsort_update_sha: compare commit date vs local code mtime
        init_file = project_root / "dropsort" / "__init__.py"
        local_mtime = init_file.stat().st_mtime if init_file.exists() else 0.0
        remote_ts = _parse_iso_ts(published_at)
        is_newer = remote_ts > local_mtime if (remote_ts and local_mtime) else bool(live_http_sha)

    return UpdateInfo(
        available=is_newer,
        remote_id=remote_sha,
        short_id=short_sha,
        title=f"DropSort update ({short_sha})" if is_newer else "Up to date",
        summary=summary if is_newer else f"Up to date ({short_sha})",
        download_url=f"https://github.com/{repo}/archive/refs/heads/main.zip",
        source="branch",
        published_at=published_at,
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
    _, git_root = get_local_revision(project_root)

    # Prefer fast-forward git pull when installed from a clean git clone
    if git_root is not None and shutil.which("git"):
        if progress_cb:
            progress_cb("Pulling latest changes via Git…")
        try:
            st = subprocess.run(
                ["git", "-C", str(git_root), "status", "--porcelain"],
                capture_output=True,
                text=True,
                timeout=5,
                check=False,
            )
            if st.returncode == 0 and not st.stdout.strip():
                pull = subprocess.run(
                    ["git", "-C", str(git_root), "pull", "--ff-only"],
                    capture_output=True,
                    text=True,
                    timeout=timeout,
                    check=False,
                )
                if pull.returncode == 0:
                    (project_root / UPDATE_SHA_FILENAME).write_text(
                        update_info.remote_id, encoding="utf-8"
                    )
                    return _maybe_install_deps(project_root, req_before, progress_cb, "Updated via git pull.")
        except Exception:
            pass

    if not update_info.download_url:
        return False, "No download URL available for this update."

    if progress_cb:
        progress_cb("Downloading update package…")
    try:
        with tempfile.TemporaryDirectory() as tmpdir:
            tmp_path = Path(tmpdir)
            zip_path = tmp_path / "dropsort_update.zip"
            req = urllib.request.Request(
                update_info.download_url,
                headers={"User-Agent": f"DropSort/{__version__}"},
                method="GET",
            )
            with urllib.request.urlopen(req, timeout=timeout, context=_ssl_context()) as resp:
                zip_path.write_bytes(resp.read())

            if progress_cb:
                progress_cb("Extracting updated files…")
            extract_dir = tmp_path / "extracted"
            with zipfile.ZipFile(zip_path, "r") as zf:
                zf.extractall(extract_dir)

            src_root = _locate_extracted_project_root(extract_dir)
            if src_root is None:
                return False, "Downloaded archive did not contain DropSort source files."

            copied = _copy_update_tree(src_root, project_root)
            if copied <= 0:
                return False, "No files were updated."

            (project_root / UPDATE_SHA_FILENAME).write_text(
                update_info.remote_id, encoding="utf-8"
            )
    except Exception as exc:
        return False, f"Update failed: {exc}"

    return _maybe_install_deps(
        project_root,
        req_before,
        progress_cb,
        f"Updated {copied} file(s) to {update_info.short_id}.",
    )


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
