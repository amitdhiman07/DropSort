"""Next major capabilities route to the new actions, and risky ones ask first."""

from __future__ import annotations

from types import SimpleNamespace

from dropsort.agent.agent import AgentSession
from dropsort.agent.rules_nlu import parse
from dropsort.agent.tools_more import more_needs_confirm, run_compare_files


def test_major_phrases_route_to_the_new_actions() -> None:
    assert parse("paste that").args["action"] == "paste"
    assert parse("cut that").args["action"] == "cut"
    assert parse("find hello on this page").action == "find_page"
    assert parse("hide chrome").action == "hide_thing"
    assert parse("hide").action == "hide_agent"
    assert parse("move the window left").args["action"] == "left"
    assert parse("make the window bigger").args["action"] == "bigger"
    assert parse("take a screenshot").action == "screenshot_thing"
    assert parse("volume up").args["value"] == "up"
    assert parse("brightness down").args["action"] == "brightness"
    reduced = parse("Reduce the brightness by one")
    assert reduced.action == "system_thing"
    assert reduced.args["value"] == "down"
    assert reduced.args["steps"] == 1
    assert parse("increase the brightness by two").args["steps"] == 2
    assert parse("can you reduce the brightness by one").args["value"] == "down"
    assert parse("lower the brightness").args["action"] == "brightness"
    assert parse("wifi off").args["value"] == "off"
    assert parse("battery").action == "system_thing"
    assert parse("lock the screen").args["action"] == "lock"
    assert parse("check my mail").action == "mail_check"
    assert parse("reply to this email").action == "mail_reply"
    assert parse("text mom saying I am late").action == "send_message"
    assert parse("pause the music").action == "music_thing"
    assert parse("pause").action == "pause"
    assert parse("next song").args["action"] == "next"
    assert parse("summarize this page").action == "page_think"
    assert parse("translate this page").args["action"] == "translate"
    assert parse("explain this error").args["action"] == "explain"
    assert parse("fill Name with Amit").args["field"] == "name"
    assert parse("compare notes and readme").action == "compare_files"
    assert parse("restore invoice from trash").action == "restore_trash"
    assert parse("run ls in terminal").action == "terminal_run"
    assert parse("organize").action == "organize"
    assert parse("maximize terminal").action == "maximize_thing"


def test_risky_new_actions_ask_first() -> None:
    session = AgentSession(SimpleNamespace(config=SimpleNamespace(agent_confirm_risky=True)))
    for phrase, question in (
        ("lock the screen", "Lock the screen?"),
        ("wifi off", "Turn Wi-Fi off?"),
        ("text mom saying I am late", "Send that message to mom?"),
        ("run ls in terminal", "Run this in Terminal?\nls"),
        ("restore invoice from trash", "Put invoice back from the Trash?"),
    ):
        intent, result = session.handle(phrase)
        assert intent.action == "confirm_needed", phrase
        assert result.reply == question, phrase
        session.handle("no")


def test_compare_says_when_files_match(tmp_path) -> None:
    left = tmp_path / "notes.txt"
    right = tmp_path / "readme.txt"
    left.write_text("same\n", encoding="utf-8")
    right.write_text("same\n", encoding="utf-8")
    host = SimpleNamespace(config=SimpleNamespace(watch_dirs=[str(tmp_path)]), store=None)
    result = run_compare_files(
        host,
        parse("compare notes and readme"),
        SimpleNamespace(last_paths=[], last_records=[]),
    )
    assert result.ok
    assert "same" in result.reply


def test_confirm_questions() -> None:
    assert more_needs_confirm(parse("volume up")) is None
    assert more_needs_confirm(parse("lock the screen")) == "Lock the screen?"


def test_brightness_moves_one_step_and_reports_it(monkeypatch) -> None:
    from dropsort.agent import tools_more

    level = {"value": 0.50}

    def fake_level():
        return level["value"]

    def fake_set(target):
        level["value"] = target
        return True

    monkeypatch.setattr(tools_more, "_brightness_level", fake_level)
    monkeypatch.setattr(tools_more, "_set_brightness", fake_set)
    result = tools_more._brightness("down", 1)
    assert result.ok
    assert level["value"] < 0.50
    assert "one step" in result.reply
    level["value"] = 0.50
    raised = tools_more._brightness("up", 2)
    assert raised.ok
    assert level["value"] > 0.50
