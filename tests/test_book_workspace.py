"""Per-book recognition results survive restart and never resurrect removed rows."""
from contextlib import closing
from pathlib import Path
from tempfile import TemporaryDirectory
from threading import Event
import json
import unittest
from unittest.mock import patch

import pymupdf
from book_workspace import VISION, connect, initialize, worker


class BookWorkspaceTests(unittest.TestCase):
    def setUp(self):
        folder = TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.path = Path(folder.name) / "books.sqlite3"
        self.pdf = self.path.with_suffix(".pdf")
        with pymupdf.open() as doc:
            doc.new_page()
            doc.new_page()
            doc.set_page_labels([{"startpage": 0, "prefix": "", "style": "D", "firstpagenum": 1}])
            doc.save(self.pdf)
        initialize(self.path)
        with closing(connect(self.path)) as db, db:
            db.execute("INSERT INTO books(pdf,mode,first,last,layout,status,token) VALUES(?,?,?,?,?,?,?)",
                       (str(self.pdf), VISION, 1, 1, "double", "排队中", "job"))
            self.book = dict(db.execute("SELECT * FROM books").fetchone())

    @patch("vision_review.read_region")
    def test_images_to_reviewable_persisted_book(self, read):
        read.return_value = [{"title":"Chapter one","level":1,"printed_page":2,"box":[5,50,800,100]}]
        original = self.pdf.read_bytes()
        worker(self.path, self.book, "job", ("service","model","test-key"), Event())
        initialize(self.path)
        with closing(connect(self.path)) as db:
            row = db.execute("SELECT status,result,layout FROM books").fetchone()
        self.assertEqual(row["status"], "待校对")
        self.assertEqual(row["layout"], "double")
        item, = json.loads(row["result"])["draft"]["draft"]["entries"]
        self.assertEqual((item["source_page"],item["pdf_page"],item["confirmed"]), (1,2,False))
        self.assertEqual(self.pdf.read_bytes(), original)
        self.assertNotIn("test-key", row["result"])

    @patch("vision_review.read_region")
    def test_late_completion_after_clear_is_ignored(self, read):
        def clear(*args):
            with closing(connect(self.path)) as db, db:
                db.execute("DELETE FROM books")
                db.execute("INSERT INTO books(pdf,status) VALUES(?,?)", (str(self.pdf),"待处理"))
            return [{"title":"A","level":1,"printed_page":None,"box":[0,0,100,100]}]
        read.side_effect = clear
        worker(self.path, self.book, "job", ("service","model","test-key"), Event())
        with closing(connect(self.path)) as db:
            row, = db.execute("SELECT id,status,result FROM books").fetchall()
        self.assertNotEqual(row["id"], self.book["id"])
        self.assertEqual((row["status"],row["result"]), ("待处理",None))

    @patch("vision_review.read_region")
    def test_review_keeps_original_json_and_compares_against_source(self, read):
        from book_workspace import REVIEW
        toc = self.pdf.with_suffix(".toc.json")
        data = {"version": 1, "mapping": {"offset": 0},
                "bookmarks": [{"title": "Chapter tew", "page": 2}]}
        toc.write_text(json.dumps(data), encoding="utf-8")
        before = toc.read_bytes()
        read.return_value = [{"title": "Chapter two", "level": 1, "printed_page": 2,
                              "box": [10, 50, 800, 100]}]
        worker(self.path, dict(self.book, mode=REVIEW, toc=str(toc)), "job",
               ("service", "model", "test-key"), Event())
        with closing(connect(self.path)) as db:
            row = db.execute("SELECT status,result FROM books").fetchone()
        self.assertEqual(row["status"], "待校对")
        result = json.loads(row["result"])
        original, = result["draft"]["draft"]["entries"]
        candidate, = result["pages"][0]["draft"]["entries"]
        self.assertEqual(original["title"], "Chapter tew")
        self.assertEqual(candidate["title"], "Chapter two")
        self.assertEqual(original["source_rect"], candidate["source_rect"])
        self.assertEqual(toc.read_bytes(), before)

    def test_cancelled_queue_item_never_calls_api(self):
        with closing(connect(self.path)) as db, db:
            db.execute("UPDATE books SET token=NULL,status='已取消'")
        with patch("vision_review.read_region") as read:
            worker(self.path, self.book, "job", ("service", "model", "test-key"))
        read.assert_not_called()
        with closing(connect(self.path)) as db:
            row = db.execute("SELECT status,result FROM books").fetchone()
        self.assertEqual(tuple(row), ("已取消", None))
