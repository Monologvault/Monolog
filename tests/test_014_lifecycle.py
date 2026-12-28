"""0.1.4: pairing beacon withdrawal (L11), skewer shutdown drain and sync-daemon
start/stop (L6). No network and no real Zeroconf: the collaborators are fakes."""
import os
import threading
import time

import pytest

from monolog.daemons.skewer import TaSkewer
from monolog.daemons.sync_daemon import AutoSyncDaemon
from monolog.network.discovery import DesktopDiscover, PAIR_SERVICE, SYNC_SERVICE
from monolog.system import LocalOpcodes


# ---------------------------------------------------------------- L11 beacon
class FakeZeroconf:
    def __init__(self):
        self.registered = []

    def register_service(self, info):
        self.registered.append(info)

    def unregister_service(self, info):
        self.registered.remove(info)

    def close(self):
        pass


@pytest.fixture
def discovery(monkeypatch):
    d = DesktopDiscover.__new__(DesktopDiscover)   # skip the real Zeroconf()
    d.zc = FakeZeroconf()
    d.discovered_vaults, d.sync_info, d.pair_info, d.browser = {}, None, None, None
    d.my_port, d.mdns_safe_hash_str, d.device_name = 65432, "ab" * 16, "test-pc"
    monkeypatch.setattr(DesktopDiscover, "get_local_ipv4", staticmethod(lambda: "127.0.0.1"))
    monkeypatch.setattr("monolog.network.discovery.ServiceBrowser", lambda *a, **k: object())
    return d


def types(d):
    return sorted(info.type for info in d.zc.registered)


def test_stopping_pairing_withdraws_the_pairing_announcement(discovery):
    discovery.start_sync_beacon()
    discovery.stop_sync_beacon()
    discovery.start_pairing_beacon()
    assert types(discovery) == [PAIR_SERVICE]

    discovery.stop_pairing_beacon()
    assert types(discovery) == []
    assert discovery.pair_info is None

    discovery.start_sync_beacon()          # what disable_pairing_mode() does next
    assert types(discovery) == [SYNC_SERVICE]


def test_stopping_pairing_that_was_never_on_announces_nothing(discovery):
    discovery.start_sync_beacon()
    discovery.stop_pairing_beacon()
    assert types(discovery) == [SYNC_SERVICE]
    discovery.cleanup()                    # runs when the vault locks
    assert types(discovery) == []


def test_pairing_can_be_turned_on_again_after_it_was_stopped(discovery):
    discovery.start_pairing_beacon()
    discovery.stop_pairing_beacon()
    discovery.start_pairing_beacon()
    assert types(discovery) == [PAIR_SERVICE]


# ---------------------------------------------------------------- L6 skewer
class SlowVault:
    """Stands in for the VaultManager: each delete takes a while."""
    is_running = False                      # no file is open for editing

    def __init__(self, delay=0.05):
        self.done, self.delay = [], delay

    def delete_file(self, uuid, v_ts):
        time.sleep(self.delay)
        self.done.append(v_ts)


def test_stop_finishes_every_queued_task_then_refuses_new_ones():
    vault = SlowVault()
    skewer = TaSkewer(vault)
    for i in range(20):
        skewer.push(LocalOpcodes.LOCAL_DELETE, uuid=b"u" * 16, v_ts=i)

    skewer.stop()                          # returns only when the queue is empty

    assert vault.done == list(range(20))
    assert not skewer.worker_thread.is_alive()
    with pytest.raises(RuntimeError):
        skewer.push(LocalOpcodes.LOCAL_DELETE, uuid=b"u" * 16, v_ts=99)
    skewer.stop()                          # a second stop is harmless


def test_a_task_that_stops_the_skewer_does_not_wait_for_itself():
    class LocksItself(SlowVault):
        def delete_file(self, uuid, v_ts):
            super().delete_file(uuid, v_ts)
            if v_ts == 0:
                skewer.stop()              # e.g. a task that locks the vault

    vault = LocksItself(delay=0)
    skewer = TaSkewer(vault)
    skewer.push(LocalOpcodes.LOCAL_DELETE, uuid=b"u" * 16, v_ts=0)
    skewer.push(LocalOpcodes.LOCAL_DELETE, uuid=b"u" * 16, v_ts=1)
    skewer.worker_thread.join(timeout=5)

    assert not skewer.worker_thread.is_alive()
    assert vault.done == [0, 1]            # the task queued before the pill still ran


def test_a_failing_task_does_not_stop_the_drain():
    class Fails(SlowVault):
        def delete_file(self, uuid, v_ts):
            if v_ts == 1:
                raise ValueError("boom")
            super().delete_file(uuid, v_ts)

    vault = Fails(delay=0)
    skewer = TaSkewer(vault)
    for i in range(3):
        skewer.push(LocalOpcodes.LOCAL_DELETE, uuid=b"u" * 16, v_ts=i)
    skewer.stop()
    assert vault.done == [0, 2]


# ---------------------------------------------------------------- sync daemon
# Near-instant sync (0.1.4) and the two start/stop bugs of L6. The worker, the
# trust database and the network are fakes; the skewer is the real one.
from monolog.crypto_core import hashing                       # noqa: E402

FIRST = b"\xff" * 32      # higher than any identity hash: we dial it first
SECOND = b"\x00" * 32     # lower than ours: it dials first, we wait the grace


class FakeLedger:
    def __init__(self):
        self.rows = {}

    def get_unsynced_payload(self):
        return dict(self.rows)


class FakeManager:
    is_running = False                      # no file is open for editing

    def __init__(self):
        self.io_lock = threading.RLock()
        self.ledger = FakeLedger()
        self.local_only = set()
        self.skewer = None

    def local_only_uuids(self):
        return set(self.local_only)

    def delete_file(self, uuid, v_ts):            # stands in for a local change
        with self.io_lock:
            self.ledger.rows[uuid] = [v_ts, v_ts, True]


class FakePeers:
    def __init__(self):
        self.last_seen, self.compromised, self.paused = {}, set(), set()

    def check_if_compromised(self, peer):
        return peer in self.compromised

    def is_device_trusted(self, peer, vault_id):
        if peer in self.compromised:
            return None
        return {"is_paused": 1 if peer in self.paused else 0}

    def get_last_seen(self, peer, vault_id):
        return self.last_seen.get(peer)


class FakeDiscovery:
    def __init__(self):
        self.online, self.on_sync_peer, self.scans = {}, None, 0

    def scan_for_devices(self, scan_time_seconds=5, mode="SYNC"):
        assert scan_time_seconds == 0, "the daemon must not sleep in the scan"
        self.scans += 1
        return {name: dict(d) for name, d in self.online.items()}

    def appear(self, peer: bytes, port=5000):
        name = f"dev-{peer.hex()[:6]}"
        self.online[name] = {"ip": "10.0.0.2", "port": port,
                             "ML-DSA-HASH": hashing.hash_convert_str(peer), "mode": "SYNC"}
        if self.on_sync_peer:
            self.on_sync_peer(name, self.online[name])


class FakeWorker:
    def __init__(self):
        self.is_running = True
        self.sync_lock = threading.Lock()
        self.discovery = FakeDiscovery()
        self.peers = FakePeers()
        self.unfinished = set()
        self.vault_id = b"v" * 16
        self.my_pub_key = b"my public key"
        self.vault_manager = FakeManager()
        self.vault_manager.skewer = TaSkewer(self.vault_manager)
        self.dials, self.fail = [], set()

    def _route_outbound_connection(self, ip, port, peer):
        with self.sync_lock:
            self.dials.append(peer)
            time.sleep(0.02)
            if peer in self.fail:
                return "SYNC_OK"          # H5: a failed session still says OK
            self.peers.last_seen[peer] = int(time.time())
            return "SYNC_OK"


def scanner_threads():
    return [t for t in threading.enumerate() if t.name == "AutoSyncScanner" and t.is_alive()]


def wait_until(predicate, timeout=3.0):
    end = time.monotonic() + timeout
    while time.monotonic() < end:
        if predicate():
            return True
        time.sleep(0.01)
    return predicate()


@pytest.fixture
def worker():
    w = FakeWorker()
    yield w
    w.vault_manager.skewer.stop()


@pytest.fixture
def make_daemon(worker):
    made = []

    def make(**kw):
        kw.setdefault("quiet_seconds", 0.1)
        kw.setdefault("heartbeat_seconds", 30)
        kw.setdefault("appear_grace_seconds", 0.5)
        d = AutoSyncDaemon(worker, **kw)
        made.append(d)
        return d
    yield make
    for d in made:
        d.stop()
    wait_until(lambda: not scanner_threads())


def change(worker, n=1, opcode=LocalOpcodes.LOCAL_DELETE):
    for i in range(n):
        worker.vault_manager.skewer.push(opcode, uuid=os.urandom(16), v_ts=i)
    worker.vault_manager.skewer.task_queue.join()


def synced_once_with(worker, daemon, peer):
    """Peer online and synced once, so its fingerprint is recorded."""
    worker.discovery.appear(peer)
    assert wait_until(lambda: worker.dials.count(peer) == 1)
    worker.dials.clear()


# --- start / stop (L6)
def test_start_runs_one_scanner_thread(make_daemon):
    daemon = make_daemon()
    daemon.start()
    daemon.start()                         # a second start is ignored
    assert len(scanner_threads()) == 1


def test_stop_ends_the_loop_at_once(make_daemon):
    daemon = make_daemon(heartbeat_seconds=60)
    daemon.start()
    time.sleep(0.2)                        # the loop is in its 60 s wait
    daemon.stop()
    assert wait_until(lambda: not scanner_threads(), timeout=1.0)


def test_stop_then_start_leaves_exactly_one_loop(make_daemon):
    daemon = make_daemon()
    for _ in range(5):
        daemon.start()
        daemon.stop()
    daemon.start()
    assert wait_until(lambda: len(scanner_threads()) == 1)
    time.sleep(0.2)
    assert len(scanner_threads()) == 1
    assert daemon.is_running


def test_stop_unhooks_the_skewer_and_discovery(worker, make_daemon):
    daemon = make_daemon()
    daemon.start()
    daemon.stop()
    assert worker.vault_manager.skewer._listeners == []
    assert worker.discovery.on_sync_peer is None


# --- near-instant sync
def test_a_local_change_syncs_within_about_a_second(worker, make_daemon):
    daemon = make_daemon()
    daemon.start()
    synced_once_with(worker, daemon, FIRST)

    t0 = time.monotonic()
    change(worker)
    assert wait_until(lambda: worker.dials == [FIRST], timeout=2.0)
    assert time.monotonic() - t0 < 1.0     # quiet time 0.1 s here, 1 s in the app


def test_a_burst_of_changes_gives_one_sync(worker, make_daemon):
    daemon = make_daemon(quiet_seconds=0.3)
    daemon.start()
    synced_once_with(worker, daemon, FIRST)

    for _ in range(4):                     # e.g. a folder import, in pieces
        change(worker, n=5)
        time.sleep(0.1)
    assert wait_until(lambda: worker.dials == [FIRST])
    time.sleep(0.5)
    assert worker.dials == [FIRST]


def test_nothing_changed_means_no_connection(worker, make_daemon):
    daemon = make_daemon(heartbeat_seconds=0.2)
    daemon.start()
    synced_once_with(worker, daemon, FIRST)
    time.sleep(0.7)                        # three heartbeats
    assert worker.dials == []
    assert worker.discovery.scans >= 2     # it did look


def test_changes_applied_from_a_peer_do_not_trigger_a_sync(worker, make_daemon):
    daemon = make_daemon()
    daemon.start()
    synced_once_with(worker, daemon, FIRST)

    # NET_DEL and the session's own LOCAL_MARK_SYNC / LOCAL_FORK
    for op in (LocalOpcodes.NET_DEL, LocalOpcodes.LOCAL_MARK_SYNC, LocalOpcodes.LOCAL_FORK):
        daemon._on_task(op)
    time.sleep(0.4)
    assert worker.dials == []


def test_a_device_that_appears_is_synced_at_once_when_we_dial_first(worker, make_daemon):
    daemon = make_daemon(appear_grace_seconds=5)
    daemon.start()
    t0 = time.monotonic()
    worker.discovery.appear(FIRST)
    assert wait_until(lambda: worker.dials == [FIRST], timeout=1.0)
    assert time.monotonic() - t0 < 0.5


def test_when_the_other_device_dials_first_we_wait_the_grace(worker, make_daemon):
    daemon = make_daemon(appear_grace_seconds=0.6)
    daemon.start()
    t0 = time.monotonic()
    worker.discovery.appear(SECOND)
    assert wait_until(lambda: worker.dials == [SECOND], timeout=2.0)
    assert time.monotonic() - t0 >= 0.6


def test_devices_already_online_at_start_follow_the_same_rule(worker, make_daemon):
    worker.discovery.online["x"] = {"ip": "10.0.0.2", "port": 1,
                                    "ML-DSA-HASH": hashing.hash_convert_str(SECOND), "mode": "SYNC"}
    daemon = make_daemon(appear_grace_seconds=0.6)
    daemon.start()
    time.sleep(0.3)
    assert worker.dials == []              # inside the other device's grace
    assert wait_until(lambda: worker.dials == [SECOND], timeout=2.0)


def test_order_is_compromised_first_then_longest_waiting(worker, make_daemon):
    a, b, c = b"\xf1" * 32, b"\xf2" * 32, b"\xf3" * 32
    worker.peers.compromised.add(c)
    worker.peers.last_seen.update({a: 2_000, b: 1_000})   # b waited longer
    for p in (a, b, c):
        worker.discovery.online[p.hex()] = {"ip": "10.0.0.2", "port": 1,
                                            "ML-DSA-HASH": hashing.hash_convert_str(p), "mode": "SYNC"}
    daemon = make_daemon()
    daemon.start()
    assert wait_until(lambda: len(worker.dials) >= 3)
    assert worker.dials[:3] == [c, b, a]


def test_paused_devices_are_not_synced(worker, make_daemon):
    worker.peers.paused.add(FIRST)
    daemon = make_daemon()
    daemon.start()
    worker.discovery.appear(FIRST)
    change(worker)
    time.sleep(0.5)
    assert worker.dials == []


def test_a_failed_sync_backs_off_and_a_success_resets_it(worker, make_daemon):
    daemon = make_daemon()
    daemon.BACKOFF_FIRST = 0.3
    daemon.start()
    worker.fail.add(FIRST)
    worker.discovery.appear(FIRST)
    assert wait_until(lambda: len(worker.dials) == 1)
    time.sleep(0.15)
    assert len(worker.dials) == 1          # not hammered
    assert wait_until(lambda: len(worker.dials) == 2, timeout=1.0)   # retried after 0.3 s
    assert wait_until(lambda: daemon._backoff.get(FIRST, (0, 0))[1] == 0.6)   # and doubled

    worker.fail.clear()
    assert wait_until(lambda: len(worker.dials) == 3, timeout=2.0)
    assert wait_until(lambda: FIRST not in daemon._backoff)
    time.sleep(0.3)
    assert len(worker.dials) == 3          # synced: nothing more to do


def test_changes_that_could_not_be_applied_here_are_asked_for_again(worker, make_daemon):
    """The other device dialled, and thinks the sync went well. Nothing in our ledger changed."""
    daemon = make_daemon(heartbeat_seconds=0.3)
    daemon.start()
    synced_once_with(worker, daemon, FIRST)
    time.sleep(0.7)
    assert worker.dials == []
    worker.unfinished.add(FIRST)
    assert wait_until(lambda: worker.dials == [FIRST])


def test_a_device_that_leaves_is_forgotten_without_spinning(worker, make_daemon):
    daemon = make_daemon()
    daemon.BACKOFF_FIRST = 0.2
    daemon.start()
    worker.fail.add(FIRST)
    worker.discovery.appear(FIRST)
    assert wait_until(lambda: len(worker.dials) == 1)
    worker.discovery.online.clear()        # it went offline
    time.sleep(0.5)
    scans = worker.discovery.scans
    time.sleep(0.5)
    assert worker.discovery.scans - scans <= 1
    assert FIRST not in daemon._backoff and FIRST not in daemon._appeared


def test_a_change_during_the_session_keeps_the_peer_pending(worker, make_daemon):
    daemon = make_daemon()
    daemon.start()
    synced_once_with(worker, daemon, FIRST)
    real = worker._route_outbound_connection

    def edits_meanwhile(ip, port, peer):
        status = real(ip, port, peer)
        daemon._on_task(LocalOpcodes.LOCAL_RENAME)   # the user renamed a file mid-session
        return status
    worker._route_outbound_connection = edits_meanwhile
    change(worker)
    assert wait_until(lambda: len(worker.dials) >= 2, timeout=3.0)


# --- the ledger hash
def test_ledger_hash_is_computed_fresh_and_ignores_order(worker, make_daemon):
    daemon = make_daemon()
    rows = worker.vault_manager.ledger.rows
    rows.update({b"a" * 16: [1, 1, False], b"b" * 16: [2, 3, False]})
    h1 = daemon.ledger_hash()
    rows.clear()
    rows.update({b"b" * 16: [2, 3, False], b"a" * 16: [1, 1, False]})
    assert daemon.ledger_hash() == h1
    rows[b"a" * 16] = [1, 4, False]        # a rename
    assert daemon.ledger_hash() != h1


def test_ledger_hash_leaves_out_local_only_files(worker, make_daemon):
    daemon = make_daemon()
    rows = worker.vault_manager.ledger.rows
    rows[b"a" * 16] = [1, 1, False]
    h1 = daemon.ledger_hash()
    rows[b"p" * 16] = [5, 5, False]
    worker.vault_manager.local_only.add(b"p" * 16)
    assert daemon.ledger_hash() == h1


def test_retries_are_spread_so_two_busy_devices_stop_colliding(worker, make_daemon):
    daemon = make_daemon()
    peers = [bytes([0xf0, i]) + b"\xff" * 30 for i in range(8)]
    worker.fail.update(peers)
    waits = []
    for p in peers:
        t0 = time.monotonic()
        assert daemon._sync_with(p, "10.0.0.2", 1) is False
        retry_at, delay = daemon._backoff[p]
        assert delay == daemon.BACKOFF_FIRST
        waits.append(retry_at - t0)
    assert all(0.8 * daemon.BACKOFF_FIRST - 0.05 <= w <= 1.2 * daemon.BACKOFF_FIRST + 0.05 for w in waits)
    assert len({round(w, 3) for w in waits}) > 1
