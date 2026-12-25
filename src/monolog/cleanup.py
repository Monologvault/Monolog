"""Removes what MonoLog Vault keeps on this device, for the Windows uninstaller.

Before it deletes the program files, the uninstaller asks whether this data
should go too. No (the default) runs `MonoLog.exe --purge-temp-data`: only
temporary leftovers go, see purge_temp_data(). Yes runs `--purge-local-data`,
which removes everything except vaults and their ledgers. What stays then:
  * every vault (.scaf), wherever it is;
  * every sync ledger (%LOCALAPPDATA%\\MonoLog\\Ledgers, or an older one
    next to its vault);
  * crash-recovery backups (.ahs, .als, .ams) next to a vault. They only
    exist after an interrupted write and may be the only way to repair that
    vault, so they are never deleted automatically.

What goes:
  * the device identity key in the OS credential store (this device must
    pair again after a reinstall);
  * the trusted-devices database and the test-node folders in the temp folder;
  * Ghost Mode temp folders a crash left behind (overwritten, then deleted);
  * the log, the Home page's vault list, stale lock files and used
    (.restored) backups;
  * the app settings file (settings.json in the app data folder: zoom, theme, view, ribbon layout,
    automatic defragment and the update check), and an installer the update check downloaded.
"""
import json
import os
import shutil
import tempfile

from monolog.secure_erase import shred_file
from monolog.vaultformat import BACKUP_SIZES, USED_SUFFIX

LIBRARY_FILE = ".monolog_home.json"
BACKUP_SUFFIXES = tuple(BACKUP_SIZES)


def _remove(path: str, removed: list):
    try:
        if os.path.isdir(path):
            shutil.rmtree(path)
        elif os.path.exists(path):
            os.remove(path)
        else:
            return
        removed.append(path)
    except OSError:
        pass


def _shred_tree(folder: str, removed: list):
    """Ghost Mode folders hold decrypted files: overwrite each with zeros first."""
    for root, _dirs, files in os.walk(folder):
        for name in files:
            path = os.path.join(root, name)
            try:
                shred_file(path)
            except OSError:
                pass
    _remove(folder, removed)


def _known_vaults(vaults_dir: str) -> list:
    try:
        with open(os.path.join(vaults_dir, LIBRARY_FILE), encoding="utf-8") as f:
            data = json.load(f)
        return [p for p in data.get("known", []) if isinstance(p, str)]
    except (OSError, ValueError, AttributeError):
        return []


def _vault_leftovers(vault_path: str, removed: list):
    """A vault's lock file and used backups; never the vault, ledger or live backups."""
    _remove(vault_path + ".lock", removed)
    for suffix in BACKUP_SUFFIXES:
        _remove(vault_path + suffix + USED_SUFFIX, removed)


def _temp_folders(prefix: str) -> list:
    tmp = tempfile.gettempdir()
    try:
        names = os.listdir(tmp)
    except OSError:
        return []
    return [p for p in (os.path.join(tmp, n) for n in names if n.startswith(prefix)) if os.path.isdir(p)]


def purge_temp_data() -> list:
    """Only what is never wanted again: decrypted copies a crash left in the temp folder
    (overwritten, then deleted) and a downloaded installer. The device identity, trusted
    devices, settings and log stay. Returns what was removed."""
    from monolog.updates import downloads_dir
    removed = []
    for folder in _temp_folders("monolog_ghost_"):
        _shred_tree(folder, removed)
    _remove(downloads_dir(), removed)
    return removed


def purge_local_data(data_root: str = None) -> list:
    """Deletes MonoLog's own files from this device. Returns what was removed."""
    removed = purge_temp_data()
    data_root = data_root or os.path.join(os.path.expanduser("~"), "MonoLog")
    vaults_dir = os.path.join(data_root, "Vaults")

    # 1. Device identity in the credential store.
    try:
        from monolog.system.keyring_pass import PrivateKeyManager
        if PrivateKeyManager().purge_identity():
            removed.append("device identity (credential store)")
    except Exception:  # noqa: BLE001 - keyring backends raise many types
        pass

    # 2. Temp folder: trusted devices and test nodes.
    for name in ("known_devices.db", "known_devices.db-journal"):
        _remove(os.path.join(tempfile.gettempdir(), name), removed)
    for folder in _temp_folders("sv_node_"):
        _remove(folder, removed)

    # 3. Vaults the Home page knew about, anywhere on disk: lock files and
    #    used backups only.
    for vault in _known_vaults(vaults_dir):
        _vault_leftovers(vault, removed)

    # 4. App settings (zoom, ...) in the app data folder.
    from monolog.paths import settings_path
    _remove(settings_path(), removed)

    # 5. The data folder: everything that is not a vault, a ledger or a
    #    live crash-recovery backup.
    if os.path.isdir(data_root):
        for root, dirs, files in os.walk(data_root, topdown=False):
            for name in files:
                path = os.path.join(root, name)
                keep = (name.endswith(".scaf") or name.endswith(".enc")
                        or name.endswith(BACKUP_SUFFIXES))
                if not keep:
                    _remove(path, removed)
            try:
                if root != data_root and not os.listdir(root):
                    os.rmdir(root)
            except OSError:
                pass
        try:
            if not os.listdir(data_root):
                os.rmdir(data_root)
        except OSError:
            pass
    return removed
