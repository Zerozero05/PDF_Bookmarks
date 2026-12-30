"""Confirm the current book's write in the workbench, alongside the reviewed directory."""
from bisect import bisect_left
from collections import defaultdict, deque
import tkinter as tk
from tkinter import font as tkfont, ttk

from ui_layout import fit_write_name, wrap_controls, write_hint
from ui_theme import add_tooltip


def changed_bookmark_rows(existing, proposed):
    """Compare ordered level/title/page triples. A row insertion should not shift the rest of the diff."""
    if existing == proposed:
        return []
    positions = defaultdict(deque)
    for index, row in enumerate(proposed):
        positions[tuple(row)].append(index)
    # A longest increasing chain of exact matches anchors the before/after
    # pairs. Equal duplicate entries are paired in their order of occurrence.
    matches, tails, ends = [], [], []
    for old, row in enumerate(existing):
        candidates = positions.get(tuple(row))
        if not candidates:
            continue
        new = candidates.popleft()
        length = bisect_left(tails, new)
        matches.append((old, new, ends[length - 1] if length else -1))
        if length == len(tails):
            tails.append(new)
            ends.append(len(matches) - 1)
        else:
            tails[length], ends[length] = new, len(matches) - 1
    anchors = [(len(existing), len(proposed))]
    link = ends[-1] if ends else -1
    while link >= 0:
        old, new, link = matches[link]
        anchors.append((old, new))
    changes = []
    left = right = 0
    for old, new in reversed(anchors):
        for offset in range(max(old - left, new - right)):
            changes.append((left + offset if left + offset < old else None,
                            right + offset if right + offset < new else None))
        left, right = old + 1, new + 1
    return changes


def bookmark_description(rows, index):
    if index is None:
        return "—"
    level, title, page = rows[index]
    destination = f"PDF 第 {page} 页" if page > 0 else "无本地目标页"
    return f"第 {index + 1} 项 · {level} 级 · {destination}　{title}"


def write_difference(plan):
    if not plan.existing:
        return [], {}
    from bookmark_destinations import same_point, match_original
    changes = changed_bookmark_rows(plan.existing, plan.rows)
    positions = {}
    used = {new for old, new in changes}
    for new, old in match_original(plan.existing, plan.rows).items():
        if old >= len(getattr(plan, "original_points", ())):
            continue
        before = plan.original_points[old]
        after = plan.preview[new].get("target_point")
        if (after or plan.preview[new].get("reset_point")) and not same_point(before, after):
            positions[old, new] = before, after
            if new not in used:
                changes.append((old, new))
    return changes, positions


class CurrentWriteSheet(ttk.Frame):
    def __init__(self, parent, plan, options, *, on_confirm, on_cancel, difference=None, repairs=(), review=None):
        super().__init__(parent, padding=(12, 9), style="Paper.TFrame")
        self.plan = plan
        self.defaults = dict(options)
        self._overrides = set()
        self.columnconfigure(0, weight=1)
        title = ttk.Label(self, text=f"仅当前书　{plan.pdf_path.name}", width=1, anchor="w", style="PaperHeading.TLabel")
        title.grid(row=0, column=0, sticky="ew")
        add_tooltip(title, str(plan.pdf_path))
        hint = write_hint(plan.pdf_path.name)

        def fit_target(event):
            font = tkfont.nametofont(ttk.Style(self).lookup("PaperHeading.TLabel", "font") or "TkDefaultFont", root=self)
            prefix = "仅当前书　"
            width = event.width - font.measure(prefix) - 4
            text = prefix + fit_write_name(plan.pdf_path.name, font, width, hint)
            if title.cget("text") != text:
                title.configure(text=text)

        title.bind("<Configure>", fit_target)
        actions = ttk.Frame(self, style="Paper.TFrame")
        actions.grid(row=0, column=1, sticky="e", padx=(8, 0))
        self.cancel_button = ttk.Button(actions, text="取消", command=on_cancel, style="Sheet.TButton")
        self.cancel_button.pack(side="left", padx=(0, 8))
        self.replace = tk.BooleanVar(self, value=options["existing"] == "replace")
        self.backup = tk.BooleanVar(self, value=options["backup"])
        self.cache = tk.BooleanVar(self, value=options["clear_jasminum_cache"])

        def confirm():
            style = self.defaults.get("bookmark_style", "preserve")
            extra = {"bookmark_style": style} if style != "preserve" else {}
            on_confirm(dict(**extra, existing="replace" if self.replace.get() else "skip", backup=self.backup.get(),
                            backup_dir=self.defaults["backup_dir"] if self.backup.get() else None,
                            clear_jasminum_cache=self.cache.get()))

        self.confirm_button = ttk.Button(actions, text="确认写入此 PDF", command=confirm, style="Commit.Accent.TButton")
        self.confirm_button.pack(side="left")
        summary_bar = ttk.Frame(self, style="Paper.TFrame")
        summary_bar.grid(row=1, column=0, columnspan=2, sticky="ew", pady=(3, 0))
        summary_bar.columnconfigure(1, weight=1)
        self.options_button = ttk.Button(summary_bar, text="写入详情", style="Paper.Disclosure.TButton",
                                         command=lambda: self._show_choices(not self.options_button.instate(["selected"])))
        self.options_button.grid(row=0, column=0, sticky="w", padx=(0, 8))
        self.summary = ttk.Label(summary_bar, width=1, justify="left", style="PaperDetail.TLabel")
        self.summary.grid(row=0, column=1, sticky="ew")
        self.summary.bind("<Configure>", self._wrap_summary)
        self.repair_button = None
        if repairs and review:
            self._build_repairs(summary_bar, repairs, review, on_cancel)
        self.choices = choices = ttk.Frame(self, style="Paper.TFrame")
        choices.grid(row=2, column=0, columnspan=2, sticky="ew", pady=(4, 0))
        self._changes, self._positions = difference if difference is not None else write_difference(plan)
        self._change_index = 0
        self._difference = None
        controls = []
        if plan.existing:
            self.replace_toggle = ttk.Checkbutton(choices, text="替换已有书签", variable=self.replace,
                                                  style="Paper.TCheckbutton", command=lambda: self._update_choices("existing"))
            controls.append(self.replace_toggle)
        for key, caption, variable in (("backup", "写入前备份", self.backup),
                                       ("clear_jasminum_cache", "清理茉莉花缓存（须先退出 Zotero）", self.cache)):
            controls.append(ttk.Checkbutton(choices, text=caption, variable=variable,
                                            style="Paper.TCheckbutton", command=lambda k=key: self._update_choices(k)))
        self.backup_tip = add_tooltip(controls[-2], "")
        wrap_controls(choices, controls, style="Paper.TFrame")
        self._cancel = on_cancel
        self._show_choices(bool(plan.existing) and not self.replace.get())
        self._update_choices()
        self.bind("<Escape>", lambda _e: on_cancel() or "break")
        for widget in (*actions.winfo_children(), self.options_button, *controls):
            widget.bind("<Escape>", lambda _e: on_cancel() or "break")

    def _build_repairs(self, summary_bar, repairs, review, cancel):
        count = len(repairs)
        strip = ttk.Frame(self, style="Paper.TFrame")
        strip.columnconfigure(0, weight=1)
        detail = ttk.Label(strip, width=1, anchor="w", style="PaperDetail.TLabel")
        detail.grid(row=0, column=0, sticky="ew")
        tip = add_tooltip(detail, "")
        position = -1

        def move(step):
            nonlocal position
            target = (position + step) % count
            token, title, page, note = repairs[target]
            if not review(token):
                return
            position = target
            detail.configure(text=f"{position+1}/{count}   PDF {page}  ·  {title}")
            tip.text = f"{title}\nPDF {page}  ·  {note}"
            strip.grid(row=4, column=0, columnspan=2, sticky="ew", pady=(4, 0))
            self.repair_button.configure(text="返回原处")

        def toggle():
            nonlocal position
            if position < 0:
                move(1)
            elif review(None):
                strip.grid_remove()
                self.repair_button.configure(text=f"查看补全 {count} 项")
                position = -1

        self.repair_button = ttk.Button(summary_bar, text=f"查看补全 {count} 项", style="Sheet.TButton",
                                        command=toggle)
        self.repair_button.grid(row=0, column=2, padx=(8, 0))
        self.repair_button.bind("<Escape>", lambda _: cancel() or "break")
        if count > 1:
            for column, (text, step) in enumerate((("上一项", -1), ("下一项", 1)), 1):
                button = ttk.Button(strip, text=text, style="Sheet.TButton", command=lambda s=step: move(s))
                button.grid(row=0, column=column, padx=(6, 0))
                button.bind("<Escape>", lambda _: cancel() or "break")

    def _wrap_summary(self, event):
        width = max(1, event.width - 4)
        if self.winfo_pixels(self.summary.cget("wraplength") or 0) != width:
            self.summary.configure(wraplength=width)

    def _build_difference(self):
        panel = self._difference = ttk.Frame(self, style="Paper.TFrame")
        panel.grid(row=3, column=0, columnspan=2, sticky="ew", pady=(4, 0))
        panel.columnconfigure(1, weight=1)
        caption = self._change_caption = ttk.Label(panel, style="PaperDetail.TLabel")
        caption.grid(row=0, column=0, columnspan=2, sticky="w")
        if not self._changes:
            caption.configure(text="原书签与当前目录的标题、层级、目标页及顺序一致。")
            return
        nav = ttk.Frame(panel, style="Paper.TFrame")
        nav.grid(row=0, column=2, sticky="e")
        self._previous = ttk.Button(nav, text="上一处", command=lambda: self._show_change(-1))
        self._next = ttk.Button(nav, text="下一处", command=lambda: self._show_change(1))
        if len(self._changes) > 1:
            self._previous.pack(side="left")
            self._next.pack(side="left", padx=(4, 0))
            for button in (self._previous, self._next):
                button.bind("<Escape>", lambda _e: self._cancel() or "break")
        self._change_labels = []
        for number, name in enumerate(("原书签", "将写入"), 1):
            role = "Source" if number == 1 else "Target"
            ttk.Label(panel, text=name, style=role + ".Diff.TLabel", padding=(6, 2)).grid(
                row=number, column=0, sticky="nw", padx=(0, 10), pady=(4, 0))
            label = ttk.Label(panel, width=1, anchor="w", justify="left", style="PaperDetail.TLabel")
            label.grid(row=number, column=1, columnspan=2, sticky="ew", pady=(4, 0))
            self._change_labels.append((label, add_tooltip(label, "")))
        self._show_change(0)

    def _show_change(self, step):
        self._change_index += step
        index = self._change_index
        old, new = self._changes[index]
        self._change_caption.configure(text=f"书签对照　{index + 1} / {len(self._changes)}")
        positions = self._positions.get((old, new))
        for side, ((label, tip), rows, row) in enumerate(zip(self._change_labels, (self.plan.existing, self.plan.rows), (old, new))):
            tip.text = bookmark_description(rows, row)
            if positions:
                point = positions[side]
                location = f"横 {point[0]:.1%}  纵 {point[1]:.1%}" if point else "整页定位" if side and self.plan.preview[new].get("reset_point") else "默认位置"
                tip.text = f"{location}  ·  {tip.text}"

            label.configure(text=" ".join(tip.text.splitlines()))
        self._previous.state(["disabled" if index == 0 else "!disabled"])
        self._next.state(["disabled" if index == len(self._changes) - 1 else "!disabled"])

    def _show_choices(self, opened):
        self.options_button.state(["selected" if opened else "!selected"])
        if opened:
            self.choices.grid()
            if self.plan.existing and self._difference is None:
                self._build_difference()
            elif self._difference is not None:
                self._difference.grid()
        else:
            self.choices.grid_remove()
            if self._difference is not None:
                self._difference.grid_remove()

    def _update_choices(self, edited=None):
        if edited is not None:
            self._overrides.add(edited)
        blocked = bool(self.plan.existing) and not self.replace.get()
        self.confirm_button.state(["disabled" if blocked else "!disabled"])
        parts = [f"全书目录 {len(self.plan.rows)} 项"]
        if self.defaults.get("bookmark_style", "preserve") != "preserve":
            from recognition_settings import STYLES, label_for
            parts.append(label_for(STYLES, self.defaults["bookmark_style"]))
        if self.plan.existing:
            count = len(self.plan.existing)
            parts.append(f"原有 {count} 项，当前跳过" if blocked else f"替换原有 {count} 项")
            if self._changes:
                decrease = count - len(self.plan.rows)
                detail = f"变化 {len(self._changes)} 处"
                if decrease > 0:
                    detail += f"，净减少 {decrease} 项"
                elif decrease < 0:
                    detail += f"，净增加 {-decrease} 项"
                parts.append(detail)
            else:
                parts.append("目录内容一致")
        if self.plan.page_labels is not None:
            parts.append("更新阅读器页标")
        if self.backup.get():
            parts.append("写入前备份")
        elif self.plan.existing and not blocked:
            parts.insert(0, "将覆盖原书签，不备份")
        else:
            parts.append("不备份")
        parts.append("清缓存（须退出 Zotero）" if self.cache.get() else "保留缓存")
        differences = [name for key, name, enabled in (
            ("existing", "替换", self.replace.get()),
            ("backup", "备份", self.backup.get()),
            ("clear_jasminum_cache", "缓存", self.cache.get()))
            if key in self._overrides and enabled != (self.defaults[key] == "replace" if key == "existing" else self.defaults[key])]
        if differences:
            parts.append("仅本次调整" + "、".join(differences))
        self.summary.configure(text=" · ".join(parts))
        destination = self.defaults["backup_dir"] or self.plan.pdf_path.parent / "_backup"
        self.backup_tip.text = f"备份位置：{destination}"

    def refresh_defaults(self, options):
        """Apply new defaults to untouched choices in an already open confirmation."""
        old = self.defaults
        if "existing" not in self._overrides:
            self.replace.set(options["existing"] == "replace")
        for variable, key in ((self.backup, "backup"), (self.cache, "clear_jasminum_cache")):
            if key not in self._overrides:
                variable.set(options[key])
        self.defaults = dict(options)
        if old["existing"] != options["existing"] and self.plan.existing and not self.replace.get():
            self._show_choices(True)
        self._update_choices()

    def destroy(self):
        super().destroy()
        # A PDF worker may run the next GC cycle. Release Tk-owned state here.
        self.replace = self.backup = self.cache = None
        self.choices = self.summary = self.options_button = self.replace_toggle = None
        self.repair_button = None
        self.cancel_button = self.confirm_button = self.backup_tip = self.plan = None
        self._difference = self._change_labels = self._change_caption = None
        self._changes = self._positions = self._cancel = self._next = self._previous = None
