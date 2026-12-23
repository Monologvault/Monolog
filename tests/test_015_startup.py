"""Opening the app must not flash stray windows or start other processes."""
import os
import subprocess
import sys

SRC = os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))), "src")

# A fresh interpreter: imports and platform's cached answers happen once per process.
SCRIPT = r"""
import os, sys
spawned, shown = [], []
sys.addaudithook(lambda ev, a: spawned.append((ev, str(a[:2])))
                 if ev in ("subprocess.Popen", "os.system", "os.startfile") else None)
from PySide6.QtCore import QEvent, QObject
from PySide6.QtWidgets import QWidget
from monolog.gui.main import create_app
app = create_app()

class Watch(QObject):
    def eventFilter(self, o, e):
        if e.type() == QEvent.Show and isinstance(o, QWidget) and o.isWindow():
            shown.append(type(o).__name__)
        return False

watch = Watch(); app.installEventFilter(watch)
from monolog.gui import controller
from monolog.gui.window import MainWindow
from monolog.gui.dialogs import SheetDialog
from monolog.network.network_worker import NetworkWorker
window = MainWindow()
dialog = SheetDialog(window, "Title", "A subtitle")
name, kind = NetworkWorker.get_device_identity()
assert name and kind
assert shown == [], f"windows shown while building: {shown}"
if sys.platform == "win32":
    assert spawned == [], f"processes started: {spawned}"
window.show()
assert shown == ["MainWindow"], shown
print("CLEAN", flush=True)
os._exit(0)
"""


def test_startup_shows_one_window_and_starts_no_process(tmp_path):
    env = dict(os.environ, PYTHONPATH=os.pathsep.join([SRC, os.environ.get("PYTHONPATH", "")]),
               QT_QPA_PLATFORM="offscreen", HOME=str(tmp_path), USERPROFILE=str(tmp_path),
               LOCALAPPDATA=str(tmp_path), APPDATA=str(tmp_path))
    out = subprocess.run([sys.executable, "-c", SCRIPT], env=env, capture_output=True, text=True,
                         encoding="utf-8", errors="replace", timeout=90)
    assert "CLEAN" in out.stdout, out.stdout + out.stderr


def test_packaged_app_asks_for_the_windows_version_without_a_process():
    """The runtime hook runs first in a packaged app, before anything calls platform."""
    hook = os.path.join(os.path.dirname(SRC), "packaging", "rthook_oqs.py")
    code = ("import runpy, subprocess, sys; spawned = []\n"
            "sys.addaudithook(lambda ev, a: spawned.append(ev) if ev == 'subprocess.Popen' else None)\n"
            "runpy.run_path(sys.argv[1])\n"
            "import platform; assert platform.system() and platform.version(); assert spawned == [], spawned\n")
    subprocess.run([sys.executable, "-c", code, hook], check=True, timeout=60)
