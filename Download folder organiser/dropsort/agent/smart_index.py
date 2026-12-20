"""Understands what's inside files, locally, so the agent can find them by meaning.

* Images get a one-sentence description from a local vision model ("a red car parked on a street"),
  so "find the photo of my car" works even for IMG_4821.jpg.
* Images and documents get an embedding (a "meaning fingerprint") from a local embedding model,
  so "the document about my car insurance" finds Policy_2026.pdf.

Everything runs through Ollama on this computer (the endpoint must pass the app's local-AI checks).
Results live in one table in DropSort's own database. Nothing here touches Qt; the indexer runs on a
background thread and the queries run on the agent's worker thread.
"""

from __future__ import annotations

import json
import math
import operator
import os
import re
import threading
import time
import urllib.request
from array import array
from dataclasses import dataclass
from pathlib import Path
from typing import Any, Callable, Dict, Iterable, List, Optional, Sequence, Tuple

IMAGE_EXTS = (".jpg", ".jpeg", ".png", ".heic", ".webp", ".gif", ".bmp", ".tif", ".tiff")
DOC_EXTS = (".pdf", ".txt", ".md", ".docx", ".rtf", ".csv", ".html", ".json")
EMBED_MODEL_HINTS = ("nomic-embed", "mxbai-embed", "all-minilm", "bge-", "snowflake-arctic-embed", "embed")
MAX_IMAGE_BYTES = 30 * 1024 * 1024
# Small vision models (moondream) answer best to the plainest prompt; longer instructions make them
# return nothing or loop. The answer is cleaned up by ``clean_description``.
DESCRIBE_PROMPT = "Describe this image."


def clean_description(text: str, max_sentences: int = 2) -> str:
    """Trim a model's image description: drop 'The image shows', repeats, and cut to a couple of sentences."""
    t = " ".join((text or "").split())
    t = re.sub(r"^(?:the|this) (?:image|picture|photo|photograph|screenshot) (?:shows|features|depicts|displays|is of|contains)\s+", "", t, flags=re.I)
    parts, seen = [], set()
    for chunk in re.split(r",\s*", t):
        key = chunk.strip().lower()
        if key and key not in seen:
            seen.add(key)
            parts.append(chunk.strip())
    t = ", ".join(parts)
    sentences = re.split(r"(?<=[.!?])\s+", t)
    t = " ".join(sentences[:max_sentences]).strip()
    if t and not t.endswith((".", "!", "?")):
        t = re.sub(r"\s+\S*$", "", t).rstrip(",;: ") + "."  # drop a cut-off last word
    return (t[:1].upper() + t[1:])[:300] if t else ""


@dataclass
class SmartHit:
    path: Path
    score: float
    description: str
    kind: str


def _post(url: str, payload: Dict[str, object], timeout: float) -> Dict[str, Any]:
    req = urllib.request.Request(
        url, data=json.dumps(payload).encode("utf-8"), headers={"Content-Type": "application/json"}, method="POST"
    )
    with urllib.request.urlopen(req, timeout=timeout) as resp:
        return json.loads(resp.read().decode("utf-8"))


def _installed_models(base_url: str, timeout: float = 2.0) -> List[str]:
    try:
        with urllib.request.urlopen(base_url.rstrip("/") + "/api/tags", timeout=timeout) as resp:
            data = json.loads(resp.read().decode("utf-8"))
        return [str(m.get("name") or "") for m in data.get("models", []) if m.get("name")]
    except Exception:
        return []


def _normalize(vec: Sequence[float]) -> array:
    n = math.sqrt(sum(x * x for x in vec)) or 1.0
    return array("f", (x / n for x in vec))


def _dot(a: array, b: array) -> float:
    return sum(map(operator.mul, a, b))


class SmartIndex:
    """Table ``smart_index`` in the HistoryStore database."""

    def __init__(self, store: Any) -> None:
        self.store = store
        self._ensure_schema()

    def _ensure_schema(self) -> None:
        with self.store._lock:
            self.store._conn.execute(
                "CREATE TABLE IF NOT EXISTS smart_index ("
                " path TEXT PRIMARY KEY, mtime REAL NOT NULL, size INTEGER NOT NULL, kind TEXT NOT NULL,"
                " description TEXT NOT NULL DEFAULT '', vector BLOB, embed_model TEXT NOT NULL DEFAULT '',"
                " vision_model TEXT NOT NULL DEFAULT '', updated REAL NOT NULL)"
            )
            self.store._conn.commit()

    # ---------------------------------------------------------------- writes
    def get(self, path: Path) -> Optional[Dict[str, Any]]:
        with self.store._lock:
            row = self.store._conn.execute("SELECT * FROM smart_index WHERE path = ?", (str(path),)).fetchone()
        return dict(row) if row else None

    def upsert(self, path: Path, *, mtime: float, size: int, kind: str, description: str,
               vector: Optional[array], embed_model: str, vision_model: str) -> None:
        blob = vector.tobytes() if vector is not None else None
        with self.store._lock:
            self.store._conn.execute(
                "INSERT INTO smart_index (path, mtime, size, kind, description, vector, embed_model, vision_model, updated)"
                " VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)"
                " ON CONFLICT(path) DO UPDATE SET mtime=excluded.mtime, size=excluded.size, kind=excluded.kind,"
                " description=excluded.description, vector=excluded.vector, embed_model=excluded.embed_model,"
                " vision_model=excluded.vision_model, updated=excluded.updated",
                (str(path), mtime, size, kind, description, blob, embed_model, vision_model, time.time()),
            )
            self.store._conn.commit()

    def forget_missing(self) -> int:
        with self.store._lock:
            rows = self.store._conn.execute("SELECT path FROM smart_index").fetchall()
        gone = [r["path"] for r in rows if not os.path.exists(r["path"])]
        if gone:
            with self.store._lock:
                self.store._conn.executemany("DELETE FROM smart_index WHERE path = ?", [(g,) for g in gone])
                self.store._conn.commit()
        return len(gone)

    def stats(self) -> Dict[str, int]:
        with self.store._lock:
            row = self.store._conn.execute(
                "SELECT COUNT(*) AS n, SUM(kind = 'image' AND description != '') AS imgs, SUM(vector IS NOT NULL) AS vecs FROM smart_index"
            ).fetchone()
        return {"files": int(row["n"] or 0), "described_images": int(row["imgs"] or 0), "embedded": int(row["vecs"] or 0)}

    # ---------------------------------------------------------------- reads
    def rows(self, kinds: Optional[Iterable[str]] = None) -> List[Dict[str, Any]]:
        sql = "SELECT path, kind, description, vector, embed_model FROM smart_index"
        params: Tuple[Any, ...] = ()
        kinds = list(kinds or [])
        if kinds:
            sql += " WHERE kind IN (%s)" % ",".join("?" * len(kinds))
            params = tuple(kinds)
        with self.store._lock:
            return [dict(r) for r in self.store._conn.execute(sql, params).fetchall()]


# -------------------------------------------------------------------- Ollama calls
class LocalModels:
    """Which local vision / embedding models to use, resolved once per indexing run or query."""

    def __init__(self, config: Any) -> None:
        self.config = config
        self.url = str(getattr(config, "ollama_url", "") or "http://localhost:11434").rstrip("/")
        self.allowed = self._allowed()
        names = _installed_models(self.url) if self.allowed else []
        self.vision = self._pick_vision(names)
        self.embed = self._pick_embed(names)

    def _allowed(self) -> bool:
        try:
            from dropsort.voice_agent import agent_ai_enabled

            return bool(agent_ai_enabled(self.config)) and bool(getattr(self.config, "agent_smart_index", True))
        except Exception:
            return False

    def _pick_vision(self, names: List[str]) -> str:
        if not bool(getattr(self.config, "ai_vision_enabled", True)):
            return ""
        explicit = str(getattr(self.config, "ai_vision_model", "") or "").strip()
        if explicit and explicit in names:
            return explicit
        from dropsort.ai_sorter import is_vision_model_name

        for preferred in ("gemma4", "qwen3.8", "qwen3.5", "moondream", "qwen2.5vl", "llava", "minicpm-v", "gemma3", "llama3.2-vision"):
            for n in names:
                if n.startswith(preferred):
                    return n
        return next((n for n in names if is_vision_model_name(n)), "")

    def _pick_embed(self, names: List[str]) -> str:
        for n in names:
            if n.startswith("nomic-embed-text"):
                return n
        return next((n for n in names if any(h in n for h in EMBED_MODEL_HINTS)), "")

    def describe_image(self, path: Path, timeout: float = 60.0) -> Optional[str]:
        """Description text; "" if the model had nothing to say; None if the call failed (retry later)."""
        if not self.vision:
            return ""
        from dropsort.ai_sorter import encode_image_thumbnail_b64

        b64 = encode_image_thumbnail_b64(path, max_dim=640)
        if not b64:
            return ""
        payload = {
            "model": self.vision, "prompt": DESCRIBE_PROMPT, "images": [b64], "stream": False,
            "keep_alive": "5m", "options": {"temperature": 0, "num_predict": 80, "repeat_penalty": 1.3},
        }
        try:
            data = _post(self.url + "/api/generate", payload, timeout)
        except Exception:
            return None
        return clean_description(str(data.get("response") or ""))

    def embed_text(self, text: str, *, query: bool, timeout: float = 20.0) -> Optional[array]:
        if not self.embed or not text.strip():
            return None
        prefix = ""
        if self.embed.startswith("nomic-embed"):
            prefix = "search_query: " if query else "search_document: "
        payload = {"model": self.embed, "input": prefix + text[:2000], "keep_alive": "10m"}
        try:
            data = _post(self.url + "/api/embed", payload, timeout)
            vec = (data.get("embeddings") or [None])[0]
        except Exception:
            vec = None
        if not vec:
            return None
        return _normalize([float(x) for x in vec])


# -------------------------------------------------------------------- indexing
def _doc_text(path: Path, store: Any) -> str:
    suffix = path.suffix.lower()
    try:
        if suffix in (".txt", ".md", ".csv", ".json", ".html", ".rtf"):
            return path.read_text(encoding="utf-8", errors="ignore")[:3000]
        if suffix == ".pdf":
            from dropsort.pdf_analyzer import extract_pdf_text

            return extract_pdf_text(path, max_pages=2, max_chars=3000)
        if suffix == ".docx":
            import zipfile

            with zipfile.ZipFile(path) as z:
                xml = z.read("word/document.xml").decode("utf-8", errors="ignore")
            return re.sub(r"<[^>]+>", " ", xml)[:3000]
    except Exception:
        return ""
    return ""


def _readable_name(path: Path) -> str:
    return " ".join(re.sub(r"[_\-.]+", " ", path.stem).split())


def iter_candidates(roots: Sequence[Path], budget: int = 50000) -> Iterable[Tuple[Path, str, os.stat_result]]:
    from dropsort.agent.tools_folders import _is_hidden, _is_package

    stack = list(roots)
    while stack and budget > 0:
        d = stack.pop()
        try:
            it = os.scandir(d)
        except OSError:
            continue
        with it:
            for e in it:
                budget -= 1
                if _is_hidden(e.name):
                    continue
                try:
                    if e.is_dir(follow_symlinks=False):
                        if not _is_package(e.name):
                            stack.append(Path(e.path))
                        continue
                    low = e.name.lower()
                    kind = "image" if low.endswith(IMAGE_EXTS) else ("doc" if low.endswith(DOC_EXTS) else "")
                    if kind:
                        yield Path(e.path), kind, e.stat()
                except OSError:
                    continue


def index_folders(
    store: Any,
    config: Any,
    *,
    should_stop: Callable[[], bool] = lambda: False,
    max_images: int = 150,
    max_docs: int = 400,
    on_progress: Optional[Callable[[int, int], None]] = None,
) -> Dict[str, int]:
    """One incremental pass over the watched folders. Newest files first; unchanged files are skipped."""
    models = LocalModels(config)
    done = {"described": 0, "embedded": 0, "skipped": 0}
    if not models.allowed or not (models.vision or models.embed):
        return done
    idx = SmartIndex(store)
    idx.forget_missing()
    roots = [Path(d).expanduser() for d in list(getattr(config, "watch_dirs", []) or []) if Path(d).expanduser().is_dir()]
    cands = sorted(iter_candidates(roots), key=lambda c: -c[2].st_mtime)
    images_left, docs_left = max_images, max_docs
    for n, (path, kind, st) in enumerate(cands):
        if should_stop():
            break
        if (kind == "image" and images_left <= 0) or (kind == "doc" and docs_left <= 0):
            continue
        prev = idx.get(path)
        fresh = prev and abs(float(prev["mtime"]) - st.st_mtime) < 1 and int(prev["size"]) == st.st_size
        # an image is sent to the vision model once per model (even if it had nothing to say), unless the file changes
        need_desc = kind == "image" and models.vision and not (fresh and prev["vision_model"] == models.vision)
        need_vec = models.embed and not (fresh and prev["vector"] is not None and prev["embed_model"] == models.embed)
        if not need_desc and not need_vec:
            done["skipped"] += 1
            continue
        if kind == "image" and st.st_size > MAX_IMAGE_BYTES:
            continue
        description = prev["description"] if (prev and fresh and not need_desc) else ""
        attempted = False
        if need_desc:
            got = models.describe_image(path)
            images_left -= 1
            attempted = got is not None
            description = got or ""
            if description:
                done["described"] += 1
        body = ""
        if kind == "doc":
            docs_left -= 1
            if need_vec or not description:
                body = _doc_text(path, store)
                # first line of the text: shown as the reason a document matched, and keyword-searchable
                description = " ".join(body.split())[:160]
        vector = None
        if models.embed:
            if need_vec or need_desc:
                body = description if kind == "image" else (body or _doc_text(path, store))
                vector = models.embed_text(f"{_readable_name(path)}. {body}", query=False)
                if vector is not None:
                    done["embedded"] += 1
            elif prev and prev["vector"] is not None:
                vector = array("f")
                vector.frombytes(prev["vector"])
        idx.upsert(path, mtime=st.st_mtime, size=st.st_size, kind=kind, description=description or "",
                   vector=vector, embed_model=models.embed if vector is not None else "",
                   vision_model=models.vision if kind == "image" and (attempted or (not need_desc and prev and prev["vision_model"])) else "")
        if on_progress:
            on_progress(n + 1, len(cands))
    return done


class BackgroundIndexer:
    """Runs ``index_folders`` on a daemon thread, at most one pass at a time."""

    def __init__(self, store: Any, config: Any) -> None:
        self.store = store
        self.config = config
        self._thread: Optional[threading.Thread] = None
        self._stop = threading.Event()
        self.last_result: Dict[str, int] = {}

    def running(self) -> bool:
        return self._thread is not None and self._thread.is_alive()

    def start(self) -> bool:
        if self.running():
            return False
        self._stop.clear()

        def _run() -> None:
            try:
                self.last_result = index_folders(self.store, self.config, should_stop=self._stop.is_set)
            except Exception:
                self.last_result = {}

        self._thread = threading.Thread(target=_run, name="dropsort-smart-index", daemon=True)
        self._thread.start()
        return True

    def stop(self, wait: float = 2.0) -> None:
        self._stop.set()
        if self._thread is not None:
            self._thread.join(timeout=wait)


# -------------------------------------------------------------------- queries
_IMAGE_TYPES = ("image", "photo", "screenshot")


def smart_search(host: Any, query: str, file_type: str = "", limit: int = 20) -> List[SmartHit]:
    """Files whose *content* matches: image descriptions by words, then meaning (embeddings)."""
    query = " ".join((query or "").split())
    if not query:
        return []
    try:
        idx = SmartIndex(host.store)
    except Exception:
        return []
    kinds: Optional[List[str]] = None
    if file_type in _IMAGE_TYPES:
        kinds = ["image"]
    elif file_type in ("pdf", "document", "spreadsheet", "presentation"):
        kinds = ["doc"]
    rows = idx.rows(kinds)
    if not rows:
        return []
    from dropsort.agent.tools import _word_variants

    def type_ok(p: str) -> bool:
        if not file_type:
            return True
        from dropsort.agent.rules_nlu import FILE_TYPES

        spec = FILE_TYPES.get(file_type) or {}
        exts = tuple(spec.get("exts", ())) or IMAGE_EXTS  # type: ignore[arg-type]
        return p.lower().endswith(exts)

    words = [w for w in re.sub(r"[^a-z0-9 ]+", " ", query.lower()).split() if len(w) > 1]
    hits: Dict[str, SmartHit] = {}
    # 1. every query word appears in the image description ("car" -> "a red car parked ...")
    for r in rows:
        desc = (r.get("description") or "").lower()
        if desc and words and all(any(re.search(rf"\b{re.escape(v)}\b", desc) for v in _word_variants(w)) for w in words) and type_ok(r["path"]):
            hits[r["path"]] = SmartHit(Path(r["path"]), 1.0, r.get("description") or "", r["kind"])
    # 2. meaning
    try:
        models = LocalModels(host.config)
    except Exception:
        models = None
    if models is not None and models.embed:
        qv = models.embed_text(query, query=True)
        if qv is not None:
            scored: List[Tuple[float, Dict[str, Any]]] = []
            for r in rows:
                if r.get("vector") is None or r.get("embed_model") != models.embed or not type_ok(r["path"]):
                    continue
                v = array("f")
                v.frombytes(r["vector"])
                if len(v) != len(qv):
                    continue
                scored.append((_dot(qv, v), r))
            scored.sort(key=lambda t: -t[0])
            if scored:
                top = scored[0][0]
                floor = max(SEMANTIC_MIN_SCORE, top - SEMANTIC_BAND)
                for sc, r in scored[:limit]:
                    if sc < floor:
                        break
                    if r["path"] not in hits:
                        hits[r["path"]] = SmartHit(Path(r["path"]), float(sc), r.get("description") or "", r["kind"])
    out = [h for h in hits.values() if h.path.exists()]
    out.sort(key=lambda h: -h.score)
    return out[:limit]


# Tuned for nomic-embed-text: related documents score ~0.6-0.8, unrelated ones ~0.3-0.5.
SEMANTIC_MIN_SCORE = 0.58
SEMANTIC_BAND = 0.08
