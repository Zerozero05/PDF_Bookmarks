"""Regressions for local chapter edits, bookmarked points and bounded service checks."""
import json
from pathlib import Path
from tempfile import TemporaryDirectory
from threading import Event
import unittest
from unittest.mock import patch

import pymupdf
from bookmarks_core import BookmarkError, inspect_pdf, write_plan
from bookmark_destinations import existing_point
from editor_session import restore_state, snapshot_state
from outline_workflow import calibration, insertion_range, parse_outline, sample_pages
from toc_generation import Draft, DraftEntry, _hierarchy, apply_mapping, generate_toc, load_draft, save_toc, to_toc
from vision_review import probe_service


class OutlineWorkflowTests(unittest.TestCase):
    def test_v2_roundtrip_on_cropped_rotated_pages(self):
        with TemporaryDirectory() as tmp:
            pdf, toc = Path(tmp)/"crop.pdf", Path(tmp)/"crop.toc.json"
            with pymupdf.open() as doc:
                for rotation in (0, 90, 180, 270):
                    page = doc.new_page(width=480, height=640)
                    page.set_cropbox(pymupdf.Rect(25, 32, 450, 590))
                    page.set_rotation(rotation)
                doc.save(pdf)
            rows = [DraftEntry(1, f"Chapter {i}", i, i, confirmed=True, target_point=(.27, .68))
                    for i in range(1, 5)]
            draft = Draft(pdf, 4, rows, [], {"offset": 0}, "test", [], page_labels={"front": 1, "body": 3})
            save_toc(draft, toc)
            self.assertEqual(load_draft(pdf, toc).entries[0].target_point, (.27, .68))
            restored, _, _ = restore_state(snapshot_state(draft))
            self.assertEqual(restored.page_labels, draft.page_labels)
            plan = inspect_pdf(pdf, toc)
            from bookmarks import plan_record
            self.assertEqual(plan_record(plan, "replace")["page_labels"], {"front":1, "body":3})
            write_plan(plan, existing="replace", backup=False)
            with pymupdf.open(pdf) as doc:
                self.assertEqual([p.get_label() for p in doc], ["i", "ii", "1", "2"])
                for i, item in enumerate(doc.get_toc(False)):
                    point = item[3]["to"]
                    page = doc[i]
                    self.assertAlmostEqual(point.x/page.rect.width, .27, places=3)
                    self.assertAlmostEqual(point.y/page.rect.height, .68, places=3)
                    recovered = existing_point(doc, item[3]["xref"], i+1)
                    for a, b in zip(recovered, (.27, .68)):
                        self.assertAlmostEqual(a, b, places=4)
            reused = generate_toc(pdf, prefer_existing=True)
            self.assertIsNotNone(reused.entries[0].target_point)
            apply_mapping(draft, {"offset": 1})
            self.assertIsNone(draft.entries[0].target_point)

    def test_labels_and_position_validation_preserve_input(self):
        with TemporaryDirectory() as tmp:
            pdf, toc = Path(tmp)/"x.pdf", Path(tmp)/"x.json"
            with pymupdf.open() as doc:
                doc.new_page()
                doc.save(pdf)
            original = pdf.read_bytes()
            for node, extra in [({"target_point": [True, 0]}, {}), ({"target_point": [-.1, 0]}, {}),
                                ({}, {"page_labels": {"front": 1, "body": 1}})]:
                toc.write_text(json.dumps({"version": 2, "bookmarks": [{"title":"Test", "pdf_page":1, **node}], **extra}))
                with self.assertRaises(BookmarkError):
                    inspect_pdf(pdf, toc)
            self.assertEqual(original, pdf.read_bytes())

    def test_manual_segment_keeps_printed_page_and_verification_failure_is_atomic(self):
        with TemporaryDirectory() as tmp:
            pdf, toc = Path(tmp)/"body.pdf", Path(tmp)/"body.json"
            with pymupdf.open() as doc:
                doc.new_page()
                doc.new_page()
                doc.save(pdf)
            row = DraftEntry(1, "Chapter 1", 7, 2, confirmed=True)
            draft = Draft(pdf, 2, [row], [], None, "test", [], preserve_printed_pages=True)
            save_toc(draft, toc)
            imported = load_draft(pdf, toc)
            self.assertEqual((imported.entries[0].printed_page, imported.entries[0].pdf_page), (7,2))
            with patch("bookmark_destinations.verify_extras", side_effect=ValueError("readback failed")):
                prior = pdf.read_bytes()
                with self.assertRaisesRegex(BookmarkError, "readback failed"):
                    write_plan(inspect_pdf(pdf,toc), existing="replace", backup=False)
                self.assertEqual(pdf.read_bytes(), prior)
                self.assertFalse(list(pdf.parent.glob("*.lock")))

    def test_legacy_output_and_unknown_roman_target(self):
        entries = parse_outline("Chapter 1 Test .... 5\n    1.1 Methods\t8\n    1.2 Version 2\n    Preface ... xii", {"offset":1}, 14)
        self.assertEqual([(e.level,e.printed_page,e.pdf_page) for e in entries], [(1,5,6),(2,8,9),(2,None,None),(2,None,None)])
        self.assertIn("xii", entries[-1].note)
        self.assertFalse(any(e.confirmed for e in entries))
        draft = Draft(Path("a.pdf"), 14, entries, [], None, "test", [])
        self.assertEqual(insertion_range(draft, 0, "替换所选项及子项"), (0,4,1))
        entries[0].confirmed = True
        self.assertEqual(to_toc(Draft(Path("a.pdf"),14,entries[:1],[],None,"test",[]))["version"], 1)

    def test_calibration_preserves_protected_rows_and_chapters(self):
        entries = [DraftEntry(1, "Chapter 1", 1, 2), DraftEntry(2,"A",2,3),
                   DraftEntry(2,"B",3,4,confirmed=True), DraftEntry(2,"C",4,5), DraftEntry(1,"Chapter 2",5,6)]
        rows = calibration(entries, [0], 0, 3, 10, {1})
        self.assertEqual([(r.index,r.after) for r in rows], [(0,3),(3,6)])
        with self.assertRaises(ValueError):
            calibration(entries,[0,2],0,3,10,set())
        with TemporaryDirectory() as tmp:
            path = Path(tmp)/"sample.pdf"
            with pymupdf.open() as doc:
                for i in range(10):
                    page = doc.new_page()
                    page.insert_text((40, 55), f"Chapter {i-1}")
                    page.insert_text((130, page.rect.height-30), str(1 if i == 2 else 777))
                doc.save(path)
            evidence = sample_pages(path, rows, Event())
            self.assertEqual(evidence, {0:"标题或页脚相符",3:"页脚冲突"})

    def test_interior_and_terminal_references(self):
        titles = ["第一章 数", "1.1 实数", "参考文献", "第二章 测度", "2.1 集", "参考文献"]
        levels = _hierarchy([(t,i,1,"") for i,t in enumerate(titles)], [(1,0)]*len(titles))
        self.assertEqual([v[0] for v in levels], [1,2,2,1,2,1])

    def test_probe_sends_synthetic_png_checks_both_levels(self):
        rows=[dict(title="Chapter 1 Basics",level=1,printed_page=7,box=[0,0,900,300]),
              dict(title="1.1 Example",level=2,printed_page=9,box=[20,400,900,700])]
        with patch("vision_review.read_region",return_value=rows) as send:
            self.assertIn("测试通过", probe_service("https://example.org", "vision", "fake", Event()))
            self.assertTrue(send.call_args.args[3].startswith(b"\x89PNG\r\n\x1a\n"))
            rows[1]["level"]=1
            with self.assertRaisesRegex(ValueError, "层级"):
                probe_service("https://example.org", "vision", "fake", Event())
