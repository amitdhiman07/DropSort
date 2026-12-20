"""The next Mac, file, Mail, and reading phrases route and stay off the live Mac."""

from __future__ import annotations

from datetime import datetime
from types import SimpleNamespace

from dropsort.agent.agent import AgentSession
from dropsort.agent.life_backends import Item
from dropsort.agent.rules_nlu import parse
from dropsort.agent.tools_ahead import (
    run_article_code_save,
    run_article_quiz,
    run_currency_convert,
    run_downloads_today,
    run_error_explain,
    run_file_copy,
    run_folder_make,
    run_meeting_cancel,
    run_password_make,
    run_quiz_answer,
    run_time_until,
)


def _host(tmp_path, **extra):
    data = dict(
        memory_store=SimpleNamespace(db_path=tmp_path / "sunny_memory.db"),
        config=SimpleNamespace(agent_confirm_risky=True),
    )
    data.update(extra)
    return SimpleNamespace(**data)


def test_ahead_phrases_route() -> None:
    assert parse("close this window").action == "window_close"
    assert parse("close this tab").args["action"] == "close"
    assert parse("set the volume to 30").args["level"] == 30
    assert parse("set brightness to 50").args["level"] == 50
    assert parse("volume up").args["value"] == "up"
    assert parse("clear the clipboard").action == "clipboard_clear"
    assert parse("screenshot a selection").args["mode"] == "selection"
    assert parse("screenshot the whole screen").args["mode"] == "screen"
    assert parse("take a screenshot").action == "screenshot_thing"
    assert parse("move this window to the other display").action == "window_display"
    assert parse("eject the disk").action == "eject_disk"
    assert parse("keyboard brightness up").args["value"] == "up"
    assert parse("create a folder called projects").args["name"] == "projects"
    assert parse("make a copy of this file").args["dest"] == "beside"
    assert parse("copy this file to downloads").args["dest"] == "downloads"
    assert parse("what did i download today").action == "downloads_today"
    assert parse("go to github.com").action == "open_site"
    assert parse("go to downloads").action == "launch_thing"
    assert parse("new window in chrome").args["action"] == "new_window"
    assert parse("reader mode").args["action"] == "reader"
    assert parse("unread emails").args["action"] == "unread"
    assert parse("mark this email as read").args["action"] == "read"
    assert parse("archive this email").args["action"] == "archive"
    assert parse("unread messages").action == "messages_unread"
    assert parse("check messages").action == "messages_unread"
    assert parse("cancel the 3pm meeting").args["when"] == "3pm"
    assert parse("quiz me on this article").action == "article_quiz"
    assert parse("save the code from this article").action == "article_code_save"
    assert parse("what does this error mean").args["mode"] == "explain"
    assert parse("debug this error").args["mode"] == "debug"
    assert parse("convert 10 usd to inr").args["target"] == "INR"
    assert parse("how long until 5pm").action == "time_until"
    assert parse("generate a password").action == "password_make"
    assert parse("check my mail").action == "mail_check"


def test_close_archive_and_cancel_ask_first(tmp_path) -> None:
    session = AgentSession(_host(tmp_path))
    for phrase, question in (
        ("close this window", "Close this window?"),
        ("archive this email", "Archive this email?"),
        ("cancel the 3pm meeting", "Cancel the 3pm meeting?"),
    ):
        intent, result = session.handle(phrase)
        assert intent.action == "confirm_needed", phrase
        assert result is not None and result.reply == question, phrase
        session.handle("no")


def test_folder_copy_downloads_and_password(tmp_path) -> None:
    host = SimpleNamespace(folder_root=str(tmp_path), downloads_dir=str(tmp_path), file_path="")
    made = run_folder_make(host, parse("create a folder called projects"), None)
    assert made.ok and (tmp_path / "projects").is_dir()

    source = tmp_path / "notes.txt"
    source.write_text("hello", encoding="utf-8")
    host.file_path = str(source)
    session = SimpleNamespace(last_paths=[])
    copied = run_file_copy(host, parse("make a copy of this file"), session)
    assert copied.ok and (tmp_path / "notes copy.txt").read_text(encoding="utf-8") == "hello"
    to_downloads = run_file_copy(host, parse("copy this file to downloads"), session)
    assert to_downloads.ok

    today = run_downloads_today(host, parse("what did i download today"), session)
    assert today.ok and "notes.txt" in today.reply

    password = run_password_make(SimpleNamespace(), parse("generate a password"), None)
    assert password.ok and password.reply.startswith("Password: ")
    assert len(password.reply.split(": ", 1)[1]) == 16


def test_quiz_code_error_currency_and_time(tmp_path, monkeypatch) -> None:
    from dropsort.agent import tools_more

    monkeypatch.setattr(tools_more, "_ask_model", lambda host, prompt, predict=280: "What stores the embedding?")
    session = SimpleNamespace(
        last_article={"title": "Search", "text": "pgvector stores the embedding.\n```python\nprint('hi')\n```"},
        quiz_answer="",
        last_paths=[],
    )
    asked = run_article_quiz(SimpleNamespace(), parse("quiz me on this article"), session)
    assert asked.ok and "embedding" in asked.reply
    session.quiz_answer = "pgvector"
    shown = run_quiz_answer(SimpleNamespace(), parse("show the answer"), session)
    assert shown.reply == "pgvector"

    saved = run_article_code_save(SimpleNamespace(code_dir=str(tmp_path)), parse("save the code from this article"), session)
    assert saved.ok
    assert "print('hi')" in (tmp_path / "Sunny article code.txt").read_text(encoding="utf-8")

    monkeypatch.setattr(tools_more, "_ask_model", lambda host, prompt, predict=280: "The database refused the connection.")
    explained = run_error_explain(
        SimpleNamespace(error_text="connection refused"),
        parse("what does this error mean"),
        SimpleNamespace(last_article=None),
    )
    assert explained.ok and "database" in explained.reply

    converted = run_currency_convert(
        SimpleNamespace(fx_rates={("USD", "INR"): 80}),
        parse("convert 10 usd to inr"),
        None,
    )
    assert converted.ok and converted.reply == "10 USD is 800 INR."

    until = run_time_until(SimpleNamespace(), parse("how long until 5pm"), None)
    assert until.ok and "until 5pm" in until.reply
    spaced = run_time_until(SimpleNamespace(), parse("how long until 5:30pm"), None)
    assert spaced.ok and "until" in spaced.reply


def test_cancel_meeting_uses_the_calendar(tmp_path) -> None:
    class Calendar:
        def __init__(self) -> None:
            self.deleted = []
            self.event = Item("e1", "Standup", datetime.now().replace(hour=15, minute=0, second=0, microsecond=0))

        def list_events(self, start, end):
            return [self.event]

        def delete_event(self, uid: str) -> None:
            self.deleted.append(uid)

    calendar = Calendar()
    host = _host(tmp_path, life_backend=calendar)
    session = AgentSession(host)
    intent, asked = session.handle("cancel the 3pm meeting")
    assert intent.action == "confirm_needed"
    assert calendar.deleted == []
    intent, done = session.handle("yes")
    assert done is not None and done.ok
    assert calendar.deleted == ["e1"]
    assert "Standup" in done.reply
