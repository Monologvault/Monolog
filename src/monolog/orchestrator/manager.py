import os
import hashlib
import hmac
import time
import struct
import concurrent.futures
import threading
import portalocker
from collections import deque

from monolog import __version__, vaultformat
from monolog.crypto_core import MfaKdf, AesGcm
from monolog.vaultmap import VaultMap, VaultDatabase
from monolog.system import VaultIO, GhostFileIO, IDGenerator, TransferProgress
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
                    self.vaultdb.delete_file(uuid, existing_v_ts, new_v_ts)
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
                
                self.hashmap.add_file(uuid, new_v_ts, chunk_metadata)
                
                meta_dict = {
                    "size_bytes" : filesize,
                    "created_at" : original_created_at, 
                    "is_active" : True
                }
                self.vaultdb.inmo_file(uuid, new_v_ts, virtual_filepath, meta_dict)
                self.ledger.append_event(uuid, new_v_ts, action)

                self.sync_map_to_disc()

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

    def delete_file(self, uuid: bytes, v_ts: int, override_v_ts: int = None):
        with self.io_lock:
            delete_ts = override_v_ts if override_v_ts else self._next_v_ts(v_ts)

            chunks = self.hashmap.get_meta(uuid, v_ts)
            self.hashmap.add_file(uuid, delete_ts, chunks)
            
            self.vaultdb.delete_file(uuid, v_ts, delete_ts)
            self.ledger.append_event(uuid, delete_ts, self.ledger.ACTION_DELETE,)   
            self.sync_map_to_disc()
            
    def rename_file(self, uuid: bytes, v_ts: int, new_virtual_path: str, override_v_ts: int = None):
        with self.io_lock:
            new_v_ts = override_v_ts if override_v_ts else self._next_v_ts(v_ts)

            # A local rename can change only the name, never the extension
            # (VaultDatabase.rename_file refuses it before writing anything).
            # A peer's rename (override_v_ts) is applied as sent, so that both
            # devices keep the same path.
            final_path = self.vaultdb.rename_file(uuid, v_ts, new_v_ts, new_virtual_path,
                                                  keep_extension=not override_v_ts)
            
            chunks = self.hashmap.get_meta(uuid, v_ts)
            self.hashmap.add_file(uuid, new_v_ts, chunks)
            
            self.ledger.append_event(uuid, new_v_ts, self.ledger.ACTION_RENAME)              
            self.sync_map_to_disc()
            return final_path                        # with a ' (1)' suffix if the name was taken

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
            }

        failures is [(uuid, remote_meta_ts), ...] for pulls that failed during
        this checkpoint. They are recorded in the same commit, so the countdown
        costs no extra map write.

        If a file's local state changed between the audit and this commit, it
        is deferred rather than applied: its bytes are orphaned for VACUUM, its
        ledger row stays unsynced, and the next session's auditor -- the one
        place that resolves conflicts -- decides again from the real state.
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
                        uuid = spec["uuid"]
                        remote_v_ts = spec["remote_v_ts"]
                        live_v_ts = live_uuids.get(uuid)

                        if self.vaultdb.get_sync_state(uuid) == VaultDatabase.SYNC_LOCAL:
                            summary["refused"] += 1
                            continue
                        if live_v_ts != spec.get("l_live_v_ts"):
                            summary["deferred"] += 1
                            continue
                        try:
                            VaultDatabase.check_path_length(spec["virtual_path"] + " (999)")
                        except ValueError:
                            summary["refused"] += 1
                            continue

                        chunks = [{"iv": c["iv"], "start": base + c["start"], "end": base + c["end"]}
                                  for c in spec["chunks"]]
                        size_bytes = sum(c["end"] - c["start"] for c in spec["chunks"])

                        if live_v_ts is not None:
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

    def checkout_file(self, uuid: bytes, v_ts: int) -> dict:
        """Ghost Mode: decrypts one version into a private temporary file, to be
        opened in another program.

        Returns the arguments of the LOCAL_EDIT task that takes it back:
        skewer.push(LOCAL_EDIT, **edit) saves the file if it was changed and
        shreds the copy either way. To drop it instead, shred
        edit["ghost_filepath"] with edit["ghost_io"].
        """
        with self.io_lock:
            meta = self.vaultdb.get_meta(uuid, v_ts)
        if not meta:
            raise FileNotFoundError("File metadata is missing from the vault.")
        ghost_io = GhostFileIO()
        ghost_path = ghost_io.create_ghost_path(os.path.basename(meta['virtual_path']))
        sha = hashlib.sha256()

        def write(plaintext):
            sha.update(plaintext)
            ghost_io.write_decrypted_chunk(ghost_path, plaintext)

        try:
            self.decrypt_file(uuid, v_ts, write)
            return {
                "uuid": uuid,
                "active_v_ts": v_ts,
                "ghost_filepath": ghost_path,
                "ghost_io": ghost_io,
                "original_hash": sha.digest(),
                "original_mtime": os.path.getmtime(ghost_path),
                "original_size": os.path.getsize(ghost_path),
            }
        except Exception:
            ghost_io.wipe_session()               # no half-decrypted copy stays behind
            raise

    def restore_version(self, uuid: bytes, active_v_ts: int, archived_v_ts: int):
        with self.io_lock:
            archived_meta = self.vaultdb.get_meta(uuid, archived_v_ts)
            archived_chunks = self.hashmap.get_meta(uuid, archived_v_ts)
            
            if not archived_meta or not archived_chunks:
                raise FileNotFoundError(f"Archived data missing for UUID {uuid.hex()[:8]}")

            # The restored version must be newer than both the one it replaces
            # and the archived one it is made from.
            delete_ts = self._next_v_ts(max(active_v_ts, archived_v_ts))
            if active_v_ts > 0:
                self.vaultdb.delete_file(uuid, active_v_ts, delete_ts)

            # 2. Duplicate chunks directly (No decryption needed, identical DEK!)
            new_v_ts = delete_ts + 1
            new_chunks = []
            
            for chunk in archived_chunks:
                raw_ct = self.vaultio.read_cargo(chunk['start'], chunk['end'])
                start_byte = self.vaultio.get_eof()
                end_byte = start_byte + len(raw_ct)
                
                self.vaultio.append_cargo(raw_ct)
                new_chunks.append({
                    "iv": chunk['iv'],
                    "start": start_byte,
                    "end": end_byte
                })

            # 3. Save to DB and Hashmap
            self.hashmap.add_file(uuid, new_v_ts, new_chunks)
            
            meta_dict = {
                "size_bytes": archived_meta['size_bytes'],
                "created_at": archived_meta['created_at'],
                "is_active": True
            }
            
            # Strip '.del_' suffix if present, and assign safe name to avoid overwrites
            base_name = archived_meta['virtual_path'].split('.del_')[0]
            safe_path = self.vaultdb.assign_name(base_name)
            
            self.vaultdb.inmo_file(uuid, new_v_ts, safe_path, meta_dict)
            self.ledger.append_event(uuid, new_v_ts, self.ledger.ACTION_EDIT)
            self.sync_map_to_disc()
            return new_v_ts

    def reingest_edit(self, ghost_filepath: str, original_hash: bytes, original_mtime: float, original_size: int, uuid: bytes, active_v_ts: int, ghost_io):
        try:
            if not os.path.exists(ghost_filepath):
                raise FileNotFoundError(f"The edited copy is gone, so nothing was saved: {ghost_filepath}")

            current_size = os.path.getsize(ghost_filepath)
            current_mtime = os.path.getmtime(ghost_filepath)
            
            # original_hash is SHA-256 of the file as it was decrypted (checkout_file()).
            sha = hashlib.sha256()
            with open(ghost_filepath, 'rb') as f:
                for block in iter(lambda: f.read(2 * 1024 * 1024), b""):
                    sha.update(block)
            content_changed = not hmac.compare_digest(sha.digest(), original_hash)

            is_changed = content_changed or (current_size != original_size) or (current_mtime > original_mtime)

            if is_changed:
                old_meta = self.vaultdb.get_meta(uuid, active_v_ts)
                v_path = old_meta["virtual_path"] if old_meta else "/edited_file"
                print(f"\n[*] Changes detected in [{v_path}]! (Hash/Size/Time modified)")
                print("[*] Re-ingesting into Vault...")
                self.ingest_file(
                    os_filepath=ghost_filepath,
                    virtual_filepath=v_path,
                    existing_uuid=uuid,
                    existing_v_ts=active_v_ts
                )
                print("[+] File updated successfully!")
                return True
            else:
                print("\n[*] No changes detected in Ghost File (Hash, Size, and Time are identical).")
                return False
        finally:
            ghost_io.secure_shred(ghost_filepath)

    def fork_conflicted_copy(self, uuid: bytes, active_v_ts: int):
        with self.io_lock:
            old_meta = self.vaultdb.get_meta(uuid, active_v_ts)
            if not old_meta:
                return
            stem, ext = os.path.splitext(old_meta['virtual_path'])
            self._duplicate_file(uuid, active_v_ts, f"{stem} (Conflicted Copy){ext}")

    def copy_file(self, uuid: bytes, active_v_ts: int, new_virtual_path: str):
        """Copy and Paste inside the vault (LOCAL_COPY). The copy is a new file
        with its own UUID; a taken name gets a ' (1)' suffix. Returns the new UUID."""
        with self.io_lock:
            new_uuid = self._duplicate_file(uuid, active_v_ts, new_virtual_path)
            if new_uuid is None:
                raise FileNotFoundError("The file to copy is no longer in the vault")
            return new_uuid

    def _duplicate_file(self, uuid: bytes, active_v_ts: int, target_path: str):
        """Shared by fork_conflicted_copy and copy_file; the caller holds io_lock.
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
        self.ledger.append_event(new_uuid, new_ts, self.ledger.ACTION_INGEST)
        self.sync_map_to_disc()
        return new_uuid
