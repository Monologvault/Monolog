"""Sync-ledger location, rebuild and Ghost Mode change detection, end to end on a real vault.

Every change to the vault goes through the TaSkewer queue, exactly as in the app.
"""
import hashlib
import os
import shutil
import time

import pytest

from monolog.daemons import syncledger as sl
from monolog.daemons.skewer import TaSkewer
from monolog.orchestrator.manager import VaultManager
from monolog.system import GhostFileIO, LocalOpcodes

PASSWORD, PIN = "hunter22", "1234"


def open_vault(path):
    m = VaultManager(str(path))
    m.unlock_hash(PASSWORD, PIN)
    m.boot_vault()
    m.skewer = TaSkewer(m)
    return m


def close_vault(m):
    m.skewer.task_queue.join()
    m.skewer.stop()
    m.lock_vault()


def run(m, opcode, **kwargs):
    m.skewer.push(opcode, **kwargs)
    m.skewer.task_queue.join()


def active(m):
    with m.io_lock:
        return dict(m.vaultdb.get_active_files())


@pytest.fixture
def vault(tmp_path, ledger_dir):
    """A vault with four files: one edited, one renamed, one deleted, one untouched."""
    path = tmp_path / "Vaults" / "Test.scaf"
    path.parent.mkdir()
    m = VaultManager(str(path))
    m.create_new_vault(PASSWORD, PIN)
    m.lock_vault()

    m = open_vault(path)
    sources = []
    for i in range(4):
        src = tmp_path / f"f{i}.txt"
        src.write_text(f"file {i} " * 100)
        sources.append(src)
        run(m, LocalOpcodes.LOCAL_INGEST, source_path=str(src), virtual_path=f"/{src.name}")
    uuids = list(active(m))
    time.sleep(1.1)
    run(m, LocalOpcodes.LOCAL_INGEST, source_path=str(sources[0]), virtual_path=None,
        existing_uuid=uuids[0], existing_v_ts=active(m)[uuids[0]])
    time.sleep(1.1)
    run(m, LocalOpcodes.LOCAL_RENAME, uuid=uuids[1], v_ts=active(m)[uuids[1]], new_virtual_path="/renamed.txt")
    time.sleep(1.1)
    run(m, LocalOpcodes.LOCAL_DELETE, uuid=uuids[2], v_ts=active(m)[uuids[2]])
    live = {u: list(s) for u, s in m.ledger.ledger.items()}
    with m.io_lock:
        rebuilt = m.vaultdb.generate_sync_ledger()
    ledger_path = m.ledgerpath
    close_vault(m)
    return {"path": path, "uuids": uuids, "live": live, "rebuilt": rebuilt, "ledger": ledger_path}


def test_ledger_lives_in_ledger_folder(vault, ledger_dir):
    assert os.path.dirname(vault["ledger"]) == str(ledger_dir)
    assert os.path.isfile(vault["ledger"])
    assert not os.path.exists(sl.legacy_ledger_path(str(vault["path"])))


def test_rebuild_matches_live_ledger(vault):
    u, live, rebuilt = vault["uuids"], vault["live"], vault["rebuilt"]
    assert rebuilt[u[0]] == live[u[0]] and rebuilt[u[3]] == live[u[3]]     # edited, untouched
    assert rebuilt[u[1]][0] == rebuilt[u[1]][1] == live[u[1]][1]           # renamed
    assert rebuilt[u[2]][1:] == live[u[2]][1:] and rebuilt[u[2]][2] is True  # deleted: tombstone


def test_missing_ledger_is_rebuilt(vault):
    os.remove(vault["ledger"])
    m = open_vault(vault["path"])
    try:
        assert m.ledger.ledger == vault["rebuilt"]
    finally:
        close_vault(m)


def test_copied_vault_gets_its_own_ledger(vault, tmp_path):
    usb = tmp_path / "USB" / "Test.scaf"
    usb.parent.mkdir()
    shutil.copy(vault["path"], usb)
    m = open_vault(usb)
    try:
        assert m.ledgerpath != vault["ledger"]
        assert m.ledger.ledger == vault["rebuilt"]
    finally:
        close_vault(m)


def test_unreadable_ledger_is_rebuilt(vault):
    with open(vault["ledger"], "wb") as f:
        f.write(os.urandom(64))
    m = open_vault(vault["path"])
    try:
        assert m.ledger.ledger == vault["rebuilt"]
    finally:
        close_vault(m)


def test_new_vault_at_same_path_starts_empty(vault):
    os.remove(vault["path"])
    m = VaultManager(str(vault["path"]))
    m.create_new_vault("other-pass", "9999")
    try:
        assert m.ledger.ledger == {}
    finally:
        m.lock_vault()


def _ghost_session(m, uuid, v_ts, tmp_path):
    """A Ghost Mode copy of one file, as gui/controller.open_ghost makes it (without launching an app)."""
    ghost_io = GhostFileIO()
    path = ghost_io.create_ghost_path("note.txt")
    with m.io_lock:
        content = (tmp_path / "f3.txt").read_bytes()
    with open(path, "wb") as f:
        f.write(content)
    return ghost_io, path, hashlib.sha256(content).digest(), os.path.getmtime(path), len(content)


@pytest.mark.parametrize("edit", [False, True])
def test_ghost_edit_detects_same_size_change(vault, tmp_path, edit):
    m = open_vault(vault["path"])
    try:
        uuid = vault["uuids"][3]
        v_ts = active(m)[uuid]
        ghost_io, path, digest, mtime, size = _ghost_session(m, uuid, v_ts, tmp_path)
        if edit:
            data = bytearray(open(path, "rb").read())
            data[0] ^= 0x01                                  # same size
            with open(path, "wb") as f:
                f.write(data)
            os.utime(path, (mtime, mtime))                   # and the same modification time
        time.sleep(1.1)
        run(m, LocalOpcodes.LOCAL_EDIT, ghost_filepath=path, original_hash=digest, original_mtime=mtime,
            original_size=size, uuid=uuid, active_v_ts=v_ts, ghost_io=ghost_io)
        assert (active(m)[uuid] != v_ts) is edit
        assert not os.path.exists(path)                      # shredded either way
        ghost_io.wipe_session()
    finally:
        close_vault(m)


def test_wrong_password_is_refused_and_leaves_no_keys(vault):
    m = VaultManager(str(vault["path"]))
    with pytest.raises(Exception):
        m.unlock_hash("wrong-password", PIN)
    assert not getattr(m, "dek", None)
    assert not getattr(m, "kek_hash", None)


def test_rekey_keeps_files_and_cleans_up(vault):
    m = open_vault(vault["path"])
    before = active(m)
    run(m, LocalOpcodes.ROTATE_DEK, master_pass=PASSWORD, weak_pass=PIN)   # re-encrypts, then locks
    m.skewer.stop()
    folder = vault["path"].parent
    assert [p.name for p in folder.iterdir() if ".rotate-" in p.name] == []
    m = open_vault(vault["path"])
    try:
        assert set(active(m)) == set(before)
    finally:
        close_vault(m)
