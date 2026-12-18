"""In-place candidate review beside the source image. Adoption belongs to the editor."""
from difflib import SequenceMatcher
import tkinter as tk
from tkinter import ttk

from bookmarks_core import BookmarkError
from review_tools import StaleRecognition
from ui_theme import add_tooltip


LABELS = {"existing": "相同", "change": "有变化", "new": "新增", "ambiguous": "待定位", "missing": "未读出"}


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
                 whole_document=False, adopted=None, on_fold=None):
        super().__init__(parent, padding=(7, 3), style="Paper.TFrame")
        self.compare = compare
        self.on_apply, self.on_point = on_apply, on_point
        self.on_close, self.on_manual = on_close, on_manual
        self.adopted = set() if adopted is None else adopted
        self._displayed_rows = {}
        self.accept_field = None
        self._list_open = False
        self._whole_document = whole_document
        self._last_displayed = None
        self._action_layout = None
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
        bar = ttk.Scrollbar(self.list_frame, command=self.tree.yview)
        bar.grid(row=0, column=1, sticky="ns")
        self.tree.configure(yscrollcommand=bar.set)
        self.detail = tk.Text(self.body, height=2, width=1, padx=5, pady=2, wrap="word",
                              borderwidth=0, highlightthickness=0, state="disabled", font="TkDefaultFont")
        self.detail.grid(row=1, column=0, sticky="ew")
        detail_scroll = ttk.Scrollbar(self.body, command=self.detail.yview)
        detail_scroll.grid(row=1, column=1, sticky="ns")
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

        self.footer = ttk.Frame(self, style="Paper.TFrame")
        self.footer.grid(row=2, column=0, sticky="ew", pady=(3, 0))
        self.footer.columnconfigure(1, weight=1)
        self.browse_button = ttk.Button(self.footer, style="Sheet.TButton", command=self._browse)
        self.manual_button = ttk.Button(self.footer, text="定位手改", command=self.manual)
        self.apply_button = ttk.Button(self.footer, style="Accent.TButton", command=self.apply)
        self.more = ttk.Menubutton(self.footer, text="对照操作", style="Secondary.TMenubutton")
        self.more_menu = tk.Menu(self.more, tearoff=False)
        self.more.configure(menu=self.more_menu)
        self.footer.bind("<Configure>", lambda _event: self._fit_actions())
        self.status_label = ttk.Label(self, textvariable=self.status, style="PaperDetail.TLabel", width=1, anchor="w")
        self.status_label.grid(row=3, column=0, sticky="ew")
        self.status_label.bind("<Configure>", lambda e: self.status_label.configure(wraplength=max(100, e.width))
                               if str(self.status_label.cget("wraplength")) != str(max(100, e.width)) else None)
        self._status_trace = self.status.trace_add("write", lambda *_: self._fit_status())
        self.tree.bind("<<TreeviewSelect>>", self.selected)
        if whole_document:
            self.tree.bind("<Control-a>", self._select_changes)
        self.bind("<Escape>", self.close)
        self.tree.bind("<Escape>", self.close)
        self.detail.bind("<Button-3>", self._field_menu)
        self.detail.bind("<Shift-F10>", self._field_menu)
        add_tooltip(self.detail, "右键可单独采纳标题、层级或页码。")
        self._show_diff(diff, select_first=True)
        self.focus_review()

    def _field_menu(self, event):
        records = self.records()
        if len(records) != 1 or not self.accept_field:
            return
        record = records[0]
        if record.kind != "change" or record.parent_id or not record.before:
            return
        old, new = record.before, record.after
        def accept(field):
            if self.records() != [record]:
                return
            try:
                if self.accept_field(record, field):
                    self.refresh_comparison()
            except (BookmarkError, OSError, ValueError) as error:
                self.status.set(str(error))
        if hasattr(self, "_field_popup"):
            self._field_popup.destroy()
        menu = self._field_popup = tk.Menu(self, tearoff=False)
        for field, caption, changed in (
                ("title", "只采纳标题", old.title != new.title),
                ("level", "只采纳层级", old.level != new.level),
                ("page", "只采纳页码", (old.printed_page, old.pdf_page) != (new.printed_page, new.pdf_page))):
            if changed:
                menu.add_command(label=caption, command=lambda f=field: accept(f))
        try:
            if menu.index("end") is not None:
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
        self._fit_status()

    def _fit_status(self):
        if self.status.get() and self.fold_button.instate(["selected"]):
            self.status_label.grid()
        else:
            self.status_label.grid_remove()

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
        can_apply = bool(records) and all(self._actionable(r) for r in records)
        show_manual = len(records) == 1 and (self._list_open or not can_apply)
        batch = self._list_open and self._whole_document and self._batch_ids
        show_browse = len(self._displayed_rows) > 1
        browse_text = "选已定位项" if batch else "下一项"
        self.browse_button.configure(text=browse_text)
        self.apply_button.configure(text="采纳所选" if self._list_open else "采纳此项",
                                    state="normal" if can_apply else "disabled")
        self.manual_button.configure(style="Sheet.TButton" if can_apply else "Accent.TButton")
        required = sum(w.winfo_reqwidth() + 8 for w, visible in (
            (self.apply_button, can_apply), (self.manual_button, show_manual), (self.browse_button, show_browse))
            if visible)
        compact = can_apply and self.footer.winfo_width() < required
        layout = batch, can_apply, show_manual, show_browse, compact
        if layout == self._action_layout:
            return
        self._action_layout = layout
        for button in (self.more, self.browse_button, self.manual_button, self.apply_button):
            button.grid_remove()
        if compact and (show_manual or show_browse):
            self.more_menu.delete(0, "end")
            if show_browse:
                self.more_menu.add_command(label=browse_text, command=self._browse)
            if show_manual:
                self.more_menu.add_command(label="定位手改", command=self.manual)
            self.more.grid(row=0, column=0, sticky="w")
        else:
            if show_browse:
                self.browse_button.grid(row=0, column=0, sticky="w")
            if show_manual:
                self.manual_button.grid(row=0, column=2, sticky="e")
        if can_apply:
            self.apply_button.grid(row=0, column=3, sticky="e", padx=(6, 0))

    def refresh_comparison(self):
        diff = self.compare()
        self.adopted.intersection_update(r.id for r in diff.records if r.kind == "existing")
        self._show_diff(diff, select_first=True)

    def _actionable(self, record):
        return record.kind in ("new", "change") and record.id not in self.adopted

    def _choose(self, iid):
        self.tree.focus(iid)
        self.tree.selection_set(iid)
        self.tree.see(iid)
        self.selected()

    def _show_diff(self, diff, *, after_candidate=None, select_first=False):
        active = self.tree.focus()
        self.diff = diff
        self.tree.selection_remove(*self.tree.selection())
        self.override_protected.set(False)
        self.override.grid_remove()
        rows = {str(i): (difference_label(record), (record.after or record.before).title)
                for i, record in enumerate(diff.records) if record.kind != "existing" and record.id not in self.adopted}
        obsolete = self._displayed_rows.keys() - rows.keys()
        if obsolete:
            self.tree.delete(*obsolete)
        for iid, values in rows.items():
            if iid not in self._displayed_rows:
                self.tree.insert("", "end", iid=iid, values=values)
            elif values != self._displayed_rows[iid]:
                self.tree.item(iid, values=values)
        if self.tree.get_children() != tuple(rows):
            self.tree.set_children("", *rows)
        self._displayed_rows = rows
        self._batch_ids = [iid for iid in batch_candidates(diff) if iid in rows]
        self._last_displayed = None
        self.selection_hint = ""
        if not rows:
            if self.adopted:
                self.selection_hint = f"本次对照完成，已采纳 {len(self.adopted)} 项。"
            elif diff.records:
                self.selection_hint = "所核对的条目均一致，没有待处理差异。"
            else:
                self.selection_hint = "所选范围没有可对照的条目。"
            self.detail.configure(state="normal")
            self.detail.delete("1.0", "end")
            self.detail.configure(state="disabled")
            self.apply_button.state(["disabled"])
            self._list_open = False
            self.on_point(None)
        else:
            candidates = [iid for iid in rows if self._actionable(diff.records[int(iid)])]
            if after_candidate is not None:
                active = next((iid for iid in candidates if diff.records[int(iid)].candidate_index > after_candidate),
                              next(iter(candidates or rows)))
            elif active not in rows:
                active = next(iter(candidates or rows))
            if select_first or after_candidate is not None:
                self._choose(active)
        if not self.tree.selection():
            self.status.set(self.selection_hint)
        self._layout()

    def _colors(self, _event=None):
        style = ttk.Style(self)
        self.detail.configure(background=style.lookup("Paper.TFrame","background"),
                              foreground=style.lookup("TLabel","foreground"))
        for tag, role in (("original", "Source.Diff.TLabel"), ("changed", "Target.Diff.TLabel")):
            self.detail.tag_configure(tag, foreground=style.lookup(role, "foreground"),
                                      background=style.lookup(role, "background"), underline=True)

    def records(self):
        return [self.diff.records[int(i)] for i in self.tree.selection()]

    def display(self, record):
        if self._last_displayed is record:
            return
        self._last_displayed = record
        old, new = record.before, record.after
        self.detail.configure(state="normal")
        self.detail.delete("1.0", "end")
        if old and new and old.title != new.title:
            changes = SequenceMatcher(None, old.title, new.title, autojunk=False).get_opcodes()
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
            self.detail.insert("end", "\n" + "　".join(fields))
        lines = int(self.detail.index("end-1c").split(".")[0])
        self.detail.configure(state="disabled", height=min(3, max(2, lines)))
        self.detail.yview_moveto(0)
        self.on_point(record)

    def selected(self, _event=None):
        records = self.records()
        selection = self.tree.selection()
        if getattr(self, "_selection", None) != selection:
            self.override_protected.set(False)
        self._selection = selection
        if any(r.protected and self._actionable(r) for r in records):
            self.override.grid(row=2, column=0, columnspan=2, sticky="w", pady=(2, 0))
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
            self.status.set(" · ".join(notes))
        else:
            self.list_button.configure(text=f"差异清单 ({len(self._displayed_rows)})")
            self.status.set(self.selection_hint)
        self._fit_actions()

    def apply(self):
        records = self.records()
        if any(r.kind in ("ambiguous","missing") for r in records):
            self.status.set("待定位或未读出项须手工校对，请只选新增或有变化的条目。")
            return
        accepted = [r for r in records if self._actionable(r)]
        if not accepted:
            return
        locked = [r.id for r in accepted if r.protected]
        if locked and not self.override_protected.get():
            self.status.set("所选包含受保护的条目，如需替换请明确勾选允许。")
            return
        try:
            if self.on_apply([r.id for r in accepted], locked):
                self.adopted.update(r.id for r in accepted)
                self._show_diff(self.compare(), after_candidate=max(r.candidate_index for r in accepted))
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
        self.status.trace_remove("write", self._status_trace)
        super().destroy()
