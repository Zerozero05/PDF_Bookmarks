"""Draft safety, mapping and recognition checks use temporary PDFs only."""

import hashlib
import json
from pathlib import Path
import tempfile
import threading
import unittest
from unittest.mock import patch

import pymupdf

from bookmarks_core import BookmarkError, inspect_pdf
from session_cache import pdf_identity
import toc_generation as generation
from toc_generation import Draft, DraftEntry, apply_mapping, generate_toc, load_draft, save_toc, to_toc


class GenerationTests(unittest.TestCase):
    def setUp(self):
        temporary = tempfile.TemporaryDirectory(prefix="zotero-generation-")
        self.addCleanup(temporary.cleanup)
        self.folder = Path(temporary.name)
        self.pdf = self.folder / "中文书籍.pdf"
        with pymupdf.open() as document:
            for index in range(8):
                page = document.new_page(width=300, height=400)
                page.insert_text((20, 40), f"Original document page {index + 1}: contents unchanged.")
            document.save(self.pdf)
        self.digest = hashlib.sha256(self.pdf.read_bytes()).hexdigest()

    def draft(self):
        return Draft(self.pdf, 8, [DraftEntry(1, "第一章", 1, 3), DraftEntry(2, "§1.1 基础", 2, 4)], [], {"offset": 2}, "测试", [])

    def confirm(self, draft):
        for entry in draft.entries:
            entry.confirmed = True
        return draft

    def test_unconfirmed_cannot_export(self):
        with self.assertRaisesRegex(BookmarkError, "尚未确认"):
            to_toc(self.draft())

    def test_validated_output_preserves_manual_marks_and_older_json_format(self):
        draft = self.draft()
        draft.entries[0].confirmed = True
        path = self.folder / "目录.json"
        save_toc(draft, path, require_confirmation=False)
        self.assertEqual(json.loads(path.read_text(encoding="utf-8")), to_toc(self.confirm(self.draft())))
        self.assertEqual([row["pdf_page"] for row in inspect_pdf(self.pdf, path).preview], [3, 4])
        self.assertEqual([row.confirmed for row in draft.entries], [True, False])
        imported = load_draft(self.pdf, path, trust_imported=False)
        self.assertTrue(all(not row.confirmed and row.confidence == "已导入" for row in imported.entries))
        self.assertEqual(hashlib.sha256(self.pdf.read_bytes()).hexdigest(), self.digest)

    def test_invalid_rows_never_replace_the_json_in_either_output_mode(self):
        path = self.folder / "existing.json"
        path.write_bytes(b"original")
        for key, value in (("title", " "), ("level", 3), ("pdf_page", None), ("pdf_page", 9),
                           ("printed_page", 0), ("target_point", (1.1, 0))):
            for strict in (False, True):
                with self.subTest(field=key, value=value, strict=strict):
                    draft = self.confirm(self.draft())
                    setattr(draft.entries[1], key, value)
                    with self.assertRaises(generation.OutlineEntryError) as raised:
                        save_toc(draft, path, require_confirmation=strict)
                    self.assertEqual(raised.exception.index, 1)
                    self.assertEqual(path.read_bytes(), b"original")
        self.assertEqual(hashlib.sha256(self.pdf.read_bytes()).hexdigest(), self.digest)

    def test_changed_source_revision_rejects_json_replace_even_with_same_page_count(self):
        path = self.folder / "existing.json"
        path.write_bytes(b"original")
        revision = pdf_identity(self.pdf)[1:]
        with self.pdf.open("ab") as stream:
            stream.write(b"\n% revised edition\n")
        with self.assertRaisesRegex(BookmarkError, "PDF 自载入后已经改变"):
            save_toc(self.draft(), path, require_confirmation=False, expected_revision=revision)
        self.assertEqual(path.read_bytes(), b"original")

    def test_full_unmarked_outline_writes_all_42_entries_or_reports_the_exact_blocker(self):
        draft = self.draft()
        draft.mapping = None
        draft.entries = [DraftEntry(1, f"条目 {index + 1}", None, 1 + index // 6) for index in range(42)]
        draft.entries[-1].pdf_page = None
        path = self.folder / "新目录.json"
        with self.assertRaises(generation.OutlineEntryError) as raised:
            save_toc(draft, path, require_confirmation=False)
        self.assertEqual(raised.exception.index, 41)
        self.assertFalse(path.exists())
        draft.entries[-1].pdf_page = 8
        save_toc(draft, path, require_confirmation=False)
        preview = inspect_pdf(self.pdf, path).preview
        self.assertEqual([(item["title"], item["pdf_page"]) for item in preview],
                         [(entry.title, entry.pdf_page) for entry in draft.entries])
        self.assertFalse(any(entry.confirmed for entry in draft.entries))

    def test_export_preserves_manual_target_as_direct_page(self):
        draft = self.confirm(self.draft())
        draft.entries[1].pdf_page = 5
        data = to_toc(draft)
        self.assertEqual(data["bookmarks"][0]["page"], 1)
        self.assertEqual(data["bookmarks"][0]["children"][0]["pdf_page"], 5)
        self.assertNotIn("confirmed", str(data))

    def test_old_hand_edited_pair_survives_export_and_unusable_override(self):
        from review_tools import preview_mapping

        draft = self.confirm(self.draft())
        row = draft.entries[1]
        row.pdf_page, row.confidence = 5, "手工校正"
        self.assertFalse(draft.preserve_printed_pages)
        restored = load_draft(self.pdf, save_toc(draft, self.folder / "校正.json"))
        self.assertEqual((restored.entries[1].printed_page, restored.entries[1].pdf_page), (2, 5))
        for new_rule in ({"segments": [{"printed_start": 1, "printed_end": 1, "pdf_start": 2}]},
                         {"offset": 7}):
            with self.subTest(rule=new_rule):
                preview = preview_mapping(restored, new_rule, include_manual=True)
                self.assertEqual([(r.index, r.before, r.after) for r in preview.protected], [(1, 5, None)])
                self.assertEqual(apply_mapping(restored, new_rule, include_manual=True), 1)
                self.assertEqual(restored.entries[1].pdf_page, 5)
                self.assertTrue(restored.entries[1].confirmed)

    def test_mapping_does_not_guess_uncovered_pages_or_change_front_matter(self):
        draft = self.confirm(self.draft())
        draft.entries.insert(0, DraftEntry(1, "前言", None, 1, confirmed=True))
        apply_mapping(draft, {"segments": [{"printed_start": 1, "printed_end": 1, "pdf_start": 3}]})
        self.assertEqual(draft.entries[0].pdf_page, 1)
        self.assertTrue(draft.entries[0].confirmed)
        self.assertEqual(draft.entries[1].pdf_page, 3)
        self.assertFalse(draft.entries[1].confirmed)
        self.assertIsNone(draft.entries[2].pdf_page)

    def test_segment_index_handles_unordered_rules_gaps_and_explicit_targets_on_round_trip(self):
        draft = self.draft()
        later = {"printed_start": 6, "printed_end": 7, "pdf_start": 7}
        earlier = {"printed_start": 2, "printed_end": 3, "pdf_start": 3}
        draft.mapping = {"segments": [later, earlier]}
        draft.preserve_printed_pages = True
        # Before, at and between segments, plus an explicit override inside one.
        pairs = [(1, 1), (2, 3), (3, 4), (4, 5), (6, 7), (7, 8), (3, 6), (8, 8)]
        draft.entries = [DraftEntry(1, str(i), p, page, confirmed=True)
                         for i, (p, page) in enumerate(pairs)]
        path = save_toc(draft, self.folder / "乱序分段.json")
        data = json.loads(path.read_text(encoding="utf-8"))
        self.assertEqual(data["mapping"]["segments"], [earlier, later])
        self.assertEqual(draft.mapping["segments"], [later, earlier])
        self.assertEqual([i for i, row in enumerate(data["bookmarks"]) if "page" in row], [1, 2, 4, 5])
        restored = load_draft(self.pdf, path)
        self.assertEqual([(e.printed_page, e.pdf_page) for e in restored.entries], pairs)
        data["mapping"]["segments"].reverse()
        for printed in (1, 4, 5, 8):
            data["bookmarks"] = [{"title": "不连续", "page": printed}]
            path.write_text(json.dumps(data), encoding="utf-8")
            with self.subTest(printed=printed), self.assertRaisesRegex(BookmarkError, "不在任何分段"):
                inspect_pdf(self.pdf, path)
        self.assertEqual(hashlib.sha256(self.pdf.read_bytes()).hexdigest(), self.digest)

    def test_invalid_segment_mapping_is_rejected_without_partial_mutation(self):
        draft = self.confirm(self.draft())
        with self.assertRaisesRegex(BookmarkError, "重叠"):
            apply_mapping(draft, {"segments": [
                {"printed_start": 1, "printed_end": 2, "pdf_start": 3},
                {"printed_start": 2, "printed_end": 3, "pdf_start": 5},
            ]})
        self.assertEqual(draft.mapping, {"offset": 2})
        self.assertTrue(all(entry.confirmed for entry in draft.entries))

    def test_bad_mapping_types_unknown_keys_and_bounds(self):
        for mapping in ({"offset": True}, {"offset": 2, "extra": 1}, {"offset": 0, 1: 2}, {"segments": []},
                        {"segments": [{"printed_start": 1, "printed_end": 3, "pdf_start": 7}]}):
            with self.subTest(mapping=mapping), self.assertRaises(BookmarkError):
                apply_mapping(self.draft(), mapping)

    def test_out_of_bounds_offset_target_remains_unresolved(self):
        draft = self.draft()
        apply_mapping(draft, {"offset": -1})
        self.assertIsNone(draft.entries[0].pdf_page)
        self.assertEqual(draft.entries[1].pdf_page, 1)

    def test_export_rejects_jumping_levels_and_bad_target(self):
        draft = self.confirm(self.draft())
        draft.entries[1].level = 3
        with self.assertRaisesRegex(BookmarkError, "跳级"):
            to_toc(draft)
        draft.entries[1].level = 2
        draft.entries[1].pdf_page = 0
        with self.assertRaises(BookmarkError):
            to_toc(draft)

    def test_save_roundtrip_is_compatible_and_preserves_pdf_hash(self):
        target = self.folder / "中文书籍.toc.json"
        saved = save_toc(self.confirm(self.draft()), target)
        plan = inspect_pdf(self.pdf, saved)
        self.assertEqual(plan.rows, [[1, "第一章", 3], [2, "§1.1 基础", 4]])
        imported = load_draft(self.pdf, saved)
        self.assertTrue(all(entry.confirmed for entry in imported.entries))
        self.assertEqual(imported.entries[1].printed_page, 2)
        self.assertEqual(hashlib.sha256(self.pdf.read_bytes()).hexdigest(), self.digest)
        self.assertEqual(list(self.folder.glob(".toc-*")), [])

    def test_save_rejects_pdf_cache_and_same_file_hardlink(self):
        draft = self.confirm(self.draft())
        for target in (self.pdf, self.folder / "jasminum-outline.json", self.folder / "new.txt"):
            with self.subTest(target=target), self.assertRaises(BookmarkError):
                save_toc(draft, target)
        link = self.folder / "same.json"
        import os
        os.link(self.pdf, link)
        with self.assertRaisesRegex(BookmarkError, "同一文件"):
            save_toc(draft, link)
        self.assertEqual(hashlib.sha256(self.pdf.read_bytes()).hexdigest(), self.digest)

    def test_validation_failure_preserves_existing_json_and_cleans_temp(self):
        target = self.folder / "existing.json"
        target.write_text("ORIGINAL", encoding="utf-8")
        with patch.object(generation, "inspect_pdf", side_effect=BookmarkError("模拟验证失败")):
            with self.assertRaisesRegex(BookmarkError, "模拟验证失败"):
                save_toc(self.confirm(self.draft()), target)
        self.assertEqual(target.read_text(encoding="utf-8"), "ORIGINAL")
        self.assertEqual(list(self.folder.glob(".toc-*")), [])
        self.assertEqual(hashlib.sha256(self.pdf.read_bytes()).hexdigest(), self.digest)

    def test_save_rejects_pdf_disguised_as_json(self):
        disguised = self.folder / "renamed.json"
        disguised.write_bytes(self.pdf.read_bytes())
        with self.assertRaisesRegex(BookmarkError, "实际包含 PDF"):
            save_toc(self.confirm(self.draft()), disguised)
        self.assertEqual(hashlib.sha256(disguised.read_bytes()).hexdigest(), self.digest)

    def test_cancel_before_ocr_is_read_only(self):
        cancel = threading.Event()
        cancel.set()
        with patch.object(generation, "_engine") as engine:
            with self.assertRaisesRegex(BookmarkError, "取消"):
                generate_toc(self.pdf, cancel=cancel)
            engine.assert_not_called()
        self.assertEqual(hashlib.sha256(self.pdf.read_bytes()).hexdigest(), self.digest)

    def test_box_join_handles_separate_page_and_roman_front_page(self):
        lines = generation._group_boxes([
            (15, 10, 200, 30, "Chapter 1 Alpha ......", 0.98),
            (265, 13, 280, 31, "1", 1.0),
            (15, 45, 130, 64, "Preface", 0.99),
            (265, 46, 280, 64, "iv", 1.0),
        ])
        parsed = generation._parse(lines)
        self.assertEqual(parsed[0][:2], ("Chapter 1 Alpha", 1))
        self.assertEqual(parsed[1][:2], ("Preface", None))

    def test_text_pdf_automatic_fixed_mapping_and_no_ocr(self):
        target = self.folder / "text.pdf"
        with pymupdf.open() as document:
            page = document.new_page(width=300, height=400)
            page.insert_text((20, 35), "Contents")
            for y, line in enumerate(("Chapter 1 Alpha ........ 1", "1.1 Beta ........ 2", "Chapter 2 Gamma ........ 3", "2.1 Delta ........ 4")):
                page.insert_text((20, 75 + y * 25), line)
            for index, heading in enumerate(("Chapter 1 Alpha", "1.1 Beta", "Chapter 2 Gamma", "2.1 Delta"), 1):
                page = document.new_page(width=300, height=400)
                page.insert_text((20, 55), heading)
                page.insert_text((20, 100), "This is body text with enough extractable words.")
                page.insert_text((150, 385), str(index))
            document.save(target)
        with patch.object(generation, "_engine", side_effect=AssertionError("unexpected OCR")):
            self.assertEqual(generation.suggest_toc_pages(target, "auto", threading.Event()), [1])
            self.assertEqual(generation.suggest_toc_pages(self.pdf, "auto", threading.Event()), [])
            draft = generate_toc(target, toc_start=1)
        self.assertEqual(draft.toc_pages, [1])
        self.assertEqual(draft.mapping, {"offset": 1})
        self.assertEqual([entry.pdf_page for entry in draft.entries], [1, 2, 3, 4, 5])
        self.assertFalse(any(entry.confirmed for entry in draft.entries))

    def test_prefer_existing_requires_confirmation(self):
        path = self.folder / "outline.pdf"
        with pymupdf.open(self.pdf) as document:
            document.set_toc([[1, "Existing outline", 3]])
            document.save(path)
        draft = generate_toc(path, prefer_existing=True)
        self.assertEqual(draft.entries[0].pdf_page, 3)
        self.assertFalse(draft.entries[0].confirmed)

    def test_read_bookmarks_without_ocr_preserves_hierarchy_and_goto_position(self):
        path = self.folder / "with-outline.pdf"
        with pymupdf.open(self.pdf) as document:
            document.set_toc([[1, "Preface", 2], [2, "Details", 4]])
            xref = document.get_outline_xrefs()[1]
            page = document[3]
            document.xref_set_key(xref, "A", f"<</S/GoTo/D[{page.xref} 0 R /XYZ 75 100 null]>>")
            document.save(path)
        before = path.read_bytes()
        with patch.object(generation, "_engine", side_effect=AssertionError("unexpected OCR")):
            self.assertIsNone(generation.load_embedded_draft(self.pdf))
            draft = generation.load_embedded_draft(path)
        self.assertEqual([(e.title, e.level, e.pdf_page, e.confirmed) for e in draft.entries],
                         [("Preface", 1, 2, False), ("Details", 2, 4, False)])
        self.assertEqual(draft.entries[1].target_point, (.25, .75))
        self.assertEqual(path.read_bytes(), before)


if __name__ == "__main__":
    unittest.main()
