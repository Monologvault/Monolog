"""0.1.7: DEVC_ID, the message two devices exchange while pairing, says which MonoLog sent it,
and a device with another sync protocol is refused before any PIN. Real sockets, no Zeroconf."""
import socket
import threading

import pytest

from monolog import PROTOCOL_VERSION, __version__
from monolog.crypto_core import hashing
from monolog.crypto_core.pqc import MLDSA
from monolog.network import discovery, network_worker as nw
from monolog.network.networktrans import SecureNetworkTransport


def device(name):
    w = nw.NetworkWorker.__new__(nw.NetworkWorker)
    w.my_identity = MLDSA()
    w.my_pub_key = bytes(w.my_identity.generate_key("pub"))
    w.local_name, w.local_type, w.pins = name, "PC", []
    w.vault_manager = type("Vault", (), {"dek": bytearray(32), "ledger": None, "skewer": None, "vaultdb": None})()
    w.vault_manager.vaultdb = type("Db", (), {"get_active_files": lambda s: []})()
    w._resolve_name_collision = lambda n: n
    w.ui_request_pin_cb = lambda n: w.pins.append(n) or "000000x"        # always wrong: the pairing ends there
    w.ui_display_pin_cb = lambda n, _p: w.pins.append(n)
    return w


def test_the_message_names_this_version():
    info = device("me")._device_info()
    assert info["app_version"] == __version__ and info["protocol"] == PROTOCOL_VERSION
    assert info["device_name"] == "me" and info["device_type"] == "PC" and info["vault_proof"]


@pytest.mark.parametrize("server_sends, client_sends, meets", [
    ({}, {}, True),
    ({"app_version": "1.0", "protocol": None}, {}, True),                  # 0.1.6 or older
    ({}, {"app_version": "1.0", "protocol": None}, True),
    ({"protocol": PROTOCOL_VERSION + 1}, {}, False),
    ({}, {"protocol": PROTOCOL_VERSION + 1}, False)])
def test_another_protocol_never_gets_to_the_pin(server_sends, client_sends, meets, capsys):
    server, client = device("server"), device("client")
    for w, sends in ((server, server_sends), (client, client_sends)):
        def info(_w=w, _sends=sends, _real=w._device_info, **extra):
            both = {**_real(**extra), **_sends}
            return {k: v for k, v in both.items() if v is not None}
        w._device_info = info
    a, b = socket.socketpair()
    ends = SecureNetworkTransport(sock=a), SecureNetworkTransport(sock=b)

    def serve():
        server._execute_pairing_server(ends[0], hashing.hash_key(client.my_pub_key))
        ends[0].close_connection()
    t = threading.Thread(target=serve, daemon=True)
    t.start()
    client._execute_pairing_client(ends[1], hashing.hash_key(server.my_pub_key))
    ends[1].close_connection()
    t.join(20)
    assert bool(client.pins) is meets                       # the device that would show the PIN
    if client_sends.get("protocol"):
        assert server.pins == []                            # the server knows before it asks for one
    if not meets:
        assert "can't sync with this one" in capsys.readouterr().out


def test_the_problem_text_is_the_one_the_beacon_check_uses():
    assert nw.sync_problem is discovery.sync_problem
