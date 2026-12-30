"""In-place candidate review beside the source image. Adoption belongs to the editor."""
from difflib import SequenceMatcher
import tkinter as tk
from tkinter import font as tkfont, ttk

from bookmarks_core import BookmarkError
from review_tools import StaleRecognition, changed_fields, format_only, linked_changes
from ui_layout import fit_text, sync_rows
from ui_theme import add_tooltip


LABELS = {"existing": "相同", "change": "有变化", "new": "新增", "ambiguous": "待定位", "missing": "未读出"}


FIELD_LABELS = {"title": "仅采纳标题", "level": "仅采纳层级", "page": "仅采纳页码"}


def difference_label(record):
    if record.kind != "change":
        return LABELS[record.kind]
    old, new = record.before, record.after
    fields = []
    if old.title != new.title:
        fields.append("标题")
    if old.level != new.level or record.parent_id:
        fields.append("层级")
    if (old.printed_page, old.pdf_page) != (new.printed_page, new.pdf_page):
        fields.append("页码")
    return "、".join(fields) if len(fields) <= 2 and fields else "多项变化"


def batch_candidates(diff):
    """Keep unresolved destinations and their dependent additions for manual review."""
    blocked = set()
    for index, record in enumerate(diff.records):
        if record.kind == "existing":
            continue
        target = record.after.pdf_page if record.after else None
        if (record.kind not in ("change", "new") or record.protected
                or type(target) is not int or not 1 <= target <= diff.page_count
                or record.parent_id in blocked):
            blocked.add(record.id)
        else:
            yield str(index)


class RecognitionPanel(ttk.Frame):
    def __init__(self, parent, diff, method, *, compare, on_apply, on_point, on_close, on_manual,
                 whole_document=False, adopted=None, on_fold=None, accept_field=None, kept=None, review_space=None):
        super().__init__(parent, padding=(7, 3), style="Paper.TFrame")
        self.compare = compare
        self.on_apply, self.on_point = on_apply, on_point
        self.on_close, self.on_manual = on_close, on_manual
        self.adopted = set() if adopted is None else adopted
        self._displayed_rows = {}
        self.accept_field = accept_field
        self._ai = method.startswith("AI")
        self.kept = {} if kept is None else kept
        self._review_deferred = False
        self._list_open = False
        self._whole_document = whole_document
        self._last_displayed = None
        self._action_layout = self._list_layout = None
        self._review_space = review_space
        self._on_fold = on_fold
        self.status = tk.StringVar(self)
        self.override_protected = tk.BooleanVar(self)
        self.columnconfigure(0, weight=1)

        heading = ttk.Frame(self, style="Paper.TFrame")
        heading.grid(row=0, column=0, sticky="ew")
        heading.columnconfigure(2, weight=1)
        self.fold_button = ttk.Button(heading, text=method, style="Paper.Disclosure.TButton", command=self._toggle_details)
        self.fold_button.grid(row=0, column=0, sticky="w")
        self.fold_button.state(["selected"])
        add_tooltip(self.fold_button, method + " · 收起后可继续对照")
        self._method = method
        heading.bind("<Configure>", self._fit_heading)
        self.list_button = ttk.Button(heading, style="Sheet.TButton", command=self._toggle_list)
        self.list_button.grid(row=0, column=1, padx=(6, 0))
        add_tooltip(self.list_button, "展开清单可跳选、定位手改或用 Ctrl、Shift 多选。")
        self.close_button = ttk.Button(heading, text="关闭对照", style="Sheet.TButton", command=self.close)
        self.close_button.grid(row=0, column=3, sticky="e")

        self.body = ttk.Frame(self, style="Paper.TFrame")
        self.body.grid(row=1, column=0, sticky="ew", pady=(3, 0))
        self.body.columnconfigure(0, weight=1)
        self.list_frame = ttk.Frame(self.body, style="Paper.TFrame")
        self.list_frame.grid(row=0, column=0, columnspan=2, sticky="ew", pady=(0, 3))
        self.list_frame.columnconfigure(0, weight=1)
        self.tree = ttk.Treeview(self.list_frame, columns=("kind", "title"), show="headings", height=3,
                                 selectmode="extended")
        for column, label, width in (("kind", "差异", 74), ("title", "目录项", 160)):
            self.tree.heading(column, text=label, anchor="w")
            self.tree.column(column, width=width, minwidth=48, stretch=column == "title")
        self.tree.grid(row=0, column=0, sticky="ew")
        self.list_scroll = ttk.Scrollbar(self.list_frame, command=self.tree.yview)
        self.list_scroll.grid(row=0, column=1, sticky="ns")
        self.tree.configure(yscrollcommand=self.list_scroll.set)
        # One bounded source strip beside the difference, never a second full-page render.
        self.line = tk.Canvas(self.body, width=1, height=36, highlightthickness=0)
        self._line_image = self.line.create_image(0, 18, anchor="w")
        self._fit_line = self._large_line = None
        for event in ("<Motion>", "<Leave>", "<FocusOut>", "<Left>", "<Right>", "<Home>", "<End>"):
            self.line.bind(event, self._pan_line)
        self.line.grid(row=1, column=0, columnspan=2, sticky="ew")
        self.line.grid_remove()
        self.detail = tk.Text(self.body, height=2, width=1, padx=5, pady=2, wrap="word",
                              borderwidth=0, highlightthickness=0, state="disabled", font="TkDefaultFont")
        self.detail.grid(row=2, column=0, sticky="ew")
        detail_scroll = ttk.Scrollbar(self.body, command=self.detail.yview)
        detail_scroll.grid(row=2, column=1, sticky="ns")
        def scroll_detail(first, last):
            detail_scroll.set(first, last)
            if float(first) > 0 or float(last) < 1:
                detail_scroll.grid()
            else:
                detail_scroll.grid_remove()
        self.detail.configure(yscrollcommand=scroll_detail)
        self.detail.bind("<<ThemeChanged>>", self._colors)
        self._colors()
        self.override = ttk.Checkbutton(self.body, text="允许替换受保护项", variable=self.override_protected)
        # Keep this sibling above the body when it shares the permission row.
        self.deferred_button = ttk.Button(self, style="Sheet.TButton", command=self._toggle_deferred)
        self._deferred_tip = add_tooltip(self.deferred_button, "")

        self.footer = ttk.Frame(self, style="Paper.TFrame")
        self.footer.grid(row=2, column=0, sticky="ew", pady=(3, 0))
        self.footer.columnconfigure(1, weight=1)
        self.browse_button = ttk.Button(self.footer, style="Sheet.TButton", command=self._browse)
        self.manual_button = ttk.Button(self.footer, text="定位手改", command=self.manual)
        self.apply_button = ttk.Button(self.footer, style="Accent.TButton", command=self.apply)
        self.keep_button = ttk.Button(self.footer, style="Sheet.TButton", command=self._keep)
        self.more = ttk.Menubutton(self.footer, text="更多", style="Secondary.TMenubutton")
        add_tooltip(self.more, "分项采纳及其他对照操作")
        self.more_menu = tk.Menu(self.more, tearoff=False)
        self.more.configure(menu=self.more_menu)
        self.footer.bind("<Configure>", lambda _event: self._fit_actions())
        self.status_label = ttk.Label(self, style="PaperDetail.TLabel", width=1, anchor="w")
        self.status_label.grid(row=3, column=0, sticky="ew")
        self._status_tip = add_tooltip(self.status_label, "")
        self.status_label.bind("<Configure>", self._fit_status)
        self._status_trace = self.status.trace_add("write", lambda *_: self._fit_status())
        self.tree.bind("<<TreeviewSelect>>", self.selected)
        if whole_document:
            self.tree.bind("<Control-a>", self._select_changes)
        self.bind("<Escape>", self.close)
        self.tree.bind("<Escape>", self.close)
        self.detail.bind("<Button-3>", self._field_menu)
        self.detail.bind("<Shift-F10>", self._field_menu)
        add_tooltip(self.detail, "右键可单独采纳标题、层级或页码。")
        self.bind("<Configure>", self._fit_review)
        self._show_diff(diff)
        self.focus_review()

    def _fit_heading(self, event):
        compact = event.width < 370
        text = ("AI 对照" if self._ai else "局部对照") if compact else self._method
        self.fold_button.configure(text=text)
        self.close_button.configure(text="关闭" if compact else "关闭对照")

    def _fields(self, record):
        if not self.accept_field or record is None or record.id in self._groups:
            return ()
        return changed_fields(record)

    def _field_commands(self, menu, fields, record):
        def accept(key):
            selected = self.records()
            if len(selected) == 1 and selected[0] is record:
                self.apply(key)
            else:
                self.status.set("当前差异已变化，请重新选择。")
        for field in fields:
            menu.add_command(label=FIELD_LABELS[field], command=lambda key=field: accept(key))

    def _field_menu(self, event):
        records = self.records()
        fields = self._fields(records[0]) if len(records) == 1 else ()
        if not fields:
            return
        if hasattr(self, "_field_popup"):
            self._field_popup.destroy()
        menu = self._field_popup = tk.Menu(self, tearoff=False)
        self._field_commands(menu, fields, records[0])
        try:
            menu.tk_popup(event.x_root, event.y_root)
        finally:
            menu.grab_release()
        return "break"

    def focus_review(self):
        if self._list_open and self._displayed_rows:
            self.tree.focus_set()
        else:
            self.fold_button.focus_set()

    def _toggle_details(self):
        self.fold_button.state(["!selected" if self.fold_button.instate(["selected"]) else "selected"])
        self._layout()
        self.on_point(self._last_displayed if self.fold_button.instate(["selected"]) else None)
        if self._on_fold:
            self._on_fold()

    def _toggle_list(self):
        self._list_open = not self._list_open
        if not self._list_open and self._displayed_rows:
            selected = self.tree.selection()
            active = self.tree.focus()
            self._choose(active if active in selected else next(iter(selected or self._displayed_rows)))
        self._layout()
        if self._list_open:
            self.tree.focus_set()
            if self.tree.focus():
                self.tree.see(self.tree.focus())

    def _layout(self):
        expanded = self.fold_button.instate(["selected"])
        if expanded and self._displayed_rows:
            self.body.grid()
            self.footer.grid()
            self.list_button.grid()
            self.list_button.state(["selected" if self._list_open else "!selected"])
            if self._list_open:
                self.list_frame.grid()
            else:
                self.list_frame.grid_remove()
            self._fit_actions()
        else:
            self.body.grid_remove()
            self.footer.grid_remove()
            self.list_button.grid_remove()
        if not expanded or not self._deferred_text:
            self.deferred_button.grid_remove()
        elif not self._displayed_rows:
            self.deferred_button.grid(in_=self, row=4, column=0, columnspan=1, sticky="w")
        self._fit_status()
        self._fit_review()

    def _fit_review(self, _event=None):
        """Budget the list from the space shared with the PDF, not its last painted height."""
        if not self.fold_button.instate(["selected"]) or not self._displayed_rows:
            return
        protected = bool(self.override.winfo_manager())
        button = self.deferred_button
        shared = bool(self._deferred_text and protected and
                      self.winfo_width() >= self.override.winfo_reqwidth() + button.winfo_reqwidth() + 28)
        if self._deferred_text:
            if shared:
                button.grid(in_=self.body, row=3, column=0, columnspan=2, sticky="e")
            else:
                button.grid(in_=self, row=4, column=0, columnspan=1, sticky="w")

        # Preserve the original row, page evidence and explicit permission.
        # Compact lists still support keyboard navigation, scrolling and multi-select.
        if self._review_space is None:
            return
        style = ttk.Style(self)
        row = int(style.lookup("Treeview", "rowheight") or 28)
        font = style.lookup("Treeview", "font") or "TkDefaultFont"
        kind_width = self.tk.getint(self.tk.call("font", "measure", font, "标题、页码")) + 12
        if self.tree.column("kind", "width") != kind_width:
            self.tree.column("kind", width=kind_width)
        if not self._list_open:
            return
        fixed = self.fold_button.master.winfo_reqheight() + self.footer.winfo_reqheight() + 15
        for widget in (self.line, self.detail, self.status_label):
            if widget.winfo_manager():
                fixed += widget.winfo_reqheight()
        protection = self.override.winfo_reqheight() + 2 if protected else 0
        deferred = button.winfo_reqheight() if self._deferred_text else 0
        fixed += max(protection, deferred) if shared else protection + deferred
        # Keep at least three lines of PDF context and room for its scrollbar.
        # A short list should lose its heading before it loses a second item.
        space = self._review_space() - fixed - max(124, 3 * row + 24)
        count = min(3, len(self._displayed_rows))
        headings = space >= (count + 1) * row + 6
        height = min(count, max(1, (space - 4) // row - int(headings)))
        self._size_list(height, headings)

    def _size_list(self, height, headings=True):
        layout = height, headings, len(self._displayed_rows) > height
        if self._list_layout == layout:
            return
        self._list_layout = layout
        self.tree.configure(height=height, show="headings" if headings else "")
        if layout[2]:
            self.list_scroll.grid()
        else:
            self.list_scroll.grid_remove()
        if self._list_open and self.tree.focus():
            self.tree.see(self.tree.focus())

    def _fit_status(self, event=None):
        label, text = self.status_label, self.status.get()
        if not text or not self.fold_button.instate(["selected"]):
            label.grid_remove()
            return
        width = event.width if event else label.winfo_width()
        full, shortened = text, False
        if width > 1:
            font = ttk.Style(label).lookup("PaperDetail.TLabel", "font") or "TkDefaultFont"
            length = self.tk.call("font", "measure", font, text)
            # Keep page evidence together, even if a long note before it
            # would otherwise wrap to several lines and displace the PDF.
            if length > width or "\n" in text:
                parts = text.rsplit("　", 1)
                if len(parts) == 2 or length > 2 * width or "\n" in text:
                    face = tkfont.nametofont(str(font), root=label)
                    visible = [fit_text(part.replace("\n", " "), face, width) for part in parts]
                    shortened = visible != parts
                    text = "\n".join(visible)
        else:
            width = 0
        tip = full if shortened else ""
        if self._status_tip.text != tip:
            self._status_tip.hide()
            self._status_tip.text = tip
        if label.cget("text") != text or str(label.cget("wraplength")) != str(width):
            label.configure(text=text, wraplength=width, takefocus=shortened)
        if event is None:
            label.grid()

    def _browse(self):
        if self._list_open and self._whole_document and self._batch_ids:
            return self._select_changes()
        rows = self.tree.get_children()
        if not rows:
            return
        active = self.tree.focus()
        position = (rows.index(active) + 1) % len(rows) if active in rows else 0
        self._choose(rows[position])

    def _select_changes(self, _event=None):
        ids = self._batch_ids
        self.tree.selection_set(ids)
        if ids:
            self.tree.focus(ids[0])
            self.tree.see(ids[0])
        self.selected()
        if not ids:
            self.status.set("没有可批量采纳的差异。请单独核对页码或受保护条目。")
        return "break"

    def _fit_actions(self):
        if not self._displayed_rows:
            return
        records = self.records()
        record = records[0] if len(records) == 1 else None
        can_apply = bool(records) and all(self._actionable(r) for r in records)
        show_manual = record is not None and (self._list_open or not can_apply)
        batch = bool(self._list_open and self._whole_document and self._batch_ids)
        show_browse = len(self._displayed_rows) > 1
        browse_text = "选已定位项" if batch else "下一项"
        fields = self._fields(record)
        group = self._required_group(records)
        show_keep = self._ai and bool(fields) and not group
        keep_text = "撤回保留" if record and record.id in self.kept else "保留原文"
        primary = "采纳所选" if self._list_open else "采纳此项"
        if group:
            primary = f"查看关联 {len(group)} 项"
        elif len(fields) == 1:
            primary = FIELD_LABELS[fields[0]]
        elif len(records) > 1:
            primary = f"采纳 {len(records)} 项"
        self.browse_button.configure(text=browse_text)
        self.keep_button.configure(text=keep_text)
        self.apply_button.configure(text=primary, state="normal" if can_apply else "disabled")
        self.manual_button.configure(style="Sheet.TButton" if can_apply else "Accent.TButton")
        required = sum(w.winfo_reqwidth() + 6 for w, visible in (
            (self.apply_button, can_apply), (self.manual_button, show_manual),
            (self.browse_button, show_browse), (self.keep_button, show_keep), (self.more, len(fields) > 1))
            if visible)
        compact = can_apply and self.footer.winfo_width() < required
        layout = (batch, can_apply, show_manual, show_browse, show_keep, keep_text, fields, compact,
                  id(record) if len(fields) > 1 else None)
        if layout == self._action_layout:
            return
        self._action_layout = layout
        for button in (self.more, self.browse_button, self.manual_button, self.keep_button, self.apply_button):
            button.grid_remove()
        self.more_menu.delete(0, "end")
        if len(fields) > 1:
            self._field_commands(self.more_menu, fields, record)
        if compact:
            if show_browse:
                self.more_menu.add_command(label=browse_text, command=self._browse)
            if show_keep:
                self.more_menu.add_command(label=keep_text, command=self._keep)
            if show_manual:
                self.more_menu.add_command(label="定位手改", command=self.manual)
        else:
            if show_browse:
                self.browse_button.grid(row=0, column=0, sticky="w")
            if show_keep:
                self.keep_button.grid(row=0, column=2, sticky="e")
            if show_manual:
                self.manual_button.grid(row=0, column=3, sticky="e")
        if self.more_menu.index("end") is not None:
            self.more.grid(row=0, column=0 if compact else 4, sticky="w", padx=(0 if compact else 5, 0))
        if can_apply:
            self.apply_button.grid(row=0, column=5, sticky="e", padx=(6, 0))

    def _required_group(self, records):
        if not self._groups:
            return set()
        selected = {r.id for r in records}
        related = set()
        for key in selected:
            if key not in related and key in self._groups:
                related.update(self._groups[key])
        return related | selected if related - selected else set()

    def _keep(self):
        rows = self.records()
        if len(rows) != 1 or not self._fields(rows[0]):
            return
        record = rows[0]
        if record.id in self.kept:
            del self.kept[record.id]
        else:
            self.kept[record.id] = (record.before, record.after)
        self._show_diff(self.diff, after_candidate=record.candidate_index)
        if self._on_fold:
            self._on_fold()
        self.focus_review()

    def _toggle_deferred(self):
        self._review_deferred = not self._review_deferred
        self._show_diff(self.diff)
        if self._on_fold:
            self._on_fold()
        self.focus_review()

    def refresh_comparison(self):
        diff = self.compare()
        self.adopted.intersection_update(r.id for r in diff.records if r.kind == "existing")
        self._show_diff(diff)

    def _actionable(self, record):
        return record.kind in ("new", "change") and record.id not in self.adopted

    def _choose(self, iid):
        self.tree.focus(iid)
        self.tree.selection_set(iid)
        self.tree.see(iid)
        self.selected()

    def _show_diff(self, diff, *, after_candidate=None):
        active = self.tree.focus()
        self.diff = diff
        self.tree.selection_remove(*self.tree.selection())
        self.override_protected.set(False)
        self.override.grid_remove()
        self._groups = linked_changes(diff.records) if self._ai else {}
        pending, deferred = {}, {}
        for i, record in enumerate(diff.records):
            if record.kind == "existing" or record.id in self.adopted:
                continue
            if record.id in self.kept and (self.kept[record.id] != (record.before, record.after)
                                           or record.id in self._groups):
                del self.kept[record.id]
            item = str(i)
            title = (record.after or record.before).title
            if record.id in self.kept:
                deferred[item] = "已保留", title
            elif self._ai and record.id not in self._groups and format_only(record):
                deferred[item] = "仅格式", title
            else:
                pending[item] = difference_label(record), title
        if not deferred:
            self._review_deferred = False
        kept = sum(kind == "已保留" for kind, _ in deferred.values())
        self._deferred_text = " · ".join(filter(None, (
            f"格式差异 {len(deferred) - kept}" if len(deferred) > kept else "",
            f"已保留 {kept}" if kept else "")))
        self._deferred_tip.text = self._deferred_text + "。复看不会重新识别或修改草稿。"
        summary = f"复看 {len(deferred)} 项" if 0 < kept < len(deferred) else self._deferred_text
        self.deferred_button.configure(text="返回待处理" if self._review_deferred else summary)
        rows = deferred if self._review_deferred else pending
        sync_rows(self.tree, self._displayed_rows, rows)
        self._displayed_rows = rows
        self._size_list(min(len(rows) or 1, 3))
        self._batch_ids = [] if self._review_deferred else [iid for iid in batch_candidates(diff) if iid in rows]
        if self._groups:
            eligible = {diff.records[int(i)].id for i in self._batch_ids}
            blocked = set()
            for key in self._groups.keys() - eligible:
                if key not in blocked:
                    blocked.update(self._groups[key])
            self._batch_ids = [i for i in self._batch_ids if diff.records[int(i)].id not in blocked]
        self._last_displayed = None
        self.selection_hint = ""
        if not rows:
            if self.adopted:
                self.selection_hint = f"本次对照完成，已采纳 {len(self.adopted)} 项。"
            elif deferred:
                self.selection_hint = "没有其他待处理差异。可在下方复看。"
            elif diff.records:
                self.selection_hint = "所核对的条目均一致，没有待处理差异。"
            else:
                self.selection_hint = "所选范围没有可对照的条目。"
            self.apply_button.state(["disabled"])
            self._list_open = False
            self._clear_detail()
        else:
            candidates = [iid for iid in rows if self._actionable(diff.records[int(iid)])]
            if after_candidate is not None:
                active = next((iid for iid in candidates if diff.records[int(iid)].candidate_index > after_candidate),
                              next(iter(candidates or rows)))
            elif active not in rows:
                active = next(iter(candidates or rows))
            self._choose(active)
        if not self.tree.selection():
            self.status.set(self.selection_hint)
        self._layout()

    def _colors(self, _event=None):
        style = ttk.Style(self)
        self.line.configure(background=style.lookup("Paper.TFrame", "background"))
        self.detail.configure(background=style.lookup("Paper.TFrame","background"),
                              foreground=style.lookup("TLabel","foreground"))
        for tag, role in (("original", "Source.Diff.TLabel"), ("changed", "Target.Diff.TLabel")):
            self.detail.tag_configure(tag, foreground=style.lookup(role, "foreground"),
                                      background=style.lookup(role, "background"),
                                      underline=tag == "changed", overstrike=tag == "original")

    def show_line(self, photo=None, detail=None):
        self._fit_line, self._large_line = photo, detail
        self.line.configure(takefocus=bool(detail), cursor="sb_h_double_arrow" if detail else "")
        self.line.coords(self._line_image, 0, 18)
        self.line.itemconfigure(self._line_image, image=photo or "")
        if photo is None:
            self.line.grid_remove()
        else:
            self.line.grid()

    def _pan_line(self, event):
        """Move one pre-rendered crop. No PDF or network work during pointer motion."""
        if self._large_line is None:
            return
        width = self.line.winfo_width()
        overflow = max(0, self._large_line.width() - width)
        photo = self._large_line
        if event.type == tk.EventType.Motion:
            x = -round(overflow * event.x / max(1, width - 1))
        elif event.type == tk.EventType.KeyPress:
            current = self.line.coords(self._line_image)[0]
            x = {"Home": 0, "End": -overflow, "Left": current+32, "Right": current-32}[event.keysym]
        else:
            photo, x = self._fit_line, 0
        self.line.itemconfigure(self._line_image, image=photo)
        self.line.coords(self._line_image, min(0, max(-overflow, x)), 18)
        return "break"

    def records(self):
        return [self.diff.records[int(i)] for i in self.tree.selection()]

    def _clear_detail(self):
        self._last_displayed = None
        self.detail.configure(state="normal")
        self.detail.delete("1.0", "end")
        self.detail.configure(state="disabled")
        self.on_point(None)

    def display(self, record):
        if self._last_displayed is record:
            return
        self._last_displayed = record
        old, new = record.before, record.after
        self.detail.configure(state="normal")
        self.detail.delete("1.0", "end")
        excerpt = False
        if old and new and old.title != new.title:
            changes = SequenceMatcher(None, old.title, new.title, autojunk=False).get_opcodes()
            # A one-character correction at the end of a long title can otherwise
            # be below the fold on both lines. Keep both full titles underneath.
            if (max(len(old.title), len(new.title)) > 30 or old.printed_page != new.printed_page
                    or old.pdf_page != new.pdf_page or old.level != new.level):
                # A spacing cleanup near the start must not hide a later OCR substitution.
                edits = [change for change in changes if change[0] != "equal"]
                _, a, b, c, d = next((change for change in edits
                                      if old.title[change[1]:change[2]].strip()
                                      or new.title[change[3]:change[4]].strip()), edits[0])
                if max(b - a, d - c) <= 8:
                    excerpt = True
                    for prefix, title, start, end, tag in (("", old.title, a, b, "original"),
                                                          ("  →  ", new.title, c, d, "changed")):
                        self.detail.insert("end", prefix + title[max(0, start - 4):start].lstrip(" ：:，、"))
                        self.detail.insert("end", title[start:end] or "∅", (tag,))
                        self.detail.insert("end", title[end:end + 4])
                    self.detail.insert("end", "\n")
            for side, (label, title) in enumerate((("原　", old.title), ("改　", new.title))):
                tag = "changed" if side else "original"
                self.detail.insert("end", ("\n" if side else "") + label)
                for kind, a, b, c, d in changes:
                    self.detail.insert("end", title[c:d] if side else title[a:b], (tag,) if kind != "equal" else ())
        else:
            self.detail.insert("end", (new or old).title)
        fields = []
        for field, label in (("level", "层级"), ("printed_page", "印刷页"), ("pdf_page", "PDF 页")):
            a, b = getattr(old, field, None), getattr(new, field, None)
            if old and new:
                if a != b:
                    fields.append(f"{label} {a if a is not None else '未知'} → {b if b is not None else '未知'}")
            elif a is not None or b is not None:
                fields.append(f"{label} {b if new else a}")
        if record.kind == "change" and record.parent_id:
            fields.append("上级目录有调整")
        if fields:
            summary = "　".join(fields)
            if excerpt:
                self.detail.insert("2.0", summary + "\n")
            else:
                self.detail.insert("end", "\n" + summary)
        lines = int(self.detail.index("end-1c").split(".")[0])
        self.detail.configure(state="disabled", height=2 if excerpt and fields else min(3, max(2, lines)))
        self.detail.yview_moveto(0)
        if self.fold_button.instate(["selected"]):
            self.on_point(record)

    def selected(self, _event=None):
        records = self.records()
        selection = self.tree.selection()
        if getattr(self, "_selection", None) != selection:
            self.override_protected.set(False)
        self._selection = selection
        if any(r.protected and self._actionable(r) for r in records):
            self.override.grid(row=3, column=0, columnspan=2, sticky="w", pady=(2, 0))
        else:
            self.override.grid_remove()
        if records:
            active = self.tree.focus()
            iid = active if active in selection else selection[0]
            record = self.diff.records[int(iid)]
            self.display(record)
            rank = self.tree.index(iid) + 1
            self.list_button.configure(text=f"清单 {rank}/{len(self._displayed_rows)}")
            note = record.after.note if record.after else ""
            model_note = note[note.index("模型建议"):].split("。", 1)[0] if "模型建议" in note else ""
            notes = [text for text in (record.message, model_note) if text]
            if len(records) > 1:
                notes.insert(0, f"已选 {len(records)} 项")
            elif record.id in self._groups:
                notes.insert(0, f"父子章节共 {len(self._groups[record.id])} 项，请一并核对")
            elif self._review_deferred:
                notes.insert(0, self._displayed_rows[iid][0])
            if len(records) == 1:
                notes.append(self.diff.evidence(record, self._ai))
            self.status.set(" · ".join(notes))
        else:
            if self._last_displayed is not None:
                self._clear_detail()
            self.list_button.configure(text=f"差异清单 ({len(self._displayed_rows)})")
            self.status.set(self.selection_hint)
        self._fit_actions()
        self._fit_review()

    def apply(self, field=None):
        records = self.records()
        if any(r.kind in ("ambiguous","missing") for r in records):
            self.status.set("待定位或未读出项须手工校对，请只选新增或有变化的条目。")
            return
        accepted = [r for r in records if self._actionable(r)]
        if not accepted:
            return
        group = self._required_group(accepted)
        if group:
            self._list_open = True
            self._layout()
            ids = [i for i in self._displayed_rows if self.diff.records[int(i)].id in group]
            self.tree.selection_set(ids)
            self.tree.focus(ids[0])
            self.tree.see(ids[0])
            self.selected()
            self.tree.focus_set()
            return
        fields = self._fields(accepted[0]) if len(accepted) == 1 else ()
        if field and field not in fields:
            return
        if self._ai and len(fields) == 1:
            field = fields[0]
        locked = [r.id for r in accepted if r.protected]
        if locked and not self.override_protected.get():
            self.status.set("受保护项，请先勾选允许替换。")
            return
        try:
            applied = (self.accept_field(accepted[0], field) if field
                       else self.on_apply([r.id for r in accepted], locked))
            if applied:
                diff = self.compare()
                partial = field and len(fields) > 1
                if not partial:
                    self.adopted.update(r.id for r in accepted)
                for record in accepted:
                    self.kept.pop(record.id, None)
                self._show_diff(diff, after_candidate=None if partial else max(r.candidate_index for r in accepted))
                if self._on_fold:
                    self._on_fold()
                if self._list_open:
                    self.tree.focus_set()
                elif self.apply_button.winfo_manager():
                    self.apply_button.focus_set()
                else:
                    self.focus_review()
        except StaleRecognition:
            try:
                self.refresh_comparison()
                self.selection_hint = "草稿已变化，已用同一份识别结果重新对照。请重新选择。"
                self.status.set(self.selection_hint)
            except (BookmarkError, ValueError, OSError) as error:
                self.status.set(str(error))
        except (BookmarkError, ValueError, OSError) as error:
            self.status.set(str(error))

    def manual(self):
        records = self.records()
        if len(records) != 1:
            self.status.set("请先选择一条候选。")
            return
        self.on_manual(records[0])

    def close(self, event=None, *, restore=True):
        self.destroy()
        self.on_close(restore)
        return "break"

    def destroy(self):
        self._fit_line = self._large_line = None
        self.status.trace_remove("write", self._status_trace)
        super().destroy()
