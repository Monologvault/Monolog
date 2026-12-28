"""Only a deleted file can be restored, never one that is in the vault.

Everything runs on a real vault and through the TaSkewer queue, as in the app.
"""
import pytest

from monolog import cli
from monolog.crypto_core import AesGcm
from monolog.daemons import TaSkewer
from monolog.gui import controller
from monolog.orchestrator.manager import VaultManager
from monolog.system import LocalOpcodes as Op


@pytest.fixture
def m(tmp_path, ledger_dir):
    """A vault with /plan.txt ("version 1"), deleted, and /b.txt."""
    vm = VaultManager(str(tmp_path / "Test.scaf"))
    vm.create_new_vault("hunter22", "1234")
    vm.skewer = TaSkewer(vm)
    for path, text in (("/plan.txt", "version 1"), ("/b.txt", "bee")):
        ingest(vm, tmp_path, text, virtual_path=path)
    uuid, v_ts = vm._index_active_paths()["/plan.txt"]
    vm.skewer.push(Op.LOCAL_DELETE, uuid=uuid, v_ts=v_ts).result()
    yield vm
    vm.skewer.stop()
    vm.lock_vault()


def ingest(m, tmp_path, text, **where):
    src = tmp_path / "src.txt"
    src.write_text(text)
    m.skewer.push(Op.LOCAL_INGEST, source_path=str(src), **where).result()


def contents(m) -> dict:
    """{path: text} of every live file, read back from the vault."""
    out = {}
    for uuid, v_ts in m.vaultdb.get_active_files():
        data = bytearray()
        m.decrypt_file(uuid, v_ts, data.extend)
        out[m.vaultdb.get_meta(uuid, v_ts)["virtual_path"]] = data.decode()
    return out


def on_disk(m) -> dict:
    """contents() of the vault as another start of MonoLog would read it."""
    m._load_state_from_disc()
    return contents(m)


def state(m):
    return contents(m), {k: list(v) for k, v in m.ledger.ledger.items()}


def edited_here(m, tmp_path, item):
    """The file is restored and edited while the old list is still on the screen."""
    assert controller.run_restore(m, [item]) == (1, [])
    uuid, v_ts = m._index_active_paths()["/plan.txt"]
    ingest(m, tmp_path, "version 2", virtual_path=None, existing_uuid=uuid, existing_v_ts=v_ts)


def edited_by_a_peer(m, tmp_path, item):
    """A sync brings the file back: the other device edited it after the delete."""
    iv, ciphertext = AesGcm(m.dek).encrypt_cipherstream(b"version 2")
    temp = tmp_path / "checkpoint.tmp"
    temp.write_bytes(ciphertext)
    newer = item["v_ts"] + 5
    spec = {"uuid": item["uuid"], "remote_v_ts": newer, "l_live_v_ts": None, "virtual_path": "/plan.txt",
            "created_at": None, "chunks": [{"iv": iv, "start": 0, "end": len(ciphertext)}],
            "synced": (newer, newer, False)}
    assert m.skewer.push(Op.NET_BATCH, temp_path=str(temp), specs=[spec], length=len(ciphertext)).result()["files"] == 1


def test_a_deleted_file_comes_back(m):
    ok, errors = controller.run_restore(m, controller.list_deleted(m))
    assert (ok, errors) == (1, [])
    assert contents(m) == on_disk(m) == {"/plan.txt": "version 1", "/b.txt": "bee"}
    assert controller.list_deleted(m) == []


@pytest.mark.parametrize("comes_back", [edited_here, edited_by_a_peer])
def test_a_list_that_is_out_of_date_cannot_replace_the_newer_file(m, tmp_path, comes_back):
    shown = controller.list_deleted(m)
    comes_back(m, tmp_path, shown[0])
    before = state(m)
    assert before[0] == {"/plan.txt": "version 2", "/b.txt": "bee"}

    ok, errors = controller.run_restore(m, shown)

    assert ok == 0 and "Only a deleted file can be restored" in str(errors)
    assert state(m) == before and on_disk(m) == before[0]


def test_a_live_file_is_refused_whatever_version_is_asked_for(m, tmp_path):
    item = controller.list_deleted(m)[0]
    edited_here(m, tmp_path, item)
    live = m.vaultdb.live_v_ts(item["uuid"])
    before = state(m)
    for v_ts in (item["v_ts"], live, 1):
        with pytest.raises(FileExistsError, match="/plan.txt is in the vault"):
            m.skewer.push(Op.LOCAL_RESTORE, uuid=item["uuid"], active_v_ts=live, archived_v_ts=v_ts).result()
    assert state(m) == before


def test_its_old_name_may_be_taken_by_another_file(m, tmp_path):
    ingest(m, tmp_path, "someone else", virtual_path="/plan.txt")
    assert controller.run_restore(m, controller.list_deleted(m)) == (1, [])
    assert on_disk(m) == {"/plan.txt": "someone else", "/plan (1).txt": "version 1", "/b.txt": "bee"}


@pytest.mark.parametrize("where", ["append_cargo", "atomic_map_swap"])
def test_a_restore_that_fails_changes_nothing_and_can_be_repeated(m, monkeypatch, where):
    def disk_full(*_args, **_kwargs):
        raise OSError(28, "No space left on device")

    before, listed = state(m), controller.list_deleted(m)
    with monkeypatch.context() as broken:
        broken.setattr(m.vaultio, where, disk_full)
        ok, errors = controller.run_restore(m, listed)
        assert ok == 0 and "No space left" in str(errors)
    assert state(m) == before and controller.list_deleted(m) == listed
    assert controller.run_restore(m, listed) == (1, [])
    assert on_disk(m)["/plan.txt"] == "version 1"


def test_the_cli_lists_deleted_files_only(m, monkeypatch, capsys):
    monkeypatch.setattr("builtins.input", lambda *_a: "0")
    cli.explore_vault(m, include_deleted=True)
    shown = capsys.readouterr().out
    assert "plan.txt" in shown and "b.txt" not in shown
    controller.run_restore(m, controller.list_deleted(m))
    cli.explore_vault(m, include_deleted=True)
    assert "(Empty Directory)" in capsys.readouterr().out
