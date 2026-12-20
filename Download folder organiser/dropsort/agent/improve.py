"""Sunny learns from failed requests and checks whether later tries actually work.

Outcomes and lessons stay on this Mac. A higher recent score is not called
improvement unless repeated requests also succeed more often than they did at first.
"""

from __future__ import annotations

import json
import re
import sqlite3
import threading
from dataclasses import dataclass
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Dict, List, Optional, Sequence

MIN_TRIES = 8
WINDOW = 8
_CORRECTION = re.compile(
    r"^(?:no|nope|wrong|not that|not quite|i meant|i mean|try)\s+(.+)$"
)
_STOP = {
    "a", "an", "the", "to", "for", "of", "on", "in", "at", "my", "me", "please",
    "click", "press", "tap", "hit", "open", "close", "button", "link", "tab",
}


@dataclass
class Outcome:
    phrase: str
    action: str
    ok: bool
    learned: bool = False
    rated: bool = False


@dataclass
class Lesson:
    phrase: str
    action: str
    args: Dict[str, Any]
    successes: int = 0
    failures: int = 0
    active: bool = True


@dataclass
class ImproveReport:
    state: str
    short: str
    detail: str
    tries: int
    lessons: int


def command_phrase(raw: str) -> str:
    from dropsort.agent import rules_nlu

    norm = rules_nlu.normalize(raw)
    _wake, cmd = rules_nlu.split_wake(norm, anywhere=True)
    return cmd or norm


def correction_body(raw: str) -> Optional[str]:
    """'no, click like' -> 'click like'. A bare 'no' stays a cancel."""
    body = command_phrase(raw)
    match = _CORRECTION.match(body)
    if not match:
        return None
    rest = " ".join(match.group(1).split())
    return rest or None


def content_words(phrase: str) -> set:
    return {word for word in (phrase or "").split() if word not in _STOP and len(word) > 2}


def related_retry(failed: str, later: str) -> bool:
    return bool(content_words(failed) & content_words(later))


def _now() -> str:
    return datetime.now(timezone.utc).replace(microsecond=0).isoformat()


def _public_args(args: Optional[Dict[str, Any]]) -> Dict[str, Any]:
    clean: Dict[str, Any] = {}
    for key, value in (args or {}).items():
        if str(key).startswith("_"):
            continue
        if isinstance(value, (str, int, float, bool)) or value is None:
            clean[str(key)] = value
    return clean


class ImproveStore:
    """Thread-safe outcome log. ``db_path`` None keeps the log in memory."""

    def __init__(self, db_path: Optional[Path] = None) -> None:
        self.db_path = db_path
        self._lock = threading.Lock()
        target = ":memory:" if db_path is None else str(db_path)
        if db_path is not None:
            db_path.parent.mkdir(parents=True, exist_ok=True)
        self._conn = sqlite3.connect(target, check_same_thread=False)
        self._conn.row_factory = sqlite3.Row
        self._init_schema()

    def _init_schema(self) -> None:
        with self._lock:
            self._conn.execute(
                """
                CREATE TABLE IF NOT EXISTS outcomes (
                    id INTEGER PRIMARY KEY AUTOINCREMENT,
                    at TEXT NOT NULL,
                    phrase TEXT NOT NULL,
                    action TEXT NOT NULL,
                    ok INTEGER NOT NULL,
                    learned INTEGER NOT NULL DEFAULT 0,
                    rated INTEGER NOT NULL DEFAULT 0
                )
                """
            )
            cols = {row[1] for row in self._conn.execute("PRAGMA table_info(outcomes)")}
            if "rated" not in cols:
                self._conn.execute("ALTER TABLE outcomes ADD COLUMN rated INTEGER NOT NULL DEFAULT 0")
            self._conn.execute(
                """
                CREATE TABLE IF NOT EXISTS lessons (
                    phrase TEXT PRIMARY KEY,
                    action TEXT NOT NULL,
                    args TEXT NOT NULL,
                    successes INTEGER NOT NULL DEFAULT 0,
                    failures INTEGER NOT NULL DEFAULT 0,
                    active INTEGER NOT NULL DEFAULT 1,
                    updated_at TEXT NOT NULL
                )
                """
            )
            self._conn.commit()

    def close(self) -> None:
        with self._lock:
            self._conn.close()

    def record(self, phrase: str, action: str, ok: bool, learned: bool = False) -> int:
        phrase = " ".join((phrase or "").split())
        if not phrase or not action:
            return 0
        with self._lock:
            cur = self._conn.execute(
                "INSERT INTO outcomes (at, phrase, action, ok, learned, rated) VALUES (?, ?, ?, ?, ?, 0)",
                (_now(), phrase[:180], action[:60], 1 if ok else 0, 1 if learned else 0),
            )
            self._conn.commit()
            return int(cur.lastrowid or 0)

    def rate(self, outcome_id: int, ok: bool) -> Optional[Outcome]:
        if outcome_id <= 0:
            return None
        with self._lock:
            self._conn.execute(
                "UPDATE outcomes SET ok = ?, rated = 1 WHERE id = ?",
                (1 if ok else 0, int(outcome_id)),
            )
            self._conn.commit()
            row = self._conn.execute(
                "SELECT phrase, action, ok, learned, rated FROM outcomes WHERE id = ?",
                (int(outcome_id),),
            ).fetchone()
        if row is None:
            return None
        return Outcome(row["phrase"], row["action"], bool(row["ok"]), bool(row["learned"]), bool(row["rated"]))

    def save_lesson(self, phrase: str, action: str, args: Optional[Dict[str, Any]]) -> None:
        phrase = " ".join((phrase or "").split())
        if len(phrase) < 2 or not action or action in {"unknown", "plan", "improve_status"}:
            return
        payload = json.dumps(_public_args(args), sort_keys=True)
        with self._lock:
            self._conn.execute(
                """
                INSERT INTO lessons (phrase, action, args, successes, failures, active, updated_at)
                VALUES (?, ?, ?, 0, 0, 1, ?)
                ON CONFLICT(phrase) DO UPDATE SET
                    action = excluded.action,
                    args = excluded.args,
                    failures = 0,
                    active = 1,
                    updated_at = excluded.updated_at
                """,
                (phrase[:180], action[:60], payload, _now()),
            )
            self._conn.commit()

    def lesson_for(self, phrase: str) -> Optional[Lesson]:
        phrase = " ".join((phrase or "").split())
        if not phrase:
            return None
        with self._lock:
            row = self._conn.execute(
                "SELECT phrase, action, args, successes, failures, active FROM lessons WHERE phrase = ?",
                (phrase,),
            ).fetchone()
        if row is None or not int(row["active"]):
            return None
        try:
            args = json.loads(row["args"] or "{}")
        except json.JSONDecodeError:
            args = {}
        if not isinstance(args, dict):
            args = {}
        return Lesson(row["phrase"], row["action"], args, int(row["successes"]), int(row["failures"]), True)

    def note_lesson_result(self, phrase: str, ok: bool) -> None:
        phrase = " ".join((phrase or "").split())
        with self._lock:
            row = self._conn.execute(
                "SELECT failures FROM lessons WHERE phrase = ? AND active = 1",
                (phrase,),
            ).fetchone()
            if row is None:
                return
            if ok:
                self._conn.execute(
                    "UPDATE lessons SET successes = successes + 1, updated_at = ? WHERE phrase = ?",
                    (_now(), phrase),
                )
            else:
                failures = int(row["failures"]) + 1
                self._conn.execute(
                    "UPDATE lessons SET failures = ?, active = ?, updated_at = ? WHERE phrase = ?",
                    (failures, 0 if failures >= 2 else 1, _now(), phrase),
                )
            self._conn.commit()

    def outcomes(self) -> List[Outcome]:
        with self._lock:
            rows = self._conn.execute(
                "SELECT phrase, action, ok, learned, rated FROM outcomes ORDER BY id"
            ).fetchall()
        return [
            Outcome(row["phrase"], row["action"], bool(row["ok"]), bool(row["learned"]), bool(row["rated"]))
            for row in rows
        ]

    def lesson_count(self) -> int:
        with self._lock:
            row = self._conn.execute("SELECT COUNT(*) AS n FROM lessons WHERE active = 1").fetchone()
        return int(row["n"] if row is not None else 0)

    def report(self) -> ImproveReport:
        return judge(self.outcomes(), self.lesson_count())


def _rate(rows: Sequence[Outcome]) -> float:
    if not rows:
        return 0.0
    return sum(1 for row in rows if row.ok) / len(rows)


def _repeat_check(rows: Sequence[Outcome]) -> tuple:
    """For phrases tried more than once: first result vs the latest result."""
    first: Dict[str, bool] = {}
    latest: Dict[str, bool] = {}
    for row in rows:
        if row.phrase not in first:
            first[row.phrase] = row.ok
        latest[row.phrase] = row.ok
    repeated = [phrase for phrase in first if phrase in latest and sum(1 for row in rows if row.phrase == phrase) > 1]
    if not repeated:
        return 0, 0.0, 0.0
    first_rate = sum(1 for phrase in repeated if first[phrase]) / len(repeated)
    later_rate = sum(1 for phrase in repeated if latest[phrase]) / len(repeated)
    return len(repeated), first_rate, later_rate


def decided(rows: Sequence[Outcome]) -> List[Outcome]:
    """A miss counts on its own. A success counts after thumbs up, or after thumbs down turns it into a miss."""
    return [row for row in rows if row.rated or not row.ok]


def judge(rows: Sequence[Outcome], lessons: int = 0) -> ImproveReport:
    rows = decided(rows)
    tries = len(rows)
    if tries < MIN_TRIES:
        short = f"Learning · {tries}/{MIN_TRIES} rated"
        detail = (
            f"Not enough yet. I need {MIN_TRIES} replies you marked with thumbs, or clear misses, "
            f"before I can tell whether I am improving. So far: {tries}."
        )
        return ImproveReport("learning", short, detail, tries, lessons)

    if tries >= WINDOW * 2:
        earlier = list(rows[-WINDOW * 2 : -WINDOW])
        recent = list(rows[-WINDOW:])
    else:
        mid = tries // 2
        earlier = list(rows[:mid])
        recent = list(rows[mid:])
    earlier_rate = _rate(earlier)
    recent_rate = _rate(recent)
    earlier_ok = sum(1 for row in earlier if row.ok)
    recent_ok = sum(1 for row in recent if row.ok)
    repeated, first_rate, later_rate = _repeat_check(rows)
    trend_up = recent_rate >= earlier_rate + 0.10
    trend_down = recent_rate <= earlier_rate - 0.10
    learned_up = repeated >= 3 and later_rate >= first_rate + 0.10
    learned_down = repeated >= 3 and later_rate < first_rate

    counts = (
        f"Recent success {recent_ok}/{len(recent)}. Earlier {earlier_ok}/{len(earlier)}."
    )
    if repeated:
        counts += f" Repeated requests later worked {int(round(later_rate * repeated))}/{repeated}."
    if lessons:
        counts += f" {lessons} correction{'s' if lessons != 1 else ''} saved."

    if learned_down or (trend_down and not learned_up):
        state = "worse"
        short = "Not improving"
        detail = "Not improving. " + counts
    elif learned_up and not trend_down:
        state = "improving"
        short = "Improving"
        detail = "Improving, and the gain shows up on repeated requests. " + counts
    elif trend_up and repeated < 3:
        state = "unproven"
        short = "Score up, not proven"
        detail = (
            "The recent score is higher, but I do not have enough repeated requests "
            "to call that learning. " + counts
        )
    elif trend_up and not learned_up:
        state = "unproven"
        short = "Score up, repeats unproven"
        detail = (
            "The recent score is higher, but repeated requests are not clearly better. "
            + counts
        )
    else:
        state = "steady"
        short = "Holding steady"
        detail = "Holding steady. " + counts
    return ImproveReport(state, short, detail, tries, lessons)


def improve_for(host: Any) -> ImproveStore:
    store = getattr(host, "improve_store", None)
    if isinstance(store, ImproveStore):
        return store
    memory = getattr(host, "memory_store", None)
    db_path = getattr(memory, "db_path", None)
    path = Path(db_path).parent / "sunny_improve.db" if db_path else None
    store = ImproveStore(path)
    try:
        host.improve_store = store
    except Exception:
        pass
    return store
