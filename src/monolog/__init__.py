"""MonoLog: encrypted .scaf vaults with post-quantum peer-to-peer sync.

Subpackages: crypto_core, daemons, network, orchestrator, system, vaultmap
(the backend), gui (the PySide6 desktop app) and cli (the terminal app).
Keep this file free of heavy imports: build tools read the version from it.
"""

__version__ = "0.1.6"
# The release stage: Alpha now, then Beta, then "" for the first stable release.
# Write versions as "0.1.1 (Alpha)": a bare "0.1.1" would read as a stable release.
RELEASE_CHANNEL = "Alpha"
VERSION_LABEL = f"{__version__} ({RELEASE_CHANNEL})" if RELEASE_CHANNEL else __version__
# The sync protocol two devices must share. Raise it only when an older release
# could no longer sync with this one; every release up to 0.1.x speaks 1.
PROTOCOL_VERSION = 1
APP_NAME = "MonoLog"
APP_TITLE = "MonoLog Vault (Alpha)"
# The person who publishes and signs the builds (installer "Publisher", file "Company").
PUBLISHER = "Varun Panicker"
# Must match the copyright line in NOTICE.md.
COPYRIGHT = "Copyright 2026 Varun Panicker"
WEBSITE = "https://monologvault.org"
# The AGPL asks that people can find the source of the program they use.
SOURCE_URL = "https://github.com/Monologvault/monolog"
# Where "Report a problem" (in the installer and the app) sends people.
REPORT_URL = "https://monologvault.org/contact/#report"
LICENSE = "GNU AGPL-3.0-or-later"
