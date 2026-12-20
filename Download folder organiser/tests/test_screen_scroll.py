"""Scrolling the front window, only when asked. These tests do not scroll the live Mac."""

from __future__ import annotations

from types import SimpleNamespace

from dropsort.agent.rules_nlu import parse
from dropsort.agent.screen_scroll import parse_scroll
from dropsort.agent.tools_screen import run_scroll_screen


def test_scroll_phrases() -> None:
    down = parse("scroll down")
    assert down.action == "scroll_screen"
    assert down.args == {"direction": "down", "amount": "step"}
    assert parse("scroll up a bit").args["direction"] == "up"
    assert parse("page down").args == {"direction": "down", "amount": "page"}
    assert parse("scroll to the bottom").args == {"direction": "bottom", "amount": "edge"}
    assert parse("scroll").args["direction"] == ""
    assert parse("scroll down scroll up").args == {"direction": "up", "amount": "step"}
    asked = parse("hey sunny can you scroll up three times")
    assert asked.action == "scroll_screen"
    assert asked.args == {"direction": "up", "amount": "step", "times": 3}
    assert parse("scroll up twice").args["times"] == 2
    assert parse("i want you to scroll down").args["direction"] == "down"
    assert parse("scroll the page up").args["direction"] == "up"
    assert parse("go ahead and scroll up").action == "scroll_screen"
    assert parse("can you scroll up twice please").args["times"] == 2
    assert parse_scroll("click Search") is None
    assert parse("what's on my screen").action == "look_screen"
    assert parse("click Search").action == "click_screen"


def test_bare_scroll_continues_down(monkeypatch) -> None:
    seen = []
    monkeypatch.setattr(
        "dropsort.agent.screen_scroll.scroll_front",
        lambda direction, amount="step": seen.append(direction) or (True, "Scrolled down in Google Chrome."),
    )
    result = run_scroll_screen(SimpleNamespace(), parse("scroll"), None)
    assert result.ok
    assert seen == ["down"]
    assert result.reply == "Scrolled down in Google Chrome."


def test_scroll_down_moves_in_small_steps(monkeypatch) -> None:
    from dropsort.agent import screen_scroll

    sent = []
    monkeypatch.setattr(screen_scroll, "accessibility_trusted", lambda prompt=False: True)
    monkeypatch.setattr(
        "dropsort.agent.screen_look.front_window",
        lambda: SimpleNamespace(pid=9, title="YouTube", app="Google Chrome", window_id=3),
    )
    monkeypatch.setattr(screen_scroll, "_activate_pid", lambda pid: sent.append(("activate", pid)))
    monkeypatch.setattr(
        screen_scroll,
        "_scroll_smooth",
        lambda window, direction, steps=8: sent.append(("smooth", direction, window.pid, steps)) or True,
    )
    monkeypatch.setattr(screen_scroll, "_scroll_to_window", lambda window, direction, steps=8: sent.append(("pid", direction)) or True)
    monkeypatch.setattr(screen_scroll, "_send_key", lambda code, pid=0: sent.append(("key", code, pid)) or True)
    monkeypatch.setattr(screen_scroll, "_capture_page", lambda window: None)
    monkeypatch.setattr(screen_scroll, "_page_shifted", lambda window, before: True)
    monkeypatch.setattr(screen_scroll, "_scroll_point", lambda window: (400.0, 300.0))
    monkeypatch.setattr(screen_scroll, "_cursor_location", lambda: (10.0, 10.0))
    monkeypatch.setattr(screen_scroll, "_place_cursor", lambda spot: sent.append(("cursor", spot)))
    monkeypatch.setattr(screen_scroll.time, "sleep", lambda _seconds: None)

    ok, reply = screen_scroll.scroll_front("down")
    assert ok
    assert sent == [
        ("activate", 9),
        ("cursor", (400.0, 300.0)),
        ("smooth", "down", 9, 8),
        ("cursor", (10.0, 10.0)),
    ]
    assert reply == "Scrolled down in Google Chrome."
    screen_scroll._bind_scroll(screen_scroll._keyboard())
    assert screen_scroll._keyboard().CGEventCreateScrollWheelEvent2.restype is __import__("ctypes").c_void_p


def test_chrome_scroll_posts_the_wheel_on_the_hid_tap(monkeypatch) -> None:
    from dropsort.agent import screen_scroll

    posted = []

    class _CG:
        def CGEventCreateScrollWheelEvent2(self, *_args):
            return 99

        def CGEventSetLocation(self, event, point):
            posted.append(("at", round(point.x), round(point.y)))

        def CGEventPost(self, tap, event):
            posted.append(("hid", tap, event))

        def CGEventPostToPid(self, pid, event):
            posted.append(("pid", pid, event))

        def CGEventSetIntegerValueField(self, event, field, value):
            posted.append(("field", field, value))

        def CGEventSetDoubleValueField(self, event, field, value):
            posted.append(("delta", field, value))

    monkeypatch.setattr(screen_scroll, "_keyboard", lambda: _CG())
    monkeypatch.setattr(screen_scroll, "_scroll_point", lambda window: (400.0, 300.0))
    monkeypatch.setattr(screen_scroll, "_bind_scroll", lambda cg: None)
    monkeypatch.setattr(screen_scroll, "_window_center", lambda window: (400.0, 300.0))
    monkeypatch.setattr(screen_scroll._cf(), "CFRelease", lambda event: None)
    monkeypatch.setattr(screen_scroll.time, "sleep", lambda _seconds: None)

    window = SimpleNamespace(pid=9, window_id=3)
    assert screen_scroll._scroll_smooth(window, "down")
    assert posted[0] == ("at", 400, 300)
    assert ("hid", 0, 99) in posted
    assert ("field", 88, 1) in posted
    assert ("field", 99, 0) in posted
    assert ("field", 51, 3) not in posted
    assert all(item[0] != "pid" for item in posted)


def test_scroll_up_says_so_when_the_page_stays_still(monkeypatch) -> None:
    from dropsort.agent import screen_scroll

    monkeypatch.setattr(screen_scroll, "accessibility_trusted", lambda prompt=False: True)
    monkeypatch.setattr(
        "dropsort.agent.screen_look.front_window",
        lambda: SimpleNamespace(pid=9, title="", app="Grok Build", window_id=3),
    )
    monkeypatch.setattr(screen_scroll, "_activate_pid", lambda pid: None)
    monkeypatch.setattr(screen_scroll, "_scroll_smooth", lambda window, direction, steps=8: True)
    monkeypatch.setattr(screen_scroll, "_scroll_to_window", lambda window, direction, steps=8: True)
    monkeypatch.setattr(screen_scroll, "_capture_page", lambda window: None)
    monkeypatch.setattr(screen_scroll, "_page_shifted", lambda window, before: False)
    monkeypatch.setattr(screen_scroll, "_scroll_point", lambda window: (400.0, 300.0))
    monkeypatch.setattr(screen_scroll, "_cursor_location", lambda: None)
    monkeypatch.setattr(screen_scroll, "_place_cursor", lambda spot: None)
    monkeypatch.setattr(screen_scroll.time, "sleep", lambda _seconds: None)

    ok, reply = screen_scroll.scroll_front("up")
    assert not ok
    assert reply == "I tried to scroll up in Grok Build, and the page didn't move."
    failed = run_scroll_screen(SimpleNamespace(), parse("scroll up"), None)
    assert not failed.ok
    assert failed.speak == "The page didn't move."
    assert "scroll" not in failed.speak.lower()


def test_scroll_point_avoids_sunny(monkeypatch) -> None:
    from dropsort.agent import screen_scroll

    monkeypatch.setattr(screen_scroll, "_window_bounds", lambda window: (0.0, 0.0, 1000.0, 800.0))
    monkeypatch.setattr(screen_scroll, "_own_covers", lambda: [(300.0, 300.0, 400.0, 250.0)])
    spot = screen_scroll._scroll_point(SimpleNamespace(window_id=3))
    assert spot is not None
    assert not (300.0 <= spot[0] <= 700.0 and 300.0 <= spot[1] <= 550.0)


def test_page_shift_sees_a_vertical_move(tmp_path) -> None:
    from PIL import Image, ImageDraw

    from dropsort.agent.screen_scroll import _images_shifted

    before = Image.new("RGB", (240, 320), "white")
    draw = ImageDraw.Draw(before)
    for y in range(20, 300, 18):
        draw.rectangle((30, y, 210, y + 8), fill=(20, 20, 20))
    after = Image.new("RGB", (240, 320), "white")
    after.paste(before.crop((0, 36, 240, 320)), (0, 0))
    still = tmp_path / "still.png"
    moved = tmp_path / "moved.png"
    before.save(still)
    after.save(moved)
    assert _images_shifted(still, still) is False
    assert _images_shifted(still, moved) is True

    playing = before.copy()
    noise = ImageDraw.Draw(playing)
    noise.rectangle((70, 80, 170, 200), fill=(180, 40, 40))
    video = tmp_path / "video.png"
    playing.save(video)
    shifted_video = after.copy()
    ImageDraw.Draw(shifted_video).rectangle((70, 40, 170, 160), fill=(40, 40, 180))
    video_moved = tmp_path / "video-moved.png"
    shifted_video.save(video_moved)
    assert _images_shifted(video, video_moved) is True


def test_scroll_three_times_repeats_the_step(monkeypatch) -> None:
    seen = []
    monkeypatch.setattr(
        "dropsort.agent.screen_scroll.scroll_front",
        lambda direction, amount="step": seen.append(direction) or (True, "Scrolled up in Grok Build."),
    )
    result = run_scroll_screen(SimpleNamespace(), parse("can you scroll up three times"), None)
    assert result.ok
    assert seen == ["up", "up", "up"]
    assert result.reply == "Scrolled up three times in Grok Build."


def test_natural_scroll_is_not_small_talk() -> None:
    from dropsort.agent.rules_nlu import is_conversational

    assert not is_conversational("hey sunny can you scroll up three times")
    assert is_conversational("how are you")


def test_scroll_down_reports_the_front_app(monkeypatch) -> None:
    seen = []
    monkeypatch.setattr(
        "dropsort.agent.screen_scroll.scroll_front",
        lambda direction, amount="step": seen.append((direction, amount)) or (True, "Scrolled down in Google Chrome."),
    )
    result = run_scroll_screen(SimpleNamespace(), parse("scroll down"), None)
    assert result.ok
    assert seen == [("down", "step")]
    assert result.reply == "Scrolled down in Google Chrome."
    assert result.suggestions[0] == ("Scroll down", "scroll down")
    assert ("What's on my screen", "what's on my screen") in result.suggestions
