"""Where MonoLog keeps its working files (the "data root").

The backend writes its databases, ledgers and Vaults/ relative to the current
working directory, so both apps make the data root the working directory
before they start:

  * $MONOLOG_HOME, when set;
  * an installed or packaged app (PyInstaller): ~/MonoLog, because the
    program folder is read-only and replaced on every update;
  * a source checkout: the repository root, as before the restructure.
"""
import os
import sys

FROZEN = getattr(sys, "frozen", False)
PACKAGE_DIR = os.path.dirname(os.path.abspath(__file__))          # src/monolog
REPO_ROOT = os.path.dirname(os.path.dirname(PACKAGE_DIR))           # only meaningful in a checkout


def data_root() -> str:
    env = os.environ.get("MONOLOG_HOME")
    if env:
        return env
    if not FROZEN and os.path.isfile(os.path.join(REPO_ROOT, "pyproject.toml")):
        return REPO_ROOT
    return os.path.join(os.path.expanduser("~"), "MonoLog")


def enter_data_root() -> str:
    """Create the data root, publish it in $MONOLOG_HOME and chdir into it."""
    root = data_root()
    os.makedirs(root, exist_ok=True)
    os.environ["MONOLOG_HOME"] = root
    os.chdir(root)
    return root


def log_path() -> str:
    """The packaged app has no console: what it would print goes here (gui/main.py)."""
    return os.path.join(data_root(), "monolog.log")


def vaults_dir() -> str:
    return os.path.join(data_root(), "Vaults")


def settings_dir() -> str:
    """Where per-user app settings (zoom, ...) live, apart from the vaults:

      Windows  %LOCALAPPDATA%\\MonoLog (next to the sync ledgers)
      macOS    ~/Library/Application Support/MonoLog
      Linux    $XDG_CONFIG_HOME/MonoLog, or ~/.config/MonoLog

    MONOLOG_SETTINGS_DIR overrides it (tests, portable setups).
    """
    override = os.environ.get("MONOLOG_SETTINGS_DIR")
    if override:
        return override
    home = os.path.expanduser("~")
    if sys.platform == "win32":
        base = os.environ.get("LOCALAPPDATA") or os.path.join(home, "AppData", "Local")
    elif sys.platform == "darwin":
        base = os.path.join(home, "Library", "Application Support")
    else:
        base = os.environ.get("XDG_CONFIG_HOME") or os.path.join(home, ".config")
    return os.path.join(base, "MonoLog")


def settings_path() -> str:
    return os.path.join(settings_dir(), "settings.json")
