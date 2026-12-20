"""Which ribbon tabs, groups and buttons are shown, and in what order
(Settings > Customize Ribbon). Saved in settings.json under "ribbon".

The layout is a plain list, so it saves as JSON as it is:
    [{"id": "Home", "visible": True, "groups": [
        {"id": "add", "visible": True, "buttons": [{"id": "ingest_file", "visible": True}, ...]},
        ...]}, ...]

Rules:
- File and Settings are not in the layout: they can never be hidden or moved.
- A hidden command still works from its keyboard shortcut, and key-tip
  letters belong to the command, so they never change when others move.
- normalise() accepts anything (an older or newer release's layout, a hand
  edit): unknown ids are dropped, missing ones come back at the end, visible.
"""
import copy

# tab -> [(group id, caption, [(button id, label)])]. Labels are for the
# Customize Ribbon tree; the ribbons have the same ids as attribute names.
DEFAULTS = [
    ("Home", [
        ("add", "Add to vault", [("ingest_file", "Ingest File"), ("ingest_folder", "Ingest Folder"),
                                 ("new_folder", "New Folder")]),
        ("open", "Open and export", [("open", "Open"), ("export", "Export")]),
        ("organize", "Organize", [("rename", "Rename"), ("recycle", "Move to Recycle Bin"),
                                  ("restore", "Restore Deleted")]),
        ("exit", "Save and lock", [("exit", "Exit Vault")]),
    ]),
    ("View", [
        ("panes", "Panes and layout", [("preview_pane", "Preview Pane"), ("nav_pane", "Navigation Pane"),
                                       ("checkboxes", "Item Checkboxes")]),
        ("styles", "Visual styles", [("details", "Details"), ("icons", "Large Icons"), ("list", "List")]),
        ("sort", "Sort and group", [("sort", "Sort by"), ("group", "Group by")]),
        ("filters", "Vault filters", [("show_deleted", "Show Soft-Deleted")]),
    ]),
    ("Mesh", [
        ("autosync", "Auto-Sync", [("auto_sync", "Auto-Sync")]),
        ("visibility", "Visibility", [("beacon", "Pairing Mode")]),
        ("peers", "Peers", [("connect", "Connect to Peer"), ("trusted", "Trusted Devices"),
                            ("ledger", "Sync Ledger")]),
    ]),
]

TRAILING_GROUPS = {"exit"}        # stay at the right-hand end of their ribbon


def labels() -> dict:
    """id -> label for tabs, groups ('Tab/group') and buttons ('Tab/group/button')."""
    out = {}
    for tab, groups in DEFAULTS:
        out[tab] = tab
        for gid, caption, buttons in groups:
            out[f"{tab}/{gid}"] = caption
            for bid, label in buttons:
                out[f"{tab}/{gid}/{bid}"] = label
    return out


def default_layout() -> list:
    return [{"id": tab, "visible": True,
             "groups": [{"id": gid, "visible": True,
                         "buttons": [{"id": bid, "visible": True} for bid, _ in buttons]}
                        for gid, _caption, buttons in groups]}
            for tab, groups in DEFAULTS]


def _entries(value, known: list) -> list:
    """[(id, visible, raw)] for the known ids, in the saved order, then the
    missing ones in default order."""
    seen, out = set(), []
    if isinstance(value, list):
        for item in value:
            if not isinstance(item, dict):
                continue
            key = item.get("id")
            if key in known and key not in seen:
                seen.add(key)
                out.append((key, item.get("visible") is not False, item))
    out += [(key, True, {}) for key in known if key not in seen]
    return out


def normalise(value) -> list:
    """A valid layout from whatever was saved. Never raises."""
    tabs = []
    for tab, tab_visible, raw_tab in _entries(value, [t for t, _ in DEFAULTS]):
        groups_def = dict((t, g) for t, g in DEFAULTS)[tab]
        group_ids = [g for g, _c, _b in groups_def]
        groups = []
        for gid, group_visible, raw_group in _entries(raw_tab.get("groups"), group_ids):
            button_ids = [b for b, _ in next(bs for g, _c, bs in groups_def if g == gid)]
            buttons = [{"id": bid, "visible": vis}
                       for bid, vis, _raw in _entries(raw_group.get("buttons"), button_ids)]
            groups.append({"id": gid, "visible": group_visible, "buttons": buttons})
        # Trailing groups (Exit Vault) keep their place at the end.
        groups.sort(key=lambda g: g["id"] in TRAILING_GROUPS)
        tabs.append({"id": tab, "visible": tab_visible, "groups": groups})
    return tabs


def tab_layout(layout: list, tab: str) -> dict:
    return next(t for t in layout if t["id"] == tab)


def visible_tabs(layout: list) -> list:
    return [t["id"] for t in layout if t["visible"]]


def move(layout: list, path: str, step: int) -> list:
    """The layout with the tab, group or button at path ('Home', 'Home/add',
    'Home/add/open') moved one place up (-1) or down (+1) among its siblings.
    Trailing groups do not move, and nothing moves past them."""
    out = copy.deepcopy(layout)
    parts = path.split("/")
    if len(parts) == 1:
        siblings = out
    elif len(parts) == 2:
        if parts[1] in TRAILING_GROUPS:
            return out
        siblings = tab_layout(out, parts[0])["groups"]
    else:
        group = next(g for g in tab_layout(out, parts[0])["groups"] if g["id"] == parts[1])
        siblings = group["buttons"]
    i = next(n for n, item in enumerate(siblings) if item["id"] == parts[-1])
    j = i + step
    if not 0 <= j < len(siblings) or siblings[j]["id"] in TRAILING_GROUPS:
        return out
    siblings[i], siblings[j] = siblings[j], siblings[i]
    return out


def set_visible(layout: list, path: str, visible: bool) -> list:
    out = copy.deepcopy(layout)
    parts = path.split("/")
    node = tab_layout(out, parts[0])
    if len(parts) >= 2:
        node = next(g for g in node["groups"] if g["id"] == parts[1])
    if len(parts) == 3:
        node = next(b for b in node["buttons"] if b["id"] == parts[2])
    node["visible"] = bool(visible)
    return out


__all__ = ["DEFAULTS", "default_layout", "normalise", "labels", "move", "set_visible", "tab_layout",
           "visible_tabs", "TRAILING_GROUPS"]
