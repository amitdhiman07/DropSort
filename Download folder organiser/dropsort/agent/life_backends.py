"""Where reminders, events and notes live.

* ``AppleBackend`` (macOS): Apple's Reminders, Calendar and Notes apps, through AppleScript on this Mac.
  Your data stays in those apps (and syncs through your own iCloud as it always does). The first time,
  macOS asks whether DropSort may use each app.
* ``LocalBackend``: kept inside DropSort's own database (Windows / Linux, or if you turn Apple apps off).
  DropSort shows due reminders itself while it is running.

Tests never touch the real apps: in headless runs the local store is always used unless a test
provides its own backend (``host.life_backend``).
"""

from __future__ import annotations

import os
import subprocess
import sys
import time
from dataclasses import dataclass
from datetime import datetime
from typing import Any, List, Optional


class NeedsPermission(Exception):
    def __init__(self, app: str) -> None:
        super().__init__(app)
        self.app = app


class AppUnavailable(Exception):
    pass


@dataclass
class Item:
    id: str
    title: str
    at: Optional[datetime] = None
    end: Optional[datetime] = None
    notes: str = ""
    where: str = ""  # list / calendar / folder name
    done: bool = False
    all_day: bool = False


# ============================================================================ Apple apps (macOS)
_MKDATE = """
on mkdate(y, mo, d, h, mi)
  set dt to current date
  set day of dt to 1
  set year of dt to y
  set month of dt to mo
  set day of dt to d
  set hours of dt to h
  set minutes of dt to mi
  set seconds of dt to 0
  return dt
end mkdate
"""


def _q(s: str) -> str:
    return '"' + str(s).replace("\\", "\\\\").replace('"', '\\"') + '"'


def _d(dt: datetime) -> str:
    return f"my mkdate({dt.year}, {dt.month}, {dt.day}, {dt.hour}, {dt.minute})"


def _iso(s: str) -> Optional[datetime]:
    s = (s or "").strip()
    if not s or s == "missing value":
        return None
    try:
        return datetime.fromisoformat(s.replace("Z", ""))
    except ValueError:
        return None


class AppleBackend:
    name = "apple"

    def _run(self, app: str, body: str, timeout: float = 25.0) -> str:
        script = _MKDATE + body
        try:
            res = subprocess.run(["osascript", "-e", script], capture_output=True, text=True, timeout=timeout)
        except subprocess.TimeoutExpired:
            raise AppUnavailable(f"{app} took too long to answer.")
        except Exception as exc:
            raise AppUnavailable(str(exc))
        if res.returncode != 0:
            err = (res.stderr or "").strip()
            if "-1743" in err or "Not authorized" in err or "not allowed" in err.lower() or "-10004" in err:
                raise NeedsPermission(app)
            raise AppUnavailable(err.splitlines()[-1][:200] if err else f"{app} didn't respond.")
        return res.stdout.strip()

    # ------------------------------------------------ reminders
    def add_reminder(self, title: str, due: Optional[datetime], notes: str = "") -> str:
        props = f"name:{_q(title)}" + (f", body:{_q(notes)}" if notes else "") + (f", due date:({_d(due)})" if due else "")
        return self._run("Reminders", f'tell application "Reminders"\n  set r to make new reminder with properties {{{props}}}\n  return id of r\nend tell')

    def delete_reminder(self, rid: str) -> None:
        self._run("Reminders", f'tell application "Reminders" to delete (every reminder whose id is {_q(rid)})')

    def complete_reminder(self, query: str) -> Optional[str]:
        out = self._run("Reminders", f'''tell application "Reminders"
  set found to (every reminder whose completed is false and name contains {_q(query)})
  if (count of found) is 0 then return ""
  set r to item 1 of found
  set completed of r to true
  return (id of r) & tab & (name of r)
end tell''')
        return out or None

    def uncomplete_reminder(self, rid: str) -> None:
        self._run("Reminders", f'tell application "Reminders" to set completed of (every reminder whose id is {_q(rid)}) to false')

    def list_reminders(self, start: Optional[datetime], end: Optional[datetime], timeout: float = 25.0) -> List[Item]:
        cond = "completed is false"
        if start and end:
            cond += f" and due date ≥ ({_d(start)}) and due date < ({_d(end)})"
        out = self._run("Reminders", f'''set out to ""
tell application "Reminders"
  repeat with r in (every reminder whose {cond})
    set dd to ""
    try
      set dd to ((due date of r) as «class isot» as string)
    end try
    set out to out & (id of r) & tab & (name of r) & tab & dd & tab & (name of container of r) & linefeed
  end repeat
end tell
return out''', timeout=timeout)
        items = []
        for line in out.splitlines():
            parts = line.split("\t")
            if len(parts) >= 2:
                items.append(Item(parts[0], parts[1], _iso(parts[2]) if len(parts) > 2 else None, where=parts[3] if len(parts) > 3 else ""))
        return sorted(items, key=lambda i: i.at or datetime.max)[:50]

    # ------------------------------------------------ calendar
    def add_event(self, title: str, start: datetime, end: datetime, notes: str = "") -> str:
        props = f"summary:{_q(title)}, start date:({_d(start)}), end date:({_d(end)})" + (f", description:{_q(notes)}" if notes else "")
        return self._run("Calendar", f'''tell application "Calendar"
  set cal to missing value
  repeat with c in calendars
    try
      if writable of c is true and name of c is not in {{"Birthdays", "Holidays", "Siri Suggestions", "Scheduled Reminders"}} then
        set cal to c
        exit repeat
      end if
    end try
  end repeat
  if cal is missing value then error "No calendar you can add events to."
  set e to make new event at end of events of cal with properties {{{props}}}
  return (uid of e) & tab & (name of cal)
end tell''')

    def delete_event(self, uid: str) -> None:
        self._run("Calendar", f'''tell application "Calendar"
  repeat with c in calendars
    try
      delete (every event of c whose uid is {_q(uid)})
    end try
  end repeat
end tell''')

    def move_event(self, uid: str, start: datetime, end: datetime) -> None:
        self._run("Calendar", f'''tell application "Calendar"
  repeat with c in calendars
    try
      set matches to (every event of c whose uid is {_q(uid)})
      repeat with e in matches
        set start date of e to {_d(start)}
        set end date of e to {_d(end)}
      end repeat
    end try
  end repeat
end tell''')

    def list_events(self, start: datetime, end: datetime, timeout: float = 40.0) -> List[Item]:
        out = self._run("Calendar", f'''set out to ""
set d1 to {_d(start)}
set d2 to {_d(end)}
tell application "Calendar"
  repeat with c in calendars
    try
      repeat with e in (every event of c whose start date < d2 and end date > d1)
        set out to out & (uid of e) & tab & (summary of e) & tab & ((start date of e) as «class isot» as string) & tab & ((end date of e) as «class isot» as string) & tab & ((allday event of e) as string) & tab & (name of c) & linefeed
      end repeat
    end try
  end repeat
end tell
return out''', timeout=timeout)
        items = []
        for line in out.splitlines():
            p = line.split("\t")
            if len(p) >= 4:
                items.append(Item(p[0], p[1], _iso(p[2]), _iso(p[3]), where=p[5] if len(p) > 5 else "", all_day=(len(p) > 4 and p[4] == "true")))
        return sorted(items, key=lambda i: i.at or datetime.max)

    # ------------------------------------------------ notes
    def add_note(self, title: str, body: str) -> str:
        import html

        html_body = f"<div><b>{html.escape(title)}</b></div>" + "".join(f"<div>{html.escape(line) or '<br>'}</div>" for line in body.splitlines())
        return self._run("Notes", f'tell application "Notes"\n  set n to make new note with properties {{name:{_q(title)}, body:{_q(html_body)}}}\n  return id of n\nend tell')

    def delete_note(self, nid: str) -> None:
        self._run("Notes", f'tell application "Notes" to delete (every note whose id is {_q(nid)})')

    def find_notes(self, query: str, limit: int = 8) -> List[Item]:
        out = self._run("Notes", f'''set out to ""
tell application "Notes"
  set found to (every note whose name contains {_q(query)} or plaintext contains {_q(query)})
  set n to 0
  repeat with x in found
    set n to n + 1
    if n > {limit} then exit repeat
    set out to out & (id of x) & tab & (name of x) & tab & ((modification date of x) as «class isot» as string) & linefeed
  end repeat
end tell
return out''', timeout=40)
        return [Item(p[0], p[1], _iso(p[2]) if len(p) > 2 else None) for p in (ln.split("\t") for ln in out.splitlines()) if len(p) >= 2]

    def open_app(self, app: str) -> None:
        subprocess.Popen(["open", "-a", app])


# ============================================================================ inside DropSort
class LocalBackend:
    name = "local"

    def __init__(self, store: Any) -> None:
        self.store = store
        with store._lock:
            store._conn.execute(
                "CREATE TABLE IF NOT EXISTS life_items (id INTEGER PRIMARY KEY AUTOINCREMENT, kind TEXT NOT NULL, title TEXT NOT NULL,"
                " at REAL, end_at REAL, notes TEXT NOT NULL DEFAULT '', done INTEGER NOT NULL DEFAULT 0, notified INTEGER NOT NULL DEFAULT 0,"
                " created REAL NOT NULL)"
            )
            store._conn.commit()

    def _add(self, kind: str, title: str, at: Optional[datetime], end: Optional[datetime], notes: str) -> str:
        with self.store._lock:
            cur = self.store._conn.execute(
                "INSERT INTO life_items (kind, title, at, end_at, notes, created) VALUES (?, ?, ?, ?, ?, ?)",
                (kind, title, at.timestamp() if at else None, end.timestamp() if end else None, notes, time.time()),
            )
            self.store._conn.commit()
            return str(cur.lastrowid)

    def _delete(self, iid: str) -> None:
        with self.store._lock:
            self.store._conn.execute("DELETE FROM life_items WHERE id = ?", (int(iid),))
            self.store._conn.commit()

    def _rows(self, kind: str, where: str = "", params: tuple = ()) -> List[Item]:
        with self.store._lock:
            rows = self.store._conn.execute(f"SELECT * FROM life_items WHERE kind = ? {where} ORDER BY COALESCE(at, 9e18)", (kind,) + params).fetchall()
        return [Item(str(r["id"]), r["title"], datetime.fromtimestamp(r["at"]) if r["at"] else None,
                     datetime.fromtimestamp(r["end_at"]) if r["end_at"] else None, r["notes"], "DropSort", bool(r["done"])) for r in rows]

    def add_reminder(self, title: str, due: Optional[datetime], notes: str = "") -> str:
        return self._add("reminder", title, due, None, notes)

    def delete_reminder(self, rid: str) -> None:
        self._delete(rid)

    def complete_reminder(self, query: str) -> Optional[str]:
        for it in self._rows("reminder", "AND done = 0"):
            if query.lower() in it.title.lower():
                with self.store._lock:
                    self.store._conn.execute("UPDATE life_items SET done = 1 WHERE id = ?", (int(it.id),))
                    self.store._conn.commit()
                return f"{it.id}\t{it.title}"
        return None

    def uncomplete_reminder(self, rid: str) -> None:
        with self.store._lock:
            self.store._conn.execute("UPDATE life_items SET done = 0 WHERE id = ?", (int(rid),))
            self.store._conn.commit()

    def list_reminders(self, start: Optional[datetime], end: Optional[datetime], timeout: float = 25.0) -> List[Item]:
        if start and end:
            return self._rows("reminder", "AND done = 0 AND at >= ? AND at < ?", (start.timestamp(), end.timestamp()))
        return self._rows("reminder", "AND done = 0")

    def add_event(self, title: str, start: datetime, end: datetime, notes: str = "") -> str:
        return self._add("event", title, start, end, notes) + "\tDropSort"

    def delete_event(self, uid: str) -> None:
        self._delete(uid)

    def move_event(self, uid: str, start: datetime, end: datetime) -> None:
        with self.store._lock:
            self.store._conn.execute(
                "UPDATE life_items SET at = ?, end_at = ? WHERE id = ?",
                (start.timestamp(), end.timestamp(), int(uid)),
            )
            self.store._conn.commit()

    def list_events(self, start: datetime, end: datetime, timeout: float = 40.0) -> List[Item]:
        return self._rows("event", "AND at < ? AND end_at > ?", (end.timestamp(), start.timestamp()))

    def add_note(self, title: str, body: str) -> str:
        return self._add("note", title, None, None, body)

    def delete_note(self, nid: str) -> None:
        self._delete(nid)

    def find_notes(self, query: str, limit: int = 8) -> List[Item]:
        q = query.lower()
        return [i for i in self._rows("note") if q in i.title.lower() or q in i.notes.lower()][:limit]

    def due_unnotified(self, now: datetime) -> List[Item]:
        """Reminders due now that DropSort hasn't shown yet (it marks them shown)."""
        with self.store._lock:
            rows = self.store._conn.execute(
                "SELECT * FROM life_items WHERE kind = 'reminder' AND done = 0 AND notified = 0 AND at IS NOT NULL AND at <= ?", (now.timestamp(),)
            ).fetchall()
            for r in rows:
                self.store._conn.execute("UPDATE life_items SET notified = 1 WHERE id = ?", (r["id"],))
            self.store._conn.commit()
        return [Item(str(r["id"]), r["title"], datetime.fromtimestamp(r["at"]), notes=r["notes"]) for r in rows]

    def open_app(self, app: str) -> None:
        pass


def get_backend(host: Any):
    """Apple's apps on a Mac (unless turned off); DropSort's own store otherwise. Tests never reach Apple's apps."""
    explicit = getattr(host, "life_backend", None)
    if explicit is not None:
        return explicit
    if os.environ.get("QT_QPA_PLATFORM") == "offscreen" or "pytest" in sys.modules:
        return LocalBackend(host.store)
    if sys.platform == "darwin" and bool(getattr(getattr(host, "config", None), "agent_use_apple_apps", True)):
        return AppleBackend()
    return LocalBackend(host.store)
