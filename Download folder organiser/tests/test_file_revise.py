"""Instruction-based rewrite of arbitrary text / code / docx files."""

from __future__ import annotations

from pathlib import Path
from types import SimpleNamespace

from dropsort.agent.rules_nlu import parse
from dropsort.agent.tools_change import (
    describe_text_diff,
    is_file_revisable,
    parse_change,
    read_revisable_text,
    route_change,
    run_file_revise,
    write_revisable_text,
)


def test_parse_edit_readme_with_instruction() -> None:
    intent = parse_change("edit the readme to add install steps")
    assert intent is not None
    assert intent.action == "doc_change"
    assert "readme" in intent.args["target"]
    assert "install" in intent.args["instruction"].lower()


def test_parse_in_notes_instruction() -> None:
    intent = parse("in notes.txt, fix the typos")
    assert intent.action == "doc_change"
    assert "notes" in intent.args["target"]
    assert "typo" in intent.args["instruction"].lower() or "fix" in intent.args["instruction"].lower()


def test_parse_make_readme_shorter() -> None:
    intent = parse_change("make the readme shorter")
    assert intent is not None
    assert intent.action == "doc_change"
    assert "readme" in intent.args["target"].lower()


def test_parse_change_does_not_steal_find_replace() -> None:
    # Bare "change X to Y in file" belongs to edit_replace, not doc_change
    assert parse_change("change Acme to Acme Corp") is None


def test_is_file_revisable() -> None:
    assert is_file_revisable(Path("notes.md"))
    assert is_file_revisable(Path("app.py"))
    assert is_file_revisable(Path("letter.docx"))
    assert not is_file_revisable(Path("scan.pdf"))
    assert not is_file_revisable(Path("photo.png"))


def test_route_md_to_file_revise(tmp_path: Path) -> None:
    md = tmp_path / "readme.md"
    md.write_text("# Hi\n\nHello.\n", encoding="utf-8")
    host = SimpleNamespace(store=None)
    intent = route_change(host, {"path": str(md), "instruction": "make it shorter"}, None)
    assert intent.action == "file_revise"
    assert intent.args["path"] == str(md)


def test_route_pdf_unsupported(tmp_path: Path) -> None:
    pdf = tmp_path / "scan.pdf"
    pdf.write_bytes(b"%PDF-1.4")
    host = SimpleNamespace(store=None)
    intent = route_change(host, {"path": str(pdf), "instruction": "make it shorter"}, None)
    assert intent.action == "doc_change_unsupported"


def test_route_registry_still_doc_revise(tmp_path: Path, monkeypatch) -> None:
    docx = tmp_path / "Sunny Notes.docx"
    docx.write_bytes(b"PK")  # placeholder; routing only checks registry

    def fake_registry(_host, path: Path):
        return {"path": str(path), "model": {}} if path == docx else None

    monkeypatch.setattr("dropsort.agent.tools_change._registry_doc", fake_registry)
    host = SimpleNamespace(store=None)
    intent = route_change(host, {"path": str(docx), "instruction": "add a section"}, None)
    assert intent.action == "doc_revise"


def test_read_write_roundtrip(tmp_path: Path) -> None:
    md = tmp_path / "notes.md"
    md.write_text("alpha\n\nbeta\n", encoding="utf-8")
    text, err = read_revisable_text(md)
    assert err == "" and text is not None
    write_revisable_text(md, "gamma\n\ndelta\n")
    again, err2 = read_revisable_text(md)
    assert err2 == "" and "gamma" in (again or "")


def test_describe_text_diff() -> None:
    summary = describe_text_diff("one\ntwo\n", "one\nthree\nfour\n")
    assert "line" in summary.lower()


def test_run_file_revise_apply_and_undo(tmp_path: Path, monkeypatch) -> None:
    from dropsort.agent.tools_edit import backups_dir

    md = tmp_path / "todo.md"
    original = "# Todo\n\n- milk\n- eggs\n"
    md.write_text(original, encoding="utf-8")
    revised = "# Todo\n\n- milk\n- eggs\n- bread\n"

    # Point edit backups at tmp so tests don't touch ~/.dropsort
    monkeypatch.setattr("dropsort.agent.tools_edit.backups_dir", lambda: tmp_path / "Edit Backups")

    from dropsort.agent.rules_nlu import AgentIntent

    intent = AgentIntent(
        "file_revise",
        args={
            "path": str(md),
            "instruction": "add bread",
            "_new_text": revised,
            "_old_text": original,
        },
    )
    host = SimpleNamespace(config=SimpleNamespace(watch_dirs=[str(tmp_path)]))
    session = SimpleNamespace(last_paths=[], last_records=[])
    res = run_file_revise(host, intent, session)
    assert res.ok
    assert "bread" in md.read_text(encoding="utf-8")
    assert callable(res.undo)
    msg = res.undo()
    assert "Restored" in msg or "restored" in msg.lower()
    assert md.read_text(encoding="utf-8") == original
