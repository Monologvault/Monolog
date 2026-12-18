import os

from monolog.secure_erase import lock_memory, shred_file, unlock_memory, wipe


def test_wipe_bytearray():
    buf = bytearray(b"correct horse battery staple")
    wipe(buf)
    assert buf == bytearray(len(buf))


def test_wipe_owned_bytes_in_place():
    secret = "hunter2-hunter2".encode("utf-8")      # a fresh object, as in MfaKdf.derive
    view = id(secret)
    wipe(secret)
    assert id(secret) == view
    assert secret == bytes(len(secret))


def test_wipe_leaves_singletons_alone():
    one = b"a"
    wipe(one)
    wipe(b"")
    assert one == b"a" and b"a"[0] == 97


def test_wipe_rejects_str():
    import pytest
    with pytest.raises(TypeError):
        wipe("not bytes")


def test_lock_and_unlock_memory():
    key = bytearray(os.urandom(32))
    locked = lock_memory(key)            # may be refused by the OS; must never raise
    assert locked in (True, False)
    wipe(key)
    unlock_memory(key)
    assert key == bytearray(32)


def test_shred_file_zeroes_then_removes(tmp_path, monkeypatch):
    path = tmp_path / "ghost.txt"
    path.write_bytes(b"plaintext " * 300_000)          # ~3 MB, more than one chunk
    seen = {}
    real_remove = os.remove

    def spy(p):
        seen["name"] = os.path.basename(p)
        seen["size"] = os.path.getsize(p)
        real_remove(p)
    monkeypatch.setattr(os, "remove", spy)
    assert shred_file(str(path)) is True
    assert not path.exists()
    assert seen["size"] == 0                            # truncated before removal
    assert seen["name"] != "ghost.txt"                  # renamed before removal


def test_shred_missing_file():
    assert shred_file("does-not-exist.bin") is False
