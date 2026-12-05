"""Confirm the current book's write in the workbench, alongside the reviewed directory."""
import tkinter as tk
from tkinter import ttk

from ui_layout import wrap_controls
from ui_theme import add_tooltip


class CurrentWriteSheet(ttk.Frame):
    def __init__(self, parent, plan, options, *, on_confirm, on_cancel):
        super().__init__(parent, padding=(10, 6), style="Paper.TFrame")
        self.plan = plan
        self.defaults = dict(options)
        self._overrides = set()
        self.columnconfigure(0, weight=1)
        title = ttk.Label(self, text=plan.pdf_path.name, width=1, anchor="w", style="PaperHeading.TLabel")
        title.grid(row=0, column=0, sticky="ew")
        add_tooltip(title, str(plan.pdf_path))
        actions = ttk.Frame(self, style="Paper.TFrame")
        actions.grid(row=0, column=1, sticky="e", padx=(8, 0))
        self.cancel_button = ttk.Button(actions, text="取消", command=on_cancel)
        self.cancel_button.pack(side="left", padx=(0, 4))
        self.replace = tk.BooleanVar(self, value=options["existing"] == "replace")
        self.backup = tk.BooleanVar(self, value=options["backup"])
        self.cache = tk.BooleanVar(self, value=options["clear_jasminum_cache"])

        def confirm():
            on_confirm(dict(existing="replace" if self.replace.get() else "skip", backup=self.backup.get(),
                            backup_dir=self.defaults["backup_dir"] if self.backup.get() else None,
                            clear_jasminum_cache=self.cache.get()))

        self.confirm_button = ttk.Button(actions, text="确认写入此 PDF", command=confirm, style="Accent.TButton")
        self.confirm_button.pack(side="left")
        summary_bar = ttk.Frame(self, style="Paper.TFrame")
        summary_bar.grid(row=1, column=0, columnspan=2, sticky="ew", pady=(3, 0))
        summary_bar.columnconfigure(1, weight=1)
        self.options_button = ttk.Button(summary_bar, text="本次选项", style="Disclosure.TButton",
                                         command=lambda: self._show_choices(not self.options_button.instate(["selected"])))
        self.options_button.grid(row=0, column=0, sticky="w", padx=(0, 8))
        self.summary = ttk.Label(summary_bar, width=1, justify="left", style="PaperDetail.TLabel")
        self.summary.grid(row=0, column=1, sticky="ew")
        self.summary.bind("<Configure>", self._wrap_summary)
        self.choices = choices = ttk.Frame(self, style="Paper.TFrame")
        choices.grid(row=2, column=0, columnspan=2, sticky="ew", pady=(4, 0))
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
        self._show_choices(bool(plan.existing) and not self.replace.get())
        self._update_choices()
        self.bind("<Escape>", lambda _e: on_cancel() or "break")
        for widget in (*actions.winfo_children(), self.options_button, *controls):
            widget.bind("<Escape>", lambda _e: on_cancel() or "break")

    def _wrap_summary(self, event):
        width = max(1, event.width - 4)
        if self.winfo_pixels(self.summary.cget("wraplength") or 0) != width:
            self.summary.configure(wraplength=width)

    def _show_choices(self, opened):
        self.options_button.state(["selected" if opened else "!selected"])
        if opened:
            self.choices.grid()
        else:
            self.choices.grid_remove()

    def _update_choices(self, edited=None):
        if edited is not None:
            self._overrides.add(edited)
        blocked = bool(self.plan.existing) and not self.replace.get()
        self.confirm_button.state(["disabled" if blocked else "!disabled"])
        parts = [f"目录 {len(self.plan.rows)} 项"]
        if self.plan.existing:
            count = len(self.plan.existing)
            parts.append(f"原有 {count} 项，当前跳过" if blocked else f"替换原有 {count} 项")
        if self.plan.page_labels is not None:
            parts.append("更新阅读器页标")
        parts.append("写入前备份" if self.backup.get() else "不备份")
        parts.append("清缓存（须退出 Zotero）" if self.cache.get() else "保留缓存")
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
        self.cancel_button = self.confirm_button = self.backup_tip = self.plan = None
