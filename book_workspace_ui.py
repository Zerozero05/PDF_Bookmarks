"""Non-modal, persistent book list and bounded background recognition."""
from collections import defaultdict, deque
from contextlib import nullcontext
import json
import multiprocessing
import sqlite3
from pathlib import Path
import tkinter as tk
from tkinter import filedialog, font as tkfont, messagebox, ttk
from uuid import uuid4

from tkinterdnd2 import COPY, DND_FILES, REFUSE_DROP
from book_workspace import EMBEDDED_REFERENCE, LOCAL, REVIEW, VISION, BookRegistry, review_json_path, worker
from gui_support import dropped_pairs
from session_cache import document_path, pdf_identity
from ui_layout import book_suffixes, citation_parts, fit_book_title, menu_group, shared_prefixes, visible_cells
from ui_theme import BOOK_CHECK_GAP, DetailTransition, add_tooltip, book_pointer, book_status_icons


def _status_group(state):
    if "失败" in state or "中断" in state:
        return "失败"
    if state in ("已写入", "已校对", "已保存"):
        return "已完成"
    return "处理中" if state.endswith("中") else "待校对"


def _status_tag(state):
    if state in ("已登记", "已取消", "已跳过"):
        return "book_neutral"
    return {"失败": "book_error", "已完成": "book_done",
            "处理中": "book_busy", "待校对": "book_pending"}[_status_group(state)]


class BookWorkspace:
    def __init__(self, dock, path, profile, *, open_editor, open_settings, report, use_for_write=None):
        self.dock, self.path, self.profile = dock, path, profile
        self.get_editor, self.open_settings = open_editor, open_settings
        self.report, self.use_for_write = report, use_for_write
        self.registry = BookRegistry(path)
        self.pending, self.running = deque(), {}
        self.ctx = multiprocessing.get_context("spawn")
        self.window = self.tree = self.timer = self.refresh_after = None
        self.visibility_changed = None
        self.dock.on_close = self.hide
        self.dock.on_mode_changed = self._mode_changed
        self.dock.on_width_changed = self._remember_width
        self.live = {}
        self.rows, self._displayed = {}, {}
        self._search_after = self._unfiltered_view = None
        self._filtered_selection = None
        self._search_terms = ()
        self._fit_titles_after = None
        self._fitted_titles = {}
        self._fitted_view = self._marker_box = self._metrics_key = None
        self._prefix_lengths = {}
        self._name_variants = {}
        self._hovered = None
        self._last_revision = None
        self._selection_after = self._saved_selection = None
        self.removal_generation = 0
        self._removed_at = {}
        self.current_book_id = -1

    @property
    def db(self):
        return self.registry.db

    def _build(self):
        frame = self.window = self.dock.panel = ttk.Frame(self.dock.panel_parent, padding=(4, 8, 8, 8))
        frame.columnconfigure(0, weight=1)
        frame.rowconfigure(2, weight=1)
        title = ttk.Frame(frame)
        title.grid(row=0, sticky="ew", padx=(14, 0), pady=(0, 4))
        shelf_title = ttk.Label(title, text="书单", style="PaneHeading.TLabel")
        shelf_title.pack(side="left")
        add_tooltip(shelf_title, "▸ 标出当前校对的书。点「书名」显示勾选框，也可用 Ctrl、Shift 或空格多选。")
        self._count = tk.StringVar(frame)
        self.search_toggle = ttk.Button(title, text="查找", style="Disclosure.TButton",
                                        command=self._toggle_search)
        self.search_toggle.pack(side="right")
        add_tooltip(self.search_toggle, "在书单中查找书名或状态。也可在书单按 Ctrl+F。")
        tools = ttk.Frame(frame)
        tools.grid(row=1, sticky="ew", padx=(4, 0), pady=(0, 8))
        button = ttk.Menubutton(tools, text="操作", style="Secondary.TMenubutton")
        button.pack(side="right")
        add_book = ttk.Button(tools, text="添加书籍…", command=self.add, style="Secondary.TButton")
        add_book.pack(side="left", padx=(0, 8))
        add_tooltip(add_book, "添加 PDF 和配套的目录 JSON。可以多选，也可以拖到书单。")
        self.menu = menu = tk.Menu(button, tearoff=False, postcommand=self._update_menu)
        self.details_open = tk.BooleanVar(frame, False)
        menu.add_checkbutton(label="书籍详情", variable=self.details_open, command=self._show_detail)
        tasks = self.tasks_menu = menu_group(menu, "识别任务")
        tasks.add_command(label="开始所选", command=self.start)
        tasks.add_command(label="任务设置…", command=self.configure)
        tasks.add_command(label="重新识别所选 AI 页…", command=lambda: self.start(restart_ai=True))
        tasks.add_command(label="取消所选任务", command=self.cancel_selected)
        if self.use_for_write:
            menu.add_command(label="加入书签写入", command=self.write_selected)
        menu.add_separator()
        manage = self.manage_menu = menu_group(menu, "管理书单")
        self._pick_mode = tk.BooleanVar(frame, False)
        self._show_picks = self._has_batch = False
        self._pick_override = None
        manage.add_checkbutton(label="逐本勾选", variable=self._pick_mode, command=self._pin_pick_mode)
        for label, action in [("全选", self.select_all), ("移除所选", self.remove),
                              ("清空列表", lambda: self.remove(True))]:
            manage.add_command(label=label, command=action)
        layout = self.layout_menu = menu_group(menu, "侧栏布局")
        layout.add_command(label="切换停靠侧", command=self.switch_side)
        self.exterior_option = tk.BooleanVar(frame, value=self.dock.prefer_exterior)
        layout.add_checkbutton(label="优先贴靠窗外", variable=self.exterior_option,
                             command=self._change_exterior_preference)
        layout.add_command(label="收起书单", command=self.hide)
        button.configure(menu=menu)
        list_area = ttk.Frame(frame)
        list_area.grid(row=2, sticky="nsew")
        list_area.columnconfigure(0, weight=1)
        list_area.rowconfigure(1, weight=1)
        self.search_text = tk.StringVar(frame)
        self.search_entry = ttk.Entry(list_area, textvariable=self.search_text, width=1)
        self.search_entry.grid(row=0, sticky="ew", padx=(12, 0), pady=(0, 6))
        self.search_entry.grid_remove()
        self._search_trace = self.search_text.trace_add("write", self._queue_search)
        self.search_entry.bind("<Return>", self._enter_results)
        self.search_entry.bind("<KP_Enter>", self._enter_results)
        self.search_entry.bind("<Escape>", self._close_search)
        table = ttk.Frame(list_area)
        table.grid(row=1, sticky="nsew")
        table.columnconfigure(0, weight=1)
        table.rowconfigure(0, weight=1)
        self.tree = ttk.Treeview(table, columns=("name", "state"), displaycolumns=("state",),
                                 show="tree headings", selectmode="extended", style="BookList.Treeview")
        self.tree.heading("#0", text="书名", anchor="w", command=self._toggle_picks)
        self.tree.heading("state", text="状态")
        self._shelf_scope = tk.StringVar(frame, "全部书籍")
        self._scope_field = ttk.Combobox(list_area, textvariable=self._shelf_scope,
                                         values=("全部书籍", "待校对", "已完成", "处理中", "失败"),
                                         width=1, state="readonly")
        self._scope_field.grid(row=1, column=0, sticky="ew", padx=(12, 0), pady=(0, 6))
        self._scope_field.grid_remove()
        self._scope_field.bind("<<ComboboxSelected>>", lambda _: self._apply_search())
        table.grid_configure(row=2)
        list_area.rowconfigure(1, weight=0)
        list_area.rowconfigure(2, weight=1)
        self.tree.column("#0", width=130, minwidth=40)
        self.tree.column("state", anchor="w", stretch=False)
        self._compact_list = False
        # Keep the open book separate from the selection and out of the title column.
        self._current_marker = ttk.Label(table, text="▸", anchor="center", takefocus=False,
                                         style="BookMarker.TLabel")
        self._selection_line = ttk.Frame(table, style="Write.Rule.TFrame", takefocus=False)
        self._selection_motion = DetailTransition(self.tree)
        self._line_position = self._line_target = self._line_book = None
        self._set_book_metrics()
        self.tree.bind("<<ThemeChanged>>", self._set_book_metrics, add="+")
        self.tree.bind("<Configure>", self._fit_book_columns)
        self.tree.bind("<Map>", lambda _event: self._mark_selection(), add="+")
        scroll = ttk.Scrollbar(table, command=self.tree.yview)
        visible_start = 0.0

        def show_scroll(first, last):
            nonlocal visible_start
            first = float(first)
            if first != visible_start:
                visible_start = first
                self._search_tip.hide()
                self._clear_pointer()
            scroll.set(first, last)
            needed = first > 0 or float(last) < 1
            if needed != bool(scroll.winfo_manager()):
                if needed:
                    scroll.grid(row=0, column=1, sticky="ns")
                else:
                    scroll.grid_remove()
            self._mark_selection()
            self._queue_title_fit()
        self.tree.configure(yscrollcommand=show_scroll)
        from ui_theme import refresh_theme_widgets
        refresh_theme_widgets(self.tree)
        self.tree.grid(row=0, column=0, sticky="nsew", padx=(12, 0))
        add_tooltip(self.dock.grip, "拖动调整书单宽度，双击恢复自动宽度。键盘可用左右键调整，Home 恢复。")
        self._empty = ttk.Frame(table, style="Paper.TFrame")
        invitation = ttk.Frame(self._empty, style="Paper.TFrame")
        invitation.place(relx=.5, rely=.45, anchor="center")
        self._empty_title = ttk.Label(invitation, text="拖入书籍", style="PaperHeading.TLabel")
        self._empty_title.pack()
        self._empty_hint = ttk.Label(invitation, text="可一次添加多本 PDF", style="PaperDetail.TLabel")
        self._empty_hint.pack(pady=(3, 0))
        self._reset_search = ttk.Button(invitation, text="清除查找", command=self._close_search,
                                        style="Secondary.TButton")

        def view_is_current():
            # A timer can run after yview changes but before Tk reports the new scroll position.
            return self.tree.yview()[0] == visible_start

        self._search_tip = add_tooltip(
            self.search_entry, "输入书名、文件夹或状态，多个词用空格分开。Enter 进入结果，Esc 返回书单。",
            show_if=view_is_current)
        self._book_tip = add_tooltip(self.tree, "", show_if=view_is_current)
        self.tree.bind("<Motion>", self._book_at_pointer, add="+")
        for sequence in ("<Leave>", "<MouseWheel>", "<KeyPress>"):
            self.tree.bind(sequence, self._clear_pointer, add="+")
        self.detail = tk.StringVar(frame)
        details = self._detail_panel = ttk.Frame(frame, padding=(6, 4), style="Paper.TFrame")
        details.grid(row=3, sticky="ew", padx=(12, 0), pady=(8, 0))
        details.grid_remove()
        info = ttk.Label(details, textvariable=self.detail, width=1, anchor="w", justify="left",
                         style="PaperDetail.TLabel", wraplength=self.dock.panel_width() - 32)
        info.pack(fill="x")
        self._detail_path = tk.StringVar(frame)
        self._path_entry = ttk.Entry(details, textvariable=self._detail_path, width=1, state="readonly")
        self._path_entry.pack(fill="x", pady=(4, 0))
        add_tooltip(self._path_entry, "完整 PDF 路径，可选中复制。")

        def fit_detail(event):
            if event.width > 1 and str(info.cget("wraplength")) != str(event.width):
                info.configure(wraplength=event.width)

        info.bind("<Configure>", fit_detail)
        actions = ttk.Frame(frame)
        actions.grid(row=4, sticky="ew", padx=(12, 0), pady=(8, 0))
        actions.columnconfigure(0, weight=1)
        self._footer_stacked = False
        self._count_label = ttk.Label(actions, textvariable=self._count, style="Muted.TLabel", anchor="w")
        self._count_label.grid(row=0, column=0, sticky="w", padx=(2, 0))
        self._count_label.grid_remove()
        self._selection_action = ttk.Button(actions, text="打开校对", command=self._use_selection)
        self._action_tip = add_tooltip(self._selection_action, "")
        self._selection_action.grid(row=0, column=1, sticky="e", padx=(6, 0))
        self._selection_action.grid_remove()
        self.return_button = ttk.Button(actions, text="收起", command=self.hide, style="Secondary.TButton")
        self.return_button.grid(row=0, column=2, padx=(6, 0))
        self.return_button.grid_remove()
        actions.bind("<Configure>", self._fit_footer)
        self._count_label.bind("<<ThemeChanged>>", self._fit_footer, add="+")
        self.dock.action_rows = (tools,)
        self.tree.bind("<Control-a>", lambda _e: self.select_all())
        for sequence in ("<Control-f>", "<Control-F>"):
            self.tree.bind(sequence, self._focus_search)
            self.search_entry.bind(sequence, self._focus_search)
        self.tree.bind("<Escape>", self._close_search)
        self.tree.bind("<Delete>", lambda _e: self.remove())
        self.tree.bind("<Button-1>", self._pick_book)
        self.tree.bind("<Double-1>", self._double_click_book)
        self.tree.bind("<space>", self._pick_focused)
        self.tree.bind("<Return>", self._use_selection)
        self.tree.bind("<<TreeviewSelect>>", self.remember_selection)
        for sequence in ("<Button-3>", "<Shift-F10>", "<Menu>"):
            self.tree.bind(sequence, self._book_menu)
        if frame.tk.call("info", "commands", "tkdnd::drop_target"):
            widgets = [frame]
            while widgets:
                widget = widgets.pop()
                if hasattr(widget, "drop_target_register") and not isinstance(widget, tk.Menu):
                    widget.drop_target_register(DND_FILES)
                    widget.dnd_bind("<<Drop>>", self._on_drop)
                widgets.extend(widget.winfo_children())

    def _set_book_metrics(self, _event=None):
        style = ttk.Style(self.tree)
        font = style.lookup("Treeview", "font") or "TkDefaultFont"
        metrics = (style.theme_use(), font, self.tree.tk.call("font", "actual", font),
                   style.lookup("BookList.Treeview", "rowheight"))
        if self._metrics_key == metrics:
            return
        self._metrics_key = metrics
        self._book_font = tkfont.nametofont(font, root=self.tree)
        self._current_font = self._book_font
        self._icon_width = 0
        if style.theme_use().startswith("pdf_"):
            self._current_font = tkfont.nametofont(style.lookup("Title.TLabel", "font"), root=self.tree)
            line = max(self._book_font.metrics("linespace"), self._current_font.metrics("linespace"))
            icons = book_status_icons(self.tree, line)
            self._pointer_image = book_pointer(self.tree, line)
            self._current_marker.configure(image=self._pointer_image)
            for tag, icon in icons.items():
                self.tree.tag_configure(tag, image=icon)
            self._status_icons = icons
            self._icon_width = icons["book_neutral"].width()
        self._pick_width = max(14, self._book_font.metrics("linespace"), self._current_font.metrics("linespace")) + BOOK_CHECK_GAP
        self._pick_threshold = self._book_font.measure("书名卷号上…") + self._pick_width + 8
        self._fitted_titles.clear()
        self._fitted_view = None
        self._size_state_column()

    def _size_state_column(self):
        # Reserve the longest normal status. A failure must not move the title or its check target.
        status_width = self._current_font.measure("写入失败") + self._icon_width + 8
        self.tree.column("state", width=status_width, minwidth=status_width)
        self._table_threshold = self._book_font.measure("书" * 14 + ".pdf") + status_width + 12
        if self.tree.winfo_width() > 1:
            self._fit_book_columns()

    def _fit_book_columns(self, event=None):
        tree = self.tree
        width = event.width if event is not None else tree.winfo_width()
        self._compact_list = width < self._table_threshold
        available = max(tree.column("#0", "minwidth"), width - tree.column("state", "width") - 4)
        if tree.column("#0", "width") > available:
            tree.column("#0", width=available)
        self._sync_pick_mode()
        self._queue_title_fit(resized=True)

    def _toggle_picks(self):
        self._pick_mode.set(not self._show_picks)
        self._pin_pick_mode()

    def _pin_pick_mode(self):
        self._pick_override = self._pick_mode.get()
        self._sync_pick_mode()

    def _sync_pick_mode(self):
        # Automatic checks only use room left over after fitting a useful title.
        show = self._pick_override
        if show is None:
            show = self._has_batch and self.tree.column("#0", "width") >= self._pick_threshold
        style = "Multi.BookList.Treeview" if show else (
            "Batch.BookList.Treeview" if self._has_batch else "BookList.Treeview")
        if self.tree.cget("style") != style:
            self.tree.configure(style=style)
        if show != self._show_picks:
            self._pick_mode.set(show)
            self._show_picks = show
            self._fitted_view = None
            self._queue_title_fit(resized=True)

    def _pick_focused(self, _event):
        item = self.tree.focus()
        if item and self.tree.exists(item) and self.tree.bbox(item):
            self._unfiltered_view = None
            self.tree.selection_toggle(item)
        return "break"

    def _check_at(self, event):
        if not self._show_picks or self.tree.identify_column(event.x) != "#0":
            return
        item = self.tree.identify_row(event.y)
        box = self.tree.bbox(item, "#0") if item else None
        if box and box[0] <= event.x < box[0] + self._pick_width + 5:
            return item

    def _pick_book(self, event):
        item = self._check_at(event)
        if item:
            # Keep the hit target stable even when only one book remains selected.
            self._pick_override = True
            self.tree.focus_set()
            self.tree.focus(item)
            self._unfiltered_view = None
            self.tree.selection_toggle(item)
            return "break"

    def _double_click_book(self, event):
        if self._check_at(event):
            return "break"
        if self.tree.identify_row(event.y):
            self.open_book()
            return "break"

    def _queue_title_fit(self, *, resized=False):
        # A scrollbar can disappear during the first layout. Use the final cell
        # width before painting, while keeping scroll-only updates throttled.
        if resized:
            if self._fit_titles_after is not None:
                self.tree.after_cancel(self._fit_titles_after)
            self._fit_titles_after = self.tree.after_idle(self._fit_visible_titles)
        elif self._fit_titles_after is None:
            self._fit_titles_after = self.tree.after(55, self._fit_visible_titles)

    def _fit_visible_titles(self):
        self._fit_titles_after = None
        tree = self.tree
        if not tree.winfo_ismapped() or self._empty.winfo_manager():
            return
        # A text/tag repaint can call yscrollcommand again without moving
        # any rows. Avoid another full walk in that case.
        view = (tree.yview(), tree.column("#0", "width"), tree.winfo_height(), self._compact_list)
        if self._fitted_view == view:
            return
        self._fitted_view = view
        self._mark_selection()
        labels = defaultdict(list)
        for iid, cell in visible_cells(tree, "#0"):
            name, _, title, current = self._displayed[iid]
            font = self._current_font if current else self._book_font
            width = cell[2] - 8 - (self._pick_width if self._show_picks else 0)
            variant = self._name_variants.get(iid)
            prefix = self._prefix_lengths.get(variant or title, 0)
            signature = (width, self._compact_list, prefix, variant)
            cached = self._fitted_titles.get(iid)
            if cached and cached[0] == signature:
                value = cached[1]
            elif variant:
                value = fit_book_title(variant, font, width, max(prefix, len(title) + 3))
            elif not self._compact_list and font.measure(name) <= width:
                value = name
            else:
                value = fit_book_title(title, font, width, prefix)
            labels[value].append((iid, signature, font))
        # Collisions at very small widths only need a tie-breaker for the
        # visible rows. Keep their measured title for the next scroll.
        for value, rows in labels.items():
            for iid, signature, font in rows:
                text = value
                if len(rows) > 1 or value == "…":
                    width = signature[0]
                    marker = f"#{iid}"
                    if font.measure(marker) <= width:
                        text = fit_book_title(f"{marker} {value}", font, width)
                        if not text.startswith(marker):
                            text = marker
                previous = self._fitted_titles.get(iid)
                self._fitted_titles[iid] = (signature, value, text)
                if (previous[2] if previous else tree.item(iid, "text")) != text:
                    tree.item(iid, text=text)

    def _hover_book(self, iid):
        if iid == self._hovered:
            return
        if self._hovered and self.tree.exists(self._hovered):
            tags = self.tree.item(self._hovered, "tags")
            self.tree.item(self._hovered, tags=tuple(t for t in tags if t != "book_hover"))
        self._hovered = iid
        if iid:
            self.tree.item(iid, tags=(*self.tree.item(iid, "tags"), "book_hover"))

    def _clear_pointer(self, _event=None):
        self._hover_book(None)
        self._book_tip.at_cell("", None)

    def _book_at_pointer(self, event):
        tree = self.tree
        iid = tree.identify_row(event.y)
        row = self.rows.get(iid)
        column = tree.identify_column(event.x)
        box = tree.bbox(iid, column) if row and column in ("#0", "#1") else None
        if iid != self._hovered or not box:
            self._hover_book(iid if box and not self._displayed[iid][3] and iid not in tree.selection() else None)
        if not box:
            self._book_tip.at_cell("", None)
            return
        state = self._displayed[iid][1]
        if state in ("已中断", "任务失败"):
            state = row["status"]
        self._book_tip.at_cell(f"{state}\n{row['pdf']}", box)

    def _mark_selection(self, *, animate=False):
        def visible_box(book):
            if book and self.tree.winfo_ismapped() and self.tree.exists(book):
                return self.tree.bbox(book, "#0")
            return ()

        current = visible_box(str(self.current_book_id)) if self.current_book_id is not None else ()
        marker = current[1::2] if current else None
        if marker != self._marker_box:
            if marker:
                self._current_marker.place(x=2, y=marker[0], width=10, height=marker[1])
            else:
                self._current_marker.place_forget()
            self._marker_box = marker
        box = visible_box(self._line_book) if self._line_book else current
        if not box:
            if self._line_target is not None:
                self._selection_motion.cancel()
                self._selection_line.place_forget()
                self._line_position = self._line_target = None
            return
        dest, height = box[1] + 3, max(1, min(box[3], self.tree.winfo_height() - box[1]) - 6)
        if self._line_target == (dest, height):
            return
        self._selection_motion.cancel()
        start = self._line_position
        self._line_target = (dest, height)

        def draw(y):
            self._line_position = y
            self._selection_line.place(x=0, y=y, width=2, height=height)

        if animate and start is not None and abs(dest - start) <= 3 * box[3]:
            self._selection_motion.play(lambda progress: draw(round(start + (dest - start) * progress)))
        else:
            draw(dest)

    def _book_menu(self, event):
        tree = self.tree
        if event.num == 3:
            iid = tree.identify_row(event.y)
            if not iid:
                return "break"
            if iid not in tree.selection():
                tree.selection_set(iid)
            tree.focus(iid)
            tree.focus_set()
            x, y = event.x_root, event.y_root
        else:
            box = tree.bbox(tree.focus(), "#0") if tree.focus() else ()
            x = tree.winfo_rootx() + (box[0] if box else 0)
            y = tree.winfo_rooty() + (box[1] + box[3] if box else 0)
        try:
            self.menu.tk_popup(x, y)
        finally:
            self.menu.grab_release()
        return "break"

    def _update_menu(self):
        if self._search_after is not None:
            self._apply_search()
        rows = [self.rows[i] for i in self.tree.selection() if i in self.rows]
        active = self._active_ids()
        idle = [row for row in rows if row["id"] not in active]
        self.tasks_menu.entryconfigure("开始所选", accelerator=f"可启动 {len(idle)} 本" if rows else "")
        enabled = [(self.menu, "书籍详情", len(rows) == 1), (self.menu, "识别任务", bool(rows)),
                   (self.tasks_menu, "开始所选", bool(idle)),
                   (self.tasks_menu, "任务设置…", bool(rows) and len(idle) == len(rows)),
                   (self.tasks_menu, "重新识别所选 AI 页…", any(row["mode"] != LOCAL for row in idle)),
                   (self.tasks_menu, "取消所选任务", len(idle) < len(rows)),
                   (self.manage_menu, "全选", bool(self.tree.get_children())), (self.manage_menu, "移除所选", bool(rows)),
                   (self.manage_menu, "清空列表", bool(self.rows) and not self.search_text.get().strip()
                    and self._shelf_scope.get() == "全部书籍")]
        if self.use_for_write:
            enabled.append((self.menu, "加入书签写入", bool(rows)))
        for owner, label, available in enabled:
            owner.entryconfigure(label, state="normal" if available else "disabled")

    def toggle(self):
        if self.dock.visible:
            self.hide()
        else:
            self.show()

    def show(self):
        try:
            first_open = self.tree is None
            if first_open:
                preferences = dict(self.db.execute(
                    "SELECT name,value FROM preferences WHERE name IN ('dock_side','prefer_exterior','dock_width')"))
                self.dock.side = "right" if preferences.get("dock_side") == "right" else "left"
                self.dock.prefer_exterior = preferences.get("prefer_exterior") == "1"
                width = preferences.get("dock_width", "")
                self.dock.width_dip = int(width) if width.isascii() and width.isdecimal() and len(width) <= 5 else 0
                self._build()
            self.dock.set_open(True)
            self.refresh()
            if first_open and not self.tree.selection():
                prior = self.db.execute("SELECT value FROM preferences WHERE name='selection'").fetchone()
                if prior and prior[0] in self.tree.get_children():
                    self._saved_selection = prior[0]
                    self.tree.selection_set(prior[0])
                    self.tree.focus(prior[0])
                    self.tree.see(prior[0])
        except (OSError, sqlite3.Error) as error:
            self.report(f"书单无法打开：{error}")

    def hide(self):
        self._flush_selection()
        self.dock.set_open(False)

    def _remember_width(self, width):
        try:
            with self.db as db:
                db.execute("INSERT OR REPLACE INTO preferences VALUES('dock_width',?)", (str(width),))
        except sqlite3.Error as error:
            self.report(f"书单宽度仅在本次生效：{error}")

    def _mode_changed(self, mode):
        if self.tree is not None:
            if mode == "exterior":
                self.return_button.grid(row=int(self._footer_stacked))
            else:
                self.return_button.grid_remove()
            self._fit_footer()
        if self.visibility_changed:
            self.visibility_changed(mode != "hidden")

    def _change_exterior_preference(self):
        enabled = self.exterior_option.get()
        try:
            with self.db as db:
                db.execute("INSERT OR REPLACE INTO preferences VALUES('prefer_exterior',?)",
                           ("1" if enabled else "0",))
        except sqlite3.Error as error:
            self.exterior_option.set(self.dock.prefer_exterior)
            self.report(f"未能保存书单停靠方式：{error}")
            return
        self.dock.prefer_exterior = enabled
        self.dock.layout()

    def switch_side(self):
        self.dock.side = "right" if self.dock.side == "left" else "left"
        with self.db as db:
            db.execute("INSERT OR REPLACE INTO preferences VALUES('dock_side',?)", (self.dock.side,))
        self.dock.layout()

    def remember_selection(self, _event=None):
        self._clear_pointer()
        selected = self.tree.selection()
        if self._unfiltered_view and selected != self._filtered_selection:
            self._unfiltered_view = None
        self._line_book = selected[0] if len(selected) == 1 else None
        self._mark_selection(animate=True)
        if self._selection_after is not None:
            self.window.after_cancel(self._selection_after)
        self._selection_after = self.window.after(150, self._flush_selection)
        self._show_detail()

    def _flush_selection(self):
        if self._selection_after is not None:
            self.window.after_cancel(self._selection_after)
            self._selection_after = None
        if self.tree is None or not self.tree.winfo_exists():
            return
        selected = self.tree.selection()
        # Filtering temporarily detaches rows. Only a deliberate selection change
        # should replace or clear the book remembered for the next session.
        if self._unfiltered_view is not None and selected == self._filtered_selection:
            selected = self._unfiltered_view[0]
        current = next((iid for iid in selected if iid in self.rows), None)
        if current == self._saved_selection:
            return
        try:
            with self.db as db:
                before = db.total_changes
                if current is None:
                    db.execute("DELETE FROM preferences WHERE name='selection'")
                else:
                    db.execute("INSERT OR REPLACE INTO preferences VALUES('selection',?)", (current,))
            self._saved_selection = current
            if self._last_revision and self._last_revision[0] == before:
                # This transaction touched preferences only. External changes still affect data_version.
                self._last_revision = (db.total_changes, *self._last_revision[1:])
        except (OSError, sqlite3.Error) as error:
            self.report(f"未能记住所选书籍：{error}")

    def _use_selection(self, _event=None):
        if self._search_after is not None:
            self._apply_search()
        selection = self.tree.selection()
        if len(selection) == 1:
            self.open_book()
        elif selection:
            self.start()
        return "break"

    def _fit_footer(self, _event=None):
        count, action, close = self._count_label, self._selection_action, self.return_button
        available = count.master.winfo_width()
        if available <= 1 or not count.winfo_manager():
            return
        needed = count.winfo_reqwidth() + 2 + sum(
            widget.winfo_reqwidth() + 6 for widget in (action, close) if widget.winfo_manager())
        stacked = needed > available
        if stacked != self._footer_stacked:
            self._footer_stacked = stacked
            count.grid_configure(columnspan=3 if stacked else 1, pady=(0, 4 if stacked else 0))
            for widget in (action, close):
                if widget.winfo_manager():
                    widget.grid_configure(row=int(stacked))

    def _show_detail(self):
        selection = self.tree.selection()
        count = len(selection)
        if self._has_batch != (count > 1):
            self._has_batch = count > 1
            self._sync_pick_mode()
        total = len(self.rows)
        if self._search_terms or self._shelf_scope.get() != "全部书籍":
            matches = len(self.tree.get_children())
            caption = f"已选 {count}/{matches} 本" if count > 1 else f"{matches}/{total} 本"
        else:
            caption = f"已选 {count} 本" if count > 1 else f"共 {total} 本" if total else ""
        if self._count.get() != caption:
            self._count.set(caption)
            if caption:
                self._count_label.grid()
            else:
                self._count_label.grid_remove()
        if count:
            action, disabled = "打开校对", False
            if count == 1:
                self._action_tip.text = "打开所选书校对。也可双击书名或按 Enter。"
            else:
                active = self._active_ids()
                modes = [self.rows[i]["mode"] for i in selection if i in self.rows and int(i) not in active]
                available = len(modes)
                disabled = not modes
                if not available:
                    action = "已在处理"
                elif len(set(modes)) == 1:
                    task = {LOCAL: "识别", REVIEW: "AI 复核", VISION: "AI 识别"}[modes[0]]
                    action = f"{task} {available} 本" + ("…" if modes[0] != LOCAL else "")
                else:
                    action = f"预览 {available} 项…"
                self._action_tip.text = (f"本地 {modes.count(LOCAL)} 本 · AI {available - modes.count(LOCAL)} 本"
                                         f" · 已在处理 {count - available} 本。不会写入 PDF。")
            if self._selection_action.cget("text") != action:
                self._selection_action.configure(text=action)
            if self._selection_action.instate(["disabled"]) != disabled:
                self._selection_action.state(["disabled" if disabled else "!disabled"])
            if not self._selection_action.winfo_manager():
                self._selection_action.grid(row=int(self._footer_stacked))
        elif self._selection_action.winfo_manager():
            self._selection_action.grid_remove()
        self._fit_footer()
        row = self.rows.get(selection[0]) if count == 1 else None
        visible = bool(row and self.details_open.get())
        if bool(self._detail_panel.winfo_manager()) != visible:
            if visible:
                self._detail_panel.grid()
            else:
                self._detail_panel.grid_remove()
        if not row and self.details_open.get():
            self.details_open.set(False)
        if not visible:
            return
        span = f"第 {row['first']}–{row['last']} 页" if row['first'] else "自动定位"
        task = row['status'] if row['status'] != "待处理" else "尚未启动"
        review, writing = self._steps(row)
        mode = "AI 复核目录" if row["mode"] == REVIEW else row["mode"]
        description = (f"{mode} · {span}\n" + (f"任务　{task}\n" if row["status"] != "待处理" else "")
                       + f"校对　{review or '未开始'}\n写入　{writing or '未开始'}")
        if self.detail.get() != description:
            self.detail.set(description)
        if self._detail_path.get() != row["pdf"]:
            self._detail_path.set(row["pdf"])
            self._path_entry.xview_moveto(1)

    def _steps(self, row):
        return (self.live.get((row['id'], "review"), row["review"]),
                self.live.get((row['id'], "writing"), row["writing"]))

    def set_current_book(self, book_id):
        if book_id != self.current_book_id:
            self.current_book_id = book_id
            self.changed()

    def _toggle_search(self):
        if self.search_entry.winfo_manager():
            self._close_search()
        else:
            self._focus_search()

    def _focus_search(self, _event=None):
        self.search_entry.grid()
        self._scope_field.grid()
        self.search_toggle.state(["selected"])
        self.search_entry.focus_set()
        self.search_entry.selection_range(0, "end")
        return "break"

    def _queue_search(self, *_args):
        if self._search_after is not None:
            self.window.after_cancel(self._search_after)
        self._search_after = self.window.after(110, self._apply_search)

    def _apply_search(self):
        if self._search_after is not None:
            self.window.after_cancel(self._search_after)
            self._search_after = None
        terms = tuple(self.search_text.get().casefold().split())
        scope = self._shelf_scope.get()
        filtered = bool(terms) or scope != "全部书籍"
        # Tk queues selection events. A key or a click can clear the last pick
        # just before Escape, whereas detaching a hidden book is not a user edit.
        picked = self.tree.selection()
        if self._unfiltered_view and picked != self._filtered_selection:
            self._unfiltered_view = None
        if filtered and self._unfiltered_view is None:
            self._unfiltered_view = (picked, self.tree.focus(), self.tree.yview()[0])
        self._search_terms = terms
        self._fitted_view = None
        previous = self.tree.get_children()
        if filtered:
            visible = []
            for iid, (_, status, _, _) in self._displayed.items():
                text = (self.rows[iid]["pdf"] + " " + status).casefold()
                group = _status_group(status)
                if scope in ("全部书籍", group) and all(word in text for word in terms):
                    visible.append(iid)
        else:
            visible = list(self._displayed)
        groups = defaultdict(list)
        for iid in visible:
            groups[self._displayed[iid][2]].append(iid)
        self._name_variants = {}
        titles = []
        for title, ids in groups.items():
            if len(ids) == 1:
                titles.append(title)
                continue
            paths = [Path(self.rows[i]["pdf"]) for i in ids]
            for iid, label in zip(ids, book_suffixes(paths)):
                variant = f"{title} · {label}"
                self._name_variants[iid] = variant
                titles.append(variant)
        # Include the suffix when looking for the first distinguishing character.
        self._prefix_lengths = shared_prefixes(titles)
        if tuple(visible) != previous:
            self._clear_pointer()
            visible_ids = set(visible)
            hidden = [iid for iid in picked if iid not in visible_ids]
            if hidden:
                self.tree.selection_remove(*hidden)
            if self.tree.focus() not in visible_ids:
                self.tree.focus("")
            self.tree.set_children("", *visible)
        was_filtered = self._filtered_selection is not None
        self._filtered_selection = self.tree.selection() if filtered else None
        if not filtered and self._unfiltered_view is not None:
            selected, focus, y = self._unfiltered_view
            self._unfiltered_view = None
            self.tree.selection_set([iid for iid in selected if iid in self.rows])
            if focus in self.rows:
                self.tree.focus(focus)
            self.tree.yview_moveto(y)
        elif was_filtered and not filtered and picked and tuple(visible) != previous:
            self.tree.see(picked[0])
        if visible:
            if self._empty.winfo_manager():
                self._empty.place_forget()
        else:
            self._empty_title.configure(text="没有匹配的书" if filtered else "拖入书籍")
            self._empty_hint.configure(text="试试书名或状态" if filtered else "可一次添加多本 PDF")
            if filtered:
                self._reset_search.pack(pady=(6, 0))
            else:
                self._reset_search.pack_forget()
            if not self._empty.winfo_manager():
                self._empty.place(x=0, y=0, relwidth=1, relheight=1)
                self._empty.lift()
        self._show_detail()
        self._mark_selection()
        self._queue_title_fit()

    def _close_search(self, _event=None, *, return_focus=True):
        if not self.search_entry.winfo_manager():
            return
        self.search_text.set("")
        self._shelf_scope.set("全部书籍")
        self._scope_field.grid_remove()
        self._apply_search()
        self.search_entry.grid_remove()
        self.search_toggle.state(["!selected"])
        if return_focus:
            self.tree.focus_set()
        return "break"

    def _enter_results(self, _event=None):
        self._apply_search()
        children = self.tree.get_children()
        if children:
            first = next(iter(self.tree.selection()), children[0])
            if not self.tree.selection():
                self.tree.selection_set(first)
            self.tree.focus(first)
            self.tree.see(first)
            self.tree.focus_set()
        return "break"

    def select_all(self):
        if self._search_after is not None:
            self._apply_search()
        self.tree.selection_set(self.tree.get_children())
        return "break"

    def refresh(self):
        if not self.dock.visible or self.tree is None:
            return
        db = self.db
        active_ids = self._active_ids()
        revision = (db.total_changes, db.execute("PRAGMA data_version").fetchone()[0], self.live.copy(),
                    active_ids, self.current_book_id)
        previous = self._last_revision
        if revision == previous:
            return
        if previous is None or revision[:2] != previous[:2]:
            rows = {str(r["id"]): r for r in db.execute("""
                SELECT b.id,pdf,mode,first,last,status,s.review,s.writing FROM books b
                LEFT JOIN book_steps s ON b.id=s.book_id ORDER BY b.id""")}
            names_changed = previous is None or self.rows.keys() != rows.keys() or any(
                self.rows[i]["pdf"] != row["pdf"] for i, row in rows.items())
            self.rows = rows
            for iid in self._displayed.keys() - rows.keys():
                self.tree.delete(iid)
                del self._displayed[iid]
                self._fitted_titles.pop(iid, None)
        else:
            # Changing focus / live progress does not invalidate a thousand bibliographic labels.
            names_changed = False
            affected = (previous[3] ^ active_ids) | {previous[4], self.current_book_id}
            affected.update(book for book, _ in previous[2].keys() | self.live.keys())
            rows = {str(i): self.rows[str(i)] for i in affected if str(i) in self.rows}
        for iid, r in rows.items():
            review, writing = self._steps(r)
            state = r["status"]
            if r["id"] in active_ids:
                state = state if state in ("排队中", "已取消") else "识别中"
            elif state in ("待处理", "待校对"):
                # A verified write and unfinished manual checks can both be true.
                # Keep the latter in details without losing the book from 已完成.
                live_review = self.live.get((r["id"], "review"))
                if writing and (writing.endswith("中") or "失败" in writing):
                    state = writing
                elif writing == "已写入" and live_review not in ("识别中", "载入目录中"):
                    state = writing
                else:
                    state = (live_review or (review if writing == "待补目录" and review else writing)
                             or review or ("已登记" if state == "待处理" else state))
            elif "失败" in state:
                state = "任务失败"
            elif "中断" in state:
                state = "已中断"
            current = r["id"] == self.current_book_id
            old = self._displayed.get(iid)
            if not names_changed and old[1] == state and old[3] == current:
                continue
            path = Path(r["pdf"])
            values = (path.name, state, citation_parts(path.stem)[2], current)
            if old == values:
                continue
            if old is None or old[0] != path.name or old[3] != current:
                self._fitted_titles.pop(iid, None)
                self._fitted_view = None
            if iid == self._hovered:
                self._clear_pointer()
            label = "载入中" if state == "载入目录中" else state
            tags = [_status_tag(state)]
            if current:
                tags.append("active_book")
            if tags[0] == "book_error":
                tags.append("file_error")
            if old is None:
                title = values[2] if self._compact_list else values[0]
                self.tree.insert("", "end", iid=iid, text=title, values=(path.name, label), tags=tags)
            elif old[:2] == values[:2]:
                self.tree.item(iid, tags=tags)
            else:
                self.tree.item(iid, values=(path.name, label), tags=tags)
            self._displayed[iid] = values
        self._last_revision = revision
        if names_changed or self._search_terms or self._shelf_scope.get() != "全部书籍":
            self._apply_search()
        else:
            self._show_detail()
            self._mark_selection()
            if self._fitted_view is None:
                self._queue_title_fit()

    def changed(self):
        if self.dock.visible and self.refresh_after is None:
            self.refresh_after = self.window.after_idle(self._refresh_idle)

    def _refresh_idle(self):
        self.refresh_after = None
        self.refresh()

    def register(self, pairs, *, current_id=None):
        try:
            # A recovery draft is an editor input, not a source for writing PDF bookmarks.
            ids = self.registry.add(((pdf, None if toc and Path(toc).name.casefold().endswith(".ai-draft.json") else toc)
                                     for pdf, toc in pairs), self.profile.layout, current_id=current_id)
        except (OSError, sqlite3.Error) as error:
            self.report(f"书单未保存：{error}")
            return []
        if ids:
            self.changed()
        return ids

    def book_id(self, pdf):
        try:
            return self.registry.id_for(pdf)
        except (OSError, sqlite3.Error) as error:
            self.report(f"书单无法读取：{error}")
            return -1

    def catalog_path(self, pdf, book_id):
        if book_id >= 0:
            try:
                row = self.db.execute("SELECT toc FROM books WHERE id=? AND pdf=?", (book_id, str(pdf))).fetchone()
                if row and row["toc"]:
                    return Path(row["toc"])
            except sqlite3.Error as error:
                self.report(f"无法读取已关联的目录路径：{error}")
        return pdf.with_suffix(".toc.json")

    def register_discovered(self, pairs, generation):
        self.register((pdf, toc) for pdf, toc in pairs if self._removed_at.get(document_path(pdf), 0) <= generation)

    def previewed(self, items, generation):
        outcomes = []
        for item in items:
            pdf = document_path(item["pdf_path"])
            if self._removed_at.get(pdf, 0) > generation:
                continue
            if item["ready"]:
                label = "已预览"
            else:
                label = "预览失败" if item["error"] else "待补目录"
            outcomes.append((label, str(pdf)))
        try:
            self.registry.previewed(outcomes)
            self.changed()
        except (OSError, sqlite3.Error) as error:
            self.report(f"书单未保存预览状态：{error}")

    def review_progress(self, book_id, state):
        if book_id < 0:
            return
        key = (book_id, "review")
        if self.live.get(key) != state:
            if state is None:
                self.live.pop(key, None)
            else:
                self.live[key] = state
            self.changed()

    def saved_catalog(self, pdf, toc, book_id):
        try:
            with self.db as db:
                updated = db.execute("UPDATE books SET toc=? WHERE id=?",
                                     (str(document_path(toc)), self.registry.id_for(pdf, book_id)))
            if updated.rowcount:
                self.mark(pdf, "writing", "待预览", book_id=book_id)
        except (OSError, sqlite3.Error) as error:
            self.report(f"书单未保存目录路径：{error}")

    def recent_draft(self):
        try:
            return self.registry.recent_draft(with_position=True)
        except (OSError, sqlite3.Error) as error:
            self.report(f"无法读取最近的校对记录：{error}")
            return None

    def mark(self, pdf, stage, text, *, active=False, book_id=None, remember_draft=False, draft_index=None):
        try:
            book_id = self.registry.id_for(pdf, book_id)
            if book_id < 0:
                return
            key = (book_id, stage)
            if active:
                self.live[key] = text
            else:
                self.live.pop(key, None)
                self.registry.mark(pdf, book_id=book_id, remember_draft=remember_draft,
                                   draft_index=draft_index, **{stage: text})
            self.changed()
        except (OSError, sqlite3.Error) as error:
            self.report(f"书籍状态未保存：{error}")

    def add_paths(self, paths, *, reveal=False):
        filenames = [document_path(p) for p in paths]
        supplied = {p for p in filenames if p.suffix.lower() == ".json" and p.is_file()}
        ids = self.register((pdf, toc if toc in supplied else None) for pdf, toc in dropped_pairs(filenames))
        if ids and reveal:
            self.show()
        if ids and self.dock.visible and self.tree is not None:
            self.refresh()
            added = list(map(str, ids))
            if self._search_after is not None:
                self._apply_search()
            if not set(added).issubset(self.tree.get_children()):
                self._close_search(return_focus=False)
            self.tree.selection_set(added)
            self.tree.focus(added[0])
            self.tree.see(added[0])
        return bool(ids)

    def _on_drop(self, event):
        return COPY if self.add_paths(self.window.tk.splitlist(event.data)) else REFUSE_DROP

    def add(self):
        paths = filedialog.askopenfilenames(parent=self.window, filetypes=[("PDF 和目录 JSON", "*.pdf *.json")])
        if paths:
            self.add_paths(paths)

    def selected(self):
        if self._search_after is not None:
            self._apply_search()
        ids = self.tree.selection()
        by_id = {}
        for offset in range(0, len(ids), 400):
            batch = ids[offset:offset + 400]
            marks = ",".join("?" for _ in batch)
            rows = self.db.execute(
                f"SELECT id,pdf,mode,first,last,layout,toc,status FROM books WHERE id IN ({marks})", batch)
            by_id.update((str(row["id"]), dict(row)) for row in rows)
        return [by_id[iid] for iid in ids if iid in by_id]

    def write_selected(self):
        books = self.selected()
        if books:
            self.use_for_write([(Path(b["pdf"]), Path(b["toc"] or Path(b["pdf"]).with_suffix(".toc.json"))) for b in books])

    def active(self, book_id):
        return book_id in self.running or any(b["id"] == book_id for b, _, _ in self.pending)

    def _active_ids(self):
        return set(self.running) | {book["id"] for book, _, _ in self.pending}

    def configure(self):
        books = self.selected()
        active = self._active_ids()
        if not books or any(b["id"] in active for b in books):
            return messagebox.showinfo("任务设置","请选择待设置且空闲的书籍。", parent=self.window)
        win = tk.Toplevel(self.window)
        win.title(f"设置所选 {len(books)} 本书")
        win.transient(self.window.winfo_toplevel())
        win.grab_set()
        book = books[0]
        modes = {LOCAL: LOCAL, VISION: VISION, "AI 复核目录": REVIEW}
        mode = tk.StringVar(win, next(label for label, code in modes.items() if code == book["mode"]))
        layout = tk.StringVar(win, {"auto":"自动","single":"单栏","double":"双栏"}[book["layout"]])
        first, last = (tk.StringVar(win, str(book[k] or "")) for k in ("first","last"))
        toc = tk.StringVar(win, book["toc"])
        for i,(title,var,values) in enumerate([("任务",mode,tuple(modes)),("目录栏数",layout,("自动","单栏","双栏")),
                                               ("起始 PDF 页",first,None),("结束 PDF 页",last,None)]):
            ttk.Label(win,text=title).grid(row=i,column=0,padx=8,pady=4,sticky="w")
            field = ttk.Combobox(win,textvariable=var,values=values,state="readonly") if values else ttk.Entry(win,textvariable=var)
            field.grid(row=i,column=1,padx=8,pady=4)
        if len(books)==1:
            def browse():
                file = filedialog.askopenfilename(parent=win,filetypes=[("目录 JSON","*.json")])
                if file:
                    toc.set(file)
            ttk.Button(win,text="已有 JSON…",command=browse).grid(row=4,column=0)
            ttk.Entry(win,textvariable=toc).grid(row=4,column=1)
        def save():
            try:
                a,b = (int(v.get()) if v.get().strip() else None for v in (first,last))
                if (a is None) != (b is None) or a is not None and not 1 <= a <= b or mode.get()!=LOCAL and a is None:
                    raise ValueError
            except ValueError:
                return messagebox.showerror("页码范围","请填写有效起止页。本地自动定位时可同时留空。",parent=win)
            with self.db:
                for item in books:
                    self.db.execute("UPDATE books SET mode=?,first=?,last=?,layout=?,toc=? WHERE id=?",
                                    (modes[mode.get()],a,b,{"自动":"auto","单栏":"single","双栏":"double"}[layout.get()],
                                     toc.get() if len(books)==1 else item["toc"],item["id"]))
            win.destroy()
            self.refresh()
        ttk.Button(win,text="应用到所选书籍",command=save).grid(row=5,columnspan=2,pady=8)

    def _ai_send_line(self, book, credentials, restart):
        import pymupdf
        from ai_checkpoints import draft_identity, receipt_count, signature
        from document_request_ui import format_pages
        from outline_ai import selected_pages
        identity = pdf_identity(book["pdf"])
        reference = None
        with pymupdf.open(book["pdf"]) as reader:
            pages = selected_pages(book, None, reader.page_count)
            if book["mode"] == REVIEW:
                if book.get("review_state") is not None:
                    from editor_session import restore_state
                    draft, _, _ = restore_state(book["review_state"])
                    reference = draft_identity(draft)
                else:
                    toc = review_json_path(book)
                    if toc:
                        reference = pdf_identity(toc)
                    elif reader.outline:
                        reference = EMBEDDED_REFERENCE
                    else:
                        raise ValueError("请提供目录 JSON 或带内嵌书签的 PDF。")
        key = signature(book, identity, credentials[:2], pages, reference)
        done = 0 if restart else receipt_count(self.db, book, identity, credentials[:2], pages, reference)
        book.update(request_signature=key, reuse_count=done, restart_ai=restart)
        saved = f"已完成 {format_pages(pages[:done])} 页，" if done else ""
        send = f"发送第 {format_pages(pages[done:])} 页" if done < len(pages) else "仅在本机整理"
        return f"{book['pdf']}  ·  {saved}{send}"

    def start(self, *, restart_ai=False):
        active = self._active_ids()
        chosen = self.selected()
        books = [b for b in chosen if b["id"] not in active and (not restart_ai or b["mode"] != LOCAL)]
        if not books:
            if restart_ai:
                self.report("请选择已设置 AI 任务的空闲书籍。")
            return
        ai = [b for b in books if b["mode"] != LOCAL]
        credentials = ()
        if ai:
            if any(not b["first"] or not b["last"] for b in ai):
                return messagebox.showinfo("AI 目录页","请先在任务设置中指定每本书要发送的 PDF 页。",parent=self.window)
            credentials = (self.profile.base, self.profile.model, "")
            if not all(credentials[:2]):
                self.open_settings("service", lambda: self.start(restart_ai=restart_ai))
                return
            local = len(books) - len(ai)
            running = sum(b["id"] in active for b in chosen)
            lines, skipped = [], []
            for b in ai:
                try:
                    lines.append(self._ai_send_line(b, credentials, restart_ai))
                except (ValueError, OSError, RuntimeError, sqlite3.Error) as error:
                    skipped.append(f"{Path(b['pdf']).name}：{error}")
                    books.remove(b)
            if skipped:
                lines.append("跳过以下书籍：" + "\n" + "\n".join(skipped))
            if not books:
                messagebox.showinfo("AI 目录页", "\n".join(lines), parent=self.window)
                return
            sending = [b for b in books if b["mode"] != LOCAL and b["reuse_count"] < b["last"] - b["first"] + 1]
            if sending:
                try:
                    credentials = self.profile.credentials()
                except (ValueError, OSError):
                    credentials = ()
                if not credentials or not credentials[2]:
                    self.open_settings("service", lambda: self.start(restart_ai=restart_ai))
                    return
                title = "发送所选目录页"
                lines.insert(0, f"服务：{credentials[0]}\n模型：{credentials[1]}")
                payload = "仅发送清单中列出的待识别页图。"
                if any(b["mode"] == REVIEW for b in sending):
                    payload += "复核任务还会发送相关目录条目的标题、层级和页码。"
                lines.append(f"\n{payload}可能产生 API 费用。继续？")
            else:
                title = "在本机处理"
                lines.append(f"\n将在本机处理 {len(books)} 本书，本次不发送书页。继续？")
            lines.insert(0, f"本地 {local} 本 · 发送到 AI {len(sending)} 本 · 复用已有结果 {len(books)-local-len(sending)} 本"
                            + (f" · 处理中的 {running} 本不重复启动" if running else ""))
            if not messagebox.askyesno(title, "\n".join(lines), parent=self.window):
                return
        from ai_checkpoints import book_lock
        blocked = []
        for b in books:
            try:
                lock = book_lock(self.path, b["id"]) if b["mode"] != LOCAL else nullcontext()
                with lock, self.db:
                    token = uuid4().hex
                    updated = self.db.execute("UPDATE books SET token=?,status='排队中' WHERE id=?", (token, b["id"]))
                if updated.rowcount:
                    b["prefer_existing"] = self.profile.open_bookmarks
                    self.pending.append((b, token, credentials if b["mode"] != LOCAL else ()))
            except (OSError, ValueError, sqlite3.Error) as error:
                blocked.append(f"{Path(b['pdf']).name}：{error}")
        if blocked:
            self.report("\n".join(blocked))
        if self.timer is None:
            self.tick()

    def tick(self):
        self.timer = None
        for i,(process,mode,token) in list(self.running.items()):
            if not process.is_alive():
                process.join()
                if process.exitcode:
                    with self.db:
                        self.db.execute("UPDATE books SET status='已中断，可重试' WHERE id=? AND token=?", (i,token))
                process.close()
                del self.running[i]
        for _ in range(len(self.pending)):
            if len(self.running)>=2:
                break
            book,token,credentials=self.pending.popleft()
            if book["mode"]==LOCAL and any(v[1]==LOCAL for v in self.running.values()):
                self.pending.append((book,token,credentials))
                continue
            process=self.ctx.Process(target=worker,args=(self.path,book,token,credentials),daemon=True)
            try:
                process.start()
            except (OSError,RuntimeError) as error:
                with self.db:
                    self.db.execute("UPDATE books SET status=? WHERE id=? AND token=?",(f"启动失败：{error}",book["id"],token))
                continue
            self.running[book["id"]]=(process,book["mode"],token)
            with self.db as db:
                db.execute("UPDATE books SET status='识别中' WHERE id=? AND token=? AND status='排队中'",
                           (book["id"], token))
        self.refresh()
        if self.pending or self.running:
            self.timer=self.window.after(400,self.tick)

    def cancel_ids(self, ids):
        self.pending=deque(item for item in self.pending if item[0]["id"] not in ids)
        with self.db:
            for i in ids:
                self.db.execute("UPDATE books SET token=NULL,status='已取消' WHERE id=?",(i,))

    def cancel_selected(self):
        if self._search_after is not None:
            self._apply_search()
        active = self._active_ids()
        self.cancel_ids([book_id for book_id in map(int, self.tree.selection()) if book_id in active])
        self.refresh()

    def remove(self, all_books=False):
        if self._search_after is not None:
            self._apply_search()
        if all_books and (self._search_terms or self._shelf_scope.get() != "全部书籍"):
            return
        ids=[int(i) for i in (self.tree.get_children() if all_books else self.tree.selection())]
        if not ids or not messagebox.askyesno("清空列表" if all_books else "移除所选",
                f"移除 {len(ids)} 本书及其工作区识别结果？对应任务将取消。原 PDF、目录 JSON 和编辑器暂存草稿保留。",parent=self.window):
            return
        self.removal_generation += 1
        for iid in ids:
            row = self.rows.get(str(iid))
            if row:
                self._removed_at[document_path(row['pdf'])] = self.removal_generation
        self.cancel_ids(ids)
        with self.db:
            self.db.executemany("DELETE FROM books WHERE id=?", [(i,) for i in ids])
        for i in ids:
            self.live.pop((i, "review"), None)
            self.live.pop((i, "writing"), None)
        self.refresh()

    def next_pending(self):
        if not self.dock.visible:
            self.show()
        if self.tree is None:
            return
        self.refresh()
        self._apply_search()
        visible = list(self.tree.get_children())
        current = str(self.current_book_id)
        if current in visible:
            pos = visible.index(current)
            visible = visible[pos+1:] + visible[:pos]
        active = self._active_ids()
        for iid in visible:
            row = self.rows[iid]
            if row["id"] in active or self._displayed[iid][1] not in ("待校对", "已登记", "待补目录", "校对中"):
                continue
            self.tree.selection_set(iid)
            self.tree.focus(iid)
            self.tree.see(iid)
            return self.open_book()
        self.report("当前书单范围内没有其他待校对的书。")

    def open_book(self):
        books=self.selected()
        if len(books)!=1:
            return
        b=books[0]
        e=self.get_editor()
        if e is None:
            return
        if e.busy or e.task_guard and e.task_guard():
            return messagebox.showinfo("打开校对","当前文件操作结束后即可载入。",parent=self.window)
        try:
            row=self.db.execute("SELECT result FROM books WHERE id=?",(b["id"],)).fetchone()
            result=json.loads(row[0]) if row and row[0] else None
            pdf=document_path(b["pdf"])
            if not pdf.is_file():
                raise ValueError("PDF 已移动，请重新添加。")
            associated = document_path(b["toc"]) if b["toc"] else pdf.with_suffix(".toc.json")
            if result:
                try:
                    # The former JSON can still exist after the book is linked to another one.
                    if (list(pdf_identity(pdf)) != result["identity"] or result["toc_identity"] and
                            list(pdf_identity(associated)) != result["toc_identity"]):
                        result = None
                except OSError:
                    result = None
            same = (e.draft is not None and document_path(e.draft.pdf_path) == pdf
                    and e._draft_identity == pdf_identity(pdf)[1:])
            # An open draft can be newer than the autosave, or have no autosave at all.
            resume = same or (e.store is not None and e.store.exists(pdf))
            if resume and result:
                answer = messagebox.askyesnocancel("打开校对",
                    "继续校对原草稿？\n选择“否”将用书单的识别结果替换当前草稿。", default="yes", parent=self.window)
                if answer is None:
                    return
                resume = answer
            has_catalog = associated.is_file()
            if same and resume:
                if not e._apply_auto(report=True):
                    return
            else:
                if not (has_catalog or resume or result) and associated != pdf.with_suffix(".toc.json"):
                    if not messagebox.askokcancel("找不到关联目录",
                            f"指定的目录 JSON 无法访问。\n{associated}\n\n仅打开《{pdf.name}》？取消可留在当前书。",
                            default="cancel", parent=self.window):
                        return
                if not e._set_pdf(pdf, book_id=b["id"]):
                    return
                if e._import_after is not None:
                    e.window.after_cancel(e._import_after)
                    e._import_after = None
                e.json.set(str(associated) if has_catalog else "")
                e.mode = "edit" if e.json.get() else "generate"
                e.source_tabs.select(1 if e.mode == "edit" else 0)
                if not resume:
                    from recognition_settings import LAYOUTS, label_for
                    e.column_mode.set(label_for(LAYOUTS, b["layout"]))
                    e.start.set(str(b["first"] or ""))
                    e.end.set(str(b["last"] or ""))
                if resume:
                    if not e.restore_draft():
                        return
                elif result:
                    e._restore_model(result["draft"])
                    draft = e.draft
                    e._loaded_json = associated if result["toc_identity"] else None
                    if draft.source_titles:
                        e._numbering_sources={id(entry):[entry,src,entry.title,entry.level] for entry,src in zip(e.draft.entries,draft.source_titles)}
                        e._change_section_titles()
                    e.history.reset(e._history_state())
                    e._fold_loaded_source()
                    e._refresh()
                    e._update_save_location()
                    e._schedule_draft()
                elif has_catalog:
                    e.import_json()
                else:
                    e.open_pdf_bookmarks(automatic=True)
            if resume and e._loaded_json:
                original = document_path(e._loaded_json)
                if not result and has_catalog and original != associated and messagebox.askyesno(
                        "书单关联的目录已更换", f"改用《{associated.name}》替换当前校对草稿？\n"
                        f"选择“否”将继续校对《{original.name}》。", default="no", parent=self.window):
                    e.json.set(str(associated))
                    e.import_json()
                elif not same:
                    e.json.set(str(original))
            e._book_id = b["id"]
            self.set_current_book(e._book_id)
            if e.embedded:
                host = e.window.master
                if isinstance(host.master, ttk.Notebook):
                    host.master.select(host)
            if not resume and result and result["pages"]:
                from document_review_ui import offer_document_result
                offer_document_result(e, result, REVIEW)
        except (ValueError,OSError,RuntimeError) as error:
            messagebox.showerror("打开校对",str(error),parent=self.window)

    def close(self):
        if self._fit_titles_after is not None:
            self.tree.after_cancel(self._fit_titles_after)
            self._fit_titles_after = None
        if getattr(self, "_search_trace", None):
            self.search_text.trace_remove("write", self._search_trace)
            self._search_trace = None
            if self._search_after is not None:
                self.window.after_cancel(self._search_after)
                self._search_after = None
        self._flush_selection()
        active_ids = list(self.running) + [b["id"] for b,_,_ in self.pending]
        if active_ids:
            self.cancel_ids(active_ids)
        if self.refresh_after is not None:
            self.window.after_cancel(self.refresh_after)
        if self.timer is not None:
            self.window.after_cancel(self.timer)
        self.registry.close()
        self.dock.close()
        self.get_editor = self.open_settings = self.report = self.use_for_write = self.visibility_changed = None
