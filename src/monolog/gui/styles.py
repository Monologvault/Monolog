"""QSS for the MonoLog desktop app.

Every value below comes from the Figma file "SecureVault Monolog - V2 GUI",
page "Monolog V3 - square" (frames: Home tab, Mesh tab, Welcome: vault picker,
Welcome: unlock dialog, Welcome: clone from peer). The design uses square
corners everywhere; the only radius is the 4 px progress track.
"""

FONT_FAMILY = "IBM Plex Sans"
FALLBACK_FAMILIES = ("Segoe UI", "Helvetica Neue", "Arial")

# ---- Design tokens -------------------------------------------------------
TEXT = "#1f2430"            # primary text
TEXT_MUTED = "#5d6678"      # secondary text, captions, inactive tabs
CHROME = "#f0f2f5"          # title bar, tab strip, status bar, icon tiles
SURFACE = "#f6f7f9"         # ribbon, preview pane, mesh body
WHITE = "#ffffff"
BORDER = "#dfe3ea"          # chrome borders and dividers
BORDER_CONTROL = "#cfd5df"  # inputs, small buttons, menus
DIVIDER_SOFT = "#eef0f4"    # row dividers inside panels
MENU_SEP = "#e3e7ee"        # menu separators, progress track
MENU_HOVER = "#eef1f6"
ACCENT = "#2b6fd0"
ACCENT_ROW = "rgba(43, 111, 208, 0.12)"    # #2b6fd01f selected row
ACCENT_TILE = "rgba(43, 111, 208, 0.06)"   # #2b6fd00f selected vault tile
FILE_TAB = "#4a505c"
TOGGLE_ON = "#e4e8ef"
CHIP_LOCKED_BG = "#e4e8ef"
CHIP_UNLOCKED_BG = "#d4e8da"
CHIP_UNLOCKED_TEXT = "#2f6b45"
DANGER = "#a8433f"
DANGER_BG = "#fdecec"
DANGER_BORDER = "#e3b5b2"
COUNTDOWN_TEXT = "#c62828"                 # variable countdown/text/light
COUNTDOWN_BG = "rgba(198, 40, 40, 0.10)"   # #c628281a
DASHED = "#b8bfcc"
THUMB_BG = "#d5dae3"
SCRIM = "rgba(0, 0, 0, 0.35)"              # #00000059
DIALOG_BORDER = "#5d6678"
PROGRESS_TRACK = "#e3e7ee"
PROGRESS_INGEST = "#2b6fd0"
PROGRESS_MESH = "#34c77b"
SHADOW = (0, 0, 0, 71)                     # #00000047, offset 3/3, no blur

# Sync dot colours, as rendered by the dot SVGs.
DOT_SYNCED = "dot_synced.svg"
DOT_PENDING = "dot_pending.svg"
DOT_LOCAL = "dot_local.svg"


def _families() -> str:
    names = (FONT_FAMILY,) + FALLBACK_FAMILIES
    return ", ".join(f'"{n}"' for n in names)


STYLESHEET = f"""
* {{
    font-family: {_families()};
    font-size: 13px;
    color: {TEXT};
}}

QMainWindow, #root, #welcomePage, #vaultPage {{
    background: {WHITE};
}}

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
#tabStrip {{ background: {WHITE}; border: none; }}
#fileTab {{
    background: {FILE_TAB};
    color: {WHITE};
    border: none;
    font-size: 13px;
    min-width: 60px; max-width: 60px;
    min-height: 34px; max-height: 34px;
}}
#fileTab:hover {{ background: #3e434d; }}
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
QPushButton#ribbonTab:disabled {{ color: #a3aab8; }}

#countdown {{ background: {COUNTDOWN_BG}; border: none; }}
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
QToolButton#ribbonButton:hover, QToolButton#ribbonToggle:hover {{ background: #eceff4; }}
QToolButton#ribbonButton:pressed {{ background: {TOGGLE_ON}; }}
QToolButton#ribbonButton:disabled {{ color: #a3aab8; }}
QToolButton#ribbonToggle:checked {{ background: {TOGGLE_ON}; }}
QToolButton#exitButton {{
    background: {DANGER_BG};
    border: 1px solid {DANGER_BORDER};
    color: {DANGER};
    font-weight: 600;
    font-size: 12px;
    padding-top: 6px;
}}
QToolButton#exitButton:hover {{ background: #fbdede; }}

/* ---------- Address row ---------- */
#addressRow {{ background: {WHITE}; border: none; border-bottom: 1px solid {BORDER}; }}
#breadcrumb {{ background: {WHITE}; border: 1px solid {BORDER}; }}
QPushButton#crumb {{
    background: transparent; border: none; padding: 0px;
    color: {TEXT_MUTED}; font-size: 13px;
}}
QPushButton#crumb:hover {{ color: {ACCENT}; }}
QPushButton#crumbCurrent {{
    background: transparent; border: none; padding: 0px;
    color: {TEXT}; font-size: 13px; font-weight: 600;
}}
#crumbSep {{ color: {TEXT_MUTED}; font-size: 13px; }}
QLineEdit#search {{
    background: {WHITE};
    border: 1px solid {BORDER};
    padding: 0px 11px;
    min-height: 28px; max-height: 28px;
    font-size: 13px;
    color: {TEXT};
    selection-background-color: {ACCENT};
}}
QLineEdit#search:focus {{ border: 1px solid {ACCENT}; }}

/* ---------- File list ---------- */
#explorer {{ background: {WHITE}; border: none; }}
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
    background: {WHITE};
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
    background: {WHITE};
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
QMenu::item:disabled {{ color: #a3aab8; }}
QMenu::separator {{ height: 1px; background: {MENU_SEP}; margin: 2px 0px; }}

/* ---------- Preview pane ---------- */
#previewPane {{ background: {SURFACE}; border: none; border-left: 1px solid {BORDER}; }}
#previewTitle {{ color: {TEXT_MUTED}; font-size: 16px; }}
QToolButton#paneToggle {{
    background: {WHITE};
    border: 1px solid {BORDER_CONTROL};
    min-width: 26px; max-width: 26px; min-height: 26px; max-height: 26px;
}}
QToolButton#paneToggle:hover {{ background: {MENU_HOVER}; }}
#thumbnail {{ background: {THUMB_BG}; border: 1px solid {BORDER_CONTROL}; }}
#previewName {{ font-weight: 600; font-size: 14px; color: {TEXT}; }}
#previewKey {{ color: {TEXT_MUTED}; font-size: 12px; }}
#previewValue {{ color: {TEXT}; font-size: 12px; }}
#previewEmpty {{ color: {TEXT_MUTED}; font-size: 12px; }}

/* ---------- Progress pop-ups ---------- */
#progressCard {{ background: {WHITE}; border: 1px solid {BORDER}; }}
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
#panel {{ background: {WHITE}; border: 1px solid {BORDER}; }}
#panelHeader {{ background: {WHITE}; border: none; border-bottom: 1px solid {BORDER}; }}
#panelTitle {{ font-weight: 600; font-size: 13px; color: {TEXT}; }}
#peerRow {{ background: {WHITE}; border: none; border-top: 1px solid {DIVIDER_SOFT}; }}
#peerName {{ font-size: 13px; color: {TEXT}; }}
#peerSub {{ font-size: 11px; color: {TEXT_MUTED}; }}
#peerState {{ font-size: 13px; color: {TEXT_MUTED}; }}
#emptyNote {{ color: {TEXT_MUTED}; font-size: 12px; }}

/* ---------- Buttons ---------- */
QPushButton#smallButton {{
    background: {WHITE};
    border: 1px solid {BORDER_CONTROL};
    color: {TEXT};
    font-size: 12px;
    padding: 0px 12px;
    min-height: 26px; max-height: 26px;
}}
QPushButton#smallButton:hover {{ background: {MENU_HOVER}; }}
QPushButton#smallButton:disabled {{ color: #a3aab8; }}
QToolButton#iconButton, QToolButton#iconButtonDanger {{
    background: {WHITE};
    border: 1px solid {BORDER_CONTROL};
    min-width: 26px; max-width: 26px; min-height: 26px; max-height: 26px;
    padding: 0px;
}}
QToolButton#iconButtonDanger {{ border: 1px solid {DANGER_BORDER}; }}
QToolButton#iconButton:hover, QToolButton#iconButtonDanger:hover {{ background: {MENU_HOVER}; }}
QPushButton#secondaryButton {{
    background: {WHITE};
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
    color: {WHITE};
    font-size: 12px;
    padding: 0px 12px;
    min-height: 34px; max-height: 34px;
}}
QPushButton#primaryButton:hover {{ background: #255fb3; }}
QPushButton#primaryButton:disabled {{ background: #9dbbe6; border-color: #9dbbe6; }}
QPushButton#dangerButton {{
    background: {DANGER};
    border: 1px solid {DANGER};
    color: {WHITE};
    font-size: 12px;
    padding: 0px 12px;
    min-height: 34px; max-height: 34px;
}}
QPushButton#dangerButton:hover {{ background: #933936; }}

/* ---------- Welcome ---------- */
#welcomeTitle {{ font-weight: 600; font-size: 28px; color: {TEXT}; }}
#welcomeSubtitle {{ font-size: 14px; color: {TEXT_MUTED}; }}
#sectionTitle {{ font-weight: 600; font-size: 16px; color: {TEXT}; }}
QToolButton#squareButton {{
    background: {WHITE};
    border: 1px solid {BORDER_CONTROL};
    min-width: 26px; max-width: 26px; min-height: 26px; max-height: 26px;
    padding: 0px;
}}
QToolButton#squareButton:hover {{ background: {MENU_HOVER}; }}
QToolButton#squareButton:checked {{ background: {ACCENT_TILE}; border: 1px solid {ACCENT}; }}
QScrollArea#welcomeScroll, #welcomeScrollBody {{ background: transparent; border: none; }}
QScrollArea#pageScroll, QScrollArea#pageScroll > #qt_scrollarea_viewport {{ background: {WHITE}; border: none; }}
QScrollArea#peerScroll, QScrollArea#peerScroll > #qt_scrollarea_viewport, #peerList {{ background: transparent; border: none; }}
QScrollArea#previewScroll, QScrollArea#previewScroll > #qt_scrollarea_viewport, #previewBody {{ background: transparent; border: none; }}
QScrollArea#sheetScroll, QScrollArea#sheetScroll > #qt_scrollarea_viewport, #sheetBody {{ background: transparent; border: none; }}
#vaultTile {{ background: {WHITE}; border: 1px solid {BORDER}; }}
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
#dialogCard {{ background: {WHITE}; border: 1px solid {DIALOG_BORDER}; }}
#dialogTitle {{ font-weight: 600; font-size: 16px; color: {TEXT}; }}
#dialogTitleDanger {{ font-weight: 600; font-size: 16px; color: {DANGER}; }}
#dialogSubtitle {{ font-size: 12px; color: {TEXT_MUTED}; }}
#fieldLabel {{ font-size: 12px; color: {TEXT_MUTED}; }}
#dialogError {{ font-size: 12px; color: {DANGER}; }}
#fieldBox {{ background: {WHITE}; border: 1px solid {BORDER_CONTROL}; }}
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
QPushButton#fieldShow:hover {{ color: {ACCENT}; }}
#pinDigits {{ font-weight: 600; font-size: 40px; color: {TEXT}; letter-spacing: 8px; }}
#listBox {{ background: {WHITE}; border: 1px solid {BORDER}; }}
#bodyText {{ font-size: 13px; color: {TEXT}; }}
QToolTip {{ background: {WHITE}; color: {TEXT}; border: 1px solid {BORDER_CONTROL}; padding: 4px; font-size: 12px; }}
"""
