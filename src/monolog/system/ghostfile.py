import tempfile
import secrets
import os
from pathlib import Path
import sys
import subprocess
import time
from monolog.secure_erase import shred_file


class CopyInUseError(PermissionError):
    """Another program still has the decrypted copy open, so it cannot be deleted yet."""

    def __init__(self, message="The decrypted copy is still open in another program. "
                               "Close it there, then try again."):
        super().__init__(message)


class GhostFileIO:
    def __init__(self):
        # The prefix lets the uninstaller find folders a crash left behind.
        self._tempdir_obj = tempfile.TemporaryDirectory(prefix="monolog_ghost_")
        self.tempdir = Path(self._tempdir_obj.name)
        self.writechunk = 2*1024*1024  
    
    def create_ghost_path(self, filename):
        basename = secrets.token_hex(16)
        filebase, filebase_extension = os.path.splitext(filename)
        ghost_filepath = os.path.join(self.tempdir, f"{basename}{filebase_extension}")
        return str(ghost_filepath)
    
    def write_decrypted_chunk(self, path, chunk):
        with open(path, 'ab') as tmp:
            tmp.write(chunk)


    def secure_shred(self, path):
        """Zero the decrypted copy on disk, then delete it (see secure_erase.shred_file)."""
        return shred_file(path)

    def wipe_session(self):
        """Shreds every decrypted copy of this session, then removes its folder.

        Raises CopyInUseError while another program has a copy open. The copy
        is untouched then, so it can still be saved.
        """
        for path in self.tempdir.rglob('*'):
            if path.is_file():
                self.secure_shred(self._take_away(path))
        self._tempdir_obj.cleanup()

    @staticmethod
    def _take_away(path):
        """Renames a copy, which Windows refuses while a program holds it open.

        shred_file() writes the zeros before it deletes, so without this check
        a copy that cannot be deleted would end up empty instead of untouched.
        """
        hidden = path.with_name(secrets.token_hex(16))
        for attempt in range(5):             # a virus scanner lets go of it after a moment
            try:
                with open(path, "r+b"):
                    pass
                os.replace(path, hidden)
                return hidden
            except PermissionError:
                if attempt == 4:
                    raise CopyInUseError() from None
                time.sleep(0.1)
    
    def launch_file(self, path):
        if sys.platform == "win32": #for windows
            os.startfile(path)
        elif sys.platform == "darwin": # macOS
            subprocess.call(["open", path])
        else: 
            subprocess.call(["xdg-open", path]) #for linux