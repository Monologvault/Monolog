import os
import sys
import shutil
import hashlib
import msgpack
import threading
import time
from monolog.crypto_core import AesGcm

class WrongFileError(Exception):
    pass


# ----- Where ledgers live ---------------------------------------------------
# A ledger is this device's sync state for one vault, so it belongs to the
# device, not to the vault file: it lives in the per-user application data
# folder, never next to the .scaf. That way a .scaf can be copied to a pen
# drive (or anywhere) on its own, and whichever device opens it rebuilds a
# ledger from the vault's own metadata if it has none (see rebuild()).

def ledger_dir() -> str:
    """%LOCALAPPDATA%\\MonoLog\\Ledgers on Windows, the platform equivalent elsewhere.

    MONOLOG_LEDGER_DIR overrides it (tests, portable setups).
    """
    override = os.environ.get("MONOLOG_LEDGER_DIR")
    if override:
        return override
    if sys.platform == "win32":
        base = os.environ.get("LOCALAPPDATA") or os.path.join(os.path.expanduser("~"), "AppData", "Local")
    elif sys.platform == "darwin":
        base = os.path.join(os.path.expanduser("~"), "Library", "Application Support")
    else:
        base = os.environ.get("XDG_DATA_HOME") or os.path.join(os.path.expanduser("~"), ".local", "share")
    return os.path.join(base, "MonoLog", "Ledgers")


def path_key(vault_path: str) -> str:
    """What this device keys a vault's own data by: a hash of its absolute path."""
    full = os.path.normcase(os.path.abspath(vault_path))
    return hashlib.sha3_256(full.encode("utf-8")).hexdigest()[:24]


def ledger_path_for(vault_path: str) -> str:
    """The ledger file for the vault at vault_path.

    Keyed by the vault's absolute path, so two copies of the same vault on one
    device (or two SV_NODE test nodes) never share a ledger. The vault's name
    is kept in front of the hash only to make the folder readable.
    """
    stem = os.path.splitext(os.path.basename(vault_path))[0]
    return os.path.join(ledger_dir(), f"{stem}-{path_key(vault_path)}.enc")


def legacy_ledger_path(vault_path: str) -> str:
    """Where releases before 0.1.0 kept the ledger: next to the vault."""
    return os.path.splitext(vault_path)[0] + ".enc"


def adopt_legacy_ledger(vault_path: str, ledger_path: str) -> bool:
    """Moves a ledger from next to the vault into the ledger folder, once.

    Only when the ledger folder has none yet: a ledger already there is this
    device's own, newer state. Returns True if a file was moved.
    """
    legacy = legacy_ledger_path(vault_path)
    if os.path.exists(ledger_path) or not os.path.isfile(legacy):
        return False
    os.makedirs(os.path.dirname(ledger_path), exist_ok=True)
    shutil.move(legacy, ledger_path)
    return True

# Sentinel marking "this uuid had no ledger row before the batch touched it".
_ABSENT = object()
    
class SyncLedger:
    ACTION_DELETE = 0
    ACTION_RENAME = 1
    ACTION_EDIT = 2 
    ACTION_INGEST = 3

    def __init__(self, ledger_path: str, dek: bytes):
            self.ledger_path = ledger_path 
            self.dek = bytearray(dek)
            # Schema: { uuid_bytes : [data_v_ts, meta_v_ts, is_deleted] }
            self.ledger = {}
            # Granular batch undo log: { uuid: previous_value_or__ABSENT }.
            # Only the uuids a batch actually touches are recorded, so a
            # rollback cannot discard an unrelated commit made by another
            # thread while the batch was open.
            self._batch_undo = None
            self._batch_owner = None
            self._boot()
    
    @property
    def ledger_path(self):
        return self._filepath
    
    @ledger_path.setter
    def ledger_path(self, path: str):
        base = os.path.basename(path)
        stem, ext = os.path.splitext(base)
        if ext == '.enc' and not stem.endswith('.sync'):
            self._filepath = path
        else:
            raise WrongFileError("Ledger must be a direct .enc file (not .sync.enc)")
        
    def _boot(self):
        # needs_rebuild: there is no usable ledger for this vault on this
        # device -- it was never created here, someone deleted it, or the file
        # at this path cannot be decrypted with this vault's key (it belongs
        # to a vault that used to live at the same path). The owner rebuilds
        # it from the vault's metadata with rebuild().
        self.needs_rebuild = False
        if not os.path.exists(self._filepath):
            self.ledger = {}
            self.needs_rebuild = True
            return

        try:
            local_aesgcm = AesGcm(self.dek)
            with open(self._filepath, 'rb') as f:
                iv = f.read(12)
                ciphertext = f.read()
            file_bytes = local_aesgcm.decrypt_cipherstream(iv, ciphertext)
            ledger = msgpack.unpackb(file_bytes, raw=False, strict_map_key = False)
        except Exception:
            self.ledger = {}
            self.needs_rebuild = True
            return
        #Ensurig dictionary is { uuid: [data_v_ts, meta_v_ts, is_deleted] }
        if isinstance(ledger, dict):
            self.ledger = ledger
        else:
            self.ledger = {}
            self.needs_rebuild = True

    def rebuild(self, rows: dict):
        """Replaces the ledger with rows derived from the vault's metadata.

        rows is { uuid: [data_v_ts, meta_v_ts, is_deleted] }, as
        VaultDatabase.generate_sync_ledger() returns it: every file's data and
        meta timestamps both set to its latest v_ts. That loses only the
        rename-vs-edit distinction a live ledger keeps, which costs at most a
        full re-download of a renamed file on the next sync, never data.
        """
        self.ledger = {uuid: list(state) for uuid, state in rows.items()}
        self.needs_rebuild = False
        self._flush()

    def _flush(self):
            if self.ledger is None:
                return
            pt = msgpack.packb(self.ledger, use_bin_type=True)
            iv, ciphertext = AesGcm(self.dek).encrypt_cipherstream(pt)

            parent = os.path.dirname(self._filepath)
            if parent:
                os.makedirs(parent, exist_ok=True)
            tmp_path = self._filepath + ".tmp"
            with open(tmp_path, 'wb') as f:
                f.write(iv + ciphertext)
            for attempt in range(10):
                try:
                    os.replace(tmp_path, self._filepath)
                    break
                except PermissionError:
                    if attempt == 9:
                        raise
                    time.sleep(0.02 * (attempt + 1))
           
    def append_event(self, uuid: bytes, v_ts: int, action: int, flush: bool = True):
        existing = self.ledger.get(uuid)
        prev_data_ts = existing[0] if existing else v_ts
        self._record_undo(uuid)

        if action in (self.ACTION_INGEST, self.ACTION_EDIT):
            self.ledger[uuid] = [v_ts, v_ts, False]
        elif action == self.ACTION_RENAME:
            self.ledger[uuid] = [prev_data_ts, v_ts, False]
        elif action == self.ACTION_DELETE:
            self.ledger[uuid] = [prev_data_ts, v_ts, True]
        else:
            raise ValueError(f"Unknown SyncLedger action: {action}")
        if flush:
            self._flush()

    def mark_synced(self, uuid: bytes, data_ts: int, meta_ts: int, is_del: bool = False, flush: bool = True):
        self._record_undo(uuid)
        self.ledger[uuid] = [data_ts, meta_ts, is_del]
        if flush:
            self._flush()

    def forget(self, uuid: bytes, flush: bool = True):
        """Drops a uuid from the state vector entirely -- no tombstone.

        A tombstone would tell peers "this file was deleted" and could delete
        their copy. Forgetting says nothing: the next audit sees the uuid as
        one this device has never had, so a peer that still holds it sends it
        here as a new file. Used when a local-only file rejoins sync under a
        new uuid.
        """
        if uuid not in self.ledger:
            return
        self._record_undo(uuid)
        del self.ledger[uuid]
        if flush:
            self._flush()

    # ----- Batch commit -------------------------------------------------
    # A batch lets many append_event()/mark_synced() calls share a single
    # _flush(), instead of re-encrypting and rewriting the whole .enc file
    # once per file ingested.

    def _record_undo(self, uuid: bytes):
        # Only the thread that opened the batch is undone. Any other thread
        # writing while a batch is open (a skewer LOCAL_MARK_SYNC during a
        # network sync, say) is committing on its own account, and a rollback
        # here must not revert its work.
        if self._batch_undo is None or threading.get_ident() != self._batch_owner:
            return
        if uuid in self._batch_undo:
            return
        existing = self.ledger.get(uuid, _ABSENT)
        self._batch_undo[uuid] = list(existing) if existing is not _ABSENT else _ABSENT

    def begin_batch(self):
        if self._batch_undo is not None:
            raise RuntimeError("SyncLedger batch already open")
        self._batch_undo = {}
        self._batch_owner = threading.get_ident()

    def commit_batch(self):
        if self._batch_undo is None:
            raise RuntimeError("No SyncLedger batch is open")
        self._batch_undo = None
        self._batch_owner = None
        self._flush()

    def rollback_batch(self):
        """Reverts only the rows this batch touched, then flushes."""
        if self._batch_undo is None:
            return
        undo, self._batch_undo = self._batch_undo, None
        self._batch_owner = None
        if self.ledger is None:
            return
        for uuid, previous in undo.items():
            if previous is _ABSENT:
                self.ledger.pop(uuid, None)
            else:
                self.ledger[uuid] = previous
        self._flush()

    def mark_all_synced(self, ml_dsa_hash : bytes):
        #legacy function for compatibility
                pass
    
    def get_unsynced_payload(self):
        return dict(self.ledger)

    def get_ledger(self):
        result = []
        if not self.ledger:
            return result

        for uuid, data in self.ledger.items():
            data_ts, meta_ts, is_del = data
            if is_del:
                final_action = self.ACTION_DELETE
            elif data_ts == meta_ts:
                final_action = self.ACTION_EDIT
            else:
                final_action = self.ACTION_RENAME
            result.append((uuid, meta_ts, final_action, data_ts, is_del))
        return result

        
    def close(self):
        self._flush()
        self.ledger.clear()
        self.ledger = None
        
        # Zero-trace wiping of DEK in memory
        if self.dek:
            self.dek[:] = b'\x00' * len(self.dek)