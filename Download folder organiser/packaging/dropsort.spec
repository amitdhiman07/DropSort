# -*- mode: python ; coding: utf-8 -*-
"""Cross-platform PyInstaller spec for DropSort (macOS .app, Windows .exe, Linux binary)."""

import os
import sys

spec_root = os.path.dirname(os.path.abspath(SPEC))
repo_root = os.path.abspath(os.path.join(spec_root, ".."))

if sys.platform == "darwin":
    icon_file = os.path.join(repo_root, "DropSort.app", "Contents", "Resources", "DropSort.icns")
elif sys.platform.startswith("win"):
    icon_file = os.path.join(repo_root, "dropsort", "ui", "dropsort_icon.ico")
else:
    icon_file = os.path.join(repo_root, "dropsort", "ui", "dropsort_icon.png")

if not os.path.exists(icon_file):
    icon_file = None

ui_datas = [
    (os.path.join(repo_root, "dropsort", "ui", "*.png"), os.path.join("dropsort", "ui")),
    (os.path.join(repo_root, "dropsort", "ui", "*.ico"), os.path.join("dropsort", "ui")),
    (os.path.join(repo_root, "dropsort", "data", "*.json"), os.path.join("dropsort", "data")),
]

a = Analysis(
    [os.path.join(repo_root, "dropsort", "app.py")],
    pathex=[repo_root],
    binaries=[],
    datas=ui_datas,
    hiddenimports=[
        "PySide6.QtSvg",
        "PySide6.QtXml",
        "PIL.Image",
        "watchdog.observers",
    ],
    hookspath=[],
    hooksconfig={},
    runtime_hooks=[],
    excludes=["tkinter"],
    noarchive=False,
)
pyz = PYZ(a.pure)

exe = EXE(
    pyz,
    a.scripts,
    [],
    exclude_binaries=True,
    name="DropSort",
    debug=False,
    bootloader_ignore_signals=False,
    strip=False,
    upx=True,
    console=False,
    disable_windowed_traceback=False,
    icon=icon_file,
)

coll = COLLECT(
    exe,
    a.binaries,
    a.datas,
    strip=False,
    upx=True,
    upx_exclude=[],
    name="DropSort",
)

if sys.platform == "darwin":
    app = BUNDLE(
        coll,
        name="DropSort.app",
        icon=icon_file,
        bundle_identifier="com.dropsort.app",
        info_plist={
            "CFBundleDisplayName": "DropSort",
            "CFBundleShortVersionString": "0.1.0",
            "NSHighResolutionCapable": True,
            "NSMicrophoneUsageDescription": "DropSort listens locally via your microphone for hands-free 'drop …' voice commands.",
            "NSSpeechRecognitionUsageDescription": "DropSort uses on-device macOS Speech Recognition to process hands-free voice commands locally.",
        },
    )
