"""Pending screen actions: tabs, reading, copy, zoom, video, drag, mail, and files."""

from __future__ import annotations

from pathlib import Path
from types import SimpleNamespace

from dropsort.agent.rules_nlu import parse
from dropsort.agent.screen_look import FrontWindow, parse_percent
from dropsort.agent.tools_change import run_unsupported
from dropsort.agent.tools_mail import parse_send_mail
from dropsort.agent.tools_screen import (
    parse_drag,
    parse_edit,
    parse_media,
    parse_read,
    parse_tab,
    parse_view,
    run_edit_screen,
    run_media_screen,
    run_tab_screen,
    run_view_screen,
)


def test_pending_phrases_route_to_their_actions() -> None:
    assert parse("next tab").args["action"] == "next"
    assert parse("previous tab").args["action"] == "previous"
    assert parse("read this page").action == "read_screen"
    assert parse("copy that").args["action"] == "copy"
    assert parse("select all").args["action"] == "select_all"
    assert parse("zoom in").args["action"] == "zoom_in"
    assert parse("zoom out").args["action"] == "zoom_out"
    assert parse("full screen").args["action"] == "fullscreen"
    assert parse("pause the video").action == "media_screen"
    assert parse("play the video").args["action"] == "play"
    assert parse("mute the video").args["action"] == "mute"
    assert parse("drag the photo to the trash").action == "drag_screen"
    assert parse("send the email").action == "send_email"
    assert parse("pause").action == "pause"
    assert parse("mute").action == "mute_replies"
    assert parse("play the interview recording").action == "open_file"
    assert parse("show me the invoice").action == "search"


def test_parsers_keep_file_requests() -> None:
    assert parse_tab("next tab").args["action"] == "next"
    assert parse_read("read this page").action == "read_screen"
    assert parse_edit("copy that").args["action"] == "copy"
    assert parse_view("zoom in").args["action"] == "zoom_in"
    assert parse_media("pause the video").args["action"] == "pause"
    assert parse_drag("drag this to search").args["dest"] == "search"
    assert parse_send_mail("send the email").action == "send_email"
    assert parse_send_mail("send the invoice") is None


def test_next_tab_uses_the_shortcut(monkeypatch) -> None:
    from dropsort.agent import tools_screen

    window = FrontWindow(3, "Google Chrome", "Video", 44, 1400, 900)
    sent = []
    monkeypatch.setattr(tools_screen, "accessibility_trusted", lambda prompt=False: True)
    monkeypatch.setattr(tools_screen, "front_window", lambda: window)
    monkeypatch.setattr(tools_screen, "_nav_capture", lambda window: None)
    monkeypatch.setattr(tools_screen, "_nav_changed", lambda *args: True)
    monkeypatch.setattr(tools_screen, "_tab_shortcut", lambda pid, action: sent.append(action) or True)

    result = run_tab_screen(SimpleNamespace(), parse("next tab"), None)
    assert result.ok
    assert sent == ["next"]
    assert result.reply == "Next tab in Google Chrome."


def test_copy_and_zoom_send_shortcuts(monkeypatch) -> None:
    from dropsort.agent import tools_screen

    window = FrontWindow(3, "Google Chrome", "Video", 44, 1400, 900)
    chords = []
    monkeypatch.setattr(tools_screen, "accessibility_trusted", lambda prompt=False: True)
    monkeypatch.setattr(tools_screen, "front_window", lambda: window)
    monkeypatch.setattr(tools_screen, "_chord", lambda pid, code, **flags: chords.append((code, flags)) or True)

    copied = run_edit_screen(SimpleNamespace(), parse("copy that"), None)
    zoomed = run_view_screen(SimpleNamespace(), parse("zoom in"), None)
    assert copied.ok and copied.reply == "Copied."
    assert zoomed.ok and zoomed.speak == "Zoomed in."
    assert chords[0][0] == 8
    assert chords[1][0] == 24


def test_pause_video_clicks_pause(monkeypatch) -> None:
    from dropsort.agent.screen_click import Control
    from dropsort.agent import tools_screen

    window = FrontWindow(3, "Google Chrome", "Video", 44, 1400, 900)
    controls = [Control("Pause", "AXButton", 10, 10, 40, 24, handle=0)]
    pressed = []
    monkeypatch.setattr(tools_screen, "accessibility_trusted", lambda prompt=False: True)
    monkeypatch.setattr(tools_screen, "front_window", lambda: window)
    monkeypatch.setattr(tools_screen, "list_controls", lambda pid, title="": controls)
    monkeypatch.setattr(tools_screen, "press_control", lambda control: pressed.append(control.name) or True)
    monkeypatch.setattr(tools_screen, "release_controls", lambda items: None)

    result = run_media_screen(SimpleNamespace(), parse("pause the video"), None)
    assert result.ok
    assert pressed == ["Pause"]
    assert result.reply == "Paused the video."


def test_vision_percent_parser() -> None:
    assert parse_percent("42 61") == (42.0, 61.0)
    assert parse_percent("none") is None
    assert parse_percent("120 10") is None


def test_pdf_edit_opens_its_own_app(tmp_path: Path, monkeypatch) -> None:
    pdf = tmp_path / "scan.pdf"
    pdf.write_bytes(b"%PDF-1.4")
    opened = []
    monkeypatch.setattr("dropsort.platform_utils.open_file", lambda path: opened.append(path) or True)
    result = run_unsupported(SimpleNamespace(), SimpleNamespace(args={"path": str(pdf)}), None)
    assert result.ok
    assert opened == [pdf]
    assert "own app" in result.reply


def test_send_email_asks_first() -> None:
    from dropsort.agent.agent import AgentSession

    session = AgentSession(SimpleNamespace(config=SimpleNamespace(agent_confirm_risky=True)))
    intent, result = session.handle("send the email")
    assert intent.action == "confirm_needed"
    assert result.reply == "Send this email?"
