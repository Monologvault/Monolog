# Code signing the Windows builds

Unsigned downloads make Chrome, Edge and Windows SmartScreen warn people ("not commonly
downloaded", "Windows protected your PC", "Unknown publisher"). An Authenticode signature puts a
verified publisher on `MonoLog.exe`, the installer and the uninstaller. The `AppPublisher` setting
in the installer and the "Company" field in the file details are only text: they do not remove the
warnings.

## 1. SignPath Foundation (the plan)

[SignPath Foundation](https://signpath.org) signs open-source projects for free. The certificate
belongs to SignPath Foundation, so Windows shows **"SignPath Foundation"** as the publisher. Their
conditions are at <https://signpath.org/terms>; the application form is at
<https://signpath.org/apply>.

### Their conditions, and where MonoLog Vault stands

| Condition | Status |
|---|---|
| OSI-approved license, **without commercial dual-licensing**, for all components | Done in 0.1.5. The code is AGPL-3.0-or-later only. The offer of other licensing and the planned CLA were removed; contributions will use the Developer Certificate of Origin (see `CONTRIBUTING.md`). |
| No proprietary components | Done. Every bundled component is open source (`THIRD_PARTY_NOTICES.md`). |
| Actively maintained, and already released in the form to be signed | **Open.** Publish 0.1.1 (Alpha) as a GitHub Release first. |
| Functionality described on the download page | Done (monologvault.org/downloads/windows/). |
| Sign only your own files | Done. Only `MonoLog.exe`, the installer and the uninstaller are signed; bundled libraries ship as they come. |
| No tools that find or exploit vulnerabilities | Done. Discovery only looks for MonoLog devices. |
| Privacy: data sent to systems the user did not choose must be described in a privacy policy, shown during installation, and possible to turn off | **Open.** While a vault is open, discovery announces the computer's name, a device identifier and a port on the local network (SECURITY.md, M4). The privacy section of the code signing policy describes it; the terms shown by the installer describe it too, but there is no setting to turn discovery off. The update check (since 0.1.6) is described in the terms, off until the user agrees, and can be turned off in Settings. |
| Announce system changes; provide an uninstaller | Done (Inno Setup installer and uninstaller). |
| Built from source in a verifiable way (CI), product name and version set the same in every build | **Open.** Needs a GitHub Actions release workflow. It must build liboqs from a pinned release instead of a local copy (SECURITY.md, D3). The name and version already come from `src/monolog/__init__.py`. |
| Each release approved by hand | SignPath asks an approver for every signing request. |
| Multi-factor authentication for every team member on GitHub and SignPath | **Check:** turn on 2FA for every account in the Monologvault organization, and require it in the organization settings. |
| Code signing policy on the home page and the download pages | Done: monologvault.org/code-signing/, linked from every page's footer. |

### Steps

1. Close the open rows above.
2. Apply at <https://signpath.org/apply> with: the project name (MonoLog Vault), the repository
   (https://github.com/Monologvault/monolog), the website (https://monologvault.org), the license
   (AGPL-3.0-or-later), a short description, the team (Varun Panicker: author, reviewer and
   approver) and the build system (GitHub Actions).
3. Once accepted: connect the repository to SignPath, add the release workflow (build on
   `windows-latest` from a `v*` tag, upload the unsigned files, submit the signing request with
   SignPath's GitHub action, approve it in SignPath, attach the signed files and `SHA256SUMS.txt`
   to the GitHub Release).
4. Change the website's code signing policy from "will carry" to "carry" for signed releases, and
   say from which version releases are signed.

Check a signed file with:

```powershell
Get-AuthenticodeSignature .\MonoLog-Setup-<version>-alpha.exe | Format-List Status, SignerCertificate
```

`Status` must be `Valid` and the subject must name SignPath Foundation.

## 2. Fallback: a certificate of your own

If SignPath does not accept the project, a certificate authority can issue an Authenticode
certificate in your legal name (Certum's open-source certificate is the cheapest; OV certificates
from Sectigo resellers, SSL.com or GlobalSign cost more). Since June 2023 the private key must live
on a hardware token or in the CA's cloud signing service. Prices and rules change: confirm them on
the CA's site. The rest of this file describes signing locally with such a certificate.

### Set up this computer (once)

1. Install signtool (part of the Windows SDK):
   `winget install Microsoft.WindowsSDK.10.0.26100`
2. **Hardware token:** install the CA's token driver (often SafeNet Authentication Client), plug the
   token in, then find the certificate's thumbprint:
   ```powershell
   Get-ChildItem Cert:\CurrentUser\My -CodeSigningCert | Format-List Subject, Thumbprint, NotAfter
   ```
   **Cloud signing service:** follow the CA's instructions for its signtool plug-in or its own
   signing command.

### Build signed

Set `MONOLOG_SIGN_ARGS` to the signtool arguments that come before the file name, then build as
usual:

```powershell
$env:MONOLOG_SIGN_ARGS = "sign /sha1 <THUMBPRINT> /fd sha256 /tr http://timestamp.sectigo.com /td sha256"
$env:MONOLOG_LIBOQS_SRC = "C:\path\to\liboqs-0.15.0"
.venv\Scripts\python.exe packaging\build.py
```

`packaging/build.py` then:

1. signs `MonoLog.exe` straight after PyInstaller, before it goes into the zip and the installer;
2. has Inno Setup sign `MonoLog-Setup-….exe` and the uninstaller (`SignedUninstaller=yes`);
3. runs `signtool verify /pa` on what it signed, and stops if the signature does not check out.

Always keep the timestamp (`/tr … /td sha256`). Without it, the signature stops being valid when the
certificate expires. With it, old releases stay valid. Use the timestamp URL your CA gives you.

With a hardware token, the token's PIN prompt appears once for each file signed. Without
`MONOLOG_SIGN_ARGS` the build still works: it prints "not code-signed", which is fine for people
building from source.

### Check the result

```powershell
Get-AuthenticodeSignature .\dist\windows\MonoLog-Setup-0.1.1-alpha.exe | Format-List Status, SignerCertificate
```

`Status` must be `Valid` and the subject must contain your name. In Explorer:
right-click the file, then **Properties → Digital Signatures**.

## 3. After the first signed release

- SmartScreen builds a **reputation** for your certificate from downloads. The first signed release
  may still show a warning for a while. It fades as people install it, and the reputation carries
  over to later releases signed with the same certificate.
- If a browser or antivirus calls the file *malicious* (not just "uncommon"), submit it as a false
  positive: Microsoft at <https://www.microsoft.com/wdsi/filesubmission>, and Google Safe Browsing
  through its report form.
- Renew the certificate before it expires, and keep the token somewhere safe. Anyone holding it and
  its PIN can publish software under that certificate.
- Update `SHA256SUMS.txt` and the website after signing, because signing changes the files'
  checksums.
