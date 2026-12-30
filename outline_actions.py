"""On-demand bookmark tools. No document, raster or service loaded at startup."""
from copy import deepcopy
from pathlib import Path
import sqlite3
import tkinter as tk
from tkinter import filedialog, messagebox, ttk

from bookmarks_core import BookmarkError
from review_dialogs import ReviewWindow
from session_cache import pdf_identity
from toc_generation import Draft, _cancelled


def commands(editor):
    prompt = "输入关键词搜索所有工具。可试试「错页」「重复」「只校对这行」。"
    win = ReviewWindow(editor.window, "目录工具", prompt)
    win.geometry("650x460")
    query = tk.StringVar(win)
    filters = ttk.Frame(win.body)
    filters.pack(fill="x", pady=(0, 10))
    scope = tk.StringVar(win, "常用")
    category = ttk.Combobox(filters, width=8, textvariable=scope, state="readonly",
                            values=("常用", "生成", "校对", "迁移", "导出", "书单", "设置", "全部"))
    category.pack(side="left", padx=(0, 8))
    search = ttk.Entry(filters, textvariable=query)
    search.pack(side="left", fill="x", expand=True)
    tree = ttk.Treeview(win.body, columns=("group", "action"), show="", selectmode="browse",
                        style="BookTable.Treeview")
    tree.column("group", width=80, stretch=False, anchor="center")
    tree.column("action", width=360)
    bar = ttk.Scrollbar(win.body, command=tree.yview)

    def scroll(first, last):
        bar.set(first, last)
        if float(first) > 0 or float(last) < 1:
            if not bar.winfo_manager():
                bar.pack(side="right", fill="y", before=tree)
        elif bar.winfo_manager():
            bar.pack_forget()

    tree.configure(yscrollcommand=scroll)
    tree.pack(fill="both", expand=True)
    empty = ttk.Label(tree, text="没有匹配的工具，试试「页码」或「书签」。", style="Hint.TLabel")
    items = [
        ("校对", "核对正文标题、页码偏移和页内落点", lambda: start(editor, "audit"),
         "错页 跳错页 错位 页码对不上 标题不符 页码不对 查错页"),
        ("生成", "从正文标题提取目录", lambda: start(editor, "body"),
         "识别正文标题 从正文生成 没有目录"),
        ("生成", "按框选或所选的标题样例提取目录", lambda: start(editor, "sample"),
         "框选标题 提取选区"),
        ("生成", "按上次的标题样式提取目录", lambda: start(editor, "template"),
         "复用上次样式"),
        ("迁移", "从另一版本的 PDF 迁移书签", lambda: start(editor, "transfer"),
         "换版本 旧书签 旧版 换版"),
        ("迁移", "合并多本书签到已合订的 PDF", lambda: start(editor, "combine"),
         "拼接 合并书签 合订本"),
        ("恢复", "从原书备份取回书签为草稿", lambda: start(editor, "history"),
         "恢复书签 还原书签 从备份恢复 旧书签"),
        ("编辑", "以缩进文本编辑当前章节", lambda: chapter(editor),
         "批量改标题 章节缩进"),
        ("导出", "另存带可点击目录的 PDF 副本", lambda: export(editor, True),
         "正文链接 目录链接 热区 超链接"),
        ("导出", "导出可跳转的 Markdown 目录", lambda: export(editor, False),
         "导出md"),
        ("索引", "提取定理、定义与引理索引", lambda: start(editor, "math"),
         "数学索引"),
        ("校对", "定位下一疑点", editor.next_issue,
         "下一问题 下一个疑点"),
        ("校对", "按当前页校准本段", editor.calibrate_segment,
         "错页 页码错位 偏移校正 对齐页码 跳错页 校准本章"),
        ("校对", "只让 AI 核对所选原行裁图", editor.review_selected_crop,
         "只校对这行 局部复核 框选复核 只看这行"),
        ("书单", "跨书查找章节", lambda: search_books(editor),
         "查找其他书 跨书查找"),
        ("书单", "打开下一本待校对的书", editor.book_workspace.next_pending,
         "继续下一本"),
        ("书单", "查找内容完全相同的 PDF", lambda: search_books(editor, duplicates=True),
         "重复 查重 去重 同一本书 重复文件"),
        ("书单", "预览写入书单所选书籍", lambda: editor.book_workspace.write_selected() if editor.book_workspace.tree else editor.book_workspace.show(),
         "批量写入 书单写入"),
        ("校对", "显示或隐藏手动删除的 AI 候选", editor.toggle_deleted_candidates,
         "删过的 前言又出现 恢复候选"),
        ("设置", "目录规则和校对习惯", lambda: editor._open_settings("rules"),
         "编号 目录栏数 自动暂存"),
        ("设置", "写入默认值", lambda: editor._open_settings("writing"),
         "备份设置 写入设置 替换书签"),
        ("设置", "AI 服务与视觉模型", lambda: editor._open_settings("service"),
         "AI设置 API Key APIKey 密钥 更换模型 换模型 模型设置"),
        ("校对", "按章查看疑点", editor.show_issue_chapters, "章节疑点 分布 章节总览 按章定位"),
    ]

    def describe(_event=None):
        selection = tree.selection()
        tip = prompt
        if selection:
            action = items[int(selection[0])][1]
            if action == "只让 AI 核对所选原行裁图":
                rows, error = editor._crop_rows()
                tip = error or f"仅预览所选 {len(rows)} 行的裁图，可能含邻行。确认后才发送。"
            elif action == "按当前页校准本段":
                tip = "先选中目录条目，翻到它应跳转的真实页面。确认范围后才会修改草稿。"
            elif action == "从原书备份取回书签为草稿":
                tip = "选择这本书的原书备份。取回后先校对草稿，写入仍需确认。"
            elif action == "从另一版本的 PDF 迁移书签":
                tip = "选择另一个版本，核对其书签在当前版本中的位置。"
            elif action == "查找内容完全相同的 PDF":
                tip = "对比书单内 PDF 的内容，只列出结果，保留所有文件。"
        win.introduction.configure(text=tip)

    def update(*_):
        terms = query.get().casefold().split()
        tree.delete(*tree.get_children())
        matches = []
        for i, (group, name, _, aliases) in enumerate(items):
            if not terms:
                section = {"恢复": "迁移", "索引": "导出", "编辑": "校对"}.get(group, group)
                if scope.get() == "常用":
                    if i not in ((0, 7, 8, 11, 13, 15) if editor.draft else (1, 2, 3, 4, 5, 6)):
                        continue
                elif scope.get() not in ("全部", section):
                    continue
            title = (group + name).casefold().replace(" ", "")
            words = aliases.casefold().split()
            if all(t in title or any(t in word for word in words) for t in terms):
                matches.append((sum(t not in title for t in terms), i))
        for _, i in sorted(matches):
            tree.insert("", "end", str(i), values=items[i][:2])
        count = len(tree.get_children())
        if count:
            empty.place_forget()
        else:
            empty.place(relx=.5, rely=.45, anchor="center")
        label = f"搜索到 {count} 项" if terms else scope.get()
        win.status.set(f"{label}    ↑ ↓ 选择    Enter 打开    Esc " + ("清除搜索" if terms else "关闭"))
        move(0)
        describe()

    def move(step):
        rows = tree.get_children()
        if rows:
            i = rows.index(tree.focus()) if tree.focus() in rows else 0
            current = rows[(i+step) % len(rows)]
            tree.selection_set(current)
            tree.focus(current)
            tree.see(current)
        return "break"

    def choose(_event=None):
        if tree.selection():
            command = items[int(tree.selection()[0])][2]
            win.destroy()
            if not editor.closed and not editor.busy:
                try:
                    command()
                except (ValueError, OSError, BookmarkError, sqlite3.Error) as error:
                    editor.status.set(str(error))
        return "break"
    category.bind("<<ComboboxSelected>>", lambda _: query.set(""))
    win.watch(query, "write", update)
    search.bind("<Down>", lambda _: move(1))
    search.bind("<Up>", lambda _: move(-1))
    def escape(_event):
        if query.get().strip():
            query.set("")
            search.focus_set()
        else:
            win.destroy()
        return "break"

    tree.bind("<<TreeviewSelect>>", describe)
    tree.bind("<Double-1>", lambda event: choose() if tree.identify_row(event.y) else "break")
    win.bind("<Escape>", escape)
    win.bind("<Return>", choose)
    win.bind("<KP_Enter>", choose)
    update()
    win.show()
    search.focus_set()
    return win


def context(editor):
    if editor.closed or editor.busy or not editor._apply_auto(report=True):
        raise ValueError("请先完成当前编辑。")
    path = editor._pdf_path()
    identity = pdf_identity(path)
    if editor.draft is not None:
        editor._same_pdf()
        if editor._draft_identity and tuple(identity[1:]) != editor._draft_identity:
            raise ValueError("原书已变化，请重新打开。")
    return path, identity, deepcopy(editor.draft)


def require_current(editor, identity, baseline):
    if (editor.closed or editor.busy or editor._dirty_fields or editor.draft != baseline
            or pdf_identity(editor._pdf_path()) != identity):
        raise ValueError("书籍或草稿已变化，请重新分析。")


def start(editor, mode):
    import json
    path, identity, baseline = context(editor)
    protected = set()
    if not baseline and editor.store and editor.store.exists(path) and mode != "math":
        raise ValueError("本书有本地草稿，请先恢复后再比较其他目录来源。")
    if baseline:
        protected = {i for i, e in enumerate(editor.draft.entries)
                     if editor._entry_token(e) in editor._manual_tokens or e.confidence == "手工校正"}
    selected = editor._matching_selection() if baseline else []
    if mode == "audit" and not baseline:
        raise ValueError("请先打开已有目录，或选择「从正文标题提取目录」。")
    sample_page = editor._displayed_page if mode == "sample" else None
    sample_rect = editor.page_regions.get(sample_page, {}).get("rect") if sample_page else None
    if mode == "sample" and (len(selected) > 3 or not selected and not sample_rect):
        raise ValueError("请选择一到三个已定位的标题，每级一个。无目录时可浏览原页并框选一个正文标题。")
    styles = []
    if mode == "template":
        stored = editor.book_workspace.db.execute("SELECT * FROM preferences WHERE name='heading_styles'").fetchone()
        if not stored:
            raise ValueError("请先按所选标题样例提取一次。")
        styles = [tuple(s) for s in json.loads(stored[1])]
        if not 1 <= len(styles) <= 3 or any(len(s) != 2 or type(s[0]) not in (int, float) or type(s[1]) is not bool for s in styles):
            raise ValueError("样式记录无效，请重新选择标题样例。")
    files = []
    if mode in ("transfer", "combine", "history"):
        files = filedialog.askopenfilenames(parent=editor.window, title="按合订顺序选择来源" if mode=="combine" else "选择来源 PDF",
                                           initialdir=str(path.parent / "_backup" if mode=="history" else path.parent),
                                           filetypes=[("PDF", "*.pdf")])
        if not files:
            return
        if mode != "combine" and len(files) != 1:
            raise ValueError("请选择一份来源 PDF。")
    token = editor._operation + 1
    progress = lambda s: editor.events.put(("progress", token, s))
    cancel = editor.cancel
    def work():
        import pymupdf
        from outline_evidence import audit, discover, key, scan
        from outline_outputs import import_books
        with pymupdf.open(path) as doc:
            if not doc.is_pdf or doc.needs_pass or not len(doc):
                raise ValueError("请选择可读取的 PDF。")
            draft = baseline or Draft(path, len(doc), [], [], None, "正文标题", [])
            warnings, choices, volumes, anchors = [], [], [], {}
            if mode in ("combine", "history"):
                if mode == "history":
                    from bookmarks_core import _sha256
                    if Path(files[0]).samefile(path) or _sha256(path, Path(files[0]).stat().st_size) != _sha256(Path(files[0])):
                        raise ValueError("无法验证备份属于当前 PDF 的早期版本。可使用版本迁移。")
                else:
                    from outline_outputs import verify_volumes
                    volumes = verify_volumes(files, doc, cancel)
                entries = import_books(files, len(doc), cancel, combined=True)
            else:
                if mode == "sample" and not selected:
                    from outline_evidence import lines
                    x, y, u, v = sample_rect
                    samples = [h for h in lines(doc[sample_page-1])
                               if x <= (h.rect[0]+h.rect[2])/2 <= u and y <= (h.rect[1]+h.rect[3])/2 <= v]
                    if len(samples) != 1:
                        raise ValueError("请仅框选一行带文字层的正文标题。")
                    styles.append(samples[0].style)
                rows, body, warnings = scan(doc, set(draft.toc_pages), cancel, progress, styles=styles)
                if mode == "sample":
                    if len({draft.entries[i].level for i in selected}) != len(selected):
                        raise ValueError("每级仅选一个标题作为样例。")
                    for i in sorted(selected, key=lambda n: draft.entries[n].level):
                        example = draft.entries[i]
                        matches = {r.style for r in rows if r.page == example.pdf_page and key(r.text) == key(example.title)}
                        if len(matches) != 1 or len(styles) >= 3 or next(iter(matches)) in styles:
                            raise ValueError("每级请选择一个样式不同、能在正文页唯一匹配的标题，最多三级。")
                        styles.extend(matches)
                if mode == "audit":
                    choices = audit(doc, draft, rows, protected, cancel, warnings, body=body, anchors=anchors)
                    entries = []
                elif mode == "transfer":
                    entries = import_books(files, len(doc), cancel)
                    source = Draft(path, len(doc), entries, [], None, "跨版本迁移", [])
                    for _, fixes in audit(doc, source, rows, cancel=cancel, body=body):
                        for fix in fixes:
                            e = entries[fix.index]
                            e.pdf_page, e.target_point = fix.page, fix.point
                else:
                    entries = discover(rows, body, math=mode=="math", styles=styles)
            _cancelled(cancel)
            if not entries and not choices and not warnings:
                return lambda: editor.status.set("没有找到可靠的新建议。扫描页可尝试本地 OCR。" if mode!="audit" else
                                                 "未发现有足够证据的定位调整。未匹配的标题仍需抽查。")
            return lambda: review(editor, mode, identity, baseline, draft, entries, choices, warnings, styles, volumes, anchors)
    editor.status.set("正在本机分析书签依据…")
    editor._run("outline_tool", work)


def review(editor, mode, identity, baseline, draft, entries, choices, warnings, styles, volumes=(), anchors=None):
    import json
    require_current(editor, identity, baseline)
    check = mode == "audit"
    index_only = mode == "math"
    title = "核对目标" if check else "数学索引" if index_only else "候选目录"
    hint = ("选择要修正的组。调整量相对现有目标，偏移为 PDF 页减印刷页。已确认和手改项受保护。" if check else
            "单独导出，不加入书签。" if index_only else
            "核对来源和顺序后可替换整份编辑草稿。原 PDF 不会改变。")
    window = ReviewWindow(editor.window, title, hint)
    tree = window.table((("text","标题 / 范围",390),("page","PDF 页",110),("info","依据",150)))
    details = {}
    if volumes:
        window.introduction.configure(text="按下列顺序合并。请核对各分册页段，文字抽查不能替代逐页核对。")
        for i, (name, first, last, checked) in enumerate(volumes):
            evidence = f"抽查 {checked} 页" if checked else "无文字，需核对"
            tree.insert("", "end", f"v{i}", values=(name, f"{first}–{last}", evidence))
            details[f"v{i}"] = f"{name} · 合订本第 {first}–{last} 页 · {evidence}"
    if check:
        tree.configure(selectmode="extended")
        for i, (delta, fixes) in enumerate(choices):
            first = fixes[0]
            e = draft.entries[first.index]
            reason = f"调整 {delta:+d} · {len(fixes)} 项" if delta else "补全" if delta is None else "页内落点"
            label = e.title if len(fixes) == 1 else f"第 {first.index+1}–{fixes[-1].index+1} 项 · {e.title}"
            tree.insert("", "end", str(i), values=(label, f"{e.pdf_page or '—'} → {first.page}", reason))
    for i, e in enumerate(entries):
        tree.insert("", "end", str(i), values=("    "*(e.level-1)+e.title, e.pdf_page or "待定位", f"{e.level} 级"))
        details[str(i)] = e.title
    for i, text in enumerate(warnings):
        tree.insert("", "end", f"w{i}", values=(text,"","提示"))
        details[f"w{i}"] = text
    def selected(_event=None):
        iid = tree.focus()
        if check and iid.isdigit():
            from outline_evidence import audit_detail
            window.set_detail(audit_detail(draft, choices[int(iid)][1], anchors or {}))
        else:
            window.set_detail(details.get(iid, ""))

    tree.bind("<<TreeviewSelect>>", selected)
    if check and choices:
        # Explain the first candidate without selecting anything for application.
        tree.focus("0")
        selected()
    window.status.set(f"{len(choices)} 组建议 · {len(warnings)} 条提示" if check else
                      f"{len(entries)} 项 · {sum(not e.pdf_page for e in entries)} 项待定位 · {len(warnings)} 条提示")
    def apply():
        require_current(editor, identity, baseline)
        if volumes and any(not checked for _, _, _, checked in volumes):
            if not messagebox.askokcancel("核对分册顺序", "部分分册缺少可比文字。已人工核对顺序和页段，继续载入草稿？",
                                          parent=window):
                return False
        if index_only:
            return save_md(editor, Draft(draft.pdf_path, draft.page_count, entries, [], None, title, []))
        if check:
            fixes = [f for iid in tree.selection() if iid.isdigit() for f in choices[int(iid)][1]]
            if not fixes:
                raise ValueError("请选中至少一组建议。")
            if any(editor._entry_token(editor.draft.entries[f.index]) in editor._manual_tokens
                   or editor.draft.entries[f.index].confirmed for f in fixes):
                raise ValueError("所选组包含已确认或手改项，请重新核对目标。")
            for fix in fixes:
                row = editor.draft.entries[fix.index]
                row.pdf_page, row.target_point = fix.page, fix.point
                row.note = f"依据{fix.reason}调整，待核对。"
                row.confirmed = False
                editor._manual_tokens.add(editor._entry_token(row))
            editor.draft.preserve_printed_pages = True
            editor._close_write_sheet()
            editor._discard_candidate_view()
            editor._refresh(fixes[0].index)
            editor.status.set(f"已调整 {len(fixes)} 项，可一次撤销。")
        else:
            if mode == "sample":
                db = editor.book_workspace.db
                with db:
                    db.execute("INSERT OR REPLACE INTO preferences VALUES('heading_styles',?)", (json.dumps(styles),))
            origin = {"transfer": "跨版本迁移", "combine": "合订本书签", "history": "备份书签",
                      "sample": "标题样例", "template": "上次样式"}.get(mode, "正文标题")
            result = Draft(draft.pdf_path, draft.page_count, entries, list(draft.toc_pages), None,
                           origin, ["请抽查层级和目标页。"], page_labels=deepcopy(draft.page_labels))
            editor._register_book()
            editor._install_document_draft(result)
    if entries or choices:
        label = "应用所选组" if check else "导出索引…" if index_only else "替换当前草稿" if baseline else "载入草稿"
        ttk.Button(window.footer, text=label, style="Accent.TButton", command=lambda: window.commit(apply)).pack(side="right")
    editor._review_windows["target_review"] = window
    return window.show()


def save_md(editor, draft):
    from outline_outputs import markdown
    path = filedialog.asksaveasfilename(parent=editor.window, defaultextension=".md", filetypes=[("Markdown", "*.md")])
    if not path:
        return False
    if Path(path).suffix.casefold() != ".md":
        raise ValueError("请选择新的 .md 文件。")
    with open(path, "x", encoding="utf8") as out:
        out.write(markdown(draft))
    editor.status.set("已导出 Markdown。链接指向本机文件，分享前请检查路径。")


def export(editor, links):
    path, identity, baseline = context(editor)
    if not baseline:
        raise ValueError("请先载入目录。")
    if not links:
        return save_md(editor, baseline)
    from toc_generation import to_toc
    to_toc(baseline, require_confirmation=editor.recognition_profile.require_confirmation)
    target = filedialog.asksaveasfilename(parent=editor.window, title="另存可点击目录副本", defaultextension=".pdf",
                                          filetypes=[("PDF", "*.pdf")])
    if not target or not messagebox.askokcancel("确认导出 PDF", f"仅向新副本添加目录链接，保留原书签。\n{target}", parent=editor.window):
        return
    require_current(editor, identity, baseline)
    from outline_outputs import export_links
    def save():
        message = export_links(baseline, target, editor.cancel)
        return lambda: editor.status.set(message)
    editor._run("outline_tool", save)


def check_chapter_order(rows, lines):
    # A moved title would otherwise inherit the destination of the row it replaced.
    if len(rows) != len(lines):
        raise ValueError("请保持行数，通过目录树增删或移动条目。")
    old = {entry.title.strip() for entry in rows}
    for entry, line in zip(rows, lines):
        title = line.strip()
        if title != entry.title.strip() and title in old:
            raise ValueError("检测到已有标题换行或重复。请在目录树中移动条目，以保留对应页码和落点。")


def chapter(editor):
    from outline_workflow import subtree_end
    _, identity, baseline = context(editor)
    first = editor._index()
    if baseline is None or first is None:
        raise ValueError("请先选中要整理的章。")
    stop = subtree_end(baseline.entries, first)
    rows = baseline.entries[first:stop]
    base = rows[0].level
    win = ReviewWindow(editor.window, "编辑章节", "每行保留一个标题，四个空格或一个 Tab 表示下一级。页码、来源和落点按原行保留。")
    field = tk.Text(win.body, wrap="none", undo=True, height=8, font="TkDefaultFont", padx=10, pady=8)
    field.pack(fill="both", expand=True)
    field.insert("1.0", "\n".join("    "*(e.level-base)+e.title for e in rows))
    def apply():
        require_current(editor, identity, baseline)
        lines = field.get("1.0","end-1c").expandtabs(4).splitlines()
        check_chapter_order(rows, lines)
        previous = base-1
        changes = []
        for i, (line, e) in enumerate(zip(lines, rows)):
            indent = len(line)-len(line.lstrip())
            level = base + indent//4
            if (not line.strip() or indent%4 or level > min(previous+1,20) or (i and level == base)
                    or "\x00" in line):
                raise ValueError(f"请检查第 {i+1} 行标题和缩进。")
            if level != e.level or line.strip() != e.title:
                changes.append((first+i, level, line.strip()))
            previous = level
        if not changes:
            return
        if not messagebox.askokcancel("修改章节", f"将调整 {len(changes)} 个标题或层级，落点按行保留。", parent=win):
            return False
        for i, level, text in changes:
            e = editor.draft.entries[i]
            e.title, e.level, e.confirmed = text, level, False
            editor._manual_tokens.add(editor._entry_token(e))
        editor._close_write_sheet()
        editor._discard_candidate_view()
        editor._refresh(first)
    ttk.Button(win.footer, text="应用到草稿", style="Accent.TButton", command=lambda: win.commit(apply)).pack(side="right")
    editor._review_windows["chapter_text"] = win
    win.show()


def search_books(editor, duplicates=False):
    from tkinter.simpledialog import askstring
    from bookmarks_core import BookmarkError, _sha256
    from toc_generation import load_draft
    query = "" if duplicates else askstring("跨书查找", "输入章节名称或编号", parent=editor.window)
    if not duplicates and (not query or not query.strip()):
        return
    if not editor._apply_auto(report=True):
        return
    books = list(editor.book_workspace.db.execute("SELECT id,pdf,toc FROM books ORDER BY id"))
    book_ids = {book["pdf"]: str(book["id"]) for book in books}
    store, cancel = editor.store, editor.cancel
    current = deepcopy(editor.draft)
    def work():
        import pymupdf
        found, skipped, hashes = [], 0, {}
        for book in books:
            _cancelled(cancel)
            path = Path(book["pdf"])
            try:
                if duplicates:
                    digest = _sha256(path)
                    if digest in hashes:
                        found.append((str(path), str(hashes[digest]), "相同"))
                    else:
                        hashes[digest] = path
                    continue
                toc = Path(book["toc"]) if book["toc"] else path.with_suffix(".toc.json")
                if current and current.pdf_path == path:
                    rows = [(e.title, e.pdf_page) for e in current.entries]
                elif store and store.exists(path):
                    rows = [(e["title"], e["pdf_page"]) for e in store.load(path)["draft"]["entries"]]
                elif toc.is_file():
                    rows = [(e.title, e.pdf_page) for e in load_draft(path, toc).entries]
                else:
                    with pymupdf.open(path) as doc:
                        rows = [(t, p) for _, t, p in doc.get_toc()]
                for title, page in rows:
                    if query.strip().casefold() in title.casefold():
                        found.append((str(path),title,page or "待定位"))
                        if len(found) >= 500:
                            break
                if len(found) >= 500:
                    break
            except (OSError, ValueError, RuntimeError, BookmarkError):
                skipped += 1
        def present():
            window = ReviewWindow(editor.window, "内容重复" if duplicates else "章节结果",
                                  f"显示 {len(found)} 项，跳过 {skipped} 本不可用书籍。最多展示 500 个章节。")
            tree = window.table((("book","书名",280),("match","与之相同的文件" if duplicates else "章节",340),("page","状态" if duplicates else "PDF 页",80)))
            for i,(path,title,page) in enumerate(found):
                tree.insert("", "end", str(i), values=(Path(path).stem,title,page))
            def display(_event):
                if tree.selection():
                    path,title,page = found[int(tree.selection()[0])]
                    window.set_detail(f"{path}\n{title}  ·  {page}")
            tree.bind("<<TreeviewSelect>>", display)
            def locate():
                if not tree.selection() or editor.busy or editor.closed:
                    return False
                path, title, page = found[int(tree.selection()[0])]
                shelf = editor.book_workspace
                iid = book_ids[path]
                if not editor.draft or editor.draft.pdf_path != Path(path):
                    shelf.show()
                    shelf.refresh()
                    if iid not in shelf.rows or Path(shelf.rows[iid]["pdf"]) != Path(path):
                        raise ValueError("书单已变化，请重新搜索。")
                    if iid not in shelf.tree.get_children():
                        shelf._close_search(return_focus=False)
                    shelf.tree.selection_set(iid)
                    shelf.tree.focus(iid)
                    shelf.tree.see(iid)
                    shelf.open_book()
                    if editor.closed or editor.pdf.get() != path:
                        return False

                def select_result(remaining):
                    if editor.closed or editor.pdf.get() != path:
                        return
                    if editor.busy or not editor.draft:
                        if remaining:
                            editor.window.after(100, select_result, remaining-1)
                        else:
                            editor.status.set(f"尚未载入目录。载入后按 Ctrl+F 查找「{title}」。")
                        return
                    hits = [i for i,e in enumerate(editor.draft.entries)
                            if e.title == title and (e.pdf_page or "待定位") == page]
                    if len(hits) == 1:
                        editor._locate_issue(hits[0])
                    else:
                        editor.status.set("当前目录没有唯一匹配项，请按标题查找。")
                select_result(50)

            if found and not duplicates:
                tree.bind("<Double-1>", lambda _: window.commit(locate))
                tree.bind("<Return>", lambda _: window.commit(locate))
                ttk.Button(window.footer, text="打开章节", command=lambda: window.commit(locate)).pack(side="right")
            editor._review_windows["catalog_hits"] = window
            window.show()
        return present
    editor.status.set("本机搜索书单…")
    editor._run("outline_tool", work)
