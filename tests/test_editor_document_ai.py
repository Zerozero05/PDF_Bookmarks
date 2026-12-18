"""One-book AI commands, explicit transmission and stale-result handling."""

import threading
import time
import tkinter as tk
import unittest
from copy import deepcopy
from unittest.mock import patch

import test_editor_delete_shortcut as fixtures
from bookmarks_core import inspect_pdf
from book_workspace import REVIEW, VISION
from document_review_ui import offer_document_result
from document_request_ui import format_pages, parse_pages
from editor_session import snapshot_state
from session_cache import pdf_identity
from toc_generation import Draft, DraftEntry


class DocumentPageTests(unittest.TestCase):
    def test_disjoint_pages_round_trip_without_adding_intervening_pages(self):
        self.assertEqual(format_pages([7, 2, 4, 3, 7]), "2–4, 7")
        self.assertEqual(parse_pages("2至4、7，3", 8), [2, 3, 4, 7])

    def test_only_bounded_complete_ranges_are_allowed(self):
        for value in ("", "0", "7", "4-3", "1-", "4,,6", "x-6"):
            with self.subTest(value=value), self.assertRaises(ValueError):
                parse_pages(value, 6)


class EditorDocumentAiTests(unittest.TestCase):
    load = fixtures.DeleteShortcutTests.load
    choose = fixtures.DeleteShortcutTests.choose

    def setUp(self):
        fixtures.DeleteShortcutTests.setUp(self)
        profile = self.editor.recognition_profile
        profile.save(profile.layout, profile.numbering, ("https://vision.example/v1", "model", "fixture", False))
        self.editor.draft.toc_pages = [2, 4, 5]

    tearDown = fixtures.DeleteShortcutTests.tearDown

    def send_button(self):
        dialog = self.editor._review_windows["document_request"]
        return next(w for w in dialog.footer.winfo_children() if w.cget("text") == "确认发送")

    def wait_for(self, ready):
        deadline = time.monotonic() + 5
        while not ready() and time.monotonic() < deadline:
            self.root.update()
            time.sleep(.01)
        self.assertTrue(ready())

    def test_current_unsaved_title_and_exact_source_pages_need_one_explicit_send(self):
        self.choose(0)
        self.editor.title.set("未保存的人工标题")
        calls = []
        result = {"identity": pdf_identity(self.pdf), "pages": []}
        def recognize(book, credentials, cancel, progress, *, current_draft):
            calls.append((book, current_draft))
            return result
        with patch("book_workspace.recognize", recognize), patch("document_review_ui.offer_document_result") as offer:
            self.editor._ai_proofread()
            dialog = self.editor._review_windows["document_request"]
            self.assertEqual(dialog.body.grid_slaves(row=3, column=1)[0].get(), "2, 4–5")
            self.assertIn("可能发送全部条目", dialog.body.grid_slaves(row=5)[0].cget("text"))
            self.assertEqual(calls, [])
            self.send_button().invoke()
            self.wait_for(lambda: offer.called)
            offer.assert_called_once_with(self.editor, result, REVIEW)
        self.assertEqual(len(calls), 1)
        job, received = calls[0]
        self.assertEqual(job["toc_pages"], [2, 4, 5])
        self.assertEqual(job["mode"], REVIEW)
        self.assertIsNone(job["toc"])
        self.assertIsNot(received, self.editor.draft)
        self.assertEqual(received.entries[0].title, "未保存的人工标题")

    def test_primary_review_offers_only_relevant_scopes_and_never_sends_on_scope_change(self):
        original = Draft(self.pdf, 6, [
            DraftEntry(1, "First", 1, 4, source_page=1),
            DraftEntry(1, "Middle", 2, 5, confidence="低", source_page=2),
            DraftEntry(1, "Last", 3, 6, source_page=3),
        ], [1, 2, 3], None, "OCR", [])
        editor = self.editor
        editor._install_document_draft(original)
        self.choose(2)
        with patch("book_workspace.recognize") as worker:
            editor.ai_review_button.invoke()
            dialog = editor._review_windows["document_request"]
            entry = dialog.body.grid_slaves(row=3, column=1)[0]
            scopes = dialog.body.grid_slaves(row=2, column=1)[0]
            self.assertEqual((scopes.get(), entry.get()), ("疑点所在页", "2"))
            scopes.set("所选条目所在页")
            scopes.event_generate("<<ComboboxSelected>>")
            self.root.update()
            self.assertEqual(entry.get(), "3")
            self.assertIn("共 1 页", dialog.status.get())
            entry.delete(0, "end")
            entry.insert(0, "1, 3")
            self.assertEqual(scopes.get(), "自定页码")
            dialog.destroy()
            worker.assert_not_called()

    def test_multi_select_and_filters_narrow_review_even_with_unsourced_issues(self):
        editor = self.editor
        editor._install_document_draft(Draft(self.pdf, 6, [
            DraftEntry(1, "First", 1, 4, source_page=1),
            DraftEntry(1, "Focus B", 2, 5, confidence="低", source_page=2),
            DraftEntry(1, "Focus C", 3, 6, source_page=3),
            DraftEntry(1, "Index", None, None),
        ], [1, 2, 3], None, "OCR", []))
        def check(expected):
            editor._ai_proofread()
            dialog = editor._review_windows["document_request"]
            self.assertEqual(dialog.body.grid_slaves(row=3, column=1)[0].get(), expected)
            dialog.destroy()
        with patch("book_workspace.recognize") as send:
            self.choose(0)
            check("2")
            editor.tree.selection_set("0", "2")
            check("1, 3")
            self.choose(0)
            editor.search_text.set("Focus")
            check("2–3")
            editor.search_text.set("Index")
            check("")
            editor.search_text.set("missing title")
            editor._ai_proofread()
            self.assertIn("当前筛选没有目录项", editor.status.get())
            send.assert_not_called()

    def test_generate_can_start_with_pdf_only_and_closing_the_send_sheet_sends_nothing(self):
        self.editor._set_pdf(self.pdf)
        self.assertIsNone(self.editor.draft)
        self.editor.start.set("2")
        self.editor.end.set("4")
        self.editor._update_ai_action()
        self.assertEqual(self.editor.ai_review_button.cget("text"), "AI 生成目录…")
        with patch("book_workspace.recognize") as recognize:
            self.editor.ai_review_button.invoke()
            dialog = self.editor._review_windows["document_request"]
            self.assertEqual(dialog.body.grid_slaves(row=3, column=1)[0].get(), "2–4")
            self.assertFalse(self.send_button().instate(["disabled"]))
            dialog.destroy()
            recognize.assert_not_called()

    def test_retry_sheet_names_only_unsent_pages_and_a_completed_run_needs_no_api(self):
        editor = self.editor
        row = {"title": "Chapter 1 Example", "level": 1, "printed_page": 1, "box": [1, 1, 800, 100]}
        with patch("vision_review.read_region", side_effect=[[row], ValueError("interrupted")]) as first:
            editor._ai_generate()
            self.send_button().invoke()
            self.wait_for(lambda: not editor.busy)
            self.assertEqual([c.args[-1]["目录原页"] for c in first.call_args_list], [2, 4])
        editor.draft.toc_pages = [1, 6]  # Different default; retry must restore the submitted disjoint range.
        calls = []
        def read(*args):
            calls.append(args[-1])
            return [dict(row, title=f"1.{len(calls)} Topic", level=2)]
        with patch("vision_review.read_region", side_effect=read), patch("document_review_ui.offer_document_result") as offer:
            editor._ai_generate()
            dialog = editor._review_windows["document_request"]
            self.assertEqual(dialog.body.grid_slaves(row=3, column=1)[0].get(), "2, 4–5")
            self.assertIn("发送第 4–5 页", dialog.status.get())
            self.assertIn("已完成的第 2 页", dialog.status.get())
            self.send_button().invoke()
            self.wait_for(lambda: offer.called)
            self.assertEqual([c["目录原页"] for c in calls], [4, 5])
            self.assertEqual(calls[0]["前页章节"], [{"title": "Chapter 1 Example", "level": 1}])
            editor.recognition_profile.session_key = ""
            editor._ai_generate()
            dialog = editor._review_windows["document_request"]
            self.assertIn("仅在本机整理", dialog.status.get())
            repeat = dialog.body.grid_slaves(row=6)[0]
            repeat.invoke()
            self.assertIn("发送第 2, 4–5 页", dialog.status.get())
            repeat.invoke()
            reuse = next(b for b in dialog.footer.winfo_children() if b.cget("text") == "使用已完成页")
            reuse.invoke()
            self.wait_for(lambda: offer.call_count == 2)
            self.assertEqual(len(calls), 2)

    def test_saving_missing_service_returns_to_send_sheet_before_any_request(self):
        profile = self.editor.recognition_profile
        profile.session_key = ""
        with patch.object(self.editor, "_open_settings") as settings, patch("book_workspace.recognize") as recognize:
            self.editor._ai_proofread()
            self.assertNotIn("document_request", self.editor._review_windows)
            section, resume = settings.call_args.args
            self.assertEqual(section, "service")
            self.choose(1)
            profile.save(profile.layout, profile.numbering, (profile.base, profile.model, "fixture", False))
            resume()
            self.assertTrue(self.editor._review_windows["document_request"].winfo_exists())
            recognize.assert_not_called()

    def test_draft_or_service_changed_since_consent_sheet_blocks_dispatch(self):
        with patch("book_workspace.recognize") as recognize:
            self.editor._ai_proofread()
            self.editor.draft.entries[-1].title = "Changed while sheet open"
            self.send_button().invoke()
            self.assertIn("目录已变化", self.editor._review_windows["document_request"].status.get())
            self.editor._ai_proofread()
            self.editor.recognition_profile.model = "other-model"
            self.send_button().invoke()
            self.assertIn("配置已变化", self.editor._review_windows["document_request"].status.get())
            recognize.assert_not_called()

    def test_cancel_discards_completed_provider_result(self):
        entered, resume = threading.Event(), threading.Event()
        def recognize(*args, **kwargs):
            entered.set()
            resume.wait(4)
            return {"identity": pdf_identity(self.pdf)}
        with patch("book_workspace.recognize", recognize), patch("document_review_ui.offer_document_result") as offer:
            self.editor._ai_proofread()
            self.send_button().invoke()
            try:
                self.wait_for(entered.is_set)
                self.editor.cancel_operation()
            finally:
                resume.set()
            self.wait_for(lambda: not self.editor.busy)
            self.assertIn("取消", self.editor.status.get())
            offer.assert_not_called()

    def test_edit_after_completion_keeps_current_draft_and_skips_result(self):
        draft = self.editor.draft
        snapshot = deepcopy(draft)
        ident = pdf_identity(self.pdf)
        draft.entries[-1].title = "新修改"
        with patch("document_review_ui.offer_document_result") as offer:
            self.editor._offer_document_result(VISION, draft, snapshot, ident, {"identity": ident})
            offer.assert_not_called()
        self.assertEqual(self.editor.draft.entries[-1].title, "新修改")
        self.assertIn("结果未载入", self.editor.status.get())

    def test_completion_waits_for_workbench_to_be_visible(self):
        ident = pdf_identity(self.pdf)
        draft = self.editor.draft
        result = {"identity": ident, "pages": []}
        self.editor._pending_document_result = REVIEW, draft, deepcopy(draft), ident, result
        with patch("document_review_ui.offer_document_result") as offer:
            with patch.object(self.editor.window, "winfo_viewable", return_value=False):
                self.editor._poll()
                offer.assert_not_called()
                self.assertIsNotNone(self.editor._pending_document_result)
            with patch.object(self.editor.window, "winfo_viewable", return_value=True):
                self.editor._poll()
            offer.assert_called_once_with(self.editor, result, REVIEW)
            self.assertIsNone(self.editor._pending_document_result)

    def test_adopted_candidate_uses_formal_save_target_and_undo_restores_previous_entries(self):
        previous_json = self.folder / "original-custom-name.json"
        self.editor._loaded_json = previous_json
        before = snapshot_state(self.editor.draft)["draft"]["entries"]
        self.editor._remember()
        candidate = deepcopy(self.editor.draft)
        candidate.entries[0].title = "候选标题"
        self.editor._install_document_draft(candidate, loaded_json=self.folder / "sample.ai-draft.json")
        self.assertIsNone(self.editor._loaded_json)
        self.assertEqual(self.editor._save_target(), self.pdf.with_suffix(".toc.json"))
        self.assertEqual(self.editor.draft.entries[0].title, "候选标题")
        self.editor.undo()
        self.assertEqual(self.editor._save_target(), previous_json)
        self.assertEqual(snapshot_state(self.editor.draft)["draft"]["entries"], before)

    def test_switching_numbering_recompares_existing_ai_rows_and_page_only_adoption_undoes(self):
        title = "1.2 Examples with One Parameter"
        original = Draft(self.pdf, 6, [DraftEntry(1, "Chapter 1 Examples", 1, 3),
                                       DraftEntry(2, title, 2, 4)], [1], None, "导入 JSON", [])
        part = deepcopy(original)
        for i, row in enumerate(part.entries):
            row.source_page, row.source_rect = 1, (.1, .1+.2*i, .9, .16+.2*i)
        part.entries[1].title = "1.2. Examples with One Parameter"
        part.source_titles = [e.title for e in part.entries]
        editor = self.editor
        editor._install_document_draft(original)
        with patch("vision_review.read_region") as send:
            panel = editor._show_document_candidates([part], document=pdf_identity(self.pdf))
            self.assertEqual(panel.diff.records[1].kind, "existing")
            self.assertEqual(panel.tree.get_children(), ())
            self.assertIn("均一致", panel.status.get())
            self.assertFalse(panel.body.winfo_manager())
            self.assertTrue(panel.apply_button.instate(["disabled"]))
            editor.section_style.set("保留识别编号")
            editor._section_style_changed()
            self.assertEqual(panel.tree.item("1", "values"), ("标题", part.entries[1].title))
            self.assertEqual(panel.tree.get_children(), ("1",))
            self.assertEqual(panel.tree.selection(), ("1",))
            editor.section_style.set("章.节（1.1 标题）")
            editor._section_style_changed()
            self.assertEqual(panel.tree.get_children(), ())
            self.assertEqual(panel.detail.get("1.0", "end-1c"), "")
            self.assertIsNone(editor._candidate_anchor)
            self.assertEqual(editor.draft.entries[1].title, title)
            part.entries[1].pdf_page = 5
            panel = editor._show_document_candidates([part], document=pdf_identity(self.pdf))
            self.assertEqual(panel.tree.item("1", "values"), ("页码", title))
            self.assertEqual(panel.detail.get("1.0", "end-1c"), title + "\nPDF 页 4 → 5")
            panel.tree.selection_set("1")
            panel.selected()
            panel.apply_button.invoke()
            self.assertEqual((editor.draft.entries[1].title, editor.draft.entries[1].pdf_page), (title, 5))
            editor.undo()
            self.assertEqual((editor.draft.entries[1].title, editor.draft.entries[1].pdf_page), (title, 4))
            send.assert_not_called()

    def test_two_adoptions_resume_after_close_and_never_send_same_pages_again(self):
        original = Draft(self.pdf, 6, [DraftEntry(1, "Apples", 1, 3),
                                       DraftEntry(1, "Pears", 2, 4)], [1], None, "已有 PDF 书签", [])
        part = deepcopy(original)
        for index, entry in enumerate(part.entries):
            entry.pdf_page += 1
            entry.source_page, entry.source_rect = 1, (.1, .1 + index * .2, .9, .17 + index * .2)
        editor = self.editor
        editor._install_document_draft(original)
        with patch("vision_review.read_region", side_effect=AssertionError("unexpected network call")):
            panel = editor._show_document_candidates([part], document=pdf_identity(self.pdf))
            self.root.update_idletasks()
            compact_height = panel.winfo_reqheight()
            self.assertFalse(panel.list_frame.winfo_viewable())
            self.assertEqual(panel.records()[0].id, "candidate:0")
            panel.list_button.invoke()
            self.root.update_idletasks()
            self.assertTrue(panel.list_frame.winfo_viewable())
            self.assertGreater(panel.winfo_reqheight(), compact_height)
            panel._select_changes()
            self.assertEqual([r.id for r in panel.records()], ["candidate:0", "candidate:1"])
            panel.list_button.invoke()
            self.assertEqual(len(panel.records()), 1)
            panel.tree.selection_set("0")
            panel.selected()
            panel.apply_button.invoke()
            self.root.update()
            self.assertTrue(panel.winfo_exists())
            self.assertEqual(panel.records()[0].id, "candidate:1")
            panel.fold_button.invoke()
            self.assertEqual(editor.ai_review_button.cget("text"), "继续 AI 对照")
            editor.ai_review_button.invoke()
            self.assertTrue(panel.fold_button.instate(["selected"]))
            self.assertEqual([row.pdf_page for row in editor.draft.entries], [4, 4])
            panel.close()
            self.assertFalse(panel.status.trace_info())
            self.assertEqual(editor.ai_review_button.cget("text"), "继续 AI 对照")
            editor.ai_review_button.invoke()
            panel = editor._review_windows["recognition"]
            self.assertEqual(panel.tree.get_children(), ("1",))
            self.assertEqual(panel.records()[0].id, "candidate:1")
            panel.tree.selection_set("1")
            panel.selected()
            panel.apply_button.invoke()
            self.root.update()
            self.assertEqual([row.pdf_page for row in editor.draft.entries], [4, 5])
            self.assertTrue(panel.winfo_exists())
            self.assertIn("已采纳 2 项", panel.status.get())
            self.assertEqual(panel.tree.get_children(), ())
            self.assertFalse(panel.footer.winfo_manager())
            self.assertLess(panel.winfo_reqheight(), compact_height)
            self.assertTrue(panel.apply_button.instate(["disabled"]))
            editor.undo()
            editor._resume_comparison()
            self.assertEqual(editor._review_windows["recognition"].tree.item("1", "values")[0], "页码")
            editor._set_pdf(self.pdf)
            editor._update_ai_action()
            self.assertEqual(editor.ai_review_button.cget("text"), "AI 生成目录…")

    def test_delete_preface_recompares_locally_and_reviews_the_surviving_rows_after_reopen(self):
        editor = self.editor
        original = Draft(self.pdf, 6, [
            DraftEntry(1, "Preface", None, 2), DraftEntry(1, "Chapter 1 Examples", 1, 3),
            DraftEntry(2, "1.2. A section", 2, 4),
        ], [1], {"offset": 2}, "OCR", [])
        for i, entry in enumerate(original.entries):
            entry.source_page, entry.source_rect = 1, (.1, .1 + i * .2, .9, .17 + i * .2)
        original.source_titles = [e.title for e in original.entries]
        part = deepcopy(original)
        editor._install_document_draft(original)
        with patch("book_workspace.recognize") as worker:
            panel = editor._show_document_candidates([part], document=pdf_identity(self.pdf))
            self.assertEqual(panel.tree.get_children(), ())
            self.choose(0)
            editor.delete_entry()
            self.assertIs(editor._review_windows["recognition"], panel)
            self.assertTrue(panel.diff.matches_draft(editor.draft))
            self.assertEqual(panel.tree.get_children(), ())
            editor.toggle_deleted_candidates()
            self.assertTrue(panel.diff.records[0].protected)
            self.assertEqual(panel.tree.get_children(), ("0",))
            self.assertEqual(panel.tree.item("0", "values"), ("新增", "Preface"))
            self.assertEqual(editor.draft.source_titles, ["Chapter 1 Examples", "1.2. A section"])
            editor.undo()
            self.assertEqual(editor.draft.source_titles, part.source_titles)
            editor.redo()
            self.assertTrue(editor.save_draft())
            self.assertTrue(editor.restore_draft())
            self.assertEqual([e.title for e in editor.draft.entries], ["Chapter 1 Examples", "1.2 A section"])
            editor._ai_proofread()
            worker.assert_not_called()
            worker.return_value = {"identity": pdf_identity(self.pdf), "pages": [snapshot_state(part)]}
            self.send_button().invoke()
            self.wait_for(lambda: "recognition" in editor._review_windows and not editor.busy)
            self.assertEqual(worker.call_count, 1)
            received = worker.call_args.kwargs["current_draft"]
            self.assertEqual(received.source_titles, part.source_titles[1:])
            self.assertEqual(editor._review_windows["recognition"].tree.get_children(), ())
            editor.toggle_deleted_candidates()
            self.assertTrue(editor._review_windows["recognition"].diff.records[0].protected)
            self.assertEqual(editor._review_windows["recognition"].tree.get_children(), ("0",))
            self.assertEqual(worker.call_count, 1)
            self.assertEqual([entry.pdf_page for entry in editor.draft.entries], [3, 4])
            self.assertEqual(self.errors, [])

    def test_insert_and_move_keep_literal_sources_with_their_entries(self):
        editor = self.editor
        draft = Draft(self.pdf, 6, [DraftEntry(1, "First", 1, 1), DraftEntry(1, "Last", 2, 2)],
                      [1], None, "OCR", [], ["First", "Last"])
        editor._install_document_draft(draft)
        self.choose(0)
        editor.add_entry()
        self.assertEqual(draft.source_titles, ["First", "新书签", "Last"])
        self.choose(2)
        editor.move_entry(-1)
        self.assertEqual(draft.source_titles, ["First", "Last", "新书签"])
        self.choose(0, 2)
        editor.delete_entry()
        self.assertEqual(draft.source_titles, ["Last"])
        self.assertEqual([(e.title, e.pdf_page) for e in draft.entries], [("Last", 2)])

    def test_generated_json_matches_the_preview_and_keeps_literal_ai_evidence(self):
        original = Draft(self.pdf, 6, [DraftEntry(1, "Chapter 1 Examples", 1, 3),
                                       DraftEntry(2, "1.2. Examples with One Parameter", 2, 4)],
                         [1], {"offset": 2}, "AI 目录识别", [])
        original.source_titles = [row.title for row in original.entries]
        result = dict(draft=snapshot_state(original), identity=pdf_identity(self.pdf))
        current = deepcopy(self.editor.draft)
        offer_document_result(self.editor, result, VISION)
        window = next(w for w in self.editor.window.winfo_children() if isinstance(w, tk.Toplevel)
                      and w.title() == "AI 生成目录")
        frame, = window.winfo_children()
        tree, = frame.grid_slaves(row=1, column=0)
        title = tree.item(tree.get_children()[1], "values")[0].strip()
        self.assertEqual(title, "1.2 Examples with One Parameter")
        buttons, = frame.grid_slaves(row=3)
        save = next(w for w in buttons.winfo_children() if w.cget("text") == "另存目录 JSON…")
        path = self.folder / "checked.ai.toc.json"
        with patch("document_review_ui.filedialog.asksaveasfilename", return_value=str(path)), \
                patch("document_review_ui.messagebox.askyesno", side_effect=AssertionError("重复的 AI 另存确认")):
            save.invoke()
            self.wait_for(lambda: path.is_file() and not save.instate(["disabled"]))
        self.assertEqual(inspect_pdf(self.pdf, path).preview[1]["title"], title)
        self.assertEqual(self.editor.draft, current)
        self.assertEqual(result["draft"], snapshot_state(original))
        window.destroy()
