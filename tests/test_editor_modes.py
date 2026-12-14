"""One directory workbench keeps generation and editing in the same window."""

from concurrent.futures import ThreadPoolExecutor
import gc
import hashlib
import json
from pathlib import Path
import tempfile
import threading
import time
from types import SimpleNamespace
from tkinter import ttk
import unittest
from unittest.mock import patch

import pymupdf
from tkinterdnd2 import COPY, REFUSE_DROP, TkinterDnD

import bookmarks_gui
import toc_editor
from toc_generation import Draft, DraftEntry


class DirectoryWorkbenchTests(unittest.TestCase):
    def setUp(self):
        self.temporary = tempfile.TemporaryDirectory(prefix="zotero-directory-workbench-")
        self.folder = Path(self.temporary.name)
        self.pdf = self.folder / "中文 教材.pdf"
        with pymupdf.open() as document:
            for index in range(4):
                document.new_page().insert_text((72, 72), f"Page {index + 1}")
            document.save(self.pdf)
        self.original_hash = hashlib.sha256(self.pdf.read_bytes()).hexdigest()
        self.toc = self.folder / "另一个目录" / "需要编辑的目录.json"
        self.toc.parent.mkdir()
        self.toc.write_text(json.dumps({"version": 1, "bookmarks": [
            {"title": "第一章 原标题", "pdf_page": 2},
        ]}, ensure_ascii=False), encoding="utf-8")
        self.original_json = self.toc.read_bytes()
        self.root = TkinterDnD.Tk()
        self.root.geometry("1100x860+32000+32000")
        self.executor = ThreadPoolExecutor(max_workers=1)
        self.editor = self.main = None
        self.errors = []
        self.error_patch = patch.object(toc_editor.messagebox, "showerror",
                                       side_effect=lambda title, message, errors=self.errors, **kw: errors.append(message))
        self.error_patch.start()

    def tearDown(self):
        self.root.update_idletasks()
        if self.editor is not None:
            self.editor.close()
        if self.main is not None:
            self.main._close()
            self.main.executor.shutdown(wait=True)
        self.executor.shutdown(wait=True)
        try:
            self.root.update_idletasks()
            self.root.destroy()
        except Exception:
            pass
        self.error_patch.stop()
        self.error_patch = None
        self.editor = self.main = self.root = self.executor = None
        try:
            self.assertEqual(hashlib.sha256(self.pdf.read_bytes()).hexdigest(), self.original_hash)
            self.assertEqual(self.toc.read_bytes(), self.original_json)
        finally:
            self.temporary.cleanup()
            # Dialog mock cycles can retain destroyed Tk roots until a worker GC.
            gc.collect()

    def open(self, **kwargs):
        kwargs.setdefault("draft_dir", self.folder / "drafts")
        self.editor = toc_editor.open_editor(self.root, self.executor, **kwargs)
        self.editor.window.geometry("1240x900+32000+32000")
        self.root.update_idletasks()
        return self.editor

    def spin(self, condition, timeout=4):
        deadline = time.monotonic() + timeout
        while time.monotonic() < deadline:
            self.root.update()
            if condition():
                return
            time.sleep(0.01)
        self.fail("目录工作台未在时限内完成操作。")

    def visible_texts(self, widget):
        result = []
        for child in widget.winfo_children():
            if child.winfo_ismapped() and "text" in child.keys():
                result.append(str(child.cget("text")))
            result.extend(self.visible_texts(child))
        return result

    def test_editor_tab_replaces_duplicate_page_header_entry(self):
        self.main = bookmarks_gui.BookmarkWindow(self.root, settings_path=self.folder / "settings.json")
        self.root.geometry("1100x860+32000+32000")
        self.root.update()
        texts = self.visible_texts(self.root)
        self.assertNotIn("生成 / 编辑目录…", texts)
        self.assertNotIn("生成目录 JSON…", texts)
        self.assertNotIn("编辑目录 JSON…", texts)
        self.assertNotIn("PDF_Bookmarks", texts)
        self.assertFalse(hasattr(self.main, "directory_button"))
        self.assertTrue(self.main.settings_button.winfo_ismapped())
        self.assertNotIn("书签写入", texts)
        self.assertNotIn("目录校对", texts)
        self.assertIn("批量写入…", texts)
        self.assertEqual([self.main.workspace_tabs.tab(tab, "text")
                          for tab in self.main.workspace_tabs.tabs()],
                         ["目录工作台", "批量写入"])
        self.assertIsNotNone(self.main.editor)
        self.assertEqual(self.main.workspace_tabs.select(), str(self.main.editor_page))
        self.assertTrue(self.main.editor.window.winfo_ismapped())

    def test_empty_main_entry_opens_workbench_without_file_dialog(self):
        self.main = bookmarks_gui.BookmarkWindow(self.root, settings_path=self.folder / "settings.json")
        with patch.object(bookmarks_gui.filedialog, "askopenfilenames") as choose, \
                patch.object(toc_editor, "open_editor", return_value=None) as opened:
            self.main._open_editor()
        choose.assert_not_called()
        opened.assert_not_called()
        self.assertEqual((self.main.editor.pdf.get(), self.main.editor.json.get()), ("", ""))

    def test_generate_and_edit_share_one_window_with_distinct_source_tabs(self):
        editor = self.open(pdf_path=self.pdf)
        self.root.update()
        self.assertEqual(editor.window.title(), "目录工作台：生成与编辑 JSON")
        self.assertEqual([editor.source_tabs.tab(tab, "text") for tab in editor.source_tabs.tabs()],
                         ["从 PDF 生成", "编辑已有 JSON"])
        self.assertEqual(editor.source_tabs.index("current"), 0)
        texts = self.visible_texts(editor.window)
        self.assertIn("自动识别目录", texts)
        self.assertNotIn("载入 JSON", texts)
        tree, canvas, window = editor.tree, editor.canvas, editor.window
        editor.source_tabs.select(1)
        self.root.update()
        texts = self.visible_texts(editor.window)
        self.assertIn("载入 JSON", texts)
        self.assertNotIn("自动识别目录", texts)
        self.assertIs(editor.tree, tree)
        self.assertIs(editor.canvas, canvas)
        self.assertIs(editor.window, window)

    def test_prefilled_json_selects_edit_and_auto_imports_read_only(self):
        editor = self.open(pdf_path=self.pdf, toc_path=self.toc)
        self.spin(lambda: editor.draft is not None and not editor.busy)
        self.assertEqual(editor.source_tabs.index("current"), 1)
        self.assertEqual(editor.draft.entries[0].title, "第一章 原标题")
        self.assertEqual(len(editor.tree.get_children()), 1)
        self.assertFalse(self.errors)

    def test_switching_tabs_preserves_loaded_edits_and_does_not_run_ocr(self):
        editor = self.open(pdf_path=self.pdf, toc_path=self.toc)
        self.spin(lambda: editor.draft is not None and not editor.busy)
        draft = editor.draft
        editor.title.set("第一章 修改后的标题")
        editor.update_entry()
        with patch.object(toc_editor, "generate_toc") as recognize, \
                patch.object(toc_editor, "load_draft", wraps=toc_editor.load_draft) as load:
            editor.source_tabs.select(0)
            self.root.update()
            editor.source_tabs.select(1)
            self.root.update()
            recognize.assert_not_called()
            load.assert_not_called()
        self.assertIs(editor.draft, draft)
        self.assertEqual(editor.draft.entries[0].title, "第一章 修改后的标题")

    def test_browsing_json_in_edit_tab_auto_imports(self):
        editor = self.open(pdf_path=self.pdf, mode="edit")
        with patch.object(toc_editor.filedialog, "askopenfilename", return_value=str(self.toc)):
            editor._choose_json()
        self.spin(lambda: editor.draft is not None and not editor.busy)
        self.assertEqual(editor.draft.entries[0].title, "第一章 原标题")

    def test_single_pdf_opens_its_sidecar_and_tracks_the_original_save_path(self):
        sidecar = self.pdf.with_suffix(".toc.json")
        sidecar.write_bytes(self.original_json)
        editor = self.open(pdf_path=self.pdf)
        self.spin(lambda: editor.draft is not None)
        self.assertEqual(editor.mode, "edit")
        self.assertEqual(editor._loaded_json, sidecar)
        self.assertEqual(editor._save_target(), sidecar)
        self.assertEqual(editor.draft.entries[0].title, "第一章 原标题")
        self.assertEqual(sidecar.read_bytes(), self.original_json)

    def test_manual_generation_takes_priority_while_the_sidecar_is_still_loading(self):
        sidecar = self.pdf.with_suffix(".toc.json")
        sidecar.write_bytes(self.original_json)
        entered, release = threading.Event(), threading.Event()
        read = toc_editor.load_draft
        def delayed(*args, **kwargs):
            entered.set()
            if not release.wait(5):
                raise AssertionError("Manual recognition did not start in time")
            return read(*args, **kwargs)
        chosen = Draft(self.pdf, 4, [DraftEntry(1, "手动识别结果", 1, 2)], [1], None, "OCR", [])
        with patch.object(toc_editor, "load_draft", side_effect=delayed), \
                patch.object(toc_editor, "generate_toc", return_value=chosen) as generate:
            try:
                editor = self.open(pdf_path=self.pdf)
                self.spin(entered.is_set)
                self.assertFalse(editor.busy)
                editor.generate()
                self.assertTrue(editor.busy)
            finally:
                release.set()
            self.spin(lambda: editor.draft is chosen and not editor.busy)
        generate.assert_called_once()
        self.assertIsNone(editor._loaded_json)
        self.assertEqual(sidecar.read_bytes(), self.original_json)

    def test_browsing_pdf_after_json_auto_imports(self):
        editor = self.open(toc_path=self.toc, mode="edit")
        with patch.object(toc_editor.filedialog, "askopenfilenames", return_value=(str(self.pdf),)):
            editor._choose_pdf()
        self.spin(lambda: editor.draft is not None and not editor.busy)
        self.assertEqual(Path(editor.draft.pdf_path), self.pdf)
        self.assertEqual(editor.draft.entries[0].pdf_page, 2)

    def test_edit_save_defaults_to_imported_json_folder_and_name(self):
        editor = self.open(pdf_path=self.pdf, toc_path=self.toc)
        self.spin(lambda: editor.draft is not None and not editor.busy)
        self.assertEqual(editor._save_target(), self.toc)
        with patch.object(toc_editor.filedialog, "asksaveasfilename") as choose, \
                patch.object(toc_editor.messagebox, "askyesno", return_value=False):
            editor.save()
        choose.assert_not_called()

    def test_new_generation_resets_save_default_without_modifying_existing_json(self):
        editor = self.open(pdf_path=self.pdf, toc_path=self.toc)
        self.spin(lambda: editor.draft is not None and not editor.busy)
        editor.source_tabs.select(0)
        self.root.update()
        generated = Draft(self.pdf, 4, [DraftEntry(1, "新识别的章节", 1, 2, "高", "", True)],
                          [1], {"offset": 1}, "测试识别", [])
        with patch.object(toc_editor, "generate_toc", return_value=generated):
            editor.generate()
            self.spin(lambda: editor.draft is generated and not editor.busy)
        self.assertEqual(editor._save_target(), self.pdf.with_suffix(".toc.json"))

    def test_pdf_only_drop_selects_generation_without_running_ocr(self):
        editor = self.open(mode="edit")
        with patch.object(toc_editor, "generate_toc") as recognize:
            self.assertTrue(editor._handle_drop_paths([self.pdf]))
            self.root.update()
            self.spin(lambda: editor._outline_request is None)
            recognize.assert_not_called()
        self.assertEqual(Path(editor.pdf.get()), self.pdf)
        self.assertEqual(editor.source_tabs.index("current"), 0)
        self.assertIsNone(editor.draft)

    def test_json_drop_with_current_pdf_imports_and_previews(self):
        editor = self.open(pdf_path=self.pdf)
        self.assertTrue(editor._handle_drop_paths([self.toc]))
        self.spin(lambda: editor.draft is not None and not editor.busy and editor._photo is not None)
        self.assertEqual(editor.source_tabs.index("current"), 1)
        self.assertEqual(editor.draft.entries[0].title, "第一章 原标题")
        self.assertGreater(editor._photo.width(), 0)

    def test_tcl_drop_preserves_chinese_spaces_and_arbitrary_json_filename(self):
        editor = self.open()
        event = SimpleNamespace(data=" ".join("{" + str(path) + "}" for path in (self.toc, self.pdf)))
        self.assertEqual(editor._on_drop(event), COPY)
        self.spin(lambda: editor.draft is not None and not editor.busy)
        self.assertEqual(Path(editor.pdf.get()), self.pdf)
        self.assertEqual(Path(editor.json.get()), self.toc)
        self.assertEqual(editor.source_tabs.index("current"), 1)
        self.assertEqual(editor.draft.entries[0].title, "第一章 原标题")

    def test_json_first_then_pdf_drop_loads_existing_json(self):
        editor = self.open()
        self.assertTrue(editor._handle_drop_paths([self.toc]))
        self.root.update()
        self.assertEqual(editor.source_tabs.index("current"), 1)
        self.assertIsNone(editor.draft)
        self.assertTrue(editor._handle_drop_paths([self.pdf]))
        self.spin(lambda: editor.draft is not None and not editor.busy)
        self.assertEqual(Path(editor.json.get()), self.toc)
        self.assertEqual(editor.draft.entries[0].title, "第一章 原标题")

    def test_multiple_pdf_drop_registers_without_replacing_edited_draft(self):
        editor = self.open(pdf_path=self.pdf, toc_path=self.toc)
        self.spin(lambda: editor.draft is not None and not editor.busy)
        draft = editor.draft
        editor.title.set("保留未保存的修改")
        editor.update_entry()
        other = self.folder / "其他 图书.pdf"
        other.write_bytes(self.pdf.read_bytes())
        event = SimpleNamespace(data=" ".join("{" + str(path) + "}" for path in (other, self.pdf)))
        self.assertEqual(editor._on_drop(event), COPY)
        rows = editor.book_workspace.db.execute("SELECT pdf FROM books").fetchall()
        self.assertEqual({Path(row[0]) for row in rows}, {other, self.pdf})
        self.assertIs(editor.draft, draft)
        self.assertTrue(editor._handle_drop_paths([self.pdf]))
        self.assertIs(editor.draft, draft)
        self.assertEqual(editor.draft.entries[0].title, "保留未保存的修改")
        self.assertEqual(Path(editor.pdf.get()), self.pdf)

    def test_busy_drop_is_refused_without_changing_sources(self):
        editor = self.open(pdf_path=self.pdf)
        editor.busy = True
        try:
            event = SimpleNamespace(data="{" + str(self.toc) + "}")
            self.assertEqual(editor._on_drop(event), REFUSE_DROP)
            self.assertFalse(editor._handle_drop_paths([self.toc]))
            self.assertEqual(Path(editor.pdf.get()), self.pdf)
            self.assertEqual(editor.json.get(), "")
            self.assertIsNone(editor.draft)
        finally:
            editor.busy = False

    def test_pdf_entry_tree_canvas_and_tabs_have_native_drop_bindings(self):
        editor = self.open(pdf_path=self.pdf)
        self.root.update()
        pdf_entry = next(control for control in editor._controls
                         if control.winfo_class() == "TEntry"
                         and str(control.cget("textvariable")) == str(editor.pdf))
        for target in (pdf_entry, editor.tree, editor.canvas, editor.source_tabs):
            with self.subTest(widget=target.winfo_class()):
                types = self.root.tk.splitlist(self.root.tk.call("bind", target._w, "<<DropTargetTypes>>"))
                self.assertIn("CF_HDROP", types)
                self.assertTrue(self.root.tk.call("bind", target._w, "<<Drop>>"))
        target = editor.canvas
        x, y = target.winfo_rootx() + 20, target.winfo_rooty() + 40
        data = self.root.tk.call("list", str(self.toc))
        self.root.tk.call("tkdnd::olednd::HandleDragEnter", target._w,
                          ("CF_HDROP",), ("copy",), (), x, y, (1,), data)
        self.assertEqual(self.root.tk.call("tkdnd::olednd::HandleDrop", target._w,
                                           (), x, y, "CF_HDROP", data), COPY)
        self.spin(lambda: editor.draft is not None and not editor.busy)
        self.assertEqual(editor.draft.entries[0].title, "第一章 原标题")

    def test_both_source_tabs_and_primary_actions_fit_default_and_minimum_sizes(self):
        editor = self.open(pdf_path=self.pdf)
        self.root.update()
        self.assertTrue(editor._welcome.winfo_ismapped())
        self.assertFalse(editor.body.winfo_ismapped())
        self.assertFalse(editor._footer.winfo_ismapped())
        editor._handle_drop_paths((self.pdf, self.toc))
        self.spin(lambda: editor.draft is not None and not editor.busy)
        editor._fields_toggle.invoke()
        if not editor._source_expanded:
            editor.source_toggle.invoke()
        for width, height in ((1240, 900), (1000, 720)):
            for index in (0, 1):
                with self.subTest(size=(width, height), source_tab=index):
                    editor.window.geometry(f"{width}x{height}+20000+20000")
                    editor.source_tabs.select(index)
                    self.root.update()
                    names = {"保存 JSON 并返回", "确认所有已核对项…", "更新选中项",
                             "自动识别目录" if index == 0 else "载入 JSON"}
                    found = set()
                    for control in editor._controls:
                        if "text" not in control.keys() or str(control.cget("text")) not in names:
                            continue
                        self.assertTrue(control.winfo_ismapped())
                        found.add(str(control.cget("text")))
                        x = control.winfo_rootx() - editor.window.winfo_rootx()
                        y = control.winfo_rooty() - editor.window.winfo_rooty()
                        self.assertGreaterEqual(x, 0)
                        self.assertGreaterEqual(y, 0)
                        self.assertLessEqual(x + control.winfo_width(), editor.window.winfo_width())
                        self.assertLessEqual(y + control.winfo_height(), editor.window.winfo_height())
                    self.assertEqual(found, names)
                    if index == 1:
                        json_entry = next(control for control in editor._controls
                                          if isinstance(control, ttk.Entry)
                                          and str(control.cget("textvariable")) == str(editor.json))
                        self.assertGreater(json_entry.winfo_width(), 400)
                    for target in (editor.tree, editor.canvas):
                        self.assertTrue(target.winfo_ismapped())
                        self.assertGreater(target.winfo_width(), 300)
                        self.assertGreater(target.winfo_height(), 150)
                        self.assertIs(self.root.winfo_containing(target.winfo_rootx() + 20,
                                                                 target.winfo_rooty() + 40), target)


if __name__ == "__main__":
    unittest.main()
