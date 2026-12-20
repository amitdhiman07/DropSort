"""Native macOS Cocoa/AppKit window chrome, titlebar, and appearance integration."""

from __future__ import annotations

import ctypes
import os
import sys
from typing import Optional

_OBJC_LIB = None
_DOCK_REOPEN_STATE: dict = {
    "installed": False,
    "orig_imp": None,
    "cb_ref": None,
    "callback": None,
}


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
        lib.object_getClass.argtypes = [ctypes.c_void_p]
        lib.object_getClass.restype = ctypes.c_void_p
        lib.class_getInstanceMethod.argtypes = [ctypes.c_void_p, ctypes.c_void_p]
        lib.class_getInstanceMethod.restype = ctypes.c_void_p
        lib.method_getImplementation.argtypes = [ctypes.c_void_p]
        lib.method_getImplementation.restype = ctypes.c_void_p
        lib.method_setImplementation.argtypes = [ctypes.c_void_p, ctypes.c_void_p]
        lib.method_setImplementation.restype = ctypes.c_void_p
        lib.class_addMethod.argtypes = [ctypes.c_void_p, ctypes.c_void_p, ctypes.c_void_p, ctypes.c_char_p]
        lib.class_addMethod.restype = ctypes.c_bool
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


def _make_nonactivating_panel(lib, nswin: int) -> None:
    """Let Sunny float above other apps without activating DropSort or raising its main window."""
    sel_resp = lib.sel_registerName(b"respondsToSelector:")
    sel_key = lib.sel_registerName(b"setBecomesKeyOnlyIfNeeded:")
    if not (sel_resp and sel_key):
        return
    if not _fn(lib, ctypes.c_bool, ctypes.c_void_p)(nswin, sel_resp, sel_key):
        return
    # Borderless style was just set to 0. NSWindowStyleMaskNonactivatingPanel is 1 << 7.
    sel_set_mask = lib.sel_registerName(b"setStyleMask:")
    _fn(lib, None, ctypes.c_uint64)(nswin, sel_set_mask, 1 << 7)
    _fn(lib, None, ctypes.c_bool)(nswin, sel_key, True)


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


def configure_macos_floating_popup(win_id: int, order_front: bool = True, nonactivating: bool = False) -> bool:
    """Keep floating popup notifications visible over Chrome/other apps without stealing focus."""
    lib = _load_objc()
    if lib is None:
        return False
    try:
        nswin = _nswindow_from_win_id(lib, win_id)
        if not nswin:
            return False

        _apply_borderless_translucent_style(lib, nswin)
        if nonactivating:
            _make_nonactivating_panel(lib, nswin)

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
        sel_resp = lib.sel_registerName(b"respondsToSelector:")
        if nsapp_cls and sel_shared:
            nsapp = _fn(lib, ctypes.c_void_p)(nsapp_cls, sel_shared)
            if nsapp:
                sel_activate = lib.sel_registerName(b"activate")
                sel_ign = lib.sel_registerName(b"activateIgnoringOtherApps:")
                if sel_resp and sel_activate and _fn(lib, ctypes.c_bool, ctypes.c_void_p)(nsapp, sel_resp, sel_activate):
                    _fn(lib, None)(nsapp, sel_activate)
                elif sel_ign:
                    _fn(lib, None, ctypes.c_bool)(nsapp, sel_ign, True)
        return True
    except Exception:
        return False


def install_macos_dock_reopen_handler(on_reopen, allow_reopen=None) -> bool:
    """Invoke ``on_reopen`` whenever the macOS Dock icon is clicked (applicationShouldHandleReopen:)."""
    _DOCK_REOPEN_STATE["callback"] = on_reopen
    _DOCK_REOPEN_STATE["allow"] = allow_reopen
    if _DOCK_REOPEN_STATE["installed"]:
        return True
    lib = _load_objc()
    if lib is None:
        return False
    try:
        nsapp_cls = lib.objc_getClass(b"NSApplication")
        sel_shared = lib.sel_registerName(b"sharedApplication")
        sel_delegate = lib.sel_registerName(b"delegate")
        sel_reopen = lib.sel_registerName(b"applicationShouldHandleReopen:hasVisibleWindows:")
        if not (nsapp_cls and sel_shared and sel_delegate and sel_reopen):
            return False
        nsapp = _fn(lib, ctypes.c_void_p)(nsapp_cls, sel_shared)
        if not nsapp:
            return False
        delegate = _fn(lib, ctypes.c_void_p)(nsapp, sel_delegate)
        if not delegate:
            return False
        delegate_cls = lib.object_getClass(delegate)
        if not delegate_cls:
            return False

        reopen_proto = ctypes.CFUNCTYPE(
            ctypes.c_bool, ctypes.c_void_p, ctypes.c_void_p, ctypes.c_void_p, ctypes.c_bool
        )
        method = lib.class_getInstanceMethod(delegate_cls, sel_reopen)
        if method:
            _DOCK_REOPEN_STATE["orig_imp"] = lib.method_getImplementation(method)

        def _dock_reopen_imp(self_id, sel_id, sender_id, has_visible):
            allow = _DOCK_REOPEN_STATE.get("allow")
            if callable(allow):
                try:
                    if not allow():
                        # Clicking Sunny can look like a reopen while the main window is hidden.
                        return True
                except Exception:
                    pass
            orig = _DOCK_REOPEN_STATE.get("orig_imp")
            if orig:
                try:
                    reopen_proto(orig)(self_id, sel_id, sender_id, has_visible)
                except Exception:
                    pass
            cb = _DOCK_REOPEN_STATE.get("callback")
            if cb is not None:
                try:
                    cb()
                except Exception:
                    pass
            return True

        cb_c = reopen_proto(_dock_reopen_imp)
        _DOCK_REOPEN_STATE["cb_ref"] = cb_c
        cb_ptr = ctypes.cast(cb_c, ctypes.c_void_p).value
        if method:
            lib.method_setImplementation(method, cb_ptr)
        else:
            lib.class_addMethod(delegate_cls, sel_reopen, cb_ptr, b"B@:@B")
        _DOCK_REOPEN_STATE["installed"] = True
        return True
    except Exception:
        return False
