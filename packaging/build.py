"""Build the MonoLog desktop app with PyInstaller (and, on Windows, its installer).

    .venv/Scripts/python.exe packaging/build.py      (Windows)
    .venv/bin/python packaging/build.py              (Linux, macOS)

PyInstaller cannot cross-compile: each system builds its own app, so run
this once on Windows, once on Linux and once on a Mac. Output:

    dist/windows/MonoLog/MonoLog.exe     (+ _internal/), MonoLog-windows.zip (portable)
                                          and MonoLog-Setup-<version>-preview.exe (installer)
    dist/linux/MonoLog/MonoLog           (+ monolog.desktop, monolog.png), and .tar.gz
    dist/macos/MonoLog.app                and MonoLog-macos.zip

Every build also gets PREVIEW_TERMS.md, LICENSE.md and a freshly generated
THIRD_PARTY_NOTICES.md next to the app (packaging/third_party_notices.py). The
installer's 'I accept' page shows the preview terms followed by the license.

Needs: requirements-dev.txt in the venv, and a working liboqs (the same one
`import oqs` uses on this machine; it is copied into the app). The Windows
installer also needs Inno Setup 6 (winget install JRSoftware.InnoSetup);
without it the build stops after the zip. --no-installer skips that step.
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
from monolog import APP_NAME, APP_TITLE, COPYRIGHT, LICENSE, __version__ as VERSION  # noqa: E402

TAG = {"Windows": "windows", "Linux": "linux", "Darwin": "macos"}[platform.system()]
# MONOLOG_DIST overrides the output folder (e.g. while dist/ is in use by a running copy).
DIST = os.environ.get("MONOLOG_DIST") or os.path.join(ROOT, "dist", TAG)
WORK = os.path.join(ROOT, "build", "pyinstaller", TAG)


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
      StringStruct('CompanyName', 'MonoLog Vault'),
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
    """LICENSE.md and THIRD_PARTY_NOTICES.md go next to the app in every build.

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
    for src in (os.path.join(ROOT, "PREVIEW_TERMS.md"), os.path.join(ROOT, "LICENSE.md"), notices):
        shutil.copy2(src, dest)


def installer_terms() -> str:
    """The one text the installer's "I accept" page shows: the preview terms, then the license.

    Inno Setup reads a .txt as UTF-8 only when it starts with a byte order mark.
    """
    path = os.path.join(WORK, "installer_terms.txt")
    with open(os.path.join(ROOT, "PREVIEW_TERMS.md"), encoding="utf-8") as f:
        terms = f.read().strip()
    with open(os.path.join(ROOT, "LICENSE.md"), encoding="utf-8") as f:
        license_text = f.read().strip()
    with open(path, "w", encoding="utf-8-sig", newline="\r\n") as f:
        f.write(f"{terms}\n\n\n{'=' * 72}\n\n{license_text}\n")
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
                    f"/DAppTitle={APP_TITLE}",
                    f"/DAppCopyright={COPYRIGHT}",
                    f"/DSourceDir={os.path.join(DIST, APP_NAME)}",
                    f"/DOutputDir={DIST}",
                    f"/DIconFile={icon}",
                    f"/DTermsFile={installer_terms()}",
                    ISS], check=True)
    return os.path.join(DIST, f"{APP_NAME}-Setup-{VERSION}-preview.exe")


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


def main():
    want_installer = TAG == "windows" and "--no-installer" not in sys.argv[1:]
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
    print(f"[build] checksums: {checksums(downloads)}")


if __name__ == "__main__":
    main()
