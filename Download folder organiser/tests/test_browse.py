"""Confirmed YouTube / browser search flows."""

from __future__ import annotations

from dropsort.agent.agent import AgentSession
from dropsort.agent.rules_nlu import parse
from dropsort.agent.tools_browse import parse_browse, preview_browse, browse_question, fill_browse
from types import SimpleNamespace


def test_parse_open_chrome_then_youtube() -> None:
    intent = parse("open chrome then youtube")
    assert intent.action == "browse_web"
    assert intent.args["browser"] == "Google Chrome"
    assert intent.args.get("home_only") is False
    assert not intent.args.get("query")


def test_parse_with_query() -> None:
    intent = parse("open brave then youtube lo-fi hip hop")
    assert intent.action == "browse_web"
    assert "Brave" in intent.args["browser"]
    assert "lo-fi" in intent.args["query"].lower() or "lo fi" in intent.args["query"].lower()


def test_open_chrome_and_search_keeps_the_query() -> None:
    intent = parse("open google chrome and search youtube")
    assert intent.action == "browse_web"
    assert intent.args["browser"] == "Google Chrome"
    assert intent.args["site"] == "google"
    assert intent.args["query"].lower() == "youtube"
    again = parse("open chrome and search for youtube")
    assert again.action == "browse_web" and again.args["query"].lower() == "youtube"


def test_parse_youtube_search() -> None:
    intent = parse("search youtube for cooking pasta")
    assert intent.action == "browse_web"
    assert "pasta" in intent.args["query"]


def test_asks_for_query_then_confirms() -> None:
    q = browse_question({"browser": "Google Chrome", "site": "youtube", "query": "", "home_only": False})
    assert q is not None
    assert q[0] == "query"
    args = {"browser": "Google Chrome", "query": "", "home_only": False}
    assert fill_browse(args, "query", "never gonna give you up") == ""
    assert args["query"] == "never gonna give you up"
    preview = preview_browse(None, type("I", (), {"args": args})(), None)
    assert "Confirm" in preview or "confirm" in preview.lower() or "search YouTube" in preview
    assert "never gonna give you up" in preview


def test_is_plan_skips_youtube_chain() -> None:
    from dropsort.agent.agent import AgentSession

    sess = AgentSession(SimpleNamespace(config=SimpleNamespace(voice_followup_seconds=8, agent_confirm_risky=True, agent_phrase_aliases={}), store=SimpleNamespace(get_category_counts=lambda: {}), memory_store=None))
    assert sess.is_plan("open chrome then youtube") is False
    assert sess.is_plan("sort now then tell me what you sorted") is True


def test_agent_dialog_then_confirm(tmp_path) -> None:
    from dropsort.agent.memory import MemoryStore

    host = SimpleNamespace(
        memory_store=MemoryStore(db_path=tmp_path / "m.db"),
        config=SimpleNamespace(
            voice_followup_seconds=8,
            agent_confirm_risky=True,
            agent_phrase_aliases={},
        ),
        store=SimpleNamespace(get_category_counts=lambda: {}),
        _all_plans=[],
        _filtered_plans=lambda p: p,
    )
    sess = AgentSession(host)
    intent, result = sess.handle("open chrome then youtube")
    assert intent.action == "question"
    assert "YouTube" in (result.reply or "") or "youtube" in (result.reply or "").lower()
    intent2, result2 = sess.handle("lofi girl")
    assert intent2.action == "confirm_needed"
    assert "lofi" in (result2.reply or "").lower()
    host.memory_store.close()
