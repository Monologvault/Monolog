# Security policy

> **Alpha release. Not independently security-audited. Don't use it as the only copy of important
> data.**
>
> MonoLog is alpha software. Known weaknesses are listed openly below, and some of them are serious.
> Use it to try the idea, not to protect anything you cannot afford to lose or to have exposed.
>
> This file describes **MonoLog Vault 0.1.7 (Alpha)**. The known issues of every release,
> including older ones, are on [monologvault.org/security](https://monologvault.org/security/).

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

Only the **latest alpha release** receives fixes. The file format and the sync protocol may
change between releases.

| Version | Supported |
|---|---|
| 0.1.7 (Alpha), the latest release | Yes |
| 0.1.6 (Alpha) and anything older | No: please update |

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

These are open in 0.1.7 (Alpha), which fixes none of them. Issues that were fixed are no longer listed here:
- **In 0.1.6:** **M12** (trust was not saved after cloning onto a fresh device) and **M13** (deleting a file
  again within a second of restoring it failed half-way).
- **In 0.1.4:** **L6** (locking could drop queued vault tasks, and auto-sync could start twice) and **L11**
  (turning Pairing Mode off did not stop the device announcing it).

**L4** was withdrawn on 28 December 2026. It said that the 4-digit PIN adds almost no strength, which was wrong:
someone guessing has to try every PIN with every password, which means 10,000 times more guesses.

The fixed ones stay listed for the older versions on [monologvault.org/security](https://monologvault.org/security/). Every item is described in detail, with file
and function names, in [`docs/SECURITY_REVIEW.md`](docs/SECURITY_REVIEW.md). In the **Seen** column:
- **Observed** means it happened in our tests.
- **Possible** means it is present in the code but has not been exercised.
- **Mitigated in GUI** means the desktop app works around it but the CLI does not.

### Critical

| # | Issue | Seen |
|---|---|---|
| C1 | **One identity key signs everything, with no domain separation.** An unknown device can obtain signatures that are also valid in other protocol messages, including the remote-wipe command. | Observed |
| C2 | **The remote-wipe command is accepted before the connection is authenticated.** It is checked against every paired device of every vault, including devices already marked compromised. Together with C1, this can let an attacker destroy a vault remotely. | Observed |
| C3 | **The pairing PIN does not cover the key exchange that follows it.** A device in the middle of the local network can pass the PIN check and still receive the cloned vault and its data key. | Possible |

### High

| # | Issue | Seen |
|---|---|---|
| H1 | **The sync after re-pairing an existing vault is not encrypted in transit.** File names, folder names, timestamps and sizes travel in cleartext. File contents stay encrypted. | Possible |
| H2 | **The pairing PIN is fixed for each pair of devices,** with no fresh randomness and no commitment. Keys can be searched offline against it. | Possible |
| H3 | **Only one side of a pairing checks the PIN.** In 0.1.0 the other device's name was also used in a temporary file path without cleaning; that part is fixed in 0.1.1. | Possible |
| H4 | **The vault-ownership proof can be replayed.** It is not tied to the session. | Possible |
| H5 | **Errors during pairing and sync are swallowed,** so the CLI can report success after a failure. | Observed (mitigated in GUI) |
| H6 | **The device identity key is silently regenerated after any error loading it,** which drops trust with every paired device. | Possible |
| H7 | **The encrypted tunnel has no sequence numbers or per-direction keys.** Messages within a session can be replayed, reordered or reflected. | Possible |
| H8 | **The vault lock file does not stop a second process on Linux and macOS.** Two processes can then write to the same vault and corrupt it. | Possible (non-Windows) |

### Medium

| # | Issue | Seen |
|---|---|---|
| M1 | **The trusted-devices database is unencrypted and unauthenticated, in the temp folder.** On Linux that folder is shared, and on any system temp cleaners can delete it. | Possible |
| M2 | **Plaintext Ghost Mode copies.** A file opened in Ghost Mode is decrypted to a real file so that other apps can open it. MonoLog overwrites it with zeros, flushes it to the drive and deletes it afterwards. That erases it on a hard disk, but not reliably on SSDs, copy-on-write filesystems, snapshots or cloud-synced folders (see [Erasing files](#erasing-files)). The temporary files written during clone and re-key hold only ciphertext. | Observed (by design) |
| M3 | **The device keeps advertising "pairable" on the network after Pairing Mode is turned off.** | Observed |
| M4 | **Network discovery broadcasts the computer's hostname, a stable device identifier, the port and, since 0.1.6, its MonoLog version** to everyone on the network, including public Wi-Fi. | Observed |
| M5 | **The listening port can be taken over or blocked by other software.** | Observed (mitigated in GUI) |
| M6 | **Before authentication, a peer can make the app allocate up to 16 MB per message.** One idle connection can also block legitimate syncs. | Possible |
| M7 | **Network errors print full tracebacks** to the console and logs. | Observed |
| M8 | **Encrypted chunks are not bound to their file or position.** A trusted but malicious peer could mix them up. | Possible |
| M9 | **No rollback protection.** An older copy of a vault can be swapped back in unnoticed. | Possible |
| M10 | **The device's private key in the OS keyring is readable by any program running as the same user.** | Possible |
| M11 | **A clone can abort because of a console encoding error.** | Observed earlier (mitigated in GUI) |

### Low

| # | Issue |
|---|---|
| L1 | **The PIN prompt can fall back to the terminal.** If the app's PIN prompt fails, the backend asks for the PIN in the terminal instead. A windowed app has no terminal, so this can hang a background thread. The desktop app prevents it. |
| L2 | **The device-limit check counts devices per vault,** but other checks look at the devices of all vaults. |
| L3 | **Compromised devices are not flagged in device lists.** The CLI's device lists cannot show which devices are marked compromised. |
| L5 | **Secrets in memory are wiped only on a best-effort basis.** MonoLog zeroes the copies it owns, but not every copy is reachable. See [Python memory limitations](#python-memory-limitations). |
| L7 | **The lock file is emptied before the lock is taken.** |
| L8 | **Library versions are not checked.** The versions of liboqs on the two paired devices are not compared. |
| L9 | **The CLI shows passwords as you type them.** It reads the master password and PIN with `input()`, so they appear on screen and stay in the terminal's scrollback. The desktop app hides them. |
| L10 | **Keys are compared in ways that can leak timing.** When changing the password or re-keying, the old key is compared with `!=` (`orchestrator/surgeon.py`), not in constant time. This is local only. The desktop app checks the password first with `hmac.compare_digest`. |

### Distribution and supply chain

| # | Issue |
|---|---|
| D1 | **The installer and the app are not code-signed yet** (0.1.0 to 0.1.7). Windows SmartScreen and browsers warn about them. Signing is built into the packaging ([docs/CODE_SIGNING.md](docs/CODE_SIGNING.md)) and will be used once the SignPath Foundation certificate is in place. Until then, download only from monologvault.org or this repository's Releases page, and compare the SHA-256 checksum published with each release. Since 0.1.7 the checksums are signed ([docs/VERIFYING.md](docs/VERIFYING.md)). |
| D2 | **Updates are not installed automatically.** Since 0.1.6 the desktop app can tell you about a new release if you agree. Each release bundles fixed versions of Python, Qt, OpenSSL (inside `cryptography`) and liboqs. Their security fixes still reach you only when you install a new release. |
| D3 | **The bundled liboqs is built locally, not in a public build pipeline.** Every release so far ships an `oqs.dll` built from the official liboqs 0.15.0 source (tag 0.15.0, commit 97f6b86b). The copy of the source on the build machine was at 0.14.0 for a while, which made the DLL's origin look unclear; it was checked and corrected for 0.1.3. Until releases are built in CI against a pinned liboqs, you have to trust the build machine. |
| D4 | **A PyPI package confusingly also named `oqs` exists.** It is an unrelated package, and installing it overwrites files of liboqs-python, the real dependency. When running from source, install `requirements.txt` exactly, and never run `pip install oqs`. |
| D5 | **One release key signs every update** and, since 0.1.7, the checksums. Whoever gets that key and its passphrase, and can change the website, could offer a malicious update. Installed copies cannot revoke it. |

### Already in git history

- **Encrypted sync ledgers from test vaults are in the history.** The files are
  `Vault_A.scaf.sync.enc` and `Vault_B.scaf.sync.enc`. They are ciphertext of test data only.
- **Example vault metadata is in the history.** It is in `help.json`, with sample file paths.

---

## Python memory limitations

MonoLog is written in Python, and Python does not manage memory with secrets in mind. That does not
mean nothing can be erased: MonoLog wipes what it can reach, and this section says exactly what that
is and what is still out of reach.

**What MonoLog erases:**

| What | How |
|---|---|
| **Master password and PIN, as bytes** | `MfaKdf.derive` zeroes the encoded bytes in place once Argon2id has run (`monolog/secure_erase.py`, `wipe`). |
| **Intermediate Argon2id output** (the PIN-derived salt) | Zeroed in place after use. |
| **Key-encryption key (KEK) and data key (DEK)** | Kept only as `bytearray`s. They are locked out of the page file where the OS allows it (`VirtualLock`/`mlock`) and zeroed when the vault locks. The raw `bytes` they were made from (the Argon2id output and the decrypted DEK) are zeroed straight away. |
| **Clone and re-key keys** | Held in `bytearray`s and zeroed when done (`orchestrator/surgeon.py`). |
| **Decrypted image previews** | The final buffer is zeroed after Qt decodes it. |
| **Ghost Mode files on disk** | Overwritten with zeros, flushed, renamed and deleted (see [Erasing files](#erasing-files)). |

Wiping a `bytes` object works by writing into the object's own buffer. That is specific to CPython
(the interpreter MonoLog ships with), and MonoLog only does it to objects it created itself and that
nothing else refers to.

**What is still out of reach, and why:**

1. **Copies made before MonoLog gets the secret.** The password is typed into a Qt text field. Qt
   keeps it as a `QString`, Python receives it as a `str`, and both are freed without being cleared.
   Python `str` objects cannot be wiped safely, because the interpreter may share them.
2. **Copies inside libraries.** `cryptography` (OpenSSL) and liboqs copy keys into their own memory.
   OpenSSL clears its cipher contexts when they are freed, and liboqs clears its secret keys, but
   MonoLog cannot check or control either.
3. **Freed memory that held plaintext.** Every 2 MiB chunk decrypted during export, Ghost Mode,
   sync and re-key comes back from the library as `bytes`, and growing buffers reallocate. The old
   memory goes back to the allocator uncleared, and stays readable until it is reused.
4. **Everything not locked can be paged out.** Only the KEK and DEK are page-locked. Anything else
   can be written to `pagefile.sys`, to `hiberfil.sys` when the computer hibernates, or into a crash
   dump.
5. **Vault metadata** (file names, folders, sizes) stays in Python objects and in the in-memory
   SQLite index while the vault is open. The index is closed when the vault locks.

**What this means in practice:**
- **While MonoLog is open,** and for an unpredictable time after a vault is locked, anything able
  to read MonoLog's memory may find the password, file contents and metadata. That includes malware
  running as you, an administrator, a debugger or a memory dump. Attacks that need that level of
  access are out of scope (see [Scope](#scope)).
- **After a crash or hibernation,** some of the same data may also be on disk.

<a id="erasing-files"></a>
**Erasing files.** Zeroing a file is easy: open it with `r+b`, write zeros over every byte, flush,
`fsync`, then delete it. MonoLog does exactly that, and renames the file first so its name is not
left behind either (`secure_erase.shred_file`). What overwriting cannot promise is that the *old*
bytes are gone from the drive:
- **SSDs and flash drives** never overwrite in place. The drive writes the zeros to fresh flash
  cells and only marks the old cells as unused. Those cells keep their contents until the drive
  erases them internally, and the operating system cannot reach them.
- **Copy-on-write filesystems** (APFS on macOS, Btrfs, ZFS) also write the zeros somewhere new.
- **Snapshots and backups** keep their own copies: Volume Shadow Copies and System Restore, Time
  Machine, and any cloud-synced folder (OneDrive, Dropbox, iCloud) the file was in.

On a hard disk with NTFS or ext4 the overwrite does destroy the contents. On any other drive, the
only reliable protection is **full-disk encryption** (BitLocker, FileVault, LUKS), which keeps those
leftover blocks encrypted too. This is why MonoLog never writes vault contents to disk unencrypted,
except for a Ghost Mode file you explicitly open.

**What you can do now:**
- **Turn on full-disk encryption** (BitLocker or device encryption on Windows). It also encrypts the
  page file, the hibernation file and any leftover blocks on an SSD.
- **Lock vaults and close MonoLog when you are done.** Restarting the computer clears its memory.
- **Don't run MonoLog on a computer you suspect is compromised.**

**What would close the remaining gaps.** Key derivation and all key handling would move into a small
native component, written in Rust or C, that:
- keeps every secret in locked, guarded memory (as libsodium's `sodium_malloc` does);
- wipes it with `SecureZeroMemory`/`explicit_bzero`;
- gives Python only opaque handles, never the key bytes.

The password field would also need a custom widget that keeps its text in that memory. This is
planned but not in this release.
