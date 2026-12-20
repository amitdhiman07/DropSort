"""Sunny learns a correction and only claims improvement when repeats get better."""

from __future__ import annotations

from pathlib import Path
from types import SimpleNamespace

from dropsort.agent.agent import AgentSession
from dropsort.agent.improve import ImproveStore, Outcome, judge
from dropsort.agent.rules_nlu import parse
from dropsort.agent.tools import ToolResult


def _host(tmp_path: Path) -> SimpleNamespace:
    return SimpleNamespace(
        config=SimpleNamespace(voice_followup_seconds=8, agent_confirm_risky=True, agent_phrase_aliases={}),
        store=SimpleNamespace(get_category_counts=lambda: {}),
        memory_store=SimpleNamespace(db_path=tmp_path / "sunny_memory.db"),
        improve_store=ImproveStore(tmp_path / "sunny_improve.db"),
    )


def test_improve_phrase() -> None:
    assert parse("are you improving").action == "improve_status"
    assert parse("are you getting better").action == "improve_status"
    assert parse("help").action == "help"


def test_not_enough_tries_is_not_called_improvement() -> None:
    report = judge([Outcome("click like", "click_screen", False)] * 3)
    assert report.state == "learning"
    assert "Not enough" in report.detail


def test_higher_score_without_repeats_is_not_called_learning() -> None:
    rows = [Outcome(f"early {i}", "search", i >= 4, rated=True) for i in range(8)]
    rows += [Outcome(f"later {i}", "search", True, rated=True) for i in range(8)]
    report = judge(rows)
    assert report.state == "unproven"
    assert "not" in report.detail.lower() or "enough repeated" in report.detail


def test_repeated_requests_that_later_work_count_as_improving() -> None:
    rows = []
    for i in range(4):
        rows.append(Outcome(f"miss {i}", "click_screen", False, rated=True))
        rows.append(Outcome(f"other {i}", "search", True, rated=True))
    for i in range(4):
        rows.append(Outcome(f"miss {i}", "click_screen", True, rated=True))
        rows.append(Outcome(f"other {i}", "search", True, rated=True))
    report = judge(rows)
    assert report.state == "improving"
    assert "repeated" in report.detail.lower()


def test_correction_is_reused_and_unrelated_success_is_not(tmp_path: Path, monkeypatch) -> None:
    seen = []

    def fake_click(host, intent, session):
        target = str((intent.args or {}).get("target") or "")
        seen.append(target)
        if target == "like":
            return ToolResult("Clicked Like.")
        return ToolResult("I couldn't find that.", ok=False)

    import dropsort.agent.agent as agent_mod

    monkeypatch.setitem(agent_mod.HANDLERS, "click_screen", fake_click)
    host = _host(tmp_path)
    sess = AgentSession(host)
    _intent, failed = sess.handle("click thumbs")
    assert failed is not None and not failed.ok
    _intent, fixed = sess.handle("no, click like")
    assert fixed is not None and fixed.ok
    assert host.improve_store.lesson_for("click thumbs") is not None

    seen.clear()
    _intent, again = sess.handle("click thumbs")
    assert again is not None and again.ok
    assert seen == ["like"]

    _intent, other = sess.handle("click subscribe")
    assert other is not None and not other.ok
    assert host.improve_store.lesson_for("click subscribe") is None
    host.improve_store.close()


def test_unrated_success_does_not_count_until_thumbs_up(tmp_path: Path) -> None:
    host = _host(tmp_path)
    outcome_id = host.improve_store.record("open chrome", "launch_thing", True)
    assert judge(host.improve_store.outcomes()).tries == 0
    host.improve_store.rate(outcome_id, True)
    rated = host.improve_store.outcomes()[-1]
    assert rated.ok and rated.rated
    host.improve_store.rate(outcome_id, False)
    missed = host.improve_store.outcomes()[-1]
    assert not missed.ok and missed.rated
    host.improve_store.close()


def test_thumbs_down_then_the_right_request_teaches_the_miss(tmp_path: Path, monkeypatch) -> None:
    seen = []

    def fake_click(host, intent, session):
        target = str((intent.args or {}).get("target") or "")
        seen.append(target)
        return ToolResult(f"Clicked {target}.")

    import dropsort.agent.agent as agent_mod

    monkeypatch.setitem(agent_mod.HANDLERS, "click_screen", fake_click)
    host = _host(tmp_path)
    sess = AgentSession(host)
    _intent, first = sess.handle("click thumbs")
    assert first is not None and first.ok
    missed = sess.note_feedback(False)
    assert "missed" in missed.reply.lower()
    _intent, fixed = sess.handle("click like")
    assert fixed is not None and fixed.ok
    assert host.improve_store.lesson_for("click thumbs") is not None
    seen.clear()
    sess.handle("click thumbs")
    assert seen == ["like"]
    host.improve_store.close()


def test_status_reply_uses_the_saved_tries(tmp_path: Path) -> None:
    host = _host(tmp_path)
    for i in range(3):
        host.improve_store.record(f"try {i}", "search", True)
    sess = AgentSession(host)
    intent, result = sess.handle("are you improving")
    assert intent.action == "improve_status"
    assert result is not None and "Not enough" in result.reply
    host.improve_store.close()
