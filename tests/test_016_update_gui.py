"""0.1.6: the update question, the daily check and the update dialog. The backend
(monolog/updates.py, tested in test_016_updates.py) is replaced; no network."""
import os
import time
import types

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

import pytest

pytest.importorskip("PySide6.QtWidgets")

from PySide6.QtCore import QObject, QTimer                                      # noqa: E402

from monolog import __version__, updates                                        # noqa: E402
from monolog.gui import dialogs, updating                                       # noqa: E402
from monolog.gui.workers import TaskRunner                                      # noqa: E402

NEW = updates.Update(version="99.0.0", channel="Alpha", summary="Fixes.", file_name="s.exe",
                     file_url="https://x/s.exe", file_size=5 << 20, file_sha256="0" * 64)
SAME = updates.Update(version=__version__)


class Controller(QObject):
    """The parts of VaultController that Updater uses."""

    def __init__(self, window):
        super().__init__()
        self.w, self.manager, self._shutting_down = window, None, False
        self._settings, self.saved, self.informed, self.notices = {}, 0, [], []
        self.runner = TaskRunner(self)
        self.busy_with_dialog = False

    def run(self, fn, *args, **kwargs):
        return self.runner.run(fn, *args, **kwargs)

    def _save_settings(self):
        self.saved += 1

    def inform(self, title, message, **_kw):
        self.informed.append(message)

    def notify(self, text, **_kw):
        self.notices.append(text)

    def dialog_open(self):
        return self.busy_with_dialog


@pytest.fixture(scope="module")
def app():
    from monolog.gui.main import create_app
    return create_app()


@pytest.fixture
def pump(app):
    def until(condition, seconds=10.0):
        end = time.monotonic() + seconds
        while not condition() and time.monotonic() < end:
            app.processEvents()
            time.sleep(0.005)
        return condition()
    return until


@pytest.fixture
def make(app, monkeypatch):
    from PySide6.QtWidgets import QWidget
    from monolog.gui.pages import SettingsPage
    calls = {"check": 0, "answer": SAME}

    def check():
        calls["check"] += 1
        if isinstance(calls["answer"], Exception):
            raise calls["answer"]
        return calls["answer"]

    monkeypatch.setattr(updates, "available", lambda: True)
    monkeypatch.setattr(updates, "check", check)
    monkeypatch.setattr(updates, "can_install", lambda: True)

    def build(**saved):
        window = QWidget()                     # the main window takes seconds to build and is not needed
        window.vault = types.SimpleNamespace(settings_page=SettingsPage(window))
        c = Controller(window)
        c._settings["updates"] = saved
        c.closed = []
        c.w.close = lambda: c.closed.append(True)
        return updating.Updater(c), c, calls
    return build


def on_dialog(kind, act):
    """Calls act(dialog) as soon as a dialog of this kind is open."""
    def poll():
        from PySide6.QtWidgets import QApplication
        for w in QApplication.topLevelWidgets():
            if isinstance(w, kind) and w.isVisible():
                act(w)
                return
        QTimer.singleShot(5, poll)
    QTimer.singleShot(0, poll)


def press(dialog, text):
    from PySide6.QtWidgets import QPushButton
    next(b for b in dialog.findChildren(QPushButton) if b.text() == text).click()


# ---- asking first -----------------------------------------------------------------------------------
@pytest.mark.parametrize("button, enabled, checks", [("No", False, 0), ("Yes, once a day", True, 1)])
def test_nothing_is_checked_before_the_user_says_yes(make, pump, button, enabled, checks):
    updater, c, calls = make()
    on_dialog(dialogs.ChoiceDialog, lambda d: (pump(lambda: False, 0.1), press(d, button)))
    assert calls["check"] == 0
    updater.start()
    pump(lambda: c.runner.busy == 0, 5)
    assert calls["check"] == checks and c.saved
    assert c._settings["updates"]["enabled"] is enabled
    assert updater.page.auto_update.isChecked() is enabled and c.informed == []

    updater.start()                                        # the next launch: no question, not due again
    pump(lambda: False, 0.1)
    assert calls["check"] == checks


def test_closing_the_question_is_not_an_answer(make):
    updater, c, calls = make()
    on_dialog(dialogs.ChoiceDialog, lambda d: d.reject())
    updater.start()
    assert c._settings["updates"]["enabled"] is None and calls["check"] == 0


def test_without_a_release_key_nothing_is_asked_or_checked(make, monkeypatch):
    monkeypatch.setattr(updates, "available", lambda: False)
    updater, c, calls = make(enabled=True)
    updater.start()
    assert calls["check"] == 0
    assert not updater.page.auto_update.isEnabled() and not updater.page.update_now.isEnabled()
    assert "no release key" in updater.page.row_version.sub.text()


def test_damaged_settings_count_as_not_asked():
    for value in (None, 5, {"enabled": "yes", "last_check": "x"}, {"enabled": 1, "last_check": True}):
        assert updating.normalise(value) == {"enabled": None, "last_check": 0}


# ---- what a check does ------------------------------------------------------------------------------
def test_the_daily_check_is_silent_unless_there_is_something_new(make, pump):
    updater, c, calls = make(enabled=True)
    calls["answer"] = OSError("offline")
    updater.start()
    assert pump(lambda: calls["check"] == 1 and c.runner.busy == 0)
    assert c.informed == [] and c._settings["updates"]["last_check"] == 0      # tried again next hour

    updater.page.update_now.click()                        # asked for: the outcome is shown
    assert pump(lambda: c.informed) and "offline" in c.informed[0]
    calls["answer"] = SAME
    updater.page.update_now.click()
    assert pump(lambda: len(c.informed) == 2) and "latest version" in c.informed[1]
    assert not updater.page.row_version.sub.text().endswith("never")


def test_the_daily_check_never_pops_up_over_an_open_vault(make, pump):
    updater, c, calls = make(enabled=True)
    calls["answer"], c.manager = NEW, object()
    updater.start()
    assert pump(lambda: c.notices) and "99.0.0 (Alpha) is available" in c.notices[0]


# ---- the dialog -------------------------------------------------------------------------------------
def test_download_then_close_and_install(make, pump, monkeypatch):
    updater, c, calls = make(enabled=True)
    calls["answer"], started, texts = NEW, [], []
    monkeypatch.setattr(updates, "download", lambda u, progress, _c: (progress(1, 2), "C:/x/s.exe")[1])
    monkeypatch.setattr(updates, "start_installer", lambda u, path: started.append((u, path)))

    def act(d):
        press(d, "Download")
        assert pump(lambda: d.action.text() == "Close and install")
        texts.append(d.status.text())
        assert started == [] and c.closed == []            # nothing starts before this button
        press(d, "Close and install")

    on_dialog(updating.UpdateDialog, act)
    updater.check(asked=True)
    assert pump(lambda: c.closed) and started == [] and "matches the signed checksum" in texts[0]
    updater.run_pending_installer()                        # main() calls it after the app has closed
    updater.run_pending_installer()
    assert started == [(NEW, "C:/x/s.exe")]


def test_a_failed_download_installs_nothing_and_can_be_retried(make, pump, monkeypatch):
    updater, c, calls = make(enabled=True)
    calls["answer"], seen = NEW, []

    def bad(*_a):
        raise updates.UpdateError("does not match its signed checksum")
    monkeypatch.setattr(updates, "download", bad)

    def act(d):
        press(d, "Download")
        assert pump(lambda: d.action.text() == "Try again")
        seen.append(d.error.text())
        press(d, "Later")

    on_dialog(updating.UpdateDialog, act)
    updater.check(asked=True)
    assert pump(lambda: seen and not c.runner.busy) and "signed checksum" in seen[0]
    updater.run_pending_installer()
    assert c.closed == []


def test_cancel_stops_the_download(make, pump, monkeypatch):
    updater, c, calls = make(enabled=True)
    calls["answer"], stopped = NEW, []

    def slow(_update, _progress, cancelled):
        while not cancelled():
            time.sleep(0.005)
        stopped.append(True)
        raise updates.UpdateError("The download was cancelled.")
    monkeypatch.setattr(updates, "download", slow)
    on_dialog(updating.UpdateDialog, lambda d: (press(d, "Download"), press(d, "Cancel")))
    updater.check(asked=True)
    assert pump(lambda: stopped and c.runner.busy == 0) and c.closed == []


def test_a_portable_copy_gets_the_download_page(make, pump, monkeypatch):
    updater, c, calls = make(enabled=True)
    opened = []
    calls["answer"] = updates.Update(**{**NEW.__dict__, "protocol": updates.PROTOCOL_VERSION + 1})
    monkeypatch.setattr(updates, "can_install", lambda: False)
    monkeypatch.setattr(updating.QDesktopServices, "openUrl", lambda url: opened.append(url.toString()))

    def act(d):
        from monolog.gui.widgets import Label
        assert any("can't sync with older ones" in w.text() for w in d.findChildren(Label))
        press(d, "Open download page")

    on_dialog(updating.UpdateDialog, act)
    updater.check(asked=True)
    assert pump(lambda: opened) and opened == [updates.DOWNLOAD_PAGE] and c.closed == []
