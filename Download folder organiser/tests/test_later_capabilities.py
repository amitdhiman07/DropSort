"""Mac, browser, file, and everyday asks route and stay off the live Mac."""

from __future__ import annotations

from datetime import datetime, timedelta
from types import SimpleNamespace

from PIL import Image
from pypdf import PdfWriter

from dropsort.agent.agent import AgentSession
from dropsort.agent.life_backends import Item
from dropsort.agent.rules_nlu import parse
from dropsort.agent.tools_later import (
    run_count_to,
    run_date_ask,
    run_download_rename,
    run_downloads_recent,
    run_image_edit,
    run_image_translate,
    run_note_delete_last,
    run_note_latest,
    run_pdf_lock,
    run_pdf_merge_these,
    run_pomodoro,
    run_reminder_delete,
    run_speak_selection,
    run_tip_calc,
)


def _host(tmp_path, **extra):
    data = dict(
        memory_store=SimpleNamespace(db_path=tmp_path / "sunny_memory.db"),
        config=SimpleNamespace(agent_confirm_risky=True),
    )
    data.update(extra)
    return SimpleNamespace(**data)


def test_later_phrases_route() -> None:
    assert parse("what is my mac name").action == "mac_name"
    assert parse("how long has this mac been on").action == "mac_uptime"
    assert parse("what is using memory").action == "memory_users"
    assert parse("what usb devices are connected").action == "usb_devices"
    assert parse("are my airpods connected").action == "airpods_status"
    assert parse("wake the display").action == "display_wake"
    assert parse("sleep the display").action == "display_off"
    assert parse("turn the display off").action == "display_off"
    assert parse("force quit this app").action == "force_quit"
    assert parse("log out").action == "log_out"
    assert parse("new finder window").action == "finder_window"
    assert parse("emoji picker").action == "emoji_picker"
    assert parse("show emoji").action == "emoji_picker"
    assert parse("app switcher").action == "app_switcher"
    assert parse("activity monitor").action == "activity_monitor"
    assert parse("open activity monitor").action == "activity_monitor"
    assert parse("wifi settings").action == "wifi_settings"
    assert parse("recent downloads").action == "downloads_recent"
    assert parse("reveal downloads").action == "downloads_reveal"
    assert parse("rename the latest download").action == "download_rename"
    assert parse("what timers are running").action == "timer_status"
    assert parse("how much time is left").action == "timer_status"
    assert parse("cancel the alarm").action == "alarm_cancel"
    assert parse("do not disturb for 25 minutes").args["when"] == "25 minutes"
    assert parse("start a pomodoro").action == "pomodoro"
    assert parse("focus for 25 minutes").action == "pomodoro"
    assert parse("pause").action == "pause"
    assert parse("battery saver").args["action"] == "lowpower"
    assert parse("low power mode").args["action"] == "lowpower"
    assert parse("screenshot this window").action == "screenshot_thing"
    assert parse("make the text smaller").action == "text_smaller"
    assert parse("speak the selection").action == "speak_selection"
    assert parse("read the selection").action == "screen_next"
    assert parse("what's playing").args["action"] == "now"
    assert parse("shuffle music").args["action"] == "shuffle"
    assert parse("repeat music").args["action"] == "repeat"
    assert parse("private window").args["action"] == "private"
    assert parse("reset the zoom").args["action"] == "reset_zoom"
    assert parse("hard reload").args["action"] == "hard_reload"
    assert parse("scroll to top").args["direction"] == "top"
    assert parse("scroll to the top").args["direction"] == "top"
    assert parse("start screen recording").args["action"] == "record"
    assert parse("stop recording").action == "record_stop"
    assert parse("record the screen").args["action"] == "record"
    assert parse("start dictation").action == "dictation_start"
    assert parse("crop this image").args["action"] == "crop"
    assert parse("convert this image to pdf").args["action"] == "pdf"
    assert parse("convert this image to jpeg").args["action"] == "jpeg"
    assert parse("resize this image").args["action"] == "resize"
    assert parse("merge these pdfs").action == "pdf_merge_these"
    assert parse("merge invoices and receipt").args["action"] == "merge"
    assert parse("password protect this pdf").action == "pdf_lock"
    assert parse("search the web for python").args["query"] == "python"
    assert parse("search for python").action == "search"
    assert parse("search mail for invoice").args["query"] == "invoice"
    assert parse("mark all as read").action == "mail_mark_all"
    assert parse("captions").args["action"] == "captions"
    assert parse("save page as html").action == "page_html"
    assert parse("make text bigger").action == "text_bigger"
    assert parse("mark milk as done").args["query"] == "milk"
    assert parse("complete the reminder milk").action == "reminder_done"
    assert parse("delete the last note").action == "note_delete_last"
    assert parse("delete the reminder milk").args["query"] == "milk"
    assert parse("open with preview").action == "open_preview"
    assert parse("translate this image").action == "image_translate"
    assert parse("read my latest note").action == "note_latest"
    assert parse("show the dock").action == "show_dock"
    assert parse("show sunny").action == "show_sunny"
    assert parse("count to 10").args["n"] == 10
    assert parse("go to desktop").args["place"] == "desktop"
    assert parse("open desktop").action == "launch_thing"
    assert parse("calculator").args["place"] == "calculator"
    assert parse("clock").args["place"] == "clock"
    assert parse("what date is it").args["when"] == "today"
    assert parse("what day is tomorrow").args["when"] == "tomorrow"
    assert parse("what day was yesterday").args["when"] == "yesterday"
    assert parse("next meeting").args["next_only"] is True
    assert parse("cancel the meeting").action == "meeting_cancel_next"
    assert parse("forward this email").action == "mail_forward"
    assert parse("flag this email").action == "mail_flag"
    assert parse("tip on 40").args["amount"] == 40
    assert parse("organize").action == "organize"
    assert parse("quit this app").action == "quit_front"


def test_risky_later_actions_ask_first(tmp_path) -> None:
    session = AgentSession(_host(tmp_path))
    for phrase, question in (
        ("force quit this app", "Force quit this app?"),
        ("log out", "Log out?"),
        ("delete the last note", "Delete the last note?"),
        ("delete the reminder milk", "Delete the reminder milk?"),
        ("cancel the meeting", "Cancel the next meeting?"),
        ("start screen recording", "Record the screen for 20 seconds?"),
    ):
        intent, result = session.handle(phrase)
        assert intent.action == "confirm_needed", phrase
        assert result is not None and result.reply == question, phrase
        session.handle("no")


def test_files_notes_and_everyday_actions(tmp_path, monkeypatch) -> None:
    older = tmp_path / "old.txt"
    newer = tmp_path / "new.txt"
    older.write_text("old", encoding="utf-8")
    newer.write_text("new", encoding="utf-8")
    host = SimpleNamespace(downloads_dir=str(tmp_path))
    recent = run_downloads_recent(host, parse("recent downloads"), None)
    assert recent.ok and "new.txt" in recent.reply
    session = SimpleNamespace(last_paths=[])
    named = run_download_rename(host, parse("rename the latest download"), session)
    assert named.ok and session.last_paths

    image = tmp_path / "shot.png"
    Image.new("RGB", (20, 10), "#336699").save(image)
    image_host = SimpleNamespace(image_path=str(image))
    cropped = run_image_edit(image_host, parse("crop this image"), None)
    assert cropped.ok and (tmp_path / "shot cropped.png").is_file()
    resized = run_image_edit(image_host, parse("resize this image"), None)
    assert resized.ok and (tmp_path / "shot smaller.png").is_file()
    jpeg = run_image_edit(image_host, parse("convert this image to jpeg"), None)
    assert jpeg.ok and (tmp_path / "shot.jpg").is_file()
    pdf = run_image_edit(image_host, parse("convert this image to pdf"), None)
    assert pdf.ok and (tmp_path / "shot.pdf").is_file()

    left = tmp_path / "one.pdf"
    right = tmp_path / "two.pdf"
    for path in (left, right):
        writer = PdfWriter()
        writer.add_blank_page(width=200, height=200)
        with path.open("wb") as handle:
            writer.write(handle)
    merged = run_pdf_merge_these(SimpleNamespace(downloads_dir=str(tmp_path)), parse("merge these pdfs"), SimpleNamespace(last_paths=[]))
    assert merged.ok
    locked = run_pdf_lock(SimpleNamespace(pdf_path=str(left), file_path=str(left)), parse("password protect this pdf"), None)
    assert locked.ok and (tmp_path / "one locked.pdf").is_file()
    assert "password is" in locked.reply

    counted = run_count_to(SimpleNamespace(), parse("count to 10"), None)
    assert counted.reply.startswith("1, 2, 3")
    today = run_date_ask(SimpleNamespace(), parse("what date is it"), None)
    assert today.ok and datetime.now().strftime("%A") in today.reply
    tip = run_tip_calc(SimpleNamespace(), parse("tip on 40"), None)
    assert "6.00" in tip.reply
    spoken = run_speak_selection(SimpleNamespace(selection_text="Buy milk"), parse("speak the selection"), None)
    assert spoken.reply == "Buy milk"

    focus = SimpleNamespace()
    started = run_pomodoro(SimpleNamespace(), parse("start a pomodoro"), focus)
    assert started.ok and "Pomodoro" in started.reply

    class Life:
        name = "test"

        def __init__(self) -> None:
            self.notes = [Item("n1", "Shopping", notes="Buy milk")]
            self.reminders = [Item("r1", "milk")]
            start = datetime.now() + timedelta(hours=2)
            self.events = [Item("e1", "Standup", start, start + timedelta(hours=1))]
            self.deleted = []

        def find_notes(self, query: str, limit: int = 8):
            return list(self.notes)

        def delete_note(self, nid: str) -> None:
            self.deleted.append(nid)
            self.notes = [note for note in self.notes if note.id != nid]

        def list_reminders(self, start, end):
            return list(self.reminders)

        def delete_reminder(self, rid: str) -> None:
            self.deleted.append(rid)
            self.reminders = [item for item in self.reminders if item.id != rid]

        def list_events(self, start, end):
            return list(self.events)

        def delete_event(self, uid: str) -> None:
            self.deleted.append(uid)

    life = Life()
    note_host = SimpleNamespace(life_backend=life)
    latest = run_note_latest(note_host, parse("read my latest note"), None)
    assert latest.ok and "Shopping" in latest.reply
    deleted = run_note_delete_last(note_host, parse("delete the last note"), None)
    assert deleted.ok and life.notes == []
    removed = run_reminder_delete(note_host, parse("delete the reminder milk"), None)
    assert removed.ok and life.reminders == []

    monkeypatch.setattr("dropsort.agent.tools_more._ask_model", lambda host, prompt, predict=280: "Hello")
    translated = run_image_translate(
        SimpleNamespace(image_path=str(image), image_text="Bonjour"),
        parse("translate this image"),
        SimpleNamespace(),
    )
    assert translated.reply == "Hello"
