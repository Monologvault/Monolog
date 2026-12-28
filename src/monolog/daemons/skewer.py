import queue
import threading
import traceback
from concurrent.futures import Future

from monolog.system import LocalOpcodes
from monolog.orchestrator.surgeon import VaultDynamicManager

def errors_of(tasks) -> list:
    """Waits for the given push() results and returns the exceptions of those that failed."""
    return [e for e in [task.exception() for task in tasks] if e is not None]


# Everything the user can start. While a file of the vault is open for editing
# (VaultManager.is_running) these are refused, except LOCAL_EDIT, which saves that
# file. What a sync queues (NET_*) is never refused.
_REFUSED_WHILE_OPEN = frozenset({
    LocalOpcodes.LOCAL_INGEST, LocalOpcodes.LOCAL_BATCH, LocalOpcodes.LOCAL_DELETE,
    LocalOpcodes.LOCAL_RENAME, LocalOpcodes.LOCAL_COPY, LocalOpcodes.LOCAL_RESTORE,
    LocalOpcodes.LOCAL_SYNC_POLICY, LocalOpcodes.VACUUM, LocalOpcodes.CHANGE_PASS,
    LocalOpcodes.ROTATE_DEK,
})


class FileOpenError(RuntimeError):
    """Refused, because a file of the vault is open for editing."""

    def __init__(self, paths):
        names = ", ".join(path.rsplit("/", 1)[-1] for path in paths) or "A file"
        super().__init__(f"{names} {'are' if len(paths) > 1 else 'is'} open for editing. "
                         "Save or close it first.")


class TaSkewer:
    def __init__(self, orchestrator):
        self.orchestrator = orchestrator
        self.task_queue = queue.Queue()
        self.running = True
        # push() and stop() exclude each other, so no task lands behind the pill.
        self._gate = threading.Lock()
        # Called as fn(opcode) after each task, finished or failed. They only
        # get told that a task ran: they must not write to the vault, and
        # must return quickly (the auto-sync daemon just sets a flag).
        self._listeners = []

        # Launch dedicated background worker thread
        self.worker_thread = threading.Thread(target=self._process_queue, name="TaSkewerWorker", daemon=True)
        self.worker_thread.start()

    def push(self, opcode: bytes, **kwargs) -> Future:
        """Queues one task and returns its outcome, as a Future.

        push(...).result() waits for the task, returns what the vault operation
        returned, and raises the error it raised. push(...).exception() waits
        and returns the error, or None. The outcome is optional: a caller may
        ignore it, and errors are printed either way. Never wait for an outcome
        on the skewer's own thread.

        While a file is open for editing, the operations in _REFUSED_WHILE_OPEN
        are not queued: their outcome is a FileOpenError. A task that was
        queued before the file was opened still runs.
        """
        task = Future()
        task.set_running_or_notify_cancel()          # a queued task cannot be cancelled
        with self._gate:
            if not self.running:
                raise RuntimeError("TaSkewer thread has been stopped. Cannot accept new tasks.")
            if opcode in _REFUSED_WHILE_OPEN and self.orchestrator.is_running:
                task.set_exception(FileOpenError(self.orchestrator.open_files()))
                return task
            self.task_queue.put({"opcode": opcode, "kwargs": kwargs, "outcome": task})
        return task

    def add_listener(self, fn):
        if fn not in self._listeners:
            self._listeners.append(fn)

    def remove_listener(self, fn):
        if fn in self._listeners:
            self._listeners.remove(fn)

    def _notify(self, opcode: bytes):
        for fn in list(self._listeners):
            try:
                fn(opcode)
            except Exception:
                traceback.print_exc()

    def stop(self):
        """Shutdown sequence: refuse new tasks, finish every task already
        queued, then end the thread.

        The poison pill goes in behind the queued tasks, and the queue is
        first-in first-out, so the worker reaches it only after the last one
        has run. Nothing queued is dropped, however long it takes (L6).
        """
        with self._gate:
            if not self.running:
                return
            self.running = False                 # push() refuses from here on
            self.task_queue.put(None)
        # A task that locks the vault calls stop() from this very thread; it
        # cannot wait for itself, and the pill ends the loop after it returns.
        if self.worker_thread.is_alive() and threading.current_thread() is not self.worker_thread:
            self.worker_thread.join()

    def _process_queue(self):
        """Main event loop executing tasks sequentially, until the poison pill
        that stop() queues behind the last task."""
        while True:
            task = self.task_queue.get()

            # 2. Handle the Poison Pill (Shutdown)
            if task is None:
                self.task_queue.task_done()
                break
                
            # 3. Execute the Task with a STRICT Finally block
            result = error = None
            try:
                opcode = task.get("opcode")
                args = task.get("kwargs", {})
                
                result = self._dispatch(opcode, args)
                
            except BaseException as e:
                error = e
                print(f"\n[!] Critical error in TaSkewer queue processor: {e}")
                traceback.print_exc()
                
            finally:
                # Listeners run before task_done(), so anyone who sees the
                # queue empty has already been told about its last task.
                self._notify(task.get("opcode"))
                # THE FIX: This executes NO MATTER WHAT, guaranteeing the CLI never freezes.
                self.task_queue.task_done()
                # Last, so a caller that waited for the outcome finds the task finished.
                if error is not None:
                    task["outcome"].set_exception(error)
                else:
                    task["outcome"].set_result(result)
                # The thread now waits in get(): keep no password or error alive meanwhile.
                task = args = result = error = None

    def _dispatch(self, opcode: bytes, args: dict):
        """Routes opcodes strictly to their target methods and returns what they return."""
        
        # =====================================================================
        # CATEGORY Q1: EVERYDAY LOCAL I/O
        # =====================================================================
        if opcode == LocalOpcodes.LOCAL_INGEST:
            return self.orchestrator.ingest_file(
                os_filepath=args["source_path"],
                virtual_filepath=args["virtual_path"],
                existing_uuid=args.get("existing_uuid"),
                existing_v_ts=args.get("existing_v_ts")
            )

        elif opcode == LocalOpcodes.LOCAL_EDIT:
            return self.orchestrator.reingest_edit(
                ghost_filepath=args["ghost_filepath"],
                original_hash=args["original_hash"],
                original_mtime=args.get("original_mtime", 0.0),
                original_size=args.get("original_size", 0),
                uuid=args["uuid"],
                active_v_ts=args["active_v_ts"],
                ghost_io=args["ghost_io"],
                virtual_path=args.get("virtual_path", "/edited_file")
            )

        elif opcode == LocalOpcodes.LOCAL_BATCH:
            return self.orchestrator.batch_ingest(
                folder_path=args["folder_path"],
                vault_prefix=args.get("vault_prefix", ""),
                overwrite_existing=args.get("overwrite_existing", True),
                show_progress=args.get("show_progress", True)
            )

        elif opcode == LocalOpcodes.LOCAL_SYNC_POLICY:
            return self.orchestrator.set_sync_policy(
                uuid=args["uuid"],
                local_only=args["local_only"]
            )

        elif opcode == LocalOpcodes.LOCAL_DELETE:
            return self.orchestrator.delete_file(
                uuid=args["uuid"],
                v_ts=args["v_ts"]
            )

        elif opcode == LocalOpcodes.LOCAL_RENAME:
            return self.orchestrator.rename_file(
                uuid=args["uuid"],
                v_ts=args["v_ts"],
                new_virtual_path=args["new_virtual_path"]
            )

        elif opcode == LocalOpcodes.LOCAL_COPY:
            return self.orchestrator.copy_file(
                uuid=args["uuid"],
                active_v_ts=args["active_v_ts"],
                new_virtual_path=args["new_virtual_path"]
            )

        elif opcode == LocalOpcodes.LOCAL_FORK:
            
            return self.orchestrator.fork_conflicted_copy(
                uuid=args["uuid"],
                active_v_ts=args["active_v_ts"]
            )

        elif opcode == LocalOpcodes.LOCAL_RESTORE:
            return self.orchestrator.restore_version(
                uuid=args["uuid"],
                archived_v_ts=args["archived_v_ts"]
            )

        elif opcode == LocalOpcodes.LOCAL_STAMP:
            return self.orchestrator.stamp_version()

        elif opcode == LocalOpcodes.LOCAL_MARK_SYNC:
            return self.orchestrator.ledger.mark_synced(
                uuid=args["uuid"],
                data_ts=args["data_ts"],
                meta_ts=args["meta_ts"],
                is_del=args.get("is_del", False)
            )

        # =====================================================================
        # CATEGORY Q2: NETWORK INBOUND / OUTBOUND DATA
        # =====================================================================
        elif opcode == LocalOpcodes.NET_DEL:
            return self.orchestrator.apply_peer_delete(
                uuid=args["uuid"],
                seen_v_ts=args["local_v_ts"],
                remote_v_ts=args["remote_v_ts"],
                data_ts=args["data_ts"],
                keep_copy=args["keep_copy"]
            )

        elif opcode == LocalOpcodes.NET_META:
            return self.orchestrator.apply_peer_rename(
                uuid=args["uuid"],
                seen_v_ts=args["local_v_ts"],
                remote_v_ts=args["remote_v_ts"],
                new_virtual_path=args["new_virtual_path"]
            )

        elif opcode == LocalOpcodes.NET_BATCH:
            return self.orchestrator.ingest_network_batch(
                temp_path=args["temp_path"],
                specs=args["specs"],
                length=args["length"],
                failures=args.get("failures", []),
                last_seen=args.get("last_seen", 0.0)
            )

        elif opcode == LocalOpcodes.NET_DATA:
            return self.orchestrator.ingest_network_payload(
                tmp_filepath=args["tmp_filepath"],
                virtual_filepath=args["virtual_path"],
                uuid=args["uuid"],
                remote_v_ts=args["remote_v_ts"],
                local_v_ts=args.get("local_v_ts", 0),
                incoming_hashmap=args["hashmap"],
                created_at=args.get("created_at")
            )
            
        # =====================================================================
        # CATEGORY Q3: SURGICAL / DEK / AUTH OPERATIONS
        # =====================================================================
        elif opcode == LocalOpcodes.VACUUM:
            surgeon = VaultDynamicManager(self.orchestrator)
            surgeon.run_vacuum()

        elif opcode == LocalOpcodes.CHANGE_PASS:
            surgeon = VaultDynamicManager(self.orchestrator)
            surgeon.change_vault_password(
                old_mp=args["old_mp"],
                old_wp=args["old_wp"],
                new_mp=args["new_mp"],
                new_wp=args["new_wp"]
            )

        elif opcode == LocalOpcodes.ROTATE_DEK:
            print("[!] EXECUTING SEVER & ISOLATE PROTOCOL via TaSkewer...")
            surgeon = VaultDynamicManager(self.orchestrator)
            surgeon.rotate_titanium_dek(
                master_password=args["master_pass"],
                weak_password=args["weak_pass"]
            )
            
            # Wipe trust database physically from memory/disk
            if hasattr(self.orchestrator, 'vaultdb') and self.orchestrator.vaultdb:
                self.orchestrator.vaultdb.purge_inactive_files()
            
            print("[*] Titanium DEK rotation completed. Vault isolated.")

        else:
            raise ValueError(f"Unrecognized LocalOpcode received: {opcode}")