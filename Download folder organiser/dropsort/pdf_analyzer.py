"""Hybrid PDF text extraction and content-based categorization with safety guards."""

from __future__ import annotations

import json
import re
import shutil
import subprocess
import tempfile
import urllib.error
import urllib.request
from dataclasses import dataclass
from pathlib import Path
from typing import Dict, List, Optional, Tuple

from pypdf import PdfReader

DEFAULT_MAX_PDF_BYTES = 50 * 1024 * 1024  # 50 MB guard for fast non-blocking sorting


@dataclass
class PdfClassification:
    """Result of analyzing a PDF's content."""

    subcategory: str
    confidence: float
    method: str  # "rules", "ocr+rules", "ollama", "encrypted", "large-pdf", "corrupt", "fallback"
    matched_signals: List[str]
    snippet: str
    note: str = ""
    suggested_name: Optional[str] = None
    content_text: str = ""


_GENERIC_PDF_STEM_RE = re.compile(
    r"^(doc(ument)?|scan(ned)?|download|file|pdf|attachment|untitled|img|image|report|page)[\s_\-()0-9]*$"
    r"|^[0-9a-f]{12,}$"
    r"|^[0-9_\-\s]{6,}$",
    re.IGNORECASE,
)


def suggest_clean_pdf_filename(path: Path, text: str, title_hint: str = "") -> Optional[str]:
    """Suggest a readable filename when a PDF has a generic download name."""
    stem = path.stem.strip()
    if not _GENERIC_PDF_STEM_RE.match(stem):
        return None

    candidate = title_hint.strip()
    if not candidate or len(candidate) < 4:
        for line in (text or "").splitlines():
            clean = " ".join(line.split()).strip(" -_|•:")
            if 5 <= len(clean) <= 64 and not clean.isdigit():
                candidate = clean
                break

    if not candidate:
        return None

    safe = re.sub(r"[^A-Za-z0-9\s\-_]", "", candidate).strip()
    safe = re.sub(r"\s+", "_", safe)[:52].strip("_-")
    if len(safe) < 4:
        return None
    return f"{safe}.pdf"


def _read_pdf_text_guarded(
    path: Path,
    max_pages: int = 4,
    max_chars: int = 8000,
) -> Tuple[str, str, str]:
    """Extract PDF text & title metadata while guarding against encrypted or corrupted files.

    Returns (extracted_text, status, title_hint) where status is
    'ok', 'encrypted', or 'corrupt'.
    """
    chunks: List[str] = []
    total_len = 0
    try:
        reader = PdfReader(str(path))
        if reader.is_encrypted:
            try:
                decrypted = reader.decrypt("")
            except Exception:
                decrypted = 0
            if not decrypted:
                return "", "encrypted", ""

        title_hint = ""
        try:
            meta = reader.metadata
            if meta and getattr(meta, "title", None):
                title_hint = str(meta.title).strip()
        except Exception:
            pass

        for page in reader.pages[:max_pages]:
            text = page.extract_text() or ""
            if text.strip():
                chunks.append(text)
                total_len += len(text)
            if total_len >= max_chars:
                break
        return "\n".join(chunks)[:max_chars], "ok", title_hint
    except Exception:
        return "", "corrupt", ""


def extract_pdf_text(path: Path, max_pages: int = 4, max_chars: int = 8000) -> str:
    """Extract readable text from the first few pages of a PDF using pypdf."""
    text, _, _ = _read_pdf_text_guarded(path, max_pages=max_pages, max_chars=max_chars)
    return text


def extract_pdf_text_with_ocr(path: Path, max_pages: int = 2, languages: str = "eng") -> str:
    """Optional open-source Tesseract OCR fallback for scanned PDFs."""
    if not shutil.which("tesseract") or not shutil.which("pdftoppm"):
        return ""
    try:
        with tempfile.TemporaryDirectory() as tmpdir:
            prefix = Path(tmpdir) / "page"
            subprocess.run(
                ["pdftoppm", "-png", "-r", "150", "-f", "1", "-l", str(max(1, int(max_pages))), str(path), str(prefix)],
                stdout=subprocess.DEVNULL,
                stderr=subprocess.DEVNULL,
                timeout=15,
                check=False,
            )
            texts: List[str] = []
            cmd_lang = (languages or "eng").strip() or "eng"
            for img in sorted(Path(tmpdir).glob("page*.png")):
                res = subprocess.run(
                    ["tesseract", str(img), "stdout", "-l", cmd_lang, "--psm", "6"],
                    capture_output=True,
                    text=True,
                    timeout=15,
                    check=False,
                )
                if res.returncode == 0 and res.stdout.strip():
                    texts.append(res.stdout)
            return "\n".join(texts)[:6000]
    except Exception:
        return ""


def extract_image_text_with_ocr(path: Path, max_chars: int = 3500) -> str:
    """Optional open-source Tesseract OCR for screenshots and images so their text is searchable."""
    if not shutil.which("tesseract") or not path.exists():
        return ""
    try:
        res = subprocess.run(
            ["tesseract", str(path), "stdout", "--psm", "6"],
            capture_output=True,
            text=True,
            timeout=8,
            check=False,
        )
        if res.returncode == 0 and res.stdout.strip():
            return " ".join(res.stdout.split())[:max_chars]
    except Exception:
        pass
    return ""


def score_pdf_rules(
    filename: str,
    text: str,
    rules: Dict[str, List[str]],
) -> Tuple[Optional[str], float, float, List[str]]:
    """Score PDF text and filename against keyword rules.

    Returns (best_category, raw_score, confidence, matched_signals).
    """
    haystack_text = text.lower()
    haystack_name = filename.lower().replace("_", " ").replace("-", " ")

    best_cat: Optional[str] = None
    best_score = 0.0
    second_score = 0.0
    best_signals: List[str] = []

    for category, keywords in rules.items():
        score = 0.0
        signals: List[str] = []
        for kw in keywords:
            kw_low = kw.lower().strip()
            if not kw_low:
                continue
            pattern = r"\b" + re.escape(kw_low) + r"\b"
            text_hits = len(re.findall(pattern, haystack_text))
            name_hits = len(re.findall(pattern, haystack_name))

            if text_hits > 0:
                weight = 1.4 if " " in kw_low else 1.0
                score += min(text_hits, 3) * weight
                signals.append(kw)
            if name_hits > 0:
                score += 1.8
                if kw not in signals:
                    signals.append(f"name:{kw}")

        if score > best_score:
            second_score = best_score
            best_score = score
            best_cat = category
            best_signals = signals
        elif score > second_score:
            second_score = score

    if not best_cat or best_score <= 0:
        return None, 0.0, 0.0, []

    margin = best_score - second_score
    confidence = min(0.99, round(0.42 + (best_score * 0.11) + (margin * 0.08), 2))
    return best_cat, best_score, confidence, best_signals[:6]


def _is_endpoint_permitted(
    ollama_url: str,
    local_only_ai: bool = True,
    authorized_endpoints: Optional[List[str]] = None,
) -> Tuple[bool, str]:
    from dropsort.config import DropSortConfig

    raw = (ollama_url or "").strip()
    if not raw:
        return False, "No Ollama endpoint configured."
    if DropSortConfig.is_loopback_url(raw):
        return True, "Local loopback endpoint."
    if not local_only_ai:
        norm = raw.rstrip("/").lower()
        allowed = {str(u).strip().rstrip("/").lower() for u in (authorized_endpoints or []) if str(u).strip()}
        if norm in allowed:
            return True, "Authorized remote endpoint."
    return False, f"Blocked remote AI endpoint '{raw}' (local-only AI enforced)."


def classify_with_ollama(
    filename: str,
    text: str,
    categories: List[str],
    fallback_category: str,
    ollama_url: str = "http://localhost:11434",
    model: str = "llama3.2",
    timeout: float = 12.0,
    local_only_ai: bool = True,
    authorized_endpoints: Optional[List[str]] = None,
    learning_examples: Optional[List[Dict[str, str]]] = None,
) -> Optional[str]:
    """Classify ambiguous PDF text using a local open-source Ollama model."""
    allowed, _reason = _is_endpoint_permitted(ollama_url, local_only_ai, authorized_endpoints)
    if not allowed:
        return None
    options = categories + [fallback_category]
    excerpt = (text or "").strip()[:1800]
    hint_lines: List[str] = []
    for ex in (learning_examples or [])[:8]:
        fn = str(ex.get("filename") or "").strip()[:60]
        sub = str(ex.get("subcategory") or ex.get("dest_folder") or "").strip()[:60]
        if fn and sub:
            hint_lines.append(f"- '{fn}' -> '{sub}'")
    hints_block = (
        "Recent user corrections (follow these preferences for similar files):\n" + "\n".join(hint_lines) + "\n"
        if hint_lines
        else ""
    )
    prompt = (
        "Classify this PDF into exactly ONE category from the list below.\n"
        f"Categories: {', '.join(options)}\n"
        f"{hints_block}"
        f"Filename: {filename}\n"
        f"Content excerpt:\n{excerpt}\n\n"
        "Respond with ONLY the exact category name from the list."
    )
    payload = json.dumps(
        {
            "model": model,
            "prompt": prompt,
            "stream": False,
            "options": {"temperature": 0.0},
        }
    ).encode("utf-8")

    endpoint = ollama_url.rstrip("/") + "/api/generate"
    req = urllib.request.Request(
        endpoint,
        data=payload,
        headers={"Content-Type": "application/json"},
        method="POST",
    )
    try:
        with urllib.request.urlopen(req, timeout=timeout) as resp:
            data = json.loads(resp.read().decode("utf-8"))
            answer = (data.get("response") or "").strip().lower()
            for candidate in options:
                if candidate.lower() in answer:
                    return candidate
    except Exception:
        return None
    return None


def test_ollama_connection(
    ollama_url: str = "http://localhost:11434",
    model: str = "llama3.2",
    local_only_ai: bool = True,
    authorized_endpoints: Optional[List[str]] = None,
) -> Tuple[bool, str]:
    """Verify whether a local Ollama server is running and has models available."""
    allowed, reason = _is_endpoint_permitted(ollama_url, local_only_ai, authorized_endpoints)
    if not allowed:
        return False, reason
    endpoint = ollama_url.rstrip("/") + "/api/tags"
    req = urllib.request.Request(endpoint, method="GET")
    try:
        with urllib.request.urlopen(req, timeout=3.0) as resp:
            data = json.loads(resp.read().decode("utf-8"))
            models = [m.get("name", "") for m in data.get("models", [])]
            if not models:
                return True, "Ollama connected, but no models pulled yet."
            has_model = any(m == model or m.startswith(f"{model}:") for m in models)
            if has_model:
                return True, f"Connected. Model '{model}' is ready."
            return True, f"Connected. Available models: {', '.join(models[:4])}"
    except urllib.error.URLError as exc:
        return False, f"Cannot reach Ollama at {ollama_url}: {exc.reason}"
    except Exception as exc:
        return False, f"Ollama check failed: {exc}"


def classify_pdf(
    path: Path,
    rules: Dict[str, List[str]],
    fallback_folder: str = "General",
    use_ocr_fallback: bool = True,
    use_ollama_fallback: bool = False,
    ollama_url: str = "http://localhost:11434",
    ollama_model: str = "llama3.2",
    max_pdf_bytes: int = DEFAULT_MAX_PDF_BYTES,
    local_only_ai: bool = True,
    authorized_endpoints: Optional[List[str]] = None,
    ocr_max_pages: int = 2,
    ocr_languages: str = "eng",
    learning_examples: Optional[List[Dict[str, str]]] = None,
) -> PdfClassification:
    """Analyze a PDF safely and determine its content-based subfolder."""
    # Guard 1: Large PDFs (>50 MB) use instant filename matching to avoid UI/watcher stalls
    try:
        size_bytes = path.stat().st_size
    except OSError:
        size_bytes = 0

    if max_pdf_bytes > 0 and size_bytes > max_pdf_bytes:
        best_cat, _, confidence, signals = score_pdf_rules(path.name, "", rules)
        return PdfClassification(
            subcategory=best_cat or fallback_folder,
            confidence=confidence if best_cat else 0.4,
            method="large-pdf",
            matched_signals=signals,
            snippet="",
            note="Large PDF (>50 MB) — filename routing",
        )

    # Guard 2: Encrypted or corrupted PDFs gracefully fall back to filename rules
    text, status, title_hint = _read_pdf_text_guarded(path)
    if status in ("encrypted", "corrupt"):
        best_cat, _, confidence, signals = score_pdf_rules(path.name, "", rules)
        note = "password-protected PDF" if status == "encrypted" else "unreadable PDF"
        return PdfClassification(
            subcategory=best_cat or fallback_folder,
            confidence=confidence if best_cat else 0.35,
            method=status,
            matched_signals=signals,
            snippet="",
            note=note,
        )

    method = "rules"
    if len(text.strip()) < 40 and use_ocr_fallback:
        ocr_text = extract_pdf_text_with_ocr(path, max_pages=ocr_max_pages, languages=ocr_languages)
        if ocr_text.strip():
            text = ocr_text
            method = "ocr+rules"

    suggested_name = suggest_clean_pdf_filename(path, text, title_hint=title_hint)
    normalized_text = " ".join(text.split())[:6000]
    snippet = normalized_text[:220]
    best_cat, raw_score, confidence, signals = score_pdf_rules(path.name, text, rules)

    if best_cat and raw_score >= 1.8:
        return PdfClassification(
            subcategory=best_cat,
            confidence=confidence,
            method=method,
            matched_signals=signals,
            snippet=snippet,
            suggested_name=suggested_name,
            content_text=normalized_text,
        )

    if use_ollama_fallback and (text.strip() or path.name):
        ai_cat = classify_with_ollama(
            filename=path.name,
            text=text,
            categories=list(rules.keys()),
            fallback_category=fallback_folder,
            ollama_url=ollama_url,
            model=ollama_model,
            local_only_ai=local_only_ai,
            authorized_endpoints=authorized_endpoints,
            learning_examples=learning_examples,
        )
        if ai_cat:
            return PdfClassification(
                subcategory=ai_cat,
                confidence=0.78,
                method="ollama",
                matched_signals=["ollama-semantic"],
                snippet=snippet,
                suggested_name=suggested_name,
                content_text=normalized_text,
            )

    if best_cat and raw_score > 0:
        return PdfClassification(
            subcategory=best_cat,
            confidence=confidence,
            method=method,
            matched_signals=signals,
            snippet=snippet,
            suggested_name=suggested_name,
            content_text=normalized_text,
        )

    return PdfClassification(
        subcategory=fallback_folder,
        confidence=0.35,
        method="fallback",
        matched_signals=[],
        snippet=snippet,
        suggested_name=suggested_name,
        content_text=normalized_text,
    )
