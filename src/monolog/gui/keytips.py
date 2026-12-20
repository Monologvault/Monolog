"""Office-style key tips: tap Alt to show a letter on each tab and ribbon button,
then press that letter to use it.

Alt (pressed and released on its own)  show the first level (tabs, or the Home page's buttons)
a letter                                use that item; a tab opens the next level (its ribbon)
Esc                                     go back one level, or hide the tips
Alt again, a click, or leaving the window  hide the tips

The window supplies the targets through keytip_targets(level), which returns a
list of (letter, widget, action, next_level), optionally followed by a QRect in
the widget's coordinates: the badge then sits at that rect's left edge, centred
on its height (used for vault tiles and list rows). Disabled or hidden widgets
are skipped. Badges are sized for the current zoom. Nothing here touches the vault: every action is the same signal a
mouse click would send.
"""
from PySide6.QtCore import QEvent, QObject, QPoint, Qt
from PySide6.QtWidgets import QApplication, QLabel

from monolog.gui import styles
from monolog.gui.zoom import px


class KeyTips(QObject):
    def __init__(self, window):
        super().__init__(window)
        self.window = window
        self.level = None                 # None while hidden
        self.badges = []
        self._targets = []
        self._alt_alone = False
        QApplication.instance().installEventFilter(self)

    # -- showing and hiding ----------------------------------------------------
    @property
    def active(self) -> bool:
        return self.level is not None

    def show_level(self, level: str):
        self.hide()
        targets = [t for t in self.window.keytip_targets(level)
                   if t[1] is not None and t[1].isVisible() and t[1].isEnabled()]
        if not targets:
            return
        self.level = level
        self._targets = targets
        for target in targets:
            letter, widget = target[0], target[1]
            badge = QLabel(letter, self.window)
            badge.setObjectName("keyTip")
            badge.setAlignment(Qt.AlignCenter)
            badge.setAttribute(Qt.WA_TransparentForMouseEvents)
            badge.setStyleSheet(
                f"QLabel#keyTip {{ background: {styles.KEYTIP_BG}; color: {styles.KEYTIP_TEXT}; border-radius: {px(3)}px;"
                f" font-size: {px(11)}px; font-weight: 600; padding: {px(1)}px {px(5)}px; }}")
            badge.adjustSize()
            if len(target) > 4 and target[4] is not None:
                rect = target[4]
                anchor = widget.mapTo(self.window, QPoint(rect.left(), rect.top() + rect.height() // 2))
                x, y = anchor.x(), anchor.y() - badge.height() // 2
            elif widget.height() >= px(56):
                # A large ribbon button: on the icon's lower-right corner, clear of its label.
                anchor = widget.mapTo(self.window, QPoint(widget.width() // 2 + px(4), px(20)))
                x, y = anchor.x(), anchor.y()
            else:
                # Tabs and small buttons: bottom centre, like Office.
                anchor = widget.mapTo(self.window, QPoint(widget.width() // 2, widget.height()))
                x = anchor.x() - badge.width() // 2
                y = anchor.y() - badge.height() + px(4)
            badge.move(max(0, x), max(0, y))
            badge.show()
            badge.raise_()
            self.badges.append(badge)

    def hide(self):
        for badge in self.badges:
            badge.deleteLater()
        self.badges = []
        self._targets = []
        self.level = None

    # -- keyboard ----------------------------------------------------------------
    def _usable(self) -> bool:
        app = QApplication.instance()
        return (self.window.isActiveWindow() and app.activeModalWidget() is None
                and app.activePopupWidget() is None)

    def eventFilter(self, obj, event):
        kind = event.type()
        # Each key event reaches the top-level window first: handle it there only,
        # so it is not seen again as it propagates through the widgets.
        if kind in (QEvent.KeyPress, QEvent.KeyRelease) and not obj.isWindowType():
            return False
        if kind == QEvent.KeyPress:
            return self._key_press(event)
        if kind == QEvent.KeyRelease:
            return self._key_release(event)
        if self.active and (kind in (QEvent.MouseButtonPress, QEvent.WindowDeactivate,
                                     QEvent.ApplicationStateChange)
                            or (kind == QEvent.Resize and obj is self.window)):
            self.hide()      # (the badges get Resize events of their own as they appear)
        return False

    def _key_press(self, event) -> bool:
        key = event.key()
        if key == Qt.Key_Alt and not event.isAutoRepeat():
            self._alt_alone = event.modifiers() in (Qt.AltModifier, Qt.NoModifier)
            return False
        self._alt_alone = False
        if not self.active:
            return False
        if not self._usable():
            self.hide()
            return False
        if key == Qt.Key_Escape:
            parent = self.window.keytip_parent(self.level)
            if parent:
                self.show_level(parent)
            else:
                self.hide()
            return True
        text = event.text().upper()
        for letter, _widget, action, next_level, *_anchor in self._targets:
            if text and letter == text:
                self.hide()
                action()
                if next_level:
                    self.show_level(next_level)
                return True
        return True           # while the tips are up, other keys do nothing

    def _key_release(self, event) -> bool:
        if event.key() != Qt.Key_Alt or event.isAutoRepeat():
            return False
        alone, self._alt_alone = self._alt_alone, False
        if not alone or not self._usable():
            return False
        if self.active:
            self.hide()
        else:
            self.show_level(self.window.keytip_root())
        return True
