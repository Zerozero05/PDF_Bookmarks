"""Printed folios can jump, restart or disagree with a viewer's physical counter."""
from copy import deepcopy
from pathlib import Path
from tempfile import TemporaryDirectory
from threading import Event
import unittest
from unittest.mock import patch

import pymupdf
from toc_generation import Draft, DraftEntry, _Line, generate_toc, resolve_missing_targets


class MissingTargetTests(unittest.TestCase):
    def setUp(self):
        folder = TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.pdf = Path(folder.name) / "book.pdf"

    def book(self, folios, labels, contents="Chapter A ..... 1\n1.1 Heading ..... 2"):
        with pymupdf.open() as doc:
            doc.new_page().insert_text((80, 130), "Contents\n" + contents)
            for n in folios:
                page = doc.new_page()
                page.insert_text((80, 200), "Body page with running text")
                if n:
                    page.insert_text((70, 60), str(n))
            if labels:
                doc.set_page_labels(labels)
            doc.save(self.pdf)

    def draft(self, printed):
        with pymupdf.open(self.pdf) as doc:
            return Draft(self.pdf, len(doc), [DraftEntry(2, f"1.{i} Topic", n) for i, n in enumerate(printed, 1)],
                         [1], None, "local", [])

    def test_split_chapter_with_no_folio_recovers_only_from_unique_body_heading(self):
        from review_tools import diagnose_draft
        with pymupdf.open() as doc:
            doc.new_page().insert_text((60, 80), "Contents\nChapter 1\nFirst Steps ........\n1.1. Start .... 2\n"
                                       "Chapter 2\nAnother Topic .......\n2.1. More .... 4")
            for text in ("Chapter 1\nFirst Steps", "1.1. Start", "Another Topic", "2.1. More"):
                doc.new_page().insert_text((60, 100), text)
            doc.set_page_labels([{"startpage": 0, "style": "r"}, {"startpage": 1, "style": "D"}])
            doc.save(self.pdf)
        draft = generate_toc(self.pdf, toc_start=1, toc_end=1)
        chapter, child, other, _ = draft.entries[1:]
        self.assertEqual((chapter.title, chapter.level, chapter.printed_page, chapter.pdf_page),
                         ("Chapter 1 First Steps", 1, None, 2))
        self.assertEqual((child.level, child.pdf_page, other.pdf_page), (2, 3, None))
        self.assertEqual(chapter.source_page, 1)
        self.assertLess(chapter.source_rect[1], chapter.source_rect[3])
        self.assertLessEqual(chapter.source_rect[3], child.source_rect[3])
        self.assertFalse(any(e.confirmed for e in draft.entries))
        self.assertFalse(any(issue.code == "missing_chapter" for issue in diagnose_draft(draft)))
        del draft.entries[1]
        draft.entries[1].level = 1
        self.assertEqual([i.index for i in diagnose_draft(draft) if i.code == "missing_chapter"], [1])

    def test_split_label_cannot_take_a_name_from_another_column_or_distant_row(self):
        from toc_generation import _parse
        for column, y in [(1, 14), (0, 48)]:
            lines = [_Line("Chapter 1", 5, 4, 8, 1), _Line("Other Name ......", 5, y, 8, 1, column=column),
                     _Line("1.1. Item ..... 3", 5, y + 10, 8, 1, column=column)]
            self.assertEqual([row[0] for row in _parse(lines)], ["1.1. Item"])

    def test_jumps_duplicates_and_explicit_anchor_survive_repair(self):
        self.book([1, 2, 4, 5, 5, 6], [
            dict(startpage=0, style="r", firstpagenum=1),
            dict(startpage=1, style="D", firstpagenum=1),
            dict(startpage=3, style="D", firstpagenum=4),
            dict(startpage=5, style="D", firstpagenum=5)])
        original = self.draft([1, 2, 3, 4, 5, 6])
        original.entries[1].pdf_page = 88
        original.entries[-1].pdf_page = 4
        original.entries[-1].confirmed = True
        original.entries[-1].target_point = (.2,.4)
        before = deepcopy(original)
        out = resolve_missing_targets(original)
        self.assertEqual([e.pdf_page for e in out.entries], [2,3,None,4,None,4])
        self.assertEqual(out.entries[-1], before.entries[-1])
        self.assertEqual(before, original)

    def test_new_local_toc_uses_segment_labels_without_footer_evidence(self):
        self.book([None]*5, [dict(startpage=0, style="r", firstpagenum=1),
                            dict(startpage=2, style="D", firstpagenum=1),
                            dict(startpage=4, style="D", firstpagenum=4)],
                  "Chapter Alpha ........ 1\n1.1 Beta ........ 2\n1.2 Gamma ........ 4")
        d = generate_toc(self.pdf, toc_start=1, toc_end=1)
        self.assertEqual([(e.printed_page,e.pdf_page) for e in d.entries], [(None,1),(1,3),(2,4),(4,5)])
        self.assertTrue(d.preserve_printed_pages)

    def test_plain_identity_labels_do_not_override_a_confirmed_offset(self):
        self.book([1,2,3,4,5], [dict(startpage=0,style="D",firstpagenum=1)])
        d = self.draft([1,2,4])
        d.entries[0].pdf_page, d.entries[0].confirmed = 2, True
        out = resolve_missing_targets(d)
        self.assertEqual([e.pdf_page for e in out.entries], [2,3,5])

    def test_partially_labelled_book_uses_direct_contiguous_folios_for_unlabelled_body(self):
        self.book([1,2,3,4,5,6], [dict(startpage=0,style="r",firstpagenum=1),
                                  dict(startpage=1,style="D",firstpagenum=1),
                                  dict(startpage=4,prefix="Appendix")])
        out = resolve_missing_targets(self.draft([1,3,4,6]))
        self.assertEqual([e.pdf_page for e in out.entries], [2,4,5,7])

    def test_unlabelled_book_with_an_insert_preserves_only_evidenced_targets(self):
        self.book([*range(1,10),None,*range(10,20)], [])
        d = self.draft(range(1,20))
        out = resolve_missing_targets(d, cancel=Event())
        self.assertEqual([e.pdf_page for e in out.entries], [*range(2,11),*range(12,22)])
        self.assertIsNone(out.mapping)
        self.assertFalse(any(e.confirmed for e in out.entries))

    def test_restored_draft_without_source_pages_uses_anchor_only_to_find_independent_evidence(self):
        self.book([1,2,3,None,None], [])
        draft = self.draft([1,2,4])
        draft.toc_pages = []
        draft.entries[0].pdf_page, draft.entries[0].confirmed = 2, True
        out = resolve_missing_targets(draft)
        self.assertEqual([e.pdf_page for e in out.entries], [2,3,None])

    def test_unknown_scan_area_uses_bounded_local_ocr_and_keeps_unchecked_targets_pending(self):
        with pymupdf.open() as doc:
            for _ in range(61):
                page = doc.new_page()
                page.draw_line((30,30),(40,30))
            doc.set_page_labels([dict(startpage=0,style="r",firstpagenum=1),
                                 dict(startpage=1,style="D",firstpagenum=1),
                                 dict(startpage=4,prefix="S")])
            doc.save(self.pdf)
        def simulated_folio(number):
            return [_Line(str(number - 1), 55, 20, 10, .99)], 595, 842
        with patch("toc_generation._body_reader") as reader:
            reader.return_value.side_effect = simulated_folio
            out = resolve_missing_targets(self.draft(range(1,60)))
        self.assertGreater(reader.return_value.call_count, 0)
        self.assertLessEqual(reader.return_value.call_count, 12)
        self.assertEqual(out.entries[4].pdf_page, 6)
        self.assertIsNone(out.entries[-1].pdf_page)
