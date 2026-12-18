"""Application-local ttk themes; call from the Tk UI thread only.

No settings or system appearance are changed here. PDF image pixels and widget
contents stay unchanged; only widget chrome and the known review hints change.
"""

import math
from pathlib import Path
import struct
import threading
from time import monotonic
import tkinter as tk
from tkinter import font as tkfont, ttk
import zlib


PALETTES = {
    "light": {
        "background": "#f2f5f8", "surface": "#fffefc", "foreground": "#202c3a",
        "muted": "#35475c", "border": "#d4deea", "edge": "#6b7a8e", "input_background": "#fcfdff",
        "heading": "#e3ebf6", "hover": "#e1ebf5", "disabled": "#556577", "accent": "#345d91",
        "action": "#305883", "action_foreground": "#ffffff", "accent_active": "#233f76",
        "checkmark": "#f8fbff", "selected_background": "#dceaf8", "selected_foreground": "#163562",
        "pending": "#764211", "context": "#3a4c60", "error": "#833651", "success": "#175746",
        "masthead": "#fafbfd", "masthead_text": "#1c314e", "masthead_hint": "#394b60",
        "document_bar": "#e0ebfb", "document_text": "#233856",
        "paper_surround": "#dbe3ec", "chapter": "#f0f5fb",
        "write_end": "#abc9ee", "write_ink": "#224674",
        "review_bar": "#e5eff3", "review_end": "#bbe3dc", "review_ink": "#173b4a",
        "source_tint": "#e9e6fc", "source_ink": "#403466", "target_tint": "#d2eee7", "target_ink": "#104c43",
        "ribbon": "#ad711f",
    },
    "dark": {
        "background": "#191d25", "surface": "#242a34", "foreground": "#e9edf5",
        "muted": "#c6d2e1", "border": "#44536a", "edge": "#889ab1", "input_background": "#1d2633",
        "heading": "#354358", "hover": "#354a62", "disabled": "#b1bdd1", "accent": "#a5c4ff",
        "action": "#a9cbff", "action_foreground": "#152641", "accent_active": "#c8dfff",
        "checkmark": "#152641", "selected_background": "#344f72", "selected_foreground": "#f5f9ff",
        "pending": "#ffd294", "context": "#c9d6e5", "error": "#ffb5be", "success": "#a8e6cb",
        "masthead": "#202630", "masthead_text": "#ebf3ff", "masthead_hint": "#c6d2e1",
        "document_bar": "#293a53", "document_text": "#f2f6ff",
        "paper_surround": "#141a22", "chapter": "#2c394a",
        "write_end": "#4c6587", "write_ink": "#c4dbff",
        "review_bar": "#253944", "review_end": "#244847", "review_ink": "#d7f4f3",
        "source_tint": "#3b3856", "source_ink": "#ede5ff", "target_tint": "#204c46", "target_ink": "#c6f7e9",
        "ribbon": "#f4bc73",
    },
    "eye_care": {
        "background": "#d6ddcd", "surface": "#e1e6d9", "foreground": "#29382f",
        "muted": "#314134", "border": "#b6c7b5", "edge": "#637468", "input_background": "#e9eddf",
        "heading": "#c7d7c7", "hover": "#cce1d2", "disabled": "#485848", "accent": "#2e695a",
        "action": "#225848", "action_foreground": "#ffffff", "accent_active": "#174736",
        "checkmark": "#f8fff7", "selected_background": "#c1dcca", "selected_foreground": "#14342c",
        "pending": "#5b380c", "context": "#354638", "error": "#67283a", "success": "#12472c",
        "masthead": "#e3e8db", "masthead_text": "#253a32", "masthead_hint": "#314134",
        "document_bar": "#dce8df", "document_text": "#253d33",
        "paper_surround": "#ccd5c6", "chapter": "#d4dfce",
        "write_end": "#accdbb", "write_ink": "#214c41",
        "review_bar": "#d5e1ce", "review_end": "#e9d6b3", "review_ink": "#1d4036",
        "source_tint": "#ead9b7", "source_ink": "#493516", "target_tint": "#bde0ca", "target_ink": "#133e32",
        "ribbon": "#a26b20",
    },
}


_icon_default = threading.local()


def apply_app_icon(window):
    """Use the bundled Windows icon for this application and its child windows."""
    if window.tk.call("tk", "windowingsystem") != "win32":
        return False
    try:
        icon = str(Path(__file__).resolve().parent / "assets/PDF_Bookmarks.ico")
        if getattr(_icon_default, "path", None) != icon:
            # Tk's Windows default is shared by the GUI thread and inherited
            # by future roots/dialogs. Repeated ICO loads retain native icon
            # families even after a Tcl interpreter has been destroyed.
            window.iconbitmap(default=icon)
            _icon_default.path = icon
    except tk.TclError:
        # A source checkout without its optional artwork still opens normally.
        return False
    return True


UI_SCALES = (100, 110, 125)
_SCALED_FONTS = ("TkDefaultFont", "TkTextFont", "TkFixedFont", "TkMenuFont",
                 "TkHeadingFont", "TkCaptionFont", "TkSmallCaptionFont",
                 "TkIconFont", "TkTooltipFont")


def _settings(palette, rowheight, scale=100):
    p = palette
    disabled = [("disabled", p["disabled"])]
    button_background = [("disabled", p["background"]), ("pressed", p["chapter"]),
                         ("active", p["hover"])]
    control_border = [("disabled", p["border"]), ("pressed", p["accent"]),
                      ("active", p["accent"]), ("hover", p["accent"]), ("focus", p["accent"])]
    settings = {
        ".": {"configure": {
            "font": "PdfBody",
            "background": p["background"], "foreground": p["foreground"],
            "fieldbackground": p["input_background"], "bordercolor": p["border"],
            "lightcolor": p["border"], "darkcolor": p["border"],
            "troughcolor": p["background"], "focuscolor": p["accent"],
            "selectbackground": p["selected_background"], "selectforeground": p["selected_foreground"],
        }},
        "TFrame": {"configure": {"background": p["background"]}},
        "DocumentBar.TFrame": {"configure": {"background": p["document_bar"]}},
        "DocumentTitle.TLabel": {"configure": {"font": "PdfWorkspaceTitle", "background": p["document_bar"],
                                               "foreground": p["document_text"]}},
        "DocumentName.TLabel": {"configure": {"font": "PdfBody", "background": p["document_bar"],
                                              "foreground": p["document_text"]}},
        "Toolbar.TFrame": {"configure": {"background": p["masthead"]}},
        "BarHeading.TLabel": {"configure": {"background": p["masthead"], "foreground": p["masthead_text"],
                                             "font": "PdfOutlineTitle"}},
        "BarDetail.TLabel": {"configure": {"background": p["masthead"], "foreground": p["masthead_hint"]}},
        "BarInset.TFrame": {"configure": {"background": p["masthead"]}},
        "Masthead.TFrame": {"configure": {"background": p["masthead"]}},
        "Paper.TFrame": {"configure": {"background": p["surface"]}},
        "Sheet.TFrame": {"configure": {"background": p["surface"]}},
        "Paper.TCheckbutton": {"configure": {"background": p["surface"]},
                               "map": {"background": [("active", p["surface"])]}},
        "Zoom.TFrame": {"configure": {"background": p["surface"]}},
        "Zoom.TButton": {"configure": {"background": p["surface"], "foreground": p["foreground"]},
                         "map": {"background": button_background, "foreground": disabled}},
        "Masthead.TLabel": {"configure": {"font": "PdfWorkspaceTitle", "foreground": p["masthead_text"],
                                           "background": p["masthead"]}},
        "Document.TLabel": {"configure": {"font": "PdfBody", "foreground": p["masthead_hint"],
                                           "background": p["masthead"]}},
        "PaperHeading.TLabel": {"configure": {"font": "PdfPaneTitle", "foreground": p["foreground"],
                                               "background": p["surface"]}},
        "PaneHeading.TLabel": {"configure": {"font": "PdfPaneTitle", "foreground": p["foreground"]}},
        "PaperDetail.TLabel": {"configure": {"background": p["surface"], "foreground": p["muted"]}},
        "PaperError.TLabel": {"configure": {"background": p["surface"], "foreground": p["error"]}},
        "ReaderHint.TLabel": {"configure": {"background": p["paper_surround"], "foreground": p["muted"]}},
        "TSeparator": {"configure": {"background": p["border"]}},
        "TLabel": {"configure": {"font": "PdfBody", "background": p["background"], "foreground": p["foreground"]},
                   "map": {"foreground": disabled}},
        "Title.TLabel": {"configure": {"font": "PdfOutlineTitle", "foreground": p["foreground"]}},
        "SettingsTitle.TLabel": {"configure": {"font": "PdfWorkspaceTitle", "foreground": p["foreground"]}},
        "Section.TLabel": {"configure": {"font": "PdfOutlineTitle", "foreground": p["foreground"]}},
        "Muted.TLabel": {"configure": {"foreground": p["muted"]}},
        "Hint.TLabel": {"configure": {"background": p["surface"], "foreground": p["muted"]}},
        "Error.TLabel": {"configure": {"foreground": p["error"]}},
        "Review.TCheckbutton": {"map": {"foreground": [
            ("disabled", p["disabled"]), ("selected", p["foreground"]), ("!selected", p["pending"])]}},
        "Success.TLabel": {"configure": {"foreground": p["success"]}},
        "TLabelframe": {"configure": {"background": p["background"], "bordercolor": p["border"],
                                       "borderwidth": 1, "relief": "solid"}},
        "TLabelframe.Label": {"configure": {"background": p["background"], "foreground": p["foreground"]}},
        "TNotebook": {"configure": {"background": p["background"], "borderwidth": 0},
                      "layout": [("Frame.border", {"sticky": "nswe"})]},
        "TNotebook.Tab": {
            "configure": {"padding": (10, 4), "font": "PdfBody", "background": p["background"], "foreground": p["muted"]},
            # Clam otherwise replaces this padding when a tab is selected.
            "map": {"padding": [],
                    "background": [("selected", p["surface"]), ("active", p["hover"])],
                    "foreground": [("disabled", p["disabled"]), ("selected", p["foreground"])]},
        },
        "Workspace.TNotebook": {"configure": {"borderwidth": 0, "tabmargins": (8, 4, 0, 3)}},
        "WorkspaceBody.TNotebook": {"configure": {"borderwidth": 0, "tabmargins": 0}},
        "WorkspaceBody.TNotebook.Tab": {"layout": [("null", {"sticky": ""})],
                                       "configure": {"padding": (0, 0), "borderwidth": 0}},
        "SettingsPanel.TNotebook": {"configure": {"tabposition": "wn", "tabmargins": (0, 0, 12, 0),
                                                  "borderwidth": 0}},
        "SettingsPanel.TNotebook.Tab": {"configure": {"padding": (12, 9), "font": "PdfBody"},
                                       "map": {"padding": []}},
        "Workspace.TNotebook.Tab": {
            "configure": {"padding": (12, 5), "background": p["background"], "foreground": p["muted"],
                          "borderwidth": 0, "font": "PdfBody"},
            "map": {"padding": [],
                    "background": [("disabled", p["background"]), ("selected", p["surface"]),
                                   ("active", p["hover"])],
                    "foreground": [("disabled", p["disabled"]), ("selected", p["foreground"])],
                    "focuscolor": [("focus", p["accent"])]},
        },
        "TButton": {"configure": {"padding": (6, 3), "background": p["surface"], "foreground": p["foreground"]},
                    "map": {"background": button_background, "foreground": disabled,
                            "bordercolor": control_border}},
        "TMenubutton": {"configure": {"padding": (6, 3), "background": p["surface"],
                                        "foreground": p["foreground"], "arrowcolor": p["foreground"]},
                        "map": {"background": button_background, "foreground": disabled,
                                "bordercolor": control_border, "arrowcolor": disabled}},
        "Accent.TButton": {
            "configure": {"background": p["action"], "foreground": p["action_foreground"],
                          "bordercolor": p["action"], "focuscolor": p["action_foreground"]},
            "map": {"background": [("disabled", p["background"]), ("pressed", p["accent_active"]),
                                   ("active", p["accent_active"])],
                    "foreground": [("disabled", p["disabled"]), ("!disabled", p["action_foreground"])],
                    "bordercolor": [("disabled", p["border"]), ("focus", p["action_foreground"]),
                                    ("!disabled", p["action"])]},
        },
        "TEntry": {"configure": {"padding": (5, 2), "borderwidth": 1, "relief": "solid",
                                  "fieldbackground": p["input_background"],
                                  "foreground": p["foreground"], "insertcolor": p["foreground"],
                                  "bordercolor": p["edge"], "lightcolor": p["edge"], "darkcolor": p["edge"]},
                   "map": {"foreground": disabled, "fieldbackground": [("disabled", p["background"])],
                           "bordercolor": control_border, "lightcolor": control_border,
                           "darkcolor": control_border}},
        "TCombobox": {
            "configure": {"padding": (5, 2), "borderwidth": 1, "relief": "solid",
                          "fieldbackground": p["input_background"],
                          "background": p["surface"], "foreground": p["foreground"], "arrowcolor": p["foreground"],
                          "bordercolor": p["edge"], "lightcolor": p["edge"], "darkcolor": p["edge"]},
            "map": {"foreground": disabled,
                    "bordercolor": control_border,
                    "lightcolor": control_border, "darkcolor": control_border,
                    "background": [("disabled", p["background"]), ("hover", p["hover"])],
                    "arrowcolor": [("disabled", p["disabled"]), ("hover", p["accent"])],
                    "fieldbackground": [("disabled", p["background"]), ("readonly", p["input_background"])],
                    "selectbackground": [("readonly", p["selected_background"])],
                    "selectforeground": [("readonly", p["selected_foreground"])]},
        },
        "TScrollbar": {"configure": {"background": p["surface"], "troughcolor": p["surface"],
                                      "arrowcolor": p["muted"], "bordercolor": p["surface"],
                                      "lightcolor": p["surface"], "darkcolor": p["surface"],
                                      "gripcount": 0, "arrowsize": 14},
                       "map": {"background": [("active", p["hover"])],
                               "arrowcolor": [("disabled", p["surface"])]}},
        "TPanedwindow": {"configure": {"background": p["background"]}},
        "Treeview": {
            "configure": {"rowheight": rowheight, "font": "PdfBody", "background": p["surface"],
                          "fieldbackground": p["surface"], "foreground": p["foreground"], "borderwidth": 1,
                          **{edge: p["surface"] for edge in ("bordercolor", "lightcolor", "darkcolor")}},
            "map": {"background": [("selected", p["selected_background"])],
                    "foreground": [("selected", p["selected_foreground"]), ("disabled", p["disabled"])],
                    **{edge: [("focus", p["accent"])] for edge in ("bordercolor", "lightcolor", "darkcolor")}},
        },
        "Review.Treeview": {"configure": {"rowheight": rowheight}},
        "BookMarker.TLabel": {"configure": {"foreground": p["accent"], "padding": (0, 0)}},
        "BookList.Treeview": {"configure": {"rowheight": rowheight + round(10 * scale / 100)}},
        "BookList.Treeview.Heading": {"configure": {"padding": (3, 5), "background": p["chapter"],
                                                     "foreground": p["muted"]}},
        "BookTable.Treeview": {"configure": {"rowheight": rowheight + round(6 * scale / 100)}},
        "Treeview.Heading": {"configure": {"padding": (6, 4), "relief": "flat", "borderwidth": 0,
                                            "font": "PdfOutlineTitle", "background": p["heading"], "foreground": p["foreground"]},
                             "map": {"background": [("active", p["hover"])]}},
    }
    settings["Primary.TButton"] = dict(settings["Accent.TButton"])
    settings["Command.TMenubutton"] = {"configure": {
        "padding": (8, 5), "font": "PdfBody", "foreground": p["masthead_text"]}}
    settings["Caption.TButton"] = {"configure": {
        "padding": (4, 1), "foreground": p["masthead_text"]},
        "map": {"foreground": [("selected", p["selected_foreground"])]}}
    for role, ink in (("Write", "write_ink"), ("Review", "review_ink"), ("Settings", "selected_foreground")):
        settings[role + ".Navigation.TButton"] = {
            "configure": {"padding": (10, 3), "foreground": p["masthead_text"]},
            "map": {"foreground": [("selected", p[ink])]}}
    settings["Pending.Secondary.TButton"] = {"map": {"foreground": [("disabled", p["disabled"]), ("!disabled", p["pending"])]}}
    settings["Invalid.TEntry"] = {
        "configure": {"bordercolor": p["error"], "lightcolor": p["error"], "darkcolor": p["error"]},
        "map": {option: [("disabled", p["border"]), ("!disabled", p["error"])]
                for option in ("bordercolor", "lightcolor", "darkcolor")},
    }
    # Quiet auxiliary commands keep the same geometry and keyboard treatment
    # as the original controls; hover and focus still have an explicit edge.
    for name in ("Secondary.TButton", "Secondary.TMenubutton"):
        settings[name] = {
            "configure": {"background": p["background"], "foreground": p["foreground"],
                          "bordercolor": p["border"], "lightcolor": p["border"],
                          "darkcolor": p["border"]},
            "map": {"background": button_background, "foreground": disabled,
                    "bordercolor": control_border, "lightcolor": control_border,
                    "darkcolor": control_border},
        }
    settings["Document.TMenubutton"] = {
        "configure": {"background": p["masthead"], "foreground": p["masthead_text"],
                      "arrowcolor": p["masthead_text"], "bordercolor": p["border"],
                      "focuscolor": p["accent"]},
        "map": {"background": button_background, "foreground": disabled, "arrowcolor": disabled,
                "bordercolor": control_border},
    }
    settings["Document.TButton"] = dict(settings["Document.TMenubutton"])
    settings["BookmarkSpine.TFrame"] = {"configure": {"background": p["ribbon"]}}
    for role, tint, ink in (("Write", "document_bar", "write_ink"), ("Review", "review_bar", "review_ink")):
        settings[role + ".DocumentBar.TFrame"] = {"configure": {"background": p[tint]}}
        settings[role + ".DocumentTitle.TLabel"] = {"configure": {"background": p[tint], "foreground": p[ink]}}
        settings[role + ".DocumentName.TLabel"] = {"configure": {"background": p[tint], "foreground": p["document_text"]}}
        settings[role + ".Rule.TFrame"] = {"configure": {"background": p[ink]}}
    for name in ("TCheckbutton", "TRadiobutton"):
        settings[name] = {"configure": {"padding": (2, 2), "background": p["background"],
                                         "foreground": p["foreground"], "indicatorbackground": p["input_background"],
                                         "indicatorforeground": p["checkmark"]},
                          "map": {"foreground": disabled, "background": [("active", p["background"])],
                                  "indicatorbackground": [("selected", p["action"])]}}
    for orientation in ("Horizontal", "Vertical"):
        settings[orientation + ".TProgressbar"] = {
            "configure": {"background": p["accent"], "troughcolor": p["input_background"], "bordercolor": p["border"]}}
    settings["Review.Horizontal.TProgressbar"] = {
        "configure": {"thickness": max(4, round(4 * scale / 100)), "borderwidth": 0,
                      "troughcolor": p["chapter"], "background": p["accent"],
                      "lightcolor": p["accent"], "darkcolor": p["accent"]}}
    if scale != 100:
        for definition in settings.values():
            configure = definition.get("configure", {})
            if "padding" in configure:
                configure["padding"] = tuple(round(value * scale / 100) for value in configure["padding"])
    for name, definition in settings.items():
        if name.endswith(("TButton", "TMenubutton")) and "padding" in definition.get("configure", {}):
            x, y = definition["configure"]["padding"]
            # Each role keeps its own width when pressed, including after changing font size.
            definition.setdefault("map", {})["padding"] = [("pressed", "!disabled", (x, y + 1, x, y - 1))]
    return settings


def _checkbutton_images(root, palette, size, existing=None):
    """Draw a scalable tick; clam's inherited indicator draws an ambiguous X."""
    images = {}
    edge = max(1, round(size / 16))
    for state in ("unselected", "selected", "alternate", "disabled_unselected", "disabled_selected", "disabled_alternate"):
        disabled = state.startswith("disabled_")
        checked = state.endswith("selected") and not state.endswith("unselected")
        alternate = state.endswith("alternate")
        border = palette["disabled"] if disabled else palette["accent"] if checked or alternate else palette["muted"]
        if checked or alternate:
            fill = border if disabled else palette["action"]
        else:
            fill = palette["background"] if disabled else palette["input_background"]
        mark = palette["background"] if disabled else palette["checkmark"]
        rows = []
        for y in range(size):
            row = []
            for x in range(size):
                color = palette["background"]
                if edge <= x < size - edge and edge <= y < size - edge:
                    color = border
                    if 2 * edge <= x < size - 2 * edge and 2 * edge <= y < size - 2 * edge:
                        color = fill
                        u, v = x / (size - 1), y / (size - 1)
                        if (checked and ((.20 <= u <= .44 and abs(v - u - .24) <= .075) or
                                         (.38 <= u <= .82 and abs(v + u - 1.10) <= .075)) or
                                alternate and .25 <= u <= .75 and abs(v - .5) <= .06):
                            color = mark
                row.append(color)
            rows.append("{" + " ".join(row) + "}")
        image = existing[state] if existing is not None else tk.PhotoImage(master=root, width=size, height=size)
        image.configure(width=size, height=size)
        image.blank()
        image.put(" ".join(rows))
        images[state] = image
    return images


def book_status_icons(tree, line_height):
    """Center each status mark on the single line of the book row."""
    theme = ttk.Style(tree).theme_use().removeprefix("pdf_")
    palette = PALETTES[theme]
    size = max(6, round(line_height * .36))
    gutter = size + 7
    icons = {}
    for tag, color in (("book_neutral", "disabled"), ("book_pending", "pending"),
                       ("book_busy", "accent"), ("book_done", "success"), ("book_error", "error")):
        image = tk.PhotoImage(master=tree, width=gutter, height=line_height)
        top = (line_height - size) // 2
        for y in range(size):
            edge = round(size / 2 - math.sqrt((size / 2)**2 - (y + .5 - size / 2)**2))
            image.put(palette[color], to=(2 + edge, top + y, 2 + size - edge, top + y + 1))
        icons[tag] = image
    return icons


def _rounded_face(owner, fill, outline, thickness, backdrop, inset=(0, 0), tile=(64, 28), radius=4,
                  *, solid_corners=False):
    """Keep corners small and the solid centre wide for Tk's tiled painting."""
    size = max(13, 2 * radius + 3)
    radius = min(radius, size / 2 - max(inset))
    inside, rim, ground = (bytes.fromhex(color[1:]) for color in (fill, outline, backdrop))
    rows = []
    for y in range(size):
        row = bytearray()
        for x in range(size):
            dx = abs(x + .5 - size / 2) - (size / 2 - inset[0] - radius)
            dy = abs(y + .5 - size / 2) - (size / 2 - inset[1] - radius)
            distance = math.hypot(max(dx, 0), max(dy, 0)) + min(max(dx, dy), 0) - radius
            alpha = min(1, max(0, .5 - distance))
            inner = min(1, max(0, .5 - distance - thickness))
            blend = inner / alpha if alpha else 0
            # Antialias the rim against the local surface at creation time.
            # Binary transparency preserves corners and avoids per-paint alpha blending.
            row.extend(round(g + (a + (b - a) * blend - g) * alpha) for g, a, b in zip(ground, rim, inside))
            row.append(255 if solid_corners or alpha else 0)
        middle = 4 * (size // 2)
        rows.append(b"\0" + row[:middle] + row[middle:middle + 4] * (tile[0] - size + 1) + row[middle + 4:])

    def chunk(tag, data):
        return struct.pack(">I", len(data)) + tag + data + struct.pack(">I", zlib.crc32(tag + data))

    middle = size // 2
    pixels = b"".join(rows[:middle] + [rows[middle]] * (tile[1] - size + 1) + rows[middle + 1:])
    header = struct.pack(">IIBBBBB", *tile, 8, 6, 0, 0, 0)
    png = b"\x89PNG\r\n\x1a\n" + chunk(b"IHDR", header) + chunk(b"IDAT", zlib.compress(pixels)) + chunk(b"IEND", b"")
    return tk.PhotoImage(master=owner, data=png, format="png")


def _intro_art(owner, palette, role):
    """Small opaque image shared by all intake headers of this theme."""
    p = palette
    write = role == "Write"
    base = p["document_bar" if write else "review_bar"]
    end = p["write_end" if write else "review_end"]
    ink = p["write_ink" if write else "review_ink"]
    start_rgb, end_rgb = (bytes.fromhex(c[1:]) for c in (base, end))
    width, height = 216, 74
    # The left edge meets a flat tint. Crop one shifted scanline per row.
    ramp = bytearray()
    for x in range(width + height):
        t = max(0, min(1, (x - height) / (width - height)))
        t = t * t * (3 - 2 * t)
        ramp.extend(round(a + (b - a) * t) for a, b in zip(start_rgb, end_rgb))
    rows = [ramp[y*3:(y+width)*3] for y in range(height)]
    image = tk.PhotoImage(master=owner, format="PPM",
                          data=f"P6\n{width} {height}\n255\n".encode() + b"".join(rows))
    def rect(x, y, w, h, color):
        image.put(color, to=(x, y, x+w, y+h))

    if write:
        # A closed volume, a ribbon and the paper edge of the next volume.
        rect(135, 21, 45, 44, ink)
        rect(137, 23, 41, 40, p["surface"])
        rect(130, 15, 45, 45, end)
        rect(125, 10, 46, 45, ink)
        rect(130, 10, 1, 45, end)
        rect(154, 10, 7, 16, p["surface"])
        for i in range(3):
            rect(154+i, 26, 1, 3-i, p["surface"])
            rect(160-i, 26, 1, 3-i, p["surface"])
        rect(136, 34, 21, 2, base)
        rect(136, 40, 13, 1, base)
    else:
        # Indented entries on a proof sheet echo the directory tree.
        rect(141, 17, 39, 47, ink)
        rect(143, 19, 35, 43, base)
        rect(125, 9, 46, 49, ink)
        rect(127, 11, 42, 45, p["surface"])
        rect(133, 17, 22, 3, ink)
        rect(159, 10, 6, 12, p["ribbon"])
        for i in range(2):
            rect(159+i, 22, 1, 2-i, p["ribbon"])
            rect(164-i, 22, 1, 2-i, p["ribbon"])
        rect(134, 27, 1, 21, end)
        for y, length in ((27, 18), (37, 12), (47, 16)):
            rect(134, y, 6, 1, ink)
            rect(144, y-1, length, 2, ink)
    return image


def _sheet_edges(owner, p):
    """Render only the edges. A native Tk fill covers the large centre."""
    from PIL import Image, ImageDraw, ImageFilter

    side, scale = 48, 3
    size = (side * scale, side * scale)
    background = Image.new("RGB", size, p["background"])
    mask = Image.new("L", size)
    ImageDraw.Draw(mask).rounded_rectangle((3*scale, 4*scale, 45*scale-1, 46*scale-1),
                                           radius=12*scale, fill=46)
    background.paste("#17241f", (0, 0, *size), mask.filter(ImageFilter.GaussianBlur(1.6*scale)))
    ImageDraw.Draw(background).rounded_rectangle((3*scale, 2*scale, 45*scale-1, 44*scale-1),
                                                radius=12*scale, fill=p["surface"])
    pixels = background.resize((side, side), Image.Resampling.LANCZOS)
    def photo(image):
        return tk.PhotoImage(master=owner, format="PPM",
                             data=f"P6\n{image.width} {image.height}\n255\n".encode() + image.tobytes())

    def cap(y0, y1):
        # Widen the constant strip so Tk needs few blits even on a large monitor.
        band = Image.new("RGB", (256, y1-y0))
        band.paste(pixels.crop((0, y0, 17, y1)), (0, 0))
        band.paste(pixels.crop((24, y0, 25, y1)).resize((222, y1-y0)), (17, 0))
        band.paste(pixels.crop((side-17, y0, side, y1)), (239, 0))
        return photo(band)

    return {"top": cap(0, 16), "bottom": cap(29, side),
            "left": photo(pixels.crop((0, 24, 4, 25)).resize((4, 192))),
            "right": photo(pixels.crop((44, 24, side, 25)).resize((4, 192)))}


def _control_elements(owner, theme_name, palette, settings):
    """Install visual elements once per theme. Widgets retain their Tk bindings."""
    p = palette
    images = {}
    elements = {}
    rim = []
    for side, image in _sheet_edges(owner, p).items():
        name = "PdfSheet." + side
        images[name] = image
        horizontal = side in ("top", "bottom")
        stretch = "ew" if horizontal else "ns"
        elements[name] = {"element create": ("image", image, {
            "border": (17, 0, 17, 0) if horizontal else 0, "sticky": stretch,
            "height": image.height() if horizontal else 1, "width": 1 if horizontal else image.width()})}
        rim.append((name, {"side": side, "sticky": stretch}))
    settings["Sheet.TFrame"]["layout"] = [("null", {"sticky": "nswe", "children": rim})]
    for role in ("Write", "Review"):
        name = role + ".intakeArt"
        images[name] = _intro_art(owner, p, role)
        elements[name] = {"element create": ("image", images[name], {"sticky": "e"})}
        settings[role + ".Art.TFrame"] = {"layout": [(name, {"sticky": "e"})]}

    def face(fill, edge, width=1, radius=4, on="background"):
        key = (fill, edge, width, radius, on)
        if key not in images:
            # ttk paints the widget's own square fill beneath an image. Bake
            # the surrounding surface into the corner to avoid stray dark pixels.
            images[key] = _rounded_face(owner, p[fill], p[edge], width, p[on], radius=radius, solid_corners=True)
        return images[key]

    def add_face(name, fill, edge, hover, pressed, focus, *, hover_edge="accent", pressed_edge=None,
                 radius=7, on="background"):
        normal = face(fill, edge, radius=radius, on=on)
        states = [("disabled", face("background", "border", radius=radius, on=on)),
                  ("pressed", face(pressed, pressed_edge or focus, radius=radius, on=on)),
                  ("focus", face(fill, focus, 2, radius, on)),
                  ("active", face(hover, hover_edge, radius=radius, on=on)),
                  ("hover", face(hover, hover_edge, radius=radius, on=on))]
        elements[name] = {"element create": ("image", normal, *states,
                                              {"border": radius + 1, "padding": 2, "width": 17, "height": 17, "sticky": "nsew"})}

    add_face("PdfButton.face", "surface", "border", "hover", "chapter", "accent")
    add_face("PdfZoom.face", "surface", "surface", "hover", "chapter", "accent", on="surface")
    elements["PdfZoom.group"] = {"element create": ("image", face("surface", "border", radius=8, on="masthead"),
                                                     {"border": 9, "padding": 2, "width": 19, "height": 19, "sticky": "nsew"})}
    settings["Zoom.TFrame"]["layout"] = [("PdfZoom.group", {"sticky": "nsew"})]
    add_face("PdfQuiet.face", "background", "background", "hover", "chapter", "accent")
    add_face("PdfPrimary.face", "action", "action", "accent_active", "accent_active",
             "action_foreground", pressed_edge="accent_active")
    add_face("PdfDocument.face", "masthead", "masthead", "hover", "chapter", "accent")
    add_face("PdfCommand.face", "masthead", "masthead", "hover", "selected_background", "accent",
             on="masthead")
    add_face("PdfReview.face", "review_bar", "review_bar", "hover", "selected_background", "accent",
             on="review_bar")
    add_face("PdfInput.field", "input_background", "edge", "input_background", "input_background", "accent")
    add_face("PdfSheetInput.field", "input_background", "edge", "input_background", "input_background", "accent",
             on="surface")
    add_face("PdfInvalid.field", "input_background", "error", "input_background", "input_background", "error",
             hover_edge="error")

    elements["PdfToolbar.surface"] = {"element create": ("image", face("masthead", "masthead", 0, 8),
        {"border": 9, "padding": 0, "sticky": "nsew"})}
    settings["Toolbar.TFrame"]["layout"] = [("PdfToolbar.surface", {"sticky": "nsew"})]

    def chevron(color, opened=False):
        icon = tk.PhotoImage(master=owner, width=17, height=8)
        for x in range(7):
            offset = min(x, 6 - x)
            y = 4 - offset if opened else 2 + offset
            icon.put(color, to=(5 + x, y, 6 + x, y + 2))
        return icon

    arrow = chevron(p["foreground"])
    disabled_arrow = chevron(p["disabled"])
    open_arrow = chevron(p["accent"], opened=True)
    images.update(arrow=arrow, disabled_arrow=disabled_arrow, open_arrow=open_arrow)
    elements["PdfSelect.downarrow"] = {"element create": (
        "image", arrow, ("disabled", disabled_arrow), ("pressed", open_arrow), {"sticky": ""})}
    right = tk.PhotoImage(master=owner, width=17, height=10)
    for y in range(7):
        x = 6 + min(y, 6-y)
        right.put(p["foreground"], to=(x, y+1, x+2, y+2))
    images["disclosure_closed"] = right
    elements["PdfDisclosure.arrow"] = {"element create": (
        "image", right, ("selected", arrow), {"sticky": ""})}
    for prefix, element in (("", "PdfQuiet.face"), ("Bar.", "PdfCommand.face"),
                            ("Review.", "PdfReview.face"), ("Paper.", "PdfZoom.face")):
        settings[prefix + "Disclosure.TButton"] = {"layout": [(element, {"sticky": "nsew", "children": [
            ("Button.padding", {"sticky": "nsew", "children": [
                ("PdfDisclosure.arrow", {"side": "left"}), ("Button.label", {"side": "left"})]})]})]}
    def pin_icon(color, filled):
        icon = tk.PhotoImage(master=owner, width=15, height=17)
        for x, y, w, h in ((4, 2, 7, 2), (5, 4, 1, 4), (9, 4, 1, 4),
                           (4, 8, 7, 1), (3, 9, 9, 2), (7, 11, 1, 4)):
            icon.put(color, to=(x, y, x+w, y+h))
        if filled:
            icon.put(color, to=(6, 4, 9, 8))
        return icon
    images["pin_off"] = pin_icon(p["masthead_text"], False)
    images["pin_on"] = pin_icon(p["selected_foreground"], True)
    elements["PdfCaption.pin"] = {"element create": (
        "image", images["pin_off"], ("selected", images["pin_on"]), {"sticky": ""})}
    elements["PdfCaption.face"] = {"element create": (
        "image", face("masthead", "masthead", 0, on="masthead"),
        ("pressed", face("hover", "accent", on="masthead")),
        ("active", face("hover", "edge", on="masthead")),
        ("selected", face("selected_background", "selected_background", on="masthead")),
        {"border": 5, "sticky": "nsew"})}
    settings["Caption.TButton"]["layout"] = [("PdfCaption.face", {"sticky": "nsew", "children": [
        ("Button.padding", {"children": [("PdfCaption.pin", {"side": "left"}),
                                          ("Button.label", {"side": "left"})]})]})]
    for name, element in (("TButton", "PdfButton.face"), ("Zoom.TButton", "PdfZoom.face"),
                          ("Bar.TButton", "PdfCommand.face"),
                          ("Bar.Secondary.TMenubutton", "PdfCommand.face"),
                          ("Command.TMenubutton", "PdfCommand.face"),
                          ("Sheet.TButton", "PdfZoom.face"),
                          ("Secondary.TButton", "PdfQuiet.face"),
                          ("Accent.TButton", "PdfPrimary.face"), ("Primary.TButton", "PdfPrimary.face"),
                          ("Document.TButton", "PdfDocument.face"), ("TMenubutton", "PdfButton.face"),
                          ("Secondary.TMenubutton", "PdfQuiet.face"), ("Document.TMenubutton", "PdfDocument.face")):
        menu = name.endswith("TMenubutton")
        prefix = "Menubutton" if menu else "Button"
        children = [("PdfSelect.downarrow", {"side": "right", "sticky": ""})] if menu else []
        children.append((prefix + ".label", {"sticky": "nsew", "expand": True}))
        settings.setdefault(name, {})["layout"] = [(element, {"sticky": "nsew", "children": [
            (prefix + ".padding", {"sticky": "nsew", "children": children})]})]

    for name, prefix, element in (("TEntry", "Entry", "PdfInput.field"),
                                  ("Sheet.TEntry", "Entry", "PdfSheetInput.field"),
                                  ("Sheet.TCombobox", "Combobox", "PdfSheetInput.field"),
                                  ("Invalid.TEntry", "Entry", "PdfInvalid.field"),
                                  ("TCombobox", "Combobox", "PdfInput.field")):
        children = [("PdfSelect.downarrow", {"side": "right", "sticky": "ns"})] if prefix == "Combobox" else []
        children.append((prefix + ".padding", {"sticky": "nsew", "children": [
            (prefix + ".textarea", {"sticky": "nsew"})]}))
        settings.setdefault(name, {})["layout"] = [(element, {"sticky": "nsew", "children": children})]

    def strip(name, color, height, width=192):
        image = tk.PhotoImage(master=owner, width=width, height=height)
        if color is not None:
            image.put(color, to=(0, 0, width, height))
        images[name] = image
        return image

    # An empty idle image lets Tk skip the native paint for every unselected row.
    # The explicit element width keeps the rail stationary across focus changes.
    elements["PdfSelection.line"] = {"element create": (
        "image", strip("row_idle", None, 0, 0), ("selected", strip("row_mark", p["accent"], 64, 3)),
        {"width": 3, "height": 1, "sticky": "nswe"})}
    settings["Treeview.Row"] = {"layout": [("Treeitem.row", {"sticky": "nswe", "children": [
        ("PdfSelection.line", {"side": "left", "sticky": "ns"})]})]}

    # A single inset tile per theme separates adjacent selections. Keep the
    # original Treeview hit area, including the small gap between painted rows.
    # A long selection should stay quieter than the active outline entry.
    tint = {"pdf_light": "#e7f0fb", "pdf_dark": "#30455f", "pdf_eye_care": "#c9dfce"}[theme_name]
    images["book_selected"] = _rounded_face(
        owner, tint, tint, 0, p["surface"],
        inset=(1, 2), radius=6, solid_corners=True)
    elements["PdfBook.selection"] = {"element create": (
        "image", strip("book_idle", None, 28, 64), ("selected", images["book_selected"]),
        {"border": 8, "height": 1, "width": 1, "sticky": "nswe"})}
    for style in ("BookList.Treeview", "BookTable.Treeview"):
        settings[style + ".Row"] = {"layout": [
            ("Treeitem.row", {"sticky": "nswe", "children": [
                ("PdfBook.selection", {"sticky": "nswe"})]})]}
    # The flat title column needs no disclosure control. Only the status cell draws the dot.
    settings["BookList.Treeview.Item"] = {"configure": {"padding": (3, 0, 5, 0)}, "layout": [
        ("Treeitem.padding", {"sticky": "nswe", "children": [
            ("Treeitem.text", {"sticky": "nswe"})]})]}
    settings["BookList.Treeview.Cell"] = {"layout": [
        ("Treeitem.image", {"side": "left", "sticky": ""}),
        ("Treeitem.text", {"sticky": "nswe"})]}

    line = strip("underline", p["accent"], 3)
    idle = strip("empty_line", None, 3)
    elements["PdfTab.line"] = {"element create": ("image", idle, ("selected", line), {"width": 1, "sticky": "ew"})}
    elements["PdfTab.tab"] = {"element create": ("image", face("background", "background"),
        ("disabled", face("background", "background")), ("focus", face("surface", "accent", 2)),
        ("selected", face("surface", "surface")),
        ("active", face("hover", "hover")), {"border": 5, "padding": 1, "width": 13, "height": 13, "sticky": "nsew"})}
    elements["PdfWorkspace.tab"] = {"element create": ("image", face("background", "background"),
        ("disabled", face("background", "background")), ("focus", face("surface", "accent", 2, 9)),
        ("selected", face("surface", "edge", radius=9)), ("active", face("hover", "hover", radius=9)),
        {"border": 10, "padding": (2, 2, 2, 3), "width": 21, "height": 21, "sticky": "nsew"})}
    elements["PdfWorkspace.line"] = {"element create": (
        "image", strip("segment_idle", None, 2, 28), ("selected", strip("segment_mark", p["accent"], 2, 28)),
        {"sticky": ""})}
    for role in ("Source", "Target"):
        tint, ink = role.lower() + "_tint", role.lower() + "_ink"
        element = "Pdf" + role + "Page.face"
        elements[element] = {"element create": (
            "image", face("surface", "surface", radius=7, on="surface"),
            ("disabled", face("surface", "surface", radius=7, on="surface")),
            ("focus", "selected", face(tint, "accent", 2, 7, "surface")),
            ("pressed", face(tint, ink, radius=7, on="surface")),
            ("selected", face(tint, tint, radius=7, on="surface")),
            ("focus", face("surface", "accent", 2, 7, "surface")),
            ("active", face("hover", "edge", radius=7, on="surface")),
            {"border": 8, "padding": 2, "width": 17, "height": 17, "sticky": "nsew"})}
        settings[role + ".Diff.TLabel"] = {"configure": {"foreground": p[ink], "background": p[tint]}}
        settings[role + ".PageView.TButton"] = {
            "map": {"foreground": [("disabled", p["disabled"]), ("selected", p[ink])]},
            "layout": [(element, {"sticky": "nsew", "children": [
                ("PdfWorkspace.line", {"side": "bottom", "sticky": ""}),
                ("Button.padding", {"sticky": "nsew", "children": [("Button.label", {"sticky": ""})]})]})]}
    elements["PdfSettings.rail"] = {"element create": (
        "image", strip("section_idle", None, 14, 3), ("selected", strip("section_mark", p["accent"], 14, 3)),
        {"sticky": ""})}
    elements["PdfSettings.section"] = {"element create": (
        "image", face("background", "background", 0, 7),
        ("focus", face("selected_background", "accent", 2, 7)),
        ("selected", face("selected_background", "selected_background", 0, 7)),
        ("active", face("hover", "hover", 0, 7)), {"border": 8, "sticky": "nsew"})}
    settings["SettingsPanel.TNotebook.Tab"]["layout"] = [("PdfSettings.section", {"sticky": "nsew", "children": [
        ("PdfSettings.rail", {"side": "left", "sticky": ""}),
        ("Notebook.padding", {"sticky": "nsew", "children": [("Notebook.label", {"sticky": "w"})]})]})]
    # Three static silhouettes share the native button's hover/focus/press
    # states. Theme changes select cached images and never rerasterise on hover.
    symbols = {
        "Write": ((2, 2, 4, 15), (4, 2, 14, 4), (12, 4, 14, 15), (4, 13, 12, 15),
                  (7, 3, 10, 8), (7, 8, 8, 9), (9, 8, 10, 9)),
        "Review": ((2, 2, 8, 5), (3, 5, 5, 14), (5, 7, 9, 8), (5, 12, 9, 13),
                   (9, 6, 15, 9), (9, 11, 15, 14)),
        "Settings": ((1, 4, 16, 5), (5, 2, 8, 7), (1, 11, 16, 12), (10, 9, 13, 14)),
    }
    for role, tint, ink in (("Write", "document_bar", "write_ink"), ("Review", "review_bar", "review_ink"),
                            ("Settings", "selected_background", "selected_foreground")):
        name = role + ".Navigation"
        icon = images[name] = tk.PhotoImage(master=owner, width=21, height=17)
        for rect in symbols[role]:
            icon.put(p[ink], to=rect)
        elements[name + ".icon"] = {"element create": ("image", icon, {"sticky": "w"})}
        elements[name + ".face"] = {"element create": (
            "image", face("masthead", "masthead", 0, 7, "masthead"),
            ("focus", "selected", face(tint, "accent", 2, 7, "masthead")),
            ("focus", face("masthead", "accent", 2, 7, "masthead")),
            ("pressed", face(tint, ink, 1, 7, "masthead")), ("selected", face(tint, tint, 0, 7, "masthead")),
            ("active", face("hover", "hover", 0, 7, "masthead")), {"border": 8, "sticky": "nsew"})}
        settings[name + ".TButton"]["layout"] = [(name + ".face", {"sticky": "nsew", "children": [
                ("PdfWorkspace.line", {"side": "bottom", "sticky": ""}),
                ("Button.padding", {"sticky": "nsew", "children": [
                    (name + ".icon", {"side": "left"}), ("Button.label", {"sticky": "w"})]})]})]
    for name, tab, marker, sticky in (("TNotebook.Tab", "PdfTab.tab", "PdfTab.line", "ew"),
                                       ("Workspace.TNotebook.Tab", "PdfWorkspace.tab", "PdfWorkspace.line", "")):
        settings[name]["layout"] = [(tab, {"sticky": "nsew", "children": [
            (marker, {"side": "bottom", "sticky": sticky}),
            ("Notebook.padding", {"sticky": "nsew", "children": [("Notebook.label", {"sticky": ""})]})]})]
    for name, color in (("PdfReview.trough", p["chapter"]), ("PdfReview.pbar", p["accent"])):
        elements[name] = {"element create": ("image", strip(name, color, 4), {"width": 1, "sticky": "nsew"})}
    settings["Review.Horizontal.TProgressbar"]["layout"] = [("PdfReview.trough", {"sticky": "ew", "children": [
        ("PdfReview.pbar", {"side": "left", "sticky": "ns"})]})]
    # The transparent sides are part of the thumb, so the slim rail retains
    # its full drag target. The default Tk layout still handles arrows and track.
    for orientation, inset, tile in (("Vertical", (4, 0), (13, 96)), ("Horizontal", (0, 4), (96, 13))):
        for token in ("edge", "muted", "accent"):
            images[orientation, token] = _rounded_face(owner, p[token], p[token], 0, p["surface"], inset, tile)
        track = strip(orientation + ".empty_thumb", p["surface"], tile[1], tile[0])
        elements[orientation + ".Scrollbar.thumb"] = {"element create": (
            "image", images[orientation, "edge"], ("disabled", track), ("pressed", images[orientation, "accent"]),
            ("active", images[orientation, "muted"]), {"border": 6, "width": 13, "height": 13, "sticky": "nsew"})}
    for orientation, sticky, width, height in (("Horizontal", "ew", 192, 1), ("Vertical", "ns", 1, 192)):
        element = orientation + ".Separator.line"
        divider = strip(element, p["border"], height, width)
        elements[element] = {"element create": ("image", divider, {"width": 1, "height": 1, "sticky": "nsew"})}
        settings[orientation + ".TSeparator"] = {"layout": [(element, {"sticky": sticky})]}
    owner.__dict__.setdefault("_pdf_control_images", {})[theme_name] = images
    return {**elements, **settings}


def _reading_fonts(owner, scale):
    """Use a locally installed Chinese UI face and measure real lines at each size."""
    body = tkfont.nametofont("TkDefaultFont", root=owner)
    fonts = owner.__dict__.setdefault("_pdf_workspace_fonts", {})
    if not fonts:
        family = body.actual("family")
        if owner.tk.call("tk", "windowingsystem") == "win32":
            installed = set(tkfont.families(root=owner))
            family = next((face for face in ("Microsoft YaHei UI", "微软雅黑 UI", "Microsoft YaHei", "微软雅黑")
                           if face in installed), family)
        for name in ("PdfBody", "PdfOutlineTitle", "PdfPaneTitle", "PdfWorkspaceTitle"):
            fonts[name] = tkfont.Font(root=owner, name=name, family=family,
                                      weight="normal" if name == "PdfBody" else "bold")
    native = body.cget("size")
    points = native if native > 0 else abs(native) / owner.winfo_fpixels("1p")
    size = max(points, 10 * scale / 100)
    if getattr(owner, "_pdf_font_size", None) == size:
        return owner._pdf_reading_line_height
    for name, factor in (("PdfBody", 1), ("PdfOutlineTitle", 1), ("PdfPaneTitle", 1.18),
                         ("PdfWorkspaceTitle", 1.58)):
        fonts[name].configure(size=round(size * factor))
    owner._pdf_font_size = size
    owner._pdf_reading_line_height = max(fonts[name].metrics("linespace") for name in ("PdfBody", "PdfOutlineTitle"))
    return owner._pdf_reading_line_height


def apply_theme(root, name="light"):
    """Apply a local palette and return it without changing PDF image pixels."""
    if name not in PALETTES:
        raise ValueError("Theme must be 'light', 'dark' or 'eye_care'")
    style = ttk.Style(root)
    owner = root._root()
    scale = getattr(owner, "_pdf_ui_scale", 100)
    line_height = _reading_fonts(owner, scale)
    rowheight = line_height + round(8 * scale / 100)
    palette = PALETTES[name]
    registered = "pdf_" + name
    dimensions = owner.__dict__.setdefault("_pdf_theme_dimensions", {})
    if registered not in dimensions:
        # Keep assets only for themes the reader has opened, shared by both pages.
        images = _checkbutton_images(owner, palette, max(14, line_height))
        settings = _settings(palette, rowheight, scale)
        settings["Checkbutton.indicator"] = {"element create": (
            "image", images["unselected"],
            ("disabled", "selected", images["disabled_selected"]),
            ("disabled", "alternate", images["disabled_alternate"]),
            ("disabled", images["disabled_unselected"]),
            ("selected", images["selected"]), ("alternate", images["alternate"]),
            {"sticky": ""})}
        style.theme_create(registered, parent="clam", settings=_control_elements(owner, registered, palette, settings))
        owner.__dict__.setdefault("_pdf_checkbutton_images", {})[registered] = images
    elif dimensions[registered] != (scale, rowheight):
        style.theme_settings(registered, _settings(palette, rowheight, scale))
        _checkbutton_images(owner, palette, max(14, line_height), owner._pdf_checkbutton_images[registered])
    dimensions[registered] = (scale, rowheight)
    if style.theme_use() != registered:
        style.theme_use(registered)
    # Combobox popdowns are Tk listboxes; the option database is application local.
    for widget_class in ("TEntry", "TCombobox"):
        owner.option_add(f"*{widget_class}.font", "PdfBody")
    for option, value in (("background", palette["input_background"]), ("foreground", palette["foreground"]),
                          ("selectBackground", palette["selected_background"]),
                          ("selectForeground", palette["selected_foreground"]), ("font", "PdfBody")):
        owner.option_add("*TCombobox*Listbox." + option, value)
    return refresh_theme_widgets(root)


def apply_ui_scale(root, scale=100):
    """Scale application fonts/chrome from their initial sizes, independently of PDFs.

    Named fonts are interpreter-local and shared by both pages and child help
    windows. Never alter Tk's system DPI scaling or the window geometry, and
    always calculate from the original sizes to avoid cumulative rounding.
    The caller owns saving this optional preference.
    """
    if type(scale) is not int or scale not in UI_SCALES:
        raise ValueError("UI scale must be 100, 110 or 125")
    owner = root._root()
    baseline = owner.__dict__.get("_pdf_font_baseline")
    if baseline is None:
        baseline = owner._pdf_font_baseline = {
            name: tkfont.nametofont(name, root=owner).cget("size") for name in _SCALED_FONTS
        }
    for name, size in baseline.items():
        # A negative Tk size denotes pixels. Preserve that unit and its sign.
        tkfont.nametofont(name, root=owner).configure(
            size=(1 if size > 0 else -1) * max(1, round(abs(size) * scale / 100)))
    owner._pdf_ui_scale = scale
    theme = ttk.Style(owner).theme_use()
    if theme.startswith("pdf_") and theme.removeprefix("pdf_") in PALETTES:
        apply_theme(owner, theme.removeprefix("pdf_"))
    owner.event_generate("<<AppUIScaleChanged>>", when="tail")
    return scale


def _refresh_combobox_popdown(widget, palette):
    # Tk creates the popup in Tcl, so it has no Python widget wrapper. Traverse
    # existing children through public Tk commands without opening the popup.
    pending = list(widget.tk.splitlist(widget.tk.call("winfo", "children", str(widget))))
    while pending:
        path = pending.pop()
        widget_class = widget.tk.call("winfo", "class", path)
        if widget_class == "Listbox":
            widget.tk.call(path, "configure", "-font", widget.cget("font"), "-background", palette["input_background"],
                           "-foreground", palette["foreground"], "-selectbackground", palette["selected_background"],
                           "-selectforeground", palette["selected_foreground"],
                           "-disabledforeground", palette["disabled"], "-highlightbackground", palette["border"])
        elif widget_class in ("Frame", "ComboboxPopdown"):
            widget.tk.call(path, "configure", "-background", palette["background"])
        pending.extend(widget.tk.splitlist(widget.tk.call("winfo", "children", path)))


WINDOWS_DARK_MENU = "#526074"  # Native submenu arrows are black even on themed menus.


def menu_colors(widget, palette):
    """Keep Windows native menu text legible, including Tk's disabled emboss.

    Tk 8.6 Windows draws a system highlight behind disabled labels regardless
    of disabledforeground. Match the native menu background rather than paint
    that highlight over a dark custom surface. Combobox popdowns are listboxes
    and continue to use the application palette.
    """
    if widget.tk.call("tk", "windowingsystem") == "win32":
        if palette["surface"] == PALETTES["dark"]["surface"] and getattr(widget, "_pdf_command_menu", False):
            last = widget.index("end")
            if last is not None and all(widget.type(i) in ("separator", "tearoff")
                    or str(widget.entrycget(i, "state")) != "disabled" for i in range(last + 1)):
                return {"background": WINDOWS_DARK_MENU, "foreground": palette["foreground"],
                        "activebackground": palette["action"], "activeforeground": palette["action_foreground"],
                        "disabledforeground": palette["disabled"], "selectcolor": palette["foreground"]}
        return {"background": "SystemMenu", "foreground": "SystemMenuText",
                "activebackground": "SystemHighlight", "activeforeground": "SystemHighlightText",
                "disabledforeground": "SystemGrayText", "selectcolor": "SystemMenuText"}
    return {"background": palette["surface"], "foreground": palette["foreground"],
            "activebackground": palette["selected_background"], "activeforeground": palette["selected_foreground"],
            "disabledforeground": palette["disabled"], "selectcolor": palette["foreground"]}


def refresh_command_menu(menu, palette=None):
    if palette is None:
        palette = PALETTES.get(ttk.Style(menu).theme_use().removeprefix("pdf_"))
    if palette is not None:
        colors = menu_colors(menu, palette)
        if getattr(menu, "_pdf_menu_colors", None) != colors:
            menu.configure(**colors)
            menu._pdf_menu_colors = colors


def refresh_theme_widgets(widget):
    """Refresh later-created widgets using the active PDF theme; change no data."""
    theme = ttk.Style(widget).theme_use()
    if not theme.startswith("pdf_") or theme.removeprefix("pdf_") not in PALETTES:
        return None
    palette = PALETTES[theme.removeprefix("pdf_")]
    pending = [widget]
    while pending:
        current = pending.pop()
        if isinstance(current, (tk.Tk, tk.Toplevel)):
            current.configure(background=palette["background"])
        elif isinstance(current, tk.Canvas):
            background = palette["paper_surround"] if current.winfo_name() == "pdf_page_canvas" else palette["surface"]
            current.configure(background=background, highlightbackground=palette["border"],
                              highlightcolor=palette["accent"])
        elif isinstance(current, tk.Text):
            if str(current.cget("font")) in ("TkDefaultFont", "TkTextFont"):
                current.configure(font="PdfBody")
            current.configure(background=palette["input_background"], foreground=palette["foreground"],
                              insertbackground=palette["foreground"], selectbackground=palette["selected_background"],
                              selectforeground=palette["selected_foreground"],
                              inactiveselectbackground=palette["selected_background"],
                              highlightbackground=palette["border"], highlightcolor=palette["accent"])
        elif isinstance(current, tk.Menu):
            refresh_command_menu(current, palette)
        elif isinstance(current, ttk.Treeview):
            current.tag_configure("pending", foreground=palette["pending"])
            current.tag_configure("file_error", foreground=palette["error"])
            current.tag_configure("active_book", foreground=palette["target_ink"], font="PdfOutlineTitle")
            current.tag_configure("book_done", foreground=palette["success"])
            current.tag_configure("book_hover", background=palette["hover"])
            current.tag_configure("context", foreground=palette["context"])
            current.tag_configure("outline_heading", font="PdfOutlineTitle", background=palette["chapter"])
        elif isinstance(current, ttk.Entry):
            if str(current.cget("font")) in ("TkDefaultFont", "TkTextFont"):
                current.configure(font="PdfBody")
            if isinstance(current, ttk.Combobox):
                _refresh_combobox_popdown(current, palette)
        elif isinstance(current, ttk.Label):
            # Migrate only the existing neutral hint colors; preserve semantic
            # labels and any other explicitly chosen business colors/styles.
            label_style = str(current.cget("style"))
            if label_style in ("", "TLabel", "Muted.TLabel"):
                color = str(current.cget("foreground")).lower()
                if color and (label_style == "Muted.TLabel" or color in ("#53616d", "#767676", "#b8c2cf")):
                    current.configure(style="Muted.TLabel", foreground="")
        pending.extend(current.winfo_children())
    return dict(palette)


def _motion_allowed(widget):
    if getattr(widget.winfo_toplevel(), "_reduce_motion", False):
        return False
    if widget.tk.call("tk", "windowingsystem") != "win32":
        return False
    import ctypes
    from ctypes.wintypes import BOOL

    enabled = BOOL()
    # SPI_GETCLIENTAREAANIMATION follows the user's Windows animation preference.
    return bool(ctypes.windll.user32.SystemParametersInfoW(0x1042, 0, ctypes.byref(enabled), 0) and enabled.value)


class DetailTransition:
    """Run one short, interruptible decoration on a mapped widget, with no idle timer."""

    def __init__(self, widget):
        self.widget = widget
        self.timer = self.frame = None
        widget.bind("<Unmap>", self.finish, add="+")
        widget.bind("<Destroy>", self.cancel, add="+")

    def cancel(self, _event=None):
        if self.timer is not None:
            self.widget.after_cancel(self.timer)
        self.timer = self.frame = None

    def finish(self, _event=None):
        frame = self.frame
        self.cancel()
        if frame:
            frame(1.0)

    def play(self, frame, *, duration=.11):
        self.finish()
        if not self.widget.winfo_ismapped() or not _motion_allowed(self.widget):
            frame(1.0)
            return
        self.frame = frame
        started = monotonic()

        def advance():
            t = min(1.0, (monotonic() - started) / duration)
            frame(1 - (1 - t) ** 2)
            if t < 1:
                self.timer = self.widget.after(20, advance)
            else:
                self.timer = self.frame = None

        advance()


def animate_workspace_marker(notebook, transition):
    owner = notebook._root()
    theme = ttk.Style(notebook).theme_use()
    images = getattr(owner, "_pdf_control_images", {}).get(theme, {})
    image = images.get("segment_mark")
    if image is None:
        return
    color = PALETTES[theme.removeprefix("pdf_")]["accent"]
    previous = None

    def draw(progress):
        nonlocal previous
        inset = round(9 * (1 - progress))
        if inset == previous:
            return
        if previous is None and inset:
            image.blank()
        image.put(color, to=(inset, 0, image.width() - inset, image.height()))
        previous = inset

    transition.play(draw)


class ReviewProgressbar(ttk.Progressbar):
    """Ease a visible change in confirmations without delaying the review action."""

    def __init__(self, parent):
        super().__init__(parent, maximum=1, value=0, takefocus=False, style="Review.Horizontal.TProgressbar")
        self._document = None
        self._total = self._target = 0
        self._timer = None
        self.bind("<Unmap>", self._finish)
        self.bind("<Destroy>", self._cancel)

    def _cancel(self, _event=None):
        if self._timer is not None:
            self.after_cancel(self._timer)
            self._timer = None

    def _finish(self, _event=None):
        self._cancel()
        self.configure(value=self._target)

    def set_count(self, document, confirmed, total):
        same_book = self._document == document and self._total == total
        if same_book and self._target == confirmed:
            return
        self._cancel()
        self._document, self._total, self._target = document, total, confirmed
        if not same_book:
            self.configure(maximum=max(1, total), value=confirmed)
            return
        if not self.winfo_ismapped() or not _motion_allowed(self):
            self.configure(value=confirmed)
            return
        initial = float(self.cget("value"))
        started = monotonic()

        def advance():
            elapsed = min(1.0, (monotonic() - started) / .12)
            value = confirmed + (initial - confirmed) * (1 - elapsed) ** 2
            self.configure(value=value)
            self._timer = self.after(20, advance) if elapsed < 1 else None

        advance()


def intake_card(parent, role, title, width):
    edge = ttk.Frame(parent, padding=(15, 13, 15, 16), style="Sheet.TFrame")
    edge.place(relx=.5, rely=.42, anchor="center", relwidth=width)
    capped = False

    def fit_card(event):
        nonlocal capped
        # Let Tk scale the card during a drag. Only switch sizing at the width limit.
        wide = event.width * width > 900
        if wide != capped:
            edge.place_configure(width=900 if wide else "", relwidth="" if wide else width)
            capped = wide

    fit_binding = parent.bind("<Configure>", fit_card, add="+")
    edge.bind("<Destroy>", lambda _e: parent.unbind("<Configure>", fit_binding))
    band = ttk.Frame(edge, style=role + ".DocumentBar.TFrame")
    band.pack(fill="x")
    band.columnconfigure(1, weight=1)
    band.rowconfigure(0, minsize=74)
    heading = ttk.Label(band, text=title, style=role + ".DocumentTitle.TLabel")
    heading.grid(row=0, column=0, sticky="w", padx=18, pady=10)
    art = ttk.Frame(band, width=216, height=74, style=role + ".Art.TFrame", takefocus=False)
    art.grid(row=0, column=1, sticky="e")
    body = ttk.Frame(edge, padding=(18, 12, 18, 16), style="Paper.TFrame")
    body.pack(fill="x")
    return body, heading


def workspace_header(parent, title, role):
    header = ttk.Frame(parent, padding=(16, 7), style=role + ".DocumentBar.TFrame")
    header.pack(fill="x")
    rule = ttk.Frame(parent, height=2)
    rule.pack(fill="x")
    ttk.Frame(rule, style=role + ".Rule.TFrame").place(x=16, width=36, relheight=1)
    header.columnconfigure(1, weight=1)
    ttk.Label(header, text=title, style=role + ".DocumentTitle.TLabel").grid(row=0, column=0, sticky="w", padx=(0, 16))
    return header


class _Tooltip:
    """Passive, widget-owned help; detach callbacks when the control closes."""

    def __init__(self, widget, text, delay):
        self.widget, self.text, self.delay = widget, text, delay
        self.anchor = None
        self.pending = self.tip = None
        self.bindings = []
        for event in ("<Enter>", "<FocusIn>"):
            self.bindings.append((event, widget.bind(event, self._schedule, add="+")))
        for event in ("<Leave>", "<ButtonPress>", "<KeyPress>", "<FocusOut>", "<Unmap>", "<<ThemeChanged>>"):
            self.bindings.append((event, widget.bind(event, self._hide, add="+")))
        self.bindings.append(("<Destroy>", widget.bind("<Destroy>", self.close, add="+")))

    def _schedule(self, _event=None):
        self._hide()
        if self.widget is not None and self.widget.winfo_ismapped():
            self.pending = self.widget.after(self.delay, self._show)

    def _show(self):
        self.pending = None
        widget = self.widget
        if widget is None or not self.text or not widget.winfo_ismapped():
            return
        owner = widget.winfo_toplevel()
        self.tip = tip = tk.Toplevel(owner, takefocus=False)
        tip.withdraw()
        tip.overrideredirect(True)
        tip.transient(owner)
        label = tk.Label(tip, text=self.text, justify="left", padx=7, pady=4,
                         wraplength=320, borderwidth=1, relief="solid", takefocus=False)
        theme = ttk.Style(widget).theme_use()
        palette = PALETTES.get(theme.removeprefix("pdf_")) if theme.startswith("pdf_") else None
        if palette is not None:
            label.configure(font="PdfBody", background=palette["surface"], foreground=palette["foreground"],
                            borderwidth=0, relief="flat", highlightthickness=1,
                            highlightbackground=palette["border"], highlightcolor=palette["border"])
        label.pack()
        left, top, _, height = self.anchor or (0, 0, widget.winfo_width(), widget.winfo_height())
        x = max(owner.winfo_rootx() + 4, min(widget.winfo_rootx() + left,
                owner.winfo_rootx() + owner.winfo_width() - label.winfo_reqwidth() - 4))
        y = widget.winfo_rooty() + top + height + 5
        if y + label.winfo_reqheight() > owner.winfo_rooty() + owner.winfo_height():
            y = max(owner.winfo_rooty(), widget.winfo_rooty() + top - label.winfo_reqheight() - 5)
        tip.geometry(f"{x:+}{y:+}")
        tip.deiconify()

    def at_cell(self, text, box):
        if (self.text, self.anchor) != (text, box):
            self.text, self.anchor = text, box
            self._hide()
        if text and self.pending is None and self.tip is None:
            self._schedule()

    def _hide(self, _event=None):
        if self.pending is not None:
            self.widget.after_cancel(self.pending)
            self.pending = None
        if self.tip is not None:
            self.tip.destroy()
            self.tip = None

    def close(self, _event=None):
        """Remove this tooltip only; retain the control's other bindings."""
        widget = self.widget
        if widget is None:
            return
        self._hide()
        self.widget = None
        alive = widget.winfo_exists()
        for event, callback in self.bindings:
            if alive:
                widget.unbind(event, callback)
            else:
                widget.deletecommand(callback)
        self.bindings.clear()


def add_tooltip(widget, text, delay=600):
    """Add delayed hover/focus help on the Tk thread; return a ``close()`` handle.

    Control destruction closes it automatically. It never grabs input, changes
    focus or installs an application theme on an externally supplied Tk root.
    """
    return _Tooltip(widget, text, delay)
