"""Best-effort erasure of secrets in memory and of plaintext files on disk.

What these helpers can and cannot promise (SECURITY.md has the full picture):

* wipe() zeroes a buffer in place. A bytearray is always wiped. A bytes object
  is wiped by writing into its own buffer, which only works on CPython and is
  only safe for bytes that this code created and nobody else holds (a fresh
  .encode(), a KDF output, a decrypted key before it is copied). Copies made
  earlier, and copies kept inside OpenSSL or liboqs, are out of reach.
* lock_memory() asks the OS to keep a buffer's page out of the page file
  (VirtualLock / mlock). It can fail (limits, permissions); callers carry on.
* shred_file() overwrites a file's contents with zeros, syncs them to the
  device, renames it to a random name and deletes it. On a hard disk with NTFS
  or ext4 that destroys the old contents. On SSDs, copy-on-write filesystems
  (APFS, Btrfs, ZFS), snapshots, Volume Shadow Copies and cloud-synced folders
  the old blocks may survive elsewhere, so it is never a guarantee.
"""
import ctypes
import os
import secrets
import sys

_CPYTHON = sys.implementation.name == "cpython"
_CHUNK = 1024 * 1024


def _address(buf: bytearray) -> int:
    return ctypes.addressof((ctypes.c_char * len(buf)).from_buffer(buf))


def wipe(buf) -> None:
    """Overwrite a secret with zeros, in place. None and empty buffers are ignored."""
    if buf is None:
        return
    n = len(buf)
    if n == 0:
        return
    if isinstance(buf, bytearray):
        ctypes.memset(_address(buf), 0, n)
    elif isinstance(buf, memoryview):
        if buf.readonly:
            raise TypeError("cannot wipe a read-only memoryview")
        buf.cast("B")[:] = bytes(n)
    elif isinstance(buf, bytes):
        # Length-0 and length-1 bytes are interpreter-wide singletons: never touch them.
        if not _CPYTHON or n < 2:
            return
        # A CPython bytes object ends with its data: n bytes followed by a NUL.
        offset = sys.getsizeof(buf) - n - 1
        ctypes.memset(id(buf) + offset, 0, n)
    else:
        raise TypeError(f"cannot wipe {type(buf).__name__}")


def lock_memory(buf: bytearray) -> bool:
    """Ask the OS not to page this buffer out. Returns False if it refused."""
    if not isinstance(buf, bytearray) or not buf:
        return False
    try:
        addr, size = _address(buf), len(buf)
        if sys.platform == "win32":
            return bool(ctypes.windll.kernel32.VirtualLock(ctypes.c_void_p(addr), ctypes.c_size_t(size)))
        libc = ctypes.CDLL(None, use_errno=True)
        return libc.mlock(ctypes.c_void_p(addr), ctypes.c_size_t(size)) == 0
    except (OSError, AttributeError, ValueError):
        return False


def unlock_memory(buf: bytearray) -> None:
    """Undo lock_memory(). Call it after wipe(), before dropping the buffer."""
    if not isinstance(buf, bytearray) or not buf:
        return
    try:
        addr, size = _address(buf), len(buf)
        if sys.platform == "win32":
            ctypes.windll.kernel32.VirtualUnlock(ctypes.c_void_p(addr), ctypes.c_size_t(size))
        else:
            ctypes.CDLL(None).munlock(ctypes.c_void_p(addr), ctypes.c_size_t(size))
    except (OSError, AttributeError, ValueError):
        pass


def shred_file(path: str) -> bool:
    """Zero a file's contents on disk, then remove it. Returns False if it did not exist.

    Raises OSError if the file exists but cannot be overwritten or removed (for
    example, it is still open in another program on Windows).
    """
    if not os.path.isfile(path):
        return False
    size = os.path.getsize(path)
    with open(path, "r+b", buffering=0) as f:
        zeros = bytes(min(size, _CHUNK))
        done = 0
        while done < size:
            step = min(_CHUNK, size - done)
            f.write(zeros[:step])
            done += step
        os.fsync(f.fileno())
        f.truncate(0)
        os.fsync(f.fileno())
    # A random name, so the original file name does not stay in the directory's free entries.
    hidden = os.path.join(os.path.dirname(path) or ".", secrets.token_hex(12))
    try:
        os.replace(path, hidden)
    except OSError:
        hidden = path
    os.remove(hidden)
    return True
