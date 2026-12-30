"""Printed folios can jump, restart or disagree with a viewer's physical counter."""
from copy import deepcopy
from pathlib import Path
from tempfile import TemporaryDirectory
from threading import Event
import unittest
from unittest.mock import patch

import pymupdf
from toc_generation import Draft, DraftEntry, _Line, generate_toc, infer_body_mapping, resolve_missing_targets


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

    def test_independent_page_numbers_and_full_headings_disambiguate_a_running_header(self):
        names = ["1 Linear Systems", "2 Solutions", "3 Curves", "4 Equations"]
        with pymupdf.open() as doc:
            page = doc.new_page()
            page.insert_text((45, 45), "Contents")
            for i, title in enumerate(names, 1):
                page.insert_text((45, 90+i*35), f"{title} ..... {i+1}")
            for i, title in enumerate(names, 1):
                page = doc.new_page()
                page.insert_text((25, 45), f"03   /   Volume {i:02}")
                page.insert_text((495, 45), str(i))
                page.insert_text((45, 165), title)
                page.insert_text((282, 795), str(i+1))
            doc.save(self.pdf)
        original = self.pdf.read_bytes()
        with patch("toc_generation._engine", side_effect=AssertionError("unexpected OCR")):
            draft = generate_toc(self.pdf, toc_start=1, toc_end=1)
        self.assertEqual(draft.mapping, {"offset": 0})
        self.assertEqual([e.pdf_page for e in draft.entries], [1, 2, 3, 4, 5])
        self.assertFalse(any(e.confirmed for e in draft.entries))
        self.assertEqual(self.pdf.read_bytes(), original)

    def test_ambiguous_headers_require_distinct_complete_titles_and_consistent_offsets(self):
        def sample(variant):
            names = ["1 Linear Systems", "2 Solutions", "3 Curves"]
            if variant == "repeated":
                names = ["Introduction"] * 3
            numbers = [2, 3, 4] if variant != "restart" else [2, 3, 2]
            entries = [DraftEntry(1, title, p) for title, p in zip(names, numbers)]
            draft = Draft(self.pdf, 4, entries, [1], None, "文字提取", [])
            calls = []

            def body(page):
                calls.append(page)
                if variant == "single":
                    return [_Line(str(page), 120, 380, 15, 1)], 300, 400
                title = names[page - 2]
                if variant == "partial" or variant == "one" and page != 2:
                    title += " continued"
                header = _Line("03 / Book", 10, 20, 12, 1, [(3, 10), (page + 10, 255)])
                other = _Line(title, 10, 24 if variant == "in_margin" else 80, 14, 1)
                footer = _Line(str(numbers[page - 2]), 148, 380, 14, 1)
                return [header, other, footer], 300, 400

            infer_body_mapping(draft, body, require_sample=True)
            return draft, calls

        for variant in ("partial", "one", "in_margin", "repeated", "restart"):
            with self.subTest(variant):
                draft, _ = sample(variant)
                self.assertIsNone(draft.mapping)
                self.assertTrue(all(entry.pdf_page is None for entry in draft.entries))
        for variant in ("single", "multiple"):
            draft, calls = sample(variant)
            self.assertEqual(draft.mapping, {"offset": 0})
            self.assertEqual(calls, [2, 3, 4])

    def test_mixed_margin_cannot_map_body_back_into_the_toc_or_override_inserted_pages(self):
        for case in ("directory", "insert", "duplicate_footer", "one_page", "different_offsets"):
            titles = ("1 Alpha Topic", "2 Beta Topic", "3 Gamma Topic")
            first = 1 if case == "directory" else 2
            values = [first+i for i in range(3)] if case != "one_page" else [2, 2, 2]
            entries = [DraftEntry(1, title, p) for title, p in zip(titles, values)]
            draft = Draft(self.pdf, 5, entries, [1], None, "测试", [])
            accessed = []

            def read(page):
                accessed.append(page)
                header = _Line("03 Book", 10, 15, 12, 1, [(3, 10), (page + 15, 280)])
                n = page - 1 if case == "different_offsets" and page > 3 else page
                names = [_Line(e.title, 20, 70+i*25, 14, 1) for i, e in enumerate(entries) if e.printed_page == n]
                if case == "insert" and page == 4:
                    n, names = 77, []
                footers = [_Line(str(n), 135, 380, 12, 1)]
                if case == "duplicate_footer":
                    footers.append(_Line(str(n+5), 60, 368, 12, 1))
                return [header, *names, *footers], 300, 400

            with self.subTest(case):
                infer_body_mapping(draft, read)
                self.assertIsNone(draft.mapping)
                self.assertFalse(any(e.confirmed for e in entries))
                if case == "directory":
                    self.assertEqual([e.pdf_page for e in entries], [None, 2, 3])
                    self.assertNotIn(1, accessed)
                elif case == "insert":
                    self.assertEqual([e.pdf_page for e in entries], [2, 3, None])
                else:
                    self.assertFalse(any(e.pdf_page for e in entries))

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
