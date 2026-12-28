"""Connects MainWindow signals to the real MonoLog backend.

Rules this file keeps:

* Every vault mutation goes through the TaSkewer queue (`manager.skewer.push`)
  with the same opcodes and keyword arguments monolog/cli.py uses. Nothing here
  writes to the vault directly.
* Every read of vaultdb / hashmap / cargo happens under `manager.io_lock` on a
  pool thread (the in-memory SQLite map shares one cursor).
* Services start and stop through cli.start_vault_services /
  cli.stop_vault_services.

Adapters (the only places the desktop app departs from a straight CLI call):
  boot_services()     installs GuiTransferProgress and the NetworkWorker UI
                      callbacks before cli.start_vault_services() starts the
                      listener, so no tqdm bar and no input() fallback.
  shutdown_vault()    drains the skewer queue before cli.stop_vault_services(),
                      because TaSkewer.stop() exits without draining.
  plan_ingest() / run_ingest()       the CLI's single-file ingest and
                      ingest_folder(), split so the overwrite / keep-both
                      question is a dialog between the halves.
  plan_rename_folder() / run_rename_folder()   cli.rename_folder without input().
  open_ghost() / save_ghost()        cli.open_and_track_ghost_file, split at
                      its "press Enter when you are done" prompt.

Work that belongs to the vault (opening with crash recovery, decrypting,
renaming or deleting a locked vault's files) is in the backend; this file calls it.
"""
import hmac
import json
import math
import os
import sys
import time
import traceback

from PySide6.QtCore import QEvent, QMimeData, QObject, QTimer, QUrl
from PySide6.QtGui import QDesktopServices, QPixmap
from PySide6.QtWidgets import QApplication, QFileDialog

from monolog import VERSION_LABEL, cli, paths
from monolog.crypto_core import MfaKdf, hashing
from monolog.daemons import TaSkewer, errors_of
from monolog.daemons.syncledger import ledger_path_for, path_key as defrag_key
from monolog.network.discovery import older_version, sync_problem
from monolog.network.network_worker import NetworkWorker
from monolog.orchestrator import VaultManager
from monolog.orchestrator.vaultfiles import (delete_vault_files, rename_vault_files, same_path,
                                             valid_vault_name)
from monolog.system import CopyInUseError, LocalOpcodes, openwatch
from monolog.vaultmap import VaultDatabase

from monolog.gui import dialogs, editing, ribbon_layout
from monolog.gui import theme as ui_theme
from monolog.gui import zoom as ui_zoom
from monolog.gui.updating import Updater
from monolog.gui.workers import GuiTransferProgress, TaskRunner, UiCallbackBridge

# ~/MonoLog/Vaults when installed, <repo>/Vaults in a source checkout (see paths.py).
VAULTS_DIR = paths.vaults_dir()
AUTOLOCK_SECONDS = 10 * 60
PAIRING_WINDOW_SECONDS = 10 * 60
IMAGE_PREVIEW_LIMIT = 20 * 1024 * 1024
IMAGE_EXTS = {".png", ".jpg", ".jpeg", ".gif", ".bmp", ".webp", ".svg", ".ico"}
TEXT_EXTS = {".txt", ".md", ".csv", ".log", ".json", ".py", ".ini", ".cfg", ".xml", ".yaml", ".yml"}
# Base listen ports (NetworkWorker adds SV_NODE - 1). 65432 is the CLI's default.
LISTEN_PORTS = (65432, 65442, 65452, 65462)
# How long a finished progress card stays on screen before it goes.
CARD_LINGER = 0.75

# sync_state (see VaultDatabase) -> label and dot asset
SYNC_VIEW = {
    3: ("Synced", "dot_synced.svg"),
    2: ("Retrying", "dot_pending.svg"),
    1: ("Retrying", "dot_pending.svg"),
    0: ("Sync off", "dot_pending.svg"),
    -1: ("Local only", "dot_local.svg"),
}

# Where the technical reason of a failure is written.
DETAILS = (f"Details are in the log file:\n{paths.log_path()}" if paths.FROZEN
           else "Details are in the terminal MonoLog was started from.")
NOT_STARTED = ("{name} did not accept the connection. It may still be busy with the last attempt, have Pairing Mode "
               "turned off, or be out of reach. Wait a minute, then try again.\n\n" + DETAILS)

CONNECT_RESULTS = {
    "SYNC_OK": "Sync finished",
    "PAIRED_OK": "Paired",
    "UNPAIRED_BY_PEER": "The other device has removed this one from its trusted list",
    "PAUSED": "Sync with this device is paused, or it is busy",
    "PAIR_REJECTED": "The other device is not accepting connections right now",
    "BUSY": "Another sync is already running",
    "WIPED_PEER": "That device was marked compromised: its vault was wiped",
    "SELF_WIPED": "This vault was marked compromised by the other device and has been wiped",
    "PAIR_FAILED": "Pairing did not complete. The PIN was wrong or cancelled, the other device stopped answering, "
                   "or it has a different vault open.\n\n" + DETAILS,
    "SYNC_FAILED": "The sync session started but did not finish.\n\n" + DETAILS,
}


# ---------------------------------------------------------------------------
# Formatting helpers
# ---------------------------------------------------------------------------
def human_size(n) -> str:
    n = float(n or 0)
    for unit in ("B", "KB", "MB", "GB", "TB"):
        if abs(n) < 1024 or unit == "TB":
            if unit == "B":
                return f"{int(n)} B"
            return f"{n:.1f} {unit}" if n < 10 else f"{n:.0f} {unit}"
        n /= 1024
    return f"{n:.0f} TB"


def fmt_time(ts) -> str:
    if not ts:
        return ""
    try:
        return time.strftime("%d %b %Y, %H:%M", time.localtime(int(ts)))
    except (OverflowError, OSError, ValueError):
        return ""


def fmt_uuid(uuid: bytes) -> str:
    h = uuid.hex()
    return f"{h[:8]}-{h[8:12]}-{h[12:16]}-{h[16:20]}-{h[20:]}" if len(h) == 32 else h


def fmt_eta(seconds) -> str:
    if seconds is None or seconds < 0 or seconds > 99 * 3600:
        return ""
    seconds = int(seconds)
    if seconds >= 3600:
        return f"ETA {seconds // 3600}:{seconds % 3600 // 60:02d}:{seconds % 60:02d}"
    return f"ETA {seconds // 60:02d}:{seconds % 60:02d}"


def fingerprint(hash_bytes: bytes) -> str:
    h = hash_bytes.hex()[:12].upper()
    return " ".join(h[i:i + 4] for i in range(0, 12, 4))


def friendly_error(message: str) -> str:
    # AES-GCM raises cryptography's InvalidTag (empty message) when the lockbox
    # does not open, i.e. a wrong master or weak password.
    if message.strip() in ("InvalidTag", "invalid tag"):
        return "Wrong master or weak password."
    return message


def error_list(errors, limit: int = 8) -> str:
    """The reasons behind failed vault tasks, for a dialog's details: each reason once."""
    lines = list(dict.fromkeys(str(e) or type(e).__name__ for e in errors))
    return "\n".join(lines[:limit] + ([f"… and {len(lines) - limit} more"] if len(lines) > limit else []))


def log_open_failure(message: str, tb: str):
    """A wrong password is an expected outcome, not a crash: one line, no
    traceback. Anything else while opening a vault keeps its traceback."""
    if friendly_error(message) != message:
        print("[gui] unlock refused: wrong master or weak password", file=sys.stderr)
    else:
        print(tb, file=sys.stderr)


def unique_path(path: str) -> str:
    if not os.path.exists(path):
        return path
    stem, ext = os.path.splitext(path)
    n = 1
    while os.path.exists(f"{stem} ({n}){ext}"):
        n += 1
    return f"{stem} ({n}){ext}"


def vault_file(name: str) -> str:
    return os.path.join(VAULTS_DIR, name if name.endswith(".scaf") else name + ".scaf")


# ---------------------------------------------------------------------------
# The Home page's vault list ("library"). Vaults can live anywhere; the list
# remembers where. Removing one from Home forgets it; the file stays.
# ---------------------------------------------------------------------------
LIBRARY_FILE = ".monolog_home.json"     # inside Vaults/ (git-ignored; ~/MonoLog/Vaults when packaged)


ZOOM_LEVELS = (0.8, 0.9, 1.0, 1.1, 1.25, 1.5, 1.75, 2.0)

SHORTCUTS = (
    ("Ctrl+C / Ctrl+X / Ctrl+V", "Copy, cut and paste files inside the vault"),
    ("Ctrl+V", "Paste files copied in File Explorer: they are ingested"),
    ("Ctrl + / Ctrl - / Ctrl 0", "Zoom in, out, or back to 100% (everywhere in the window)"),
    ("Ctrl + mouse wheel", "Zoom in or out"),
    ("Ctrl+N / Ctrl+O", "Vault list: new vault / open a vault file"),
    ("Ctrl+F", "Search this vault"),
    ("F2", "Rename"),
    ("Delete", "Move to the Recycle Bin"),
    ("Enter", "Open the file or folder"),
    ("Backspace", "Go up one folder"),
    ("F5", "Refresh"),
    ("Alt", "Show key tips; press a letter to use a tab or button, Esc to step back"),
    ("Alt, 1 to 9", "Vault list: open the first nine vaults"),
    ("Esc", "File page: back to the tab you were on"),
    ("F1", "This list"),
)


def copy_name(path: str, taken) -> str:
    """'/a/report.pdf' -> '/a/report - Copy.pdf', then ' - Copy (2)' and so on."""
    if path not in taken:
        return path
    head, _, name = path.rpartition("/")
    stem, dot, ext = name.rpartition(".")
    if not dot or not stem:
        stem, ext = name, ""
    ext = "." + ext if ext else ""
    n = 1
    while True:
        candidate = f"{head}/{stem} - Copy{'' if n == 1 else f' ({n})'}{ext}"
        if candidate not in taken:
            return candidate
        n += 1


def library_path() -> str:
    return os.path.join(VAULTS_DIR, LIBRARY_FILE)


def load_library() -> dict:
    lib = {"known": [], "hidden": [], "view": "grid"}
    try:
        with open(library_path(), encoding="utf-8") as f:
            data = json.load(f)
        lib["known"] = [p for p in data.get("known", []) if isinstance(p, str)]
        lib["hidden"] = [p for p in data.get("hidden", []) if isinstance(p, str)]
        lib["view"] = "list" if data.get("view") == "list" else "grid"
        if data.get("zoom") in ZOOM_LEVELS:
            lib["zoom"] = data["zoom"]          # saved here by 0.1.1; moved to settings.json on start
    except (OSError, ValueError, AttributeError):
        pass
    return lib


def load_settings() -> dict:
    """Per-user app settings, in the app data folder (paths.settings_path()).
    Keys this version does not know are kept, so a newer release's settings
    survive a run of this one."""
    data = {}
    try:
        with open(paths.settings_path(), encoding="utf-8") as f:
            data = json.load(f)
        if not isinstance(data, dict):
            data = {}
    except (OSError, ValueError):
        data = {}
    settings = dict(data)
    settings["zoom"] = data.get("zoom") if data.get("zoom") in ZOOM_LEVELS else None
    settings["theme"] = ui_theme.normalise(data.get("theme"))
    settings["view"] = normalise_view(data.get("view"))
    settings["ribbon"] = ribbon_layout.normalise(data.get("ribbon"))
    if not isinstance(settings.get("defrag"), dict):
        settings["defrag"] = {}
    if not isinstance(settings.get("older_peers"), dict):      # {identity hash: version} not to warn about again
        settings["older_peers"] = {}
    settings["save_on_close"] = data.get("save_on_close") is True      # open files: see _watch_open_files
    return settings


def save_settings(settings: dict):
    path = paths.settings_path()
    os.makedirs(os.path.dirname(path), exist_ok=True)
    tmp = path + ".tmp"
    with open(tmp, "w", encoding="utf-8") as f:
        json.dump(settings, f, indent=1)
    os.replace(tmp, path)


def save_library(lib: dict):
    os.makedirs(VAULTS_DIR, exist_ok=True)
    tmp = library_path() + ".tmp"
    with open(tmp, "w", encoding="utf-8") as f:
        json.dump(lib, f, indent=1)
    os.replace(tmp, library_path())


def library_entries(lib: dict) -> list:
    """Remembered vaults, plus any *.scaf in Vaults/ (e.g. made by the CLI) that
    was not removed from Home."""
    paths = []
    for p in lib["known"]:
        if not any(same_path(p, q) for q in paths):
            paths.append(os.path.abspath(p))
    if os.path.isdir(VAULTS_DIR):
        for f in sorted(os.listdir(VAULTS_DIR), key=str.lower):
            p = os.path.abspath(os.path.join(VAULTS_DIR, f))
            if f.endswith(".scaf") and not any(same_path(p, q) for q in paths + lib["hidden"]):
                paths.append(p)
    entries = []
    for path in paths:
        missing = not os.path.isfile(path)
        modified = "" if missing else time.strftime("%d %b %Y", time.localtime(os.path.getmtime(path)))
        entries.append({"name": os.path.basename(path), "path": path, "folder": os.path.dirname(path),
                        "modified": "Not found" if missing else modified, "missing": missing,
                        "meta": "File not found" if missing else f"Modified {modified}"})
    entries.sort(key=lambda e: e["name"].lower())
    return entries


# ---------------------------------------------------------------------------
# Backend operations (run on pool threads; `report` sends progress to the UI)
# ---------------------------------------------------------------------------
def boot_services(manager, bridge: UiCallbackBridge) -> str:
    """cli.start_vault_services(), with the GUI progress tracker and the
    NetworkWorker callbacks installed before the listener starts."""
    manager.progress = GuiTransferProgress()
    if not getattr(manager, "skewer", None):
        manager.skewer = TaSkewer(manager)          # before the worker, as in the CLI
    # The default port (65432) lies in the OS ephemeral range, so any app's
    # outgoing connection can be holding it (WinError 10013 / 10048). Peers find
    # each other's port through mDNS, so another port works just as well.
    last_error = None
    for port in LISTEN_PORTS:
        try:
            if not getattr(manager, "worker", None):
                manager.worker = NetworkWorker(vault_manager=manager, port=port)
            bridge.install(manager.worker)
            cli.start_vault_services(manager)
            return ""
        except OSError as exc:
            last_error = exc
            worker, manager.worker = getattr(manager, "worker", None), None
            if worker is not None:
                print(f"[gui] port {worker.port} unavailable ({exc}); trying another", file=sys.stderr)
                try:
                    worker.stop()                   # withdraw its mDNS record too
                except Exception:
                    pass
        except Exception as exc:  # noqa: BLE001 - the vault stays usable offline
            last_error = exc
            break
    return f"The network did not start ({last_error}). Files work; sync and pairing do not."


def unlock_vault(path, master, weak, bridge, report=None):
    manager = VaultManager(path)
    try:
        manager.gui_rescued = manager.open_vault(master, weak)
    except Exception:
        manager.release_without_saving()
        raise
    return manager, boot_services(manager, bridge)


def create_vault(path, master, weak, bridge, report=None):
    if os.path.exists(path):
        raise FileExistsError(f"{os.path.basename(path)} already exists.")
    os.makedirs(os.path.dirname(path), exist_ok=True)
    manager = VaultManager(path)
    try:
        manager.create_new_vault(master, weak)
    except Exception:
        manager.release_without_saving()
        raise
    return manager, boot_services(manager, bridge)


def shutdown_vault(manager, report=None):
    """Lock without losing queued work: stop new syncs, let a running session
    and every queued skewer task finish, then cli.stop_vault_services() and
    lock_vault()."""
    daemon = getattr(manager, "sync_daemon", None)
    if daemon:
        daemon.stop()
    worker = getattr(manager, "worker", None)
    if worker:
        try:
            if worker.pairing_mode:
                worker.disable_pairing_mode()
        except Exception:
            pass
        if worker.sync_lock.acquire(timeout=30):    # a sync session holds this
            worker.sync_lock.release()
    skewer = getattr(manager, "skewer", None)
    if skewer and skewer.running:
        skewer.task_queue.join()
    cli.stop_vault_services(manager)
    manager.lock_vault()


def snapshot_files(manager, report=None):
    with manager.io_lock:
        states = manager.get_sync_states()
        files = []
        for uuid, v_ts in manager.vaultdb.get_active_files():
            meta = manager.vaultdb.get_meta(uuid, v_ts)
            if meta:
                files.append({
                    "uuid": uuid,
                    "v_ts": v_ts,
                    "path": meta["virtual_path"],
                    "size": meta.get("size_bytes") or 0,
                    "state": states.get(uuid, VaultDatabase.SYNC_FULL),
                })
    files.sort(key=lambda f: f["path"].lower())
    return files


def search_files(manager, folder: str, text: str, report=None):
    """The search box: files that are not deleted, under folder, whose path
    below it contains text, found by the vault map's SQLite query. Same shape
    as snapshot_files(). Read-only."""
    with manager.io_lock:
        states = manager.get_sync_states()
        rows = manager.vaultdb.search_active(folder, text)
    return [{"uuid": r["uuid"], "v_ts": r["v_ts"], "path": r["virtual_path"], "size": r["size_bytes"] or 0,
             "state": states.get(r["uuid"], VaultDatabase.SYNC_FULL)} for r in rows]


def snapshot_view(manager, with_deleted: bool, report=None):
    """The file list, and the deleted files too while View > Show
    Soft-Deleted is on. Read-only."""
    files = snapshot_files(manager)
    return files, (list_deleted(manager) if with_deleted else [])


def plan_ingest(manager, paths, folder, report=None):
    """Where each dropped file / folder lands, and what already exists there."""
    with manager.io_lock:
        taken = manager._index_active_paths()
    items = []
    for src in paths:
        src = os.path.abspath(src)
        name = os.path.basename(os.path.normpath(src))
        if os.path.isdir(src):
            relatives, total = [], 0
            for root, _dirs, names in os.walk(src):
                for n in names:
                    p = os.path.join(root, n)
                    try:
                        total += os.path.getsize(p)
                        relatives.append(os.path.relpath(p, src))
                    except OSError:
                        pass
            prefix = folder + name
            targets = [manager._virtual_join(prefix, rel) for rel in relatives]
            items.append({
                "kind": "folder", "source": src, "name": name, "prefix": prefix,
                "files": len(relatives), "bytes": total,
                "clashes": [t for t in targets if t in taken],
                "too_long": sum(1 for t in targets if not cli.fits_path_limit(t)),
            })
        elif os.path.isfile(src):
            target = folder + name
            ok = cli.fits_path_limit(target)
            if ok:
                target = VaultDatabase._normalize_paths(target)[0]
            items.append({
                "kind": "file", "source": src, "name": name, "target": target,
                "bytes": os.path.getsize(src), "clash": taken.get(target) if ok else None,
                "too_long": not ok,
            })
    return items


def run_ingest(manager, items, keep_both, report=None):
    """LOCAL_INGEST per file and LOCAL_BATCH per folder, as the CLI pushes them."""
    skewer = manager.skewer
    files = [i for i in items if i["kind"] == "file" and not i["too_long"]]
    folders = [i for i in items if i["kind"] == "folder" and i["files"]]
    with manager.io_lock:
        before = len(manager.vaultdb.get_active_files())
    t0 = time.perf_counter()
    failed, errors = 0, []
    for n, item in enumerate(files):
        report({"kind": "files", "title": item["name"], "done": n, "total": len(files)})
        target, extra = item["target"], {}
        if item["clash"]:
            if keep_both:
                with manager.io_lock:
                    target = manager.vaultdb.assign_name(target)
            else:
                extra = {"existing_uuid": item["clash"][0], "existing_v_ts": item["clash"][1]}
        error = skewer.push(LocalOpcodes.LOCAL_INGEST, source_path=item["source"], virtual_path=target,
                            **extra).exception()
        if error:
            failed += 1
            errors.append(error)
    if files:
        report({"kind": "files", "title": files[-1]["name"], "done": len(files), "total": len(files)})
    for item in folders:
        report({"kind": "folder", "title": item["name"], "files": item["files"]})
        task = skewer.push(LocalOpcodes.LOCAL_BATCH, folder_path=item["source"], vault_prefix=item["prefix"],
                           overwrite_existing=not keep_both, show_progress=True)
        if task.exception():                         # a folder is one commit: all of it or nothing
            failed += item["files"]
            errors.append(task.exception())
            continue
        skipped = task.result()["skipped"]
        if len(skipped) > item["too_long"]:          # those were already agreed to be left out
            failed += len(skipped) - item["too_long"]
            errors += [f"{path}: {reason}" for path, reason in skipped]
    with manager.io_lock:
        after = len(manager.vaultdb.get_active_files())
    return {
        "added": after - before,
        "total": len(files) + sum(i["files"] for i in folders),
        "failed": failed,
        "errors": errors,
        "bytes": sum(i["bytes"] for i in files) + sum(i["bytes"] for i in folders),
        "elapsed": time.perf_counter() - t0,
    }


def run_delete(manager, entries, report=None):
    """cli.delete_entries: one LOCAL_DELETE per file through the skewer.
    Returns (files deleted, files that are still there, errors)."""
    errors = errors_of([manager.skewer.push(LocalOpcodes.LOCAL_DELETE, uuid=uuid, v_ts=v_ts)
                        for uuid, v_ts, _path in entries])
    with manager.io_lock:
        still = {u for u, _ in manager.vaultdb.get_active_files()}
    failed = sum(1 for u, _t, _p in entries if u in still)
    return len(entries) - failed, failed, errors


def run_rename_file(manager, uuid, v_ts, new_path, report=None):
    """LOCAL_RENAME through the skewer. Returns the path the file has now."""
    return manager.skewer.push(LocalOpcodes.LOCAL_RENAME, uuid=uuid, v_ts=v_ts,
                               new_virtual_path=new_path).result()


def plan_rename_folder(manager, old_dir, new_dir, report=None):
    plan = []
    with manager.io_lock:
        for uuid, v_ts in manager.vaultdb.get_active_files():
            meta = manager.vaultdb.get_meta(uuid, v_ts)
            if meta and meta["virtual_path"].startswith(old_dir):
                plan.append((uuid, v_ts, new_dir + meta["virtual_path"][len(old_dir):]))
        taken = set(manager._index_active_paths())
    too_long = sum(1 for _u, _t, p in plan if not cli.fits_path_limit(p))
    clashes = 0 if too_long else sum(1 for _u, _t, p in plan if VaultDatabase._normalize_paths(p)[0] in taken)
    return {"plan": plan, "too_long": too_long, "clashes": clashes}


def run_rename_folder(manager, plan, report=None):
    """cli.rename_folder: one LOCAL_RENAME per file under the folder. Returns (renamed, errors)."""
    errors = errors_of([manager.skewer.push(LocalOpcodes.LOCAL_RENAME, uuid=uuid, v_ts=v_ts,
                                            new_virtual_path=new_path) for uuid, v_ts, new_path in plan])
    return len(plan) - len(errors), errors


def list_deleted(manager, report=None):
    """Files with no live version: the latest deleted version of each, as
    the CLI's "Restore a Deleted File" lists them. Read-only."""
    with manager.io_lock:
        active = {u for u, _ in manager.vaultdb.get_active_files()}
        latest = {}
        for row in manager.vaultdb.get_complete_meta():
            u, ts = row["uuid"], row["v_ts"]
            if not row["is_active"] and u not in active and ts > latest.get(u, (-1, None))[0]:
                latest[u] = (ts, row)
    items = []
    for uuid, (v_ts, row) in latest.items():
        stored = row.get("virtual_path") or ""
        path, _, stamp = stored.partition(".del_")
        deleted = int(stamp) if stamp.isdigit() else None
        items.append({"uuid": uuid, "v_ts": v_ts, "path": path or stored,
                      "size": row.get("size_bytes") or 0, "deleted": deleted})
    items.sort(key=lambda i: -(i["deleted"] or 0))
    return items


def run_restore(manager, items, report=None):
    """One LOCAL_RESTORE per file, as the CLI does. Returns (restored, errors)."""
    errors = errors_of([manager.skewer.push(LocalOpcodes.LOCAL_RESTORE, uuid=item["uuid"],
                                            archived_v_ts=item["v_ts"]) for item in items])
    return len(items) - len(errors), errors


def run_defragment(manager, report=None):
    """VACUUM through the skewer (CLI option 7). Returns (bytes before, after)."""
    before = os.path.getsize(manager.filepath)
    manager.skewer.push(LocalOpcodes.VACUUM).result()
    return before, os.path.getsize(manager.filepath)


def run_change_password(manager, old_mp, old_wp, new_mp, new_wp, report=None):
    """CHANGE_PASS through the skewer (CLI option 9). The surgeon checks the
    current password; a wrong one raises PermissionError and changes nothing."""
    manager.skewer.push(LocalOpcodes.CHANGE_PASS, old_mp=old_mp, old_wp=old_wp,
                        new_mp=new_mp, new_wp=new_wp).result()
    return True


def run_sync_policy(manager, uuids, local_only, report=None):
    """One LOCAL_SYNC_POLICY per file. Returns (files changed, errors)."""
    errors = errors_of([manager.skewer.push(LocalOpcodes.LOCAL_SYNC_POLICY, uuid=uuid, local_only=local_only)
                        for uuid in uuids])
    return len(uuids) - len(errors), errors


def run_export(manager, entries, dest_dir, report=None):
    """Decrypts to the chosen OS folder. entries: (uuid, v_ts, relative path)."""
    written = []
    for n, (uuid, v_ts, rel) in enumerate(entries):
        report({"title": os.path.basename(rel), "done": n, "total": len(entries)})
        out = unique_path(os.path.join(dest_dir, *rel.split("/")))
        os.makedirs(os.path.dirname(out), exist_ok=True)
        with open(out, "wb") as fh:
            manager.decrypt_file(uuid, v_ts, fh.write)
        written.append(out)
    report({"title": "", "done": len(entries), "total": len(entries)})
    return written


def load_preview(manager, uuid, v_ts, report=None):
    """Decrypts an image into RAM only (never to disk) for the preview pane.

    The plaintext is collected in a bytearray so the caller can zero it right
    after Qt has decoded it. The per-chunk `bytes` that AES-GCM returns are
    immutable and are dropped here; Python frees them but cannot wipe them."""
    buf = bytearray()
    manager.decrypt_file(uuid, v_ts, buf.extend)
    return buf


def wipe(buf):
    if isinstance(buf, bytearray):
        buf[:] = b"\x00" * len(buf)


def open_ghost(manager, uuid, v_ts, report=None):
    """cli.open_and_track_ghost_file, up to and including the launch. The
    session holds the file's name and the LOCAL_EDIT arguments that take it back."""
    with manager.io_lock:
        meta = manager.vaultdb.get_meta(uuid, v_ts)
    edit = manager.checkout_file(uuid, v_ts)
    session = {"name": os.path.basename(meta["virtual_path"]), "edit": edit,
               "watch": openwatch.OpenWatch(edit["ghost_filepath"])}
    try:
        edit["ghost_io"].launch_file(edit["ghost_filepath"])
    except Exception:                       # no program opens this type: leave no decrypted copy
        discard_ghost(manager, session)
        raise
    return session


def save_ghost(manager, session, report=None):
    """The LOCAL_EDIT push the CLI makes after 'press Enter'. Returns the vault
    path the edits were saved under, or None if there was nothing to save. If it
    raises, the decrypted copy is still there and the file is still open."""
    return manager.skewer.push(LocalOpcodes.LOCAL_EDIT, **session["edit"]).result()


def save_open_files(manager, sessions, report=None):
    """Before locking: saves every open file. Returns [(session, error)] for the
    ones whose edits are not in the vault. A copy that another program still
    has open is not one of them: its edits are saved."""
    unsaved = []
    for session in sessions:
        try:
            save_ghost(manager, session)
        except CopyInUseError:
            pass
        except Exception as exc:
            traceback.print_exc()
            unsaved.append((session, exc))
    return unsaved


def discard_ghost(manager, session, report=None):
    manager.close_checkout(session["edit"])             # shreds the copy, saves nothing


def read_ledger(manager, report=None):
    names = {0: "Delete", 1: "Rename", 2: "Edit", 3: "Ingest"}
    rows = []
    with manager.io_lock:
        local_only = manager.local_only_uuids()
        for uuid, meta_ts, action, data_ts, is_del in manager.ledger.get_ledger():
            meta = manager.vaultdb.get_meta(uuid, meta_ts)
            path = meta["virtual_path"] if meta else "(deleted)"
            rows.append({
                "cells": [path, names.get(action, str(action)), fmt_time(data_ts), fmt_time(meta_ts),
                          "yes" if is_del else "no", "Local only" if uuid in local_only else "Shared",
                          "…" + uuid.hex()[-8:]],
                "dot": "dot_local.svg" if uuid in local_only else "dot_synced.svg",
            })
    rows.sort(key=lambda r: r["cells"][0].lower())
    return rows


def display_name(raw_name: str) -> str:
    return raw_name.replace("._monolog-sync._tcp.local.", "").replace("._monolog-pair._tcp.local.", "")


def scan_peers(worker, modes=("SYNC", "PAIR"), report=None):
    """cli.scan_and_connect_peer's discovery and filter, without the menu."""
    found = {}
    for mode in modes:
        peers = worker.discovery.scan_for_devices(scan_time_seconds=5, mode=mode)
        for raw_name, data in peers.items():
            hash_str = data.get("ML-DSA-HASH", "")
            if not hash_str:
                continue
            peer_hash = hashing.hash_convert_bytes(hash_str)
            trusted = worker.peers.is_device_trusted(peer_hash, worker.vault_id)
            compromised = worker.peers.check_if_compromised(peer_hash)
            beacon = data.get("mode", mode)
            if beacon == "SYNC" and not trusted and not compromised:
                continue                       # strangers' sync beacons stay hidden (the CLI's filter)
            name = display_name(raw_name)
            if trusted:
                name = trusted.get("nickname") or trusted.get("device_name") or name
            if peer_hash in found and found[peer_hash]["mode"] == "PAIR":
                continue                       # keep the PAIR beacon if a device shows both
            found[peer_hash] = {
                "name": name, "short_hash": hash_str[:8], "hash": peer_hash,
                "ip": data["ip"], "port": data["port"], "mode": beacon,
                "trusted": bool(trusted), "paused": bool(trusted and trusted.get("is_paused") == 1),
                "compromised": bool(compromised), "problem": sync_problem(data), "older": older_version(data),
            }
    return list(found.values())


def with_older(text: str, peer: dict) -> str:
    return f"{text}, older MonoLog ({peer['older']})" if peer.get("older") else text


def older_peers(worker, dismissed: dict) -> dict:
    """{identity hash (hex): (name, version)} of the online trusted devices with an older
    MonoLog, without those dismissed ({hash: version}) at the version they still run."""
    found = {}
    for p in worker.peers.get_vault_peers(worker.vault_id):
        version = worker.discovery.older_version_of(p["ml_dsa_hash"])
        key = p["ml_dsa_hash"].hex()
        if version and dismissed.get(key) != version:
            found[key] = (p.get("nickname") or p.get("device_name") or "Unknown", version)
    return found


def connect_peer(worker, peer, report=None):
    """_route_outbound_connection, with its result checked.

    NetworkWorker catches errors inside pairing and inside a sync session and
    still returns "PAIRED_OK" / "SYNC_OK" (a wrong PIN or an aborted sync
    included). So: a pairing counts only if the peer is now trusted, and a
    sync only if update_last_seen() ran, which happens on a clean finish."""
    t0 = time.perf_counter()
    started = int(time.time())
    status = worker._route_outbound_connection(peer["ip"], peer["port"], peer["hash"])
    if status == "PAIRED_OK" and not worker.peers.is_device_trusted(peer["hash"], worker.vault_id):
        status = "PAIR_FAILED"              # (after a clone, vault_id is the new vault's)
    elif status == "SYNC_OK":
        if (worker.peers.get_last_seen(peer["hash"], worker.vault_id) or 0) < started:
            status = "SYNC_FAILED"
    return status, time.perf_counter() - t0


def set_pairing_mode(worker, on, report=None):
    if on:
        worker.enable_pairing_mode()
    else:
        worker.disable_pairing_mode()
    return on


def prepare_clone(path, bridge, report=None):
    """CLI main-menu option 3, up to the peer list: a key-less VaultManager
    and a temporary NetworkWorker on the clone port."""
    if os.path.exists(path):
        raise FileExistsError(f"{os.path.basename(path)} already exists.")
    os.makedirs(os.path.dirname(path), exist_ok=True)
    temp_manager = VaultManager(path)
    temp_manager.progress = GuiTransferProgress()
    node_id = int(os.getenv("SV_NODE", "1"))
    try:
        worker = NetworkWorker(vault_manager=temp_manager, port=65431 + node_id)
    except Exception:
        temp_manager.release_without_saving()
        raise
    bridge.install(worker)
    return temp_manager, worker


def finish_clone(temp_manager, worker, bridge, report=None):
    worker.stop()                                   # the temporary worker, as the CLI does
    return temp_manager, boot_services(temp_manager, bridge)


def cancel_clone(temp_manager, worker, report=None):
    if worker is not None:
        if worker.sync_lock.acquire(timeout=30):    # let a running transfer end first
            worker.sync_lock.release()
        try:
            worker.stop()
        except Exception:
            pass
    if temp_manager is not None:
        temp_manager.release_without_saving()


# ---------------------------------------------------------------------------
# Folder view (pure)
# ---------------------------------------------------------------------------
def folder_rows(snapshot, folder: str, query: str, extra_folders, deleted=()):
    """The rows of one folder (or of a search under it). deleted: list_deleted()
    items, shown struck through (View > Show Soft-Deleted)."""
    q = query.strip().lower()
    subfolders, files = {}, []

    def bucket(name):
        return subfolders.setdefault(name, {"children": set(), "size": 0, "latest": 0, "states": set(),
                                            "files": 0})

    for f in snapshot:
        path = f["path"]
        if not path.startswith(folder):
            continue
        rest = path[len(folder):]
        if q:
            if q in rest.lower():
                files.append((rest, f))
            continue
        if "/" in rest:
            name, tail = rest.split("/", 1)
            d = bucket(name)
            d["children"].add(tail.split("/", 1)[0])
            d["size"] += f["size"]
            d["latest"] = max(d["latest"], f["v_ts"])
            d["states"].add(f["state"])
            d["files"] += 1
        else:
            files.append((rest, f))
    if not q:
        for extra in extra_folders:
            if extra.startswith(folder) and extra != folder:
                bucket(extra[len(folder):].split("/", 1)[0])
    gone = []
    for d in deleted:
        if not d["path"].startswith(folder):
            continue
        rest = d["path"][len(folder):]
        if q:
            if q in rest.lower():
                gone.append((rest, d))
        elif "/" in rest:
            bucket(rest.split("/", 1)[0])          # a folder that now holds only deleted files
        else:
            gone.append((rest, d))

    rows = []
    for name in sorted(subfolders, key=str.lower):
        d = subfolders[name]
        states = d["states"]
        if not states:
            label, dot = "Empty", "dot_local.svg"
        elif states == {VaultDatabase.SYNC_FULL}:
            label, dot = SYNC_VIEW[3]
        elif states == {VaultDatabase.SYNC_LOCAL}:
            label, dot = SYNC_VIEW[-1]
        elif states & {0, 1, 2}:
            label, dot = "Needs attention", "dot_pending.svg"
        else:
            label, dot = "Partly local", "dot_local.svg"
        count = len(d["children"])
        rows.append({
            "name": name, "date": fmt_time(d["latest"]), "size": f"{count} item{'s' if count != 1 else ''}",
            "sync": label, "dot": dot, "icon": "row_folder.svg",
            "payload": {"kind": "folder", "name": name, "path": folder + name + "/", "size": d["size"],
                        "files": d["files"], "latest": d["latest"]},
        })
    for rest, f in sorted(files, key=lambda x: x[0].lower()):
        ext = os.path.splitext(rest)[1].lower()
        icon_name = "row_image.svg" if ext in IMAGE_EXTS else ("row_text.svg" if ext in TEXT_EXTS else "row_file.svg")
        label, dot = SYNC_VIEW.get(f["state"], ("Unknown", "dot_pending.svg"))
        rows.append({
            "name": rest, "date": fmt_time(f["v_ts"]), "size": human_size(f["size"]),
            "sync": label, "dot": dot, "icon": icon_name,
            "payload": {"kind": "file", "name": os.path.basename(rest), "path": f["path"], "uuid": f["uuid"],
                        "v_ts": f["v_ts"], "size": f["size"], "state": f["state"]},
        })
    for rest, d in sorted(gone, key=lambda x: x[0].lower()):
        ext = os.path.splitext(rest)[1].lower()
        icon_name = "row_image.svg" if ext in IMAGE_EXTS else ("row_text.svg" if ext in TEXT_EXTS else "row_file.svg")
        rows.append({
            "name": rest, "date": fmt_time(d["deleted"] or d["v_ts"]), "size": human_size(d["size"]),
            "sync": "Deleted", "dot": "dot_local.svg", "icon": icon_name, "deleted": True,
            "tip": d["path"] + " (deleted)",
            # Keyed apart from a live file that took the same path since.
            "payload": {"kind": "deleted", "name": os.path.basename(rest), "path": f"{d['path']}#deleted:{d['uuid'].hex()}",
                        "vault_path": d["path"], "uuid": d["uuid"], "v_ts": d["v_ts"], "size": d["size"],
                        "deleted": d["deleted"]},
        })
    return rows


def all_folders(snapshot, extra_folders=(), deleted=()) -> set:
    """Every folder path ('/', '/a/', '/a/b/') for the navigation pane."""
    out = {"/"}
    for path in [f["path"] for f in snapshot] + [d["path"] for d in deleted]:
        parts = path.strip("/").split("/")[:-1]
        acc = "/"
        for part in parts:
            acc += part + "/"
            out.add(acc)
    for extra in extra_folders:
        acc = "/"
        for part in extra.strip("/").split("/"):
            if part:
                acc += part + "/"
                out.add(acc)
    return out


# ---------------------------------------------------------------------------
# View tab: sort and group (0.1.3)
# ---------------------------------------------------------------------------
VIEW_DEFAULTS = {"preview": True, "nav": False, "checkboxes": False, "style": "details", "sort": "name",
                 "desc": False, "group": "none", "deleted": False}
VIEW_CHOICES = {"style": ("details", "list", "icons"), "sort": ("name", "date", "size", "type", "sync"),
                "group": ("none", "sync", "type", "date")}
SYNC_RANK = {"Needs attention": 0, "Retrying": 0, "Sync off": 1, "Partly local": 2, "Local only": 3,
             "Synced": 4, "Empty": 5, "Deleted": 6}
DATE_GROUPS = ("Today", "Yesterday", "Earlier this week", "Earlier this month", "Earlier this year", "Older",
               "No date")


def normalise_view(value) -> dict:
    view = dict(VIEW_DEFAULTS)
    if isinstance(value, dict):
        for key, default in VIEW_DEFAULTS.items():
            v = value.get(key)
            if isinstance(default, bool):
                if isinstance(v, bool):
                    view[key] = v
            elif v in VIEW_CHOICES[key]:
                view[key] = v
    return view


def _row_time(row) -> float:
    p = row["payload"]
    return p.get("latest") or p.get("deleted") or p.get("v_ts") or 0


def _row_ext(row) -> str:
    return "" if row["payload"]["kind"] == "folder" else os.path.splitext(row["name"])[1].lower()


def date_group(ts, now=None) -> str:
    if not ts:
        return "No date"
    now = time.time() if now is None else now
    day = time.localtime(ts)
    today = time.localtime(now)
    if (day.tm_year, day.tm_yday) == (today.tm_year, today.tm_yday):
        return "Today"
    if 0 < now - ts < 2 * 86400 and time.localtime(now - 86400)[:3] == day[:3]:
        return "Yesterday"
    if 0 < now - ts < 7 * 86400 and time.strftime("%G%V", day) == time.strftime("%G%V", today):
        return "Earlier this week"
    if (day.tm_year, day.tm_mon) == (today.tm_year, today.tm_mon) and ts < now:
        return "Earlier this month"
    if day.tm_year == today.tm_year and ts < now:
        return "Earlier this year"
    return "Older"


def type_group(row) -> str:
    if row["payload"]["kind"] == "folder":
        return "Folders"
    ext = _row_ext(row)
    return f"{ext[1:].upper()} files" if ext else "Files without extension"


def arrange_rows(rows, sort: str = "name", desc: bool = False, group: str = "none", now=None) -> list:
    """rows sorted (folders always before files, as in File Explorer), each
    with "group" set to its group label (None when not grouping)."""
    name = lambda r: r["name"].lower()                      # noqa: E731
    keys = {
        "name": name,
        "date": lambda r: (_row_time(r), name(r)),
        "size": lambda r: (r["payload"].get("size") or 0, name(r)),
        "type": lambda r: (_row_ext(r), name(r)),
        "sync": lambda r: (SYNC_RANK.get(r["sync"], 9), name(r)),
    }
    key = keys.get(sort, name)
    folders = sorted((r for r in rows if r["payload"]["kind"] == "folder"), key=key, reverse=desc)
    files = sorted((r for r in rows if r["payload"]["kind"] != "folder"), key=key, reverse=desc)
    ordered = folders + files
    if group == "sync":
        label, rank = (lambda r: r["sync"]), (lambda g: (SYNC_RANK.get(g, 9), g))
    elif group == "type":
        label, rank = type_group, (lambda g: (g != "Folders", g == "Files without extension", g))
    elif group == "date":
        label, rank = (lambda r: date_group(_row_time(r), now)), DATE_GROUPS.index
    else:
        for r in ordered:
            r["group"] = None
        return ordered
    for r in ordered:
        r["group"] = label(r)
    return sorted(ordered, key=lambda r: rank(r["group"]))          # stable: keeps the sort inside groups


# ---------------------------------------------------------------------------
# Automatic defragment (0.1.3). Per vault, in settings.json under "defrag",
# keyed by a hash of the vault's path (as the sync ledger is), so it survives
# a key rotation or a password change; renaming the vault moves it.
# ---------------------------------------------------------------------------
DEFRAG_DEFAULT_HOURS = 30 * 24            # every 30 days
DEFRAG_MAX_HOURS = 180 * 24


def defrag_entry(settings: dict, path: str, now: float):
    """(entry, new). entry: enabled, hours (the interval, 1 hour to 180 days),
    unit ("hours" / "days", how Settings shows it) and last (when the count
    started). A vault seen for the first time starts its counter now, so
    updating never sets off a defragment on the first open."""
    table = settings.get("defrag")
    if not isinstance(table, dict):
        table = settings["defrag"] = {}
    raw = table.get(defrag_key(path))
    new = not isinstance(raw, dict)
    raw = raw if isinstance(raw, dict) else {}
    hours, days, last = raw.get("hours"), raw.get("days"), raw.get("last")
    if isinstance(hours, int) and not isinstance(hours, bool) and 1 <= hours <= DEFRAG_MAX_HOURS:
        pass
    elif isinstance(days, int) and not isinstance(days, bool) and 1 <= days <= 180:   # early 0.1.3 builds
        hours = days * 24
    else:
        hours = DEFRAG_DEFAULT_HOURS
    unit = raw.get("unit")
    if unit not in ("hours", "days") or (unit == "hours" and hours > 24):
        unit = "hours" if hours < 24 else "days"
    entry = {"enabled": raw.get("enabled") is not False, "hours": hours, "unit": unit,
             "last": float(last) if isinstance(last, (int, float)) and 0 < last <= now + 86400 else now}
    table[defrag_key(path)] = entry
    return entry, new


def defrag_due(entry: dict, now: float) -> bool:
    return entry["enabled"] and now - entry["last"] >= entry["hours"] * 3600


def defrag_seconds_left(entry: dict, now: float) -> float:
    return max(0.0, entry["last"] + entry["hours"] * 3600 - now)


def _count(n: int, word: str) -> str:
    return f"{n} {word}{'s' if n != 1 else ''}"


def defrag_interval(entry: dict) -> str:
    """'30 days', '6 hours'."""
    hours = entry["hours"]
    return _count(hours, "hour") if entry.get("unit") == "hours" or hours % 24 else _count(hours // 24, "day")


def defrag_text(entry: dict, now: float) -> str:
    if not entry["enabled"]:
        return "Off (Settings > General)"
    left = defrag_seconds_left(entry, now)
    if left <= 0:
        return "Due now"
    if left > 86400:
        return "In " + _count(math.ceil(left / 86400), "day")
    return "In " + _count(max(1, math.ceil(left / 3600)), "hour")


def move_defrag_entry(settings: dict, old_path: str, new_path: str):
    table = settings.get("defrag")
    if isinstance(table, dict) and defrag_key(old_path) in table:
        table[defrag_key(new_path)] = table.pop(defrag_key(old_path))


# ---------------------------------------------------------------------------
# Rotate DEK (Settings > Security). The skewer runs ROTATE_DEK as the CLI does.
# ---------------------------------------------------------------------------
def run_rotate_dek(manager, master: str, weak: str, report=None):
    """ROTATE_DEK through the skewer (CLI option 8). The password is checked
    first (read-only), because the backend locks the vault even when the
    rotation fails. Sync is stopped and every queued vault task finishes
    before the vault is rewritten. Afterwards the vault is LOCKED (the backend
    locks it), so this stops the services without a second lock_vault().
    Raises the backend's error if the key was not rotated."""
    kek = MfaKdf(existing_salt=bytes(manager.salt)).derive(master, weak)
    if not hmac.compare_digest(bytes(kek), bytes(manager.kek_hash)):
        raise PermissionError("The master password or PIN is wrong.")
    daemon = getattr(manager, "sync_daemon", None)
    if daemon:
        daemon.stop()
    worker = getattr(manager, "worker", None)
    if worker:
        try:
            if worker.pairing_mode:
                worker.disable_pairing_mode()
        except Exception:
            pass
        if worker.sync_lock.acquire(timeout=60):        # a sync session holds this
            worker.sync_lock.release()
    manager.skewer.task_queue.join()
    try:
        manager.skewer.push(LocalOpcodes.ROTATE_DEK, master_pass=master, weak_pass=weak).result()
    finally:
        cli.stop_vault_services(manager)


def stop_after_rotate(manager, report=None):
    """The vault was locked by the backend: stop what is left, write nothing."""
    cli.stop_vault_services(manager)


def show_in_folder(path: str) -> bool:
    """Open the folder holding path with path selected (Windows: the shell's
    own SHOpenFolderAndSelectItems through ctypes, no subprocess). Elsewhere
    the folder opens. False if nothing could be shown."""
    if not os.path.exists(path):
        return False
    if sys.platform == "win32":
        try:
            import ctypes
            from ctypes import wintypes
            shell32 = ctypes.windll.shell32
            shell32.ILCreateFromPathW.restype = ctypes.c_void_p
            shell32.ILCreateFromPathW.argtypes = [wintypes.LPCWSTR]
            shell32.SHOpenFolderAndSelectItems.argtypes = [ctypes.c_void_p, wintypes.UINT, ctypes.c_void_p,
                                                           wintypes.DWORD]
            shell32.ILFree.argtypes = [ctypes.c_void_p]
            pidl = shell32.ILCreateFromPathW(os.path.abspath(path))
            if pidl:
                try:
                    if shell32.SHOpenFolderAndSelectItems(pidl, 0, None, 0) == 0:
                        return True
                finally:
                    shell32.ILFree(pidl)
        except Exception:
            pass
    return QDesktopServices.openUrl(QUrl.fromLocalFile(os.path.dirname(os.path.abspath(path))))


# ---------------------------------------------------------------------------
# Controller
# ---------------------------------------------------------------------------
class VaultController(QObject):
    def __init__(self, window):
        super().__init__(window)
        self.w = window
        self.runner = TaskRunner(self)
        self.bridge = UiCallbackBridge(self)
        self.manager = None
        self.vault_path = ""
        self.network_warning = ""
        self.folder = "/"
        self.query = ""
        self.snapshot = []
        self.extra_folders = set()
        self._writes = 0                 # vault tasks in flight (lock waits for these)
        self._snapshot_busy = False
        self._preview_key = None
        self._previewed = None              # the item the preview pane shows (renaming it)
        self._hits = None                   # search results (search_files), None until the search is back
        self._search_seq = 0
        self._search_timer = QTimer(self.w)
        self._search_timer.setSingleShot(True)
        self._search_timer.setInterval(250)
        self._search_timer.timeout.connect(self._run_search)
        self._job = None                 # ingest / export shown on the ingest card
        self._card_key = None
        self._card_dismissed = None
        self._last_activity = time.monotonic()
        self._notice = ("", 0.0)               # (text, monotonic expiry) shown in the status bar
        self._pin_dialog = None
        self._ghosts = {}                # id(session) -> (session, EditSessionDialog), until it is closed
        self._saving_open = False        # lock() is saving the open files first
        self._clone = None
        self._peers = []
        self._peer_busy = {}
        self._scanning = False
        self._shutting_down = False
        self._card_held = {}             # card -> (last state, monotonic time it was last live)
        self._library = load_library()
        self._settings = load_settings()
        self._older_told = {}               # {identity hash: version} already warned about in this run
        legacy_zoom = self._library.pop("zoom", None)
        if self._settings["zoom"] is None:
            self._settings["zoom"] = legacy_zoom or 1.0
            if legacy_zoom:
                self._save_settings()             # carried over from 0.1.1's vault list file
        self._unlock_dialog = None
        self.deleted = []                    # list_deleted() while View > Show Soft-Deleted is on
        self._after_lock = None              # run once the vault is locked (Switch Vault, rename, rotate)
        self._rotating = False               # Rotate DEK running: no auto-lock, no refreshes
        self._defrag = None                  # this vault's automatic-defragment entry (settings["defrag"])
        self._defrag_postponed = False       # Later was chosen: wait for the next open
        self._defrag_running = False         # an automatic defragment is being checked or run
        self._defrag_timer = QTimer(self.w)
        self._defrag_timer.setInterval(60_000)
        self._defrag_timer.timeout.connect(self._defrag_tick)
        self._defrag_timer.start()
        self._edit_busy = False              # a Cut / Copy paste is running
        self._clip = None                    # Cut / Copy: {"token", "mode", "vault", "entries", "folders"}

        self.bridge.pinRequested.connect(self._on_pin_requested)
        self.bridge.pinDisplayed.connect(self._on_pin_displayed)
        self.bridge.credsRequested.connect(self._on_creds_requested)
        window.vault.explorer.ingest_card.closeClicked.connect(self._dismiss_card)

        self.progress_timer = QTimer(self)
        self.progress_timer.setInterval(100)
        self.progress_timer.timeout.connect(self._poll_progress)
        self.progress_timer.start()
        self.clock = QTimer(self)
        self.clock.setInterval(1000)
        self.clock.timeout.connect(self._tick)
        self.refresher = QTimer(self)
        self.refresher.setInterval(2500)
        self.refresher.timeout.connect(self._periodic_refresh)
        self.pairing_timer = QTimer(self)
        self.pairing_timer.setSingleShot(True)
        self.pairing_timer.setInterval(PAIRING_WINDOW_SECONDS * 1000)
        self.pairing_timer.timeout.connect(lambda: self._set_beacon(False))
        self.preview_debounce = QTimer(self)
        self.preview_debounce.setSingleShot(True)
        self.preview_debounce.setInterval(150)
        self.preview_debounce.timeout.connect(self._update_preview)

        QApplication.instance().installEventFilter(self)
        self._connect_window()
        window.shutdown_handler = self.shutdown_and_close
        ui_zoom.set_factor(self._settings["zoom"])
        ui_theme.apply(self._settings["theme"]["mode"], self._settings["theme"]["colour"])
        window.vault.settings_page.set_theme(self._settings["theme"])
        window.apply_ribbon_layout(self._settings["ribbon"])
        self._apply_view_settings()
        self.updater = Updater(self)
        self.reload_vault_list()

    # -- wiring ----------------------------------------------------------------
    def _connect_window(self):
        w = self.w
        w.createVaultRequested.connect(self.create_vault)
        w.openVaultFileRequested.connect(self.open_vault_file)
        w.unlockRequested.connect(self.unlock)
        w.cloneRequested.connect(self.clone_vault)
        w.ingestFilesRequested.connect(self.pick_files)
        w.ingestFolderRequested.connect(self.pick_folder)
        w.newFolderRequested.connect(self.new_folder)
        w.openRequested.connect(self.open_selected)
        w.exportRequested.connect(self.export_selected)
        w.deleteRequested.connect(self.delete_selected)
        w.renameRequested.connect(lambda: self.rename_selected())
        w.vault.explorer.previewRenamed.connect(self.rename_from_preview)
        w.propertiesRequested.connect(self.show_properties)
        w.syncPolicyRequested.connect(self.set_sync_policy)
        w.pathsDropped.connect(self.ingest_paths)
        w.navigateRequested.connect(self.navigate)
        w.activateRequested.connect(self.activate)
        w.searchChanged.connect(self._search)
        w.searchRequested.connect(self._search_now)
        w.selectionChanged.connect(self._selection_changed)
        w.refreshRequested.connect(self.refresh_files)
        w.tabChanged.connect(self._tab_changed)
        w.lockRequested.connect(lambda: self.lock())
        w.closeVaultRequested.connect(lambda: self.lock())     # Exit Vault: back to Home, app stays
        w.exitRequested.connect(w.close)
        w.fileLockRequested.connect(self.confirm_lock)
        w.fileExitRequested.connect(self.confirm_exit)
        w.changePasswordRequested.connect(self.change_password)
        w.defragmentRequested.connect(self.defragment)
        w.restoreDeletedRequested.connect(self.restore_deleted)
        w.showVaultInFolderRequested.connect(self.show_vault_in_folder)
        w.removeVaultRequested.connect(self.remove_vault_from_home)
        w.deleteVaultRequested.connect(self.delete_vault)
        w.vaultViewModeChanged.connect(self._set_home_view)
        w.autoSyncToggled.connect(self._toggle_auto_sync)
        w.beaconToggled.connect(self._set_beacon)
        w.scanPeersRequested.connect(self.scan_peers)
        w.trustedDevicesRequested.connect(self.show_trusted)
        w.ledgerRequested.connect(self.show_ledger)
        w.peerActionRequested.connect(self.peer_action)
        w.trustedActionRequested.connect(self.trusted_action)
        w.activity.connect(self._touch)
        w.copyRequested.connect(lambda: self.clip_selection("copy"))
        w.cutRequested.connect(lambda: self.clip_selection("cut"))
        w.pasteRequested.connect(self.paste)
        w.zoomRequested.connect(self.zoom)
        w.shortcutsRequested.connect(self.show_shortcuts)
        w.aboutRequested.connect(lambda: dialogs.AboutDialog(self.w).exec())
        w.viewChanged.connect(self._view_changed)
        w.moveRequested.connect(self.move_selection_to)
        w.restoreItemsRequested.connect(self.restore_items)
        w.filePageOpened.connect(self.refresh_file_page)
        w.showVaultFileRequested.connect(lambda: self._show_in_folder(self.vault_path))
        w.showLedgerRequested.connect(lambda: self._show_in_folder(ledger_path_for(self.vault_path)))
        w.manageTrustedRequested.connect(self.manage_trusted)
        w.switchVaultRequested.connect(self.switch_vault)
        w.themeChosen.connect(self.set_theme)
        w.defragSettingsChanged.connect(self.set_defrag_settings)
        w.rotateDekRequested.connect(self.rotate_dek)
        w.renameVaultRequested.connect(self.rename_vault)
        w.ribbonLayoutApplied.connect(self.apply_ribbon_layout)

    def eventFilter(self, obj, event):
        if event.type() in (QEvent.MouseButtonPress, QEvent.KeyPress, QEvent.Wheel):
            self._touch()
        return False

    def _touch(self):
        self._last_activity = time.monotonic()

    # -- task helpers ----------------------------------------------------------
    def run(self, fn, *args, on_done=None, on_error=None, on_progress=None, **kwargs):
        """Background task that does not touch the vault (network, shredding)."""
        return self.runner.run(fn, *args, on_done=on_done, on_error=on_error or self._task_failed,
                               on_progress=on_progress, **kwargs)

    def vault_task(self, fn, *args, on_done=None, on_error=None, on_progress=None, **kwargs):
        """Background task that reads or writes the open vault. Locking waits
        until none of these are running."""
        self._writes += 1

        def finished(result):
            self._writes -= 1
            if on_done:
                on_done(result)

        def failed(message, tb):
            self._writes -= 1
            (on_error or self._task_failed)(message, tb)

        return self.runner.run(fn, *args, on_done=finished, on_error=failed, on_progress=on_progress, **kwargs)

    def _task_failed(self, message, tb):
        print(tb, file=sys.stderr)
        self.inform("Something went wrong", friendly_error(message), danger=True)

    def _report_errors(self, title, verb, errors):
        """After a job over several files: says how many failed and why, if any did."""
        if errors:
            self.inform(title, f"{len(errors)} file(s) could not be {verb}.", danger=True,
                        details=error_list(errors))

    def inform(self, title, message, danger=False, details=""):
        dialogs.MessageDialog(self.w, title, message, danger=danger, details=details).exec()

    def confirm(self, title, message, ok_text="OK", danger=False) -> bool:
        dlg = dialogs.ChoiceDialog(self.w, title, message,
                                   [(None, "Cancel", "secondary"), ("ok", ok_text, "danger" if danger else "primary")],
                                   danger=danger)
        dlg.exec()
        return dlg.choice == "ok"

    def dialog_open(self) -> bool:
        return any(d.isVisible() for d in self.w.findChildren(dialogs.SheetDialog))

    def ask_yes_no(self, title, message) -> bool:
        """Yes / No, with No as the default button (Enter and Esc both say No)."""
        dlg = dialogs.ChoiceDialog(self.w, title, message, [(None, "No", "secondary"), ("yes", "Yes", "primary")],
                                   default=None)
        dlg.exec()
        return dlg.choice == "yes"

    def confirm_lock(self):
        """File page > Lock Vault."""
        if self.manager is not None and self.ask_yes_no(
                "Lock vault", f"Lock {self._vault_label()}? Its password is needed to open it again."):
            self.lock()

    def confirm_exit(self):
        """File page > Exit."""
        if self.ask_yes_no("Exit MonoLog", "Close the vault and exit MonoLog?"):
            self.w.close()

    def _vault_label(self) -> str:
        return os.path.splitext(os.path.basename(self.vault_path))[0] if self.vault_path else "this vault"

    def _live(self, manager) -> bool:
        """True while `manager` is still the open vault (not locked meanwhile)."""
        return manager is not None and manager is self.manager and not self._shutting_down

    # =======================================================================
    # Welcome: vault list, create, unlock, clone
    # =======================================================================
    def reload_vault_list(self):
        os.makedirs(VAULTS_DIR, exist_ok=True)
        self.w.welcome.set_view_mode(self._library["view"])
        self.w.welcome.set_vaults(library_entries(self._library))

    def _save_library(self):
        try:
            save_library(self._library)
        except OSError as exc:
            print(f"[gui] could not save the vault list: {exc}", file=sys.stderr)

    def remember_vault(self, path: str):
        lib = self._library
        lib["hidden"] = [p for p in lib["hidden"] if not same_path(p, path)]
        if not any(same_path(p, path) for p in lib["known"]):
            lib["known"].append(os.path.abspath(path))
        self._save_library()
        self.reload_vault_list()

    def _forget_vault(self, path: str, hide: bool):
        lib = self._library
        lib["known"] = [p for p in lib["known"] if not same_path(p, path)]
        if hide and not any(same_path(p, path) for p in lib["hidden"]):
            lib["hidden"].append(os.path.abspath(path))       # keeps a Vaults/ file off Home
        elif not hide:
            lib["hidden"] = [p for p in lib["hidden"] if not same_path(p, path)]
        self._save_library()
        self.reload_vault_list()

    def _set_home_view(self, mode: str):
        self._library["view"] = mode
        self._save_library()

    def show_vault_in_folder(self, path: str):
        QDesktopServices.openUrl(QUrl.fromLocalFile(os.path.dirname(path)))

    def remove_vault_from_home(self, path: str):
        self._forget_vault(path, hide=True)
        self.w.welcome.set_selected("")

    def delete_vault(self, path: str):
        if self._busy_elsewhere():
            return
        name = os.path.basename(path)
        if not self.confirm("Delete vault",
                            f"The contents of {name} will be deleted from this computer. They are lost unless "
                            "another device still has a copy. The file is deleted, not securely wiped."
                            f"\n\n{path}", "Delete vault", danger=True):
            return

        def done(_removed):
            self._forget_vault(path, hide=False)
            self.inform("Vault deleted", f"{name} and its contents were deleted from this computer.")

        def failed(msg, tb):
            print(tb, file=sys.stderr)
            self.inform("Delete vault", f"{name} could not be deleted ({msg}). Is it open in another "
                        "program, such as the CLI?", danger=True)

        self.run(delete_vault_files, path, on_done=done, on_error=failed, wants_report=False)

    def open_vault_file(self):
        path, _ = QFileDialog.getOpenFileName(self.w, "Open a vault", VAULTS_DIR, "MonoLog vaults (*.scaf)")
        if path:
            path = os.path.abspath(path)
            self.remember_vault(path)
            self.unlock(path)

    def _ask_new_vault_path(self, title: str, default_name: str):
        """Save dialog for a new .scaf anywhere. None if cancelled or taken."""
        os.makedirs(VAULTS_DIR, exist_ok=True)
        path, _ = QFileDialog.getSaveFileName(self.w, title, os.path.join(VAULTS_DIR, default_name),
                                              "MonoLog vaults (*.scaf)",
                                              options=QFileDialog.DontConfirmOverwrite)
        if not path:
            return None
        path = os.path.abspath(path if path.lower().endswith(".scaf") else path + ".scaf")
        if os.path.exists(path):
            self.inform(title, f"{os.path.basename(path)} already exists there. Choose another name; "
                        "an existing vault is never overwritten.", danger=True)
            return None
        return path

    def _busy_elsewhere(self) -> bool:
        return self.manager is not None or self._clone is not None or self._shutting_down

    def unlock(self, path):
        if self._busy_elsewhere():
            return
        if self._unlock_dialog is not None:      # a double-click must not open two dialogs
            return
        if not os.path.isfile(path):
            return self.inform("Vault not found", f"{path} does not exist any more. Right-click it on the "
                               "Home page to remove it from the list.", danger=True)
        self.w.welcome.set_selected(path)
        dlg = dialogs.UnlockDialog(self.w, os.path.basename(path))
        self._unlock_dialog = dlg

        def done(result):
            manager, warning = result
            dlg.done(1)
            self.remember_vault(path)
            self._enter_vault(manager, path, warning)
            if getattr(manager, "gui_rescued", None):
                self.inform("Vault repaired", "The vault did not open normally, but your password was "
                            "right, so it was repaired from its crash-recovery backups ("
                            + ", ".join(manager.gui_rescued) + "). Check your recent changes. The used "
                            "backups were kept next to the vault as *.restored.")

        def failed(msg, tb):
            log_open_failure(msg, tb)
            dlg.fail(friendly_error(msg))

        dlg.submitted.connect(lambda mp, wp: self.run(unlock_vault, path, mp, wp, self.bridge,
                                                      on_done=done, on_error=failed))
        dlg.finished.connect(lambda _r: (self.w.welcome.set_selected(""),
                                         setattr(self, "_unlock_dialog", None)))
        dlg.open()

    def create_vault(self):
        if self._busy_elsewhere():
            return
        path = self._ask_new_vault_path("Create a new vault", "Personal.scaf")
        if not path:
            return
        dlg = dialogs.CreateVaultDialog(self.w, path)

        def submit(mp, wp):
            if os.path.exists(path):
                return dlg.fail(f"{os.path.basename(path)} already exists.")
            self.run(create_vault, path, mp, wp, self.bridge,
                     on_done=lambda res: (dlg.done(1), self.remember_vault(path),
                                          self._enter_vault(res[0], path, res[1])),
                     on_error=lambda msg, tb: (log_open_failure(msg, tb), dlg.fail(friendly_error(msg))))

        dlg.submitted.connect(submit)
        dlg.open()

    def _enter_vault(self, manager, path, warning=""):
        self.manager = manager
        self.vault_path = path
        self.network_warning = warning
        self.folder = "/"
        self.query = ""
        self._hits = None
        self._search_seq += 1
        self.snapshot = []
        self.extra_folders = set()
        self._peers = []
        self._peer_busy = {}
        self._job = None
        self._edit_busy = False
        self.deleted = []
        self._touch()
        ex = self.w.vault.explorer
        ex.search.blockSignals(True)
        ex.search.clear()
        ex.search.blockSignals(False)
        self.w.show_vault(os.path.basename(path))
        self.w.vault.mesh.set_peers([], note="Press Connect to Peer to scan the local network.")
        self._render_files()
        self.refresh_files()
        self.refresh_trusted()
        self._sync_mesh_controls()
        self.clock.start()
        self.refresher.start()
        self._tick()
        if warning:
            self.inform("Offline", warning)
        self._start_defrag_counter()

    # -- clone -----------------------------------------------------------------
    def clone_vault(self):
        if self._busy_elsewhere():
            return
        path = self._ask_new_vault_path("Save the cloned vault as", "Cloned.scaf")
        if not path:
            return
        dlg = dialogs.ClonePeersDialog(self.w)
        clone = {"dialog": dlg, "path": path, "manager": None, "worker": None, "busy": False}
        self._clone = clone

        def prepared(result):
            if self._clone is not clone:            # cancelled while preparing
                return self.run(cancel_clone, *result)
            clone["manager"], clone["worker"] = result
            self._clone_scan()

        def failed(msg, tb):
            print(tb, file=sys.stderr)
            if self._clone is clone:
                dlg.fail(friendly_error(msg))

        dlg.rescanRequested.connect(self._clone_scan)
        dlg.cloneRequested.connect(self._clone_connect)
        dlg.rejected.connect(self._clone_cancelled)
        dlg.open()
        self.run(prepare_clone, path, self.bridge, on_done=prepared, on_error=failed)

    def _clone_scan(self):
        clone = self._clone
        if not clone or not clone["worker"]:
            return
        clone["dialog"].set_scanning()

        def done(peers):
            if self._clone is clone:
                for p in peers:
                    p["subtitle"] = p["problem"] or with_older("Pairing mode", p)
                clone["dialog"].set_peers(peers)

        self.run(scan_peers, clone["worker"], ("PAIR",), on_done=done,
                 on_error=lambda m, tb: self._clone is clone and clone["dialog"].fail(friendly_error(m)))

    def _clone_connect(self, peer):
        clone = self._clone
        if not clone or clone["busy"]:
            return
        clone["busy"] = True
        clone["dialog"].set_busy(f"Connecting to {peer['name']}… Type the PIN there when it asks. A large vault can "
                                 "then take a few minutes to arrive.")

        def done(result, retried=False):
            status, _elapsed = result
            self._close_pin_dialog()
            if status == "UNPAIRED_BY_PEER" and not retried and self._clone is clone:
                # It still trusted this device from an earlier pairing. That first contact only
                # removed the old entry on its side, so the second one is the real pairing.
                return self.run(connect_peer, clone["worker"], peer, on_done=lambda r: done(r, retried=True),
                                on_error=failed)
            clone["busy"] = False
            if self._clone is not clone:
                return
            temp = clone["manager"]
            if getattr(temp, "dek", None):
                clone["dialog"].set_busy("Vault received. Starting services…")
                self.run(finish_clone, temp, clone["worker"], self.bridge,
                         on_done=lambda res: self._clone_finished(clone, res),
                         on_error=lambda m, tb: clone["dialog"].fail(friendly_error(m)))
            else:
                clone["dialog"].fail(CONNECT_RESULTS.get(status) or NOT_STARTED.format(name=peer["name"]))

        def failed(msg, tb):
            self._close_pin_dialog()
            clone["busy"] = False
            print(tb, file=sys.stderr)
            if self._clone is clone:
                clone["dialog"].fail(friendly_error(msg))

        self.run(connect_peer, clone["worker"], peer, on_done=done, on_error=failed)

    def _clone_finished(self, clone, result):
        manager, warning = result
        if self._clone is clone:
            self._clone = None
        clone["dialog"].done(1)
        self.remember_vault(clone["path"])
        self._enter_vault(manager, clone["path"], warning)

    def _clone_cancelled(self):
        clone, self._clone = self._clone, None
        if clone and clone["manager"] is not None:
            self.run(cancel_clone, clone["manager"], clone["worker"])

    # =======================================================================
    # Lock / exit
    # =======================================================================
    def lock(self, reason: str = ""):
        if self.manager is None or self._shutting_down or self._rotating:
            return
        self._save_open_files(lambda: self._shutdown(reason=reason, close_app=False))

    def shutdown_and_close(self) -> bool:
        """MainWindow.closeEvent. True = nothing open, close now. Otherwise lock
        the vault and stop the network off the UI thread, then close for real
        (calling close() from inside closeEvent would be ignored by Qt)."""
        if self._shutting_down:
            return False
        if self.manager is None and self._clone is None and not self._writes:
            return True
        self._save_open_files(lambda: self._shutdown(close_app=True))
        return False

    def _save_open_files(self, proceed):
        """Saves the files that are open for editing, then calls proceed(), which
        locks the vault. If one cannot be saved, the user decides: go back to it
        with the vault still open, or lock and lose its edits."""
        if self._saving_open:
            return
        manager = self.manager
        if manager is None or not manager.is_running:
            return proceed()
        self._saving_open = True
        busy = dialogs.BusyDialog(self.w, "Saving open files", "Saving the files you have open to the vault…")
        busy.open()

        def start():
            if self._writes:                 # a file still being opened or saved
                return QTimer.singleShot(150, start)
            for _session, dlg in self._ghosts.values():
                dlg.hide()
            self.vault_task(save_open_files, manager, [s for s, _dlg in self._ghosts.values()],
                            on_done=saved, on_error=lambda msg, tb: saved([(None, msg)]))

        def saved(unsaved):
            busy.done(1)
            lock = not unsaved or self._lock_without_saving(unsaved)
            self._saving_open = False
            if lock:
                return proceed()
            self._after_lock = None          # Switch Vault or a vault rename that was waiting for the lock
            self._touch()
            for session, dlg in list(self._ghosts.values()):
                dlg.come_back(next((str(exc) for s, exc in unsaved if s is session), ""))
            self.refresh_files()

        start()

    def _lock_without_saving(self, unsaved) -> bool:
        reasons = "\n".join(f"{session['name'] if session else 'Open files'}: {exc}" for session, exc in unsaved)
        dlg = dialogs.ChoiceDialog(
            self.w, "Some edits are not saved",
            "The vault is still open, because these files could not be saved to it. Go back to try again, or "
            f"lock it now and lose their edits.\n\n{reasons}",
            [(None, "Go back", "secondary"), ("lock", "Lock without saving", "danger")], danger=True, default=None)
        dlg.exec()
        return dlg.choice == "lock"

    def _dismiss_dialogs(self):
        """Close every open sheet: the code after each exec() sees a cancel."""
        for dlg in self.w.findChildren(dialogs.SheetDialog):
            if dlg.isVisible() and dlg.closable and not isinstance(dlg, dialogs.EditSessionDialog):
                dlg.reject()

    def _shutdown(self, reason="", close_app=False, locked=False):
        """locked: the backend has already locked the vault (Rotate DEK), so
        only what is left is stopped; lock_vault() is not called again.

        A file that is still open is closed without saving: lock() and
        shutdown_and_close() have saved them (see _save_open_files)."""
        self._shutting_down = True
        for timer in (self.clock, self.refresher, self.pairing_timer):
            timer.stop()
        manager, self.manager = self.manager, None
        clone, self._clone = self._clone, None
        sessions = []
        for session, dlg in self._ghosts.values():
            dlg.done(0)
            sessions.append(session)
        self._ghosts.clear()
        self._close_pin_dialog()
        self._dismiss_dialogs()
        self._forget_vault_view()
        title = "Saving and closing" if close_app else "Locking the vault"
        busy = dialogs.BusyDialog(self.w, title, "Finishing queued vault work, then closing the vault file…")
        busy.open()

        left_over = []

        def work(report=None):
            for session in sessions:
                try:
                    discard_ghost(manager, session)
                except Exception:
                    traceback.print_exc()
                    left_over.append(session["edit"]["ghost_filepath"])
            if clone is not None:
                cancel_clone(clone["manager"], clone["worker"])
            if manager is not None:
                if locked:
                    stop_after_rotate(manager)
                else:
                    shutdown_vault(manager)

        def finish(*_):
            self._shutting_down = False
            busy.done(1)
            if left_over:
                self.inform("Decrypted copies are left", "The vault is locked, but another program still has these "
                            "decrypted copies open, so MonoLog could not delete them. Close them there, then "
                            "delete them yourself.", danger=True, details="\n".join(left_over))
            if close_app:
                self.w.allow_close()
                self.w.close()
                return
            self._job = None
            self._defrag = None
            self.w.vault.title_bar.set_vault("", False)
            self.w.show_welcome()
            self.reload_vault_list()
            after, self._after_lock = self._after_lock, None
            if reason:
                self.inform("Vault locked", reason)
            if after is not None:
                QTimer.singleShot(0, after)

        def failed(msg, tb):
            print(tb, file=sys.stderr)
            finish()
            if not close_app:
                self.inform("Locking finished with an error", msg, danger=True)

        def start():
            if self._writes:                 # let in-flight vault tasks finish first
                QTimer.singleShot(150, start)
                return
            self.run(work, on_done=finish, on_error=failed)

        start()

    def _forget_vault_view(self):
        """On lock, drop everything the hidden vault page still shows: the
        decoded preview image, file names, sizes, uuids and peer data."""
        self.snapshot = []
        self.deleted = []
        self.extra_folders = set()
        self._preview_key = None
        self._previewed = None
        self._peers = []
        self._peer_busy = {}
        self._drop_clip()
        ex = self.w.vault.explorer
        ex.set_preview(None)
        ex.set_rows([], keep_selection=False)
        ex.set_folders([], "/")
        ex.set_breadcrumb("/")
        self.w.vault.file_page.set_info({})
        self.w.vault.file_page.set_vaults([])
        self.w.vault.mesh.set_peers([], note="")
        self.w.vault.mesh.set_trusted([])

    def emergency_shutdown(self):
        """aboutToQuit fallback, in case the window was destroyed without closeEvent."""
        manager, self.manager = self.manager, None
        if manager is not None:
            try:
                shutdown_vault(manager)
            except Exception:
                traceback.print_exc()

    # =======================================================================
    # Timers: progress pop-ups, auto-lock countdown, periodic refresh
    # =======================================================================
    def _tick(self):
        if self.manager is None:
            return
        self._watch_open_files()
        progress = self.manager.progress
        if (self._writes or (isinstance(progress, GuiTransferProgress) and progress.active)
                or self.manager.is_running):
            # Never auto-lock in the middle of work, or while a file is open:
            # locking takes the copy away from the program that edits it, and
            # what is typed there does not count as input here.
            self._touch()
        left = AUTOLOCK_SECONDS - (time.monotonic() - self._last_activity)
        if left <= 0:
            self.lock("The vault locked itself after 10 minutes without input.")
            return
        left = int(left)
        self.w.vault.countdown_text.setText(f"Locks in {left // 60:02d}:{left % 60:02d}")

    def _finish_job(self, job_id):
        """Show the job's card once more, complete, at the moment it ends, so
        even a job that started and ended between two polls gets its card,
        which then lingers CARD_LINGER seconds."""
        if self._job and self._job["id"] == job_id:
            if self._job.get("total"):
                self._job["done"] = self._job["total"]
            self._poll_progress()
            self._job = None

    def _linger(self, card, state, now, finished):
        if state is not None:
            self._card_held[card] = (state, now)
            return state
        held = self._card_held.get(card)
        if held and now - held[1] < CARD_LINGER:
            return finished(held[0])
        self._card_held.pop(card, None)
        return None

    def _dismiss_card(self):
        self._card_dismissed = self._card_key

    def _poll_progress(self):
        clone = self._clone
        if clone and clone["busy"] and clone["manager"] is not None:
            snap = clone["manager"].progress.snapshot()
            if snap["active"] and snap["total"]:
                clone["dialog"].set_note(f"Receiving the vault: {human_size(snap['done'])} of "
                                         f"{human_size(snap['total'])}")
        manager = self.manager
        if manager is None:
            return
        progress = manager.progress
        snap = progress.snapshot() if isinstance(progress, GuiTransferProgress) else None
        now = time.monotonic()
        ex = self.w.vault.explorer

        ingest = None    # (key, header, title, fraction, left, right)
        job = self._job
        encrypting = snap and snap["direction"] == "Encrypting" and snap["active"]
        if encrypting:
            total, done = snap["total"], snap["done"]
            rate = done / max(1e-3, now - snap["started_at"])
            eta = (total - done) / rate if snap["active"] and rate > 0 else None
            files = job.get("files") if job and job["kind"] == "folder" else None
            left = f"{human_size(min(done, total))} of {human_size(total)}" + (f" · {files} files" if files else "")
            title = snap["filename"] if snap["active"] else f"{snap['filename']}: writing the map"
            ingest = (("enc", snap["sequence"]), "Ingesting folder", title,
                      min(1.0, done / total) if total else 1.0, left, fmt_eta(eta))
        elif job:
            frac = min(1.0, job["done"] / job["total"]) if job.get("total") else None
            if job["kind"] == "export":
                ingest = (("job", job["id"]), "Exporting", job["title"], frac,
                          f"{job['done']} of {job['total']} files", "")
            elif job["kind"] == "folder":
                started = snap and snap["sequence"] > job.get("seq0", 0)
                ingest = (("job", job["id"]), "Ingesting folder", job["title"], 1.0 if started else None,
                          "Writing the map and ledger…" if started else f"Reading {job['files']} files…", "")
            else:
                ingest = (("job", job["id"]), "Ingesting files", job["title"], frac,
                          f"{job['done']} of {job['total']} files", "")

        mesh = None
        if snap and snap["direction"] in ("Downloading", "Uploading") and snap["active"]:
            total, done = snap["total"], snap["done"]
            end = now if snap["active"] else snap["ended_at"]
            rate = done / max(1e-3, end - snap["started_at"])
            eta = (total - done) / rate if snap["active"] and rate > 0 else None
            header = "Incoming from peer" if snap["direction"] == "Downloading" else "Sending to peer"
            name = os.path.basename(snap["filename"].rstrip("/")) or snap["filename"]
            mesh = (header, name, min(1.0, done / total) if total else 1.0, f"{human_size(rate)}/s", fmt_eta(eta))

        # A finished card stays CARD_LINGER seconds, full, then goes.
        ingest = self._linger("ingest", ingest, now, lambda s: s[:3] + (1.0,) + s[4:5] + ("Done",))
        mesh = self._linger("mesh", mesh, now, lambda s: s[:2] + (1.0,) + s[3:4] + ("Done",))
        if ingest and ingest[0] != self._card_dismissed:
            self._card_key = ingest[0]
            ex.ingest_card.set_state(*ingest[1:])
            ex.ingest_card.show()
        else:
            ex.ingest_card.hide()
        if mesh:
            ex.mesh_card.set_state(*mesh)
            ex.mesh_card.show()
        else:
            ex.mesh_card.hide()
        # isHidden(), not isVisible(): a child of the hidden overlay is never "visible".
        ex.cards.setVisible(not ex.ingest_card.isHidden() or not ex.mesh_card.isHidden())

    def _periodic_refresh(self):
        if self.manager is None or not self.w.vault_visible():
            return
        if self._rotating:
            return
        tab = self.w.current_tab()
        if tab in ("Home", "View"):
            self.refresh_files()
        elif tab == "Mesh":
            self.refresh_trusted()
        self._update_status()
        self._warn_older_peers()

    def _warn_older_peers(self):
        """Once per run and device, unless the user ticked "Don't show this again" for
        the version it runs. It comes back when that device changes to another old version."""
        worker = self._worker()
        if worker is None or self.dialog_open():
            return
        dismissed = self._settings["older_peers"]
        news = {k: v for k, v in older_peers(worker, dismissed).items() if self._older_told.get(k) != v[1]}
        if not news:
            return
        versions = {k: version for k, (_name, version) in news.items()}
        self._older_told.update(versions)
        dlg = dialogs.OlderPeersDialog(self.w, [f"{name} ({version})" for name, version in news.values()])

        def closed(_result):
            if dlg.dont_show.isChecked():
                dismissed.update(versions)
                self._save_settings()

        dlg.finished.connect(closed)
        dlg.open()

    # =======================================================================
    # Files: listing, navigation, preview
    # =======================================================================
    def refresh_files(self):
        manager = self.manager
        if manager is None or self._snapshot_busy:
            return
        self._snapshot_busy = True
        with_deleted = self._settings["view"]["deleted"]

        def done(result):
            files, deleted = result
            self._snapshot_busy = False
            if self._live(manager) and (files != self.snapshot or deleted != self.deleted):
                self.snapshot = files
                self.deleted = deleted
                if self.query.strip():
                    self._run_search()               # the vault changed: search it again
                else:
                    self._render_files()

        def failed(msg, tb):
            self._snapshot_busy = False
            print(tb, file=sys.stderr)

        self.vault_task(snapshot_view, manager, with_deleted, on_done=done, on_error=failed)

    def _render_files(self):
        view = self._settings["view"]
        deleted = self.deleted if view["deleted"] else ()
        if self.query.strip():
            if self._hits is None:
                return                                 # the search is still running: keep what is shown
            # Search results come from the vault map (SQLite); deleted files are left out.
            rows = folder_rows(self._hits, self.folder, self.query, (), ())
        else:
            rows = folder_rows(self.snapshot, self.folder, self.query, self.extra_folders, deleted)
        rows = arrange_rows(rows, view["sort"], view["desc"], view["group"])
        ex = self.w.vault.explorer
        ex.set_breadcrumb(self.folder)
        ex.set_rows(rows)
        ex.set_folders(all_folders(self.snapshot, self.extra_folders, deleted), self.folder)
        self._update_status()

    def navigate(self, folder: str):
        self.folder = folder if folder.endswith("/") else folder + "/"
        self.query = ""
        self._hits = None
        self._search_timer.stop()
        ex = self.w.vault.explorer
        ex.search.blockSignals(True)
        ex.search.clear()
        ex.search.blockSignals(False)
        ex.clear_selection()
        self._render_files()

    def activate(self, payload: dict):
        if payload["kind"] == "deleted":
            return self.notify("That file is deleted. Right-click it and choose Restore to bring it back.")
        if payload["kind"] == "folder":
            self.navigate(payload["path"])
        else:
            self._open_file(payload)

    def _search(self, text: str):
        """Typing in the search box: searches after a short pause."""
        self.query = text
        if not text.strip():
            self._search_timer.stop()
            self._search_seq += 1                    # drop a search still on its way
            self._hits = None
            self._render_files()
            return
        self._search_timer.start()

    def _search_now(self, text: str):
        """Enter or the magnifier."""
        self.query = text
        self._search_timer.stop()
        if text.strip():
            self._run_search()
        else:
            self._search("")

    def _run_search(self):
        manager = self.manager
        text, folder = self.query, self.folder
        if manager is None or not text.strip():
            return
        self._search_seq += 1
        seq = self._search_seq

        def done(hits):
            if seq == self._search_seq and self._live(manager) and text == self.query:
                self._hits = hits
                self._render_files()

        self.vault_task(search_files, manager, folder, text, on_done=done)

    def _selection(self):
        """The selected live files and folders (soft-deleted rows are left out:
        only Restore works on those)."""
        return [p for p in self.w.vault.explorer.selected_payloads() if p["kind"] != "deleted"]

    def _selection_changed(self):
        self._update_status()
        self.preview_debounce.start()

    def _update_status(self):
        if self.manager is None:
            return
        v = self.w.vault
        tab = self.w.current_tab()
        if tab == "Mesh":
            n = len(self._peers)
            left = [f"{n} peer{'s' if n != 1 else ''} in range" if self._peers else "No scan yet"]
        elif tab in ("File", "Settings"):
            left = [os.path.basename(self.vault_path)]
        else:
            rows = v.explorer.row_count()
            left = [f"{rows} item{'s' if rows != 1 else ''}"]
            if self.query.strip() and self._hits is not None:
                left = [f"{rows} match{'es' if rows != 1 else ''} for \u201c{self.query.strip()}\u201d"]
            sel = self.w.vault.explorer.selected_payloads()
            if sel:
                left.append(f"{len(sel)} selected, {human_size(sum(p.get('size', 0) for p in sel))}")
            text, until = self._notice
            if text and time.monotonic() < until:
                left.append(text)
        worker = getattr(self.manager, "worker", None)
        devices = worker.peers.get_vault_peers(worker.vault_id) if worker else []
        trusted = len(devices)
        right = ["!Offline: the network did not start"] if self.network_warning else []
        outdated = sum(1 for d in devices if worker.discovery.problem_with(d["ml_dsa_hash"]))
        if outdated:
            right.append(f"!{outdated} device{'s' if outdated != 1 else ''} can't sync: update needed (see Mesh)")
        if self._defrag is not None and self._defrag["enabled"]:
            when = defrag_text(self._defrag, time.time())
            right.append("Defrag due" if when == "Due now" else "Next defrag " + when[0].lower() + when[1:])
        right += [f"Auto-Sync: {'Running' if self._auto_sync_on() else 'Paused'}",
                  f"Pairing Mode: {'On' if worker and worker.pairing_mode else 'Off'}",
                  f"{trusted} trusted device{'s' if trusted != 1 else ''}"]
        v.status.set_left(left)
        # When the bar is short of room: the defrag countdown goes first, then
        # the trusted count, then Pairing Mode. Warnings and Auto-Sync stay.
        drop = [i for i, t in enumerate(right) if t.startswith(("Next defrag", "Defrag due"))]
        drop += [len(right) - 1, len(right) - 2]
        v.status.set_right(right, drop)

    def notify(self, text: str, seconds: float = 8.0):
        """A short result message that survives the file-list refresh that
        usually follows it (a plain set_left() would be overwritten)."""
        self._notice = (text, time.monotonic() + seconds)
        self._update_status()
        QTimer.singleShot(int(seconds * 1000) + 50, self._update_status)

    def _update_preview(self):
        ex = self.w.vault.explorer
        sel = ex.selected_payloads()
        self._preview_key = None
        self._previewed = sel[0] if len(sel) == 1 else None
        if len(sel) != 1:
            ex.set_preview(None)
            return
        p = sel[0]
        if p["kind"] == "deleted":
            ex.set_preview({"name": p["name"], "rows": [
                ("Size", human_size(p["size"]), None),
                ("Deleted", fmt_time(p["deleted"]) or "-", None),
                ("Path", p["vault_path"], None),
                ("Restore", "Right-click > Restore", None),
            ]})
            return
        if p["kind"] == "folder":
            ex.set_preview({"name": p["name"], "renamable": True, "rows": [
                ("Files", str(p["files"]), None),
                ("Size", human_size(p["size"]), None),
                ("Modified", fmt_time(p["latest"]) or "-", None),
                ("Path", p["path"], None),
            ]})
            return
        label, dot = SYNC_VIEW.get(p["state"], ("Unknown", "dot_pending.svg"))
        ex.set_preview({"name": p["name"], "renamable": True,
                        "extension": VaultDatabase.file_extension(p["name"]), "rows": [
            ("Size", human_size(p["size"]), None),
            ("Modified", fmt_time(p["v_ts"]), None),
            ("Sync", label, dot),
            ("UUID", fmt_uuid(p["uuid"]), None),
        ]})
        manager = self.manager
        ext = os.path.splitext(p["name"])[1].lower()
        if manager is None or ext not in IMAGE_EXTS or p["size"] > IMAGE_PREVIEW_LIMIT:
            return
        key = (p["uuid"], p["v_ts"])
        self._preview_key = key

        def show(data):
            try:
                if self._preview_key == key and self._live(manager):
                    pixmap = QPixmap()
                    if pixmap.loadFromData(data):          # bytearray, no extra copy
                        ex.set_thumbnail(pixmap)     # keeps only a 266x168 scaled copy
            finally:
                wipe(data)

        self.vault_task(load_preview, manager, p["uuid"], p["v_ts"], on_done=show,
                        on_error=lambda m, tb: print(tb, file=sys.stderr))

    def _tab_changed(self, name: str):
        if self.manager is None:
            return
        if name == "Mesh":
            self._sync_mesh_controls()
            self.refresh_trusted()
        elif name == "Settings":
            self.w.vault.settings_page.set_theme(self._settings["theme"])
            self._sync_defrag_ui()
        elif name in ("Home", "View"):
            self.refresh_files()
        self._update_status()

    # =======================================================================
    # Files: ingest (drag and drop, ribbon, context menu)
    # =======================================================================
    def pick_files(self):
        if self.manager is None or self._refused_while_open():
            return
        paths, _ = QFileDialog.getOpenFileNames(self.w, "Ingest files into " + self.folder)
        if paths:
            self.ingest_paths(paths)

    def pick_folder(self):
        if self.manager is None or self._refused_while_open():
            return
        path = QFileDialog.getExistingDirectory(self.w, "Ingest a folder into " + self.folder)
        if path:
            self.ingest_paths([path])

    def ingest_paths(self, paths):
        manager = self.manager
        if manager is None or self._shutting_down or not paths or self._refused_while_open():
            return
        if self.w.current_tab() != "Home":
            self.w.vault.tabs["Home"].setChecked(True)
        folder = self.folder
        self.vault_task(plan_ingest, manager, list(paths), folder,
                        on_done=lambda items: self._confirm_ingest(manager, items))

    def _confirm_ingest(self, manager, items):
        if not self._live(manager):
            return
        usable = [i for i in items if (i["kind"] == "file" and not i["too_long"]) or
                  (i["kind"] == "folder" and i["files"])]
        too_long = sum(1 for i in items if i["kind"] == "file" and i["too_long"]) + \
            sum(i["too_long"] for i in items if i["kind"] == "folder")
        limit = VaultDatabase.MAX_PATH_BYTES
        if not usable:
            return self.inform("Nothing to ingest", f"Every path would exceed the {limit}-byte limit."
                               if too_long else "The dropped folders have no files.")
        clashes = [i["target"] for i in usable if i["kind"] == "file" and i["clash"]]
        for i in usable:
            if i["kind"] == "folder":
                clashes += i["clashes"]
        note = f"\n\n{too_long} path(s) are over the {limit}-byte limit and are skipped." if too_long else ""
        keep_both = False
        if clashes:
            dlg = dialogs.ChoiceDialog(
                self.w, "Already in the vault",
                f"{len(clashes)} of these already exist here, for example {clashes[0]}.\n\n"
                f"Overwrite them as new versions, or keep both (the new copies get a ' (1)' suffix)?{note}",
                [(None, "Cancel", "secondary"), ("keep", "Keep both", "secondary"),
                 ("overwrite", "Overwrite", "primary")])
            dlg.exec()
            if dlg.choice is None:
                return
            keep_both = dlg.choice == "keep"
        elif too_long and not self.confirm("Some paths are too long", f"{note.strip()} Ingest the rest?", "Ingest"):
            return
        if not self._live(manager):                 # locked while the question was open
            return
        self._start_ingest(manager, usable, keep_both)

    def _start_ingest(self, manager, items, keep_both):
        job_id = time.monotonic()
        files = [i for i in items if i["kind"] == "file"]
        first = (files or items)[0]
        progress = manager.progress
        self._job = {"id": job_id, "kind": "files" if files else "folder", "title": first["name"],
                     "done": 0, "total": len(files), "files": first.get("files"),
                     "seq0": progress.sequence if isinstance(progress, GuiTransferProgress) else 0}
        self._card_dismissed = None

        def on_progress(info):
            if self._job and self._job["id"] == job_id:
                self._job.update(info)

        def done(summary):
            self._finish_job(job_id)
            if not self._live(manager):
                return
            self.refresh_files()
            rate = summary["bytes"] / (1024 * 1024) / summary["elapsed"] if summary["elapsed"] else 0.0
            self.w.vault.status.set_left([f"Ingested {summary['total'] - summary['failed']} file(s) in {summary['elapsed']:.2f} s "
                                          f"({rate:.1f} MB/s), {summary['added']} new"])
            if summary["failed"]:
                self.inform("Ingest finished with errors", f"{summary['failed']} file(s) could not be added.",
                            danger=True, details=error_list(summary["errors"]))

        def failed(msg, tb):
            self._job = None
            self._task_failed(msg, tb)

        self.vault_task(run_ingest, manager, items, keep_both, on_done=done, on_error=failed,
                        on_progress=on_progress)

    # =======================================================================
    # Files: new folder, open, export, delete, rename, properties, sync policy
    # =======================================================================
    def new_folder(self):
        if self.manager is None:
            return
        dlg = dialogs.TextInputDialog(self.w, "New Folder", "A vault folder exists once a file is in it. "
                                      "Drop files into it after creating it.", "Folder name", "New folder",
                                      ok_text="Create")
        if not dlg.exec() or self.manager is None:
            return
        name = dlg.value().replace("\\", "/").strip("/")
        if not name:
            return
        path = self.folder + name + "/"
        if not cli.fits_path_limit(path + "x"):
            return self.inform("New Folder", f"That path is longer than {VaultDatabase.MAX_PATH_BYTES} bytes.",
                               danger=True)
        path = VaultDatabase._normalize_paths(path + "x")[0][:-1]
        self.extra_folders.add(path)
        self.navigate(path)

    def open_selected(self):
        sel = self._selection()
        if len(sel) == 1:
            self.activate(sel[0])

    def _refused_while_open(self) -> bool:
        """True, with a message, while a file is open for editing. The skewer
        refuses the operation anyway (VaultManager.is_running); asking first
        saves the user from answering its questions for nothing."""
        manager = self.manager
        if manager is None or not manager.is_running:
            return False
        names = ", ".join(os.path.basename(path) for path in manager.open_files())
        self.inform("Close the open file first", f"Open for editing: {names}\n\nSave it to the vault or close it, "
                    "then try again. Until then the vault only syncs.")
        return True

    def _open_file(self, payload):
        manager = self.manager
        if manager is None:
            return
        for session, dlg in self._ghosts.values():
            if session["edit"]["uuid"] == payload["uuid"]:
                dlg.raise_()
                return self.notify(f"{session['name']} is already open")
        if self._edit_busy or (self._job and self._job["kind"] in ("files", "folder")):
            # An open file would refuse what is left of it.
            return self.notify("Files are still being added. Open this one when that is finished")

        def opened(session):
            if not self._live(manager):              # locked while decrypting: shred it now
                return self.run(discard_ghost, manager, session)
            dlg = dialogs.EditSessionDialog(self.w, session["name"], openwatch.SUPPORTED,
                                            self._settings["save_on_close"])
            dlg.autoSaveChanged.connect(self._set_save_on_close)
            key, path = id(session), session["edit"]["virtual_path"]
            self._ghosts[key] = (session, dlg)

            def saved(saved_as):
                self._ghosts.pop(key, None)
                if not self._live(manager):
                    return
                self.refresh_files()
                if saved_as in (None, path):
                    return self.w.vault.status.set_left([f"Saved {session['name']} as a new version" if saved_as else
                                                         f"Closed {session['name']}, no new edits to save"])
                self.inform("Saved under another name", f"Another device changed {session['name']} while it was "
                            f"open here. Your edits are saved as {saved_as}")

            def still_open(message, tb):             # nothing is lost: the copy is still there
                print(tb, file=sys.stderr)
                if self._live(manager):
                    self.refresh_files()
                    dlg.come_back(message)

            dlg.saveRequested.connect(lambda: self.vault_task(
                save_ghost, manager, session, on_done=saved, on_error=still_open))
            dlg.discardRequested.connect(lambda: self.vault_task(
                discard_ghost, manager, session, on_done=lambda _r: self._ghosts.pop(key, None), on_error=still_open))
            dlg.show()

        self.vault_task(open_ghost, manager, payload["uuid"], payload["v_ts"], on_done=opened)

    def _set_save_on_close(self, on: bool):
        self._settings["save_on_close"] = on
        self._save_settings()
        for _session, dlg in self._ghosts.values():
            dlg.set_auto_save(on)

    def _watch_open_files(self):
        """The automatic save, called once a second: looks at each open file every
        second time, and saves it as Save to vault does once its program has closed it."""
        if not self._settings["save_on_close"] or not openwatch.SUPPORTED:
            return
        for session, dlg in list(self._ghosts.values()):
            session["pause"] = not session.get("pause", True)
            if session["pause"] or dlg.failed or dlg.isHidden():       # hidden: it is being saved or closed
                continue
            state = session["watch"].look()
            if state == openwatch.CLOSED:
                dlg.save()
            else:
                dlg.show_state(unsure=state == openwatch.UNSURE)

    def _files_under(self, payloads):
        """(uuid, v_ts, vault path, path relative to the current folder) for the
        selected files and every file inside the selected folders."""
        out, seen = [], set()
        for p in payloads:
            if p["kind"] == "file":
                candidates = [f for f in self.snapshot if f["uuid"] == p["uuid"]]
            else:
                candidates = [f for f in self.snapshot if f["path"].startswith(p["path"])]
            for f in candidates:
                if f["uuid"] not in seen:
                    seen.add(f["uuid"])
                    rel = f["path"][len(self.folder):] if f["path"].startswith(self.folder) else f["path"].lstrip("/")
                    out.append((f["uuid"], f["v_ts"], f["path"], rel))
        return out

    def export_selected(self):
        manager = self.manager
        sel = self._selection()
        if manager is None or not sel:
            return
        entries = self._files_under(sel)
        if not entries:
            return self.inform("Export", "There are no files in that selection.")
        dest = QFileDialog.getExistingDirectory(self.w, "Export to")
        if not dest or not self._live(manager):
            return
        job_id = time.monotonic()
        self._job = {"id": job_id, "kind": "export", "title": os.path.basename(entries[0][3]),
                     "done": 0, "total": len(entries)}
        self._card_dismissed = None

        def on_progress(info):
            if self._job and self._job["id"] == job_id:
                self._job.update(info)

        def done(written):
            self._finish_job(job_id)
            if self._live(manager):
                self.w.vault.status.set_left([f"Exported {len(written)} file(s) to {dest}"])

        def failed(msg, tb):
            self._job = None
            self._task_failed(msg, tb)

        self.vault_task(run_export, manager, [(u, t, rel) for u, t, _p, rel in entries], dest,
                        on_done=done, on_error=failed, on_progress=on_progress)

    def delete_selected(self):
        manager = self.manager
        sel = self._selection()
        if manager is None or not sel or self._refused_while_open():
            return
        empty = [p["path"] for p in sel if p["kind"] == "folder" and p["files"] == 0]
        entries = [(u, t, path) for u, t, path, _rel in self._files_under(sel)]
        if entries:
            sample = "\n".join(path for _u, _t, path in entries[:6])
            more = f"\n… and {len(entries) - 6} more" if len(entries) > 6 else ""
            if not self.confirm("Move to Recycle Bin", f"{len(entries)} file(s) will be deleted. The delete "
                                f"also reaches your synced devices.\n\n{sample}{more}", "Delete", danger=True):
                return
        for path in empty:
            self.extra_folders = {f for f in self.extra_folders if not f.startswith(path)}
        if not entries:
            return self._render_files()
        if not self._live(manager):
            return

        def done(result):
            ok, failed, errors = result
            if not self._live(manager):
                return
            self.refresh_files()
            self.notify(f"Deleted {ok} file(s). File > Restore Deleted Files… brings them back.")
            if failed:
                self.inform("Delete finished with errors", f"{failed} file(s) could not be deleted.",
                            danger=True, details=error_list(errors))

        self.vault_task(run_delete, manager, entries, on_done=done)

    def rename_from_preview(self, value: str):
        """The name typed into the preview pane's title (double-click it). It
        renames the file the preview showed, even if a click elsewhere (which
        ends the editing) is already changing the selection."""
        item = self._previewed
        if item is not None and item["kind"] in ("file", "folder"):
            self.rename_selected(value, item)

    def rename_selected(self, typed=None, item=None):
        """Rename (F2, the ribbon, the context menu) asks for the new name;
        typed is a name already entered in the preview pane."""
        manager = self.manager
        sel = [item] if item is not None else self._selection()
        if manager is None:
            return
        if len(sel) != 1:
            return self.notify("Select one file or folder to rename")
        if self._refused_while_open():
            return
        p = sel[0]

        def ask(*args, **kwargs):
            if typed is not None:
                return typed
            dlg = dialogs.TextInputDialog(self.w, *args, **kwargs)
            return dlg.value() if dlg.exec() else None

        parent = p["path"].rstrip("/").rsplit("/", 1)[0] + "/"
        limit = VaultDatabase.MAX_PATH_BYTES
        if p["kind"] == "file":
            ext = VaultDatabase.file_extension(p["name"])
            value = ask("Rename", "Only the name changes: the extension stays. A name containing '/' moves "
                        "the file; start it with '/' for a path from the vault root.", "New name", p["name"],
                        ok_text="Rename", extension=ext)
            if value is None or not self._live(manager):
                return
            value = value.replace("\\", "/")
            new_path = value if value.startswith("/") else parent + value
            if not VaultDatabase.keeps_extension(p["path"], new_path):
                return self.inform("Rename", f"Renaming cannot change a file's extension ({ext or 'none'}).",
                                   danger=True)
            if not cli.fits_path_limit(new_path):
                return self.inform("Rename", f"That path is longer than {limit} bytes.", danger=True)
            new_path = VaultDatabase._normalize_paths(new_path)[0]
            if new_path == p["path"]:
                return
            self.vault_task(run_rename_file, manager, p["uuid"], p["v_ts"], new_path,
                            on_done=lambda final: self._live(manager) and (
                                self.refresh_files(), self.notify(f"Renamed to {final}")))
            return

        raw = ask("Rename folder", "Every file in the folder is renamed. Start with '/' to move the folder "
                  "elsewhere in the vault.", "New name", p["name"], ok_text="Rename")
        if raw is None or not self._live(manager):
            return
        raw = raw.replace("\\", "/")
        value = raw.strip("/")
        new_dir = ("/" + value + "/") if raw.startswith("/") else (parent + value + "/")
        old_dir = p["path"]
        if new_dir == old_dir:
            return
        if new_dir.startswith(old_dir):
            return self.inform("Rename folder", "A folder cannot be moved inside itself.", danger=True)
        if p["files"] == 0:                         # a UI-only folder: nothing in the vault to rename
            self.extra_folders = {new_dir + f[len(old_dir):] if f.startswith(old_dir) else f
                                  for f in self.extra_folders}
            return self._render_files()

        def planned(info):
            if not self._live(manager):
                return
            if info["too_long"]:
                return self.inform("Rename folder", f"{info['too_long']} path(s) would exceed {limit} bytes. "
                                   "Nothing was renamed.", danger=True)
            if info["clashes"] and not self.confirm(
                    "Names already taken", f"{info['clashes']} name(s) already exist in {new_dir}; those get "
                    "a ' (1)' suffix. Rename anyway?", "Rename"):
                return
            if not self._live(manager):
                return
            self.vault_task(run_rename_folder, manager, info["plan"], on_done=renamed)

        def renamed(result):
            ok, errors = result
            if not self._live(manager):
                return
            self.refresh_files()
            self.notify(f"Renamed {ok} file(s): {old_dir} -> {new_dir}")
            self._report_errors("Rename finished with errors", "renamed", errors)

        self.vault_task(plan_rename_folder, manager, old_dir, new_dir, on_done=planned)

    # -- Cut / Copy / Paste (Ctrl+X / Ctrl+C / Ctrl+V) -----------------------------
    def clip_selection(self, mode: str):
        """Remembers the selection inside MonoLog. The system clipboard only gets
        a random token that says "MonoLog has something": no file names leave
        the app, so other programs never see what is in the vault."""
        sel = self._selection()
        if self.manager is None or not sel:
            return
        entries = [(u, rel) for u, _t, _p, rel in self._files_under(sel)]
        if not entries:
            return self.notify("There are no files in that selection")
        token = os.urandom(16).hex()
        self._clip = {"token": token, "mode": mode, "vault": self.vault_path, "entries": entries,
                      "folders": [p["path"] for p in sel if p["kind"] == "folder"]}
        data = QMimeData()
        data.setData(editing.MIME_TYPE, token.encode("ascii"))
        QApplication.clipboard().setMimeData(data)
        n = len(entries)
        self.notify(f"{'Cut' if mode == 'cut' else 'Copied'} {n} file{'s' if n != 1 else ''}. "
                    "Press Ctrl+V in the folder to paste.")

    def _drop_clip(self):
        clip, self._clip = self._clip, None
        if clip is None:
            return
        board = QApplication.clipboard()
        data = board.mimeData()
        if data is not None and data.hasFormat(editing.MIME_TYPE) and \
                bytes(data.data(editing.MIME_TYPE)).decode("ascii", "replace") == clip["token"]:
            board.clear()

    def paste(self):
        manager = self.manager
        if manager is None or self._shutting_down or self._refused_while_open():
            return
        data = QApplication.clipboard().mimeData()
        clip = self._clip
        if data is not None and data.hasFormat(editing.MIME_TYPE):
            token = bytes(data.data(editing.MIME_TYPE)).decode("ascii", "replace")
            if clip and clip["token"] == token and same_path(clip["vault"], self.vault_path):
                return self._paste_internal(manager, clip)
            return self.notify("Those files were cut or copied in another vault or window; "
                               "use Export and Ingest to move files between vaults")
        if data is not None and data.hasUrls():
            paths = [u.toLocalFile() for u in data.urls() if u.isLocalFile()]
            if paths:
                return self.ingest_paths(paths)
        self.notify("Nothing to paste")

    def _paste_internal(self, manager, clip):
        folder = self.folder
        if clip["mode"] == "cut" and any(folder.startswith(f) for f in clip["folders"]):
            return self.inform("Paste", "A folder cannot be moved inside itself.", danger=True)
        targets = [(u, VaultDatabase._normalize_paths(folder + rel)[0]) for u, rel in clip["entries"]]
        too_long = sum(1 for _u, t in targets if not cli.fits_path_limit(t))
        if too_long:
            return self.inform("Paste", f"{too_long} path(s) would be longer than "
                               f"{VaultDatabase.MAX_PATH_BYTES} bytes. Nothing was pasted.", danger=True)
        if clip["mode"] == "cut":
            self._clip = None
            QApplication.clipboard().clear()
            self._run_edit(editing.run_moves, targets,
                           lambda r: f"Moved {len(r)} file{'s' if len(r) != 1 else ''} to {folder}")
            return
        taken = {f["path"] for f in self.snapshot}
        copies = []
        for uuid, target in targets:
            target = copy_name(target, taken)
            taken.add(target)
            copies.append((uuid, target))
        self._run_edit(editing.run_copies, copies,
                       lambda r: f"Pasted {len(r)} cop{'ies' if len(r) != 1 else 'y'} into {folder}")

    def _run_edit(self, fn, arg, message):
        manager = self.manager
        if self._edit_busy:
            return self.notify("Still working on the last paste…")
        self._edit_busy = True

        def done(result):
            changed, errors = result
            self._edit_busy = False
            if not self._live(manager):
                return
            self.refresh_files()
            self.notify(message(changed))
            self._report_errors("Finished with errors", "moved" if fn is editing.run_moves else "copied", errors)

        def failed(msg, tb):
            self._edit_busy = False
            self._task_failed(msg, tb)

        self.vault_task(fn, manager, arg, on_done=done, on_error=failed)

    # -- Zoom (Ctrl + / Ctrl - / Ctrl 0) -------------------------------------------
    def zoom(self, step: int):
        """Every level fits: the window rearranges itself (see window.py and zoom.py)."""
        current = self._settings.get("zoom") or 1.0
        i = ZOOM_LEVELS.index(current) if current in ZOOM_LEVELS else ZOOM_LEVELS.index(1.0)
        i = ZOOM_LEVELS.index(1.0) if step == 0 else max(0, min(len(ZOOM_LEVELS) - 1, i + step))
        level = ZOOM_LEVELS[i]
        if level != current:
            ui_zoom.set_factor(level)
            self._settings["zoom"] = level
            self._save_settings()
        self.notify(f"Zoom {round(level * 100)}%", seconds=3)

    def _save_settings(self):
        try:
            save_settings(self._settings)
        except OSError as exc:                   # a read-only profile: zoom just isn't remembered
            print(f"[gui] could not save settings: {exc}", file=sys.stderr)

    def set_theme(self, mode: str, colour: str):
        """Appearance in Settings: applies at once, to Home and every vault."""
        self._settings["theme"] = ui_theme.normalise({"mode": mode, "colour": colour})
        ui_theme.apply(self._settings["theme"]["mode"], self._settings["theme"]["colour"])
        self.w.vault.settings_page.set_theme(self._settings["theme"])
        self._save_settings()

    def show_shortcuts(self):
        width = max(len(k) for k, _ in SHORTCUTS)
        text = "\n".join(f"{k.ljust(width)}    {v}" for k, v in SHORTCUTS)
        dlg = dialogs.MessageDialog(self.w, "Keyboard Shortcuts", "Shortcuts that work in MonoLog:",
                                    details=text)
        dlg.exec()

    # -- vault maintenance (File menu / Organize group) ------------------------
    def change_password(self):
        manager = self.manager
        if manager is None or self._refused_while_open():
            return
        dlg = dialogs.ChangePasswordDialog(self.w, os.path.basename(self.vault_path))

        def submit(old_mp, old_wp, new_mp, new_wp):
            if not self._live(manager):
                return dlg.done(0)
            self.vault_task(run_change_password, manager, old_mp, old_wp, new_mp, new_wp,
                            on_done=lambda _ok: (dlg.done(1), self.notify("Vault password changed"),
                                                 self.inform("Password changed", "Use the new master password "
                                                             "and PIN the next time you open this vault.")),
                            on_error=lambda msg, tb: (print(tb, file=sys.stderr), dlg.fail(msg)))

        dlg.submitted.connect(submit)
        dlg.open()

    def defragment(self):
        """File page > Defrag now (and the CLI's option 7)."""
        manager = self.manager
        if manager is None or self._refused_while_open():
            return

        def ask(deleted):
            if not self._live(manager):
                return
            gone = (f"{len(deleted)} deleted file(s) and every older version are removed for good: they "
                    "can no longer be restored." if deleted else
                    "Older versions of files are removed for good.")
            if not self.confirm("Defragment vault", "Rewrites the vault without the space taken by deleted "
                                "files and old versions. " + gone + " Large vaults take a while; keep MonoLog "
                                "open until it finishes.", "Defragment", danger=bool(deleted)):
                return
            self._run_defragment(manager)

        self.vault_task(list_deleted, manager, on_done=ask)

    def _run_defragment(self, manager, auto: bool = False):
        self.notify("Defragmenting…", 600)

        def done(sizes):
            before, after = sizes
            if not self._live(manager):
                return
            if self._defrag is not None:             # a defragment, by hand or automatic, restarts the count
                self._defrag["last"] = time.time()
                self._save_settings()
                self._sync_defrag_ui()
            self.refresh_files()
            self.notify(f"{'Automatic defragment' if auto else 'Defragmented'}: "
                        f"{human_size(before)} -> {human_size(after)}")
            self.refresh_file_page()

        def failed(msg, tb):
            print(tb, file=sys.stderr)
            self.notify("")
            self.inform("Defragment vault", friendly_error(msg), danger=True)

        self.vault_task(run_defragment, manager, on_done=done, on_error=failed)

    # -- automatic defragment (Settings > General > Maintenance) ------------------
    def _start_defrag_counter(self):
        self._defrag_postponed = False
        self._defrag_running = False
        now = time.time()
        self._defrag, new = defrag_entry(self._settings, self.vault_path, now)
        if new:
            self._save_settings()
        self._sync_defrag_ui()
        if defrag_due(self._defrag, now):
            QTimer.singleShot(1200, self._auto_defragment)

    def _defrag_tick(self):
        """Every minute while a vault is open: keeps the countdown current and
        runs the automatic defragment once it falls due (intervals can be as
        short as an hour). Waits while anything else is running, a file is open for
        editing or a dialog is open; after Later it waits for the next open."""
        if self.manager is None or self._defrag is None:
            return
        self._sync_defrag_ui()
        self._update_status()
        if self._defrag_postponed or self._defrag_running or not defrag_due(self._defrag, time.time()):
            return
        if self._writes or self._job is not None or QApplication.activeModalWidget() is not None:
            return
        self._auto_defragment()

    def _auto_defragment(self):
        """Runs at once when the Recycle Bin is empty; when it has files (which
        a defragment removes for good) it asks first, and Later asks again the
        next time the vault opens."""
        manager = self.manager
        if manager is None or self._defrag is None or not defrag_due(self._defrag, time.time()):
            return
        if self._defrag_running or manager.is_running:
            return
        self._defrag_running = True

        def check(deleted):
            self._defrag_running = False
            if not self._live(manager) or manager.is_running:
                return
            if deleted and not self.confirm(
                    "Automatic defragment",
                    f"This vault is due its automatic defragment (every {defrag_interval(self._defrag)}). It "
                    f"would remove the {len(deleted)} file(s) in the Recycle Bin for good, with older versions "
                    "of files. Restore anything you still need first, or defragment now.",
                    "Defragment now", danger=True):
                self._defrag_postponed = True
                self.notify("Automatic defragment postponed until this vault opens again")
                return
            if self._live(manager):
                self._run_defragment(manager, auto=True)

        def failed(message, _tb):
            self._defrag_running = False

        self.vault_task(list_deleted, manager, on_done=check, on_error=failed)

    def set_defrag_settings(self, enabled: bool, hours: int, unit: str = "days"):
        if self._defrag is None:
            return
        self._defrag["enabled"] = bool(enabled)
        self._defrag["hours"] = max(1, min(DEFRAG_MAX_HOURS, int(hours)))
        self._defrag["unit"] = unit if unit in ("hours", "days") else "days"
        self._save_settings()
        self._sync_defrag_ui()
        self._update_status()

    def _sync_defrag_ui(self):
        entry = self._defrag
        if entry is None:
            return
        now = time.time()
        self.w.vault.settings_page.set_defrag(entry["enabled"], entry["hours"], entry["unit"],
                                              f"Every {defrag_interval(entry)}. Next: {defrag_text(entry, now)}. "
                                              f"Counted from {fmt_time(entry['last'])}.")
        self.w.vault.file_page.row_defrag.set_sub(defrag_text(entry, now))

    def restore_deleted(self):
        manager = self.manager
        if manager is None or self._refused_while_open():
            return

        def show(items):
            if not self._live(manager):
                return
            dlg = dialogs.RestoreDeletedDialog(self.w, items, human_size, fmt_time)
            if not dlg.exec() or not self._live(manager):
                return
            chosen = dlg.selected()
            if chosen:
                self.vault_task(run_restore, manager, chosen, on_done=restored)

        def restored(result):
            ok, errors = result
            if not self._live(manager):
                return
            self.refresh_files()
            self.notify(f"Restored {ok} file(s)")
            self._report_errors("Restore finished with errors", "restored", errors)

        self.vault_task(list_deleted, manager, on_done=show)

    def restore_items(self, payloads):
        """Right-click > Restore on soft-deleted rows (View > Show Soft-Deleted)."""
        manager = self.manager
        if manager is None or not payloads or self._refused_while_open():
            return
        items = [{"uuid": p["uuid"], "v_ts": p["v_ts"]} for p in payloads]

        def restored(result):
            ok, errors = result
            if not self._live(manager):
                return
            self.refresh_files()
            self.notify(f"Restored {ok} file{'s' if ok != 1 else ''}")
            self._report_errors("Restore finished with errors", "restored", errors)

        self.vault_task(run_restore, manager, items, on_done=restored)

    def move_selection_to(self, dest: str):
        """Files dropped on a folder of the navigation pane: moved there through
        the skewer, as Cut and Paste does."""
        manager = self.manager
        sel = self._selection()
        if manager is None or not sel or self._shutting_down or self._refused_while_open():
            return
        dest = dest if dest.endswith("/") else dest + "/"
        folders = [p["path"] for p in sel if p["kind"] == "folder"]
        if any(dest.startswith(f) for f in folders):
            return self.inform("Move", "A folder cannot be moved inside itself.", danger=True)
        entries = [(u, rel) for u, _t, path, rel in self._files_under(sel)
                   if VaultDatabase._normalize_paths(dest + rel)[0] != path]
        if not entries:
            return self.notify("Those items are already in that folder")
        targets = [(u, VaultDatabase._normalize_paths(dest + rel)[0]) for u, rel in entries]
        too_long = sum(1 for _u, t in targets if not cli.fits_path_limit(t))
        if too_long:
            return self.inform("Move", f"{too_long} path(s) would be longer than "
                               f"{VaultDatabase.MAX_PATH_BYTES} bytes. Nothing was moved.", danger=True)
        self._run_edit(editing.run_moves, targets,
                       lambda r: f"Moved {len(r)} file{'s' if len(r) != 1 else ''} to {dest}")

    # -- View tab ------------------------------------------------------------------
    def _apply_view_settings(self):
        view = self._settings["view"]
        v = self.w.vault
        v.view_ribbon.set_state(view)
        ex = v.explorer
        ex.set_style(view["style"])
        ex.set_preview_open(view["preview"], by_hand=False)
        ex.set_nav_visible(view["nav"])
        ex.set_checkboxes(view["checkboxes"])

    def _view_changed(self, name: str, value):
        view = self._settings["view"]
        if view.get(name) == value:
            return
        view[name] = value
        self._settings["view"] = normalise_view(view)
        self._save_settings()
        if name == "deleted":
            if value:
                self.refresh_files()
            else:
                self.deleted = []
                self._render_files()
        elif name in ("sort", "desc", "group", "nav"):
            self._render_files()

    # -- File page ---------------------------------------------------------------
    def refresh_file_page(self):
        manager = self.manager
        if manager is None:
            return
        path = self.vault_path
        try:
            size = human_size(os.path.getsize(path))
        except OSError:
            size = "-"
        folders = len(all_folders(self.snapshot, self.extra_folders))
        files = len(self.snapshot)
        ledger = ledger_path_for(path)
        worker = self._worker()
        trusted = len(worker.peers.get_vault_peers(worker.vault_id)) if worker else 0
        page = self.w.vault.file_page
        page.set_info({
            "name": os.path.basename(path), "folder": os.path.dirname(path), "size": size,
            "items": f"{files} file{'s' if files != 1 else ''} in {folders} folder{'s' if folders != 1 else ''}",
            # The time before this one, or this version for a vault it just created.
            "opened": f"MonoLog {manager.last_opened_with or '0.1.5 or earlier'}",
            "ledger": ledger if os.path.exists(ledger) else "Not written yet: it is created at the first sync",
            "ledger_exists": os.path.exists(ledger),
            "defrag": defrag_text(self._defrag, time.time()) if self._defrag else "",
            "trusted": (f"{trusted} device{'s' if trusted != 1 else ''}" if worker else
                        "The network is not running"),
            "version": f"Version {VERSION_LABEL}",
        })
        page.set_vaults([e for e in library_entries(self._library) if not same_path(e["path"], path)])

    def _show_in_folder(self, path: str):
        if not show_in_folder(path):
            self.inform("Show in folder", f"{path} does not exist.")

    def manage_trusted(self):
        self.w._switch_tab("Mesh")
        self.refresh_trusted()

    def switch_vault(self, path: str):
        """File page > Switch Vault: lock this vault, then open the other one's
        unlock dialog."""
        if self.manager is None or self._shutting_down:
            return
        if not os.path.isfile(path):
            return self.inform("Vault not found", f"{path} does not exist any more.", danger=True)
        self._after_lock = lambda: self.unlock(path)
        self.lock()

    # -- Settings: Security --------------------------------------------------------
    def rotate_dek(self):
        manager = self.manager
        if manager is None or self._shutting_down:
            return
        if self._refused_while_open():
            return
        worker = self._worker()
        trusted = len(worker.peers.get_vault_peers(worker.vault_id)) if worker else 0
        path = self.vault_path
        dlg = dialogs.RotateKeyDialog(self.w, os.path.basename(path), trusted)

        def submit(mp, wp):
            self._rotating = True
            for timer in (self.clock, self.refresher):
                timer.stop()
            self.vault_task(run_rotate_dek, manager, mp, wp, on_done=done, on_error=failed)

        def finish(reason):
            self._rotating = False
            dlg.done(1)
            self._after_lock = lambda: self.unlock(path)
            self._shutdown(reason=reason, locked=True)

        def done(_result):
            finish("The data encryption key was rotated. Enter the password to open the vault again. Trusted "
                   "devices must pair with this vault again before they can sync.")

        def failed(msg, tb):
            if getattr(manager, "dek", None):          # still open: the password was wrong
                self._rotating = False
                self.clock.start()
                self.refresher.start()
                return dlg.fail(friendly_error(msg))
            print(tb, file=sys.stderr)
            finish(f"Rotating the key failed ({friendly_error(msg)}). The vault was locked; open it again.")

        dlg.submitted.connect(submit)
        dlg.exec()

    def rename_vault(self):
        if self.manager is None or self._shutting_down:
            return
        if self._refused_while_open():
            return
        old = self.vault_path
        stem = os.path.splitext(os.path.basename(old))[0]
        dlg = dialogs.TextInputDialog(self.w, "Change vault name",
                                      "The vault locks, its file is renamed, and you enter its password again. "
                                      "Other devices keep their own copies and names.",
                                      "New name", stem, "Rename and lock")
        if not dlg.exec():
            return
        name = dlg.value()
        name = name[:-5] if name.lower().endswith(".scaf") else name
        problem = valid_vault_name(name)
        if problem:
            return self.inform("Change vault name", problem, danger=True)
        if name + ".scaf" == os.path.basename(old):
            return
        new_path = os.path.join(os.path.dirname(old), name + ".scaf")
        if os.path.exists(new_path) and not same_path(new_path, old):
            return self.inform("Change vault name", f"{name}.scaf already exists in that folder.", danger=True)
        self._after_lock = lambda: self._finish_rename(old, name + ".scaf")
        self.lock()

    def _finish_rename(self, old: str, new_name: str):
        try:
            new = rename_vault_files(old, new_name)
        except Exception as exc:                      # noqa: BLE001 - shown to the user
            self.inform("Change vault name", f"The vault was not renamed: {exc}", danger=True)
            return self.unlock(old)
        lib = self._library
        lib["known"] = [new if same_path(p, old) else p for p in lib["known"]]
        if not any(same_path(p, new) for p in lib["known"]):
            lib["known"].append(new)
        lib["hidden"] = [p for p in lib["hidden"] if not same_path(p, old)]
        self._save_library()
        move_defrag_entry(self._settings, old, new)
        self._save_settings()
        self.reload_vault_list()
        self.unlock(new)

    # -- Settings: Customize Ribbon ------------------------------------------------
    def apply_ribbon_layout(self, layout):
        self._settings["ribbon"] = ribbon_layout.normalise(layout)
        self.w.apply_ribbon_layout(self._settings["ribbon"])
        self._save_settings()
        self.notify("Ribbon updated", 4)

    def show_properties(self):
        sel = self._selection()
        if len(sel) != 1:
            return
        p = sel[0]
        if p["kind"] == "folder":
            rows = [("Path", p["path"]), ("Files", p["files"]),
                    ("Size", f"{human_size(p['size'])} ({p['size']:,} bytes)"),
                    ("Last change", fmt_time(p["latest"]) or "-")]
        else:
            label, _dot = SYNC_VIEW.get(p["state"], ("Unknown", ""))
            rows = [("Path", p["path"]), ("Size", f"{human_size(p['size'])} ({p['size']:,} bytes)"),
                    ("Version", f"{fmt_time(p['v_ts'])} (v_ts {p['v_ts']})"),
                    ("Sync", f"{label} (sync_state {p['state']})"), ("UUID", fmt_uuid(p["uuid"]))]
        dialogs.PropertiesDialog(self.w, p["name"], rows).exec()

    def set_sync_policy(self, local_only: bool):
        manager = self.manager
        files = [p for p in self._files_under(self._selection())]
        if manager is None or not files or self._refused_while_open():
            return
        states = {f["uuid"]: f["state"] for f in self.snapshot}
        if local_only:
            targets = [u for u, _t, _p, _r in files if states.get(u) != VaultDatabase.SYNC_LOCAL]
            if not targets:
                return self.inform("Keep on this device only", "Those files are already local only.")
            if not self.confirm("Keep on this device only", f"{len(targets)} file(s) stop syncing. Peers keep "
                                "the copies they already have.", "Keep local"):
                return
        else:
            targets = [u for u, _t, _p, _r in files if states.get(u) != VaultDatabase.SYNC_FULL]
            if not targets:
                return self.inform("Sync with peers again", "Those files are already in sync.")
            rejoin = sum(1 for u in targets if states.get(u) == VaultDatabase.SYNC_LOCAL)
            note = (f"\n\n{rejoin} local-only file(s) rejoin as new files named '… (Conflicted Copy)', so they "
                    "cannot overwrite what peers changed meanwhile.") if rejoin else ""
            if not self.confirm("Sync with peers again", f"{len(targets)} file(s) go back into sync.{note}",
                                "Sync again"):
                return
        if not self._live(manager):
            return

        def updated(result):
            ok, errors = result
            if not self._live(manager):
                return
            self.refresh_files()
            self.w.vault.status.set_left([f"Sync policy updated for {ok} file(s)"])
            self._report_errors("Sync policy", "changed", errors)

        self.vault_task(run_sync_policy, manager, targets, local_only, on_done=updated)

    # =======================================================================
    # Mesh tab
    # =======================================================================
    def _worker(self):
        return getattr(self.manager, "worker", None) if self.manager is not None else None

    def _auto_sync_on(self) -> bool:
        daemon = getattr(self.manager, "sync_daemon", None) if self.manager is not None else None
        return bool(daemon and daemon.is_running)

    def _sync_mesh_controls(self):
        worker = self._worker()
        ribbon = self.w.vault.mesh_ribbon
        ribbon.set_state(self._auto_sync_on(), bool(worker and worker.pairing_mode))
        has_daemon = bool(getattr(self.manager, "sync_daemon", None)) if self.manager is not None else False
        ribbon.auto_sync.setEnabled(has_daemon)
        ribbon.beacon.setEnabled(bool(worker and worker.is_running))
        ribbon.connect.setEnabled(bool(worker and worker.is_running) and not self._scanning)

    def _toggle_auto_sync(self, on: bool):
        daemon = getattr(self.manager, "sync_daemon", None) if self.manager is not None else None
        if daemon:
            daemon.start() if on else daemon.stop()
        self._sync_mesh_controls()
        self._update_status()

    def _set_beacon(self, on: bool):
        worker = self._worker()
        if worker is None or bool(worker.pairing_mode) == on:
            return self._sync_mesh_controls()
        self.w.vault.mesh_ribbon.beacon.setEnabled(False)

        def done(state):
            self.pairing_timer.start() if state else self.pairing_timer.stop()
            self._sync_mesh_controls()
            self._update_status()

        self.run(set_pairing_mode, worker, on, on_done=done,
                 on_error=lambda m, tb: (self._sync_mesh_controls(), self._task_failed(m, tb)))

    def scan_peers(self):
        worker = self._worker()
        if worker is None or self._scanning:
            return
        self._scanning = True
        self._sync_mesh_controls()
        self._render_peers(note="Scanning the local network (about 10 s)…")
        manager = self.manager

        def done(peers):
            self._scanning = False
            if not self._live(manager):
                return
            self._peers = peers
            self._render_peers(note="" if peers else "No trusted device and no device in pairing mode was found.")
            self._sync_mesh_controls()
            self._update_status()

        def failed(msg, tb):
            self._scanning = False
            self._render_peers()
            self._sync_mesh_controls()
            self._task_failed(msg, tb)

        self.run(scan_peers, worker, on_done=done, on_error=failed)

    def _render_peers(self, note: str = ""):
        rows = []
        for peer in self._peers:
            row = dict(peer)
            if peer.get("problem"):                 # another sync protocol: no connection is offered
                row.update(subtitle=peer["problem"], state="Update needed", dot="dot_pending.svg", wrap=True)
            elif peer["compromised"]:
                row.update(subtitle="Compromised: connecting wipes its vault", action="sync",
                           action_label="Connect")
            elif peer["trusted"] and peer["paused"]:
                row.update(subtitle=with_older("Trusted", peer), state="Paused", dot="dot_pending.svg")
            elif peer["trusted"]:
                row.update(subtitle=with_older("Trusted", peer), action="sync", action_label="Sync")
            else:
                row.update(subtitle=with_older("Not yet trusted (pairing mode)", peer), action="pair",
                           action_label="Pair")
            if peer["hash"] in self._peer_busy:
                row["busy"] = self._peer_busy[peer["hash"]]
            rows.append(row)
        self.w.vault.mesh.set_peers(rows, note=note)

    def peer_action(self, peer):
        worker = self._worker()
        if worker is None or peer["hash"] in self._peer_busy:
            return
        manager = self.manager
        self._peer_busy[peer["hash"]] = "Pairing…" if peer.get("action") == "pair" else "Syncing…"
        self._render_peers()

        def done(result, retried=False):
            status, elapsed = result
            self._close_pin_dialog()
            self._peer_busy.pop(peer["hash"], None)
            if status == "SELF_WIPED":
                self.inform("Vault wiped", CONNECT_RESULTS["SELF_WIPED"], danger=True)
                return self._shutdown() if self._live(manager) else None   # nothing to save an edit into
            if not self._live(manager):
                return
            if status == "UNPAIRED_BY_PEER" and not retried and self.confirm(
                    "Removed by the other device", f"{peer['name']} no longer trusts this device. Pair again now?",
                    "Pair again") and self._live(manager):
                self._peer_busy[peer["hash"]] = "Pairing…"
                self._render_peers()
                return self.run(connect_peer, worker, peer, on_done=lambda r: done(r, retried=True),
                                on_error=failed)
            self._render_peers()
            self.refresh_trusted()
            self.refresh_files()
            if status in ("SYNC_OK", "PAIRED_OK"):
                self.w.vault.status.set_left([f"{CONNECT_RESULTS[status]} with {peer['name']} in {elapsed:.2f} s"])
            elif status is None:
                self.inform("Connection failed", NOT_STARTED.format(name=peer["name"]), danger=True)
            elif status != "UNPAIRED_BY_PEER":
                self.inform("Mesh", CONNECT_RESULTS.get(status, str(status)))

        def failed(msg, tb):
            self._close_pin_dialog()
            self._peer_busy.pop(peer["hash"], None)
            self._render_peers()
            self._task_failed(msg, tb)

        self.run(connect_peer, worker, peer, on_done=done, on_error=failed)

    def refresh_trusted(self):
        worker = self._worker()
        devices = []
        if worker is not None:
            for p in worker.peers.get_vault_peers(worker.vault_id):
                paused = p.get("is_paused") == 1
                last = int(p.get("last_seen") or 0)
                problem = worker.discovery.problem_with(p["ml_dsa_hash"])
                notice = worker.discovery.notice_about(p["ml_dsa_hash"])
                devices.append({
                    "hash": p["ml_dsa_hash"],
                    "name": p.get("nickname") or p.get("device_name") or "Unknown",
                    "type": p.get("device_type") or "Unknown OS",
                    "fingerprint": fingerprint(p["ml_dsa_hash"]),
                    "state": ("Update needed" if problem else "Paused" if paused else
                              "Outdated" if notice else "Active"),
                    "dot": "dot_pending.svg" if problem or paused else "dot_synced.svg", "problem": problem or notice,
                    "last_sync": fmt_time(last) if last else "Never",
                    "paused": paused,
                })
            # get_vault_peers() hides compromised devices; list this vault's ones
            # so the flag can be removed (CLI trusted-devices option 5).
            listed = {d["hash"] for d in devices}
            for p in worker.peers.get_all_peers():
                h = p["ml_dsa_hash"]
                if p.get("vault_id") != worker.vault_id or h in listed or not worker.peers.check_if_compromised(h):
                    continue
                listed.add(h)
                last = int(p.get("last_seen") or 0)
                devices.append({
                    "hash": h, "name": p.get("nickname") or p.get("device_name") or "Unknown",
                    "type": p.get("device_type") or "Unknown OS", "fingerprint": fingerprint(h),
                    "state": "Compromised", "dot": "dot_pending.svg",
                    "last_sync": fmt_time(last) if last else "Never", "paused": False, "compromised": True,
                })
        self.w.vault.mesh.set_trusted(devices)
        return devices

    def show_trusted(self):
        """Ribbon 'Trusted Devices': re-read the device database and say what is there."""
        if self._worker() is None:
            return self.inform("Trusted Devices", "The network is not running, so there is no device list.")
        devices = self.refresh_trusted()
        bad = sum(1 for d in devices if d.get("compromised"))
        paused = sum(1 for d in devices if d["paused"])
        self.w.vault.status.set_left([f"{len(devices) - bad} trusted device(s), {paused} paused"
                                      + (f", {bad} marked compromised" if bad else "")])

    def trusted_action(self, action: str, device: dict):
        """Trusted-devices database edits (not vault mutations), as the CLI's
        manage_trusted_devices_menu makes them."""
        worker = self._worker()
        if worker is None:
            return
        vault_id = worker.vault_id
        name = device["name"]
        if action == "rename":
            dlg = dialogs.TextInputDialog(self.w, "Set nickname", "Only this vault's device list changes.",
                                          "Nickname", name, ok_text="Save")
            if dlg.exec() and self._worker() is worker:
                worker.peers.set_nickname(device["hash"], vault_id, dlg.value())
        elif action == "pause":
            worker.peers.set_pause_state(device["hash"], vault_id, not device["paused"])
        elif action == "revoke":
            if self.confirm("Revoke device", f"Unpair {name}? It stops syncing with this vault until you pair "
                            "again.", "Revoke", danger=True) and self._worker() is worker:
                worker.peers.remove_peer(device["hash"], vault_id)
        elif action == "disarm":
            if self.confirm("Remove compromised flag", f"{name} will no longer self-destruct when it connects. "
                            "Pair it again to sync.", "Disarm") and self._worker() is worker:
                worker.peers.remove_compromise_flag(device["hash"])
        elif action == "wipe":
            if self.confirm("Mark as compromised",
                            f"The next time {name} connects, its copy of the vault self-destructs. This cannot be "
                            "undone on that device.", "Arm wipe", danger=True) and self._worker() is worker:
                worker.peers.mark_device_compromised(device["hash"])
        self.refresh_trusted()
        self._update_status()

    def show_ledger(self):
        manager = self.manager
        if manager is None:
            return

        def show(rows):
            if self._live(manager):
                dialogs.TableDialog(
                    self.w, "Sync Ledger", "The compacted state vector this vault exchanges with peers. "
                    "Local-only files are never sent.",
                    ["File", "Last action", "Data", "Metadata", "Deleted", "Sharing", "UUID"], rows,
                    widths=[280, 90, 130, 130, 60, 90], dot_column=5).exec()

        self.vault_task(read_ledger, manager, on_done=show)

    # =======================================================================
    # NetworkWorker callbacks (arrive from network threads via the bridge)
    # =======================================================================
    def _prompt_parent(self):
        """Parent for prompts that arrive from network threads. A child of the
        main window would be blocked, and hidden, behind whatever modal sheet
        is up (e.g. Clone from Peer); a child of that sheet stacks above it."""
        modal = QApplication.activeModalWidget()
        return modal if modal is not None and modal.isVisible() else self.w

    def _on_pin_requested(self, peer_name: str, pending):
        dlg = dialogs.PinEntryDialog(self._prompt_parent(), peer_name)
        accepted = dlg.exec()
        pending.answer(dlg.value() if accepted else None)   # None -> bridge sends a PIN that fails
        QTimer.singleShot(1500, self.refresh_trusted)

    def _on_pin_displayed(self, peer_name: str, pin: str):
        self._close_pin_dialog()
        self._pin_dialog = dialogs.PinDisplayDialog(self._prompt_parent(), peer_name, pin)
        self._pin_dialog.show()
        self._pin_dialog.raise_()
        self._pin_dialog.activateWindow()
        QTimer.singleShot(65_000, self._close_pin_dialog)
        QTimer.singleShot(5000, self.refresh_trusted)

    def _close_pin_dialog(self):
        if self._pin_dialog is not None:
            self._pin_dialog.done(0)
            self._pin_dialog = None

    def _on_creds_requested(self, pending):
        self._close_pin_dialog()
        dlg = dialogs.NewVaultCredsDialog(self._prompt_parent())
        pending.answer(dlg.values() if dlg.exec() else None)
