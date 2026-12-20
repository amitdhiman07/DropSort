"""Typing into the front window, only when asked. These tests do not type on the live Mac."""

from __future__ import annotations

from types import SimpleNamespace

from dropsort.agent.rules_nlu import parse
from dropsort.agent.screen_click import Control
from dropsort.agent.screen_type import parse_key, parse_type
from dropsort.agent.tools_screen import run_press_key, run_type_screen


def test_type_phrases_keep_the_users_words() -> None:
    typed = parse("type Hello, Amit")
    assert typed.action == "type_screen"
    assert typed.args["text"] == "Hello, Amit"
    assert typed.args["field"] == ""
    named = parse("type docker into Search")
    assert named.args["text"] == "docker"
    assert named.args["field"] == "Search"
    boxed = parse("type hello in the search field")
    assert boxed.args["text"] == "hello"
    assert boxed.args["field"] == "search"
    named_search = parse("Type UFC in YouTube search")
    assert named_search.args["text"] == "UFC"
    assert named_search.args["field"] == "YouTube search"
    assert parse("Type UFC in search field").args["text"] == "UFC"
    assert parse("Type UFC in search field").args["field"] == "search"
    ahead = parse("Type in the chat field next capability")
    assert ahead.args["text"] == "next capability"
    assert ahead.args["field"] == "chat"
    only = parse("only type next capability")
    assert only.action == "type_screen"
    assert only.args["text"] == "next capability"
    assert only.args["replace"] is True
    assert parse("type").args["text"] == ""
    assert parse_type("find the invoice") is None
    assert parse("click Search").action == "click_screen"


def test_click_enter_means_press_return() -> None:
    from dropsort.agent.screen_type import parse_send_click

    assert parse("Click chat enter").action == "press_key"
    assert parse("Click chat enter").args["key"] == "return"
    assert parse_send_click("chat click enter").args["key"] == "return"
    assert parse_send_click("click send").args["key"] == "return"
    assert parse("click Search").action == "click_screen"


def test_key_phrases_are_not_clicks() -> None:
    assert parse("press Return").action == "press_key"
    assert parse("press Return").args["key"] == "return"
    assert parse("press enter").args["key"] == "return"
    assert parse("enter").action == "press_key"
    assert parse("enter").args["key"] == "return"
    assert parse("hit Tab").args["key"] == "tab"
    assert parse("press Escape").args["key"] == "escape"
    assert parse("press the Search button").action == "click_screen"
    assert parse_key("press Search") is None


def test_return_asks_before_it_submits() -> None:
    from dropsort.agent.agent import AgentSession

    session = AgentSession(SimpleNamespace(config=SimpleNamespace(agent_confirm_risky=True)))
    intent, result = session.handle("press Return", from_voice=False)
    assert intent.action == "confirm_needed"
    assert result is not None and "Enter" in result.reply
    assert session.pending is not None


def test_type_sends_the_text(monkeypatch) -> None:
    seen = []

    def fake_type(text, field="", before=None, replace=False):
        control = Control("Search", "AXTextField", 10, 20, 80, 24)
        if before is not None:
            before(control)
        seen.append((text, field))
        return True, "Typed in Search in Google Chrome."

    monkeypatch.setattr("dropsort.agent.screen_type.type_into_front", fake_type)
    spots = []
    host = SimpleNamespace(play_agent_click=lambda x, y: spots.append((x, y)))
    result = run_type_screen(host, parse("type docker into Search"), None)
    assert result.ok
    assert seen == [("docker", "Search")]
    assert spots == [(50.0, 32.0)]
    assert result.reply == "Typed in Search in Google Chrome."


def test_type_asks_what_to_type() -> None:
    result = run_type_screen(SimpleNamespace(), parse("type"), None)
    assert not result.ok
    assert "type" in result.reply.lower()


def test_password_field_is_refused(monkeypatch) -> None:
    from dropsort.agent import screen_type

    secret = Control("Password", "AXSecureTextField", 0, 0, 40, 20, hint="AXSecureTextField")
    monkeypatch.setattr(screen_type, "accessibility_trusted", lambda prompt=False: True)
    monkeypatch.setattr(
        "dropsort.agent.screen_look.front_window",
        lambda: SimpleNamespace(pid=3, title="Sign in", app="Safari"),
    )
    monkeypatch.setattr(screen_type, "_choose_field", lambda pid, title, field: (secret, [secret]))
    monkeypatch.setattr(screen_type, "_release", lambda fields: None)
    sent = []
    monkeypatch.setattr(screen_type, "_send_text", lambda text: sent.append(text) or True)
    ok, reply = screen_type.type_into_front("hunter2")
    assert not ok
    assert "password" in reply.lower()
    assert sent == []


def test_search_field_replaces_text_that_is_already_there(monkeypatch) -> None:
    from dropsort.agent import screen_type

    field = Control("Search", "AXSearchField", 10, 10, 120, 24, handle=7)
    state = {"value": "cats"}
    monkeypatch.setattr(screen_type, "accessibility_trusted", lambda prompt=False: True)
    monkeypatch.setattr(
        "dropsort.agent.screen_look.front_window",
        lambda: SimpleNamespace(pid=3, title="YouTube", app="Google Chrome"),
    )
    monkeypatch.setattr(screen_type, "_choose_field", lambda pid, title, name: (field, [field]))
    monkeypatch.setattr(screen_type, "_release", lambda fields: None)
    monkeypatch.setattr(screen_type, "_focus", lambda control: True)
    monkeypatch.setattr(screen_type, "_activate_pid", lambda pid: None)
    monkeypatch.setattr(screen_type, "_value", lambda handle: state["value"])
    selected = []
    monkeypatch.setattr(screen_type, "_select_all", lambda pid: selected.append(pid) or True)

    def fake_send(text, pid=0):
        if selected:
            state["value"] = text
        else:
            state["value"] = state["value"] + text
        return True

    monkeypatch.setattr(screen_type, "_send_text", fake_send)
    monkeypatch.setattr(screen_type.time, "sleep", lambda _seconds: None)

    ok, reply = screen_type.type_into_front("UFC", "search")
    assert ok
    assert selected == [3]
    assert state["value"] == "UFC"
    assert "already had cats" in reply
    assert "replaced it with UFC" in reply


def test_search_field_that_already_says_it_is_left_alone(monkeypatch) -> None:
    from dropsort.agent import screen_type

    field = Control("Search", "AXTextField", 10, 10, 120, 24, handle=7, hint="Search")
    monkeypatch.setattr(screen_type, "accessibility_trusted", lambda prompt=False: True)
    monkeypatch.setattr(
        "dropsort.agent.screen_look.front_window",
        lambda: SimpleNamespace(pid=3, title="YouTube", app="Google Chrome"),
    )
    monkeypatch.setattr(screen_type, "_choose_field", lambda pid, title, name: (field, [field]))
    monkeypatch.setattr(screen_type, "_release", lambda fields: None)
    monkeypatch.setattr(screen_type, "_focus", lambda control: True)
    monkeypatch.setattr(screen_type, "_activate_pid", lambda pid: None)
    monkeypatch.setattr(screen_type, "_value", lambda handle: "UFC")
    sent = []
    monkeypatch.setattr(screen_type, "_send_text", lambda text, pid=0: sent.append(text) or True)
    monkeypatch.setattr(screen_type.time, "sleep", lambda _seconds: None)

    ok, reply = screen_type.type_into_front("UFC", "search field")
    assert ok
    assert sent == []
    assert "already says UFC" in reply


def test_capital_letters_use_real_key_codes() -> None:
    from dropsort.agent.screen_type import key_stroke

    assert key_stroke("U") == (32, True)
    assert key_stroke("F") == (3, True)
    assert key_stroke("C") == (8, True)
    assert key_stroke("a") == (0, False)


def test_after_typing_sunny_asks_before_enter(monkeypatch) -> None:
    from dropsort.agent.agent import AgentSession

    monkeypatch.setattr(
        "dropsort.agent.screen_type.type_into_front",
        lambda text, field="", before=None, replace=False: (True, "Typed in Search in Google Chrome."),
    )
    pressed = []
    monkeypatch.setattr(
        "dropsort.agent.screen_type.press_front_key",
        lambda key, field="", expect="": pressed.append(key) or (True, "Pressed Return in Google Chrome."),
    )
    session = AgentSession(SimpleNamespace(config=SimpleNamespace(agent_confirm_risky=True)))
    intent, result = session.handle("type UFC in the search field", from_voice=False)
    assert intent.action == "confirm_needed"
    assert result is not None and "Press Enter, or leave it?" in result.reply
    assert result.suggestions == [("Press Enter", "yes"), ("Leave it", "no")]
    assert session.pending is not None
    intent, result = session.handle("yes", from_voice=False)
    assert intent.action == "press_key"
    assert pressed == ["return"]
    assert result is not None and result.ok
    assert ("What's on my screen", "what's on my screen") in result.suggestions


def test_a_correction_replaces_the_text_just_typed(monkeypatch) -> None:
    from dropsort.agent.agent import AgentSession

    typed = []

    def fake_type(text, field="", before=None, replace=False):
        typed.append((text, field, replace))
        if replace:
            return True, f"Replaced it with {text} in Prompt."
        return True, "Typed in Prompt in Grok Build."

    monkeypatch.setattr("dropsort.agent.screen_type.type_into_front", fake_type)
    session = AgentSession(SimpleNamespace(config=SimpleNamespace(agent_confirm_risky=True)))
    intent, result = session.handle("Type in the chat field next capability", from_voice=False)
    assert intent.action == "confirm_needed"
    assert typed == [("next capability", "chat", False)]
    intent, result = session.handle("Remove in the chat field only type next capability", from_voice=False)
    assert typed[-1] == ("next capability", "chat", True)
    assert result is not None and "Replaced it with next capability" in result.reply
    assert "Press Enter, or leave it?" in result.reply
    assert result.suggestions == [("Press Enter", "yes"), ("Leave it", "no")]
    intent, result = session.handle("change it to scrolling", from_voice=False)
    assert typed[-1][0] == "scrolling"
    assert typed[-1][2] is True


def test_return_goes_back_to_the_chat_field(monkeypatch) -> None:
    from dropsort.agent import screen_type

    field = Control("Prompt", "AXTextArea", 10, 10, 200, 40, handle=9)
    state = {"value": "next capability"}
    sent = []
    monkeypatch.setattr(screen_type, "accessibility_trusted", lambda prompt=False: True)
    monkeypatch.setattr(
        "dropsort.agent.screen_look.front_window",
        lambda: SimpleNamespace(pid=44, title="Grok Build", app="Grok Build"),
    )
    monkeypatch.setattr(screen_type, "_activate_pid", lambda pid: sent.append(("activate", pid)))
    monkeypatch.setattr(screen_type, "_choose_field", lambda pid, title, name: (field, [field]))
    monkeypatch.setattr(screen_type, "_focus", lambda control: True)
    monkeypatch.setattr(screen_type, "_release", lambda fields: None)
    monkeypatch.setattr(screen_type, "_value", lambda handle: state["value"])
    monkeypatch.setattr(screen_type, "_send_key", lambda code, pid=0: sent.append(("key", code, pid)) or True)
    monkeypatch.setattr(screen_type.time, "sleep", lambda _seconds: None)

    def fake_send(pid, title):
        sent.append(("send", pid))
        state["value"] = ""
        return True

    monkeypatch.setattr(screen_type, "_click_send", fake_send)
    ok, reply = screen_type.press_front_key("return", field="chat", expect="next capability")
    assert ok
    assert ("activate", 44) in sent
    assert ("key", 36, 44) in sent
    assert ("send", 44) in sent
    assert reply == "Sent it in Grok Build."


def test_press_tab_does_not_ask(monkeypatch) -> None:
    monkeypatch.setattr(
        "dropsort.agent.screen_type.press_front_key",
        lambda key, field="", expect="": (True, f"Pressed {key} in Notes."),
    )
    result = run_press_key(SimpleNamespace(), parse("press Tab"), None)
    assert result.ok
    assert result.reply == "Pressed tab in Notes."
