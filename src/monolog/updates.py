"""Looking for, checking and downloading a new release. No GUI and no vault here.

Nothing in this module runs on its own: the app calls it only after the user
switched the update check on, and downloads only after the user said so.

What makes an update trustworthy is the signature, not the website:

1. latest.json and latest.json.sig are fetched from monologvault.org.
2. The signature (ML-DSA-65, over the exact bytes of latest.json) is checked
   against the public key built into this app (release_key.py). Nothing in an
   unsigned or altered file is even parsed.
3. The installer is downloaded and its size and SHA-256 must match the ones in
   the signed latest.json. It is checked once more right before it is started.

The requests carry nothing about the user, the computer or this version: the
comparison happens here.
"""
import base64
import hashlib
import hmac
import json
import os
import re
import shutil
import subprocess
import sys
from dataclasses import dataclass

from monolog import PROTOCOL_VERSION, WEBSITE, __version__, release_key
from monolog.paths import settings_dir

MANIFEST_URL = f"{WEBSITE}/latest.json"
SIGNATURE_URL = MANIFEST_URL + ".sig"
DOWNLOAD_PAGE = f"{WEBSITE}/downloads/"
# Signed in front of the manifest, so a signature made for anything else can never pass for one.
CONTEXT = b"MonoLog update information v1\n"
CHECK_EVERY_SECONDS = 24 * 3600
# This system's name in latest.json and in packaging/build.py.
SYSTEM = {"win32": "windows", "darwin": "macos"}.get(sys.platform, "linux")
_TIMEOUT = 20
_MAX_MANIFEST, _MAX_SIGNATURE = 64 * 1024, 16 * 1024
_MAX_DOWNLOAD = 1024 * 1024 * 1024
_CHUNK = 256 * 1024


class UpdateError(Exception):
    """Something about the update information or the download is not right."""


@dataclass(frozen=True)
class Update:
    """One release, as the signed latest.json describes it."""
    version: str
    channel: str = ""
    protocol: int = PROTOCOL_VERSION
    summary: str = ""
    notes_url: str = ""
    file_name: str = ""          # this system's installer; "" if there is none
    file_url: str = ""
    file_size: int = 0
    file_sha256: str = ""

    @property
    def label(self) -> str:
        return f"{self.version} ({self.channel})" if self.channel else self.version

    @property
    def is_newer(self) -> bool:
        return version_tuple(self.version) > version_tuple(__version__)

    @property
    def breaks_sync(self) -> bool:
        """Devices that stay on this version can't sync with devices on that one."""
        return self.protocol != PROTOCOL_VERSION


def version_tuple(text: str) -> tuple:
    return tuple(int(n) for n in text.split("."))


# ---------------------------------------------------------------------------
# What this copy of the app can do
# ---------------------------------------------------------------------------
def public_key() -> bytes:
    return base64.b64decode(release_key.PUBLIC_KEY)


def available() -> bool:
    """False in a build without a release key: there is nothing it could verify."""
    return bool(release_key.PUBLIC_KEY)


def can_install() -> bool:
    """Only a copy put here by the Windows installer can be updated by it. The
    portable zip, a source checkout, Linux and macOS get the download page."""
    return (sys.platform == "win32" and bool(getattr(sys, "frozen", False))
            and os.path.isfile(os.path.join(os.path.dirname(sys.executable), "unins000.exe")))


# ---------------------------------------------------------------------------
# Checking
# ---------------------------------------------------------------------------
def is_due(last_check: float, now: float) -> bool:
    """One automatic check a day. A last check in the future means the clock was changed."""
    return not 0 <= now - last_check < CHECK_EVERY_SECONDS


def check() -> Update:
    """Fetches and verifies the update information. Returns the latest release,
    which may be this one: see Update.is_newer. Raises UpdateError or OSError."""
    if not available():
        raise UpdateError("This build of MonoLog has no release key, so it can't check for updates.")
    manifest = _fetch(MANIFEST_URL, _MAX_MANIFEST)
    signature = _fetch(SIGNATURE_URL, _MAX_SIGNATURE)
    return read_manifest(manifest, signature, public_key())


def read_manifest(manifest: bytes, signature: bytes, key: bytes) -> Update:
    """The release described by latest.json, once its signature is proven good."""
    from monolog.crypto_core.pqc import MLDSA
    try:
        raw_signature = base64.b64decode(signature, validate=False)
        genuine = MLDSA().verify(CONTEXT + manifest, raw_signature, key)
    except Exception:                       # noqa: BLE001 - malformed input is just a bad signature
        genuine = False
    if not genuine:
        raise UpdateError("The update information is not signed by the MonoLog release key. "
                          "It was ignored, and nothing was downloaded.")
    try:
        data = json.loads(manifest.decode("utf-8"))
        if data["product"] != "MonoLog":
            raise ValueError("another product")
        entry = data.get("files", {}).get(SYSTEM) or {}
        update = Update(
            version=_match(r"\d{1,4}(\.\d{1,4}){2}", data["version"]),
            channel=_match(r"[A-Za-z]{0,20}", data.get("channel", "")),
            protocol=int(data["protocol"]),
            summary=str(data.get("summary", ""))[:600],
            notes_url=_match(r"https://[^\s\"'<>]+|", data.get("notes_url", "")),
        )
        if entry:
            update = Update(**{**update.__dict__,
                               "file_name": _match(r"[A-Za-z0-9][A-Za-z0-9._-]{0,120}\.exe", entry["name"]),
                               "file_url": _match(r"https://[^\s\"'<>]+", entry["url"]),
                               "file_size": int(entry["size"]),
                               "file_sha256": _match(r"[0-9a-f]{64}", entry["sha256"])})
            if not 0 < update.file_size <= _MAX_DOWNLOAD:
                raise ValueError("size")
        return update
    except (KeyError, TypeError, ValueError, AttributeError) as exc:
        raise UpdateError(f"The update information can't be read ({exc}).") from exc


def _match(pattern: str, value) -> str:
    if not isinstance(value, str) or not re.fullmatch(pattern, value):
        raise ValueError(f"unexpected value {str(value)[:60]!r}")
    return value


# ---------------------------------------------------------------------------
# Downloading and starting the installer
# ---------------------------------------------------------------------------
def downloads_dir() -> str:
    return os.path.join(settings_dir(), "Updates")


def remove_downloads():
    """Installers from earlier updates; called at start-up."""
    shutil.rmtree(downloads_dir(), ignore_errors=True)


def download(update: Update, progress=None, cancelled=None) -> str:
    """Downloads the installer and verifies it. Returns its path; on any
    problem, or when cancelled() turns true, nothing is left behind.

    progress(done, total) is called along the way. The file has a .part name
    until its size and SHA-256 match the signed ones, so an installer that was
    not verified never exists under a name that can be started."""
    if not update.file_url:
        raise UpdateError("There is no installer for this system. Use the download page.")
    remove_downloads()
    os.makedirs(downloads_dir(), exist_ok=True)
    path = os.path.join(downloads_dir(), update.file_name)
    part = path + ".part"
    try:
        sha, done = hashlib.sha256(), 0
        with _open(update.file_url) as response, open(part, "wb") as out:
            while True:
                if cancelled is not None and cancelled():
                    raise UpdateError("The download was cancelled.")
                block = response.read(_CHUNK)
                if not block:
                    break
                done += len(block)
                if done > update.file_size:
                    break
                sha.update(block)
                out.write(block)
                if progress is not None:
                    progress(done, update.file_size)
        if done != update.file_size or not hmac.compare_digest(sha.hexdigest(), update.file_sha256):
            raise UpdateError("The downloaded installer does not match its signed checksum. It was deleted; "
                              "nothing was installed.")
        os.replace(part, path)
        return path
    except BaseException:
        remove_downloads()
        raise


def start_installer(update: Update, path: str):
    """Starts a downloaded installer, after checking it again. The app must
    close right after: the installer replaces its files."""
    sha = hashlib.sha256()
    with open(path, "rb") as f:
        for block in iter(lambda: f.read(_CHUNK), b""):
            sha.update(block)
    if not hmac.compare_digest(sha.hexdigest(), update.file_sha256):
        remove_downloads()
        raise UpdateError("The downloaded installer was changed after it was checked. It was deleted; "
                          "nothing was installed.")
    # Without the variables PyInstaller sets for this process, or the new
    # version (which the installer starts) would take itself for a part of it.
    env = {k: v for k, v in os.environ.items() if not k.startswith(("_PYI_", "_MEIPASS"))}
    env["PYINSTALLER_RESET_ENVIRONMENT"] = "1"
    if getattr(sys, "frozen", False) and sys.platform == "win32":
        # A child process also inherits this one's DLL folder (_internal), whose files
        # the installer has to replace. The app is closing and needs it no longer.
        import ctypes
        ctypes.windll.kernel32.SetDllDirectoryW(None)
    # /UPGRADE=1: the user has already said yes here, so Setup does not ask what to do.
    subprocess.Popen([path, "/UPGRADE=1"], env=env, close_fds=True, cwd=os.path.dirname(path))


# ---------------------------------------------------------------------------
# HTTPS
# ---------------------------------------------------------------------------
def _open(url: str):
    import urllib.request                   # here, so that starting the app does not wait for it

    class HttpsOnly(urllib.request.HTTPRedirectHandler):
        def redirect_request(self, req, fp, code, msg, headers, newurl):
            if not newurl.lower().startswith("https://"):
                raise UpdateError("The server redirected to an address without encryption.")
            return super().redirect_request(req, fp, code, msg, headers, newurl)

    if not url.lower().startswith("https://"):
        raise UpdateError("Updates are only fetched over HTTPS.")
    opener = urllib.request.build_opener(HttpsOnly())
    request = urllib.request.Request(url, headers={"User-Agent": "MonoLog", "Cache-Control": "no-cache"})
    return opener.open(request, timeout=_TIMEOUT)


def _fetch(url: str, limit: int) -> bytes:
    with _open(url) as response:
        data = response.read(limit + 1)
    if len(data) > limit:
        raise UpdateError("The update information is larger than it can be.")
    return data
