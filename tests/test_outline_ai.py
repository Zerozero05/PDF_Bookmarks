"""Cross-page recognition and adoption against an actual, possibly unsaved local outline."""
from copy import deepcopy
from pathlib import Path
from tempfile import TemporaryDirectory
from threading import Event
import unittest
from unittest.mock import patch

import pymupdf
from bookmarks_core import BookmarkError
from book_workspace import recognize, REVIEW, VISION
from editor_session import restore_state, snapshot_state
from outline_ai import OutlineContext, document_diff, page_groups, review_scopes
from review_tools import merge_recognition
from toc_generation import Draft, DraftEntry


def image_row(title, level, printed, top=50):
    return dict(title=title, level=level, printed_page=printed, box=[8, top, 810, top + 40])


class OutlineAITests(unittest.TestCase):
    def setUp(self):
        folder = TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.pdf = Path(folder.name) / "Synthetic.pdf"
        with pymupdf.open() as doc:
            for i in range(8):
                page = doc.new_page()
                if i >= 2:
                    page.insert_text((100, 805), str(i - 1))
            doc.save(self.pdf)
        self.book = dict(pdf=str(self.pdf), first=1, last=2, layout="auto", toc=None)

    def run_ai(self, mode, **kwargs):
        return recognize(dict(self.book, mode=mode), ("example", "model", "secret"),
                         Event(), lambda message: None, **kwargs)

    def test_cross_page_gap_and_reuse_after_ordinary_confirmation(self):
        from ai_checkpoints import draft_identity
        original = Draft(self.pdf, 8, [
            DraftEntry(1, "Chapter 1 Intro", 1, 4, source_page=1),
            DraftEntry(2, "1.1 First", 1, 4, source_page=1),
            DraftEntry(2, "1.3 Third", 3, 6, source_page=2),
            DraftEntry(1, "Chapter 2 End", 4, 7, source_page=3),
        ], [1, 2, 3], None, "OCR", [])
        scopes, unknown = review_scopes(original, [], "preserve")
        self.assertEqual((scopes["疑点所在页"], unknown), ([1, 2], 0))
        scopes, _ = review_scopes(original, [2], "preserve", focus="仅所选")
        self.assertEqual(scopes["仅所选"], [2])
        first = draft_identity(original)
        original.entries[0].confirmed = True
        self.assertEqual(first, draft_identity(original))
        original.entries[1].confidence = "低"
        self.assertNotEqual(first, draft_identity(original))
        original.entries[1].confirmed = True
        self.assertEqual(first, draft_identity(original))
        original.entries[2].title = "1.2 Second"
        self.assertNotEqual(first, draft_identity(original))

    def test_scope_suggests_actual_problem_pages_and_preserves_unsourced_bookmarks(self):
        original = Draft(self.pdf, 8, [
            DraftEntry(1, "Start", 1, 5, source_page=1),
            DraftEntry(1, "Middle", 2, 6, confidence="低", source_page=2),
            DraftEntry(1, "End", 3, 7, source_page=3),
            DraftEntry(1, "Index", None, 8),
        ], [1, 2], None, "OCR", [])
        scopes, unknown = review_scopes(original, [2], "preserve")
        self.assertEqual(scopes, {"全部已知目录页": [1, 2, 3], "疑点所在页": [2], "所选条目所在页": [3]})
        self.assertEqual(unknown, 0)
        context = OutlineContext(original, "preserve").for_page(2)["原目录参考"]
        self.assertIn("OCR", context[-1]["待核对"][0])
        self.assertNotIn("待核对", context[0])
        part = Draft(self.pdf, 8, [deepcopy(original.entries[1])], [2], None, "AI", [])
        part.entries[0].source_rect = (.1, .1, .9, .2)
        self.assertEqual([r.kind for r in document_diff(original, [part], partial=True).records], ["existing"])
        original.entries[-1].pdf_page = None
        scopes, unknown = review_scopes(original, [1, 3], "preserve")
        self.assertEqual(unknown, 1)
        self.assertNotIn("所选条目所在页", scopes)

    def test_batch_review_excludes_unresolved_parents_their_children_and_protected_entries(self):
        from recognition_panel import batch_candidates
        from review_tools import RecognitionDiff, RecognitionRecord
        def candidate(i, page, *, parent=None, protected=False):
            return RecognitionRecord(f"candidate:{i}", "new", (), i, None, DraftEntry(1, "Title", i, page),
                                     protected, 1, None, parent_id=parent)
        diff = RecognitionDiff((candidate(0, 4), candidate(1, None), candidate(2, 5, parent="candidate:1"),
                                candidate(3, 9), candidate(4, 6, protected=True), candidate(5, 8)),
                               1, None, (), self.pdf, 8, None)
        self.assertEqual(list(batch_candidates(diff)), ["0", "5"])

    def test_skipped_directory_evidence_breaks_the_parent_path_but_a_blank_leaf_does_not(self):
        self.assertEqual(page_groups([1, 3, 5], [1, 3, 4, 5], True), {1: 0, 3: 0, 5: 1})
        self.assertEqual(page_groups([1, 3], [1, 3], False), {1: 0, 3: 0})
        original = Draft(self.pdf, 8, [
            DraftEntry(1, "First chapter", 1, 5, source_page=1),
            DraftEntry(1, "Another chapter", 2, 6, source_page=2),
            DraftEntry(2, "Final section", 3, 7, source_page=3),
        ], [1, 2, 3], None, "OCR", [])
        parts = []
        for index in (0, 2):
            row = deepcopy(original.entries[index])
            row.source_rect = (.1, .1, .9, .2)
            parts.append(Draft(self.pdf, 8, [row], [row.source_page], None, "AI", []))
        diff = document_diff(original, parts, partial=True)
        self.assertEqual([(r.kind, r.parent_id) for r in diff.records], [("existing", None), ("existing", None)])

    def test_review_uses_book_numbering_before_comparing_and_keeps_substantive_changes(self):
        rows = [
            (1, "Chapter 1 Introduction and Examples", 1, 3),
            (2, "1.1 Definition of Bifurcation Surface", 1, 3),
            (2, "1.2 Examples with One Parameter", 3, 5),
            (2, "1.3 x < 3.14", 4, 6),
            (2, "1.4 More examples", 5, 7),
            (3, "1.4.1 .NET and 3.14", 5, 7),
        ]
        entries = [DraftEntry(level, title, printed, pdf, source_page=1,
                              source_rect=(.1, .1*i+.05, .8, .1*i+.09))
                   for i, (level, title, printed, pdf) in enumerate(rows)]
        entries[1].confirmed = True
        original = Draft(self.pdf, 8, entries, [1], {"offset": 2}, "本地 OCR", [])
        original.source_titles = [entry.title for entry in entries]
        part = deepcopy(original)
        raw = [entries[0].title, "1.1. Definition of Bifurcation Surface", "1.2． Examples with One Parameter",
               "1.3. x ≤ 3.14", "1.4. More examples", "1.4.1. .NET and 3.14"]
        for entry, title in zip(part.entries, raw):
            entry.title = title
        part.source_titles = raw
        part.entries[4].printed_page, part.entries[4].pdf_page = 6, 8
        original.entries.insert(0, DraftEntry(1, "目录", None, 1, note="目录起始 PDF 页。"))
        original.source_titles.insert(0, "目录")
        before, evidence = deepcopy(original), deepcopy(part)
        diff = document_diff(original, [part], numbering_style="chapter_section")
        self.assertEqual([r.kind for r in diff.records], ["existing", "existing", "existing", "change",
                                                         "change", "existing"])
        self.assertEqual(diff.records[2].after.title, "1.2 Examples with One Parameter")
        self.assertEqual(diff.records[2].source_title, raw[2])
        self.assertEqual(diff.records[3].after.title, "1.3 x ≤ 3.14")
        merged = merge_recognition(original, diff, [r.id for r in diff.records if r.kind == "change"])
        self.assertTrue(merged.entries[2].confirmed)
        self.assertEqual((merged.entries[5].title, merged.entries[5].pdf_page), ("1.4 More examples", 8))
        self.assertEqual(merged.source_titles[5], "1.4 More examples")
        self.assertEqual(merged.entries[0], original.entries[0])
        self.assertEqual((original, part), (before, evidence))
        part.entries[2].title = part.source_titles[2] = "1.7. Examples with One Parameter"
        changed = document_diff(original, [part]).records[2]
        self.assertEqual((changed.kind, changed.after.title), ("change", "1.7 Examples with One Parameter"))
        original.entries[0].note = ""  # A user-created bookmark of the same name has no synthetic marker.
        self.assertEqual(document_diff(original, [part]).records[-1].kind, "missing")

    @patch("vision_review.read_region")
    def test_generate_in_page_order_carry_chapter_and_locate_targets_by_local_footer(self, send):
        send.side_effect = [
            [image_row("Chapter 1 Basics", 1, 1), image_row("1.1 First", 1, 2, 145)],
            [image_row("1.2 More", 1, 4), image_row("An unreadable target", 2, None, 145)]]
        before = self.pdf.read_bytes()
        result = self.run_ai(VISION)
        draft, _, _ = restore_state(result["draft"])
        self.assertEqual(self.pdf.read_bytes(), before)
        self.assertEqual([e.title for e in draft.entries], ["Chapter 1 Basics", "1.1 First", "1.2 More", "An unreadable target"])
        self.assertEqual([e.level for e in draft.entries], [1, 2, 2, 2])
        self.assertEqual([e.pdf_page for e in draft.entries], [3, 4, 6, None])
        self.assertEqual([e.source_page for e in draft.entries], [1, 1, 2, 2])
        self.assertTrue(all(e.source_rect and not e.confirmed for e in draft.entries))
        self.assertEqual(send.call_count, 2)
        self.assertIn("1.1 First", [r["title"] for r in send.call_args_list[1].args[-1]["前页章节"]])

    @patch("vision_review.read_region")
    def test_unsaved_book_context_missing_chapter_and_cross_page_adoption(self, send):
        original = Draft(self.pdf, 8, [
            DraftEntry(1, "目录", None, 1),
            DraftEntry(1, "1.1 First", 2, 4, confirmed=True),
            DraftEntry(1, "1.2 More", 4, 6),
            DraftEntry(1, "Original appendix", None, 8),
        ], [1, 3], {"offset": 2}, "本地 OCR", [])
        before = deepcopy(original)
        self.book.update(first=None, last=None)
        send.side_effect = [[image_row("Chapter 1 Basics", 1, 1), image_row("1.1 First", 2, 2, 140)],
                            [image_row("1.2 More", 2, 4)]]
        result = self.run_ai(REVIEW, current_draft=original)
        persisted = restore_state(result["draft"])[0]
        self.assertEqual(original, before)
        self.assertEqual(persisted, before)
        contexts = [call.args[-1] for call in send.call_args_list]
        self.assertEqual([c["目录原页"] for c in contexts], [1, 3])
        self.assertEqual([r["title"] for r in contexts[0]["原目录参考"]],
                         [e.title for e in original.entries])
        self.assertNotIn(str(self.pdf), str(contexts))
        parts = [restore_state(s)[0] for s in result["pages"]]
        diff = document_diff(original, list(reversed(parts)))
        chapter, first, more = diff.records[:3]
        self.assertEqual((chapter.kind, chapter.insert_before), ("new", 1))
        self.assertEqual((first.kind, first.parent_id, first.protected), ("change", chapter.id, True))
        self.assertEqual((more.source_page, more.parent_id), (3, chapter.id))
        self.assertTrue(any(r.kind == "missing" and r.before.title == "Original appendix" for r in diff.records))
        with self.assertRaises(BookmarkError):
            merge_recognition(original, diff, [first.id], allow_protected=[first.id])
        with self.assertRaises(BookmarkError):
            merge_recognition(original, diff, [chapter.id, first.id, more.id])
        merged = merge_recognition(original, diff, [chapter.id, first.id, more.id], allow_protected=[first.id])
        self.assertEqual([e.level for e in merged.entries], [1, 1, 2, 2, 1])
        self.assertEqual(merged.entries[-1], before.entries[-1])
        self.assertEqual(original, before)

    @patch("vision_review.read_region")
    def test_segmented_mapping_and_coverage_gaps_never_use_a_directory_page_as_target(self, send):
        original = Draft(self.pdf, 8, [], [1], {"segments": [
            {"printed_start": 1, "printed_end": 2, "pdf_start": 1},
            {"printed_start": 5, "printed_end": 6, "pdf_start": 7},
        ]}, "本地 OCR", [])
        self.book.update(first=1, last=1, review_state=snapshot_state(original))
        send.return_value = [image_row("Page one", 1, 1), image_row("Gap", 1, 3, 150),
                             image_row("Page seven", 1, 5, 300)]
        result = self.run_ai(REVIEW)
        base = restore_state(result["draft"])[0]
        rows = restore_state(result["pages"][0])[0].entries
        self.assertEqual([e.pdf_page for e in rows], [None, None, 7])
        self.assertEqual(base.mapping, original.mapping)

    @patch("vision_review.read_region")
    def test_unreadable_rows_remain_missing_duplicates_and_reordered_matches_cannot_replace(self, send):
        original = Draft(self.pdf, 8, [DraftEntry(1, text, 2, 4) for text in ("One","Same","Same","Four")],
                         [1], {"offset": 2}, "本地 OCR", [])
        self.book.update(first=1, last=1)
        send.return_value = [image_row(t, 1, 2, 50 + 85*i) for i, t in enumerate(("Four","Same","One"))]
        result = self.run_ai(REVIEW, current_draft=original)
        diff = document_diff(original, [restore_state(result["pages"][0])[0]])
        self.assertTrue(all(r.kind == "ambiguous" for r in diff.records[:3]))
        self.assertEqual([r.before.title for r in diff.records if r.kind == "missing"],
                         [e.title for e in original.entries])
        self.assertEqual(merge_recognition(original, diff, []), original)
        self.assertEqual(len(original.entries), 4)

    @patch("vision_review.read_region")
    def test_missing_parent_in_both_image_and_json_is_not_invented_or_promoted(self, send):
        self.book.update(first=1, last=1)
        source = Draft(self.pdf, 8, [DraftEntry(1, "1.1 First", 2, 4)], [1], {"offset": 2}, "OCR", [])
        send.return_value = [image_row("1.1 First", 1, 2)]
        result = self.run_ai(REVIEW, current_draft=source)
        diff = document_diff(source, [restore_state(result["pages"][0])[0]])
        candidate, = diff.records
        self.assertEqual((candidate.kind, candidate.after.level), ("change", 2))
        self.assertIn("缺少", candidate.after.note)
        with self.assertRaises(BookmarkError):
            merge_recognition(source, diff, [candidate.id])
        self.assertEqual(source.entries[0].level, 1)

    @patch("vision_review.read_region")
    def test_two_columns_read_down_the_left_before_the_right(self, send):
        self.book.update(first=1, last=1, layout="double")
        send.return_value = [dict(title=title, level=1, printed_page=None, box=box) for title, box in (
            ("right top", [530, 100, 940, 160]), ("left bottom", [20, 350, 450, 400]),
            ("right bottom", [520, 300, 930, 380]), ("left top", [20, 50, 440, 110]))]
        result = self.run_ai(VISION)
        draft = restore_state(result["draft"])[0]
        self.assertEqual(draft.source_titles, ["left top", "left bottom", "right top", "right bottom"])
        self.assertEqual(draft.source_titles, [e.title for e in draft.entries])
