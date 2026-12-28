"""A peer's change is written to the vault and to the ledger together, or not at all.

Two copies of one vault sync with the real session code (NetworkWorker._execute_sync_session)
over a pair of queues. "here" is the device where something goes wrong, or changes, while the
changes of the other one ("there") are arriving. Every test runs with "here" as the device that
dials and as the one that answers.
"""
import queue
import shutil
import threading
import types

import pytest

from monolog.daemons import TaSkewer
from monolog.network.network_worker import NetworkWorker
from monolog.orchestrator import manager as manager_module
from monolog.orchestrator.manager import VaultManager
from monolog.system import LocalOpcodes as Op


class Clock:
    """Vault timestamps are whole seconds: here every change comes ten seconds after the last."""
    now = 1_700_000_000

    def time(self):
        return self.now


class Line:
    """One end of a connection. Once it is cut, nothing gets through at either end."""

    def __init__(self, out, into, cut):
        self.out, self.into, self.cut = out, into, cut

    def send_message(self, opcode, payload=b""):
        if self.cut.is_set():
            raise ConnectionError("connection lost")
        self.out.put((opcode, payload))

    def receive_message(self, timeout=None):
        for _ in range(500):
            try:
                return self.into.get(timeout=0.02)
            except queue.Empty:
                if self.cut.is_set():
                    raise ConnectionError("connection lost") from None
        raise TimeoutError("the other device says nothing")

    def close_connection(self):
        self.cut.set()


class Device:
    def __init__(self, path, keys, clock, tmp_path):
        self.clock, self.tmp_path = clock, tmp_path
        self.m = m = VaultManager(str(path))
        m._set_keys(*map(bytearray, keys))               # it wipes what it is given
        m.boot_vault()
        m.skewer = TaSkewer(m)
        self.last_seen = 0
        self.w = w = NetworkWorker.__new__(NetworkWorker)
        w.dir, w.vault_manager, w.is_running, w.unfinished = str(tmp_path), m, True, set()
        w.peers = types.SimpleNamespace(get_last_seen=lambda *_a: self.last_seen,
                                        update_last_seen=lambda *_a: setattr(self, "last_seen", clock.now))

    # -- what the user does
    def task(self, opcode, **kwargs):
        self.clock.now += 10
        return self.m.skewer.push(opcode, **kwargs).result()

    def find(self, path):
        return self.m._index_active_paths()[path]

    def _source(self, text):
        src = self.tmp_path / "source.txt"
        src.write_text(text)
        return str(src)

    def add(self, path, text="old"):
        self.task(Op.LOCAL_INGEST, source_path=self._source(text), virtual_path=path)

    def edit(self, path, text):
        uuid, v_ts = self.find(path)
        self.task(Op.LOCAL_INGEST, source_path=self._source(text), virtual_path=path, existing_uuid=uuid,
                  existing_v_ts=v_ts)

    def rename(self, path, new_path):
        uuid, v_ts = self.find(path)
        self.task(Op.LOCAL_RENAME, uuid=uuid, v_ts=v_ts, new_virtual_path=new_path)

    def delete(self, path):
        uuid, v_ts = self.find(path)
        self.task(Op.LOCAL_DELETE, uuid=uuid, v_ts=v_ts)

    # -- what the vault has
    def files(self) -> dict:
        out = {}
        with self.m.io_lock:
            for uuid, v_ts in self.m.vaultdb.get_active_files():
                data = bytearray()
                self.m.decrypt_file(uuid, v_ts, data.extend)
                out[self.m.vaultdb.get_meta(uuid, v_ts)["virtual_path"]] = data.decode()
        return out

    def ledger_matches_vault(self) -> bool:
        live = dict(self.m.vaultdb.get_active_files())
        return all(deleted == (uuid not in live) and (deleted or live[uuid] == meta_ts)
                   for uuid, (_data_ts, meta_ts, deleted) in self.m.ledger.ledger.items())

    # -- in the middle of the next session, after the two ledgers were compared
    def during_next_sync(self, start, end=lambda: None):
        fetch = self.w._fetcher

        def fetcher(*args):
            self.w._fetcher = fetch
            start()
            try:
                return fetch(*args)
            finally:
                end()
        self.w._fetcher = fetcher


@pytest.fixture(scope="module")
def empty_vault(tmp_path_factory):
    """(path, its keys). Made once: deriving the keys from the password is slow on purpose."""
    path = tmp_path_factory.mktemp("vault") / "empty.scaf"
    vault = VaultManager(str(path))
    vault.create_new_vault("hunter22", "1234")
    keys = bytes(vault.kek_hash), bytes(vault.dek)
    vault.lock_vault()
    return path, keys


@pytest.fixture(params=["dials", "answers"])
def pair(request, tmp_path, ledger_dir, monkeypatch, empty_vault):
    clock = Clock()
    monkeypatch.setattr(manager_module, "time", clock)
    devices = []
    for name in ("a.scaf", "b.scaf"):
        shutil.copy(empty_vault[0], tmp_path / name)
        devices.append(Device(tmp_path / name, empty_vault[1], clock, tmp_path))
    a, b = devices

    def sync(times=1):
        for _ in range(times):
            clock.now += 10
            one, two, cut = queue.Queue(), queue.Queue(), threading.Event()
            answering = threading.Thread(target=b.w._execute_sync_session, args=(Line(one, two, cut), b"a", False))
            answering.start()
            a.w._execute_sync_session(Line(two, one, cut), b"b", True)
            answering.join()

    here, there = (a, b) if request.param == "dials" else (b, a)
    yield types.SimpleNamespace(here=here, there=there, sync=sync)
    for device in (a, b):
        device.m.skewer.stop()
        device.m.lock_vault()


def both(pair) -> dict:
    """What both devices have. Fails if they differ, or if a ledger says something else than its vault."""
    assert pair.here.files() == pair.there.files()
    assert pair.here.ledger_matches_vault() and pair.there.ledger_matches_vault()
    return pair.here.files()


def no_room(device, name):
    """The disk is full while the next session applies the peer's changes."""
    def full(*_a, **_k):
        raise OSError(28, "No space left on device")

    device.during_next_sync(lambda: setattr(device.m.vaultio, name, full),
                            lambda: (device.m.skewer.task_queue.join(), delattr(device.m.vaultio, name)))


# ------------------------------------------------------------ a change that cannot be applied
def test_a_rename_or_delete_that_failed_is_not_marked_as_synced(pair):
    here, there = pair.here, pair.there
    there.add("/plan.txt"), there.add("/gone.txt")
    pair.sync()
    there.rename("/plan.txt", "/final.txt"), there.delete("/gone.txt")
    ledger, seen = {u: list(row) for u, row in here.m.ledger.ledger.items()}, here.last_seen
    no_room(here, "atomic_map_swap")
    pair.sync()
    assert here.files() == {"/plan.txt": "old", "/gone.txt": "old"}
    assert here.m.ledger.ledger == ledger and here.ledger_matches_vault()
    assert here.last_seen == seen and here.w.unfinished             # so it counts as failed, and is tried again
    here.m._load_state_from_disc()                                  # what a crash would have left
    assert here.ledger_matches_vault()

    pair.sync()
    assert both(pair) == {"/final.txt": "old"}
    assert not here.w.unfinished and here.last_seen > seen


@pytest.mark.parametrize("last", ["edit", "delete"])
def test_an_edit_survives_when_there_is_no_room_for_its_conflicted_copy(pair, last):
    here, there = pair.here, pair.there
    there.add("/a.txt")
    pair.sync()
    here.edit("/a.txt", "typed here")
    there.edit("/a.txt", "typed there")
    if last == "delete":
        there.delete("/a.txt")
    no_room(here, "append_cargo")
    pair.sync()
    assert here.files() == {"/a.txt": "typed here"}
    pair.sync(2)
    copy = {"/a (Conflicted Copy).txt": "typed here"}
    assert both(pair) == (copy if last == "delete" else {"/a.txt": "typed there", **copy})


def test_a_broken_connection_leaves_no_extra_conflicted_copies(pair):
    here, there = pair.here, pair.there
    there.add("/a.txt")
    pair.sync()
    here.edit("/a.txt", "typed here"), there.edit("/a.txt", "typed there")
    stream = here.w._sync_file_stream

    def cut(transport, chunks):
        transport.close_connection()
        yield from stream(transport, chunks)
    for _ in range(2):
        here.during_next_sync(lambda: setattr(here.w, "_sync_file_stream", cut),
                              lambda: setattr(here.w, "_sync_file_stream", stream))
        pair.sync()
        assert here.files() == {"/a.txt": "typed here"}
    pair.sync(2)
    assert both(pair) == {"/a.txt": "typed there", "/a (Conflicted Copy).txt": "typed here"}


# ------------------------------------------------------------ a change here while the sync is running
@pytest.mark.parametrize("theirs, ours, result", [
    ("rename", "edit", {"/a.txt": "typed here"}),
    ("rename", "rename", {"/ours.txt": "old"}),
    ("rename", "delete", {}),
    ("delete", "edit", {"/a.txt": "typed here"}),
    ("delete", "rename", {"/ours.txt": "old"}),
    ("delete", "delete", {}),
    ("edit", "rename", {"/ours.txt": "typed there"}),
    ("edit", "edit", {"/a.txt": "typed here", "/a (Conflicted Copy).txt": "typed there"}),
    ("edit", "delete", {"/a (Conflicted Copy).txt": "typed there"}),
])
def test_a_change_made_here_during_the_sync(pair, theirs, ours, result):
    """The later change wins, as the auditor decides it. Contents are never lost."""
    here, there = pair.here, pair.there

    def change(device, what, text, name):
        {"edit": lambda: device.edit("/a.txt", text), "rename": lambda: device.rename("/a.txt", name),
         "delete": lambda: device.delete("/a.txt")}[what]()
    there.add("/a.txt")
    pair.sync()
    change(there, theirs, "typed there", "/theirs.txt")
    here.during_next_sync(lambda: change(here, ours, "typed here", "/ours.txt"))
    pair.sync(3)
    assert both(pair) == result


@pytest.mark.parametrize("theirs, result", [
    ("rename", {"/theirs.txt": "typed here"}),
    ("delete", {"/a (Conflicted Copy).txt": "typed here"}),
    ("edit", {"/a.txt": "typed there", "/a (Conflicted Copy).txt": "typed here"}),
])
def test_the_same_when_the_clock_of_the_other_device_is_ahead(pair, theirs, result):
    """The peer's change counts as the later one, although it was made first."""
    here, there = pair.here, pair.there
    there.add("/a.txt")
    pair.sync()
    here.clock.now += 100_000
    {"edit": lambda: there.edit("/a.txt", "typed there"), "rename": lambda: there.rename("/a.txt", "/theirs.txt"),
     "delete": lambda: there.delete("/a.txt")}[theirs]()
    here.clock.now -= 100_000
    here.during_next_sync(lambda: here.edit("/a.txt", "typed here"))
    pair.sync(3)
    assert both(pair) == result


def test_a_file_made_local_only_during_the_sync_is_left_alone(pair):
    here, there = pair.here, pair.there
    there.add("/a.txt"), there.add("/b.txt")
    pair.sync()
    there.rename("/a.txt", "/x.txt"), there.delete("/b.txt")
    here.during_next_sync(lambda: [here.task(Op.LOCAL_SYNC_POLICY, uuid=here.find(path)[0], local_only=True)
                                   for path in ("/a.txt", "/b.txt")])
    pair.sync(2)
    assert here.files() == {"/a.txt": "old", "/b.txt": "old"} and here.ledger_matches_vault()


# ------------------------------------------------------------ names
def test_the_name_a_file_has_already_gets_no_number(pair):
    here, there = pair.here, pair.there
    there.add("/a.txt"), there.add("/b.txt")
    pair.sync()
    there.rename("/a.txt", "/x.txt"), there.rename("/x.txt", "/a.txt")              # renamed and back
    here.rename("/b.txt", "/same.txt"), there.rename("/b.txt", "/same.txt")         # both chose one name
    pair.sync(2)
    assert both(pair) == {"/a.txt": "old", "/same.txt": "old"}


def test_a_name_that_another_file_has_still_gets_one(pair):
    here, there = pair.here, pair.there
    there.add("/a.txt", "a")
    pair.sync()
    here.add("/b.txt", "b"), there.rename("/a.txt", "/b.txt")
    here.during_next_sync(lambda: None)
    pair.sync()
    assert sorted(here.files()) == ["/b (1).txt", "/b.txt"]
