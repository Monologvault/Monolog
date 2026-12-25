"""The File page and the Settings page (0.1.3).

Both are "backstage" pages, as in the Figma frames (File page, Settings:
General, Settings: Customize Ribbon): a 220 px navigation column on the left
and, on the right, a title over cards of rows (title, a muted line under it,
a button on the right). The ribbon is hidden while one is open; Esc goes back
to the tab that was open before.

The pages only show what the controller hands them and emit a signal for each
action. Nothing here touches the vault.
"""
import os
import sys

from PySide6.QtCore import QPointF, QRectF, QSize, Qt, Signal
from PySide6.QtGui import QColor, QFont, QPainter, QPen
from PySide6.QtWidgets import (
    QAbstractButton, QAbstractSpinBox, QButtonGroup, QCheckBox, QComboBox, QFrame, QHBoxLayout, QPushButton,
    QScrollArea, QSlider, QSpinBox, QStackedWidget, QTreeWidget, QTreeWidgetItem, QTreeWidgetItemIterator,
    QVBoxLayout, QWidget,
)

from monolog.gui import ribbon_layout, theme
from monolog.gui.widgets import Label, small_button, token
from monolog.gui.zoom import factor

if sys.platform == "win32":
    SHOW_IN_FOLDER = "Show in Explorer"
elif sys.platform == "darwin":
    SHOW_IN_FOLDER = "Show in Finder"
else:
    SHOW_IN_FOLDER = "Show in Folder"

FUTURE = "Available in a future version"


# ---------------------------------------------------------------------------
# Building blocks
# ---------------------------------------------------------------------------
class SideNav(QFrame):
    """The page's left column. Items are pages, or actions (Lock, Exit) that
    run at once and do not stay selected."""
    chosen = Signal(str)

    def __init__(self, parent=None):
        super().__init__(parent)
        self.setObjectName("sideNav")
        self.setFixedWidth(220)
        self.lay = QVBoxLayout(self)
        self.lay.setContentsMargins(0, 12, 0, 12)
        self.lay.setSpacing(0)
        self.lay.addStretch(1)
        self.items = {}
        self._group = QButtonGroup(self)
        self._group.setExclusive(True)

    def add(self, key: str, text: str, action: bool = False) -> QPushButton:
        button = QPushButton(text)
        button.setObjectName("navItem")
        button.setCursor(Qt.PointingHandCursor)
        button.setCheckable(not action)
        button.setFixedHeight(38)
        if not action:
            self._group.addButton(button)
        button.clicked.connect(lambda _=False, k=key: self.chosen.emit(k))
        self.lay.insertWidget(self.lay.count() - 1, button)
        self.items[key] = button
        return button

    def select(self, key: str):
        button = self.items.get(key)
        if button is not None and button.isCheckable():
            button.setChecked(True)


class CardRow(QFrame):
    """Title, a muted line under it, and widgets on the right."""

    def __init__(self, title: str, sub: str = "", widgets=(), danger: bool = False, parent=None):
        super().__init__(parent)
        self.setObjectName("cardRow")
        lay = QHBoxLayout(self)
        lay.setContentsMargins(17, 10, 17, 10)
        lay.setSpacing(12)
        text = QVBoxLayout()
        text.setSpacing(3)
        self.title = Label(title, "rowTitleDanger" if danger else "rowTitle")
        self.sub = Label(sub, "rowSub", wrap=True)
        self.sub.setTextInteractionFlags(Qt.TextSelectableByMouse)
        text.addWidget(self.title)
        text.addWidget(self.sub)
        lay.addLayout(text, 1)
        self.sub.setVisible(bool(sub))        # after it has a parent, or it opens as a window
        self.widgets = list(widgets)
        for w in self.widgets:
            lay.addWidget(w, 0, Qt.AlignVCenter)
        self.setMinimumHeight(54)

    def set_sub(self, text: str):
        self.sub.setText(text)
        self.sub.setVisible(bool(text))

    def set_available(self, on: bool, why: str = ""):
        """Greyed out (and its buttons disabled) when on is False."""
        self.setProperty("unavailable", not on)
        for label in (self.title, self.sub):
            label.setEnabled(on)
        for w in self.widgets:
            w.setEnabled(on)
            if why:
                w.setToolTip(why)
        self.style().unpolish(self)
        self.style().polish(self)


class Card(QFrame):
    def __init__(self, parent=None):
        super().__init__(parent)
        self.setObjectName("card")
        self.lay = QVBoxLayout(self)
        self.lay.setContentsMargins(0, 0, 0, 0)
        self.lay.setSpacing(0)

    def add(self, row: CardRow) -> CardRow:
        if self.lay.count():
            line = QFrame()
            line.setObjectName("cardLine")
            line.setFixedHeight(1)
            self.lay.addWidget(line)
        self.lay.addWidget(row)
        return row

    def row(self, *args, **kwargs) -> CardRow:
        return self.add(CardRow(*args, **kwargs))

    def clear(self):
        while self.lay.count():
            item = self.lay.takeAt(0)
            if item.widget():
                item.widget().hide()
                item.widget().deleteLater()


class Backstage(QWidget):
    """Side navigation + one page at a time, each a title over sections."""

    def __init__(self, parent=None):
        super().__init__(parent)
        self.setObjectName("backstage")
        self.setAttribute(Qt.WA_StyledBackground, True)
        lay = QHBoxLayout(self)
        lay.setContentsMargins(0, 0, 0, 0)
        lay.setSpacing(0)
        self.nav = SideNav()
        lay.addWidget(self.nav)
        self.stack = QStackedWidget()
        lay.addWidget(self.stack, 1)
        self.pages = {}
        self.nav.chosen.connect(self._chosen)

    def _chosen(self, key: str):
        if key in self.pages:
            self.show_page(key)

    def add_page(self, key: str, title: str, subtitle: str = "") -> QVBoxLayout:
        """A scrolling page. Returns the layout its sections go in."""
        scroll = QScrollArea()
        scroll.setObjectName("backstageScroll")
        scroll.setWidgetResizable(True)
        scroll.setFrameShape(QFrame.NoFrame)
        body = QWidget()
        body.setObjectName("backstageBody")
        outer = QHBoxLayout(body)
        outer.setContentsMargins(40, 24, 40, 32)
        outer.setSpacing(0)
        column = QWidget()
        column.setMaximumWidth(720)
        lay = QVBoxLayout(column)
        lay.setContentsMargins(0, 0, 0, 0)
        lay.setSpacing(0)
        lay.addWidget(Label(title, "pageTitle"))
        if subtitle:
            lay.addSpacing(6)
            lay.addWidget(Label(subtitle, "pageSubtitle", wrap=True))
        lay.addSpacing(18)
        outer.addWidget(column, 1)
        outer.addStretch(0)
        scroll.setWidget(body)
        body.setAutoFillBackground(False)
        self.stack.addWidget(scroll)
        self.pages[key] = scroll
        lay.addStretch(1)
        return lay

    @staticmethod
    def section(lay: QVBoxLayout, caption: str) -> Card:
        """A captioned card, added before the page's closing stretch."""
        at = lay.count() - 1
        lay.insertWidget(at, Label(caption, "cardCaption"))
        lay.insertSpacing(at + 1, 6)
        card = Card()
        lay.insertWidget(at + 2, card)
        lay.insertSpacing(at + 3, 20)
        return card

    def show_page(self, key: str):
        self.stack.setCurrentWidget(self.pages[key])
        self.nav.select(key)

    def current_page(self) -> str:
        current = self.stack.currentWidget()
        return next((k for k, w in self.pages.items() if w is current), "")


# ---------------------------------------------------------------------------
# File page
# ---------------------------------------------------------------------------
class FilePage(Backstage):
    showVaultFile = Signal()
    showLedger = Signal()
    defragNow = Signal()
    manageTrusted = Signal()
    switchVault = Signal(str)
    lockVault = Signal()
    exitApp = Signal()
    shortcuts = Signal()
    about = Signal()

    def __init__(self, parent=None):
        super().__init__(parent)
        self.nav.add("props", "Vault Properties")
        self.nav.add("switch", "Switch Vault")
        self.nav.add("lock", "Lock Vault", action=True)
        self.nav.add("help", "Help")
        self.nav.add("exit", "Exit", action=True)
        self.nav.items["lock"].setToolTip("Save, lock this vault and return to the vault list")
        self.nav.items["exit"].setToolTip("Save, lock this vault and close MonoLog")
        self.nav.chosen.connect(self._action)

        lay = self.add_page("props", "Vault Properties")
        vault = self.section(lay, "Vault")
        self.row_file = vault.row("Vault file", "")
        show = small_button(SHOW_IN_FOLDER)
        show.clicked.connect(self.showVaultFile)
        self.row_location = vault.row("Location", "", [show])
        self.row_size = vault.row("Size on disk", "")
        self.row_items = vault.row("Items", "")
        self.row_opened = vault.row("Last opened with", "")
        ledger_show = small_button(SHOW_IN_FOLDER)
        ledger_show.clicked.connect(self.showLedger)
        self.ledger_show = ledger_show
        self.row_ledger = vault.row("Sync ledger", "", [ledger_show])

        status = self.section(lay, "Status")
        self.state_chip = Label("Unlocked", "stateChip")
        self.state_chip.setProperty("state", "unlocked")
        self.row_state = status.row("State", "Vault is unlocked", [self.state_chip])
        defrag = small_button("Defrag now")
        defrag.clicked.connect(self.defragNow)
        self.row_defrag = status.row("Next automatic defrag", "", [defrag])
        manage = small_button("Manage…")
        manage.clicked.connect(self.manageTrusted)
        self.row_trusted = status.row("Trusted devices", "", [manage])

        export = self.section(lay, "Export")
        self.row_export = export.row("Export entire vault", FUTURE, [small_button("Export…")])
        self.row_export.set_available(False, FUTURE)

        lay = self.add_page("switch", "Switch Vault",
                            "Opening another vault locks this one first. Your files stay as they are.")
        self.vaults_card = self.section(lay, "Vaults on this device")

        lay = self.add_page("help", "Help")
        help_card = self.section(lay, "MonoLog Vault")
        keys = small_button("Show…")
        keys.clicked.connect(self.shortcuts)
        help_card.row("Keyboard shortcuts", "Every shortcut, and the key tips you get by tapping Alt (F1)", [keys])
        about = small_button("About…")
        about.clicked.connect(self.about)
        self.row_about = help_card.row("About MonoLog Vault", "", [about])
        self.show_page("props")

    def _action(self, key: str):
        if key == "lock":
            self.lockVault.emit()
        elif key == "exit":
            self.exitApp.emit()

    def set_info(self, info: dict):
        """info: name, folder, size, items, opened, ledger, ledger_exists, defrag,
        trusted, version (all display text, except ledger_exists)."""
        self.row_file.set_sub(info.get("name", ""))
        self.row_location.set_sub(os.path.normpath(info["folder"]) if info.get("folder") else "")
        self.row_size.set_sub(info.get("size", ""))
        self.row_items.set_sub(info.get("items", ""))
        self.row_opened.set_sub(info.get("opened", ""))
        self.row_ledger.set_sub(os.path.normpath(info["ledger"]) if info.get("ledger") else "")
        self.ledger_show.setEnabled(bool(info.get("ledger_exists")))
        self.ledger_show.setToolTip("" if info.get("ledger_exists") else
                                    "This device has not written a sync ledger for this vault yet")
        self.row_defrag.set_sub(info.get("defrag", ""))
        self.row_trusted.set_sub(info.get("trusted", ""))
        self.row_about.set_sub(info.get("version", ""))

    def set_vaults(self, entries):
        """entries: library_entries() minus the open vault."""
        self.vaults_card.clear()
        if not entries:
            self.vaults_card.row("No other vaults", "Vaults you create or open appear here.")
            return
        for entry in entries:
            button = small_button("Open")
            button.clicked.connect(lambda _=False, p=entry["path"]: self.switchVault.emit(p))
            row = self.vaults_card.row(entry["name"], f"{entry['folder']}  ·  {entry['meta']}", [button])
            if entry.get("missing"):
                row.set_available(False, "File not found")


# ---------------------------------------------------------------------------
# Settings page
# ---------------------------------------------------------------------------
class Swatch(QAbstractButton):
    """A colour choice: a filled square, ringed when chosen."""

    def __init__(self, key: str, label: str, colour: str, parent=None):
        super().__init__(parent)
        self.key = key
        self.colour = colour
        self.setCheckable(True)
        self.setFixedSize(30, 30)
        self.setCursor(Qt.PointingHandCursor)
        self.setToolTip(label)
        self.setAccessibleName(f"{label} colour")

    def sizeHint(self):
        return QSize(30, 30)

    def paintEvent(self, _event):
        p = QPainter(self)
        p.setRenderHint(QPainter.Antialiasing)
        f = factor()
        r = QRectF(self.rect()).adjusted(4 * f, 4 * f, -4 * f, -4 * f)
        p.fillRect(r, QColor(self.colour))
        p.setPen(QPen(token("BORDER_CONTROL"), 1))
        p.drawRect(r.adjusted(0.5, 0.5, -0.5, -0.5))
        if self.isChecked() or self.hasFocus():
            p.setPen(QPen(token("TEXT"), max(2.0, 2 * f)))
            p.drawRect(QRectF(self.rect()).adjusted(1 * f, 1 * f, -1 * f, -1 * f))
        p.end()


# Settings > General > Automatic defragment: every 1 hour to 180 days. The
# slider snaps to its ticks ("stops"); the number box takes any value in range.
FREQUENCY_UNITS = {
    "hours": {"hours": 1, "stops": tuple(range(1, 25)), "major": (1, 6, 12, 18, 24)},
    "days": {"hours": 24, "stops": (1,) + tuple(range(5, 181, 5)), "major": (1, 30, 60, 90, 120, 150, 180)},
}


class TickSlider(QSlider):
    """A horizontal slider over a list of stops, drawn by hand: a track, a
    short tick at every stop and a longer, labelled one at each major stop,
    and a rectangular handle. Dragging, clicking and the arrow keys all land
    on a stop."""
    PAD = 9                                   # design px from each end to the first / last stop

    def __init__(self, parent=None):
        super().__init__(Qt.Horizontal, parent)
        self.setObjectName("tickSlider")
        self.stops, self.major = (1,), ()
        self.setFixedSize(264, 40)
        self.setSingleStep(1)
        self.setPageStep(1)
        self.setCursor(Qt.PointingHandCursor)
        self.setFocusPolicy(Qt.StrongFocus)

    def set_stops(self, stops, major):
        self.stops, self.major = tuple(stops), tuple(major)
        blocked = self.blockSignals(True)
        self.setRange(0, len(self.stops) - 1)
        self.blockSignals(blocked)
        self.update()

    def nearest(self, value) -> int:
        return min(range(len(self.stops)), key=lambda i: (abs(self.stops[i] - value), i))

    def _x(self, index) -> float:
        f = factor()
        left, right = self.PAD * f, self.width() - self.PAD * f
        return left + (right - left) * index / max(1, len(self.stops) - 1)

    def _index_at(self, x) -> int:
        f = factor()
        left, right = self.PAD * f, self.width() - self.PAD * f
        t = (x - left) / max(1.0, right - left)
        return max(0, min(len(self.stops) - 1, round(t * (len(self.stops) - 1))))

    def mousePressEvent(self, event):
        if event.button() != Qt.LeftButton or not self.isEnabled():
            return super().mousePressEvent(event)
        self.setFocus(Qt.MouseFocusReason)
        self.setSliderDown(True)
        self.setValue(self._index_at(event.position().x()))
        event.accept()

    def mouseMoveEvent(self, event):
        if self.isSliderDown():
            self.setValue(self._index_at(event.position().x()))
            event.accept()

    def mouseReleaseEvent(self, event):
        if self.isSliderDown():
            self.setSliderDown(False)         # emits sliderReleased
            event.accept()

    def wheelEvent(self, event):
        if not self.hasFocus():               # let the page scroll past it
            event.ignore()
            return
        super().wheelEvent(event)

    def paintEvent(self, _event):
        f = factor()
        p = QPainter(self)
        p.setRenderHint(QPainter.Antialiasing)
        on = self.isEnabled()
        fill = token("ACCENT") if on else token("BORDER_CONTROL")
        last = len(self.stops) - 1
        y = 9 * f                              # the track's centre line
        x0, x1, xv = self._x(0), self._x(last), self._x(self.value())
        p.setPen(Qt.NoPen)
        p.setBrush(token("PROGRESS_TRACK"))
        p.drawRoundedRect(QRectF(x0, y - 2 * f, x1 - x0, 4 * f), 2 * f, 2 * f)
        p.setBrush(fill)
        p.drawRoundedRect(QRectF(x0, y - 2 * f, xv - x0, 4 * f), 2 * f, 2 * f)

        muted = token("TEXT_MUTED") if on else token("BORDER_CONTROL")
        p.setPen(QPen(muted, max(1.0, f)))
        for i, stop in enumerate(self.stops):
            x = round(self._x(i)) + 0.5
            p.drawLine(QPointF(x, 17 * f), QPointF(x, (17 + (7 if stop in self.major else 3)) * f))
        font = QFont(self.font())
        font.setPixelSize(max(8, round(10 * f)))
        p.setFont(font)
        for i, stop in enumerate(self.stops):
            if stop not in self.major:
                continue
            x = self._x(i)
            if i == 0:
                rect, align = QRectF(x - 3 * f, 26 * f, 40 * f, 13 * f), Qt.AlignLeft
            elif i == last:
                rect, align = QRectF(x - 37 * f, 26 * f, 40 * f, 13 * f), Qt.AlignRight
            else:
                rect, align = QRectF(x - 20 * f, 26 * f, 40 * f, 13 * f), Qt.AlignHCenter
            p.drawText(rect, align | Qt.AlignTop, str(stop))

        # The handle: a small upright rectangle centred on the track.
        handle = QRectF(xv - 5 * f, y - 9 * f, 10 * f, 18 * f).adjusted(f, f, -f, -f)
        p.setBrush(token("BASE"))
        p.setPen(QPen(fill, 2 * f))
        p.drawRoundedRect(handle, 2 * f, 2 * f)
        if self.hasFocus() and on:
            p.setPen(QPen(token("ACCENT_TEXT"), max(1.0, f), Qt.DotLine))
            p.setBrush(Qt.NoBrush)
            p.drawRoundedRect(handle.adjusted(-3 * f, -3 * f, 3 * f, 3 * f), 3 * f, 3 * f)
        p.end()


class RibbonCustomizer(QWidget):
    """Settings > Customize Ribbon: which tabs, groups and buttons show, and
    their order. Nothing changes until Apply."""
    applied = Signal(list)

    def __init__(self, parent=None):
        super().__init__(parent)
        self.layout_data = ribbon_layout.default_layout()
        self.names = ribbon_layout.labels()
        lay = QHBoxLayout(self)
        lay.setContentsMargins(0, 0, 0, 0)
        lay.setSpacing(20)
        self.tree = QTreeWidget()
        self.tree.setObjectName("ribbonTree")
        self.tree.setHeaderHidden(True)
        self.tree.setMinimumHeight(360)
        self.tree.setMinimumWidth(300)
        self.tree.setIndentation(20)
        self.tree.itemChanged.connect(self._checked)
        self.tree.currentItemChanged.connect(lambda *_: self._update_side())
        lay.addWidget(self.tree, 1)

        side = QVBoxLayout()
        side.setSpacing(0)
        moves = QHBoxLayout()
        moves.setSpacing(8)
        self.up = small_button("Move up")
        self.down = small_button("Move down")
        self.up.clicked.connect(lambda: self._move(-1))
        self.down.clicked.connect(lambda: self._move(1))
        moves.addWidget(self.up)
        moves.addWidget(self.down)
        moves.addStretch(1)
        side.addLayout(moves)
        side.addSpacing(18)
        self.preview_caption = Label("Preview of Home", "cardCaption")
        side.addWidget(self.preview_caption)
        side.addSpacing(6)
        self.preview = QFrame()
        self.preview.setObjectName("ribbonPreview")
        self.preview_lay = QVBoxLayout(self.preview)
        self.preview_lay.setContentsMargins(12, 10, 12, 10)
        self.preview_lay.setSpacing(8)
        side.addWidget(self.preview)
        side.addSpacing(10)
        side.addWidget(Label("Hidden commands still work from their keyboard shortcuts. File and Settings "
                             "are always shown.", "rowSub", wrap=True))
        side.addStretch(1)
        buttons = QHBoxLayout()
        self.reset = small_button("Reset to defaults")
        self.apply = small_button("Apply", "primaryButton")
        self.reset.clicked.connect(lambda: self.set_layout(ribbon_layout.default_layout()))
        self.apply.clicked.connect(lambda: self.applied.emit(self.layout_data))
        buttons.addWidget(self.reset)
        buttons.addStretch(1)
        buttons.addWidget(self.apply)
        side.addLayout(buttons)
        lay.addLayout(side, 1)
        self._rebuild()

    def set_layout(self, layout, keep: str = None):
        self.layout_data = ribbon_layout.normalise(layout)
        self._rebuild(keep)

    def _rebuild(self, keep: str = None):
        keep = keep or self._current_path()
        expanded = {self._path(it) for it in self._all_items() if it.isExpanded()} or {"Home"}
        self.tree.blockSignals(True)
        self.tree.clear()
        select = None
        for tab in self.layout_data:
            t_item = self._item(None, tab["id"], tab["id"], tab["visible"], bold=True)
            for group in tab["groups"]:
                gpath = f"{tab['id']}/{group['id']}"
                g_item = self._item(t_item, gpath, self.names[gpath], group["visible"])
                for button in group["buttons"]:
                    bpath = f"{gpath}/{button['id']}"
                    b_item = self._item(g_item, bpath, self.names[bpath].replace("\n", " "), button["visible"])
                    if bpath == keep:
                        select = b_item
                if gpath == keep:
                    select = g_item
                g_item.setExpanded(gpath in expanded or tab["id"] in expanded)
            if tab["id"] == keep:
                select = t_item
            t_item.setExpanded(tab["id"] in expanded)
        self.tree.blockSignals(False)
        if select is not None:
            self.tree.setCurrentItem(select)
        self._update_side()

    def _item(self, parent, path, text, checked, bold=False):
        item = QTreeWidgetItem([text])
        item.setData(0, Qt.UserRole, path)
        item.setFlags(Qt.ItemIsEnabled | Qt.ItemIsSelectable | Qt.ItemIsUserCheckable)
        item.setCheckState(0, Qt.Checked if checked else Qt.Unchecked)
        if bold:
            font = item.font(0)
            font.setBold(True)
            item.setFont(0, font)
        if parent is None:
            self.tree.addTopLevelItem(item)
        else:
            parent.addChild(item)
        return item

    def _all_items(self):
        it = QTreeWidgetItemIterator(self.tree)
        while it.value():
            yield it.value()
            it += 1

    @staticmethod
    def _path(item):
        return item.data(0, Qt.UserRole) if item is not None else None

    def _current_path(self):
        return self._path(self.tree.currentItem())

    def _checked(self, item, _col):
        path = self._path(item)
        self.layout_data = ribbon_layout.set_visible(self.layout_data, path,
                                                     item.checkState(0) == Qt.Checked)
        self._update_side()

    def _move(self, step: int):
        path = self._current_path()
        if path:
            self.layout_data = ribbon_layout.move(self.layout_data, path, step)
            self._rebuild(path)

    def _update_side(self):
        path = self._current_path() or "Home"
        tab_id = path.split("/")[0]
        movable = "/" not in path or path.split("/")[1] not in ribbon_layout.TRAILING_GROUPS
        self.up.setEnabled(bool(self._current_path()) and movable)
        self.down.setEnabled(bool(self._current_path()) and movable)
        self.preview_caption.setText(f"Preview of {tab_id}")
        while self.preview_lay.count():
            item = self.preview_lay.takeAt(0)
            if item.widget():
                item.widget().hide()
                item.widget().deleteLater()
            elif item.layout():
                inner = item.layout()
                while inner.count():
                    w = inner.takeAt(0).widget()
                    if w:
                        w.hide()
                        w.deleteLater()
        tab = ribbon_layout.tab_layout(self.layout_data, tab_id)
        shown = 0
        if tab["visible"]:
            for group in tab["groups"]:
                if not group["visible"]:
                    continue
                labels = [self.names[f"{tab_id}/{group['id']}/{b['id']}"] for b in group["buttons"] if b["visible"]]
                if not labels:
                    continue
                row = QHBoxLayout()
                row.setSpacing(8)
                for text in labels:
                    chip = Label(text.replace("\n", " "), "previewChip")
                    row.addWidget(chip)
                row.addStretch(1)
                self.preview_lay.addLayout(row)
                shown += 1
        if not shown:
            self.preview_lay.addWidget(Label(f"The {tab_id} tab is hidden." if not tab["visible"] else
                                             "No buttons are shown on this tab.", "rowSub"))


class SettingsPage(Backstage):
    themeChosen = Signal(str, str)            # mode, colour
    defragChanged = Signal(bool, int, str)    # automatic on, interval in hours, unit shown ("hours" / "days")
    rotateRequested = Signal()
    renameRequested = Signal()
    changePasswordRequested = Signal()
    ribbonApplied = Signal(list)
    updatesToggled = Signal(bool)
    updateCheckRequested = Signal()

    def __init__(self, parent=None):
        super().__init__(parent)
        self.nav.add("general", "General")
        self.nav.add("ribbon", "Customize Ribbon")

        lay = self.add_page("general", "General")
        appearance = self.section(lay, "Appearance")
        modes = QWidget()
        ml = QHBoxLayout(modes)
        ml.setContentsMargins(0, 0, 0, 0)
        ml.setSpacing(6)
        self.mode_buttons = {}
        self._modes = QButtonGroup(self)
        for key, label in theme.MODES:
            b = QPushButton(label)
            b.setObjectName("segment")
            b.setCheckable(True)
            b.setCursor(Qt.PointingHandCursor)
            b.setFixedHeight(28)
            b.setMinimumWidth(64)
            self._modes.addButton(b)
            b.clicked.connect(lambda _=False, k=key: self._pick(mode=k))
            ml.addWidget(b)
            self.mode_buttons[key] = b
        appearance.row("Mode", "System follows your computer's light or dark setting", [modes])
        swatches = QWidget()
        sl = QHBoxLayout(swatches)
        sl.setContentsMargins(0, 0, 0, 0)
        sl.setSpacing(4)
        self.swatches = {}
        self._swatches = QButtonGroup(self)
        for key, (label, pastel, _accent) in theme.COLOURS.items():
            s = Swatch(key, label, pastel or "#f0f2f5")
            self._swatches.addButton(s)
            s.clicked.connect(lambda _=False, k=key: self._pick(colour=k))
            sl.addWidget(s)
            self.swatches[key] = s
        self.row_colour = appearance.row("Colour", "", [swatches])

        maintenance = self.section(lay, "Maintenance")
        self.auto_defrag = QCheckBox("On")
        self.auto_defrag.setObjectName("rowCheck")
        self.auto_defrag.setCursor(Qt.PointingHandCursor)
        self.auto_defrag.toggled.connect(lambda _on: self._defrag_changed())
        self.row_auto = maintenance.row(
            "Automatic defragment",
            "Reclaims the space of deleted files and old versions once it is due, when the vault opens or "
            "while it is open. Deleted files are removed for good, so if the Recycle Bin has files you are "
            "asked first.",
            [self.auto_defrag])
        self._unit = "days"
        self.freq_value = QSpinBox()
        self.freq_value.setObjectName("freqValue")
        self.freq_value.setButtonSymbols(QAbstractSpinBox.NoButtons)   # up / down keys and the wheel still step
        self.freq_value.setKeyboardTracking(False)                     # saved on Enter or leaving the box
        self.freq_value.setAlignment(Qt.AlignRight | Qt.AlignVCenter)
        self.freq_value.setFixedSize(52, 28)
        self.freq_unit = QComboBox()
        self.freq_unit.setObjectName("freqUnit")
        for unit in FREQUENCY_UNITS:
            self.freq_unit.addItem(unit, unit)
        self.freq_unit.setFixedSize(76, 28)
        self.freq_slider = TickSlider()
        self.freq_value.valueChanged.connect(self._value_typed)
        self.freq_unit.currentIndexChanged.connect(lambda _i: self._unit_picked())
        self.freq_slider.valueChanged.connect(self._slid)
        self.freq_slider.sliderReleased.connect(self._defrag_changed)
        self._set_unit("days", 30 * 24)
        self.row_days = maintenance.row("Frequency", "", [self.freq_value, self.freq_unit, self.freq_slider])

        security = self.section(lay, "Security")
        rotate = small_button("Rotate key…")
        rotate.clicked.connect(self.rotateRequested)
        security.row("Rotate DEK (Sever & Isolate)",
                     "A new data encryption key. Every trusted device must pair again, and deleted files "
                     "are removed for good.", [rotate])
        rename = small_button("Change…")
        rename.clicked.connect(self.renameRequested)
        security.row("Change vault name", "Renames the .scaf file. The vault locks and asks for its password again.",
                     [rename])
        password = small_button("Change…")
        password.clicked.connect(self.changePasswordRequested)
        security.row("Change password", "The master password and PIN of this vault", [password])
        delete = security.row("Permanently delete vault", FUTURE, [small_button("Delete vault")], danger=True)
        delete.set_available(False, FUTURE)

        about = self.section(lay, "Updates")
        self.auto_update = QCheckBox("On")
        self.auto_update.setObjectName("rowCheck")
        self.auto_update.setCursor(Qt.PointingHandCursor)
        self.auto_update.clicked.connect(self.updatesToggled)          # clicks only: set_updates() changes nothing
        self.row_auto_update = about.row(
            "Check for updates",
            "Asks monologvault.org once a day whether there is a newer version. Nothing about you or your "
            "vaults is sent, and nothing is downloaded until you say so.", [self.auto_update])
        self.update_now = small_button("Check now")
        self.update_now.clicked.connect(self.updateCheckRequested)
        self.row_version = about.row("MonoLog Vault", "", [self.update_now])

        lay = self.add_page("ribbon", "Customize Ribbon",
                            "Choose which tabs, groups and buttons appear. Use the arrows to reorder.")
        self.customizer = RibbonCustomizer()
        self.customizer.applied.connect(self.ribbonApplied)
        lay.insertWidget(lay.count() - 1, self.customizer)
        self._loading = False
        self.show_page("general")

    def _pick(self, mode=None, colour=None):
        current = theme.current()
        self.themeChosen.emit(mode or current["mode"], colour or current["colour"])

    def set_theme(self, choice: dict):
        self.mode_buttons[choice["mode"]].setChecked(True)
        self.swatches[choice["colour"]].setChecked(True)
        self.row_colour.set_sub(theme.COLOURS[choice["colour"]][0])

    def set_updates(self, available: bool, enabled: bool, version: str, last: str, checking: bool):
        """available: False in a build without a release key, which cannot verify an update."""
        self.auto_update.setChecked(enabled and available)
        self.row_version.title.setText(f"MonoLog Vault {version}")
        self.row_version.set_sub(last if available else "This build has no release key, so it can't check for "
                                                        "updates.")
        self.row_auto_update.set_available(available)
        self.update_now.setEnabled(available and not checking)

    def set_defrag(self, enabled: bool, hours: int, unit: str, last: str):
        self._loading = True
        self.auto_defrag.setChecked(enabled)
        self._set_unit(unit, hours)
        self._enable_frequency(enabled)
        self.row_days.set_sub(last)
        self._loading = False

    def frequency_hours(self) -> int:
        return self.freq_value.value() * FREQUENCY_UNITS[self._unit]["hours"]

    def _set_unit(self, unit: str, hours: int):
        """Shows hours in unit (converted and kept inside that unit's range)."""
        unit = unit if unit in FREQUENCY_UNITS else "days"
        spec = FREQUENCY_UNITS[unit]
        lo, hi = spec["stops"][0], spec["stops"][-1]
        value = min(hi, max(lo, round(hours / spec["hours"])))
        self._unit = unit
        widgets = (self.freq_value, self.freq_unit, self.freq_slider)
        blocked = [w.blockSignals(True) for w in widgets]
        self.freq_unit.setCurrentIndex(self.freq_unit.findData(unit))
        self.freq_value.setRange(lo, hi)
        self.freq_value.setValue(value)
        self.freq_slider.set_stops(spec["stops"], spec["major"])
        self.freq_slider.setValue(self.freq_slider.nearest(value))
        for w, b in zip(widgets, blocked):
            w.blockSignals(b)

    def _unit_picked(self):
        self._set_unit(self.freq_unit.currentData(), self.frequency_hours())
        self._defrag_changed()

    def _value_typed(self, value: int):
        blocked = self.freq_slider.blockSignals(True)
        self.freq_slider.setValue(self.freq_slider.nearest(value))
        self.freq_slider.blockSignals(blocked)
        self._defrag_changed()

    def _slid(self, index: int):
        blocked = self.freq_value.blockSignals(True)
        self.freq_value.setValue(self.freq_slider.stops[index])
        self.freq_value.blockSignals(blocked)
        if not self.freq_slider.isSliderDown():   # a drag is saved when it ends
            self._defrag_changed()

    def _enable_frequency(self, on: bool):
        for w in (self.freq_value, self.freq_unit, self.freq_slider):
            w.setEnabled(on)

    def _defrag_changed(self):
        self._enable_frequency(self.auto_defrag.isChecked())
        if not self._loading:
            self.defragChanged.emit(self.auto_defrag.isChecked(), self.frequency_hours(), self._unit)

    def set_ribbon(self, layout):
        self.customizer.set_layout(layout)


__all__ = ["FilePage", "SettingsPage", "SideNav", "Card", "CardRow", "Backstage", "RibbonCustomizer",
           "FREQUENCY_UNITS", "TickSlider", "SHOW_IN_FOLDER"]
