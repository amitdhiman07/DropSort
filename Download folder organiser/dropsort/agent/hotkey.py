"""System-wide "talk to the agent" hotkey (Ctrl+Shift+Space) without extra dependencies.

macOS: Carbon RegisterEventHotKey (works while other apps are focused, no Accessibility
permission needed). Windows: RegisterHotKey + a Qt native event filter. Elsewhere: no-op.
"""

from __future__ import annotations

import ctypes
import os
import sys
from typing import Optional

from PySide6.QtCore import QAbstractNativeEventFilter, QObject, Signal


class GlobalHotkey(QObject):
    """Emits ``activated`` when Ctrl+Shift+Space is pressed anywhere."""

    activated = Signal()

    def __init__(self, parent: Optional[QObject] = None) -> None:
        super().__init__(parent)
        self._registered = False
        self._mac_handler_ref = None
        self._mac_hotkey_ref = None
        self._mac_cb = None
        self._win_filter: Optional[_WinHotkeyFilter] = None

    @property
    def registered(self) -> bool:
        return self._registered

    def register(self) -> bool:
        if self._registered:
            return True
        if os.environ.get("QT_QPA_PLATFORM") == "offscreen":
            return False
        try:
            if sys.platform == "darwin":
                self._registered = self._register_macos()
            elif sys.platform == "win32":
                self._registered = self._register_windows()
        except Exception:
            self._registered = False
        return self._registered

    def unregister(self) -> None:
        if not self._registered:
            return
        try:
            if sys.platform == "darwin":
                carbon = ctypes.cdll.LoadLibrary("/System/Library/Frameworks/Carbon.framework/Carbon")
                if self._mac_hotkey_ref:
                    carbon.UnregisterEventHotKey(self._mac_hotkey_ref)
                if self._mac_handler_ref:
                    carbon.RemoveEventHandler(self._mac_handler_ref)
            elif sys.platform == "win32":
                ctypes.windll.user32.UnregisterHotKey(None, _WIN_ID)  # type: ignore[attr-defined]
                from PySide6.QtCore import QCoreApplication

                app = QCoreApplication.instance()
                if app is not None and self._win_filter is not None:
                    app.removeNativeEventFilter(self._win_filter)
        except Exception:
            pass
        self._registered = False

    # ------------------------------------------------------------------ macOS (Carbon)
    def _register_macos(self) -> bool:
        carbon = ctypes.cdll.LoadLibrary("/System/Library/Frameworks/Carbon.framework/Carbon")

        class EventTypeSpec(ctypes.Structure):
            _fields_ = [("eventClass", ctypes.c_uint32), ("eventKind", ctypes.c_uint32)]

        class EventHotKeyID(ctypes.Structure):
            _fields_ = [("signature", ctypes.c_uint32), ("id", ctypes.c_uint32)]

        def fourcc(s: str) -> int:
            return int.from_bytes(s.encode("ascii"), "big")

        handler_proto = ctypes.CFUNCTYPE(ctypes.c_int32, ctypes.c_void_p, ctypes.c_void_p, ctypes.c_void_p)

        def _on_hotkey(_next, _event, _user) -> int:
            try:
                self.activated.emit()
            except Exception:
                pass
            return 0

        self._mac_cb = handler_proto(_on_hotkey)
        carbon.GetApplicationEventTarget.restype = ctypes.c_void_p
        target = carbon.GetApplicationEventTarget()
        spec = EventTypeSpec(fourcc("keyb"), 5)  # kEventClassKeyboard, kEventHotKeyPressed
        handler_ref = ctypes.c_void_p()
        carbon.InstallEventHandler.argtypes = [ctypes.c_void_p, handler_proto, ctypes.c_uint32, ctypes.POINTER(EventTypeSpec), ctypes.c_void_p, ctypes.POINTER(ctypes.c_void_p)]
        err = carbon.InstallEventHandler(target, self._mac_cb, 1, ctypes.byref(spec), None, ctypes.byref(handler_ref))
        if err != 0:
            return False
        hk_id = EventHotKeyID(fourcc("DSrt"), 1)
        hk_ref = ctypes.c_void_p()
        k_space = 49
        modifiers = 0x1000 | 0x0200  # controlKey | shiftKey
        carbon.RegisterEventHotKey.argtypes = [ctypes.c_uint32, ctypes.c_uint32, EventHotKeyID, ctypes.c_void_p, ctypes.c_uint32, ctypes.POINTER(ctypes.c_void_p)]
        err = carbon.RegisterEventHotKey(k_space, modifiers, hk_id, target, 0, ctypes.byref(hk_ref))
        if err != 0:
            carbon.RemoveEventHandler(handler_ref)
            return False
        self._mac_handler_ref = handler_ref
        self._mac_hotkey_ref = hk_ref
        return True

    # ------------------------------------------------------------------ Windows
    def _register_windows(self) -> bool:
        from PySide6.QtCore import QCoreApplication

        user32 = ctypes.windll.user32  # type: ignore[attr-defined]
        mod_control, mod_shift, mod_norepeat, vk_space = 0x0002, 0x0004, 0x4000, 0x20
        if not user32.RegisterHotKey(None, _WIN_ID, mod_control | mod_shift | mod_norepeat, vk_space):
            return False
        app = QCoreApplication.instance()
        if app is None:
            user32.UnregisterHotKey(None, _WIN_ID)
            return False
        self._win_filter = _WinHotkeyFilter(self)
        app.installNativeEventFilter(self._win_filter)
        return True


_WIN_ID = 0xD507


class _WinHotkeyFilter(QAbstractNativeEventFilter):
    def __init__(self, owner: GlobalHotkey) -> None:
        super().__init__()
        self._owner = owner

    def nativeEventFilter(self, event_type, message):  # noqa: N802
        try:
            if event_type in (b"windows_generic_MSG", "windows_generic_MSG"):
                from ctypes import wintypes

                msg = wintypes.MSG.from_address(int(message))
                if msg.message == 0x0312 and msg.wParam == _WIN_ID:  # WM_HOTKEY
                    self._owner.activated.emit()
                    return True, 0
        except Exception:
            pass
        return False, 0
