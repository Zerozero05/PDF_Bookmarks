"""Local-only regressions for bookmark creation, review and export."""
from dataclasses import replace
from pathlib import Path
from tempfile import TemporaryDirectory
from threading import Event
import unittest

import pymupdf

from bookmarks_core import BookmarkError, inspect_pdf, write_plan
from bookmark_destinations import existing_point
from outline_evidence import Heading, audit, discover, fill_from_links, key, scan
from outline_outputs import export_links, import_books, markdown, verify_volumes
from review_tools import (RecognitionDiff, RecognitionRecord, deletion_signature,
                          merge_recognition, respect_editor_choices, restrict_change)
from toc_generation import Draft, DraftEntry, _unique_folios


class OutlineStudioTests(unittest.TestCase):
    def setUp(self):
        folder = TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.pdf = Path(folder.name) / "new book.pdf"
        self.rows = [DraftEntry(1, "1.1 First", 1, 2, source_page=1, source_rect=(.1, .2, .8, .24)),
                     DraftEntry(1, "1.2 Second", 2, 3, source_page=1, source_rect=(.1, .3, .8, .34))]
        self.draft = Draft(self.pdf, 5, self.rows, [1], None, "test", [])
        with pymupdf.open() as doc:
            for n in range(5):
                page = doc.new_page(width=500, height=800)
                if n in (2, 3):
                    page.insert_text((40, 140), self.rows[n-2].title, fontsize=16)
                if n == 4:
                    page.insert_text((40, 140), "Theorem 1.1", fontsize=16)
                for i in range(6):
                    page.insert_text((40, 300+i*20), f"Body paragraph {n}-{i}", fontsize=10)
            doc.set_toc([[1, "First", 3], [1, "Second", 4]])
            doc.xref_set_key(doc.get_outline_xrefs()[0], "F", "2")
            doc.set_page_labels([dict(startpage=0, style="r", firstpagenum=1),
                                 dict(startpage=2, style="D", prefix="A-", firstpagenum=1)])
            doc.save(self.pdf)

    def test_scan_group_verify_and_cancel(self):
        with pymupdf.open(self.pdf) as doc:
            rows, size, _ = scan(doc, {1}, None, lambda _: None)
            self.assertEqual([e.title for e in discover(rows, size)], [r.title for r in self.rows])
            self.assertEqual([e.title for e in discover(rows, size, math=True)], ["Theorem 1.1"])
            delta, fixes = audit(doc, self.draft, rows)[0]
            self.assertEqual((delta, [f.page for f in fixes]), (1, [3, 4]))
            self.assertTrue(all(f.point and f.point[1] > 0 for f in fixes))
            self.assertEqual(self.rows[0].pdf_page, 2)
            self.rows[0].confirmed = True
            self.assertEqual(audit(doc, self.draft, rows, protected={1}), [])
            stop = Event()
            stop.set()
            with self.assertRaises(BookmarkError):
                scan(doc, set(), stop, lambda _: None)

    def test_audit_boundary_separates_shift_from_offset_and_never_infers_across_gaps(self):
        from outline_evidence import audit_detail
        self.draft.page_count = 110
        self.draft.entries = [DraftEntry(1, f"Title {p}", p, p + 13) for p in (58, 59, 61, 63)]
        self.draft.entries[1].confirmed = True
        with pymupdf.open() as doc:
            for _ in range(self.draft.page_count):
                doc.new_page()
            for shift in (2, -1):
                headings = [Heading(entry.pdf_page + (shift if i > 1 else 0), entry.title,
                                    14, True, (.1, .2, .8, .23)) for i, entry in enumerate(self.draft.entries)]
                anchors = {}
                groups = audit(doc, self.draft, headings, protected={0}, anchors=anchors)
                self.assertEqual([delta for delta, _ in groups], [shift])
                self.assertEqual([f.index for f in groups[0][1]], [2, 3])
                detail = audit_detail(self.draft, groups[0][1], anchors)
                self.assertIn("印刷 59 → PDF 72（偏移 +13", detail)
                self.assertIn("再前一项", detail)
                self.assertIn(f"偏移 {13 + shift:+d}", detail)
                self.assertIn(f"PDF 74 → {74+shift}", detail)
                self.assertIn("前项无连续依据", audit_detail(self.draft, groups[0][1], {0: "正文标题"}))
                self.assertEqual(self.draft.entries[2].pdf_page, 74)
            self.draft.entries[1].printed_page = 60
            self.draft.entries[1].pdf_page = 73
            self.assertIn("前项无连续依据", audit_detail(self.draft, groups[0][1], anchors))
            self.draft.entries[3].printed_page = 1
            self.assertEqual(len(audit(doc, self.draft, headings, protected={0})), 2)
            self.draft.entries[2].printed_page = None
            self.assertIn("无可比数字", audit_detail(self.draft, groups[0][1], anchors))

    def test_chinese_heading_roles_and_conservative_short_matches(self):
        titles = ["第一篇 基础", "第一章 预备知识", "第一节 极限", "第一小节 定义", "第二节 收敛"]
        rows = [Heading(i+1, text, 14, True, (.1, .17, .6, .22)) for i, text in enumerate(titles)]
        self.assertEqual([e.level for e in discover(rows, 11)], [1, 2, 3, 4, 3])
        self.assertEqual([e.level for e in discover(rows, 11, styles=[(14, True)])], [1]*5)
        self.draft.entries = [DraftEntry(1, "引言", None)]
        heading = replace(rows[2], text="引言", bold=False)
        with pymupdf.open(self.pdf) as doc:
            self.assertEqual(audit(doc, self.draft, [heading], body=11)[0][1][0].page, 3)
            for weak in ([replace(heading, size=11)], [heading, replace(heading, page=4)],
                         [replace(heading, rect=(.1, .6, .5, .68))]):
                self.assertEqual(audit(doc, self.draft, weak, body=11), [])
            self.assertFalse(audit(doc, self.draft, [heading], protected={0}, body=11))

    def test_missing_front_matter_uses_only_a_unique_non_directory_link(self):
        from toc_generation import resolve_missing_targets
        linked = self.pdf.with_name("front.pdf")
        export_links(self.draft, linked, None)
        self.draft.pdf_path = linked
        self.rows[0] = replace(self.rows[0], title="Preface", printed_page=None, pdf_page=None)
        self.rows[1].pdf_page = 5
        result = resolve_missing_targets(self.draft)
        self.assertEqual([r.pdf_page for r in result.entries], [2, 5])
        self.assertIsNone(self.rows[0].pdf_page)
        self.draft.toc_pages.append(2)
        self.assertIsNone(resolve_missing_targets(self.draft).entries[0].pdf_page)

    def test_volume_order_checks_content_and_identity(self):
        files = [self.pdf.with_name(name + ".pdf") for name in ("one", "two")]
        with pymupdf.open(self.pdf) as doc:
            for path, (first, last) in zip(files, [(0, 1), (2, 4)]):
                with pymupdf.open() as part:
                    part.insert_pdf(doc, from_page=first, to_page=last)
                    part.save(path)
            self.assertEqual(verify_volumes(files, doc, None), [("one.pdf", 1, 2, 2), ("two.pdf", 3, 5, 3)])
            with self.assertRaisesRegex(ValueError, "文字不符"):
                verify_volumes(files[::-1], doc, None)
            for wrong in ([files[0]]*2, [self.pdf], files[:1]):
                with self.assertRaises(ValueError):
                    verify_volumes(wrong, doc, None)

    def test_chapter_text_cannot_reassign_a_heading_to_a_different_destination(self):
        from outline_actions import check_chapter_order
        check_chapter_order(self.rows, ["1.1 Revised", "    1.2 Second"])
        with self.assertRaisesRegex(ValueError, "移动条目"):
            check_chapter_order(self.rows, ["1.2 Second", "    1.1 First"])
        with self.assertRaisesRegex(ValueError, "行数"):
            check_chapter_order(self.rows, ["1.1 First"])

    def test_titles_and_folios_do_not_collapse(self):
        self.assertNotEqual(key("1.23 A"), key("12.3 A"))
        self.assertNotEqual(key("x+y"), key("x-y"))
        self.assertNotEqual(key("L²"), key("L2"))
        self.assertEqual(key("1.2.  A"), key("1.2 A"))
        with pymupdf.open(self.pdf) as doc:
            self.assertEqual(_unique_folios(doc, {"i", "ii", "A-2"}, {1}, None),
                             {"i": None, "ii": 2, "A-2": 4})
            doc.set_page_labels([dict(startpage=n, style="r", firstpagenum=1) for n in (0, 2)])
            self.assertIsNone(_unique_folios(doc, {"ii"}, set(), None)["ii"])

    def test_conflicting_evidence_and_duplicate_headings(self):
        with pymupdf.open(self.pdf) as doc:
            page = doc[0]
            page.insert_link({"kind": pymupdf.LINK_GOTO, "page": 4, "to": pymupdf.Point(0, 0),
                              "from": pymupdf.Rect(50, 160, 400, 192)})
            doc.reload_page(page)
            rows = [Heading(n, title, 15, True, (.1,.3,.6,.35)) for n,title in
                    [(3, "1.1 First"), (4, "1.2 Second"), (5, "1.2 Second")]]
            warnings = []
            self.assertFalse(audit(doc, self.draft, rows, warnings=warnings))
            self.assertEqual(len(warnings), 2)
            fill_from_links(doc, self.draft, None)
            self.assertEqual((self.rows[0].pdf_page, self.rows[0].confidence), (2, "低"))

    def test_new_links_are_confined_to_copy(self):
        old = self.pdf.read_bytes()
        result = self.pdf.with_name("linked.pdf")
        export_links(self.draft, result, None)
        self.assertEqual(old, self.pdf.read_bytes())
        with pymupdf.open(result) as doc:
            self.assertEqual([r["page"] for r in doc[0].get_links()], [1, 2])
            self.rows[0].pdf_page = None
            fill_from_links(doc, self.draft, None)
            self.assertEqual(self.rows[0].pdf_page, 2)
        with self.assertRaises(ValueError):
            export_links(self.draft, result, None)
        self.assertIn("new%20book.pdf#page=2", markdown(self.draft))

    def test_explicit_whole_page_survives_draft_json_and_both_writers(self):
        from current_write_ui import write_difference
        from editor_session import snapshot_state, restore_state
        from toc_generation import load_embedded_draft, load_draft, save_toc, to_toc
        draft = load_embedded_draft(self.pdf)
        self.assertIsNotNone(draft.entries[0].target_point)
        draft.entries[0].target_point = None
        draft.entries[0].reset_point = True
        restored, _, _ = restore_state(snapshot_state(draft))
        self.assertTrue(restored.entries[0].reset_point)
        toc = save_toc(restored, self.pdf.with_suffix(".toc.json"), require_confirmation=False)
        self.assertTrue(load_draft(self.pdf, toc).entries[0].reset_point)
        outline = to_toc(restored, require_confirmation=False)
        twin = self.pdf.with_name("direct.pdf")
        twin.write_bytes(self.pdf.read_bytes())
        plans = [inspect_pdf(twin, None, outline=outline), inspect_pdf(self.pdf, toc)]
        self.assertEqual(plans[0].preview, plans[1].preview)
        for plan in plans:
            self.assertEqual(write_difference(plan)[0], [(0, 0)])
            write_plan(plan, "replace", backup=False)
            with pymupdf.open(plan.pdf_path) as doc:
                first, second = doc.get_outline_xrefs()
                self.assertIn("/Fit", doc.xref_get_key(first, "Dest")[1])
                self.assertEqual(doc.xref_get_key(first, "A")[0], "null")
                self.assertIsNone(existing_point(doc, first, 3))
                self.assertIsNotNone(existing_point(doc, second, 4))
                self.assertEqual(doc.xref_get_key(first, "F"), ("int", "2"))
        for extras in ({"reset_point": 1}, {"reset_point": True, "target_point": [.1, .2]}):
            with self.assertRaises(BookmarkError):
                inspect_pdf(self.pdf, None, outline={"version": 2, "bookmarks": [
                    {"title": "Conflict", "pdf_page": 2, **extras}]})

    def test_preserve_styles_and_same_page_target(self):
        with pymupdf.open(self.pdf) as doc:
            original = doc.get_outline_xrefs()
            action = doc.xref_get_key(original[0], "A")
        plan = inspect_pdf(self.pdf, None, outline={"version": 2, "bookmarks": [
            {"title":"Renamed", "pdf_page":3},
            {"title":"Second", "pdf_page":4, "target_point":[.12,.65]}]})
        write_plan(plan, "replace", backup=False)
        with pymupdf.open(self.pdf) as doc:
            self.assertEqual(doc.get_outline_xrefs(), original)
            self.assertEqual(doc.xref_get_key(original[0], "A"), action)
            self.assertEqual(doc.xref_get_key(original[0], "F"), ("int", "2"))
            self.assertAlmostEqual(existing_point(doc, original[1], 4)[1], .65, places=4)
        plan = inspect_pdf(self.pdf, None, outline={"version": 2, "bookmarks": [
            {"title":"Extra", "pdf_page":1}, {"title":"Renamed", "pdf_page":3},
            {"title":"Second", "pdf_page":4}]})
        write_plan(plan, "replace", backup=False, bookmark_style="italic")
        with pymupdf.open(self.pdf) as doc:
            refs = doc.get_outline_xrefs()
            self.assertEqual(doc.xref_get_key(refs[1], "F"), ("int", "3"))
            self.assertAlmostEqual(existing_point(doc, refs[2], 4)[1], .65, places=4)

    def test_migration_does_not_copy_old_page_numbers(self):
        items = import_books([self.pdf], 4, None)
        self.assertTrue(all(not e.pdf_page and not e.target_point for e in items))
        self.assertEqual([e.pdf_page for e in import_books([self.pdf]*2, 10, None, combined=True)], [3,4,8,9])
        with self.assertRaises(ValueError):
            import_books([self.pdf]*2, 9, None, combined=True)

    def test_neighbour_pages_are_only_a_hint_inside_a_consistent_segment(self):
        from toc_generation import neighbouring_target
        before, after = self.rows
        after = replace(after, printed_page=3, pdf_page=4)
        middle = DraftEntry(1, "1.2 Center", 2, None, source_page=1)
        draft = replace(self.draft, entries=[before, middle, after])
        self.assertEqual(neighbouring_target(draft, 1), 3)
        self.assertIsNone(middle.pdf_page)
        self.assertIsNone(neighbouring_target(draft, 0))
        self.assertIsNone(neighbouring_target(draft, 2))
        for changes in (dict(confirmed=True), dict(target_point=(.5, .5)), dict(printed_page=None),
                        dict(title="Preface"), dict(printed_page=1), dict(pdf_page=3), dict(source_page=3)):
            with self.subTest(changes=changes):
                self.assertIsNone(neighbouring_target(
                    replace(draft, entries=[before, replace(middle, **changes), after]), 1))
        self.assertIsNone(neighbouring_target(replace(draft, toc_pages=[1, 3]), 1))
        self.assertIsNone(neighbouring_target(
            replace(draft, entries=[before, middle, replace(after, pdf_page=5)]), 1))
        for mapping in ({"offset": 2}, {"segments": []}, {"segments": [
                {"printed_start": 1, "printed_end": 2, "pdf_start": 2},
                {"printed_start": 3, "printed_end": 4, "pdf_start": 4}]}):
            self.assertIsNone(neighbouring_target(replace(draft, mapping=mapping), 1))
        self.assertEqual(neighbouring_target(replace(draft, mapping={"offset": 1}), 1), 3)

    def test_related_changes_require_review_together_and_format_checks_preserve_math(self):
        from review_tools import format_only, linked_changes
        before = self.rows[1]
        after = replace(before, title="1.2 Solution")
        parent = RecognitionRecord("p", "change", (1,), 0, before, after, False, 1, after.source_rect,
                                   source_title=after.title)
        child = replace(parent, id="c", candidate_index=1, parent_id="p")
        sibling = replace(parent, id="s", candidate_index=2)
        grandchild = replace(parent, id="g", candidate_index=3, parent_id="c")
        diff = RecognitionDiff((child, parent, sibling, grandchild), 1, None, tuple(self.rows), self.pdf, 5, None)
        groups = linked_changes(diff.records)
        self.assertEqual(groups["p"], {"p", "c", "g"})
        self.assertIs(groups["g"], groups["p"])
        self.assertNotIn("s", groups)
        with self.assertRaisesRegex(ValueError, "上级变更"):
            restrict_change(diff, parent, "title")
        self.assertTrue(format_only(replace(sibling, after=replace(before, title="1.2  Second"))))
        for a, b in [("x′", "x'"), ("x", "X"), ("ab", "a b"), ("A−B", "A-B"), ("1.2", "1.3")]:
            self.assertFalse(format_only(replace(sibling, before=replace(before, title=a),
                                                 after=replace(after, title=b))))

    def test_ai_adoption_is_scoped_and_respects_deletions(self):
        before = self.rows[1]
        after = replace(before, title="1.2 Fixed", pdf_page=4)
        change = RecognitionRecord("x", "change", (1,), 0, before, after, False, 1, after.source_rect,
                                   source_title=after.title)
        diff = RecognitionDiff((change,), 1, None, tuple(self.rows), self.pdf, 5, None)
        result = merge_recognition(self.draft, restrict_change(diff, change, "title"), ["x"])
        self.assertEqual((result.entries[1].title, result.entries[1].pdf_page), ("1.2 Fixed", 3))
        dotted = replace(change, after=replace(before, title="1.2. Second"))
        self.assertEqual(respect_editor_choices(replace(diff, records=(dotted,)), set()).records[0].kind, "existing")
        added = replace(change, kind="new", before=None, existing_indices=())
        hidden = respect_editor_choices(replace(diff, records=(added,)), {deletion_signature(after)})
        self.assertEqual(hidden.records[0].kind, "existing")
        self.assertEqual(respect_editor_choices(replace(diff, records=(added,)), set()).records[0].kind, "new")
