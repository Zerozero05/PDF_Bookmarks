"""Local, per-book page receipts for explicitly requested directory recognition."""
from contextlib import closing, contextmanager
from hashlib import sha256
import json
import os
from pathlib import Path
import sqlite3


def _digest(data):
    return sha256(json.dumps(data, ensure_ascii=False, sort_keys=True, separators=(",", ":")).encode()).hexdigest()


def draft_identity(draft):
    if draft is None:
        return None
    # Confirmation alone does not change the model input. Low-confidence hints do.
    # Preserve the original receipt key for ordinary unconfirmed rows.
    rows = [(e.title, e.level, e.printed_page, e.pdf_page, False, e.source_page,
             e.source_rect, e.target_point) for e in draft.entries]
    hints = [(i, e.confidence == "低" and not e.confirmed, "未识别到完整上级标题" in e.note)
             for i, e in enumerate(draft.entries)
             if (e.confidence == "低" and not e.confirmed) or "未识别到完整上级标题" in e.note]
    values = [draft.mapping, draft.toc_pages, rows]
    if hints:
        values.append([hints, "OCR" in draft.method.upper()])
    return _digest(values)


def signature(book, document, service, pages, reference, *, legacy=False):
    base, model = service
    endpoint = base.strip().rstrip("/").removesuffix("/chat/completions")
    # Bump the format when changing the page prompt, image, or cross-page context contract.
    values = [document, book["mode"], book["layout"], endpoint, model, pages, reference]
    if legacy or reference is None:
        return _digest([1, *values])
    return _digest([2, book.get("numbering"), *values])


def initialize(db):
    db.execute("""CREATE TABLE IF NOT EXISTS ai_requests (
        book_id INTEGER NOT NULL REFERENCES books(id) ON DELETE CASCADE,
        mode TEXT NOT NULL, signature TEXT NOT NULL, pages_json TEXT NOT NULL,
        PRIMARY KEY(book_id, mode))""")
    db.execute("""CREATE TABLE IF NOT EXISTS ai_pages (
        book_id INTEGER NOT NULL REFERENCES books(id) ON DELETE CASCADE,
        mode TEXT NOT NULL, signature TEXT NOT NULL, page INTEGER NOT NULL, rows_json TEXT NOT NULL,
        PRIMARY KEY(book_id, mode, page))""")


def last_pages(db, book, document, service, reference):
    row = db.execute("SELECT signature,pages_json FROM ai_requests WHERE book_id=? AND mode=?",
                     (book["id"], book["mode"])).fetchone()
    if row is not None:
        pages = json.loads(row[1])
        if isinstance(pages, list) and any(signature(book, document, service, pages, reference, legacy=old) == row[0]
                                           for old in (False, True)):
            return pages
    return []


def _stored_key(db, book, key, legacy):
    if legacy and legacy != key:
        row = db.execute("SELECT signature FROM ai_requests WHERE book_id=? AND mode=?",
                         (book["id"], book["mode"])).fetchone()
        if row and row[0] == legacy:
            return legacy
    return key


def reusable(db, book, key, pages, *, legacy=None):
    key = _stored_key(db, book, key, legacy)
    cursor = db.execute("""SELECT page FROM ai_pages WHERE book_id=? AND mode=? AND signature=?
                           ORDER BY page""", (book["id"], book["mode"], key))
    count = 0
    for page, row in zip(pages, cursor):
        if page != row[0]:
            break
        count += 1
    return count


def receipt_count(db, book, document, service, pages, reference):
    args = book, document, service, pages, reference
    return reusable(db, book, signature(*args), pages, legacy=signature(*args, legacy=True))


@contextmanager
def book_lock(database, book_id):
    # No network wait holds a transaction against the workspace database. The
    # OS releases this lock on process exit, including a forced termination.
    if os.name == "nt":
        import msvcrt
        path = Path(database).with_suffix(".ai-lock")
    else:
        import fcntl
        path = Path(database).with_suffix(f".ai-{book_id}.lock")
    with path.open("a+b") as stream:
        try:
            if os.name == "nt":
                stream.seek(book_id)
                msvcrt.locking(stream.fileno(), msvcrt.LK_NBLCK, 1)
            else:
                fcntl.flock(stream, fcntl.LOCK_EX | fcntl.LOCK_NB)
        except OSError as error:
            raise ValueError("这本书已有 AI 任务正在运行，请等待或取消原任务后再试。") from error
        yield


class PageReceipts:
    def __init__(self, db, book, key):
        self.db = db
        self.book_id = book["id"]
        self.key = (self.book_id, book["mode"], key)
        self.token = book.get("worker_token")

    def check_book(self):
        row = self.db.execute("SELECT token FROM books WHERE id=?", (self.book_id,)).fetchone()
        if row is None or self.token is not None and row[0] != self.token:
            raise ValueError("书籍已移除或任务已取消，请重新选择。")

    def read(self, page):
        row = self.db.execute("SELECT rows_json FROM ai_pages WHERE book_id=? AND mode=? AND signature=? AND page=?",
                              (*self.key, page)).fetchone()
        if row is None:
            raise ValueError("已完成页发生变化，请重新打开发送清单。")
        return json.loads(row[0])

    def save(self, page, rows):
        # Only the validated fields needed to replay region_draft belong on disk.
        data = [{name: row.get(name) for name in ("title", "level", "printed_page", "box")}
                for row in rows]
        with self.db:
            self.db.execute("INSERT OR REPLACE INTO ai_pages VALUES(?,?,?,?,?)",
                            (*self.key, page, json.dumps(data, ensure_ascii=False, separators=(",", ":"))))


@contextmanager
def open_receipts(book, key, pages, *, legacy=None):
    database = book.get("checkpoint_db")
    if not database:
        yield None, 0
        return
    if book.get("request_signature", key) != key:
        raise ValueError("PDF、参考目录或识别设置已变化，请重新核对发送清单。")
    with book_lock(database, book["id"]), closing(sqlite3.connect(database, timeout=3)) as db:
        db.execute("PRAGMA foreign_keys=ON")
        receipts = PageReceipts(db, book, key)
        receipts.check_book()
        stored = _stored_key(db, book, key, legacy)
        done = reusable(db, book, stored, pages)
        restart = book.get("restart_ai", False)
        if not restart and done < book.get("reuse_count", 0):
            raise ValueError("已完成页发生变化，请重新核对发送清单。")
        with db:
            if stored != key and not restart:
                db.execute("UPDATE ai_pages SET signature=? WHERE book_id=? AND mode=? AND signature=?",
                           (key, book["id"], book["mode"], stored))
            db.execute("DELETE FROM ai_pages WHERE book_id=? AND mode=? AND (signature<>? OR ?)",
                       (*receipts.key, restart))
            db.execute("INSERT OR REPLACE INTO ai_requests VALUES(?,?,?,?)", (*receipts.key, json.dumps(pages)))
        yield receipts, 0 if restart else done
