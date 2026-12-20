"""Reusable widgets for the desktop app (icons, ribbon parts, row painters,
progress pop-ups, password fields). Geometry follows the Figma frames."""
import math
import os
import weakref
from functools import lru_cache

from PySide6.QtCore import QByteArray, QEvent, QObject, QPointF, QRect, QRectF, QSize, Qt, Signal
from PySide6.QtGui import (
    QColor, QFont, QFontMetrics, QIcon, QIconEngine, QKeySequence, QPainter, QPen, QPixmap, QTextCursor, QTextOption,
)
from PySide6.QtSvg import QSvgRenderer
from PySide6.QtSvgWidgets import QSvgWidget
from PySide6.QtWidgets import (
    QFrame, QGraphicsDropShadowEffect, QHBoxLayout, QLabel, QLineEdit,
    QProgressBar, QPushButton, QSizePolicy, QStyle, QStyledItemDelegate, QTextEdit,
    QToolButton, QVBoxLayout, QWidget,
)

from monolog.gui import styles, theme
from monolog.vaultmap import VaultDatabase
from monolog.gui.zoom import factor, px, set_fixed

ASSETS = os.path.join(os.path.dirname(os.path.abspath(__file__)), "assets")


def asset(name: str) -> str:
    path = os.path.join(ASSETS, name)
    if not os.path.exists(path):
        raise FileNotFoundError(f"GUI asset missing: {path}")
    return path


def qcolor(value) -> QColor:
    """A palette colour: '#rrggbb' or a (colour, alpha) fill."""
    if isinstance(value, tuple):
        c = QColor(value[0])
        c.setAlphaF(value[1])
        return c
    return QColor(value)


def token(name: str) -> QColor:
    """A colour of the current theme, for code that paints by hand."""
    return qcolor(theme.current_palette()[name])


@lru_cache(maxsize=None)
def _svg_source(name: str) -> str:
    with open(asset(name), encoding="utf-8") as f:
        return f.read()


def svg_bytes(name: str) -> QByteArray:
    """The SVG with the current theme's colours in place of the design's."""
    text = _svg_source(name)
    for original, colour in theme.icon_map(theme.current_palette()).items():
        for spelling in (original, original.upper()):
            text = text.replace(spelling, colour)
    return QByteArray(text.encode("utf-8"))


@lru_cache(maxsize=None)
def _renderer(name: str, key) -> QSvgRenderer:
    renderer = QSvgRenderer(svg_bytes(name))
    if not renderer.isValid():
        raise ValueError(f"Invalid SVG asset: {name}")
    return renderer


def svg_renderer(name: str) -> QSvgRenderer:
    return _renderer(name, theme.current_palette()["KEY"])


class ThemedIconEngine(QIconEngine):
    """Paints an SVG asset in the current theme's colours, every time it is
    painted: icons already on buttons follow a theme change at their next
    repaint, with nothing to re-set."""

    def __init__(self, name: str):
        super().__init__()
        self.name = name

    def paint(self, painter, rect, mode, state):
        painter.save()
        if mode == QIcon.Disabled:
            painter.setOpacity(0.4)
        svg_renderer(self.name).render(painter, QRectF(rect))
        painter.restore()

    def pixmap(self, size, mode, state):
        pm = QPixmap(size)
        pm.fill(Qt.transparent)
        p = QPainter(pm)
        p.setRenderHint(QPainter.Antialiasing)
        self.paint(p, QRect(0, 0, size.width(), size.height()), mode, state)
        p.end()
        return pm

    def clone(self):
        return ThemedIconEngine(self.name)


@lru_cache(maxsize=None)
def icon(name: str) -> QIcon:
    asset(name)                                # fail early on a missing file
    return QIcon(ThemedIconEngine(name))


_themed_widgets = weakref.WeakSet()


def theme_changed():
    """Called by theme.apply(): reload what does not repaint from the theme."""
    _renderer.cache_clear()
    for widget in list(_themed_widgets):
        try:
            widget.reload_theme()
        except RuntimeError:                   # deleted on the C++ side
            pass


def apply_card_shadow(widget: QWidget):
    """The design's hard drop shadow: 3 px right, 3 px down, no blur, #00000047."""
    effect = QGraphicsDropShadowEffect(widget)
    effect.setBlurRadius(0)
    effect.setOffset(3, 3)
    effect.setColor(QColor(*styles.SHADOW))
    widget.setGraphicsEffect(effect)


def repolish(widget: QWidget):
    widget.style().unpolish(widget)
    widget.style().polish(widget)
    widget.update()


class SvgIcon(QSvgWidget):
    """An SVG at its own root width/height (never stretched), in the
    current theme's colours."""

    def __init__(self, name: str, parent=None):
        super().__init__(parent)
        self.name = name
        self.load(svg_bytes(name))
        size = self.renderer().defaultSize()
        self.setFixedSize(size)
        self.setAttribute(Qt.WA_TranslucentBackground)
        self.setStyleSheet("background: transparent;")
        _themed_widgets.add(self)

    def reload_theme(self):
        self.load(svg_bytes(self.name))


class Label(QLabel):
    def __init__(self, text: str = "", object_name: str = "", parent=None, wrap: bool = False):
        super().__init__(text, parent)
        if object_name:
            self.setObjectName(object_name)
        self.setWordWrap(wrap)
        self.setTextInteractionFlags(Qt.NoTextInteraction)


class WrapText(QTextEdit):
    """Read-only text for the preview pane. It wraps anywhere (a UUID or a long
    name with no spaces still fits), is exactly as tall as its text, and can be
    clicked into: a click puts the cursor there, Shift + arrows or a drag
    select, Ctrl+C copies."""

    def __init__(self, text: str = "", object_name: str = "", parent=None):
        super().__init__(parent)
        if object_name:
            self.setObjectName(object_name)
        self.setAcceptRichText(False)
        self.setFrameShape(QFrame.NoFrame)
        self.setHorizontalScrollBarPolicy(Qt.ScrollBarAlwaysOff)
        self.setVerticalScrollBarPolicy(Qt.ScrollBarAlwaysOff)
        self.setLineWrapMode(QTextEdit.WidgetWidth)
        self.setWordWrapMode(QTextOption.WrapAtWordBoundaryOrAnywhere)
        self.setSizePolicy(QSizePolicy.Preferred, QSizePolicy.Fixed)
        self.setFocusPolicy(Qt.ClickFocus)
        self.document().setDocumentMargin(0)
        self.viewport().setAutoFillBackground(False)
        self.viewport().setCursor(Qt.IBeamCursor)
        self._read_only()
        self.document().documentLayout().documentSizeChanged.connect(lambda _s: self.updateGeometry())
        self.setPlainText(text)

    def _read_only(self):
        self.setReadOnly(True)
        # TextSelectableByKeyboard shows the text cursor where the click landed.
        self.setTextInteractionFlags(Qt.TextSelectableByMouse | Qt.TextSelectableByKeyboard)

    def setText(self, text: str):
        self.setPlainText(text)

    def text(self) -> str:
        return self.toPlainText()

    def _text_height(self) -> int:
        return math.ceil(self.document().size().height()) + 2 * self.frameWidth()

    def sizeHint(self):
        return QSize(super().sizeHint().width(), self._text_height())

    def minimumSizeHint(self):
        return QSize(0, self._text_height())

    def event(self, event):
        # Keys typed here are for the text, not the window's shortcuts (Ctrl+C
        # copies this text instead of the selected files).
        if event.type() == QEvent.ShortcutOverride and self.hasFocus() and (
                event.matches(QKeySequence.Copy) or event.matches(QKeySequence.SelectAll)):
            event.accept()
            return True
        return super().event(event)

    def focusOutEvent(self, event):
        super().focusOutEvent(event)
        cursor = self.textCursor()
        if cursor.hasSelection() and event.reason() != Qt.PopupFocusReason:
            cursor.clearSelection()
            self.setTextCursor(cursor)


def keeps_extension(name: str, ext) -> bool:
    """True if a typed file name (or path) still ends in the extension ext, with
    a name in front of it. ext None means anything goes (folders)."""
    if ext is None:
        return True
    return VaultDatabase.file_extension(name) == ext and bool(name.strip())


class ExtensionGuard(QObject):
    """Keeps a file's extension while its name is edited in a QLineEdit or a
    QTextEdit: only the name in front of it can change. Typing, Backspace,
    Delete, Cut and Paste act on that part of the selection (typing with the
    cursor inside the extension goes in front of it), and any other change
    that would alter the extension (the context menu, Undo, a drop) is put
    back. ext None turns the guard off; "" means a file without an extension,
    which cannot be given one."""

    def __init__(self, editor, ext=None):
        super().__init__(editor)
        self.editor, self.ext = editor, ext
        self._busy = False
        self._good = self._text()
        editor.installEventFilter(self)
        editor.textChanged.connect(lambda *_: self._changed())

    def reset(self, ext="keep"):
        if ext != "keep":
            self.ext = ext
        self._good = self._text()

    def _active(self) -> bool:
        return self.ext is not None and not self.editor.isReadOnly()

    def _text(self) -> str:
        e = self.editor
        return e.text() if isinstance(e, QLineEdit) else e.toPlainText()

    def _set_text(self, text: str):
        e = self.editor
        e.setText(text) if isinstance(e, QLineEdit) else e.setPlainText(text)

    def stem_end(self) -> int:
        return len(self._text()) - len(self.ext or "")

    def _selection(self):
        e = self.editor
        if isinstance(e, QLineEdit):
            if e.hasSelectedText():
                return e.selectionStart(), e.selectionStart() + e.selectionLength()
            return e.cursorPosition(), e.cursorPosition()
        c = e.textCursor()
        return c.selectionStart(), c.selectionEnd()

    def select(self, start: int, end: int):
        e = self.editor
        if isinstance(e, QLineEdit):
            e.setSelection(start, end - start) if end > start else e.setCursorPosition(start)
            return
        c = e.textCursor()
        c.setPosition(start)
        c.setPosition(end, QTextCursor.KeepAnchor)
        e.setTextCursor(c)

    def _allowed(self, text: str) -> bool:
        # While typing, the name in front of the extension may be empty for a moment.
        if VaultDatabase.file_extension(text) == self.ext:
            return True
        return bool(self.ext) and text.replace("\\", "/").rsplit("/", 1)[-1] == self.ext

    def eventFilter(self, obj, event):
        if obj is self.editor and event.type() == QEvent.KeyPress and self._active():
            return self._key(event)
        return False

    def _key(self, event) -> bool:
        key = event.key()
        removing = key in (Qt.Key_Backspace, Qt.Key_Delete) or event.matches(QKeySequence.Cut)
        inserting = event.matches(QKeySequence.Paste) or (event.text() != "" and event.text().isprintable())
        if not (removing or inserting):
            return False
        end = self.stem_end()
        a, b = self._selection()
        if a == b:
            if (key == Qt.Key_Backspace and a > end) or (key == Qt.Key_Delete and a >= end):
                return True                             # it would delete part of the extension
            if inserting and a > end:
                self.select(end, end)                   # type in front of the extension
            return False
        a, b = min(a, end), min(b, end)
        if a == b:                                      # only the extension was selected
            if inserting:
                self.select(end, end)
                return False
            return True
        self.select(a, b)                               # leave the extension out of the selection
        return False

    def _changed(self):
        if self._busy or not self._active():
            return
        text = self._text()
        if self._allowed(text):
            self._good = text
            return
        self._busy = True
        try:
            pos = min(self._selection()[0], len(self._good) - len(self.ext))
            self._set_text(self._good)
            self.select(max(pos, 0), max(pos, 0))
        finally:
            self._busy = False


class EditableName(WrapText):
    """The preview pane's title, where the file or folder can be renamed. A
    click starts renaming with the cursor where the click landed; a
    double-click selects the name without its extension. A file keeps its
    extension (ExtensionGuard). Enter or clicking away renames, Esc cancels.
    Emits renamed(new text) only for a real change."""
    renamed = Signal(str)
    editing = False                        # class defaults: Qt sends events while __init__ runs
    renamable = False

    def __init__(self, object_name: str = "", parent=None):
        super().__init__("", object_name, parent)
        self.renamable = False
        self.editing = False
        self._before = ""
        self.guard = ExtensionGuard(self)
        self.setProperty("editing", False)

    def setText(self, text: str):
        if self.editing:
            self._stop(commit=False)
        super().setText(text)

    def set_extension(self, ext):
        """The extension the name must keep: ".jpg", "" (a file without one),
        or None (a folder: any name)."""
        self.guard.reset(ext)

    def mousePressEvent(self, event):
        if self.renamable and not self.editing and event.button() == Qt.LeftButton:
            at = self.cursorForPosition(event.position().toPoint()).position()
            self.start_edit(select=False)
            super().mousePressEvent(event)
            self.guard.select(at, at)          # where the click landed, before the frame appeared
            return
        super().mousePressEvent(event)

    def mouseDoubleClickEvent(self, event):
        if self.renamable and event.button() == Qt.LeftButton:
            if not self.editing:
                self.start_edit(select=False)
            self.select_name()
            return
        super().mouseDoubleClickEvent(event)

    def select_name(self):
        """Selects the name without its extension."""
        self.guard.select(0, max(self.guard.stem_end(), 0))

    def start_edit(self, select: bool = True):
        self.editing, self._before = True, self.toPlainText()
        self.setReadOnly(False)
        self.setTextInteractionFlags(Qt.TextEditorInteraction)
        self.setProperty("editing", True)
        self.style().unpolish(self)
        self.style().polish(self)
        self.guard.reset()
        self.setFocus(Qt.OtherFocusReason)
        if select:
            self.select_name()

    def _stop(self, commit: bool):
        text = " ".join(self.toPlainText().split("\n")).strip()
        self.editing = False
        self._read_only()
        self.setProperty("editing", False)
        self.style().unpolish(self)
        self.style().polish(self)
        if commit and text and text != self._before and keeps_extension(text, self.guard.ext):
            super().setText(text)
            self.renamed.emit(text)
        else:
            super().setText(self._before)

    def event(self, event):
        if self.editing and event.type() == QEvent.ShortcutOverride:
            event.accept()                      # every key goes to the name while renaming
            return True
        return super().event(event)

    def keyPressEvent(self, event):
        if self.editing:
            if event.key() in (Qt.Key_Return, Qt.Key_Enter):
                self._stop(commit=True)
                return
            if event.key() == Qt.Key_Escape:
                self._stop(commit=False)
                return
        super().keyPressEvent(event)

    def insertFromMimeData(self, source):
        # A pasted name is one line.
        if source.hasText():
            self.insertPlainText(" ".join(source.text().splitlines()))

    def focusOutEvent(self, event):
        if self.editing and event.reason() != Qt.PopupFocusReason:
            self._stop(commit=True)
        super().focusOutEvent(event)


def hline(object_name: str = "ribbonSep") -> QFrame:
    line = QFrame()
    line.setObjectName(object_name)
    line.setFixedHeight(1)
    return line


class VSep(QFrame):
    """1 x 80 ribbon separator."""

    def __init__(self, parent=None):
        super().__init__(parent)
        self.setObjectName("ribbonSep")
        self.setFixedSize(1, 80)


# ---------------------------------------------------------------------------
# Ribbon
# ---------------------------------------------------------------------------
class RibbonButton(QToolButton):
    """A large ribbon button: icon over its label. When the ribbon runs out of
    room it shows its icon only (44 px wide, label in the tooltip), and on a
    very short window it is also lower (40 px)."""
    ICON_ONLY_WIDTH, LOW_HEIGHT = 44, 40

    def __init__(self, text: str, icon_name: str, width: int = 76, height: int = 62,
                 toggle: bool = False, parent=None):
        super().__init__(parent)
        self._full_size = (width, height)
        self.mode = (False, False)        # (icon only, low)
        self._auto_tip = False            # True while the tooltip is just the label
        self.setObjectName("ribbonToggle" if toggle else "ribbonButton")
        self.setText(text)
        self.setIcon(icon(icon_name))
        self.setIconSize(QSize(24, 24))
        self.setToolButtonStyle(Qt.ToolButtonTextUnderIcon)
        self.setFixedSize(width, height)
        self.setCheckable(toggle)
        self.setCursor(Qt.PointingHandCursor)
        self.setFocusPolicy(Qt.TabFocus)

    @property
    def compact(self) -> bool:
        return self.mode[0]

    def set_mode(self, icon_only: bool, low: bool = False):
        if (icon_only, low) == self.mode:
            return
        self.mode = (icon_only, low)
        self.setToolButtonStyle(Qt.ToolButtonIconOnly if icon_only else Qt.ToolButtonTextUnderIcon)
        width, height = self._full_size
        set_fixed(self, self.ICON_ONLY_WIDTH if icon_only else width, self.LOW_HEIGHT if low else height)
        if icon_only and not self.toolTip():
            self._auto_tip = True
        if self._auto_tip:
            super().setToolTip(self.text().replace("\n", " ") if icon_only else "")
            self._auto_tip = icon_only

    def setText(self, text: str):
        super().setText(text)
        if getattr(self, "_auto_tip", False):
            super().setToolTip(text.replace("\n", " "))


class RibbonGroup(QWidget):
    """Buttons over a centred 11 px caption, like the Figma ribbon groups."""

    def __init__(self, caption: str, buttons, pad: int = 8, top: int = 2, parent=None):
        super().__init__(parent)
        outer = QVBoxLayout(self)
        outer.setContentsMargins(pad, top, pad, 3)
        outer.setSpacing(0)
        row = QHBoxLayout()
        row.setContentsMargins(0, 0, 0, 0)
        row.setSpacing(0)
        for button in buttons:
            row.addWidget(button, 0, Qt.AlignTop)
        outer.addLayout(row)
        self.row = row
        outer.addStretch(1)
        self.caption = Label(caption, "groupCaption")
        self.caption.setAlignment(Qt.AlignHCenter | Qt.AlignTop)
        self.caption.setFixedHeight(15)
        outer.addWidget(self.caption)
        if caption:
            self.setToolTip(caption)       # still says what the group is when the caption is hidden

    def arrange(self, buttons):
        """Show buttons, in this order; any other button of the group is hidden
        (Customize Ribbon). Returns how many are shown."""
        for i in reversed(range(self.row.count())):
            self.row.takeAt(i)
        shown = 0
        for button, visible in buttons:
            self.row.addWidget(button, 0, Qt.AlignTop)
            button.setVisible(visible)
            shown += bool(visible)
        return shown


# ---------------------------------------------------------------------------
# Row painting (file list, trusted devices)
# ---------------------------------------------------------------------------
ROLE_DOT = Qt.UserRole + 1      # dot SVG name for the status column
ROLE_PAYLOAD = Qt.UserRole + 2  # dict describing the row
ROLE_HEADER = Qt.UserRole + 3   # a group header row ("Synced  3"): text is the count
ROLE_DELETED = Qt.UserRole + 4  # a soft-deleted file, shown struck through (View > Show Soft-Deleted)
CHECKBOX = 14                   # item checkbox, design px


class RowDelegate(QStyledItemDelegate):
    """Paints rows with the Figma offsets instead of the platform style.

    first_pad: x of the first column's icon (or text when there is no icon).
    icon_text_x: x of the first column's text when it has an icon.
    dot_column: column that shows a 7 px status dot, text 14 px after it.
    All sizes are design sizes at 100 %; painting scales them to the zoom.
    """

    def __init__(self, parent=None, row_height: int = 34, first_pad: int = 16,
                 icon_text_x: int = 44, dot_column: int = 3, primary_columns=(0,)):
        super().__init__(parent)
        self.row_height = row_height
        self.first_pad = first_pad
        self.icon_text_x = icon_text_x
        self.dot_column = dot_column
        self.primary_columns = set(primary_columns)
        self.icon_px = 18
        self.checkboxes = False           # View > Item Checkboxes (the file list only)

    def sizeHint(self, option, index):
        return QSize(super().sizeHint(option, index).width(), px(self.row_height))

    def checkbox_rect(self, rect) -> QRect:
        size = px(CHECKBOX)
        return QRect(rect.x() + px(self.first_pad), rect.y() + (rect.height() - size) // 2, size, size)

    def _paint_header(self, painter, option, index):
        rect = option.rect
        painter.fillRect(rect, token("SURFACE"))
        if index.column() != 0:
            return
        font = option.font
        font.setWeight(QFont.DemiBold)
        painter.setFont(font)
        painter.setPen(QPen(token("TEXT")))
        label = str(index.data(Qt.DisplayRole) or "")
        x = rect.x() + px(self.first_pad)
        painter.drawText(QRectF(x, rect.y(), rect.width(), rect.height()), Qt.AlignVCenter | Qt.AlignLeft, label)
        width = QFontMetrics(font).horizontalAdvance(label)
        painter.setFont(option.font)
        painter.setPen(QPen(token("TEXT_MUTED")))
        painter.drawText(QRectF(x + width + px(12), rect.y(), rect.width(), rect.height()),
                         Qt.AlignVCenter | Qt.AlignLeft, str(index.data(ROLE_HEADER)))

    def paint(self, painter: QPainter, option, index):
        if index.data(ROLE_HEADER) is not None:
            painter.save()
            self._paint_header(painter, option, index)
            painter.restore()
            return
        painter.save()
        rect = option.rect
        selected = bool(option.state & QStyle.State_Selected)
        if selected:
            painter.fillRect(rect, token("ACCENT_ROW"))
        elif option.state & QStyle.State_MouseOver:
            painter.fillRect(rect, token("ROW_HOVER"))

        col = index.column()
        text = index.data(Qt.DisplayRole) or ""
        x = rect.x()
        deleted = bool(index.data(ROLE_DELETED))
        colour = QColor(styles.TEXT if col in self.primary_columns and not deleted else styles.TEXT_MUTED)

        if col == 0 and self.checkboxes:
            box = self.checkbox_rect(rect)
            painter.setRenderHint(QPainter.Antialiasing, False)
            if selected:
                painter.fillRect(box, token("ACCENT"))
                painter.setRenderHint(QPainter.Antialiasing, True)
                pen = QPen(token("ON_ACCENT"), max(1.5, 1.6 * factor()))
                painter.setPen(pen)
                b = QRectF(box)
                painter.drawPolyline([b.topLeft() + QPointF(b.width() * 0.22, b.height() * 0.52),
                                      b.topLeft() + QPointF(b.width() * 0.43, b.height() * 0.72),
                                      b.topLeft() + QPointF(b.width() * 0.78, b.height() * 0.30)])
            else:
                painter.fillRect(box, token("BASE"))
                painter.setPen(QPen(token("TEXT_MUTED"), 0))
                painter.drawRect(box.adjusted(0, 0, -1, -1))
            painter.setRenderHint(QPainter.Antialiasing, False)
            x += px(CHECKBOX + 10)

        if col == 0:
            deco = index.data(Qt.DecorationRole)
            if isinstance(deco, QIcon) and not deco.isNull():
                icon_px = px(self.icon_px)
                top = rect.y() + (rect.height() - icon_px) // 2
                deco.paint(painter, x + px(self.first_pad), top, icon_px, icon_px)
                x += px(self.icon_text_x)
            else:
                x += px(self.first_pad)
        elif col == self.dot_column:
            dot = index.data(ROLE_DOT)
            if dot:
                cy = rect.y() + rect.height() / 2.0
                d = 7 * factor()
                svg_renderer(dot).render(painter, QRectF(x, cy - d / 2, d, d))
                x += px(14)

        font = option.font
        if deleted and col == 0:
            font = QFont(font)
            font.setStrikeOut(True)
        painter.setFont(font)
        painter.setPen(QPen(colour))
        tag = ""
        if deleted and col == 0:
            tag = "Deleted"
            tag_w = option.fontMetrics.horizontalAdvance(tag) + px(16)
        available = max(0, rect.right() - x - px(8) - (tag_w + px(10) if tag else 0))
        metrics = QFontMetrics(font)
        elided = metrics.elidedText(str(text), Qt.ElideMiddle if col == 0 else Qt.ElideRight, available)
        painter.drawText(QRectF(x, rect.y(), available, rect.height()), Qt.AlignVCenter | Qt.AlignLeft, elided)
        if tag:
            tx = x + metrics.horizontalAdvance(elided) + px(10)
            th = px(20)
            chip = QRectF(tx, rect.y() + (rect.height() - th) / 2, tag_w, th)
            painter.fillRect(chip, token("CHIP_LOCKED_BG"))
            painter.setFont(option.font)
            painter.setPen(QPen(token("TEXT_MUTED")))
            painter.drawText(chip, Qt.AlignCenter, tag)
        painter.restore()


# ---------------------------------------------------------------------------
# Bottom-right progress pop-ups
# ---------------------------------------------------------------------------
class ProgressCard(QFrame):
    """320 x 108 card: header, title, 252 x 8 bar + percent, footer."""

    closeClicked = Signal()

    def __init__(self, kind: str, parent=None):
        super().__init__(parent)
        self.setObjectName("progressCard")
        self.setFixedSize(320, 108)
        apply_card_shadow(self)

        lay = QVBoxLayout(self)
        lay.setContentsMargins(13, 10, 15, 10)
        lay.setSpacing(0)

        top = QHBoxLayout()
        top.setSpacing(6)
        self.header = Label("", "cardHeader")
        top.addWidget(self.header)
        top.addStretch(1)
        if kind == "ingest":
            self.close_button = QToolButton()
            self.close_button.setObjectName("cardClose")
            self.close_button.setIcon(icon("close.svg"))
            self.close_button.setIconSize(QSize(16, 16))
            self.close_button.setFixedSize(16, 16)
            self.close_button.setCursor(Qt.PointingHandCursor)
            self.close_button.setToolTip("Hide (the work keeps running)")
            self.close_button.clicked.connect(self.closeClicked)
            top.addWidget(self.close_button)
        else:
            self.badge = Label("Mesh", "cardBadge")
            top.addWidget(self.badge)
        lay.addLayout(top)
        lay.addSpacing(6)

        self.title = Label("", "cardTitle")
        lay.addWidget(self.title)
        lay.addSpacing(6)

        bar_row = QHBoxLayout()
        bar_row.setSpacing(0)
        self.bar = QProgressBar()
        self.bar.setObjectName("ingestBar" if kind == "ingest" else "meshBar")
        self.bar.setTextVisible(False)
        self.bar.setRange(0, 1000)
        self.bar.setFixedSize(252, 8)
        bar_row.addWidget(self.bar, 0, Qt.AlignVCenter)
        bar_row.addStretch(1)
        self.percent = Label("0%", "cardPercent")
        self.percent.setAlignment(Qt.AlignRight | Qt.AlignVCenter)
        self.percent.setFixedWidth(34)
        bar_row.addWidget(self.percent)
        lay.addLayout(bar_row)
        lay.addSpacing(9)

        foot = QHBoxLayout()
        foot.setSpacing(6)
        self.foot_left = Label("", "cardFooter")
        self.foot_right = Label("", "cardFooter")
        self.foot_right.setAlignment(Qt.AlignRight | Qt.AlignVCenter)
        foot.addWidget(self.foot_left)
        foot.addStretch(1)
        foot.addWidget(self.foot_right)
        lay.addLayout(foot)
        lay.addStretch(1)

    def set_state(self, header: str, title: str, fraction, left: str = "", right: str = ""):
        self.header.setText(header)
        metrics = self.title.fontMetrics()
        self.title.setText(metrics.elidedText(title, Qt.ElideMiddle, px(290)))
        self.title.setToolTip(title)
        if fraction is None:            # unknown total: busy indicator
            self.bar.setRange(0, 0)
            self.percent.setText("")
        else:
            if self.bar.maximum() == 0:
                self.bar.setRange(0, 1000)
            fraction = max(0.0, min(1.0, fraction))
            self.bar.setValue(int(fraction * 1000))
            self.percent.setText(f"{int(fraction * 100)}%")
        self.foot_left.setText(left)
        self.foot_right.setText(right)


# ---------------------------------------------------------------------------
# Inputs and clickable tiles
# ---------------------------------------------------------------------------
class PasswordField(QFrame):
    """392 x 38 input with a 'Show' toggle, as in the unlock dialog."""

    returnPressed = Signal()

    def __init__(self, placeholder: str = "", secret: bool = True, parent=None):
        super().__init__(parent)
        self.setObjectName("fieldBox")
        self.setFixedHeight(38)
        lay = QHBoxLayout(self)
        lay.setContentsMargins(11, 0, 11, 0)
        lay.setSpacing(8)
        self.edit = QLineEdit()
        self.edit.setObjectName("fieldInput")
        self.edit.setPlaceholderText(placeholder)
        self.edit.returnPressed.connect(self.returnPressed)
        self.edit.installEventFilter(self)
        lay.addWidget(self.edit, 1)
        self.toggle = None
        if secret:
            self.edit.setEchoMode(QLineEdit.Password)
            self.toggle = QPushButton("Show")
            self.toggle.setObjectName("fieldShow")
            self.toggle.setCursor(Qt.PointingHandCursor)
            self.toggle.setFocusPolicy(Qt.NoFocus)
            self.toggle.setFixedWidth(40)
            self.toggle.clicked.connect(self._flip)
            lay.addWidget(self.toggle)

    def _flip(self):
        hidden = self.edit.echoMode() == QLineEdit.Password
        self.edit.setEchoMode(QLineEdit.Normal if hidden else QLineEdit.Password)
        self.toggle.setText("Hide" if hidden else "Show")

    def eventFilter(self, obj, event):
        if obj is self.edit and event.type() in (QEvent.FocusIn, QEvent.FocusOut):
            self.setProperty("focused", event.type() == QEvent.FocusIn)
            repolish(self)
        return super().eventFilter(obj, event)

    def text(self) -> str:
        return self.edit.text()

    def setText(self, value: str):
        self.edit.setText(value)

    def clear(self):
        self.edit.clear()

    def setFocus(self):
        self.edit.setFocus()


class ClickableFrame(QFrame):
    clicked = Signal()
    doubleClicked = Signal()

    def __init__(self, parent=None):
        super().__init__(parent)
        self.setCursor(Qt.PointingHandCursor)
        self.setFocusPolicy(Qt.StrongFocus)

    def mouseReleaseEvent(self, event):
        if event.button() == Qt.LeftButton and self.rect().contains(event.position().toPoint()):
            self.clicked.emit()
        super().mouseReleaseEvent(event)

    def mouseDoubleClickEvent(self, event):
        if event.button() == Qt.LeftButton:
            self.doubleClicked.emit()
        super().mouseDoubleClickEvent(event)

    def keyPressEvent(self, event):
        if event.key() in (Qt.Key_Return, Qt.Key_Enter, Qt.Key_Space):
            self.clicked.emit()
            return
        super().keyPressEvent(event)


def small_button(text: str, object_name: str = "smallButton") -> QPushButton:
    button = QPushButton(text)
    button.setObjectName(object_name)
    button.setCursor(Qt.PointingHandCursor)
    return button


def icon_button(icon_name: str, tooltip: str, danger: bool = False) -> QToolButton:
    button = QToolButton()
    button.setObjectName("iconButtonDanger" if danger else "iconButton")
    button.setIcon(icon(icon_name))
    button.setIconSize(QSize(16, 16))
    button.setToolTip(tooltip)
    button.setCursor(Qt.PointingHandCursor)
    return button


def expanding(widget: QWidget) -> QWidget:
    widget.setSizePolicy(QSizePolicy.Expanding, QSizePolicy.Preferred)
    return widget


__all__ = [
    "ROLE_HEADER", "ROLE_DELETED", "CHECKBOX", "asset", "icon", "svg_renderer", "svg_bytes", "qcolor", "token", "theme_changed", "apply_card_shadow", "repolish", "SvgIcon", "Label",
    "hline", "VSep", "RibbonButton", "RibbonGroup", "RowDelegate", "ROLE_DOT", "ROLE_PAYLOAD",
    "ProgressCard", "PasswordField", "ClickableFrame", "small_button", "icon_button", "expanding",
]
