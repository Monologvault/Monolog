"""MonoLog desktop app: entry point.

    python -m monolog                 (after `pip install -e .`)

Runs the real backend (the same classes and opcodes monolog/cli.py uses)
behind a PySide6 window.
"""
import os
import sys

if __package__ in (None, ""):
    # Started as a script (python src/monolog/gui/main.py): make `monolog` importable.
    sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__)))))

from monolog import paths  # noqa: E402

FROZEN = paths.FROZEN                       # running from a PyInstaller build
# Vaults/, the databases and the ledgers are relative to the working directory:
# ~/MonoLog for an installed app, the repository root in a source checkout.
DATA_ROOT = paths.enter_data_root()

from PySide6.QtCore import Qt, QTimer  # noqa: E402
from PySide6.QtGui import QFont, QFontDatabase, QGuiApplication, QIcon, QPixmap  # noqa: E402
from PySide6.QtWidgets import QApplication  # noqa: E402

from monolog.gui import styles  # noqa: E402

ASSETS = os.path.join(os.path.dirname(os.path.abspath(__file__)), "assets")
FONTS_DIR = os.path.join(ASSETS, "fonts")
LOGO = os.path.join(ASSETS, "MonoLog Official Logo.png")
APP_NAME = "MonoLog"
APP_ID = "MonoLog.Vault.GUI"     # Windows taskbar identity (not python.exe's)


def set_platform_identity():
    """Make the OS show this window as MonoLog, not as Python. Must run before
    the first window exists."""
    if sys.platform == "win32":
        try:
            import ctypes
            ctypes.windll.shell32.SetCurrentProcessExplicitAppUserModelID(APP_ID)
        except Exception:
            pass


def app_icon() -> QIcon:
    icon = QIcon()
    source = QPixmap(LOGO)
    if source.isNull():
        print("[monolog] logo not found; using the default icon", file=sys.stderr)
        return icon
    for size in (16, 20, 24, 32, 40, 48, 64, 128, 256):   # pre-scaled: crisp at every DPI
        icon.addPixmap(source.scaled(size, size, Qt.KeepAspectRatio, Qt.SmoothTransformation))
    return icon


def load_fonts() -> list:
    """Registers the bundled IBM Plex Sans files (Qt files both under 'IBM Plex
    Sans', so the QSS's font-weight: 600 gets the real SemiBold face)."""
    families = []
    for name in ("IBMPlexSans-Regular.ttf", "IBMPlexSans-SemiBold.ttf"):
        font_id = QFontDatabase.addApplicationFont(os.path.join(FONTS_DIR, name))
        if font_id < 0:
            print(f"[monolog] could not load {name}; falling back to system fonts", file=sys.stderr)
            continue
        families += QFontDatabase.applicationFontFamilies(font_id)
    return families


def attach_log_file():
    """A windowed build has no console (stdout/stderr are None), yet the GUI
    points to "the console" for details. Send both to ~/MonoLog/monolog.log,
    overwritten on each launch so old sessions are not kept."""
    if not FROZEN or (sys.stdout is not None and sys.stderr is not None):
        return
    try:
        log = open(os.path.join(DATA_ROOT, "monolog.log"), "w", encoding="utf-8", errors="replace",
                   buffering=1)
    except OSError:
        return
    if sys.stdout is None:
        sys.stdout = log
    if sys.stderr is None:
        sys.stderr = log


def make_console_safe():
    """The backend prints emoji in protocol code paths (e.g. the clone's
    'VAULT DOWNLOAD COMPLETE'). On a non-UTF-8 stdout (redirected, piped,
    legacy console) that print raises UnicodeEncodeError and aborts the clone."""
    for stream in (sys.stdout, sys.stderr):
        try:
            stream.reconfigure(encoding="utf-8", errors="replace")
        except Exception:      # None under pythonw, or not reconfigurable
            pass


def create_app():
    attach_log_file()
    make_console_safe()
    set_platform_identity()
    app = QApplication.instance() or QApplication(sys.argv)
    app.setApplicationName(APP_NAME)
    app.setOrganizationName(APP_NAME)
    QGuiApplication.setDesktopFileName("monolog")     # Linux/Wayland task grouping
    app.setWindowIcon(app_icon())
    app.setStyle("Fusion")                    # flat, square base that QSS fully controls
    load_fonts()
    font = QFont(styles.FONT_FAMILY)
    font.setPixelSize(13)
    font.setHintingPreference(QFont.PreferNoHinting)
    app.setFont(font)
    # Sets the stylesheet, and scales it and every widget's sizes with the zoom.
    from monolog.gui import zoom
    zoom.install(app, styles.STYLESHEET, font_px=13)
    return app


def main() -> int:
    app = create_app()

    # Imported after QApplication exists; importing the controller imports the
    # backend (and the CLI module, which enters the same data root).
    from monolog.gui.controller import VaultController
    from monolog.gui.window import MainWindow

    window = MainWindow()
    controller = VaultController(window)
    app.aboutToQuit.connect(controller.emergency_shutdown)
    window.setAttribute(Qt.WA_DeleteOnClose, False)
    window.show()
    QTimer.singleShot(0, controller.updater.start)
    code = app.exec()
    controller.updater.run_pending_installer()      # the vault is locked and its file closed by now
    return code


if __name__ == "__main__":
    sys.exit(main())
