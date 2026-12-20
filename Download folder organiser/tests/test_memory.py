"""Sunny Phase 3 — local memory store, NLU, and agent tools."""

from __future__ import annotations

from pathlib import Path
from types import SimpleNamespace

import pytest

from dropsort.agent.memory import (
    MemoryStore,
    is_sensitive_text,
    parse_remember_body,
)
from dropsort.agent.rules_nlu import AgentIntent, parse
from dropsort.agent.tools_memory import (
    parse_memory,
    run_memory_forget,
    run_memory_list,
    run_memory_remember,
)


@pytest.fixture
def store(tmp_path: Path) -> MemoryStore:
    s = MemoryStore(db_path=tmp_path / "sunny_memory.db")
    yield s
    s.close()


def test_parse_remember_body_person() -> None:
    kind, key, value = parse_remember_body("my accountant is Priya")
    assert kind == "person"
    assert key == "accountant"
    assert "Priya" in value


def test_parse_remember_body_place() -> None:
    kind, key, value = parse_remember_body("put client invoices in Clients folder")
    assert kind == "place"
    assert "invoice" in key or "client" in key
    assert "Clients" in value


def test_sensitive_blocked_for_pattern_but_explicit_ok(store: MemoryStore) -> None:
    assert is_sensitive_text("my salary is 120k")
    item, err = store.upsert(
        kind="preference",
        key="salary",
        value="120k",
        note="my salary is 120k",
        source="pattern",
        allow_sensitive=False,
    )
    assert item is None
    assert "sensitive" in err.lower()

    item2, err2 = store.remember_text("my salary is 120k", source="explicit")
    assert err2 == ""
    assert item2 is not None
    assert item2.value == "120k"


def test_remember_forget_list_undo(store: MemoryStore) -> None:
    item, err = store.remember_text("my accountant is Priya")
    assert err == "" and item is not None
    assert len(store.list_active()) == 1
    assert "Priya" in store.format_list()

    gone = store.forget_query("accountant")
    assert len(gone) == 1
    assert store.list_active() == []

    store.restore(gone[0].id)
    assert len(store.list_active()) == 1


def test_forget_all_undo(store: MemoryStore) -> None:
    store.remember_text("prefer short replies")
    store.remember_text("project Acme redesign is active")
    assert len(store.list_active()) == 2
    store.forget_all()
    assert store.list_active() == []
    n = store.undo_forget_all()
    assert n == 2
    assert len(store.list_active()) == 2


def test_summary_for_relevant(store: MemoryStore) -> None:
    store.remember_text("my accountant is Priya")
    store.remember_text("prefer short replies")
    summary = store.summary_for("email the accountant")
    assert "Priya" in summary
    assert "Known about the user" in summary


def test_parse_memory_nlu() -> None:
    assert parse_memory("remember that my accountant is Priya").action == "memory_remember"
    assert parse_memory("what do you remember").action == "memory_list"
    assert parse_memory("forget everything").action == "memory_forget"
    assert parse_memory("forget my accountant").args["query"]
    assert parse_memory("forget it") is None  # cancel / small talk


def test_rules_nlu_routes_memory() -> None:
    intent = parse("remember that my accountant is Priya")
    assert intent is not None
    assert intent.action == "memory_remember"
    intent2 = parse("what do you remember")
    assert intent2.action == "memory_list"


def test_tool_handlers(tmp_path: Path) -> None:
    host = SimpleNamespace(memory_store=MemoryStore(db_path=tmp_path / "m.db"))
    session = SimpleNamespace()
    r = run_memory_remember(
        host,
        AgentIntent("memory_remember", args={"text": "my accountant is Priya"}),
        session,
    )
    assert r.ok
    assert "Priya" in r.reply
    listed = run_memory_list(host, AgentIntent("memory_list"), session)
    assert "Priya" in listed.reply
    forgotten = run_memory_forget(
        host,
        AgentIntent("memory_forget", args={"query": "accountant", "clear_all": False}),
        session,
    )
    assert forgotten.ok
    assert "Forgot" in forgotten.reply
    host.memory_store.close()
