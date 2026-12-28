"""0.1.6: the opt-in update check. A real HTTPS server on this computer, a real ML-DSA-65
signature, and a small file standing in for the installer. Nothing leaves the computer."""
import base64
import datetime
import hashlib
import http.server
import importlib.util
import ipaddress
import json
import os
import shlex
import shutil
import ssl
import subprocess
import sys
import threading

import pytest

from monolog import PROTOCOL_VERSION, __version__, updates
from monolog.crypto_core.pqc import MLDSA

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
INSTALLER = os.urandom(700_000)
NEXT = "99.0.0"


@pytest.fixture(scope="module")
def key():
    k = MLDSA()
    return k.generate_key("pub"), k.generate_key("pvt")


@pytest.fixture(scope="module")
def certificate(tmp_path_factory):
    from cryptography import x509
    from cryptography.hazmat.primitives import hashes, serialization
    from cryptography.hazmat.primitives.asymmetric import ec
    private = ec.generate_private_key(ec.SECP256R1())
    name = x509.Name([x509.NameAttribute(x509.NameOID.COMMON_NAME, "test")])
    now = datetime.datetime.now(datetime.timezone.utc)
    cert = (x509.CertificateBuilder().subject_name(name).issuer_name(name).public_key(private.public_key())
            .serial_number(1).not_valid_before(now - datetime.timedelta(days=1))
            .not_valid_after(now + datetime.timedelta(days=1))
            .add_extension(x509.SubjectAlternativeName([x509.IPAddress(ipaddress.ip_address("127.0.0.1"))]), False)
            .add_extension(x509.BasicConstraints(ca=True, path_length=None), True)
            .sign(private, hashes.SHA256()))
    path = tmp_path_factory.mktemp("tls") / "test.pem"
    path.write_bytes(private.private_bytes(serialization.Encoding.PEM, serialization.PrivateFormat.PKCS8,
                                           serialization.NoEncryption()) + cert.public_bytes(serialization.Encoding.PEM))
    return str(path)


@pytest.fixture
def site(key, certificate, monkeypatch):
    """A website: site.files[path] = bytes, or an int / (int, headers) to answer something else."""
    class Handler(http.server.BaseHTTPRequestHandler):
        def do_GET(self):
            self.server.requests.append((self.path, dict(self.headers)))
            answer = self.server.files.get(self.path, 404)
            code, headers = answer if isinstance(answer, tuple) else (answer, {}) if isinstance(answer, int) \
                else (200, {"Content-Length": str(len(answer))})
            self.send_response(code)
            for k, v in headers.items():
                self.send_header(k, v)
            self.end_headers()
            if isinstance(answer, bytes):
                self.wfile.write(answer)

        def log_message(self, *_a):
            pass

    server = http.server.ThreadingHTTPServer(("127.0.0.1", 0), Handler)
    context = ssl.SSLContext(ssl.PROTOCOL_TLS_SERVER)
    context.load_cert_chain(certificate)
    server.socket = context.wrap_socket(server.socket, server_side=True)
    server.handle_error = lambda *_a: None          # clients that hang up on purpose
    server.files, server.requests = {}, []
    server.url = f"https://127.0.0.1:{server.server_address[1]}"
    threading.Thread(target=server.serve_forever, daemon=True).start()
    monkeypatch.setenv("SSL_CERT_FILE", certificate)
    monkeypatch.setattr(updates, "MANIFEST_URL", server.url + "/latest.json")
    monkeypatch.setattr(updates, "SIGNATURE_URL", server.url + "/latest.json.sig")
    monkeypatch.setattr(updates.release_key, "PUBLIC_KEY", base64.b64encode(key[0]).decode())
    yield server
    server.shutdown()
    server.server_close()


def manifest(url="https://127.0.0.1/x.exe", **changes) -> bytes:
    data = {"product": "MonoLog", "version": NEXT, "channel": "Alpha", "protocol": PROTOCOL_VERSION,
            "summary": "Fixes.", "notes_url": "https://monologvault.org/releases/99.0.0/",
            "files": {updates.SYSTEM: {"name": "Setup-99.exe", "url": url, "size": len(INSTALLER),
                                       "sha256": hashlib.sha256(INSTALLER).hexdigest()}}}
    data.update(changes)
    return json.dumps(data).encode()


def signature(content: bytes, key, context=updates.CONTEXT) -> bytes:
    return base64.b64encode(MLDSA(key[1]).sign(context + content)) + b"\n"


@pytest.fixture
def release(site, key):
    content = manifest(site.url + "/Setup-99.exe")
    site.files.update({"/latest.json": content, "/latest.json.sig": signature(content, key),
                       "/Setup-99.exe": INSTALLER})
    return updates.check()


# ---- checking ---------------------------------------------------------------------------------------
def test_a_signed_release_is_offered(release, site):
    assert (release.version, release.label, release.is_newer) == (NEXT, "99.0.0 (Alpha)", True)
    assert release.file_size == len(INSTALLER) and not release.breaks_sync
    sent = json.dumps(site.requests)
    assert __version__ not in sent and "User-Agent\": \"MonoLog\"" in sent      # says nothing about this version


def test_the_version_in_use_or_an_older_one_is_not_newer(key):
    for version in (__version__, "0.1.0"):
        content = manifest(version=version)
        assert not updates.read_manifest(content, signature(content, key), key[0]).is_newer
    assert updates.version_tuple("0.1.10") > updates.version_tuple("0.1.9")


def test_another_protocol_is_announced(key):
    content = manifest(protocol=PROTOCOL_VERSION + 1)
    assert updates.read_manifest(content, signature(content, key), key[0]).breaks_sync


def test_anything_not_signed_by_the_release_key_is_refused(key):
    content, other = manifest(), MLDSA()
    other = (other.generate_key("pub"), other.generate_key("pvt"))
    good = signature(content, key)
    flipped = bytearray(base64.b64decode(good))
    flipped[100] ^= 1
    for data, sig in ((content + b" ", good), (content.replace(b"99.0.0", b"99.0.1"), good),
                      (content, signature(content, other)), (content, signature(content, key, context=b"")),
                      (content, base64.b64encode(bytes(flipped))), (content, b""), (content, b"junk!"),
                      (b"", good)):
        with pytest.raises(updates.UpdateError, match="not signed"):
            updates.read_manifest(data, sig, key[0])


@pytest.mark.parametrize("changes", [
    {"product": "Other"}, {"version": "1.0"}, {"version": "../../x"}, {"version": 5}, {"protocol": "x"},
    {"notes_url": "http://monologvault.org/"}, {"notes_url": "file:///c:/x"},
    {"files": {updates.SYSTEM: {"name": "..\\evil.exe", "url": "https://x/y", "size": 5, "sha256": "0" * 64}}},
    {"files": {updates.SYSTEM: {"name": "a.exe", "url": "http://x/y", "size": 5, "sha256": "0" * 64}}},
    {"files": {updates.SYSTEM: {"name": "a.exe", "url": "https://x/y", "size": 0, "sha256": "0" * 64}}},
    {"files": {updates.SYSTEM: {"name": "a.exe", "url": "https://x/y", "size": 5, "sha256": "zz"}}},
    {"files": []}])
def test_even_signed_values_are_checked(key, changes):
    content = manifest(**changes)
    with pytest.raises(updates.UpdateError, match="can't be read"):
        updates.read_manifest(content, signature(content, key), key[0])


def test_no_installer_for_this_system(key):
    content = manifest(files={"another system": {}})
    update = updates.read_manifest(content, signature(content, key), key[0])
    assert update.is_newer and not update.file_url
    with pytest.raises(updates.UpdateError, match="download page"):
        updates.download(update)


def test_oversized_answers_and_unencrypted_redirects_are_refused(site):
    site.files["/latest.json"] = b"x" * (updates._MAX_MANIFEST + 1)
    with pytest.raises(updates.UpdateError, match="larger"):
        updates.check()
    site.files["/latest.json"] = (302, {"Location": "http://127.0.0.1/latest.json", "Content-Length": "0"})
    with pytest.raises(updates.UpdateError, match="without encryption"):
        updates.check()


def test_a_server_without_a_trusted_certificate_is_refused(site, monkeypatch):
    monkeypatch.delenv("SSL_CERT_FILE")
    with pytest.raises(OSError, match="CERTIFICATE_VERIFY_FAILED"):
        updates.check()
    assert site.requests == []


def test_a_build_without_a_key_never_connects(site, monkeypatch):
    monkeypatch.setattr(updates.release_key, "PUBLIC_KEY", "")
    assert not updates.available()
    with pytest.raises(updates.UpdateError, match="no release key"):
        updates.check()
    assert site.requests == []


def test_one_check_a_day():
    day = updates.CHECK_EVERY_SECONDS
    assert updates.is_due(0, 1e9) and updates.is_due(1e9 - day, 1e9) and not updates.is_due(1e9 - day + 60, 1e9)
    assert updates.is_due(2e9, 1e9)                        # the clock was set back


# ---- downloading and installing ---------------------------------------------------------------------
def test_download_keeps_only_a_file_that_matches(release, site):
    seen = []
    path = updates.download(release, lambda done, total: seen.append((done, total)))
    with open(path, "rb") as f:
        assert f.read() == INSTALLER
    assert seen[-1] == (len(INSTALLER), len(INSTALLER)) and os.listdir(updates.downloads_dir()) == ["Setup-99.exe"]

    for bad in (INSTALLER[:-1], INSTALLER + b"x", INSTALLER[:-1] + bytes([INSTALLER[-1] ^ 1]), 404):
        site.files["/Setup-99.exe"] = bad
        with pytest.raises((updates.UpdateError, OSError)):
            updates.download(release)
        assert not os.path.exists(updates.downloads_dir())


def test_cancel_leaves_nothing(release):
    with pytest.raises(updates.UpdateError, match="cancelled"):
        updates.download(release, cancelled=lambda: True)
    assert not os.path.exists(updates.downloads_dir())


def test_the_installer_is_checked_again_before_it_starts(release, monkeypatch):
    started = []
    monkeypatch.setattr(updates.subprocess, "Popen", lambda args, **kw: started.append((args, kw)))
    monkeypatch.setenv("_PYI_APPLICATION_HOME_DIR", "x")
    path = updates.download(release)
    updates.start_installer(release, path)
    (args, kw), = started
    assert args == [path, "/UPGRADE=1"] and not any(k.startswith("_PYI") for k in kw["env"])

    with open(path, "r+b") as f:                           # swapped after the download
        f.write(b"evil")
    with pytest.raises(updates.UpdateError, match="changed"):
        updates.start_installer(release, path)
    assert len(started) == 1 and not os.path.exists(path)


def test_only_an_installed_copy_can_be_updated_in_place(tmp_path, monkeypatch):
    assert not updates.can_install()                       # a source checkout
    monkeypatch.setattr(sys, "frozen", True, raising=False)
    monkeypatch.setattr(sys, "platform", "win32")
    monkeypatch.setattr(sys, "executable", str(tmp_path / "MonoLog.exe"))
    assert not updates.can_install()                       # the portable zip
    (tmp_path / "unins000.exe").write_bytes(b"")
    assert updates.can_install()


# ---- the release tool -------------------------------------------------------------------------------
@pytest.fixture
def tool(tmp_path, monkeypatch):
    spec = importlib.util.spec_from_file_location("release_tool", os.path.join(ROOT, "packaging", "release.py"))
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    monkeypatch.setitem(module.KDF, "memory_kib", 1024)    # fast
    monkeypatch.setattr(module, "KEY_MODULE", str(tmp_path / "release_key.py"))
    monkeypatch.setattr(module.write_key_module, "__defaults__", (module.KEY_MODULE,))
    monkeypatch.setattr(module, "KEY_PEM", str(tmp_path / "key.pem"))
    monkeypatch.setattr(module, "SITE", str(tmp_path / "site"))
    with open(os.path.join(ROOT, "src", "monolog", "release_key.py"), encoding="utf-8") as f:
        (tmp_path / "release_key.py").write_text(f.read(), encoding="utf-8")
    monkeypatch.setattr(module.release_key, "PUBLIC_KEY", "")
    monkeypatch.setattr(module.getpass, "getpass", lambda _p: "correct horse battery")
    return module


def public_key_in(path) -> str:
    scope = {}
    exec(path.read_text(encoding="utf-8"), scope)
    return scope["PUBLIC_KEY"]


def test_new_key_then_sign_then_the_app_reads_it(tool, tmp_path, monkeypatch):
    key_file = tmp_path / "keys.json"
    tool.newkey(str(key_file))
    monkeypatch.setattr(updates.release_key, "PUBLIC_KEY", public_key_in(tmp_path / "release_key.py"))
    assert updates.available() and len(updates.public_key()) == 1952
    tool.check(str(key_file))

    folder = tmp_path / "site" / "downloads" / __version__
    folder.mkdir(parents=True)
    name = f"MonoLog-Setup-{__version__}-alpha.exe"
    (folder / name).write_bytes(INSTALLER)
    (folder / "SHA256SUMS.txt").write_text(f"{hashlib.sha256(INSTALLER).hexdigest()}  {name}\n")
    tool.sign(str(key_file), "What changed.")
    found = updates.read_manifest((tmp_path / "site" / "latest.json").read_bytes(),
                                  (tmp_path / "site" / "latest.json.sig").read_bytes(), updates.public_key())
    assert (found.version, found.summary) == (__version__, "What changed.") and not found.is_newer

    (folder / name).write_bytes(INSTALLER + b"x")          # not the file that was checksummed
    with pytest.raises(SystemExit, match="SHA256SUMS"):
        tool.sign(str(key_file), "x")


@pytest.fixture
def signed(tool, tmp_path, monkeypatch):
    """A signed release of two files: the folder with the downloads."""
    tool.newkey(str(tmp_path / "keys.json"))
    monkeypatch.setattr(updates.release_key, "PUBLIC_KEY", public_key_in(tmp_path / "release_key.py"))
    folder = tmp_path / "site" / "downloads" / __version__
    folder.mkdir(parents=True)
    files = {f"MonoLog-Setup-{__version__}-alpha.exe": INSTALLER, "MonoLog-windows.zip": b"the portable copy"}
    for name, content in files.items():
        (folder / name).write_bytes(content)
    (folder / "SHA256SUMS.txt").write_bytes(
        "".join(f"{hashlib.sha256(content).hexdigest()}  {name}\n" for name, content in files.items()).encode())
    tool.sign(str(tmp_path / "keys.json"), "x")
    return folder


def test_the_checksums_are_signed_for_that_purpose_only(tool, signed, tmp_path):
    sums, signature = (signed / "SHA256SUMS.txt").read_bytes(), (signed / "SHA256SUMS.txt.sig").read_bytes()
    public, verify = updates.public_key(), MLDSA().verify
    assert verify(sums, signature, public, tool.SUMS_CONTEXT)
    assert not verify(sums + b"\n", signature, public, tool.SUMS_CONTEXT)
    assert not verify(sums, signature, MLDSA().generate_key("pub"), tool.SUMS_CONTEXT)
    # Neither signature passes for the other, whichever way round it is tried.
    assert not verify(sums, signature, public) and not verify(sums, signature, public, b"something else")
    with pytest.raises(updates.UpdateError, match="not signed"):
        updates.read_manifest(sums, base64.b64encode(signature), public)
    manifest = (tmp_path / "site" / "latest.json").read_bytes()
    update_signature = base64.b64decode((tmp_path / "site" / "latest.json.sig").read_bytes())
    assert verify(updates.CONTEXT + manifest, update_signature, public)
    assert not verify(updates.CONTEXT + manifest, update_signature, public, tool.SUMS_CONTEXT)


@pytest.mark.parametrize("change", ["zip altered", "file not listed", "file missing"])
def test_wrong_checksums_are_never_signed(tool, signed, tmp_path, change):
    (signed / "SHA256SUMS.txt.sig").unlink()
    if change == "zip altered":
        (signed / "MonoLog-windows.zip").write_bytes(b"something else")
    elif change == "file not listed":
        (signed / "MonoLog-linux.tar.gz").write_bytes(b"x")
    else:
        (signed / "MonoLog-windows.zip").unlink()
    before = (tmp_path / "site" / "latest.json.sig").read_bytes()
    with pytest.raises(SystemExit, match="SHA256SUMS"):
        tool.sign(str(tmp_path / "keys.json"), "x")
    assert not (signed / "SHA256SUMS.txt.sig").exists()
    assert (tmp_path / "site" / "latest.json.sig").read_bytes() == before


def openssl():
    """OpenSSL 3.5 or newer, the first that knows ML-DSA."""
    for path in (shutil.which("openssl"), r"C:\Program Files\Git\usr\bin\openssl.exe"):
        if path and os.path.isfile(path):
            words = subprocess.run([path, "version"], capture_output=True, text=True).stdout.split()
            if words[:1] == ["OpenSSL"] and tuple(int(n) for n in words[1].split(".")[:2]) >= (3, 5):
                return path
    return None


@pytest.mark.skipif(not openssl(), reason="needs OpenSSL 3.5")
def test_the_published_command_works(signed, tmp_path):
    with open(os.path.join(ROOT, "docs", "VERIFYING.md"), encoding="utf-8") as f:
        command = next(line for line in f if line.startswith("openssl pkeyutl"))
    shutil.copy(tmp_path / "site" / "monolog-release-key.pem", signed)

    def run():
        return subprocess.run([openssl(), *shlex.split(command)[1:]], cwd=signed, capture_output=True, text=True)
    good = run()
    assert good.returncode == 0 and "Signature Verified Successfully" in good.stdout + good.stderr
    with open(signed / "SHA256SUMS.txt", "ab") as f:
        f.write(b"0" * 64 + b"  another.exe\n")
    bad = run()
    assert bad.returncode != 0 and "Successfully" not in bad.stdout + bad.stderr


def test_the_published_key_is_the_one_in_the_app():
    from cryptography.hazmat.primitives.serialization import Encoding, PublicFormat, load_pem_public_key
    with open(os.path.join(ROOT, "docs", "monolog-release-key.pem"), "rb") as f:
        pem = f.read()
    key = load_pem_public_key(pem)
    assert key.public_bytes(Encoding.Raw, PublicFormat.Raw) == updates.public_key()
    with open(os.path.join(ROOT, "docs", "VERIFYING.md"), encoding="utf-8") as f:
        assert hashlib.sha256(pem).hexdigest() in f.read()


def test_the_key_file_is_encrypted_and_never_replaced(tool, tmp_path, monkeypatch):
    key_file = tmp_path / "keys.json"
    tool.newkey(str(key_file))
    data = json.loads(key_file.read_text())
    private, public = tool.open_key(data, "correct horse battery")
    assert base64.b64encode(private).decode()[:200] not in key_file.read_text()
    with pytest.raises(ValueError, match="wrong passphrase"):
        tool.open_key(data, "correct horse batterz")
    with pytest.raises(ValueError):                        # the public key is bound to the private one
        tool.open_key({**data, "public_key": base64.b64encode(b"x" * 1952).decode()}, "correct horse battery")
    with pytest.raises(SystemExit, match="already exists"):
        tool.newkey(str(key_file))
    monkeypatch.setattr(tool.release_key, "PUBLIC_KEY", "x")
    with pytest.raises(SystemExit, match="already has a release key"):
        tool.newkey(str(tmp_path / "second.json"))
    monkeypatch.setattr(tool.release_key, "PUBLIC_KEY", "")
    with pytest.raises(SystemExit, match="published"):
        tool.newkey(os.path.join(ROOT, "key.json"))
