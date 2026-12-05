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
