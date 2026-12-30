"""Review refreshes retain browsing identity without changing the draft."""

from copy import deepcopy
import threading
import time
from tkinter import ttk
from unittest.mock import patch
import unittest

import test_editor_delete_shortcut as fixtures


class ReviewContextTests(unittest.TestCase):
    setUp = fixtures.DeleteShortcutTests.setUp
    tearDown = fixtures.DeleteShortcutTests.tearDown
    load = fixtures.DeleteShortcutTests.load
    choose = fixtures.DeleteShortcutTests.choose
    snapshot = fixtures.DeleteShortcutTests.snapshot

    def test_search_opens_ancestors_temporarily_then_restores_collapse(self):
        self.load((1, 2, 3, 1, 2))
        editor = self.editor
        editor.view_mode.set("目录树")
        editor._view_changed()
        editor.tree.item("0", open=False)
        self.choose(3)
        before = self.snapshot()
        editor.search_text.set("Row 2")
        editor._filter_changed()
        self.assertTrue(editor.tree.item("0", "open"))
        self.assertEqual(editor.tree.selection(), ("2",))
        editor.search_text.set("")
        editor._filter_changed()
        self.assertFalse(editor.tree.item("0", "open"))
        self.assertEqual(editor.tree.selection(), ("3",))
        self.assertEqual(self.snapshot(), before)

    def test_structural_refresh_does_not_transfer_collapse_to_new_index(self):
        self.load((1, 2, 1, 2))
        editor = self.editor
        editor.view_mode.set("目录树")
        editor._view_changed()
        editor.tree.item("2", open=False)
        editor.draft.entries[0:0] = [fixtures.DraftEntry(1, "New", None, 1)]
        editor._refresh()
        self.assertTrue(editor.tree.item("2", "open"))
        self.assertFalse(editor.tree.item("3", "open"))

    def test_chapters_use_complete_outline_but_navigate_only_matching_problems(self):
        self.load((1, 2, 2, 1, 2, 2))
        ed = self.editor
        entries = ed.draft.entries
        entries[0].title = entries[3].title = "同名章"
        for index in (1, 4, 5):
            entries[index].pdf_page = None
            entries[index].confirmed = False
        ed._refresh(2)
        ed.search_text.set("Row")
        ed._filter_changed()
        self.choose(2)
        before = self.snapshot()
        old_page = ed._preview_kind
        ed.show_issue_chapters()
        self.root.update()
        self.assertEqual(ed.tree.selection(), ("2",))
        self.assertEqual(ed._preview_kind, old_page)
        self.assertFalse(ed.source_compare.get())
        self.assertEqual(ed.filter_mode.get(), "全部")
        groups = next(w for w in ed._chapter_index.winfo_children() if isinstance(w, ttk.Treeview))
        self.assertEqual(groups.get_children(), ("3", "0"))
        self.assertEqual(groups.set("3", "issues"), "2 / 2")
        self.assertEqual(groups.set("3", "errors"), "2")
        self.assertEqual(groups.set("0", "issues"), "1 / 2")
        self.assertNotEqual(groups.set("3", "title"), groups.set("0", "title"))
        x, y, _, height = groups.bbox("3")
        groups.event_generate("<ButtonRelease-1>", x=x+10, y=y+height//2)
        self.root.update()
        self.assertIsNone(ed._chapter_index)
        self.assertEqual(ed.tree.selection(), ("4",))
        ed._toggle_issue_lane()
        self.assertEqual(ed.search_text.get(), "Row")
        self.assertEqual(ed.tree.selection(), ("2",))
        self.assertEqual(self.snapshot(), before)

    def test_no_match_is_distinct_from_a_reviewed_clean_chapter(self):
        self.load((1, 2, 1, 2))
        ed = self.editor
        ed.search_text.set("no row matches this")
        ed.show_issue_chapters()
        widgets = ed._chapter_index.winfo_children()
        self.assertFalse(next(w for w in widgets if isinstance(w, ttk.Treeview)).get_children())
        self.assertIn("没有匹配项", next(w for w in widgets if isinstance(w, ttk.Label)).cget("text"))
        next(w for w in widgets if isinstance(w, ttk.Button) and w.cget("text") == "返回").invoke()
        self.assertIsNone(ed._chapter_index)
        self.assertEqual(ed.filter_mode.get(), "全部")
        self.assertEqual(ed.search_text.get(), "no row matches this")
        ed.search_text.set("Row 3")
        ed.show_issue_chapters()
        groups = next(w for w in ed._chapter_index.winfo_children() if isinstance(w, ttk.Treeview))
        self.assertEqual(groups.get_children(), ("2",))
        self.assertEqual(groups.set("2", "issues"), "0 / 1")
        ed._hide_chapter_index()

    def test_enter_confirmation_updates_rows_without_rebuilding_tree(self):
        self.choose(0, 2)
        with patch.object(self.editor.tree, "delete", wraps=self.editor.tree.delete) as delete:
            self.editor.confirm_selected()
        delete.assert_not_called()
        self.assertTrue(self.editor.draft.entries[0].confirmed)
        self.assertTrue(self.editor.draft.entries[2].confirmed)
        self.editor.undo()
        self.assertFalse(self.editor.draft.entries[0].confirmed)
        self.assertFalse(self.editor.draft.entries[2].confirmed)

    def test_restored_draft_repairs_missing_targets_from_preview_in_one_undo(self):
        editor = self.editor
        editor.draft.entries[2].pdf_page = None
        editor._refresh(2)
        self.assertTrue(editor.save_draft())
        self.assertTrue(editor.restore_draft())
        self.choose(2)
        before = self.snapshot()
        editor.confirm_selected()
        editor.confirm_selected()
        self.assertFalse(self.errors)
        self.assertFalse(editor.draft.entries[2].confirmed)
        self.assertEqual(editor.repair_targets_button.winfo_manager(), "place")
        editor.repair_targets_button.invoke()
        deadline = time.monotonic() + 8
        while editor.busy and time.monotonic() < deadline:
            self.root.update()
            time.sleep(.01)
        self.assertFalse(editor.busy)
        self.assertEqual(editor.draft.entries[2].pdf_page, 3)
        self.assertFalse(editor.draft.entries[2].confirmed)
        self.assertEqual(self.snapshot()["entries"][1], before["entries"][1])
        self.assertEqual(editor.tree.selection(), ("2",))
        self.assertEqual(editor.repair_targets_button.winfo_manager(), "")
        editor.undo()
        self.assertEqual(self.snapshot(), before)

    def test_cancel_background_page_repair_preserves_all_entries(self):
        editor = self.editor
        editor.draft.entries[2].pdf_page = None
        editor._refresh(2)
        before = self.snapshot()
        release = threading.Event()
        def resolver(baseline, **_options):
            release.wait(4)
            proposal = deepcopy(baseline)
            proposal.entries[2].pdf_page = 3
            return proposal
        with patch("toc_generation.resolve_missing_targets", side_effect=resolver):
            editor.repair_targets_button.invoke()
            try:
                self.assertTrue(editor.busy)
                editor.cancel_operation()
            finally:
                release.set()
            deadline = time.monotonic() + 5
            while editor.busy and time.monotonic() < deadline:
                self.root.update()
                time.sleep(.01)
            self.assertFalse(editor.busy)
            self.assertEqual(self.snapshot(), before)

    def test_undo_move_keeps_selected_entry_identity_instead_of_numeric_row(self):
        self.choose(1)
        self.editor.move_entry(1)
        self.assertEqual(self.editor.tree.selection(), ("2",))
        self.assertEqual(self.editor.title.get(), "Row 1")
        self.editor.undo()
        self.assertEqual(self.editor.tree.selection(), ("1",))
        self.assertEqual(self.editor.title.get(), "Row 1")
        self.editor.redo()
        self.assertEqual(self.editor.tree.selection(), ("2",))
        self.assertEqual(self.editor.title.get(), "Row 1")

    def test_invalid_field_is_highlighted_and_cleared_without_changing_model(self):
        self.choose(0)
        before = self.snapshot()
        self.editor.target.set("-")
        self.editor._cancel_edit_timer()
        target = self.editor._field_widgets[str(self.editor.target)]
        self.assertEqual(str(target.cget("style")), "Invalid.TEntry")
        self.assertFalse(self.editor._apply_auto())
        self.assertEqual(self.snapshot(), before)
        self.editor.target.set("2")
        self.assertEqual(str(target.cget("style")), "TEntry")
        self.assertTrue(self.editor._apply_auto())

    def test_mapping_preview_is_read_only_and_issue_location_clears_filter(self):
        from dataclasses import asdict
        from review_tools import preview_mapping
        before = asdict(self.editor.draft)
        preview_mapping(self.editor.draft, {"offset": 1})
        self.assertEqual(asdict(self.editor.draft), before)
        self.editor.search_text.set("Row 1")
        self.editor._filter_changed()
        self.editor._locate_issue(2)
        self.assertEqual(self.editor.search_text.get(), "")
        self.assertEqual(self.editor.tree.selection(), ("2",))

    def test_viewport_tracks_entry_identity_after_an_insertion_and_falls_forward_on_removal(self):
        ed = self.editor
        # Many bookmarks may point into one page of the six-page fixture.
        ed.draft.entries = [fixtures.DraftEntry(1, f"Row {i}", 1 + i // 24, 1 + i // 24) for i in range(130)]
        ed.view_mode.set("详细表格")
        ed._view_changed()
        self.root.update()
        ed.tree.yview_moveto(.44)
        self.root.update()
        original = ed._capture_tree_context()["top"]
        self.assertIn(original, ed._tree_rows.values())
        ed.draft.entries.insert(0, deepcopy(ed.draft.entries[0]))
        ed._refresh(record=False)
        self.root.update()
        self.assertEqual(ed._capture_tree_context()["top"], original)
        index = list(ed._tree_rows.values()).index(original)
        following = ed._tree_rows[str(index + 1)]
        del ed.draft.entries[index]
        ed._refresh(record=False)
        self.root.update()
        self.assertEqual(ed._capture_tree_context()["top"], following)


if __name__ == "__main__":
    unittest.main()
