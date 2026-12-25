"""Copy (LOCAL_COPY) and Cut (LOCAL_RENAME) on a real vault.

The worker functions in monolog.gui.editing push opcodes to the TaSkewer and
wait for it, exactly as the app does; nothing here writes to the vault directly.
"""
import pytest

from monolog.daemons.skewer import TaSkewer
from monolog.gui import editing
from monolog.orchestrator.manager import VaultManager
from monolog.system import LocalOpcodes

PASSWORD, PIN = "hunter22", "1234"


def run(m, opcode, **kwargs):
    m.skewer.push(opcode, **kwargs)
    m.skewer.task_queue.join()


def paths(m):
    with m.io_lock:
        return {u: m.vaultdb.get_meta(u, ts)["virtual_path"] for u, ts in m.vaultdb.get_active_files()}


@pytest.fixture
def m(tmp_path, ledger_dir):
    path = tmp_path / "Test.scaf"
    vm = VaultManager(str(path))
    vm.create_new_vault(PASSWORD, PIN)
    vm.lock_vault()
    vm = VaultManager(str(path))
    vm.unlock_hash(PASSWORD, PIN)
    vm.boot_vault()
    vm.skewer = TaSkewer(vm)
    for name in ("a.txt", "b.txt"):
        src = tmp_path / name
        src.write_text(name * 200)
        run(vm, LocalOpcodes.LOCAL_INGEST, source_path=str(src), virtual_path=f"/docs/{name}")
    yield vm
    vm.skewer.task_queue.join()
    vm.skewer.stop()
    vm.lock_vault()


def uuid_at(m, path):
    return next(u for u, p in paths(m).items() if p == path)


def test_copy_makes_an_independent_file(m):
    a = uuid_at(m, "/docs/a.txt")
    done, errors = editing.run_copies(m, [(a, "/backup/a.txt")])
    assert errors == []
    assert len(done) == 1 and done[0][0] == a
    new = done[0][2]
    assert new != a
    now = paths(m)
    assert now[a] == "/docs/a.txt" and now[new] == "/backup/a.txt"
    with m.io_lock:
        sizes = {u: m.vaultdb.get_meta(u, ts)["size_bytes"] for u, ts in m.vaultdb.get_active_files()}
    assert sizes[new] == sizes[a]


def test_copy_decrypts_to_the_same_bytes(m):
    from monolog.gui.controller import decrypt_to
    a = uuid_at(m, "/docs/a.txt")
    ((_s, _t, new),), _errors = editing.run_copies(m, [(a, "/a2.txt")])
    with m.io_lock:
        active = dict(m.vaultdb.get_active_files())
    original, copy = bytearray(), bytearray()
    decrypt_to(m, a, active[a], original.extend)
    decrypt_to(m, new, active[new], copy.extend)
    assert bytes(copy) == bytes(original) == b"a.txt" * 200


def test_copy_onto_a_taken_name_gets_a_suffix(m):
    a = uuid_at(m, "/docs/a.txt")
    ((_src, _t, new),), _errors = editing.run_copies(m, [(a, "/docs/b.txt")])
    assert paths(m)[new] == "/docs/b (1).txt"


def test_cut_and_paste_moves_the_file(m):
    a = uuid_at(m, "/docs/a.txt")
    ((u, old, new),), errors = editing.run_moves(m, [(a, "/moved/a.txt")])
    assert errors == []
    assert (u, old, new) == (a, "/docs/a.txt", "/moved/a.txt")
    assert paths(m)[a] == "/moved/a.txt"


def test_move_skips_a_file_that_is_gone(m):
    a = uuid_at(m, "/docs/a.txt")
    run(m, LocalOpcodes.LOCAL_DELETE, uuid=a, v_ts=dict(m.vaultdb.get_active_files())[a])
    assert editing.run_moves(m, [(a, "/x/a.txt")]) == ([], [])
    assert a not in paths(m)


def test_the_original_is_untouched_by_a_copy(m):
    a = uuid_at(m, "/docs/a.txt")
    before = dict(m.vaultdb.get_active_files())[a]
    editing.run_copies(m, [(a, "/docs/a - Copy.txt")])
    assert dict(m.vaultdb.get_active_files())[a] == before
    assert sorted(paths(m).values()) == ["/docs/a - Copy.txt", "/docs/a.txt", "/docs/b.txt"]
