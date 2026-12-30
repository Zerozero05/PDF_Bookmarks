"""Real Tk commands for the chapter workflow, including cancel and undo."""
import tkinter as tk
from tkinter import ttk
import unittest

import test_editor_region_ui as fixtures


class OutlineWorkflowUITests(unittest.TestCase):
    setUp = fixtures.EditorRegionUITests.setUp
    tearDown = fixtures.EditorRegionUITests.tearDown
    draft = fixtures.EditorRegionUITests.draft
    spin = fixtures.EditorRegionUITests.spin
    select = fixtures.EditorRegionUITests.select
    show = fixtures.EditorRegionUITests.show
    event = fixtures.EditorRegionUITests.event

    def test_tools_search_and_reject_stale_chapter(self):
        from outline_actions import chapter
        self.select(1)
        ed = self.editor
        ed.open_outline_tools()
        dialog = ed._review_windows["tools"]
        self.assertLessEqual(len(next(c for c in dialog.body.winfo_children()
                                      if isinstance(c, ttk.Treeview)).get_children()), 6)
        group = next(c for c in dialog.body.winfo_children() if isinstance(c, ttk.Frame))
        search = next(c for c in group.winfo_children() if isinstance(c, ttk.Entry)
                      and not isinstance(c, ttk.Combobox))
        search.insert(0, "迁移 版本")
        tree = next(c for c in dialog.body.winfo_children() if isinstance(c, ttk.Treeview))
        self.assertEqual(len(tree.get_children()), 1)
        dialog.destroy()
        chapter(ed)
        dialog = ed._review_windows["chapter_text"]
        ed.draft.entries[1].title = "Manually changed"
        button = next(w for w in dialog.footer.winfo_children() if w.cget("text") == "应用到草稿")
        button.invoke()
        self.assertIn("已变化", dialog.status.get())
        self.assertEqual(ed.draft.entries[1].title, "Manually changed")
        dialog.destroy()

    def test_aliases_order_and_crop_hint_without_opening_tools_or_editing(self):
        ed = self.editor
        ed.tree.selection_remove(*ed.tree.selection())
        ed.open_outline_tools()
        dialog = ed._review_windows["tools"]
        group = next(c for c in dialog.body.winfo_children() if isinstance(c, ttk.Frame))
        search = next(c for c in group.winfo_children() if isinstance(c, ttk.Entry)
                      and not isinstance(c, ttk.Combobox))
        tree = next(c for c in dialog.body.winfo_children() if isinstance(c, ttk.Treeview))
        for word, first, count in (
                ("重复", "完全相同", 1), ("查重", "完全相同", 1), ("去重", "完全相同", 1),
                ("错页", "核对正文标题", 2), ("跳错页", "核对正文标题", 2),
                ("换版本", "迁移书签", 1), ("旧书签", "迁移书签", 2),
                ("恢复书签", "备份", 1), ("删过的", "手动删除", 1),
                ("AI设置", "视觉模型", 1), ("api KEY", "视觉模型", 1),
                ("只校对这行", "原行裁图", 1)):
            with self.subTest(word=word):
                search.delete(0, "end")
                search.insert(0, word)
                self.assertEqual(len(tree.get_children()), count)
                self.assertIn(first, tree.set(tree.get_children()[0], "action"))
        self.assertIn("原行位置", dialog.introduction.cget("text"))
        self.assertFalse(ed.tree.selection())
        dialog.destroy()

    def test_selected_crop_asks_before_submitting_and_stale_selection_blocks_send(self):
        from unittest.mock import patch
        from types import SimpleNamespace
        self.select(1)
        ed = self.editor
        requests = []
        def offer(parent, page, png, base, model, send):
            requests.append((page, png, send))
            return SimpleNamespace(winfo_exists=lambda: False)
        with patch.object(ed, "_ensure_vision", return_value=True), \
                patch.object(ed.recognition_profile, "credentials",
                             return_value=(ed.recognition_profile.base, ed.recognition_profile.model, "example")), \
                patch("vision_review.chat_endpoint"), patch("vision_review.read_region") as submit, \
                patch("review_dialogs.show_vision_request", side_effect=offer):
            ed.review_selected_crop()
            self.spin(lambda: bool(requests))
            self.assertEqual(requests[0][0], 1)
            self.assertTrue(requests[0][1].startswith(b"\x89PNG"))
            submit.assert_not_called()
            self.select(2)
            with self.assertRaisesRegex(ValueError, "选区已变化"):
                requests[0][2]()
            submit.assert_not_called()
            ed._review_windows.pop("vision", None)

    def test_click_anchor_and_undo(self):
        self.select(1)
        self.show(4, toc=False)
        ed = self.editor
        ed.destination_menu.invoke("点击页面设置书签落点")
        ed._region_start(self.event(.25,.35))
        entry = ed.draft.entries[1]
        self.assertEqual(entry.pdf_page,4)
        self.assertAlmostEqual(entry.target_point[1],.35,places=2)
        self.assertFalse(entry.confirmed)
        ed.clear_destination()
        self.assertIsNone(ed.draft.entries[1].target_point)
        self.assertTrue(ed.draft.entries[1].reset_point)
        ed.undo()
        self.assertFalse(ed.draft.entries[1].reset_point)
        self.assertAlmostEqual(ed.draft.entries[1].target_point[1], .35, places=2)
        ed.undo()
        self.assertEqual(ed.draft.entries[1].pdf_page,3)
        self.assertIsNone(ed.draft.entries[1].target_point)

    def test_paste_chapter_preview_and_single_undo(self):
        self.select(1)
        ed=self.editor
        before=[row.title for row in ed.draft.entries]
        ed.entry_menu.nametowidget(ed.entry_menu.entrycget("批量编辑", "menu")).invoke("粘贴目录文本…")
        dialog=ed._review_windows["paste"]
        source=next(w for w in dialog.body.winfo_children() if isinstance(w,tk.Text))
        source.insert("1.0","1.2 Second topic .... 2")
        buttons={w.cget("text"):w for w in dialog.footer.winfo_children() if isinstance(w,ttk.Button)}
        buttons["预览变更"].invoke()
        self.assertEqual(len(dialog.tree.get_children()),1)
        buttons["应用到草稿"].invoke()
        self.assertFalse(dialog.winfo_exists())
        self.assertEqual((ed.draft.entries[-1].title,ed.draft.entries[-1].level),("1.2 Second topic",2))
        self.assertEqual(ed.draft.entries[-1].pdf_page,4)
        ed.undo()
        self.assertEqual([row.title for row in ed.draft.entries],before)

    def test_manual_calibration_background_review_then_undo(self):
        self.select(1)
        self.show(2,toc=False)
        ed=self.editor
        ed.calibrate_segment()
        self.spin(lambda: "calibration" in ed._review_windows)
        dialog=ed._review_windows["calibration"]
        self.assertEqual([e.pdf_page for e in ed.draft.entries],[1,3,4])
        apply=next(w for w in dialog.footer.winfo_children() if w.cget("text")=="应用校准")
        apply.invoke()
        self.assertEqual([e.pdf_page for e in ed.draft.entries],[1,2,3])
        ed.undo()
        self.assertEqual([e.pdf_page for e in ed.draft.entries],[1,3,4])
