# MonoLog Vault (Alpha) — Terms and Conditions

For MonoLog Vault 0.1.7 (Alpha) · 28 December 2026

These terms apply to the MonoLog Vault alpha release builds (the "alpha release"). They
cover the installer, the app and the command-line tool. Read them before you install. **By
installing or using the alpha release, you accept the risks these terms describe.**

MonoLog Vault is free software under the GNU Affero General Public License, version 3 or later (the
"License", in `LICENSE`; a plain-language summary is in `NOTICE.md`). The License gives you the right
to use, study, copy, modify and share MonoLog Vault, for any purpose. These terms do not restrict or
take away any right the License gives you. They describe what the alpha release is, and they set
out the risks you accept by using it.

## 1. This is alpha software

- The alpha release is unfinished. It may contain bugs that crash the app, damage a vault or make a
  vault unreadable.
- The vault file format, the sync protocol and the features may change in later versions, without
  any guarantee that older vaults or devices will keep working with them.
- An alpha release may be withdrawn or replaced at any time.
- **The alpha release is not intended for production or critical use.**

## 2. Security

- **MonoLog Vault has not been independently security-audited.**
- Known security weaknesses are open, and some are serious. For example, a device on the same
  network may be able to:
  - interfere with pairing;
  - obtain a cloned vault;
  - trigger a remote wipe.

  They are all listed in `SECURITY.md`.
- MonoLog erases passwords, keys and decrypted data from memory where it can, but because the app
  is written in Python, it cannot guarantee that every copy is erased. Copies may also be written to
  the page file or hibernation file. `SECURITY.md` explains what is and is not erased.
- **Don't use the alpha release as the only copy of important data.** Don't use it to protect
  information whose loss or exposure could seriously harm you or anyone else, such as medical,
  financial, legal or safety-critical information.
- Report vulnerabilities privately, as `SECURITY.md` describes.

## 3. Your data and passwords

- Your vaults are stored only on your own devices, in the places you choose, by default
  `%USERPROFILE%\MonoLog`. Device keys are kept in Windows Credential Manager.
- **We never receive your passwords, PINs, keys or files.** If you forget the master password or
  the PIN of a vault, **no one can recover that vault.**
- You are responsible for keeping your own backups.
- Each vault's sync ledger is kept in `%LOCALAPPDATA%\MonoLog\Ledgers`. If it is missing, for
  example after copying a vault to another computer, MonoLog rebuilds it from the vault.
- Installing a newer version over this one keeps your vaults, device keys, trusted devices and
  settings.
- Uninstalling removes the app and asks whether to also remove the device keys, the list of trusted
  devices, the settings and the log. **Your vaults and their sync ledgers are always kept.** Delete
  those yourself if you no longer need them.

## 4. Network and privacy

- The alpha release has no accounts, no telemetry and no analytics.
- **It connects to the internet only to look for updates, and only if you agree.** The desktop app asks
  the first time it starts, and you can change your answer in Settings > General at any time:
  - If you agree, it asks monologvault.org once a day whether there is a newer version. "Check now" in
    Settings asks once.
  - The request contains nothing about you, your vaults, your computer or the version you use. Like any
    website, the server sees your IP address. The website is hosted by GitHub.
  - An update is downloaded only when you choose to download it.
- To find and sync your devices, it uses your **local network**:
  - It announces this computer's name, a device identifier, a port number and its MonoLog version to
    other devices on the same network.
  - During pairing, the two devices exchange their names, models and MonoLog versions.
- Use pairing and sync only on networks you trust.

## 5. Your responsibilities

- The License sets out what you may do with MonoLog Vault. If you share copies, modified or not,
  follow its conditions: keep them under the same License and make the source code available.
- **You are responsible for complying with the laws that apply to you.** That includes laws on
  the use, import and export of encryption software.
- The MonoLog Vault name and logo are not covered by the License; see `TRADEMARKS.md`.

## 6. No warranty

**The alpha release is provided "as is" and "as available", without any warranty of any kind.** That
includes any warranty that it is:
- secure;
- free of errors;
- fit for a particular purpose;
- compatible with future versions.

The License's own disclaimer of warranty (sections 15 and 16 of the License) also applies.

## 7. Limitation of liability

To the fullest extent the law allows, the MonoLog Vault developers are not liable for any loss
or damage arising from the alpha release or your use of it, however it is caused. That includes:
- loss or corruption of data;
- disclosure of data;
- loss of access to a vault;
- any indirect or consequential loss.

Some jurisdictions do not allow some of these limits. Where they do not, the limits apply as far
as the law permits.

## 8. Support and updates

- **We have no obligation to provide support, fixes or updates.**
- The alpha release never installs an update by itself. If you use the update check, the app offers a new
  release and starts its installer when you tell it to, after checking the release signature and the
  checksum. You can also install new releases yourself from monologvault.org or the project's GitHub
  Releases page.
- If you send us feedback, you agree that we may use it freely to improve MonoLog Vault.

## 9. Changes to these terms

Later releases may come with updated terms. The terms included with the version you install apply
to that version.

## 10. Contact

- **Security:** security@monologvault.org (see `SECURITY.md`)
- **Everything else:** admin@monologvault.org
- **Website:** https://monologvault.org
