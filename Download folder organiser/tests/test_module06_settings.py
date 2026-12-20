"""Module 06 Settings & Preferences comprehensive validation tests."""

from __future__ import annotations

import json
import os
from datetime import datetime
from pathlib import Path
from unittest.mock import patch

from dropsort import pdf_analyzer
from dropsort.config import DropSortConfig
from dropsort.organizer import Organizer
from dropsort.settings_service import (
    check_low_disk_guard,
    collect_system_health_diagnostics,
    create_verified_backup,
    export_sanitized_diagnostics,
    factory_reset_config,
    inspect_ocr_status,
    reset_settings_section,
    restore_verified_backup,
    sanitize_diagnostic_text,
    verify_backup_bundle,
)
from dropsort.storage import HistoryStore
from dropsort.ui.shortcuts import detect_shortcut_conflicts, shortcut_label


def test_module06_settings_sections_privacy_ai_ocr_backups_health_and_shortcuts(tmp_path: Path) -> None:
    """Module 06 end-to-end validation: local AI boundaries, OCR readiness, content indexing off/purge,
    quiet hours, verified SQLite online backup/restore, section/factory reset, sanitized diagnostics,
    OS shortcut conflict validation, Ctrl+Z text-edit guard, and 12-section Settings UI."""
    os.environ["QT_QPA_PLATFORM"] = "offscreen"
    from PySide6.QtWidgets import QApplication
    from dropsort.ui.main_window import DropSortMainWindow

    dl = tmp_path / "Downloads"
    dl.mkdir()
    cfg_file = tmp_path / "cfg.json"
    db_file = tmp_path / "mod6.db"
    bk_dir = tmp_path / "backups"

    cfg = DropSortConfig(
        watch_dirs=[str(dl)],
        onboarding_completed=True,
        auto_watch=False,
        start_at_login=False,
        stability_wait_seconds=0,
        local_only_ai=True,
        ollama_url="https://remote-cloud.example.com:11434",
        persistent_content_indexing=False,
        quiet_hours_enabled=True,
        quiet_hours_start="22:00",
        quiet_hours_end="07:00",
    )
    assert cfg.safe_save(cfg_file) == (True, "")

    # SVAL-45: atomic failure retains intact existing config file
    with patch("dropsort.config.os.replace", side_effect=OSError("Disk full")):
        ok_save, err_save = cfg.safe_save(cfg_file)
        assert not ok_save and "Disk full" in err_save
    assert json.loads(cfg_file.read_text(encoding="utf-8"))["local_only_ai"] is True

    # SVAL-10 & SVAL-11: Local-only AI enforcement blocks remote endpoint unless disabled + allowlisted
    allowed, _ = cfg.is_ai_endpoint_allowed()
    assert not allowed
    ok_probe, msg_probe = pdf_analyzer.test_ollama_connection(cfg.ollama_url, "llama3.2", local_only_ai=True)
    assert not ok_probe and "Blocked" in msg_probe
    cfg.local_only_ai = False
    cfg.authorized_remote_endpoints = ["https://remote-cloud.example.com:11434"]
    assert cfg.is_ai_endpoint_allowed()[0] is True
    assert cfg.is_ai_endpoint_allowed("http://127.0.0.1:11434")[0] is True

    # SVAL-15 & SVAL-16: Requested vs Available state for OCR
    with patch("dropsort.settings_service.shutil.which", return_value=None):
        ocr_missing = inspect_ocr_status(cfg)
        assert ocr_missing["requested"] is True and ocr_missing["effective"] is False
        assert ocr_missing["state"] == "Setup Required"
        cfg.use_ocr_fallback = False
        assert inspect_ocr_status(cfg)["state"] == "Disabled"

    # SVAL-19 & SVAL-20: Persistent content indexing off + purge
    store = HistoryStore(db_path=db_file)
    org = Organizer(cfg, store)
    doc = dl / "PrivateTax.pdf"
    doc.write_bytes(b"%PDF-1.4\n1 0 obj\n<< /Type /Catalog >>\nendobj\ntrailer\n<< /Root 1 0 R >>\n%%EOF\n")
    plan = org.plan_file(doc)
    assert plan is not None
    plan.classification.content_text = "Confidential salary tax details 998877"
    rec = org.execute_plan(plan)
    assert rec is not None
    assert store.get_content_index_count() == 0  # not indexed while persistent_content_indexing=False!
    store.index_record_content(rec.id, rec.filename, "Indexed temporarily")
    assert store.get_content_index_count() == 1
    assert store.clear_content_index() >= 1
    assert store.get_content_index_count() == 0
    assert Path(rec.dest_path).exists()  # original organized file preserved!

    # SVAL-23: Overnight quiet hours schedule + error alerts vs moved alerts
    assert cfg.is_in_quiet_hours(datetime(2026, 6, 1, 23, 30)) is True
    assert cfg.is_in_quiet_hours(datetime(2026, 6, 2, 6, 45)) is True
    assert cfg.is_in_quiet_hours(datetime(2026, 6, 2, 12, 0)) is False
    assert cfg.is_notification_allowed("file_moved", datetime(2026, 6, 1, 23, 30)) is False
    assert cfg.is_notification_allowed("errors", datetime(2026, 6, 1, 23, 30)) is True

    # SVAL-28: Low disk guard
    assert check_low_disk_guard([str(dl)], 1)[0] is True
    assert check_low_disk_guard([str(dl)], 10**12)[0] is False

    # SVAL-32, SVAL-33, SVAL-34: Verified SQLite online backup, corrupt rejection, & safe restore
    cfg.theme = "dark"
    cfg.safe_save(cfg_file)
    bk_ok, bk_zip, _ = create_verified_backup(db_file, cfg_file, backup_dir=bk_dir, label="pre_change")
    assert bk_ok and bk_zip is not None and bk_zip.exists()
    assert verify_backup_bundle(bk_zip)[0] is True

    corrupt_zip = bk_dir / "dropsort-corrupt.zip"
    corrupt_zip.write_bytes(b"not a valid zip archive")
    assert verify_backup_bundle(corrupt_zip)[0] is False
    assert restore_verified_backup(corrupt_zip, db_file, cfg_file, backup_dir=bk_dir)[0] is False

    cfg.theme = "light"
    cfg.safe_save(cfg_file)
    store.close()
    paused_called = []
    rest_ok, _msg, cp_path = restore_verified_backup(
        bk_zip,
        db_file,
        cfg_file,
        pause_watcher_cb=lambda: paused_called.append(True),
        backup_dir=bk_dir,
    )
    assert rest_ok and paused_called and cp_path is not None and cp_path.exists()
    assert DropSortConfig.load(cfg_file).theme == "dark"
    assert Path(rec.dest_path).exists()  # Files on disk never deleted!

    # SVAL-35 & SVAL-36: Scoped section reset & factory reset preserve watched folders & files
    assert reset_settings_section(cfg, "appearance")[0] is True
    assert cfg.theme == "light"
    fresh = factory_reset_config(cfg, preserve_watch_dirs=True)
    assert fresh.watch_dirs == [str(dl)]
    assert fresh.local_only_ai is True

    # SVAL-29: Sanitized diagnostic export redacts user paths & tokens
    diag_file = tmp_path / "diag.json"
    store2 = HistoryStore(db_path=db_file)
    export_sanitized_diagnostics(diag_file, fresh, store2)
    diag_txt = diag_file.read_text(encoding="utf-8")
    assert str(Path.home()) not in diag_txt
    assert "<REDACTED>" in sanitize_diagnostic_text("https://x?token=secret123")
    assert len(collect_system_health_diagnostics(fresh, store2)["checks"]) == 12

    # SVAL-41 & OS shortcut labels
    assert shortcut_label("organize", "macos") == "⌘O"
    assert shortcut_label("organize", "windows") == "Ctrl+O"
    assert detect_shortcut_conflicts({"find": "Ctrl+O"}, os_name="windows") != []

    # MainWindow: Settings sections, search highlighting/jumping, Dark & Light themes, Ctrl+Z text guard
    app = QApplication.instance() or QApplication([])
    with patch.object(DropSortConfig, "config_path", return_value=cfg_file):
        win = DropSortMainWindow(fresh, store2, skip_splash=True)
        win._switch_page(5)
        section_count = win.settings_stack.count()
        assert section_count == len(win.settings_nav_buttons)
        assert section_count >= 12
        for sec_i in range(section_count):
            win._switch_settings_section(sec_i)
            app.processEvents()
            assert not win.settings_stack.currentWidget().grab().isNull()

        # Synonym search jumps to notifications on "dnd"
        win.settings_search_input.setText("dnd")
        app.processEvents()
        assert win.settings_stack.currentIndex() == 5
        win.settings_search_input.clear()

        # Dark theme works across Settings sections & re-colors compact header/nav icons
        win.config.theme = "light"
        win._apply_theme()
        win._apply_header_density(True)
        win.config.theme = "dark"
        win._apply_theme()
        win._switch_settings_section(10)
        app.processEvents()
        assert win.palette.name == "dark"
        from PySide6.QtGui import QImage
        for btn in (win.manage_folders_btn, win.open_dl_btn, *win.nav_buttons):
            ic = btn.icon()
            if not ic.isNull():
                qi = ic.pixmap(18, 18).toImage().convertToFormat(QImage.Format.Format_RGBA8888)
                lumas = [
                    0.299 * qi.pixelColor(x, y).red()
                    + 0.587 * qi.pixelColor(x, y).green()
                    + 0.114 * qi.pixelColor(x, y).blue()
                    for y in range(qi.height())
                    for x in range(qi.width())
                    if qi.pixelColor(x, y).alpha() > 40
                ]
                assert lumas and (sum(lumas) / len(lumas)) >= 160.0

        # SVAL-41 UI rejection for conflicting shortcut
        idx_find = win.shortcut_action_combo.findData("find")
        win.shortcut_action_combo.setCurrentIndex(idx_find)
        win.shortcut_key_input.setText("Ctrl+O")
        with patch("dropsort.ui.main_window.ConfirmDialog.notify") as mock_notify:
            win._apply_custom_shortcut()
            assert mock_notify.called
            assert "find" not in win.config.custom_shortcuts

        # SVAL-42 Ctrl+Z while editing text calls QLineEdit.undo() and NOT file undo!
        win.show()
        win._switch_settings_section(1)
        app.processEvents()
        win.user_name_input.setFocus()
        app.processEvents()
        win.user_name_input.setText("Alice")
        win.user_name_input.insert(" Bob")
        undo_calls = []
        win._handle_undo_shortcut(lambda: undo_calls.append("FILE_UNDO"))
        assert undo_calls == []
        assert win.user_name_input.text() == "Alice"

        # Creator attribution visible on web setup welcome/header, onboarding welcome, and workspace
        setup_html = (Path(__file__).resolve().parent.parent / "dropsort" / "setup_page.html").read_text(encoding="utf-8")
        assert "Amit Dhiman" in setup_html and "Athul" in setup_html
        assert 'id="profileName"' in setup_html and 'id="avatarChoices"' in setup_html
        assert "byline" in setup_html

        # Cloned profile override & Update Now toast button triggers _apply_pending_update cleanly
        from dropsort import installer as _inst
        stale_cfg = DropSortConfig(watch_dirs=[str(dl)], user_name="OldCloneOwner", user_avatar="fox")
        stale_cfg.save(cfg_file)
        _inst.apply_installer_preferences(
            privacy_consent=True,
            ollama_model=None,
            config_path=cfg_file,
            user_name="Sam",
            user_avatar="panda",
        )
        reloaded = DropSortConfig.load(cfg_file)
        assert reloaded.user_name == "Sam" and reloaded.user_avatar == "panda"

        from dropsort import setup_web as _sw
        sess = _sw.SetupSession(tmp_path / "web_proj", no_launch=True)
        assert sess.snapshot()["system"]["creators"] == "Amit Dhiman & Athul"
        assert len(sess.snapshot()["avatars"]) == 8

        win.root_stack.setCurrentIndex(1)
        app.processEvents()
        from dropsort.updater import UpdateInfo
        upd = UpdateInfo(
            available=True,
            remote_id="v9.9.9",
            short_id="v9.9.9",
            title="New Update",
            summary="Fix toast",
            download_url="https://github.com/amitdhiman07/DropSort/releases/download/v9.9.9/dropsort-update.zip",
            source="release",
        )
        win.config.last_notified_update = ""
        win._on_update_check_finished(False, upd)
        assert win.toast.isVisible() and win.toast._undo_btn.text() == "Update now"
        with patch.object(win, "_apply_pending_update") as mock_apply_toast:
            win.toast._undo_btn.click()
            mock_apply_toast.assert_called_once()
        # Simulate restart when remote_id == last_notified_update -> pins update banner instead of dropping notification
        win._on_update_check_finished(False, upd)
        assert win.update_banner.isVisible()
        with patch.object(win, "_apply_pending_update") as mock_apply_banner:
            win.update_banner.update_now_btn.click()
            mock_apply_banner.assert_called_once()

        win._set_sidebar_collapsed(False, persist=False)
        app.processEvents()
        assert "Amit Dhiman" in win.creators_footer_lbl.text() and "Athul" in win.creators_footer_lbl.text()
        assert win.creators_footer_lbl.isVisible() is True
        win._set_sidebar_collapsed(True, persist=False)
        assert win.creators_footer_lbl.isVisible() is False
        win._switch_page(0)
        from dropsort.ui.onboarding import OnboardingView
        ob = OnboardingView(win.palette, [str(dl)])
        assert "Amit Dhiman" in ob.creators_lbl.text() and "Athul" in ob.creators_lbl.text()
        ob.stop_background()
        ob.close()

        win.user_name_input.blockSignals(True)
        win._quitting = True
        win.close()
        app.processEvents()
    store2.close()

def test_macos_dock_reopen_and_windows_ui_hotpath_optimizations(tmp_path: Path) -> None:
    """Verify Dock reopen recovery, batched scandir existence/size lookups, and UI refresh memoization."""
    import sys
    from PySide6.QtCore import Qt
    from PySide6.QtWidgets import QApplication, QWidget
    from dropsort.platform_utils import batch_path_sizes, batch_paths_exist
    from dropsort.ui.dialogs import _apply_dialog_card_shadow
    from dropsort.ui.macos_native import install_macos_dock_reopen_handler
    from dropsort.ui.main_window import DropSortMainWindow

    dl = tmp_path / "Downloads"
    dl.mkdir()
    created_paths = []
    for idx in range(6):
        fp = dl / f"item_{idx}.txt"
        fp.write_bytes(b"abc" * (idx + 1))
        created_paths.append(fp)
    missing_fp = dl / "missing_item.txt"

    exist_map = batch_paths_exist(created_paths + [missing_fp, created_paths[0]])
    assert all(exist_map[os.path.normcase(os.path.normpath(str(p)))] for p in created_paths)
    assert exist_map[os.path.normcase(os.path.normpath(str(missing_fp)))] is False

    size_map = batch_path_sizes(created_paths + [missing_fp])
    assert size_map[os.path.normcase(os.path.normpath(str(created_paths[2])))] == 9
    assert size_map[os.path.normcase(os.path.normpath(str(missing_fp)))] is None

    # Safe no-op in offscreen mode without crashing
    assert install_macos_dock_reopen_handler(lambda: None) is False

    app = QApplication.instance() or QApplication([])
    sample_card = QWidget()
    with patch.object(sys, "platform", "win32"):
        _apply_dialog_card_shadow(sample_card)
    assert sample_card.graphicsEffect() is None

    cfg = DropSortConfig(
        watch_dirs=[str(dl)],
        onboarding_completed=True,
        privacy_consent_accepted=True,
        auto_watch=False,
        start_at_login=False,
        auto_check_updates=False,
    )
    store = HistoryStore(tmp_path / "opt_history.db")
    cfg_path = tmp_path / "opt_config.json"
    with patch.object(DropSortConfig, "load", return_value=cfg), patch.object(
        DropSortConfig, "save", lambda self, path=None: (path or cfg_path).write_text("{}", encoding="utf-8")
    ):
        win = DropSortMainWindow(config=cfg, store=store, start_in_tray=False)
        win._first_show = False

        # _show_window restores hidden/minimized/zero-opacity/offscreen windows cleanly
        win.setWindowOpacity(0.0)
        win.setWindowState(win.windowState() | Qt.WindowState.WindowMinimized)
        win.move(-50000, -50000)
        win._show_window()
        assert win.isVisible()
        assert not win.isMinimized()
        assert win.windowOpacity() == 1.0
        assert win.x() > -10000 and win.y() > -10000

        # Sidebar folder controls skip unnecessary teardown/rebuild when state is unchanged
        first_btn = win.sidebar_folders_layout.itemAt(0).widget()
        win._refresh_folder_controls()
        assert win.sidebar_folders_layout.itemAt(0).widget() is first_btn

        # Feed mode keeps _latest_table_dirty without running _sync_latest_table until Table view is opened
        win._set_latest_view_mode("feed")
        with patch.object(win, "_sync_latest_table", wraps=win._sync_latest_table) as spy_tbl:
            win._refresh_latest()
            assert spy_tbl.call_count == 0
            assert win._latest_table_dirty is True
            win._set_latest_view_mode("table")
            assert spy_tbl.call_count == 1
            assert win._latest_table_dirty is False

        # Cognitive-load reductions: contextual header, compact StatTiles, collapsible Settings & Rule test
        win._switch_page(0)
        app.processEvents()
        assert win.desk_avatar_btn.isHidden() and not win.desk_avatar_btn.icon().isNull()
        assert win.tile_organized.height() == 118
        assert win.manage_folders_btn.isVisible() and win.fab_btn.isVisible()

        win._switch_page(5)
        app.processEvents()
        assert not win.manage_folders_btn.isVisible()
        assert not win.fab_btn.isVisible()
        assert not win._settings_adv_nav_container.isVisible()
        win.settings_search_input.setText("screenshots folder")
        app.processEvents()
        assert win.settings_stack.currentIndex() == 3
        assert any(p.is_expanded() for p, _ in win._settings_collapsible_map[3])
        win.settings_search_input.clear()
        app.processEvents()
        assert not any(p.is_expanded() for p, _ in win._settings_collapsible_map[3])

        win._switch_page(4)
        win._switch_rules_section(1)
        assert not win.rule_quick_test_panel.is_expanded()
        win.rule_test_filename_input.setText("report.pdf")
        assert win.rule_quick_test_panel.is_expanded()

        # Drain startup background scan so its signal cannot overwrite our synthetic conflict fixture
        app.processEvents()
        if win._scan_worker and win._scan_worker.isRunning():
            win._scan_worker.wait(5000)
        app.processEvents()

        # Pending KPI tile & Preview page show exact issue reasons (conflict, review hold, move failure)
        from dropsort.classifier import ClassificationResult
        from dropsort.organizer import MovePlan, ReviewItem

        conflict_src = dl / "dup_report.pdf"
        conflict_src.write_bytes(b"pdf")
        conflict_dst_dir = dl / "PDFs"
        conflict_dst_dir.mkdir()
        conflict_dst = conflict_dst_dir / "dup_report.pdf"
        conflict_dst.write_bytes(b"other")

        conflict_plan = MovePlan(
            source_path=conflict_src,
            dest_path=conflict_dst,
            classification=ClassificationResult(
                category="PDFs",
                subcategory="",
                relative_folder=Path("PDFs"),
                method="pdf-rules",
                confidence=0.9,
                reason="PDF document",
            ),
            file_size=3,
            mtime=1.0,
            status="conflict",
            conflict_existing_path=str(conflict_dst),
        )
        win.organizer.last_error_paths = [(dl / "locked_tax.pdf", "File is locked by another process")]
        win.organizer.last_review_items = [
            ReviewItem(source_path=dl / ".env.local", action="protect", reason="Protected secrets file")
        ]
        win._all_plans = [conflict_plan]
        win._update_summary_tiles()
        assert "File is locked" in (win.tile_pending.sub_lbl.toolTip() or win.tile_pending.sub_lbl.text())
        assert "locked_tax.pdf" in win.tile_pending.toolTip()
        assert "Protected secrets file" in win.tile_pending.toolTip()

        win._switch_page(1)
        win._render_dry_run_plans([conflict_plan])
        app.processEvents()
        assert win.preview_issues_banner.isVisible()
        assert "File is locked by another process" in win.preview_issues_lbl.text()
        assert "Protected secrets file" in win.preview_issues_lbl.text()
        entry0 = win.preview_list_view.model_ref.entries[0]
        assert entry0.issue_tone == "error"
        assert "already exists in destination" in entry0.issue_reason
        assert "already exists in destination" in entry0.detail_text

        # Even with 0 movable plans, held/error issues explain why on Pending empty state
        win._render_dry_run_plans([])
        assert "Protected secrets file" in win.preview_empty_lbl.text()

        # System theme selection & live OS switching + quick-toggle from system mode
        with patch("dropsort.ui.main_window.resolve_effective_theme", return_value="dark"):
            win._set_theme_mode("system")
            assert cfg.theme == "system" and win.palette.name == "dark"
            assert "Match system (Dark)" in win.theme_toggle_btn.toolTip()
        with patch("dropsort.ui.main_window.resolve_effective_theme", return_value="light"):
            win._on_system_color_scheme_changed()
            assert win.palette.name == "light"
            assert "Match system (Light)" in win.theme_toggle_btn.toolTip()
        win._toggle_theme_quick()
        assert cfg.theme == "dark" and win.palette.name == "dark"
        win._open_theme_menu()
        assert win._active_action_popup.isVisible()
        pop_labels = [
            win._active_action_popup.list_view.item(i).text()
            for i in range(win._active_action_popup.list_view.count())
        ]
        assert "Match system" in pop_labels
        win._active_action_popup.hide()

        # Latest & History sorted counts stay identical even after restores & failed attempts
        count_store = HistoryStore(tmp_path / "counts_sync.db")
        for idx in range(3):
            dest_p = dl / "Images" / f"c_{idx}.png"
            dest_p.parent.mkdir(parents=True, exist_ok=True)
            dest_p.write_bytes(b"x")
            count_store.record_move(
                f"c_{idx}.png", dl / f"c_{idx}.png", dest_p, "Images", None,
                "extension", 0.9, "Image", 1, f"hc{idx}", dl,
            )
        recs_c = count_store.get_latest(limit=10, status="sorted")
        assert len(recs_c) == 3
        count_store.mark_undone(recs_c[0].id)
        count_store.record_failed_operation("bad.pdf", dl / "bad.pdf", "locked", "In use", source_root=dl)
        assert sum(count_store.get_category_counts(source_root=str(dl)).values()) == 2
        assert count_store.get_folder_counts()[str(dl)] == 2
        assert len(count_store.get_latest(limit=50, status="sorted")) == 2
        cards = count_store.get_history_summary_cards(source_root=str(dl))
        assert cards["files_organized"] == 2 and cards["files_restored"] == 1
        count_store.close()

        # Phase 1 UX: Preview inline fix pill, Settings 3 preset cards, Rules 3-step visual trace + Save rule
        win._switch_page(1)
        win.organizer.last_error_paths = []
        win.organizer.last_review_items = []
        win._all_plans = [conflict_plan]
        conflict_plan.status = "conflict"
        conflict_plan.approved = False
        win._render_dry_run_plans([conflict_plan])
        row_rect = win.preview_list_view.visualRect(win.preview_list_view.model_ref.index(0, 0))
        rects = win.preview_list_view.delegate_ref._layout_rects(
            row_rect, win.preview_list_view.model_ref.entries[0], win.font()
        )
        assert rects["fix"].isValid()
        act_hit, _, _ = win.preview_list_view.delegate_ref.hit_test(
            row_rect, win.preview_list_view.model_ref.index(0, 0), rects["fix"].center()
        )
        assert act_hit == "fix_approve"
        win.preview_list_view.fix_approve_requested.emit(0)
        assert conflict_plan.approved is True and conflict_plan.status == "ready"
        assert not win.preview_issues_banner.isVisible()

        win._switch_page(5)
        win._switch_settings_section(0)
        win._apply_behavior_preset("autopilot")
        assert cfg.organization_mode == "automatic" and cfg.auto_watch is True
        assert win._preset_cards["autopilot"].is_selected()
        win._apply_behavior_preset("deep_tidy")
        assert cfg.ai_smart_nesting is True and cfg.use_ollama_fallback is True
        assert win._preset_cards["deep_tidy"].is_selected()
        win._apply_behavior_preset("careful")
        assert cfg.organization_mode == "smart_review" and cfg.ai_smart_nesting is False
        assert win._preset_cards["careful"].is_selected()

        win._switch_page(4)
        win._switch_rules_section(4)
        win.tester_path_input.setText(str(dl / "acme_quarterly_budget.pdf"))
        app.processEvents()
        assert "acme_quarterly_budget.pdf" in win.tester_step_file.text()
        assert win.tester_step_dest_btn.isVisible()
        win._on_tester_dest_picked("Documents/Finance")
        assert win.tester_teach_bar.isVisible()
        win.tester_teach_save_btn.click()
        app.processEvents()
        assert "Documents/Finance" in win.tester_step_dest_btn.text()

        win._quitting = True
        win.close()
        app.processEvents()
    store.close()

def test_responsive_six_state_pill_button_and_css_states(tmp_path: Path) -> None:
    """Verify all 6 button states (default/hover/focus/pressed/loading/success), QSS CSS rules, and responsiveness."""
    os.environ["QT_QPA_PLATFORM"] = "offscreen"
    from PySide6.QtCore import QEvent, Qt
    from PySide6.QtGui import QFocusEvent
    from PySide6.QtWidgets import QApplication

    from dropsort.ui import responsive
    from dropsort.ui.main_window import DropSortMainWindow
    from dropsort.ui.theme import build_stylesheet, get_palette
    from dropsort.ui.widgets import PillActionButton, PrimaryActionButton

    app = QApplication.instance() or QApplication([])
    assert PillActionButton is PrimaryActionButton

    for mode in ("light", "dark"):
        pal = get_palette(mode)
        qss = build_stylesheet(pal)
        assert "QPushButton#PrimaryActionBtn" in qss
        cta_radius = {"macos": 8, "windows": 4, "linux": 9}[pal.os_style]
        assert f"QPushButton#PrimaryActionBtn, QPushButton#PillActionBtn" in qss
        assert f"border-radius: {cta_radius}px;" in qss.split("QPushButton#PrimaryActionBtn, QPushButton#PillActionBtn")[1].split("}")[0]
        assert '[uiState="hover"]' in qss
        assert '[uiState="focus"]' in qss
        assert '[uiState="pressed"]' in qss
        assert '[uiState="loading"]' in qss
        assert '[uiState="success"]' in qss

        btn = PrimaryActionButton("Organize now", "organize", pal)
        btn.setStyleSheet(qss)
        btn.setGeometry(200, 200, btn.sizeHint().width(), btn.sizeHint().height())
        btn.show()
        app.processEvents()

        # 1) default
        assert btn.ui_state() == "default"
        assert btn.property("uiState") == "default"
        assert not btn.grab().isNull()

        # 2) hover
        btn._hover_t = 1.0
        btn._sync_ui_state()
        assert btn.ui_state() == "hover"
        assert btn.property("uiState") == "hover"
        assert not btn.grab().isNull()

        # 3) focus (keyboard focus-visible)
        btn._hover_t = 0.0
        btn.setFocus(Qt.FocusReason.TabFocusReason)
        btn.focusInEvent(QFocusEvent(QEvent.Type.FocusIn, Qt.FocusReason.TabFocusReason))
        btn._force_focus_preview = True
        btn._sync_ui_state()
        assert btn.ui_state() == "focus"
        assert btn.property("uiState") == "focus"
        assert not btn.grab().isNull()

        # 4) pressed
        btn._force_focus_preview = False
        btn._press_t = 1.0
        btn._sync_ui_state()
        assert btn.ui_state() == "pressed"
        assert btn.property("uiState") == "pressed"
        assert not btn.grab().isNull()

        # 5) loading
        btn._press_t = 0.0
        btn.set_loading(True)
        assert btn.ui_state() == "loading"
        assert btn.property("uiState") == "loading"
        assert not btn.grab().isNull()

        # 6) success
        btn.set_success(True, label="Sorted 5", auto_reset_ms=0)
        assert btn.is_success() is True
        assert btn.ui_state() == "success"
        assert btn.property("uiState") == "success"
        assert btn.accessibleName() == "Sorted 5"
        assert not btn.grab().isNull()
        btn.clearFocus()
        btn.set_success(False)
        assert btn.ui_state() == "default"

        # Responsive compact + text scale adaptation
        regular_w = btn.sizeHint().width()
        btn.set_compact(True)
        assert btn.property("compact") == "true"
        assert btn.sizeHint().width() <= regular_w
        btn.set_compact(False)

        with patch.dict(responsive._state, {"factor": 1.25}):
            btn.refresh_responsive()
            assert btn.height() > PrimaryActionButton.EXPANDED_HEIGHT
            assert btn.sizeHint().height() == btn.height()
        btn.refresh_responsive()
        assert btn.height() == PrimaryActionButton.EXPANDED_HEIGHT

        btn.close()

    # MainWindow wiring: organize finish switches fab_btn to transient success state cleanly
    dl = tmp_path / "Downloads"
    dl.mkdir()
    cfg = DropSortConfig(
        watch_dirs=[str(dl)],
        onboarding_completed=True,
        privacy_consent_accepted=True,
        auto_watch=False,
        start_at_login=False,
        auto_check_updates=False,
    )
    store = HistoryStore(tmp_path / "btn_hist.db")
    cfg_path = tmp_path / "btn_cfg.json"
    with patch.object(DropSortConfig, "load", return_value=cfg), patch.object(
        DropSortConfig, "save", lambda self, path=None: (path or cfg_path).write_text("{}", encoding="utf-8")
    ):
        win = DropSortMainWindow(config=cfg, store=store, start_in_tray=False)
        img_dst = dl / "Images" / "a.png"
        img_dst.parent.mkdir(parents=True, exist_ok=True)
        img_dst.write_bytes(b"img")
        rec = store.record_move(
            "a.png", dl / "a.png", img_dst, "Images", None,
            "extension", 0.95, "Image", 3, "hx", dl,
        )
        win._on_organize_finished([rec])
        assert win.fab_btn.is_success() is True
        assert win.fab_btn.ui_state() == "success"
        win.fab_btn._success_timer.stop()
        win._quitting = True
        win.close()
        app.processEvents()
    store.close()

def test_ai_few_shot_learning_from_user_corrections(tmp_path: Path) -> None:
    """Verify AI learns from SQLite user corrections in structured sorting, clustering, and PDF fallback."""
    import json
    from dropsort.ai_sorter import classify_with_ollama_structured, propose_folder_taxonomy_with_ollama
    from dropsort.organizer import Organizer
    from dropsort.pdf_analyzer import classify_pdf

    dl = tmp_path / "Downloads"
    dl.mkdir()
    store = HistoryStore(tmp_path / "learn.db")
    cfg = DropSortConfig(
        watch_dirs=[str(dl)],
        onboarding_completed=True,
        privacy_consent_accepted=True,
        auto_watch=False,
        start_at_login=False,
        ai_smart_nesting=True,
        use_ollama_fallback=True,
        use_ocr_fallback=False,
    )
    org = Organizer(cfg, store)

    # Record an AI move, then reclassify manually -> should flip ai_decision to 'corrected' and feed learning memory
    moved_file = dl / "PDFs" / "General" / "acme_jan_invoice.pdf"
    moved_file.parent.mkdir(parents=True, exist_ok=True)
    moved_file.write_bytes(b"%PDF-1.4\n%acme\n")
    rec = store.record_move(
        "acme_jan_invoice.pdf",
        dl / "acme_jan_invoice.pdf",
        moved_file,
        "PDFs",
        "General",
        "ollama-nested",
        0.78,
        "AI",
        20,
        "h1",
        dl,
        ai_decision="accepted",
    )
    ok, _msg = org.reclassify_move(rec.id, "PDFs", "Clients/Acme")
    assert ok is True
    updated = store.get_record(rec.id)
    assert updated is not None and updated.ai_decision == "corrected"

    examples = store.get_ai_learning_examples(limit=10)
    assert len(examples) == 1
    assert examples[0]["filename"] == "acme_jan_invoice.pdf"
    assert examples[0]["dest_folder"] == "PDFs/Clients/Acme"

    # Second note file cached BEFORE a new correction should bypass stale cache once examples change
    note = dl / "acme_feb_invoice.txt"
    note.write_text("Acme consulting invoice February retainer", encoding="utf-8")

    prompts_seen: list[str] = []

    def fake_generate(url: str, model: str, prompt: str, timeout: float = 15.0) -> str:
        prompts_seen.append(prompt)
        return json.dumps({
            "category": "PDFs",
            "nested_path": "PDFs/Clients/Acme",
            "suggested_filename": "",
            "confidence": 0.91,
            "reason": "Matched user Acme client convention",
            "tags": ["acme", "invoice"],
        })

    with patch("dropsort.ai_sorter._post_ollama_generate", side_effect=fake_generate):
        dec, _ = classify_with_ollama_structured(note, cfg, store=store)
        assert dec is not None
        assert dec.relative_folder == "PDFs/Clients/Acme"
        assert "Recent user folder corrections" in prompts_seen[0]
        assert "acme_jan_invoice.pdf" in prompts_seen[0]
        assert "PDFs/Clients/Acme" in prompts_seen[0]

        # Re-running with same corrections hits SQLite cache without invoking Ollama again
        dec_cached, _ = classify_with_ollama_structured(note, cfg, store=store)
        assert dec_cached is not None and len(prompts_seen) == 1

        # Pass 1 taxonomy clustering also embeds learned user folders
        tax_prompts: list[str] = []

        def fake_tax(url: str, model: str, prompt: str, timeout: float = 20.0) -> str:
            tax_prompts.append(prompt)
            return json.dumps({"folders": ["PDFs/Clients/Acme"]})

        with patch("dropsort.ai_sorter._post_ollama_generate", side_effect=fake_tax):
            folders = propose_folder_taxonomy_with_ollama(
                [{"name": "acme_mar_invoice.pdf", "kind": "pdf", "domain": "", "excerpt": "Acme"}],
                cfg,
                learning_examples=examples,
            )
            assert "PDFs/Clients/Acme" in folders
            assert "Recent user folder corrections" in tax_prompts[0]

    # Adding another user correction updates examples digest -> new prompt sent instead of stale cache
    store.record_move(
        "stripe_payout.csv",
        dl / "stripe_payout.csv",
        dl / "Documents" / "Tax/Stripe" / "stripe_payout.csv",
        "Documents",
        "Tax/Stripe",
        "extension",
        0.9,
        "Moved manually to Documents / Tax/Stripe",
        10,
        "h2",
        dl,
    )
    with patch("dropsort.ai_sorter._post_ollama_generate", side_effect=fake_generate):
        dec2, _ = classify_with_ollama_structured(note, cfg, store=store)
        assert dec2 is not None
        assert len(prompts_seen) == 2
        assert "stripe_payout.csv" in prompts_seen[1]

    # PDF fallback mode also injects learning hints into its prompt
    from pypdf import PdfWriter

    ambig_pdf = dl / "mystery_doc.pdf"
    w = PdfWriter()
    w.add_blank_page(width=200, height=200)
    with ambig_pdf.open("wb") as fh:
        w.write(fh)
    with patch("dropsort.pdf_analyzer.classify_with_ollama", wraps=None) as mock_fb:
        mock_fb.return_value = "Finance"
        res_pdf = classify_pdf(
            ambig_pdf,
            cfg.pdf_rules,
            use_ocr_fallback=False,
            use_ollama_fallback=True,
            learning_examples=examples,
        )
        assert res_pdf.method == "ollama"
        assert mock_fb.call_args.kwargs["learning_examples"] == examples

    store.close()

def test_ai_tags_and_summaries_persisted_and_searchable(tmp_path: Path) -> None:
    """Verify AI tags and summaries persist in SQLite, index into FTS5 search, and display in FileDetailsDialog."""
    os.environ["QT_QPA_PLATFORM"] = "offscreen"
    import json
    from PySide6.QtWidgets import QApplication, QLabel

    from dropsort.organizer import Organizer
    from dropsort.ui.dialogs import FileDetailsDialog
    from dropsort.ui.theme import get_palette

    dl = tmp_path / "Downloads"
    dl.mkdir()
    store = HistoryStore(tmp_path / "tags.db")
    cfg = DropSortConfig(
        watch_dirs=[str(dl)],
        onboarding_completed=True,
        privacy_consent_accepted=True,
        auto_watch=False,
        start_at_login=False,
        ai_smart_nesting=True,
        use_ollama_fallback=True,
        use_ocr_fallback=False,
        persistent_content_indexing=True,
    )
    org = Organizer(cfg, store)

    generic = dl / "scan_0042.txt"
    generic.write_text("Serial #9910-B purchase proof", encoding="utf-8")

    with patch(
        "dropsort.ai_sorter._post_ollama_generate",
        return_value=json.dumps({
            "category": "Documents",
            "nested_path": "Documents/Purchases/Warranties",
            "suggested_filename": "",
            "confidence": 0.9,
            "reason": "Kitchen blender warranty invoice",
            "tags": ["warranty", "appliance", "receipt"],
        }),
    ):
        rec = org.organize_file(generic, check_stability=False)

    assert rec is not None
    assert rec.ai_tags == "warranty, appliance, receipt"
    assert rec.tag_list == ["warranty", "appliance", "receipt"]

    # Search by AI tag and by AI summary word even though filename is scan_0042.txt
    by_tag = store.get_latest(search="appliance")
    assert [r.id for r in by_tag] == [rec.id]
    assert by_tag[0].content_snippet

    by_summary = store.get_latest(search="blender")
    assert [r.id for r in by_summary] == [rec.id]

    # FileDetailsDialog renders the AI Tags row
    app = QApplication.instance() or QApplication([])
    dlg = FileDetailsDialog(
        None,
        get_palette("light"),
        rec,
        True,
        "30 B",
        "Just now",
        {"pin": lambda: None},
    )
    labels = [lbl.text() for lbl in dlg.findChildren(QLabel)]
    assert "AI Tags" in labels
    assert "warranty, appliance, receipt" in labels
    dlg.close()
    app.processEvents()

    # Privacy toggle (persistent_content_indexing=False): omit file content/summary from FTS while keeping tag search
    cfg.persistent_content_indexing = False
    generic2 = dl / "IMG_8812.txt"
    generic2.write_text("Confidential secret body text", encoding="utf-8")
    with patch(
        "dropsort.ai_sorter._post_ollama_generate",
        return_value=json.dumps({
            "category": "Documents",
            "nested_path": "Documents/Finance/Tax",
            "suggested_filename": "",
            "confidence": 0.92,
            "reason": "Annual tax filing voucher",
            "tags": ["tax", "deduction"],
        }),
    ):
        rec2 = org.organize_file(generic2, check_stability=False)
    assert rec2 is not None
    assert rec2.ai_tags == "tax, deduction"
    assert store.get_latest(search="Confidential") == []
    by_private_tag = store.get_latest(search="deduction")
    assert [r.id for r in by_private_tag] == [rec2.id]
    assert "deduction" in by_private_tag[0].content_snippet

    store.close()

def test_plain_english_ai_rule_generator_and_ui_flow(tmp_path: Path) -> None:
    """Verify plain-English AI rule generation validates rules, evaluates files, and opens builder UI."""
    os.environ["QT_QPA_PLATFORM"] = "offscreen"
    import json
    from PySide6.QtWidgets import QApplication

    from dropsort.rules_engine import evaluate_custom_rules, generate_rule_from_english, validate_rule
    from dropsort.ui.main_window import DropSortMainWindow

    dl = tmp_path / "Downloads"
    dl.mkdir()
    cfg = DropSortConfig(
        watch_dirs=[str(dl)],
        onboarding_completed=True,
        privacy_consent_accepted=True,
        auto_watch=False,
        start_at_login=False,
        auto_check_updates=False,
        local_only_ai=True,
    )

    with patch(
        "dropsort.ai_sorter._post_ollama_generate",
        return_value=json.dumps({
            "name": "Payment Invoices",
            "priority": 12,
            "action_type": "move",
            "dest_template": "PDFs/Finance/Invoices",
            "rename_template": "",
            "condition_group": {
                "match": "ALL",
                "conditions": [
                    {"field": "extension", "operator": "is", "value": "pdf"},
                    {"field": "size_kb", "operator": "gt", "value": "1"},
                ],
                "groups": [
                    {
                        "match": "ANY",
                        "conditions": [
                            {"field": "filename", "operator": "contains", "value": "stripe"},
                            {"field": "filename", "operator": "contains", "value": "razorpay"},
                        ],
                        "groups": [],
                    }
                ],
            },
            "tags": ["finance", "invoices"],
        }),
    ):
        rule, err = generate_rule_from_english(
            "Move Stripe or Razorpay PDFs over 1 KB into PDFs/Finance/Invoices",
            cfg,
            existing_folders=["PDFs/Finance"],
        )

    assert err == "" and rule is not None
    ok, _ = validate_rule(rule, max_depth=4)
    assert ok is True
    assert rule.dest_template == "PDFs/Finance/Invoices"
    assert rule.condition_group.conditions[0].value == ".pdf"

    # Evaluate the drafted rule against a matching file vs non-matching file
    cfg.custom_rules = [rule.to_dict()]
    stripe_pdf = dl / "stripe_receipt_aug.pdf"
    stripe_pdf.write_bytes(b"%PDF-1.4\n" + b"0" * 2200)
    matched_cls, hold, _why = evaluate_custom_rules(stripe_pdf, cfg, allow_disk_read=True)
    assert hold is None and matched_cls is not None
    assert matched_cls.relative_folder == Path("PDFs/Finance/Invoices")

    other_pdf = dl / "random_notes.pdf"
    other_pdf.write_bytes(b"%PDF-1.4\n" + b"0" * 2200)
    non_match, _, _ = evaluate_custom_rules(other_pdf, cfg, allow_disk_read=True)
    assert non_match is None

    # Security/validation guards: remote endpoint blocked and empty condition payload rejected
    cfg_remote = DropSortConfig(
        watch_dirs=[str(dl)],
        local_only_ai=True,
        ollama_url="https://remote.example.com",
    )
    bad_rule, bad_err = generate_rule_from_english("Move PDFs to PDFs", cfg_remote)
    assert bad_rule is None and "Blocked remote AI endpoint" in bad_err

    with patch("dropsort.ai_sorter._post_ollama_generate", return_value=json.dumps({"condition_group": {"conditions": []}})):
        empty_rule, empty_err = generate_rule_from_english("Move things", cfg)
        assert empty_rule is None and empty_err

    # MainWindow Rules UI integration: drafting a rule opens VisualRuleBuilderDialog with the generated draft
    app = QApplication.instance() or QApplication([])
    store = HistoryStore(tmp_path / "rule_ui.db")
    cfg_path = tmp_path / "rule_ui_cfg.json"
    with patch.object(DropSortConfig, "load", return_value=cfg), patch.object(
        DropSortConfig, "save", lambda self, path=None: (path or cfg_path).write_text("{}", encoding="utf-8")
    ):
        win = DropSortMainWindow(config=cfg, store=store, start_in_tray=False)
        win._switch_page(4)
        win._switch_rules_section(0)
        win.ai_rule_prompt_input.setText("Move Stripe PDFs to PDFs/Finance")
        with patch.object(win, "_open_visual_rule_builder") as spy_builder:
            win._on_ai_rule_generated(rule, "")
            spy_builder.assert_called_once()
            assert spy_builder.call_args.kwargs["existing_rule"].name == "Payment Invoices"
            assert win.ai_rule_prompt_input.text() == ""
        win._quitting = True
        win.close()
        app.processEvents()
    store.close()

def test_local_vision_model_image_classification(tmp_path: Path) -> None:
    """Verify local Ollama vision encoding, model auto-detection, image routing, and Settings UI controls."""
    os.environ["QT_QPA_PLATFORM"] = "offscreen"
    import io
    import json
    from PIL import Image
    from PySide6.QtWidgets import QApplication

    from dropsort.ai_sorter import (
        _VISION_TAGS_CACHE,
        encode_image_thumbnail_b64,
        is_vision_model_name,
        resolve_vision_model,
    )
    from dropsort.organizer import Organizer
    from dropsort.ui.main_window import DropSortMainWindow

    dl = tmp_path / "Downloads"
    dl.mkdir()
    img_path = dl / "IMG_9012.png"
    Image.new("RGBA", (1200, 900), (45, 110, 210, 255)).save(img_path, format="PNG")

    b64 = encode_image_thumbnail_b64(img_path, max_dim=512)
    assert b64 and len(b64) > 100
    assert is_vision_model_name("llama3.2-vision:11b") is True
    assert is_vision_model_name("llava:latest") is True
    assert is_vision_model_name("llama3.2") is False

    # 1) /api/tags auto-discovery picks clip/vision family model when primary ollama_model is text-only
    _VISION_TAGS_CACHE.clear()
    cfg = DropSortConfig(
        watch_dirs=[str(dl)],
        onboarding_completed=True,
        privacy_consent_accepted=True,
        auto_watch=False,
        start_at_login=False,
        ai_smart_nesting=True,
        use_ollama_fallback=True,
        use_ocr_fallback=False,
        ollama_model="llama3.2",
        ai_vision_enabled=True,
        ai_vision_model="",
    )

    class _FakeResp:
        def __init__(self, obj):
            self._raw = json.dumps(obj).encode("utf-8")

        def read(self):
            return self._raw

        def __enter__(self):
            return self

        def __exit__(self, *args):
            return False

    with patch(
        "urllib.request.urlopen",
        return_value=_FakeResp({
            "models": [
                {"name": "llama3.2:latest", "details": {"family": "llama"}},
                {"name": "minicpm-v:8b", "details": {"families": ["llama", "clip"]}},
            ]
        }),
    ):
        assert resolve_vision_model(cfg) == "minicpm-v:8b"

    # 2) Image with zero OCR text invokes vision model with base64 image payload and indexes visual tags/summary
    store = HistoryStore(tmp_path / "vision.db")
    org = Organizer(cfg, store)
    calls: list[dict] = []

    def fake_vis_generate(url: str, model: str, prompt: str, timeout: float = 15.0, images=None) -> str:
        calls.append({"model": model, "prompt": prompt, "images": images})
        return json.dumps({
            "category": "Images",
            "nested_path": "Images/UI Mockups",
            "suggested_filename": "Blue_Dashboard_Mockup.png",
            "confidence": 0.93,
            "reason": "Blue interface design mockup",
            "tags": ["ui", "mockup", "dashboard"],
        })

    with patch("dropsort.ai_sorter.resolve_vision_model", return_value="llava:13b"), patch(
        "dropsort.ai_sorter._post_ollama_generate", side_effect=fake_vis_generate
    ):
        rec = org.organize_file(img_path, check_stability=False)

    assert rec is not None
    assert len(calls) == 1
    assert calls[0]["model"] == "llava:13b"
    assert isinstance(calls[0]["images"], list) and len(calls[0]["images"]) == 1
    assert rec.category == "Images"
    assert rec.subcategory == "UI Mockups"
    assert rec.ai_tags == "ui, mockup, dashboard"
    assert [r.id for r in store.get_latest(search="mockup")] == [rec.id]

    # 3) Disabling ai_vision_enabled skips Ollama completely on blank-OCR images and routes cleanly via extension
    cfg.ai_vision_enabled = False
    img2 = dl / "vacation_99.png"
    Image.new("RGB", (64, 64), (10, 180, 90)).save(img2, format="PNG")
    with patch("dropsort.ai_sorter._post_ollama_generate", side_effect=AssertionError("Should not call Ollama")):
        rec2 = org.organize_file(img2, check_stability=False)
    assert rec2 is not None and rec2.category == "Images" and rec2.method == "extension"

    # 4) Settings UI exposes sw_ai_vision and ai_vision_model_input
    app = QApplication.instance() or QApplication([])
    cfg_path = tmp_path / "vis_cfg.json"
    with patch.object(DropSortConfig, "load", return_value=cfg), patch.object(
        DropSortConfig, "save", lambda self, path=None: (path or cfg_path).write_text("{}", encoding="utf-8")
    ):
        win = DropSortMainWindow(config=cfg, store=store, start_in_tray=False)
        win._switch_page(5)
        win._switch_settings_section(4)
        win.sw_ai_vision.setChecked(True)
        win.ai_vision_model_input.setText("llama3.2-vision")
        win._save_settings(toast_text="Vision updated")
        assert cfg.ai_vision_enabled is True
        assert cfg.ai_vision_model == "llama3.2-vision"
        win._quitting = True
        win.close()
        app.processEvents()
    store.close()

def test_batch_prompting_and_ai_rename_templates(tmp_path: Path) -> None:
    """Verify chunked batch Ollama classification speeds up folder reorg and honors rename templates."""
    os.environ["QT_QPA_PLATFORM"] = "offscreen"
    import json
    from PySide6.QtWidgets import QApplication

    from dropsort.organizer import Organizer
    from dropsort.ui.main_window import DropSortMainWindow

    messy = tmp_path / "MessyFolder"
    messy.mkdir()
    names = sorted(["inv_01.txt", "q4_notes.md", "ledger.csv", "deploy.py", "contract.txt"])
    for nm in names:
        (messy / nm).write_text(f"Content body for {nm}", encoding="utf-8")

    store = HistoryStore(tmp_path / "batch_ai.db")
    cfg = DropSortConfig(
        watch_dirs=[str(messy)],
        onboarding_completed=True,
        privacy_consent_accepted=True,
        auto_watch=False,
        start_at_login=False,
        ai_smart_nesting=True,
        use_ollama_fallback=True,
        ai_smart_rename=True,
        ai_rename_template="{YYYY-MM}_{Entity}_{Type}",
        use_ocr_fallback=False,
    )
    org = Organizer(cfg, store)

    ollama_calls: list[str] = []

    def fake_ollama(url: str, model: str, prompt: str, timeout: float = 15.0) -> str:
        ollama_calls.append(prompt)
        if '"folders"' in prompt:
            return json.dumps({"folders": ["Documents/Finance", "Code & Data/Scripts"]})
        if '"items"' in prompt:
            return json.dumps({
                "items": [
                    {
                        "index": i,
                        "category": "Code & Data" if names[i].endswith(".py") else "Documents",
                        "nested_path": "Code & Data/Scripts" if names[i].endswith(".py") else "Documents/Finance",
                        "suggested_filename": f"2026-12_Batch_{i}_{names[i]}",
                        "confidence": 0.9,
                        "reason": f"Grouped {names[i]}",
                        "tags": ["batch", "finance" if not names[i].endswith(".py") else "script"],
                    }
                    for i in range(len(names))
                ]
            })
        raise AssertionError(f"Unexpected single-item prompt when batch covers all items: {prompt[:120]}")

    with patch("dropsort.ai_sorter._post_ollama_generate", side_effect=fake_ollama):
        plans = org.plan_ai_folder_reorganization(messy)

    # 1 Pass-1 clustering call + 1 Pass-2 batch call for all 5 files (instead of 1 + 5!)
    assert len(ollama_calls) == 2
    assert "{YYYY-MM}_{Entity}_{Type}" in ollama_calls[1]
    assert len(plans) == 5
    by_src = {p.source_path.name: p for p in plans}
    assert by_src["deploy.py"].classification.category == "Code & Data"
    assert by_src["inv_01.txt"].classification.relative_folder == Path("Documents/Finance")
    assert by_src["inv_01.txt"].dest_path.name.startswith("2026-12_Batch_")

    # Re-running hits SQLite cache cleanly with 0 Pass-2 batch calls (only Pass-1 taxonomy call)
    ollama_calls.clear()
    with patch("dropsort.ai_sorter._post_ollama_generate", side_effect=fake_ollama):
        plans2 = org.plan_ai_folder_reorganization(messy)
    assert len(plans2) == 5
    assert len(ollama_calls) == 1

    # Settings UI exposes ai_rename_template_combo cleanly
    app = QApplication.instance() or QApplication([])
    cfg_path = tmp_path / "batch_cfg.json"
    with patch.object(DropSortConfig, "load", return_value=cfg), patch.object(
        DropSortConfig, "save", lambda self, path=None: (path or cfg_path).write_text("{}", encoding="utf-8")
    ):
        win = DropSortMainWindow(config=cfg, store=store, start_in_tray=False)
        win._switch_page(5)
        win._switch_settings_section(4)
        idx = win.ai_rename_template_combo.findData("{Entity}_{Subject}")
        assert idx >= 0
        win.ai_rename_template_combo.setCurrentIndex(idx)
        win._save_settings(toast_text="Rename format updated")
        assert cfg.ai_rename_template == "{Entity}_{Subject}"
        win._quitting = True
        win.close()
        app.processEvents()
    store.close()


def test_floating_folder_agent_and_voice_commands(tmp_path: Path) -> None:
    """Verify Floating Folder Agent UI, wake-phrase commands, drag-drop, pause/resume, and Settings."""
    os.environ["QT_QPA_PLATFORM"] = "offscreen"
    import json
    from PySide6.QtCore import QMimeData, QPointF, Qt, QUrl
    from PySide6.QtGui import QDropEvent
    from PySide6.QtWidgets import QApplication

    from dropsort.ui.main_window import DropSortMainWindow
    from dropsort.ui.shortcuts import shortcut_label
    from dropsort.ui.theme import get_palette
    from dropsort.voice_agent import parse_agent_command, parse_agent_command_with_ai

    # 1) Wake-phrase grammar & direct command parsing
    assert parse_agent_command("drop", require_wake_word=True).action == "activate"
    assert parse_agent_command("hey drop", require_wake_word=True).action == "activate"
    assert parse_agent_command("pause", require_wake_word=True).action == "ignored"
    p1 = parse_agent_command("drop pause", require_wake_word=True)
    assert p1.action == "pause" and p1.arg_seconds == 0
    p2 = parse_agent_command("drop pause for 20 minutes", require_wake_word=True)
    assert p2.action == "pause" and p2.arg_seconds == 1200
    assert parse_agent_command("drop resume", require_wake_word=True).action == "resume"
    assert parse_agent_command("drop organize", require_wake_word=True).action == "organize"
    assert parse_agent_command("drop undo", require_wake_word=True).action == "undo"
    s1 = parse_agent_command("find stripe invoice", require_wake_word=False)
    assert s1.action == "search" and s1.query == "stripe invoice"

    # Default config keeps both Floating Folder Agent and Voice Agent OFF until enabled in Settings
    default_cfg = DropSortConfig()
    assert default_cfg.floating_folder_enabled is False
    assert default_cfg.voice_agent_enabled is False

    # Natural-language Ollama fallback when enabled
    dl = tmp_path / "Downloads"
    dl.mkdir()
    cfg = DropSortConfig(
        watch_dirs=[str(dl)],
        onboarding_completed=True,
        privacy_consent_accepted=True,
        auto_watch=True,
        start_at_login=False,
        auto_check_updates=False,
        use_ollama_fallback=True,
        floating_folder_enabled=True,
        voice_agent_enabled=False,
    )

    class _FakeResp:
        def __init__(self, obj):
            self._raw = json.dumps(obj).encode("utf-8")

        def read(self):
            return self._raw

        def __enter__(self):
            return self

        def __exit__(self, *args):
            return False

    with patch(
        "urllib.request.urlopen",
        return_value=_FakeResp({
            "response": json.dumps({"action": "pause", "minutes": 30, "query": "", "reply": "Pausing 30m."})
        }),
    ):
        ai_i = parse_agent_command_with_ai("take a break for half an hour", cfg)
        assert ai_i.action == "pause" and ai_i.arg_seconds == 1800

    assert shortcut_label("activate_agent", "macos")
    assert shortcut_label("activate_agent", "windows")

    # 2) FloatingFolderAgentWindow rendering, drop handling, and MainWindow wiring
    app = QApplication.instance() or QApplication([])
    store = HistoryStore(tmp_path / "agent.db")
    cfg_path = tmp_path / "agent_cfg.json"
    with patch.object(DropSortConfig, "load", return_value=cfg), patch.object(
        DropSortConfig, "save", lambda self, path=None: (path or cfg_path).write_text("{}", encoding="utf-8")
    ):
        win = DropSortMainWindow(config=cfg, store=store, start_in_tray=False)
        ff = win.floating_folder
        ff.show()
        app.processEvents()
        assert not ff.is_expanded()
        assert not ff.grab().isNull()

        # Saying "drop" activates & expands the Floating Folder Agent
        res_act = win.execute_agent_command("drop", from_voice=True)
        assert res_act.action == "activate"
        assert ff.is_expanded()
        assert not ff.grab().isNull()

        # Dark palette update works cleanly on floating agent too
        ff.apply_palette(get_palette("dark"))
        assert not ff.grab().isNull()

        # Saying "drop pause" pauses watching and flips quick button to "Resume"
        res_pause = win.execute_agent_command("drop pause", from_voice=True)
        assert res_pause.action == "pause"
        assert win.watcher.is_running is False
        assert ff.pause_resume_btn.text() == "Resume"

        # Saying "drop resume" resumes watching and flips quick button to "Pause"
        res_res = win.execute_agent_command("drop resume", from_voice=True)
        assert res_res.action == "resume"
        assert win.watcher.is_running is True
        assert ff.pause_resume_btn.text() == "Pause"

        # Status & Search & Collapse commands
        win.execute_agent_command("drop status", from_voice=True)
        assert "Active" in ff.reply_lbl.text()

        win.execute_agent_command("drop sleep", from_voice=True)
        assert not ff.is_expanded()

        # Dropping a file directly onto the floating folder orb calls _organize_dropped_paths
        dropped_file = tmp_path / "invoice_drop.pdf"
        dropped_file.write_bytes(b"%PDF-1.4\n%test\n")
        mime = QMimeData()
        mime.setUrls([QUrl.fromLocalFile(str(dropped_file))])
        ev = QDropEvent(
            QPointF(ff.orb.width() / 2.0, ff.orb.height() / 2.0),
            Qt.DropAction.CopyAction,
            mime,
            Qt.MouseButton.LeftButton,
            Qt.KeyboardModifier.NoModifier,
        )
        with patch.object(win, "_organize_dropped_paths") as spy_drop:
            ff.orb.dropEvent(ev)
            spy_drop.assert_called_once()
            assert spy_drop.call_args[0][0][0] == dropped_file

        # Settings controls persist floating folder & voice agent preferences
        win._switch_page(5)
        win._switch_settings_section(0)
        assert win.sw_floating_folder.isChecked() is True
        win._on_floating_folder_setting_toggled(False)
        assert cfg.floating_folder_enabled is False and not ff.isVisible()

        win._quitting = True
        win.close()
        app.processEvents()
    store.close()


def test_settings_local_lightweight_model_installer_and_progress(tmp_path: Path) -> None:
    """Verify low-RAM model recommendations, streaming pull progress, and Settings activation UI."""
    os.environ["QT_QPA_PLATFORM"] = "offscreen"
    import json
    from PySide6.QtWidgets import QApplication

    from dropsort.settings_service import (
        pull_ollama_model_with_progress,
        recommend_local_model_for_hardware,
    )
    from dropsort.ui.main_window import DropSortMainWindow

    with patch("dropsort.installer._detect_ram_gb", return_value=4.0):
        m4, _ = recommend_local_model_for_hardware()
        assert m4 == "qwen2.5:0.5b"
    with patch("dropsort.installer._detect_ram_gb", return_value=8.0):
        m8, _ = recommend_local_model_for_hardware()
        assert m8 == "llama3.2:1b"
    with patch("dropsort.installer._detect_ram_gb", return_value=16.0):
        m16, _ = recommend_local_model_for_hardware()
        assert m16 == "llama3.2"

    # Security checks
    bad_ok, bad_msg = pull_ollama_model_with_progress("bad model; rm -rf /")
    assert bad_ok is False and "valid model name" in bad_msg
    rem_ok, rem_msg = pull_ollama_model_with_progress(
        "qwen2.5:0.5b", ollama_url="https://remote.example.com", local_only_ai=True
    )
    assert rem_ok is False and "Blocked remote AI endpoint" in rem_msg

    # Streaming NDJSON /api/pull reports accurate MB & % progress
    class _StreamResp:
        def __init__(self, lines):
            self._lines = [ln.encode("utf-8") for ln in lines]

        def __iter__(self):
            return iter(self._lines)

        def __enter__(self):
            return self

        def __exit__(self, *args):
            return False

    ndjson_lines = [
        json.dumps({"status": "pulling manifest"}) + "\n",
        json.dumps({"status": "downloading", "completed": 200 * 1024 * 1024, "total": 400 * 1024 * 1024}) + "\n",
        json.dumps({"status": "success"}) + "\n",
    ]
    seen_progress: list[tuple[int, str]] = []

    def fake_urlopen(req, timeout=2.0):
        if req.full_url.endswith("/api/tags"):
            return _StreamResp(['{"models":[]}'])
        return _StreamResp(ndjson_lines)

    with patch("urllib.request.urlopen", side_effect=fake_urlopen):
        ok_pull, pull_msg = pull_ollama_model_with_progress(
            "qwen2.5:0.5b",
            progress_cb=lambda pct, txt: seen_progress.append((pct, txt)),
        )
    assert ok_pull is True and "qwen2.5:0.5b" in pull_msg
    assert any(pct == 50 and "200 / 400 MB" in txt for pct, txt in seen_progress)
    assert seen_progress[-1][0] == 100

    # Settings UI: presets, custom tag visibility, progress bar updates, and auto-activation
    app = QApplication.instance() or QApplication([])
    dl = tmp_path / "Downloads"
    dl.mkdir()
    cfg = DropSortConfig(
        watch_dirs=[str(dl)],
        onboarding_completed=True,
        privacy_consent_accepted=True,
        auto_watch=False,
        start_at_login=False,
        auto_check_updates=False,
        use_ollama_fallback=False,
    )
    store = HistoryStore(tmp_path / "pull_ui.db")
    cfg_path = tmp_path / "pull_cfg.json"
    with patch.object(DropSortConfig, "load", return_value=cfg), patch.object(
        DropSortConfig, "save", lambda self, path=None: (path or cfg_path).write_text("{}", encoding="utf-8")
    ):
        win = DropSortMainWindow(config=cfg, store=store, start_in_tray=False)
        win._switch_page(5)
        win._switch_settings_section(4)
        assert win.ai_install_model_combo.findData("qwen2.5:0.5b") >= 0
        c_idx = win.ai_install_model_combo.findData("__custom__")
        win.ai_install_model_combo.setCurrentIndex(c_idx)
        win._on_install_model_choice_changed()
        assert not win.ai_custom_model_input.isHidden()

        win._on_ollama_pull_progress(45, "Downloading qwen2.5:0.5b • 180 / 400 MB (45%)")
        assert not win.ai_pull_progress_wrap.isHidden()
        assert win.ai_pull_progress_bar.value() == 45
        assert "180 / 400 MB" in win.ai_pull_status_lbl.text()

        win._on_ollama_pull_finished(True, "qwen2.5:0.5b", "Ready")
        assert cfg.ollama_model == "qwen2.5:0.5b"
        assert cfg.use_ollama_fallback is True
        assert win.ollama_model_input.text() == "qwen2.5:0.5b"
        assert win.ai_pull_progress_bar.value() == 100

        # Installing a vision model configures ai_vision_model automatically
        win._on_ollama_pull_finished(True, "moondream", "Ready")
        assert cfg.ai_vision_model == "moondream"
        assert win.ai_vision_model_input.text() == "moondream"

        win._quitting = True
        win.close()
        app.processEvents()
    store.close()


def test_macos_speech_pack_download_progress_indicator(tmp_path: Path) -> None:
    """Verify live macOS speech pack progress indicator & Restart action inside Floating Folder & Settings."""
    os.environ["QT_QPA_PLATFORM"] = "offscreen"
    from PySide6.QtWidgets import QApplication

    from dropsort.ui.main_window import DropSortMainWindow
    from dropsort.voice_agent import inspect_macos_speech_pack_status

    app = QApplication.instance() or QApplication([])
    dl = tmp_path / "Downloads"
    dl.mkdir()
    cfg = DropSortConfig(
        watch_dirs=[str(dl)],
        onboarding_completed=True,
        privacy_consent_accepted=True,
        auto_watch=False,
        start_at_login=False,
        auto_check_updates=False,
    )
    store = HistoryStore(tmp_path / "voice_pack.db")
    cfg_path = tmp_path / "vp_cfg.json"

    ready_info = inspect_macos_speech_pack_status()
    assert ready_info["status"] == "ready"

    with patch.object(DropSortConfig, "load", return_value=cfg), patch.object(
        DropSortConfig, "save", lambda self, path=None: (path or cfg_path).write_text("{}", encoding="utf-8")
    ):
        win = DropSortMainWindow(config=cfg, store=store, start_in_tray=False)
        ff = win.floating_folder

        # Simulate active macOS ~390 MB background speech download
        with patch.object(win.voice_listener, "start", return_value=True), patch(
            "dropsort.ui.main_window.inspect_macos_speech_pack_status",
            return_value={
                "status": "downloading",
                "downloaded_mb": 195.0,
                "expected_mb": 390.0,
                "percent": 50,
                "detail": "macOS downloading offline speech pack in background… (195 / 390 MB)",
            },
        ):
            win._on_voice_agent_setting_toggled(True)
            assert ff.is_expanded()
            assert not ff.voice_progress_wrap.isHidden()
            assert ff.voice_progress_bar.maximum() == 100
            assert ff.voice_progress_bar.value() == 50
            assert not ff.voice_restart_btn.isHidden()
            assert "Downloading" in win.voice_pack_status_lbl.text()
            assert not win.voice_pack_bar.isHidden()

        # Indeterminate marquee when downloadDir size isn't readable yet (percent=-1)
        win._apply_voice_pack_indicator(
            {"status": "downloading", "percent": -1, "detail": "macOS downloading ~390 MB…"},
            auto_expand=False,
        )
        assert ff.voice_progress_bar.maximum() == 0
        assert win.voice_pack_bar.maximum() == 0

        # Transition to ready on poll stops timer and offers 1-click Restart
        with patch.object(win.voice_listener, "start", return_value=True), patch.object(
            win.voice_listener, "stop"
        ), patch(
            "dropsort.ui.main_window.inspect_macos_speech_pack_status",
            return_value={"status": "ready", "percent": 100, "detail": "Ready"},
        ):
            win.voice_listener._running = True
            win._poll_voice_pack_status()
            assert ff.voice_progress_bar.value() == 100
            assert "ready" in ff.voice_progress_lbl.text().lower()
            assert not ff.voice_restart_btn.isHidden()
            assert not win._voice_pack_timer.isActive()

        # Disabling Voice Agent syncs General, AI & Text Recognition, and Tray toggles cleanly
        win._on_voice_agent_setting_toggled(False)
        assert cfg.voice_agent_enabled is False
        assert not win.sw_voice_agent.isChecked()
        assert not win.sw_voice_agent_ai.isChecked()
        assert "Enable Voice Agent" in win.tray_voice_act.text()

        with patch.object(win.voice_listener, "start", return_value=True):
            win._on_voice_agent_setting_toggled(True)
            assert cfg.voice_agent_enabled is True
            assert win.sw_voice_agent.isChecked()
            assert win.sw_voice_agent_ai.isChecked()
            assert "Disable Voice Agent" in win.tray_voice_act.text()
            win._on_voice_agent_setting_toggled(False)

        # Failed mic init explains host-app attribution cleanly without an endless marquee or clipped UI
        import sys
        from dropsort.voice_agent import (
            WAKE_PHRASES,
            VoiceCommandListener,
            _find_macos_speech_helper_app,
            get_macos_host_app_name,
        )

        with patch.dict(os.environ, {"__CFBundleIdentifier": "com.google.antigravity-ide"}):
            assert get_macos_host_app_name() == "Antigravity IDE"
        with patch.dict(os.environ, {"__CFBundleIdentifier": "com.dropsort.app"}):
            assert get_macos_host_app_name() == "DropSort"
        with patch.dict(os.environ, {"__CFBundleIdentifier": "com.dropsort.speech"}):
            assert get_macos_host_app_name() == "DropSort Voice"

        assert VoiceCommandListener._match_wake_phrase("please drop pause right now", WAKE_PHRASES) == "drop pause"
        assert VoiceCommandListener._match_wake_phrase("drop sort now", WAKE_PHRASES) == "drop sort now"
        assert VoiceCommandListener._match_wake_phrase("drop", WAKE_PHRASES) == "drop"
        assert VoiceCommandListener._match_wake_phrase("drop folder", WAKE_PHRASES) == "drop folder"
        assert VoiceCommandListener._match_wake_phrase("completely unrelated words", WAKE_PHRASES) == ""

        from dropsort.voice_agent import parse_agent_command

        assert parse_agent_command("drop", require_wake_word=True).action == "activate"
        assert parse_agent_command("drop folder", require_wake_word=True).action == "activate"
        assert parse_agent_command("okay please drop pause for 10 min", require_wake_word=True).action == "pause"

        # Cartoon folder mascot stays visible when expanded on wake word & reacts/blinks when hearing
        from PySide6.QtGui import QPixmap

        ff.set_expanded(False)
        win.execute_agent_command("drop", from_voice=True)
        assert ff.is_expanded()
        assert not ff.orb.isHidden()
        ff.set_hearing_state(True, 0.8)
        assert ff.orb._hearing is True
        assert ff.emblem._hearing is True
        ff.orb.render(QPixmap(ff.orb.size()))
        ff.emblem.render(QPixmap(ff.emblem.size()))
        ff.set_hearing_state(False, 0.0)
        assert ff.orb._hearing is False

        # Minimizing main window reveals the collapsed cartoonish folder orb and restoring hides it again
        ff.hide()
        cfg.floating_folder_enabled = False
        win._show_cartoon_for_minimize()
        assert not ff.isHidden()
        assert not ff.is_expanded()
        assert win._floating_shown_by_minimize is True
        win._restore_cartoon_after_unminimize()
        assert ff.isHidden()
        assert win._floating_shown_by_minimize is False

        if sys.platform == "darwin":
            import plistlib

            helper_app = _find_macos_speech_helper_app()
            assert helper_app is not None
            helper_plist = plistlib.loads((helper_app / "Contents" / "Info.plist").read_bytes())
            assert helper_plist.get("CFBundleDisplayName") == "DropSort Voice"
            assert helper_plist.get("LSUIElement") is True
            assert helper_plist.get("NSMicrophoneUsageDescription")
            assert helper_plist.get("NSSpeechRecognitionUsageDescription")

        ff.set_agent_state(watching=False, pending_count=25)
        win.voice_listener._last_detail = (
            "Microphone is off for Antigravity IDE (macOS lists the host app running DropSort). "
            "Enable Antigravity IDE in Mic Settings, then click Restart."
        )
        with patch.object(win.voice_listener, "start", return_value=False), patch(
            "dropsort.ui.main_window.inspect_macos_speech_pack_status",
            return_value={
                "status": "permission_denied",
                "downloaded_mb": 0.0,
                "expected_mb": 390.0,
                "percent": 0,
                "detail": win.voice_listener._last_detail,
            },
        ):
            win._start_voice_with_feedback(auto_expand_on_issue=True)
            app.processEvents()
            assert "microphone access" in ff.reply_lbl.text()
            assert "Antigravity IDE" in ff.voice_progress_lbl.text()
            assert ff.reply_lbl.text() != ff.voice_progress_lbl.text()
            assert not ff.mic_settings_btn.isHidden()
            assert not ff.voice_restart_btn.isHidden()
            assert ff.voice_progress_bar.isHidden()
            assert not win._voice_pack_timer.isActive()
            assert "Needs macOS mic" in win.voice_pack_status_lbl.text()
            # Ensure header & response card do not clip labels or buttons horizontally/vertically
            assert ff.agent_card.width() >= 450
            assert ff.title_lbl.width() >= ff.title_lbl.sizeHint().width()
            assert ff.status_pill.width() >= ff.status_pill.sizeHint().width()
            assert ff.voice_progress_lbl.height() >= ff.voice_progress_lbl.heightForWidth(ff.voice_progress_lbl.width())
            assert ff.voice_progress_wrap.geometry().bottom() <= ff.response_box.height()

        # Repeated downloading polls must never ratchet card/response height upwards
        ff.set_voice_download_state(
            True,
            "macOS downloading ~390 MB offline speech pack in background…",
            percent=-1,
            show_restart=True,
            show_mic_settings=False,
        )
        base_card_h = ff.agent_card.height()
        base_resp_h = ff.response_box.height()
        for _ in range(4):
            ff.set_voice_download_state(
                True,
                "macOS downloading ~390 MB offline speech pack in background…",
                percent=-1,
                show_restart=True,
                show_mic_settings=False,
            )
            assert ff.agent_card.height() == base_card_h
            assert ff.response_box.height() == base_resp_h

        win.voice_listener._running = False
        win._quitting = True
        win.close()
        app.processEvents()
    store.close()
