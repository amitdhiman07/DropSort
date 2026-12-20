"""Lock, files, Mail, Notes, and short asks route and stay off the live Mac."""

from __future__ import annotations

import os
from datetime import datetime, timedelta
from types import SimpleNamespace

from dropsort.agent.agent import AgentSession
from dropsort.agent.life_backends import Item
from dropsort.agent.rules_nlu import parse
from dropsort.agent.tools_step import (
    run_article_steps,
    run_coin_flip,
    run_compress_file,
    run_copy_documents,
    run_days_until,
    run_define_word,
    run_image_rotate,
    run_meeting_move,
    run_radio_status,
    run_selection_note,
    run_stopwatch,
    run_translate_text,
)


def _host(tmp_path, **extra):
    data = dict(
        memory_store=SimpleNamespace(db_path=tmp_path / "sunny_memory.db"),
        config=SimpleNamespace(agent_confirm_risky=True),
    )
    data.update(extra)
    return SimpleNamespace(**data)


def test_step_phrases_route() -> None:
    assert parse("lock").args["action"] == "lock"
    assert parse("quit this").action == "quit_front"
    assert parse("turn the display off").action == "display_off"
    assert parse("launchpad").action == "open_launchpad"
    assert parse("notification center").action == "notification_center"
    assert parse("show hidden files").action == "hidden_files"
    assert parse("start a stopwatch").args["action"] == "start"
    assert parse("stop the stopwatch").args["action"] == "stop"
    assert parse("pause").action == "pause"
    assert parse("is bluetooth on").args["which"] == "bluetooth"
    assert parse("is wifi on").args["which"] == "wifi"
    assert parse("what is using the cpu").action == "cpu_users"
    assert parse("rename this file").action == "rename_ask"
    assert parse("rename this file to notes").action == "rename_file"
    assert parse("where is this file").action == "where_file"
    assert parse("compress this file").action == "compress_file"
    assert parse("copy this file to documents").action == "copy_documents"
    assert parse("what did i download yesterday").action == "downloads_yesterday"
    assert parse("save this image").action == "save_image"
    assert parse("ocr this").action == "image_ocr"
    assert parse("rotate this image").action == "image_rotate"
    assert parse("what is the page title").action == "page_title"
    assert parse("save this page as html").action == "page_html"
    assert parse("make the text bigger").action == "text_bigger"
    assert parse("write an email").action == "mail_blank"
    assert parse("delete this email").action == "mail_delete"
    assert parse("message mom").args["who"] == "mom"
    assert parse("text mom hello").action == "send_message"
    assert parse("move the meeting to 4").args["when"] == "4"
    assert parse("add milk to my reminders").action == "reminder_add"
    assert parse("save the selection to notes").action == "selection_note"
    assert parse("what does this code do").action == "code_explain"
    assert parse("extract the steps from this article").action == "article_steps"
    assert parse("run this code").action == "code_run"
    assert parse("organize").action == "organize"
    assert parse("days until friday").action == "days_until"
    assert parse("how many days until friday").action == "days_until"
    assert parse("define serendipity").args["word"] == "serendipity"
    assert parse("translate hello to spanish").args["lang"] == "Spanish"
    assert parse("translate this page to hindi").action == "page_think"
    assert parse("flip a coin").action == "coin_flip"


def test_risky_step_actions_ask_first(tmp_path) -> None:
    session = AgentSession(_host(tmp_path))
    for phrase, question in (
        ("lock", "Lock the screen?"),
        ("quit this", "Quit this app?"),
        ("delete this email", "Delete this email?"),
        ("move the meeting to 4", "Move the meeting to 4?"),
        ("save the selection to notes", "Save the selection to Notes?"),
        ("run this code", "Run this code?"),
    ):
        intent, result = session.handle(phrase)
        assert intent.action == "confirm_needed", phrase
        assert result is not None and result.reply == question, phrase
        session.handle("no")


def test_file_image_and_everyday_actions(tmp_path, monkeypatch) -> None:
    from PIL import Image

    from dropsort.agent import tools_more

    source = tmp_path / "notes.txt"
    source.write_text("hello", encoding="utf-8")
    host = SimpleNamespace(file_path=str(source), documents_dir=str(tmp_path / "Documents"))
    session = SimpleNamespace(last_paths=[])
    zipped = run_compress_file(host, parse("compress this file"), session)
    assert zipped.ok and (tmp_path / "notes.txt.zip").is_file()
    copied = run_copy_documents(host, parse("copy this file to documents"), session)
    assert copied.ok and (tmp_path / "Documents" / "notes.txt").is_file()

    image = tmp_path / "shot.png"
    Image.new("RGB", (12, 8), "#ffffff").save(image)
    rotated = run_image_rotate(SimpleNamespace(image_path=str(image)), parse("rotate this image"), None)
    assert rotated.ok and (tmp_path / "shot rotated.png").is_file()

    watch = SimpleNamespace(stopwatch_started=None)
    started = run_stopwatch(SimpleNamespace(), parse("start a stopwatch"), watch)
    assert started.ok and watch.stopwatch_started
    stopped = run_stopwatch(SimpleNamespace(), parse("stop the stopwatch"), watch)
    assert stopped.ok and "Stopwatch stopped" in stopped.reply

    radio = run_radio_status(SimpleNamespace(wifi_on=True), parse("is wifi on"), None)
    assert radio.reply == "Wi-Fi is on."
    days = run_days_until(SimpleNamespace(), parse("days until friday"), None)
    assert days.ok and "until friday" in days.reply
    coin = run_coin_flip(SimpleNamespace(), parse("flip a coin"), None)
    assert coin.reply in {"Heads.", "Tails."}

    monkeypatch.setattr(tools_more, "_ask_model", lambda host, prompt, predict=280: "A lucky discovery.")
    defined = run_define_word(SimpleNamespace(), parse("define serendipity"), None)
    assert defined.ok and "lucky" in defined.reply
    monkeypatch.setattr(tools_more, "_ask_model", lambda host, prompt, predict=280: "Hola")
    translated = run_translate_text(SimpleNamespace(), parse("translate hello to spanish"), None)
    assert translated.reply == "Hola"

    steps = run_article_steps(
        SimpleNamespace(),
        parse("extract the steps from this article"),
        SimpleNamespace(last_article={"text": "1. Open the file\n2. Save the result"}),
    )
    assert steps.ok and "Open the file" in steps.reply


def test_notes_and_meeting_move_ask_then_save(tmp_path) -> None:
    class Life:
        name = "test"

        def __init__(self) -> None:
            self.notes = []
            self.moved = []
            start = datetime.now().replace(hour=15, minute=0, second=0, microsecond=0)
            self.event = Item("e1", "Standup", start, start + timedelta(hours=1))

        def add_note(self, title: str, body: str) -> str:
            self.notes.append((title, body))
            return "n1"

        def list_events(self, start, end):
            return [self.event]

        def move_event(self, uid, start, end) -> None:
            self.moved.append((uid, start.hour))

    life = Life()
    host = _host(tmp_path, life_backend=life, selection_text="Buy milk")
    session = AgentSession(host)
    intent, asked = session.handle("save the selection to notes")
    assert intent.action == "confirm_needed" and life.notes == []
    intent, saved = session.handle("yes")
    assert saved is not None and saved.ok
    assert life.notes == [("Buy milk", "Buy milk")]

    intent, asked = session.handle("move the meeting to 4")
    assert intent.action == "confirm_needed" and life.moved == []
    intent, moved = session.handle("yes")
    assert moved is not None and moved.ok
    assert life.moved == [("e1", 16)]
    assert os.environ.get("PYTEST_CURRENT_TEST")
