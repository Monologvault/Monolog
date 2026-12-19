"""Reusable widgets for the desktop app (icons, ribbon parts, row painters,
progress pop-ups, password fields). Geometry follows the Figma frames."""
import os
from functools import lru_cache

from PySide6.QtCore import QEvent, QRectF, QSize, Qt, Signal
from PySide6.QtGui import QColor, QIcon, QPainter, QPen
from PySide6.QtSvg import QSvgRenderer
from PySide6.QtSvgWidgets import QSvgWidget
from PySide6.QtWidgets import (
    QFrame, QGraphicsDropShadowEffect, QHBoxLayout, QLabel, QLineEdit,
    QProgressBar, QPushButton, QSizePolicy, QStyle, QStyledItemDelegate,
    QToolButton, QVBoxLayout, QWidget,
)

from monolog.gui import styles
from monolog.gui.zoom import factor, px, set_fixed

ASSETS = os.path.join(os.path.dirname(os.path.abspath(__file__)), "assets")


def asset(name: str) -> str:
    path = os.path.join(ASSETS, name)
    if not os.path.exists(path):
        raise FileNotFoundError(f"GUI asset missing: {path}")
    return path


@lru_cache(maxsize=None)
def icon(name: str) -> QIcon:
    return QIcon(asset(name))


@lru_cache(maxsize=None)
def svg_renderer(name: str) -> QSvgRenderer:
    renderer = QSvgRenderer(asset(name))
    if not renderer.isValid():
        raise ValueError(f"Invalid SVG asset: {name}")
    return renderer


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
    """An SVG at its own root width/height (never stretched)."""

    def __init__(self, name: str, parent=None):
        super().__init__(asset(name), parent)
        size = self.renderer().defaultSize()
        self.setFixedSize(size)
        self.setAttribute(Qt.WA_TranslucentBackground)
        self.setStyleSheet("background: transparent;")


class Label(QLabel):
    def __init__(self, text: str = "", object_name: str = "", parent=None, wrap: bool = False):
        super().__init__(text, parent)
        if object_name:
            self.setObjectName(object_name)
        self.setWordWrap(wrap)
        self.setTextInteractionFlags(Qt.NoTextInteraction)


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
        outer.addStretch(1)
        self.caption = Label(caption, "groupCaption")
        self.caption.setAlignment(Qt.AlignHCenter | Qt.AlignTop)
        self.caption.setFixedHeight(15)
        outer.addWidget(self.caption)
        if caption:
            self.setToolTip(caption)       # still says what the group is when the caption is hidden


# ---------------------------------------------------------------------------
# Row painting (file list, trusted devices)
# ---------------------------------------------------------------------------
ROLE_DOT = Qt.UserRole + 1      # dot SVG name for the status column
ROLE_PAYLOAD = Qt.UserRole + 2  # dict describing the row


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
        self.selected = QColor(43, 111, 208, 31)
        self.hover = QColor("#f6f8fb")

    def sizeHint(self, option, index):
        return QSize(super().sizeHint(option, index).width(), px(self.row_height))

    def paint(self, painter: QPainter, option, index):
        painter.save()
        rect = option.rect
        if option.state & QStyle.State_Selected:
            painter.fillRect(rect, self.selected)
        elif option.state & QStyle.State_MouseOver:
            painter.fillRect(rect, self.hover)

        col = index.column()
        text = index.data(Qt.DisplayRole) or ""
        x = rect.x()
        colour = QColor(styles.TEXT if col in self.primary_columns else styles.TEXT_MUTED)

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

        painter.setFont(option.font)
        painter.setPen(QPen(colour))
        available = max(0, rect.right() - x - px(8))
        elided = option.fontMetrics.elidedText(str(text), Qt.ElideMiddle if col == 0 else Qt.ElideRight, available)
        painter.drawText(QRectF(x, rect.y(), available, rect.height()), Qt.AlignVCenter | Qt.AlignLeft, elided)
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
    "asset", "icon", "svg_renderer", "apply_card_shadow", "repolish", "SvgIcon", "Label",
    "hline", "VSep", "RibbonButton", "RibbonGroup", "RowDelegate", "ROLE_DOT", "ROLE_PAYLOAD",
    "ProgressCard", "PasswordField", "ClickableFrame", "small_button", "icon_button", "expanding",
]
