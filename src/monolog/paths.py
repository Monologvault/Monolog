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


def vaults_dir() -> str:
    return os.path.join(data_root(), "Vaults")
