# MonoLog

An offline-first, post-quantum encrypted file vault. Everything you store lives inside a single
`.scaf` container file (encrypted, versioned, append-only), and devices keep their copies in sync
directly over the local network. There is no server and no cloud account.

MonoLog has two front ends over the same backend:

- **`src/monolog/gui/`**: the desktop app (PySide6), *MonoLog - Experimental Preview Build*.
- **`src/monolog/cli.py`**: the command-line app.

They are fully compatible: a vault, a pairing or a sync works the same from either, and the
desktop app on one laptop syncs with the CLI on another.

**Download:** the Windows installer is on [monologvault.org](https://monologvault.org) and on this
repository's Releases page. It installs for your account only (no administrator rights) into
`%LOCALAPPDATA%\Programs\MonoLog`, and uninstalling never deletes your vaults.

> **Preview build. Not independently security-audited. Don't use it as the only copy of important
> data.**
>
> The crypto uses standard primitives: NIST FIPS 203/204, AES-256-GCM and Argon2id. Even so, some
> known protocol weaknesses are still open, including serious ones. Neither the design nor the
> implementation has been reviewed by anyone independent. See [`SECURITY.md`](SECURITY.md) for the
> full list and for how to report a vulnerability privately.

**License:** source-available under the [PolyForm Noncommercial License 1.0.0](LICENSE.md). It is
free for personal, educational, research and other noncommercial use. Commercial use needs a
separate license: see [License](#license).

---

## What it does

- **One file per vault.** A `.scaf` container holds the encrypted file chunks, the encrypted
  metadata map and the wrapped data key. Its sync ledger sits next to it as `<name>.enc`.
- **Two-secret key derivation.** A Master Password and a numeric PIN are chained through two
  Argon2id passes (the PIN derives the salt for the password's KDF), so the key needs both.
- **Versioned, append-only storage.** Files are addressed by `(UUIDv7, version timestamp)`. Edits
  and deletes never overwrite data; deleted files and old versions stay restorable until you
  defragment.
- **Ghost Mode editing.** Opening a file decrypts it to a temporary folder, launches your default
  app, re-ingests your edits as a new version, then overwrites and deletes the temporary copy.
  *While a file is open, its plaintext is on disk in that temporary folder.*
- **Post-quantum peer sync.** Devices find each other over mDNS. A new device pairs by confirming
  a 6-digit PIN; trusted devices then authenticate each sync with ML-DSA signatures over fresh
  nonces, agree a session key with ML-KEM, and exchange only what the other side is missing.
- **Clone to a new device.** A device with no vault can download a full copy from a device in
  Pairing Mode and set its own passwords for it.
- **Vault-bound trust.** A peer is trusted for a specific vault, identified by a `VAULT_ID`
  derived from the data key. Devices with different vaults never sync.
- **Key rotation and severance.** Rotating the master key re-encrypts all live data under a new
  data key, which changes the `VAULT_ID` and cuts off every previously paired device. Devices can
  also be flagged as compromised, so their copy self-destructs the next time they connect.

---

## Running from source

Requires **Python 3.10+** (3.11 is what it is developed on).

```bash
python -m venv .venv
.venv\Scripts\activate                # Windows
# source .venv/bin/activate           # macOS / Linux
pip install -r requirements.txt       # pinned, tested versions
pip install -e . --no-deps            # makes the `monolog` package importable from src/
```

Install `liboqs-python` exactly as `requirements.txt` pins it, and never run `pip install oqs`. A
PyPI package named `oqs` exists, but it is unrelated, and it overwrites liboqs-python's files.

### liboqs

`liboqs-python` is only a binding: it needs the `liboqs` shared library. Build it once:

```bash
git clone --depth 1 --branch 0.15.0 https://github.com/open-quantum-safe/liboqs
cmake -S liboqs -B liboqs/build -DBUILD_SHARED_LIBS=ON -DOQS_USE_OPENSSL=OFF -DOQS_BUILD_ONLY_LIB=ON
cmake --build liboqs/build --config Release
```

Then put the folder that holds `oqs.dll` / `liboqs.so` / `liboqs.dylib` on `PATH` (Windows) or
point `OQS_INSTALL_PATH` at the install prefix. If `liboqs-python` finds nothing it tries to
download and build liboqs itself. liboqs 0.14 and 0.15 interoperate (tested both ways).

### Run the desktop app

```bash
python -m monolog          # or just `monolog`
```

### Run the CLI

```bash
python -m monolog.cli      # or just `monolog-cli`
```

From a checkout, both keep their working files (`Vaults/`, the ledgers) in the repository root,
which git ignores. The installed app uses `~/MonoLog` instead; `MONOLOG_HOME` overrides either
(see `src/monolog/paths.py`). The desktop app can also create, open and list vaults anywhere on disk.

---

## The desktop app (`src/monolog/gui/`)

| Where | What |
| --- | --- |
| **Home page** | Your vaults as tiles or as a list (toggle at the top right, remembered). **+** creates a vault wherever you choose to save it; the folder button opens an existing `.scaf`; the link button clones a vault from a peer. Right-click a vault: *Open*, *Show in folder*, *Remove from Home* (forgets it, the file stays), *Delete vault* (deletes the vault and its ledger; not a secure wipe). |
| **File menu** | *Lock and Close Vault*, *Change Vault Password*, *Defragment Vault*, *Restore Deleted Files*, *Exit MonoLog*. |
| **Home tab** | Ingest files or folders (or drag and drop them), new folder, open (Ghost Mode), export, rename (F2), move to Recycle Bin, *Restore Deleted*, and *Exit Vault* (locks and returns to the Home page; MonoLog stays open). Click and drag in the list to select with a box. Selecting an image shows a preview. |
| **Mesh tab** | Auto-Sync (highlighted when paused), Pairing Mode (10 minutes), Connect to Peer (pair, sync, unpair), Trusted Devices (nickname, pause, revoke, arm or disarm the compromised-device wipe), Sync Ledger. |

Behaviour worth knowing:

- **Passwords.** New and cloned vaults need a master password of at least 5 characters and a PIN
  of at least 4 digits. Existing vaults open with whatever they were created with.
- **Auto-lock.** The vault locks after 10 minutes without input. Locking saves open Ghost Mode
  edits and lets queued writes finish first.
- **Single writer.** Every change to a vault goes through the backend's `TaSkewer` queue, exactly
  as in the CLI. The GUI never writes vault data itself.
- **Crash recovery.** If a vault does not open but the password is right, the app checks the
  crash-recovery backups next to it (`.ahs`, `.als`, `.ams`). It first dry-runs them in memory,
  and only if the vault then decrypts does it apply them with `VaultIO.rescue_vault()`. The used
  backups are kept as `*.restored`. A wrong password never triggers a write.
- **Previews.** Image previews are decrypted into memory only, never to disk. The decrypted buffer
  is zeroed after decoding, and the thumbnail is cleared on lock.
- **Network port.** If port 65432 is taken by another program, the app listens on another port.
  Peers find the port through mDNS. The CLI has no such fallback.

### Packaged builds and the Windows installer

```bash
pip install -r requirements-dev.txt          # PyInstaller and Pillow
winget install JRSoftware.InnoSetup          # Windows only, for the installer
python packaging/build.py                    # --no-installer to skip the Setup.exe
```

This builds a standalone app with PyInstaller into `dist/windows`, `dist/linux` or `dist/macos`
(plus a zip or tar.gz). On Windows it then wraps that folder with Inno Setup
(`packaging/windows/monolog.iss`) into `dist/windows/MonoLog-Setup-<version>-preview.exe`. It
bundles the liboqs library this machine uses. PyInstaller cannot cross-compile, so run it once on
each system. The packaged app keeps its vaults and its log (`monolog.log`) in `~/MonoLog`; set
`MONOLOG_HOME` to use another folder. The installer and the macOS build are not code-signed yet:
Windows SmartScreen warns before the installer runs, and on macOS you open the app with
right-click → Open the first time. macOS also asks for Local Network permission, which sync needs.

The version number lives in one place, `src/monolog/__init__.py`.

---

## Two devices

1. Same code, same `requirements.txt` on both, `SV_NODE` unset, and both on the same Wi-Fi.
   Phone hotspots and guest networks often isolate clients and block mDNS.
2. Allow Python (or the packaged MonoLog) through the firewall when the OS asks.
3. On the device that has the vault: turn on **Pairing Mode**.
4. On the new device: **Clone from Peer** (GUI) or option 3 (CLI). Pick the device, and type the
   PIN shown on the new device into the device in Pairing Mode. Then set the new copy's passwords.
5. From then on, **Connect to Peer → Sync**, or leave Auto-Sync running (every 15 s).

### Two nodes on one machine (testing)

Set `SV_NODE` before launching. It offsets the port, namespaces the keyring identity and gives each
node its own trusted-devices database:

```powershell
$env:SV_NODE = "2"; python -m monolog.cli    # listens on 65433, separate identity
```

---

## Architecture

### The `.scaf` container

```
Bytes 0   - 22    Zone 0  Header     "SCAF" magic, version (major/minor/patch), 16-byte KDF salt
Bytes 23  - 82    Zone 1  Lockbox    12-byte IV + 48-byte AES-GCM wrapped DEK
Bytes 83  - 126   Zone 2  Pointer    Encrypted (offset, length) of the metadata map
Bytes 127 - EOF   Zone 3  Stream     Encrypted file chunks, then the encrypted metadata map
```

The KEK (from your two secrets) only unwraps the DEK in Zone 1. The DEK encrypts everything else:
chunks, the metadata map, the pointer and the sync ledger. Changing the password re-wraps the DEK
and touches nothing else.

Before rewriting Zones 0, 1 or 2, `VaultIO` saves the old bytes to a sidecar next to the vault
(`.ahs`, `.als`, `.ams`) and deletes it after the write is fsynced. `VaultIO.rescue_vault()`
restores them. The CLI never calls it; the desktop app does, as described above.

### Metadata

- `VaultMap`: a msgpack dictionary from a `(uuid, v_ts)` file ID to its chunk list (`iv`,
  `start`, `end`). This is what gets encrypted into Zone 3.
- `VaultDatabase`: an in-memory SQLite index over the same records, for lookups by path and
  folder. It never touches disk.

### Packages

| Package | Role |
| --- | --- |
| `monolog.crypto_core` | Argon2id KDF, AES-256-GCM, SHA3-256 hashing, ML-DSA / ML-KEM wrappers, SAS PIN |
| `monolog.system` | `.scaf` byte-level I/O, Ghost Mode files, keyring identity, opcodes, transfer progress |
| `monolog.vaultmap` | Encrypted metadata map and the in-memory SQLite index |
| `monolog.orchestrator` | `VaultManager` (lifecycle, ingest, rename, delete, restore) and `VaultDynamicManager` (vacuum, key rotation, password change, clone transfer, self-destruct) |
| `monolog.daemons` | `TaSkewer` (single-writer task queue), `SyncLedger`, `AutoSyncDaemon`, `Defragmentation` |
| `monolog.network` | `NetworkWorker` (pairing, clone, sync), mDNS discovery, transport framing, trusted-devices database |

All vault mutations are pushed onto **TaSkewer**, one background thread that serialises writes
against the vault's I/O lock. Local operations use the `Q1xxx` / `Q3xxx` opcodes, and network
writes use `Q2xxx` (see `src/monolog/system/opcodes.py`).

### Sync protocol

Every message is `[4-byte length][5-byte opcode][payload]`. Once a session key exists, the opcode
and payload travel inside AES-256-GCM. The opcodes are documented in `src/monolog/system/opcodes.py`;
the full reference is `docs/guidebooks/Network-Specification-v4.0.txt`.

1. **Discovery.** Devices advertise `_monolog-sync._tcp` (and `_monolog-pair._tcp` in Pairing
   Mode) with their identity hash and port.
2. **Liveness.** The client sends `PING` with random bytes and the server echoes them in `PONG`.
3. **Trusted device → sync.** The two sides exchange signed nonces (ML-DSA) and agree a session key
   with ML-KEM. Each proves it holds the same vault, then they swap encrypted ledgers. An auditor
   compares `(data_ts, meta_ts, is_deleted)` per file and pulls only newer records. Concurrent
   edits fork into a conflicted copy instead of losing a version.
4. **Unknown device → pairing** (only while the other side is in Pairing Mode). The sides
   exchange public keys and device info. Both derive a 6-digit PIN from the two public keys; the
   joining device shows it and the user types it on the device in Pairing Mode. A cloning device
   then receives the ledger, the vault and its DEK, wrapped under an ML-KEM shared secret.
5. A vault binds at most **5** devices; a sixth gets `PAIR_FULL`.

Device identity is an ML-DSA keypair in the OS credential store (Windows Credential Manager, macOS
Keychain, Secret Service on Linux), split into base64 chunks to fit keyring value limits. The
trusted-devices database (`known_devices.db`) lives in the system temp folder.

### Cryptographic summary

| Purpose | Primitive |
| --- | --- |
| Key derivation | Argon2id, chained twice (PIN → salt, password → KEK), 64 MiB / 2 iterations / 4 lanes |
| Data encryption | AES-256-GCM, random 96-bit IV per 2 MiB chunk |
| Hashing | SHA3-256 |
| Device identity | ML-DSA-65 (NIST FIPS 204) |
| Key exchange | ML-KEM-1024 (NIST FIPS 203) |
| Pairing PIN | HKDF-SHA3-256 over the sorted public keys, reduced to 6 digits |
| Vault identity | `SHA3-256(b"MONOLOG_VAULT_ID:" + DEK)` |

Keys in RAM are kept in `bytearray`s and zeroed on lock.

---

## Repository layout

```
LICENSE.md                   PolyForm Noncommercial 1.0.0, with the commercial-licensing contact
PREVIEW_TERMS.md             Experimental Preview Terms and Conditions (accepted in the installer)
THIRD_PARTY_NOTICES.md       Licenses of everything bundled in the app (generated by the build)
SECURITY.md                  Reporting vulnerabilities, known issues, Python memory limitations
CONTRIBUTING.md              How to help (no outside pull requests during the preview)
src/monolog/                 The Python package (what gets installed and packaged)
  __init__.py                Version and app title (the single source for both)
  __main__.py                `python -m monolog` starts the desktop app
  paths.py                   Where working files live (repo root, ~/MonoLog or MONOLOG_HOME)
  cli.py                     Command-line app
  crypto_core/ daemons/ network/ orchestrator/ system/ vaultmap/   Backend (see Architecture)
  gui/                       Desktop app (PySide6); gui/assets/ holds icons, fonts and the logo
packaging/                   PyInstaller spec, launcher, build script, third_party_notices.py
  windows/                   Inno Setup installer script and the notice it shows
  licenses/                  GPL/LGPL/MPL and liboqs texts the notices generator needs
legacy/                      Earlier CLIs (app.py, app2.py, app3.py), kept for reference
benchmarks/                  bench_app.py (ingest + encrypted sync), bench_raw.py (raw TCP baseline)
  results/  evaluations/     Benchmark results, current and older
docs/                        Guidebooks, network specification, security review, release notes
branding/                    Full-size logo (.png, .xcf); the build makes the icons from it
pyproject.toml               Package metadata and the `monolog` / `monolog-cli` commands
requirements.txt             Pinned runtime dependencies
requirements-dev.txt         Plus PyInstaller and Pillow, for building
```

Git-ignored: virtual environments, `build/`, `dist/`, `Vaults/`, `*.scaf` and its side files,
`*.db`, `*.log`, private keys and benchmark scratch folders.

---

## Benchmarks

Both benchmarks sweep file sizes from 8 KB to 128 MB (x4 steps, 500 files each by default) and
delete each step's data before the next. At the default plan the largest step alone is 64 GB on
each laptop; both scripts check free disk space first.

```bash
python benchmarks/bench_raw.py server          # receiver
python benchmarks/bench_raw.py client [--files 500] [--sizes 8K,32K,128K,512K,2M,8M,32M,128M]
python benchmarks/bench_app.py                 # interactive: pair, then receiver / sender sweep
```

Results go to `benchmarks/results/` as one CSV per step plus a summary.

---

## Known issues

The full list is in [`SECURITY.md`](SECURITY.md) (summary, reporting, memory limitations) and in
`docs/SECURITY_REVIEW.md` (locations and details). The most important:

- **One identity key signs everything, with no domain separation.** An unknown device can obtain
  signatures that are valid in other protocol messages, including the remote-wipe command.
- **The pairing PIN does not cover the key exchange that follows it.** During a clone, a device
  in the middle of the network could obtain the vault and its key.
- **The sync after re-pairing an existing vault is not encrypted in transit.** File names and
  timestamps travel in cleartext; file contents stay encrypted.
- **Errors in pairing and sync are swallowed.** The CLI can report `PAIRED_OK` / `SYNC_OK` after a
  failure; the desktop app double-checks.
- **The vault lock file does not stop a second process on Linux/macOS.**
- **Device identity is regenerated on any load error,** which silently drops trust with every peer.
- **Plaintext appears on disk while a file is open in Ghost Mode.** The trusted-devices database
  is unencrypted in the temp folder.
- **The in-memory SQLite index means metadata size is bounded by RAM.** File data streams and is
  not affected.
- **Secrets can't be reliably wiped from memory in Python.** Passwords, keys and decrypted data
  may stay in RAM, or end up in the page file, after use. See *Python memory limitations* in
  [`SECURITY.md`](SECURITY.md).

---

## License

MonoLog Vault's own code is licensed under the
**[PolyForm Noncommercial License 1.0.0](LICENSE.md)**.

- **Noncommercial use is free:** personal use, study, research, hobby projects, and use by
  charities, schools and public bodies. You may use, modify and share MonoLog Vault for these purposes.
- **Commercial use needs a commercial license.** Contact **licensing@monologvault.org**.
- **Bundled third-party components keep their own licenses.** These include Python, Qt/PySide6,
  `cryptography`, liboqs, zeroconf and the others listed in
  [`THIRD_PARTY_NOTICES.md`](THIRD_PARTY_NOTICES.md). A copy of that file ships next to
  `MonoLog.exe`.
- **Preview terms:** installing a preview means accepting the
  [Experimental Preview Terms and Conditions](PREVIEW_TERMS.md) as well as the license.
- **Contributions:** see [`CONTRIBUTING.md`](CONTRIBUTING.md). Pull requests are not accepted
  during the preview.

The software is provided without any warranty. This is a preview build that has not been
independently security-audited. Don't use it as the only copy of important data.
