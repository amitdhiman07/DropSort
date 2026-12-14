"""Cross-platform file classification logic for DropSort."""

from __future__ import annotations

from dataclasses import dataclass
from fnmatch import fnmatch
from pathlib import Path
import re
from typing import Dict, List, Optional, Tuple

from PIL import Image

from dropsort.ai_sorter import classify_with_ollama_structured, extract_file_ai_context
from dropsort.config import DropSortConfig
from dropsort.pdf_analyzer import (
    classify_pdf,
    extract_image_text_with_ocr,
    suggest_clean_pdf_filename,
    score_pdf_rules,
)
from dropsort.platform_utils import get_download_origin_domains, is_macos_screen_capture

SCREENSHOT_SOFTWARE_HINTS = (
    "screencapture",
    "apple",
    "flameshot",
    "spectacle",
    "gnome-screenshot",
    "gnome screenshot",
    "snipping tool",
    "sharex",
    "greenshot",
    "lightshot",
    "cleanshot",
    "xfce4-screenshooter",
    "ksnapshot",
)

SYSTEM_NOISE_NAMES = {
    ".ds_store",
    ".localized",
    "thumbs.db",
    "desktop.ini",
}


@dataclass
class ClassificationResult:
    """Routing decision for a downloaded file."""

    category: str
    subcategory: Optional[str]
    relative_folder: Path
    method: str
    confidence: float
    reason: str
    suggested_name: Optional[str] = None
    content_text: str = ""


def _is_ignorable_name(path: Path, config: DropSortConfig) -> bool:
    name_low = path.name.lower()
    if name_low in SYSTEM_NOISE_NAMES or name_low.startswith("."):
        return True
    if name_low.endswith(".savedsearch") or name_low.endswith(".search-ms"):
        return True
    for pat in config.ignore_filenames:
        clean_pat = pat.strip().lower()
        if clean_pat and (name_low == clean_pat or fnmatch(name_low, clean_pat)):
            return True
    suffix = path.suffix.lower()
    if suffix in [ext.lower() for ext in config.ignore_extensions]:
        return True
    return False


def is_ignorable_file(path: Path, config: DropSortConfig) -> bool:
    """Return True if path is a directory, hidden/system file, ignored pattern, or partial download."""
    if not path.exists() or path.is_dir():
        return True
    return _is_ignorable_name(path, config)


def _inspect_image_screenshot_metadata(path: Path) -> Optional[str]:
    """Check PNG/EXIF metadata tags for screenshot capture tool signatures."""
    try:
        with Image.open(path) as img:
            info = img.info or {}
            for key, value in info.items():
                key_low = str(key).lower()
                val_low = str(value).lower()
                if key_low in ("software", "source", "comment", "description", "author"):
                    for hint in SCREENSHOT_SOFTWARE_HINTS:
                        if hint in val_low:
                            return f"image metadata ({key}: {value})"
                if "apple" in val_low and ("screenshot" in val_low or "screencapture" in val_low):
                    return "Apple screenshot metadata"

            exif = img.getexif()
            if exif:
                software = str(exif.get(305, "")).lower()  # 305 = Software tag
                for hint in SCREENSHOT_SOFTWARE_HINTS:
                    if hint in software:
                        return f"EXIF Software ({software})"
    except Exception:
        return None
    return None


def detect_screenshot(path: Path, config: DropSortConfig) -> Tuple[bool, str]:
    """Detect whether an image file is a screenshot across macOS, Windows, and Linux."""
    # 1. Fast in-memory filename pattern match across macOS / Windows / Linux capture tools
    stem_low = path.stem.lower()
    for pattern in config.screenshot_patterns:
        pat = pattern.lower().strip()
        if pat and pat in stem_low:
            return True, f"filename matches '{pattern}'"

    # 2. Embedded PNG/EXIF metadata tags (in-process via Pillow)
    meta_reason = _inspect_image_screenshot_metadata(path)
    if meta_reason:
        return True, meta_reason

    # 3. macOS Spotlight metadata fallback (only invoked if fast checks didn't match)
    macos_flag = is_macos_screen_capture(path)
    if macos_flag is True:
        return True, "macOS Spotlight screen-capture tag"

    return False, ""


def _compound_suffix(path: Path) -> str:
    """Return compound archive suffix like '.tar.gz' when applicable, else standard suffix."""
    suffixes = [s.lower() for s in path.suffixes]
    if len(suffixes) >= 2 and suffixes[-2] == ".tar":
        return "".join(suffixes[-2:])
    return path.suffix.lower()


_STOP_TOKENS = {
    "file",
    "doc",
    "document",
    "scan",
    "image",
    "img",
    "photo",
    "screenshot",
    "screen",
    "shot",
    "download",
    "downloads",
    "copy",
    "final",
    "draft",
    "new",
    "untitled",
    "temp",
    "test",
    "page",
}


def suggest_keyword_from_filename(filename: str) -> Optional[str]:
    """Extract a clean 4+ char keyword from a filename for rule learning."""
    stem = Path(filename).stem.lower()
    tokens = re.findall(r"[a-z]{4,}", stem)
    for token in tokens:
        if token not in _STOP_TOKENS:
            return token
    return None


def _extract_plain_text_snippet(path: Path, max_bytes: int = 262144, max_chars: int = 4000) -> str:
    """Safely extract normalized text from small plain-text/markup files for content search."""
    text_exts = {".txt", ".md", ".markdown", ".csv", ".tsv", ".json", ".log", ".yaml", ".yml", ".xml"}
    if path.suffix.lower() not in text_exts:
        return ""
    try:
        if path.stat().st_size > max_bytes:
            return ""
        raw = path.read_text(encoding="utf-8", errors="ignore")
        return " ".join(raw.split())[:max_chars]
    except OSError:
        return ""


def match_domain_rule(domains: List[str], domain_rules: Dict[str, str]) -> Optional[Tuple[str, str]]:
    """Match an origin domain or subdomain suffix against configured domain_rules."""
    if not domains or not domain_rules:
        return None
    normalized = {k.strip().lower().lstrip("."): v.strip() for k, v in domain_rules.items() if k.strip() and v.strip()}
    for dom in domains:
        d = dom.lower().strip()
        if d in normalized:
            return d, normalized[d]
        for rule_dom, dest in normalized.items():
            if d.endswith(f".{rule_dom}"):
                return rule_dom, dest
    return None


def _combine_content_signals(base_text: str, domains: List[str]) -> str:
    parts = []
    if base_text.strip():
        parts.append(base_text.strip())
    if domains:
        parts.append("Downloaded from " + ", ".join(domains))
    return " ".join(parts)[:6000]


def _classify_non_pdf(
    path: Path,
    config: DropSortConfig,
    allow_disk_metadata: bool = True,
    domains: Optional[List[str]] = None,
) -> Optional[ClassificationResult]:
    """Classify images, screenshots, custom rules, origin domains, and extension categories."""
    suffix = path.suffix.lower()
    compound = _compound_suffix(path)
    origin_list = domains or []

    image_exts = {ext.lower() for ext in config.category_extensions.get("Images", [])}
    if suffix in image_exts:
        if allow_disk_metadata:
            is_shot, reason = detect_screenshot(path, config)
        else:
            stem_low = path.stem.lower()
            matched_pat = next((p.strip() for p in config.screenshot_patterns if p.strip() and p.lower().strip() in stem_low), "")
            is_shot = bool(matched_pat)
            reason = f"filename matches '{matched_pat}'" if matched_pat else ""
        if is_shot:
            ocr_txt = extract_image_text_with_ocr(path) if (allow_disk_metadata and config.use_ocr_fallback) else ""
            return ClassificationResult(
                category=config.screenshots_folder,
                subcategory=None,
                relative_folder=Path(config.screenshots_folder),
                method="screenshot-detector",
                confidence=0.96,
                reason=f"Detected as Screenshot ({reason})" if reason else "Detected as Screenshot",
                content_text=_combine_content_signals(ocr_txt, origin_list),
            )
        dom_match = match_domain_rule(origin_list, config.domain_rules)
        if dom_match and "/" not in dom_match[1]:
            cat = dom_match[1]
            return ClassificationResult(
                category=cat,
                subcategory=None,
                relative_folder=Path(cat),
                method="origin-domain",
                confidence=0.95,
                reason=f"Downloaded from {dom_match[0]}",
                content_text=_combine_content_signals("", origin_list),
            )
        return ClassificationResult(
            category="Images",
            subcategory=None,
            relative_folder=Path("Images"),
            method="extension",
            confidence=0.95,
            reason=f"Image ({suffix})",
            content_text=_combine_content_signals("", origin_list),
        )

    parent_low = path.parent.name.lower()
    skip_categories = (
        {"Documents", "Code & Data"}
        if (config.safe_desktop_documents_mode and parent_low in ("desktop", "documents"))
        else set()
    )

    stem_low = path.stem.lower()
    for category, keywords in config.custom_keyword_rules.items():
        if category in skip_categories:
            continue
        for kw in keywords:
            clean_kw = kw.strip().lower()
            if clean_kw and clean_kw in stem_low:
                return ClassificationResult(
                    category=category,
                    subcategory=None,
                    relative_folder=Path(category),
                    method="custom-keyword",
                    confidence=0.97,
                    reason=f"Matched custom rule '{clean_kw}'",
                    content_text=_combine_content_signals(
                        _extract_plain_text_snippet(path) if allow_disk_metadata else "",
                        origin_list,
                    ),
                )

    # Origin domain routing for non-PDF downloads when not safe-skipped
    dom_match = match_domain_rule(origin_list, config.domain_rules)
    if dom_match:
        matched_dom, target_spec = dom_match
        parts = [pt.strip() for pt in target_spec.split("/", 1) if pt.strip()]
        cat = parts[0]
        sub = parts[1] if len(parts) > 1 else None
        if cat not in skip_categories:
            rel = Path(cat) / sub if sub else Path(cat)
            return ClassificationResult(
                category=cat,
                subcategory=sub,
                relative_folder=rel,
                method="origin-domain",
                confidence=0.93,
                reason=f"Downloaded from {matched_dom}",
                content_text=_combine_content_signals(
                    _extract_plain_text_snippet(path) if allow_disk_metadata else "",
                    origin_list,
                ),
            )

    friendly_labels = {
        "Music": "Audio track",
        "Videos": "Video",
        "Tools & Installers": "Tool / installer",
        "Documents": "Document",
        "Code & Data": "Code / data",
    }

    for category, extensions in config.category_extensions.items():
        if category == "Images" or category in skip_categories:
            continue
        ext_set = {ext.lower() for ext in extensions}
        if suffix in ext_set or compound in ext_set:
            matched_ext = compound if compound in ext_set else suffix
            prefix = friendly_labels.get(category, category)
            return ClassificationResult(
                category=category,
                subcategory=None,
                relative_folder=Path(category),
                method="extension",
                confidence=0.95,
                reason=f"{prefix} ({matched_ext})",
                content_text=_combine_content_signals(
                    _extract_plain_text_snippet(path) if allow_disk_metadata else "",
                    origin_list,
                ),
            )

    if config.other_folder:
        return ClassificationResult(
            category=config.other_folder,
            subcategory=None,
            relative_folder=Path(config.other_folder),
            method="fallback",
            confidence=0.5,
            reason="Unmatched extension",
            content_text=_combine_content_signals("", origin_list),
        )
    return None


def preview_filename_route(filename: str, config: DropSortConfig) -> Optional[ClassificationResult]:
    """Preview where a hypothetical filename would route using current rules without touching disk."""
    clean = (filename or "").strip()
    if not clean:
        return None
    pseudo_path = Path(clean)
    if _is_ignorable_name(pseudo_path, config):
        return None
    if pseudo_path.suffix.lower() == ".pdf":
        best_cat, _, confidence, signals = score_pdf_rules(pseudo_path.name, "", config.pdf_rules)
        subcat = best_cat or config.pdf_fallback_folder
        sig_note = ", ".join(s.replace("name:", "") for s in signals[:3]) if signals else "filename fallback"
        return ClassificationResult(
            category=config.pdfs_folder,
            subcategory=subcat,
            relative_folder=Path(config.pdfs_folder) / subcat,
            method="rules" if best_cat else "fallback",
            confidence=confidence if best_cat else 0.35,
            reason=f"Matched PDF filename signal: {sig_note}" if best_cat else "General PDF subfolder (content inspected on sort)",
        )
    return _classify_non_pdf(pseudo_path, config, allow_disk_metadata=False)


def _try_ai_nested_classification(
    path: Path,
    config: DropSortConfig,
    existing_folders: Optional[List[str]] = None,
    domains: Optional[List[str]] = None,
    context_override: Optional[Tuple[str, str]] = None,
    skip_categories: Optional[set] = None,
    store=None,
) -> Optional[ClassificationResult]:
    """Attempt structured local AI nested classification when ai_smart_nesting is enabled."""
    if not config.ai_smart_nesting:
        return None
    decision, excerpt = classify_with_ollama_structured(
        path=path,
        config=config,
        existing_folders=existing_folders,
        domains=domains,
        context_override=context_override,
        store=store,
    )
    if decision is None:
        return None
    if decision.confidence < float(config.ai_confidence_threshold):
        return None
    if skip_categories and decision.category in skip_categories:
        return None
    return ClassificationResult(
        category=decision.category,
        subcategory=decision.subcategory,
        relative_folder=Path(decision.relative_folder),
        method="ollama-nested",
        confidence=decision.confidence,
        reason=decision.reason,
        suggested_name=decision.suggested_name,
        content_text=_combine_content_signals(excerpt, domains or []),
    )


def classify_file(
    path: Path,
    config: DropSortConfig,
    existing_folders: Optional[List[str]] = None,
    store=None,
) -> Optional[ClassificationResult]:
    """Determine destination category and folder for a downloaded file."""
    if is_ignorable_file(path, config):
        return None

    domains = get_download_origin_domains(path)

    # 1. PDFs -> content-based subfolder under PDFs/ (or AI nested path when enabled)
    if path.suffix.lower() == ".pdf":
        if config.ai_smart_nesting:
            kind, excerpt = extract_file_ai_context(path, use_ocr=config.use_ocr_fallback)
            if kind == "pdf":
                ai_res = _try_ai_nested_classification(
                    path,
                    config,
                    existing_folders=existing_folders,
                    domains=domains,
                    context_override=(kind, excerpt),
                    store=store,
                )
                if ai_res is not None:
                    if not ai_res.suggested_name and config.smart_pdf_rename:
                        ai_res.suggested_name = suggest_clean_pdf_filename(path, excerpt)
                    return ai_res

        pdf_res = classify_pdf(
            path=path,
            rules=config.pdf_rules,
            fallback_folder=config.pdf_fallback_folder,
            use_ocr_fallback=config.use_ocr_fallback,
            use_ollama_fallback=config.use_ollama_fallback,
            ollama_url=config.ollama_url,
            ollama_model=config.ollama_model,
        )
        subcat = pdf_res.subcategory
        method = pdf_res.method
        confidence = pdf_res.confidence
        signals_note = (
            ", ".join(s.replace("name:", "") for s in pdf_res.matched_signals[:3])
            if pdf_res.matched_signals
            else (pdf_res.note or "general PDF")
        )
        human_reason = (
            f"Matched: {signals_note}"
            if pdf_res.matched_signals
            else f"Sorted as {signals_note}"
        )
        # If PDF landed in generic fallback, check if download origin domain provides a smart destination
        if method == "fallback":
            dom_match = match_domain_rule(domains, config.domain_rules)
            if dom_match:
                matched_dom, target_spec = dom_match
                parts = [pt.strip() for pt in target_spec.split("/", 1) if pt.strip()]
                if len(parts) == 2 and parts[0].lower() in (config.pdfs_folder.lower(), "pdfs"):
                    subcat = parts[1]
                    method = "origin-domain"
                    confidence = 0.88
                    human_reason = f"Downloaded from {matched_dom}"
        return ClassificationResult(
            category=config.pdfs_folder,
            subcategory=subcat,
            relative_folder=Path(config.pdfs_folder) / subcat,
            method=method,
            confidence=confidence,
            reason=human_reason,
            suggested_name=pdf_res.suggested_name if config.smart_pdf_rename else None,
            content_text=_combine_content_signals(pdf_res.content_text, domains),
        )

    base_res = _classify_non_pdf(path, config, allow_disk_metadata=True, domains=domains)
    if config.ai_smart_nesting and (base_res is None or base_res.method != "custom-keyword"):
        parent_low = path.parent.name.lower()
        skip_cats = (
            {"Documents", "Code & Data"}
            if (config.safe_desktop_documents_mode and parent_low in ("desktop", "documents"))
            else set()
        )
        kind, excerpt = extract_file_ai_context(path, use_ocr=config.use_ocr_fallback)
        # Only run AI on non-PDFs when we have textual/archive/OCR context or unmatched file
        if excerpt or base_res is None:
            ai_res = _try_ai_nested_classification(
                path,
                config,
                existing_folders=existing_folders,
                domains=domains,
                context_override=(kind, excerpt),
                skip_categories=skip_cats,
                store=store,
            )
            if ai_res is not None:
                return ai_res
    return base_res
