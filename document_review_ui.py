"""Present a whole-directory AI result and save the user's chosen form of JSON."""
from dataclasses import replace
import json
import os
from pathlib import Path
from tempfile import NamedTemporaryFile
import tkinter as tk
from tkinter import filedialog, messagebox, ttk

from bookmarks_core import BookmarkError
from book_workspace import REVIEW
from editor_session import restore_state, snapshot_state
from recognition_settings import NUMBERING
from session_cache import pdf_identity
from toc_generation import save_toc, section_titles, to_toc


DRAFT_SUFFIX = ".ai-draft.json"
DRAFT_FORMAT = "pdf-bookmarks-ai-draft"


def _check_pdf(draft, identity):
    if pdf_identity(draft.pdf_path) != tuple(identity):
        raise BookmarkError("原 PDF 已变化，请重新生成目录。")


def save_candidate(draft, identity, path):
    path = Path(path)
    _check_pdf(draft, identity)
    if not path.name.casefold().endswith(DRAFT_SUFFIX) or path.is_symlink():
        raise BookmarkError("请以 .ai-draft.json 保存待校对目录。")
    if path.exists():
        try:
            existing = json.loads(path.read_text(encoding="utf-8-sig"))
        except (ValueError, UnicodeError):
            existing = None
        if not isinstance(existing, dict) or existing.get("format") != DRAFT_FORMAT or existing.get("identity") != list(identity):
            raise BookmarkError("所选位置已有其他文件，请换一个草稿文件名。")
    data = {"format": DRAFT_FORMAT, "identity": list(identity), "state": snapshot_state(draft)}
    temp = None
    try:
        with NamedTemporaryFile("w", encoding="utf-8", dir=path.parent, delete=False) as stream:
            temp = Path(stream.name)
            json.dump(data, stream, ensure_ascii=False, indent=2)
            stream.write("\n")
            stream.flush()
            os.fsync(stream.fileno())
        os.replace(temp, path)
    finally:
        if temp is not None:
            temp.unlink(missing_ok=True)


def load_candidate(pdf, path):
    try:
        data = json.loads(Path(path).read_text(encoding="utf-8-sig"))
        if isinstance(data, dict) and "bookmarks" in data and "version" in data and "format" not in data:
            return None  # An older, ordinary outline can have any .json filename.
        if (not isinstance(data, dict) or data.get("format") != DRAFT_FORMAT
                or data.get("identity") != list(pdf_identity(pdf))):
            raise ValueError("文件不是这份 PDF 对应的 AI 草稿。")
        draft, _, _ = restore_state(data["state"])
        if draft.pdf_path.resolve() != Path(pdf).resolve():
            raise ValueError("草稿内的 PDF 路径与当前书籍不符。")
        import pymupdf
        with pymupdf.open(pdf) as doc:
            if doc.page_count != draft.page_count:
                raise ValueError("草稿页数与当前 PDF 不符。")
        for entry in draft.entries:
            entry.confirmed = False
        return draft
    except (TypeError, KeyError, ValueError) as error:
        raise BookmarkError(f"无法载入待校对 JSON：{error}") from None


def _export_copy(draft, *, require_confirmation=False):
    output = replace(draft, preserve_printed_pages=True)
    to_toc(output, require_confirmation=require_confirmation)
    return output


def offer_document_result(editor, result, mode):
    identity = tuple(result["identity"])
    if pdf_identity(editor._pdf_path()) != identity:
        raise BookmarkError("当前书籍已变化，请回到原书重新识别。")
    if mode == REVIEW:
        parts = [restore_state(part)[0] for part in result["pages"]]
        editor._show_document_candidates(parts, document=identity, partial=result.get("partial_review", False))
        return

    draft, _, _ = restore_state(result["draft"])
    for row, title in zip(draft.entries, section_titles(draft, NUMBERING[editor.section_style.get()])):
        row.title = title
    book_id = editor._book_id
    before = snapshot_state(editor.draft) if editor.draft is not None else None
    # Require a separate filename when starting from an imported or adjacent official JSON.
    sources = {draft.pdf_path.with_suffix(".toc.json").resolve()}
    if editor._loaded_json:
        sources.add(Path(editor._loaded_json).resolve())
    window = tk.Toplevel(editor.window)
    window.title("AI 生成目录")
    window.transient(editor.window.winfo_toplevel())
    window.geometry("740x480")
    frame = ttk.Frame(window, padding=12)
    frame.pack(fill="both", expand=True)
    frame.columnconfigure(0, weight=1)
    frame.rowconfigure(1, weight=1)
    unresolved = sum(row.pdf_page is None for row in draft.entries)
    summary = f"{draft.pdf_path.name}　·　{len(draft.entries)} 项　·　{unresolved} 项待定位"
    ttk.Label(frame, text=summary, style="Section.TLabel", wraplength=680).grid(row=0, sticky="w", pady=(0, 7))
    tree = ttk.Treeview(frame, columns=("title", "level", "printed", "target"), show="headings")
    for key, label, width in (("title","目录标题",370), ("level","层级",48), ("printed","印刷页",72), ("target","PDF 页",72)):
        tree.heading(key, text=label, anchor="w")
        tree.column(key, width=width, minwidth=42, stretch=key == "title")
    tree.grid(row=1, column=0, sticky="nsew")
    scroll = ttk.Scrollbar(frame, command=tree.yview)
    scroll.grid(row=1, column=1, sticky="ns")
    tree.configure(yscrollcommand=scroll.set)
    for row in draft.entries:
        title = "　" * min(max(0, row.level - 1), 8) + row.title
        tree.insert("", "end", values=(title, row.level, row.printed_page or "—", row.pdf_page or "待定位"))
    try:
        output = _export_copy(draft)
        reason = ""
    except (BookmarkError, ValueError) as error:
        output, reason = None, str(error)
    unreviewed = any(not row.confirmed for row in draft.entries)
    def export_problem():
        if reason:
            return reason
        if unreviewed and editor.recognition_profile.require_confirmation:
            return "已启用逐项确认，请先载入校对。"
        return ""

    status = tk.StringVar(window, value=export_problem() or "可另存这份目录，也可载入工作台编辑。")
    ttk.Label(frame, textvariable=status, style="Muted.TLabel", wraplength=670).grid(row=2, sticky="w", pady=8)
    buttons = ttk.Frame(frame)
    buttons.grid(row=3, sticky="ew")

    def save(formal):
        try:
            _check_pdf(draft, identity)
            if formal and export_problem():
                status.set(export_problem())
                return
            suffix = ".ai.toc.json" if formal else DRAFT_SUFFIX
            name = filedialog.asksaveasfilename(parent=window, title="另存目录 JSON" if formal else "另存待校对 JSON",
                initialdir=str(draft.pdf_path.parent), initialfile=draft.pdf_path.stem + suffix,
                defaultextension=".json" if formal else DRAFT_SUFFIX, filetypes=[("JSON 目录", "*.json")])
            if not name:
                return
            path = Path(name)
            if path.resolve() in sources or (formal and path.name.casefold().endswith(DRAFT_SUFFIX)):
                raise BookmarkError("请选用新的目录文件名，以保留原目录和草稿。")
            strict = editor.recognition_profile.require_confirmation
            def write():
                if formal:
                    _check_pdf(draft, identity)
                    save_toc(output, path, require_confirmation=strict, expected_revision=identity[1:])
                else:
                    save_candidate(draft, identity, path)

            job = editor.executor.submit(write)
            for button in buttons.winfo_children():
                button.state(["disabled"])
            status.set("正在核验并保存目录…")
            def finish():
                if not job.done():
                    window.after(100, finish)
                    return
                for button in buttons.winfo_children():
                    button.state(["!disabled"])
                if export_problem():
                    formal_button.state(["disabled"])
                try:
                    job.result()
                    if formal and not editor.closed:
                        editor.book_workspace.saved_catalog(draft.pdf_path, path, book_id)
                    status.set(f"已保存到 {path}")
                except (BookmarkError, OSError, RuntimeError, ValueError) as error:
                    status.set(f"保存失败：{error}")
            window.after(100, finish)
        except (BookmarkError, OSError, RuntimeError, ValueError) as error:
            messagebox.showerror("保存目录", str(error), parent=window)

    def load_editor():
        try:
            if editor.closed or editor.busy or not editor._apply_auto(report=True):
                return
            if pdf_identity(editor._pdf_path()) != identity:
                raise BookmarkError("当前校对的书籍已变化。可以另存此结果再载入。")
            now = snapshot_state(editor.draft) if editor.draft is not None else None
            if now != before:
                raise BookmarkError("生成后当前草稿已有修改。请另存这份结果，保留本轮编辑。")
            if before and not messagebox.askyesno("载入 AI 目录", "用这份结果替换当前编辑视图？可在工作台撤销。", parent=window):
                return
            editor._install_document_draft(draft)
            window.destroy()
        except (BookmarkError, OSError, ValueError) as error:
            messagebox.showerror("载入校对", str(error), parent=window)

    ttk.Button(buttons, text="另存待校对 JSON…", command=lambda: save(False)).pack(side="left")
    load_button = ttk.Button(buttons, text="载入校对", command=load_editor)
    load_button.pack(side="right")
    formal_button = ttk.Button(buttons, text="另存目录 JSON…", style="Accent.TButton",
                               state="disabled" if export_problem() else "normal", command=lambda: save(True))
    formal_button.pack(side="right", padx=6)
    applied_policy = editor.recognition_profile.require_confirmation
    def sync_policy(_event):
        nonlocal applied_policy
        if applied_policy != editor.recognition_profile.require_confirmation:
            applied_policy = editor.recognition_profile.require_confirmation
            problem = export_problem()
            if not load_button.instate(["disabled"]):
                formal_button.state(["disabled" if problem else "!disabled"])
                status.set(problem or "可另存这份目录，也可载入工作台编辑。")
    window.bind("<FocusIn>", sync_policy)
    window.bind("<Escape>", lambda _: window.destroy())
