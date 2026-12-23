"""PyInstaller runtime hook: runs before any app code, so before `import oqs`.

liboqs-python looks for the native library in $OQS_INSTALL_PATH/bin (Windows)
or /lib (Linux, macOS), and, when it finds none, tries to download and compile
liboqs. A packaged app must use the copy bundled next to it instead, so point
OQS_INSTALL_PATH at the bundle. On Windows ctypes.util.find_library() searches
PATH before that folder, so the bundled bin/ goes first on PATH too: otherwise
a different oqs.dll elsewhere on PATH would win.
"""
import os
import platform
import sys

if sys.platform == "win32" and hasattr(platform, "_syscmd_ver"):
    # As in monolog/crypto_core/pqc.py, but here too: in a packaged app, code that
    # runs before MonoLog's own already asks platform for the Windows version, and
    # Python would start "cmd /c ver" to answer.
    platform._syscmd_ver = lambda system="", release="", version="", *_a, **_k: (system, release, version)

_bundle = getattr(sys, "_MEIPASS", None)
if _bundle:
    _oqs = os.path.join(_bundle, "_oqs")
    os.environ["OQS_INSTALL_PATH"] = _oqs
    if sys.platform == "win32":
        _bin = os.path.join(_oqs, "bin")
        os.environ["PATH"] = _bin + os.pathsep + os.environ.get("PATH", "")
        try:
            os.add_dll_directory(_bin)
        except (AttributeError, OSError):
            pass
