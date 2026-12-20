"""Sunny can look at the front window when asked, and only then."""

from __future__ import annotations

from pathlib import Path
from types import SimpleNamespace

from dropsort.agent.rules_nlu import parse
from dropsort.agent.screen_look import FrontWindow, front_window
from dropsort.agent.tools_screen import parse_look, run_look_screen


def test_look_phrases() -> None:
    for phrase in (
        "what's on my screen",
        "what is on the screen",
        "what am I looking at",
        "can you see my screen",
        "look at my screen",
        "describe this window",
        "what do you see",
        "show me what's on my screen",
    ):
        assert parse(phrase).action == "look_screen", phrase


def test_look_does_not_steal_file_commands() -> None:
    assert parse("look for the invoice").action != "look_screen"
    assert parse("find the screenshot").action != "look_screen"
    assert parse("what's on today").action != "look_screen"
    assert parse("show me the stripe invoice").action != "look_screen"
    assert parse_look("look at the invoice") is None


def test_front_window_skips_dropsort_and_overlays() -> None:
    windows = [
        FrontWindow(1, "Python", "", 9, 104, 104),
        FrontWindow(2, "Window Server", "Menubar", 1, 1470, 33),
        FrontWindow(3, "Google Chrome", "Inbox", 20, 1400, 900),
        FrontWindow(4, "Finder", "Downloads", 21, 800, 600),
    ]
    picked = front_window(windows)
    assert picked is not None
    assert picked.app == "Google Chrome"
    assert picked.title == "Inbox"


def test_look_reports_missing_permission(monkeypatch) -> None:
    monkeypatch.setattr(
        "dropsort.agent.tools_screen.look_once",
        lambda: (None, None, "I need Screen Recording to see your screen."),
    )
    result = run_look_screen(SimpleNamespace(config=None), parse("what's on my screen"), None)
    assert result.ok is False
    assert "Screen Recording" in result.reply


def test_look_describes_and_deletes_the_capture(tmp_path: Path, monkeypatch) -> None:
    shot = tmp_path / "front.png"
    shot.write_bytes(b"png")
    window = FrontWindow(3, "Google Chrome", "Inbox", 20, 1400, 900)
    monkeypatch.setattr("dropsort.agent.tools_screen.look_once", lambda: (window, shot, ""))
    monkeypatch.setattr(
        "dropsort.agent.tools_screen.describe_window",
        lambda config, image, win: "A mail inbox is open, with a message from Priya.",
    )
    removed = []
    monkeypatch.setattr("dropsort.agent.tools_screen.discard_capture", lambda path: removed.append(path))

    from dropsort.agent.screen_click import Control

    monkeypatch.setattr(
        "dropsort.agent.tools_screen.list_controls",
        lambda pid, title="": [
            Control("Search", "AXButton", 10, 10, 80, 24),
            Control("Delete", "AXButton", 10, 40, 80, 24),
            Control("Back", "AXButton", 10, 70, 40, 24),
        ],
    )
    monkeypatch.setattr("dropsort.agent.tools_screen.release_controls", lambda items: None)

    result = run_look_screen(SimpleNamespace(config=SimpleNamespace()), parse("look at my screen"), None)
    assert result.ok is True
    assert "Google Chrome" in result.reply
    assert "Priya" in result.reply
    assert result.speak == "Google Chrome."
    assert result.suggestions[0] == ("Look again", "what's on my screen")
    assert ("Click Search", "click Search") in result.suggestions
    assert all(label != "Click Delete" for label, _cmd in result.suggestions)
    assert removed == [shot]


def test_screen_description_asks_the_model_not_to_think(tmp_path: Path, monkeypatch) -> None:
    """A thinking model can spend the whole reply budget and return an empty description."""
    from dropsort.agent import screen_look

    shot = tmp_path / "front.png"
    shot.write_bytes(b"png")
    window = FrontWindow(3, "Grok Build", "Grok Build 3.35.11", 20, 1400, 900)
    seen = {}

    class _Resp:
        def read(self):
            return b'{"response": "A coding chat is open, with a Look again button."}'

        def __enter__(self):
            return self

        def __exit__(self, *args):
            return False

    def fake_urlopen(req, timeout=0):
        seen["payload"] = __import__("json").loads(req.data.decode("utf-8"))
        return _Resp()

    monkeypatch.setattr(screen_look, "_screen_vision_model", lambda config: "gemma4:12b")
    monkeypatch.setattr("dropsort.ai_sorter.encode_image_thumbnail_b64", lambda path, max_dim=1280: "abc")
    monkeypatch.setattr("urllib.request.urlopen", fake_urlopen)

    text = screen_look.describe_window(
        SimpleNamespace(ollama_url="http://localhost:11434", ai_vision_enabled=True),
        shot,
        window,
    )
    assert "Look again" in text
    assert seen["payload"]["think"] is False
    assert seen["payload"]["images"] == ["abc"]


def test_screen_reply_body_is_readable_on_the_light_card() -> None:
    """The description sits under the window name, so it cannot be white on the white card."""
    import os

    os.environ["QT_QPA_PLATFORM"] = "offscreen"
    from PySide6.QtWidgets import QApplication

    from dropsort.ui.floating_agent import FloatingFolderAgentWindow
    from dropsort.ui.theme import get_palette

    app = QApplication.instance() or QApplication([])
    agent = FloatingFolderAgentWindow(get_palette("light"))
    try:
        agent.set_reply_text(
            "Grok Build — Grok Build 3.35.11.\n"
            "A coding chat is open, with a Look again button."
        )
        html = agent.reply_lbl.text()
        assert "Look again" in html
        assert "rgba(255,255,255" not in html.replace(" ", "")
        assert "#1D1D1F" in html
        agent.set_expanded(True)
        agent.set_feedback_visible(True)
        assert agent.thumb_up_btn.isVisible()
        assert agent.thumb_down_btn.toolTip() == "That missed"
        agent.set_suggestions([("Look again", "what's on my screen")])
        agent.show()
        app.processEvents()
        assert not agent.note_head.isHidden()
        assert "Grok Build" in agent.reply_head.text()
        open_h = agent.note.height()
        agent._toggle_note()
        app.processEvents()
        assert not agent.reply_lbl.isVisible()
        assert agent.chips_wrap.isVisible()
        assert agent.note.height() < open_h
        agent._toggle_note()
        app.processEvents()
        assert agent.reply_lbl.isVisible()
        assert "Look again" in agent.reply_lbl.text()
    finally:
        agent.shutdown()
        agent.close()
    app.processEvents()


def test_long_summary_card_is_wide_and_scrollable() -> None:
    import os

    os.environ["QT_QPA_PLATFORM"] = "offscreen"
    from PySide6.QtWidgets import QApplication

    from dropsort.ui.floating_agent import FloatingFolderAgentWindow
    from dropsort.ui.theme import get_palette

    app = QApplication.instance() or QApplication([])
    agent = FloatingFolderAgentWindow(get_palette("light"))
    try:
        body = "\n".join(
            f"Step {i}. The job search engine stores text and vectors, then ranks the closest listings."
            for i in range(1, 28)
        )
        agent.set_expanded(True)
        agent.set_reply_text("Google Chrome.\n### Overview\n**Keyword search** and vector search.\n" + body)
        agent.show()
        app.processEvents()
        assert agent.note.width() > 500
        assert agent.reply_scroll.height() <= 300
        assert agent.reply_lbl.height() > agent.reply_scroll.height()
        assert agent.reply_scroll.verticalScrollBar().maximum() > 0
        assert "Overview" in agent.reply_lbl.text()
        assert "**Keyword" not in agent.reply_lbl.text()
        agent.reply_scroll.verticalScrollBar().setValue(agent.reply_scroll.verticalScrollBar().maximum())
        assert agent.reply_scroll.verticalScrollBar().value() > 0
        agent.set_reply_text(
            "Summary\n## How it works\n| Aspect | Details |\n| Search | Keyword search. <br> Vector search. |"
        )
        app.processEvents()
        shown = agent.reply_lbl.text()
        assert "<br>" not in shown
        assert "&lt;br" not in shown
        assert "| Aspect" not in shown
        assert "Keyword search" in shown
        assert "Vector search" in shown
    finally:
        agent.shutdown()
        agent.close()
    app.processEvents()


def test_summary_card_shows_the_flow_chart(tmp_path) -> None:
    import os

    os.environ["QT_QPA_PLATFORM"] = "offscreen"
    from PySide6.QtWidgets import QApplication

    from dropsort.agent.tools_more import _flow_chart
    from dropsort.ui.floating_agent import FloatingFolderAgentWindow
    from dropsort.ui.theme import get_palette

    chart = _flow_chart("Read the article\nSummarize the steps\nDownload the summary", tmp_path / "flow.png")
    app = QApplication.instance() or QApplication([])
    agent = FloatingFolderAgentWindow(get_palette("light"))
    try:
        agent.set_expanded(True)
        body = "\n".join(f"Point {i}. The article explains one step of the search flow." for i in range(1, 16))
        agent.set_reply_text("Summary\nThe article explains keyword search and vector search.\n" + body)
        agent.set_reply_images([str(chart)])
        agent.set_suggestions([("Download", "download the summary")])
        agent.show()
        app.processEvents()
        assert agent.reply_images.isVisible()
        assert agent.reply_images_lay.count() == 1
        assert "keyword search" in agent.reply_lbl.text()
        assert agent.chip_btns[0].text() == "Download"
        assert agent.reply_lbl.height() > 180
        assert agent.reply_scroll.verticalScrollBar().maximum() > 0
    finally:
        agent.shutdown()
        agent.close()
    app.processEvents()


def test_click_on_the_reply_card_collapses_it() -> None:
    """The card under the bar goes away on a click, and the bar stays open."""
    import os

    os.environ["QT_QPA_PLATFORM"] = "offscreen"
    from PySide6.QtCore import QPoint, Qt
    from PySide6.QtTest import QTest
    from PySide6.QtWidgets import QApplication

    from dropsort.ui.floating_agent import FloatingFolderAgentWindow
    from dropsort.ui.theme import get_palette

    app = QApplication.instance() or QApplication([])
    agent = FloatingFolderAgentWindow(get_palette("light"))
    try:
        agent.set_expanded(True)
        agent.set_reply_text(
            "I need Screen Recording to see your screen. Turn it on, then ask again."
        )
        agent.show()
        app.processEvents()
        assert agent.note.isVisible()
        open_h = agent.height()
        QTest.mouseClick(agent.note, Qt.MouseButton.LeftButton, pos=QPoint(20, 16))
        app.processEvents()
        assert agent.note.isHidden()
        assert agent.is_expanded()
        assert agent.bar.isVisible()
        assert agent.height() < open_h
        agent.set_reply_text("Chrome is in front.")
        app.processEvents()
        assert agent.note.isVisible()
        assert "Chrome is in front." in agent.reply_lbl.text()
        agent.set_reply_text("Typed in Search in Google Chrome. Press Enter, or leave it?")
        agent.set_suggestions([("Press Enter", "yes"), ("Leave it", "no")], primary_first=True)
        app.processEvents()
        QTest.mouseClick(agent.reply_lbl, Qt.MouseButton.LeftButton, pos=QPoint(12, 8))
        app.processEvents()
        assert agent.note.isVisible()
        assert not agent.reply_lbl.isVisible()
        assert agent.chip_btns[0].isVisible()
        assert agent.chip_btns[0].text() == "Press Enter"
        assert agent.chip_btns[1].text() == "Leave it"
    finally:
        agent.shutdown()
        agent.close()
    app.processEvents()


def test_mascot_click_does_not_restore_the_main_window() -> None:
    from types import SimpleNamespace

    from dropsort.app import agent_keeps_main_window_closed

    folder = SimpleNamespace(_touched_at=100.0, _summoned_at=0.0)
    assert agent_keeps_main_window_closed(folder, now=101.0)
    assert not agent_keeps_main_window_closed(folder, now=103.0)
    summoned = SimpleNamespace(_touched_at=0.0, _summoned_at=50.0)
    assert agent_keeps_main_window_closed(summoned, now=51.0)
    assert not agent_keeps_main_window_closed(None, now=51.0)


def test_setup_motion_is_original_and_respects_reduced_motion() -> None:
    html = (Path(__file__).resolve().parent.parent / "dropsort" / "setup_page.html").read_text(encoding="utf-8")
    assert "sky-drift" in html
    assert "file-in" in html
    assert "bar-sheen" in html
    assert "prefers-reduced-motion" in html
    assert "motionsites" not in html.lower()


def test_working_mascot_uses_sky_magic_color() -> None:
    """While Sunny works, the tile picks up the shifting sky colors."""
    import os

    os.environ["QT_QPA_PLATFORM"] = "offscreen"
    from PySide6.QtGui import QPixmap
    from PySide6.QtWidgets import QApplication

    from dropsort.ui.floating_agent import FloatingFolderOrb
    from dropsort.ui.theme import get_palette

    app = QApplication.instance() or QApplication([])
    orb = FloatingFolderOrb(get_palette("light"))
    try:
        orb.setFixedSize(88, 88)
        idle = QPixmap(orb.size())
        idle.fill()
        orb.render(idle)
        orb.set_visual_state(
            watching=True,
            organizing=False,
            voice_active=False,
            activated=False,
            pending_count=0,
            thinking=True,
        )
        orb._t = 1.2
        busy = QPixmap(orb.size())
        busy.fill()
        orb.render(busy)
        idle_img = idle.toImage()
        busy_img = busy.toImage()
        magic = 0
        for y in range(busy_img.height()):
            for x in range(busy_img.width()):
                color = busy_img.pixelColor(x, y)
                if color.alpha() < 40:
                    continue
                # Cyan, violet, or peach. The idle cream tile stays warm and low-blue.
                if color.blue() > color.red() + 25 or (color.red() > 180 and color.blue() > 90 and color.green() < 170):
                    magic += 1
        assert magic > 40
        assert idle_img != busy_img
    finally:
        orb.close()
    app.processEvents()


def test_click_phrases() -> None:
    from dropsort.agent.tools_screen import parse_click

    hit = parse("click Subscribe")
    assert hit.action == "click_screen"
    assert hit.args["target"] == "subscribe"
    assert parse("press the Search button").args["target"] == "search"
    assert parse("tap Share").action == "click_screen"
    assert parse_click("click") is None
    assert parse("can you like this video").action == "click_screen"
    assert parse("can you like this video").args["target"] == "like"
    assert parse("dislike this video").args["target"] == "dislike"
    assert parse("unlike this video").args["target"] == "unlike"
    assert parse("click on like button to unlike it").args["target"] == "unlike"
    assert parse("can you unlike this video").args["target"] == "unlike"
    assert parse("save this video").action == "click_screen"
    assert parse("save this video").args["target"] == "save"
    assert parse("can you save the video").args["target"] == "save"
    assert parse("save this fact that my office is blue").action == "memory_remember"
    assert parse("look for the invoice").action != "click_screen"
    assert parse("what's on my screen").action == "look_screen"


def test_click_picks_the_named_control() -> None:
    from dropsort.agent.screen_click import Control, match_control

    controls = [
        Control("Search", "AXButton", 0, 0, 40, 20),
        Control("Subscribe", "AXButton", 10, 10, 80, 24),
        Control("Share", "AXButton", 20, 20, 50, 24),
    ]
    chosen = match_control(controls, "subscribe")
    assert chosen is not None and chosen.name == "Subscribe"
    assert match_control(controls, "invoice") is None


def test_click_finds_youtube_like_and_skips_dislike() -> None:
    from dropsort.agent.screen_click import Control, match_control, nearby_names

    controls = [
        Control("Back", "AXButton", 0, 0, 20, 20),
        Control("Dislike this video", "AXButton", 40, 40, 40, 24),
        Control(
            "13K",
            "AXButton",
            10,
            40,
            48,
            24,
            hint="like this video along with 13,123 other people",
        ),
    ]
    chosen = match_control(controls, "like")
    assert chosen is not None and chosen.name == "13K"
    assert match_control(controls, "dislike").name == "Dislike this video"
    assert nearby_names(controls, query="like")[0] == "13K"


def test_click_asks_before_a_destructive_control() -> None:
    from dropsort.agent.agent import AgentSession

    host = SimpleNamespace(config=SimpleNamespace(agent_confirm_risky=True))
    session = AgentSession(host)
    intent, result = session.handle("click Delete", from_voice=False)
    assert intent.action == "confirm_needed"
    assert result is not None and "delete" in result.reply.lower()
    assert session.pending is not None


def test_click_presses_the_matched_control(monkeypatch) -> None:
    from dropsort.agent.screen_click import Control
    from dropsort.agent.screen_look import FrontWindow
    from dropsort.agent.tools_screen import run_click_screen

    window = FrontWindow(3, "Google Chrome", "Inbox", 44, 1400, 900)
    controls = [Control("Subscribe", "AXButton", 10, 10, 80, 24, handle=0)]
    pressed = []
    monkeypatch.setattr("dropsort.agent.tools_screen.accessibility_trusted", lambda prompt=False: True)
    monkeypatch.setattr("dropsort.agent.tools_screen.front_window", lambda: window)
    monkeypatch.setattr("dropsort.agent.tools_screen.list_controls", lambda pid, title="": controls)
    monkeypatch.setattr("dropsort.agent.tools_screen.press_control", lambda control: pressed.append(control.name) or True)
    monkeypatch.setattr("dropsort.agent.tools_screen.release_controls", lambda items: None)

    seen = []
    host = SimpleNamespace(play_agent_click=lambda x, y: seen.append((x, y, list(pressed))))
    result = run_click_screen(host, parse("click Subscribe"), None)
    assert result.ok
    assert pressed == ["Subscribe"]
    assert seen == [(50.0, 22.0, [])]
    assert result.reply == "Clicked Subscribe in Google Chrome."
    assert result.suggestions[0] == ("What's on my screen", "what's on my screen")
    assert all(cmd != "click Subscribe" for _label, cmd in result.suggestions)


def test_agent_cursor_travels_and_clicks() -> None:
    import os
    import time

    os.environ["QT_QPA_PLATFORM"] = "offscreen"
    from PySide6.QtCore import QPointF, Qt
    from PySide6.QtGui import QPixmap
    from PySide6.QtWidgets import QApplication

    from dropsort.ui.agent_cursor import AgentCursor, travel_ms

    app = QApplication.instance() or QApplication([])
    cursor = AgentCursor()
    try:
        assert travel_ms(40) >= 420
        assert cursor.testAttribute(Qt.WidgetAttribute.WA_TransparentForMouseEvents)
        cursor._place(QPointF(400, 300))
        assert cursor.pos().x() < 400 and cursor.pos().y() < 300
        tip_x = cursor.pos().x()
        cursor._place(QPointF(460, 340))
        assert cursor.width() > 92
        assert cursor.pos().x() <= tip_x
        shot = QPixmap(cursor.size())
        shot.fill()
        cursor._clock = 1.2
        cursor.render(shot)
        image = shot.toImage()
        painted = 0
        for y in range(image.height()):
            for x in range(image.width()):
                if image.pixelColor(x, y).alpha() > 40:
                    painted += 1
        assert painted > 80
        done = []
        cursor.play(180, 160, (80, 80), lambda: done.append(True))
        cursor._travel.setDuration(40)
        cursor._pulse.setDuration(40)
        deadline = time.monotonic() + 2.0
        while not done and time.monotonic() < deadline:
            app.processEvents()
            time.sleep(0.02)
        assert done == [True]
        assert not cursor.isVisible()
    finally:
        cursor.close()
        app.processEvents()


def test_like_does_not_press_when_the_video_is_already_liked(monkeypatch) -> None:
    from dropsort.agent.screen_click import Control
    from dropsort.agent.screen_look import FrontWindow
    from dropsort.agent.tools_screen import run_click_screen

    window = FrontWindow(3, "Google Chrome", "Video", 44, 1400, 900)
    controls = [
        Control(
            "like this video along with 13,501 other people",
            "AXCheckBox",
            10,
            10,
            48,
            24,
            handle=0,
            checked=True,
        )
    ]
    pressed = []
    monkeypatch.setattr("dropsort.agent.tools_screen.accessibility_trusted", lambda prompt=False: True)
    monkeypatch.setattr("dropsort.agent.tools_screen.front_window", lambda: window)
    monkeypatch.setattr("dropsort.agent.tools_screen.list_controls", lambda pid, title="": controls)
    monkeypatch.setattr("dropsort.agent.tools_screen.press_control", lambda control: pressed.append(control.name) or True)
    monkeypatch.setattr("dropsort.agent.tools_screen.release_controls", lambda items: None)

    result = run_click_screen(SimpleNamespace(), parse("like this video"), None)
    assert result.ok
    assert pressed == []
    assert result.reply == "Already liked."


def test_like_speaks_a_short_confirmation(monkeypatch) -> None:
    from dropsort.agent.screen_click import Control
    from dropsort.agent.screen_look import FrontWindow
    from dropsort.agent.tools_screen import run_click_screen

    window = FrontWindow(3, "Google Chrome", "Video", 44, 1400, 900)
    controls = [Control("like this video along with 13,501 other people", "AXCheckBox", 10, 10, 48, 24, handle=0)]
    monkeypatch.setattr("dropsort.agent.tools_screen.accessibility_trusted", lambda prompt=False: True)
    monkeypatch.setattr("dropsort.agent.tools_screen.front_window", lambda: window)
    monkeypatch.setattr("dropsort.agent.tools_screen.list_controls", lambda pid, title="": controls)
    monkeypatch.setattr("dropsort.agent.tools_screen.press_control", lambda control: True)
    monkeypatch.setattr("dropsort.agent.tools_screen.release_controls", lambda items: None)

    result = run_click_screen(SimpleNamespace(), parse("like this video"), None)
    assert result.ok
    assert result.reply == "Liked the video."
    assert result.speak == "Liked the video."


def test_unlike_presses_like_when_the_video_is_liked(monkeypatch) -> None:
    from dropsort.agent.screen_click import Control
    from dropsort.agent.screen_look import FrontWindow
    from dropsort.agent.tools_screen import run_click_screen

    window = FrontWindow(3, "Google Chrome", "Video", 44, 1400, 900)
    controls = [
        Control("Dislike this video", "AXButton", 40, 40, 40, 24, handle=1),
        Control(
            "like this video along with 13,501 other people",
            "AXCheckBox",
            10,
            10,
            48,
            24,
            handle=0,
            checked=True,
        ),
    ]
    pressed = []
    monkeypatch.setattr("dropsort.agent.tools_screen.accessibility_trusted", lambda prompt=False: True)
    monkeypatch.setattr("dropsort.agent.tools_screen.front_window", lambda: window)
    monkeypatch.setattr("dropsort.agent.tools_screen.list_controls", lambda pid, title="": controls)
    monkeypatch.setattr("dropsort.agent.tools_screen.press_control", lambda control: pressed.append(control.name) or True)
    monkeypatch.setattr("dropsort.agent.tools_screen.control_checked", lambda handle: False)
    monkeypatch.setattr("dropsort.agent.tools_screen.release_controls", lambda items: None)

    result = run_click_screen(SimpleNamespace(), parse("unlike this video"), None)
    assert result.ok
    assert pressed == ["like this video along with 13,501 other people"]
    assert result.reply == "Unliked the video."

    pressed.clear()
    controls[1].checked = False
    again = run_click_screen(SimpleNamespace(), parse("click on like button to unlike it"), None)
    assert again.ok
    assert pressed == []
    assert again.reply == "This video isn't liked."


def test_point_phrases_do_not_steal_file_search() -> None:
    assert parse("show me the like button").action == "point_screen"
    assert parse("show me the like button").args["target"] == "like"
    assert parse("where is subscribe").args["target"] == "subscribe"
    assert parse("point at Search").args["target"] == "search"
    assert parse("can you highlight the share button").args["target"] == "share"
    assert parse("show me the invoice").action == "search"
    assert parse("where is the invoice").action == "search"
    assert parse("show me recent files").action == "open_window"


def test_point_marks_the_control_without_clicking(monkeypatch) -> None:
    from dropsort.agent.screen_click import Control
    from dropsort.agent.screen_look import FrontWindow
    from dropsort.agent.tools_screen import run_point_screen

    window = FrontWindow(3, "Google Chrome", "Video", 44, 1400, 900)
    controls = [Control("Subscribe", "AXButton", 10, 10, 80, 24, handle=0)]
    pressed = []
    pointed = []
    monkeypatch.setattr("dropsort.agent.tools_screen.accessibility_trusted", lambda prompt=False: True)
    monkeypatch.setattr("dropsort.agent.tools_screen.front_window", lambda: window)
    monkeypatch.setattr("dropsort.agent.tools_screen.list_controls", lambda pid, title="": controls)
    monkeypatch.setattr("dropsort.agent.tools_screen.press_control", lambda control: pressed.append(control.name) or True)
    monkeypatch.setattr("dropsort.agent.tools_screen.release_controls", lambda items: None)

    host = SimpleNamespace(play_agent_point=lambda x, y: pointed.append((x, y)))
    result = run_point_screen(host, parse("show me the subscribe button"), None)
    assert result.ok
    assert pressed == []
    assert pointed == [(50.0, 22.0)]
    assert result.reply == "Subscribe is here in Google Chrome."
    assert result.speak == "Here."
    assert result.suggestions[0] == ("Click Subscribe", "click Subscribe")


def test_go_back_is_not_resume() -> None:
    assert parse("go back").action == "nav_screen"
    assert parse("go back").args["direction"] == "back"
    assert parse("go forward").args["direction"] == "forward"
    assert parse("go").action == "resume"
    assert parse("go to youtube").action == "browse_web"


def test_go_back_reports_only_when_the_page_changes(monkeypatch) -> None:
    from dropsort.agent.screen_click import Control
    from dropsort.agent.screen_look import FrontWindow
    from dropsort.agent import tools_screen

    window = FrontWindow(3, "Google Chrome", "Video", 44, 1400, 900)
    controls = [Control("Back", "AXButton", 10, 10, 40, 24, handle=0)]
    pressed = []
    monkeypatch.setattr(tools_screen, "accessibility_trusted", lambda prompt=False: True)
    monkeypatch.setattr(tools_screen, "front_window", lambda: window)
    monkeypatch.setattr(tools_screen, "list_controls", lambda pid, title="": controls)
    monkeypatch.setattr(tools_screen, "press_control", lambda control: pressed.append(control.name) or True)
    monkeypatch.setattr(tools_screen, "release_controls", lambda items: None)
    monkeypatch.setattr(tools_screen, "_nav_capture", lambda window: None)
    monkeypatch.setattr(tools_screen, "_nav_changed", lambda *args: True)

    result = tools_screen.run_nav_screen(SimpleNamespace(), parse("go back"), None)
    assert result.ok
    assert pressed == ["Back"]
    assert result.reply == "Went back in Google Chrome."

    monkeypatch.setattr(tools_screen, "_nav_changed", lambda *args: False)
    stuck = tools_screen.run_nav_screen(SimpleNamespace(), parse("go back"), None)
    assert not stuck.ok
    assert stuck.reply == "The page didn't go back."


def test_reload_reports_only_when_the_page_changes(monkeypatch) -> None:
    from dropsort.agent.screen_click import Control
    from dropsort.agent.screen_look import FrontWindow
    from dropsort.agent import tools_screen

    assert parse("reload").action == "reload_screen"
    assert parse("refresh the page").action == "reload_screen"
    window = FrontWindow(3, "Google Chrome", "Video", 44, 1400, 900)
    controls = [Control("Reload", "AXButton", 10, 10, 40, 24, handle=0)]
    pressed = []
    monkeypatch.setattr(tools_screen, "accessibility_trusted", lambda prompt=False: True)
    monkeypatch.setattr(tools_screen, "front_window", lambda: window)
    monkeypatch.setattr(tools_screen, "list_controls", lambda pid, title="": controls)
    monkeypatch.setattr(tools_screen, "press_control", lambda control: pressed.append(control.name) or True)
    monkeypatch.setattr(tools_screen, "release_controls", lambda items: None)
    monkeypatch.setattr(tools_screen, "_nav_capture", lambda window: None)
    monkeypatch.setattr(tools_screen, "_nav_changed", lambda *args: True)

    result = tools_screen.run_reload_screen(SimpleNamespace(), parse("reload"), None)
    assert result.ok
    assert pressed == ["Reload"]
    assert result.reply == "Reloaded Google Chrome."

    monkeypatch.setattr(tools_screen, "_nav_changed", lambda *args: False)
    stuck = tools_screen.run_reload_screen(SimpleNamespace(), parse("reload"), None)
    assert not stuck.ok
    assert stuck.reply == "The page didn't reload."


def test_new_tab_and_close_tab_phrases(monkeypatch) -> None:
    from dropsort.agent.screen_look import FrontWindow
    from dropsort.agent import tools_screen

    assert parse("new tab").args["action"] == "new"
    assert parse("open a new tab").args["action"] == "new"
    assert parse("close this tab").args["action"] == "close"
    assert parse("close chrome").action == "close_thing"

    window = FrontWindow(3, "Google Chrome", "Video", 44, 1400, 900)
    sent = []
    monkeypatch.setattr(tools_screen, "accessibility_trusted", lambda prompt=False: True)
    monkeypatch.setattr(tools_screen, "front_window", lambda: window)
    monkeypatch.setattr(tools_screen, "_nav_capture", lambda window: None)
    monkeypatch.setattr(tools_screen, "_nav_changed", lambda *args: True)
    monkeypatch.setattr(tools_screen, "_tab_shortcut", lambda pid, action: sent.append(action) or True)

    opened = tools_screen.run_tab_screen(SimpleNamespace(), parse("new tab"), None)
    assert opened.ok and opened.reply == "Opened a new tab in Google Chrome."
    closed = tools_screen.run_tab_screen(SimpleNamespace(), parse("close this tab"), None)
    assert closed.ok and closed.reply == "Closed the tab in Google Chrome."
    assert sent == ["new", "close"]


def test_switch_to_chrome_brings_it_forward(monkeypatch) -> None:
    from dropsort.agent.screen_look import FrontWindow
    from dropsort.agent import tools_screen

    assert parse("switch to chrome").action == "switch_screen"
    assert parse("bring chrome to the front").args["target"] == "chrome"
    assert parse("go to youtube").action == "browse_web"
    assert parse("go to downloads").action == "launch_thing"

    front = FrontWindow(9, "Grok Build", "Chat", 90, 1400, 900)
    chrome = FrontWindow(3, "Google Chrome", "Video", 30, 1400, 900)
    activated = []

    def fake_front():
        return chrome if activated else front

    monkeypatch.setattr(tools_screen, "front_window", fake_front)
    monkeypatch.setattr("dropsort.agent.tools_launch._app_path_for", lambda name: SimpleNamespace(stem="Google Chrome"))
    monkeypatch.setattr("dropsort.agent.tools_launch._running_pid", lambda name: 30)
    monkeypatch.setattr("dropsort.agent.tools_launch._activate_pid", lambda pid: activated.append(pid))

    result = tools_screen.run_switch_screen(SimpleNamespace(), parse("switch to chrome"), None)
    assert result.ok
    assert activated == [30]
    assert result.reply == "Google Chrome is in front."
