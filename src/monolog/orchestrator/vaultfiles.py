"""The files that belong to a vault, handled while it is LOCKED: delete, rename.

Nothing here opens a vault or changes what is inside one, so there is no
TaSkewer to go through: it only exists while a vault is open.
"""
import os
import sys

from monolog.daemons.syncledger import ledger_path_for, legacy_ledger_path
from monolog.vaultformat import BACKUP_SIZES, USED_SUFFIX

SIDE_SUFFIXES = tuple(BACKUP_SIZES) + tuple(s + USED_SUFFIX for s in BACKUP_SIZES)


def same_path(a: str, b: str) -> bool:
    return os.path.normcase(os.path.abspath(a)) == os.path.normcase(os.path.abspath(b))


def vault_side_files(path: str) -> list:
    """Every file that belongs to a vault: the .scaf, its sync ledger (in the
    app data folder, plus one from an older release next to the vault), the
    lock file and the crash-recovery backups."""
    return ([path, ledger_path_for(path), legacy_ledger_path(path), path + ".lock"]
            + [path + suffix for suffix in SIDE_SUFFIXES])


def delete_vault_files(path: str) -> list:
    """Deletes (does not zeroize) a vault and its side files. The .scaf goes
    first: if another program has it open, nothing else is touched. Returns
    what was deleted."""
    os.remove(path)
    removed = [path]
    for extra in vault_side_files(path)[1:]:
        if os.path.exists(extra):
            try:
                os.remove(extra)
                removed.append(extra)
            except OSError as exc:
                print(f"[-] Could not delete {extra}: {exc}", file=sys.stderr)
    return removed


def valid_vault_name(name: str) -> str:
    """'' if name is a usable file name for a vault, else why not."""
    stem = name[:-5] if name.lower().endswith(".scaf") else name
    if not stem.strip():
        return "Enter a name."
    if stem != stem.strip() or stem.endswith("."):
        return "A name cannot start or end with a space, or end with a dot."
    if any(c in stem for c in '<>:"/\\|?*') or any(ord(c) < 32 for c in stem):
        return 'A name cannot contain < > : " / \\ | ? * or control characters.'
    if stem.upper().split(".")[0] in {"CON", "PRN", "AUX", "NUL"} | {f"COM{i}" for i in range(1, 10)} | \
            {f"LPT{i}" for i in range(1, 10)}:
        return "That name is reserved by Windows."
    if len(stem) > 120:
        return "That name is too long."
    return ""


def rename_vault_files(old_path: str, new_name: str) -> str:
    """Renames a locked vault: the .scaf, its crash-recovery backups (if any)
    and this device's sync ledger, which is keyed by the vault's path. Returns
    the new path. Nothing inside the vault changes."""
    new_name = new_name if new_name.lower().endswith(".scaf") else new_name + ".scaf"
    new_path = os.path.join(os.path.dirname(os.path.abspath(old_path)), new_name)
    if same_path(old_path, new_path):
        return old_path
    if os.path.exists(new_path) and not same_path(os.path.realpath(old_path), os.path.realpath(new_path)):
        raise FileExistsError(f"{new_name} already exists in that folder.")
    if os.path.exists(old_path + ".lock"):
        raise PermissionError("The vault is still open (its lock file is there). Close every MonoLog "
                              "window that has it open, then try again.")
    os.rename(old_path, new_path)
    for suffix in SIDE_SUFFIXES:
        if os.path.exists(old_path + suffix):
            os.replace(old_path + suffix, new_path + suffix)
    for old_ledger, new_ledger in ((ledger_path_for(old_path), ledger_path_for(new_path)),
                                   (legacy_ledger_path(old_path), legacy_ledger_path(new_path))):
        if os.path.exists(old_ledger) and not os.path.exists(new_ledger):
            os.replace(old_ledger, new_ledger)
    return new_path
