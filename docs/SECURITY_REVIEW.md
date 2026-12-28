# MonoLog / SecureVault — Security Review (highlight only, nothing fixed)

> The public summary, disclosure policy and the memory limitations table are in [`SECURITY.md`](../SECURITY.md).

> **Paths:** this review was written before the repository was restructured. `modules/` is now `src/monolog/`, `apps/app4.py` is `src/monolog/cli.py` and `gui_preview/` is `src/monolog/gui/` (its `packaging/` folder moved to the top level). File names inside those folders are unchanged.

Scope: `modules/` (crypto, network, storage, identity), `apps/app4.py` behaviour, the new `gui_preview/` GUI, git history.
Method: code reading, plus evidence from the GUI↔app4 interop runs (19/19 functional checks) and the GUI smoke test (35/35).
Nothing in `modules/` or `apps/` was changed.

Severity: **Critical**: remote compromise or loss of a vault. **High**: authentication or confidentiality break under realistic LAN conditions. **Medium**: needs extra conditions, or leaks metadata or integrity. **Low**: hardening or hygiene.

Status: **Occurring** means observed in a test run. **Can occur** means present in the code but not exercised. **Has occurred** means visible in history.

---

## Critical

### C1. One identity key signs everything with no domain separation, and unauthenticated peers can get signatures
`network_worker.py` `_inbound_router`. An untrusted device that sends `TRUST_QRY` gets back `DEVC_RM` carrying `sign(client_nonce)`, where `client_nonce` is whatever the caller supplied, of any length. The same ML-DSA identity key also signs:
- the TRUST_YES handshake transcript,
- the `DEVC_RM` unpair proofs,
- the `b"WIPE:" + hash` nuclear-wipe command.

No message carries a context or label prefix. A signature handed to a stranger for one purpose can therefore be valid for another, and the remote-wipe command is one of those purposes. Impact: remote, unauthenticated destruction of a peer's vault, and impersonation in the trust handshake. Status: **occurring** (reproduced in a test on the 0.1.x code, 2026-12).

### C2. NUKE_WIPE is processed before any authentication of the connection
`_inbound_router`, first branch. A `NUKE_WIPE` received as the first opcode after PING goes straight to `_handle_nuclear_wipe`. That handler accepts any key belonging to a device in `get_all_peers()`. That covers **all vaults, not just the open one**, and includes devices already flagged compromised. The handler then runs `execute_self_destruct()`, which zeroes the header and deletes the `.scaf` and `.enc`. Together with C1, this is the most serious issue in the project. Status: **occurring** (reproduced in a test together with C1, 2026-12).

### C3. Pairing and clone: the SAS PIN does not cover the key exchange that follows
`_execute_pairing_server` / `_execute_pairing_client`. The PIN is derived only from the two static public keys. After `AUTH_PASS`, the `KEM_PUB` / `KEM_CIPH` exchange travels in plaintext and is **not signed or bound to the PIN-verified identities**. The clone then sends the vault and the **DEK wrapped under that KEM secret**. A device sitting between the two machines on the LAN (spoofed mDNS, ARP) can see the PIN check succeed and still end up holding the shared secret. Impact: a full vault plus DEK disclosure during cloning. Status: **can occur**.

---

## High

| # | Issue | Where | Status |
|---|---|---|---|
| H1 | **The sync after a re-pair runs without tunnel encryption.** The non-clone pairing path calls `_execute_sync_session` without `enable_tunnel_encryption`. Virtual paths (file and folder names), `created_at`, chunk maps and sizes travel as cleartext msgpack. Chunk bodies are still DEK ciphertext. | `_execute_pairing_client/server` → `_execute_sync_session` | can occur |
| H2 | **The SAS PIN has no commitment or nonces.** It is a 20-bit value that is fixed per key pair and never changes, so keys can be ground offline against it. Standard SAS designs use commit-then-reveal with fresh randomness. | `crypto_core/saspass.py` | can occur |
| H3 | **Pairing authentication is one-way.** Only the Pairing Mode side checks the PIN. The joining side accepts whoever answers `AUTH_PASS` and adds it as trusted. On a clone, the remote side's `device_name` also becomes part of a temp **file path** (`received_{peer_name}.tmp`) without sanitising. On Windows, `..` in that name is collapsed lexically, so the file can be written outside the temp folder. | `_execute_pairing_client` | can occur |
| H4 | **The vault proof is not bound to a session.** `AES-GCM(DEK, vault_id)` with a random IV and no nonce from the peer. A proof captured once, for example from H1's cleartext session, is valid for replay. | `_generate_vault_proof` / `_verify_vault_proof` | can occur |
| H5 | **Errors are swallowed, which produces false success.** `_execute_pairing_client` and `_execute_sync_session` catch everything, so the router still returns `PAIRED_OK` / `SYNC_OK`. **Observed:** app4 printed "SAS PIN Verification Failed" and returned `PAIRED_OK`. The GUI double-checks this; app4 does not. | `network_worker.py` | **occurring** |
| H6 | **Identity is purged on any load error.** `get_or_create_identity()` deletes and regenerates the device key if decoding fails, e.g. a partial keyring read, a liboqs ABI change or a size mismatch. Every peer then sees a new, untrusted device, and trust is lost silently. | `system/keyring_pass.py` | can occur |
| H7 | **The tunnel has no sequence numbers or direction keys.** One AES-GCM key covers both directions, with random IVs and no counter or AAD. A party on the network path can replay, reorder, drop or reflect records within a session. | `networktrans.py` | can occur |
| H8 | **The vault lock file is ineffective on Linux and macOS.** The constructor opens `vault.scaf.lock` and then immediately `os.remove`s it. Windows refuses the delete (the file is open), so the lock holds. On POSIX the unlink succeeds, the next process creates a fresh file and locks that, and **two processes can open the same vault and write concurrently**. That is exactly the corruption the skewer exists to prevent. Relevant if the second laptop is not Windows. | `orchestrator/manager.py` `__init__` | can occur (POSIX) |

---

## Medium

| # | Issue | Where | Status |
|---|---|---|---|
| M1 | **`known_devices.db` is unencrypted and unauthenticated**, and lives in `tempfile.gettempdir()`. On Linux that is the shared, world-writable `/tmp`, where another local user can pre-create or alter the DB: inject or remove trust, or set `is_compromised` so this device sends wipes to its own peers. On Windows %TEMP% is per-user. Temp cleaners (Disk Cleanup, Storage Sense) can also delete it and drop all trust. | `trusted_devices.py`, `network_worker.__init__` | can occur |
| M2 | **Plaintext temp copies.** "Open" ghost files are plaintext in %TEMP% while open; shredding by overwrite is not reliable on SSDs or journaling filesystems. Clone and rekey also write `*.tmp` transit/rotation copies to a predictable shared temp path (`<vaultname>.tmp`); those copies hold only ciphertext. *Update after 0.1.0: transit files now use random `mkstemp` names, re-key writes next to the vault, and ghost files go through `secure_erase.shred_file`.* | `ghostfile.py`, `surgeon.py` | **occurring** (ghost files, by design) |
| M3 | **Pairing Mode is never withdrawn from mDNS.** `stop_pairing_beacon()` *registers* the PAIR record instead of unregistering it, so the device keeps advertising "pairable" after Pairing Mode is off. The server still refuses because `pairing_mode` is False. Even so, it misleads users and widens exposure. | `discovery.py` | **occurring** |
| M4 | **mDNS leaks the hostname** (e.g. `<hostname>-65432`) plus a stable identity hash and port to everyone on the network, including public hotspots. The device model is sent during pairing. *Since 0.1.6* the announcement also carries the protocol number and the MonoLog version (`PROTOCOL`, `APP-VERSION`). | `discovery.py`, `get_device_identity` | **occurring** |
| M5 | **Port squatting.** The listen port sits in the OS ephemeral range, and the server sets `SO_REUSEADDR`. On Windows that option can allow binding over another socket's port, and other software can also hold the port first. **Observed:** Chrome held 65434 (WinError 10013). The GUI now falls back to other ports; app4 does not. | `network_worker.start` | **occurring** |
| M6 | **Unauthenticated memory and CPU use before the handshake.** Each pre-auth message may claim up to 16 MB, which is allocated before anything is verified. `_resolve_name_collision` and the DB lookups run on attacker input. The single `sync_lock` lets one idle connection (5 s timeouts, repeated) keep legitimate syncs out. | `networktrans.py`, `_route_inbound_connection` | can occur |
| M7 | **The error branch in `receive_message` prints full tracebacks** (`traceback.print_exc()  #DEUBGGG`). This leaks internals to logs and console. | `networktrans.py` | **occurring** |
| M8 | **Chunk ciphertexts carry no AAD.** Integrity of which chunk belongs to which file and position rests entirely on the encrypted map. A trusted but malicious peer can deliver mismatched hashmaps or paths, and nothing binds chunk identity. | `aesgcm.py`, sync `_fetcher` | can occur |
| M9 | **No rollback protection.** An old `.scaf` and `.enc` copy can be swapped back in; nothing records a version counter outside the file. | storage design | can occur |
| M10 | **The keyring is readable by any same-user process.** On Windows Credential Manager there is no per-app ACL, so the device's ML-DSA private key is available to any program running as you. On Linux without Secret Service, keyring may fail or fall back to a plaintext backend. | `keyring_pass.py` | can occur |
| M11 | **A backend print can abort a clone.** The clone path prints emoji. On a non-UTF-8 console or pipe, `print` raises and the clone aborts after the transfer. **Observed** in the first interop run; the GUI now reconfigures stdout. | `_execute_pairing_client` | **occurred** (GUI mitigated) |
| M12 | **Trust is lost after cloning on a fresh device.** The temporary clone worker never calls `create_db()`, so `add_trusted_device` fails with "no such table" and the error is swallowed. **Observed**; the GUI created the table from 0.1.0 on. *Fixed in 0.1.6:* `TrustedDevicesDatabase` creates its own table. | clone flow | **fixed in 0.1.6** |
| M13 | **Delete → restore → delete within one second fails half-way.** `manager.delete_file` calls `hashmap.add_file(uuid, delete_ts, chunks)` before `vaultdb.delete_file`, which UPDATEs the row's `v_ts` to `delete_ts`. Timestamps are `int(time.time())`. When the new `delete_ts` equals the earlier deleted row's `v_ts`, the UPDATE fails on UNIQUE(uuid, v_ts) with `sqlite3.IntegrityError`, after the earlier version's hashmap entry has been overwritten. No ledger event is written. Present in 0.1.0 to 0.1.5. *Fixed in 0.1.6:* a new version's timestamp is always later than the one it replaces (`VaultManager._next_v_ts`). | `orchestrator/manager.py` `delete_file`; `vaultmap/sqlitemap.py` `VaultDatabase.delete_file` | **fixed in 0.1.6** (occurred in an end-to-end test, 2026-12-20) |

---

## Low / hygiene

- **L1. The PIN prompt falls back to `input()`.** If a UI PIN callback raises, the worker silently falls back to terminal `input()`. With no console, this can hang a background thread. The GUI never lets the callback raise.
- **L2. Device-limit check.** `_check_partner_slot` counts per vault, but `get_all_peers()` (used for wipe acceptance and name collisions) spans every vault.
- **L3. Missing column.** `get_all_peers()` does not return `is_compromised`, so app4's option 4/5 lists can't show it.
- **L4. Withdrawn on 2026-12-28.** It said that the 4-digit "weak PIN" adds almost no entropy. That was wrong: the PIN derives the salt of the password's Argon2id pass (`kdf.py`), so every guess needs both, and a 4-digit PIN multiplies the number of guesses by 10,000 (about 13 bits). It does not make up for a short master password. Argon2id t=2, m=64 MiB, p=4 is reasonable.
- **L5. Non-wipeable secrets.** `MfaKdf.derive` "clears" immutable `bytes` by rebinding names, which does not wipe anything. The DEK is a `bytearray` and is zeroed on lock (good), but GCM plaintext chunks and Qt pixmaps cannot be wiped. RAM can be paged to the pagefile or hibernation file. *Update after 0.1.0: the encoded password, PIN, intermediate Argon2id output and raw key bytes are now zeroed in place, and the KEK/DEK are page-locked (`monolog/secure_erase.py`). SECURITY.md lists what remains out of reach.*
- **L6. Shutdown ordering.** `skewer.stop` does not drain its queue, and AutoSyncDaemon can start twice. Both are ordering and robustness hazards during lock; the GUI drains the skewer before locking. **Fixed in 0.1.4:** `TaSkewer.stop()` refuses new tasks, queues its stop marker behind the last task and waits for the worker, so every queued task runs (and a task that stops the skewer from its own thread does not wait for itself). `AutoSyncDaemon.start()` launches one thread, and each run has its own stop event, so a stop/start can no longer revive an old loop.
- **L7. Lock-file write is non-atomic.** `lock_file` is opened in `'w'` mode, which truncates before the lock is acquired.
- **L8. Dependency drift.** Peers on different liboqs versions were verified compatible (0.14↔0.15 ML-DSA-65), but no version is pinned or checked, and the earlier 0.14 vs 0.15 mismatch warning showed this drifts.
- **L9. The CLI echoes passwords.** `cli.py` reads the master password and PIN with `input()`, not `getpass`. They show on screen and stay in the terminal's scrollback. The GUI uses masked fields.
- **L10. Key comparisons are not constant-time.** `surgeon.change_vault_password` and the re-key path compare the old KEK with `!=`. This is local only. The GUI checks first with `hmac.compare_digest` (`gui/controller.py` `run_change_password`), but that check makes extra immutable `bytes` copies of the KEK.
- **L11. `stop_pairing_beacon` registers instead of unregistering** (added 2026-12-21; present 0.1.0 to 0.1.3). `discovery.stop_pairing_beacon` had the body of `start_pairing_beacon` (`if not self.pair_info: register_service(...)`). After `enable_pairing_mode`, `pair_info` is set, so `disable_pairing_mode` left the `_monolog-pair._tcp` service registered next to the sync service it restarts, until the vault locked. If pairing was never on, `cleanup()` (when the worker stops) registered the pairing service just before `zc.close()`. `network_worker` gates `DSA_HASH` on `self.pairing_mode`, so pairing was still refused (`SYNC_ERR`). **Fixed in 0.1.4:** it unregisters `pair_info` when set and does nothing otherwise.

## Python runtime: memory that cannot be wiped (added 2026-12-13)
L5 in full. Pure Python cannot reliably erase secrets, for four reasons:
- `str` and `bytes` are immutable.
- CPython does not clear freed memory.
- Every conversion copies the secret.
- `cryptography`/OpenSSL and liboqs keep their own key copies.

Memory is also not locked, so the page file, the hibernation file and crash dumps can contain it.
Concrete places:
- **Passwords:** `kdf.py` `derive` (`.encode()`, then rebinding to `b""`).
- **KEK and DEK:** `manager.py` `create_new_vault`/`unlock_hash` (immutable originals behind the `bytearray`s that `lock_vault` zeroes).
- **AES-GCM objects:** `aesgcm.py` (`AESGCM(key)` per instance; `decrypt_file` creates one per call).
- **ML-DSA private key:** `keyring_pass.py` (base64 `str`, `bytes` and `bytearray` copies; only one is zeroed).
- **ML-KEM shared secrets:** `pqc.py` (shared secrets arrive as `bytes`).
- **Previews:** `controller.py` `load_preview` (the `bytearray.extend` reallocations free old buffers unwiped).

Status: **occurring**, by the nature of the runtime. The table, the user advice and the planned
fix (a native key-handling component with locked memory) are in `SECURITY.md` under
*Python memory limitations*.

## Distribution and supply chain (added 2026-12-13)
- **D1. Unsigned builds.** The installer and `MonoLog.exe` are not Authenticode-signed. SmartScreen warns, and authenticity rests on the download source plus published SHA-256 checksums.
- **D2. Updates are not installed automatically.** Bundled Python, Qt, OpenSSL (inside `cryptography`) and liboqs are frozen per release. *Since 0.1.6* the desktop app can check for a new release, if the user agrees (`updates.py`).
- **D3. liboqs cannot be traced to its source.** The 0.1.0 build ships `oqs.dll` reporting 0.15.0. The checkout it was copied from (`dev_oqs/liboqs`) is at tag 0.14.0 (`oqsconfig.h` says 0.14.0). `packaging/third_party_notices.py` now refuses a source tree whose version differs from the shipped library. Release builds should compile liboqs from a pinned tag and record its hash. *Update 2026-12-20:* the `oqs.dll` shipped in 0.1.0 to 0.1.2 (sha256 239e3617…) is byte-identical to a build of the upstream 0.15.0 tag (commit 97f6b86b, checked against `git ls-remote`), so only the stale checkout was at 0.14.0. `dev_oqs/liboqs` was moved to that tag the same day, and 0.1.3 and 0.1.4 ship an `oqs.dll` built from it (sha256 4136878d…). Still open: no CI build against a pinned tag.
- **D4. Name clash.** An unrelated PyPI package `oqs` (Infuzu "Open Quick Script") installs into the same `oqs/` folder as liboqs-python. The dev venv has both. liboqs-python's files won, so the build ships the right module (`oqs`, `oqs.oqs` only), but `pip uninstall oqs` would now delete liboqs-python's `__init__.py`.
- **D5. One release key signs every update (new in 0.1.6).** The update information is signed with a single ML-DSA-65 key whose public half is built into the app (`release_key.py`). Whoever has the key file and its passphrase, and can change monologvault.org, can offer a malicious update to every copy that checks. There is no second signer and no revocation: installed copies would have to be replaced by hand.

## Git history ("has occurred")
- `.gitignore` correctly excludes `Vaults/`, `*.scaf`, `*.db`, `venv/` and `Putty_keys/`; no keys, `.scaf` files or DBs are tracked.
- **Has occurred:** `Vault_A.scaf.sync.enc` / `Vault_B.scaf.sync.enc` (encrypted sync ledgers from test vaults) were committed in Aug–Nov 2026 and remain in history. `*.enc` is not in `.gitignore`. The impact is low because they are ciphertext from test vaults, but the pattern would also commit real ledgers.
- `help.json` (2026-06) contains an example vault map with sample paths (e.g. `/documents/financials/taxes_2026.pdf`). It is sample data, but it is the kind of metadata the vault exists to hide.

## GUI-specific (gui_preview)
- **Previews.** Decrypted in RAM only, into a `bytearray` that is zeroed after decoding. Only a 266×168 scaled pixmap is kept, and it is cleared on lock. Nothing is written to disk and there is no QPixmapCache. Limits: L5.
- **Ghost "Open" files.** These are plaintext on disk (M2), because opening a file in an external app requires a real file.
- **Close behaviour.** The GUI auto-saves ghost files and drains the skewer before locking on close. All writes go through TaSkewer.
- **Mitigations already in the GUI:** H5 (verified outcomes), M5 (port fallback), M11 (UTF-8 console), M12 (trust table), L1 (no `input()` fallback).
