# Checking a download

From 0.1.7 on, every release has a signature for its checksums. With it you can check that a file you
downloaded is complete, and that it was published by whoever holds the MonoLog release key. You need
OpenSSL 3.5 or newer (`openssl version`).

Updates installed from inside the app don't need this: the app checks them itself, with the same key.

## 1. Get the files

Put these in one folder:

- the download itself, for example `MonoLog-Setup-0.1.7-alpha.exe`;
- `SHA256SUMS.txt` and `SHA256SUMS.txt.sig` of the same version, from the same page;
- the public key, [monolog-release-key.pem](monolog-release-key.pem). The website has it too, at
  <https://monologvault.org/monolog-release-key.pem>. It stays the same from release to release, so keep it.

## 2. Check the key

The SHA-256 of `monolog-release-key.pem` must be:

```text
55b83257d2c8c779b7d7f707deeaa63fc6225b93117e8c14c63e8114248c753d
```

## 3. Check the signature

```bash
openssl pkeyutl -verify -pubin -inkey monolog-release-key.pem -rawin -in SHA256SUMS.txt -sigfile SHA256SUMS.txt.sig -pkeyopt "context-string:MonoLog checksums v1"
```

It must answer `Signature Verified Successfully`. On Windows, Git for Windows brings a suitable OpenSSL. In
PowerShell, write `& "C:\Program Files\Git\usr\bin\openssl.exe"` in place of `openssl`.

## 4. Check the file

| System | Command | Good result |
|---|---|---|
| Windows (PowerShell) | `Select-String -SimpleMatch (Get-FileHash .\MonoLog-Setup-0.1.7-alpha.exe).Hash .\SHA256SUMS.txt` | prints the line with that file's name |
| Linux | `sha256sum --ignore-missing -c SHA256SUMS.txt` | the file's name and `OK` |
| macOS | `shasum -a 256 MonoLog-…` | the same value as in `SHA256SUMS.txt` |

If any step gives another result, don't run the file, and please [tell us](../SECURITY.md).

## What this proves, and what it doesn't

The signature shows that the holder of the release key published exactly these files. It holds even if the
download came from another place, or if the website was changed after the release.

It depends on having the right public key. Someone who took over both the website and this repository could
replace the key, its SHA-256 and the signature together. A key you kept from an earlier release protects you
from that; so does a copy of the app that is already installed, because the key is built into it.

It says nothing about whether the program is free of bugs, and Windows still shows its warning about an
unknown publisher, because it only looks at [code signing](CODE_SIGNING.md).

The signature is ML-DSA-65 (FIPS 204) over the exact bytes of `SHA256SUMS.txt`, with the context string
`MonoLog checksums v1`. A signature made for anything else, such as the app's update information, does not
pass here, and the other way round.
