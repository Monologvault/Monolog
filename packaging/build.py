"""Build the MonoLog desktop app with PyInstaller (and, on Windows, its installer).

    .venv/Scripts/python.exe packaging/build.py      (Windows)
    .venv/bin/python packaging/build.py              (Linux, macOS)

PyInstaller cannot cross-compile: each system builds its own app, so run
this once on Windows, once on Linux and once on a Mac. Output:

    dist/windows/MonoLog/MonoLog.exe     (+ _internal/), MonoLog-windows.zip (portable)
                                          and MonoLog-Setup-<version>-alpha.exe (installer)
    dist/linux/MonoLog/MonoLog           (+ monolog.desktop, monolog.png), and .tar.gz
    dist/macos/MonoLog.app                and MonoLog-macos.zip

Every build also gets RELEASE_TERMS.md, NOTICE.md, LICENSE.txt and a freshly generated
THIRD_PARTY_NOTICES.md next to the app (packaging/third_party_notices.py). The
installer's 'I accept' page shows the release terms followed by the license.

Needs: requirements-dev.txt in the venv, and a working liboqs (the same one
`import oqs` uses on this machine; it is copied into the app). The Windows
installer also needs Inno Setup 6 (winget install JRSoftware.InnoSetup);
without it the build stops after the zip. --no-installer skips that step.

A full build also copies its downloads to the website's repository, if that sits
next to this one (or at MONOLOG_SITE): see copy_to_site(). --no-site skips it.
"""
import os
import platform
import shutil
import subprocess
import sys

HERE = os.path.dirname(os.path.abspath(__file__))             # packaging/
ROOT = os.path.dirname(HERE)                                   # the repository
SRC = os.path.join(ROOT, "src")
LOGO = os.path.join(ROOT, "branding", "MonoLog_Vault_Official_logo.png")   # full-size source for the icons
ISS = os.path.join(HERE, "windows", "monolog.iss")

sys.path.insert(0, SRC)
from monolog import (APP_NAME, APP_TITLE, COPYRIGHT, LICENSE, PUBLISHER, RELEASE_CHANNEL,  # noqa: E402
                     REPORT_URL, VERSION_LABEL, __version__ as VERSION)

# "MonoLog-Setup-0.1.1-alpha.exe"; no suffix once a release is stable.
CHANNEL_SUFFIX = f"-{RELEASE_CHANNEL.lower()}" if RELEASE_CHANNEL else ""

TAG = {"Windows": "windows", "Linux": "linux", "Darwin": "macos"}[platform.system()]
# MONOLOG_DIST overrides the output folder (e.g. while dist/ is in use by a running copy).
DIST = os.environ.get("MONOLOG_DIST") or os.path.join(ROOT, "dist", TAG)
WORK = os.path.join(ROOT, "build", "pyinstaller", TAG)
# The website's repository, next to this one unless MONOLOG_SITE says otherwise. A full build
# puts its downloads in <site>/downloads/<version>/ when the folder exists (--no-site: never).
SITE = os.environ.get("MONOLOG_SITE") or os.path.join(os.path.dirname(ROOT), "monologvault-site")


def find_liboqs() -> str:
    """The liboqs shared library liboqs-python loads on this machine."""
    code = "import oqs.oqs as o; print(o.native()._name)"
    out = subprocess.run([sys.executable, "-c", code], capture_output=True, text=True, check=True)
    path = out.stdout.strip().splitlines()[-1]
    if not os.path.isfile(path):
        raise SystemExit(f"liboqs not found (oqs reported {path!r})")
    return path


def square_logo():
    from PIL import Image
    img = Image.open(LOGO).convert("RGBA")
    side = max(img.size)
    canvas = Image.new("RGBA", (side, side), (0, 0, 0, 0))
    canvas.paste(img, ((side - img.width) // 2, (side - img.height) // 2))
    return canvas


def make_icon() -> str:
    os.makedirs(WORK, exist_ok=True)
    logo = square_logo()
    if TAG == "windows":
        path = os.path.join(WORK, "monolog.ico")
        logo.save(path, sizes=[(s, s) for s in (16, 20, 24, 32, 40, 48, 64, 128, 256)])
    elif TAG == "macos":
        path = os.path.join(WORK, "monolog.icns")
        logo.resize((1024, 1024)).save(path)
    else:
        path = os.path.join(WORK, "monolog.png")
        logo.resize((512, 512)).save(path)
    return path


def make_version_file() -> str:
    """Windows version resource: Task Manager and Explorer show FileDescription."""
    major, minor, patch = (int(x) for x in VERSION.split("."))
    path = os.path.join(WORK, "version_info.txt")
    with open(path, "w", encoding="utf-8") as f:
        f.write(f"""VSVersionInfo(
  ffi=FixedFileInfo(filevers=({major}, {minor}, {patch}, 0), prodvers=({major}, {minor}, {patch}, 0),
                    mask=0x3f, flags=0x0, OS=0x40004, fileType=0x1, subtype=0x0, date=(0, 0)),
  kids=[
    StringFileInfo([StringTable('040904B0', [
      StringStruct('CompanyName', '{PUBLISHER}'),
      StringStruct('FileDescription', '{APP_TITLE}'),
      StringStruct('FileVersion', '{VERSION}'),
      StringStruct('InternalName', '{APP_NAME}'),
      StringStruct('LegalCopyright', '{COPYRIGHT}. {LICENSE}.'),
      StringStruct('OriginalFilename', '{APP_NAME}.exe'),
      StringStruct('ProductName', '{APP_TITLE}'),
      StringStruct('ProductVersion', '{VERSION}')])]),
    VarFileInfo([VarStruct('Translation', [1033, 1200])])
  ]
)
""")
    return path


def linux_extras(app_dir: str, icon: str):
    shutil.copy2(icon, os.path.join(app_dir, "monolog.png"))
    with open(os.path.join(app_dir, "monolog.desktop"), "w", encoding="utf-8") as f:
        f.write(f"""[Desktop Entry]
Type=Application
Name={APP_TITLE}
GenericName=Encrypted vault
Comment=Encrypted .scaf vaults with peer-to-peer sync
Exec={app_dir}/{APP_NAME}
Icon={app_dir}/monolog.png
StartupWMClass=monolog
Terminal=false
Categories=Utility;Security;
""")
    os.chmod(os.path.join(app_dir, APP_NAME), 0o755)


def legal_files(app_dir: str):
    """The license (LICENSE, shipped as LICENSE.txt), NOTICE.md, the release terms and
    THIRD_PARTY_NOTICES.md go next to the app in every build.

    The notices are regenerated from this build (see third_party_notices.py),
    because MIT, BSD and Apache require their texts to ship with the binaries,
    and the LGPL ones need their source links. The copy at the top of the
    repository is refreshed too; commit it when it changes.
    """
    import third_party_notices
    toc = os.path.join(WORK, "monolog", "PYZ-00.toc")
    internal = os.path.join(app_dir, "_internal") if TAG != "macos" else os.path.join(app_dir, "Contents", "Frameworks")
    notices = third_party_notices.main(["--toc", toc, "--internal", internal,
                                        "--out", os.path.join(ROOT, "THIRD_PARTY_NOTICES.md")])
    dest = app_dir if TAG != "macos" else os.path.join(app_dir, "Contents", "Resources")
    for src in (os.path.join(ROOT, "RELEASE_TERMS.md"), os.path.join(ROOT, "NOTICE.md"), notices):
        shutil.copy2(src, dest)
    shutil.copy2(os.path.join(ROOT, "LICENSE"), os.path.join(dest, "LICENSE.txt"))


def installer_terms() -> str:
    """The one text the installer's "I accept" page shows: the release terms, the copyright
    notice, then the full GNU AGPL.

    Inno Setup reads a .txt as UTF-8 only when it starts with a byte order mark.
    """
    path = os.path.join(WORK, "installer_terms.txt")
    with open(os.path.join(ROOT, "RELEASE_TERMS.md"), encoding="utf-8") as f:
        terms = f.read().strip()
    with open(os.path.join(ROOT, "NOTICE.md"), encoding="utf-8") as f:
        notice = f.read().strip()
    with open(os.path.join(ROOT, "LICENSE"), encoding="utf-8") as f:
        license_text = f.read().strip()
    rule = "=" * 72
    with open(path, "w", encoding="utf-8-sig", newline="\r\n") as f:
        f.write(f"{terms}\n\n\n{rule}\n\n{notice}\n\n\n{rule}\n\n{license_text}\n")
    return path


def archive():
    base = os.path.join(DIST, f"{APP_NAME}-{TAG}")
    if TAG == "linux":
        return shutil.make_archive(base, "gztar", DIST, APP_NAME)
    if TAG == "macos":
        # ditto keeps the bundle's symlinks and permissions intact
        subprocess.run(["ditto", "-c", "-k", "--keepParent", os.path.join(DIST, f"{APP_NAME}.app"),
                        base + ".zip"], check=True)
        return base + ".zip"
    return shutil.make_archive(base, "zip", DIST, APP_NAME)


def find_iscc():
    """Inno Setup's command-line compiler, wherever winget or the installer put it."""
    env = os.environ.get
    candidates = [
        env("MONOLOG_ISCC"),
        shutil.which("ISCC"),
        os.path.join(env("LOCALAPPDATA", ""), "Programs", "Inno Setup 6", "ISCC.exe"),   # per-user
        os.path.join(env("ProgramFiles(x86)", ""), "Inno Setup 6", "ISCC.exe"),
        os.path.join(env("ProgramFiles", ""), "Inno Setup 6", "ISCC.exe"),
    ]
    return next((c for c in candidates if c and os.path.isfile(c)), None)


def windows_installer(icon: str) -> str:
    """Compile packaging/windows/monolog.iss around the PyInstaller folder."""
    iscc = find_iscc()
    if not iscc:
        raise SystemExit("[build] Inno Setup 6 not found: winget install JRSoftware.InnoSetup "
                         "(or pass --no-installer)")
    subprocess.run([iscc, "/Qp",
                    f"/DAppVersion={VERSION}",
                    f"/DVersionLabel={VERSION_LABEL}",
                    f"/DChannelSuffix={CHANNEL_SUFFIX}",
                    f"/DAppTitle={APP_TITLE}",
                    f"/DAppCopyright={COPYRIGHT}",
                    f"/DAppPublisher={PUBLISHER}",
                    f"/DReportUrl={REPORT_URL}",
                    f"/DSourceDir={os.path.join(DIST, APP_NAME)}",
                    f"/DOutputDir={DIST}",
                    f"/DIconFile={icon}",
                    f"/DTermsFile={installer_terms()}",
                    # Inno signs Setup and the uninstaller itself through this named tool.
                    *([f"/Smonolog=$q{signtool()}$q {sign_args()} $f", "/DSignBuilds"] if sign_args() else []),
                    ISS], check=True)
    return os.path.join(DIST, f"{APP_NAME}-Setup-{VERSION}{CHANNEL_SUFFIX}.exe")


# ---------------------------------------------------------------------------
# Code signing (Windows). Off unless MONOLOG_SIGN_ARGS is set, so anyone can
# still build from source. With it set, MonoLog.exe, the installer and the
# uninstaller are signed with signtool, then verified.
#
#   MONOLOG_SIGN_ARGS  signtool arguments before the file name, for example
#       sign /sha1 <certificate thumbprint> /fd sha256 /tr http://timestamp.sectigo.com /td sha256
#     (a certificate on a USB token or in the Windows certificate store), or for
#     Azure Trusted Signing:
#       sign /v /fd sha256 /tr http://timestamp.acs.microsoft.com /td sha256 /dlib <path>\Azure.CodeSigning.Dlib.dll /dmdf <path>\metadata.json
#   MONOLOG_SIGNTOOL   path to signtool.exe; default: the newest one in the Windows SDK.
# See docs/CODE_SIGNING.md.
def signtool() -> str:
    path = os.environ.get("MONOLOG_SIGNTOOL") or shutil.which("signtool")
    if not path:
        import glob
        kits = os.path.join(os.environ.get("ProgramFiles(x86)", r"C:\Program Files (x86)"), "Windows Kits", "10", "bin")
        found = sorted(glob.glob(os.path.join(kits, "10.*", "x64", "signtool.exe")))
        path = found[-1] if found else None
    if not path or not os.path.isfile(path):
        raise SystemExit("[build] MONOLOG_SIGN_ARGS is set but signtool.exe was not found. Install the Windows SDK "
                         "(winget install Microsoft.WindowsSDK.10.0.26100) or set MONOLOG_SIGNTOOL.")
    return path


def sign_args():
    return os.environ.get("MONOLOG_SIGN_ARGS", "").strip() if TAG == "windows" else ""


def sign(path: str):
    """Sign one file and check the signature chains to a trusted root."""
    tool = signtool()
    # A string command line goes to CreateProcess as-is, so the user's quoting is kept.
    subprocess.run(f'"{tool}" {sign_args()} "{path}"', check=True)
    subprocess.run(f'"{tool}" verify /pa /q "{path}"', check=True)
    print(f"[build] signed: {os.path.basename(path)}")


def checksums(paths) -> str:
    """SHA256SUMS.txt next to the downloads, for the release page (builds are not code-signed)."""
    import hashlib
    out = os.path.join(DIST, "SHA256SUMS.txt")
    with open(out, "w", encoding="utf-8", newline="\n") as f:
        for path in paths:
            h = hashlib.sha256()
            with open(path, "rb") as fh:
                for block in iter(lambda: fh.read(1 << 20), b""):
                    h.update(block)
            f.write(f"{h.hexdigest()}  {os.path.basename(path)}\n")
    return out


def copy_to_site(paths, sums: str, site: str = None) -> list:
    """Copy the downloads and SHA256SUMS.txt to <site>/downloads/<version>/. Returns what was copied.

    Once the version is in the site's releases.json, people may have downloaded it and checked it
    against its checksums, and a rebuild never gives identical files. So a published file is never
    replaced; only a file the version did not have yet (another system's build) is added.
    """
    import json
    site = site or SITE
    releases = os.path.join(site, "source", "releases.json")
    if not os.path.isfile(releases):
        print(f"[build] website: no repository at {site}; nothing copied")
        return []
    with open(releases, encoding="utf-8") as f:
        published = any(r.get("version") == VERSION for r in json.load(f).get("releases", []))
    folder = os.path.join(site, "downloads", VERSION)
    os.makedirs(folder, exist_ok=True)
    copied = []
    for path in [*paths, sums]:
        dest = os.path.join(folder, os.path.basename(path))
        if published and os.path.exists(dest):
            print(f"[build] website: {VERSION} is already published; kept its {os.path.basename(path)}")
            continue
        shutil.copy2(path, dest)
        copied.append(dest)
    if copied:
        print(f"[build] website: copied {len(copied)} file(s) to {folder}")
    if not published:
        print(f"[build] website: next, add {VERSION} to source/releases.json (HOW-TO-UPDATE.md, section 5)")
    return copied


def check_release_terms():
    """The installer's "I accept" page shows RELEASE_TERMS.md. Its header names the version it
    is for ("For MonoLog Vault 0.1.4 (Alpha) · 22 December 2026"), so a release must not ship
    with an older version's terms: update that line, and the terms if needed, first."""
    with open(os.path.join(ROOT, "RELEASE_TERMS.md"), encoding="utf-8") as f:
        header = next((line.strip() for line in f if line.startswith("For MonoLog Vault ")), "")
    if not header.startswith(f"For MonoLog Vault {VERSION_LABEL} "):
        found = header or "it has no 'For MonoLog Vault' line"
        sys.exit(f"RELEASE_TERMS.md is for another version ({found}).\n"
                 f"Update it to 'For MonoLog Vault {VERSION_LABEL} · <release date>' (and the terms, if they "
                 f"changed) before building {VERSION_LABEL}.")


def check_release_key():
    """A released copy only accepts updates signed with the key built into it. Released without
    one it could never be told about the next version."""
    from monolog import updates
    if not updates.available():
        sys.exit("src/monolog/release_key.py holds no release key, so this build could never check for updates.\n"
                 "Make the key once with 'python packaging/release.py newkey <key file>', or build with --no-site "
                 "to try things out.")


def main():
    want_installer = TAG == "windows" and "--no-installer" not in sys.argv[1:]
    # A Windows build without its installer is a test build, not a release.
    release = "--no-site" not in sys.argv[1:] and (want_installer or TAG != "windows")
    check_release_terms()
    if release:
        check_release_key()
    liboqs = find_liboqs()
    icon = make_icon()
    env = {"MONOLOG_ROOT": ROOT, "MONOLOG_LIBOQS": liboqs, "MONOLOG_ICON": icon, "MONOLOG_VERSION": VERSION,
           "PYTHONPATH": SRC + os.pathsep + os.environ.get("PYTHONPATH", "")}
    if TAG == "windows":
        env["MONOLOG_VERSION_FILE"] = make_version_file()
    os.environ.update(env)
    print(f"[build] {TAG}: liboqs {liboqs}")
    shutil.rmtree(os.path.join(DIST, APP_NAME), ignore_errors=True)
    shutil.rmtree(os.path.join(DIST, f"{APP_NAME}.app"), ignore_errors=True)

    sys.path.insert(0, HERE)              # for third_party_notices
    import PyInstaller.__main__
    PyInstaller.__main__.run([os.path.join(HERE, "monolog.spec"), "--noconfirm", "--clean",
                              "--distpath", DIST, "--workpath", WORK])
    app_dir = os.path.join(DIST, f"{APP_NAME}.app" if TAG == "macos" else APP_NAME)
    legal_files(app_dir)
    if sign_args():
        sign(os.path.join(app_dir, f"{APP_NAME}.exe"))      # before it goes into the zip and the installer
    elif TAG == "windows":
        print("[build] not code-signed (MONOLOG_SIGN_ARGS is not set)")
    if TAG == "linux":
        linux_extras(os.path.join(DIST, APP_NAME), icon)
    if TAG == "macos":
        shutil.rmtree(os.path.join(DIST, APP_NAME), ignore_errors=True)   # the .app holds the same files
    print(f"[build] done: {DIST}")
    downloads = [archive()]
    print(f"[build] archive: {downloads[0]}")
    if want_installer:
        downloads.append(windows_installer(icon))
        print(f"[build] installer: {downloads[-1]}")
    sums = checksums(downloads)
    print(f"[build] checksums: {sums}")
    if release:
        copy_to_site(downloads, sums)
        if TAG == "windows":
            print("[build] website: then sign the update information: "
                  "python packaging/release.py sign <key file> --summary \"...\"")


if __name__ == "__main__":
    main()
