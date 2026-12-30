"""Desktop review of bookmark plans; all PDF calls share one worker thread."""

from __future__ import annotations

from concurrent.futures import ThreadPoolExecutor
import os
from pathlib import Path
import queue
import tkinter as tk
from tkinter import filedialog, font as tkfont, messagebox, ttk

from tkinterdnd2 import COPY, DND_FILES, REFUSE_DROP, TkinterDnD

from bookmarks_core import discover_pairs, inspect_pdf, write_plan
from gui_support import (PreviewWheel, delete_written_toc, dropped_pairs, load_settings, preview_anchor,
                         preview_photo, render_page, restore_preview_anchor, save_settings, settings_path,
                         toc_file_signature)
from ui_theme import (DetailTransition, add_tooltip, animate_workspace_marker, apply_app_icon,
                      apply_theme, apply_ui_scale, intake_card, refresh_command_menu, refresh_theme_widgets, workspace_header)
from help_dialog import show_help
from ui_layout import ColumnMemory, PaneMemory, book_suffixes, fit_write_name, sync_rows, visible_cells, write_captions
from window_controls import TitlebarPin
from shortcut_keys import ShortcutProfile
from session_cache import WORKSPACE_CACHE_BYTES, SessionCache, document_path, pdf_identity

_DRAFT_WRITE_WARNING = "书签已写入，原恢复草稿已保留。"


class BookmarkWindow:
    def __init__(self, root, initial_paths=None, settings_path=None):
        settings = load_settings(settings_path)
        self.root, self.settings_path = root, settings_path
        from recognition_settings import RecognitionPreferences
        self.recognition_profile = RecognitionPreferences(settings, settings_path)
        self.root._reduce_motion = self.recognition_profile.reduce_motion
        if getattr(root, "_pdf_session_cache", None) is None:
            root._pdf_session_cache = SessionCache(max_bytes=WORKSPACE_CACHE_BYTES)
        self.session_cache = root._pdf_session_cache
        self.theme = tk.StringVar(master=root, value=settings["theme"])
        self.ui_scale = tk.IntVar(master=root, value=settings["ui_scale"])
        self.focus_mode = tk.BooleanVar(master=root, value=settings["focus_mode"])
        self._view_focus_mode = tk.BooleanVar(master=root)
        self._layout_memories = {}
        apply_ui_scale(root, self.ui_scale.get())
        apply_theme(root, self.theme.get())
        apply_app_icon(root)
        root.title("PDF_Bookmarks · PDF 书签目录")
        root.geometry(settings["geometry"])
        root.minsize(1000, 720)
        self.events = queue.Queue()
        self.executor = ThreadPoolExecutor(max_workers=1, thread_name_prefix="pdf-bookmarks")
        self.busy = self.closed = False
        self._starting = True
        self._closing_app = False
        self._empty_after = None
        self._resize_after = None
        self._resize_count = 0
        self._requested_size = None
        self._workspace_size = None
        self.editor = None
        self._accepted_input = None
        self._write_book_ids = {}
        self._preview_generation = 0
        self._retry_ids = ()
        self.editor_settings = {key: settings[key] for key in
                                ("editor_geometry", "editor_topmost", "toc_save_mode", "toc_save_dir",
                                 "editor_confirm_multi_delete", "focus_mode", "editor_focus_mode",
                                 "editor_pane_ratio", "editor_column_widths", "editor_shortcuts")}
        self.shortcut_profile = ShortcutProfile(settings["editor_shortcuts"], save=self._save_custom_shortcuts)
        root._pdf_shortcut_profile = self.shortcut_profile
        self.pending_editor_saves = []
        self.inputs, self.plans, self.drop_paths = [], [], []
        self.items, self.toc_overrides, self.bookmark_rows = {}, {}, {}
        self._bookmark_list_item = None
        self.file_search = tk.StringVar(master=root)
        self.file_filter = tk.StringVar(master=root, value="全部")
        self.file_filter_status = tk.StringVar(master=root, value="共 0 本")
        self._file_filter_after = None
        self._queue_fit_after = None
        self._file_details = None
        self._removed_files = set()
        self._render_token = 0
        self._render_future = None
        self._render_after = None
        self._preview_scale = 1.0
        self._preview_target = None
        self._bookmark_point = None
        self._preview_position = None
        self._preview_key = None
        self._wheel = PreviewWheel()
        self.updates = None
        self._render_photo = self._displayed_page = None
        self._updating = False
        self.last_dir = settings["last_dir"]
        self.mode = tk.StringVar(value="single")
        self.pdf, self.toc, self.folder = tk.StringVar(), tk.StringVar(), tk.StringVar()
        self.recursive = tk.BooleanVar(value=settings["recursive"])
        self.existing = tk.StringVar(value="替换已有书签" if settings["existing"] == "replace" else "跳过已有书签（默认）")
        self.backup = tk.BooleanVar(value=settings["backup"])
        self.backup_dir = tk.StringVar(value=settings["backup_dir"])
        self.clear_cache = tk.BooleanVar(value=settings["clear_cache"])
        self.delete_toc = tk.BooleanVar(value=settings["delete_toc"])
        self.topmost = tk.BooleanVar(value=settings["topmost"])
        self.status = tk.StringVar(value="拖入 PDF 和目录 JSON，或选择文件后预览。")
        self.selection_status = tk.StringVar(value="选中 0 本 · 勾选写入 0 本")
        self.drop_status = tk.StringVar(value="可拖入多个 PDF、目录 JSON 或文件夹；拖放只添加待处理项。")
        self.file_detail = tk.StringVar(value="选择一本查看书签；勾选决定是否写入。")
        self.current_book = tk.StringVar(value="尚未选择 PDF")
        self.current_file_summary = tk.StringVar(value="选择查看与勾选写入相互独立。")
        self.page_status = tk.StringVar(value="只读预览")
        self.preview_heading = tk.StringVar(value="原页预览")
        self.preview_zoom = tk.StringVar(value="100%")
        self.write_options_summary = tk.StringVar()
        self._write_options_open = False
        self._intake_open = False
        self._landing_active = None
        self._solo_book = None
        self._queue_ratio = None
        self._queue_labels = {}
        self._queue_captions = {}
        self._manifest_rows = {}
        self._manifest_hidden = False
        self._hidden_target_count = 0
        self._build()
        self._shortcut_bindings = []
        for sequence, operation in (("<F1>", self._show_help),
                                    ("<F10>", self._focus_commands),
                                    ("<FocusIn>", self._remember_command_origin),
                                    ("<Control-Tab>", self._switch_workspace),
                                    ("<Control-Shift-Tab>", self._switch_workspace)):
            callback = root.bind(sequence, operation, add="+")
            self._shortcut_bindings.append((sequence, callback))
        self._bind_workspace_navigation(self.root)
        self._layout_memories = {
            "main_pane_ratio": PaneMemory(self.main_body, ratio=settings["main_pane_ratio"]),
            "main_preview_ratio": PaneMemory(self.preview_body, ratio=settings["main_preview_ratio"]),
            "file_column_widths": ColumnMemory(self.file_tree, widths=settings["file_column_widths"], fit_title=True),
            "bookmark_column_widths": ColumnMemory(self.bookmark_tree, widths=settings["bookmark_column_widths"],
                                                   fit_title=True),
        }
        self._apply_focus_mode()
        self.titlebar_pin = TitlebarPin(root, self.topmost)
        if self.titlebar_pin.native is None:
            nav = self.command_buttons[0].master
            self.titlebar_pin.button.place_forget()
            self.titlebar_pin.button.grid(in_=nav, row=0, column=9, padx=(6, 0))
        self._theme_caption()
        refresh_theme_widgets(root)
        self._apply_topmost()
        self._register_drop()
        self._variable_traces = []
        for variable in (self.mode, self.pdf, self.toc, self.folder, self.recursive, self.delete_toc):
            self._variable_traces.append((variable, variable.trace_add("write", self._invalidate)))
        for variable in (self.existing, self.backup, self.backup_dir, self.clear_cache):
            self._variable_traces.append((variable, variable.trace_add("write", self._write_preferences_changed)))
        self._variable_traces.append((self.topmost, self.topmost.trace_add("write", self._apply_topmost)))
        self._variable_traces.append((self.focus_mode, self.focus_mode.trace_add("write", self._focus_changed)))
        for variable in (self.file_search, self.file_filter):
            self._variable_traces.append((variable, variable.trace_add("write", self._filter_file_items)))
        self._starting = False
        self._open_editor(from_library=True)
        if initial_paths:
            incoming = [document_path(path) for path in initial_paths]
            if any(path.is_dir() for path in incoming) or sum(path.suffix.lower() == ".pdf" for path in incoming) > 1:
                self.queue_dropped_files(incoming)
            else:
                self.editor._handle_drop_paths(incoming)
        root.protocol("WM_DELETE_WINDOW", self._close)
        self._poll_after = root.after(80, self._poll)

    def _build(self):
        from book_dock import BookDock
        from book_workspace_ui import BookWorkspace
        self.book_dock = BookDock(self.root)
        self.book_workspace = BookWorkspace(self.book_dock, settings_path(self.settings_path).parent / "books.sqlite3",
                                            self.recognition_profile, open_editor=self._library_editor,
                                            open_settings=self._show_recognition_settings, report=self.status.set,
                                            use_for_write=self._library_write)
        self.workspace_tabs = ttk.Notebook(self.book_dock.host, style="WorkspaceBody.TNotebook", takefocus=False)
        self.book_dock.content = self.workspace_tabs
        # BookDock places both layers at the first real client size. Mapping
        # a requested-size notebook early would restore drafts in a smaller viewport.
        nav = self._navigation = ttk.Frame(self.root, style="Toolbar.TFrame", padding=(12, 3))
        self._resize_tag = f"BookmarkClient{id(self)}"
        self.root.bindtags((self._resize_tag, *self.root.bindtags()))
        self._resize_binding = self.root.bind_class(self._resize_tag, "<Configure>", self._resize_workspace)
        self.main_page = ttk.Frame(self.workspace_tabs)
        self.editor_page = ttk.Frame(self.workspace_tabs)
        self.workspace_tabs.add(self.editor_page, text="目录工作台")
        self.workspace_tabs.add(self.main_page, text="批量写入")
        self._active_workspace = str(self.editor_page)
        self._tab_transition = DetailTransition(self.workspace_tabs)
        self.workspace_tabs.bind("<<NotebookTabChanged>>", self._workspace_changed)
        from recognition_settings import SettingsHost
        self.recognition_settings = SettingsHost(self.workspace_tabs, self.recognition_profile,
                                                 self._recognition_defaults_changed)
        self.library_button = ttk.Button(nav, text="书籍工作区", command=self.book_workspace.toggle,
                                         style="Shelf.TButton")
        self.library_button.grid(row=0, column=0, padx=(0, 8))
        self.book_dock.focus_anchor = self.library_button
        self.book_workspace.visibility_changed = self._display_workspace_selection
        self._build_menus(nav)
        nav.columnconfigure(7, weight=1)
        self.tool_finder = ttk.Button(nav, text="搜索目录工具", command=self._find_tool, style="Finder.TButton")
        self.tool_finder.grid(row=0, column=7, padx=6)
        add_tooltip(self.tool_finder, "搜索生成目录、核对页码、迁移书签、导出和书单工具。")
        self.settings_button = ttk.Button(nav, text="设置", command=self._open_global_settings,
                                          style="Settings.Navigation.TButton")
        self.settings_button.grid(row=0, column=8, padx=2)
        nav.place(x=0, y=0, width=self.root.winfo_width())
        nav.bind("<Configure>", self._fit_navigation)
        header = workspace_header(self.main_page, "批量写入", "Write")
        self.current_book_label = ttk.Label(header, text=self.current_book.get(),
                                            style="Write.DocumentName.TLabel", width=1, anchor="w")
        self.current_book_label.grid(row=0, column=1, sticky="ew")
        self.current_book_label.bind("<Configure>", self._fit_current_book, add="+")
        self.file_path_button = ttk.Menubutton(header, text="文件位置", style="Document.TMenubutton")
        self.file_path_button.grid(row=0, column=2, padx=(10, 0))
        self.file_path_menu = tk.Menu(self.file_path_button, tearoff=False, postcommand=self._update_file_path_menu)
        self.file_path_menu.add_command(label="复制 PDF 完整路径", command=self._copy_current_path)
        self.file_path_menu.add_command(label="打开所在文件夹", command=self._open_current_folder)
        self.file_path_button.configure(menu=self.file_path_menu)
        self.queue_toggle = ttk.Button(header, text="文件队列", style="Write.Disclosure.TButton",
                                       command=self._toggle_solo_queue)
        self.queue_toggle.grid(row=0, column=2, padx=(4, 0))
        self.queue_toggle.grid_remove()
        self.file_path_button.grid_configure(column=3)
        self.queue_back = ttk.Button(header, text="返回目录工作台", style="Document.TButton",
                                     command=lambda: self._select_workspace(self.editor_page))
        self.queue_back.grid(row=0, column=4, padx=(6, 0))
        self._current_file_tip = add_tooltip(self.file_path_button, self.file_detail.get())
        self._current_book_tip = add_tooltip(self.current_book_label, self.file_detail.get())

        outer = ttk.Frame(self.main_page, padding=(10, 8, 10, 4))
        outer.pack(fill="both", expand=True)
        self.file_landing = ttk.Frame(outer)
        self.intake_card, _ = intake_card(self.file_landing, "Write", "打开要处理的文件", .76)
        self.empty_files = ttk.Label(outer, text="可直接拖入 PDF 和目录 JSON", style="Muted.TLabel")
        self.landing_actions = ttk.Frame(self.intake_card, style="Paper.TFrame")
        self.landing_actions.pack(fill="x", pady=(10, 0))
        self.landing_preview = ttk.Button(self.landing_actions, text="预览", command=self._preview, style="Accent.TButton")
        self.landing_preview.pack(side="left")
        self.inputs.append(self.landing_preview)
        self.landing_log = ttk.Button(self.landing_actions, text="处理记录", command=self._show_landing_log)
        body = self.main_body = ttk.Panedwindow(outer, orient="horizontal")
        files = self.queue_pane = ttk.Frame(body, padding=(2, 0, 8, 0))
        body.add(files, weight=1)
        intake = ttk.Frame(files)
        intake.pack(fill="x", pady=(0, 6))
        ttk.Label(intake, text="文件队列", style="PaneHeading.TLabel").pack(side="left")
        self.intake_button = ttk.Button(intake, text="文件来源", command=self._toggle_intake, style="Disclosure.TButton")
        self.intake_button.pack(side="left", padx=6)
        self.preview_button = ttk.Button(intake, text="1. 预览", command=self._preview, style="Accent.TButton")
        self.preview_button.pack(side="right")
        self.source_tabs = ttk.Notebook(outer)
        single, batch, dropped = (ttk.Frame(self.source_tabs, padding=5) for _ in range(3))
        for frame, title in ((single, "单个 PDF"), (batch, "文件夹"), (dropped, "拖入 / 多文件")):
            self.source_tabs.add(frame, text=title)
        self._path_row(single, 0, "PDF", self.pdf, self._choose_pdf)
        self._path_row(single, 1, "目录 JSON", self.toc, self._choose_toc)
        self._path_row(batch, 0, "文件夹", self.folder, self._choose_folder)
        recursive = ttk.Checkbutton(batch, text="包含子文件夹", variable=self.recursive)
        recursive.grid(row=1, column=0, columnspan=3, sticky="w", pady=4)
        add_tooltip(recursive, "处理整个 Zotero storage 文件夹时勾选此项。")
        self.inputs.append(recursive)
        ttk.Label(dropped, textvariable=self.drop_status, wraplength=240, justify="left").pack(anchor="w", pady=(0, 4))
        add = ttk.Button(dropped, text="添加多个 PDF / JSON…", command=self._choose_files)
        add.pack(side="left")
        clear = ttk.Button(dropped, text="清空列表", command=self._clear_inputs)
        clear.pack(side="left", padx=8)
        self.inputs.extend((add, clear))
        self.source_tabs.bind("<<NotebookTabChanged>>", self._source_tab_changed)

        footer = ttk.Frame(outer)
        footer.pack(side="bottom", fill="x", pady=(6, 0))
        ttk.Separator(footer).pack(fill="x")
        settings = self.settings_row = ttk.Frame(footer, padding=(5, 3))
        settings.pack(fill="x")
        settings.columnconfigure(0, weight=1)
        ttk.Label(settings, textvariable=self.write_options_summary, wraplength=940,
                  style="Muted.TLabel").grid(row=0, column=0, sticky="w")
        options = self.write_options = ttk.Frame(settings, padding=(8, 6, 8, 0))
        options.grid(row=1, column=0, columnspan=2, sticky="ew")
        options.grid_remove()
        options.columnconfigure(1, weight=1)
        ttk.Label(options, text="已有书签").grid(row=0, column=0, sticky="w", padx=(0, 8))
        self.policy = ttk.Combobox(options, textvariable=self.existing, state="readonly", width=26,
                                  values=("跳过已有书签（默认）", "替换已有书签"))
        self.policy.grid(row=0, column=1, sticky="w")
        backup = ttk.Checkbutton(options, text="写入前备份", variable=self.backup)
        backup.grid(row=0, column=2, sticky="w", padx=12)
        cache = ttk.Checkbutton(options, text="成功后清除茉莉花缓存（须先退出 Zotero）", variable=self.clear_cache)
        cache.grid(row=2, column=2, columnspan=3, sticky="w", pady=(3, 0))
        self.inputs.extend((self.policy, backup, cache))
        self.backup_widgets = self._path_row(options, 1, "备份目录", self.backup_dir, self._choose_backup_dir, columns=5)
        cleanup = ttk.Checkbutton(options, text="写入成功后删除目录 JSON", variable=self.delete_toc)
        cleanup.grid(row=2, column=0, columnspan=2, sticky="w", pady=(3, 0))
        self.inputs.append(cleanup)
        ttk.Label(options, text="备份目录留空时使用各 PDF 旁的 _backup；没有目录 JSON 时，可切换目录工作台生成并校对。",
                  wraplength=800).grid(row=3, column=0, columnspan=5, sticky="w", pady=(3, 0))

        actions = self._write_actions = ttk.Frame(footer, padding=(8, 5), style="Toolbar.TFrame")
        actions.pack(fill="x")
        actions.columnconfigure(1, weight=1)
        self.write_options_button = ttk.Button(actions, text="写入设置", command=self._toggle_write_options,
                                               style="Bar.Disclosure.TButton")
        self.write_options_button.grid(row=0, column=0, padx=(0, 10))
        add_tooltip(self.write_options_button, "展开已有书签策略、备份和清理选项；收起不改变当前设置。")
        ttk.Label(actions, textvariable=self.status, width=1, wraplength=410, justify="left",
                  style="BarDetail.TLabel").grid(row=0, column=1, sticky="ew")
        self.write_impact = tk.StringVar(actions)
        self.selection_label = ttk.Label(actions, textvariable=self.write_impact, style="BarDetail.TLabel")
        self.selection_label.grid(row=0, column=2, padx=10)
        self._selection_tip = add_tooltip(self.selection_label, "")
        self.selection_label.bind("<Button-1>", self._show_filtered_targets)
        self.selection_label.bind("<Return>", self._show_filtered_targets)
        self.selection_label.bind("<space>", self._show_filtered_targets)
        self.selection_label.bind("<FocusIn>", lambda e: e.widget.configure(style="FocusedBook.TLabel"))
        self.selection_label.bind("<FocusOut>", lambda e: e.widget.configure(style="BarDetail.TLabel"))
        self.write_button = ttk.Button(actions, text="写入已勾选的 0 本", command=self._write, width=18,
                                        style="Secondary.TButton", state="disabled")
        self.write_button.grid(row=0, column=3)
        def fit_write_summary(event):
            room = event.width - self.write_options_button.winfo_reqwidth() - self.write_button.winfo_reqwidth()
            self.selection_label.configure(wraplength=max(110, min(400, room - 150)))
        actions.bind("<Configure>", fit_write_summary)

        body.pack(fill="both", expand=True)
        select = self._queue_tools = ttk.Frame(files)
        select.pack(fill="x", pady=(0, 6))
        ttk.Label(select, textvariable=self.file_filter_status, style="Muted.TLabel").pack(side="left")
        self.file_actions_button = ttk.Menubutton(select, text="列表操作", style="Secondary.TMenubutton")
        self.file_actions_menu = tk.Menu(self.file_actions_button, tearoff=False,
                                         postcommand=self._queue_scope_menu)
        self.file_actions_button.configure(menu=self.file_actions_menu)
        self.file_actions_button.pack(side="right", padx=2)
        self.inputs.append(self.file_actions_button)
        self.file_actions_menu.add_command(label="选中全部", command=self._select_all_files, accelerator="Ctrl+A")
        self.file_actions_menu.add_command(label="清除选中", command=self._clear_file_selection)
        self.file_actions_menu.add_command(label="移除所选（保留文件）", command=self._remove_selected_files, accelerator="Delete")
        add_tooltip(self.file_actions_button, "Ctrl/Shift 多选；Ctrl+A 选中全部，Delete 仅移除列表项目。高亮选择与写入勾选相互独立；空格切换所选项目的写入勾选。")
        self.file_actions_menu.add_separator()
        for label, checked in (("全勾选", True), ("全不勾", False)):
            self.file_actions_menu.add_command(label=label, command=lambda value=checked: self._set_all_checked(value))
        self.filtered_actions = tk.Menu(self.file_actions_menu, tearoff=False)
        self.filtered_actions.add_command(label="选中当前结果", command=self._select_visible_files)
        for label, checked in (("勾选当前结果", True), ("取消当前结果的勾选", False)):
            self.filtered_actions.add_command(label=label, command=lambda value=checked: self._set_all_checked(value, visible_only=True))
        filter_row = ttk.Frame(files)
        filter_row.pack(fill="x", pady=(0, 4))
        filter_row.columnconfigure(1, weight=1)
        ttk.Label(filter_row, text="书名").grid(row=0, column=0, padx=(0, 4))
        self.file_search_entry = ttk.Entry(filter_row, textvariable=self.file_search, width=10)
        self.file_search_entry.grid(row=0, column=1, sticky="ew")
        self.file_search_entry.bind("<Return>", self._filter_file_items)
        self.file_search_entry.bind("<Escape>", self._clear_file_filters)
        self.file_filter_combo = ttk.Combobox(filter_row, textvariable=self.file_filter, state="readonly", width=9,
                                              values=("全部", "缺少 JSON", "预览失败", "待写入", "写入失败", "已写入"))
        self.file_filter_combo.grid(row=0, column=2, padx=4)
        self.clear_file_filter_button = ttk.Button(filter_row, text="清除", width=4, style="Secondary.TButton",
                                                   command=self._clear_file_filters)
        self.clear_file_filter_button.grid(row=0, column=3)
        self.clear_file_filter_button.grid_remove()
        add_tooltip(self.file_search_entry, "按 PDF 书名筛选，不改变配对和写入勾选。Ctrl+A 全选列表时会清除筛选；全勾选始终包含隐藏项目。")
        add_tooltip(self.file_filter_combo, "筛选仅改变显示；隐藏项目的写入勾选仍然有效。双击状态或右键可查看单本处理详情。")
        self.file_tree = ttk.Treeview(files, columns=("checked", "name", "state"), show="headings",
                                      height=15, selectmode="extended", style="BookTable.Treeview")
        for column, title, width, minimum in (("checked", "写入", 48, 48), ("name", "PDF", 185, 98),
                                              ("state", "状态", 90, 80)):
            anchor = "center" if column == "checked" else "w"
            self.file_tree.heading(column, text=title, anchor=anchor)
            self.file_tree.column(column, width=width, minwidth=minimum, stretch=column == "name", anchor=anchor)
        ttk.Label(files, textvariable=self.current_file_summary, wraplength=265,
                  style="Muted.TLabel").pack(side="bottom", anchor="w", pady=(5, 0))
        self._scrollers(files, self.file_tree, on_scroll=self._schedule_queue_fit)
        for sequence in ("<Configure>", "<ButtonRelease-1>", "<<ThemeChanged>>"):
            self.file_tree.bind(sequence, self._schedule_queue_fit, add="+")
        self._queue_tip = add_tooltip(self.file_tree, "")
        self.file_tree.bind("<Motion>", self._queue_at_pointer, add="+")
        for sequence in ("<Leave>", "<MouseWheel>", "<KeyPress>"):
            self.file_tree.bind(sequence, lambda _e: self._queue_tip.at_cell("", None), add="+")
        self.file_tree.bind("<Button-1>", self._file_click)
        self.file_tree.bind("<space>", self._file_space)
        for sequence in ("<Control-a>", "<Control-A>"):
            self.file_tree.bind(sequence, self._select_all_files)
        self.file_tree.bind("<Delete>", self._remove_selected_files)
        self.file_tree.bind("<<TreeviewSelect>>", self._selected_file)
        self.file_tree.bind("<Double-1>", self._file_double_click)
        self._build_file_context_menu()
        for sequence in ("<Button-3>", "<Shift-F10>", "<Menu>"):
            self.file_tree.bind(sequence, self._show_file_context)
        self.view_tabs = ttk.Notebook(body)
        body.add(self.view_tabs, weight=3)
        preview = self.preview_body = ttk.Panedwindow(self.view_tabs, orient="horizontal")
        logs = ttk.Frame(self.view_tabs, padding=6)
        self.view_tabs.add(preview, text="书签与目标页")
        self.view_tabs.add(logs, text="处理记录")
        self.manifest_page = ttk.Frame(self.view_tabs, padding=10, style="Paper.TFrame")
        self.view_tabs.add(self.manifest_page, text="写入清单")
        self.manifest_caption = tk.StringVar(master=self.root)
        manifest_head = ttk.Frame(self.manifest_page, style="Paper.TFrame")
        manifest_head.pack(fill="x")
        ttk.Label(manifest_head, text="本批写入范围", style="PaperHeading.TLabel").pack(side="left")
        self.manifest_scope = ttk.Button(manifest_head, command=self._toggle_manifest_scope, style="Secondary.TButton")
        ttk.Label(self.manifest_page, textvariable=self.manifest_caption,
                  style="PaperDetail.TLabel").pack(anchor="w", pady=(4, 10))
        actions = ttk.Frame(self.manifest_page, style="Paper.TFrame")
        actions.pack(side="bottom", fill="x", pady=(5, 0))
        self.manifest_reason = tk.StringVar(master=self.root)
        reason = ttk.Label(actions, textvariable=self.manifest_reason, style="PaperDetail.TLabel",
                           justify="left", width=1)
        reason.pack(side="left", fill="x", expand=True)
        reason.bind("<Configure>", lambda event: reason.configure(wraplength=max(80, event.width))
                    if str(reason.cget("wraplength")) != str(max(80, event.width)) else None)
        ttk.Button(actions, text="定位文件", command=self._locate_manifest_file).pack(side="right")
        self.manifest_tree = ttk.Treeview(self.manifest_page, columns=("name", "effect", "before", "after"),
                                          show="headings", selectmode="browse", style="BookTable.Treeview")
        for col, label, width in (("name", "PDF", 220), ("effect", "按当前设置", 140),
                                  ("before", "原书签", 65), ("after", "拟写入", 65)):
            anchor = "w" if col == "name" else "center"
            self.manifest_tree.heading(col, text=label, anchor=anchor)
            self.manifest_tree.column(col, width=width, minwidth=45, stretch=col == "name", anchor=anchor)
        self._scrollers(self.manifest_page, self.manifest_tree, on_scroll=self._schedule_queue_fit)
        self.manifest_tree.bind("<Configure>", self._schedule_queue_fit, add="+")
        self.manifest_tree.bind("<<TreeviewSelect>>", self._manifest_selected)
        self.manifest_tree.bind("<Return>", self._locate_manifest_file)
        self.manifest_tree.bind("<Double-1>", self._locate_manifest_file)
        self.view_tabs.bind("<<NotebookTabChanged>>", self._refresh_manifest, add="+")
        bookmarks = ttk.Frame(preview, padding=(12, 11, 10, 12), style="Sheet.TFrame")
        preview.add(bookmarks, weight=1)
        ttk.Label(bookmarks, text="书签目录", style="PaperHeading.TLabel").pack(anchor="w", pady=(0, 5))
        self.bookmark_tree = ttk.Treeview(bookmarks, columns=("printed", "pdf"), show="tree headings", selectmode="browse")
        self.bookmark_tree.heading("#0", text="书签", anchor="w")
        self.bookmark_tree.column("#0", width=127, minwidth=72)
        for column, label in (("printed", "印刷页"), ("pdf", "PDF页")):
            self.bookmark_tree.heading(column, text=label, anchor="e")
            self.bookmark_tree.column(column, width=68, minwidth=60, stretch=False, anchor="e")
        self._scrollers(bookmarks, self.bookmark_tree)
        self.empty_bookmarks = ttk.Label(bookmarks, text="预览后选中一本 PDF 查看书签",
                                         justify="center", wraplength=200, style="Hint.TLabel")
        self.bookmark_tree.bind("<<TreeviewSelect>>", self._selected_bookmark)
        page = ttk.Frame(preview, padding=(12, 11, 12, 12), style="Sheet.TFrame")
        preview.add(page, weight=2)
        preview_heading = ttk.Label(page, textvariable=self.preview_heading, width=1,
                                    anchor="w", style="PaperHeading.TLabel")
        preview_heading.pack(fill="x", pady=(0, 5))
        self._preview_heading_tip = add_tooltip(preview_heading, "选择书签查看对应原页。")
        page_tools = ttk.Frame(page, padding=(6, 3), style="BarInset.TFrame")
        page_tools.pack(side="bottom", fill="x", pady=(4, 0))
        zoom_group = ttk.Frame(page_tools, style="Zoom.TFrame", padding=2)
        zoom_group.pack(side="left")
        smaller = ttk.Button(zoom_group, text="−", width=3, command=lambda: self._zoom_preview(1 / 1.2),
                             style="Zoom.TButton")
        smaller.pack(side="left")
        add_tooltip(smaller, "缩小原页预览。Ctrl+滚轮也可缩放，范围 50%–300%。")
        self.preview_zoom_button = ttk.Button(zoom_group, textvariable=self.preview_zoom, width=6,
                                              command=lambda: self._zoom_preview(reset=True),
                                              style="Zoom.TButton")
        self.preview_zoom_button.pack(side="left")
        add_tooltip(self.preview_zoom_button, "显示当前缩放；点击恢复 100% 默认适宽。Ctrl+滚轮缩放。")
        larger = ttk.Button(zoom_group, text="+", width=3, command=lambda: self._zoom_preview(1.2),
                            style="Zoom.TButton")
        larger.pack(side="left")
        add_tooltip(larger, "放大原页预览。滚轮上下浏览，Ctrl+滚轮缩放。")
        page_caption = ttk.Label(page_tools, textvariable=self.page_status, width=1, wraplength=190,
                                 style="BarDetail.TLabel")
        page_caption.pack(side="left", fill="x", expand=True, padx=(6, 0))
        self._page_status_tip = add_tooltip(page_caption, self.page_status.get())
        self.image_canvas = tk.Canvas(page, name="pdf_page_canvas", background="white", highlightthickness=0)
        self._scrollers(page, self.image_canvas)
        self.empty_page = ttk.Label(self.image_canvas, text="选择一项书签查看目标页\n滚轮浏览 · Ctrl+滚轮缩放",
                                    justify="center", style="ReaderHint.TLabel", wraplength=240)
        self.image_canvas.bind("<MouseWheel>", self._preview_wheel)
        self.image_canvas.bind("<Button-4>", self._preview_wheel)
        self.image_canvas.bind("<Button-5>", self._preview_wheel)
        self.log = tk.Text(logs, wrap="none", state="disabled", font="TkTextFont")
        self._scrollers(logs, self.log)
        self.view_tabs.bind("<<NotebookTabChanged>>", lambda _: self._refresh_empty_states(), add="+")
        self._backup_state()
        self._refresh_empty_states()

    def _build_menus(self, nav):
        self._menu_origin = None
        self.command_buttons = []
        for index, label in enumerate(("编辑", "视图", "帮助")):
            button = ttk.Menubutton(nav, text=label, direction="below", style="Command.TMenubutton")
            button.grid(row=0, column=index + 1, padx=1)
            self.command_buttons.append(button)
        for index, button in enumerate(self.command_buttons):
            for key, step in (("<Left>", -1), ("<Right>", 1)):
                other = self.command_buttons[(index + step) % len(self.command_buttons)]
                button.bind(key, lambda event, target=other: target.focus_set() or "break")
            for key in ("<Return>", "<Down>"):
                button.bind(key, lambda event: event.widget.event_generate("<<Invoke>>") or "break")
            button.bind("<Escape>", self._return_from_commands)
        edit, view, help_button = self.command_buttons
        self.edit_menu = tk.Menu(edit, tearoff=False, postcommand=self._update_edit_menu)
        self.view_menu = tk.Menu(view, tearoff=False, postcommand=self._update_view_menu)
        self.theme_menu = tk.Menu(self.view_menu, tearoff=False)
        for label, name in (("日间模式", "light"), ("夜间模式", "dark"), ("护眼模式", "eye_care")):
            self.theme_menu.add_radiobutton(label=label, value=name, variable=self.theme, command=self._set_theme)
        self.ui_scale_menu = tk.Menu(self.view_menu, tearoff=False)
        for label, scale in (("标准（100%）", 100), ("较大（110%）", 110), ("大字（125%）", 125)):
            self.ui_scale_menu.add_radiobutton(label=label, value=scale, variable=self.ui_scale,
                                               command=self._set_ui_scale)
        self.view_menu.add_cascade(label="外观", menu=self.theme_menu)
        self.view_menu.add_cascade(label="界面字号", menu=self.ui_scale_menu)
        self.view_menu.add_separator()
        self.view_menu.add_checkbutton(label="窗口置顶", variable=self.topmost)
        self.view_menu.add_checkbutton(label="专注模式", variable=self._view_focus_mode,
                                       command=self._set_active_focus_mode)
        self.view_menu.add_command(label="恢复本页默认布局", command=self._reset_active_layout)
        self.view_menu.add_separator()
        self.view_menu.add_command(label="批量写入…", command=self.open_write_queue)
        self.help_menu = tk.Menu(help_button, tearoff=False)
        self.help_menu.add_command(label="操作说明与快捷键…", command=self._show_help, accelerator="F1")
        self.help_menu.add_separator()
        self.help_menu.add_command(label="版本与更新…", command=self._show_updates)
        self.help_menu.insert_command(1, label="自定义快捷键…", command=self._show_shortcuts)
        for menu in (self.edit_menu, self.view_menu, self.help_menu, self.theme_menu, self.ui_scale_menu):
            menu._pdf_command_menu = True
        for button, menu in zip(self.command_buttons, (self.edit_menu, self.view_menu, self.help_menu)):
            button.configure(menu=menu)

    def _remember_command_origin(self, event):
        if (isinstance(event.widget, tk.Misc) and event.widget not in self.command_buttons
                and str(event.widget) == str(self.root.tk.call("focus"))
                and event.widget.winfo_toplevel() is self.root):
            self._menu_origin = event.widget

    def _command_target(self):
        target = self.root.focus_get()
        if target in self.command_buttons or target is None or isinstance(target, tk.Menu):
            target = self._menu_origin
        return target if target is not None and target.winfo_exists() and target.winfo_ismapped() else None

    def _focus_commands(self, event=None):
        if event is not None and event.state & 0x000d:  # Shift, Ctrl and Alt combinations belong to their controls.
            return
        if self.root.focus_get() in self.command_buttons:
            return self._return_from_commands()
        self._menu_origin = self.root.focus_get()
        self.command_buttons[0].focus_set()
        return "break"

    def _return_from_commands(self, event=None):
        target = self._command_target()
        (target or self.library_button).focus_set()
        return "break"

    def _show_shortcuts(self):
        if not self.closed:
            dialog = show_help(self.root, self.theme.get())
            dialog.show_shortcuts()

    def _active_editor(self):
        if (self.workspace_tabs.select() == str(self.editor_page)
                and self.editor is not None and not self.editor.closed):
            return self.editor
        return None

    def _find_tool(self):
        editor = self._active_editor()
        if editor is not None:
            editor.open_outline_tools()

    def _fit_navigation(self, event):
        if event.height != getattr(self, "_navigation_height", 0):
            self._navigation_height = self.book_dock.top = event.height
            self.workspace_tabs.configure(padding=(0, event.height, 0, 0))
            if self.book_dock.visible:
                self.book_dock.layout()

    def _open_global_settings(self):
        host = self.recognition_settings
        if host.page is not None:
            if self.workspace_tabs.select() != str(host.page):
                if not self.closed and not self._workspace_busy():
                    host.return_focus = self.root.focus_get()
                    host.return_page = self.workspace_tabs.select()
                    self._select_workspace(host.page)
            return
        self._show_recognition_settings("rules")

    def _show_recognition_settings(self, section="service", resume=None):
        if not self.closed and not self._workspace_busy():
            creating = self.recognition_settings.page is None
            self.recognition_settings.open(section, resume)
            if creating:
                self._bind_workspace_navigation(self.recognition_settings.page)
                refresh_theme_widgets(self.recognition_settings.page)

    def _recognition_defaults_changed(self):
        self.root._reduce_motion = self.recognition_profile.reduce_motion
        self.editor_settings["editor_confirm_multi_delete"] = self.recognition_profile.confirm_multi_delete
        defaults = self.recognition_profile.write_defaults
        if defaults != self._write_defaults():
            self._updating = True
            try:
                self.existing.set("替换已有书签" if defaults["existing"] == "replace" else "跳过已有书签（默认）")
                self.backup.set(defaults["backup"])
                self.clear_cache.set(defaults["clear_cache"])
            finally:
                self._updating = False
            self._write_preferences_changed()
        if self.editor is not None and not self.editor.closed:
            self.editor.recognition_defaults_changed()

    def _workspace_busy(self):
        return self.busy or (self.editor is not None and not self.editor.closed and self.editor.busy)

    def _editor_action(self, action):
        editor = self._active_editor()
        if self.closed or self._workspace_busy() or editor is None:
            return
        getattr(editor, action)()

    def _select_workspace(self, page):
        reading_directory = (not self.busy and getattr(self.editor, "_active_action", None) in ("draft", "ai_document", "locate_missing")
                             and page in (self.main_page, self.editor_page))
        if self.closed or self._workspace_busy() and not reading_directory:
            return "break"
        if self.workspace_tabs.select() == str(page):
            return "break"
        editor = self._active_editor()
        if editor is not None:
            if not editor._apply_auto(report=True):
                return "break"
            editor._close_inline()
        if page is self.editor_page and (self.editor is None or self.editor.closed):
            self._open_editor(from_library=True)
        else:
            self.workspace_tabs.select(page)
        return "break"

    def open_write_queue(self):
        self._select_workspace(self.main_page)

    def queue_dropped_files(self, paths):
        self.open_write_queue()
        if self.workspace_tabs.select() != str(self.main_page) or self.busy:
            return False
        self._handle_drop_paths(paths)
        return True

    def _switch_workspace(self, _event=None):
        host = self.recognition_settings
        if host.page is not None and self.workspace_tabs.select() == str(host.page):
            return self._select_workspace(self.workspace_tabs.nametowidget(host.return_page))
        page = self.main_page if self.workspace_tabs.select() == str(self.editor_page) else self.editor_page
        return self._select_workspace(page)

    def _bind_workspace_navigation(self, widget):
        # Notebook class bindings otherwise consume Ctrl+Tab before the root's
        # edit/busy guard and can switch an unrelated inner notebook instead.
        pending = [widget]
        while pending:
            current = pending.pop()
            if isinstance(current, ttk.Notebook):
                for sequence in ("<Control-Tab>", "<Control-Shift-Tab>"):
                    current.bind(sequence, self._switch_workspace, add="+")
            pending.extend(current.winfo_children())

    def _show_help(self, _event=None):
        if not self.closed:
            show_help(self.root, self.theme.get())
        return "break"

    def _edit_context(self):
        focus = self._command_target()
        if (self.workspace_tabs.select() == str(self.editor_page)
                and self.editor is not None and not self.editor.closed
                and focus is self.editor.tree):
            return self.editor
        if self.workspace_tabs.select() == str(self.main_page) and focus is self.file_tree:
            return self
        return None

    def _text_commands(self, field):
        editable = (field.instate(["!readonly", "!disabled"]) if isinstance(field, ttk.Entry)
                    else str(field.cget("state")) == "normal")
        copyable = not field.cget("show") and field.selection_present()
        def invoke(event):
            if field.winfo_exists() and field.winfo_ismapped():
                field.focus_set()
                field.event_generate(event)
        for label, event, key, allowed in (
                ("剪切", "<<Cut>>", "Ctrl+X", editable and copyable),
                ("复制", "<<Copy>>", "Ctrl+C", copyable),
                ("粘贴", "<<Paste>>", "Ctrl+V", editable),
                ("全选文字", "<<SelectAll>>", "Ctrl+A", field.index("end") > 0)):
            self.edit_menu.add_command(label=label, accelerator=key, command=lambda e=event: invoke(e),
                                       state="normal" if allowed else "disabled")

    def _list_commands(self, editor):
        context = self._edit_context()
        enabled = context is not None and not self._workspace_busy() and not context.closed
        tree = editor.tree if editor else self.file_tree
        for label, action, key in (("选中全部", "select_all", "Ctrl+A"),
                                   ("清除选中", "clear", ""),
                                   ("删除所选目录项" if editor else "移除所选（保留文件）", "delete", "Delete")):
            if editor:
                key = self.shortcut_profile.key(action)
            applicable = enabled and (tree.get_children() if action == "select_all" else tree.selection())
            self.edit_menu.add_command(label=label, command=lambda action=action: self._edit_action(action),
                                       accelerator=key, state="normal" if applicable else "disabled")

    def _update_edit_menu(self):
        self.edit_menu.delete(0, "end")
        editor = self._active_editor()
        target = self._command_target()
        if isinstance(target, (tk.Entry, ttk.Entry)) and not isinstance(target, ttk.Combobox):
            self._text_commands(target)
        else:
            self._list_commands(editor)
        if editor is None:
            refresh_command_menu(self.edit_menu)
            return
        available = editor is not None and not self.closed and not self._workspace_busy()
        self.edit_menu.add_separator()
        for label, action in (("撤销目录修改", "undo"), ("重做目录修改", "redo")):
            self.edit_menu.add_command(label=label, command=lambda action=action: self._editor_action(action),
                                       accelerator=self.shortcut_profile.key(action),
                                       state="normal" if available and editor.draft is not None else "disabled")
        self.edit_menu.add_separator()
        self.edit_menu.add_command(label="查找目录…", command=lambda: self._editor_action("focus_search"),
                                   accelerator=self.shortcut_profile.key("find"), state="normal" if available else "disabled")
        refresh_command_menu(self.edit_menu)

    def _set_update_offer(self, offer):
        label = "版本与更新…"
        if offer is not None:
            label += f"（发现 v{offer.version}）"
        self.help_menu.entryconfigure("end", label=label)

    def _edit_action(self, action):
        context = self._edit_context()
        if context is None or self._workspace_busy() or context.closed:
            return
        if context is self:
            callback = {"select_all": self._select_all_files, "clear": self._clear_file_selection,
                        "delete": self._remove_selected_files}.get(action)
        else:
            callback = {"select_all": context.select_all_entries, "clear": context.clear_selection,
                        "delete": context.delete_entry,
                        "expand": lambda: context.set_selected_expanded(True),
                        "collapse": lambda: context.set_selected_expanded(False)}.get(action)
        if callback is not None:
            callback()

    def _toggle_write_options(self):
        if self.focus_mode.get():
            self.focus_mode.set(False)
            if self._write_options_open:
                return
        self._write_options_open = not self._write_options_open
        if self._write_options_open:
            self.write_options.grid()
        else:
            self.write_options.grid_remove()
        self._apply_focus_mode()

    def _toggle_intake(self):
        self._intake_open = not self._intake_open
        self._apply_focus_mode()

    def _apply_focus_mode(self):
        if self._landing_active:
            self.source_tabs.pack(in_=self.intake_card, fill="x", before=self.landing_actions)
        elif self.focus_mode.get():
            self.intake_button.pack_forget()
            self.source_tabs.pack_forget()
        else:
            self.intake_button.state(["selected" if self._intake_open else "!selected"])
            self.intake_button.pack(side="left", padx=6)
            if self._intake_open:
                self.source_tabs.pack(in_=self._queue_tools.master, fill="x", pady=(0, 8), before=self._queue_tools)
            else:
                self.source_tabs.pack_forget()
        if self.focus_mode.get() or self._landing_active and not self._write_options_open:
            self.write_options.grid_remove()
            self.settings_row.pack_forget()
        else:
            self.settings_row.pack(fill="x", before=self._write_actions)
            if self._write_options_open:
                self.write_options.grid()
        self.write_options_button.state(["selected" if self._write_options_open and not self.focus_mode.get()
                                        else "!selected"])

    def _active_focus_context(self):
        if (self.workspace_tabs.select() == str(self.editor_page)
                and self.editor is not None and not self.editor.closed):
            return self.editor
        return self

    def _update_view_menu(self):
        self._view_focus_mode.set(self.focus_mode.get())
        settings_active = self.workspace_tabs.select() == str(self.recognition_settings.page)
        for label in ("专注模式", "恢复本页默认布局"):
            self.view_menu.entryconfigure(label, state="disabled" if settings_active else "normal")
        refresh_command_menu(self.view_menu)

    def _set_active_focus_mode(self):
        self.focus_mode.set(self._view_focus_mode.get())
        try:
            self._save_settings()
        except OSError as error:
            messagebox.showwarning("设置未保存", f"无法保存专注模式：{error}", parent=self.root)

    def _focus_changed(self, *_):
        self._apply_focus_mode()
        self._view_focus_mode.set(self.focus_mode.get())

    def _reset_active_layout(self):
        context = self._active_focus_context()
        if context is not self:
            context.reset_layout()
            return
        for memory in self._layout_memories.values():
            memory.reset()
        try:
            self._save_settings()
        except OSError as error:
            messagebox.showwarning("设置未保存", f"无法保存布局设置：{error}", parent=self.root)

    def _update_file_path_menu(self):
        enabled = self._focused_file() is not None
        for index in (0, 1):
            self.file_path_menu.entryconfigure(index, state="normal" if enabled else "disabled")

    def _copy_current_path(self):
        iid = self._focused_file()
        if iid is not None:
            self.root.clipboard_clear()
            self.root.clipboard_append(str(self.items[iid]["pdf_path"]))

    def _open_current_folder(self):
        iid = self._focused_file()
        if iid is None:
            return
        folder = self.items[iid]["pdf_path"].parent
        if not folder.is_dir():
            self.status.set(f"所在文件夹已不存在：{folder}")
            return
        try:
            os.startfile(folder)
        except OSError as error:
            self.status.set(f"无法打开所在文件夹：{error}")

    def _refresh_empty_states(self):
        if self._solo_book is not None and not self.busy:
            record = next(iter(self.items.values())) if len(self.items) == 1 else None
            if not record or not record["ready"] or record["pdf_path"] != self._solo_book:
                self._set_queue_visible(True)
                self.queue_toggle.grid_remove()
                self._solo_book = None
        has_log = not self.items and self.log.compare("end-1c", ">", "1.0")
        landing = not self.items and not (has_log and self.view_tabs.select() == str(self.log.master))
        if self.busy and not self.items:
            landing = self._landing_active
        if landing != self._landing_active:
            self._landing_active = landing
            self.empty_files.place_forget()
            self.empty_files.pack_forget()
            if landing:
                self.main_body.pack_forget()
                self.file_landing.pack(fill="both", expand=True)
                self.empty_files.configure(text="可直接拖入 PDF 和目录 JSON", style="PaperDetail.TLabel")
                self.empty_files.pack(in_=self.intake_card, anchor="w", before=self.landing_actions, pady=(3, 12))
                self.file_path_button.grid_remove()
                self.selection_label.grid_remove()
                self.write_button.grid_remove()
            else:
                self.file_landing.pack_forget()
                self.main_body.pack(fill="both", expand=True)
                self.empty_files.configure(text="没有匹配的文件，可清除筛选查看全部")
                self.file_path_button.grid()
                self.selection_label.grid()
                self.write_button.grid()
            self._apply_focus_mode()
        if landing and has_log and not self.landing_log.winfo_manager():
            self.landing_log.pack(side="right")
        if landing:
            return
        for hint, target, empty in (
                (self.empty_files, self.file_tree, not self.file_tree.get_children()),
                (self.empty_bookmarks, self.bookmark_tree, not self.bookmark_rows),
                (self.empty_page, self.image_canvas, self._preview_target is None)):
            if empty:
                hint.place(in_=target, relx=.5, rely=.42, anchor="center")
                hint.lift()
            else:
                hint.place_forget()

    def _show_landing_log(self):
        self.view_tabs.select(self.log.master)
        self._refresh_empty_states()

    def _set_queue_visible(self, visible):
        current = str(self.queue_pane) in self.main_body.panes()
        if visible == current:
            return
        width = self.main_body.winfo_width()
        if visible:
            self.main_body.insert(0, self.queue_pane, weight=1)
            if self._queue_ratio is not None and width > 1:
                self.main_body.sashpos(0, round(width * self._queue_ratio))
        else:
            if width > 1:
                self._queue_ratio = self.main_body.sashpos(0) / width
            self.main_body.forget(self.queue_pane)
        self.queue_toggle.state(["selected" if visible else "!selected"])

    def _toggle_solo_queue(self):
        show = str(self.queue_pane) not in self.main_body.panes()
        self._set_queue_visible(show)
        (self.file_tree if show else self.bookmark_tree).focus_set()

    def _build_file_context_menu(self):
        menu = self.file_context_menu = tk.Menu(self.file_tree, tearoff=False)
        menu.add_command(label="查看 / 编辑目录…", command=self._open_editor)
        menu.add_separator()
        menu.add_command(label="勾选所选项目", command=lambda: self._set_selected_checked(True))
        menu.add_command(label="取消所选勾选", command=lambda: self._set_selected_checked(False))
        menu.add_separator()
        menu.add_command(label="选中全部", command=self._select_all_files, accelerator="Ctrl+A")
        menu.add_command(label="清除选中", command=self._clear_file_selection)
        menu.add_command(label="移除所选（保留文件）", command=self._remove_selected_files, accelerator="Delete")
        menu.add_separator()
        menu.add_command(label="单本处理详情…", command=self._show_file_details)

    def _show_file_context(self, event):
        if self.busy or self.closed:
            return "break"
        mouse = getattr(event, "num", None) == 3
        iid = self.file_tree.identify_row(event.y) if mouse else self._focused_file()
        if iid in self.items:
            previous = self.file_tree.focus()
            if iid not in self.file_tree.selection():
                self.file_tree.selection_set(iid)
            self.file_tree.focus(iid)
            if previous != iid:
                self._selected_file()
        self.file_tree.focus_set()
        for index in (0, 2, 3, 7):
            self.file_context_menu.entryconfigure(index, state="normal" if iid in self.items else "disabled")
        self.file_context_menu.entryconfigure("单本处理详情…", state="normal" if iid in self.items else "disabled")
        self.file_context_menu.entryconfigure(5, state="normal" if self.items else "disabled")
        self.file_context_menu.entryconfigure(6, state="normal" if self.file_tree.selection() else "disabled")
        if mouse:
            x, y = event.x_root, event.y_root
        else:
            bounds = self.file_tree.bbox(iid) if iid else ()
            x = self.file_tree.winfo_rootx() + 20
            y = self.file_tree.winfo_rooty() + (bounds[1] + bounds[3] if bounds else 25)
        try:
            self.file_context_menu.tk_popup(x, y)
        finally:
            self.file_context_menu.grab_release()
        return "break"

    def _set_selected_checked(self, checked):
        if not self.closed:
            self._change_checks(self.file_tree.selection(), checked)

    def _resize_workspace(self, event):
        if event.widget is not self.root or self.closed:
            return
        size = event.width, event.height
        if size == self._requested_size:
            return
        self._requested_size = size
        if self._resize_after is not None:
            self.root.after_cancel(self._resize_after)
        # A busy event queue may delay both the idle callback and the timer.
        # Apply at least every third distinct size, even during a fast drag.
        self._resize_count += 1
        if self._workspace_size is None or self._resize_count >= 3 or any(
                current == minimum and current < previous
                for current, minimum, previous in zip(size, self.root.minsize(), self._workspace_size)):
            self._layout_workspace()
        else:
            # Start the quiet interval after queued input, not before a slow
            # configure handler that may itself consume the entire interval.
            self._resize_after = self.root.after_idle(self._arm_resize_timer)

    def _arm_resize_timer(self):
        self._resize_after = self.root.after(16, self._layout_workspace)

    def _layout_workspace(self):
        self._resize_after = None
        self._resize_count = 0
        if not self.closed:
            size = self.root.winfo_width(), self.root.winfo_height()
            if size != self._workspace_size:
                if self._workspace_size is None or size[0] != self._workspace_size[0]:
                    self._navigation.place_configure(width=size[0])
                self.book_dock.layout()
                self._workspace_size = size

    def _set_theme(self):
        apply_theme(self.root, self.theme.get())
        self._theme_caption()
        try:
            self._save_settings()
        except OSError as error:
            messagebox.showwarning("设置未保存", f"无法保存外观设置：{error}", parent=self.root)

    def _theme_caption(self):
        if self.titlebar_pin.native is not None:
            from ui_theme import PALETTES
            theme = self.theme.get()
            p = PALETTES[theme]
            self.titlebar_pin.native.theme_caption(theme == "dark", p["masthead"], p["masthead_text"])

    def _set_ui_scale(self):
        apply_ui_scale(self.root, self.ui_scale.get())
        try:
            self._save_settings()
        except OSError as error:
            messagebox.showwarning("设置未保存", f"无法保存界面字号：{error}", parent=self.root)

    def _path_row(self, frame, row, label, variable, command, columns=3):
        frame.columnconfigure(1, weight=1)
        ttk.Label(frame, text=label).grid(row=row, column=0, sticky="w", padx=(0, 8), pady=3)
        entry = ttk.Entry(frame, textvariable=variable)
        entry.grid(row=row, column=1, columnspan=columns - 2, sticky="ew", pady=3)
        if variable is self.pdf or variable is self.toc:
            save_input = lambda _event: self._register_single_input(explicit_toc=variable is self.toc)
            entry.bind("<FocusOut>", save_input)
            entry.bind("<Return>", save_input)
        button = ttk.Button(frame, text="浏览…", command=command)
        button.grid(row=row, column=columns - 1, padx=(8, 0), pady=3)
        self.inputs.extend((entry, button))
        return entry, button

    @staticmethod
    def _scrollers(parent, widget, *, on_scroll=None):
        frame = ttk.Frame(parent, style="Paper.TFrame")
        frame.pack(fill="both", expand=True)
        vertical = ttk.Scrollbar(frame, orient="vertical", command=widget.yview)
        horizontal = ttk.Scrollbar(frame, orient="horizontal", command=widget.xview)
        def scrolled(first, last):
            vertical.set(first, last)
            on_scroll()

        widget.configure(yscrollcommand=scrolled if on_scroll else vertical.set, xscrollcommand=horizontal.set)
        widget.grid(in_=frame, row=0, column=0, sticky="nsew")
        # The later-created sibling frame must not cover the scrolled widget.
        widget.tk.call("raise", widget._w)
        vertical.grid(row=0, column=1, sticky="ns")
        horizontal.grid(row=1, column=0, sticky="ew")
        frame.rowconfigure(0, weight=1)
        frame.columnconfigure(0, weight=1)

    def _append(self, text):
        self.log.configure(state="normal")
        self.log.insert("end", text + "\n")
        self.log.see("end")
        self.log.configure(state="disabled")

    def _source_tab_changed(self, _event=None):
        value = ("single", "batch", "dropped")[self.source_tabs.index(self.source_tabs.select())]
        if self.busy:
            self.source_tabs.select(("single", "batch", "dropped").index(self.mode.get()))
        elif value != self.mode.get():
            self.mode.set(value)

    def _invalidate(self, *_):
        if self._updating:
            return
        if _ and _[0] in {str(self.pdf), str(self.folder), str(self.mode)}:
            self._removed_files.clear()
        self.plans = []
        for iid, item in self.items.items():
            item["plan"], item["ready"] = None, False
            if item["toc_path"] is not None:
                item["state"] = "需重新预览"
            self._paint_item(iid)
        self._clear_bookmarks()
        self.source_tabs.select(("single", "batch", "dropped").index(self.mode.get()))
        self.status.set("输入或选项已改变，请重新预览。")
        self._backup_state()
        self._update_write_button()

    def _backup_state(self):
        for widget in self.backup_widgets:
            widget.configure(state="disabled" if self.busy or not self.backup.get() else "normal")
        policy = "替换已有书签" if self.existing.get() == "替换已有书签" else "跳过已有书签"
        backup = "备份开启（自定义目录）" if self.backup_dir.get().strip() else "备份开启（原目录 _backup）"
        if not self.backup.get():
            backup = "备份关闭"
        cache = "清缓存开启（须退出 Zotero）" if self.clear_cache.get() else "清缓存关闭"
        cleanup = "删除 JSON 开启" if self.delete_toc.get() else "删除 JSON 关闭"
        self.write_options_summary.set(" · ".join((policy, backup, cache, cleanup)))

    def _apply_topmost(self, *_):
        self.root.attributes("-topmost", self.topmost.get())
        self.editor_settings["editor_topmost"] = self.topmost.get()

    def _workspace_changed(self, _event=None):
        if self.closed or self._starting or self._closing_app:
            return
        selected = self.workspace_tabs.select()
        if selected == str(self.editor_page) and (self.editor is None or self.editor.closed):
            if self.busy:
                self.workspace_tabs.select(self.main_page)
                return
            self._open_editor(from_library=True)
            if self.editor is None:
                return
        if selected == self._active_workspace:
            return
        host = self.recognition_settings
        if host.page is not None and self._active_workspace == str(host.page):
            host.resume = None
            host.page.continuing = False
            host.page.save_button.configure(text="保存并返回")
        if host.page is not None and selected == str(host.page) and self._active_workspace in (
                str(self.editor_page), str(self.main_page)):
            if host.return_page != self._active_workspace:
                host.return_focus = None
            host.return_page = self._active_workspace
        if self._active_workspace == str(self.editor_page) and self.root.winfo_ismapped():
            if self.editor is not None and not self.editor.closed:
                self.editor._persist_settings()
        self._active_workspace = selected
        self._display_workspace_selection(self.book_dock.visible)
        animate_workspace_marker(self.workspace_tabs, self._tab_transition)

    def _display_workspace_selection(self, shelf_open):
        self.library_button.state(["selected"] if shelf_open else ["!selected"])
        selected = self.workspace_tabs.select()
        self.settings_button.state(["selected"] if selected == str(self.recognition_settings.page) else ["!selected"])
        if selected == str(self.editor_page):
            self.tool_finder.grid()
        else:
            self.tool_finder.grid_remove()

    def _editor_closed(self):
        if not self._closing_app and not self.closed and self._empty_after is None:
            self._empty_after = self.root.after_idle(self._reopen_workbench)

    def _reopen_workbench(self):
        self._empty_after = None
        if not self.closed and self._active_editor() is None and self.workspace_tabs.select() == str(self.editor_page):
            self._open_editor(from_library=True)

    def _editor_task_blocked(self):
        return self.busy

    def _initialdir(self):
        return self.last_dir if self.last_dir and Path(self.last_dir).is_dir() else None

    def _remember_path(self, path):
        path = Path(path)
        self.last_dir = str(path if path.is_dir() else path.parent)

    def _register_single_input(self, force=False, explicit_toc=False):
        pdf, toc = self.pdf.get().strip(), self.toc.get().strip()
        if pdf and (force or (pdf, toc) != self._accepted_input):
            if self.book_workspace.register([(pdf, toc if explicit_toc else None)]):
                self._accepted_input = (pdf, toc)

    def _choose_pdf(self):
        paths = filedialog.askopenfilenames(title="选择原 PDF（可多选）", initialdir=self._initialdir(), filetypes=[("PDF", "*.pdf")])
        if len(paths) > 1:
            self._handle_drop_paths(paths)
            return True
        if paths:
            path = paths[0]
            self._remember_path(path)
            self.pdf.set(path)
            sidecar = Path(path).with_suffix(".toc.json")
            self.toc.set(str(sidecar) if sidecar.is_file() else "")
            self._register_single_input(force=True)
            return True
        return False

    def _choose_toc(self):
        path = filedialog.askopenfilename(title="选择目录 JSON", initialdir=self._initialdir(), filetypes=[("JSON", "*.json")])
        if path:
            self._remember_path(path)
            self.toc.set(path)
            self._register_single_input(force=True, explicit_toc=True)
            return True
        return False

    def _choose_folder(self):
        path = filedialog.askdirectory(title="选择包含 PDF 的文件夹", initialdir=self._initialdir())
        if path:
            self._remember_path(path)
            self.folder.set(path)
            return True
        return False

    def _choose_backup_dir(self):
        path = filedialog.askdirectory(title="选择备份文件夹", initialdir=self._initialdir())
        if path:
            self._remember_path(path)
            self.backup_dir.set(path)

    def _choose_files(self):
        paths = filedialog.askopenfilenames(title="添加 PDF 与目录 JSON", initialdir=self._initialdir(),
                                           filetypes=[("PDF / JSON", "*.pdf *.json"), ("所有文件", "*.*")])
        if paths:
            self._handle_drop_paths(paths)
            return True
        return False

    def _library_editor(self):
        if self._workspace_busy():
            self.status.set("当前文件操作结束后即可打开另一本书。")
            return None
        if self.editor is not None and not self.editor.closed and not self.editor._apply_auto(report=True):
            return None
        self._open_editor(from_library=True)
        return self.editor

    def _library_write(self, pairs):
        if self._workspace_busy():
            self.status.set("当前文件操作结束后即可加入写入队列。")
            return
        if self._active_editor() is not None and not self.editor._apply_auto(report=True):
            return
        self._select_workspace(self.main_page)
        if self.workspace_tabs.select() != str(self.main_page):
            return
        valid = [(pdf, toc) for pdf, toc in pairs if pdf.is_file()]
        if not valid:
            self.status.set("所选 PDF 无法访问，请检查文件位置。")
            return
        associations = {self._key(pdf): toc for pdf, toc in valid if toc.is_file()}
        self._handle_drop_paths([pdf for pdf, _toc in valid], register=False, associations=associations)

    def _open_editor(self, generate=False, from_library=False):
        if self.busy:
            return
        from toc_editor import open_editor

        pdf, toc = self.pdf.get().strip(), self.toc.get().strip()
        if self.mode.get() != "single":
            pdf, toc = None, None
            iid = self._focused_file()
            if iid is not None:
                item = self.items[iid]
                pdf, toc = item["pdf_path"], item["toc_path"]
        if from_library:
            pdf = toc = None
        elif self.mode.get() == "single":
            self._register_single_input(explicit_toc=True)
        dialog = getattr(self.editor, "window", self.editor)
        if dialog is not None and dialog.winfo_exists() and not self.editor.closed:
            same_draft = pdf and self.editor._already_editing(pdf)
            load_toc = toc and self.editor._loaded_json != document_path(toc)
            if pdf and (not same_draft or generate or load_toc):
                if self.editor.busy or not self.editor._apply_auto(report=True):
                    return
                if generate:
                    if not self.editor._set_pdf(pdf):
                        return
                    self.editor.json.set("")
                    self.editor.mode = "generate"
                    self.editor.source_tabs.select(0)
                    self.editor.open_pdf_bookmarks(automatic=True)
                else:
                    self.editor._handle_drop_paths([pdf, toc] if toc else [pdf])
            self.workspace_tabs.select(self.editor_page)
            return
        self._render_token += 1
        self._cancel_preview_render()
        self._preview_key = None
        self.editor = open_editor(self.root, self.executor, pdf_path=pdf or None,
                                  toc_path=None if generate else toc or None, on_saved=self._editor_saved,
                                  editor_settings=self.editor_settings, on_settings_changed=self._editor_settings_changed,
                                  draft_dir=settings_path(self.settings_path).parent / "editor_drafts",
                                  host=self.editor_page, on_closed=self._editor_closed,
                                  task_guard=self._editor_task_blocked, theme_var=self.theme,
                                  on_theme_changed=self._set_theme, topmost_var=self.topmost,
                                  focus_var=self.focus_mode, recognition_profile=self.recognition_profile,
                                  open_settings=self._show_recognition_settings, book_workspace=self.book_workspace,
                                  output_host=self)
        if self.editor is not None:
            self._bind_workspace_navigation(self.editor.window)
            self.workspace_tabs.select(self.editor_page)

    def _editor_settings_changed(self, updates):
        self.editor_settings.update({key: value for key, value in updates.items() if key in self.editor_settings})
        try:
            self._save_settings()
        except OSError as error:
            messagebox.showwarning("设置未保存", f"无法保存目录工作台设置：{error}", parent=self.root)

    def _save_custom_shortcuts(self, overrides):
        save_settings({"editor_shortcuts": overrides}, self.settings_path)
        self.editor_settings["editor_shortcuts"] = dict(overrides)

    def _editor_saved(self, pdf, toc):
        self.pending_editor_saves.append((Path(pdf), Path(toc)))
        if self.busy:
            self._append(f"目录已保存：{toc}")
        else:
            self._apply_editor_saves()

    def _apply_editor_saves(self):
        if self.busy or not self.pending_editor_saves:
            return
        pairs, self.pending_editor_saves = self.pending_editor_saves, []
        for pdf, toc in pairs:
            self.toc_overrides[self._key(pdf)] = toc
            if self.mode.get() == "single" and self.pdf.get().strip() and self._key(self.pdf.get()) == self._key(pdf):
                self._updating = True
                try:
                    self.toc.set(str(toc))
                    self._accepted_input = (self.pdf.get(), self.toc.get())
                finally:
                    self._updating = False
            self._invalidate_queued_book(pdf, "目录已保存，待预览", toc_path=toc)

    def _invalidate_queued_book(self, pdf, state, **changes):
        key = self._key(pdf)
        for iid, item in self.items.items():
            if self._key(item["pdf_path"]) == key:
                item.update(changes, plan=None, ready=False, error=None, state=state,
                            toc_signature=None, preview_result=None)
                self._paint_item(iid)
                if self._bookmark_list_item is not None and self._bookmark_list_item[0] == iid:
                    self._clear_bookmarks()
                self.plans = [record["plan"] for record in self.items.values() if record["ready"]]
                self._update_write_button()
                break

    def _write_defaults(self):
        return dict(existing="replace" if self.existing.get() == "替换已有书签" else "skip",
                    backup=self.backup.get(), clear_cache=self.clear_cache.get())

    def _write_preferences_changed(self, *_):
        if self._updating:
            return
        self.recognition_profile.write_defaults.update(self._write_defaults())
        if self.recognition_settings.page is not None:
            self.recognition_settings.page.refresh_write_defaults()
        sheet = getattr(self.editor, "_write_sheet", None)
        if sheet is not None:
            sheet.refresh_defaults(self.current_write_options())
        self._invalidate()

    def current_write_options(self):
        defaults = self._write_defaults()
        return dict(existing=defaults["existing"], backup=defaults["backup"],
                    bookmark_style=self.recognition_profile.bookmark_style,
                    backup_dir=self.backup_dir.get().strip() or None, clear_jasminum_cache=defaults["clear_cache"])

    @staticmethod
    def write_workspace_plan(plan, options, draft_store):
        result = write_plan(plan, track_pdf_revision=True, **options)
        if result["status"] == "written" and draft_store is not None:
            try:
                draft_store.follow_bookmark_write(plan.pdf_path, *result["pdf_revisions"])
            except (OSError, ValueError) as error:
                result["warnings"].append(f"{_DRAFT_WRITE_WARNING}{error}")
        return result

    def current_write_finished(self, pdf, result):
        self._append(f"{pdf.name} · {result['message']}")
        if result.get("backup"):
            self._append(f"备份：{result['backup']}")
        for warning in result.get("warnings", []):
            self._append(warning)
        if result["status"] == "written":
            self._invalidate_queued_book(pdf, "PDF 已写入，需重新预览", write_result=result)

    def _register_drop(self):
        if not self.root.tk.call("info", "commands", "tkdnd::drop_target"):
            return
        widgets = [self.main_page]
        if hasattr(self.root, "drop_target_register"):
            self.root.drop_target_register(DND_FILES)
            self.root.dnd_bind("<<Drop>>", self._on_drop)
        while widgets:
            widget = widgets.pop()
            if isinstance(widget, (tk.Toplevel, tk.Menu)):
                continue
            widgets.extend(widget.winfo_children())
            if hasattr(widget, "drop_target_register"):
                widget.drop_target_register(DND_FILES)
                widget.dnd_bind("<<Drop>>", self._on_drop)

    def _on_drop(self, event):
        if self.workspace_tabs.select() == str(self.recognition_settings.page):
            return REFUSE_DROP
        if (self.workspace_tabs.select() == str(self.editor_page)
                and self.editor is not None and not self.editor.closed):
            return self.editor._on_drop(event)
        if self.busy:
            return COPY if self.book_workspace.add_paths(self.root.tk.splitlist(event.data)) else REFUSE_DROP
        self._handle_drop_paths(self.root.tk.splitlist(event.data))
        return COPY

    @staticmethod
    def _key(path):
        return str(document_path(path)).casefold()

    def _handle_drop_paths(self, paths, *, register=True, associations=None):
        if self.busy:
            return
        incoming = list(dict.fromkeys(document_path(path) for path in paths))
        if not incoming:
            return
        for path in incoming:
            if path.suffix.lower() == ".pdf":
                self._removed_files.discard(self._key(path))
            elif path.is_dir():
                prefix = self._key(path).rstrip("\\/") + os.sep
                self._removed_files.difference_update({key for key in self._removed_files if key.startswith(prefix)})
        previous = {self._key(item["pdf_path"]): dict(item) for item in self.items.values()}
        base = list(self.drop_paths)
        if self.mode.get() == "single" and self.pdf.get().strip():
            base = []
            pdf = document_path(self.pdf.get().strip())
            base.append(pdf)
            if self.toc.get().strip():
                toc = document_path(self.toc.get().strip())
                base.append(toc)
                self.toc_overrides[self._key(pdf)] = toc
        elif self.mode.get() == "batch" and self.folder.get().strip():
            base.append(document_path(self.folder.get().strip()))
        pdfs = [path for path in incoming if path.suffix.lower() == ".pdf"]
        jsons = [path for path in incoming if path.suffix.lower() == ".json"]
        if jsons and self.mode.get() != "single":
            base.extend(item["pdf_path"] for item in previous.values())
        target = None
        if len(pdfs) == len(jsons) == 1:
            self.toc_overrides[self._key(pdfs[0])] = jsons[0]
        elif not pdfs and len(jsons) == 1 and not any(path.is_dir() for path in incoming):
            stem = jsons[0].name[:-9] if jsons[0].name.lower().endswith(".toc.json") else jsons[0].stem
            matches = [path for path in base if path.suffix.lower() == ".pdf" and path.stem.casefold() == stem.casefold()]
            selected = self._focused_file()
            if self.mode.get() == "single" and self.pdf.get().strip():
                target = document_path(self.pdf.get().strip())
            else:
                target = matches[0] if len({self._key(path) for path in matches}) == 1 else (
                    self.items[selected]["pdf_path"] if selected is not None else None)
            if target is not None:
                self.toc_overrides[self._key(target)] = jsons[0]
                base.append(target)
        if associations:
            self.toc_overrides.update(associations)
        unique = {}
        for path in base + incoming:
            if path.is_dir() or path.suffix.lower() in {".pdf", ".json"}:
                unique[self._key(path)] = path
        self.drop_paths = list(unique.values())
        pairs = [(pdf, toc) for pdf, toc in self._dropped_file_pairs(self.drop_paths)
                 if self._key(pdf) not in self._removed_files]
        if register:
            added = set(pdfs)
            supplied = set(jsons)
            self.book_workspace.register((pdf, toc if toc in supplied else None) for pdf, toc in pairs
                                         if pdf in added or pdf == target or toc in supplied)
        directories = [path for path in self.drop_paths if path.is_dir()]
        self._updating = True
        if len(pairs) == 1 and not directories:
            self.mode.set("single")
            self.pdf.set(str(pairs[0][0]))
            self.toc.set(str(pairs[0][1]) if pairs[0][1] else "")
            self._accepted_input = (self.pdf.get(), self.toc.get())
        elif len(directories) == 1 and not pairs:
            self.mode.set("batch")
            self.folder.set(str(directories[0]))
        else:
            self.mode.set("dropped")
        self._updating = False
        self._invalidate()
        records = []
        for pdf, toc in pairs:
            old = previous.get(self._key(pdf))
            checked = old["checked"] if old and old["toc_path"] is not None and not old["error"] else True
            records.append(self._record(pdf, toc, checked))
        self._replace_items(records)
        self._remember_path(incoming[-1])
        self.drop_status.set(f"已添加 {len(pairs)} 个 PDF、{len(directories)} 个文件夹；可继续拖入文件追加或补配 JSON。")
        self.status.set("已添加待处理项，请预览。" if pairs or directories else "已接收 JSON，请再添加对应的 PDF。")

    def _dropped_file_pairs(self, paths):
        return [(pdf, self.toc_overrides.get(self._key(pdf), toc)) for pdf, toc in dropped_pairs(paths)]

    def _clear_inputs(self):
        self._removed_files.clear()
        self._accepted_input = None
        self.drop_paths, self.toc_overrides = [], {}
        self.pdf.set("")
        self.toc.set("")
        self.folder.set("")
        self._replace_items([])
        self.drop_status.set("可拖入 PDF、目录 JSON 或文件夹；拖放不会自动写入。")

    @staticmethod
    def _record(pdf, toc, checked=True):
        return {"pdf_path": Path(pdf), "toc_path": Path(toc) if toc else None, "plan": None,
                "checked": checked if toc else False, "ready": False, "toc_signature": None,
                "state": "未预览" if toc else "缺少目录 JSON", "error": None,
                "preview_result": None, "write_result": None}

    def _replace_items(self, records):
        self.file_tree.delete(*tuple(self.items))
        self.items = {}
        self._queue_labels.clear()
        self._queue_captions.clear()
        for index, record in enumerate(records):
            self._put_item(f"file_{index}", record)
        self._name_queue_copies()
        self._filter_file_items()
        if self.file_tree.get_children():
            self.file_tree.selection_set(self.file_tree.get_children()[0])
        self._update_write_button()

    def _put_item(self, iid, record):
        self.items[iid] = record
        if not self.file_tree.exists(iid):
            self.file_tree.insert("", "end", iid=iid)
        self._paint_item(iid, self._queue_name(iid))

    def _name_queue_copies(self):
        """Disambiguate same-named PDFs without changing file matching or write keys."""
        groups = {}
        for iid, item in self.items.items():
            groups.setdefault(item["pdf_path"].name.casefold(), []).append(iid)
        old = self._queue_labels
        self._queue_labels = {}
        for ids in groups.values():
            if len(ids) > 1:
                paths = [self.items[iid]["pdf_path"] for iid in ids]
                for iid, path, hint in zip(ids, paths, book_suffixes(paths)):
                    self._queue_labels[iid] = f"{hint} · {path.name}"
        for iid in (old.keys() | self._queue_labels.keys()) & self.items.keys():
            self.file_tree.set(iid, "name", self._queue_name(iid))
        self._queue_captions = write_captions({iid: self._queue_name(iid) for iid in self.items})
        self._schedule_queue_fit()

    def _queue_name(self, iid):
        return self._queue_labels.get(iid) or self.items[iid]["pdf_path"].name

    def _schedule_queue_fit(self, _event=None):
        if not self.closed and self._queue_fit_after is None:
            self._queue_fit_after = self.root.after(55, self._fit_queue_names)

    def _fit_queue_names(self):
        self._queue_fit_after = None
        if self.closed or not self.items:
            return
        for tree in (self.file_tree, self.manifest_tree):
            if not tree.winfo_ismapped():
                continue
            style = tree.cget("style") or "Treeview"
            font = tkfont.nametofont(ttk.Style(tree).lookup(style, "font"), root=tree)
            for iid, cell in visible_cells(tree, "name"):
                if iid in self.items:
                    hint = self._queue_captions.get(iid, ("", ""))[1]
                    name = fit_write_name(self._queue_name(iid), font, cell[2] - 10, hint)
                    if tree.set(iid, "name") != name:
                        tree.set(iid, "name", name)

    def _queue_at_pointer(self, event):
        tree = self.file_tree
        iid, column = tree.identify_row(event.y), tree.identify_column(event.x)
        item = self.items.get(iid)
        box = tree.bbox(iid, column) if item and column in ("#2", "#3") else None
        if not box:
            self._queue_tip.at_cell("", None)
            return
        text = str(item["pdf_path"]) if column == "#2" else item["state"]
        self._queue_tip.at_cell(text, box)

    def _paint_item(self, iid, name=None):
        item = self.items[iid]
        tags = ()
        if item["error"] or "失败" in item["state"]:
            tags = ("file_error",)
        elif item["toc_path"] is None:
            tags = ("pending",)
        # Keep the full outcome for details, hover and logs, including JSON cleanup.
        state = item["state"]
        short = {"缺少目录 JSON": "缺少目录", "已有书签，默认跳过": "将跳过",
                 "已有书签，已跳过": "已跳过", "需重新预览": "需预览"}.get(state, state)
        if state.startswith(("已写入，", "已有书签，已跳过，")):
            short = "已写入" if state.startswith("已写入") else "已跳过"
            if "有提示" in state:
                short += " !"
                tags = ("pending",)
        # A progress update must leave the fitted volume visible between paints.
        if name is None:
            name = self.file_tree.set(iid, "name")
        self.file_tree.item(iid, tags=tags, values=("☑" if item["checked"] else "☐", name, short))
        if self._file_filter_after is None:
            self._file_filter_after = self.root.after_idle(self._filter_file_items)
        self._schedule_queue_fit()
        self._refresh_file_details(iid)

    def _file_filter_values(self):
        return self.file_search.get().strip().casefold(), self.file_filter.get(), self.existing.get()

    @staticmethod
    def _file_matches_filter(item, query, mode, existing):
        if query and query not in item["pdf_path"].name.casefold():
            return False
        return {"全部": True, "缺少 JSON": item["toc_path"] is None,
                "预览失败": (item.get("preview_result") or {}).get("status") == "预览失败" or bool(item["error"]),
                "待写入": bool(item["ready"] and item["plan"] is not None and
                              (existing == "替换已有书签" or not item["plan"].existing)),
                "写入失败": (item.get("write_result") or {}).get("status") == "failed",
                "已写入": (item.get("write_result") or {}).get("status") == "written"}.get(mode, True)

    def _filter_file_items(self, *_args):
        if self._file_filter_after is not None:
            self.root.after_cancel(self._file_filter_after)
            self._file_filter_after = None
        if self.closed:
            return "break"
        query, mode, existing = self._file_filter_values()
        filtered = bool(query or mode != "全部")
        visible = (tuple(iid for iid, item in self.items.items() if self._file_matches_filter(item, query, mode, existing))
                   if filtered else tuple(self.items))
        if visible != self.file_tree.get_children():
            self.file_tree.set_children("", *visible)
        if filtered and not self.clear_file_filter_button.winfo_manager():
            self.clear_file_filter_button.grid()
        elif not filtered and self.clear_file_filter_button.winfo_manager():
            self.clear_file_filter_button.grid_remove()
        count = f"显示 {len(visible)} / 共 {len(self.items)} 本" if filtered else f"共 {len(self.items)} 本"
        if self.file_filter_status.get() != count:
            self.file_filter_status.set(count)
        self._update_write_button()
        return "break"

    def _clear_file_filters(self, event=None):
        if event is not None and (self.busy or self.closed or
                                  (not self.file_search.get() and self.file_filter.get() == "全部")):
            return
        self.file_search.set("")
        self.file_filter.set("全部")
        self._filter_file_items()
        return "break"

    def _file_double_click(self, event):
        if self.file_tree.identify_column(event.x) == "#3":
            iid = self.file_tree.identify_row(event.y)
            if iid in self.items:
                self.file_tree.selection_set(iid)
                self.file_tree.focus(iid)
                self._show_file_details()
                return "break"

    def _show_file_details(self):
        iid = self._focused_file()
        if iid is None or self.closed:
            return
        from details_dialog import FileDetailsDialog
        if self._file_details is None or not self._file_details.window.winfo_exists():
            self._file_details = FileDetailsDialog(self.root, iid, self.items[iid])
        else:
            self._file_details.update_record(iid, self.items[iid])
            self._file_details.show()

    def _refresh_file_details(self, iid):
        if (self._file_details is not None and self._file_details.window.winfo_exists()
                and self._file_details.iid == iid and self._file_details.pdf_path == str(self.items[iid]["pdf_path"])):
            self._file_details.update_record(iid, self.items[iid])

    def _file_click(self, event):
        if not event.state & 5 and self.file_tree.identify_column(event.x) == "#1":
            iid = self.file_tree.identify_row(event.y)
            if iid:
                self._toggle_item(iid)

    def _file_space(self, _event):
        self._change_checks(self.file_tree.selection())
        return "break"

    def _focused_file(self):
        selection = self.file_tree.selection()
        focused = self.file_tree.focus()
        iid = focused if focused in selection else selection[0] if selection else None
        return iid if iid in self.items else None

    def _queue_scope_menu(self):
        if self._file_filter_after is not None:
            self._filter_file_items()
        menu = self.file_actions_menu
        filtered = bool(self.file_search.get().strip() or self.file_filter.get() != "全部")
        menu.entryconfigure("选中全部", accelerator="清除筛选 · Ctrl+A" if filtered else "Ctrl+A")
        for label in ("全勾选", "全不勾"):
            menu.entryconfigure(label, accelerator="包括筛选外" if filtered else "")
        if filtered and menu.type("end") != "cascade":
            menu.add_cascade(label="仅当前结果", menu=self.filtered_actions)
        elif not filtered and menu.type("end") == "cascade":
            menu.delete("end")

    def _select_visible_files(self):
        if not self.busy and not self.closed:
            self._filter_file_items()
            self.file_tree.selection_set(self.file_tree.get_children())

    def _select_all_files(self, _event=None):
        if not self.busy and not self.closed:
            if self.file_search.get() or self.file_filter.get() != "全部":
                self._clear_file_filters()
                self.status.set("已清除筛选并选中全部列表项目；写入勾选保持不变。")
            self.file_tree.selection_set(self.file_tree.get_children())
        return "break"

    def _clear_file_selection(self, _event=None):
        if not self.busy and not self.closed:
            self.file_tree.selection_remove(self.file_tree.selection())
        return "break"

    def _remove_selected_files(self, _event=None):
        if self.busy or self.closed:
            return "break"
        selection = self.file_tree.selection()
        selected = {iid for iid in selection if iid in self.items}
        if not selected:
            return "break"
        order = self.file_tree.get_children()
        index = next((i for i, iid in enumerate(order) if iid in selected), 0)
        for iid in selected:
            self._removed_files.add(self._key(self.items.pop(iid)["pdf_path"]))
        self.file_tree.delete(*selected)
        self._name_queue_copies()
        self._filter_file_items()
        self.plans = [item["plan"] for item in self.items.values() if item["ready"]]
        self._clear_bookmarks()
        remaining = self.file_tree.get_children()
        if remaining:
            following = remaining[min(index, len(remaining) - 1)]
            self.file_tree.selection_set(following)
            self.file_tree.focus(following)
            self.file_tree.see(following)
            self._selected_file()
        else:
            self.file_detail.set("列表为空；原 PDF 和 JSON 文件已保留。")
        self._update_write_button()
        self.status.set(f"已移除 {len(selected)} 个列表项目；原 PDF 和 JSON 文件未删除。重新添加或修改来源可恢复列表项目。")
        return "break"

    def _toggle_item(self, iid):
        self._change_checks((iid,))

    def _set_all_checked(self, checked, *, visible_only=False):
        if self.busy:
            return
        if visible_only and self._file_filter_after is not None:
            self._filter_file_items()
        self._change_checks(self.file_tree.get_children() if visible_only else self.items, checked)

    def _change_checks(self, ids, checked=None):
        """Space inverts each eligible row. Recount and refresh the manifest once per gesture."""
        if self.busy or self.closed:
            return
        for iid in ids:
            item = self.items.get(iid)
            if not item:
                continue
            allowed = item["toc_path"] is not None and not item["error"]
            if checked is None and not allowed:
                continue
            value = not item["checked"] if checked is None else bool(checked and allowed)
            if item["checked"] != value:
                item["checked"] = value
                self.file_tree.set(iid, "checked", "☑" if value else "☐")
                self._refresh_file_details(iid)
        self._update_write_button()

    def _checked_items(self):
        return [(iid, item) for iid, item in self.items.items() if item["checked"] and item["ready"] and item["plan"]]

    def _retry_files(self):
        return [(iid, item["pdf_path"], item["toc_path"]) for iid, item in self.items.items()
                if item["checked"] and not item["ready"] and item["plan"] is not None
                and (item.get("write_result") or {}).get("status") == "failed"]

    def _write_targets(self, selected):
        replace = self.existing.get() == "替换已有书签"
        return [(iid, item) for iid, item in selected if replace or not item["plan"].existing]

    def _manifest_selected(self, _event=None):
        selection = self.manifest_tree.selection()
        item = self.items.get(selection[0]) if selection else None
        if not item:
            self.manifest_reason.set("选择文件可查看处理原因。")
            return
        result = item.get("write_result") or {}
        reason = item.get("error") or result.get("error") or item["state"]
        if item["ready"] and item["plan"] and not item.get("error") and not result:
            if not item["checked"]:
                reason = "这本 PDF 未勾选，本次写入会保留原书签。"
            elif item["plan"].existing and self.existing.get() != "替换已有书签":
                reason = "已有书签，当前写入策略会跳过这本 PDF。"
            else:
                reason = "按当前勾选和写入设置，将使用预览中的目录。"
        full = self._manifest_hidden or selection[0] in self._queue_labels or len(item["pdf_path"].name) > 28
        self.manifest_reason.set(f"{item['pdf_path']}\n{reason}" if full else str(reason))

    def _locate_manifest_file(self, event=None):
        row = self.manifest_tree.identify_row(event.y) if event and event.type == tk.EventType.ButtonPress else None
        selected = self.manifest_tree.selection()
        iid = row or (selected[0] if selected else None)
        if self.busy or iid not in self.items:
            return "break"
        self.manifest_tree.selection_set(iid)
        self._manifest_selected()
        if not self._file_matches_filter(self.items[iid], *self._file_filter_values()):
            self._clear_file_filters()
        self._set_queue_visible(True)
        self.file_tree.selection_set(iid)
        self.file_tree.focus(iid)
        self.file_tree.see(iid)
        self._selected_file()
        self.file_tree.focus_set()
        self.status.set(self.items[iid]["pdf_path"].name + " · " + self.manifest_reason.get())
        return "break"

    def _show_filtered_targets(self, _event=None):
        if self._file_filter_after is not None:
            self._filter_file_items()
        if self._hidden_target_count:
            self._manifest_hidden = True
            self.view_tabs.select(self.manifest_page)
            self._refresh_manifest()
            self.manifest_tree.focus_set()
        return "break"

    def _toggle_manifest_scope(self):
        self._manifest_hidden = not self._manifest_hidden
        self._refresh_manifest()

    def _refresh_manifest(self, _event=None, *, scope=None):
        if self.view_tabs.select() != str(self.manifest_page):
            self._manifest_hidden = False
            return
        if scope is None:
            selected = self._checked_items()
            scope = selected, self._write_targets(selected), set(self.file_tree.get_children())
        selected, writable, visible = scope
        checked, targets = dict(selected), dict(writable)
        outside = targets.keys() - visible
        if outside:
            self.manifest_scope.configure(text="全部清单" if self._manifest_hidden else f"筛选外将写入 {len(outside)} 本")
            if not self.manifest_scope.winfo_manager():
                self.manifest_scope.pack(side="right")
        else:
            self.manifest_scope.pack_forget()
            self._manifest_hidden = False
        summary = (f"筛选外将写入 {len(outside)} 本 · 仅查看，不改变勾选" if self._manifest_hidden else
                   f"将写入 {len(targets)} 本　·　按策略跳过 {len(checked)-len(targets)} 本　·　共 {len(self.items)} 本")
        self.manifest_caption.set(summary)
        rows = {}
        for iid, item in self.items.items():
            if self._manifest_hidden and iid not in outside:
                continue
            plan = item["plan"]
            if iid in targets:
                effect = "替换书签" if plan.existing else "添加书签"
            elif iid in checked:
                effect = "跳过已有书签"
            elif item["error"] or not item["ready"]:
                effect = item["state"]
            else:
                effect = "未勾选"
            rows[iid] = (self._queue_name(iid), effect, len(plan.existing) if plan else "—",
                         len(plan.rows) if iid in targets else "—")
        tree = self.manifest_tree
        sync_rows(tree, self._manifest_rows, rows)
        if _event is not None or rows.keys() != self._manifest_rows.keys():
            self._schedule_queue_fit()
        self._manifest_rows = rows
        if rows and self._manifest_hidden and not tree.selection():
            first = next(iter(rows))
            tree.selection_set(first)
            tree.focus(first)
            tree.see(first)
        self._manifest_selected()

    def _update_write_button(self):
        selected = sum(iid in self.items for iid in self.file_tree.selection())
        checked = sum(item['checked'] for item in self.items.values())
        visible = set(self.file_tree.get_children())
        hidden = sum(item["checked"] for iid, item in self.items.items() if iid not in visible)
        eligible = self._checked_items()
        targets = self._write_targets(eligible)
        writable = len(targets)
        self._hidden_target_count = sum(iid not in visible for iid, _ in targets)
        skipped = len(eligible) - writable
        counts = [f"可写入 {writable} 本"]
        if skipped:
            counts.append(f"已有书签，跳过 {skipped} 本")
        if checked > len(eligible):
            counts.append(f"待预览 {checked - len(eligible)} 本")
        if self._hidden_target_count:
            counts.append(f"其中筛选隐藏 {self._hidden_target_count} 本 ›")
        self.selection_label.configure(takefocus=bool(self._hidden_target_count),
                                       cursor="hand2" if self._hidden_target_count else "")
        self.selection_status.set(f"选中 {selected} 本 · 勾选写入 {checked} 本" +
                                  (f"（筛选隐藏 {hidden} 本）" if hidden else ""))
        self.write_impact.set(" · ".join(counts))
        self._selection_tip.text = self.selection_status.get() + (
            "。点击查看筛选外将写入的书。" if self._hidden_target_count else "")
        retry_count = 0 if eligible else len(self._retry_files())
        ready = bool(eligible or retry_count) and not self.busy
        label = (f"重新预览失败项（{retry_count}）" if retry_count else
                 "查看跳过原因" if eligible and not writable else
                 "勾选项须先预览" if checked and not writable else f"写入已勾选的 {writable} 本")
        self.write_button.configure(state="normal" if ready else "disabled",
                                    text=label, width=18,
                                    style="Accent.TButton" if ready else "Secondary.TButton")
        self.preview_button.configure(style="Secondary.TButton" if ready else "Accent.TButton")
        self._refresh_manifest(scope=(eligible, targets, visible))
        self._refresh_empty_states()

    def _set_busy(self, busy):
        self.busy = busy
        for widget in self.inputs:
            widget.configure(state="disabled" if busy else "normal")
        self.policy.configure(state="disabled" if busy else "readonly")
        self._backup_state()
        self.preview_button.configure(state="disabled" if busy else "normal")
        self._update_write_button()

    def _preview(self, *, retry=()):
        if self.busy:
            return
        if (self.editor is not None and not getattr(self.editor, "closed", False)
                and getattr(self.editor, "busy", False)):
            self.status.set("目录工作台正在处理，请完成后再预览 PDF。")
            return
        mode = self.mode.get()
        if (mode == "single" and not self.pdf.get().strip()) or (mode == "batch" and not self.folder.get().strip()):
            messagebox.showerror("缺少输入", "请选择 PDF 或文件夹。", parent=self.root)
            return
        if mode == "single":
            self._register_single_input(explicit_toc=True)
        self._preview_generation = self.book_workspace.removal_generation
        self._retry_ids = tuple(iid for iid, _, _ in retry)
        snapshot = {"library_generation": self._preview_generation, "retry": retry,
                    "mode": mode, "pdf": self.pdf.get().strip(), "toc": self.toc.get().strip(),
                    "folder": self.folder.get().strip(), "paths": list(self.drop_paths),
                    "overrides": dict(self.toc_overrides), "recursive": self.recursive.get(),
                    "backup_dir": self.backup_dir.get().strip() if self.backup.get() else "",
                    "replace": self.existing.get() == "替换已有书签",
                    "delete_toc": self.delete_toc.get(),
                    "removed": set(self._removed_files),
                    "checked": {self._key(item["pdf_path"]): item["checked"] for item in self.items.values()}}
        self.plans = []
        self._set_busy(True)
        self._clear_bookmarks()
        if retry:
            if self.file_filter.get() == "写入失败":
                self.file_filter.set("全部")
            self.status.set(f"只重新预览上次失败的 {len(retry)} 本，写入前仍需确认。")
        else:
            self._replace_items([])
            self.status.set("正在校验目录；PDF 不会被修改…")
        self._append("\n开始预览（只读）")
        self.executor.submit(self._preview_worker, snapshot)

    def _preview_sources(self, snapshot):
        # Retrying must keep the exact file pairs and row IDs, even if a folder changed.
        if snapshot.get("retry"):
            return snapshot["retry"]
        excluded = [snapshot["backup_dir"]] if snapshot["backup_dir"] else []
        if snapshot["mode"] == "single":
            pairs = [(Path(snapshot["pdf"]), Path(snapshot["toc"]) if snapshot["toc"] else None)]
        elif snapshot["mode"] == "batch":
            pairs = discover_pairs(snapshot["folder"], snapshot["recursive"], exclude_dirs=excluded)
        else:
            paired = {}
            for path in snapshot["paths"]:
                if path.is_dir():
                    for pdf, toc in discover_pairs(path, snapshot["recursive"], exclude_dirs=excluded):
                        paired[self._key(pdf)] = (pdf, toc)
            for pdf, toc in dropped_pairs(snapshot["paths"]):
                if toc is not None or self._key(pdf) not in paired:
                    paired[self._key(pdf)] = (pdf, toc)
            pairs = [(pdf, snapshot["overrides"].get(key, toc)) for key, (pdf, toc) in paired.items()]
        pairs = [(pdf, toc) for pdf, toc in pairs if self._key(pdf) not in snapshot.get("removed", ())]
        if snapshot["mode"] == "batch" or any(path.is_dir() for path in snapshot["paths"]):
            self.events.put(("library_discovered", ([(pdf, None) for pdf, _ in pairs], snapshot["library_generation"])))
        return [(f"file_{index}", pdf, toc) for index, (pdf, toc) in enumerate(pairs)]

    def _preview_worker(self, snapshot):
        errors = []
        try:
            pairs = self._preview_sources(snapshot)
            for iid, pdf, toc in pairs:
                record = self._record(pdf, toc, snapshot["checked"].get(self._key(pdf), True))
                if toc is None:
                    record["preview_result"] = {"status": "缺少目录 JSON", "error": "尚未匹配目录 JSON，未执行 PDF 预览。"}
                    self.events.put(("preview_item", (iid, record)))
                    self.events.put(("log", f"缺少目录 JSON，跳过：{pdf}"))
                    continue
                record["state"] = "正在预览"
                self.events.put(("preview_item", (iid, dict(record))))
                try:
                    signature = toc_file_signature(toc) if snapshot["delete_toc"] else None
                    plan = inspect_pdf(pdf, toc)
                    if signature is not None and signature == toc_file_signature(toc):
                        record["toc_signature"] = signature
                    record.update(plan=plan, ready=True, state="已有书签，默认跳过" if plan.existing and not snapshot["replace"] else "已预览")
                    record["preview_result"] = {"status": record["state"], "page_count": plan.page_count,
                                                 "existing_count": len(plan.existing), "planned_count": len(plan.rows)}
                    self.events.put(("log", f"{pdf}\n  共 {plan.page_count} 页，已有 {len(plan.existing)} 条书签，拟写入 {len(plan.rows)} 条。"))
                except Exception as error:
                    record.update(checked=False, error=str(error), state="预览失败")
                    record["preview_result"] = {"status": "预览失败", "error": str(error)}
                    errors.append(f"{pdf}：{error}")
                    self.events.put(("log", errors[-1]))
                self.events.put(("preview_item", (iid, record)))
            if not pairs:
                self.events.put(("log", "未找到 PDF；可添加 PDF 或检查文件夹。"))
        except Exception as error:
            errors.append(str(error))
            self.events.put(("log", f"预览失败：{error}"))
        self.events.put(("preview_done", errors))

    def _clear_bookmarks(self):
        self._bookmark_point = None
        self._bookmark_list_item = None
        self._render_token += 1
        self._cancel_preview_render()
        self._preview_target = self._preview_position = None
        self._preview_key = None
        self._wheel.remainder = 0
        self.preview_heading.set("原页预览")
        self._preview_heading_tip.text = "选择书签查看对应原页。"
        self.bookmark_tree.delete(*self.bookmark_tree.get_children())
        self.bookmark_rows = {}
        self.image_canvas.delete("all")
        self._render_photo = self._displayed_page = None
        self.page_status.set("只读预览")
        self._page_status_tip.text = self.page_status.get()
        self._refresh_empty_states()

    def _fit_current_book(self, _event=None):
        label = self.current_book_label
        name = self.current_book.get()
        width = label.winfo_width()
        if width > 1:
            font = tkfont.nametofont(ttk.Style(label).lookup("Document.TLabel", "font"), root=self.root)
            iid = self._focused_file()
            hint = self._queue_captions.get(iid, ("", ""))[1]
            name = fit_write_name(self._queue_labels.get(iid, name), font, width - 4, hint)
        if label.cget("text") != name:
            label.configure(text=name)

    def _selected_file(self, _event=None):
        self._update_write_button()
        if self.busy:
            return
        iid = self._focused_file()
        if iid is None:
            self.current_book.set("尚未选择 PDF")
            self.current_file_summary.set("选择查看与勾选写入相互独立。")
            self._current_file_tip.text = "选择 PDF 后可复制完整路径或打开所在文件夹。"
            self._current_book_tip.text = self._current_file_tip.text
            self._fit_current_book()
            return
        item = self.items[iid]
        self.file_detail.set(f"{item['pdf_path']}\n目录：{item['toc_path'] or '未匹配'}\n{item['error'] or item['state']}")
        self.current_book.set(item['pdf_path'].name)
        self.current_file_summary.set(item['error'] or item['state'])
        self._current_file_tip.text = self.file_detail.get()
        self._current_book_tip.text = self.file_detail.get()
        self._fit_current_book()
        if self._bookmark_list_item is not None:
            previous_iid, previous_plan = self._bookmark_list_item
            if iid == previous_iid and item["plan"] is previous_plan:
                return
        self._clear_bookmarks()
        self._bookmark_list_item = (iid, item["plan"])
        if item["plan"] is None:
            return
        parents = {}
        for index, bookmark in enumerate(item["plan"].preview):
            level, iid = bookmark["level"], f"bookmark_{index}"
            self.bookmark_tree.insert(parents.get(level - 1, ""), "end", iid=iid, text=bookmark["title"], open=True,
                                      values=(bookmark["printed_page"] if bookmark["printed_page"] is not None else "直接", bookmark["pdf_page"]),
                                      tags=("outline_heading",) if level == 1 else ())
            parents[level] = iid
            self.bookmark_rows[iid] = {**bookmark, "pdf_path": item["plan"].pdf_path}
        self._refresh_empty_states()

    def _selected_bookmark(self, _event=None):
        selection = self.bookmark_tree.selection()
        if self.busy or not selection or selection[0] not in self.bookmark_rows:
            return
        bookmark = self.bookmark_rows[selection[0]]
        target = bookmark["pdf_path"], bookmark["pdf_page"]
        point = bookmark.get("target_point")
        moved = point != self._bookmark_point
        self._bookmark_point = point
        self.preview_heading.set(f"原页预览 · {bookmark['title']}")
        self._preview_heading_tip.text = f"{bookmark['title']}\nPDF 第 {bookmark['pdf_page']} 页"
        if target == self._preview_target and self._preview_key is not None:
            key = self._preview_request_key(target[0])
            if key == self._preview_key or (self._render_after is not None and key and key[0] == self._preview_key[0]):
                if moved and self._displayed_page == target[1]:
                    self._show_bookmark_point(reveal=True)
                return
        self.image_canvas.delete("all")
        self._render_photo = self._displayed_page = None
        self._preview_target = target
        self._wheel.remainder = 0
        self._refresh_empty_states()
        self._preview_position = None
        self.image_canvas.xview_moveto(0)
        self.image_canvas.yview_moveto(0)
        self._schedule_preview_render()

    def _show_bookmark_point(self, reveal=False):
        self.image_canvas.delete("bookmark_point")
        if self._bookmark_point is None or self._render_photo is None:
            return
        from bookmark_destinations import draw_point
        canvas = self.image_canvas
        width, height = self._render_photo.width(), self._render_photo.height()
        draw_point(canvas, width, height, self._bookmark_point, origin=8, tag="bookmark_point")
        if reveal:
            x, y = self._bookmark_point
            canvas.xview_moveto(max(0, x - canvas.winfo_width() / (3 * width)))
            canvas.yview_moveto(max(0, y - canvas.winfo_height() / (4 * height)))

    def _cancel_preview_render(self):
        if self._render_after is not None:
            self.root.after_cancel(self._render_after)
            self._render_after = None
        if self._render_future is not None:
            self._render_future.cancel()

    def _preview_request_key(self, pdf):
        try:
            identity = pdf_identity(pdf)
        except OSError:
            return None
        return identity, max(300, min(800, self.image_canvas.winfo_width() - 16)), self._preview_scale

    def _schedule_preview_render(self, delay=0):
        self._render_token += 1
        self._cancel_preview_render()
        if delay:
            self._render_after = self.root.after(delay, self._submit_preview_render)
        else:
            self._submit_preview_render()

    def _submit_preview_render(self):
        self._render_after = None
        if self.closed or self.busy or self._preview_target is None:
            return
        pdf, page = self._preview_target
        self._preview_key = self._preview_request_key(pdf)
        self.page_status.set(f"第 {page} 页 · 加载中")
        self._page_status_tip.text = self.page_status.get()
        width = self._preview_key[1] if self._preview_key else max(300, min(800, self.image_canvas.winfo_width() - 16))
        self._render_future = self.executor.submit(
            self._render_worker, self._render_token, pdf, page, width, self._preview_scale)

    def _zoom_preview(self, factor=1.0, reset=False, *, point=None):
        if self.closed or self.busy or self._preview_target is None:
            return "break"
        scale = 1.0 if reset else max(.5, min(3.0, self._preview_scale * factor))
        if abs(scale - self._preview_scale) < .001:
            return "break"
        self._preview_scale = scale
        self.preview_zoom.set(f"{scale:.0%}")
        self._preview_position = preview_anchor(self.image_canvas, self._render_photo, point, origin=8)
        self._schedule_preview_render(delay=80)
        return "break"

    def _preview_wheel(self, event):
        if self.closed or self.busy:
            return "break"
        return self._wheel.handle(event, self.image_canvas, self._zoom_preview)

    def _render_worker(self, token, pdf, page, width, scale=1.0):
        if token != self._render_token or self.closed:
            return
        try:
            identity = pdf_identity(pdf)
            max_width, max_height, max_scale = round(width * scale), round(1000 * scale), min(6.0, 2.0 * scale)
            key = (identity, page, max_width, max_height, max_scale, None)
            png = self.session_cache.get("preview", key, document=identity)
            if png is None:
                png = render_page(pdf, page, max_width=max_width, max_height=max_height, max_scale=max_scale)
                if not self.closed and token == self._render_token and pdf_identity(pdf) == identity:
                    self.session_cache.put("preview", key, png, document=identity)
            if pdf_identity(pdf) != identity:
                raise ValueError("PDF 在预览期间发生变化，请重新选择目标页。")
            error = None
        except Exception as exc:
            png, error = None, str(exc)
        if self.closed:
            self.session_cache.clear()
            return
        if token == self._render_token:
            self.events.put(("render_done", (token, pdf, page, png, error)))

    def _batch_options(self):
        prefs = self._write_defaults()
        options = dict(backup=prefs["backup"], clear_jasminum_cache=prefs["clear_cache"],
                       backup_dir=(self.backup_dir.get().strip() or None) if prefs["backup"] else None)
        if self.recognition_profile.bookmark_style != "preserve":
            options["bookmark_style"] = self.recognition_profile.bookmark_style
        return prefs["existing"], options, self.delete_toc.get()

    def _write(self):
        if self.busy:
            return
        if (self.editor is not None and not getattr(self.editor, "closed", False)
                and getattr(self.editor, "busy", False)):
            self.status.set("目录工作台正在处理，请完成后再写入 PDF。")
            return
        if self._file_filter_after is not None:
            self._filter_file_items()
        selected = self._checked_items()
        if not selected:
            failed = self._retry_files()
            if failed:
                self._preview(retry=failed)
            return
        existing, options, delete_toc = self._batch_options()
        targets = self._write_targets(selected)
        if not targets:
            self.status.set(f"勾选的 {len(selected)} 本均已有书签，已按设置跳过。如需替换，请调整写入设置。")
            return
        signatures = {iid: item["toc_signature"] for iid, item in selected}
        backup_note = f"备份：{options['backup_dir'] or '各 PDF 旁的 _backup'}" if options["backup"] else "本次不创建原 PDF 备份。"
        prompt = (f"将原地写入 {len(targets)} 个勾选的 PDF，按策略跳过 {len(selected) - len(targets)} 个。\n"
                  f"替换已有书签 {sum(bool(item['plan'].existing) for _, item in targets)} 个。\n{backup_note}\n"
                  f"成功后清除同目录茉莉花缓存：{'是' if options['clear_jasminum_cache'] else '否'}。\n"
                  f"成功后删除本次使用的目录 JSON：{'是' if delete_toc else '否'}。\n\n"
                  "请先关闭 PDF 阅读窗口；清除缓存时请完全退出 Zotero。\n确认按刚才的预览写入？")
        visible = set(self.file_tree.get_children())
        hidden = sum(iid not in visible for iid, _item in selected)
        if hidden:
            outside = [iid for iid, _ in targets if iid not in visible]
            if any(iid not in self._queue_captions for iid in outside):
                self._name_queue_copies()
            names = "、".join(self._queue_captions[iid][0] for iid in outside[:3])
            where = f"将写入的文件中，可见 {len(targets)-len(outside)} 本，筛选外 {len(outside)} 本。"
            if names:
                where += "\n" + names + (" 等，详见写入清单。" if len(outside) > 3 else "")
            prompt = f"本次勾选包含 {hidden} 本被筛选隐藏的 PDF。\n{where}\n" + prompt
        label_count = sum(item["plan"].page_labels is not None for _, item in targets)
        if label_count:
            prompt = f"其中 {label_count} 本将按目录 JSON 设置阅读器页标。\n" + prompt
        plans = [(iid, item["plan"]) for iid, item in selected]
        if "bookmark_style" in options:
            from recognition_settings import STYLES, label_for
            prompt = f"书签样式 · {label_for(STYLES, options['bookmark_style'])}\n" + prompt
        if not messagebox.askyesno("确认写入勾选的 PDF", prompt, parent=self.root):
            return
        if self.closed or self.busy:
            return
        current = self._checked_items()
        if self._batch_options() != (existing, options, delete_toc) or len(current) != len(plans) or any(
                iid != current_iid or plan is not item["plan"] or item["pdf_path"].absolute() != plan.pdf_path
                or item["toc_path"] is None or item["toc_path"].absolute() != plan.toc_path
                or signatures[iid] != item["toc_signature"]
                for (iid, plan), (current_iid, item) in zip(plans, current)):
            self.status.set("确认期间文件、勾选或写入设置已改变，请重新检查并预览。")
            return
        self._render_token += 1
        self._cancel_preview_render()
        self._preview_key = None
        self._set_busy(True)
        self.status.set("正在校验并原地写入勾选的 PDF…")
        self._write_book_ids = {iid: self.book_workspace.book_id(plan.pdf_path) for iid, plan in plans}
        from editor_session import DraftStore
        store = DraftStore(settings_path(self.settings_path).parent / "editor_drafts")
        self.executor.submit(self._write_worker, plans, existing, options, delete_toc, signatures, store)

    def _write_worker(self, plans, existing, options, delete_toc=False, signatures=None, draft_store=None):
        written = skipped = 0
        errors, warnings = [], []
        outcomes, states, details = {}, {}, {}
        for iid, plan in plans:
            self.events.put(("write_item", (iid, "正在写入")))
            self.events.put(("write_result", (iid, {"status": "running"})))
            try:
                result = self.write_workspace_plan(plan, dict(options, existing=existing), draft_store)
                outcomes[iid] = result["status"]
                details[iid] = dict(result, toc_cleanup={"status": "pending" if delete_toc else "not_requested", "path": str(plan.toc_path)})
                self.events.put(("write_result", (iid, dict(details[iid]))))
                state = "已写入" if result["status"] == "written" else "已有书签，已跳过"
                written += result["status"] == "written"
                skipped += result["status"] != "written"
                self.events.put(("log", f"{plan.pdf_path}\n  {result['message']}"))
                if result.get("backup"):
                    self.events.put(("log", f"  备份：{result['backup']}"))
                if result.get("cache_status") == "deleted":
                    self.events.put(("log", f"  已删除茉莉花缓存：{result['cache_path']}"))
                if result.get("warnings"):
                    state += "，有提示"
                    warnings.extend(result["warnings"])
                    self.events.put(("log", "\n".join(result["warnings"])))
                states[iid] = state
                self.events.put(("write_item", (iid, state)))
            except Exception as error:
                details[iid] = {"status": "failed", "error": str(error)}
                errors.append(f"{plan.pdf_path}：{error}")
                self.events.put(("log", errors[-1]))
                self.events.put(("write_item", (iid, "写入失败")))
                self.events.put(("write_result", (iid, dict(details[iid]))))
        if delete_toc:
            # Keep a shared JSON until every selected PDF using it has succeeded.
            groups = {}
            for iid, plan in plans:
                key = os.path.normcase(os.path.normpath(str(plan.toc_path)))
                groups.setdefault(key, []).append((iid, plan))
            for group in groups.values():
                toc = group[0][1].toc_path
                if not all(outcomes.get(iid) == "written" for iid, _ in group):
                    result = {"status": "retained"}
                    self.events.put(("log", f"目录 JSON 保留（使用它的 PDF 有跳过或写入失败）：{toc}"))
                else:
                    expected = (signatures or {}).get(group[0][0])
                    if any((signatures or {}).get(iid) != expected for iid, _ in group):
                        expected = None
                    result = delete_written_toc(toc, expected, [plan.pdf_path for _, plan in plans])
                    if result.get("warning"):
                        warnings.append(result["warning"])
                        self.events.put(("log", result["warning"]))
                    else:
                        self.events.put(("log", f"已删除目录 JSON：{toc}"))
                for iid, _ in group:
                    if iid in details:
                        details[iid]["toc_cleanup"] = dict(result, path=str(toc))
                        self.events.put(("write_result", (iid, dict(details[iid]))))
                    if outcomes.get(iid) == "written":
                        state = states[iid] + ("，目录 JSON 已删除" if result["status"] == "deleted" else "，目录 JSON 保留")
                        self.events.put(("write_item", (iid, state)))
        self.events.put(("write_done", (written, skipped, errors, warnings)))

    def _poll(self):
        if self.closed:
            return
        try:
            while True:
                kind, payload = self.events.get_nowait()
                if kind == "log":
                    self._append(payload)
                elif kind == "library_discovered":
                    self.book_workspace.register_discovered(*payload)
                elif kind == "preview_item":
                    self._put_item(*payload)
                elif kind == "preview_done":
                    self._name_queue_copies()
                    refreshed = (self.items[iid] for iid in self._retry_ids) if self._retry_ids else self.items.values()
                    self.book_workspace.previewed(refreshed, self._preview_generation)
                    self._retry_ids = ()
                    self.plans = [item["plan"] for item in self.items.values() if item["ready"]]
                    self._set_busy(False)
                    self.status.set(f"已预览 {len(self.plans)} 本；失败 {len(payload)} 本。")
                    self._filter_file_items()
                    if self.file_tree.get_children():
                        self.file_tree.selection_set(self.file_tree.get_children()[0])
                        self._selected_file()
                        if len(self.items) == 1 and self.mode.get() == "single":
                            item = next(iter(self.items.values()))
                            if item["ready"] and item["pdf_path"] != self._solo_book:
                                self._solo_book = item["pdf_path"]
                                self.queue_toggle.grid()
                                self._set_queue_visible(False)
                    if payload:
                        messagebox.showerror("部分文件无法预览", "\n".join(payload[:3]) + "\n详情见处理记录。", parent=self.root)
                elif kind == "render_done":
                    token, pdf, page, png, error = payload
                    if token != self._render_token:
                        continue
                    if error:
                        self._preview_key = None
                        self.page_status.set("预览失败")
                        self._page_status_tip.text = f"{pdf}\n无法显示目标页：{error}"
                        self._append(f"页面预览失败 {pdf}：{error}")
                    else:
                        self.image_canvas.delete("all")
                        self._render_photo = preview_photo(self.root, png)
                        self.image_canvas.create_image(8, 8, image=self._render_photo, anchor="nw")
                        self.image_canvas.configure(scrollregion=self.image_canvas.bbox("all"))
                        self._show_bookmark_point(reveal=self._preview_position is None)
                        if self._preview_position is not None:
                            restore_preview_anchor(self.image_canvas, self._render_photo, self._preview_position)
                            self._preview_position = None
                        self._displayed_page = page
                        self.page_status.set(f"第 {page} 页 · 只读")
                        self._page_status_tip.text = f"{pdf}\n{self.page_status.get()}"
                elif kind == "write_item":
                    iid, state = payload
                    self.items[iid]["state"] = state
                    self._paint_item(iid)
                elif kind == "write_result":
                    iid, result = payload
                    if iid in self.items:
                        self.items[iid]["write_result"] = result
                        pdf = self.items[iid]["pdf_path"]
                        outcome = result.get("status")
                        if result.get("pdf_revisions") and self.editor is not None:
                            self.editor.follow_written_pdf(pdf, result["pdf_revisions"])
                        labels = {"running": "写入中", "written": "已写入", "skipped": "已跳过", "failed": "写入失败"}
                        if outcome in labels and iid in self._write_book_ids:
                            self.book_workspace.mark(pdf, "writing", labels[outcome], active=outcome == "running",
                                                     book_id=self._write_book_ids[iid])
                        self._refresh_file_details(iid)
                        if self._file_filter_after is None:
                            self._file_filter_after = self.root.after_idle(self._filter_file_items)
                elif kind == "write_done":
                    written, skipped, errors, warnings = payload
                    self.plans = []
                    for iid, item in self.items.items():
                        item["ready"] = False
                        if errors and (item.get("write_result") or {}).get("status") in ("written", "skipped"):
                            item["checked"] = False
                            self._paint_item(iid)
                    self._set_busy(False)
                    tip = "可单独重新预览失败项。" if errors else "再次写入请预览。"
                    self.status.set(f"已写入 {written} 本；跳过 {skipped} 本；失败 {len(errors)} 本。{tip}")
                    if errors:
                        messagebox.showerror("部分文件写入失败", "\n".join(errors[:3]) + "\n详情见处理记录。", parent=self.root)
                    elif warnings:
                        title = "PDF 已写入，清理有提示" if self.delete_toc.get() else "PDF 已写入，缓存清理有提示"
                        if any(message.startswith(_DRAFT_WRITE_WARNING) for message in warnings):
                            title = "PDF 已写入，请查看草稿提示"
                        messagebox.showwarning(title, "\n".join(warnings[:3]), parent=self.root)
                    else:
                        self._append(f"处理完成：写入 {written} 本，跳过 {skipped} 本。在 Zotero 中重新打开原附件查看目录。")
        except queue.Empty:
            pass
        if not self.busy and self.pending_editor_saves:
            self._apply_editor_saves()
        self._poll_after = self.root.after(80, self._poll)

    def _save_settings(self):
        save_settings({**self._write_defaults(), "backup_dir": self.backup_dir.get().strip(),
                       "delete_toc": self.delete_toc.get(),
                       "recursive": self.recursive.get(),
                       "last_dir": self.last_dir, "topmost": self.topmost.get(),
                       "theme": self.theme.get(), "ui_scale": self.ui_scale.get(),
                       **{name: memory.snapshot() for name, memory in self._layout_memories.items()},
                       "geometry": self.root.geometry().split("+", 1)[0].split("-", 1)[0],
                       **self.editor_settings,
                       "focus_mode": self.focus_mode.get(),
                       "main_focus_mode": self.focus_mode.get(),
                       "editor_focus_mode": self.focus_mode.get()}, self.settings_path)

    def _show_updates(self):
        self.enable_updates().show()

    def enable_updates(self):
        if self.updates is None:
            from update_dialog import UpdateDialog
            self.updates = UpdateDialog(self)
            self.updates.start()
        return self.updates

    def update_block_reason(self):
        if self.book_workspace.running or self.book_workspace.pending:
            return "书籍工作区有后台任务，完成或取消后即可安装更新。"
        if self.busy or self.pending_editor_saves:
            return "请等待 PDF 写入、目录生成或保存任务完成后再安装更新。"
        dialog = getattr(self.editor, "window", self.editor)
        if dialog is not None and dialog.winfo_exists() and (
                not getattr(self.editor, "embedded", False) or self.editor.draft is not None or self.editor.busy):
            return "请先保存目录，再点「保存 JSON」旁的箭头，选择「结束本书校对」后安装更新。"
        if self._render_after is not None or (self._render_future is not None and not self._render_future.done()):
            return "请等待当前 PDF 页面预览完成后再安装更新。"
        return ""

    def _close(self):
        if self.busy:
            messagebox.showinfo("正在处理", "请等待当前处理结束后再关闭窗口。", parent=self.root)
            return
        dialog = getattr(self.editor, "window", self.editor)
        if dialog is not None and dialog.winfo_exists():
            if getattr(self.editor, "embedded", False):
                if self.editor.busy:
                    self.workspace_tabs.select(self.editor_page)
                    messagebox.showinfo("目录工作台正在处理", "请等待目录任务结束，或取消识别后再关闭程序。", parent=self.root)
                    return
                self._closing_app = True
                self.editor.close()
                if not self.editor.closed:
                    self._closing_app = False
                    self.workspace_tabs.select(self.editor_page)
                    return
            else:
                messagebox.showinfo("目录校对窗口仍打开", "请先保存或关闭目录校对窗口。", parent=dialog)
                dialog.lift()
                return
        try:
            self._save_settings()
        except OSError as error:
            messagebox.showwarning("设置未保存", f"无法保存设置：{error}\n本次文件处理结果不受影响。", parent=self.root)
        self.closed = True
        self.book_workspace.close()
        self.recognition_profile.session_key = ""
        self.recognition_settings.on_saved = self.recognition_settings.resume = None
        self.session_cache.clear()
        if self._file_details is not None and self._file_details.window.winfo_exists():
            self._file_details.close()
        if self._file_filter_after is not None:
            self.root.after_cancel(self._file_filter_after)
            self._file_filter_after = None
        if self._queue_fit_after is not None:
            self.root.after_cancel(self._queue_fit_after)
            self._queue_fit_after = None
        if self.updates is not None:
            self.updates.close()
        self._render_token += 1
        self._cancel_preview_render()
        self.root.after_cancel(self._poll_after)
        if self._resize_after is not None:
            self.root.after_cancel(self._resize_after)
            self._resize_after = None
        self.root.bindtags(tuple(tag for tag in self.root.bindtags() if tag != self._resize_tag))
        self.root.unbind_class(self._resize_tag, "<Configure>")
        self.root.deletecommand(self._resize_binding)
        if self._empty_after is not None:
            self.root.after_cancel(self._empty_after)
            self._empty_after = None
        for variable, callback in self._variable_traces:
            variable.trace_remove("write", callback)
        self._variable_traces.clear()
        for sequence, callback in self._shortcut_bindings:
            self.root.unbind(sequence, callback)
        self._shortcut_bindings.clear()
        self.shortcut_profile.close()
        if getattr(self.root, "_pdf_shortcut_profile", None) is self.shortcut_profile:
            delattr(self.root, "_pdf_shortcut_profile")
        self.titlebar_pin.close()
        for memory in self._layout_memories.values():
            memory.close()
        self.executor.shutdown(wait=False, cancel_futures=True)
        self.root.destroy()


def launch(initial_paths=None, settings_path=None, on_ready=None):
    root = TkinterDnD.Tk()
    window = BookmarkWindow(root, initial_paths, settings_path)
    window.enable_updates()
    root.update_idletasks()
    if on_ready is not None:
        on_ready(window)
    root.mainloop()
