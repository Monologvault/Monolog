"""0.1.6: every beacon says which MonoLog and which sync protocol it speaks, and two devices
with different protocols are never connected. No network: Zeroconf only hands over the records."""
import socket
import types

import pytest
from zeroconf import ServiceInfo

from monolog import PROTOCOL_VERSION, __version__
from monolog.crypto_core import hashing
from monolog.network import discovery
from monolog.network.discovery import SYNC_SERVICE, DesktopDiscover, sync_problem

from test_014_lifecycle import FIRST, SECOND, change, make_daemon, wait_until, worker   # noqa: F401

NEWER, OLDER = PROTOCOL_VERSION + 1, PROTOCOL_VERSION - 1


@pytest.fixture
def finder(monkeypatch):
    d = DesktopDiscover.__new__(DesktopDiscover)          # skip the real Zeroconf()
    d.discovered_vaults, d.my_port, d.mdns_safe_hash_str, d.device_name = {}, 1, "ab" * 32, "me"
    d.on_sync_peer = None
    monkeypatch.setattr(DesktopDiscover, "get_local_ipv4", staticmethod(lambda: "10.0.0.1"))
    return d


def seen(finder, properties, peer=FIRST):
    """What the finder makes of a beacon with these TXT fields, after a trip through DNS encoding."""
    sent = ServiceInfo(type_=SYNC_SERVICE, name=f"x.{SYNC_SERVICE}", addresses=[socket.inet_aton("10.0.0.2")],
                       port=5000, properties={b"ML-DSA-HASH": peer.hex().encode(), **properties})
    got = ServiceInfo(type_=SYNC_SERVICE, name=f"x.{SYNC_SERVICE}", addresses=sent.addresses, port=5000,
                      properties=sent.text)
    finder.add_service(types.SimpleNamespace(get_service_info=lambda *_a: got), SYNC_SERVICE, "x")
    return finder.discovered_vaults["x"]


def test_our_beacon_carries_the_version_and_the_protocol(finder):
    info = finder._create_service_info(SYNC_SERVICE)
    assert info.properties[b"PROTOCOL"] == str(PROTOCOL_VERSION).encode()
    assert info.properties[b"APP-VERSION"] == __version__.encode()
    data = seen(finder, {k: v for k, v in info.properties.items() if k != b"ML-DSA-HASH"})
    assert (data["protocol"], data["version"]) == (PROTOCOL_VERSION, __version__)
    assert sync_problem(data) == ""


def test_releases_that_send_no_version_are_protocol_1(finder):
    data = seen(finder, {})                                # 0.1.5 and older
    assert (data["protocol"], data["version"]) == (1, "")
    assert bool(sync_problem(data)) is (PROTOCOL_VERSION != 1)


def test_the_message_names_the_device_to_update(finder, monkeypatch):
    data = seen(finder, {b"PROTOCOL": str(NEWER).encode(), b"APP-VERSION": b"0.2.0"})
    assert "newer MonoLog 0.2.0" in sync_problem(data) and "on this device" in sync_problem(data)
    monkeypatch.setattr(discovery, "PROTOCOL_VERSION", 2)   # what 0.2.0 will say about us
    old = seen(finder, {b"PROTOCOL": b"1", b"APP-VERSION": b"0.1.6"})
    assert "older MonoLog 0.1.6" in sync_problem(old) and "on that device" in sync_problem(old)


@pytest.mark.parametrize("protocol, version", [
    (b"", b""), (b"x", b"<b>9</b>"), (b"-1", b"1.2.3; rm"), (b"0", b"9" * 80), (b"99999", b"1"), (b"\xff\xfe", b"\xff")])
def test_junk_in_a_beacon_is_ignored(finder, protocol, version):
    data = seen(finder, {b"PROTOCOL": protocol, b"APP-VERSION": version})
    assert (data["protocol"], data["version"]) == (1, "")


def test_problem_with_looks_a_device_up_by_its_identity(finder):
    seen(finder, {b"PROTOCOL": str(NEWER).encode()}, peer=SECOND)
    assert "newer MonoLog" in finder.problem_with(SECOND)
    assert finder.problem_with(FIRST) == ""                # not online


def test_auto_sync_never_contacts_another_protocol(worker, make_daemon):            # noqa: F811
    worker.peers.compromised.add(SECOND)
    for peer in (FIRST, SECOND):
        worker.discovery.online[peer.hex()] = {
            "ip": "10.0.0.2", "port": 1, "ML-DSA-HASH": hashing.hash_convert_str(peer), "mode": "SYNC",
            "protocol": NEWER, "version": "0.2.0"}
    daemon = make_daemon(appear_grace_seconds=0.1)
    daemon.start()
    for scans in (2, 3):                                   # it looked, twice, after a local change each time
        change(worker)
        assert wait_until(lambda: worker.discovery.scans >= scans)
    assert worker.dials == []

    for data in worker.discovery.online.values():          # both were updated: their beacons change
        data.update(protocol=PROTOCOL_VERSION, version=__version__)
        daemon._on_peer_seen("x", data)
    assert wait_until(lambda: set(worker.dials) == {FIRST, SECOND})
