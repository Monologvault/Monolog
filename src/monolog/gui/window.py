"""MainWindow for the desktop app.

Figma's absolute frames are rebuilt with box/grid layouts (margins and
spacings taken from the frame coordinates). The window knows nothing about
the vault: it renders what the controller hands it and emits a Qt Signal for
every user action.
"""
from PySide6.QtCore import QEvent, QItemSelectionModel, QMimeData, QRect, QSize, Qt, QTimer, Signal
from PySide6.QtGui import QDrag, QKeySequence, QPainter, QPen, QPixmap, QShortcut
from PySide6.QtWidgets import (
    QApplication, QButtonGroup, QComboBox,
    QAbstractItemView, QFrame, QGridLayout, QHBoxLayout, QHeaderView, QLineEdit, QListView, QListWidget,
    QListWidgetItem, QMainWindow, QMenu, QPushButton, QScrollArea, QStackedLayout, QStackedWidget,
    QToolButton, QTreeWidget, QTreeWidgetItem, QVBoxLayout, QWidget, QLabel,
)

from monolog import APP_TITLE, VERSION_LABEL  # window title, defined once in monolog/__init__.py
from monolog.gui import theme
from monolog.gui.keytips import KeyTips
from monolog.gui.pages import FilePage, SettingsPage
from monolog.gui.zoom import factor, forget_spacers, px, refit, set_fixed
from monolog.gui.widgets import (
    ROLE_DELETED, ROLE_DOT, ROLE_HEADER, ROLE_PAYLOAD, ClickableFrame, EditableName, Label, ProgressCard,
    RibbonButton, RibbonGroup, RowDelegate, SvgIcon, VSep, WrapText, icon, icon_button, repolish, small_button,
    token,
)

class PageStack(QStackedWidget):
    """A QStackedWidget that asks only for the room its current page needs
    (Qt's asks for the largest page's), so a hidden page never makes the
    window bigger. Used for the window's pages, the ribbons and the tab bodies."""

    def __init__(self, parent=None):
        super().__init__(parent)
        self.currentChanged.connect(lambda _i: self.updateGeometry())

    def sizeHint(self):
        page = self.currentWidget()
        return page.sizeHint() if page is not None else super().sizeHint()

    def minimumSizeHint(self):
        page = self.currentWidget()
        return page.minimumSizeHint() if page is not None else super().minimumSizeHint()

    def hasHeightForWidth(self):
        # Pages lay out their own wrapped text. Reported upwards, their
        # *preferred* height would be taken as a required one by the window's
        # scroll area, which would then scroll pages that fit.
        return False


FIGMA_SIZE = QSize(1440, 900)          # every frame on the page is 1440 x 900
MIN_SIZE = QSize(1024, 640)


# ---------------------------------------------------------------------------
# Shared chrome
# ---------------------------------------------------------------------------


class TitleBar(QFrame):
    """34 px bar with the app name only (no vault file name, by request)."""

    def __init__(self, parent=None):
        super().__init__(parent)
        self.setObjectName("titleBar")
        self.setFixedHeight(34)
        lay = QHBoxLayout(self)
        lay.setContentsMargins(14, 0, 14, 1)
        lay.setSpacing(14)
        lay.addWidget(Label("MonoLog", "appName"))
        lay.addStretch(1)

    def set_vault(self, name: str, unlocked: bool):
        """Kept for callers; the bar no longer shows the vault."""


class StatusBar(QFrame):
    """26 px bar: counts on the left, mesh state on the right. It never makes
    the window wider: when the labels do not fit (a narrow window, a large
    zoom), the right side drops its optional labels in the order given to
    set_right(), then the last message on the left is cut short with "…"
    (its full text in the tooltip)."""

    def __init__(self, parent=None):
        super().__init__(parent)
        self.setObjectName("statusBar")
        self.setFixedHeight(26)
        lay = QHBoxLayout(self)
        lay.setContentsMargins(14, 1, 14, 0)
        lay.setSpacing(18)
        self._left = QHBoxLayout()
        self._left.setSpacing(18)
        self._right = QHBoxLayout()
        self._right.setSpacing(22)
        lay.addLayout(self._left)
        lay.addStretch(1)
        lay.addLayout(self._right)
        self.left_labels, self.right_labels = [], []
        self._drop = []

    @staticmethod
    def _fill(layout, labels, texts):
        while len(labels) < len(texts):
            label = Label("", "statusText")
            label.setMinimumWidth(1)           # the bar decides what fits, not the labels
            labels.append(label)
            layout.addWidget(label)
        for label, text in zip(labels, texts + [""] * (len(labels) - len(texts))):
            tone = "warn" if text.startswith("!") else ""
            label.full_text = text.lstrip("!")
            label.setText(label.full_text)
            label.setToolTip("")
            label.setVisible(bool(text))
            if label.property("tone") != tone:
                label.setProperty("tone", tone)
                repolish(label)

    def set_left(self, texts):
        self._fill(self._left, self.left_labels, list(texts))
        self._fit()

    def set_right(self, texts, drop=()):
        """drop: indexes into texts, in the order they may be hidden for room."""
        texts = list(texts)
        self._fill(self._right, self.right_labels, texts)
        self._drop = [self.right_labels[i] for i in drop if 0 <= i < len(texts)]
        self._fit()

    def _fit(self):
        lay = self.layout()
        m = lay.contentsMargins()
        room = self.width() - m.left() - m.right()
        left = [label for label in self.left_labels if getattr(label, "full_text", "")]
        right = [label for label in self.right_labels if getattr(label, "full_text", "")]
        for label in left + right:
            if label.text() != label.full_text:
                label.setText(label.full_text)
                label.setToolTip("")

        def span(labels, gap):
            return sum(label.sizeHint().width() for label in labels) + gap * max(0, len(labels) - 1)

        def need():
            return span(left, self._left.spacing()) + span(shown, self._right.spacing()) + \
                (lay.spacing() if left and shown else 0)

        shown = list(right)
        for label in self._drop:
            if need() <= room:
                break
            if label in shown:
                shown.remove(label)
        for label in right:
            label.setVisible(label in shown)
        over = need() - room
        if over > 0 and left:
            last = left[-1]
            pad = last.sizeHint().width() - last.fontMetrics().horizontalAdvance(last.full_text)
            width = max(0, last.fontMetrics().horizontalAdvance(last.full_text) - over - pad)
            last.setText(last.fontMetrics().elidedText(last.full_text, Qt.ElideRight, width))
            last.setToolTip(last.full_text)

    def resizeEvent(self, event):
        super().resizeEvent(event)
        self._fit()

    def apply_zoom(self, _factor=None):
        QTimer.singleShot(0, self._fit)


# ---------------------------------------------------------------------------
# Welcome page (frames "Welcome: vault picker" / "unlock dialog" / "clone")
# ---------------------------------------------------------------------------
class VaultTile(ClickableFrame):
    """360 x 120 tile: lock icon tile, name, path, 'Last opened', Locked chip."""

    menuRequested = Signal(object)          # global position

    def __init__(self, entry: dict, parent=None):
        super().__init__(parent)
        self.entry = entry
        self.setObjectName("vaultTile")
        self.setFixedSize(360, 120)
        self.setToolTip(entry["path"])
        self.setContextMenuPolicy(Qt.CustomContextMenu)
        self.customContextMenuRequested.connect(lambda pos: self.menuRequested.emit(self.mapToGlobal(pos)))
        lay = QVBoxLayout(self)
        lay.setContentsMargins(15, 15, 17, 15)
        lay.setSpacing(0)

        top = QHBoxLayout()
        top.setSpacing(12)
        icon_bg = QFrame()
        icon_bg.setObjectName("tileIconBg")
        icon_bg.setFixedSize(40, 40)
        ib = QHBoxLayout(icon_bg)
        ib.setContentsMargins(9, 9, 9, 9)
        self.lock = SvgIcon("lock.svg")
        self.lock_active = SvgIcon("lock_active.svg")
        ib.addWidget(self.lock)
        ib.addWidget(self.lock_active)
        top.addWidget(icon_bg, 0, Qt.AlignTop)
        names = QVBoxLayout()
        names.setContentsMargins(0, 2, 0, 0)
        names.setSpacing(4)
        self.name_label = Label("", "tileName")
        names.addWidget(self.name_label)
        self.path_label = Label("", "tilePath")
        names.addWidget(self.path_label)
        self.apply_zoom()
        names.addStretch(1)
        top.addLayout(names, 1)
        lay.addLayout(top)
        lay.addStretch(1)

        bottom = QHBoxLayout()
        bottom.addWidget(Label(entry.get("meta", ""), "tileMeta"))
        bottom.addStretch(1)
        chip = Label("Missing" if entry.get("missing") else "Locked", "tileChip")
        chip.setFixedHeight(20)
        bottom.addWidget(chip)
        lay.addLayout(bottom)
        self.set_selected(False)

    def apply_zoom(self, _factor=None):
        for label, text in ((self.name_label, self.entry["name"]), (self.path_label, self.entry["folder"])):
            label.setText(label.fontMetrics().elidedText(text, Qt.ElideMiddle, px(270)))

    def set_selected(self, selected: bool):
        self.setProperty("selected", selected)
        self.lock.setVisible(not selected)
        self.lock_active.setVisible(selected)
        repolish(self)


class ActionTile(ClickableFrame):
    """Dashed 360 x 120 tile: 24 px icon over a 13 px label."""

    def __init__(self, icon_name: str, text: str, parent=None):
        super().__init__(parent)
        self.setObjectName("actionTile")
        self.setFixedSize(360, 120)
        lay = QVBoxLayout(self)
        lay.setContentsMargins(0, 27, 0, 0)
        lay.setSpacing(16)
        lay.addWidget(SvgIcon(icon_name), 0, Qt.AlignHCenter)
        label = Label(text, "actionTileLabel")
        label.setAlignment(Qt.AlignHCenter)
        lay.addWidget(label)
        lay.addStretch(1)


def square_button(icon_name: str, tip: str, checkable: bool = False) -> QToolButton:
    button = QToolButton()
    button.setObjectName("squareButton")
    button.setIcon(icon(icon_name))
    button.setIconSize(QSize(16, 16))
    button.setToolTip(tip)
    button.setCheckable(checkable)
    button.setCursor(Qt.PointingHandCursor)
    return button


class WelcomePage(QWidget):
    """Vault picker. Tiles (grid) or a compact table (list) for many vaults;
    both scroll. Right-click a vault to open, show, remove or delete it."""

    createVault = Signal()
    openVaultFile = Signal()
    vaultChosen = Signal(str)
    cloneVault = Signal()
    showVaultInFolder = Signal(str)
    removeVault = Signal(str)               # from the home list only; the file stays
    deleteVault = Signal(str)               # deletes the vault's files
    viewModeChanged = Signal(str)           # "grid" | "list"
    aboutRequested = Signal()

    def __init__(self, parent=None):
        super().__init__(parent)
        self.setObjectName("welcomePage")
        self.setAttribute(Qt.WA_StyledBackground, True)     # the theme tints Home
        page = QVBoxLayout(self)
        page.setContentsMargins(0, 0, 0, 0)
        page.setSpacing(0)
        self.title_bar = TitleBar(self)
        self.title_bar.hide()              # 0.1.3: the window's own title already says MonoLog Vault

        body = QVBoxLayout()
        body.setContentsMargins(80, 36, 80, 24)
        body.setSpacing(0)
        body.addWidget(Label("Welcome to MonoLog", "welcomeTitle"))
        body.addSpacing(3)
        self.subtitle = Label("Open an existing vault or create a new one.", "welcomeSubtitle")
        body.addWidget(self.subtitle)
        body.addSpacing(38)

        row = QHBoxLayout()
        row.setSpacing(8)
        row.addWidget(Label("Vaults", "sectionTitle"))
        row.addSpacing(22)
        self.new_button = square_button("plus_small.svg", "New vault: choose where to save the .scaf file (Alt, N)")
        self.new_button.clicked.connect(self.createVault)
        self.open_button = square_button("open_vault_small.svg", "Open a vault file… (Alt, O)")
        self.open_button.clicked.connect(self.openVaultFile)
        self.clone_button = square_button("link_small.svg", "Clone a vault from a peer (Alt, C)")
        self.clone_button.clicked.connect(self.cloneVault)
        for b in (self.new_button, self.open_button, self.clone_button):
            row.addWidget(b)
        row.addStretch(1)
        self.grid_button = square_button("view_grid.svg", "Show vaults as tiles", checkable=True)
        self.list_button = square_button("view_list.svg", "Show vaults as a list (for many vaults)",
                                         checkable=True)
        self.grid_button.clicked.connect(lambda: self.set_view_mode("grid", emit=True))
        self.list_button.clicked.connect(lambda: self.set_view_mode("list", emit=True))
        row.addWidget(self.grid_button)
        row.addWidget(self.list_button)
        body.addLayout(row)
        body.addSpacing(22)

        # grid view (scrolls when there are many tiles)
        grid_host = QWidget()
        grid_host.setObjectName("welcomeScrollBody")
        self.grid = QGridLayout(grid_host)
        self.grid.setContentsMargins(0, 0, 0, 0)
        self.grid.setHorizontalSpacing(24)
        self.grid.setVerticalSpacing(24)
        self.grid.setAlignment(Qt.AlignLeft | Qt.AlignTop)
        self.grid_scroll = QScrollArea()
        self.grid_scroll.setObjectName("welcomeScroll")
        self.grid_scroll.setWidgetResizable(True)
        self.grid_scroll.setFrameShape(QFrame.NoFrame)
        self.grid_scroll.setHorizontalScrollBarPolicy(Qt.ScrollBarAlwaysOff)
        self.grid_scroll.setWidget(grid_host)
        self.grid_scroll.viewport().installEventFilter(self)     # re-flow the tiles on resize

        # list view
        self.table = QTreeWidget()
        self.table.setObjectName("trustedTable")
        self.table.setColumnCount(3)
        self.table.setHeaderLabels(["Vault", "Location", "Modified"])
        self.table.setRootIsDecorated(False)
        self.table.setIndentation(0)
        self.table.setUniformRowHeights(True)
        self.table.setSelectionMode(QAbstractItemView.SingleSelection)
        self.table.setIconSize(QSize(18, 18))
        self.table.setItemDelegate(RowDelegate(self.table, row_height=34, first_pad=13, icon_text_x=41))
        self.table.setContextMenuPolicy(Qt.CustomContextMenu)
        self.table.customContextMenuRequested.connect(self._table_menu)
        self.table.itemActivated.connect(lambda item, _c: self.vaultChosen.emit(item.data(0, ROLE_PAYLOAD)))
        self.table.itemClicked.connect(lambda item, _c: self.vaultChosen.emit(item.data(0, ROLE_PAYLOAD)))
        header = self.table.header()
        header.setSectionsClickable(False)
        header.setStretchLastSection(False)
        header.setSectionResizeMode(0, QHeaderView.Interactive)
        header.setSectionResizeMode(1, QHeaderView.Stretch)
        header.setSectionResizeMode(2, QHeaderView.Interactive)
        header.resizeSection(0, 300)
        header.resizeSection(2, 160)
        self.list_box = QFrame()
        self.list_box.setObjectName("listBox")
        lb = QVBoxLayout(self.list_box)
        lb.setContentsMargins(0, 0, 0, 0)
        lb.addWidget(self.table)
        self.list_empty = Label("No vaults yet. Use + to create one, or the folder button to open one.",
                                "welcomeSubtitle")

        self.views = QStackedWidget()
        self.views.addWidget(self.grid_scroll)
        list_page = QWidget()
        lp = QVBoxLayout(list_page)
        lp.setContentsMargins(0, 0, 0, 0)
        lp.setSpacing(12)
        lp.addWidget(self.list_box, 1)
        lp.addWidget(self.list_empty)
        self.views.addWidget(list_page)
        body.addWidget(self.views, 1)
        body.addSpacing(10)
        self.about_link = QLabel(f'MonoLog Vault {VERSION_LABEL} · <a href="about" style="color: inherit;">About</a>')
        self.about_link.setObjectName("dropHint")
        self.about_link.setTextFormat(Qt.RichText)
        self.about_link.linkActivated.connect(lambda _href: self.aboutRequested.emit())
        body.addWidget(self.about_link)
        page.addLayout(body, 1)

        self.new_tile = ActionTile("plus.svg", "New vault")
        self.new_tile.clicked.connect(self.createVault)
        self.clone_tile = ActionTile("link.svg", "Clone from Peer")
        self.clone_tile.clicked.connect(self.cloneVault)
        self.tiles = []
        self.entries = []
        self._columns_shown = 0
        self.view_mode = "grid"
        self.set_view_mode("grid")
        self.set_vaults([])

    # -- view mode ---------------------------------------------------------------
    def set_view_mode(self, mode: str, emit: bool = False):
        self.view_mode = "list" if mode == "list" else "grid"
        self.grid_button.setChecked(self.view_mode == "grid")
        self.list_button.setChecked(self.view_mode == "list")
        self.views.setCurrentIndex(1 if self.view_mode == "list" else 0)
        if emit:
            self.viewModeChanged.emit(self.view_mode)

    # -- contents ----------------------------------------------------------------
    def set_vaults(self, entries):
        self.entries = list(entries)
        for tile in self.tiles:
            self.grid.removeWidget(tile)
            tile.hide()                       # gone now, not at the next event-loop turn
            tile.deleteLater()
        self.tiles = []
        for entry in self.entries:
            tile = VaultTile(entry)
            tile.clicked.connect(lambda p=entry["path"]: self.vaultChosen.emit(p))
            tile.menuRequested.connect(lambda pos, e=entry: self._vault_menu(e, pos))
            self.tiles.append(tile)
        self._layout_tiles(force=True)

        self.table.clear()
        for entry in self.entries:
            item = QTreeWidgetItem([entry["name"], entry["folder"], entry.get("modified", "")])
            item.setIcon(0, icon("lock.svg"))
            item.setToolTip(1, entry["path"])
            item.setData(0, ROLE_PAYLOAD, entry["path"])
            self.table.addTopLevelItem(item)
        self.list_box.setVisible(bool(self.entries))
        self.list_empty.setVisible(not self.entries)

    def _layout_tiles(self, force: bool = False):
        """As many 360 px columns as fit (fewer when zoomed in), with the two
        action tiles side by side after the vaults when there is room."""
        tile_w = self.new_tile.minimumWidth()
        gap = max(0, self.grid.horizontalSpacing())
        columns = max(1, (self.grid_scroll.viewport().width() + gap) // (tile_w + gap))
        if columns == self._columns_shown and not force:
            return
        self._columns_shown = columns
        for tile in self.tiles + [self.new_tile, self.clone_tile]:
            self.grid.removeWidget(tile)
        for i, tile in enumerate(self.tiles):
            self.grid.addWidget(tile, i // columns, i % columns)
        base = len(self.tiles)
        for j, tile in enumerate((self.new_tile, self.clone_tile)):
            if columns < 2 or base % columns + 2 <= columns:
                k = base + j
            else:
                k = (base // columns + 1) * columns + j
            self.grid.addWidget(tile, k // columns, k % columns)

    def eventFilter(self, obj, event):
        if event.type() == QEvent.Resize and obj is self.grid_scroll.viewport():
            self._layout_tiles()
        return super().eventFilter(obj, event)

    def apply_zoom(self, _factor=None):
        # The tiles are resized by the same pass that calls this: re-flow after it.
        QTimer.singleShot(0, lambda: self._layout_tiles(force=True))
        QTimer.singleShot(0, self._fit_height)

    def _fit_height(self):
        # On a very short window (design px, so it scales with zoom) the
        # subtitle gives its room to the vaults.
        self.subtitle.setVisible(self.height() / factor() >= 340)

    def resizeEvent(self, event):
        super().resizeEvent(event)
        self._fit_height()

    def about_anchor(self) -> QRect:
        """Just after the 'About' link, for its key tip (the label spans the page)."""
        x = self.about_link.fontMetrics().horizontalAdvance(f"MonoLog Vault {VERSION_LABEL} · About")
        return QRect(x + px(6), 0, 0, self.about_link.height())

    def vault_at(self, n: int):
        """The path of the n-th vault (from 0) as shown in the current view."""
        if self.view_mode == "list":
            item = self.table.topLevelItem(n)
            return item.data(0, ROLE_PAYLOAD) if item is not None else None
        return self.tiles[n].entry["path"] if n < len(self.tiles) else None

    def set_selected(self, path: str):
        for tile in self.tiles:
            tile.set_selected(tile.entry["path"] == path)
        if not path:
            self.table.clearSelection()

    def _table_menu(self, pos):
        item = self.table.itemAt(pos)
        if item is None:
            return
        path = item.data(0, ROLE_PAYLOAD)
        entry = next((e for e in self.entries if e["path"] == path), None)
        if entry:
            self._vault_menu(entry, self.table.viewport().mapToGlobal(pos))

    def _vault_menu(self, entry: dict, global_pos):
        path = entry["path"]
        menu = QMenu(self)
        menu.addAction("Open…", lambda: self.vaultChosen.emit(path)).setEnabled(not entry.get("missing"))
        menu.addAction("Show in folder", lambda: self.showVaultInFolder.emit(path)).setEnabled(
            not entry.get("missing"))
        menu.addSeparator()
        menu.addAction("Remove from Home", lambda: self.removeVault.emit(path))
        menu.addAction("Delete vault…", lambda: self.deleteVault.emit(path)).setEnabled(not entry.get("missing"))
        menu.exec(global_pos)


# ---------------------------------------------------------------------------
# Ribbons (frames "Home tab" and "Mesh tab")
# ---------------------------------------------------------------------------
class Ribbon(QFrame):
    """A ribbon that always fits the window, at any zoom.

    Width: large buttons (icon over label, the Figma design) when there is room,
    otherwise every button shows its icon only, with the label as its tooltip.
    Height (set by VaultPage): full; short (group captions hidden); low (icons
    only, lower buttons). The ribbon never asks for more width than it gets
    (minimumSizeHint), so it cannot push the window wider than the screen."""
    HEIGHTS = {"full": 92, "short": 74, "low": 52}

    def __init__(self, parent=None):
        super().__init__(parent)
        self.setObjectName("ribbon")
        self.setFixedHeight(self.HEIGHTS["full"])
        self.compact = False                  # too narrow for the large buttons
        self.height_mode = "full"
        self._full_width = 0                  # design px the large buttons need, measured while shown

    @property
    def short(self) -> bool:
        return self.height_mode != "full"

    def minimumSizeHint(self):
        return QSize(0, super().minimumSizeHint().height())

    def groups(self):
        return self.findChildren(RibbonGroup)

    def _apply_mode(self):
        icon_only = self.compact or self.height_mode == "low"
        low = self.height_mode == "low"
        for button in self.findChildren(RibbonButton):
            button.set_mode(icon_only, low)
        self._extra_mode(icon_only, low)

    def _extra_mode(self, icon_only: bool, low: bool):
        """Buttons that are not RibbonButtons (Exit Vault) switch here."""

    def fit(self):
        if not self.compact and self.height_mode != "low":
            layout = self.layout()
            layout.activate()
            self._full_width = layout.minimumSize().width() / factor()
        compact = self.width() < self._full_width * factor()
        if compact != self.compact:
            self.compact = compact
            self._apply_mode()

    def set_height_mode(self, mode: str):
        if mode == self.height_mode:
            return
        self.height_mode = mode
        for group in self.groups():
            group.caption.setVisible(mode == "full")
        set_fixed(self, height=self.HEIGHTS[mode])
        self._apply_mode()

    def resizeEvent(self, event):
        super().resizeEvent(event)
        self.fit()

    def apply_zoom(self, _factor=None):
        QTimer.singleShot(0, self.fit)        # after the zoom pass has resized the buttons

    # -- groups, by id, so Customize Ribbon can hide and reorder them ------------
    def _start(self):
        lay = QHBoxLayout(self)
        lay.setContentsMargins(10, 0, 13, 0)
        lay.setSpacing(0)
        self._groups = {}                     # id -> (RibbonGroup, VSep, {button id: widget}, trailing)
        self._order = []
        return lay

    def _group(self, gid: str, caption: str, buttons, trailing: bool = False, **kwargs):
        """buttons: [(id, widget)]. Returns the RibbonGroup."""
        group = RibbonGroup(caption, [w for _, w in buttons], **kwargs)
        sep = VSep()
        # Before apply_layout makes them visible: a visible widget with no
        # parent opens as its own window, which flashed by at every launch.
        group.setParent(self)
        sep.setParent(self)
        self._groups[gid] = (group, sep, dict(buttons), trailing)
        self._order.append(gid)
        return group

    def _finish(self):
        self.apply_layout({"groups": [{"id": g, "visible": True,
                                       "buttons": [{"id": b, "visible": True} for b in self._groups[g][2]]}
                                      for g in self._order]})

    def button(self, bid: str):
        return next((g[2][bid] for g in self._groups.values() if bid in g[2]), None)

    def apply_layout(self, tab: dict):
        """tab: one tab of ribbon_layout (its "groups"). Groups and buttons in
        that order; hidden ones stay alive (their shortcuts still work)."""
        lay = self.layout()
        forget_spacers(lay)
        while lay.count():
            lay.takeAt(0)
        normal, trailing = [], []
        for g in tab["groups"]:
            if g["id"] not in self._groups:
                continue
            group, sep, buttons, is_trailing = self._groups[g["id"]]
            shown = group.arrange([(buttons[b["id"]], b["visible"]) for b in g["buttons"] if b["id"] in buttons])
            visible = g["visible"] and shown > 0
            group.setVisible(visible)
            sep.setVisible(visible)
            (trailing if is_trailing else normal).append((group, sep))
        for group, sep in normal:
            lay.addWidget(group)
            lay.addWidget(sep, 0, Qt.AlignVCenter)
        lay.addStretch(1)
        for group, sep in trailing:
            lay.addWidget(sep, 0, Qt.AlignVCenter)
            lay.addSpacing(5)
            lay.addWidget(group)
        self._full_width = 0
        self.compact = False
        self._apply_mode()
        refit(self)
        QTimer.singleShot(0, self.fit)


class HomeRibbon(Ribbon):
    def __init__(self, parent=None):
        super().__init__(parent)
        self._start()
        self.ingest_file = RibbonButton("Ingest File", "ingest_file.svg")
        self.ingest_folder = RibbonButton("Ingest Folder", "ingest_folder.svg")
        self.new_folder = RibbonButton("New Folder", "new_folder.svg")
        self.open = RibbonButton("Open", "open.svg")
        self.export = RibbonButton("Export", "export.svg")
        self.rename = RibbonButton("Rename", "rename.svg")
        self.recycle = RibbonButton("Move to\nRecycle Bin", "recycle.svg", width=90)
        self.restore = RibbonButton("Restore\nDeleted", "restore.svg")
        self.ingest_file.setToolTip("Ingest files into this folder (Alt, H, I)")
        self.ingest_folder.setToolTip("Ingest a folder into this folder (Alt, H, G)")
        self.new_folder.setToolTip("New folder (Alt, H, N)")
        self.open.setToolTip("Open the selected file (Enter)")
        self.export.setToolTip("Export the selection to a folder on this computer (Alt, H, E)")
        self.rename.setToolTip("Rename the selected file or folder (F2)")
        self.restore.setToolTip("Bring back files that were moved to the Recycle Bin (Alt, H, U)")
        self.recycle.setToolTip("Move the selection to the Recycle Bin (Delete)")
        self._group("add", "Add to vault", [("ingest_file", self.ingest_file), ("ingest_folder", self.ingest_folder),
                                            ("new_folder", self.new_folder)])
        self._group("open", "Open and export", [("open", self.open), ("export", self.export)])
        self._group("organize", "Organize", [("rename", self.rename), ("recycle", self.recycle),
                                             ("restore", self.restore)])

        self.exit = QToolButton()
        self.exit.setObjectName("exitButton")
        self.exit.setText("Exit Vault")
        self.exit.setToolTip("Save, lock this vault and return to the vault list (MonoLog stays open)")
        self.exit.setIcon(icon("exit.svg"))
        self.exit.setIconSize(QSize(24, 24))
        self.exit.setToolButtonStyle(Qt.ToolButtonTextUnderIcon)
        self.exit.setFixedSize(96, 56)
        self.exit.setCursor(Qt.PointingHandCursor)
        self.exit_group = self._group("exit", "Save and lock", [("exit", self.exit)], trailing=True, pad=0, top=7)
        self.exit_group.setFixedWidth(114)
        self.exit_group.row.setAlignment(Qt.AlignHCenter)
        self._finish()

    def _extra_mode(self, icon_only: bool, low: bool):
        self.exit.setToolButtonStyle(Qt.ToolButtonIconOnly if icon_only else Qt.ToolButtonTextUnderIcon)
        set_fixed(self.exit, 44 if icon_only else 96, 40 if low else 56)
        set_fixed(self.exit_group, width=60 if icon_only else 114)


class RibbonCombo(QWidget):
    """'Sort by' / 'Group by': a caption over a drop-down (View tab)."""

    def __init__(self, caption: str, choices, extra=None, parent=None):
        super().__init__(parent)
        lay = QVBoxLayout(self)
        lay.setContentsMargins(8, 8, 8, 0)
        lay.setSpacing(4)
        self.caption = Label(caption, "comboCaption")
        lay.addWidget(self.caption)
        row = QHBoxLayout()
        row.setSpacing(4)
        self.combo = QComboBox()
        self.combo.setObjectName("ribbonCombo")
        self.combo.setFixedWidth(132)
        for key, label in choices:
            self.combo.addItem(label, key)
        row.addWidget(self.combo)
        if extra is not None:
            row.addWidget(extra)
        lay.addLayout(row)
        lay.addStretch(1)

    def key(self) -> str:
        return self.combo.currentData()

    def set_key(self, key: str):
        i = self.combo.findData(key)
        if i >= 0 and i != self.combo.currentIndex():
            self.combo.blockSignals(True)
            self.combo.setCurrentIndex(i)
            self.combo.blockSignals(False)


SORT_KEYS = (("name", "Name"), ("date", "Date modified"), ("size", "Size"), ("type", "Type"), ("sync", "Sync state"))
GROUP_KEYS = (("none", "None"), ("sync", "Sync state"), ("type", "Type"), ("date", "Date modified"))
STYLES = ("details", "icons", "list")


class ViewRibbon(Ribbon):
    """Panes, visual style, sort and group, soft-deleted files (0.1.3)."""
    previewToggled = Signal(bool)
    navToggled = Signal(bool)
    checkboxesToggled = Signal(bool)
    styleChosen = Signal(str)
    sortChanged = Signal(str, bool)          # key, descending
    groupChanged = Signal(str)
    showDeletedToggled = Signal(bool)

    def __init__(self, parent=None):
        super().__init__(parent)
        self._start()
        self.preview_pane = RibbonButton("Preview\nPane", "pane_preview.svg", toggle=True)
        self.nav_pane = RibbonButton("Navigation\nPane", "pane_nav.svg", width=80, toggle=True)
        self.checkboxes = RibbonButton("Item\nCheckboxes", "checkboxes.svg", width=80, toggle=True)
        self.preview_pane.setToolTip("Show or hide the preview pane (Alt, V, P)")
        self.nav_pane.setToolTip("Show the folder tree; drag files onto a folder to move them (Alt, V, N)")
        self.checkboxes.setToolTip("Tick boxes to select several items (Alt, V, C)")
        self._group("panes", "Panes and layout", [("preview_pane", self.preview_pane), ("nav_pane", self.nav_pane),
                                                  ("checkboxes", self.checkboxes)])
        self.details = RibbonButton("Details", "style_details.svg", toggle=True)
        self.icons = RibbonButton("Large Icons", "style_icons.svg", width=80, toggle=True)
        self.list = RibbonButton("List", "style_list.svg", toggle=True)
        self.style_buttons = {"details": self.details, "icons": self.icons, "list": self.list}
        self._styles = QButtonGroup(self)
        self._styles.setExclusive(True)
        for key, button in self.style_buttons.items():
            self._styles.addButton(button)
            button.clicked.connect(lambda _=False, k=key: self.styleChosen.emit(k))
        self._group("styles", "Visual styles", [("details", self.details), ("icons", self.icons),
                                                ("list", self.list)])
        self.order = QToolButton()
        self.order.setObjectName("orderButton")
        self.order.setCheckable(True)
        self.order.setFixedSize(26, 26)
        self.order.setCursor(Qt.PointingHandCursor)
        self.sort = RibbonCombo("Sort by", SORT_KEYS, extra=self.order)
        self.group = RibbonCombo("Group by", GROUP_KEYS)
        self._set_order_text(False)
        self.sort.combo.currentIndexChanged.connect(lambda _i: self._emit_sort())
        self.order.toggled.connect(lambda on: (self._set_order_text(on), self._emit_sort()))
        self.group.combo.currentIndexChanged.connect(lambda _i: self.groupChanged.emit(self.group.key()))
        self._group("sort", "Sort and group", [("sort", self.sort), ("group", self.group)], pad=4)
        self.show_deleted = RibbonButton("Show\nSoft-Deleted", "show_deleted.svg", width=86, toggle=True)
        self.show_deleted.setToolTip("Show deleted files, struck through; right-click one to restore it (Alt, V, D)")
        self._group("filters", "Vault filters", [("show_deleted", self.show_deleted)])
        self.preview_pane.toggled.connect(self.previewToggled)
        self.nav_pane.toggled.connect(self.navToggled)
        self.checkboxes.toggled.connect(self.checkboxesToggled)
        self.show_deleted.toggled.connect(self.showDeletedToggled)
        self._finish()

    def _extra_mode(self, icon_only: bool, low: bool):
        for combo in (self.sort, self.group):
            combo.caption.setVisible(not low)
            combo.layout().setContentsMargins(8, 4 if low else 8, 8, 0)

    def _set_order_text(self, descending: bool):
        self.order.setText("\u2193" if descending else "\u2191")
        self.order.setToolTip("Descending: click for ascending" if descending else "Ascending: click for descending")

    def _emit_sort(self):
        self.sortChanged.emit(self.sort.key(), self.order.isChecked())

    def set_state(self, view: dict):
        """Show the saved choices without emitting anything."""
        for button, on in ((self.preview_pane, view["preview"]), (self.nav_pane, view["nav"]),
                           (self.checkboxes, view["checkboxes"]), (self.show_deleted, view["deleted"]),
                           (self.order, view["desc"])):
            button.blockSignals(True)
            button.setChecked(on)
            button.blockSignals(False)
        self._set_order_text(view["desc"])
        for key, button in self.style_buttons.items():
            button.setChecked(key == view["style"])
        self.sort.set_key(view["sort"])
        self.group.set_key(view["group"])


class MeshRibbon(Ribbon):
    def __init__(self, parent=None):
        super().__init__(parent)
        self._start()
        self.auto_sync = RibbonButton("Auto-Sync\nRunning", "autosync.svg", width=86, height=70, toggle=True)
        self.auto_sync.setToolTip("Syncs with your trusted devices about a second after a change, and when one of "
                                  "them appears on the network")
        self._group("autosync", "After each change", [("auto_sync", self.auto_sync)], pad=11, top=4)
        self.beacon = RibbonButton("Pairing\nMode: Off", "beacon.svg", width=86, height=70, toggle=True)
        self.beacon.setToolTip("Pairing Mode (as in the CLI): lets a device pair with or clone this vault for 10 minutes")
        self._group("visibility", "Visibility", [("beacon", self.beacon)], pad=11, top=4)
        self.connect = RibbonButton("Connect\nto Peer", "connect.svg", width=80, height=66)
        self.trusted = RibbonButton("Trusted\nDevices", "trusted.svg", width=80, height=66)
        self.ledger = RibbonButton("Sync\nLedger", "ledger.svg", width=80, height=66)
        self.connect.setToolTip("Scan the local network for trusted peers and devices in pairing mode")
        self._group("peers", "Peers", [("connect", self.connect), ("trusted", self.trusted), ("ledger", self.ledger)],
                    pad=8, top=4)
        self._finish()

    def set_state(self, auto_sync: bool, beacon: bool):
        # The Auto-Sync button is "checked" (highlighted) while sync is PAUSED:
        # running is the normal state, a pause is what needs attention.
        for button, on, text in ((self.auto_sync, not auto_sync,
                                  f"Auto-Sync\n{'Running' if auto_sync else 'Paused'}"),
                                 (self.beacon, beacon, f"Pairing\nMode: {'On' if beacon else 'Off'}")):
            button.blockSignals(True)
            button.setChecked(on)
            button.setText(text)
            button.blockSignals(False)


# ---------------------------------------------------------------------------
# Home tab body: address row, file list, preview pane, pop-ups, drop zone
# ---------------------------------------------------------------------------
class FileList(QTreeWidget):
    COLUMNS = ("Name", "Date modified", "Size", "Sync")
    WIDTHS = (491, 277, 158, 214)     # x = 16 / 491 / 768 / 926 in the frame

    def __init__(self, parent=None):
        super().__init__(parent)
        self.setObjectName("fileList")
        self.setColumnCount(len(self.COLUMNS))
        self.setHeaderLabels(self.COLUMNS)
        self.setRootIsDecorated(False)
        self.setIndentation(0)
        self.setUniformRowHeights(True)
        self.setAllColumnsShowFocus(True)
        self.setSelectionMode(QAbstractItemView.ExtendedSelection)
        self.setSelectionBehavior(QAbstractItemView.SelectRows)
        self.setContextMenuPolicy(Qt.CustomContextMenu)
        self.setHorizontalScrollBarPolicy(Qt.ScrollBarAlwaysOff)
        self.setMouseTracking(True)
        self.setAcceptDrops(False)
        self.viewport().setAcceptDrops(False)
        self.setDragDropMode(QAbstractItemView.NoDragDrop)
        self.setIconSize(QSize(18, 18))
        self.setItemDelegate(RowDelegate(self, row_height=34, first_pad=16, icon_text_x=44, dot_column=3))
        header = self.header()
        header.setDefaultAlignment(Qt.AlignLeft | Qt.AlignVCenter)
        header.setSectionsClickable(False)
        header.setStretchLastSection(False)
        header.setMinimumSectionSize(60)
        header.setSectionResizeMode(0, QHeaderView.Stretch)
        for col in (1, 2, 3):
            header.setSectionResizeMode(col, QHeaderView.Interactive)
            header.resizeSection(col, self.WIDTHS[col])
        # Drag-selection box, painted by the list itself (see paintEvent).
        self._band_origin = None
        self._band_rect = None
        self._band_active = False
        self._band_add = False
        # Dragging selected rows onto a folder in the navigation pane moves them.
        self.move_drag = False
        self._drag_from = None
        self._drag_item = None

    def set_checkboxes(self, on: bool):
        self.itemDelegate().checkboxes = on
        self.viewport().update()

    def _on_checkbox(self, item, pos) -> bool:
        if item is None or not self.itemDelegate().checkboxes or not item.flags() & Qt.ItemIsSelectable:
            return False
        rect = self.visualItemRect(item)
        rect.setLeft(0)
        box = self.itemDelegate().checkbox_rect(rect)
        return box.adjusted(-px(5), -px(8), px(5), px(8)).contains(pos)

    # -- click-and-drag selection box -----------------------------------------
    # Painted straight onto the viewport after the rows, so the box and the
    # row highlights it selects are drawn in the same pass: no overlay widget
    # repainting out of step, and a solid line that cannot "crawl" as a dashed
    # pattern does when the rectangle resizes.

    def mousePressEvent(self, event):
        pos = event.position().toPoint()
        item = self.itemAt(pos)
        if event.button() == Qt.LeftButton and self._on_checkbox(item, pos):
            # An item checkbox adds or removes that row, keeping the rest.
            item.setSelected(not item.isSelected())
            self.setCurrentItem(item, 0, QItemSelectionModel.NoUpdate)
            return
        if (event.button() == Qt.LeftButton and self.move_drag and item is not None and item.isSelected()
                and not event.modifiers() & (Qt.ControlModifier | Qt.ShiftModifier)):
            # Pressed on the selection: wait to see whether this becomes a drag.
            self._drag_from, self._drag_item = pos, item
            self._band_origin = None
            return
        super().mousePressEvent(event)
        if event.button() == Qt.LeftButton:
            self._band_origin = pos
            self._band_active = False
            self._band_add = bool(event.modifiers() & (Qt.ControlModifier | Qt.ShiftModifier))

    def _start_move_drag(self):
        self._drag_from = self._drag_item = None
        drag = QDrag(self)
        data = QMimeData()
        data.setData(MOVE_MIME, b"1")          # the rows themselves stay in the app
        drag.setMimeData(data)
        drag.exec(Qt.MoveAction)

    def mouseMoveEvent(self, event):
        if self._drag_from is not None and event.buttons() & Qt.LeftButton:
            if (event.position().toPoint() - self._drag_from).manhattanLength() >= \
                    QApplication.startDragDistance():
                self._start_move_drag()
            return
        if self._band_origin is not None and event.buttons() & Qt.LeftButton:
            pos = event.position().toPoint()
            if not self._band_active and \
                    (pos - self._band_origin).manhattanLength() >= QApplication.startDragDistance():
                self._band_active = True
            if self._band_active:
                rect = QRect(self._band_origin, pos).normalized()
                command = QItemSelectionModel.Select if self._band_add else QItemSelectionModel.ClearAndSelect
                self.setSelection(rect, command | QItemSelectionModel.Rows)
                self._set_band(rect.intersected(self.viewport().rect()))
                return
        super().mouseMoveEvent(event)

    def mouseReleaseEvent(self, event):
        if self._drag_from is not None:
            # A click on the selection without a drag: select just that row.
            item, self._drag_from, self._drag_item = self._drag_item, None, None
            self.clearSelection()
            item.setSelected(True)
            self.setCurrentItem(item, 0, QItemSelectionModel.NoUpdate)
            return
        self._set_band(None)
        self._band_origin = None
        self._band_active = False
        super().mouseReleaseEvent(event)

    def _set_band(self, rect):
        old, self._band_rect = self._band_rect, rect
        if old == rect:
            return
        dirty = old.united(rect) if old is not None and rect is not None else (old or rect)
        if dirty is not None:
            self.viewport().update(dirty.adjusted(-2, -2, 2, 2))

    def paintEvent(self, event):
        super().paintEvent(event)
        band = self._band_rect
        if band is None or band.width() < 2 or band.height() < 2:
            return
        p = QPainter(self.viewport())
        p.setRenderHint(QPainter.Antialiasing, False)
        p.fillRect(band, token("ACCENT_BAND"))
        p.setPen(QPen(token("ACCENT"), 0))          # cosmetic 1 px, pixel-aligned
        p.setBrush(Qt.NoBrush)
        p.drawRect(band.adjusted(0, 0, -1, -1))
        p.end()


MOVE_MIME = "application/x-monolog-move"


class FileGrid(QListWidget):
    """The file list as names only in columns (List) or as tiles with a
    file-type icon (Large Icons). Items hold only the row's path, as in FileList."""
    SIZES = {"icons": ((48, 48), (112, 92)), "list": ((18, 18), (240, 30))}

    def __init__(self, parent=None):
        super().__init__(parent)
        self.setObjectName("fileGrid")
        self.setSelectionMode(QAbstractItemView.ExtendedSelection)
        self.setContextMenuPolicy(Qt.CustomContextMenu)
        self.setMovement(QListView.Static)
        self.setResizeMode(QListView.Adjust)
        self.setUniformItemSizes(True)
        self.setWordWrap(True)
        self.setTextElideMode(Qt.ElideMiddle)
        self.setMouseTracking(True)
        self.setFrameShape(QFrame.NoFrame)
        self.setDragDropMode(QAbstractItemView.NoDragDrop)
        self.setAcceptDrops(False)
        self.viewport().setAcceptDrops(False)
        self.mode = None
        self.move_drag = False
        self._drag_from = None
        self.set_mode("icons")

    def set_mode(self, mode: str):
        if mode == self.mode:
            return
        self.mode = mode
        icons = mode == "icons"
        self.setViewMode(QListView.IconMode if icons else QListView.ListMode)
        self.setFlow(QListView.LeftToRight if icons else QListView.TopToBottom)
        self.setWrapping(True)
        self.setSpacing(4 if icons else 0)
        self.setContentsMargins(0, 0, 0, 0)
        self.setViewportMargins(8, 8, 8, 8) if icons else self.setViewportMargins(8, 4, 8, 4)
        size, _grid = self.SIZES[mode]
        self.setIconSize(QSize(*size))
        self.apply_zoom()
        refit(self)

    def apply_zoom(self, _factor=None):
        w, h = self.SIZES[self.mode][1]
        self.setGridSize(QSize(px(w), px(h)))

    def mousePressEvent(self, event):
        pos = event.position().toPoint()
        item = self.itemAt(pos)
        if (event.button() == Qt.LeftButton and self.move_drag and item is not None and item.isSelected()
                and not event.modifiers() & (Qt.ControlModifier | Qt.ShiftModifier)):
            self._drag_from = pos
            return
        super().mousePressEvent(event)

    def mouseMoveEvent(self, event):
        if self._drag_from is not None and event.buttons() & Qt.LeftButton:
            if (event.position().toPoint() - self._drag_from).manhattanLength() >= \
                    QApplication.startDragDistance():
                self._drag_from = None
                drag = QDrag(self)
                data = QMimeData()
                data.setData(MOVE_MIME, b"1")
                drag.setMimeData(data)
                drag.exec(Qt.MoveAction)
            return
        super().mouseMoveEvent(event)

    def mouseReleaseEvent(self, event):
        if self._drag_from is not None:
            self._drag_from = None
            item = self.itemAt(event.position().toPoint())
            if item is not None:
                self.clearSelection()
                item.setSelected(True)
                self.setCurrentItem(item, QItemSelectionModel.NoUpdate)
            return
        super().mouseReleaseEvent(event)


class NavTree(QTreeWidget):
    """View > Navigation Pane: every folder of the vault. Click to open one;
    drop selected files on one to move them there (through the skewer, as
    Cut and Paste does)."""
    navigate = Signal(str)
    moveRequested = Signal(str)               # destination folder

    def __init__(self, parent=None):
        super().__init__(parent)
        self.setObjectName("navTree")
        self.setHeaderHidden(True)
        self.setColumnCount(1)
        self.setIndentation(16)
        self.setUniformRowHeights(True)
        self.setFixedWidth(220)
        self.setTextElideMode(Qt.ElideRight)     # long names end in "…"; no sideways scrolling
        self.setHorizontalScrollBarPolicy(Qt.ScrollBarAlwaysOff)
        self.header().setStretchLastSection(True)
        self.setFrameShape(QFrame.NoFrame)
        self.setIconSize(QSize(16, 16))
        self.setAcceptDrops(True)
        self.viewport().setAcceptDrops(True)
        self.setDropIndicatorShown(False)
        self.itemClicked.connect(lambda item, _c: self.navigate.emit(item.data(0, ROLE_PAYLOAD)))
        self._items = {}
        self._drop_item = None

    def set_folders(self, folders, current: str):
        """folders: every folder path ('/a/', '/a/b/'). Keeps what was expanded."""
        expanded = {p for p, it in self._items.items() if it.isExpanded()} or {"/"}
        self.blockSignals(True)
        self.clear()
        self._items = {}
        root = QTreeWidgetItem(["Vault"])
        root.setData(0, ROLE_PAYLOAD, "/")
        root.setIcon(0, icon("row_folder.svg"))
        self.addTopLevelItem(root)
        self._items["/"] = root
        for path in sorted(set(folders) - {"/"}, key=lambda p: p.lower()):
            parent_path = path.rstrip("/").rsplit("/", 1)[0] + "/"
            parent = self._items.get(parent_path, root)
            item = QTreeWidgetItem([path.rstrip("/").rsplit("/", 1)[-1]])
            item.setData(0, ROLE_PAYLOAD, path)
            item.setIcon(0, icon("row_folder.svg"))
            item.setToolTip(0, path)
            parent.addChild(item)
            self._items[path] = item
        # The open folder is always visible.
        p = current
        while p and p != "/":
            p = p.rstrip("/").rsplit("/", 1)[0] + "/"
            expanded.add(p)
        for path, item in self._items.items():
            item.setExpanded(path in expanded)
        if current in self._items:
            self.setCurrentItem(self._items[current])
        self.blockSignals(False)

    def _target(self, event):
        item = self.itemAt(event.position().toPoint())
        return item.data(0, ROLE_PAYLOAD) if item is not None else None

    def dragEnterEvent(self, event):
        if event.mimeData().hasFormat(MOVE_MIME):
            event.acceptProposedAction()
        else:
            event.ignore()

    def dragMoveEvent(self, event):
        if event.mimeData().hasFormat(MOVE_MIME) and self._target(event):
            item = self.itemAt(event.position().toPoint())
            if item is not self._drop_item:
                self._drop_item = item
                self.setCurrentItem(item)
            event.acceptProposedAction()
        else:
            event.ignore()

    def dropEvent(self, event):
        target = self._target(event)
        self._drop_item = None
        if event.mimeData().hasFormat(MOVE_MIME) and target:
            event.acceptProposedAction()
            self.moveRequested.emit(target)


class ExplorerView(QWidget):
    navigate = Signal(str)
    activated = Signal(object)
    contextMenu = Signal(object, object)      # global pos, payloads
    dropped = Signal(list)
    searchChanged = Signal(str)
    searchRequested = Signal(str)             # Enter or the magnifier: search now
    previewToggled = Signal(bool)
    selectionChanged = Signal()
    moveRequested = Signal(str)               # move the selection into this folder (navigation pane)
    previewRenamed = Signal(str)              # a new name typed in the preview pane's title

    def __init__(self, parent=None):
        super().__init__(parent)
        root = QVBoxLayout(self)
        root.setContentsMargins(0, 0, 0, 0)
        root.setSpacing(0)

        # --- address row (breadcrumb + search) ---
        address = QFrame()
        address.setObjectName("addressRow")
        address.setFixedHeight(44)         # Figma: y 168-211, breadcrumb 174-203
        al = QHBoxLayout(address)
        al.setContentsMargins(12, 6, 12, 7)
        al.setSpacing(10)
        self.breadcrumb = QFrame()
        self.breadcrumb.setObjectName("breadcrumb")
        self.breadcrumb.setFixedHeight(30)
        self.crumbs = QHBoxLayout(self.breadcrumb)
        self.crumbs.setContentsMargins(11, 0, 11, 0)
        self.crumbs.setSpacing(8)
        al.addWidget(self.breadcrumb, 1)
        self.search = QLineEdit()
        self.search.setObjectName("search")
        self.search.setFixedWidth(260)
        self.search.setClearButtonEnabled(True)
        self.search.setToolTip("Search this folder and its subfolders (Ctrl+F). Enter or the magnifier searches "
                               "now; typing searches after a short pause. Deleted files are not included.")
        self.search_action = self.search.addAction(icon("search.svg"), QLineEdit.LeadingPosition)
        self.search_action.setToolTip("Search")
        self.search_action.triggered.connect(lambda: self.searchRequested.emit(self.search.text()))
        self.search.returnPressed.connect(lambda: self.searchRequested.emit(self.search.text()))
        self.search.textChanged.connect(self.searchChanged)
        al.addWidget(self.search)
        root.addWidget(address)

        # --- content: list + preview, with pop-ups layered bottom-right ---
        content = QWidget()
        grid = QGridLayout(content)
        grid.setContentsMargins(0, 0, 0, 0)
        grid.setSpacing(0)

        self.nav = NavTree()
        self.nav.navigate.connect(self.navigate)
        self.nav.moveRequested.connect(self.moveRequested)
        self.nav.hide()
        grid.addWidget(self.nav, 0, 0)

        self.explorer = QFrame()
        self.explorer.setObjectName("explorer")
        self.explorer.setAcceptDrops(True)
        el = QVBoxLayout(self.explorer)
        el.setContentsMargins(0, 0, 0, 12)
        el.setSpacing(0)
        self.list = FileList()
        self.list.itemDoubleClicked.connect(self._double_clicked)
        self.list.customContextMenuRequested.connect(self._context_menu)
        self.list.itemSelectionChanged.connect(self.selectionChanged)
        el.addWidget(self.list, 1)
        self.grid = FileGrid()
        self.grid.itemDoubleClicked.connect(lambda item: self._double_clicked(item, 0))
        self.grid.customContextMenuRequested.connect(self._context_menu)
        self.grid.itemSelectionChanged.connect(self.selectionChanged)
        self.grid.hide()
        el.addWidget(self.grid, 1)
        self.drop_hint = Label("Drop files or folders here to ingest them into this folder", "dropHint")
        self.drop_hint.setContentsMargins(16, 6, 0, 0)
        el.addWidget(self.drop_hint)
        grid.addWidget(self.explorer, 0, 1)

        self.preview = self._build_preview()
        grid.addWidget(self.preview, 0, 2)
        grid.setColumnStretch(1, 1)

        self.cards = QWidget()
        self.cards.setAttribute(Qt.WA_TranslucentBackground)
        cl = QVBoxLayout(self.cards)
        cl.setContentsMargins(0, 0, 20, 18)
        cl.setSpacing(12)
        self.ingest_card = ProgressCard("ingest")
        self.mesh_card = ProgressCard("mesh")
        cl.addWidget(self.ingest_card)
        cl.addWidget(self.mesh_card)
        self.ingest_card.hide()
        self.mesh_card.hide()
        self.cards.hide()
        grid.addWidget(self.cards, 0, 0, 1, 3, Qt.AlignRight | Qt.AlignBottom)
        root.addWidget(content, 1)

        self.current_path = "/"
        self._payloads = {}
        self._rows = []
        self._thumb_source = None
        self.drops_enabled = True
        self.style = "details"
        self.setAcceptDrops(True)
        theme.notifier().changed.connect(lambda: self.set_rows(self._rows))

    # -- zoom (see zoom.py): the thumbnail is a pixmap, so render it again -------
    def apply_zoom(self, _factor=None):
        self.set_thumbnail(self._thumb_source)
        QTimer.singleShot(0, self._fit_pane)

    # -- preview pane (300 px, collapsible) ----------------------------------
    def _build_preview(self) -> QFrame:
        pane = QFrame()
        pane.setObjectName("previewPane")
        pane.setFixedWidth(300)
        pl = QVBoxLayout(pane)
        pl.setContentsMargins(8, 6, 16, 16)
        pl.setSpacing(0)

        head = QHBoxLayout()
        head.setSpacing(8)
        self.pane_toggle = QToolButton()
        self.pane_toggle.setObjectName("paneToggle")
        self.pane_toggle.setIcon(icon("preview_pane.svg"))
        self.pane_toggle.setIconSize(QSize(16, 16))
        self.pane_toggle.setToolTip("Hide preview pane")
        self.pane_toggle.setCursor(Qt.PointingHandCursor)
        self.pane_toggle.clicked.connect(self._toggle_preview)
        head.addWidget(self.pane_toggle)
        self.preview_title = Label("Preview", "previewTitle")
        head.addWidget(self.preview_title)
        head.addStretch(1)
        pl.addLayout(head)
        pl.addSpacing(6)

        self.preview_body = QWidget()
        self.preview_body.setObjectName("previewBody")
        bl = QVBoxLayout(self.preview_body)
        bl.setContentsMargins(8, 0, 0, 0)
        bl.setSpacing(0)
        self.thumbnail = QLabel()
        self.thumbnail.setObjectName("thumbnail")
        self.thumbnail.setFixedSize(268, 170)
        self.thumbnail.setAlignment(Qt.AlignCenter)
        tl = QVBoxLayout(self.thumbnail)
        tl.setContentsMargins(0, 0, 0, 0)
        self.thumb_placeholder = SvgIcon("thumb_placeholder.svg")
        tl.addWidget(self.thumb_placeholder, 0, Qt.AlignCenter)
        bl.addWidget(self.thumbnail)
        bl.addSpacing(12)
        self.preview_name = EditableName("previewName")
        self.preview_name.setToolTip("Click to rename")
        self.preview_name.renamed.connect(self.previewRenamed)
        bl.addWidget(self.preview_name)
        bl.addSpacing(16)
        self.preview_grid = QGridLayout()
        self.preview_grid.setHorizontalSpacing(0)
        self.preview_grid.setVerticalSpacing(9)
        self.preview_grid.setColumnMinimumWidth(0, 76)
        self.preview_grid.setColumnStretch(1, 1)
        bl.addLayout(self.preview_grid)
        bl.addStretch(1)
        self.preview_empty = Label("Select a file to see its details.", "previewEmpty", wrap=True)
        bl.insertWidget(0, self.preview_empty)
        # The details scroll inside the pane, so a tall preview never sets the
        # window's height (at high zoom on a short screen).
        self.preview_scroll = QScrollArea()
        self.preview_scroll.setObjectName("previewScroll")
        self.preview_scroll.setWidgetResizable(True)
        self.preview_scroll.setFrameShape(QFrame.NoFrame)
        self.preview_scroll.setHorizontalScrollBarPolicy(Qt.ScrollBarAlwaysOff)
        self.preview_scroll.setWidget(self.preview_body)
        self.preview_body.setAutoFillBackground(False)
        pl.addWidget(self.preview_scroll, 1)
        self._preview_open = True          # the user's choice (the toggle button)
        self._pane_forced = False          # opened by hand although the window is narrow
        self._pane_width = 300
        self._nav_on = False               # View > Navigation Pane (the window may still be too narrow)
        self._nav_width = 220
        self._thumb_size = (266, 168)      # design px the thumbnail pixmap is scaled to
        self.set_preview(None)
        return pane

    def _toggle_preview(self):
        self.set_preview_open(not self._pane_shown())
        self.previewToggled.emit(self._preview_open)

    def set_preview_open(self, on: bool, by_hand: bool = True):
        """View > Preview Pane, and the pane's own button. by_hand=False (the
        saved choice, restored at start) never forces it open on a narrow window."""
        if on:
            self._preview_open, self._pane_forced = True, by_hand and not self._pane_room()
        else:
            self._preview_open, self._pane_forced = False, False
        self._fit_pane()

    def preview_open(self) -> bool:
        return self._preview_open

    # -- View tab: navigation pane, checkboxes, visual style -------------------
    def set_nav_visible(self, on: bool):
        self._nav_on = on
        self.list.move_drag = self.grid.move_drag = on
        self._fit_pane()

    def set_checkboxes(self, on: bool):
        self.list.set_checkboxes(on)

    def set_style(self, style: str):
        """details (the table), list (names in columns) or icons (tiles)."""
        if style not in ("details", "list", "icons") or style == self.style:
            return
        selected = {p["path"] for p in self.selected_payloads()}
        self.style = style
        if style != "details":
            self.grid.set_mode(style)
        self.list.setVisible(style == "details")
        self.grid.setVisible(style != "details")
        self.set_rows(self._rows, keep_selection=False, select=selected)

    def view(self):
        """The widget showing the rows: the table or the grid."""
        return self.list if self.style == "details" else self.grid

    def row_count(self) -> int:
        return sum(1 for r in self._rows if not r.get("header"))

    def set_folders(self, folders, current: str):
        if self.nav.isVisible():
            self.nav.set_folders(folders, current)
        self._folders = (folders, current)

    def refresh_nav(self):
        folders, current = getattr(self, "_folders", ([], "/"))
        self.nav.set_folders(folders, current)

    # -- fitting the window: the preview pane narrows, then folds ----------------
    LIST_MIN, PANE_WIDTH, PANE_MIN, PANE_FOLDED = 460, 300, 200, 44     # design px

    NAV_WIDTH, NAV_MIN = 220, 150

    def _list_room(self) -> float:
        """Design px left for the file list and preview pane."""
        return self.width() / factor() - (self._nav_width if self.nav.isVisibleTo(self) else 0)

    def _fit_nav(self):
        """The navigation pane gives way after the preview pane has folded:
        220 px, down to 150, then hidden until the window is wide enough again
        (the View tab choice stays on)."""
        nav = 0
        if self._nav_on:
            spare = self.width() / factor() - self.LIST_MIN - self.PANE_FOLDED
            nav = int(min(self.NAV_WIDTH, spare)) if spare >= self.NAV_MIN else 0
        if nav and nav != self._nav_width:
            self._nav_width = nav
            set_fixed(self.nav, width=nav)
        if bool(nav) != self.nav.isVisibleTo(self):
            self.nav.setVisible(bool(nav))
            if nav:
                self.refresh_nav()

    def _pane_room(self) -> bool:
        return self._list_room() - self.LIST_MIN >= self.PANE_MIN

    def _pane_shown(self) -> bool:
        return self._preview_open and (self._pane_room() or self._pane_forced)

    def _fit_pane(self):
        """The file list keeps at least 460 px (x zoom). The pane gives way first:
        300 px when there is room, down to 200, then folded to its 44 px strip
        (its button opens it again). The search box narrows on small windows."""
        self._fit_nav()
        width_design = self._list_room()
        shown = self._pane_shown()
        pane = int(min(self.PANE_WIDTH, max(width_design - self.LIST_MIN, self.PANE_MIN))) if shown \
            else self.PANE_FOLDED
        self.preview_scroll.setVisible(shown)
        self.preview_title.setVisible(shown)
        self.pane_toggle.setToolTip("Hide preview pane" if shown else "Show preview pane")
        if pane != self._pane_width:
            self._pane_width = pane
            set_fixed(self.preview, width=pane)
            if shown:
                thumb_w = pane - 32                     # the pane's margins: 8 + 8 left, 16 right
                thumb_h = round(thumb_w * 170 / 268)
                set_fixed(self.thumbnail, thumb_w, thumb_h)
                self._thumb_size = (thumb_w - 2, thumb_h - 2)
                self.set_thumbnail(self._thumb_source)
        search = 260 if width_design >= 760 else 160
        if search != self.search.property("designWidth"):
            self.search.setProperty("designWidth", search)
            set_fixed(self.search, width=search)

    def resizeEvent(self, event):
        super().resizeEvent(event)
        self._fit_pane()

    def set_preview(self, details):
        while self.preview_grid.count():
            item = self.preview_grid.takeAt(0)
            if item.widget():
                item.widget().hide()
                item.widget().deleteLater()
        has = bool(details)
        self.preview_empty.setVisible(not has)
        self.thumbnail.setVisible(has)
        self.preview_name.setVisible(has)
        self.set_thumbnail(None)
        if not has:
            return
        self.preview_name.setText(details["name"])
        self.preview_name.renamable = bool(details.get("renamable"))
        self.preview_name.set_extension(details.get("extension"))     # files keep theirs; None for folders
        self.preview_name.setToolTip("Click to rename; double-click selects the name" if self.preview_name.renamable
                                     else "")
        for r, (key, value, dot) in enumerate(details["rows"]):
            self.preview_grid.addWidget(Label(key, "previewKey"), r, 0, Qt.AlignTop)
            if dot:
                cell = QWidget()
                hl = QHBoxLayout(cell)
                hl.setContentsMargins(0, 0, 0, 0)
                hl.setSpacing(7)
                hl.addWidget(SvgIcon(dot), 0, Qt.AlignVCenter)
                hl.addWidget(Label(value, "previewKey"))
                hl.addStretch(1)
                self.preview_grid.addWidget(cell, r, 1)
            else:
                self.preview_grid.addWidget(WrapText(value, "previewValue"), r, 1)

    def set_thumbnail(self, pixmap):
        self._thumb_source = pixmap
        if pixmap is None or pixmap.isNull():
            self.thumbnail.setPixmap(QPixmap())
            self.thumb_placeholder.show()
            return
        self.thumb_placeholder.hide()
        w, h = self._thumb_size
        self.thumbnail.setPixmap(pixmap.scaled(px(w), px(h), Qt.KeepAspectRatio, Qt.SmoothTransformation))

    # -- rows ------------------------------------------------------------------
    def set_rows(self, rows, keep_selection: bool = True, select=None):
        """rows from the controller, already sorted. A row with "group" set
        starts a new group in Details ("Synced  3"); "deleted" rows are struck
        through. Items hold only the row's path (a str). The payload dicts stay
        on the Python side, so bytes such as the uuid are never turned into
        QVariants."""
        self._rows = list(rows)
        if select is not None:
            selected = set(select)
        else:
            selected = {p["path"] for p in self.selected_payloads()} if keep_selection else set()
        view = self.view()
        current = view.currentItem()
        current_path = self._item_path(current)
        self._payloads = {}
        for row in self._rows:
            self._payloads[row["payload"]["path"]] = row["payload"]
        view.setUpdatesEnabled(False)
        view.blockSignals(True)
        try:
            view.clear()
            items = self._fill_table(view) if view is self.list else self._fill_grid(view)
            for item in items:
                path = self._item_path(item)
                if path in selected:
                    item.setSelected(True)
                if path == current_path:
                    if view is self.list:
                        view.setCurrentItem(item, 0, QItemSelectionModel.NoUpdate)
                    else:
                        view.setCurrentItem(item, QItemSelectionModel.NoUpdate)
        finally:
            view.blockSignals(False)
            view.setUpdatesEnabled(True)
        self.selectionChanged.emit()

    def _fill_table(self, table):
        items, parent, top = [], None, []
        counts = {}
        for row in self._rows:
            if row.get("group") is not None:
                counts[row["group"]] = counts.get(row["group"], 0) + 1
        grouped = bool(counts)
        self.list.setIndentation(0)
        for row in self._rows:
            group = row.get("group")
            if grouped and (parent is None or parent.text(0) != group):
                parent = QTreeWidgetItem([group, "", "", ""])
                parent.setData(0, ROLE_HEADER, str(counts[group]))
                for col in range(1, 4):
                    parent.setData(col, ROLE_HEADER, "")
                parent.setFlags(Qt.ItemIsEnabled)
                top.append(parent)
            item = QTreeWidgetItem([row["name"], row["date"], row["size"], row["sync"]])
            item.setIcon(0, icon(row["icon"]))
            item.setData(0, ROLE_PAYLOAD, row["payload"]["path"])
            item.setData(3, ROLE_DOT, row.get("dot"))
            if row.get("deleted"):
                for col in range(4):
                    item.setData(col, ROLE_DELETED, True)
            item.setToolTip(0, row.get("tip") or row["payload"]["path"])
            if grouped:
                parent.addChild(item)
            else:
                top.append(item)
            items.append(item)
        table.addTopLevelItems(top)
        if grouped:
            for header in top:
                header.setFirstColumnSpanned(True)
                header.setExpanded(True)
        return items

    def _fill_grid(self, grid):
        items = []
        muted = token("TEXT_MUTED")
        for row in self._rows:
            item = QListWidgetItem(icon(row["icon"]), row["name"])
            item.setData(ROLE_PAYLOAD, row["payload"]["path"])
            item.setToolTip(row.get("tip") or row["payload"]["path"])
            if row.get("deleted"):
                font = item.font()
                font.setStrikeOut(True)
                item.setFont(font)
                item.setForeground(muted)
            if grid.mode == "icons":
                item.setTextAlignment(Qt.AlignHCenter | Qt.AlignTop)
            grid.addItem(item)
            items.append(item)
        return items

    @staticmethod
    def _item_path(item):
        if item is None:
            return None
        if isinstance(item, QListWidgetItem):
            return item.data(ROLE_PAYLOAD)
        return item.data(0, ROLE_PAYLOAD)

    def payload(self, item):
        return self._payloads.get(self._item_path(item)) if item is not None else None

    def current_payload(self):
        return self.payload(self.view().currentItem())

    def selected_payloads(self):
        return [p for p in (self.payload(item) for item in self.view().selectedItems()) if p]

    def clear_selection(self):
        self.view().clearSelection()

    def set_breadcrumb(self, path: str):
        while self.crumbs.count():
            item = self.crumbs.takeAt(0)
            if item.widget():
                item.widget().hide()
                item.widget().deleteLater()
        self.current_path = path
        parts = [p for p in path.strip("/").split("/") if p]
        trail = [("Vault", "/")]
        acc = "/"
        for part in parts:
            acc += part + "/"
            trail.append((part, acc))
        for i, (name, target) in enumerate(trail):
            last = i == len(trail) - 1
            button = QPushButton(name)
            button.setObjectName("crumbCurrent" if last else "crumb")
            button.setFlat(True)
            if not last:
                button.setCursor(Qt.PointingHandCursor)
                button.clicked.connect(lambda _=False, t=target: self.navigate.emit(t))
            self.crumbs.addWidget(button)
            if not last:
                self.crumbs.addWidget(Label(">", "crumbSep"))
        self.crumbs.addStretch(1)
        here = trail[-1][0]
        self.search.setPlaceholderText(f"Search {here}")

    def _double_clicked(self, item, _col):
        payload = self.payload(item)
        if payload:
            self.activated.emit(payload)

    def _context_menu(self, pos):
        view = self.view()
        item = view.itemAt(pos)
        if item is not None and self.payload(item) is None:
            item = None                                # a group header
        if item is not None and not item.isSelected():
            view.clearSelection()
            item.setSelected(True)
        if item is None:
            view.clearSelection()
        self.contextMenu.emit(view.viewport().mapToGlobal(pos), self.selected_payloads())

    # -- drag and drop -------------------------------------------------------
    @staticmethod
    def local_paths(mime) -> list:
        if not mime.hasUrls():
            return []
        return [u.toLocalFile() for u in mime.urls() if u.isLocalFile() and u.toLocalFile()]

    def _set_drag(self, on: bool):
        self.explorer.setProperty("dragActive", on)
        repolish(self.explorer)

    def dragEnterEvent(self, event):
        if self.drops_enabled and self.local_paths(event.mimeData()):
            event.acceptProposedAction()
            self._set_drag(True)
        else:
            event.ignore()

    def dragMoveEvent(self, event):
        if self.drops_enabled and self.local_paths(event.mimeData()):
            event.acceptProposedAction()

    def dragLeaveEvent(self, event):
        self._set_drag(False)
        super().dragLeaveEvent(event)

    def dropEvent(self, event):
        self._set_drag(False)
        paths = self.local_paths(event.mimeData())
        if self.drops_enabled and paths:
            event.acceptProposedAction()
            self.dropped.emit(paths)


# ---------------------------------------------------------------------------
# Mesh tab body: discovered peers + trusted devices
# ---------------------------------------------------------------------------
class PeerRow(QFrame):
    action = Signal(object)

    def __init__(self, peer: dict, parent=None):
        super().__init__(parent)
        self.setObjectName("peerRow")
        wrap = bool(peer.get("wrap"))          # a sentence instead of a word: as tall as it needs
        self.setMinimumHeight(52) if wrap else self.setFixedHeight(52)
        lay = QHBoxLayout(self)
        lay.setContentsMargins(13, 7, 23, 7)
        lay.setSpacing(8)
        text = QVBoxLayout()
        text.setSpacing(3)
        text.addWidget(Label(f"{peer['name']} [{peer['short_hash']}]", "peerName"))
        text.addWidget(Label(peer["subtitle"], "peerSub", wrap=wrap))
        lay.addLayout(text, 1 if wrap else 0)
        lay.addStretch(0 if wrap else 1)
        if peer.get("busy"):
            lay.addWidget(Label(peer["busy"], "peerState"))
        elif peer.get("action"):
            button = small_button(peer["action_label"])
            button.clicked.connect(lambda: self.action.emit(peer))
            lay.addWidget(button)
        elif peer.get("state"):
            if peer.get("dot"):
                lay.addWidget(SvgIcon(peer["dot"]), 0, Qt.AlignVCenter)
            lay.addWidget(Label(peer["state"], "peerState"))


class MeshView(QFrame):
    peerAction = Signal(object)
    trustedAction = Signal(str, object)    # action, device dict

    def __init__(self, parent=None):
        super().__init__(parent)
        self.setObjectName("meshBody")
        lay = QHBoxLayout(self)
        lay.setContentsMargins(16, 16, 16, 16)
        lay.setSpacing(16)

        # Discovered peers (400 px; narrower on small windows, see _fit)
        peers = QFrame()
        peers.setObjectName("panel")
        peers.setFixedWidth(400)
        self.peers_panel = peers
        self._peers_width = 400
        pl = QVBoxLayout(peers)
        pl.setContentsMargins(0, 0, 0, 0)
        pl.setSpacing(0)
        pl.addWidget(self._panel_header("Discovered Peers"))
        self.radar = QWidget()                # the radar picture, hidden on short windows
        rl = QVBoxLayout(self.radar)
        rl.setContentsMargins(0, 8, 0, 8)
        rl.addWidget(SvgIcon("radar.svg"), 0, Qt.AlignHCenter)
        pl.addWidget(self.radar)
        # The peer list scrolls, so many peers never set the window's height.
        peer_list = QWidget()
        peer_list.setObjectName("peerList")
        ll = QVBoxLayout(peer_list)
        ll.setContentsMargins(0, 0, 0, 0)
        ll.setSpacing(0)
        self.peer_rows = QVBoxLayout()
        self.peer_rows.setSpacing(0)
        ll.addLayout(self.peer_rows)
        ll.addStretch(1)
        peer_scroll = QScrollArea()
        peer_scroll.setObjectName("peerScroll")
        peer_scroll.setWidgetResizable(True)
        peer_scroll.setFrameShape(QFrame.NoFrame)
        peer_scroll.setHorizontalScrollBarPolicy(Qt.ScrollBarAlwaysOff)
        peer_scroll.setWidget(peer_list)
        peer_list.setAutoFillBackground(False)
        pl.addWidget(peer_scroll, 1)
        lay.addWidget(peers)

        # Trusted devices
        trusted = QFrame()
        trusted.setObjectName("panel")
        tl = QVBoxLayout(trusted)
        tl.setContentsMargins(0, 0, 0, 0)
        tl.setSpacing(0)
        tl.addWidget(self._panel_header("Trusted Devices"))
        self.table = QTreeWidget()
        self.table.setObjectName("trustedTable")
        self.table.setColumnCount(5)
        self.table.setHeaderLabels(["Device", "Fingerprint", "State", "Last sync", "Actions"])
        self.table.setRootIsDecorated(False)
        self.table.setIndentation(0)
        self.table.setUniformRowHeights(True)
        self.table.setSelectionMode(QAbstractItemView.NoSelection)
        self.table.setFocusPolicy(Qt.NoFocus)
        self.table.setHorizontalScrollBarPolicy(Qt.ScrollBarAsNeeded)   # only when zoomed in on a narrow window
        self.table.setItemDelegate(RowDelegate(self.table, row_height=38, first_pad=13, dot_column=2))
        header = self.table.header()
        header.setDefaultAlignment(Qt.AlignLeft | Qt.AlignVCenter)
        header.setSectionsClickable(False)
        header.setStretchLastSection(False)
        header.setSectionResizeMode(0, QHeaderView.Stretch)
        for col, width in ((1, 201), (2, 168), (3, 167), (4, 224)):
            header.setSectionResizeMode(col, QHeaderView.Interactive)     # narrow to keep Device visible
            header.resizeSection(col, width)
        tl.addWidget(self.table, 1)
        self.trusted_empty = Label("No trusted devices yet. Turn on Pairing Mode here and pair from the other "
                                   "device, or use Connect to Peer.", "emptyNote", wrap=True)
        self.trusted_empty.setContentsMargins(13, 12, 13, 12)
        self.trusted_empty.setAlignment(Qt.AlignLeft | Qt.AlignTop)
        tl.insertWidget(1, self.trusted_empty)
        lay.addWidget(trusted, 1)
        self.set_peers([], note="Press Connect to Peer to scan the local network.")

    # -- fitting the window -----------------------------------------------------
    def _fit(self):
        """The peers panel takes 36 % of the width, between 220 and 400 px."""
        width = int(min(400, max(220, self.width() / factor() * 0.36)))
        if width != self._peers_width:
            self._peers_width = width
            set_fixed(self.peers_panel, width=width)

    def set_short(self, short: bool):
        self.radar.setVisible(not short)

    def resizeEvent(self, event):
        super().resizeEvent(event)
        self._fit()

    def apply_zoom(self, _factor=None):
        QTimer.singleShot(0, self._fit)

    @staticmethod
    def _panel_header(title: str) -> QFrame:
        head = QFrame()
        head.setObjectName("panelHeader")
        head.setFixedHeight(31)
        hl = QHBoxLayout(head)
        hl.setContentsMargins(13, 0, 13, 1)
        hl.addWidget(Label(title, "panelTitle"))
        hl.addStretch(1)
        return head

    def set_peers(self, peers, note: str = ""):
        while self.peer_rows.count():
            item = self.peer_rows.takeAt(0)
            if item.widget():
                item.widget().hide()
                item.widget().deleteLater()
        for peer in peers:
            row = PeerRow(peer)
            row.action.connect(self.peerAction)
            self.peer_rows.addWidget(row)
        if note:
            label = Label(note, "emptyNote", wrap=True)
            label.setContentsMargins(13, 10, 13, 10)
            self.peer_rows.addWidget(label)

    def set_trusted(self, devices):
        self.table.clear()
        self.trusted_empty.setVisible(not devices)
        self.table.setVisible(bool(devices))
        for device in devices:
            item = QTreeWidgetItem([device["name"], device["fingerprint"], device["state"], device["last_sync"], ""])
            item.setData(2, ROLE_DOT, device["dot"])
            item.setToolTip(0, f"{device['name']} ({device['type']})")
            item.setToolTip(2, device.get("problem", ""))
            self.table.addTopLevelItem(item)
            cell = QWidget()
            hl = QHBoxLayout(cell)
            hl.setContentsMargins(0, 0, 0, 0)
            hl.setSpacing(6)
            if device.get("compromised"):
                # CLI "Remove COMPROMISED flag": the only action left for it
                disarm = small_button("Disarm")
                disarm.setFixedWidth(68)
                disarm.setToolTip("Remove the compromised flag (its vault will no longer self-destruct)")
                buttons = ((disarm, "disarm"),)
            else:
                rename = icon_button("rename.svg", "Set nickname")
                pause = icon_button("resume.svg" if device["paused"] else "pause.svg",
                                    "Resume sync" if device["paused"] else "Pause sync")
                wipe = icon_button("wipe.svg", "Mark compromised (its vault self-destructs next time it connects)",
                                   danger=True)
                revoke = small_button("Revoke")
                revoke.setFixedWidth(68)
                buttons = ((rename, "rename"), (pause, "pause"), (wipe, "wipe"), (revoke, "revoke"))
            for button, action in buttons:
                button.clicked.connect(lambda _=False, a=action, d=device: self.trustedAction.emit(a, d))
                hl.addWidget(button)
            hl.addStretch(1)
            self.table.setItemWidget(item, 4, cell)


# ---------------------------------------------------------------------------
# Vault page
# ---------------------------------------------------------------------------
class VaultPage(QWidget):
    def __init__(self, parent=None):
        super().__init__(parent)
        self.setObjectName("vaultPage")
        lay = QVBoxLayout(self)
        lay.setContentsMargins(0, 0, 0, 0)
        lay.setSpacing(0)
        self.title_bar = TitleBar(self)
        self.title_bar.hide()              # 0.1.3: the window's own title already says MonoLog Vault

        # tab strip: File (dark), Home, View, Mesh, Settings, countdown on the right
        strip = QFrame()
        strip.setObjectName("tabStrip")
        strip.setFixedHeight(42)           # Figma: y 34-75, tabs 40-73
        sl = QHBoxLayout(strip)
        sl.setContentsMargins(10, 6, 12, 2)
        sl.setSpacing(2)
        self.file_tab = QPushButton("File")
        self.file_tab.setObjectName("fileTab")
        self.file_tab.setCursor(Qt.PointingHandCursor)
        self.file_tab.setToolTip("Vault properties, switch or lock the vault, help (Alt, F)")
        sl.addWidget(self.file_tab, 0, Qt.AlignBottom)
        sl.addSpacing(4)
        self.strip_layout = sl
        self.tabs = {}
        self._tab_group = QButtonGroup(self)
        self._tab_group.setExclusive(True)
        for name, width in (("Home", 70), ("View", 66), ("Mesh", 71), ("Settings", 85)):
            tab = QPushButton(name)
            tab.setObjectName("ribbonTab")
            tab.setCheckable(True)
            tab.setFixedWidth(width)
            tab.setCursor(Qt.PointingHandCursor)
            self._tab_group.addButton(tab)
            sl.addWidget(tab, 0, Qt.AlignBottom)
            self.tabs[name] = tab
        sl.addStretch(1)
        self.countdown = QFrame()
        self.countdown.setObjectName("countdown")
        cl = QHBoxLayout(self.countdown)
        cl.setContentsMargins(10, 5, 10, 5)
        cl.setSpacing(6)
        cl.addWidget(SvgIcon("countdown_clock.svg"))
        self.countdown_text = Label("Locks in 10:00", "countdownText")
        cl.addWidget(self.countdown_text)
        self.countdown.setToolTip("The vault locks itself after 10 minutes without input")
        countdown_wrap = QVBoxLayout()
        countdown_wrap.setContentsMargins(0, 1, 0, 0)
        countdown_wrap.addWidget(self.countdown)
        countdown_wrap.addStretch(1)
        sl.addLayout(countdown_wrap)
        lay.addWidget(strip)

        self.ribbons = PageStack()
        self.ribbons.setFixedHeight(92)
        self.home_ribbon = HomeRibbon()
        self.view_ribbon = ViewRibbon()
        self.mesh_ribbon = MeshRibbon()
        self.ribbon_for = {"Home": self.home_ribbon, "View": self.view_ribbon, "Mesh": self.mesh_ribbon}
        for ribbon in self.ribbon_for.values():
            self.ribbons.addWidget(ribbon)
        lay.addWidget(self.ribbons)

        self.bodies = PageStack()
        self.explorer = ExplorerView()
        self.mesh = MeshView()
        self.file_page = FilePage()
        self.settings_page = SettingsPage()
        for body in (self.explorer, self.mesh, self.file_page, self.settings_page):
            self.bodies.addWidget(body)
        lay.addWidget(self.bodies, 1)

        self.status = StatusBar()
        lay.addWidget(self.status)

        self.tabs["Home"].setChecked(True)

    # Page heights (design px, so they scale with the zoom) below which the
    # ribbons give up their captions (short), then their labels too (low), so
    # the file list keeps room for rows.
    SHORT_BELOW, LOW_BELOW = 600, 440

    def _fit_height(self):
        h = self.height() / factor()
        mode = "low" if h < self.LOW_BELOW else "short" if h < self.SHORT_BELOW else "full"
        if mode != self.home_ribbon.height_mode:
            for ribbon in self.ribbon_for.values():
                ribbon.set_height_mode(mode)
            set_fixed(self.ribbons, height=Ribbon.HEIGHTS[mode])
        self.explorer.drop_hint.setVisible(mode != "low")
        self.mesh.set_short(h < self.SHORT_BELOW)

    def resizeEvent(self, event):
        super().resizeEvent(event)
        self._fit_height()

    def apply_zoom(self, _factor=None):
        QTimer.singleShot(0, self._fit_height)

    # -- Customize Ribbon ------------------------------------------------------
    def apply_ribbon_layout(self, layout):
        """Tabs (shown, and their order between File and Settings), and each
        ribbon's groups and buttons."""
        sl = self.strip_layout
        for name in ("Home", "View", "Mesh"):
            sl.removeWidget(self.tabs[name])
        start = sl.indexOf(self.file_tab) + 2            # after File and its 4 px gap
        for i, tab in enumerate(layout):
            button = self.tabs[tab["id"]]
            sl.insertWidget(start + i, button, 0, Qt.AlignBottom)
            button.setVisible(tab["visible"])
            self.ribbon_for[tab["id"]].apply_layout(tab)


# ---------------------------------------------------------------------------
# Main window
# ---------------------------------------------------------------------------
class MainWindow(QMainWindow):
    # Welcome
    createVaultRequested = Signal()
    openVaultFileRequested = Signal()
    unlockRequested = Signal(str)
    cloneRequested = Signal()
    # Home tab
    ingestFilesRequested = Signal()
    ingestFolderRequested = Signal()
    newFolderRequested = Signal()
    openRequested = Signal()
    exportRequested = Signal()
    deleteRequested = Signal()
    renameRequested = Signal()
    propertiesRequested = Signal()
    syncPolicyRequested = Signal(bool)      # True = keep on this device only
    pathsDropped = Signal(list)
    navigateRequested = Signal(str)
    activateRequested = Signal(object)
    searchChanged = Signal(str)
    searchRequested = Signal(str)             # Enter or the magnifier: search now
    selectionChanged = Signal()
    refreshRequested = Signal()
    # Vault-wide
    tabChanged = Signal(str)
    lockRequested = Signal()
    exitRequested = Signal()                 # quit MonoLog (File menu)
    closeVaultRequested = Signal()           # lock + back to the vault list
    fileLockRequested = Signal()             # File page > Lock Vault (asks first)
    fileExitRequested = Signal()             # File page > Exit (asks first)
    changePasswordRequested = Signal()
    defragmentRequested = Signal()
    restoreDeletedRequested = Signal()
    showVaultInFolderRequested = Signal(str)
    removeVaultRequested = Signal(str)
    deleteVaultRequested = Signal(str)
    vaultViewModeChanged = Signal(str)
    activity = Signal()                      # any user input (auto-lock reset)
    copyRequested = Signal()                 # Ctrl+C
    cutRequested = Signal()                  # Ctrl+X
    pasteRequested = Signal()                # Ctrl+V
    zoomRequested = Signal(int)              # +1 bigger, -1 smaller, 0 normal size
    shortcutsRequested = Signal()            # F1, File > Keyboard Shortcuts
    aboutRequested = Signal()                # File > About, the Home page footer
    # View tab, File page, Settings (0.1.3)
    viewChanged = Signal(str, object)        # setting name, value (saved by the controller)
    moveRequested = Signal(str)              # move the selection into this folder
    restoreItemsRequested = Signal(object)   # soft-deleted payloads to restore
    filePageOpened = Signal()
    showVaultFileRequested = Signal()
    showLedgerRequested = Signal()
    manageTrustedRequested = Signal()
    switchVaultRequested = Signal(str)
    themeChosen = Signal(str, str)
    defragSettingsChanged = Signal(bool, int, str)   # on, interval in hours, unit shown
    rotateDekRequested = Signal()
    renameVaultRequested = Signal()
    ribbonLayoutApplied = Signal(list)
    # Mesh tab
    autoSyncToggled = Signal(bool)
    beaconToggled = Signal(bool)
    scanPeersRequested = Signal()
    trustedDevicesRequested = Signal()
    ledgerRequested = Signal()
    peerActionRequested = Signal(object)
    trustedActionRequested = Signal(str, object)

    def __init__(self):
        super().__init__()
        self.setWindowTitle(APP_TITLE)
        self.setMinimumSize(MIN_SIZE)
        self.resize(self._initial_size())
        self.setAcceptDrops(True)
        self.shutdown_handler = None     # set by the controller
        self._close_ok = False
        self._scrims = 0

        root = QWidget()
        root.setObjectName("root")
        self.stack_layout = QStackedLayout(root)
        self.stack_layout.setStackingMode(QStackedLayout.StackAll)
        self.pages = PageStack()
        self.welcome = WelcomePage()
        self.vault = VaultPage()
        self.pages.addWidget(self.welcome)
        self.pages.addWidget(self.vault)
        # Safety net: the pages rearrange themselves to fit (ribbons, preview
        # pane, tiles), but if the window is still smaller than they need, they
        # scroll instead of forcing the window larger than the screen.
        self.page_scroll = QScrollArea()
        self.page_scroll.setObjectName("pageScroll")
        self.page_scroll.setWidgetResizable(True)
        self.page_scroll.setFrameShape(QFrame.NoFrame)
        self.page_scroll.setWidget(self.pages)
        self.pages.setAutoFillBackground(False)   # setWidget turns it on: keep the pages' white
        self.stack_layout.addWidget(self.page_scroll)
        self.scrim = QWidget()
        self.scrim.setObjectName("scrim")
        self.scrim.setAttribute(Qt.WA_StyledBackground, True)
        self.stack_layout.addWidget(self.scrim)
        self.scrim.hide()
        self.stack_layout.setCurrentWidget(self.page_scroll)
        self.setCentralWidget(root)

        self._tab = "Home"                   # the open tab, or "File" for the File page
        self._back_to = "Home"               # where Esc goes from the File page
        self._wheel_zoom = 0                 # Ctrl + wheel, in 1/120 notches
        self._pinch_zoom = 0.0               # trackpad pinch (macOS), in scale steps
        self._wire()
        self.keytips = KeyTips(self)
        QApplication.instance().installEventFilter(self)     # Ctrl + wheel anywhere in the window
        self.show_welcome()

    def _initial_size(self) -> QSize:
        screen = self.screen() or None
        if screen is None:
            return FIGMA_SIZE
        avail = screen.availableGeometry().size()
        # Figma frame size, shrunk only when the screen (after DPI scaling) is smaller.
        w = min(FIGMA_SIZE.width(), int(avail.width() * 0.96))
        h = min(FIGMA_SIZE.height(), int(avail.height() * 0.94))
        return QSize(max(w, MIN_SIZE.width()), max(h, MIN_SIZE.height()))

    # -- wiring ----------------------------------------------------------------
    def _wire(self):
        w = self.welcome
        w.createVault.connect(self.createVaultRequested)
        w.openVaultFile.connect(self.openVaultFileRequested)
        w.vaultChosen.connect(self.unlockRequested)
        w.showVaultInFolder.connect(self.showVaultInFolderRequested)
        w.removeVault.connect(self.removeVaultRequested)
        w.deleteVault.connect(self.deleteVaultRequested)
        w.viewModeChanged.connect(self.vaultViewModeChanged)
        w.aboutRequested.connect(self.aboutRequested)
        w.cloneVault.connect(self.cloneRequested)

        v = self.vault
        hr = v.home_ribbon
        hr.ingest_file.clicked.connect(self.ingestFilesRequested)
        hr.ingest_folder.clicked.connect(self.ingestFolderRequested)
        hr.new_folder.clicked.connect(self.newFolderRequested)
        hr.open.clicked.connect(self.openRequested)
        hr.export.clicked.connect(self.exportRequested)
        hr.rename.clicked.connect(self.renameRequested)
        hr.recycle.clicked.connect(self.deleteRequested)
        hr.exit.clicked.connect(self.closeVaultRequested)
        hr.restore.clicked.connect(self.restoreDeletedRequested)

        vr = v.view_ribbon
        ex = v.explorer
        vr.previewToggled.connect(lambda on: (ex.set_preview_open(on), self.viewChanged.emit("preview", on)))
        ex.previewToggled.connect(lambda on: (vr.preview_pane.blockSignals(True), vr.preview_pane.setChecked(on),
                                              vr.preview_pane.blockSignals(False), self.viewChanged.emit("preview", on)))
        vr.navToggled.connect(lambda on: (ex.set_nav_visible(on), on and ex.refresh_nav(),
                                          self.viewChanged.emit("nav", on)))
        vr.checkboxesToggled.connect(lambda on: (ex.set_checkboxes(on), self.viewChanged.emit("checkboxes", on)))
        vr.styleChosen.connect(lambda key: (ex.set_style(key), self.viewChanged.emit("style", key)))
        vr.sortChanged.connect(lambda key, desc: (self.viewChanged.emit("sort", key),
                                                  self.viewChanged.emit("desc", desc)))
        vr.groupChanged.connect(lambda key: self.viewChanged.emit("group", key))
        vr.showDeletedToggled.connect(lambda on: self.viewChanged.emit("deleted", on))
        ex.moveRequested.connect(self.moveRequested)

        fp = v.file_page
        fp.showVaultFile.connect(self.showVaultFileRequested)
        fp.showLedger.connect(self.showLedgerRequested)
        fp.defragNow.connect(self.defragmentRequested)
        fp.manageTrusted.connect(self.manageTrustedRequested)
        fp.switchVault.connect(self.switchVaultRequested)
        fp.lockVault.connect(self.fileLockRequested)       # these two ask first (No by default);
        fp.exitApp.connect(self.fileExitRequested)          # the ribbon's Exit Vault does not
        fp.shortcuts.connect(self.shortcutsRequested)
        fp.about.connect(self.aboutRequested)
        v.file_tab.clicked.connect(lambda: self._switch_tab("File"))

        sp = v.settings_page
        sp.themeChosen.connect(self.themeChosen)
        sp.defragChanged.connect(self.defragSettingsChanged)
        sp.rotateRequested.connect(self.rotateDekRequested)
        sp.renameRequested.connect(self.renameVaultRequested)
        sp.changePasswordRequested.connect(self.changePasswordRequested)
        sp.ribbonApplied.connect(self.ribbonLayoutApplied)

        back = QShortcut(QKeySequence(Qt.Key_Escape), v)
        back.setContext(Qt.WidgetWithChildrenShortcut)
        back.activated.connect(self._escape)

        mr = v.mesh_ribbon
        mr.auto_sync.toggled.connect(lambda paused: self.autoSyncToggled.emit(not paused))
        mr.beacon.toggled.connect(self.beaconToggled)
        mr.connect.clicked.connect(self.scanPeersRequested)
        mr.trusted.clicked.connect(self.trustedDevicesRequested)
        mr.ledger.clicked.connect(self.ledgerRequested)

        ex.navigate.connect(self.navigateRequested)
        ex.activated.connect(self.activateRequested)
        ex.dropped.connect(self.pathsDropped)
        ex.searchChanged.connect(self.searchChanged)
        ex.searchRequested.connect(self.searchRequested)
        ex.contextMenu.connect(self._show_context_menu)
        ex.selectionChanged.connect(self.selectionChanged)

        v.mesh.peerAction.connect(self.peerActionRequested)
        v.mesh.trustedAction.connect(self.trustedActionRequested)

        for name, tab in v.tabs.items():
            tab.clicked.connect(lambda _=False, n=name: self._switch_tab(n))

        for seq, handler in ((QKeySequence.Delete, self.deleteRequested),
                             (QKeySequence(Qt.Key_F2), self.renameRequested),
                             (QKeySequence.Refresh, self.refreshRequested),
                             (QKeySequence.Find, lambda: ex.search.setFocus()),
                             (QKeySequence(Qt.Key_Backspace), self._go_up)):
            shortcut = QShortcut(seq, ex)
            shortcut.setContext(Qt.WidgetWithChildrenShortcut)
            shortcut.activated.connect(handler)
        for view in (ex.list, ex.grid):
            enter = QShortcut(QKeySequence(Qt.Key_Return), view)
            enter.setContext(Qt.WidgetShortcut)
            enter.activated.connect(self._activate_current)

        # Cut, Copy and Paste. In the search box these keys keep their usual
        # text-editing meaning: a focused line edit claims them first.
        for keys, handler in ((("Ctrl+C",), self.copyRequested), (("Ctrl+X",), self.cutRequested),
                              (("Ctrl+V",), self.pasteRequested)):
            for key in keys:
                shortcut = QShortcut(QKeySequence(key), ex)
                shortcut.setContext(Qt.WidgetWithChildrenShortcut)
                shortcut.activated.connect(handler)

        # Zoom the whole window, on every page: Ctrl + / Ctrl - / Ctrl 0 (and Ctrl + mouse wheel).
        for keys, step in ((("Ctrl+=", "Ctrl++"), 1), (("Ctrl+-",), -1), (("Ctrl+0",), 0)):
            for key in keys:
                shortcut = QShortcut(QKeySequence(key), self)
                shortcut.setContext(Qt.WindowShortcut)
                shortcut.activated.connect(lambda s=step: self.zoomRequested.emit(s))

        # The vault list (Home screen) only: Ctrl+N new vault, Ctrl+O open a vault file.
        self.home_shortcuts = []
        for seq, handler in ((QKeySequence.New, self.createVaultRequested),
                             (QKeySequence.Open, self.openVaultFileRequested)):
            shortcut = QShortcut(seq, self)
            shortcut.setContext(Qt.WindowShortcut)
            shortcut.activated.connect(handler)
            self.home_shortcuts.append(shortcut)

        help_key = QShortcut(QKeySequence(Qt.Key_F1), self)
        help_key.setContext(Qt.WindowShortcut)
        help_key.activated.connect(self.shortcutsRequested)

    def _switch_tab(self, name: str):
        """Home, View, Mesh, Settings, or File (the File page)."""
        v = self.vault
        if name == "File":
            if self._tab != "File":
                self._back_to = self._tab
            v._tab_group.setExclusive(False)
            for tab in v.tabs.values():
                tab.setChecked(False)
            v._tab_group.setExclusive(True)
            v.file_tab.setProperty("active", True)
        else:
            v.tabs[name].setChecked(True)
            v.file_tab.setProperty("active", False)
        repolish(v.file_tab)
        self._tab = name
        if name in v.ribbon_for:
            v.ribbons.show()
            v.ribbons.setCurrentWidget(v.ribbon_for[name])
            v.bodies.setCurrentWidget(v.mesh if name == "Mesh" else v.explorer)
        else:
            v.ribbons.hide()
            v.bodies.setCurrentWidget(v.file_page if name == "File" else v.settings_page)
            if name == "File":
                v.file_page.show_page("props")
                self.filePageOpened.emit()
        self.tabChanged.emit(name)

    def _escape(self):
        """Esc on the File page goes back to the tab that was open."""
        if self._tab == "File":
            back = self._back_to if self.vault.tabs[self._back_to].isVisible() or self._back_to == "Settings" \
                else self.first_tab()
            self._switch_tab(back)

    def first_tab(self) -> str:
        """The first ribbon tab still shown (Customize Ribbon can hide them all)."""
        layout = self.vault.strip_layout
        shown = [n for n in ("Home", "View", "Mesh") if self.vault.tabs[n].isVisibleTo(self.vault)]
        shown.sort(key=lambda n: layout.indexOf(self.vault.tabs[n]))
        return shown[0] if shown else "Settings"

    def current_tab(self) -> str:
        return self._tab

    def apply_ribbon_layout(self, layout):
        self.vault.apply_ribbon_layout(layout)
        self.vault.settings_page.set_ribbon(layout)
        if self._tab in ("Home", "View", "Mesh") and not self.vault.tabs[self._tab].isVisibleTo(self.vault):
            self._switch_tab(self.first_tab())

    def _go_up(self):
        if self.vault.explorer.search.hasFocus():
            return
        path = self.vault.explorer.current_path
        if path != "/":
            self.navigateRequested.emit(path.rstrip("/").rsplit("/", 1)[0] + "/")

    def _activate_current(self):
        payload = self.vault.explorer.current_payload()
        if payload:
            self.activateRequested.emit(payload)

    def _show_context_menu(self, global_pos, payloads):
        menu = QMenu(self)
        deleted = [p for p in payloads if p["kind"] == "deleted"]
        payloads = [p for p in payloads if p["kind"] != "deleted"]
        if deleted:
            n = len(deleted)
            menu.addAction("Restore" if n == 1 else f"Restore {n} deleted files",
                           lambda: self.restoreItemsRequested.emit(deleted))
            if not payloads:
                menu.exec(global_pos)
                return
            menu.addSeparator()
        if payloads:
            single = len(payloads) == 1
            menu.addAction("Open", self.openRequested.emit).setEnabled(single)
            menu.addAction("Export to OS", self.exportRequested.emit)
            menu.addAction("Rename", self.renameRequested.emit).setEnabled(single)
            menu.addSeparator()
            menu.addAction("Cut\tCtrl+X", self.cutRequested.emit)
            menu.addAction("Copy\tCtrl+C", self.copyRequested.emit)
            menu.addAction("Paste\tCtrl+V", self.pasteRequested.emit)
            menu.addSeparator()
            delete = menu.addAction("Move to Recycle Bin", self.deleteRequested.emit)
            delete.setShortcut(QKeySequence.Delete)
            more = menu.addMenu("More options")
            more.addAction("Keep on this device only", lambda: self.syncPolicyRequested.emit(True))
            more.addAction("Sync with peers again", lambda: self.syncPolicyRequested.emit(False))
            menu.addSeparator()
            menu.addAction("Properties", self.propertiesRequested.emit).setEnabled(single)
        else:
            menu.addAction("Ingest File…", self.ingestFilesRequested.emit)
            menu.addAction("Ingest Folder…", self.ingestFolderRequested.emit)
            menu.addAction("New Folder", self.newFolderRequested.emit)
            menu.addSeparator()
            menu.addAction("Paste\tCtrl+V", self.pasteRequested.emit)
            menu.addSeparator()
            menu.addAction("Refresh", self.refreshRequested.emit)
        menu.exec(global_pos)

    # -- key tips (tap Alt; see keytips.py) --------------------------------------
    def keytip_root(self) -> str:
        return "tabs" if self.vault_visible() else "welcome"

    @staticmethod
    def keytip_parent(level: str):
        return "tabs" if level in ("Home", "View", "Mesh", "File", "Settings") else None

    def keytip_targets(self, level: str):
        v, w = self.vault, self.welcome
        if level == "welcome":
            targets = [("N", w.new_button, w.new_button.click, None),
                       ("O", w.open_button, w.open_button.click, None),
                       ("C", w.clone_button, w.clone_button.click, None),
                       ("G", w.grid_button, w.grid_button.click, None),
                       ("L", w.list_button, w.list_button.click, None),
                       ("A", w.about_link, self.aboutRequested.emit, None, w.about_anchor())]
            # 1 to 9 open the first nine vaults, in the order they are shown.
            for n in range(9):
                path = w.vault_at(n)
                if path is None:
                    break
                open_it = lambda p=path: self.unlockRequested.emit(p)
                if w.view_mode == "list":
                    table = w.table
                    rect = table.visualItemRect(table.topLevelItem(n))
                    if not table.viewport().rect().intersects(rect):
                        continue                      # scrolled out of view
                    targets.append((str(n + 1), table.viewport(), open_it, None,
                                    QRect(rect.left() + px(4), rect.top(), 0, rect.height())))
                else:
                    targets.append((str(n + 1), w.tiles[n], open_it, None, QRect(px(4), px(4), 0, px(20))))
            return targets
        if level == "tabs":
            return [("F", v.file_tab, v.file_tab.click, "File"),
                    ("H", v.tabs["Home"], v.tabs["Home"].click, "Home"),
                    ("V", v.tabs["View"], v.tabs["View"].click, "View"),
                    ("M", v.tabs["Mesh"], v.tabs["Mesh"].click, "Mesh"),
                    ("S", v.tabs["Settings"], v.tabs["Settings"].click, "Settings")]
        if level == "View":
            r = v.view_ribbon
            return [(k, b, b.click, None) for k, b in (
                ("P", r.preview_pane), ("N", r.nav_pane), ("C", r.checkboxes), ("T", r.details),
                ("I", r.icons), ("L", r.list), ("D", r.show_deleted))] + [
                ("O", r.sort.combo, r.sort.combo.showPopup, None),
                ("G", r.group.combo, r.group.combo.showPopup, None)]
        if level == "File":
            n = v.file_page.nav.items
            return [(k, n[key], n[key].click, None) for k, key in (
                ("P", "props"), ("W", "switch"), ("L", "lock"), ("H", "help"), ("X", "exit"))]
        if level == "Settings":
            n = v.settings_page.nav.items
            return [("G", n["general"], n["general"].click, None), ("R", n["ribbon"], n["ribbon"].click, None)]
        if level == "Home":
            r = v.home_ribbon
            return [(k, b, b.click, None) for k, b in (
                ("I", r.ingest_file), ("G", r.ingest_folder), ("N", r.new_folder), ("O", r.open),
                ("E", r.export), ("R", r.rename), ("D", r.recycle), ("U", r.restore), ("X", r.exit))]
        if level == "Mesh":
            r = v.mesh_ribbon
            return [(k, b, b.click, None) for k, b in (
                ("A", r.auto_sync), ("P", r.beacon), ("C", r.connect), ("T", r.trusted), ("L", r.ledger))]
        return []

    # -- page switching ------------------------------------------------------
    def show_welcome(self):
        self.pages.setCurrentWidget(self.welcome)
        self.setWindowTitle(APP_TITLE)
        for shortcut in self.home_shortcuts:
            shortcut.setEnabled(True)

    def show_vault(self, name: str):
        self.vault.title_bar.set_vault(name, True)
        self._switch_tab("Home" if self.vault.tabs["Home"].isVisibleTo(self.vault) else self.first_tab())
        self.pages.setCurrentWidget(self.vault)
        self.setWindowTitle(APP_TITLE)
        for shortcut in self.home_shortcuts:
            shortcut.setEnabled(False)

    def vault_visible(self) -> bool:
        return self.pages.currentWidget() is self.vault

    # -- Ctrl + mouse wheel (Cmd + wheel on macOS) zooms, anywhere in this window --
    def eventFilter(self, obj, event):
        if (event.type() == QEvent.Wheel and event.modifiers() & Qt.ControlModifier
                and isinstance(obj, QWidget) and obj.window() is self):
            # Touchpads send many small steps: zoom once per mouse-wheel notch (120).
            self._wheel_zoom += event.angleDelta().y()
            while abs(self._wheel_zoom) >= 120:
                step = 1 if self._wheel_zoom > 0 else -1
                self._wheel_zoom -= 120 * step
                self.zoomRequested.emit(step)
            event.accept()
            return True
        # A trackpad pinch (macOS sends it as a native zoom gesture): one zoom
        # step per 25 % of pinch.
        if (event.type() == QEvent.NativeGesture and event.gestureType() == Qt.ZoomNativeGesture
                and isinstance(obj, QWidget) and obj.window() is self):
            self._pinch_zoom += event.value()
            while abs(self._pinch_zoom) >= 0.25:
                step = 1 if self._pinch_zoom > 0 else -1
                self._pinch_zoom -= 0.25 * step
                self.zoomRequested.emit(step)
            return True
        return super().eventFilter(obj, event)

    # -- scrim (used by dialogs) -------------------------------------------
    def push_scrim(self):
        self._scrims += 1
        self.scrim.show()
        self.scrim.raise_()

    def pop_scrim(self):
        self._scrims = max(0, self._scrims - 1)
        if not self._scrims:
            self.scrim.hide()

    # -- drops anywhere on the window go to the current folder ---------------
    def dragEnterEvent(self, event):
        if self.vault_visible() and ExplorerView.local_paths(event.mimeData()):
            event.acceptProposedAction()
        else:
            event.ignore()

    def dropEvent(self, event):
        paths = ExplorerView.local_paths(event.mimeData())
        if self.vault_visible() and paths:
            event.acceptProposedAction()
            self.pathsDropped.emit(paths)

    # -- teardown ------------------------------------------------------------
    def allow_close(self):
        self._close_ok = True

    def closeEvent(self, event):
        if self._close_ok or self.shutdown_handler is None:
            event.accept()
            return
        # The handler returns True when there is nothing to clean up (close
        # now). Otherwise it locks the vault and stops the network off the UI
        # thread, then calls allow_close() and close() again.
        if self.shutdown_handler():
            self._close_ok = True
            event.accept()
        else:
            event.ignore()


__all__ = ["MainWindow", "FIGMA_SIZE", "MIN_SIZE"]
