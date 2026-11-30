"""Non-modal, persistent book list and bounded background recognition."""
from collections import deque
import json
import multiprocessing
from pathlib import Path
import tkinter as tk
from tkinter import filedialog, messagebox, simpledialog, ttk
from uuid import uuid4

from book_workspace import LOCAL, REVIEW, VISION, connect, initialize, worker
from editor_session import restore_state
from session_cache import pdf_identity


class BookWorkspace:
    def __init__(self, editor, path):
        self.editor, self.path = editor, path
        initialize(path)
        self.db = connect(path)
        self.ctx = multiprocessing.get_context("spawn")
        self.pending, self.running = deque(), {}
        self.timer = None
        win = self.window = tk.Toplevel(editor.window)
        win.title("书籍工作区")
        win.protocol("WM_DELETE_WINDOW", win.withdraw)
        frame = ttk.Frame(win, padding=12)
        frame.pack(fill="both", expand=True)
        bar = ttk.Frame(frame)
        bar.pack(fill="x")
        for caption, fn in [("添加书籍…", self.add), ("任务设置…", self.configure),
                            ("开始所选", self.start), ("打开校对", self.open_book)]:
            ttk.Button(bar, text=caption, command=fn).pack(side="left", padx=2)
        button = ttk.Menubutton(bar, text="列表操作")
        menu = tk.Menu(button, tearoff=False)
        for label, action in [("全选", self.select_all), ("取消所选任务", self.cancel_selected),
                              ("移除所选", self.remove), ("清空列表", lambda: self.remove(True))]:
            menu.add_command(label=label, command=action)
        button.configure(menu=menu)
        button.pack(side="right")
        self.tree = ttk.Treeview(frame, columns=("name", "mode", "range", "status"), show="headings")
        for col, label, width in [("name","书籍",250),("mode","任务",110),("range","目录 PDF 页",100),("status","进度",220)]:
            self.tree.heading(col, text=label)
            self.tree.column(col, width=width)
        scroll = ttk.Scrollbar(frame, command=self.tree.yview)
        self.tree.configure(yscrollcommand=scroll.set)
        scroll.pack(side="right", fill="y")
        self.tree.pack(fill="both", expand=True, pady=8)
        self.tree.bind("<Control-a>", lambda e: self.select_all())
        self.tree.bind("<Delete>", lambda e: self.remove())
        self.tree.bind("<Double-1>", lambda e: self.open_book())
        self.refresh()
        prior = self.db.execute("SELECT value FROM preferences WHERE name='selection'").fetchone()
        if prior and self.tree.exists(prior[0]):
            self.tree.selection_set(prior[0])
            self.tree.see(prior[0])
        self.tree.bind("<<TreeviewSelect>>", self.remember_selection)

    def remember_selection(self, event):
        selected = self.tree.selection()
        if selected:
            with self.db:
                self.db.execute("INSERT OR REPLACE INTO preferences VALUES('selection',?)", (selected[0],))

    def select_all(self):
        self.tree.selection_set(self.tree.get_children())
        return "break"

    def refresh(self):
        for r in self.db.execute("SELECT id,pdf,mode,first,last,status FROM books ORDER BY id"):
            iid = str(r["id"])
            values = (Path(r["pdf"]).name, r["mode"], f"{r['first']}–{r['last']}" if r["first"] else "自动", r["status"])
            if self.tree.exists(iid):
                self.tree.item(iid, values=values)
            else:
                self.tree.insert("", "end", iid=iid, values=values)

    def add(self):
        paths = filedialog.askopenfilenames(parent=self.window, filetypes=[("PDF", "*.pdf")])
        with self.db:
            for p in paths:
                pdf = Path(p).resolve()
                self.db.execute("INSERT OR IGNORE INTO books(pdf,mode,layout,toc,status) VALUES(?,?,?,?,?)",
                                (str(pdf), LOCAL, self.editor.recognition_profile.layout,
                                 str(pdf.with_suffix(".toc.json")), "待处理"))
        self.refresh()

    def selected(self):
        return [dict(row) for iid in self.tree.selection() if (row := self.db.execute(
            "SELECT id,pdf,mode,first,last,layout,toc,status FROM books WHERE id=?", (iid,)).fetchone())]

    def active(self, book_id):
        return book_id in self.running or any(b["id"] == book_id for b, _, _ in self.pending)

    def configure(self):
        books = self.selected()
        if not books or any(self.active(b["id"]) for b in books):
            return messagebox.showinfo("任务设置","请选择待设置且空闲的书籍。", parent=self.window)
        win = tk.Toplevel(self.window)
        win.title(f"设置所选 {len(books)} 本书")
        win.transient(self.window)
        win.grab_set()
        book = books[0]
        mode = tk.StringVar(win, book["mode"])
        layout = tk.StringVar(win, {"auto":"自动","single":"单栏","double":"双栏"}[book["layout"]])
        first, last = (tk.StringVar(win, str(book[k] or "")) for k in ("first","last"))
        toc = tk.StringVar(win, book["toc"])
        for i,(title,var,values) in enumerate([("任务",mode,(LOCAL,VISION,REVIEW)),("目录栏数",layout,("自动","单栏","双栏")),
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
                                    (mode.get(),a,b,{"自动":"auto","单栏":"single","双栏":"double"}[layout.get()],
                                     toc.get() if len(books)==1 else item["toc"],item["id"]))
            win.destroy()
            self.refresh()
        ttk.Button(win,text="应用到所选书籍",command=save).grid(row=5,columnspan=2,pady=8)

    def start(self):
        self.window.deiconify()
        books = [b for b in self.selected() if not self.active(b["id"])]
        if not books:
            return
        ai = [b for b in books if b["mode"] != LOCAL]
        credentials = ()
        if ai:
            if any(not b["first"] or not b["last"] for b in ai):
                return messagebox.showinfo("AI 目录页","请先在任务设置中指定每本书要发送的 PDF 页。",parent=self.window)
            if not self.editor._ensure_vision(self.start):
                self.window.withdraw()
                return
            credentials = self.editor.recognition_profile.credentials()
            lines = [f"{b['pdf']}  ·  第 {b['first']}–{b['last']} 页" for b in ai]
            if not messagebox.askyesno("发送所选目录页", f"服务：{credentials[0]}\n模型：{credentials[1]}\n"
                    + "\n".join(lines) + "\n\n这些页将以图片发送，可能产生 API 费用。继续？", parent=self.window):
                return
        with self.db:
            for b in books:
                token = uuid4().hex
                self.db.execute("UPDATE books SET token=?,status='排队中' WHERE id=?",(token,b["id"]))
                self.pending.append((b,token,credentials if b["mode"]!=LOCAL else ()))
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
        self.refresh()
        if self.pending or self.running:
            self.timer=self.window.after(400,self.tick)

    def cancel_ids(self, ids):
        self.pending=deque(item for item in self.pending if item[0]["id"] not in ids)
        with self.db:
            for i in ids:
                self.db.execute("UPDATE books SET token=NULL,status='已取消' WHERE id=?",(i,))

    def cancel_selected(self):
        self.cancel_ids([b["id"] for b in self.selected() if self.active(b["id"])])
        self.refresh()

    def remove(self, all_books=False):
        ids=[int(i) for i in (self.tree.get_children() if all_books else self.tree.selection())]
        if not ids or not messagebox.askyesno("清空列表" if all_books else "移除所选",
                f"移除 {len(ids)} 本书及其工作区识别结果？对应任务将取消。原 PDF、目录 JSON 和编辑器暂存草稿保留。",parent=self.window):
            return
        self.cancel_ids(ids)
        with self.db:
            self.db.executemany("DELETE FROM books WHERE id=?", [(i,) for i in ids])
        self.tree.delete(*map(str,ids))

    def open_book(self):
        books=self.selected()
        if len(books)!=1:
            return
        b=books[0]
        e=self.editor
        if e.busy or e.task_guard and e.task_guard():
            return messagebox.showinfo("打开校对","当前文件操作结束后即可载入。",parent=self.window)
        try:
            row=self.db.execute("SELECT result FROM books WHERE id=?",(b["id"],)).fetchone()
            result=json.loads(row[0]) if row and row[0] else None
            pdf=Path(b["pdf"])
            if not pdf.is_file():
                raise ValueError("PDF 已移动，请重新添加。")
            if result and (list(pdf_identity(pdf))!=result["identity"] or result["toc_identity"] and
                           list(pdf_identity(result["toc"]))!=result["toc_identity"]):
                raise ValueError("源文件已变化，请重新识别。")
            same=e.draft is not None and e.draft.pdf_path==pdf
            if e.draft is not None and (not e._apply_auto(report=True) or not e.save_draft()):
                return
            resume=e.store is not None and e.store.exists(pdf)
            if resume and result:
                answer=messagebox.askyesnocancel("打开校对","是：继续上次校对。\n否：载入工作区识别结果作为当前草稿。",parent=self.window)
                if answer is None:
                    return
                resume=answer
            if not (same and resume):
                if not e._set_pdf(pdf):
                    return
                if resume:
                    if not e.restore_draft():
                        return
                elif result:
                    e._restore_model(result["draft"])
                    draft = e.draft
                    e._loaded_json=Path(result["toc"]) if result["toc"] else None
                    if draft.source_titles:
                        e._numbering_sources={id(entry):[entry,src,entry.title,entry.level] for entry,src in zip(e.draft.entries,draft.source_titles)}
                        e._change_section_titles()
                    e.history.reset(e._history_state())
                    e._fold_loaded_source()
                    e._refresh()
                    e._update_save_location()
                    e._schedule_draft()
                elif Path(b["toc"]).is_file():
                    e.json.set(b["toc"])
                    e.import_json()
            if not resume:
                from recognition_settings import LAYOUTS, label_for
                e.column_mode.set(label_for(LAYOUTS, b["layout"]))
                e.start.set(str(b["first"] or ""))
                e.end.set(str(b["last"] or ""))
            if e.embedded:
                host = e.window.master
                if isinstance(host.master, ttk.Notebook):
                    host.master.select(host)
            self.window.withdraw()
            if result and result["pages"]:
                parts=result["pages"]
                available={s["draft"]["toc_pages"][0]:s for s in parts}
                page=next(iter(available)) if len(parts)==1 else simpledialog.askinteger("AI 复核",
                        f"选择要对照的目录 PDF 页（{min(available)}–{max(available)}）",parent=e.window)
                if page in available:
                    part,_,_=restore_state(available[page])
                    e._show_recognition_candidates(part,page,(0,0,1,1),pdf_identity(pdf))
        except (ValueError,OSError,RuntimeError) as error:
            messagebox.showerror("打开校对",str(error),parent=self.window)

    def close(self):
        self.cancel_ids(list(self.running)+[b["id"] for b,_,_ in self.pending])
        if self.timer is not None:
            self.window.after_cancel(self.timer)
        self.db.close()
        self.window.destroy()
