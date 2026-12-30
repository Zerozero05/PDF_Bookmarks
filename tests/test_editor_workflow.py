"""Resumable directory review uses temporary drafts and the existing Tk worker."""

from concurrent.futures import ThreadPoolExecutor
from copy import deepcopy
from dataclasses import asdict
import gc
import hashlib
import json
import os
from pathlib import Path
import tempfile
import threading
import time
import tkinter as tk
import unittest
from unittest.mock import Mock, patch

import pymupdf

import toc_editor
from toc_generation import Draft, DraftEntry


class EditorWorkflowTests(unittest.TestCase):
    def setUp(self):
        self.temporary = tempfile.TemporaryDirectory(prefix="pdf-editor-workflow-")
        self.folder = Path(self.temporary.name)
        self.pdf = self.folder / "中文 目录审校.pdf"
        with pymupdf.open() as document:
            for index in range(8):
                document.new_page().insert_text((72, 72), f"Page {index + 1}")
            document.save(self.pdf)
        self.pdf_hash = hashlib.sha256(self.pdf.read_bytes()).hexdigest()
        self.toc = self.pdf.with_suffix(".toc.json")
        self.toc.write_text(json.dumps({"version": 1, "bookmarks": [
            {"title": "原正式目录不能被暂存覆盖", "pdf_page": 2}
        ]}, ensure_ascii=False), encoding="utf8")
        self.toc_bytes = self.toc.read_bytes()
        self.drafts = self.folder / "drafts"
        self.root = tk.Tk()
        self.root.withdraw()
        self.executor = ThreadPoolExecutor(max_workers=1)
        self.editors = []
        self.errors = []
        self.dialogs = [
            patch.object(toc_editor.messagebox, "showerror", side_effect=lambda title, message, errors=self.errors, **kw: errors.append(str(message))),
            patch.object(toc_editor.messagebox, "showinfo"),
            patch.object(toc_editor.messagebox, "showwarning"),
            patch.object(toc_editor.messagebox, "askyesno", return_value=True),
        ]
        for dialog in self.dialogs:
            dialog.start()
        self.addCleanup(self.cleanup)
        self.editor = self.open()

    def cleanup(self):
        for editor in self.editors:
            if not editor.closed:
                editor.close()
        self.executor.shutdown(wait=True)
        try:
            self.root.update_idletasks()
            self.root.destroy()
        finally:
            for dialog in reversed(self.dialogs):
                dialog.stop()
            self.dialogs.clear()
            self.editor = self.root = self.executor = None
            self.editors.clear()
            editor = None
        try:
            self.assertEqual(hashlib.sha256(self.pdf.read_bytes()).hexdigest(), self.pdf_hash)
            self.assertEqual(self.toc.read_bytes(), self.toc_bytes)
        finally:
            self.temporary.cleanup()
            # Release mock call histories with Tk parents on the Tk thread.
            gc.collect()

    def open(self):
        editor = toc_editor.open_editor(self.root, self.executor, self.pdf, draft_dir=self.drafts)
        self.editors.append(editor)
        editor.window.geometry("1240x900+32000+32000")
        editor.window.attributes("-topmost", False)
        self.root.update_idletasks()
        return editor

    def sample(self):
        return Draft(self.pdf, 8, [
            DraftEntry(1, "第一章 基础", 1, 2, "高", "已核对章首", True),
            DraftEntry(2, "1.1 基本概念", 2, 3, "低", "请复核文字", False),
            DraftEntry(3, "1.1.1 细节", 3, None, "低", "目标页未知", False),
            DraftEntry(2, "1.2 极限", 4, 5, "高", "已核对目标", True),
            DraftEntry(1, "第二章 延伸", 5, 6, "高", "尚未确认", False),
        ], [1], {"offset": 1}, "本地测试识别", ["测试证据"])

    def spin(self, condition, timeout=5):
        deadline = time.monotonic() + timeout
        while time.monotonic() < deadline:
            self.root.update()
            if condition():
                return
            time.sleep(.01)
        self.fail("目录审校工作流未在时限内完成。")

    def load(self, editor=None):
        editor = editor or self.editor
        draft = self.sample()
        calls = []

        def recognize(*args, **kwargs):
            calls.append(threading.get_ident())
            return draft

        with patch.object(toc_editor, "generate_toc", side_effect=recognize):
            editor.generate()
            self.spin(lambda: editor.draft is draft and not editor.busy)
        self.assertIs(editor.executor, self.executor)
        self.assertTrue(calls)
        self.assertNotEqual(calls[0], threading.get_ident())
        editor.auto_save.set(False)
        return draft

    def choose(self, index, editor=None):
        editor = editor or self.editor
        editor.tree.selection_set(str(index))
        editor.tree.focus(str(index))
        editor._selected()

    def snapshot(self, editor=None):
        return deepcopy(asdict((editor or self.editor).draft))

    def draft_files(self):
        return sorted(self.drafts.rglob("*.json")) if self.drafts.exists() else []

    def test_row_notice_expires_without_erasing_a_newer_message(self):
        self.load()
        ed = self.editor
        self.choose(2)
        ed.confirm_selected()
        self.root.update()
        self.assertIn("还需定位", ed.status.get())
        self.choose(1)
        self.assertNotIn("还需定位", ed.status.get())
        self.choose(2)
        ed.confirm_selected()
        ed.status.set("未能保存草稿，请检查目录权限。")
        self.choose(0)
        self.assertEqual(ed.status.get(), "未能保存草稿，请检查目录权限。")
        self.choose(2)
        ed.confirm_selected()
        ed.target.set("4")
        ed.update_entry()
        self.assertNotIn("还需定位", ed.status.get())

    def test_issue_return_preserves_actual_page_scale_and_scroll_not_a_stale_destination(self):
        self.load()
        ed = self.editor
        self.choose(1)
        ed.preview_page.set("7")
        ed.show_page()
        self.spin(lambda: ed._displayed_page == 7)
        ed.zoom_preview(2)
        self.spin(lambda: ed._displayed_page == 7 and ed._displayed_token == ed._render_token)
        self.root.update()
        ed.canvas.xview_moveto(0.12)
        ed.canvas.yview_moveto(0.27)
        before = ed.canvas.xview()[0], ed.canvas.yview()[0]
        self.assertGreater(min(before), 0)
        ed._toggle_issue_lane(2)
        ed.preview_page.set("6")
        ed.show_page()
        self.spin(lambda: ed._displayed_page == 6)
        ed.reset_preview_zoom()
        ed._toggle_issue_lane()
        self.spin(lambda: ed._displayed_page == 7)
        self.root.update()
        self.assertEqual(ed._index(), 1)
        self.assertEqual(ed.preview_zoom.get(), "200%")
        self.assertAlmostEqual(ed.canvas.xview()[0], before[0], delta=0.002)
        self.assertAlmostEqual(ed.canvas.yview()[0], before[1], delta=0.002)
        self.assertEqual(ed.draft.entries[1].pdf_page, 3)
        ed._toggle_issue_lane()
        ed.draft.entries[1].pdf_page = 4
        ed._toggle_issue_lane()
        self.spin(lambda: ed._displayed_page == 4)
        self.assertEqual(ed.preview_page.get(), "4")

    def test_manual_draft_accepts_pending_unknown_targets_without_exporting_json(self):
        self.load()
        expected = self.snapshot()
        self.assertTrue(self.editor.save_draft())
        self.assertTrue(self.draft_files())
        self.assertEqual(self.snapshot(), expected)
        self.assertFalse(self.errors)
        with patch.object(toc_editor.filedialog, "asksaveasfilename") as choose:
            self.editor.save()
        choose.assert_not_called()
        self.assertIn("目标页未知", self.editor.save_problem.get())
        self.assertEqual(self.editor.tree.selection(), ("2",))
        self.assertFalse(self.errors)
        self.assertEqual(self.toc.read_bytes(), self.toc_bytes)

    def test_loaded_document_collapses_source_and_progress_tracks_the_whole_directory(self):
        self.assertEqual(self.editor.source_tabs.winfo_manager(), "pack")
        self.editor.recognition_profile.require_confirmation = True
        self.load()
        self.assertEqual(self.editor.review_progress.winfo_manager(), "grid")
        self.assertEqual(self.editor.shortcut_hint.winfo_manager(), "pack")
        self.assertFalse(self.editor.source_tabs.winfo_manager())
        self.assertEqual(float(self.editor.review_progress.cget("maximum")), 5)
        self.assertEqual(float(self.editor.review_progress.cget("value")), 2)
        before = self.snapshot()
        self.editor.search_text.set("基本概念")
        self.editor._filter_changed()
        self.assertEqual(len(self.editor._visible_indices), 1)
        self.assertEqual(float(self.editor.review_progress.cget("maximum")), 5)
        self.assertEqual(float(self.editor.review_progress.cget("value")), 2)
        self.editor.source_toggle.invoke()
        self.assertEqual(self.editor.source_tabs.winfo_manager(), "pack")
        self.editor.focus_mode.set(True)
        self.assertFalse(self.editor.source_tabs.winfo_manager())
        self.editor.focus_mode.set(False)
        self.assertEqual(self.editor.source_tabs.winfo_manager(), "pack")
        self.assertEqual(self.snapshot(), before)

    def test_save_destination_editor_follows_the_selected_mode(self):
        self.assertFalse(self.editor._save_dir_entry.winfo_manager())
        self.editor.save_mode.set("custom")
        self.editor.save_dir.set(str(self.folder))
        self.assertEqual(self.editor._save_dir_entry.winfo_manager(), "grid")
        self.assertEqual(self.editor._save_dir_button.winfo_manager(), "grid")
        self.assertIn(str(self.toc), self.editor._save_location_tip.text)
        self.editor.save_mode.set("source")
        self.assertFalse(self.editor._save_dir_entry.winfo_manager())
        self.assertEqual(self.editor.save_dir.get(), str(self.folder))

    def test_restore_preserves_incomplete_raw_fields_and_review_state(self):
        self.load()
        expected = self.snapshot()
        self.choose(1)
        self.editor.title.set("")
        self.editor.target.set("尚未填完")
        self.assertTrue(self.editor.save_draft())
        self.editor.close()
        self.editor = self.open()
        self.assertTrue(self.editor.restore_draft())
        self.assertEqual(self.snapshot(), expected)
        self.assertEqual(self.editor._editing_index, 1)
        self.assertEqual(self.editor.title.get(), "")
        self.assertEqual(self.editor.target.get(), "尚未填完")
        self.editor.save()
        self.assertIn("标题", self.editor.save_problem.get())
        self.assertFalse(self.errors)
        self.assertEqual(self.editor.target.get(), "尚未填完")

    def test_matching_book_offers_restore_at_status_row(self):
        self.load()
        self.choose(3)
        expected = self.snapshot()
        self.assertTrue(self.editor.save_draft())
        self.editor.close()
        self.editor = self.open()
        self.spin(lambda: self.editor.restore_draft_button.winfo_manager() == "grid")
        other = self.pdf.with_name("无草稿的书.pdf")
        other.write_bytes(self.pdf.read_bytes())
        self.editor.pdf.set(str(other))
        self.assertFalse(self.editor.restore_draft_button.winfo_manager())
        self.spin(lambda: self.editor._draft_offer_after is None)
        self.assertFalse(self.editor.restore_draft_button.winfo_manager())
        self.assertIsNone(self.editor.draft)
        self.editor.pdf.set(str(self.pdf))
        self.spin(lambda: self.editor.restore_draft_button.winfo_manager() == "grid")
        self.editor.restore_draft_button.invoke()
        self.assertEqual(self.snapshot(), expected)
        self.assertEqual(self.editor.tree.selection(), ("3",))
        self.assertIn("核对标题和目标页", self.editor.status.get())
        order = self.editor._footer.master.pack_slaves()
        self.assertLess(order.index(self.editor._footer), order.index(self.editor._draft_bar))
        self.assertFalse(self.editor.restore_draft_button.winfo_manager())
        self.assertFalse(self.errors)

    def test_new_draft_offers_repair_and_browsing_does_not_recount_the_outline(self):
        self.load()
        button = self.editor._draft_repair_button
        self.assertEqual(button.winfo_manager(), "grid")
        with patch.object(self.editor, "_update_summary", wraps=self.editor._update_summary) as recount:
            for index in (3, 4, 1, 0):
                self.choose(index)
            recount.assert_not_called()
        button.invoke()
        self.spin(lambda: not self.editor.busy)
        self.assertEqual(self.editor.draft.entries[2].pdf_page, 4)
        self.assertFalse(button.winfo_manager())
        self.assertFalse(self.errors)

    def test_restored_missing_count_runs_existing_one_step_repair_and_tracks_undo(self):
        self.load()
        self.choose(0)
        self.editor.save_draft()
        self.editor.close()
        self.editor = self.open()
        self.assertTrue(self.editor.restore_draft())
        button = self.editor._draft_repair_button
        before = deepcopy(self.editor.draft.entries)
        self.assertEqual(button.cget("text"), "1 项待定位 · 补全")
        self.assertEqual(button.winfo_manager(), "grid")
        button.invoke()
        self.spin(lambda: not self.editor.busy)
        self.assertEqual(self.editor.draft.entries[2].pdf_page, 4)
        self.assertFalse(button.winfo_manager())
        review = self.editor._review_repairs_button
        self.assertEqual(review.winfo_manager(), "grid")
        self.assertEqual(review.cget("text"), "查看补全 1 项")
        review.invoke()
        self.assertEqual(self.editor.tree.selection(), ("2",))
        self.assertEqual([e.confirmed for e in self.editor.draft.entries], [e.confirmed for e in before])
        self.editor.undo()
        self.assertEqual(self.editor.draft.entries, before)
        self.assertEqual(button.winfo_manager(), "grid")
        self.assertFalse(review.winfo_manager())
        self.assertFalse(self.errors)

    def test_save_problem_remains_visible_through_review_navigation(self):
        self.assertTrue(self.editor.issues_button.instate(("disabled",)))
        self.load()
        self.choose(0)
        with patch.object(toc_editor, "save_toc") as export:
            self.editor.save()
            export.assert_not_called()
        note = self.editor.save_problem.get()
        self.assertIn("目标页未知", note)
        self.assertEqual(self.editor.tree.selection(), ("2",))
        self.assertEqual(self.editor._save_problem_label.winfo_manager(), "pack")
        self.editor.next_pending_button.invoke()
        self.assertEqual(self.editor.tree.selection(), ("1",))
        self.assertEqual(self.editor.save_problem.get(), note)
        self.editor.issues_button.invoke()
        self.assertTrue(self.editor._review_windows["issues"].winfo_exists())
        self.assertEqual(self.editor.save_problem.get(), note)
        self.choose(2)
        self.editor.target.set("4")
        self.editor.update_entry()
        self.assertEqual(self.editor.draft.entries[2].pdf_page, 4)
        self.assertFalse(self.editor.draft.entries[2].confirmed)
        self.assertFalse(self.editor.save_problem.get())
        self.assertEqual(self.toc.read_bytes(), self.toc_bytes)

    def test_pdf_stat_change_refuses_restore_and_blocks_automatic_overwrite(self):
        self.load()
        self.assertTrue(self.editor.save_draft())
        saved = {path: path.read_bytes() for path in self.draft_files()}
        previous = self.snapshot()
        stat = self.pdf.stat()
        os.utime(self.pdf, ns=(stat.st_atime_ns, stat.st_mtime_ns + 2_000_000_000))
        self.assertFalse(self.editor.restore_draft())
        self.assertTrue(self.errors)
        self.assertEqual(self.snapshot(), previous)
        self.editor.auto_save.set(True)
        self.editor.title.set("不能覆盖旧恢复证据")
        self.editor.update_entry()
        deadline = time.monotonic() + 1.8
        while time.monotonic() < deadline:
            self.root.update()
            time.sleep(.01)
        self.assertEqual({path: path.read_bytes() for path in self.draft_files()}, saved)

    def test_undo_redo_restores_title_confidence_note_and_confirmation(self):
        self.load()
        before = self.snapshot()
        self.editor.title.set("第一章 手工校对后的基础")
        self.editor.update_entry()
        after = self.snapshot()
        self.assertFalse(self.editor.draft.entries[0].confirmed)
        self.editor.undo()
        self.assertEqual(self.snapshot(), before)
        self.editor.redo()
        self.assertEqual(self.snapshot(), after)

    def test_undo_redo_of_add_and_delete_preserves_original_entries(self):
        self.load()
        original = self.snapshot()
        self.choose(1)
        self.editor.add_entry()
        added = self.snapshot()
        self.assertEqual(len(self.editor.draft.entries), 6)
        self.editor.delete_entry()
        self.assertEqual(self.snapshot(), original)
        self.editor.undo()
        self.assertEqual(self.snapshot(), added)
        self.editor.undo()
        self.assertEqual(self.snapshot(), original)
        self.editor.redo()
        self.assertEqual(self.snapshot(), added)
        self.editor.redo()
        self.assertEqual(self.snapshot(), original)

    def test_undo_redo_of_level_change_restores_confirmed_entry_and_targets(self):
        self.load()
        self.choose(3)
        before = self.snapshot()
        self.assertTrue(self.editor.set_selected_levels(level=1))
        after = self.snapshot()
        self.assertEqual(self.editor.draft.entries[3].level, 1)
        self.assertFalse(self.editor.draft.entries[3].confirmed)
        self.editor.undo()
        self.assertEqual(self.snapshot(), before)
        self.editor.redo()
        self.assertEqual(self.snapshot(), after)

    def test_undo_redo_of_mapping_restores_targets_evidence_and_confirmation(self):
        self.load()
        before = self.snapshot()
        self.editor.offset.set("2")
        self.editor.apply_offset()
        after = self.snapshot()
        self.assertEqual(self.editor.draft.mapping, {"offset": 2})
        self.assertEqual([entry.pdf_page for entry in self.editor.draft.entries], [3, 4, 5, 6, 7])
        self.assertFalse(any(entry.confirmed for entry in self.editor.draft.entries))
        self.editor.undo()
        self.assertEqual(self.snapshot(), before)
        self.editor.redo()
        self.assertEqual(self.snapshot(), after)

    def test_filters_keep_original_row_ids_and_do_not_renumber_the_draft(self):
        self.load()
        before = self.snapshot()
        self.assertEqual(self.editor.view_mode.get(), "详细表格")
        for mode, wanted in (("待确认", ("1", "2", "4")), ("低可信", ("1", "2")),
                             ("未知页码", ("2",)), ("全部", ("0", "1", "2", "3", "4"))):
            with self.subTest(mode=mode):
                self.editor.filter_mode.set(mode)
                self.editor._filter_changed()
                self.assertEqual(self.editor.tree.get_children(), wanted)
                self.assertEqual(self.snapshot(), before)

    def test_search_and_filter_commit_valid_edit_to_original_index(self):
        self.load()
        self.choose(3)
        self.editor.title.set("1.2 校对后的极限")
        self.editor.search_text.set("校对后的极限")
        self.editor._filter_changed()
        self.assertEqual(self.editor.tree.get_children(), ("3",))
        self.assertEqual(self.editor.draft.entries[3].title, "1.2 校对后的极限")
        self.assertFalse(self.editor.draft.entries[3].confirmed)
        self.editor.title.set("1.2 再次核对极限")
        self.editor.update_entry()
        self.assertEqual(self.editor.draft.entries[0].title, "第一章 基础")
        self.assertEqual(self.editor.draft.entries[3].title, "1.2 再次核对极限")

    def test_invalid_fields_block_filter_change_without_losing_unfinished_text(self):
        self.load()
        self.choose(1)
        before = self.snapshot()
        rows = self.editor.tree.get_children()
        self.editor.target.set("abc")
        self.editor.filter_mode.set("未知页码")
        self.editor._filter_changed()
        self.assertEqual(self.editor.target.get(), "abc")
        self.assertEqual(self.editor._editing_index, 1)
        self.assertEqual(self.editor.tree.get_children(), rows)
        self.assertEqual(self.snapshot(), before)

    def test_next_pending_skips_confirmed_and_wraps_without_changing_data(self):
        self.load()
        before = self.snapshot()
        self.choose(0)
        for expected in (1, 2, 4, 1):
            self.editor.next_pending()
            self.assertEqual(self.editor._editing_index, expected)
        self.assertEqual(self.snapshot(), before)

    def press_enter(self, widget, key="Return"):
        self.root.update()
        widget.focus_force()
        self.root.update()
        if key == "KP_Enter" and self.root.tk.call("tk", "windowingsystem") == "win32":
            # Windows Tk cannot synthesize a separate KP_Enter keycode. Dispatch
            # its registered Tcl callback; normal Return uses a real Tk event.
            binding = widget.bind("<KP_Enter>")
            self.assertTrue(binding, "数字键盘 Enter 尚未绑定")
            widget.tk.call(binding.split("[", 1)[1].split(" ", 1)[0])
        else:
            widget.event_generate(f"<{key}>")
        self.root.update()

    def test_enter_confirms_selected_row_and_previews_next_pending(self):
        self.load()
        self.choose(4)
        self.press_enter(self.editor.tree)
        self.assertTrue(self.editor.draft.entries[4].confirmed)
        self.assertEqual(self.editor.tree.item("4", "values")[-1], "✓ 已确认")
        self.assertEqual(self.editor.tree.selection(), ("1",))
        self.assertEqual(self.editor._editing_index, 1)
        self.assertEqual(self.editor.preview_page.get(), "3")
        self.assertFalse(self.editor.confirmed.get())
        self.assertIn("已确认 3/5", self.editor._summary_tip.text)
        self.assertNotIn("已确认", self.editor.summary.get())
        self.assertFalse(self.errors)

    def test_keypad_enter_confirms_multiple_rows_as_one_undoable_draft_change(self):
        self.load()
        self.choose(1)
        self.editor.tree.selection_set("1", "4")
        before = self.snapshot()
        self.press_enter(self.editor.tree, "KP_Enter")
        after = self.snapshot()
        self.assertEqual([item.confirmed for item in self.editor.draft.entries], [True, True, False, True, True])
        self.assertEqual(self.editor.tree.selection(), ("2",))
        for old, new in zip(before["entries"], after["entries"]):
            self.assertEqual({k: v for k, v in old.items() if k != "confirmed"},
                             {k: v for k, v in new.items() if k != "confirmed"})
        self.editor.undo()
        self.assertEqual(self.snapshot(), before)
        self.editor.redo()
        self.assertEqual(self.snapshot(), after)
        self.assertTrue(self.editor.save_draft())
        state = self.editor.store.load(self.pdf)
        self.assertEqual(state["draft"]["entries"], after["entries"])
        self.assertEqual(self.toc.read_bytes(), self.toc_bytes)

    def test_enter_rejects_whole_selection_with_unknown_or_out_of_range_target(self):
        self.load()
        self.choose(1)
        self.editor.tree.selection_set("1", "2")
        before = self.snapshot()
        self.press_enter(self.editor.tree)
        self.assertEqual(self.snapshot(), before)
        self.assertEqual(self.editor.tree.selection(), ("1", "2"))
        self.assertEqual(self.errors, [])
        self.assertIn("补全缺失目标页", self.editor.status.get())
        self.assertEqual(self.editor.repair_targets_button.winfo_manager(), "place")
        self.editor.draft.entries[2].pdf_page = 9
        before = self.snapshot()
        self.press_enter(self.editor.tree)
        self.assertEqual(self.snapshot(), before)
        self.assertEqual(self.editor.tree.selection(), ("1", "2"))

    def test_enter_rejects_empty_title_in_nonfocused_selected_row(self):
        self.load()
        self.choose(1)
        self.editor.draft.entries[4].title = " "
        self.editor.tree.selection_set("1", "4")
        before = self.snapshot()
        self.press_enter(self.editor.tree)
        self.assertEqual(self.snapshot(), before)
        self.assertTrue(self.errors)

    def test_enter_pending_filter_selects_first_remaining_without_skipping(self):
        self.load()
        self.editor.filter_mode.set("待确认")
        self.editor._filter_changed()
        self.choose(1)
        with patch.object(self.editor.tree, "insert", wraps=self.editor.tree.insert) as insert:
            self.press_enter(self.editor.tree)
            insert.assert_not_called()
        self.assertTrue(self.editor.draft.entries[1].confirmed)
        self.assertEqual(self.editor.tree.get_children(), ("2", "4"))
        self.assertEqual(self.editor.tree.selection(), ("2",))
        self.assertEqual(self.editor._editing_index, 2)

    def test_enter_low_confidence_keeps_its_rating_and_row(self):
        self.load()
        self.editor.filter_mode.set("低可信")
        self.editor.draft.entries[1].confidence = "低"
        self.editor._filter_changed()
        self.choose(1)
        with patch.object(self.editor.tree, "insert", wraps=self.editor.tree.insert) as insert:
            self.press_enter(self.editor.tree)
            insert.assert_not_called()
        self.assertEqual(self.editor.tree.set("1", "confidence"), "低")
        self.assertEqual(self.editor.tree.set("1", "confirmed"), "✓ 已确认")

    def test_enter_tree_search_uses_original_indices_and_skips_context_parents(self):
        self.load()
        self.editor.view_mode.set("目录树")
        self.editor.search_text.set("1.1")
        self.editor._filter_changed()
        self.choose(1)
        self.press_enter(self.editor.tree)
        self.assertTrue(self.editor.draft.entries[1].confirmed)
        self.assertEqual(self.editor.tree.selection(), ("2",))
        self.assertEqual(self.editor.tree.parent("2"), "1")
        self.assertFalse(self.editor.draft.entries[4].confirmed)

    def test_enter_completion_keeps_selection_and_does_not_export(self):
        self.load()
        self.editor.draft.entries[2].pdf_page = 4
        for entry in self.editor.draft.entries:
            entry.confirmed = True
        self.editor.draft.entries[4].confirmed = False
        self.editor._refresh(4)
        self.press_enter(self.editor.tree)
        self.assertTrue(all(entry.confirmed for entry in self.editor.draft.entries))
        self.assertEqual(self.editor.tree.selection(), ("4",))
        self.assertTrue(self.editor.confirmed.get())
        self.assertIn("没有待核对项", self.editor.status.get())
        self.assertEqual(self.toc.read_bytes(), self.toc_bytes)
        self.editor.filter_mode.set("待确认")
        self.editor._filter_changed()
        self.press_enter(self.editor.tree)
        self.assertEqual(self.editor.tree.selection(), ())
        self.assertFalse(self.errors)

    def test_enter_busy_or_no_selection_does_not_confirm(self):
        self.load()
        self.choose(1)
        before = self.snapshot()
        self.editor._set_busy(True)
        self.press_enter(self.editor.tree)
        self.assertEqual(self.snapshot(), before)
        self.editor._set_busy(False)
        self.editor.tree.selection_remove(*self.editor.tree.selection())
        self.press_enter(self.editor.tree)
        self.assertEqual(self.snapshot(), before)

    def test_search_enter_and_keypad_enter_filter_without_confirming(self):
        self.load()
        search = next(widget for widget in self.editor._controls
                      if isinstance(widget, toc_editor.ttk.Entry)
                      and str(widget.cget("textvariable")) == str(self.editor.search_text))
        before = self.snapshot()
        for key in ("Return", "KP_Enter"):
            with self.subTest(key=key):
                self.editor.search_text.set("")
                self.editor._filter_changed()
                self.editor.search_text.set("极限")
                self.press_enter(search, key)
                self.assertEqual(self.editor.tree.get_children(), ("3",))
                self.assertEqual(self.editor._editing_index, 3)
                self.assertEqual(self.snapshot(), before)
                self.assertIs(self.editor.window.focus_get(), search)

    def test_edit_entry_enter_commits_text_without_confirming_or_advancing(self):
        self.load()
        self.choose(1)
        self.editor._fields_toggle.invoke()
        title_entry = next(widget for widget in self.editor._controls
                           if isinstance(widget, toc_editor.ttk.Entry)
                           and str(widget.cget("textvariable")) == str(self.editor.title))
        self.editor.title.set("1.1 新标题")
        self.press_enter(title_entry)
        self.assertEqual(self.editor.draft.entries[1].title, "1.1 新标题")
        self.assertFalse(self.editor.draft.entries[1].confirmed)
        self.assertFalse(self.editor.draft.entries[4].confirmed)
        self.assertEqual(self.editor._editing_index, 1)

    def test_enter_preserves_invalid_unfinished_edit_and_selection(self):
        self.load()
        self.choose(1)
        before = self.snapshot()
        self.editor.target.set("尚未填完")
        self.press_enter(self.editor.tree)
        self.assertEqual(self.snapshot(), before)
        self.assertEqual(self.editor.target.get(), "尚未填完")
        self.assertEqual(self.editor.tree.selection(), ("1",))
        self.assertTrue(self.errors)

    def test_directory_tree_has_real_parents_and_preserves_original_ids_and_pages(self):
        self.load()
        before = self.snapshot()
        self.choose(3)
        self.editor.view_mode.set("目录树")
        self.editor._view_changed()
        self.assertEqual(self.editor.tree.get_children(), ("0", "4"))
        self.assertEqual(self.editor.tree.get_children("0"), ("1", "3"))
        self.assertEqual(self.editor.tree.get_children("1"), ("2",))
        self.assertEqual(self.editor.tree.parent("2"), "1")
        self.assertEqual(self.editor._editing_index, 3)
        self.assertEqual(self.snapshot(), before)
        self.editor.view_mode.set("详细表格")
        self.editor._view_changed()
        self.assertEqual(self.editor.tree.get_children(), ("0", "1", "2", "3", "4"))
        self.assertEqual(self.snapshot(), before)

    def test_automatic_draft_uses_only_explicit_local_draft_directory(self):
        self.load()
        self.editor.auto_save.set(True)
        self.editor.title.set("第一章 已自动暂存的审校")
        self.editor.update_entry()
        self.spin(lambda: self.draft_files() and any("已自动暂存的审校" in path.read_text(encoding="utf8")
                                                   for path in self.draft_files()))
        self.assertTrue(all(path.is_relative_to(self.drafts) for path in self.draft_files()))
        self.assertEqual(self.toc.read_bytes(), self.toc_bytes)
        self.assertFalse(self.errors)

    def test_invalid_numbering_options_reject_restore_without_replacing_live_objects(self):
        self.load()
        current = self.editor.draft
        entries = tuple(current.entries)
        before = self.snapshot()
        state = self.editor._history_state()
        state["options"]["numbering_meta"] = [["不完整编号记录"]] * len(entries)
        saved = self.editor.store.save(self.pdf, state)
        original = saved.read_bytes()
        self.assertFalse(self.editor.restore_draft())
        self.assertTrue(self.errors)
        self.assertIn("编号", self.errors[-1])
        self.assertIs(self.editor.draft, current)
        self.assertTrue(all(restored is previous for restored, previous in zip(current.entries, entries)))
        self.assertEqual(self.snapshot(), before)
        self.assertEqual(saved.read_bytes(), original)

    def test_manual_replacement_archives_corrupt_draft_after_explicit_yes_only(self):
        self.load()
        self.assertTrue(self.editor.save_draft())
        canonical = self.editor.store.path_for(self.pdf)
        damaged = b'{"schema_version":1,\n"unfinished":\x00'
        canonical.write_bytes(damaged)
        with patch.object(toc_editor.messagebox, "askyesno", return_value=True) as question:
            self.assertFalse(self.editor.save_draft(report=False))
            question.assert_not_called()
            self.assertEqual(canonical.read_bytes(), damaged)
            self.assertEqual(list(self.drafts.glob("*.backup.json")), [])
            self.assertTrue(self.editor.save_draft())
            question.assert_called_once()
        backups = list(self.drafts.glob("*.backup.json"))
        self.assertEqual(len(backups), 1)
        self.assertEqual(backups[0].read_bytes(), damaged)
        self.assertNotEqual(canonical.read_bytes(), damaged)
        restored = self.editor.store.load(self.pdf)
        self.assertEqual(restored["draft"]["entries"][0]["title"], self.editor.draft.entries[0].title)
        self.assertFalse(self.errors)

    def test_restore_recovers_preview_page_scale_and_target_toc_or_source_context(self):
        self.load()
        self.choose(1)
        entry = self.editor.draft.entries[1]
        entry.source_page = 1
        entry.source_rect = (.05, .08, .45, .14)
        before = self.snapshot()
        for kind, page, scale in (("target", "3", 1.25), ("toc", "1", 1.5), ("source", "1", 1.75)):
            with self.subTest(preview_kind=kind):
                self.editor._preview_kind = kind
                self.editor.preview_page.set(page)
                self.editor._preview_scale = scale
                self.editor.preview_zoom.set(f"{scale:.0%}")
                self.editor.show_page()
                self.spin(lambda: self.editor._photo is not None and self.editor._displayed_page == int(page))
                self.assertTrue(self.editor.save_draft())
                self.editor._preview_kind = "target"
                self.editor.preview_page.set("8")
                self.editor._preview_scale = .5
                self.editor.preview_zoom.set("50%")
                self.editor.show_page()
                self.spin(lambda: self.editor._displayed_page == 8)
                self.assertTrue(self.editor.restore_draft())
                self.spin(lambda: self.editor._photo is not None and self.editor._displayed_page == int(page))
                self.assertEqual(self.editor.preview_page.get(), page)
                self.assertEqual(self.editor._preview_kind, kind)
                self.assertEqual(self.editor._preview_scale, scale)
                self.assertEqual(self.editor.preview_zoom.get(), f"{scale:.0%}")
                self.assertEqual(self.snapshot(), before)
        self.assertFalse(self.errors)

    def test_restore_under_active_filter_keeps_saved_fields_on_their_original_entry(self):
        self.load()
        self.choose(0)
        before = self.snapshot()
        self.assertTrue(self.editor.save_draft())
        self.editor.search_text.set("极限")
        self.editor._filter_changed()
        self.assertEqual(self.editor.tree.get_children(), ("3",))
        self.assertEqual(self.editor._editing_index, 3)
        self.assertTrue(self.editor.restore_draft())
        self.editor.update_entry()
        self.assertEqual(self.snapshot(), before)
        self.assertEqual(self.editor._editing_index, 0)
        self.assertEqual(self.editor.title.get(), "第一章 基础")
        self.assertFalse(self.errors)

    def test_cancel_close_after_export_keeps_event_polling_and_reports_export_once(self):
        self.load()
        for index, entry in enumerate(self.editor.draft.entries):
            entry.pdf_page = index + 2
            entry.confirmed = True
        self.editor._refresh()
        self.editor.on_settings_changed = Mock()
        self.addCleanup(setattr, self.editor, "on_settings_changed", None)
        self.editor.on_saved = Mock()
        export_dir = self.folder / "正式导出"
        export_dir.mkdir()
        self.editor.save_dir.set(str(export_dir))
        self.editor.save_mode.set("custom")
        exported = export_dir / self.toc.name
        with patch.object(toc_editor.messagebox, "askyesnocancel", return_value=None) as question:
            self.editor.save()
            self.spin(lambda: self.editor.on_saved.called)
            question.assert_called_once()
            self.assertFalse(self.editor.closed)
            self.assertTrue(exported.is_file())
            self.editor.on_saved.assert_called_once_with(self.pdf, exported)
            self.editor.preview_page.set("7")
            self.editor.show_page()
            self.spin(lambda: self.editor._displayed_page == 7)
            self.editor.on_saved.assert_called_once_with(self.pdf, exported)
        self.assertFalse(self.errors)


if __name__ == "__main__":
    unittest.main()
