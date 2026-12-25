"""Facts about the .scaf file that every part of MonoLog shares.

The format version, the magic number, the version note and the crash-recovery
backups. Only the standard library is used here, so the uninstaller's cleanup can
use it even when a library is missing. The byte layout is in system/vaultio.py.

The rules for every change to the format:
1. A newer MonoLog opens every older vault (tests/data/old_vaults).
2. Add things in a way older versions skip, as the version note does. Then older
   versions open newer vaults too, and at most the patch number goes up.
3. Only when that is impossible, raise major or minor: older versions then refuse
   the vault with a clear message and leave it unchanged.
"""
import struct

MAGIC = b"SCAF"

# The format this release writes, (major, minor, patch). Raise major or minor
# when an older MonoLog could no longer read the file, patch when it still can.
VERSION = (0, 1, 0)
VERSION_TEXT = ".".join(str(n) for n in VERSION)

# A newer MonoLog always opens the vaults of an older one. Copies from before the
# first public release wrote 1.0.0 into vaults laid out exactly like 0.1.0. They
# still open, so no later format may ever be given that number.
PRE_RELEASE = (1, 0, 0)

# VaultIO saves <vault>.ahs (header), .als (key lockbox) and .ams (map pointer)
# before it changes those zones and deletes them afterwards, so they only
# survive an interrupted write. Suffix -> exact size in bytes.
BACKUP_SIZES = {".ahs": 23, ".als": 60, ".ams": 44}
# A backup that has been used is kept under this extra suffix and never applied again.
USED_SUFFIX = ".restored"


# The version note: the MonoLog version that last opened the vault. It sits right
# behind the map, encrypted with the DEK, and is not part of the length the map
# pointer gives. Releases up to 0.1.5 never read it; a map they write has none.
_NOTE = ">8s3H2x"
_NOTE_TAG = b"LASTOPEN"
NOTE_SIZE = 12 + struct.calcsize(_NOTE) + 16      # IV, content, GCM tag


def pack_note(app_version: str) -> bytes:
    return struct.pack(_NOTE, _NOTE_TAG, *(int(n) for n in app_version.split(".")))


def unpack_note(content: bytes) -> str:
    """The app version in a decrypted note, or "" if it is something else."""
    if len(content) != struct.calcsize(_NOTE) or not content.startswith(_NOTE_TAG):
        return ""
    return ".".join(str(n) for n in struct.unpack(_NOTE, content)[1:])


class VaultFormatError(ValueError):
    """The file is not a vault, or a newer MonoLog wrote it."""


def check(magic: bytes, major: int, minor: int, patch: int, *_rest):
    """Raises VaultFormatError unless this release can open a vault with this header."""
    if magic != MAGIC:
        raise VaultFormatError("This file is not a MonoLog vault, or its header is damaged.")
    if (major, minor, patch) != PRE_RELEASE and (major, minor) > VERSION[:2]:
        raise VaultFormatError(
            f"This vault was written by a newer version of MonoLog (vault format {major}.{minor}.{patch}; "
            f"this version opens formats up to {VERSION[0]}.{VERSION[1]}). Update MonoLog to open it. "
            "Nothing was changed.")
