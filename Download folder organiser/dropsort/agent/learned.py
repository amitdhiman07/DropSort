"""Notes Sunny keeps from pages and files she has read or summarized.

Everything stays on this Mac. A later question or a second summary can use the
note, and a thumbs down marks that note so it is not reused as if it were right.
"""

from __future__ import annotations

import re
import sqlite3
import threading
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, List, Optional, Tuple


def _now() -> str:
    return datetime.now(timezone.utc).isoformat(timespec="seconds")


_SOLUTION_STOP = {
    "the", "and", "for", "how", "what", "why", "does", "this", "that", "with",
    "from", "about", "please", "solve", "explain", "research",
}


def _content_words(text: str) -> set:
    return {
        word
        for word in re.findall(r"[a-z0-9]{3,}", (text or "").lower())
        if word not in _SOLUTION_STOP
    }


class LearnedStore:
    def __init__(self, path: Optional[Path]) -> None:
        self.path = Path(path) if path else None
        self._lock = threading.Lock()
        self._mem: List[dict] = []
        if self.path is not None:
            self.path.parent.mkdir(parents=True, exist_ok=True)
            with self._connect() as db:
                db.execute(
                    "CREATE TABLE IF NOT EXISTS notes ("
                    "id INTEGER PRIMARY KEY, source TEXT, title TEXT, summary TEXT, "
                    "created TEXT, uses INTEGER DEFAULT 0, weak INTEGER DEFAULT 0)"
                )

    def _connect(self) -> sqlite3.Connection:
        db = sqlite3.connect(str(self.path))
        db.row_factory = sqlite3.Row
        return db

    def remember(self, source: str, title: str, summary: str) -> None:
        summary = " ".join((summary or "").split())
        source = " ".join((source or "").split())[:180]
        title = " ".join((title or "").split())[:180]
        if len(summary) < 20 or not source:
            return
        summary = summary[:2000]
        with self._lock:
            if self.path is None:
                for note in self._mem:
                    if note["source"] == source:
                        note.update(title=title, summary=summary, created=_now(), weak=0)
                        return
                self._mem.append(
                    {"source": source, "title": title, "summary": summary, "created": _now(), "uses": 0, "weak": 0}
                )
                self._mem = self._mem[-40:]
                return
            with self._connect() as db:
                row = db.execute("SELECT id FROM notes WHERE source = ?", (source,)).fetchone()
                if row:
                    db.execute(
                        "UPDATE notes SET title = ?, summary = ?, created = ?, weak = 0 WHERE id = ?",
                        (title, summary, _now(), row["id"]),
                    )
                else:
                    db.execute(
                        "INSERT INTO notes (source, title, summary, created) VALUES (?, ?, ?, ?)",
                        (source, title, summary, _now()),
                    )

    def recall(self, query: str) -> Optional[Tuple[str, str]]:
        words = {w for w in re.findall(r"[a-z0-9]{3,}", (query or "").lower())}
        notes = self._notes()
        best = None
        best_score = 0
        for note in notes:
            if note["weak"]:
                continue
            hay = f"{note['source']} {note['title']} {note['summary']}".lower()
            score = sum(1 for w in words if w in hay) if words else 1
            if query and query.lower() in hay:
                score += 3
            if score > best_score:
                best_score = score
                best = note
        if best is None or (words and best_score <= 0):
            return None
        self._touch(best["source"])
        return best["title"] or best["source"], best["summary"]

    def context_for(self, text: str, limit: int = 3) -> str:
        words = {w for w in re.findall(r"[a-z0-9]{3,}", (text or "").lower())}
        if not words:
            return ""
        picked = []
        for note in self._notes():
            if note["weak"]:
                continue
            hay = f"{note['source']} {note['title']} {note['summary']}".lower()
            if any(w in hay for w in words):
                picked.append(f"{note['title'] or note['source']}: {note['summary']}")
            if len(picked) >= limit:
                break
        if not picked:
            return ""
        return "Learned from earlier reading:\n" + "\n".join(picked)

    def listing(self, limit: int = 6) -> str:
        notes = [n for n in self._notes() if not n["weak"]][:limit]
        if not notes:
            return ""
        return "\n".join(f"{n['title'] or n['source']}: {n['summary']}" for n in notes)

    def solution_for(self, question: str) -> Optional[str]:
        """Return a saved solution when this question matches an earlier one closely."""
        wanted = _content_words(question)
        if len(wanted) < 2:
            return None
        best = None
        best_score = 0
        for note in self._notes():
            if note["weak"] or not str(note["source"]).startswith("solution:"):
                continue
            have = _content_words(f"{note['title']} {note['source']}")
            score = len(wanted & have)
            if score > best_score:
                best_score = score
                best = note
        need = 2 if len(wanted) <= 4 else 3
        if best is None or best_score < need:
            return None
        self._touch(best["source"])
        return best["summary"]

    def mark_matching_weak(self, phrase: str) -> None:
        wanted = _content_words(phrase)
        if not wanted:
            self.mark_last_weak()
            return
        for note in self._notes():
            have = _content_words(f"{note['source']} {note['title']}")
            if len(wanted & have) >= 2 or (phrase and phrase.lower() in f"{note['source']} {note['title']}".lower()):
                self._mark_weak(note["source"])

    def mark_last_weak(self) -> None:
        notes = self._notes()
        if not notes:
            return
        source = notes[0]["source"]
        with self._lock:
            if self.path is None:
                for note in self._mem:
                    if note["source"] == source:
                        note["weak"] = 1
                return
            with self._connect() as db:
                db.execute("UPDATE notes SET weak = 1 WHERE source = ?", (source,))

    def _notes(self) -> List[dict]:
        with self._lock:
            if self.path is None:
                return list(reversed(self._mem))
            with self._connect() as db:
                rows = db.execute(
                    "SELECT source, title, summary, weak FROM notes ORDER BY created DESC LIMIT 40"
                ).fetchall()
        return [dict(row) for row in rows]

    def _mark_weak(self, source: str) -> None:
        with self._lock:
            if self.path is None:
                for note in self._mem:
                    if note["source"] == source:
                        note["weak"] = 1
                return
            with self._connect() as db:
                db.execute("UPDATE notes SET weak = 1 WHERE source = ?", (source,))

    def _touch(self, source: str) -> None:
        with self._lock:
            if self.path is None:
                for note in self._mem:
                    if note["source"] == source:
                        note["uses"] = int(note.get("uses") or 0) + 1
                return
            with self._connect() as db:
                db.execute("UPDATE notes SET uses = uses + 1 WHERE source = ?", (source,))


def learned_for(host: Any) -> LearnedStore:
    store = getattr(host, "learned_store", None)
    if isinstance(store, LearnedStore):
        return store
    memory = getattr(host, "memory_store", None)
    db_path = getattr(memory, "db_path", None)
    # No memory path means a test or a host that must not write the live notes.
    path = Path(db_path).parent / "sunny_learned.db" if db_path else None
    store = LearnedStore(path)
    try:
        host.learned_store = store
    except Exception:
        pass
    return store


def with_learned(host: Any, query: str, prompt: str) -> str:
    """Put matching notes from earlier reading in front of a coding or writing prompt."""
    try:
        note = learned_for(host).context_for(query)
    except Exception:
        note = ""
    if not note:
        return prompt
    return note + "\nUse that only when it helps this task.\n\n" + prompt


def remember_reading(host: Any, source: str, title: str, text: str) -> None:
    try:
        from dropsort.agent.tools_files import extractive_summary

        summary = extractive_summary(text) if text else ""
        learned_for(host).remember(source, title, summary or text[:400])
    except Exception:
        pass
