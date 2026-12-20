"""Colour themes: a mode (White, Dark or System) and a colour (Default or one
of five fixed pastels). Users pick from this list; they never pick arbitrary
colours.

palette(mode, colour) returns every colour token styles.py needs. Text on
any coloured surface is black or white, whichever has the higher contrast
(as Chrome does with its colour themes), and every text / background pair
is checked against WCAG AA (4.5:1) by tests/test_theme.py. Colours that
mean something (danger red, the countdown, the sync dots) keep their
meaning in every theme; only their tone changes in dark mode.

apply(mode, colour) re-styles the running app: the stylesheet (through
zoom, so the zoom level is kept), the SVG icons (recoloured as they paint,
see widgets.ThemedIconEngine) and anything that paints by hand reads the
module-level tokens in styles.py at paint time.
"""
from PySide6.QtCore import QObject, Qt, Signal
from PySide6.QtGui import QGuiApplication

MODES = (("light", "White"), ("dark", "Dark"), ("system", "System"))

# key -> (label, pastel, accent). The pastel tints the chrome; the accent is
# for selected tabs, primary buttons, focus rings and links. In dark mode the
# pastel itself is the accent.
COLOURS = {
    "default": ("Default", None, None),
    "rose": ("Rose", "#f7cad0", "#c2566b"),
    "butter": ("Butter", "#fbe7a1", "#b8860b"),
    "mint": ("Mint", "#bfe6cf", "#2e8b57"),
    "sky": ("Sky", "#bfddf5", "#2f6fb0"),
    "lavender": ("Lavender", "#d9ccf2", "#7a5cc2"),
}

DEFAULT_MODE = "light"
DEFAULT_COLOUR = "default"

BLACK_TEXT = "#1f2430"
WHITE_TEXT = "#ffffff"
SOFT_WHITE_TEXT = "#e6e9ee"      # main text in dark mode: pure white glares on dark grey
AA = 4.5                         # WCAG AA, normal text
NON_TEXT = 3.0                   # WCAG AA, borders, focus rings and icons

# Today's look, exactly. Every other palette is derived from a pastel.
_LIGHT = {
    "TEXT": BLACK_TEXT, "TEXT_MUTED": "#5d6678", "TEXT_DISABLED": "#a3aab8",
    "CHROME": "#f0f2f5", "SURFACE": "#f6f7f9", "BASE": "#ffffff", "TABSTRIP": "#ffffff",
    "WELCOME": "#ffffff", "BORDER": "#dfe3ea", "BORDER_CONTROL": "#cfd5df",
    "DIVIDER_SOFT": "#eef0f4", "MENU_SEP": "#e3e7ee", "MENU_HOVER": "#eef1f6", "HOVER": "#eceff4",
    "ROW_HOVER": "#f6f8fb", "ACCENT": "#2b6fd0", "ACCENT_HOVER": "#255fb3",
    "ACCENT_DISABLED": "#9dbbe6", "FILE_TAB": "#4a505c", "FILE_TAB_HOVER": "#3e434d",
    "TOGGLE_ON": "#e4e8ef", "CHIP_LOCKED_BG": "#e4e8ef", "CHIP_UNLOCKED_BG": "#d4e8da",
    "CHIP_UNLOCKED_TEXT": "#2f6b45", "DANGER": "#a8433f", "DANGER_HOVER": "#933936",
    "DANGER_BG": "#fdecec", "DANGER_BG_HOVER": "#fbdede", "DANGER_BORDER": "#e3b5b2",
    "COUNTDOWN_TEXT": "#c62828", "COUNTDOWN_FILL": ("#c62828", 0.10), "DASHED": "#b8bfcc",
    "THUMB_BG": "#d5dae3", "SCRIM": ("#000000", 0.35), "PROGRESS_TRACK": "#e3e7ee",
    "PROGRESS_MESH": "#34c77b",
}

_DARK = {
    "TEXT": SOFT_WHITE_TEXT, "TEXT_MUTED": "#a4abb8", "TEXT_DISABLED": "#6b717c",
    "CHROME": "#2b2f35", "SURFACE": "#25282d", "BASE": "#1c1e22", "TABSTRIP": "#1c1e22",
    "WELCOME": "#1c1e22", "BORDER": "#3a3f47", "BORDER_CONTROL": "#4b515b",
    "DIVIDER_SOFT": "#2c2f35", "MENU_SEP": "#383c44", "MENU_HOVER": "#30343a", "HOVER": "#31353c",
    "ROW_HOVER": "#24272c", "ACCENT": "#6ea2ee", "ACCENT_HOVER": "#8bb5f2",
    "ACCENT_DISABLED": "#3b5278", "FILE_TAB": "#4a505c", "FILE_TAB_HOVER": "#565d6a",
    "TOGGLE_ON": "#3a3f48", "CHIP_LOCKED_BG": "#3a3f48", "CHIP_UNLOCKED_BG": "#1f3a2a",
    "CHIP_UNLOCKED_TEXT": "#8fd3a6", "DANGER": "#ec7a73", "DANGER_HOVER": "#f2948e",
    "DANGER_BG": "#3a2526", "DANGER_BG_HOVER": "#4a2c2d", "DANGER_BORDER": "#7a3f3c",
    "COUNTDOWN_TEXT": "#ff8a80", "COUNTDOWN_FILL": ("#ff8a80", 0.12), "DASHED": "#5a606b",
    "THUMB_BG": "#33373e", "SCRIM": ("#000000", 0.55), "PROGRESS_TRACK": "#383c44",
    "PROGRESS_MESH": "#34c77b",
}


# ---- colour arithmetic -----------------------------------------------------------
def _rgb(colour: str) -> tuple:
    c = colour.lstrip("#")
    return tuple(int(c[i:i + 2], 16) for i in (0, 2, 4))


def _hex(rgb) -> str:
    return "#" + "".join(f"{max(0, min(255, round(v))):02x}" for v in rgb)


def mix(a: str, b: str, t: float) -> str:
    """t of colour a over 1 - t of colour b."""
    return _hex(x * t + y * (1 - t) for x, y in zip(_rgb(a), _rgb(b)))


def luminance(colour: str) -> float:
    def channel(v):
        v /= 255
        return v / 12.92 if v <= 0.03928 else ((v + 0.055) / 1.055) ** 2.4
    r, g, b = (channel(v) for v in _rgb(colour))
    return 0.2126 * r + 0.7152 * g + 0.0722 * b


def contrast(a: str, b: str) -> float:
    la, lb = sorted((luminance(a), luminance(b)), reverse=True)
    return (la + 0.05) / (lb + 0.05)


def on(background: str, light: str = WHITE_TEXT, dark: str = BLACK_TEXT) -> str:
    """Black or white text, whichever reads better on background."""
    return light if contrast(light, background) >= contrast(dark, background) else dark


def ensure(fg: str, backgrounds, ratio: float, toward: str) -> str:
    """fg, moved toward black or white just far enough to reach ratio on
    every background. Unchanged if it already does."""
    for step in range(41):
        c = mix(toward, fg, step / 40)
        if all(contrast(c, bg) >= ratio for bg in backgrounds):
            return c
    return toward


def composite(fill, over: str) -> str:
    """A translucent (colour, alpha) fill as seen over an opaque colour."""
    colour, alpha = fill
    return mix(colour, over, alpha)


def rgba(fill) -> str:
    r, g, b = _rgb(fill[0])
    return f"rgba({r}, {g}, {b}, {fill[1]:.2f})"


# ---- palettes ----------------------------------------------------------------------
def _tinted_light(pastel: str, accent: str) -> dict:
    p = dict(_LIGHT)
    white = "#ffffff"
    p.update({
        "CHROME": mix(pastel, white, 0.75),
        "TABSTRIP": mix(pastel, white, 0.75),
        "SURFACE": mix(pastel, white, 0.30),
        "WELCOME": mix(pastel, white, 0.22),
        "HOVER": mix(pastel, white, 0.55),
        "MENU_HOVER": mix(pastel, white, 0.40),
        "ROW_HOVER": mix(pastel, white, 0.18),
        "TOGGLE_ON": mix(pastel, white, 0.85),
        "CHIP_LOCKED_BG": mix(pastel, "#e4e8ef", 0.60),
        "BORDER": mix(accent, "#dfe3ea", 0.15),
        "BORDER_CONTROL": mix(accent, "#cfd5df", 0.18),
        "DIVIDER_SOFT": mix(accent, "#eef0f4", 0.08),
        "MENU_SEP": mix(accent, "#e3e7ee", 0.10),
        "PROGRESS_TRACK": mix(accent, "#e3e7ee", 0.10),
        "DASHED": mix(accent, "#b8bfcc", 0.20),
        "THUMB_BG": mix(pastel, "#d5dae3", 0.40),
        "ACCENT": accent,
        "FILE_TAB": accent,
    })
    return p


def _tinted_dark(pastel: str) -> dict:
    p = dict(_DARK)
    for key, weight in (("BASE", 0.04), ("TABSTRIP", 0.08), ("WELCOME", 0.07), ("SURFACE", 0.07),
                        ("CHROME", 0.10), ("ROW_HOVER", 0.07), ("HOVER", 0.10), ("MENU_HOVER", 0.09),
                        ("TOGGLE_ON", 0.11), ("CHIP_LOCKED_BG", 0.10), ("BORDER", 0.12),
                        ("BORDER_CONTROL", 0.14), ("DIVIDER_SOFT", 0.07), ("MENU_SEP", 0.09),
                        ("PROGRESS_TRACK", 0.09), ("DASHED", 0.20), ("THUMB_BG", 0.10)):
        p[key] = mix(pastel, _DARK[key], weight)
    p["ACCENT"] = pastel
    p["FILE_TAB"] = pastel
    return p


def resolve_mode(mode: str) -> str:
    """'light' or 'dark'. System follows the OS colour scheme."""
    if mode == "system":
        app = QGuiApplication.instance()
        if app is not None and app.styleHints().colorScheme() == Qt.ColorScheme.Dark:
            return "dark"
        return "light"
    return "dark" if mode == "dark" else "light"


def palette(mode: str, colour: str) -> dict:
    """Every colour token for a mode ('light' / 'dark', already resolved) and
    a colour key. Unknown values fall back to the defaults."""
    dark = mode == "dark"
    _, pastel, accent = COLOURS.get(colour, COLOURS[DEFAULT_COLOUR])
    if pastel is None:
        p = dict(_DARK if dark else _LIGHT)
    else:
        p = _tinted_dark(pastel) if dark else _tinted_light(pastel, accent)

    toward = "#ffffff" if dark else "#000000"
    surfaces = [p[k] for k in ("BASE", "SURFACE", "CHROME", "TABSTRIP", "WELCOME",
                               "MENU_HOVER", "HOVER", "ROW_HOVER", "TOGGLE_ON")]
    # Main text: black or white against the chrome; then pushed further if
    # any surface needs it.
    p["TEXT"] = ensure(on(p["CHROME"], light=SOFT_WHITE_TEXT), surfaces, AA, toward)
    p["TEXT_MUTED"] = ensure(p["TEXT_MUTED"], surfaces + [p["CHIP_LOCKED_BG"]], AA, toward)
    # Accent as a fill (buttons, the File tab) and as a ring or icon on the surfaces.
    p["ACCENT"] = ensure(p["ACCENT"], [p["BASE"], p["SURFACE"], p["CHROME"]], NON_TEXT, toward)
    p["ACCENT_TEXT"] = ensure(p["ACCENT"], [p["BASE"], p["SURFACE"]], AA, toward)
    if pastel is not None:
        away = "#ffffff" if dark else "#000000"
        p["ACCENT_HOVER"] = mix(away, p["ACCENT"], 0.15) if not dark else mix("#ffffff", p["ACCENT"], 0.25)
        p["ACCENT_DISABLED"] = mix(p["ACCENT"], p["BASE"], 0.45)
        p["FILE_TAB"] = p["ACCENT"]
        p["FILE_TAB_HOVER"] = p["ACCENT_HOVER"]
    # A mid-tone accent can fail with both black and white text: deepen it
    # (lighten it in dark mode) just enough for one of them to pass.
    for key in ("ACCENT", "FILE_TAB"):
        if max(contrast(WHITE_TEXT, p[key]), contrast(BLACK_TEXT, p[key])) < AA:
            p[key] = ensure(p[key], [BLACK_TEXT if dark else WHITE_TEXT], AA, toward)
    p["ON_ACCENT"] = on(p["ACCENT"])
    p["ON_FILE_TAB"] = on(p["FILE_TAB"])
    p["DANGER"] = ensure(p["DANGER"], [p["BASE"], p["CHROME"], p["SURFACE"], p["DANGER_BG"]], AA, toward)
    p["ON_DANGER"] = on(p["DANGER"])
    p["CHIP_UNLOCKED_TEXT"] = ensure(p["CHIP_UNLOCKED_TEXT"], [p["CHIP_UNLOCKED_BG"]], AA, toward)
    p["COUNTDOWN_TEXT"] = ensure(p["COUNTDOWN_TEXT"], [composite(p["COUNTDOWN_FILL"], p["TABSTRIP"])],
                                 AA, toward)
    p["DIALOG_BORDER"] = p["TEXT_MUTED"]
    p["ICON"] = p["TEXT_MUTED"]                    # neutral icon strokes (Rename, Recycle Bin, ...)
    if pastel is not None:
        # In a colour theme they take a shade of it too, halfway to the muted
        # text, and stay as visible as any other icon on the ribbon.
        p["ICON"] = ensure(mix(p["ACCENT"], p["TEXT_MUTED"], 0.55), [p["BASE"], p["SURFACE"], p["CHROME"]],
                           NON_TEXT, toward)
    p["KEYTIP_BG"] = p["TEXT"]
    p["KEYTIP_TEXT"] = on(p["TEXT"])
    p["ACCENT_ROW"] = (p["ACCENT"], 0.12 if not dark else 0.22)
    p["ACCENT_TILE"] = (p["ACCENT"], 0.06 if not dark else 0.14)
    p["ACCENT_BAND"] = (p["ACCENT"], 0.14 if not dark else 0.24)
    p["DARK"] = dark
    p["KEY"] = (mode, colour if pastel is not None else DEFAULT_COLOUR)
    return p


# Colours baked into the SVG icons -> the token that replaces them.
ICON_COLOURS = {
    "#5d6678": "ICON",
    "#2b6fd0": "ACCENT",
    "#dfe3ea": "BORDER",
    "#cfd5df": "BORDER_CONTROL",
    "#a8433f": "DANGER",             # Exit Vault, Wipe: still red, readable on dark
    "#c62828": "COUNTDOWN_TEXT",     # the auto-lock clock
}


def icon_map(p: dict) -> dict:
    """Original SVG colour -> this palette's colour (only the ones that change)."""
    out = {}
    for original, token in ICON_COLOURS.items():
        if p[token].lower() != original:
            out[original] = p[token]
    return out


# ---- the running app ---------------------------------------------------------------
class _Notifier(QObject):
    changed = Signal()


_notifier = None
_current = {"mode": DEFAULT_MODE, "colour": DEFAULT_COLOUR}
_palette = palette("light", DEFAULT_COLOUR)
_listening = False


def notifier() -> _Notifier:
    global _notifier
    if _notifier is None:
        _notifier = _Notifier()
    return _notifier


def current() -> dict:
    """The chosen mode and colour (mode may be 'system')."""
    return dict(_current)


def current_palette() -> dict:
    return _palette


def normalise(choice) -> dict:
    """A saved {'mode', 'colour'} with anything unknown replaced by the default."""
    choice = choice if isinstance(choice, dict) else {}
    mode = choice.get("mode")
    colour = choice.get("colour")
    return {"mode": mode if mode in dict(MODES) else DEFAULT_MODE,
            "colour": colour if colour in COLOURS else DEFAULT_COLOUR}


def apply(mode: str, colour: str, force: bool = False):
    """Re-style the running app. Cheap when nothing changes."""
    global _palette, _listening
    from monolog.gui import styles, widgets, zoom   # imported here: they import this module

    choice = normalise({"mode": mode, "colour": colour})
    new = palette(resolve_mode(choice["mode"]), choice["colour"])
    _current.update(choice)
    if not _listening:
        app = QGuiApplication.instance()
        if app is not None:
            app.styleHints().colorSchemeChanged.connect(_system_changed)
            _listening = True
    if new["KEY"] == _palette["KEY"] and not force:
        return
    _palette = new
    styles.apply(new)
    widgets.theme_changed()
    _apply_qpalette(new)
    zoom.set_stylesheet(styles.STYLESHEET)
    notifier().changed.emit()


def _apply_qpalette(p: dict):
    """Qt's own palette, for what the stylesheet does not reach (check
    marks, text cursors, combo pop-ups, native-looking parts of Fusion)."""
    from PySide6.QtGui import QColor, QPalette
    app = QGuiApplication.instance()
    if app is None:
        return
    pal = QPalette()
    roles = {
        QPalette.Window: p["SURFACE"], QPalette.WindowText: p["TEXT"],
        QPalette.Base: p["BASE"], QPalette.AlternateBase: p["ROW_HOVER"],
        QPalette.Text: p["TEXT"], QPalette.Button: p["BASE"], QPalette.ButtonText: p["TEXT"],
        QPalette.Highlight: p["ACCENT"], QPalette.HighlightedText: p["ON_ACCENT"],
        QPalette.ToolTipBase: p["BASE"], QPalette.ToolTipText: p["TEXT"],
        QPalette.PlaceholderText: p["TEXT_MUTED"], QPalette.Link: p["ACCENT_TEXT"],
        QPalette.Mid: p["BORDER_CONTROL"], QPalette.Midlight: p["BORDER"],
        QPalette.Light: p["BASE"], QPalette.Dark: p["DASHED"], QPalette.Shadow: "#000000",
    }
    for role, colour in roles.items():
        pal.setColor(role, QColor(colour))
    for role in (QPalette.WindowText, QPalette.Text, QPalette.ButtonText):
        pal.setColor(QPalette.Disabled, role, QColor(p["TEXT_DISABLED"]))
    app.setPalette(pal)


def _system_changed(*_):
    if _current["mode"] == "system":
        apply(_current["mode"], _current["colour"])


__all__ = ["MODES", "COLOURS", "palette", "contrast", "luminance", "mix", "on", "ensure",
           "composite", "rgba", "icon_map", "apply", "current", "current_palette", "normalise",
           "notifier", "resolve_mode"]
