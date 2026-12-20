"""Phase 4 — everyday assistant brief + durable chat."""

from __future__ import annotations

from datetime import datetime, timedelta
from pathlib import Path
from types import SimpleNamespace

import pytest

from dropsort.agent.life_backends import Item
from dropsort.agent.memory import MemoryStore
from dropsort.agent.rules_nlu import parse
from dropsort.agent.tools_assistant import parse_assistant, run_assistant_brief


@pytest.fixture
def host(tmp_path: Path):
    store = MemoryStore(db_path=tmp_path / "sunny_memory.db")

    class FakeBE:
        name = "local"

        def list_events(self, start, end):
            return [
                Item(
                    id="1",
                    title="Standup",
                    at=datetime.now().replace(hour=10, minute=0, second=0, microsecond=0),
                    end=datetime.now().replace(hour=10, minute=30, second=0, microsecond=0),
                )
            ]

        def list_reminders(self, start, end):
            return [Item(id="2", title="Call bank", at=datetime.now() + timedelta(hours=2))]

    h = SimpleNamespace(
        memory_store=store,
        life_backend=FakeBE(),
        _all_plans=[1, 2, 3],
        _filtered_plans=lambda plans: plans,
        config=SimpleNamespace(ollama_url="http://localhost:11434", agent_smart_index=False, local_only_ai=True),
    )
    yield h
    store.close()


def test_parse_assistant_phrases() -> None:
    assert parse_assistant("brief me").action == "assistant_brief"
    assert parse_assistant("good morning").action == "assistant_brief"
    assert parse_assistant("what's on today").action == "assistant_brief"
    assert parse_assistant("catch me up").args["when"] == "today"
    assert parse_assistant("brief me for tomorrow").args["when"] == "tomorrow"
    assert parse_assistant("hi") is None


def test_rules_nlu_routes_brief() -> None:
    intent = parse("good morning")
    assert intent.action == "assistant_brief"
    intent2 = parse("brief me")
    assert intent2.action == "assistant_brief"


def test_run_brief(host) -> None:
    from dropsort.agent.rules_nlu import AgentIntent

    res = run_assistant_brief(host, AgentIntent("assistant_brief", args={"when": "today", "greeting": True}), None)
    assert res.ok
    assert "Standup" in res.reply
    assert "Call bank" in res.reply
    assert "3 waiting" in res.reply or "waiting to be sorted" in res.reply


def test_chat_log_persist(tmp_path: Path) -> None:
    store = MemoryStore(db_path=tmp_path / "c.db")
    store.append_chat("user", "brief me")
    store.append_chat("assistant", "Here's your today.")
    store.append_chat("user", "thanks")
    store.append_chat("assistant", "Anytime.")
    pairs = store.recent_chat(limit=8)
    assert any("brief me" in u for u, _a in pairs)
    assert any("Anytime" in a for _u, a in pairs)
    store.close()
