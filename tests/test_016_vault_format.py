"""0.1.6: the .scaf format check, recovery from an interrupted write, one decrypt
function, and timestamps when a file changes twice within a second. All in the backend."""
import hashlib
import json
import os
import shutil
import struct
import tracemalloc
from pathlib import Path

import pytest

from monolog import __version__, vaultformat
from monolog.daemons import TaSkewer
from monolog.orchestrator.manager import VaultManager
from monolog.orchestrator.surgeon import VaultDynamicManager
from monolog.system import LocalOpcodes
from monolog.vaultformat import VaultFormatError

PASSWORD, PIN = "hunter22", "1234"


def opened(path):
    m = VaultManager(str(path))
    try:
        m.gui_rescued = m.open_vault(PASSWORD, PIN)
    except BaseException:
        m.release_without_saving()
        raise
    return m


@pytest.fixture
def path(tmp_path, ledger_dir):
    """A locked vault with one file, /a.txt."""
    path = tmp_path / "Test.scaf"
    m = VaultManager(str(path))
    m.create_new_vault(PASSWORD, PIN)
    src = tmp_path / "a.txt"
    src.write_bytes(b"hello " * 1000)
    m.ingest_file(str(src), "/a.txt")
    m.lock_vault()
    return path


def set_version(path, major, minor, patch):
    with open(path, "r+b") as f:
        f.seek(4)
        f.write(bytes((major, minor, patch)))


def version_of(path):
    with open(path, "rb") as f:
        return struct.unpack(">4sBBB", f.read(7))


# ---- format check -----------------------------------------------------------------------------------
def test_a_new_vault_carries_the_current_format(path):
    assert version_of(path) == (vaultformat.MAGIC, *vaultformat.VERSION)


@pytest.mark.parametrize("version", [(0, 2, 0), (0, 3, 1), (1, 0, 1), (1, 1, 0)])
def test_a_newer_format_is_refused_and_untouched(path, version, monkeypatch):
    set_version(path, *version)
    before = path.read_bytes()
    monkeypatch.setattr("monolog.orchestrator.manager.MfaKdf", lambda **_k: 1 / 0)   # not even the password is tried
    with pytest.raises(VaultFormatError, match="newer version of MonoLog"):
        opened(path)
    assert path.read_bytes() == before
    assert not os.path.exists(str(path) + ".lock")


def test_a_newer_patch_level_still_opens_and_keeps_its_number(path):
    set_version(path, 0, 1, 7)
    m = opened(path)
    m.skewer = TaSkewer(m)
    m.skewer.push(LocalOpcodes.CHANGE_PASS, old_mp=PASSWORD, old_wp=PIN, new_mp="other-pass", new_wp="9999").result()
    m.skewer.stop()
    m.lock_vault()
    assert version_of(path)[1:] == (0, 1, 7)                 # 0.1.5 wrote 0.1.0 here, whatever it was


OLD_VAULTS = Path(__file__).parent / "data" / "old_vaults"


@pytest.mark.parametrize("name", ["0.1.0", "0.1.5", "pre-release"])
def test_vaults_made_by_older_versions_open_and_can_be_changed(name, tmp_path, ledger_dir):
    """The files were written by those versions' own code. Never regenerate them with
    newer code; add one for every release that changes the format."""
    expected = json.loads((OLD_VAULTS / f"{name}.json").read_text(encoding="utf-8"))
    vault = tmp_path / "Old.scaf"
    shutil.copy(OLD_VAULTS / f"{name}.scaf", vault)

    def rows(m):
        found = []
        for row in m.vaultdb.get_complete_meta():
            sha = hashlib.sha256()
            m.decrypt_file(row["uuid"], row["v_ts"], sha.update)
            found.append([row["uuid"].hex(), row["v_ts"], row["virtual_path"], bool(row["is_active"]), sha.hexdigest()])
        return sorted(found)

    m = VaultManager(str(vault))
    m.open_vault(*expected["pw"])
    assert m.last_opened_with == ""
    assert rows(m) == expected["rows"]                       # every file and every old version, byte for byte
    m.skewer = TaSkewer(m)
    m.skewer.push(LocalOpcodes.VACUUM).result()
    m.skewer.push(LocalOpcodes.CHANGE_PASS, old_mp=expected["pw"][0], old_wp=expected["pw"][1],
                  new_mp=PASSWORD, new_wp=PIN).result()
    m.skewer.stop()
    m.lock_vault()
    m = opened(vault)
    assert [r for r in rows(m) if r[3]] == [r for r in expected["rows"] if r[3]]
    m.lock_vault()


# ---- which version opened it last -------------------------------------------------------------------
def stamp(m):
    m.skewer = TaSkewer(m)
    wrote = m.skewer.push(LocalOpcodes.LOCAL_STAMP).result()
    m.skewer.stop()
    return wrote


def as_version(monkeypatch, version):
    monkeypatch.setattr("monolog.orchestrator.manager.__version__", version)


def test_a_vault_remembers_the_version_that_last_opened_it(path, monkeypatch):
    as_version(monkeypatch, "0.2.10")
    m = opened(path)
    assert m.last_opened_with == __version__                 # who had it before, not this one
    size = path.stat().st_size
    assert stamp(m) is True and stamp(m) is False            # once per version, in place
    assert path.stat().st_size == size
    m.release_without_saving()                               # a crash: nothing is saved at the end
    as_version(monkeypatch, "0.3.0")
    m = opened(path)
    assert m.last_opened_with == "0.2.10"
    assert len(m.vaultdb.get_active_files()) == 1
    m.lock_vault()


@pytest.mark.parametrize("task", ["none", "vacuum", "rotate"])
def test_every_way_of_writing_the_map_keeps_the_note(path, monkeypatch, task):
    as_version(monkeypatch, "0.2.0")
    m = opened(path)
    m.skewer = TaSkewer(m)
    if task == "vacuum":
        m.skewer.push(LocalOpcodes.VACUUM).result()
        assert m._read_version_note() == "0.2.0"
    if task == "rotate":
        m.skewer.push(LocalOpcodes.ROTATE_DEK, master_pass=PASSWORD, weak_pass=PIN).result()
    m.skewer.stop()
    if task != "rotate":                                     # rotating locks the vault itself
        m.lock_vault()
    m = opened(path)
    assert m.last_opened_with == "0.2.0"
    m.lock_vault()


@pytest.mark.parametrize("behind_the_map", [b"", b"x" * 20, b"x" * vaultformat.NOTE_SIZE, b"x" * 5000])
def test_a_vault_without_a_note_opens_and_gets_one(path, behind_the_map):
    """What 0.1.5 leaves (nothing), a torn note, and file data from an interrupted write."""
    m = opened(path)
    end = sum(m._map_location())
    assert path.stat().st_size == end + vaultformat.NOTE_SIZE    # outside the length older versions read
    m.release_without_saving()
    path.write_bytes(path.read_bytes()[:end] + behind_the_map)
    m = opened(path)
    assert m.last_opened_with == ""
    assert stamp(m) is True
    m.release_without_saving()
    m = opened(path)
    assert m.last_opened_with == __version__
    out = bytearray()
    m.decrypt_file(*m.vaultdb.get_active_files()[0], out.extend)
    assert bytes(out) == b"hello " * 1000
    m.lock_vault()


def test_a_failed_stamp_never_stops_the_vault(path, monkeypatch):
    m = opened(path)
    as_version(monkeypatch, "0.2.0")
    monkeypatch.setattr(m.vaultio, "write_note", lambda *_a: 1 / 0)
    m.skewer = TaSkewer(m)
    assert m.skewer.push(LocalOpcodes.LOCAL_STAMP).exception() is not None
    uuid, v_ts = m.vaultdb.get_active_files()[0]
    m.skewer.push(LocalOpcodes.LOCAL_RENAME, uuid=uuid, v_ts=v_ts, new_virtual_path="/b.txt").result()
    m.skewer.stop()
    m.lock_vault()


def test_the_stamp_starts_no_sync():
    from monolog.daemons.sync_daemon import _is_local_change
    assert not _is_local_change(LocalOpcodes.LOCAL_STAMP)
    assert _is_local_change(LocalOpcodes.LOCAL_INGEST)


def test_a_file_that_is_no_vault_says_so(tmp_path, ledger_dir):
    for name, data in (("text.scaf", b"not a vault " * 40), ("short.scaf", b"SCAF"), ("empty.scaf", b"")):
        (tmp_path / name).write_bytes(data)
        with pytest.raises(VaultFormatError, match="not a MonoLog vault"):
            opened(tmp_path / name)
        assert (tmp_path / name).read_bytes() == data


def test_cloning_a_newer_vault_is_refused_before_it_is_unlocked(path, tmp_path):
    secret = os.urandom(32)
    m = opened(path)
    transit = VaultDynamicManager(m).prepare_vault_transfer(bytearray(secret))
    m.lock_vault()
    set_version(transit, 0, 3, 0)
    target = VaultManager(str(tmp_path / "Clone.scaf"))
    try:
        with pytest.raises(VaultFormatError):
            VaultDynamicManager(target).process_received_vault(transit, target.filepath, secret, PASSWORD, PIN)
        assert not os.path.exists(target.filepath)
    finally:
        target.release_without_saving()
        os.remove(transit)


# ---- crash recovery ---------------------------------------------------------------------------------
@pytest.mark.parametrize("suffix, offset", [(".ahs", 0), (".als", 23), (".ams", 83)])
def test_a_damaged_zone_is_repaired_from_its_backup(path, suffix, offset):
    size = vaultformat.BACKUP_SIZES[suffix]
    data = path.read_bytes()
    backup = str(path) + suffix
    with open(backup, "wb") as f:
        f.write(data[offset:offset + size])
    path.write_bytes(data[:offset] + os.urandom(size) + data[offset + size:])
    m = opened(path)
    try:
        assert m.gui_rescued == [suffix]
        assert len(m.vaultdb.get_active_files()) == 1
        assert not os.path.exists(backup) and os.path.exists(backup + ".restored")
    finally:
        m.lock_vault()


def test_a_wrong_password_never_applies_a_backup(path):
    before = path.read_bytes()
    backup = str(path) + ".als"
    with open(backup, "wb") as f:
        f.write(before[23:83])
    m = VaultManager(str(path))
    try:
        with pytest.raises(Exception):
            m.open_vault("wrong-password", PIN)
    finally:
        m.release_without_saving()
    assert path.read_bytes() == before and os.path.exists(backup)


# ---- two changes within one second ------------------------------------------------------------------
def test_every_change_gets_a_newer_timestamp_even_within_a_second(path, tmp_path, monkeypatch):
    m = opened(path)
    m.skewer = TaSkewer(m)
    (uuid, v_ts), = m.vaultdb.get_active_files()
    monkeypatch.setattr("monolog.orchestrator.manager.time.time", lambda: float(v_ts))     # the clock stands still
    seen = [tuple(m.ledger.ledger[uuid])]
    live = lambda: dict(m.vaultdb.get_active_files()).get(uuid)                            # noqa: E731
    try:
        push = m.skewer.push
        push(LocalOpcodes.LOCAL_RENAME, uuid=uuid, v_ts=live(), new_virtual_path="/b.txt").result()
        seen.append(tuple(m.ledger.ledger[uuid]))
        push(LocalOpcodes.LOCAL_INGEST, source_path=str(tmp_path / "a.txt"), virtual_path=None,
             existing_uuid=uuid, existing_v_ts=live()).result()
        seen.append(tuple(m.ledger.ledger[uuid]))
        gone = live()
        push(LocalOpcodes.LOCAL_DELETE, uuid=uuid, v_ts=gone).result()
        seen.append(tuple(m.ledger.ledger[uuid]))
        push(LocalOpcodes.LOCAL_RESTORE, uuid=uuid, archived_v_ts=gone + 1).result()
        seen.append(tuple(m.ledger.ledger[uuid]))
    finally:
        m.skewer.stop()
    stamps = [row[1] for row in seen]
    assert stamps == sorted(set(stamps)), seen              # each newer than the last: peers see all of them
    assert live() == stamps[-1]
    out = bytearray()
    m.decrypt_file(uuid, live(), out.extend)
    assert bytes(out) == b"hello " * 1000
    m.lock_vault()


def test_a_change_from_a_peer_keeps_the_peers_timestamp(path):
    m = opened(path)
    (uuid, v_ts), = m.vaultdb.get_active_files()
    m.rename_file(uuid, v_ts, "/peer.txt", override_v_ts=v_ts + 500)
    assert m.vaultdb.get_active_files() == [(uuid, v_ts + 500)]
    m.lock_vault()


# ---- one decrypt function ---------------------------------------------------------------------------
def test_decrypting_holds_one_chunk_at_a_time(path, tmp_path):
    big = tmp_path / "big.bin"
    data = os.urandom(24 * 1024 * 1024)
    big.write_bytes(data)
    m = opened(path)
    m.ingest_file(str(big), "/big.bin")
    uuid, v_ts = next((u, t) for u, t in m.vaultdb.get_active_files()
                      if m.vaultdb.get_meta(u, t)["virtual_path"] == "/big.bin")
    sha = hashlib.sha256()
    tracemalloc.start()
    m.decrypt_file(uuid, v_ts, sha.update)
    peak = tracemalloc.get_traced_memory()[1]
    tracemalloc.stop()
    m.lock_vault()
    assert sha.digest() == hashlib.sha256(data).digest()
    assert peak < 8 * 1024 * 1024


def test_a_checked_out_file_is_saved_and_shredded(path):
    m = opened(path)
    m.skewer = TaSkewer(m)
    (uuid, v_ts), = m.vaultdb.get_active_files()
    edit = m.checkout_file(uuid, v_ts)
    assert open(edit["ghost_filepath"], "rb").read() == b"hello " * 1000
    with open(edit["ghost_filepath"], "ab") as f:
        f.write(b"more")
    assert m.skewer.push(LocalOpcodes.LOCAL_EDIT, **edit).result() == m.vaultdb.get_meta(
        uuid, dict(m.vaultdb.get_active_files())[uuid])["virtual_path"]
    assert not os.path.exists(edit["ghost_filepath"])
    out = bytearray()
    m.decrypt_file(uuid, dict(m.vaultdb.get_active_files())[uuid], out.extend)
    assert bytes(out).endswith(b"hello more")
    edit = m.checkout_file(uuid, dict(m.vaultdb.get_active_files())[uuid])
    assert m.skewer.push(LocalOpcodes.LOCAL_EDIT, **edit).result() is None        # nothing changed
    m.skewer.stop()
    m.lock_vault()


def test_a_failed_checkout_leaves_no_decrypted_copy(path, monkeypatch):
    m = opened(path)
    (uuid, v_ts), = m.vaultdb.get_active_files()
    folders = []
    real = m.decrypt_file

    def half(uuid, v_ts, write):
        real(uuid, v_ts, write)
        raise OSError("disk full")
    monkeypatch.setattr(m, "decrypt_file", half)
    from monolog.system import GhostFileIO
    init = GhostFileIO.__init__
    monkeypatch.setattr(GhostFileIO, "__init__", lambda self: (init(self), folders.append(self.tempdir))[0])
    with pytest.raises(OSError, match="disk full"):
        m.checkout_file(uuid, v_ts)
    assert folders and not folders[0].exists()
    m.lock_vault()
