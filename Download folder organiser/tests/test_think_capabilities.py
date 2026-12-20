"""Development, maths, science, solutions, and research stay local and off the live Mac."""

from __future__ import annotations

from types import SimpleNamespace

from dropsort.agent.agent import AgentSession
from dropsort.agent.learned import learned_for
from dropsort.agent.rules_nlu import parse
from dropsort.agent.tools_ahead import run_error_explain
from dropsort.agent.tools_step import run_code_explain
from dropsort.agent.tools_think import _lite_hits, run_think_task


def _host(tmp_path, **extra):
    data = dict(
        memory_store=SimpleNamespace(db_path=tmp_path / "sunny_memory.db"),
        config=SimpleNamespace(agent_confirm_risky=True),
    )
    data.update(extra)
    return SimpleNamespace(**data)


def test_think_phrases_route() -> None:
    assert parse("solve 3x + 2 = 11").action == "think_task"
    assert parse("solve 3x + 2 = 11").args["kind"] == "math"
    assert parse("what is the derivative of x squared").args["kind"] == "math"
    assert parse("explain photosynthesis").args["kind"] == "science"
    assert parse("why is the sky blue").action == "think_task"
    assert parse("how do I fix a python import error").args["kind"] == "dev"
    assert parse("write a python function to reverse a string").action == "think_task"
    assert parse("debug this traceback").args["kind"] == "dev"
    assert parse("research how docker volumes work").args["kind"] == "research"
    assert parse("look this up on google").args["kind"] == "research"
    assert parse("google and tell me how dns works").args["kind"] == "research"
    assert parse("help me solve this problem").action == "think_task"
    assert parse("what should I do about a merge conflict").action == "think_task"
    assert parse("calculate 12 times 8").action == "calculate_thing"
    assert parse("12 * 8").action == "calculate_thing"
    assert parse("explain this code").action == "page_think"
    assert parse("explain this error").args["action"] == "explain"
    assert parse("explain the second step").action == "page_ask"
    assert parse("what does this code do").action == "code_explain"
    assert parse("search for python").action == "search"
    assert parse("search the web for python").action == "browse_web"
    assert parse("help").action == "help"
    assert parse("find the invoice").action == "search"
    assert parse("look up the invoice").action != "think_task"
    assert parse("write a react hook for debounce").args["kind"] == "dev"
    assert parse("what is a race condition").args["kind"] == "dev"
    assert parse("fix this bug").action == "think_task"
    assert parse("fix the readme to add install steps").action == "doc_change"
    assert parse("run this code").action == "code_run"
    assert parse("read this code").action == "read_screen"


def test_linear_equation_is_solved_without_the_network(tmp_path) -> None:
    host = _host(tmp_path)
    result = run_think_task(host, parse("solve 3x + 2 = 11"), None)
    assert result.ok
    assert "x = 3" in result.reply


def test_unsure_task_researches_learns_and_answers(tmp_path, monkeypatch) -> None:
    def boom(*_args, **_kwargs):
        raise AssertionError("research must not use the network in tests")

    monkeypatch.setattr("dropsort.agent.tools_think._fetch", boom)
    calls = []

    def answer(question, kind, notes, researched):
        calls.append((kind, researched, notes))
        assert researched
        assert "named volume" in notes
        return "A named volume keeps Docker data after the container is removed."

    host = _host(
        tmp_path,
        think_answer=answer,
        research_pages=[
            {
                "title": "Docker volumes",
                "url": "https://docs.example/volumes",
                "text": "A named volume keeps Docker data after the container is removed.",
            }
        ],
    )
    session = AgentSession(host)
    intent, result = session.handle("research how docker volumes work", from_voice=False)
    assert intent.action == "think_task"
    assert result.ok
    assert "named volume" in result.reply.lower() or "Docker data" in result.reply
    assert "docs.example/volumes" in result.reply
    assert calls and calls[0][1] is True
    recalled = learned_for(host).recall("docker volumes")
    assert recalled is not None
    assert "named volume" in recalled[1]


def test_unknown_how_to_uses_the_research_loop(tmp_path, monkeypatch) -> None:
    monkeypatch.setattr(
        "dropsort.agent.tools_think._fetch",
        lambda *_a, **_k: (_ for _ in ()).throw(AssertionError("no network")),
    )

    def answer(question, kind, notes, researched):
        if researched and "scattering" in notes:
            return "The sky looks blue because air scatters shorter blue wavelengths more than red."
        return "UNSURE"

    host = _host(
        tmp_path,
        think_answer=answer,
        research_pages=[
            {
                "title": "Sky colour",
                "url": "https://science.example/sky",
                "text": "Rayleigh scattering makes the sky look blue.",
            }
        ],
    )
    session = AgentSession(host)
    intent, result = session.handle("why is the sky blue", from_voice=False)
    assert intent.action == "think_task"
    assert result.ok
    assert "blue" in result.reply.lower()
    assert "science.example/sky" in result.reply


def test_lite_results_keep_the_real_page(monkeypatch) -> None:
    page = """
    <a rel="nofollow" href="//duckduckgo.com/l/?uddg=https%3A%2F%2Fdocs.docker.com%2Fengine%2Fstorage%2Fvolumes%2F&amp;rut=abc" class='result-link'>Volumes | Docker Docs</a>
    <td class='result-snippet'>Named volumes keep Docker data after the container is removed.</td>
    """
    monkeypatch.setattr("dropsort.agent.tools_think._fetch", lambda url, limit=250_000: page)
    hits = _lite_hits("docker volumes")
    assert hits
    assert hits[0][0].startswith("Volumes")
    assert hits[0][1] == "https://docs.docker.com/engine/storage/volumes/"
    assert "Named volumes" in hits[0][2]


def test_unsure_code_researches_and_learns(tmp_path, monkeypatch) -> None:
    monkeypatch.setattr(
        "dropsort.agent.tools_think._fetch",
        lambda *_a, **_k: (_ for _ in ()).throw(AssertionError("no network")),
    )
    monkeypatch.setattr("dropsort.agent.tools_more._ask_model", lambda *_a, **_k: "UNSURE")

    def answer(question, kind, notes, researched):
        if researched and "dependency array" in notes:
            return "The effect runs twice because the dependency array is missing."
        return "UNSURE"

    host = _host(
        tmp_path,
        code_text="useEffect(() => { load() })",
        think_answer=answer,
        research_pages=[
            {
                "title": "React effects",
                "url": "https://react.example/effects",
                "text": "A React effect should list every value it reads in the dependency array.",
            }
        ],
    )
    explained = run_code_explain(host, parse("what does this code do"), None)
    assert explained.ok
    assert "dependency array" in explained.reply
    assert "react.example/effects" in explained.reply
    assert learned_for(host).recall("dependency array") is not None

    host.error_text = "TypeError: load is not a function"
    debugged = run_error_explain(host, parse("debug this error"), SimpleNamespace(last_article=None))
    assert debugged.ok
    assert "dependency array" in debugged.reply or "react.example" in debugged.reply


def test_solved_task_is_learned_and_reused(tmp_path, monkeypatch) -> None:
    monkeypatch.setattr(
        "dropsort.agent.tools_think._fetch",
        lambda *_a, **_k: (_ for _ in ()).throw(AssertionError("no network")),
    )
    calls = []

    def answer(question, kind, notes, researched):
        calls.append(question)
        return "Blue light scatters more in the air, so the sky looks blue."

    host = _host(tmp_path, think_answer=answer)
    session = AgentSession(host)
    first = session.handle("why is the sky blue", from_voice=False)[1]
    assert first.ok and "scatters" in first.reply
    assert len(calls) == 1

    host.think_answer = lambda *_a: "UNSURE"
    second = session.handle("why is the sky blue", from_voice=False)[1]
    assert second.ok
    assert "learned this earlier" in second.reply.lower()
    assert "scatters" in second.reply
    assert len(calls) == 1

    missed = session.note_feedback(False)
    assert missed.ok
    host.think_answer = answer
    third = run_think_task(host, parse("why is the sky blue"), session)
    assert third.ok and "scatters" in third.reply
    assert "learned this earlier" not in third.reply.lower()
    assert len(calls) == 2


def test_pytest_does_not_fetch_google(tmp_path, monkeypatch) -> None:
    monkeypatch.setattr(
        "dropsort.agent.tools_think._fetch",
        lambda *_a, **_k: (_ for _ in ()).throw(AssertionError("no network")),
    )
    host = _host(tmp_path, think_answer=lambda *_a: "UNSURE")
    result = run_think_task(host, parse("research how tides work"), None)
    assert not result.ok
