"""Notch geometry and the Sunny drop sequence."""

from __future__ import annotations

import os

from PySide6.QtCore import QRect

from dropsort.ui.notch import anchor_from_areas, current_anchor


def test_notch_anchor_uses_the_gap_between_menu_areas() -> None:
    screen = QRect(0, 0, 1470, 956)
    left = QRect(0, 0, 646, 32)
    right = QRect(825, 0, 645, 32)
    anchor = anchor_from_areas(screen, 33, left, right, 32)
    assert anchor.has_notch
    assert anchor.notch.width() == 179
    assert anchor.notch.height() == 32
    assert abs(anchor.center_x - 735) <= 1


def test_display_without_a_notch_uses_a_small_top_capsule() -> None:
    screen = QRect(0, 0, 1920, 1080)
    anchor = anchor_from_areas(screen, 24, None, None, 0)
    assert not anchor.has_notch
    assert anchor.notch.width() == 72
    assert anchor.notch.center().x() == screen.center().x()


def test_hey_sunny_opens_only_the_agent(tmp_path) -> None:
    """Voice wake expands Sunny and leaves the main DropSort window closed."""
    os.environ["QT_QPA_PLATFORM"] = "offscreen"
    from PySide6.QtCore import Qt
    from PySide6.QtWidgets import QApplication

    from dropsort.config import DropSortConfig
    from dropsort.storage import HistoryStore
    from dropsort.ui.main_window import DropSortMainWindow

    app = QApplication.instance() or QApplication([])
    downloads = tmp_path / "Downloads"
    downloads.mkdir()
    cfg = DropSortConfig(
        watch_dirs=[str(downloads)],
        onboarding_completed=True,
        privacy_consent_accepted=True,
        auto_watch=False,
        start_at_login=False,
        auto_check_updates=False,
        floating_folder_enabled=True,
        voice_agent_enabled=False,
    )
    store = HistoryStore(tmp_path / "agent.db")
    win = DropSortMainWindow(config=cfg, store=store, start_in_tray=True)
    try:
        win.hide()
        win.floating_folder.show()
        app.processEvents()
        assert not win.isVisible()
        result = win.execute_agent_command("hey sunny", from_voice=True)
        app.processEvents()
        assert result.action == "activate"
        assert win.floating_folder.is_expanded()
        assert not win.isVisible()
        assert win.floating_folder.testAttribute(Qt.WidgetAttribute.WA_ShowWithoutActivating)
    finally:
        win.floating_folder.shutdown()
        win.close()
        store.close()


def test_live_mac_notch_matches_this_display() -> None:
    if os.environ.get("QT_QPA_PLATFORM") == "offscreen":
        return
    from PySide6.QtWidgets import QApplication
    import sys

    if sys.platform != "darwin":
        return
    app = QApplication.instance() or QApplication([])
    anchor = current_anchor()
    assert anchor is not None
    if anchor.has_notch:
        assert anchor.notch.width() >= 80
        assert anchor.notch.top() == anchor.screen.top()
        assert anchor.menu_bottom >= anchor.notch.bottom()
    app.processEvents()
