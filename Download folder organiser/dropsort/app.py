"""CLI and GUI entry point for DropSort."""

from __future__ import annotations

import argparse
import sys
import time

from dropsort import __app_name__, __version__
from dropsort.config import DropSortConfig
from dropsort.organizer import Organizer
from dropsort.storage import HistoryStore
from dropsort.watcher import DownloadsWatcher


def run_cli(args: argparse.Namespace) -> int:
    """Execute headless CLI operations for automation or scripting."""
    config = DropSortConfig.load()
    store = HistoryStore()
    organizer = Organizer(config, store)

    try:
        if args.dry_run:
            plans = organizer.scan_plans()
            if not plans:
                print(f"No pending files to organize in {organizer.watch_dir}")
                return 0
            print(f"Dry-run preview for {organizer.watch_dir} ({len(plans)} file(s)):")
            for p in plans:
                sub = f"/{p.classification.subcategory}" if p.classification.subcategory else ""
                print(
                    f"  {p.source_path.name} -> {p.classification.category}{sub} "
                    f"[{p.classification.reason}]"
                )
            return 0

        if args.organize:
            records = organizer.organize_all()
            print(f"Organized {len(records)} file(s).")
            for rec in reversed(records):
                print(f"  {rec.filename} -> {rec.dest_path}")
            return 0

        if args.undo:
            ok, msg = organizer.undo_last()
            print(msg)
            return 0 if ok else 1

        if args.undo_batch:
            _, failed, msg = organizer.undo_last_batch()
            print(msg)
            return 0 if failed == 0 else 1

        if args.latest:
            records = store.get_latest(limit=args.latest)
            for rec in records:
                sub = f" > {rec.subcategory}" if rec.subcategory else ""
                print(f"[{rec.created_at}] {rec.filename} ({rec.category}{sub}) -> {rec.dest_path}")
            return 0

        if args.watch:
            print(f"{__app_name__} watching {organizer.watch_dir} (Ctrl+C to stop)...")
            watcher = DownloadsWatcher(
                organizer,
                on_organized=lambda r: print(f"Sorted: {r.filename} -> {r.dest_path}"),
            )
            watcher.start()
            try:
                while True:
                    time.sleep(1)
            except KeyboardInterrupt:
                watcher.stop()
            return 0
    finally:
        store.close()

    return 0


def agent_keeps_main_window_closed(folder, now: float | None = None, window_s: float = 2.5) -> bool:
    """True when Sunny was just summoned or clicked, so DropSort should stay closed."""
    if folder is None:
        return False
    stamp = max(
        float(getattr(folder, "_touched_at", 0.0) or 0.0),
        float(getattr(folder, "_summoned_at", 0.0) or 0.0),
    )
    if stamp <= 0.0:
        return False
    clock = time.monotonic() if now is None else float(now)
    return (clock - stamp) < window_s


def run_gui(start_in_tray: bool = False) -> int:
    """Launch the PySide6 desktop and system tray application."""
    from pathlib import Path

    from PySide6.QtCore import QEvent, QObject, QTimer
    from PySide6.QtGui import QIcon
    from PySide6.QtNetwork import QLocalServer, QLocalSocket
    from PySide6.QtWidgets import QApplication

    from dropsort.ui.macos_native import (
        install_macos_dock_reopen_handler,
        set_macos_process_name,
    )
    from dropsort.ui.main_window import DropSortMainWindow

    if sys.platform == "win32":
        try:
            import ctypes

            ctypes.windll.shell32.SetCurrentProcessExplicitAppUserModelID("DropSort.Desktop.App")
        except Exception:
            pass

    set_macos_process_name(__app_name__)
    app = QApplication(sys.argv)
    app.setApplicationName(__app_name__)
    app.setApplicationDisplayName(__app_name__)
    app.setApplicationVersion(__version__)
    app.setQuitOnLastWindowClosed(False)
    icon_name = "dropsort_icon.ico" if sys.platform == "win32" else "dropsort_icon.png"
    icon_file = Path(__file__).resolve().parent / "ui" / icon_name
    if icon_file.exists():
        app.setWindowIcon(QIcon(str(icon_file)))

    # Single-instance check: if already running, bring existing window to front
    server_name = "com.dropsort.single_instance"
    probe = QLocalSocket()
    probe.connectToServer(server_name)
    if probe.waitForConnected(250):
        probe.write(b"SHOW")
        probe.flush()
        probe.waitForBytesWritten(250)
        probe.disconnectFromServer()
        return 0

    QLocalServer.removeServer(server_name)
    instance_server = QLocalServer(app)
    instance_server.listen(server_name)

    config = DropSortConfig.load()
    store = HistoryStore()
    # Screen-aware type scale: must be installed before any window is built
    from dropsort.ui import responsive

    responsive.install(user_pct=int(getattr(config, "text_scale_pct", 100) or 100))
    window = DropSortMainWindow(config=config, store=store, start_in_tray=start_in_tray)

    def _agent_owns_activation() -> bool:
        return agent_keeps_main_window_closed(getattr(window, "floating_folder", None))

    class _DockReopenFilter(QObject):
        def eventFilter(self, watched, event) -> bool:  # noqa: N802
            if event.type() == QEvent.Type.ApplicationActivate and (
                not window.isVisible() or window.isMinimized()
            ):
                # "Hey Sunny" and a click on the mascot open only the agent.
                folder = getattr(window, "floating_folder", None)
                active = QApplication.activeWindow()
                agent_active = folder is not None and (
                    active is folder or active is getattr(folder, "_reveal", None)
                )
                if not _agent_owns_activation() and not agent_active:
                    window._show_window()
            return False

    dock_filter = _DockReopenFilter(app)
    app.installEventFilter(dock_filter)

    def _dock_reopen() -> None:
        if _agent_owns_activation():
            return
        window._show_window()

    install_macos_dock_reopen_handler(
        lambda: QTimer.singleShot(0, _dock_reopen),
        allow_reopen=lambda: not _agent_owns_activation(),
    )

    def _on_new_connection() -> None:
        conn = instance_server.nextPendingConnection()
        if conn:
            conn.waitForReadyRead(200)
            conn.close()
        window._show_window()

    instance_server.newConnection.connect(_on_new_connection)

    def _on_about_to_quit() -> None:
        instance_server.close()
        QLocalServer.removeServer(server_name)
        if getattr(window, "_relaunch_on_quit", False):
            from dropsort.updater import relaunch_dropsort

            relaunch_dropsort(Path(__file__).resolve().parent.parent)

    app.aboutToQuit.connect(_on_about_to_quit)

    if not window._start_in_tray:
        window.show()
    return app.exec()


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(
        prog="dropsort",
        description="DropSort: Cross-platform smart Downloads organizer.",
    )
    parser.add_argument("--dry-run", action="store_true", help="Preview pending Downloads moves.")
    parser.add_argument("--organize", action="store_true", help="Organize pending Downloads now.")
    parser.add_argument("--undo", action="store_true", help="Undo the most recent move.")
    parser.add_argument("--undo-batch", action="store_true", help="Undo the most recent batch organization run.")
    parser.add_argument("--watch", action="store_true", help="Run headless background watcher.")
    parser.add_argument("--latest", type=int, metavar="N", help="Print N latest organized files.")
    parser.add_argument("--tray", action="store_true", help="Start minimized in system tray / menu bar.")
    raw_argv = [a for a in (sys.argv[1:] if argv is None else argv) if not a.startswith("-psn_")]
    args = parser.parse_args(raw_argv)
    if args.dry_run or args.organize or args.undo or args.undo_batch or args.watch or args.latest:
        return run_cli(args)
    return run_gui(start_in_tray=args.tray)


if __name__ == "__main__":
    raise SystemExit(main())
