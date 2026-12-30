"""On-demand review windows; all changes require explicit caller transactions."""

from copy import deepcopy
import sqlite3
import tkinter as tk
from tkinter import ttk

from bookmarks_core import BookmarkError
from review_tools import diagnose_draft, preview_mapping, preview_titles
from ui_theme import apply_app_icon, refresh_theme_widgets


class ReviewWindow(tk.Toplevel):
    """Nonmodal, scrollable review with a stable footer and readable row detail."""

    def __init__(self, parent, title, introduction):
        super().__init__(parent)
        self._variable_traces = []
        self.withdraw()
        self.title("PDF_Bookmarks · " + title)
        self.transient(parent.winfo_toplevel())
        self.geometry("850x580")
        self.minsize(610, 440)
        apply_app_icon(self)
        self.bind("<Escape>", lambda event: self.destroy())
        self.frame = ttk.Frame(self, padding=12)
        self.frame.pack(fill="both", expand=True)
        ttk.Label(self.frame, text=title, style="Section.TLabel").pack(anchor="w")
        self.introduction = ttk.Label(self.frame, text=introduction, style="Muted.TLabel", wraplength=790)
        self.introduction.pack(anchor="w", fill="x", pady=(6, 8))
        self.introduction.bind("<Configure>", lambda event: self.introduction.configure(wraplength=max(240, event.width)))
        # Reserve the bottom before the expanding list; large fonts must not
        # push the close/apply controls outside the visible window.
        self.footer = ttk.Frame(self.frame)
        self.footer.pack(side="bottom", fill="x", pady=(10, 0))
        self.close_button = ttk.Button(self.footer, text="关闭", command=self.destroy, style="Secondary.TButton")
        self.close_button.pack(side="right")
        self.status = tk.StringVar(self)
        self.status_label = ttk.Label(self.frame, textvariable=self.status, style="Muted.TLabel", wraplength=790)
        self.status_label.pack(side="bottom", fill="x", pady=(8, 0))
        self.status_label.bind("<Configure>", lambda event: self.status_label.configure(wraplength=max(240, event.width)))
        self.body = ttk.Frame(self.frame)
        self.body.pack(fill="both", expand=True)
        self.tree = None
        self.detail = None
        self.apply_button = None

    def watch(self, variable, mode, callback):
        token = variable.trace_add(mode, callback)
        self._variable_traces.append((variable, mode, token))
        return token

    def destroy(self):
        # Variable Tcl commands belong to StringVar/BooleanVar, rather than
        # the Toplevel. Window.destroy alone leaves those callbacks alive and
        # their Python closures retain the owner, draft and Tk interpreter.
        for variable, mode, token in self._variable_traces:
            variable.trace_remove(mode, token)
        self._variable_traces.clear()
        super().destroy()
        # Closed windows can outlive their widgets. Drop Tk handles on the UI
        # thread now, before a PDF worker runs the next collection.
        self.status = self.thumbnail = None
        self.form_vars = self.override_protected = None

    def table(self, columns):
        """Columns are (key, heading, width); full text is also in the detail."""
        holder = ttk.Frame(self.body)
        holder.pack(fill="both", expand=True)
        holder.rowconfigure(0, weight=1)
        holder.columnconfigure(0, weight=1)
        self.tree = ttk.Treeview(holder, columns=[c[0] for c in columns], show="headings", selectmode="browse", height=9)
        self.tree.grid(row=0, column=0, sticky="nsew")
        for key, heading, width in columns:
            self.tree.heading(key, text=heading)
            self.tree.column(key, width=width, minwidth=min(width, 70), stretch=True)
        vertical = ttk.Scrollbar(holder, orient="vertical", command=self.tree.yview)
        vertical.grid(row=0, column=1, sticky="ns")
        horizontal = ttk.Scrollbar(holder, orient="horizontal", command=self.tree.xview)
        horizontal.grid(row=1, column=0, sticky="ew")
        self.tree.configure(yscrollcommand=vertical.set, xscrollcommand=horizontal.set)
        detail_frame = ttk.Frame(self.body)
        detail_frame.pack(fill="x", pady=(8, 0))
        self.detail = tk.Text(detail_frame, height=4, width=50, wrap="word", font="TkDefaultFont",
                              relief="flat", borderwidth=0, padx=6, pady=4, state="disabled")
        self.detail.pack(side="left", fill="both", expand=True)
        detail_scroll = ttk.Scrollbar(detail_frame, command=self.detail.yview)
        detail_scroll.pack(side="right", fill="y")
        self.detail.configure(yscrollcommand=detail_scroll.set)
        return self.tree

    def set_detail(self, text):
        self.detail.configure(state="normal")
        self.detail.delete("1.0", "end")
        self.detail.insert("1.0", text)
        self.detail.configure(state="disabled")

    def show(self):
        refresh_theme_widgets(self)
        self.deiconify()
        self.lift()
        return self

    def error(self, message):
        self.status_label.configure(style="Error.TLabel")
        self.status.set(str(message))

    def commit(self, callback, *args):
        try:
            if callback(*args) is not False:
                self.destroy()
        except (BookmarkError, ValueError, OSError, sqlite3.Error) as error:
            self.error(error)


def _page(value):
    return "未知" if value is None else str(value)


def show_vision_request(parent, page, png, base, model, on_send):
    window = ReviewWindow(parent, "AI 复核选区", f"本次仅发送第 {page} 页下方裁图。服务商可能计费，返回内容供逐条比较。")
    ttk.Label(window.body, text=f"服务地址　{base}\n视觉模型　{model}",
              wraplength=600, justify="left").pack(fill="x", pady=(0, 8))
    picture = tk.PhotoImage(master=window, data=png)
    factor = max(1, (picture.width()+689)//690, (picture.height()+249)//250)
    window.thumbnail = picture.subsample(factor)
    ttk.Label(window.body, image=window.thumbnail, anchor="center").pack(fill="both", expand=True)
    window.status.set("请核对选区包含完整标题和页码。若需要调整，关闭预览后可重新框选。")
    ttk.Button(window.footer, text="发送这张裁图", style="Accent.TButton",
               command=lambda: window.commit(on_send)).pack(side="right", padx=8)
    return window.show()


def show_issues(parent, draft, on_locate, *, numbering_style=None, require_confirmation=True):
    window = ReviewWindow(parent, "目录问题清单", "先处理阻止输出的条目。编号缺口、重复标题和页码倒退可对照原页复核。")
    window.issues = diagnose_draft(draft, numbering_style=numbering_style, require_confirmation=require_confirmation)
    window.issues.sort(key=lambda issue: issue.severity != "error")
    issue_titles = tuple(entry.title for entry in draft.entries)
    categories = {"title": "标题", "hierarchy": "层级/编号", "page": "页码", "confirmation": "人工确认"}
    severities = {"error": "保存阻塞", "warning": "复核提示", "info": "说明"}
    tree = window.table((("row", "目录项", 65), ("severity", "类型", 85), ("category", "原因", 90),
                         ("title", "标题", 220), ("reason", "说明", 330)))
    for number, issue in enumerate(window.issues):
        title = issue_titles[issue.index] if issue.index is not None else "整个目录"
        tree.insert("", "end", iid=str(number), values=(issue.index + 1 if issue.index is not None else "—",
                    severities[issue.severity], categories[issue.category], title, issue.message))
    window.locate_button = ttk.Button(window.footer, text="定位并处理", style="Accent.TButton")
    window.locate_button.pack(side="right", padx=(0, 8))

    def selected(event=None):
        selection = tree.selection()
        issue = window.issues[int(selection[0])] if selection else None
        window.locate_button.configure(state="normal" if issue and issue.index is not None else "disabled")
        if issue:
            title = issue_titles[issue.index] if issue.index is not None else "整个目录"
            window.set_detail(f"{title}\n{categories[issue.category]} · {severities[issue.severity]}\n{issue.message}")

    def locate(event=None):
        selection = tree.selection()
        if selection:
            issue = window.issues[int(selection[0])]
            if issue.index is not None:
                window.commit(on_locate, issue.index)
        return "break"

    tree.bind("<<TreeviewSelect>>", selected)
    tree.bind("<Double-1>", locate)
    tree.bind("<Return>", locate)
    window.locate_button.configure(command=locate, state="disabled")
    errors = sum(issue.severity == "error" for issue in window.issues)
    warnings = sum(issue.severity == "warning" for issue in window.issues)
    window.status.set(f"{errors} 个问题须修正 · {warnings} 条复核提示")
    if window.issues:
        tree.selection_set("0")
        selected()
    else:
        window.set_detail("当前检查没有发现问题。可返回工作台保存目录，或抽查书签的实际落点。")
    return window.show()


def chapter_index(parent, entries, chapters, locate, close):
    """Temporarily use the existing directory viewport. No separate window or persistent list."""
    frame = ttk.Frame(parent, style="Paper.TFrame")
    frame.place(relwidth=1, relheight=1)
    frame.lift()
    frame.columnconfigure(0, weight=1)
    frame.rowconfigure(1, weight=1)
    hint = ttk.Label(frame, text="按疑点数排列 · 点击或按 Enter 定位 · Esc 返回", style="PaperDetail.TLabel")
    hint.grid(row=0, column=0, columnspan=2, sticky="ew", padx=(6, 78), pady=5)
    hint.bind("<Configure>", lambda e: hint.configure(wraplength=max(80, e.width)))
    back = ttk.Button(frame, text="返回", command=close, style="Sheet.TButton", width=5)
    back.grid(row=0, column=0, columnspan=2, sticky="e", padx=5, pady=3)
    back.bind("<Escape>", close)
    tree = ttk.Treeview(frame, columns=("title", "issues", "errors"), show="headings",
                        selectmode="browse", style="Review.Treeview")
    tree.grid(row=1, column=0, sticky="nsew")
    for key, label, width in (("title", "章节 · 目录序号", 150), ("issues", "疑点 / 匹配", 100), ("errors", "需修正", 78)):
        align = "w" if key == "title" else "e"
        tree.heading(key, text=label, anchor=align)
        tree.column(key, width=width, minwidth=60, stretch=key == "title", anchor=align)
    bar = ttk.Scrollbar(frame, orient="vertical", command=tree.yview)
    bar.grid(row=1, column=1, sticky="ns")
    tree.configure(yscrollcommand=bar.set)
    targets = {}
    for chapter in chapters:
        iid = str(chapter.root)
        targets[iid] = chapter.first
        title = f"{chapter.root+1}　{entries[chapter.root].title}"
        tree.insert("", "end", iid=iid, values=(title, f"{chapter.total} / {chapter.matched}", chapter.errors))

    def jump(event):
        iid = tree.identify_row(event.y) if event.type == tk.EventType.ButtonRelease else tree.focus()
        if iid and targets[iid] is not None:
            locate(targets[iid])
        elif iid:
            hint.configure(text="这一章的匹配项未发现本地规则疑点。Esc 返回。")
        return "break"

    tree.bind("<Return>", jump)
    tree.bind("<ButtonRelease-1>", jump)
    tree.bind("<Escape>", close)
    if chapters:
        first = str(chapters[0].root)
        tree.selection_set(first)
        tree.focus(first)
    else:
        hint.configure(text="当前筛选没有匹配项。Esc 返回后可调整范围。")
    tree.focus_set()
    return frame


def show_mapping_preview(parent, draft, mapping, on_apply=None, *, include_manual=False):
    # Validate before opening a new window; callers retain their existing draft
    # and show an invalid mapping at its original input field.
    preview = preview_mapping(draft, mapping, include_manual=include_manual, preserve_points=True)
    note = "只重算能定位到有效页的手改项。" if include_manual else "保留单独定位的页码。"
    window = ReviewWindow(parent, "页码映射影响预览", f"{note}无印刷页的条目保持原样。参与重算的条目需要重新核对。")
    window.preview = preview
    window.mapping = deepcopy(mapping)
    tree = window.table((("row", "目录项", 65), ("title", "标题", 234), ("printed", "印刷页", 70),
                         ("before", "原 PDF 页", 90), ("after", "新 PDF 页", 90), ("confirmed", "原确认状态", 100)))
    rows = preview.protected + preview.samples
    for number, sample in enumerate(rows):
        kept = number < len(preview.protected)
        tree.insert("", "end", iid=str(number), values=(sample.index + 1, sample.title, sample.printed, _page(sample.before),
                    _page(sample.before if kept else sample.after),
                    "保留定位" if kept else "原已确认" if sample.was_confirmed else "待核对"))

    def selected(event=None):
        selection = tree.selection()
        if selection:
            index = int(selection[0])
            sample = rows[index]
            if index < len(preview.protected):
                reason = ("新规则未覆盖此页或超出 PDF 范围。请先调整映射。" if sample.after is None else
                          f"按新规则会得到 PDF {sample.after}。如需一起重算，请勾选「也重算手改页」后重新预览。")
                window.set_detail(f"第 {sample.index + 1} 项 · {sample.title}\n印刷 {sample.printed} · 保留 PDF {sample.before} 和原确认状态。\n{reason}")
                return
            offset = f" · 新偏移 {sample.after - sample.printed:+d}" if sample.after else " · 待定位"
            window.set_detail(f"第 {sample.index + 1} 项 · {sample.title}\n印刷 {sample.printed} · PDF {_page(sample.before)} → {_page(sample.after)}{offset}\n"
                              + ("原已确认，应用后须重新确认。" if sample.was_confirmed else "原为待核对，应用后继续待核对。"))

    tree.bind("<<TreeviewSelect>>", selected)
    kept = f"保留定位 {len(preview.protected)} 项 · " if preview.protected else ""
    window.status.set(f"{kept}目标页改变 {preview.changed} 项 · 需重核 {preview.needs_review} 项 · 未覆盖 {preview.uncovered} 项 · 越界 {preview.out_of_range} 项。重算样例最多 5 项。")
    if on_apply is not None:
        window.apply_button = ttk.Button(window.footer, text="应用此映射", style="Accent.TButton",
            command=lambda: window.commit(on_apply, deepcopy(window.mapping)))
        window.apply_button.pack(side="right", padx=(0, 8))
    if rows:
        tree.selection_set("0")
        selected()
    else:
        window.set_detail("没有参与映射的印刷页条目；原手工 PDF 目标页和确认状态保持。")
    return window.show()


def show_title_editor(parent, draft, indices, on_apply):
    indices = tuple(indices)
    # Validate the explicit scope even before any transformation is chosen.
    preview_titles(draft, indices)
    window = ReviewWindow(parent, "批量修改所选标题", f"仅处理明确选中的 {len(set(indices))} 项。文字替换按原文匹配，不解释正则，不自动改编号或数学符号；先预览再应用。")
    window.geometry("900x700")
    window.minsize(650, 570)
    form = ttk.Frame(window.body)
    form.pack(fill="x", pady=(0, 8))
    window.form_vars = {}
    for number, (left, right) in enumerate((("find", "replace"), ("prefix", "suffix"), ("remove_prefix", "remove_suffix"))):
        names = {"find": "查找文字", "replace": "替换为", "prefix": "添加前缀", "suffix": "添加后缀",
                 "remove_prefix": "移除前缀", "remove_suffix": "移除后缀"}
        for column, key in ((0, left), (2, right)):
            ttk.Label(form, text=names[key]).grid(row=number, column=column, sticky="w", padx=(0 if column == 0 else 12, 6), pady=3)
            variable = tk.StringVar(window)
            window.form_vars[key] = variable
            ttk.Entry(form, textvariable=variable).grid(row=number, column=column + 1, sticky="ew", pady=3)
    form.columnconfigure(1, weight=1)
    form.columnconfigure(3, weight=1)
    for column, (key, label) in enumerate((("strip", "去除首尾空白"), ("collapse_spaces", "合并连续空白"))):
        variable = tk.BooleanVar(window, False)
        window.form_vars[key] = variable
        ttk.Checkbutton(form, text=label, variable=variable).grid(row=3, column=column * 2, columnspan=2, sticky="w", pady=(5, 0))
    tree = window.table((("row", "目录项", 65), ("before", "修改前", 350), ("after", "修改后", 350)))
    window.changes = []

    def invalidate(*args):
        window.changes = []
        window.apply_button.configure(state="disabled")
        window.status_label.configure(style="Muted.TLabel")
        window.status.set("选项已变化，请重新预览；预览不会修改草稿。")

    def selected(event=None):
        selection = tree.selection()
        if selection and window.changes:
            change = window.changes[int(selection[0])]
            window.set_detail(f"第 {change.index + 1} 项\n修改前：{change.before}\n修改后：{change.after}")

    def preview():
        values = {key: value.get() for key, value in window.form_vars.items()}
        values["find"] = values["find"] or None
        try:
            changes = preview_titles(draft, indices, **values)
        except (BookmarkError, ValueError) as error:
            window.error(error)
            return
        tree.delete(*tree.get_children())
        window.changes = changes
        for number, change in enumerate(changes):
            tree.insert("", "end", iid=str(number), values=(change.index + 1, change.before, change.after))
        valid = changes and all(change.after.strip() and "\x00" not in change.after for change in changes)
        window.apply_button.configure(state="normal" if valid else "disabled")
        window.status_label.configure(style="Muted.TLabel" if valid or not changes else "Error.TLabel")
        window.status.set(f"将修改 {len(changes)} 项；其余条目保持。修改后须重新核对，可一次撤销。"
                          if valid else "没有标题发生变化。" if not changes else "部分标题会变为空，不能应用；请调整编辑选项。")
        if changes:
            tree.selection_set("0")
            selected()

    def apply():
        if not window.changes:
            return
        if any(change.index >= len(draft.entries) or draft.entries[change.index].title != change.before
               for change in window.changes):
            window.error("草稿已变化，请关闭窗口并重新选择条目。")
            window.apply_button.configure(state="disabled")
            return
        window.commit(on_apply, list(window.changes))

    window.apply_button = ttk.Button(window.footer, text="应用标题修改", command=apply, style="Accent.TButton", state="disabled")
    window.apply_button.pack(side="right", padx=(0, 8))
    window.preview_button = ttk.Button(window.footer, text="预览更改", command=preview, style="Secondary.TButton")
    window.preview_button.pack(side="right", padx=(0, 8))
    for variable in window.form_vars.values():
        window.watch(variable, "write", invalidate)
    tree.bind("<<TreeviewSelect>>", selected)
    window.status.set("先填写需要的操作，再点击“预览更改”。所有选项默认关闭。")
    window.set_detail("预览修改前后的完整标题会显示在这里。默认只处理所选条目，不会扩展到整个目录。")
    return window.show()


def _entry_text(entry):
    if entry is None:
        return "—"
    return f"{entry.title} · 层级 {entry.level} · 印刷页 {_page(entry.printed_page)} · PDF 页 {_page(entry.pdf_page)}"


def show_recognition_diff(parent, draft, diff, on_apply):
    window = ReviewWindow(parent, "局部重识别候选对照", "选择要采纳的变化。导入、已确认和手工修改的条目默认受保护，有歧义的建议可定位后手改。")
    window.geometry("1000x640")
    window.minsize(650, 480)
    window.diff = diff
    labels = {"existing": "内容未变", "change": "内容变化", "new": "新增候选", "ambiguous": "需手工匹配", "missing": "本次未识别"}
    tree = window.table((("kind", "候选类型", 100), ("protected", "保护", 70),
                         ("before", "现有目录", 350), ("after", "识别候选", 350)))
    tree.configure(selectmode="extended")
    for number, record in enumerate(diff.records):
        tree.insert("", "end", iid=str(number), values=(labels[record.kind], "保护" if record.protected else "—",
                    _entry_text(record.before), _entry_text(record.after)))
    window.override_protected = tk.BooleanVar(window, False)
    override = ttk.Checkbutton(window.frame, text="明确允许替换所选受保护项", variable=window.override_protected)
    override.pack(side="bottom", anchor="w", before=window.status_label)

    def selected(event=None):
        selection = tree.selection()
        allowed = any(diff.records[int(iid)].kind in ("change", "new") for iid in selection)
        window.apply_button.configure(state="normal" if allowed else "disabled")
        if selection:
            record = diff.records[int(selection[0])]
            window.set_detail(f"{labels[record.kind]} · 来源 PDF 第 {record.source_page} 页\n现有：{_entry_text(record.before)}\n候选：{_entry_text(record.after)}\n"
                              + (record.message or "接受变化后仍须人工核对并确认。")
                              + ("\n该条目受保护，默认不替换。" if record.protected else ""))

    def apply():
        selected_records = [diff.records[int(iid)] for iid in tree.selection()]
        if any(record.kind in ("ambiguous", "missing") for record in selected_records):
            window.error("所选包含歧义或本次未识别项，它们保持原样；请只选新增/变化候选。")
            return
        adopted = [record for record in selected_records if record.kind in ("change", "new")]
        if not adopted:
            return
        protected = tuple(record.id for record in adopted if record.protected)
        if protected and not window.override_protected.get():
            window.error("所选包含受保护的条目。核对差异后可勾选允许替换。")
            return
        window.commit(on_apply, tuple(record.id for record in adopted), protected)

    window.apply_button = ttk.Button(window.footer, text="接受所选候选", command=apply, style="Accent.TButton", state="disabled")
    window.apply_button.pack(side="right", padx=(0, 8))
    tree.bind("<<TreeviewSelect>>", selected)
    counts = {kind: sum(record.kind == kind for record in diff.records) for kind in labels}
    window.status.set(" · ".join(f"{labels[kind]} {counts[kind]} 项" for kind in labels) + "。Ctrl / Shift 多选；默认不选择任何替换。")
    window.set_detail("选中候选后显示完整对照。范围外条目、未接受候选和本次缺失项全部保留；不会自动删除旧条目。")
    return window.show()
