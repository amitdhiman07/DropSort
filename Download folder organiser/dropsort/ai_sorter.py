"""Local Ollama structured classification, nested folder routing, and batch taxonomy clustering."""

from __future__ import annotations

import hashlib
import json
import re
import urllib.request
import xml.etree.ElementTree as ET
import zipfile
from dataclasses import asdict, dataclass, field
from pathlib import Path
from typing import Dict, List, Optional, Tuple

from dropsort.config import DropSortConfig
from dropsort.pdf_analyzer import (
    DEFAULT_MAX_PDF_BYTES,
    _read_pdf_text_guarded,
    extract_image_text_with_ocr,
    extract_pdf_text_with_ocr,
)

_SKIP_DIR_NAMES = {
    ".git",
    ".venv",
    "venv",
    "__pycache__",
    "node_modules",
    ".pytest_cache",
    "dropsort.app",
}

_OFFICE_TEXT_PATHS = {
    ".docx": ("word/document.xml",),
    ".pptx": ("ppt/slides/slide1.xml", "ppt/slides/slide2.xml", "ppt/slides/slide3.xml"),
    ".xlsx": ("xl/sharedStrings.xml",),
}

_PLAIN_TEXT_EXTS = {
    ".txt",
    ".md",
    ".markdown",
    ".csv",
    ".tsv",
    ".json",
    ".log",
    ".yaml",
    ".yml",
    ".xml",
    ".py",
    ".js",
    ".ts",
    ".tsx",
    ".jsx",
    ".html",
    ".css",
    ".sql",
    ".sh",
    ".toml",
    ".ini",
}

_IMAGE_EXTS = {".png", ".jpg", ".jpeg", ".webp", ".heic", ".tiff", ".bmp"}


@dataclass
class AISortDecision:
    """Structured routing decision produced by a local Ollama model."""

    category: str
    relative_folder: str
    subcategory: Optional[str] = None
    suggested_name: Optional[str] = None
    confidence: float = 0.78
    reason: str = "AI semantic nested route"
    tags: List[str] = field(default_factory=list)


def _strip_json_fences(raw: str) -> str:
    txt = (raw or "").strip()
    if txt.startswith("```"):
        txt = re.sub(r"^```[a-zA-Z0-9_-]*\s*", "", txt)
        txt = re.sub(r"\s*```$", "", txt)
    return txt.strip()


def _parse_json_object(raw: str) -> Optional[Dict[str, object]]:
    cleaned = _strip_json_fences(raw)
    try:
        obj = json.loads(cleaned)
        return obj if isinstance(obj, dict) else None
    except Exception:
        match = re.search(r"\{.*\}", cleaned, flags=re.DOTALL)
        if not match:
            return None
        try:
            obj = json.loads(match.group(0))
            return obj if isinstance(obj, dict) else None
        except Exception:
            return None


def _compute_sha256_fast(path: Path, max_bytes: int = DEFAULT_MAX_PDF_BYTES) -> str:
    try:
        if not path.exists() or not path.is_file() or path.stat().st_size > max_bytes:
            return ""
        digest = hashlib.sha256()
        with path.open("rb") as fh:
            while True:
                chunk = fh.read(65536)
                if not chunk:
                    break
                digest.update(chunk)
        return digest.hexdigest()
    except OSError:
        return ""


def discover_existing_folders(root: Path, max_depth: int = 3, limit: int = 60) -> List[str]:
    """Discover existing relative folder paths under root so AI reuses existing structure."""
    if not root.exists() or not root.is_dir():
        return []
    depth_cap = max(1, min(4, int(max_depth)))
    found: List[str] = []

    def _walk(cur: Path, depth: int) -> None:
        if depth > depth_cap or len(found) >= limit:
            return
        try:
            children = sorted((p for p in cur.iterdir() if p.is_dir()), key=lambda p: p.name.lower())
        except OSError:
            return
        for sub in children:
            name_low = sub.name.lower()
            if sub.name.startswith(".") or name_low in _SKIP_DIR_NAMES or name_low.endswith(".app"):
                continue
            rel = sub.relative_to(root).as_posix()
            found.append(rel)
            if len(found) >= limit:
                return
            _walk(sub, depth + 1)

    _walk(root, 1)
    return found


def _extract_office_xml_text(path: Path, max_chars: int = 2400) -> str:
    ext = path.suffix.lower()
    targets = _OFFICE_TEXT_PATHS.get(ext)
    if not targets:
        return ""
    try:
        with zipfile.ZipFile(path, "r") as zf:
            names = set(zf.namelist())
            parts: List[str] = []
            for xml_name in targets:
                if xml_name not in names:
                    continue
                raw = zf.read(xml_name)
                root = ET.fromstring(raw)
                texts = [t.strip() for t in root.itertext() if t and t.strip()]
                if texts:
                    parts.append(" ".join(texts))
            return " ".join(parts)[:max_chars]
    except Exception:
        return ""


def _extract_zip_manifest(path: Path, max_entries: int = 35) -> str:
    try:
        with zipfile.ZipFile(path, "r") as zf:
            names = [n for n in zf.namelist() if not n.startswith("__MACOSX/") and not n.endswith("/")]
            if not names:
                return ""
            return "Archive contents: " + ", ".join(names[:max_entries])
    except Exception:
        return ""


def extract_file_ai_context(
    path: Path,
    use_ocr: bool = True,
    max_chars: int = 2400,
) -> Tuple[str, str]:
    """Return (kind_label, compact_text_context) for PDFs, Office docs, archives, code, or images."""
    ext = path.suffix.lower()
    try:
        size = path.stat().st_size if path.exists() else 0
    except OSError:
        size = 0

    if ext == ".pdf":
        if size > DEFAULT_MAX_PDF_BYTES:
            return "large-pdf", ""
        text, status, title_hint = _read_pdf_text_guarded(path, max_pages=3, max_chars=max_chars)
        if status in ("encrypted", "corrupt"):
            return status, ""
        if len(text.strip()) < 40 and use_ocr:
            ocr = extract_pdf_text_with_ocr(path, max_pages=2)
            if ocr.strip():
                text = ocr
        combined = f"Title: {title_hint}\n{text}".strip() if title_hint else text.strip()
        return "pdf", " ".join(combined.split())[:max_chars]

    if ext in _OFFICE_TEXT_PATHS:
        return "office-doc", _extract_office_xml_text(path, max_chars=max_chars)

    if ext == ".zip":
        return "zip-archive", _extract_zip_manifest(path)[:max_chars]

    if ext in _PLAIN_TEXT_EXTS:
        try:
            if size <= 262144:
                raw = path.read_text(encoding="utf-8", errors="ignore")
                return "text", " ".join(raw.split())[:max_chars]
        except OSError:
            pass
        return "text", ""

    if ext in _IMAGE_EXTS:
        ocr = extract_image_text_with_ocr(path, max_chars=max_chars) if use_ocr else ""
        return "image", ocr

    return "binary", ""


def _clean_segment(seg: str) -> str:
    cleaned = re.sub(r'[<>:"/\\|?*\x00-\x1f]', " ", (seg or "").strip())
    cleaned = re.sub(r"\s+", " ", cleaned).strip(" .")
    if cleaned in ("", ".", "..") or cleaned.startswith("."):
        return ""
    return cleaned[:48].strip()


def sanitize_nested_folder(
    raw_path: str,
    allowed_roots: List[str],
    max_depth: int = 3,
    default_root: str = "Documents",
) -> Optional[Path]:
    """Sanitize an AI-proposed relative folder path, constraining roots and max depth."""
    norm = (raw_path or "").replace("\\", "/").strip().strip("/")
    if not norm:
        return None
    parts = [_clean_segment(p) for p in norm.split("/")]
    parts = [p for p in parts if p]
    if not parts:
        return None

    root_map = {r.lower(): r for r in allowed_roots if r.strip()}
    if parts[0].lower() in root_map:
        parts[0] = root_map[parts[0].lower()]
    elif default_root:
        clean_default = _clean_segment(default_root)
        if clean_default:
            parts.insert(0, clean_default)

    depth_cap = max(2, min(4, int(max_depth)))
    parts = parts[:depth_cap]
    if not parts:
        return None
    return Path(*parts)


def sanitize_suggested_filename(raw_name: str, original_path: Path) -> Optional[str]:
    """Validate an AI-suggested filename, preserving the original file extension."""
    clean = (raw_name or "").strip()
    if not clean:
        return None
    stem = Path(clean).stem
    safe = re.sub(r"[^A-Za-z0-9\s\-_.]", "", stem).strip()
    safe = re.sub(r"\s+", "_", safe)[:60].strip("_-.")
    if len(safe) < 4:
        return None
    suffix = original_path.suffix
    return f"{safe}{suffix}" if suffix else safe


def _allowed_roots(config: DropSortConfig) -> List[str]:
    roots = [config.pdfs_folder, config.screenshots_folder]
    roots.extend(config.category_extensions.keys())
    roots.extend(config.custom_keyword_rules.keys())
    if config.other_folder:
        roots.append(config.other_folder)
    return list(dict.fromkeys(r for r in roots if r and r.strip()))


def _post_ollama_generate(
    ollama_url: str,
    model: str,
    prompt: str,
    timeout: float = 15.0,
) -> Optional[str]:
    endpoint = ollama_url.rstrip("/") + "/api/generate"
    payload = json.dumps(
        {
            "model": model,
            "prompt": prompt,
            "format": "json",
            "stream": False,
            "keep_alive": "10m",
            "options": {"temperature": 0.0},
        }
    ).encode("utf-8")
    req = urllib.request.Request(
        endpoint,
        data=payload,
        headers={"Content-Type": "application/json"},
        method="POST",
    )
    try:
        with urllib.request.urlopen(req, timeout=timeout) as resp:
            data = json.loads(resp.read().decode("utf-8"))
            return str(data.get("response") or "")
    except Exception:
        return None


def classify_with_ollama_structured(
    path: Path,
    config: DropSortConfig,
    existing_folders: Optional[List[str]] = None,
    domains: Optional[List[str]] = None,
    context_override: Optional[Tuple[str, str]] = None,
    store=None,
    timeout: float = 15.0,
) -> Tuple[Optional[AISortDecision], str]:
    """Classify a file into a clean nested folder path using local Ollama JSON mode.

    Returns (decision_or_none, extracted_text).
    """
    kind, excerpt = (
        context_override
        if context_override is not None
        else extract_file_ai_context(path, use_ocr=config.use_ocr_fallback)
    )
    if not excerpt and not path.name:
        return None, ""

    file_hash = _compute_sha256_fast(path) if store is not None else ""
    cache_mode = f"nested:d{max(2, min(4, int(config.ai_max_depth)))}"
    if store is not None and file_hash:
        cached_raw = store.get_cached_ai_decision(file_hash, config.ollama_model, cache_mode)
        if cached_raw:
            try:
                cached = json.loads(cached_raw)
                return (
                    AISortDecision(
                        category=str(cached["category"]),
                        relative_folder=str(cached["relative_folder"]),
                        subcategory=cached.get("subcategory"),
                        suggested_name=cached.get("suggested_name"),
                        confidence=float(cached.get("confidence", 0.82)),
                        reason=str(cached.get("reason", "AI nested route (cached)")),
                        tags=list(cached.get("tags") or []),
                    ),
                    excerpt,
                )
            except Exception:
                pass

    roots = _allowed_roots(config)
    folders_hint = ", ".join((existing_folders or [])[:30]) or "(none yet)"
    domain_hint = ", ".join(domains or []) or "(none)"
    max_depth = max(2, min(4, int(config.ai_max_depth)))
    default_root = config.pdfs_folder if path.suffix.lower() == ".pdf" else "Documents"

    prompt = (
        "You organize downloaded files into clean, nested folders.\n"
        f"Allowed top-level categories: {', '.join(roots)}\n"
        f"Existing subfolders (prefer reusing one if it fits): {folders_hint}\n"
        f"Max folder depth: {max_depth} levels (e.g. PDFs/Finance/Invoices or Documents/Work/Proposals).\n"
        "Return ONLY valid JSON with keys:\n"
        '  "category": top-level category from the allowed list,\n'
        '  "nested_path": clean relative folder path starting with category (2 to '
        f"{max_depth} levels, Title Case, no filenames),\n"
        '  "suggested_filename": cleaner filename preserving extension (or empty string if name is already clear),\n'
        '  "confidence": number between 0.0 and 1.0,\n'
        '  "reason": short 1-sentence explanation,\n'
        '  "tags": list of 1-3 short lowercase tags.\n\n'
        f"Filename: {path.name}\n"
        f"Kind: {kind}\n"
        f"Origin domain: {domain_hint}\n"
        f"Content excerpt:\n{excerpt[:1800]}"
    )

    raw_resp = None
    allowed, _reason = config.is_ai_endpoint_allowed(config.ollama_url)
    if allowed:
        raw_resp = _post_ollama_generate(config.ollama_url, config.ollama_model, prompt, timeout=timeout)
    if not raw_resp:
        return None, excerpt

    parsed = _parse_json_object(raw_resp)
    if not parsed:
        return None, excerpt

    raw_cat = str(parsed.get("category") or "").strip()
    raw_nested = str(parsed.get("nested_path") or parsed.get("relative_folder") or raw_cat).strip()
    matched_root = next((r for r in roots if r.lower() == raw_cat.lower()), default_root)
    rel_path = sanitize_nested_folder(
        raw_nested,
        allowed_roots=roots,
        max_depth=max_depth,
        default_root=matched_root,
    )
    if rel_path is None:
        return None, excerpt

    try:
        conf = max(0.0, min(1.0, float(parsed.get("confidence", 0.8))))
    except (TypeError, ValueError):
        conf = 0.8

    parts = list(rel_path.parts)
    category = parts[0]
    subcategory = "/".join(parts[1:]) if len(parts) > 1 else None
    suggested = None
    if config.ai_smart_rename or config.smart_pdf_rename:
        suggested = sanitize_suggested_filename(str(parsed.get("suggested_filename") or ""), path)

    reason = str(parsed.get("reason") or "AI semantic nested route").strip()[:120]
    tags = [str(t).strip().lower() for t in (parsed.get("tags") or []) if str(t).strip()][:4]

    decision = AISortDecision(
        category=category,
        relative_folder=rel_path.as_posix(),
        subcategory=subcategory,
        suggested_name=suggested,
        confidence=conf,
        reason=reason,
        tags=tags,
    )
    if store is not None and file_hash:
        store.save_cached_ai_decision(
            file_hash,
            config.ollama_model,
            cache_mode,
            json.dumps(asdict(decision)),
        )
    return decision, excerpt


def propose_folder_taxonomy_with_ollama(
    summaries: List[Dict[str, str]],
    config: DropSortConfig,
    existing_folders: Optional[List[str]] = None,
    timeout: float = 20.0,
) -> List[str]:
    """Pass 1 clustering: propose a clean, balanced nested folder taxonomy for a messy folder."""
    if not summaries:
        return list(existing_folders or [])
    roots = _allowed_roots(config)
    max_depth = max(2, min(4, int(config.ai_max_depth)))
    compact_items = [
        {
            "name": s.get("name", ""),
            "kind": s.get("kind", ""),
            "domain": s.get("domain", ""),
            "excerpt": (s.get("excerpt") or "")[:240],
        }
        for s in summaries[:45]
    ]
    prompt = (
        "Design a clean, balanced nested folder taxonomy for these files.\n"
        f"Allowed top-level categories: {', '.join(roots)}\n"
        f"Existing folders: {', '.join((existing_folders or [])[:25]) or '(none)'}\n"
        f"Max depth: {max_depth} levels.\n"
        "Avoid 1-file folders; create 4-14 reusable nested folders.\n"
        'Return ONLY valid JSON: {"folders": ["Category/Subfolder", ...]}\n\n'
        f"Files:\n{json.dumps(compact_items, ensure_ascii=False)}"
    )
    allowed, _reason = config.is_ai_endpoint_allowed(config.ollama_url)
    raw = _post_ollama_generate(config.ollama_url, config.ollama_model, prompt, timeout=timeout) if allowed else None
    if not raw:
        return list(existing_folders or [])
    parsed = _parse_json_object(raw)
    if not parsed or not isinstance(parsed.get("folders"), list):
        return list(existing_folders or [])

    clean_folders: List[str] = list(existing_folders or [])
    seen = {f.lower() for f in clean_folders}
    for entry in parsed["folders"][:20]:
        rel = sanitize_nested_folder(str(entry), allowed_roots=roots, max_depth=max_depth, default_root="")
        if rel is not None:
            as_str = rel.as_posix()
            if as_str.lower() not in seen:
                seen.add(as_str.lower())
                clean_folders.append(as_str)
    return clean_folders
