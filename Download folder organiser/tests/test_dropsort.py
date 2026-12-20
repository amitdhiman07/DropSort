"""Comprehensive automated tests for DropSort core engine and PySide6 UI."""

from __future__ import annotations

import hashlib
import io
import json
import os
from pathlib import Path
from unittest.mock import patch

import pytest
from PIL import Image, PngImagePlugin
from pypdf import PdfWriter

from dropsort.classifier import classify_file
from dropsort.config import DropSortConfig
from dropsort.organizer import Organizer
from dropsort.pdf_analyzer import classify_pdf
from dropsort.storage import HistoryStore


def _make_sample_pdf(path: Path, text: str) -> None:
    """Create a valid PDF containing real extractable text using a minimal PDF stream."""
    # Build a valid single-page PDF with Helvetica text so pypdf extracts it reliably.
    escaped = text.replace("\\", "\\\\").replace("(", "\\(").replace(")", "\\)")
    stream_data = f"BT /F1 12 Tf 72 720 Td ({escaped}) Tj ET".encode("latin-1", errors="replace")

    objects = [
        b"1 0 obj << /Type /Catalog /Pages 2 0 R >> endobj\n",
        b"2 0 obj << /Type /Pages /Kids [3 0 R] /Count 1 >> endobj\n",
        b"3 0 obj << /Type /Page /Parent 2 0 R /MediaBox [0 0 612 792] /Contents 4 0 R /Resources << /Font << /F1 5 0 R >> >> >> endobj\n",
        f"4 0 obj << /Length {len(stream_data)} >> stream\n".encode("ascii")
        + stream_data
        + b"\nendstream endobj\n",
        b"5 0 obj << /Type /Font /Subtype /Type1 /BaseFont /Helvetica >> endobj\n",
    ]

    buf = io.BytesIO()
    buf.write(b"%PDF-1.4\n")
    offsets = []
    for obj in objects:
        offsets.append(buf.tell())
        buf.write(obj)
    xref_pos = buf.tell()
    buf.write(f"xref\n0 {len(objects) + 1}\n0000000000 65535 f \n".encode("ascii"))
    for off in offsets:
        buf.write(f"{off:010d} 00000 n \n".encode("ascii"))
    buf.write(
        f"trailer << /Size {len(objects) + 1} /Root 1 0 R >>\nstartxref\n{xref_pos}\n%%EOF\n".encode("ascii")
    )
    path.write_bytes(buf.getvalue())


def _make_png(path: Path, software_tag: str = "") -> None:
    img = Image.new("RGB", (64, 64), color=(80, 120, 200))
    meta = PngImagePlugin.PngInfo()
    if software_tag:
        meta.add_text("Software", software_tag)
    img.save(path, pnginfo=meta)


def test_screenshot_vs_image_classification(tmp_path: Path) -> None:
    cfg = DropSortConfig(watch_dir=str(tmp_path), stability_wait_seconds=0)

    shot_by_name = tmp_path / "Screenshot 2026-12-13 at 9.10.00 PM.png"
    _make_png(shot_by_name)

    shot_by_meta = tmp_path / "capture_001.png"
    _make_png(shot_by_meta, software_tag="Flameshot 12.1")

    photo = tmp_path / "mountain_vacation.png"
    _make_png(photo, software_tag="Adobe Photoshop")

    with patch("dropsort.classifier.is_macos_screen_capture", return_value=None):
        res1 = classify_file(shot_by_name, cfg)
        res2 = classify_file(shot_by_meta, cfg)
        res3 = classify_file(photo, cfg)

    assert res1 is not None and res1.category == "Screenshots"
    assert res2 is not None and res2.category == "Screenshots"
    assert res3 is not None and res3.category == "Images"


def test_extension_routing_music_tools_and_partial_ignore(tmp_path: Path) -> None:
    cfg = DropSortConfig(watch_dir=str(tmp_path), stability_wait_seconds=0)

    song = tmp_path / "track.mp3"
    song.write_bytes(b"mp3data")
    installer = tmp_path / "neovim-linux.tar.gz"
    installer.write_bytes(b"archive")
    partial = tmp_path / "large-iso.crdownload"
    partial.write_bytes(b"downloading")

    assert classify_file(song, cfg).category == "Music & Audio"
    assert classify_file(song, cfg).subcategory == "Common audio"
    assert classify_file(installer, cfg).category == "Archives"
    assert classify_file(installer, cfg).subcategory == "Compound archives"
    assert classify_file(partial, cfg) is None


def test_pdf_content_based_classification(tmp_path: Path) -> None:
    cfg = DropSortConfig(watch_dir=str(tmp_path), stability_wait_seconds=0, use_ocr_fallback=False)

    inv = tmp_path / "doc1.pdf"
    _make_sample_pdf(inv, "Tax Invoice #4421 Bill To Acme Corp Subtotal 200 Amount Due Paid in full")

    resume = tmp_path / "profile.pdf"
    _make_sample_pdf(resume, "John Doe Curriculum Vitae Work Experience Education Skills LinkedIn")

    ticket = tmp_path / "trip.pdf"
    _make_sample_pdf(ticket, "Boarding Pass Flight AI-202 Departure Gate B4 Seat 12A PNR XYZ123")

    unknown = tmp_path / "notes_xyz.pdf"
    _make_sample_pdf(unknown, "Random thoughts about gardening and sunny weather.")

    r_inv = classify_pdf(inv, cfg.pdf_rules, use_ocr_fallback=False)
    r_res = classify_pdf(resume, cfg.pdf_rules, use_ocr_fallback=False)
    r_tkt = classify_pdf(ticket, cfg.pdf_rules, use_ocr_fallback=False)
    r_unk = classify_pdf(unknown, cfg.pdf_rules, fallback_folder="General", use_ocr_fallback=False)

    assert r_inv.subcategory == "Invoices & Receipts"
    assert r_res.subcategory == "Resumes & Career"
    assert r_tkt.subcategory == "Tickets & Travel"
    assert r_unk.subcategory == "General"


def test_pdf_ollama_fallback_when_rules_ambiguous(tmp_path: Path) -> None:
    cfg = DropSortConfig(watch_dir=str(tmp_path), use_ocr_fallback=False, use_ollama_fallback=True)
    ambig = tmp_path / "mystery.pdf"
    _make_sample_pdf(ambig, "Quarterly cloud infrastructure spend breakdown and vendor remarks.")

    fake_resp = json.dumps({"response": "Finance & Tax"}).encode("utf-8")

    class _FakeResp:
        def __enter__(self):
            return self

        def __exit__(self, *args):
            return False

        def read(self):
            return fake_resp

    with patch("urllib.request.urlopen", return_value=_FakeResp()):
        res = classify_pdf(
            ambig,
            cfg.pdf_rules,
            use_ocr_fallback=False,
            use_ollama_fallback=True,
        )
    assert res.subcategory == "Finance & Tax"
    assert res.method == "ollama"


def test_organizer_latest_first_duplicates_and_undo(tmp_path: Path) -> None:
    cfg = DropSortConfig(watch_dir=str(tmp_path), stability_wait_seconds=0, duplicate_policy="rename")
    store = HistoryStore(db_path=tmp_path / "db" / "history.db")
    org = Organizer(cfg, store)

    older = tmp_path / "older_song.mp3"
    older.write_bytes(b"audio1")
    newer = tmp_path / "newer_photo.jpg"
    newer.write_bytes(b"img1")

    os.utime(older, (1000, 1000))
    os.utime(newer, (2000, 2000))

    # Dry run must not move files
    plans = org.scan_plans()
    assert len(plans) == 2
    assert plans[0].source_path.name == "newer_photo.jpg"
    assert older.exists() and newer.exists()

    # Organize all
    records = org.organize_all()
    assert len(records) == 2
    assert (tmp_path / "Music & Audio" / "Common audio" / "older_song.mp3").exists()
    assert (tmp_path / "Images" / "Common images" / "newer_photo.jpg").exists()

    # Latest feed must put newer_photo.jpg first!
    latest = store.get_latest()
    assert [r.filename for r in latest] == ["newer_photo.jpg", "older_song.mp3"]

    # Collision safe rename
    dup_song = tmp_path / "older_song.mp3"
    dup_song.write_bytes(b"audio2")
    rec_dup = org.organize_file(dup_song, check_stability=False)
    assert rec_dup is not None
    assert rec_dup.filename == "older_song (2).mp3"
    assert (tmp_path / "Music & Audio" / "Common audio" / "older_song (2).mp3").exists()

    # Undo last restores it back to its original Downloads path
    ok, _ = org.undo_last()
    assert ok
    assert (tmp_path / "older_song.mp3").exists()
    assert not (tmp_path / "Music & Audio" / "Common audio" / "older_song (2).mp3").exists()
    store.close()


def test_real_time_watcher_organizes_new_file(tmp_path: Path) -> None:
    import threading

    from dropsort.watcher import DownloadsWatcher

    cfg = DropSortConfig(watch_dir=str(tmp_path), stability_wait_seconds=0.05)
    store = HistoryStore(db_path=tmp_path / "watch.db")
    org = Organizer(cfg, store)

    done = threading.Event()
    seen = []

    def on_org(rec):
        seen.append(rec)
        done.set()

    watcher = DownloadsWatcher(org, on_organized=on_org)
    watcher.start()
    try:
        pdf_file = tmp_path / "my_invoice.pdf"
        _make_sample_pdf(pdf_file, "Tax Invoice Amount Due Subtotal Payment Due")
        assert done.wait(timeout=5.0)
        assert len(seen) == 1
        assert seen[0].category == "PDFs"
        assert seen[0].subcategory == "Invoices & Receipts"
        assert (tmp_path / "PDFs" / "Invoices & Receipts" / "my_invoice.pdf").exists()
    finally:
        watcher.stop()
        store.close()


def test_pyside6_ui_offscreen_smoke(tmp_path: Path) -> None:
    os.environ["QT_QPA_PLATFORM"] = "offscreen"
    from PySide6.QtWidgets import QApplication

    from dropsort.ui.main_window import DropSortMainWindow
    from dropsort.ui.theme import get_palette

    # Verify OS-native palettes exist for macOS, Windows, and Linux in both themes
    for os_id in ("macos", "windows", "linux"):
        assert get_palette("light", os_id).name == "light"
        assert get_palette("dark", os_id).name == "dark"

    dl_dir = tmp_path / "Downloads"
    desk_dir = tmp_path / "Desktop"
    dl_dir.mkdir()
    desk_dir.mkdir()

    app = QApplication.instance() or QApplication([])
    cfg = DropSortConfig(
        watch_dirs=[str(dl_dir), str(desk_dir)],
        onboarding_completed=True,
        auto_watch=False,
        start_at_login=False,
        stability_wait_seconds=0,
    )
    store = HistoryStore(db_path=tmp_path / "ui_test.db")
    # Window construction can save settings; keep that off the real config file.
    _cfg_guard = patch.object(DropSortConfig, "config_path", return_value=tmp_path / "config.json")
    _cfg_guard.start()

    # Seed pending and organized items across multiple folders
    _make_sample_pdf(dl_dir / "flight_ticket.pdf", "Boarding Pass Flight Gate Departure")
    organized_img = desk_dir / "Images" / "photo.png"
    organized_img.parent.mkdir(parents=True, exist_ok=True)
    _make_png(organized_img)
    rec = store.record_move(
        filename="photo.png",
        original_path=desk_dir / "photo.png",
        dest_path=organized_img,
        category="Images",
        subcategory=None,
        method="extension",
        confidence=0.95,
        reason="Image extension (.png)",
        file_size=128,
        file_hash="abc",
        source_root=desk_dir,
    )

    win = DropSortMainWindow(cfg, store)
    win.progress_strip.update_progress("Scanning", 1, 2, "flight_ticket.pdf")
    assert not win.progress_strip.isHidden()
    win.progress_strip.finish()
    assert win.progress_strip.isHidden()

    # Switch through all 6 pages: Latest, Preview, History, Analytics, Rules, Settings
    for idx in range(6):
        win._switch_page(idx)

    # Test folder scope filtering on main screen
    win._select_folder_filter(str(dl_dir))
    assert len(store.get_latest(source_root=str(dl_dir), status="sorted")) == 0
    win._select_folder_filter(str(desk_dir))
    assert len(store.get_latest(source_root=str(desk_dir), status="sorted")) == 1
    win._select_folder_filter("All")

    # Test History status filter (Sorted vs Restored)
    store.mark_undone(rec.id)
    assert len(store.get_latest(status="restored")) == 1
    assert len(store.get_latest(status="all")) == 1
    win._select_history_status("restored")

    # Verify quick light/dark toggle and combo popup view stylesheet sync
    assert win.palette.name == "light"
    with patch.object(DropSortConfig, "config_path", return_value=tmp_path / "config.json"):
        win._toggle_theme_quick()
        assert win.palette.name == "dark"
        assert win.palette.bg_surface in win.theme_combo.view().styleSheet()
        win._toggle_theme_quick()
        assert win.palette.name == "light"
        assert win.palette.bg_surface in win.theme_combo.view().styleSheet()

    # Verify onboarding steps, startup splash widget, and confirmation dialog render cleanly
    from dropsort.ui.animations import StartupSplashView

    splash = StartupSplashView(win.palette)
    splash.start_sequence(duration_ms=50)
    splash.stop()
    win.onboarding_view.stack.setCurrentIndexAnimated(0)
    win.onboarding_view.stack.setCurrentIndexAnimated(1)
    win.onboarding_view.stack.setCurrentIndexAnimated(2)
    win.onboarding_view._populate_folder_rows([("Downloads", dl_dir, 1), ("Desktop", desk_dir, 0)])
    win.onboarding_view.stack.setCurrentIndexAnimated(3)

    import sys

    from PySide6.QtCore import Qt

    from dropsort.ui.dialogs import ConfirmDialog

    dlg = ConfirmDialog(
        parent=win,
        palette=win.palette,
        title="Organize 2 pending file(s)?",
        message="Files will be organized inside each watched folder.",
        confirm_text="Organize",
        detail_pill="Folders: Downloads, Desktop",
        tone="info",
    )
    assert bool(dlg.windowFlags() & Qt.WindowType.FramelessWindowHint)
    assert bool(dlg.windowFlags() & Qt.WindowType.NoDropShadowWindowHint)
    assert dlg.testAttribute(Qt.WidgetAttribute.WA_TranslucentBackground)
    with patch("dropsort.ui.dialogs.configure_macos_frameless_dialog", return_value=True) as mock_cfg:
        dlg.show()
        app.processEvents()
        if sys.platform == "darwin":
            mock_cfg.assert_called_once()
    dlg.accept()
    assert dlg.result() == dlg.DialogCode.Accepted

    win._quitting = True
    win.close()
    app.processEvents()
    _cfg_guard.stop()






def test_multi_folder_organizer(tmp_path: Path) -> None:
    dl_dir = tmp_path / "Downloads"
    desk_dir = tmp_path / "Desktop"
    dl_dir.mkdir()
    desk_dir.mkdir()

    cfg = DropSortConfig(
        watch_dirs=[str(dl_dir), str(desk_dir)],
        stability_wait_seconds=0,
    )
    store = HistoryStore(db_path=tmp_path / "multi.db")
    org = Organizer(cfg, store)

    (dl_dir / "song.mp3").write_bytes(b"audio")
    (desk_dir / "Screenshot 2026-12-13.png").write_bytes(b"png")

    plans = org.scan_plans()
    assert len(plans) == 2

    records = org.organize_all()
    assert len(records) == 2
    assert (dl_dir / "Music & Audio" / "Common audio" / "song.mp3").exists()
    assert (desk_dir / "Screenshots" / "Screenshot 2026-12-13.png").exists()
    store.close()


def test_macos_autostart_plist_generation(tmp_path: Path) -> None:
    from unittest.mock import MagicMock
    from dropsort.platform_utils import (
        ensure_autostart_registered,
        get_autostart_status,
        set_autostart,
    )

    mock_proc = MagicMock(returncode=0)
    fake_app = tmp_path / "DropSort.app"
    fake_app.mkdir()

    with patch("dropsort.platform_utils.get_os_name", return_value="macos"), patch(
        "dropsort.platform_utils.Path.home", return_value=tmp_path
    ), patch("dropsort.platform_utils.subprocess.run", return_value=mock_proc) as run_mock, patch(
        "dropsort.platform_utils._find_macos_app_bundle", return_value=fake_app
    ):
        active_before, _ = get_autostart_status()
        assert not active_before

        ok, _ = set_autostart(True)
        assert ok
        plist = tmp_path / "Library" / "LaunchAgents" / "com.dropsort.agent.plist"
        assert plist.exists()
        text = plist.read_text(encoding="utf-8")
        assert "<string>--tray</string>" in text
        assert "<key>WorkingDirectory</key>" in text
        assert "<key>LimitLoadToSessionType</key>" in text
        assert "<string>Aqua</string>" in text
        assert "<key>EnvironmentVariables</key>" in text
        assert str(fake_app) in text
        assert "<true/>" in text
        assert any("launchctl" in call.args[0] for call in run_mock.call_args_list)

        active_after, status_msg = get_autostart_status()
        assert active_after
        assert "LaunchAgent" in status_msg

        # Legacy outdated plist missing Aqua should be automatically repaired
        plist.write_text("<plist><dict><key>Label</key><string>com.dropsort.agent</string></dict></plist>", encoding="utf-8")
        needs_fix, _ = get_autostart_status()
        assert not needs_fix
        ensure_autostart_registered(True)
        repaired, _ = get_autostart_status()
        assert repaired

        ok_off, _ = set_autostart(False)
        assert ok_off
        assert not plist.exists()


def test_encrypted_corrupt_and_large_pdf_guards(tmp_path: Path) -> None:
    cfg = DropSortConfig(watch_dir=str(tmp_path), use_ocr_fallback=False)

    # 1. Encrypted PDF with matching filename keyword -> routes via filename safely
    enc_pdf = tmp_path / "encrypted_invoice.pdf"
    writer = PdfWriter()
    writer.add_blank_page(width=200, height=200)
    writer.encrypt("secret123")
    with enc_pdf.open("wb") as fh:
        writer.write(fh)
    res_enc = classify_pdf(enc_pdf, cfg.pdf_rules, use_ocr_fallback=False)
    assert res_enc.method == "encrypted"
    assert res_enc.subcategory == "Invoices & Receipts"

    # 2. Corrupted PDF -> falls back safely without crashing
    corrupt_pdf = tmp_path / "broken_file.pdf"
    corrupt_pdf.write_bytes(b"%PDF-broken-not-valid-content")
    res_cor = classify_pdf(corrupt_pdf, cfg.pdf_rules, fallback_folder="General", use_ocr_fallback=False)
    assert res_cor.method == "corrupt"
    assert res_cor.subcategory == "General"

    # 3. Large PDF guard (> max_pdf_bytes) -> skips parsing and routes via filename
    large_pdf = tmp_path / "user_manual_v2.pdf"
    _make_sample_pdf(large_pdf, "Arbitrary text")
    res_large = classify_pdf(
        large_pdf,
        cfg.pdf_rules,
        use_ocr_fallback=False,
        max_pdf_bytes=50,
    )
    assert res_large.method == "large-pdf"
    assert res_large.subcategory == "Manuals & Guides"


def test_file_lock_retry_and_backoff(tmp_path: Path) -> None:
    cfg = DropSortConfig(browser_link_hours=0, watch_dir=str(tmp_path), stability_wait_seconds=0)
    store = HistoryStore(db_path=tmp_path / "retry.db")
    org = Organizer(cfg, store)

    song = tmp_path / "locked_track.mp3"
    song.write_bytes(b"audio-bytes")

    real_replace = os.replace
    attempts = {"count": 0}

    def flaky_replace(src: str, dst: str) -> None:
        attempts["count"] += 1
        if attempts["count"] < 3:
            raise PermissionError("Simulated OS file lock")
        return real_replace(src, dst)

    with patch("dropsort.organizer.os.replace", side_effect=flaky_replace), patch("dropsort.organizer.time.sleep"):
        rec = org.organize_file(song, check_stability=False)

    assert attempts["count"] == 3
    assert rec is not None
    assert (tmp_path / "Music & Audio" / "Common audio" / "locked_track.mp3").exists()
    store.close()


def test_batch_undo_and_history_pruning(tmp_path: Path) -> None:
    dl_dir = tmp_path / "Downloads"
    desk_dir = tmp_path / "Desktop"
    dl_dir.mkdir()
    desk_dir.mkdir()

    cfg = DropSortConfig(watch_dirs=[str(dl_dir), str(desk_dir)], stability_wait_seconds=0)
    store = HistoryStore(db_path=tmp_path / "batch.db")
    org = Organizer(cfg, store)

    (dl_dir / "track1.mp3").write_bytes(b"a1")
    (dl_dir / "photo1.jpg").write_bytes(b"img1")
    (desk_dir / "Screenshot 2026-12-13.png").write_bytes(b"shot1")

    records = org.organize_all()
    assert len(records) == 3
    batch_ids = {r.batch_id for r in records}
    assert len(batch_ids) == 1 and "" not in batch_ids

    bid, batch_recs = store.get_last_undoable_batch()
    assert len(batch_recs) == 3
    assert bid == records[0].batch_id

    restored, failed, _ = org.undo_last_batch()
    assert restored == 3 and failed == 0
    assert (dl_dir / "track1.mp3").exists()
    assert (dl_dir / "photo1.jpg").exists()
    assert (desk_dir / "Screenshot 2026-12-13.png").exists()

    # After undoing batch, no active batch remains
    next_bid, next_recs = store.get_last_undoable_batch()
    assert next_bid == "" and next_recs == []

    # Prune keeps only requested count
    deleted = store.prune_old_history(keep_last=2)
    assert deleted == 1
    assert store.get_total_count(include_undone=True) == 2
    store.close()


def test_safe_desktop_documents_presets_and_ignore_patterns(tmp_path: Path) -> None:
    dl = tmp_path / "Downloads"
    desk = tmp_path / "Desktop"
    docs = tmp_path / "Documents"
    for d in (dl, desk, docs):
        d.mkdir()

    cfg = DropSortConfig(
        watch_dirs=[str(dl), str(desk), str(docs)],
        safe_desktop_documents_mode=True,
        ignore_filenames=["keep_me.png"],
        stability_wait_seconds=0,
    )

    # Code & docs on Desktop/Documents are preserved safely
    assert classify_file(desk / "my_script.py", cfg) is None if not (desk / "my_script.py").exists() else True
    (desk / "my_script.py").write_text("print(1)")
    (docs / "notes.docx").write_bytes(b"doc")
    (desk / "keep_me.png").write_bytes(b"png")
    (desk / "Screenshot 2026-12-13.png").write_bytes(b"shot")
    (dl / "app_helper.py").write_text("print(2)")

    assert classify_file(desk / "my_script.py", cfg) is None
    assert classify_file(docs / "notes.docx", cfg) is None
    assert classify_file(desk / "keep_me.png", cfg) is None
    assert classify_file(desk / "Screenshot 2026-12-13.png", cfg).category == "Screenshots"
    assert classify_file(dl / "app_helper.py", cfg).category == "Code & Data"


def test_smart_pdf_rename_and_reclassify_move(tmp_path: Path) -> None:
    cfg = DropSortConfig(
        watch_dir=str(tmp_path),
        smart_pdf_rename=True,
        use_ocr_fallback=False,
        stability_wait_seconds=0,
    )
    store = HistoryStore(db_path=tmp_path / "reclass.db")
    org = Organizer(cfg, store)

    messy_pdf = tmp_path / "document(14).pdf"
    _make_sample_pdf(messy_pdf, "Acme Cloud Invoice Bill To Customer Subtotal Amount Due")

    rec = org.organize_file(messy_pdf, check_stability=False)
    assert rec is not None
    assert rec.filename == "Acme_Cloud_Invoice_Bill_To_Customer_Subtotal_Amount.pdf"
    assert rec.subcategory == "Invoices & Receipts"
    assert Path(rec.dest_path).exists()

    # Reclassify to Finance & Tax
    ok, _ = org.reclassify_move(rec.id, "PDFs", "Finance & Tax")
    assert ok
    updated = store.get_record(rec.id)
    assert updated is not None
    assert updated.subcategory == "Finance & Tax"
    assert (tmp_path / "PDFs" / "Finance & Tax" / rec.filename).exists()
    store.close()


def test_phase1_to_3_ui_controls(tmp_path: Path) -> None:
    os.environ["QT_QPA_PLATFORM"] = "offscreen"
    from PySide6.QtWidgets import QApplication

    from dropsort.ui.main_window import DropSortMainWindow

    app = QApplication.instance() or QApplication([])
    dl = tmp_path / "Downloads"
    dl.mkdir()
    _make_sample_pdf(dl / "doc1.pdf", "Boarding Pass Flight Gate Departure")
    (dl / "song.mp3").write_bytes(b"audio")

    cfg = DropSortConfig(
        watch_dirs=[str(dl)],
        onboarding_completed=True,
        auto_watch=False,
        start_at_login=False,
        stability_wait_seconds=0,
    )
    store = HistoryStore(db_path=tmp_path / "ui_p13.db")
    win = DropSortMainWindow(cfg, store, skip_splash=True)

    # Preview checkboxes + select toggle + ignore
    plans = win.organizer.scan_plans()
    win._all_plans = plans
    win._render_dry_run_plans(plans)
    assert len(win._preview_rows) == 2
    win._toggle_select_all_preview()
    assert all(not r.is_checked() for r in win._preview_rows)
    win._toggle_select_all_preview()
    assert all(r.is_checked() for r in win._preview_rows)

    # Snooze status badge
    with patch.object(DropSortConfig, "config_path", return_value=tmp_path / "cfg.json"):
        win._snooze_watching(30 * 60)
        assert "30m left" in win.status_badge._text.text()
        win._resume_watching()
        assert win.status_badge._text.text() == "Auto-sort live"

    # Toast banner
    win._show_toast("Sorted 2 files", undo_cb=lambda: None)
    assert not win.toast.isHidden()

    # Collapsible sidebar + tooltips + refined geometry in both states
    with patch.object(DropSortConfig, "config_path", return_value=tmp_path / "cfg.json"):
        win.resize(1200, 800)  # regular breakpoint: sidebar stays expanded
        win.show()
        app.processEvents()
        assert win.sidebar.width() == 236
        assert win.profile_btn.objectName() == "SidebarProfileBtn"
        assert win.folders_card.objectName() == "SidebarFoldersCard"
        assert win.views_heading.text() == "MENU"
        assert win.div_folders.objectName() == "SidebarDivider"
        assert win._folder_icon_name("All", "All folders") == "layers"
        assert win._folder_icon_name("/tmp/Downloads", "Downloads") == "downloads"
        assert win._folder_icon_name("/tmp/Desktop", "Desktop") == "desktop"
        app.processEvents()
        initial_add_rect = win.side_add_btn.geometry()
        initial_prof_rect = win.profile_btn.geometry()
        assert initial_add_rect.height() == 24
        assert initial_prof_rect.height() == 40

        win._toggle_sidebar()
        app.processEvents()
        assert win._sidebar_collapsed is True
        assert win.sidebar.width() == 68
        assert win.nav_buttons[0].text() == ""
        assert win.nav_buttons[0].width() == 40
        assert not win.sidebar.isAncestorOf(win.fab_btn)
        assert win.fab_btn.width() >= 140
        assert "Latest" in win.nav_buttons[0].toolTip()
        collapsed_tiles = [
            win.sidebar_toggle_btn,
            *win.nav_buttons,
            win.side_add_btn,
            *(
                win.sidebar_folders_layout.itemAt(i).widget()
                for i in range(win.sidebar_folders_layout.count())
            ),
            win.profile_btn,
        ]
        for tile in collapsed_tiles:
            pos = tile.mapTo(win.sidebar, tile.rect().topLeft())
            assert pos.x() == 14
            assert tile.width() == 40
        assert "QPushButton#FolderNavBtn[collapsed=\"true\"]" in win.styleSheet()
        folder_collapsed_rule = win.styleSheet().split('QPushButton#FolderNavBtn[collapsed="true"]')[1].split("}")[0]
        assert "text-align: center;" in folder_collapsed_rule

        # Collapsed hover pill + Light/Dark theme adaptation
        from PySide6.QtCore import QEvent

        win.eventFilter(win.nav_buttons[0], QEvent(QEvent.Type.Enter))
        assert win.sidebar_hover_pill.isVisible()
        assert win.sidebar_hover_pill.text() == "Latest"
        assert win.palette.accent in win.sidebar_hover_pill.styleSheet()

        win._toggle_theme_quick()
        assert win.palette.name == "dark"
        assert win.palette.bg_surface in win.styleSheet()
        assert win.palette.accent in win.sidebar_hover_pill.styleSheet()
        win._toggle_theme_quick()
        assert win.palette.name == "light"
        assert "#FFFFFF" in win.styleSheet()

        win.eventFilter(win.nav_buttons[0], QEvent(QEvent.Type.Leave))
        assert not win.sidebar_hover_pill.isVisible()

        win._toggle_sidebar()
        app.processEvents()
        assert win._sidebar_collapsed is False
        assert win.sidebar.width() == 236
        assert win.nav_buttons[0].text().strip() == "Latest"
        assert win.side_add_btn.geometry() == initial_add_rect
        assert win.profile_btn.geometry() == initial_prof_rect

    win._quitting = True
    win.close()
    app.processEvents()






def test_custom_keyword_rules_and_learning(tmp_path: Path) -> None:
    from dropsort.classifier import classify_file, suggest_keyword_from_filename

    assert suggest_keyword_from_filename("document_acme_recording_01.mp4") == "acme"
    assert suggest_keyword_from_filename("IMG_20261213.png") is None

    dl = tmp_path / "Downloads"
    dl.mkdir()
    sample = dl / "zoom_standup_clip.dat"
    sample.write_bytes(b"video-data")

    cfg = DropSortConfig(
        watch_dirs=[str(dl)],
        custom_keyword_rules={"Videos": ["zoom", "standup"]},
    )
    res = classify_file(sample, cfg)
    assert res is not None
    assert res.category == "Videos"
    assert res.method == "custom-keyword"


def test_latest_smart_folder_generation(tmp_path: Path) -> None:
    from dropsort.platform_utils import create_latest_smart_folder

    dl = tmp_path / "Downloads"
    dl.mkdir()
    (dl / "Images").mkdir()
    (dl / "Images" / "photo.png").write_bytes(b"png")

    with patch("dropsort.platform_utils.get_os_name", return_value="macos"):
        ok, path_str = create_latest_smart_folder([dl], target_dir=tmp_path)
        assert ok
        saved = Path(path_str)
        assert saved.name == "DropSort Latest.savedSearch"
        assert "FXScopeArrayOfPaths" in saved.read_text(encoding="utf-8")

    with patch("dropsort.platform_utils.get_os_name", return_value="windows"):
        ok, path_str = create_latest_smart_folder([dl], target_dir=tmp_path)
        assert ok
        saved = Path(path_str)
        assert saved.name == "DropSort Latest.search-ms"
        assert "persistedQuery" in saved.read_text(encoding="utf-8")

    with patch("dropsort.platform_utils.get_os_name", return_value="linux"):
        ok, path_str = create_latest_smart_folder([dl], target_dir=tmp_path)
        assert ok
        smart_dir = Path(path_str)
        assert smart_dir.name == "_DropSort Latest"
        links = list(smart_dir.iterdir())
        assert len(links) == 1 and links[0].is_symlink()


def test_old_installer_cleanup_to_trash(tmp_path: Path) -> None:
    import time
    from unittest.mock import MagicMock

    dl = tmp_path / "Downloads"
    tools = dl / "Tools & Installers"
    tools.mkdir(parents=True)

    old_pkg = tools / "old_app_1.0.dmg"
    new_pkg = tools / "fresh_app_2.0.dmg"
    old_pkg.write_bytes(b"old")
    new_pkg.write_bytes(b"new")

    old_time = time.time() - (45 * 86400)
    os.utime(old_pkg, (old_time, old_time))

    cfg = DropSortConfig(watch_dirs=[str(dl)], stability_wait_seconds=0)
    store = HistoryStore(db_path=tmp_path / "cleanup.db")
    org = Organizer(cfg, store)

    with patch("dropsort.platform_utils.get_os_name", return_value="macos"), patch(
        "dropsort.platform_utils.Path.home", return_value=tmp_path
    ), patch(
        "dropsort.platform_utils.subprocess.run",
        return_value=MagicMock(returncode=1, stderr=""),
    ):
        trashed, errs = org.cleanup_old_installers(max_age_days=30)

    assert trashed == 1
    assert not errs
    assert not old_pkg.exists()
    assert new_pkg.exists()
    assert (tmp_path / ".Trash" / "old_app_1.0.dmg").exists()
    store.close()


def test_ui_autosave_rule_learning_and_quicklook(tmp_path: Path) -> None:
    os.environ["QT_QPA_PLATFORM"] = "offscreen"
    from PySide6.QtWidgets import QApplication

    from dropsort.ui.main_window import DropSortMainWindow

    app = QApplication.instance() or QApplication([])
    dl = tmp_path / "Downloads"
    dl.mkdir()
    _make_sample_pdf(dl / "vendor_acme_statement.pdf", "Unclassified vendor statement text")

    cfg_file = tmp_path / "config.json"
    cfg = DropSortConfig(
        watch_dirs=[str(dl)],
        onboarding_completed=True,
        auto_watch=False,
        start_at_login=False,
        use_ocr_fallback=False,
        stability_wait_seconds=0,
    )
    store = HistoryStore(db_path=tmp_path / "ui_features.db")
    with patch.object(DropSortConfig, "config_path", return_value=cfg_file):
        win = DropSortMainWindow(cfg, store, skip_splash=True)
        rec = win.organizer.organize_file(dl / "vendor_acme_statement.pdf", check_stability=False)
        assert rec is not None
        win._refresh_latest()

        # 1. Auto-save settings on user toggle click
        from PySide6.QtCore import QEvent, QPointF, Qt
        from PySide6.QtGui import QMouseEvent

        initial_safe = win.config.safe_desktop_documents_mode
        click_evt = QMouseEvent(
            QEvent.Type.MouseButtonRelease,
            QPointF(10, 10),
            QPointF(10, 10),
            Qt.MouseButton.LeftButton,
            Qt.MouseButton.NoButton,
            Qt.KeyboardModifier.NoModifier,
        )
        win.sw_safe_mode.mouseReleaseEvent(click_evt)
        assert cfg_file.exists()
        reloaded = DropSortConfig.load(cfg_file)
        assert reloaded.safe_desktop_documents_mode == (not initial_safe)

        # 2. Rule learning toast on Move to...
        win._reclassify_record(rec.id, "PDFs", "Invoices & Receipts")
        assert not win.toast.isHidden()
        assert "Remember 'vendor'" in win.toast._undo_btn.text()
        win.toast._on_undo()
        assert "vendor" in win.config.pdf_rules["Invoices & Receipts"]

        # 3. Custom rules editor mode
        win._switch_rule_mode("custom")
        assert win._rule_mode == "custom"
        win.new_cat_input.setText("Videos")
        win._add_rule_category()
        win.rule_keywords_input.setPlainText("zoom, obs")
        win._save_rule_keywords()
        assert win.config.custom_keyword_rules["Videos"] == ["zoom", "obs"]

        # 4. Quick Look preview trigger & Smart Folder button
        with patch("dropsort.ui.main_window.preview_file", return_value=True) as mock_preview:
            win._preview_selected_latest()
            mock_preview.assert_called_once()

        with patch("dropsort.ui.main_window.reveal_in_file_manager", return_value=True) as mock_rev:
            win._create_smart_folder()
            mock_rev.assert_called_once()
            assert (dl / "DropSort Latest.savedSearch").exists() or (dl / "DropSort Latest.search-ms").exists() or (dl / "_DropSort Latest").exists()

        win._quitting = True
        win.close()
        app.processEvents()


def test_packaging_and_ci_files_valid() -> None:
    import ast

    repo_root = Path(__file__).resolve().parent.parent
    spec_path = repo_root / "packaging" / "dropsort.spec"
    ci_path = repo_root / ".github" / "workflows" / "ci.yml"
    assert spec_path.exists()
    assert ci_path.exists()
    ast.parse(spec_path.read_text(encoding="utf-8"))
    ci_text = ci_path.read_text(encoding="utf-8")
    assert "pytest -v" in ci_text
    assert "pyinstaller packaging/dropsort.spec" in ci_text

    # macOS 11+ universal bundle & launcher sanity checks
    import plistlib
    import subprocess
    import sys

    c_launcher = repo_root / "launchers" / "macos_launcher.c"
    cmd_launcher = repo_root / "Launch DropSort.command"
    info_plist = repo_root / "DropSort.app" / "Contents" / "Info.plist"
    app_exe = repo_root / "DropSort.app" / "Contents" / "MacOS" / "DropSort"
    assert c_launcher.exists()
    assert cmd_launcher.exists()
    assert info_plist.exists()
    assert app_exe.exists()

    plist_data = plistlib.loads(info_plist.read_bytes())
    assert plist_data.get("LSMinimumSystemVersion") == "11.0"
    assert plist_data.get("NSDownloadsFolderUsageDescription")

    cmd_text = cmd_launcher.read_text(encoding="utf-8")
    assert "com.apple.quarantine" in cmd_text
    assert "xcode-select" in cmd_text
    assert "dropsort.installer" in cmd_text
    bat_text = (repo_root / "Setup DropSort.bat").read_text(encoding="utf-8")
    assert "dropsort.installer" in bat_text
    linux_text = (repo_root / "install_linux.sh").read_text(encoding="utf-8")
    assert "dropsort.installer" in linux_text
    inst_text = (repo_root / "dropsort" / "installer.py").read_text(encoding="utf-8")
    assert "Privacy & Local Data Consent" in inst_text
    assert "llama3.2:1b" in inst_text
    assert "llama3.2" in inst_text

    if sys.platform == "darwin":
        syntax = subprocess.run(["bash", "-n", str(cmd_launcher)], capture_output=True, text=True, check=False)
        assert syntax.returncode == 0, syntax.stderr
        file_out = subprocess.run(["file", str(app_exe)], capture_output=True, text=True, check=False)
        assert "x86_64" in file_out.stdout and "arm64" in file_out.stdout, file_out.stdout
        otool_out = subprocess.run(["otool", "-l", str(app_exe)], capture_output=True, text=True, check=False)
        assert "minos 11.0" in otool_out.stdout
        assert "minos 27" not in otool_out.stdout


def test_macos_native_seamless_integration(tmp_path: Path) -> None:
    import sys

    os.environ["QT_QPA_PLATFORM"] = "offscreen"
    from PySide6.QtWidgets import QApplication

    from dropsort.ui.macos_native import (
        apply_native_macos_window,
        set_macos_process_name,
        sync_macos_appearance,
    )
    from dropsort.ui.main_window import DropSortMainWindow
    from dropsort.ui.theme import get_palette

    mac_light = get_palette("light", os_name="macos")
    mac_dark = get_palette("dark", os_name="macos")
    assert ".AppleSystemUIFont" in mac_light.font_family
    assert mac_light.bg_surface_alt == "#F5F5F7"
    assert ".AppleSystemUIFont" in mac_dark.font_family

    # Safe no-op in offscreen mode
    assert apply_native_macos_window(0, dark_mode=False) is False
    assert sync_macos_appearance(0, dark_mode=True) is False
    assert set_macos_process_name("DropSort") in (True, False)

    # On macOS, verify Objective-C runtime classes/selectors resolve cleanly
    if sys.platform == "darwin":
        import dropsort.ui.macos_native as mn

        mn._OBJC_LIB = None
        with patch.dict(os.environ, {"QT_QPA_PLATFORM": "cocoa"}):
            lib = mn._load_objc()
            assert lib is not None
            assert lib.objc_getClass(b"NSAppearance")
            assert lib.objc_getClass(b"NSProcessInfo")
            assert lib.sel_registerName(b"setTitlebarAppearsTransparent:")
            assert mn.set_macos_process_name("DropSort") is True
        mn._OBJC_LIB = None

    app = QApplication.instance() or QApplication([])
    dl = tmp_path / "Downloads"
    dl.mkdir()
    cfg = DropSortConfig(
        watch_dirs=[str(dl)],
        onboarding_completed=True,
        auto_watch=False,
        start_at_login=False,
        stability_wait_seconds=0,
    )
    store = HistoryStore(db_path=tmp_path / "mac_native.db")
    with patch("dropsort.ui.main_window.get_os_name", return_value="macos"):
        win = DropSortMainWindow(cfg, store, skip_splash=True)
        menu_titles = [a.text() for a in win.menuBar().actions()]
        assert menu_titles == ["DropSort", "File", "Edit", "View", "Window"]
        assert win.sidebar_body.layout().contentsMargins().top() == 42

        win._quitting = True
        win.close()
        app.processEvents()


def test_virtualized_list_views_and_delegate_actions(tmp_path: Path) -> None:
    os.environ["QT_QPA_PLATFORM"] = "offscreen"
    from PySide6.QtCore import QEvent, QPointF, QRect, Qt
    from PySide6.QtGui import QMouseEvent, QPixmap
    from PySide6.QtWidgets import QApplication, QStyleOptionViewItem

    from dropsort.ui.main_window import DropSortMainWindow

    app = QApplication.instance() or QApplication([])
    dl = tmp_path / "Downloads"
    dl.mkdir()
    (dl / "Images").mkdir()
    for i in range(60):
        (dl / "Images" / f"img_{i}.png").write_bytes(b"img")

    cfg = DropSortConfig(
        watch_dirs=[str(dl)],
        onboarding_completed=True,
        auto_watch=False,
        start_at_login=False,
        stability_wait_seconds=0,
    )
    store = HistoryStore(db_path=tmp_path / "virt.db")
    for i in range(60):
        store.record_move(
            f"img_{i}.png",
            dl / f"img_{i}.png",
            dl / "Images" / f"img_{i}.png",
            "Images",
            None,
            "extension",
            0.95,
            "Image (.png)",
            512,
            f"hash_{i}",
            dl,
            batch_id="b_virt",
        )

    with patch.object(DropSortConfig, "config_path", return_value=tmp_path / "cfg.json"):
        win = DropSortMainWindow(cfg, store, skip_splash=True)
        win.resize(1020, 680)
        win._refresh_latest()
        win._refresh_history()
        app.processEvents()

        # 1. Virtualized Latest & History populate without per-row QWidgets
        assert win.latest_list_view.model_ref.rowCount() == 60
        assert win.history_list_view.model_ref.rowCount() == 62  # day header + batch header + 60 records
        assert len(win.latest_list_view.viewport().children()) == 0

        # 2. Delegate painting + hit-testing on Latest
        idx0 = win.latest_list_view.model_ref.index(0, 0)
        row_rect = QRect(0, 0, 760, 58)
        entry0 = idx0.data(Qt.ItemDataRole.UserRole)
        rects = win.latest_list_view.delegate_ref._layout_rects(row_rect, entry0, win.font())
        hit_act, _, _ = win.latest_list_view.delegate_ref.hit_test(row_rect, idx0, rects["dest"].center())
        assert hit_act == "move_menu"
        hit_undo, _, _ = win.latest_list_view.delegate_ref.hit_test(row_rect, idx0, rects["undo"].center())
        assert hit_undo == "undo"

        # Verify paint() completes cleanly on Latest & History
        pm = QPixmap(760, 58)
        from PySide6.QtGui import QPainter

        painter = QPainter(pm)
        opt = QStyleOptionViewItem()
        opt.rect = row_rect
        opt.font = win.font()
        win.latest_list_view.delegate_ref.paint(painter, opt, idx0)
        painter.end()

        # 3. Preview click-to-toggle + click Ignore via real viewport hit-test
        (dl / "pending_track.mp3").write_bytes(b"mp3")
        plans = win.organizer.scan_plans()
        win._all_plans = plans
        win._render_dry_run_plans(plans)
        app.processEvents()
        assert win.preview_list_view.model_ref.rowCount() == 1
        assert win._preview_rows[0].is_checked() is True
        win.preview_list_view.model_ref.toggle(0)
        assert win._preview_rows[0].is_checked() is False

        # 4. Theme toggle re-themes delegates in place cleanly
        win._toggle_theme_quick()
        assert win.latest_list_view.delegate_ref.palette.name == "dark"
        assert win.history_list_view.delegate_ref.palette.name == "dark"

        # 5. Quick click-undo via History hit-test rect
        h_idx = win.history_list_view.model_ref.index(1, 0)  # BatchGroupHeader row
        h_rect = QRect(0, 0, 760, 40)
        h_act, h_br, _ = win.history_list_view.delegate_ref.hit_test(h_rect, h_idx, QRect(h_rect).center())
        assert h_act == ""
        h_act2, _, _ = win.history_list_view.delegate_ref.hit_test(h_rect, h_idx, h_br.center() if h_br.isValid() else QPointF(700, 20).toPoint())
        # Verify batch undo hit rect directly
        br = win.history_list_view.delegate_ref._batch_btn_rect(h_rect)
        h_act3, _, _ = win.history_list_view.delegate_ref.hit_test(h_rect, h_idx, br.center())
        assert h_act3 == "undo_batch"

        win._quitting = True
        win.close()
        app.processEvents()


def test_analytics_ask_before_trash_and_full_customization(tmp_path: Path) -> None:
    import time
    from unittest.mock import MagicMock

    os.environ["QT_QPA_PLATFORM"] = "offscreen"
    from PySide6.QtWidgets import QApplication

    from dropsort.ui.main_window import DropSortMainWindow

    app = QApplication.instance() or QApplication([])
    dl = tmp_path / "Downloads"
    tools = dl / "Tools & Installers"
    tools.mkdir(parents=True)

    old_installer = tools / "legacy_setup.dmg"
    old_installer.write_bytes(b"dmg-payload-12345")
    old_ts = time.time() - (40 * 86400)
    os.utime(old_installer, (old_ts, old_ts))

    (dl / "photo.png").write_bytes(b"png-bytes")
    _make_sample_pdf(dl / "invoice_acme.pdf", "Invoice Number 42 Total Due")

    cfg_file = tmp_path / "cfg.json"
    cfg = DropSortConfig(
        watch_dirs=[str(dl)],
        onboarding_completed=True,
        auto_watch=False,
        start_at_login=False,
        auto_clean_installers_days=30,
        use_ocr_fallback=False,
        stability_wait_seconds=0,
    )
    store = HistoryStore(db_path=tmp_path / "analytics.db")
    with patch.object(DropSortConfig, "config_path", return_value=cfg_file):
        win = DropSortMainWindow(cfg, store, skip_splash=True)
        records = win.organizer.organize_all()
        assert len(records) == 2

        # 1. Analytics summary accuracy & UI update
        summary = store.get_analytics_summary(days=14)
        assert summary["total_sorted"] == 2
        assert int(summary["total_bytes"]) > 0
        assert len(summary["daily_series"]) == 14
        assert any(cat == "PDFs" for cat, _, _ in summary["by_category"])

        win._switch_page(3)  # Analytics page
        assert win.analytics_page.kpi_total.count_lbl._value == 2
        assert "0 restored" in win.analytics_page.kpi_total.sub_lbl.text()
        assert win.analytics_page.kpi_top.count_lbl.text() in ("Images", "PDFs")
        assert not win.analytics_page.kpi_total._icon_badge.pixmap().isNull()
        assert not win.analytics_page.kpi_total.trend_pill.isHidden()
        assert "▲" in win.analytics_page.kpi_total.trend_pill.text()
        assert "#DCFCE7" in win.analytics_page.kpi_total.trend_pill.styleSheet()
        assert win.analytics_page.kpi_total._doc_count == 2
        assert win.analytics_page.kpi_total.height() == 156
        assert not win.analytics_page.kpi_total.grab().isNull()

        win.tile_pending.set_trend("▼ 1.8%", "down")
        assert "#FEE2E2" in win.tile_pending.trend_pill.styleSheet()
        win._toggle_theme_quick()
        assert "#1C2029" in win.analytics_page.kpi_total.styleSheet()
        assert "#3A181D" in win.tile_pending.trend_pill.styleSheet()
        win._toggle_theme_quick()

        # 2. Never delete without user permission: declining keeps old installer intact
        with patch("dropsort.ui.main_window.ConfirmDialog.ask", return_value=False) as mock_ask:
            win._run_auto_installer_cleanup()
            mock_ask.assert_called_once()
        assert old_installer.exists()

        # 3. Confirming moves old installer ONLY to OS Trash (never permanent unlink)
        with patch("dropsort.ui.main_window.ConfirmDialog.ask", return_value=True), patch(
            "dropsort.platform_utils.get_os_name", return_value="macos"
        ), patch("dropsort.platform_utils.Path.home", return_value=tmp_path), patch(
            "dropsort.platform_utils.subprocess.run",
            return_value=MagicMock(returncode=1, stderr=""),
        ):
            win._clean_installers_now()
        assert not old_installer.exists()
        assert (tmp_path / ".Trash" / "legacy_setup.dmg").exists()

        # 4. Trash organized record also requires confirmation and sends to Trash
        img_rec = next(r for r in records if r.category == "Images")
        with patch("dropsort.ui.main_window.ConfirmDialog.ask", return_value=False):
            win._trash_organized_record(img_rec.id)
        assert Path(img_rec.dest_path).exists()

        with patch("dropsort.ui.main_window.ConfirmDialog.ask", return_value=True), patch(
            "dropsort.platform_utils.get_os_name", return_value="macos"
        ), patch("dropsort.platform_utils.Path.home", return_value=tmp_path), patch(
            "dropsort.platform_utils.subprocess.run",
            return_value=MagicMock(returncode=1, stderr=""),
        ):
            win._trash_organized_record(img_rec.id)
        assert not Path(img_rec.dest_path).exists()
        assert (tmp_path / ".Trash" / img_rec.filename).exists()

        # 5. Customizable file extensions mode & destination folder names
        win._switch_page(4)  # Rules
        win._switch_rule_mode("extensions")
        win.new_cat_input.setText("3D Models")
        win._add_rule_category()
        win.rule_keywords_input.setPlainText("stl, .obj")
        win._save_rule_keywords()
        assert win.config.category_extensions["3D Models"] == [".stl", ".obj"]

        win.screenshots_dir_input.setText("Captures")
        win.other_dir_input.setText("Misc")
        win._save_settings("Saved custom folders")
        assert win.config.screenshots_folder == "Captures"
        assert win.config.other_folder == "Misc"

        win._quitting = True
        win.close()
        app.processEvents()


def test_cartoon_avatars_and_profile_onboarding(tmp_path: Path) -> None:
    os.environ["QT_QPA_PLATFORM"] = "offscreen"
    from PySide6.QtWidgets import QApplication

    from dropsort.ui.avatars import AVATAR_SPECS, render_cartoon_avatar
    from dropsort.ui.main_window import DropSortMainWindow

    app = QApplication.instance() or QApplication([])

    # All 8 cartoon avatars render crisp non-null pixmaps across normal/happy/sad moods
    assert len(AVATAR_SPECS) == 8
    for aid, _, _ in AVATAR_SPECS:
        for mood in ("normal", "happy", "sad"):
            pm = render_cartoon_avatar(aid, size=64, mood=mood)
            assert not pm.isNull()

    dl = tmp_path / "Downloads"
    dl.mkdir()
    cfg_file = tmp_path / "cfg.json"
    cfg = DropSortConfig(
        watch_dirs=[str(dl)],
        onboarding_completed=False,
        auto_watch=False,
        start_at_login=False,
        stability_wait_seconds=0,
    )
    store = HistoryStore(db_path=tmp_path / "profile.db")
    with patch.object(DropSortConfig, "config_path", return_value=cfg_file):
        win = DropSortMainWindow(cfg, store, skip_splash=True)
        # Privacy disclaimer & explicit local consent gate before proceeding
        assert not win.onboarding_view.privacy_consent_chk.isChecked()
        assert not win.onboarding_view.get_started_btn.isEnabled()
        assert not win.onboarding_view.skip_btn.isEnabled()
        win.onboarding_view._on_get_started()
        assert win.onboarding_view.stack.currentIndex() == 0
        win.onboarding_view._on_skip_setup()
        assert win.config.onboarding_completed is False

        win.onboarding_view.privacy_consent_chk.setChecked(True)
        win.onboarding_view._on_consent_toggled(True)
        assert win.onboarding_view.get_started_btn.isEnabled()
        assert win.onboarding_view.skip_btn.isEnabled()
        assert win.config.privacy_consent_accepted is True

        # Clicking Get Started opens the Profile step (index 1)
        win.onboarding_view._on_get_started()
        assert win.onboarding_view.stack.currentIndex() == 1

        # Pick cartoon avatar and type name
        win.onboarding_view._select_avatar("panda")
        win.onboarding_view.name_input.setText("Amit")
        with patch.object(win.onboarding_view, "_start_folder_probe"):
            win.onboarding_view._on_profile_continue()

        assert win.config.user_name == "Amit"
        assert win.config.user_avatar == "panda"
        assert "Amit" in win.profile_btn.text()
        assert "Welcome back, Amit" in win._latest_subtitle()

        # Edit cartoon avatar directly from Settings
        win._set_profile_avatar("robot")
        reloaded = DropSortConfig.load(cfg_file)
        assert reloaded.user_avatar == "robot"
        assert reloaded.user_name == "Amit"

        win._quitting = True
        win.close()
        app.processEvents()


def test_bottom_right_avatar_popup_happy_sad_and_autoclose(tmp_path: Path) -> None:
    os.environ["QT_QPA_PLATFORM"] = "offscreen"
    from PySide6.QtWidgets import QApplication

    from dropsort.ui.main_window import DropSortMainWindow

    app = QApplication.instance() or QApplication([])
    dl = tmp_path / "Downloads"
    dl.mkdir()
    (dl / "photo.png").write_bytes(b"png")

    cfg = DropSortConfig(
        watch_dirs=[str(dl)],
        onboarding_completed=True,
        user_name="Amit",
        user_avatar="fox",
        show_popup_widget=True,
        auto_watch=False,
        start_at_login=False,
        stability_wait_seconds=0,
    )
    store = HistoryStore(db_path=tmp_path / "popup.db")
    win = DropSortMainWindow(cfg, store, skip_splash=True)

    # Desk avatar button exists cleanly on main workspace header
    assert not win.desk_avatar_btn.icon().isNull()

    # Happy popup on successful organize
    records = win.organizer.organize_all()
    win._on_organize_finished(records)
    assert win.popup_widget.isVisible()
    assert win.popup_widget.mood_avatar._mood == "happy"
    assert "Happy" in win.popup_widget.mood_badge.text()
    assert "Amit" in win.popup_widget.title_lbl.text()
    _bk_ok, flap_ok, _ = win.popup_widget.card.folder_palette_for()
    assert flap_ok.green() > flap_ok.red()

    # Verify popup is positioned in bottom-right of screen available geometry
    avail = app.primaryScreen().availableGeometry()
    assert win.popup_widget.x() + win.popup_widget.width() <= avail.right() + 5
    assert win.popup_widget.y() >= avail.height() // 2

    # Render card + particles cleanly and verify hover pause + resume + editorial pill UI
    assert win.popup_widget.close_btn.width() == 32
    assert "→" in win.popup_widget.open_btn.text()
    assert win.popup_widget.grab().width() > 0
    win.popup_widget.enterEvent(None)
    assert win.popup_widget.timer_state_lbl.text() == "Paused"
    win.popup_widget.leaveEvent(None)
    assert win.popup_widget.timer_state_lbl.text() == ""

    # Dark theme card styling renders cleanly
    with patch.object(DropSortConfig, "config_path", return_value=tmp_path / "pop_dark.json"):
        win._toggle_theme_quick()
    assert "#F9FAFB" in win.popup_widget.title_lbl.styleSheet()
    assert win.popup_widget.grab().width() > 0

    # Sad popup when organizer records failure
    win.organizer.last_errors = ["locked.pdf: Permission denied"]
    win._on_organize_finished([])
    assert win.popup_widget.isVisible()
    assert win.popup_widget.mood_avatar._mood == "sad"
    assert "Sad" in win.popup_widget.mood_badge.text()
    assert "locked.pdf" in win.popup_widget.body_lbl.text()
    _bk_err, flap_err, _ = win.popup_widget.card.folder_palette_for()
    assert flap_err.red() > flap_err.green()
    assert win.popup_widget.grab().width() > 0

    # Auto-close timer completes and hides popup cleanly
    win.popup_widget._finish_dismiss()
    assert not win.popup_widget.isVisible()

    win._quitting = True
    win.close()
    app.processEvents()






def test_auto_organize_live_stage_notifications(tmp_path: Path) -> None:
    os.environ["QT_QPA_PLATFORM"] = "offscreen"
    from PySide6.QtWidgets import QApplication

    from dropsort.ui.main_window import DropSortMainWindow

    app = QApplication.instance() or QApplication([])
    dl = tmp_path / "Downloads"
    dl.mkdir()
    sample = dl / "song.mp3"
    sample.write_bytes(b"mp3-bytes")

    cfg = DropSortConfig(
        watch_dirs=[str(dl)],
        onboarding_completed=True,
        user_name="Amit",
        user_avatar="panda",
        show_popup_widget=True,
        auto_watch=False,
        start_at_login=False,
        stability_wait_seconds=0,
    )
    store = HistoryStore(db_path=tmp_path / "stages.db")
    win = DropSortMainWindow(cfg, store, skip_splash=True)

    seen_stages = []
    rec = win.organizer.organize_file(
        sample,
        check_stability=False,
        stage_cb=lambda st, detail: (seen_stages.append(st), win._on_organize_stage(st, detail)),
    )
    assert rec is not None
    assert seen_stages == ["starting", "analyzing", "organizing", "cleaning"]
    assert win.popup_widget.isVisible()
    assert win.popup_widget.mood_badge.text() == "Cleaning up…"

    # Simulate _on_file_organized finalizing into Happy auto-closing state
    win._on_file_organized(rec)
    assert win.popup_widget.isVisible()
    assert win.popup_widget.mood_badge.text() == "Happy • Organized"
    assert win.popup_widget._persistent is False

    # Ignorable file (.crdownload) must NOT trigger stage popups
    ign_stages = []
    partial = dl / "movie.crdownload"
    partial.write_bytes(b"part")
    assert win.organizer.organize_file(partial, check_stability=False, stage_cb=lambda s, _: ign_stages.append(s)) is None
    assert ign_stages == []

    win._quitting = True
    win.close()
    app.processEvents()






def test_chrome_download_on_modified_and_popup_overlay_flags(tmp_path: Path) -> None:
    import sys

    from PySide6.QtCore import Qt
    from PySide6.QtWidgets import QApplication
    from watchdog.events import FileModifiedEvent

    from dropsort.ui.popup_widget import AvatarNotificationWidget
    from dropsort.ui.theme import get_palette
    from dropsort.watcher import _DownloadsEventHandler

    os.environ["QT_QPA_PLATFORM"] = "offscreen"
    _ = QApplication.instance() or QApplication([])

    dl = tmp_path / "Downloads"
    dl.mkdir()
    enqueued = []
    handler = _DownloadsEventHandler([dl], [".crdownload", ".part"], lambda p: enqueued.append(p))

    # .crdownload chunks ignored cleanly without polluting queue
    handler.on_modified(FileModifiedEvent(str(dl / "Unconfirmed 1.crdownload")))
    assert enqueued == []

    # Final file modified/renamed in Chrome triggers enqueue via on_modified too
    final_file = dl / "report_2026.pdf"
    final_file.write_bytes(b"pdf")
    handler.on_modified(FileModifiedEvent(str(final_file)))
    assert enqueued == [final_file]

    # Popup must NOT use Tool (which hides when Chrome is active) or WindowDoesNotAcceptFocus (which blocks clicks on macOS)
    popup = AvatarNotificationWidget(get_palette("light"))
    flags = popup.windowFlags()
    assert not bool(flags & Qt.WindowType.Tool) or bool(flags & Qt.WindowType.Window)
    assert (flags & Qt.WindowType.WindowType_Mask) == Qt.WindowType.Window
    assert bool(flags & Qt.WindowType.WindowStaysOnTopHint)
    assert bool(flags & Qt.WindowType.NoDropShadowWindowHint)
    assert popup.testAttribute(Qt.WidgetAttribute.WA_ShowWithoutActivating)
    assert not bool(flags & Qt.WindowType.WindowDoesNotAcceptFocus)
    popup.shutdown()

    if sys.platform == "darwin":
        import dropsort.ui.macos_native as mn

        mn._OBJC_LIB = None
        with patch.dict(os.environ, {"QT_QPA_PLATFORM": "cocoa"}):
            lib = mn._load_objc()
            assert lib is not None
            assert lib.sel_registerName(b"setHidesOnDeactivate:")
            assert lib.sel_registerName(b"setIgnoresMouseEvents:")
            assert lib.sel_registerName(b"setCollectionBehavior:")
            assert lib.sel_registerName(b"activateWithOptions:")
        mn._OBJC_LIB = None

    # Clicking Undo & Open DropSort on popup fires callbacks and suppresses immediate re-sort
    from dropsort.ui.main_window import DropSortMainWindow

    dl2 = tmp_path / "DlPopupActions"
    dl2.mkdir()
    sample = dl2 / "track.mp3"
    sample.write_bytes(b"mp3")
    cfg = DropSortConfig(browser_link_hours=0, 
        watch_dirs=[str(dl2)],
        onboarding_completed=True,
        auto_watch=False,
        start_at_login=False,
        stability_wait_seconds=0,
        show_popup_widget=True,
    )
    store = HistoryStore(db_path=tmp_path / "popup_actions.db")
    win = DropSortMainWindow(cfg, store, skip_splash=True)
    rec = win.organizer.organize_file(sample, check_stability=False)
    assert rec is not None
    win._on_file_organized(rec)
    assert not sample.exists()
    assert not win.popup_widget.action_btn.isHidden()

    # Click Undo on notification popup
    win.popup_widget.action_btn.click()
    assert sample.exists()
    # Watcher must skip restored file during cooldown so it doesn't get immediately re-sorted
    win.watcher._enqueue(sample)
    assert str(sample) not in win.watcher._pending

    # Click Open DropSort on notification popup
    win.hide()
    with patch.object(win, "_show_window") as show_mock:
        win.popup_widget.open_btn.click()
        show_mock.assert_called_once()

    win._quitting = True
    win.close()


def test_drag_and_drop_sorting_and_undo(tmp_path: Path) -> None:
    dl = tmp_path / "Downloads"
    dl.mkdir()
    outside_dir = tmp_path / "Staging"
    outside_dir.mkdir()
    drop_img = outside_dir / "photo.png"
    drop_img.write_bytes(b"png")

    drop_folder = tmp_path / "MessyFolder"
    drop_folder.mkdir()
    drop_song = drop_folder / "beat.mp3"
    drop_song.write_bytes(b"mp3")

    cfg = DropSortConfig(watch_dirs=[str(dl)], use_ocr_fallback=False, stability_wait_seconds=0)
    store = HistoryStore(db_path=tmp_path / "drop.db")
    org = Organizer(cfg, store)

    records = org.organize_dropped_paths([drop_img, drop_folder])
    assert len(records) == 2
    assert (dl / "Images" / "Common images" / "photo.png").exists()
    assert not drop_img.exists()
    assert (drop_folder / "Music & Audio" / "Common audio" / "beat.mp3").exists()
    assert not drop_song.exists()

    # Batch undo restores both dropped files back to original paths
    restored, failed, _ = org.undo_batch(records[0].batch_id)
    assert restored == 2
    assert failed == 0
    assert drop_img.exists()
    assert drop_song.exists()


def test_preview_badge_and_drop_overlay_ui(tmp_path: Path) -> None:
    os.environ["QT_QPA_PLATFORM"] = "offscreen"
    from PySide6.QtCore import QMimeData, QPoint, Qt, QUrl
    from PySide6.QtGui import QDragEnterEvent, QDropEvent
    from PySide6.QtWidgets import QApplication

    from dropsort.ui.main_window import DropSortMainWindow

    app = QApplication.instance() or QApplication([])
    dl = tmp_path / "Downloads"
    dl.mkdir()
    _make_sample_pdf(dl / "receipt.pdf", "Invoice Total Paid")
    (dl / "clip.mp4").write_bytes(b"video")

    cfg = DropSortConfig(
        watch_dirs=[str(dl)],
        onboarding_completed=True,
        auto_watch=False,
        start_at_login=False,
        stability_wait_seconds=0,
    )
    store = HistoryStore(db_path=tmp_path / "badge.db")
    win = DropSortMainWindow(cfg, store, skip_splash=True)
    assert win.acceptDrops() is True

    # Preview sidebar badge updates cleanly from scan plans
    plans = win.organizer.scan_plans()
    win._on_scan_finished(plans)
    assert not win.preview_count_badge.isHidden()
    assert win.preview_count_badge.text() == "2"
    assert "2 pending" in win.nav_buttons[1].toolTip()

    # Collapsed mode hides badge pill cleanly while keeping tooltip
    with patch.object(DropSortConfig, "config_path", return_value=tmp_path / "cfg.json"):
        win._toggle_sidebar()
        assert win.preview_count_badge.isHidden()
        assert "2 pending" in win.nav_buttons[1].toolTip()
        win._toggle_sidebar()
        assert not win.preview_count_badge.isHidden()

    # Empty plans hide badge
    win._on_scan_finished([])
    assert win.preview_count_badge.isHidden()

    # Drag-enter displays DropOverlay; drop delegates to _organize_dropped_paths
    dropped_file = tmp_path / "random_track.wav"
    dropped_file.write_bytes(b"wav")
    mime = QMimeData()
    mime.setUrls([QUrl.fromLocalFile(str(dropped_file))])
    enter_ev = QDragEnterEvent(QPoint(50, 50), Qt.DropAction.CopyAction, mime, Qt.MouseButton.LeftButton, Qt.KeyboardModifier.NoModifier)
    win.dragEnterEvent(enter_ev)
    assert enter_ev.isAccepted()
    assert not win.drop_overlay.isHidden()

    with patch.object(win, "_organize_dropped_paths") as org_drop_mock:
        drop_ev = QDropEvent(QPoint(50, 50), Qt.DropAction.CopyAction, mime, Qt.MouseButton.LeftButton, Qt.KeyboardModifier.NoModifier)
        win.dropEvent(drop_ev)
        assert drop_ev.isAccepted()
        assert win.drop_overlay.isHidden()
        org_drop_mock.assert_called_once()

    win._quitting = True
    win.close()
    app.processEvents()






def test_local_content_memory_search_fts5_and_backfill(tmp_path: Path) -> None:
    from dropsort.ui.list_views import LatestModel
    from dropsort.ui.workers import ContentBackfillWorker

    dl = tmp_path / "Downloads"
    dl.mkdir()
    opaque_pdf = dl / "doc_99182.pdf"
    _make_sample_pdf(opaque_pdf, "Uber Trip Receipt INR 480 Mumbai Airport GSTIN Invoice")

    note = dl / "meeting_notes.txt"
    note.write_text("Quarterly OKR discussion with Kubernetes cluster migration plan.", encoding="utf-8")

    cfg = DropSortConfig(watch_dirs=[str(dl)], use_ocr_fallback=False, stability_wait_seconds=0)
    store = HistoryStore(db_path=tmp_path / "memory_fts.db")
    org = Organizer(cfg, store)

    records = org.organize_all()
    assert len(records) == 2
    assert store.get_content_index_count() == 2

    # Content search inside opaque PDF filename
    hits = store.get_latest(search="Mumbai Airport")
    assert len(hits) == 1
    assert hits[0].filename == "doc_99182.pdf"
    assert "Mumbai" in hits[0].content_snippet

    # Prefix & punctuation-safe FTS queries should not fail
    prefix_hits = store.get_latest(search="Kuber (migration)!")
    assert len(prefix_hits) == 1
    assert prefix_hits[0].filename == "meeting_notes.txt"
    assert "Kubernetes" in prefix_hits[0].content_snippet

    # LatestModel surfaces snippet cleanly under filename
    model = LatestModel()
    model.set_records(hits)
    assert "Mumbai" in model.entries[0].sub_text

    # Backfill indexes legacy records added without content_text
    legacy_pdf = dl / "PDFs" / "General" / "legacy_statement.pdf"
    legacy_pdf.parent.mkdir(parents=True, exist_ok=True)
    _make_sample_pdf(legacy_pdf, "Indigo Flight PNR ZX99Q1 Bengaluru Terminal 2")
    legacy_rec = store.record_move(
        filename="legacy_statement.pdf",
        original_path=dl / "legacy_statement.pdf",
        dest_path=legacy_pdf,
        category="PDFs",
        subcategory="General",
        method="rules",
        confidence=0.8,
        reason="General",
        file_size=1234,
        file_hash="abc",
        source_root=dl,
    )
    assert store.get_latest(search="ZX99Q1") == []
    unindexed = store.get_unindexed_records(limit=10)
    assert any(r.id == legacy_rec.id for r in unindexed)

    worker = ContentBackfillWorker(store, limit=10)
    worker.run()
    backfilled_hits = store.get_latest(search="ZX99Q1")
    assert len(backfilled_hits) == 1
    assert "ZX99Q1" in backfilled_hits[0].content_snippet


def test_developer_coffee_studio_animation_and_notification(tmp_path: Path) -> None:
    os.environ["QT_QPA_PLATFORM"] = "offscreen"
    from PySide6.QtWidgets import QApplication

    from dropsort.ui.coffee_studio import CoffeeSupportDialog
    from dropsort.ui.main_window import DropSortMainWindow

    app = QApplication.instance() or QApplication([])
    dl = tmp_path / "Downloads"
    dl.mkdir()

    cfg = DropSortConfig(
        watch_dirs=[str(dl)],
        onboarding_completed=True,
        user_name="Amit",
        auto_watch=False,
        start_at_login=False,
        stability_wait_seconds=0,
    )
    store = HistoryStore(db_path=tmp_path / "coffee.db")
    win = DropSortMainWindow(cfg, store, skip_splash=True)

    with patch.object(DropSortConfig, "config_path", return_value=tmp_path / "cfg.json"):
        dlg = CoffeeSupportDialog(
            palette=win.palette,
            coffee_count=win.config.coffee_count,
            coffee_url="",
            on_donate=win._handle_coffee_donation,
            parent=win,
        )
        assert dlg.room_canvas.current_stage() == "idle"
        assert dlg.room_canvas.grab().width() > 0

        # Click tier 2x and brew coffee
        dlg._select_tier(2)
        dlg._on_brew_clicked()
        assert win.config.coffee_count == 2
        assert "2 coffees today" in dlg.count_pill.text()
        assert win.coffee_count_badge.text() == "2"
        assert win.settings_coffee_lbl.text() == "2 brewed today"

        # Notification widget pops up in coffee mood cleanly
        assert win.popup_widget.isVisible()
        assert win.popup_widget.mood_avatar._mood == "coffee"
        assert "Developer Support" in win.popup_widget.mood_badge.text()
        assert win.popup_widget.grab().width() > 0

        # Step through all 5 animation phases (get up -> walk -> brew -> walk back -> sip)
        seen_stages = []
        for t in (0.05, 0.28, 0.56, 0.79, 0.94):
            dlg.room_canvas._on_trip_tick(t)
            seen_stages.append(dlg.room_canvas.current_stage())
            assert dlg.room_canvas.grab().width() > 0
        assert seen_stages == ["getting_up", "walking_to", "brewing", "walking_back", "sipping"]
        dlg.room_canvas._on_trip_finished()
        assert dlg.room_canvas.current_stage() == "idle"
        assert dlg.room_canvas._mug_on_desk is True
        dlg.close()

        # Sidebar collapsed keeps coffee icon tile 40px wide
        win._toggle_sidebar()
        app.processEvents()
        assert win.coffee_btn.width() == 40
        assert win.coffee_count_badge.isHidden()

        # Daily rollover resets coffee count to 0 when date changes
        win._toggle_sidebar()
        assert win.config.sync_daily_coffee(today_iso="2099-01-01") is True
        assert win.config.coffee_count == 0
        assert win.config.coffee_date == "2099-01-01"
        win.config.coffee_count = 4
        win.config.coffee_date = "2000-01-01"
        win._check_coffee_day_rollover()
        assert win.config.coffee_count == 0
        assert win.coffee_count_badge.isHidden()
        assert win.settings_coffee_lbl.text() == "0 brewed today"

        # Loading a saved config from an older day resets coffee_count automatically
        old_cfg_path = tmp_path / "old_coffee_cfg.json"
        old_cfg = DropSortConfig(watch_dirs=[str(dl)], coffee_count=7, coffee_date="2001-05-01")
        old_cfg.save(old_cfg_path)
        reloaded = DropSortConfig.load(old_cfg_path)
        assert reloaded.coffee_count == 0

    win._quitting = True
    win.close()
    app.processEvents()






def test_audit_polish_health_analytics_rules_tester_and_flow_chips(tmp_path: Path) -> None:
    os.environ["QT_QPA_PLATFORM"] = "offscreen"
    from PySide6.QtWidgets import QApplication

    from dropsort.classifier import preview_filename_route
    from dropsort.ui.analytics import _FRIENDLY_METHODS
    from dropsort.ui.main_window import DropSortMainWindow

    assert _FRIENDLY_METHODS["rules"] == "PDF keyword rules"
    assert _FRIENDLY_METHODS["ocr+rules"] == "OCR + PDF rules"

    app = QApplication.instance() or QApplication([])
    dl = tmp_path / "Downloads"
    dl.mkdir()
    cfg = DropSortConfig(
        watch_dirs=[str(dl)],
        onboarding_completed=True,
        auto_watch=False,
        start_at_login=False,
        stability_wait_seconds=0,
    )

    assert preview_filename_route("Screenshot 2026-12-14.png", cfg).category == "Screenshots"
    assert preview_filename_route("client_invoice.pdf", cfg).subcategory == "Invoices & Receipts"
    assert preview_filename_route("installer.dmg", cfg).category == "Tools & Installers"
    assert preview_filename_route("download.crdownload", cfg) is None

    store = HistoryStore(db_path=tmp_path / "audit_polish.db")
    win = DropSortMainWindow(cfg, store, skip_splash=True)

    # Latest category filter shows 6 primary chips + More > dropdown including overflow & custom folders
    assert list(win.chip_buttons.keys()) == [
        "All",
        "Screenshots",
        "Images",
        "PDFs",
        "Documents",
        "Archives",
    ]
    (dl / "Tax 2026").mkdir()
    win._populate_more_chips_menu()
    from dropsort.ui.widgets import FloatingDropdownPopup

    assert isinstance(win.more_chips_popup, FloatingDropdownPopup)
    menu_data = [v for v in win.more_chips_popup.option_values() if v and v != "__NEW_FOLDER__"]
    assert "Code & Data" in menu_data
    assert "Tax 2026" in menu_data
    assert "Music" not in menu_data
    assert "Tax 2026" in [t[0] for t in win._move_targets()]
    # Every folder row in the More dropdown renders with a folder icon
    lv = win.more_chips_popup.list_view
    folder_rows = [
        lv.item(i) for i in range(lv.count())
        if lv.item(i).text() and lv.item(i).text() != "New Folder…"
    ]
    assert folder_rows and all(not it.icon().isNull() for it in folder_rows)
    assert not win.more_chips_btn.icon().isNull()
    win._select_category_filter("Tax 2026")
    assert win.more_chips_btn.property("active") == "true"
    assert "Tax 2026" in win.more_chips_btn.text()
    win._select_category_filter("All")
    assert win.more_chips_btn.property("active") == "false"
    assert win.more_chips_btn.text() == "More ›"

    # Live Rules filename tester updates label without touching disk
    win.rule_test_filename_input.setText("acme_invoice.pdf")
    assert "PDFs/Invoices & Receipts" in win.pdf_test_label.text()
    win.rule_test_filename_input.setText("song.mp3")
    assert "Destination: Music" in win.pdf_test_label.text()

    # Settings System Health bar shows live status
    assert "1 of 1 available" in win.health_folders_lbl.text()
    assert win.health_autostart_lbl.text() == "Off"
    assert win.health_search_lbl.text() == "0 files"

    win._quitting = True
    win.close()
    app.processEvents()





def test_download_origin_domain_routing_and_screenshot_ocr_search(tmp_path: Path) -> None:
    import plistlib

    from dropsort.platform_utils import get_download_origin_domains

    dl = tmp_path / "Downloads"
    dl.mkdir()
    opaque_pdf = dl / "document_8812.pdf"
    _make_sample_pdf(opaque_pdf, "Quarterly billing summary attached.")
    shot = dl / "Screenshot 2026-12-14.png"
    shot.write_bytes(b"pngdata")

    raw_plist = plistlib.dumps(["https://billing.stripe.com/inv/9921", "https://dashboard.stripe.com/"])
    with patch("dropsort.platform_utils.get_os_name", return_value="macos"), patch(
        "dropsort.platform_utils._read_macos_xattr", return_value=raw_plist
    ):
        assert get_download_origin_domains(opaque_pdf) == ["billing.stripe.com", "dashboard.stripe.com"]

    cfg = DropSortConfig(watch_dirs=[str(dl)], use_ocr_fallback=True, stability_wait_seconds=0)
    store = HistoryStore(db_path=tmp_path / "origin_ocr.db")
    org = Organizer(cfg, store)

    with patch(
        "dropsort.classifier.get_download_origin_domains",
        side_effect=lambda p: ["billing.stripe.com"] if p.suffix == ".pdf" else [],
    ), patch(
        "dropsort.classifier.extract_image_text_with_ocr",
        return_value="ConnectionRefusedError localhost 5432 PostgreSQL",
    ):
        recs = org.organize_all()

    assert len(recs) == 2
    # Generic PDF routed via stripe.com origin rule -> PDFs / Invoices & Receipts
    pdf_rec = next(r for r in recs if r.filename.endswith(".pdf"))
    assert pdf_rec.subcategory == "Invoices & Receipts"
    assert pdf_rec.method == "origin-domain"
    assert "stripe.com" in pdf_rec.reason

    # Origin domain is indexed in FTS5 content memory
    assert [r.filename for r in store.get_latest(search="stripe.com")] == ["document_8812.pdf"]

    # Screenshot OCR text is indexed in FTS5 content memory
    ocr_hits = store.get_latest(search="PostgreSQL")
    assert len(ocr_hits) == 1
    assert ocr_hits[0].filename == "Screenshot 2026-12-14.png"
    assert "PostgreSQL" in ocr_hits[0].content_snippet


def test_global_duplicate_radar_and_override_autolearn(tmp_path: Path) -> None:
    os.environ["QT_QPA_PLATFORM"] = "offscreen"
    from PySide6.QtWidgets import QApplication

    from dropsort.ui.duplicate_radar import DuplicateRadarDialog
    from dropsort.ui.main_window import DropSortMainWindow

    app = QApplication.instance() or QApplication([])
    dl = tmp_path / "Downloads"
    desk = tmp_path / "Desktop"
    dl.mkdir()
    desk.mkdir()

    payload = b"%PDF-1.4\nidentical-binary-content-123456"
    p1 = dl / "report.pdf"
    p2 = dl / "report (1).pdf"
    p3 = desk / "report.pdf"
    p1.write_bytes(payload)
    p2.write_bytes(payload)
    p3.write_bytes(payload)

    cfg = DropSortConfig(
        watch_dirs=[str(dl), str(desk)],
        onboarding_completed=True,
        auto_watch=False,
        start_at_login=False,
        stability_wait_seconds=0,
        duplicate_policy="rename",
    )
    store = HistoryStore(db_path=tmp_path / "dups.db")
    win = DropSortMainWindow(cfg, store, skip_splash=True)
    recs = win.organizer.organize_all()
    assert len(recs) == 3

    clusters = win.organizer.find_duplicate_clusters()
    assert len(clusters) == 1
    assert len(clusters[0].redundant_records) == 2
    assert not clusters[0].keep_record.filename.endswith("(1).pdf")
    assert clusters[0].reclaim_bytes == len(payload) * 2

    dlg = DuplicateRadarDialog(palette=win.palette, clusters=clusters, parent=win)
    selected = dlg.selected_records()
    assert len(selected) == 2
    dlg.close()

    with patch("dropsort.organizer.move_to_trash", return_value=(True, "Trashed")) as trash_mock:
        trashed, errs = win.organizer.trash_duplicate_records(selected)
        assert trashed == 2
        assert errs == []
        assert trash_mock.call_count == 2

    # Only 1 clean active copy remains
    assert win.organizer.find_duplicate_clusters() == []

    # Repeat override auto-learning (2 corrections with same keyword -> learns automatically)
    with patch.object(DropSortConfig, "config_path", return_value=tmp_path / "cfg_learn.json"):
        active = store.get_latest()
        assert len(active) == 1
        win._reclassify_record(active[0].id, "WorkDocs", None)
        assert "report" not in win.config.custom_keyword_rules.get("WorkDocs", [])
        extra = dl / "report_q4.txt"
        extra.write_text("hi", encoding="utf-8")
        extra_rec = win.organizer.organize_file(extra, check_stability=False)
        assert extra_rec is not None
        win._reclassify_record(extra_rec.id, "WorkDocs", None)
        assert "report" in win.config.custom_keyword_rules.get("WorkDocs", [])

        # Sources rules tab updates domain_rules cleanly
        win._switch_rule_mode("domains")
        assert win.rule_mode_domains_btn.property("active") == "true"
        win.new_cat_input.setText("Design")
        win._add_rule_category()
        win.rule_keywords_input.setPlainText("dribbble.com, behance.net")
        win._save_rule_keywords()
        assert win.config.domain_rules["dribbble.com"] == "Design"
        assert win.config.domain_rules["behance.net"] == "Design"

    win._quitting = True
    win.close()
    app.processEvents()






def test_local_ai_nested_sorting_cache_and_folder_reorg(tmp_path: Path) -> None:
    import zipfile

    os.environ["QT_QPA_PLATFORM"] = "offscreen"
    from PySide6.QtWidgets import QApplication

    from dropsort.ai_sorter import (
        discover_existing_folders,
        extract_file_ai_context,
        sanitize_nested_folder,
    )
    from dropsort.classifier import classify_file
    from dropsort.ui.main_window import DropSortMainWindow

    dl = tmp_path / "Downloads"
    dl.mkdir()
    (dl / "PDFs" / "Finance" / "Invoices").mkdir(parents=True)
    (dl / ".venv" / "lib").mkdir(parents=True)
    (dl / "DropSort.app" / "Contents").mkdir(parents=True)

    discovered = discover_existing_folders(dl, max_depth=3)
    assert "PDFs/Finance/Invoices" in discovered
    assert not any(".venv" in p or "DropSort.app" in p for p in discovered)

    # Path sanitization prevents traversal and enforces max_depth
    safe_p = sanitize_nested_folder("../PDFs/Finance/Invoices/2026/Extra", ["PDFs", "Documents"], max_depth=3)
    assert safe_p == Path("PDFs/Finance/Invoices")
    assert sanitize_nested_folder("../../etc/passwd", ["PDFs"], max_depth=3, default_root="PDFs") == Path("PDFs/etc/passwd")

    # Multi-format extraction for .zip manifests & .docx XML
    zpath = dl / "project_bundle.zip"
    with zipfile.ZipFile(zpath, "w") as zf:
        zf.writestr("src/app.py", "print('hi')")
        zf.writestr("README.md", "# Project")
    z_kind, z_ctx = extract_file_ai_context(zpath, use_ocr=False)
    assert z_kind == "zip-archive"
    assert "src/app.py" in z_ctx

    docx_path = dl / "proposal.docx"
    with zipfile.ZipFile(docx_path, "w") as zf:
        zf.writestr(
            "word/document.xml",
            '<w:document xmlns:w="http://schemas.openxmlformats.org/wordprocessingml/2006/main">'
            "<w:body><w:p><w:r><w:t>Q4 Enterprise Cloud Proposal</w:t></w:r></w:p></w:body></w:document>",
        )
    d_kind, d_ctx = extract_file_ai_context(docx_path, use_ocr=False)
    assert d_kind == "office-doc"
    assert "Q4 Enterprise Cloud Proposal" in d_ctx

    # Structured AI nested sorting + SQLite SHA-256 cache reuse
    inv_pdf = dl / "document(99).pdf"
    _make_sample_pdf(inv_pdf, "AWS Cloud Billing Invoice December 2026 Total $142.00")

    cfg = DropSortConfig(
        watch_dirs=[str(dl)],
        onboarding_completed=True,
        auto_watch=False,
        start_at_login=False,
        stability_wait_seconds=0,
        use_ocr_fallback=False,
        ai_smart_nesting=True,
        ai_max_depth=4,
        ai_smart_rename=True,
        ollama_model="llama3.2",
    )
    store = HistoryStore(db_path=tmp_path / "ai_sort.db")

    ai_payload = json.dumps(
        {
            "category": "PDFs",
            "nested_path": "PDFs/Finance/Invoices/2026",
            "suggested_filename": "2026-12_AWS_Invoice.pdf",
            "confidence": 0.92,
            "reason": "AWS monthly cloud billing statement",
            "tags": ["aws", "invoice"],
        }
    )
    with patch("dropsort.ai_sorter._post_ollama_generate", return_value=ai_payload) as mock_ol:
        res1 = classify_file(inv_pdf, cfg, existing_folders=discovered, store=store)
        res2 = classify_file(inv_pdf, cfg, existing_folders=discovered, store=store)

    assert res1 is not None
    assert res1.method == "ollama-nested"
    assert res1.relative_folder == Path("PDFs/Finance/Invoices/2026")
    assert res1.subcategory == "Finance/Invoices/2026"
    assert res1.suggested_name == "2026-12_AWS_Invoice.pdf"
    assert res2 is not None and res2.relative_folder == res1.relative_folder
    assert mock_ol.call_count == 1  # second call served from SQLite AI cache

    # Two-pass AI folder reorganizer across messy nested folder + batch undo
    messy = tmp_path / "MessyFolder"
    (messy / "random_sub").mkdir(parents=True)
    m_pdf = messy / "random_sub" / "scan_01.pdf"
    _make_sample_pdf(m_pdf, "Annual Tax Return Form 1040 Summary 2026")
    m_doc = messy / "notes_alpha.docx"
    with zipfile.ZipFile(m_doc, "w") as zf:
        zf.writestr(
            "word/document.xml",
            '<w:document xmlns:w="http://schemas.openxmlformats.org/wordprocessingml/2006/main">'
            "<w:body><w:p><w:r><w:t>Architecture Roadmap</w:t></w:r></w:p></w:body></w:document>",
        )

    org = Organizer(cfg, store)

    def _fake_ollama(_url: str, _model: str, prompt: str, timeout: float = 15.0) -> str:
        if '"folders"' in prompt:
            return json.dumps({"folders": ["PDFs/Tax/2026", "Documents/Engineering"]})
        if "scan_01.pdf" in prompt:
            return json.dumps(
                {
                    "category": "PDFs",
                    "nested_path": "PDFs/Tax/2026",
                    "suggested_filename": "2026_Tax_Return.pdf",
                    "confidence": 0.9,
                    "reason": "Tax filing summary",
                    "tags": ["tax"],
                }
            )
        return json.dumps(
            {
                "category": "Documents",
                "nested_path": "Documents/Engineering",
                "suggested_filename": "",
                "confidence": 0.88,
                "reason": "Engineering roadmap doc",
                "tags": ["roadmap"],
            }
        )

    with patch("dropsort.ai_sorter._post_ollama_generate", side_effect=_fake_ollama):
        reorg_plans = org.plan_ai_folder_reorganization(messy)

    assert len(reorg_plans) == 2
    dests = {p.dest_path.relative_to(messy).as_posix() for p in reorg_plans}
    assert "PDFs/Tax/2026/2026_Tax_Return.pdf" in dests
    assert "Documents/Engineering/notes_alpha.docx" in dests

    moved = org.organize_plans(reorg_plans)
    assert len(moved) == 2
    assert (messy / "PDFs/Tax/2026/2026_Tax_Return.pdf").exists()
    assert (messy / "Documents/Engineering/notes_alpha.docx").exists()

    restored, failed, _ = org.undo_batch(moved[0].batch_id)
    assert restored == 2 and failed == 0
    assert m_pdf.exists() and m_doc.exists()

    # Settings UI + Preview AI Organize integration (Ollama mocked: tests must never hit a real local model)
    app = QApplication.instance() or QApplication([])
    win = DropSortMainWindow(cfg, store, skip_splash=True)
    with patch.object(DropSortConfig, "config_path", return_value=tmp_path / "ai_ui_cfg.json"), patch(
        "dropsort.ai_sorter._post_ollama_generate", return_value=None
    ):
        win.sw_ai_nesting.setChecked(True)
        win.sw_ai_rename.setChecked(True)
        win.ai_depth_combo.setCurrentIndex(2)  # 4 levels
        win._save_settings(toast_text="Smart AI nesting updated")
        assert win.config.ai_smart_nesting is True
        assert win.config.ai_smart_rename is True
        assert win.config.ai_max_depth == 4

        win._on_ai_reorg_finished(str(messy), reorg_plans)
        assert win.pages.currentIndex() == 1
        assert "AI plan: MessyFolder" in win.dry_run_summary.text()
        assert len(win._preview_rows) == 2

        win._quitting = True
        win.close()
        app.processEvents()


def test_github_update_check_notification_and_inplace_apply(tmp_path: Path) -> None:
    import io
    import zipfile
    import dropsort.updater as updater
    from PySide6.QtWidgets import QApplication
    from dropsort.ui.main_window import DropSortMainWindow

    proj = tmp_path / "DropSortApp"
    (proj / "dropsort").mkdir(parents=True)
    (proj / "dropsort" / "__init__.py").write_text('__version__ = "0.1.0"\n', encoding="utf-8")
    (proj / "requirements.txt").write_text("PySide6>=6.6\n", encoding="utf-8")
    venv_marker = proj / ".venv" / "marker.txt"
    venv_marker.parent.mkdir(parents=True)
    venv_marker.write_text("keep-me", encoding="utf-8")

    # Build a real update package and its checksum, as the release workflow does
    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w") as zf:
        zf.writestr("DropSort/Download folder organiser/dropsort/__init__.py", '__version__ = "0.2.0"\n')
        zf.writestr("DropSort/Download folder organiser/dropsort/new_module.py", "X = 1\n")
        zf.writestr("DropSort/Download folder organiser/requirements.txt", "PySide6>=6.6\n")
    zip_bytes = buf.getvalue()
    good_sum = (hashlib.sha256(zip_bytes).hexdigest() + "  dropsort-update.zip\n").encode()
    stale = proj / "dropsort" / "removed_upstream.py"
    stale.write_text("old", encoding="utf-8")

    release = {
        "tag_name": "v0.2.0",
        "body": "## What's new\n- Smart AI nested sorting & Windows fixes\n",
        "published_at": "2026-12-15T10:00:00Z",
        "assets": [
            {"name": "dropsort-update.zip", "browser_download_url": "https://github.com/amitdhiman07/DropSort/releases/download/v0.2.0/dropsort-update.zip"},
            {"name": "dropsort-update.zip.sha256", "browser_download_url": "https://github.com/amitdhiman07/DropSort/releases/download/v0.2.0/dropsort-update.zip.sha256"},
        ],
    }

    def fetch(payload):
        return lambda url, timeout=5.0, **_kw: payload if url.endswith("/releases/latest") else None

    # 1. A newer release with a package is offered, with readable notes
    with patch.object(updater, "_fetch_json", side_effect=fetch(release)):
        rel_info = updater.check_for_updates(proj, current_version="0.1.0")
    assert rel_info is not None and rel_info.available is True
    assert rel_info.source == "release" and rel_info.short_id == "v0.2.0"
    assert rel_info.summary == "Smart AI nested sorting & Windows fixes"
    branch_info = rel_info  # used by the UI checks below

    # 2. Same/older version, no release yet (404 -> {}), or a release without the package: not offered
    with patch.object(updater, "_fetch_json", side_effect=fetch(release)):
        up_to_date = updater.check_for_updates(proj, current_version="0.2.0")
    assert up_to_date is not None and up_to_date.available is False
    with patch.object(updater, "_fetch_json", side_effect=fetch({})):
        none_yet = updater.check_for_updates(proj, current_version="0.1.0")
    assert none_yet is not None and none_yet.available is False
    with patch.object(updater, "_fetch_json", side_effect=fetch({**release, "assets": []})):
        unpackaged = updater.check_for_updates(proj, current_version="0.1.0")
    assert unpackaged is not None and unpackaged.available is False
    # Offline -> None
    with patch.object(updater, "_fetch_json", return_value=None):
        assert updater.check_for_updates(proj, current_version="0.1.0") is None

    class _FakeResp:
        def __init__(self, data: bytes) -> None:
            self._data = data

        def read(self, *_a) -> bytes:
            return self._data

        def __enter__(self):
            return self

        def __exit__(self, *args):
            return False

    def serve(sum_bytes: bytes):
        def _open(req, **_kw):
            return _FakeResp(sum_bytes if req.full_url.endswith(".sha256") else zip_bytes)
        return _open

    # 3. A tampered/corrupt download is rejected and nothing changes
    with patch("urllib.request.urlopen", side_effect=serve(b"0" * 64 + b"  dropsort-update.zip\n")):
        ok, msg = updater.apply_in_place_update(proj, rel_info)
    assert ok is False and "checksum" in msg
    assert "0.1.0" in (proj / "dropsort" / "__init__.py").read_text(encoding="utf-8")

    # 4. A verified download installs, keeps .venv, removes files deleted upstream
    progress_msgs: list[str] = []
    with patch("urllib.request.urlopen", side_effect=serve(good_sum)):
        ok, msg = updater.apply_in_place_update(proj, rel_info, progress_cb=progress_msgs.append)
    assert ok is True, msg
    assert "0.2.0" in (proj / "dropsort" / "__init__.py").read_text(encoding="utf-8")
    assert (proj / "dropsort" / "new_module.py").exists()
    assert not stale.exists()
    assert venv_marker.read_text(encoding="utf-8") == "keep-me"
    assert (proj / updater.UPDATE_SHA_FILENAME).read_text(encoding="utf-8") == "v0.2.0"
    assert any("Downloading" in m for m in progress_msgs)

    # 5. A Git checkout is never overwritten by the zip
    git_proj = tmp_path / "GitClone"
    (git_proj / ".git").mkdir(parents=True)
    (git_proj / "dropsort").mkdir()
    with patch("dropsort.updater.shutil.which", return_value=None), patch("urllib.request.urlopen") as net:
        ok, msg = updater.apply_in_place_update(git_proj, rel_info)
    assert ok is False and "git" in msg.lower()
    net.assert_not_called()

    # 4. MainWindow notification, Settings UI controls, periodic timer & tray action
    dl = tmp_path / "Downloads"
    dl.mkdir()
    cfg = DropSortConfig(
        watch_dirs=[str(dl)],
        auto_watch=False,
        organize_on_startup=False,
        auto_check_updates=False,
        show_popup_widget=True,
    )
    store = HistoryStore(tmp_path / "upd_ui.db")
    app = QApplication.instance() or QApplication([])
    win = DropSortMainWindow(cfg, store, skip_splash=True)
    assert win._update_check_timer.isActive()
    with patch.object(DropSortConfig, "config_path", return_value=tmp_path / "update_ui_cfg.json"):
        win.sw_auto_updates.setChecked(True)
        win._save_settings(toast_text="Update preference saved")
        assert win.config.auto_check_updates is True

        win._on_update_check_finished(False, branch_info)
        assert win._pending_update == branch_info
        assert "v0.2.0" in win.update_status_lbl.text()
        assert not win.install_update_btn.isHidden()
        assert win.tray_install_upd_act.isVisible()
        assert "v0.2.0" in win.tray_install_upd_act.text()
        assert win.config.last_notified_update == "v0.2.0"
        assert win.popup_widget.isVisible()
        assert win.popup_widget._persistent is True
        assert win.popup_widget.action_btn.text() == "Update now"
        assert win.popup_widget.secondary_btn.text() == "Later"
        assert not win.popup_widget.secondary_btn.isHidden()
        assert win.update_banner.isHidden()

        # Clicking "Later" dismisses popup and pins the yellow glossy banner above in the tool
        win.popup_widget._on_secondary_clicked()
        assert not win.update_banner.isHidden()
        assert "v0.2.0" in win.update_banner.title_lbl.text()
        assert win.update_banner.update_now_btn.text() == "Update now"
        assert "#FACC15" in win.update_banner.update_now_btn.styleSheet()

        # Manual "Check now" while visible asks "Update now" vs "Later" and NEVER auto-updates
        from dropsort.ui.dialogs import ConfirmDialog

        win.show()
        with (
            patch.object(ConfirmDialog, "ask", return_value=False) as mock_ask,
            patch.object(win, "_apply_pending_update") as mock_apply,
        ):
            win._on_update_check_finished(True, branch_info)
        mock_ask.assert_called_once()
        mock_apply.assert_not_called()
        assert not win.update_banner.isHidden()

        win._on_update_check_finished(False, up_to_date)
        assert win._pending_update is None
        assert win.install_update_btn.isHidden()
        assert win.update_banner.isHidden()
        assert not win.tray_install_upd_act.isVisible()
        assert "Up to date" in win.update_status_lbl.text()

    win._quitting = True
    win.close()
    app.processEvents()



def test_interactive_installer_consent_ai_progress_and_config(tmp_path: Path) -> None:
    import io
    import dropsort.installer as installer

    proj = tmp_path / "DropSortInst"
    proj.mkdir()
    cfg_file = tmp_path / "inst_cfg.json"

    # 1. Pip progress parser + bar formatting
    pct, msg = installer._pip_progress_parser("Downloading PySide6-6.10.3.whl", 15)
    assert pct > 15 and "PySide6" in msg
    assert "[#" in installer._format_bar(50)

    # 2. Declining consent cancels cleanly without modifying project/config
    with (
        patch.object(DropSortConfig, "config_path", return_value=cfg_file),
        patch("builtins.input", side_effect=["n"]),
    ):
        rc = installer.run_installer(proj, non_interactive=False, no_launch=True)
    assert rc == 1
    assert not (proj / ".venv" / ".consent_accepted").exists()
    assert not cfg_file.exists()

    # 3. Accepting consent + picking Lite AI (llama3.2:1b) installs Ollama/model and persists config
    ansi = installer._Ansi(False)
    pull_stream = io.BytesIO(
        b'{"status":"pulling manifest"}\n'
        b'{"status":"pulling layer","completed":52428800,"total":104857600}\n'
        b'{"status":"success"}\n'
    )
    with patch("urllib.request.urlopen", return_value=pull_stream):
        ok_pull, pull_msg = installer.pull_ollama_model("llama3.2:1b", ansi, tmp_path / "pull.log")
    assert ok_pull is True, pull_msg

    with (
        patch.object(DropSortConfig, "config_path", return_value=cfg_file),
        patch("builtins.input", side_effect=["y", "2"]),
        patch.object(installer, "ensure_venv_and_deps", return_value=(True, "ok")),
        patch.object(installer, "find_ollama_binary", return_value=None),
        patch.object(installer, "install_ollama_binary", return_value=(True, "ok")) as mock_ol_inst,
        patch.object(installer, "start_ollama_service", return_value=True),
        patch.object(installer, "pull_ollama_model", return_value=(True, "ready")) as mock_pull,
        patch.object(installer, "setup_os_shortcuts", return_value=(True, "shortcut")),
    ):
        rc_ok = installer.run_installer(proj, non_interactive=False, no_launch=True)
    assert rc_ok == 0
    mock_ol_inst.assert_called_once()
    mock_pull.assert_called_once()
    assert mock_pull.call_args[0][0] == "llama3.2:1b"
    assert (proj / ".venv" / ".consent_accepted").exists()

    saved = DropSortConfig.load(cfg_file)
    assert saved.privacy_consent_accepted is True
    assert saved.use_ollama_fallback is True
    assert saved.ai_smart_nesting is True
    assert saved.ollama_model == "llama3.2:1b"


# ---------------------------------------------------------------- Production-hardening regressions


def test_corrupt_config_is_backed_up_not_silently_discarded(tmp_path: Path) -> None:
    cfg_path = tmp_path / "config.json"
    cfg = DropSortConfig(watch_dirs=[str(tmp_path / "custom")])
    cfg.custom_keyword_rules = {"Work": ["acme"]}
    cfg.save(cfg_path)
    original = cfg_path.read_text(encoding="utf-8")

    cfg_path.write_text(original[:-5], encoding="utf-8")  # simulate truncated write
    loaded = DropSortConfig.load(cfg_path)

    assert loaded.custom_keyword_rules == {}
    backups = list(tmp_path.glob("config.json.corrupt-*"))
    assert len(backups) == 1
    assert backups[0].read_text(encoding="utf-8") == original[:-5]


def test_config_save_is_atomic_and_leaves_no_temp_files(tmp_path: Path) -> None:
    cfg_path = tmp_path / "config.json"
    cfg = DropSortConfig(watch_dirs=[str(tmp_path)])
    cfg.save(cfg_path)
    cfg.theme = "dark"

    with patch("dropsort.config.os.replace", side_effect=OSError("disk full")):
        with pytest.raises(OSError):
            cfg.save(cfg_path)

    # Old file untouched, and no stray temp files left behind
    assert json.loads(cfg_path.read_text(encoding="utf-8"))["theme"] == "light"
    assert [p.name for p in tmp_path.iterdir()] == ["config.json"]
    cfg.save(cfg_path)
    assert DropSortConfig.load(cfg_path).theme == "dark"


def test_watcher_does_not_retry_intentionally_skipped_duplicates(tmp_path: Path) -> None:
    import time as _time

    from dropsort.watcher import DownloadsWatcher

    cfg = DropSortConfig(watch_dirs=[str(tmp_path)], stability_wait_seconds=0, duplicate_policy="skip_exact")
    store = HistoryStore(db_path=tmp_path / "dup.db")
    org = Organizer(cfg, store)
    (tmp_path / "Music & Audio" / "Common audio").mkdir(parents=True)
    (tmp_path / "Music & Audio" / "Common audio" / "song.mp3").write_bytes(b"same-bytes")
    dup = tmp_path / "song.mp3"
    dup.write_bytes(b"same-bytes")

    outcome: dict = {}
    assert org.organize_file(dup, check_stability=False, outcome=outcome) is None
    assert outcome["status"] == "duplicate"

    calls = {"n": 0}
    real_plan = org.plan_file

    def counting_plan(*a, **k):
        calls["n"] += 1
        return real_plan(*a, **k)

    watcher = DownloadsWatcher(org)
    with patch.object(org, "plan_file", side_effect=counting_plan), patch("dropsort.watcher.time.sleep"):
        watcher._running = True
        watcher._enqueue(dup)
        watcher._queue.put(None)
        watcher._worker_loop()
        _time.sleep(2.0)  # any (incorrect) retry timer would fire at 1.5s
        watcher._running = False

    assert calls["n"] == 1
    assert watcher._retry_counts == {}
    assert dup.exists()
    store.close()


def test_safe_move_never_overwrites_a_file_claimed_concurrently(tmp_path: Path) -> None:
    from dropsort.organizer import safe_move_into, unique_destination_path

    dest = tmp_path / "Music"
    dest.mkdir()
    src = tmp_path / "track.mp3"
    src.write_bytes(b"new")

    # Simulate another mover creating 'track.mp3' right after the free-name check
    real_unique = unique_destination_path
    raced = {"done": False}

    def racing_unique(d: Path, name: str) -> Path:
        candidate = real_unique(d, name)
        if not raced["done"]:
            raced["done"] = True
            candidate.write_bytes(b"existing")
        return candidate

    with patch("dropsort.organizer.unique_destination_path", side_effect=racing_unique):
        final = safe_move_into(src, dest, "track.mp3")

    assert (dest / "track.mp3").read_bytes() == b"existing"
    assert final == dest / "track (2).mp3"
    assert final.read_bytes() == b"new"
    assert not src.exists()


def test_safe_move_cleans_placeholder_when_move_fails(tmp_path: Path) -> None:
    from dropsort.organizer import safe_move_into

    src = tmp_path / "a.txt"
    src.write_bytes(b"x")
    with patch("dropsort.organizer.os.replace", side_effect=PermissionError("locked")):
        with pytest.raises(PermissionError):
            safe_move_into(src, tmp_path / "Documents", "a.txt")
    assert src.exists()
    assert list((tmp_path / "Documents").iterdir()) == []


def test_installer_non_interactive_never_prompts_or_installs_ai(tmp_path: Path) -> None:
    from dropsort import installer

    with patch.object(installer, "ensure_venv_and_deps", return_value=(True, "")), patch.object(
        installer, "setup_os_shortcuts", return_value=(True, "shortcut")
    ), patch.object(installer, "install_ollama_binary") as mock_ollama, patch.object(
        installer, "launch_dropsort_app"
    ) as mock_launch, patch(
        "builtins.input", side_effect=AssertionError("must not prompt")
    ), patch.object(
        DropSortConfig, "config_path", return_value=tmp_path / "cfg.json"
    ):
        rc = installer.main(["--project-root", str(tmp_path), "--non-interactive", "--no-launch"])

    assert rc == 0
    mock_ollama.assert_not_called()
    mock_launch.assert_not_called()
    saved = DropSortConfig.load(tmp_path / "cfg.json")
    assert saved.privacy_consent_accepted is False
    assert saved.ai_smart_nesting is False


def test_installer_reports_dependency_failure(tmp_path: Path) -> None:
    from dropsort import installer

    with patch.object(installer, "ensure_venv_and_deps", return_value=(False, "pip exploded")), patch.object(
        installer, "setup_os_shortcuts"
    ) as mock_shortcuts:
        rc = installer.main(["--project-root", str(tmp_path), "--non-interactive", "--no-launch"])

    assert rc == 1
    mock_shortcuts.assert_not_called()
    assert installer._venv_is_healthy(tmp_path) is False


# ---------------------------------------------------------------- Browser setup (setup_web)


def _setup_server(tmp_path: Path):
    import threading as _th

    from dropsort import setup_web

    session = setup_web.SetupSession(tmp_path)
    server = setup_web.create_server(session)
    _th.Thread(target=server.serve_forever, daemon=True).start()
    return setup_web, session, server, f"http://127.0.0.1:{server.server_address[1]}"


def _http(url: str, method: str = "GET", headers: dict = None, body: dict = None):
    import urllib.error
    import urllib.request

    data = json.dumps(body).encode() if body is not None else None
    req = urllib.request.Request(url, data=data, method=method, headers=headers or {})
    try:
        with urllib.request.urlopen(req, timeout=5) as resp:
            return resp.status, resp.read()
    except urllib.error.HTTPError as exc:
        return exc.code, exc.read()


def test_setup_web_requires_token_loopback_host_and_consent(tmp_path: Path) -> None:
    setup_web, session, server, base = _setup_server(tmp_path)
    try:
        tok = server.token
        assert _http(base + "/")[0] == 403
        assert _http(base + "/?t=wrong")[0] == 403
        code, page = _http(f"{base}/?t={tok}")
        assert code == 200 and b"DropSort" in page and tok.encode() in page
        assert _http(f"{base}/?t={tok}", headers={"Host": "evil.example:80"})[0] == 403  # DNS rebinding
        assert _http(base + "/api/state")[0] == 403
        auth = {setup_web.TOKEN_HEADER: tok, "Content-Type": "application/json"}
        code, raw = _http(base + "/api/state", headers=auth)
        assert code == 200 and json.loads(raw)["phase"] == "welcome"
        # Starting without consent, or with an unknown model, is refused
        assert _http(base + "/api/start", "POST", auth, {"model": ""})[0] == 400
        assert _http(base + "/api/start", "POST", auth, {"model": "evil; rm -rf /", "consent": True})[0] == 409
        assert session.phase == "welcome"
    finally:
        server.shutdown()
        server.server_close()


def test_setup_web_full_install_flow_with_progress(tmp_path: Path) -> None:
    import time as _time

    from dropsort import installer

    def fake_deps(root, ansi, log):
        installer._render_progress_line(ansi, 50, "Downloading PySide6", 0, 0, False)
        return True, ""

    setup_web, session, server, base = _setup_server(tmp_path)
    try:
        auth = {setup_web.TOKEN_HEADER: server.token, "Content-Type": "application/json"}
        with patch.object(installer, "ensure_venv_and_deps", side_effect=fake_deps), patch.object(
            installer, "setup_os_shortcuts", return_value=(True, "Shortcut added")
        ), patch.object(installer, "install_ollama_binary") as mock_ol, patch.object(
            installer, "launch_dropsort_app", return_value=True
        ), patch.object(DropSortConfig, "config_path", return_value=tmp_path / "cfg.json"):
            assert _http(base + "/api/start", "POST", auth, {"model": "", "consent": True})[0] == 200
            for _ in range(100):
                if session.phase != "installing":
                    break
                _time.sleep(0.05)
            snap = json.loads(_http(base + "/api/state", headers=auth)[1])
            assert snap["phase"] == "done" and snap["pct"] == 100
            assert [s["status"] for s in snap["steps"]] == ["done", "skipped", "done"]
            assert "Downloading PySide6" in snap["history"]
            mock_ol.assert_not_called()
            assert json.loads(_http(base + "/api/launch", "POST", auth, {})[1])["ok"] is True
            for _ in range(100):
                if session.launch_state == "running":
                    break
                _time.sleep(0.05)
            assert session.launch_state == "running"
        assert DropSortConfig.load(tmp_path / "cfg.json").privacy_consent_accepted is True
        assert installer._PROGRESS_SINK is None  # sink always detached afterwards
    finally:
        server.shutdown()
        server.server_close()


def test_setup_web_dependency_failure_shows_error_and_allows_retry(tmp_path: Path) -> None:
    import time as _time

    from dropsort import installer

    setup_web, session, server, base = _setup_server(tmp_path)
    try:
        with patch.object(installer, "ensure_venv_and_deps", return_value=(False, "pip: connection timed out")):
            assert session.start("") is True
            for _ in range(100):
                if session.phase != "installing":
                    break
                _time.sleep(0.05)
        snap = session.snapshot()
        assert snap["phase"] == "error"
        assert "internet" in snap["error"]
        assert "pip: connection timed out" in snap["history"]
        assert snap["steps"][0]["status"] == "failed"
        # Retry is allowed from the error state (kept mocked so no real install runs)
        with patch.object(installer, "ensure_venv_and_deps", return_value=(False, "still offline")):
            assert session.start("") is True
            for _ in range(100):
                if session.phase != "installing":
                    break
                _time.sleep(0.05)
        assert session.phase == "error"
    finally:
        server.shutdown()
        server.server_close()


def test_installer_falls_back_to_terminal_when_no_browser(tmp_path: Path) -> None:
    from dropsort import installer

    with patch("dropsort.setup_web.webbrowser.open", return_value=False), patch.object(
        installer, "run_installer", return_value=0
    ) as mock_term:
        rc = installer.main(["--project-root", str(tmp_path), "--no-launch"])
    assert rc == 0
    mock_term.assert_called_once()


# ---------------------------------------------------------------- First-run onboarding after DropSort Setup


def _onboarding_window(tmp_path: Path, consent: bool):
    from PySide6.QtWidgets import QApplication

    from dropsort.ui.main_window import DropSortMainWindow

    app = QApplication.instance() or QApplication([])
    dl = tmp_path / "Downloads"
    dl.mkdir(exist_ok=True)
    cfg = DropSortConfig(
        watch_dirs=[str(dl)],
        onboarding_completed=False,
        privacy_consent_accepted=consent,
        auto_watch=False,
        start_at_login=False,
        auto_check_updates=False,
        stability_wait_seconds=0,
    )
    store = HistoryStore(db_path=tmp_path / "onb.db")
    win = DropSortMainWindow(cfg, store, skip_splash=True)
    return app, win, store, dl


def test_onboarding_skips_welcome_when_setup_already_got_consent(tmp_path: Path) -> None:
    with patch.object(DropSortConfig, "config_path", return_value=tmp_path / "cfg.json"):
        app, win, store, _ = _onboarding_window(tmp_path, consent=True)
        view = win.onboarding_view
        assert view.stack.currentIndex() == 1  # straight to name + avatar
        assert not view.back_btn.isVisibleTo(view)  # nothing to go back to
        view._on_back()
        assert view.stack.currentIndex() == 1
        win._quitting = True
        win.close()
        app.processEvents()
        store.close()


def test_onboarding_still_shows_welcome_without_prior_consent(tmp_path: Path) -> None:
    with patch.object(DropSortConfig, "config_path", return_value=tmp_path / "cfg.json"):
        app, win, store, _ = _onboarding_window(tmp_path, consent=False)
        assert win.onboarding_view.stack.currentIndex() == 0
        win._quitting = True
        win.close()
        app.processEvents()
        store.close()


def test_onboarding_requires_name_and_at_least_one_folder(tmp_path: Path) -> None:
    with patch.object(DropSortConfig, "config_path", return_value=tmp_path / "cfg.json"):
        app, win, store, dl = _onboarding_window(tmp_path, consent=True)
        view = win.onboarding_view

        # Name is required
        view.name_input.setText("   ")
        assert not view.profile_next_btn.isEnabled()
        with patch.object(view, "_start_folder_probe") as probe:
            view._on_profile_continue()
            probe.assert_not_called()
        view.name_input.setText("Sam")
        assert view.profile_next_btn.isEnabled()
        with patch.object(view, "_start_folder_probe") as probe:
            view._on_profile_continue()
            probe.assert_called_once()

        # Initially all folders start unselected (gray) and require explicit selection
        done = []
        view.completed.connect(done.append)
        view._populate_folder_rows(
            [("Downloads", dl, 5), ("Desktop", tmp_path / "Desktop", 2), ("Documents", tmp_path / "Docs", 0)]
        )
        assert all(not row.is_selected() and row._color_t == 0.0 for row in view._folder_rows)
        assert view._folder_rows[0].visible_doc_count() == 5
        assert view._folder_rows[1].visible_doc_count() == 2
        assert view._folder_rows[2].visible_doc_count() == 0
        assert not view._folder_rows[0].grab().isNull()
        assert not view.finish_btn.isEnabled()
        view._finish_selection()
        assert done == []  # no silent fallback to the first folder

        # Selecting a folder starts the smooth gray -> colorful animation and enables Start Organizing
        view._folder_rows[1].checkbox.setChecked(True)
        view._folder_rows[1].changed.emit()
        assert view._folder_rows[1]._target_color_t == 1.0
        assert view.finish_btn.isEnabled()
        view._finish_selection()
        assert done == [[str(tmp_path / "Desktop")]]

        win._quitting = True
        win.close()
        app.processEvents()
        store.close()


# ---------------------------------------------------------------- Keyboard shortcuts per OS


def test_shortcut_labels_match_each_os() -> None:
    from dropsort.ui.shortcuts import key_sequences, shortcut_label, shortcuts_summary

    assert shortcut_label("organize", "macos") == "⌘O"
    assert shortcut_label("undo_batch", "macos") == "⇧⌘Z"
    assert shortcut_label("organize", "windows") == "Ctrl+O"
    assert shortcut_label("check_folders", "windows") == "F5"
    assert shortcut_label("organize", "linux") == "Ctrl+O"

    mac = shortcuts_summary("macos")
    win = shortcuts_summary("windows")
    assert "⌘F" in mac and "Quick Look" in mac and "Ctrl" not in mac
    assert "Ctrl+F" in win and "⌘" not in win and "Quick Look" not in win

    # Mac-only conventions aren't bound elsewhere (Ctrl+Y is Redo on Windows/Linux)
    assert key_sequences("preview", "windows") == []
    assert key_sequences("minimize", "linux") == []
    assert key_sequences("quit", "linux") and not key_sequences("quit", "windows")


def test_window_registers_shortcuts_without_a_menu_bar(tmp_path: Path) -> None:
    from PySide6.QtGui import QKeySequence
    from PySide6.QtWidgets import QApplication

    from dropsort.ui.main_window import DropSortMainWindow

    app = QApplication.instance() or QApplication([])
    cfg = DropSortConfig(
        watch_dirs=[str(tmp_path)],
        onboarding_completed=True,
        privacy_consent_accepted=True,
        auto_watch=False,
        start_at_login=False,
        auto_check_updates=False,
    )
    store = HistoryStore(db_path=tmp_path / "sc.db")
    with patch.object(DropSortConfig, "config_path", return_value=tmp_path / "cfg.json"), patch(
        "dropsort.ui.main_window.get_os_name", return_value="windows"
    ), patch("dropsort.ui.shortcuts.get_os_name", return_value="windows"):
        win = DropSortMainWindow(cfg, store, skip_splash=True)
        acts = win._shortcut_actions
        for action_id in ("organize", "find", "undo", "toggle_sidebar", "page_1", "page_6", "check_folders"):
            assert action_id in acts, action_id
            assert acts[action_id] in win.actions()  # window-level, not menu-only
        assert QKeySequence("F5") in acts["check_folders"].shortcuts()
        assert "preview" not in acts
        # No Meta (Windows key) bindings anywhere
        assert not any("Meta" in s.toString() for a in acts.values() for s in a.shortcuts())

        with patch.object(win, "_switch_page") as switch:
            acts["page_3"].trigger()
            switch.assert_called_once_with(2)
        win._quitting = True
        win.close()
        app.processEvents()
    store.close()


def test_update_checks_run_every_six_hours_not_every_minute() -> None:
    import dropsort.updater as updater

    assert updater.CHECK_INTERVAL_SECONDS == 6 * 60 * 60


def test_release_script_refuses_bad_versions(tmp_path: Path) -> None:
    import subprocess
    import sys

    script = Path(__file__).resolve().parent.parent / "scripts" / "release.py"
    for bad in (["0.0.1", "notes"], ["abc", "notes"], ["9.9.9", "  "]):
        res = subprocess.run([sys.executable, str(script), *bad], capture_output=True, text=True)
        assert res.returncode != 0


# ---------------------------------------------------------------- pause auto-sort
def _wait_until(cond, seconds: float = 6.0) -> bool:
    import time as _time

    from PySide6.QtWidgets import QApplication

    end = _time.monotonic() + seconds
    while _time.monotonic() < end:
        QApplication.processEvents()
        if cond():
            return True
        _time.sleep(0.05)
    return cond()


def test_pause_is_not_undone_by_saving_settings_or_restarting(tmp_path: Path) -> None:
    from PySide6.QtWidgets import QApplication

    from dropsort.ui.main_window import DropSortMainWindow

    app = QApplication.instance() or QApplication([])
    dl = tmp_path / "Downloads"
    dl.mkdir()

    def make_cfg(**kw) -> DropSortConfig:
        return DropSortConfig(browser_link_hours=0, 
            watch_dirs=[str(dl)], onboarding_completed=True, privacy_consent_accepted=True,
            auto_watch=True, start_at_login=False, auto_check_updates=False,
            stability_wait_seconds=0, **kw,
        )

    with patch.object(DropSortConfig, "config_path", return_value=tmp_path / "cfg.json"):
        cfg = make_cfg()
        store = HistoryStore(db_path=tmp_path / "pause.db")
        win = DropSortMainWindow(cfg, store, skip_splash=True)
        try:
            assert win.watcher.is_running

            win._snooze_watching(0)  # "Pause until resumed"
            assert not win.watcher.is_running and cfg.auto_sort_paused

            win._save_settings()  # any settings change used to restart sorting
            win._apply_watch_state(restart=True)  # adding a folder / finishing onboarding
            assert not win.watcher.is_running

            paused_file = dl / "paused.txt"
            paused_file.write_text("leave me alone")
            assert not _wait_until(lambda: not paused_file.exists(), 1.5)

            win._resume_watching()
            win._snooze_watching(30 * 60)  # timed pause: honoured, not remembered
            assert not cfg.auto_sort_paused
            win._save_settings()
            assert not win.watcher.is_running
        finally:
            win.watcher.stop()
            win._quitting = True
            win.close()
            app.processEvents()

        # "Pause until resumed" survives quitting and reopening the app.
        cfg2 = make_cfg(auto_sort_paused=True)
        store = HistoryStore(db_path=tmp_path / "pause2.db")
        win2 = DropSortMainWindow(cfg2, store, skip_splash=True)
        try:
            assert not win2.watcher.is_running
            win2._resume_watching()
            assert win2.watcher.is_running and not cfg2.auto_sort_paused
            new_file = dl / "after-resume.txt"
            new_file.write_text("sort me")
            assert _wait_until(lambda: not new_file.exists())
        finally:
            win2.watcher.stop()
            win2._quitting = True
            win2.close()
            app.processEvents()
            store.close()


def test_pausing_mid_file_leaves_it_in_place(tmp_path: Path) -> None:
    cfg = DropSortConfig(watch_dirs=[str(tmp_path)], stability_wait_seconds=0)
    store = HistoryStore(db_path=tmp_path / "mid.db")
    org = Organizer(cfg, store)
    f = tmp_path / "report.pdf"
    f.write_bytes(b"%PDF-1.4 not really")
    outcome: dict = {}
    assert org.organize_file(f, check_stability=False, outcome=outcome, should_continue=lambda: False) is None
    assert outcome["status"] == "cancelled" and f.exists()
    store.close()


def test_watcher_ignores_files_after_stop_and_resumes_cleanly(tmp_path: Path) -> None:
    import time as _time

    from dropsort.watcher import DownloadsWatcher

    cfg = DropSortConfig(browser_link_hours=0, watch_dirs=[str(tmp_path)], stability_wait_seconds=0)
    store = HistoryStore(db_path=tmp_path / "w.db")
    watcher = DownloadsWatcher(Organizer(cfg, store))
    watcher.start()
    watcher.stop()
    watcher._enqueue(tmp_path / "late-event.txt")  # an event arriving during stop
    assert watcher._queue.qsize() == 0  # nothing queued while stopped

    during = tmp_path / "during-pause.txt"
    during.write_text("x")
    _time.sleep(1.0)
    assert during.exists()

    watcher.start()
    try:
        after = tmp_path / "after.txt"
        after.write_text("y")
        deadline = _time.monotonic() + 6
        while after.exists() and _time.monotonic() < deadline:
            _time.sleep(0.05)
        assert not after.exists()  # the fresh worker is alive and sorting
        assert during.exists()  # files from the pause are not swept up by resume
    finally:
        watcher.stop()
        store.close()


# ---------------------------------------------------------------- undo last action / reset folder
def _sorted_folder(tmp_path: Path):
    dl = tmp_path / "Downloads"
    dl.mkdir()
    other = tmp_path / "Desktop"
    other.mkdir()
    cfg = DropSortConfig(browser_link_hours=0, watch_dirs=[str(dl), str(other)], stability_wait_seconds=0, smart_pdf_rename=False)
    store = HistoryStore(db_path=tmp_path / "h.db")
    org = Organizer(cfg, store)
    # The user's own subfolder, with a file DropSort never touched.
    (dl / "Taxes").mkdir()
    (dl / "Taxes" / "keep.txt").write_text("mine")
    # One Organize run of three files (a batch) ...
    batch_files = [dl / "a.jpg", dl / "b.mp3", dl / "c.zip"]
    for f in batch_files:
        f.write_bytes(f.name.encode())
    org.organize_plans([org.plan_file(f) for f in batch_files])
    # ... then two files auto-sorted one at a time, the last one in another folder.
    (dl / "d.mp4").write_bytes(b"d")
    assert org.organize_file(dl / "d.mp4", check_stability=False)
    (other / "e.png").write_bytes(b"e")
    assert org.organize_file(other / "e.png", check_stability=False)
    return cfg, store, org, dl, other


def test_last_action_is_the_whole_batch_or_the_single_file(tmp_path: Path) -> None:
    cfg, store, org, dl, other = _sorted_folder(tmp_path)
    action = store.get_last_action()
    assert [r.filename for r in action] == ["e.png"]  # last thing was one auto-sorted file
    assert org.undo_move(action[0].id)[0]
    assert [r.filename for r in store.get_last_action()] == ["d.mp4"]
    assert org.undo_move(store.get_last_action()[0].id)[0]
    batch = store.get_last_action()
    assert sorted(r.filename for r in batch) == ["a.jpg", "b.mp3", "c.zip"]
    restored, failed, _ = org.undo_batch(batch[0].batch_id)
    assert (restored, failed) == (3, 0)
    assert store.get_last_action() == []
    store.close()


def test_reset_folder_restores_everything_and_removes_empty_sort_folders(tmp_path: Path) -> None:
    cfg, store, org, dl, other = _sorted_folder(tmp_path)
    moved_dirs = {Path(r.dest_path).parent for r in store.get_undoable_records_under(dl)}
    assert len(store.get_undoable_records_under(dl)) == 4
    # Finder litters folders with .DS_Store; that shouldn't keep an empty folder alive.
    some_dir = next(iter(moved_dirs))
    (some_dir / ".DS_Store").write_bytes(b"junk")
    # A file the user deleted after it was sorted can't come back.
    gone = next(r for r in store.get_undoable_records_under(dl) if r.filename == "c.zip")
    Path(gone.dest_path).unlink()

    restored, failed, msg = org.reset_folder(dl)
    assert (restored, failed) == (3, 1)
    assert "moved or deleted" in msg
    for name in ("a.jpg", "b.mp3", "d.mp4"):
        assert (dl / name).exists()
    assert (dl / "Taxes" / "keep.txt").read_text() == "mine"  # user's own folder untouched
    for d in moved_dirs:
        if d != Path(gone.dest_path).parent:
            assert not d.exists(), d
    assert dl.exists()
    # The other watched folder is left exactly as it was.
    assert not (other / "e.png").exists()
    assert len(store.get_undoable_records_under(other)) == 1
    assert org.reset_folder(dl)[0] == 0  # nothing left to reset
    store.close()


def test_reset_folder_from_the_window_pauses_auto_sort(tmp_path: Path) -> None:
    from PySide6.QtWidgets import QApplication

    from dropsort.ui.main_window import ConfirmDialog, DropSortMainWindow

    app = QApplication.instance() or QApplication([])
    with patch.object(DropSortConfig, "config_path", return_value=tmp_path / "cfg.json"):
        cfg, store, org, dl, other = _sorted_folder(tmp_path)
        cfg.onboarding_completed = cfg.privacy_consent_accepted = True
        cfg.auto_watch, cfg.start_at_login, cfg.auto_check_updates = True, False, False
        win = DropSortMainWindow(cfg, store, skip_splash=True)
        try:
            assert win.watcher.is_running
            with patch.object(ConfirmDialog, "ask", return_value=True):
                win._reset_folder(dl)
            assert not win.watcher.is_running and cfg.auto_sort_paused
            assert _wait_until(lambda: not (win._reset_worker and win._reset_worker.isRunning()))
            app.processEvents()
            for name in ("a.jpg", "b.mp3", "c.zip", "d.mp4"):
                assert (dl / name).exists()
            _wait_until(lambda: False, 1.0)  # give a (wrongly) running watcher time to act
            assert (dl / "a.jpg").exists()  # still paused, so nothing is re-sorted

            # Undo last action in the window: the last action is now the Desktop file.
            with patch.object(ConfirmDialog, "ask", return_value=True):
                win._undo_last_action()
            assert (other / "e.png").exists()
        finally:
            win.watcher.stop()
            win._quitting = True
            win.close()
            app.processEvents()
            store.close()


# ---------------------------------------------------------------- resume catches up
def test_resume_sorts_files_that_arrived_while_paused_but_not_older_ones(tmp_path: Path) -> None:
    import time as _time

    from PySide6.QtWidgets import QApplication

    from dropsort.ui.main_window import ConfirmDialog, DropSortMainWindow

    app = QApplication.instance() or QApplication([])
    dl = tmp_path / "Downloads"
    dl.mkdir()

    def make_cfg(**kw) -> DropSortConfig:
        return DropSortConfig(browser_link_hours=0, 
            watch_dirs=[str(dl)], onboarding_completed=True, privacy_consent_accepted=True,
            auto_watch=True, start_at_login=False, auto_check_updates=False,
            stability_wait_seconds=0, smart_pdf_rename=False, **kw,
        )

    with patch.object(DropSortConfig, "config_path", return_value=tmp_path / "cfg.json"):
        cfg = make_cfg()
        store = HistoryStore(db_path=tmp_path / "r1.db")
        win = DropSortMainWindow(cfg, store, skip_splash=True)
        try:
            win.watcher.stop()  # so the file below isn't sorted live
            already_there = dl / "already-there.txt"  # restored by a reset / undo, or never sorted
            already_there.write_text("old")
            os.utime(already_there, (1_000_000, 1_000_000))
            _time.sleep(1.3)  # not counted as arriving during the pause (creation time on macOS)
            win.watcher.start()
            win._snooze_watching(0)
            assert cfg.auto_sort_stopped_at > 0  # pausing records when sorting stopped
            during = [dl / "photo.jpg", dl / "song.mp3"]
            for f in during:
                f.write_bytes(f.name.encode())
            toasts = []
            with patch.object(win, "_show_toast", side_effect=lambda t, **k: toasts.append(t)):
                win._resume_watching()
            assert "sorting 2 files that arrived while paused" in toasts[-1]
            assert _wait_until(lambda: not any(f.exists() for f in during))
            assert already_there.exists()
            assert cfg.auto_sort_stopped_at == 0.0
        finally:
            win.watcher.stop()
            win._quitting = True
            win.close()
            app.processEvents()

        # Paused, app quit, files downloaded, app reopened, Resume pressed.
        cfg2 = make_cfg(auto_sort_paused=True, auto_sort_stopped_at=_time.time() - 5)
        (dl / "while-closed.zip").write_bytes(b"z")
        store = HistoryStore(db_path=tmp_path / "r2.db")
        win2 = DropSortMainWindow(cfg2, store, skip_splash=True)
        try:
            assert not win2.watcher.is_running
            assert _wait_until(lambda: False, 0.8) is False and (dl / "while-closed.zip").exists()
            win2._resume_watching()
            assert _wait_until(lambda: not (dl / "while-closed.zip").exists())
        finally:
            win2.watcher.stop()
            win2._quitting = True
            win2.close()
            app.processEvents()
            store.close()


def test_resume_after_reset_folder_does_not_resort_restored_files(tmp_path: Path) -> None:
    import time as _time

    from PySide6.QtWidgets import QApplication

    from dropsort.ui.main_window import ConfirmDialog, DropSortMainWindow

    app = QApplication.instance() or QApplication([])
    with patch.object(DropSortConfig, "config_path", return_value=tmp_path / "cfg.json"):
        cfg, store, org, dl, other = _sorted_folder(tmp_path)
        cfg.onboarding_completed = cfg.privacy_consent_accepted = True
        cfg.auto_watch, cfg.start_at_login, cfg.auto_check_updates = True, False, False
        _time.sleep(1.3)  # the sorted files were created well before the pause
        win = DropSortMainWindow(cfg, store, skip_splash=True)
        try:
            with patch.object(ConfirmDialog, "ask", return_value=True):
                win._reset_folder(dl)
            assert _wait_until(lambda: not (win._reset_worker and win._reset_worker.isRunning()))
            app.processEvents()
            assert cfg.auto_sort_stopped_at > 0
            new = dl / "new-download.pdf"
            new.write_bytes(b"%PDF-1.4 new")
            win._resume_watching()
            assert win._caught_up == 1  # found by the catch-up, not by luck
            assert _wait_until(lambda: not new.exists())  # the download is sorted ...
            for name in ("a.jpg", "b.mp3", "c.zip", "d.mp4"):
                assert (dl / name).exists(), name  # ... the restored files stay put
        finally:
            win.watcher.stop()
            win._quitting = True
            win.close()
            app.processEvents()
            store.close()


def test_primary_action_button_states() -> None:
    os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
    from PySide6.QtCore import QEvent, Qt
    from PySide6.QtGui import QFocusEvent
    from PySide6.QtWidgets import QApplication

    from dropsort.ui.theme import MACOS_DARK, MACOS_LIGHT
    from dropsort.ui.widgets import PrimaryActionButton

    app = QApplication.instance() or QApplication([])
    btn = PrimaryActionButton("Organize now", "organize", MACOS_LIGHT)
    clicks = []
    btn.clicked.connect(lambda: clicks.append(1))
    btn.resize(200, 36)

    # Collapsed: a 40px circle, expanded: fixed 36px height
    btn.set_collapsed(True)
    assert (btn.width(), btn.height()) == (40, 40)
    btn.set_collapsed(False)
    assert btn.height() == 36

    # Loading swallows clicks, swaps the accessible name, and restores afterwards
    btn.set_loading(True)
    assert btn.is_loading() and btn.accessibleName() == "Organizing…"
    btn.keyPressEvent(_key_event(Qt.Key.Key_Return))
    assert clicks == []
    btn.set_loading(False)
    assert btn.accessibleName() == "Organize now"
    btn.keyPressEvent(_key_event(Qt.Key.Key_Return))
    assert clicks == [1]

    # Focus ring only for keyboard focus (focus-visible semantics)
    btn.focusInEvent(QFocusEvent(QEvent.Type.FocusIn, Qt.FocusReason.MouseFocusReason))
    assert btn._focus_visible is False
    btn.focusInEvent(QFocusEvent(QEvent.Type.FocusIn, Qt.FocusReason.TabFocusReason))
    assert btn._focus_visible is True

    # Disabled fill is clearly muted versus rest, hover/press differ from rest
    rest, _ = btn._colors()
    btn._hover_t = 1.0
    hover, _ = btn._colors()
    btn._press_t = 1.0
    pressed, _ = btn._colors()
    assert len({rest.name(), hover.name(), pressed.name()}) == 3
    btn.setEnabled(False)
    disabled, _ = btn._colors()
    assert disabled.name() != rest.name()

    # Paints in every state and theme without errors
    for pal in (MACOS_LIGHT, MACOS_DARK):
        btn.set_palette(pal)
        for enabled, loading in ((True, False), (False, False), (True, True)):
            btn.setEnabled(enabled)
            btn.set_loading(loading)
            assert not btn.grab().isNull()
    app.processEvents()


def _key_event(key):
    from PySide6.QtCore import QEvent, Qt
    from PySide6.QtGui import QKeyEvent

    return QKeyEvent(QEvent.Type.KeyPress, key, Qt.KeyboardModifier.NoModifier)


def test_rich_tooltip_bubble_and_hint_badge_light_dark(tmp_path: Path) -> None:
    os.environ["QT_QPA_PLATFORM"] = "offscreen"
    from PySide6.QtCore import QEvent, QPoint
    from PySide6.QtGui import QHelpEvent
    from PySide6.QtWidgets import QApplication

    from dropsort.ui.main_window import DropSortMainWindow
    from dropsort.ui.widgets import RichTooltipBubble

    assert RichTooltipBubble.split_tooltip_text("Latest — Newest files first") == (
        "Latest",
        "Newest files first",
    )
    assert RichTooltipBubble.split_tooltip_text("Tooltip\nDetails line") == (
        "Tooltip",
        "Details line",
    )

    app = QApplication.instance() or QApplication([])
    dl = tmp_path / "Downloads"
    dl.mkdir()
    cfg = DropSortConfig(
        watch_dirs=[str(dl)],
        onboarding_completed=True,
        auto_watch=False,
        start_at_login=False,
        stability_wait_seconds=0,
    )
    store = HistoryStore(tmp_path / "tooltip.db")
    with patch.object(DropSortConfig, "config_path", return_value=tmp_path / "tip_cfg.json"):
        win = DropSortMainWindow(cfg, store, skip_splash=True)
        win.resize(1200, 800)  # regular breakpoint: expanded sidebar with tooltips
        win.show()
        app.processEvents()

        assert len(win._hint_badges) >= 2
        assert "#FFFFFF" in win.workspace_hint_btn.styleSheet()

        ev = QHelpEvent(
            QEvent.Type.ToolTip,
            QPoint(10, 10),
            win.workspace_hint_btn.mapToGlobal(QPoint(10, 10)),
        )
        handled = win.tooltip_manager.eventFilter(win.workspace_hint_btn, ev)
        assert handled is True
        bubble = win.tooltip_manager.bubble
        assert bubble.isVisible()
        assert bubble.title_lbl.text() == "Smart DropSort Tips"
        assert "drag & drop" in bubble.body_lbl.text().lower() or "drop files" in bubble.body_lbl.text().lower()
        assert "#111827" in bubble.title_lbl.styleSheet()
        assert not bubble.grab().isNull()

        # Switch to Dark mode and verify tooltip bubble + hint squircle colors adapt
        win._toggle_theme_quick()
        assert "#141518" in win.workspace_hint_btn.styleSheet()
        assert "#FFFFFF" in bubble.title_lbl.styleSheet()
        assert "#A1A1AA" in bubble.body_lbl.styleSheet()
        assert not bubble.grab().isNull()

        # Standard widget tooltip ("Title — Description") also renders via RichTooltipBubble
        nav_ev = QHelpEvent(
            QEvent.Type.ToolTip,
            QPoint(10, 10),
            win.nav_buttons[0].mapToGlobal(QPoint(10, 10)),
        )
        assert win.tooltip_manager.eventFilter(win.nav_buttons[0], nav_ev) is True
        assert bubble.title_lbl.text() == "Latest"
        assert "Newest organized files" in bubble.body_lbl.text()

        # Leave hides cleanly
        assert win.tooltip_manager.eventFilter(win.nav_buttons[0], QEvent(QEvent.Type.Leave)) is False
        assert not bubble.isVisible()

        win._quitting = True
        win.close()
        app.processEvents()


def test_git_checkout_update_when_already_on_release_with_local_edits(tmp_path: Path) -> None:
    import shutil
    import subprocess

    if not shutil.which("git"):
        pytest.skip("git not installed")
    from dropsort import updater

    def git(cwd: Path, *args: str) -> None:
        subprocess.run(
            ["git", "-c", "user.email=t@t", "-c", "user.name=t", "-c", "init.defaultBranch=main", *args],
            cwd=cwd, check=True, capture_output=True,
        )

    origin = tmp_path / "origin"
    origin.mkdir()
    git(origin, "init")
    (origin / "app.py").write_text("v1\n")
    git(origin, "add", ".")
    git(origin, "commit", "-m", "v1")
    git(origin, "tag", "v1.0.0")

    clone = tmp_path / "clone"
    git(tmp_path, "clone", str(origin), str(clone))
    (clone / "app.py").write_text("work in progress\n")  # uncommitted developer edit

    ok, msg = updater._update_git_checkout(clone, clone, "v1.0.0", "", None, 30.0)
    assert ok is True and "Already on v1.0.0" in msg
    assert (clone / "app.py").read_text() == "work in progress\n"  # edits untouched

    # A newer release with local edits is still refused, never overwriting work
    (origin / "app.py").write_text("v2\n")
    git(origin, "commit", "-am", "v2")
    git(origin, "tag", "v2.0.0")
    ok, msg = updater._update_git_checkout(clone, clone, "v2.0.0", "", None, 30.0)
    assert ok is False and "local changes" in msg
    assert (clone / "app.py").read_text() == "work in progress\n"


def test_filterable_data_table_search_filter_sort_pagination_and_actions(tmp_path: Path) -> None:
    os.environ["QT_QPA_PLATFORM"] = "offscreen"
    from PySide6.QtWidgets import QApplication

    from dropsort.ui.main_window import DropSortMainWindow

    dl = tmp_path / "Downloads"
    dl.mkdir()
    for i in range(9):
        _make_sample_pdf(dl / f"invoice_{i:02d}.pdf", "Invoice amount due")
    for i in range(3):
        _make_png(dl / f"photo_{i:02d}.png")

    cfg = DropSortConfig(
        watch_dirs=[str(dl)],
        onboarding_completed=True,
        auto_watch=False,
        start_at_login=False,
        stability_wait_seconds=0,
    )
    store = HistoryStore(tmp_path / "table.db")
    app = QApplication.instance() or QApplication([])
    with patch.object(DropSortConfig, "config_path", return_value=tmp_path / "tbl_cfg.json"):
        win = DropSortMainWindow(cfg, store, skip_splash=True)
        recs = win.organizer.organize_all()
        assert len(recs) == 12
        # Restore one record so table shows both Sorted & Restored statuses
        win.organizer.undo_move(recs[-1].id)

        win.show()
        win._set_latest_view_mode("table")
        app.processEvents()
        app.processEvents()
        tbl = win.latest_table
        assert win.latest_mode_stack.currentIndex() == 1
        assert len(tbl._filtered_rows) == 12

        # Geometry regression: columns match header X/width without overlap even with scrollbar
        first_row = tbl._rows_lay.itemAt(0).widget()
        assert first_row is not None
        for col_idx, col in enumerate(tbl._columns):
            hdr_rect = tbl._header_btns[col.key].geometry()
            cell_w = first_row.layout().itemAt(col_idx + 1).widget()
            cell_rect = cell_w.geometry()
            assert abs(hdr_rect.x() - cell_rect.x()) <= 1
            assert abs(hdr_rect.width() - cell_rect.width()) <= 1
        date_cell = first_row.layout().itemAt(5).widget()
        actions_cell = first_row.layout().itemAt(6).widget()
        assert date_cell.geometry().right() < actions_cell.geometry().left()
        assert "…" not in date_cell.text() and date_cell.text() == tbl._filtered_rows[0].cells["date"]

        # Pagination: 10 per page -> page 1 has 10 rows, page 2 has 2 rows
        assert tbl.pager_layout.count() == 2
        assert tbl._rows_lay.count() == 11  # 10 rows + stretch
        tbl.set_page(2)
        assert tbl._rows_lay.count() == 3  # 2 rows + stretch
        tbl.set_page(1)

        # Inline search filters rows cleanly
        tbl.search_input.setText("photo")
        app.processEvents()
        assert len(tbl._filtered_rows) == 3
        tbl.search_input.setText("")

        # Multi-facet Filter (Status & Category)
        tbl.set_filter(status="Restored")
        assert len(tbl._filtered_rows) == 1
        assert tbl.filter_btn.text() == "Filter (1)"
        tbl.set_filter(status="All", group="Images")
        assert len(tbl._filtered_rows) == 3
        tbl.set_filter("All", "All")
        assert tbl.filter_btn.text() == "Filter"

        # Column sorting asc/desc
        tbl.sort_by("name")
        assert "↑" in tbl._header_btns["name"].text()
        first_asc = tbl._filtered_rows[0].cells["name"]
        tbl.sort_by("name")
        assert "↓" in tbl._header_btns["name"].text()
        assert tbl._filtered_rows[0].cells["name"] >= first_asc

        # Select-all & bulk undo restores selected sorted files
        tbl.select_all_chk.setChecked(True)
        tbl._on_toggle_all(True)
        assert "12 files selected" in tbl.selection_lbl.text()
        assert not tbl.bulk_btn.isHidden()

        # Light & Dark mode rendering cleanly
        assert "#FFFFFF" in tbl.styleSheet()
        win._toggle_theme_quick()
        assert "#1C2029" in tbl.styleSheet()
        assert not tbl.grab().isNull()

        win._quitting = True
        win.close()
        app.processEvents()


def test_manage_folders_back_button_and_open_folder_controls(tmp_path: Path) -> None:
    os.environ["QT_QPA_PLATFORM"] = "offscreen"
    from unittest.mock import patch

    from PySide6.QtWidgets import QApplication

    from dropsort.ui.main_window import DropSortMainWindow

    app = QApplication.instance() or QApplication([])
    dl = tmp_path / "CustomDrop"
    dl.mkdir()
    extra = tmp_path / "WorkBox"
    extra.mkdir()

    cfg = DropSortConfig(
        watch_dirs=[str(dl), str(extra)],
        onboarding_completed=True,
        privacy_consent_accepted=True,
        user_name="Amit",
        auto_watch=False,
        start_at_login=False,
        stability_wait_seconds=0,
    )
    store = HistoryStore(db_path=tmp_path / "mf_test.db")
    with patch.object(DropSortConfig, "config_path", return_value=tmp_path / "mf_cfg.json"):
        win = DropSortMainWindow(cfg, store, skip_splash=True)
        assert win.root_stack.currentIndex() == 1

        # Manage folders opens directly in folder mode, and back returns cleanly to workspace
        win._reopen_folder_picker()
        assert win.root_stack.currentIndex() == 0
        assert win.onboarding_view._manage_mode is True
        assert win.onboarding_view.finish_btn.text() == "Save folders"
        assert not win.onboarding_view.back_btn.isHidden()

        win.onboarding_view.back_btn.click()
        app.processEvents()
        assert win.root_stack.currentIndex() == 1
        assert win.onboarding_view._manage_mode is False
        assert win.config.watch_dirs == [str(dl), str(extra)]
        assert win.config.user_name == "Amit"

        # Custom folders remain preserved in _populate_folder_rows during manage mode
        win._reopen_folder_picker()
        win.onboarding_view._populate_folder_rows([("CustomDrop", dl, 0), ("WorkBox", extra, 0)])
        assert [str(r.path) for r in win.onboarding_view._folder_rows if r.is_selected()] == [
            str(dl),
            str(extra),
        ]
        win.onboarding_view.finish_btn.click()
        app.processEvents()
        assert win.root_stack.currentIndex() == 1
        assert win.config.user_name == "Amit"

        # Open folder opens selected watched folder directly or warns cleanly if missing
        opened: List[Path] = []
        with patch("dropsort.ui.main_window.open_file", side_effect=lambda p: opened.append(p) or True):
            win._select_folder_filter(str(extra))
            win._open_active_folder()
            assert opened[-1] == extra

            win._select_folder_filter("All")
            win._open_active_folder()  # non-button call falls back cleanly to first watched folder
            assert opened[-1] == dl

        with patch("dropsort.ui.main_window.ConfirmDialog.notify") as mock_notify:
            win._open_folder_target(tmp_path / "DoesNotExist")
            assert mock_notify.called

        win._quitting = True
        win.close()
        app.processEvents()


def test_modern_dropdown_component_states_and_theme(tmp_path: Path) -> None:
    os.environ["QT_QPA_PLATFORM"] = "offscreen"
    from PySide6.QtWidgets import QApplication

    from dropsort.ui.main_window import DropSortMainWindow
    from dropsort.ui.theme import MACOS_DARK, MACOS_LIGHT
    from dropsort.ui.widgets import ModernDropdown

    app = QApplication.instance() or QApplication([])
    dd = ModernDropdown(MACOS_LIGHT, placeholder="Add tools")
    assert dd.currentIndex() == -1
    dd.addItem("Principle", "principle")
    dd.addItem("Sketch", "sketch")
    dd.addItem("Photoshop", "photoshop")
    dd.addItem("Framer", "framer")
    assert dd.count() == 4
    assert dd.currentIndex() == 0 and dd.currentData() == "principle"

    changed_indices: List[int] = []
    dd.currentIndexChanged.connect(changed_indices.append)

    dd.resize(220, 36)
    dd.show()
    dd.showPopup()
    app.processEvents()
    assert dd.isOpen()
    assert dd.view().count() == 4
    assert "#FFFFFF" in dd.view().styleSheet()

    # Selecting an option via the popup list emits signal and closes cleanly
    item = dd.view().item(3)
    dd._popup._on_item_clicked(item)
    app.processEvents()
    assert not dd.isOpen()
    assert dd.currentIndex() == 3
    assert dd.currentText() == "Framer"
    assert dd.currentData() == "framer"
    assert changed_indices == [3]

    # Dark theme updates trigger + popup card + view palette without error
    dd.apply_palette(MACOS_DARK)
    assert MACOS_DARK.bg_surface in dd.view().styleSheet()
    assert not dd.grab().isNull()
    dd.close()

    # Product integration: Settings dropdowns and DataTable page-size dropdown use ModernDropdown
    dl = tmp_path / "Drops"
    dl.mkdir()
    cfg = DropSortConfig(watch_dirs=[str(dl)], onboarding_completed=True, auto_watch=False, start_at_login=False)
    store = HistoryStore(db_path=tmp_path / "dd.db")
    win = DropSortMainWindow(cfg, store, skip_splash=True)
    for widget in (
        win.dup_combo,
        win.theme_combo,
        win.ai_depth_combo,
        win.custom_ext_cat_combo,
        win.installer_clean_combo,
        win.confirm_thresh_combo,
        win.latest_table.page_size_combo,
    ):
        assert isinstance(widget, ModernDropdown)
    win._quitting = True
    win.close()
    app.processEvents()



def test_all_notifications_use_glossy_folder_design() -> None:
    os.environ["QT_QPA_PLATFORM"] = "offscreen"
    from PySide6.QtWidgets import QApplication

    from dropsort.ui.dialogs import ConfirmDialog
    from dropsort.ui.theme import MACOS_DARK, MACOS_LIGHT
    from dropsort.ui.widgets import ToastBanner, UpdatePinnedBanner

    app = QApplication.instance() or QApplication([])

    for pal in (MACOS_LIGHT, MACOS_DARK):
        toast = ToastBanner(pal)
        toast.resize(340, 48)
        toast.show_message("Sorted 4 files", undo_cb=lambda: None)
        assert toast.folder_tone == "success"
        _bk, top_ok, _ = toast.folder_palette_for()
        assert top_ok.green() > top_ok.red()
        assert not toast.grab().isNull()

        toast.show_message("Failed to organize 2 file(s)")
        assert toast.folder_tone == "error"
        _bk2, top_err, _ = toast.folder_palette_for()
        assert top_err.red() > top_err.green()
        assert not toast.grab().isNull()

        toast.show_message("Auto-sort paused")
        assert toast.folder_tone == "info"
        _bk3, top_info, _ = toast.folder_palette_for()
        assert top_info.blue() > top_info.red()
        toast.close()

        banner = UpdatePinnedBanner(pal)
        banner.resize(620, 64)
        banner.show_update("v0.2.0", "Folder notifications")
        _bk4, top_amb, _ = banner.folder_palette_for()
        assert top_amb.red() > top_amb.blue()
        assert not banner.grab().isNull()
        banner.close()

        ok_dlg = ConfirmDialog(None, pal, "Connected", "Ollama ready.", tone="success", show_cancel=False)
        _bk5, d_ok, _ = ok_dlg.card.folder_palette_for()
        assert d_ok.green() > d_ok.red()
        assert not ok_dlg.grab().isNull()
        ok_dlg.close()

        err_dlg = ConfirmDialog(None, pal, "Failed", "Permission denied.", tone="warning", show_cancel=False)
        _bk6, d_err, _ = err_dlg.card.folder_palette_for()
        assert d_err.red() > d_err.green()
        assert not err_dlg.grab().isNull()
        err_dlg.close()


def test_module01_accuracy_attention_details_rename_favorites_and_pause(tmp_path: Path) -> None:
    os.environ["QT_QPA_PLATFORM"] = "offscreen"
    from PySide6.QtWidgets import QApplication

    from dropsort.ui.dialogs import FileDetailsDialog, NeedsAttentionDialog
    from dropsort.ui.main_window import DropSortMainWindow

    dl = tmp_path / "Downloads"
    dl.mkdir()
    missing_dir = tmp_path / "MissingDrive"  # intentionally absent -> Needs Attention

    cfg = DropSortConfig(
        watch_dirs=[str(dl), str(missing_dir)],
        onboarding_completed=True,
        auto_watch=False,
        start_at_login=False,
        stability_wait_seconds=0,
        use_ocr_fallback=False,
    )
    store = HistoryStore(tmp_path / "m01.db")
    app = QApplication.instance() or QApplication([])

    f1 = dl / "report.txt"
    f1.write_text("Quarterly summary", encoding="utf-8")
    amb = dl / "mystery.ts"
    amb.write_text("ambiguous ts", encoding="utf-8")

    with patch.object(DropSortConfig, "config_path", return_value=tmp_path / "m01_cfg.json"):
        win = DropSortMainWindow(cfg, store, skip_splash=True)
        recs = win.organizer.organize_all()
        assert len(recs) == 1
        rec = recs[0]
        stats = win.organizer.last_batch_stats
        assert stats["organized"] == 1 and stats["skipped"] >= 1 and stats["failed"] == 0

        # Repeated move to identical dest_path supersedes old row & never double-counts
        rec2 = store.record_move(
            filename=rec.filename,
            original_path=Path(rec.original_path),
            dest_path=Path(rec.dest_path),
            category=rec.category,
            subcategory=rec.subcategory,
            method=rec.method,
            confidence=rec.confidence,
            reason=rec.reason,
            file_size=rec.file_size,
            file_hash=rec.file_hash,
            source_root=Path(rec.source_root),
        )
        assert store.get_record(rec.id).undone is True
        assert store.get_analytics_summary()["total_sorted"] == 1
        assert store.get_analytics_summary()["total_bytes"] == rec.file_size

        # Rename safely on disk & update DB + search index
        ok, _ = win.organizer.rename_organized_record(rec2.id, "Q4_Report")
        assert ok
        updated = store.get_record(rec2.id)
        assert updated is not None and updated.filename == "Q4_Report.txt"
        assert Path(updated.dest_path).exists()

        # Favorites / Pinned filter
        assert store.toggle_favorite(rec2.id) is True
        assert len(store.get_latest(favorites_only=True)) == 1
        win._on_more_chip_selected(0, "__FAVORITES__")
        assert win._favorites_only is True
        assert "Pinned" in win.more_chips_btn.text()
        win._select_category_filter("All")

        # FileDetailsDialog renders cleanly for present file and disables disk actions when missing
        dlg_ok = FileDetailsDialog(
            win,
            win.palette,
            updated,
            True,
            "17 B",
            "Just now",
            {"open": lambda: None, "copy": lambda: None, "pin": lambda: None},
        )
        assert not dlg_ok.grab().isNull()
        dlg_ok.close()

        # Simulate external deletion -> reconcile flags missing & table disables Open/Undo
        Path(updated.dest_path).unlink()
        _checked, missing_cnt = store.reconcile_missing_files()
        assert missing_cnt == 1
        assert store.get_analytics_summary()["total_bytes"] == 0
        win._sync_latest_table()
        assert any(r.cells["status"] == "Missing" and r.actions == ("Details",) for r in win.latest_table._all_rows)

        # Needs Attention detects inaccessible watched dir & held ambiguous review item
        issues = win._collect_attention_issues()
        kinds = {i["kind"] for i in issues}
        assert "folder" in kinds and "review" in kinds
        na_dlg = NeedsAttentionDialog(win, win.palette, issues, lambda _iss: None)
        assert not na_dlg.grab().isNull()
        na_dlg.close()

        # Pause until tomorrow computes a valid future duration and status tooltip shows last sorted
        assert 60 <= win._seconds_until_tomorrow() <= 86400
        win._sync_watch_state()
        assert "Last sorted" in win.status_badge.toolTip()

        win._quitting = True
        win.close()
        app.processEvents()



def test_module02_modes_review_revalidation_conflicts_ai_and_temp_ignore(tmp_path: Path) -> None:
    os.environ["QT_QPA_PLATFORM"] = "offscreen"
    from PySide6.QtWidgets import QApplication

    from dropsort.classifier import ClassificationResult
    from dropsort.organizer import MovePlan, compute_plan_signature
    from dropsort.ui.dialogs import ConflictResolutionDialog, PlanReviewDialog
    from dropsort.ui.main_window import DropSortMainWindow
    from dropsort.ui.widgets import ModernDropdown
    from dropsort.watcher import DownloadsWatcher

    app = QApplication.instance() or QApplication([])

    dl = tmp_path / "Downloads"
    desk = tmp_path / "Desktop"
    dl.mkdir()
    desk.mkdir()

    cfg = DropSortConfig(
        watch_dirs=[str(dl), str(desk)],
        onboarding_completed=True,
        auto_watch=False,
        start_at_login=False,
        organization_mode="smart_review",
        other_folder="Other",
    )
    cfg.set_folder_mode(desk, "manual")
    assert cfg.get_effective_mode(dl) == "smart_review"
    assert cfg.get_effective_mode(desk) == "manual"
    cfg.set_folder_mode(desk, "global")
    assert cfg.get_effective_mode(desk) == "smart_review"

    store = HistoryStore(db_path=tmp_path / "mod2.db")
    org = Organizer(cfg, store)

    # 1) Smart Review holds fallback/unknown files when respect_mode=True while Manual holds everything
    img = dl / "photo.png"
    img.write_bytes(b"\x89PNG\r\n\x1a\n")
    weird = dl / "notes_random.customext999"
    weird.write_text("hello", encoding="utf-8")

    # Confident extension sorts automatically in smart_review; unknown extension routes to review_required
    out_meta: Dict[str, str] = {}
    rec_img = org.organize_file(img, check_stability=False, outcome=out_meta, respect_mode=True)
    assert rec_img is not None
    assert out_meta.get("status") == "moved"
    fallback_cls = ClassificationResult(
        category="Other",
        subcategory=None,
        relative_folder=Path("Other"),
        method="fallback",
        confidence=0.2,
        reason="Fallback",
    )
    can_auto, _why = org.can_auto_organize(weird, fallback_cls)
    assert can_auto is False
    out_weird_meta: Dict[str, str] = {}
    rec_weird = org.organize_file(weird, check_stability=False, outcome=out_weird_meta, respect_mode=True)
    assert rec_weird is None
    assert out_weird_meta.get("status") == "review_required"
    assert weird.exists()  # untouched in Downloads

    # Manual mode holds even confident extensions in DownloadsWatcher callback
    cfg.organization_mode = "manual"
    doc = dl / "invoice.pdf"
    doc.write_bytes(b"%PDF-1.4\n%test\n")
    reviewed_paths: list[str] = []
    watcher = DownloadsWatcher(
        organizer=org,
        on_organized=lambda _rec: None,
        on_review_needed=lambda p, _why: reviewed_paths.append(str(p)),
    )
    out_man_meta: Dict[str, str] = {}
    rec_man = watcher.organizer.organize_file(doc, check_stability=False, outcome=out_man_meta, respect_mode=True)
    assert rec_man is None
    assert out_man_meta.get("status") == "review_required"

    # 2) Pre-move revalidation checks: stale signature, outside-scope destination, missing source, symlink
    cfg.organization_mode = "smart_review"
    plan = org.plan_file(doc, dl)
    assert plan is not None
    plan.approved = True
    plan.plan_signature = compute_plan_signature(plan)
    ok, _msg = org.revalidate_plan(plan)
    assert ok is True

    # Mutate file after approval -> signature becomes stale and blocks move
    doc.write_bytes(b"%PDF-1.4\n%modified-content-longer\n")
    ok_stale, msg_stale = org.revalidate_plan(plan)
    assert ok_stale is False
    assert "modified" in msg_stale.lower()

    # Invalid outside-scope destination blocked
    bad_scope = MovePlan(
        source_path=doc,
        source_root=dl,
        dest_path=tmp_path / "OutsideScope" / "invoice.pdf",
        classification=plan.classification,
        file_size=doc.stat().st_size,
        mtime=doc.stat().st_mtime,
        approved=True,
    )
    bad_scope.plan_signature = compute_plan_signature(bad_scope)
    ok_scope, _ = org.revalidate_plan(bad_scope)
    assert ok_scope is False

    # Symlink blocked
    sym = dl / "link.pdf"
    sym.symlink_to(doc)
    sym_plan = MovePlan(
        source_path=sym,
        source_root=dl,
        dest_path=dl / "PDFs" / "link.pdf",
        classification=plan.classification,
        file_size=10,
        mtime=sym.lstat().st_mtime,
    )
    ok_sym, _ = org.revalidate_plan(sym_plan)
    assert ok_sym is False

    # Missing source blocked
    missing_plan = MovePlan(
        source_path=dl / "does_not_exist.pdf",
        source_root=dl,
        dest_path=dl / "PDFs" / "does_not_exist.pdf",
        classification=plan.classification,
        file_size=10,
        mtime=0.0,
    )
    ok_miss, _ = org.revalidate_plan(missing_plan)
    assert ok_miss is False

    # 3) Conflict detection when target already exists in destination
    pdfs_dir = dl / "PDFs"
    pdfs_dir.mkdir(parents=True, exist_ok=True)
    rep = dl / "report.pdf"
    rep.write_bytes(b"%PDF-1.4\n%new-report\n")
    (pdfs_dir / "report.pdf").write_bytes(b"%PDF-1.4\n%existing-report\n")
    conflict_plan = org.plan_file(rep, dl)
    if conflict_plan and conflict_plan.dest_path.parent != pdfs_dir:
        (conflict_plan.dest_path.parent).mkdir(parents=True, exist_ok=True)
        (conflict_plan.dest_path.parent / conflict_plan.source_path.name).write_bytes(b"%PDF-1.4\n%existing\n")
        conflict_plan = org.plan_file(rep, dl)
    assert conflict_plan is not None
    assert conflict_plan.status == "conflict"
    assert conflict_plan.conflict_existing_path

    # 4) Temporary 24h ignore + remove_ignore returns item on rescan without auto-moving
    cfg.add_temporary_ignore("report.pdf", hours=24.0)
    assert cfg.is_temporarily_ignored("report.pdf") is True
    scanned_names = {p.source_path.name for p in org.scan_plans()}
    assert "report.pdf" not in scanned_names

    cfg.remove_ignore("report.pdf")
    assert cfg.is_temporarily_ignored("report.pdf") is False
    assert rep.exists()  # remained untouched until explicit action
    rescanned_names = {p.source_path.name for p in org.scan_plans()}
    assert "report.pdf" in rescanned_names

    # 5) MainWindow + Settings Organization Mode + PlanReviewDialog + ConflictResolutionDialog UI
    win = DropSortMainWindow(cfg, store, skip_splash=True)
    assert isinstance(win.org_mode_combo, ModernDropdown)

    rev_dlg = PlanReviewDialog(
        win.palette,
        conflict_plan,
        win._destination_dropdown_options(),
        parent=win,
    )
    assert rev_dlg.learn_rule_chk.isChecked() is False
    rev_dlg.name_input.setText("Quarterly_Report.pdf")
    rev_dlg._finish("approve")
    assert rev_dlg.result_action == "approve"
    assert rev_dlg.selected_filename == "Quarterly_Report.pdf"
    assert rev_dlg.create_rule is False
    rev_dlg.close()

    conf_dlg = ConflictResolutionDialog(win.palette, conflict_plan, lambda: None, parent=win)
    assert not conf_dlg.grab().isNull()
    conf_dlg._pick("keep_both")
    assert conf_dlg.choice == "keep_both"
    conf_dlg.close()

    # Grouped review notification debounces rapid watcher events into a single notification
    win._on_watcher_review_needed(str(doc), "Manual approval required")
    win._on_watcher_review_needed(str(weird), "Manual approval required")
    assert len(win._pending_review_paths) == 2
    win._flush_grouped_review_notification()
    assert win._pending_review_paths == []

    win._quitting = True
    win.close()
    app.processEvents()




def test_module03_batch_undo_protection_conflicts_deps_journal_and_ui(tmp_path: Path) -> None:
    os.environ["QT_QPA_PLATFORM"] = "offscreen"
    from PySide6.QtWidgets import QApplication

    from dropsort.ui.dialogs import RestorationProtectionsDialog, UndoConflictDialog
    from dropsort.ui.main_window import DropSortMainWindow
    from dropsort.ui.widgets import ModernDropdown

    app = QApplication.instance() or QApplication([])

    dl = tmp_path / "Downloads"
    desk = tmp_path / "Desktop"
    dl.mkdir()
    desk.mkdir()
    preexisting_keep = dl / "Images"
    preexisting_keep.mkdir()  # existed prior to batch -> must not be deleted by batch undo

    files_dl = []
    for i in range(60):
        f = dl / f"photo_{i:03d}.png"
        f.write_bytes(b"\x89PNG\r\n\x1a\n")
        files_dl.append(f)
    files_desk = []
    for i in range(40):
        f = desk / f"doc_{i:03d}.txt"
        f.write_text(f"desk content {i}", encoding="utf-8")
        files_desk.append(f)

    cfg = DropSortConfig(browser_link_hours=0, 
        watch_dirs=[str(dl), str(desk)],
        onboarding_completed=True,
        auto_watch=False,
        start_at_login=False,
        stability_wait_seconds=0,
        restoration_protection_mode="until_manual",
        safe_desktop_documents_mode=False,
    )
    db_file = tmp_path / "mod3.db"
    store = HistoryStore(db_path=db_file)
    org = Organizer(cfg, store)

    # 1) 100-file single batch move across multiple folders + provenance folder tracking
    plans = org.scan_plans()
    assert len(plans) == 100
    records = org.organize_plans(plans)
    assert len(records) == 100
    batch_ids = {r.batch_id for r in records}
    assert len(batch_ids) == 1
    bid = next(iter(batch_ids))

    # Place an unrelated file in Desktop's Documents folder so that folder is retained on Undo
    unrelated = desk / "Documents" / "keep_me.txt"
    unrelated.parent.mkdir(parents=True, exist_ok=True)
    unrelated.write_text("unrelated", encoding="utf-8")

    restored, failed, _msg = org.undo_batch(bid)
    assert restored == 100 and failed == 0
    assert all(f.exists() for f in files_dl + files_desk)
    assert preexisting_keep.exists()  # pre-existing folder preserved
    assert unrelated.exists() and unrelated.parent.exists()  # folder with unrelated file preserved
    # Calling duplicate undo on already-restored batch does nothing harmful
    r2, f2, msg2 = org.undo_batch(bid)
    assert r2 == 0 and f2 == 0 and "no pending" in msg2.lower()

    # 2) Persistent restoration protection survives restart & blocks background auto-sort until cleared
    store.close()
    store = HistoryStore(db_path=db_file)
    org = Organizer(cfg, store)
    assert store.is_restoration_protected(files_dl[0]) is True
    out_meta: Dict[str, str] = {}
    assert org.organize_file(files_dl[0], check_stability=False, outcome=out_meta, respect_mode=True) is None
    assert files_dl[0].exists()
    # Explicit manual organize_plans clears protection
    manual_plan = org.plan_file(files_dl[0], dl)
    assert manual_plan is not None
    rec_manual = org.organize_plans([manual_plan])
    assert len(rec_manual) == 1
    assert store.is_restoration_protected(files_dl[0]) is False

    # 3) Partial restore + conflict resolution (keep_both) + modified content preservation + retry remaining
    store.clear_restoration_protections()
    f_edit = dl / "editable.txt"
    f_edit.write_text("v1 original", encoding="utf-8")
    f_conf = dl / "conflict.txt"
    f_conf.write_text("sorted copy", encoding="utf-8")
    f_miss = dl / "missing.txt"
    f_miss.write_text("ephemeral", encoding="utf-8")

    b_plans = [p for p in [org.plan_file(f_edit, dl), org.plan_file(f_conf, dl), org.plan_file(f_miss, dl)] if p]
    b_recs = org.organize_plans(b_plans)
    b_id = b_recs[0].batch_id

    # Edit sorted file in place (UN-09), place colliding file at original location (UN-07), delete missing file (UN-08)
    r_edit = next(r for r in b_recs if r.filename == "editable.txt")
    r_conf = next(r for r in b_recs if r.filename == "conflict.txt")
    r_miss = next(r for r in b_recs if r.filename == "missing.txt")
    Path(r_edit.dest_path).write_text("v2 user edited", encoding="utf-8")
    Path(r_conf.original_path).write_text("different user file", encoding="utf-8")
    Path(r_miss.dest_path).unlink()

    res_p, fail_p, _ = org.undo_batch(b_id, conflict_policy="block")
    assert res_p == 1 and fail_p == 2
    assert f_edit.read_text(encoding="utf-8") == "v2 user edited"  # edited content preserved
    assert Path(r_conf.original_path).read_text(encoding="utf-8") == "different user file"  # not overwritten

    # Retry remaining with keep_both restores only conflict -> 'conflict (Restored).txt', skips already undone editable.txt
    res_retry, fail_retry, _ = org.undo_batch(b_id, conflict_policy="keep_both")
    assert res_retry == 1 and fail_retry == 1
    assert (dl / "conflict (Restored).txt").exists()
    assert (dl / "conflict (Restored).txt").read_text(encoding="utf-8") == "sorted copy"

    # 4) Later dependent operation detection (UN-25)
    dep_file = dl / "chain.txt"
    dep_file.write_text("chain", encoding="utf-8")
    r1 = org.organize_plans([p for p in [org.plan_file(dep_file, dl)] if p])[0]
    r2_follow = store.record_move(
        filename="chain_renamed.txt",
        original_path=Path(r1.dest_path),
        dest_path=dl / "Documents" / "chain_renamed.txt",
        category="Documents",
        subcategory=None,
        method="manual",
        confidence=1.0,
        reason="Later rename",
        file_size=5,
        file_hash=r1.file_hash,
        source_root=dl,
        batch_id="laterbatch1",
        operation_type="rename",
        previous_operation_id=r1.id,
    )
    st_dep, why_dep, _ = org.validate_undo_record(r1)
    assert st_dep == "dependency"
    assert "later operation" in why_dep.lower()
    store.mark_undone(r2_follow.id)

    # 5) Outside-scope, disconnected drive & journal reconciliation checks (UN-11, UN-17, UN-18, UN-29)
    fake_ext = dl / "outside_test.txt"
    fake_ext.write_text("x", encoding="utf-8")
    bad_rec = store.record_move(
        filename="outside_test.txt",
        original_path=tmp_path / "UnauthorizedRoot" / "outside_test.txt",
        dest_path=fake_ext,
        category="Documents",
        subcategory=None,
        method="ext",
        confidence=1.0,
        reason="test",
        file_size=1,
        file_hash="abc",
        source_root=dl,
    )
    st_blk, _, _ = org.validate_undo_record(bad_rec)
    assert st_blk == "blocked"

    offline_rec = store.record_move(
        filename="usb_doc.pdf",
        original_path=Path("/Volumes/MissingUSBDrive_XY9/Drops/usb_doc.pdf"),
        dest_path=fake_ext,
        category="PDFs",
        subcategory=None,
        method="ext",
        confidence=1.0,
        reason="test",
        file_size=1,
        file_hash="abc",
        source_root=Path("/Volumes/MissingUSBDrive_XY9/Drops"),
    )
    st_unavail, _, _ = org.validate_undo_record(offline_rec)
    assert st_unavail == "unavailable"

    jid = store.log_recovery_entry("btest", bad_rec.id, "restore", str(tmp_path / "gone"), str(fake_ext))
    assert store.reconcile_recovery_journal() == 1
    assert store.get_incomplete_recovery_entries() == []
    assert store.get_record(bad_rec.id).undone is True
    assert jid > 0

    # Concurrent lock check
    org._active_undo_batches.add("locked_batch")
    rc, fc, mc = org.undo_batch("locked_batch")
    assert (rc, fc) == (0, 0) and "already running" in mc.lower()
    org._active_undo_batches.discard("locked_batch")

    # 6) CSV Export, History summary cards, Dialogs, and Settings controls
    csv_out = tmp_path / "history_export.csv"
    assert store.export_history_csv(csv_out) > 0
    assert "batch_id" in csv_out.read_text(encoding="utf-8")

    win = DropSortMainWindow(cfg, store, skip_splash=True)
    assert isinstance(win.restore_prot_combo, ModernDropdown)
    assert isinstance(win.history_retention_combo, ModernDropdown)
    for k in ("all", "sorted", "restored", "renamed", "issues", "trashed"):
        assert k in win.history_status_btns

    cdlg = UndoConflictDialog(win.palette, [(r_conf, {"same_content": False})], parent=win)
    assert not cdlg.grab().isNull()
    cdlg._pick("keep_both")
    assert cdlg.choice == "keep_both"
    cdlg.close()

    pdlg = RestorationProtectionsDialog(win.palette, store.list_restoration_protections(), lambda _p: None, lambda: None, parent=win)
    assert not pdlg.grab().isNull()
    pdlg.close()

    win._toggle_history_batch_collapse(b_id)
    assert b_id in win._collapsed_history_batches
    win._toggle_history_batch_collapse(b_id)
    assert b_id not in win._collapsed_history_batches

    win._quitting = True
    win.close()
    app.processEvents()




def test_module04_analytics_accuracy_storage_ai_reports_and_privacy(tmp_path: Path) -> None:
    os.environ["QT_QPA_PLATFORM"] = "offscreen"
    import zipfile as _zf
    from PySide6.QtWidgets import QApplication

    from dropsort.reports import ReportConfig, generate_report, sanitize_spreadsheet_cell
    from dropsort.ui.main_window import DropSortMainWindow

    app = QApplication.instance() or QApplication([])

    dl = tmp_path / "Downloads"
    sub_watch = dl / "Images"  # overlapping watched folder (ANV-26)
    dl.mkdir()
    sub_watch.mkdir()

    files = []
    for i in range(20):
        f = dl / f"asset_{i:02d}.png"
        f.write_bytes(b"\x89PNG\r\n\x1a\n" + b"x" * 92)
        files.append(f)

    cfg = DropSortConfig(
        watch_dirs=[str(dl), str(sub_watch)],
        onboarding_completed=True,
        auto_watch=False,
        start_at_login=False,
        stability_wait_seconds=0,
    )
    store = HistoryStore(db_path=tmp_path / "mod4.db")
    org = Organizer(cfg, store)

    # 1) Organize -> Undo -> Reorganize counts (ANV-01..03, ANV-07, ANV-26, ANV-27)
    recs1 = org.organize_plans([p for p in [org.plan_file(f, dl) for f in files] if p], trigger_type="auto")
    assert len(recs1) == 20
    s1 = store.get_module04_analytics(days=7, watch_dirs=cfg.watch_dirs)
    assert s1["files_organized"] == 20
    assert s1["unique_files_organized"] == 20
    assert s1["inventory"]["managed_files"] == 20
    assert s1["data_moved_bytes"] == 20 * 100
    assert s1["inventory"]["storage_footprint_bytes"] == 20 * 100  # overlapping folder not double-counted
    assert s1["automation_rate"] == 100.0
    assert s1["prev_period"]["files_organized"] == 0

    bid = recs1[0].batch_id
    r_cnt, fail_cnt, _ = org.undo_batch(bid)
    assert r_cnt == 20 and fail_cnt == 0
    s_after_undo = store.get_module04_analytics(days=7, watch_dirs=cfg.watch_dirs)
    assert s_after_undo["files_organized"] == 20  # historical preserved
    assert s_after_undo["inventory"]["managed_files"] == 0  # current inventory is 0 after Undo
    assert s_after_undo["undo_stats"]["files_restored"] == 20

    # Re-organize same 20 files -> 40 events, still 20 unique files, 20 managed footprint
    store.clear_restoration_protections()
    recs2 = org.organize_plans([p for p in [org.plan_file(f, dl) for f in files] if p], trigger_type="manual")
    assert len(recs2) == 20
    s2 = store.get_module04_analytics(days=7, watch_dirs=cfg.watch_dirs)
    assert s2["files_organized"] == 40
    assert s2["unique_files_organized"] == 20
    assert s2["inventory"]["managed_files"] == 20
    assert s2["inventory"]["storage_footprint_bytes"] == 20 * 100
    assert s2["data_moved_bytes"] == 40 * 100  # repeated moves add moved data, not current footprint

    # Delete 1 file externally -> removes from current inventory but keeps history (ANV-21)
    Path(recs2[0].dest_path).unlink()
    s_ext_del = store.get_module04_analytics(days=7, watch_dirs=cfg.watch_dirs)
    assert s_ext_del["files_organized"] == 40
    assert s_ext_del["inventory"]["managed_files"] == 19

    # 2) Failed operations & success rate (ANV-04)
    store.record_failed_operation(
        filename="locked_item.pdf",
        original_path=dl / "locked_item.pdf",
        error_code="locked",
        error_detail="File in use",
        source_root=dl,
        batch_id="bfail",
    )
    s_fail = store.get_module04_analytics(days=7, watch_dirs=cfg.watch_dirs)
    assert s_fail["failed_count"] == 1
    assert s_fail["files_organized"] == 40
    assert abs(float(s_fail["success_rate"]) - (40.0 / 41.0 * 100.0)) < 0.05
    assert ("locked", 1) in s_fail["failure_reasons"]

    # 3) AI Acceptance Rate vs pending exclusion (ANV-29: 75 accepted, 5 corrected, 10 pending -> 93.8%)
    ai_store = HistoryStore(db_path=tmp_path / "ai_acc.db")
    for i in range(75):
        ai_store.record_move(f"a_{i}.pdf", dl / f"a_{i}.pdf", dl / "PDFs" / f"a_{i}.pdf", "PDFs", "Tax", "ollama-nested", 0.88, "AI", 10, f"ah{i}", ai_decision="accepted")
    for i in range(5):
        ai_store.record_move(f"c_{i}.pdf", dl / f"c_{i}.pdf", dl / "PDFs" / f"c_{i}.pdf", "PDFs", "Tax", "ollama-nested", 0.88, "AI", 10, f"ch{i}", ai_decision="corrected")
    for i in range(10):
        ai_store.record_move(f"p_{i}.pdf", dl / f"p_{i}.pdf", dl / "PDFs" / f"p_{i}.pdf", "PDFs", "Tax", "ollama-nested", 0.88, "AI", 10, f"ph{i}", ai_decision="pending")
    ai_summary = ai_store.get_module04_analytics(days=7)
    assert ai_summary["ai_stats"]["decided_count"] == 80
    assert ai_summary["ai_stats"]["accepted_unchanged"] == 75
    assert abs(ai_summary["ai_stats"]["acceptance_rate"] - 93.75) < 0.01
    ai_store.close()

    # 4) Privacy & Formula Injection Sanitization across CSV, XLSX, and PDF (ANV-30, ANV-31, ANV-32)
    formula_rec = store.record_move(
        filename="=CMD('calc').pdf",
        original_path=dl / "=CMD('calc').pdf",
        dest_path=dl / "PDFs" / "=CMD('calc').pdf",
        category="PDFs",
        subcategory="General",
        method="pdf-rules",
        confidence=0.9,
        reason="Test formula name",
        file_size=42,
        file_hash="fh1",
        source_root=dl,
    )
    assert sanitize_spreadsheet_cell("=SUM(A1)") == "'=SUM(A1)"
    assert sanitize_spreadsheet_cell("+1+1") == "'+1+1"

    summary_full = store.get_module04_analytics(days=7, watch_dirs=cfg.watch_dirs)
    all_recs = store.get_latest(limit=500, status="all")

    csv_anon = tmp_path / "anon.csv"
    generate_report(csv_anon, summary_full, ReportConfig(fmt="csv", include_paths=False), records=all_recs)
    anon_txt = csv_anon.read_text(encoding="utf-8")
    assert "=CMD" not in anon_txt and "asset_00.png" not in anon_txt  # ANV-30 privacy default

    csv_det = tmp_path / "detailed.csv"
    generate_report(csv_det, summary_full, ReportConfig(fmt="csv", include_paths=True), records=all_recs)
    det_txt = csv_det.read_text(encoding="utf-8")
    assert "'=CMD('calc').pdf" in det_txt  # ANV-31 sanitized!

    xlsx_out = tmp_path / "report.xlsx"
    generate_report(xlsx_out, summary_full, ReportConfig(fmt="xlsx", include_paths=True), records=all_recs)
    assert xlsx_out.exists()
    with _zf.ZipFile(xlsx_out, "r") as zf:
        assert "xl/worksheets/sheet1.xml" in zf.namelist()
        sheet4_xml = zf.read("xl/worksheets/sheet4.xml").decode("utf-8")
        assert "'=CMD('calc').pdf" in sheet4_xml

    pdf_out = tmp_path / "report.pdf"
    generate_report(pdf_out, summary_full, ReportConfig(fmt="pdf", include_paths=False), records=all_recs)
    assert pdf_out.exists() and pdf_out.read_bytes().startswith(b"%PDF-")

    rep_id = store.record_report("workspace_summary", "Test Report", "Last 7 days", "All folders", "pdf", pdf_out)
    assert rep_id > 0 and store.list_reports()[0]["exists"] is True
    pdf_out.unlink()
    assert store.list_reports()[0]["exists"] is False  # ANV-32 missing report state

    # 5) 5-tab Analytics UI Light & Dark Modes (ANV-33)
    win = DropSortMainWindow(cfg, store, skip_splash=True)
    win._switch_page(3)
    for tab_idx in range(5):
        win.analytics_page.set_active_tab(tab_idx)
        app.processEvents()
        assert not win.analytics_page.grab().isNull()
    win._toggle_theme_quick()
    for tab_idx in range(5):
        win.analytics_page.set_active_tab(tab_idx)
        app.processEvents()
        assert not win.analytics_page.grab().isNull()
    win._quitting = True
    win.close()
    app.processEvents()




def test_module05_rules_engine_logic_conflicts_templates_learning_tester_and_ui(tmp_path: Path) -> None:
    os.environ["QT_QPA_PLATFORM"] = "offscreen"
    from PySide6.QtWidgets import QApplication

    from dropsort.classifier import inspect_file_route
    from dropsort.rules_engine import (
        AutomationRule,
        BUILTIN_RULE_TEMPLATES,
        ConditionGroup,
        RuleCondition,
        VAL_FALSE,
        VAL_TRUE,
        VAL_UNKNOWN,
        build_rule_from_template_entry,
        compare_rules_snapshot,
        detect_rule_conflicts,
        evaluate_condition_group,
        export_rules_json,
        import_rules_json,
        record_correction_pattern,
        resolve_dynamic_template,
        simulate_path,
        validate_rule,
    )
    from dropsort.ui.dialogs import ExtensionConflictDialog, VisualRuleBuilderDialog
    from dropsort.ui.main_window import DropSortMainWindow
    from dropsort.ui.theme import get_palette

    app = QApplication.instance() or QApplication([])

    dl = tmp_path / "Downloads"
    desk = tmp_path / "Desktop"
    dl.mkdir()
    desk.mkdir()

    # 1) Three-valued condition logic (RVAL-05..08, RVAL-37)
    cg_and = ConditionGroup(
        match="ALL",
        conditions=[
            RuleCondition("extension", "is", ".pdf"),
            RuleCondition("filename", "contains", "invoice"),
            RuleCondition("filename", "contains", "draft", negate=True),
        ],
    )
    assert evaluate_condition_group(cg_and, Path("Client_Invoice.pdf")) == VAL_TRUE
    assert evaluate_condition_group(cg_and, Path("Draft_Invoice.pdf")) == VAL_FALSE
    assert evaluate_condition_group(cg_and, Path("Invoice.xlsx")) == VAL_FALSE

    # Missing metadata returns UNKNOWN, never false match
    cg_meta = ConditionGroup(match="ALL", conditions=[RuleCondition("size_kb", "gt", "10")])
    assert evaluate_condition_group(cg_meta, Path("Hypothetical.pdf"), allow_disk_read=False) == VAL_UNKNOWN

    # Unsafe backtracking regex rejected safely
    bad_rx_rule = AutomationRule(
        rule_id="rx1",
        name="Unsafe regex",
        condition_group=ConditionGroup(match="ALL", conditions=[RuleCondition("filename", "regex", "(a+)+$")]),
        dest_template="Documents",
    )
    ok_rx, _ = validate_rule(bad_rx_rule)
    assert ok_rx is False

    # 2) Priority, folder-specific override, conflict detection, exclusions (RVAL-09..14, RVAL-18..19)
    r_folder = AutomationRule(
        rule_id="rf1",
        name="Desktop PDFs override",
        priority=30,
        scope_folders=[str(desk)],
        condition_group=ConditionGroup(match="ALL", conditions=[RuleCondition("extension", "is", ".pdf")]),
        dest_template="DesktopDocs",
    )
    r_global_high = AutomationRule(
        rule_id="rg1",
        name="Global tax invoices",
        priority=10,
        condition_group=ConditionGroup(
            match="ALL",
            conditions=[RuleCondition("extension", "is", ".pdf"), RuleCondition("filename", "contains", "tax")],
        ),
        dest_template="Finance/Invoices/{year}/{month}",
    )
    r_global_conflict = AutomationRule(
        rule_id="rg2",
        name="Competing tax archive",
        priority=10,
        condition_group=ConditionGroup(
            match="ALL",
            conditions=[RuleCondition("extension", "is", ".pdf"), RuleCondition("filename", "contains", "tax")],
        ),
        dest_template="Taxes/Archive",
    )
    assert len(detect_rule_conflicts([r_global_high, r_global_conflict])) == 1

    # Folder-specific wins in Desktop; conflict detected in Downloads when equal priority competes
    cfg_conflict = DropSortConfig(
        watch_dirs=[str(dl), str(desk)],
        onboarding_completed=True,
        auto_watch=False,
        start_at_login=False,
        custom_rules=[r_folder.to_dict(), r_global_high.to_dict(), r_global_conflict.to_dict()],
    )
    tax_dl = dl / "tax_2026.pdf"
    tax_dl.write_bytes(b"%PDF-1.4\ntax")
    tax_desk = desk / "tax_2026.pdf"
    tax_desk.write_bytes(b"%PDF-1.4\ntax")

    sim_conf = simulate_path(tax_dl, cfg_conflict, allow_disk_read=True)
    assert sim_conf.outcome == "conflict"
    res_desk, act_desk, _ = inspect_file_route(tax_desk, cfg_conflict)
    assert act_desk is None and res_desk is not None and res_desk.category == "DesktopDocs"

    # Excluded file matching active rule must stay untouched (RVAL-14)
    cfg_conflict.ignore_filenames = ["*tax*"]
    sim_excl = simulate_path(tax_dl, cfg_conflict, allow_disk_read=True)
    assert sim_excl.outcome == "excluded"

    # Dynamic path template safety & missing date variable check (RVAL-18..19)
    assert resolve_dynamic_template("../etc/passwd", tax_dl, "Documents")[0] is None
    assert resolve_dynamic_template("Finance/{year}", Path("Hypothetical.pdf"), "Finance", allow_disk_read=False)[0] is None
    ok_dyn, _ = resolve_dynamic_template("Finance/{year}/{month}", tax_dl, "Finance", allow_disk_read=True)
    assert ok_dyn is not None and len(ok_dyn.parts) == 3

    # 3) Before/after snapshot comparison + 1000-file dry-run leaves zero changes (RVAL-29)
    r_clean = AutomationRule(
        rule_id="rc1",
        name="Tax invoices",
        priority=10,
        condition_group=ConditionGroup(
            match="ALL",
            conditions=[RuleCondition("extension", "is", ".pdf"), RuleCondition("filename", "contains", "tax")],
        ),
        dest_template="Finance/Invoices",
    )
    cfg_before = DropSortConfig(watch_dirs=[str(dl)], onboarding_completed=True, auto_watch=False, start_at_login=False)
    cfg_after = DropSortConfig(watch_dirs=[str(dl)], onboarding_completed=True, auto_watch=False, start_at_login=False, custom_rules=[r_clean.to_dict()])
    diff = compare_rules_snapshot([tax_dl], cfg_before, cfg_after)
    assert diff["changed_count"] == 1
    assert tax_dl.exists()  # Dry-run never moved tax_dl

    # 4) JSON import validation (rejects unsafe rules; valid imports start inactive RU-036, RVAL-28)
    jpath = tmp_path / "rules.json"
    export_rules_json(jpath, cfg_after)
    imp_cfg = DropSortConfig(watch_dirs=[str(dl)])
    imp_cnt, rej_cnt, _ = import_rules_json(jpath, imp_cfg)
    assert imp_cnt == 1 and rej_cnt == 0
    assert imp_cfg.custom_rules[0]["enabled"] is False  # Inactive until user approves!

    bad_j = tmp_path / "bad_rules.json"
    bad_j.write_text('{"schema":"dropsort.rules.v1","rules":[{"rule_id":"b1","name":"Bad","dest_template":"../Outside","condition_group":{"match":"ALL","conditions":[{"field":"extension","operator":"is","value":".pdf"}]}}]}', encoding="utf-8")
    imp2, rej2, _ = import_rules_json(bad_j, imp_cfg)
    assert imp2 == 0 and rej2 == 1

    # 5) Learning suggestions + "Never suggest again" (RVAL-31, RVAL-32)
    l_cfg = DropSortConfig(watch_dirs=[str(dl)], learning_threshold=3)
    for idx in range(3):
        record_correction_pattern(l_cfg, f"Statement_2026_{idx}.pdf", ".pdf", "Finance", "Statements")
    assert len(l_cfg.rule_suggestions) == 1
    assert len(l_cfg.custom_rules) == 0  # Inactive suggestion only!

    # 6) Visual Rule Builder preserves Advanced conditions across Basic/Advanced toggle (RU-005) & Rules 6-tab UI
    adv_rule = AutomationRule(
        rule_id="adv1",
        name="Advanced invoice",
        priority=15,
        condition_group=ConditionGroup(
            match="ALL",
            conditions=[
                RuleCondition("extension", "is", ".pdf"),
                RuleCondition("filename", "contains", "invoice"),
                RuleCondition("size_kb", "gt", "5"),
            ],
            groups=[ConditionGroup(match="ANY", conditions=[RuleCondition("filename", "contains", "acme")])],
        ),
        dest_template="Finance/Invoices",
    )
    dlg = VisualRuleBuilderDialog(get_palette("light"), [str(dl)], existing_rule=adv_rule)
    dlg._toggle_mode()  # Advanced
    dlg._toggle_mode()  # Back to Basic
    assembled = dlg._assemble_rule()
    assert len(assembled.condition_group.conditions) == 3  # size_kb condition preserved!
    assert len(assembled.condition_group.groups) == 1  # nested group preserved!
    dlg.close()

    cdlg = ExtensionConflictDialog(get_palette("light"), ".zip", "Tools & Installers", "Archives")
    cdlg._pick("transfer")
    assert cdlg.choice == "transfer"
    cdlg.close()

    # MainWindow 6-tab Rules UI + Templates + Rule Tester + Version Rollback
    store = HistoryStore(db_path=tmp_path / "mod5.db")
    win = DropSortMainWindow(cfg_after, store, skip_splash=True)
    win._switch_page(4)
    for t_i in range(6):
        win._switch_rules_section(t_i)
        app.processEvents()
        assert not win.pages.currentWidget().grab().isNull()

    # Import template as inactive drafts & verify rollback
    win._import_builtin_template(BUILTIN_RULE_TEMPLATES[0])
    assert any(r.get("enabled") is False for r in win.config.custom_rules)

    win.tester_path_input.setText(str(tax_dl))
    win._run_rule_tester_simulation()
    assert "Finance/Invoices" in win.tester_trace_output.toPlainText()
    assert tax_dl.exists()

    # Dismiss suggestion permanently (RVAL-32)
    win.config.rule_suggestions = list(l_cfg.rule_suggestions)
    sid = win.config.rule_suggestions[0]["suggestion_id"]
    win._dismiss_rule_suggestion(str(sid), never_again=True)
    assert record_correction_pattern(win.config, "Statement_2026_9.pdf", ".pdf", "Finance", "Statements") is None

    win._quitting = True
    win.close()
    app.processEvents()



def test_responsive_text_scale_and_layout_helpers() -> None:
    os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
    from PySide6.QtCore import QSize
    from PySide6.QtGui import QFont
    from PySide6.QtWidgets import QApplication, QLabel

    from dropsort.ui import responsive as r

    app = QApplication.instance() or QApplication([])

    # Screen factor is gentle and clamped: small laptop < reference < large monitor
    small = r.screen_factor(QSize(1280, 720))
    ref = r.screen_factor(QSize(1440, 900))
    big = r.screen_factor(QSize(2560, 1440))
    assert small == r.SCREEN_FACTOR_MIN and ref == 1.0 and big == r.SCREEN_FACTOR_MAX
    assert r.total_factor(1.0, 120) == 1.2
    assert r.total_factor(r.SCREEN_FACTOR_MAX, 200) == r.TOTAL_FACTOR_MAX

    # QSS rewriting keeps other declarations and honours the floor
    css = "QLabel { color: red; font-size: 13px; } QPushButton { font-size:12.5px; }"
    out = r.scale_qss(css, 1.2)
    assert "font-size: 15.6px" in out and "font-size:15px" in out and "color: red" in out
    assert "font-size: 9px" in r.scale_qss("QLabel{font-size: 8px}", 0.9)

    # Not installed: no hooks, factor stays 1 and update() is a no-op
    assert r.update(user_pct=150) is False and r.current_factor() == 1.0

    try:
        r.install(user_pct=100)
        r._state["factor"] = 1.2
        lbl = QLabel("x")
        lbl.setStyleSheet("font-size: 10px;")
        assert lbl.styleSheet() == "font-size: 12px;"
        f = QFont()
        f.setPixelSize(10)
        assert f.pixelSize() == 12
        # Live change re-applies the original (unscaled) source, not the scaled one
        r._state["factor"] = 1.5
        r.restyle_all()
        assert lbl.styleSheet() == "font-size: 15px;"
    finally:
        r.uninstall()
    lbl2 = QLabel()
    lbl2.setStyleSheet("font-size: 10px;")
    assert lbl2.styleSheet() == "font-size: 10px;"

    # Breakpoints and window sizing never exceed the screen
    assert r.Breakpoint.for_width(900) is r.Breakpoint.COMPACT
    assert r.Breakpoint.for_width(1200) is r.Breakpoint.REGULAR
    assert r.Breakpoint.for_width(1800) is r.Breakpoint.WIDE
    tiny = QSize(700, 500)
    assert r.minimum_window_size(tiny) == QSize(700, 500)
    assert r.initial_window_size(tiny).width() <= 700
    assert r.initial_window_size(QSize(1440, 900), "1200x800") == QSize(1200, 800)
    assert r.initial_window_size(QSize(1440, 900), "3000x2000") == QSize(1440, 900)
    assert r.initial_window_size(QSize(1440, 900), "junk").width() == 1152

    # ElidedLabel shows "…" with a tooltip rather than clipping
    el = r.ElidedLabel("A fairly long subtitle that will not fit in a narrow header")
    el.show()
    el.resize(80, 20)
    app.processEvents()
    assert el.text().endswith("…") and el.fullText().startswith("A fairly long")
    assert el.toolTip() == el.fullText()
    el.resize(2000, 20)
    app.processEvents()
    assert el.text() == el.fullText() and el.toolTip() == ""
    app.processEvents()


def test_main_window_responsive_breakpoints(tmp_path: Path) -> None:
    os.environ["QT_QPA_PLATFORM"] = "offscreen"
    from PySide6.QtWidgets import QApplication

    from dropsort.ui.main_window import DropSortMainWindow

    app = QApplication.instance() or QApplication([])
    dl = tmp_path / "Downloads"
    dl.mkdir()
    cfg = DropSortConfig(
        watch_dirs=[str(dl)], onboarding_completed=True, auto_watch=False,
        start_at_login=False, stability_wait_seconds=0, auto_check_updates=False,
        sidebar_collapsed=False,
    )
    with patch.object(DropSortConfig, "config_path", return_value=tmp_path / "cfg.json"):
        win = DropSortMainWindow(cfg, HistoryStore(db_path=tmp_path / "resp.db"))
        win.resize(1200, 800)
        win.show()
        app.processEvents()
        assert win._sidebar_collapsed is False
        assert win.manage_folders_btn.text() == "Manage folders"

        # Compact: rail sidebar (not persisted), icon-only header actions, chips overflow
        win.resize(800, 600)
        app.processEvents()
        assert win._sidebar_collapsed is True and win._sidebar_auto_collapsed is True
        assert cfg.sidebar_collapsed is False  # automatic collapse is not saved
        assert win.manage_folders_btn.text() == "" and win.manage_folders_btn.toolTip() == "Manage folders"
        win.chips_bar_widget.resize(360, win.chips_bar_widget.height())
        win._reflow_chips()
        assert win._overflow_chip_cats, "narrow chip bar should push chips into More"
        assert not win.chip_buttons["All"].isHidden()
        win._populate_more_chips_menu()

        # Back to regular width: sidebar re-expands and labels return
        win.resize(1200, 800)
        app.processEvents()
        assert win._sidebar_collapsed is False
        assert win.manage_folders_btn.text() == "Manage folders"

        # A user's explicit collapse is respected and kept
        win._toggle_sidebar()
        win.resize(800, 600)
        app.processEvents()
        win.resize(1200, 800)
        app.processEvents()
        assert win._sidebar_collapsed is True and cfg.sidebar_collapsed is True
        win.close()


def test_settings_sections_states_wording_and_hidden_coffee(tmp_path: Path) -> None:
    os.environ["QT_QPA_PLATFORM"] = "offscreen"
    from PySide6.QtCore import Qt
    from PySide6.QtWidgets import QApplication

    from dropsort.ui.main_window import DropSortMainWindow
    from dropsort.ui.pages.settings_page import SETTINGS_SECTION_SPECS

    app = QApplication.instance() or QApplication([])
    dl = tmp_path / "Downloads"
    dl.mkdir()
    cfg = DropSortConfig(
        watch_dirs=[str(dl)], onboarding_completed=True, auto_watch=False,
        start_at_login=False, stability_wait_seconds=0, auto_check_updates=False,
    )
    with patch.object(DropSortConfig, "config_path", return_value=tmp_path / "cfg.json"):
        win = DropSortMainWindow(cfg, HistoryStore(db_path=tmp_path / "s.db"))
        win.resize(1200, 800)
        win.show()
        app.processEvents()

        # "Buy coffee" is hidden from the sidebar and Settings, but still safe to save
        assert win.coffee_btn.isHidden()
        assert win.coffee_btn.parent() is win.sidebar_body
        assert win.sidebar_body.layout().indexOf(win.coffee_btn) == -1
        win._save_settings()

        # Section names: clear, and "&" renders (escaped mnemonic)
        titles = [t for _k, t, _kw in SETTINGS_SECTION_SPECS]
        assert titles == [
            "General", "Profile & Appearance", "Watched Folders", "Sorting", "AI & Text Recognition",
            "Notifications", "Privacy & Safety", "Memory", "Performance", "Backup & Restore",
            "Keyboard Shortcuts", "Diagnostics", "About & Updates",
        ]
        btns = win.settings_nav_buttons
        assert btns[1].text() == "Profile && Appearance"

        # States: exactly one selected section, styled hover/pressed/selected/focus/disabled
        win._switch_settings_section(3)
        assert [b.property("active") for b in btns].count("true") == 1
        assert btns[3].property("active") == "true"
        css = win.styleSheet()
        for state in (
            "QPushButton#SubTabBtn:hover", "QPushButton#SubTabBtn:pressed",
            'QPushButton#SubTabBtn[active="true"]', "QPushButton#SubTabBtn:focus",
            "QPushButton#SubTabBtn:disabled",
        ):
            assert state in css, state
        assert all(b.styleSheet() == "" for b in btns)  # no inline override of the theme
        assert btns[0].focusPolicy() == Qt.FocusPolicy.TabFocus

        # Search narrows sections and reports results plainly
        win.settings_search_input.setText("quiet hours")
        app.processEvents()
        assert win.settings_search_count_lbl.text().endswith(("result", "results"))
        assert btns[5].isEnabled() and not btns[0].isEnabled()
        win.settings_search_input.setText("")

        # Wording spot-checks: plain language, no internal jargon in titles
        row_titles = [row._title.text() for row in win._setting_rows]
        for expected in ("Sort new files automatically", "Open at login", "Theme", "Sorting mode",
                         "Keep AI on this computer", "Reset all settings", "Software update"):
            assert expected in row_titles, expected
        assert not [t for t in row_titles if "SHA-256" in t or "SQLite" in t or "Obsidian" in t]
        assert "Support DropSort" not in row_titles
        win.close()


def test_dropdown_component_used_for_move_and_filter_menus(tmp_path: Path) -> None:
    os.environ["QT_QPA_PLATFORM"] = "offscreen"
    from PySide6.QtCore import QPoint, Qt
    from PySide6.QtGui import QColor
    from PySide6.QtWidgets import QApplication

    from dropsort.ui.data_table import FilterableDataTable, TableColumn, TableRow
    from dropsort.ui.theme import MACOS_LIGHT
    from dropsort.ui.widgets import FloatingDropdownPopup, populate_move_destinations

    app = QApplication.instance() or QApplication([])

    # Flat move list: plain categories, then headed groups, current checkmarked, trash last
    pop = FloatingDropdownPopup(MACOS_LIGHT, compact=True)
    targets = [("Images", []), ("PDFs", ["Receipts", "Travel"]), ("Archives", [])]
    populate_move_destinations(pop, targets, "PDFs", "Travel", include_trash=True)
    assert pop.option_values() == [
        ("move", "Images", None), ("move", "Archives", None),
        ("move", "PDFs", "Receipts"), ("move", "PDFs", "Travel"), ("trash",),
    ]
    assert pop._header_texts == ["PDFS"]
    lv = pop.list_view
    selectable = [lv.item(i) for i in range(lv.count()) if lv.item(i).flags() & Qt.ItemFlag.ItemIsSelectable]
    assert [i.text() for i in selectable] == ["Images", "Archives", "Receipts", "Travel", "Move to Trash…"]
    trash_item = selectable[-1]
    assert trash_item.foreground().color() == QColor("#D93025")
    picked = []
    pop.item_selected.connect(lambda _i, d: picked.append(d))
    pop.popup_at(QPoint(50, 50))
    app.processEvents()
    assert pop.isVisible() and lv.verticalScrollBar().maximum() == 0  # everything fits
    pop._on_item_clicked(selectable[2])
    assert picked == [("move", "PDFs", "Receipts")] and not pop.isVisible()

    # Table filter uses the dropdown with Status / Category sections
    table = FilterableDataTable(
        columns=[TableColumn("name", "File", stretch=1), TableColumn("status", "Status", width=100, stretch=0)],
        palette=MACOS_LIGHT,
    )
    table.set_rows([
        TableRow(row_id="1", cells={"name": "a.pdf", "status": "Organized"}, filter_group="PDFs"),
        TableRow(row_id="2", cells={"name": "b.png", "status": "Undone"}, filter_group="Images"),
    ])
    table.show()
    table._open_filter_menu()
    app.processEvents()
    fp = table._filter_popup
    assert isinstance(fp, FloatingDropdownPopup) and fp.isVisible()
    assert fp._header_texts == ["STATUS", "CATEGORY"]
    idx = fp.option_values().index(("group", "Images"))
    fp.item_selected.emit(idx, ("group", "Images"))
    assert table._group_filter == "Images" and table.filter_btn.text() == "Filter (1)"
    table._open_filter_menu()
    assert ("clear",) in table._filter_popup.option_values()
    table._filter_popup.item_selected.emit(0, ("clear",))
    assert table._group_filter == "All" and table.filter_btn.text() == "Filter"


def test_feed_and_table_context_menus_use_dropdown(tmp_path: Path) -> None:
    os.environ["QT_QPA_PLATFORM"] = "offscreen"
    from PySide6.QtCore import QPoint, Qt
    from PySide6.QtGui import QContextMenuEvent
    from PySide6.QtWidgets import QApplication

    from dropsort.ui.data_table import _TableRowWidget
    from dropsort.ui.main_window import DropSortMainWindow
    from dropsort.ui.widgets import FloatingDropdownPopup

    app = QApplication.instance() or QApplication([])
    dl = tmp_path / "Downloads"
    dest = dl / "PDFs" / "ticket.pdf"
    dest.parent.mkdir(parents=True)
    dest.write_bytes(b"%PDF")
    store = HistoryStore(db_path=tmp_path / "ctx.db")
    rec = store.record_move(
        filename="ticket.pdf", original_path=dl / "ticket.pdf", dest_path=dest, category="PDFs",
        subcategory=None, method="extension", confidence=0.9, reason="PDF", file_size=4,
        file_hash="h", source_root=dl,
    )
    rid = rec.id if hasattr(rec, "id") else int(rec)
    cfg = DropSortConfig(
        watch_dirs=[str(dl)], onboarding_completed=True, auto_watch=False,
        start_at_login=False, stability_wait_seconds=0, auto_check_updates=False,
    )
    with patch.object(DropSortConfig, "config_path", return_value=tmp_path / "cfg.json"):
        win = DropSortMainWindow(cfg, store)
        win.resize(1200, 800)
        win.show()
        app.processEvents()

        # Feed right-click: app dropdown with live and destructive actions
        win._open_latest_context_menu(rid, QPoint(100, 100))
        pop = win._active_action_popup
        assert isinstance(pop, FloatingDropdownPopup) and pop.isVisible()
        lv = pop.list_view
        labels = [lv.item(i).text() for i in range(lv.count()) if lv.item(i).text()]
        assert labels[0] == "File details…" and labels[-1] == "Move to Trash…"
        assert {"Open file", "Show in folder", "Move to…", "Undo move"} <= set(labels)
        pop.hide()

        # Missing file: open/rename/undo rows are disabled, trash is not offered
        dest.unlink()
        win._open_latest_context_menu(rid, QPoint(100, 100))
        lv = win._active_action_popup.list_view
        by_text = {lv.item(i).text(): lv.item(i) for i in range(lv.count()) if lv.item(i).text()}
        assert not (by_text["Open file"].flags() & Qt.ItemFlag.ItemIsEnabled)
        assert not (by_text["Undo move"].flags() & Qt.ItemFlag.ItemIsEnabled)
        assert "Move to Trash…" not in by_text
        win._active_action_popup._on_item_clicked(by_text["Open file"])  # disabled: no-op
        win._active_action_popup.hide()

        # Table rows forward right-clicks to the same menu
        got = []
        win.latest_table.context_menu_requested.connect(lambda r, p: got.append(r))
        row_w = win.latest_table.findChildren(_TableRowWidget)
        if row_w:
            ev = QContextMenuEvent(QContextMenuEvent.Reason.Mouse, QPoint(5, 5), QPoint(50, 50))
            row_w[0].contextMenuEvent(ev)
            assert got and win._active_action_popup.isVisible()
            win._active_action_popup.hide()
        else:
            win.latest_table.context_menu_requested.emit(str(rid), QPoint(50, 50))
            assert win._active_action_popup.isVisible()
            win._active_action_popup.hide()

        # Toolbar Undo menu: flat list with a "Reset a folder" section
        win._on_undo_btn_clicked()
        up = win._active_action_popup
        assert "RESET A FOLDER TO HOW IT WAS" in up._header_texts
        up.hide()
        win.close()


def test_history_alignment_batch_grouping_and_fitting_summary(tmp_path: Path) -> None:
    os.environ["QT_QPA_PLATFORM"] = "offscreen"
    from PySide6.QtCore import QRect
    from PySide6.QtWidgets import QApplication

    from dropsort.ui.list_views import HistoryDelegate
    from dropsort.ui.main_window import DropSortMainWindow
    from dropsort.ui.responsive import FittingLabel
    from dropsort.ui.theme import MACOS_LIGHT

    app = QApplication.instance() or QApplication([])

    # Summary shows the longest phrasing that fits, never a cut-off word
    lbl = FittingLabel()
    lbl.setVariants(["7 sorted · 1 restored · showing 7", "7 sorted · 1 restored", "7 sorted"])
    lbl.show()
    for width, expected in ((2000, "7 sorted · 1 restored · showing 7"), (5, "")):
        lbl.resize(width, 20)
        app.processEvents()
        assert lbl.text() == expected
    lbl.resize(lbl.fontMetrics().horizontalAdvance("7 sorted") + 10, 20)
    app.processEvents()
    assert lbl.text() == "7 sorted" and lbl.toolTip().startswith("7 sorted · 1 restored")

    # Batch "Undo" button spans the status + actions columns of the rows below
    d = HistoryDelegate(MACOS_LIGHT)
    rect = QRect(0, 0, 900, 44)
    cols = d._record_rects(rect)
    br = d._batch_btn_rect(rect)
    assert br.left() == cols["pill"].left() and br.right() == cols["undo"].right()

    # Batch members are flagged for the grouping rail; standalone rows are not
    dl = tmp_path / "Downloads"
    dl.mkdir()
    store = HistoryStore(db_path=tmp_path / "hist.db")
    for i, (name, batch) in enumerate((("a.png", "B1"), ("b.png", "B1"), ("c.zip", ""))):
        dest = dl / "Images" / name
        dest.parent.mkdir(parents=True, exist_ok=True)
        dest.write_bytes(b"x")
        store.record_move(
            filename=name, original_path=dl / name, dest_path=dest, category="Images", subcategory=None,
            method="extension", confidence=0.9, reason="Image", file_size=1, file_hash=f"h{i}",
            source_root=dl, batch_id=batch,
        )
    cfg = DropSortConfig(
        watch_dirs=[str(dl)], onboarding_completed=True, auto_watch=False,
        start_at_login=False, stability_wait_seconds=0, auto_check_updates=False,
    )
    with patch.object(DropSortConfig, "config_path", return_value=tmp_path / "cfg.json"):
        win = DropSortMainWindow(cfg, store)
        win.resize(1200, 800)
        win.show()
        win._switch_page(2)
        app.processEvents()
        win._refresh_history()
        entries = win.history_list_view.model_ref.entries if hasattr(win.history_list_view, "model_ref") \
            else win.history_list_view.model().entries
        recs = [e for e in entries if e.kind == "record"]
        by_name = {e.record.filename: e for e in recs}
        assert by_name["a.png"].in_batch and by_name["b.png"].in_batch
        assert not by_name["c.zip"].in_batch
        assert sum(1 for e in recs if e.in_batch and e.batch_end) == 1
        assert "sorted" in win.history_summary_lbl.variants()[0]
        assert "ops" not in win.history_summary_lbl.variants()[0]
        win.close()


def test_chip_width_stable_when_active_and_chipbar_overflow() -> None:
    os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
    from PySide6.QtWidgets import QApplication, QWidget

    from dropsort.ui.theme import MACOS_LIGHT, build_stylesheet
    from dropsort.ui.widgets import ChipBar, ChipButton

    app = QApplication.instance() or QApplication([])
    host = QWidget()
    host.setStyleSheet(build_stylesheet(MACOS_LIGHT))

    bar = ChipBar(MACOS_LIGHT, parent=host)
    labels = ["All activity", "Sorted", "Restored", "Renamed", "Issues", "Storage & Files"]
    clicked = []
    chips = []
    for lbl in labels:
        c = ChipButton(lbl)
        c.setProperty("active", "false")
        c.clicked.connect(lambda _=False, l=lbl: clicked.append(l))
        bar.add_chip(c)
        chips.append(c)
    host.show()

    # "&" is literal, and the label is never squeezed below its bold text width
    assert chips[-1].label() == "Storage & Files" and chips[-1].text() == "Storage && Files"
    rest_w = chips[2].sizeHint().width()
    chips[2].setProperty("active", "true")
    chips[2].style().unpolish(chips[2])
    chips[2].style().polish(chips[2])
    assert chips[2].sizeHint().width() == rest_w  # selecting doesn't change width
    assert chips[2].minimumSizeHint().width() == rest_w

    # Wide: everything visible, no More
    bar.resize(2000, 29)
    app.processEvents()
    assert not bar.hidden_chips() and bar.more_btn.isHidden()

    # Narrow: overflow moves into More, first chip always stays, no chip is clipped
    bar.resize(260, 29)
    app.processEvents()
    hidden = bar.hidden_chips()
    assert hidden and not chips[0].isHidden() and not bar.more_btn.isHidden()
    for c in chips:
        if not c.isHidden():
            assert c.width() >= c.sizeHint().width()

    # Active chip hidden -> More shows its label and active state; picking from More clicks it
    assert chips[2] in hidden
    assert bar.more_btn.label() == "Restored ›" and bar.more_btn.property("active") == "true"
    bar._open_more()
    vals = bar._popup.option_values()
    bar._on_more_selected(0, vals[-1])
    assert clicked[-1] == labels[vals[-1]]
    bar._popup.hide()
    host.close()


def test_preview_selection_buttons_disabled_without_pending_files(tmp_path: Path) -> None:
    os.environ["QT_QPA_PLATFORM"] = "offscreen"
    from PySide6.QtWidgets import QApplication

    from dropsort.ui.main_window import DropSortMainWindow
    from dropsort.ui.theme import MACOS_LIGHT, build_stylesheet

    app = QApplication.instance() or QApplication([])
    # Qt ignores `opacity` in QSS; every button style needs a real disabled rule
    qss = build_stylesheet(MACOS_LIGHT)
    assert "opacity" not in qss
    for name in ("PrimaryBtn", "TextBtn", "OutlinedBtn"):
        assert f"QPushButton#{name}:disabled" in qss

    dl = tmp_path / "Downloads"
    dl.mkdir()
    cfg = DropSortConfig(
        watch_dirs=[str(dl)], onboarding_completed=True, auto_watch=False,
        start_at_login=False, stability_wait_seconds=0, auto_check_updates=False,
    )
    with patch.object(DropSortConfig, "config_path", return_value=tmp_path / "cfg.json"):
        win = DropSortMainWindow(cfg, HistoryStore(db_path=tmp_path / "hist.db"))
        # The startup scan fires ~60 ms after construction and rewrites the summary;
        # let it finish first so slow machines don't race the assertions below.
        import time

        deadline = time.monotonic() + 10
        while time.monotonic() < deadline:
            app.processEvents()
            worker = win._scan_worker
            if worker is not None and not worker.isRunning():
                break
            time.sleep(0.02)
        app.processEvents()
        win._render_dry_run_plans([])
        app.processEvents()
        for btn in (win.select_all_btn, win.trash_selected_btn, win.apply_selected_btn):
            assert not btn.isEnabled()
            assert btn.toolTip() == "No pending files"
        assert win.dry_run_summary.text().startswith("No pending files")
        win.close()


def test_latest_table_undo_confirms_like_feed(tmp_path: Path) -> None:
    os.environ["QT_QPA_PLATFORM"] = "offscreen"
    from PySide6.QtWidgets import QApplication

    from dropsort.ui.dialogs import ConfirmDialog
    from dropsort.ui.main_window import DropSortMainWindow

    app = QApplication.instance() or QApplication([])
    dl = tmp_path / "Downloads"
    dl.mkdir()
    store = HistoryStore(db_path=tmp_path / "hist.db")
    ids = []
    for name in ("a.png", "b.png"):
        dest = dl / "Images" / name
        dest.parent.mkdir(parents=True, exist_ok=True)
        dest.write_bytes(b"x")
        rec = store.record_move(
            filename=name, original_path=dl / name, dest_path=dest, category="Images", subcategory=None,
            method="extension", confidence=0.9, reason="Image", file_size=1, file_hash=name, source_root=dl,
        )
        ids.append(rec.id if hasattr(rec, "id") else rec)
    cfg = DropSortConfig(
        watch_dirs=[str(dl)], onboarding_completed=True, auto_watch=False,
        start_at_login=False, stability_wait_seconds=0, auto_check_updates=False,
    )
    with patch.object(DropSortConfig, "config_path", return_value=tmp_path / "cfg.json"):
        win = DropSortMainWindow(cfg, store)
        # Declining the confirmation leaves the file where it is
        with patch.object(ConfirmDialog, "ask", return_value=False) as ask:
            win._on_latest_table_action(str(ids[0]), "Undo")
            win._on_latest_table_bulk_undo([str(ids[1])])
        assert ask.call_count == 2
        assert not store.get_record(ids[0]).undone and not store.get_record(ids[1]).undone
        # Confirming restores both
        with patch.object(ConfirmDialog, "ask", return_value=True):
            win._on_latest_table_action(str(ids[0]), "Undo")
            win._on_latest_table_bulk_undo([str(ids[1])])
        assert store.get_record(ids[0]).undone and (dl / "a.png").exists()
        assert store.get_record(ids[1]).undone and (dl / "b.png").exists()
        app.processEvents()
        win.close()


def test_browser_link_keeps_sorted_download_openable(tmp_path: Path) -> None:
    """A sorted download can still be opened at the path the browser saved it to."""
    import stat as _stat
    import sys as _sys
    import time as _time

    dl = tmp_path / "Downloads"
    dl.mkdir()
    cfg = DropSortConfig(watch_dir=str(dl), stability_wait_seconds=0, browser_link_hours=24)
    store = HistoryStore(db_path=tmp_path / "db" / "history.db")
    org = Organizer(cfg, store)

    saved = dl / "invoice.pdf"  # where the browser saved it
    saved.write_bytes(b"%PDF-1.4 invoice")
    rec = org.organize_file(saved, check_stability=False)
    assert rec is not None and Path(rec.dest_path) != saved

    # The browser's path still opens the same bytes, via a link DropSort owns
    assert saved.is_symlink() and saved.read_bytes() == b"%PDF-1.4 invoice"
    assert org.browser_links.owns(saved)
    if _sys.platform == "darwin":
        assert os.lstat(saved).st_flags & _stat.UF_HIDDEN  # invisible in Finder

    # The link is never treated as a new file to sort
    assert all(p.source_path != saved for p in org.scan_plans())
    assert org.organize_file(saved, check_stability=False) is None

    # Rename and move keep the link pointing at the file
    ok, _ = org.rename_organized_record(rec.id, "invoice-march.pdf")
    assert ok and saved.read_bytes() == b"%PDF-1.4 invoice"
    ok, _ = org.reclassify_move(rec.id, "Documents", None)
    assert ok and saved.read_bytes() == b"%PDF-1.4 invoice"
    moved_to = Path(store.get_record(rec.id).dest_path)
    assert Path(os.readlink(saved)) == moved_to

    # Undo: the link is not a "file already exists" conflict, and the real file returns
    status, _reason, _d = org.validate_undo_record(store.get_record(rec.id))
    assert status == "ready"
    ok, _ = org.undo_move(rec.id)
    assert ok and saved.exists() and not saved.is_symlink()
    assert saved.read_bytes() == b"%PDF-1.4 invoice" and not moved_to.exists()
    assert not org.browser_links.links()

    # Trash removes the link too
    t = dl / "photo.png"
    t.write_bytes(b"png")
    rec2 = org.organize_file(t, check_stability=False)
    assert t.is_symlink()
    with patch("dropsort.organizer.move_to_trash", side_effect=lambda p: (Path(p).unlink(), (True, "ok"))[1]):
        ok, _ = org.trash_organized_record(rec2.id)
    assert ok and not t.is_symlink() and not t.exists()

    # Expiry removes links; a user's own symlink is never touched
    z = dl / "notes.zip"
    z.write_bytes(b"zip")
    org.organize_file(z, check_stability=False)
    mine = dl / "my-link"
    mine.symlink_to(tmp_path)
    assert org.browser_links.prune(24 * 3600) == 0 and z.is_symlink()
    assert org.browser_links.prune(24 * 3600, now=_time.time() + 25 * 3600) == 1
    assert not z.is_symlink() and mine.is_symlink()

    # Off: no link is left
    cfg.browser_link_hours = 0
    off = dl / "song.mp3"
    off.write_bytes(b"mp3")
    org.organize_file(off, check_stability=False)
    assert not off.exists() and not off.is_symlink()

    # Old files (not a fresh download) don't get a link
    cfg.browser_link_hours = 1
    old = dl / "old.txt"
    old.write_bytes(b"old")
    os.utime(old, (1000, 1000))
    org.organize_file(old, check_stability=False)
    assert not old.is_symlink()

    # The registry survives a restart
    w = dl / "w.docx"
    w.write_bytes(b"docx")
    org.organize_file(w, check_stability=False)
    assert Organizer(cfg, store).browser_links.owns(w)


def test_update_check_uses_service_then_github_and_only_trusts_github_links(tmp_path: Path) -> None:
    from dropsort import updater

    gh = "https://github.com/amitdhiman07/DropSort/releases/download/v9.0.0/"
    release = {
        "tag_name": "v9.0.0",
        "body": "New things",
        "assets": [
            {"name": "dropsort-update.zip", "browser_download_url": gh + "dropsort-update.zip"},
            {"name": "dropsort-update.zip.sha256", "browser_download_url": gh + "dropsort-update.zip.sha256"},
        ],
    }
    asked: list = []

    def fetch(answers):
        def _f(url, timeout=5.0, **_kw):
            asked.append(url)
            return answers.get("service" if "counter.example" in url else "github")
        return _f

    with patch.object(updater, "UPDATE_SERVICE_URL", "https://counter.example/"):
        # 1. The service answers: GitHub isn't asked
        with patch.object(updater, "_fetch_json", side_effect=fetch({"service": release})):
            info = updater.check_for_updates(tmp_path, current_version="1.0.0")
        assert info.available and info.download_url == gh + "dropsort-update.zip"
        assert asked == ["https://counter.example/v1/releases/latest"]

        # 2. Service down: falls back to GitHub
        asked.clear()
        with patch.object(updater, "_fetch_json", side_effect=fetch({"service": None, "github": release})):
            info = updater.check_for_updates(tmp_path, current_version="1.0.0")
        assert info.available
        assert asked == [
            "https://counter.example/v1/releases/latest",
            "https://api.github.com/repos/amitdhiman07/DropSort/releases/latest",
        ]

        # 3. Download links that don't point at this repo's GitHub releases are never offered
        for bad in ("https://evil.example/dropsort-update.zip",
                    "https://github.com/someone-else/DropSort/releases/download/v9.0.0/dropsort-update.zip",
                    gh + "../../../x/dropsort-update.zip"):
            tampered = {**release, "assets": [{**release["assets"][0], "browser_download_url": bad}, release["assets"][1]]}
            with patch.object(updater, "_fetch_json", side_effect=fetch({"service": tampered})):
                info = updater.check_for_updates(tmp_path, current_version="1.0.0")
            assert info is not None and not info.available, bad

    # 4. Not set up: GitHub directly, exactly as before
    asked.clear()
    with patch.object(updater, "UPDATE_SERVICE_URL", ""), \
         patch.object(updater, "_fetch_json", side_effect=fetch({"github": release})):
        assert updater.check_for_updates(tmp_path, current_version="1.0.0").available
    assert asked == ["https://api.github.com/repos/amitdhiman07/DropSort/releases/latest"]
