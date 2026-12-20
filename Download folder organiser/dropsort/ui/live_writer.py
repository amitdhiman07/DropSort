"""Write a document together with Sunny.

``DocumentWriterJob`` streams the content on a background thread (``tools_docs.iter_content``) and emits
one event per heading / item / paragraph. ``LiveWriterWindow`` is a real, editable page:

* Sunny types at its own spot (an anchored cursor at the end of what it has written), while you can
  click anywhere and type at the same time. Your cursor and your text are never disturbed.
* In lists, Enter starts a new ☐ item, and clicking a ☐ ticks it.
* The page is saved to the real file (Word / Markdown / text) as soon as Sunny finishes, then
  automatically after every change. "Stop Sunny" keeps everything written so far.
* Spreadsheets (budgets, trackers) are shown read-only while they are written.
"""

from __future__ import annotations

import threading
from pathlib import Path
from typing import Any, Callable, Dict, List, Optional, Tuple

from PySide6.QtCore import QObject, Qt, QTimer, Signal
from PySide6.QtGui import QColor, QFont, QTextBlockFormat, QTextCharFormat, QTextCursor
from PySide6.QtWidgets import QFrame, QHBoxLayout, QLabel, QPushButton, QTextEdit, QVBoxLayout, QWidget

from dropsort.ui.theme import Palette

# Block roles, stored in QTextBlock.userState()
TITLE, SUBTITLE, HEADING, ITEM, PARAGRAPH = 1, 2, 3, 4, 5
BOX, TICK = "☐", "☑"
MARKERS = (BOX, TICK, "•")


class DocumentWriterJob(QObject):
    """Writes a document's content on a worker thread; signals arrive on the UI thread."""

    event = Signal(str, object)  # ("heading", "Packing"), ("item", "Sunscreen"), ...
    finished = Signal(list)  # every event, in order
    failed = Signal(str)

    def __init__(self, host: Any, spec: Dict[str, Any], parent: Optional[QObject] = None) -> None:
        super().__init__(parent)
        self.host = host
        self.spec = spec
        self._stop = threading.Event()
        self._thread: Optional[threading.Thread] = None

    def start(self) -> None:
        def run() -> None:
            from dropsort.agent.tools_docs import iter_content

            events: List[Tuple[str, Any]] = []
            try:
                for ev in iter_content(self.host, self.spec, should_stop=self._stop.is_set):
                    events.append(ev)
                    self.event.emit(ev[0], ev[1])
                    if self._stop.is_set():
                        break
            except Exception as exc:  # reported on the UI thread
                self.failed.emit(str(exc))
                return
            if self._stop.is_set():
                self.failed.emit("stopped")
            else:
                self.finished.emit(events)

        self._thread = threading.Thread(target=run, name="dropsort-doc-writer", daemon=True)
        self._thread.start()

    def stop(self) -> None:
        self._stop.set()

    def running(self) -> bool:
        return self._thread is not None and self._thread.is_alive()


class _Page(QTextEdit):
    """The editable page: list-aware Enter, click a box to tick it."""

    def __init__(self, owner: "LiveWriterWindow") -> None:
        super().__init__(owner)
        self._owner = owner

    def keyPressEvent(self, event) -> None:  # noqa: N802
        if event.key() in (Qt.Key.Key_Return, Qt.Key.Key_Enter) and self._owner.is_list:
            cur = self.textCursor()
            block = cur.block()
            text = block.text()
            if block.userState() == ITEM or text[:1] in MARKERS:
                if text.strip() in MARKERS:  # Enter on an empty item ends the list: a plain line
                    cur.movePosition(QTextCursor.MoveOperation.StartOfBlock)
                    cur.movePosition(QTextCursor.MoveOperation.EndOfBlock, QTextCursor.MoveMode.KeepAnchor)
                    cur.removeSelectedText()
                    block.setUserState(PARAGRAPH)
                    return
                self._owner.insert_item_after(cur)
                return
            if block.userState() == HEADING:
                self._owner.insert_item_after(cur)  # Enter after a heading starts its first item
                return
        super().keyPressEvent(event)

    def mouseReleaseEvent(self, event) -> None:  # noqa: N802
        super().mouseReleaseEvent(event)
        cur = self.cursorForPosition(event.position().toPoint())
        block = cur.block()
        if self._owner.is_list and block.text()[:1] in (BOX, TICK) and cur.positionInBlock() <= 2:
            self._owner.toggle_block(block)


class LiveWriterWindow(QWidget):
    """A page you and Sunny write together."""

    stop_requested = Signal()
    open_requested = Signal(str)
    reveal_requested = Signal(str)

    CHARS_PER_SECOND = 70
    AUTOSAVE_MS = 900

    def __init__(
        self,
        palette: Palette,
        spec: Dict[str, Any],
        parent: Optional[QWidget] = None,
        save_fn: Optional[Callable[[Dict[str, Any], bool], Optional[Path]]] = None,
    ) -> None:
        super().__init__(parent, Qt.WindowType.Window)
        self._palette = palette
        self._spec = dict(spec)
        self._save_fn = save_fn
        self.is_list = spec.get("style") in ("check", "bullets", "numbered")
        self._is_table = spec.get("style") == "table"
        self._queue: List[Tuple[str, Any]] = []
        self._typing: Optional[Dict[str, Any]] = None  # the line Sunny is typing: {"text", "shown", ["rows"]}
        self._table: Dict[str, Any] = {"columns": [], "rows": []}
        self._stream_done = False
        self._done_path: Optional[Path] = None
        self._summary = ""
        self._ended = ""  # "", "saved", "stopped", "failed"
        self._dot_on = True
        self._loading = False
        self.setWindowTitle(f"{spec.get('title', 'Document')}: writing with Sunny")
        self.resize(620, 780)
        self.setMinimumSize(460, 520)

        root = QVBoxLayout(self)
        root.setContentsMargins(20, 16, 20, 16)
        root.setSpacing(12)
        head = QHBoxLayout()
        head.setSpacing(8)
        self.dot = QLabel("●")
        self.status_lbl = QLabel("Sunny is writing. You can type too." if not self._is_table else "Sunny is writing…")
        head.addWidget(self.dot)
        head.addWidget(self.status_lbl)
        head.addStretch(1)
        self.where_lbl = QLabel(Path(spec.get("dest", "")).name)
        head.addWidget(self.where_lbl)
        root.addLayout(head)

        self.page_frame = QFrame(self)
        self.page_frame.setObjectName("LiveWriterPage")
        pf = QVBoxLayout(self.page_frame)
        pf.setContentsMargins(0, 0, 0, 0)
        self.page = _Page(self)
        self.page.setFrameShape(QFrame.Shape.NoFrame)
        self.page.setAcceptRichText(False)
        self.page.setReadOnly(self._is_table)
        pf.addWidget(self.page)
        root.addWidget(self.page_frame, stretch=1)

        foot = QHBoxLayout()
        foot.setSpacing(8)
        self.note_lbl = QLabel(
            "Click anywhere to add your own notes while Sunny writes." if not self._is_table
            else "Spreadsheets are written first; open it in Excel to edit."
        )
        self.note_lbl.setWordWrap(True)
        foot.addWidget(self.note_lbl, stretch=1)
        self.stop_btn = QPushButton("Stop Sunny")
        self.reveal_btn = QPushButton("Show in Finder")
        self.close_btn = QPushButton("Close")
        self.open_btn = QPushButton("Open Document")
        for b in (self.stop_btn, self.reveal_btn, self.close_btn, self.open_btn):
            b.setCursor(Qt.CursorShape.PointingHandCursor)
            b.setFixedHeight(32)
            foot.addWidget(b)
        for b in (self.open_btn, self.reveal_btn, self.close_btn):
            b.setVisible(False)
        self.stop_btn.clicked.connect(self._on_stop)
        self.open_btn.clicked.connect(self._open_clicked)
        self.reveal_btn.clicked.connect(lambda: self._done_path and self.reveal_requested.emit(str(self._done_path)))
        self.close_btn.clicked.connect(self.close)
        root.addLayout(foot)

        self._typer = QTimer(self)
        self._typer.setInterval(16)
        self._typer.timeout.connect(self._tick)
        self._blink = QTimer(self)
        self._blink.setInterval(520)
        self._blink.timeout.connect(self._toggle_dot)
        self._blink.start()
        self._autosave = QTimer(self)
        self._autosave.setSingleShot(True)
        self._autosave.setInterval(self.AUTOSAVE_MS)
        self._autosave.timeout.connect(lambda: self._save(first=False))
        self.apply_palette(palette)
        self._start_page()
        self.page.document().contentsChanged.connect(self._on_user_change)

    # ---------------------------------------------------------------- look
    def apply_palette(self, palette: Palette) -> None:
        self._palette = palette
        dark = palette.name == "dark"
        self._paper = "#FFFFFF" if not dark else "#1E1E22"
        self._ink = "#1C1C1E" if not dark else "#F2F2F5"
        self._muted = "#8E8E93"
        self.setStyleSheet(f"LiveWriterWindow {{ background: {palette.bg_canvas}; }}")
        self.page_frame.setStyleSheet(
            f"QFrame#LiveWriterPage {{ background: {self._paper}; border: 1px solid {palette.border}; border-radius: 12px; }}"
        )
        self.page.setStyleSheet(
            f"QTextEdit {{ background: {self._paper}; color: {self._ink}; border: none; padding: 30px 38px; "
            f"selection-background-color: #0A84FF; selection-color: white; }}"
        )
        self.status_lbl.setStyleSheet(f"color: {palette.text_primary}; font-size: 13px; font-weight: 600;")
        self.where_lbl.setStyleSheet(f"color: {palette.text_muted}; font-size: 12px;")
        self.note_lbl.setStyleSheet(f"color: {palette.text_muted}; font-size: 12px;")
        ghost = (f"QPushButton {{ background: transparent; color: {palette.text_primary}; border: 1px solid {palette.border};"
                 f" border-radius: 8px; padding: 0 14px; font-size: 13px; }} QPushButton:hover {{ background: {palette.bg_hover}; }}")
        primary = (f"QPushButton {{ background: {palette.accent}; color: {palette.accent_text_on}; border: none;"
                   f" border-radius: 8px; padding: 0 16px; font-size: 13px; font-weight: 600; }}"
                   f" QPushButton:hover {{ background: {palette.accent_hover}; }}")
        for b in (self.stop_btn, self.reveal_btn, self.close_btn):
            b.setStyleSheet(ghost)
        self.open_btn.setStyleSheet(primary)
        self._toggle_dot(force=True)

    def _toggle_dot(self, force: bool = False) -> None:
        if not force:
            self._dot_on = not self._dot_on
        color = {"saved": "#34C759", "stopped": "#34C759", "failed": "#FF453A"}.get(self._ended, "#0A84FF")
        self.dot.setStyleSheet(f"color: {color}; font-size: 11px;")
        self.dot.setVisible(bool(self._ended) or self._dot_on or force)

    # ---------------------------------------------------------------- formats
    def _fmt(self, role: int) -> Tuple[QTextBlockFormat, QTextCharFormat]:
        bf, cf = QTextBlockFormat(), QTextCharFormat()
        cf.setForeground(QColor(self._ink))
        cf.setFontStrikeOut(False)
        if role == TITLE:
            cf.setFontPointSize(22)
            cf.setFontWeight(QFont.Weight.Bold)
            bf.setBottomMargin(2)
        elif role == SUBTITLE:
            cf.setFontPointSize(10)
            cf.setFontWeight(QFont.Weight.Normal)
            cf.setForeground(QColor(self._muted))
            bf.setBottomMargin(16)
        elif role == HEADING:
            cf.setFontPointSize(13.5)
            cf.setFontWeight(QFont.Weight.DemiBold)
            bf.setTopMargin(12)
            bf.setBottomMargin(4)
        else:
            cf.setFontPointSize(12)
            cf.setFontWeight(QFont.Weight.Normal)
            bf.setTopMargin(2)
            bf.setBottomMargin(2 if role == ITEM else 8)
        return bf, cf

    def _start_page(self) -> None:
        """Title and date straight away, and Sunny's own cursor parked after them."""
        self._loading = True
        doc = self.page.document()
        cur = QTextCursor(doc)
        bf, cf = self._fmt(TITLE)
        cur.setBlockFormat(bf)
        cur.setBlockCharFormat(cf)
        cur.insertText(str(self._spec.get("title", "")), cf)
        cur.block().setUserState(TITLE)
        bf, cf = self._fmt(SUBTITLE)
        cur.insertBlock(bf, cf)
        cur.insertText(str(self._spec.get("subtitle", "")), cf)
        cur.block().setUserState(SUBTITLE)
        self._agent = QTextCursor(doc)  # Sunny's own place on the page; moves as text is added above it
        self._agent.movePosition(QTextCursor.MoveOperation.End)
        user = QTextCursor(doc)
        user.movePosition(QTextCursor.MoveOperation.End)
        self.page.setTextCursor(user)
        self._loading = False

    # ---------------------------------------------------------------- Sunny's writing
    def add_event(self, kind: str, value: Any) -> None:
        if kind == "source":
            if value == "template":
                self.note_lbl.setText("Local AI isn't available, so Sunny is using a ready-made template. Type to make it yours.")
            return
        if self._ended:
            return
        if kind == "table":
            self._table = {"columns": list(value.get("columns") or []), "rows": [list(r) for r in (value.get("rows") or [])]}
        self._queue.append((kind, value))
        if not self._typer.isActive():
            self._typer.start()

    def stream_finished(self) -> None:
        """Sunny has nothing more to add; the page is saved once the typing catches up."""
        self._stream_done = True
        self._maybe_first_save()

    def _begin_block(self, kind: str, text: str) -> None:
        role = {"heading": HEADING, "item": ITEM, "paragraph": PARAGRAPH}.get(kind, PARAGRAPH)
        bf, cf = self._fmt(role)
        self._loading = True
        self._agent.insertBlock(bf, cf)
        self._agent.block().setUserState(role)
        self._loading = False
        prefix = ""
        if role == ITEM:
            style = self._spec.get("style")
            prefix = f"{BOX}  " if style == "check" else ("•  " if style == "bullets" else "")
            if style == "numbered":
                prefix = f"{self._count_items_before() + 1}.  "
        self._typing = {"text": prefix + text, "shown": 0}

    def _count_items_before(self) -> int:
        n, b = 0, self._agent.block().previous()
        while b.isValid() and b.userState() != HEADING:
            if b.userState() == ITEM:
                n += 1
            b = b.previous()
        return n

    def _tick(self) -> None:
        if self._typing is None:
            if not self._queue:
                self._typer.stop()
                self._maybe_first_save()
                return
            kind, value = self._queue.pop(0)
            if kind == "table":
                cols = list(value.get("columns") or [])
                self._begin_block("heading", "")
                self._typing = {"text": "    ".join(cols), "shown": 0, "rows": [list(r) for r in (value.get("rows") or [])]}
            else:
                self._begin_block(kind, str(value))
        t = self._typing
        backlog = sum(len(str(v)) for _k, v in self._queue)
        step = max(1, int(self.CHARS_PER_SECOND * self._typer.interval() / 1000) + backlog // 400)
        chunk = t["text"][t["shown"]: t["shown"] + step]
        if chunk:
            self._loading = True
            self._agent.insertText(chunk)
            self._loading = False
            t["shown"] += len(chunk)
        if t["shown"] >= len(t["text"]):
            rows = t.get("rows")
            if rows:  # spreadsheets: one row per line after the header
                row = rows.pop(0)
                self._begin_block("item", "    ".join("" if v is None else str(v) for v in row))
                self._typing["rows"] = rows
            else:
                self._typing = None
        self._follow_agent()

    def _follow_agent(self) -> None:
        """Keep Sunny's writing in view, unless you're working somewhere else on the page."""
        user = self.page.textCursor()
        if self.page.hasFocus() and (user.hasSelection() or abs(user.position() - self._agent.position()) > 2):
            return
        rect = self.page.cursorRect(self._agent)
        bar = self.page.verticalScrollBar()
        overflow = rect.bottom() - (self.page.viewport().height() - 24)
        if overflow > 0:
            bar.setValue(bar.value() + overflow + 16)

    # ---------------------------------------------------------------- your edits
    def insert_item_after(self, cur: QTextCursor) -> None:
        cur.movePosition(QTextCursor.MoveOperation.EndOfBlock)
        bf, cf = self._fmt(ITEM)
        cur.insertBlock(bf, cf)
        cur.block().setUserState(ITEM)
        style = self._spec.get("style")
        cur.insertText(f"{BOX}  " if style == "check" else ("•  " if style == "bullets" else ""), cf)
        self.page.setTextCursor(cur)

    def toggle_block(self, block) -> None:
        ticking = block.text().startswith(BOX)
        cur = QTextCursor(block)
        cur.movePosition(QTextCursor.MoveOperation.Right, QTextCursor.MoveMode.KeepAnchor)
        cur.insertText(TICK if ticking else BOX)
        line = QTextCursor(block)
        line.movePosition(QTextCursor.MoveOperation.EndOfBlock, QTextCursor.MoveMode.KeepAnchor)
        cf = QTextCharFormat()
        cf.setFontStrikeOut(ticking)
        cf.setForeground(QColor(self._muted if ticking else self._ink))
        line.mergeCharFormat(cf)

    def _on_user_change(self) -> None:
        if self._loading or self._done_path is None:
            return
        self._autosave.start()  # saved shortly after you stop typing

    # ---------------------------------------------------------------- model + saving
    def current_model(self) -> Dict[str, Any]:
        """The page as a document model: exactly what gets written to the file."""
        model: Dict[str, Any] = {k: self._spec.get(k) for k in ("title", "kind", "style", "subtitle")}
        if self._is_table:
            model.update(self._table)
            return model
        style = self._spec.get("style")
        b = self.page.document().firstBlock()
        while b.isValid():
            text, role = b.text().strip(), b.userState()
            if role == TITLE:
                model["title"] = text or model["title"]
            elif role == SUBTITLE or not text or text in MARKERS:
                pass
            elif style == "prose":
                model.setdefault("paragraphs", []).append(text)
            elif role == HEADING:
                model.setdefault("sections", []).append({"heading": text, "items": []})
            else:  # Sunny's items, and any line you typed (lists keep every line as an item)
                done = text.startswith(TICK)
                body = text.lstrip("".join(MARKERS)).strip()
                head, _, rest = body.partition(" ")
                if head[:-1].isdigit() and head[-1:] in (".", ")") and rest:
                    body = rest.strip()
                if body:
                    if not model.get("sections"):
                        model.setdefault("sections", []).append({"heading": "Notes", "items": []})
                    model["sections"][-1]["items"].append({"text": body, "done": done})
            b = b.next()
        if "sections" in model:
            kept = [s for s in model["sections"] if s["items"]]
            model["sections"] = kept or model["sections"][:1]
        return model

    def _maybe_first_save(self) -> None:
        if not self._stream_done or self._queue or self._typing is not None or self._done_path is not None or self._ended == "failed":
            return
        self._save(first=True)

    def _save(self, first: bool) -> None:
        if self._save_fn is None:
            return
        try:
            path = self._save_fn(self.current_model(), first)
        except Exception as exc:
            self.note_lbl.setText(f"Couldn't save: {str(exc)[:120]}")
            return
        if path is None:
            return
        if first:
            self._done_path = Path(path)
            self._ended = self._ended or "saved"
            self._show_done()
        else:
            self.note_lbl.setText("All changes saved.")

    def _show_done(self) -> None:
        stopped = self._ended == "stopped"
        if self._is_table:
            self.status_lbl.setText("Sunny stopped." if stopped else "Sunny's done.")
        else:
            self.status_lbl.setText(("Sunny stopped. " if stopped else "Sunny's done. ") + "Keep editing, it saves automatically.")
        self.where_lbl.setText(f"{self._done_path.parent.name} › {self._done_path.name}")
        self.note_lbl.setText(self._summary or "Changes save to the file as you type.")
        self.setWindowTitle(f"{self._done_path.stem}: written with Sunny")
        self.stop_btn.setVisible(False)
        for b in (self.open_btn, self.reveal_btn, self.close_btn):
            b.setVisible(True)
        self._blink.stop()
        self._toggle_dot(force=True)

    def set_summary(self, summary: str) -> None:
        self._summary = summary
        if self._done_path is not None:
            self.note_lbl.setText(summary)

    def fail(self, message: str) -> None:
        if message == "stopped":
            return  # Stop keeps the page (see _on_stop)
        self._ended = "failed"
        self._typer.stop()
        self._queue.clear()
        self.status_lbl.setText("Sunny couldn't finish writing.")
        self.note_lbl.setText(message[:200])
        self.stop_btn.setVisible(False)
        self.close_btn.setVisible(True)
        self._blink.stop()
        self._toggle_dot(force=True)

    def _on_stop(self) -> None:
        """Stop Sunny; keep (and save) everything on the page, yours and Sunny's."""
        self.stop_requested.emit()
        self._ended = "stopped"
        self._typer.stop()
        self._loading = True
        if self._typing is not None:
            rest = self._typing["text"][self._typing["shown"]:]
            if rest:
                self._agent.insertText(rest)  # finish the line Sunny was on
            self._typing = None
        # lines Sunny already wrote but hadn't typed out yet: put them on the page now, not lose them
        for kind, value in self._queue:
            if kind in ("heading", "item", "paragraph"):
                self._insert_now(kind, str(value))
        self._queue.clear()
        self._loading = False
        self._stream_done = True
        if self._done_path is None:
            self._save(first=True)

    def _open_clicked(self) -> None:
        if self._done_path is None:
            return
        if self._autosave.isActive():
            self._autosave.stop()
            self._save(first=False)
        self.open_requested.emit(str(self._done_path))

    def load_model(self, model: Dict[str, Any]) -> None:
        """Sunny changed the document by voice ("add sunscreen to it"): show the new version."""
        if self._typer.isActive() or self._is_table:
            return
        self._loading = True
        self.page.clear()
        self._spec["title"] = model.get("title", self._spec.get("title"))
        self._start_page()
        self._loading = True
        for sec in model.get("sections", []):
            self._insert_now("heading", sec["heading"])
            for it in sec["items"]:
                self._insert_now("item", it["text"], done=bool(it.get("done")))
        for para in model.get("paragraphs", []):
            self._insert_now("paragraph", para)
        self._loading = False

    def _insert_now(self, kind: str, text: str, done: bool = False) -> None:
        self._begin_block(kind, text)
        self._agent.insertText(self._typing["text"] if self._typing else text)
        self._typing = None
        if done and self._agent.block().text().startswith(BOX):
            self.toggle_block(self._agent.block())

    def open_existing(self, path: Path, model: Dict[str, Any]) -> None:
        """Edit a document that already exists: no writing to watch, just the page, saving as you type."""
        self._stream_done = True
        self.load_model(model)
        self._done_path = Path(path)
        self._ended = "saved"
        self._show_done()
        self.status_lbl.setText("Editing together. Changes save automatically.")
        self.note_lbl.setText("Type in the page, or tell Sunny what to change.")
        self.setWindowTitle(f"{self._done_path.stem}: editing with Sunny")

    @property
    def done_path(self) -> Optional[Path]:
        return self._done_path

    def closeEvent(self, event) -> None:  # noqa: N802
        if not self._ended and self._done_path is None:
            self._on_stop()  # closing while Sunny writes keeps what's there
        elif self._autosave.isActive():
            self._autosave.stop()
            self._save(first=False)
        self._typer.stop()
        self._blink.stop()
        super().closeEvent(event)
