"""0.1.6: the skewer tells whoever queued a task how it ended (it used to only print errors)."""
import threading

import pytest

from monolog import cli
from monolog.crypto_core import MfaKdf
from monolog.daemons import TaSkewer, errors_of
from monolog.gui import controller, editing
from monolog.orchestrator.manager import VaultManager
from monolog.system import LocalOpcodes
from monolog.system.ghostfile import GhostFileIO

PASSWORD, PIN = "hunter22", "1234"


class Recorder:
    """A vault whose delete_file fails for v_ts 1."""
    def __init__(self):
        self.done = []

    def delete_file(self, uuid, v_ts):
        if v_ts == 1:
            raise ValueError("boom")
        self.done.append(v_ts)
        return f"deleted {v_ts}"


@pytest.fixture
def skewer():
    s = TaSkewer(Recorder())
    yield s
    s.stop()


@pytest.fixture
def m(tmp_path, ledger_dir):
    vm = VaultManager(str(tmp_path / "Test.scaf"))
    vm.create_new_vault(PASSWORD, PIN)
    vm.skewer = TaSkewer(vm)
    src = tmp_path / "a.txt"
    src.write_text("hello")
    vm.skewer.push(LocalOpcodes.LOCAL_INGEST, source_path=str(src), virtual_path="/a.txt").result()
    yield vm
    vm.skewer.stop()
    if getattr(vm, "dek", None):
        vm.lock_vault()


def the_file(m):
    (uuid, v_ts), = m.vaultdb.get_active_files()
    return uuid, v_ts


def delete(skewer, v_ts):
    return skewer.push(LocalOpcodes.LOCAL_DELETE, uuid=b"u" * 16, v_ts=v_ts)


# ---------------------------------------------------------------- the skewer
def test_a_task_reports_its_result_or_its_own_error(skewer):
    good, bad, after = delete(skewer, 0), delete(skewer, 1), delete(skewer, 2)
    assert good.result(5) == "deleted 0"
    with pytest.raises(ValueError, match="boom"):
        bad.result(5)
    assert after.result(5) == "deleted 2"                    # a failure stops nothing
    assert [str(e) for e in errors_of([good, bad, after])] == ["boom"]


def test_an_unknown_opcode_is_an_error(skewer):
    with pytest.raises(ValueError, match="Unrecognized"):
        skewer.push(b"L9999").result(5)


def test_a_queued_task_cannot_be_cancelled(skewer):
    task = delete(skewer, 0)
    assert not task.cancel()
    assert task.result(5) == "deleted 0"


def test_whoever_waited_finds_the_task_finished(skewer):
    told = []
    skewer.add_listener(told.append)
    for n in range(2, 50):
        delete(skewer, n).result(5)
        assert len(told) == n - 1 and skewer.task_queue.unfinished_tasks == 0


def test_every_accepted_task_gets_an_outcome_while_stopping():
    """push() racing stop(): a task is refused or finished, never left hanging."""
    for _ in range(30):
        skewer, accepted = TaSkewer(Recorder()), []

        def pusher():
            try:
                while True:
                    accepted.append(delete(skewer, 0))
            except RuntimeError:
                pass
        threads = [threading.Thread(target=pusher) for _ in range(4)]
        for t in threads:
            t.start()
        skewer.stop()
        for t in threads:
            t.join(5)
        assert errors_of(accepted) == [] and all(t.done() for t in accepted)


# ---------------------------------------------------------------- real vault
def test_wrong_password_is_reported_and_changes_nothing(m):
    salt = m.vaultio.read_header()[4]
    with pytest.raises(PermissionError, match="wrong"):
        controller.run_change_password(m, "nope", PIN, "new", "9")
    assert m.vaultio.read_header()[4] == salt


def test_changing_the_password_derives_only_two_keys(m, monkeypatch):
    calls, derive = [], MfaKdf.derive
    monkeypatch.setattr(MfaKdf, "derive", lambda *a: calls.append(1) or derive(*a))
    assert controller.run_change_password(m, PASSWORD, PIN, "new", "9")
    assert len(calls) == 2


def test_rename_returns_the_path_used_or_the_reason(m):
    uuid, v_ts = the_file(m)
    with pytest.raises(ValueError, match="extension"):
        controller.run_rename_file(m, uuid, v_ts, "/a.exe")
    assert controller.run_rename_file(m, uuid, v_ts, "/docs/b.txt") == "/docs/b.txt"


def test_restore_of_missing_data_is_reported(m):
    ok, errors = controller.run_restore(m, [{"uuid": b"x" * 16, "v_ts": 5}])
    assert ok == 0 and len(errors) == 1


def test_a_copy_of_a_missing_file_is_an_error(m):
    with pytest.raises(Exception):
        m.skewer.push(LocalOpcodes.LOCAL_COPY, uuid=b"x" * 16, active_v_ts=5, new_virtual_path="/c.txt").result()


def test_paste_reports_each_failure_and_goes_on(m, monkeypatch):
    uuid, _ = the_file(m)
    copy = m.copy_file
    monkeypatch.setattr(m, "copy_file", lambda uuid, active_v_ts, new_virtual_path: copy(
        uuid, active_v_ts, new_virtual_path) if "ok" in new_virtual_path else 1 / 0)
    done, errors = editing.run_copies(m, [(uuid, "/bad.txt"), (uuid, "/ok.txt")])
    assert [d[1] for d in done] == ["/ok.txt"] and len(errors) == 1


def test_a_folder_that_fails_counts_all_its_files(m, tmp_path, monkeypatch):
    folder = tmp_path / "in"
    folder.mkdir()
    for n in range(3):
        (folder / f"{n}.txt").write_text("x")

    def locked(*_a):
        raise PermissionError("file is in use")
    monkeypatch.setattr(m, "_encrypt_and_append", locked)
    items = controller.plan_ingest(m, [str(folder)], "/")
    summary = controller.run_ingest(m, items, False, report=lambda _i: None)
    assert (summary["added"], summary["failed"]) == (0, 3)
    assert controller.error_list(summary["errors"]) == "file is in use"


def test_saving_an_edit_whose_copy_is_gone_is_an_error(m):
    uuid, v_ts = the_file(m)
    session = {"uuid": uuid, "v_ts": v_ts, "name": "a.txt", "ghost_io": GhostFileIO(),
               "ghost_path": "Z:/gone/a.txt", "original_hash": b"", "original_mtime": 0, "original_size": 0}
    with pytest.raises(FileNotFoundError, match="nothing was saved"):
        controller.save_ghost(m, session)


def test_rotation_reports_success_and_failure(m, monkeypatch):
    monkeypatch.setattr("monolog.orchestrator.surgeon.VaultDynamicManager.sync_map_to_disc",
                        lambda *_a: 1 / 0)
    with pytest.raises(ZeroDivisionError):
        controller.run_rotate_dek(m, PASSWORD, PIN)
    monkeypatch.undo()
    again = VaultManager(m.filepath)                         # the vault is as it was
    again.unlock_hash(PASSWORD, PIN)
    again.boot_vault()
    again.skewer = TaSkewer(again)
    assert len(again.vaultdb.get_active_files()) == 1
    controller.run_rotate_dek(again, PASSWORD, PIN)
    m.skewer = TaSkewer(m)                                   # the fixture stops it


def test_cli_no_longer_claims_a_folder_was_renamed(m, monkeypatch):
    uuid, v_ts = the_file(m)
    controller.run_rename_file(m, uuid, v_ts, "/old/a.txt")
    said = []

    def answer(text=""):
        said.append(text)
        return "docs" if "New path" in text else "y"
    monkeypatch.setattr("builtins.input", answer)
    monkeypatch.setattr(m, "rename_file", lambda **_k: 1 / 0)
    cli.rename_folder(m, "/old/")
    assert "1 of 1" in said[-1]
