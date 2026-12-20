"""Local Ollama structured classification, nested folder routing, and batch taxonomy clustering."""

from __future__ import annotations

import base64
import hashlib
import io
import json
import re
import time
import urllib.request
import xml.etree.ElementTree as ET
import zipfile
from dataclasses import asdict, dataclass, field
from pathlib import Path
from typing import Callable, Dict, List, Optional, Tuple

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


def _format_learning_examples(
    examples: Optional[List[Dict[str, str]]],
    limit: int = 10,
) -> Tuple[str, str]:
    """Format recent user-corrected moves into a prompt section and short cache digest."""
    if not examples:
        return "", ""
    lines: List[str] = []
    for ex in examples[: max(1, int(limit))]:
        fname = str(ex.get("filename") or "").strip()[:72]
        dest = str(ex.get("dest_folder") or "").strip()[:72]
        if fname and dest:
            lines.append(f"- '{fname}' -> '{dest}'")
    if not lines:
        return "", ""
    block = (
        "Recent user folder corrections (follow these exact folder conventions for similar files):\n"
        + "\n".join(lines)
        + "\n"
    )
    digest = hashlib.sha256("\n".join(lines).encode("utf-8")).hexdigest()[:8]
    return block, digest


def _rename_instruction(config: DropSortConfig) -> str:
    tpl = str(getattr(config, "ai_rename_template", "") or "").strip()
    if not (config.ai_smart_rename or config.smart_pdf_rename):
        return '  "suggested_filename": cleaner filename preserving extension (or empty string if name is already clear),\n'
    if tpl:
        return (
            f'  "suggested_filename": standardized filename matching template "{tpl}" preserving extension '
            "(use Title Case words separated by underscores, or empty string if unknown),\n"
        )
    return '  "suggested_filename": descriptive clean filename preserving extension (or empty string if name is already clear),\n'


def _compute_cache_mode(config: DropSortConfig, examples_digest: str) -> str:
    depth_val = max(2, min(4, int(config.ai_max_depth)))
    mode = f"nested:d{depth_val}:l{examples_digest}" if examples_digest else f"nested:d{depth_val}"
    tpl = str(getattr(config, "ai_rename_template", "") or "").strip()
    if tpl:
        t_dig = hashlib.sha256(tpl.encode("utf-8")).hexdigest()[:6]
        mode = f"{mode}:r{t_dig}"
    return mode


def _decision_from_cached_json(raw_json: str) -> Optional[AISortDecision]:
    try:
        cached = json.loads(raw_json)
        return AISortDecision(
            category=str(cached["category"]),
            relative_folder=str(cached["relative_folder"]),
            subcategory=cached.get("subcategory"),
            suggested_name=cached.get("suggested_name"),
            confidence=float(cached.get("confidence", 0.82)),
            reason=str(cached.get("reason", "AI nested route (cached)")),
            tags=list(cached.get("tags") or []),
        )
    except Exception:
        return None


def _build_decision_from_parsed(
    parsed: Dict[str, object],
    path: Path,
    kind: str,
    config: DropSortConfig,
    roots: List[str],
    max_depth: int,
) -> Optional[AISortDecision]:
    default_root = config.pdfs_folder if path.suffix.lower() == ".pdf" else ("Images" if kind == "image" else "Documents")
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
        return None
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
    return AISortDecision(
        category=category,
        relative_folder=rel_path.as_posix(),
        subcategory=subcategory,
        suggested_name=suggested,
        confidence=conf,
        reason=reason,
        tags=tags,
    )


def _post_ollama_generate(
    ollama_url: str,
    model: str,
    prompt: str,
    timeout: float = 15.0,
    images: Optional[List[str]] = None,
) -> Optional[str]:
    endpoint = ollama_url.rstrip("/") + "/api/generate"
    body: Dict[str, object] = {
        "model": model,
        "prompt": prompt,
        "format": "json",
        "stream": False,
        "keep_alive": "10m",
        "options": {"temperature": 0.0},
    }
    if images:
        body["images"] = list(images)
    payload = json.dumps(body).encode("utf-8")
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


_VISION_MODEL_HINTS = (
    "vision",
    "llava",
    "bakllava",
    "minicpm-v",
    "moondream",
    "qwen2.5vl",
    "qwen2-vl",
    "qwen3-vl",
    "qwen3.5",
    "qwen3.8",
    "gemma3",
    "gemma4",
    "pixtral",
    "mistral-small3.1",
    "cogvlm",
)
_VISION_FAMILIES = {"clip", "mllama", "qwen2vl", "qwen25vl", "qwen3vl", "qwen35", "gemma3", "gemma4", "pixtral", "vision"}
_VISION_TAGS_CACHE: Dict[str, Tuple[float, Optional[str]]] = {}


def is_vision_model_name(name: str) -> bool:
    """Return True if an Ollama model identifier is known to support image inputs."""
    low = (name or "").strip().lower()
    if not low:
        return False
    return any(hint in low for hint in _VISION_MODEL_HINTS)


def resolve_vision_model(config: DropSortConfig, timeout: float = 1.5) -> Optional[str]:
    """Return configured or locally installed Ollama vision model name, else None."""
    if not bool(getattr(config, "ai_vision_enabled", True)):
        return None
    explicit = str(getattr(config, "ai_vision_model", "") or "").strip()
    if explicit:
        return explicit
    primary = str(getattr(config, "ollama_model", "") or "").strip()
    if is_vision_model_name(primary):
        return primary

    allowed, _reason = config.is_ai_endpoint_allowed(config.ollama_url)
    if not allowed:
        return None
    base_url = config.ollama_url.rstrip("/")
    now = time.monotonic()
    cached = _VISION_TAGS_CACHE.get(base_url)
    if cached and (now - cached[0]) < 45.0:
        return cached[1]

    found: Optional[str] = None
    try:
        req = urllib.request.Request(base_url + "/api/tags", method="GET")
        with urllib.request.urlopen(req, timeout=timeout) as resp:
            data = json.loads(resp.read().decode("utf-8"))
        for entry in data.get("models", []):
            m_name = str(entry.get("name") or "").strip()
            if not m_name:
                continue
            details = entry.get("details") if isinstance(entry.get("details"), dict) else {}
            families = {
                str(f).strip().lower()
                for f in ([details.get("family")] + list(details.get("families") or []))
                if f
            }
            if is_vision_model_name(m_name) or bool(families & _VISION_FAMILIES):
                found = m_name
                break
    except Exception:
        found = None

    _VISION_TAGS_CACHE[base_url] = (now, found)
    return found


def encode_image_thumbnail_b64(
    path: Path,
    max_dim: int = 768,
    max_file_bytes: int = 30 * 1024 * 1024,
) -> str:
    """Resize image safely into a compact RGB JPEG base64 payload for local Ollama vision."""
    try:
        if not path.exists() or not path.is_file() or path.stat().st_size > max_file_bytes:
            return ""
        from PIL import Image, ImageOps

        with Image.open(path) as img:
            img = ImageOps.exif_transpose(img)
            if img.mode not in ("RGB", "L"):
                img = img.convert("RGB")
            elif img.mode == "L":
                img = img.convert("RGB")
            img.thumbnail((max_dim, max_dim), Image.Resampling.LANCZOS)
            buf = io.BytesIO()
            img.save(buf, format="JPEG", quality=80, optimize=True)
            return base64.b64encode(buf.getvalue()).decode("ascii")
    except Exception:
        return ""


def classify_with_ollama_structured(
    path: Path,
    config: DropSortConfig,
    existing_folders: Optional[List[str]] = None,
    domains: Optional[List[str]] = None,
    context_override: Optional[Tuple[str, str]] = None,
    store=None,
    timeout: float = 15.0,
    learning_examples: Optional[List[Dict[str, str]]] = None,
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

    use_model = config.ollama_model
    image_payload: Optional[List[str]] = None
    if kind == "image" and bool(getattr(config, "ai_vision_enabled", True)):
        v_model = resolve_vision_model(config)
        if v_model:
            b64 = encode_image_thumbnail_b64(path)
            if b64:
                use_model = v_model
                image_payload = [b64]

    if learning_examples is None and store is not None and hasattr(store, "get_ai_learning_examples"):
        learning_examples = store.get_ai_learning_examples(limit=10)
    examples_block, examples_digest = _format_learning_examples(learning_examples)

    file_hash = _compute_sha256_fast(path) if store is not None else ""
    cache_mode = _compute_cache_mode(config, examples_digest)
    if store is not None and file_hash:
        cached_raw = store.get_cached_ai_decision(file_hash, use_model, cache_mode)
        if cached_raw:
            cached_dec = _decision_from_cached_json(cached_raw)
            if cached_dec is not None:
                return cached_dec, excerpt

    roots = _allowed_roots(config)
    learned_folders = [
        str(ex.get("dest_folder") or "").strip()
        for ex in (learning_examples or [])
        if str(ex.get("dest_folder") or "").strip()
    ]
    merged_folders = list(dict.fromkeys([*learned_folders, *(existing_folders or [])]))
    folders_hint = ", ".join(merged_folders[:30]) or "(none yet)"
    domain_hint = ", ".join(domains or []) or "(none)"
    max_depth = max(2, min(4, int(config.ai_max_depth)))
    vision_note = (
        "Visual context: Inspect the attached image directly (receipt, UI screenshot, diagram, photo, etc.) alongside OCR/filename clues.\n"
        if image_payload
        else ""
    )

    prompt = (
        "You organize downloaded files into clean, nested folders.\n"
        f"Allowed top-level categories: {', '.join(roots)}\n"
        f"Existing subfolders (prefer reusing one if it fits): {folders_hint}\n"
        f"Max folder depth: {max_depth} levels (e.g. PDFs/Finance/Invoices or Documents/Work/Proposals).\n"
        f"{vision_note}"
        f"{examples_block}"
        "Return ONLY valid JSON with keys:\n"
        '  "category": top-level category from the allowed list,\n'
        '  "nested_path": clean relative folder path starting with category (2 to '
        f"{max_depth} levels, Title Case, no filenames),\n"
        f"{_rename_instruction(config)}"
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
        if image_payload:
            raw_resp = _post_ollama_generate(
                config.ollama_url,
                use_model,
                prompt,
                timeout=timeout,
                images=image_payload,
            )
        else:
            raw_resp = _post_ollama_generate(config.ollama_url, use_model, prompt, timeout=timeout)
    if not raw_resp:
        return None, excerpt

    parsed = _parse_json_object(raw_resp)
    if not parsed:
        return None, excerpt

    decision = _build_decision_from_parsed(parsed, path, kind, config, roots, max_depth)
    if decision is None:
        return None, excerpt
    if store is not None and file_hash:
        store.save_cached_ai_decision(
            file_hash,
            use_model,
            cache_mode,
            json.dumps(asdict(decision)),
        )
    return decision, excerpt


def classify_batch_with_ollama_structured(
    items: List[Tuple[Path, str, str, List[str]]],
    config: DropSortConfig,
    existing_folders: Optional[List[str]] = None,
    store=None,
    learning_examples: Optional[List[Dict[str, str]]] = None,
    chunk_size: int = 8,
    timeout: float = 22.0,
    progress_cb: Optional[Callable[[int, int, str], None]] = None,
) -> Dict[Path, Optional[AISortDecision]]:
    """Classify a batch of files in chunked JSON Ollama prompts, honoring cache and vision routing."""
    results: Dict[Path, Optional[AISortDecision]] = {}
    if not items:
        return results

    if learning_examples is None and store is not None and hasattr(store, "get_ai_learning_examples"):
        learning_examples = store.get_ai_learning_examples(limit=10)
    examples_block, examples_digest = _format_learning_examples(learning_examples)
    cache_mode = _compute_cache_mode(config, examples_digest)
    roots = _allowed_roots(config)
    learned_folders = [
        str(ex.get("dest_folder") or "").strip()
        for ex in (learning_examples or [])
        if str(ex.get("dest_folder") or "").strip()
    ]
    merged_folders = list(dict.fromkeys([*learned_folders, *(existing_folders or [])]))
    folders_hint = ", ".join(merged_folders[:30]) or "(none yet)"
    max_depth = max(2, min(4, int(config.ai_max_depth)))

    text_pending: List[Tuple[Path, str, str, List[str], str]] = []
    vision_pending: List[Tuple[Path, str, str, List[str]]] = []

    for fpath, kind, excerpt, domains in items:
        has_vis = kind == "image" and bool(resolve_vision_model(config))
        fhash = _compute_sha256_fast(fpath) if store is not None else ""
        check_model = resolve_vision_model(config) if has_vis else config.ollama_model
        if store is not None and fhash and check_model:
            cached_raw = store.get_cached_ai_decision(fhash, check_model, cache_mode)
            if cached_raw:
                cached_dec = _decision_from_cached_json(cached_raw)
                if cached_dec is not None:
                    results[fpath] = cached_dec
                    continue
        if has_vis:
            vision_pending.append((fpath, kind, excerpt, domains))
        else:
            text_pending.append((fpath, kind, excerpt, domains, fhash))

    allowed, _reason = config.is_ai_endpoint_allowed(config.ollama_url)
    step_done = len(results)
    total = len(items)
    cap = max(1, min(12, int(chunk_size)))

    if allowed and text_pending:
        for start in range(0, len(text_pending), cap):
            chunk = text_pending[start : start + cap]
            if progress_cb:
                progress_cb(min(total, step_done + 1), total, f"AI batch ({len(chunk)} files)…")
            payload_items = [
                {
                    "index": idx,
                    "filename": fp.name,
                    "kind": knd,
                    "domain": ", ".join(doms) if doms else "",
                    "excerpt": (exc or "")[:360],
                }
                for idx, (fp, knd, exc, doms, _fh) in enumerate(chunk)
            ]
            prompt = (
                "You organize downloaded files into clean, nested folders.\n"
                f"Allowed top-level categories: {', '.join(roots)}\n"
                f"Existing subfolders (prefer reusing one if it fits): {folders_hint}\n"
                f"Max folder depth: {max_depth} levels.\n"
                f"{examples_block}"
                'Return ONLY valid JSON: {"items": [{"index": 0, "category": ..., "nested_path": ..., '
                '"suggested_filename": ..., "confidence": 0.9, "reason": ..., "tags": ["..."]}]}\n'
                "Rules for each item:\n"
                f"{_rename_instruction(config)}"
                '  Include the matching "index" integer for every input item.\n\n'
                f"Items:\n{json.dumps(payload_items, ensure_ascii=False)}"
            )
            raw = _post_ollama_generate(config.ollama_url, config.ollama_model, prompt, timeout=timeout)
            parsed = _parse_json_object(raw) if raw else None
            entries = parsed.get("items") if isinstance(parsed, dict) and isinstance(parsed.get("items"), list) else []
            by_idx: Dict[int, Dict[str, object]] = {}
            for entry in entries:
                if isinstance(entry, dict) and "index" in entry:
                    try:
                        by_idx[int(entry["index"])] = entry
                    except (TypeError, ValueError):
                        pass

            for idx, (fp, knd, exc, doms, fh) in enumerate(chunk):
                raw_item = by_idx.get(idx)
                dec = (
                    _build_decision_from_parsed(raw_item, fp, knd, config, roots, max_depth)
                    if raw_item is not None
                    else None
                )
                if dec is None:
                    # Fallback single call if batch omitted an item
                    dec, _ = classify_with_ollama_structured(
                        path=fp,
                        config=config,
                        existing_folders=existing_folders,
                        domains=doms,
                        context_override=(knd, exc),
                        store=store,
                        learning_examples=learning_examples,
                    )
                elif store is not None and fh:
                    store.save_cached_ai_decision(
                        fh,
                        config.ollama_model,
                        cache_mode,
                        json.dumps(asdict(dec)),
                    )
                results[fp] = dec
            step_done += len(chunk)

    for fp, knd, exc, doms in vision_pending:
        step_done += 1
        if progress_cb:
            progress_cb(min(total, step_done), total, f"Planning {fp.name}")
        dec, _ = classify_with_ollama_structured(
            path=fp,
            config=config,
            existing_folders=existing_folders,
            domains=doms,
            context_override=(knd, exc),
            store=store,
            learning_examples=learning_examples,
        )
        results[fp] = dec

    return results


def propose_folder_taxonomy_with_ollama(
    summaries: List[Dict[str, str]],
    config: DropSortConfig,
    existing_folders: Optional[List[str]] = None,
    timeout: float = 20.0,
    learning_examples: Optional[List[Dict[str, str]]] = None,
) -> List[str]:
    """Pass 1 clustering: propose a clean, balanced nested folder taxonomy for a messy folder."""
    if not summaries:
        return list(existing_folders or [])
    roots = _allowed_roots(config)
    max_depth = max(2, min(4, int(config.ai_max_depth)))
    examples_block, _ = _format_learning_examples(learning_examples)
    learned_folders = [
        str(ex.get("dest_folder") or "").strip()
        for ex in (learning_examples or [])
        if str(ex.get("dest_folder") or "").strip()
    ]
    merged_existing = list(dict.fromkeys([*learned_folders, *(existing_folders or [])]))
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
        f"Existing folders: {', '.join(merged_existing[:25]) or '(none)'}\n"
        f"Max depth: {max_depth} levels.\n"
        f"{examples_block}"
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


_ALLOWED_RULE_FIELDS = (
    "extension",
    "filename",
    "source_folder",
    "source_domain",
    "size_kb",
    "modified_days",
    "content",
    "metadata_present",
)
_ALLOWED_RULE_OPS = (
    "is",
    "is_not",
    "contains",
    "starts_with",
    "ends_with",
    "wildcard",
    "regex",
    "gt",
    "lt",
    "exists",
    "missing",
)
_ALLOWED_RULE_ACTIONS = ("move", "rename", "move_and_rename", "review", "ignore")


def _sanitize_ai_condition_group(raw: Dict[str, object]) -> Dict[str, object]:
    match_val = str(raw.get("match") or "ALL").strip().upper()
    if match_val not in ("ALL", "ANY"):
        match_val = "ALL"
    conds_out: List[Dict[str, object]] = []
    for item in raw.get("conditions") or []:
        if not isinstance(item, dict):
            continue
        fld = str(item.get("field") or "").strip().lower()
        op = str(item.get("operator") or "").strip().lower()
        val = str(item.get("value") or "").strip()
        if fld not in _ALLOWED_RULE_FIELDS or op not in _ALLOWED_RULE_OPS:
            continue
        if fld == "extension" and val and not val.startswith(".") and op in ("is", "is_not"):
            val = f".{val.lower()}"
        if not val and op not in ("exists", "missing"):
            continue
        conds_out.append(
            {
                "field": fld,
                "operator": op,
                "value": val[:120],
                "negate": bool(item.get("negate", False)),
            }
        )
    sub_groups_out: List[Dict[str, object]] = []
    for grp in (raw.get("groups") or [])[:4]:
        if isinstance(grp, dict):
            cleaned_sub = _sanitize_ai_condition_group(grp)
            if cleaned_sub["conditions"] or cleaned_sub["groups"]:
                sub_groups_out.append(cleaned_sub)
    return {
        "match": match_val,
        "negate": bool(raw.get("negate", False)),
        "conditions": conds_out,
        "groups": sub_groups_out,
    }


def _sanitize_rule_payload(
    parsed: Dict[str, object],
    instruction: str,
    config: DropSortConfig,
) -> Optional[Dict[str, object]]:
    """Validate and normalize an Ollama-generated AutomationRule JSON dictionary."""
    raw_cg = parsed.get("condition_group")
    if not isinstance(raw_cg, dict):
        return None
    cg = _sanitize_ai_condition_group(raw_cg)
    if not cg["conditions"] and not cg["groups"]:
        return None

    action_type = str(parsed.get("action_type") or "move").strip().lower()
    if action_type not in _ALLOWED_RULE_ACTIONS:
        action_type = "move"

    raw_dest = str(parsed.get("dest_template") or "Documents").replace("\\", "/").strip().strip("/")
    raw_dest = re.sub(r"\.\.+", "", raw_dest)
    segs = [re.sub(r'[<>:"|?*\x00-\x1f]', "", s).strip(" .") for s in raw_dest.split("/")]
    max_depth = max(3, int(config.ai_max_depth) + 1)
    segs = [s for s in segs if s][:max_depth]
    dest_template = "/".join(segs) or "Documents"
    category = segs[0].replace("{", "").replace("}", "") or "Documents"
    subcategory = "/".join(segs[1:]) if len(segs) > 1 else ""

    name = str(parsed.get("name") or instruction[:48]).strip()[:64] or "AI Drafted Rule"
    try:
        priority = max(1, min(100, int(parsed.get("priority", 15))))
    except (TypeError, ValueError):
        priority = 15

    rename_tpl = str(parsed.get("rename_template") or "").strip()[:80]
    tags = [str(t).strip().lower() for t in (parsed.get("tags") or []) if str(t).strip()][:5]

    return {
        "name": name,
        "priority": priority,
        "enabled": True,
        "scope_folders": [],
        "condition_group": cg,
        "action_type": action_type,
        "dest_template": dest_template,
        "rename_template": rename_tpl,
        "category": category,
        "subcategory": subcategory,
        "policy": "review" if action_type == "review" else "folder_mode",
        "tags": tags,
        "source_template": "ai-english",
    }


def generate_automation_rule_from_prompt(
    instruction: str,
    config: DropSortConfig,
    existing_folders: Optional[List[str]] = None,
    timeout: float = 15.0,
) -> Tuple[Optional[Dict[str, object]], str]:
    """Translate a plain-English user instruction into a validated DropSort rule dict via local Ollama."""
    clean_text = " ".join((instruction or "").split()).strip()
    if len(clean_text) < 4:
        return None, "Describe what files to match and where to move or handle them."

    allowed, reason = config.is_ai_endpoint_allowed(config.ollama_url)
    if not allowed:
        return None, reason

    roots = _allowed_roots(config)
    folders_hint = ", ".join((existing_folders or [])[:25]) or "(none yet)"
    prompt = (
        "Convert the user's plain-English file sorting instruction into ONE structured JSON rule.\n"
        f"Available categories: {', '.join(roots)}\n"
        f"Existing subfolders: {folders_hint}\n"
        f"Allowed condition fields: {', '.join(_ALLOWED_RULE_FIELDS)}\n"
        f"Allowed condition operators: {', '.join(_ALLOWED_RULE_OPS)}\n"
        f"Allowed action_type values: {', '.join(_ALLOWED_RULE_ACTIONS)}\n"
        "Allowed path variables in dest_template/rename_template: "
        "{category}, {subcategory}, {extension}, {original_name}, {year}, {month}, {month_name}, {day}, {source_folder}\n"
        "Return ONLY valid JSON with keys:\n"
        '  "name": concise title,\n'
        '  "priority": integer 1-100 (smaller runs first, e.g. 15),\n'
        '  "action_type": "move" | "rename" | "move_and_rename" | "review" | "ignore",\n'
        '  "dest_template": relative path e.g. "PDFs/Finance/Invoices",\n'
        '  "rename_template": optional filename template or "",\n'
        '  "condition_group": {"match": "ALL"|"ANY", "conditions": [{"field": ..., "operator": ..., "value": ...}], "groups": []},\n'
        '  "tags": ["tag1", "tag2"]\n\n'
        'Example instruction: "Move Stripe or Razorpay PDFs over 50 KB into Finance/Invoices"\n'
        'Example JSON: {"name": "Payment Processor PDFs", "priority": 15, "action_type": "move", '
        '"dest_template": "PDFs/Finance/Invoices", "rename_template": "", '
        '"condition_group": {"match": "ALL", "conditions": [{"field": "extension", "operator": "is", "value": ".pdf"}, '
        '{"field": "size_kb", "operator": "gt", "value": "50"}], '
        '"groups": [{"match": "ANY", "conditions": [{"field": "source_domain", "operator": "contains", "value": "stripe"}, '
        '{"field": "source_domain", "operator": "contains", "value": "razorpay"}], "groups": []}]}, '
        '"tags": ["finance", "invoices"]}\n\n'
        f"User instruction: {clean_text}"
    )

    raw = _post_ollama_generate(config.ollama_url, config.ollama_model, prompt, timeout=timeout)
    if not raw:
        return None, f"Could not reach Ollama ({config.ollama_model}) at {config.ollama_url}."
    parsed = _parse_json_object(raw)
    if not parsed:
        return None, "Local AI did not return valid rule JSON. Try wording the condition and folder more explicitly."
    rule_dict = _sanitize_rule_payload(parsed, clean_text, config)
    if rule_dict is None:
        return None, "Could not infer at least one valid file condition from that description."
    return rule_dict, ""
