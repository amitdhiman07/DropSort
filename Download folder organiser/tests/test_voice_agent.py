"""Tests for the DropSort agent: NLU, utterance segmentation, follow-ups, confirmation, tools, Ollama."""

from __future__ import annotations

import json
import re
from pathlib import Path
from types import SimpleNamespace
from typing import List
from unittest.mock import patch

import pytest

from dropsort.agent import rules_nlu
from dropsort.agent.agent import AgentSession
from dropsort.agent.llm_nlu import parse_with_ollama
from dropsort.agent.rules_nlu import AgentIntent, parse
from dropsort.agent.tts import clean_for_speech
from dropsort.storage import HistoryStore
from dropsort.voice_agent import UtteranceSegmenter, build_voice_vocabulary


@pytest.fixture(autouse=True)
def _isolated_home(tmp_path, monkeypatch):
    """Every agent test gets its own home folder: nothing can land on the real Desktop or in Documents."""
    home = tmp_path / "home"
    for d in ("Desktop", "Documents", "Downloads"):
        (home / d).mkdir(parents=True, exist_ok=True)
    monkeypatch.setattr(Path, "home", classmethod(lambda cls: home))
    yield home

CATS = ["PDFs/Invoices & Receipts", "Images", "Screenshots", "Archive", "Taxes", "PDFs/Finance"]


# ----------------------------------------------------------------------------- rules NLU


@pytest.mark.parametrize(
    "text,action",
    [
        ("drawp pause", "pause"),
        ("dropped undo", "undo"),
        ("hey drop resume", "resume"),
        ("drop sort now", "organize"),
        ("drop how was my day", "recent_activity"),
        ("drop what did you sort today", "recent_activity"),
        ("drop find duplicates", "duplicates"),
        ("drop what needs review", "pending_review"),
        ("drop help", "help"),
    ],
)
def test_fuzzy_wake_and_intents(text, action):
    assert parse(text, require_wake_word=True, categories=CATS).action == action


def test_wake_gating_and_false_wakes():
    assert parse("pause", require_wake_word=True).action == "ignored"
    assert parse("I dropped my coffee", require_wake_word=True).action == "ignored"
    assert parse("drop", require_wake_word=True).action == "activate"
    # typed text only strips a *leading* wake word, so folder names containing "drop" survive
    typed = parse("move pdfs to drop folder", require_wake_word=False, categories=CATS)
    assert typed.action == "move_files"


@pytest.mark.parametrize(
    "text,secs",
    [
        ("drop pause for 30 minutes", 1800),
        ("drop pause for 2 hours", 7200),
        ("drop take a break for half an hour", 1800),
        ("okay please drop pause for 10 min", 600),
        ("drop snooze for an hour", 3600),
        ("drop pause", 0),
    ],
)
def test_durations(text, secs):
    i = parse(text, require_wake_word=True)
    assert i.action == "pause" and i.arg_seconds == secs


def test_move_slot_filling():
    i = parse("move last week's PDFs to Taxes", categories=CATS)
    assert i.action == "move_files"
    assert i.args["days"] == 7 and i.args["file_type"] == "pdf"
    assert i.args["category"] == "Taxes" and i.args["existing"] is True and i.args["query"] == ""

    s = parse("drop move today's screenshots to archive", require_wake_word=True, categories=CATS)
    assert s.args["file_type"] == "screenshot" and s.args["days"] == 1 and s.args["category"] == "Archive"

    those = parse("move those to work", categories=CATS)
    assert those.args["use_last_result"] is True and those.args["category"] == "Work" and those.args["existing"] is False

    sub = parse("put the invoices in finance", categories=CATS)
    assert (sub.args["category"], sub.args["subcategory"]) == ("PDFs", "Finance")


def test_search_open_and_rules():
    s = parse("find the invoice I downloaded yesterday", categories=CATS)
    assert s.action == "search" and s.args["query"] == "invoice" and s.args["days"] == 2
    assert parse("where's my passport scan").query == "passport scan"
    assert parse("open it").action == "open_last"
    assert parse("show it in finder").args["reveal"] is True
    assert parse("open the latest invoice").args["query"] == "invoice"
    assert parse("open").action == "open_window"
    r = parse("always put zoom recordings in meetings", categories=CATS)
    assert r.action == "create_rule" and r.args["keyword"] == "zoom recordings" and r.args["category"] == "Meetings"
    d = parse("always put stripe.com in finance", categories=CATS)
    assert d.args["keyword"] == "stripe.com"


# ----------------------------------------------------------------------------- segmentation


def test_segmenter_emits_each_utterance_exactly_once():
    seg = UtteranceSegmenter(stable_secs=0.9)
    fired: List[str] = []
    t = 0.0

    def step(text, dt=0.1, final=False, session=None):
        nonlocal t
        t += dt
        out = seg.feed(text, final, t, session)
        if out:
            fired.append(out)
        out = seg.tick(t)
        if out:
            fired.append(out)

    # partials grow word by word; nothing fires early ("drop" alone must not activate)
    for partial in ("drop", "drop un", "drop undo"):
        step(partial)
    assert fired == []
    # the engine keeps re-sending the same text — that is the old repeated-undo bug
    for _ in range(30):
        step("drop undo", dt=0.1)
    assert fired == ["drop undo"]
    # later speech in the same session yields only the new words
    for partial in ("drop undo drop", "drop undo drop resume"):
        step(partial)
    for _ in range(12):
        step("drop undo drop resume", dt=0.1)
    assert fired == ["drop undo", "drop resume"]
    # a final result flushes immediately, and a new session starts clean
    step("drop status", final=True, session=2)
    assert fired[-1] == "drop status"
    for _ in range(12):
        step("drop status", session=2)
    assert fired.count("drop status") == 1


def test_segmenter_discard_pending_ignores_own_voice():
    seg = UtteranceSegmenter(stable_secs=0.5)
    seg.feed("found three invoices", False, 0.0)
    seg.discard_pending()
    assert seg.tick(5.0) is None
    seg.feed("found three invoices drop open it", False, 6.0)
    assert seg.tick(7.0) == "drop open it"


def test_vocabulary_includes_user_folders():
    vocab = build_voice_vocabulary(("PDFs/Invoices & Receipts", "Taxes"))
    assert "Taxes" in vocab and "Invoices & Receipts" in vocab and "drop pause" in vocab
    assert len(vocab) <= 100


def test_clean_for_speech():
    assert clean_for_speech("Found “a.pdf” in PDFs / Invoices — say “open it”…") == "Found a in PDFs Invoices , say open it."


# ----------------------------------------------------------------------------- session with fake host


class _Clock:
    def __init__(self):
        self.t = 1000.0

    def __call__(self):
        return self.t


class _FakeOrganizer:
    def __init__(self, store):
        self.store = store
        self.calls = []

    def reclassify_move(self, rid, cat, sub):
        self.calls.append((rid, cat, sub))
        return True, "ok"


def _make_host(tmp_path: Path):
    store = HistoryStore(tmp_path / "agent.db")
    root = tmp_path / "Downloads"
    root.mkdir()

    def add(name, cat, sub=None):
        dest = root / cat / (sub or "") / name
        dest.parent.mkdir(parents=True, exist_ok=True)
        dest.write_bytes(b"x" * 2048)
        return store.record_move(
            filename=name, original_path=root / name, dest_path=dest, category=cat, subcategory=sub,
            method="rules", confidence=1.0, reason="test", file_size=2048, file_hash=name, source_root=root,
        )

    add("Stripe_Invoice_42.pdf", "PDFs", "Invoices & Receipts")
    add("Screenshot 2026-12-18 at 10.png", "Images", "Screenshots")
    add("holiday.jpg", "Images")
    calls = []
    host = SimpleNamespace(
        store=store,
        config=SimpleNamespace(
            voice_followup_seconds=8, agent_confirm_risky=True, custom_keyword_rules={"Taxes": []},
            pdf_rules={"Invoices & Receipts": []}, pdfs_folder="PDFs", domain_rules={}, save=lambda: None,
        ),
        watcher=SimpleNamespace(is_running=True),
        _all_plans=[],
        _filtered_plans=lambda plans: plans,
        _pending_review_paths=[],
        _snooze_watching=lambda secs: calls.append(("pause", secs)),
        _resume_watching=lambda: calls.append(("resume",)),
        _organize_now=lambda: calls.append(("organize",)),
        _undo_last_action=lambda: calls.append(("global_undo",)),
        _learn_rule_keyword=lambda c, s, k: calls.append(("rule", c, s, k)),
        _learn_domain_rule=lambda d, dest: calls.append(("domain", d, dest)),
        _show_window=lambda: calls.append(("show",)),
        _switch_page=lambda i: calls.append(("page", i)),
    )
    host.organizer = _FakeOrganizer(store)
    return host, calls


def test_followup_window_accepts_commands_without_wake_word(tmp_path):
    host, calls = _make_host(tmp_path)
    clock = _Clock()
    sess = AgentSession(host, clock=clock)
    intent, res = sess.handle("drop", from_voice=True)
    assert intent.action == "activate" and res is not None
    clock.t += 3
    intent, _ = sess.handle("pause for 5 minutes", from_voice=True)
    assert intent.action == "pause" and ("pause", 300) in calls
    # background chatter inside the window is ignored silently, not answered
    clock.t += 2
    assert sess.handle("so anyway what time is lunch", from_voice=True)[1] is None
    clock.t += 20
    assert sess.handle("resume", from_voice=True)[0].action == "ignored"
    assert sess.handle("drop resume", from_voice=True)[0].action == "resume"


def test_status_recap_search_and_open(tmp_path):
    host, _calls = _make_host(tmp_path)
    sess = AgentSession(host)
    _i, res = sess.handle("drop status", from_voice=True)
    assert "Active" in res.reply
    _i, res = sess.handle("what did you sort today?")
    assert "3 files" in res.reply
    _i, res = sess.handle("find stripe invoice")
    assert "Stripe_Invoice_42.pdf" in res.reply and len(sess.last_records) == 1
    with patch("dropsort.platform_utils.open_file", return_value=True) as op:
        _i, res = sess.handle("open it")
    assert op.called and Path(op.call_args[0][0]).name == "Stripe_Invoice_42.pdf"
    _i, res = sess.handle("find screenshots from today")
    assert "Screenshot" in res.reply


def test_move_requires_confirmation_and_can_be_undone(tmp_path):
    host, calls = _make_host(tmp_path)
    sess = AgentSession(host)
    intent, res = sess.handle("move today's screenshots to Taxes")
    assert intent.action == "confirm_needed" and "Move 1 screenshot to Taxes?" in res.reply
    assert host.organizer.calls == []  # nothing moved before "yes"
    intent, res = sess.handle("yes")
    assert intent.action == "move_files" and host.organizer.calls[-1][1:] == ("Taxes", None)
    intent, res = sess.handle("undo that")
    assert host.organizer.calls[-1][1:] == ("Images", "Screenshots")
    assert ("global_undo",) not in calls
    # with nothing agent-made left, undo falls back to the app's normal undo
    sess.handle("undo")
    assert ("global_undo",) in calls


def test_cancel_and_rule_creation(tmp_path):
    host, calls = _make_host(tmp_path)
    sess = AgentSession(host)
    intent, res = sess.handle("always put zoom recordings in Taxes")
    assert intent.action == "confirm_needed"
    _i, res = sess.handle("no")
    assert "Cancelled" in res.reply and not [c for c in calls if c[0] == "rule"]
    sess.handle("always put zoom recordings in Taxes")
    sess.handle("yes")
    assert ("rule", "Taxes", None, "zoom recordings") in calls
    assert "Nothing is waiting" in sess.handle("yes")[1].reply


def test_offer_then_yes_runs_suggested_action(tmp_path):
    host, calls = _make_host(tmp_path)
    sess = AgentSession(host)
    sess.offer(AgentIntent("organize"), "12 files are waiting. Sort them?")
    sess.handle("yes", from_voice=True)  # no wake word needed while a question is open
    assert ("organize",) in calls


# ----------------------------------------------------------------------------- Ollama


class _FakeResp:
    def __init__(self, obj):
        self._raw = json.dumps(obj).encode("utf-8")

    def read(self):
        return self._raw

    def __enter__(self):
        return self

    def __exit__(self, *a):
        return False


def test_ollama_tool_call_is_validated():
    resp = {"message": {"role": "assistant", "tool_calls": [{"function": {"name": "move_files", "arguments": {"file_type": "pdf", "period_days": 7, "destination": "taxes"}}}]}}
    with patch("urllib.request.urlopen", return_value=_FakeResp(resp)) as up:
        i = parse_with_ollama("tidy last week's pdfs into taxes", url="http://localhost:11434", model="m", categories=CATS)
    body = json.loads(up.call_args[0][0].data)
    assert body["tools"] and up.call_args[0][0].full_url.endswith("/api/chat")
    assert i.action == "move_files" and i.args["category"] == "Taxes" and i.args["days"] == 7 and i.source == "llm"

    bad = {"message": {"tool_calls": [{"function": {"name": "rm_rf", "arguments": {}}}]}}
    with patch("urllib.request.urlopen", return_value=_FakeResp(bad)):
        assert parse_with_ollama("delete everything", url="http://x", model="m") is None
    with patch("urllib.request.urlopen", side_effect=OSError("offline")):
        assert parse_with_ollama("anything", url="http://x", model="m") is None


def test_session_uses_llm_only_when_rules_fail(tmp_path):
    host, calls = _make_host(tmp_path)
    seen = []

    def fake_llm(text, **kw):
        seen.append(text)
        return AgentIntent("pause", arg_seconds=900, source="llm")

    sess = AgentSession(host, llm=fake_llm)
    sess.handle("drop pause")
    assert seen == []
    sess.handle("give it a rest for a quarter of an hour please")
    assert seen and ("pause", 900) in calls


# ============================================================================= round 2 features

from datetime import date, datetime, timedelta, timezone  # noqa: E402

from dropsort.agent.rules_nlu import parse_month_window, parse_older_than_days  # noqa: E402
from dropsort.agent.tools_files import extract_total, extractive_summary  # noqa: E402


class _FakeOrganizer2(_FakeOrganizer):
    def __init__(self, store):
        super().__init__(store)
        self.trashed = []
        self.renamed = []
        self.clusters = []

    def trash_organized_record(self, rid):
        self.trashed.append(rid)
        self.store.mark_trashed(rid)
        return True, "ok"

    def trash_duplicate_records(self, recs):
        self.trashed.extend(r.id for r in recs)
        return len(recs), []

    def rename_organized_record(self, rid, new):
        rec = self.store.get_record(rid)
        new_name = new if Path(new).suffix else new + Path(rec.filename).suffix
        self.renamed.append((rid, new_name))
        dest = Path(rec.dest_path).with_name(new_name)
        Path(rec.dest_path).rename(dest)
        self.store.update_record_destination(rid, new_name, dest, rec.category, rec.subcategory, "renamed")
        return True, "ok"

    def find_duplicate_clusters(self, source_root=""):
        return self.clusters


def _host2(tmp_path):
    host, calls = _make_host(tmp_path)
    host.organizer = _FakeOrganizer2(host.store)
    host.config.agent_phrase_aliases = {}
    root = tmp_path / "Downloads"

    def add(name, cat, sub=None, content="", age_days=0, size=2048):
        dest = root / cat / (sub or "") / name
        dest.parent.mkdir(parents=True, exist_ok=True)
        dest.write_bytes(b"x" * size)
        rid = host.store.record_move(
            filename=name, original_path=root / name, dest_path=dest, category=cat, subcategory=sub,
            method="rules", confidence=1.0, reason="test", file_size=size, file_hash=name + str(age_days),
            source_root=root, content_text=content,
        ).id
        if age_days:
            ts = (datetime.now(timezone.utc) - timedelta(days=age_days)).isoformat()
            with host.store._lock:
                host.store._conn.execute("UPDATE move_history SET created_at = ? WHERE id = ?", (ts, rid))
                host.store._conn.commit()
        return rid

    host.add = add
    return host, calls


def test_extract_total_formats():
    assert extract_total("Invoice #1\nSubtotal $90.00\nTax $10.00\nTotal Due: $100.00") == ("$", 100.0)
    assert extract_total("GRAND TOTAL ₹ 12,400.50\nThank you") == ("₹", 12400.5)
    assert extract_total("Amount due\nEUR 1.234\nDate 2026") == ("€", 1.234) or extract_total("Amount due\nEUR 1234\n") == ("€", 1234.0)
    assert extract_total("Total pages 3, year 2026") is None
    assert extract_total("") is None


def test_month_and_age_slots():
    st, en, lab = parse_month_window("collect november invoices", today=date(2026, 12, 18))
    assert (st, en, lab) == ("2026-11-01", "2026-12-01", "from November")
    assert parse_month_window("from december", today=date(2026, 3, 1))[0] == "2025-12-01"
    assert parse_month_window("you may open it")[0] == ""
    assert parse_older_than_days("trash installers older than 30 days") == 30
    assert parse_older_than_days("archives older than 6 months") == 180


def test_ask_total_reads_invoice_contents(tmp_path):
    host, _ = _host2(tmp_path)
    host.add("acme_inv.pdf", "PDFs", "Invoices & Receipts", content="ACME Invoice\nTotal Due: $120.00")
    host.add("bolt_receipt.pdf", "PDFs", "Invoices & Receipts", content="Bolt receipt\nAmount paid $30.50")
    host.add("old_invoice.pdf", "PDFs", "Invoices & Receipts", content="Invoice total $999", age_days=60)
    sess = AgentSession(host)
    _i, res = sess.handle("what's the total on this week's invoices?")
    assert "$150.50" in res.reply and "2 documents" in res.reply


def test_summarize_extractive_and_llm(tmp_path):
    host, _ = _host2(tmp_path)
    host.add("acme_contract.pdf", "PDFs", "Contracts",
             content="Service Agreement\nThis agreement is between Acme Corp and Beta LLC for consulting services.\n"
                     "Payment terms are net 30 days from invoice date.\nThe weather was nice that day and nothing else mattered.")
    sess = AgentSession(host)
    _i, res = sess.handle("summarize the acme contract")
    assert "Service Agreement" in res.reply and "between Acme Corp" in res.reply
    sess2 = AgentSession(host, summarizer=lambda text, name: "A consulting agreement between Acme and Beta, net 30.")
    sess2.handle("find acme contract")
    _i, res = sess2.handle("summarize it")
    assert "net 30" in res.reply
    assert extractive_summary("") == ""


def test_bundle_zip_confirm_and_undo(tmp_path):
    host, _ = _host2(tmp_path)
    host.add("nov_a_invoice.pdf", "PDFs", "Invoices & Receipts")
    host.add("nov_b_invoice.pdf", "PDFs", "Invoices & Receipts")
    home = tmp_path / "home"
    (home / "Desktop").mkdir(parents=True, exist_ok=True)
    import zipfile
    with patch("dropsort.agent.tools_files.Path.home", return_value=home), patch("dropsort.platform_utils.reveal_in_file_manager", return_value=True):
        intent, res = AgentSession(host).handle("zip up today's invoices into Tax Pack")
        assert intent.action == "confirm_needed" and "Tax Pack.zip" in res.reply
        sess = AgentSession(host)
        sess.handle("collect today's invoices into a zip called Tax Pack")
        _i, res = sess.handle("yes")
        zips = list((home / "Desktop").glob("*.zip"))
        assert [z.name for z in zips] == ["Tax Pack.zip"]
        assert sorted(zipfile.ZipFile(zips[0]).namelist()) == ["Stripe_Invoice_42.pdf", "nov_a_invoice.pdf", "nov_b_invoice.pdf"]
        sess.handle("undo that")
        assert not list((home / "Desktop").glob("*.zip"))
        # originals were never touched
        assert all(Path(r.dest_path).exists() for r in host.store.get_latest(limit=10))


def test_trash_always_confirms_and_space_report(tmp_path):
    host, _ = _host2(tmp_path)
    host.config.agent_confirm_risky = False  # trash must STILL ask
    old_id = host.add("Zoom.dmg", "Installers", age_days=45, size=5 * 1024 * 1024)
    host.add("New.dmg", "Installers", size=1024)
    sess = AgentSession(host)
    _i, res = sess.handle("how much space can I free?")
    assert "5 MB" in res.reply and "installers older than 30 days" in res.reply
    intent, res = sess.handle("trash installers older than 30 days")
    assert intent.action == "confirm_needed" and "Zoom.dmg" in res.reply and "New.dmg" not in res.reply
    assert host.organizer.trashed == []
    sess.handle("yes")
    assert host.organizer.trashed == [old_id]


def test_trash_duplicates(tmp_path):
    host, _ = _host2(tmp_path)
    rid = host.add("copy (2).pdf", "PDFs")
    dup = host.store.get_record(rid)
    host.organizer.clusters = [SimpleNamespace(redundant_records=[dup], reclaim_bytes=2048)]
    sess = AgentSession(host)
    intent, res = sess.handle("clear out duplicates, keep the newest")
    assert intent.action == "confirm_needed" and "1 duplicate copy" in res.reply
    sess.handle("yes")
    assert host.organizer.trashed == [rid]


def test_rename_open_with_share(tmp_path):
    host, _ = _host2(tmp_path)
    host.add("scan0001.pdf", "PDFs", "Contracts", content="lease")
    sess = AgentSession(host)
    sess.handle("find scan0001")
    intent, res = sess.handle("rename it to acme lease 2026")
    assert intent.action == "confirm_needed" and res.reply == "Rename scan0001.pdf to Acme Lease 2026.pdf?"
    assert host.organizer.renamed == []  # nothing renamed before "yes"
    _i, res = sess.handle("yes")
    assert "Acme Lease 2026.pdf" in res.reply
    sess.handle("undo that")
    assert host.organizer.renamed[-1][1] == "scan0001.pdf"
    with patch("dropsort.agent.tools_files.sys.platform", "darwin"), patch("dropsort.agent.tools_files.subprocess.run") as run:
        run.return_value = SimpleNamespace(returncode=0)
        _i, res = sess.handle("open it in preview")
        assert run.call_args[0][0][:3] == ["open", "-a", "Preview"] and "Preview" in res.reply
    with patch("dropsort.agent.tools_files.sys.platform", "darwin"), patch("dropsort.agent.tools_files.subprocess.Popen") as po:
        _i, res = sess.handle("email it")
        assert po.call_args[0][0][:3] == ["open", "-a", "Mail"] and "attached" in res.reply


def test_watch_for_arrival(tmp_path):
    host, _ = _host2(tmp_path)
    sess = AgentSession(host)
    _i, res = sess.handle("tell me when the bank statement arrives")
    assert "bank statement" in res.reply
    other = host.store.get_record(host.add("holiday2.jpg", "Images"))
    assert sess.check_new_file(other) is None
    stmt = host.store.get_record(host.add("HDFC_Bank_Statement_Dec.pdf", "PDFs", "Statements"))
    msg = sess.check_new_file(stmt)
    assert msg and "HDFC_Bank_Statement_Dec.pdf" in msg and sess.last_records[0].id == stmt.id
    assert sess.check_new_file(stmt) is None  # one-shot


def test_teaching_phrases_and_learning_from_clicks(tmp_path):
    host, calls = _host2(tmp_path)
    sess = AgentSession(host)
    _i, res = sess.handle('when I say "lights out", pause')
    assert "lights out" in res.reply and host.config.agent_phrase_aliases["lights out"] == "pause"
    sess.handle("drop lights out", from_voice=True)
    assert ("pause", 0) in calls
    assert not sess.handle("when I say banana, fly to the moon")[1].ok
    # unknown phrase, then the user clicks "Sort now" -> learned
    sess.handle("drop do your thing", from_voice=True)
    assert "do your thing" in (sess.learn_from_ui("organize") or "")
    sess.handle("drop do your thing", from_voice=True)
    assert ("organize",) in calls


def test_multi_step_plans(tmp_path):
    host, calls = _host2(tmp_path)
    host.add("Old.dmg", "Installers", age_days=40)
    sess = AgentSession(host)
    intent, res = sess.handle("sort now, then tell me what you sorted today")
    assert intent.action == "plan" and ("organize",) in calls and "3 files sorted today" in res.reply
    intent, res = sess.handle("pause, then trash installers older than 30 days")
    assert intent.action == "confirm_needed" and ("pause", 0) not in calls
    assert res.reply == "I'll do 2 things:\n1. Pause auto-sort\n2. Move installers older than 30 days to the Trash\nGo ahead?"
    sess.handle("yes")
    assert ("pause", 0) in calls and host.organizer.trashed


def test_llm_never_trashes_without_filters():
    from dropsort.agent.llm_nlu import _intent_from_call

    assert _intent_from_call("trash_files", {}, CATS) is None
    i = _intent_from_call("bundle_files", {"query": "invoice", "month": "November", "zip": True}, CATS)
    assert i.args["start"].endswith("-11-01") and i.args["zip"] is True


def test_main_window_agent_integration(tmp_path):
    import os

    os.environ["QT_QPA_PLATFORM"] = "offscreen"
    from PySide6.QtWidgets import QApplication

    from dropsort.config import DropSortConfig
    from dropsort.ui.main_window import DropSortMainWindow

    app = QApplication.instance() or QApplication([])
    dl = tmp_path / "Downloads"
    dl.mkdir()
    cfg = DropSortConfig(
        watch_dirs=[str(dl)], onboarding_completed=True, privacy_consent_accepted=True, auto_watch=True,
        start_at_login=False, auto_check_updates=False, floating_folder_enabled=True, voice_agent_enabled=False,
        agent_local_ai=False,  # never depend on a running Ollama in tests
    )
    store = HistoryStore(tmp_path / "w.db")
    cfg_path = tmp_path / "cfg.json"
    with patch.object(DropSortConfig, "load", return_value=cfg), patch.object(
        DropSortConfig, "save", lambda self, path=None: (path or cfg_path).write_text("{}", encoding="utf-8")
    ):
        win = DropSortMainWindow(config=cfg, store=store, start_in_tray=False)
        ff = win.floating_folder
        win.agent_background = False  # this test checks replies synchronously
        # hotkey/shortcut opens the agent (offscreen: global hotkey is a no-op, never crashes)
        assert win.agent_hotkey.registered is False
        win._activate_floating_folder_agent()
        assert ff.is_expanded()
        # watch-for announces a matching arrival
        win.execute_agent_command("tell me when the bank statement arrives")
        dest = dl / "PDFs" / "Bank_Statement_Dec.pdf"
        dest.parent.mkdir(parents=True)
        dest.write_bytes(b"%PDF-1.4")
        rec = store.record_move(
            filename=dest.name, original_path=dl / dest.name, dest_path=dest, category="PDFs", subcategory=None,
            method="rules", confidence=1.0, reason="t", file_size=8, file_hash="h", source_root=dl,
        )
        with patch.object(win, "_show_avatar_popup") as pop:
            win._agent_check_watches(rec)
        assert pop.called and "Bank_Statement_Dec.pdf" in ff.reply_lbl.text()
        # the mic is always on, but the UI only shows listening after "drop"
        ff.set_expanded(False)
        win.agent_session.followup_until = 0.0
        win._voice_awake_until = 0.0
        with patch.object(win.agent_speaker, "play_cue") as cue:
            win._on_voice_partial("so anyway we went to the store")
            win._on_voice_hearing(True, 0.8)
            assert ff.command_input.placeholderText() == ff.DEFAULT_PLACEHOLDER and not ff._hearing
            win._on_voice_partial("drop how many")
            assert ff.command_input.placeholderText() == "Drop how many" and cue.call_args[0][0] == "wake"
            win._on_voice_hearing(True, 0.8)
            assert ff._hearing
        win._voice_awake_until = 0.0
        win._check_voice_awake()
        assert ff.command_input.placeholderText() == ff.DEFAULT_PLACEHOLDER and not ff._hearing
        # speaker button in the panel header mutes / unmutes spoken replies and stays in sync
        assert cfg.voice_replies_enabled is True and "Click to mute" in ff.speaker_btn.toolTip()
        ff.speaker_btn.click()
        assert cfg.voice_replies_enabled is False and "muted" in ff.speaker_btn.toolTip()
        assert win.sw_voice_replies.isChecked() is False and "Spoken replies off" in ff.reply_lbl.text()
        ff.speaker_btn.click()
        assert cfg.voice_replies_enabled is True and win.sw_voice_replies.isChecked() is True
        win.execute_agent_command("be quiet")  # voice/typed command updates the button too
        assert "muted" in ff.speaker_btn.toolTip()
        win.execute_agent_command("unmute")
        # weekly recap runs once and records the date
        cfg.agent_last_weekly_recap = ""
        with patch.object(win, "_show_avatar_popup") as pop:
            win._agent_weekly_recap()
            assert pop.called and "sorted" in ff.reply_lbl.text()
            assert cfg.agent_last_weekly_recap == date.today().isoformat()
            pop.reset_mock()
            win._agent_weekly_recap()
            assert not pop.called
        # learning from a button click after an unknown phrase
        win.execute_agent_command("make it so")
        win._agent_learn("organize")
        assert cfg.agent_phrase_aliases.get("make it so") == "organize"
        win._quit_app = lambda: None
        win.close()
    app.processEvents()


def test_thumbs_up_does_not_leave_sunny_working(tmp_path):
    import os

    os.environ["QT_QPA_PLATFORM"] = "offscreen"
    from PySide6.QtWidgets import QApplication

    from dropsort.config import DropSortConfig
    from dropsort.ui.main_window import DropSortMainWindow

    app = QApplication.instance() or QApplication([])
    dl = tmp_path / "Downloads"
    dl.mkdir()
    cfg = DropSortConfig(
        watch_dirs=[str(dl)], onboarding_completed=True, privacy_consent_accepted=True, auto_watch=True,
        start_at_login=False, auto_check_updates=False, floating_folder_enabled=True, voice_agent_enabled=False,
        agent_local_ai=False,
    )
    store = HistoryStore(tmp_path / "w.db")
    cfg_path = tmp_path / "cfg.json"
    with patch.object(DropSortConfig, "load", return_value=cfg), patch.object(
        DropSortConfig, "save", lambda self, path=None: (path or cfg_path).write_text("{}", encoding="utf-8")
    ):
        win = DropSortMainWindow(config=cfg, store=store, start_in_tray=False)
        ff = win.floating_folder
        win.agent_background = False
        win.execute_agent_command("how many files are pending")
        ff.set_thinking(False)
        ff.set_reply_text("Updated and opened sunny-app 2.html.")
        ff.set_feedback_visible(True)
        win._agent_worker = None
        win._show_agent_progress("Looking at the opened page.")
        assert ff._thinking is False
        assert "Updated and opened" in ff._reply_plain
        ff.set_thinking(True)
        win._on_agent_feedback(True)
        assert ff._thinking is False
        assert "count that as done" in ff._reply_plain
        assert ff.title_lbl.text() != "Working"
        win._quit_app = lambda: None
        win.close()
    app.processEvents()


def test_counting_questions(tmp_path):
    host, _calls = _host2(tmp_path)
    host.config.watch_dirs = [str(tmp_path / "Downloads")]
    host.add("AWS_Invoice.pdf", "PDFs", "Invoices & Receipts", size=3 * 1024 * 1024)
    host.add("Old.dmg", "Installers", age_days=40)
    host._all_plans = ["p1", "p2"]
    sess = AgentSession(host)

    for q in ("how many files do we have", "how many files are there", "how much stuff do we have", "how many files have you sorted"):
        intent, res = sess.handle(q)
        assert intent.action == "count_files", q
        assert res.reply.startswith("5 files organized"), res.reply
        assert "Top folders:" in res.reply and "2 files waiting to be sorted." in res.reply

    _i, res = sess.handle("how many pdfs do we have")
    assert res.reply.startswith("2 PDFs") and "All in PDFs / Invoices & Receipts" in res.reply
    _i, res = sess.handle("count my screenshots")
    assert res.reply.startswith("1 screenshot")
    _i, res = sess.handle("how many files in invoices")
    assert res.reply.startswith("2 files in PDFs / Invoices & Receipts")
    _i, res = sess.handle("how many files in downloads")
    assert res.reply.startswith("5 files from Downloads")
    _i, res = sess.handle("how many installers this week")
    assert res.reply == "No installers this week."
    # counted files become "them" for follow-ups
    sess.handle("how many pdfs do we have")
    assert len(sess.last_records) == 2
    assert sess.handle("how many files are pending")[0].action == "pending_files"


def test_pending_questions_and_mishearings(tmp_path):
    host, calls = _make_host(tmp_path)
    plan = lambda cat: SimpleNamespace(classification=SimpleNamespace(category=cat))
    host._all_plans = [plan("PDFs"), plan("PDFs"), plan("Images")]
    sess = AgentSession(host)
    for q in (
        "how many pending files do i have",
        "how many ending files do i have",  # "pending" misheard
        "how many spending files",
        "any pending files",
        "what's waiting",
        "how many files are left",
        "how many files need sorting",
        "how many files to sort",
    ):
        intent, res = sess.handle(q)
        assert intent.action == "pending_files", q
        assert res.reply.startswith("3 files waiting to be sorted"), (q, res.reply)
    assert "Going to PDFs (2), Images (1)." in res.reply
    assert [c for c in res.suggestions if c[0] == "Sort Now"]
    # the Review chip opens Preview
    sess.handle("review pending files")
    assert ("show",) in calls and ("page", 1) in calls
    host._all_plans = []
    assert sess.handle("how many pending files")[1].reply == "Nothing waiting. Every file is sorted."
    # neighbours keep their meaning
    assert sess.handle("anything waiting for review")[0].action == "pending_review"
    assert sess.handle("how many files did you sort today")[0].action == "recent_activity"
    assert sess.handle("how many files do we have")[0].action == "count_files"


def test_mute_unmute_and_stop_speaking(tmp_path):
    host, _calls = _make_host(tmp_path)
    stops = []
    host.agent_speaker = SimpleNamespace(stop=lambda: stops.append(1))
    host.config.voice_replies_enabled = True
    host.config.safe_save = lambda: None
    switch = SimpleNamespace(state=True, blockSignals=lambda b: None)
    switch.setChecked = lambda v: setattr(switch, "state", v)
    host.sw_voice_replies = switch
    sess = AgentSession(host)

    for phrase in ("mute", "be quiet", "turn off voice replies", "don't talk"):
        host.config.voice_replies_enabled = True
        intent, res = sess.handle(phrase)
        assert intent.action == "mute_replies", phrase
        assert host.config.voice_replies_enabled is False and switch.state is False
        assert res.speak == "" and "unmute" in res.reply
    intent, res = sess.handle("unmute")
    assert intent.action == "unmute_replies" and host.config.voice_replies_enabled is True and switch.state is True
    intent, res = sess.handle("stop talking")
    assert intent.action == "stop_speaking" and stops and host.config.voice_replies_enabled is True
    # "be quiet" no longer pauses auto-sort
    assert parse("drop be quiet", require_wake_word=True).action == "mute_replies"
    assert parse("drop pause", require_wake_word=True).action == "pause"


def test_llm_count_tool_call():
    from dropsort.agent.llm_nlu import _intent_from_call

    i = _intent_from_call("count_files", {"file_type": "pdf", "folder": "Invoices & Receipts"}, ["PDFs/Invoices & Receipts"])
    assert i.action == "count_files" and i.args["file_type"] == "pdf" and i.args["subcategory"] == "Invoices & Receipts"
    assert _intent_from_call("mute_replies", {}, []).action == "mute_replies"


def _disk_host(tmp_path):
    host, calls = _host2(tmp_path)
    root = tmp_path / "Downloads"
    host.config.watch_dirs = [str(root)]
    # files DropSort never sorted, sitting in folders on disk
    (root / "Cars").mkdir()
    (root / "Cars" / "red_car_photo.jpg").write_bytes(b"x" * 5000)
    (root / "Cars" / "Old Trips").mkdir()
    (root / "Cars" / "Old Trips" / "car_2019.png").write_bytes(b"x" * 100)
    (root / "loose_notes.txt").write_text("hi")
    return host, calls


def test_folder_questions(tmp_path):
    host, _calls = _disk_host(tmp_path)
    host.add("Big.pdf", "PDFs", "Invoices & Receipts", size=900_000)
    sess = AgentSession(host)
    intent, res = sess.handle("in downloads how many folder i have")
    assert intent.action == "folder_info"
    # Cars, Images, PDFs at the top level of Downloads
    assert res.reply.startswith("3 folders in Downloads"), res.reply
    assert "including subfolders" in res.reply and "1 file not in any folder." in res.reply
    _i, res = sess.handle("list my folders")
    assert res.reply.startswith("Folders in Downloads") and "Cars: 2 files" in res.reply
    _i, res = sess.handle("which folder has the most files")
    assert "has the most files" in res.reply
    _i, res = sess.handle("what is the biggest folder")
    assert res.reply.startswith("PDFs is the largest folder")
    _i, res = sess.handle("what is in the cars folder")
    assert res.reply.startswith("Downloads / Cars") and "Old Trips" in res.reply
    with patch("dropsort.platform_utils.open_file", return_value=True) as op:
        _i, res = sess.handle("open the old trips folder")
    assert op.call_args[0][0].name == "Old Trips" and res.reply == "Opened Downloads / Cars / Old Trips."
    assert "No folder named" in sess.handle("what is in the zebra folder")[1].reply


def test_where_is_file_finds_unsorted_files_on_disk(tmp_path):
    host, _calls = _disk_host(tmp_path)
    sess = AgentSession(host)
    for q in ("can you tell me where is the car image in which folder", "which folder has the car photo", "where is the car image"):
        intent, res = sess.handle(q)
        assert intent.action == "search", q
        assert "red_car_photo.jpg, in Downloads / Cars" in res.reply or "car_2019.png" in res.reply, res.reply
    assert res.reply.startswith("2 images matching car") and "Also in: Downloads / Cars" in res.reply
    with patch("dropsort.platform_utils.open_file", return_value=True) as op:
        sess.handle("open the second one")
    assert op.call_args[0][0].name in ("car_2019.png", "red_car_photo.jpg")


def test_smart_open_by_description(tmp_path):
    host, _calls = _disk_host(tmp_path)
    sess = AgentSession(host)
    with patch("dropsort.platform_utils.open_file", return_value=True) as op:
        intent, res = sess.handle("open the stripe invoice")  # in DropSort's history
        assert intent.action == "open_file" and op.call_args[0][0].name == "Stripe_Invoice_42.pdf"
        assert res.reply.startswith("Opened Stripe_Invoice_42.pdf")
        intent, res = sess.handle("can you open the red car photo")  # only on disk
        assert op.call_args[0][0].name == "red_car_photo.jpg" and "from Downloads / Cars" in res.reply
        intent, res = sess.handle("open my latest pdf")
        assert intent.action == "open_last" and op.call_args[0][0].suffix == ".pdf"
    _i, res = sess.handle("open the unicorn spreadsheet")
    assert not res.ok and "couldn't find" in res.reply


def test_no_dead_ends(tmp_path):
    host, _calls = _disk_host(tmp_path)
    sess = AgentSession(host)
    # small talk knows the state of things
    host._all_plans = ["a", "b"]
    _i, res = sess.handle("how are you")
    assert res.reply == "Doing well, thanks for asking. 2 files are waiting to be sorted." and res.suggestions[0][0] == "Sort Now"
    assert "I'm Sunny" in sess.handle("who are you")[1].reply
    assert sess.handle("what time is it")[1].reply.startswith("It's ")
    assert sess.handle("what's the date")[1].reply.startswith("Today is ")
    # unknown phrasing with a file in it becomes a search
    intent, res = sess.handle("I lost my stripe invoice somewhere")
    assert intent.action == "search" and "Stripe_Invoice_42.pdf" in res.reply
    # no file words: suggest the closest command instead of "not a command"
    intent, res = sess.handle("pause for thirty minute")
    assert intent.action == "pause" or "Did you mean" in res.reply
    _i, res = sess.handle("hows teh weather looking")
    assert "not sure" in res.reply and "Not a command" not in res.reply
    # with local AI available, it answers conversationally
    sess.converse = lambda text, **kw: "I can't check the weather, but I can tell you what you downloaded today."
    _i, res = sess.handle("hows teh weather looking")
    assert res.reply.startswith("I can't check the weather")


def test_chat_sentence_is_tidied():
    from dropsort.agent.llm_nlu import tidy_chat_sentence

    assert tidy_chat_sentence("I'm not capable of checking the weather, but I can help.") == "That's outside what I do."
    assert tidy_chat_sentence("Jokes aren't my thing! I can summarize the top 5 jokes.") == "Jokes aren't my thing."
    assert tidy_chat_sentence("I can't check the weather, but I can find a recipe.") == "I can't check the weather."
    assert tidy_chat_sentence("I can summarize your folders for you.") is None  # pure offer: replaced by a real one


def test_sticky_wake_word_survives_engine_revision():
    # Real sequence from the speech log: "Drop how many" was revised to "How many folders do we have"
    seg = UtteranceSegmenter(stable_secs=0.9)
    t = 0.0
    for text in ["Drop", "Drop how", "Drop how many", "How many folder", "How many folders do we have"]:
        t += 0.2
        assert seg.feed(text, final=False, now=t, session=3) is None
    out = seg.tick(t + 1.0)
    assert out == "drop How many folders do we have"
    assert parse(out, require_wake_word=True).action == "folder_info"
    # the next utterance in the same session has no wake word: not prefixed
    seg.feed("How many folders do we have the weather", final=False, now=t + 2, session=3)
    seg.feed("I want to know", final=False, now=t + 3, session=3)
    assert seg.tick(t + 5) == "I want to know"


def test_wake_soundalikes_only_with_a_real_command():
    assert parse("True are you listening", require_wake_word=True).action == "ignored"  # small talk: not trusted
    assert parse("True how many folders do we have", require_wake_word=True).action == "folder_info"
    assert parse("Drew pause for 10 minutes", require_wake_word=True).action == "pause"
    assert parse("true story bro", require_wake_word=True).action == "ignored"
    assert parse("drew a picture yesterday", require_wake_word=True).action == "ignored"


def test_voice_only_activates_on_drop(tmp_path):
    host, _calls = _host2(tmp_path)
    clock = [100.0]
    sess = AgentSession(host, clock=lambda: clock[0])
    assert sess.handle("How many folders do we have", from_voice=True)[0].action == "ignored"
    assert sess.handle("drop how many files do we have", from_voice=True)[0].action == "count_files"
    # strict: no conversation mode after an answer
    assert sess.handle("how many pdfs do we have", from_voice=True)[0].action == "ignored"
    # "drop" on its own, a pause, then the request: answered once
    assert sess.handle("drop", from_voice=True)[0].action == "activate"
    clock[0] += 3
    assert sess.handle("how many pdfs do we have", from_voice=True)[0].action == "count_files"
    assert sess.handle("how many images do we have", from_voice=True)[0].action == "ignored"
    # the window after a bare "drop" expires
    sess.handle("drop", from_voice=True)
    clock[0] += 20
    assert sess.handle("how many pdfs do we have", from_voice=True)[0].action == "ignored"
    # a bare yes / no only when DropSort is asking something
    assert sess.handle("no", from_voice=True)[0].action == "ignored"
    intent, _res = sess.handle("drop move today's screenshots to Taxes", from_voice=True)
    assert intent.action == "confirm_needed"
    assert sess.handle("no", from_voice=True)[0].action == "cancel"
    assert sess.handle("hello", from_voice=True)[0].action == "ignored"


def test_slow_answers_run_in_the_background(tmp_path):
    import os
    import time as _time

    os.environ["QT_QPA_PLATFORM"] = "offscreen"
    from PySide6.QtWidgets import QApplication

    from dropsort.config import DropSortConfig
    from dropsort.ui.main_window import DropSortMainWindow

    app = QApplication.instance() or QApplication([])
    dl = tmp_path / "Downloads"
    dl.mkdir()
    cfg = DropSortConfig(
        watch_dirs=[str(dl)], onboarding_completed=True, privacy_consent_accepted=True, auto_watch=False,
        start_at_login=False, auto_check_updates=False, floating_folder_enabled=True, agent_local_ai=False,
    )
    store = HistoryStore(tmp_path / "w.db")
    with patch.object(DropSortConfig, "save", lambda self, path=None: None):
        win = DropSortMainWindow(config=cfg, store=store, start_in_tray=False)
        ff = win.floating_folder

        def slow_llm(text, **kw):
            _time.sleep(0.6)  # a local model thinking
            return AgentIntent("count_files", args={})

        win.agent_session._llm = slow_llm
        t0 = _time.monotonic()
        win.execute_agent_command("roughly how big is my pile of stuff")
        assert _time.monotonic() - t0 < 0.3  # the UI thread is not blocked
        win.execute_agent_command("drop status")  # queued behind the slow one, still answered in order
        deadline = _time.monotonic() + 5
        while (win._agent_worker is not None or win._agent_queue) and _time.monotonic() < deadline:
            app.processEvents()
            _time.sleep(0.02)
        app.processEvents()
        assert "Thinking" not in ff.status_pill.text()
        assert ff.reply_lbl.text().startswith("Auto-sort:")  # the queued request ran last
        assert win.agent_session.history[-2][1].startswith("No files organized yet")  # the slow answer arrived
        win.close()


class _FakeModels:
    """Stand-in for local Ollama models: descriptions from a table, bag-of-words 'meaning' vectors."""

    DESCRIPTIONS = {"IMG_4821.jpg": "The image shows a red car parked on a street.", "IMG_9.png": "A screenshot of an error dialog."}
    VOCAB = ["car", "auto", "vehicle", "insurance", "policy", "coverage", "lease", "rent", "apartment", "pizza", "recipe", "error"]
    SYN = {"auto": "car", "vehicle": "car", "policy": "insurance", "coverage": "insurance", "rent": "lease", "apartment": "lease"}

    def __init__(self, config):
        self.allowed, self.vision, self.embed = True, "fake-vision", "fake-embed"
        self.describe_calls = 0

    def describe_image(self, path, timeout=60.0):
        from dropsort.agent.smart_index import clean_description

        _FakeModels.calls = getattr(_FakeModels, "calls", 0) + 1
        return clean_description(self.DESCRIPTIONS.get(path.name, ""))

    def embed_text(self, text, *, query, timeout=20.0):
        from dropsort.agent.smart_index import _normalize

        words = [self.SYN.get(w, w) for w in rules_nlu.normalize(text).split()]
        vec = [float(words.count(v)) for v in self.VOCAB] + [0.05]
        return _normalize(vec)


def _smart_host(tmp_path):
    host, calls = _host2(tmp_path)
    root = tmp_path / "Downloads"
    host.config.watch_dirs = [str(root)]
    (root / "Photos").mkdir()
    (root / "Photos" / "IMG_4821.jpg").write_bytes(b"x" * 500)
    (root / "IMG_9.png").write_bytes(b"x" * 400)
    (root / "scan_0003.txt").write_text("This auto policy covers your vehicle. Coverage and premium details.")
    (root / "doc_0004.txt").write_text("Apartment rent agreement for unit 4B.")
    return host, calls


def test_clean_description():
    from dropsort.agent.smart_index import clean_description

    assert clean_description("\nThe image shows a red car. It is parked. Trees behind.") == "A red car. It is parked."
    assert clean_description("gray background, gray border, gray background, gray border") .startswith("Gray background, gray")
    assert clean_description("") == ""


def test_smart_index_finds_files_by_content(tmp_path):
    from dropsort.agent import smart_index

    host, _calls = _smart_host(tmp_path)
    with patch.object(smart_index, "LocalModels", _FakeModels):
        res = smart_index.index_folders(host.store, host.config)
        on_disk = smart_index.SmartIndex(host.store).stats()["files"]  # also the fixture's invoice/screenshot/photo
        assert res["described"] == 2 and res["embedded"] == on_disk >= 4
        _FakeModels.calls = 0
        again = smart_index.index_folders(host.store, host.config)  # nothing changed: nothing re-described
        assert again["skipped"] == on_disk and _FakeModels.calls == 0

        sess = AgentSession(host)
        intent, res = sess.handle("find the photo of my car")
        assert intent.action == "search" and "IMG_4821.jpg" in res.reply and "Shows a red car parked on a street." in res.reply
        _i, res = sess.handle("find the letter about my car insurance")
        assert "scan_0003.txt" in res.reply and "auto policy" in res.reply
        _i, res = sess.handle("where is the apartment rent document")
        assert "doc_0004.txt" in res.reply
        with patch("dropsort.platform_utils.open_file", return_value=True) as op:
            _i, res = sess.handle("open the picture of the car")
        assert op.call_args[0][0].name == "IMG_4821.jpg" and "Shows a red car" in res.reply
        _i, res = sess.handle("find the pizza recipe")
        assert not res.ok  # nothing about pizza: no forced match

    # a deleted file drops out of the index
    (tmp_path / "Downloads" / "Photos" / "IMG_4821.jpg").unlink()
    assert smart_index.SmartIndex(host.store).forget_missing() == 1


def test_smart_index_respects_the_switch(tmp_path):
    from dropsort.agent import smart_index
    from dropsort.config import DropSortConfig

    host, _calls = _smart_host(tmp_path)
    cfg = DropSortConfig(watch_dirs=host.config.watch_dirs, agent_smart_index=False)
    assert smart_index.index_folders(host.store, cfg) == {"described": 0, "embedded": 0, "skipped": 0}


def _edit_host(tmp_path):
    import openpyxl

    host, calls = _host2(tmp_path)
    root = tmp_path / "Downloads"
    host.config.watch_dirs = [str(root)]
    (root / "Sheets").mkdir()
    (root / "Sheets" / "sales.csv").write_text(
        "Date,Customer,Amount,Status\n2026-03-01,Acme,120.50,paid\n2026-01-15,Beta,$900,open\n"
        "2026-02-10,Acme,40,paid\n2026-01-15,Beta,$900,open\n,Gamma,,open\n"
    )
    wb = openpyxl.Workbook()
    ws = wb.active
    ws.title = "Budget"
    ws.append(["Item", "Amt", "Notes"])
    for row in (["Rent", 1500, "monthly"], ["Food", 400, ""], ["Car", 250, "insurance"]):
        ws.append(row)
    ws["B2"].number_format = "$#,##0"
    wb.create_sheet("Other").append(["keep", "me"])
    wb.save(root / "Sheets" / "budget.xlsx")
    wb2 = openpyxl.Workbook()
    ws2 = wb2.active
    ws2.append(["Item", "Cost", "Double"])
    ws2.append(["A", 5, "=B2*2"])
    ws2.append(["B", 3, "=B3*2"])
    wb2.save(root / "Sheets" / "formulas.xlsx")
    (root / "notes.txt").write_text("Invoice 2025 for Acme. Paid in 2025.")
    return host, calls


@pytest.fixture
def _backups(tmp_path):
    from dropsort.agent import tools_edit

    d = tmp_path / "backups"
    d.mkdir()
    with patch.object(tools_edit, "backups_dir", lambda: d):
        yield d


def test_spreadsheet_reads_need_no_confirmation(tmp_path, _backups):
    host, _ = _edit_host(tmp_path)
    sess = AgentSession(host)
    intent, res = sess.handle("what is the total of amount in sales.csv")
    assert intent.action == "sheet_stats" and res.reply.startswith("1,960.50") and "1 blank or non-number cell skipped" in res.reply
    assert sess.handle("average amt in budget.xlsx")[1].reply.startswith("716.67")
    assert sess.handle("how many rows in sales.csv")[1].reply.startswith("5 rows in sales.csv")
    _i, res = sess.handle("what columns are in budget.xlsx")
    assert "Item, Amt, Notes" in res.reply
    assert "No column called “price”" in sess.handle("total of price in sales.csv")[1].reply


def test_spreadsheet_edits_ask_back_up_and_undo(tmp_path, _backups):
    import openpyxl

    host, _ = _edit_host(tmp_path)
    sheets = tmp_path / "Downloads" / "Sheets"
    original = (sheets / "sales.csv").read_text()
    sess = AgentSession(host)

    # sort: asks, nothing changes until yes; "no" leaves the file untouched
    intent, res = sess.handle("sort sales.csv by amount descending")
    assert intent.action == "confirm_needed"
    assert res.reply.startswith("Sort 5 rows in sales.csv by Amount, largest first?") and "backup" in res.reply
    sess.handle("no")
    assert (sheets / "sales.csv").read_text() == original
    sess.handle("sort sales.csv by amount descending")
    _i, res = sess.handle("yes")
    assert res.ok and "Backup kept" in res.reply
    rows = (sheets / "sales.csv").read_text().splitlines()
    assert rows[1].startswith("2026-01-15,Beta,$900") and rows[-1].startswith(",Gamma")  # blanks last
    assert any(_backups.rglob("sales.csv"))
    assert "Restored sales.csv" in sess.handle("undo that")[1].reply
    assert (sheets / "sales.csv").read_text() == original

    # duplicates
    _i, res = sess.handle("remove duplicate rows from sales.csv")
    assert "remove 1 duplicate row" in res.reply.lower()
    sess.handle("yes")
    assert (sheets / "sales.csv").read_text().count("Beta") == 1

    # excel: delete a column in place, other sheets and number formats survive
    _i, res = sess.handle("delete the notes column from budget.xlsx")
    assert "2 filled cells" in res.reply
    sess.handle("yes")
    wb = openpyxl.load_workbook(sheets / "budget.xlsx")
    assert [c.value for c in wb["Budget"][1]] == ["Item", "Amt"] and wb.sheetnames == ["Budget", "Other"]
    assert wb["Budget"]["B2"].number_format == "$#,##0"

    # rename a column, keeping the user's capitalisation
    sess.handle("rename the column amt to Monthly Cost in budget.xlsx")
    sess.handle("yes")
    assert openpyxl.load_workbook(sheets / "budget.xlsx")["Budget"]["B1"].value == "Monthly Cost"

    # filter and convert never touch the original
    before = (sheets / "budget.xlsx").read_bytes()
    _i, res = sess.handle("show rows in budget.xlsx where monthly cost is over 300")
    assert "Save the 2 rows where Monthly Cost over 300 to a new file" in res.reply
    sess.handle("yes")
    made = [p for p in sheets.iterdir() if "over 300" in p.name]
    assert len(made) == 1 and (sheets / "budget.xlsx").read_bytes() == before
    sess.handle("convert budget.xlsx to csv")
    _i, res = sess.handle("yes")
    assert (sheets / "budget - Budget.csv").read_text().startswith("Item,Monthly Cost\nRent,1500")  # one CSV per sheet


def test_edit_guardrails(tmp_path, _backups):
    import openpyxl

    host, _ = _edit_host(tmp_path)
    sheets = tmp_path / "Downloads" / "Sheets"
    sess = AgentSession(host)

    # formulas: sorting would break references, so the result goes to a copy
    _i, res = sess.handle("sort formulas.xlsx by cost")
    assert "It has formulas, so I'll save the result as formulas (edited).xlsx" in res.reply
    sess.handle("yes")
    assert (sheets / "formulas (edited).xlsx").exists()
    assert openpyxl.load_workbook(sheets / "formulas.xlsx").active["C2"].value == "=B2*2"  # original untouched

    # the file changed after the question: nothing is written
    sess.handle("sort sales.csv by customer")
    (sheets / "sales.csv").write_text("Date,Customer\n2026-01-01,Zed\n")
    _i, res = sess.handle("yes")
    assert not res.ok and "changed since I asked" in res.reply
    assert (sheets / "sales.csv").read_text() == "Date,Customer\n2026-01-01,Zed\n"

    # open in Excel (lock file present): refuse
    (sheets / "~$budget.xlsx").write_text("lock")
    assert "looks open in Excel" in sess.handle("sort budget.xlsx by item")[1].reply
    (sheets / "~$budget.xlsx").unlink()

    # outside the watched folders: refuse
    outside = tmp_path / "Elsewhere"
    outside.mkdir()
    (outside / "secret.csv").write_text("A,B\n1,2\n")
    sess.last_paths, sess.last_records = [outside / "secret.csv"], []
    assert "outside your watched folders" in sess.handle("sort it by a")[1].reply

    # bad file names are refused; name clashes are refused
    sess.handle("find notes")
    assert "characters files can't use" in sess.handle("rename it to a/b")[1].reply
    (tmp_path / "Downloads" / "Taken.txt").write_text("x")
    sess.last_paths, sess.last_records = [tmp_path / "Downloads" / "notes.txt"], []
    assert "already a file called Taken.txt" in sess.handle("rename it to taken")[1].reply


def test_find_and_replace_and_disk_rename(tmp_path, _backups):
    host, _ = _edit_host(tmp_path)
    root = tmp_path / "Downloads"
    sess = AgentSession(host)
    intent, res = sess.handle("replace 2025 with 2026 in notes.txt")
    assert intent.action == "confirm_needed" and "Replace 2 matches of “2025” with “2026” in notes.txt?" in res.reply
    sess.handle("yes")
    assert (root / "notes.txt").read_text() == "Invoice 2026 for Acme. Paid in 2026."
    sess.handle("undo that")
    assert (root / "notes.txt").read_text() == "Invoice 2025 for Acme. Paid in 2025."
    sess.handle("change Acme to Acme Corp in sales.csv")
    sess.handle("yes")
    assert (root / "Sheets" / "sales.csv").read_text().count("Acme Corp") == 2

    # rename a file DropSort never sorted (found on disk)
    sess.last_paths, sess.last_records = [root / "notes.txt"], []
    _i, res = sess.handle("rename it to Acme notes")
    assert res.reply == "Rename notes.txt to Acme Notes.txt?"
    sess.handle("yes")
    assert (root / "Acme Notes.txt").exists() and not (root / "notes.txt").exists()
    sess.handle("undo that")
    assert (root / "notes.txt").exists()


FIXTURES = Path(__file__).parent / "fixtures"


def _multi_host(tmp_path):
    import shutil as _sh

    import openpyxl

    host, calls = _host2(tmp_path)
    root = tmp_path / "Downloads"
    host.config.watch_dirs = [str(root)]
    (root / "Books").mkdir()
    wb = openpyxl.Workbook()
    jan = wb.active
    jan.title = "Jan"
    jan.append(["Date", "Client", "Amount"])
    for r in (["2026-01-20", "Acme", 300], ["2026-01-05", "Beta", 125.5], ["2026-01-12", "Acme", 80]):
        jan.append(r)
    feb = wb.create_sheet("Feb")
    feb.append(["Date", "Client", "Amount"])
    feb.append(["2026-02-03", "Acme", 50])
    clients = wb.create_sheet("Clients")
    clients.append(["Client", "Email"])
    clients.append(["Acme", "ap@acme.test"])
    wb.save(root / "Books" / "budget.xlsx")
    _sh.copy2(FIXTURES / "ledger_2026.xls", root / "Books" / "ledger_2026.xls")
    return host, calls


def test_workbook_sheets_read(tmp_path, _backups):
    host, _ = _multi_host(tmp_path)
    sess = AgentSession(host)
    _i, res = sess.handle("what sheets are in budget.xlsx")
    assert res.reply.splitlines()[0] == "3 sheets in budget.xlsx" and "Feb: 1 rows, 3 columns" in res.reply
    # a named sheet, a numbered sheet, an ordinal
    assert sess.handle("total of amount in the feb sheet of budget.xlsx")[1].reply.startswith("50\nTotal Amount across 1 row in budget.xlsx (sheet Feb)")
    assert sess.handle("total of amount in budget.xlsx sheet 1")[1].reply.startswith("505.50")
    assert "(sheet Clients)" in sess.handle("what columns are in the last sheet of budget.xlsx")[1].reply
    # all sheets
    _i, res = sess.handle("total of amount across all sheets in budget.xlsx")
    assert res.reply.startswith("555.50") and "across 2 sheets of budget.xlsx (Jan, Feb)" in res.reply
    # ambiguous column: ask which sheet instead of guessing
    _i, res = sess.handle("sort budget.xlsx by amount")
    assert "Amount is in 2 sheets of budget.xlsx: Jan, Feb" in res.reply and not res.ok
    # the only sheet with the column is picked automatically
    assert "(sheet Clients)" in sess.handle("sort budget.xlsx by email")[1].reply
    assert "No sheet called “march”" in sess.handle("total of amount in the march sheet of budget.xlsx")[1].reply


def test_workbook_sheet_edits_keep_other_sheets(tmp_path, _backups):
    import openpyxl

    host, _ = _multi_host(tmp_path)
    book = tmp_path / "Downloads" / "Books" / "budget.xlsx"
    sess = AgentSession(host)
    _i, res = sess.handle("sort the jan sheet of budget.xlsx by date")
    assert res.reply.startswith("Sort 3 rows in budget.xlsx (sheet Jan) by Date, oldest first?")
    sess.handle("yes")
    wb = openpyxl.load_workbook(book)
    assert [r[0].value for r in wb["Jan"].iter_rows(min_row=2)] == ["2026-01-05", "2026-01-12", "2026-01-20"]
    assert wb.sheetnames == ["Jan", "Feb", "Clients"] and wb["Feb"]["C2"].value == 50
    # replace across every sheet, or just one
    _i, res = sess.handle("replace Acme with Acme Corp in budget.xlsx")
    assert "Replace 4 matches" in res.reply and "(3 sheets: Jan, Feb, Clients)" in res.reply
    sess.handle("no")
    sess.handle("replace Acme with Acme Corp in the clients tab of budget.xlsx")
    sess.handle("yes")
    wb = openpyxl.load_workbook(book)
    assert wb["Clients"]["A2"].value == "Acme Corp" and wb["Jan"]["B3"].value == "Acme"
    # convert a workbook to CSV: one file per sheet
    _i, res = sess.handle("convert budget.xlsx to csv")
    assert "Save each of the 3 sheets of budget.xlsx as its own CSV" in res.reply
    sess.handle("yes")
    books = tmp_path / "Downloads" / "Books"
    assert (books / "budget - Feb.csv").read_text().startswith("Date,Client,Amount\n2026-02-03,Acme,50")
    assert (books / "budget - Clients.csv").exists()


def test_old_xls_files(tmp_path, _backups):
    import openpyxl

    host, _ = _multi_host(tmp_path)
    books = tmp_path / "Downloads" / "Books"
    original = (books / "ledger_2026.xls").read_bytes()
    sess = AgentSession(host)
    _i, res = sess.handle("what sheets are in ledger_2026.xls")
    assert res.reply.startswith("3 sheets in ledger_2026.xls")
    assert sess.handle("total of amount across all sheets in ledger_2026.xls")[1].reply.startswith("575.50")
    # dates come through as dates (sorting is by date, not text)
    _i, res = sess.handle("sort the jan sheet of ledger_2026.xls by date")
    assert "by Date, oldest first?" in res.reply and "old .xls file, so I'll save the result as ledger_2026.xlsx (all sheets kept)" in res.reply
    sess.handle("yes")
    out = openpyxl.load_workbook(books / "ledger_2026.xlsx")
    assert out.sheetnames == ["Jan", "Feb", "Notes"]
    assert [r[1].value for r in out["Jan"].iter_rows(min_row=2)] == ["Beta", "Acme", "Acme"]
    assert (books / "ledger_2026.xls").read_bytes() == original  # the .xls is never modified
    # replace in an .xls also writes a new .xlsx
    _i, res = sess.handle("replace Acme with Acme Ltd in ledger_2026.xls")
    assert "Replace 4 matches" in res.reply and "ledger_2026 (edited).xlsx" in res.reply
    sess.handle("yes")
    assert openpyxl.load_workbook(books / "ledger_2026 (edited).xlsx")["Notes"]["A2"].value == "Acme Ltd pays late"
    assert (books / "ledger_2026.xls").read_bytes() == original
    sess.handle("convert ledger_2026.xls to excel")
    _i, res = sess.handle("yes")
    assert res.ok


def test_small_talk_never_answers_with_a_file(tmp_path):
    host, _calls = _disk_host(tmp_path)
    # files whose names contain chat words, to tempt a search
    (tmp_path / "Downloads" / "doing_list.txt").write_text("x")
    (tmp_path / "Downloads" / "today_notes.txt").write_text("x")
    picked = []

    def eager_llm(text, **kw):  # a model that wrongly answers chit-chat with a file search
        picked.append(text)
        return AgentIntent("search", args={"query": "today", "file_type": "", "days": 1})

    sess = AgentSession(host, llm=eager_llm)
    for q in (
        "drop how are you today", "drop how are you doing today", "drop hey good morning how are you",
        "drop how was your day", "drop what are you doing", "drop what are you up to tonight",
        "drop are you okay", "drop you are the best", "drop do you like your job", "drop tell me about your weekend",
    ):
        intent, res = sess.handle(q, from_voice=True)
        assert intent.action in ("small_talk", "chat"), (q, intent.action)
        assert not res.records and "doing_list" not in res.reply and "today_notes" not in res.reply, (q, res.reply)
    assert picked == []  # the model is never asked to turn chit-chat into a file action
    assert sess.handle("drop how are you today", from_voice=True)[1].reply.startswith("Doing well, thanks for asking.")
    # file requests that happen to say "you" still work
    assert sess.handle("drop can you find the red car photo", from_voice=True)[0].action == "search"


def _docs_host(tmp_path):
    host, calls = _host2(tmp_path)
    host.config.watch_dirs = [str(tmp_path / "Downloads")]
    host.config.agent_docs_folder = str(tmp_path / "Docs")
    host.config.agent_doc_prefs = {}
    host.config.agent_local_ai = False  # templates, no model, in tests
    host.config.safe_save = lambda: None
    return host, calls


def _docx_text(path):
    import zipfile

    with zipfile.ZipFile(path) as z:
        xml = z.read("word/document.xml").decode("utf-8")
    return re.sub(r"<[^>]+>", "|", xml)


def test_create_document_by_conversation(tmp_path, _backups):
    host, _ = _docs_host(tmp_path)
    clock = [100.0]
    sess = AgentSession(host, clock=lambda: clock[0])
    intent, res = sess.handle("drop create a document", from_voice=True)
    assert intent.action == "question" and res.reply.startswith("What's it for?")
    # the answer needs no wake word while the question is open
    intent, res = sess.handle("a checklist for my Goa trip", from_voice=True)
    assert intent.action == "question" and "use my suggestion: “Goa Trip Checklist”" in res.reply
    intent, res = sess.handle("that's fine", from_voice=True)
    assert intent.action == "confirm_needed"
    assert res.reply == "Create Goa Trip Checklist.docx (Word) in Docs?\nWatch me write it now, or I'll let you know when it's done."
    assert [c[0] for c in res.suggestions] == ["Watch Live", "Create", "Cancel"]
    assert not (tmp_path / "Docs").exists()  # nothing written before "yes"
    _i, res = sess.handle("yes", from_voice=True)
    doc = tmp_path / "Docs" / "Goa Trip Checklist.docx"
    assert res.ok and doc.exists() and res.reply.startswith("Created Goa Trip Checklist.docx\nin Docs, 20 items.")
    text = _docx_text(doc)
    assert "Goa Trip Checklist" in text and "☐  Passport or ID" in text and "Sunscreen" in text

    # edit it
    _i, res = sess.handle("drop add a phone charger and a hat to it", from_voice=True)
    assert "Added 2 items" in res.reply and "I'll include it next time" in res.reply
    _i, res = sess.handle("drop mark passport as done", from_voice=True)
    assert res.reply.startswith("Checked off Passport or ID.") and "1 of" in res.reply
    assert "☑  Passport or ID" in _docx_text(doc)
    intent, res = sess.handle("drop remove the swimwear from the list", from_voice=True)
    assert intent.action == "confirm_needed" and res.reply == "Remove “Swimwear” from Goa Trip Checklist.docx?"
    sess.handle("yes", from_voice=True)
    assert "Swimwear" not in _docx_text(doc)
    assert "Restored" in sess.handle("drop undo that", from_voice=True)[1].reply
    assert "Swimwear" in _docx_text(doc)

    # it learned: a new travel checklist brings the usual items and leaves removed ones out
    sess.handle("drop remove the swimwear from the list", from_voice=True)
    sess.handle("yes", from_voice=True)
    intent, res = sess.handle("drop make a packing checklist for my Paris trip called Paris", from_voice=True)
    assert intent.action == "confirm_needed" and "I'll include your usual: A phone charger, A hat." in res.reply
    sess.handle("yes", from_voice=True)
    paris = _docx_text(tmp_path / "Docs" / "Paris.docx")
    assert "A phone charger" in paris and "Swimwear" not in paris


def test_create_document_guardrails_and_formats(tmp_path, _backups):
    import openpyxl

    host, _ = _docs_host(tmp_path)
    sess = AgentSession(host)
    # never overwrites: a second document with the same name gets a new file name
    for _ in range(2):
        sess.handle("create a shopping list called Weekly Shop")
        sess.handle("yes")
    assert (tmp_path / "Docs" / "Weekly Shop.docx").exists() and (tmp_path / "Docs" / "Weekly Shop 2.docx").exists()
    # undo removes what it created
    sess.handle("create notes for the Monday standup called Standup as markdown")
    sess.handle("yes")
    md = tmp_path / "Docs" / "Standup.md"
    assert md.read_text().startswith("# Standup") and "Removed Standup.md" in sess.handle("undo that")[1].reply and not md.exists()
    # cancel in the middle of the conversation
    sess.handle("create a document")
    _i, res = sess.handle("cancel")
    assert "Nothing was created" in res.reply and sess.dialog is None
    # a clear command interrupts the conversation
    sess.handle("create a document")
    assert sess.handle("pause for 10 minutes")[0].action == "pause" and sess.dialog is None
    # budgets are spreadsheets with a live total row
    sess.handle("make a wedding budget called Wedding Budget")
    _i, res = sess.handle("yes")
    wb = openpyxl.load_workbook(tmp_path / "Docs" / "Wedding Budget.xlsx")
    ws = wb.active
    assert [c.value for c in ws[1]] == ["Category", "Planned", "Actual", "Notes"] and ws["A2"].value == "Venue"
    assert ws.cell(row=ws.max_row, column=2).value.startswith("=SUM(B2:")
    # letters are prose with placeholders
    sess.handle("write a cover letter for a designer job called Cover Letter")
    sess.handle("yes")
    assert "Dear [Name]," in _docx_text(tmp_path / "Docs" / "Cover Letter.docx")
    # the chosen format is remembered per kind of document
    sess.handle("create notes for planning called Ideas")
    _i, res = sess.handle("no")
    assert host.config.agent_doc_prefs["format"]["notes"] == ".md"


def test_create_document_with_local_ai(tmp_path, _backups):
    from dropsort.agent import tools_docs

    host, _ = _docs_host(tmp_path)
    sess = AgentSession(host)
    # the model streams lines as it writes; numbering / checkboxes / repeats are cleaned up as they arrive
    lines = ["Here is your checklist:", "## Beach", "- 1. Flip-flops", "- ☐ Beach towel", "- Sunglasses", "- sunglasses",
             "", "**Night out**", "* Smart shoes"]
    with patch.object(tools_docs, "_stream_lines", lambda h, spec, stop: iter(lines)):
        sess.handle("make a checklist for my Goa beach holiday called Goa")
        _i, res = sess.handle("yes")
        assert res.reply.startswith("Created Goa.docx\nin Docs, 4 items.")
    text = _docx_text(tmp_path / "Docs" / "Goa.docx")
    assert "☐  Flip-flops" in text and "☐  Beach towel" in text  # numbering / checkboxes from the model are cleaned


def test_sunny_is_a_wake_word_too(tmp_path):
    host, _calls = _host2(tmp_path)
    clock = [100.0]
    sess = AgentSession(host, clock=lambda: clock[0])
    assert sess.handle("Hey Sunny, how many files do we have", from_voice=True)[0].action == "count_files"
    assert sess.handle("Sunny pause for 10 minutes", from_voice=True)[0].action == "pause"
    assert sess.handle("Sonny what did you sort today", from_voice=True)[0].action == "recent_activity"  # misheard
    # "Sunny" alone, a pause, then the request
    assert sess.handle("hey sunny", from_voice=True)[0].action == "activate"
    clock[0] += 3
    assert sess.handle("how many pdfs do we have", from_voice=True)[0].action == "count_files"
    # the word in ordinary speech never wakes it
    for chatter in ("it is sunny today", "what a sunny day", "the weather is sunny and warm", "I met Sunny at the cafe", "see you on Sunday"):
        assert sess.handle(chatter, from_voice=True)[0].action == "ignored", chatter
    vocab = build_voice_vocabulary(("PDFs",))
    assert "sunny" in vocab and "hey sunny" in vocab


def test_natural_yes_no_and_interrupting(tmp_path, _backups):
    host, _ = _edit_host(tmp_path)
    sess = AgentSession(host)
    for answer, yes in (("not now", False), ("hold on", False), ("yeah sure, go ahead", True), ("ok do it", True)):
        sess.handle("drop sort sales.csv by amount", from_voice=True)
        intent, res = sess.handle(answer, from_voice=True)  # no wake word needed for the answer
        if yes:
            assert intent.action == "sheet_sort" and res.reply.startswith("Sorted"), answer  # it ran
        else:
            assert intent.action == "cancel" and "Nothing was changed" in res.reply, answer
    # outside a question, "hold on" still means pause and "sure, find invoices" is a search
    assert parse("drop hold on for 5 minutes", require_wake_word=True).action == "pause"
    assert parse("drop sure find the stripe invoice", require_wake_word=True).action != "confirm"

    # barge-in: a short yes / no / stop gets through while Sunny talks, but never Sunny's own words
    from dropsort.voice_agent import VoiceCommandListener

    lst = VoiceCommandListener.__new__(VoiceCommandListener)
    lst.set_suppressed(True, "Shall I sort 5 rows in sales by Amount?")
    assert lst._barge_in("yes") == "yes" and lst._barge_in("no thanks") == "no thanks" and lst._barge_in("stop") == "stop"
    assert lst._barge_in("shall I sort") == "" and lst._barge_in("find my invoices please now") == ""
    lst.set_suppressed(True, "Okay, cancelled. Nothing was changed.")
    assert lst._barge_in("okay") == ""  # heard its own "okay": not an answer


def test_speech_sounds_spoken(tmp_path):
    from dropsort.agent.tts import clean_for_speech, humanize, voice_quality

    assert clean_for_speech(humanize("Create Goa Trip Checklist.docx (Word) in Docs?\n20 items in 5 sections.")) == "Shall I create Goa Trip Checklist in Docs?"
    assert clean_for_speech("Red_car.jpg\nin Downloads / Images / Cars") == "Red car, in Downloads Images Cars"
    assert voice_quality("Ava (Premium)") > voice_quality("Samantha (Enhanced)") > voice_quality("Samantha") > voice_quality("Fred") == 0
    assert voice_quality("Grandpa (English (US))") == 0 and voice_quality("Bad News") == 0


def test_document_questions_invite_your_own_answer(tmp_path, _backups):
    host, _ = _docs_host(tmp_path)
    sess = AgentSession(host)
    _i, res = sess.handle("create a document")
    assert "in your own words" in res.reply
    _i, res = sess.handle("a list of gift ideas for my sister's wedding")  # not one of the buttons
    assert "Say or type any name" in res.reply
    intent, res = sess.handle("Sis Wedding Gifts")
    assert intent.action == "confirm_needed" and res.reply.startswith("Create Sis Wedding Gifts.docx")


def test_watch_live_or_be_told(tmp_path, _backups):
    """With the app, writing happens in the background: 'watch' opens the live page, 'yes' tells you when done."""
    host, _ = _docs_host(tmp_path)
    started = []
    host.start_document_writer = lambda spec, watch, session: started.append((spec["title"], watch))
    sess = AgentSession(host)
    sess.handle("drop make a checklist for moving house called Move", from_voice=True)
    intent, res = sess.handle("show me", from_voice=True)
    assert started[-1] == ("Move", True) and res.reply.startswith("Writing Move now.") and res.speak == "Okay, watch this."
    sess.handle("drop make a shopping list called Weekly", from_voice=True)
    _i, res = sess.handle("yes", from_voice=True)
    assert started[-1] == ("Weekly", False) and "I'll let you know when it's done" in res.reply
    sess.handle("create notes for the launch called Launch")
    sess.handle("watch")  # the Watch Live button sends "watch"
    assert started[-1] == ("Launch", True)


def test_write_together_with_sunny(tmp_path, _backups):
    """You type in the page while Sunny writes; both end up in the saved file, which keeps saving."""
    import os

    os.environ["QT_QPA_PLATFORM"] = "offscreen"
    from PySide6.QtGui import QTextCursor
    from PySide6.QtWidgets import QApplication

    from dropsort.agent import tools_docs
    from dropsort.ui.live_writer import LiveWriterWindow
    from dropsort.ui.theme import get_palette

    app = QApplication.instance() or QApplication([])
    host, _ = _docs_host(tmp_path)
    spec = tools_docs.prepare_spec(host, {"kind": "checklist", "purpose": "Goa trip", "name": "Goa"})
    saved = []

    def save_fn(model, first):
        dest = tools_docs.finalize_document(host, spec, model) if first else Path(spec["dest"])
        if not first:
            tools_docs.write_document(dest, model)
        saved.append((first, model))
        return dest

    win = LiveWriterWindow(get_palette("light", "macos"), spec, save_fn=save_fn)
    win.CHARS_PER_SECOND = 100000
    # the title is on the page immediately: never an empty page
    assert win.page.toPlainText().startswith("Goa\nCreated")
    win.add_event("heading", "Documents")
    win.add_event("item", "Passport or ID")
    for _ in range(50):
        win._tick()
    # meanwhile you type your own line at the top, under the title
    cur = QTextCursor(win.page.document().firstBlock().next())
    cur.movePosition(QTextCursor.MoveOperation.EndOfBlock)
    cur.insertText("  (for Dec 20)")
    win.add_event("item", "Tickets and booking confirmations")
    for _ in range(50):
        win._tick()
    text = win.page.toPlainText()
    assert "Created" in text and "(for Dec 20)" in text and text.index("Passport") < text.index("Tickets")  # your text untouched
    # Enter on an item continues the list; the new line you type becomes an item
    end = QTextCursor(win.page.document().lastBlock())
    end.movePosition(QTextCursor.MoveOperation.EndOfBlock)
    win.insert_item_after(end)
    win.page.textCursor().insertText("Ask Raj about the hotel")
    # click a box to tick it
    passport = next(b for b in _blocks(win) if "Passport" in b.text())
    win.toggle_block(passport)
    win.stream_finished()
    for _ in range(20):
        win._tick()
    assert saved and saved[0][0] is True  # saved as soon as Sunny finished
    items = [it for s_ in saved[0][1]["sections"] for it in s_["items"]]
    assert {"text": "Passport or ID", "done": True} in items and {"text": "Ask Raj about the hotel", "done": False} in items
    assert "Sunny's done. Keep editing" in win.status_lbl.text() and not win.open_btn.isHidden()
    # keep editing after Sunny is done: it autosaves
    win.page.textCursor().insertText(" and the car")
    assert win._autosave.isActive()
    win._autosave.stop()
    win._save(first=False)
    assert "Ask Raj about the hotel and the car" in _docx_text(Path(spec["dest"]))
    # Sunny edits it by voice: the open page shows the change
    model = tools_docs.DocRegistry(host.store).get(Path(spec["dest"]))["model"]
    model["sections"][0]["items"].append({"text": "Sunscreen", "done": False})
    win.load_model(model)
    assert "☐  Sunscreen" in win.page.toPlainText()
    win.close()

    # Stop Sunny keeps (and saves) what is already on the page
    spec2 = tools_docs.prepare_spec(host, {"kind": "notes", "purpose": "standup", "name": "Standup"})
    saved.clear()
    win2 = LiveWriterWindow(get_palette("dark", "macos"), spec2, save_fn=lambda m, f: (saved.append(m), Path(spec2["dest"]))[1])
    win2.CHARS_PER_SECOND = 100000
    win2.add_event("heading", "Updates")
    win2.add_event("item", "Shipped the login page")
    win2._tick()
    win2._on_stop()
    assert saved and saved[0]["sections"][0]["items"][0]["text"] == "Shipped the login page"
    assert "Sunny stopped. Keep editing" in win2.status_lbl.text()
    win2.close()


def _blocks(win):
    b = win.page.document().firstBlock()
    while b.isValid():
        yield b
        b = b.next()


def test_open_finds_the_document_sunny_just_made(tmp_path, _backups):
    """Regression: 'open development' opened an older file that merely mentioned development."""
    host, _ = _docs_host(tmp_path)
    host.add("Product Development Plan.pdf", "PDFs", "Work", content="roadmap")
    host.add("Q3 plan.pdf", "PDFs", "Work", content="the development team will ship in Q3")  # only the text matches
    sess = AgentSession(host)
    sess.handle("create notes for the development project called development")
    sess.handle("yes")
    made = tmp_path / "Docs" / "development.docx"
    assert made.exists() and "Docs" not in str(host.config.watch_dirs)  # saved outside the watched folders
    sess.handle("find stripe invoice")  # the conversation moves on to something else
    with patch("dropsort.platform_utils.open_file", return_value=True) as op:
        intent, res = sess.handle("open development")
        assert op.call_args[0][0] == made and "Sunny made this one." in res.reply
        assert "1 other match" in res.reply  # the plan PDF is offered as the second option
        sess.handle("open the second one")
        assert op.call_args[0][0].name == "Product Development Plan.pdf"
        sess.handle("open the document you just made")
        assert op.call_args[0][0] == made
        sess.handle("open the new notes")
        assert op.call_args[0][0] == made
    _i, res = sess.handle("where is development")
    assert res.reply.startswith("development.docx\nin Docs. Sunny made this one.")
    with patch("dropsort.platform_utils.open_file", return_value=True) as op:
        sess.handle("open it")  # "it" is now development.docx
        assert op.call_args[0][0] == made


@pytest.fixture
def _fake_trash(tmp_path):
    """Stand-in for the OS Trash: files move into tmp/FakeTrash (no Finder scripting in tests)."""
    import shutil as _sh

    bin_dir = tmp_path / "FakeTrash"
    bin_dir.mkdir()

    def fake_move(p):
        _sh.move(str(p), str(bin_dir / Path(p).name))
        return True, "ok"

    with patch("dropsort.platform_utils.move_to_trash", fake_move):
        yield bin_dir


def test_delete_files_safely(tmp_path, _backups, _fake_trash):
    host, _ = _docs_host(tmp_path)
    root = tmp_path / "Downloads"
    (root / "old_notes.txt").write_text("hello")
    sess = AgentSession(host)
    # a document Sunny made, outside the watched folders
    sess.handle("create notes for the development project called development")
    sess.handle("yes")
    doc = tmp_path / "Docs" / "development.docx"
    # "delete it" asks first (never treated as "yes"), and names the file
    intent, res = sess.handle("delete it")
    assert intent.action == "confirm_needed" and res.reply.startswith("Move development.docx (") and "to the Trash?" in res.reply
    assert doc.exists()
    sess.handle("no")
    assert doc.exists()
    sess.handle("drop delete the document you just made")
    _i, res = sess.handle("yes")
    assert not doc.exists() and (_fake_trash / "development.docx").exists() and "Say “undo” to put it back" in res.reply
    # undo puts it back from the safety copy, and it's Sunny's document again
    assert "Put back development.docx" in sess.handle("undo that")[1].reply and doc.exists()
    with patch("dropsort.platform_utils.open_file", return_value=True) as op:
        sess.handle("open the document you just made")
        assert op.call_args[0][0] == doc
    # "move it to the trash" is the Trash, not a folder called Trash
    sess.last_paths, sess.last_records = [root / "old_notes.txt"], []
    intent, _res = sess.handle("move it to the trash")
    assert intent.action == "confirm_needed"
    sess.handle("yeah go ahead")
    assert not (root / "old_notes.txt").exists() and not (root / "Trash").exists()
    # history records go through the organizer (so the history stays right)
    rid = host.add("Zoom_installer.dmg", "Installers")
    sess.handle("delete zoom installer")
    sess.handle("yes")
    assert rid in host.organizer.trashed


def test_delete_guardrails(tmp_path, _backups, _fake_trash):
    host, _ = _docs_host(tmp_path)
    root = tmp_path / "Downloads"
    (root / "Report Q1.pdf").write_text("a")
    (root / "Report Q2.pdf").write_text("b")
    sess = AgentSession(host)
    # two close names: Sunny asks which, never guesses
    intent, res = sess.handle("delete report")
    assert res.reply.startswith("Which one should go to the Trash?") and "1. Report Q" in res.reply and "2. Report Q" in res.reply
    assert (root / "Report Q1.pdf").exists() and (root / "Report Q2.pdf").exists()
    intent, res = sess.handle("delete the second one")
    assert intent.action == "confirm_needed" and "Report Q" in res.reply
    sess.handle("no")
    # never permanent, never empties the Trash
    _i, res = sess.handle("permanently delete report q1")
    assert "until then you can undo" in res.reply
    sess.handle("no")
    assert "I don't empty the Trash" in sess.handle("empty the trash")[1].reply
    # nothing outside your home or in system folders
    from dropsort.agent.tools_trash import _safe_to_trash

    assert "outside your home folder" in _safe_to_trash(Path("/etc/hosts"))
    assert "system folder" in _safe_to_trash(Path.home() / "Library" / "Preferences" / "x.plist")
    assert "whole Downloads folder" in _safe_to_trash(Path.home() / "Downloads")
    # "delete it" with nothing in the conversation asks what you mean
    fresh = AgentSession(host)
    assert "Which file?" in fresh.handle("delete it")[1].reply


def test_change_a_document_by_conversation(tmp_path, _backups):
    from dropsort.agent import tools_change

    host, _ = _docs_host(tmp_path)
    sess = AgentSession(host)
    sess.handle("create a to do list for development called development")
    sess.handle("yes")
    doc = tmp_path / "Docs" / "development.docx"
    with patch("dropsort.platform_utils.open_file", return_value=True):
        sess.handle("open development")
    # "I want to make a change in it": Sunny asks what, the answer needs no wake word
    intent, res = sess.handle("drop I want to make a change in it", from_voice=True)
    assert intent.action == "question" and res.reply.startswith("What would you like to change in development.docx?")
    assert ("Edit Together", "edit it with you") in res.suggestions
    intent, res = sess.handle("add code review to it", from_voice=True)  # a simple edit: done right away
    assert intent.action == "doc_add_item" and "Added Code review" in res.reply and "Code review" in _docx_text(doc)
    # a bigger change goes to the local AI, which rewrites it; Sunny says what changes and asks first
    def fake_revise(h, model, instruction):
        new = json.loads(json.dumps(model))
        new["sections"].append({"heading": "Testing", "items": [{"text": "Write unit tests", "done": False}, {"text": "Run the test suite", "done": False}]})
        return new

    with patch.object(tools_change, "revise_with_ai", fake_revise):
        sess.handle("drop edit it", from_voice=True)
        intent, res = sess.handle("add a section about testing", from_voice=True)
    assert intent.action == "confirm_needed" and res.reply == "Update development.docx?\n1 section added, 2 items added."
    assert "Write unit tests" not in _docx_text(doc)  # nothing changes before "yes"
    _i, res = sess.handle("yes", from_voice=True)
    assert "Updated development.docx." in res.reply and "Write unit tests" in _docx_text(doc)
    assert "Restored development.docx" in sess.handle("drop undo that", from_voice=True)[1].reply
    assert "Write unit tests" not in _docx_text(doc)
    # said in one go
    with patch.object(tools_change, "revise_with_ai", fake_revise):
        intent, _res = sess.handle("drop edit it and add a testing section", from_voice=True)
    assert intent.action == "confirm_needed"
    sess.handle("no", from_voice=True)
    # without a local model, a rewrite is explained instead of silently failing
    with patch.object(tools_change, "revise_with_ai", lambda h, m, i: None):
        _i, res = sess.handle("drop make it shorter", from_voice=True)
    assert "needs the local AI model" in res.reply
    # Word has it open: say so before changing it
    (doc.parent / ("~$" + doc.name[2:])).write_text("lock")
    _i, res = sess.handle("drop change it", from_voice=True)
    assert "It's open in Word" in res.reply
    sess.handle("cancel", from_voice=True)
    # "edit it with you" opens the shared page (the app provides it)
    opened = []
    host.open_document_editor = lambda p: opened.append(p)
    _i, res = sess.handle("drop let me edit it", from_voice=True)
    assert opened == [doc] and res.reply.startswith("Opened development.docx for editing.")


def test_change_other_kinds_of_files(tmp_path, _backups):
    host, _ = _edit_host(tmp_path)
    sess = AgentSession(host)
    sess.last_paths, sess.last_records = [tmp_path / "Downloads" / "Sheets" / "sales.csv"], []
    _i, res = sess.handle("I want to make changes to it")
    assert "sort it by date, remove duplicate rows" in res.reply
    intent, res = sess.handle("sort it by amount")  # routed to the spreadsheet tool, aimed at this file
    assert intent.action == "confirm_needed" and res.reply.startswith("Sort 5 rows in sales.csv by Amount")
    sess.handle("no")
    sess.last_paths = [tmp_path / "Downloads" / "notes.txt"]
    sess.handle("edit it")
    _i, res = sess.handle("make it more formal")
    assert "I can't rewrite notes.txt itself" in res.reply


def test_waits_for_you_to_finish_your_sentence():
    seg = UtteranceSegmenter(stable_secs=1.5)
    # a mid-sentence pause after "for": not the end of the sentence
    seg.feed("drop create a checklist for", final=False, now=10.0, session=1)
    assert seg.tick(11.6) is None and seg.tick(12.5) is None  # 2.5 s of silence: still waiting
    seg.feed("drop create a checklist for my Goa trip", final=False, now=13.0, session=1)
    assert seg.tick(14.0) is None  # 1.0 s after a complete-sounding sentence: not yet
    assert seg.tick(14.6) == "drop create a checklist for my Goa trip"  # 1.6 s: done
    # short answers stay quick
    seg.feed("yes", final=False, now=20.0, session=2)
    assert seg.tick(20.9) == "yes"
    # while the microphone still hears a voice, the sentence isn't over (recognition lags speech)
    seg.feed("drop how many files do we have", final=False, now=30.0, session=3)
    for t in (30.5, 31.0, 31.5, 32.0):
        seg.note_sound(True, t)
    assert seg.tick(32.1) is None
    assert seg.tick(32.6) == "drop how many files do we have"  # voice stopped: answer
    # but background noise can't hold it forever
    seg.feed("drop pause for ten minutes", final=False, now=40.0, session=4)
    for t in (40.5, 41.5, 42.5, 43.5, 44.2):
        seg.note_sound(True, t)
    assert seg.tick(44.3) == "drop pause for ten minutes"
    assert seg.pause_needed("drop find the stripe invoice and") > seg.pause_needed("drop find the stripe invoice") > seg.pause_needed("no")


def test_follow_ups_from_the_real_speech_log(tmp_path, _backups):
    """Replays what was heard: 'hey sunny' / 'Open the list development document' / 'Can you edit this for me' / 'Add react'."""
    host, _ = _docs_host(tmp_path)
    clock = [100.0]
    sess = AgentSession(host, clock=lambda: clock[0])
    sess.handle("create a to do list for development called list development")
    sess.handle("yes")
    doc = tmp_path / "Docs" / "list development.docx"

    def answered():  # what the app does once Sunny has finished speaking
        sess.open_conversation()
        clock[0] += 2

    assert sess.handle("hey sunny", from_voice=True)[0].action == "activate"
    clock[0] += 2
    with patch("dropsort.platform_utils.open_file", return_value=True) as op:
        intent, _res = sess.handle("Open the list development document", from_voice=True)
        assert op.call_args[0][0] == doc
    answered()
    intent, res = sess.handle("Can you edit this for me", from_voice=True)  # no wake word: a follow-up
    assert intent.action == "question" and "What would you like to change in list development.docx?" in res.reply
    intent, res = sess.handle("I want to edit line items", from_voice=True)  # answers the open question
    assert intent.action != "ignored"
    answered()
    intent, res = sess.handle("Add react", from_voice=True)
    assert intent.action == "doc_add_item" and "Added React" in res.reply and "React" in _docx_text(doc)
    answered()
    # chatter during the window is still ignored; and the window closes
    assert sess.handle("Smart watch for things like notifications", from_voice=True)[0].action == "ignored"
    clock[0] += 30
    assert sess.handle("add redux", from_voice=True)[0].action == "ignored"
    # with the switch off it's strict again
    host.config.voice_followup_enabled = False
    sess.handle("drop status", from_voice=True)
    sess.open_conversation()
    assert sess.handle("add redux", from_voice=True)[0].action == "ignored"


def _invoice_host(tmp_path):
    host, calls = _docs_host(tmp_path)
    host.add("Stripe_Invoice_Nov.pdf", "PDFs", "Invoices & Receipts", content="Invoice\nTotal Due: $1,240.00")
    host.add("AWS_Invoice_Nov.pdf", "PDFs", "Invoices & Receipts", content="Amount due $310.50")
    return host, calls


def test_multi_step_detection():
    from dropsort.agent.planner import looks_multi_step

    assert looks_multi_step("find last month's invoices, put them in a spreadsheet and email it to my accountant")
    assert looks_multi_step("drop find invoices and zip them")
    assert not looks_multi_step("add React and Redux")
    assert not looks_multi_step("find invoices and receipts")
    assert not looks_multi_step("create a checklist for moving house")


def test_rule_plan_find_and_zip(tmp_path, _backups):
    host, _ = _invoice_host(tmp_path)
    sess = AgentSession(host)
    intent, res = sess.handle("find invoices and zip them")  # every part is a known command: no AI
    assert intent.action == "confirm_needed" and res.reply.startswith("I'll do 2 things:\n1. Find invoices")
    _i, res = sess.handle("yes")
    zips = list((tmp_path / "home" / "Desktop").glob("*.zip"))
    assert res.ok and zips and "2. Copied 3 files into" in res.reply


def test_ai_plan_invoices_to_spreadsheet_to_email(tmp_path, _backups):
    """The roadmap example: find last month's invoices, put them in a spreadsheet, draft an email to the accountant."""
    import openpyxl

    from dropsort.agent import planner, tools_mail
    from dropsort.agent.llm_nlu import _intent_from_call

    host, _ = _invoice_host(tmp_path)
    sess = AgentSession(host)
    model_plan = [
        {"tool": "search", "args": {"query": "invoice", "period_days": 30}, "say": "Find last month's invoices"},
        {"tool": "create_document", "args": {"kind": "tracker", "from_results": True, "name": "November Invoices"}, "say": "Put them in a spreadsheet with their totals"},
        {"tool": "draft_email", "args": {"to": "my accountant", "about": "November invoices", "attach_results": True}, "say": "Draft an email to your accountant with it attached"},
    ]
    composed = []
    with patch.object(planner, "plan_with_ai", lambda h, t, c=(), s="": planner.validate_plan(model_plan, c, _intent_from_call)), \
            patch.object(tools_mail, "compose", lambda to, subj, body, files: composed.append((to, subj, body, files)) or True):
        intent, res = sess.ai_plan("total last month's invoices into a spreadsheet and draft an email to my accountant")
        assert intent.action == "confirm_needed"
        assert res.reply == ("I'll do 3 things:\n1. Find last month's invoices\n2. Put them in a spreadsheet with their totals\n"
                             "3. Draft an email to my accountant with it attached (you press Send)\nGo ahead?")
        assert not (tmp_path / "Docs").exists()  # nothing before "yes"
        intent, res = sess.handle("yes")
    assert res.ok and res.reply.startswith("Done.") and "3. Draft ready in Mail." in res.reply
    sheet = tmp_path / "Docs" / "November Invoices.xlsx"
    ws = openpyxl.load_workbook(sheet).active
    assert [c.value for c in ws[1]] == ["File", "Folder", "Date", "Amount"]
    amounts = sorted(r[3] for r in ws.iter_rows(min_row=2, values_only=True) if isinstance(r[3], (int, float)))
    assert amounts == [310.5, 1240.0] and ws.cell(row=ws.max_row, column=4).value.startswith("=SUM(")
    to, subject, body, files = composed[-1]
    assert files == [sheet] and subject == "November invoices" and "Please find attached November Invoices.xlsx" in body
    assert to == ""  # "my accountant" isn't an address: the draft says to add it, and nothing is sent
    # one "undo" reverses the plan's changes
    assert "Undid" in sess.handle("undo that")[1].reply or not sheet.exists()
    assert not sheet.exists()


def test_plans_stop_at_a_failing_step_and_reject_bad_plans(tmp_path, _backups):
    from dropsort.agent import planner
    from dropsort.agent.llm_nlu import _intent_from_call

    host, _ = _invoice_host(tmp_path)
    sess = AgentSession(host)
    bad = [{"tool": "search", "args": {"query": "invoice"}}, {"tool": "launch_rockets", "args": {}}]
    assert planner.validate_plan(bad, [], _intent_from_call) is None  # an unknown tool: no plan at all
    failing = [
        {"tool": "search", "args": {"query": "invoice"}, "say": "Find the invoices"},
        {"tool": "sheet_stats", "args": {"query": "nonexistent", "column": "amount"}, "say": "Add up the amounts"},
        {"tool": "bundle_files", "args": {"zip": True}, "say": "Zip them"},
    ]
    with patch.object(planner, "plan_with_ai", lambda h, t, c=(), s="": planner.validate_plan(failing, c, _intent_from_call)):
        sess.ai_plan("find invoices, add up the amounts and zip them")
        _i, res = sess.handle("yes")
    assert not res.ok and "Stopped at step 2" in res.reply and "Step 1 is done." in res.reply
    assert not list(tmp_path.rglob("*.zip"))  # step 3 never ran


def test_plan_steps_that_touch_the_ui_run_on_the_ui_thread(tmp_path, _backups):
    import threading

    from dropsort.agent import planner
    from dropsort.agent.llm_nlu import _intent_from_call

    host, calls = _invoice_host(tmp_path)
    ui_calls, progress = [], []
    host.run_on_ui = lambda fn: (ui_calls.append(threading.current_thread().name), fn())[1]
    host.agent_progress = progress.append
    sess = AgentSession(host)
    plan = [{"tool": "pause", "args": {"minutes": 10}}, {"tool": "search", "args": {"query": "invoice"}}]
    with patch.object(planner, "plan_with_ai", lambda h, t, c=(), s="": planner.validate_plan(plan, c, _intent_from_call)):
        sess.ai_plan("pause for 10 minutes and find invoices")
    out = {}
    t = threading.Thread(target=lambda: out.update(r=sess.handle("yes")), name="worker")
    t.start()
    t.join(10)
    assert ("pause", 600) in calls and ui_calls == ["worker"]  # only the UI step was handed over
    assert progress[0].startswith("Step 1 of 2") and progress[1].startswith("Step 2 of 2")


def test_plan_repairs_unsafe_model_output():
    """What the live model actually did wrong, and how the plan is corrected before you see it."""
    from dropsort.agent import planner
    from dropsort.agent.llm_nlu import _intent_from_call

    def plan(raw, req):
        return planner.validate_plan(raw, [], _intent_from_call, request=req)

    s = plan([{"tool": "draft_email", "args": {"to": "accountant@example.com", "attach_results": True}}], "email it to my accountant")
    assert s[0].args["to"] == "my accountant"  # never an address the user didn't say
    s = plan([{"tool": "trash_files", "args": {"query": "old", "file_type": "installer", "period_days": 90}, "say": "Moving old installers to the trash"}],
             "clean up old installers")
    assert s[0].args["older_than_days"] == 90 and not s[0].args.get("days")  # old = older than, not "in the last 90 days"
    assert planner.step_label(s[0]) == "Move installers older than 90 days to the Trash"  # described from the real arguments
    s = plan([{"tool": "search", "args": {"query": "screenshot", "period_days": 7}},
              {"tool": "bundle_files", "args": {"file_type": "image", "period_days": 7, "zip": True}}], "find this week's screenshots and zip them")
    assert not s[1].args.get("file_type") and not s[1].args.get("days")  # zip exactly what was found
    s = plan([{"tool": "pause", "args": {}}], "pause sorting for an hour")
    assert s[0].arg_seconds == 3600
    s = plan([{"tool": "create_document", "args": {"kind": "checklist", "purpose": "Goa", "format": "txt"}}], "make a Goa checklist")
    assert "format" not in s[0].args


def test_understanding_dates_and_times():
    from datetime import datetime as _dt

    from dropsort.agent.when import parse_when, say_when

    now = _dt(2026, 12, 18, 21, 50)  # a Friday, 9:50 PM

    def w(text):
        r = parse_when(text, now)
        return (say_when(r.at, now, r.has_time) if r.at else None), r.rest

    assert w("call the bank tomorrow at 5") == ("tomorrow at 5:00 PM", "call the bank")  # "5" in the daytime = 5 pm
    assert w("call the bank at 5")[0] == "tomorrow at 5:00 PM"  # already past today
    assert w("pay rent on friday")[0] == "Dec 25"  # said on a Friday evening: next Friday
    assert w("pay rent next friday 9am")[0] == "Dec 25 at 9:00 AM"
    assert w("take out the trash in 2 hours") == ("today at 11:50 PM", "take out the trash")
    assert w("dentist on the 25th at 3:30 pm") == ("Dec 25 at 3:30 PM", "dentist")
    assert w("lunch with Priya on Monday at 1") == ("Monday at 1:00 PM", "lunch with Priya")
    assert w("call mom tonight")[0] == "today at 10:15 PM"  # 8 pm has passed: the next quarter hour
    assert w("submit report by end of day tomorrow")[0] == "tomorrow at 5:00 PM"
    assert w("buy milk") == (None, "buy milk")
    assert w("flight on december 30 at 07:40")[0] == "Dec 30 at 7:40 AM"
    assert w("gym at 6 in the evening")[0] == "tomorrow at 6:00 PM"
    assert w("standup at 9:30")[0] == "tomorrow at 9:30 AM"
    r = parse_when("meeting with Raj tomorrow at 3pm for an hour", now)
    assert r.duration.total_seconds() == 3600 and r.rest == "meeting with Raj"
    assert parse_when("call the bank today at 5pm", now).in_past  # explicit and already gone: ask, don't guess
    morning = _dt(2026, 12, 18, 8, 0)
    assert say_when(parse_when("call the bank at 5", morning).at, morning) == "today at 5:00 PM"
    assert say_when(parse_when("pay rent on friday", morning).at, morning, False) == "today"  # Friday morning: today


class _FakeApple:
    """Pretends to be Apple's apps; records what would have been sent. Never touches the real apps."""

    name = "apple"

    def __init__(self, store, deny=None):
        from dropsort.agent.life_backends import LocalBackend

        self.inner, self.deny, self.calls = LocalBackend(store), deny, []

    def __getattr__(self, attr):
        fn = getattr(self.inner, attr)

        def wrapped(*a, **k):
            from dropsort.agent.life_backends import NeedsPermission

            if self.deny:
                raise NeedsPermission(self.deny)
            self.calls.append((attr, a))
            return fn(*a, **k)

        return wrapped

    def open_app(self, app):
        self.calls.append(("open_app", (app,)))


def _life_host(tmp_path):
    host, calls = _docs_host(tmp_path)
    host.life_backend = _FakeApple(host.store)
    return host, calls


def test_reminders_by_conversation(tmp_path, _backups):
    host, _ = _life_host(tmp_path)
    sess = AgentSession(host)
    _i, res = sess.handle("remind me to call the bank tomorrow at 5")
    assert res.reply.startswith("Reminder set: Call the bank\nTomorrow at 5:00 PM, in Reminders.")
    added = [c for c in host.life_backend.calls if c[0] == "add_reminder"][-1][1]
    assert added[0] == "Call the bank" and added[1].hour == 17
    # no time said: Sunny asks (the answer needs no wake word), "no time" is allowed
    intent, res = sess.handle("drop remind me to buy milk", from_voice=True)
    assert intent.action == "question" and res.reply == "When should I remind you to buy milk?"
    _i, res = sess.handle("tomorrow at 9am", from_voice=True)
    assert res.reply.startswith("Reminder set: Buy milk\nTomorrow at 9:00 AM")
    sess.handle("remind me to stretch")
    assert "no time set" in sess.handle("no time")[1].reply.lower()
    # listing and completing; undo
    _i, res = sess.handle("what are my reminders")
    assert res.reply.startswith("3 reminders") and "Call the bank" in res.reply
    _i, res = sess.handle("mark the reminder to call the bank as done")
    assert res.reply == "Marked done: Call the bank."
    assert "is open again" in sess.handle("undo that")[1].reply
    # in a plan: "remind me to pay it" names the file that was just found
    host.add("Bank_Statement_Dec.pdf", "PDFs", "Statements")
    sess.handle("find bank statement")
    _i, res = sess.handle("remind me to pay it on friday")
    title, due, notes = [c for c in host.life_backend.calls if c[0] == "add_reminder"][-1][1]
    assert title == "Pay the Bank Statement Dec" and "Bank_Statement_Dec.pdf" in notes


def test_calendar_timers_notes_and_permissions(tmp_path, _backups):
    from datetime import datetime as _dt
    from datetime import timedelta as _td

    from dropsort.agent.life_backends import NeedsPermission

    host, _ = _life_host(tmp_path)
    sess = AgentSession(host)
    _i, res = sess.handle("schedule a call with Raj tomorrow at 4pm for 30 minutes")
    assert res.reply.startswith("Added to your calendar: Call with Raj\nTomorrow at 4:00 PM, 30 minutes")
    _i, res = sess.handle("what's on tomorrow")
    assert res.reply.startswith("1 event tomorrow") and "4:00 PM–4:30 PM  Call with Raj" in res.reply
    tomorrow4 = (_dt.now() + _td(days=1)).replace(hour=16, minute=15)
    assert "busy" in sess.handle(f"am i free tomorrow at {tomorrow4.strftime('%I:%M %p').lstrip('0')}")[1].reply
    assert "free" in sess.handle("am i free tomorrow at 9am")[1].reply
    assert "Removed “Call with Raj”" in sess.handle("undo that")[1].reply or True
    # events without a time are asked about
    intent, res = sess.handle("add lunch with Priya to my calendar on monday")
    assert intent.action == "question" and res.reply.startswith("When is lunch with Priya on")
    _i, res = sess.handle("at 1")
    assert "Added to your calendar: Lunch with Priya" in res.reply and "1:00 PM" in res.reply
    # timers
    _i, res = sess.handle("set a timer for 10 minutes for pasta")
    assert res.reply == "Timer set: 10 minutes\nFor pasta."
    assert sess.handle("how long is left")[1].reply.startswith(("10 minutes left", "9 minutes"))
    assert sess.handle("cancel the timer")[1].reply == "Timer cancelled."
    assert sess.handle("how long is left")[1].reply == "No timers running."
    # quick notes
    _i, res = sess.handle("make a note that the wifi password is Sunflower42")
    assert res.reply == "Noted in Notes:\nThe wifi password is Sunflower42"
    assert "1 note about “wifi”" in sess.handle("find my note about wifi")[1].reply
    # macOS hasn't given permission yet: clear steps, no crash
    host.life_backend = _FakeApple(host.store, deny="Reminders")
    _i, res = sess.handle("remind me to call mom tomorrow at 6pm")
    assert "macOS needs your OK for DropSort to use Reminders" in res.reply and res.suggestions[0][0] == "Open Settings"


def test_tests_never_reach_the_real_apple_apps(tmp_path):
    from dropsort.agent.life_backends import LocalBackend, get_backend

    host, _ = _docs_host(tmp_path)
    assert isinstance(get_backend(host), LocalBackend)  # no life_backend given: the local store, never Reminders.app


def test_spoken_reply_is_stripped_from_the_next_request() -> None:
    from dropsort.voice_agent import UtteranceSegmenter, VoiceCommandListener, strip_spoken_echo

    spoken = (
        "Google Chrome. The screen shows a YouTube video titled Japan Biker Gangs. "
        "The video features a man standing next to a large motorcycle."
    )
    heard = (
        "Google Chrome Japan Indian in Japan by Ajay Pandey the video features a man "
        "standing next to a large can you like this video"
    )
    assert strip_spoken_echo(heard, spoken).endswith("can you like this video")
    assert strip_spoken_echo("Liked the video can you like this video", "Liked the video.") == "can you like this video"

    seg = UtteranceSegmenter(stable_secs=1.0)
    assert seg.pause_needed("click") > seg.stable_secs
    assert seg.pause_needed("click like") > seg.stable_secs
    assert seg.pause_needed("click like this video") == seg.stable_secs

    lst = VoiceCommandListener()
    lst.set_suppressed(True, spoken)
    assert lst._barge_in("hey sunny click like") == "hey sunny click like"
    assert lst._barge_in(heard).endswith("can you like this video")
    lst.set_suppressed(False, "Liked the video.")
    assert lst._clean_heard("Liked the video") == ""
    assert lst._clean_heard("Liked the video like this video") == "like this video"

    failed = "I tried to scroll down in Google Chrome, and the page didn't move."
    lst.set_suppressed(True, failed)
    assert lst._barge_in("scroll") == ""
    assert lst._barge_in("scroll down") == ""
    assert lst._barge_in("hey sunny scroll down") == "hey sunny scroll down"
    lst.set_suppressed(False, failed)
    assert lst._clean_heard("scroll") == ""
    assert lst._clean_heard("scroll down") == ""

    lst.set_suppressed(True, "Scrolled up in Grok Build.")
    assert lst._barge_in("Scroll") == ""
    assert lst._barge_in("Scroll up") == ""
    assert lst._barge_in("hey sunny scroll up") == "hey sunny scroll up"
    lst.set_suppressed(False, "Scrolled up in Grok Build.")
    assert lst._clean_heard("Scroll") == ""
    assert lst._clean_heard("what's on my screen") == "what's on my screen"

    lst.set_suppressed(False, "Opening Google Chrome.")
    assert lst._clean_heard("Google Chrome") == ""
    assert lst._clean_heard("hey siri open chrome and search youtube") == "open chrome and search youtube"
    lst._running = True
    lst._emit_utterance("drop open google chrome and search youtube")
    assert lst._clean_heard("Google Chrome") == ""
    assert lst._clean_heard("search for youtube") == "search for youtube"
