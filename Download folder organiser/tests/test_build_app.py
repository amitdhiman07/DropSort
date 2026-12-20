"""Creating an HTML todo app writes a file and stays off the live Mac."""

from __future__ import annotations

from types import SimpleNamespace

from dropsort.agent.agent import AgentSession
from dropsort.agent.rules_nlu import parse
from dropsort.agent.tools_build import run_build_app


def test_build_phrases_route() -> None:
    assert parse("create a html todo app").action == "build_app"
    assert parse("create a html todo app").args["kind"] == "html"
    assert parse("create a todo app").action == "build_app"
    assert parse("build a calculator app").action == "build_app"
    assert parse("make an html page").action == "build_app"
    assert parse("create a python todo app").args["kind"] == "python"
    assert parse("create a todo list").action == "create_document"
    assert parse("create a todo").action == "create_document"
    assert parse("write a python function to reverse a string").action == "think_task"
    assert parse("open sunny-app.html").action == "open_built"
    assert parse("open sunny-app.html").args["name"] == "sunny-app.html"
    assert parse("open todo.html").action == "open_built"


def test_html_todo_app_is_written_after_confirm(tmp_path, monkeypatch) -> None:
    monkeypatch.setattr("dropsort.platform_utils.open_file", lambda path: True)
    host = SimpleNamespace(
        downloads_dir=str(tmp_path),
        memory_store=SimpleNamespace(db_path=tmp_path / "sunny_memory.db"),
        config=SimpleNamespace(agent_confirm_risky=True),
    )
    session = AgentSession(host)
    intent, result = session.handle("create a html todo app")
    assert intent.action == "confirm_needed"
    assert result is not None and result.reply == "Create todo.html in Downloads?"
    assert list(tmp_path.glob("*.html")) == []

    intent, result = session.handle("yes")
    assert result is not None and result.ok
    dest = tmp_path / "todo.html"
    assert dest.exists()
    html = dest.read_text(encoding="utf-8")
    assert "<form id=\"add\">" in html
    assert "localStorage" in html
    assert "Delete" in html
    assert "Created and opened todo.html" in result.reply

    opened = session.handle("open todo.html")[1]
    assert opened is not None and opened.ok
    assert "todo.html" in opened.reply

    later = AgentSession(host)
    again = later.handle("open it")[1]
    assert again is not None and again.ok
    assert "todo.html" in again.reply


def test_design_followups_update_the_created_site(tmp_path, monkeypatch) -> None:
    monkeypatch.setattr("dropsort.platform_utils.open_file", lambda path: True)
    host = SimpleNamespace(
        downloads_dir=str(tmp_path),
        memory_store=SimpleNamespace(db_path=tmp_path / "sunny_memory.db"),
        config=SimpleNamespace(agent_confirm_risky=True),
        answer_model="gpt-oss:20b",
        revise_source=lambda request, original: original.replace("</style>", "  .card { transition: transform .2s; }\n</style>")
        if "motion" in request
        else original.replace("</style>", "  body { background: #111; color: #fff; }\n</style>"),
    )
    session = AgentSession(host)
    session.handle("create a html todo app")
    session.handle("yes")
    intent, result = session.handle("add css")
    assert intent.action == "confirm_needed"
    assert result is not None and result.reply == "Update todo.html?"
    intent, result = session.handle("yes")
    assert result is not None and result.ok
    html = (tmp_path / "todo.html").read_text(encoding="utf-8")
    assert "background: #111" in html
    assert "Model: gpt-oss:20b" in result.reply
    assert "Learning:" in result.reply
    session.handle("add motion")
    session.handle("yes")
    moved = (tmp_path / "todo.html").read_text(encoding="utf-8")
    assert "transition" in moved
    milk = session.handle("add milk")
    assert milk[0].action != "revise_built"
    assert "Update todo.html?" not in ((milk[1].reply if milk[1] else "") or "")
    intent, result = session.handle("make it interactive")
    assert intent.action == "confirm_needed"
    assert result is not None and result.reply == "Update todo.html?"


def test_failed_edit_researches_and_names_the_source(tmp_path, monkeypatch) -> None:
    monkeypatch.setattr("dropsort.platform_utils.open_file", lambda path: True)
    calls = {"n": 0}

    def ask(host, session, path, original, request, notes, model):
        calls["n"] += 1
        if "transition" not in notes.lower():
            return "", "gpt-oss:20b"
        return original.replace("</style>", "  button { transition: .2s; }\n</style>"), "gpt-oss:20b"

    monkeypatch.setattr("dropsort.agent.tools_build._ask_revision", ask)
    host = SimpleNamespace(
        downloads_dir=str(tmp_path),
        memory_store=SimpleNamespace(db_path=tmp_path / "sunny_memory.db"),
        config=SimpleNamespace(agent_confirm_risky=True),
        answer_model="gpt-oss:20b",
        research_pages=[{"url": "https://example.test/css-motion", "title": "Motion", "text": "Use a CSS transition."}],
    )
    session = AgentSession(host)
    session.handle("create a html todo app")
    session.handle("yes")
    session.handle("add motion")
    intent, result = session.handle("yes")
    assert result is not None and result.ok
    assert "Researched: https://example.test/css-motion" in result.reply
    assert "Model: gpt-oss:20b" in result.reply
    assert "transition" in (tmp_path / "todo.html").read_text(encoding="utf-8")
    assert calls["n"] == 1


def test_car_site_researches_before_it_is_written(tmp_path, monkeypatch) -> None:
    monkeypatch.setattr("dropsort.platform_utils.open_file", lambda path: True)
    monkeypatch.setattr("dropsort.agent.tools_docs._ai", lambda host: ("http://localhost:11434", "gpt-oss:20b"))
    seen = {}

    def answer(prompt, url="", model="", think=None, **_kwargs):
        seen["prompt"] = prompt
        return (
            "```html\n<!DOCTYPE html><html><head><title>Cars</title></head>"
            "<body><h1>Cars</h1><script>void 0</script></body></html>\n```"
        )

    monkeypatch.setattr("dropsort.agent.llm_nlu.answer_with_ollama", answer)
    host = SimpleNamespace(
        downloads_dir=str(tmp_path),
        memory_store=SimpleNamespace(db_path=tmp_path / "sunny_memory.db"),
        config=SimpleNamespace(agent_confirm_risky=True),
        allow_build=True,
        answer_model="gpt-oss:20b",
        research_pages=[{
            "url": "https://example.test/car-sites",
            "title": "Car site layout",
            "text": "Car sites use a wide hero, model cards, and a detail panel.",
        }],
    )
    session = AgentSession(host)
    session.handle("create a website which is related to cars in html")
    intent, result = session.handle("yes")
    assert result is not None and result.ok
    assert "Which direction should I use?" in result.reply
    assert list(tmp_path.glob("*.html")) == []
    intent, result = session.handle("Photo homepage")
    assert result is not None and result.ok
    assert "wide hero" in seen["prompt"]
    assert "Researched: https://example.test/car-sites" in result.reply
    html = next(tmp_path.glob("*.html")).read_text(encoding="utf-8")
    assert html.startswith("<!DOCTYPE html>")
    assert "</html>" in html
    assert "```" not in html
    assert "https://thumb.wikimedia.org/" in html
    assert "Search cars" in html


def test_broken_css_rewrite_does_not_replace_the_page(tmp_path, monkeypatch) -> None:
    monkeypatch.setattr("dropsort.platform_utils.open_file", lambda path: True)
    host = SimpleNamespace(
        downloads_dir=str(tmp_path),
        memory_store=SimpleNamespace(db_path=tmp_path / "sunny_memory.db"),
        config=SimpleNamespace(agent_confirm_risky=True),
        answer_model="gpt-oss:20b",
        revise_source="```html\n<!DOCTYPE html><html><body>cut off",
    )
    session = AgentSession(host)
    session.handle("create a html todo app")
    session.handle("yes")
    before = (tmp_path / "todo.html").read_text(encoding="utf-8")
    session.handle("add css")
    intent, result = session.handle("yes")
    assert result is not None and result.ok
    fixed = (tmp_path / "todo.html").read_text(encoding="utf-8")
    assert fixed != before
    assert fixed.startswith("<!DOCTYPE html>")
    assert "</html>" in fixed
    assert "```" not in fixed
    assert "<script" in fixed


def test_add_css_uses_the_file_on_screen(tmp_path, monkeypatch) -> None:
    monkeypatch.setattr("dropsort.platform_utils.open_file", lambda path: True)
    car = tmp_path / "sunny-app 2.html"
    car.write_text(
        "```html\n<!DOCTYPE html>\n<html><head><title>Car Showcase</title><style>body{color:red;}",
        encoding="utf-8",
    )
    steps = []
    host = SimpleNamespace(
        downloads_dir=str(tmp_path),
        memory_store=SimpleNamespace(db_path=tmp_path / "sunny_memory.db"),
        config=SimpleNamespace(agent_confirm_risky=True),
        answer_model="gpt-oss:20b",
        screen_file=str(car),
        progress=steps.append,
        research_pages=[{"url": "https://example.test/car-css", "title": "Car CSS", "text": "Use a dark hero and card hover."}],
    )
    session = AgentSession(host)
    preview = tmp_path / "car-css.png"
    preview.write_bytes(
        b"\x89PNG\r\n\x1a\n\x00\x00\x00\rIHDR\x00\x00\x00\x01\x00\x00\x00\x01\x08\x02\x00\x00\x00\x90wS\xde"
        b"\x00\x00\x00\x0cIDATx\x9cc\xf8\xcf\xc0\x00\x00\x00\x03\x00\x01\x00\x05\xfe\xd4\xef\x00\x00\x00\x00IEND\xaeB`\x82"
    )
    host.research_pages[0]["image"] = str(preview)
    intent, result = session.handle("add css")
    assert intent.action == "confirm_needed"
    assert result is not None and result.reply == "Update sunny-app 2.html?"
    intent, result = session.handle("yes")
    assert result is not None and result.ok
    assert "Which direction should I use?" in result.reply
    assert str(preview) in result.images
    assert "Sporty 1" in car.read_text(encoding="utf-8") or "```html" in car.read_text(encoding="utf-8")
    intent, result = session.handle("Dark gallery")
    assert result is not None and result.ok
    html = car.read_text(encoding="utf-8")
    assert html.startswith("<!DOCTYPE html>")
    assert "</html>" in html
    assert "Car Showcase" in html
    assert "```" not in html
    assert "https://thumb.wikimedia.org/" in html
    assert "Search cars" in html
    assert "#121212" in html
    assert "Researched: https://example.test/car-css" in result.reply
    assert any("sunny-app 2.html" in step for step in steps)
    assert any("Researching" in step for step in steps)
    assert any(step.startswith("Search:") for step in steps)
    assert any("https://example.test/car-css" in step for step in steps)
    assert any(step.startswith("Kept:") for step in steps)
    assert any("Reviewing" in step for step in steps)
    assert any("Finalizing" in step for step in steps)


def test_second_design_ask_remembers_the_choice(tmp_path, monkeypatch) -> None:
    monkeypatch.setattr("dropsort.platform_utils.open_file", lambda path: True)
    host = SimpleNamespace(
        downloads_dir=str(tmp_path),
        memory_store=SimpleNamespace(db_path=tmp_path / "sunny_memory.db"),
        config=SimpleNamespace(agent_confirm_risky=True),
        answer_model="gpt-oss:20b",
        research_pages=[{"url": "https://example.test/car-sites", "title": "Car sites", "text": "Use a hero and cards."}],
    )
    session = AgentSession(host)
    session.handle("create a website which is related to cars in html")
    session.handle("yes")
    session.handle("Simple showcase")
    later = AgentSession(host)
    later.handle("create a website which is related to cars in html")
    intent, result = later.handle("yes")
    assert result is not None
    assert "Last time you chose Simple showcase." in result.reply
    assert "Photo homepage" in result.reply
    assert "Dark gallery" in result.reply


def test_model_page_is_kept_when_it_matches_the_brief(tmp_path, monkeypatch) -> None:
    monkeypatch.setattr("dropsort.platform_utils.open_file", lambda path: True)
    page = (
        "<!DOCTYPE html><html><head><title>Brief Cars</title>"
        "<style>body{background:#f7f7f5}</style></head><body>"
        "<header><input type=\"search\" placeholder=\"Search cars\"></header>"
        "<section class=\"hero\"><img src=\"https://example.test/hero.jpg\" alt=\"hero\"><h1>KEPT-BRIEF-PAGE</h1></section>"
        "<main>"
        "<article class=\"card\"><img src=\"https://example.test/a.jpg\"><h3>Roadster</h3></article>"
        "<article class=\"card\"><img src=\"https://example.test/b.jpg\"><h3>Sedan</h3></article>"
        "<article class=\"card\"><img src=\"https://example.test/c.jpg\"><h3>SUV</h3></article>"
        "</main><script>void 0</script></body></html>"
    )
    host = SimpleNamespace(
        downloads_dir=str(tmp_path),
        memory_store=SimpleNamespace(db_path=tmp_path / "sunny_memory.db"),
        config=SimpleNamespace(agent_confirm_risky=True),
        answer_model="gpt-oss:20b",
        app_source=page,
        research_pages=[{"url": "https://example.test/car-sites", "title": "Car sites", "text": "Use a wide hero and cards."}],
        page_look="Photo homepage with search and car photos.",
    )
    session = AgentSession(host)
    session.handle("create a website which is related to cars in html")
    session.handle("yes")
    intent, result = session.handle("Photo homepage")
    assert result is not None and result.ok
    html = next(tmp_path.glob("*.html")).read_text(encoding="utf-8")
    assert "KEPT-BRIEF-PAGE" in html
    assert "Look: Photo homepage with search and car photos." in result.reply


def test_opened_page_is_looked_at_and_rebuilt_when_the_look_fails(tmp_path, monkeypatch) -> None:
    monkeypatch.setattr("dropsort.platform_utils.open_file", lambda path: True)
    seen = {"n": 0}

    def look(_path):
        seen["n"] += 1
        if seen["n"] == 1:
            return "Blank page with missing images."
        return "Dark gallery with search and car photos."

    rebuilt = (
        "<!DOCTYPE html><html><head><title>Car Showcase</title>"
        "<style>body{background:#121212;color:#f4f1ea}</style></head><body>"
        "<header><input type=\"search\" placeholder=\"Search cars\"></header>"
        "<main>"
        "<article class=\"card\"><img src=\"https://example.test/a.jpg\"><h3>REBUILT-FROM-LOOK</h3></article>"
        "<article class=\"card\"><img src=\"https://example.test/b.jpg\"><h3>Sedan</h3></article>"
        "<article class=\"card\"><img src=\"https://example.test/c.jpg\"><h3>SUV</h3></article>"
        "</main><script>void 0</script></body></html>"
    )
    steps = []
    host = SimpleNamespace(
        downloads_dir=str(tmp_path),
        memory_store=SimpleNamespace(db_path=tmp_path / "sunny_memory.db"),
        config=SimpleNamespace(agent_confirm_risky=True),
        answer_model="gpt-oss:20b",
        research_pages=[{"url": "https://example.test/car-css", "title": "Car CSS", "text": "Use a dark hero and card hover."}],
        page_look=look,
        rebuild_page=lambda request, failed, choice: rebuilt,
        progress=steps.append,
    )
    car = tmp_path / "sunny-app 2.html"
    car.write_text(
        "<!DOCTYPE html><html><head><title>Car Showcase</title><style>body{color:red}</style></head>"
        "<body><h1>Sporty 1</h1><script>void 0</script></body></html>",
        encoding="utf-8",
    )
    host.screen_file = str(car)
    session = AgentSession(host)
    session.handle("add css")
    session.handle("yes")
    intent, result = session.handle("Dark gallery")
    assert result is not None and result.ok
    html = car.read_text(encoding="utf-8")
    assert "REBUILT-FROM-LOOK" in html
    assert "#121212" in html
    assert "Look: Dark gallery with search and car photos." in result.reply
    assert any("Looking at the opened page." in step for step in steps)
    assert any("does not match the brief" in step for step in steps)
    assert seen["n"] == 2


def test_homepage_answer_chooses_the_photo_direction(tmp_path, monkeypatch) -> None:
    monkeypatch.setattr("dropsort.platform_utils.open_file", lambda path: True)
    host = SimpleNamespace(
        downloads_dir=str(tmp_path),
        memory_store=SimpleNamespace(db_path=tmp_path / "sunny_memory.db"),
        config=SimpleNamespace(agent_confirm_risky=True),
        answer_model="gpt-oss:20b",
        research_pages=[{
            "url": "https://example.test/car-sites",
            "title": "Car sites",
            "text": "Car Website Templates. Get unlimited downloads on millions of assets. One subscription. A car homepage uses search, a hero photo, and model cards.",
        }],
        page_look="Photo homepage with search and car photos.",
    )
    session = AgentSession(host)
    session.handle("create a website which is related to cars in html")
    intent, result = session.handle("yes")
    assert result is not None
    assert "unlimited downloads" not in result.reply
    assert "1. Photo homepage" in result.reply
    assert result.reply.count("A car homepage uses search, a hero photo, and model cards.") == 1
    understood = session.understand("Photo homepage", False, use_llm=False)
    intent, result = session.handle("Photo homepage", intent=understood)
    assert intent.action == "choose_design"
    assert result is not None and result.ok
    assert "Update " not in result.reply
    assert next(tmp_path.glob("*.html")).exists()


def test_blank_research_preview_is_rejected(tmp_path) -> None:
    from PySide6.QtGui import QImage, QColor
    from dropsort.agent.tools_think import _preview_usable

    blank = tmp_path / "blank.png"
    image = QImage(320, 180, QImage.Format.Format_RGB32)
    image.fill(QColor("white"))
    image.save(str(blank))
    assert not _preview_usable(blank)


def test_build_without_a_test_folder_writes_nothing() -> None:
    result = run_build_app(SimpleNamespace(), parse("create a html todo app"), None)
    assert not result.ok
