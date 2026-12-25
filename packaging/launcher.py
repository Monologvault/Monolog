"""PyInstaller entry point. Imports monolog.gui.main as a package module (not
as __main__), so its __file__ points inside monolog/gui/ and the assets path
it computes matches the bundled layout.

MONOLOG_SELFTEST=<file> makes a built app check itself instead of opening a
window: liboqs loads from the bundle, ML-DSA and ML-KEM work, Qt plugins and
assets are present, and a throwaway vault in a temp folder can be created,
written through the skewer, reopened and decrypted. It writes the report to
<file> and exits (0 = all good). The temp vault is deleted afterwards; no
keyring or network is touched. QT_QPA_PLATFORM=windows tests the real
window platform instead of the offscreen one.
"""
import os
import sys


def selftest(report_path: str) -> int:
    lines, ok = [], True

    def check(name, fn):
        nonlocal ok
        try:
            lines.append(f"PASS {name}: {fn()}")
        except Exception as exc:  # noqa: BLE001
            ok = False
            lines.append(f"FAIL {name}: {type(exc).__name__}: {exc}")

    os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
    from monolog.gui.main import LOGO, create_app

    app = create_app()

    def liboqs():
        import oqs.oqs as o
        return f"{o.oqs_version()} from {o.native()._name}"

    def mldsa():
        from monolog.crypto_core.pqc import MLDSA
        key = MLDSA()
        pub = bytes(key.generate_key("pub"))      # keys are generated on first request
        sig = key.sign(b"selftest")
        assert key.verify(b"selftest", sig, pub)
        return f"sign/verify ok ({len(sig)} B signature)"

    def mlkem():
        from monolog.crypto_core.pqc import MLKEM
        a, b = MLKEM(), MLKEM()
        ct, shared = b.encapsulate(a.generate_key("pub"))
        assert bytes(a.decapsulate(ct)) == bytes(shared)
        return "encapsulate/decapsulate ok"

    def qt():
        from PySide6.QtGui import QPixmap
        from PySide6.QtSvg import QSvgRenderer
        from monolog.gui.widgets import ASSETS
        assert not QPixmap(LOGO).isNull(), "logo missing"
        svgs = [f for f in os.listdir(ASSETS) if f.endswith(".svg")]
        assert svgs and all(QSvgRenderer(os.path.join(ASSETS, f)).isValid() for f in svgs)
        from PySide6.QtGui import QImageReader
        formats = {bytes(f).decode() for f in QImageReader.supportedImageFormats()}
        missing = {"png", "jpg", "gif", "webp", "ico", "svg", "bmp"} - formats
        assert not missing, f"image readers missing: {sorted(missing)}"
        return f"logo + {len(svgs)} SVG icons render; preview formats ok"

    def backend():
        from monolog.gui import controller  # imports the CLI module, backend, zeroconf, keyring
        from monolog.gui.window import MainWindow
        MainWindow()
        return f"controller + window build; vaults in {controller.VAULTS_DIR}"

    def vault():
        # Create, ingest through the skewer (as the app does), lock, reopen
        # with the password, decrypt, compare. Exercises file locking, Argon2id,
        # AES-GCM and sqlite inside the bundle.
        import shutil
        import tempfile
        from monolog.daemons import TaSkewer
        from monolog.orchestrator import VaultManager
        from monolog.system import LocalOpcodes
        tmp = tempfile.mkdtemp(prefix="monolog_selftest_")
        try:
            path, src = os.path.join(tmp, "selftest.scaf"), os.path.join(tmp, "plain.bin")
            data = os.urandom(300_000)
            with open(src, "wb") as f:
                f.write(data)
            m = VaultManager(path)
            m.create_new_vault("selftest-master", "1234")
            m.lock_vault()
            m = VaultManager(path)
            m.unlock_hash("selftest-master", "1234")
            m.boot_vault()
            m.skewer = TaSkewer(m)
            m.skewer.push(LocalOpcodes.LOCAL_INGEST, source_path=src, virtual_path="/plain.bin")
            m.skewer.task_queue.join()
            m.skewer.stop()
            (uuid, v_ts), = m.vaultdb.get_active_files()
            out = bytearray()
            m.decrypt_file(uuid, v_ts, out.extend)
            m.lock_vault()
            assert bytes(out) == data, "decrypted file differs"
            return "create, ingest via skewer, reopen, decrypt ok"
        finally:
            shutil.rmtree(tmp, ignore_errors=True)

    for name, fn in (("liboqs", liboqs), ("ML-DSA", mldsa), ("ML-KEM", mlkem), ("Qt", qt),
                     ("backend", backend), ("vault", vault)):
        check(name, fn)
    lines.append(f"frozen={getattr(sys, 'frozen', False)} python={sys.version.split()[0]}")
    with open(report_path, "w", encoding="utf-8") as f:
        f.write("\n".join(lines) + "\n")
    app.quit()
    return 0 if ok else 1


if os.environ.get("MONOLOG_SELFTEST"):
    sys.exit(selftest(os.environ["MONOLOG_SELFTEST"]))

# The uninstaller runs one of these before deleting the program files: remove
# everything MonoLog keeps on this device except vaults and their ledgers, or
# only temporary leftovers (see monolog/cleanup.py). No window opens.
if "--purge-local-data" in sys.argv[1:]:
    from monolog.cleanup import purge_local_data
    purge_local_data()
    sys.exit(0)
if "--purge-temp-data" in sys.argv[1:]:
    from monolog.cleanup import purge_temp_data
    purge_temp_data()
    sys.exit(0)

from monolog.gui.main import main  # noqa: E402

sys.exit(main())
