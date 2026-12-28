"""Tells when the program that a decrypted copy was opened in has closed it (Windows).

Windows does not report that, and no single sign is enough: Word keeps the file
open, but Notepad reads it once and lets go; and a program with tabs shows only
the name of the tab in front. So OpenWatch follows two signs: the windows that
have the copy's name in their title, and whether a program holds the file. The
copy has a random name, so a title cannot match by accident.

A wrong "closed" would shred the copy under a running editor. Whenever the signs
do not settle it, the answer is therefore UNSURE, and the user decides.
"""
import os
import sys
import time

SUPPORTED = sys.platform == "win32"

STARTING, OPEN, CLOSED, UNSURE = "starting", "open", "closed", "unsure"

if SUPPORTED:
    import ctypes
    from ctypes import wintypes

    _user32 = ctypes.WinDLL("user32")
    _kernel32 = ctypes.WinDLL("kernel32", use_last_error=True)
    _EnumProc = ctypes.WINFUNCTYPE(wintypes.BOOL, wintypes.HWND, wintypes.LPARAM)
    _kernel32.OpenProcess.restype = wintypes.HANDLE
    _kernel32.WaitForSingleObject.argtypes = [wintypes.HANDLE, wintypes.DWORD]
    _kernel32.CloseHandle.argtypes = [wintypes.HANDLE]
    _kernel32.CreateFileW.restype = wintypes.HANDLE
    _kernel32.CreateFileW.argtypes = [wintypes.LPCWSTR, wintypes.DWORD, wintypes.DWORD, ctypes.c_void_p,
                                      wintypes.DWORD, wintypes.DWORD, wintypes.HANDLE]
    _SYNCHRONIZE, _GENERIC_READ, _OPEN_EXISTING, _SHARING_VIOLATION = 0x00100000, 0x80000000, 3, 32
    _INVALID_HANDLE = wintypes.HANDLE(-1).value


def windows_named(text: str) -> set:
    """The process ids of the visible windows with text in their title."""
    found = set()

    def visit(hwnd, _):
        if _user32.IsWindowVisible(hwnd):
            title = ctypes.create_unicode_buffer(512)
            _user32.GetWindowTextW(hwnd, title, 512)
            if text in title.value:
                pid = wintypes.DWORD()
                _user32.GetWindowThreadProcessId(hwnd, ctypes.byref(pid))
                found.add(pid.value)
        return True

    _user32.EnumWindows(_EnumProc(visit), 0)
    return found


def is_held(path: str) -> bool:
    """True if a program has the file open.

    Tries to open it without sharing. While a program holds the file, that fails
    and changes nothing. If none does, the file is taken for some microseconds,
    in which a program's own save could fail, so look() asks as rarely as it can.
    (The Restart Manager, made for this question, keeps the file for 20 ms.)
    """
    handle = _kernel32.CreateFileW(path, _GENERIC_READ, 0, None, _OPEN_EXISTING, 0, None)
    if handle == _INVALID_HANDLE:
        return ctypes.get_last_error() == _SHARING_VIOLATION
    _kernel32.CloseHandle(handle)
    return False


class OpenWatch:
    """Call look() every two seconds or so. It takes about a millisecond."""

    START_SECONDS = 30.0        # a program that shows nothing for this long is not one we can follow
    SAMPLES = (6.0, 30.0)       # seconds after the first sign: is the file held?

    def __init__(self, path: str):
        self.path = path
        self.name = os.path.splitext(os.path.basename(path))[0]
        self._launched = time.monotonic()
        self._first = None      # when the first sign was seen
        self._quiet = 0         # looks in a row without a sign
        self._held = False      # the last look had no window, but the file was held
        self._samples = []
        self._programs = {}     # process id -> handle, of the programs that showed the name

    @property
    def _keeps_it_open(self) -> bool:
        """The program holds the file all the time, so letting go means closing.
        Every program holds it while loading, which is why one sample is not enough."""
        return self._samples == [True, True]

    def look(self) -> str:
        now = time.monotonic()
        showing = windows_named(self.name)
        for pid in showing - set(self._programs):
            self._programs[pid] = _kernel32.OpenProcess(_SYNCHRONIZE, False, pid)

        starting = self._first is None and now - self._launched < self.START_SECONDS
        self._held = not showing and (self._keeps_it_open or self._held or starting) and is_held(self.path)
        if showing or self._held:
            self._quiet = 0
            self._first = self._first or now
            taken = len(self._samples)
            if taken < len(self.SAMPLES) and now - self._first >= self.SAMPLES[taken]:
                self._samples.append(self._held or is_held(self.path))
            return OPEN

        if self._first is None:
            return STARTING if starting else UNSURE
        self._quiet += 1
        if self._quiet < 2:                           # some programs let go for a moment when they save
            return OPEN
        if self._keeps_it_open or (self._programs and self._all_ended()):
            return CLOSED
        return UNSURE                                 # still running: another tab may be in front

    def _all_ended(self) -> bool:
        return all(handle and _kernel32.WaitForSingleObject(handle, 0) == 0 for handle in self._programs.values())

    def __del__(self):
        for handle in self._programs.values():
            if handle:
                _kernel32.CloseHandle(handle)
