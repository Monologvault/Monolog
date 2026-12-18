# MonoLog Vault

MonoLog Vault keeps your files in a single encrypted vault file and syncs it directly between
your own devices over the local network. There is no server and no cloud account. Encryption is
AES-256-GCM with Argon2id, and devices pair and sync using post-quantum ML-KEM and ML-DSA.

It comes as a desktop app and a command-line app. The Windows installer is on
[monologvault.org](https://monologvault.org) and on the
[Releases](https://github.com/Monologvault/monolog/releases) page.

> **Alpha release. Not independently security-audited. Don't use it as the only copy of important
> data.**

## Run from source

You need Python 3.10 or newer (developed on 3.11).

```bash
python -m venv .venv
.venv\Scripts\activate                # Windows
# source .venv/bin/activate           # macOS / Linux
pip install -r requirements.txt
pip install -e . --no-deps
```

Don't run `pip install oqs`: that is an unrelated package and it breaks `liboqs-python`.

`liboqs-python` needs the liboqs library. Build it once:

```bash
git clone --depth 1 --branch 0.15.0 https://github.com/open-quantum-safe/liboqs
cmake -S liboqs -B liboqs/build -DBUILD_SHARED_LIBS=ON -DOQS_USE_OPENSSL=OFF -DOQS_BUILD_ONLY_LIB=ON
cmake --build liboqs/build --config Release
```

Then add the folder containing `oqs.dll` (or `liboqs.so` / `liboqs.dylib`) to `PATH`, or set
`OQS_INSTALL_PATH` to the install prefix.

Start the app:

```bash
python -m monolog          # desktop app
python -m monolog.cli      # command line
```

Run the tests:

```bash
pip install -r requirements-dev.txt
python -m pytest
```

How it works inside, how to build the installer, and the benchmarks are in
[docs/ARCHITECTURE.md](docs/ARCHITECTURE.md). Changes between versions are in
[CHANGELOG.md](CHANGELOG.md).

## Known issues

Known security issues, and how to report a new one privately, are listed in
[SECURITY.md](SECURITY.md).

## License

Copyright 2026 Varun Panicker. MonoLog Vault is free software under the
[GNU Affero General Public License, version 3 or later](LICENSE) (AGPL-3.0-or-later); see
[NOTICE.md](NOTICE.md) for a plain-language summary. Version 0.1.0 was released under the PolyForm
Noncommercial License, kept in [LICENSES/](LICENSES/PolyForm-Noncommercial-1.0.0.md) for the record.

- The MonoLog Vault name and logo are not covered by the license: see [TRADEMARKS.md](TRADEMARKS.md).
- Bundled third-party components keep their own licenses: see
  [THIRD_PARTY_NOTICES.md](THIRD_PARTY_NOTICES.md).
- Release builds also come with the [Alpha Release Terms and Conditions](RELEASE_TERMS.md).
