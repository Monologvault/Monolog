"""0.1.7: cloning back a vault that this device had before, and from a device that needs a while."""
import json
import os
import types

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

import pytest

pytest.importorskip("PySide6.QtWidgets")

from monolog.crypto_core import MLKEM, hashing                               # noqa: E402
from monolog.gui import controller as C                                      # noqa: E402
from monolog.network import network_worker as nw                             # noqa: E402
from monolog.system import Opcodes                                           # noqa: E402

PEER = {"name": "Laptop", "ip": "10.0.0.2", "port": 1, "hash": b"\x01" * 32}


class Line:
    """The other device, up to the moment it starts to copy its vault. Then it hangs up."""
    def __init__(self, key):
        self.answers = [(Opcodes.DSA_PUB, key), (Opcodes.DEVC_ID, json.dumps({"device_name": "Laptop"}).encode()),
                        (Opcodes.AUTH_PASS, b"")]
        self.waits, self.kem = [], None

    def send_message(self, opcode, data=b""):
        if opcode == Opcodes.KEM_PUB:
            self.answers.append((Opcodes.KEM_CIPH, MLKEM().encapsulate(data)[0]))

    def receive_message(self, timeout=5.0):
        self.waits.append(timeout)
        return self.answers.pop(0) if self.answers else (Opcodes.BYE_FORCE, b"")

    def close_connection(self):
        pass


def test_a_clone_waits_while_the_other_device_copies_its_vault(monkeypatch):
    worker = nw.NetworkWorker.__new__(nw.NetworkWorker)
    worker.my_pub_key, worker.vault_manager, worker.local_name, worker.local_type = b"me", None, "me", "PC"
    monkeypatch.setattr(worker, "_resolve_name_collision", lambda name: name, raising=False)
    monkeypatch.setattr(worker, "_display_pin", lambda *_a: None, raising=False)
    key = b"their public key"
    line = Line(key)
    worker._execute_pairing_client(line, hashing.hash_key(key))
    assert len(line.waits) == 5                            # it got as far as the wait for the ledger
    assert line.waits[-1] == nw.CLONE_PREPARE_SECONDS >= 600


def clone_with(results):
    """What the clone dialog does when the connection attempts end with these statuses."""
    seen = {"attempts": 0, "failed": None, "finished": False}
    dialog = types.SimpleNamespace(set_busy=lambda _t: None, fail=lambda text: seen.update(failed=text))
    temp = types.SimpleNamespace(dek=None)
    gui = types.SimpleNamespace(_clone={"dialog": dialog, "manager": temp, "worker": object(), "busy": False},
                                _close_pin_dialog=lambda: None, bridge=None)

    def run(fn, *_args, on_done, on_error):
        if fn is C.finish_clone:
            seen["finished"] = True
            return
        status = results[seen["attempts"]]
        seen["attempts"] += 1
        if status == "PAIRED_OK":
            temp.dek = b"k"
        on_done((status, 0.1))
    gui.run = run
    C.VaultController._clone_connect(gui, PEER)
    return seen


def test_an_old_entry_on_the_other_device_does_not_end_the_clone():
    assert clone_with(["UNPAIRED_BY_PEER", "PAIRED_OK"]) == {"attempts": 2, "failed": None, "finished": True}


def test_it_tries_again_only_once():
    seen = clone_with(["UNPAIRED_BY_PEER", "UNPAIRED_BY_PEER"])
    assert seen["attempts"] == 2 and "trusted list" in seen["failed"]


@pytest.mark.parametrize("status, says", [(None, "Laptop did not accept"), ("PAIR_FAILED", "PIN was wrong"),
                                          ("BUSY", "already running")])
def test_a_failure_says_what_happened_and_where_the_details_are(status, says):
    seen = clone_with([status])
    assert seen["attempts"] == 1 and says in seen["failed"] and "console" not in seen["failed"]
