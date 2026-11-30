"""On-demand editors for a chapter paste, page calibration and reader page labels."""
import tkinter as tk
from tkinter import ttk

from review_dialogs import ReviewWindow
from outline_workflow import insertion_range, parse_outline


def paste_chapter(parent, draft, index, apply):
    choices = ["追加到目录末尾"]
    if index is not None:
        choices = ["追加为所选项的子项", "替换所选项及子项"] + choices
    window = ReviewWindow(parent, "粘贴目录文本", "每行一个标题。用点线、Tab 或至少两个空格隔开末尾页码。可用缩进或章节号表示层级。")
    mode = tk.StringVar(window, choices[0])
    ttk.Combobox(window.body, textvariable=mode, values=choices, state="readonly").pack(anchor="w", pady=(0, 6))
    source = tk.Text(window.body, height=7, wrap="none", undo=True)
    source.pack(fill="both", expand=True)
    tree = window.table((("title", "目录预览", 380), ("level", "层级", 60), ("printed", "印刷页", 75), ("page", "PDF 页", 75)))
    pending = None

    def preview():
        nonlocal pending
        try:
            text = source.get("1.0", "end-1c")
            start, stop, base = insertion_range(draft, index, mode.get())
            rows = parse_outline(text, draft.mapping, draft.page_count)
            for row in rows:
                row.level += base - 1
                if row.level > 20:
                    raise ValueError("嵌套层级超过 20，请调整缩进。")
            tree.delete(*tree.get_children())
            for row in rows[:80]:
                tree.insert("", "end", values=("    "*(row.level-base)+row.title, row.level, row.printed_page or "—", row.pdf_page or "待校准"))
            window.status.set(f"新增 {len(rows)} 项，替换 {stop-start} 项。预览前 {min(len(rows), 80)} 项。")
            where = draft.entries[index].title if index is not None else "目录末尾"
            window.set_detail(f"位置：{where}。应用后可一次撤销，新增项逐条核对后才能导出。")
            pending = text, mode.get(), start, stop, rows
        except ValueError as error:
            pending = None
            window.error(error)

    def commit():
        if not pending or source.get("1.0", "end-1c") != pending[0] or mode.get() != pending[1]:
            raise ValueError("请先预览当前文本和插入位置。")
        apply(*pending[2:])

    ttk.Button(window.footer, text="预览变更", command=preview).pack(side="left")
    ttk.Button(window.footer, text="应用到草稿", command=lambda: window.commit(commit), style="Accent.TButton").pack(side="right", padx=6)
    window.show()
    window.grab_set()
    source.focus_set()
    return window


def review_calibration(parent, changes, evidence, apply):
    window = ReviewWindow(parent, "按当前目标页校准", "当前预览页作为所选条目的目标页。单选校准到本章末，多选只校准所选的连续范围。")
    tree = window.table((("title", "条目", 340), ("before", "原 PDF 页", 80),
                         ("after", "新 PDF 页", 80), ("sample", "抽查", 150)))
    for row in changes[:100]:
        tree.insert("", "end", values=(row.title, row.before or "—", row.after, evidence.get(row.index, "未抽查")))
    conflict = any(v == "页脚冲突" for v in evidence.values())
    window.set_detail("已确认及手工修订的条目保留原页。扫描页可能没有可供比对的文字。校准后仍需人工核对。")
    window.status.set(f"将更新 {len(changes)} 项，预览前 {min(100,len(changes))} 项，抽查 {len(evidence)} 项。"
                      + (" 抽查发现页码冲突，请缩小范围后重试。" if conflict else ""))
    button = ttk.Button(window.footer, text="应用校准", command=lambda: window.commit(apply), style="Accent.TButton")
    button.pack(side="right", padx=6)
    if conflict or not changes:
        button.state(["disabled"])
    window.show()
    window.grab_set()
    return window


def edit_page_labels(parent, draft, apply):
    from bookmark_destinations import label_rules
    window = ReviewWindow(parent, "阅读器页标", "设置阅读器页码框中的 i、ii、… 和 1、2、…；实际 PDF 页序和书签映射独立。")
    fields = {}
    current = draft.page_labels or {}
    for key, label in (("front", "前言第 i 页所在 PDF 页（可留空）"), ("body", "正文第 1 页所在 PDF 页")):
        row = ttk.Frame(window.body)
        row.pack(fill="x", pady=6)
        ttk.Label(row, text=label).pack(side="left")
        fields[key] = tk.StringVar(window, str(current.get(key, "")))
        ttk.Entry(row, textvariable=fields[key], width=8).pack(side="left", padx=10)
    window.status.set("随目录 JSON 保存。执行书签写入时，将替换该 PDF 原有的阅读器页标。")
    def commit():
        try:
            spec = {k:int(v.get().strip()) for k,v in fields.items() if v.get().strip()}
        except ValueError:
            raise ValueError("页标起点须为 PDF 实际页的正整数。") from None
        label_rules(spec, draft.page_count)
        apply(spec)
    ttk.Button(window.footer, text="使用这些页标", command=lambda: window.commit(commit), style="Accent.TButton").pack(side="right", padx=6)
    ttk.Button(window.footer, text="保留 PDF 自身页标", command=lambda: window.commit(apply, None)).pack(side="left")
    window.show()
    window.grab_set()
    return window
