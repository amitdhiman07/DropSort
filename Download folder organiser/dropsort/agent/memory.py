"""Sunny Phase 3 — local personal memory (people, places, projects, preferences, routines).

Stored only on this Mac in DropSort's app-data SQLite. Never uploaded.
Sensitive topics (health/money) are blocked for pattern learning; explicit
"remember that …" can still save them after the user opts in.
"""

from __future__ import annotations

import operator
import re
import sqlite3
import threading
from array import array
from dataclasses import dataclass
from datetime import datetime, timezone
from pathlib import Path
from typing import Dict, List, Optional, Sequence, Tuple

from dropsort.platform_utils import get_app_data_dir

KINDS = ("person", "place", "project", "preference", "routine", "formula")
KIND_LABELS = {
    "person": "People",
    "place": "Places & folders",
    "project": "Projects",
    "preference": "Preferences",
    "routine": "Routines",
    "formula": "Sheet formulas",
}

# Pattern learning must not invent these; explicit "remember that" may.
_SENSITIVE = re.compile(
    r"\b(?:health|medical|diagnos|prescript|therap|illness|disease|cancer|mental health|"
    r"salary|income|bank|account number|ssn|social security|credit card|password|pin|"
    r"debt|loan|mortgage|net worth|portfolio)\b",
    re.I,
)

_KIND_HINTS = (
    ("person", re.compile(r"\b(?:accountant|lawyer|doctor|dentist|friend|colleague|client|boss|manager|"
                          r"partner|spouse|wife|husband|mom|dad|sister|brother|contact|email|"
                          r"named|called|is named)\b", re.I)),
    ("place", re.compile(r"\b(?:folder|directory|path|goes in|put(?:s)? in|save(?:s)? (?:to|in)|"
                         r"clients? folder|downloads|desktop|documents)\b", re.I)),
    ("project", re.compile(r"\b(?:project|working on|redesign|launch|campaign|sprint)\b", re.I)),
    ("formula", re.compile(
        r"\b(?:formula|spreadsheet formula|column math|minus|plus|times|divided by|"
        r"subtract(?:ed)?|multipl(?:y|ied)|profit|margin|total of)\b",
        re.I,
    )),
    ("preference", re.compile(r"\b(?:prefer|preference|remind(?:ers?)? at|keep replies|short replies|"
                              r"always|never|default|style)\b", re.I)),
    ("routine", re.compile(r"\b(?:every month|month[- ]?end|each friday|every week|usually|"
                           r"routine|on the \d+|invoices? at)\b", re.I)),
)


@dataclass
class MemoryItem:
    id: int
    kind: str
    key: str
    value: str
    note: str
    source: str
    created_at: str
    updated_at: str
    deleted_at: str = ""

    @property
    def label(self) -> str:
        return self.note or f"{self.key}: {self.value}"


def _now() -> str:
    return datetime.now(timezone.utc).replace(microsecond=0).isoformat()


def is_sensitive_text(text: str) -> bool:
    return bool(_SENSITIVE.search(text or ""))


def guess_kind(text: str) -> str:
    for kind, rx in _KIND_HINTS:
        if rx.search(text or ""):
            return kind
    return "preference"


def normalize_key(raw: str) -> str:
    t = re.sub(r"\s+", " ", (raw or "").strip().lower())
    t = re.sub(r"[^\w\s\-./@]", "", t, flags=re.UNICODE)
    return t[:80] or "note"


_FORMULA_EXPR = re.compile(
    r".+\s+(?:minus|plus|times|multiplied by|divided by|-|\+|\*|/|x)\s+.+|"
    r"subtract\s+.+\s+from\s+.+|"
    r"add\s+.+\s+(?:and|to|plus)\s+.+|"
    r"multiply\s+.+\s+(?:by|and|with)\s+.+|"
    r"divide\s+.+\s+by\s+.+",
    re.I,
)


def parse_remember_body(body: str) -> Tuple[str, str, str]:
    """Return (kind, key, value) from free text like 'my accountant is Priya'."""
    text = " ".join((body or "").strip().split())
    if not text:
        return "preference", "note", ""

    # "profit is revenue minus cost" / "the margin formula is price times quantity"
    m = re.match(
        r"^(?:that\s+)?(?:the\s+)?(?P<key>[\w][\w\s\-']{0,40}?)\s+"
        r"(?:formula\s+)?(?:is|are|=|:)\s+(?P<val>.+)$",
        text,
        re.I,
    )
    if m and _FORMULA_EXPR.search(m.group("val")):
        key = normalize_key(re.sub(r"\bformula\b", "", m.group("key"), flags=re.I).strip())
        return "formula", key, m.group("val").strip()
    m = re.match(
        r"^(?:that\s+)?(?:formula\s+)?(?:called\s+|named\s+)?(?P<key>[\w][\w\s\-']{0,40}?)\s+"
        r"(?:means|equals|=|:)\s+(?P<val>.+)$",
        text,
        re.I,
    )
    if m and _FORMULA_EXPR.search(m.group("val")):
        return "formula", normalize_key(m.group("key")), m.group("val").strip()

    kind = guess_kind(text)
    m = re.match(
        r"^(?:that\s+)?(?:my|the|our)\s+(?P<key>[\w][\w\s\-']{0,40}?)\s+(?:is|are|=|:)\s+(?P<val>.+)$",
        text,
        re.I,
    )
    if m:
        if _FORMULA_EXPR.search(m.group("val")):
            return "formula", normalize_key(m.group("key")), m.group("val").strip()
        return kind, normalize_key(m.group("key")), m.group("val").strip()
    m = re.match(
        r"^(?P<key>[\w][\w\s\-']{0,40}?)\s+(?:is|are|=|:)\s+(?P<val>.+)$",
        text,
        re.I,
    )
    if m:
        if _FORMULA_EXPR.search(m.group("val")):
            return "formula", normalize_key(m.group("key")), m.group("val").strip()
        return kind, normalize_key(m.group("key")), m.group("val").strip()
    m = re.match(
        r"^(?:put|save|move|keep)\s+(?P<what>.+?)\s+(?:in|into|to)\s+(?:the\s+)?(?P<folder>.+)$",
        text,
        re.I,
    )
    if m:
        return "place", normalize_key(m.group("what")), m.group("folder").strip()
    # Fallback: whole phrase as note; key from first few words
    words = text.split()
    key = normalize_key(" ".join(words[:4]))
    if _FORMULA_EXPR.search(text):
        return "formula", key, text
    return kind, key, text


def find_formula(store: "MemoryStore", name: str) -> Optional[MemoryItem]:
    """Look up a remembered sheet formula by name (fuzzy on key)."""
    want = normalize_key(name)
    if not want:
        return None
    best: Optional[MemoryItem] = None
    for item in store.list_active(kind="formula"):
        if item.key == want or want in item.key or item.key in want:
            return item
        if best is None and (want in normalize_key(item.note) or want in normalize_key(item.value)):
            best = item
    return best


class MemoryStore:
    """Thread-safe local SQLite store for Sunny's personal memories."""

    def __init__(self, db_path: Optional[Path] = None) -> None:
        self.db_path = db_path or (get_app_data_dir() / "sunny_memory.db")
        self.db_path.parent.mkdir(parents=True, exist_ok=True)
        self._lock = threading.Lock()
        self._closed = False
        self._conn = sqlite3.connect(str(self.db_path), check_same_thread=False)
        self._conn.row_factory = sqlite3.Row
        self._init_schema()
        self._forget_all_backup: List[MemoryItem] = []

    def _init_schema(self) -> None:
        with self._lock:
            self._conn.execute(
                """
                CREATE TABLE IF NOT EXISTS memories (
                    id INTEGER PRIMARY KEY AUTOINCREMENT,
                    kind TEXT NOT NULL,
                    key TEXT NOT NULL,
                    value TEXT NOT NULL,
                    note TEXT NOT NULL DEFAULT '',
                    source TEXT NOT NULL DEFAULT 'explicit',
                    created_at TEXT NOT NULL,
                    updated_at TEXT NOT NULL,
                    deleted_at TEXT NOT NULL DEFAULT ''
                )
                """
            )
            self._conn.execute(
                "CREATE INDEX IF NOT EXISTS idx_memories_active ON memories(kind, key) "
                "WHERE deleted_at = ''"
            )
            cols = {r[1] for r in self._conn.execute("PRAGMA table_info(memories)").fetchall()}
            if "vector" not in cols:
                self._conn.execute("ALTER TABLE memories ADD COLUMN vector BLOB")
            if "embed_model" not in cols:
                self._conn.execute("ALTER TABLE memories ADD COLUMN embed_model TEXT NOT NULL DEFAULT ''")
            self._conn.execute(
                """
                CREATE TABLE IF NOT EXISTS chat_turns (
                    id INTEGER PRIMARY KEY AUTOINCREMENT,
                    role TEXT NOT NULL,
                    text TEXT NOT NULL,
                    created_at TEXT NOT NULL
                )
                """
            )
            self._conn.commit()

    def close(self) -> None:
        with self._lock:
            if not self._closed:
                self._conn.close()
                self._closed = True

    def _row(self, row: sqlite3.Row) -> MemoryItem:
        return MemoryItem(
            id=int(row["id"]),
            kind=str(row["kind"]),
            key=str(row["key"]),
            value=str(row["value"]),
            note=str(row["note"] or ""),
            source=str(row["source"] or "explicit"),
            created_at=str(row["created_at"]),
            updated_at=str(row["updated_at"]),
            deleted_at=str(row["deleted_at"] or ""),
        )

    def upsert(
        self,
        *,
        kind: str,
        key: str,
        value: str,
        note: str = "",
        source: str = "explicit",
        allow_sensitive: bool = False,
    ) -> Tuple[Optional[MemoryItem], str]:
        """Save or update a memory. Returns (item, error). error empty on success."""
        kind = kind if kind in KINDS else "preference"
        key = normalize_key(key)
        value = (value or "").strip()
        note = (note or "").strip()
        blob = f"{key} {value} {note}"
        if is_sensitive_text(blob) and not allow_sensitive:
            return None, (
                "That looks sensitive (health or money). "
                "Say “remember that …” only if you want me to keep it anyway."
            )
        if not value and not note:
            return None, "Nothing to remember."
        if not value:
            value = note
        now = _now()
        with self._lock:
            existing = self._conn.execute(
                "SELECT id FROM memories WHERE kind=? AND key=? AND deleted_at='' LIMIT 1",
                (kind, key),
            ).fetchone()
            if existing:
                self._conn.execute(
                    "UPDATE memories SET value=?, note=?, source=?, updated_at=?, vector=NULL, embed_model='' WHERE id=?",
                    (value, note or value, source, now, int(existing["id"])),
                )
                mid = int(existing["id"])
            else:
                cur = self._conn.execute(
                    "INSERT INTO memories(kind, key, value, note, source, created_at, updated_at, deleted_at) "
                    "VALUES (?,?,?,?,?,?,?,'')",
                    (kind, key, value, note or value, source, now, now),
                )
                mid = int(cur.lastrowid)
            self._conn.commit()
            row = self._conn.execute("SELECT * FROM memories WHERE id=?", (mid,)).fetchone()
        item = self._row(row)
        self._maybe_embed(item)
        return item, ""

    def _maybe_embed(self, item: MemoryItem) -> None:
        """Best-effort local embedding so later recalls can use meaning, not just keywords."""
        cfg = getattr(getattr(self, "_host", None), "config", None)
        if cfg is None:
            return
        try:
            from dropsort.agent.smart_index import LocalModels

            models = LocalModels(cfg)
            if not models.embed:
                return
            blob = f"{item.kind} {item.key}: {item.value}. {item.note}".strip()
            vec = models.embed_text(blob, query=False, timeout=8.0)
            if vec is None:
                return
            with self._lock:
                self._conn.execute(
                    "UPDATE memories SET vector=?, embed_model=? WHERE id=?",
                    (vec.tobytes(), models.embed, item.id),
                )
                self._conn.commit()
        except Exception:
            return

    def remember_text(self, body: str, *, source: str = "explicit", force_sensitive: bool = False) -> Tuple[Optional[MemoryItem], str]:
        kind, key, value = parse_remember_body(body)
        allow = force_sensitive or source == "explicit"
        # Explicit remember: allow sensitive when the user clearly asked to remember
        if source == "explicit" and is_sensitive_text(body):
            allow = True
        return self.upsert(
            kind=kind,
            key=key,
            value=value,
            note=body.strip(),
            source=source,
            allow_sensitive=allow,
        )

    def list_active(self, kind: str = "") -> List[MemoryItem]:
        with self._lock:
            if kind and kind in KINDS:
                rows = self._conn.execute(
                    "SELECT * FROM memories WHERE deleted_at='' AND kind=? ORDER BY updated_at DESC",
                    (kind,),
                ).fetchall()
            else:
                rows = self._conn.execute(
                    "SELECT * FROM memories WHERE deleted_at='' ORDER BY kind, updated_at DESC"
                ).fetchall()
        return [self._row(r) for r in rows]

    def get(self, memory_id: int) -> Optional[MemoryItem]:
        with self._lock:
            row = self._conn.execute("SELECT * FROM memories WHERE id=?", (int(memory_id),)).fetchone()
        return self._row(row) if row else None

    def forget_id(self, memory_id: int) -> Optional[MemoryItem]:
        now = _now()
        with self._lock:
            row = self._conn.execute(
                "SELECT * FROM memories WHERE id=? AND deleted_at=''", (int(memory_id),)
            ).fetchone()
            if not row:
                return None
            self._conn.execute(
                "UPDATE memories SET deleted_at=?, updated_at=? WHERE id=?",
                (now, now, int(memory_id)),
            )
            self._conn.commit()
        return self._row(row)

    def forget_query(self, query: str) -> List[MemoryItem]:
        q = normalize_key(query)
        if not q:
            return []
        active = self.list_active()
        hits = [
            m
            for m in active
            if q in m.key or q in normalize_key(m.value) or q in normalize_key(m.note)
        ]
        forgotten: List[MemoryItem] = []
        for m in hits:
            gone = self.forget_id(m.id)
            if gone:
                forgotten.append(gone)
        return forgotten

    def restore(self, memory_id: int) -> Optional[MemoryItem]:
        now = _now()
        with self._lock:
            row = self._conn.execute("SELECT * FROM memories WHERE id=?", (int(memory_id),)).fetchone()
            if not row:
                return None
            self._conn.execute(
                "UPDATE memories SET deleted_at='', updated_at=? WHERE id=?",
                (now, int(memory_id)),
            )
            self._conn.commit()
            row = self._conn.execute("SELECT * FROM memories WHERE id=?", (int(memory_id),)).fetchone()
        return self._row(row)

    def forget_all(self) -> List[MemoryItem]:
        items = self.list_active()
        self._forget_all_backup = list(items)
        now = _now()
        with self._lock:
            self._conn.execute(
                "UPDATE memories SET deleted_at=?, updated_at=? WHERE deleted_at=''",
                (now, now),
            )
            self._conn.commit()
        return items

    def undo_forget_all(self) -> int:
        n = 0
        for m in self._forget_all_backup:
            if self.restore(m.id):
                n += 1
        self._forget_all_backup = []
        return n

    def delete_permanent(self, memory_id: int) -> bool:
        with self._lock:
            cur = self._conn.execute("DELETE FROM memories WHERE id=?", (int(memory_id),))
            self._conn.commit()
            return cur.rowcount > 0

    def relevant(self, text: str, limit: int = 6) -> List[MemoryItem]:
        """Pick memories related to the request (embeddings when available, else keywords)."""
        semantic = self._relevant_semantic(text, limit=limit)
        if semantic:
            return semantic
        tokens = [t.lower() for t in re.findall(r"[^\W_]+", text or "", flags=re.UNICODE) if len(t) >= 2]
        if not tokens:
            return self.list_active()[:limit]
        scored: List[Tuple[int, MemoryItem]] = []
        for m in self.list_active():
            blob = f"{m.key} {m.value} {m.note}".lower()
            score = sum(1 for t in tokens if t in blob)
            if score:
                scored.append((score, m))
        scored.sort(key=lambda x: -x[0])
        return [m for _s, m in scored[:limit]]

    def _relevant_semantic(self, text: str, limit: int = 6) -> List[MemoryItem]:
        q = (text or "").strip()
        if not q:
            return []
        try:
            from dropsort.agent.smart_index import LocalModels

            cfg = getattr(getattr(self, "_host", None), "config", None)
            if cfg is None:
                return []
            models = LocalModels(cfg)
            if not models.embed:
                return []
            qv = models.embed_text(q, query=True, timeout=8.0)
            if qv is None:
                return []
        except Exception:
            return []
        scored: List[Tuple[float, MemoryItem]] = []
        with self._lock:
            rows = self._conn.execute(
                "SELECT * FROM memories WHERE deleted_at='' AND vector IS NOT NULL"
            ).fetchall()
        for row in rows:
            blob = row["vector"]
            model = str(row["embed_model"] or "")
            if not blob or model != models.embed:
                continue
            try:
                vec = array("f")
                vec.frombytes(bytes(blob))
            except Exception:
                continue
            if len(vec) != len(qv):
                continue
            score = float(sum(map(operator.mul, qv, vec)))
            if score >= 0.45:
                scored.append((score, self._row(row)))
        scored.sort(key=lambda x: -x[0])
        return [m for _s, m in scored[:limit]]

    def append_chat(self, role: str, text: str) -> None:
        t = (text or "").strip()
        if not t:
            return
        role = "user" if role == "user" else "assistant"
        with self._lock:
            self._conn.execute(
                "INSERT INTO chat_turns(role, text, created_at) VALUES (?,?,?)",
                (role, t[:4000], _now()),
            )
            # keep last ~400 turns on disk
            self._conn.execute(
                "DELETE FROM chat_turns WHERE id NOT IN "
                "(SELECT id FROM chat_turns ORDER BY id DESC LIMIT 400)"
            )
            self._conn.commit()

    def recent_chat(self, limit: int = 12) -> List[Tuple[str, str]]:
        with self._lock:
            rows = self._conn.execute(
                "SELECT role, text FROM chat_turns ORDER BY id DESC LIMIT ?",
                (int(limit),),
            ).fetchall()
        pairs: List[Tuple[str, str]] = []
        # rows newest-first; rebuild (user, assistant) pairs for agent history
        buf_user = ""
        chron = list(reversed(rows))
        for r in chron:
            role, text = str(r["role"]), str(r["text"])
            if role == "user":
                if buf_user:
                    pairs.append((buf_user, ""))
                buf_user = text
            else:
                pairs.append((buf_user or "(earlier)", text))
                buf_user = ""
        if buf_user:
            pairs.append((buf_user, ""))
        return pairs[-max(1, limit // 2) :]

    def summary_for(self, text: str = "", *, limit: int = 6) -> str:
        """Short bullet list for local AI context (or empty)."""
        items = self.relevant(text, limit=limit) if text.strip() else self.list_active()[:limit]
        if not items:
            return ""
        lines = []
        for m in items:
            label = KIND_LABELS.get(m.kind, m.kind)
            lines.append(f"- [{label}] {m.label}")
        return "Known about the user:\n" + "\n".join(lines)

    def format_list(self) -> str:
        items = self.list_active()
        if not items:
            return "I don't have anything saved about you yet."
        by: Dict[str, List[MemoryItem]] = {k: [] for k in KINDS}
        for m in items:
            by.setdefault(m.kind, []).append(m)
        parts: List[str] = []
        for kind in KINDS:
            group = by.get(kind) or []
            if not group:
                continue
            parts.append(KIND_LABELS.get(kind, kind))
            for m in group:
                parts.append(f"  • {m.label}")
        return "Here's what I remember:\n" + "\n".join(parts)


def memory_for(host) -> MemoryStore:
    """Get or create the MemoryStore hung off the main window / host."""
    store = getattr(host, "memory_store", None)
    if store is None:
        store = MemoryStore()
        try:
            host.memory_store = store
        except Exception:
            pass
    try:
        store._host = host  # for optional local embeddings / config
    except Exception:
        pass
    return store
