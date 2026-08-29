# PyInstaller spec for TypeFlow.
# Build with: pyinstaller typeflow.spec
#
# Produces dist/TypeFlow.app — a fully self-contained macOS bundle that
# embeds its own Python and every dependency. Whisper models are NOT bundled;
# they download on first transcription into ~/.cache/huggingface.

import os
from PyInstaller.utils.hooks import collect_all, collect_dynamic_libs


# Native deps that ship their own .dylibs / .so files — make sure PyInstaller
# pulls all of them in.
extra_datas = []
extra_binaries = []
extra_hiddenimports = []

for pkg in (
    "faster_whisper",
    "ctranslate2",
    "onnxruntime",
    "av",
    "huggingface_hub",
    "tokenizers",
    "sounddevice",
    "pynput",
    "rumps",
    "objc",
    "AppKit",
    "Foundation",
    # Local LLM post-processing.
    "mlx",
    "mlx_lm",
    "sentencepiece",
    "transformers",
):
    d, b, h = collect_all(pkg)
    extra_datas += d
    extra_binaries += b
    extra_hiddenimports += h


a = Analysis(
    ["app.py"],
    pathex=[os.path.abspath(".")],
    binaries=extra_binaries,
    datas=extra_datas + [
        ("main_window.py", "."),
        ("overlay.py", "."),
    ],
    hiddenimports=extra_hiddenimports + [
        "main_window",
        "overlay",
    ],
    hookspath=[],
    runtime_hooks=[],
    excludes=[
        # Trim weight — none of these are needed.
        "tkinter",
        "matplotlib",
        "scipy",
        "pandas",
        "PIL",
        "IPython",
        "pytest",
    ],
    win_no_prefer_redirects=False,
    win_private_assemblies=False,
    cipher=None,
    noarchive=False,
)
pyz = PYZ(a.pure, a.zipped_data, cipher=None)

exe = EXE(
    pyz,
    a.scripts,
    [],
    exclude_binaries=True,
    name="TypeFlow",
    debug=False,
    bootloader_ignore_signals=False,
    strip=False,
    upx=False,
    console=False,
    disable_windowed_traceback=False,
    target_arch=None,
    codesign_identity=None,
    entitlements_file=None,
)
coll = COLLECT(
    exe,
    a.binaries,
    a.zipfiles,
    a.datas,
    strip=False,
    upx=False,
    upx_exclude=[],
    name="TypeFlow",
)

app = BUNDLE(
    coll,
    name="TypeFlow.app",
    icon="assets/icon.icns",
    bundle_identifier="com.weedlabs.typeflow",
    info_plist={
        "CFBundleName": "TypeFlow",
        "CFBundleDisplayName": "TypeFlow",
        "CFBundleShortVersionString": "0.1.0",
        "CFBundleVersion": "0.1.0",
        "CFBundlePackageType": "APPL",
        "NSHighResolutionCapable": True,
        # Mic prompt text. Accessibility + Input Monitoring prompts have no
        # plist key — macOS uses generic dialogs the first time pynput tries
        # to capture global keys.
        "NSMicrophoneUsageDescription":
            "TypeFlow records audio to transcribe it locally.",
        # Don't show in Dock if you want a pure menu-bar app — currently
        # we keep the Dock icon for visibility.
        # "LSUIElement": True,
    },
)
