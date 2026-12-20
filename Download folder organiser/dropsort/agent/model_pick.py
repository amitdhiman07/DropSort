"""Pick a local Ollama model that fits in the memory available right now."""

from __future__ import annotations

import json
import os
import subprocess
import sys
import time
import urllib.request
from typing import Any, Dict, Optional, Tuple

_CACHE: Dict[str, Tuple[float, Any]] = {}
_HEADROOM_GB = 0.75


def _cached(key: str, ttl: float, loader):
    now = time.monotonic()
    hit = _CACHE.get(key)
    if hit and now - hit[0] < ttl:
        return hit[1]
    value = loader()
    _CACHE[key] = (now, value)
    return value


def available_ram_gb() -> Optional[float]:
    """Memory that can be given to a model soon, in GiB. None if it cannot be measured."""
    try:
        if sys.platform == "darwin":
            return _macos_available_gb()
        if sys.platform == "win32":
            return _windows_available_gb()
        return _linux_available_gb()
    except Exception:
        return None


def _macos_available_gb() -> Optional[float]:
    out = subprocess.check_output(["vm_stat"], text=True, timeout=2)
    page = os.sysconf("SC_PAGE_SIZE")
    stats: Dict[str, int] = {}
    for line in out.splitlines():
        if ":" not in line:
            continue
        key, raw = line.split(":", 1)
        digits = raw.strip().rstrip(".")
        if digits.isdigit():
            stats[key.strip()] = int(digits)
    pages = (
        stats.get("Pages free", 0)
        + stats.get("Pages inactive", 0)
        + stats.get("Pages speculative", 0)
        + stats.get("Pages purgeable", 0)
    )
    if pages <= 0 or page <= 0:
        return None
    return pages * page / (1024**3)


def _windows_available_gb() -> Optional[float]:
    import ctypes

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
        return stat.ullAvailPhys / (1024**3)
    return None


def _linux_available_gb() -> Optional[float]:
    with open("/proc/meminfo", encoding="utf-8") as fh:
        for line in fh:
            if line.startswith("MemAvailable:"):
                kb = float(line.split()[1])
                return kb / (1024**2)
    return None


def _get_json(url: str, timeout: float = 1.5) -> Dict[str, Any]:
    req = urllib.request.Request(url, method="GET")
    with urllib.request.urlopen(req, timeout=timeout) as resp:
        data = json.loads(resp.read().decode("utf-8"))
    return data if isinstance(data, dict) else {}


def installed_model_sizes(url: str) -> Dict[str, float]:
    """Installed model name -> size in GiB."""

    def _load() -> Dict[str, float]:
        sizes: Dict[str, float] = {}
        try:
            data = _get_json(url.rstrip("/") + "/api/tags")
        except Exception:
            return sizes
        for entry in data.get("models") or []:
            name = str(entry.get("name") or "").strip()
            size = entry.get("size")
            if not name or not isinstance(size, (int, float)) or size <= 0:
                continue
            gib = float(size) / (1024**3)
            sizes[name] = gib
            sizes.setdefault(name.split(":", 1)[0], gib)
        return sizes

    return _cached("sizes:" + url, 30.0, _load)


def loaded_ollama_gb(url: str) -> float:
    """Memory currently held by loaded Ollama models, which can be reused for the next model."""
    try:
        data = _get_json(url.rstrip("/") + "/api/ps", timeout=1.0)
    except Exception:
        return 0.0
    total = 0.0
    for entry in data.get("models") or []:
        size = entry.get("size") or entry.get("size_vram") or 0
        if isinstance(size, (int, float)) and size > 0:
            total += float(size) / (1024**3)
    return total


def model_need_gb(url: str, model: str) -> Optional[float]:
    sizes = installed_model_sizes(url)
    name = (model or "").strip()
    if not name:
        return None
    if name in sizes:
        return sizes[name] + _HEADROOM_GB
    base = name.split(":", 1)[0]
    if base in sizes:
        return sizes[base] + _HEADROOM_GB
    return None


def model_fits(url: str, model: str, available_gb: Optional[float] = None) -> bool:
    need = model_need_gb(url, model)
    if need is None:
        return True
    free = available_ram_gb() if available_gb is None else available_gb
    if free is None:
        return True
    return free + loaded_ollama_gb(url) >= need


def think_setting(model: str, wanted: bool):
    """gpt-oss cannot turn thinking off; use low effort when a short answer is enough."""
    if "gpt-oss" in (model or "").strip().lower():
        return "medium" if wanted else "low"
    return bool(wanted)


def choose_answer_model(config: Any, *, prefer_smart: bool) -> str:
    """Use the smart model when it fits in RAM, then the middle model, otherwise the daily model."""
    url = str(getattr(config, "ollama_url", "") or "http://localhost:11434")
    daily = config.daily_ollama_model() if hasattr(config, "daily_ollama_model") else str(getattr(config, "ollama_model", "") or "llama3.2")
    smart = config.smart_ollama_model() if hasattr(config, "smart_ollama_model") else daily
    mid = config.mid_ollama_model() if hasattr(config, "mid_ollama_model") else str(getattr(config, "ollama_mid_model", "") or "").strip()
    free = available_ram_gb()
    if prefer_smart:
        if model_fits(url, smart, free):
            return smart
        if mid and mid not in (smart, daily) and model_fits(url, mid, free):
            return mid
    if model_fits(url, daily, free):
        return daily

    sizes = installed_model_sizes(url)
    budget = (free or 0.0) + loaded_ollama_gb(url)
    fitting = [
        (size, name)
        for name, size in sizes.items()
        if ":" in name and free is not None and size + _HEADROOM_GB <= budget
        and not any(skip in name for skip in ("embed", "moondream"))
    ]
    if fitting:
        fitting.sort(reverse=True)
        return fitting[0][1]
    return daily
