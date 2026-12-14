"""Native macOS Cocoa/AppKit window chrome, titlebar, and appearance integration."""

from __future__ import annotations

import ctypes
import os
import sys
from typing import Optional

_OBJC_LIB = None


def _load_objc():
    global _OBJC_LIB
    if _OBJC_LIB is not None:
        return _OBJC_LIB
    if sys.platform != "darwin" or os.environ.get("QT_QPA_PLATFORM") == "offscreen":
        return None
    try:
        lib = ctypes.cdll.LoadLibrary("/usr/lib/libobjc.A.dylib")
        lib.objc_getClass.argtypes = [ctypes.c_char_p]
        lib.objc_getClass.restype = ctypes.c_void_p
        lib.sel_registerName.argtypes = [ctypes.c_char_p]
        lib.sel_registerName.restype = ctypes.c_void_p
        _OBJC_LIB = lib
        return lib
    except Exception:
        return None


def _fn(lib, restype, *argtypes):
    proto = ctypes.CFUNCTYPE(restype, ctypes.c_void_p, ctypes.c_void_p, *argtypes)
    addr = ctypes.cast(lib.objc_msgSend, ctypes.c_void_p).value
    return proto(addr)


def _ns_string(lib, text: str) -> Optional[int]:
    ns_str_cls = lib.objc_getClass(b"NSString")
    sel = lib.sel_registerName(b"stringWithUTF8String:")
    if not ns_str_cls or not sel:
        return None
    fn = _fn(lib, ctypes.c_void_p, ctypes.c_char_p)
    return fn(ns_str_cls, sel, text.encode("utf-8"))


def set_macos_process_name(name: str = "DropSort") -> bool:
    """Set NSProcessInfo.processName and application menu branding on macOS."""
    lib = _load_objc()
    if lib is None:
        return False
    try:
        proc_cls = lib.objc_getClass(b"NSProcessInfo")
        proc_info_sel = lib.sel_registerName(b"processInfo")
        set_name_sel = lib.sel_registerName(b"setProcessName:")
        ns_name = _ns_string(lib, name)
        if not (proc_cls and proc_info_sel and set_name_sel and ns_name):
            return False
        proc_info = _fn(lib, ctypes.c_void_p)(proc_cls, proc_info_sel)
        if not proc_info:
            return False
        _fn(lib, None, ctypes.c_void_p)(proc_info, set_name_sel, ns_name)
        return True
    except Exception:
        return False


def _nswindow_from_win_id(lib, win_id: int) -> Optional[int]:
    if not win_id:
        return None
    sel_window = lib.sel_registerName(b"window")
    if not sel_window:
        return None
    return _fn(lib, ctypes.c_void_p)(ctypes.c_void_p(int(win_id)), sel_window)


def sync_macos_appearance(win_id: int, dark_mode: bool) -> bool:
    """Align NSWindow appearance (Aqua vs DarkAqua) with DropSort theme."""
    lib = _load_objc()
    if lib is None:
        return False
    try:
        nswin = _nswindow_from_win_id(lib, win_id)
        if not nswin:
            return False
        app_cls = lib.objc_getClass(b"NSAppearance")
        sel_named = lib.sel_registerName(b"appearanceNamed:")
        sel_set_app = lib.sel_registerName(b"setAppearance:")
        app_name = "NSAppearanceNameDarkAqua" if dark_mode else "NSAppearanceNameAqua"
        ns_name = _ns_string(lib, app_name)
        if not (app_cls and sel_named and sel_set_app and ns_name):
            return False
        appearance = _fn(lib, ctypes.c_void_p, ctypes.c_void_p)(app_cls, sel_named, ns_name)
        if not appearance:
            return False
        _fn(lib, None, ctypes.c_void_p)(nswin, sel_set_app, appearance)
        return True
    except Exception:
        return False


def apply_native_macos_window(win_id: int, dark_mode: bool = False) -> bool:
    """Enable seamless full-size content view, transparent titlebar, and hidden title on macOS."""
    lib = _load_objc()
    if lib is None:
        return False
    try:
        nswin = _nswindow_from_win_id(lib, win_id)
        if not nswin:
            return False

        # NSWindowStyleMaskFullSizeContentView = 1 << 15
        sel_mask = lib.sel_registerName(b"styleMask")
        sel_set_mask = lib.sel_registerName(b"setStyleMask:")
        current_mask = _fn(lib, ctypes.c_uint64)(nswin, sel_mask)
        _fn(lib, None, ctypes.c_uint64)(nswin, sel_set_mask, current_mask | (1 << 15))

        # Transparent unified titlebar & hidden redundant title text
        sel_trans = lib.sel_registerName(b"setTitlebarAppearsTransparent:")
        _fn(lib, None, ctypes.c_bool)(nswin, sel_trans, True)

        sel_vis = lib.sel_registerName(b"setTitleVisibility:")
        _fn(lib, None, ctypes.c_long)(nswin, sel_vis, 1)  # NSWindowTitleHidden = 1

        sync_macos_appearance(win_id, dark_mode)
        return True
    except Exception:
        return False


def _apply_borderless_translucent_style(lib, nswin: int) -> None:
    """Apply borderless AppKit style and disable native window shadow on translucent overlays."""
    sel_set_mask = lib.sel_registerName(b"setStyleMask:")
    _fn(lib, None, ctypes.c_uint64)(nswin, sel_set_mask, 0)

    sel_shadow = lib.sel_registerName(b"setHasShadow:")
    _fn(lib, None, ctypes.c_bool)(nswin, sel_shadow, False)

    sel_opaque = lib.sel_registerName(b"setOpaque:")
    _fn(lib, None, ctypes.c_bool)(nswin, sel_opaque, False)

    ns_color_cls = lib.objc_getClass(b"NSColor")
    sel_clear = lib.sel_registerName(b"clearColor")
    sel_set_bg = lib.sel_registerName(b"setBackgroundColor:")
    if ns_color_cls and sel_clear and sel_set_bg:
        clear_col = _fn(lib, ctypes.c_void_p)(ns_color_cls, sel_clear)
        if clear_col:
            _fn(lib, None, ctypes.c_void_p)(nswin, sel_set_bg, clear_col)


def configure_macos_floating_popup(win_id: int, order_front: bool = True) -> bool:
    """Keep floating popup notifications visible over Chrome/other apps without stealing focus."""
    lib = _load_objc()
    if lib is None:
        return False
    try:
        nswin = _nswindow_from_win_id(lib, win_id)
        if not nswin:
            return False

        _apply_borderless_translucent_style(lib, nswin)

        # Never hide when DropSort is in background (Chrome is active)
        sel_hide = lib.sel_registerName(b"setHidesOnDeactivate:")
        _fn(lib, None, ctypes.c_bool)(nswin, sel_hide, False)

        # NSPopUpMenuWindowLevel (101) floats above active browser/IDE and full-screen spaces
        sel_level = lib.sel_registerName(b"setLevel:")
        _fn(lib, None, ctypes.c_long)(nswin, sel_level, 101)

        # Never ignore clicks on floating action buttons
        sel_ign = lib.sel_registerName(b"setIgnoresMouseEvents:")
        _fn(lib, None, ctypes.c_bool)(nswin, sel_ign, False)

        # CanJoinAllSpaces (1) | IgnoresCycle (64) | FullScreenAuxiliary (256)
        sel_beh = lib.sel_registerName(b"setCollectionBehavior:")
        _fn(lib, None, ctypes.c_uint64)(nswin, sel_beh, 1 | 64 | 256)

        if order_front:
            # Explicitly order front without activating/stealing focus
            sel_order = lib.sel_registerName(b"orderFrontRegardless")
            _fn(lib, None)(nswin, sel_order)
        return True
    except Exception:
        return False


def configure_macos_frameless_dialog(win_id: int) -> bool:
    """Use borderless AppKit style and disable native window shadow on translucent dialogs."""
    lib = _load_objc()
    if lib is None:
        return False
    try:
        nswin = _nswindow_from_win_id(lib, win_id)
        if not nswin:
            return False

        _apply_borderless_translucent_style(lib, nswin)
        return True
    except Exception:
        return False


def activate_macos_app() -> bool:
    """Bring DropSort to the foreground above other apps when user clicks Open DropSort."""
    lib = _load_objc()
    if lib is None:
        return False
    try:
        running_cls = lib.objc_getClass(b"NSRunningApplication")
        sel_cur = lib.sel_registerName(b"currentApplication")
        sel_act = lib.sel_registerName(b"activateWithOptions:")
        if running_cls and sel_cur and sel_act:
            app_obj = _fn(lib, ctypes.c_void_p)(running_cls, sel_cur)
            if app_obj:
                # NSApplicationActivateAllWindows (1) | NSApplicationActivateIgnoringOtherApps (2)
                _fn(lib, ctypes.c_bool, ctypes.c_uint64)(app_obj, sel_act, 3)

        nsapp_cls = lib.objc_getClass(b"NSApplication")
        sel_shared = lib.sel_registerName(b"sharedApplication")
        sel_ign = lib.sel_registerName(b"activateIgnoringOtherApps:")
        if nsapp_cls and sel_shared and sel_ign:
            nsapp = _fn(lib, ctypes.c_void_p)(nsapp_cls, sel_shared)
            if nsapp:
                _fn(lib, None, ctypes.c_bool)(nsapp, sel_ign, True)
        return True
    except Exception:
        return False
