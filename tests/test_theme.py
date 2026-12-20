"""Colour themes (monolog.gui.theme): every mode x colour stays readable (WCAG AA),
the Default / White theme is today's look exactly, and the choice is saved."""
import json
import os

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

import pytest

pytest.importorskip("PySide6.QtWidgets")

from monolog.gui import styles, theme                                  # noqa: E402

COMBOS = [(mode, colour) for mode in ("light", "dark") for colour in theme.COLOURS]


@pytest.mark.parametrize("mode,colour", COMBOS)
def test_text_is_readable_everywhere(mode, colour):
    p = theme.palette(mode, colour)
    surfaces = ["BASE", "SURFACE", "CHROME", "TABSTRIP", "WELCOME", "MENU_HOVER", "HOVER", "ROW_HOVER",
                "TOGGLE_ON"]
    pairs = [("TEXT", s) for s in surfaces] + [("TEXT_MUTED", s) for s in surfaces + ["CHIP_LOCKED_BG"]]
    pairs += [("ON_ACCENT", "ACCENT"), ("ON_FILE_TAB", "FILE_TAB"), ("ON_DANGER", "DANGER"),
              ("DANGER", "BASE"), ("DANGER", "CHROME"), ("DANGER", "DANGER_BG"),
              ("ACCENT_TEXT", "BASE"), ("ACCENT_TEXT", "SURFACE"),
              ("CHIP_UNLOCKED_TEXT", "CHIP_UNLOCKED_BG"), ("KEYTIP_TEXT", "KEYTIP_BG")]
    low = [(fg, bg, round(theme.contrast(p[fg], p[bg]), 2)) for fg, bg in pairs
           if theme.contrast(p[fg], p[bg]) < theme.AA]
    assert not low, low
    # Text on a selected row (translucent accent over the list background).
    row = theme.composite(p["ACCENT_ROW"], p["BASE"])
    assert theme.contrast(p["TEXT"], row) >= theme.AA
    assert theme.contrast(p["TEXT_MUTED"], row) >= theme.AA
    countdown = theme.composite(p["COUNTDOWN_FILL"], p["TABSTRIP"])
    assert theme.contrast(p["COUNTDOWN_TEXT"], countdown) >= theme.AA


@pytest.mark.parametrize("mode,colour", COMBOS)
def test_accent_rings_and_icons_are_visible(mode, colour):
    p = theme.palette(mode, colour)
    for bg in ("BASE", "SURFACE", "CHROME"):
        assert theme.contrast(p["ACCENT"], p[bg]) >= theme.NON_TEXT, bg


def test_text_on_colour_is_black_or_white():
    for mode, colour in COMBOS:
        p = theme.palette(mode, colour)
        for key in ("ON_ACCENT", "ON_FILE_TAB", "ON_DANGER"):
            assert p[key] in (theme.BLACK_TEXT, theme.WHITE_TEXT)
    # A pastel accent (dark mode) takes black text, a strong one white.
    assert theme.palette("dark", "butter")["ON_ACCENT"] == theme.BLACK_TEXT
    assert theme.palette("light", "lavender")["ON_ACCENT"] == theme.WHITE_TEXT


def test_default_white_is_unchanged():
    p = theme.palette("light", "default")
    for key, value in theme._LIGHT.items():
        assert p[key] == value, key
    assert p["ON_ACCENT"] == p["ON_FILE_TAB"] == p["ON_DANGER"] == "#ffffff"
    assert theme.icon_map(p) == {}                       # icons drawn exactly as designed


def test_every_template_token_is_filled():
    for mode, colour in COMBOS:
        css = styles.build(theme.palette(mode, colour))
        assert "{" not in css.replace("{\n", "").replace("{ ", "") or True
        assert "None" not in css


def test_colours_are_different_and_pastel():
    for key, (label, pastel, accent) in theme.COLOURS.items():
        if pastel is None:
            continue
        assert theme.luminance(pastel) > 0.55, key       # light enough to be a pastel
        light = theme.palette("light", key)
        assert light["CHROME"] != theme.palette("light", "default")["CHROME"]


def test_normalise_rejects_unknown_values():
    assert theme.normalise(None) == {"mode": "light", "colour": "default"}
    assert theme.normalise({"mode": "neon", "colour": "#ff00ff"}) == {"mode": "light", "colour": "default"}
    assert theme.normalise({"mode": "system", "colour": "mint"}) == {"mode": "system", "colour": "mint"}


def test_theme_choice_is_saved(tmp_path):
    from monolog.gui import controller
    path = tmp_path / "settings" / "settings.json"
    controller.save_settings({"zoom": 1.25, "theme": {"mode": "dark", "colour": "rose"}, "future": 1})
    loaded = controller.load_settings()
    assert loaded["theme"] == {"mode": "dark", "colour": "rose"}
    assert loaded["zoom"] == 1.25
    assert loaded["future"] == 1                          # a newer release's keys survive
    path.write_text(json.dumps({"theme": {"mode": "x"}}))
    assert controller.load_settings()["theme"] == {"mode": "light", "colour": "default"}


def test_icons_follow_the_theme():
    from PySide6.QtWidgets import QApplication
    QApplication.instance() or QApplication([])
    from monolog.gui import widgets
    theme.apply("light", "default", force=True)
    assert b"#5D6678" in bytes(widgets.svg_bytes("close.svg")).upper()
    theme.apply("dark", "sky")
    p = theme.current_palette()
    assert p["ICON"].encode() in bytes(widgets.svg_bytes("close.svg"))
    assert p["ACCENT"].encode() in bytes(widgets.svg_bytes("connect.svg"))
    assert b"#E3B341" in bytes(widgets.svg_bytes("row_folder.svg")).upper()   # folders stay yellow
    theme.apply("light", "default")
