"""0.1.3 GUI helpers that need no window: View tab sorting / grouping, the
saved view, automatic defragment's counter, renaming a vault (and its sync
ledger), Customize Ribbon's layout, and Show Soft-Deleted rows."""
import os
import time

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

import pytest

pytest.importorskip("PySide6.QtWidgets")

from monolog.daemons.syncledger import legacy_ledger_path                  # noqa: E402
from monolog.gui import controller as C, ribbon_layout as RL           # noqa: E402

DAY = 86400.0
NOW = time.mktime((2026, 6, 17, 12, 0, 0, 0, 0, -1))                    # a Wednesday, midday


def _file(name, size=0, v_ts=0.0, sync="Synced"):
    return {"name": name, "sync": sync, "payload": {"kind": "file", "name": name, "size": size, "v_ts": v_ts}}


def _folder(name, size=0, latest=0.0):
    return {"name": name, "sync": "Synced", "payload": {"kind": "folder", "name": name, "size": size,
                                                        "latest": latest}}


# ---- View: sort and group ---------------------------------------------------------------------------
def test_folders_come_first_whatever_the_sort():
    rows = [_file("a.txt", 9), _folder("Zed", 1), _file("b.pdf", 1), _folder("Alpha", 5)]
    for sort in C.VIEW_CHOICES["sort"]:
        for desc in (False, True):
            out = C.arrange_rows(list(rows), sort, desc)
            kinds = [r["payload"]["kind"] for r in out]
            assert kinds == ["folder", "folder", "file", "file"], (sort, desc)


def test_sort_by_size_and_name_both_ways():
    rows = [_file("b.txt", 30), _file("a.txt", 10), _file("c.txt", 20)]
    assert [r["name"] for r in C.arrange_rows(list(rows), "size")] == ["a.txt", "c.txt", "b.txt"]
    assert [r["name"] for r in C.arrange_rows(list(rows), "size", True)] == ["b.txt", "c.txt", "a.txt"]
    assert [r["name"] for r in C.arrange_rows(list(rows), "name", True)] == ["c.txt", "b.txt", "a.txt"]


def test_sort_by_sync_puts_problems_first():
    rows = [_file("a", sync="Synced"), _file("b", sync="Needs attention"), _file("c", sync="Local only")]
    assert [r["name"] for r in C.arrange_rows(list(rows), "sync")] == ["b", "c", "a"]


def test_group_by_type_keeps_the_sort_inside_each_group():
    rows = [_file("z.pdf", 1), _file("a.txt", 5), _file("b.pdf", 9), _folder("F"), _file("README")]
    out = C.arrange_rows(list(rows), "size", True, "type")
    assert [(r["group"], r["name"]) for r in out] == [
        ("Folders", "F"), ("PDF files", "b.pdf"), ("PDF files", "z.pdf"), ("TXT files", "a.txt"),
        ("Files without extension", "README")]


def test_no_grouping_clears_the_label():
    out = C.arrange_rows([_file("a.txt")], group="none")
    assert out[0]["group"] is None


def test_date_groups():
    assert C.date_group(NOW - 60, NOW) == "Today"
    assert C.date_group(NOW - DAY, NOW) == "Yesterday"
    assert C.date_group(NOW - 2 * DAY, NOW) == "Earlier this week"          # Monday
    assert C.date_group(NOW - 10 * DAY, NOW) == "Earlier this month"
    assert C.date_group(NOW - 60 * DAY, NOW) == "Earlier this year"
    assert C.date_group(NOW - 400 * DAY, NOW) == "Older"
    assert C.date_group(0, NOW) == "No date"


def test_group_by_date_orders_newest_group_first():
    rows = [_file("old", v_ts=NOW - 400 * DAY), _file("new", v_ts=NOW - 60), _file("none")]
    out = C.arrange_rows(rows, "name", False, "date", now=NOW)
    assert [r["group"] for r in out] == ["Today", "Older", "No date"]


def test_saved_view_is_checked():
    assert C.normalise_view(None) == C.VIEW_DEFAULTS
    view = C.normalise_view({"style": "icons", "sort": "size", "desc": True, "group": "bogus", "nav": "yes",
                             "preview": False, "extra": 1})
    assert view["style"] == "icons" and view["sort"] == "size" and view["desc"] is True
    assert view["group"] == "none" and view["nav"] is False and view["preview"] is False
    assert "extra" not in view


# ---- automatic defragment -------------------------------------------------------------------------------
HOUR = 3600.0


def test_first_open_starts_the_counter(tmp_path):
    settings, path = {}, str(tmp_path / "A.scaf")
    entry, new = C.defrag_entry(settings, path, NOW)
    assert new and entry == {"enabled": True, "hours": 30 * 24, "unit": "days", "last": NOW}
    assert not C.defrag_due(entry, NOW)
    assert C.defrag_text(entry, NOW) == "In 30 days"
    assert C.defrag_interval(entry) == "30 days"
    again, new = C.defrag_entry(settings, path, NOW + DAY)
    assert not new and again["last"] == NOW


def test_counter_runs_out_and_resets(tmp_path):
    settings, path = {}, str(tmp_path / "A.scaf")
    entry, _ = C.defrag_entry(settings, path, NOW)
    assert C.defrag_text(entry, NOW + 28.5 * DAY) == "In 2 days"
    assert C.defrag_text(entry, NOW + 29.5 * DAY) == "In 12 hours"
    assert C.defrag_text(entry, NOW + 30 * DAY - 60) == "In 1 hour"
    assert C.defrag_due(entry, NOW + 30 * DAY)
    assert C.defrag_text(entry, NOW + 31 * DAY) == "Due now"
    entry["last"] = NOW + 31 * DAY                                             # a defragment ran (manual or auto)
    assert not C.defrag_due(entry, NOW + 31 * DAY)
    entry["enabled"] = False
    assert not C.defrag_due(entry, NOW + 999 * DAY)
    assert C.defrag_text(entry, NOW) == "Off (Settings > General)"


def test_hourly_interval(tmp_path):
    path = str(tmp_path / "A.scaf")
    settings = {"defrag": {C.defrag_key(path): {"enabled": True, "hours": 6, "unit": "hours", "last": NOW}}}
    entry, _ = C.defrag_entry(settings, path, NOW)
    assert entry["hours"] == 6 and C.defrag_interval(entry) == "6 hours"
    assert C.defrag_text(entry, NOW + 30 * 60) == "In 6 hours"
    assert not C.defrag_due(entry, NOW + 6 * HOUR - 1) and C.defrag_due(entry, NOW + 6 * HOUR)


def test_bad_saved_values_fall_back(tmp_path):
    path = str(tmp_path / "A.scaf")
    key = C.defrag_key(path)
    settings = {"defrag": {key: {"enabled": "no", "hours": 0, "last": NOW + 10 * DAY}}}
    entry, new = C.defrag_entry(settings, path, NOW)
    assert not new and entry == {"enabled": True, "hours": 720, "unit": "days", "last": NOW}  # a clock jump never defers it
    settings = {"defrag": {key: {"hours": 181 * 24, "unit": "weeks"}}}
    assert C.defrag_entry(settings, path, NOW)[0]["hours"] == 720
    settings = {"defrag": {key: {"days": 14}}}                                 # an early 0.1.3 build's entry
    assert C.defrag_entry(settings, path, NOW)[0]["hours"] == 14 * 24
    settings = {"defrag": {key: {"hours": 48, "unit": "hours"}}}               # more than a day shows in days
    assert C.defrag_entry(settings, path, NOW)[0]["unit"] == "days"
    settings = {"defrag": "junk"}
    entry, new = C.defrag_entry(settings, path, NOW)
    assert new and isinstance(settings["defrag"], dict)


def test_counter_follows_a_rename(tmp_path):
    settings = {}
    a, b = str(tmp_path / "A.scaf"), str(tmp_path / "B.scaf")
    C.defrag_entry(settings, a, NOW)[0]["hours"] = 14 * 24
    C.move_defrag_entry(settings, a, b)
    entry, new = C.defrag_entry(settings, b, NOW + DAY)
    assert not new and entry["hours"] == 14 * 24 and entry["last"] == NOW
    assert C.defrag_key(a) not in settings["defrag"]


@pytest.fixture
def app():
    from PySide6.QtWidgets import QApplication
    return QApplication.instance() or QApplication([])


def test_frequency_picker_snaps_and_converts(app):
    from monolog.gui.pages import SettingsPage
    page = SettingsPage()
    seen = []
    page.defragChanged.connect(lambda on, hours, unit: seen.append((on, hours, unit)))
    page.set_defrag(True, 7 * 24, "days", "")
    assert page.freq_value.value() == 7 and page.freq_unit.currentData() == "days" and not seen
    assert page.freq_slider.stops[page.freq_slider.value()] == 5           # the slider shows the nearest tick
    page.freq_slider.setValue(page.freq_slider.stops.index(60))
    assert seen[-1] == (True, 60 * 24, "days") and page.freq_value.value() == 60
    page.freq_unit.setCurrentIndex(page.freq_unit.findData("hours"))      # 60 days does not fit: 24 hours
    assert seen[-1] == (True, 24, "hours") and page.freq_value.value() == 24
    page.freq_value.setValue(3)
    assert seen[-1] == (True, 3, "hours") and page.freq_slider.stops[page.freq_slider.value()] == 3
    page.freq_value.setValue(0)                                           # below the range: 1 hour
    assert page.frequency_hours() == 1
    page.auto_defrag.setChecked(False)
    assert seen[-1][0] is False and not page.freq_slider.isEnabled() and not page.freq_value.isEnabled()


# ---- change vault name ---------------------------------------------------------------------------------------
@pytest.mark.parametrize("name,ok", [("Work", True), ("Work.scaf", True), ("My vault 2", True), ("", False),
                                     ("  ", False), (" Work", False), ("Work.", False), ("a/b", False),
                                     ('a"b', False), ("CON", False), ("lpt1", False), ("x" * 121, False)])
def test_vault_names(name, ok):
    assert (C.valid_vault_name(name) == "") is ok


def _vault(tmp_path, name="Old"):
    path = str(tmp_path / f"{name}.scaf")
    with open(path, "wb") as f:
        f.write(b"vault")
    return path


def test_rename_moves_the_vault_backups_and_ledger(tmp_path, ledger_dir):
    path = _vault(tmp_path)
    os.makedirs(ledger_dir, exist_ok=True)
    with open(C.ledger_path_for(path), "wb") as f:
        f.write(b"ledger")
    with open(path + ".ahs", "wb") as f:
        f.write(b"backup")
    new = C.rename_vault_files(path, "New")
    assert new == str(tmp_path / "New.scaf")
    assert open(new, "rb").read() == b"vault" and not os.path.exists(path)
    assert open(new + ".ahs", "rb").read() == b"backup" and not os.path.exists(path + ".ahs")
    assert open(C.ledger_path_for(new), "rb").read() == b"ledger"
    assert not os.path.exists(C.ledger_path_for(path))


def test_rename_moves_a_legacy_ledger(tmp_path, ledger_dir):
    path = _vault(tmp_path)
    with open(legacy_ledger_path(path), "wb") as f:
        f.write(b"old ledger")
    new = C.rename_vault_files(path, "New.scaf")
    assert open(legacy_ledger_path(new), "rb").read() == b"old ledger"


def test_rename_refuses_an_open_vault_or_a_taken_name(tmp_path, ledger_dir):
    path = _vault(tmp_path)
    _vault(tmp_path, "Taken")
    with pytest.raises(FileExistsError):
        C.rename_vault_files(path, "Taken")
    with open(path + ".lock", "wb"):
        pass
    with pytest.raises(PermissionError):
        C.rename_vault_files(path, "Free")
    assert os.path.exists(path) and not os.path.exists(str(tmp_path / "Free.scaf"))


def test_rename_to_the_same_name_does_nothing(tmp_path, ledger_dir):
    path = _vault(tmp_path)
    assert C.rename_vault_files(path, "Old") == path and os.path.exists(path)


# ---- Customize Ribbon -------------------------------------------------------------------------------------------
def _ids(layout):
    return [tab["id"] for tab in layout]


def test_default_layout_round_trips():
    layout = RL.default_layout()
    assert RL.normalise(layout) == layout
    assert RL.visible_tabs(layout) == ["Home", "View", "Mesh"]


def test_unknown_ids_dropped_and_missing_ones_added():
    layout = RL.default_layout()
    layout[0]["groups"][0]["buttons"].append({"id": "bogus", "visible": True})
    layout = [t for t in layout if t["id"] != "Mesh"] + [{"id": "Nope", "visible": True, "groups": []}]
    out = RL.normalise(layout)
    assert _ids(out) == ["Home", "View", "Mesh"]
    assert "bogus" not in str(out)
    assert RL.normalise("junk") == RL.default_layout()


def test_hide_and_move():
    layout = RL.set_visible(RL.default_layout(), "View", False)
    assert RL.visible_tabs(layout) == ["Home", "Mesh"]
    layout = RL.move(layout, "Mesh", -1)
    assert _ids(layout) == ["Home", "Mesh", "View"]
    layout = RL.set_visible(layout, "Home/organize/rename", False)
    buttons = {b["id"]: b["visible"] for g in RL.tab_layout(layout, "Home")["groups"] for b in g["buttons"]}
    assert buttons["rename"] is False and buttons["ingest_file"] is True


def test_exit_group_stays_last():
    layout = RL.default_layout()
    groups = [g["id"] for g in RL.tab_layout(layout, "Home")["groups"]]
    assert groups[-1] == "exit"
    moved = RL.move(layout, "Home/exit", -1)
    assert [g["id"] for g in RL.tab_layout(RL.normalise(moved), "Home")["groups"]][-1] == "exit"


# ---- Show Soft-Deleted --------------------------------------------------------------------------------------------
def test_deleted_rows_are_marked_and_keyed_apart():
    uuid = bytes(range(16))
    snapshot = [{"path": "/a.txt", "uuid": b"\x01" * 16, "v_ts": 5, "size": 3, "state": 4}]
    deleted = [{"path": "/a.txt", "uuid": uuid, "v_ts": 2, "size": 7, "deleted": 4},
               {"path": "/Gone/b.txt", "uuid": b"\x02" * 16, "v_ts": 2, "size": 1, "deleted": 4}]
    rows = C.folder_rows(snapshot, "/", "", (), deleted)
    by = {(r["payload"]["kind"], r["name"]): r for r in rows}
    assert ("folder", "Gone") in by                                       # a folder holding only deleted files
    gone = by[("deleted", "a.txt")]
    assert gone["deleted"] and gone["sync"] == "Deleted"
    assert gone["payload"]["path"] != by[("file", "a.txt")]["payload"]["path"]
    assert gone["payload"]["vault_path"] == "/a.txt" and gone["payload"]["uuid"] == uuid
    assert "/" in C.all_folders(snapshot, (), deleted) and "/Gone/" in C.all_folders(snapshot, (), deleted)


# ---- File page: Lock Vault and Exit ask first, No by default ----------------------------------------------------
def test_yes_no_defaults_to_no(app):
    from PySide6.QtCore import QTimer
    from monolog.gui import dialogs
    from PySide6.QtWidgets import QWidget
    parent = QWidget()
    dlg = dialogs.ChoiceDialog(parent, "Lock vault", "Lock it?", [(None, "No", "secondary"), ("yes", "Yes", "primary")],
                               default=None)
    from PySide6.QtWidgets import QPushButton
    defaults = [b.text() for b in dlg.findChildren(QPushButton) if b.isDefault()]
    assert defaults == ["No"]
    QTimer.singleShot(0, dlg.reject)                                     # Esc / closing the box = No
    dlg.exec()
    assert dlg.choice is None


# ---- preview pane: renaming from the title ---------------------------------------------------------------------
def test_preview_title_renames_on_enter_and_cancels_on_esc(app):
    from PySide6.QtCore import Qt
    from PySide6.QtTest import QTest
    from monolog.gui.widgets import EditableName
    name = EditableName("previewName")
    got = []
    name.renamed.connect(got.append)
    name.setText("photo.jpg")
    name.renamable = True
    name.set_extension(".jpg")
    name.show()
    name.start_edit()
    assert name.textCursor().selectedText() == "photo"                 # the name without its extension
    QTest.keyClicks(name, "holiday")
    QTest.keyClick(name, Qt.Key_Return)
    assert got == ["holiday.jpg"] and not name.editing and name.isReadOnly()
    name.start_edit()
    QTest.keyClicks(name, "other.jpg")
    QTest.keyClick(name, Qt.Key_Escape)
    assert got == ["holiday.jpg"] and name.text() == "holiday.jpg"
    name.start_edit()
    QTest.keyClick(name, Qt.Key_Return)                                # unchanged: nothing to rename
    assert got == ["holiday.jpg"]


def test_preview_text_wraps_anything(app):
    from monolog.gui.widgets import WrapText
    text = WrapText("0" * 200, "previewValue")
    text.setFixedWidth(120)
    text.show()
    app.processEvents()
    assert text.sizeHint().height() > 3 * text.fontMetrics().height()  # wrapped onto several lines
    assert text.document().size().width() <= 120


def test_neutral_icons_follow_a_colour_theme():
    from monolog.gui import theme
    default = theme.palette("light", theme.DEFAULT_COLOUR)
    assert default["ICON"] == default["TEXT_MUTED"]                    # the default look is unchanged
    for colour in [c for c in theme.COLOURS if c != theme.DEFAULT_COLOUR]:
        for mode in ("light", "dark"):
            p = theme.palette(mode, colour)
            assert p["ICON"] != theme.palette(mode, theme.DEFAULT_COLOUR)["ICON"], (mode, colour)
            for surface in ("BASE", "SURFACE", "CHROME"):
                assert theme.contrast(p["ICON"], p[surface]) >= theme.NON_TEXT, (mode, colour, surface)


# ---- search box: the vault map's SQLite query ------------------------------------------------------------------
def _db(*files):
    """files: (uuid byte, v_ts, path, active)."""
    from monolog.vaultmap.sqlitemap import VaultDatabase
    db = VaultDatabase()
    for u, v_ts, path, active in files:
        db.inmo_file(bytes([u]) * 16, v_ts, path, {"size_bytes": 10, "created_at": v_ts, "is_active": active})
    return db


def _paths(rows):
    return [r["virtual_path"] for r in rows]


def test_search_finds_files_below_the_folder_ignoring_case():
    db = _db((1, 1, "/Photos/Beach.JPG", 1), (2, 1, "/Photos/2026/beach-day.png", 1), (3, 1, "/notes/beach.txt", 1),
             (4, 1, "/Photos/mountain.jpg", 1))
    assert _paths(db.search_active("/", "beach")) == ["/Photos/2026/beach-day.png", "/Photos/Beach.JPG",
                                                      "/notes/beach.txt"]
    assert _paths(db.search_active("/Photos/", "BEACH")) == ["/Photos/2026/beach-day.png", "/Photos/Beach.JPG"]
    assert _paths(db.search_active("/Photos/", "2026")) == ["/Photos/2026/beach-day.png"]     # a subfolder's name
    assert _paths(db.search_active("/Photos/", "photos")) == []        # only the part below the folder counts
    assert _paths(db.search_active("/photos/", "beach")) == []         # folders are case-sensitive, as in the vault
    assert db.search_active("/", "   ") == []


def test_search_leaves_out_deleted_files_and_old_versions():
    db = _db((1, 1, "/report.pdf", 1), (2, 1, "/report-old.pdf", 1), (3, 1, "/draft-report.pdf", 1))
    db.delete_file(bytes([2]) * 16, 1, 99)                              # soft-deleted: in the Recycle Bin
    db.inmo_file(bytes([3]) * 16, 5, "/final.pdf", {"size_bytes": 20, "created_at": 5, "is_active": 1})
    rows = db.search_active("/", "report")
    assert _paths(rows) == ["/report.pdf"]                              # renamed file found by its new name only
    assert _paths(db.search_active("/", "final")) == ["/final.pdf"]
    assert db.search_active("/", "final")[0]["v_ts"] == 5


def test_search_text_is_literal_and_unicode_aware():
    db = _db((1, 1, "/100%_done.txt", 1), (2, 1, "/1000 done.txt", 1), (3, 1, "/ÄPFEL.txt", 1))
    assert _paths(db.search_active("/", "100%_")) == ["/100%_done.txt"]  # % and _ are not wildcards
    assert _paths(db.search_active("/", "äpfel")) == ["/ÄPFEL.txt"]


def test_search_results_feed_the_file_list():
    db = _db((1, 1, "/Photos/beach.jpg", 1))

    class Manager:
        import threading
        io_lock = threading.Lock()
        vaultdb = db

        @staticmethod
        def get_sync_states():
            return {}

    hits = C.search_files(Manager, "/", "beach")
    assert hits == [{"uuid": bytes([1]) * 16, "v_ts": 1, "path": "/Photos/beach.jpg", "size": 10,
                     "state": C.VaultDatabase.SYNC_FULL}]
    rows = C.folder_rows(hits, "/", "beach", (), ())
    assert [r["name"] for r in rows] == ["Photos/beach.jpg"]


# ---- renaming keeps the extension ------------------------------------------------------------------------------
@pytest.mark.parametrize("path, ext", [
    ("/a/b.jpg", ".jpg"), ("/a/b.tar.gz", ".gz"), ("/a/.bashrc", ""), ("/a/notes", ""),
    ("/a.d/notes", ""), ("sub\\photo.PNG", ".PNG"), ("/a/name.", "."),
])
def test_file_extension(path, ext):
    from monolog.vaultmap.sqlitemap import VaultDatabase
    assert VaultDatabase.file_extension(path) == ext


def test_rename_changes_only_the_name():
    db = _db((1, 10, "/photos/a.jpg", 1))
    uuid = bytes([1]) * 16
    assert db.rename_file(uuid, 10, 11, "/photos/holiday.jpg") == "/photos/holiday.jpg"
    assert db.rename_file(uuid, 11, 12, "/other/holiday.jpg") == "/other/holiday.jpg"   # a move keeps it too
    assert db.get_active_files() == [(uuid, 12)]


@pytest.mark.parametrize("new", ["/photos/a.png", "/photos/a.JPG", "/photos/a", "/photos/.jpg", "/photos/a.jpg.png"])
def test_rename_refuses_another_extension_and_writes_nothing(new):
    db = _db((1, 10, "/photos/a.jpg", 1))
    uuid = bytes([1]) * 16
    with pytest.raises(ValueError):
        db.rename_file(uuid, 10, 11, new)
    assert db.get_meta(uuid, 10)["virtual_path"] == "/photos/a.jpg" and db.get_meta(uuid, 10)["is_active"]
    assert db.get_meta(uuid, 11) is None


def test_rename_cannot_give_a_file_an_extension_but_a_peer_rename_is_applied():
    db = _db((1, 10, "/Makefile", 1))
    uuid = bytes([1]) * 16
    with pytest.raises(ValueError):
        db.rename_file(uuid, 10, 11, "/Makefile.old")
    assert db.rename_file(uuid, 10, 11, "/Makefile.old", keep_extension=False) == "/Makefile.old"


def test_rename_keeps_the_extension_when_the_name_is_taken():
    db = _db((1, 10, "/a.jpg", 1), (2, 10, "/b.jpg", 1))
    assert db.rename_file(bytes([1]) * 16, 10, 11, "/b.jpg") == "/b (1).jpg"


def _key(widget, key, text=""):
    from PySide6.QtTest import QTest
    QTest.keyClick(widget, key) if not text else QTest.keyClicks(widget, text)


def test_preview_title_click_edits_and_the_extension_is_locked(app):
    from PySide6.QtCore import QPoint, Qt
    from PySide6.QtTest import QTest
    from monolog.gui.widgets import EditableName
    name = EditableName("previewName")
    got = []
    name.renamed.connect(got.append)
    name.setText("photo.jpg")
    name.renamable = True
    name.set_extension(".jpg")
    name.resize(300, 40)
    name.show()
    QTest.mouseClick(name.viewport(), Qt.LeftButton, Qt.NoModifier, QPoint(2, 5))   # one click: editing, a cursor
    assert name.editing and not name.isReadOnly() and not name.textCursor().hasSelection()

    name.guard.select(9, 9)                                   # cursor at the very end, after ".jpg"
    QTest.keyClick(name, Qt.Key_Backspace)
    assert name.text() == "photo.jpg"                         # Backspace cannot eat the extension
    QTest.keyClicks(name, "s")
    assert name.text() == "photos.jpg"                        # typing goes in front of it
    name.guard.select(6, 6)
    QTest.keyClick(name, Qt.Key_Delete)
    assert name.text() == "photos.jpg"
    QTest.keyClick(name, Qt.Key_Backspace)
    assert name.text() == "photo.jpg"                         # but it still edits the name

    QTest.mouseDClick(name.viewport(), Qt.LeftButton, Qt.NoModifier, QPoint(2, 5))
    assert name.textCursor().selectedText() == "photo"        # double-click: the name, not the extension
    name.selectAll()
    QTest.keyClicks(name, "x")
    assert name.text() == "x.jpg"                             # select all + type keeps the extension
    end = name.textCursor()
    end.movePosition(end.MoveOperation.End)
    end.insertText(".png")                                    # a change no key made (menu, drop): put back
    assert name.text() == "x.jpg"
    QTest.keyClick(name, Qt.Key_Return)
    assert got == ["x.jpg"]

    name.start_edit()
    QTest.keyClick(name, Qt.Key_Backspace)                    # name emptied: only the extension left
    assert name.text() == ".jpg"
    QTest.keyClick(name, Qt.Key_Return)
    assert got == ["x.jpg"] and name.text() == "x.jpg"        # not renamed to ".jpg"


def test_preview_title_of_a_folder_takes_any_name(app):
    from PySide6.QtCore import Qt
    from PySide6.QtTest import QTest
    from monolog.gui.widgets import EditableName
    name = EditableName("previewName")
    got = []
    name.renamed.connect(got.append)
    name.setText("photos.2024")
    name.renamable = True
    name.set_extension(None)
    name.show()
    name.start_edit()
    assert name.textCursor().selectedText() == "photos.2024"
    QTest.keyClicks(name, "trip.2025")
    QTest.keyClick(name, Qt.Key_Return)
    assert got == ["trip.2025"]


def test_rename_dialog_keeps_the_extension(app):
    from PySide6.QtCore import Qt
    from PySide6.QtTest import QTest
    from monolog.gui.dialogs import TextInputDialog
    dlg = TextInputDialog(None, "Rename", "", "New name", "report.pdf", ok_text="Rename", extension=".pdf")
    edit = dlg.field.edit
    edit.selectAll()
    QTest.keyClicks(edit, "final")
    assert edit.text() == "final.pdf"
    edit.end(False)
    QTest.keyClick(edit, Qt.Key_Backspace)
    assert edit.text() == "final.pdf"
    edit.setText("final.docx")                                # any other way of changing it is put back
    assert edit.text() == "final.pdf"
    assert dlg.value() == "final.pdf"

    bare = TextInputDialog(None, "Rename", "", "New name", "Makefile", extension="")
    bare.field.edit.end(False)
    QTest.keyClicks(bare.field.edit, ".old")
    assert bare.field.edit.text() == "Makefileold"            # no new extension: the dot is refused
