"""One workspace keeps bookmark review and unfinished directory edits isolated."""

from copy import deepcopy
from dataclasses import asdict
import gc
import hashlib
import json
from pathlib import Path
import tempfile
import threading
import time
import tkinter as tk
from tkinter import ttk
from types import SimpleNamespace
import unittest
from unittest.mock import Mock, patch
import weakref

import pymupdf
from tkinterdnd2 import COPY, TkinterDnD

import bookmarks_gui
import gui_support
import toc_editor
from toc_generation import Draft, DraftEntry


class WriteDifferenceTests(unittest.TestCase):
    def test_only_unmatched_rows_appear_in_bookmark_comparison(self):
        from current_write_ui import changed_bookmark_rows

        start = [1, "前言", 2]
        first = [1, "第一章", 4]
        section = [2, "例题", 8]
        changes = changed_bookmark_rows
        self.assertEqual(changes([first, section], [first, section]), [])
        self.assertEqual(changes([first, section], [start, first, section]), [(None, 0)])
        self.assertEqual(changes([first, section, section], [first, section]), [(2, None)])
        self.assertEqual(changes([first, section], [first, [2, "例题", 9]]), [(1, 1)])
        self.assertEqual(changes([first, section], [[2, "第一章", 4], section]), [(0, 0)])
        self.assertEqual(changes([first, section], [section, first]), [(0, None), (None, 1)])


class WorkspaceTabTests(unittest.TestCase):
    def setUp(self):
        self.temporary = tempfile.TemporaryDirectory(prefix="workspace-tabs-")
        self.folder = Path(self.temporary.name)
        self.pdf = self.folder / "合成 教材.pdf"
        with pymupdf.open() as document:
            for number in range(4):
                document.new_page().insert_text((72, 72), f"Synthetic page {number + 1}")
            document.save(self.pdf)
        self.pdf_hash = hashlib.sha256(self.pdf.read_bytes()).hexdigest()
        self.settings = self.folder / "独立设置" / "settings.json"
        self.errors = []
        self.dialogs = [
            patch.object(toc_editor.messagebox, "showerror", side_effect=lambda *args, errors=self.errors, **kw: errors.append(args)),
            patch.object(toc_editor.messagebox, "showinfo"),
            patch.object(toc_editor.messagebox, "showwarning"),
            patch.object(toc_editor.messagebox, "askyesno", return_value=True),
            patch.object(toc_editor.messagebox, "askyesnocancel", return_value=False),
        ]
        for dialog in self.dialogs:
            dialog.start()
        self.root = TkinterDnD.Tk()
        self.root.withdraw()
        self.callback_errors = []
        self.root.report_callback_exception = lambda *args, errors=self.callback_errors: errors.append(args)
        self.main = bookmarks_gui.BookmarkWindow(self.root, settings_path=self.settings)
        self.main.pdf.set(str(self.pdf))
        self.extra_editors = []
        self.addCleanup(self.cleanup)
        self.root.update()

    def cleanup(self):
        for editor in self.extra_editors + ([self.main.editor] if self.main is not None else []):
            if editor is not None and not editor.closed:
                editor.busy = False
                editor.auto_save.set(False)
                editor.on_settings_changed = None
                editor.close()
        if self.main is not None:
            self.main.executor.shutdown(wait=True, cancel_futures=True)
            if not self.main.closed:
                self.main.busy = False
                self.main._close()
        try:
            if self.root.winfo_exists():
                self.root.destroy()
        except tk.TclError:
            pass
        for dialog in reversed(self.dialogs):
            dialog.stop()
        self.dialogs.clear()
        del self.root.report_callback_exception
        try:
            self.assertEqual(hashlib.sha256(self.pdf.read_bytes()).hexdigest(), self.pdf_hash)
            self.assertFalse(self.pdf.with_suffix(".toc.json").exists())
            self.assertEqual(self.callback_errors, [])
        finally:
            self.temporary.cleanup()
            # Dialog mock cycles may hold Tk parents; release them on the Tk thread.
            gc.collect()

    def spin(self, condition, timeout=5):
        deadline = time.monotonic() + timeout
        while time.monotonic() < deadline:
            self.root.update()
            if condition():
                return
            time.sleep(.01)
        self.fail("同窗标签页操作未在时限内完成。")

    def assert_window_stays(self, action):
        self.root.update()
        geometry, state, minimum = self.root.geometry(), self.root.state(), self.root.minsize()
        size = self.root.winfo_width(), self.root.winfo_height()
        configured_sizes = []

        def configured(event):
            if event.widget is self.root:
                configured_sizes.append((event.width, event.height))

        binding = self.root.bind("<Configure>", configured, add="+")
        try:
            action()
            for _ in range(3):
                self.root.update()
                time.sleep(.01)
            self.assertEqual(self.root.geometry(), geometry)
            self.assertEqual(self.root.state(), state)
            self.assertEqual(self.root.minsize(), minimum)
            self.assertTrue(all(actual == size for actual in configured_sizes),
                            f"标签切换期间窗口曾改变尺寸：{configured_sizes}")
        finally:
            self.root.unbind("<Configure>", binding)

    def editor(self):
        self.main._open_editor()
        self.root.update()
        self.assertIsNotNone(self.main.editor)
        return self.main.editor

    def load_sample(self, editor):
        editor.draft = Draft(self.pdf, 4, [
            DraftEntry(1, "第一章 基础", 1, 1, "高", "已核对章首", True),
            DraftEntry(2, "1.1 基本概念", 2, 2, "低", "待核对", False),
        ], [1], {"offset": 0}, "合成目录", [])
        editor.auto_save.set(False)
        editor._refresh(selected=1)
        self.spin(lambda: not editor.busy and editor._photo is not None)
        return editor.draft

    def test_tool_search_stays_in_editor_and_follows_custom_keys(self):
        self.root.deiconify()
        editor = self.editor()
        finder = self.main.tool_finder
        self.spin(finder.winfo_ismapped)
        self.assertIn("Ctrl+K", finder.cget("text"))
        editor.shortcut_profile.set_key("add", "Ctrl+K")
        self.assertNotIn("Ctrl+K", finder.cget("text"))
        editor.shortcut_profile.reset("add")
        self.assertIn("Ctrl+K", finder.cget("text"))
        editor._set_busy(True)
        self.assertTrue(finder.instate(["disabled"]))
        editor._set_busy(False)
        finder.invoke()
        dialog = editor._review_windows["tools"]
        self.spin(dialog.winfo_ismapped)
        results = next(w for w in dialog.body.winfo_children() if isinstance(w, ttk.Treeview))
        controls = next(w for w in dialog.body.winfo_children() if isinstance(w, ttk.Frame))
        query = next(w for w in controls.winfo_children() if type(w) is ttk.Entry)
        query.insert(0, "AI 设置")
        self.assertEqual(len(results.get_children()), 1)
        self.assertIn("视觉模型", results.item(results.focus(), "values")[1])
        query.insert("end", " 无此工具")
        self.assertFalse(results.get_children())
        self.assertFalse(results.selection())
        query.focus_force()
        self.root.update()
        query.event_generate("<Return>")
        self.assertTrue(dialog.winfo_exists())
        query.event_generate("<Escape>")
        self.assertEqual(query.get(), "")
        self.assertTrue(results.selection())
        query.event_generate("<Escape>")
        self.assertFalse(dialog.winfo_exists())
        self.main._select_workspace(self.main.main_page)
        self.spin(lambda: not finder.winfo_ismapped())
        self.main._select_workspace(self.main.editor_page)
        self.spin(finder.winfo_ismapped)

    def test_first_preview_positions_the_bookmark_only_after_the_canvas_has_a_size(self):
        self.root.deiconify()
        editor = self.editor()
        draft = self.load_sample(editor)
        self.spin(lambda: editor.canvas.winfo_width() > 100 and editor._displayed_page == 2)
        draft.entries[0].target_point = (.12, .07)
        canvas = editor.canvas
        with (patch.object(canvas, "winfo_width", return_value=1),
              patch.object(canvas, "winfo_height", return_value=1),
              patch.object(toc_editor, "restore_preview_anchor", wraps=toc_editor.restore_preview_anchor) as restore):
            editor.tree.selection_set("0")
            editor.tree.focus("0")
            self.spin(lambda: editor._displayed_page == 1)
            restore.assert_not_called()
        editor._fit_preview_canvas(SimpleNamespace(width=canvas.winfo_width(), height=canvas.winfo_height()))
        self.assertEqual((canvas.xview()[0], canvas.yview()[0]), (0, 0))
        self.assertTrue(canvas.find_withtag("review_overlay"))
        self.assertEqual(editor._page_visits[-1][0], 1)
        canvas.yview_moveto(.25)
        offset = canvas.yview()[0]
        editor._fit_preview_canvas(SimpleNamespace(width=canvas.winfo_width(), height=canvas.winfo_height()))
        self.assertEqual(canvas.yview()[0], offset)

    def test_page_caption_tracks_only_the_displayed_destination_and_current_source(self):
        self.root.deiconify()
        editor = self.editor()
        draft = self.load_sample(editor)
        entry = draft.entries[1]
        entry.printed_page = 21
        entry.source_page = 1
        editor._context_target()
        self.spin(lambda: editor._displayed_page == 2 and "印刷页 21" in editor.preview_status.get())
        self.assertEqual(editor._page_hint_tip.text, entry.title)
        self.assertIn("PDF 2 / 4", editor.preview_status.get())
        editor._selected_source_page()
        self.spin(lambda: editor._displayed_page == 1)
        self.assertIn("目录原页", editor.preview_status.get())
        self.assertIn("目标 PDF 2", editor.preview_status.get())
        self.assertNotIn("印刷页", editor.preview_status.get())
        editor.preview_page.set("3")
        editor.show_page()
        self.spin(lambda: editor._displayed_page == 3)
        self.assertEqual(editor.preview_status.get(), "只读 · PDF 3 / 4")
        self.assertFalse(editor._page_hint_tip.text)
        editor.preview_status.set("拖动选择目录范围")
        editor._mark_page_view(3)
        self.assertEqual(editor.preview_status.get(), "拖动选择目录范围")
        self.assertIs(editor.session_cache, self.main.session_cache)
        self.assertEqual(editor.session_cache.max_bytes, 32 * 1024 * 1024)

    def test_shelf_repaint_skips_unchanged_view_and_invalidates_on_filter(self):
        self.root.deiconify()
        shelf = self.main.book_workspace
        shelf.add_paths([self.pdf], reveal=True)
        self.spin(lambda: shelf._fitted_view is not None)
        with patch("book_workspace_ui.visible_cells", wraps=bookmarks_gui.visible_cells) as cells:
            shelf._queue_title_fit()
            self.spin(lambda: shelf._fit_titles_after is None)
            cells.assert_not_called()
            shelf._focus_search()
            shelf.search_text.set("合成")
            self.spin(lambda: shelf._search_terms == ("合成",) and shelf._fit_titles_after is None)
            self.assertTrue(cells.called)
            self.assertEqual(len(shelf.tree.get_children()), 1)

    def test_workspace_starts_with_the_editor_and_an_optional_batch_task(self):
        self.assertIsInstance(self.main.workspace_tabs, ttk.Notebook)
        self.assertEqual(set(self.main.workspace_tabs.tabs()),
                         {str(self.main.main_page), str(self.main.editor_page)})
        self.assertEqual(self.main.workspace_tabs.select(), str(self.main.editor_page))
        self.assertIs(self.main._active_editor(), self.main.editor)
        self.assertEqual(self.main.editor.pdf.get(), "")
        self.assertFalse(self.main.main_page.winfo_ismapped())
        self.assertEqual([child for child in self.root.winfo_children() if isinstance(child, tk.Toplevel)],
                         [self.main.titlebar_pin.popup] if self.main.titlebar_pin.popup is not None else [])

    def test_resume_from_welcome_restores_book_and_selected_entry(self):
        editor = self.editor()
        self.load_sample(editor)
        self.assertTrue(editor.save_draft())
        editor.close()
        self.main._open_editor(from_library=True)
        reopened = self.main.editor
        self.assertEqual(reopened._resume_open.winfo_manager(), "pack")
        self.assertIn("第 2 项", reopened._resume_open.cget("text"))
        reopened._resume_open.invoke()
        self.assertEqual(reopened.draft.pdf_path, self.pdf)
        self.assertEqual(reopened.tree.selection(), ("1",))
        self.assertEqual(len(reopened.draft.entries), 2)

    def test_failed_draft_save_on_drop_preserves_edit_source_and_filter(self):
        editor = self.editor()
        draft = self.load_sample(editor)
        source = self.folder / "原目录.json"
        editor.json.set(str(source))
        editor.search_text.set("基本概念")
        editor._filter_changed()
        other = self.folder / "另一册.pdf"
        other.write_bytes(self.pdf.read_bytes())
        with patch.object(editor.store, "save", side_effect=OSError("测试草稿写入失败")):
            self.assertFalse(editor._handle_drop_paths([other]))
        self.assertIs(editor.draft, draft)
        self.assertEqual(editor.pdf.get(), str(self.pdf))
        self.assertEqual(editor.json.get(), str(source))
        self.assertEqual(editor.tree.selection(), ("1",))
        self.assertIn("切换已暂停", editor.status.get())
        self.assertGreaterEqual(self.main.book_workspace.book_id(other), 0)
        self.assertTrue(editor._set_pdf(other))
        self.assertEqual(editor.search_text.get(), "")
        self.assertEqual(editor.json.get(), "")
        self.assertTrue(editor.store.exists(self.pdf))

    def test_open_editor_embeds_a_frame_and_keeps_the_shared_worker(self):
        editor = self.editor()
        self.assertIsInstance(editor.window, ttk.Frame)
        self.assertIs(editor.window.winfo_toplevel(), self.root)
        self.assertIs(editor.executor, self.main.executor)
        self.assertEqual(self.main.workspace_tabs.select(), str(self.main.editor_page))
        self.assertTrue(str(editor.window).startswith(str(self.main.editor_page) + "."))
        self.assertEqual([child for child in self.root.winfo_children() if isinstance(child, tk.Toplevel)],
                         [self.main.titlebar_pin.popup] if self.main.titlebar_pin.popup is not None else [])
        self.assertEqual(editor.store.path_for(self.pdf).parent, self.settings.parent / "editor_drafts")

    def test_returning_from_batch_reuses_the_editor(self):
        original = self.main.editor
        self.main.open_write_queue()
        self.main.workspace_tabs.select(self.main.editor_page)
        self.spin(lambda: self.main.editor is not None)
        self.assertFalse(self.main.editor.closed)
        self.assertIs(self.main.editor, original)
        self.assertIs(self.main.editor.window.winfo_toplevel(), self.root)

    def test_repeated_open_reuses_the_existing_editor(self):
        editor = self.editor()
        self.main.workspace_tabs.select(self.main.main_page)
        self.main._open_editor()
        self.root.update()
        self.assertIs(self.main.editor, editor)
        self.assertEqual(self.main.workspace_tabs.select(), str(self.main.editor_page))

    def test_switching_tabs_preserves_unfinished_fields_model_and_preview(self):
        editor = self.editor()
        model = self.load_sample(editor)
        original = deepcopy(asdict(model))
        editor.level.set("未填完")
        editor.title.set("正在编辑但尚未提交的标题")
        editor._cancel_edit_timer()
        editor.canvas.yview_moveto(.3)
        photo, page, scale = editor._photo, editor.preview_page.get(), editor._preview_scale
        for page_frame in (self.main.main_page, self.main.editor_page, self.main.main_page, self.main.editor_page):
            self.main.workspace_tabs.select(page_frame)
            self.root.update()
        self.assertIs(self.main.editor, editor)
        self.assertIs(editor.draft, model)
        self.assertEqual(asdict(model), original)
        self.assertEqual(editor.level.get(), "未填完")
        self.assertEqual(editor.title.get(), "正在编辑但尚未提交的标题")
        self.assertIs(editor._photo, photo)
        self.assertEqual((editor.preview_page.get(), editor._preview_scale), (page, scale))
        self.assertTrue(editor._dirty_fields)
        self.assertFalse(self.errors)

    def test_first_editor_open_and_repeated_tab_switches_preserve_window_geometry_and_state(self):
        self.root.maxsize(2000, 1400)
        self.root.deiconify()
        self.root.geometry("1100x860+80+60")
        self.root.update()
        self.main.editor_settings["editor_geometry"] = "1360x980+160+120"
        self.assert_window_stays(self.main._open_editor)
        self.assertIsNotNone(self.main.editor)
        self.assertEqual(self.root.minsize(), (1000, 720))
        for _ in range(12):
            self.assert_window_stays(lambda: self.main.workspace_tabs.select(self.main.main_page))
            self.assert_window_stays(lambda: self.main.workspace_tabs.select(self.main.editor_page))

    def test_resizing_either_workspace_page_is_preserved_on_the_other_page(self):
        self.root.maxsize(2000, 1400)
        self.root.deiconify()
        self.editor()
        for page, other, geometry in (
                (self.main.main_page, self.main.editor_page, "1040x780+80+60"),
                (self.main.editor_page, self.main.main_page, "1320x940+160+120")):
            with self.subTest(page=str(page)):
                self.main.workspace_tabs.select(page)
                self.root.update()
                self.root.geometry(geometry)
                self.root.update()
                self.assert_window_stays(lambda: self.main.workspace_tabs.select(other))
                self.assert_window_stays(lambda: self.main.workspace_tabs.select(page))

    def test_temporary_controls_release_their_space_when_closed(self):
        self.root.geometry("1100x800")
        self.root.deiconify()
        editor = self.editor()
        self.load_sample(editor)
        editor._fold_loaded_source()
        self.spin(lambda: editor.body.winfo_height() > 300)
        self.assertFalse(editor._book_rules.winfo_manager())
        start = editor.body.winfo_rooty()
        for opened in (True, False):
            editor._set_busy(opened)
            self.root.update()
            self.assertEqual(bool(editor.cancel_button.winfo_ismapped()), opened)
            self.assertEqual(editor.body.winfo_rooty(), start)
        self.assertEqual(editor.body.winfo_rooty(), start)
        for opened in (True, False):
            editor._book_rules_open.set(opened)
            editor._update_stage()
            self.root.update()
        self.assertEqual(editor.body.winfo_rooty(), start)

    def test_source_centering_keeps_coordinates_relative_to_the_paper(self):
        self.root.maxsize(2000, 1400)
        self.root.geometry("1100x860")
        self.root.deiconify()
        editor = self.editor()
        draft = self.load_sample(editor)
        editor._fold_loaded_source()
        self.main.book_workspace.show()
        self.root.update()
        draft.entries[1].source_page = 1
        editor.show_source()
        self.spin(lambda: editor._displayed_page == 1)
        canvas = editor.canvas
        for width in (1100, 1240):
            self.root.geometry(f"{width}x860")
            self.spin(lambda: self.main._workspace_size == (width, 860))
            self.assertLess(editor._photo.width(), canvas.winfo_width())
            self.assertLess(editor._photo.height(), canvas.winfo_height())
            self.assertAlmostEqual(canvas.canvasx(canvas.winfo_width() / 2), editor._photo.width() / 2, delta=1)
            self.assertAlmostEqual(canvas.canvasy(canvas.winfo_height() / 2), editor._photo.height() / 2, delta=1)
            self.assertEqual(canvas.xview(), (0.0, 1.0))
            self.assertEqual(canvas.yview(), (0.0, 1.0))
            point = SimpleNamespace(x=canvas.winfo_width() // 2, y=canvas.winfo_height() // 2)
            x, y = editor._canvas_point(point)
            self.assertAlmostEqual(x, .5, delta=.005)
            self.assertAlmostEqual(y, .5, delta=.005)

    def test_wide_outline_gives_empty_columns_to_the_title_until_data_exists(self):
        self.root.maxsize(2000, 1400)
        self.root.geometry("1650x925")
        self.root.deiconify()
        editor = self.editor()
        draft = self.load_sample(editor)
        editor._fold_loaded_source()
        self.spin(lambda: editor.tree.winfo_width() > 600)
        for entry in draft.entries:
            entry.printed_page = None
            entry.confidence = "待确认"
        for view in ("详细表格", "目录树"):
            editor.view_mode.set(view)
            editor._refresh(1)
            self.root.update()
            self.assertEqual(tuple(editor.tree.cget("displaycolumns")),
                             ("level", "title", "pdf") if view == "详细表格" else ("level", "pdf"))
            left, _, width, _ = editor.tree.bbox("1", "pdf")
            self.assertLessEqual(abs(editor.tree.winfo_width() - left - width), 4)
        wide_title = editor.tree.column("#0", "width")
        editor.printed.set("12")
        self.assertTrue(editor._apply_auto(report=True))
        self.root.update()
        self.assertEqual(tuple(editor.tree.cget("displaycolumns")), ("level", "printed", "pdf", "confidence"))
        self.assertLess(editor.tree.column("#0", "width"), wide_title)
        self.assertEqual(editor.tree.set("1", "printed"), "12")
        self.assertEqual(editor.tree.set("1", "confidence"), "手工校正")
        editor.printed.set("")
        self.assertTrue(editor._apply_auto(report=True))
        self.assertEqual(tuple(editor.tree.cget("displaycolumns")), ("level", "pdf", "confidence"))
        self.assertEqual(editor.tree.selection(), ("1",))

    def test_restore_scrolled_draft_waits_for_both_scrollbars_without_drift(self):
        self.root.geometry("1100x800")
        self.root.deiconify()
        editor = self.editor()
        self.load_sample(editor)
        editor._fold_loaded_source()
        canvas = editor.canvas
        self.spin(lambda: editor._displayed_page == 2 and 330 < canvas.winfo_width() < editor._photo.width())
        canvas.xview_moveto(.06)
        canvas.yview_moveto(.15)
        origin = canvas.canvasx(0), canvas.canvasy(0)
        self.assertGreater(min(origin), 0)
        for _ in range(3):
            self.assertTrue(editor.save_draft())
            editor.zoom_preview(.5)
            self.spin(lambda: editor._displayed_token == editor._render_token and editor._preview_key[2] == .5)
            self.assertEqual((canvas.xview(), canvas.yview()), ((0., 1.), (0., 1.)))
            self.assertTrue(editor.restore_draft())
            self.spin(lambda: editor._displayed_token == editor._render_token and editor._preview_key[2] == 1)
            self.assertEqual((canvas.canvasx(0), canvas.canvasy(0)), origin)

    def test_source_fits_narrow_preview_without_changing_target_or_manual_zoom(self):
        self.root.geometry("1100x800")
        self.root.deiconify()
        editor = self.editor()
        self.load_sample(editor)
        self.spin(lambda: editor._displayed_page == 2 and 325 <= editor.canvas.winfo_width() < 650)
        self.assertEqual(editor._preview_scale, 1)
        editor.show_toc_page()
        self.spin(lambda: editor._displayed_page == 1)
        self.assertLessEqual(editor._photo.width(), editor.canvas.winfo_width())
        self.assertEqual(editor.canvas.xview(), (0.0, 1.0))
        fitted = editor._preview_scale
        self.assertLess(fitted, 1)
        editor._context_target()
        self.spin(lambda: editor._displayed_page == 2)
        self.assertEqual(editor._preview_scale, 1)
        editor._visit_page(-1)
        self.spin(lambda: editor._displayed_page == 1)
        self.assertEqual(editor._preview_scale, fitted)
        self.assertTrue(editor.save_draft())
        editor.reset_preview_zoom()
        self.spin(lambda: editor._displayed_token == editor._render_token and editor._preview_key[2] == 1)
        editor._context_target()
        self.spin(lambda: editor._displayed_page == 2)
        editor.show_toc_page()
        self.spin(lambda: editor._displayed_page == 1)
        self.assertEqual(editor._preview_scale, 1)
        self.assertTrue(editor.restore_draft())
        self.spin(lambda: editor._displayed_page == 1 and editor._displayed_token == editor._render_token)
        self.assertEqual(editor._preview_scale, fitted)
        editor._context_target()
        self.spin(lambda: editor._displayed_page == 2)
        self.assertEqual(editor._preview_scale, 1)

    def test_narrow_source_fits_after_sash_release_and_manual_scale_wins(self):
        self.root.geometry("1100x800")
        self.root.deiconify()
        editor = self.editor()
        self.load_sample(editor)
        editor._fold_loaded_source()
        editor.show_toc_page()
        self.spin(lambda: editor._displayed_page == 1 and editor.body.winfo_width() > 700)
        for span in (315, 306, 293, 278):
            editor.body.sashpos(0, editor.body.winfo_width() - span)
            self.root.update_idletasks()
        self.spin(lambda: editor._fit_after is None and editor._preview_scale < .5
                  and editor._displayed_token == editor._render_token)
        self.assertEqual(editor._displayed_page, 1)
        self.assertLessEqual(editor._photo.width(), editor.canvas.winfo_width())
        self.assertEqual(editor.canvas.xview(), (0., 1.))
        self.assertTrue(editor.save_draft())
        editor.reset_preview_zoom()
        self.spin(lambda: editor._preview_scale == 1 and editor._displayed_token == editor._render_token)
        editor.body.sashpos(0, editor.body.winfo_width() - 380)
        self.root.update()
        self.assertFalse(editor._auto_source_width)
        self.assertIsNone(editor._fit_after)
        self.assertEqual(editor._preview_key[2], 1)
        self.assertTrue(editor.restore_draft())
        self.spin(lambda: editor._fit_after is None and editor._displayed_token == editor._render_token)
        self.assertAlmostEqual(editor._preview_scale, editor._source_scale(), places=4)
        self.assertLessEqual(editor._photo.width(), editor.canvas.winfo_width())

    def test_width_drag_coalesces_layout_without_changing_preview_or_edits(self):
        self.root.maxsize(2000, 1400)
        self.root.geometry("1100x860+80+60")
        self.root.deiconify()
        editor = self.editor()
        model = self.load_sample(editor)
        self.spin(lambda: self.main.workspace_tabs.winfo_width() == self.root.winfo_width())
        original, photo = deepcopy(asdict(model)), editor._photo
        configured = []
        toolbar_widths = []
        host_widths = []
        self.main._navigation.bind("<Configure>", lambda event: toolbar_widths.append(event.width), add="+")
        self.main.book_dock.host.bind("<Configure>", lambda event: host_widths.append(event.width), add="+")
        binding = self.main.workspace_tabs.bind(
            "<Configure>", lambda event: configured.append(event.width), add="+")
        widths = list(range(1120, 1321, 20))
        received = []

        def continue_drag(event):
            if event.widget is not self.root or len(received) == len(widths):
                return
            if event.width == widths[len(received)]:
                received.append(event.width)
                if len(received) < len(widths):
                    # Queue the next input before painting drains the event loop.
                    self.root.after(0, self.root.geometry, f"{widths[len(received)]}x860")

        drag_binding = self.root.bind("<Configure>", continue_drag, add="+")
        try:
            with patch.object(self.main.executor, "submit", wraps=self.main.executor.submit) as submit:
                self.root.geometry(f"{widths[0]}x860")
                self.spin(lambda: received == widths
                          and self.main.workspace_tabs.winfo_width() == widths[-1]
                          and self.main.workspace_tabs.winfo_height() == self.root.winfo_height())
                self.assertEqual(configured[-1], widths[-1])
                self.assertLess(len(configured), len(widths) // 2,
                                "连续拖宽时仍逐次重排全部控件。")
                for received_widths in (toolbar_widths, host_widths):
                    self.assertEqual(received_widths[-1], widths[-1])
                    self.assertLess(len(received_widths), len(widths) // 2)
                self.assertEqual(asdict(model), original)
                self.assertIs(editor._photo, photo)
                submit.assert_not_called()
            self.assert_window_stays(lambda: self.main.workspace_tabs.select(self.main.main_page))
        finally:
            self.root.unbind("<Configure>", drag_binding)
            self.main.workspace_tabs.unbind("<Configure>", binding)

    def test_width_drag_still_coalesces_when_configure_exceeds_the_timer_interval(self):
        def busy_paint(event):
            if event.widget is self.root and 1120 <= event.width <= 1320:
                time.sleep(.033)
        binding = self.root.bind("<Configure>", busy_paint, add="+")
        try:
            self.test_width_drag_coalesces_layout_without_changing_preview_or_edits()
        finally:
            self.root.unbind("<Configure>", binding)

    def test_drag_bounds_pending_sizes_even_when_the_clock_has_not_advanced(self):
        self.root.deiconify()
        self.spin(lambda: self.main._resize_after is None
                  and self.main._workspace_size == (self.root.winfo_width(), self.root.winfo_height()))
        width, height = self.main._workspace_size
        with patch.object(self.main, "_layout_workspace", wraps=self.main._layout_workspace) as layout:
            for offset in (12, 12, 24):
                self.main._resize_workspace(SimpleNamespace(widget=self.root, width=width + offset, height=height))
            layout.assert_not_called()
            pending = self.main._resize_after
            self.assertIsNotNone(pending)
            self.main._resize_workspace(SimpleNamespace(widget=self.root, width=width + 36, height=height))
            layout.assert_called_once_with()
            self.assertIsNone(self.main._resize_after)
            self.assertNotIn(pending, self.root.tk.call("after", "info"))

    def test_close_cancels_pending_window_layout(self):
        self.root.deiconify()
        self.editor()
        self.spin(lambda: self.main._resize_after is None
                  and self.main._workspace_size == (self.root.winfo_width(), self.root.winfo_height()))
        # Schedule synchronously: update() could already run the frame timer,
        # leaving no pending work for this cancellation test to inspect.
        self.main._resize_workspace(SimpleNamespace(widget=self.root,
            width=self.root.winfo_width() + 1, height=self.root.winfo_height()))
        pending = self.main._resize_after
        self.assertIsNotNone(pending)
        with patch.object(self.root, "after_cancel", wraps=self.root.after_cancel) as cancel:
            self.main._close()
        cancel.assert_any_call(pending)
        self.assertIsNone(self.main._resize_after)
        self.assertTrue(self.main.closed)

    def test_paced_drag_updates_the_document_before_mouse_release(self):
        self.root.maxsize(2000, 1400)
        self.root.geometry("1050x780+80+60")
        self.root.deiconify()
        self.spin(lambda: self.main.workspace_tabs.winfo_width() == 1050)
        original = self.main.editor
        widths = list(range(1060, 1241, 10))
        live = []
        issued = []
        def request_size(index):
            issued.append(widths[index])
            self.root.geometry(f"{widths[index]}x780")
            if index + 1 < len(widths):
                self.root.after(12, request_size, index + 1)
        def painted(event):
            if issued and len(issued) < len(widths) and event.width > 1050:
                live.append(event.width)
        binding = self.main.workspace_tabs.bind("<Configure>", painted, add="+")
        try:
            request_size(0)
            self.spin(lambda: self.main.workspace_tabs.winfo_width() == widths[-1])
            self.assertTrue(live, "拖动期间正文始终停在初始宽度")
            self.assertEqual(self.main._workspace_size, (widths[-1], 780))
            self.assertIs(self.main._active_editor(), original)
        finally:
            self.main.workspace_tabs.unbind("<Configure>", binding)

    def test_repair_and_preview_waits_for_confirmation_and_is_undoable(self):
        editor = self.editor()
        draft = self.load_sample(editor)
        draft.entries[1].pdf_page = None
        editor._refresh(0)
        editor.preview_page.set("3")
        editor.show_page()
        self.spin(lambda: editor._displayed_page == 3)
        before = self.pdf.read_bytes()
        with patch.object(self.main, "write_workspace_plan") as write:
            self.assertEqual(editor.write_pdf_button.cget("text"), "补全并预览写入…")
            editor.write_pdf_button.invoke()
            self.spin(lambda: editor._write_sheet is not None)
            self.assertEqual(draft.entries[1].pdf_page, 2)
            self.assertIn("补全了 1 项", editor.status.get())
            self.assertFalse(draft.entries[1].confirmed)
            self.spin(lambda: editor._displayed_page == 1 and editor._photo is not None)
            self.assertEqual(editor._displayed_token, editor._render_token)
            sheet = editor._write_sheet
            self.assertEqual(sheet.grid_slaves(row=0, column=0)[0].cget("text"), f"仅当前书　{self.pdf.name}")
            self.assertEqual(sheet.repair_button.cget("text"), "查看补全 1 项")
            sheet.repair_button.invoke()
            self.spin(lambda: editor._displayed_page == 2)
            self.assertEqual(editor._index(), 1)
            self.assertEqual(sheet.repair_button.cget("text"), "返回原处")
            sheet.repair_button.invoke()
            self.spin(lambda: editor._displayed_page == 1)
            self.assertEqual(editor._index(), 0)
            self.assertIs(sheet, editor._write_sheet)
            editor._write_sheet.cancel_button.invoke()
            editor.undo()
            self.assertIsNone(editor.draft.entries[1].pdf_page)
            write.assert_not_called()
        self.assertEqual(before, self.pdf.read_bytes())

    def test_target_suggestion_also_works_from_normal_outline_and_after_viewing_the_source(self):
        self.root.geometry("1100x800")
        self.root.deiconify()
        editor = self.editor()
        editor.auto_save.set(False)
        editor.draft = Draft(self.pdf, 4, [
            DraftEntry(1, "Chapter A", 1, 2),
            DraftEntry(1, "Chapter B", 2, None, source_page=1),
            DraftEntry(1, "Chapter C", 3, 4),
        ], [1], {"offset": 1}, "合成目录", [])
        original = self.pdf.read_bytes()
        editor._refresh(1)
        def candidate_ready():
            return editor._displayed_page == 3 and editor._use_page_button.winfo_ismapped()
        self.spin(candidate_ready)
        self.assertIn("候选", editor.preview_status.get())
        self.assertLessEqual(editor._photo.width(), editor.canvas.winfo_width())
        self.assertEqual(editor.canvas.xview(), (0.0, 1.0))
        self.assertTrue(editor._target_button.instate(["selected"]))
        editor.confirm_selected()
        self.spin(lambda: editor.repair_targets_button.winfo_ismapped() and candidate_ready())
        self.assertIsNone(editor.draft.entries[1].pdf_page)
        self.assertGreaterEqual(editor.repair_targets_button.winfo_rooty(),
                                editor.canvas.winfo_rooty() + editor.canvas.winfo_height())
        editor._source_button.invoke()
        self.spin(lambda: editor._displayed_page == 1 and not editor._use_page_button.winfo_ismapped())
        editor._target_button.invoke()
        self.spin(candidate_ready)
        editor.tree.selection_add("2")
        self.spin(lambda: not editor._use_page_button.winfo_ismapped())
        editor.tree.selection_set("1")
        self.spin(candidate_ready)
        self.assertIsNone(editor.draft.entries[1].pdf_page)
        editor._use_page_button.invoke()
        self.spin(lambda: not editor.repair_targets_button.winfo_ismapped())
        self.assertEqual(editor.draft.entries[1].pdf_page, 3)
        self.assertFalse(editor.draft.entries[1].confirmed)
        editor.undo()
        self.assertIsNone(editor.draft.entries[1].pdf_page)
        self.assertEqual(self.pdf.read_bytes(), original)

    def test_issue_lane_preserves_category_exposes_other_blockers_and_only_suggests_a_page(self):
        self.root.geometry("1100x800")
        self.root.deiconify()
        editor = self.editor()
        editor.auto_save.set(False)
        editor.draft = Draft(self.pdf, 4, [
            DraftEntry(1, "Chapter A", 1, 2, "高"),
            DraftEntry(1, "Chapter B", 2, None, "低"),
            DraftEntry(1, "Chapter C", 3, 4, "高"),
            DraftEntry(1, "Appendix", None, None, "低"),
        ], [1], {"offset": 1}, "合成目录", [])
        editor._refresh(1)
        editor.search_text.set("Chapter")
        editor.filter_mode.set("低可信")
        editor._filter_changed()
        original = self.pdf.read_bytes()
        self.assertEqual(editor.tree.selection(), ("1",))
        editor.lane_button.invoke()
        self.spin(lambda: editor._displayed_page == 3 and editor._use_page_button.winfo_ismapped())
        self.assertEqual(editor._visible_indices, {1})
        self.assertIn("筛选外需修正 1", editor.summary.get())
        self.assertIn("返回筛选", editor.lane_button.cget("text"))
        self.assertIsNone(editor.draft.entries[1].pdf_page)
        editor.preview_page.set("2")
        editor._use_page_button.invoke()
        self.assertIsNone(editor.draft.entries[1].pdf_page)
        editor.preview_page.set("3")
        editor.lane_button.invoke()
        self.assertEqual((editor.search_text.get(), editor.filter_mode.get()), ("Chapter", "低可信"))
        self.assertEqual(editor.tree.selection(), ("1",))
        self.assertFalse(editor.source_compare.get())
        editor.lane_button.invoke()
        self.spin(lambda: editor._displayed_page == 3 and editor._use_page_button.winfo_ismapped())
        editor._use_page_button.invoke()
        self.assertEqual(editor.draft.entries[1].pdf_page, 3)
        self.assertFalse(editor.draft.entries[1].confirmed)
        editor.undo()
        self.assertIsNone(editor.draft.entries[1].pdf_page)
        self.assertEqual(self.pdf.read_bytes(), original)

    def test_unresolved_destination_stops_before_write_and_selects_the_row(self):
        editor = self.editor()
        draft = self.load_sample(editor)
        draft.entries[1].pdf_page = draft.entries[1].printed_page = None
        editor._refresh(0)
        with patch.object(self.main, "write_workspace_plan") as write:
            editor.write_pdf_button.invoke()
            self.spin(lambda: not editor.busy)
            self.assertIn("剩余 1 项", editor.status.get())
            self.assertEqual(editor.tree.selection(), ("1",))
            self.assertIsNone(editor._write_sheet)
            write.assert_not_called()

    def test_review_writes_only_current_pdf_and_keeps_json_and_selection(self):
        pdf = self.folder / "单书写入.pdf"
        pdf.write_bytes(self.pdf.read_bytes())
        toc = pdf.with_suffix(".json")
        encoded = json.dumps({"version": 1, "bookmarks": [
            {"title": "Overview", "pdf_page": 1, "children": [{"title": "Details", "pdf_page": 3}]}]}).encode()
        toc.write_bytes(encoded)
        self.main.backup.set(False)
        self.main.clear_cache.set(False)
        self.main.delete_toc.set(True)  # The batch cleanup policy must never delete this source.
        self.main._handle_drop_paths([self.pdf])
        editor = self.main.editor
        self.assertTrue(editor._handle_drop_paths([pdf, toc]))
        self.spin(lambda: editor.draft is not None and not editor.busy)
        self.assertFalse(any(row.confirmed for row in editor.draft.entries))
        editor.tree.selection_set("1")
        editor.tree.focus("1")
        self.root.update()
        self.assertTrue(editor.save_draft(report=False))
        saved = editor.store.load(pdf)
        editor._source_expanded = True
        editor._show_json_location.set(True)
        editor._apply_focus_mode(persist=False)
        editor.write_pdf_button.invoke()
        self.spin(lambda: editor._write_sheet is not None)
        self.assertFalse(editor._footer.winfo_manager())
        self.assertFalse(editor.source_tabs.winfo_manager())
        self.assertFalse(editor._focus_save_options.winfo_manager())
        editor._write_sheet.cancel_button.invoke()
        self.assertEqual(editor._footer.winfo_manager(), "pack")
        self.assertEqual(editor.source_tabs.winfo_manager(), "pack")
        self.assertEqual(editor._focus_save_options.winfo_manager(), "pack")
        self.assertEqual(pdf.read_bytes(), self.pdf.read_bytes())
        editor.write_pdf_button.invoke()
        self.spin(lambda: editor._write_sheet is not None)
        editor._write_sheet.confirm_button.invoke()
        self.spin(lambda: not editor.busy and "已原地写入" in editor.status.get())
        with pymupdf.open(pdf) as document:
            self.assertEqual(document.get_toc(), [[1, "Overview", 1], [2, "Details", 3]])
        self.assertFalse(any(row.confirmed for row in editor.draft.entries))
        shelf = self.main.book_workspace
        shelf.show()
        self.assertEqual(shelf.tree.set(str(editor._book_id), "state"), "已写入")
        self.assertIs(self.main._active_editor(), editor)
        self.assertEqual(editor.tree.selection(), ("1",))
        self.assertEqual(toc.read_bytes(), encoded)
        self.assertEqual(editor.store.load(pdf), saved)
        self.assertTrue(editor.save_draft(report=False))
        self.assertTrue(editor.restore_draft())
        self.assertEqual(editor.tree.selection(), ("1",))
        self.assertEqual([entry.pdf_page for entry in editor.draft.entries], [1, 3])
        self.assertFalse(pdf.with_suffix(".toc.json").exists())
        self.assertEqual([item["pdf_path"] for item in self.main.items.values()], [self.pdf])
        self.assertEqual(self.main.book_workspace.db.execute(
            "SELECT writing FROM book_steps WHERE book_id=?", (editor._book_id,)).fetchone()[0], "已写入")
        self.main.existing.set("跳过已有书签（默认）")
        editor.write_pdf_button.invoke()
        self.spin(lambda: editor._write_sheet is not None)
        self.assertTrue(editor._write_sheet.confirm_button.instate(["disabled"]))
        editor._write_sheet.replace_toggle.invoke()
        self.assertFalse(editor._write_sheet.confirm_button.instate(["disabled"]))
        editor._write_sheet.cancel_button.invoke()

        self.main.open_write_queue()
        self.main.delete_toc.set(False)

        def preview_current_book():
            record = self.main._record(pdf, toc)
            record.update(plan=bookmarks_gui.inspect_pdf(pdf, toc), ready=True, checked=True)
            self.main._replace_items([record])

        self.main.existing.set("跳过已有书签（默认）")
        preview_current_book()
        before_skip = pdf.read_bytes()
        with patch.object(toc_editor.messagebox, "showinfo") as popup, patch.object(toc_editor.messagebox, "askyesno") as confirm:
            self.main._write()
        popup.assert_not_called()
        confirm.assert_not_called()
        self.assertIn("1 本均已有书签", self.main.status.get())
        self.assertEqual(pdf.read_bytes(), before_skip)
        self.main.existing.set("替换已有书签")
        preview_current_book()
        self.main._write()
        self.spin(lambda: not self.main.busy)
        self.assertIn("已写入 1 本", self.main.status.get())
        self.assertTrue(editor.save_draft(report=False))
        self.assertTrue(editor.restore_draft())
        self.assertEqual(editor.tree.selection(), ("1",))
        self.assertEqual(toc.read_bytes(), encoded)

    def test_saved_write_options_and_one_book_exception_while_confirmation_open(self):
        pdf = self.folder / "已有书签.pdf"
        with pymupdf.open(self.pdf) as document:
            document.set_toc([[1, "原有章节", 1]])
            document.save(pdf)
        original = pdf.read_bytes()
        toc = pdf.with_suffix(".toc.json")
        toc.write_text(json.dumps({"version": 1, "bookmarks": [{"title": "新章节", "pdf_page": 3}]}), encoding="utf-8")
        cache = self.folder / "jasminum-outline.json"
        cache.write_text("{}", encoding="utf-8")
        self.main.backup_dir.set(str(self.folder / "自定义备份"))
        editor = self.editor()
        editor._handle_drop_paths([pdf, toc])
        self.spin(lambda: editor.draft is not None and not editor.busy)
        editor.write_pdf_button.invoke()
        self.spin(lambda: editor._write_sheet is not None)
        sheet = editor._write_sheet
        self.assertTrue(sheet.options_button.instate(["selected"]))
        old, new = (label.cget("text") for label, _tip in sheet._change_labels)
        self.assertIn("原有章节", old)
        self.assertIn("PDF 第 3 页", new)
        self.assertIn("新章节", new)
        self.assertIn("变化 1 处", sheet.summary.cget("text"))
        self.assertTrue(sheet.confirm_button.instate(["disabled"]))
        sheet.replace_toggle.invoke()
        self.main._show_recognition_settings("writing")
        host = self.main.recognition_settings
        host.page.write_cache.set(True)
        self.main.open_write_queue()
        self.main.backup.set(False)
        self.main._open_global_settings()
        self.assertFalse(host.page.write_backup.get())
        self.assertTrue(host.page.write_cache.get())
        host.page.save_button.invoke()
        self.main._select_workspace(self.main.editor_page)
        self.assertIs(editor._write_sheet, sheet)
        self.assertTrue(sheet.replace.get())
        self.assertTrue(sheet.cache.get())
        self.assertFalse(sheet.backup.get())
        self.assertIn("将覆盖原书签，不备份", sheet.summary.cget("text"))
        self.assertEqual(self.main.current_write_options()["existing"], "skip")
        self.assertEqual(pdf.read_bytes(), original)
        self.assertTrue(cache.exists())
        self.main.existing.set("替换已有书签")
        self.main.existing.set("跳过已有书签（默认）")
        self.assertTrue(sheet.replace.get())  # An explicit choice in this sheet stays attached to this book.

        # Change the persisted backup default while the same write sheet is open.
        self.main._show_recognition_settings("writing")
        host.page.write_backup.set(True)
        with patch.object(self.main, "_invalidate", wraps=self.main._invalidate) as invalidate:
            host.page.save_button.invoke()
            invalidate.assert_called_once()
        self.assertIn("写入前备份", str(sheet.summary.cget("text")))
        backup_variable = weakref.ref(sheet.backup)
        sheet.confirm_button.invoke()
        self.assertIsNone(backup_variable())
        self.spin(lambda: not editor.busy)
        with pymupdf.open(pdf) as document:
            self.assertEqual(document.get_toc(), [[1, "新章节", 3]])
        backups = list((self.folder / "自定义备份").glob("*.pdf"))
        self.assertEqual([path.read_bytes() for path in backups], [original])
        self.assertFalse(cache.exists())
        self.assertTrue(toc.exists())
        self.assertEqual(gui_support.load_settings(self.settings)["existing"], "skip")
        editor.write_pdf_button.invoke()
        self.spin(lambda: editor._write_sheet is not None)
        self.assertTrue(editor._write_sheet.confirm_button.instate(["disabled"]))
        editor._write_sheet.cancel_button.invoke()
        self.main._show_recognition_settings("writing")
        with patch.object(self.main, "_invalidate") as invalidate:
            host.page.save_button.invoke()
            invalidate.assert_not_called()

    def test_write_preview_rejects_unconfirmed_or_changed_directory(self):
        editor = self.editor()
        draft = self.load_sample(editor)
        editor.recognition_profile.require_confirmation = True
        editor.recognition_defaults_changed()
        self.assertEqual(editor.next_pending_button.cget("text"), "下一待核对")
        editor.preview_current_write()
        self.assertIsNone(editor._write_sheet)
        self.assertIn("尚未确认", editor.save_problem.get())
        self.assertEqual(editor.tree.selection(), ("1",))
        self.assertEqual(self.errors, [])
        editor.confirm_all()
        editor.preview_current_write()
        self.spin(lambda: editor._write_sheet is not None)
        draft.entries[0].title = "新标题"
        editor._refresh(selected=0)
        editor._write_sheet.confirm_button.invoke()
        self.assertIsNone(editor._write_sheet)
        self.assertIn("重新预览", editor.save_problem.get())
        self.assertFalse(editor.busy)

    def test_save_json_button_exports_valid_mixed_rows_without_extra_dialog(self):
        editor = self.editor()
        draft = self.load_sample(editor)
        original = deepcopy(draft.entries)
        folder = self.folder / "输出"
        folder.mkdir()
        editor.save_dir.set(str(folder))
        editor.save_mode.set("custom")
        target = folder / self.pdf.with_suffix(".toc.json").name
        self.assertFalse(editor.review_progress.winfo_manager())
        self.assertFalse(editor.shortcut_hint.winfo_manager())
        self.assertNotIn("confirmed", editor.tree.cget("displaycolumns"))
        self.assertEqual(editor.next_pending_button.cget("text"), "下一疑点")
        with patch.object(toc_editor.messagebox, "askyesno", side_effect=AssertionError("重复的保存确认")):
            editor.save_json_button.invoke()
            self.spin(lambda: editor._loaded_json == target and not editor.busy)
        self.assertEqual([r["pdf_page"] for r in bookmarks_gui.inspect_pdf(self.pdf, target).preview], [1, 2])
        self.assertEqual(draft.entries, original)
        self.assertEqual(self.errors, [])

    def test_hidden_output_blocker_is_selected_without_a_modal_or_partial_output(self):
        editor = self.editor()
        draft = self.load_sample(editor)
        draft.entries[1].pdf_page = None
        editor._refresh(0)
        editor.search_text.set("第一章")
        editor._filter_changed()
        self.assertFalse(editor.tree.exists("1"))
        editor.preview_current_write()
        self.assertIsNone(editor._write_sheet)
        self.assertEqual(editor.tree.selection(), ("1",))
        self.assertIn("目标页未知", editor.save_problem.get())
        self.assertEqual(self.errors, [])
        self.assertFalse(editor.busy)

    def test_theme_switch_from_either_page_preserves_work_and_saves_preference(self):
        editor = self.editor()
        model = self.load_sample(editor)
        original, photo = deepcopy(asdict(model)), editor._photo
        editor.title.set("正在编辑的标题")
        editor._cancel_edit_timer()

        self.assertIs(editor.theme_var, self.main.theme)
        geometry = self.root.geometry()
        for page, label, mode in ((self.main.main_page, "夜间模式", "dark"),
                                  (self.main.editor_page, "护眼模式", "eye_care"),
                                  (self.main.editor_page, "日间模式", "light")):
            self.main.workspace_tabs.select(page)
            self.main.theme_menu.invoke(label)
            self.root.update()
            self.assertEqual(self.main.theme.get(), mode)
            self.assertEqual(ttk.Style(self.root).theme_use(), "pdf_" + mode)
            self.assertEqual(gui_support.load_settings(self.settings)["theme"], mode)
            self.assertEqual(asdict(model), original)
            self.assertEqual(editor.title.get(), "正在编辑的标题")
            self.assertIs(editor._photo, photo)
            self.assertEqual(self.root.geometry(), geometry)

    def test_editor_save_controls_remain_visible_at_minimum_size_in_both_themes(self):
        self.root.maxsize(2000, 1400)
        self.root.geometry("1000x760+80+60")
        self.root.deiconify()
        editor = self.editor()
        self.load_sample(editor)
        for mode in ("light", "dark", "eye_care"):
            self.main.theme.set(mode)
            self.main._set_theme()
            self.spin(lambda: self.main.workspace_tabs.winfo_height() == self.root.winfo_height())
            self.root.update()
            ribbon = editor.source_toggle.master.grid_slaves(row=0, column=0)[0]
            artwork = self.root._pdf_control_images["pdf_" + mode]["bookmark"]
            self.assertTrue(ribbon.winfo_ismapped())
            self.assertGreaterEqual(ribbon.winfo_width(), artwork.width())
            self.assertGreaterEqual(ribbon.winfo_height(), artwork.height())
            for button in editor._controls:
                if isinstance(button, ttk.Button) and button.cget("text") in (
                        "预览写入…", "保存 JSON", "下一疑点"):
                    self.assertTrue(button.winfo_ismapped())
                    self.assertGreaterEqual(button.winfo_rootx(), self.root.winfo_rootx())
                    self.assertGreaterEqual(button.winfo_rooty(), self.root.winfo_rooty())
                    self.assertLessEqual(button.winfo_rootx() + button.winfo_width(),
                                         self.root.winfo_rootx() + self.root.winfo_width())
                    self.assertLessEqual(button.winfo_rooty() + button.winfo_height(),
                                         self.root.winfo_rooty() + self.root.winfo_height())

    def test_maximized_and_restored_workspace_stay_in_place_while_switching_tabs(self):
        self.root.maxsize(2000, 1400)
        self.root.deiconify()
        self.root.geometry("1100x860+80+60")
        self.root.update()
        self.editor()
        try:
            for state in ("zoomed", "normal"):
                with self.subTest(state=state):
                    self.root.state(state)
                    self.root.update()
                    self.assertEqual(self.root.state(), state)
                    for _ in range(3):
                        self.assert_window_stays(lambda: self.main.workspace_tabs.select(self.main.main_page))
                        self.assert_window_stays(lambda: self.main.workspace_tabs.select(self.main.editor_page))
        finally:
            self.root.state("normal")
            self.root.update()

    def test_ending_book_returns_to_empty_workbench_without_destroying_root(self):
        self.root.maxsize(2000, 1400)
        self.root.deiconify()
        self.root.geometry("1100x860+80+60")
        editor = self.editor()
        self.assert_window_stays(editor.close)
        self.assertTrue(editor.closed)
        self.assertFalse(editor.window.winfo_exists())
        self.assertTrue(self.root.winfo_exists())
        self.assertFalse(self.main.closed)
        self.assertEqual(self.main.workspace_tabs.select(), str(self.main.editor_page))
        self.assertEqual(self.main.editor.pdf.get(), "")
        self.assert_window_stays(self.main._open_editor)
        self.assertIsNot(self.main.editor, editor)
        self.assertEqual(self.main.workspace_tabs.select(), str(self.main.editor_page))

    def test_selecting_tab_after_editor_close_creates_a_new_frame(self):
        previous = self.editor()
        previous.close()
        self.root.update()
        self.main.workspace_tabs.select(self.main.editor_page)
        self.spin(lambda: self.main.editor is not previous and self.main.editor is not None)
        self.assertFalse(self.main.editor.closed)
        self.assertIs(self.main.editor.window.winfo_toplevel(), self.root)

    def test_standalone_editor_api_still_opens_a_toplevel(self):
        editor = toc_editor.open_editor(self.root, self.main.executor, self.pdf,
                                        draft_dir=self.folder / "独立窗口草稿")
        self.extra_editors.append(editor)
        self.root.update()
        self.assertIsInstance(editor.window, tk.Toplevel)
        self.assertIs(editor.window.master, self.root)
        editor.close()
        self.assertTrue(self.root.winfo_exists())

    def test_main_close_waits_for_in_progress_editor_json_save(self):
        editor = self.editor()
        editor.busy, editor._active_action = True, "saved"
        with patch.object(toc_editor.messagebox, "showinfo") as blocked:
            self.main._close()
        blocked.assert_called_once()
        self.assertFalse(self.main.closed)
        self.assertFalse(editor.closed)
        self.assertTrue(self.root.winfo_exists())
        editor.busy, editor._active_action = False, None

    def test_main_close_respects_cancel_then_closes_both_pages_without_new_settings_keys(self):
        editor = self.editor()
        self.load_sample(editor)
        editor.level.set("未填完")
        editor._cancel_edit_timer()
        with patch.object(toc_editor.messagebox, "askyesnocancel", return_value=None) as decision:
            self.main._close()
        decision.assert_called_once()
        self.assertFalse(editor.closed)
        self.assertFalse(self.main.closed)
        self.assertTrue(self.root.winfo_exists())
        self.assertEqual(editor.level.get(), "未填完")
        with patch.object(toc_editor.messagebox, "askyesnocancel", return_value=False):
            self.main._close()
        self.assertTrue(editor.closed)
        self.assertTrue(self.main.closed)
        with self.assertRaises(tk.TclError):
            self.root.winfo_exists()
        self.assertEqual(set(gui_support.load_settings(self.settings)), set(gui_support.SETTINGS_DEFAULTS))

    def test_editor_shortcuts_reach_entry_and_tree_but_leave_main_inputs_alone(self):
        def entries(widget):
            for child in widget.winfo_children():
                if isinstance(child, ttk.Entry):
                    yield child
                yield from entries(child)

        with patch.object(toc_editor.TocEditor, "undo") as undo, \
                patch.object(toc_editor.TocEditor, "redo") as redo, \
                patch.object(toc_editor.TocEditor, "save_draft") as save:
            editor = self.editor()
            self.load_sample(editor)
            editor._fields_toggle.invoke()
            self.root.deiconify()
            self.root.geometry("1240x930+32000+32000")
            self.root.update()
            title_input = next(child for child in entries(editor.window)
                               if child.cget("textvariable") == str(editor.title))
            main_input = next(child for child in entries(self.main.main_page)
                              if child.cget("textvariable") == str(self.main.pdf))
            for widget in (title_input, editor.tree):
                widget.focus_force()
                self.root.update()
                for key in ("<Control-z>", "<Control-y>", "<Control-s>"):
                    widget.event_generate(key)
                self.root.update()
            self.assertEqual((undo.call_count, redo.call_count, save.call_count), (2, 2, 2))
            self.main.workspace_tabs.select(self.main.main_page)
            self.root.update()
            main_input.focus_force()
            self.root.update()
            for key in ("<Control-z>", "<Control-y>", "<Control-s>"):
                main_input.event_generate(key)
            self.root.update()
            self.assertEqual((undo.call_count, redo.call_count, save.call_count), (2, 2, 2))

    def test_root_drop_registers_multiple_books_without_changing_editor_or_write_queue(self):
        editor = self.editor()
        other = self.folder / "第二本 带空格.pdf"
        other.write_bytes(self.pdf.read_bytes())
        original_inputs = (self.main.mode.get(), self.main.pdf.get(), list(self.main.drop_paths))
        event = SimpleNamespace(data=self.root.tk.call("list", str(other)), widget=self.root)
        self.assertEqual(self.main._on_drop(event), COPY)
        self.assertEqual(Path(editor.pdf.get()), other)
        self.assertEqual((self.main.mode.get(), self.main.pdf.get(), self.main.drop_paths), original_inputs)
        multiple = SimpleNamespace(data=self.root.tk.call("list", str(self.pdf), str(other)), widget=self.root)
        self.assertEqual(self.main._on_drop(multiple), COPY)
        self.assertIs(self.main.book_workspace, editor.book_workspace)
        self.assertEqual({Path(r[0]) for r in self.main.book_workspace.db.execute("SELECT pdf FROM books")},
                         {self.pdf, other})
        self.assertEqual(Path(editor.pdf.get()), other)
        self.assertEqual((self.main.mode.get(), self.main.pdf.get(), self.main.drop_paths), original_inputs)
        self.main.view_menu.invoke("批量写入…")
        self.root.update()
        self.assertEqual(self.main.workspace_tabs.select(), str(self.main.main_page))
        self.assertEqual(self.main.book_dock.mode, "inset")
        self.assertEqual(self.main._on_drop(event), COPY)
        self.assertEqual({Path(path) for path in self.main.drop_paths}, {self.pdf, other})
        self.assertEqual(Path(editor.pdf.get()), other)

    def test_recognition_records_running_then_needs_review_without_writing(self):
        editor = self.editor()
        entered, release = threading.Event(), threading.Event()
        def generate(path, **options):
            entered.set()
            release.wait(timeout=5)
            return Draft(path, 4, [DraftEntry(1, "待核对", 1, 1, "低", "", False)],
                         [1], None, "本地识别", [])
        shelf = self.main.book_workspace
        with patch("toc_editor.generate_toc", side_effect=generate):
            editor.generate()
            try:
                self.spin(entered.is_set)
                shelf.show()
                self.root.update()
                iid = str(shelf.book_id(self.pdf))
                self.assertEqual(shelf.tree.item(iid, "values")[1], "识别中")
                self.main._select_workspace(self.main.main_page)
                self.assertEqual(self.main.workspace_tabs.select(), str(self.main.main_page))
            finally:
                release.set()
            self.spin(lambda: not editor.busy and editor.draft is not None)
        recorded = shelf.db.execute("SELECT review FROM book_steps WHERE book_id=?", (iid,)).fetchone()
        self.assertEqual(recorded["review"], "待校对")
        shelf.show()
        self.root.update()
        self.assertEqual(shelf.tree.item(iid, "values")[1], "待校对")
        self.assertTrue(editor.save_draft(report=False))
        self.assertFalse(editor.draft.entries[0].confirmed)
        editor.auto_save.set(False)
        editor.draft.entries[0].confirmed = True
        editor._refresh()
        self.root.update()
        self.assertEqual(shelf.tree.item(iid, "values")[1], "已校对")
        state = shelf.db.execute("SELECT review FROM book_steps WHERE book_id=?", (iid,)).fetchone()
        self.assertEqual(state[0], "待校对")
        self.assertFalse(self.pdf.with_suffix(".toc.json").exists())

    @staticmethod
    def exterior_panel_bounds(owner, side, width):
        x = owner.winfo_rootx() - width if side == "left" else owner.winfo_rootx() + owner.winfo_width()
        return x, owner.winfo_rooty() - 31, width, owner.winfo_height() + 32

    def assert_inset_aligned(self, dock):
        panel = dock.panel_parent
        self.assertEqual(dock.mode, "inset")
        self.assertEqual(panel.winfo_rooty(), dock.parent.winfo_rooty() + dock.top)
        self.assertEqual(panel.winfo_rooty() + panel.winfo_height(),
                         dock.parent.winfo_rooty() + dock.parent.winfo_height())
        left, right = (panel, dock.host) if dock.side == "left" else (dock.host, panel)
        self.assertEqual(left.winfo_rootx() + left.winfo_width(), right.winfo_rootx())
        self.assertEqual(dock.content.winfo_width(), dock.host.winfo_width())

    def test_sidebar_is_shared_docked_and_busy_drop_only_registers_books(self):
        monitor = patch("book_dock_win.exterior_bounds", side_effect=self.exterior_panel_bounds)
        monitor.start()
        self.addCleanup(monitor.stop)
        self.root.geometry("1100x800+400+60")
        self.root.deiconify()
        self.root.update()
        editor = self.editor()
        shelf = self.main.book_workspace
        self.main.library_button.invoke()
        self.root.update()
        self.assert_inset_aligned(shelf.dock)
        self.assertFalse(shelf.dock.prefer_exterior)
        shelf.layout_menu.invoke("优先贴靠窗外")
        self.root.update()
        self.assertEqual(shelf.dock.mode, "exterior")
        self.assertIsNot(shelf.window.winfo_toplevel(), self.root)
        self.assertIsNone(self.root.grab_current())
        expected = self.exterior_panel_bounds(self.root, "left", shelf.dock.panel_width())
        panel = shelf.dock.panel_parent
        self.assertEqual((panel.winfo_rooty(), panel.winfo_rooty() + panel.winfo_height()),
                         (expected[1], expected[1] + expected[3]))
        self.assertLessEqual(shelf.window.winfo_rootx() + shelf.window.winfo_width(),
                             self.main.book_dock.host.winfo_rootx())
        second = self.folder / "第二本.pdf"
        second.write_bytes(self.pdf.read_bytes())
        editor.busy = True
        try:
            event = SimpleNamespace(data=self.root.tk.call("list", str(second)), widget=editor.tree)
            self.assertEqual(editor._on_drop(event), COPY)
            self.assertEqual(Path(editor.pdf.get()), self.pdf)
        finally:
            editor.busy = False
        self.main._select_workspace(self.main.main_page)
        self.root.update()
        self.assertTrue(shelf.window.winfo_ismapped())
        self.assertIs(shelf, editor.book_workspace)
        shelf.switch_side()
        self.root.update()
        host = self.main.book_dock.host
        self.assertLessEqual(host.winfo_rootx() + host.winfo_width(), shelf.window.winfo_rootx())
        self.assertEqual(shelf.tree.item(str(shelf.book_id(second)), "values")[1], "已登记")
        shelf.tree.selection_set(str(shelf.book_id(second)))
        before_move = self.root.winfo_rootx(), self.root.winfo_rooty()
        self.root.geometry("1100x780+355+90")

        def follows_window():
            target = self.exterior_panel_bounds(self.root, "right", shelf.dock.panel_width())
            actual = panel.winfo_rootx(), panel.winfo_rooty(), panel.winfo_width(), panel.winfo_height()
            return (self.root.winfo_rootx(), self.root.winfo_rooty()) != before_move and actual == target

        self.spin(follows_window)
        self.assertEqual(shelf.tree.selection(), (str(shelf.book_id(second)),))
        shelf.open_book()
        self.root.update()
        self.assertEqual(Path(editor.pdf.get()), second)
        self.assertTrue(shelf.window.winfo_ismapped())
        shelf.hide()
        self.root.update()
        self.assertFalse(shelf.window.winfo_ismapped())
        self.assertEqual(host.winfo_width(), self.root.winfo_width())

    def test_saved_exterior_preference_and_selected_book_load_in_another_workspace(self):
        self.root.deiconify()
        self.root.update()
        shelf = self.main.book_workspace
        with patch("book_dock_win.exterior_bounds", return_value=None):
            shelf.add_paths([self.pdf], reveal=True)
            iid = str(shelf.book_id(self.pdf))
            shelf.switch_side()
            shelf.layout_menu.invoke("优先贴靠窗外")
            self.root.update()
            self.assert_inset_aligned(shelf.dock)
            shelf.hide()
            editor = toc_editor.open_editor(self.root, self.main.executor,
                                            draft_dir=self.settings.parent / "editor_drafts",
                                            recognition_profile=self.main.recognition_profile)
            self.extra_editors.append(editor)
            editor.book_workspace.show()
            self.root.update()
            restored = editor.book_workspace
            self.assertIsNot(restored.registry, shelf.registry)
            self.assertTrue(restored.dock.prefer_exterior)
            self.assertEqual(restored.dock.side, "right")
            self.assertEqual(restored.tree.selection(), (iid,))
            self.assertEqual(restored.tree.focus(), iid)
            self.assert_inset_aligned(restored.dock)

    def test_embedded_bookmarks_open_from_shelf_and_dropped_json_takes_priority(self):
        pdf = self.folder / "有书签.pdf"
        with pymupdf.open(self.pdf) as doc:
            doc.set_toc([[1, "Preface", 1], [2, "Methods", 3]])
            doc.save(pdf)
        before = pdf.read_bytes()
        editor = self.editor()
        editor.recognition_profile.default_view = "tree"
        shelf = self.main.book_workspace
        with patch("toc_editor.generate_toc", side_effect=AssertionError("unexpected recognition")):
            shelf.add_paths([pdf], reveal=True)
            shelf.open_book()
            self.spin(lambda: editor.draft is not None and editor.draft.pdf_path == pdf)
            self.assertEqual([(r.title, r.level, r.pdf_page) for r in editor.draft.entries],
                             [("Preface", 1, 1), ("Methods", 2, 3)])
            self.assertEqual(editor.view_mode.get(), "目录树")
            self.assertFalse(editor._book_rules.winfo_manager())
            editor.book_options_menu.invoke("本书识别规则")
            self.assertTrue(editor._book_rules.winfo_manager())
            self.assertFalse(any(row.confirmed for row in editor.draft.entries))
            custom = self.folder / "个人校订.json"
            custom.write_text(json.dumps({"version": 1, "bookmarks": [{"title": "校订本", "pdf_page": 2}]}),
                              encoding="utf-8")
            editor._handle_drop_paths([str(pdf), str(custom)])
            self.spin(lambda: editor._loaded_json == custom and not editor.busy)
            self.assertEqual(editor.draft.entries[0].title, "校订本")
            with patch.object(toc_editor.messagebox, "askyesno", return_value=False):
                editor.open_pdf_bookmarks()
                self.spin(lambda: editor._outline_request is None)
            self.assertEqual(editor.draft.entries[0].title, "校订本")
        self.assertEqual(pdf.read_bytes(), before)

    def test_drop_uses_text_and_page_labels_then_reopens_the_draft_without_recognition(self):
        pdf = self.folder / "Text only.pdf"
        with pymupdf.open() as doc:
            page = doc.new_page()
            page.insert_text((55, 60), "Contents")
            page.insert_text((55, 100), "Chapter 1 Foundations .......... 1")
            page.insert_text((55, 140), "Chapter 2 Methods .......... 2")
            doc.new_page()
            doc.new_page()
            doc.set_page_labels([{"startpage": 0, "style": "r"}, {"startpage": 1, "style": "D"}])
            doc.save(pdf)
        editor = self.editor()
        before = pdf.read_bytes()
        with patch("toc_generation._ocr_lines") as ocr, patch("vision_review.read_region") as remote:
            editor._handle_drop_paths([pdf])
            self.spin(lambda: editor._outline_request is None)
            self.assertIsNotNone(editor.draft, editor.status.get())
            self.assertEqual([e.pdf_page for e in editor.draft.entries], [1, 2, 3])
            editor.tree.selection_set("1")
            editor.tree.focus("1")
            editor._selected()
            editor.title.set("Edited chapter")
            editor.update_entry()
            self.assertTrue(editor.save_draft())
            self.assertTrue(editor.history.can_undo)
            editor._handle_drop_paths([self.pdf])
            self.spin(lambda: editor._outline_request is None)
            self.assertFalse(editor.history.can_undo)
            self.assertFalse(editor._entry_tokens)
            with patch("toc_editor.generate_toc") as generate:
                editor._handle_drop_paths([pdf])
                self.assertEqual(editor.draft.entries[1].title, "Edited chapter")
                self.assertEqual(editor.tree.selection(), ("1",))
                generate.assert_not_called()
            ocr.assert_not_called()
            remote.assert_not_called()
        self.assertEqual(pdf.read_bytes(), before)

    def test_late_bookmarks_cannot_replace_another_book(self):
        editor = self.editor()
        pdf = self.folder / "慢速书.pdf"
        with pymupdf.open(self.pdf) as doc:
            doc.set_toc([[1, "Old book only", 2]])
            doc.save(pdf)
        entered, release = threading.Event(), threading.Event()
        read = toc_editor.load_embedded_draft
        def delayed(path, *, cancel):
            if path == pdf:
                entered.set()
                release.wait(4)
                return read(path)
            return read(path, cancel=cancel)
        with patch("toc_editor.load_embedded_draft", side_effect=delayed):
            try:
                editor._handle_drop_paths([pdf])
                self.spin(entered.is_set)
                editor._handle_drop_paths([self.pdf])
                self.assertFalse(editor.busy)
            finally:
                release.set()
            self.spin(lambda: editor._outline_request is None)
        self.assertEqual(Path(editor.pdf.get()), self.pdf)
        self.assertIsNone(editor.draft)

    def test_book_status_layout_preserves_selection_and_keeps_a_failed_write_visible(self):
        self.root.geometry("1100x800")
        self.root.deiconify()
        shelf = self.main.book_workspace
        shelf.show()
        shelf.dock._set_width(170)
        other = self.folder / "数学_1994_分岔.pdf"
        other.write_bytes(self.pdf.read_bytes())
        self.assertTrue(shelf.add_paths([self.pdf, other]))
        a, b = map(shelf.book_id, (self.pdf, other))
        ids = (str(a), str(b))
        shelf.tree.selection_set(ids)
        shelf.set_current_book(a)
        shelf.review_progress(a, "已校对")
        shelf.mark(self.pdf, "writing", "写入失败", book_id=a)
        self.spin(lambda: shelf._compact_list and shelf.tree.set(str(a), "state") == "写入失败")
        for theme in ("light", "dark", "eye_care"):
            self.main.theme.set(theme)
            self.main._set_theme()
            self.root.update()
            self.assertEqual(shelf.tree.selection(), ids)
            self.assertIn("active_book", shelf.tree.item(str(a), "tags"))
            self.assertIn("book_error", shelf.tree.item(str(a), "tags"))
            self.assertIn("book_neutral", shelf.tree.item(str(b), "tags"))
            self.assertEqual(shelf._selection_action.cget("text"), "识别 2 本")
            self.spin(lambda: shelf.tree.item(str(b), "text") == "分岔")
            self.assertEqual(shelf.tree.set(str(b), "state"), "已登记")
            for iid in ids:
                title = shelf.tree.bbox(iid, "#0")
                state = shelf.tree.bbox(iid, "state")
                self.assertEqual(title[1::2], state[1::2])
                self.assertLessEqual(title[0] + title[2], state[0])
                self.assertLessEqual(state[0] + state[2], shelf.tree.winfo_width())
                font = shelf._current_font if iid == str(a) else shelf._book_font
                text = shelf.tree.item(iid, "text")
                self.assertNotIn("\n", text)
                self.assertLessEqual(font.measure(text), title[2] - 8)
                self.assertLessEqual(font.measure(shelf.tree.set(iid, "state")) + shelf._icon_width, state[2] - 8)
        shelf._focus_search()
        shelf._shelf_scope.set("失败")
        shelf._apply_search()
        self.assertEqual(shelf.tree.get_children(), (str(a),))
        self.assertEqual(shelf.tree.selection(), (str(a),))
        with shelf.db as db:
            db.execute("UPDATE books SET status='已中断，可重试' WHERE id=?", (b,))
        shelf.refresh()
        self.assertEqual(shelf.tree.get_children(), ids)
        self.assertEqual(shelf.tree.set(str(b), "state"), "已中断")
        self.assertIn("book_error", shelf.tree.item(str(b), "tags"))
        self.assertEqual(shelf.tree.selection(), (str(a),))

    def test_live_review_does_not_hide_verified_write_in_finished_scope(self):
        shelf = self.main.book_workspace
        self.assertTrue(shelf.add_paths([self.pdf], reveal=True))
        book = shelf.book_id(self.pdf)
        shelf.review_progress(book, "校对中")
        shelf.mark(self.pdf, "writing", "写入中", book_id=book, active=True)
        shelf.refresh()
        self.assertEqual(shelf.tree.set(str(book), "state"), "写入中")
        shelf.mark(self.pdf, "writing", "已写入", book_id=book)
        shelf.refresh()
        self.assertEqual(shelf.tree.set(str(book), "state"), "已写入")
        shelf._focus_search()
        shelf._shelf_scope.set("已完成")
        shelf._apply_search()
        self.assertEqual(shelf.tree.get_children(), (str(book),))
        shelf._close_search()
        shelf.mark(self.pdf, "review", "识别中", book_id=book, active=True)
        shelf.refresh()
        self.assertEqual(shelf.tree.set(str(book), "state"), "识别中")

    def test_shelf_relinked_json_supersedes_cached_review_of_previous_json(self):
        from editor_session import snapshot_state
        from session_cache import pdf_identity
        previous = self.folder / "初校.json"
        current = self.folder / "修订.json"
        for path, title in ((previous, "原目录"), (current, "新目录")):
            path.write_text(json.dumps({"version": 1, "bookmarks": [{"title": title, "pdf_page": 2}]}),
                            encoding="utf-8")
        shelf = self.main.book_workspace
        shelf.show()
        book, = shelf.register([(self.pdf, previous)])
        draft = Draft(self.pdf, 4, [DraftEntry(1, "原目录", 1, 2, "高", "", False)], [1], None, "目录", [])
        result = {"identity": pdf_identity(self.pdf), "toc": str(previous), "toc_identity": pdf_identity(previous),
                  "draft": snapshot_state(draft), "pages": []}
        with shelf.db:
            shelf.db.execute("UPDATE books SET result=?,status='待校对' WHERE id=?", (json.dumps(result), book))
        self.assertEqual(shelf.register([(self.pdf, current)]), [book])
        shelf.refresh()
        shelf.tree.selection_set(str(book))
        editor = self.main.editor
        with patch("vision_review.read_region") as remote:
            shelf.open_book()
            self.spin(lambda: editor.draft is not None and not editor.busy)
            self.assertEqual(editor.draft.entries[0].title, "新目录")
            self.assertEqual(editor._loaded_json, current)
            remote.assert_not_called()
        self.assertEqual(shelf.catalog_path(self.pdf, book), current)
        cached = shelf.db.execute("SELECT result FROM books WHERE id=?", (book,)).fetchone()[0]
        self.assertEqual(json.loads(cached), json.loads(json.dumps(result)))
        for path, title in ((previous, "原目录"), (current, "新目录")):
            self.assertEqual(json.loads(path.read_text(encoding="utf-8"))["bookmarks"][0]["title"], title)

    def test_relinked_catalog_offers_a_choice_for_live_and_restored_drafts(self):
        first, second = self.folder / "初校.json", self.folder / "另校.json"
        for path, name in ((first, "初校"), (second, "另校")):
            path.write_text(json.dumps({"version": 1, "bookmarks": [{"title": name, "pdf_page": 2}]}),
                            encoding="utf-8")
        shelf, editor = self.main.book_workspace, self.main.editor
        self.assertTrue(editor._handle_drop_paths([self.pdf, first]))
        self.spin(lambda: not editor.busy and editor._loaded_json == first)
        editor.auto_save.set(False)
        editor.draft.entries[0].title = "我的手改"
        editor._refresh()
        self.assertTrue(editor.save_draft())
        book, = shelf.register([(self.pdf, second)])
        shelf.show()
        shelf.tree.selection_set(str(book))
        with patch.object(toc_editor.messagebox, "askyesno", return_value=False) as choose:
            shelf.open_book()
            self.assertEqual(choose.call_count, 1)
            self.assertIn(second.name, choose.call_args.args[1])
            self.assertEqual(editor.draft.entries[0].title, "我的手改")
            other = self.folder / "另一本.pdf"
            other.write_bytes(self.pdf.read_bytes())
            self.assertTrue(editor._set_pdf(other))
            shelf.open_book()
            self.assertEqual(choose.call_count, 2)
            self.assertEqual(editor.draft.entries[0].title, "我的手改")
            self.assertEqual((editor._loaded_json, Path(editor.json.get())), (first, first))
            self.assertEqual(shelf.catalog_path(self.pdf, book), second)
            choose.return_value = True
            shelf.open_book()
            self.spin(lambda: not editor.busy and editor._loaded_json == second)
            self.assertEqual(editor.draft.entries[0].title, "另校")
            shelf.open_book()
            self.assertEqual(choose.call_count, 3)
        editor.undo()
        self.assertEqual(editor.draft.entries[0].title, "我的手改")
        self.assertEqual((editor._loaded_json, Path(editor.json.get())), (first, first))
        editor.redo()
        self.assertEqual(editor.draft.entries[0].title, "另校")
        self.assertEqual((editor._loaded_json, Path(editor.json.get())), (second, second))
        pending = self.folder / "尚未载入.json"
        editor.json.set(str(pending))
        editor.undo()
        self.assertEqual(editor._loaded_json, first)
        self.assertEqual(editor.json.get(), str(pending))
        self.assertEqual(json.loads(first.read_text(encoding="utf-8"))["bookmarks"][0]["title"], "初校")

    def test_pending_result_does_not_replace_an_unsaved_live_draft_on_open(self):
        from editor_session import snapshot_state
        from session_cache import pdf_identity
        editor, shelf = self.main.editor, self.main.book_workspace
        editor.auto_save.set(False)
        self.assertTrue(editor._set_pdf(self.pdf))
        draft = Draft(self.pdf, 4, [DraftEntry(1, "我的手改", 1, 2)], [1], None, "人工校对", [])
        editor._install_document_draft(draft)
        self.assertFalse(editor.store.exists(self.pdf))
        shelf.show()
        book = shelf.book_id(self.pdf)
        shelf.tree.selection_set(str(book))
        other = deepcopy(draft)
        other.entries[0].title = "后台识别"
        result = {"identity": pdf_identity(self.pdf), "toc": "", "toc_identity": None,
                  "draft": snapshot_state(other), "pages": []}
        with shelf.db:
            shelf.db.execute("UPDATE books SET result=?,status='待校对' WHERE id=?", (json.dumps(result), book))
        with patch.object(toc_editor.messagebox, "askyesnocancel", return_value=None) as prompt:
            shelf.open_book()
            self.assertIs(editor.draft, draft)
            self.assertEqual(editor.draft.entries[0].title, "我的手改")
            prompt.assert_called_once()
            prompt.return_value = True
            shelf.open_book()
            self.assertIs(editor.draft, draft)
            prompt.return_value = False
            shelf.open_book()
            self.assertEqual(editor.draft.entries[0].title, "后台识别")

    def test_missing_custom_catalog_keeps_the_current_editor_intact(self):
        toc = self.folder / "在校.json"
        toc.write_text(json.dumps({"version": 1, "bookmarks": [{"title": "First", "pdf_page": 1}]}),
                       encoding="utf-8")
        editor = self.main.editor
        self.assertTrue(editor._handle_drop_paths([self.pdf, toc]))
        self.spin(lambda: editor.draft is not None and not editor.busy)
        prior, previous_id = editor.draft, editor._book_id
        other = self.folder / "另一本.pdf"
        other.write_bytes(self.pdf.read_bytes())
        shelf = self.main.book_workspace
        self.assertTrue(shelf.add_paths([other], reveal=True))
        with shelf.db:
            shelf.db.execute("UPDATE books SET toc=? WHERE id=?", (str(self.folder / "已移走.json"), shelf.book_id(other)))
        with patch.object(editor, "open_pdf_bookmarks") as fallback, \
                patch.object(toc_editor.messagebox, "askokcancel", side_effect=[False, True]) as prompt:
            shelf.open_book()
            fallback.assert_not_called()
            self.assertIs(editor.draft, prior)
            self.assertEqual((editor._book_id, editor._loaded_json), (previous_id, toc))
            self.assertEqual(shelf.current_book_id, previous_id)
            self.assertIn("目录 JSON 无法访问", prompt.call_args.args[1])
            self.assertEqual(prompt.call_args.kwargs["default"], "cancel")
            shelf.open_book()
            fallback.assert_called_once_with(automatic=True)
        self.assertEqual(editor.pdf.get(), str(other))
        self.assertTrue(editor.store.exists(self.pdf))

    def test_new_shelf_selection_and_fast_search_target_the_visible_book(self):
        shelf = self.main.book_workspace
        second = self.folder / "第二本.pdf"
        second.write_bytes(self.pdf.read_bytes())
        self.assertTrue(shelf.add_paths([self.pdf], reveal=True))
        shelf.tree.focus(str(shelf.book_id(self.pdf)))
        self.assertTrue(shelf.add_paths([second]))
        selected = str(shelf.book_id(second))
        self.assertEqual(shelf.tree.selection(), (selected,))
        self.assertEqual(shelf.tree.focus(), selected)
        shelf.select_all()
        shelf._focus_search()
        shelf.search_text.set("第二本")
        with patch.object(shelf, "start") as batch, patch.object(shelf, "open_book") as single:
            shelf._use_selection()
            batch.assert_not_called()
            single.assert_called_once_with()
        self.assertEqual(shelf.tree.selection(), (selected,))

    def test_book_status_filter_cannot_clear_hidden_books(self):
        self.root.deiconify()
        shelf = self.main.book_workspace
        shelf.show()
        self.assertTrue(shelf.add_paths([self.pdf]))
        shelf._focus_search()
        shelf._shelf_scope.set("失败")
        shelf._apply_search()
        self.assertFalse(shelf.tree.get_children())
        shelf._update_menu()
        self.assertEqual(shelf.manage_menu.entrycget("清空列表", "state"), "disabled")
        shelf.remove(True)
        shelf._close_search()
        self.assertIn(str(shelf.book_id(self.pdf)), shelf.tree.get_children())

    def test_shelf_search_scopes_selection_and_restores_hidden_books(self):
        self.root.deiconify()
        shelf = self.main.book_workspace
        shelf.show()
        first = self.folder / "上册" / "Phase Notes.pdf"
        second = self.folder / "下册" / first.name
        for path in (first, second):
            path.parent.mkdir()
            path.write_bytes(self.pdf.read_bytes())
        self.assertTrue(shelf.add_paths([first, second]))
        keys = tuple(map(str, [shelf.book_id(first), shelf.book_id(second)]))
        original = shelf.tree.get_children()
        shelf._focus_search()
        shelf.search_text.set("下册 PHASE")
        self.spin(lambda: shelf.tree.get_children() == keys[1:])
        self.assertEqual([row["pdf"] for row in shelf.selected()], [str(second)])
        shelf.select_all()
        shelf._update_menu()
        self.assertEqual(shelf.manage_menu.entrycget("清空列表", "state"), "disabled")
        shelf.remove(True)
        shelf._close_search()
        self.assertEqual(shelf.tree.get_children(), original)
        self.assertEqual(set(shelf.tree.selection()), set(keys))
        shelf._focus_search()
        shelf.search_text.set("一本不存在的书")
        self.spin(lambda: not shelf.tree.get_children())
        self.assertTrue(shelf._reset_search.winfo_ismapped())
        self.assertFalse(shelf.selected())
        self.assertTrue(shelf.add_paths([self.pdf]))
        self.assertEqual(shelf.search_text.get(), "")
        self.assertEqual(shelf.selected()[0]["pdf"], str(self.pdf))

    def test_shelf_filter_respects_explicit_clear_and_new_selection_on_return(self):
        self.root.deiconify()
        shelf = self.main.book_workspace
        shelf.show()
        books = [self.folder / f"论文第{n}卷.pdf" for n in (1, 2, 3)]
        for path in books:
            path.write_bytes(self.pdf.read_bytes())
        self.assertTrue(shelf.add_paths(books))
        keys = shelf.tree.get_children()
        for query, edit in (("没有结果", "restore"), ("第2卷", "clear"), ("第2卷", "repick"), ("第3卷", "replace")):
            with self.subTest(edit=edit):
                shelf.tree.selection_set(keys[:2])
                shelf._focus_search()
                shelf.search_text.set(query)
                shelf._apply_search()
                self.root.update()
                if edit == "restore":
                    self.assertFalse(shelf.tree.selection())
                    expected = keys[:2]
                elif edit in ("clear", "repick"):
                    shelf.tree.focus(keys[1])
                    shelf._pick_focused(None)
                    expected = ()
                    if edit == "repick":
                        shelf._pick_focused(None)
                        expected = keys[1:2]
                else:
                    shelf.tree.selection_set(keys[2])
                    self.root.update()
                    expected = keys[2:]
                # Escape may arrive before the queued <<TreeviewSelect>>.
                shelf._close_search()
                self.root.update()
                self.assertEqual(shelf.tree.selection(), expected)
                if not expected:
                    with patch.object(shelf, "start") as batch, patch.object(shelf, "open_book") as single:
                        shelf._use_selection()
                        batch.assert_not_called()
                        single.assert_not_called()

    def test_shelf_reopen_preserves_a_clear_but_not_a_temporary_search_result(self):
        self.root.deiconify()
        shelf = self.main.book_workspace
        shelf.show()
        books = [self.folder / f"分析学第{i}卷.pdf" for i in (1, 2)]
        for path in books:
            path.write_bytes(self.pdf.read_bytes())
        self.assertTrue(shelf.add_paths(books))
        keys = shelf.tree.get_children()
        self.assertEqual(len(keys), 2)
        shelf.tree.selection_set(keys)
        shelf._flush_selection()
        query = "SELECT value FROM preferences WHERE name='selection'"
        self.assertEqual(shelf.db.execute(query).fetchone()[0], keys[0])

        shelf._focus_search()
        shelf.search_text.set(Path(shelf.rows[keys[1]]["pdf"]).stem)
        shelf._apply_search()
        self.root.update()
        self.assertEqual(shelf.tree.selection(), keys[1:])
        shelf.hide()
        self.assertEqual(shelf.db.execute(query).fetchone()[0], keys[0])
        shelf.show()
        self.assertEqual(shelf.tree.selection(), keys[1:])
        shelf._close_search()
        self.assertEqual(shelf.tree.selection(), keys)

        # Hide before the next TreeviewSelect callback or the delayed save.
        shelf.tree.selection_remove(*keys)
        shelf.hide()
        self.assertIsNone(shelf.db.execute(query).fetchone())
        shelf.show()
        self.root.update()
        self.assertFalse(shelf.tree.selection())
        self.assertEqual(shelf.tree.get_children(), keys)
        with patch.object(shelf, "start") as batch, patch.object(shelf, "open_book") as single:
            shelf._use_selection()
            batch.assert_not_called()
            single.assert_not_called()
        shelf.tree.selection_set(keys[1])
        shelf.hide()
        self.assertEqual(shelf.db.execute(query).fetchone()[0], keys[1])

    def test_citation_filename_prioritizes_title_but_keeps_author_search_and_path(self):
        self.root.geometry("1100x800")
        self.root.deiconify()
        shelf = self.main.book_workspace
        shelf.show()
        shelf.dock._set_width(170)
        pdf = self.folder / "Chow和Hale_1982_Methods of bifurcation theory.pdf"
        pdf.write_bytes(self.pdf.read_bytes())
        self.assertTrue(shelf.add_paths([pdf]))
        book_id = shelf.book_id(pdf)
        shelf.set_current_book(book_id)
        iid = str(book_id)
        self.spin(lambda: shelf._compact_list and shelf.tree.item(iid, "text").endswith("…"))
        title = shelf.tree.item(iid, "text")
        self.assertTrue(title.startswith("M"))
        self.assertTrue("Methods of bifurcation theory".startswith(title[:-1]))
        marker = shelf._current_marker
        self.spin(marker.winfo_ismapped)
        self.assertEqual(marker.cget("text"), "▸")
        self.assertLessEqual(marker.winfo_rootx() + marker.winfo_width(), shelf.tree.winfo_rootx())
        self.assertEqual(marker.winfo_rooty(), shelf.tree.winfo_rooty() + shelf.tree.bbox(iid, "#0")[1])
        width = shelf.tree.bbox(iid, "#0")[2] - 8
        self.assertLessEqual(shelf._current_font.measure(title), width)
        if shelf._current_font.measure("Methods…") <= width:
            self.assertTrue(title.startswith("Methods"))
        self.assertEqual(shelf.tree.set(iid, "name"), pdf.name)
        shelf.dock._set_width(0)
        self.spin(lambda: shelf.tree.bbox(iid, "#0")[2] > width + 8 and
                  shelf.tree.item(iid, "text").startswith("Methods"))
        self.assertNotIn("Chow", shelf.tree.item(iid, "text"))
        self.assertGreaterEqual(shelf.dock.host.winfo_width(), 830)
        shelf._focus_search()
        shelf.search_text.set("Hale 1982")
        self.spin(lambda: shelf.tree.get_children() == (iid,))
        self.assertEqual(shelf.selected()[0]["pdf"], str(pdf))
        editor = self.main.editor
        editor.pdf.set(str(pdf))
        self.assertEqual(editor.book_name.get(), "Methods of bifurcation theory · Chow和Hale 1982")
        self.assertEqual(editor._book_name_tip.text, str(pdf))

    def test_long_shelf_title_is_fitted_without_changing_search_or_filename(self):
        self.root.maxsize(2000, 1400)
        self.root.geometry("1500x800")
        self.root.deiconify()
        shelf = self.main.book_workspace
        shelf.show()
        shelf.dock._set_width(170)
        title = "动力系统中的局部分岔与稳定性理论（第十二章）"
        pdf = self.folder / (title + ".pdf")
        pdf.write_bytes(self.pdf.read_bytes())
        self.assertTrue(shelf.add_paths([pdf]))
        iid = str(shelf.book_id(pdf))
        self.spin(lambda: shelf._compact_list and "…" in shelf.tree.item(iid, "text"))
        shown = shelf.tree.item(iid, "text")
        self.assertTrue(shown.endswith("…"))
        self.assertEqual(shelf.tree.set(iid, "state"), "已登记")
        self.assertLessEqual(shelf._book_font.measure(shown), shelf.tree.bbox(iid, "#0")[2] - 8)
        shelf._focus_search()
        shelf.search_text.set("第十二章")
        self.spin(lambda: shelf.tree.get_children() == (iid,))
        self.assertEqual(shelf.selected()[0]["pdf"], str(pdf))
        shelf._close_search()
        extra = [self.folder / f"非线性动力系统研究生参考资料第{n:02d}卷.pdf" for n in range(25)]
        for path in extra:
            path.write_bytes(pdf.read_bytes())
        self.assertTrue(shelf.add_paths(extra))
        last = str(shelf.book_id(extra[-1]))
        shelf.set_current_book(int(iid))
        shelf.tree.see(iid)
        self.spin(shelf._current_marker.winfo_ismapped)
        shelf.tree.see(last)
        self.spin(lambda: "…" in shelf.tree.item(last, "text"))
        self.spin(lambda: not shelf._current_marker.winfo_ismapped())
        self.assertGreater(shelf.tree.yview()[0], 0)
        shelf.dock._set_width(560)
        shelf.tree.see(iid)
        self.spin(lambda: not shelf._compact_list and shelf.tree.item(iid, "text") == pdf.name)
        self.spin(shelf._current_marker.winfo_ismapped)
        shelf._focus_search()
        shelf.search_text.set("第00卷")
        self.spin(lambda: len(shelf.tree.get_children()) == 1 and not shelf._current_marker.winfo_ismapped())
        self.assertNotIn(iid, shelf.tree.get_children())
        shelf._close_search()
        self.spin(shelf._current_marker.winfo_ismapped)

    def test_moving_results_dismisses_only_the_stale_shelf_tips(self):
        self.root.geometry("1100x800")
        self.root.deiconify()
        shelf = self.main.book_workspace
        books = [self.folder / f"样书{n:02}.pdf" for n in range(40)]
        for book in books:
            book.write_bytes(self.pdf.read_bytes())
        self.assertTrue(shelf.add_paths(books, reveal=True))
        shelf._focus_search()
        self.root.update()
        tree, tip = shelf.tree, shelf._search_tip
        tree.yview_moveto(0)
        self.root.update()
        shelf.search_entry.event_generate("<Enter>")
        self.assertIsNotNone(tip.pending)
        iid = tree.get_children()[0]
        shelf._hover_book(iid)
        shelf._book_tip.at_cell("第一本书", tree.bbox(iid, "#0"))
        tree.yview_scroll(3, "units")
        self.root.update()
        self.assertGreater(tree.yview()[0], 0)
        self.assertIsNone(tip.pending)
        self.assertIsNone(shelf._book_tip.pending)
        self.assertIsNone(shelf._hovered)
        # An expired timer and a pending yview redraw can share an event-loop turn.
        cell_tip = shelf._book_tip
        tip.delay = cell_tip.delay = 0
        with patch.object(tip, "_show", wraps=tip._show) as show, \
                patch.object(cell_tip, "_show", wraps=cell_tip._show) as show_cell:
            shelf.search_entry.event_generate("<Enter>")
            cell_tip.at_cell("第四本书", tree.bbox(tree.get_children()[3], "#0"))
            tree.yview_scroll(3, "units")
            self.root.update()
            show.assert_not_called()
            show_cell.assert_not_called()
        for handle in (tip, cell_tip):
            self.assertIsNone(handle.pending)
            self.assertIsNone(handle.tip)
        cell_tip.at_cell("第七本书", tree.bbox(tree.get_children()[6], "#0"))
        self.spin(lambda: cell_tip.tip is not None)
        shelf._clear_pointer()
        self.assertIsNone(cell_tip.tip)
        tip.delay = 20
        shelf.search_entry.event_generate("<Enter>")
        tree.yview_scroll(0, "units")
        self.spin(lambda: tip.tip is not None)
        tree.yview_moveto(0)
        self.root.update()
        self.assertIsNone(tip.tip)
        self.assertTrue(shelf.search_entry.winfo_ismapped())

    def test_narrow_shelf_preserves_the_distinct_part_of_similar_names(self):
        self.root.geometry("1100x800")
        self.root.deiconify()
        shelf = self.main.book_workspace
        series = "动力系统研究生参考资料"
        volumes = [self.folder / f"{series}第{n:06}卷.pdf" for n in (31, 32)]
        authors = [self.folder / f"MathResearch{letter}_1998_{series}.pdf" for letter in "AB"]
        copies = [self.folder / term / "教材" / "理论力学.pdf" for term in ("春季", "秋季")]
        halves = [self.folder / f"流形与微分几何学教程（{part}）.pdf" for part in "上下"]
        roman = [self.folder / f"Nonlinear Dynamics (Vol. {n}).pdf" for n in ("I", "II")]
        related = [self.folder / name for name in ("数学分支与方法导论.pdf", "数学分歧理论导论.pdf")]
        books = volumes + authors + copies + halves + roman + related
        for pdf in books:
            pdf.parent.mkdir(exist_ok=True, parents=True)
            pdf.write_bytes(self.pdf.read_bytes())
        self.assertTrue(shelf.add_paths(books, reveal=True))
        shelf.dock._set_width(170)
        self.root.update()
        shelf._fit_visible_titles()
        for pair, marks in ((volumes, ("31卷", "32卷")), (authors, ("A", "B")),
                            (copies, ("春", "秋")), (halves, ("上", "下")),
                            (roman, ("I", "II")), (related, ("支", "歧"))):
            with self.subTest(pair=marks):
                labels = set()
                for pdf, mark in zip(pair, marks):
                    iid = str(shelf.book_id(pdf))
                    label = shelf.tree.item(iid, "text")
                    self.assertIn(mark, label)
                    self.assertNotIn("…00", label)
                    self.assertEqual(label.count("（"), label.count("）"))
                    self.assertEqual(label.count("("), label.count(")"))
                    self.assertLessEqual(shelf._book_font.measure(label), shelf.tree.bbox(iid, "#0")[2] - 8)
                    self.assertEqual(shelf.tree.set(iid, "name"), pdf.name)
                    labels.add(label)
                self.assertEqual(len(labels), 2)
        # Keep leading volume numbers in place once the whole number is visible.
        from ui_layout import fit_book_title
        font = shelf._book_font
        self.assertEqual(fit_book_title("第79册_数学分析与微分方程", font, font.measure("第79…"), 2),
                         "第79…")
        shelf.dock._set_width(260)
        self.root.update()
        shelf._fit_visible_titles()
        for pdf, part in zip(roman, ("I", "II")):
            label = shelf.tree.item(str(shelf.book_id(pdf)), "text")
            self.assertIn(f"(Vol. {part})", label)
            self.assertLessEqual(shelf._book_font.measure(label), shelf.tree.bbox(str(shelf.book_id(pdf)), "#0")[2] - 8)

    def test_narrow_multiselect_keeps_volume_markers_and_uses_binary_checks(self):
        self.root.geometry("1000x720")
        self.root.deiconify()
        shelf = self.main.book_workspace
        series = "Methods of bifurcation and stability"
        volumes = ("I", "II", "III", "IV", "VI", "VII")
        names = ([f"{n:02d}-分析与动力系统第二卷" for n in range(1, 5)]
                 + [f"A 和 B_2026_{series} Volume {part} an extended treatise" for part in volumes]
                 + [f"张某_2026_非线性动力系统与微分方程第十{part}卷讲义" for part in "一二"])
        books = [self.folder / (name + ".pdf") for name in names]
        for pdf in books:
            pdf.write_bytes(self.pdf.read_bytes())
        self.assertTrue(shelf.add_paths(books, reveal=True))
        self.main.ui_scale.set(125)
        self.main._set_ui_scale()
        shelf.dock._set_width(190)
        shelf._pick_mode.set(True)
        shelf._pin_pick_mode()
        tree = shelf.tree
        for theme in ("dark", "light", "eye_care"):
            self.main.theme.set(theme)
            self.main._set_theme()
            self.root.update()
            tree.selection_remove(*tree.selection())
            self.root.update()
            self.assertFalse(tree.selection())
            style = ttk.Style(tree)
            self.assertIn("PdfBook.indicator", style.element_names())
            self.assertIn("PdfBook.indicator", str(style.layout("Multi.BookList.Treeview.Item")))
            self.assertIn("Checkbutton.indicator", style.element_names())
            self.assertTrue(shelf._show_picks)
            labels = []
            for i, pdf in enumerate(books):
                key = str(shelf.book_id(pdf))
                tree.see(key)
                self.root.update()
                shelf._fit_visible_titles()
                value = tree.item(key, "text")
                labels.append(value)
                self.assertNotEqual(value, "…")
                self.assertLessEqual(shelf._book_font.measure(value), tree.bbox(key, "#0")[2] - 8 - shelf._pick_width)
                if 4 <= i < 10:
                    self.assertIn(volumes[i - 4], value)
            self.assertEqual(len(set(labels)), len(labels), labels)

    def test_batch_surfaces_match_their_controls_in_each_theme(self):
        import ui_theme
        app, style = self.main, ttk.Style(self.root)
        for theme in ("dark", "light", "eye_care"):
            ui_theme.apply_theme(self.root, theme)
            self.root.update_idletasks()
            p = ui_theme.PALETTES[theme]
            with self.subTest(theme=theme, surface="header"):
                images = self.root._pdf_control_images[style.theme_use()]
                tile = images[("masthead", "masthead", 1, 7, "document_bar")]
                self.assertEqual(tile.get(0, 0), tuple(x // 257 for x in self.root.winfo_rgb(p["document_bar"])))
                for button in (app.file_path_button, app.queue_back, app.queue_toggle):
                    self.assertEqual(style.layout(button.cget("style"))[0][0], "PdfDocument.face")
            with self.subTest(theme=theme, surface="preview"):
                for widget in (app.bookmark_tree, app.image_canvas, app.file_tree, app.manifest_tree):
                    panel = widget.grid_info()["in"]
                    self.assertEqual(style.lookup(panel.cget("style") or "TFrame", "background"), p["surface"])
                self.assertEqual(app.preview_zoom_button.master.master.cget("style"), "BarInset.TFrame")
                self.assertEqual(style.layout(app.write_options_button.cget("style"))[0][0], "PdfCommand.face")

    def test_narrow_book_list_distinguishes_volumes_and_sizes_the_status(self):
        self.root.geometry("1100x800")
        self.root.deiconify()
        shelf = self.main.book_workspace
        shelf.show()
        shelf.dock._set_width(210)
        files = [self.folder / f"微分方程与动力系统研究生教程第{n}卷.pdf" for n in (11, 12)]
        for pdf in files:
            pdf.write_bytes(self.pdf.read_bytes())
        self.assertTrue(shelf.add_paths(files))
        one, two = [str(shelf.book_id(path)) for path in files]
        tree = shelf.tree
        self.spin(lambda: "…" in tree.item(one, "text") and "…" in tree.item(two, "text"))
        self.assertIn("11卷", tree.item(one, "text"))
        self.assertIn("12卷", tree.item(two, "text"))
        width = tree.column("state", "width")
        cells = tree.bbox(one, "#0"), tree.bbox(one, "state")
        with shelf.db:
            shelf.db.execute("UPDATE books SET status='任务失败' WHERE id=?", (one,))
        shelf.refresh()
        self.spin(lambda: tree.set(one, "state") == "任务失败")
        self.assertIn("book_error", tree.item(one, "tags"))
        self.assertGreaterEqual(width, shelf._current_font.measure("任务失败") + shelf._icon_width + 8)
        self.assertEqual(tree.column("state", "width"), width)
        self.assertEqual((tree.bbox(one, "#0"), tree.bbox(one, "state")), cells)
        self.assertIn("11卷", tree.item(one, "text"))
        selection = tree.selection()
        shelf._hover_book(two)
        self.assertIn("book_hover", tree.item(two, "tags"))
        shelf._clear_pointer()
        self.assertNotIn("book_hover", tree.item(two, "tags"))
        self.assertEqual(selection, tree.selection())
        shelf._shelf_scope.set("待校对")
        shelf._apply_search()
        self.assertEqual(tree.get_children(), (two,))
        self.assertEqual(tree.column("state", "width"), width)
        self.assertEqual(tree.set(two, "name"), files[1].name)

    def test_live_progress_updates_only_the_affected_row_without_recomputing_titles(self):
        from ui_layout import shared_prefixes
        shelf = self.main.book_workspace
        other = self.folder / "另一本.pdf"
        other.write_bytes(self.pdf.read_bytes())
        self.assertTrue(shelf.add_paths([self.pdf, other], reveal=True))
        book = shelf.book_id(self.pdf)
        shelf.refresh()
        with patch("book_workspace_ui.shared_prefixes", wraps=shared_prefixes) as names, \
                patch.object(shelf.tree, "item", wraps=shelf.tree.item) as update:
            shelf.review_progress(book, "校对中")
            shelf.refresh()
            self.assertEqual(shelf.tree.set(str(book), "state"), "校对中")
            updated = [call.args[0] for call in update.call_args_list if "values" in call.kwargs]
            self.assertEqual(updated, [str(book)])
            shelf.set_current_book(book)
            shelf.refresh()
            self.assertIn("active_book", shelf.tree.item(str(book), "tags"))
            self.assertEqual(len([c for c in update.call_args_list if "values" in c.kwargs]), 1)
            shelf.review_progress(book, None)
            shelf.refresh()
            self.assertEqual(shelf.tree.set(str(book), "state"), "已登记")
            names.assert_not_called()

    def test_book_footer_fits_selection_count_and_action_with_large_text(self):
        self.root.geometry("1200x800")
        self.root.deiconify()
        shelf = self.main.book_workspace
        shelf.show()
        other = self.folder / "教材2.pdf"
        other.write_bytes(self.pdf.read_bytes())
        self.assertTrue(shelf.add_paths([self.pdf, other]))
        current = shelf.tree.get_children()[1]
        shelf.set_current_book(int(current))
        self.root.update()
        self.main.ui_scale.set(125)
        marker = shelf._current_marker
        self.spin(lambda: marker.winfo_ismapped() and marker.winfo_rooty()
                  == shelf.tree.winfo_rooty() + shelf.tree.bbox(current, "#0")[1])
        self.assertEqual(marker.winfo_height(), shelf.tree.bbox(current, "#0")[3])
        self.main._set_ui_scale()
        label, action = shelf._count_label, shelf._selection_action
        for width in (320, 170, 320):
            shelf.dock._set_width(width)
            self.root.update()
            self.assertEqual(shelf._count.get(), "已选 2 本")
            for widget in (label, action):
                self.assertTrue(widget.winfo_ismapped())
                self.assertGreaterEqual(widget.winfo_width(), widget.winfo_reqwidth())
                self.assertLessEqual(widget.winfo_x() + widget.winfo_width(), widget.master.winfo_width())
            if width == 320:
                self.assertLessEqual(abs(label.winfo_y() + label.winfo_height() // 2
                                         - action.winfo_y() - action.winfo_height() // 2), 1)
            self.assertTrue(label.winfo_x() + label.winfo_width() + 6 <= action.winfo_x()
                            or label.winfo_y() + label.winfo_height() + 4 <= action.winfo_y())

    def test_book_list_adapts_to_selection_and_keeps_full_paths_on_demand(self):
        self.root.deiconify()
        shelf = self.main.book_workspace
        shelf.show()
        with shelf.db:
            shelf.db.execute("DELETE FROM books")
        shelf.refresh()
        self.root.update()
        self.assertTrue(shelf._empty.winfo_ismapped())
        self.assertFalse(shelf._selection_action.winfo_ismapped())
        second = self.folder / "同一册的另一个文件夹" / self.pdf.name
        second.parent.mkdir()
        second.write_bytes(self.pdf.read_bytes())
        self.assertTrue(shelf.add_paths([self.pdf, second]))
        self.root.update()
        ids = shelf.tree.get_children()
        self.assertEqual(len(ids), 2)
        self.assertFalse(shelf._empty.winfo_ismapped())
        self.assertEqual(shelf._count.get(), "已选 2 本")
        self.assertEqual(shelf._selection_action.cget("text"), "识别 2 本")
        with patch.object(shelf, "_active_ids", return_value={int(ids[0])}):
            shelf._show_detail()
            self.assertEqual(shelf._selection_action.cget("text"), "识别 1 本")
        with patch.object(shelf, "_active_ids", return_value={int(i) for i in ids}):
            shelf._show_detail()
            self.assertTrue(shelf._selection_action.instate(["disabled"]))
            self.assertEqual(shelf._selection_action.cget("text"), "已在处理")
        shelf._show_detail()
        with patch.object(shelf, "start") as start:
            shelf._selection_action.invoke()
            start.assert_called_once_with()
            shelf.tree.focus_force()
            shelf.tree.event_generate("<Return>")
            self.root.update()
            self.assertEqual(start.call_count, 2)
        toolbar, = shelf.dock.action_rows
        buttons = sorted(toolbar.winfo_children(), key=lambda widget: widget.winfo_rootx())
        self.assertGreaterEqual(buttons[1].winfo_rootx() - buttons[0].winfo_rootx() - buttons[0].winfo_width(), 6)
        shelf.tree.selection_set(ids[1])
        self.root.update()
        self.assertFalse(shelf._detail_panel.winfo_ismapped())
        self.assertEqual(shelf._selection_action.cget("text"), "打开校对")
        shelf._update_menu()
        self.assertEqual(shelf.tasks_menu.entrycget("取消所选任务", "state"), "disabled")
        shelf.menu.invoke("书籍详情")
        self.root.update()
        self.assertTrue(shelf._detail_panel.winfo_ismapped())
        self.assertEqual(shelf._path_entry.get(), str(second.resolve()))
        self.assertIn("写入", shelf.detail.get())
        shelf._fit_book_columns(SimpleNamespace(width=shelf._table_threshold - 1))
        self.assertTrue(shelf._compact_list)
        self.assertIn("tree", map(str, shelf.tree.tk.splitlist(shelf.tree.cget("show"))))
        self.assertEqual(tuple(shelf.tree.cget("displaycolumns")), ("state",))
        self.assertEqual(shelf.tree.heading("#0", "text"), "书名")
        self.assertEqual(shelf.tree.set(ids[1], "state"), "已登记")
        self.assertEqual(shelf.tree.set(ids[1], "name"), second.name)
        shelf._fit_book_columns(SimpleNamespace(width=shelf._table_threshold + 10))
        self.assertFalse(shelf._compact_list)
        self.assertEqual(tuple(shelf.tree.cget("displaycolumns")), ("state",))
        self.assertEqual(shelf.tree.selection(), (ids[1],))
        shelf.select_all()
        self.root.update()
        self.assertFalse(shelf._detail_panel.winfo_ismapped())
        shelf.tree.focus(ids[1])
        with patch.object(shelf.menu, "tk_popup") as popup:
            shelf._book_menu(SimpleNamespace(num="??"))
            popup.assert_called_once()
        self.assertEqual(shelf.tree.selection(), ids)
        shelf.tree.selection_remove(*ids)
        self.root.update()
        self.assertFalse(shelf._selection_action.winfo_ismapped())
        self.assertFalse(shelf._empty.winfo_ismapped())

    def test_check_area_and_space_allow_multiple_books_without_opening_or_changing_current(self):
        self.root.geometry("1350x840")
        self.root.deiconify()
        shelf = self.main.book_workspace
        other = self.folder / "other.pdf"
        other.write_bytes(self.pdf.read_bytes())
        shelf.show()
        self.assertTrue(shelf.add_paths([self.pdf, other]))
        a, b = map(str, map(shelf.book_id, (self.pdf, other)))
        shelf.set_current_book(int(a))
        shelf.tree.selection_set(a)
        self.root.update()
        if not shelf._show_picks:
            shelf._toggle_picks()
        self.spin(lambda: bool(shelf.tree.bbox(b, "#0")))
        x, y, _, height = shelf.tree.bbox(b, "#0")
        event = SimpleNamespace(x=x + 8, y=y + height // 2)
        with patch.object(shelf, "open_book") as opened:
            shelf.tree.event_generate("<Button-1>", x=event.x, y=event.y)
            shelf.tree.event_generate("<ButtonRelease-1>", x=event.x, y=event.y)
            self.root.update()
            self.assertEqual(set(shelf.tree.selection()), {a, b})
            shelf.tree.event_generate("<space>")
            self.root.update()
            self.assertEqual(shelf.tree.selection(), (a,))
            self.assertTrue(shelf._show_picks)
            self.assertEqual(shelf._double_click_book(event), "break")
            self.assertEqual(shelf.tree.selection(), (a,))
            self.assertIn("active_book", shelf.tree.item(a, "tags"))
            self.assertNotIn("active_book", shelf.tree.item(b, "tags"))
            opened.assert_not_called()
            shelf._toggle_picks()
            self.assertFalse(shelf._show_picks)
            self.assertEqual(shelf.tree.selection(), (a,))
            shelf.tree.selection_add(b)
            self.root.update()
            self.assertEqual(shelf.tree.cget("style"), "Batch.BookList.Treeview")
            self.assertEqual(set(shelf.tree.selection()), {a, b})
            self.assertEqual(shelf.tree.bbox(b, "#0")[3], height)
            shelf.tree.selection_set(a)
            self.root.update()
            self.assertEqual(shelf.tree.cget("style"), "BookList.Treeview")
            opened.assert_not_called()

    def test_large_book_selection_reads_in_batches_and_only_remembers_the_last_stop(self):
        shelf = self.main.book_workspace
        shelf.show()
        with shelf.db:
            shelf.db.executemany("INSERT INTO books(pdf,mode,layout,status) VALUES(?,?,?,?)",
                                 [(str(self.folder / f"书-{i}.pdf"), "本地识别", "auto", "待处理") for i in range(405)])
        shelf.refresh()
        ids = shelf.tree.get_children()
        shelf.select_all()
        statements = []
        shelf.db.set_trace_callback(statements.append)
        try:
            self.assertEqual([str(row["id"]) for row in shelf.selected()], list(ids))
            self.assertEqual(sum("FROM books WHERE id IN" in sql for sql in statements), 2)
            for iid in ids[:15]:
                shelf.tree.selection_set(iid)
                shelf.remember_selection()
            shelf.hide()
            shelf.show()
            shelf.hide()
            self.assertEqual(shelf.db.execute("SELECT value FROM preferences WHERE name='selection'").fetchone()[0], ids[14])
            self.assertEqual(sum("INTO preferences VALUES('selection'" in sql for sql in statements), 1)
            self.assertFalse(any("LEFT JOIN book_steps" in sql for sql in statements))
        finally:
            shelf.db.set_trace_callback(None)

    def test_unified_search_disclosure_and_review_menu_preserve_the_working_directory(self):
        self.root.deiconify()
        editor = self.editor()
        draft = self.load_sample(editor)
        self.assertFalse(editor._editor_filters.winfo_ismapped())
        self.assertTrue(editor.column_mode_combo.winfo_ismapped())
        self.assertTrue(editor.section_style_combo.winfo_ismapped())
        editor.tree.focus_force()
        editor.focus_search()
        self.root.update()
        self.assertTrue(editor._editor_filters.winfo_ismapped())
        self.assertIs(self.root.focus_get(), editor.search_entry)
        editor.search_text.set("基本概念")
        editor._filter_changed()
        editor._filter_toggle.invoke()
        self.root.update()
        self.assertFalse(editor._editor_filters.winfo_ismapped())
        self.assertIn("筛出 1 项", editor.summary.get())
        self.assertEqual(editor._filter_toggle.cget("text"), "「基本概念」")
        self.assertTrue(editor.clear_results_button.winfo_ismapped())
        editor.clear_results_button.invoke()
        self.root.update()
        self.assertIs(self.root.focus_get(), editor.tree)
        self.assertEqual(editor._visible_indices, {0, 1})
        self.assertTrue(all(editor.tree.exists(iid) for iid in ("0", "1")))
        editor.book_options_menu.invoke("页码映射 / 高级")
        self.root.update()
        self.assertTrue(editor.mapping_tabs.winfo_ismapped())
        editor.book_options_menu.invoke("页码映射 / 高级")
        self.assertFalse(editor.advanced_open.get())
        self.assertIs(editor.draft, draft)

    def test_resize_book_shelf_previews_edge_then_commits_and_remembers(self):
        self.root.maxsize(2000, 1400)
        self.root.geometry("1100x760+80+60")
        self.root.deiconify()
        self.editor()
        shelf = self.main.book_workspace
        shelf.show()
        dock = shelf.dock
        self.spin(lambda: dock.grip.winfo_ismapped() and self.root.winfo_width() == 1100)
        toggle_x = self.main.library_button.winfo_rootx()
        before = dock.panel_parent.winfo_width()
        start = SimpleNamespace(x_root=dock.grip.winfo_rootx() + 2)
        end = SimpleNamespace(x_root=start.x_root + 55)
        dock._start_drag(start)
        dock._drag(end)
        self.root.update_idletasks()
        self.assertEqual(dock.panel_parent.winfo_width(), before)
        self.assertTrue(dock._guide.winfo_ismapped())
        dock._end_drag(end)
        self.root.update_idletasks()
        after = dock.panel_parent.winfo_width()
        self.assertGreater(after, before)
        self.assertLessEqual(after, self.root.winfo_width() * .4)
        self.assertFalse(dock._guide.winfo_ismapped())
        width, = shelf.db.execute("SELECT value FROM preferences WHERE name='dock_width'").fetchone()
        self.assertEqual(int(width), dock.width_dip)
        shelf.hide()
        shelf.show()
        shelf.switch_side()
        self.root.update_idletasks()
        self.assertEqual(dock.panel_parent.winfo_width(), after)
        self.assertEqual(self.main.library_button.winfo_rootx(), toggle_x)
        dock.grip.focus_force()
        self.root.update()
        dock.grip.event_generate("<Home>")
        self.root.update()
        self.assertEqual(dock.width_dip, 0)
        self.assertEqual(dock.panel_parent.winfo_width(), before)

    def test_book_list_does_not_resize_workspace_or_move_toolbar(self):
        self.root.maxsize(2000, 1400)
        self.root.geometry("1000x760+80+60")
        self.root.deiconify()
        self.editor()
        dock, shelf = self.main.book_dock, self.main.book_workspace
        controls = (*self.main.command_buttons, self.main.settings_button, self.main.library_button,
                    self.main.titlebar_pin.button)

        def layout():
            return [(w.winfo_rootx(), w.winfo_rooty(), w.winfo_width(), w.winfo_height())
                    for w in controls]

        def work_area():
            return [(w.winfo_rootx(), w.winfo_rooty(), w.winfo_width(), w.winfo_height())
                    for w in (self.main.workspace_tabs, dock.host)]

        for state in ("normal", "zoomed"):
            with self.subTest(state=state):
                self.root.state(state)
                # Manual zoom/restore is coalesced separately from opening the shelf.
                self.spin(lambda: self.main._workspace_size == (self.root.winfo_width(), self.root.winfo_height())
                          and self.main.workspace_tabs.winfo_width() == self.root.winfo_width())
                stable = layout()
                full_area = work_area()
                toggle = self.main.library_button
                self.assertLessEqual(toggle.winfo_rootx() + toggle.winfo_width(),
                                     self.main.command_buttons[0].winfo_rootx())
                settings = self.main.settings_button
                self.assertGreater(settings.winfo_rootx(), self.root.winfo_rootx() + self.root.winfo_width() // 2)
                for action in (self.main.library_button.invoke, shelf.switch_side, shelf.switch_side):
                    self.assert_window_stays(action)
                    self.assertEqual(layout(), stable)
                    self.assert_inset_aligned(dock)
                    self.assertTrue(dock.host.winfo_ismapped())
                self.assert_window_stays(self.main.library_button.invoke)
                self.assertEqual(layout(), stable)
                self.assertEqual(work_area(), full_area)

    def check_inset_book_list(self, fullscreen):
        self.root.geometry("1000x760+80+60")
        self.root.deiconify()
        editor = self.editor()
        draft = self.load_sample(editor)
        shelf = self.main.book_workspace
        shelf.add_paths([self.pdf])
        iid = str(shelf.book_id(self.pdf))
        dock = shelf.dock
        with patch("book_dock_win.exterior_bounds", return_value=None):
            if fullscreen:
                self.root.attributes("-fullscreen", True)
                self.root.update()
                self.assertTrue(self.root.tk.getboolean(self.root.attributes("-fullscreen")))
            else:
                # Exercise the compact inset even on a large CI desktop.
                self.root.maxsize(1100, 800)
                self.root.state("zoomed")
                self.root.update()
                self.assertEqual(self.root.state(), "zoomed")
            anchors = (self.main.library_button, self.main.settings_button)
            fixed = [(button.winfo_rootx(), button.winfo_rooty()) for button in anchors]
            self.assert_window_stays(self.main.library_button.invoke)
            self.assert_window_stays(lambda: shelf.layout_menu.invoke("优先贴靠窗外"))
            self.assertTrue(dock.prefer_exterior)
            for side in ("left", "right"):
                if dock.side != side:
                    self.assert_window_stays(shelf.switch_side)
                self.assertEqual(dock.mode, "inset")
                self.assertEqual([(button.winfo_rootx(), button.winfo_rooty()) for button in anchors], fixed)
                self.assertTrue(shelf.tree.winfo_ismapped())
                self.assertTrue(editor.tree.winfo_ismapped())
                self.assertIsNone(self.root.grab_current())
                left, right = ((dock.panel_parent, dock.host) if side == "left"
                               else (dock.host, dock.panel_parent))
                self.assertLessEqual(left.winfo_rootx() + left.winfo_width(), right.winfo_rootx())
                self.assertGreater(dock.host.winfo_width(), dock.panel_parent.winfo_width())
                self.assertIn("state", shelf.tree.cget("displaycolumns"))
                cell = shelf.tree.bbox(iid, "state")
                self.assertTrue(cell, "已登记书籍的状态应在可见单元格中")
                name = shelf.tree.bbox(iid, "#0")
                self.assertEqual(name[1::2], cell[1::2])
                self.assertLessEqual(name[0] + name[2], cell[0])
                self.assertGreaterEqual(cell[3], shelf._book_font.metrics("linespace") + 8)
                x, y, width, height = cell
                self.assertGreater(width, 0)
                self.assertGreater(height, 0)
                self.assertGreaterEqual(x, 0)
                self.assertGreaterEqual(y, 0)
                self.assertLessEqual(x + width, shelf.tree.winfo_width())
                self.assertLessEqual(y + height, shelf.tree.winfo_height())
                self.assertLessEqual(shelf.tree.winfo_rootx() + x + width,
                                     dock.panel_parent.winfo_rootx() + dock.panel_parent.winfo_width())

            shelf.tree.selection_set(iid)
            shelf.tree.focus_force()
            self.root.update()
            with patch.object(editor, "undo", wraps=editor.undo) as undo, \
                    patch.object(editor, "save_draft", wraps=editor.save_draft) as save:
                for key in ("z", "s"):
                    shelf.tree.event_generate(f"<Control-KeyPress-{key}>")
                    self.root.update()
                undo.assert_not_called()
                save.assert_not_called()
                self.assertIs(self.root.focus_get(), shelf.tree)
                shelf.tree.event_generate("<Control-f>")
                self.root.update()
                self.assertIs(self.root.focus_get(), shelf.search_entry)
                self.assertFalse(editor.search_entry.winfo_ismapped())
                shelf.search_entry.event_generate("<Escape>")
                self.root.update()
                self.assertIs(self.root.focus_get(), shelf.tree)
                editor.tree.focus_force()
                self.root.update()
                for key in ("z", "s", "f"):
                    editor.tree.event_generate(f"<Control-KeyPress-{key}>")
                    self.root.update()
                undo.assert_called_once()
                save.assert_called_once()
                self.assertIs(self.root.focus_get(), editor.search_entry)
            editor.search_entry.insert(0, "基本概念")
            editor.search_entry.event_generate("<Return>")
            self.spin(lambda: editor.tree.get_children() == ("1",))
            self.assertEqual(shelf.tree.selection(), (iid,))
            self.assert_window_stays(self.main.open_write_queue)
            self.assertEqual(dock.mode, "inset")
            self.assertTrue(self.main.landing_preview.winfo_ismapped())
            self.main.landing_preview.invoke()
            self.spin(lambda: self.main.items and not self.main.busy)
            self.assertTrue(self.main.file_tree.winfo_ismapped())
            self.main.write_options_button.invoke()
            self.root.update()
            self.assertTrue(self.main.write_options.winfo_ismapped())
            self.assertTrue(shelf.tree.winfo_ismapped())
            self.assert_window_stays(self.main.queue_back.invoke)
            self.assertEqual(editor.tree.get_children(), ("1",))
            self.assertIs(editor.draft, draft)
            self.assert_window_stays(shelf.return_button.invoke)
            self.assertEqual(dock.mode, "hidden")
            self.assertEqual(dock.host.winfo_width(), self.root.winfo_width())

            self.assert_window_stays(self.main.library_button.invoke)
            if fullscreen:
                self.root.attributes("-fullscreen", False)
            else:
                self.root.state("normal")
            self.spin(lambda: self.root.state() == "normal" and dock.mode == "inset")
            self.assert_inset_aligned(dock)
            self.assertEqual(shelf.tree.selection(), (iid,))
            self.assertEqual(str(shelf.return_button.cget("text")), "收起")
            self.assert_window_stays(shelf.return_button.invoke)
            self.assertEqual(self.main.workspace_tabs.select(), str(self.main.editor_page))
            self.assertIs(editor.draft, draft)
            self.assertEqual(editor.tree.get_children(), ("1",))

    def test_maximized_book_list_and_work_page_remain_interactive(self):
        self.check_inset_book_list(fullscreen=False)

    def test_fullscreen_book_list_and_work_page_remain_interactive(self):
        self.check_inset_book_list(fullscreen=True)

    def test_normal_inset_keeps_draft_selection_and_preview_while_switching(self):
        self.root.geometry("1100x800+80+60")
        self.root.deiconify()
        editor = self.editor()
        draft = self.load_sample(editor)
        row, photo = editor.tree.selection(), editor._photo
        shelf = self.main.book_workspace
        shelf.add_paths([self.pdf])
        iid = str(shelf.book_id(self.pdf))
        with patch("book_dock_win.exterior_bounds") as native:
            self.assert_window_stays(self.main.library_button.invoke)
            self.assert_inset_aligned(shelf.dock)
            self.assertIs(shelf.window.winfo_toplevel(), self.root)
            self.assertIsNone(self.root.grab_current())
            self.assertTrue(editor.tree.winfo_ismapped())
            shelf.tree.selection_set(iid)
            self.assert_window_stays(self.main.library_button.invoke)
            self.assertEqual(self.main.workspace_tabs.select(), str(self.main.editor_page))
            self.assertIs(editor.draft, draft)
            self.assertIs(editor._photo, photo)
            self.assertEqual(editor.tree.selection(), row)
            self.assert_window_stays(self.main.library_button.invoke)
            self.assertEqual(shelf.tree.selection(), (iid,))
            self.assert_window_stays(self.main.open_write_queue)
            self.assert_inset_aligned(shelf.dock)
            self.assertEqual(self.main.workspace_tabs.select(), str(self.main.main_page))
            self.assertTrue(shelf.tree.winfo_ismapped())
            native.assert_not_called()

    def test_exterior_uses_other_side_until_preferred_side_fits_again(self):
        self.root.geometry("1000x760+400+60")
        self.root.deiconify()
        self.root.update()
        shelf = self.main.book_workspace
        with shelf.db as db:
            db.execute("INSERT OR REPLACE INTO preferences VALUES('dock_side','right')")
        shelf.add_paths([self.pdf])
        iid = str(shelf.book_id(self.pdf))
        space = {"left"}

        def available_bounds(owner, side, width):
            return self.exterior_panel_bounds(owner, side, width) if side in space else None

        with patch("book_dock_win.exterior_bounds", side_effect=available_bounds):
            self.assert_window_stays(self.main.library_button.invoke)
            self.assert_inset_aligned(shelf.dock)
            self.assertEqual(shelf.dock.side, "right")
            self.assert_window_stays(lambda: shelf.layout_menu.invoke("优先贴靠窗外"))
            self.assertEqual(shelf.dock.mode, "exterior")
            self.assertLessEqual(shelf.window.winfo_rootx() + shelf.window.winfo_width(),
                                 self.root.winfo_rootx())
            shelf.tree.selection_set(iid)
            self.root.update()
            space.clear()
            self.assert_window_stays(shelf.dock.layout)
            self.assert_inset_aligned(shelf.dock)
            self.assertTrue(shelf.dock.prefer_exterior)
            self.assertEqual(shelf.tree.selection(), (iid,))
            space.update(("left", "right"))
            self.assert_window_stays(shelf.dock.layout)
            self.assertEqual(shelf.dock.mode, "exterior")
            self.assertGreaterEqual(shelf.window.winfo_rootx(), self.root.winfo_rootx() + self.root.winfo_width())
            self.assertEqual(shelf.tree.selection(), (iid,))
            self.assertEqual(shelf.dock.side, "right")
            self.assertEqual(shelf.db.execute("SELECT value FROM preferences WHERE name='dock_side'")
                             .fetchone()[0], "right")
            self.assertEqual(shelf.db.execute("SELECT value FROM preferences WHERE name='prefer_exterior'")
                             .fetchone()[0], "1")
            self.assert_window_stays(lambda: shelf.layout_menu.invoke("优先贴靠窗外"))
            self.assert_inset_aligned(shelf.dock)
            self.assertEqual(shelf.db.execute("SELECT value FROM preferences WHERE name='prefer_exterior'")
                             .fetchone()[0], "0")
            self.assert_window_stays(self.main.library_button.invoke)

    def test_settings_stay_editable_next_to_inset_and_remember_unsaved_fields(self):
        self.root.geometry("1040x760+80+60")
        self.root.deiconify()
        shelf = self.main.book_workspace
        self.assert_window_stays(self.main.library_button.invoke)
        shelf_width = shelf.dock.panel_parent.winfo_width()
        self.main._show_recognition_settings("service")
        self.root.update()
        page = self.main.recognition_settings.page
        page.model.set("unsaved-model")
        self.assert_inset_aligned(shelf.dock)
        self.assertEqual(shelf.dock.panel_parent.winfo_width(), shelf_width)
        self.assertTrue(page.winfo_ismapped())
        self.assertGreaterEqual(page.winfo_rootx(), shelf.dock.host.winfo_rootx())
        self.assertLessEqual(page.winfo_rootx() + page.winfo_width(),
                             shelf.dock.host.winfo_rootx() + shelf.dock.host.winfo_width())
        self.assertEqual(shelf.dock.content.winfo_rootx(), shelf.dock.host.winfo_rootx())
        page.model.set("edit-with-books-open")
        self.assert_window_stays(self.main.library_button.invoke)
        self.assertIs(self.main.recognition_settings.page, page)
        self.assertEqual(self.main.workspace_tabs.select(), str(page))
        self.assertEqual(page.model.get(), "edit-with-books-open")
        self.assertNotEqual(self.main.recognition_profile.model, "edit-with-books-open")

    def test_compact_book_list_keeps_footer_and_navigation_inside_work_area(self):
        self.root.geometry("1000x720+50+40")
        self.root.deiconify()
        self.main.ui_scale.set(125)
        self.main._set_ui_scale()
        catalog = self.folder / "独立目录.json"
        catalog.write_text(json.dumps({"version": 1, "bookmarks": [
            {"title": "第一章 基础", "pdf_page": 1, "children": [
                {"title": "1.1 含有长标题的合成目录条目与示例", "pdf_page": 2}]}]}, ensure_ascii=False), encoding="utf-8")
        self.main.toc.set(str(catalog))
        self.main._preview()
        self.spin(lambda: not self.main.busy)
        editor = self.editor()
        self.spin(lambda: editor.draft is not None and not editor.busy and editor.tree.exists("1"))
        self.main.book_workspace.show()
        self.root.update()
        dock = self.main.book_dock

        def fully_visible(widget):
            self.assertTrue(widget.winfo_viewable())
            x, y = widget.winfo_rootx(), widget.winfo_rooty()
            right, bottom = x + widget.winfo_width(), y + widget.winfo_height()
            self.assertGreater(widget.winfo_width(), 5)
            parent = widget.master
            while parent is not None:
                self.assertGreaterEqual(x, parent.winfo_rootx(), str(widget))
                self.assertGreaterEqual(y, parent.winfo_rooty(), str(widget))
                self.assertLessEqual(right, parent.winfo_rootx() + parent.winfo_width(), str(widget))
                self.assertLessEqual(bottom, parent.winfo_rooty() + parent.winfo_height(), str(widget))
                parent = parent.master

        for side in ("left", "right"):
            if dock.side != side:
                self.main.book_workspace.switch_side()
            self.main._select_workspace(self.main.editor_page)
            self.root.update()
            self.assert_inset_aligned(dock)
            for name in ("预览写入…", "保存 JSON", "目录原页", "页面工具", "上一页", "下一页"):
                widget = next(w for w in editor._controls if "text" in w.keys() and w.cget("text") == name)
                fully_visible(widget)
                if name in ("上一页", "下一页"):
                    text_pixels = widget.tk.call("font", "measure", "PdfBody", name)
                    self.assertGreaterEqual(widget.winfo_width(), text_pixels + 10)
            fully_visible(editor.preview_page_entry)
            forward = editor._page_forward
            position = forward.winfo_rootx(), forward.winfo_rooty(), forward.winfo_width()
            editor.preview_page.set("2" if editor.preview_page.get() != "2" else "1")
            self.root.update_idletasks()
            self.assertEqual(forward.cget("text"), "前往")
            self.assertEqual((forward.winfo_rootx(), forward.winfo_rooty(), forward.winfo_width()), position)
            forward.invoke()
            self.assertEqual(editor._preview_key[1], int(editor.preview_page.get()))
            self.assertEqual(forward.cget("text"), "下一页")
            self.assertNotIn("confidence", editor.tree.cget("displaycolumns"))
            editor.tree.focus_force()
            editor.tree.selection_set("1")
            editor.tree.focus("1")
            editor._selected()
            editor._title_at_row()
            self.assertIn(editor.draft.entries[1].title, editor._title_tip.text)
            self.assertIn(editor.draft.entries[1].confidence, editor._title_tip.text)
            self.assertNotIn("printed", editor.tree.cget("displaycolumns"))
            editor.printed.set("3")
            self.assertTrue(editor._apply_auto(report=True))
            self.assertIn("printed", editor.tree.cget("displaycolumns"))
            editor.printed.set("")
            self.assertTrue(editor._apply_auto(report=True))
            self.assertNotIn("printed", editor.tree.cget("displaycolumns"))
            self.main._select_workspace(self.main.main_page)
            self.root.update()
            fully_visible(self.main.write_button)
            fully_visible(self.main.queue_back)

    def test_manual_resize_with_dock_open_survives_collapse_and_save(self):
        self.root.maxsize(2000, 1400)
        self.root.geometry("1100x800+80+60")
        self.root.deiconify()
        self.root.update()
        self.assert_window_stays(self.main.library_button.invoke)
        self.root.geometry("1210x810+115+90")
        self.spin(lambda: self.main._workspace_size == (1210, 810))
        self.assert_inset_aligned(self.main.book_dock)
        self.main._save_settings()
        self.assertEqual(gui_support.load_settings(self.settings)["geometry"], "1210x810")
        self.assert_window_stays(self.main.library_button.invoke)

    def test_standalone_header_stays_above_dock_and_opens_settings(self):
        editor = toc_editor.open_editor(self.root, self.main.executor, self.pdf,
                                        draft_dir=self.folder / "独立窗口草稿")
        self.extra_editors.append(editor)
        editor.window.geometry("1040x760+80+60")
        self.root.update()
        header = editor.settings_button.master
        toggle = next(widget for widget in header.winfo_children() if isinstance(widget, ttk.Button)
                      and widget.cget("text") == "书籍工作区")
        middle = header.winfo_rootx() + header.winfo_width() // 2
        self.assertLess(toggle.winfo_rootx() + toggle.winfo_width(), middle)
        self.assertGreater(editor.settings_button.winfo_rootx(), middle)

        def bounds():
            return (editor.window.geometry(), toggle.winfo_rootx(), toggle.winfo_rooty(),
                    editor.settings_button.winfo_rootx(), editor.settings_button.winfo_rooty())
        original = bounds()
        with patch("book_dock_win.exterior_bounds", return_value=None):
            toggle.invoke()
            self.root.update()
            self.assertEqual(bounds(), original)
            self.assert_inset_aligned(editor.book_workspace.dock)
            self.assertGreaterEqual(editor.book_workspace.window.winfo_rooty(),
                                    header.winfo_rooty() + header.winfo_height())
            editor.book_workspace.switch_side()
            self.root.update()
            self.assertEqual(bounds(), original)
            editor.settings_button.invoke()
        self.root.update()
        page = editor._local_settings.page
        dock = editor.book_workspace.dock
        self.assertTrue(page.winfo_ismapped())
        self.assertTrue(editor.book_workspace.tree.winfo_ismapped())
        self.assert_inset_aligned(dock)
        self.assertGreaterEqual(page.winfo_rootx(), dock.host.winfo_rootx())
        self.assertLessEqual(page.winfo_rootx() + page.winfo_width(),
                             dock.host.winfo_rootx() + dock.host.winfo_width())
        editor._local_settings.finish(False)
        self.root.update()
        self.assertEqual(bounds(), original)

    def test_main_and_editor_tasks_cannot_start_while_the_other_page_is_busy(self):
        editor = self.editor()
        operation = Mock()
        self.main.busy = True
        editor._run("generated", operation)
        self.assertFalse(editor.busy)
        self.assertFalse(operation.called)
        self.main.busy = False
        editor.busy = True
        with patch.object(self.main.executor, "submit") as submit:
            self.main._preview()
        submit.assert_not_called()
        self.assertFalse(self.main.busy)
        editor.busy = False

    def test_hidden_editor_remains_an_update_block_until_explicitly_closed(self):
        editor = self.editor()
        self.load_sample(editor)
        self.main.workspace_tabs.select(self.main.main_page)
        self.root.update()
        self.assertTrue(self.main.update_block_reason())
        editor.close()
        self.root.update()
        self.assertFalse(self.main.update_block_reason())

    def test_saved_editor_json_keeps_review_open_and_preserves_other_batch_items(self):
        other = self.folder / "已有目录的 第二本.pdf"
        other.write_bytes(self.pdf.read_bytes())
        other_toc = other.with_suffix(".toc.json")
        other_toc.write_text(json.dumps({"version": 1, "bookmarks": [
            {"title": "原有书签", "pdf_page": 2}
        ]}, ensure_ascii=False), encoding="utf8")
        self.main._handle_drop_paths([self.pdf, other, other_toc])
        selected = next(iid for iid, item in self.main.items.items() if item["pdf_path"] == self.pdf)
        self.main.file_tree.selection_set(selected)
        editor = self.editor()
        draft = self.load_sample(editor)
        self.assertEqual([row.confirmed for row in draft.entries], [True, False])
        self.spin(lambda: editor._photo is not None)
        target = self.folder / "人工校对 新目录.json"
        with patch.object(toc_editor.filedialog, "asksaveasfilename", return_value=str(target)):
            def save_and_return():
                editor.save_as()
                self.spin(lambda: editor._loaded_json == target and not editor.busy and not self.main.pending_editor_saves)
            self.assert_window_stays(save_and_return)
        self.assertEqual(self.main.workspace_tabs.select(), str(self.main.editor_page))
        self.assertIs(editor.draft, draft)
        self.assertEqual([row.confirmed for row in draft.entries], [True, False])
        self.assertEqual({item["pdf_path"] for item in self.main.items.values()}, {self.pdf, other})
        matched = next(item for item in self.main.items.values() if item["pdf_path"] == self.pdf)
        self.assertEqual(matched["toc_path"], target)
        self.assertIsNone(matched["plan"])
        self.assertFalse(matched["ready"])
        self.assertEqual(other.read_bytes(), self.pdf.read_bytes())
        self.assertEqual(json.loads(target.read_text(encoding="utf8"))["bookmarks"][0]["title"], "第一章 基础")

    def test_shared_window_geometry_and_topmost_preference_survive_close_and_reopen(self):
        # Keep requested sizes independent of the CI desktop's default cap.
        self.root.maxsize(2000, 1400)
        self.root.geometry("1040x780+80+60")
        self.root.deiconify()
        self.main.topmost.set(False)
        self.root.update()
        self.assertEqual(self.root.geometry().split("+", 1)[0], "1040x780")
        legacy_editor_geometry = self.main.editor_settings["editor_geometry"]
        self.assert_window_stays(self.main._open_editor)
        editor = self.main.editor
        self.assertIs(editor.topmost, self.main.topmost)
        self.root.geometry("1360x980+160+120")
        editor.topmost.set(True)
        editor._set_topmost()
        self.root.update()
        self.assertTrue(self.root.attributes("-topmost"))
        self.assert_window_stays(lambda: self.main.workspace_tabs.select(self.main.main_page))
        self.assertTrue(self.root.attributes("-topmost"))
        self.assert_window_stays(lambda: self.main.workspace_tabs.select(self.main.editor_page))
        self.assertTrue(self.root.attributes("-topmost"))
        self.main._close()
        self.assertTrue(self.main.closed)
        saved = gui_support.load_settings(self.settings)
        self.assertEqual(saved["geometry"].split("+", 1)[0], "1360x980")
        self.assertEqual(saved["editor_geometry"], legacy_editor_geometry)
        self.assertTrue(saved["topmost"])
        self.assertTrue(saved["editor_topmost"])
        self.root = TkinterDnD.Tk()
        self.root.maxsize(2000, 1400)
        self.root.withdraw()
        self.root.report_callback_exception = lambda *args, errors=self.callback_errors: errors.append(args)
        self.main = bookmarks_gui.BookmarkWindow(self.root, settings_path=self.settings)
        self.root.deiconify()
        self.root.update()
        self.assertEqual(self.root.geometry().split("+", 1)[0], "1360x980")
        self.assertTrue(self.root.attributes("-topmost"))
        self.assert_window_stays(self.main._open_editor)
        self.assertTrue(self.root.attributes("-topmost"))
        self.assertEqual(self.root.minsize(), (1000, 720))

    def test_topmost_change_from_either_page_keeps_one_shared_state_and_unfinished_work(self):
        self.root.deiconify()
        editor = self.editor()
        model = self.load_sample(editor)
        original, photo = deepcopy(asdict(model)), editor._photo
        editor.title.set("尚未提交的标题")
        editor._cancel_edit_timer()
        for page, enabled in ((self.main.main_page, True), (self.main.editor_page, False),
                              (self.main.editor_page, True), (self.main.main_page, False)):
            self.main.workspace_tabs.select(page)
            self.root.update()
            self.main.topmost.set(enabled)
            self.root.update()
            self.assertEqual(editor.topmost.get(), enabled)
            self.assertEqual(bool(self.root.attributes("-topmost")), enabled)
            self.assertEqual(asdict(model), original)
            self.assertIs(editor._photo, photo)
            self.assertEqual(editor.title.get(), "尚未提交的标题")
        self.assertFalse(self.errors)

    def test_old_editor_topmost_does_not_override_the_shared_main_preference(self):
        self.main.editor_settings["editor_topmost"] = True
        self.main.topmost.set(False)
        self.root.deiconify()
        self.editor()
        self.assertFalse(self.main.editor.topmost.get())
        self.assertFalse(self.root.attributes("-topmost"))

    def test_both_pages_use_only_the_single_window_pin_button(self):
        self.root.deiconify()
        self.editor()

        def pin_buttons(widget):
            found = []
            for child in widget.winfo_children():
                if isinstance(child, (ttk.Button, ttk.Checkbutton)) and child.cget("text") in ("置顶", "取消置顶"):
                    found.append(child)
                found.extend(pin_buttons(child))
            return found

        for page in (self.main.main_page, self.main.editor_page):
            self.main.workspace_tabs.select(page)
            self.root.update()
            self.assertEqual(pin_buttons(self.root), [self.main.titlebar_pin.button])
            self.assertTrue(self.main.titlebar_pin.button.winfo_ismapped())

    def test_hidden_editor_preferences_preserve_shared_geometry_and_legacy_standalone_geometry(self):
        self.root.maxsize(2000, 1400)
        self.root.geometry("1040x780+80+60")
        self.root.deiconify()
        self.root.update()
        legacy_editor_geometry = self.main.editor_settings["editor_geometry"]
        self.assert_window_stays(self.main._open_editor)
        editor = self.main.editor
        self.root.geometry("1360x980+160+120")
        self.root.update()
        self.assert_window_stays(lambda: self.main.workspace_tabs.select(self.main.main_page))
        geometry = self.root.geometry()
        editor.save_dir.set(str(self.folder))
        editor.save_mode.set("custom")
        self.root.update()
        saved = gui_support.load_settings(self.settings)
        self.assertEqual(self.root.geometry(), geometry)
        self.assertEqual(saved["geometry"].split("+", 1)[0], "1360x980")
        self.assertEqual(saved["editor_geometry"], legacy_editor_geometry)
        self.assertEqual(saved["toc_save_dir"], str(self.folder))
        self.assertEqual(saved["toc_save_mode"], "custom")
        self.assert_window_stays(lambda: self.main.workspace_tabs.select(self.main.editor_page))

    def test_immediate_close_cancels_initial_json_import_idle_callback(self):
        toc = self.folder / "已存在的目录.json"
        toc.write_text(json.dumps({"version": 1, "bookmarks": [
            {"title": "已有目录", "pdf_page": 2}
        ]}, ensure_ascii=False), encoding="utf8")
        self.main.toc.set(str(toc))
        background_errors = []
        self.root.tk.createcommand("bgerror", lambda message: background_errors.append(str(message)))
        self.main._open_editor()
        editor = self.main.editor
        self.assertIsNotNone(editor)
        editor.close()
        self.root.update()
        self.assertTrue(editor.closed)
        self.assertEqual(background_errors, [])
        self.assertEqual(self.callback_errors, [])
        self.assertEqual(self.main.workspace_tabs.select(), str(self.main.editor_page))
        self.assertIsNone(editor.draft)

    def test_closed_reading_editor_does_not_permanently_block_main_preview_or_write(self):
        editor = self.editor()
        started, release = threading.Event(), threading.Event()
        self.addCleanup(release.set)

        def reading():
            started.set()
            release.wait(5)
            return Draft(self.pdf, 4, [], [], {"offset": 0}, "合成读取任务", [])

        editor._run("draft", reading)
        self.spin(started.is_set)
        self.assertTrue(editor.busy)
        editor.close()
        self.assertTrue(editor.closed)
        toc = self.folder / "仅供写入计划校验的目录.json"
        toc.write_text(json.dumps({"version": 1, "bookmarks": [
            {"title": "只校验，不执行写入", "pdf_page": 2}
        ]}, ensure_ascii=False), encoding="utf8")
        with patch.object(self.main.executor, "submit") as submit:
            self.main._preview()
            preview_queued = [call.args[0] for call in submit.call_args_list]
            self.main._set_busy(False)
            record = self.main._record(self.pdf, toc)
            record.update(plan=bookmarks_gui.inspect_pdf(self.pdf, toc), ready=True)
            self.main._replace_items([record])
            submit.reset_mock()
            self.main._write()
            write_queued = [call.args[0] for call in submit.call_args_list]
            self.main._set_busy(False)
        release.set()
        self.assertEqual(preview_queued, [self.main._preview_worker])
        self.assertEqual(write_queued, [self.main._write_worker])

    def test_closed_main_releases_variable_trace_references_while_root_is_still_referenced(self):
        closed_main = self.main
        reference = weakref.ref(closed_main)
        closed_main._close()
        closed_main.executor.shutdown(wait=True, cancel_futures=True)
        self.assertTrue(closed_main.closed)
        self.main = None
        del closed_main
        gc.collect()
        self.assertIsNone(reference(), "已关闭主窗口仍被 Tcl 变量回调持有。")
        self.assertIsNotNone(self.root.tk)

    def test_retained_closed_editor_does_not_keep_closed_main_callbacks_alive(self):
        retained_editor = self.editor()
        retained_editor.close()
        closed_main = self.main
        reference = weakref.ref(closed_main)
        closed_main._close()
        closed_main.executor.shutdown(wait=True, cancel_futures=True)
        self.assertTrue(retained_editor.closed)
        self.main = None
        del closed_main
        gc.collect()
        self.assertIsNone(reference(), "已关闭目录工作台仍通过父窗口回调持有主窗口。")
        self.assertIsNotNone(self.root.tk)


if __name__ == "__main__":
    unittest.main()
