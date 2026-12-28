import os
import hashlib
import hmac
import time
import struct
import concurrent.futures
import threading
import portalocker
from collections import deque
from contextlib import contextmanager

from monolog import __version__, vaultformat
from monolog.crypto_core import MfaKdf, AesGcm
from monolog.vaultmap import VaultMap, VaultDatabase
from monolog.system import VaultIO, GhostFileIO, CopyInUseError, IDGenerator, TransferProgress
from monolog.secure_erase import wipe, lock_memory, unlock_memory
from monolog.daemons import SyncLedger
from monolog.daemons.syncledger import ledger_path_for, adopt_legacy_ledger

class VaultManager:
    def __init__(self, filepath):
        self.filepath = filepath
        # The ledger is this device's sync state, kept in the per-user app
        # data folder rather than next to the .scaf (see syncledger.py).
        self.ledgerpath = ledger_path_for(self.filepath)
        self.vaultio = VaultIO(self.filepath)
        #==================================
        self.io_lock = threading.RLock()
        #==================================
        self.progress = TransferProgress()
        # Files that are open for editing: {path of the decrypted copy: its checkout_file() dict}.
        self._checkouts = {}
        # Failure countdown for peer files this vault has no row for yet.
        self._absent_sync_state = {}
        # Size of the last metadata map written, for sizing network checkpoints.
        self._last_map_len = 0
        self.lock_filepath = self.filepath + ".lock"
        self.os_lock_handle = open(self.lock_filepath, 'w')
        try:
            if os.path.exists(self.lock_filepath):
                os.remove(self.lock_filepath)
        except OSError:
            pass
        try:
            portalocker.lock(self.os_lock_handle, portalocker.LOCK_EX | portalocker.LOCK_NB)
            
            self.os_lock_handle.write("Your Vault is locked by Secure Vault")
            self.os_lock_handle.flush()

        except portalocker.exceptions.LockException:
            self.os_lock_handle.close()
            raise PermissionError("This vault is already open in another process")

    # Category 1 : Lifecycle and Authentication

    def create_new_vault(self, master_pass, weak_pass):
        if os.path.exists(self.filepath):
            raise FileExistsError("File already exists!")
        #==================================   
        salt = os.urandom(16)
        self.salt = salt                      # CHANGE_PASS reads it, as after unlock_hash()
        kdf = MfaKdf(existing_salt = salt)
        self._set_keys(kdf.derive(master_pass, weak_pass), os.urandom(32))
        dek_aesgcm = AesGcm(self.kek_hash)
        dek_iv, encrypted_dek = dek_aesgcm.encrypt_cipherstream(self.dek)
        #==================================
        local_aesgcm = AesGcm(self.dek)
        map_identifier_iv = os.urandom(12)
        P, L = 127, 0
        map_identifier_pt = struct.pack('>QQ', P, L)
        _, map_identifier_ct = local_aesgcm.encrypt_cipherstream(map_identifier_pt, map_identifier_iv)
        #==================================
        self.vaultio.initialize_new_vault(vaultformat.VERSION_TEXT, salt, dek_iv, encrypted_dek, map_identifier_iv, map_identifier_ct)
        salt, map_identifier_iv, map_identifier_ct = b"", b"", b""
        self.hashmap = VaultMap()
        self.vaultdb = VaultDatabase()
        self.last_opened_with = __version__
        #==================================
        # A brand-new vault has no history. A ledger already at this path
        # belongs to an earlier vault that was saved under the same name.
        if os.path.exists(self.ledgerpath):
            os.remove(self.ledgerpath)
        self.ledger = SyncLedger(self.ledgerpath, self.dek)


    def unlock_hash(self, master_password, weak_password):
        header = self.vaultio.read_header()
        vaultformat.check(*header)            # not a vault, or from a newer MonoLog: say so, change nothing
        self.check, self.major, self.minor, self.patch, self.salt = header
        #==================================
        kdf = MfaKdf(existing_salt = self.salt)
        raw_kek = kdf.derive(master_password, weak_password)
        #==================================
        dek_iv, encrypted_dek = self.vaultio.read_lockbox()
        try:
            raw_dek = AesGcm(raw_kek).decrypt_cipherstream(dek_iv, encrypted_dek)
        except Exception:
            wipe(raw_kek)
            raise
        self._set_keys(raw_kek, raw_dek)

    def _set_keys(self, raw_kek: bytes, raw_dek: bytes):
        """Keep the KEK and DEK only as bytearrays (wiped on lock), locked out of the
        page file where the OS allows it, and zero the bytes they were made from."""
        self.kek_hash = bytearray(raw_kek)
        self.dek = bytearray(raw_dek)
        wipe(raw_kek)
        wipe(raw_dek)
        lock_memory(self.kek_hash)
        lock_memory(self.dek)


    def boot_vault(self):
        if not os.path.exists(self.filepath):
            raise FileNotFoundError("Vault does not exist!")

        vaultformat.check(*self.vaultio.read_header())
        self._load_state_from_disc()
        # Read before this version leaves its own note: "" for 0.1.5 and earlier.
        self.last_opened_with = self._read_version_note()
        self._open_ledger()

    def open_vault(self, master_password, weak_password) -> list:
        """unlock_hash() and boot_vault(), with recovery from an interrupted write.

        If the vault does not open but its crash-recovery backups make it open
        with THIS password, they are put back first. Returns the suffixes of
        the backups used ([] normally); they are kept as *.restored.

        The repair writes to the .scaf without the skewer because there is none
        yet: this process holds the vault's exclusive OS lock (__init__) and no
        service, sync or skewer thread exists before the vault is open.
        """
        try:
            self.unlock_hash(master_password, weak_password)
            self.boot_vault()
            return []
        except Exception:
            backups = self.vaultio.backups()
            if not backups or not self._opens_with(backups, master_password, weak_password):
                raise
        with self.io_lock:
            self.vaultio.rescue_vault()
        self.unlock_hash(master_password, weak_password)
        self.boot_vault()
        self.vaultio.retire_backups(backups)
        return sorted(backups)

    def _opens_with(self, backups: dict, master_password, weak_password) -> bool:
        """Read-only dry run: would the vault decrypt (key, pointer and map)
        with these backups in place of the zones they cover? False for a wrong
        password too."""
        try:
            header, lockbox, pointer = self.vaultio.read_zones(backups)
            vaultformat.check(*header)
            kek = MfaKdf(existing_salt=header[4]).derive(master_password, weak_password)
            dek = AesGcm(kek).decrypt_cipherstream(*lockbox)
            aes = AesGcm(dek)
            offset, length = struct.unpack('>QQ', aes.decrypt_cipherstream(*pointer))
            if length:
                blob = self.vaultio.read_map(offset, length)
                aes.decrypt_cipherstream(blob[:12], blob[12:])
            return True
        except Exception:
            return False

    def _open_ledger(self):
        """Opens this device's ledger for the vault, rebuilding it if there is none.

        Runs while the vault is being opened, before the skewer exists, under
        io_lock. It writes only the ledger file in the app data folder, never
        the .scaf.

        * A ledger from an older release, next to the vault, is moved into
          the ledger folder once.
        * No usable ledger (vault copied in by pen drive, ledger deleted, or
          a file at this path from another vault): rebuild it from the map,
          every file at its latest v_ts. Without this the device would
          announce an empty state on its first sync and peers would treat
          every file in it as one it has never seen.
        """
        with self.io_lock:
            try:
                adopt_legacy_ledger(self.filepath, self.ledgerpath)
            except OSError:
                pass
            self.ledger = SyncLedger(self.ledgerpath, self.dek)
            if self.ledger.needs_rebuild:
                self.ledger.rebuild(self.vaultdb.generate_sync_ledger())

    def _load_state_from_disc(self):
        """Rebuilds hashmap + vaultdb from the live Zone 2 map on disk.

        Used by boot_vault(), and as the rollback path for a batch commit that
        failed after mutating in-memory state: the on-disk vault still holds
        the last consistent map, and every committed mutation ends in a
        sync_map_to_disc(), so re-reading it discards exactly the uncommitted
        work and nothing else.

        If the read fails, hashmap and vaultdb stay None. lock_vault() then
        has no map to write, so it cannot replace the vault's real map with
        an empty one.
        """
        local_aesgcm = AesGcm(self.dek)
        P, L = self._map_location()
        self._last_map_len = L

        if getattr(self, 'vaultdb', None) is not None:
            try:
                self.vaultdb.close_connection()
            except Exception:
                pass
        if getattr(self, 'hashmap', None) is not None:
            self.hashmap.destroy()
        self.hashmap = None
        self.vaultdb = None

        hashmap = VaultMap()
        vaultdb = VaultDatabase()
        if L != 0:
            map_cipher = self.vaultio.read_map(P, L)
            map_iv, map_cipher = map_cipher[:12], map_cipher[12:]
            map_pt = local_aesgcm.decrypt_cipherstream(map_iv, map_cipher)
            vaultdb.db_map_sync(hashmap.stitch(map_pt))
            del map_pt
        self.hashmap, self.vaultdb = hashmap, vaultdb

    def _map_location(self) -> tuple:
        """(offset, length) of the live map in the .scaf."""
        return struct.unpack(">QQ", AesGcm(self.dek).decrypt_cipherstream(*self.vaultio.read_pointer()))

    # ----- The version note (monolog/vaultformat.py) ---------------------

    @staticmethod
    def version_note(aesgcm: AesGcm) -> bytes:
        """This version's note, encrypted. Whoever writes a map puts it behind it."""
        return b"".join(aesgcm.encrypt_cipherstream(vaultformat.pack_note(__version__)))

    def _read_version_note(self) -> str:
        """The MonoLog version that last opened the vault, or "" without a readable note."""
        end = sum(self._map_location())
        note = self.vaultio.read_cargo(end, end + vaultformat.NOTE_SIZE)
        try:
            return vaultformat.unpack_note(AesGcm(self.dek).decrypt_cipherstream(note[:12], note[12:]))
        except Exception:
            return ""                         # none, or file data that an interrupted write left there

    def stamp_version(self) -> bool:
        """Notes in the vault that this version opened it (LOCAL_STAMP).

        True if it wrote something. The note goes right behind the live map. If
        anything but a note is there already, a new map is written instead,
        which brings its own.
        """
        with self.io_lock:
            found = self._read_version_note()
            if found == __version__:
                return False
            end = sum(self._map_location())
            if found or self.vaultio.get_eof() == end:
                self.vaultio.write_note(end, self.version_note(AesGcm(self.dek)))
            else:
                self.sync_map_to_disc()
            return True

    def lock_vault(self):
        with self.io_lock:  
            if hasattr(self, 'hashmap') and self.hashmap is not None:
                self.sync_map_to_disc()
                self.hashmap.destroy()
                del self.hashmap
            
            if hasattr(self, 'vaultdb') and self.vaultdb is not None: 
                self.vaultdb.close_connection()
                del self.vaultdb
        
            if hasattr(self, 'os_lock_handle'):  
                portalocker.unlock(self.os_lock_handle)
                self.os_lock_handle.close()
                if os.path.exists(self.lock_filepath):
                    try:
                        os.remove(self.lock_filepath)
                    except OSError:
                        pass
            if hasattr(self, 'kek_hash') and self.kek_hash:
                wipe(self.kek_hash)
                unlock_memory(self.kek_hash)
                del self.kek_hash
                
            if hasattr(self, 'ledger') and self.ledger is not None:
                self.ledger.close()
                del self.ledger
                
            if hasattr(self, 'dek') and self.dek:
                wipe(self.dek)
                unlock_memory(self.dek)
                del self.dek

    def release_without_saving(self):
        """Undoes a failed open, or a cancelled clone, and writes nothing to the vault.

        lock_vault() is for a vault that opened: it saves the map first. This
        only drops the in-memory state, wipes the keys and gives back the OS
        lock. Call it before the vault's services start. Safe to call twice.
        """
        with self.io_lock:
            for name, close in (("hashmap", "destroy"), ("vaultdb", "close_connection"), ("ledger", "close")):
                obj = getattr(self, name, None)
                setattr(self, name, None)
                if obj is not None:
                    try:
                        getattr(obj, close)()
                    except Exception:
                        pass
            for name in ("kek_hash", "dek"):
                key = getattr(self, name, None)
                setattr(self, name, None)
                if key:
                    wipe(key)
                    unlock_memory(key)
            handle = getattr(self, "os_lock_handle", None)
            if handle is not None and not handle.closed:
                try:
                    portalocker.unlock(handle)
                except Exception:
                    pass
                handle.close()
                try:
                    os.remove(self.lock_filepath)
                except OSError:
                    pass

    # Category 2 : Data Modification (Ingest, Rename, Delete)

    def _chunked_coordinates(self, filepath :str, chunk_io : int = 2*1024*1024):
        filesize = os.path.getsize(filepath)
        if filesize == 0:
            # An empty file still needs exactly one chunk. range(0, 0, chunk_io)
            # yields nothing, which stores the file with zero chunks -- and
            # decrypt_file() then raises FileNotFoundError, so the vault could not
            # hold an empty file at all. AES-GCM of b"" is a valid 16 byte tag
            # that decrypts back to b"", so one zero length coordinate round
            # trips correctly.
            yield (filepath, 0, 0)
            return
        for offset in range(0, filesize, chunk_io):  
            size = min(chunk_io, filesize - offset)
            yield (filepath, offset, size)
    
    def _worker_encrypt(self, chunked_coordinates : tuple):
        chunk_io = 2*1024*1024
        filepath, offset, size = chunked_coordinates
        local_aesgcm = AesGcm(self.dek)
        with open(filepath, 'rb') as f:
            f.seek(offset)
            pt_chunk = f.read(size)
        iv, ciphertext = local_aesgcm.encrypt_cipherstream(pt_chunk)
        return iv, ciphertext

    def _encrypt_window(self, executor, coordinate_iter, chunk_io: int = 2 * 1024 * 1024,
                        budget_bytes: int = 32 * 1024 * 1024):
        """Yields (iv, ciphertext) with a bounded number of chunks in flight.

        concurrent.futures.Executor.map() submits every task up front, so it
        would hold the entire encrypted file -- or, across a folder walk, the
        entire folder -- in RAM before the consumer appends the first chunk.

        The bound is on bytes, not tasks: each in-flight chunk costs roughly
        its plaintext plus its ciphertext, so the window is budget / 2x chunk.
        """
        window = max(2, budget_bytes // max(1, 2 * chunk_io))

        pending = deque()
        for coordinates in coordinate_iter:
            pending.append(executor.submit(self._worker_encrypt, coordinates))
            if len(pending) >= window:
                yield pending.popleft().result()
        while pending:
            yield pending.popleft().result()

    def sync_map_to_disc(self):
        with self.io_lock:
            local_aesgcm = AesGcm(self.dek)
            nmap = self.vaultdb.get_complete_meta()
            
            # Patch structural mismatch between DB ('uuid') and HashMap ('file_id')
            for row in nmap:
                if 'uuid' in row and 'file_id' not in row:
                    row['file_id'] = row['uuid']
                    
            nmap_pt = self.hashmap.restitch(nmap)
            nmap_iv, nmap_ciphertext = local_aesgcm.encrypt_cipherstream(nmap_pt)
            nmap_P = self.vaultio.get_eof()
            nmap_L =  len(nmap_iv) + len(nmap_ciphertext)
            self._last_map_len = nmap_L
            identifier_pt = struct.pack('>QQ', nmap_P, nmap_L)
            iv_identifier, identifier_ct = local_aesgcm.encrypt_cipherstream(identifier_pt)
            map_pointer_iv, map_pointer_cipher = self.vaultio.read_pointer()
            map_pointer_pt = local_aesgcm.decrypt_cipherstream(map_pointer_iv, map_pointer_cipher)
            map_P, map_L = struct.unpack('>QQ', map_pointer_pt)
            self.vaultio.atomic_map_swap(iv_identifier, identifier_ct, nmap_P, nmap_iv,
                                         nmap_ciphertext + self.version_note(local_aesgcm))

    @contextmanager
    def _commit(self):
        """One change to the vault: everything done inside is saved together, the
        map and the ledger, or nothing is. The caller holds io_lock.

        If anything fails, the ledger rows go back to what they were and the
        maps are read again from the last one on disk. So the ledger never says
        that a change was made (or synced) which is not in the vault.
        """
        self.ledger.begin_batch()
        try:
            yield
            self.sync_map_to_disc()
            self.ledger.commit_batch()
        except Exception:
            self.ledger.rollback_batch()
            self._load_state_from_disc()
            raise

    @staticmethod
    def _next_v_ts(current_v_ts: int) -> int:
        """The timestamp for a new version made on this device: now, or one
        second after the version it replaces if that is not older than now.

        Timestamps are whole seconds. Two changes to a file within one second
        would otherwise share one, the ledger would look unchanged, and peers
        would never fetch the second change.
        """
        return max(int(time.time()), current_v_ts + 1)

    def ingest_file(self, os_filepath, virtual_filepath = None, existing_uuid: bytes = None, existing_v_ts: int = None, override_v_ts : int = None):
        if not os.path.exists(os_filepath):
            raise FileNotFoundError(f"Cannot ingest missing file: {os_filepath}")
        if virtual_filepath:
            VaultDatabase.check_path_length(virtual_filepath)
        filesize = os.path.getsize(os_filepath)
        new_v_ts = override_v_ts if override_v_ts else self._next_v_ts(existing_v_ts or 0)
        chunk_metadata = []
        
        
            
        
        chunk_io = 2 * 1024 * 1024
        chunk_generator = self._chunked_coordinates(os_filepath, chunk_io)
        with concurrent.futures.ThreadPoolExecutor() as executor:
            mapper = self._encrypt_window(executor, chunk_generator, chunk_io)
            with self.io_lock:
                ##########################################
                if existing_uuid and existing_v_ts:  
                    uuid = existing_uuid
                    action = self.ledger.ACTION_EDIT
                    
                    old_meta = self.vaultdb.get_meta(uuid, existing_v_ts)
                    if not old_meta:
                        raise FileNotFoundError("Active file metadata not found for edit")
                    original_created_at = old_meta["created_at"]
                    if not virtual_filepath:
                        virtual_filepath = old_meta["virtual_path"]
                else:
                    uuid = IDGenerator.generate_file_id()
                    action = self.ledger.ACTION_INGEST
                    original_created_at = new_v_ts
                ##########################################
                for iv, ciphertext in mapper:
                    start_byte, end_byte = self.vaultio.append_cargo(ciphertext)
                    chunk_metadata.append({
                        "iv" : iv,
                        "start" : start_byte,
                        "end" : end_byte        
                    })
                
                # The whole file is in the vault now. Only here does it replace the
                # old version: a full disk or an unreadable source fails above, and
                # the vault still has what it had.
                with self._commit():
                    if action == self.ledger.ACTION_EDIT and old_meta["is_active"]:
                        self.vaultdb.delete_file(uuid, existing_v_ts, new_v_ts)
                    self.hashmap.add_file(uuid, new_v_ts, chunk_metadata)
                    
                    meta_dict = {
                        "size_bytes" : filesize,
                        "created_at" : original_created_at, 
                        "is_active" : True
                    }
                    self.vaultdb.inmo_file(uuid, new_v_ts, virtual_filepath, meta_dict)
                    self.ledger.append_event(uuid, new_v_ts, action, flush=False)
                return uuid, new_v_ts

    # ----- Batch folder ingestion ---------------------------------------

    def _index_active_paths(self) -> dict:
        """{ virtual_path : (uuid, v_ts) } for every live file in the vault."""
        index = {}
        for uuid, v_ts in self.vaultdb.get_active_files():
            meta = self.vaultdb.get_meta(uuid, v_ts)
            if meta:
                index[meta["virtual_path"]] = (uuid, v_ts)
        return index

    @staticmethod
    def _virtual_join(vault_prefix: str, relative_path: str) -> str:
        rel = relative_path.replace("\\", "/").lstrip("/")
        prefix = (vault_prefix or "").replace("\\", "/").strip("/")
        return "/" + (f"{prefix}/{rel}" if prefix else rel)

    def _reserve_path(self, virtual_path: str, reserved: set) -> str:
        """assign_name() that also respects paths claimed earlier in this batch.

        vaultdb.assign_name() only consults committed rows, so two new files
        landing on the same virtual path inside one uncommitted batch would
        both be told the name is free.
        """
        base_dir = os.path.dirname(virtual_path)
        name, ext = os.path.splitext(os.path.basename(virtual_path))

        candidate = self.vaultdb.assign_name(virtual_path)
        counter = 1
        while candidate in reserved:
            probe = f"{name} ({counter}){ext}"
            candidate = self.vaultdb.assign_name(f"{base_dir}/{probe}" if base_dir else probe)
            counter += 1

        reserved.add(candidate)
        return candidate

    def _stage_folder(self, folder_path: str, vault_prefix: str, overwrite_existing: bool, batch_ts: int):
        """Walks the folder and resolves every file to an INGEST or EDIT spec.

        Every fallible lookup happens here, so the later commit pass is pure
        in-memory writes and cannot fail half way through.
        """
        active_index = self._index_active_paths()
        reserved = set()
        staged, skipped = [], []

        for root, _dirs, filenames in os.walk(folder_path):
            for filename in sorted(filenames):
                os_path = os.path.join(root, filename)
                try:
                    filesize = os.path.getsize(os_path)
                except OSError as exc:
                    skipped.append((os_path, f"unreadable: {exc}"))
                    continue

                relative = os.path.relpath(os_path, folder_path)
                virtual_path = self._virtual_join(vault_prefix, relative)
                try:
                    VaultDatabase.check_path_length(virtual_path + " (999)")
                except ValueError:
                    skipped.append((os_path, f"vault path longer than {VaultDatabase.MAX_PATH_BYTES} bytes"))
                    continue
                existing = active_index.get(virtual_path)

                if existing and overwrite_existing:
                    uuid, existing_v_ts = existing
                    old_meta = self.vaultdb.get_meta(uuid, existing_v_ts)
                    if not old_meta:
                        skipped.append((os_path, "active metadata missing"))
                        continue

                    # Keep v_ts monotonic even if the stored version carries a
                    # timestamp at or ahead of now (clock skew, override_v_ts),
                    # which would otherwise archive the old row backwards.
                    #
                    # NOTE: this does not preserve version history, and neither
                    # does ingest_file(). vaultdb.delete_file() moves the old
                    # row onto v_ts = new_v_ts, so inmo_file()'s INSERT OR
                    # REPLACE on (uuid, v_ts) always overwrites the archive it
                    # just created. batch_ingest() reproduces that behaviour
                    # deliberately rather than change it inside a performance
                    # change -- see the edit-archive issue tracked separately.
                    staged.append({
                        "os_path": os_path,
                        "size": filesize,
                        "uuid": uuid,
                        "v_ts": max(batch_ts, existing_v_ts + 1),
                        "existing_v_ts": existing_v_ts,
                        "virtual_path": old_meta["virtual_path"],
                        "created_at": old_meta["created_at"],
                        "action": self.ledger.ACTION_EDIT,
                        "chunks": [],
                    })
                else:
                    staged.append({
                        "os_path": os_path,
                        "size": filesize,
                        "uuid": IDGenerator.generate_file_id(),
                        "v_ts": batch_ts,
                        "existing_v_ts": None,
                        "virtual_path": self._reserve_path(virtual_path, reserved),
                        "created_at": batch_ts,
                        "action": self.ledger.ACTION_INGEST,
                        "chunks": [],
                    })

        return staged, skipped

    def _encrypt_and_append(self, spec: dict, executor, chunk_io: int, show_progress: bool):
        """Encrypts one staged file straight to .scaf EOF with fsync deferred."""
        local_aesgcm = AesGcm(self.dek)

        if spec["size"] <= chunk_io:
            # Single-chunk file: dispatching to a worker thread costs more
            # than the encryption itself.
            with open(spec["os_path"], 'rb') as f:
                plaintext = f.read()
            pairs = [local_aesgcm.encrypt_cipherstream(plaintext)]
        else:
            pairs = self._encrypt_window(executor, self._chunked_coordinates(spec["os_path"], chunk_io), chunk_io)

        for iv, ciphertext in pairs:
            with self.io_lock:
                start_byte, end_byte = self.vaultio.append_cargo(ciphertext, fsync=False)
            spec["chunks"].append({"iv": iv, "start": start_byte, "end": end_byte})
            if show_progress and self.progress.active:
                self.progress.add_bytes(len(ciphertext))

    def batch_ingest(self, folder_path: str, vault_prefix: str = "", overwrite_existing: bool = True,
                     chunk_io: int = 2 * 1024 * 1024, show_progress: bool = True) -> dict:
        """Ingests a whole local folder as one committed batch.

        One ThreadPoolExecutor is reused across the entire walk, chunks are
        appended with fsync deferred, and the hashmap, vaultdb and ledger are
        updated in a single locked pass that ends in one fsync_vault(), one
        sync_map_to_disc() and one ledger flush -- instead of the per-file
        fsync storm and the per-file full-map rewrite that ingest_file() does.

        On failure the ledger is rolled back and the Zone 2 pointer is left
        untouched, so the vault still describes its pre-batch state. The cargo
        already appended becomes orphaned bytes for VACUUM to reclaim; the
        .scaf is deliberately never truncated, because a concurrent local
        commit may have written into the same tail region.
        """
        if not os.path.isdir(folder_path):
            raise NotADirectoryError(f"Cannot batch ingest, not a folder: {folder_path}")

        batch_ts = int(time.time())
        staged, skipped = self._stage_folder(folder_path, vault_prefix, overwrite_existing, batch_ts)

        summary = {
            "ingested": 0,
            "edited": 0,
            "bytes": 0,
            "files": len(staged),
            "skipped": skipped,
            "reconciled": 0,
        }
        if not staged:
            return summary

        total_bytes = sum(spec["size"] for spec in staged)
        if show_progress:
            self.progress.start_transfer(os.path.basename(folder_path.rstrip("/\\")) or folder_path,
                                         total_bytes, "Encrypting")

        try:
            with concurrent.futures.ThreadPoolExecutor() as executor:
                for spec in staged:
                    self._encrypt_and_append(spec, executor, chunk_io, show_progress)
        finally:
            if show_progress:
                self.progress.end_transfer()

        # ----- Single locked commit pass -----
        with self.io_lock:
            # _stage_folder() ran before the encryption pass, which for a large
            # folder is minutes of wall clock. Its INGEST/EDIT decision is a hint,
            # not a fact: another commit on the skewer could have edited, deleted
            # or created any of these paths meanwhile, and acting on the stale
            # answer hits vaultdb.delete_file()'s silent "if not current_meta:
            # return", leaving two active rows for one uuid or one virtual path.
            #
            # Only the metadata decision is time sensitive. The cargo is already
            # appended to Zone 3 (append only, so nothing can invalidate it) and a
            # minted uuid is random, so re-asking the question costs one dict
            # lookup per file and never re-encrypts anything.
            live_paths = self._index_active_paths()
            live_uuids = dict(self.vaultdb.get_active_files())
            claimed = {spec["virtual_path"] for spec in staged}

            self.ledger.begin_batch()
            try:
                for spec in staged:
                    uuid, new_v_ts = spec["uuid"], spec["v_ts"]

                    if spec["existing_v_ts"] is not None:
                        live_v_ts = live_uuids.get(uuid)

                        if live_v_ts is None:
                            # Deleted during the encryption window: there is no
                            # active row left to archive. Archiving the staged
                            # v_ts would no-op silently and then insert a second
                            # active row for this uuid.
                            summary["reconciled"] += 1
                            summary["ingested"] += 1
                        else:
                            if live_v_ts != spec["existing_v_ts"]:
                                # Edited during the window: archive the version
                                # that is actually live, not the one staging saw.
                                summary["reconciled"] += 1
                            new_v_ts = max(new_v_ts, live_v_ts + 1)
                            self.vaultdb.delete_file(uuid, live_v_ts, new_v_ts)
                            summary["edited"] += 1
                    else:
                        if spec["virtual_path"] in live_paths:
                            # The path was claimed during the window, so
                            # assign_name()'s answer from staging has expired.
                            # claimed still holds the paths the remaining specs
                            # intend to use, so the replacement cannot collide
                            # with one of them either.
                            claimed.discard(spec["virtual_path"])
                            spec["virtual_path"] = self._reserve_path(spec["virtual_path"], claimed)
                            summary["reconciled"] += 1
                        summary["ingested"] += 1

                    spec["v_ts"] = new_v_ts
                    self.hashmap.add_file(uuid, new_v_ts, spec["chunks"])
                    self.vaultdb.inmo_file(uuid, new_v_ts, spec["virtual_path"], {
                        "size_bytes": spec["size"],
                        "created_at": spec["created_at"],
                        "is_active": True,
                    })
                    self.ledger.append_event(uuid, new_v_ts, spec["action"], flush=False)
                    summary["bytes"] += spec["size"]

                self.vaultio.fsync_vault()
                self.sync_map_to_disc()
                self.ledger.commit_batch()
            except Exception:
                # The on-disk pointer was never swapped, so the vault itself is
                # still consistent -- but hashmap/vaultdb are now dirty, and the
                # next sync_map_to_disc() from any other operation would persist
                # this half-finished batch. Discard the in-memory state and
                # reload the last committed map instead.
                self.ledger.rollback_batch()
                self._load_state_from_disc()
                raise

        return summary

    def delete_file(self, uuid: bytes, v_ts: int):
        with self.io_lock, self._commit():
            self._mark_deleted(uuid, v_ts, self._next_v_ts(v_ts))

    def _mark_deleted(self, uuid: bytes, v_ts: int, delete_ts: int):
        """Moves one version to the Recycle Bin, dated delete_ts; the caller commits."""
        self.hashmap.add_file(uuid, delete_ts, self.hashmap.get_meta(uuid, v_ts))
        self.vaultdb.delete_file(uuid, v_ts, delete_ts)
        self.ledger.append_event(uuid, delete_ts, self.ledger.ACTION_DELETE, flush=False)

    def rename_file(self, uuid: bytes, v_ts: int, new_virtual_path: str, override_v_ts: int = None):
        with self.io_lock, self._commit():
            new_v_ts = override_v_ts if override_v_ts else self._next_v_ts(v_ts)

            # A local rename can change only the name, never the extension
            # (VaultDatabase.rename_file refuses it before writing anything).
            # A peer's rename (override_v_ts) is applied as sent, so that both
            # devices keep the same path.
            final_path = self.vaultdb.rename_file(uuid, v_ts, new_v_ts, new_virtual_path,
                                                  keep_extension=not override_v_ts)
            
            chunks = self.hashmap.get_meta(uuid, v_ts)
            self.hashmap.add_file(uuid, new_v_ts, chunks)
            
            self.ledger.append_event(uuid, new_v_ts, self.ledger.ACTION_RENAME, flush=False)
            return final_path                        # with a ' (1)' suffix if the name was taken

    # ----- A peer's rename or delete -------------------------------------
    # The auditor compared the ledgers when the session began. Until its answer
    # is carried out here, this device may have changed the file again: saved
    # it, renamed it, deleted it. Then the newer of the two changes stands, as
    # if the auditor had seen both.

    def _stands_against(self, uuid: bytes, live_v_ts, seen_v_ts: int, remote_v_ts: int) -> bool:
        """True if a peer's change, dated remote_v_ts, must not be applied: the file
        was deleted, made local only or changed later than that on this device
        since the auditor saw it at seen_v_ts. Its ledger row stays as it is, so
        the next session settles it."""
        if live_v_ts is None or self.is_local_only(uuid):
            return True
        return live_v_ts != seen_v_ts and self.ledger.ledger[uuid][1] > remote_v_ts

    def apply_peer_rename(self, uuid: bytes, seen_v_ts: int, remote_v_ts: int, new_virtual_path: str) -> bool:
        """NET_META. False if this device's own change stands instead (_stands_against)."""
        with self.io_lock:
            live_v_ts = self.vaultdb.live_v_ts(uuid)
            if self._stands_against(uuid, live_v_ts, seen_v_ts, remote_v_ts):
                return False
            self.rename_file(uuid, live_v_ts, new_virtual_path, override_v_ts=remote_v_ts)
            return True

    def apply_peer_delete(self, uuid: bytes, seen_v_ts: int, remote_v_ts: int, data_ts: int, keep_copy: bool) -> bool:
        """NET_DEL. False if this device's own change stands instead (_stands_against).

        keep_copy: the auditor found contents here that the peer never had, so
        they stay as "name (Conflicted Copy)", in the same commit.
        """
        with self.io_lock:
            live_v_ts = self.vaultdb.live_v_ts(uuid)
            if self._stands_against(uuid, live_v_ts, seen_v_ts, remote_v_ts):
                return False
            edited_since = live_v_ts != seen_v_ts and self.ledger.ledger[uuid][0] > seen_v_ts
            with self._commit():
                if keep_copy or edited_since:
                    self._keep_conflicted_copy(uuid, live_v_ts)
                self._mark_deleted(uuid, live_v_ts, remote_v_ts)
                self.ledger.mark_synced(uuid, data_ts, remote_v_ts, is_del=True, flush=False)
            return True

    def ingest_network_payload(self, tmp_filepath: str, virtual_filepath: str, uuid: bytes, remote_v_ts: int, local_v_ts: int, incoming_hashmap: list, created_at: int = None):
        try:
            with self.io_lock:
                filesize = os.path.getsize(tmp_filepath)
                chunk_metadata = []
                
                # 1. Read already-encrypted chunks via VaultIO and append to vault cargo
                for chunk in incoming_hashmap:
                    ciphertext = self.vaultio.read_external_chunk(tmp_filepath, chunk["start"], chunk["end"])
                    
                    start_byte = self.vaultio.get_eof()
                    end_byte = start_byte + len(ciphertext)
                    self.vaultio.append_cargo(ciphertext)
                    
                    chunk_metadata.append({
                        "iv": chunk["iv"],
                        "start": start_byte,
                        "end": end_byte
                    })
                
                # 2. Update DB & Hashmap
                if local_v_ts > 0:
                    action = self.ledger.ACTION_EDIT
                    old_meta = self.vaultdb.get_meta(uuid, local_v_ts)
                    original_created_at = old_meta["created_at"] if old_meta else (created_at or remote_v_ts)
                    self.vaultdb.delete_file(uuid, local_v_ts, remote_v_ts)
                    safe_path = virtual_filepath if (old_meta and old_meta["virtual_path"] == virtual_filepath) else self.vaultdb.assign_name(virtual_filepath)
                else:
                    action = self.ledger.ACTION_INGEST
                    original_created_at = created_at or remote_v_ts
                    safe_path = self.vaultdb.assign_name(virtual_filepath)

                self.hashmap.add_file(uuid, remote_v_ts, chunk_metadata)
                
                meta_dict = {
                    "size_bytes": filesize,
                    "created_at": original_created_at,
                    "is_active": True
                }
                
                self.vaultdb.inmo_file(uuid, remote_v_ts, safe_path, meta_dict)
                self.ledger.append_event(uuid, remote_v_ts, action)               
                self.sync_map_to_disc()

        finally:
            if os.path.exists(tmp_filepath):
                try:
                    os.remove(tmp_filepath)
                except OSError:
                    pass
    
    # ----- Batched network ingestion -----------------------------------

    def network_checkpoint_budget(self, floor: int = 64 * 1024 * 1024, ratio: int = 20) -> int:
        """Bytes to receive before committing a network checkpoint.

        Every checkpoint ends in sync_map_to_disc(), which writes a full copy of
        the metadata map. Scaling the checkpoint with the map keeps that copy at
        or below 1/ratio of the bytes transferred, however large the vault grows.
        """
        return max(floor, ratio * self._last_map_len)

    # ----- Sync policy -------------------------------------------------

    def get_sync_states(self) -> dict:
        """{uuid: sync_state} for every file that is not fully synced.

        A peer's new file that keeps failing to arrive has no row here, so its
        retries are counted in memory only and restart with the process.
        """
        states = dict(self._absent_sync_state)
        states.update(self.vaultdb.get_sync_overrides())
        return states

    def local_only_uuids(self) -> set:
        return {u for u, s in self.vaultdb.get_sync_overrides().items()
                if s == VaultDatabase.SYNC_LOCAL}

    def is_local_only(self, uuid: bytes) -> bool:
        return self.vaultdb.get_sync_state(uuid) == VaultDatabase.SYNC_LOCAL

    def set_sync_policy(self, uuid: bytes, local_only: bool) -> bytes:
        """Marks a file local only (-1), or puts it back into sync (3).

        Reached through the skewer as LOCAL_SYNC_POLICY. Returns the file's
        uuid afterwards, which is a NEW uuid when a local-only file rejoins
        sync (see _rejoin_sync). Re-enabling an auto-disabled file (0, 1, 2)
        only resets it to 3: it never left the ledger payload, so peers have
        followed every version of it and there is nothing to fork.
        """
        with self.io_lock:
            current = self.vaultdb.get_sync_state(uuid)
            if current is None:
                raise FileNotFoundError(f"No file {uuid.hex()} in this vault")
            if not local_only and current == VaultDatabase.SYNC_LOCAL:
                return self._rejoin_sync(uuid)
            state = VaultDatabase.SYNC_LOCAL if local_only else VaultDatabase.SYNC_FULL
            self.vaultdb.set_sync_state(uuid, state)
            self._absent_sync_state.pop(uuid, None)
            self.sync_map_to_disc()
            return uuid

    def _rejoin_sync(self, uuid: bytes) -> bytes:
        """Brings a local-only file back into sync as a conflicted copy under a new uuid.

        While the file was local only, peers kept the old uuid and may have
        edited it, and this device may have edited it too -- with neither
        side seeing the other. Handing the same uuid back to the auditor
        could pick a winner silently: once later sessions (for other files)
        move last_seen past both edits, the fork check no longer fires and
        the newer timestamp overwrites the other copy.

        A new uuid makes the two histories two different files:
          * every version row and hashmap entry moves to the new uuid (keys
            only, no ciphertext is copied), with sync_state 3;
          * the active version is renamed "<name> (Conflicted Copy)<ext>"
            and announced as an INGEST, so peers pull it as a new file;
          * the old uuid is forgotten by the ledger (no tombstone), so a
            peer that still holds it sends it back as a new file at the
            original name.

        One locked pass, one map write, one ledger flush. On any error the
        ledger batch is rolled back and the maps are reloaded from disk.
        """
        new_uuid = IDGenerator.generate_file_id()
        live_v_ts = dict(self.vaultdb.get_active_files()).get(uuid)

        self.ledger.begin_batch()
        try:
            self.vaultdb.rekey_file(uuid, new_uuid, VaultDatabase.SYNC_FULL)
            self.hashmap.rekey_file(uuid, new_uuid)
            if live_v_ts is not None:
                meta = self.vaultdb.get_meta(new_uuid, live_v_ts)
                stem, ext = os.path.splitext(meta["virtual_path"])
                conflict_path = self.vaultdb.assign_name(f"{stem} (Conflicted Copy){ext}")
                self.vaultdb.relocate(new_uuid, live_v_ts, conflict_path)
                self.ledger.append_event(new_uuid, live_v_ts, self.ledger.ACTION_INGEST, flush=False)
            self.ledger.forget(uuid, flush=False)
            self._absent_sync_state.pop(uuid, None)
            self.sync_map_to_disc()
            self.ledger.commit_batch()
        except Exception:
            self.ledger.rollback_batch()
            self._load_state_from_disc()
            raise
        return new_uuid

    def _apply_sync_failure(self, uuid: bytes, remote_meta_ts: int, last_seen: float) -> bool:
        """Records one failed attempt to pull the peer's version of a file.

        If the peer's version is newer than the last completed session, this
        is its first failure (so a peer edit starts a fresh countdown): 3 -> 2.
        Otherwise the same version already failed in an earlier session:
        2 -> 1 -> 0, and at 0 the auditor stops asking for it.

        Returns True if a vault row changed and so needs a map write.
        """
        current = self.vaultdb.get_sync_state(uuid)
        absent = current is None
        if absent:
            current = self._absent_sync_state.get(uuid, VaultDatabase.SYNC_FULL)
        if current == VaultDatabase.SYNC_LOCAL:
            return False
        if remote_meta_ts > last_seen:
            new_state = VaultDatabase.SYNC_FULL - 1
        else:
            new_state = max(VaultDatabase.SYNC_OFF, current - 1)
        if absent:
            self._absent_sync_state[uuid] = new_state
            return False
        self.vaultdb.set_sync_state(uuid, new_state)
        return True

    def ingest_network_batch(self, temp_path: str, specs: list, length: int,
                             failures: list = (), last_seen: float = 0.0) -> dict:
        """Commits one network checkpoint: many files received into ONE temp file.

        The network thread wrote every chunk of the checkpoint back to back into
        temp_path and recorded each chunk's (iv, start, end) inside that file.
        Here the first `length` bytes are copied onto the vault in one
        sequential pass and every offset is shifted by where the copy landed.
        Then one locked commit pass, one fsync, one map write and one ledger
        flush cover the whole checkpoint.

        Each spec:
            {
              "uuid":         bytes,
              "remote_v_ts":  int,          # version row to create
              "l_live_v_ts":  int or None,  # active local version the auditor saw
              "virtual_path": str,
              "created_at":   int or None,
              "chunks":       [{iv, start, end}, ...],   # offsets inside temp_path
              "synced":       (data_ts, meta_ts, is_del),
              "keep_copy":    bool,         # contents here the peer never had: keep them as a conflicted copy
            }

        failures is [(uuid, remote_meta_ts), ...] for pulls that failed during
        this checkpoint. They are recorded in the same commit, so the countdown
        costs no extra map write.

        If a file's local state changed between the audit and this commit, it
        is deferred rather than applied: its bytes are orphaned for VACUUM, its
        ledger row stays unsynced, and the next session's auditor -- the one
        place that resolves conflicts -- decides again from the real state.
        The exception is a file whose contents changed on both devices, see
        _settle_conflict().
        """
        summary = {"files": 0, "ingested": 0, "edited": 0, "bytes": 0,
                   "deferred": 0, "refused": 0, "failed": len(failures)}
        try:
            with self.io_lock:
                base = self.vaultio.append_external(temp_path, length) if (specs and length) else 0
                live_uuids = dict(self.vaultdb.get_active_files())
                claimed = set()

                self.ledger.begin_batch()
                try:
                    for spec in specs:
                        live_v_ts = live_uuids.get(spec["uuid"])

                        if self.is_local_only(spec["uuid"]):
                            summary["refused"] += 1
                            continue
                        if live_v_ts != spec.get("l_live_v_ts"):
                            spec = self._settle_conflict(spec, live_v_ts)
                            if spec is None:
                                summary["deferred"] += 1
                                continue
                            live_v_ts = live_uuids.get(spec["uuid"])
                        uuid, remote_v_ts = spec["uuid"], spec["remote_v_ts"]
                        try:
                            VaultDatabase.check_path_length(spec["virtual_path"] + " (999)")
                        except ValueError:
                            summary["refused"] += 1
                            continue

                        chunks = [{"iv": c["iv"], "start": base + c["start"], "end": base + c["end"]}
                                  for c in spec["chunks"]]
                        size_bytes = sum(c["end"] - c["start"] for c in spec["chunks"])

                        if live_v_ts is not None:
                            if spec.get("keep_copy"):
                                self._keep_conflicted_copy(uuid, live_v_ts)
                            old_meta = self.vaultdb.get_meta(uuid, live_v_ts)
                            created_at = ((old_meta or {}).get("created_at")
                                          or spec.get("created_at") or remote_v_ts)
                            self.vaultdb.delete_file(uuid, live_v_ts, remote_v_ts)
                            if old_meta and old_meta["virtual_path"] == spec["virtual_path"]:
                                target_path = spec["virtual_path"]
                            else:
                                target_path = self._reserve_path(spec["virtual_path"], claimed)
                            action = self.ledger.ACTION_EDIT
                            summary["edited"] += 1
                        else:
                            created_at = spec.get("created_at") or remote_v_ts
                            target_path = self._reserve_path(spec["virtual_path"], claimed)
                            action = self.ledger.ACTION_INGEST
                            summary["ingested"] += 1

                        self.hashmap.add_file(uuid, remote_v_ts, chunks)
                        self.vaultdb.inmo_file(uuid, remote_v_ts, target_path, {
                            "size_bytes": size_bytes,
                            "created_at": created_at,
                            "is_active": True,
                        })
                        self.ledger.append_event(uuid, remote_v_ts, action, flush=False)
                        data_ts, meta_ts, is_del = spec["synced"]
                        self.ledger.mark_synced(uuid, data_ts, meta_ts, is_del=is_del, flush=False)
                        self._absent_sync_state.pop(uuid, None)

                        summary["files"] += 1
                        summary["bytes"] += size_bytes

                    rows_changed = False
                    for uuid, remote_meta_ts in failures:
                        rows_changed |= self._apply_sync_failure(uuid, remote_meta_ts, last_seen)

                    if summary["files"] or rows_changed:
                        self.vaultio.fsync_vault()
                        self.sync_map_to_disc()
                    self.ledger.commit_batch()
                except Exception:
                    self.ledger.rollback_batch()
                    self._load_state_from_disc()
                    raise
        finally:
            if temp_path and os.path.exists(temp_path):
                try:
                    os.remove(temp_path)
                except OSError:
                    pass
        return summary

    def _settle_conflict(self, spec: dict, live_v_ts):
        """A file of a checkpoint that changed on this device after the audit.
        Returns the spec to commit in its place, or None to defer it.

        Deferring is right as long as only one device changed the contents. If
        both did, it would lose one of the two: the session ends by moving
        last_seen past both changes, so the next auditor would take the older
        one for synced and overwrite it. It is settled here as the auditor
        settles it: the newer contents keep the file, the older ones become a
        new file, "name (Conflicted Copy)".
        """
        data_ts, meta_ts, _is_del = spec["synced"]
        row = self.ledger.ledger.get(spec["uuid"])
        if row is None or row[0] == data_ts:                    # forgotten, or here already through another peer
            return None
        if live_v_ts is not None:
            if row[0] <= (spec.get("l_live_v_ts") or 0):        # only renamed here
                return None
            if data_ts >= row[0]:                               # the peer's are newer
                return {**spec, "keep_copy": True}
        elif meta_ts > row[1]:                                  # deleted here, but before the peer's change
            return None
        stem, ext = os.path.splitext(spec["virtual_path"])
        now = int(time.time())
        return {**spec, "uuid": IDGenerator.generate_file_id(), "remote_v_ts": now, "synced": (now, now, False),
                "virtual_path": f"{stem} (Conflicted Copy){ext}"}

    # Category 3 : Extraction (Decrypt, Ghost Mode, Restore)

    def decrypt_file(self, uuid: bytes, v_ts: int, write):
        """Decrypts one version of a file, calling write(plaintext) for each
        2 MB chunk in order. Read-only; the only place files are decrypted.

        One chunk is in memory at a time, however large the file is. io_lock is
        held throughout: a defragment in between would move the chunks.
        """
        with self.io_lock:
            chunks = self.hashmap.get_meta(uuid, v_ts)
            if not chunks:
                raise FileNotFoundError("The file's chunks are missing from the vault map.")
            local_aesgcm = AesGcm(self.dek)
            for chunk in chunks:
                ciphertext = self.vaultio.read_cargo(chunk['start'], chunk['end'])
                write(local_aesgcm.decrypt_cipherstream(chunk['iv'], ciphertext))

    @property
    def is_running(self) -> bool:
        """True while a file of this vault is open for editing in another program.

        The skewer then refuses every operation the user can start, except
        saving that file (LOCAL_EDIT). A sync goes on: it works on the vault,
        not on the decrypted copy, and reingest_edit() handles what it changed.
        """
        return bool(self._checkouts)

    def open_files(self) -> list:
        """The vault paths of the files that are open for editing."""
        return [edit["virtual_path"] for edit in list(self._checkouts.values())]

    def checkout_file(self, uuid: bytes, v_ts: int) -> dict:
        """Ghost Mode: decrypts one version into a private temporary file, to be
        opened in another program. The file is open (is_running) from here on.

        Returns the arguments of the LOCAL_EDIT task that takes it back:
        skewer.push(LOCAL_EDIT, **edit) saves the file if it was changed, then
        shreds the copy and closes the file. If that fails, the copy and the
        open file stay, and the same push can be made again. close_checkout(edit)
        drops the copy without saving.
        """
        with self.io_lock:
            meta = self.vaultdb.get_meta(uuid, v_ts)
        if not meta:
            raise FileNotFoundError("File metadata is missing from the vault.")
        if any(edit["uuid"] == uuid for edit in list(self._checkouts.values())):
            raise RuntimeError(f"{os.path.basename(meta['virtual_path'])} is already open.")
        ghost_io = GhostFileIO()
        ghost_path = ghost_io.create_ghost_path(os.path.basename(meta['virtual_path']))
        edit = {
            "uuid": uuid,
            "active_v_ts": v_ts,
            "virtual_path": meta["virtual_path"],
            "ghost_filepath": ghost_path,
            "ghost_io": ghost_io,
        }
        self._checkouts[ghost_path] = edit
        sha = hashlib.sha256()

        def write(plaintext):
            sha.update(plaintext)
            ghost_io.write_decrypted_chunk(ghost_path, plaintext)

        try:
            self.decrypt_file(uuid, v_ts, write)
            edit["original_hash"] = sha.digest()
            edit["original_mtime"] = os.path.getmtime(ghost_path)
            edit["original_size"] = os.path.getsize(ghost_path)
            return edit
        except Exception:
            self._checkouts.pop(ghost_path, None)
            ghost_io.wipe_session()               # no half-decrypted copy stays behind
            raise

    def close_checkout(self, edit: dict):
        """Shreds the decrypted copy, and the file is no longer open. Unsaved edits are dropped.

        Raises CopyInUseError, and changes nothing, while another program has the copy open.
        """
        edit["ghost_io"].wipe_session()
        self._checkouts.pop(edit["ghost_filepath"], None)

    def restore_version(self, uuid: bytes, archived_v_ts: int) -> int:
        """Brings a deleted file back as a new version (LOCAL_RESTORE). Returns its v_ts.

        Only a deleted file can be restored. If the file is in the vault, this
        raises FileExistsError and changes nothing: a sync can bring a file back
        while the list of deleted files is still on the screen, and the old
        contents would then replace the newer ones.
        """
        with self.io_lock:
            live_v_ts = self.vaultdb.live_v_ts(uuid)
            if live_v_ts is not None:
                path = self.vaultdb.get_meta(uuid, live_v_ts)["virtual_path"]
                raise FileExistsError(f"{path} is in the vault. Only a deleted file can be restored")

            archived_meta = self.vaultdb.get_meta(uuid, archived_v_ts)
            archived_chunks = self.hashmap.get_meta(uuid, archived_v_ts)
            if not archived_meta or not archived_chunks:
                raise FileNotFoundError(f"Archived data missing for UUID {uuid.hex()[:8]}")

            new_v_ts = self._next_v_ts(archived_v_ts)
            with self._commit():
                # The encrypted chunks are copied as they are: the key is the same.
                new_chunks = []
                for chunk in archived_chunks:
                    raw_ct = self.vaultio.read_cargo(chunk['start'], chunk['end'])
                    start_byte = self.vaultio.get_eof()
                    self.vaultio.append_cargo(raw_ct)
                    new_chunks.append({
                        "iv": chunk['iv'],
                        "start": start_byte,
                        "end": start_byte + len(raw_ct)
                    })
                self.hashmap.add_file(uuid, new_v_ts, new_chunks)

                # Without the '.del_' ending, and with a free name if another file has it now.
                base_name = archived_meta['virtual_path'].split('.del_')[0]
                self.vaultdb.inmo_file(uuid, new_v_ts, self.vaultdb.assign_name(base_name), {
                    "size_bytes": archived_meta['size_bytes'],
                    "created_at": archived_meta['created_at'],
                    "is_active": True
                })
                self.ledger.append_event(uuid, new_v_ts, self.ledger.ACTION_EDIT, flush=False)
            return new_v_ts

    def reingest_edit(self, ghost_filepath: str, original_hash: bytes, original_mtime: float, original_size: int, uuid: bytes, active_v_ts: int, ghost_io, virtual_path: str = "/edited_file"):
        """Takes a checked-out file back (LOCAL_EDIT). Returns the vault path the
        edits were saved under, or None if there was nothing to save.

        The copy is shredded only once its edits are in the vault. If saving
        fails, the copy stays, the file stays open and the error says why. A
        CopyInUseError means the edits are safe and only the copy is left.
        """
        if not os.path.exists(ghost_filepath):
            raise FileNotFoundError(f"The edited copy is gone, so nothing was saved: {ghost_filepath}")

        current_size = os.path.getsize(ghost_filepath)
        current_mtime = os.path.getmtime(ghost_filepath)
        
        # original_hash is SHA-256 of the file as it was decrypted (checkout_file()).
        sha = hashlib.sha256()
        try:
            with open(ghost_filepath, 'rb') as f:
                for block in iter(lambda: f.read(2 * 1024 * 1024), b""):
                    sha.update(block)
        except PermissionError as exc:
            raise PermissionError("Not saved yet: another program does not let MonoLog read the file. "
                                  "Close it there, then save again.") from exc
        content_changed = not hmac.compare_digest(sha.digest(), original_hash)
        touched = (current_size != original_size) or (current_mtime > original_mtime)

        saved_as = None
        with self.io_lock:
            live_v_ts = self.vaultdb.live_v_ts(uuid)
            if content_changed or (touched and live_v_ts == active_v_ts):
                print("\n[*] Changes detected in Ghost File! Re-ingesting into Vault...")
                new_uuid, new_v_ts, saved_as = self._save_edit(
                    ghost_filepath, original_hash, uuid, active_v_ts, live_v_ts, virtual_path)
                # Another save of the same copy (see CopyInUseError) builds on this one.
                self._checkouts.get(ghost_filepath, {}).update(
                    uuid=new_uuid, active_v_ts=new_v_ts, virtual_path=saved_as, original_hash=sha.digest(),
                    original_mtime=current_mtime, original_size=current_size)
                print(f"[+] Saved as {saved_as}")
            else:
                print("\n[*] No changes detected in Ghost File.")
        try:
            self.close_checkout({"ghost_filepath": ghost_filepath, "ghost_io": ghost_io})
        except CopyInUseError:
            raise CopyInUseError((f"Saved in the vault as {saved_as}. " if saved_as else "Nothing new to save. ")
                                 + "The decrypted copy is still open in another program: close it there, "
                                   "then save again.") from None
        return saved_as

    def _save_edit(self, ghost_filepath: str, original_hash: bytes, uuid: bytes, active_v_ts: int, live_v_ts, opened_path: str) -> tuple:
        """Saves an edited copy; the caller holds io_lock. Returns (uuid, v_ts, path).

        A sync may have changed the file while it was open (live_v_ts is no
        longer active_v_ts). The edits are then kept as the auditor keeps them:

        * renamed on the other device : a new version, under the new name
        * edited on the other device  : a new file, "name (Conflicted Copy)"
        * deleted on the other device : the edit is newer, so the file comes back
        """
        if live_v_ts is None:
            gone_v_ts = self.ledger.ledger[uuid][1]             # when it was deleted
            path = self.vaultdb.assign_name(opened_path)
            return *self.ingest_file(ghost_filepath, path, existing_uuid=uuid, existing_v_ts=gone_v_ts), path

        if live_v_ts != active_v_ts:
            live = hashlib.sha256()
            self.decrypt_file(uuid, live_v_ts, live.update)
            if not hmac.compare_digest(live.digest(), original_hash):
                stem, ext = os.path.splitext(opened_path)
                path = self.vaultdb.assign_name(f"{stem} (Conflicted Copy){ext}")
                return *self.ingest_file(ghost_filepath, path), path

        path = self.vaultdb.get_meta(uuid, live_v_ts)["virtual_path"]
        return *self.ingest_file(ghost_filepath, path, existing_uuid=uuid, existing_v_ts=live_v_ts), path

    def fork_conflicted_copy(self, uuid: bytes, active_v_ts: int):
        with self.io_lock, self._commit():
            self._keep_conflicted_copy(uuid, active_v_ts)

    def _keep_conflicted_copy(self, uuid: bytes, active_v_ts: int):
        """Copies one version to "name (Conflicted Copy)", a new file; the caller commits."""
        old_meta = self.vaultdb.get_meta(uuid, active_v_ts)
        if not old_meta:
            return
        stem, ext = os.path.splitext(old_meta['virtual_path'])
        self._duplicate_file(uuid, active_v_ts, f"{stem} (Conflicted Copy){ext}")

    def copy_file(self, uuid: bytes, active_v_ts: int, new_virtual_path: str):
        """Copy and Paste inside the vault (LOCAL_COPY). The copy is a new file
        with its own UUID; a taken name gets a ' (1)' suffix. Returns the new UUID."""
        with self.io_lock, self._commit():
            new_uuid = self._duplicate_file(uuid, active_v_ts, new_virtual_path)
            if new_uuid is None:
                raise FileNotFoundError("The file to copy is no longer in the vault")
            return new_uuid

    def _duplicate_file(self, uuid: bytes, active_v_ts: int, target_path: str):
        """Shared by _keep_conflicted_copy and copy_file; the caller commits.
        Appends a copy of the file's encrypted chunks under a new UUID."""
        old_meta = self.vaultdb.get_meta(uuid, active_v_ts)
        old_chunks = self.hashmap.get_meta(uuid, active_v_ts)
        if not old_meta or not old_chunks:
            return None

        new_path = self.vaultdb.assign_name(target_path)
        VaultDatabase.check_path_length(new_path)

        new_uuid = IDGenerator.generate_file_id()
        new_ts = int(time.time())
        new_chunks = []

        # Copy raw encrypted chunks to EOF under the new UUID
        for chunk in old_chunks:
            raw_ct = self.vaultio.read_cargo(chunk['start'], chunk['end'])
            start_byte = self.vaultio.get_eof()
            end_byte = start_byte + len(raw_ct)
            self.vaultio.append_cargo(raw_ct)
            new_chunks.append({
                "iv": chunk['iv'],
                "start": start_byte,
                "end": end_byte
            })

        meta_dict = {
            "size_bytes": old_meta['size_bytes'],
            "created_at": old_meta['created_at'],
            "is_active": True
        }
        self.hashmap.add_file(new_uuid, new_ts, new_chunks)
        self.vaultdb.inmo_file(new_uuid, new_ts, new_path, meta_dict)
        self.ledger.append_event(new_uuid, new_ts, self.ledger.ACTION_INGEST, flush=False)
        return new_uuid
