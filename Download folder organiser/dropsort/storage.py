"""SQLite persistence for DropSort move history, folder tracking, batch undo, and latest feed."""

from __future__ import annotations

import csv
import json
import os
import re
import sqlite3
import threading
import time
from dataclasses import dataclass
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import Dict, List, Optional, Tuple

from dropsort.platform_utils import batch_path_sizes, get_app_data_dir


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
    operation_type: str = "move"
    restored_at: str = ""
    restored_path: str = ""
    restore_status: str = ""
    restore_error: str = ""
    previous_operation_id: Optional[int] = None
    execution_mode: str = "automatic"
    rule_name: str = ""
    ai_decision: str = ""
    ai_response_ms: int = 0
    ocr_used: bool = False
    terminal_status: str = "success"
    error_code: str = ""
    error_detail: str = ""
    ai_tags: str = ""

    @property
    def tag_list(self) -> List[str]:
        return [t.strip() for t in (self.ai_tags or "").split(",") if t.strip()]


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
            for col_name, col_def in (
                ("operation_type", "TEXT NOT NULL DEFAULT 'move'"),
                ("restored_at", "TEXT NOT NULL DEFAULT ''"),
                ("restored_path", "TEXT NOT NULL DEFAULT ''"),
                ("restore_status", "TEXT NOT NULL DEFAULT ''"),
                ("restore_error", "TEXT NOT NULL DEFAULT ''"),
                ("previous_operation_id", "INTEGER"),
                ("execution_mode", "TEXT NOT NULL DEFAULT 'automatic'"),
                ("rule_name", "TEXT NOT NULL DEFAULT ''"),
                ("ai_decision", "TEXT NOT NULL DEFAULT ''"),
                ("ai_response_ms", "INTEGER NOT NULL DEFAULT 0"),
                ("ocr_used", "INTEGER NOT NULL DEFAULT 0"),
                ("terminal_status", "TEXT NOT NULL DEFAULT 'success'"),
                ("error_code", "TEXT NOT NULL DEFAULT ''"),
                ("error_detail", "TEXT NOT NULL DEFAULT ''"),
                ("ai_tags", "TEXT NOT NULL DEFAULT ''"),
            ):
                if col_name not in cols:
                    self._conn.execute(f"ALTER TABLE move_history ADD COLUMN {col_name} {col_def}")
            self._conn.execute(
                """
                CREATE TABLE IF NOT EXISTS report_history (
                    id INTEGER PRIMARY KEY AUTOINCREMENT,
                    template TEXT NOT NULL,
                    title TEXT NOT NULL,
                    period_label TEXT NOT NULL DEFAULT '',
                    folder_scope TEXT NOT NULL DEFAULT 'All folders',
                    fmt TEXT NOT NULL,
                    output_path TEXT NOT NULL,
                    include_paths INTEGER NOT NULL DEFAULT 0,
                    created_at TEXT NOT NULL
                )
                """
            )
            self._conn.execute(
                """
                CREATE TABLE IF NOT EXISTS batch_operations (
                    batch_id TEXT PRIMARY KEY,
                    operation_type TEXT NOT NULL DEFAULT 'move',
                    trigger_type TEXT NOT NULL DEFAULT 'manual',
                    status TEXT NOT NULL DEFAULT 'completed',
                    source_scope TEXT NOT NULL DEFAULT '',
                    dest_scope TEXT NOT NULL DEFAULT '',
                    total_count INTEGER NOT NULL DEFAULT 0,
                    success_count INTEGER NOT NULL DEFAULT 0,
                    failed_count INTEGER NOT NULL DEFAULT 0,
                    restored_count INTEGER NOT NULL DEFAULT 0,
                    total_bytes INTEGER NOT NULL DEFAULT 0,
                    created_at TEXT NOT NULL,
                    completed_at TEXT NOT NULL DEFAULT '',
                    created_folders_json TEXT NOT NULL DEFAULT '[]',
                    linked_reversal_ids TEXT NOT NULL DEFAULT '[]'
                )
                """
            )
            self._conn.execute(
                """
                CREATE TABLE IF NOT EXISTS restoration_protections (
                    id INTEGER PRIMARY KEY AUTOINCREMENT,
                    file_path TEXT NOT NULL UNIQUE,
                    filename TEXT NOT NULL DEFAULT '',
                    mode TEXT NOT NULL DEFAULT 'until_manual',
                    expires_at REAL,
                    batch_id TEXT NOT NULL DEFAULT '',
                    created_at TEXT NOT NULL
                )
                """
            )
            self._conn.execute(
                """
                CREATE TABLE IF NOT EXISTS recovery_journal (
                    id INTEGER PRIMARY KEY AUTOINCREMENT,
                    batch_id TEXT NOT NULL,
                    record_id INTEGER NOT NULL,
                    action TEXT NOT NULL,
                    source_path TEXT NOT NULL,
                    target_path TEXT NOT NULL,
                    status TEXT NOT NULL DEFAULT 'in_progress',
                    actual_path TEXT NOT NULL DEFAULT '',
                    error_msg TEXT NOT NULL DEFAULT '',
                    created_at TEXT NOT NULL,
                    updated_at TEXT NOT NULL
                )
                """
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

    def clear_content_index(self) -> int:
        """Delete all persistently indexed document text while keeping files and move history intact (SVAL-20)."""
        with self._lock:
            if self._closed:
                return 0
            cnt_row = self._conn.execute("SELECT COUNT(*) AS cnt FROM file_content_index").fetchone()
            removed = int(cnt_row["cnt"]) if cnt_row else 0
            self._conn.execute("DELETE FROM file_content_index")
            if self._fts_enabled:
                self._conn.execute("DELETE FROM file_content_fts")
            self._conn.commit()
            return removed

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
        operation_type: str = "move",
        previous_operation_id: Optional[int] = None,
        execution_mode: str = "automatic",
        rule_name: str = "",
        ai_decision: str = "",
        ai_response_ms: int = 0,
        ocr_used: bool = False,
        terminal_status: str = "success",
        error_code: str = "",
        error_detail: str = "",
        ai_tags: str = "",
        ai_summary: str = "",
    ) -> MoveRecord:
        now_iso = datetime.now(timezone.utc).isoformat()
        root_str = str(source_root or original_path.parent)
        clean_tags = ", ".join(dict.fromkeys(t.strip().lower() for t in (ai_tags or "").split(",") if t.strip()))[:240]
        index_parts: List[str] = []
        if content_text and content_text.strip():
            index_parts.append(content_text.strip())
        if ai_summary and ai_summary.strip() and ai_summary.strip() not in (content_text or ""):
            index_parts.append(f"Summary: {ai_summary.strip()}")
        if clean_tags and (content_text or ai_summary):
            index_parts.append(f"Tags: {clean_tags.replace(',', ' ')}")
        index_payload = " ".join(index_parts).strip()
        with self._lock:
            # Repeated move to identical dest_path supersedes stale active record so counts/storage never double-count
            self._conn.execute(
                "UPDATE move_history SET undone = 1, restore_status = 'superseded' WHERE undone = 0 AND dest_path = ?",
                (str(dest_path),),
            )
            cursor = self._conn.execute(
                """
                INSERT INTO move_history (
                    filename, original_path, dest_path, source_root, category, subcategory,
                    method, confidence, reason, file_size, file_hash, created_at, undone, batch_id,
                    operation_type, previous_operation_id, execution_mode, rule_name,
                    ai_decision, ai_response_ms, ocr_used, terminal_status, error_code, error_detail, ai_tags
                ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, 0, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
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
                    operation_type,
                    previous_operation_id,
                    execution_mode,
                    rule_name,
                    ai_decision,
                    ai_response_ms,
                    1 if ocr_used else 0,
                    terminal_status,
                    error_code,
                    error_detail,
                    clean_tags,
                ),
            )
            row_id = int(cursor.lastrowid)
            if index_payload:
                self._upsert_content_index_locked(row_id, filename, index_payload)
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
            operation_type=operation_type,
            previous_operation_id=previous_operation_id,
            execution_mode=execution_mode,
            rule_name=rule_name,
            ai_decision=ai_decision,
            ai_response_ms=ai_response_ms,
            ocr_used=ocr_used,
            terminal_status=terminal_status,
            error_code=error_code,
            error_detail=error_detail,
            ai_tags=clean_tags,
        )

    def record_failed_operation(
        self,
        filename: str,
        original_path: Path,
        error_code: str,
        error_detail: str,
        source_root: Optional[Path] = None,
        batch_id: str = "",
        execution_mode: str = "automatic",
        category: str = "",
        method: str = "",
    ) -> MoveRecord:
        """Persist a terminal failure without counting it as a successful organization event."""
        now_iso = datetime.now(timezone.utc).isoformat()
        root_str = str(source_root or original_path.parent)
        try:
            fsize = int(original_path.stat().st_size) if original_path.exists() else 0
        except OSError:
            fsize = 0
        with self._lock:
            cursor = self._conn.execute(
                """
                INSERT INTO move_history (
                    filename, original_path, dest_path, source_root, category, subcategory,
                    method, confidence, reason, file_size, file_hash, created_at, undone, batch_id,
                    operation_type, execution_mode, terminal_status, error_code, error_detail, restore_status
                ) VALUES (?, ?, ?, ?, ?, NULL, ?, 0.0, ?, ?, '', ?, 0, ?, 'move', ?, 'failed', ?, ?, 'error')
                """,
                (
                    filename,
                    str(original_path),
                    str(original_path),
                    root_str,
                    category or "Unclassified",
                    method or "error",
                    error_detail,
                    fsize,
                    now_iso,
                    batch_id,
                    execution_mode,
                    error_code,
                    error_detail,
                ),
            )
            row_id = int(cursor.lastrowid)
            self._conn.commit()
        return MoveRecord(
            id=row_id,
            filename=filename,
            original_path=str(original_path),
            dest_path=str(original_path),
            source_root=root_str,
            category=category or "Unclassified",
            subcategory=None,
            method=method or "error",
            confidence=0.0,
            reason=error_detail,
            file_size=fsize,
            file_hash="",
            created_at=now_iso,
            undone=False,
            batch_id=batch_id,
            execution_mode=execution_mode,
            terminal_status="failed",
            error_code=error_code,
            error_detail=error_detail,
            restore_status="error",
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
            operation_type=str(row["operation_type"]) if "operation_type" in keys else "move",
            restored_at=str(row["restored_at"]) if "restored_at" in keys else "",
            restored_path=str(row["restored_path"]) if "restored_path" in keys else "",
            restore_status=str(row["restore_status"]) if "restore_status" in keys else "",
            restore_error=str(row["restore_error"]) if "restore_error" in keys else "",
            previous_operation_id=row["previous_operation_id"] if "previous_operation_id" in keys else None,
            execution_mode=str(row["execution_mode"]) if "execution_mode" in keys else "automatic",
            rule_name=str(row["rule_name"]) if "rule_name" in keys else "",
            ai_decision=str(row["ai_decision"]) if "ai_decision" in keys else "",
            ai_response_ms=int(row["ai_response_ms"]) if "ai_response_ms" in keys else 0,
            ocr_used=bool(row["ocr_used"]) if "ocr_used" in keys else False,
            terminal_status=str(row["terminal_status"]) if "terminal_status" in keys else "success",
            error_code=str(row["error_code"]) if "error_code" in keys else "",
            error_detail=str(row["error_detail"]) if "error_detail" in keys else "",
            ai_tags=str(row["ai_tags"]) if "ai_tags" in keys else "",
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
        days: int = 0,
        operation_type: str = "",
    ) -> List[MoveRecord]:
        """Return most recently organized items first."""
        clauses = []
        params: List[object] = []

        if status == "sorted":
            clauses.append(
                "undone = 0 AND COALESCE(terminal_status, 'success') = 'success' "
                "AND COALESCE(restore_status, '') != 'superseded' "
                "AND COALESCE(operation_type, 'move') != 'trash'"
            )
        elif status == "restored":
            clauses.append("undone = 1 AND COALESCE(restore_status, '') NOT IN ('superseded', 'trashed')")
        elif status == "renamed":
            clauses.append("operation_type = 'rename'")
        elif status == "issues":
            clauses.append("(file_missing = 1 OR COALESCE(restore_status, '') IN ('conflict', 'missing', 'error', 'blocked'))")
        elif status == "trashed":
            clauses.append("operation_type = 'trash'")
        elif status == "all" or include_undone:
            pass
        else:
            clauses.append(
                "undone = 0 AND COALESCE(terminal_status, 'success') = 'success' "
                "AND COALESCE(restore_status, '') != 'superseded' "
                "AND COALESCE(operation_type, 'move') != 'trash'"
            )

        if operation_type and operation_type != "All":
            clauses.append("operation_type = ?")
            params.append(operation_type)

        if days and days > 0:
            cutoff = (datetime.now(timezone.utc) - timedelta(days=days)).isoformat()
            clauses.append("created_at >= ?")
            params.append(cutoff)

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
                    "(filename LIKE ? OR original_path LIKE ? OR dest_path LIKE ? OR batch_id LIKE ? "
                    "OR category LIKE ? OR COALESCE(subcategory, '') LIKE ? "
                    "OR reason LIKE ? OR source_root LIKE ? OR COALESCE(ai_tags, '') LIKE ? "
                    "OR id IN (SELECT record_id FROM file_content_fts WHERE file_content_fts MATCH ?))"
                )
                params.extend([like, like, like, like, like, like, like, like, like, fts_query])
            else:
                clauses.append(
                    "(filename LIKE ? OR original_path LIKE ? OR dest_path LIKE ? OR batch_id LIKE ? "
                    "OR category LIKE ? OR COALESCE(subcategory, '') LIKE ? "
                    "OR reason LIKE ? OR source_root LIKE ? OR COALESCE(ai_tags, '') LIKE ? "
                    "OR id IN (SELECT record_id FROM file_content_index WHERE content_text LIKE ?))"
                )
                params.extend([like, like, like, like, like, like, like, like, like, like])

        where_sql = f"WHERE {' AND '.join(clauses)}" if clauses else ""
        limit_sql = f"LIMIT {int(limit)}" if limit and limit > 0 else ""
        sql = f"SELECT * FROM move_history {where_sql} ORDER BY id DESC {limit_sql}"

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
            snip = snippets_by_id.get(rec.id, "")
            if not snip and query_text and rec.ai_tags and any(t in rec.ai_tags.lower() for t in query_text.lower().split()):
                snip = f"Tags: {rec.ai_tags}"
            rec.content_snippet = snip
            records.append(rec)
        return records

    def get_content_text(self, record_id: int) -> str:
        """Indexed text extracted from a sorted file ('' when the file had no readable text)."""
        with self._lock:
            row = self._conn.execute(
                "SELECT content_text FROM file_content_index WHERE record_id = ?", (record_id,)
            ).fetchone()
        return str(row["content_text"]) if row is not None and row["content_text"] else ""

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
        self.mark_restoration_result(record_id, undone=True, restore_status="restored")

    def mark_restoration_result(
        self,
        record_id: int,
        undone: bool,
        restored_path: str = "",
        restore_status: str = "",
        restore_error: str = "",
    ) -> None:
        now_iso = datetime.now(timezone.utc).isoformat() if undone else ""
        with self._lock:
            self._conn.execute(
                """
                UPDATE move_history
                SET undone = ?,
                    restored_at = CASE WHEN ? != '' THEN ? ELSE restored_at END,
                    restored_path = CASE WHEN ? != '' THEN ? ELSE restored_path END,
                    restore_status = ?,
                    restore_error = ?,
                    file_missing = CASE WHEN ? = 'missing' THEN 1 ELSE file_missing END
                WHERE id = ?
                """,
                (
                    1 if undone else 0,
                    now_iso,
                    now_iso,
                    restored_path,
                    restored_path,
                    restore_status,
                    restore_error,
                    restore_status,
                    record_id,
                ),
            )
            self._conn.commit()

    def get_all_batch_records(self, batch_id: str) -> List[MoveRecord]:
        if not batch_id:
            return []
        with self._lock:
            rows = self._conn.execute(
                "SELECT * FROM move_history WHERE batch_id = ? ORDER BY id DESC",
                (batch_id,),
            ).fetchall()
        return [self._row_to_record(r) for r in rows]

    def find_dependent_later_operations(self, rec: MoveRecord) -> List[MoveRecord]:
        """Return later active (non-undone) moves that operated on this record's destination path."""
        try:
            rec_dest_norm = os.path.normcase(os.path.normpath(rec.dest_path))
        except Exception:
            rec_dest_norm = rec.dest_path
        with self._lock:
            rows = self._conn.execute(
                "SELECT * FROM move_history WHERE undone = 0 AND id > ? ORDER BY id DESC",
                (rec.id,),
            ).fetchall()
        dependents: List[MoveRecord] = []
        for r in rows:
            later = self._row_to_record(r)
            if later.previous_operation_id == rec.id:
                dependents.append(later)
                continue
            orig_norm = os.path.normcase(os.path.normpath(later.original_path))
            if orig_norm == rec_dest_norm:
                dependents.append(later)
        return dependents

    def record_batch_operation(
        self,
        batch_id: str,
        operation_type: str = "move",
        trigger_type: str = "manual",
        status: str = "completed",
        source_scope: str = "",
        dest_scope: str = "",
        total_count: int = 0,
        success_count: int = 0,
        failed_count: int = 0,
        total_bytes: int = 0,
        created_folders: Optional[List[str]] = None,
    ) -> None:
        if not batch_id:
            return
        now_iso = datetime.now(timezone.utc).isoformat()
        folders_json = json.dumps(list(created_folders or []))
        with self._lock:
            self._conn.execute(
                """
                INSERT INTO batch_operations (
                    batch_id, operation_type, trigger_type, status, source_scope, dest_scope,
                    total_count, success_count, failed_count, restored_count, total_bytes,
                    created_at, completed_at, created_folders_json
                ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, 0, ?, ?, ?, ?)
                ON CONFLICT(batch_id) DO UPDATE SET
                    operation_type = excluded.operation_type,
                    trigger_type = excluded.trigger_type,
                    status = excluded.status,
                    source_scope = excluded.source_scope,
                    dest_scope = excluded.dest_scope,
                    total_count = excluded.total_count,
                    success_count = excluded.success_count,
                    failed_count = excluded.failed_count,
                    total_bytes = excluded.total_bytes,
                    completed_at = excluded.completed_at,
                    created_folders_json = excluded.created_folders_json
                """,
                (
                    batch_id,
                    operation_type,
                    trigger_type,
                    status,
                    source_scope,
                    dest_scope,
                    total_count,
                    success_count,
                    failed_count,
                    total_bytes,
                    now_iso,
                    now_iso,
                    folders_json,
                ),
            )
            self._conn.commit()

    def update_batch_restoration(
        self,
        batch_id: str,
        status: str,
        restored_count: int,
        failed_count: int,
    ) -> None:
        if not batch_id:
            return
        with self._lock:
            self._conn.execute(
                """
                UPDATE batch_operations
                SET status = ?, restored_count = restored_count + ?, failed_count = ?
                WHERE batch_id = ?
                """,
                (status, restored_count, failed_count, batch_id),
            )
            self._conn.commit()

    def get_batch_operation(self, batch_id: str) -> Optional[Dict[str, object]]:
        if not batch_id:
            return None
        with self._lock:
            row = self._conn.execute(
                "SELECT * FROM batch_operations WHERE batch_id = ?", (batch_id,)
            ).fetchone()
        return dict(row) if row else None

    def get_batch_created_folders(self, batch_id: str) -> List[str]:
        op = self.get_batch_operation(batch_id)
        if not op:
            return []
        try:
            items = json.loads(str(op.get("created_folders_json") or "[]"))
            return [str(x) for x in items if isinstance(x, str)]
        except Exception:
            return []

    @staticmethod
    def _normalize_protection_key(file_path: Path | str) -> str:
        raw = str(Path(file_path).expanduser())
        return os.path.normcase(os.path.normpath(raw))

    def add_restoration_protection(
        self,
        file_path: Path | str,
        mode: str = "until_manual",
        batch_id: str = "",
    ) -> None:
        if mode == "none":
            return
        key = self._normalize_protection_key(file_path)
        fname = Path(file_path).name
        expires_at: Optional[float] = None
        if mode == "1h":
            expires_at = time.time() + 3600.0
        elif mode == "24h":
            expires_at = time.time() + 86400.0
        now_iso = datetime.now(timezone.utc).isoformat()
        with self._lock:
            self._conn.execute(
                """
                INSERT INTO restoration_protections (file_path, filename, mode, expires_at, batch_id, created_at)
                VALUES (?, ?, ?, ?, ?, ?)
                ON CONFLICT(file_path) DO UPDATE SET
                    filename = excluded.filename,
                    mode = excluded.mode,
                    expires_at = excluded.expires_at,
                    batch_id = excluded.batch_id,
                    created_at = excluded.created_at
                """,
                (key, fname, mode, expires_at, batch_id, now_iso),
            )
            self._conn.commit()

    def is_restoration_protected(self, file_path: Path | str, now: Optional[float] = None) -> bool:
        key = self._normalize_protection_key(file_path)
        cur = time.time() if now is None else now
        with self._lock:
            if self._closed:
                return False
            row = self._conn.execute(
                "SELECT mode, expires_at FROM restoration_protections WHERE file_path = ?",
                (key,),
            ).fetchone()
            if not row:
                return False
            exp = row["expires_at"]
            if exp is not None and float(exp) <= cur:
                self._conn.execute("DELETE FROM restoration_protections WHERE file_path = ?", (key,))
                self._conn.commit()
                return False
            return True

    def remove_restoration_protection(self, file_path: Path | str) -> bool:
        key = self._normalize_protection_key(file_path)
        with self._lock:
            if self._closed:
                return False
            cur = self._conn.execute("DELETE FROM restoration_protections WHERE file_path = ?", (key,))
            self._conn.commit()
            return bool(cur.rowcount)

    def list_restoration_protections(self) -> List[Dict[str, object]]:
        cur_ts = time.time()
        with self._lock:
            if self._closed:
                return []
            self._conn.execute(
                "DELETE FROM restoration_protections WHERE expires_at IS NOT NULL AND expires_at <= ?",
                (cur_ts,),
            )
            self._conn.commit()
            rows = self._conn.execute(
                "SELECT id, file_path, filename, mode, expires_at, batch_id, created_at FROM restoration_protections ORDER BY id DESC"
            ).fetchall()
        return [dict(r) for r in rows]

    def clear_restoration_protections(self) -> int:
        with self._lock:
            if self._closed:
                return 0
            cur = self._conn.execute("DELETE FROM restoration_protections")
            self._conn.commit()
            return int(cur.rowcount or 0)

    def log_recovery_entry(
        self,
        batch_id: str,
        record_id: int,
        action: str,
        source_path: str,
        target_path: str,
    ) -> int:
        now_iso = datetime.now(timezone.utc).isoformat()
        with self._lock:
            cur = self._conn.execute(
                """
                INSERT INTO recovery_journal (
                    batch_id, record_id, action, source_path, target_path, status, created_at, updated_at
                ) VALUES (?, ?, ?, ?, ?, 'in_progress', ?, ?)
                """,
                (batch_id, record_id, action, source_path, target_path, now_iso, now_iso),
            )
            self._conn.commit()
            return int(cur.lastrowid)

    def update_recovery_entry(
        self,
        entry_id: int,
        status: str,
        actual_path: str = "",
        error_msg: str = "",
    ) -> None:
        now_iso = datetime.now(timezone.utc).isoformat()
        with self._lock:
            self._conn.execute(
                """
                UPDATE recovery_journal
                SET status = ?, actual_path = ?, error_msg = ?, updated_at = ?
                WHERE id = ?
                """,
                (status, actual_path, error_msg, now_iso, entry_id),
            )
            self._conn.commit()

    def get_incomplete_recovery_entries(self) -> List[Dict[str, object]]:
        with self._lock:
            if self._closed:
                return []
            rows = self._conn.execute(
                "SELECT * FROM recovery_journal WHERE status = 'in_progress' ORDER BY id ASC"
            ).fetchall()
        return [dict(r) for r in rows]

    def reconcile_recovery_journal(self) -> int:
        """Reconcile interrupted journal rows against filesystem state on startup."""
        entries = self.get_incomplete_recovery_entries()
        reconciled = 0
        for row in entries:
            rid = int(row["record_id"])
            eid = int(row["id"])
            src = Path(str(row["source_path"]))
            dst = Path(str(row["target_path"]))
            if not src.exists() and dst.exists():
                self.mark_restoration_result(rid, undone=True, restored_path=str(dst), restore_status="restored")
                self.update_recovery_entry(eid, "completed", actual_path=str(dst))
                reconciled += 1
            else:
                self.update_recovery_entry(eid, "aborted", error_msg="Interrupted before completion")
        return reconciled

    def get_history_summary_cards(self, source_root: str = "", days: int = 0) -> Dict[str, int]:
        """Counts for History Summary cards: Total Operations, Files Organized, Files Restored, Needs Attention."""
        clauses: List[str] = []
        params: List[object] = []
        if source_root and source_root != "All":
            clauses.append("(source_root = ? OR original_path LIKE ?)")
            params.extend([source_root, f"{source_root}%"])
        if days and days > 0:
            cutoff = (datetime.now(timezone.utc) - timedelta(days=days)).isoformat()
            clauses.append("created_at >= ?")
            params.append(cutoff)
        where_sql = f"WHERE {' AND '.join(clauses)}" if clauses else ""
        and_prefix = f"{where_sql} AND" if where_sql else "WHERE"
        with self._lock:
            ops_row = self._conn.execute(
                f"SELECT COUNT(DISTINCT CASE WHEN batch_id != '' THEN batch_id ELSE CAST(id AS TEXT) END) AS cnt FROM move_history {where_sql}",
                tuple(params),
            ).fetchone()
            org_row = self._conn.execute(
                f"SELECT COUNT(*) AS cnt FROM move_history {and_prefix} undone = 0 AND COALESCE(terminal_status, 'success') = 'success' AND COALESCE(restore_status, '') != 'superseded' AND COALESCE(operation_type, 'move') != 'trash'",
                tuple(params),
            ).fetchone()
            res_row = self._conn.execute(
                f"SELECT COUNT(*) AS cnt FROM move_history {and_prefix} undone = 1 AND COALESCE(restore_status, '') NOT IN ('superseded', 'trashed')",
                tuple(params),
            ).fetchone()
            att_row = self._conn.execute(
                f"SELECT COUNT(*) AS cnt FROM move_history {and_prefix} (file_missing = 1 OR COALESCE(restore_status, '') IN ('conflict', 'missing', 'error', 'blocked'))",
                tuple(params),
            ).fetchone()
        return {
            "total_operations": int(ops_row["cnt"]) if ops_row else 0,
            "files_organized": int(org_row["cnt"]) if org_row else 0,
            "files_restored": int(res_row["cnt"]) if res_row else 0,
            "needs_attention": int(att_row["cnt"]) if att_row else 0,
        }

    def clear_all_history(self) -> int:
        """Clear all history and batch/journal records explicitly (irreversibly removes Undo capability)."""
        with self._lock:
            cur = self._conn.execute("DELETE FROM move_history")
            self._conn.execute("DELETE FROM batch_operations")
            self._conn.execute("DELETE FROM recovery_journal")
            self._conn.execute("DELETE FROM file_content_index")
            if self._fts_enabled:
                self._conn.execute("DELETE FROM file_content_fts")
            self._conn.commit()
            return int(cur.rowcount or 0)

    def export_history_csv(self, dest_path: Path, records: Optional[List[MoveRecord]] = None) -> int:
        rows = records if records is not None else self.get_latest(limit=0, status="all")
        dest_path.parent.mkdir(parents=True, exist_ok=True)
        with open(dest_path, "w", newline="", encoding="utf-8") as fh:
            writer = csv.writer(fh)
            writer.writerow(
                [
                    "id",
                    "batch_id",
                    "operation_type",
                    "filename",
                    "original_path",
                    "dest_path",
                    "category",
                    "subcategory",
                    "method",
                    "confidence",
                    "file_size",
                    "status",
                    "restored_path",
                    "created_at",
                    "restored_at",
                ]
            )
            for r in rows:
                status = "Restored" if r.undone else (r.restore_status.title() if r.restore_status else ("Missing" if r.file_missing else "Organized"))
                writer.writerow(
                    [
                        r.id,
                        r.batch_id,
                        r.operation_type,
                        r.filename,
                        r.original_path,
                        r.dest_path,
                        r.category,
                        r.subcategory or "",
                        r.method,
                        f"{r.confidence:.2f}",
                        r.file_size,
                        status,
                        r.restored_path,
                        r.created_at,
                        r.restored_at,
                    ]
                )
        return len(rows)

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
        operation_type: Optional[str] = None,
        mark_corrected: bool = False,
    ) -> None:
        with self._lock:
            self._conn.execute(
                """
                UPDATE move_history
                SET filename = ?, dest_path = ?, category = ?, subcategory = ?, reason = ?,
                    operation_type = COALESCE(?, operation_type),
                    ai_decision = CASE
                        WHEN ? = 1 AND (ai_decision != '' OR method LIKE 'ollama%') THEN 'corrected'
                        ELSE ai_decision
                    END
                WHERE id = ?
                """,
                (
                    new_filename,
                    str(new_dest_path),
                    new_category,
                    new_subcategory,
                    new_reason,
                    operation_type,
                    1 if mark_corrected else 0,
                    record_id,
                ),
            )
            row = self._conn.execute(
                "SELECT content_text FROM file_content_index WHERE record_id = ?", (record_id,)
            ).fetchone()
            if row is not None:
                self._upsert_content_index_locked(record_id, new_filename, str(row["content_text"]))
            self._conn.commit()

    def mark_trashed(self, record_id: int) -> None:
        with self._lock:
            self._conn.execute(
                "UPDATE move_history SET undone = 1, operation_type = 'trash', restore_status = 'trashed' WHERE id = ?",
                (record_id,),
            )
            self._conn.commit()

    def get_category_counts(self, source_root: str = "") -> Dict[str, int]:
        clauses = [
            "undone = 0",
            "COALESCE(terminal_status, 'success') = 'success'",
            "COALESCE(restore_status, '') != 'superseded'",
            "COALESCE(operation_type, 'move') != 'trash'",
        ]
        params: List[object] = []
        if source_root and source_root != "All":
            clauses.append("(source_root = ? OR original_path LIKE ?)")
            params.extend([source_root, f"{source_root}%"])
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
                "SELECT source_root, COUNT(*) AS cnt FROM move_history "
                "WHERE undone = 0 AND COALESCE(terminal_status, 'success') = 'success' "
                "AND COALESCE(restore_status, '') != 'superseded' "
                "AND COALESCE(operation_type, 'move') != 'trash' "
                "GROUP BY source_root ORDER BY cnt DESC"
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
        clauses = ["undone = 0", "COALESCE(terminal_status, 'success') = 'success'"]
        all_clauses: List[str] = ["COALESCE(terminal_status, 'success') = 'success'"]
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
                f"SELECT COUNT(*) AS cnt FROM move_history {where_all} {'AND' if where_all else 'WHERE'} undone = 1 AND COALESCE(restore_status, '') NOT IN ('superseded', 'trashed')",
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

    @staticmethod
    def _to_local_dt(raw_iso: str) -> Optional[datetime]:
        try:
            dt = datetime.fromisoformat(raw_iso)
            if dt.tzinfo is None:
                dt = dt.replace(tzinfo=timezone.utc)
            return dt.astimezone()
        except Exception:
            return None

    def get_module04_analytics(
        self,
        source_root: str = "",
        days: int = 14,
        start_date: Optional[str] = None,
        end_date: Optional[str] = None,
        category: str = "",
        mode_filter: str = "",
        method_filter: str = "",
        watch_dirs: Optional[List[str]] = None,
    ) -> Dict[str, object]:
        """Accurate Module 04 metrics spanning Overview, Storage & Files, Automation, AI/OCR & Undo."""
        clauses: List[str] = ["COALESCE(restore_status, '') != 'superseded'"]
        params: List[object] = []
        if source_root and source_root != "All":
            clauses.append("(source_root = ? OR original_path LIKE ?)")
            params.extend([source_root, f"{source_root}%"])
        if category and category != "All":
            clauses.append("category = ?")
            params.append(category)
        if mode_filter and mode_filter != "All":
            clauses.append("execution_mode = ?")
            params.append(mode_filter)
        if method_filter and method_filter != "All":
            clauses.append("method = ?")
            params.append(method_filter)

        where_sql = f"WHERE {' AND '.join(clauses)}" if clauses else ""
        with self._lock:
            if self._closed:
                return {}
            all_rows = self._conn.execute(
                f"SELECT * FROM move_history {where_sql} ORDER BY id DESC",
                tuple(params),
            ).fetchall()
            batch_rows = self._conn.execute(
                "SELECT * FROM batch_operations ORDER BY created_at DESC"
            ).fetchall()

        records = [self._row_to_record(r) for r in all_rows]
        local_tz = datetime.now().astimezone().tzinfo
        today_local = datetime.now().astimezone().date()

        if start_date and end_date:
            try:
                p_start = datetime.fromisoformat(start_date).date()
                p_end = datetime.fromisoformat(end_date).date()
            except ValueError:
                p_end = today_local
                p_start = p_end - timedelta(days=max(1, days) - 1)
        elif days == 1:
            p_start = today_local
            p_end = today_local
        elif days == -1:  # Yesterday
            p_start = today_local - timedelta(days=1)
            p_end = p_start
        elif days > 0:
            p_end = today_local
            p_start = p_end - timedelta(days=days - 1)
        else:
            # All time
            dates = [dt.date() for dt in (self._to_local_dt(r.created_at) for r in records) if dt is not None]
            p_end = today_local
            p_start = min(dates) if dates else (today_local - timedelta(days=13))

        span_days = max(1, (p_end - p_start).days + 1)
        prev_end = p_start - timedelta(days=1)
        prev_start = prev_end - timedelta(days=span_days - 1)

        def _period_stats(d_start, d_end):
            period_recs = []
            for rec in records:
                dt = self._to_local_dt(rec.created_at)
                if dt is not None and d_start <= dt.date() <= d_end:
                    period_recs.append((rec, dt))
            org_events = [
                (rec, dt)
                for rec, dt in period_recs
                if rec.terminal_status == "success" and rec.operation_type not in ("rename", "trash")
            ]
            failed_events = [
                rec for rec, _dt in period_recs if rec.terminal_status == "failed"
            ]
            files_org = len(org_events)
            uniq_keys = {
                f"{os.path.normcase(rec.original_path)}|{rec.file_hash or rec.file_size}"
                for rec, _dt in org_events
            }
            data_moved = sum(max(0, rec.file_size) for rec, _dt in org_events if rec.operation_type != "rename")
            auto_cnt = sum(1 for rec, _dt in org_events if rec.execution_mode == "automatic")
            manual_cnt = files_org - auto_cnt
            fail_cnt = len(failed_events)
            denom = files_org + fail_cnt
            auto_rate = (auto_cnt / float(files_org) * 100.0) if files_org > 0 else None
            succ_rate = (files_org / float(denom) * 100.0) if denom > 0 else None
            return {
                "org_events": org_events,
                "failed_events": failed_events,
                "files_organized": files_org,
                "unique_files": len(uniq_keys),
                "data_moved_bytes": data_moved,
                "automatic": auto_cnt,
                "manual": manual_cnt,
                "failed": fail_cnt,
                "automation_rate": auto_rate,
                "success_rate": succ_rate,
            }

        cur_stats = _period_stats(p_start, p_end)
        prev_stats = _period_stats(prev_start, prev_end) if days != 0 else {
            "files_organized": 0, "data_moved_bytes": 0, "automation_rate": None, "success_rate": None
        }

        # Stacked daily activity chart & heatmap
        chart_days = min(span_days, 90)
        c_start = p_end - timedelta(days=chart_days - 1)
        stacked_map: Dict[str, List[int]] = {}
        for i in range(chart_days):
            d = c_start + timedelta(days=i)
            stacked_map[d.isoformat()] = [0, 0, 0]  # auto, manual, bytes
        for rec, dt in cur_stats["org_events"]:
            key = dt.date().isoformat()
            if key in stacked_map:
                if rec.execution_mode == "automatic":
                    stacked_map[key][0] += 1
                else:
                    stacked_map[key][1] += 1
                stacked_map[key][2] += max(0, rec.file_size)

        daily_stacked = []
        daily_series = []
        for i in range(chart_days):
            d = c_start + timedelta(days=i)
            a_c, m_c, b_s = stacked_map[d.isoformat()]
            lbl = d.strftime("%b %d")
            daily_stacked.append((lbl, d.isoformat(), a_c, m_c, b_s))
            daily_series.append((lbl, a_c + m_c, b_s))

        # 98-day (14x7) activity heatmap
        hm_start = today_local - timedelta(days=97)
        hm_counts: Dict[str, int] = {(hm_start + timedelta(days=i)).isoformat(): 0 for i in range(98)}
        for rec in records:
            if rec.terminal_status != "success" or rec.operation_type in ("rename", "trash"):
                continue
            dt = self._to_local_dt(rec.created_at)
            if dt is not None:
                k = dt.date().isoformat()
                if k in hm_counts:
                    hm_counts[k] += 1
        heatmap_98d = [(k, hm_counts[k]) for k in sorted(hm_counts.keys())]

        # Category, Method, PDF Topics, Rule & Failure breakdowns on period events
        cat_agg: Dict[str, Tuple[int, int]] = {}
        pdf_agg: Dict[str, Tuple[int, int]] = {}
        meth_agg: Dict[str, Tuple[int, int]] = {}
        rule_agg: Dict[str, Tuple[int, int, str]] = {}  # rule -> (matches, corrections, last_used)
        fail_agg: Dict[str, int] = {}

        ai_assisted = 0
        ai_primary = 0
        ai_accepted = 0
        ai_corrected = 0
        ai_rejected = 0
        ai_pending = 0
        ai_fallback = 0
        ai_ms_list: List[int] = []
        ocr_uses = 0
        ocr_success = 0
        conf_vals: List[float] = []

        for rec, _dt in cur_stats["org_events"]:
            c_cnt, c_b = cat_agg.get(rec.category, (0, 0))
            cat_agg[rec.category] = (c_cnt + 1, c_b + max(0, rec.file_size))
            if rec.category == "PDFs":
                sub = rec.subcategory or "General"
                p_cnt, p_b = pdf_agg.get(sub, (0, 0))
                pdf_agg[sub] = (p_cnt + 1, p_b + max(0, rec.file_size))
            m_cnt, m_b = meth_agg.get(rec.method, (0, 0))
            meth_agg[rec.method] = (m_cnt + 1, m_b + max(0, rec.file_size))

            rkey = rec.rule_name or rec.method
            rm, rc, rts = rule_agg.get(rkey, (0, 0, rec.created_at))
            corr_inc = 1 if rec.ai_decision == "corrected" else 0
            rule_agg[rkey] = (rm + 1, rc + corr_inc, max(rts, rec.created_at))

            if rec.confidence > 0:
                conf_vals.append(rec.confidence)
            if rec.method.startswith("ollama") or rec.ai_decision:
                ai_assisted += 1
                if rec.method.startswith("ollama"):
                    ai_primary += 1
                if rec.ai_response_ms > 0:
                    ai_ms_list.append(rec.ai_response_ms)
                if rec.ai_decision == "accepted":
                    ai_accepted += 1
                elif rec.ai_decision == "corrected":
                    ai_corrected += 1
                elif rec.ai_decision == "rejected":
                    ai_rejected += 1
                elif rec.ai_decision == "pending":
                    ai_pending += 1
            if rec.method == "fallback":
                ai_fallback += 1
            if rec.ocr_used or "ocr" in rec.method:
                ocr_uses += 1
                ocr_success += 1

        for frec in cur_stats["failed_events"]:
            ek = frec.error_code or "other"
            fail_agg[ek] = fail_agg.get(ek, 0) + 1
            if frec.ocr_used or "ocr" in frec.method:
                ocr_uses += 1

        decided_ai = ai_accepted + ai_corrected + ai_rejected
        ai_acceptance_rate = (ai_accepted / float(decided_ai) * 100.0) if decided_ai > 0 else None

        # Current verified inventory (deduplicated across overlapping watched folders + missing files excluded)
        seen_dest_paths: set = set()
        candidates: List[Tuple[str, MoveRecord]] = []
        for rec in records:
            if rec.undone or rec.terminal_status != "success" or rec.operation_type == "trash":
                continue
            norm_dest = os.path.normcase(os.path.normpath(rec.dest_path))
            if norm_dest in seen_dest_paths:
                continue
            seen_dest_paths.add(norm_dest)
            candidates.append((norm_dest, rec))

        size_map = batch_path_sizes(rec.dest_path for _k, rec in candidates)
        inv_records: List[MoveRecord] = []
        for norm_dest, rec in candidates:
            actual_sz = size_map.get(norm_dest)
            if actual_sz is None:
                continue
            rec.file_size = actual_sz
            inv_records.append(rec)

        inv_cat_agg: Dict[str, Tuple[int, int]] = {}
        size_buckets_map = {
            "< 1 MB": [0, 0],
            "1 – <10 MB": [0, 0],
            "10 – <100 MB": [0, 0],
            "100 MB – <1 GB": [0, 0],
            "1 GB+": [0, 0],
        }
        watched_list = [Path(w).expanduser() for w in (watch_dirs or [])]
        # Prefer most specific (longest) watch_dir when watched folders overlap (ANV-26)
        watched_sorted = sorted(watched_list, key=lambda p: len(p.parts), reverse=True)
        inv_folder_agg: Dict[str, Tuple[int, int]] = {}

        for rec in inv_records:
            sz = max(0, rec.file_size)
            c_cnt, c_b = inv_cat_agg.get(rec.category, (0, 0))
            inv_cat_agg[rec.category] = (c_cnt + 1, c_b + sz)

            if sz < 1024 * 1024:
                bkey = "< 1 MB"
            elif sz < 10 * 1024 * 1024:
                bkey = "1 – <10 MB"
            elif sz < 100 * 1024 * 1024:
                bkey = "10 – <100 MB"
            elif sz < 1024 * 1024 * 1024:
                bkey = "100 MB – <1 GB"
            else:
                bkey = "1 GB+"
            size_buckets_map[bkey][0] += 1
            size_buckets_map[bkey][1] += sz

            assigned_root = rec.source_root or str(Path(rec.dest_path).parent)
            if watched_sorted:
                dest_p = Path(rec.dest_path)
                for w in watched_sorted:
                    try:
                        w_res = w.resolve(strict=False)
                        d_res = dest_p.resolve(strict=False)
                        if d_res == w_res or w_res in d_res.parents:
                            assigned_root = str(w)
                            break
                    except OSError:
                        pass
            f_cnt, f_b = inv_folder_agg.get(assigned_root, (0, 0))
            inv_folder_agg[assigned_root] = (f_cnt + 1, f_b + sz)

        dup_groups = self.get_duplicate_groups(source_root=source_root)
        dup_redundant = sum(max(0, len(g) - 1) for g in dup_groups)
        dup_reclaim = sum(sum(max(0, r.file_size) for r in g[1:]) for g in dup_groups)

        # Restoration & Undo statistics
        restored_period = [
            rec for rec in records
            if rec.undone
            and rec.operation_type != "trash"
            and rec.restore_status != "trashed"
            and (lambda dt: dt is not None and p_start <= dt.date() <= p_end)(self._to_local_dt(rec.restored_at or rec.created_at))
        ]
        restored_alt = sum(
            1 for rec in restored_period
            if rec.restored_path and os.path.normcase(rec.restored_path) != os.path.normcase(rec.original_path)
        )
        rest_failures = sum(
            1 for rec in records
            if rec.restore_status in ("conflict", "missing", "error", "blocked")
        )
        rest_req_total = len(restored_period) + rest_failures
        rest_success_rate = (len(restored_period) / float(rest_req_total) * 100.0) if rest_req_total > 0 else None
        undo_batches_cnt = sum(1 for b in batch_rows if int(b["restored_count"] or 0) > 0)

        inv_sorted = sorted(inv_records, key=lambda r: (-max(0, r.file_size), -r.id))
        by_cat_period = sorted(
            [(k, v[0], v[1]) for k, v in cat_agg.items()],
            key=lambda x: (-x[1], -x[2]),
        )
        by_cat_inv = sorted(
            [(k, v[0], v[1]) for k, v in inv_cat_agg.items()],
            key=lambda x: (-x[2], -x[1]),
        )

        # Evidence-based Smart Insights (no speculation or auto-delete)
        insights: List[Dict[str, str]] = []
        if by_cat_period:
            top_data_cat = max(by_cat_period, key=lambda x: x[2])
            if top_data_cat[2] > 0 and cur_stats["data_moved_bytes"] > 0:
                insights.append({
                    "tone": "amber",
                    "title": f"{top_data_cat[0]} account for most data moved",
                    "detail": f"{top_data_cat[1]} file(s) moved in selected period",
                    "action": "storage",
                })
        if cur_stats["failed"] > 0:
            insights.append({
                "tone": "red",
                "title": f"{cur_stats['failed']} file operation(s) failed",
                "detail": "View terminal failures in History or Automation",
                "action": "history_issues",
            })
        if len(restored_period) > 0:
            insights.append({
                "tone": "purple",
                "title": f"{len(restored_period)} file restoration(s) completed",
                "detail": f"{restored_alt} placed safely at renamed/alternate location" if restored_alt else "Restored to original locations",
                "action": "history_restored",
            })
        if dup_redundant > 0:
            insights.append({
                "tone": "teal",
                "title": f"{dup_redundant} duplicate copy group member(s) detected",
                "detail": "Open Duplicate Radar to review before cleaning",
                "action": "duplicates",
            })

        return {
            # Legacy keys preserved seamlessly
            "total_sorted": cur_stats["files_organized"],
            "total_bytes": sum(max(0, r.file_size) for r in inv_records),
            "avg_confidence": (sum(conf_vals) / len(conf_vals)) if conf_vals else 0.0,
            "total_restored": len(restored_period),
            "by_category": by_cat_period,
            "by_pdf_subcategory": sorted([(k, v[0], v[1]) for k, v in pdf_agg.items()], key=lambda x: (-x[1], -x[2])),
            "by_method": sorted([(k, v[0]) for k, v in meth_agg.items()], key=lambda x: -x[1]),
            "by_folder": sorted([(k, v[0], v[1]) for k, v in inv_folder_agg.items()], key=lambda x: (-x[2], -x[1])),
            "largest_files": [
                (
                    r.filename,
                    f"{r.category} / {r.subcategory}" if r.subcategory else r.category,
                    r.file_size,
                    r.dest_path,
                )
                for r in inv_sorted[:15]
            ],
            "daily_series": daily_series,
            # Rich Module 04 payload
            "period_start": p_start.isoformat(),
            "period_end": p_end.isoformat(),
            "period_incomplete_today": (p_end == today_local),
            "files_organized": cur_stats["files_organized"],
            "unique_files_organized": cur_stats["unique_files"],
            "data_moved_bytes": cur_stats["data_moved_bytes"],
            "automatic_count": cur_stats["automatic"],
            "manual_count": cur_stats["manual"],
            "failed_count": cur_stats["failed"],
            "automation_rate": cur_stats["automation_rate"],
            "success_rate": cur_stats["success_rate"],
            "prev_period": {
                "files_organized": prev_stats["files_organized"],
                "data_moved_bytes": prev_stats["data_moved_bytes"],
                "automation_rate": prev_stats["automation_rate"],
                "success_rate": prev_stats["success_rate"],
            },
            "daily_stacked": daily_stacked,
            "heatmap_98d": heatmap_98d,
            "inventory": {
                "managed_files": len(inv_records),
                "storage_footprint_bytes": sum(max(0, r.file_size) for r in inv_records),
                "by_category": by_cat_inv,
                "by_folder": sorted([(k, v[0], v[1]) for k, v in inv_folder_agg.items()], key=lambda x: (-x[2], -x[1])),
                "size_buckets": [(lbl, size_buckets_map[lbl][0], size_buckets_map[lbl][1]) for lbl in size_buckets_map],
                "duplicate_groups": len(dup_groups),
                "duplicate_redundant": dup_redundant,
                "duplicate_reclaim_bytes": dup_reclaim,
                "last_verified_at": datetime.now().astimezone().strftime("%I:%M %p").lstrip("0"),
            },
            "rule_performance": sorted([(k, v[0], v[1], v[2]) for k, v in rule_agg.items()], key=lambda x: -x[1]),
            "failure_reasons": sorted(fail_agg.items(), key=lambda x: -x[1]),
            "undo_stats": {
                "undo_batches": undo_batches_cnt,
                "files_restored": len(restored_period),
                "exact_restores": len(restored_period) - restored_alt,
                "alt_restores": restored_alt,
                "failures": rest_failures,
                "requests": rest_req_total,
                "restoration_success_rate": rest_success_rate,
            },
            "method_details": sorted([(k, v[0], v[1]) for k, v in meth_agg.items()], key=lambda x: -x[1]),
            "ai_stats": {
                "assisted_events": ai_assisted,
                "primary_ai_events": ai_primary,
                "accepted_unchanged": ai_accepted,
                "corrected": ai_corrected,
                "rejected": ai_rejected,
                "pending_review": ai_pending,
                "decided_count": decided_ai,
                "acceptance_rate": ai_acceptance_rate,
                "avg_response_ms": int(round(sum(ai_ms_list) / len(ai_ms_list))) if ai_ms_list else 0,
                "fallback_events": ai_fallback,
            },
            "ocr_stats": {
                "uses": ocr_uses,
                "successes": ocr_success,
                "failures": max(0, ocr_uses - ocr_success),
            },
            "smart_insights": insights,
            "has_any_history": len(records) > 0,
            "last_tz": str(local_tz or "Local"),
        }

    def record_report(
        self,
        template: str,
        title: str,
        period_label: str,
        folder_scope: str,
        fmt: str,
        output_path: Path,
        include_paths: bool = False,
    ) -> int:
        now_iso = datetime.now(timezone.utc).isoformat()
        with self._lock:
            cur = self._conn.execute(
                """
                INSERT INTO report_history (
                    template, title, period_label, folder_scope, fmt, output_path, include_paths, created_at
                ) VALUES (?, ?, ?, ?, ?, ?, ?, ?)
                """,
                (template, title, period_label, folder_scope, fmt, str(output_path), 1 if include_paths else 0, now_iso),
            )
            self._conn.commit()
            return int(cur.lastrowid)

    def list_reports(self, limit: int = 25) -> List[Dict[str, object]]:
        with self._lock:
            if self._closed:
                return []
            rows = self._conn.execute(
                "SELECT * FROM report_history ORDER BY id DESC LIMIT ?",
                (limit,),
            ).fetchall()
        out: List[Dict[str, object]] = []
        for r in rows:
            item = dict(r)
            item["exists"] = Path(str(item["output_path"])).exists()
            out.append(item)
        return out

    def remove_report_entry(self, report_id: int) -> bool:
        """Delete report history entry without deleting the exported file on disk."""
        with self._lock:
            cur = self._conn.execute("DELETE FROM report_history WHERE id = ?", (report_id,))
            self._conn.commit()
            return bool(cur.rowcount)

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

    def get_ai_learning_examples(self, limit: int = 10) -> List[Dict[str, str]]:
        """Return recent user-corrected and manually reclassified file moves for few-shot AI prompts."""
        cap = max(1, int(limit))
        with self._lock:
            if self._closed:
                return []
            rows = self._conn.execute(
                """
                SELECT filename, category, subcategory, reason, ai_decision
                FROM move_history
                WHERE undone = 0
                  AND (ai_decision = 'corrected' OR reason LIKE 'Moved manually to %')
                ORDER BY id DESC
                LIMIT ?
                """,
                (cap * 5,),
            ).fetchall()

        examples: List[Dict[str, str]] = []
        seen_names: set = set()
        folder_counts: Dict[str, int] = {}
        for row in rows:
            fname = str(row["filename"] or "").strip()
            cat = str(row["category"] or "").strip()
            sub = str(row["subcategory"] or "").strip()
            if not fname or not cat:
                continue
            dest_folder = f"{cat}/{sub}" if sub else cat
            name_key = fname.lower()
            if name_key in seen_names:
                continue
            # Keep up to 2 examples per folder so diverse user preferences remain represented
            if folder_counts.get(dest_folder.lower(), 0) >= 2:
                continue
            seen_names.add(name_key)
            folder_counts[dest_folder.lower()] = folder_counts.get(dest_folder.lower(), 0) + 1
            examples.append(
                {
                    "filename": fname,
                    "dest_folder": dest_folder,
                    "category": cat,
                    "subcategory": sub,
                }
            )
            if len(examples) >= cap:
                break
        return examples

    def close(self) -> None:
        with self._lock:
            if not self._closed:
                self._closed = True
                self._conn.close()
