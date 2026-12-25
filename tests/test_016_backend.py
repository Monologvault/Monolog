"""0.1.6: gaps the GUI used to work around, closed in the backend modules that own them."""
import os

import pytest

from monolog.daemons.skewer import TaSkewer
from monolog.network.trusted_devices import TrustedDevicesDatabase
from monolog.orchestrator.manager import VaultManager
from monolog.system import LocalOpcodes

PASSWORD, PIN = "hunter22", "1234"


def run(m, opcode, **kwargs):
    m.skewer.push(opcode, **kwargs)
    m.skewer.task_queue.join()


def reopen(path, password=PASSWORD, pin=PIN):
    m = VaultManager(str(path))
    m.unlock_hash(password, pin)
    m.boot_vault()
    m.skewer = TaSkewer(m)
    return m


def close(m):
    m.skewer.stop()
    m.lock_vault()


def count(path):
    m = reopen(path)
    n = len(m.vaultdb.get_active_files())
    close(m)
    return n


def fail_map_read(m, monkeypatch):
    def broken(*_a):
        raise OSError("disk read failed")
    monkeypatch.setattr(m.vaultio, "read_map", broken)


@pytest.fixture
def vault(tmp_path, ledger_dir):
    """A locked vault with one file."""
    path, src = tmp_path / "Test.scaf", tmp_path / "a.txt"
    src.write_text("hello")
    m = VaultManager(str(path))
    m.create_new_vault(PASSWORD, PIN)
    m.skewer = TaSkewer(m)
    run(m, LocalOpcodes.LOCAL_INGEST, source_path=str(src), virtual_path="/a.txt")
    close(m)
    return path


def test_password_can_change_right_after_the_vault_is_created(tmp_path, ledger_dir):
    path = tmp_path / "New.scaf"
    m = VaultManager(str(path))
    m.create_new_vault(PASSWORD, PIN)
    assert m.salt == m.vaultio.read_header()[4]
    m.skewer = TaSkewer(m)
    run(m, LocalOpcodes.CHANGE_PASS, old_mp=PASSWORD, old_wp=PIN, new_mp="other", new_wp="9999")
    close(m)
    close(reopen(path, "other", "9999"))


def test_trusted_devices_database_creates_its_own_table(tmp_path):
    db = TrustedDevicesDatabase(str(tmp_path))
    assert db.add_trusted_device(b"h" * 32, b"v" * 32, "Laptop", "Model", b"key")
    # Opening it again keeps what is there.
    assert TrustedDevicesDatabase(str(tmp_path)).is_device_trusted(b"h" * 32, b"v" * 32)


@pytest.mark.parametrize("undo", ["release_without_saving", "lock_vault"])
def test_a_failed_open_never_empties_the_vault(vault, monkeypatch, undo):
    before = vault.read_bytes()
    m = VaultManager(str(vault))
    m.unlock_hash(PASSWORD, PIN)
    fail_map_read(m, monkeypatch)
    with pytest.raises(OSError):
        m.boot_vault()
    getattr(m, undo)()
    assert vault.read_bytes() == before
    assert count(vault) == 1


def test_a_failed_reload_of_an_open_vault_never_empties_it(vault, monkeypatch):
    m = reopen(vault)
    fail_map_read(m, monkeypatch)
    with pytest.raises(OSError):
        m._load_state_from_disc()             # the rollback path of a failed batch
    close(m)
    assert count(vault) == 1


def test_release_wipes_the_keys_and_gives_back_the_lock(vault):
    m = VaultManager(str(vault))
    m.unlock_hash(PASSWORD, PIN)
    m.boot_vault()
    kek, dek = m.kek_hash, m.dek
    m.release_without_saving()
    m.release_without_saving()                # twice is harmless
    assert bytes(kek) == bytes(32) and bytes(dek) == bytes(32)
    assert not os.path.exists(str(vault) + ".lock")
    assert count(vault) == 1


def test_wrong_password_then_the_right_one(vault):
    m = VaultManager(str(vault))
    with pytest.raises(Exception):
        m.unlock_hash("wrong", PIN)
    m.release_without_saving()
    assert count(vault) == 1


def test_a_file_can_be_deleted_again_right_after_restoring_it(vault):
    """M13: within one second, both deletions got the same version timestamp."""
    m = reopen(vault)
    (uuid, v_ts), = m.vaultdb.get_active_files()
    for _ in range(3):                                     # far quicker than a second
        assert m.skewer.push(LocalOpcodes.LOCAL_DELETE, uuid=uuid, v_ts=v_ts).exception() is None
        deleted = max(row["v_ts"] for row in m.vaultdb.get_complete_meta())
        assert m.skewer.push(LocalOpcodes.LOCAL_RESTORE, uuid=uuid, active_v_ts=0,
                             archived_v_ts=deleted).exception() is None
        (uuid, v_ts), = m.vaultdb.get_active_files()
    out = bytearray()
    m.decrypt_file(uuid, v_ts, out.extend)
    assert out == b"hello"
    assert {(r["uuid"], r["v_ts"]) for r in m.vaultdb.get_complete_meta() if m.hashmap.get_meta(r["uuid"], r["v_ts"])} \
        == {(r["uuid"], r["v_ts"]) for r in m.vaultdb.get_complete_meta()}       # the two maps agree
    close(m)
    assert count(vault) == 1
