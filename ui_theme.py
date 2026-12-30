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


# Outline selection has the strongest fill. A shelf selection can span hundreds
# of rows. Source and target also identify the two sides of a comparison.
BOOK_CHECK_GAP = 5

PALETTES = {
    "light": {
        "background": "#f0f4fa", "surface": "#ffffff", "foreground": "#192744",
        "muted": "#384761", "border": "#d4deec", "edge": "#78869f", "input_background": "#ffffff",
        "heading": "#ebf0f8", "hover": "#eef3ff", "pressed": "#e2eafe", "disabled": "#58667c",
        "accent": "#4052bf", "action": "#2d409a", "action_foreground": "#ffffff", "accent_active": "#22327e",
        "checkmark": "#ffffff", "selected_background": "#cbdafb", "selected_foreground": "#152d70",
        "pending": "#773506", "context": "#414f66", "error": "#90203e", "success": "#065344",
        "masthead": "#ffffff", "masthead_text": "#243252", "masthead_hint": "#424f69",
        "document_bar": "#edf3fc", "document_text": "#344465",
        "paper_surround": "#e5ebf4", "chapter": "#f1f5fa", "shelf_selection": "#e2eafe", "shelf_hover": "#f5f7fd",
        "write_end": "#bdd3f2", "write_ink": "#1f4279",
        "review_bar": "#ffffff", "review_end": "#d0dbff", "review_ink": "#192744",
        "source_tint": "#fff0d8", "source_ink": "#653709", "target_tint": "#d8f2ed", "target_ink": "#094940",
        "ai_tint": "#f3efff", "ai_ink": "#553590", "ribbon": "#2d409a", "shadow": "#243257",
    },
    "dark": {
        "background": "#141d2c", "surface": "#1c2536", "foreground": "#edf2ff",
        "muted": "#c6d3ea", "border": "#354258", "edge": "#8093b0", "input_background": "#172132",
        "heading": "#2a3850", "hover": "#29374e", "pressed": "#2b3c5b", "disabled": "#97a8c3",
        "accent": "#98baff", "action": "#b8d2ff", "action_foreground": "#102346", "accent_active": "#cde0ff",
        "checkmark": "#102346", "selected_background": "#2c4b7e", "selected_foreground": "#f3f7ff",
        "pending": "#ffcc84", "context": "#bbcbe1", "error": "#ffc1ca", "success": "#83e1c1",
        "masthead": "#1c2536", "masthead_text": "#e5ebfa", "masthead_hint": "#bdcde7",
        "document_bar": "#21364b", "document_text": "#c6d7f2",
        "paper_surround": "#253044", "chapter": "#283449", "shelf_selection": "#253858", "shelf_hover": "#222e44",
        "write_end": "#435d85", "write_ink": "#d3e7ff",
        "review_bar": "#1c2536", "review_end": "#394c75", "review_ink": "#edf2ff",
        "source_tint": "#493726", "source_ink": "#ffdda9", "target_tint": "#1b4344", "target_ink": "#aef5e6",
        "ai_tint": "#352f50", "ai_ink": "#ddcaff", "ribbon": "#b8d2ff", "shadow": "#020714",
    },
    "eye_care": {
        "background": "#dedfcf", "surface": "#e7e8d9", "foreground": "#253b33",
        "muted": "#343f37", "border": "#c9cbb9", "edge": "#68796d", "input_background": "#eceddf",
        "heading": "#d9dbca", "hover": "#dce6d8", "pressed": "#ccdccc", "disabled": "#525d53",
        "accent": "#246755", "action": "#134f42", "action_foreground": "#fffcf0", "accent_active": "#0c3d32",
        "checkmark": "#fffcf0", "selected_background": "#b4d3c2", "selected_foreground": "#0c392c",
        "pending": "#70340a", "context": "#3b433c", "error": "#782031", "success": "#134832",
        "masthead": "#e7e8d9", "masthead_text": "#263b32", "masthead_hint": "#394438",
        "document_bar": "#e2e5d5", "document_text": "#34433a",
        "paper_surround": "#d6d3c5", "chapter": "#e1dfce", "shelf_selection": "#d4e0d1", "shelf_hover": "#e0e6d8",
        "write_end": "#afc6b9", "write_ink": "#254638",
        "review_bar": "#e7e8d9", "review_end": "#d0e1d0", "review_ink": "#193e32",
        "source_tint": "#fae9cd", "source_ink": "#643309", "target_tint": "#d7e9d9", "target_ink": "#0f3d33",
        "ai_tint": "#eee4f3", "ai_ink": "#4b3063", "ribbon": "#134f42", "shadow": "#463925",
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
    button_background = [("disabled", p["background"]), ("pressed", p["pressed"]),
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
        "Intake.TLabel": {"configure": {"background": p["surface"], "foreground": p["review_ink"],
                                       "font": "PdfWorkspaceTitle"}},
        "Write.Intake.TLabel": {"configure": {"foreground": p["write_ink"]}},
        "BarDetail.TLabel": {"configure": {"background": p["masthead"], "foreground": p["masthead_hint"]}},
        "PageHint.BarDetail.TLabel": {"configure": {"padding": (0, 3)}},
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
        "FocusedBook.TLabel": {"configure": {"background": p["selected_background"], "foreground": p["selected_foreground"]}},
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
        "SettingsPanel.TNotebook.Tab": {
            "configure": {"padding": (12, 9), "font": "PdfBody"},
            "map": {"padding": [], "foreground": [("disabled", p["disabled"]), ("selected", p["selected_foreground"])],
                    "background": [("selected", p["selected_background"]), ("active", p["hover"])]}},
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
        "BookList.Treeview.Heading": {"configure": {"padding": (3, 5), "background": p["heading"],
                                                     "foreground": p["muted"]}},
        "BookTable.Treeview": {"configure": {"rowheight": rowheight + round(6 * scale / 100)}},
        "Treeview.Heading": {"configure": {"padding": (6, 4), "relief": "flat", "borderwidth": 0,
                                            "font": "PdfOutlineTitle", "background": p["heading"], "foreground": p["foreground"]},
                             "map": {"background": [("active", p["hover"])]}},
    }
    # Keep a multi-book batch secondary to the single outline row under review.
    for name in ("BookList.Treeview", "BookTable.Treeview"):
        settings[name]["map"] = {"background": [("selected", p["shelf_selection"])],
                                 "foreground": [("disabled", p["disabled"]), ("selected", p["foreground"])]}
    settings["Primary.TButton"] = dict(settings["Accent.TButton"])
    settings["Command.TMenubutton"] = {"configure": {
        "padding": (8, 5), "font": "PdfBody", "foreground": p["masthead_text"]}}
    settings["Bar.TButton"] = {"configure": {"padding": (5, 3), "background": p["masthead"],
                                               "foreground": p["masthead_text"]}, "map": {"foreground": disabled}}
    settings["PageStep.Bar.TButton"] = {"configure": {"padding": (3, 3)}}
    settings["PageView.TButton"] = {"configure": {"padding": (2, 3)}}
    settings["Shelf.TButton"] = {"configure": {
        "padding": (9, 5), "background": p["masthead"], "foreground": p["masthead_text"]},
        "map": {"foreground": [("selected", p["selected_foreground"])],
                "background": [("selected", p["pressed"]), ("active", p["hover"])]}}
    settings["Finder.TButton"] = {"configure": {
        "padding": (12, 3), "background": p["background"], "foreground": p["masthead_hint"]},
        "map": {"foreground": disabled}}
    # Keep the output bar and outline stationary while the AI panel owns the primary action.
    for name in ("Commit.Accent.TButton", "Commit.Secondary.TButton"):
        settings[name] = {"configure": {"padding": (10, 4)}}
    settings["Compare.TButton"] = {
        "configure": {"padding": (7, 3), "foreground": p["ai_ink"], "background": p["ai_tint"]},
        "map": {"foreground": disabled, "background": [("disabled", p["background"]),
                                                       ("pressed", p["pressed"]), ("active", p["ai_tint"])]}}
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
    settings["BookmarkSpine.TFrame"] = {"configure": {"background": p["review_bar"]}}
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
        # Leave the outer margin transparent on both paper and workbench.
        for y in range(edge, size - edge):
            row = []
            for x in range(edge, size - edge):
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
        image.put(" ".join(rows), to=(edge, edge))
        images[state] = image
    return images


def _rgba_photo(owner, size, pixels, existing=None):
    def chunk(tag, data):
        return struct.pack(">I", len(data)) + tag + data + struct.pack(">I", zlib.crc32(tag + data))

    header = struct.pack(">IIBBBBB", *size, 8, 6, 0, 0, 0)
    png = b"\x89PNG\r\n\x1a\n" + chunk(b"IHDR", header) + chunk(b"IDAT", zlib.compress(pixels, 1)) + chunk(b"IEND", b"")
    if existing is not None:
        existing.configure(data=png, format="png")
        return existing
    return tk.PhotoImage(master=owner, data=png, format="png")


def _symbol(owner, name, ink, *, size=16, gap=5, height=None):
    """Render tiny local pictograms once, without requiring a system icon font."""
    from PIL import Image, ImageDraw

    height = height or size
    canvas = Image.new("RGBA", (64, 64))
    draw = ImageDraw.Draw(canvas)

    def line(*points, width=6):
        draw.line(points, fill=ink, width=width, joint="curve")

    if name == "Shelf":
        draw.rounded_rectangle((4, 7, 59, 56), radius=8, outline=ink, width=6)
        line((23, 10), (23, 51))
        line((12, 19), (17, 19), width=4)
        line((12, 29), (17, 29), width=4)
    elif name == "Finder":
        draw.ellipse((5, 5, 45, 45), outline=ink, width=6)
        line((40, 40), (58, 58), width=7)
    elif name == "Settings":
        for x, y in ((20, 17), (43, 46)):
            line((3, y), (x-7, y))
            line((x+7, y), (61, y))
            draw.ellipse((x-9, y-9, x+9, y+9), outline=ink, width=5)
    elif name in ("Write", "WriteQuiet"):
        line((12, 58), (12, 10), (16, 6), (48, 6), (52, 10),
             (52, 58), (32, 44), (12, 58))
    elif name == "Review":
        for y, x in ((12, 4), (32, 16), (52, 16)):
            line((x, y), (x+7, y))
            line((x+14, y), (59, y))
    elif name == "Compare":
        draw.rounded_rectangle((4, 8, 59, 55), radius=7, outline=ink, width=5)
        line((32, 11), (32, 53), width=5)
        line((11, 30), (24, 30), width=5)
        line((39, 30), (52, 30), width=5)
        line((45, 24), (45, 36), width=5)
    elif name == "book_done":
        line((5, 29), (25, 49), (59, 10), width=11)
    elif name == "book_current":
        # Align the triangle by its visual centre, independent of the fallback font.
        draw.polygon([(15, 4), (62, 32), (15, 60)], fill=ink)
    elif name == "book_pending":
        draw.ellipse((6, 6, 57, 57), outline=ink, width=9)
        draw.pieslice((6, 6, 57, 57), 270, 90, fill=ink)
    elif name == "book_busy":
        draw.arc((5, 5, 58, 58), -90, 190, fill=ink, width=11)
    elif name == "book_error":
        draw.polygon([(32, 0), (62, 54), (2, 54)], fill=ink)
        draw.rectangle((28, 21, 36, 37), fill=0)
        draw.rectangle((28, 42, 36, 49), fill=0)
    elif name == "book_neutral":
        draw.ellipse((14, 14, 49, 49), fill=ink)
    else:
        raise ValueError(name)
    # Resample the outline alone. Premultiplied RGB otherwise tints small
    # strokes and can lose the solid centre of a one-pixel status mark.
    mask = canvas.getchannel("A").resize((size, size), Image.Resampling.LANCZOS)
    if name.startswith("book_"):
        mask = mask.point(lambda alpha: min(255, round(alpha * 1.18)))
    glyph = Image.new("RGBA", mask.size, ink)
    glyph.putalpha(mask)
    image = Image.new("RGBA", (size + gap, height))
    image.paste(glyph, (0, (height - size + 1) // 2))
    data, stride = image.tobytes(), image.width * 4
    return _rgba_photo(owner, image.size, b"".join(b"\0" + data[i:i+stride] for i in range(0, len(data), stride)))


def book_status_icons(tree, line_height):
    """State shapes remain legible without needing to distinguish hues."""
    theme = ttk.Style(tree).theme_use().removeprefix("pdf_")
    # Images belong to the Tcl interpreter. Keep only the last size per palette.
    cache = tree._root().__dict__.setdefault("_pdf_book_icons", {})
    if theme not in cache or cache[theme][0] != line_height:
        palette = PALETTES[theme]
        size = max(9, round(line_height * .5))
        icons = {tag: _symbol(tree, tag, palette[color], size=size, gap=4, height=line_height)
                 for tag, color in (("book_neutral", "disabled"), ("book_pending", "pending"),
                                    ("book_busy", "accent"), ("book_done", "success"), ("book_error", "error"))}
        cache[theme] = (line_height, icons)
    return cache[theme][1]


def book_pointer(tree, line_height):
    color = ttk.Style(tree).lookup("BookMarker.TLabel", "foreground")
    return _symbol(tree, "book_current", color, size=min(10, max(8, round(line_height * .5))),
                   gap=0, height=line_height)


def _rounded_face(owner, fill, outline, thickness, backdrop, inset=(0, 0), tile=(64, 28), radius=4,
                  *, solid_corners=False, existing=None):
    """Keep corners small and the solid centre wide for Tk's tiled painting."""
    size = max(13, 2 * radius + 3)
    radius = min(radius, size / 2 - max(inset))
    inside, rim, ground = (bytes.fromhex(color[1:]) for color in (fill, outline, backdrop))
    rows = []
    # Buttons, fields and scroll thumbs are symmetric. Compute one corner
    # once, then mirror its pixels before stretching the solid central strips.
    half = size // 2
    for y in range(half + 1):
        row = bytearray()
        for x in range(half + 1):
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
        end = b"".join(row[x:x + 4] for x in range(4 * (half - 1), -1, -4))
        rows.append(b"\0" + row[:-4] + row[-4:] * (tile[0] - size + 1) + end)

    pixels = b"".join(rows[:-1] + [rows[-1]] * (tile[1] - size + 1) + rows[-2::-1])
    return _rgba_photo(owner, tile, pixels, existing)


def _photo(owner, image):
    return tk.PhotoImage(master=owner, format="PPM",
                         data=f"P6\n{image.width} {image.height}\n255\n".encode() + image.tobytes())


def _intro_art(owner, p, role):
    """A small printed folio with a bookmark. Keep the subject on the trailing edge."""
    from PIL import Image, ImageDraw

    write = role == "Write"
    base, tint, ink = (p[key] for key in (("document_bar", "write_end", "write_ink") if write
                                         else ("review_bar", "review_end", "review_ink")))
    paper, ribbon = p["surface"], p["ribbon"]
    scale = 3
    image = Image.new("RGB", (216 * scale, 74 * scale), paper)
    draw = ImageDraw.Draw(image)

    def shape(color, *points):
        draw.polygon([(round(x * scale), round(y * scale)) for x, y in points], fill=color)

    def line(color, start, end, thickness=1):
        draw.line(tuple(round(v * scale) for v in (*start, *end)), fill=color, width=round(thickness * scale))

    draw.ellipse((92*scale, 2*scale, 188*scale, 72*scale), fill=base)
    line(tint, (65, 62), (203, 62))
    if write:
        # Three bound volumes at rest, with two visible page blocks.
        for x, y, cover in ((113, 48, ink), (105, 34, tint), (115, 20, ink)):
            draw.rounded_rectangle((x*scale, y*scale, (x+64)*scale, (y+13)*scale), 5*scale, fill=cover)
            shape(paper, (x+9, y+2), (x+64, y+2), (x+64, y+11), (x+9, y+11))
            line(base, (x+14, y+6), (x+62, y+6))
        shape(ribbon, (153, 26), (162, 26), (162, 46), (157.5, 42), (153, 46))
    else:
        shape(ink, (90, 18), (142, 24), (191, 18), (191, 59), (152, 62),
              (147, 65), (136, 65), (131, 62), (90, 59))
        shape(tint, (93, 15), (141, 22), (188, 15), (188, 56), (141, 61), (93, 56))
        shape(paper, (96, 11), (126, 12), (141, 19), (156, 12), (185, 11),
              (185, 53), (156, 54), (141, 60), (126, 54), (96, 53))
        line(tint, (141, 19), (141, 60))
        line(ink, (102, 20), (121, 21), 2)
        for y, length, indent in ((28, 24, 0), (35, 21, 4), (42, 14, 4)):
            line(ink, (102+indent, y), (102+indent+length, y+1))
            line(tint, (130, y+1), (133, y+1), 2)
            line(tint, (150, y+1), (178, y-1))
        shape(ribbon, (163, 12), (172, 11.5), (172, 32), (167.5, 28), (163, 32.5))
    return _photo(owner, image.resize((216, 74), Image.Resampling.LANCZOS))


def _sheet_edges(owner, p):
    """Render only the edges. A native Tk fill covers the large centre."""
    from PIL import Image, ImageDraw, ImageFilter

    side, scale = 48, 3
    size = (side * scale, side * scale)
    background = Image.new("RGB", size, p["background"])
    mask = Image.new("L", size)
    ImageDraw.Draw(mask).rounded_rectangle((3*scale, 4*scale, 45*scale-1, 46*scale-1),
                                           radius=12*scale, fill=46)
    background.paste(p["shadow"], (0, 0, *size), mask.filter(ImageFilter.GaussianBlur(1.6*scale)))
    ImageDraw.Draw(background).rounded_rectangle((3*scale, 2*scale, 45*scale-1, 44*scale-1),
                                                radius=12*scale, fill=p["surface"])
    pixels = background.resize((side, side), Image.Resampling.LANCZOS)
    def cap(y0, y1):
        # Widen the constant strip so Tk needs few blits even on a large monitor.
        band = Image.new("RGB", (256, y1-y0))
        band.paste(pixels.crop((0, y0, 17, y1)), (0, 0))
        band.paste(pixels.crop((24, y0, 25, y1)).resize((222, y1-y0)), (17, 0))
        band.paste(pixels.crop((side-17, y0, side, y1)), (239, 0))
        return _photo(owner, band)

    return {"top": cap(0, 16), "bottom": cap(29, side),
            "left": _photo(owner, pixels.crop((0, 24, 4, 25)).resize((4, 192))),
            "right": _photo(owner, pixels.crop((44, 24, side, 25)).resize((4, 192)))}


_BOOK_ROWS = (("BookList.Treeview", "book_selected"), ("BookTable.Treeview", "table_selected"))


def _book_row_images(owner, palette, settings, images):
    # Match the row height so Tk only has to tile horizontally. Resize in
    # place because each theme's elements keep the same Tcl image names.
    tint = palette["shelf_selection"]
    for style, key in _BOOK_ROWS:
        height = settings[style]["configure"]["rowheight"]
        images[key] = _rounded_face(owner, tint, tint, 0, palette["surface"], inset=(1, 2),
                                    tile=(192, height), radius=6, solid_corners=True, existing=images.get(key))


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

    # Echo the bookmark on the welcome illustration with one small, static tab.
    ribbon = tk.PhotoImage(master=owner, width=10, height=26)
    ribbon.put(p["ribbon"], to=(0, 0, 10, 22))
    for y, width in enumerate((4, 3, 2, 1), start=22):
        ribbon.put(p["ribbon"], to=(0, y, width, y + 1))
        ribbon.put(p["ribbon"], to=(10 - width, y, 10, y + 1))
    images["bookmark"] = ribbon
    elements["PdfBookmark.tab"] = {"element create": ("image", ribbon, {"sticky": "n"})}
    settings["BookmarkSpine.TFrame"]["layout"] = [("PdfBookmark.tab", {"sticky": "n"})]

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

    add_face("PdfButton.face", "surface", "border", "hover", "pressed", "accent")
    add_face("PdfZoom.face", "surface", "surface", "hover", "pressed", "accent", on="surface")
    elements["PdfZoom.group"] = {"element create": ("image", face("surface", "border", radius=8, on="masthead"),
                                                     {"border": 9, "padding": 2, "width": 19, "height": 19, "sticky": "nsew"})}
    settings["Zoom.TFrame"]["layout"] = [("PdfZoom.group", {"sticky": "nsew"})]
    add_face("PdfQuiet.face", "background", "background", "hover", "pressed", "accent")
    add_face("PdfPrimary.face", "action", "action", "accent_active", "accent_active",
             "action_foreground", pressed_edge="accent_active")
    add_face("PdfDocument.face", "masthead", "masthead", "hover", "pressed", "accent", on="document_bar")
    add_face("PdfCommand.face", "masthead", "masthead", "hover", "pressed", "accent",
             on="masthead")
    add_face("PdfReview.face", "review_bar", "review_bar", "hover", "pressed", "accent",
             on="review_bar")
    add_face("PdfInput.field", "input_background", "edge", "input_background", "input_background", "accent")
    add_face("PdfSheetInput.field", "input_background", "edge", "input_background", "input_background", "accent",
             on="surface")
    add_face("PdfInvalid.field", "input_background", "error", "input_background", "input_background", "error",
             hover_edge="error")

    # A button-sized tile forces hundreds of Tk blits on every live resize.
    # Share one wide, opaque tile across bars without increasing their minimum size.
    images["toolbar"] = _rounded_face(owner, p["masthead"], p["masthead"], 0, p["background"],
                                      tile=(256, 80), radius=8, solid_corners=True)
    elements["PdfToolbar.surface"] = {"element create": ("image", images["toolbar"],
        {"border": 9, "padding": 0, "sticky": "nsew", "width": 17, "height": 17})}
    settings["Toolbar.TFrame"]["layout"] = [("PdfToolbar.surface", {"sticky": "nsew"})]

    add_face("PdfFinder.face", "background", "background", "hover", "pressed", "accent", on="masthead")
    add_face("PdfCompare.face", "ai_tint", "ai_tint", "ai_tint", "pressed", "accent",
             hover_edge="ai_ink", on="masthead")
    for role, style, element, color in (
            ("Shelf", "Shelf.TButton", "Settings.Navigation.face", "masthead_text"),
            ("Finder", "Finder.TButton", "PdfFinder.face", "masthead_hint"),
            ("Compare", "Compare.TButton", "PdfCompare.face", "ai_ink"),
            ("WriteQuiet", "Commit.Secondary.TButton", "PdfQuiet.face", "foreground"),
            ("Write", "Commit.Accent.TButton", "PdfPrimary.face", "action_foreground")):
        icon_name = "Pdf" + role + ".icon"
        icon = images[icon_name] = _symbol(owner, role, p[color])
        disabled_icon = images[icon_name + ".disabled"] = _symbol(owner, role, p["disabled"])
        elements[icon_name] = {"element create": ("image", icon, ("disabled", disabled_icon), {"sticky": ""})}
        settings[style]["layout"] = [(element, {"sticky": "nsew", "children": [
            ("Button.padding", {"sticky": "nsew", "children": [
                (icon_name, {"side": "left"}), ("Button.label", {"sticky": "w"})]})]})]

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
                            ("Write.", "PdfDocument.face"), ("Review.", "PdfReview.face"),
                            ("Paper.", "PdfZoom.face")):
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
                          ("Review.TButton", "PdfReview.face"), ("Sheet.TButton", "PdfZoom.face"),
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

    _book_row_images(owner, p, settings, images)
    for style, key in _BOOK_ROWS:
        element = "PdfBook." + key
        elements[element] = {"element create": (
            "image", images["row_idle"], ("selected", images[key]),
            {"border": (8, 0, 8, 0), "height": 1, "width": 1, "sticky": "nswe"})}
        settings[style + ".Row"] = {"layout": [
            ("Treeitem.row", {"sticky": "nswe", "children": [(element, {"sticky": "nswe"})]})]}
    # A compact batch already has a solid selection fill. Keep the books distinct with
    # one thin separator instead of stretching a rounded image around every visible row.
    elements["PdfBook.divider"] = {"element create": (
        "image", images["row_idle"], ("selected", strip("batch_divider", p["surface"], 3, 384)),
        {"width": 1, "height": 3, "sticky": "ew"})}
    settings["Batch.BookList.Treeview.Row"] = {"layout": [
        ("Treeitem.row", {"sticky": "nswe", "children": [
            ("PdfBook.divider", {"side": "bottom", "sticky": "ew"})]})]}
    # The flat title column needs no disclosure control. Only the status cell draws the dot.
    settings["BookList.Treeview.Item"] = {"configure": {"padding": (3, 0, 5, 0)}, "layout": [
        ("Treeitem.padding", {"sticky": "nswe", "children": [
            ("Treeitem.text", {"sticky": "nswe"})]})]}
    elements["PdfBook.gap"] = {"element create": (
        "image", images["row_idle"], {"width": BOOK_CHECK_GAP, "height": 1})}
    settings["Multi.BookList.Treeview.Item"] = {"configure": {"padding": (3, 0, 5, 0)}, "layout": [
        ("Treeitem.padding", {"sticky": "nswe", "children": [
            ("PdfBook.indicator", {"side": "left", "sticky": ""}),
            ("PdfBook.gap", {"side": "left"}),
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
        marker = "Pdf" + role + "Page.line"
        elements[marker] = {"element create": (
            "image", images["segment_idle"], ("selected", strip(marker, p[ink], 2, 28)), {"sticky": ""})}
        settings[role + ".Diff.TLabel"] = {"configure": {"foreground": p[ink], "background": p[tint]}}
        settings[role + ".PageView.TButton"] = {
            "configure": {"background": p["surface"]},
            "map": {"foreground": [("disabled", p["disabled"]), ("selected", p[ink])],
                    "background": [("disabled", p["surface"]), ("pressed", p[tint]),
                                   ("selected", p[tint]), ("active", p["hover"])]},
            "layout": [(element, {"sticky": "nsew", "children": [
                (marker, {"side": "bottom", "sticky": ""}),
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
    # Cache symbols in this interpreter only. Changing pages never reloads them.
    for role, tint, ink in (("Write", "document_bar", "write_ink"), ("Review", "review_bar", "review_ink"),
                            ("Settings", "pressed", "selected_foreground")):
        name = role + ".Navigation"
        icon = images[name] = _symbol(owner, role, p[ink])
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
        # Treeview sets 'alternate' on striped rows. Only genuine
        # checkbuttons use that state to represent a partial selection.
        settings["PdfBook.indicator"] = {"element create": (
            "image", images["unselected"], ("selected", images["selected"]), {"sticky": ""})}
        style.theme_create(registered, parent="clam", settings=_control_elements(owner, registered, palette, settings))
        owner.__dict__.setdefault("_pdf_checkbutton_images", {})[registered] = images
    elif dimensions[registered] != (scale, rowheight):
        settings = _settings(palette, rowheight, scale)
        style.theme_settings(registered, settings)
        _book_row_images(owner, palette, settings, owner._pdf_control_images[registered])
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
        font = tkfont.nametofont(name, root=owner)
        scaled = (1 if size > 0 else -1) * max(1, round(abs(size) * scale / 100))
        if font.cget("size") != scaled:
            font.configure(size=scaled)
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
            current.tag_configure("active_book", foreground=palette["selected_foreground"], font="PdfOutlineTitle")
            current.tag_configure("book_done", foreground=palette["success"])
            current.tag_configure("book_hover", background=palette["shelf_hover"])
            current.tag_configure("context", foreground=palette["context"])
            current.tag_configure("comparison_row", foreground=palette["ai_ink"], background=palette["ai_tint"])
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
        # Tkinter already tracks these Python widgets. The Tcl-only combobox
        # popup is handled above and has no entry in this dictionary.
        pending.extend(current.children.values())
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


class LevelCue(tk.Canvas):
    """A single temporary mark, confined to the level cell during a pointer grab."""

    def __init__(self, tree):
        super().__init__(tree, borderwidth=0, highlightthickness=0, takefocus=False)
        self.motion = DetailTransition(tree)

    def hide(self):
        self.motion.cancel()
        self.place_forget()

    def show(self, row, level, *, animate):
        self.hide()
        cell = self.master.bbox(str(row), "level")
        if not cell:
            return
        x, y, w, h = cell
        theme = ttk.Style(self).theme_use().removeprefix("pdf_")
        colors = PALETTES.get(theme, PALETTES["light"])
        ink = colors["selected_foreground"] if level else colors["error"]
        self.configure(background=colors["selected_background"] if level else colors["surface"])
        self.delete("all")
        self.place(x=x, y=y, width=w, height=h)
        self.create_rectangle(1, 1, w-2, h-2, outline=ink)
        self.create_text(w*.64 if level else w/2, h/2, text=str(level or "×"), fill=ink, font="TkDefaultFont")
        if not level:
            return
        line = self.create_line(0, 0, 0, 0, fill=ink, width=2)

        def draw(t):
            self.coords(line, w*.16, h*.30, w*.16, h*.60, w*(.16+.16*t), h*.60)

        if animate:
            self.motion.play(draw, duration=.10)
        else:
            draw(1)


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
    band = ttk.Frame(edge, style="Paper.TFrame")
    band.pack(fill="x")
    band.columnconfigure(1, weight=1)
    band.rowconfigure(0, minsize=74)
    heading = ttk.Label(band, text=title, style=role + ".Intake.TLabel")
    heading.grid(row=0, column=0, sticky="sw", padx=(18, 0), pady=(10, 6))
    art = ttk.Frame(band, width=216, height=74, style=role + ".Art.TFrame", takefocus=False)
    art.grid(row=0, column=1, sticky="e")
    body = ttk.Frame(edge, padding=(18, 0, 18, 18), style="Paper.TFrame")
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

    def __init__(self, widget, text, delay, show_if=None):
        self.widget, self.text, self.delay = widget, text, delay
        self.show_if = show_if
        self.anchor = None
        self.pending = self.tip = None
        self.bindings = []
        for event in ("<Enter>", "<FocusIn>"):
            self.bindings.append((event, widget.bind(event, self._schedule, add="+")))
        for event in ("<Leave>", "<ButtonPress>", "<KeyPress>", "<FocusOut>", "<Unmap>", "<<ThemeChanged>>"):
            self.bindings.append((event, widget.bind(event, self.hide, add="+")))
        self.bindings.append(("<Destroy>", widget.bind("<Destroy>", self.close, add="+")))

    def _schedule(self, _event=None):
        self.hide()
        if self.widget is not None and self.widget.winfo_ismapped():
            self.pending = self.widget.after(self.delay, self._show_if_current)

    def _show_if_current(self):
        self.pending = None
        if self.show_if is None or self.show_if():
            self._show()

    def _show(self):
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
            self.hide()
        if text and self.pending is None and self.tip is None:
            self._schedule()

    def hide(self, _event=None):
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
        self.hide()
        self.show_if = self.widget = None
        alive = widget.winfo_exists()
        for event, callback in self.bindings:
            if alive:
                widget.unbind(event, callback)
            else:
                widget.deletecommand(callback)
        self.bindings.clear()


def add_tooltip(widget, text, delay=600, *, show_if=None):
    """Add delayed hover/focus help on the Tk thread; return a handle to hide or close it.

    Optional show_if rechecks the target before creating the popup.
    Control destruction closes it automatically. It never grabs input, changes
    focus or installs an application theme on an externally supplied Tk root.
    """
    return _Tooltip(widget, text, delay, show_if)
