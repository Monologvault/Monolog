# Security policy

> **Preview build. Not independently security-audited. Don't use it as the only copy of important
> data.**
>
> MonoLog is experimental. Known weaknesses are listed openly below, and some of them are serious.
> Use it to try the idea, not to protect anything you cannot afford to lose or to have exposed.

## Reporting a vulnerability

**Please do not open a public issue for a security problem.** Report it privately, in either of
these ways:

1. **GitHub:** on this repository, go to **Security → Report a vulnerability**. This opens a
   private advisory that only the maintainers can see.
2. **Email:** **security@monologvault.org**.

Please include:
- the version, shown in the installer name and in *Settings → Apps*;
- your operating system;
- what you did, what happened and what you expected;
- a proof of concept, if you have one.

Please don't put real vault passwords or real vault files in a report.

What to expect from us:
- We will acknowledge your report **within 7 days**. MonoLog is maintained by a very small team,
  so please be patient after that.
- We will agree a disclosure date with you. The default is **90 days** after your report, or
  sooner once a fix is released.
- We will credit you in the release notes, unless you would rather stay anonymous.
- There is no bug bounty.

**Good-faith research.** We will not pursue research that meets all of these conditions:
- it is done on your own devices, your own vaults and your own network;
- it avoids harming other people's data or privacy;
- it is reported to us privately first.

**Already-known issues.** Everything in [Known issues](#known-issues) below is already known. A
report is still welcome if you find a new way to exploit one of them, or a way to make one worse.

## Supported versions

Only the **latest preview release** receives fixes. The file format and the sync protocol may
change between previews.

| Version | Supported |
|---|---|
| 0.1.x preview (latest) | Yes |
| Anything older | No |

## Scope

**In scope:**
- the MonoLog code in this repository, both the desktop app and the CLI;
- the `.scaf` vault format;
- the pairing, clone and sync protocols;
- the Windows installer and the build scripts.

**Out of scope:**
- **Bugs in third-party components** such as Python, Qt, `cryptography`/OpenSSL and liboqs.
  Report those to the projects themselves. Tell us too if MonoLog uses the component in an unsafe
  way.
- **Attacks that need full control of an unlocked, running computer.** That includes
  administrator access or malware running as you. See
  [Python memory limitations](#python-memory-limitations) for exactly what such access exposes.
- **Social engineering, and denial of service from flooding the local network.**

---

## Known issues

These are open. Every item is described in detail, with file and function names, in
[`docs/SECURITY_REVIEW.md`](docs/SECURITY_REVIEW.md). In the **Seen** column:
- **Observed** means it happened in our tests.
- **Possible** means it is present in the code but has not been exercised.
- **Mitigated in GUI** means the desktop app works around it but the CLI does not.

### Critical

| # | Issue | Seen |
|---|---|---|
| C1 | **One identity key signs everything, with no domain separation.** An unknown device can obtain signatures that are also valid in other protocol messages, including the remote-wipe command. | Possible |
| C2 | **The remote-wipe command is accepted before the connection is authenticated.** It is checked against every paired device of every vault, including devices already marked compromised. Together with C1, this can let an attacker destroy a vault remotely. | Possible |
| C3 | **The pairing PIN does not cover the key exchange that follows it.** A device in the middle of the local network can pass the PIN check and still receive the cloned vault and its data key. | Possible |

### High

| # | Issue | Seen |
|---|---|---|
| H1 | **The sync after re-pairing an existing vault is not encrypted in transit.** File names, folder names, timestamps and sizes travel in cleartext. File contents stay encrypted. | Possible |
| H2 | **The pairing PIN is fixed for each pair of devices,** with no fresh randomness and no commitment. Keys can be searched offline against it. | Possible |
| H3 | **Only one side of a pairing checks the PIN.** The other device's name is also used in a temporary file path without cleaning, so a crafted name can write outside the temp folder. | Possible |
| H4 | **The vault-ownership proof can be replayed.** It is not tied to the session. | Possible |
| H5 | **Errors during pairing and sync are swallowed,** so the CLI can report success after a failure. | Observed (mitigated in GUI) |
| H6 | **The device identity key is silently regenerated after any error loading it,** which drops trust with every paired device. | Possible |
| H7 | **The encrypted tunnel has no sequence numbers or per-direction keys.** Messages within a session can be replayed, reordered or reflected. | Possible |
| H8 | **The vault lock file does not stop a second process on Linux and macOS.** Two processes can then write to the same vault and corrupt it. | Possible (non-Windows) |

### Medium

| # | Issue | Seen |
|---|---|---|
| M1 | **The trusted-devices database is unencrypted and unauthenticated, in the temp folder.** On Linux that folder is shared, and on any system temp cleaners can delete it. | Possible |
| M2 | **Plaintext temporary copies.** Files opened in Ghost Mode, plus the transit files written during clone and re-key, are plaintext on disk. Overwriting them does not reliably erase them on SSDs. | Observed (by design for Ghost Mode) |
| M3 | **The device keeps advertising "pairable" on the network after Pairing Mode is turned off.** | Observed |
| M4 | **Network discovery broadcasts the computer's hostname, a stable device identifier and the port** to everyone on the network, including public Wi-Fi. | Observed |
| M5 | **The listening port can be taken over or blocked by other software.** | Observed (mitigated in GUI) |
| M6 | **Before authentication, a peer can make the app allocate up to 16 MB per message.** One idle connection can also block legitimate syncs. | Possible |
| M7 | **Network errors print full tracebacks** to the console and logs. | Observed |
| M8 | **Encrypted chunks are not bound to their file or position.** A trusted but malicious peer could mix them up. | Possible |
| M9 | **No rollback protection.** An older copy of a vault can be swapped back in unnoticed. | Possible |
| M10 | **The device's private key in the OS keyring is readable by any program running as the same user.** | Possible |
| M11 | **A clone can abort because of a console encoding error.** | Observed earlier (mitigated in GUI) |
| M12 | **Trust is not saved after cloning onto a fresh device.** | Observed earlier (mitigated in GUI) |

### Low

| # | Issue |
|---|---|
| L1 | **The PIN prompt can fall back to the terminal.** If the app's PIN prompt fails, the backend asks for the PIN in the terminal instead. A windowed app has no terminal, so this can hang a background thread. The desktop app prevents it. |
| L2 | **The device-limit check counts devices per vault,** but other checks look at the devices of all vaults. |
| L3 | **Compromised devices are not flagged in device lists.** The CLI's device lists cannot show which devices are marked compromised. |
| L4 | **The 4-digit PIN adds almost no strength.** Real protection comes from the master password. |
| L5 | **Secrets in memory cannot be reliably wiped.** See [Python memory limitations](#python-memory-limitations). |
| L6 | **Shutdown ordering.** The background writer does not drain its queue when it stops, and the auto-sync daemon can start twice. |
| L7 | **The lock file is emptied before the lock is taken.** |
| L8 | **Library versions are not checked.** The versions of liboqs on the two paired devices are not compared. |
| L9 | **The CLI shows passwords as you type them.** It reads the master password and PIN with `input()`, so they appear on screen and stay in the terminal's scrollback. The desktop app hides them. |
| L10 | **Keys are compared in ways that can leak timing.** When changing the password or re-keying, the old key is compared with `!=` (`orchestrator/surgeon.py`), not in constant time. This is local only. The desktop app checks the password first with `hmac.compare_digest`. |

### Distribution and supply chain

| # | Issue |
|---|---|
| D1 | **The installer and the app are not code-signed.** Windows SmartScreen will warn about them. Download only from monologvault.org or this repository's Releases page, and compare the SHA-256 checksum published with each release. |
| D2 | **No automatic updates.** Each release bundles fixed versions of Python, Qt, OpenSSL (inside `cryptography`) and liboqs. Their security fixes reach you only when a new MonoLog release is installed. |
| D3 | **The bundled liboqs is built locally and cannot yet be traced to its exact source.** The 0.1.0 build ships a liboqs that reports version 0.15.0, but the source checkout on the build machine was at 0.14.0. Release builds should compile liboqs from a pinned, verified tag. |
| D4 | **A PyPI package confusingly also named `oqs` exists.** It is an unrelated package, and installing it overwrites files of liboqs-python, the real dependency. When running from source, install `requirements.txt` exactly, and never run `pip install oqs`. |

### Already in git history

- **Encrypted sync ledgers from test vaults are in the history.** The files are
  `Vault_A.scaf.sync.enc` and `Vault_B.scaf.sync.enc`. They are ciphertext of test data only.
- **Example vault metadata is in the history.** It is in `help.json`, with sample file paths.

---

## Python memory limitations

MonoLog is written in Python. Python gives a program **no reliable way to erase a secret from
memory** once it has been used. We know this, and it is not fixed. Fixing it properly means moving
all key handling into a native component (see the end of this section). This section explains
exactly where secrets can remain.

**Why Python cannot wipe secrets:**

1. **`str` and `bytes` cannot be changed after they are created.** There is no supported way to
   overwrite one. Writing `password = b""` or `del password` only drops a reference. The old
   bytes stay in memory until the allocator happens to reuse that spot. Only `bytearray` can be
   zeroed in place.
2. **Freed memory is not cleared.** When CPython frees an object, its memory goes back to the
   allocator untouched, and the contents remain readable until something else overwrites them.
   When that happens is unpredictable. An object caught in a reference cycle waits for the
   garbage collector. An exception keeps every frame in its traceback alive, and with them every
   local variable, including passwords and keys.
3. **Converting a secret copies it.** Every `.encode()`, `bytes(...)`, `bytearray(...)`, slice or
   base64 step creates a new object. Wiping the last copy does nothing to the earlier ones.
4. **Libraries keep their own copies.** `cryptography`/OpenSSL and liboqs hold keys in their own
   memory, which Python code cannot reach.
5. **Memory is not locked.** Python cannot keep its heap out of the page file. So any of the
   above can be written to disk:
   - in `pagefile.sys`;
   - in `hiberfil.sys`, when the computer sleeps or hibernates;
   - in a crash dump. MonoLog does not turn off Windows Error Reporting dumps.

**Where this applies in MonoLog today:**

| What | Where it lingers | Wiped? |
|---|---|---|
| **Master password and PIN** | As a Python `str` from the dialog or the CLI. Then as `bytes` after `.encode()` in `MfaKdf.derive` (`crypto_core/kdf.py`). The "clearing" there (`master_password = b""`) only rebinds a name. The Qt text field also keeps its own copy until the dialog closes. | **No** |
| **Key-encryption key (KEK)** | Argon2id returns `bytes`. They are kept as `MfaKdf.hash` and copied into `manager.kek_hash`, a `bytearray` (`orchestrator/manager.py`). The desktop app's password check makes more temporary `bytes` copies (`gui/controller.py`, `run_change_password`). | **Only the `bytearray` copy**, when the vault is locked |
| **Data key (DEK)** | AES-GCM decrypts it as `bytes`, which are then copied into `manager.dek`, a `bytearray`. Every `AesGcm(...)` object also hands the key to `cryptography`, which keeps its own copy and an expanded AES key schedule. A new `AesGcm` object is made for every decrypt, export, preview and sync. | **Only `manager.dek`**, on lock. The library-held copies are not wiped by MonoLog. |
| **Device identity private key (ML-DSA-65)** | Several copies along the way: base64 `str` chunks from the OS keyring, the joined `str`, decoded `bytes`, a `bytearray`, another `bytes` copy passed to liboqs, and liboqs-python's own buffer (`system/keyring_pass.py`, `crypto_core/pqc.py`). | **One `bytearray` copy** only. liboqs-python cleans its own buffer when the object is freed, but the Python-side copies stay. |
| **Pairing and clone shared secrets (ML-KEM)** | The shared secret arrives from liboqs as `bytes` and is copied into a `bytearray`. | **No** |
| **Decrypted file contents** | Each 2 MiB chunk comes back from AES-GCM as `bytes`. This happens in export, Ghost Mode, sync and re-key. Image previews collect chunks into a `bytearray` that is zeroed after Qt decodes it. But the `bytearray` reallocates as it grows, and the old buffers are freed without wiping. Qt's decoded pixels live in Qt's own memory. | **Partly** (the final preview buffer) |
| **Vault metadata** (file names, folders, sizes) | The decrypted map, the in-memory SQLite index and Python strings. These stay alive while the vault is open. | **No** (the index is closed on lock) |

**What this means in practice:**
- **While MonoLog is open,** and for an unpredictable time after a vault is locked, anything able
  to read MonoLog's memory may find passwords, keys and file contents. That includes:
  - malware running as you;
  - an administrator;
  - a debugger;
  - a memory dump.
- **After a crash, sleep or hibernation,** the same data may also be on disk.

**What you can do now:**
- **Turn on full-disk encryption (BitLocker or device encryption).** It also encrypts the page
  file and the hibernation file.
- **Lock vaults and close MonoLog when you are done.** Restarting the computer clears its memory.
- **Don't run MonoLog on a computer you suspect is compromised.**

**What a real fix needs.** The keys and the key derivation have to move into a small native
component, written in Rust or C, that:
- allocates secrets in locked, guarded memory (`VirtualLock`/`mlock`, as libsodium's
  `sodium_malloc` does);
- wipes them with `SecureZeroMemory`/`explicit_bzero`;
- gives Python only opaque handles, never the key bytes.

The password field would also need a custom widget that keeps its text in such memory. We plan
this, but it is not in the preview.
