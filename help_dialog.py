"""Local, nonmodal operation reference shared by the two workspaces."""

import tkinter as tk
from tkinter import ttk

from shortcut_keys import COMMANDS, event_key
from ui_theme import PALETTES, refresh_theme_widgets


USAGE = """主界面 · 预览与写入
1. 在选文件区选择或拖入 PDF 和目录 JSON，点“预览”。没有 JSON 时可切换“目录工作台”标签。
   单本预览就绪后，点顶栏“文件队列”可查看勾选、添加文件或返回队列。批量处理时队列直接显示。
2. 高亮选中用于查看；“写入”勾选决定处理哪些 PDF。两者相互独立。
   在「写入清单」逐本查看添加、替换或跳过的原因。双击或按 Enter 可定位文件，写入勾选另行设置。
3. 在中间选书签，右侧看原页。核对底部的勾选数量和写入设置后，点右下角“2. 写入勾选的 PDF”。
   替换/跳过、备份、清缓存及成功后删除 JSON 的原有选项均在“写入设置”中。
   工作台的「筛查疑点」列出疑似漏节、重复、层级或页码问题。选择一条后可打开「原文对照」。
   点「目录原页／目标页」切换。选中疑点，点「用 AI 复核此处」并框选原文，或从「页面工具 → 识别工具」复核已有选区。
   核对裁图和服务地址，点「发送这张裁图」才联网。候选在原页下方展示，突出有变化的字、层级及页码。
   Ctrl / Shift 可多选并采纳。歧义项可定位手改，采纳后仍需确认，Ctrl+Z 可撤销。
   可按书名或状态筛选处理列表；隐藏项目的写入勾选仍有效，确认写入时会说明隐藏数量。
   Ctrl+A 会清除筛选再选中全部。“列表操作 → 全勾选 / 全不勾”包含隐藏项目。
   双击处理列表的状态，或右键选择“单本处理详情…”，查看独立的预览、写入及清理结果。
   顶栏显示所选书名，悬停可看全名和路径。右侧“文件位置”可以复制路径或打开所在文件夹。

目录工作台 · 生成与编辑
   先从 PDF 识别或载入已有 JSON，目录就绪后出现校对表与原页。点“编辑条目”可展开层级、标题和页码等字段。
1. 点「识别设置…」可先配置 AI 服务，或设置新书默认栏数及编号。密钥默认只用到退出，主动勾选后可在此设备记住，也可点「忘记密钥」。
   打开 PDF 后可用离线 OCR 识别，或载入已有目录 JSON。
2. 在目录表上方右侧选“目录栏数”（自动、单栏、双栏）和“标题编号”（章.节、每章节号、保留识别编号）。两项在专注模式也可用。
   在“文件与识别 → 从 PDF 生成”中指定目录页范围并点“自动识别目录”。
3. 校对标题、层级、印刷页与 PDF 实际页。默认 Enter 确认所选并跳到下一待核对项。
4. 确认目标页后保存 JSON；回到主界面预览并写入 PDF。
   识别结果是待核对草稿，可信提示不能代替实际校对。

校对辅助与局部识别
• 在“目录操作 → 粘贴目录文本”预览后追加或替换整章。选中条目并浏览正确目标页后，“页面工具 → 定位”可校准本段、指定页内落点或设置阅读器页标。
• “识别设置 → AI 服务”可只用内置目录图测试所填模型。
• 目录条目上方显示全书确认进度。“下一待核对”只在筛选范围内定位。查找栏按 Esc 或点“清除筛选”返回全目录。
• 三种外观的目录都用粗体和底纹标出一级条目；整行高亮表示当前选择，确认状态见同一行的文字。
• 在原页上方翻页；查看原目录或其他页面后，点“定位 → 回到所选目标页”继续校对。缩放在原页下方；定位、适应页面与识别工具在上方「页面工具」内。
• 撤销和重做在“更多校对”中，也可以使用自己的快捷键。
• 底部显示实际保存位置。选“自定义目录”后可编辑或浏览目录，「更多校对」中可开关自动暂存。
• “查看问题…”区分保存阻塞与复核提示，也可从“更多校对”进入问题清单或直接定位“下一问题”。
• 保存未完成时，原因保留在底部。发现本书暂存时，可点底部“恢复草稿”回到上次选择和预览位置。
• “页码映射 / 高级 → 预览影响”只读展示页码变化；真正应用映射后仍须重新确认。
• “定位 → 同时对照原目录行”展开只读原行裁图；较高内容用来源小窗内滚轮或滚动条查看，目标页缩放独立。无来源时不猜位置。
• 选中目录项后，在“目录操作 → 批量修改所选标题…”先预览再应用；只改所选，整次修改可一次撤销。
• 局部识别前先在右侧查看目录页，可用“识别工具”框选区域或设置栏线，再选“重识别当前页 / 区域并比较…”。
• 文字层效果差时可选“识别工具 → 强制本地 OCR 并比较…”；仅针对当前目录页，不强制识别整本书。
• 候选窗口默认不选任何项，只接受明确选中的新增或变化；缺失、歧义和范围外条目保留。
• 已确认和手工修改项默认受保护；只有明确勾选允许替换后才能采用所选受保护候选。
• 接受部分候选时，只按完整目录上下文调整已接受项的编号，保留原页码映射及其他条目；可一次撤销，变化项仍须人工确认。
• “更多校对 → 最近识别与缓存诊断…”查看当前会话记录。缓存预算64 MiB，仅为缓存数据上限，不是程序总内存上限。

界面与记录
• 顶部“编辑”随当前工作页显示列表操作；文件选择和写入设置保留在页面中。
• “视图”中的专注模式由两页共用；收起区域不会清除设置或编辑内容。
• 日间、夜间、护眼模式以及“恢复本页默认布局”均在“视图”中。
• “帮助 → 版本与更新”保留检查、下载及安装更新；发现新版本时显示版本提示。
• 菜单中灰色项目表示当前页、焦点、选择或任务状态不适用。
• 默认 Ctrl+S 只暂存校对草稿，不是正式导出；正式 JSON 仍使用保存按钮。
• 从处理列表移除项目不会删除 PDF/JSON；工作台删除目录项可以撤销。
• 快捷键表中可修改目录工作台的快捷键，修改后同步菜单并记住设置。
• 新增目录默认 Ctrl+N，上移 / 下移默认 Alt+↑ / Alt+↓；原有菜单操作保留。
• “视图 → 界面字号”提供标准100%、较大110%、大字125%。两页、日志和帮助同步，PDF 页面可单独缩放。
• 小窗口展开高级映射时，编辑区按需出现滚动条；在编辑区滚轮或用Tab定位字段，保留目录浏览空间。
• 本说明顶部可检索操作名称、关键词或当前快捷键；Ctrl+F 聚焦本说明的查找栏。
• 原行对照、批量标题和局部识别通过各自的菜单打开；历史可撤销至80步。
• 本说明不触发识别、下载、更新或 PDF/JSON 写入；修改快捷键只保存程序设置。
"""

# Scope is explicit so an entry's text shortcuts never imply list-wide actions.
FIXED_SHORTCUTS = (
    ("通用", "F1", "打开本说明；重复打开复用同一窗口"),
    ("主窗口", "F10", "定位顶部菜单。左右键换菜单，向下键或 Enter 展开，Esc 返回。"),
    ("主窗口两页", "Ctrl+Tab / Ctrl+Shift+Tab", "切换两页；处理任务中或编辑无效时保持当前页"),
    ("本说明", "Esc", "关闭本说明"),
    ("本说明", "Ctrl+F / Enter", "查找本说明中的关键词或快捷键 / 定位下一处说明"),
    ("处理列表", "Ctrl / Shift + 单击", "多选 / 连续选择列表项目"),
    ("处理列表", "Ctrl+A", "筛选时先清除筛选再选中全部项目；不改变写入勾选"),
    ("处理列表", "Space", "切换所选项目的写入勾选"),
    ("处理列表", "Delete", "移除所选项目；保留磁盘文件"),
    ("查找栏", "Enter", "查找 / 应用筛选"),
    ("书名 / 目录查找栏", "Esc", "清除文字和状态筛选；目录工作台恢复筛选前的浏览位置"),
    ("PDF 页码框", "Enter", "查看输入的 PDF 页"),
    ("目录列表", "双击标题", "编辑所选目录标题"),
    ("目录列表", "1–9 / 左右拖动层级栏", "调整所选目录层级"),
    ("PDF 预览", "滚轮 / Ctrl+滚轮", "上下滚动 / 放大缩小；两个页面均支持"),
    ("两页列表", "右键 / Shift+F10", "打开当前列表的操作菜单"),
)

ACTION_DETAILS = {
    "add": "添加目录项；保留原菜单及编辑校验。",
    "move_up": "上移所选目录项；保留原层级与移动规则。",
    "move_down": "下移所选目录项；保留原层级与移动规则。",
    "edit_title": "编辑所选目录标题。",
    "confirm": "确认所选（可多选），并跳到下一待核对项。",
    "delete": "删除所选目录项；多选询问可在草稿/设置中调整。",
    "select_all": "全选当前筛选项；不改变层级或确认状态。",
    "clear": "清除目录列表选中。",
    "expand": "展开所选目录层级；无选中时展开全部。",
    "collapse": "折叠所选目录层级；无选中时折叠全部。",
    "undo": "撤销目录修改。",
    "redo": "重做目录修改。",
    "save_draft": "暂存草稿；保留未确认项，不导出正式 JSON。",
    "find": "定位查找栏并选中查找文字。",
    "page": "定位 PDF 页码输入框。",
}


class HelpDialog:
    """One help window per owner; closing it leaves all work in place."""

    def __init__(self, owner, theme="light"):
        self.owner = owner
        self.profile = getattr(owner, "_pdf_shortcut_profile", None)
        self._profile_listener = self._refresh_shortcuts
        self._capture_window = None
        self._capture_action = None
        self.window = tk.Toplevel(owner)
        self.window.withdraw()
        self.window.title("PDF_Bookmarks · 操作说明与快捷键")
        self.window.transient(owner)
        self.window.geometry("760x550")
        self.window.minsize(610, 420)
        self.window.protocol("WM_DELETE_WINDOW", self.close)
        self.window.bind("<Escape>", self.close)
        self.window.bind("<Control-f>", self._focus_search)
        self.window.bind("<Control-F>", self._focus_search)
        self.window.bind("<Destroy>", self._destroyed, add="+")
        frame = ttk.Frame(self.window, padding=12)
        frame.pack(fill="both", expand=True)
        ttk.Label(frame, text="操作说明与快捷键", style="Section.TLabel").pack(anchor="w")
        ttk.Label(frame, text="按使用区域生效；输入框保留原有文字编辑操作。",
                  style="Muted.TLabel").pack(anchor="w", pady=(4, 10))
        search = ttk.Frame(frame)
        search.pack(fill="x", pady=(0, 6))
        ttk.Label(search, text="查找说明").pack(side="left", padx=(0, 6))
        self.search_text = tk.StringVar(self.window)
        self.search_entry = ttk.Entry(search, textvariable=self.search_text)
        self.search_entry.pack(side="left", fill="x", expand=True)
        self.search_entry.bind("<Return>", self._next_match)
        self.clear_search_button = ttk.Button(search, text="清除", style="Secondary.TButton",
                                               command=lambda: self.search_text.set(""))
        self.clear_search_button.pack(side="left", padx=(6, 0))
        self.search_status = tk.StringVar(self.window)
        ttk.Label(search, textvariable=self.search_status, style="Muted.TLabel").pack(side="left", padx=(6, 0))
        footer = ttk.Frame(frame)
        footer.pack(side="bottom", fill="x", pady=(10, 0))
        ttk.Label(footer, text="Esc 关闭 · 仅快捷键设置可修改，不改 PDF/JSON",
                  style="Muted.TLabel").pack(side="left")
        self.close_button = ttk.Button(footer, text="关闭", command=self.close, style="Secondary.TButton")
        self.close_button.pack(side="right")
        self.tabs = ttk.Notebook(frame)
        self.tabs.pack(fill="both", expand=True)
        usage, shortcuts = ttk.Frame(self.tabs), ttk.Frame(self.tabs)
        self.tabs.add(usage, text="操作说明")
        self.tabs.add(shortcuts, text="快捷键表")
        self.usage = tk.Text(usage, wrap="word", padx=12, pady=10, relief="flat", borderwidth=0,
                             width=60, height=16, takefocus=True, font="TkDefaultFont")
        self.usage.insert("1.0", USAGE)
        self.usage.configure(state="disabled")
        self.usage.tag_configure("help_match", underline=True)
        self._usage_matches = []
        self._match_index = -1
        usage_scroll = ttk.Scrollbar(usage, command=self.usage.yview)
        self.usage.configure(yscrollcommand=usage_scroll.set)
        usage_scroll.pack(side="right", fill="y")
        self.usage.pack(fill="both", expand=True)
        self.shortcut_detail = ttk.Label(shortcuts, text="选择一条快捷键可查看完整说明。",
                                         wraplength=650, justify="left")
        self.shortcut_detail.pack(side="bottom", fill="x", padx=8, pady=8)
        shortcut_settings = ttk.Frame(shortcuts)
        shortcut_settings.pack(side="bottom", fill="x", padx=8, pady=(4, 0))
        self.edit_shortcut_button = ttk.Button(shortcut_settings, text="修改快捷键…",
                                               command=self._edit_shortcut)
        self.edit_shortcut_button.pack(side="left")
        self.reset_shortcut_button = ttk.Button(shortcut_settings, text="恢复所选默认",
                                                command=self._reset_shortcut)
        self.reset_shortcut_button.pack(side="left", padx=6)
        self.reset_all_button = ttk.Button(shortcut_settings, text="全部恢复默认",
                                           command=self._reset_all_shortcuts)
        self.reset_all_button.pack(side="left")
        self.shortcut_status = tk.StringVar(self.window)
        self.shortcut_status_label = ttk.Label(shortcuts, textvariable=self.shortcut_status,
                                               wraplength=650, style="Muted.TLabel")
        self.shortcut_status_label.pack(side="bottom", fill="x", padx=8, pady=(4, 0))
        shortcuts.bind("<Configure>", lambda event: self.shortcut_detail.configure(
            wraplength=max(100, event.width - 20)), add="+")
        shortcuts.bind("<Configure>", lambda event: self.shortcut_status_label.configure(
            wraplength=max(100, event.width - 20)), add="+")
        self.shortcuts = ttk.Treeview(shortcuts, columns=("scope", "key", "action"),
                                       show="headings", selectmode="browse")
        for column, heading, width in (("scope", "作用区域", 100), ("key", "快捷键 / 操作", 205),
                                        ("action", "说明", 380)):
            self.shortcuts.heading(column, text=heading)
            self.shortcuts.column(column, width=width, minwidth=90, stretch=column == "action")
        for index, row in enumerate(FIXED_SHORTCUTS):
            self.shortcuts.insert("", "end", iid=f"fixed:{index}", values=row)
        for action, command in COMMANDS.items():
            self.shortcuts.insert("", "end", iid=action,
                                  values=(command["scope"], command["default"], ACTION_DETAILS[action]))
        self._shortcut_order = self.shortcuts.get_children()
        self.shortcuts.bind("<<TreeviewSelect>>", self._shortcut_selected)
        shortcuts_scroll = ttk.Scrollbar(shortcuts, command=self.shortcuts.yview)
        self.shortcuts.configure(yscrollcommand=shortcuts_scroll.set)
        shortcuts_scroll.pack(side="right", fill="y")
        self.shortcuts.pack(fill="both", expand=True)
        # Do not install a global ttk theme when a standalone host owns it.
        if refresh_theme_widgets(self.window) is None:
            palette = PALETTES.get(theme, PALETTES["light"])
            self.window.configure(background=palette["background"])
            self.usage.configure(background=palette["input_background"], foreground=palette["foreground"],
                                 insertbackground=palette["foreground"], selectbackground=palette["selected_background"],
                                 selectforeground=palette["selected_foreground"])
        if self.profile is not None:
            self.profile.subscribe(self._profile_listener)
        self._search_trace = self.search_text.trace_add("write", self._filter_help)
        self._refresh_shortcuts()
        self.show()

    def _shortcut_selected(self, _event=None):
        selected = self.shortcuts.selection()
        if selected:
            scope, key, action = self.shortcuts.item(selected[0], "values")
            editable = selected[0] in COMMANDS and self.profile is not None and self.profile.editable
            suffix = "可修改；仅在所列区域生效。" if editable else "固定操作；保留原有行为。"
            if selected[0] in COMMANDS and not editable:
                suffix = "当前窗口仅查看；请在程序中打开 F1 后修改。"
            self.shortcut_detail.configure(text=f"{scope} · {key}\n{action}\n{suffix}")
        else:
            self.shortcut_detail.configure(text="选择一条快捷键可查看完整说明。")
        self._update_shortcut_controls()

    def _focus_search(self, _event=None):
        self.search_entry.focus_set()
        self.search_entry.selection_range(0, "end")
        return "break"

    @staticmethod
    def _search_key(value):
        return "".join(value.casefold().split()).replace("↑", "up").replace("↓", "down")

    def _filter_help(self, *_args):
        query = self.search_text.get().strip()
        terms = [self._search_key(term) for term in query.split()]
        self.usage.tag_remove("help_match", "1.0", "end")
        self._usage_matches = []
        self._match_index = -1
        for term in query.split():
            position = "1.0"
            while position := self.usage.search(term, position, stopindex="end", nocase=True):
                end = f"{position}+{len(term)}c"
                self.usage.tag_add("help_match", position, end)
                self._usage_matches.append(position)
                position = end
        self._usage_matches = sorted(set(self._usage_matches), key=lambda value: tuple(map(int, value.split("."))))
        visible = []
        for iid in self._shortcut_order:
            row = self._search_key(" ".join(self.shortcuts.item(iid, "values")))
            if not terms or all(term in row for term in terms):
                self.shortcuts.move(iid, "", "end")
                visible.append(iid)
            else:
                self.shortcuts.detach(iid)
        selection = self.shortcuts.selection()
        if selection and selection[0] not in visible:
            self.shortcuts.selection_remove(selection)
        self._shortcut_selected()
        self.search_status.set(f"说明 {len(self._usage_matches)} 处 · 快捷键 {len(visible)} 项" if query else "")
        if self._usage_matches:
            self.usage.see(self._usage_matches[0])

    def _next_match(self, _event=None):
        if self._usage_matches and self.tabs.index(self.tabs.select()) == 0:
            self._match_index = (self._match_index + 1) % len(self._usage_matches)
            self.usage.see(self._usage_matches[self._match_index])
        elif self.shortcuts.get_children():
            iid = self.shortcuts.get_children()[0]
            self.shortcuts.selection_set(iid)
            self.shortcuts.focus(iid)
            self.shortcuts.see(iid)
            self._shortcut_selected()
        return "break"

    def _selected_action(self):
        selected = self.shortcuts.selection()
        return selected[0] if selected and selected[0] in COMMANDS else None

    def _update_shortcut_controls(self):
        writable = self.profile is not None and self.profile.editable
        action = self._selected_action()
        self.edit_shortcut_button.configure(state="normal" if writable and action else "disabled")
        self.reset_shortcut_button.configure(
            state="normal" if writable and action in self.profile.overrides else "disabled")
        self.reset_all_button.configure(
            state="normal" if writable and self.profile.overrides else "disabled")

    def _refresh_shortcuts(self):
        for action, command in COMMANDS.items():
            key = self.profile.key(action) if self.profile is not None else command["default"]
            self.shortcuts.item(action, values=(command["scope"], key, ACTION_DETAILS[action]))
        self._filter_help()

    def _edit_shortcut(self):
        action = self._selected_action()
        if action is None or self.profile is None or not self.profile.editable:
            return
        if self._capture_window is not None and self._capture_window.winfo_exists():
            self._capture_window.lift()
            return
        self._capture_action = action
        capture = self._capture_window = tk.Toplevel(self.window)
        capture.title("修改快捷键")
        capture.transient(self.window)
        capture.resizable(False, False)
        capture.protocol("WM_DELETE_WINDOW", self._close_capture)
        capture.bind("<KeyPress>", self._capture_key)
        frame = ttk.Frame(capture, padding=14)
        frame.pack(fill="both", expand=True)
        command = COMMANDS[action]
        ttk.Label(frame, text=f'{command["scope"]} · {command["label"]}',
                  style="Section.TLabel").pack(anchor="w")
        ttk.Label(frame, text="按下新的组合键；Esc 取消。输入框中的文字编辑键仍保留。",
                  wraplength=390).pack(anchor="w", pady=(8, 6))
        self.capture_value = tk.StringVar(capture, self.profile.key(action))
        self.capture_entry = ttk.Entry(frame, textvariable=self.capture_value, state="readonly", width=38)
        self.capture_entry.pack(fill="x")
        self.capture_entry.bind("<KeyPress>", self._capture_key)
        self.capture_status = tk.StringVar(capture)
        ttk.Label(frame, textvariable=self.capture_status, wraplength=390,
                  style="Muted.TLabel").pack(fill="x", pady=8)
        buttons = ttk.Frame(frame)
        buttons.pack(fill="x")
        ttk.Button(buttons, text="取消", command=self._close_capture).pack(side="right")
        ttk.Button(buttons, text="应用", command=self._apply_shortcut,
                   style="Accent.TButton").pack(side="right", padx=6)
        refresh_theme_widgets(capture)
        capture.update_idletasks()
        self.capture_entry.focus_force()

    def _capture_key(self, event):
        if event.keysym == "Escape":
            return self._close_capture()
        key = event_key(event)
        if key is not None:
            self.capture_value.set(key)
            self.capture_status.set("")
        return "break"

    def _apply_shortcut(self):
        if self._capture_window is None:
            return
        try:
            self.profile.set_key(self._capture_action, self.capture_value.get())
        except (ValueError, OSError) as error:
            self.capture_status.set(f"未保存：{error}")
            return
        self.shortcut_status.set("快捷键已保存；菜单和快捷键表已同步。")
        self._close_capture()

    def _reset_shortcut(self):
        action = self._selected_action()
        if action is not None and self.profile is not None and self.profile.editable:
            self._reset_keys(action)

    def _reset_all_shortcuts(self):
        if self.profile is not None and self.profile.editable:
            self._reset_keys()

    def _reset_keys(self, action=None):
        try:
            self.profile.reset(action)
        except (ValueError, OSError) as error:
            self.shortcut_status.set(f"未保存：{error}")
            return
        self.shortcut_status.set("已恢复默认快捷键；菜单和快捷键表已同步。")

    def _close_capture(self):
        capture, self._capture_window = self._capture_window, None
        self._capture_action = None
        if capture is not None and capture.winfo_exists():
            capture.destroy()
        return "break"

    def show_shortcuts(self):
        self.tabs.select(1)
        self.shortcuts.focus_set()

    def show(self):
        self.window.deiconify()
        self.window.lift()
        self.tabs.focus_set()
        return self

    def close(self, _event=None):
        if self.window.winfo_exists():
            self.window.destroy()
        return "break"

    def _destroyed(self, event):
        if event.widget is self.window:
            self.search_text.trace_remove("write", self._search_trace)
            if self.profile is not None:
                self.profile.unsubscribe(self._profile_listener)
            self._close_capture()
            if getattr(self.owner, "_pdf_help_dialog", None) is self:
                delattr(self.owner, "_pdf_help_dialog")


def show_help(parent, theme="light"):
    """Show or raise the owner's nonmodal reference and return its dialog."""
    owner = parent.winfo_toplevel()
    existing = getattr(owner, "_pdf_help_dialog", None)
    if existing is not None and existing.window.winfo_exists():
        return existing.show()
    dialog = HelpDialog(owner, theme)
    owner._pdf_help_dialog = dialog
    return dialog
