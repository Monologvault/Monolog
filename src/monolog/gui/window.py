"""MainWindow for the desktop app.

Figma's absolute frames are rebuilt with box/grid layouts (margins and
spacings taken from the frame coordinates). The window knows nothing about
the vault: it renders what the controller hands it and emits a Qt Signal for
every user action.
"""
from PySide6.QtCore import QItemSelectionModel, QRect, QSize, Qt, Signal
from PySide6.QtGui import QColor, QKeySequence, QPainter, QPen, QPixmap, QShortcut
from PySide6.QtWidgets import (
    QApplication,
    QAbstractItemView, QFrame, QGridLayout, QHBoxLayout, QHeaderView, QLineEdit,
    QMainWindow, QMenu, QPushButton, QScrollArea, QStackedLayout, QStackedWidget,
    QToolButton, QTreeWidget, QTreeWidgetItem, QVBoxLayout, QWidget, QLabel,
)

from monolog import APP_TITLE, VERSION_LABEL  # window title, defined once in monolog/__init__.py
from monolog.gui.keytips import KeyTips
from monolog.gui.widgets import (
    ROLE_DOT, ROLE_PAYLOAD, ClickableFrame, Label, ProgressCard, RibbonButton,
    RibbonGroup, RowDelegate, SvgIcon, VSep, icon, icon_button, repolish, small_button,
)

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
    """26 px bar: counts on the left, mesh state on the right."""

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

    @staticmethod
    def _fill(layout, labels, texts):
        while len(labels) < len(texts):
            label = Label("", "statusText")
            labels.append(label)
            layout.addWidget(label)
        for label, text in zip(labels, texts + [""] * (len(labels) - len(texts))):
            tone = "warn" if text.startswith("!") else ""
            label.setText(text.lstrip("!"))
            label.setVisible(bool(text))
            if label.property("tone") != tone:
                label.setProperty("tone", tone)
                repolish(label)

    def set_left(self, texts):
        self._fill(self._left, self.left_labels, list(texts))

    def set_right(self, texts):
        self._fill(self._right, self.right_labels, list(texts))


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
        name = Label("", "tileName")
        name.setText(name.fontMetrics().elidedText(entry["name"], Qt.ElideMiddle, 270))
        names.addWidget(name)
        path = Label("", "tilePath")
        path.setText(path.fontMetrics().elidedText(entry["folder"], Qt.ElideMiddle, 270))
        names.addWidget(path)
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
        page = QVBoxLayout(self)
        page.setContentsMargins(0, 0, 0, 0)
        page.setSpacing(0)
        self.title_bar = TitleBar()
        page.addWidget(self.title_bar)

        body = QVBoxLayout()
        body.setContentsMargins(80, 36, 80, 24)
        body.setSpacing(0)
        body.addWidget(Label("Welcome to MonoLog", "welcomeTitle"))
        body.addSpacing(3)
        body.addWidget(Label("Open an existing vault or create a new one.", "welcomeSubtitle"))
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
            tile.deleteLater()
        self.grid.removeWidget(self.new_tile)
        self.grid.removeWidget(self.clone_tile)
        self.tiles = []
        columns = 3
        for i, entry in enumerate(self.entries):
            tile = VaultTile(entry)
            tile.clicked.connect(lambda p=entry["path"]: self.vaultChosen.emit(p))
            tile.menuRequested.connect(lambda pos, e=entry: self._vault_menu(e, pos))
            self.grid.addWidget(tile, i // columns, i % columns)
            self.tiles.append(tile)
        base = len(self.entries)
        for j, tile in enumerate((self.new_tile, self.clone_tile)):
            k = base + j if base % columns + 2 <= columns else (base // columns + 1) * columns + j
            self.grid.addWidget(tile, k // columns, k % columns)

        self.table.clear()
        for entry in self.entries:
            item = QTreeWidgetItem([entry["name"], entry["folder"], entry.get("modified", "")])
            item.setIcon(0, icon("lock.svg"))
            item.setToolTip(1, entry["path"])
            item.setData(0, ROLE_PAYLOAD, entry["path"])
            self.table.addTopLevelItem(item)
        self.list_box.setVisible(bool(self.entries))
        self.list_empty.setVisible(not self.entries)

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
class HomeRibbon(QFrame):
    def __init__(self, parent=None):
        super().__init__(parent)
        self.setObjectName("ribbon")
        self.setFixedHeight(92)
        lay = QHBoxLayout(self)
        lay.setContentsMargins(10, 0, 13, 0)
        lay.setSpacing(0)

        self.ingest_file = RibbonButton("Ingest File", "ingest_file.svg")
        self.ingest_folder = RibbonButton("Ingest Folder", "ingest_folder.svg")
        self.new_folder = RibbonButton("New Folder", "new_folder.svg")
        lay.addWidget(RibbonGroup("Add to vault", [self.ingest_file, self.ingest_folder, self.new_folder]))
        lay.addWidget(VSep(), 0, Qt.AlignVCenter)

        self.open = RibbonButton("Open", "open.svg")
        self.export = RibbonButton("Export", "export.svg")
        lay.addWidget(RibbonGroup("Open and export", [self.open, self.export]))
        lay.addWidget(VSep(), 0, Qt.AlignVCenter)

        self.rename = RibbonButton("Rename", "rename.svg")
        self.ingest_file.setToolTip("Ingest files into this folder (Alt, H, I)")
        self.ingest_folder.setToolTip("Ingest a folder into this folder (Alt, H, G)")
        self.new_folder.setToolTip("New folder (Alt, H, N)")
        self.open.setToolTip("Open the selected file (Enter)")
        self.export.setToolTip("Export the selection to a folder on this computer (Alt, H, E)")
        self.rename.setToolTip("Rename the selected file or folder (F2)")
        self.recycle = RibbonButton("Move to\nRecycle Bin", "recycle.svg", width=90)
        self.restore = RibbonButton("Restore\nDeleted", "restore.svg")
        self.restore.setToolTip("Bring back files that were moved to the Recycle Bin (Alt, H, U)")
        self.recycle.setToolTip("Move the selection to the Recycle Bin (Delete)")
        lay.addWidget(RibbonGroup("Organize", [self.rename, self.recycle, self.restore]))
        lay.addWidget(VSep(), 0, Qt.AlignVCenter)
        lay.addStretch(1)

        lay.addWidget(VSep(), 0, Qt.AlignVCenter)
        self.exit = QToolButton()
        self.exit.setObjectName("exitButton")
        self.exit.setText("Exit Vault")
        self.exit.setToolTip("Save, lock this vault and return to the vault list (MonoLog stays open)")
        self.exit.setIcon(icon("exit.svg"))
        self.exit.setIconSize(QSize(24, 24))
        self.exit.setToolButtonStyle(Qt.ToolButtonTextUnderIcon)
        self.exit.setFixedSize(96, 56)
        self.exit.setCursor(Qt.PointingHandCursor)
        exit_group = RibbonGroup("Save and lock", [self.exit], pad=0, top=7)
        exit_group.setFixedWidth(114)
        exit_group.layout().itemAt(0).setAlignment(Qt.AlignHCenter)
        lay.addSpacing(5)
        lay.addWidget(exit_group)


class MeshRibbon(QFrame):
    def __init__(self, parent=None):
        super().__init__(parent)
        self.setObjectName("ribbon")
        self.setFixedHeight(92)
        lay = QHBoxLayout(self)
        lay.setContentsMargins(10, 0, 13, 0)
        lay.setSpacing(0)

        self.auto_sync = RibbonButton("Auto-Sync\nRunning", "autosync.svg", width=86, height=70, toggle=True)
        lay.addWidget(RibbonGroup("Every 15 seconds", [self.auto_sync], pad=11, top=4))
        lay.addWidget(VSep(), 0, Qt.AlignVCenter)
        self.beacon = RibbonButton("Pairing\nMode: Off", "beacon.svg", width=86, height=70, toggle=True)
        self.beacon.setToolTip("Pairing Mode (as in the CLI): lets a device pair with or clone this vault for 10 minutes")
        lay.addWidget(RibbonGroup("Visibility", [self.beacon], pad=11, top=4))
        lay.addWidget(VSep(), 0, Qt.AlignVCenter)

        self.connect = RibbonButton("Connect\nto Peer", "connect.svg", width=80, height=66)
        self.trusted = RibbonButton("Trusted\nDevices", "trusted.svg", width=80, height=66)
        self.ledger = RibbonButton("Sync\nLedger", "ledger.svg", width=80, height=66)
        self.connect.setToolTip("Scan the local network for trusted peers and devices in pairing mode")
        lay.addWidget(RibbonGroup("Peers", [self.connect, self.trusted, self.ledger], pad=8, top=4))
        lay.addWidget(VSep(), 0, Qt.AlignVCenter)
        lay.addStretch(1)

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
    zoomStep = Signal(int)            # Ctrl + mouse wheel: +1 / -1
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

    # -- click-and-drag selection box -----------------------------------------
    # Painted straight onto the viewport after the rows, so the box and the
    # row highlights it selects are drawn in the same pass: no overlay widget
    # repainting out of step, and a solid line that cannot "crawl" as a dashed
    # pattern does when the rectangle resizes.
    BAND_FILL = QColor(43, 111, 208, 36)
    BAND_LINE = QColor("#2b6fd0")

    def wheelEvent(self, event):
        if event.modifiers() & Qt.ControlModifier:
            steps = event.angleDelta().y()
            if steps:
                self.zoomStep.emit(1 if steps > 0 else -1)
            event.accept()
            return
        super().wheelEvent(event)

    def mousePressEvent(self, event):
        super().mousePressEvent(event)
        if event.button() == Qt.LeftButton:
            self._band_origin = event.position().toPoint()
            self._band_active = False
            self._band_add = bool(event.modifiers() & (Qt.ControlModifier | Qt.ShiftModifier))

    def mouseMoveEvent(self, event):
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
        p.fillRect(band, self.BAND_FILL)
        p.setPen(QPen(self.BAND_LINE, 0))           # cosmetic 1 px, pixel-aligned
        p.setBrush(Qt.NoBrush)
        p.drawRect(band.adjusted(0, 0, -1, -1))
        p.end()


class ExplorerView(QWidget):
    navigate = Signal(str)
    activated = Signal(object)
    contextMenu = Signal(object, object)      # global pos, payloads
    dropped = Signal(list)
    searchChanged = Signal(str)
    previewToggled = Signal(bool)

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
        self.search.textChanged.connect(self.searchChanged)
        al.addWidget(self.search)
        root.addWidget(address)

        # --- content: list + preview, with pop-ups layered bottom-right ---
        content = QWidget()
        grid = QGridLayout(content)
        grid.setContentsMargins(0, 0, 0, 0)
        grid.setSpacing(0)

        self.explorer = QFrame()
        self.explorer.setObjectName("explorer")
        self.explorer.setAcceptDrops(True)
        el = QVBoxLayout(self.explorer)
        el.setContentsMargins(0, 0, 0, 12)
        el.setSpacing(0)
        self.list = FileList()
        self.list.itemDoubleClicked.connect(self._double_clicked)
        self.list.customContextMenuRequested.connect(self._context_menu)
        el.addWidget(self.list, 1)
        self.drop_hint = Label("Drop files or folders here to ingest them into this folder", "dropHint")
        self.drop_hint.setContentsMargins(16, 6, 0, 0)
        el.addWidget(self.drop_hint)
        grid.addWidget(self.explorer, 0, 0)

        self.preview = self._build_preview()
        grid.addWidget(self.preview, 0, 1)
        grid.setColumnStretch(0, 1)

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
        grid.addWidget(self.cards, 0, 0, 1, 2, Qt.AlignRight | Qt.AlignBottom)
        root.addWidget(content, 1)

        self.current_path = "/"
        self._payloads = {}
        self.drops_enabled = True
        self.setAcceptDrops(True)

    # -- zoom (Ctrl + / Ctrl - / Ctrl 0, Ctrl + mouse wheel) ------------------
    def set_zoom(self, factor: float):
        """Scale the file list's text, icons and rows. 1.0 is the normal size."""
        d = self.list.itemDelegate()
        d.row_height = round(34 * factor)
        d.icon_px = round(18 * factor)
        d.first_pad = round(16 * factor)
        d.icon_text_x = round(44 * factor)
        self.list.setStyleSheet(
            f"QTreeWidget#fileList {{ font-size: {round(13 * factor)}px; }}"
            f" QTreeWidget#fileList QHeaderView::section {{ font-size: {round(12 * factor)}px; }}")
        self.list.doItemsLayout()
        self.list.viewport().update()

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
        self.preview_name = Label("", "previewName", wrap=True)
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
        pl.addWidget(self.preview_body, 1)
        self._preview_open = True
        self.set_preview(None)
        return pane

    def _toggle_preview(self):
        self._preview_open = not self._preview_open
        self.preview_body.setVisible(self._preview_open)
        self.preview_title.setVisible(self._preview_open)
        self.preview.setFixedWidth(300 if self._preview_open else 44)
        self.pane_toggle.setToolTip("Hide preview pane" if self._preview_open else "Show preview pane")
        self.previewToggled.emit(self._preview_open)

    def set_preview(self, details):
        while self.preview_grid.count():
            item = self.preview_grid.takeAt(0)
            if item.widget():
                item.widget().deleteLater()
        has = bool(details)
        self.preview_empty.setVisible(not has)
        self.thumbnail.setVisible(has)
        self.preview_name.setVisible(has)
        self.set_thumbnail(None)
        if not has:
            return
        self.preview_name.setText(details["name"])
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
                val = Label(value, "previewValue", wrap=True)
                val.setTextInteractionFlags(Qt.TextSelectableByMouse)
                self.preview_grid.addWidget(val, r, 1)

    def set_thumbnail(self, pixmap):
        if pixmap is None or pixmap.isNull():
            self.thumbnail.setPixmap(QPixmap())
            self.thumb_placeholder.show()
            return
        self.thumb_placeholder.hide()
        self.thumbnail.setPixmap(pixmap.scaled(266, 168, Qt.KeepAspectRatio, Qt.SmoothTransformation))

    # -- rows ------------------------------------------------------------------
    def set_rows(self, rows, keep_selection: bool = True):
        # Items hold only the row's path (a str). The payload dicts stay on the
        # Python side, so bytes such as the uuid are never turned into QVariants.
        selected = {p["path"] for p in self.selected_payloads()} if keep_selection else set()
        current = self.list.currentItem()
        current_path = current.data(0, ROLE_PAYLOAD) if current else None
        self.list.setUpdatesEnabled(False)
        self.list.blockSignals(True)
        try:
            self.list.clear()
            self._payloads = {}
            items = []
            for row in rows:
                path = row["payload"]["path"]
                self._payloads[path] = row["payload"]
                item = QTreeWidgetItem([row["name"], row["date"], row["size"], row["sync"]])
                item.setIcon(0, icon(row["icon"]))
                item.setData(0, ROLE_PAYLOAD, path)
                item.setData(3, ROLE_DOT, row.get("dot"))
                item.setToolTip(0, path)
                items.append(item)
            self.list.addTopLevelItems(items)
            for item in items:
                path = item.data(0, ROLE_PAYLOAD)
                if path in selected:
                    item.setSelected(True)
                if path == current_path:
                    self.list.setCurrentItem(item, 0, QItemSelectionModel.NoUpdate)
        finally:
            self.list.blockSignals(False)
            self.list.setUpdatesEnabled(True)
        self.list.itemSelectionChanged.emit()

    def payload(self, item):
        return self._payloads.get(item.data(0, ROLE_PAYLOAD)) if item is not None else None

    def selected_payloads(self):
        return [p for p in (self.payload(item) for item in self.list.selectedItems()) if p]

    def set_breadcrumb(self, path: str):
        while self.crumbs.count():
            item = self.crumbs.takeAt(0)
            if item.widget():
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
        item = self.list.itemAt(pos)
        if item is not None and not item.isSelected():
            self.list.clearSelection()
            item.setSelected(True)
        if item is None:
            self.list.clearSelection()
        self.contextMenu.emit(self.list.viewport().mapToGlobal(pos), self.selected_payloads())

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
        self.setFixedHeight(52)
        lay = QHBoxLayout(self)
        lay.setContentsMargins(13, 7, 23, 7)
        lay.setSpacing(8)
        text = QVBoxLayout()
        text.setSpacing(3)
        text.addWidget(Label(f"{peer['name']} [{peer['short_hash']}]", "peerName"))
        text.addWidget(Label(peer["subtitle"], "peerSub"))
        lay.addLayout(text)
        lay.addStretch(1)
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

        # Discovered peers (400 px)
        peers = QFrame()
        peers.setObjectName("panel")
        peers.setFixedWidth(400)
        pl = QVBoxLayout(peers)
        pl.setContentsMargins(0, 0, 0, 0)
        pl.setSpacing(0)
        pl.addWidget(self._panel_header("Discovered Peers"))
        pl.addSpacing(8)
        pl.addWidget(SvgIcon("radar.svg"), 0, Qt.AlignHCenter)
        pl.addSpacing(8)
        self.peer_rows = QVBoxLayout()
        self.peer_rows.setSpacing(0)
        pl.addLayout(self.peer_rows)
        pl.addStretch(1)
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
        self.table.setHorizontalScrollBarPolicy(Qt.ScrollBarAlwaysOff)
        self.table.setItemDelegate(RowDelegate(self.table, row_height=38, first_pad=13, dot_column=2))
        header = self.table.header()
        header.setDefaultAlignment(Qt.AlignLeft | Qt.AlignVCenter)
        header.setSectionsClickable(False)
        header.setStretchLastSection(False)
        header.setSectionResizeMode(0, QHeaderView.Stretch)
        for col, width in ((1, 201), (2, 168), (3, 167), (4, 224)):
            header.setSectionResizeMode(col, QHeaderView.Fixed)
            header.resizeSection(col, width)
        tl.addWidget(self.table, 1)
        self.trusted_empty = Label("No trusted devices yet. Turn on Pairing Mode here and pair from the other "
                                   "device, or use Connect to Peer.", "emptyNote", wrap=True)
        self.trusted_empty.setContentsMargins(13, 12, 13, 12)
        self.trusted_empty.setAlignment(Qt.AlignLeft | Qt.AlignTop)
        tl.insertWidget(1, self.trusted_empty)
        lay.addWidget(trusted, 1)
        self.set_peers([], note="Press Connect to Peer to scan the local network.")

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
        self.title_bar = TitleBar()
        lay.addWidget(self.title_bar)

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
        sl.addWidget(self.file_tab, 0, Qt.AlignBottom)
        sl.addSpacing(4)
        self.tabs = {}
        for name, width, enabled in (("Home", 70, True), ("View", 66, False), ("Mesh", 71, True),
                                     ("Settings", 85, False)):
            tab = QPushButton(name)
            tab.setObjectName("ribbonTab")
            tab.setCheckable(True)
            tab.setAutoExclusive(True)
            tab.setFixedWidth(width)
            tab.setEnabled(enabled)
            tab.setCursor(Qt.PointingHandCursor)
            if not enabled:
                tab.setToolTip("Not available yet")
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

        self.ribbons = QStackedWidget()
        self.ribbons.setFixedHeight(92)
        self.home_ribbon = HomeRibbon()
        self.mesh_ribbon = MeshRibbon()
        self.ribbons.addWidget(self.home_ribbon)
        self.ribbons.addWidget(self.mesh_ribbon)
        lay.addWidget(self.ribbons)

        self.bodies = QStackedWidget()
        self.explorer = ExplorerView()
        self.mesh = MeshView()
        self.bodies.addWidget(self.explorer)
        self.bodies.addWidget(self.mesh)
        lay.addWidget(self.bodies, 1)

        self.status = StatusBar()
        lay.addWidget(self.status)

        self.tabs["Home"].setChecked(True)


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
    selectionChanged = Signal()
    refreshRequested = Signal()
    # Vault-wide
    tabChanged = Signal(str)
    lockRequested = Signal()
    exitRequested = Signal()                 # quit MonoLog (File menu)
    closeVaultRequested = Signal()           # lock + back to the vault list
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
        self.pages = QStackedWidget()
        self.welcome = WelcomePage()
        self.vault = VaultPage()
        self.pages.addWidget(self.welcome)
        self.pages.addWidget(self.vault)
        self.stack_layout.addWidget(self.pages)
        self.scrim = QWidget()
        self.scrim.setObjectName("scrim")
        self.scrim.setAttribute(Qt.WA_StyledBackground, True)
        self.stack_layout.addWidget(self.scrim)
        self.scrim.hide()
        self.stack_layout.setCurrentWidget(self.pages)
        self.setCentralWidget(root)

        self._wire()
        self.keytips = KeyTips(self)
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

        mr = v.mesh_ribbon
        mr.auto_sync.toggled.connect(lambda paused: self.autoSyncToggled.emit(not paused))
        mr.beacon.toggled.connect(self.beaconToggled)
        mr.connect.clicked.connect(self.scanPeersRequested)
        mr.trusted.clicked.connect(self.trustedDevicesRequested)
        mr.ledger.clicked.connect(self.ledgerRequested)

        ex = v.explorer
        ex.navigate.connect(self.navigateRequested)
        ex.activated.connect(self.activateRequested)
        ex.dropped.connect(self.pathsDropped)
        ex.searchChanged.connect(self.searchChanged)
        ex.contextMenu.connect(self._show_context_menu)
        ex.list.itemSelectionChanged.connect(self.selectionChanged)

        v.mesh.peerAction.connect(self.peerActionRequested)
        v.mesh.trustedAction.connect(self.trustedActionRequested)

        for name, tab in v.tabs.items():
            tab.toggled.connect(lambda on, n=name: on and self._switch_tab(n))

        menu = QMenu(v.file_tab)
        menu.addAction("Lock and Close Vault", self.closeVaultRequested.emit)
        menu.addSeparator()
        menu.addAction("Change Vault Password…", self.changePasswordRequested.emit)
        menu.addAction("Defragment Vault…", self.defragmentRequested.emit)
        menu.addAction("Restore Deleted Files…", self.restoreDeletedRequested.emit)
        menu.addSeparator()
        menu.addAction("Keyboard Shortcuts…\tF1", self.shortcutsRequested.emit)
        menu.addAction("About MonoLog Vault…", self.aboutRequested.emit)
        menu.addSeparator()
        menu.addAction("Exit MonoLog", self.exitRequested.emit)
        v.file_tab.setMenu(menu)

        for seq, handler in ((QKeySequence.Delete, self.deleteRequested),
                             (QKeySequence(Qt.Key_F2), self.renameRequested),
                             (QKeySequence.Refresh, self.refreshRequested),
                             (QKeySequence.Find, lambda: ex.search.setFocus()),
                             (QKeySequence(Qt.Key_Backspace), self._go_up)):
            shortcut = QShortcut(seq, ex)
            shortcut.setContext(Qt.WidgetWithChildrenShortcut)
            shortcut.activated.connect(handler)
        enter = QShortcut(QKeySequence(Qt.Key_Return), ex.list)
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

        # Zoom the file list: Ctrl + / Ctrl - / Ctrl 0 (and Ctrl + mouse wheel).
        for keys, step in ((("Ctrl+=", "Ctrl++"), 1), (("Ctrl+-",), -1), (("Ctrl+0",), 0)):
            for key in keys:
                shortcut = QShortcut(QKeySequence(key), v)
                shortcut.setContext(Qt.WidgetWithChildrenShortcut)
                shortcut.activated.connect(lambda s=step: self.zoomRequested.emit(s))
        ex.list.zoomStep.connect(self.zoomRequested)

        help_key = QShortcut(QKeySequence(Qt.Key_F1), self)
        help_key.setContext(Qt.WindowShortcut)
        help_key.activated.connect(self.shortcutsRequested)

    def _switch_tab(self, name: str):
        v = self.vault
        if name == "Home":
            v.ribbons.setCurrentWidget(v.home_ribbon)
            v.bodies.setCurrentWidget(v.explorer)
        elif name == "Mesh":
            v.ribbons.setCurrentWidget(v.mesh_ribbon)
            v.bodies.setCurrentWidget(v.mesh)
        self.tabChanged.emit(name)

    def current_tab(self) -> str:
        return next((n for n, t in self.vault.tabs.items() if t.isChecked()), "Home")

    def _go_up(self):
        if self.vault.explorer.search.hasFocus():
            return
        path = self.vault.explorer.current_path
        if path != "/":
            self.navigateRequested.emit(path.rstrip("/").rsplit("/", 1)[0] + "/")

    def _activate_current(self):
        payload = self.vault.explorer.payload(self.vault.explorer.list.currentItem())
        if payload:
            self.activateRequested.emit(payload)

    def _show_context_menu(self, global_pos, payloads):
        menu = QMenu(self)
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
        return "tabs" if level in ("Home", "Mesh") else None

    def keytip_targets(self, level: str):
        v, w = self.vault, self.welcome
        if level == "welcome":
            return [("N", w.new_button, w.new_button.click, None),
                    ("O", w.open_button, w.open_button.click, None),
                    ("C", w.clone_button, w.clone_button.click, None)]
        if level == "tabs":
            return [("F", v.file_tab, v.file_tab.showMenu, None),
                    ("H", v.tabs["Home"], v.tabs["Home"].click, "Home"),
                    ("M", v.tabs["Mesh"], v.tabs["Mesh"].click, "Mesh")]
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

    def show_vault(self, name: str):
        self.vault.title_bar.set_vault(name, True)
        self.vault.tabs["Home"].setChecked(True)
        self._switch_tab("Home")
        self.pages.setCurrentWidget(self.vault)
        self.setWindowTitle(APP_TITLE)

    def vault_visible(self) -> bool:
        return self.pages.currentWidget() is self.vault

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
