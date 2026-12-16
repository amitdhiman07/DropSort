"""SQLite persistence for DropSort move history, folder tracking, batch undo, and latest feed."""

from __future__ import annotations

import os

import re
import sqlite3
import threading
from dataclasses import dataclass
from datetime import datetime, timezone
from pathlib import Path
from typing import Dict, List, Optional, Tuple

from dropsort.platform_utils import get_app_data_dir


def build_fts_query(raw: str) -> str:
    """Convert arbitrary user search text into a safe SQLite FTS5 prefix-AND query."""
    tokens = [t for t in re.findall(r"[^\W_]+", (raw or "").strip(), flags=re.UNICODE) if t]
    if not tokens:
        return ""
    return " ".join(f'"{tok}"*' for tok in tokens[:8])


def extract_search_snippet(content: str, query: str, max_len: int = 108) -> str:
    """Return a readable excerpt centered on the first matching query token."""
    clean = " ".join((content or "").split())
    if not clean:
        return ""
    tokens = [t.lower() for t in re.findall(r"[^\W_]+", (query or "").strip(), flags=re.UNICODE) if len(t) >= 2]
    if not tokens:
        return ""
    low = clean.lower()
    hit_pos = -1
    for tok in tokens:
        pos = low.find(tok)
        if pos >= 0 and (hit_pos < 0 or pos < hit_pos):
            hit_pos = pos
    if hit_pos < 0:
        return ""
    half = max_len // 2
    start = max(0, hit_pos - half)
    end = min(len(clean), start + max_len)
    if end - start < max_len and start > 0:
        start = max(0, end - max_len)
    excerpt = clean[start:end].strip()
    if start > 0:
        excerpt = "…" + excerpt
    if end < len(clean):
        excerpt = excerpt + "…"
    return excerpt


@dataclass
class MoveRecord:
    """Represents a single organized file entry."""

    id: int
    filename: str
    original_path: str
    dest_path: str
    source_root: str
    category: str
    subcategory: Optional[str]
    method: str
    confidence: float
    reason: str
    file_size: int
    file_hash: str
    created_at: str
    undone: bool
    batch_id: str = ""
    content_snippet: str = ""
    favorite: bool = False
    file_missing: bool = False


class HistoryStore:
    """Thread-safe SQLite store powering Latest feed, History timeline, and single/batch Undo."""

    def __init__(self, db_path: Optional[Path] = None) -> None:
        self.db_path = db_path or (get_app_data_dir() / "dropsort_history.db")
        self.db_path.parent.mkdir(parents=True, exist_ok=True)
        self._lock = threading.Lock()
        self._fts_enabled = False
        self._closed = False
        self._conn = sqlite3.connect(str(self.db_path), check_same_thread=False)
        self._conn.row_factory = sqlite3.Row
        self._init_schema()

    def _init_schema(self) -> None:
        with self._lock:
            self._conn.execute(
                """
                CREATE TABLE IF NOT EXISTS move_history (
                    id INTEGER PRIMARY KEY AUTOINCREMENT,
                    filename TEXT NOT NULL,
                    original_path TEXT NOT NULL,
                    dest_path TEXT NOT NULL,
                    source_root TEXT NOT NULL DEFAULT '',
                    category TEXT NOT NULL,
                    subcategory TEXT,
                    method TEXT NOT NULL,
                    confidence REAL NOT NULL,
                    reason TEXT NOT NULL,
                    file_size INTEGER NOT NULL,
                    file_hash TEXT NOT NULL,
                    created_at TEXT NOT NULL,
                    undone INTEGER NOT NULL DEFAULT 0,
                    batch_id TEXT NOT NULL DEFAULT ''
                )
                """
            )
            cols = {
                str(r["name"])
                for r in self._conn.execute("PRAGMA table_info(move_history)").fetchall()
            }
            if "source_root" not in cols:
                self._conn.execute(
                    "ALTER TABLE move_history ADD COLUMN source_root TEXT NOT NULL DEFAULT ''"
                )
            if "batch_id" not in cols:
                self._conn.execute(
                    "ALTER TABLE move_history ADD COLUMN batch_id TEXT NOT NULL DEFAULT ''"
                )
            if "favorite" not in cols:
                self._conn.execute(
                    "ALTER TABLE move_history ADD COLUMN favorite INTEGER NOT NULL DEFAULT 0"
                )
            if "file_missing" not in cols:
                self._conn.execute(
                    "ALTER TABLE move_history ADD COLUMN file_missing INTEGER NOT NULL DEFAULT 0"
                )
            self._conn.execute(
                "CREATE INDEX IF NOT EXISTS idx_history_created ON move_history(id DESC)"
            )
            self._conn.execute(
                "CREATE INDEX IF NOT EXISTS idx_history_category ON move_history(category)"
            )
            self._conn.execute(
                "CREATE INDEX IF NOT EXISTS idx_history_source_root ON move_history(source_root)"
            )
            self._conn.execute(
                "CREATE INDEX IF NOT EXISTS idx_history_batch ON move_history(batch_id)"
            )
            self._conn.execute(
                """
                CREATE TABLE IF NOT EXISTS file_content_index (
                    record_id INTEGER PRIMARY KEY,
                    filename TEXT NOT NULL,
                    content_text TEXT NOT NULL DEFAULT ''
                )
                """
            )
            try:
                self._conn.execute(
                    "CREATE VIRTUAL TABLE IF NOT EXISTS file_content_fts "
                    "USING fts5(record_id UNINDEXED, filename, content_text, tokenize='unicode61')"
                )
                self._fts_enabled = True
            except sqlite3.OperationalError:
                self._fts_enabled = False
            self._conn.execute(
                """
                CREATE TABLE IF NOT EXISTS ai_classification_cache (
                    file_hash TEXT NOT NULL,
                    model_name TEXT NOT NULL,
                    cache_mode TEXT NOT NULL,
                    result_json TEXT NOT NULL,
                    updated_at TEXT NOT NULL,
                    PRIMARY KEY (file_hash, model_name, cache_mode)
                )
                """
            )
            self._conn.commit()

    def _upsert_content_index_locked(self, record_id: int, filename: str, content_text: str) -> None:
        normalized = " ".join((content_text or "").split())[:6000]
        self._conn.execute(
            """
            INSERT INTO file_content_index (record_id, filename, content_text)
            VALUES (?, ?, ?)
            ON CONFLICT(record_id) DO UPDATE SET
                filename = excluded.filename,
                content_text = excluded.content_text
            """,
            (record_id, filename, normalized),
        )
        if self._fts_enabled:
            self._conn.execute("DELETE FROM file_content_fts WHERE record_id = ?", (record_id,))
            if normalized or filename:
                self._conn.execute(
                    "INSERT INTO file_content_fts (record_id, filename, content_text) VALUES (?, ?, ?)",
                    (record_id, filename, normalized),
                )

    def index_record_content(self, record_id: int, filename: str, content_text: str) -> None:
        """Store or refresh extracted file content text in the local FTS index."""
        with self._lock:
            if self._closed:
                return
            self._upsert_content_index_locked(record_id, filename, content_text)
            self._conn.commit()

    def get_unindexed_records(self, limit: int = 120) -> List[MoveRecord]:
        """Return active move records not yet added to the local content index."""
        with self._lock:
            if self._closed:
                return []
            rows = self._conn.execute(
                """
                SELECT m.* FROM move_history m
                LEFT JOIN file_content_index c ON c.record_id = m.id
                WHERE m.undone = 0 AND c.record_id IS NULL
                ORDER BY m.id DESC
                LIMIT ?
                """,
                (limit,),
            ).fetchall()
        return [self._row_to_record(r) for r in rows]

    def get_content_index_count(self) -> int:
        with self._lock:
            row = self._conn.execute(
                "SELECT COUNT(*) AS cnt FROM file_content_index WHERE content_text != ''"
            ).fetchone()
        return int(row["cnt"]) if row else 0

    def record_move(
        self,
        filename: str,
        original_path: Path,
        dest_path: Path,
        category: str,
        subcategory: Optional[str],
        method: str,
        confidence: float,
        reason: str,
        file_size: int,
        file_hash: str,
        source_root: Optional[Path] = None,
        batch_id: str = "",
        content_text: str = "",
    ) -> MoveRecord:
        now_iso = datetime.now(timezone.utc).isoformat()
        root_str = str(source_root or original_path.parent)
        with self._lock:
            # Repeated move to identical dest_path supersedes stale active record so counts/storage never double-count
            self._conn.execute(
                "UPDATE move_history SET undone = 1 WHERE undone = 0 AND dest_path = ?",
                (str(dest_path),),
            )
            cursor = self._conn.execute(
                """
                INSERT INTO move_history (
                    filename, original_path, dest_path, source_root, category, subcategory,
                    method, confidence, reason, file_size, file_hash, created_at, undone, batch_id
                ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, 0, ?)
                """,
                (
                    filename,
                    str(original_path),
                    str(dest_path),
                    root_str,
                    category,
                    subcategory,
                    method,
                    confidence,
                    reason,
                    file_size,
                    file_hash,
                    now_iso,
                    batch_id,
                ),
            )
            row_id = int(cursor.lastrowid)
            if content_text:
                self._upsert_content_index_locked(row_id, filename, content_text)
            self._conn.commit()
        return MoveRecord(
            id=row_id,
            filename=filename,
            original_path=str(original_path),
            dest_path=str(dest_path),
            source_root=root_str,
            category=category,
            subcategory=subcategory,
            method=method,
            confidence=confidence,
            reason=reason,
            file_size=file_size,
            file_hash=file_hash,
            created_at=now_iso,
            undone=False,
            batch_id=batch_id,
        )

    @staticmethod
    def _row_to_record(row: sqlite3.Row) -> MoveRecord:
        keys = set(row.keys())
        orig_str = str(row["original_path"])
        raw_root = str(row["source_root"]) if "source_root" in keys else ""
        root_str = raw_root or str(Path(orig_str).parent)
        batch_id = str(row["batch_id"]) if "batch_id" in keys else ""
        return MoveRecord(
            id=int(row["id"]),
            filename=str(row["filename"]),
            original_path=orig_str,
            dest_path=str(row["dest_path"]),
            source_root=root_str,
            category=str(row["category"]),
            subcategory=row["subcategory"],
            method=str(row["method"]),
            confidence=float(row["confidence"]),
            reason=str(row["reason"]),
            file_size=int(row["file_size"]),
            file_hash=str(row["file_hash"]),
            created_at=str(row["created_at"]),
            undone=bool(row["undone"]),
            batch_id=batch_id,
            favorite=bool(row["favorite"]) if "favorite" in keys else False,
            file_missing=bool(row["file_missing"]) if "file_missing" in keys else False,
        )

    def get_latest(
        self,
        limit: int = 100,
        search: str = "",
        category: str = "",
        include_undone: bool = False,
        source_root: str = "",
        status: str = "",
        method: str = "",
        favorites_only: bool = False,
    ) -> List[MoveRecord]:
        """Return most recently organized items first."""
        clauses = []
        params: List[object] = []

        if status == "sorted":
            clauses.append("undone = 0")
        elif status == "restored":
            clauses.append("undone = 1")
        elif status == "all" or include_undone:
            pass
        else:
            clauses.append("undone = 0")

        if category and category != "All":
            clauses.append("category = ?")
            params.append(category)

        if method and method != "All":
            clauses.append("method = ?")
            params.append(method)

        if favorites_only:
            clauses.append("favorite = 1")

        if source_root and source_root != "All":
            clauses.append("(source_root = ? OR original_path LIKE ?)")
            params.extend([source_root, f"{source_root}%"])

        query_text = search.strip()
        if query_text:
            like = f"%{query_text}%"
            fts_query = build_fts_query(query_text)
            if self._fts_enabled and fts_query:
                clauses.append(
                    "(filename LIKE ? OR category LIKE ? OR COALESCE(subcategory, '') LIKE ? "
                    "OR reason LIKE ? OR source_root LIKE ? "
                    "OR id IN (SELECT record_id FROM file_content_fts WHERE file_content_fts MATCH ?))"
                )
                params.extend([like, like, like, like, like, fts_query])
            else:
                clauses.append(
                    "(filename LIKE ? OR category LIKE ? OR COALESCE(subcategory, '') LIKE ? "
                    "OR reason LIKE ? OR source_root LIKE ? "
                    "OR id IN (SELECT record_id FROM file_content_index WHERE content_text LIKE ?))"
                )
                params.extend([like, like, like, like, like, like])

        where_sql = f"WHERE {' AND '.join(clauses)}" if clauses else ""
        sql = f"SELECT * FROM move_history {where_sql} ORDER BY id DESC LIMIT ?"
        params.append(limit)

        with self._lock:
            rows = self._conn.execute(sql, tuple(params)).fetchall()
            snippets_by_id: Dict[int, str] = {}
            if query_text and rows:
                ids = [int(r["id"]) for r in rows]
                placeholders = ",".join("?" for _ in ids)
                c_rows = self._conn.execute(
                    f"SELECT record_id, content_text FROM file_content_index WHERE record_id IN ({placeholders}) AND content_text != ''",
                    tuple(ids),
                ).fetchall()
                for cr in c_rows:
                    snip = extract_search_snippet(str(cr["content_text"]), query_text)
                    if snip:
                        snippets_by_id[int(cr["record_id"])] = snip

        records: List[MoveRecord] = []
        for r in rows:
            rec = self._row_to_record(r)
            rec.content_snippet = snippets_by_id.get(rec.id, "")
            records.append(rec)
        return records

    def get_record(self, record_id: int) -> Optional[MoveRecord]:
        with self._lock:
            row = self._conn.execute(
                "SELECT * FROM move_history WHERE id = ?", (record_id,)
            ).fetchone()
        return self._row_to_record(row) if row else None

    def get_last_undoable(self) -> Optional[MoveRecord]:
        with self._lock:
            row = self._conn.execute(
                "SELECT * FROM move_history WHERE undone = 0 ORDER BY id DESC LIMIT 1"
            ).fetchone()
        return self._row_to_record(row) if row else None

    def get_batch_records(self, batch_id: str) -> List[MoveRecord]:
        if not batch_id:
            return []
        with self._lock:
            rows = self._conn.execute(
                "SELECT * FROM move_history WHERE batch_id = ? AND undone = 0 ORDER BY id DESC",
                (batch_id,),
            ).fetchall()
        return [self._row_to_record(r) for r in rows]

    def get_last_action(self) -> List[MoveRecord]:
        """Records of the most recent action, newest first: the whole batch if the last
        move was part of one (an Organize run), otherwise that single auto-sorted file."""
        last = self.get_last_undoable()
        if last is None:
            return []
        if last.batch_id:
            return self.get_batch_records(last.batch_id) or [last]
        return [last]

    def get_undoable_records_under(self, folder: Path) -> List[MoveRecord]:
        """Every not-yet-undone move whose file originally lived in ``folder`` (or below it),
        newest first, so restoring in this order unwinds history correctly."""
        base = os.path.normcase(os.path.normpath(str(Path(folder).expanduser())))
        with self._lock:
            rows = self._conn.execute(
                "SELECT * FROM move_history WHERE undone = 0 ORDER BY id DESC"
            ).fetchall()
        out: List[MoveRecord] = []
        for row in rows:
            rec = self._row_to_record(row)
            orig = os.path.normcase(os.path.normpath(rec.original_path))
            if orig.startswith(base + os.sep):
                out.append(rec)
        return out

    def get_last_undoable_batch(self) -> Tuple[str, List[MoveRecord]]:
        """Return (batch_id, records) for the most recent non-undone batch."""
        with self._lock:
            row = self._conn.execute(
                "SELECT batch_id FROM move_history WHERE undone = 0 AND batch_id != '' ORDER BY id DESC LIMIT 1"
            ).fetchone()
        if not row:
            return "", []
        bid = str(row["batch_id"])
        return bid, self.get_batch_records(bid)

    def mark_undone(self, record_id: int) -> None:
        with self._lock:
            self._conn.execute(
                "UPDATE move_history SET undone = 1 WHERE id = ?", (record_id,)
            )
            self._conn.commit()

    def toggle_favorite(self, record_id: int) -> bool:
        """Toggle pinned/favorite state for a history record and return new state."""
        with self._lock:
            row = self._conn.execute(
                "SELECT favorite FROM move_history WHERE id = ?", (record_id,)
            ).fetchone()
            if not row:
                return False
            new_val = 0 if int(row["favorite"]) else 1
            self._conn.execute(
                "UPDATE move_history SET favorite = ? WHERE id = ?", (new_val, record_id)
            )
            self._conn.commit()
            return bool(new_val)

    def mark_file_missing(self, record_id: int, missing: bool = True) -> None:
        with self._lock:
            self._conn.execute(
                "UPDATE move_history SET file_missing = ? WHERE id = ?",
                (1 if missing else 0, record_id),
            )
            self._conn.commit()

    def reconcile_missing_files(self, limit: int = 250) -> Tuple[int, int]:
        """Verify active moved files on disk and flag missing/externally moved records."""
        with self._lock:
            if self._closed:
                return 0, 0
            rows = self._conn.execute(
                "SELECT id, dest_path, file_missing FROM move_history WHERE undone = 0 ORDER BY id DESC LIMIT ?",
                (limit,),
            ).fetchall()
            missing_cnt = 0
            changed = False
            for r in rows:
                exists = Path(str(r["dest_path"])).exists()
                new_flag = 0 if exists else 1
                if new_flag:
                    missing_cnt += 1
                if int(r["file_missing"]) != new_flag:
                    self._conn.execute(
                        "UPDATE move_history SET file_missing = ? WHERE id = ?",
                        (new_flag, int(r["id"])),
                    )
                    changed = True
            if changed:
                self._conn.commit()
            return len(rows), missing_cnt

    def get_last_sorted_timestamp(self, source_root: str = "") -> Optional[str]:
        """Return ISO timestamp of most recent non-undone move."""
        with self._lock:
            if self._closed:
                return None
            if source_root and source_root != "All":
                row = self._conn.execute(
                    "SELECT created_at FROM move_history WHERE undone = 0 AND (source_root = ? OR original_path LIKE ?) ORDER BY id DESC LIMIT 1",
                    (source_root, f"{source_root}%"),
                ).fetchone()
            else:
                row = self._conn.execute(
                    "SELECT created_at FROM move_history WHERE undone = 0 ORDER BY id DESC LIMIT 1"
                ).fetchone()
            return str(row["created_at"]) if row else None

    def update_record_destination(
        self,
        record_id: int,
        new_filename: str,
        new_dest_path: Path,
        new_category: str,
        new_subcategory: Optional[str],
        new_reason: str,
    ) -> None:
        with self._lock:
            self._conn.execute(
                """
                UPDATE move_history
                SET filename = ?, dest_path = ?, category = ?, subcategory = ?, reason = ?
                WHERE id = ?
                """,
                (
                    new_filename,
                    str(new_dest_path),
                    new_category,
                    new_subcategory,
                    new_reason,
                    record_id,
                ),
            )
            row = self._conn.execute(
                "SELECT content_text FROM file_content_index WHERE record_id = ?", (record_id,)
            ).fetchone()
            if row is not None:
                self._upsert_content_index_locked(record_id, new_filename, str(row["content_text"]))
            self._conn.commit()

    def get_category_counts(self, source_root: str = "") -> Dict[str, int]:
        clauses = ["undone = 0"]
        params: List[object] = []
        if source_root and source_root != "All":
            clauses.append("source_root = ?")
            params.append(source_root)
        where_sql = f"WHERE {' AND '.join(clauses)}"
        with self._lock:
            rows = self._conn.execute(
                f"SELECT category, COUNT(*) AS cnt FROM move_history {where_sql} GROUP BY category ORDER BY cnt DESC",
                tuple(params),
            ).fetchall()
        return {str(r["category"]): int(r["cnt"]) for r in rows}

    def get_folder_counts(self) -> Dict[str, int]:
        with self._lock:
            rows = self._conn.execute(
                "SELECT source_root, COUNT(*) AS cnt FROM move_history WHERE undone = 0 GROUP BY source_root ORDER BY cnt DESC"
            ).fetchall()
        return {str(r["source_root"]): int(r["cnt"]) for r in rows}

    def get_total_count(self, include_undone: bool = False) -> int:
        where_sql = "" if include_undone else "WHERE undone = 0"
        with self._lock:
            row = self._conn.execute(
                f"SELECT COUNT(*) AS cnt FROM move_history {where_sql}"
            ).fetchone()
        return int(row["cnt"]) if row else 0

    def get_analytics_summary(self, source_root: str = "", days: int = 14) -> Dict[str, object]:
        """Compute detailed category, storage, PDF topic, method, folder, and daily analytics."""
        from datetime import timedelta

        clauses = ["undone = 0"]
        all_clauses: List[str] = []
        params: List[object] = []
        if source_root and source_root != "All":
            clauses.append("(source_root = ? OR original_path LIKE ?)")
            all_clauses.append("(source_root = ? OR original_path LIKE ?)")
            params.extend([source_root, f"{source_root}%"])

        where_active = f"WHERE {' AND '.join(clauses)}"
        where_all = f"WHERE {' AND '.join(all_clauses)}" if all_clauses else ""

        with self._lock:
            totals_row = self._conn.execute(
                f"""
                SELECT
                    COUNT(*) AS total_sorted,
                    COALESCE(SUM(CASE WHEN COALESCE(file_missing, 0) = 0 THEN file_size ELSE 0 END), 0) AS total_bytes,
                    COALESCE(AVG(confidence), 0.0) AS avg_conf
                FROM move_history
                {where_active}
                """,
                tuple(params),
            ).fetchone()

            restored_row = self._conn.execute(
                f"SELECT COUNT(*) AS cnt FROM move_history {where_all} {'AND' if where_all else 'WHERE'} undone = 1",
                tuple(params),
            ).fetchone()

            cat_rows = self._conn.execute(
                f"""
                SELECT category, COUNT(*) AS cnt, COALESCE(SUM(file_size), 0) AS bytes_sum
                FROM move_history {where_active}
                GROUP BY category
                ORDER BY cnt DESC, bytes_sum DESC
                """,
                tuple(params),
            ).fetchall()

            pdf_rows = self._conn.execute(
                f"""
                SELECT COALESCE(subcategory, 'General') AS subcat, COUNT(*) AS cnt, COALESCE(SUM(file_size), 0) AS bytes_sum
                FROM move_history {where_active} AND category = 'PDFs'
                GROUP BY subcat
                ORDER BY cnt DESC, bytes_sum DESC
                """,
                tuple(params),
            ).fetchall()

            method_rows = self._conn.execute(
                f"""
                SELECT method, COUNT(*) AS cnt
                FROM move_history {where_active}
                GROUP BY method
                ORDER BY cnt DESC
                """,
                tuple(params),
            ).fetchall()

            folder_rows = self._conn.execute(
                f"""
                SELECT source_root, COUNT(*) AS cnt, COALESCE(SUM(file_size), 0) AS bytes_sum
                FROM move_history {where_active}
                GROUP BY source_root
                ORDER BY cnt DESC
                """,
                tuple(params),
            ).fetchall()

            large_rows = self._conn.execute(
                f"""
                SELECT filename, category, subcategory, file_size, dest_path
                FROM move_history {where_active}
                ORDER BY file_size DESC, id DESC
                LIMIT 6
                """,
                tuple(params),
            ).fetchall()

            recent_ts_rows = self._conn.execute(
                f"SELECT created_at, file_size FROM move_history {where_active} ORDER BY id DESC LIMIT 2000",
                tuple(params),
            ).fetchall()

        today = datetime.now().astimezone().date()
        start_day = today - timedelta(days=max(1, days) - 1)
        day_buckets: Dict[str, Tuple[int, int]] = {}
        for i in range(max(1, days)):
            d = start_day + timedelta(days=i)
            day_buckets[d.isoformat()] = (0, 0)

        for r in recent_ts_rows:
            try:
                dt = datetime.fromisoformat(str(r["created_at"]))
                if dt.tzinfo is None:
                    dt = dt.replace(tzinfo=timezone.utc)
                local_key = dt.astimezone().date().isoformat()
                if local_key in day_buckets:
                    c, b = day_buckets[local_key]
                    day_buckets[local_key] = (c + 1, b + int(r["file_size"]))
            except Exception:
                pass

        daily_series = []
        for i in range(max(1, days)):
            d = start_day + timedelta(days=i)
            c, b = day_buckets[d.isoformat()]
            daily_series.append((d.strftime("%b %d"), c, b))

        return {
            "total_sorted": int(totals_row["total_sorted"]) if totals_row else 0,
            "total_bytes": int(totals_row["total_bytes"]) if totals_row else 0,
            "avg_confidence": float(totals_row["avg_conf"]) if totals_row else 0.0,
            "total_restored": int(restored_row["cnt"]) if restored_row else 0,
            "by_category": [(str(r["category"]), int(r["cnt"]), int(r["bytes_sum"])) for r in cat_rows],
            "by_pdf_subcategory": [(str(r["subcat"]), int(r["cnt"]), int(r["bytes_sum"])) for r in pdf_rows],
            "by_method": [(str(r["method"]), int(r["cnt"])) for r in method_rows],
            "by_folder": [(str(r["source_root"]), int(r["cnt"]), int(r["bytes_sum"])) for r in folder_rows],
            "largest_files": [
                (
                    str(r["filename"]),
                    f"{r['category']} / {r['subcategory']}" if r["subcategory"] else str(r["category"]),
                    int(r["file_size"]),
                    str(r["dest_path"]),
                )
                for r in large_rows
            ],
            "daily_series": daily_series,
        }

    def get_duplicate_groups(self, source_root: str = "") -> List[List[MoveRecord]]:
        """Return groups of active MoveRecords sharing identical non-empty SHA-256 hashes."""
        clauses = ["undone = 0", "file_hash != ''"]
        params: List[object] = []
        if source_root and source_root != "All":
            clauses.append("(source_root = ? OR original_path LIKE ?)")
            params.extend([source_root, f"{source_root}%"])
        where_sql = f"WHERE {' AND '.join(clauses)}"
        with self._lock:
            if self._closed:
                return []
            hash_rows = self._conn.execute(
                f"""
                SELECT file_hash, COUNT(*) AS cnt
                FROM move_history {where_sql}
                GROUP BY file_hash
                HAVING cnt > 1
                ORDER BY MAX(file_size) DESC
                """,
                tuple(params),
            ).fetchall()
            groups: List[List[MoveRecord]] = []
            for hr in hash_rows:
                h = str(hr["file_hash"])
                rec_rows = self._conn.execute(
                    f"SELECT * FROM move_history {where_sql} AND file_hash = ? ORDER BY id DESC",
                    tuple(params) + (h,),
                ).fetchall()
                if len(rec_rows) > 1:
                    groups.append([self._row_to_record(r) for r in rec_rows])
            return groups

    def prune_old_history(self, keep_last: int = 5000) -> int:
        """Delete oldest records beyond keep_last to keep SQLite compact."""
        with self._lock:
            cur = self._conn.execute(
                "DELETE FROM move_history WHERE id NOT IN (SELECT id FROM move_history ORDER BY id DESC LIMIT ?)",
                (keep_last,),
            )
            self._conn.commit()
            return int(cur.rowcount or 0)

    def get_cached_ai_decision(
        self,
        file_hash: str,
        model_name: str,
        cache_mode: str = "nested",
    ) -> Optional[str]:
        """Return cached AI JSON classification payload for (file_hash, model_name, cache_mode)."""
        if not file_hash:
            return None
        with self._lock:
            if self._closed:
                return None
            row = self._conn.execute(
                """
                SELECT result_json FROM ai_classification_cache
                WHERE file_hash = ? AND model_name = ? AND cache_mode = ?
                """,
                (file_hash, model_name, cache_mode),
            ).fetchone()
        return str(row["result_json"]) if row else None

    def save_cached_ai_decision(
        self,
        file_hash: str,
        model_name: str,
        cache_mode: str,
        result_json: str,
    ) -> None:
        """Persist AI JSON classification payload in SQLite to avoid redundant Ollama calls."""
        if not file_hash or not result_json:
            return
        now_iso = datetime.now(timezone.utc).isoformat()
        with self._lock:
            if self._closed:
                return
            self._conn.execute(
                """
                INSERT INTO ai_classification_cache (file_hash, model_name, cache_mode, result_json, updated_at)
                VALUES (?, ?, ?, ?, ?)
                ON CONFLICT(file_hash, model_name, cache_mode) DO UPDATE SET
                    result_json = excluded.result_json,
                    updated_at = excluded.updated_at
                """,
                (file_hash, model_name, cache_mode, result_json, now_iso),
            )
            self._conn.commit()

    def close(self) -> None:
        with self._lock:
            if not self._closed:
                self._closed = True
                self._conn.close()
