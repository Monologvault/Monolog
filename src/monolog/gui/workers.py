"""Background execution for the desktop app.

Nothing slow runs on the Qt main thread: Argon2id unlock, ingest, decrypt,
network scans and sync sessions all run as `Task`s on a QThreadPool and report
back through Qt signals, which Qt delivers on the main thread.

Two adapters let the existing backend talk to Qt without touching modules/:

* GuiTransferProgress replaces VaultManager.progress (a tqdm bar). It keeps
  the same start_transfer / add_bytes / end_transfer API, but only records
  counters, which the GUI polls with a QTimer.
* UiCallbackBridge provides NetworkWorker.ui_request_pin_cb,
  ui_display_pin_cb and ui_new_vault_creds_cb. The network thread calls them;
  the bridge emits a signal to the main thread and, where an answer is
  needed, blocks the network thread on a threading.Event until the dialog
  closes.
"""
import threading
import time
import traceback

from PySide6.QtCore import QObject, QRunnable, QThreadPool, Signal

from monolog.system import TransferProgress


# ---------------------------------------------------------------------------
# Thread-pool tasks
# ---------------------------------------------------------------------------
class TaskSignals(QObject):
    finished = Signal(object)   # the function's return value
    failed = Signal(str, str)   # (message, traceback)
    progress = Signal(object)   # anything the function reports


class Task(QRunnable):
    """Runs fn(*args, report=<callable>, **kwargs) on a pool thread.

    `report(value)` emits `progress` to the main thread. Pass
    `wants_report=False` for plain backend functions that do not take it.
    """

    def __init__(self, fn, *args, wants_report: bool = True, **kwargs):
        super().__init__()
        self.fn = fn
        self.args = args
        self.kwargs = kwargs
        self.wants_report = wants_report
        self.signals = TaskSignals()
        self.setAutoDelete(False)   # the Python side owns the lifetime

    def run(self):
        try:
            if self.wants_report:
                result = self.fn(*self.args, report=self.signals.progress.emit, **self.kwargs)
            else:
                result = self.fn(*self.args, **self.kwargs)
        except Exception as exc:  # noqa: BLE001 - every failure goes to the UI
            self.signals.failed.emit(str(exc) or exc.__class__.__name__, traceback.format_exc())
        else:
            self.signals.finished.emit(result)


class TaskRunner(QObject):
    """Starts Tasks and keeps them alive until they report back."""

    busyChanged = Signal(int)   # number of tasks in flight

    def __init__(self, parent=None):
        super().__init__(parent)
        self.pool = QThreadPool.globalInstance()
        self.pool.setMaxThreadCount(max(4, self.pool.maxThreadCount()))
        self._live = set()

    @property
    def busy(self) -> int:
        return len(self._live)

    def run(self, fn, *args, on_done=None, on_error=None, on_progress=None,
            wants_report: bool = True, **kwargs) -> Task:
        task = Task(fn, *args, wants_report=wants_report, **kwargs)
        self._live.add(task)
        self.busyChanged.emit(len(self._live))

        def _release(*_):
            self._live.discard(task)
            self.busyChanged.emit(len(self._live))

        if on_progress:
            task.signals.progress.connect(on_progress)
        if on_done:
            task.signals.finished.connect(on_done)
        if on_error:
            task.signals.failed.connect(on_error)
        task.signals.finished.connect(_release)
        task.signals.failed.connect(_release)
        self.pool.start(task)
        return task


# ---------------------------------------------------------------------------
# Progress adapter (no tqdm)
# ---------------------------------------------------------------------------
class GuiTransferProgress(TransferProgress):
    """Drop-in for VaultManager.progress that records counters instead of
    drawing a tqdm bar. Thread-safe: the skewer, the encrypt pool and the
    network threads all call into it."""

    def __init__(self):
        super().__init__()
        self._lock = threading.Lock()
        self.direction = ""
        self.total = 0
        self.done = 0
        self.started_at = 0.0
        self.ended_at = 0.0
        self.sequence = 0        # bumps on every start_transfer

    def start_transfer(self, filename: str, total_bytes: int, direction: str = "Downloading"):
        with self._lock:
            self.filename = filename
            self.direction = direction
            self.total = max(0, int(total_bytes or 0))
            self.done = 0
            self.started_at = time.monotonic()
            self.ended_at = 0.0
            self.sequence += 1
            self.active = True

    def add_bytes(self, amount: int):
        with self._lock:
            if self.active:
                self.done += int(amount)

    def end_transfer(self):
        with self._lock:
            if self.active:
                self.done = max(self.done, self.total)
            self.active = False
            self.ended_at = time.monotonic()

    def snapshot(self) -> dict:
        with self._lock:
            return {
                "active": self.active,
                "filename": self.filename,
                "direction": self.direction,
                "total": self.total,
                "done": self.done,
                "started_at": self.started_at,
                "ended_at": self.ended_at,
                "sequence": self.sequence,
            }


# ---------------------------------------------------------------------------
# NetworkWorker callback bridge
# ---------------------------------------------------------------------------
class PendingAnswer:
    """One question from a background thread, answered on the main thread."""

    def __init__(self):
        self.event = threading.Event()
        self.value = None

    def answer(self, value):
        self.value = value
        self.event.set()


class UiCallbackBridge(QObject):
    pinRequested = Signal(str, object)       # peer name, PendingAnswer
    pinDisplayed = Signal(str, str)          # peer name, pin
    credsRequested = Signal(object)          # PendingAnswer

    # A wrong value makes SasPass.verify_pass() fail cleanly with AUTH_FAIL.
    # Returning None or raising would make NetworkWorker fall back to input().
    CANCELLED_PIN = "CANCELLED"

    def __init__(self, parent=None, timeout: float = 180.0):
        super().__init__(parent)
        self.timeout = timeout

    def install(self, worker):
        worker.ui_request_pin_cb = self.request_pin
        worker.ui_display_pin_cb = self.display_pin
        worker.ui_new_vault_creds_cb = self.request_new_vault_creds

    # -- called on network threads ------------------------------------------
    def request_pin(self, peer_name: str) -> str:
        pending = PendingAnswer()
        self.pinRequested.emit(peer_name, pending)
        if not pending.event.wait(self.timeout):
            return self.CANCELLED_PIN
        return pending.value or self.CANCELLED_PIN

    def display_pin(self, peer_name: str, pin: str):
        self.pinDisplayed.emit(peer_name, pin)   # non-blocking, by design

    def request_new_vault_creds(self):
        pending = PendingAnswer()
        self.credsRequested.emit(pending)
        if not pending.event.wait(self.timeout) or not pending.value:
            # The worker catches this and aborts the clone; no input() fallback
            # because the callback is set.
            raise RuntimeError("Clone cancelled: no password was set for the new vault")
        return pending.value
