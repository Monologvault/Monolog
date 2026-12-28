"""Auto-sync: syncs with trusted devices as soon as there is something to sync.

Until 0.1.3 this polled: every cycle waited 10 s, slept 5 s for mDNS, added
0.1-2.5 s of jitter, and skipped any peer synced in the last 20 s. A change
reached the other device after ~15 s or more.

From 0.1.4 it reacts to events instead (no wire-protocol change):

* **Local change.** The skewer tells the daemon after each task. Once the
  queue has been empty for ``quiet_seconds`` (so a folder import of 1,000
  files gives one sync, not 1,000), the daemon checks every online peer.
* **Peer appeared.** mDNS reports a trusted device's sync beacon.
* **Heartbeat** every ``heartbeat_seconds``, as a safety net.

Whether a peer needs a sync is decided by a *fresh* SHA-256 of our outgoing
ledger (computed at that moment, never stored on disk) compared with the hash
we had at our last successful sync with that peer. Nothing changed means no
connection at all, which also replaces the old 20 s ping-pong cooldown. The
hash never leaves this device.

Order: compromised devices first (the session tells them to wipe), then the
online peer that has waited longest since its last sync. A device whose beacon
announces another sync protocol is never contacted; the apps show which of the
two needs the update.
"""
import hashlib
import random
import threading
import time
import traceback

import msgpack

from monolog.crypto_core import hashing
from monolog.network import NetworkWorker
from monolog.network.discovery import sync_problem
from monolog.system import LocalOpcodes

# Parts of a sync session, not changes made on this device, so they do not
# trigger a sync: otherwise the daemon would dial a peer back in the middle of
# its session. (Since 0.1.7 the NET_* tasks do both themselves.)
_SESSION_OPCODES = {LocalOpcodes.LOCAL_FORK, LocalOpcodes.LOCAL_MARK_SYNC}
# Changes nothing a peer would want to know about.
_PRIVATE_OPCODES = {LocalOpcodes.LOCAL_STAMP}


def _is_local_change(opcode) -> bool:
    if not isinstance(opcode, (bytes, bytearray)):
        return False
    if opcode in _SESSION_OPCODES or opcode in _PRIVATE_OPCODES:
        return False
    return not opcode.startswith(b"Q2")          # Q2xxx = applied from a peer


class AutoSyncDaemon:
    BACKOFF_FIRST = 5.0       # seconds before retrying a peer that failed
    BACKOFF_MAX = 300.0

    def __init__(self, network_worker: NetworkWorker, quiet_seconds: float = 1.0,
                 heartbeat_seconds: float = 60.0, appear_grace_seconds: float = 15.0):
        self.worker = network_worker
        self.quiet_seconds = quiet_seconds
        self.heartbeat_seconds = heartbeat_seconds
        self.appear_grace_seconds = appear_grace_seconds

        self.is_running = False
        self.scanner_thread = None
        self._stop_event = None
        self._wake = threading.Event()
        self._state = threading.Lock()

        self._fingerprints = {}     # peer hash -> ledger hash at our last good sync with it
        self._appeared = {}         # peer hash -> monotonic time its beacon appeared
        self._backoff = {}          # peer hash -> (retry at, current delay)
        self._local_seq = 0         # local changes seen so far
        self._dirty = False         # a local change not yet looked at
        self._last_task = 0.0       # monotonic time of the last skewer task
        self._skewer = None

    # ------------------------------------------------------------------ control
    def start(self):
        """Starts ONE scanner thread. Each run gets its own stop event, so a
        loop from an earlier start() can never be revived by a later one: a
        quick stop() then start() leaves exactly one loop running."""
        if self.is_running:
            return
        self.is_running = True
        self._stop_event = threading.Event()

        self._skewer = getattr(getattr(self.worker, "vault_manager", None), "skewer", None)
        if self._skewer is not None:
            self._skewer.add_listener(self._on_task)
        discovery = self.worker.discovery
        discovery.on_sync_peer = self._on_peer_seen

        # Devices already on the network count as just appeared, so the
        # first round follows the same who-dials-first rule.
        now = time.monotonic()
        try:
            known = discovery.scan_for_devices(scan_time_seconds=0, mode="SYNC")
        except Exception:
            known = {}
        with self._state:
            for data in known.values():
                peer = self._peer_bytes(data)
                if peer:
                    self._appeared.setdefault(peer, now)

        self.scanner_thread = threading.Thread(
            target=self._daemon_loop,
            args=(self._stop_event,),
            daemon=True,
            name="AutoSyncScanner"
        )
        self.scanner_thread.start()

    def stop(self):
        """Ends the current loop at once, wherever it is waiting."""
        self.is_running = False
        if self._skewer is not None:
            self._skewer.remove_listener(self._on_task)
            self._skewer = None
        discovery = getattr(self.worker, "discovery", None)
        if discovery is not None and getattr(discovery, "on_sync_peer", None) == self._on_peer_seen:
            discovery.on_sync_peer = None
        if self._stop_event is not None:
            self._stop_event.set()
        self._wake.set()

    # ------------------------------------------------------------------ events
    def _on_task(self, opcode):
        """Skewer thread, after every task. Only records it."""
        with self._state:
            self._last_task = time.monotonic()
            if _is_local_change(opcode):
                self._local_seq += 1
                self._dirty = True
        self._wake.set()

    def _on_peer_seen(self, name, data):
        """Zeroconf thread, when a sync beacon appears or changes."""
        peer = self._peer_bytes(data)
        if not peer:
            return
        with self._state:
            self._appeared[peer] = time.monotonic()
        self._wake.set()

    # ------------------------------------------------------------------ loop
    def _daemon_loop(self, stop_event: threading.Event):
        next_heartbeat = 0.0                     # first round straight away
        last_round = -1.0
        while not stop_event.is_set() and self.worker.is_running:
            now = time.monotonic()
            due, upcoming = self._triggers(now, last_round)
            if self._dirty and self._last_task + self.quiet_seconds > now:
                timeout = self._last_task + self.quiet_seconds - now
            elif due or self._dirty or now >= next_heartbeat:
                timeout = 0.25
            else:
                timeout = min([next_heartbeat - now] + upcoming)
            self._wake.wait(max(0.05, timeout))
            self._wake.clear()
            if stop_event.is_set() or not self.worker.is_running:
                break

            now = time.monotonic()
            due, _ = self._triggers(now, last_round)
            heartbeat = now >= next_heartbeat
            if not (heartbeat or due or self._dirty):
                continue
            # Busy (a task queued, not yet quiet, or a session running):
            # look again shortly; nothing is lost, the trigger stays due.
            if not self._settled(now) or self.worker.sync_lock.locked():
                continue

            last_round = now
            if heartbeat:
                next_heartbeat = now + self.heartbeat_seconds
            try:
                self._sync_round(stop_event)
            except Exception:
                traceback.print_exc()

    def _triggers(self, now: float, last_round: float):
        """(any trigger due since the last round, seconds until the others).

        A trigger is a moment something should be looked at: a peer's
        backoff ending, or a peer that appeared becoming ours to dial (at
        once if we dial first, else after the grace period). A trigger that
        fell before the last round has been handled, so nothing spins."""
        with self._state:
            times = [r for r, _ in self._backoff.values()]
            for peer, t in self._appeared.items():
                times.append(t if self._dials_first(peer) else t + self.appear_grace_seconds)
        due = any(last_round < t <= now for t in times)
        return due, [t - now for t in times if t > now]

    def _settled(self, now: float) -> bool:
        """The skewer has nothing queued and has been quiet for a moment."""
        skewer = self._skewer
        if skewer is not None and skewer.task_queue.unfinished_tasks:
            return False
        with self._state:
            return now - self._last_task >= self.quiet_seconds

    # ------------------------------------------------------------------ round
    def _sync_round(self, stop_event: threading.Event):
        with self._state:
            self._dirty = False
        peers = self.worker.discovery.scan_for_devices(scan_time_seconds=0, mode="SYNC")
        online = {}
        for data in peers.values():
            peer = self._peer_bytes(data)
            if peer:
                online[peer] = data
        with self._state:                         # forget devices that left
            for table in (self._appeared, self._backoff):
                for peer in [p for p in table if p not in online]:
                    del table[peer]
        if not online:
            return
        current = self.ledger_hash()
        now = time.monotonic()

        candidates = []
        for peer, data in online.items():
            ip, port = data["ip"], data["port"]
            with self._state:
                retry_at = self._backoff.get(peer, (0.0, 0.0))[0]
                appeared_at = self._appeared.get(peer)
            if retry_at > now:
                continue

            if sync_problem(data):                 # they could not understand each other
                with self._state:
                    self._appeared.pop(peer, None)
                    self._backoff.pop(peer, None)
                continue

            if self.worker.peers.check_if_compromised(peer):
                candidates.append((-1, random.random(), peer, ip, port))
                continue

            trust_info = self.worker.peers.is_device_trusted(peer, self.worker.vault_id)
            if not trust_info or trust_info.get("is_paused") == 1:
                with self._state:
                    self._appeared.pop(peer, None)
                    self._backoff.pop(peer, None)
                continue

            # Both devices see each other appear at the same moment. The one
            # with the lower identity hash dials; the other gives it time,
            # so they do not open two sessions with each other at once.
            if appeared_at is not None and not self._dials_first(peer) \
                    and now < appeared_at + self.appear_grace_seconds:
                continue

            with self._state:
                changed = self._fingerprints.get(peer) != current or peer in self.worker.unfinished
            if not changed and appeared_at is None:
                continue
            last_seen = self.worker.peers.get_last_seen(peer, self.worker.vault_id) or 0
            candidates.append((last_seen, random.random(), peer, ip, port))

        candidates.sort()                         # compromised, then longest waiting
        for _, _, peer, ip, port in candidates:
            if stop_event.is_set() or self.worker.sync_lock.locked():
                return
            self._sync_with(peer, ip, port)

    def _sync_with(self, peer: bytes, ip: str, port: int) -> bool:
        with self._state:
            seq_before = self._local_seq
        started = int(time.time())
        status = self.worker._route_outbound_connection(ip, port, peer)

        # The worker returns "SYNC_OK" even when the session failed inside
        # (H5): only a session that ran to its end updates last_seen. This is
        # the same check the desktop app makes (gui/controller.connect_peer).
        last_seen = self.worker.peers.get_last_seen(peer, self.worker.vault_id) or 0
        ok = status == "SYNC_OK" and last_seen >= started

        with self._state:
            if ok:
                # (A peer that appeared stays marked until a sync succeeds,
                # so a failed one is retried when its backoff ends.)
                self._appeared.pop(peer, None)
                self._backoff.pop(peer, None)
                # A change made on this device during the session may not
                # have been sent: then keep the peer pending.
                changed_meanwhile = self._local_seq != seq_before
            else:
                _, delay = self._backoff.get(peer, (0.0, 0.0))
                delay = min(self.BACKOFF_MAX, delay * 2 if delay else self.BACKOFF_FIRST)
                # Spread the retry (80-120 %): two devices that dialled each
                # other at the same moment are each refused as busy, and with
                # equal delays they would keep colliding.
                self._backoff[peer] = (time.monotonic() + delay * random.uniform(0.8, 1.2), delay)
        if ok:
            fingerprint = None if changed_meanwhile else self.ledger_hash()
            with self._state:
                self._fingerprints[peer] = fingerprint
        return ok

    # ------------------------------------------------------------------ helpers
    def ledger_hash(self) -> bytes:
        """SHA-256 of the ledger exactly as it would be sent to a peer (files
        marked local only left out), computed now. Sorted by UUID, so equal
        contents always give the same hash."""
        manager = self.worker.vault_manager
        with manager.io_lock:
            ledger = getattr(manager, "ledger", None)
            payload = ledger.get_unsynced_payload() if ledger is not None else {}
            local_only = manager.local_only_uuids() if hasattr(manager, "local_only_uuids") else set()
        rows = sorted((u, list(s)) for u, s in payload.items() if u not in local_only)
        return hashlib.sha256(msgpack.packb(rows, use_bin_type=True)).digest()

    def _dials_first(self, peer: bytes) -> bool:
        if getattr(self, "_my_hash", None) is None:
            mine = getattr(self.worker, "my_pub_key", None)
            self._my_hash = hashing.hash_key(mine) if mine else b""
        return self._my_hash < peer

    @staticmethod
    def _peer_bytes(data: dict):
        raw = (data or {}).get("ML-DSA-HASH", "")
        if not raw:
            return None
        try:
            return hashing.hash_convert_bytes(raw)
        except ValueError:
            return None
