"""The next Mac, browser, file, and learning phrases route correctly."""

from __future__ import annotations

from types import SimpleNamespace

from dropsort.agent.agent import AgentSession
from dropsort.agent.learned import LearnedStore, learned_for
from dropsort.agent.rules_nlu import parse
from dropsort.agent.tools_next import next_needs_confirm, run_file_next, run_learned_recall


def test_next_phrases_route() -> None:
    assert parse("turn on bluetooth").args["value"] == "on"
    assert parse("dark mode").args["action"] == "dark"
    assert parse("sleep the mac").args["action"] == "sleep"
    assert parse("sleep").action == "hide_agent"
    assert parse("shut down").args["action"] == "shutdown"
    assert parse("restart the mac").args["action"] == "restart"
    assert parse("what wifi am i on").args["action"] == "wifi_name"
    assert parse("what apps are open").args["action"] == "apps"
    assert parse("mission control").args["action"] == "mission"
    assert parse("what is the brightness").args["action"] == "brightness_now"
    assert parse("increase the volume by three").args["steps"] == 3
    assert parse("print this page").args["action"] == "print"
    assert parse("save this page as pdf").args["action"] == "pdf"
    assert parse("copy the link").args["action"] == "copy_link"
    assert parse("bookmark this page").args["action"] == "bookmark"
    assert parse("reopen the last tab").args["action"] == "reopen"
    assert parse("close other tabs").args["action"] == "close_others"
    assert parse("go to the address bar").args["action"] == "address"
    assert parse("record the screen").args["action"] == "record"
    assert parse("read the selection").args["action"] == "selection"
    assert parse("what is on the clipboard").args["action"] == "clipboard"
    assert parse("unzip notes").args["action"] == "unzip"
    assert parse("sign this pdf").args["action"] == "sign"
    assert parse("merge a.pdf and b.pdf").args["action"] == "merge"
    assert parse("set an alarm for 7").action == "alarm_set"
    assert parse("call mom").args["who"] == "mom"
    assert parse("search spotlight for notes").args["query"] == "notes"
    assert parse("what have you learned").action == "learned_recall"
    assert parse("summarize this page").action == "page_think"
    assert parse("hide").action == "hide_agent"


def test_risky_next_actions_ask_first() -> None:
    session = AgentSession(SimpleNamespace(config=SimpleNamespace(agent_confirm_risky=True)))
    for phrase, question in (
        ("sleep the mac", "Put this Mac to sleep?"),
        ("shut down", "Shut down this Mac?"),
        ("restart the mac", "Restart this Mac?"),
        ("print this page", "Print this page?"),
        ("close other tabs", "Close the other tabs?"),
        ("call mom", "Call mom?"),
        ("record the screen", "Record the screen for 20 seconds?"),
    ):
        intent, result = session.handle(phrase)
        assert intent.action == "confirm_needed", phrase
        assert result.reply == question, phrase
        session.handle("no")
    assert next_needs_confirm(parse("dark mode")) is None


def test_learned_notes_are_reused(tmp_path) -> None:
    host = SimpleNamespace(memory_store=SimpleNamespace(db_path=tmp_path / "sunny_memory.db"))
    store = learned_for(host)
    store.remember("notes.txt", "notes.txt", "The invoice total is forty dollars and the client is Priya.")
    assert isinstance(store, LearnedStore)
    assert (tmp_path / "sunny_learned.db").exists()
    asked = parse("what did you learn about invoice")
    assert asked.args["query"] == "invoice"
    result = run_learned_recall(host, asked, None)
    assert result.ok
    assert "Priya" in result.reply
    store.mark_last_weak()
    missed = run_learned_recall(host, asked, None)
    assert not missed.ok


def test_later_question_sees_the_article_note(tmp_path) -> None:
    host = SimpleNamespace(
        memory_store=SimpleNamespace(db_path=tmp_path / "sunny_memory.db"),
        store=SimpleNamespace(get_category_counts=lambda: {}),
        config=SimpleNamespace(),
    )
    learned_for(host).remember(
        "Chrome React hooks",
        "React hooks",
        "A React effect should list every value it reads in the dependency array.",
    )
    session = AgentSession(host)
    facts = session._facts("why is my react effect running twice")
    assert "dependency array" in facts


def test_coding_uses_the_earlier_note(tmp_path) -> None:
    from dropsort.agent.learned import with_learned

    assert parse("read this code").action == "read_screen"
    assert parse("summarize this code").action == "page_think"
    assert parse("explain this code").args["action"] == "explain"
    assert parse("write a python function to sort a list").action != "create_document"
    host = SimpleNamespace(memory_store=SimpleNamespace(db_path=tmp_path / "sunny_memory.db"))
    learned_for(host).remember(
        "hooks article",
        "React hooks",
        "A React effect should list every value it reads in the dependency array.",
    )
    prompt = with_learned(host, "fix the react effect in app.py", "Change the file.")
    assert "dependency array" in prompt


def test_address_only_read_is_not_the_article() -> None:
    from dropsort.agent.tools_screen import _thin_read

    assert _thin_read("freecodecamp.org/news/build-job-search-engine-postgresql-pgvector?via=dailydev")
    assert not _thin_read(
        "Build a job search engine with PostgreSQL and pgvector. "
        "This tutorial covers keyword search and semantic search, then the ingestion pipeline."
    )
    assert parse("read this article").action == "read_screen"
    assert parse("summarize this article").action == "page_think"
    combined = parse("Read this article and give me the summary")
    assert combined.action == "page_think"
    assert combined.args["action"] == "summarize"
    assert parse("read this article and summarize it").action == "page_think"
    working = parse("only summary of working")
    assert working.action == "page_think"
    assert working.args["focus"] == "working"
    examples = parse("summarize the examples from this article")
    assert examples.action == "page_think"
    assert examples.args["focus"] == "examples"
    assert parse("summarize this article").args.get("focus") in (None, "full")
    assert parse("what were the examples").action == "page_ask"
    assert parse("what did the article say about pgvector").action == "page_ask"
    assert parse("explain the second step").action == "page_ask"
    assert parse("summarize the examples from this article").action == "page_think"


def _write_text_pdf(path, text: str) -> None:
    escaped = text.replace("\\", "\\\\").replace("(", "\\(").replace(")", "\\)")
    stream = f"BT /F1 12 Tf 72 720 Td ({escaped}) Tj ET".encode("latin-1")
    objects = [
        b"1 0 obj << /Type /Catalog /Pages 2 0 R >> endobj\n",
        b"2 0 obj << /Type /Pages /Kids [3 0 R] /Count 1 >> endobj\n",
        b"3 0 obj << /Type /Page /Parent 2 0 R /MediaBox [0 0 612 792] /Contents 4 0 R /Resources << /Font << /F1 5 0 R >> >> >> endobj\n",
        f"4 0 obj << /Length {len(stream)} >> stream\n".encode("ascii") + stream + b"\nendstream endobj\n",
        b"5 0 obj << /Type /Font /Subtype /Type1 /BaseFont /Helvetica >> endobj\n",
    ]
    body = bytearray(b"%PDF-1.4\n")
    offsets = []
    for obj in objects:
        offsets.append(len(body))
        body.extend(obj)
    xref = len(body)
    body.extend(f"xref\n0 {len(objects) + 1}\n0000000000 65535 f \n".encode("ascii"))
    for offset in offsets:
        body.extend(f"{offset:010d} 00000 n \n".encode("ascii"))
    body.extend(f"trailer << /Size {len(objects) + 1} /Root 1 0 R >>\nstartxref\n{xref}\n%%EOF\n".encode("ascii"))
    path.write_bytes(body)


def test_read_and_summarize_a_pdf(tmp_path, monkeypatch) -> None:
    from dropsort.agent import tools_more

    pdf = tmp_path / "search-notes.pdf"
    _write_text_pdf(pdf, "Keyword search uses tsvector. Semantic search uses pgvector.")
    assert parse("read this pdf").action == "pdf_read"
    assert parse("read this pdf").action != "open_file"
    assert parse("summarize this pdf").action == "pdf_read"
    assert parse("summarize this pdf").args["action"] == "summarize"
    host = SimpleNamespace(pdf_path=str(pdf))
    session = SimpleNamespace(last_article=None, last_summary=None, last_paths=[])
    read = tools_more.run_pdf_read(host, parse("read this pdf"), session)
    assert read.ok
    assert "tsvector" in read.reply
    assert "pgvector" in session.last_article["text"]
    monkeypatch.setattr(
        tools_more,
        "_detailed_summary",
        lambda host, text, request="", focus="full": "Keyword search uses tsvector.\nSemantic search uses pgvector.",
    )
    summary = tools_more.run_pdf_read(host, parse("summarize this pdf"), session)
    assert summary.ok
    assert summary.reply.startswith("Summary")
    assert "tsvector" in summary.reply
    assert session.last_summary["text"]


def test_read_a_document_and_a_word_file(tmp_path) -> None:
    import zipfile

    from dropsort.agent import tools_more

    note = tmp_path / "search.md"
    note.write_text("Keyword search uses tsvector.\nSemantic search uses pgvector.\n", encoding="utf-8")
    word = tmp_path / "search.docx"
    xml = (
        '<?xml version="1.0"?>'
        '<w:document xmlns:w="http://schemas.openxmlformats.org/wordprocessingml/2006/main">'
        "<w:body><w:p><w:r><w:t>Docker starts Postgres.</w:t></w:r></w:p></w:body></w:document>"
    )
    with zipfile.ZipFile(word, "w") as archive:
        archive.writestr("word/document.xml", xml)
    assert parse("read this document").action == "doc_read"
    assert parse("read this word file").action == "doc_read"
    assert parse("summarize this document").args["action"] == "summarize"
    assert parse("what does this document say about pgvector").action == "page_ask"
    session = SimpleNamespace(last_article=None, last_summary=None, last_paths=[])
    text_result = tools_more.run_doc_read(SimpleNamespace(doc_path=str(note)), parse("read this document"), session)
    assert text_result.ok and "tsvector" in text_result.reply
    word_result = tools_more.run_doc_read(SimpleNamespace(doc_path=str(word)), parse("read this word file"), session)
    assert word_result.ok and "Docker starts Postgres" in word_result.reply
    assert "Docker starts Postgres" in session.last_article["text"]


def test_read_an_image_keeps_the_text_for_questions(tmp_path) -> None:
    from PIL import Image

    from dropsort.agent import tools_more

    image = tmp_path / "diagram.png"
    Image.new("RGB", (80, 40), "#ffffff").save(image)
    assert parse("read this image").action == "image_read"
    assert parse("read this screenshot").action == "image_read"
    assert parse("what's in this image").action == "image_read"
    assert parse("summarize this image").args["action"] == "summarize"
    assert parse("what does this pdf say about pgvector").action == "page_ask"
    host = SimpleNamespace(image_path=str(image), image_text="Keyword search uses tsvector.")
    session = SimpleNamespace(last_article=None, last_summary=None, last_paths=[])
    result = tools_more.run_image_read(host, parse("read this image"), session)
    assert result.ok
    assert "tsvector" in result.reply
    assert result.images == [str(image)]
    assert "tsvector" in session.last_article["text"]


def test_article_question_uses_the_page_just_read(monkeypatch) -> None:
    from dropsort.agent import tools_more

    monkeypatch.setattr(
        tools_more,
        "_ask_model",
        lambda host, prompt, predict=280: "pgvector stores the embedding. <br> Keyword search uses tsvector.",
    )
    session = SimpleNamespace(
        last_article={
            "title": "Job search",
            "text": "pgvector stores the embedding.\nKeyword search uses tsvector.",
        },
        last_summary=None,
    )
    result = tools_more.run_page_ask(SimpleNamespace(), parse("what did the article say about pgvector"), session)
    assert result.ok
    assert "<br>" not in result.reply
    assert "pgvector" in result.reply
    assert "tsvector" in result.reply


def test_saving_a_summary_to_notes_asks_first(tmp_path) -> None:
    class Notes:
        name = "test"

        def __init__(self) -> None:
            self.saved = []

        def add_note(self, title: str, body: str) -> str:
            self.saved.append((title, body))
            return "note-1"

        def delete_note(self, nid: str) -> None:
            self.saved.clear()

    notes = Notes()
    host = SimpleNamespace(
        life_backend=notes,
        memory_store=SimpleNamespace(db_path=tmp_path / "sunny_memory.db"),
        config=SimpleNamespace(agent_confirm_risky=True),
    )
    session = AgentSession(host)
    assert parse("save the summary to notes").action == "summary_note"
    assert parse("put the summary in notes").action == "summary_note"
    intent, missing = session.handle("save the summary to notes")
    assert intent.action == "summary_note"
    assert missing is not None and not missing.ok
    assert notes.saved == []

    session.last_summary = {"title": "Summary", "text": "Keyword search uses tsvector."}
    intent, asked = session.handle("save the summary to notes")
    assert intent.action == "confirm_needed"
    assert asked is not None and asked.reply == "Save this summary to Notes?"
    assert notes.saved == []
    intent, cancelled = session.handle("no")
    assert notes.saved == []

    session.handle("save the summary to notes")
    intent, saved = session.handle("yes")
    assert saved is not None and saved.ok
    assert notes.saved == [("Summary", "Keyword search uses tsvector.")]


def test_summary_download_saves_the_chart(tmp_path) -> None:
    from dropsort.agent.tools_more import _flow_chart, run_summary_download

    chart = _flow_chart(
        "Scrape the job listings\nStore the text in Postgres\nCreate the vector index\nSearch by keyword or meaning",
        tmp_path / "flow.png",
    )
    assert chart is not None and chart.is_file()
    assert parse("download the summary").action == "summary_download"
    assert parse("save the summary").action == "summary_download"
    assert parse("download").action == "browser_next"
    assert parse("download").args["action"] == "download"
    session = SimpleNamespace(last_summary={"title": "Article", "text": "Keyword and vector search.", "images": [str(chart)]})
    host = SimpleNamespace(summary_dir=str(tmp_path))
    result = run_summary_download(host, parse("download the summary"), session)
    assert result.ok
    saved = tmp_path / "Sunny summary.html"
    assert saved.is_file()
    assert "Keyword and vector search" in saved.read_text(encoding="utf-8")
    assert (tmp_path / "Sunny summary-1.png").is_file()
    host.memory_store = SimpleNamespace(db_path=tmp_path / "sunny_memory.db")
    host.config = SimpleNamespace()
    live = AgentSession(host)
    live.last_summary = session.last_summary
    intent, saved_reply = live.handle("download")
    assert intent.action == "summary_download"
    assert saved_reply is not None and saved_reply.ok
    assert (tmp_path / "Sunny summary 2.html").is_file()


def test_unzip_extracts_beside_the_zip(tmp_path) -> None:
    import zipfile

    archive = tmp_path / "notes.zip"
    with zipfile.ZipFile(archive, "w") as zf:
        zf.writestr("hello.txt", "hello")
    host = SimpleNamespace(config=SimpleNamespace(watch_dirs=[str(tmp_path)]), store=None)
    result = run_file_next(
        host,
        parse("unzip notes"),
        SimpleNamespace(last_paths=[], last_records=[]),
    )
    assert result.ok
    assert (tmp_path / "notes" / "hello.txt").read_text(encoding="utf-8") == "hello"
