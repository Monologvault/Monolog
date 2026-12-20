"""QSS for the MonoLog desktop app.

Every value comes from the Figma file "SecureVault Monolog - V2 GUI", page
"Monolog V3 - square". The design uses square corners everywhere; the only
radius is the 4 px progress track.

The colours come from the current theme (theme.py): apply(palette) fills
_TEMPLATE and updates the module-level tokens below, which code that paints
by hand (row delegates, key tips, the selection band) reads at paint time.
Always read them as styles.TEXT, never `from styles import TEXT`.
"""
import os
import tempfile

from monolog.gui import theme

FONT_FAMILY = "IBM Plex Sans"
FALLBACK_FAMILIES = ("Segoe UI", "Helvetica Neue", "Arial")

SHADOW = (0, 0, 0, 71)                     # #00000047, offset 3/3, no blur

# Sync dot colours, as rendered by the dot SVGs.
DOT_SYNCED = "dot_synced.svg"
DOT_PENDING = "dot_pending.svg"
DOT_LOCAL = "dot_local.svg"

# Colour tokens (set by apply(); listed here for readers and linters).
TEXT = TEXT_MUTED = TEXT_DISABLED = CHROME = SURFACE = BASE = WHITE = TABSTRIP = WELCOME = ""
BORDER = BORDER_CONTROL = DIVIDER_SOFT = MENU_SEP = MENU_HOVER = HOVER = ROW_HOVER = ""
ACCENT = ACCENT_TEXT = ACCENT_HOVER = ACCENT_DISABLED = ON_ACCENT = ACCENT_ROW = ACCENT_TILE = ""
ACCENT_BAND = FILE_TAB = FILE_TAB_HOVER = ON_FILE_TAB = TOGGLE_ON = ""
CHIP_LOCKED_BG = CHIP_UNLOCKED_BG = CHIP_UNLOCKED_TEXT = ""
DANGER = DANGER_HOVER = ON_DANGER = DANGER_BG = DANGER_BG_HOVER = DANGER_BORDER = ""
COUNTDOWN_TEXT = COUNTDOWN_FILL = COUNTDOWN_BG = DASHED = THUMB_BG = SCRIM = DIALOG_BORDER = ""
PROGRESS_TRACK = PROGRESS_INGEST = PROGRESS_MESH = ICON = KEYTIP_BG = KEYTIP_TEXT = ""
DARK = False
STYLESHEET = ""


def _families() -> str:
    names = (FONT_FAMILY,) + FALLBACK_FAMILIES
    return ", ".join(f'"{n}"' for n in names)


_CHECK_SVG = ('<svg xmlns="http://www.w3.org/2000/svg" width="14" height="14" viewBox="0 0 14 14" fill="none">'
              '<path d="M3 7.2L5.8 10L11 4" stroke="{colour}" stroke-width="1.8" stroke-linecap="round" '
              'stroke-linejoin="round"/></svg>')


_ARROW_SVG = ('<svg xmlns="http://www.w3.org/2000/svg" width="10" height="10" viewBox="0 0 10 10" fill="none">'
              '<path d="M2 3.5L5 6.5L8 3.5" stroke="{colour}" stroke-width="1.5" stroke-linecap="round" '
              'stroke-linejoin="round"/></svg>')


def _style_image(kind: str, template: str, colour: str) -> str:
    """A small SVG in colour, for the stylesheet. Qt stylesheets take images
    only from files, so it is written once to the temp folder."""
    folder = os.path.join(tempfile.gettempdir(), "monolog-gui")
    path = os.path.join(folder, f"{kind}-{colour.lstrip('#')}.svg")
    try:
        if not os.path.exists(path):
            os.makedirs(folder, exist_ok=True)
            with open(path, "w", encoding="utf-8") as f:
                f.write(template.format(colour=colour))
    except OSError:
        return ""
    return path.replace("\\", "/")


def _check_image(colour: str) -> str:
    """A check mark for check boxes, in colour."""
    return _style_image("check", _CHECK_SVG, colour)


def build(palette: dict) -> str:
    """The app stylesheet for a palette from theme.palette()."""
    return _TEMPLATE.format(**_values(palette))


def _values(palette: dict) -> dict:
    values = {}
    for key, value in palette.items():
        if isinstance(value, tuple) and len(value) == 2 and str(value[0]).startswith("#"):
            value = theme.rgba(value)           # (colour, alpha) fill
        values[key] = value
    values["CHECK_IMAGE"] = _check_image(palette["ON_ACCENT"])
    values["ARROW_IMAGE"] = _style_image("arrow", _ARROW_SVG, palette["TEXT_MUTED"])
    values["ARROW_IMAGE_OFF"] = _style_image("arrow", _ARROW_SVG, palette["TEXT_DISABLED"])
    values["WHITE"] = values["BASE"]
    values["COUNTDOWN_BG"] = values["COUNTDOWN_FILL"]
    values["PROGRESS_INGEST"] = values["ACCENT"]
    values["FAMILIES"] = _families()
    return values


def apply(palette: dict):
    """Make palette the current one: tokens and STYLESHEET. theme.apply()
    calls this; it does not restyle the app by itself."""
    values = _values(palette)
    g = globals()
    for key, value in values.items():
        if key.isupper():
            g[key] = value
    g["STYLESHEET"] = _TEMPLATE.format(**values)


_TEMPLATE = """
* {{
    font-family: {FAMILIES};
    font-size: 13px;
    color: {TEXT};
}}

QMainWindow, #root, #vaultPage {{
    background: {BASE};
}}
#welcomePage {{ background: {WELCOME}; }}

/* ---------- Title bar ---------- */
#titleBar {{
    background: {CHROME};
    border: none;
    border-bottom: 1px solid {BORDER};
}}
#appName {{ font-weight: 600; font-size: 13px; color: {TEXT}; }}
#vaultName {{ font-size: 13px; color: {TEXT_MUTED}; }}
#stateChip {{
    font-size: 11px;
    padding: 2px 10px;
    min-height: 16px;
}}
#stateChip[state="unlocked"] {{ background: {CHIP_UNLOCKED_BG}; color: {CHIP_UNLOCKED_TEXT}; }}
#stateChip[state="locked"] {{ background: {CHIP_LOCKED_BG}; color: {TEXT_MUTED}; }}

/* ---------- Tab strip ---------- */
#tabStrip {{ background: {TABSTRIP}; border: none; }}
#fileTab {{
    background: {FILE_TAB};
    color: {ON_FILE_TAB};
    border: none;
    font-size: 13px;
    min-width: 60px; max-width: 60px;
    min-height: 34px; max-height: 34px;
}}
#fileTab:hover, #fileTab[active="true"] {{ background: {FILE_TAB_HOVER}; }}
#fileTab::menu-indicator {{ image: none; width: 0px; }}
QPushButton#ribbonTab {{
    background: transparent;
    color: {TEXT_MUTED};
    border: 1px solid transparent;
    border-top: 2px solid transparent;
    border-bottom: none;
    font-size: 13px;
    min-height: 34px; max-height: 34px;
    padding: 0px;
}}
QPushButton#ribbonTab:hover:!checked {{ color: {TEXT}; }}
QPushButton#ribbonTab:checked {{
    background: {SURFACE};
    color: {TEXT};
    font-weight: 600;
    border-left: 1px solid {BORDER};
    border-right: 1px solid {BORDER};
    border-top: 2px solid {ACCENT};
    border-bottom: none;
}}
QPushButton#ribbonTab:disabled {{ color: {TEXT_DISABLED}; }}

#countdown {{ background: {COUNTDOWN_FILL}; border: none; }}
#countdownText {{ color: {COUNTDOWN_TEXT}; font-weight: 600; font-size: 12px; }}

/* ---------- Ribbon ---------- */
#ribbon {{
    background: {SURFACE};
    border: 1px solid {BORDER};
}}
#ribbonSep {{ background: {BORDER}; border: none; min-width: 1px; max-width: 1px; }}
#groupCaption {{ color: {TEXT_MUTED}; font-size: 11px; }}
QToolButton#ribbonButton, QToolButton#ribbonToggle {{
    background: transparent;
    border: none;
    color: {TEXT};
    font-size: 12px;
    padding-top: 8px;
}}
QToolButton#ribbonButton:hover, QToolButton#ribbonToggle:hover {{ background: {HOVER}; }}
QToolButton#ribbonButton:pressed {{ background: {TOGGLE_ON}; }}
QToolButton#ribbonButton:disabled {{ color: {TEXT_DISABLED}; }}
QToolButton#ribbonToggle:checked {{ background: {TOGGLE_ON}; }}
QToolButton#exitButton {{
    background: {DANGER_BG};
    border: 1px solid {DANGER_BORDER};
    color: {DANGER};
    font-weight: 600;
    font-size: 12px;
    padding-top: 6px;
}}
QToolButton#exitButton:hover {{ background: {DANGER_BG_HOVER}; }}

/* ---------- Address row ---------- */
#addressRow {{ background: {BASE}; border: none; border-bottom: 1px solid {BORDER}; }}
#breadcrumb {{ background: {BASE}; border: 1px solid {BORDER}; }}
QPushButton#crumb {{
    background: transparent; border: none; padding: 0px;
    color: {TEXT_MUTED}; font-size: 13px;
}}
QPushButton#crumb:hover {{ color: {ACCENT_TEXT}; }}
QPushButton#crumbCurrent {{
    background: transparent; border: none; padding: 0px;
    color: {TEXT}; font-size: 13px; font-weight: 600;
}}
#crumbSep {{ color: {TEXT_MUTED}; font-size: 13px; }}
QLineEdit#search {{
    background: {BASE};
    border: 1px solid {BORDER};
    padding: 0px 11px;
    min-height: 28px; max-height: 28px;
    font-size: 13px;
    color: {TEXT};
    selection-background-color: {ACCENT};
}}
QLineEdit#search:focus {{ border: 1px solid {ACCENT}; }}

/* ---------- File list ---------- */
#explorer {{ background: {BASE}; border: none; }}
#explorer[dragActive="true"] {{
    background: {ACCENT_ROW};
    border: 1px dashed {ACCENT};
}}
QTreeWidget#fileList, QTreeWidget#trustedTable {{
    background: transparent;
    border: none;
    outline: 0;
    font-size: 13px;
}}
QTreeWidget#fileList::item, QTreeWidget#trustedTable::item {{ border: none; padding: 0px; }}
QHeaderView {{ background: transparent; border: none; }}
QHeaderView::section {{
    background: {BASE};
    color: {TEXT_MUTED};
    font-size: 12px;
    border: none;
    border-bottom: 1px solid {BORDER};
    padding: 0px;
    min-height: 31px;
}}
QHeaderView::section:first {{ padding-left: 16px; }}
QTreeWidget#trustedTable QHeaderView::section {{ min-height: 31px; }}
QTreeWidget#trustedTable QHeaderView::section:first {{ padding-left: 13px; }}
#dropHint {{ color: {TEXT_MUTED}; font-size: 12px; }}

QScrollBar:vertical {{ background: transparent; width: 10px; margin: 0px; }}
QScrollBar::handle:vertical {{ background: {BORDER_CONTROL}; min-height: 30px; }}
QScrollBar::add-line:vertical, QScrollBar::sub-line:vertical {{ height: 0px; }}
QScrollBar:horizontal {{ background: transparent; height: 10px; margin: 0px; }}
QScrollBar::handle:horizontal {{ background: {BORDER_CONTROL}; min-width: 30px; }}
QScrollBar::add-line:horizontal, QScrollBar::sub-line:horizontal {{ width: 0px; }}

/* ---------- Context menu ---------- */
QMenu {{
    background: {BASE};
    border: 1px solid {BORDER_CONTROL};
    padding: 0px;
}}
QMenu::item {{
    padding: 7px 17px 7px 15px;
    min-width: 196px;
    font-size: 13px;
    color: {TEXT};
}}
QMenu::item:selected {{ background: {MENU_HOVER}; }}
QMenu::item:disabled {{ color: {TEXT_DISABLED}; }}
QMenu::separator {{ height: 1px; background: {MENU_SEP}; margin: 2px 0px; }}

/* ---------- Preview pane ---------- */
#previewPane {{ background: {SURFACE}; border: none; border-left: 1px solid {BORDER}; }}
#previewTitle {{ color: {TEXT_MUTED}; font-size: 16px; }}
QToolButton#paneToggle {{
    background: {BASE};
    border: 1px solid {BORDER_CONTROL};
    min-width: 26px; max-width: 26px; min-height: 26px; max-height: 26px;
}}
QToolButton#paneToggle:hover {{ background: {MENU_HOVER}; }}
#thumbnail {{ background: {THUMB_BG}; border: 1px solid {BORDER_CONTROL}; }}
#previewName {{ font-weight: 600; font-size: 14px; color: {TEXT}; }}
#previewKey {{ color: {TEXT_MUTED}; font-size: 12px; }}
#previewValue {{ color: {TEXT}; font-size: 12px; }}
QTextEdit#previewName, QTextEdit#previewValue {{
    background: transparent; border: none; padding: 0;
    selection-background-color: {ACCENT}; selection-color: {ON_ACCENT};
}}
QTextEdit#previewName[editing="true"] {{ background: {BASE}; border: 1px solid {ACCENT}; padding: 2px 3px; }}
#previewEmpty {{ color: {TEXT_MUTED}; font-size: 12px; }}

/* ---------- Progress pop-ups ---------- */
#progressCard {{ background: {BASE}; border: 1px solid {BORDER}; }}
#cardHeader, #cardFooter, #cardBadge {{ color: {TEXT_MUTED}; font-size: 12px; }}
#cardTitle {{ font-weight: 600; font-size: 13px; color: {TEXT}; }}
#cardPercent {{ color: {TEXT}; font-size: 12px; }}
QToolButton#cardClose {{ background: transparent; border: none; padding: 0px; }}
QToolButton#cardClose:hover {{ background: {MENU_HOVER}; }}
QProgressBar {{
    background: {PROGRESS_TRACK};
    border: none;
    border-radius: 4px;
    min-height: 8px; max-height: 8px;
}}
QProgressBar#ingestBar::chunk {{ background: {PROGRESS_INGEST}; border-radius: 4px; }}
QProgressBar#meshBar::chunk {{ background: {PROGRESS_MESH}; border-radius: 4px; }}

/* ---------- Status bar ---------- */
#statusBar {{ background: {CHROME}; border: none; border-top: 1px solid {BORDER}; }}
#statusText {{ color: {TEXT_MUTED}; font-size: 12px; }}
#statusText[tone="warn"] {{ color: {DANGER}; }}

/* ---------- Mesh tab ---------- */
#meshBody {{ background: {SURFACE}; border: none; }}
#panel {{ background: {BASE}; border: 1px solid {BORDER}; }}
#panelHeader {{ background: {BASE}; border: none; border-bottom: 1px solid {BORDER}; }}
#panelTitle {{ font-weight: 600; font-size: 13px; color: {TEXT}; }}
#peerRow {{ background: {BASE}; border: none; border-top: 1px solid {DIVIDER_SOFT}; }}
#peerName {{ font-size: 13px; color: {TEXT}; }}
#peerSub {{ font-size: 11px; color: {TEXT_MUTED}; }}
#peerState {{ font-size: 13px; color: {TEXT_MUTED}; }}
#emptyNote {{ color: {TEXT_MUTED}; font-size: 12px; }}

/* ---------- Buttons ---------- */
QPushButton#smallButton {{
    background: {BASE};
    border: 1px solid {BORDER_CONTROL};
    color: {TEXT};
    font-size: 12px;
    padding: 0px 12px;
    min-height: 26px; max-height: 26px;
}}
QPushButton#smallButton:hover {{ background: {MENU_HOVER}; }}
QPushButton#smallButton:disabled {{ color: {TEXT_DISABLED}; }}
QToolButton#iconButton, QToolButton#iconButtonDanger {{
    background: {BASE};
    border: 1px solid {BORDER_CONTROL};
    min-width: 26px; max-width: 26px; min-height: 26px; max-height: 26px;
    padding: 0px;
}}
QToolButton#iconButtonDanger {{ border: 1px solid {DANGER_BORDER}; }}
QToolButton#iconButton:hover, QToolButton#iconButtonDanger:hover {{ background: {MENU_HOVER}; }}
QPushButton#secondaryButton {{
    background: {BASE};
    border: 1px solid {BORDER_CONTROL};
    color: {TEXT};
    font-size: 12px;
    padding: 0px 12px;
    min-height: 34px; max-height: 34px;
}}
QPushButton#secondaryButton:hover {{ background: {MENU_HOVER}; }}
QPushButton#primaryButton {{
    background: {ACCENT};
    border: 1px solid {ACCENT};
    color: {ON_ACCENT};
    font-size: 12px;
    padding: 0px 12px;
    min-height: 34px; max-height: 34px;
}}
QPushButton#primaryButton:hover {{ background: {ACCENT_HOVER}; }}
QPushButton#primaryButton:disabled {{ background: {ACCENT_DISABLED}; border-color: {ACCENT_DISABLED}; }}
QPushButton#dangerButton {{
    background: {DANGER};
    border: 1px solid {DANGER};
    color: {ON_DANGER};
    font-size: 12px;
    padding: 0px 12px;
    min-height: 34px; max-height: 34px;
}}
QPushButton#dangerButton:hover {{ background: {DANGER_HOVER}; }}

/* ---------- Welcome ---------- */
#welcomeTitle {{ font-weight: 600; font-size: 28px; color: {TEXT}; }}
#welcomeSubtitle {{ font-size: 14px; color: {TEXT_MUTED}; }}
#sectionTitle {{ font-weight: 600; font-size: 16px; color: {TEXT}; }}
QToolButton#squareButton {{
    background: {BASE};
    border: 1px solid {BORDER_CONTROL};
    min-width: 26px; max-width: 26px; min-height: 26px; max-height: 26px;
    padding: 0px;
}}
QToolButton#squareButton:hover {{ background: {MENU_HOVER}; }}
QToolButton#squareButton:checked {{ background: {ACCENT_TILE}; border: 1px solid {ACCENT}; }}
QScrollArea#welcomeScroll, #welcomeScrollBody {{ background: transparent; border: none; }}
QScrollArea#pageScroll, QScrollArea#pageScroll > #qt_scrollarea_viewport {{ background: {BASE}; border: none; }}
QScrollArea#peerScroll, QScrollArea#peerScroll > #qt_scrollarea_viewport, #peerList {{ background: transparent; border: none; }}
QScrollArea#previewScroll, QScrollArea#previewScroll > #qt_scrollarea_viewport, #previewBody {{ background: transparent; border: none; }}
QScrollArea#sheetScroll, QScrollArea#sheetScroll > #qt_scrollarea_viewport, #sheetBody {{ background: transparent; border: none; }}
#vaultTile {{ background: {BASE}; border: 1px solid {BORDER}; }}
#vaultTile:hover {{ border: 1px solid {BORDER_CONTROL}; }}
#vaultTile[selected="true"] {{ background: {ACCENT_TILE}; border: 1px solid {ACCENT}; }}
#tileIconBg {{ background: {CHROME}; border: none; }}
#tileName {{ font-weight: 600; font-size: 14px; color: {TEXT}; background: transparent; }}
#tilePath, #tileMeta {{ font-size: 12px; color: {TEXT_MUTED}; background: transparent; }}
#tileChip {{ background: {CHIP_LOCKED_BG}; color: {TEXT_MUTED}; font-size: 11px; padding: 2px 10px; }}
#actionTile {{ background: transparent; border: 1px dashed {DASHED}; }}
#actionTile:hover {{ background: {SURFACE}; }}
#actionTileLabel {{ font-size: 13px; color: {TEXT_MUTED}; background: transparent; }}

/* ---------- Dialogs ---------- */
#scrim {{ background: {SCRIM}; }}
#dialogCard {{ background: {BASE}; border: 1px solid {DIALOG_BORDER}; }}
#dialogTitle {{ font-weight: 600; font-size: 16px; color: {TEXT}; }}
#dialogTitleDanger {{ font-weight: 600; font-size: 16px; color: {DANGER}; }}
#dialogSubtitle {{ font-size: 12px; color: {TEXT_MUTED}; }}
#fieldLabel {{ font-size: 12px; color: {TEXT_MUTED}; }}
#dialogError {{ font-size: 12px; color: {DANGER}; }}
#fieldBox {{ background: {BASE}; border: 1px solid {BORDER_CONTROL}; }}
#fieldBox[focused="true"] {{ border: 1px solid {ACCENT}; }}
QLineEdit#fieldInput {{
    background: transparent; border: none; padding: 0px;
    font-size: 13px; color: {TEXT};
    selection-background-color: {ACCENT};
}}
QPushButton#fieldShow {{
    background: transparent; border: none; padding: 0px;
    color: {TEXT_MUTED}; font-size: 12px;
}}
QPushButton#fieldShow:hover {{ color: {ACCENT_TEXT}; }}
#pinDigits {{ font-weight: 600; font-size: 40px; color: {TEXT}; letter-spacing: 8px; }}
#listBox {{ background: {BASE}; border: 1px solid {BORDER}; }}
#bodyText {{ font-size: 13px; color: {TEXT}; }}
QToolTip {{ background: {BASE}; color: {TEXT}; border: 1px solid {BORDER_CONTROL}; padding: 4px; font-size: 12px; }}

/* ---------- View tab (0.1.3) ---------- */
#comboCaption {{ color: {TEXT_MUTED}; font-size: 11px; }}
QComboBox#ribbonCombo {{
    background: {BASE}; border: 1px solid {BORDER_CONTROL}; color: {TEXT};
    font-size: 12px; padding: 0px 8px; min-height: 26px; max-height: 26px;
}}
QComboBox#ribbonCombo:hover {{ border: 1px solid {ACCENT}; }}
QComboBox#ribbonCombo::drop-down, QComboBox#freqUnit::drop-down {{ border: none; width: 20px; }}
QComboBox#ribbonCombo::down-arrow, QComboBox#freqUnit::down-arrow {{
    image: url("{ARROW_IMAGE}"); width: 10px; height: 10px;
}}
QComboBox#ribbonCombo::down-arrow:disabled, QComboBox#freqUnit::down-arrow:disabled {{ image: url("{ARROW_IMAGE_OFF}"); }}
QComboBox#ribbonCombo QAbstractItemView {{
    background: {BASE}; color: {TEXT}; border: 1px solid {BORDER_CONTROL};
    selection-background-color: {MENU_HOVER}; selection-color: {TEXT}; outline: 0;
}}
QToolButton#orderButton {{
    background: {BASE}; border: 1px solid {BORDER_CONTROL}; color: {TEXT}; font-size: 14px; padding: 0px;
}}
QToolButton#orderButton:hover {{ background: {MENU_HOVER}; }}
QTreeWidget#navTree {{
    background: {SURFACE}; border: none; border-right: 1px solid {BORDER}; outline: 0;
    font-size: 13px; padding-top: 6px;
}}
QTreeWidget#navTree::item {{ min-height: 30px; color: {TEXT}; border: none; }}
QTreeWidget#navTree::item:hover {{ background: {HOVER}; }}
QTreeWidget#navTree::item:selected {{ background: {TOGGLE_ON}; color: {TEXT}; font-weight: 600; }}
QListWidget#fileGrid {{ background: transparent; border: none; outline: 0; font-size: 13px; }}
QListWidget#fileGrid::item {{ color: {TEXT}; border: none; padding: 2px; }}
QListWidget#fileGrid::item:hover {{ background: {ROW_HOVER}; }}
QListWidget#fileGrid::item:selected {{ background: {ACCENT_ROW}; color: {TEXT}; }}

/* ---------- File and Settings pages (0.1.3) ---------- */
#backstage {{ background: {BASE}; }}
#sideNav {{ background: {SURFACE}; border: none; border-right: 1px solid {BORDER}; }}
QPushButton#navItem {{
    background: transparent; border: none; border-left: 3px solid transparent;
    color: {TEXT}; font-size: 13px; text-align: left; padding: 0px 17px;
}}
QPushButton#navItem:hover {{ background: {HOVER}; }}
QPushButton#navItem:checked {{ background: {TOGGLE_ON}; border-left: 3px solid {ACCENT}; font-weight: 600; }}
QScrollArea#backstageScroll, QScrollArea#backstageScroll > #qt_scrollarea_viewport, #backstageBody {{
    background: {BASE}; border: none;
}}
#pageTitle {{ font-weight: 600; font-size: 18px; color: {TEXT}; }}
#pageSubtitle {{ font-size: 12px; color: {TEXT_MUTED}; }}
#cardCaption {{ font-size: 12px; color: {TEXT_MUTED}; }}
#card {{ background: {BASE}; border: 1px solid {BORDER}; }}
#cardLine {{ background: {DIVIDER_SOFT}; border: none; }}
#cardRow {{ background: transparent; border: none; }}
#rowTitle {{ font-size: 13px; color: {TEXT}; }}
#rowTitle:disabled, #rowSub:disabled, #rowTitleDanger:disabled {{ color: {TEXT_DISABLED}; }}
#rowTitleDanger {{ font-size: 13px; color: {DANGER}; }}
#rowSub {{ font-size: 12px; color: {TEXT_MUTED}; }}
#sliderValue {{ font-size: 13px; font-weight: 600; color: {TEXT}; }}
QPushButton#segment {{
    background: {BASE}; border: 1px solid {BORDER_CONTROL}; color: {TEXT};
    font-size: 12px; padding: 0px 12px;
}}
QPushButton#segment:hover {{ background: {MENU_HOVER}; }}
QPushButton#segment:checked {{ background: {TOGGLE_ON}; border: 1px solid {ACCENT}; font-weight: 600; }}
QCheckBox {{ color: {TEXT}; font-size: 13px; spacing: 8px; }}
QCheckBox::indicator {{ width: 14px; height: 14px; border: 1px solid {TEXT_MUTED}; background: {BASE}; }}
QCheckBox::indicator:checked {{ background: {ACCENT}; border: 1px solid {ACCENT}; image: url("{CHECK_IMAGE}"); }}
QCheckBox::indicator:disabled {{ border: 1px solid {TEXT_DISABLED}; }}
QSpinBox#freqValue, QComboBox#freqUnit {{
    background: {BASE}; border: 1px solid {BORDER_CONTROL}; color: {TEXT}; font-size: 12px; padding: 0px 6px;
}}
QSpinBox#freqValue:hover, QComboBox#freqUnit:hover, QSpinBox#freqValue:focus {{ border: 1px solid {ACCENT}; }}
QSpinBox#freqValue:disabled, QComboBox#freqUnit:disabled {{ color: {TEXT_DISABLED}; border: 1px solid {BORDER}; }}
QComboBox#freqUnit QAbstractItemView {{
    background: {BASE}; color: {TEXT}; border: 1px solid {BORDER_CONTROL};
    selection-background-color: {MENU_HOVER}; selection-color: {TEXT}; outline: 0;
}}
QTreeWidget#ribbonTree {{ background: {BASE}; border: 1px solid {BORDER}; outline: 0; font-size: 13px; padding: 6px; }}
QTreeWidget#ribbonTree::item {{ min-height: 28px; color: {TEXT}; }}
QTreeWidget#ribbonTree::item:selected {{ background: {ACCENT_ROW}; color: {TEXT}; }}
QTreeWidget#ribbonTree::indicator {{ width: 14px; height: 14px; border: 1px solid {TEXT_MUTED}; background: {BASE}; }}
QTreeWidget#ribbonTree::indicator:checked {{ background: {ACCENT}; border: 1px solid {ACCENT}; image: url("{CHECK_IMAGE}"); }}
#ribbonPreview {{ background: {SURFACE}; border: 1px solid {BORDER}; }}
#previewChip {{ background: {BASE}; border: 1px solid {BORDER_CONTROL}; color: {TEXT}; font-size: 12px; padding: 5px 12px; }}
"""

apply(theme.palette("light", theme.DEFAULT_COLOUR))
