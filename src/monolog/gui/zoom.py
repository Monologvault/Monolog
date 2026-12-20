"""Zoom for the whole app: Ctrl + / Ctrl - / Ctrl 0, and Ctrl + mouse wheel.

Zoom works like zooming a page: text, boxes, icons, gaps and column widths
all grow together. Every size the GUI sets in code is a design size at 100 %:
fixed, minimum and maximum sizes, layout margins, spacing and spacers, icon
sizes, column widths, shadow offsets, and every px value in the stylesheet.
The first time Zoom sees a widget it records those sizes, then it sets each
one to design size x factor. When the zoom changes it goes over every widget
again, from the recorded design sizes, so nothing drifts.

Widgets are picked up as Qt polishes and shows them, so a dialog, tile or row
created later comes out at the current zoom as well.

Rules for GUI code:
- Set sizes in design pixels, as before (setFixedSize(360, 120)). Never pass
  px() to a widget size: Zoom would scale it a second time.
- Use px() / factor() only where code draws or measures by hand: painting,
  pixmaps, elided text.
- A widget that needs more (re-rendering a pixmap, re-eliding text) can
  define apply_zoom(factor); Zoom calls it after each change.
- After changing design sizes of widgets already on screen, call refit().
Top-level windows keep their own minimum sizes; their layouts size them.
A table's stretching column (Name) is kept at least 160 px wide (x zoom) by
narrowing its other columns, so zooming in never squeezes it to nothing.
"""
import re

from PySide6.QtCore import QEvent, QObject, QSize, Qt, QTimer
from PySide6.QtWidgets import (
    QAbstractButton, QAbstractItemView, QApplication, QGraphicsDropShadowEffect,
    QGridLayout, QHeaderView, QWidget,
)

QWIDGETSIZE_MAX = 16777215
_RECORD = "_monolog_zoom"         # dynamic property holding a widget's or layout's design sizes
_PX = re.compile(r"(\d+(?:\.\d+)?)px")

_factor = 1.0
_engine = None


def factor() -> float:
    return _factor


def _scale(n, f: float) -> int:
    """n design pixels at zoom f. Never turns a non-zero size into 0 (a 1 px
    border stays 1 px at 80 %), and leaves 'no limit' and 'unset' alone."""
    if n <= 0 or n >= QWIDGETSIZE_MAX:
        return n
    return max(1, int(n * f + 0.5))


def px(n) -> int:
    """A design size at the current zoom, for code that paints or measures."""
    return _scale(n, _factor)


def scale_css(css: str, f: float = None) -> str:
    """The stylesheet with every px value at zoom f."""
    f = _factor if f is None else f
    return _PX.sub(lambda m: f"{_scale(float(m.group(1)), f)}px", css)


class Zoom(QObject):
    def __init__(self, app: QApplication, stylesheet: str, font_px: int):
        super().__init__(app)
        self.app = app
        self.stylesheet = stylesheet
        self.font_px = font_px
        self._headers = []                    # headers waiting for _keep_stretch_visible
        self._apply_app_style()
        app.installEventFilter(self)

    def eventFilter(self, obj, event):
        kind = event.type()
        if kind in (QEvent.Polish, QEvent.Show) and isinstance(obj, QWidget):
            self.fit(obj)
        if kind in (QEvent.Resize, QEvent.Show) and isinstance(obj, QHeaderView):
            self._later(obj)
        return False

    # -- the whole app -----------------------------------------------------------
    def set_factor(self, f: float):
        global _factor
        if f == _factor:
            return
        _factor = f
        self._apply_app_style()
        widgets = self.app.allWidgets()
        for w in widgets:
            self.fit(w)
        for w in widgets:
            if isinstance(w, QAbstractItemView):
                w.doItemsLayout()             # row heights come from the delegate
                w.viewport().update()
            elif isinstance(w, QHeaderView):
                self._later(w)

    def set_stylesheet(self, stylesheet: str):
        """Swap the app stylesheet (a theme change), keeping the zoom."""
        if stylesheet == self.stylesheet:
            return
        self.stylesheet = stylesheet
        self._apply_app_style()

    def _apply_app_style(self):
        font = self.app.font()
        font.setPixelSize(px(self.font_px))
        self.app.setFont(font)
        self.app.setStyleSheet(scale_css(self.stylesheet))

    # -- one widget ----------------------------------------------------------------
    def fit(self, w: QWidget):
        try:
            rec = w.property(_RECORD) or {}
        except RuntimeError:                  # already deleted on the C++ side
            return
        f = _factor
        # Qt sizes its own helper widgets (qt_scrollarea_hcontainer and so on)
        # from the scaled stylesheet: leave them to Qt.
        if not w.isWindow() and not w.objectName().startswith("qt_"):
            self._fit_size(w, rec, f)
        if isinstance(w, (QAbstractButton, QAbstractItemView)):
            self._fit_icon(w, rec, f)
        if isinstance(w, QHeaderView):
            self._fit_header(w, rec, f)
        effect = w.graphicsEffect()
        if isinstance(effect, QGraphicsDropShadowEffect):
            self._fit_shadow(effect, rec, f)
        layout = w.layout()
        if layout is not None:
            self._fit_layout(layout, f)
        hook = getattr(w, "apply_zoom", None)
        if callable(hook) and rec.get("hook") != f:
            rec["hook"] = f
            hook(f)
        w.setProperty(_RECORD, rec)

    @staticmethod
    def _track(rec: dict, key: str, current: tuple) -> tuple:
        """The design value for key. If the widget's value is not the one Zoom
        last set, GUI code has set a new design value since: adopt it."""
        if rec.get(key + ":set") != current:
            rec[key] = current
        return rec[key]

    # Qt marks each min/max dimension that comes from a stylesheet rule
    # (min-height: 34px). Those are scaled with the stylesheet, so leave them.
    _CSS_SIZE = ("_q_stylesheet_minw", "_q_stylesheet_minh", "_q_stylesheet_maxw", "_q_stylesheet_maxh")
    _SETTERS = ("setMinimumWidth", "setMinimumHeight", "setMaximumWidth", "setMaximumHeight")

    def _fit_size(self, w, rec, f):
        current = [w.minimumWidth(), w.minimumHeight(), w.maximumWidth(), w.maximumHeight()]
        base = rec.get("size") or list(current)
        last = rec.get("size:set") or [None] * 4
        for i in range(4):
            if w.property(self._CSS_SIZE[i]):
                base[i], last[i] = current[i], None      # the stylesheet's; picked up again if the rule goes
                continue
            if last[i] != current[i]:
                base[i] = current[i]                     # new design value from GUI code (or first sight)
            want = _scale(base[i], f)
            if want != current[i]:
                getattr(w, self._SETTERS[i])(want)
            last[i] = want
        rec["size"], rec["size:set"] = base, last

    def _fit_icon(self, w, rec, f):
        size = w.iconSize()
        current = (size.width(), size.height())
        base = self._track(rec, "icon", current)
        want = (_scale(base[0], f), _scale(base[1], f))
        if want != current:
            w.setIconSize(QSize(*want))
        rec["icon:set"] = want

    @staticmethod
    def _fit_header(w, rec, f):
        # Columns can be resized by hand, so scale by the change in zoom
        # rather than from a recorded width.
        last = rec.get("header", 1.0)
        if last == f:
            return
        if "header_min" not in rec:
            rec["header_min"] = w.minimumSectionSize()        # design px, seen at 100 %
        w.setMinimumSectionSize(_scale(rec["header_min"], f))   # a column never shrinks below its label
        for i in range(w.count()):
            if not w.isSectionHidden(i) and w.sectionResizeMode(i) == QHeaderView.Interactive:
                w.resizeSection(i, max(1, int(w.sectionSize(i) * f / last + 0.5)))
        rec["header"] = f

    # -- the stretching column ----------------------------------------------------------
    def _later(self, header):
        # After the header has handled its own resize, when its sizes are current.
        if not any(h is header for h in self._headers):
            if not self._headers:
                QTimer.singleShot(0, self._run_headers)
            self._headers.append(header)

    def _run_headers(self):
        headers, self._headers = self._headers, []
        for header in headers:
            try:
                if header.isVisible():
                    self._keep_stretch_visible(header)
            except RuntimeError:              # deleted meanwhile
                pass

    @staticmethod
    def _keep_stretch_visible(header):
        shown = [i for i in range(header.count()) if not header.isSectionHidden(i)]
        stretch = [i for i in shown if header.sectionResizeMode(i) == QHeaderView.Stretch]
        others = [i for i in shown if header.sectionResizeMode(i) == QHeaderView.Interactive]
        width = header.viewport().width()
        if not stretch or not others or width <= 0:
            return
        # From the header's width, not the stretch column's: once the others
        # overflow, Qt pins the stretch column at the minimum section size.
        total = sum(header.sectionSize(i) for i in others)
        fixed = sum(header.sectionSize(i) for i in shown if i not in stretch and i not in others)
        need = total + fixed + px(160) * len(stretch) - width
        if need <= 0 or total <= 0:
            return
        k = max(0.0, (total - need) / total)
        metrics = header.fontMetrics()
        model = header.model()
        for i in others:
            # Never narrower than the column's own label: if they still do not
            # fit, the table scrolls sideways rather than cutting the labels.
            label = str(model.headerData(i, Qt.Horizontal) or "") if model is not None else ""
            floor = max(header.minimumSectionSize(), metrics.horizontalAdvance(label) + px(24))
            header.resizeSection(i, max(floor, int(header.sectionSize(i) * k)))

    def _fit_shadow(self, effect, rec, f):
        current = (effect.xOffset(), effect.yOffset())
        base = self._track(rec, "shadow", current)
        want = (base[0] * f, base[1] * f)
        if want != current:
            effect.setOffset(*want)
        rec["shadow:set"] = want

    def _fit_layout(self, layout, f):
        rec = layout.property(_RECORD) or {}
        changed = False

        m = layout.contentsMargins()
        current = (m.left(), m.top(), m.right(), m.bottom())
        base = self._track(rec, "margins", current)
        want = tuple(_scale(v, f) for v in base)
        if want != current:
            layout.setContentsMargins(*want)
            changed = True
        rec["margins:set"] = want

        if isinstance(layout, QGridLayout):
            current = (layout.horizontalSpacing(), layout.verticalSpacing())
            base = self._track(rec, "spacing", current)
            want = tuple(_scale(v, f) for v in base)
            if want != current:
                if want[0] >= 0:
                    layout.setHorizontalSpacing(want[0])
                if want[1] >= 0:
                    layout.setVerticalSpacing(want[1])
                changed = True
        else:
            current = (layout.spacing(),)
            base = self._track(rec, "spacing", current)
            want = (_scale(base[0], f),)
            if want != current and want[0] >= 0:
                layout.setSpacing(want[0])
                changed = True
        rec["spacing:set"] = want

        # Spacers from addSpacing(), as {index: [design size, size set]}. Only
        # plain numbers are kept: a spacer object in the record would be read
        # back after Qt freed it (layouts rebuilt on refresh) and crash.
        known = rec.get("spacers", {})
        spacers = {}
        for i in range(layout.count()):
            item = layout.itemAt(i)
            spacer = item.spacerItem()
            if spacer is not None:
                hint = spacer.sizeHint()
                current = (hint.width(), hint.height())
                entry = known.get(str(i))
                if entry is None or tuple(entry[1]) != current:
                    entry = [current, current]
                design = tuple(entry[0])
                want = (_scale(design[0], f), _scale(design[1], f))
                if want != current:
                    policy = spacer.sizePolicy()
                    spacer.changeSize(want[0], want[1], policy.horizontalPolicy(), policy.verticalPolicy())
                    changed = True
                spacers[str(i)] = [design, want]
            elif item.layout() is not None:
                self._fit_layout(item.layout(), f)
        rec["spacers"] = spacers

        layout.setProperty(_RECORD, rec)
        if changed:
            layout.invalidate()


def install(app: QApplication, stylesheet: str, font_px: int) -> Zoom:
    """Called once at start-up, in place of app.setStyleSheet()."""
    global _engine
    _engine = Zoom(app, stylesheet, font_px)
    return _engine


def set_factor(f: float):
    if _engine is not None:
        _engine.set_factor(f)


def set_stylesheet(stylesheet: str):
    """The app stylesheet at design sizes, as passed to install()."""
    if _engine is not None:
        _engine.set_stylesheet(stylesheet)


def set_fixed(widget: QWidget, width: int = None, height: int = None):
    """setFixedWidth / setFixedHeight with a design size, for a widget that may
    already be on screen: the new size is recorded as the design size and
    shown at the current zoom straight away."""
    if width is not None:
        widget.setFixedWidth(width)
    if height is not None:
        widget.setFixedHeight(height)
    if _engine is None:
        return
    rec = widget.property(_RECORD) or {}
    last = rec.get("size:set") or [None] * 4
    dims = ((0, 2) if width is not None else ()) + ((1, 3) if height is not None else ())
    for i in dims:
        last[i] = None                    # adopt what was just set as the design value
    rec["size:set"] = last
    widget.setProperty(_RECORD, rec)
    _engine.fit(widget)


def forget_spacers(layout):
    """Call before taking the items out of a layout to rebuild it (Customize
    Ribbon): Zoom's record holds the layout's spacers, which Qt frees once
    they are taken out. Spacers added afterwards are recorded afresh, at the
    design size they are given."""
    rec = layout.property(_RECORD)
    if rec and "spacers" in rec:
        rec.pop("spacers")
        layout.setProperty(_RECORD, rec)


def refit(widget: QWidget):
    """Re-apply the zoom to widget and everything inside it. Call it after GUI
    code changes design sizes of widgets that are already on screen (a ribbon
    switching to icons only, a pane narrowing): Zoom otherwise sees the change
    only at the next Show or zoom change."""
    if _engine is None:
        return
    _engine.fit(widget)
    for child in widget.findChildren(QWidget):
        _engine.fit(child)


__all__ = ["factor", "px", "scale_css", "install", "set_factor", "set_stylesheet", "set_fixed", "forget_spacers", "refit", "Zoom"]
