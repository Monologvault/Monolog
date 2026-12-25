"""Cut, Copy and Paste for files inside a vault.

Every change goes through the TaSkewer queue as a normal opcode (LOCAL_RENAME
for Cut and Paste, LOCAL_COPY for Copy and Paste), exactly like the ribbon
buttons. These functions run on a worker thread (VaultController.vault_task).
"""
from monolog.system import LocalOpcodes

MIME_TYPE = "application/x-monolog-vault-items"


# ---------------------------------------------------------------------------
# Worker-thread helpers (all writes go through the skewer)
# ---------------------------------------------------------------------------
def _active(manager) -> dict:
    with manager.io_lock:
        return dict(manager.vaultdb.get_active_files())


def _path_of(manager, uuid, v_ts):
    with manager.io_lock:
        meta = manager.vaultdb.get_meta(uuid, v_ts)
    return meta["virtual_path"] if meta else None


def run_moves(manager, moves, report=None):
    """moves: [(uuid, target_path)]. Returns ([(uuid, old_path, new_path)] for the
    files moved, [exception] for those that failed)."""
    done, errors = [], []
    for uuid, target in moves:
        v_ts = _active(manager).get(uuid)
        if v_ts is None:
            continue
        old = _path_of(manager, uuid, v_ts)
        if old is None or old == target:
            continue
        task = manager.skewer.push(LocalOpcodes.LOCAL_RENAME, uuid=uuid, v_ts=v_ts, new_virtual_path=target)
        if task.exception():
            errors.append(task.exception())
        else:
            done.append((uuid, old, task.result()))
    return done, errors


def run_copies(manager, copies, report=None):
    """copies: [(source uuid, target_path)]. Returns ([(source uuid, target, new uuid)],
    [exception] for the copies that failed)."""
    done, errors = [], []
    for src, target in copies:
        v_ts = _active(manager).get(src)
        if v_ts is None:
            continue
        task = manager.skewer.push(LocalOpcodes.LOCAL_COPY, uuid=src, active_v_ts=v_ts, new_virtual_path=target)
        if task.exception():
            errors.append(task.exception())
        else:
            done.append((src, target, task.result()))
    return done, errors
