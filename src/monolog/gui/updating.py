"""The update question, the update dialog and the Updates section in Settings.

Only asks and shows. What is fetched, what counts as genuine and how the
installer is started is decided in monolog/updates.py. Without the user's yes
to the first-run question, nothing here contacts anything by itself.
"""
import sys
import time

from PySide6.QtCore import QObject, QTimer, QUrl
from PySide6.QtGui import QDesktopServices

from monolog import VERSION_LABEL, updates
from monolog.gui import dialogs

QUESTION = (
    "MonoLog can ask monologvault.org once a day whether there is a newer version.\n\n"
    "It sends nothing about you, your vaults, this computer or the version you use. As with any visit "
    "to a website, the server sees your IP address.\n\n"
    "Nothing is downloaded until you say so, and an update is only accepted if it is signed with the "
    "MonoLog release key. You can change this at any time in Settings > General.")


def normalise(value) -> dict:
    """settings["updates"]. enabled: None until the first-run question is answered."""
    value = value if isinstance(value, dict) else {}
    enabled, last = value.get("enabled"), value.get("last_check")
    return {"enabled": enabled if isinstance(enabled, bool) else None,
            "last_check": last if isinstance(last, (int, float)) and not isinstance(last, bool) else 0}


class Updater(QObject):
    def __init__(self, controller):
        super().__init__(controller)
        self.c = controller
        self.page = controller.w.vault.settings_page
        self.state = controller._settings["updates"] = normalise(controller._settings.get("updates"))
        self._checking = False
        self._to_install = None             # (Update, path): started once the app has closed
        self.page.updatesToggled.connect(self.set_enabled)
        self.page.updateCheckRequested.connect(lambda: self.check(asked=True))
        self._timer = QTimer(self)
        self._timer.setInterval(3600 * 1000)
        self._timer.timeout.connect(self._check_if_due)
        self._show_state()

    def start(self):
        """Once the window is open: the first-run question, then the daily check."""
        updates.remove_downloads()
        if not updates.available():
            return
        if self.state["enabled"] is None:
            dlg = dialogs.ChoiceDialog(self.c.w, "Check for updates?", QUESTION,
                                       [("no", "No", "secondary"), ("yes", "Yes, once a day", "primary")],
                                       default="no")
            dlg.exec()
            if dlg.choice is None:          # dismissed without an answer: ask again next time
                return
            self.set_enabled(dlg.choice == "yes")
        self._timer.start()
        self._check_if_due()

    def set_enabled(self, on: bool):
        self.state["enabled"] = bool(on)
        self.c._save_settings()
        self._show_state()

    def _show_state(self):
        last = self.state["last_check"]
        when = time.strftime("%d %b %Y, %H:%M", time.localtime(last)) if last else "never"
        self.page.set_updates(updates.available(), bool(self.state["enabled"]), VERSION_LABEL,
                              "Checking…" if self._checking else f"Last checked: {when}", self._checking)

    # -- checking ----------------------------------------------------------------
    def _check_if_due(self):
        if self.state["enabled"] and updates.is_due(self.state["last_check"], time.time()):
            self.check(asked=False)

    def check(self, asked: bool):
        """asked: the user pressed Check now, so every outcome is shown. The daily
        check only speaks up when there is a new version."""
        if self._checking:
            return
        self._checking = True
        self._show_state()

        def done(update):
            self._checking = False
            self.state["last_check"] = int(time.time())
            self.c._save_settings()
            self._show_state()
            if update.is_newer:
                self._offer(update, asked)
            elif asked:
                self.c.inform("Check for updates", f"MonoLog Vault {VERSION_LABEL} is the latest version.")

        def failed(message, _tb):
            self._checking = False
            self._show_state()
            print(f"[updates] check failed: {message}", file=sys.stderr)
            if asked:
                self.c.inform("Check for updates", f"The check did not work: {message}", danger=True)

        self.c.run(updates.check, on_done=done, on_error=failed, wants_report=False)

    def _offer(self, update, asked: bool):
        if self.c._shutting_down:
            return
        if not asked and (self.c.manager is not None or self.c.dialog_open()):
            # Never a pop-up in the middle of work.
            self.c.notify(f"MonoLog {update.label} is available: Settings > General > Check now", seconds=30)
            return
        dlg = UpdateDialog(self.c, update)
        dlg.exec()
        if dlg.installer:
            self._to_install = (update, dlg.installer)
            self.c.w.close()                # saves, locks the vault, then the app ends

    def run_pending_installer(self):
        """Called by main() after the vault is locked and the window is gone."""
        if self._to_install is None:
            return
        update, path = self._to_install
        self._to_install = None
        try:
            updates.start_installer(update, path)
        except (updates.UpdateError, OSError) as exc:
            print(f"[updates] could not start the installer: {exc}", file=sys.stderr)
            self.c.inform("Update not installed", str(exc), danger=True)


class UpdateDialog(dialogs.SheetDialog):
    """Offer, download, then "Close and install". `installer` is the verified
    installer's path if the user chose to install it."""

    def __init__(self, controller, update):
        super().__init__(controller.w, f"MonoLog Vault {update.label} is available",
                         f"You have {VERSION_LABEL}.", width=480)
        self.c = controller
        self.update_info = update
        self.installer = ""
        self._path = ""
        self._cancelled = False
        self._busy = False
        if update.summary:
            self.add_text(update.summary)
        if update.breaks_sync:
            self.add_text("This version can't sync with older ones. Update all your devices.", "dialogError")
        self.status = self.add_text("", gap_after=0)
        self.later = self.add_button("Later", left=True)
        self.later.clicked.connect(self.reject)
        if update.notes_url:
            notes = self.add_button("What's new", left=True)
            notes.clicked.connect(lambda: QDesktopServices.openUrl(QUrl(update.notes_url)))
        self.action = self.add_button("", "primary")
        self.action.clicked.connect(self._act)
        self._in_app = updates.can_install() and bool(update.file_url)
        if self._in_app:
            self.status.setText(f"The download is {update.file_size / (1 << 20):.0f} MB. It is checked against "
                                "the signed checksum before anything is installed.")
            self.action.setText("Download")
        else:
            self.status.setText("This copy of MonoLog is not updated by the installer. Get the new version from "
                                "the download page.")
            self.action.setText("Open download page")

    def _act(self):
        if not self._in_app:
            QDesktopServices.openUrl(QUrl(updates.DOWNLOAD_PAGE))
            self.accept()
        elif self._path:
            self.installer = self._path
            self.accept()
        else:
            self._download()

    def _download(self):
        self._busy, self._cancelled = True, False
        self.show_error("")
        self.action.setEnabled(False)
        self.later.setText("Cancel")
        self._progress((0, self.update_info.file_size))
        self.c.run(lambda report: updates.download(self.update_info, lambda *p: report(p), lambda: self._cancelled),
                   on_done=self._downloaded, on_error=self._failed, on_progress=self._progress)

    def _progress(self, done_total):
        done, total = done_total
        self.status.setText(f"Downloading: {done / (1 << 20):.0f} of {total / (1 << 20):.0f} MB")

    def _downloaded(self, path):
        self._busy = False
        self._path = path
        self.later.setText("Later")
        self.action.setEnabled(True)
        self.action.setText("Close and install")
        self.status.setText("Downloaded, and it matches the signed checksum.\n\nMonoLog will save open work, "
                            "lock the vault and close. Then the installer opens. Your vaults, device identity, "
                            "trusted devices and settings are kept.")
        self.fit_to_content()

    def _failed(self, message, _tb):
        self._busy = False
        print(f"[updates] download failed: {message}", file=sys.stderr)
        if self._cancelled:
            super().reject()
            return
        self.later.setText("Later")
        self.action.setEnabled(True)
        self.action.setText("Try again")
        self.status.setText("")
        self.show_error(f"The download did not work: {message}")

    def reject(self):
        """Later, or Cancel while downloading (closes once the download has stopped)."""
        if self._busy:
            self._cancelled = True
            self.status.setText("Cancelling…")
            return
        super().reject()
