"""The remaining everyday capabilities route, calculate, and ask before risky actions."""

from __future__ import annotations

from types import SimpleNamespace

from dropsort.agent.agent import AgentSession
from dropsort.agent.rules_nlu import parse
from dropsort.agent.tools_batch import (
    batch_needs_confirm,
    run_article_code,
    run_calculate_thing,
    run_copy_desktop,
    run_ip_address,
    run_page_aloud,
    run_print_document,
    run_translate_selection,
)


def _host(tmp_path, **extra):
    data = dict(
        memory_store=SimpleNamespace(db_path=tmp_path / "sunny_memory.db"),
        config=SimpleNamespace(agent_confirm_risky=True),
    )
    data.update(extra)
    return SimpleNamespace(**data)


def test_remaining_phrases_route() -> None:
    assert parse("write code from this article").action == "article_code"
    assert parse("use this article").action == "article_code"
    assert parse("turn off wifi").args == {"action": "wifi", "value": "off"}
    assert parse("turn on wifi").args["value"] == "on"
    assert parse("wifi off").args["value"] == "off"
    assert parse("turn on do not disturb").args == {"action": "dnd", "value": "on"}
    assert parse("turn off do not disturb").args["value"] == "off"
    assert parse("do not disturb").args["value"] == "on"
    assert parse("mute the mac").args == {"action": "volume", "value": "mute"}
    assert parse("unmute the mac").args["value"] == "unmute"
    assert parse("mute").action == "mute_replies"
    assert parse("mute the sound").action == "media_screen"
    assert parse("redo that").action == "redo_thing"
    assert parse("read this page aloud").action == "page_aloud"
    assert parse("read this page").action == "read_screen"
    assert parse("show the desktop").action == "desktop_thing"
    assert parse("show the desktop").args["action"] == "show"
    assert parse("next desktop").args["action"] == "next"
    assert parse("previous desktop").args["action"] == "previous"
    assert parse("split screen").args["action"] == "split"
    assert parse("calculate 15% of 240").action == "calculate_thing"
    assert parse("what is my ip address").action == "ip_address"
    assert parse("translate the selected text").action == "translate_selection"
    assert parse("translate the selection to spanish").args["lang"] == "Spanish"
    assert parse("print this document").action == "print_document"
    assert parse("print this page").args["action"] == "print"
    assert parse("copy this file to the desktop").action == "copy_desktop"
    assert parse("airdrop this file").action == "airdrop_file"
    assert parse("mission control").args["action"] == "mission"
    assert parse("save the summary to notes").action == "summary_note"


def test_print_and_airdrop_ask_first(tmp_path) -> None:
    session = AgentSession(_host(tmp_path))
    for phrase, question in (
        ("turn off wifi", "Turn Wi-Fi off?"),
        ("print this document", "Print this document?"),
        ("airdrop this file", "AirDrop this file?"),
    ):
        intent, result = session.handle(phrase)
        assert intent.action == "confirm_needed", phrase
        assert result is not None and result.reply == question, phrase
        session.handle("no")
    assert batch_needs_confirm(parse("copy this file to the desktop")) is None
    assert parse("turn on wifi").args["value"] == "on"


def test_calculate_percent_and_product() -> None:
    percent = run_calculate_thing(SimpleNamespace(), parse("calculate 15% of 240"), None)
    assert percent.ok and percent.reply == "36."
    product = run_calculate_thing(SimpleNamespace(), parse("calculate 12 * 8"), None)
    assert product.ok and product.reply == "96."
    bad = run_calculate_thing(SimpleNamespace(), parse("calculate 8 / 0"), None)
    assert not bad.ok


def test_ip_uses_the_local_address(tmp_path) -> None:
    result = run_ip_address(SimpleNamespace(ip_address="192.168.1.20"), parse("what is my ip address"), None)
    assert result.ok
    assert result.reply == "Your IP address is 192.168.1.20."


def test_code_translate_and_aloud_use_saved_text(monkeypatch) -> None:
    from dropsort.agent import tools_more

    monkeypatch.setattr(
        tools_more,
        "_ask_model",
        lambda host, prompt, predict=280: "def connect():\n    return 'pgvector'",
    )
    session = SimpleNamespace(
        last_article={"title": "Job search", "text": "Use pgvector to store the embedding."},
        last_summary=None,
    )
    code = run_article_code(SimpleNamespace(), parse("write code from this article"), session)
    assert code.ok
    assert "pgvector" in code.reply

    monkeypatch.setattr(tools_more, "_ask_model", lambda host, prompt, predict=280: "Hola")
    translated = run_translate_selection(
        SimpleNamespace(selection_text="Hello"),
        parse("translate the selection to spanish"),
        None,
    )
    assert translated.ok and translated.reply == "Hola"

    spoken = run_page_aloud(SimpleNamespace(), parse("read this page aloud"), session)
    assert spoken.ok
    assert "pgvector" in spoken.speak
    assert "pgvector" in spoken.reply


def test_copy_and_print_use_the_named_file(tmp_path) -> None:
    source = tmp_path / "notes.txt"
    source.write_text("hello", encoding="utf-8")
    desktop = tmp_path / "Desktop"
    host = SimpleNamespace(file_path=str(source), desktop_dir=str(desktop))
    session = SimpleNamespace(last_paths=[])
    copied = run_copy_desktop(host, parse("copy this file to the desktop"), session)
    assert copied.ok
    assert (desktop / "notes.txt").read_text(encoding="utf-8") == "hello"
    again = run_copy_desktop(host, parse("copy this file to the desktop"), session)
    assert again.ok
    assert (desktop / "notes copy.txt").is_file()

    printed = run_print_document(host, parse("print this document"), session)
    assert printed.ok
    assert "notes.txt" in printed.reply
