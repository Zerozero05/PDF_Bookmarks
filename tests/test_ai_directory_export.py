"""Offline coverage of the two JSON formats delivered by whole-directory recognition."""
import json
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest

import pymupdf

from bookmarks_core import BookmarkError, inspect_pdf
from document_review_ui import _export_copy, save_candidate
from session_cache import pdf_identity
from toc_generation import Draft, DraftEntry, load_draft, save_toc


class DirectoryJsonTests(unittest.TestCase):
    def setUp(self):
        root = TemporaryDirectory()
        self.addCleanup(root.cleanup)
        self.pdf = Path(root.name) / "示例.pdf"
        with pymupdf.open() as doc:
            doc.new_page()
            doc.new_page()
            doc.save(self.pdf)
        self.signature = pdf_identity(self.pdf)
        self.draft = Draft(self.pdf, 2, [
            DraftEntry(1, "Chapter 1", 1, 2, source_page=1),
            DraftEntry(2, "1.1 First", None, None, source_page=1, source_rect=(.1,.3,.9,.4)),
        ], [1], None, "AI 目录识别", [])
        self.candidate = self.pdf.with_suffix(".ai-draft.json")

    def test_partial_candidate_reopens_with_unmapped_child_and_source(self):
        save_candidate(self.draft, self.signature, self.candidate)
        restored = load_draft(self.pdf, self.candidate)
        self.assertEqual(restored.entries, self.draft.entries)
        self.assertEqual(restored.toc_pages, [1])
        with self.assertRaisesRegex(BookmarkError, "待校对"):
            inspect_pdf(self.pdf, self.candidate)
        with self.assertRaises(BookmarkError):
            _export_copy(restored)

    def test_other_book_or_other_contents_at_destination_are_rejected(self):
        save_candidate(self.draft, self.signature, self.candidate)
        other = self.pdf.with_name("另一册.pdf")
        other.write_bytes(self.pdf.read_bytes())
        with self.assertRaises(BookmarkError):
            load_draft(other, self.candidate)
        self.candidate.write_text("other contents", encoding="utf8")
        with self.assertRaises(BookmarkError):
            save_candidate(self.draft, self.signature, self.candidate)
        self.assertEqual(self.candidate.read_text(encoding="utf8"), "other contents")

    def test_reviewed_export_keeps_source_and_unconfirmed_draft(self):
        self.draft.entries[1].pdf_page = 2
        target = self.pdf.with_suffix(".ai.toc.json")
        original = self.pdf.read_bytes()
        output = _export_copy(self.draft)
        self.assertFalse(any(row.confirmed for row in output.entries))
        with self.assertRaisesRegex(BookmarkError, "尚未确认"):
            _export_copy(self.draft, require_confirmation=True)
        save_toc(output, target, require_confirmation=False)
        rows = inspect_pdf(self.pdf, target).preview
        self.assertEqual([(r["level"],r["title"],r["pdf_page"]) for r in rows],
                         [(1,"Chapter 1",2), (2,"1.1 First",2)])
        self.assertEqual(self.pdf.read_bytes(), original)
        self.assertFalse(any(e.confirmed for e in self.draft.entries))
        # An older formal JSON remains a valid editor input irrespective of its name.
        self.candidate.write_text(json.dumps(json.loads(target.read_text(encoding="utf8"))), encoding="utf8")
        self.assertTrue(load_draft(self.pdf, self.candidate).entries[1].confirmed)
