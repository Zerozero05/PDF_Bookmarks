"""Remember user-adjusted panes and columns without changing window geometry."""

from __future__ import annotations

from collections import Counter
from itertools import pairwise, zip_longest
from os.path import commonprefix
import re
import tkinter as tk
from tkinter import ttk


def citation_parts(stem):
    match = re.fullmatch(r"(.+?)_([0-9]{4})_(.+)", stem)
    return match.groups() if match else ("", "", stem)


def book_suffixes(paths):
    """Prefer a short citation or the nearest directory that identifies each copy."""
    parts = []
    for path in paths:
        author, year, _ = citation_parts(path.stem)
        parts.append((year, author, *reversed(path.parent.parts)))
    distinct = []
    for labels in zip_longest(*parts, fillvalue=""):
        count = len({label.casefold() for label in labels})
        if count == len(paths) and all(labels):
            return labels
        if count > 1:
            distinct.append(labels)
    labels = [" ".join(column[i] for column in distinct if column[i]) or path.parent.name or path.drive
              for i, path in enumerate(paths)]
    # Spaces inside folder names can make two joined sequences identical.
    if len({s.casefold() for s in labels}) != len(paths):
        return [str(path.parent) for path in paths]
    return labels


def reading_title(stem):
    """Put a Zotero-style title before its citation, without renaming the file."""
    author, year, title = citation_parts(stem)
    if not author:
        return stem
    return f"{title} · {author} {year}"


def shared_prefixes(names):
    """Only sorted neighbours can share the longest prefix of a given name."""
    lengths = {}
    for first, second in pairwise(sorted(names)):
        if first[:1] == second[:1]:
            size = len(commonprefix((first, second)))
            lengths[first] = max(size, lengths.get(first, 0))
            lengths[second] = size
    return lengths


_VOLUME = re.compile(r"第?[〇零一二三四五六七八九十百千壹贰叁肆伍陆柒捌玖拾上下中\d]+[卷册部版篇]|"
                     r"(?<![a-z])(?:vol(?:ume)?|book|part|ed(?:ition)?)\.?[\s_-]*[IVXLCDM\d]+(?![a-z\d])", re.I)


_VOLUME_PREFIX = re.compile(r"^(?:vol(?:ume)?|book|part|ed(?:ition)?)\.?[\s_-]*|^第", re.I)


def write_hint(name, common=0):
    """Find a short discriminator, even if a shared prefix ends *after* a Roman digit."""
    if common > 6:
        pivot = min(common, len(name) - 1)
        # The shorter of I and II differs at the separator following I.
        if name[pivot] in " _-.,)）】" and name[pivot - 1].isalnum():
            pivot -= 1
        for match in _VOLUME.finditer(name):
            if match.start() <= pivot < match.end():
                return match[0]
        for match in re.finditer(r"[a-zA-Z0-9]+", name):
            if match.start() <= pivot < match.end() and len(match[0]) <= 12:
                return match[0]
        return name[pivot - 3:pivot + 4].strip(" _-")
    match = _VOLUME.search(name)
    return match[0] if match else ""


def write_captions(names):
    """Return (dialog label, narrow-cell hint) per file. Never use these as write keys."""
    prefixes = shared_prefixes(names.values())
    labels = {}
    for iid, name in names.items():
        hint = write_hint(name, prefixes.get(name, 0))
        if len(name) <= 28:
            caption = name
        elif hint and not name.startswith(hint):
            caption = f"{hint} · {name[:max(6, 20 - len(hint))]}…{name[-4:]}"
        else:
            caption = name[:16] + "…" + name[-10:]
        labels[iid] = (caption, hint)
    counts = Counter(label.casefold() for label, _ in labels.values())
    for index, (iid, (caption, hint)) in enumerate(labels.items(), 1):
        if counts[caption.casefold()] > 1:
            labels[iid] = (f"#{index} · {names[iid]}", f"#{index} {hint}".rstrip())
    return labels


def fit_write_name(name, font, width, hint):
    if hint and font.measure(name) > width:
        if font.measure(hint + "…") > width and _VOLUME.fullmatch(hint):
            # In a very narrow column keep I / II, not two identical “Volum…” prefixes.
            hint = _VOLUME_PREFIX.sub("", hint)
        if not name.startswith(hint):
            if font.measure(f"{hint} · {name[0]}…") > width >= font.measure(hint + "…"):
                return hint + "…"
            name = f"{hint} · {name}"
    return fit_text(name, font, width)


def fit_text(text, font, width):
    if font.measure(text) <= width:
        return text
    low, high = 0, len(text)
    while low < high:
        middle = (low + high + 1) // 2
        if font.measure(text[:middle] + "…") <= width:
            low = middle
        else:
            high = middle - 1
    return text[:low] + "…"


_OPEN_FOR_CLOSE = {"）": "（", ")": "(", "】": "【", "]": "[", "》": "《"}
_BOOK_CLOSERS = "".join(_OPEN_FOR_CLOSE)


def fit_book_title(title, font, width, prefix_length=0):
    """Keep the distinguishing part of similar titles visible, e.g. the volume number."""
    clipped = fit_text(title, font, width)
    if clipped == title:
        return clipped
    if not prefix_length:
        if clipped == "…" and font.measure(title[0]) <= width:
            return title[0]
        return clipped
    pivot = min(prefix_length, len(title) - 1)
    # Keep a short parenthesised volume intact if there is room for the title too.
    if title[-1] in _OPEN_FOR_CLOSE:
        left = title.rfind(_OPEN_FOR_CLOSE[title[-1]], 0, pivot)
        if left > 0:
            suffix = title[left:]
            room = width - font.measure(suffix)
            if font.measure(title[0] + "…") <= room:
                return fit_text(title, font, room) + suffix
    visible = len(clipped) - 1
    if visible > prefix_length and not (title[visible - 1].isdigit() and title[visible].isdigit()):
        return clipped
    # A series can differ at the *space* after a Roman number, or in
    # the middle of a Chinese ordinal. Keep the number as a unit.
    hint = write_hint(title, prefix_length)
    if hint and _VOLUME.fullmatch(hint) and (prefix_length > 6 or title.find(hint) <= pivot):
        marker = re.sub(r"^0+(?=\d)", "", _VOLUME_PREFIX.sub("", hint))
        number = marker.rstrip("卷册部版篇")
        # When only a single Han character fits, “十一” and “十二” would
        # both lose the tens digit. Two Arabic digits take less space.
        short = ""
        tens, sep, units = number.partition("十")
        digits = "一二三四五六七八九"
        if sep and all(not d or (len(d) == 1 and d in digits) for d in (tens, units)):
            short = str(digits.index(tens) + 1 if tens else 1) + str(digits.index(units) + 1 if units else 0)
        for part in (marker, number, short):
            if not part:
                continue
            room = width - font.measure(part)
            if room >= 0:
                if font.measure("…") <= room and (part != number or font.measure(title[0] + "…") <= room):
                    return fit_text(title, font, room) + part
                return part
    if pivot and title[pivot] in _BOOK_CLOSERS:
        pivot -= 1
    if pivot < 4 and title[:pivot + 1].isdigit():
        number = re.match(r"\d+", title)[0]
        if font.measure(number) <= width:
            return number
    # In very little space, prefer “31卷” or “II” to punctuation or zero padding.
    start = pivot
    roman = "IVXLCDM"
    while start > max(0, pivot - 3):
        prev = title[start - 1]
        if not (prev.isdigit() or (prev in roman and title[pivot] in roman)):
            break
        start -= 1
    if start and title[start - 1].isdigit():
        while start < pivot and title[start] == "0":
            start += 1
    elif start and title[start - 1] == "第" and font.measure(title[0] + "…" + title[start - 1:]) <= width:
        start -= 1
    end = min(len(title), start + 5)
    if start == pivot and len(title) - pivot > 3 and title[pivot].isalpha():
        end = pivot + 1
    while start < end:
        fragment = title[start:end].rstrip(_BOOK_CLOSERS).strip()
        if fragment and font.measure("…" + fragment) <= width:
            head = fit_text(title, font, width - font.measure(fragment))
            return head + fragment if font.measure(head + fragment) <= width else "…" + fragment
        if end > pivot + 1:
            end -= 1
        else:
            start += 1
    if title[pivot].isalnum() and font.measure(title[pivot]) <= width:
        return title[pivot]
    return clipped


def visible_cells(tree, column):
    """Walk visible rows of a flat list, including a partially scrolled first row."""
    for y in range(1, tree.winfo_height(), 4):
        iid = tree.identify_row(y)
        if iid and tree.bbox(iid, column):
            break
    else:
        return
    while iid and (cell := tree.bbox(iid, column)):
        yield iid, cell
        iid = tree.next(iid)


def sync_rows(tree, old, rows):
    """Update changed cells of a flat list without rebuilding the whole viewport."""
    columns = tree["columns"]
    removed = old.keys() - rows.keys()
    if removed:
        tree.delete(*removed)
    for iid, values in rows.items():
        if iid not in old:
            tree.insert("", "end", iid=iid, values=values)
        elif old[iid] != values:
            # Other cells may already be fitted to their column, unlike the raw row.
            for col, previous, value in zip(columns, old[iid], values):
                if previous != value:
                    tree.set(iid, col, value)
    if tuple(old) != tuple(rows) and tree.get_children() != tuple(rows):
        tree.set_children("", *rows)


def menu_group(parent, label):
    menu = tk.Menu(parent, tearoff=False)
    parent.add_cascade(label=label, menu=menu)
    return menu


def overflow_scrollbar(parent, command, *, horizontal=False, bar=None):
    """Grid a viewport scrollbar only while the reported extent is clipped."""
    if bar is None:
        bar = ttk.Scrollbar(parent, command=command, orient="horizontal" if horizontal else "vertical")
    shown = False

    def set_range(first, last):
        nonlocal shown
        bar.set(first, last)
        needed = float(first) > 0 or float(last) < 1
        if needed != shown:
            shown = needed
            if needed:
                bar.grid(row=int(horizontal), column=int(not horizontal), sticky="ew" if horizontal else "ns")
            else:
                bar.grid_remove()

    return set_range


class PaneMemory:
    """Keep a manually chosen ratio for a two-pane horizontal ttk.Panedwindow.

    Zero leaves the application's original, content-driven layout untouched.
    Restoring a ratio never counts as dragging or moves keyboard focus.
    """

    def __init__(self, paned, ratio=0):
        self.paned = paned
        self._ratio = ratio if type(ratio) is int and (ratio == 0 or 10 <= ratio <= 90) else 0
        self._dragging = False
        self._drag_start = None
        self._natural_ratio = None
        self._reset_requested = False
        self._pending = None
        self._closed = False
        self._bindings = [
            (event, paned.bind(event, callback, add="+"))
            for event, callback in (
                ("<ButtonPress-1>", self._press),
                ("<ButtonRelease-1>", self._release),
                ("<Configure>", self._queue_restore),
                ("<Map>", self._queue_restore),
            )
        ]
        self._queue_restore()

    def _press(self, event):
        self._capture_natural_ratio()
        self._dragging = self.paned.identify(event.x, event.y) in (0, "0")
        self._drag_start = self.paned.sashpos(0) if self._dragging else None
        if self._dragging and self._pending is not None:
            self.paned.after_cancel(self._pending)
            self._pending = None

    def _release(self, _event):
        if not self._dragging:
            return
        self._dragging = False
        width = self.paned.winfo_width()
        if self.paned.winfo_viewable() and width > 1 and len(self.paned.panes()) == 2:
            position = self.paned.sashpos(0)
            if position != self._drag_start:
                ratio = round(100 * position / width)
                self._ratio = max(10, min(90, ratio))
                if self._ratio != ratio:
                    self._queue_restore()
        self._drag_start = None

    def _queue_restore(self, _event=None):
        if (not self._closed and not self._dragging and self._pending is None
                and (self._ratio or self._reset_requested or self._natural_ratio is None)):
            self._pending = self.paned.after_idle(self._restore)

    def _capture_natural_ratio(self):
        if self._natural_ratio is not None:
            return True
        width = self.paned.winfo_width()
        if self.paned.winfo_viewable() and width > 1 and len(self.paned.panes()) == 2:
            position = self.paned.sashpos(0)
            if 0 < position < width:
                # Capture the first real layout before applying a saved ratio.
                self._natural_ratio = position / width
                return True
        return False

    def _restore(self):
        self._pending = None
        if self._closed or self._dragging or not self.paned.winfo_viewable():
            return
        width = self.paned.winfo_width()
        if width > 1 and len(self.paned.panes()) == 2 and self._capture_natural_ratio():
            if self._reset_requested:
                target = round(width * self._natural_ratio)
                self._reset_requested = False
            elif self._ratio:
                target = round(width * self._ratio / 100)
            else:
                return
            if self.paned.sashpos(0) != target:
                self.paned.sashpos(0, target)

    def snapshot(self):
        return self._ratio

    def reset(self):
        """Forget manual sizing and restore this instance's first natural split."""
        if self._closed:
            return
        self._ratio = 0
        self._dragging = False
        self._drag_start = None
        self._reset_requested = True
        if self._pending is not None:
            self.paned.after_cancel(self._pending)
            self._pending = None
        self._queue_restore()

    def close(self):
        if self._closed:
            return
        self._closed = True
        try:
            if self._pending is not None:
                self.paned.after_cancel(self._pending)
                self._pending = None
            for event, binding in self._bindings:
                self.paned.unbind(event, binding)
        except tk.TclError:
            # Parent-window destruction may precede the owner's cleanup.
            pass
        self._bindings.clear()


def wrap_controls(parent, groups, *, padding=0, style="TFrame", spread=False):
    """Keep related controls together, reflowing only when a group changes rows."""
    lines = [ttk.Frame(parent, style=style) for _ in groups]
    for line in lines:
        line.lower()
    positions = None

    def fit(_event=None):
        nonlocal positions
        # An inactive Notebook page receives provisional sizes. Repack on Map
        # when its toolbar has real space, so its request cannot resize the page again.
        if _event is not None and not parent.winfo_viewable():
            return
        available = parent.winfo_width() - padding
        used = row = 0
        new_positions = []
        for control in groups:
            width = control.winfo_reqwidth()
            if available > 1 and used and used + 4 + width > available:
                row += 1
                used = 0
            new_positions.append(row)
            used += width + (4 if used else 0)
        if positions == new_positions:
            return
        positions = new_positions
        for line in lines:
            line.pack_forget()
        for index, (control, row) in enumerate(zip(groups, positions)):
            control.pack_forget()
            gap = 4 if index and positions[index - 1] == row else 0
            side = "right" if spread and gap and index == len(positions) - 1 else "left"
            control.pack(in_=lines[row], side=side, padx=(gap, 0))
        for index in range(positions[-1] + 1):
            lines[index].pack(anchor="w", fill="x" if spread else "none", pady=(2 if index else 0, 0))

    fit()
    parent.bind("<Configure>", fit, add="+")
    parent.bind("<Map>", fit, add="+")


class ColumnMemory:
    """Restore known widths; record only a separator dragged by the user.

    Automatic stretching is deliberately not saved. Symbolic column IDs keep
    widths attached to the same data when a Treeview changes displaycolumns.
    """

    def __init__(self, tree, widths=None, *, fit_title=False):
        self.tree = tree
        columns = ("#0", *tree.cget("columns"))
        self._default_widths = {name: tree.column(name, "width") for name in columns}
        self._widths = {
            name: width for name, width in (widths or {}).items()
            if name in columns and type(width) is int and 30 <= width <= 3000
        }
        self._dragged = None
        self._reset_requested = False
        self._pending = None
        self._closed = False
        self._bindings = [
            (event, tree.bind(event, callback, add="+"))
            for event, callback in (
                ("<ButtonPress-1>", self._press),
                ("<ButtonRelease-1>", self._release),
                ("<Map>", self._queue_restore),
            )
        ]
        if fit_title:
            binding = tree.bind("<Configure>", self.fit_title, add="+")
            self._bindings.append(("<Configure>", binding))
        self._queue_restore()

    def fit_title(self, _event=None):
        """Give numeric/status columns room when the user has not set column widths."""
        tree = self.tree
        if self._closed or self._widths or self._dragged or tree.winfo_width() <= 1:
            return
        title = "name" if "name" in tree.cget("columns") else "title"
        if "tree" in map(str, tree.tk.splitlist(tree.cget("show"))):
            title = "#0"
        displayed = tuple(map(str, tree.tk.splitlist(tree.cget("displaycolumns"))))
        if displayed == ("#all",):
            displayed = tree.cget("columns")
        fixed = sum(tree.column(col, "width") for col in displayed if col != title)
        width = max(tree.column(title, "minwidth"), tree.winfo_width() - fixed - 4)
        # Tk leaves unused space when displaycolumns changes without a
        # resize. Reclaim it on explicit fits, leaving live drags to ttk.
        current = tree.column(title, "width")
        if current > width or (_event is None and current < width):
            tree.column(title, width=width)

    def _press(self, event):
        self._dragged = None
        if self.tree.identify_region(event.x, event.y) != "separator":
            return
        displayed = self.tree.identify_column(event.x)
        column = "#0" if displayed == "#0" else str(self.tree.column(displayed, "id"))
        self._dragged = column, self.tree.column(column, "width")
        if self._pending is not None:
            self.tree.after_cancel(self._pending)
            self._pending = None

    def _release(self, _event):
        dragged, self._dragged = self._dragged, None
        if dragged is not None:
            column, original_width = dragged
            width = self.tree.column(column, "width")
            if width != original_width and 30 <= width <= 3000:
                self._widths[column] = width

    def _queue_restore(self, _event=None):
        if not self._closed and (self._widths or self._reset_requested) and self._pending is None:
            self._pending = self.tree.after_idle(self._restore)

    def _restore(self):
        self._pending = None
        if self._closed or self._dragged is not None or not self.tree.winfo_viewable():
            return
        widths = self._default_widths if self._reset_requested else self._widths
        for name, width in widths.items():
            self.tree.column(name, width=width)
        self._reset_requested = False

    def snapshot(self):
        return self._widths.copy()

    def reset(self):
        """Restore original widths without changing visibility or stretch rules."""
        if self._closed:
            return
        self._widths.clear()
        self._dragged = None
        self._reset_requested = True
        if self._pending is not None:
            self.tree.after_cancel(self._pending)
            self._pending = None
        self._queue_restore()

    def close(self):
        if self._closed:
            return
        self._closed = True
        try:
            if self._pending is not None:
                self.tree.after_cancel(self._pending)
                self._pending = None
            for event, binding in self._bindings:
                self.tree.unbind(event, binding)
        except tk.TclError:
            pass
        self._bindings.clear()
