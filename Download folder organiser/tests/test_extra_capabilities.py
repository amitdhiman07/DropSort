"""Mac status, browser, files, and short asks route and stay off the live Mac."""

from __future__ import annotations

from datetime import date, timedelta
from types import SimpleNamespace

from pypdf import PdfWriter

from dropsort.agent.agent import AgentSession
from dropsort.agent.rules_nlu import parse
from dropsort.agent.tools_extra import (
    run_day_of,
    run_die_roll,
    run_file_append,
    run_largest_file,
    run_pdf_compress,
    run_pdf_split,
    run_random_number,
    run_say_again,
    run_selection_case,
    run_spell_word,
    run_speech_rate,
    run_synonym_word,
    run_time_in,
    run_unit_convert,
    run_word_count,
)
from dropsort.agent.tools_step import run_days_until


def _host(tmp_path, **extra):
    data = dict(
        memory_store=SimpleNamespace(db_path=tmp_path / "sunny_memory.db"),
        config=SimpleNamespace(agent_confirm_risky=True),
    )
    data.update(extra)
    return SimpleNamespace(**data)


def test_extra_phrases_route() -> None:
    assert parse("quit this app").action == "quit_front"
    assert parse("quit this").action == "quit_front"
    assert parse("screenshot an area").args["mode"] == "selection"
    assert parse("screenshot a selection").args["mode"] == "selection"
    assert parse("set keyboard brightness to 50").args["level"] == 50
    assert parse("keyboard brightness up").args["value"] == "up"
    assert parse("do not disturb until 5").args["when"] == "5"
    assert parse("do not disturb").args["action"] == "dnd"
    assert parse("night shift off").args["value"] == "off"
    assert parse("turn off night shift").args["value"] == "off"
    assert parse("battery health").action == "battery_health"
    assert parse("battery").args["action"] == "battery"
    assert parse("how much memory is free").action == "memory_free"
    assert parse("what macos version").action == "macos_version"
    assert parse("is the charger connected").action == "charger_status"
    assert parse("mute the microphone").args["value"] == "mute"
    assert parse("unmute the microphone").args["value"] == "unmute"
    assert parse("unmute").action == "unmute_replies"
    assert parse("restart finder").action == "finder_restart"
    assert parse("spotlight").action == "open_spotlight"
    assert parse("play").args["action"] == "play"
    assert parse("play music").args["action"] == "play"
    assert parse("next").args["action"] == "next"
    assert parse("next song").args["action"] == "next"
    assert parse("skip 10 seconds").args["action"] == "skip"
    assert parse("turn on captions").args["action"] == "captions"
    assert parse("next video").args["action"] == "next"
    assert parse("open history").args["action"] == "history"
    assert parse("show bookmarks").args["action"] == "bookmarks"
    assert parse("bookmark this").args["action"] == "bookmark"
    assert parse("find next").args["action"] == "find_next"
    assert parse("find next on this page").action == "find_page"
    assert parse("download this page").action == "page_download"
    assert parse("split this pdf").action == "pdf_split"
    assert parse("compress this pdf").action == "pdf_compress"
    assert parse("extract text from this pdf").action == "pdf_read"
    assert parse("unzip notes").args["action"] == "unzip"
    assert parse("what is the largest file").action == "largest_file"
    assert parse("count words in this file").action == "word_count"
    assert parse("append hello to notes.txt").args["name"] == "notes.txt"
    assert parse("say that again").action == "say_again"
    assert parse("speak slower").args["value"] == "slower"
    assert parse("speak faster").args["value"] == "faster"
    assert parse("what time is it in london").args["city"] == "london"
    assert parse("what time is it").args["kind"] == "time"
    assert parse("days until christmas").args["when"] == "christmas"
    assert parse("how many days until new year").args["when"] == "new year"
    assert parse("days until friday").action == "days_until"
    assert parse("what day is friday").args["when"] == "friday"
    assert parse("what day is christmas").args["when"] == "christmas"
    assert parse("roll a die").action == "die_roll"
    assert parse("random number between 1 and 10").args["high"] == 10
    assert parse("convert 5 km to miles").args["target"] == "mile"
    assert parse("convert 10 kg to pounds").args["source"] == "kg"
    assert parse("spell necessary").args["word"] == "necessary"
    assert parse("synonym for happy").args["word"] == "happy"
    assert parse("uppercase the selection").args["value"] == "upper"
    assert parse("what is my local ip").action == "ip_address"
    assert parse("what is my ip address").action == "ip_address"
    assert parse("organize").action == "organize"


def test_quit_this_app_asks_first(tmp_path) -> None:
    session = AgentSession(_host(tmp_path))
    intent, result = session.handle("quit this app")
    assert intent.action == "confirm_needed"
    assert result is not None and result.reply == "Quit this app?"
    session.handle("no")


def test_files_pdf_and_everyday_actions(tmp_path, monkeypatch) -> None:
    notes = tmp_path / "notes.txt"
    notes.write_text("one two three", encoding="utf-8")
    host = SimpleNamespace(file_path=str(notes), downloads_dir=str(tmp_path))
    counted = run_word_count(host, parse("count words in this file"), None)
    assert counted.ok and "3 words" in counted.reply
    appended = run_file_append(host, parse("append hello to notes.txt"), None)
    assert appended.ok and notes.read_text(encoding="utf-8").endswith("hello\n")

    big = tmp_path / "big.bin"
    big.write_bytes(b"x" * 80)
    largest = run_largest_file(SimpleNamespace(downloads_dir=str(tmp_path)), parse("what is the largest file"), None)
    assert largest.ok and "big.bin" in largest.reply

    pdf = tmp_path / "pages.pdf"
    writer = PdfWriter()
    writer.add_blank_page(width=200, height=200)
    writer.add_blank_page(width=200, height=200)
    with pdf.open("wb") as handle:
        writer.write(handle)
    pdf_host = SimpleNamespace(pdf_path=str(pdf), file_path=str(pdf))
    split = run_pdf_split(pdf_host, parse("split this pdf"), None)
    assert split.ok and (tmp_path / "pages page 1.pdf").is_file()
    compressed = run_pdf_compress(pdf_host, parse("compress this pdf"), None)
    assert compressed.ok and (tmp_path / "pages compressed.pdf").is_file()

    clock = run_time_in(SimpleNamespace(), parse("what time is it in london"), None)
    assert clock.ok and "London" in clock.reply
    friday = run_day_of(SimpleNamespace(), parse("what day is friday"), None)
    assert friday.ok and "Friday" in friday.reply
    christmas = run_days_until(SimpleNamespace(), parse("days until christmas"), None)
    today = date.today()
    target = date(today.year, 12, 25)
    if target < today:
        target = date(today.year + 1, 12, 25)
    days = (target - today).days
    if days == 0:
        assert "today" in christmas.reply
    else:
        assert str(days) in christmas.reply
    rolled = run_die_roll(SimpleNamespace(), parse("roll a die"), None)
    assert rolled.reply.rstrip(".") in {"1", "2", "3", "4", "5", "6"}
    picked = run_random_number(SimpleNamespace(), parse("random number between 1 and 10"), None)
    assert 1 <= int(picked.reply.rstrip(".")) <= 10
    miles = run_unit_convert(SimpleNamespace(), parse("convert 5 km to miles"), None)
    assert miles.ok and "mile" in miles.reply
    spelled = run_spell_word(SimpleNamespace(), parse("spell necessary"), None)
    assert spelled.reply == "N-E-C-E-S-S-A-R-Y"

    monkeypatch.setattr("dropsort.agent.tools_more._ask_model", lambda host, prompt, predict=280: "glad")
    synonym = run_synonym_word(SimpleNamespace(), parse("synonym for happy"), None)
    assert synonym.reply == "glad"

    changed = run_selection_case(SimpleNamespace(selection_text="Buy milk"), parse("uppercase the selection"), None)
    assert changed.reply == "BUY MILK"

    session = SimpleNamespace(last_result=SimpleNamespace(reply="Battery 80%.", speak="Battery 80%."), speech_rate=178)
    again = run_say_again(SimpleNamespace(), parse("say that again"), session)
    assert again.reply == "Battery 80%."
    slower = run_speech_rate(SimpleNamespace(), parse("speak slower"), session)
    assert slower.ok and session.speech_rate == 153
    assert timedelta(days=0).days == 0
