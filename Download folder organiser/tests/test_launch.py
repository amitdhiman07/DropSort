"""Open apps / places / URLs on this computer."""

from __future__ import annotations

from dropsort.agent.rules_nlu import parse
from dropsort.agent.tools_launch import parse_launch, resolve_app, resolve_place


def test_parse_launch_app() -> None:
    intent = parse_launch("open chrome")
    assert intent is not None
    assert intent.action == "launch_thing"
    assert intent.args["kind"] == "app"
    assert "Chrome" in intent.args["target"]


def test_parse_launch_place() -> None:
    intent = parse_launch("open downloads")
    assert intent.args["kind"] == "place"
    path = resolve_place("downloads")
    assert path is not None
    assert path.name == "Downloads"


def test_parse_launch_url() -> None:
    intent = parse_launch("open https://example.com")
    assert intent.args["kind"] == "url"


def test_parse_launch_skips_files() -> None:
    assert parse_launch("open the stripe invoice") is None
    assert parse_launch("open it") is None
    assert parse_launch("open the latest pdf") is None


def test_maximize_terminal_is_not_a_spreadsheet() -> None:
    from dropsort.agent.rules_nlu import parse

    for phrase in (
        "maximize terminal",
        "maximise terminal",
        "maximize the terminal",
        "Maximize the screen of terminal",
        "make terminal full screen",
        "can you maximize terminal",
    ):
        intent = parse(phrase)
        assert intent.action == "maximize_thing", phrase
        assert intent.args["target"] == "Terminal", phrase
    assert parse("maximize this app").args["target"] == "this"
    assert parse("max of amount in budget").action == "sheet_stats"


def test_maximize_reports_only_when_the_window_fills_the_screen(monkeypatch) -> None:
    from types import SimpleNamespace

    from dropsort.agent.rules_nlu import parse
    from dropsort.agent.tools_launch import run_maximize_thing

    monkeypatch.setattr(
        "dropsort.agent.tools_launch._maximize_app",
        lambda app: (True, "Terminal"),
    )
    result = run_maximize_thing(SimpleNamespace(), parse("maximize terminal"), None)
    assert result.ok
    assert result.reply == "Maximized Terminal."


def test_minimize_finds_a_running_app_by_a_short_name() -> None:
    from dropsort.agent.tools_launch import _match_running_name

    labels = ["Finder", "Terminal", "Google Chrome", "Antigravity IDE", "Grok Build"]
    assert _match_running_name("Finder", labels) == "Finder"
    assert _match_running_name("Google Chrome", labels) == "Google Chrome"
    assert _match_running_name("Grok", labels) == "Grok Build"
    assert _match_running_name("Antigravity", labels) == "Antigravity IDE"
    assert _match_running_name("Safari", labels) == ""
    assert _match_running_name("Grok", labels + ["grok-agents"]) == "Grok Build"


def test_minimize_phrases_name_other_apps() -> None:
    assert parse("minimize finder").args["target"] == "Finder"
    assert parse("minimize terminal").args["target"] == "Terminal"
    assert parse("minimize safari").args["target"] == "Safari"
    assert parse("minimize antigravity").args["target"] == "Antigravity IDE"
    assert parse("can you minimize finder").action == "minimize_thing"


def test_minimize_phrases_name_chrome() -> None:
    phrases = (
        "minimize chrome",
        "minimize google chrome",
        "can you minimize chrome",
        "can you minimize google chrome",
        "please minimize chrome",
        "minimise google chrome",
        "minimize the chrome window",
        "minimize chrome please",
        "hi sunny minimize google chrome",
        "hey sunny minimize chrome",
    )
    for phrase in phrases:
        intent = parse(phrase)
        assert intent.action == "minimize_thing", phrase
        assert intent.args["target"] == "Google Chrome", phrase


def test_minimize_reports_failure_when_the_window_stays_up(monkeypatch) -> None:
    from types import SimpleNamespace

    from dropsort.agent.tools_launch import run_minimize_thing

    monkeypatch.setattr("dropsort.agent.tools_launch._minimize_app", lambda app: (False, "Couldn't minimize Google Chrome."))
    result = run_minimize_thing(SimpleNamespace(), parse("minimize chrome"), None)
    assert result.ok is False
    assert "Minimized" not in result.reply


def test_minimize_says_when_chrome_is_already_down(monkeypatch) -> None:
    from types import SimpleNamespace

    from dropsort.agent.tools_launch import run_minimize_thing

    monkeypatch.setattr("dropsort.agent.tools_launch._minimize_app", lambda app: (True, "already:Google Chrome"))
    result = run_minimize_thing(SimpleNamespace(), parse("minimize google chrome"), None)
    assert result.ok
    assert result.reply == "Google Chrome is already minimized."


def test_minimize_missing_app(monkeypatch) -> None:
    from dropsort.agent import tools_launch

    monkeypatch.setattr(tools_launch, "_running_apps", lambda: [])
    monkeypatch.setattr("dropsort.agent.screen_click.accessibility_trusted", lambda prompt=False: True)
    ok, detail = tools_launch._minimize_app("Google Chrome")
    assert ok is False
    assert detail == "Google Chrome isn't open."


def test_minimize_this_app_is_not_hiding_sunny() -> None:
    from dropsort.agent.planner import looks_multi_step, rule_steps
    from dropsort.agent.tools_launch import parse_minimize

    intent = parse("minimize this app")
    assert intent.action == "minimize_thing"
    assert intent.args["target"] == "this"
    assert parse("minimize").action == "hide_agent"
    assert parse_minimize("minimize this app and open chrome") is None
    whole = parse("minimize this app and open chrome")
    assert whole.action != "hide_agent"
    assert looks_multi_step("minimize this app and open chrome")
    steps = rule_steps("minimize this app and open chrome")
    assert steps is not None
    assert [step.action for step in steps] == ["minimize_thing", "launch_thing"]
    assert "Chrome" in str(steps[1].args.get("target"))


def test_minimize_then_open_chrome_runs_both_steps(monkeypatch) -> None:
    from types import SimpleNamespace

    from dropsort.agent.agent import AgentSession
    from dropsort.agent.tools import ToolResult

    ran = []

    def fake_minimize(host, intent, session):
        ran.append(("minimize", intent.args.get("target")))
        return ToolResult("Minimized System Settings.")

    def fake_launch(host, intent, session):
        ran.append(("open", intent.args.get("target")))
        return ToolResult("Opened Google Chrome.")

    monkeypatch.setattr("dropsort.agent.agent.HANDLERS", {
        **__import__("dropsort.agent.agent", fromlist=["HANDLERS"]).HANDLERS,
        "minimize_thing": fake_minimize,
        "launch_thing": fake_launch,
    })
    sess = AgentSession(SimpleNamespace(
        config=SimpleNamespace(voice_followup_seconds=8, agent_confirm_risky=True, agent_phrase_aliases={}),
        store=SimpleNamespace(get_category_counts=lambda: {}),
        memory_store=None,
    ))
    assert sess.is_plan("minimize this app and open chrome")
    intent, result = sess.handle("minimize this app and open chrome")
    assert intent.action == "plan"
    assert ran == [("minimize", "this"), ("open", "Google Chrome")]
    assert result is not None and result.ok
    assert "Chrome" in result.reply


def test_misspelled_app_asks_before_opening(monkeypatch) -> None:
    from types import SimpleNamespace

    from dropsort.agent.agent import AgentSession
    from dropsort.agent.tools import ToolResult
    from dropsort.agent.tools_launch import suggest_app_names

    monkeypatch.setattr(
        "dropsort.agent.tools_launch._installed_app_paths",
        lambda: {
            "docker": __import__("pathlib").Path("/Applications/Docker.app"),
            "google chrome": __import__("pathlib").Path("/Applications/Google Chrome.app"),
        },
    )
    assert suggest_app_names("doker") == ["Docker"]
    assert suggest_app_names("chorme") == ["Google Chrome"]
    assert suggest_app_names("docker") == []

    opened = []

    def fake_launch(host, intent, session):
        opened.append(intent.args.get("target"))
        return ToolResult(f"Opened {intent.args.get('target')}.")

    import dropsort.agent.agent as agent_mod

    monkeypatch.setitem(agent_mod.HANDLERS, "launch_thing", fake_launch)
    sess = AgentSession(SimpleNamespace(
        config=SimpleNamespace(voice_followup_seconds=8, agent_confirm_risky=True, agent_phrase_aliases={}),
        store=SimpleNamespace(get_category_counts=lambda: {}),
        memory_store=None,
    ))
    intent, result = sess.handle("open doker")
    assert intent.action == "confirm_needed"
    assert result is not None and "Docker" in result.reply
    assert opened == []
    intent2, result2 = sess.handle("yes")
    assert opened == ["Docker"]
    assert result2 is not None and "Docker" in result2.reply


def test_rules_nlu_open_chrome() -> None:
    intent = parse("open chrome")
    assert intent.action == "launch_thing"


def test_rules_nlu_open_downloads() -> None:
    intent = parse("open downloads")
    assert intent.action == "launch_thing"
    assert intent.args["kind"] == "place"


def test_rules_nlu_open_url() -> None:
    intent = parse("open https://example.com")
    assert intent.action == "launch_thing"
    assert intent.args["kind"] == "url"
    assert intent.args["target"].startswith("https://")


def test_resolve_app_aliases() -> None:
    assert resolve_app("slack") == "Slack"
    assert resolve_app("vs code") == "Visual Studio Code"


def test_parse_open_antigravity_and_vscode() -> None:
    intent = parse("open antigravity and vscode")
    assert intent.action == "launch_thing"
    assert intent.args.get("kind") == "apps"
    targets = intent.args.get("targets") or []
    assert len(targets) == 2
    assert any("Antigravity" in t for t in targets)
    assert any("Code" in t for t in targets)


def test_parse_open_vscode() -> None:
    intent = parse("open vscode")
    assert intent.action == "launch_thing"
    assert "Code" in intent.args["target"] or intent.args["target"] == "Visual Studio Code"


def test_parse_close_chrome() -> None:
    from dropsort.agent.tools_launch import parse_close

    intent = parse_close("close google chrome")
    assert intent is not None
    assert intent.action == "close_thing"
    assert "Chrome" in intent.args["target"]


def test_parse_close_chrome_short() -> None:
    intent = parse("close chrome")
    assert intent.action == "close_thing"
    assert "Chrome" in intent.args["target"]


def test_parse_quit_chrome() -> None:
    intent = parse("quit chrome")
    assert intent.action == "close_thing"


def test_parse_close_skips_agent() -> None:
    from dropsort.agent.tools_launch import parse_close

    assert parse_close("close agent") is None
    assert parse_close("close the window") is None


def test_parse_close_other_apps() -> None:
    for phrase, needle in (
        ("close safari", "Safari"),
        ("quit cursor", "Cursor"),
        ("close brave", "Brave"),
        ("force quit vscode", "Code"),
        ("close slack", "Slack"),
    ):
        intent = parse(phrase)
        assert intent.action == "close_thing", phrase
        assert needle.lower() in intent.args["target"].lower(), (phrase, intent.args)


def test_parse_close_several_apps() -> None:
    intent = parse("close chrome and safari")
    assert intent.action == "close_thing"
    targets = intent.args.get("targets") or []
    assert len(targets) == 2
    assert any("Chrome" in t for t in targets)
    assert any("Safari" in t for t in targets)
