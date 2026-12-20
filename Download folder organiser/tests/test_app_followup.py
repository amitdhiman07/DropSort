"""Remembering the app that was just opened: "open chrome" … "youtube"."""

from __future__ import annotations

from types import SimpleNamespace

import pytest

from dropsort.agent import agent as agent_mod
from dropsort.agent.agent import AgentSession
from dropsort.agent.memory import MemoryStore
from dropsort.agent.rules_nlu import parse
from dropsort.agent.tools import ToolResult
from dropsort.voice_agent import UtteranceSegmenter, VoiceCommandListener


@pytest.fixture
def sess(tmp_path, monkeypatch):
    opened = []
    for name in ("launch_thing", "browse_web", "close_thing"):
        monkeypatch.setitem(agent_mod.HANDLERS, name, lambda h, i, s: opened.append(i) or ToolResult("ok"))
    now = [100.0]
    store = MemoryStore(db_path=tmp_path / "m.db")
    host = SimpleNamespace(
        memory_store=store,
        config=SimpleNamespace(voice_followup_seconds=8, agent_confirm_risky=True, agent_phrase_aliases={}),
        store=SimpleNamespace(get_category_counts=lambda: {}), _all_plans=[], _filtered_plans=lambda p: p,
    )
    s = AgentSession(host, clock=lambda: now[0])
    s.now, s.opened = now, opened
    yield s
    store.close()


def say(s, text, wait=0.0):
    s.now[0] += wait
    intent, _ = s.handle(text, from_voice=True)
    if intent.action != "ignored":
        s.open_conversation()
    return intent


@pytest.mark.parametrize("phrase", ["youtube", "open youtube", "go to YouTube", "and then you tube please", "drop youtube"])
def test_youtube_after_chrome_opens_without_wake_or_confirm(sess, phrase) -> None:
    say(sess, "drop open chrome")
    intent = say(sess, phrase, wait=12)
    assert intent.action == "browse_web" and intent.args["browser"] == "Google Chrome"
    assert len(sess.opened) == 2 and sess.pending is None


def test_the_opened_browser_name_is_not_a_search(sess) -> None:
    say(sess, "drop open chrome")
    assert say(sess, "Google Chrome", wait=4).action == "ignored"
    assert say(sess, "youtube", wait=2).action == "browse_web"


def test_context_follows_the_browser_and_site(sess) -> None:
    say(sess, "drop open safari")
    assert say(sess, "gmail", wait=5).args["site"] == "gmail"
    assert sess.opened[-1].args["browser"] == "Safari"
    say(sess, "youtube", wait=20)  # each step renews the context
    assert say(sess, "search lofi girl", wait=5).action == "browse_web"
    assert sess.opened[-1].args["site"] == "youtube" and sess.opened[-1].args["query"] == "lofi girl"


def test_ordinary_talk_is_still_ignored(sess) -> None:
    assert say(sess, "youtube").action == "ignored"
    say(sess, "drop open chrome")
    for talk in ("i watched youtube yesterday", "lunch is ready", "sort now"):
        assert say(sess, talk, wait=9 if talk.startswith("i ") else 1).action == "ignored"
    assert say(sess, "youtube", wait=40).action == "ignored"  # window over: needs the wake word again
    assert say(sess, "drop youtube").action == "browse_web"


def test_closing_the_app_forgets_it(sess) -> None:
    say(sess, "drop open chrome")
    say(sess, "drop close chrome")
    assert sess.app_context is None


def test_sentence_started_in_time_is_accepted(sess) -> None:
    say(sess, "drop status")
    sess.now[0] += 7
    sess.note_speech("open")
    assert say(sess, "open slack", wait=4).action == "launch_thing"
    sess.note_speech("")


def test_go_to_is_not_resume() -> None:
    assert parse("go to youtube").action == "browse_web"
    assert parse("go to downloads").action == "launch_thing"
    assert parse("go").action == "resume"


def test_segmenter_keeps_words_across_engine_restart() -> None:
    seg = UtteranceSegmenter(stable_secs=1.0)
    seg.feed("drop open", False, 0.0, 1)
    seg.feed("youtube", False, 0.5, 2)
    assert seg.tick(2.0) == "drop open youtube"
    assert seg.tick(5.0) is None


def test_words_said_over_a_short_reply_survive() -> None:
    lst = VoiceCommandListener()
    lst.set_suppressed(True, "Opening Google Chrome.")
    assert lst._keep_tail
    seg = UtteranceSegmenter(stable_secs=1.0)
    seg.feed("Opening Google Chrome open Google Docs", False, 0.0, 1)
    seg.drop_echo(lst._echo_words, 4)
    assert seg.pending_text() == "open Google Docs"
    lst.set_suppressed(True, "Shall I sort it?")
    assert not lst._keep_tail


def test_helper_crash_restarts_a_limited_number_of_times(monkeypatch) -> None:
    lst = VoiceCommandListener()
    starts = []
    monkeypatch.setattr(lst, "start", lambda: starts.append(1) or setattr(lst, "_running", True))
    monkeypatch.setattr(lst, "_stop_macos", lambda: None)
    lst._running = True
    for _ in range(5):
        lst._restart_after_crash(lst._mac_gen)
    assert len(starts) == 3 and not lst.is_listening


@pytest.mark.parametrize("phrase,query", [
    ("UFC", "UFC"), ("drop UFC", "UFC"), ("I want to see UFC video on YouTube", "UFC video"),
    ("play lofi girl", "lofi girl"), ("show me some UFC highlights", "UFC highlights"), ("watch UFC", "UFC"),
])
def test_topic_is_searched_on_the_open_site(sess, phrase, query) -> None:
    say(sess, "drop open brave")
    say(sess, "YouTube", wait=3)
    intent = say(sess, phrase, wait=6)
    assert intent.action == "browse_web", intent
    assert (intent.args["site"], intent.args["query"], intent.args["browser"]) == ("youtube", query, "Brave Browser")


def test_people_talking_nearby_do_not_start_searches(sess) -> None:
    say(sess, "drop open brave")
    say(sess, "youtube", wait=3)
    for talk in ("can you come here", "it has opened but", "hello", "okay then", "my invoices"):
        n = len(sess.opened)
        say(sess, talk, wait=0.5)
        assert len(sess.opened) == n, talk
    say(sess, "ufc", wait=1)
    n = len(sess.opened)
    assert say(sess, "mummy abhi", wait=3).action == "ignored" and len(sess.opened) == n  # only one bare topic
    assert say(sess, "drop boxing", wait=3).args["query"] == "boxing"


def test_own_commands_and_files_still_win(sess) -> None:
    say(sess, "drop open brave")
    say(sess, "youtube", wait=3)
    for phrase in ("drop status", "drop pause", "drop find my stripe invoice", "drop how many files"):
        assert sess.understand(phrase, True, use_llm=False).action != "browse_web", phrase


def test_site_search_needs_no_context() -> None:
    i = parse("I want to see UFC video on YouTube")
    assert i.action == "browse_web" and i.args["query"] == "UFC video" and i.args["site"] == "youtube"
    i = parse("open youtube brave browser")
    assert i.args["browser"] == "Brave Browser" and i.args["home_only"]
    assert parse("find the invoice in downloads").action != "browse_web"


def test_local_ai_gets_the_context_and_keeps_its_details(sess) -> None:
    from dropsort.agent.llm_nlu import _intent_from_call

    i = _intent_from_call("browse_web", {"site": "YouTube", "query": "ufc 300"}, [])
    assert i.args["query"] == "ufc 300" and i.args["site"] == "youtube"
    assert _intent_from_call("launch_thing", {"target": "Slack"}, []).args["target"] == "Slack"
    assert _intent_from_call("launch_thing", {}, []) is None
    say(sess, "drop open brave")
    say(sess, "youtube", wait=3)
    seen = {}
    sess._llm = lambda text, **kw: seen.update(kw) or i
    out = sess.refine_with_llm(parse("zzz qqq"), "zzz qqq", False)
    assert "youtube" in seen["state_summary"] and out.args["browser"] == "Brave Browser"
