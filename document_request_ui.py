"""Page selection and explicit send confirmation for one book's AI task."""

import re
import threading
import tkinter as tk
from tkinter import ttk

from bookmarks_core import BookmarkError
from review_dialogs import ReviewWindow


def format_pages(pages):
    runs = []
    first = last = None
    for page in sorted(set(pages)):
        if last is not None and page != last + 1:
            runs.append(str(first) if first == last else f"{first}–{last}")
            first = None
        if first is None:
            first = page
        last = page
    if first is not None:
        runs.append(str(first) if first == last else f"{first}–{last}")
    return ", ".join(runs)


def parse_pages(value, page_count):
    if not value.strip():
        raise ValueError("请输入目录所在的 PDF 实际页码。")
    pages = set()
    for group in re.split(r"[,，、]", value.strip()):
        match = re.fullmatch(r"\s*(\d+)\s*(?:[-–—至]\s*(\d+)\s*)?", group)
        if not match:
            raise ValueError("请用逗号分开页码，连续页可写成 3–6。")
        first = int(match[1])
        last = int(match[2] or first)
        if not 1 <= first <= last <= page_count:
            raise ValueError(f"页码须在 1 至 {page_count} 之间，起页须小于或等于止页。")
        pages.update(range(first, last + 1))
    return sorted(pages)


def show_document_request(parent, pdf, page_count, initial_pages, base, model, review, on_send, completed,
                          *, scopes=None, start_scope="", scope_note="", find_pages=None):
    title = "AI 校对当前目录" if review else "AI 从 PDF 生成目录"
    window = ReviewWindow(parent, title, "请核对要发送的目录页。每页发送一张完整页图，服务商可能按请求计费。")
    window.geometry("660x420")
    window.minsize(480, 350)
    form = window.body
    form.columnconfigure(1, weight=1)
    def wrap(event):
        width = max(120, event.width)
        if str(event.widget.cget("wraplength")) != str(width):
            event.widget.configure(wraplength=width)
    for row, (label, value) in enumerate((("书籍", f"{pdf.name}（共 {page_count} 页）"),
                                         ("视觉服务", f"{model}　·　{base}"))):
        ttk.Label(form, text=label).grid(row=row, column=0, sticky="nw", pady=3, padx=(0, 12))
        field = ttk.Label(form, text=value, justify="left", wraplength=450)
        field.grid(row=row, column=1, sticky="ew", pady=3)
        field.bind("<Configure>", wrap)
    ttk.Label(form, text="目录 PDF 页").grid(row=3, column=0, sticky="w", pady=(10, 3))
    scopes = {name: format_pages(pages) for name, pages in (scopes or {}).items()}
    page_text = tk.StringVar(window, scopes.get(start_scope, initial_pages))
    scope_text = tk.StringVar(window)
    if len(scopes) > 1 or (scopes and not initial_pages):
        ttk.Label(form, text="本次校对").grid(row=2, column=0, sticky="w", pady=3)
        scope = ttk.Combobox(form, textvariable=scope_text, values=tuple(scopes), state="readonly", width=18)
        scope.grid(row=2, column=1, sticky="w", pady=3)
        scope.bind("<<ComboboxSelected>>", lambda _event: page_text.set(scopes[scope_text.get()]))
        scope_text.set(start_scope or next((name for name, value in scopes.items() if value == initial_pages), "自定页码"))
    entry = ttk.Entry(form, textvariable=page_text)
    entry.grid(row=3, column=1, sticky="ew", pady=(10, 3))
    hint = ttk.Label(form, text=scope_note or "可改为其他目录页，例如 3–6, 9。", style="Muted.TLabel",
                     wraplength=420, justify="left")
    hint.grid(row=4, column=1, sticky="ew", pady=3)
    hint.bind("<Configure>", wrap)
    disclosure = ("校对会发送相关目录行的标题、层级、印刷页、目标页、来源页和本机发现的疑点。"
                  "短目录若没有来源页，可能发送全部条目。") if review else ""
    detail = ttk.Label(form, text=disclosure + "逐页识别可附带前页章节标题。正文定位在本机完成。",
                       wraplength=580, justify="left", style="Muted.TLabel")
    detail.grid(row=5, column=0, columnspan=2, sticky="ew", pady=(10, 0))
    detail.bind("<Configure>", wrap)
    restart = tk.BooleanVar(window, False)
    repeat = ttk.Checkbutton(form, text="重新识别已完成页", variable=restart)
    repeat.grid(row=6, column=1, sticky="w", pady=(6, 0))
    confirmed_count = 0
    def submit():
        return on_send(parse_pages(page_text.get(), page_count), confirmed_count, restart.get())
    send = ttk.Button(window.footer, text="确认发送", style="Accent.TButton", command=lambda: window.commit(submit))
    send.pack(side="right", padx=8)
    def update(*_):
        nonlocal confirmed_count
        try:
            pages = parse_pages(page_text.get(), page_count)
            confirmed_count = completed(pages)
        except ValueError as error:
            send.state(["disabled"])
            repeat.grid_remove()
            window.status.set(str(error))
            return
        if confirmed_count:
            repeat.grid()
        else:
            repeat.grid_remove()
        saved = 0 if restart.get() else confirmed_count
        remaining = pages[saved:]
        detail = f"沿用已完成的第 {format_pages(pages[:saved])} 页。" if saved else ""
        detail += (f"发送第 {format_pages(remaining)} 页，共 {len(remaining)} 页。" if remaining
                   else "全部目录页已保存，本次仅在本机整理结果。")
        window.status_label.configure(style="Muted.TLabel")
        window.status.set(detail)
        send.configure(text="确认发送" if remaining else "使用已完成页")
        send.state(["!disabled"])
    def edited(*_):
        if lookup is not None:
            stopped.set()
        value = page_text.get().strip()
        if scopes.get(scope_text.get()) != value:
            scope_text.set(next((name for name, pages in scopes.items() if pages == value), "自定页码"))
        update()
    lookup = None
    window.watch(page_text, "write", edited)
    window.watch(restart, "write", update)
    update()
    if find_pages is not None and not page_text.get():
        stopped = threading.Event()
        lookup = find_pages(stopped)
        hint.configure(text="正在本机查找目录页，也可以直接填写页码。")
        timer = None
        def finish_lookup():
            nonlocal timer
            timer = None
            if stopped.is_set():
                hint.configure(text="按填写的实际 PDF 页码发送。")
                return
            if not lookup.done():
                timer = window.after(100, finish_lookup)
                return
            try:
                found = lookup.result()
            except (BookmarkError, ValueError, RuntimeError, OSError):
                found = []
            if found:
                page_text.set(format_pages(found))
                hint.configure(text="已从本机文字层找到可能的目录页，请核对范围。")
            else:
                hint.configure(text="文字层未能定位目录。请填写目录原页，扫描书也可先用本地 OCR。")
        def close_lookup(event):
            if event.widget is window:
                stopped.set()
                lookup.cancel()
                if timer is not None:
                    window.after_cancel(timer)
        window.bind("<Destroy>", close_lookup, add="+")
        timer = window.after(50, finish_lookup)
    window.show()
    entry.focus_set()
    return window
