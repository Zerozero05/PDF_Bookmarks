"""Persistent multi-book recognition workspace. Workers never write source documents."""
from collections import defaultdict
from contextlib import closing
import json
from pathlib import Path
import sqlite3
from time import monotonic

from editor_session import snapshot_state
from session_cache import pdf_identity
from toc_generation import Draft, generate_toc, load_draft

LOCAL, VISION, REVIEW = "本地识别", "AI 识别", "AI 复核 JSON"


def connect(path):
    db = sqlite3.connect(path, timeout=3)
    db.row_factory = sqlite3.Row
    return db


def initialize(path):
    path.parent.mkdir(parents=True, exist_ok=True)
    with closing(connect(path)) as db, db:
        db.execute("""CREATE TABLE IF NOT EXISTS books (
            id INTEGER PRIMARY KEY AUTOINCREMENT, pdf TEXT UNIQUE COLLATE NOCASE, mode TEXT, first INTEGER,
            last INTEGER, layout TEXT, toc TEXT, status TEXT, token TEXT, result TEXT)""")
        db.execute("CREATE TABLE IF NOT EXISTS preferences (name TEXT PRIMARY KEY, value TEXT)")


def attach_sources(original, rows):
    """Match only unique evidence on both sides. Remaining rows need manual comparison."""
    for key in (lambda e: (e.title.strip(), e.printed_page), lambda e: e.printed_page):
        left, right = defaultdict(list), defaultdict(list)
        for entry in original:
            left[key(entry)].append(entry)
        for entry in rows:
            right[key(entry)].append(entry)
        for value, items in left.items():
            matches = right.get(value, [])
            if value is None or len(items) != 1 or len(matches) != 1:
                continue
            entry, source = items[0], matches[0]
            if entry.source_page is None:
                entry.source_page, entry.source_rect = source.source_page, source.source_rect


def recognize(book, credentials, cancel, progress):
    pdf = Path(book["pdf"])
    identity = pdf_identity(pdf)
    pages = []
    toc_identity = None
    if book["mode"] == LOCAL:
        draft = generate_toc(pdf, toc_start=book["first"], toc_end=book["last"],
                             column_mode=book["layout"], cancel=cancel, progress=progress)
    else:
        import pymupdf
        from source_preview import render_source_crop
        from vision_review import read_region, region_draft
        first, last = book["first"], book["last"]
        with pymupdf.open(pdf) as doc:
            count = doc.page_count
            if not first or not last or not 1 <= first <= last <= count:
                raise ValueError("请在任务设置中填写本书实际目录 PDF 页范围。")
            labels = bool(doc.get_page_labels())
        if book["mode"] == REVIEW:
            toc_identity = pdf_identity(book["toc"])
            original = load_draft(pdf, book["toc"])
        rows = []
        for page in range(first, last + 1):
            if cancel.is_set() or pdf_identity(pdf) != identity:
                raise ValueError("任务已停止或 PDF 已变化。")
            progress(f"识别目录页 {page} / {last}")
            rect = (0, 0, 1, 1)
            png = render_source_crop(pdf, page, rect, max_width=1800, max_height=1800, exact=True)
            result = read_region(*credentials, png, book["layout"], cancel)
            part = region_draft(result, pdf, count, page, rect)
            rows.extend(part.entries)
            if book["mode"] == REVIEW:
                pages.append(snapshot_state(part))
        if not rows:
            raise ValueError("所选页未读到目录，请检查页码范围。")
        if book["mode"] == REVIEW:
            draft = original
            attach_sources(draft.entries, rows)
            draft.toc_pages = list(range(first, last + 1))
        else:
            draft = Draft(pdf, count, rows, list(range(first, last + 1)), None,
                          "AI 目录识别", ["请核对标题、层级和目标页。"], [e.title for e in rows])
            if labels:
                with pymupdf.open(pdf) as doc:
                    for entry in rows:
                        if entry.printed_page:
                            found = doc.get_page_numbers(str(entry.printed_page))
                            if len(found) == 1:
                                entry.pdf_page = found[0] + 1
    if pdf_identity(pdf) != identity or toc_identity and toc_identity != pdf_identity(book["toc"]):
        raise ValueError("源文件已变化，请重新识别。")
    return {"identity": identity, "toc_identity": toc_identity, "draft": snapshot_state(draft),
            "pages": pages, "toc": book["toc"] if toc_identity else ""}


class JobCancellation:
    """Check the persistent job token without passing OS handles between processes."""

    def __init__(self, db, book_id, token):
        self.db, self.book_id, self.token = db, book_id, token
        self.next_check = 0
        self.stopped = False

    def is_set(self):
        now = monotonic()
        if not self.stopped and now >= self.next_check:
            row = self.db.execute("SELECT token FROM books WHERE id=?", (self.book_id,)).fetchone()
            self.stopped = row is None or row[0] != self.token
            self.next_check = now + 0.1
        return self.stopped


def worker(path, book, token, credentials, cancel=None):
    with closing(connect(path)) as db:
        if cancel is None:
            cancel = JobCancellation(db, book["id"], token)
        def update(status):
            with db:
                db.execute("UPDATE books SET status=? WHERE id=? AND token=?", (status, book["id"], token))
        try:
            result = recognize(book, credentials, cancel, update)
            if cancel.is_set():
                update("已取消")
            else:
                with db:
                    db.execute("UPDATE books SET status='待校对',result=? WHERE id=? AND token=?",
                               (json.dumps(result, ensure_ascii=False), book["id"], token))
        except Exception as error:
            update("已取消" if cancel.is_set() else f"失败：{error}")
