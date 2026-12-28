"""The CLI's "Rotate Master Encryption Key" marks devices for wiping only once the key is rotated."""
import types

import pytest

from monolog import cli
from monolog.daemons import TaSkewer
from monolog.network.trusted_devices import TrustedDevicesDatabase

VAULT = b"v" * 32


@pytest.mark.parametrize("typed, choice, marked", [
    ("wrong-pass", "all", []), ("wrong-pass", "1", []),
    ("right-pass", "all", ["Laptop", "Tablet"]), ("right-pass", "2", ["Tablet"]), ("right-pass", "none", [])])
def test_a_wrong_password_marks_no_device(tmp_path, ledger_dir, monkeypatch, capsys, typed, choice, marked):
    peers = TrustedDevicesDatabase(str(tmp_path))
    peers.create_db()
    for n, name in enumerate(("Laptop", "Tablet")):
        peers.add_trusted_device(bytes([n]) * 32, VAULT, name, "pc", b"k" * 1952)
    order = [p["device_name"] for p in peers.get_vault_peers(VAULT)]

    def start(manager):                                      # no network
        if not getattr(manager, "skewer", None):
            manager.skewer = TaSkewer(manager)
            manager.worker = types.SimpleNamespace(vault_id=VAULT, peers=peers, stop=lambda: None)

    pick = str(order.index("Tablet") + 1) if choice == "2" else choice
    answers = iter([("option", "1"), ("filename", "v"), ("Master", "right-pass"), ("PIN", "1234"), ("Enter", ""),
                    ("option", "8"), ("Master", typed), ("PIN", "1234"), ("choice", pick), ("Enter", ""),
                    ("option", "4")])

    def answer(text=""):
        asked, said = next(answers)
        assert asked in text
        return said

    monkeypatch.chdir(tmp_path)
    monkeypatch.setattr(cli, "start_vault_services", start)
    monkeypatch.setattr(cli, "clear_screen", lambda: None)
    monkeypatch.setattr("builtins.input", answer)
    cli.run_cli()

    assert ("Master Key Rotated" in capsys.readouterr().out) is (typed == "right-pass")
    assert [name for n, name in enumerate(("Laptop", "Tablet"))
            if peers.check_if_compromised(bytes([n]) * 32)] == marked
