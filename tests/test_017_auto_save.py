"""The automatic save of an open file: when its program counts as having closed it (OpenWatch),
the box that says so, and the automatic lock, which waits while a file is open."""
import os
import subprocess
import sys
import time
import types

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

import pytest

pytest.importorskip("PySide6.QtWidgets")

from PySide6.QtWidgets import QApplication, QWidget                           # noqa: E402

from monolog.gui import controller as C, dialogs                             # noqa: E402
from monolog.system import openwatch as ow                                   # noqa: E402

windows_only = pytest.mark.skipif(sys.platform != "win32", reason="OpenWatch follows programs on Windows only")


# ------------------------------------------------------------ OpenWatch
@pytest.fixture
def scene(monkeypatch):
    """A program as OpenWatch sees it. look(n) is n looks, two seconds apart."""
    program = subprocess.Popen([sys.executable, "-c", "input()"], stdin=subprocess.PIPE)
    s = types.SimpleNamespace(now=100.0, window=False, held=False, asked=0)

    def is_held(_path):
        s.asked += 1
        return s.held
    monkeypatch.setattr(ow, "time", types.SimpleNamespace(monotonic=lambda: s.now))
    monkeypatch.setattr(ow, "windows_named", lambda _name: {program.pid} if s.window else set())
    monkeypatch.setattr(ow, "is_held", is_held)
    watch = ow.OpenWatch("C:/x/0123.txt")

    def look(times=1):
        for _ in range(times):
            state = watch.look()
            s.now += 2
        return state

    def end():
        program.stdin.close()
        program.wait(10)
    s.look, s.end = look, end
    yield s
    program.kill()
    program.wait(10)


@windows_only
def test_a_program_that_keeps_the_file_open(scene):
    """Word: it goes on running after the document is closed."""
    scene.window = scene.held = True
    assert scene.look(20) == ow.OPEN
    assert scene.asked == 2                                   # hardly ever, so as not to disturb a save
    scene.window = False
    assert scene.look(3) == ow.OPEN                           # another of its documents is in front
    scene.held = False
    assert scene.look() == ow.OPEN                            # a moment without a sign is not enough
    assert scene.look() == ow.CLOSED


@windows_only
def test_a_program_that_reads_the_file_and_lets_go(scene):
    """Notepad: only the end of the program is certain. Another tab in front looks the same as closed."""
    scene.window = True
    assert scene.look(20) == ow.OPEN
    scene.window = False
    assert scene.look(10) == ow.UNSURE
    scene.window = True
    assert scene.look() == ow.OPEN                            # the tab is in front again
    scene.window = False
    scene.end()
    assert scene.look(2) == ow.CLOSED


@windows_only
def test_holding_the_file_while_loading_it_does_not_count(scene):
    scene.window = scene.held = True
    assert scene.look(6) == ow.OPEN                           # ten seconds
    scene.held = False
    assert scene.look(20) == ow.OPEN
    scene.window = False
    assert scene.look(5) == ow.UNSURE


@windows_only
def test_a_program_that_shows_nothing_and_one_that_starts_slowly(scene):
    assert scene.look(15) == ow.STARTING
    assert scene.look(2) == ow.UNSURE
    asked = scene.asked
    scene.look(50)
    assert scene.asked == asked                               # no reason to ask any more
    scene.window = True
    assert scene.look() == ow.OPEN


@windows_only
def test_a_player_whose_title_does_not_have_the_name(scene):
    scene.held = True
    assert scene.look(20) == ow.OPEN
    scene.held = False
    assert scene.look(2) == ow.CLOSED


@windows_only
def test_is_held_sees_another_program_and_does_not_disturb_it(tmp_path):
    path = tmp_path / "copy.txt"
    path.write_text("x")
    assert not ow.is_held(str(path)) and not ow.is_held(str(tmp_path / "missing.txt"))
    with open(path, "r+") as f:
        assert ow.is_held(str(path))
        f.write("still writable")
    assert not ow.is_held(str(path)) and path.read_text() == "still writable"


# ------------------------------------------------------------ the box and the controller
@pytest.fixture
def gui(monkeypatch):
    """The parts of VaultController that the automatic save and lock use, with one open file."""
    QApplication.instance() or QApplication([])
    monkeypatch.setattr(ow, "SUPPORTED", True)
    parent = QWidget()
    dlg = dialogs.EditSessionDialog(parent, "a.txt", True, False)
    dlg.show()
    watch = types.SimpleNamespace(state=ow.OPEN, looks=0)

    def look():
        watch.looks += 1
        return watch.state
    watch.look = look
    texts = []
    g = types.SimpleNamespace(
        parent=parent, dlg=dlg, watch=watch, saves=[], locks=[], settings_saved=0, _settings={"save_on_close": False},
        _ghosts={1: ({"name": "a.txt", "watch": watch}, dlg)}, _writes=0, _last_activity=time.monotonic(),
        manager=types.SimpleNamespace(is_running=True, progress=None),
        w=types.SimpleNamespace(vault=types.SimpleNamespace(countdown_text=types.SimpleNamespace(setText=texts.append))),
        texts=texts)
    g.lock = g.locks.append
    g._save_settings = lambda: setattr(g, "settings_saved", g.settings_saved + 1)
    for name in ("_touch", "_watch_open_files", "_set_save_on_close", "_tick"):
        setattr(g, name, getattr(C.VaultController, name).__get__(g))
    dlg.autoSaveChanged.connect(lambda on: g._set_save_on_close(on))
    dlg.saveRequested.connect(lambda: g.saves.append(1))
    yield g
    dlg.close()


def buttons(dlg):
    return dlg.save_button.isVisible() and dlg.discard_button.isVisible()


def test_off_nothing_is_watched_and_the_buttons_are_there(gui):
    for _ in range(4):
        gui._tick()
    assert gui.watch.looks == 0 and buttons(gui.dlg) and gui.dlg.title.text() == "Editing a.txt"


def test_on_the_box_only_says_that_the_file_is_active_and_saves_when_it_is_closed(gui):
    gui.dlg.auto_save.click()
    assert gui._settings["save_on_close"] and gui.settings_saved == 1
    assert not buttons(gui.dlg) and gui.dlg.title.text() == "a.txt is active" and gui.dlg.auto_save.isVisible()
    for _ in range(4):
        gui._tick()
    assert gui.watch.looks == 2 and not gui.saves             # every second tick
    gui.watch.state = ow.CLOSED
    gui._tick(), gui._tick()
    assert gui.saves == [1] and gui.dlg.isHidden()
    for _ in range(4):
        gui._tick()
    assert gui.saves == [1]                                   # once


def test_unsure_brings_the_buttons_back_and_saves_nothing(gui):
    gui.dlg.auto_save.click()
    gui.watch.state = ow.UNSURE
    gui._tick(), gui._tick()
    assert buttons(gui.dlg) and "can't tell" in gui.dlg.subtitle.text() and not gui.saves
    gui.watch.state = ow.OPEN
    gui._tick(), gui._tick()
    assert not buttons(gui.dlg)


def test_a_failed_save_is_left_to_the_user(gui):
    gui.dlg.auto_save.click()
    gui.watch.state = ow.CLOSED
    gui._tick(), gui._tick()
    gui.dlg.come_back("No space left on device")
    assert buttons(gui.dlg) and gui.dlg.error.text() == "No space left on device"
    for _ in range(6):
        gui._tick()
    assert gui.saves == [1]                                   # not over and over again


def test_the_vault_does_not_lock_itself_while_a_file_is_open(gui):
    gui._last_activity = time.monotonic() - C.AUTOLOCK_SECONDS - 5
    gui._tick()
    assert not gui.locks and gui.texts[-1] in ("Locks in 10:00", "Locks in 09:59")
    gui.manager.is_running = False                            # closed: the ten minutes start now
    gui._tick()
    assert not gui.locks
    gui._last_activity -= C.AUTOLOCK_SECONDS
    gui._tick()
    assert len(gui.locks) == 1


def test_the_choice_is_off_until_it_is_made_and_then_kept():
    settings = C.load_settings()
    assert settings["save_on_close"] is False
    settings["save_on_close"] = True
    C.save_settings(settings)
    assert C.load_settings()["save_on_close"] is True
