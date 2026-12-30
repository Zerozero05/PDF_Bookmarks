"""Read-only PDF inspection and manual review before exporting directory JSON."""

from __future__ import annotations

from copy import deepcopy
import os
from pathlib import Path
import queue
import sqlite3
import threading
import time
import uuid
import tkinter as tk
from tkinter import filedialog, messagebox, ttk
from tkinter import font as tkfont

from tkinterdnd2 import COPY, DND_FILES, REFUSE_DROP

from bookmarks_core import BookmarkError
from gui_support import PreviewWheel, load_settings, preview_anchor, preview_photo, render_page, restore_preview_anchor
from session_cache import document_path, pdf_identity
from ui_layout import ColumnMemory, PaneMemory, menu_group, overflow_scrollbar, reading_title, visible_cells, wrap_controls
from ui_theme import (DetailTransition, LevelCue, ReviewProgressbar, add_tooltip, apply_app_icon,
                      intake_card, refresh_theme_widgets, workspace_header)
from editor_session import DraftStore, UndoHistory, restore_state, snapshot_state
from toc_generation import (DraftEntry, OutlineEntryError, _page_regions, apply_mapping, generate_toc,
                            load_draft, load_embedded_draft, save_toc, section_titles, suggest_toc_pages, to_toc)
from shortcut_keys import COMMANDS, ShortcutProfile
from recognition_settings import (LAYOUTS as COLUMN_MODES, NUMBERING as SECTION_STYLES, VIEWS,
                                  RecognitionPreferences, SettingsHost, label_for)


def optional_page(value, label):
    """An empty page remains unknown rather than being silently set to page 1."""
    value = str(value).strip()
    if not value:
        return None
    try:
        result = int(value)
    except ValueError:
        raise ValueError(f"{label}须为正整数，未知时留空。") from None
    if result < 1:
        raise ValueError(f"{label}须为正整数，未知时留空。")
    return result


def parse_segments(text):
    """Parse the three columns shown in the segment editor."""
    result = []
    for number, line in enumerate(text.splitlines(), 1):
        line = line.strip()
        if not line:
            continue
        pieces = line.replace("，", ",").split(",")
        if len(pieces) != 3:
            raise ValueError(f"第 {number} 行须填写：印刷起页,印刷止页,PDF起页。")
        start, end, pdf = (optional_page(value, f"第 {number} 行页码") for value in pieces)
        if None in (start, end, pdf):
            raise ValueError(f"第 {number} 行不能缺少页码。")
        if end < start:
            raise ValueError(f"第 {number} 行的印刷止页不能小于起页。")
        result.append({"printed_start": start, "printed_end": end, "pdf_start": pdf})
    if not result:
        raise ValueError("请至少填写一个页码区间。")
    ordered = sorted(result, key=lambda item: item["printed_start"])
    if any(a["printed_end"] >= b["printed_start"] for a, b in zip(ordered, ordered[1:])):
        raise ValueError("印刷页码区间不能重叠。")
    return {"segments": ordered}


def valid_target(entry, page_count):
    return type(entry.pdf_page) is int and 1 <= entry.pdf_page <= page_count


class TocEditor:
    def __init__(self, parent, executor, pdf_path=None, toc_path=None, on_saved=None, mode=None,
                 editor_settings=None, on_settings_changed=None, draft_dir=None, host=None,
                 on_closed=None, task_guard=None, theme_var=None, on_theme_changed=None,
                 topmost_var=None, focus_var=None, recognition_profile=None, open_settings=None, book_workspace=None,
                 output_host=None):
        self.parent, self.executor, self.on_saved = parent, executor, on_saved
        self.editor_settings = dict(editor_settings or {})
        self.on_settings_changed = on_settings_changed
        self.mode = mode or ("edit" if toc_path else "generate")
        self.embedded = host is not None
        self.on_closed, self.task_guard = on_closed, task_guard
        self.output_host = output_host
        self._write_sheet = None
        self._edit_fit_after = None
        self._edit_scroll_layout = None
        self._tree_fit_width = None
        self.theme_var, self.on_theme_changed = theme_var, on_theme_changed
        self.window = ttk.Frame(host) if self.embedded else tk.Toplevel(parent)
        self._show_json_location = tk.BooleanVar(self.window, value=False)
        if self.embedded:
            self.window.pack(fill="both", expand=True)
        else:
            apply_app_icon(self.window)
            self.window.title("目录工作台：生成与编辑 JSON")
            self.window.geometry(self.editor_settings.get("editor_geometry", "1240x900"))
            self.window.minsize(1000, 720)
        self._shared_topmost = topmost_var is not None
        self.topmost = topmost_var if self._shared_topmost else tk.BooleanVar(
            value=self.editor_settings.get("editor_topmost", bool(parent.attributes("-topmost"))))
        if not self.embedded:
            self.window.attributes("-topmost", self.topmost.get())
            self.window.protocol("WM_DELETE_WINDOW", self.close)
        self.events = queue.Queue()
        self.cancel = threading.Event()
        self.book_workspace = book_workspace
        self._own_workspace = book_workspace is None
        self._registered_pdf = self._registered_json = None
        self._book_id = -1
        self._displayed_review_state = None
        self._recognizing_book = None
        self.closed = self.busy = False
        self._active_action = None
        self._outline_request = None
        self._last_comparison = None
        self._pending_document_result = None
        self.draft = None
        self._loaded_json = self._pending_json = None
        self._operation = self._render_token = 0
        self._loading_fields = False
        self._editing_index = None
        self._edit_after = None
        self._import_after = None
        self._dirty_fields = False
        self._inline = self._drag = None
        self._photo = None
        self._preview_scale = 1.0
        self._preview_region = None
        self._auto_source_width = self.output_host is not None
        self._zoom_after = self._fit_after = None
        self._source_frame_width = None
        self._preview_center = None
        self._zoom_anchor = self._preview_key = None
        self._wheel = PreviewWheel()
        self._controls = []
        self.store = DraftStore(draft_dir) if draft_dir is not None else None
        self.history = UndoHistory(limit=80)
        self._replaying = False
        self._autosave_after = None
        self._draft_offer_after = None
        self._autosave_blocked = False
        self._saved_state = None
        self._draft_identity = None
        self._render_future = None
        self._render_idle = None
        self._render_context = None
        self._last_page_caption = None
        self._displayed_page = self._displayed_pdf = self._displayed_token = None
        self._pending_view_token = None
        self._page_visits = []
        self._visit_document = self._visit_request = None
        self._visit_index = -1
        self._reveal_target_point = False
        self._visible_indices = set()
        self._summary_counts = None
        self._review_reasons = {}
        self._issue_errors = set()
        self._visible_issue_errors = self._global_issue_errors = 0
        self._lane_return = None
        self._target_notice = None
        self._chapter_index = None
        self._lane_auto_source = False
        self._suggested_page = None
        self._repair_rows = {}
        self._issue_refresh_after = None
        self._search_after = None
        self._applied_filter = None
        self._entry_tokens = {}
        self._tree_rows = {}
        self._printed_entry_count = 0
        self._has_confidence = False
        self._tree_context = None
        self._browse_context = None
        self._filter_active = False
        self._manual_tokens = set()
        self._deleted_rows = set()
        self._field_widgets = {}
        self._review_windows = {}
        self.recognition_profile = recognition_profile or RecognitionPreferences(load_settings() | self.editor_settings)
        self._local_settings = None
        self._open_settings = open_settings or self._open_local_settings
        self._vision_drag_page = None
        self._candidate_anchor = self._candidate_target = self._comparison_row = None
        self._panel_restore = None
        self._source_photo = None
        self._source_token = 0
        self._source_future = None
        self._source_request = None
        self.recognition_timings = {}
        self.preview_timings = {}
        self.source_compare = tk.BooleanVar(value=False)
        from session_cache import WORKSPACE_CACHE_BYTES, SessionCache
        owner = self.window.winfo_toplevel()
        if not hasattr(owner, "_pdf_session_cache"):
            owner._pdf_session_cache = SessionCache(max_bytes=WORKSPACE_CACHE_BYTES)
        self.session_cache = owner._pdf_session_cache
        self.page_regions = {}
        self._region_drag = None
        self._preview_kind = "target"
        self.pdf = tk.StringVar(value=str(pdf_path or ""))
        self.json = tk.StringVar(value=str(toc_path or ""))
        self.start, self.end, self.offset = (tk.StringVar() for _ in range(3))
        self._book_rules_open = tk.BooleanVar(self.window, False)
        self.column_mode = tk.StringVar(value=label_for(COLUMN_MODES, self.recognition_profile.layout))
        self.section_style = tk.StringVar(value=label_for(SECTION_STYLES, self.recognition_profile.numbering))
        self._section_style_label = self.section_style.get()
        self._numbering_sources = {}
        self.status = tk.StringVar(value="先校对目录，再预览并确认写入书签。")
        self.summary = tk.StringVar(value="载入目录后开始校对")
        self.level = tk.StringVar(value="1")
        self.title, self.printed, self.target = (tk.StringVar() for _ in range(3))
        self.confirmed = tk.BooleanVar(value=False)
        self.confirm_multi_delete = tk.BooleanVar(value=self.recognition_profile.confirm_multi_delete)
        self.focus_mode = focus_var if focus_var is not None else tk.BooleanVar(
            value=self.editor_settings.get("focus_mode", self.editor_settings.get("editor_focus_mode", False)))
        self.book_name = tk.StringVar()
        self._source_expanded = bool(pdf_path or toc_path)
        self._browse_before_draft = False
        self._fields_open = False
        self.entry_note = tk.StringVar()
        self.preview_page = tk.StringVar()
        self.preview_zoom = tk.StringVar(value="100%")
        self.preview_status = tk.StringVar(value="只读预览 · 选择目录项查看目标页")
        self.search_text = tk.StringVar()
        self.filter_mode = tk.StringVar(value="全部")
        self.view_mode = tk.StringVar(value=label_for(VIEWS, self.recognition_profile.default_view))
        self.auto_save = tk.BooleanVar(value=self.store is not None and self.recognition_profile.auto_save)
        self._draft_idle_message = "草稿暂存到本机" if self.store else "草稿暂存未启用"
        self.draft_status = tk.StringVar(value=self._draft_idle_message)
        self.save_problem = tk.StringVar()
        self.advanced_open = tk.BooleanVar(value=False)
        self.region_tool = tk.StringVar(value="浏览")
        self.save_mode = tk.StringVar(value=self.editor_settings.get("toc_save_mode", "source"))
        self.save_dir = tk.StringVar(value=self.editor_settings.get("toc_save_dir", ""))
        self.save_location = tk.StringVar(value="保存位置：选择 PDF 后显示。")
        owner = self.window.winfo_toplevel()
        self.shortcut_profile = getattr(owner, "_pdf_shortcut_profile", None)
        self._owns_shortcut_profile = self.shortcut_profile is None
        if self._owns_shortcut_profile:
            self.shortcut_profile = ShortcutProfile(self.editor_settings.get("editor_shortcuts"),
                save=self._save_custom_shortcuts if on_settings_changed is not None else None)
            owner._pdf_shortcut_profile = self.shortcut_profile
        self._command_bindings = []
        self.work_parent = self.window
        if self._own_workspace:
            from book_dock import BookDock
            from book_workspace_ui import BookWorkspace
            from config_manager import settings_path
            root_dir = self.store.root_dir.parent if self.store else settings_path(self.recognition_profile.path).parent
            body = ttk.Frame(self.window)
            dock = BookDock(body)
            self.work_parent = dock.content = ttk.Frame(dock.host)
            body.bind("<Configure>", lambda _event: dock.layout())
            self.book_workspace = BookWorkspace(dock, root_dir / "books.sqlite3", self.recognition_profile,
                                                open_editor=lambda: self, open_settings=self._open_settings,
                                                report=self.status.set)
        if open_settings is None:
            self._local_settings = SettingsHost(self.work_parent, self.recognition_profile, self.recognition_defaults_changed)
        self._build()
        self._refresh_shortcuts()
        self.shortcut_profile.subscribe(self._refresh_shortcuts)
        self._pane_memory = PaneMemory(self.body, ratio=self.editor_settings.get("editor_pane_ratio", 0))
        self._column_memory = ColumnMemory(self.tree, widths=self.editor_settings.get("editor_column_widths", {}),
                                           fit_title=True)
        self.tree.bind("<Configure>", self._fit_directory_columns, add="+")
        self._apply_focus_mode(persist=False)
        refresh_theme_widgets(self.window)
        self._register_drop()
        self._variable_traces = []
        self._variable_traces.append((self.search_text, self.search_text.trace_add("write", self._queue_title_search)))
        self._variable_traces.append((self.focus_mode, self.focus_mode.trace_add(
            "write", lambda *_: self._apply_focus_mode(persist=False))))
        self._variable_traces.append((self.pdf, self.pdf.trace_add("write", self._update_book_name)))
        self._variable_traces.append((self.preview_page, self.preview_page.trace_add("write", self._update_page_forward)))
        self._update_book_name()
        for variable in (self.level, self.title, self.printed, self.target):
            self._variable_traces.append((variable, variable.trace_add("write", self._edit_changed)))
        for variable in (self.save_mode, self.save_dir):
            self._variable_traces.append((variable, variable.trace_add("write", self._save_setting_changed)))
        self._update_save_location()
        self._poll_after = self.window.after(80, self._poll)
        if pdf_path:
            if self._own_workspace:
                self._register_book(toc=toc_path)
            else:
                self._registered_pdf, self._registered_json = str(pdf_path), str(toc_path or "")
                self._book_id = self.book_workspace.book_id(pdf_path)
                self.book_workspace.set_current_book(self._book_id)
        if self.mode == "edit" and pdf_path and toc_path:
            self._import_after = self.window.after_idle(self._initial_import)
        elif pdf_path and not toc_path and mode is None:
            self._import_after = self.window.after_idle(self._open_pdf_source)

    def _initial_import(self):
        self._import_after = None
        if self._draft_offer_after is not None:
            self.window.after_cancel(self._draft_offer_after)
            self._offer_draft_restore()
        self.import_json()

    def _open_pdf_source(self, *, resume=False):
        self._import_after = None
        if self.closed or self.busy or self.draft is not None:
            return
        try:
            pdf = self._pdf_path()
            if not self.json.get().strip() and self.store and self.store.exists(pdf):
                if resume:
                    if self.restore_draft() and self._loaded_json:
                        self.json.set(str(self._loaded_json))
                    return
                self.status.set("本书有暂存草稿，可继续上次校对，或在「文件与识别」选择其他目录来源。")
                return
        except (ValueError, OSError) as error:
            self.status.set(str(error))
            return
        if self.json.get().strip():
            self.mode = "edit"
            self.source_tabs.select(1)
            self.import_json()
            return
        sidecar = self.book_workspace.catalog_path(pdf, self._book_id)
        if sidecar.is_file():
            self._read_outline(pdf, automatic=True, toc=sidecar)
        else:
            self.mode = "generate"
            self.source_tabs.select(0)
            self.status.set("PDF 已打开。可校对已有书签，或识别目录页。")
            self.open_pdf_bookmarks(automatic=True)

    def _cancel_outline_read(self):
        if self._outline_request is not None:
            self._outline_request.set()
            self._outline_request = None

    def _cancel_book_tasks(self):
        """Retire the previous book only after the user can safely leave it."""
        self._cancel_outline_read()
        for timer in (self._import_after, self._autosave_after, self._draft_offer_after):
            if timer is not None:
                self.window.after_cancel(timer)
        self._import_after = self._autosave_after = self._draft_offer_after = None

    def open_pdf_bookmarks(self, *, automatic=False):
        if self.closed or self.busy:
            return
        try:
            pdf = self._pdf_path()
            if automatic and (not self.recognition_profile.open_bookmarks or self.draft is not None
                              or self.store and self.store.exists(pdf)):
                return
        except (ValueError, OSError) as error:
            if not automatic:
                self._error(error)
            return
        self._read_outline(pdf, automatic=automatic)

    def _read_outline(self, pdf, *, automatic, toc=None):
        if self.task_guard and self.task_guard():
            return
        try:
            identity = pdf_identity(pdf)
        except (ValueError, OSError) as error:
            if automatic:
                self.status.set(str(error))
            else:
                self._error(error)
            return
        self._cancel_outline_read()
        request = self._outline_request = threading.Event()
        layout = COLUMN_MODES[self.column_mode.get()]
        auto_body = self.recognition_profile.auto_body
        quick = automatic and not toc and not (self.start.get().strip() or self.end.get().strip() or self.page_regions)
        self.status.set("正在读取关联的目录 JSON…" if toc else
                        "正在本机查找已有书签和文字目录…" if quick else "正在读取 PDF 已有书签…")

        def read():
            if request.is_set():
                return
            try:
                result = load_draft(pdf, toc, trust_imported=False) if toc else load_embedded_draft(pdf, cancel=request)
                if quick and result is None and not request.is_set():
                    starts = suggest_toc_pages(pdf, layout, request, first_heading=True)
                    if starts and not request.is_set():
                        result = generate_toc(pdf, toc_start=starts[0], cancel=request, column_mode=layout, quick_open=True)
                        result.method = "已从文字目录生成草稿"
                        result.notes = ["请核对目录是否完整。扫描页可在「文件与识别」重新识别。", *result.notes]
                    elif auto_body and not request.is_set():
                        import pymupdf
                        from outline_evidence import discover, scan
                        from toc_generation import Draft
                        with pymupdf.open(pdf) as doc:
                            rows, size, warnings = scan(doc, set(), request, lambda _: None)
                            entries = discover(rows, size)
                            if entries:
                                result = Draft(pdf, len(doc), entries, [], None, "正文标题候选",
                                               ["请检查标题和层级。", *warnings[:1]])
                if pdf_identity(pdf) != identity:
                    raise ValueError("读取期间 PDF 已变化，请重新打开。")
            except Exception as error:
                result = str(error)
            if not request.is_set():
                self.events.put(("document_outline", request, (pdf, identity, automatic, result, toc, layout if quick else None)))

        self.executor.submit(read)

    def _receive_outline(self, request, pdf, identity, automatic, result, toc, quick_layout=None):
        if request is not self._outline_request:
            return
        self._outline_request = None
        if self.closed or self.busy or self.task_guard and self.task_guard():
            return
        if not self.pdf.get().strip() or document_path(self.pdf.get()) != pdf:
            return
        if automatic and (self.draft is not None or self.json.get().strip()):
            return
        if quick_layout and (self.start.get().strip() or self.end.get().strip() or self.page_regions
                             or COLUMN_MODES[self.column_mode.get()] != quick_layout or self._browse_before_draft):
            self.status.set("已保留本书设置。可按当前范围识别目录。")
            return
        if isinstance(result, str):
            source = "关联的目录 JSON" if toc else "书签或文字目录" if quick_layout else "已有书签"
            self.status.set(f"无法读取{source}。{result}")
            return
        if result is None:
            self.status.set("未找到可直接载入的目录。可点「自动识别目录」处理扫描页，或导入 JSON。")
            return
        try:
            stored = self.store is not None and self.store.exists(pdf)
            if automatic and stored:
                self.status.set("本书已有暂存草稿，可继续上次校对。")
                return
            if not automatic:
                if not self._apply_auto(report=True):
                    return
                if (self.draft is not None or stored) and not messagebox.askyesno(
                        "校对 PDF 已有书签", "用 PDF 中的书签替换当前校对草稿？", parent=self.window):
                    self.status.set("已保留当前草稿。")
                    return
            if pdf_identity(pdf) != identity:
                raise ValueError("PDF 已变化，请重新打开。")
            if toc:
                self.json.set(str(toc))
                self.mode = "edit"
                self.source_tabs.select(1)
                self._register_book(toc=toc)
            self._install_document_draft(result, loaded_json=toc)
        except (OSError, ValueError) as error:
            self.status.set(str(error))

    def _button(self, parent, text, command, **kwargs):
        button = ttk.Button(parent, text=text, command=command, **kwargs)
        self._controls.append(button)
        return button

    def _menu_button(self, parent, text, hint):
        style = "Bar.Secondary.TMenubutton" if parent.cget("style") in ("Toolbar.TFrame", "BarInset.TFrame") else "Secondary.TMenubutton"
        button = ttk.Menubutton(parent, text=text, style=style)
        menu = tk.Menu(button, tearoff=False)
        button.configure(menu=menu)
        self._controls.append(button)
        add_tooltip(button, hint)
        return button, menu

    def _path_row(self, parent, row, label, variable, command):
        ttk.Label(parent, text=label).grid(row=row, column=0, sticky="w", padx=(0, 8), pady=3)
        entry = ttk.Entry(parent, textvariable=variable)
        entry.grid(row=row, column=1, sticky="ew", pady=3)
        if variable is self.pdf:
            entry.bind("<Return>", self._commit_pdf_input)
            entry.bind("<FocusOut>", self._commit_pdf_input)
        elif variable is self.json:
            save_input = lambda _event: self._register_book(toc=self.json.get() if variable is self.json else None)
            entry.bind("<Return>", save_input)
            entry.bind("<FocusOut>", save_input)
        self._controls.append(entry)
        self._button(parent, "浏览…", command).grid(row=row, column=2, padx=(8, 0), pady=3)

    def _commit_pdf_input(self, _event=None):
        value = self.pdf.get().strip()
        if self.closed or self.busy or not value or self._registered_pdf and document_path(value) == document_path(self._registered_pdf):
            return
        path = document_path(value)
        if path.suffix.lower() != ".pdf" or not path.is_file():
            return
        if self._registered_pdf:
            self.pdf.set(self._registered_pdf)
        self._handle_drop_paths([path])

    def _build(self):
        if not self.embedded:
            self.menu_bar = tk.Menu(self.window, tearoff=False)
            self.view_menu = tk.Menu(self.menu_bar, tearoff=False)
            self.view_menu.add_checkbutton(label="专注模式", variable=self.focus_mode,
                                           command=self._apply_focus_mode)
            self.view_menu.add_command(label="恢复本页默认布局", command=self.reset_layout)
            self.menu_bar.add_cascade(label="视图", menu=self.view_menu)
            self.help_menu = tk.Menu(self.menu_bar, tearoff=False)
            self.help_menu.add_command(label="操作说明与快捷键…", command=self._show_help, accelerator="F1")
            self.help_menu.add_command(label="快捷键表…", command=lambda: self._show_help(shortcuts=True))
            self.view_menu._pdf_command_menu = self.help_menu._pdf_command_menu = True
            self.menu_bar.add_cascade(label="帮助", menu=self.help_menu)
            self.window.configure(menu=self.menu_bar)
        unified = self.output_host is not None
        if unified:
            ttk.Separator(self.window).pack(fill="x")
            book_row = ttk.Frame(self.window, padding=(14, 6, 14, 6), style="Review.DocumentBar.TFrame")
            book_row.pack(fill="x")
            ttk.Separator(self.window).pack(fill="x")
            ttk.Frame(book_row, width=10, height=26, style="BookmarkSpine.TFrame").grid(
                row=0, column=0, rowspan=2, sticky="n", padx=(0, 8), pady=3)
        else:
            book_row = workspace_header(self.window, "目录校对", "Review")
        book_row.columnconfigure(1, weight=0)
        book_row.columnconfigure(2, weight=1)
        if self._own_workspace:
            toggle = ttk.Button(book_row, text="书籍工作区", command=self.book_workspace.toggle, style="Review.Disclosure.TButton")
            toggle.grid(row=0, column=1, padx=3)
            self.book_workspace.dock.focus_anchor = toggle
            self.book_workspace.visibility_changed = lambda opened: toggle.state(["selected"] if opened else ["!selected"])
        name_label = ttk.Label(book_row, textvariable=self.book_name, style="Review.DocumentName.TLabel", width=1)
        if unified:
            name_label.configure(style="Review.DocumentTitle.TLabel", font="PdfPaneTitle", takefocus=True)
        name_label.grid(row=0, column=2, sticky="ew")
        self._book_name_tip = add_tooltip(name_label, "")
        if unified:
            name_label.bind("<FocusIn>", lambda _: name_label.configure(style="FocusedBook.TLabel"), add="+")
            name_label.bind("<FocusOut>", lambda _: name_label.configure(style="Review.DocumentTitle.TLabel"), add="+")
        self.source_toggle = ttk.Button(book_row, text="文件与识别", style="Review.Disclosure.TButton",
                                        command=self._toggle_source)
        self.source_toggle.grid(row=0, column=3, rowspan=2 if unified else 1, padx=(6, 3))
        add_tooltip(self.source_toggle, "展开或收起文件来源、目录页范围和识别操作。")
        if not self.embedded or self._local_settings is not None:
            self.settings_button = self._button(book_row, "设置…", lambda: self._open_settings("service"),
                                               style="Review.TButton")
            self.settings_button.grid(row=0, column=4)
        if self._own_workspace:
            self.book_workspace.dock.parent.pack(fill="both", expand=True)
        outer = ttk.Frame(self.work_parent, padding=(10, 3 if unified else 6, 10, 4))
        outer.pack(fill="both", expand=True)
        self._welcome = ttk.Frame(outer)
        welcome_body, self._welcome_title = intake_card(self._welcome, "Review", "打开一本书，开始校对目录", .88)
        self._welcome_card = welcome_body
        self._recent_book = None
        if self.store and not self.pdf.get() and not self.json.get():
            recent = self.book_workspace.recent_draft()
            try:
                if recent and self.store.exists(recent[1]):
                    self._recent_book = recent
            except (ValueError, OSError):
                pass  # The normal file picker remains available if recovery storage is unavailable.
        self._welcome_note = ttk.Label(welcome_body, anchor="w", width=1, style="PaperDetail.TLabel")
        self._welcome_note.pack(fill="x", pady=(4, 14))
        self._welcome_tip = add_tooltip(self._welcome_note, "")
        welcome_actions = self._welcome_actions = ttk.Frame(welcome_body, style="Paper.TFrame")
        welcome_actions.pack(anchor="w")
        self._welcome_open = self._button(welcome_actions, "打开 PDF…", self._open_welcome_source, style="Accent.TButton")
        self._welcome_open.pack(side="left")
        self._resume_open = self._button(welcome_actions, "继续上次校对", self._resume_recent_draft, style="Accent.TButton")
        if self.output_host is not None:
            self._button(welcome_actions, "批量写入…", self.output_host.open_write_queue).pack(side="left", padx=(6, 0))
        else:
            ttk.Button(self._welcome, text="关闭工作台", command=self.close).place(relx=1, rely=1, anchor="se")
        source = ttk.Frame(outer)
        self._focus_source = source
        source.pack(fill="x")
        source.columnconfigure(1, weight=1)
        self._path_row(source, 0, "PDF", self.pdf, self._choose_pdf)
        path_button, self.path_menu = self._menu_button(source, "文件位置", "复制完整 PDF 路径或打开所在文件夹。")
        path_button.grid(row=0, column=5, padx=3)
        self.path_menu.configure(postcommand=self._update_path_menu)
        self.path_menu.add_command(label="复制完整 PDF 路径", command=self._copy_pdf_path)
        self.path_menu.add_command(label="打开所在文件夹", command=self._open_pdf_folder)
        if not self._shared_topmost:
            ttk.Checkbutton(source, text="置顶", variable=self.topmost, command=self._set_topmost).grid(row=0, column=3, padx=(8, 0))
        if self.theme_var is not None and not self.embedded:
            appearance = ttk.Menubutton(source, text="外观")
            appearance_menu = tk.Menu(appearance, tearoff=False)
            appearance.configure(menu=appearance_menu)
            appearance.grid(row=0, column=4, padx=(8, 0))
            for label, value in (("日间", "light"), ("夜间", "dark"), ("护眼", "eye_care")):
                appearance_menu.add_radiobutton(label=label, variable=self.theme_var, value=value,
                                                command=self.on_theme_changed)
        self.source_tabs = ttk.Notebook(outer)
        self.source_tabs.pack(fill="x", pady=4)
        actions = ttk.Frame(self.source_tabs, padding=6)
        imported = ttk.Frame(self.source_tabs, padding=6)
        imported.columnconfigure(1, weight=1)
        self.source_tabs.add(actions, text="从 PDF 生成")
        self.source_tabs.add(imported, text="编辑已有 JSON")
        self._path_row(imported, 0, "目录 JSON", self.json, self._choose_json)
        self._button(imported, "载入 JSON", self.import_json).grid(row=0, column=3, padx=(8, 0))
        self._button(imported, "粘贴目录文本…", self.paste_outline).grid(row=0, column=4, padx=(4, 0))
        page_range = ttk.Frame(actions)
        ttk.Label(page_range, text="目录 PDF 页").pack(side="left")
        for label, variable in (("起", self.start), ("止", self.end)):
            ttk.Label(page_range, text=label).pack(side="left", padx=(3, 2))
            entry = ttk.Entry(page_range, textvariable=variable, width=5)
            entry.pack(side="left")
            self._controls.append(entry)
        ttk.Label(page_range, text="留空自动寻找").pack(side="left", padx=5)
        existing = self._button(actions, "校对已有书签", self.open_pdf_bookmarks)
        source_actions = [existing, page_range, self._button(actions, "自动识别目录", self.generate),
                          self._button(actions, "AI 生成目录…", self._ai_generate)]
        if unified:
            self._controls.append(self.output_host.tool_finder)
        else:
            source_actions.append(self._button(actions, "目录工具…", self.open_outline_tools))
        source_actions.append(self._button(actions, "浏览原页…", self.focus_page))
        wrap_controls(actions, source_actions, padding=12)
        self.source_tabs.select(1 if self.mode == "edit" else 0)
        self.source_tabs.bind("<<NotebookTabChanged>>", self._source_tab_changed)
        feedback = ttk.Frame(outer)
        self._feedback = feedback
        feedback.pack(fill="x", pady=(0, 2))
        feedback.columnconfigure(0, weight=1)
        self.cancel_button = ttk.Button(book_row if unified else feedback, text="取消操作",
                                        command=self.cancel_operation, state="disabled")
        if unified:
            self.cancel_button.grid(row=0, column=5, rowspan=2, padx=(6, 0))
            # Tk keeps a grid's last requested height when its final child is
            # removed. Keep a one-pixel row so closing book rules gives it back.
            ttk.Frame(feedback, width=1, height=1).grid(row=0, column=0)
        else:
            self.cancel_button.grid(row=0, column=1, padx=(6, 0))
        self.cancel_button.grid_remove()

        def fit_wraplength(event):
            label = event.widget
            if label.winfo_viewable():
                width = label.winfo_width()
                if width > 1 and str(label.cget("wraplength")) != str(width):
                    label.configure(wraplength=width)

        if unified:
            status_label = ttk.Label(book_row, textvariable=self.status, width=1, anchor="w",
                                     style="Review.DocumentName.TLabel")
            status_label.grid(row=1, column=2, sticky="ew")
        else:
            status_label = ttk.Label(feedback, textvariable=self.status, width=1, anchor="w", style="Muted.TLabel")
            status_label.grid(row=0, column=0, sticky="ew")
        self._status_label = status_label
        self._status_tip = add_tooltip(status_label, self.status.get())
        status_label.bind("<Enter>", lambda _e: setattr(self._status_tip, "text", self.status.get()), add="+")
        rules = self._book_rules = ttk.Frame(feedback)
        rules.grid(row=0, column=2, sticky="e")
        ttk.Label(rules, text="目录栏数").grid(row=0, column=0, padx=(10, 4))
        self.column_mode_combo = ttk.Combobox(rules, textvariable=self.column_mode, values=list(COLUMN_MODES),
                                              state="readonly", width=5)
        self.column_mode_combo.grid(row=0, column=1)
        self.column_mode_combo.bind("<<ComboboxSelected>>", lambda _event: self._schedule_draft())
        add_tooltip(self.column_mode_combo, "从 PDF 识别目录时使用自动、单栏或双栏。更改后可重新识别。")
        ttk.Label(rules, text="标题编号").grid(row=0, column=2, padx=(10, 4))
        self.section_style_combo = ttk.Combobox(rules, textvariable=self.section_style, values=list(SECTION_STYLES),
                                                state="readonly", width=19)
        self.section_style_combo.grid(row=0, column=3)
        self.section_style_combo.bind("<<ComboboxSelected>>", self._section_style_changed)
        self._controls.extend((self.column_mode_combo, self.section_style_combo))
        add_tooltip(self.section_style_combo, "选择自动识别的节标题编号。导入的目录和手工修改的标题保留原样。")
        if not unified:
            ttk.Separator(outer).pack(fill="x", pady=(0, 5))

        body = ttk.Panedwindow(outer, orient="horizontal")
        self.body = body
        body.pack(fill="both", expand=True)
        plane = "Paper.TFrame" if unified else "TFrame"
        bar = "BarInset.TFrame" if unified else "Toolbar.TFrame"
        left = ttk.Frame(body, padding=(2, 0, 5, 0), style=plane)
        self._left_pane = left
        right = ttk.Frame(body, padding=(5, 0, 2, 0), style=plane)
        body.add(left, weight=4)
        body.add(right, weight=6)
        tools = ttk.Frame(left, padding=(6, 4), style=bar)
        self._editor_tools = tools
        tools.pack(fill="x", pady=(0, 5))
        tools.columnconfigure(0, weight=1)
        self.lane_button = self._button(tools, "筛查疑点", self._toggle_issue_lane,
                                        style="Bar.TButton", state="disabled")
        self.lane_button.grid(row=0, column=0, sticky="w", padx=(0, 6))
        add_tooltip(self.lane_button, "在目录中依次处理页码、层级、标题及疑似漏节，保留父章上下文。")
        self.next_pending_button = self._button(tools, "下一疑点", self._next_review_item,
                                                style="Bar.TButton", state="disabled")
        self.next_pending_button.grid(row=0, column=1, padx=2)
        self.issues_button = self._button(tools, "查看问题…", self.show_issues,
                                          style="Bar.TButton", state="disabled")
        self.issues_button.grid(row=0, column=2, padx=2)
        self._next_review_tip = add_tooltip(self.next_pending_button, "跳到下一处目录疑点。")
        add_tooltip(self.issues_button, "查看哪些问题阻止保存，或定位需要复核的条目。")
        menu_hint = "草稿、问题清单、撤销与重做。" if self.output_host is None else "页码映射、批量确认、问题清单与草稿。"
        draft_button, self.draft_menu = self._menu_button(tools, "更多校对", menu_hint)
        draft_button.grid(row=0, column=3)
        self._review_commands = (self.lane_button, self.next_pending_button, self.issues_button, draft_button)
        tools.bind("<Configure>", self._fit_issue_action)
        summary_row = ttk.Frame(tools, style="BarInset.TFrame")
        summary_row.grid(row=1, column=0, columnspan=4, sticky="ew", pady=(2, 0))
        summary_row.columnconfigure(0, weight=1)
        self.clear_results_button = self._button(summary_row, "清除筛选", self.clear_filters, style="Bar.TButton")
        self.clear_results_button.grid(row=0, column=1, padx=(4, 0))
        self.clear_results_button.grid_remove()
        summary_label = ttk.Label(summary_row, textvariable=self.summary, width=1, style="BarDetail.TLabel",
                                  anchor="w", justify="left", wraplength=370)
        summary_label.grid(row=0, column=0, sticky="ew", padx=(7, 0))
        self._filter_toggle = None
        if self.output_host is not None:
            self._filter_toggle = self._button(summary_row, "查找与筛选", self._toggle_filters,
                                               style="Bar.Disclosure.TButton")
            self._filter_toggle.grid(row=0, column=2, padx=(4, 0))
            self._filter_tip = add_tooltip(self._filter_toggle, "按标题或状态筛选目录，或切换表格与目录树。")
        self._summary_tip = add_tooltip(summary_label, "")
        self._summary_label = summary_label
        for event in ("<Button-1>", "<Return>", "<space>"):
            summary_label.bind(event, self._summary_action, add="+")
        summary_label.bind("<Configure>", fit_wraplength, add="+")
        summary_label.bind("<Map>", fit_wraplength, add="+")
        self.review_progress = ReviewProgressbar(tools)
        self.review_progress.grid(row=2, column=0, columnspan=4, sticky="ew")
        self.review_progress.grid_remove()
        self.draft_menu.add_command(label="目录工具…", command=self.open_outline_tools)
        problems = menu_group(self.draft_menu, "目录问题")
        problems.add_command(label="目录问题清单…", command=self.show_issues)
        problems.add_command(label="下一问题", command=self.next_issue)
        history = self.history_menu = menu_group(self.draft_menu, "草稿与历史")
        history.add_command(label="暂存草稿", command=self.save_draft, accelerator="Ctrl+S")
        history.add_command(label="恢复草稿", command=self.restore_draft)
        history.add_separator()
        history.add_command(label="撤销", command=self.undo, accelerator="Ctrl+Z")
        history.add_command(label="重做", command=self.redo, accelerator="Ctrl+Y")
        options = self.book_options_menu = menu_group(self.draft_menu, "本书设置")
        if self.output_host is not None:
            options.add_checkbutton(label="本书识别规则", variable=self._book_rules_open, command=self._update_stage)
            options.add_checkbutton(label="页码映射 / 高级", variable=self.advanced_open,
                                            command=self._toggle_advanced)
            self.draft_menu.add_command(label="确认所有已核对项…", command=self.confirm_all)
            self.draft_menu.configure(postcommand=lambda: self.draft_menu.entryconfigure(
                "确认所有已核对项…", state="normal" if self.draft and self.draft.entries and not self.busy else "disabled"))
        options.add_command(label="最近识别与缓存诊断…", command=self.show_metrics)
        self.focus_path_menu = menu_group(self.draft_menu, "文件位置")
        self.focus_path_menu.configure(postcommand=self._update_path_menu)
        self.focus_path_menu.add_command(label="复制完整 PDF 路径", command=self._copy_pdf_path)
        self.focus_path_menu.add_command(label="打开所在文件夹", command=self._open_pdf_folder)
        filters = ttk.Frame(left)
        self._editor_filters = filters
        if self._filter_toggle is None:
            filters.pack(fill="x", pady=(0, 2))
        ttk.Label(filters, text="标题").pack(side="left", padx=(0, 4))
        search = ttk.Entry(filters, textvariable=self.search_text, width=1)
        self.search_entry = search
        search.pack(side="left", fill="x", expand=True)
        search.bind("<Return>", self._filter_changed)
        search.bind("<KP_Enter>", self._filter_changed)
        search.bind("<Escape>", self._clear_search_key)
        add_tooltip(search, "输入标题即可筛选。Enter 立即应用，Esc 清除筛选并恢复原浏览位置。")
        self._controls.append(search)
        filter_options = filters
        for variable, values, width, callback in (
                (self.filter_mode, ("全部", "待确认", "校对疑点", "低可信", "未知页码"), 8, self._filter_changed),
                (self.view_mode, ("详细表格", "目录树"), 8, self._view_changed)):
            combo = ttk.Combobox(filter_options, textvariable=variable, values=values, width=width, state="readonly")
            combo.pack(side="left", padx=2)
            combo.bind("<<ComboboxSelected>>", callback)
            self._controls.append(combo)
        self._directory_column = left
        tree_frame = self._directory_table = ttk.Frame(left)
        tree_frame.pack(fill="both", expand=True)
        tree_frame.columnconfigure(0, weight=1)
        tree_frame.rowconfigure(0, weight=1)
        self.tree = ttk.Treeview(tree_frame, columns=("level", "title", "printed", "pdf", "confidence", "confirmed"),
                                 show="headings", selectmode="extended", height=10)
        style = ttk.Style(self.window)
        if not style.theme_use().startswith("pdf_"):
            style.configure("Review.Treeview", rowheight=tkfont.nametofont(
                "TkDefaultFont", root=self.window).metrics("linespace") + 8)
        self.tree.configure(style="Review.Treeview")
        self.tree.tag_configure("pending", foreground="#805000")
        self.tree.tag_configure("context", foreground="#767676")
        self.tree.heading("#0", text="目录结构 / 标题", anchor="w")
        self.tree.column("#0", width=205, minwidth=112)
        for name, label, width in (("level", "层级", 48), ("title", "书签标题", 156),
                                   ("printed", "印刷页", 66), ("pdf", "PDF页", 60),
                                   ("confidence", "可信提示", 84), ("confirmed", "校对", 68)):
            anchor = "w" if name == "title" else "e" if name in ("printed", "pdf") else "center"
            self.tree.heading(name, text=label, anchor=anchor)
            self.tree.column(name, width=width, minwidth=112 if name == "title" else width,
                             stretch=name == "title", anchor=anchor)
        self.tree.grid(row=0, column=0, sticky="nsew")
        self.tree.configure(yscrollcommand=overflow_scrollbar(tree_frame, self.tree.yview),
                            xscrollcommand=overflow_scrollbar(tree_frame, self.tree.xview, horizontal=True))
        self.tree.bind("<<TreeviewSelect>>", self._selected)
        self._title_tip = add_tooltip(self.tree, "", delay=450)
        for event in ("<Enter>", "<Motion>", "<FocusIn>"):
            self.tree.bind(event, self._title_at_row, add="+")
        for event in ("<MouseWheel>", "<Button-4>", "<Button-5>"):
            self.tree.bind(event, lambda _event: self._title_tip.at_cell("", None), add="+")
        self.tree.bind("<KeyPress>", self._level_key)
        self.tree.bind("<Double-1>", self._inline_edit)
        self.tree.bind("<ButtonPress-1>", self._drag_start)
        self.tree.bind("<B1-Motion>", self._drag_motion)
        self.tree.bind("<ButtonRelease-1>", self._drag_end)
        self._level_cue = LevelCue(self.tree)
        for event in ("<FocusOut>", "<Unmap>", "<MouseWheel>", "<<ThemeChanged>>"):
            self.tree.bind(event, self._cancel_level_drag, add="+")
        self.empty_directory = ttk.Label(tree_frame, justify="center", style="Hint.TLabel")
        self.clear_filter_button = self._button(tree_frame, "清除筛选", self.clear_filters)
        self._update_empty_directory()
        tree_hint = ttk.Label(left, wraplength=470, style="Muted.TLabel")
        self.shortcut_hint = tree_hint
        tree_hint.bind("<Configure>", fit_wraplength)
        tree_hint.bind("<Map>", fit_wraplength, add="+")

        edit_holder = ttk.Frame(left)
        edit_holder.pack(fill="x", pady=(6, 0))
        edit_holder.columnconfigure(0, weight=1)
        edit_holder.rowconfigure(0, weight=1)
        self._edit_scroll = tk.Canvas(edit_holder, height=180, highlightthickness=0)
        self._edit_scroll.grid(row=0, column=0, sticky="nsew")
        self._edit_scrollbar = ttk.Scrollbar(edit_holder, command=self._edit_scroll.yview)
        self._edit_scrollbar.grid(row=0, column=1, sticky="ns")
        self._edit_scroll.configure(yscrollcommand=self._edit_scrollbar.set)
        self._edit_inner = ttk.Frame(self._edit_scroll)
        edit = ttk.Frame(self._edit_inner)
        self._edit_content = edit
        edit.pack(fill="x")
        self._edit_window = self._edit_scroll.create_window(0, 0, anchor="nw", window=self._edit_inner)
        self._edit_scroll.bind("<Configure>", self._queue_fit_edit_aux)
        self._edit_scroll.bind("<Map>", self._map_edit_aux)
        self._edit_inner.bind("<Configure>", self._queue_fit_edit_aux)
        left.bind("<Configure>", self._queue_fit_edit_aux)
        edit.columnconfigure(3, weight=1)
        inspector = ttk.Frame(edit, style=bar, padding=(6, 5))
        inspector.grid(row=0, column=0, columnspan=4, sticky="ew")
        self._fields_toggle = ttk.Button(inspector, text="编辑条目", style="Bar.Disclosure.TButton",
                                         command=lambda: self._show_fields(not self._fields_open))
        self._fields_toggle.pack(side="left")
        self.ai_review_button = self._button(inspector, "AI 校对…", self._ai_primary_action, style="Compare.TButton")
        add_tooltip(self.ai_review_button, "按当前目录开始校对。关闭对照后，可从这里接着看上次结果。")
        self.ai_review_button.pack(side="left", padx=6)
        if self.output_host is None:
            ttk.Checkbutton(inspector, text="原文对照", variable=self.source_compare,
                            command=self._toggle_source_compare).pack(side="right")
        for column, label, variable, width in ((0, "层级", self.level, 4), (2, "标题", self.title, 38)):
            ttk.Label(edit, text=label).grid(row=1, column=column, sticky="w", padx=3)
            entry = ttk.Entry(edit, textvariable=variable, width=width)
            self._field_widgets[str(variable)] = entry
            entry.grid(row=1, column=column + 1, sticky="ew", padx=3, pady=3)
            if variable is self.title:
                self._title_entry = entry
            self._bind_edit_entry(entry)
            self._controls.append(entry)
        fields = ttk.Frame(edit)
        fields.grid(row=2, column=0, columnspan=4, sticky="ew")
        for index, (label, variable) in enumerate((("印刷页", self.printed), ("PDF实际页", self.target))):
            ttk.Label(fields, text=label).grid(row=0, column=index * 2, padx=3)
            entry = ttk.Entry(fields, textvariable=variable, width=7)
            self._field_widgets[str(variable)] = entry
            entry.grid(row=0, column=index * 2 + 1, padx=3)
            self._bind_edit_entry(entry)
            self._controls.append(entry)
        confirm = ttk.Checkbutton(fields, text="已核对目标页", variable=self.confirmed,
                                  style="Review.TCheckbutton", command=self._finish_field_edit)
        confirm.grid(row=0, column=4, sticky="w", padx=8)
        self._target_confirmation = confirm
        self._confirmation_wrapped = False
        self._controls.append(confirm)
        ttk.Label(edit, textvariable=self.entry_note, wraplength=450,
                  style="Muted.TLabel").grid(row=3, column=0, columnspan=4, sticky="w", padx=3, pady=3)
        edit_actions = ttk.Frame(edit)
        edit_actions.grid(row=4, column=0, columnspan=4, sticky="ew")
        self._button(edit_actions, "更新选中项", self.update_entry).pack(side="left", padx=2)
        entry_button, self.entry_menu = self._menu_button(inspector, "目录操作", "F1 查看或修改快捷键。Ctrl/Shift 多选；1–9 或拖动层级栏调整；双击编辑。")
        entry_button.pack(side="left", padx=3)
        self.entry_menu.add_command(label="添加", command=self.add_entry)
        move = self.entry_move_menu = menu_group(self.entry_menu, "移动条目")
        move.add_command(label="上移", command=lambda: self.move_entry(-1))
        move.add_command(label="下移", command=lambda: self.move_entry(1))
        select = self.entry_selection_menu = menu_group(self.entry_menu, "选择与展开")
        select.add_command(label="全选当前目录项", command=self.select_all_entries, accelerator="Ctrl+A")
        select.add_command(label="清除选中", command=self.clear_selection, accelerator="Esc")
        select.add_command(label="展开所选目录项", command=lambda: self.set_selected_expanded(True), accelerator="+")
        select.add_command(label="折叠所选目录项", command=lambda: self.set_selected_expanded(False), accelerator="−")
        batch = menu_group(self.entry_menu, "批量编辑")
        batch.add_command(label="批量修改所选标题…", command=self.batch_titles)
        batch.add_command(label="粘贴目录文本…", command=self.paste_outline)
        self.entry_menu.add_separator()
        self.entry_menu.add_command(label="删除所选目录项", command=self.delete_entry, accelerator="Delete")
        self._detail_fields = tuple(widget for widget in edit.grid_slaves() if widget is not inspector)
        self._show_fields(False)
        self._build_context_menu()
        self.tree.bind("<Button-3>", self._show_context_menu)
        self.tree.bind("<Shift-F10>", self._show_context_menu)
        self.tree.bind("<Menu>", self._show_context_menu)

        preview_header = ttk.Frame(right, padding=(5, 4), style=bar)
        preview_header.pack(fill="x", pady=(0, 5))
        preview_controls = ttk.Frame(preview_header, style="BarInset.TFrame")
        preview_controls.pack(fill="x")
        page_views = ttk.Frame(preview_controls, style="BarInset.TFrame")
        self._source_button = self._button(page_views, "目录原页", lambda: self._compare_page(False),
                                           style="Source.PageView.TButton")
        self._target_button = self._button(page_views, "目标页", lambda: self._compare_page(True),
                                          style="Target.PageView.TButton")
        self._source_button.pack(side="left")
        self._target_button.pack(side="left", padx=(2, 0))
        self._active_page_button = None
        page_group = ttk.Frame(preview_controls, style="BarInset.TFrame")
        # Keep the jump target fixed when “下一页” becomes “前往”. Use the
        # measured width of the longer label, including at larger UI scales.
        page_group.columnconfigure((0, 2), weight=1, uniform="step")
        self._button(page_group, "上一页", lambda: self.step_page(-1),
                     style="PageStep.Bar.TButton").grid(row=0, column=0, sticky="ew")
        page_entry = ttk.Entry(page_group, textvariable=self.preview_page, width=4, justify="center", style="Sheet.TEntry")
        self.preview_page_entry = page_entry
        page_entry.grid(row=0, column=1, padx=1)
        self._controls.append(page_entry)
        page_entry.bind("<Return>", lambda _event: self.show_page())
        add_tooltip(page_entry, "回车跳页。Alt+← 返回刚看过的位置，Alt+→ 前进。")
        self._page_forward = self._button(page_group, "下一页", self._go_or_step_page,
                                          style="PageStep.Bar.TButton")
        self._page_forward.grid(row=0, column=2, sticky="ew")
        wrap_controls(preview_controls, (page_views, page_group), style="BarInset.TFrame", spread=True)
        zoom_controls = ttk.Frame(right, padding=(6, 3), style=bar)
        zoom_controls.pack(side="bottom", fill="x", pady=(5, 0))
        # The header and zoom toolbar flank the preview. Their two margins
        # and the review panel gap account for 14 pixels.
        self._review_space = lambda: (right.winfo_height() - preview_header.winfo_reqheight()
                                      - zoom_controls.winfo_reqheight() - 14)
        page_tools_button, page_tools = self._menu_button(zoom_controls, "页面工具", "定位、页面显示与局部识别。")
        self.preview_location_menu = menu_group(page_tools, "定位")
        self.preview_location_menu.add_command(label="回到所选目标页", command=self._context_target)
        self.preview_location_menu.add_command(label="补全缺失目标页", command=self.locate_missing_targets)
        self.preview_location_menu.configure(postcommand=self._update_location_menu)
        self.preview_location_menu.add_command(label="目录页", command=self.show_toc_page)
        self.preview_location_menu.add_command(label="原目录行", command=self.show_source)
        targets = self.destination_menu = menu_group(page_tools, "页码与落点")
        targets.configure(postcommand=self._update_location_menu)
        targets.add_command(label="点击页面设置书签落点", command=self.arm_destination)
        targets.add_command(label="移除页内落点", command=self.clear_destination)
        targets.add_command(label="用当前页校准本段…", command=self.calibrate_segment)
        targets.add_command(label="阅读器页标…", command=self.edit_reader_labels)
        zoom_group = ttk.Frame(zoom_controls, style="Zoom.TFrame", padding=2)
        self._button(zoom_group, "缩小", lambda: self.zoom_preview(1 / 1.2), width=4,
                     style="Zoom.TButton").pack(side="left")
        zoom_reset = self._button(zoom_group, "100%", self.reset_preview_zoom, textvariable=self.preview_zoom,
                                  width=6, style="Zoom.TButton")
        zoom_reset.pack(side="left")
        add_tooltip(zoom_reset, "当前缩放比例；点击恢复 100%。Ctrl + 滚轮缩放，滚轮上下滚动。")
        self._button(zoom_group, "放大", lambda: self.zoom_preview(1.2), width=4,
                     style="Zoom.TButton").pack(side="left")
        wrap_controls(zoom_controls, (zoom_group, page_tools_button), padding=12, style="BarInset.TFrame", spread=True)
        self.preview_fit_menu = menu_group(page_tools, "页面显示")
        self.preview_fit_menu.add_command(label="适合宽度", command=lambda: self.fit_preview("width"))
        self.preview_fit_menu.add_command(label="整页", command=lambda: self.fit_preview("page"))
        self.preview_fit_menu.add_checkbutton(label="同时对照原目录行", variable=self.source_compare,
                                              command=self._toggle_source_compare)
        self.preview_fit_menu.add_separator()
        for label, step, key in (("返回上个浏览位置", -1, "Alt+←"), ("前往下个浏览位置", 1, "Alt+→")):
            self.preview_fit_menu.add_command(label=label, command=lambda step=step: self._visit_page(step),
                                              accelerator=key)
        self.preview_fit_menu.configure(postcommand=self._update_visit_menu)
        self.region_menu = menu_group(page_tools, "设置选区")
        for tool in ("浏览", "框选目录区域", "设置分栏线"):
            self.region_menu.add_radiobutton(label=tool, variable=self.region_tool, value=tool,
                                             command=self._region_tool_changed)
        self.region_menu.add_separator()
        self.region_menu.add_command(label="清除此页设置", command=self.clear_page_region)
        recognition = menu_group(page_tools, "识别工具")
        recognition.add_command(label="AI 复核框选区域…", command=self._ai_region_action)
        recognition.add_command(label="重识别当前页 / 区域并比较…", command=self.recognize_current)
        recognition.add_command(label="强制本地 OCR 并比较…", command=lambda: self.recognize_current(force_ocr=True))
        caption_bar = ttk.Frame(preview_header, style="BarInset.TFrame")
        caption_bar.pack(fill="x")
        self._use_page_button = self._button(caption_bar, "", self._use_displayed_page, style="Sheet.TButton")
        add_tooltip(self._use_page_button, "只修改所选条目的 PDF 页，保留印刷页。可一次撤销。")
        page_hint = ttk.Label(caption_bar, textvariable=self.preview_status, width=1, wraplength=420,
                              style="PageHint.BarDetail.TLabel", anchor="w", justify="left")
        page_hint.pack(fill="x", padx=7)
        self._page_hint_tip = add_tooltip(page_hint, "")
        page_hint.bind("<Configure>", fit_wraplength)
        page_hint.bind("<Map>", fit_wraplength, add="+")
        self.source_crop_frame = ttk.Frame(right)
        self.source_crop_status = tk.StringVar(value="原目录行对照")
        ttk.Label(self.source_crop_frame, textvariable=self.source_crop_status, style="Muted.TLabel").pack(anchor="w")
        source_view = ttk.Frame(self.source_crop_frame)
        source_view.pack(fill="x")
        source_view.columnconfigure(0, weight=1)
        self.source_crop_canvas = tk.Canvas(source_view, height=80, highlightthickness=0)
        def size_source_strip(event):
            # On short windows keep room for the full-page preview. The strip scrolls independently.
            height = max(40, min(80, event.height // 6 - 12))
            if int(self.source_crop_canvas.cget("height")) != height:
                self.source_crop_canvas.configure(height=height)
        right.bind("<Configure>", size_source_strip, add="+")
        self.source_crop_canvas.grid(row=0, column=0, sticky="ew")
        source_scroll = ttk.Scrollbar(source_view, command=self.source_crop_canvas.yview)
        source_scroll.grid(row=0, column=1, sticky="ns")
        self.source_crop_canvas.configure(yscrollcommand=source_scroll.set)
        self.source_crop_label = ttk.Label(self.source_crop_canvas, anchor="w")
        self._source_crop_window = self.source_crop_canvas.create_window(0, 0, anchor="nw", window=self.source_crop_label)
        self.source_crop_canvas.bind("<Map>", lambda _event: self.source_crop_canvas.coords(self._source_crop_window, 0, 0))
        self.source_crop_label.bind("<Configure>", lambda _event: self.source_crop_canvas.configure(
            scrollregion=self.source_crop_canvas.bbox("all")))
        for widget in (self.source_crop_canvas, self.source_crop_label):
            for sequence in ("<MouseWheel>", "<Button-4>", "<Button-5>"):
                widget.bind(sequence, self._source_crop_wheel)
        canvas_frame = ttk.Frame(right)
        self._canvas_frame = canvas_frame
        canvas_frame.pack(fill="both", expand=True)
        canvas_frame.columnconfigure(0, weight=1)
        canvas_frame.rowconfigure(0, weight=1)
        self.canvas = tk.Canvas(canvas_frame, name="pdf_page_canvas", background="white", highlightthickness=0)
        self._source_transition = DetailTransition(self.canvas)
        self._last_source_rect = None
        self.canvas.grid(row=0, column=0, sticky="nsew")
        self._source_bar = ttk.Scrollbar(canvas_frame, command=self.canvas.yview, orient="vertical")
        canvas_frame.bind("<Configure>", self._source_resized, add="+")
        self.canvas.configure(yscrollcommand=overflow_scrollbar(canvas_frame, self.canvas.yview, bar=self._source_bar),
                              xscrollcommand=overflow_scrollbar(canvas_frame, self.canvas.xview, horizontal=True))
        for sequence in ("<MouseWheel>", "<Button-4>", "<Button-5>"):
            self.canvas.bind(sequence, self._preview_wheel)
        self.canvas.bind("<ButtonPress-1>", self._region_start)
        self.canvas.bind("<Control-ButtonPress-1>", self._find_bookmark_at)
        self.canvas.bind("<B1-Motion>", self._region_motion)
        self.canvas.bind("<ButtonRelease-1>", self._region_end)
        for widget in (self.tree, self.canvas, page_entry):
            for key, step in (("Left", -1), ("Right", 1)):
                widget.bind(f"<Alt-{key}>", lambda event, step=step: self._visit_key(event, step), add="+")
        self.canvas.bind("<Configure>", self._fit_preview_canvas, add="+")
        self.empty_preview = ttk.Label(canvas_frame, justify="center", style="ReaderHint.TLabel")
        self.repair_targets_button = self._button(canvas_frame, "补全缺失目标页", self.locate_missing_targets)
        self._repair_requested = None
        self._show_preview_hint("选择目录项查看目标页\n滚轮浏览 · Ctrl+滚轮缩放")

        mapping_tabs = ttk.Notebook(outer)
        self.mapping_tabs = mapping_tabs
        mapping_tabs.pack(fill="x", pady=8)
        fixed = ttk.Frame(mapping_tabs, padding=6)
        segmented = ttk.Frame(mapping_tabs, padding=6)
        mapping_tabs.add(fixed, text="固定页码偏移")
        mapping_tabs.add(segmented, text="分段页码映射")
        self._remap_manual = tk.BooleanVar(mapping_tabs, False)
        mapping_tabs.bind("<<NotebookTabChanged>>", lambda _e: self._remap_manual.set(False), add="+")
        for tab, hint in ((fixed, "PDF 页 = 印刷页 + 偏移"), (segmented, "印刷起页,止页,PDF 起页（如 1,100,13）")):
            header = ttk.Frame(tab)
            header.pack(fill="x")
            override = ttk.Checkbutton(header, text="也重算手改页", variable=self._remap_manual)
            override.pack(side="right", padx=(6, 0))
            self._controls.append(override)
            label = ttk.Label(header, text=hint, wraplength=260)
            label.pack(side="left", fill="x", expand=True)
            label.bind("<Configure>", lambda e: e.widget.configure(wraplength=max(90, e.width)))
        fixed_controls = ttk.Frame(fixed)
        fixed_controls.pack(fill="x", pady=(4, 0))
        ttk.Label(fixed_controls, text="偏移：").pack(side="left")
        offset_entry = ttk.Entry(fixed_controls, textvariable=self.offset, width=7)
        offset_entry.pack(side="left", padx=5)
        self._controls.append(offset_entry)
        self._button(fixed_controls, "预览影响…", lambda: self.preview_mapping(False)).pack(side="left", padx=3)
        self._button(fixed_controls, "应用并重新核对", self.apply_offset).pack(side="left", padx=5)
        segment_controls = ttk.Frame(segmented)
        segment_controls.pack(fill="x", pady=(4, 0))
        self.segments = tk.Text(segment_controls, width=30, height=3, wrap="none", font="TkTextFont")
        self.segments.pack(side="left", fill="x", expand=True)
        self._button(segment_controls, "预览影响…", lambda: self.preview_mapping(True)).pack(side="left", padx=3)
        self._button(segment_controls, "应用分段映射", self.apply_segments).pack(side="left", padx=8)
        save_options = ttk.Frame(outer)
        self._focus_save_options = save_options
        save_options.pack(fill="x", pady=(0, 4))
        save_options.columnconfigure(2, weight=1)
        for column, value, label in ((0, "source", "保存到原目录"), (1, "custom", "自定义目录")):
            button = ttk.Radiobutton(save_options, text=label, variable=self.save_mode, value=value)
            button.grid(row=0, column=column, padx=(0, 8))
            self._controls.append(button)
        self._save_dir_entry = ttk.Entry(save_options, textvariable=self.save_dir)
        self._controls.append(self._save_dir_entry)
        self._save_dir_button = self._button(save_options, "浏览…", self._choose_save_dir)
        self._save_location_label = ttk.Label(save_options, textvariable=self.save_location, width=1,
                                               style="Muted.TLabel", anchor="w")
        self._save_location_tip = add_tooltip(self._save_location_label, self.save_location.get())
        footer = ttk.Frame(outer, padding=(2, 4), style="TFrame" if self.output_host else "Paper.TFrame")
        self._footer = footer
        footer.pack(fill="x")
        if self.output_host is None:
            self._button(footer, "保存 JSON 并返回", self.save, style="Accent.TButton").pack(side="right")
            ttk.Button(footer, text="关闭", command=self.close).pack(side="right", padx=6)
            self._button(footer, "另存为…", self.save_as).pack(side="right", padx=3)
        else:
            self.write_pdf_button = self._button(footer, "预览写入…", self.preview_current_write,
                                                 style="Commit.Accent.TButton", state="disabled")
            self.write_pdf_button.pack(side="right")
            add_tooltip(self.write_pdf_button, "先核对当前书和全部书签，再确认写入。书单多选和筛选都不会扩大写入范围。")
            files = ttk.Frame(footer)
            files.pack(side="right", padx=(0, 8))
            self.save_json_button = self._button(files, "保存 JSON", self.save, style="Secondary.TButton", state="disabled")
            self.save_json_button.pack(side="left")
            add_tooltip(self.save_json_button, "保存当前目录为正式 JSON。旁边的箭头可另存或查看保存位置。")
            save_menu_button, self.output_menu = self._menu_button(files, "", "目录文件选项：另存为、保存位置、结束校对。")
            save_menu_button.configure(width=1, takefocus=True)
            save_menu_button.pack(side="left")
            self.output_menu.add_command(label="另存为…", command=self.save_as)
            self.output_menu.add_checkbutton(label="显示 JSON 保存位置", variable=self._show_json_location,
                                             command=lambda: self._apply_focus_mode(persist=False))
            self.output_menu.add_separator()
            self.output_menu.add_command(label="结束本书校对", command=self.close)
        if self.output_host is None:
            self._button(footer, "确认所有已核对项…", self.confirm_all).pack(side="left")
            ttk.Checkbutton(footer, text="页码映射 / 高级", variable=self.advanced_open,
                            command=self._toggle_advanced).pack(side="left", padx=8)
        # Reserve the bottom controls before the expandable preview.  Otherwise
        # Tk gives the table its requested height and clips saving at 1000×720.
        for frame in (body, mapping_tabs, save_options, footer):
            frame.pack_forget()
        footer.pack(side="bottom", fill="x")
        save_options.pack(side="bottom", fill="x", pady=(0, 4))
        self._draft_bar = ttk.Frame(outer)
        self._draft_bar.pack(side="bottom", fill="x", pady=(1, 3))
        self._draft_bar.columnconfigure(0, weight=1)
        self._draft_status_label = ttk.Label(self._draft_bar, textvariable=self.draft_status,
                                             style="Muted.TLabel", width=1, wraplength=740)
        self._draft_status_label.grid(row=0, column=0, sticky="ew")
        self._draft_status_tip = add_tooltip(self._draft_status_label, self._draft_idle_message)
        self.restore_draft_button = self._button(self._draft_bar, "恢复草稿", self._restore_offered_draft,
                                                 style="Secondary.TButton")
        self.restore_draft_button.grid(row=0, column=1, sticky="e", padx=(8, 0))
        self.restore_draft_button.grid_remove()
        self._draft_repair_button = self._button(self._draft_bar, "", self.locate_missing_targets,
                                                 style="Pending.Secondary.TButton")
        self._review_repairs_button = self._button(self._draft_bar, "", self._review_next_repair,
                                                  style="Secondary.TButton")
        for action in (self._draft_repair_button, self._review_repairs_button):
            action.grid(row=0, column=1, sticky="e", padx=(8, 0))
            action.grid_remove()
        self._save_problem_label = ttk.Label(outer, textvariable=self.save_problem,
                                             style="Error.TLabel", wraplength=900)
        body.pack(fill="both", expand=True)
        for frame in (tree_frame, tree_hint, edit_holder):
            frame.pack_forget()
        edit_holder.pack(side="bottom", fill="x", pady=(5, 0))
        tree_hint.pack(side="bottom", fill="x", pady=(3, 0))
        tree_frame.pack(fill="both", expand=True)
        pending = [self._edit_scroll, mapping_tabs]
        while pending:
            widget = pending.pop()
            for sequence in ("<MouseWheel>", "<Button-4>", "<Button-5>"):
                widget.bind(sequence, self._edit_aux_wheel, add="+")
            widget.bind("<FocusIn>", self._show_edit_field, add="+")
            pending.extend(widget.winfo_children())
        self._shortcut_bindings = []
        target = self.window.winfo_toplevel()
        if not self.embedded:
            callback = target.bind("<F1>", self._show_help, add="+")
            self._shortcut_bindings.append((target, "<F1>", callback))

    def _show_fields(self, visible):
        if not visible and self._dirty_fields and not self._apply_auto(report=True):
            return
        self._fields_open = visible
        self._fields_toggle.state(["selected" if visible else "!selected"])
        for widget in self._detail_fields:
            if visible:
                widget.grid()
            else:
                widget.grid_remove()

    def _map_edit_aux(self, _event=None):
        # Tk can leave a canvas window item unmapped when its Notebook page
        # returns at the same size. Repositioning schedules the native remap.
        self._edit_scroll.coords(self._edit_window, 0, 0)
        self._fit_edit_aux()

    def _queue_fit_edit_aux(self, _event=None):
        if not self.closed and self._edit_fit_after is None:
            self._edit_fit_after = self.window.after_idle(self._flush_edit_aux)

    def _flush_edit_aux(self):
        self._edit_fit_after = None
        self._fit_edit_aux()

    def _fit_edit_aux(self, _event=None):
        if self.closed or not hasattr(self, "_edit_inner") or not self._edit_scroll.winfo_viewable():
            return
        width = max(1, self._edit_scroll.winfo_width())
        if int(float(self._edit_scroll.itemcget(self._edit_window, "width"))) != width:
            self._edit_scroll.itemconfigure(self._edit_window, width=width)
        marker = self._target_confirmation
        if self._fields_open and marker.master.winfo_width() > 1:
            row_width = sum(w.winfo_reqwidth() + 6 for w in marker.master.winfo_children() if w is not marker)
            wrap = marker.master.winfo_width() < row_width + marker.winfo_reqwidth() + 16
            if wrap != self._confirmation_wrapped:
                self._confirmation_wrapped = wrap
                marker.grid_configure(row=int(wrap), column=0 if wrap else 4, columnspan=4 if wrap else 1,
                                      padx=3 if wrap else 8)
        required = self._edit_inner.winfo_reqheight()
        available = self._left_pane.winfo_height()
        if required <= 1 or available <= 1:
            return
        row = int(ttk.Style(self.window).lookup("Review.Treeview", "rowheight") or 26)
        other = sum(widget.winfo_reqheight() for widget in
                    (self._editor_tools, self._editor_filters, self.shortcut_hint) if widget.winfo_manager()) + 20
        # Include the headings and horizontal scrollbar when reserving five data rows.
        requested_rows = int(self.tree.cget("height"))
        tree_space = self.tree.master.winfo_reqheight() - max(0, requested_rows - 5) * row
        height = min(required, max(52, available - other - tree_space))
        if int(float(self._edit_scroll.cget("height"))) != height:
            self._edit_scroll.configure(height=height)
        region = (width, required)
        if region != self._edit_scroll_layout:
            self._edit_scroll.configure(scrollregion=(0, 0, width, required))
            self._edit_scroll_layout = region
        visible = bool(self._edit_scrollbar.winfo_manager())
        if required > height + 2 and not visible:
            self._edit_scrollbar.grid()
        elif required <= height + 2 and visible:
            self._edit_scrollbar.grid_remove()

    def _edit_aux_wheel(self, event):
        if self.closed or getattr(event, "state", 0) & 0x0004:
            return
        widget = getattr(event, "widget", None)
        if isinstance(widget, tk.Text):
            first, last = widget.yview()
            if first > 0 or last < 1:
                # Preserve the segment editor's native Text scrolling before
                # considering the surrounding auxiliary viewport.
                return
        if self._edit_inner.winfo_reqheight() <= self._edit_scroll.winfo_height():
            return
        delta = (120 if event.num == 4 else -120) if getattr(event, "num", None) in (4, 5) else event.delta
        if delta:
            self._edit_scroll.yview_scroll(-1 if delta > 0 else 1, "units")
        return "break"

    def _show_edit_field(self, event):
        if self.closed:
            return
        top = event.widget.winfo_rooty() - self._edit_inner.winfo_rooty()
        bottom = top + event.widget.winfo_height()
        start = self._edit_scroll.canvasy(0)
        height = self._edit_scroll.winfo_height()
        required = max(1, self._edit_inner.winfo_reqheight())
        if top < start:
            self._edit_scroll.yview_moveto(top / required)
        elif bottom > start + height:
            self._edit_scroll.yview_moveto((bottom - height) / required)

    def _source_crop_wheel(self, event):
        if self.closed or getattr(event, "state", 0) & 0x0004:
            return
        delta = (120 if event.num == 4 else -120) if getattr(event, "num", None) in (4, 5) else event.delta
        if delta:
            self.source_crop_canvas.yview_scroll(-1 if delta > 0 else 1, "units")
        return "break"

    def _save_custom_shortcuts(self, overrides):
        if self.on_settings_changed is not None:
            self.on_settings_changed({"editor_shortcuts": dict(overrides)})
        self.editor_settings["editor_shortcuts"] = dict(overrides)

    def _clear_command_bindings(self):
        for widget, sequence, callback in self._command_bindings:
            widget.unbind(sequence, callback)
        self._command_bindings.clear()

    def open_outline_tools(self, event=None):
        if self.closed or self.busy or not self.window.winfo_ismapped():
            return
        if event is not None and not str(event.widget).startswith(str(self.window)):
            return
        from outline_actions import commands
        self._review_window("tools", lambda: commands(self))
        return "break"

    def _refresh_shortcuts(self):
        self._clear_command_bindings()
        for action in COMMANDS:
            widget = self.window.winfo_toplevel() if action in {"undo", "redo", "save_draft", "find", "page"} else self.tree
            for sequence in self.shortcut_profile.sequences(action):
                callback = widget.bind(sequence, lambda event=None, action=action: self._command_key(action, event), add="+")
                self._command_bindings.append((widget, sequence, callback))
        available = all(self.shortcut_profile.key(k) != "Ctrl+K" for k in COMMANDS)
        self.draft_menu.entryconfigure("目录工具…", accelerator="Ctrl+K" if available else "")
        if self.output_host is not None:
            suffix = "        Ctrl+K" if available else ""
            self.output_host.tool_finder.configure(text="搜索目录工具" + suffix)
        if available:
            target = self.window.winfo_toplevel()
            handler = target.bind("<Control-k>", self.open_outline_tools, add="+")
            self._command_bindings.append((target, "<Control-k>", handler))
        move = {"上移": "move_up", "下移": "move_down"}
        select = {"全选当前目录项": "select_all", "清除选中": "clear"}
        for menu, commands in (
            (self.entry_menu, {"添加": "add", "删除所选目录项": "delete"}),
            (self.entry_move_menu, move),
            (self.entry_selection_menu, {**select, "展开所选目录项": "expand", "折叠所选目录项": "collapse"}),
            (self.context_menu, {"确认所选并下一项": "confirm", "编辑标题": "edit_title"}),
            (self.context_edit_menu, {**move, "删除所选目录项": "delete"}),
            (self.context_selection_menu, {**select, "展开所选或全部目录": "expand", "折叠所选或全部目录": "collapse"}),
            (self.history_menu, {"暂存草稿": "save_draft", "撤销": "undo", "重做": "redo"}),
        ):
            for label, action in commands.items():
                menu.entryconfigure(label, accelerator=self.shortcut_profile.key(action))
        self.shortcut_hint.configure(text=(f"{self.shortcut_profile.key('confirm')} 确认 · "
            f"{self.shortcut_profile.key('delete')} 删除 · 1–9 层级 · F1 快捷键"))

    def _command_key(self, action, event):
        if self.closed or self._local_settings is not None and self._local_settings.page is not None:
            return
        global_action = action in {"undo", "redo", "save_draft", "find", "page"}
        event_widget = getattr(event, "widget", self.tree)
        if (self.book_workspace.dock.mode == "inset"
                and str(event_widget).startswith(str(self.book_workspace.dock.panel_parent) + ".")):
            return
        if self.embedded and (not self.window.winfo_ismapped()
                or global_action and action not in {"find", "page"}
                and not str(event_widget).startswith(str(self.window) + ".")):
            return
        if not global_action and event_widget is not self.tree:
            return
        if self.busy or self.task_guard and self.task_guard():
            return "break"
        if not global_action and self.draft is None:
            return "break"
        operation = {"add": self.add_entry, "move_up": lambda: self.move_entry(-1),
                     "move_down": lambda: self.move_entry(1), "edit_title": self._edit_title_shortcut,
                     "confirm": self.confirm_selected, "delete": self.delete_entry,
                     "select_all": self.select_all_entries, "clear": self.clear_selection,
                     "expand": lambda: self.set_selected_expanded(True),
                     "collapse": lambda: self.set_selected_expanded(False),
                     "undo": self.undo, "redo": self.redo, "save_draft": self.save_draft,
                     "find": self.focus_search, "page": self.focus_page}[action]
        operation()
        return "break"

    def _open_local_settings(self, section="service", resume=None):
        self._local_settings.open(section, resume)

    def _show_help(self, _event=None, *, shortcuts=False):
        from help_dialog import show_help
        if not self.closed:
            theme = self.theme_var.get() if self.theme_var is not None else "light"
            dialog = show_help(self.window, theme)
            if shortcuts:
                dialog.show_shortcuts()
        return "break"

    def _apply_focus_mode(self, persist=True):
        """Change visible chrome without reloading or applying directory edits."""
        if self.closed:
            return
        focused = self.focus_mode.get()
        intake_available = self._write_sheet is None and (not focused or self.draft is None)
        setup = self.draft is None and not self._browse_before_draft
        if self._source_expanded and intake_available and setup:
            self._focus_source.pack(in_=self._welcome_card, fill="x")
            self.source_tabs.pack(in_=self._welcome_card, fill="x", pady=6)
        elif self._source_expanded and intake_available:
            self._focus_source.pack(in_=self._feedback.master, fill="x", before=self._feedback)
            self.source_tabs.pack(in_=self._feedback.master, fill="x", pady=4, before=self._feedback)
        else:
            self._focus_source.pack_forget()
            self.source_tabs.pack_forget()
        show_location = self._show_json_location.get() if self.output_host is not None else not focused
        if not show_location or self._write_sheet is not None:
            self._focus_save_options.pack_forget()
        else:
            if self._footer.winfo_manager():
                self._focus_save_options.pack(side="bottom", fill="x", pady=(0, 4), after=self._footer)
        self.source_toggle.state(["selected" if self._source_expanded else "!selected"])
        if intake_available:
            self.source_toggle.grid()
        else:
            self.source_toggle.grid_remove()
        self._update_stage()
        if persist:
            self._persist_settings()

    def _update_stage(self):
        has_source = bool(self.pdf.get().strip() or self.json.get().strip())
        show_rules = has_source or self._source_expanded or self.draft is not None or self._browse_before_draft
        if self.output_host is not None:
            show_rules = self._book_rules_open.get() or bool(self.source_tabs.winfo_manager())
        if show_rules and not self._book_rules.winfo_manager():
            self._book_rules.grid()
        elif not show_rules and self._book_rules.winfo_manager():
            self._book_rules.grid_remove()
        if self.draft is None and not self._browse_before_draft:
            for panel in (self.body, self.mapping_tabs, self._footer, self._focus_save_options):
                panel.pack_forget()
            if not self.restore_draft_button.winfo_manager():
                self._draft_bar.pack_forget()
            resume = self._recent_book if not has_source and not self._source_expanded else None
            if resume:
                self._resume_open.configure(text=f"继续校对 · 第 {resume[2]} 项" if resume[2] else "继续上次校对")
                self._welcome_note.configure(text=resume[1].name)
                self._welcome_tip.text = str(resume[1])
                self._welcome_open.configure(style="Secondary.TButton")
                self._resume_open.pack(side="left", before=self._welcome_open, padx=(0, 6))
            else:
                self._welcome_note.configure(text="可拖入 PDF，或同时拖入已有目录 JSON。")
                self._welcome_tip.text = ""
                self._resume_open.pack_forget()
                self._welcome_open.configure(style="Accent.TButton")
            if self._source_expanded:
                self._welcome_title.configure(text="选择文件和目录来源")
                self._welcome_actions.pack_forget()
            else:
                heading = "接着校对这本书" if resume else "打开一本书，开始校对目录"
                self._welcome_title.configure(text="准备识别或载入目录" if has_source else heading)
                self._welcome_open.configure(text="文件与识别…" if has_source else "打开 PDF…")
                self._welcome_actions.pack(anchor="w")
            self._welcome.pack(fill="both", expand=True)
        elif self._welcome.winfo_manager():
            self._welcome.pack_forget()
            self._draft_bar.pack_forget()
            self._footer.pack(side="bottom", fill="x")
            if (self._show_json_location.get() if self.output_host is not None else not self.focus_mode.get()):
                self._focus_save_options.pack(side="bottom", fill="x", pady=(0, 4))
            if self.output_host is None:
                self._draft_bar.pack(side="bottom", fill="x", pady=(1, 3))
            else:
                self._draft_bar.pack(in_=self._footer, side="left", fill="x", expand=True, padx=(0, 12))
            self.body.pack(fill="both", expand=True)
            self._toggle_advanced()

    def _resume_recent_draft(self):
        recent = self._recent_book
        if self.closed or self.busy or not recent or self.draft is not None:
            return
        book_id, pdf, _ = recent
        try:
            available = self.book_workspace.book_id(pdf) == book_id and pdf.is_file() and self.store.exists(pdf)
        except (ValueError, OSError):
            available = False
        if not available:
            self._recent_book = None
            self._update_stage()
            self.status.set("上次校对的书籍或草稿已移走。请选择 PDF，或从书单打开其他书籍。")
            return
        if self._set_pdf(pdf, book_id=book_id) and self.restore_draft():
            if self._loaded_json:
                self.json.set(str(self._loaded_json))
            self.tree.focus_set()

    def _open_welcome_source(self):
        if self.pdf.get().strip() or self.json.get().strip():
            self._toggle_source()
        else:
            self._choose_pdf()

    def _toggle_source(self):
        self._source_expanded = not self._source_expanded
        self._apply_focus_mode(persist=False)

    def _fold_loaded_source(self):
        focus = str(self.window.tk.call("focus", "-displayof", self.window))
        source_focus = any(focus == str(group) or focus.startswith(str(group) + ".")
                           for group in (self._focus_source, self.source_tabs))
        self._source_expanded = False
        self._apply_focus_mode(persist=False)
        if source_focus and self.window.winfo_viewable():
            self.tree.focus_set()

    def reset_layout(self):
        """Restore display dimensions while keeping the directory and view state."""
        if self.closed:
            return
        self._pane_memory.reset()
        self._column_memory.reset()
        self._persist_settings()

    def _set_draft_status(self, message, detail=None, *, error=False):
        self.draft_status.set(message)
        self._draft_status_label.configure(style="Error.TLabel" if error else "Muted.TLabel")
        self._draft_status_tip.text = str(detail) if detail is not None else message

    def _update_book_name(self, *_):
        value = self.pdf.get().strip()
        self._update_stage()
        name = Path(value).name if value else "尚未选择 PDF"
        if self.output_host is not None:
            name = reading_title(Path(value).stem) if value else "目录工作台"
        self.book_name.set(name)
        self._book_name_tip.text = value
        self._set_save_problem()
        self.restore_draft_button.grid_remove()
        self._draft_repair_button.grid_remove()
        self._review_repairs_button.grid_remove()
        self._set_draft_status(self._draft_idle_message)
        if self._draft_offer_after is not None:
            self.window.after_cancel(self._draft_offer_after)
            self._draft_offer_after = None
        if self.store is not None and Path(value).suffix.lower() == ".pdf":
            # The path entry is editable. Only probe once it settles.
            self._draft_offer_after = self.window.after(180, self._offer_draft_restore)

    def _offer_draft_restore(self):
        self._draft_offer_after = None
        if self.closed or self.draft is not None:
            return
        try:
            pdf = self._pdf_path()
            if not self.store.exists(pdf):
                return
        except (ValueError, OSError):
            return  # The explicit Restore command reports invalid paths or drafts.
        self._set_draft_status("发现本书暂存草稿。", self.store.path_for(pdf))
        if not self._draft_bar.winfo_manager():
            self._draft_bar.pack(side="bottom", fill="x", before=self._welcome)
        self.restore_draft_button.grid()

    def _restore_offered_draft(self):
        if self.draft is None and self.restore_draft():
            self.tree.focus_set()

    def _update_path_menu(self):
        state = "normal" if self.pdf.get().strip() and not self.busy else "disabled"
        for label in ("复制完整 PDF 路径", "打开所在文件夹"):
            self.path_menu.entryconfigure(label, state=state)
            self.focus_path_menu.entryconfigure(label, state=state)

    def _copy_pdf_path(self):
        if self.closed or self.busy or not self.pdf.get().strip():
            return
        self.window.clipboard_clear()
        self.window.clipboard_append(self.pdf.get().strip())
        self.status.set("已复制完整 PDF 路径。")

    def _open_pdf_folder(self):
        if self.closed or self.busy or not self.pdf.get().strip():
            return
        try:
            folder = Path(self.pdf.get().strip()).expanduser().absolute().parent
            if not folder.is_dir():
                raise ValueError("PDF 所在文件夹不存在。")
            os.startfile(str(folder))
        except (OSError, ValueError) as error:
            self._error(error)

    def _focus_input(self, entry):
        if not self.closed and not self.busy and self._apply_auto(report=False):
            if self._welcome.winfo_manager():
                self._browse_before_draft = True
                self._apply_focus_mode(persist=False)
            if entry is self.search_entry and self._filter_toggle is not None and not self._editor_filters.winfo_manager():
                self._toggle_filters()
            entry.focus_set()
            entry.select_range(0, "end")
        return "break"

    def focus_search(self):
        return self._focus_input(self.search_entry)

    def _toggle_filters(self):
        if self._editor_filters.winfo_manager():
            self._editor_filters.pack_forget()
            self._filter_toggle.state(["!selected"])
            self._filter_toggle.focus_set()
        else:
            self._editor_filters.pack(after=self._editor_tools, fill="x", pady=(0, 2))
            self._filter_toggle.state(["selected"])
            self.search_entry.focus_set()
        self._show_filter_scope()
        self._queue_fit_edit_aux()

    def _show_filter_scope(self):
        if self._filter_toggle is None:
            return
        query, mode = self._applied_filter or ("", "全部")
        query = query.strip()
        active = self._filter_active and self.draft is not None
        caption = "查找与筛选"
        if active and not self._editor_filters.winfo_manager():
            short_title = query if len(query) <= 5 else query[:4] + "…"
            caption = f"「{short_title}」" if query else mode
        if self._filter_toggle.cget("text") != caption:
            self._filter_toggle.configure(text=caption)
        criteria = [part for part in (f"标题含「{query}」" if query else "", mode if mode != "全部" else "") if part]
        if mode == "校对疑点" and self._lane_return and self._lane_return[1] != "全部":
            criteria.append(self._lane_return[1])
        self._filter_tip.text = "当前筛选：" + " · ".join(criteria) if active and criteria else "按标题或状态筛选目录，或切换表格与目录树。"

    def focus_page(self):
        return self._focus_input(self.preview_page_entry)

    def _edit_title_shortcut(self, _event=None):
        if not self.closed and not self.busy and self.draft is not None:
            self._context_edit_title()
        return "break"

    def _update_empty_directory(self):
        if self.tree.get_children():
            self.empty_directory.place_forget()
            self.clear_filter_button.place_forget()
            if self._filter_active:
                self.clear_results_button.grid()
            else:
                self.clear_results_button.grid_remove()
        else:
            self.clear_results_button.grid_remove()
            if self.draft is None:
                text = "拖入 PDF 开始识别目录\n也可以同时拖入已有 JSON"
            elif not self.draft.entries:
                text = "目录还没有条目"
            else:
                text = "没有匹配的目录项"
                self.empty_directory.configure(text=text)
                self.empty_directory.place(relx=.5, rely=.35, anchor="s")
                self.clear_filter_button.place(relx=.5, rely=.35, y=6, anchor="n")
                return
            self.clear_filter_button.place_forget()
            self.empty_directory.configure(text=text)
            self.empty_directory.place(relx=.5, rely=.35, anchor="center")

    def _show_preview_hint(self, text, *, repair=False):
        self._clear_repair_action()
        self._mark_page_view(None)
        self.empty_preview.configure(text=text)
        self.empty_preview.place(relx=0.5, rely=0.35, anchor="s" if repair else "center")
        if repair:
            self.repair_targets_button.place(relx=.5, rely=.35, y=8, anchor="n")

    def _clear_repair_action(self):
        if self._repair_requested is not None:
            self._canvas_frame.rowconfigure(2, minsize=0)
            self._repair_requested = None
        self.repair_targets_button.place_forget()

    def _offer_repair_action(self, entry):
        # Enter on an unresolved row must leave the ordinary repair action
        # available, even when the preview also shows a provisional destination.
        if self.empty_preview.winfo_manager() and self.repair_targets_button.winfo_manager():
            return
        self._repair_requested = entry
        height = self.repair_targets_button.winfo_reqheight()
        self._canvas_frame.rowconfigure(2, minsize=height + 6)
        self.repair_targets_button.place(relx=.5, rely=1, y=-3, anchor="s")

    def _use_displayed_page(self):
        from toc_generation import neighbouring_target
        index = self._index()
        page = self._displayed_page
        if (self.closed or self.busy or self.draft is None or index is None or page is None
                or self._displayed_token != self._render_token or len(self.tree.selection()) != 1
                or self._dirty_fields or self._inline is not None or self.preview_page.get().strip() != str(page)
                or self._candidate_anchor or self._page_view_button(page) is self._source_button
                or not self._suggested_page or self._suggested_page[0] is not self.draft.entries[index]
                or self._suggested_page[1] != neighbouring_target(self.draft, index)):
            self.status.set("当前页或选择已变化，请重新选择待定位的条目。")
            return
        try:
            self._same_pdf()
            if (self._preview_key is None or pdf_identity(self._pdf_path()) != self._preview_key[0]
                    or self._draft_identity not in (None, self._preview_key[0][1:])):
                raise ValueError("PDF 已变化，请重新载入后核对。")
        except (ValueError, OSError) as error:
            self.status.set(str(error))
            return
        self._set_destination(index, page, None)
        self.status.set(f"已将此项定位到 PDF 第 {page} 页，尚未写入。可撤销。")
        self.tree.focus_set()

    def _show_missing_target(self):
        from toc_generation import neighbouring_target
        index = self._index()
        suggestion = neighbouring_target(self.draft, index)
        if suggestion:
            self._suggested_page = self.draft.entries[index], suggestion
            self._preview_kind = "target"
            self.preview_page.set(str(suggestion))
            self.show_page(reuse=True)
            return
        self._suggested_page = None
        self._clear_unlinked_preview()
        self._show_preview_hint("此项尚无有效的目标页", repair=True)
        self.preview_status.set("可批量定位；也可填写本项的 PDF 实际页。")

    def _clear_unlinked_preview(self):
        self._capture_page_position()
        self._visit_request = None
        self._render_token += 1
        self._displayed_token = self._displayed_page = self._displayed_pdf = self._photo = None
        self.preview_page.set("")
        self.canvas.delete("all")
        self.canvas.configure(scrollregion=(0, 0, 0, 0))

    def _hide_preview_hint(self):
        self.empty_preview.place_forget()
        index = self._index() if self._repair_requested is not None else None
        if (index is None or self.draft.entries[index] is not self._repair_requested
                or valid_target(self._repair_requested, self.draft.page_count)):
            self._clear_repair_action()

    def _build_context_menu(self):
        self.context_menu = tk.Menu(self.tree, tearoff=False, postcommand=self._update_context_menu)
        self.context_menu.add_command(label="确认所选并下一项", accelerator="Enter",
                                      command=lambda: self._context_action(self.confirm_selected))
        self.context_menu.add_command(label="编辑标题", command=lambda: self._context_action(self._context_edit_title))
        locate = self.context_location_menu = menu_group(self.context_menu, "定位")
        locate.add_command(label="查看目标页", command=lambda: self._context_action(self._context_target))
        locate.add_command(label="原目录行", command=lambda: self._context_action(self.show_source))
        items = self.context_edit_menu = menu_group(self.context_menu, "整理条目")
        items.add_command(label="上移", command=lambda: self._context_action(lambda: self.move_entry(-1)))
        items.add_command(label="下移", command=lambda: self._context_action(lambda: self.move_entry(1)))
        items.add_separator()
        items.add_command(label="删除所选目录项", accelerator="Delete", command=lambda: self._context_action(self.delete_entry))
        select = self.context_selection_menu = menu_group(self.context_menu, "选择与展开")
        select.add_command(label="全选当前目录项", accelerator="Ctrl+A",
                                      command=lambda: self._context_action(self.select_all_entries))
        select.add_command(label="清除选中", accelerator="Esc",
                                      command=lambda: self._context_action(self.clear_selection))
        select.add_command(label="展开所选或全部目录", accelerator="+",
                                      command=lambda: self._context_action(lambda: self.set_selected_expanded(True)))
        select.add_command(label="折叠所选或全部目录", accelerator="−",
                                      command=lambda: self._context_action(lambda: self.set_selected_expanded(False)))

    def _update_context_menu(self):
        available = not self.closed and not self.busy and self.draft is not None
        selected = available and bool(self.tree.selection())
        for menu, labels in ((self.context_menu, ("确认所选并下一项", "编辑标题", "整理条目", "定位")),
                             (self.context_edit_menu, ("删除所选目录项", "上移", "下移")),
                             (self.context_location_menu, ("原目录行",)), (self.context_selection_menu, ("清除选中",))):
            for label in labels:
                menu.entryconfigure(label, state="normal" if selected else "disabled")
        index = self._index() if selected else None
        target = index is not None and valid_target(self.draft.entries[index], self.draft.page_count)
        self.context_location_menu.entryconfigure("查看目标页", state="normal" if target else "disabled")
        self.context_selection_menu.entryconfigure("全选当前目录项", state="normal" if available and self._visible_indices else "disabled")
        tree = available and self.view_mode.get() == "目录树" and bool(self.tree.get_children())
        for label in ("展开所选或全部目录", "折叠所选或全部目录"):
            self.context_selection_menu.entryconfigure(label, state="normal" if tree else "disabled")

    def _show_context_menu(self, event):
        if self.closed or self.busy or self.draft is None:
            return "break"
        if getattr(event, "num", None) == 3:
            row = self.tree.identify_row(event.y)
            if not row:
                return "break"
            if self._inline is not None:
                if not self._apply_auto(report=False):
                    return "break"
                self._close_inline()
            if row not in self.tree.selection():
                if not self._apply_auto(report=False):
                    return "break"
                self._close_inline()
                self.tree.selection_set(row)
                self.tree.focus(row)
                self._selected()
            x, y = event.x_root, event.y_root
        else:
            box = self.tree.bbox(self.tree.focus()) if self.tree.focus() else None
            x = self.tree.winfo_rootx() + 12
            y = self.tree.winfo_rooty() + (box[1] + box[3] if box else 12)
        self.tree.focus_set()
        self._update_context_menu()
        try:
            self.context_menu.tk_popup(x, y)
        finally:
            self.context_menu.grab_release()
        return "break"

    def _context_action(self, operation):
        if not self.closed and not self.busy and self.draft is not None:
            operation()

    def _context_edit_title(self):
        index = self._index()
        if index is None:
            return
        row = str(index)
        self.tree.see(row)
        column = "#0" if self.view_mode.get() == "目录树" else "title"
        box = self.tree.bbox(row, column)
        if box:
            left, right = max(0, box[0]), min(self.tree.winfo_width(), box[0] + box[2])
            if right > left:
                event = tk.Event()
                event.x, event.y = (left + right) // 2, box[1] + box[3] // 2
                self._inline_edit(event)
                return
        self._show_fields(True)
        self._title_entry.focus_set()
        self._title_entry.select_range(0, "end")

    def _update_location_menu(self):
        index = self._index()
        available = not self.busy and index is not None and valid_target(self.draft.entries[index], self.draft.page_count)
        menu = self.preview_location_menu
        menu.entryconfigure("回到所选目标页", state="normal" if available else "disabled")
        missing = self.draft and any(not e.confirmed and not valid_target(e, self.draft.page_count)
                                     for e in self.draft.entries)
        menu.entryconfigure("补全缺失目标页", state="normal" if missing and not self.busy else "disabled")
        entry = self.draft.entries[index] if index is not None else None
        ready = (not self.busy and self._displayed_page is not None and self._displayed_token == self._render_token)
        for label, enabled in (("点击页面设置书签落点", ready and entry),
                               ("移除页内落点", not self.busy and entry and entry.target_point is not None),
                               ("用当前页校准本段…", ready and entry and entry.printed_page is not None),
                               ("阅读器页标…", not self.busy and self.draft is not None)):
            self.destination_menu.entryconfigure(label, state="normal" if enabled else "disabled")

    def _context_target(self):
        index = self._index()
        if not self.busy and index is not None and valid_target(self.draft.entries[index], self.draft.page_count):
            self._preview_kind = "target"
            self.preview_page.set(str(self.draft.entries[index].pdf_page))
            if self._candidate_anchor:
                self._clear_comparison_point()
                self._update_source_crop()
            self._reveal_target_point = True
            self.show_page(reuse=True)
        elif not self.busy and index is not None:
            self._show_missing_target()
        elif not self.busy:
            self.preview_status.set("请先选中目标 PDF 页已确定的目录项。")

    def _history_state(self):
        sources, metadata = [], []
        for entry in self.draft.entries:
            record = self._numbering_sources.get(id(entry))
            sources.append(record[1] if record else None)
            metadata.append([record[2], record[3]] if record else None)
        return snapshot_state(self.draft, numbering_sources=sources,
                              options={"section_style": self.section_style.get(), "numbering_meta": metadata,
                                       "loaded_json": str(self._loaded_json or ""),
                                       "entry_tokens": [self._entry_token(entry) for entry in self.draft.entries],
                                       "deleted_rows": [list(row) for row in sorted(self._deleted_rows, key=str)],
                                       "manual_tokens": sorted(self._manual_tokens)})

    def _remember(self, *, view_before=None):
        if self.draft is not None and not self._replaying:
            if self.history.record(self._history_state(), view_before=view_before):
                if self._last_comparison and "recognition" not in self._review_windows:
                    self._last_comparison["adopted"].clear()
                self._set_save_problem()
                self._schedule_draft()

    def _schedule_draft(self):
        if self._autosave_after is not None:
            self.window.after_cancel(self._autosave_after)
            self._autosave_after = None
        if self.store and self.auto_save.get() and self.draft is not None and not self.closed and not self._autosave_blocked:
            self._autosave_after = self.window.after(1200, self._autosave)

    def _autosave(self):
        self._autosave_after = None
        if self.busy:
            self._schedule_draft()
        else:
            self.save_draft(report=False)

    def save_draft(self, report=True):
        if self.closed or self.busy or self.draft is None:
            return False
        if self.store is None or self._autosave_blocked and not report:
            if report:
                self._error("草稿暂存未启用，或原恢复文件需要保留；当前内容未覆盖恢复文件。")
            return False
        try:
            self._same_pdf()
            stat = Path(self.draft.pdf_path).stat()
            if self._draft_identity is not None and (stat.st_size, stat.st_mtime_ns) != self._draft_identity:
                raise ValueError("PDF 已变化，旧恢复文件保持不变；请重新识别或导入当前 PDF 后再暂存。")
            self._apply_auto(report=False)
            saved_state = self._history_state()
            state = {**saved_state, "options": dict(saved_state["options"])}
            state["options"].update({"selection": self._index(), "page": self.preview_page.get(),
                                     "column_mode": COLUMN_MODES[self.column_mode.get()],
                                     "scale": max(.5, self._preview_scale), "regions": {str(k): v for k, v in self.page_regions.items()},
                                     "preview_kind": self._preview_kind,
                                     "auto_source_width": self._auto_source_width,
                                     "view_center": ([max(0, min(1, self.canvas.canvasx(self.canvas.winfo_width() // 2) / self._photo.width())),
                                                      max(0, min(1, self.canvas.canvasy(self.canvas.winfo_height() // 2) / self._photo.height()))]
                                                     if self._photo is not None else None),
                                     "view": self.view_mode.get(),
                                     "raw_fields": {"level": self.level.get(), "title": self.title.get(),
                                                    "printed": self.printed.get(), "target": self.target.get(),
                                                    "confirmed": self.confirmed.get()}})
            try:
                path = self.store.save(self.draft.pdf_path, state)
            except ValueError:
                if not report or not self.store.exists(self.draft.pdf_path):
                    raise
                if not messagebox.askyesno("保留旧恢复文件", "原恢复文件损坏或对应旧版 PDF。是否先保留一份完整副本，再暂存当前草稿？", parent=self.window):
                    return False
                self.store.archive(self.draft.pdf_path)
                path = self.store.save(self.draft.pdf_path, state, replace_invalid=True)
            self._autosave_blocked = False
            self._saved_state = saved_state
            if self._recognizing_book is None:
                self._mark_review(remember_draft=True)
            self._set_draft_status("草稿已暂存", path)
            return True
        except (ValueError, OSError) as error:
            self._set_draft_status(f"草稿未暂存：{error}", error=True)
            if report:
                self._error(error)
            return False

    def _restore_model(self, state, *, keep_comparison=False):
        draft, sources, options = restore_state(state)
        metadata = options.get("numbering_meta", [None] * len(draft.entries))
        if (not isinstance(metadata, list) or len(metadata) != len(draft.entries)
                or any(item is not None and (not isinstance(item, list) or len(item) != 2
                       or not isinstance(item[0], str) or type(item[1]) is not int or not 1 <= item[1] <= 20) for item in metadata)):
            raise ValueError("草稿的编号来源记录无效。")
        selection = options.get("selection")
        if selection is not None and (type(selection) is not int or not 0 <= selection < len(draft.entries)):
            raise ValueError("草稿的选中条目无效。")
        raw = options.get("raw_fields", {})
        if (not isinstance(raw, dict) or set(raw) - {"level", "title", "printed", "target", "confirmed"}
                or any(not isinstance(value, str) for key, value in raw.items() if key != "confirmed")
                or "confirmed" in raw and type(raw["confirmed"]) is not bool):
            raise ValueError("草稿的未完成输入无效。")
        regions = options.get("regions", {})
        if not isinstance(regions, dict) or any(not str(key).isdigit() for key in regions):
            raise ValueError("草稿的识别区域无效。")
        _page_regions({int(key): value for key, value in regions.items()}, draft.page_count)
        if options.get("view", "详细表格") not in ("详细表格", "目录树"):
            raise ValueError("草稿的显示方式无效。")
        scale = options.get("scale", 1.0)
        if type(scale) not in (int, float) or not 0.5 <= scale <= 3.0:
            raise ValueError("草稿的缩放比例无效。")
        loaded = options.get("loaded_json", "")
        if not isinstance(loaded, str) or loaded and not Path(loaded).is_absolute():
            raise ValueError("草稿的正式 JSON 路径无效。")
        if options.get("section_style", self.section_style.get()) not in SECTION_STYLES:
            raise ValueError("草稿的节编号方式无效。")
        if "column_mode" in options and options["column_mode"] not in COLUMN_MODES.values():
            raise ValueError("草稿的目录栏数无效。")
        if "page" in options and not isinstance(options["page"], str):
            raise ValueError("草稿的查看页码无效。")
        center = options.get("view_center")
        if center is not None and (not isinstance(center, list) or len(center) != 2
                or any(type(value) not in (int, float) or not 0 <= value <= 1 for value in center)):
            raise ValueError("草稿的预览位置无效。")
        if options.get("preview_kind", "target") not in ("target", "source", "toc"):
            raise ValueError("草稿的预览方式无效。")
        tokens = options.get("entry_tokens")
        if tokens is not None and (not isinstance(tokens, list) or len(tokens) != len(draft.entries)
                or any(not isinstance(token, str) or not token for token in tokens)
                or len(set(tokens)) != len(tokens)):
            raise ValueError("草稿的条目标识无效。")
        manual = options.get("manual_tokens", [])
        if not isinstance(manual, list) or any(not isinstance(token, str) for token in manual):
            raise ValueError("草稿的手工修改记录无效。")
        reset = options.get("reset_tokens", [])
        if not isinstance(reset, list) or any(not isinstance(token, str) for token in reset):
            raise ValueError("草稿的页内落点记录无效。")
        deleted = options.get("deleted_rows", [])
        if not isinstance(deleted, list) or any(not isinstance(row, list) or len(row) != 3
                or not isinstance(row[0], str) or any(v is not None and type(v) is not int for v in row[1:])
                for row in deleted):
            raise ValueError("草稿的删除记录无效。")
        # Validate all metadata before replacing live edits.
        stat = Path(draft.pdf_path).stat()
        self._cancel_outline_read()
        self._discard_candidate_view(keep_comparison=keep_comparison)
        self.draft = draft
        self._entry_tokens = {id(entry): (entry, token) for entry, token in zip(draft.entries, tokens or [])}
        # Earlier 3.0 trials stored explicit whole-page destinations by transient token.
        if reset:
            cleared = set(reset)
            for entry, token in zip(draft.entries, tokens or []):
                if token in cleared and entry.target_point is None:
                    entry.reset_point = True
        self._deleted_rows = set(map(tuple, deleted))
        self._manual_tokens = set(manual)
        self._draft_identity = (stat.st_size, stat.st_mtime_ns)
        self._numbering_sources = {}
        for index, (entry, source) in enumerate(zip(draft.entries, sources)):
            if source is not None:
                previous = metadata[index] if index < len(metadata) and metadata[index] is not None else [entry.title, entry.level]
                self._numbering_sources[id(entry)] = [entry, source, previous[0], previous[1]]
        style = options.get("section_style", self.section_style.get())
        if style in SECTION_STYLES:
            self.section_style.set(style)
            self._section_style_label = style
        self._load_mapping()
        return options

    def restore_draft(self):
        if self.closed or self.busy or self.store is None:
            return False
        try:
            pdf = self._pdf_path()
            state = self.store.load(pdf)
            first_load = self.draft is None
            self._replaying = True
            options = self._restore_model(state)
            if "column_mode" in options:
                self.column_mode.set(label_for(COLUMN_MODES, options["column_mode"]))
            self._loaded_json = Path(options["loaded_json"]) if options.get("loaded_json") else None
            self.page_regions = {int(k): value for k, value in options.get("regions", {}).items()}
            if options.get("view") in ("目录树", "详细表格"):
                self.view_mode.set(options["view"])
            # Raw unfinished inputs belong to the saved selection, which must
            # remain visible even when the current session has an active filter.
            self.search_text.set("")
            self.filter_mode.set("全部")
            self._refresh(options.get("selection"))
            # Selecting the row can switch to its target. Restore the saved
            # view after that switch so its scale belongs to the saved page.
            scale = options.get("scale", 1.0)
            if type(scale) in (float, int) and 0.5 <= scale <= 3.0:
                self._preview_scale = scale
                self._auto_source_width = (self.output_host is not None and
                                           options.get("auto_source_width", scale == 1.0) is True)
                self.preview_zoom.set(f"{scale:.0%}")
            raw = options.get("raw_fields", {}) if options.get("selection") is not None else {}
            self._loading_fields = True
            for name, variable in (("level", self.level), ("title", self.title), ("printed", self.printed), ("target", self.target), ("confirmed", self.confirmed)):
                if name in raw:
                    variable.set(raw[name])
            self._loading_fields = False
            self._dirty_fields = bool(raw)
            if raw and self._validate_fields():
                self._show_fields(True)
            if options.get("page"):
                self.preview_page.set(options["page"])
                self._preview_kind = options.get("preview_kind", "target")
                self._preview_center = options.get("view_center")
                if self._auto_source_width and self._page_view_button(int(options["page"])) is self._source_button:
                    self._preview_scale = self._source_scale()
                    self.preview_zoom.set(f"{self._preview_scale:.0%}")
                self.show_page(keep_view=True)
            self._saved_state = self._history_state()
            self.history.reset(self._saved_state)
            if first_load:
                self._fold_loaded_source()
            self._autosave_blocked = False
            self._update_save_location()
            self._set_save_problem()
            message = "已恢复草稿和上次的校对位置。" if options.get("selection") is not None else "已恢复本书草稿。"
            self._mark_review()
            self.status.set("选择目录项可核对标题和目标页。")
            self._set_draft_status(message, self.store.path_for(pdf))
            return True
        except (ValueError, OSError, KeyError, TypeError, BookmarkError) as error:
            self._autosave_blocked = True
            self._error(f"无法恢复草稿，原恢复文件已保留：{error}")
            return False
        finally:
            self._replaying = False
            self._loading_fields = False

    def _history_step(self, redo=False):
        if self.closed or self.busy or self.draft is None or not self._apply_auto(report=True):
            return "break"
        state = self.history.redo() if redo else self.history.undo()
        if state is None:
            return "break"
        self._replaying = True
        try:
            previous_source = self._loaded_json
            options = self._restore_model(state, keep_comparison=True)
            if "loaded_json" in options:
                self._loaded_json = Path(options["loaded_json"]) if options["loaded_json"] else None
                # Follow the source across undo/redo without erasing a separately typed path.
                if self._loaded_json != previous_source and self.json.get() == str(previous_source or ""):
                    self.json.set(str(self._loaded_json or ""))
                self._update_save_location()
            view = self.history.review_view if not redo else None
            if view:
                search, mode, selected, focus, x, y = view
                self.search_text.set(search)
                self.filter_mode.set(mode)
                self._refresh(selected, record=False)
                if focus and self.tree.exists(focus):
                    self.tree.focus(focus)
                self.tree.xview_moveto(x)
                self.tree.yview_moveto(y)
            else:
                self._refresh()
            self._set_save_problem()
            self.status.set("已重做。" if redo else "已撤销；条目、页码与确认状态一并恢复。")
        finally:
            self._replaying = False
        self._schedule_draft()
        return "break"

    def undo(self):
        return self._history_step()

    def redo(self):
        return self._history_step(redo=True)

    def _cancel_title_search(self):
        if self._search_after is not None:
            self.window.after_cancel(self._search_after)
            self._search_after = None

    def _queue_title_search(self, *_args):
        self._cancel_title_search()
        if self.draft is not None and not self.closed and not self.busy:
            self._search_after = self.window.after(180, self._apply_title_search)

    def _apply_title_search(self):
        self._search_after = None
        if (self.draft is not None and not self.closed and not self.busy
                and self._applied_filter != (self.search_text.get(), self.filter_mode.get())
                and self._apply_auto(report=False)):
            self._refresh(record=False, fallback=self._applied_filter is not None)

    def _sync_filter_scope(self):
        if self._applied_filter != (self.search_text.get(), self.filter_mode.get()) or self._issue_refresh_after is not None:
            selected = [int(iid) for iid in self.tree.selection()]
            self._refresh(selected, record=False, fallback=False)

    def _matching_selection(self):
        self._sync_filter_scope()
        return sorted(int(iid) for iid in self.tree.selection() if int(iid) in self._visible_indices)

    def _filter_changed(self, _event=None):
        self._cancel_title_search()
        if not self.busy and self.draft is not None and self._apply_auto(report=True):
            self._refresh(record=False)
        return "break"

    def _clear_search_key(self, _event=None):
        if self._filter_active or self.search_text.get() or self.filter_mode.get() != "全部":
            self.clear_filters()
            return "break"
        if self._filter_toggle is not None and self._editor_filters.winfo_manager():
            self._toggle_filters()
            return "break"

    def clear_filters(self):
        if self.closed or self.busy or self.draft is None or not self._apply_auto(report=True):
            return
        self.search_text.set("")
        self.filter_mode.set("全部")
        self._refresh(record=False)
        (self.search_entry if self._editor_filters.winfo_manager() else self.tree).focus_set()

    def _view_changed(self, _event=None):
        self._filter_changed()

    def _matches(self, entry, query, mode):
        if query and query not in entry.title.casefold():
            return False
        return (mode == "全部" or mode == "校对疑点" and id(entry) in self._review_reasons
                or mode == "待确认" and not entry.confirmed
                or mode == "低可信" and ("低" in entry.confidence or entry.confidence == "待确认")
                or mode == "未知页码" and not valid_target(entry, self.draft.page_count))

    def _tracks_confirmations(self):
        return self.recognition_profile.require_confirmation or self.filter_mode.get() == "待确认"

    def _next_review_item(self):
        if self._tracks_confirmations():
            self.next_pending()
        else:
            self.next_issue()

    def next_pending(self):
        if self.busy or self.draft is None or not self._apply_auto(report=True):
            return
        if self._search_after is not None:
            self._refresh(record=False)
        current = self._index()
        count = len(self.draft.entries)
        for step in range(1, count + 1):
            index = ((current if current is not None else -1) + step) % count
            if index in self._visible_indices and not self.draft.entries[index].confirmed:
                self.tree.selection_set(str(index))
                self.tree.focus(str(index))
                self.tree.see(str(index))
                self._selected()
                self.tree.focus_set()
                return
        self.status.set("当前筛选范围没有待核对项。可切换“全部”继续查看。")

    def confirm_selected(self, _event=None):
        if self.closed or self.busy or self.draft is None:
            return "break"
        if not self._apply_auto(report=True):
            return "break"
        indices = self._matching_selection()
        if not indices:
            return "break"
        try:
            self._same_pdf()
            missing = [index for index in indices if not valid_target(self.draft.entries[index], self.draft.page_count)]
            if missing:
                self._show_fields(True)
                self.tree.focus(str(missing[0]))
                self.tree.see(str(missing[0]))
                self._selected()
                self._offer_repair_action(self.draft.entries[missing[0]])
                message = f"所选 {len(missing)} 项还需定位。可用「补全缺失目标页」或填写 PDF 实际页，再按 Enter 确认。"
                self._target_notice = self.tree.selection(), message
                self.status.set(message)
                return "break"
            if any(not self.draft.entries[index].title.strip() for index in indices):
                self._show_fields(True)
                raise ValueError("所选目录中有空标题，请先填写；本次未确认所选项。")
            for index in indices:
                self.draft.entries[index].confirmed = True
            count = len(self.draft.entries)
            following = ((indices[-1] + step) % count for step in range(1, count + 1))
            query = self.search_text.get().strip().casefold()
            mode = self.filter_mode.get()
            target = next((index for index in following if not self.draft.entries[index].confirmed
                           and self._matches(self.draft.entries[index], query, mode)), None)
            if mode == "校对疑点" or mode in ("待确认", "低可信") and self._applied_filter != (self.search_text.get(), mode):
                self._refresh(target if target is not None else indices)
            else:
                old_row = self.tree.bbox(str(self._index())) if mode == "待确认" else ()
                if mode == "待确认":
                    self._visible_indices.difference_update(indices)
                for index in reversed(indices):
                    iid = str(index)
                    if not self.tree.exists(iid):
                        continue
                    self.tree.item(iid, values=self._row_values(self.draft.entries[index]), tags=self._row_tags(index))
                    # A filtered parent stays as context until its last visible child goes.
                    while mode == "待确认" and iid and int(iid) not in self._visible_indices and not self.tree.get_children(iid):
                        parent = self.tree.parent(iid)
                        self.tree.delete(iid)
                        self._tree_rows.pop(iid, None)
                        iid = parent
                self._editing_index = None
                self._dirty_fields = False
                self.confirmed.set(True)
                if target is not None:
                    self.tree.selection_set(str(target))
                    self.tree.focus(str(target))
                    self.tree.see(str(target))
                    new_row = self.tree.bbox(str(target))
                    if old_row and new_row and new_row[3]:
                        self.tree.yview_scroll(round((new_row[1] - old_row[1]) / new_row[3]), "units")
                if self._index() is None:
                    self._clear_fields()
                else:
                    self._selected()
                self._update_empty_directory()
                self._update_summary()
                self._remember()
            self.status.set(f"已确认所选 {len(indices)} 项；" + (
                "已跳到下一待核对项。" if target is not None else
                "当前筛选范围没有待核对项。可切换“全部”继续查看。"))
        except (ValueError, OSError) as error:
            self._error(error)
        return "break"

    def _toggle_advanced(self):
        if self.advanced_open.get():
            self.mapping_tabs.pack(in_=self._edit_inner, fill="x", pady=(0, 6), before=self._edit_content)
        else:
            self._remap_manual.set(False)
            self.mapping_tabs.pack_forget()
        self._edit_scroll.yview_moveto(0)
        self._fit_edit_aux()

    def _source_tab_changed(self, _event=None):
        mode = ("generate", "edit")[self.source_tabs.index("current")]
        if mode == self.mode:
            return
        if self.busy:
            self.source_tabs.select(1 if self.mode == "edit" else 0)
            return
        if not self._apply_auto(report=False):
            self.source_tabs.select(1 if self.mode == "edit" else 0)
            return
        if self._import_after is not None:
            self.window.after_cancel(self._import_after)
            self._import_after = None
        self._cancel_outline_read()
        self.mode = mode
        if self.draft is not None:
            self.status.set("当前目录已保留。可继续编辑；点击识别或载入会用新结果替换当前目录。")
        elif mode == "edit" and self.pdf.get().strip() and self.json.get().strip():
            self.import_json()
        else:
            self.status.set("拖入 PDF 或点击浏览后识别目录。" if mode == "generate" else
                            "拖入对应 PDF 和目录 JSON，文件齐全后自动载入；也可浏览选择。")

    def _already_editing(self, value):
        if self.draft is None or document_path(value) != document_path(self.draft.pdf_path):
            return False
        try:
            stat = Path(value).stat()
        except OSError:
            return False
        if self._draft_identity != (stat.st_size, stat.st_mtime_ns):
            return False
        self._register_book(force=True)
        return True

    def _set_pdf(self, value, *, book_id=None):
        if not self._apply_auto(report=False):
            return False
        if self.draft is not None and self.store is not None:
            if not self.save_draft(report=False) and self._saved_state != self._history_state():
                self.status.set("切换已暂停。请在「更多校对 → 草稿与历史」暂存当前修改，或先另存目录 JSON。")
                return False
        self._cancel_book_tasks()
        self._close_write_sheet()
        self._browse_before_draft = False
        self._pending_document_result = None
        different_book = self.pdf.get().strip() and document_path(value) != document_path(self.pdf.get())
        if different_book:
            if self.output_host is not None:
                self._auto_source_width = True
            if self._visit_document is not None:
                for namespace in ("preview", "source_crop"):
                    self.session_cache.invalidate(self._visit_document, namespace)
            self.json.set("")
            self.start.set("")
            self.end.set("")
            self._book_rules_open.set(False)
            self._use_default_rules()
        self._cancel_edit_timer()
        self._editing_index = None
        self.book_workspace.review_progress(self._book_id, None)
        self._displayed_review_state = None
        self.pdf.set(str(document_path(value)))
        if book_id is None:
            self._register_book(force=True)
        else:
            self._registered_pdf, self._registered_json = self.pdf.get(), ""
            self._book_id = book_id
            self.book_workspace.set_current_book(book_id)
        self._discard_candidate_view()
        self._hide_chapter_index()
        self._cancel_level_drag()
        self.draft = self._loaded_json = None
        self.history = UndoHistory(limit=self.history.limit)
        self._entry_tokens.clear()
        self._tree_rows.clear()
        self._deleted_rows.clear()
        self._manual_tokens.clear()
        self._review_reasons.clear()
        self._suggested_page = None
        self._repair_rows.clear()
        self._leave_issue_lane()
        self._summary_counts = None
        self._saved_state = None
        self._draft_identity = None
        if different_book:
            self._cancel_title_search()
            self._cancel_issue_refresh()
            self.search_text.set("")
            self.filter_mode.set("全部")
            self._applied_filter = self._browse_context = None
            self._filter_active = False
        self._visible_indices.clear()
        self._show_filter_scope()
        self._numbering_sources.clear()
        self.page_regions.clear()
        self._autosave_blocked = False
        self.tree.delete(*self.tree.get_children())
        self.canvas.delete("all")
        self._update_empty_directory()
        self._show_preview_hint("选择目录项查看目标页\n滚轮浏览 · Ctrl+滚轮缩放")
        self._photo = None
        self._cancel_zoom()
        self._zoom_anchor = self._preview_key = None
        self._wheel.remainder = 0
        self._page_visits.clear()
        self._visit_index = -1
        self._visit_document = self._visit_request = None
        self._update_page_forward()
        self._preview_center = None
        self._render_token += 1
        self._clear_fields()
        self.summary.set("载入目录后开始校对")
        self._summary_tip.text = ""
        self.review_progress.set_count(None, 0, 0)
        self.review_progress.grid_remove()
        self.shortcut_hint.pack_forget()
        self._source_expanded = True
        self._apply_focus_mode(persist=False)
        self._update_review_actions()
        self.preview_status.set("只读预览 · 选择目录项查看目标页")
        self._update_save_location()
        return True

    def _choose_pdf(self):
        paths = filedialog.askopenfilenames(parent=self.window, title="选择 PDF（可多选）", filetypes=[("PDF", "*.pdf")])
        if len(paths) > 1:
            self.book_workspace.add_paths(paths, reveal=True)
            return
        if paths:
            value = paths[0]
            if self._already_editing(value):
                return
            if not self._set_pdf(value):
                self.book_workspace.register([(value, None)])
                return
            self._open_pdf_source(resume=True)

    def _choose_json(self):
        value = filedialog.askopenfilename(parent=self.window, title="选择目录 JSON", filetypes=[("JSON", "*.json")])
        if value:
            self.json.set(value)
            if self.mode == "edit" and self.pdf.get().strip():
                self.import_json()

    def _register_drop(self):
        if not self.window.tk.call("info", "commands", "tkdnd::drop_target"):
            return
        pending = [self.window]
        while pending:
            widget = pending.pop()
            if hasattr(widget, "drop_target_register"):
                widget.drop_target_register(DND_FILES)
                widget.dnd_bind("<<Drop>>", self._on_drop)
            pending.extend(widget.winfo_children())

    def _on_drop(self, event):
        if self.closed:
            return REFUSE_DROP
        return COPY if self._handle_drop_paths(self.window.tk.splitlist(event.data)) else REFUSE_DROP

    def _handle_drop_paths(self, paths):
        if self.closed:
            return False
        incoming = dict.fromkeys(document_path(path) for path in paths)
        if self.output_host is not None and any(path.is_dir() for path in incoming):
            return self.output_host.queue_dropped_files(incoming)
        pdfs = [path for path in incoming if path.is_file() and path.suffix.lower() == ".pdf"]
        jsons = [path for path in incoming if path.is_file() and path.suffix.lower() == ".json"]
        if self.busy or len(pdfs) > 1 or len(jsons) > 1:
            if pdfs and self.book_workspace.add_paths(incoming, reveal=not self.busy):
                return True
            if not self.busy:
                self.status.set("请同时拖入这些目录 JSON 对应的 PDF，以便逐本配对。")
            return False
        if not pdfs and not jsons:
            self.status.set("请拖入 PDF 或目录 JSON 文件。文件夹和批量文件可拖到主窗口。")
            return False
        if pdfs and not jsons and self._already_editing(pdfs[0]):
            return True
        if not self._apply_auto(report=False):
            return self.book_workspace.add_paths(incoming) if pdfs else False
        if pdfs:
            if not self._set_pdf(pdfs[0]):
                self.book_workspace.register([(pdfs[0], jsons[0] if jsons else None)])
                return False
            if not jsons:
                self._open_pdf_source(resume=True)
                return True
        if jsons:
            self.json.set(str(jsons[0]))
            if not self.pdf.get().strip():
                name = jsons[0].name
                suffix = next((s for s in (".ai-draft.json", ".toc.json") if name.casefold().endswith(s)), ".json")
                candidate = jsons[0].with_name(name[:-len(suffix)] + ".pdf")
                if candidate.is_file():
                    self._set_pdf(candidate)
        self.mode = "edit" if self.json.get().strip() else "generate"
        self.source_tabs.select(1 if self.mode == "edit" else 0)
        if self.mode == "edit" and self.pdf.get().strip():
            self.import_json()
        else:
            self.status.set("PDF 已加入，请点击自动识别目录。" if self.mode == "generate" else
                            "JSON 已加入，请再拖入对应 PDF 以载入并预览。")
        return True

    def _pdf_path(self):
        path = Path(self.pdf.get().strip()).expanduser()
        if not self.pdf.get().strip() or not path.is_file() or path.suffix.lower() != ".pdf":
            raise ValueError("请选择一个存在的 PDF 文件。")
        return document_path(path)

    def _same_pdf(self):
        if self.draft is None:
            raise ValueError("请先识别目录或导入目录 JSON。")
        if self._pdf_path().resolve() != Path(self.draft.pdf_path).resolve():
            raise ValueError("PDF 已改变，请重新识别或导入目录。")

    def _set_busy(self, value):
        if value:
            self._hide_chapter_index()
            self._cancel_level_drag()
        self.busy = value
        if not value:
            self._active_action = None
        for control in self._controls:
            control.configure(state="disabled" if value else "readonly" if isinstance(control, ttk.Combobox) else "normal")
        self._update_review_actions()
        self.tree.configure(selectmode="none" if value else "extended")
        self.segments.configure(state="disabled" if value else "normal")
        self.cancel_button.configure(state="normal" if value else "disabled")
        if value:
            self.cancel_button.grid()
        else:
            self.cancel_button.grid_remove()

    def _update_review_actions(self):
        state = "disabled" if self.busy or self.draft is None else "normal"
        available = state == "normal" and self.filter_mode.get() == "校对疑点"
        self._summary_label.configure(takefocus=available, cursor="hand2" if available else "")
        returning = self._lane_return and (self._lane_return[0].strip() or self._lane_return[1] != "全部")
        self.lane_button.configure(state=state, text=("返回筛选" if returning else "返回目录")
                                   if self.filter_mode.get() == "校对疑点" else "筛查疑点")
        self._update_ai_action()
        manual = self._tracks_confirmations()
        self.next_pending_button.configure(state=state, text="下一待核对" if manual else "下一疑点")
        self._next_review_tip.text = "在筛选范围内找下一项未确认条目。" if manual else "在当前范围内循环查看目录疑点。"
        self.issues_button.configure(state=state)
        if self.output_host is not None:
            output_state = "normal" if self.draft and self.draft.entries and not self.busy else "disabled"
            self.save_json_button.configure(state=output_state)
            caption = "补全并预览写入…" if self._repair_before_write() else "预览写入…"
            self.write_pdf_button.configure(text=caption, state=output_state)
        self._fit_issue_action()

    def _fit_issue_action(self, _event=None):
        width = self._editor_tools.winfo_width()
        show = self.filter_mode.get() == "校对疑点" or self.save_problem.get()
        fits = show and (width <= 1 or width >= sum(control.winfo_reqwidth() for control in self._review_commands) + 26)
        visible = bool(self.issues_button.winfo_manager())
        if fits and not visible:
            self.issues_button.grid()
        elif not fits and visible:
            self.issues_button.grid_remove()

    def _run(self, action, operation):
        if self.busy or self.closed:
            return
        if self.task_guard and self.task_guard():
            self.status.set("批量写入任务正在处理 PDF，完成后即可识别、载入或保存目录。")
            return
        if not self._apply_auto(report=False):
            return
        self._cancel_outline_read()
        self.cancel.clear()
        self._operation += 1
        token = self._operation
        self._active_action = action
        if action not in ("vision_preview", "partial", "calibration", "ai_document", "locate_missing", "write_preview", "outline_tool"):
            self._render_token += 1
        self._set_busy(True)
        if action == "draft":
            self._register_book(toc=self._pending_json)
            self._recognizing_book = self.pdf.get(), self._book_id
            self.book_workspace.mark(self.pdf.get(), "review", "载入目录中" if self._pending_json else "识别中",
                                     active=True, book_id=self._book_id)
        if action in ("saved", "write_current"):
            self.cancel_button.configure(state="disabled")
        if action == "write_current":
            self.book_workspace.mark(self.draft.pdf_path, "writing", "写入中", active=True, book_id=self._book_id)

        def work():
            try:
                value = operation()
                self.events.put((action, token, value))
            except Exception as error:
                self.events.put(("error", token, str(error)))

        try:
            self.executor.submit(work)
        except RuntimeError as error:
            self._set_busy(False)
            if action == "write_current":
                self.book_workspace.mark(self.draft.pdf_path, "writing", "写入失败", book_id=self._book_id)
            self._error(error)

    def open_book_workspace(self):
        self.book_workspace.show()

    def _register_book(self, *, toc=None, force=False):
        if toc and str(toc).casefold().endswith(".ai-draft.json"):
            toc = None
        path = self.pdf.get().strip()
        if not path or not force and path == self._registered_pdf and (not toc or str(toc) == self._registered_json):
            return
        current_id = (self._book_id if self._registered_pdf and document_path(path) == document_path(self._registered_pdf)
                      else None)
        ids = self.book_workspace.register([(path, toc)], current_id=current_id)
        if ids:
            self._registered_pdf, self._registered_json = path, str(toc or "")
            self._book_id = ids[0]
            self.book_workspace.set_current_book(self._book_id)

    @staticmethod
    def _review_state(confirmed, total):
        if confirmed and confirmed == total:
            return "已校对"
        return "校对中" if confirmed else "待校对"

    def _mark_review(self, *, remember_draft=False):
        if self.draft is not None:
            count = sum(bool(entry.confirmed) for entry in self.draft.entries)
            self.book_workspace.mark(self.draft.pdf_path, "review", self._review_state(count, len(self.draft.entries)),
                                     book_id=self._book_id, remember_draft=remember_draft,
                                     draft_index=self._index() if remember_draft else None)
            if remember_draft:
                self._recent_book = self.book_workspace.recent_draft()

    def generate(self):
        if self.busy or self.closed:
            return
        try:
            pdf = self._pdf_path()
            start = optional_page(self.start.get(), "目录起页")
            end = optional_page(self.end.get(), "目录止页")
            if end is not None and start is None:
                raise ValueError("填写目录止页时，也请填写起页。")
            if start is not None and end is not None and end < start:
                raise ValueError("目录止页不能小于起页。")
        except (ValueError, OSError, BookmarkError) as error:
            self._error(error)
            return
        self.status.set("正在读取目录。识别完成后请核对标题、层级和目标页。")
        token = self._operation + 1

        def progress(message):
            self.events.put(("progress", token, str(message)))

        self._pending_json = None
        layout = COLUMN_MODES[self.column_mode.get()]
        layout_options = {"column_mode": layout} if layout != "auto" else {}
        if self.page_regions:
            layout_options["page_regions"] = {key: dict(value) for key, value in self.page_regions.items()}
        self.recognition_timings = {}
        timings = self.recognition_timings
        self._run("draft", lambda: generate_toc(pdf, toc_start=start, toc_end=end,
                                                progress=progress, cancel=self.cancel,
                                                session_cache=self.session_cache, timings=timings, **layout_options))

    def import_json(self):
        if self.busy or self.closed:
            return
        try:
            pdf = self._pdf_path()
            toc = Path(self.json.get().strip()).expanduser()
            if not self.json.get().strip() or not toc.is_file():
                raise ValueError("请选择一个存在的目录 JSON 文件。")
        except (ValueError, OSError) as error:
            self._error(error)
            return
        self.status.set("正在载入并校验目录 JSON…")
        self._pending_json = document_path(toc)
        self._run("draft", lambda: load_draft(pdf, toc, trust_imported=False))

    def cancel_operation(self):
        if self.busy and self._active_action not in ("saved", "write_current"):
            self.cancel.set()
            self.status.set("已请求取消，当前步骤完成后停止。")
            self.cancel_button.configure(state="disabled")

    def _poll(self):
        if self._poll_after is not None:
            self.window.after_cancel(self._poll_after)
        self._poll_after = None
        if self.closed:
            return
        try:
            while True:
                action, token, value = self.events.get_nowait()
                if action == "document_outline":
                    self._receive_outline(token, *value)
                    continue
                if action in ("source_crop", "source_crop_error"):
                    if token != self._source_token:
                        continue
                    panel = self._review_windows.get("recognition") if self._candidate_anchor else None
                    if self._candidate_anchor and (panel is None or not panel.winfo_exists()):
                        continue
                    if action == "source_crop_error":
                        self._crop_failed(value)
                    else:
                        if panel:
                            line, detail = value
                            self._source_photo = preview_photo(self.window, line)
                            panel.show_line(self._source_photo, preview_photo(self.window, detail) if detail else None)
                        else:
                            self._source_photo = preview_photo(self.window, value)
                            self.source_crop_label.configure(image=self._source_photo)
                    continue
                if action == "render":
                    if token == self._render_token:
                        self._hide_preview_hint()
                        self._photo = preview_photo(self.window, value)
                        self.canvas.delete("all")
                        self.canvas.create_image(0, 0, image=self._photo, anchor="nw")
                        if self._render_context and self._render_context[0] == token:
                            self._displayed_pdf, self._displayed_page, caption = self._render_context[1:]
                            self._displayed_token = token
                            self._last_page_caption = caption
                            self.preview_status.set(caption)
                        self._pending_view_token = token
                        self._fit_preview_canvas()
                    continue
                if action == "render_error":
                    if token == self._render_token:
                        self._visit_request = None
                        self._preview_key = None
                        self._update_page_forward()
                        self.preview_status.set(f"无法预览：{value}")
                    continue
                if token != self._operation:
                    continue
                if action == "progress":
                    self.status.set(value)
                    continue
                completed_action = self._active_action
                self._set_busy(False)
                if completed_action == "draft" and self._recognizing_book:
                    path, book_id = self._recognizing_book
                    self._recognizing_book = None
                    if self.cancel.is_set() or action == "error":
                        state = "已取消" if self.cancel.is_set() else ("载入失败" if self._pending_json else "识别失败")
                        self.book_workspace.mark(path, "review", state, book_id=book_id)
                if action == "error":
                    self.status.set(value)
                    if completed_action == "saved":
                        self._set_save_problem(value)
                    if completed_action == "write_current":
                        self.book_workspace.mark(self.draft.pdf_path, "writing", "写入失败", book_id=self._book_id)
                    if not self.cancel.is_set() and (completed_action not in ("ai_document", "locate_missing")
                                                     or self.window.winfo_viewable()):
                        self._error(value)
                elif action == "draft":
                    if self.cancel.is_set():
                        self.status.set("已取消，本次结果未载入。")
                    else:
                        self._install_document_draft(value, loaded_json=self._pending_json)
                elif action == "outline_tool":
                    if self.cancel.is_set():
                        self.status.set("已停止目录分析。")
                    else:
                        try:
                            value()
                        except (ValueError, OSError, BookmarkError, sqlite3.Error) as error:
                            self.status.set(str(error))
                elif action == "paste_empty" and not self.cancel.is_set():
                    self._offer_paste(value, fresh=True)
                elif action == "calibration" and not self.cancel.is_set():
                    self._offer_calibration(*value)
                elif action == "locate_missing":
                    if self.cancel.is_set():
                        self.status.set("已取消补全目标页。")
                    else:
                        self._finish_locating(*value)
                elif action == "ai_document":
                    if self.cancel.is_set():
                        self.status.set("已取消 AI 目录任务。")
                    else:
                        self._pending_document_result = value
                        self.status.set("AI 目录任务已完成，返回目录校对可查看候选。")
                elif action == "vision_preview":
                    if not self.cancel.is_set():
                        self._offer_vision_request(*value)
                elif action == "partial":
                    if self.cancel.is_set():
                        self.status.set("已取消，本次局部结果未采用。")
                    else:
                        candidates, page, rect, document = value
                        self._show_recognition_candidates(candidates, page, rect, document)
                elif action == "write_preview":
                    if not self.cancel.is_set():
                        self._offer_current_write(*value)
                    else:
                        self.status.set("已取消写入预览。")
                elif action == "write_current":
                    self._current_write_done(value)
                elif action == "saved":
                    pdf = Path(self.draft.pdf_path)
                    self.book_workspace.saved_catalog(pdf, value, self._book_id)
                    callback = self.on_saved
                    if self.output_host is None:
                        self.close()
                    else:
                        self._loaded_json = Path(value)
                    if callback:
                        callback(pdf, Path(value))
                    if self.closed:
                        return
                    self.status.set(f"目录 JSON 已保存到 {value}")
        except queue.Empty:
            pass
        if self._pending_document_result is not None and not self.busy and self.window.winfo_viewable():
            value, self._pending_document_result = self._pending_document_result, None
            self._offer_document_result(*value)
        pending = self._render_future is not None and not self._render_future.done()
        self._poll_after = self.window.after(16 if pending or not self.events.empty() else 80, self._poll)

    def _install_document_draft(self, draft, *, loaded_json=None):
        """Load a generated/imported draft through the same undo, review and autosave path."""
        old_pdf = Path(self.draft.pdf_path) if self.draft is not None else None
        self._close_write_sheet()
        self._discard_candidate_view()
        self._cancel_outline_read()
        self._draft_repair_button.grid_remove()
        self._review_repairs_button.grid_remove()
        self._suggested_page = None
        self._repair_rows.clear()
        self._leave_issue_lane()
        self.draft = draft
        self._set_save_problem()
        stat = Path(draft.pdf_path).stat()
        self._draft_identity = (stat.st_size, stat.st_mtime_ns)
        is_candidate = loaded_json and str(loaded_json).casefold().endswith(".ai-draft.json")
        self._loaded_json = Path(loaded_json) if loaded_json and not is_candidate else None
        self._deleted_rows.clear()
        self._manual_tokens.clear()
        sources = self.draft.source_titles
        self._numbering_sources = ({id(entry): [entry, source, entry.title, entry.level]
                                   for entry, source in zip(self.draft.entries, sources)}
                                  if sources is not None else {})
        self._change_section_titles()
        if old_pdf != Path(self.draft.pdf_path):
            self.history.reset(self._history_state())
            self._fold_loaded_source()
        self._load_mapping()
        self._refresh()
        self._mark_review()
        self._schedule_draft()
        self._update_save_location()
        details = " ".join(str(note) for note in self.draft.notes)
        if self.output_host is not None and not details:
            self.status.set(f"{self.draft.method} · PDF 共 {self.draft.page_count} 页")
        else:
            self.status.set(f"{self.draft.method} · {details}" if details else self.draft.method)

    def _load_mapping(self):
        self._remap_manual.set(False)
        mapping = self.draft.mapping or {}
        self.offset.set(str(mapping["offset"]) if type(mapping.get("offset")) is int else "")
        self.segments.delete("1.0", "end")
        self.segments.insert("1.0", "\n".join(f"{item['printed_start']},{item['printed_end']},{item['pdf_start']}"
                                               for item in mapping.get("segments", [])))

    def _change_section_titles(self):
        if not self.draft or not self._numbering_sources:
            return 0
        sources, automatic = [], []
        for entry in self.draft.entries:
            record = self._numbering_sources.get(id(entry))
            eligible = bool(record and entry.title == record[2] and entry.level == record[3])
            automatic.append(eligible)
            sources.append(record[1] if eligible else entry.title)
        titles = section_titles(self.draft, SECTION_STYLES[self.section_style.get()], source_titles=sources)
        changed = 0
        for entry, title, eligible in zip(self.draft.entries, titles, automatic):
            if not eligible:
                continue
            self._numbering_sources[id(entry)][2] = title
            if title != entry.title:
                entry.title = title
                entry.confirmed = False
                note = " 已调整节编号，请重新核对。"
                if note not in entry.note:
                    entry.note += note
                changed += 1
        return changed

    def _section_style_changed(self, _event=None):
        if self.closed or self.busy:
            return
        if not self._apply_auto(report=False):
            self.section_style.set(self._section_style_label)
            return
        new_style = self.section_style.get()
        style_changed = new_style != self._section_style_label
        panel = self._review_windows.get("recognition") if style_changed else None
        current_comparison = panel is not None and panel.winfo_exists() and panel.diff.matches_draft(self.draft)
        self._section_style_label = new_style
        changed = self._change_section_titles()
        if changed:
            selection = [int(index) for index in self.tree.selection()]
            self._refresh(selection)
            self.status.set(f"已调整 {changed} 项节编号，可在目录原页对照标题。")
        else:
            self.status.set("已选择节编号方式；新识别目录按此方式生成，导入与手工标题保持原样。")
        if panel is not None and panel.winfo_exists():
            if not current_comparison:
                self._discard_candidate_view(keep_comparison=True)
                self.status.set("草稿已有其他修改，可点「继续 AI 对照」查看。" if self._last_comparison
                                else "草稿已有其他修改，请重新进行局部对照。")
                return
            try:
                panel.refresh_comparison()
            except (ValueError, OSError, BookmarkError) as error:
                self._discard_candidate_view()
                self.status.set(str(error))

    def _entry_token(self, entry):
        record = self._entry_tokens.get(id(entry))
        if record is None or record[0] is not entry:
            record = (entry, uuid.uuid4().hex)
            self._entry_tokens[id(entry)] = record
        return record[1]

    def _capture_tree_context(self):
        # Tk may return typed Tcl index objects instead of Python strings.
        hierarchical = "tree" in map(str, self.tree.tk.splitlist(self.tree.cget("show")))
        # _tree_rows already follows preorder. A flat list has no expandable branches.
        opened = ({token: bool(self.tree.item(iid, "open")) for iid, token in self._tree_rows.items()}
                  if hierarchical else dict.fromkeys(self._tree_rows.values(), True))
        top = next((self._tree_rows.get(iid) for iid, _ in visible_cells(self.tree, "level")), None) if opened else None
        return {"open": opened, "top": top,
                "selection": [self._tree_rows[iid] for iid in self.tree.selection() if iid in self._tree_rows],
                "focus": self._tree_rows.get(self.tree.focus()),
                "y": self.tree.yview()[0], "x": self.tree.xview()[0]}

    def _restore_tree_view(self, prior, shown):
        """Anchor the old top item, falling forward to a surviving neighbour after deletion."""
        if not shown or not prior["open"]:
            return
        top = prior.get("top")
        if top and top not in shown:
            after = False
            fallback = None
            for token in prior["open"]:
                if token == top:
                    after = True
                if token in shown:
                    fallback = token
                    if after:
                        break
            top = fallback
        fraction = shown[top] / len(shown) if top in shown else prior["y"]
        self.tree.yview_moveto(fraction)
        self.tree.xview_moveto(prior["x"])

    def _local_issues(self):
        from review_tools import diagnose_draft
        reasons, errors, global_errors = {}, set(), 0
        for issue in diagnose_draft(self.draft, numbering_style=SECTION_STYLES[self.section_style.get()],
                                    require_confirmation=False):
            if issue.index is not None:
                reasons.setdefault(id(self.draft.entries[issue.index]), []).append(issue.message)
                if issue.severity == "error":
                    errors.add(issue.index)
            elif issue.severity == "error":
                global_errors += 1
        return reasons, errors, global_errors

    def _refresh(self, selected=None, *, record=True, fallback=True, restore_context=None):
        self._dismiss_target_notice()
        self._cancel_level_drag()
        self._hide_chapter_index()
        self._cancel_title_search()
        self._title_tip.at_cell("", None)
        if self._welcome.winfo_manager() and self.draft is not None:
            self._apply_focus_mode(persist=False)
        self._cancel_issue_refresh()
        self._cancel_edit_timer()
        if self.restore_draft_button.winfo_manager():
            self.restore_draft_button.grid_remove()
            self._set_draft_status("已载入目录，可从「更多校对」恢复本书暂存。", self._draft_status_tip.text)
        self._editing_index = None
        self._dirty_fields = False
        prior = restore_context or self._capture_tree_context()
        if self.filter_mode.get() != "校对疑点" and self._lane_return:
            self._leave_issue_lane()
        filtering = bool(self.search_text.get().strip() or self.filter_mode.get() != "全部")
        if filtering and not self._filter_active:
            self._browse_context = prior
        if not filtering and self._filter_active and self._browse_context is not None:
            prior = restore_context or self._browse_context
            self._browse_context = None
        self._filter_active = filtering
        self._applied_filter = (self.search_text.get(), self.filter_mode.get())
        self._show_filter_scope()
        self.tree.delete(*self.tree.get_children())
        self._tree_rows = {}
        tree_view = self.view_mode.get() == "目录树"
        self.tree.configure(show="tree headings" if tree_view else "headings")
        self._review_reasons, self._issue_errors, self._global_issue_errors = (
            self._local_issues() if self.filter_mode.get() == "校对疑点" else ({}, set(), 0))
        # Keep the layout stable while filtering or resizing a large outline.
        self._printed_entry_count = sum(entry.printed_page is not None for entry in self.draft.entries)
        self._has_confidence = bool(self._review_reasons) or any(
            entry.confidence and entry.confidence != "待确认" for entry in self.draft.entries)
        self._fit_directory_columns()
        self._column_memory.fit_title()
        query, mode = self._applied_filter
        query = query.strip().casefold()
        matches = {index for index, entry in enumerate(self.draft.entries) if self._matches(entry, query, mode)}
        if mode == "校对疑点" and self._lane_return and self._lane_return[1] != "全部":
            matches = {i for i in matches if self._matches(self.draft.entries[i], "", self._lane_return[1])}
        visible = matches
        if tree_view:
            from review_tools import outline_parents
            parents = outline_parents([entry.level for entry in self.draft.entries])
        if tree_view and filtering:
            visible = set(matches)
            for index in matches:
                parent = parents[index]
                while parent is not None and parent not in visible:
                    visible.add(parent)
                    parent = parents[parent]
        self._visible_indices = matches
        self._visible_issue_errors = len(self._issue_errors & matches)
        by_token, shown, collapsed = {}, {}, set()
        for index in sorted(visible):
            entry = self.draft.entries[index]
            token = self._entry_token(entry)
            by_token[token] = index
            self._tree_rows[str(index)] = token
            parent = str(parents[index]) if tree_view and parents[index] is not None else ""
            opened = True if filtering else prior["open"].get(token, True)
            if parent not in collapsed:
                shown[token] = len(shown)
            if not opened or parent in collapsed:
                collapsed.add(str(index))
            self.tree.insert(parent, "end", iid=str(index), text=entry.title,
                             values=self._row_values(entry), open=opened, tags=self._row_tags(index))
        self._entry_tokens = {id(entry): (entry, self._entry_token(entry)) for entry in self.draft.entries}
        self._update_empty_directory()
        if matches:
            self._restore_tree_view(prior, shown)
            if selected is None:
                indices = [by_token[token] for token in prior["selection"] if token in by_token and by_token[token] in matches]
            else:
                indices = selected if isinstance(selected, (list, tuple)) else [selected]
            indices = sorted({index for index in indices if index in matches})
            if fallback and not indices and (selected is not None or prior["selection"] or not prior["open"]):
                indices = [min(matches)]
            self.tree.selection_set(*(str(index) for index in indices))
            if indices:
                focus = by_token.get(prior["focus"]) if selected is None else None
                self.tree.focus(str(focus if focus in indices else indices[0]))
                if selected is not None or not prior["open"]:
                    self.tree.see(str(indices[0]))
                self._selected(preview=restore_context.get("preview") if restore_context else None)
            else:
                self._clear_fields()
        else:
            self._clear_fields()
        self._update_summary()
        if record:
            self._remember()

    def _clear_fields(self):
        self._clear_comparison_point()
        self._mark_page_view(self._displayed_page)
        if self.repair_targets_button.winfo_manager():
            self._show_preview_hint("选择目录项查看目标页\n滚轮浏览 · Ctrl+滚轮缩放")
        self._loading_fields = True
        self.level.set("1")
        for variable in (self.title, self.printed, self.target, self.entry_note):
            variable.set("")
        self.confirmed.set(False)
        self._loading_fields = False
        self._editing_index = None
        self._suggested_page = None
        self._use_page_button.pack_forget()
        self._dirty_fields = False
        for widget in self._field_widgets.values():
            widget.configure(style="TEntry")
        self._update_source_crop()

    def _index(self):
        selection = self.tree.selection()
        focus = self.tree.focus()
        return int(focus if focus in selection else selection[0]) if selection and self.draft else None

    def _fit_directory_columns(self, _event=None):
        tree = self.tree
        width = tree.winfo_width()
        if _event is not None and width == self._tree_fit_width:
            return
        self._tree_fit_width = width
        outline = self.view_mode.get() == "目录树"
        font = tkfont.nametofont("TkDefaultFont", root=tree)
        show_review = self._tracks_confirmations() or self.filter_mode.get() == "校对疑点"
        detail_columns = ("level", "printed", "pdf", "confidence") + (("confirmed",) if show_review else ())
        fixed = sum(tree.column(name, "width") for name in detail_columns)
        title_space = font.measure("目" * (18 if show_review else 23))
        compact = 1 < width < fixed + title_space + 4
        hidden = set()
        if outline:
            hidden.add("title")
        if not show_review:
            hidden.add("confirmed")
        if self.draft and self.draft.entries:
            if not self._printed_entry_count:
                hidden.add("printed")
            if not self._has_confidence:
                hidden.add("confidence")
        if compact:
            hidden.add("confidence")
        display = tuple(c for c in tree.cget("columns") if c not in hidden) if hidden else ("#all",)
        if tuple(map(str, tree.tk.splitlist(tree.cget("displaycolumns")))) != display:
            tree.configure(displaycolumns=display)
            self._column_memory.fit_title()

    def _title_at_row(self, event=None):
        tree = self.tree
        outline = self.view_mode.get() == "目录树"
        title = "#0" if outline else "title"
        if event is not None and event.type in (tk.EventType.Motion, tk.EventType.Enter):
            if self._title_tip.anchor:
                x, y, width, height = self._title_tip.anchor
                if (x <= event.x < x + width and y <= event.y < y + height
                        and (self._title_tip.pending is not None or self._title_tip.tip is not None)):
                    return
            row, display = tree.identify_row(event.y), tree.identify_column(event.x)
            if not display or (display != "#0" and str(tree.column(display, "id")) != "title"):
                row = ""
        else:
            row = tree.focus() if tree.focus_get() == tree else ""
        box = tree.bbox(row, title) if self.draft and row and tree.exists(row) else ()
        if not box:
            self._title_tip.at_cell("", None)
            return
        entry = self.draft.entries[int(row)]
        details = [*self._review_reasons.get(id(entry), ())]
        if entry.confidence:
            details.append(f"可信提示 · {entry.confidence}")
        self._title_tip.at_cell("\n".join((entry.title, *details)), box)

    def _dismiss_target_notice(self):
        if self._target_notice:
            if self.status.get() == self._target_notice[1]:
                self.status.set("选择目录项可核对标题和目标页。")
            self._target_notice = None

    def _selected(self, _event=None, *, preview=None):
        if self.busy:
            return
        if self._target_notice and self.tree.selection() != self._target_notice[0]:
            self._dismiss_target_notice()
        if self.tree.focus_get() == self.tree:
            self._title_at_row()
        if self.draft is not None and self._summary_counts is not None:
            self._update_selection_summary()
        index = self._index()
        if index is None:
            self._clear_repair_action()
            self._use_page_button.pack_forget()
            return
        # Treeview also queues selection events when rows are rebuilt.  A duplicate
        # event must not reload the old checkbox value over a user's new edits.
        if index == self._editing_index:
            if self._suggested_page:
                self._mark_page_view(self._displayed_page)
            return
        if not self._apply_auto(report=False):
            if self._editing_index is not None:
                self.tree.selection_set(str(self._editing_index))
                self.tree.focus(str(self._editing_index))
            return
        self._close_inline()
        self._editing_index = index
        self._suggested_page = None
        self._use_page_button.pack_forget()
        self._clear_comparison_point()
        entry = self.draft.entries[index]
        self._loading_fields = True
        self.level.set(str(entry.level))
        self.title.set(entry.title)
        self.printed.set(str(entry.printed_page) if entry.printed_page is not None else "")
        self.target.set(str(entry.pdf_page) if entry.pdf_page is not None else "")
        self.confirmed.set(bool(entry.confirmed))
        self.entry_note.set(self._inspection_note(entry))
        self._loading_fields = False
        self._dirty_fields = False
        self._validate_fields()
        self._update_source_crop()
        if preview and self._resume_review_page(entry, preview):
            return
        if self._preview_kind == "source" and entry.source_page is not None:
            self.show_source(reuse=True)
        elif valid_target(entry, self.draft.page_count):
            self._reveal_target_point = True
            if self.preview_page.get() != str(entry.pdf_page):
                self.preview_page.set(str(entry.pdf_page))
            self.show_page(reuse=True)
        else:
            self._show_missing_target()

    def _edit_changed(self, *_):
        if not self._loading_fields:
            self.confirmed.set(False)
            self._dirty_fields = True
            self.entry_note.set("修改会自动应用到草稿，可对照右侧原页核对。")
            self._validate_fields()
            self._cancel_edit_timer()
            if self._editing_index is not None and not self.closed:
                self._edit_after = self.window.after(450, self._apply_auto)
            self._schedule_draft()

    def _commit_edit(self):
        self._same_pdf()
        index = self._editing_index
        if index is None:
            return None
        level = optional_page(self.level.get(), "层级")
        if level is None or level > 20:
            raise ValueError("层级须为 1–20 的整数。")
        title = self.title.get().strip()
        if not title or "\x00" in title:
            raise ValueError("书签标题不能为空。")
        printed = optional_page(self.printed.get(), "印刷页")
        pdf = optional_page(self.target.get(), "PDF 实际页")
        if pdf is not None and pdf > self.draft.page_count:
            raise ValueError(f"PDF 实际页不能超过 {self.draft.page_count}。")
        if self.confirmed.get() and pdf is None:
            raise ValueError("目标页未知，不能确认此项。")
        entry = self.draft.entries[index]
        if entry.level != level:
            levels = [item.level for item in self.draft.entries]
            levels[index] = level
            self._validate_levels(levels)
        changed = (entry.level, entry.title, entry.printed_page, entry.pdf_page) != (level, title, printed, pdf)
        confirmation_changed = entry.confirmed != self.confirmed.get()
        if (entry.level, entry.title) != (level, title):
            self._numbering_sources.pop(id(entry), None)
        if (entry.printed_page, entry.pdf_page) != (printed, pdf) and printed is not None and pdf is not None:
            self.draft.preserve_printed_pages = True
        if entry.pdf_page != pdf:
            self._dismiss_target_notice()
            entry.target_point = None
        if changed:
            had_printed = bool(self._printed_entry_count)
            if (entry.printed_page is None) != (printed is None):
                self._printed_entry_count += 1 if printed is not None else -1
            if not self._has_confidence or had_printed != bool(self._printed_entry_count):
                self._has_confidence = True
                self._fit_directory_columns()
        entry.level, entry.title, entry.printed_page, entry.pdf_page = level, title, printed, pdf
        entry.confirmed = self.confirmed.get()
        if changed:
            entry.confidence, entry.note = "手工校正", "请按 PDF 实际页核对；修改已保存到当前草稿。"
            self._manual_tokens.add(self._entry_token(entry))
        self._dirty_fields = False
        self._cancel_edit_timer()
        if changed or confirmation_changed:
            self._remember()
        if (changed or confirmation_changed) and self._filter_active:
            query = self.search_text.get().strip().casefold()
            if (index in self._visible_indices) != self._matches(entry, query, self.filter_mode.get()):
                self._applied_filter = None
        if changed and self.filter_mode.get() == "校对疑点" and self._issue_refresh_after is None:
            self._issue_refresh_after = self.window.after_idle(self._refresh_issue_lane)
        return index

    def _cancel_issue_refresh(self):
        if self._issue_refresh_after is not None:
            self.window.after_cancel(self._issue_refresh_after)
            self._issue_refresh_after = None

    def _refresh_issue_lane(self):
        self._issue_refresh_after = None
        if not self.closed and self.draft and not self.busy and not self._dirty_fields and self.filter_mode.get() == "校对疑点":
            self._refresh(self._index(), record=False)

    def _validate_fields(self, focus=False):
        errors = {}
        if self._editing_index is None or self.draft is None:
            return errors
        try:
            level = optional_page(self.level.get(), "层级")
            if level is None or level > 20:
                raise ValueError("层级须为 1–20 的整数。")
            if level != self.draft.entries[self._editing_index].level:
                levels = [entry.level for entry in self.draft.entries]
                levels[self._editing_index] = level
                self._validate_levels(levels)
        except ValueError as error:
            errors[str(self.level)] = str(error)
        if not self.title.get().strip() or "\x00" in self.title.get():
            errors[str(self.title)] = "书签标题不能为空或包含空字符。"
        for variable, label in ((self.printed, "印刷页"), (self.target, "PDF 实际页")):
            try:
                value = optional_page(variable.get(), label)
                if variable is self.target and value is not None and value > self.draft.page_count:
                    raise ValueError(f"PDF 实际页不能超过 {self.draft.page_count}。")
                if variable is self.target and self.confirmed.get() and value is None:
                    raise ValueError("目标页未知，不能确认此项。")
            except ValueError as error:
                errors[str(variable)] = str(error)
        for key, widget in self._field_widgets.items():
            style = "Invalid.TEntry" if key in errors else "TEntry"
            if widget.cget("style") != style:
                widget.configure(style=style)
        if errors:
            self.entry_note.set(next(iter(errors.values())))
            if focus:
                self._show_fields(True)
                self._field_widgets[next(iter(errors))].focus_set()
        return errors

    def _locate_issue(self, index):
        if index is None or self.draft is None or not 0 <= index < len(self.draft.entries):
            return False
        if not self._apply_auto(report=True):
            return False
        if index in self._visible_indices:
            self.tree.selection_set(str(index))
            self.tree.focus(str(index))
            self.tree.see(str(index))
            self._selected()
        else:
            self.search_text.set("")
            self.filter_mode.set("全部")
            self._refresh(index, record=False)
        self.tree.focus_set()
        return True

    def _summary_action(self, _event):
        if self.filter_mode.get() == "校对疑点":
            return self.show_issue_chapters()

    def _hide_chapter_index(self):
        if self._chapter_index is not None:
            panel, self._chapter_index = self._chapter_index, None
            panel.destroy()

    def _dismiss_chapter_index(self, _event=None):
        self._hide_chapter_index()
        self.tree.focus_set()
        return "break"

    def show_issue_chapters(self):
        if self._chapter_index is not None:
            return self._dismiss_chapter_index()
        if self.closed or self.busy or not self.draft or not self._apply_auto(report=True):
            return "break"
        self._sync_filter_scope()
        from review_tools import issue_chapters
        from review_dialogs import chapter_index
        entries = self.draft.entries
        in_lane = self.filter_mode.get() == "校对疑点"
        if in_lane:
            query = self.search_text.get().strip().casefold()
            mode = self._lane_return[1] if self._lane_return else "全部"
            scope = {i for i, entry in enumerate(entries) if self._matches(entry, query, mode)}
            issues, errors = self._visible_indices, self._issue_errors
        else:
            # Browsing the index must not navigate the PDF or change the current selection.
            scope = self._visible_indices
            reasons, errors, _ = self._local_issues()
            issues = {i for i in scope if id(entries[i]) in reasons}
        chapters = issue_chapters(entries, scope, issues, errors)

        def locate(index):
            self._hide_chapter_index()
            if (self.busy or self._dirty_fields or not self.draft or entries is not self.draft.entries
                    or index not in self._visible_indices
                    or self._applied_filter != (self.search_text.get(), self.filter_mode.get())):
                self.status.set("范围或编辑内容已变化，请重新查看章节疑点。")
                return
            if in_lane:
                self._locate_issue(index)
            else:
                self._toggle_issue_lane(index)

        self._chapter_index = chapter_index(self.tree.master, entries, chapters, locate, self._dismiss_chapter_index)
        return "break"

    def _review_anchor(self, entry):
        return (self._entry_token(entry), entry.pdf_page, entry.target_point, entry.reset_point, entry.source_page)

    def _capture_review_context(self):
        context = self._capture_tree_context()
        index = self._index()
        if (index is not None and self._displayed_page is not None and self._preview_key
                and self._displayed_token == self._render_token):
            context["preview"] = (self._review_anchor(self.draft.entries[index]), self._preview_key,
                                  self._auto_source_width, self.canvas.xview()[0], self.canvas.yview()[0])
        return context

    def _resume_review_page(self, entry, preview):
        anchor, (document, page, scale), auto, x, y = preview
        if self._review_anchor(entry) != anchor or not 1 <= page <= self.draft.page_count:
            return False
        try:
            if pdf_identity(self._pdf_path()) != document:
                return False
        except (OSError, ValueError):
            return False
        self._cancel_zoom()
        self._auto_source_width, self._preview_scale = auto, scale
        self.preview_zoom.set(f"{scale:.0%}")
        self.preview_page.set(str(page))
        self._reveal_target_point = False
        self.show_page(keep_view=True, reuse=True)
        self._restore_page_scroll(x, y)
        return True

    def _restore_page_scroll(self, x, y):
        if self._displayed_token == self._render_token:
            self.canvas.xview_moveto(x)
            self.canvas.yview_moveto(y)
        else:
            self._panel_restore = self._render_token, (x, y)

    def _leave_issue_lane(self):
        self._lane_return = None
        if self._lane_auto_source:
            self._lane_auto_source = False
            self.source_compare.set(False)

    def _toggle_issue_lane(self, target=None):
        if self.draft is None or self.busy or not self._apply_auto(report=True):
            return
        if self.filter_mode.get() == "校对疑点":
            query, mode, context, self._preview_kind = self._lane_return or (
                self.search_text.get(), "全部", None, self._preview_kind)
            self._leave_issue_lane()
            self.search_text.set(query)
            self.filter_mode.set(mode)
            self._refresh(record=False, restore_context=context)
        else:
            if self._applied_filter != (self.search_text.get(), self.filter_mode.get()):
                self._refresh(record=False)
            self._lane_return = (self.search_text.get(), self.filter_mode.get(),
                                 self._capture_review_context(), self._preview_kind)
            self._preview_kind = "target"
            if not self.source_compare.get():
                self._lane_auto_source = True
                self.source_compare.set(True)
            self.filter_mode.set("校对疑点")
            self._refresh(target, record=False)
            if self._visible_indices:
                if self._index() is None:
                    self._locate_issue(min(self._visible_indices))
                else:
                    self.tree.see(str(self._index()))
            else:
                self.status.set("当前范围没有条目级疑点。可返回原位置继续校对。")
        self.tree.focus_set()

    def _inspection_note(self, entry):
        reasons = self._review_reasons.get(id(entry)) if self.filter_mode.get() == "校对疑点" else None
        return " ".join(reasons) if reasons else entry.note

    def show_issues(self):
        if self.busy or self.draft is None:
            return
        from review_dialogs import show_issues
        tokens = [self._entry_token(entry) for entry in self.draft.entries]
        def locate(index):
            current = next((i for i, entry in enumerate(self.draft.entries)
                            if self._entry_token(entry) == tokens[index]), None)
            if current is None:
                raise ValueError("该条目已删除，请重新打开问题清单。")
            return self._locate_issue(current)
        return self._review_window("issues", lambda: show_issues(self.window, self.draft, locate,
                                    numbering_style=SECTION_STYLES[self.section_style.get()],
                                    require_confirmation=self.recognition_profile.require_confirmation))

    def next_issue(self):
        if self.closed or self.busy or self.draft is None or not self._apply_auto(report=True):
            return
        if self._search_after is not None or self._issue_refresh_after is not None:
            self._refresh(record=False)
        if self.filter_mode.get() == "校对疑点" and not self.recognition_profile.require_confirmation:
            indices = sorted(self._visible_indices)
        else:
            from review_tools import diagnose_draft
            issues = diagnose_draft(self.draft, numbering_style=SECTION_STYLES[self.section_style.get()],
                                    require_confirmation=self.recognition_profile.require_confirmation)
            indices = sorted({issue.index for issue in issues if issue.index in self._visible_indices})
        if not indices:
            self.status.set("当前筛选范围没有条目级疑点。清除筛选可查看全书。" if self._filter_active
                            else "当前目录没有发现条目级疑点。")
            return
        current = self._index()
        target = next((index for index in indices if current is None or index > current), indices[0])
        self._locate_issue(target)

    def _review_window(self, name, create):
        prior = self._review_windows.get(name)
        if prior is not None and prior.winfo_exists():
            if name in {"issues", "mapping", "metrics"}:
                prior.destroy()
            else:
                prior.lift()
                return prior
        window = create()
        self._review_windows[name] = window
        return window

    def show_metrics(self):
        if self.busy or self.closed:
            return
        from review_dialogs import ReviewWindow
        def create():
            window = ReviewWindow(self.window, "最近识别与缓存诊断",
                "仅记录本次程序会话的实测数据。OCR含补读时间，各阶段不能简单相加；缓存预算不等于程序总内存。")
            tree = window.table((("key", "项目", 330), ("value", "值", 420)))
            values = dict(self.recognition_timings)
            values.update({"preview_" + key: value for key, value in self.preview_timings.items()})
            values.update(cache_used_bytes=self.session_cache.used_bytes,
                          cache_budget_bytes=self.session_cache.max_bytes,
                          cache_hits=self.session_cache.hits, cache_misses=self.session_cache.misses,
                          cache_evictions=self.session_cache.evictions)
            labels = {"extraction_seconds": "文字提取（秒）", "render_seconds": "识别图像生成（秒）",
                      "ocr_seconds": "OCR，含补读（秒）", "refinement_seconds": "其中补读推理（秒）",
                      "total_seconds": "整体识别（秒）", "status": "本次识别状态",
                      "text_pages": "从文字读取的页数", "ocr_pages": "OCR页数",
                      "ocr_calls": "整页OCR次数", "refinement_batches": "补读批次数",
                      "preview_seconds": "最近预览（秒）", "preview_cached": "最近预览使用缓存",
                      "preview_png_bytes": "最近预览图片（字节）", "cache_used_bytes": "会话缓存已用（字节）",
                      "cache_budget_bytes": "会话缓存上限（字节）", "cache_hits": "会话缓存命中",
                      "cache_misses": "会话缓存未命中", "cache_evictions": "会话缓存淘汰项"}
            for key, value in values.items():
                if key not in labels:
                    continue
                if key == "status":
                    value = {"completed": "完成", "cancelled": "已取消", "failed": "失败"}.get(value, value)
                tree.insert("", "end", values=(labels[key], f"{value:.4f}" if type(value) is float else str(value)))
            window.set_detail("识别耗时记录在实际执行后更新，缓存命中不重复计作OCR工作。数据不上传、不写入正式JSON。关闭程序释放会话缓存；80步撤销记录独立保留。")
            return window.show()
        return self._review_window("metrics", create)

    def batch_titles(self):
        if self.closed or self.busy or self.draft is None or not self._apply_auto(report=True):
            return
        indices = self._matching_selection()
        if not indices:
            self.status.set("请先选择需要批量修改的目录项。")
            return
        from review_dialogs import show_title_editor
        baseline = self._history_state()
        def apply(changes):
            if self.busy or not self._apply_auto(report=True) or self._history_state() != baseline:
                raise ValueError("草稿已变化，请关闭窗口并重新选择条目。")
            if any(change.index not in indices or self.draft.entries[change.index].title != change.before
                   or not change.after.strip() or "\x00" in change.after for change in changes):
                raise ValueError("标题预览已失效，请重新预览。")
            for change in changes:
                entry = self.draft.entries[change.index]
                entry.title = change.after
                entry.confirmed = False
                entry.confidence, entry.note = "手工校正", "已批量修改标题，请重新核对。"
                self._numbering_sources.pop(id(entry), None)
                self._manual_tokens.add(self._entry_token(entry))
            self._refresh(indices)
            self.status.set(f"已修改所选 {len(changes)} 项标题，可一次撤销；请重新核对。")
        return self._review_window("titles", lambda: show_title_editor(self.window, self.draft, indices, apply))

    def _compare_page(self, target):
        panel = self._review_windows.get("recognition")
        if not self._candidate_anchor or panel is None or not panel.fold_button.instate(["selected"]):
            return self._context_target() if target else self._selected_source_page()
        record = panel._last_displayed
        if self.busy or self.closed or not self.draft or record is None:
            return
        entry = record.after or record.before
        page = entry.pdf_page if target else record.source_page
        if type(page) is not int or not 1 <= page <= self.draft.page_count:
            panel.status.set("此项没有可靠的目标页，请定位后手动核对。" if target else "此项缺少目录原页。")
            return
        self.preview_page.set(str(page))
        self.show_page(reuse=True)

    def _clear_comparison_point(self):
        if self._candidate_anchor:
            panel = self._review_windows.get("recognition")
            if panel is not None and panel.winfo_exists():
                panel.show_line()
            self._stop_crop()
        self._candidate_anchor = self._candidate_target = None
        row = self._comparison_row
        self._comparison_row = None
        if row and self.tree.exists(row):
            tags = self.tree.item(row, "tags")
            if "comparison_row" in tags:
                self.tree.item(row, tags=tuple(tag for tag in tags if tag != "comparison_row"))

    def _selected_source_page(self):
        if self.busy:
            return
        if self._candidate_anchor:
            self._clear_comparison_point()
            self._update_source_crop()
        index = self._index()
        if index is not None and self.draft.entries[index].source_page:
            self.show_source(reuse=True)
        else:
            self.show_toc_page()

    def _ai_action(self):
        if self.draft is None or not self.draft.entries:
            return "AI 生成目录…", self._ai_generate
        if self._last_comparison:
            panel = self._review_windows.get("recognition")
            if panel is None or not panel.fold_button.instate(["selected"]):
                return "继续 AI 对照", self._resume_comparison
            return "重新校对…", self._ai_proofread
        return "AI 校对…", self._ai_proofread

    def _update_ai_action(self):
        caption, _ = self._ai_action()
        self.ai_review_button.configure(text=caption, state="disabled" if self.busy else "normal")
        if self.output_host is not None and hasattr(self, "write_pdf_button"):
            panel = self._review_windows.get("recognition")
            reviewing = panel and panel.fold_button.instate(["selected"]) and panel.tree.get_children()
            self.write_pdf_button.configure(style="Commit.Secondary.TButton" if reviewing else "Commit.Accent.TButton")

    def _ai_primary_action(self):
        if not self.busy and not self.closed:
            _, action = self._ai_action()
            action()

    def _ai_generate(self):
        from book_workspace import VISION
        self._start_document_ai(VISION)

    def _ai_proofread(self):
        from book_workspace import REVIEW
        self._start_document_ai(REVIEW)

    def _start_document_ai(self, mode):
        from ai_checkpoints import draft_identity, last_pages, receipt_count, signature
        from book_workspace import REVIEW, recognize
        from document_request_ui import format_pages, show_document_request
        from outline_ai import review_scopes
        from vision_review import chat_endpoint
        if self.closed or self.busy:
            return
        if mode == REVIEW and (self.draft is None or not self.draft.entries):
            self.status.set("请先载入目录 JSON、恢复草稿或识别目录，再校对当前目录。")
            return
        if not self.pdf.get().strip():
            self._choose_pdf()
            if not self.pdf.get().strip() or self.busy:
                return
        if not self._apply_auto(report=True):
            return
        if mode != REVIEW:
            self._cancel_outline_read()
        base, model = self.recognition_profile.base, self.recognition_profile.model
        if not (base and model):
            self._ensure_vision(lambda: self._start_document_ai(mode), current_row=False)
            return
        try:
            pdf = self._pdf_path()
            document = pdf_identity(pdf)
            original = self.draft
            if original is not None:
                self._same_pdf()
                if self._draft_identity is not None and tuple(document[1:]) != self._draft_identity:
                    raise ValueError("PDF 在目录载入后已变化，请重新载入目录。")
                count = original.page_count
            else:
                import pymupdf
                with pymupdf.open(pdf) as reader:
                    count = reader.page_count
            numbering = SECTION_STYLES[self.section_style.get()]
            scopes, unknown = {}, 0
            start_scope = focus = ""
            if mode == REVIEW:
                selected = self._matching_selection()
                if len(selected) > 1:
                    focus = "所选条目所在页"
                elif self._filter_active:
                    focus = "筛选结果所在页"
                    selected = sorted(self._visible_indices)
                    if not selected:
                        self.status.set("当前筛选没有目录项，请调整筛选后再校对。")
                        return
                scopes, unknown = review_scopes(original, selected, numbering, focus=focus)
                if focus:
                    start_scope = focus if focus in scopes else ""
                elif self.recognition_profile.prioritize_issues and "疑点所在页" in scopes:
                    start_scope = "疑点所在页"
            known_pages = scopes.get("全部已知目录页", original.toc_pages if original else [])
            initial = format_pages(known_pages)
            if focus and unknown == len(selected):
                initial = ""
            elif not initial:
                first, last = self.start.get().strip(), self.end.get().strip()
                initial = f"{first}–{last}" if first and last else first
            chat_endpoint(base)
            baseline = deepcopy(original)
            reference = draft_identity(baseline) if mode == REVIEW else None
            layout = COLUMN_MODES[self.column_mode.get()]
            job = {"id": self._book_id, "pdf": str(pdf), "mode": mode, "first": None, "last": None,
                   "layout": layout, "numbering": numbering if mode == REVIEW else None, "toc": None}
            complete = False
            if self._book_id >= 0:
                job["checkpoint_db"] = str(self.book_workspace.path)
                if focus or start_scope:
                    previous = scopes.get(start_scope, known_pages if initial else [])
                else:
                    previous = last_pages(self.book_workspace.db, job, document, (base, model), reference)
                if previous:
                    initial = format_pages(previous)
                    complete = receipt_count(self.book_workspace.db, job, document, (base, model), previous, reference) == len(previous)
        except (ValueError, OSError, BookmarkError, RuntimeError, sqlite3.Error) as error:
            self._error(error)
            return

        def completed(pages):
            if "checkpoint_db" not in job:
                return 0
            try:
                return receipt_count(self.book_workspace.db, job, document, (base, model), pages, reference)
            except sqlite3.Error as error:
                raise ValueError(f"无法读取本机逐页进度：{error}") from error

        if not complete and not self._ensure_vision(lambda: self._start_document_ai(mode), current_row=False):
            return

        def send(pages, done, restart):
            if self.closed or self.busy or self.task_guard and self.task_guard():
                raise ValueError("请先完成当前任务，再发送目录页。")
            if not self._apply_auto(report=True):
                return False
            if (self.draft is not original or self.draft != baseline or self._pdf_path() != pdf
                    or pdf_identity(pdf) != document):
                raise ValueError("书籍或目录已变化，请关闭并重新打开 AI 目录。")
            if (self.recognition_profile.base, self.recognition_profile.model) != (base, model):
                raise ValueError("AI 服务配置已变化，请重新核对发送清单。")
            credentials = (base, model, "")
            if restart or done < len(pages):
                credentials = self.recognition_profile.credentials()
                if not credentials[2]:
                    raise ValueError("所选页需要发送，请先在「设置 → AI 服务」填写 API Key。")
            if COLUMN_MODES[self.column_mode.get()] != layout:
                raise ValueError("目录栏数已变化，请重新打开 AI 目录。")
            if mode == REVIEW and SECTION_STYLES[self.section_style.get()] != numbering:
                raise ValueError("标题编号已变化，请重新打开 AI 校对。")
            if "checkpoint_db" in job and self.book_workspace.book_id(pdf) != job["id"]:
                raise ValueError("书籍工作区记录已变化，请重新打开 AI 目录。")
            if self.book_workspace.active(job["id"]):
                raise ValueError("本书已有排队或运行中的书单任务，请在书籍工作区查看进度。")
            token = self._operation + 1
            request = dict(job, toc_pages=pages, request_signature=signature(job, document, (base, model), pages, reference),
                           reuse_count=done, restart_ai=restart)
            if mode == REVIEW:
                request["partial_review"] = not known_pages or bool(set(known_pages).difference(pages))
            def work():
                def progress(message):
                    self.events.put(("progress", token, str(message)))
                if self.cancel.is_set() or pdf_identity(pdf) != document:
                    raise ValueError("目录任务已取消或 PDF 已变化。")
                result = recognize(request, credentials, self.cancel, progress,
                                   current_draft=baseline if mode == REVIEW else None)
                return mode, original, baseline, document, result
            self.status.set(f"正在处理 {len(pages)} 个目录页，可切换工作页或取消。")
            self._run("ai_document", work)
            return self._active_action == "ai_document"

        old = self._review_windows.get("document_request")
        if old is not None and old.winfo_exists():
            old.destroy()
        note = ""
        if unknown:
            subject = "范围内条目" if focus else "疑点"
            note = f"{unknown} 项{subject}缺少来源页，可手动补充目录页码。"
        elif focus:
            note = "按所选范围预填。会校对这些目录页上的完整内容。"
        self._review_windows["document_request"] = show_document_request(
            self.window, pdf, count, initial, base, model, mode == REVIEW, send, completed,
            scopes=scopes, start_scope=start_scope, scope_note=note,
            find_pages=None if focus else lambda stop: self.executor.submit(suggest_toc_pages, pdf, layout, stop))

    def _offer_document_result(self, mode, original, baseline, document, result):
        from document_review_ui import offer_document_result
        try:
            if (not self._apply_auto(report=True) or self.draft is not original or self.draft != baseline
                    or tuple(result["identity"]) != document or pdf_identity(self._pdf_path()) != document):
                raise ValueError("书籍或目录已变化，本次 AI 结果未载入。")
            offer_document_result(self, result, mode)
        except (ValueError, OSError, BookmarkError) as error:
            self.status.set(str(error))

    def _ai_region_action(self):
        if (self.draft is not None and self._displayed_page is not None
                and self.page_regions.get(self._displayed_page, {}).get("rect")
                and self._displayed_token == self._render_token
                and self.preview_page.get().strip() == str(self._displayed_page)):
            return self.review_region_with_ai()
        return self._start_vision_crop()

    def _start_vision_crop(self):
        if self.closed or self.busy:
            return
        if self.draft is None:
            self._open_settings("service")
            return
        if not self._ensure_vision(self._start_vision_crop) or not self._apply_auto(report=True):
            return
        index = self._index()
        if index is not None and self.draft.entries[index].source_page:
            self._selected_source_page()
        elif self._displayed_page is None:
            self.show_toc_page()
        try:
            page = optional_page(self.preview_page.get(), "目录 PDF 页")
            if page is None:
                raise ValueError("请先在右侧定位到原目录页。")
            self._vision_drag_page = self._pdf_path(), page
        except ValueError as error:
            self.status.set(str(error))
            return
        self.region_tool.set("框选目录区域")
        self.status.set("在右侧原页拖出要复核的范围，松开后预览裁图。包含该行标题和右端页码。")
        self.canvas.focus_set()

    def _crop_rows(self, indices=None):
        # Querying tool availability must not commit an edit or change the filter.
        if indices is None:
            indices = sorted(int(i) for i in self.tree.selection() if int(i) in self._visible_indices)
        rows = [self.draft.entries[i] for i in indices] if self.draft else []
        if not rows or any(not e.source_rect or not e.source_page for e in rows):
            return (), "请选有原行位置的目录项，或在原页手动框选。"
        if len({e.source_page for e in rows}) != 1 or indices[-1] - indices[0] + 1 != len(indices):
            return (), "裁图复核仅适用于同一目录页的连续行。跨页请使用 AI 校对。"
        return rows, ""

    def review_selected_crop(self):
        if not self.draft or self.busy or not self._apply_auto(report=True):
            return
        indices = self._matching_selection()
        rows, error = self._crop_rows(indices)
        if error:
            self.status.set(error)
            return
        if not self._ensure_vision(self.review_selected_crop):
            return
        from source_preview import render_source_crop
        page = rows[0].source_page
        rect = (max(0., min(e.source_rect[0] for e in rows)-.015),
                max(0., min(e.source_rect[1] for e in rows)-.006),
                min(1., max(e.source_rect[2] for e in rows)+.015),
                min(1., max(e.source_rect[3] for e in rows)+.006))
        self._same_pdf()
        pdf = self._pdf_path()
        document = pdf_identity(pdf)
        if self._draft_identity and tuple(document[1:]) != self._draft_identity:
            self.status.set("PDF 已改变，请重新打开后再复核。")
            return
        baseline = deepcopy(self.draft)
        def prepare():
            png = render_source_crop(pdf, page, rect, max_width=1800, max_height=1800, exact=True)
            if pdf_identity(pdf) != document:
                raise ValueError("PDF 已变化，请重新选择。")
            return pdf, page, rect, document, png, baseline, indices
        self._run("vision_preview", prepare)

    def review_region_with_ai(self):
        if self.closed or self.busy:
            return
        if self.draft is None:
            self._open_settings("service")
            return
        if not self._ensure_vision(self.review_region_with_ai):
            return
        page = self._displayed_page
        try:
            self._same_pdf()
            pdf = self._pdf_path()
            document = pdf_identity(pdf)
        except (ValueError, OSError) as error:
            self._error(error)
            return
        rect = self.page_regions.get(page, {}).get("rect")
        if (not rect or self._displayed_pdf != pdf or self._displayed_token != self._render_token
                or self.preview_page.get().strip() != str(page)):
            self.status.set("在「页面工具 → 设置选区」选择「框选目录区域」，拖出需要复核的范围。")
            return
        from source_preview import render_source_crop
        rect = tuple(rect)
        def prepare():
            png = render_source_crop(pdf, page, rect, max_width=1800, max_height=1800, exact=True)
            if pdf_identity(pdf) != document:
                raise ValueError("PDF 已变化，请重新框选。")
            return pdf, page, rect, document, png
        self._run("vision_preview", prepare)

    def _offer_vision_request(self, pdf, page, rect, document, png, baseline=None, indices=None):
        from review_dialogs import show_vision_request
        from vision_review import chat_endpoint, read_region, region_draft
        base, model = self.recognition_profile.base, self.recognition_profile.model
        def send():
            active_base, active_model, key = self.recognition_profile.credentials()
            if (base, model) != (active_base, active_model) or not key:
                raise ValueError("服务配置已变化，请重新打开裁图预览后发送。")
            chat_endpoint(base)
            if (self.closed or self.busy or self.draft is None or self._pdf_path() != pdf
                    or pdf_identity(pdf) != document
                    or (baseline is None and (tuple(self.page_regions.get(page, {}).get("rect", ())) != rect
                                              or self._displayed_page != page))
                    or (baseline is not None and (self._dirty_fields or self.draft != baseline
                                                  or self._matching_selection() != indices))):
                raise ValueError("当前文件、页码或选区已变化，请重新打开裁图预览。")
            if not self._apply_auto(report=True) or self.task_guard and self.task_guard():
                raise ValueError("请先完成当前编辑或后台任务。")
            layout, page_count = self.column_mode.get(), self.draft.page_count
            def request():
                rows = read_region(base, model, key, png, layout, self.cancel)
                return region_draft(rows, pdf, page_count, page, rect), page, rect, document
            self.status.set("已提交所示裁图，正在等待视觉模型生成候选。")
            self._run("partial", request)
        old = self._review_windows.get("vision")
        if old is not None and old.winfo_exists():
            old.destroy()
        self._review_windows["vision"] = show_vision_request(self.window, page, png, base, model, send)

    def _ensure_vision(self, continuation, *, current_row=True):
        try:
            if all(self.recognition_profile.credentials()):
                return True
        except (ValueError, OSError):
            pass
        draft, document, index = self.draft, self.pdf.get(), self._index()
        def resume():
            if (not self.closed and not self.busy and self.draft is draft and self.pdf.get() == document
                    and (not current_row or self._index() == index)):
                continuation()
        self._open_settings("service", resume)
        return False

    def _use_default_rules(self):
        self.column_mode.set(label_for(COLUMN_MODES, self.recognition_profile.layout))
        self.view_mode.set(label_for(VIEWS, self.recognition_profile.default_view))
        self.section_style.set(label_for(SECTION_STYLES, self.recognition_profile.numbering))
        self._section_style_label = self.section_style.get()

    def recognition_defaults_changed(self):
        previous = self.confirm_multi_delete.get(), self.auto_save.get()
        self.confirm_multi_delete.set(self.recognition_profile.confirm_multi_delete)
        auto_save = self.store is not None and self.recognition_profile.auto_save
        if self.auto_save.get() != auto_save:
            self.auto_save.set(auto_save)
            self._schedule_draft()
        if self._local_settings and self.on_settings_changed and previous != (self.confirm_multi_delete.get(), auto_save):
            self.on_settings_changed({"editor_confirm_multi_delete": self.recognition_profile.confirm_multi_delete,
                                      "editor_auto_save": self.recognition_profile.auto_save})
        if self.draft is None and not self.pdf.get().strip():
            self._use_default_rules()
        if self.draft is not None:
            self._fit_directory_columns()
            self._update_summary()
        self.status.set("工作台设置已保存。")

    def recognize_current(self, *, force_ocr=False):
        if self.closed or self.busy or not self._apply_auto(report=True):
            return
        try:
            self._same_pdf()
            page = optional_page(self.preview_page.get(), "当前目录 PDF 页")
            if page is None or page > self.draft.page_count:
                raise ValueError("请先在右侧查看需要重识别的目录页。")
            pdf = self._pdf_path()
        except (ValueError, OSError) as error:
            self._error(error)
            return
        regions = {page: dict(self.page_regions[page])} if page in self.page_regions else {}
        rect = regions.get(page, {}).get("rect")
        mode = COLUMN_MODES[self.column_mode.get()]
        token = self._operation + 1
        self.recognition_timings = {}
        timings = self.recognition_timings
        self.status.set(f"正在{'强制本地 OCR ' if force_ocr else ''}重识别第 {page} 页；完成后仅展示候选，不自动替换。")
        def operation():
            from session_cache import pdf_identity
            document = pdf_identity(pdf)
            candidates = generate_toc(pdf, toc_start=page, toc_end=page, prefer_existing=False,
                        column_mode=mode, page_regions=regions, cancel=self.cancel,
                        progress=lambda message: self.events.put(("progress", token, str(message))),
                        force_ocr_pages=[page] if force_ocr else None, session_cache=self.session_cache, timings=timings)
            if pdf_identity(pdf) != document:
                raise ValueError("PDF 在识别期间发生变化，本次候选未载入。")
            return candidates, page, rect, document
        self._run("partial", operation)

    def _discard_candidate_view(self, *, keep_comparison=False):
        self._clear_comparison_point()
        self._vision_drag_page = self._panel_restore = None
        if keep_comparison and self._last_comparison:
            self._last_comparison["adopted"].clear()
        else:
            self._last_comparison = None
        panel = self._review_windows.pop("recognition", None)
        if panel is not None and panel.winfo_exists():
            panel.destroy()
        self._update_ai_action()

    def _resume_comparison(self):
        if self.busy or self.closed or self.draft is None or not self._last_comparison:
            return
        panel = self._review_windows.get("recognition")
        if panel and panel.winfo_exists() and panel.diff.matches_draft(self.draft):
            if not panel.fold_button.instate(["selected"]):
                panel.fold_button.invoke()
            panel.focus_review()
            return
        if panel:
            self._last_comparison["adopted"].clear()
        try:
            self._show_recognition_diff(**self._last_comparison)
        except (ValueError, OSError, BookmarkError) as error:
            self.status.set(str(error))

    def _show_recognition_candidates(self, candidates, page, rect, document=None):
        from review_tools import contextualize_candidates, diff_recognition
        def compare():
            if document is not None and pdf_identity(self._pdf_path()) != tuple(document):
                raise ValueError("PDF 已变化，请重新识别。")
            protected = [i for i, entry in enumerate(self.draft.entries)
                         if self._entry_token(entry) in self._manual_tokens]
            formatted = contextualize_candidates(self.draft, candidates, source_page=page, source_rect=rect,
                        numbering_style=SECTION_STYLES[self.section_style.get()], protected_indices=protected)
            return diff_recognition(self.draft, formatted, source_page=page, source_rect=rect,
                                    protected_indices=protected)
        try:
            title = "AI 候选对照" if candidates.method.startswith("AI") else "局部识别对照"
            self._show_recognition_diff(compare, title, document)
        except (ValueError, OSError, BookmarkError) as error:
            self._error(error)

    def _show_document_candidates(self, parts, document=None, *, partial=False):
        from outline_ai import document_diff
        def compare():
            self._same_pdf()
            if document is not None and pdf_identity(self._pdf_path()) != tuple(document):
                raise ValueError("PDF 已变化，请重新校对。")
            protected = [i for i, entry in enumerate(self.draft.entries)
                         if self._entry_token(entry) in self._manual_tokens]
            return document_diff(self.draft, parts, protected_indices=protected, partial=partial,
                                 numbering_style=SECTION_STYLES[self.section_style.get()])
        title = "AI 目录页对照" if partial else "AI 全目录对照"
        return self._show_recognition_diff(compare, title, document, whole_document=True)

    def toggle_deleted_candidates(self):
        panel = self._review_windows.get("recognition")
        if not panel or not panel.winfo_exists() or not hasattr(panel.compare, "show_deleted"):
            self.status.set("请先打开本书的 AI 对照。")
            return
        panel.compare.show_deleted = not panel.compare.show_deleted
        panel.refresh_comparison()
        self.status.set("已显示手动删除的候选，采纳前需允许替换。" if panel.compare.show_deleted
                        else "已隐藏手动删除的候选。")

    def _show_recognition_diff(self, compare, method, document=None, *, whole_document=False, adopted=None, kept=None):
        from recognition_panel import RecognitionPanel
        if method.startswith("AI"):
            from review_tools import respect_editor_choices
            raw_compare = getattr(compare, "_raw_compare", compare)
            def compare():
                return respect_editor_choices(raw_compare(), self._deleted_rows,
                                              preserve_numbering=SECTION_STYLES[self.section_style.get()] == "preserve",
                                              show_deleted=compare.show_deleted)
            compare._raw_compare = raw_compare
            compare.show_deleted = False
        diff = compare()
        pdf_path = diff.pdf_path
        # A newly generated comparison replaces only an older comparison window.
        old = self._review_windows.get("recognition")
        if old is not None and old.winfo_exists():
            old.destroy()
        self._clear_comparison_point()
        original_view = self._preview_kind, self.preview_page.get(), self.canvas.xview()[0], self.canvas.yview()[0]
        original_entry = self._index()
        def close_panel(restore):
            self._clear_comparison_point()
            self._review_windows.pop("recognition", None)
            self._update_source_crop()
            self._update_ai_action()
            if self.draft is not None and not panel.diff.matches_draft(self.draft):
                adopted.clear()
            if (restore and self.draft is not None and original_entry == self._index()
                    and original_view[1] and self.draft.pdf_path == pdf_path):
                self._preview_kind = original_view[0]
                self.preview_page.set(original_view[1])
                self.show_page(reuse=True)
                self._restore_page_scroll(*original_view[2:])
            else:
                self._draw_overlays()
                self._mark_page_view(self._displayed_page)
            self.tree.focus_set()
        def point(record):
            self._clear_comparison_point()
            if record is None:
                self._update_source_crop()
                self._draw_overlays()
                self._mark_page_view(self._displayed_page)
                return
            if self.busy or self.closed or self.draft is None or self.draft.pdf_path != pdf_path:
                return
            if len(record.existing_indices) == 1:
                row = str(record.existing_indices[0])
                if self.tree.exists(row) and int(row) in self._visible_indices:
                    self.tree.see(row)
                    self._comparison_row = row
                    self.tree.item(row, tags=(*self.tree.item(row, "tags"), "comparison_row"))
            self._candidate_anchor = (record.source_page, record.source_rect)
            self._candidate_target = (record.after or record.before).pdf_page
            page = record.source_page
            if type(page) is not int or not 1 <= page <= self.draft.page_count:
                page = self._candidate_target
            if type(page) is not int or not 1 <= page <= self.draft.page_count:
                self._clear_unlinked_preview()
                self._show_preview_hint("此项没有可核对的原页或目标页")
                self.preview_status.set("可点「定位手改」检查原条目。")
            else:
                self.preview_page.set(str(page))
                self.show_page(reuse=True)
            self._update_source_crop(candidate_line=diff.has_line(record))
        def manual(record):
            if self.busy or self.draft is None or self.draft.pdf_path != pdf_path:
                return
            if len(record.existing_indices) == 1:
                target = record.existing_indices[0]
                if target >= len(self.draft.entries) or self.draft.entries[target] != panel.diff.base_entries[target]:
                    panel.status.set("来源条目已变化，请重新识别。")
                    return
                if target in self._visible_indices:
                    self.tree.selection_set(str(target))
                    self.tree.focus(str(target))
                    self.tree.see(str(target))
                    self._selected()
                elif not self._locate_issue(target):
                    return
                self._show_fields(True)
                self._title_entry.focus_set()
            else:
                self.tree.focus_set()
            panel.status.set("请在左侧选择原行并手工修订。可在目录操作中添加漏项。")
        adopted = set() if adopted is None else adopted
        kept = {} if kept is None else kept
        self._last_comparison = (dict(compare=compare, method=method, document=document,
                                      whole_document=whole_document, adopted=adopted, kept=kept)
                                 if method.startswith("AI") else None)
        def accept_field(record, field):
            from review_tools import restrict_change
            narrowed = restrict_change(panel.diff, record, field)
            return self._merge_recognition(narrowed, [record.id],
                                           [record.id] if panel.override_protected.get() else (), document=document)
        panel = RecognitionPanel(self._canvas_frame.master, diff, method, compare=compare,
            whole_document=whole_document, adopted=adopted, kept=kept, on_fold=self._update_ai_action,
            accept_field=accept_field, review_space=self._review_space,
            on_apply=lambda accepted, overrides: self._merge_recognition(panel.diff, accepted, overrides, document=document),
            on_point=point, on_close=close_panel, on_manual=manual)
        panel.pack(side="bottom", fill="x", before=self._canvas_frame, pady=(4, 0))
        self._review_windows["recognition"] = panel
        self._update_ai_action()
        if not panel.tree.get_children():
            self.status.set("AI 对照已完成。" if method.startswith("AI") else "局部对照已完成。")
        else:
            self.status.set("已对照当前目录。")
        return panel

    def _merge_recognition(self, diff, accepted, overrides=(), *, document=None):
        if self.closed or self.busy or not self._apply_auto(report=True):
            return False
        self._same_pdf()
        from session_cache import pdf_identity
        if document is not None and pdf_identity(self._pdf_path()) != tuple(document):
            raise ValueError("PDF 已变化，请重新识别后再采用候选。")
        from review_tools import merge_recognition
        merged = merge_recognition(self.draft, diff, accepted, allow_protected=overrides)
        records = [record for record in diff.records if record.id in accepted and record.kind in ("change", "new")]
        if not records:
            return True
        changed = {record.existing_indices[0]: record for record in records if record.kind == "change"}
        insertions = {}
        for record in records:
            if record.kind == "new":
                insertions.setdefault(record.insert_before, []).append(record)
        origins = []
        for index in range(len(self.draft.entries) + 1):
            origins.extend((None, record) for record in sorted(insertions.get(index, []),
                            key=lambda record: (record.candidate_index, record.id)))
            if index < len(self.draft.entries):
                origins.append((index, changed.get(index)))
        numbering, tokens, selection, format_indices = {}, {}, [], []
        for index, (entry, (old_index, record)) in enumerate(zip(merged.entries, origins)):
            old_entry = self.draft.entries[old_index] if old_index is not None else None
            token = self._entry_token(old_entry) if old_entry is not None else uuid.uuid4().hex
            tokens[id(entry)] = (entry, token)
            if record is not None:
                selection.append(index)
            if record is not None and (old_entry is None or old_entry.title != entry.title):
                numbering[id(entry)] = [entry, record.source_title, entry.title, entry.level]
                self._manual_tokens.discard(token)
                format_indices.append(index)
            elif old_entry is not None and id(old_entry) in self._numbering_sources:
                source = self._numbering_sources[id(old_entry)]
                numbering[id(entry)] = [entry, *source[1:]]
        if format_indices:
            sources = [entry.title for entry in merged.entries]
            for index in format_indices:
                sources[index] = numbering[id(merged.entries[index])][1]
            titles = section_titles(merged, SECTION_STYLES[self.section_style.get()], source_titles=sources)
            for index in format_indices:
                entry = merged.entries[index]
                entry.title = titles[index]
                numbering[id(entry)][2] = entry.title
        self.draft, self._entry_tokens, self._numbering_sources = merged, tokens, numbering
        # Only accepted proposals are renumbered in the actually accepted
        # context; declining a sibling must not leave a synthetic gap.
        view_before = (self.search_text.get(), self.filter_mode.get(), [int(i) for i in self.tree.selection()],
                       self.tree.focus(), self.tree.xview()[0], self.tree.yview()[0])
        self._load_mapping()
        self._refresh(selection, record=False)
        self._remember(view_before=view_before)
        self.status.set(f"已采用 {len(records)} 项变化，其他条目保留。请重新核对，可一次撤销。")
        return True

    def _toggle_source_compare(self):
        self._lane_auto_source = False
        if not self._candidate_anchor:
            self._update_source_crop()

    def _stop_crop(self, *, keep_photo=False):
        self._source_token += 1
        self._source_request = None
        if self._source_future is not None:
            self._source_future.cancel()
            self._source_future = None
        if not keep_photo and self._source_photo is not None:
            self.source_crop_label.configure(image="", text="")
            self.source_crop_canvas.yview_moveto(0)
            self._source_photo = None

    def _crop_failed(self, error):
        self._stop_crop()
        panel = self._review_windows.get("recognition") if self._candidate_anchor else None
        if panel is not None and panel.winfo_exists():
            panel.show_line()
            panel.status.set("原行预览失败，请核对目录原页。")
        else:
            self.source_crop_status.set(f"原目录行无法预览：{error}")

    def _update_source_crop(self, *, candidate_line=False, refit=False):
        if not candidate_line and not self.source_compare.get() and not self.source_crop_frame.winfo_manager():
            return
        if self.closed or self._candidate_anchor or not self.source_compare.get():
            self.source_crop_frame.pack_forget()
            if candidate_line and self._candidate_anchor and not self.closed:
                self._request_crop(*self._candidate_anchor, line=True, refit=refit)
            else:
                self._stop_crop()
            return
        index = self._index()
        entry = self.draft.entries[index] if self.draft is not None and index is not None else None
        available = entry is not None and entry.source_page is not None and entry.source_rect is not None
        if not available:
            self._stop_crop()
            if self._lane_auto_source:
                self.source_crop_frame.pack_forget()
                return
        self.source_crop_frame.pack(fill="x", pady=(0, 6), before=self._canvas_frame)
        if not available:
            self.source_crop_status.set("此项没有原目录行位置，可手动查看目录页。")
            return
        self.source_crop_status.set(f"原目录第 {entry.source_page} 页 · 滚轮查看（只读对照）")
        self._request_crop(entry.source_page, entry.source_rect, refit=refit)

    def _request_crop(self, page, rect, *, line=False, refit=False):
        from source_preview import render_source_crop, render_source_line
        from session_cache import pdf_identity
        try:
            pdf = self._pdf_path()
            if self.draft is not None and pdf != document_path(self.draft.pdf_path):
                raise ValueError("PDF 已改变，请重新识别或导入目录。")
        except (OSError, ValueError) as error:
            self._crop_failed(error)
            return
        rect = tuple(rect)
        width = max(120, min(1024, self.canvas.winfo_width() - 12))
        revision = self._draft_identity if self.draft is not None else None
        origin = pdf, revision, page, rect, line
        request = origin, width
        # During a resize, leave the same row visible until its replacement arrives.
        # Selection, file or mode changes must retire the previous image immediately.
        if refit and request == self._source_request:
            return
        prior = self._source_request
        self._stop_crop(keep_photo=refit and prior is not None and prior[0] == origin)
        self._source_request = request
        token = self._source_token
        render = render_source_line if line else render_source_crop
        def work():
            try:
                document = pdf_identity(pdf)
                if revision is not None and document[1:] != revision:
                    raise ValueError("PDF 已变化，请重新载入目录。")
                key = (document, page, rect, width, line)
                data = self.session_cache.get("source_crop", key, document=document)
                cached = data is not None
                if not cached:
                    data = render(pdf, page, rect, max_width=width)
                if self.closed or token != self._source_token:
                    return
                if pdf_identity(pdf) != document:
                    raise ValueError("PDF 已变化，请重新查看原目录行。")
                if not self.closed and token == self._source_token:
                    if not cached:
                        self.session_cache.put("source_crop", key, data, document=document)
                    self.events.put(("source_crop", token, data))
            except (ValueError, OSError, RuntimeError) as error:
                if not self.closed:
                    self.events.put(("source_crop_error", token, str(error)))
        try:
            self._source_future = self.executor.submit(work)
        except RuntimeError as error:
            self._crop_failed(error)

    def preview_mapping(self, segmented=False):
        if self.busy or self.draft is None:
            return
        try:
            if self._dirty_fields:
                raise ValueError("请先完成当前条目输入，再预览页码映射。")
            mapping = parse_segments(self.segments.get("1.0", "end")) if segmented else {"offset": int(self.offset.get())}
            from review_dialogs import show_mapping_preview
            return self._review_window("mapping", lambda: show_mapping_preview(
                self.window, self.draft, mapping, include_manual=self._remap_manual.get()))
        except (ValueError, OSError, BookmarkError) as error:
            self._error(error)

    def update_entry(self):
        if self._editing_index is None:
            self._error("请先选择一项目录。")
            return
        self._finish_field_edit()

    def _finish_field_edit(self, _event=None):
        if self.draft is not None and not self.closed and not self.busy and self._apply_auto(report=True):
            self._sync_filter_scope()
        return "break"

    def _bind_edit_entry(self, entry):
        entry.bind("<Return>", self._finish_field_edit)
        entry.bind("<FocusOut>", self._leave_edit_field)

    def _leave_edit_field(self, _event):
        if self.draft is not None and not self.closed and not self.busy and self._apply_auto() and self._applied_filter is None:
            self._queue_title_search()

    def _cancel_edit_timer(self):
        if self._edit_after is not None:
            self.window.after_cancel(self._edit_after)
            self._edit_after = None

    def _row_values(self, entry):
        reasons = self._review_reasons.get(id(entry), ())
        confidence = reasons[0] if reasons else entry.confidence
        status = "✓ 已确认" if entry.confirmed else "待核对"
        valid = valid_target(entry, self.draft.page_count)
        if not valid:
            status = "需修正"
        elif reasons and not entry.confirmed:
            status = "有疑点"
        return (entry.level, entry.title, entry.printed_page if entry.printed_page is not None else "",
                entry.pdf_page if valid else "待定位",
                "" if confidence == "待确认" else confidence,
                status)

    def _row_tags(self, index):
        entry = self.draft.entries[index]
        tags = ("outline_heading",) if entry.level == 1 else ()
        if index not in self._visible_indices:
            return (*tags, "context")
        if not valid_target(entry, self.draft.page_count):
            return (*tags, "pending")
        return tags

    def _update_summary(self):
        confirmed = missing = pending = 0
        for entry in self.draft.entries:
            confirmed += bool(entry.confirmed)
            if not valid_target(entry, self.draft.page_count):
                missing += 1
                pending += not entry.confirmed
        total = len(self.draft.entries)
        self._summary_counts = confirmed, missing, total, pending
        if self._repair_rows:
            repairs = self._recent_repairs()
            self._repair_rows = {key: self._repair_rows[key] for key, *_ in repairs}
        if pending:
            self._draft_repair_button.configure(text=f"{pending} 项待定位 · 补全")
            self._draft_repair_button.grid()
        else:
            self._draft_repair_button.grid_remove()
        if not pending and self._repair_rows:
            self._review_repairs_button.configure(text=f"查看补全 {len(self._repair_rows)} 项")
            self._review_repairs_button.grid()
        else:
            self._review_repairs_button.grid_remove()
        manual = self._tracks_confirmations()
        if bool(self.review_progress.winfo_manager()) != bool(manual and total):
            if manual and total:
                self.review_progress.grid()
                self.shortcut_hint.pack(fill="x", pady=(3, 0), before=self._edit_scroll.master)
            else:
                self.review_progress.grid_remove()
                self.shortcut_hint.pack_forget()
        self.review_progress.set_count(self.draft.pdf_path, confirmed, total)
        state = self._review_state(confirmed, total)
        if state != self._displayed_review_state and self._recognizing_book is None:
            self._displayed_review_state = state
            self.book_workspace.review_progress(self._book_id, state)
        self._update_selection_summary()
        self._update_review_actions()

    def _update_selection_summary(self):
        # Changing selection shouldn't rescan the outline or rebuild the toolbar.
        confirmed, missing, total, _ = self._summary_counts
        manual = self._tracks_confirmations()
        selected = len(self.tree.selection())
        visible = len(self._visible_indices)
        progress = f"已确认 {confirmed}/{total} · 待核对 {total - confirmed}"
        full_summary = f"{progress} · 已选 {selected} · 显示 {visible} 项 · PDF {self.draft.page_count} 页"
        lane = self.filter_mode.get() == "校对疑点"
        self._summary_tip.text = full_summary + ("。点击按章查看本地规则发现的疑点。" if lane else "")
        if manual and self._filter_toggle is None:
            summary = full_summary
        else:
            summary = f"已确认 {confirmed}/{total}" if manual else f"目录 {total} 项"
            if lane and not manual:
                blockers = self._visible_issue_errors
                summary = f"需修正 {blockers} · 建议复核 {visible - blockers}"
                if self._global_issue_errors:
                    summary += f" · 全书设置 {self._global_issue_errors} 处"
                outside = len(self._issue_errors) - blockers
                if outside:
                    summary += f" · 筛选外需修正 {outside}"
            else:
                if missing:
                    summary += f" · {'全书' if self._filter_active else ''}{missing} 项待定位"
                if self._filter_active:
                    summary += f" · 筛出 {visible} 项"
            if selected > 1:
                summary += f" · 已选 {selected} 项"
        if lane:
            summary += "　按章 ›"
        if self.summary.get() != summary:
            self.summary.set(summary)

    def _apply_auto(self, report=False):
        self._hide_chapter_index()
        if self.closed or self.busy or self._editing_index is None:
            return True
        entry = self.draft.entries[self._editing_index]
        if (not self._dirty_fields and self.confirmed.get() == entry.confirmed
                and self.pdf.get() == str(self.draft.pdf_path)):
            return True
        try:
            old_target = entry.pdf_page
            index = self._commit_edit()
            entry = self.draft.entries[index]
            self.tree.item(str(index), text=entry.title, values=self._row_values(entry), tags=self._row_tags(index))
            self._update_summary()
            self.entry_note.set(self._inspection_note(entry))
            if old_target != entry.pdf_page:
                if valid_target(entry, self.draft.page_count):
                    self.preview_page.set(str(entry.pdf_page))
                    self.show_page()
                else:
                    self._show_missing_target()
            return True
        except (ValueError, OSError) as error:
            self._validate_fields(focus=report)
            self.entry_note.set(f"尚未应用：{error}")
            if report:
                self._error(error)
            return False

    @staticmethod
    def _validate_levels(levels):
        if not levels:
            return
        if levels[0] != 1:
            raise ValueError("第一项目录须为层级 1。")
        if any(type(level) is not int or not 1 <= level <= 20 for level in levels):
            raise ValueError("层级须为 1–20 的整数。")
        for index in range(1, len(levels)):
            if levels[index] > levels[index - 1] + 1:
                raise ValueError(f"第 {index + 1} 项层级不能从 {levels[index - 1]} 跳到 {levels[index]}。请同时选择需调整的父项或子项。")

    def _proposed_levels(self, indices, level=None, delta=None):
        levels = [entry.level for entry in self.draft.entries]
        for index in indices:
            levels[index] = level if level is not None else levels[index] + delta
        self._validate_levels(levels)
        return levels

    def set_selected_levels(self, level=None, delta=None):
        """Change selected hierarchy levels atomically without moving bookmarks."""
        if self.busy or self.closed or self.draft is None:
            return False
        try:
            if not self._apply_auto(report=False):
                return False
            indices = self._matching_selection()
            if not indices:
                return False
            levels = self._proposed_levels(indices, level, delta)
            for index in indices:
                entry = self.draft.entries[index]
                if entry.level != levels[index]:
                    self._numbering_sources.pop(id(entry), None)
                    entry.level = levels[index]
                    entry.confirmed = False
                    entry.confidence = "手工校正"
                    entry.note = "已批量调整层级，可对照原目录检查。"
                    self._manual_tokens.add(self._entry_token(entry))
            self._refresh(indices)
            self.status.set(f"已调整 {len(indices)} 项层级；标题、顺序和目标页保留。")
            return True
        except (ValueError, OSError) as error:
            self.status.set(f"层级未改变：{error}")
            return False

    def _level_key(self, event):
        if self._drag and event.keysym == "Escape":
            self._cancel_level_drag()
            return "break"
        if event.char in "123456789" and event.char:
            self.set_selected_levels(level=int(event.char))
            return "break"

    def _drag_start(self, event):
        self._cancel_level_drag()
        if self.busy or not self.draft or self.tree.identify_column(event.x) != "#1" or event.state & 5:
            return
        row = self.tree.identify_row(event.y)
        if not row or int(row) not in self._visible_indices:
            return
        if not self._apply_auto(report=True):
            return "break"
        token = self._tree_rows.get(row)
        self._sync_filter_scope()
        if int(row) not in self._visible_indices or token != self._tree_rows.get(row):
            return "break"
        if row not in self.tree.selection():
            self.tree.selection_set(row)
        self.tree.focus(row)
        self.tree.focus_set()
        self._selected()
        self._title_tip.at_cell("", None)
        indices = self._matching_selection()
        if int(row) not in indices:
            return "break"
        self._drag = (event.x, indices, int(row), self.status.get())
        self._drag_delta = 0
        self._drag_status = None
        return "break"

    def _cancel_level_drag(self, _event=None):
        if self._drag:
            if self.status.get() == self._drag_status:
                self.status.set(self._drag[3])
            self._level_cue.hide()
            self._drag = None

    def _inside_drag(self, event):
        if not (0 <= event.x < self.tree.winfo_width() and 0 <= getattr(event, "y", 0) < self.tree.winfo_height()):
            self._cancel_level_drag()
            return False
        return True

    def _drag_motion(self, event):
        if self._drag:
            if not self._inside_drag(event):
                return "break"
            start, indices, anchor, original = self._drag
            delta = round((event.x - start) / 30)
            if delta == self._drag_delta:
                return "break"
            animate = self._drag_status is None
            self._drag_delta = delta
            if not delta:
                self._level_cue.hide()
                self._drag_status = original
            else:
                from review_tools import level_preview
                try:
                    levels = self._proposed_levels(indices, delta=delta)
                    label = self._status_label
                    width = label.winfo_width() - 6
                    font = ttk.Style(label).lookup(label.cget("style"), "font") or "TkDefaultFont"
                    self._drag_status = level_preview(self.draft.entries, indices, anchor, levels,
                        lambda text: width < 1 or label.tk.call("font", "measure", font, text) <= width)
                    self._level_cue.show(anchor, levels[anchor], animate=animate)
                except ValueError as error:
                    self._drag_status = f"不能调整 · {error}"
                    self._level_cue.show(anchor, None, animate=False)
            self.status.set(self._drag_status)
            return "break"

    def _drag_end(self, event):
        if self._drag:
            if not self._inside_drag(event):
                return "break"
            start, indices, _, _ = self._drag
            self._cancel_level_drag()
            delta = round((event.x - start) / 30)
            if delta and not self.busy and self.draft and self._matching_selection() == indices:
                self.set_selected_levels(delta=delta)
            return "break"

    def _inline_edit(self, event):
        if self.busy or self.closed:
            return "break"
        row, display_column = self.tree.identify_row(event.y), self.tree.identify_column(event.x)
        if not display_column:
            return
        column = "title" if display_column == "#0" else str(self.tree.column(display_column, "id"))
        variables = {"level": self.level, "title": self.title, "printed": self.printed, "pdf": self.target}
        if not row or column not in variables:
            return
        if not self._apply_auto(report=False):
            return "break"
        self._close_inline()
        self.tree.selection_set(row)
        self.tree.focus(row)
        self._selected()
        box = self.tree.bbox(row, display_column)
        if not box:
            return "break"
        self._inline = ttk.Entry(self.tree, textvariable=variables[column])
        self._inline.place(x=box[0], y=box[1], width=box[2], height=box[3])
        self._inline.bind("<Return>", lambda _event: self._finish_inline())
        self._inline.bind("<FocusOut>", lambda _event: self._finish_inline())
        self._inline.focus_set()
        self._inline.select_range(0, "end")
        return "break"

    def _finish_inline(self):
        if self._apply_auto(report=False):
            self._close_inline()
            self._sync_filter_scope()
        return "break"

    def _close_inline(self):
        if self._inline is not None:
            widget, self._inline = self._inline, None
            widget.destroy()

    def _replace_directory_rows(self, entries, selected):
        """Keep original OCR evidence attached to its row through a structural edit."""
        draft = self.draft
        if draft.source_titles is not None:
            sources = {id(entry): title for entry, title in zip(draft.entries, draft.source_titles, strict=True)}
            draft.source_titles = [sources.get(id(entry), entry.title) for entry in entries]
        kept = {id(entry) for entry in entries}
        for entry in draft.entries:
            if id(entry) not in kept:
                self._numbering_sources.pop(id(entry), None)
                token = self._entry_tokens.pop(id(entry), None)
                if token is not None:
                    self._manual_tokens.discard(token[1])
        draft.entries[:] = entries
        self._refresh(selected)
        panel = self._review_windows.get("recognition")
        if panel is not None:
            # Reuse the page evidence already on screen. An edit never starts a model request.
            try:
                panel.refresh_comparison()
            except (ValueError, OSError, BookmarkError) as error:
                self._discard_candidate_view(keep_comparison=True)
                self.status.set(str(error))

    def add_entry(self):
        try:
            self._same_pdf()
            index = self._commit_edit()
            position = index + 1 if index is not None else len(self.draft.entries)
            level = self.draft.entries[index].level if index is not None else 1
            entries = self.draft.entries.copy()
            entries.insert(position, DraftEntry(level=level, title="新书签", printed_page=None,
                                                confidence="待确认", note="手工添加，请填写并核对目标页。"))
            self._replace_directory_rows(entries, position)
            if self._index() == position:
                self._show_fields(True)
                self._title_entry.focus_set()
                self._title_entry.select_range(0, "end")
        except (ValueError, OSError) as error:
            self._error(error)

    def select_all_entries(self, _event=None):
        if self.closed or self.busy or self.draft is None or not self._apply_auto(report=False):
            return "break"
        self._close_inline()
        self._sync_filter_scope()
        indices = [str(index) for index in sorted(self._visible_indices) if self.tree.exists(str(index))]
        if indices:
            focus = self.tree.focus()
            self.tree.selection_set(*indices)
            self.tree.focus(focus if focus in indices else indices[0])
            self._selected()
        return "break"

    def clear_selection(self, _event=None):
        if self._drag:
            self._cancel_level_drag()
            return "break"
        if self.closed or self.busy or not self._apply_auto(report=False):
            return "break"
        self._close_inline()
        self.tree.selection_remove(*self.tree.selection())
        self.tree.focus("")
        self._clear_fields()
        if self.draft is not None:
            self._update_summary()
        return "break"

    def set_selected_expanded(self, expanded):
        if self.closed or self.busy or self.view_mode.get() != "目录树":
            return "break"
        selection = self.tree.selection()
        pending = list(selection or self.tree.get_children())
        while pending:
            iid = pending.pop()
            children = self.tree.get_children(iid)
            if not selection:
                pending.extend(children)
            if children:
                self.tree.item(iid, open=expanded)
        return "break"

    def delete_entry(self, _event=None):
        if self.closed or self.busy or self.draft is None:
            return "break"
        try:
            if not self._apply_auto(report=False):
                return "break"
            indices = self._matching_selection()
            if not indices:
                return "break"
            if (len(indices) > 1 and self.confirm_multi_delete.get() and not messagebox.askyesno(
                    "删除所选目录项", f"确定删除所选的 {len(indices)} 个目录项吗？\n只删除所选项；可通过“撤销”恢复。",
                    parent=self.window, default=messagebox.NO)):
                return "break"
            removed = set(indices)
            remaining = [entry for index, entry in enumerate(self.draft.entries) if index not in removed]
            self._validate_levels([entry.level for entry in remaining])
            from review_tools import deletion_signature
            self._deleted_rows.update(deletion_signature(self.draft.entries[i]) for i in removed)
            self._replace_directory_rows(remaining, min(indices[0], len(remaining) - 1))
            self.status.set(f"已删除所选 {len(indices)} 项；可通过“撤销”恢复。")
        except (ValueError, OSError) as error:
            self._error(error)
        return "break"

    def move_entry(self, amount):
        try:
            index = self._commit_edit()
            if index is None or not 0 <= index + amount < len(self.draft.entries):
                return
            order = list(self.draft.entries)
            order[index], order[index + amount] = order[index + amount], order[index]
            self._validate_levels([entry.level for entry in order])
            self._replace_directory_rows(order, index + amount)
        except (ValueError, OSError) as error:
            self._error(error)

    def _apply_mapping(self, mapping):
        self._commit_edit()
        kept = apply_mapping(self.draft, mapping, include_manual=self._remap_manual.get(), preserve_points=True)
        self._load_mapping()
        self._refresh(self._index())
        note = f"保留 {kept} 项单独定位。" if kept else ""
        self.status.set(f"页码映射已更新。{note}可点章首或章末抽查目标页。")

    def apply_offset(self):
        try:
            value = self.offset.get().strip()
            if not value:
                raise ValueError("请填写页码偏移，可为负数或 0。")
            try:
                offset = int(value)
            except ValueError:
                raise ValueError("页码偏移须为整数。") from None
            self._apply_mapping({"offset": offset})
        except (ValueError, OSError, BookmarkError) as error:
            self._error(error)

    def apply_segments(self):
        try:
            self._apply_mapping(parse_segments(self.segments.get("1.0", "end")))
        except (ValueError, OSError, BookmarkError) as error:
            self._error(error)

    def confirm_all(self):
        try:
            self._commit_edit()
            if not self.draft.entries:
                raise ValueError("目录为空，无法确认。")
            missing = sum(not valid_target(entry, self.draft.page_count) for entry in self.draft.entries)
            if missing:
                self.status.set(f"还有 {missing} 项目标页未知或越界。请先用「页面工具 → 定位 → 补全缺失目标页」，再核对确认。")
                return
            pending = sum(not entry.confirmed for entry in self.draft.entries)
            if pending and messagebox.askyesno("确认核对结果", f"还有 {pending} 项待确认。您是否已经核对了这些条目的标题、层级和 PDF 目标页？\n\n点击“是”后将这些条目标记为已确认。", parent=self.window):
                for entry in self.draft.entries:
                    entry.confirmed = True
                self._refresh(self._index())
        except (ValueError, OSError) as error:
            self._error(error)

    def show_toc_page(self):
        self._preview_kind = "toc"
        if self.draft and self.draft.toc_pages:
            self.preview_page.set(str(self.draft.toc_pages[0]))
        elif self.start.get().strip():
            self.preview_page.set(self.start.get().strip())
        else:
            self._error("尚未确定目录页。可手工填写右侧 PDF 页码查看。")
            return
        self.show_page()

    def show_source(self, *, reuse=False):
        index = self._index()
        entry = self.draft.entries[index] if self.draft is not None and index is not None else None
        if entry is None or entry.source_page is None:
            self.preview_status.set("此项没有原目录定位信息；可点“目录页”手动核对。")
            return
        self._preview_kind = "source"
        if self._candidate_anchor:
            self._clear_comparison_point()
            self._update_source_crop()
        self.preview_page.set(str(entry.source_page))
        self.show_page(reuse=True)

    def fit_preview(self, mode):
        if self._photo is None or self.busy:
            return
        ratio = max(1, self.canvas.winfo_width() - 8) / self._photo.width()
        if mode == "page":
            ratio = min(ratio, max(1, self.canvas.winfo_height() - 8) / self._photo.height())
        self.zoom_preview(ratio)

    def _page_jump_pending(self):
        text = self.preview_page.get().strip()
        current = str(self._preview_key[1]) if self._preview_key else ""
        return bool(text and text != current)

    def _update_page_forward(self, *_args):
        self._page_forward.configure(text="前往" if self._page_jump_pending() else "下一页")

    def _go_or_step_page(self):
        if self._page_jump_pending():
            self.show_page()
        else:
            self.step_page(1)

    def step_page(self, amount):
        try:
            page = optional_page(self.preview_page.get(), "查看页码")
            if page is None or page + amount < 1 or self.draft is not None and page + amount > self.draft.page_count:
                return
            self.preview_page.set(str(page + amount))
            self.show_page()
        except ValueError as error:
            self.preview_status.set(str(error))

    def paste_outline(self):
        if self.closed or self.busy or not self._apply_auto(report=True):
            return
        try:
            pdf = self._pdf_path()
            if self.draft is not None:
                self._same_pdf()
                return self._offer_paste(self.draft)
        except (ValueError, OSError) as error:
            return self._error(error)
        def empty():
            import pymupdf
            from toc_generation import Draft
            with pymupdf.open(pdf) as doc:
                if not doc.is_pdf or doc.needs_pass or not doc.page_count:
                    raise ValueError("请选择可读取的 PDF。")
                return Draft(pdf, doc.page_count, [], [], None, "粘贴文本", [])
        self._run("paste_empty", empty)

    def _offer_paste(self, draft, fresh=False):
        from outline_dialogs import paste_chapter
        index = None if fresh else self._index()
        document = pdf_identity(draft.pdf_path)
        def apply(start, stop, rows):
            if self.busy or self._pdf_path() != draft.pdf_path or pdf_identity(draft.pdf_path) != document:
                raise ValueError("PDF 已变化，请重新打开粘贴窗口。")
            if not fresh and self.draft is not draft:
                raise ValueError("当前目录已更换，请重新打开粘贴窗口。")
            if fresh:
                self.draft = draft
                stat = draft.pdf_path.stat()
                self._draft_identity = (stat.st_size, stat.st_mtime_ns)
                self._loaded_json = None
                self._numbering_sources.clear()
                self.history.reset(self._history_state())
                self._fold_loaded_source()
                self._load_mapping()
            draft.preserve_printed_pages = True
            entries = draft.entries.copy()
            entries[start:stop] = rows
            self._replace_directory_rows(entries, start)
            self._update_save_location()
            self.status.set(f"已加入 {len(rows)} 项。页码未知的条目可用目标页校准，可一次撤销。")
        return self._review_window("paste", lambda: paste_chapter(self.window, draft, index, apply))

    def arm_destination(self):
        index = self._index()
        if self.busy or index is None or not self._apply_auto(report=True) or self._displayed_page is None:
            self.status.set("请先选择一项目录，并在右侧打开目标 PDF 页。")
            return
        self._armed_destination = self.draft.entries[index], self._displayed_token
        self._region_drag = None
        self.region_tool.set("设置书签落点")
        self.preview_status.set("点击正文标题所在位置，将该处设为当前书签的落点。")

    def _set_destination(self, index, page, point):
        entry = self.draft.entries[index]
        entry.pdf_page, entry.target_point, entry.confirmed = page, point, False
        entry.confidence = "手工校正"
        entry.note = "已设置页内落点，请核对。" if point is not None else "已恢复整页定位，请核对。"
        token = self._entry_token(entry)
        self._manual_tokens.add(token)
        entry.reset_point = point is None
        self._preview_kind = "target"
        self._refresh(index)
        self._draw_overlays()
        self.status.set(entry.note)

    def clear_destination(self):
        index = self._index()
        if not self.busy and index is not None and self._apply_auto(report=True):
            entry = self.draft.entries[index]
            if entry.target_point is not None:
                self._set_destination(index, entry.pdf_page, None)
            else:
                self.status.set("此条目没有可移除的页内落点。")

    def edit_reader_labels(self):
        if self.draft is None or self.busy or not self._apply_auto(report=True):
            self.status.set("请先载入目录。")
            return
        from outline_dialogs import edit_page_labels
        def apply(spec):
            self.draft.page_labels = spec
            self._remember()
            self.status.set("页标设置已记入草稿，随 JSON 保存。")
        return self._review_window("page_labels", lambda: edit_page_labels(self.window, self.draft, apply))

    def _recent_repairs(self):
        if not self.draft or not self._repair_rows:
            return []
        repairs = []
        for entry in self.draft.entries:
            token = self._entry_token(entry)
            if self._repair_rows.get(token) == (entry.printed_page, entry.pdf_page, entry.target_point):
                repairs.append((token, entry.title, entry.pdf_page, entry.note or "本机补全，请核对正文。"))
        return repairs

    def _review_repair(self, token):
        if self.busy or self.closed or not self.draft or not self._apply_auto(report=True):
            return False
        for i, entry in enumerate(self.draft.entries):
            if (self._entry_token(entry) == token
                    and self._repair_rows.get(token) == (entry.printed_page, entry.pdf_page, entry.target_point)):
                self._preview_kind = "target"
                if self._locate_issue(i):
                    self._context_target()
                    self.status.set(entry.note or "本机补全，请核对正文。")
                    return True
        self.status.set("此项目标已改变，请按当前草稿重新预览。")
        return False

    def _review_next_repair(self):
        repairs = self._recent_repairs()
        if repairs:
            tokens = [item[0] for item in repairs]
            index = self._index()
            current = self._entry_token(self.draft.entries[index]) if index is not None else None
            next_index = (tokens.index(current) + 1) % len(tokens) if current in tokens else 0
            self._review_repair(tokens[next_index])

    def locate_missing_targets(self, *, preview_write=False):
        if self.closed or self.busy or self.draft is None or not self._apply_auto(report=True):
            return
        try:
            self._same_pdf()
            original = self.draft
            if not any(not e.confirmed and not valid_target(e, original.page_count) for e in original.entries):
                self.status.set("没有可自动补全的待核对页码。")
                return
            identity = pdf_identity(self._pdf_path())
            if self._draft_identity is not None and self._draft_identity != tuple(identity[1:]):
                raise ValueError("PDF 已变化，请重新载入目录后再补全页码。")
        except (ValueError, OSError) as error:
            self._error(error)
            return
        baseline = deepcopy(original)
        token = self._operation + 1
        def work():
            from toc_generation import resolve_missing_targets
            progress = lambda text: self.events.put(("progress", token, str(text)))
            resolved = resolve_missing_targets(baseline, cancel=self.cancel, progress=progress)
            return original, baseline, resolved, identity, preview_write
        self.status.set("正在本地核对缺失目标页，可切换工作页或取消。")
        self._run("locate_missing", work)

    def _finish_locating(self, original, baseline, resolved, identity, preview_write=False):
        try:
            current = pdf_identity(self._pdf_path())
        except (ValueError, OSError):
            current = None
        if self.draft is not original or original != baseline or self._dirty_fields or current != identity:
            self.status.set("书籍或草稿已变化，本次定位结果已丢弃。")
            return
        changed = 0
        for entry, found in zip(original.entries, resolved.entries):
            if entry.confirmed or valid_target(entry, original.page_count) or not valid_target(found, original.page_count):
                continue
            entry.pdf_page, entry.target_point = found.pdf_page, found.target_point
            entry.confidence, entry.note = found.confidence, found.note
            self._repair_rows[self._entry_token(entry)] = (entry.printed_page, entry.pdf_page, entry.target_point)
            changed += 1
        if changed:
            original.preserve_printed_pages = True
            self._refresh()  # Keep existing entry identities, selection and one undo step.
        remaining = [i for i, entry in enumerate(original.entries) if not valid_target(entry, original.page_count)]
        if preview_write and changed and not remaining:
            self.preview_current_write(repaired=changed)
            return
        message = f"已补全 {changed} 项目标页，可在右侧预览核对。" if changed else "未找到足够的定位依据。"
        if remaining:
            first = next((i for i in remaining if i in self._visible_indices), None)
            if first is not None:
                self._locate_issue(first)
            message += f"剩余 {len(remaining)} 项，可填写 PDF 实际页或用「页面工具 → 页码与落点 → 用当前页校准本段」。"
        self.status.set(message)

    def calibrate_segment(self):
        if self.busy or self.draft is None or not self._apply_auto(report=True):
            return
        from outline_workflow import calibration, sample_pages
        try:
            self._same_pdf()
            if (self._displayed_token != self._render_token or self._displayed_page is None
                    or self._displayed_pdf != self._pdf_path() or self.preview_page.get().strip() != str(self._displayed_page)):
                raise ValueError("请先在预览区打开锚点对应的实际 PDF 页。")
            protected = {i for i, e in enumerate(self.draft.entries)
                         if self._entry_token(e) in self._manual_tokens or e.confidence == "手工校正"}
            changes = calibration(self.draft.entries, [int(i) for i in self.tree.selection()], self._index(),
                                  self._displayed_page, self.draft.page_count, protected)
            if not changes:
                self.status.set("范围内没有需要校准的待核对页码。")
                return
            pdf = self._pdf_path()
            identity = pdf_identity(pdf)
            self._run("calibration", lambda: (changes, sample_pages(pdf, changes, self.cancel), identity))
        except (ValueError, OSError) as error:
            self._error(error)

    def _offer_calibration(self, changes, evidence, identity):
        from outline_dialogs import review_calibration
        def apply():
            if pdf_identity(self._pdf_path()) != identity:
                raise ValueError("PDF 已变化，请重新校准。")
            self.draft.preserve_printed_pages = True
            for row in changes:
                entry = self.draft.entries[row.index]
                entry.pdf_page, entry.target_point, entry.confirmed = row.after, None, False
                entry.note = "由本段锚点计算，请核对目标页。"
            self._refresh(changes[0].index)
            self.status.set(f"已校准 {len(changes)} 项，可一次撤销。")
        return self._review_window("calibration", lambda: review_calibration(self.window, changes, evidence, apply))

    def _region_tool_changed(self, _event=None):
        self._vision_drag_page = None
        if self.region_tool.get() != "浏览":
            if self.draft and self.draft.toc_pages and self._preview_kind == "target":
                self.show_toc_page()
            self.preview_status.set("在当前目录页拖出识别区域，或点击设置分栏线；仅下次识别生效，不修改 PDF。")

    def _canvas_point(self, event):
        if self._photo is None or self._displayed_page is None or self._displayed_token != self._render_token:
            return None
        try:
            if (optional_page(self.preview_page.get(), "查看页码") != self._displayed_page
                    or document_path(self.pdf.get()) != self._displayed_pdf):
                return None
        except ValueError:
            return None
        return (max(0.0, min(1.0, self.canvas.canvasx(event.x) / self._photo.width())),
                max(0.0, min(1.0, self.canvas.canvasy(event.y) / self._photo.height())))

    def _find_bookmark_at(self, event):
        point = self._canvas_point(event)
        if self.busy or not self.draft or not point or self.region_tool.get() != "浏览":
            return "break"
        if not self._apply_auto(report=True):
            return "break"
        x, y = point
        matches = []
        for index, entry in enumerate(self.draft.entries):
            if entry.source_page == self._displayed_page and entry.source_rect:
                left, top, right, bottom = entry.source_rect
                if left <= x <= right and top <= y <= bottom:
                    matches.append((-1, index))
            if entry.pdf_page == self._displayed_page:
                if entry.target_point:
                    a, b = entry.target_point
                    matches.append((abs(b-y) + .2*abs(a-x), index))
                else:
                    matches.append((2, index))
        matches.sort()
        if not matches or len(matches) > 1 and matches[0][0] == matches[1][0]:
            self.status.set("此处没有唯一的目录项，可使用查找。")
        else:
            self._locate_issue(matches[0][1])
        return "break"

    def _region_start(self, event):
        if self.region_tool.get() == "设置书签落点":
            armed = getattr(self, "_armed_destination", None)
            self.region_tool.set("浏览")
            self._armed_destination = None
            point = self._canvas_point(event)
            index = self._index()
            if (not self.busy and armed and index is not None and self.draft.entries[index] is armed[0]
                    and self._displayed_token == armed[1] and point is not None
                    and 0 <= self.canvas.canvasx(event.x) < self._photo.width()
                    and 0 <= self.canvas.canvasy(event.y) < self._photo.height()):
                self._set_destination(index, self._displayed_page, point)
            else:
                self.status.set("页面或选中项已改变，请重新设置书签落点。")
            return "break"
        if self.busy or self.region_tool.get() == "浏览":
            return
        self._region_drag = self._canvas_point(event)
        return "break"

    def _region_motion(self, event):
        end = self._canvas_point(event)
        if self._region_drag is None or end is None or self.busy:
            return
        self.canvas.delete("region_drag")
        width, height = self._photo.width(), self._photo.height()
        x, y = self._region_drag
        if self.region_tool.get() == "框选目录区域":
            self.canvas.create_rectangle(x * width, y * height, end[0] * width, end[1] * height,
                                         outline="#1864ab", width=2, dash=(5, 3), tags="region_drag")
        else:
            self.canvas.create_line(end[0] * width, 0, end[0] * width, height,
                                    fill="#d36b00", width=2, tags="region_drag")
        return "break"

    def _region_end(self, event):
        end = self._canvas_point(event)
        start, self._region_drag = self._region_drag, None
        self.canvas.delete("region_drag")
        if start is None or end is None or self.busy:
            return
        try:
            page = self._displayed_page
            if page is None:
                return
            region = dict(self.page_regions.get(page, {}))
            if self.region_tool.get() == "框选目录区域":
                rect = [min(start[0], end[0]), min(start[1], end[1]), max(start[0], end[0]), max(start[1], end[1])]
                if rect[2] - rect[0] < .015 or rect[3] - rect[1] < .015:
                    self.preview_status.set("框选区域太小，请重新拖动。")
                    return
                region["rect"] = rect
                if "split" in region and not rect[0] < region["split"] < rect[2]:
                    region.pop("split")
            else:
                rect = region.get("rect", [0, 0, 1, 1])
                if not rect[0] < end[0] < rect[2]:
                    self.preview_status.set("分栏线须位于识别区域内部。")
                    return
                region.update(split=end[0], mode="double")
            self.page_regions[page] = region
            self.region_tool.set("浏览")
            self._draw_overlays()
            self._schedule_draft()
            hint = "分栏线须位于两栏空白，避开标题与页码；" if "split" in region else ""
            self.preview_status.set(f"已设置 PDF 第 {page} 页的识别范围；{hint}点击识别后生效。")
            offer = self._vision_drag_page == (self._displayed_pdf, page)
            self._vision_drag_page = None
            if offer:
                self.review_region_with_ai()
        except ValueError as error:
            self.preview_status.set(str(error))
        return "break"

    def clear_page_region(self):
        if self.busy:
            return
        try:
            page = optional_page(self.preview_page.get(), "目录页码")
            self.page_regions.pop(page, None)
            self._draw_overlays()
            self._schedule_draft()
            self.preview_status.set("已清除此页的人工区域/分栏设置；下次使用原布局识别。")
        except ValueError as error:
            self.preview_status.set(str(error))

    def _reveal_source_rect(self, rect):
        x0, y0, x1, y1 = rect
        for lo, hi, pixels, view, move in (
                (x0, x1, self._photo.width(), self.canvas.xview(), self.canvas.xview_moveto),
                (y0, y1, self._photo.height(), self.canvas.yview(), self.canvas.yview_moveto)):
            visible = view[1] - view[0]
            if visible > 0 and (lo < view[0] or hi > view[1]):
                margin = 6 / pixels
                move(max(0, lo - margin if lo < view[0] or hi - lo >= visible else hi - visible + margin))

    def _fit_preview_canvas(self, event=None):
        if self._photo is None:
            return
        # Center short axes by expanding the viewport around the page. Paper
        # coordinates stay at (0, 0) for OCR rectangles and bookmark targets.
        w, h = self._photo.width(), self._photo.height()
        if self.output_host is not None:
            width = event.width if event else self.canvas.winfo_width()
            height = event.height if event else self.canvas.winfo_height()
            # The first render can finish before the split view gets its size.
            # A 1x1 viewport would crop the page to the bookmark on every reopen.
            if width <= 1 or height <= 1:
                return
            x, y = max(0, width - w), max(0, height - h)
            region = (-(x // 2), -(y // 2), w + (x + 1) // 2, h + (y + 1) // 2)
        else:
            region = (0, 0, w, h)
        if event is None or region != self._preview_region:
            self._preview_region = region
            self.canvas.configure(scrollregion=region)
        if self._pending_view_token is not None:
            token, self._pending_view_token = self._pending_view_token, None
            if token == self._render_token == self._displayed_token:
                if self._preview_center is not None:
                    # Settle the optional scrollbars once on draft restore; otherwise
                    # their width is subtracted from the centre on every reopen.
                    self.canvas.update_idletasks()
                self._position_preview(token)
                return
        if event is None:
            return
        # The dock can take part of the canvas after the original row was revealed.
        anchor = self._candidate_anchor
        if anchor and anchor[0] == self._displayed_page and anchor[1]:
            self._reveal_source_rect(anchor[1])

    def _position_preview(self, token):
        if self.closed or token != self._render_token or token != self._displayed_token:
            return
        center = self._preview_center
        anchor = self._zoom_anchor
        if anchor is None and center:
            anchor = (*center, self.canvas.winfo_width() // 2, self.canvas.winfo_height() // 2)
        restore_preview_anchor(self.canvas, self._photo, anchor or (0, 0, 0, 0))
        self._preview_center = self._zoom_anchor = None
        self._draw_overlays()
        if self._panel_restore and self._panel_restore[0] == token:
            x, y = self._panel_restore[1]
            self.canvas.xview_moveto(x)
            self.canvas.yview_moveto(y)
            self._panel_restore = None
        self._record_displayed_page(token)

    def _draw_overlays(self):
        self._source_transition.finish()
        self.canvas.delete("source_underlay", "review_overlay")
        if self._photo is None:
            return
        page = self._displayed_page
        if page is None:
            return
        width, height = self._photo.width(), self._photo.height()
        region = self.page_regions.get(page, {})
        if "rect" in region:
            x0, y0, x1, y1 = region["rect"]
            self.canvas.create_rectangle(x0 * width, y0 * height, x1 * width, y1 * height,
                                         outline="#1864ab", width=2, dash=(6, 3), tags="review_overlay")
        if "split" in region:
            x = region["split"] * width
            self.canvas.create_line(x, 0, x, height, fill="#d36b00", width=2, dash=(6, 3), tags="review_overlay")
        anchor = self._candidate_anchor
        index = self._index()
        reveal = self._reveal_target_point
        self._reveal_target_point = False
        if index is not None and self._preview_kind == "target" and anchor is None:
            entry = self.draft.entries[index]
            if entry.target_point is not None and entry.pdf_page == page:
                if reveal:
                    x, y = entry.target_point
                    self._reveal_source_rect((x, y, x, y))
                from bookmark_destinations import draw_point
                draw_point(self.canvas, width, height, entry.target_point, tag="review_overlay")
        if anchor is None and self._preview_kind == "source" and index is not None:
            entry = self.draft.entries[index]
            anchor = entry.source_page, entry.source_rect
        if not anchor or anchor[0] != page or not anchor[1]:
            self._last_source_rect = None
            return
        x0, y0, x1, y1 = anchor[1]
        rect = (x0 * width, y0 * height, x1 * width, y1 * height)
        self.canvas.create_rectangle(*rect, outline="#26362f", width=3, tags="source_underlay")
        line = self.canvas.create_rectangle(*rect, outline="#fff8da", width=1, tags="review_overlay")
        location = self._displayed_pdf, page, tuple(anchor[1])
        if self._last_source_rect != location:
            # Reveal just the clipped edge. Zoom and a visible row keep their position.
            self._reveal_source_rect(anchor[1])
            def highlight(progress):
                color = "#%02x%02x%02x" % (255, round(205 + 43 * progress), round(100 + 118 * progress))
                self.canvas.itemconfigure(line, outline=color)
            self._source_transition.play(highlight, duration=.15)
        self._last_source_rect = location

    def _fit_reference_page(self, page):
        # A suggested destination is provisional. Show the whole line until the user
        # zooms or adopts it, and keep the normal target magnification unchanged.
        active = self._page_view_button(page)
        return (active is self._source_button or
                (self._suggested_page is not None and not self._candidate_anchor
                 and page == self._suggested_page[1] and active is self._target_button))

    def _source_scale(self):
        # Reserve the actual vertical bar even when the preceding page was short.
        width = self._canvas_frame.winfo_width()
        if width <= 1 and self.window.winfo_viewable():
            self._canvas_frame.update_idletasks()
            width = self._canvas_frame.winfo_width()
        if width <= 1:
            return 1.0
        space = width - self._source_bar.winfo_reqwidth() - 4
        return round(max(.2, min(1.0, space / 650)), 6)

    def _source_resized(self, event):
        if self._source_frame_width == event.width:
            return
        self._source_frame_width = event.width
        if self._fit_after is not None:
            self.window.after_cancel(self._fit_after)
            self._fit_after = None
        if self.closed or (self._source_future is None and
                (not self._auto_source_width or not self._preview_key or not self._fit_reference_page(self._preview_key[1]))):
            return
        # Tk can spend longer than the debounce interval painting a single
        # frame. Let queued Configure events win both before and after the timer.
        self._fit_after = self.window.after_idle(self._arm_source_fit)

    def _arm_source_fit(self):
        self._fit_after = self.window.after(165, self._queue_source_fit)

    def _queue_source_fit(self):
        self._fit_after = self.window.after_idle(self._fit_source)

    def _fit_source(self):
        self._fit_after = None
        if self._source_future is not None and not self.closed and not self.busy:
            # Refit the actual row once after dragging, including at manual page zoom.
            self._update_source_crop(candidate_line=bool(self._candidate_anchor), refit=True)
        if (self.closed or self.busy or not self._auto_source_width or not self._preview_key
                or self._page_jump_pending() or self._visit_request or not self.canvas.winfo_viewable()
                or not self._fit_reference_page(self._preview_key[1])):
            return
        scale = self._source_scale()
        if self._preview_scale == scale:
            return
        if self._displayed_page == self._preview_key[1]:
            self._zoom_anchor = preview_anchor(self.canvas, self._photo)
        self._preview_scale = scale
        self.preview_zoom.set(f"{scale:.0%}")
        self.show_page(keep_view=True, reuse=True)

    def _cancel_zoom(self):
        if self._fit_after is not None:
            self.window.after_cancel(self._fit_after)
            self._fit_after = None
        if self._zoom_after is not None:
            self.window.after_cancel(self._zoom_after)
            self._zoom_after = None

    def _preview_wheel(self, event):
        if self.closed or self.busy:
            return "break"
        return self._wheel.handle(event, self.canvas, self.zoom_preview)

    def zoom_preview(self, factor, *, point=None):
        if self.closed or self.busy or not self.pdf.get().strip() or not self.preview_page.get().strip():
            return
        if factor < 1.0 and self._preview_scale < 0.5:
            return
        scale = round(max(0.5, min(3.0, self._preview_scale * factor)), 6)
        self._auto_source_width = False
        if scale == self._preview_scale:
            return
        self._zoom_anchor = preview_anchor(self.canvas, self._photo, point)
        self._preview_scale = scale
        self.preview_zoom.set(f"{scale:.0%}")
        self._render_token += 1
        if self._render_future is not None:
            self._render_future.cancel()
        self._cancel_zoom()
        self._zoom_after = self.window.after(120, lambda: self.show_page(keep_view=True))

    def reset_preview_zoom(self):
        self.zoom_preview(1 / self._preview_scale)

    def _capture_page_position(self):
        if (self._visit_index >= 0 and self._displayed_page is not None and self._preview_key
                and self._displayed_page == self._page_visits[self._visit_index][0]):
            self._page_visits[self._visit_index] = (self._displayed_page, self._preview_key[2],
                                                     self.canvas.xview()[0], self.canvas.yview()[0])

    def _record_displayed_page(self, token):
        if self._displayed_token != token:
            return
        self._mark_page_view(self._displayed_page)
        if self._visit_request is not None and self._visit_request[0] == token:
            self._visit_index = self._visit_request[1]
            self._visit_request = None
            _, _, x, y = self._page_visits[self._visit_index]
            self.canvas.xview_moveto(x)
            self.canvas.yview_moveto(y)
        elif self._visit_index < 0 or self._page_visits[self._visit_index][0] != self._displayed_page:
            del self._page_visits[self._visit_index + 1:]
            self._page_visits.append((self._displayed_page, self._preview_key[2],
                                      self.canvas.xview()[0], self.canvas.yview()[0]))
            if len(self._page_visits) > 48:
                del self._page_visits[0]
            self._visit_index = len(self._page_visits) - 1

    def _page_view_button(self, page):
        if page is None or self.draft is None:
            return None
        if self._candidate_anchor:
            if page == self._candidate_anchor[0]:
                return self._source_button
            return self._target_button if page == self._candidate_target else None
        index = self._index()
        entry = self.draft.entries[index] if index is not None and index < len(self.draft.entries) else None
        source = (entry is not None and page == entry.source_page) or page in self.draft.toc_pages
        target = entry is not None and (page == entry.pdf_page or (
            self._suggested_page and entry is self._suggested_page[0] and page == self._suggested_page[1]))
        if source and (not target or self._preview_kind in ("source", "toc")):
            return self._source_button
        return self._target_button if target else None

    def _page_caption(self, page, active):
        """The printed number describes the linked destination, never a neighbouring PDF page."""
        if self.draft is None:
            return f"PDF 第 {page} 页（只读预览）", ""
        total = self.draft.page_count
        parts = [f"只读 · 目录原页 {page}/{total}" if active is self._source_button else f"只读 · PDF {page} / {total}"]
        title = ""
        if self._candidate_anchor and active is not None:
            label = "对照原页" if active is self._source_button else "候选目标"
            if self._candidate_anchor[0] is None:
                label = "无原页 · 原条目目标"
            return f"只读 · {label} {page}/{total}", "当前预览跟随右侧差异。选择其他目录行可退出联动。"
        index = self._index() if active is not None else None
        if index is not None and 0 <= index < len(self.draft.entries):
            entry = self.draft.entries[index]
            if active is self._target_button and page == entry.pdf_page:
                title = entry.title
                if entry.printed_page is not None:
                    parts.append(f"印刷页 {entry.printed_page}")
            elif active is self._source_button and page == entry.source_page:
                title = entry.title
                if valid_target(entry, self.draft.page_count):
                    parts[0] += f" → 目标 PDF {entry.pdf_page}"
        return " · ".join(parts), title

    def _mark_page_view(self, page):
        active = self._page_view_button(page)
        offer = (self._suggested_page and not self._candidate_anchor and page is not None and page == self._displayed_page
                 and self._displayed_token == self._render_token and active is not self._source_button
                 and self._index() is not None and len(self.tree.selection()) == 1
                 and self.draft.entries[self._index()] is self._suggested_page[0])
        if offer:
            self._use_page_button.configure(text=f"采用第 {page} 页")
            if not self._use_page_button.winfo_manager():
                self._use_page_button.pack(side="right", before=self._use_page_button.master.pack_slaves()[0])
        elif self._use_page_button.winfo_manager():
            self._use_page_button.pack_forget()
        if (page is not None and page == self._displayed_page and self._displayed_token == self._render_token
                and self.preview_status.get() == self._last_page_caption):
            caption, title = self._page_caption(page, active)
            if offer:
                entry, proposed = self._suggested_page
                delta = proposed - entry.printed_page
                caption = (f"候选 PDF {page} · 前后偏移 {delta:+d}" if page == proposed
                           else f"查看 PDF {page} · 原候选 {proposed}")
                title = f"{entry.title} · 印刷第 {entry.printed_page} 页。请核对正文后再采用。"
            self._page_hint_tip.text = title
            if self._last_page_caption != caption:
                self._last_page_caption = caption
                self.preview_status.set(caption)
        elif page is None:
            self._page_hint_tip.text = ""
        if active is not self._active_page_button:
            if self._active_page_button is not None:
                self._active_page_button.state(["!selected"])
            if active is not None:
                active.state(["selected"])
            self._active_page_button = active

    def _adjacent_visit(self, step):
        if self._visit_request is not None and self._visit_request[0] == self._render_token:
            return self._visit_request[1] + step
        if step < 0 and self._displayed_page is None and self._visit_index >= 0 and (
                not self._preview_key or str(self._page_visits[self._visit_index][0]) != self.preview_page.get()):
            return self._visit_index
        return self._visit_index + step

    def _update_visit_menu(self):
        for label, step in (("返回上个浏览位置", -1), ("前往下个浏览位置", 1)):
            available = not self.busy and 0 <= self._adjacent_visit(step) < len(self._page_visits)
            self.preview_fit_menu.entryconfigure(label, state="normal" if available else "disabled")

    def _visit_key(self, event, step):
        key = "Alt+Left" if step < 0 else "Alt+Right"
        for action, assigned in self.shortcut_profile.overrides.items():
            if assigned == key and (event.widget is self.tree or COMMANDS[action]["scope"] == "目录工作台"):
                return
        self._visit_page(step)
        return "break"

    def _visit_page(self, step):
        index = self._adjacent_visit(step)
        if 0 <= index < len(self._page_visits):
            self.show_page(visit=index)

    def show_page(self, *, keep_view=False, reuse=False, visit=None):
        if self.busy or self.closed:
            return
        try:
            pdf = self._pdf_path()
            document = pdf_identity(pdf)
            if document != self._visit_document:
                self._page_visits.clear()
                self._visit_document = document
                self._visit_request, self._visit_index = None, -1
            self._capture_page_position()
            if visit is None:
                page = optional_page(self.preview_page.get(), "查看页码")
            else:
                if not 0 <= visit < len(self._page_visits):
                    return
                page, self._preview_scale, _, _ = self._page_visits[visit]
                self.preview_zoom.set(f"{self._preview_scale:.0%}")
            if page is None:
                raise ValueError("请填写要查看的 PDF 页码。")
            if self.draft and page > self.draft.page_count:
                raise ValueError(f"PDF 共 {self.draft.page_count} 页。")
        except (ValueError, OSError) as error:
            self.preview_status.set(str(error))
            return
        # Choose the render size before submitting a page. A Configure event must
        # never start another PDF render while the window or sash is being dragged.
        if self._auto_source_width and visit is None and not keep_view:
            scale = self._source_scale() if self._fit_reference_page(page) else 1.0
            if scale != self._preview_scale:
                self._preview_scale = scale
                self.preview_zoom.set(f"{scale:.0%}")
        key = document, page, self._preview_scale
        if self.preview_page.get() != str(page):
            self.preview_page.set(str(page))
        if self.draft is None and not self._browse_before_draft:
            self._browse_before_draft = True
            self._apply_focus_mode(persist=False)
        caption = f"PDF 第 {page} 页（只读预览）"
        self._hide_preview_hint()
        if reuse and key == self._preview_key and self._render_context and self._render_context[0] == self._render_token:
            if self._displayed_token == self._render_token:
                if self.preview_status.get() != self._last_page_caption:
                    self._last_page_caption = caption
                    self.preview_status.set(caption)
                self._mark_page_view(page)
                self._draw_overlays()
            return
        same_page = self._preview_key is not None and self._preview_key[:2] == key[:2]
        self._preview_key = key
        self._update_page_forward()
        self._cancel_zoom()
        if not keep_view:
            self._preview_center = self._zoom_anchor = None
        self._render_token += 1
        token = self._render_token
        self._visit_request = (token, visit) if visit is not None else None
        self._render_context = (token, pdf, page, caption)
        self._displayed_page = self._displayed_pdf = self._displayed_token = None
        if not same_page:
            self._mark_page_view(None)
        if self._render_future is not None:
            self._render_future.cancel()
        self.preview_status.set(f"正在载入 · {caption}")
        if not (same_page and keep_view):
            self.canvas.delete("all")
            self._photo = None
            self._wheel.remainder = 0
        scale = self._preview_scale

        def work():
            if self.closed or token != self._render_token:
                return
            try:
                began = time.perf_counter()
                key = (document, page, round(650 * scale), round(850 * scale), 2.0 * scale, None)
                png = self.session_cache.get("preview", key, document=document)
                cached = png is not None
                if png is None:
                    png = render_page(pdf, page, max_width=round(650 * scale), max_height=round(850 * scale),
                                      max_scale=2.0 * scale)
                if self.closed or token != self._render_token:
                    return
                if pdf_identity(pdf) != document:
                    raise ValueError("PDF 已变化，请重新查看页面。")
                if not self.closed and token == self._render_token:
                    if not cached:
                        self.session_cache.put("preview", key, png, document=document)
                    self.preview_timings = {"seconds": time.perf_counter() - began,
                                            "cached": cached, "png_bytes": len(png)}
                    self.events.put(("render", token, png))
            except Exception as error:
                if not self.closed and token == self._render_token:
                    self.events.put(("render_error", token, str(error)))

        if self._render_idle is not None:
            self.window.after_cancel(self._render_idle)
        def submit():
            self._render_idle = None
            if self.closed or token != self._render_token:
                return
            try:
                self._render_future = self.executor.submit(work)
                if self._poll_after is not None:
                    self.window.after_cancel(self._poll_after)
                    # A cached page often finishes before the next frame. Check once
                    # promptly, then let the regular pending/idle cadence take over.
                    self._poll_after = self.window.after(4, self._poll)
            except RuntimeError as error:
                self.preview_status.set(str(error))
        if reuse:
            self._render_idle = self.window.after_idle(submit)
        else:
            submit()

    def _set_save_problem(self, message=""):
        if message:
            self.save_problem.set(message)
            if not self._save_problem_label.winfo_manager():
                self._save_problem_label.pack(side="bottom", fill="x", pady=(0, 4), before=self.body)
        elif self.save_problem.get():
            self.save_problem.set("")
            self._save_problem_label.pack_forget()

    def _prepare_save(self):
        self._commit_edit()
        if self._draft_identity is not None and pdf_identity(self.draft.pdf_path)[1:] != self._draft_identity:
            raise BookmarkError("PDF 自载入后已经改变，请重新载入。")
        return to_toc(self.draft, require_confirmation=self.recognition_profile.require_confirmation)

    def _show_output_error(self, error):
        if isinstance(error, OutlineEntryError):
            if self._locate_issue(error.index) and not valid_target(self.draft.entries[error.index], self.draft.page_count):
                self._show_fields(True)
                self._field_widgets[str(self.target)].focus_set()
        elif not isinstance(error, ValueError) or not self._validate_fields(focus=True):
            self._error(error)
        self._set_save_problem(str(error))
        self._fit_issue_action()

    def _prepare_save_target(self):
        if self.closed or self.busy:
            return None
        try:
            self._prepare_save()
            target = self._save_target()
        except (BookmarkError, ValueError, OSError) as error:
            self._show_output_error(error)
            return None
        self._set_save_problem()
        return target

    def _save_target(self):
        default = self._loaded_json or self._pdf_path().with_suffix(".toc.json")
        if self.save_mode.get() == "custom":
            directory = self.save_dir.get().strip()
            if not directory:
                raise ValueError("请选择自定义保存目录，或切换到原目录。")
            folder = Path(directory).expanduser().absolute()
            if not folder.is_dir():
                raise ValueError("自定义保存目录不存在，请重新选择。")
            return folder / default.name
        return Path(default)

    def _update_save_location(self):
        try:
            target = self._save_target()
            self.save_location.set(f"保存位置（自动记住）：{target}")
        except (ValueError, OSError) as error:
            self.save_location.set(f"保存位置：{error}")
        self._save_location_tip.text = self.save_location.get()
        if self.save_mode.get() == "custom":
            self._save_dir_entry.grid(row=0, column=2, sticky="ew")
            self._save_dir_button.grid(row=0, column=3, padx=(6, 0))
            self._save_location_label.grid(row=1, column=0, columnspan=4, sticky="ew")
        else:
            self._save_dir_entry.grid_remove()
            self._save_dir_button.grid_remove()
            self._save_location_label.grid(row=0, column=2, columnspan=2, sticky="ew")

    def _persist_settings(self):
        updates = {"editor_topmost": self.topmost.get(), "toc_save_dir": self.save_dir.get(),
                   "toc_save_mode": self.save_mode.get(),
                   "editor_confirm_multi_delete": self.confirm_multi_delete.get(),
                   "editor_focus_mode": self.focus_mode.get(),
                   "focus_mode": self.focus_mode.get(),
                   "editor_pane_ratio": self._pane_memory.snapshot(),
                   "editor_column_widths": self._column_memory.snapshot()}
        if not self.embedded:
            updates["editor_geometry"] = self.window.winfo_toplevel().geometry()
        self.editor_settings.update(updates)
        if self.on_settings_changed:
            self.on_settings_changed(updates)

    def _set_topmost(self):
        if not self.embedded or self.window.winfo_ismapped():
            self.window.winfo_toplevel().attributes("-topmost", self.topmost.get())
        self._persist_settings()

    def _save_setting_changed(self, *_):
        self._set_save_problem()
        self._update_save_location()
        self._persist_settings()

    def _choose_save_dir(self):
        initial = self.save_dir.get().strip()
        if not initial and self.pdf.get().strip():
            initial = str(Path(self.pdf.get().strip()).expanduser().parent)
        value = filedialog.askdirectory(parent=self.window, title="选择 JSON 保存目录",
                                        initialdir=initial)
        if value:
            self.save_dir.set(value)
            self.save_mode.set("custom")

    def _save_to(self, filename):
        target = Path(filename).expanduser().absolute()
        if target.suffix.lower() != ".json" or target.resolve() == Path(self.draft.pdf_path).resolve():
            message = "目录须保存为 .json 文件，不能覆盖 PDF。"
            self._set_save_problem(message)
            self._error(message)
            return
        self._close_inline()
        self.status.set("正在校验并保存目录 JSON…")
        draft, revision = self.draft, self._draft_identity
        strict = self.recognition_profile.require_confirmation
        self._run("saved", lambda: save_toc(draft, target, require_confirmation=strict, expected_revision=revision))

    def _close_write_sheet(self, *, focus=False):
        if self._write_sheet is not None:
            if not self.closed:
                self._footer.pack(side="bottom", fill="x", before=self._write_sheet)
            self._write_sheet.destroy()
            self._write_sheet = None
            self._apply_focus_mode(persist=False)
            if focus:
                self.write_pdf_button.focus_set()

    def _current_write_payload(self):
        outline = self._prepare_save()
        if self.book_workspace.active(self._book_id):
            raise BookmarkError("这本书仍有识别任务，请等待任务完成或先取消。")
        return outline

    def _repair_before_write(self):
        # A filtered view must expose hidden blockers before changing any rows.
        return (self.draft is not None and self._summary_counts is not None and self._summary_counts[3] > 0
                and not self._filter_active and not self.recognition_profile.require_confirmation)

    def preview_current_write(self, *, repaired=0):
        if self.closed or self.busy or self.output_host is None:
            return
        self._close_write_sheet()
        if not repaired and self._repair_before_write():
            if not self._apply_auto(report=True):
                return
            if self._repair_before_write() and not self.book_workspace.active(self._book_id):
                self.locate_missing_targets(preview_write=True)
                return
        try:
            outline = self._current_write_payload()
            pdf, identity, source_json = self._pdf_path(), self._draft_identity, self._loaded_json
        except (BookmarkError, ValueError, OSError) as error:
            self._show_output_error(error)
            return
        from bookmarks_core import inspect_pdf
        def prepare():
            plan = inspect_pdf(pdf, source_json, outline=outline)
            if identity is not None and pdf_identity(pdf)[1:] != identity:
                raise BookmarkError("准备写入期间 PDF 已变化，请重新载入。")
            from current_write_ui import write_difference
            return plan, outline, repaired, write_difference(plan)
        self._set_save_problem()
        self.status.set("正在核对书签目标和原 PDF…")
        self._run("write_preview", prepare)

    def _offer_current_write(self, plan, outline, repaired=0, difference=None):
        from current_write_ui import CurrentWriteSheet
        def confirm(options):
            if self.closed or self.busy:
                return
            try:
                if self._pdf_path() != plan.pdf_path or self._current_write_payload() != outline:
                    raise BookmarkError("目录已修改，请重新预览写入。")
            except (BookmarkError, ValueError, OSError) as error:
                self._close_write_sheet(focus=True)
                if isinstance(error, OutlineEntryError):
                    self._show_output_error(error)
                else:
                    self._set_save_problem(str(error))
                return
            self._close_write_sheet()
            self.status.set("正在写入并校验当前 PDF…")
            self._run("write_current", lambda: self.output_host.write_workspace_plan(plan, options, self.store))
        self._close_write_sheet()
        origin = None
        draft = self.draft

        def review(token):
            nonlocal origin
            if self.busy or self.closed or not self.draft or not self._apply_auto(report=True):
                return False
            try:
                self._same_pdf()
                if self._pdf_path() != plan.pdf_path or self.draft is not draft:
                    raise ValueError("书籍或草稿已变化，请重新预览。")
            except (OSError, ValueError) as error:
                self.status.set(str(error))
                return False
            if token is None:
                if origin:
                    query, mode, context, self._preview_kind, self._browse_context, self._lane_return, auto = origin
                    self.search_text.set(query)
                    self.filter_mode.set(mode)
                    if auto:
                        self._lane_auto_source = True
                        self.source_compare.set(True)
                    self._refresh(record=False, restore_context=context)
                    origin = None
                    self.status.set("已回到原位置，可继续核对写入摘要。")
                return True
            if origin is None:
                origin = (self.search_text.get(), self.filter_mode.get(), self._capture_review_context(),
                          self._preview_kind, self._browse_context, self._lane_return, self._lane_auto_source)
            return self._review_repair(token)

        sheet = CurrentWriteSheet(self._footer.master, plan, self.output_host.current_write_options(),
                                  difference=difference, on_confirm=confirm, repairs=self._recent_repairs(), review=review,
                                  on_cancel=lambda: self._close_write_sheet(focus=True))
        self._write_sheet = sheet
        sheet.pack(side="bottom", fill="x", before=self._footer, pady=(3, 0))
        self._footer.pack_forget()
        self._apply_focus_mode(persist=False)
        sheet.cancel_button.focus_set()
        prefix = f"本机补全了 {repaired} 项目标页，可取消预览后撤销。" if repaired else ""
        self.status.set(prefix + "核对下方摘要，展开「写入详情」可逐处对照。")

    def follow_written_pdf(self, path, revisions):
        before, written = revisions
        if (self.closed or self.draft is None or Path(self.draft.pdf_path) != Path(path)
                or self._draft_identity not in (None, before)):
            return
        self._draft_identity = written
        self._discard_candidate_view()
        self._schedule_draft()

    def _current_write_done(self, result):
        path = Path(self.draft.pdf_path)
        written = result["status"] == "written"
        self.book_workspace.mark(path, "writing", "已写入" if written else "已跳过", book_id=self._book_id)
        if written:
            self._repair_rows.clear()
            self._update_summary()
            self.follow_written_pdf(path, result["pdf_revisions"])
        self.output_host.current_write_finished(path, result)
        messages = [result["message"], *result.get("warnings", [])]
        if written and not result.get("warnings") and len(self.book_workspace.rows) > 1:
            messages.append("可从「目录工具」打开下一本待校对的书。")
        self.status.set(" ".join(messages).strip())
        self.write_pdf_button.focus_set()

    def save(self):
        target = self._prepare_save_target()
        if target is None:
            return
        if target.exists() and not messagebox.askyesno("覆盖目录 JSON", f"目录 JSON 已存在，是否覆盖？\n\n{target}", parent=self.window):
            return
        self._save_to(target)

    def save_as(self):
        default = self._prepare_save_target()
        if default is None:
            return
        filename = filedialog.asksaveasfilename(parent=self.window, title="保存目录 JSON", initialdir=str(default.parent),
                                               initialfile=default.name, defaultextension=".json",
                                               filetypes=[("目录 JSON", "*.json")], confirmoverwrite=True)
        if filename:
            self._save_to(filename)

    def _error(self, error):
        messagebox.showerror("目录未完成", str(error), parent=self.window)

    def close(self):
        self._cancel_title_search()
        self._cancel_issue_refresh()
        if self.closed:
            return
        if self.busy and self._active_action in ("saved", "write_current"):
            self.status.set("正在保存目录或写入 PDF，请等待完成。")
            return
        if self.store and self.draft is not None:
            if self.auto_save.get() and not self._autosave_blocked:
                saved = self.save_draft(report=False)
                if not saved and self.on_settings_changed and not self.busy:
                    if not messagebox.askyesno("草稿未保存", "暂存失败。是否仍关闭？当前内存中的修改可能无法恢复。", parent=self.window):
                        return
            elif self.on_settings_changed and not self.busy and (self._dirty_fields or self._saved_state != self._history_state()):
                answer = messagebox.askyesnocancel("保留校对草稿", "是否暂存当前校对草稿后关闭？", parent=self.window)
                if answer is None or answer and not self.save_draft():
                    return
        self._cancel_book_tasks()
        self.closed = True
        self._last_comparison = None
        if self._edit_fit_after is not None:
            self.window.after_cancel(self._edit_fit_after)
            self._edit_fit_after = None
        self._close_write_sheet()
        self._pending_document_result = None
        self.book_workspace.review_progress(self._book_id, None)
        self.book_workspace.set_current_book(-1)
        if self._recognizing_book:
            path, book_id = self._recognizing_book
            self.book_workspace.mark(path, "review", "已取消", book_id=book_id)
            self._recognizing_book = None
        if self._local_settings is not None:
            self.recognition_profile.session_key = ""
            self._local_settings = None
        self._stop_crop()
        for window in tuple(self._review_windows.values()):
            if window.winfo_exists():
                window.destroy()
        self._review_windows.clear()
        self._persist_settings()
        self._pane_memory.close()
        self._column_memory.close()
        self.cancel.set()
        self._render_token += 1
        if self._render_future is not None:
            self._render_future.cancel()
        self._cancel_zoom()
        if self._render_idle is not None:
            self.window.after_cancel(self._render_idle)
            self._render_idle = None
        if getattr(self, "_poll_after", None) is not None:
            self.window.after_cancel(self._poll_after)
        self._cancel_edit_timer()
        self._close_inline()
        for variable, callback in self._variable_traces:
            variable.trace_remove("write", callback)
        self._variable_traces.clear()
        for target, sequence, callback in self._shortcut_bindings:
            target.unbind(sequence, callback)
        self._shortcut_bindings.clear()
        self.shortcut_profile.unsubscribe(self._refresh_shortcuts)
        self._clear_command_bindings()
        if self._owns_shortcut_profile:
            self.shortcut_profile.close()
            owner = self.window.winfo_toplevel()
            if getattr(owner, "_pdf_shortcut_profile", None) is self.shortcut_profile:
                delattr(owner, "_pdf_shortcut_profile")
        self._photo = None
        try:
            while True:
                self.events.get_nowait()
        except queue.Empty:
            pass
        self.history = UndoHistory(limit=80)
        if self._own_workspace:
            self.book_workspace.close()
        self.book_workspace = None
        self.window.destroy()
        callback = self.on_closed
        self._open_settings = None
        self.output_host = None
        self.on_saved = self.on_settings_changed = self.on_closed = self.task_guard = self.on_theme_changed = None
        if callback:
            callback()


def open_editor(parent, executor, pdf_path=None, toc_path=None, on_saved=None, mode=None,
                editor_settings=None, on_settings_changed=None, draft_dir=None, host=None,
                on_closed=None, task_guard=None, theme_var=None, on_theme_changed=None,
                topmost_var=None, focus_var=None, recognition_profile=None, open_settings=None, book_workspace=None,
                output_host=None):
    """Open an editor sharing the main window's serialized PDF worker."""
    return TocEditor(parent, executor, pdf_path, toc_path, on_saved, mode, editor_settings,
                     on_settings_changed, draft_dir, host, on_closed, task_guard, theme_var, on_theme_changed,
                     topmost_var, focus_var, recognition_profile, open_settings, book_workspace, output_host)
