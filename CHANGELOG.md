# Changelog

All notable changes to MonoLog Vault are listed here, newest first. The format follows
[Keep a Changelog](https://keepachangelog.com/en/1.1.0/), and version numbers follow
[Semantic Versioning](https://semver.org/). Until 1.0.0, any release may change the vault format
or the sync protocol. A newer MonoLog always opens the vaults of an older one.

Every release so far is an alpha release, so versions are written as **0.1.1 (Alpha)**. A
version written without "(Alpha)" will mean a stable release.

## [Unreleased]

## [0.1.7] (Alpha) — 2026-12-28

Release notes: [docs/release-notes/0.1.7-alpha.md](docs/release-notes/0.1.7-alpha.md).

### Added

- The checksums of each release are signed with the release key (`SHA256SUMS.txt.sig`), so a download made by
  hand can be checked too, the portable zip included. [docs/VERIFYING.md](docs/VERIFYING.md) shows how, with
  OpenSSL. The public key is in [docs/monolog-release-key.pem](docs/monolog-release-key.pem).
- A message when a trusted device runs an older MonoLog that still syncs with this one, with **Don't show this
  again**. The Mesh tab and the CLI show it too. 0.1.5 and older do not send their version, so they are shown
  as "0.1.5 or older".
- Two devices tell each other their real version while pairing, and pairing stops before the PIN when their
  sync protocols differ.
- **Save automatically when I close the file**, in the box of an open file (Windows). MonoLog then notices when
  the other program has closed the file, saves it and shreds the decrypted copy. If it cannot tell, it asks. Off
  until it is ticked.

### Fixed

- Cloning a vault failed after the right PIN when the other device needed more than 10 seconds to prepare it
  (a large vault, or a slow disk). The cloning device now waits up to 10 minutes.
- Cloning back a vault that was deleted here stopped at "removed this one from its trusted list". It now goes on
  to the pairing by itself.
- A save that failed (a full disk, or a file that could not be read) lost the old version in the vault and shredded
  the edited copy. The old version now stays until the new one is completely written, and the edited copy stays
  until it is saved, so the save can be tried again.
- An edit was lost when a sync renamed, changed or deleted the same file while it was open. It is now saved under
  the new name, as a "(Conflicted Copy)", or brings the file back.
- Saving or closing a file that another program still had open left its decrypted copy behind. MonoLog now asks
  to close it there first.
- A rename or delete from another device that could not be applied (a full disk) was marked as synced all the
  same, so the two devices stayed different for good. It now stays unsynced and is tried again.
- A file that was changed on both devices while a sync was running could end up different on the two devices, or
  lose one of the two edits. The later change now wins, and two different contents are both kept.
- An edit was lost if there was no room for its "(Conflicted Copy)", and each interrupted sync left one more
  copy. The copy is now made together with the change that needs it.
- A file that another device renamed and renamed back, or that both devices gave the same name, got a " (1)".
- Restoring a file that a sync had brought back in the meantime replaced its newer contents with the deleted ones.
  Only a deleted file can be restored now, and a restore that fails changes nothing.
- In the CLI, rotating the key with a wrong password still marked the chosen devices for wiping. They are now
  marked only after the key was rotated.

### Changed

- Clearer texts: messages name the log file instead of "the console", the Mesh tab no longer says that Auto-Sync
  runs every 15 seconds, and deleting a vault no longer counts the files on disk.
- While a file is open for editing, the vault refuses every other change (add, rename, move, delete, restore,
  defragment, password and key changes) until the file is saved or closed. Syncing goes on.
- If an open file cannot be saved when the vault is locked, MonoLog asks before its edits are lost.
- The vault no longer locks itself while a file is open for editing. The 10 minutes start when it is closed.

## [0.1.6] (Alpha) — 2026-12-25

Release notes: [docs/release-notes/0.1.6-alpha.md](docs/release-notes/0.1.6-alpha.md).

### Added

- Setup offers **Upgrade** (or **Reinstall**) when MonoLog is already installed. It replaces the
  program files only; the device identity, trusted devices and settings stay. It never replaces a newer
  version with an older one.
- An opt-in update check in the desktop app (`monolog/updates.py`). It is off until the user agrees at the
  first start. It accepts only update information signed with the release key (ML-DSA-65), and starts
  an installer only after checking its size and SHA-256. `packaging/release.py` makes the key and signs
  a release; a release build now requires the key.
- Discovery announces the sync protocol number and the app version (`PROTOCOL` and `APP-VERSION` in the
  mDNS record). Devices with another protocol are not contacted, and the app and the CLI say which device
  to update. Releases that announce nothing count as protocol 1, which all 0.1.x releases speak.
- A vault or a clone written in a newer `.scaf` format is refused with a message saying so, before any
  password work and without changing it. Before, it was reported as a wrong password or misread.
- The CLI repairs a vault after an interrupted write when it opens it, as the desktop app does.
- A vault remembers which MonoLog version last opened it (encrypted, inside the `.scaf`). File > Vault
  Properties shows it. Releases up to 0.1.5 ignore the note and still open the vault.

### Fixed

- Restoring an older version of a file that also has a live version failed with an internal error.
- Deleting a file again within a second of restoring it failed half-way (M13 in SECURITY.md). A new
  version's timestamp is now always later than the one it replaces.
- Changing the password wrote format version 0.1.0 into the vault's header, whatever it was before.
- A decrypted Ghost Mode copy was left behind when the external program could not be started.
- If reading the vault's map from disk failed, locking the vault afterwards could save an empty map
  over the real one. A map that could not be read is now never written back.
- In the CLI, changing the password right after creating a vault failed.
- In the CLI, a device cloned from on a new computer was not remembered as trusted.
- The CLI no longer reports success when an operation failed: for example, it said the password was
  changed after a wrong current password, or that a file was added, renamed or restored when it was not.
- The desktop app now says when a folder could not be added, a file could not be moved or copied, or
  an edited file could not be saved. Before, these failures were only printed to the console.

### Changed

- Uninstalling asks whether to remove the device identity, trusted devices, settings and log. The
  default keeps them; a silent uninstall keeps them unless it is started with `/PURGE=1`.
- The desktop app no longer contains its own code for decrypting files, opening vaults with crash recovery,
  or renaming and deleting vault files. The backend does these for both apps.
- These fixes are in the backend modules that own the data. The desktop app had its own workarounds
  for them, which are removed.
- The vault's task queue reports how each task ended to whoever queued it. Error messages in the app
  now give the reason instead of pointing to the console.
- Changing the password in the desktop app is faster: it derives two keys instead of three.

### Removed

- Unused code: QR-code pairing (`network/pairing.py`, `network/mobilediscovery.py`) and with it the `qrcode`
  dependency, `VaultManager.stream_file`, `preview_file` and `download_temp_file`, `MfaKdf.verify`,
  `VaultDatabase.get_files_in_folder` and `restore_file`, `SyncLedger.purge_deleted`.

## [0.1.5] (Alpha) — 2026-12-23

Release notes: [docs/release-notes/0.1.5-alpha.md](docs/release-notes/0.1.5-alpha.md).

### Removed

- The offer of a separate (commercial) license. MonoLog Vault is available only under the GNU
  AGPL-3.0-or-later, and licensing@monologvault.org is no longer used.
- The planned Contributor License Agreement. Contributions will use a Developer Certificate of
  Origin sign-off instead.

### Fixed

- Many small windows no longer flash by while the app starts, or when some dialogs open. Parts of
  the main window were shown before they were placed inside it (0.1.3 and 0.1.4).
- On Windows, the app no longer starts a hidden command prompt at launch or PowerShell when a
  vault is unlocked. It reads the Windows version and the device model directly.
- `docs/SECURITY_REVIEW.md` and `SECURITY.md` gave the wrong date and releases for the D3 liboqs
  check: it was done on 20 December 2026, and 0.1.3 was the first release built from the verified
  liboqs 0.15.0 tag.

## [0.1.4] (Alpha) — 2026-12-22

Release notes: [docs/release-notes/0.1.4-alpha.md](docs/release-notes/0.1.4-alpha.md).

### Changed

- **Auto-sync is near-instant.** A change now starts a sync about a second after the last one
  (a folder import gives one sync, not one per file), instead of waiting for a cycle of 15 seconds
  or more. A device that comes onto the network is synced at once. When nothing has changed, no
  connection is made at all: each device compares a fresh hash of its own sync ledger with the one
  it had at its last sync with that device. The hash never leaves the device, so this works with
  0.1.1 to 0.1.3, which keep syncing as before. A device that fails is retried after 5 seconds,
  then 10, 20 and so on, up to 5 minutes.

### Fixed

- Locking or closing a vault now finishes every vault task already queued before it locks.
  Before, tasks still waiting in the queue when the vault locked could be dropped. New tasks are
  refused once the lock has started.
- Auto-sync started its background loop twice, and turning it off and on again quickly could
  leave extra loops running. It now runs one loop, and turning it off stops it at once.

### Security

- **L11, fixed.** Turning Pairing Mode off now stops the device announcing on the local network
  that it is ready to pair. Before, the announcement stayed until the vault locked, and locking a
  vault that never had Pairing Mode on announced it briefly. Pairing requests were still refused.
  Present since 0.1.0.
- **L6, fixed.** Both halves of the shutdown-ordering issue (queued tasks dropped on lock,
  auto-sync starting twice) are fixed by the two changes above.

## [0.1.3] (Alpha) — 2026-12-20

Release notes: [docs/release-notes/0.1.3-alpha.md](docs/release-notes/0.1.3-alpha.md).
It changes only the desktop app's interface. It pairs and syncs with 0.1.1 and 0.1.2, and opens
their vaults unchanged.

### Added
- **Themes.** Settings > General > Appearance: White, Dark or System (follows the computer's
  setting), in the default colours or one of five pastels (Rose, Butter, Mint, Sky, Lavender).
  Text is always black or white, whichever is easier to read on that colour, and every theme
  meets the WCAG AA contrast level. The theme applies to the vault list and every vault.
- **File page**, in place of the File menu (Esc goes back):
  - Vault Properties: the vault file, its folder and its sync ledger (each with Show in
    Explorer), size, number of files and folders, state, next automatic defragment (with
    Defrag now) and trusted devices (with Manage…).
  - Switch Vault, Lock Vault, Help and Exit. Lock Vault and Exit ask first, with No as the default
    (the ribbon's Exit Vault does not ask).
  - Export entire vault is shown greyed out: it comes in a later version.
- **View tab** (no longer a placeholder):
  - Preview Pane, Navigation Pane (a folder tree; drag files onto a folder to move them) and
    Item Checkboxes.
  - Details, Large Icons and List.
  - Sort by name, date, size, type or sync state, ascending or descending; Group by sync state,
    type or date (in Details).
  - Show Soft-Deleted: files in the Recycle Bin appear struck through in their folders; right-click
    one to restore it.
  - Every choice is remembered.
- **Settings tab** (no longer a placeholder):
  - General > Maintenance: **automatic defragment**, on by default, every 30 days, per vault. The
    interval is set with a number, a unit (hours or days) and a slider that snaps to its ticks:
    from 1 hour to 180 days. It runs once due, when the vault opens or while it is open. If the
    Recycle Bin has files it asks first, because a defragment removes them for good. A manual
    defragment restarts the count. After updating, the count starts the first time each vault is
    opened.
  - General > Security: **Rotate DEK (Sever & Isolate)** (master password and PIN; every trusted
    device must pair again; the vault locks afterwards), **Change vault name** (renames the .scaf
    file and moves its sync ledger; the vault locks and asks for its password again) and Change
    password, moved here. Permanently delete vault is shown greyed out.
  - Customize Ribbon: show, hide and reorder the Home, View and Mesh tabs, their groups and their
    buttons, with a preview. A hidden command still works from its shortcut, and key tips never
    change. File and Settings cannot be hidden.
- The status bar shows the next automatic defragment, Pairing Mode and the number of trusted
  devices. On a narrow window it drops the least important of these first.

- **Search** finds files in the current folder and all its subfolders, straight from the vault's
  file map, ignoring case. Click the magnifier or press Enter to search at once; typing searches
  after a short pause. Deleted files are never included. The status bar counts the matches.
- **Preview pane:** click the file or folder name to rename it there, with the cursor where you
  clicked; double-click to select the name without its extension. Enter renames, Esc cancels.
  Click into any other detail to place the cursor and select or copy it.

### Changed
- **Renaming a file can no longer change its extension.** Only the name in front of it can
  change, in the Rename box, in the preview pane and in the CLI; the extension cannot be edited,
  removed, or added to a file that has none. The vault map refuses it too, before anything is
  written. Folders can still take any name, and a rename that comes from a paired device is
  applied as sent.
- The "MonoLog" bar at the top of the window is gone; the window's own title already names the
  app, and the room goes to the vault.
- Neutral icons (Rename, Move to Recycle Bin, Restore Deleted and others) take a shade of the
  chosen colour theme, like the rest of the ribbon.
- Drop-down lists (Sort by, Group by, the defragment unit) show an arrow.
- The preview pane wraps long details (a UUID, a long name) instead of cutting them off.
- View and Settings no longer hide on narrow windows.
- On a narrow window the navigation pane narrows, then hides, after the preview pane has folded.

### Fixed
- A crash that could happen when a ribbon or a page was rebuilt after a zoom change.

### Security
- Newly found, not fixed yet: **M13** (medium). Deleting a file again within the same second as
  restoring it fails with a database error and leaves the vault's file map and chunk map out of
  step. It is present in every release since 0.1.0 and is listed in SECURITY.md; the fix is
  planned for 0.2.x.

## [0.1.2] (Alpha) — 2026-12-19

Release notes: [docs/release-notes/0.1.2-alpha.md](docs/release-notes/0.1.2-alpha.md).
It pairs and syncs with 0.1.1, and opens 0.1.1 vaults unchanged.

### Changed
- **Zoom now enlarges the whole window**, like zooming a page: text, buttons, ribbons, vault tiles,
  dialogs, icons, spacing and column widths grow together, from 80% to 200%. Before, only the file
  list's text and rows changed.
- Ctrl+Plus, Ctrl+Minus, Ctrl+0 and Ctrl + mouse wheel zoom on every page, including the vault
  list. With a touchpad, zoom changes once per full wheel step instead of on every small movement.
- **Every zoom level fits the window.** When room runs out, the window rearranges itself instead of
  growing past the screen:
  - the ribbon shows icons only (each label becomes the button's tooltip), and on a short window
    it hides its group captions, then gets lower;
  - the preview pane narrows, then folds to its thin strip; its details scroll inside it;
  - the vault list shows as many columns of tiles as fit, instead of always three;
  - in tables the Name column keeps some room and the other columns narrow, never below their own
    label;
  - the Mesh tab's peers panel narrows, its list scrolls, and the radar picture hides on short
    windows; View and Settings (not available yet) hide on narrow windows;
  - dialogs are never taller or wider than the screen: a long one scrolls.
- **The zoom level is saved in the app data folder** (`%LOCALAPPDATA%\MonoLog\settings.json` on
  Windows; `~/Library/Application Support/MonoLog` on macOS; `~/.config/MonoLog` on Linux), no
  longer in the vault list next to your vaults. A zoom level saved by 0.1.1 is carried over.
  Uninstalling removes it.

### Added
- On macOS, a trackpad pinch zooms (and Cmd takes the place of Ctrl in every shortcut, as usual).
- On the vault list: Ctrl+N creates a vault and Ctrl+O opens a vault file.
- More key tips on the vault list: tap Alt, then 1 to 9 to open one of the first nine vaults,
  G or L to show tiles or a list, and A for About.

## [0.1.1] (Alpha) — 2026-12-17

Release notes: [docs/release-notes/0.1.1-alpha.md](docs/release-notes/0.1.1-alpha.md).

### Added
- **Keyboard shortcuts** in the vault's file list:
  - Ctrl+C, Ctrl+X and Ctrl+V copy, cut and paste files and folders inside the vault. Pasting files
    copied in File Explorer ingests them. Only a random token goes on the system clipboard, never
    file names.
  - Ctrl+Plus, Ctrl+Minus and Ctrl+0 zoom the file list (80% to 200%), as does Ctrl + mouse wheel.
    The zoom level is remembered.
  - F1 lists every shortcut.
- **Key tips**, as in Microsoft Office: tap Alt to show a letter on each tab and ribbon button, then
  press the letter. Esc goes back one level.
- A new `LOCAL_COPY` opcode (`Q1009`) for Copy and Paste. Like every change to a vault, it runs
  through the TaSkewer queue.
- An **About** dialog (File menu, and a link on the Home page) with the version, copyright, license
  and a link to the source code.
- `NOTICE.md` (copyright and a plain-language license summary) and `TRADEMARKS.md`.
- Optional code signing of `MonoLog.exe`, the installer and the uninstaller (`MONOLOG_SIGN_ARGS`,
  see [docs/CODE_SIGNING.md](docs/CODE_SIGNING.md)).
- `monolog/secure_erase.py`: in-place wiping of key material, page-locking of the vault keys and
  one shredder for decrypted temp files.
- An automated test suite (`tests/`), continuous integration on GitHub Actions, Dependabot, and
  issue and pull-request templates.

### Changed
- **MonoLog Vault is now free software under the GNU AGPL-3.0-or-later.** 0.1.0 was released under
  the PolyForm Noncommercial License 1.0.0, which is kept in `LICENSES/` for the record. The
  release terms no longer limit use to noncommercial purposes.
- The installer is now named `MonoLog-Setup-<version>-alpha.exe`, and Windows lists the app as
  "MonoLog Vault 0.1.1 (Alpha)".
- Releases are now called **MonoLog Vault (Alpha)** instead of "Experimental Preview".
- MonoLog Vault is published by Varun Panicker. The copyright notice, the license's required notice,
  the installer's publisher and the app's file details carry the name.
- The installer's **Report a problem** button opens <https://monologvault.org/contact/> instead of
  starting an email.
- Re-keying a vault writes its temporary copy next to the vault, not in the temp folder. This fixes
  re-keying a vault kept on a different drive from `%TEMP%`.
- Clone transfers use a fresh, randomly named temp file instead of a predictable `<vault>.tmp`.

### Fixed
- Ghost Mode now detects an edit that keeps the file's size and modification time. The content
  check compared hashes made with two different algorithms, so it never matched.
- Removing leftover Ghost Mode files at uninstall no longer reads a whole file into memory to
  overwrite it.
- The master password, the PIN and the intermediate Argon2 output are zeroed after key
  derivation, and so are the raw copies of the vault keys made while unlocking. Before, the code
  only rebound the variable names.
- A paired device's name can no longer steer where a received vault is written (part of H3 in
  SECURITY.md).

## [0.1.0] (Alpha) — 2026-12-13

First public build, published as "Experimental Preview". See
[docs/release-notes/0.1.0-preview.md](docs/release-notes/0.1.0-preview.md).

The Windows build was replaced on 2026-12-17. The new build moves sync ledgers to
`%LOCALAPPDATA%\MonoLog\Ledgers` and rebuilds them if they are missing. It adds an "already
installed" dialog to Setup, makes uninstall remove everything except vaults and their ledgers, and
falls back to the default folder when the previous install drive is gone.

[Unreleased]: https://github.com/Monologvault/monolog/compare/v0.1.7...HEAD
[0.1.7]: https://github.com/Monologvault/monolog/releases/tag/v0.1.7
[0.1.6]: https://github.com/Monologvault/monolog/releases/tag/v0.1.6
[0.1.5]: https://github.com/Monologvault/monolog/releases/tag/v0.1.5
[0.1.4]: https://github.com/Monologvault/monolog/releases/tag/v0.1.4
[0.1.3]: https://github.com/Monologvault/monolog/releases/tag/v0.1.3
[0.1.2]: https://github.com/Monologvault/monolog/releases/tag/v0.1.2
[0.1.1]: https://github.com/Monologvault/monolog/releases/tag/v0.1.1
[0.1.0]: https://github.com/Monologvault/monolog/releases/tag/v0.1.0
