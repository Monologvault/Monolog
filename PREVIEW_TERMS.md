# MonoLog Vault — Experimental Preview Terms and Conditions

Version 0.1.0 · 13 December 2026

These terms apply to the MonoLog Vault experimental preview builds, which are the "preview". They
cover the installer, the app and the command-line tool. Read them before you install. **By
installing or using the preview, you agree to these terms and to the PolyForm Noncommercial
License 1.0.0 in `LICENSE.md`.**

The License gives you the right to use, copy, modify and share MonoLog Vault. These terms do not
take away any right the License gives you. They describe what the preview is, and they set out
the risks you accept by using it.

## 1. This is experimental software

- The preview is unfinished. It may contain bugs that crash the app, damage a vault or make a
  vault unreadable.
- The vault file format, the sync protocol and the features may change in later versions, without
  any guarantee that older vaults or devices will keep working with them.
- A preview may be withdrawn or replaced at any time.
- **The preview is not intended for production or critical use.**

## 2. Security

- **MonoLog Vault has not been independently security-audited.**
- Known security weaknesses are open, and some are serious. For example, a device on the same
  network may be able to:
  - interfere with pairing;
  - obtain a cloned vault;
  - trigger a remote wipe.

  They are all listed in `SECURITY.md`.
- Because the app is written in Python, passwords, keys and decrypted file contents cannot be
  reliably erased from memory. They may also be written to the page file or hibernation file.
- **Don't use the preview as the only copy of important data.** Don't use it to protect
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
- Uninstalling removes the app and everything it keeps on your computer, including the device keys,
  settings and list of trusted devices, **except your vaults and their sync ledgers**. Delete those
  yourself if you no longer need them.

## 4. Network and privacy

- The preview has no accounts, no telemetry and no analytics. It does not connect to the
  internet.
- To find and sync your devices, it uses your **local network**:
  - It announces this computer's name, a device identifier and a port number to other devices on
    the same network.
  - During pairing, the two devices exchange their names and models.
- Use pairing and sync only on networks you trust.

## 5. Permitted use

- You may use the preview **only for noncommercial purposes**, as `LICENSE.md` defines them,
  unless you have a separate commercial license (licensing@monologvault.org).
- **You are responsible for complying with the laws that apply to you.** That includes laws on
  the use, import and export of encryption software.
- Do not use the preview to harm others or to break the law.

## 6. No warranty

**The preview is provided "as is" and "as available", without any warranty of any kind.** That
includes any warranty that it is:
- secure;
- free of errors;
- fit for a particular purpose;
- compatible with future versions.

The License's own disclaimer also applies.

## 7. Limitation of liability

To the fullest extent the law allows, the MonoLog Vault developers are not liable for any loss
or damage arising from the preview or your use of it, however it is caused. That includes:
- loss or corruption of data;
- disclosure of data;
- loss of access to a vault;
- any indirect or consequential loss.

Some jurisdictions do not allow some of these limits. Where they do not, the limits apply as far
as the law permits.

## 8. Support and updates

- **We have no obligation to provide support, fixes or updates.**
- The preview does not update itself. Install new previews yourself from monologvault.org or the
  project's GitHub Releases page.
- If you send us feedback, you agree that we may use it freely to improve MonoLog Vault.

## 9. Changes to these terms

Later previews may come with updated terms. The terms included with the version you install apply
to that version.

## 10. Contact

- **Licensing:** licensing@monologvault.org
- **Security:** security@monologvault.org (see `SECURITY.md`)
- **Website:** https://monologvault.org
