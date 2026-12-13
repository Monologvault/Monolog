# -*- mode: python ; coding: utf-8 -*-
# PyInstaller spec for the MonoLog desktop app. Run it through build.py, which
# prepares the icons and the Windows version resource and passes their paths
# in MONOLOG_* environment variables. One spec for all three systems;
# PyInstaller cannot cross-compile, so run build.py on each system.
import os
import sys

from PyInstaller.utils.hooks import collect_submodules

ROOT = os.environ["MONOLOG_ROOT"]
SRC = os.path.join(ROOT, "src")
GUI = os.path.join(SRC, "monolog", "gui")
HERE = os.path.join(ROOT, "packaging")
if SRC not in sys.path:
    sys.path.insert(0, SRC)           # so collect_submodules("monolog") can find it
LIBOQS = os.environ["MONOLOG_LIBOQS"]
ICON = os.environ.get("MONOLOG_ICON") or None
VERSION_FILE = os.environ.get("MONOLOG_VERSION_FILE") or None

from monolog import APP_NAME, APP_TITLE, __version__  # noqa: E402

APP_VERSION = os.environ.get("MONOLOG_VERSION", __version__)

# liboqs goes where rthook_oqs.py tells liboqs-python to look.
oqs_dir = "_oqs/bin" if sys.platform == "win32" else "_oqs/lib"

hidden = (
    collect_submodules("monolog")              # the backend is partly imported lazily
    + collect_submodules("keyring.backends")   # keyring picks a backend at runtime
)

# Everything in assets/ except editor sources (e.g. the logo's .xcf).
assets = []
for folder, _dirs, files in os.walk(os.path.join(GUI, "assets")):
    rel = os.path.relpath(folder, SRC).replace(os.sep, "/")      # monolog/gui/assets/...
    assets += [(os.path.join(folder, f), rel) for f in files
               if not f.lower().endswith((".xcf", ".psd", ".fig"))]

a = Analysis(
    [os.path.join(HERE, "launcher.py")],
    pathex=[SRC],
    binaries=[(LIBOQS, oqs_dir)],
    datas=assets,
    hiddenimports=hidden,
    runtime_hooks=[os.path.join(HERE, "rthook_oqs.py")],
    excludes=[
        # Android / iOS probes in NetworkWorker.get_device_identity (try/except)
        "jnius", "pyobjus",
        # never used; keeps the bundle small
        "tkinter", "matplotlib", "numpy", "pandas", "IPython", "jupyter", "notebook", "pytest",
        "PySide6.QtWebEngineCore", "PySide6.QtWebEngineWidgets", "PySide6.QtWebEngineQuick",
        "PySide6.QtQml", "PySide6.QtQuick", "PySide6.QtQuickWidgets", "PySide6.Qt3DCore",
        "PySide6.QtMultimedia", "PySide6.QtCharts", "PySide6.QtDataVisualization", "PySide6.QtPdf",
        "PySide6.QtBluetooth", "PySide6.QtSensors", "PySide6.QtPositioning", "PySide6.QtLocation",
        "PySide6.QtNetwork", "PySide6.QtOpenGL", "PySide6.QtOpenGLWidgets", "PySide6.QtVirtualKeyboard",
        # Pillow (13 MB): only qrcode's image output uses it, and nothing calls
        # MobileQRDiscovery.generate_qr. build.py still uses Pillow at build time.
        "PIL",
        # pywin32 extras; portalocker needs only win32file/pywintypes
        "win32com", "pythoncom", "pythonwin", "win32ui",
    ],
    # LGPL components stay as plain, replaceable files in _internal\ instead of
    # being packed into MonoLog.exe, so users can swap in their own builds
    # (see THIRD_PARTY_NOTICES.md). Their compiled parts are separate files anyway.
    module_collection_mode={"zeroconf": "py", "PySide6": "py", "shiboken6": "py"},
    noarchive=False,
)

# The PySide6 hook copies Qt libraries and plugins a Widgets app never loads.
# Dropping them roughly halves the app. Keep in step with what the GUI uses:
# image previews need the jpeg/gif/webp/ico/svg readers, and the self-test
# runs on the offscreen platform.
QT_DROP = (
    "opengl32sw.dll",                         # 20 MB software OpenGL renderer
    "PySide6/translations/",                  # Qt's own UI strings; the app is English-only
    "Qt6Quick", "Qt6Qml", "Qt6Pdf", "Qt6VirtualKeyboard", "Qt6OpenGL", "Qt6Network",
    "plugins/generic/", "plugins/networkinformation/", "plugins/platforminputcontexts/",
    "plugins/tls/", "plugins/platforms/qdirect2d", "plugins/platforms/qminimal",
    "plugins/imageformats/qpdf", "plugins/imageformats/qtiff", "plugins/imageformats/qtga",
    "plugins/imageformats/qwbmp", "plugins/imageformats/qicns",
)


def _keep(entry):
    dest = entry[0].replace("\\", "/")
    return not any(part in dest for part in QT_DROP)


a.binaries = [b for b in a.binaries if _keep(b)]
a.datas = [d for d in a.datas if _keep(d)]

pyz = PYZ(a.pure)

exe = EXE(
    pyz,
    a.scripts,
    [],
    exclude_binaries=True,
    name=APP_NAME,
    console=False,                    # a window app; output goes to ~/MonoLog/monolog.log
    icon=ICON,
    version=VERSION_FILE,             # Windows: Task Manager shows its FileDescription
    upx=False,
    target_arch=None,
    codesign_identity=None,
    entitlements_file=None,
)

coll = COLLECT(exe, a.binaries, a.datas, strip=False, upx=False, name=APP_NAME)

if sys.platform == "darwin":
    app = BUNDLE(
        coll,
        name=f"{APP_NAME}.app",
        icon=ICON,
        bundle_identifier="app.monolog.vault",
        version=APP_VERSION,
        info_plist={
            "CFBundleName": APP_NAME,
            "CFBundleDisplayName": APP_TITLE,
            "CFBundleShortVersionString": APP_VERSION,
            "NSHighResolutionCapable": True,
            # macOS 14+ asks before an app talks to the local network; without
            # these the mDNS discovery and peer sync are silently blocked.
            "NSLocalNetworkUsageDescription":
                "MonoLog finds and syncs with your other devices on this network.",
            "NSBonjourServices": ["_monolog-sync._tcp", "_monolog-pair._tcp"],
        },
    )
