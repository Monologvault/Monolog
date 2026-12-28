"""A file that is open for editing (Ghost Mode): what the vault refuses meanwhile,
what a sync may still do, and that a failed save loses nothing.

Everything runs on a real vault and through the TaSkewer queue, as in the app. A
sync is played by the tasks NetworkWorker queues for it.
"""
import builtins
import os
import sys
import time

import pytest

from monolog import cli
from monolog.crypto_core import AesGcm
from monolog.daemons import FileOpenError, TaSkewer
from monolog.daemons import skewer as skewer_module
from monolog.gui import controller
from monolog.orchestrator.manager import VaultManager
from monolog.system import CopyInUseError, GhostFileIO, LocalOpcodes as Op

PASSWORD, PIN = "hunter22", "1234"


def opened(path):
    m = VaultManager(str(path))
    m.unlock_hash(PASSWORD, PIN)
    m.boot_vault()
    m.skewer = TaSkewer(m)
    return m


@pytest.fixture
def m(tmp_path, ledger_dir):
    """A vault with /notes/a.txt ("first") and /b.txt."""
    vm = VaultManager(str(tmp_path / "Test.scaf"))
    vm.create_new_vault(PASSWORD, PIN)
    vm.skewer = TaSkewer(vm)
    for path, text in (("/notes/a.txt", "first"), ("/b.txt", "bee")):
        src = tmp_path / "src.txt"
        src.write_text(text)
        vm.skewer.push(Op.LOCAL_INGEST, source_path=str(src), virtual_path=path).result()
    yield vm
    if hasattr(vm, "dek"):                                   # not locked by the test
        for edit in list(vm._checkouts.values()):
            vm.close_checkout(edit)
        vm.skewer.stop()
        vm.lock_vault()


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


def find(m, path):
    return m._index_active_paths()[path]


def check_out(m, path="/notes/a.txt", typed="my typing"):
    """Opens a file and types into the decrypted copy, as an editor does."""
    edit = m.checkout_file(*find(m, path))
    if typed is not None:
        with open(edit["ghost_filepath"], "w") as f:
            f.write(typed)
    return edit


def save(m, edit):
    return m.skewer.push(Op.LOCAL_EDIT, **edit).result()


# ------------------------------------------------------------ a save that fails
def disk_full(*_args, **_kwargs):
    raise OSError(28, "No space left on device")


@pytest.mark.parametrize("where", ["append_cargo", "atomic_map_swap"])
def test_a_failed_save_keeps_the_old_version_and_the_edited_copy(m, monkeypatch, where):
    edit = check_out(m)
    ledger = {uuid: list(row) for uuid, row in m.ledger.ledger.items()}
    before = contents(m)
    monkeypatch.setattr(m.vaultio, where, disk_full)
    with pytest.raises(OSError, match="No space left"):
        save(m, edit)

    assert open(edit["ghost_filepath"]).read() == "my typing"
    assert m.is_running                                      # still open: it can be tried again
    assert m.ledger.ledger == ledger
    monkeypatch.undo()
    assert contents(m) == before == on_disk(m)

    assert save(m, edit) == "/notes/a.txt"                   # there is room again
    assert on_disk(m) == {"/notes/a.txt": "my typing", "/b.txt": "bee"}
    assert not os.path.exists(edit["ghost_filepath"]) and not m.is_running


def test_a_failed_save_survives_locking_and_reopening(m, monkeypatch):
    edit = check_out(m)
    monkeypatch.setattr(m.vaultio, "append_cargo", disk_full)
    with pytest.raises(OSError):
        save(m, edit)
    monkeypatch.undo()
    m.close_checkout(edit)
    m.skewer.stop()
    m.lock_vault()                                           # writes the map
    again = opened(m.filepath)
    assert contents(again)["/notes/a.txt"] == "first"
    again.skewer.stop()
    again.lock_vault()


@pytest.mark.skipif(sys.platform != "win32", reason="Windows share modes")
def test_overwriting_from_a_file_that_cannot_be_read_keeps_the_old_version(m, tmp_path):
    import ctypes
    src = tmp_path / "locked.txt"
    src.write_text("new")
    k32 = ctypes.windll.kernel32
    k32.CreateFileW.restype = ctypes.c_void_p
    handle = k32.CreateFileW(str(src), 0x80000000, 0, None, 3, 0, None)       # share mode 0: exclusive
    uuid, v_ts = find(m, "/b.txt")
    try:
        with pytest.raises(PermissionError):
            m.skewer.push(Op.LOCAL_INGEST, source_path=str(src), virtual_path="/b.txt",
                          existing_uuid=uuid, existing_v_ts=v_ts).result()
    finally:
        k32.CloseHandle(ctypes.c_void_p(handle))
    assert on_disk(m)["/b.txt"] == "bee"


# ------------------------------------------------------------ what is refused
USER_OPERATIONS = {Op.LOCAL_INGEST, Op.LOCAL_BATCH, Op.LOCAL_DELETE, Op.LOCAL_RENAME, Op.LOCAL_COPY, Op.LOCAL_RESTORE,
                   Op.LOCAL_SYNC_POLICY, Op.VACUUM, Op.CHANGE_PASS, Op.ROTATE_DEK}
NEVER_REFUSED = {Op.LOCAL_EDIT, Op.LOCAL_FORK, Op.LOCAL_MARK_SYNC, Op.LOCAL_STAMP,
                 Op.NET_DATA, Op.NET_META, Op.NET_DEL, Op.NET_BATCH}


def test_every_opcode_is_either_refused_or_let_through_on_purpose():
    """A new opcode has to be put into one of the two groups."""
    every = {value for name, value in vars(Op).items() if not name.startswith("_")}
    assert every == USER_OPERATIONS | NEVER_REFUSED
    assert skewer_module._REFUSED_WHILE_OPEN == USER_OPERATIONS


@pytest.mark.parametrize("opcode", sorted(USER_OPERATIONS))
def test_other_operations_are_refused_while_a_file_is_open(m, opcode):
    before = contents(m)
    edit = check_out(m)
    with pytest.raises(FileOpenError, match="a.txt is open for editing"):
        m.skewer.push(opcode).result()                       # refused before its arguments matter
    assert contents(m) == before
    m.close_checkout(edit)
    assert not m.is_running


def test_the_vault_takes_changes_again_after_the_save(m):
    edit = check_out(m)
    uuid, v_ts = find(m, "/b.txt")
    rename = dict(uuid=uuid, v_ts=v_ts, new_virtual_path="/c.txt")
    assert isinstance(m.skewer.push(Op.LOCAL_RENAME, **rename).exception(), FileOpenError)
    save(m, edit)
    assert m.skewer.push(Op.LOCAL_RENAME, **rename).result() == "/c.txt"
    assert contents(m) == {"/notes/a.txt": "my typing", "/c.txt": "bee"}


def test_a_task_queued_before_the_file_was_opened_still_runs(m):
    uuid, v_ts = find(m, "/b.txt")
    with m.io_lock:                                          # the skewer waits for this lock
        task = m.skewer.push(Op.LOCAL_RENAME, uuid=uuid, v_ts=v_ts, new_virtual_path="/c.txt")
        edit = check_out(m)
    assert task.result() == "/c.txt"
    save(m, edit)


def test_two_files_can_be_open_and_the_same_one_only_once(m):
    first, second = check_out(m), check_out(m, "/b.txt", "bee two")
    with pytest.raises(RuntimeError, match="a.txt is already open"):
        m.checkout_file(*find(m, "/notes/a.txt"))
    save(m, first)
    assert m.is_running and m.open_files() == ["/b.txt"]     # the other one still counts
    save(m, second)
    assert not m.is_running
    assert contents(m) == {"/notes/a.txt": "my typing", "/b.txt": "bee two"}


def test_a_file_counts_as_open_while_it_is_still_being_decrypted(m, monkeypatch):
    seen, decrypt = [], m.decrypt_file
    monkeypatch.setattr(m, "decrypt_file", lambda *a: (seen.append(m.is_running), decrypt(*a)))
    m.close_checkout(check_out(m))
    assert seen == [True] and not m.is_running

    monkeypatch.setattr(m, "decrypt_file", disk_full)
    with pytest.raises(OSError):
        check_out(m)
    assert not m.is_running                                  # it never opened


# ------------------------------------------------------------ a sync while the file is open
def peer_renames(m, path, new_path):
    uuid, v_ts = find(m, path)
    assert m.skewer.push(Op.NET_META, uuid=uuid, local_v_ts=v_ts, remote_v_ts=v_ts + 5,
                         new_virtual_path=new_path).result() is True
    return uuid


def peer_edits(m, tmp_path, path, text, new_path=None):
    uuid, v_ts = find(m, path)
    iv, ciphertext = AesGcm(m.dek).encrypt_cipherstream(text.encode())
    temp = tmp_path / "checkpoint.tmp"
    temp.write_bytes(ciphertext)
    spec = {"uuid": uuid, "remote_v_ts": v_ts + 5, "l_live_v_ts": v_ts, "virtual_path": new_path or path,
            "created_at": None, "chunks": [{"iv": iv, "start": 0, "end": len(ciphertext)}],
            "synced": (v_ts + 5, v_ts + 5, False)}
    assert m.skewer.push(Op.NET_BATCH, temp_path=str(temp), specs=[spec], length=len(ciphertext)).result()["files"] == 1
    return uuid


def peer_deletes(m, path):
    uuid, v_ts = find(m, path)
    assert m.skewer.push(Op.NET_DEL, uuid=uuid, local_v_ts=v_ts, remote_v_ts=v_ts + 5, data_ts=v_ts,
                         keep_copy=False).result() is True
    return uuid


def test_renamed_by_a_sync_the_edit_goes_under_the_new_name(m):
    edit = check_out(m)
    uuid = peer_renames(m, "/notes/a.txt", "/notes/final.txt")        # not refused
    renamed_at = m.ledger.ledger[uuid][1]
    assert open(edit["ghost_filepath"]).read() == "my typing"         # and the copy is untouched
    assert save(m, edit) == "/notes/final.txt"
    assert on_disk(m) == {"/notes/final.txt": "my typing", "/b.txt": "bee"}
    assert find(m, "/notes/final.txt")[0] == uuid
    assert m.ledger.ledger[uuid][0] > renamed_at                      # so the peers fetch it


def test_edited_by_a_sync_both_versions_are_kept(m, tmp_path):
    edit = check_out(m)
    uuid = peer_edits(m, tmp_path, "/notes/a.txt", "from the other device")
    assert save(m, edit) == "/notes/a (Conflicted Copy).txt"
    assert on_disk(m) == {"/notes/a.txt": "from the other device", "/notes/a (Conflicted Copy).txt": "my typing",
                          "/b.txt": "bee"}
    assert find(m, "/notes/a.txt")[0] == uuid                         # the peer's version keeps the file
    copy = find(m, "/notes/a (Conflicted Copy).txt")
    assert m.ledger.ledger[copy[0]] == [copy[1], copy[1], False]      # a new file, for the peers too


def test_deleted_by_a_sync_the_newer_edit_brings_it_back(m):
    edit = check_out(m)
    uuid = peer_deletes(m, "/notes/a.txt")
    assert contents(m) == {"/b.txt": "bee"}
    deleted_at = m.ledger.ledger[uuid][1]
    assert save(m, edit) == "/notes/a.txt"
    assert on_disk(m) == {"/notes/a.txt": "my typing", "/b.txt": "bee"}
    assert find(m, "/notes/a.txt")[0] == uuid
    data_ts, meta_ts, deleted = m.ledger.ledger[uuid]
    assert data_ts == meta_ts > deleted_at and not deleted            # newer than the delete, as the auditor wants
    assert uuid not in [item["uuid"] for item in controller.list_deleted(m)]


@pytest.mark.parametrize("change", [peer_deletes, lambda m, p: peer_renames(m, p, "/x.txt")])
def test_without_an_edit_the_sync_stands(m, change):
    edit = check_out(m, typed=None)
    os.utime(edit["ghost_filepath"], (time.time() + 60,) * 2)         # only opened and saved again
    change(m, "/notes/a.txt")
    after = contents(m)
    assert save(m, edit) is None
    assert contents(m) == after and not m.is_running


# ------------------------------------------------------------ a copy that is still in use
@pytest.mark.skipif(sys.platform != "win32", reason="only Windows refuses to delete an open file")
def test_a_copy_that_is_still_open_elsewhere_is_saved_and_left_alone(m):
    edit = check_out(m)
    editor = open(edit["ghost_filepath"], "r+")              # may be read and written by others, not deleted
    try:
        with pytest.raises(CopyInUseError, match="Saved in the vault as /notes/a.txt"):
            save(m, edit)
        assert contents(m)["/notes/a.txt"] == "my typing"
        assert open(edit["ghost_filepath"]).read() == "my typing"     # not zeroed by the attempt
        with pytest.raises(CopyInUseError):
            m.close_checkout(edit)
        assert m.is_running
        editor.truncate(0)
        editor.write("typed after the save")
    finally:
        editor.close()
    assert save(m, edit) == "/notes/a.txt"                   # a second version, not a conflicted copy
    assert on_disk(m) == {"/notes/a.txt": "typed after the save", "/b.txt": "bee"}
    assert not os.path.exists(edit["ghost_filepath"]) and not m.is_running


def test_before_locking_only_real_losses_are_reported(m, monkeypatch):
    sessions = [{"name": p, "edit": check_out(m, p)} for p in ("/notes/a.txt", "/b.txt")]
    append, calls = m.vaultio.append_cargo, []

    def second_fails(*args, **kwargs):
        calls.append(1)
        return append(*args, **kwargs) if len(calls) == 1 else disk_full()
    monkeypatch.setattr(m.vaultio, "append_cargo", second_fails)
    unsaved = controller.save_open_files(m, sessions)
    assert [session["name"] for session, _exc in unsaved] == ["/b.txt"]
    assert contents(m) == {"/notes/a.txt": "my typing", "/b.txt": "bee"}
    assert os.path.exists(sessions[1]["edit"]["ghost_filepath"])


# ------------------------------------------------------------ the CLI
def test_the_cli_offers_another_try_and_discard(m, monkeypatch, capsys):
    paths, answers = [], []

    def launch(self, path):
        paths.append(path)
        with open(path, "w") as f:
            f.write("typed for the CLI")
    monkeypatch.setattr(GhostFileIO, "launch_file", launch)
    monkeypatch.setattr(builtins, "input", lambda prompt: (answers.append(prompt), steps.pop(0)())[1])
    monkeypatch.setattr(m.vaultio, "append_cargo", disk_full)
    real = type(m.vaultio).append_cargo.__get__(m.vaultio)

    def room_again():
        assert os.path.exists(paths[0])                      # the copy survived the failed save
        m.vaultio.append_cargo = real
        return ""
    steps = [lambda: "", room_again]
    assert cli.open_and_track_ghost_file(m, *find(m, "/b.txt")) == "/b.txt"
    assert contents(m)["/b.txt"] == "typed for the CLI"
    assert "No space left" in capsys.readouterr().out and "try again" in answers[1]

    m.vaultio.append_cargo = disk_full
    steps = [lambda: "", lambda: "discard"]
    assert cli.open_and_track_ghost_file(m, *find(m, "/notes/a.txt")) is None
    m.vaultio.append_cargo = real
    assert contents(m)["/notes/a.txt"] == "first"
    assert not os.path.exists(paths[1]) and not m.is_running


def test_ctrl_c_in_the_cli_leaves_no_decrypted_copy(m, monkeypatch):
    paths = []
    monkeypatch.setattr(GhostFileIO, "launch_file", lambda self, path: paths.append(path))

    def ctrl_c(_prompt):
        raise KeyboardInterrupt
    monkeypatch.setattr(builtins, "input", ctrl_c)
    with pytest.raises(KeyboardInterrupt):
        cli.open_and_track_ghost_file(m, *find(m, "/b.txt"))
    assert not os.path.exists(paths[0]) and not m.is_running
