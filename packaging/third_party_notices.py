"""Write THIRD_PARTY_NOTICES.md from what a PyInstaller build actually ships.

    .venv/Scripts/python.exe packaging/third_party_notices.py            (after a build)
    .venv/Scripts/python.exe packaging/third_party_notices.py --out PATH

packaging/build.py runs this after PyInstaller and copies the result into the
app folder. Run it by hand only to refresh the copy at the top of the
repository, with the same venv the build used, and commit the result.

How the list is made:
  * PyInstaller's archive table of contents (build/pyinstaller/<os>/monolog/PYZ-00.toc)
    and the folders in dist/<os>/MonoLog/_internal give the top-level modules
    that really ship (modules the spec excludes, such as PIL, never appear);
  * importlib.metadata maps each module to its pip distribution, whose
    license files (inside its .dist-info) are copied word for word;
  * parts pip does not describe are added from their own files: the Python
    runtime (LICENSE.txt of the base install), liboqs (its source tree), the
    PyInstaller bootloader, Qt (via PySide6) and the Microsoft C runtime.
It exits with an error if any shipped component is under the GPL with no
LGPL alternative, so that each such component gets a deliberate license
review before it ships (GPL-2.0-only code, for one, cannot be combined with
MonoLog Vault's AGPL-3.0-or-later).
"""
import argparse
import hashlib
import importlib.metadata as md
import os
import platform
import sys

HERE = os.path.dirname(os.path.abspath(__file__))
ROOT = os.path.dirname(HERE)
LICENSES = os.path.join(HERE, "licenses")
TAG = {"Windows": "windows", "Linux": "linux", "Darwin": "macos"}[platform.system()]

# Modules that map to more than one distribution, or to none, on purpose.
MODULE_DIST = {
    "PySide6": ["PySide6_Essentials"],   # Addons / Pdf / WebEngine are installed but their Qt modules are dropped
    "oqs": ["liboqs-python"],            # an unrelated PyPI package is also called "oqs"; it is never shipped
    "win32": ["pywin32"], "win32con": ["pywin32"], "winerror": ["pywin32"], "pywin32_system32": ["pywin32"],
    "_distutils_hack": ["setuptools"],
}
NOT_THIRD_PARTY = {"monolog", "_pyi_rth_utils", "_oqs"}   # our code, PyInstaller's own hook helper, liboqs (native, below)
# pywin32's wheel carries licenses for parts we do not ship (Pythonwin, Scintilla, MAPI, adodbapi).
# PySide6's wheels carry only a note about Qt's commercial license, which MonoLog does not use;
# their LGPL-3.0 and GPL-3.0 texts are added from packaging/licenses/ instead.
ONLY_FILES = {"pywin32": ("win32/License.txt",), "PySide6_Essentials": (), "shiboken6": ()}

SOURCE_URL = {   # where the exact source of each copyleft component can be had
    "PySide6_Essentials": "https://code.qt.io/cgit/pyside/pyside-setup.git (tag v{v}) and https://download.qt.io/official_releases/QtForPython/",
    "shiboken6": "https://code.qt.io/cgit/pyside/pyside-setup.git (tag v{v})",
    "zeroconf": "https://github.com/python-zeroconf/python-zeroconf (tag {v}) and https://pypi.org/project/zeroconf/{v}/#files",
    "tqdm": "https://github.com/tqdm/tqdm (tag v{v}) and https://pypi.org/project/tqdm/{v}/#files",
}


def read(path):
    with open(path, encoding="utf-8", errors="replace") as f:
        return f.read().replace("\r\n", "\n").strip("\n")


def shipped_modules(toc_path, internal):
    import ast
    toc = ast.literal_eval(read(toc_path))
    tops = {e[0].split(".")[0] for e in toc[-1] if isinstance(e, tuple)}
    tops |= {n for n in os.listdir(internal)
             if os.path.isdir(os.path.join(internal, n)) and not n.endswith(".dist-info")}
    return sorted(t for t in tops if t not in sys.stdlib_module_names and t not in NOT_THIRD_PARTY)


def distributions(modules):
    p2d = md.packages_distributions()
    dists, unknown = set(), []
    for m in modules:
        found = MODULE_DIST.get(m) or p2d.get(m)
        if found:
            dists.update(found)
        else:
            unknown.append(m)
    return sorted(dists, key=str.lower), unknown


def license_name(meta):
    expr = meta.get("License-Expression")
    if expr:
        return expr.strip()
    lic = (meta.get("License") or "").strip()
    if lic and "\n" not in lic and len(lic) < 80:
        return lic
    classifiers = [c.split("::")[-1].strip() for c in meta.get_all("Classifier") or []
                   if c.startswith("License ::") and "Proprietary" not in c]
    if classifiers:
        return " / ".join(classifiers)
    return lic.splitlines()[0][:60] if lic else "see text"


def home_url(meta):
    for entry in meta.get_all("Project-URL") or []:
        label, _, url = entry.partition(",")
        if label.strip().lower() in ("source", "source code", "repository", "homepage", "home", "github"):
            return url.strip()
    return (meta.get("Home-page") or "").strip() or f"https://pypi.org/project/{meta['Name']}/"


def license_files(dist):
    out = []
    for f in md.files(dist) or []:
        p = str(f).replace("\\", "/")
        name = p.rsplit("/", 1)[-1].upper()
        if ".dist-info/" not in p or not name.startswith(("LICEN", "COPYING", "NOTICE", "AUTHORS")):
            continue
        if dist in ONLY_FILES and not p.endswith(ONLY_FILES[dist]):
            continue
        out.append((p.split(".dist-info/", 1)[1], read(f.locate())))
    return out


def is_gpl_only(name):
    """True for GPL with no LGPL choice. 'LGPL-3.0-only OR GPL-2.0-only' is fine: we take the LGPL."""
    n = name.upper()
    return "GPL" in n and "LGPL" not in n and "LESSER" not in n


def find_liboqs_source():
    """liboqs's source tree (for its license files), from the DLL liboqs-python loads."""
    env = os.environ.get("MONOLOG_LIBOQS_SRC")
    if env:
        return env
    try:
        import oqs.oqs as o
        path = os.path.dirname(o.native()._name)
    except Exception:
        return None
    for _ in range(6):
        if os.path.isfile(os.path.join(path, "LICENSE.txt")) and os.path.isdir(os.path.join(path, "src", "kem")):
            return path
        path = os.path.dirname(path)
    return None


def source_version(src):
    """The version a liboqs source tree builds, from its CMakeLists.txt."""
    import re
    text = read(os.path.join(src, "CMakeLists.txt"))
    part = {k: (re.search(rf'set\(OQS_VERSION_{k} "?([^")]*)"?\)', text) or [None, ""])[1]
            for k in ("MAJOR", "MINOR", "PATCH", "PRE_RELEASE")}
    return f"{part['MAJOR']}.{part['MINOR']}.{part['PATCH']}{part['PRE_RELEASE']}"


def liboqs_texts(src):
    """liboqs's MIT license, then each different license found in its third-party subfolders."""
    if not src:
        return [("LICENSE.txt", read(os.path.join(LICENSES, "liboqs-LICENSE.txt")))], False
    texts = [("LICENSE.txt", read(os.path.join(src, "LICENSE.txt")))]
    groups = {}
    for d, _, files in sorted(os.walk(os.path.join(src, "src"))):
        for f in sorted(files):
            if f.upper().startswith(("LICENSE", "COPYING")):
                p = os.path.join(d, f)
                text = read(p)
                key = hashlib.sha1(" ".join(text.split()).encode()).hexdigest()
                groups.setdefault(key, [text, []])[1].append(os.path.relpath(d, src).replace("\\", "/"))
    for text, dirs in groups.values():
        shown = ", ".join(dirs[:6]) + (f" and {len(dirs) - 6} more" if len(dirs) > 6 else "")
        texts.append((f"applies to {shown}", text))
    return texts, True


def python_license():
    for name in ("LICENSE.txt", "LICENSE"):
        for base in (sys.base_prefix, sys.prefix):
            p = os.path.join(base, name)
            if os.path.isfile(p):
                return read(p)
    raise SystemExit("[notices] could not find Python's LICENSE.txt")


def pyinstaller_license():
    for f in md.files("pyinstaller") or []:
        if str(f).replace("\\", "/").endswith("licenses/COPYING.txt") or str(f).endswith("COPYING.txt"):
            return read(f.locate())
    raise SystemExit("[notices] could not find PyInstaller's COPYING.txt")


def fence(text):
    ticks = "````" if "```" in text else "```"
    return f"{ticks}text\n{text}\n{ticks}"


def build(toc, internal):
    modules = shipped_modules(toc, internal)
    dists, unknown = distributions(modules)
    if unknown:
        raise SystemExit(f"[notices] no distribution found for shipped modules: {unknown}. "
                         "Add them to MODULE_DIST or NOT_THIRD_PARTY.")

    rows, texts, problems = [], {}, []

    def add_text(owner, label, text):
        key = hashlib.sha1(" ".join(text.split()).encode()).hexdigest()
        entry = texts.setdefault(key, {"text": text, "owners": []})
        entry["owners"].append(f"{owner} ({label})" if label else owner)
        return key

    for d in dists:
        meta = md.metadata(d)
        name, version = meta["Name"], meta["Version"]
        lic = license_name(meta)
        if is_gpl_only(lic):
            problems.append(f"{name} {version}: {lic}")
        files = license_files(d)
        if not files and d not in ONLY_FILES:
            problems.append(f"{name} {version}: no license file in its .dist-info")
        for label, text in files:
            add_text(f"{name} {version}", label, text)
        rows.append((name, version, lic, home_url(meta)))

    py = platform.python_version()
    add_text(f"Python {py}", "LICENSE.txt", python_license())
    rows.append(("Python runtime and standard library", py,
                 "PSF-2.0 (+ OpenSSL Apache-2.0, libffi MIT, SQLite public domain, bzip2, xz, zlib: see its text)",
                 "https://www.python.org/downloads/source/"))

    import oqs.oqs as o
    oqs_ver = o.oqs_version()
    src = find_liboqs_source()
    if src and source_version(src) != oqs_ver:
        raise SystemExit(f"[notices] the shipped liboqs is {oqs_ver}, but the source tree at {src} is "
                         f"{source_version(src)}. Point MONOLOG_LIBOQS_SRC at the liboqs {oqs_ver} source "
                         "(and build oqs.dll from that same tree).")
    lib_texts, complete = liboqs_texts(src)
    for label, text in lib_texts:
        add_text(f"liboqs {oqs_ver}", label, text)
    rows.append(("liboqs (native library, `_oqs/`)", oqs_ver,
                 "MIT; parts CC0-1.0, Apache-2.0, public domain", "https://github.com/open-quantum-safe/liboqs"))

    pyi = md.version("pyinstaller")
    add_text(f"PyInstaller {pyi} bootloader", "COPYING.txt", pyinstaller_license())
    rows.append(("PyInstaller bootloader (`MonoLog.exe` launcher)", pyi,
                 "GPL-2.0-or-later WITH Bootloader-exception", "https://github.com/pyinstaller/pyinstaller"))

    qt = md.version("PySide6_Essentials")
    for label, file in (("LGPL-3.0", "LGPL-3.0.txt"), ("GPL-3.0, which LGPL-3.0 builds on", "GPL-3.0.txt")):
        add_text(f"Qt {qt}, PySide6 {qt}, shiboken6 {qt}", label, read(os.path.join(LICENSES, file)))
    rows.append(("Qt libraries (`Qt6Core`, `Qt6Gui`, `Qt6Widgets`, `Qt6Svg` and plugins)", qt,
                 "LGPL-3.0-only", "https://download.qt.io/official_releases/qt/"))
    if "tqdm" in [r[0] for r in rows]:
        add_text("tqdm", "MPL-2.0 full text", read(os.path.join(LICENSES, "MPL-2.0.txt")))
    if TAG == "windows":
        rows.append(("Microsoft Visual C++ and Universal C runtime (`VCRUNTIME140*.dll`, `MSVCP140*.dll`, "
                     "`ucrtbase.dll`, `api-ms-win-*.dll`)", "", "Microsoft redistributable; see the Python text",
                     "https://learn.microsoft.com/cpp/windows/redistributing-visual-cpp-files"))

    if problems:
        raise SystemExit("[notices] license problems:\n  " + "\n  ".join(problems))
    return rows, texts, complete, qt


def render(rows, texts, complete, qt):
    from monolog import __version__
    out = [f"""# Third-party notices

MonoLog Vault's own code is licensed under the GNU Affero General Public License, version 3 or later
(see `LICENSE` and `NOTICE.md`). That license covers **only MonoLog Vault's code**. The MonoLog Vault
app also contains the third-party components listed below. Each keeps its own license, and nothing
in MonoLog Vault's license limits the rights those licenses give you.

This file is generated by `packaging/third_party_notices.py` from what the build actually ships,
and a copy is placed next to `MonoLog.exe` in every build. It describes MonoLog Vault {__version__}.

## License compatibility

- **No component is licensed only under the GPL.** PySide6, shiboken6 and Qt are offered under
  LGPL-3.0, GPL-2.0 or GPL-3.0. MonoLog Vault uses them under **LGPL-3.0**.
- **PyInstaller's bootloader** is GPL-2.0-or-later with the *Bootloader Exception*. The exception
  allows it to be shipped with programs under any license.
- **LGPL components** are PySide6, shiboken6, the Qt libraries (all LGPL-3.0) and zeroconf
  (LGPL-2.1-or-later). They are used unmodified, and each is shipped as separate files in the
  app's `_internal` folder:
  - Qt is in `Qt6*.dll` and `PySide6\\plugins\\`.
  - PySide6 and shiboken6 are in `PySide6\\` and `shiboken6\\`.
  - zeroconf is in `zeroconf\\`.

  You may replace any of them with your own modified build of the same version. MonoLog Vault loads them
  through Python's normal import mechanism. Nothing in MonoLog Vault's license stops you from modifying
  these components for your own use, replacing them, or reverse engineering MonoLog Vault to debug such
  modifications.
- **Source code for the LGPL and MPL components** is available here:""",
    ]
    for dist in ("PySide6_Essentials", "shiboken6", "zeroconf", "tqdm"):
        for r in rows:
            if r[0].lower().replace("-", "_") == dist.lower():
                out.append(f"  - {r[0]} {r[1]}: {SOURCE_URL[dist].format(v=r[1])}")
    out.append(f"  - Qt {qt}: https://download.qt.io/official_releases/qt/ (the `qt-everywhere-src` archive "
               f"for {qt}, or the qtbase and qtsvg modules)")
    out.append("""
  For three years after each MonoLog Vault release, we will also send you the exact source of these
  components as shipped in that release, on request. Contact details are in `NOTICE.md`.
- **tqdm** is MPL-2.0 for most files and MIT for some. It is used unmodified, and its source is
  linked above.
- **Qt's own third-party code.** The Qt libraries include code from other projects, such as
  double-conversion, PCRE2, zlib, libpng, libjpeg, FreeType, HarfBuzz and md4c. Each Qt module
  lists them with their licenses at <https://doc.qt.io/qt-6/licenses-used-in-qt.html>.""")
    if not complete:
        out.append("- liboqs: only its main MIT license is included below. Its source tree was not found when "
                   "this file was generated, so its subfolder licenses are missing. Regenerate with "
                   "MONOLOG_LIBOQS_SRC set.")

    out.append("\n## Components\n")
    out.append("| Component | Version | License | Source |")
    out.append("|---|---|---|---|")
    for name, ver, lic, url in sorted(rows, key=lambda r: r[0].lower()):
        out.append(f"| {name} | {ver} | {lic} | {url} |")

    out.append("\n## License texts\n")
    out.append("Each different text appears once, followed by the components it applies to.\n")
    for n, entry in enumerate(texts.values(), 1):
        owners = sorted(set(entry["owners"]), key=str.lower)
        out.append(f"### {n}. " + "; ".join(owners[:4]) + (f"; and {len(owners) - 4} more" if len(owners) > 4 else ""))
        if len(owners) > 4:
            out.append("\nApplies to: " + "; ".join(owners) + ".")
        out.append("")
        out.append(fence(entry["text"]))
        out.append("")
    return "\n".join(out).rstrip() + "\n"


def main(argv=None):
    ap = argparse.ArgumentParser(description=__doc__.split("\n")[0])
    ap.add_argument("--toc", default=os.path.join(ROOT, "build", "pyinstaller", TAG, "monolog", "PYZ-00.toc"))
    ap.add_argument("--internal", default=os.path.join(ROOT, "dist", TAG, "MonoLog", "_internal"))
    ap.add_argument("--out", default=os.path.join(ROOT, "THIRD_PARTY_NOTICES.md"))
    args = ap.parse_args(argv)
    for p in (args.toc, args.internal):
        if not os.path.exists(p):
            raise SystemExit(f"[notices] {p} not found: run packaging/build.py first")
    sys.path.insert(0, os.path.join(ROOT, "src"))
    text = render(*build(args.toc, args.internal))
    with open(args.out, "w", encoding="utf-8", newline="\n") as f:
        f.write(text)
    print(f"[notices] wrote {args.out}")
    return args.out


if __name__ == "__main__":
    main()
