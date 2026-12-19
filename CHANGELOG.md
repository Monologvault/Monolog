# Changelog

All notable changes to MonoLog Vault are listed here, newest first. The format follows
[Keep a Changelog](https://keepachangelog.com/en/1.1.0/), and version numbers follow
[Semantic Versioning](https://semver.org/). Until 1.0.0, any release may change the vault format
or the sync protocol.

Every release so far is an alpha release, so versions are written as **0.1.1 (Alpha)**. A
version written without "(Alpha)" will mean a stable release.

## [Unreleased]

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

[Unreleased]: https://github.com/Monologvault/monolog/compare/v0.1.2...HEAD
[0.1.2]: https://github.com/Monologvault/monolog/releases/tag/v0.1.2
[0.1.1]: https://github.com/Monologvault/monolog/releases/tag/v0.1.1
[0.1.0]: https://github.com/Monologvault/monolog/releases/tag/v0.1.0
