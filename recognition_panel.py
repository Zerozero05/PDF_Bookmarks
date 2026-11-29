"""In-place candidate review beside the source image. Adoption belongs to the editor."""
from difflib import SequenceMatcher
import tkinter as tk
from tkinter import ttk

from bookmarks_core import BookmarkError


LABELS = {"existing": "相同", "change": "有变化", "new": "新增", "ambiguous": "待定位", "missing": "未读出"}


class RecognitionPanel(ttk.Frame):
    def __init__(self, parent, diff, method, *, on_apply, on_point, on_close, on_manual):
        super().__init__(parent, padding=(7, 3), style="Paper.TFrame")
        self.diff = diff
        self.on_apply, self.on_point = on_apply, on_point
        self.on_close, self.on_manual = on_close, on_manual
        self.status = tk.StringVar(self)
        self.override_protected = tk.BooleanVar(self)
        heading = ttk.Frame(self, style="Paper.TFrame")
        heading.pack(fill="x")
        self.fold_button = ttk.Button(heading, text=method, style="Disclosure.TButton",
                                      command=lambda: show_details(not body.winfo_manager()))
        self.fold_button.state(["selected"])
        self.fold_button.pack(side="left")
        self.close_button = ttk.Button(heading, text="关闭对照", command=self.close, width=8)
        self.close_button.pack(side="right")
        body = ttk.Frame(self, style="Paper.TFrame")
        body.pack(fill="x", pady=(3, 0))
        body.columnconfigure(0, weight=1)
        self.tree = ttk.Treeview(body, columns=("kind", "title"), show="headings", height=3, selectmode="extended")
        for column, label, width in (("kind","差异",76), ("title","目录项",160)):
            self.tree.heading(column, text=label, anchor="w")
            self.tree.column(column, width=width, minwidth=50, stretch=column=="title")
        self.tree.grid(row=0, column=0, sticky="ew")
        bar = ttk.Scrollbar(body, command=self.tree.yview)
        bar.grid(row=0, column=1, sticky="ns")
        self.tree.configure(yscrollcommand=bar.set)
        self.detail = tk.Text(body, height=4, width=1, padx=5, pady=2, wrap="word",
                              borderwidth=0, highlightthickness=0, state="disabled", font="TkDefaultFont")
        self.detail.grid(row=1, column=0, columnspan=2, sticky="nsew", pady=3)
        detail_scroll = ttk.Scrollbar(body, command=self.detail.yview)
        detail_scroll.grid(row=1, column=2, sticky="ns")
        self.detail.configure(yscrollcommand=detail_scroll.set)
        def fit_detail(event):
            wide = event.width >= 600
            if int(self.detail.grid_info()["row"]) == int(not wide):
                return
            body.columnconfigure(2, weight=2 if wide else 0)
            self.detail.grid_configure(row=0 if wide else 1, column=2 if wide else 0,
                                       columnspan=1 if wide else 2)
            detail_scroll.grid_configure(row=0 if wide else 1, column=3 if wide else 2)
        body.bind("<Configure>", fit_detail)
        self.detail.bind("<<ThemeChanged>>", self._colors)
        self._colors()
        footer = ttk.Frame(self, style="Paper.TFrame")
        footer.pack(fill="x")
        self.apply_button = ttk.Button(footer, text="采纳所选", style="Accent.TButton", state="disabled", command=self.apply)
        self.apply_button.pack(side="right")
        self.manual_button = ttk.Button(footer, text="定位手改", command=self.manual)
        self.manual_button.pack(side="right", padx=3)
        self.override = ttk.Checkbutton(footer, text="允许替换受保护项", variable=self.override_protected)
        status = ttk.Label(self, textvariable=self.status, style="PaperDetail.TLabel", width=1, anchor="w")
        status.pack(fill="x")
        def show_details(visible):
            if visible:
                body.pack(fill="x", pady=(3, 0))
                footer.pack(fill="x")
                status.pack(fill="x")
            else:
                for widget in (body, footer, status):
                    widget.pack_forget()
            self.fold_button.state(["selected" if visible else "!selected"])
        status.bind("<Configure>", lambda e: status.configure(wraplength=max(100, e.width))
                    if str(status.cget("wraplength")) != str(max(100, e.width)) else None)
        order = sorted(range(len(diff.records)), key=lambda i: diff.records[i].kind=="existing")
        for i in order:
            r = diff.records[i]
            self.tree.insert("", "end", iid=str(i), values=(LABELS[r.kind], (r.after or r.before).title))
        self.status.set("选中候选可对照原行。Ctrl / Shift 可多选。")
        self.tree.bind("<<TreeviewSelect>>", self.selected)
        self.bind("<Escape>", self.close)
        self.tree.bind("<Escape>", self.close)
        if order:
            # Preview the first change; accepting always requires an explicit selection.
            self.display(diff.records[order[0]])
        self.tree.focus_set()

    def _colors(self, _event=None):
        style = ttk.Style(self)
        self.detail.configure(background=style.lookup("Paper.TFrame","background"),
                              foreground=style.lookup("TLabel","foreground"))
        self.detail.tag_configure("changed", foreground=style.lookup("Accent.TButton","foreground"),
                                  background=style.lookup("Accent.TButton","background"))

    def records(self):
        return [self.diff.records[int(i)] for i in self.tree.selection()]

    def display(self, record):
        old, new = record.before, record.after
        titles = [entry.title if entry else "—" for entry in (old, new)]
        changes = SequenceMatcher(None, *titles, autojunk=False).get_opcodes()
        self.detail.configure(state="normal")
        self.detail.delete("1.0","end")
        for side, label in enumerate(("草稿", "候选")):
            self.detail.insert("end",label+"　")
            for kind, a, b, c, d in changes:
                start, end = (a,b) if side==0 else (c,d)
                self.detail.insert("end", titles[side][start:end], ("changed",) if kind!="equal" else ())
            self.detail.insert("end","\n")
        for field, label in (("level","层级"), ("printed_page","印刷页"), ("pdf_page","PDF 页")):
            a, b = (getattr(entry, field, None) for entry in (old, new))
            left, right = ("未知" if value is None else str(value) for value in (a,b))
            self.detail.insert("end", label + " ")
            self.detail.insert("end", left if a==b else left+" → "+right, ("changed",) if a!=b else ())
            self.detail.insert("end", "　")
        self.detail.configure(state="disabled")
        self.detail.yview_moveto(0)
        self.on_point(record)

    def selected(self, _event=None):
        records = self.records()
        self.override_protected.set(False)
        if any(r.protected and r.kind=="change" for r in records):
            self.override.pack(side="left")
        else:
            self.override.pack_forget()
        self.apply_button.configure(state="normal" if any(r.kind in ("new","change") for r in records) else "disabled")
        if records:
            record = records[0]
            self.display(record)
            note = record.after.note if record.after else ""
            model_note = note[note.index("模型建议"):].split("。", 1)[0] if "模型建议" in note else ""
            notes = [text for text in (record.message, model_note) if text]
            self.status.set(" · ".join(notes) or f"已选 {len(records)} 项 · 来源 PDF 第 {record.source_page} 页")
        else:
            self.status.set("选中候选可对照原行。Ctrl / Shift 可多选。")

    def apply(self):
        records = self.records()
        if any(r.kind in ("ambiguous","missing") for r in records):
            self.status.set("待定位或未读出项须手工校对，请只选新增或有变化的条目。")
            return
        accepted = [r for r in records if r.kind in ("new","change")]
        if not accepted:
            return
        locked = [r.id for r in accepted if r.protected]
        if locked and not self.override_protected.get():
            self.status.set("所选包含受保护的条目，如需替换请明确勾选允许。")
            return
        try:
            if self.on_apply([r.id for r in accepted], locked):
                self.close(restore=False)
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
