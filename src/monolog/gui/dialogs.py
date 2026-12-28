"""Dialogs styled like the Figma unlock / clone dialogs: a square white card
with a #5d6678 border and a hard 3 px shadow, over a 35 % black scrim."""
import os

from PySide6.QtCore import QRegularExpression, QSize, Qt, QTimer, Signal
from PySide6.QtGui import QRegularExpressionValidator
from PySide6.QtWidgets import (
    QAbstractItemView, QCheckBox, QDialog, QFrame, QGridLayout, QHBoxLayout, QHeaderView, QScrollArea,
    QTreeWidget, QTreeWidgetItem, QVBoxLayout, QWidget,
)

from monolog.gui.widgets import (
    ExtensionGuard, Label, PasswordField, apply_card_shadow, keeps_extension, small_button, RowDelegate, ROLE_DOT,
)


# Rules for passwords chosen in the GUI (new and cloned vaults). Unlocking an
# existing vault never applies them: older vaults may use shorter values.
MIN_MASTER_LENGTH = 5
MIN_PIN_DIGITS = 4


def credential_problem(master: str, confirm: str, pin: str) -> str:
    """The first thing wrong with a new master password / PIN pair, or ''."""
    if not master or not pin:
        return "Enter the master password and the PIN."
    if len(master) < MIN_MASTER_LENGTH:
        return f"The master password needs at least {MIN_MASTER_LENGTH} characters."
    if master != confirm:
        return "The master passwords do not match."
    if not pin.isdigit() or len(pin) < MIN_PIN_DIGITS:
        return f"The PIN needs at least {MIN_PIN_DIGITS} digits (numbers only)."
    return ""


def pin_field() -> "PasswordField":
    field = PasswordField(placeholder=f"At least {MIN_PIN_DIGITS} digits")
    field.edit.setValidator(QRegularExpressionValidator(QRegularExpression(r"\d*")))
    return field


class _SheetScroll(QScrollArea):
    """Holds a dialog's card. As large as the card, but never larger than the
    screen: when zoomed in on a small screen the card scrolls instead."""

    def sizeHint(self):
        body = self.widget()
        lay = body.layout()
        w = body.sizeHint().width()
        h = lay.heightForWidth(w) if lay.hasHeightForWidth() else body.sizeHint().height()
        screen = self.screen()
        if screen is None:
            return QSize(w, h)
        room = screen.availableGeometry().size() - QSize(40, 40)
        if h > room.height():
            w += self.verticalScrollBar().sizeHint().width()
            h = room.height()
        return QSize(min(w, room.width()), h)

    def minimumSizeHint(self):
        return QSize(0, 0)


class SheetDialog(QDialog):
    """Base card dialog. Body widgets go in self.body; buttons in add_button()."""

    def __init__(self, parent, title: str, subtitle: str = "", width: int = 440, danger: bool = False):
        super().__init__(parent)
        self.setWindowFlags(Qt.Dialog | Qt.FramelessWindowHint)
        self.setAttribute(Qt.WA_TranslucentBackground)
        self.setModal(True)
        owner = parent.window() if parent is not None else None
        if isinstance(owner, SheetDialog):      # stacked over another sheet: same window, same scrim
            owner = owner._scrim_owner
        self._scrim_owner = owner
        self._scrim_on = False
        # False while work the dialog started is still running: Escape and
        # reject() are ignored, so a half-finished unlock or clone is never
        # abandoned. done() still closes it.
        self.closable = True

        outer = QVBoxLayout(self)
        outer.setContentsMargins(0, 0, 0, 0)
        self.sheet_scroll = _SheetScroll()
        self.sheet_scroll.setObjectName("sheetScroll")
        self.sheet_scroll.setWidgetResizable(True)
        self.sheet_scroll.setFrameShape(QFrame.NoFrame)
        self.sheet_scroll.setHorizontalScrollBarPolicy(Qt.ScrollBarAsNeeded)
        sheet_body = QWidget()
        sheet_body.setObjectName("sheetBody")
        holder = QVBoxLayout(sheet_body)
        holder.setContentsMargins(0, 0, 3, 3)         # room for the hard shadow
        self.card = QFrame()
        self.card.setObjectName("dialogCard")
        self.card.setFixedWidth(width)
        apply_card_shadow(self.card)
        holder.addWidget(self.card)
        self.sheet_scroll.setWidget(sheet_body)
        sheet_body.setAutoFillBackground(False)
        outer.addWidget(self.sheet_scroll)
        # Reparented widgets count as hidden (size 0) until the dialog is first
        # shown, but the dialog sizes itself from them just before that.
        sheet_body.show()
        self.card.show()

        lay = QVBoxLayout(self.card)
        lay.setContentsMargins(23, 20, 23, 20)
        lay.setSpacing(0)
        self.title = Label(title, "dialogTitleDanger" if danger else "dialogTitle", wrap=True)
        lay.addWidget(self.title)
        self.subtitle = Label(subtitle, "dialogSubtitle", wrap=True)
        lay.addSpacing(7)
        lay.addWidget(self.subtitle)
        self.subtitle.setVisible(bool(subtitle))   # after it has a parent, or it opens as a window
        lay.addSpacing(24)

        self.body = QVBoxLayout()
        self.body.setSpacing(0)
        self.body.setContentsMargins(0, 0, 0, 0)
        lay.addLayout(self.body)

        self.error = Label("", "dialogError", wrap=True)
        self.error.hide()
        lay.addSpacing(10)
        lay.addWidget(self.error)
        lay.addSpacing(22)

        self.buttons = QHBoxLayout()
        self.buttons.setSpacing(8)
        self._left = QHBoxLayout()
        self._left.setSpacing(8)
        self._right = QHBoxLayout()
        self._right.setSpacing(8)
        self.buttons.addLayout(self._left)
        self.buttons.addStretch(1)
        self.buttons.addLayout(self._right)
        lay.addLayout(self.buttons)

    # -- building ------------------------------------------------------------
    def add_field(self, label: str, widget, gap_after: int = 30):
        self.body.addWidget(Label(label, "fieldLabel"))
        self.body.addSpacing(6)
        self.body.addWidget(widget)
        self.body.addSpacing(gap_after)
        return widget

    def add_text(self, text: str, object_name: str = "bodyText", gap_after: int = 12):
        label = Label(text, object_name, wrap=True)
        label.setTextFormat(Qt.PlainText)
        self.body.addWidget(label)
        self.body.addSpacing(gap_after)
        return label

    def add_button(self, text: str, role: str = "secondary", left: bool = False):
        name = {"primary": "primaryButton", "danger": "dangerButton"}.get(role, "secondaryButton")
        button = small_button(text, name)
        (self._left if left else self._right).addWidget(button)
        return button

    def show_error(self, message: str):
        self.error.setText(message)
        self.error.setVisible(bool(message))
        self.fit_to_content()

    def fit_to_content(self):
        """Size the dialog to its card (capped at the screen by _SheetScroll).
        The layouts' cached sizes can predate a widget being shown, so drop them."""
        for widget in (self.card, self.sheet_scroll.widget(), self.sheet_scroll):
            if widget.layout() is not None:
                widget.layout().invalidate()
            widget.updateGeometry()               # also clears the size its parent's layout cached
        self.layout().invalidate()
        self.adjustSize()

    # -- scrim and placement --------------------------------------------------
    def _set_scrim(self, on: bool):
        owner = self._scrim_owner
        if owner is None or on == self._scrim_on or not hasattr(owner, "push_scrim"):
            return
        if on and not self.isModal():
            return      # non-modal sheets (edit session, PIN display) leave the window usable
        self._scrim_on = on
        owner.push_scrim() if on else owner.pop_scrim()

    def showEvent(self, event):
        self._set_scrim(True)
        self.fit_to_content()
        owner = self._scrim_owner
        if owner is not None:
            centre = owner.geometry().center()
            x, y = centre.x() - self.width() // 2, centre.y() - self.height() // 2
            screen = owner.screen()
            if screen is not None:                    # keep the whole card on the screen
                room = screen.availableGeometry()
                x = max(room.left(), min(x, room.right() - self.width()))
                y = max(room.top(), min(y, room.bottom() - self.height()))
            self.move(x, y)
        super().showEvent(event)

    def hideEvent(self, event):
        self._set_scrim(False)
        super().hideEvent(event)

    def reject(self):
        if self.closable:
            super().reject()

    def done(self, result):
        self._set_scrim(False)
        super().done(result)


# ---------------------------------------------------------------------------
# Vault access
# ---------------------------------------------------------------------------
class UnlockDialog(SheetDialog):
    submitted = Signal(str, str)

    def __init__(self, parent, vault_name: str):
        super().__init__(parent, f"Unlock {vault_name}", "Enter both passwords to open this vault.")
        self.master = self.add_field("Master Password", PasswordField())
        self.weak = self.add_field("Weak Password", PasswordField(), gap_after=0)
        self.cancel = self.add_button("Cancel", left=True)
        self.ok = self.add_button("Unlock", "primary")
        self.cancel.clicked.connect(self.reject)
        self.ok.clicked.connect(self._submit)
        self.master.returnPressed.connect(self.weak.setFocus)
        self.weak.returnPressed.connect(self._submit)
        self.ok.setDefault(True)
        QTimer.singleShot(0, self.master.setFocus)

    def _submit(self):
        if not self.master.text() or not self.weak.text():
            self.show_error("Enter both passwords.")
            return
        self.set_busy(True)
        self.submitted.emit(self.master.text(), self.weak.text())

    def set_busy(self, busy: bool, label: str = "Unlocking…"):
        self.closable = not busy
        for w in (self.master, self.weak, self.cancel, self.ok):
            w.setEnabled(not busy)
        self.ok.setText(label if busy else "Unlock")
        if busy:
            self.show_error("")

    def fail(self, message: str):
        self.set_busy(False)
        self.weak.clear()
        self.show_error(message)
        self.master.setFocus()


class CreateVaultDialog(SheetDialog):
    """Passwords for a new vault; its file location was chosen just before."""

    submitted = Signal(str, str)

    def __init__(self, parent, path: str):
        super().__init__(parent, f"Create {os.path.basename(path)}",
                         f"Saved as {path}. Both passwords are needed to open it; there is no recovery if "
                         "you forget them.")
        self.master = self.add_field(f"Master Password (at least {MIN_MASTER_LENGTH} characters)",
                                     PasswordField(), gap_after=20)
        self.confirm = self.add_field("Confirm Master Password", PasswordField(), gap_after=20)
        self.weak = self.add_field(f"Weak Password / PIN (at least {MIN_PIN_DIGITS} digits)", pin_field(),
                                   gap_after=0)
        self.cancel = self.add_button("Cancel", left=True)
        self.ok = self.add_button("Create", "primary")
        self.cancel.clicked.connect(self.reject)
        self.ok.clicked.connect(self._submit)
        self.master.returnPressed.connect(self.confirm.setFocus)
        self.confirm.returnPressed.connect(self.weak.setFocus)
        self.weak.returnPressed.connect(self._submit)
        QTimer.singleShot(0, self.master.setFocus)

    def _submit(self):
        problem = credential_problem(self.master.text(), self.confirm.text(), self.weak.text())
        if problem:
            return self.show_error(problem)
        self.set_busy(True)
        self.submitted.emit(self.master.text(), self.weak.text())

    def set_busy(self, busy: bool):
        self.closable = not busy
        for w in (self.master, self.confirm, self.weak, self.cancel, self.ok):
            w.setEnabled(not busy)
        self.ok.setText("Creating…" if busy else "Create")
        if busy:
            self.show_error("")

    def fail(self, message: str):
        self.set_busy(False)
        self.show_error(message)


class ChangePasswordDialog(SheetDialog):
    """File > Change Vault Password (CLI option 9, via CHANGE_PASS)."""

    submitted = Signal(str, str, str, str)       # old master, old PIN, new master, new PIN

    def __init__(self, parent, vault_name: str):
        super().__init__(parent, f"Change the password of {vault_name}",
                         "The vault stays open. Other devices keep their own passwords.")
        self.old_master = self.add_field("Current Master Password", PasswordField(), gap_after=16)
        self.old_weak = self.add_field("Current Weak Password / PIN", PasswordField(), gap_after=26)
        self.master = self.add_field(f"New Master Password (at least {MIN_MASTER_LENGTH} characters)",
                                     PasswordField(), gap_after=16)
        self.confirm = self.add_field("Confirm New Master Password", PasswordField(), gap_after=16)
        self.weak = self.add_field(f"New Weak Password / PIN (at least {MIN_PIN_DIGITS} digits)", pin_field(),
                                   gap_after=0)
        self.cancel = self.add_button("Cancel", left=True)
        self.ok = self.add_button("Change password", "primary")
        self.cancel.clicked.connect(self.reject)
        self.ok.clicked.connect(self._submit)
        chain = (self.old_master, self.old_weak, self.master, self.confirm)
        for a, b in zip(chain, chain[1:] + (self.weak,)):
            a.returnPressed.connect(b.setFocus)
        self.weak.returnPressed.connect(self._submit)
        QTimer.singleShot(0, self.old_master.setFocus)

    def _submit(self):
        if not self.old_master.text() or not self.old_weak.text():
            return self.show_error("Enter the current master password and PIN.")
        problem = credential_problem(self.master.text(), self.confirm.text(), self.weak.text())
        if problem:
            return self.show_error(problem)
        self.set_busy(True)
        self.submitted.emit(self.old_master.text(), self.old_weak.text(), self.master.text(), self.weak.text())

    def set_busy(self, busy: bool):
        self.closable = not busy
        for w in (self.old_master, self.old_weak, self.master, self.confirm, self.weak, self.cancel, self.ok):
            w.setEnabled(not busy)
        self.ok.setText("Changing…" if busy else "Change password")
        if busy:
            self.show_error("")

    def fail(self, message: str):
        self.set_busy(False)
        self.old_weak.clear()
        self.show_error(message)


class RotateKeyDialog(SheetDialog):
    """Settings > Rotate DEK (Sever & Isolate), CLI option 8, via ROTATE_DEK."""

    submitted = Signal(str, str)                 # master password, PIN

    def __init__(self, parent, vault_name: str, trusted: int):
        super().__init__(parent, f"Rotate the key of {vault_name}",
                         "Sever & Isolate: the vault is re-encrypted with a new data encryption key.",
                         width=480, danger=True)
        devices = f"all {trusted} trusted devices" if trusted > 1 else \
            "the trusted device" if trusted == 1 else "any device you pair later"
        self.add_text(f"Afterwards {devices} must pair with this vault again before they can sync. Files in "
                      "the Recycle Bin are removed for good. The vault locks when it is done; open it again "
                      "with the same password.", gap_after=8)
        self.add_text("Large vaults take a while. Keep MonoLog open until it finishes.", "dialogSubtitle",
                      gap_after=20)
        self.master = self.add_field("Master Password", PasswordField(), gap_after=16)
        self.weak = self.add_field("Weak Password / PIN", pin_field(), gap_after=0)
        self.cancel = self.add_button("Cancel", left=True)
        self.ok = self.add_button("Rotate key", "danger")
        self.cancel.clicked.connect(self.reject)
        self.ok.clicked.connect(self._submit)
        self.master.returnPressed.connect(self.weak.setFocus)
        self.weak.returnPressed.connect(self._submit)
        QTimer.singleShot(0, self.master.setFocus)

    def _submit(self):
        if not self.master.text() or not self.weak.text():
            return self.show_error("Enter the master password and PIN.")
        self.set_busy(True)
        self.submitted.emit(self.master.text(), self.weak.text())

    def set_busy(self, busy: bool):
        self.closable = not busy
        for w in (self.master, self.weak, self.cancel, self.ok):
            w.setEnabled(not busy)
        self.ok.setText("Rotating…" if busy else "Rotate key")
        if busy:
            self.show_error("")

    def fail(self, message: str):
        self.set_busy(False)
        self.weak.clear()
        self.show_error(message)


class RestoreDeletedDialog(SheetDialog):
    """Recycle Bin: files with no live version (CLI option 5)."""

    def __init__(self, parent, items, human_size, fmt_time):
        super().__init__(parent, "Restore deleted files",
                         "Select files to bring back. A restored file whose name is taken gets a ' (1)' "
                         "suffix. Defragmenting the vault empties this list for good.", width=760)
        self.items = list(items)
        self.table = QTreeWidget()
        self.table.setObjectName("trustedTable")
        self.table.setColumnCount(3)
        self.table.setHeaderLabels(["File", "Deleted", "Size"])
        self.table.setRootIsDecorated(False)
        self.table.setIndentation(0)
        self.table.setUniformRowHeights(True)
        self.table.setSelectionMode(QAbstractItemView.ExtendedSelection)
        self.table.setSelectionBehavior(QAbstractItemView.SelectRows)
        self.table.setItemDelegate(RowDelegate(self.table, row_height=30, first_pad=13))
        header = self.table.header()
        header.setSectionsClickable(False)
        header.setStretchLastSection(False)
        header.setSectionResizeMode(0, QHeaderView.Stretch)
        header.resizeSection(1, 160)
        header.resizeSection(2, 90)
        for i, item in enumerate(self.items):
            row = QTreeWidgetItem([item["path"], fmt_time(item["deleted"]) if item["deleted"] else "-",
                                   human_size(item["size"])])
            row.setToolTip(0, item["path"])
            row.setData(0, Qt.UserRole, i)
            self.table.addTopLevelItem(row)
        self.table.setMinimumHeight(min(420, 34 + 30 * max(4, len(self.items))))
        box = QFrame()
        box.setObjectName("listBox")
        bl = QVBoxLayout(box)
        bl.setContentsMargins(0, 0, 0, 0)
        bl.addWidget(self.table)
        self.body.addWidget(box)
        if not self.items:
            self.body.addSpacing(8)
            self.add_text("Nothing to restore: no deleted files are kept in this vault.", "dialogSubtitle",
                          gap_after=0)
        cancel = self.add_button("Close", left=True)
        self.ok = self.add_button("Restore", "primary")
        self.ok.setEnabled(False)
        cancel.clicked.connect(self.reject)
        self.ok.clicked.connect(self.accept)
        self.table.itemSelectionChanged.connect(self._selection)
        self.table.itemDoubleClicked.connect(lambda *_: self.accept())

    def _selection(self):
        n = len(self.table.selectedItems())
        self.ok.setEnabled(n > 0)
        self.ok.setText(f"Restore {n}" if n > 1 else "Restore")

    def selected(self) -> list:
        return [self.items[row.data(0, Qt.UserRole)] for row in self.table.selectedItems()]


class NewVaultCredsDialog(SheetDialog):
    """Asked by the network thread after a clone has downloaded."""

    def __init__(self, parent):
        super().__init__(parent, "Set passwords for the cloned vault",
                         "The vault arrived. Choose the passwords this device will use to open it.")
        self.master = self.add_field(f"Master Password (at least {MIN_MASTER_LENGTH} characters)",
                                     PasswordField(), gap_after=20)
        self.confirm = self.add_field("Confirm Master Password", PasswordField(), gap_after=20)
        self.weak = self.add_field(f"Weak Password / PIN (at least {MIN_PIN_DIGITS} digits)", pin_field(),
                                   gap_after=0)
        self.cancel = self.add_button("Cancel", left=True)
        self.ok = self.add_button("Save passwords", "primary")
        self.master.returnPressed.connect(self.confirm.setFocus)
        self.confirm.returnPressed.connect(self.weak.setFocus)
        self.cancel.clicked.connect(self.reject)
        self.ok.clicked.connect(self._submit)
        self.weak.returnPressed.connect(self._submit)
        QTimer.singleShot(0, self.master.setFocus)

    def _submit(self):
        problem = credential_problem(self.master.text(), self.confirm.text(), self.weak.text())
        if problem:
            return self.show_error(problem)
        self.accept()

    def values(self):
        return self.master.text(), self.weak.text()


# ---------------------------------------------------------------------------
# Pairing
# ---------------------------------------------------------------------------
class PinEntryDialog(SheetDialog):
    def __init__(self, parent, peer_name: str):
        super().__init__(parent, f"Pair with {peer_name}",
                         f"Enter the 6-digit PIN shown on {peer_name}'s screen. "
                         "If the PINs differ, someone is in the middle: cancel.")
        self.pin = PasswordField(placeholder="000000", secret=False)
        self.pin.edit.setValidator(QRegularExpressionValidator(QRegularExpression(r"\d{0,6}")))
        self.pin.edit.setMaxLength(6)
        self.add_field("PIN", self.pin, gap_after=0)
        self.cancel = self.add_button("Cancel", left=True)
        self.ok = self.add_button("Pair", "primary")
        self.cancel.clicked.connect(self.reject)
        self.ok.clicked.connect(self._submit)
        self.pin.returnPressed.connect(self._submit)
        QTimer.singleShot(0, self.pin.setFocus)

    def _submit(self):
        if len(self.pin.text()) != 6:
            return self.show_error("The PIN has 6 digits.")
        self.accept()

    def value(self) -> str:
        return self.pin.text()


class PinDisplayDialog(SheetDialog):
    """Shown while the other device types the PIN; never blocks the network."""

    def __init__(self, parent, peer_name: str, pin: str):
        super().__init__(parent, f"Pairing with {peer_name}",
                         f"Type this PIN on {peer_name} to finish pairing.")
        self.setModal(False)
        digits = Label(f"{pin[:3]} {pin[3:]}", "pinDigits")
        digits.setAlignment(Qt.AlignHCenter)
        digits.setTextInteractionFlags(Qt.TextSelectableByMouse)
        self.body.addWidget(digits)
        self.body.addSpacing(10)
        note = self.add_text("Waiting for the other device…", "dialogSubtitle", gap_after=0)
        note.setAlignment(Qt.AlignHCenter)
        self.close_button = self.add_button("Hide")
        self.close_button.clicked.connect(self.reject)


# ---------------------------------------------------------------------------
# Generic dialogs
# ---------------------------------------------------------------------------
class MessageDialog(SheetDialog):
    def __init__(self, parent, title: str, message: str, danger: bool = False, details: str = ""):
        super().__init__(parent, title, width=440, danger=danger)
        self.add_text(message, gap_after=0)
        if details:
            self.body.addSpacing(8)
            self.add_text(details, "dialogSubtitle", gap_after=0)
        ok = self.add_button("OK", "primary")
        ok.clicked.connect(self.accept)
        ok.setDefault(True)


class OlderPeersDialog(SheetDialog):
    """Trusted devices that still sync but run an older MonoLog. names: ["Laptop (0.1.3)", ...]"""

    def __init__(self, parent, names):
        many = len(names) > 1
        super().__init__(parent, "Older MonoLog on your devices" if many else "Older MonoLog on your device", width=440)
        self.add_text("\n".join(names), gap_after=12)
        self.add_text(f"Sync still works, but {'these devices miss' if many else 'this device misses'} the fixes made "
                      f"since. Please update MonoLog there.", gap_after=16)
        self.dont_show = QCheckBox("Don't show this again")
        self.body.addWidget(self.dont_show)
        ok = self.add_button("OK", "primary")
        ok.clicked.connect(self.accept)
        ok.setDefault(True)


class AboutDialog(SheetDialog):
    """Version, copyright, license and where the source is (the AGPL's "Appropriate Legal Notices")."""

    def __init__(self, parent):
        from monolog import COPYRIGHT, SOURCE_URL, VERSION_LABEL, WEBSITE
        super().__init__(parent, f"MonoLog Vault {VERSION_LABEL}", width=480)
        self.add_text(f"{COPYRIGHT}\n{WEBSITE}", gap_after=12)
        self.add_text("MonoLog Vault is free software: you can redistribute it and/or modify it under the "
                      "terms of the GNU Affero General Public License, version 3 or (at your option) any "
                      "later version.", gap_after=8)
        self.add_text("It comes with ABSOLUTELY NO WARRANTY. This is an alpha release that has not been "
                      "independently security-audited: keep your own copies of important files.", gap_after=8)
        self.add_text(f"Source code: {SOURCE_URL}\nThe license (LICENSE.txt), NOTICE.md and the licenses of "
                      "bundled components (THIRD_PARTY_NOTICES.md) are in the folder MonoLog is installed in.",
                      "dialogSubtitle", gap_after=0)
        source = self.add_button("Source code", left=True)
        source.clicked.connect(lambda: self._open(SOURCE_URL))
        site = self.add_button("Website", left=True)
        site.clicked.connect(lambda: self._open(WEBSITE))
        ok = self.add_button("OK", "primary")
        ok.clicked.connect(self.accept)
        ok.setDefault(True)

    @staticmethod
    def _open(url):
        from PySide6.QtCore import QUrl
        from PySide6.QtGui import QDesktopServices
        QDesktopServices.openUrl(QUrl(url))


class ChoiceDialog(SheetDialog):
    """Buttons map to keys; result() of choose() is the key or None."""

    _PRIMARY = object()

    def __init__(self, parent, title: str, message: str, choices, danger: bool = False, width: int = 480,
                 default=_PRIMARY):
        """default: the key whose button Enter presses (None for the cancel
        button). Left out, it is the primary / danger button."""
        super().__init__(parent, title, width=width, danger=danger)
        self.add_text(message, gap_after=0)
        self.choice = None
        for key, text, role in choices:
            button = self.add_button(text, role, left=(key is None))
            button.clicked.connect(lambda _=False, k=key: self._pick(k))
            if default is ChoiceDialog._PRIMARY:
                button.setDefault(role in ("primary", "danger"))
            else:
                button.setDefault(key == default)
                button.setAutoDefault(key == default)
                if key == default:
                    QTimer.singleShot(0, button.setFocus)

    def _pick(self, key):
        self.choice = key
        self.accept() if key is not None else self.reject()


class TextInputDialog(SheetDialog):
    """One line of text. extension (".jpg", or "" for a file without one) makes
    it a file-name box: the extension cannot be edited (ExtensionGuard), and
    the name in front of it is selected first."""

    def __init__(self, parent, title: str, subtitle: str, label: str, text: str = "",
                 ok_text: str = "OK", select_stem: bool = False, extension=None):
        super().__init__(parent, title, subtitle)
        self.field = self.add_field(label, PasswordField(secret=False), gap_after=0)
        self.field.setText(text)
        self.extension = extension
        self.guard = ExtensionGuard(self.field.edit, extension)
        cancel = self.add_button("Cancel", left=True)
        ok = self.add_button(ok_text, "primary")
        cancel.clicked.connect(self.reject)
        ok.clicked.connect(self._submit)
        self.field.returnPressed.connect(self._submit)

        def _focus():
            self.field.setFocus()
            if extension is not None:
                self.guard.select(0, self.guard.stem_end())
            elif select_stem and "." in text:
                self.field.edit.setSelection(0, text.rfind("."))
            else:
                self.field.edit.selectAll()
        QTimer.singleShot(0, _focus)

    def _submit(self):
        if not self.field.text().strip():
            return self.show_error("This cannot be empty.")
        if not keeps_extension(self.value(), self.extension):
            return self.show_error("Type a name in front of the extension." if self.extension
                                   else "A file without an extension cannot be given one.")
        self.accept()

    def value(self) -> str:
        return self.field.text().strip()


class EditSessionDialog(SheetDialog):
    """The GUI version of the CLI's 'save your edits, close the editor, press Enter'.

    With the automatic save on, it only says that the file is open: MonoLog saves
    it by itself once the program has closed it (see VaultController._watch_open_files).
    The buttons come back when MonoLog cannot tell that, or when saving failed."""

    saveRequested = Signal()
    discardRequested = Signal()
    autoSaveChanged = Signal(bool)

    def __init__(self, parent, name: str, can_auto_save: bool = False, auto_save: bool = False):
        super().__init__(parent, " ", " ")
        self.name = name
        self.setModal(False)
        self.note = self.add_text("Until then the vault keeps syncing, but takes no other changes. The decrypted copy "
                                  "is shredded once the file is saved or closed.", "dialogSubtitle", gap_after=14)
        self.auto_save = QCheckBox("Save automatically when I close the file")
        self.auto_save.setVisible(can_auto_save)
        self.auto_save.setChecked(can_auto_save and auto_save)
        self.auto_save.toggled.connect(self.autoSaveChanged)
        self.body.addWidget(self.auto_save)
        self.discard_button = self.add_button("Close without saving", left=True)
        self.save_button = self.add_button("Save to vault", "primary")
        self.discard_button.clicked.connect(lambda: (self.discardRequested.emit(), self.reject()))
        self.save_button.clicked.connect(self.save)
        self.failed = False                 # saving failed: the user decides from here on
        self._shown = None
        self.show_state()

    def save(self):
        self.saveRequested.emit()
        self.accept()

    def set_auto_save(self, on: bool):
        """The choice was made in the box of another open file."""
        self.auto_save.blockSignals(True)
        self.auto_save.setChecked(on)
        self.auto_save.blockSignals(False)
        self.show_state()

    def show_state(self, unsure: bool = False):
        """unsure: MonoLog cannot tell whether the program still has the file open."""
        waits = self.auto_save.isChecked() and not self.failed
        state = (waits, unsure)
        if state == self._shown:
            return
        self._shown = state
        if waits and not unsure:
            self.title.setText(f"{self.name} is active")
            self.subtitle.setText("Close the file in its app. MonoLog then saves it here by itself.")
        elif waits:
            self.title.setText(f"{self.name} is active")
            self.subtitle.setText("MonoLog can't tell whether its app still has the file open. When you have saved "
                                  "and closed it there, press Save to vault.")
        else:
            self.title.setText(f"Editing {self.name}")
            self.subtitle.setText("The file is open in its default app. Save your changes there and close it, "
                                  "then come back here.")
        for widget in (self.note, self.discard_button, self.save_button):
            widget.setVisible(not waits or unsure)
        self.fit_to_content()

    def come_back(self, message: str = ""):
        """Shown again: the file is still open, and message says why."""
        if message:
            self.failed = True
        self.show_state()
        self.show()
        if message:
            self.show_error(message)

    def keyPressEvent(self, event):
        if event.key() == Qt.Key_Escape:   # must choose explicitly
            return
        super().keyPressEvent(event)


class BusyDialog(SheetDialog):
    def __init__(self, parent, title: str, message: str):
        super().__init__(parent, title, message, width=380)
        self.setModal(True)
        self.closable = False


class PropertiesDialog(SheetDialog):
    def __init__(self, parent, title: str, rows):
        super().__init__(parent, title, width=520)
        grid = QGridLayout()
        grid.setHorizontalSpacing(16)
        grid.setVerticalSpacing(10)
        for r, (key, value) in enumerate(rows):
            grid.addWidget(Label(key, "previewKey"), r, 0, Qt.AlignTop)
            val = Label(str(value), "previewValue", wrap=True)
            val.setTextInteractionFlags(Qt.TextSelectableByMouse)
            grid.addWidget(val, r, 1)
        grid.setColumnStretch(1, 1)
        self.body.addLayout(grid)
        ok = self.add_button("Close", "primary")
        ok.clicked.connect(self.accept)


class TableDialog(SheetDialog):
    """Read-only table, used for the sync ledger."""

    def __init__(self, parent, title: str, subtitle: str, headers, rows, widths=None, dot_column: int = -1):
        super().__init__(parent, title, subtitle, width=900)
        table = QTreeWidget()
        table.setObjectName("trustedTable")
        table.setColumnCount(len(headers))
        table.setHeaderLabels(headers)
        table.setRootIsDecorated(False)
        table.setIndentation(0)
        table.setUniformRowHeights(True)
        table.setSelectionMode(QAbstractItemView.NoSelection)
        table.setFocusPolicy(Qt.NoFocus)
        table.setItemDelegate(RowDelegate(table, row_height=30, first_pad=13, dot_column=dot_column))
        header = table.header()
        header.setStretchLastSection(True)
        header.setSectionsClickable(False)
        for i, w in enumerate(widths or []):
            header.resizeSection(i, w)
        for row in rows:
            item = QTreeWidgetItem([str(v) for v in row["cells"]])
            if row.get("dot"):
                item.setData(dot_column, ROLE_DOT, row["dot"])
            table.addTopLevelItem(item)
        table.setMinimumHeight(min(460, 34 + 30 * max(3, len(rows))))
        box = QFrame()
        box.setObjectName("listBox")
        bl = QVBoxLayout(box)
        bl.setContentsMargins(0, 0, 0, 0)
        bl.addWidget(table)
        self.body.addWidget(box)
        if not rows:
            self.body.addSpacing(8)
            self.add_text("The ledger is empty.", "dialogSubtitle", gap_after=0)
        ok = self.add_button("Close", "primary")
        ok.clicked.connect(self.accept)


class ClonePeersDialog(SheetDialog):
    """'Clone from Peer': lists peers in pairing mode, each with a Clone button."""

    cloneRequested = Signal(object)
    rescanRequested = Signal()

    def __init__(self, parent):
        super().__init__(parent, "Clone from Peer", "Choose a peer to pull a vault from.", width=520)
        self.box = QFrame()
        self.box.setObjectName("listBox")
        self.box.setMinimumHeight(128)
        self.rows = QVBoxLayout(self.box)
        self.rows.setContentsMargins(0, 0, 0, 0)
        self.rows.setSpacing(0)
        self.body.addWidget(self.box)
        self.body.addSpacing(14)
        self.note = self.add_text("On the other device, open the vault and turn on Pairing Mode in the Mesh tab. "
                                  "You will confirm the clone with a PIN.", "dialogSubtitle", gap_after=0)
        self.rescan = self.add_button("Scan again", left=True)
        self.rescan.clicked.connect(self.rescanRequested)
        self.cancel = self.add_button("Cancel")
        self.cancel.clicked.connect(self.reject)
        self.set_scanning()

    def _clear(self):
        while self.rows.count():
            item = self.rows.takeAt(0)
            if item.widget():
                item.widget().deleteLater()

    def set_scanning(self):
        self._clear()
        note = Label("Scanning the local network (5 s)…", "emptyNote")
        note.setContentsMargins(13, 12, 13, 12)
        self.rows.addWidget(note)
        self.rows.addStretch(1)
        self.rescan.setEnabled(False)

    def set_peers(self, peers):
        self._clear()
        self.rescan.setEnabled(True)
        if not peers:
            note = Label("No device in pairing mode was found.", "emptyNote")
            note.setContentsMargins(13, 12, 13, 12)
            self.rows.addWidget(note)
        for i, peer in enumerate(peers):
            row = QFrame()
            row.setObjectName("peerRow" if i else "panelHeaderless")
            problem = bool(peer.get("problem"))
            row.setMinimumHeight(62) if problem else row.setFixedHeight(62)
            hl = QHBoxLayout(row)
            hl.setContentsMargins(13, 8, 13, 8)
            text = QVBoxLayout()
            text.setSpacing(4)
            text.addWidget(Label(f"{peer['name']} [{peer['short_hash']}]", "peerName"))
            text.addWidget(Label(peer.get("subtitle", "Pairing mode"), "peerSub", wrap=problem))
            hl.addLayout(text, 1)
            if not problem:                      # another sync protocol: cloning would fail
                button = small_button("Clone")
                button.clicked.connect(lambda _=False, p=peer: self.cloneRequested.emit(p))
                hl.addWidget(button)
            self.rows.addWidget(row)
        self.rows.addStretch(1)

    def set_busy(self, text: str):
        self.closable = False
        self.cancel.setEnabled(False)
        self.rescan.setEnabled(False)
        for button in self.box.findChildren(type(self.cancel)):
            button.setEnabled(False)
        self.show_error("")
        self.note.setText(text)

    def set_note(self, text: str):
        self.note.setText(text)

    def fail(self, message: str):
        self.closable = True
        self.cancel.setEnabled(True)
        self.rescan.setEnabled(True)
        for button in self.box.findChildren(type(self.cancel)):
            button.setEnabled(True)
        self.show_error(message)
