"""Local, nonmodal operation reference shared by the two workspaces."""

import tkinter as tk
from tkinter import ttk

from shortcut_keys import COMMANDS, event_key
from ui_theme import PALETTES, refresh_theme_widgets


USAGE = """目录工作台 · 校对并写入一本书
1. 拖入 PDF，可一并拖入已有目录 JSON。识别或载入目录后，在目录旁核对原页。
2. 需要目录文件时点「保存 JSON」。已有同名文件时会询问，旁边的箭头可另存副本。
3. 写回原书时点「预览写入…」，核对书名、数量和替换选项后点「确认写入此 PDF」。标题、层级或目标页有问题时，程序会选中需要修正的条目。
4. 缺页时可点「补全并预览写入…」。点「查看补全」逐项核对，再点「返回原处」。未能定位的条目会停下来供核对，补全可撤销。

批量写入 · 已有目录的 PDF
1. 在「视图 → 批量写入…」打开队列。选择或拖入 PDF、目录 JSON、文件夹，点“预览”。
   单本预览就绪后，点顶栏“文件队列”可查看勾选、添加文件或返回队列。批量处理时队列直接显示。
2. 高亮选中用于查看；“写入”勾选决定处理哪些 PDF。两者相互独立。
   在「写入清单」逐本查看添加、替换或跳过的原因。同名文件显示文件夹提示。双击或按 Enter 可定位文件。
   部分写入失败后，点「重新预览失败项」只核对仍勾选的失败文件。再次确认才会写入。
3. 在中间选书签，右侧看原页。核对底部的勾选数量和写入设置后，点右下角“2. 写入勾选的 PDF”。
   替换/跳过、备份、清缓存及成功后删除 JSON 的原有选项均在“写入设置”中。
   「筛查疑点」在现有搜索和分类内找问题。待定位的行可能显示候选页，请看过正文后再采用。再点「返回筛选」或「返回目录」回到原处。
   选中目录项后，可在「页面工具 → 页面显示」开启「同时对照原目录行」。
   点「目录原页／目标页」切换。单条疑点可用「页面工具 → 识别工具 → AI 复核框选区域…」，已有选区可以直接复用。
   核对裁图和服务地址，点「发送这张裁图」才联网。候选在原页下方展示，突出有变化的字、层级及页码。
   Ctrl / Shift 可多选并采纳。歧义项可定位手改，Ctrl+Z 可撤销采纳。
   过滤列表不会取消勾选。点底部的筛选隐藏数量，核对筛选外仍将写入的书。用「列表操作 → 仅当前结果」选择或勾选可见文件。
   Ctrl+A 会清除筛选再选中全部。“列表操作 → 全勾选 / 全不勾”包含隐藏项目。
   双击处理列表的状态，或右键选择“单本处理详情…”，查看独立的预览、写入及清理结果。
   顶栏显示所选书名，悬停可看全名和路径。右侧“文件位置”可以复制路径或打开所在文件夹。

共享书籍工作区
   点顶栏最左侧的「书籍工作区」展开或收起窗内侧栏。默认靠左，已选右侧时继续靠右，可在旁边校对、预览或写入。
   「操作 → 侧栏布局 → 优先贴靠窗外」适用于普通窗口，记住勾选状态。空间不足、最大化或全屏时，书单在窗内与工作页并排。
   选择或拖入 PDF 即登记。直接拖入书单可批量加书，在工作台拖入多本时继续保留当前草稿。
   拖动窗内书单的内侧边缘调整宽度，双击恢复自动宽度。用 Tab 聚焦分隔线后，左右键调宽，Home 恢复。
   双击书名或按 Enter 打开校对。点「书名」列头可显示勾选框，也可用 Ctrl、Shift 或空格多选。多选时底部按钮显示实际可启动的任务和数量。
   ▸ 标明正在校对的书。书单多选不会改变单书写入的目标。单本识别可用「操作 → 识别任务 → 开始所选」。
   窄书单优先显示「作者_年份_书名」中的书名，悬停查看路径。「查找」支持原文件名、文件夹和状态组合筛选。结果内 Ctrl+A 只选当前显示的书，Esc 返回完整书单。
   右键书名或按 Shift+F10 打开操作菜单。「书籍详情」显示任务、校对、写入状态及可复制的 PDF 路径。

目录工作台 · 生成与编辑
   直接打开带书签的 PDF 即可修改已有目录。也可载入已有 JSON 或恢复暂存草稿。点“编辑条目”展开层级、标题和页码。
   「查找与筛选」可按标题、状态缩小范围，或切换为目录树。输入标题即更新结果，「下一疑点」在结果内循环。点「清除筛选」可恢复先前的浏览位置。
   跳到另一页后，可以从「页面工具 → 页面显示」返回或前进，恢复当时的缩放和滚动位置。预览工具的短线标记当前所看的原页或目标页。
   点「筛查疑点」的计数或搜「按章查看疑点」，可按章节定位问题。横拖层级列可预看上级和受影响的未选项，Esc 取消。
1. 在「设置 → AI 服务」填入地址和密钥。官方列表有 GPT-6.2 Sol 和 Astra 时优先显示这两项。可自动选择、手填或改选模型；查询失败后重新展开可重试。内置示例图可检验识图能力。
   密钥默认只用到退出，主动勾选后可在此设备记住，也可点「忘记密钥」。
   「设置 → 工作台」可选择默认视图、正文提取和减少动画。
   「设置 → 目录规则」可设置新书的目录栏数、标题编号、优先校对已有书签，以及草稿自动暂存和多项删除确认。
2. 若仅为本书调整栏数或编号，展开「文件与识别」或打开「更多校对 → 本书设置 → 本书识别规则」。已有目录可选「校对已有书签」，需要重读目录页时选「自动识别目录」。
   在“文件与识别 → 从 PDF 生成”中指定目录页范围并点“自动识别目录”。
   AI 校对先看多选或筛选出的条目所在页，其次按设置选择疑点页。核对页码后再确认发送。
   “AI 生成目录”可读取指定目录原页。结果通过输出检查后可另存 JSON，页码待定位时可另存 .ai-draft.json 并接着校对。
   「AI 校对…」在预览侧展示差异。点「目录原页」和「目标页」可核对同一建议。只有一处改动时可直接采纳，多处改动可从「更多」按字段处理。
   长标题先看改动附近的字符和原行。缺少行框时会提示未定位。目标页符合映射也要留意插页与页码重启。
   父子章节涉及关联调整时，先查看整组再决定。可「保留原文」或复看「格式差异」。展开「清单」可跳选或多选。关闭后可用「继续 AI 对照」接着看。
3. 校对标题、层级、印刷页与 PDF 实际页。默认 Enter 确认所选并跳到下一待核对项。
4. 点「保存 JSON」或「预览写入…」。希望每条都经人工核对时，可在「设置 → 目录规则 → 校对习惯」开启逐项确认。
   「写入详情」可核对原书签和本次书签的标题、层级及目标页，也可临时调整本书选项。默认值在「设置 → 书签写入」。

校对辅助与局部识别
• 在“目录操作 → 批量编辑 → 粘贴目录文本”预览后追加或替换整章。选中条目并浏览正确目标页后，“页面工具 → 页码与落点”可校准本段、指定页内落点或设置阅读器页标。
• “设置 → AI 服务”可只用内置目录图测试所填模型。
• 有缺页时可点底部「待定位 · 补全」，也可从目标页预览或「页面工具 → 定位」打开。补全可撤销。
• 多页 AI 任务中断后，重新打开同一任务即可核对待发送的页码。可沿用已完成页，或选择重新识别。
• 常规视图显示目录数量和待定位数。“下一疑点”跳到需细看的条目。开启逐项确认或筛选“待确认”时显示人工进度，“下一待核对”在筛选范围内定位。
• 三种外观都用粗体和底纹标出一级条目。查找栏按 Esc 或点“清除筛选”返回全目录。
• 预览上方可翻页，点「目标页」回到当前条目。窄窗打开目录原页时自动缩小，手动缩放后沿用所选比例。预览下方「页面工具 → 页面显示」可以重新适合宽度。
• Ctrl+单击原目录行或目标页附近的落点，可反查对应书签。AI 差异文字上右键，可单独采纳标题、页码或层级。\n• 可搜「错页」「只校对这行」「重复」「恢复书签」。Ctrl+K 已分配给其他命令时，以自定义键为准。在工具内按 Esc 清空搜索，再按一次关闭。
• “更多校对 → 草稿与历史”可暂存、恢复草稿、撤销或重做，快捷键见本窗口的快捷键表。
• 底部显示实际保存位置。选“自定义目录”后可编辑或浏览目录。
• “查看问题…”区分保存阻塞与复核提示，也可从“更多校对”进入问题清单或直接定位“下一问题”。
• 保存未完成时，原因保留在底部。发现本书暂存时，可点底部“恢复草稿”回到上次选择和预览位置。
• 「更多校对」集中页码映射和批量确认。应用映射前可预览新旧页码，应用后可抽查变动的目标页。
• 「页面工具 → 页面显示 → 同时对照原目录行」展开原行裁图。裁图有自己的滚动条，目标页可以单独缩放。
• 选中目录项后，在“目录操作 → 批量编辑 → 批量修改所选标题…”先预览再应用；只改所选，整次修改可一次撤销。
• 局部识别前先在右侧查看目录页。在“页面工具 → 设置选区”框选区域或设置栏线，再从“识别工具”选择重识别并比较。
• 文字层效果差时可选“识别工具 → 强制本地 OCR 并比较…”；仅针对当前目录页，不强制识别整本书。
• 点「下一项」可先看后面的差异。已采纳和一致项会移出清单，待定位或未读出的条目可点「定位手改」。在页码框输入页码后，按回车或点「前往」跳页。
• 从 JSON 导入、已确认和手工修改的条目默认受保护，勾选允许替换后才可采纳相应建议。
• 接受部分候选时，程序按完整目录调整已采纳项的编号，保留原页码映射。可一次撤销。
• “更多校对 → 本书设置 → 最近识别与缓存诊断…”查看当前会话记录。缓存预算64 MiB，仅为缓存数据上限，不是程序总内存上限。

界面与记录
• 顶部“编辑”随当前工作页显示列表操作；文件选择和写入设置保留在页面中。
• 在“视图”打开专注模式，目录工作台和批量队列共用此设置。
• 日间、夜间、护眼模式以及“恢复本页默认布局”均在“视图”中。
• “帮助 → 版本与更新”保留检查、下载及安装更新；发现新版本时显示版本提示。
• 菜单中灰色项目表示当前页、焦点、选择或任务状态不适用。
• 默认 Ctrl+S 暂存草稿，保留未完成的输入和人工校对标记。正式目录使用「保存 JSON」。
• 从处理列表移除项目不会删除 PDF/JSON；工作台删除目录项可以撤销。
• 快捷键表中可修改目录工作台的快捷键，修改后同步菜单并记住设置。
• 新增目录默认 Ctrl+N，上移 / 下移默认 Alt+↑ / Alt+↓；原有菜单操作保留。
• “视图 → 界面字号”提供标准100%、较大110%、大字125%。工作台、批量队列、日志和帮助同步，PDF 页面可单独缩放。
• 小窗口展开高级映射时，编辑区按需出现滚动条；在编辑区滚轮或用Tab定位字段，保留目录浏览空间。
• 本说明顶部可检索操作名称、关键词或当前快捷键；Ctrl+F 聚焦本说明的查找栏。
• 原行对照、批量标题和局部识别通过各自的菜单打开；历史可撤销至80步。
• 本说明不触发识别、下载、更新或 PDF/JSON 写入；修改快捷键只保存程序设置。
"""

# Scope is explicit so an entry's text shortcuts never imply list-wide actions.
FIXED_SHORTCUTS = (
    ("通用", "F1", "打开本说明；重复打开复用同一窗口"),
    ("主窗口", "F10", "定位顶部菜单。左右键换菜单，向下键或 Enter 展开，Esc 返回。"),
    ("主窗口", "Ctrl+Tab / Ctrl+Shift+Tab", "打开批量写入或返回目录工作台；从设置返回原任务"),
    ("本说明", "Esc", "关闭本说明"),
    ("目录工作台", "Ctrl+K", "搜索目录工具、检查正文、迁移书签和导出目录。自定义键优先"),
    ("本说明", "Ctrl+F / Enter", "查找本说明中的关键词或快捷键 / 定位下一处说明"),
    ("处理列表", "Ctrl / Shift + 单击", "多选 / 连续选择列表项目"),
    ("处理列表", "Ctrl+A", "筛选时先清除筛选再选中全部项目；不改变写入勾选"),
    ("处理列表", "Space", "切换所选项目的写入勾选"),
    ("处理列表", "Delete", "移除所选项目；保留磁盘文件"),
    ("书单", "Ctrl+F / Esc", "按书名、文件夹或状态查找 / 退出查找；结果内 Ctrl+A 只选可见书籍"),
    ("书单", "Space", "切换当前行选中状态，保留正在校对的书"),
    ("书单查找栏", "Enter", "把焦点移到结果，再按 Enter 执行当前选择"),
    ("查找栏", "Enter", "查找 / 应用筛选"),
    ("书名 / 目录查找栏", "Esc", "清除文字和状态筛选；目录工作台恢复筛选前的浏览位置"),
    ("PDF 页码框", "Enter", "查看输入的 PDF 页"),
    ("目录列表、预览或页码框", "Alt+← / Alt+→", "返回上个浏览位置 / 前进。已有自定义快捷键优先"),
    ("目录列表", "双击标题", "编辑所选目录标题"),
    ("目录列表", "1–9 / 左右拖动层级栏", "调整所选目录层级"),
    ("PDF 预览", "滚轮 / Ctrl+滚轮", "上下滚动 / 放大缩小；两个页面均支持"),
    ("目录或批量列表", "右键 / Shift+F10", "打开当前列表的操作菜单"),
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
