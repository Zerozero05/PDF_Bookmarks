"""Per-book recognition results survive restart and never resurrect removed rows."""
from contextlib import closing
from pathlib import Path
from tempfile import TemporaryDirectory
from threading import Event
import json
import unittest
from unittest.mock import patch

import pymupdf
from book_workspace import BookRegistry, LOCAL, REVIEW, VISION, connect, initialize, recognize, review_json_path, worker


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

    def test_recent_draft_follows_saved_work_not_selection_or_deleted_books(self):
        book_id = self.book["id"]
        with closing(BookRegistry(self.path)) as registry:
            registry.mark(self.pdf, review="待校对", book_id=book_id)
            self.assertIsNone(registry.recent_draft())
            registry.mark(self.pdf, review="校对中", book_id=book_id, remember_draft=True)
        with closing(BookRegistry(self.path)) as registry:
            self.assertEqual(registry.recent_draft(), (book_id, self.pdf))
            with registry.db as db:
                db.execute("DELETE FROM books WHERE id=?", (book_id,))
            registry.add([(self.pdf, None)], "auto")
            registry.mark(self.pdf, review="校对中", book_id=book_id, remember_draft=True)
            self.assertIsNone(registry.recent_draft())

    def test_resume_position_is_optional_and_owned_by_the_same_book(self):
        book_id = self.book["id"]
        with closing(BookRegistry(self.path)) as registry:
            registry.mark(self.pdf, book_id=book_id, remember_draft=True, draft_index=5)
            self.assertEqual(registry.recent_draft(with_position=True), (book_id, self.pdf, 6))
            self.assertEqual(registry.recent_draft(), (book_id, self.pdf))
            for stale in ("", "other/6", f"{book_id}/bad", f"{book_id}/-1"):
                registry.db.execute("UPDATE preferences SET value=? WHERE name='last_draft_row'", (stale,))
                self.assertEqual(registry.recent_draft(with_position=True), (book_id, self.pdf, None))
            registry.db.execute("DELETE FROM preferences WHERE name='last_draft_row'")
            self.assertEqual(registry.recent_draft(with_position=True), (book_id, self.pdf, None))

    def test_batch_embedded_outline_as_local_source_and_ai_reference(self):
        pdf = self.pdf.with_name("已有书签.pdf")
        with pymupdf.open(self.pdf) as document:
            document.set_toc([[1, "Contents chapter", 2]])
            document.save(pdf)
        before = pdf.read_bytes()
        job = dict(pdf=str(pdf), toc=str(pdf.with_suffix(".toc.json")), mode=LOCAL, layout="auto",
                   first=None, last=None, prefer_existing=True)
        local = recognize(job, (), Event(), lambda *_: None)
        book = local["draft"]["draft"]["entries"]
        self.assertEqual([(r["title"], r["pdf_page"]) for r in book], [("Contents chapter", 2)])
        row = {"title":"Contents chapter","level":1,"printed_page":2,"box":[5,50,800,100]}
        with patch("vision_review.read_region", return_value=[row]):
            result = recognize(dict(job, mode=REVIEW, first=1, last=1), ("service", "model", "fixture"),
                               Event(), lambda *_: None)
        self.assertEqual(result["draft"]["draft"]["entries"], book)
        self.assertEqual(len(result["pages"]), 1)
        self.assertEqual(pdf.read_bytes(), before)
        with self.assertRaisesRegex(ValueError, "JSON"):
            review_json_path(dict(job, toc=str(pdf.with_name("missing-custom.json"))))

    def test_registration_reopen_and_late_activity_preserve_existing_jobs(self):
        registry = BookRegistry(self.path)
        custom = self.pdf.with_name("手工 目录.json")
        custom.write_text("{}", encoding="utf-8")
        try:
            first, = registry.add([(self.pdf, custom)], "single")
            registry.mark(self.pdf, review="待校对", book_id=first)
            registry.mark(self.pdf, writing="已写入", book_id=first)
            again, = registry.add([(self.pdf, None)], "auto")
            self.assertEqual(again, first)
            self.assertEqual(registry.add([(self.path.with_name("missing.pdf"), None)], "auto"), [])
        finally:
            registry.close()
        reopened = BookRegistry(self.path)
        try:
            self.assertEqual(tuple(reopened.db.execute("SELECT toc,layout,mode,token FROM books").fetchone()),
                             (str(custom), "double", VISION, "job"))
            reopened.previewed([("已预览", str(self.pdf))])
            self.assertEqual(tuple(reopened.db.execute("SELECT review,writing FROM book_steps").fetchone()),
                             ("待校对", "已写入"))
            with reopened.db as db:
                db.execute("DELETE FROM books WHERE id=?", (first,))
            new_id, = reopened.add([(self.pdf, None)], "single")
            self.assertNotEqual(first, new_id)
            reopened.mark(self.pdf, writing="写入失败", book_id=first)
            self.assertEqual(reopened.db.execute("SELECT count(*) FROM book_steps").fetchone()[0], 0)
        finally:
            reopened.close()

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

    def test_legacy_alias_reuses_book_and_preserves_result_selection_and_steps(self):
        folder = self.pdf.parent / "同名书"
        folder.mkdir()
        other = folder / self.pdf.name
        other.write_bytes(self.pdf.read_bytes())
        alias = folder / ".." / self.pdf.name
        custom = folder / "自选目录.json"
        custom.write_text("{}", encoding="utf-8")
        original_id = self.book["id"]
        with closing(connect(self.path)) as db, db:
            db.execute("DELETE FROM preferences WHERE name='normalized_book_paths_v1'")
            db.execute("UPDATE books SET token=NULL,result='recognition',toc=?", (str(custom),))
            alias_id = db.execute("INSERT INTO books(pdf,mode,layout,status) VALUES(?,?,'auto','待处理')",
                                  (str(alias), "本地识别")).lastrowid
            db.execute("INSERT INTO book_steps(book_id,writing) VALUES(?,'已写入')", (alias_id,))
            db.execute("INSERT INTO preferences VALUES('selection',?)", (str(alias_id),))
        with closing(BookRegistry(self.path)) as registry:
            self.assertEqual(registry.id_for(alias), original_id)
            self.assertEqual(registry.add([(alias, None), (other, None)], "auto")[0], original_id)
            self.assertNotEqual(registry.id_for(other), original_id)
            registry.mark(alias, review="已校对", book_id=original_id)
            registry.previewed([("已预览", alias)])
            info = registry.db.execute("""SELECT pdf,toc,mode,layout,result,review,writing FROM books
                    JOIN book_steps ON book_id=id WHERE id=?""", (original_id,)).fetchone()
            self.assertEqual(tuple(info), (str(self.pdf), str(custom), VISION, "double",
                                           "recognition", "已校对", "已写入"))
            self.assertEqual(registry.db.execute("SELECT value FROM preferences WHERE name='selection'").fetchone()[0],
                             str(original_id))
        with closing(BookRegistry(self.path)) as registry:
            self.assertEqual(registry.db.execute("SELECT count(*) FROM books").fetchone()[0], 2)
            self.assertEqual(registry.id_for(alias), original_id)

    def test_conflicting_legacy_results_remain_separately_addressable(self):
        sub = self.pdf.parent / "别名"
        sub.mkdir()
        alias = sub / ".." / self.pdf.name
        with closing(connect(self.path)) as db, db:
            db.execute("DELETE FROM preferences WHERE name='normalized_book_paths_v1'")
            db.execute("UPDATE books SET token=NULL,result='first'")
            second = db.execute("INSERT INTO books(pdf,mode,layout,status,result) VALUES(?,?,'auto','待校对','second')",
                                (str(alias), VISION)).lastrowid
        with closing(BookRegistry(self.path)) as registry:
            self.assertEqual(registry.add([(alias, None)], "auto", current_id=second), [second])
            registry.mark(self.pdf, review="已校对", book_id=second)
            self.assertEqual([r[0] for r in registry.db.execute("SELECT result FROM books ORDER BY id")],
                             ["first", "second"])
            self.assertEqual(tuple(registry.db.execute("SELECT book_id,review FROM book_steps").fetchone()),
                             (second, "已校对"))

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
        self.assertIsNone(original["source_rect"])
        self.assertIsNotNone(candidate["source_rect"])
        from editor_session import restore_state
        from outline_ai import document_diff
        base = restore_state(result["draft"])[0]
        part = restore_state(result["pages"][0])[0]
        change, = document_diff(base, [part]).records
        self.assertEqual((change.kind, change.existing_indices, change.source_page), ("change", (0,), 1))
        self.assertTrue(change.protected)
        self.assertEqual(read.call_args.args[-1]["原目录参考"][0]["title"], "Chapter tew")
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

    def test_retry_after_failure_replays_context_and_never_resends_a_valid_page(self):
        from ai_checkpoints import reusable, signature
        from session_cache import pdf_identity
        book = dict(self.book, first=1, last=2)
        service = ("https://fixture.example/v1", "test-model", "do-not-store")
        first = {"title": "Chapter 1 First", "level": 1, "box": [5, 80, 950, 120], "extra": "private-provider-field"}
        second = {"title": "1.1. Start", "level": 2, "box": [5, 80, 950, 120]}
        key = signature(book, pdf_identity(self.pdf), service[:2], [1, 2], None)
        with patch("vision_review.read_region", side_effect=[[first], ValueError("fixture disconnect")]) as api:
            worker(self.path, book, "job", service)
        self.assertEqual([c.args[-1]["目录原页"] for c in api.call_args_list], [1, 2])
        with closing(connect(self.path)) as db, db:
            self.assertEqual(reusable(db, book, key, [1, 2]), 1)
            receipt, = db.execute("SELECT rows_json FROM ai_pages").fetchone()
            self.assertNotIn("private-provider-field", receipt)
            self.assertNotIn("do-not-store", receipt)
            self.assertIsNone(db.execute("SELECT result FROM books").fetchone()[0])
            db.execute("UPDATE books SET token='retry'")
        # All process-local objects have been discarded. Only the DB supplies page 1.
        with patch("vision_review.read_region", return_value=[second]) as api:
            worker(self.path, dict(book, request_signature=key, reuse_count=1), "retry", service)
        api.assert_called_once()
        context = api.call_args.args[-1]
        self.assertEqual((context["目录原页"], context["前页章节"]), (2, [{"level": 1, "title": "Chapter 1 First"}]))
        with closing(connect(self.path)) as db, db:
            row = db.execute("SELECT result,status FROM books").fetchone()
            self.assertEqual(row["status"], "待校对")
            entries = json.loads(row["result"])["draft"]["draft"]["entries"]
            self.assertEqual([(r["title"], r["level"]) for r in entries], [("Chapter 1 First", 1), ("1.1. Start", 2)])
            db.execute("DELETE FROM books")
            self.assertEqual(db.execute("SELECT count(*) FROM ai_pages").fetchone()[0], 0)

    def test_legacy_review_receipt_survives_upgrade_only_for_the_same_plan(self):
        from ai_checkpoints import _digest, last_pages, open_receipts, receipt_count, signature
        from session_cache import pdf_identity
        job = dict(self.book, mode=REVIEW, numbering="preserve", checkpoint_db=str(self.path))
        identity, service, pages, reference = pdf_identity(self.pdf), ("https://example.invalid/v1", "vision"), [1, 2], "draft"
        old = _digest([1, identity, REVIEW, job["layout"], *service, pages, reference])
        key = signature(job, identity, service, pages, reference)
        row = {"title": "First", "level": 1, "printed_page": 1, "box": [0, 5, 300, 20]}
        with open_receipts(job, old, pages) as (receipts, _):
            receipts.save(1, [row])
        with closing(connect(self.path)) as db:
            self.assertEqual(last_pages(db, job, identity, service, reference), pages)
            self.assertEqual(receipt_count(db, job, identity, service, pages, reference), 1)
            self.assertEqual(receipt_count(db, job, identity, service, pages, "changed draft"), 0)
        with open_receipts(dict(job, reuse_count=1), key, pages, legacy=old) as (receipts, count):
            self.assertEqual(count, 1)
            self.assertEqual(receipts.read(1), [row])
        with closing(connect(self.path)) as db:
            self.assertEqual(receipt_count(db, dict(job, numbering="section"), identity, service, pages, reference), 0)

    def test_stale_or_concurrent_plan_never_sends_undisclosed_pages(self):
        from ai_checkpoints import open_receipts, signature
        from book_workspace import recognize
        from session_cache import pdf_identity
        service = ("https://fixture.example/v1", "test-model", "secret")
        book = dict(self.book, checkpoint_db=str(self.path))
        key = signature(book, pdf_identity(self.pdf), service[:2], [1], None)
        def run(**kwargs):
            return recognize(dict(book, **kwargs), service, Event(), lambda _: None)
        with patch("vision_review.read_region") as api:
            with self.assertRaisesRegex(ValueError, "已完成页发生变化"):
                run(request_signature=key, reuse_count=1)
            with self.assertRaisesRegex(ValueError, "设置已变化"):
                run(request_signature=key, layout="single")
            with open_receipts(book, key, [1]):
                with self.assertRaisesRegex(ValueError, "正在运行"):
                    run()
            api.assert_not_called()

    def test_batch_with_all_pages_cached_uses_no_key_and_shows_saved_scope(self):
        from collections import deque
        from types import SimpleNamespace
        from unittest.mock import Mock
        from book_workspace_ui import BookWorkspace
        service = ("https://fixture.example/v1", "fixture-model", "secret")
        row = {"title": "Example", "level": 1, "box": [1, 1, 900, 100]}
        with patch("vision_review.read_region", return_value=[row]):
            worker(self.path, self.book, "job", service)
        ui = BookWorkspace.__new__(BookWorkspace)
        ui.registry = BookRegistry(self.path)
        self.addCleanup(ui.registry.close)
        ui.path, ui.window = self.path, None
        ui.profile = SimpleNamespace(base=service[0], model=service[1], open_bookmarks=True,
                                     credentials=Mock(side_effect=AssertionError("unnecessary credential access")))
        ui.running, ui.pending, ui.timer = {}, deque(), 1
        ui.selected = lambda: [dict(self.book)]
        with patch("book_workspace_ui.messagebox.askyesno", return_value=True) as confirm:
            ui.start()
        self.assertIn("仅在本机整理", confirm.call_args.args[1])
        self.assertNotIn("可能产生 API 费用", confirm.call_args.args[1])
        self.assertNotIn("发送所选目录页", confirm.call_args.args[0])
        book, token, credentials = ui.pending.popleft()
        self.assertFalse(credentials[2])
        with patch("vision_review.read_region") as api:
            worker(self.path, book, token, credentials)
            api.assert_not_called()
        self.assertEqual(ui.db.execute("SELECT status FROM books").fetchone()[0], "待校对")

    def test_mixed_batch_does_not_ask_to_send_skipped_ai_jobs(self):
        from collections import deque
        from types import SimpleNamespace
        from unittest.mock import Mock
        from book_workspace_ui import BookWorkspace

        ui = BookWorkspace.__new__(BookWorkspace)
        ui.registry = BookRegistry(self.path)
        self.addCleanup(ui.registry.close)
        ui.path, ui.window = self.path, None
        ui.profile = SimpleNamespace(base="https://fixture.example/v1", model="test", open_bookmarks=True,
                                     credentials=Mock(side_effect=AssertionError("unnecessary credential access")))
        ui.running, ui.pending, ui.timer = {}, deque(), 1
        local = self.pdf.with_name("本地.pdf")
        local.write_bytes(self.pdf.read_bytes())
        local_id, = ui.registry.add([(local, None)], "auto")
        ui.selected = lambda: [dict(self.book, first=3, last=4), dict(self.book, id=local_id, pdf=str(local), mode=LOCAL)]
        with patch("book_workspace_ui.messagebox.askyesno", return_value=True) as confirm:
            ui.start()
        self.assertNotIn("发送所选目录页", confirm.call_args.args[0])
        self.assertNotIn("API 费用", confirm.call_args.args[1])
        self.assertIn("跳过", confirm.call_args.args[1])
        self.assertEqual([(b["id"], key) for b, _, key in ui.pending], [(local_id, ())])
        ui.selected = lambda: [dict(self.book)]
        ui.profile.credentials = lambda: (ui.profile.base, ui.profile.model, "example-key")
        with patch("book_workspace_ui.messagebox.askyesno", return_value=False) as confirm:
            ui.start()
        self.assertEqual(confirm.call_args.args[0], "发送所选目录页")
        self.assertIn("发送第 1 页", confirm.call_args.args[1])
        self.assertIn("可能产生 API 费用", confirm.call_args.args[1])
        self.assertNotIn("example-key", confirm.call_args.args[1])
        self.assertEqual(len(ui.pending), 1)

    def test_completed_cache_explicit_restart_and_changed_review_inputs(self):
        from book_workspace import REVIEW, recognize
        from toc_generation import Draft, DraftEntry
        service = ("https://fixture.example/v1", "test-model", "secret")
        row = {"title": "Example", "level": 1, "box": [1, 1, 900, 100]}
        book = dict(self.book, checkpoint_db=str(self.path), mode=REVIEW)
        draft = Draft(self.pdf, 2, [DraftEntry(1, "First", 1, 2)], [1], None, "local", [])
        def run(current_service=service, **options):
            return recognize(dict(book, **options), current_service, Event(), lambda _: None, current_draft=draft)
        with patch("vision_review.read_region", return_value=[row]) as api:
            first = run()
            self.assertEqual(run(), first)
            self.assertEqual(api.call_count, 1)
            run(restart_ai=True)
            draft.entries[0].title = "Corrected locally"
            run()
            run(current_service=(service[0], "other-model", service[2]))
            self.assertEqual(api.call_count, 4)
