"""Whole-window zoom (monolog.gui.zoom): every size scales, and comes back exactly."""
import os

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

import pytest

QtWidgets = pytest.importorskip("PySide6.QtWidgets")
from PySide6.QtCore import QSize                                   # noqa: E402
from PySide6.QtWidgets import (                                    # noqa: E402
    QApplication, QGridLayout, QHBoxLayout, QHeaderView, QLabel, QToolButton,
    QTreeWidget, QVBoxLayout, QWidget,
)

from monolog.gui import zoom                                       # noqa: E402

CSS = "QToolButton#sized { min-height: 30px; max-height: 30px; } * { font-size: 13px; }"


@pytest.fixture(scope="module")
def app():
    app = QApplication.instance() or QApplication([])
    zoom.install(app, CSS, font_px=13)
    yield app
    zoom.set_factor(1.0)


def build():
    """A small window: fixed sizes, margins, spacing, a spacer, a grid, icons,
    a stylesheet-sized button, and a table with a stretching column."""
    root = QWidget()
    outer = QVBoxLayout(root)
    outer.setContentsMargins(10, 20, 30, 40)
    outer.setSpacing(8)
    box = QWidget()
    box.setFixedSize(100, 50)
    outer.addWidget(box)
    outer.addSpacing(12)
    row = QHBoxLayout()
    row.setSpacing(4)
    narrow = QLabel("x")
    narrow.setFixedWidth(40)                      # height left free
    row.addWidget(narrow)
    outer.addLayout(row)
    grid = QGridLayout()
    grid.setHorizontalSpacing(6)
    grid.setVerticalSpacing(2)
    grid.addWidget(QLabel("g"), 0, 0)
    outer.addLayout(grid)
    button = QToolButton()
    button.setIconSize(QSize(16, 16))
    outer.addWidget(button)
    sized = QToolButton()
    sized.setObjectName("sized")                  # height comes from the stylesheet
    outer.addWidget(sized)
    table = QTreeWidget()
    table.setColumnCount(3)
    header = table.header()
    header.setStretchLastSection(False)
    header.setSectionResizeMode(0, QHeaderView.Stretch)
    header.setSectionResizeMode(1, QHeaderView.Interactive)
    header.setSectionResizeMode(2, QHeaderView.Interactive)
    header.resizeSection(1, 120)
    header.resizeSection(2, 80)
    outer.addWidget(table)
    root.resize(600, 500)
    root.show()
    QApplication.processEvents()
    return root, outer, box, narrow, row, grid, button, sized, table


def sizes(root, outer, box, narrow, row, grid, button, sized, table):
    m = outer.contentsMargins()
    return {
        "box": (box.minimumWidth(), box.minimumHeight(), box.maximumWidth(), box.maximumHeight()),
        "narrow": (narrow.minimumWidth(), narrow.maximumWidth(), narrow.maximumHeight()),
        "margins": (m.left(), m.top(), m.right(), m.bottom()),
        "spacing": (outer.spacing(), row.spacing(), grid.horizontalSpacing(), grid.verticalSpacing()),
        "spacer": outer.itemAt(1).spacerItem().sizeHint().height(),
        "icon": (button.iconSize().width(), button.iconSize().height()),
        "sized": sized.minimumHeight(),
    }


def test_px_and_stylesheet():
    zoom._factor = 1.5
    try:
        assert zoom.px(10) == 15 and zoom.px(1) == 2 and zoom.px(0) == 0
        assert zoom.scale_css("a { border: 1px; padding: 6px 10px; }") == "a { border: 2px; padding: 9px 15px; }"
    finally:
        zoom._factor = 1.0
    zoom._factor = 0.8
    try:
        assert zoom.px(1) == 1                   # a 1 px line never disappears
    finally:
        zoom._factor = 1.0


def test_every_size_scales_and_returns_exactly(app):
    parts = build()
    before = sizes(*parts)
    assert before["box"] == (100, 50, 100, 50)
    assert 30 <= before["sized"] <= 34              # min-height: 30px, plus the button's border

    zoom.set_factor(1.5)
    QApplication.processEvents()
    z = sizes(*parts)
    assert z["box"] == (150, 75, 150, 75)
    assert z["narrow"] == (60, 60, before["narrow"][2])          # free height stays free
    assert z["margins"] == (15, 30, 45, 60)
    assert z["spacing"] == (12, 6, 9, 3)
    assert z["spacer"] == 18
    assert z["icon"] == (24, 24)
    assert abs(z["sized"] - 1.5 * before["sized"]) <= 3        # from the scaled stylesheet, once (not ~2.25x)
    assert app.font().pixelSize() == 20

    for f in (2.0, 0.8, 1.25, 1.75, 0.9, 1.1, 2.0):
        zoom.set_factor(f)
    zoom.set_factor(1.0)
    QApplication.processEvents()
    assert sizes(*parts) == before                               # no drift
    assert app.font().pixelSize() == 13
    parts[0].close()


def test_widgets_made_while_zoomed_come_out_zoomed(app):
    zoom.set_factor(2.0)
    try:
        parts = build()
        assert sizes(*parts)["box"] == (200, 100, 200, 100)
        zoom.set_factor(1.0)
        assert sizes(*parts)["box"] == (100, 50, 100, 50)
        parts[0].close()
    finally:
        zoom.set_factor(1.0)


def test_size_set_by_code_while_zoomed_is_a_design_size(app):
    parts = build()
    box = parts[2]
    zoom.set_factor(1.5)
    box.setFixedSize(80, 40)                     # GUI code always speaks design pixels
    box.hide()
    box.show()                                   # the next Show picks it up
    QApplication.processEvents()
    assert (box.minimumWidth(), box.minimumHeight()) == (120, 60)
    zoom.set_factor(1.0)
    assert (box.minimumWidth(), box.minimumHeight()) == (80, 40)
    parts[0].close()


def test_stretch_column_keeps_room(app):
    parts = build()
    table = parts[-1]
    header = table.header()
    zoom.set_factor(2.0)
    for _ in range(3):
        QApplication.processEvents()
    assert header.sectionSize(0) >= zoom.px(160) - 3             # columns 1-2 gave way
    zoom.set_factor(1.0)
    parts[0].close()


def test_hook_runs_once_per_change(app):
    calls = []

    class Hooked(QWidget):
        def apply_zoom(self, f):
            calls.append(f)

    w = Hooked()
    w.show()
    QApplication.processEvents()
    zoom.set_factor(1.25)
    zoom.set_factor(1.25)
    zoom.set_factor(1.0)
    assert calls == [1.0, 1.25, 1.0]
    w.close()


def test_set_fixed_records_a_new_design_size(app):
    """A size changed on screen (ribbon to icons only, pane narrowing) is a
    design size, even when it equals the old size at the current zoom."""
    parts = build()
    box = parts[2]                                   # 100 x 50
    zoom.set_factor(1.5)                             # shown 150 x 75
    zoom.set_fixed(box, width=150)                   # a new DESIGN width that equals the shown one
    assert box.minimumWidth() == 225
    zoom.set_factor(1.0)
    assert (box.minimumWidth(), box.minimumHeight()) == (150, 50)
    parts[0].close()


def test_settings_live_in_the_app_data_folder(monkeypatch, tmp_path):
    from monolog import paths
    monkeypatch.delenv("MONOLOG_SETTINGS_DIR", raising=False)
    monkeypatch.setenv("LOCALAPPDATA", str(tmp_path / "Local"))
    monkeypatch.setenv("XDG_CONFIG_HOME", str(tmp_path / "config"))
    expected = {"win32": tmp_path / "Local" / "MonoLog", "linux": tmp_path / "config" / "MonoLog"}
    if paths.sys.platform in expected:
        assert paths.settings_path() == str(expected[paths.sys.platform] / "settings.json")
    monkeypatch.setenv("MONOLOG_SETTINGS_DIR", str(tmp_path / "x"))
    assert paths.settings_path() == str(tmp_path / "x" / "settings.json")
