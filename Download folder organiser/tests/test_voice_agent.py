"""Tests for the DropSort agent: NLU, utterance segmentation, follow-ups, confirmation, tools, Ollama."""

from __future__ import annotations

import json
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
    assert clean_for_speech("Found “a.pdf” in PDFs / Invoices — say “open it”…") == "Found a.pdf in PDFs Invoices , say open it."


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
    (home / "Desktop").mkdir(parents=True)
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
    _i, res = sess.handle("rename it to acme lease 2026")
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
    assert intent.action == "confirm_needed" and "Run these steps?" in res.reply and ("pause", 0) not in calls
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
    assert res.reply == "All good. 2 files are waiting to be sorted." and res.suggestions[0][0] == "Sort Now"
    assert "I'm DropSort" in sess.handle("who are you")[1].reply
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
