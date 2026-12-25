"""purge_local_data (run by the uninstaller) keeps vaults and ledgers and removes everything else."""
import json
import sys
import tempfile
import types


def test_purge_keeps_vaults_and_ledgers(tmp_path, monkeypatch):
    tmp = tmp_path / "tmp"
    tmp.mkdir()
    monkeypatch.setattr(tempfile, "tempdir", str(tmp))          # never touch the real temp folder
    settings = tmp_path / "AppData" / "MonoLog"
    monkeypatch.setenv("MONOLOG_SETTINGS_DIR", str(settings))    # nor the real settings file
    purged = []

    class PrivateKeyManager:                                     # never touch the real credential store
        def purge_identity(self):
            purged.append(1)
            return True
    fake = types.ModuleType("monolog.system.keyring_pass")
    fake.PrivateKeyManager = PrivateKeyManager
    monkeypatch.setitem(sys.modules, "monolog.system.keyring_pass", fake)
    from monolog.cleanup import purge_local_data

    root = tmp_path / "MonoLog"
    vaults = root / "Vaults"
    elsewhere = tmp_path / "D" / "Mine.scaf"

    def touch(p, data=b"x"):
        p.parent.mkdir(parents=True, exist_ok=True)
        p.write_bytes(data)

    keep = [vaults / "A.scaf", vaults / "A.enc", vaults / "A.scaf.ahs", elsewhere]
    gone = [root / "monolog.log", vaults / "A.scaf.lock", vaults / "A.scaf.als.restored",
            tmp / "known_devices.db", tmp / "sv_node_2" / "known_devices.db",
            tmp / "monolog_ghost_abc" / "secret.txt", elsewhere.with_name("Mine.scaf.lock"),
            elsewhere.with_name("Mine.scaf.ams.restored"), vaults / ".monolog_home.json",
            settings / "settings.json"]
    for p in keep + gone:
        touch(p)
    (vaults / ".monolog_home.json").write_text(json.dumps({"known": [str(elsewhere)]}))
    unrelated = tmp / "someone_elses.txt"
    touch(unrelated)

    purge_local_data(str(root))

    assert [p for p in keep if not p.exists()] == []
    assert [p for p in gone if p.exists()] == []
    assert purged == [1]
    assert unrelated.exists()


def test_uninstalling_without_purging_keeps_the_device_paired(tmp_path, monkeypatch):
    """--purge-temp-data: decrypted leftovers and a downloaded installer go, nothing else."""
    tmp, settings = tmp_path / "tmp", tmp_path / "AppData" / "MonoLog"
    monkeypatch.setattr(tempfile, "tempdir", str(tmp))
    monkeypatch.setenv("MONOLOG_SETTINGS_DIR", str(settings))
    monkeypatch.setitem(sys.modules, "monolog.system.keyring_pass", None)     # importing it would fail
    from monolog.cleanup import purge_temp_data

    keep = [tmp / "known_devices.db", settings / "settings.json", settings / "Ledgers" / "a.enc",
            tmp / "sv_node_2" / "known_devices.db"]
    gone = [tmp / "monolog_ghost_abc" / "secret.txt", settings / "Updates" / "MonoLog-Setup-9.exe"]
    for p in keep + gone:
        p.parent.mkdir(parents=True, exist_ok=True)
        p.write_bytes(b"x")
    purge_temp_data()
    assert [p for p in keep if not p.exists()] == [] and [p for p in gone if p.exists()] == []
