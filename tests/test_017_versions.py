"""0.1.7: a trusted device with an older MonoLog still syncs, and the user is told once.
No version sent (0.1.5 and older) counts as 0.1.0."""
import os
import types

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

import pytest

pytest.importorskip("PySide6.QtWidgets")

from monolog import PROTOCOL_VERSION                                             # noqa: E402
from monolog.gui import controller as C                                          # noqa: E402
from monolog.network import discovery                                            # noqa: E402
from monolog.network.discovery import (older_version, read_device_info, sync_problem,   # noqa: E402
                                       version_notice)

from test_016_network_version import finder, seen                                # noqa: E402,F401
from test_014_lifecycle import FIRST, SECOND                                     # noqa: E402


@pytest.fixture(autouse=True)
def this_is_0_1_10(monkeypatch):
    monkeypatch.setattr(discovery, "__version__", "0.1.10")


@pytest.mark.parametrize("theirs, shown", [
    ("", "0.1.5 or older"), ("0.1.0", "0.1.0"), ("0.1.9", "0.1.9"),              # 9 < 10, unlike as text
    ("0.1.10", ""), ("0.1.11", ""), ("0.2.0", ""), ("1.0.0", "")])
def test_only_an_older_version_is_mentioned(theirs, shown):
    data = {"protocol": PROTOCOL_VERSION, "version": theirs}
    assert older_version(data) == shown and sync_problem(data) == ""
    assert bool(version_notice(data)) == bool(shown) and shown in version_notice(data)


def test_another_protocol_is_a_problem_not_advice():
    data = {"protocol": PROTOCOL_VERSION + 1, "version": "0.1.0"}
    assert sync_problem(data) and older_version(data) == version_notice(data) == ""
    assert older_version({}) == older_version(None) == ""


def test_a_device_is_found_by_its_identity(finder):                              # noqa: F811
    seen(finder, {}, peer=SECOND)
    assert finder.older_version_of(SECOND) == "0.1.5 or older" and "Sync still works" in finder.notice_about(SECOND)
    assert finder.older_version_of(FIRST) == finder.notice_about(FIRST) == finder.problem_with(SECOND) == ""


@pytest.mark.parametrize("meta, expected", [
    ({"app_version": "1.0"}, (1, "")),                                           # what 0.1.0 to 0.1.6 send
    ({}, (1, "")), ({"app_version": "0.2.0", "protocol": 2}, (2, "0.2.0")),
    ({"app_version": "<b>9</b>", "protocol": "x"}, (1, "")), ({"app_version": None, "protocol": -3}, (1, "")),
    ({"app_version": ["0.1.7"], "protocol": True}, (1, ""))])
def test_the_pairing_message_is_read_with_care(meta, expected):
    info = read_device_info(meta)
    assert (info["protocol"], info["version"]) == expected


# ---- the message in the app -------------------------------------------------------------------------
class Dialog:
    shown = []

    def __init__(self, _parent, names):
        self.names, self.ticked = names, False
        self.dont_show = types.SimpleNamespace(isChecked=lambda: self.ticked)
        self.finished = types.SimpleNamespace(connect=lambda fn: setattr(self, "closed", fn))

    def open(self):
        Dialog.shown.append(self)


@pytest.fixture
def app(monkeypatch):
    """The parts of VaultController the warning uses; versions: {device: what it runs}."""
    Dialog.shown = []
    monkeypatch.setattr(C.dialogs, "OlderPeersDialog", Dialog)
    versions = {FIRST: "0.1.3", SECOND: ""}
    worker = types.SimpleNamespace(
        vault_id=b"v",
        peers=types.SimpleNamespace(get_vault_peers=lambda _v: [{"ml_dsa_hash": FIRST, "nickname": "Laptop"},
                                                                {"ml_dsa_hash": SECOND, "device_name": "PC"}]),
        discovery=types.SimpleNamespace(older_version_of=lambda h: versions[h]))
    saved = []
    gui = types.SimpleNamespace(w=None, _settings={"older_peers": {}}, _older_told={}, busy=False, saved=saved,
                                versions=versions, _worker=lambda: worker, _save_settings=lambda: saved.append(1))
    gui.dialog_open = lambda: gui.busy
    gui.look = lambda: C.VaultController._warn_older_peers(gui)
    return gui


def test_the_warning_comes_once_per_run(app):
    app.busy = True
    app.look()
    assert Dialog.shown == []                              # never on top of another dialog
    app.busy = False
    app.look(), app.look()
    assert [d.names for d in Dialog.shown] == [["Laptop (0.1.3)"]]
    Dialog.shown[0].closed(0)                              # closed without the tick
    app._older_told.clear()                                # the next start of the app
    app.look()
    assert len(Dialog.shown) == 2 and app.saved == []


def test_dont_show_again_holds_until_the_version_changes(app):
    app.look()
    Dialog.shown[0].ticked = True
    Dialog.shown[0].closed(0)
    assert app._settings["older_peers"] == {FIRST.hex(): "0.1.3"} and app.saved
    app._older_told.clear()
    app.look()
    assert len(Dialog.shown) == 1
    app.versions[FIRST] = "0.1.4"                          # updated, but still old
    app.look()
    assert Dialog.shown[1].names == ["Laptop (0.1.4)"]


def test_the_choice_survives_a_restart_and_a_damaged_setting(tmp_path, monkeypatch):
    monkeypatch.setenv("MONOLOG_SETTINGS_DIR", str(tmp_path))
    settings = C.load_settings()
    settings["older_peers"]["ab"] = "0.1.3"
    C.save_settings(settings)
    assert C.load_settings()["older_peers"] == {"ab": "0.1.3"}
    settings["older_peers"] = "junk"
    C.save_settings(settings)
    assert C.load_settings()["older_peers"] == {}
