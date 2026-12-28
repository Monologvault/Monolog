"""The release key, the signed update information the app looks at, and the signed checksums.

    python packaging/release.py newkey <key file>     once: make the release key
    python packaging/release.py check <key file>      does this file open, and is it this app's key?
    python packaging/release.py sign <key file>       for every release, after packaging/build.py

`newkey` makes an ML-DSA-65 key pair. The private half is written to <key file>,
encrypted with a passphrase you type (Argon2id, then AES-256-GCM); keep that file
outside the repository, with a copy somewhere else. The public half goes into
src/monolog/release_key.py, and with it into every build.

Losing the file or its passphrase means no installed copy will ever accept an
update again: people would have to download the next version by hand. Someone who
gets both can offer an "update" to everyone. There is no way to reset either.

`sign` writes latest.json and latest.json.sig into the website repository, for
the version in src/monolog/__init__.py. It describes the files that are in the
website's downloads folder, because those are what people will get, and checks
the result with the app's own code before writing it. Publish both files
together with the downloads: until they are online, no app hears of the release.

`sign` also signs the version's SHA256SUMS.txt (SHA256SUMS.txt.sig, next to it)
for people who download by hand, and puts the public key on the website as
monolog-release-key.pem. Anyone can check these with OpenSSL: docs/VERIFYING.md.
"""
import argparse
import base64
import getpass
import hashlib
import json
import os
import re
import sys

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, os.path.join(ROOT, "src"))

from monolog import PROTOCOL_VERSION, RELEASE_CHANNEL, VERSION_LABEL, WEBSITE, __version__, release_key, updates  # noqa: E402

SITE = os.environ.get("MONOLOG_SITE") or os.path.join(os.path.dirname(ROOT), "monologvault-site")
KEY_MODULE = os.path.join(ROOT, "src", "monolog", "release_key.py")
KEY_FORMAT = "MonoLog release key v1"
# The public key as a standard PEM file, for people who check downloads by hand.
PEM_NAME = "monolog-release-key.pem"
KEY_PEM = os.path.join(ROOT, "docs", PEM_NAME)
SUMS = "SHA256SUMS.txt"
# ML-DSA's context string: a checksum signature is never valid as update information
# or anything else. OpenSSL calls it context-string, so it is part of docs/VERIFYING.md.
SUMS_CONTEXT = b"MonoLog checksums v1"
MIN_PASSPHRASE = 12
# Argon2id: 256 MiB, 4 passes. Slow on purpose; it runs once per release.
KDF = {"iterations": 4, "lanes": 4, "memory_kib": 256 * 1024}


def b64(data: bytes) -> str:
    return base64.b64encode(data).decode()


# ---------------------------------------------------------------------------
# The key file
# ---------------------------------------------------------------------------
def _cipher(passphrase: str, salt: bytes, kdf: dict):
    from cryptography.hazmat.primitives.ciphers.aead import AESGCM
    from cryptography.hazmat.primitives.kdf.argon2 import Argon2id
    key = Argon2id(salt=salt, length=32, iterations=kdf["iterations"], lanes=kdf["lanes"],
                   memory_cost=kdf["memory_kib"]).derive(passphrase.encode("utf-8"))
    return AESGCM(key)


def seal_key(private: bytes, public: bytes, passphrase: str) -> dict:
    salt, nonce = os.urandom(16), os.urandom(12)
    sealed = _cipher(passphrase, salt, KDF).encrypt(nonce, private, KEY_FORMAT.encode() + public)
    return {"format": KEY_FORMAT, "algorithm": "ML-DSA-65", "kdf": {"name": "Argon2id", **KDF}, "salt": b64(salt),
            "nonce": b64(nonce), "private_key": b64(sealed), "public_key": b64(public)}


def open_key(data: dict, passphrase: str) -> tuple:
    """(private, public). Raises ValueError for a wrong passphrase or a damaged file."""
    from cryptography.exceptions import InvalidTag
    if data.get("format") != KEY_FORMAT:
        raise ValueError("this is not a MonoLog release key file")
    public = base64.b64decode(data["public_key"])
    try:
        private = _cipher(passphrase, base64.b64decode(data["salt"]), data["kdf"]).decrypt(
            base64.b64decode(data["nonce"]), base64.b64decode(data["private_key"]), KEY_FORMAT.encode() + public)
    except InvalidTag:
        raise ValueError("wrong passphrase, or the file is damaged") from None
    return private, public


def write_key_module(public: bytes, path: str = KEY_MODULE):
    with open(path, encoding="utf-8") as f:
        text = f.read()
    encoded = b64(public)
    lines = "".join(f'    "{encoded[i:i + 96]}"\n' for i in range(0, len(encoded), 96))
    text, n = re.subn(r"PUBLIC_KEY = (\"\"|\(.*?\))", lambda _m: f"PUBLIC_KEY = (\n{lines})", text, flags=re.S)
    if n != 1:
        raise SystemExit(f"[release] no PUBLIC_KEY line in {path}")
    with open(path, "w", encoding="utf-8", newline="\n") as f:
        f.write(text)


def public_pem(public: bytes) -> str:
    """The raw ML-DSA-65 public key as a PEM file (SubjectPublicKeyInfo, RFC 9881)."""
    def der(tag: int, content: bytes) -> bytes:
        size = len(content)
        length = bytes([size]) if size < 128 else b"\x82" + size.to_bytes(2, "big")
        return bytes([tag]) + length + content

    if len(public) != 1952:
        raise ValueError("not an ML-DSA-65 public key")
    algorithm = der(0x30, der(0x06, bytes.fromhex("608648016503040312")))      # id-ml-dsa-65
    text = b64(der(0x30, algorithm + der(0x03, b"\0" + public)))
    lines = "\n".join(text[i:i + 64] for i in range(0, len(text), 64))
    return f"-----BEGIN PUBLIC KEY-----\n{lines}\n-----END PUBLIC KEY-----\n"


def write_pem(public: bytes, path: str = None):
    with open(path or KEY_PEM, "w", encoding="ascii", newline="\n") as f:
        f.write(public_pem(public))


def load_key(path: str) -> tuple:
    if not os.path.isfile(path):
        raise SystemExit(f"[release] no key file at {path}")
    with open(path, encoding="utf-8") as f:
        data = json.load(f)
    try:
        return open_key(data, getpass.getpass("Passphrase of the release key: "))
    except (KeyError, ValueError) as exc:
        raise SystemExit(f"[release] {exc}") from exc


# ---------------------------------------------------------------------------
# Commands
# ---------------------------------------------------------------------------
def newkey(path: str):
    from monolog.crypto_core.pqc import MLDSA
    path = os.path.abspath(path)
    if os.path.exists(path):
        raise SystemExit(f"[release] {path} already exists; not overwriting it")
    if release_key.PUBLIC_KEY:
        raise SystemExit("[release] this app already has a release key. Installed copies only accept updates signed "
                         "with it, so a new one would cut them off. (To replace it anyway, empty PUBLIC_KEY in "
                         "src/monolog/release_key.py first.)")
    for repo in (ROOT, SITE):
        if os.path.normcase(path).startswith(os.path.normcase(os.path.abspath(repo)) + os.sep):
            raise SystemExit(f"[release] {path} is inside a repository that is published. Choose another folder.")
    print(f"Choose a passphrase of at least {MIN_PASSPHRASE} characters. It cannot be recovered.")
    passphrase = getpass.getpass("Passphrase: ")
    if len(passphrase) < MIN_PASSPHRASE:
        raise SystemExit("[release] too short; nothing was written")
    if getpass.getpass("Again: ") != passphrase:
        raise SystemExit("[release] they differ; nothing was written")
    key = MLDSA()
    public, private = key.generate_key("pub"), key.generate_key("pvt")
    data = seal_key(private, public, passphrase)
    if open_key(data, passphrase) != (private, public):
        raise SystemExit("[release] the sealed key did not open again; nothing was written")
    with open(path, "x", encoding="utf-8") as f:
        json.dump(data, f, indent=1)
        f.flush()
        os.fsync(f.fileno())
    write_key_module(public)
    write_pem(public)
    print(f"[release] private key: {path} (keep a copy somewhere else)\n"
          f"[release] public key:  {KEY_MODULE} and {KEY_PEM} (commit these)")


def check(path: str):
    private, public = load_key(path)
    _require_this_apps_key(private, public)
    print("[release] the key file opens, and it is the key this app accepts")


def _require_this_apps_key(private: bytes, public: bytes):
    from monolog.crypto_core.pqc import MLDSA
    if not updates.available():
        raise SystemExit("[release] src/monolog/release_key.py holds no key")
    if public != updates.public_key():
        raise SystemExit("[release] this key file is not the key in src/monolog/release_key.py")
    if not MLDSA().verify(b"check", MLDSA(private).sign(b"check"), public):
        raise SystemExit("[release] the private and the public key do not belong together")


def _sha256(path: str) -> str:
    sha = hashlib.sha256()
    with open(path, "rb") as f:
        for block in iter(lambda: f.read(1 << 20), b""):
            sha.update(block)
    return sha.hexdigest()


def read_checksums(folder: str) -> bytes:
    """SHA256SUMS.txt, after checking that it is right for every download in the folder."""
    path = os.path.join(folder, SUMS)
    if not os.path.isfile(path):
        raise SystemExit(f"[release] {path} is not there. Run packaging/build.py first.")
    with open(path, "rb") as f:
        content = f.read()
    listed = dict(reversed(line.split("  ", 1)) for line in content.decode("utf-8").splitlines() if line.strip())
    present = {name for name in os.listdir(folder) if name not in (SUMS, SUMS + ".sig")}
    if set(listed) != present:
        raise SystemExit(f"[release] {SUMS} and the files next to it differ: "
                         f"{', '.join(sorted(set(listed) ^ present))}")
    for name, digest in listed.items():
        if _sha256(os.path.join(folder, name)) != digest:
            raise SystemExit(f"[release] {name} does not match {SUMS} next to it")
    return content


def build_manifest(folder: str, summary: str) -> bytes:
    """latest.json for the files in the website's downloads folder of this version."""
    suffix = f"-{RELEASE_CHANNEL.lower()}" if RELEASE_CHANNEL else ""
    installer = f"MonoLog-Setup-{__version__}{suffix}.exe"
    path = os.path.join(folder, installer)
    if not os.path.isfile(path):
        raise SystemExit(f"[release] {path} is not there. Run packaging/build.py first.")
    data = {
        "product": "MonoLog",
        "version": __version__,
        "channel": RELEASE_CHANNEL,
        "protocol": PROTOCOL_VERSION,
        "summary": summary,
        "notes_url": f"{WEBSITE}/releases/{__version__}/",
        "files": {"windows": {
            "name": installer,
            "url": f"{WEBSITE}/downloads/{__version__}/{installer}",
            "size": os.path.getsize(path),
            "sha256": _sha256(path),
        }},
    }
    return (json.dumps(data, indent=1, ensure_ascii=False) + "\n").encode("utf-8")


def sign(path: str, summary: str, site: str = None):
    from monolog.crypto_core.pqc import MLDSA
    site = site or SITE
    folder = os.path.join(site, "downloads", __version__)
    manifest = build_manifest(folder, summary)
    checksums = read_checksums(folder)              # every download, the installer included
    print(manifest.decode())
    private, public = load_key(path)
    _require_this_apps_key(private, public)
    signature = (b64(MLDSA(private).sign(updates.CONTEXT + manifest)) + "\n").encode()
    found = updates.read_manifest(manifest, signature, updates.public_key())     # exactly what the app will do
    if found.version != __version__ or not (found.file_url or updates.SYSTEM != "windows"):
        raise SystemExit("[release] the app would not read this back correctly; nothing was written")
    sums_signature = MLDSA(private).sign(checksums, SUMS_CONTEXT)               # raw bytes, as OpenSSL reads them
    if not MLDSA().verify(checksums, sums_signature, public, SUMS_CONTEXT):
        raise SystemExit("[release] the checksum signature does not verify; nothing was written")
    for path, content in ((os.path.join(site, "latest.json"), manifest),
                          (os.path.join(site, "latest.json.sig"), signature),
                          (os.path.join(folder, SUMS + ".sig"), sums_signature)):
        with open(path, "wb") as f:
            f.write(content)
    write_pem(public, os.path.join(site, PEM_NAME))
    print(f"[release] {VERSION_LABEL} signed: latest.json, latest.json.sig and {PEM_NAME} are in {site},\n"
          f"[release] and {SUMS}.sig is in {folder}\n"
          "[release] commit and push them together with the downloads, and attach every file of that folder "
          "to the GitHub release")


def main():
    parser = argparse.ArgumentParser(description="The release key and the signed update information.")
    commands = parser.add_subparsers(dest="command", required=True)
    for name in ("newkey", "check", "sign"):
        sub = commands.add_parser(name)
        sub.add_argument("key_file")
        if name == "sign":
            sub.add_argument("--summary", required=True, help="one or two sentences the app shows about this release")
    args = parser.parse_args()
    if args.command == "sign":
        sign(args.key_file, args.summary)
    else:
        {"newkey": newkey, "check": check}[args.command](args.key_file)


if __name__ == "__main__":
    main()
