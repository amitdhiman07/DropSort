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

    # MainWindow: 12 Settings sections, search highlighting/jumping, Dark & Light themes, Ctrl+Z text guard
    app = QApplication.instance() or QApplication([])
    with patch.object(DropSortConfig, "config_path", return_value=cfg_file):
        win = DropSortMainWindow(fresh, store2, skip_splash=True)
        win._switch_page(5)
        assert win.settings_stack.count() == 12
        for sec_i in range(12):
            win._switch_settings_section(sec_i)
            app.processEvents()
            assert not win.settings_stack.currentWidget().grab().isNull()

        # Synonym search jumps to notifications on "dnd"
        win.settings_search_input.setText("dnd")
        app.processEvents()
        assert win.settings_stack.currentIndex() == 5
        win.settings_search_input.clear()

        # Dark theme works across all 12 Settings sections & re-colors compact header/nav icons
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
        assert "border-radius: 18px;" in qss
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
