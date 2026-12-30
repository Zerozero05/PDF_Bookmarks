"""Persistent multi-book recognition workspace. Workers never write source documents."""
from contextlib import closing
import json
from pathlib import Path
import sqlite3
from time import monotonic

from session_cache import document_path, pdf_identity

LOCAL, VISION, REVIEW = "本地识别", "AI 识别", "AI 复核 JSON"
EMBEDDED_REFERENCE = "pdf-embedded-outline"


def review_json_path(book):
    default = document_path(book["pdf"]).with_suffix(".toc.json")
    path = document_path(book["toc"]) if book.get("toc") else default
    if path.is_file():
        return path
    if path != default:
        raise ValueError("指定的目录 JSON 无法访问，请检查文件位置。")
    return None


def connect(path):
    db = sqlite3.connect(path, timeout=3)
    db.execute('PRAGMA foreign_keys=ON')
    db.row_factory = sqlite3.Row
    return db


def initialize(path):
    path.parent.mkdir(parents=True, exist_ok=True)
    with closing(connect(path)) as db, db:
        db.execute("""CREATE TABLE IF NOT EXISTS books (
            id INTEGER PRIMARY KEY AUTOINCREMENT, pdf TEXT UNIQUE COLLATE NOCASE, mode TEXT, first INTEGER,
            last INTEGER, layout TEXT, toc TEXT, status TEXT, token TEXT, result TEXT)""")
        db.execute("""CREATE TABLE IF NOT EXISTS book_steps (
            book_id INTEGER PRIMARY KEY REFERENCES books(id) ON DELETE CASCADE,
            review TEXT NOT NULL DEFAULT '', writing TEXT NOT NULL DEFAULT '')""")
        db.execute("CREATE TABLE IF NOT EXISTS preferences (name TEXT PRIMARY KEY, value TEXT)")
        from ai_checkpoints import initialize as initialize_pages
        initialize_pages(db)
        _normalize_book_paths(db)


def _normalize_book_paths(db):
    """Reconcile legacy spellings in one transaction without reading large recognition results."""
    marker = "normalized_book_paths_v1"
    if db.execute("SELECT 1 FROM preferences WHERE name=?", (marker,)).fetchone():
        return
    db.execute("BEGIN IMMEDIATE")
    aliases = {}
    for row in db.execute("SELECT id,pdf FROM books ORDER BY id"):
        normalized = document_path(row["pdf"])
        if str(normalized) != row["pdf"]:
            aliases.setdefault(normalized, []).append(row["id"])
    complete = True
    for path, ids in aliases.items():
        existing = db.execute("SELECT id FROM books WHERE pdf=?", (str(path),)).fetchone()
        if existing and existing[0] not in ids:
            ids.append(existing[0])
        if not _merge_book_paths(db, path, ids):
            complete = False
    if complete:
        db.execute("INSERT OR REPLACE INTO preferences VALUES(?, '1')", (marker,))


def _merge_book_paths(db, path, ids):
    if len(ids) == 1:
        db.execute("UPDATE books SET pdf=? WHERE id=?", (str(path), ids[0]))
        return True
    books = [db.execute("""SELECT b.id,b.pdf,b.toc,b.mode,b.first,b.last,b.layout,b.status,b.token,
                  b.result IS NOT NULL AS has_result, s.review, s.writing,
                  (EXISTS(SELECT 1 FROM ai_requests WHERE book_id=b.id) OR
                   EXISTS(SELECT 1 FROM ai_pages WHERE book_id=b.id)) AS has_receipts
                  FROM books b LEFT JOIN book_steps s ON s.book_id=b.id WHERE b.id=?""",
                        (i,)).fetchone() for i in sorted(ids)]
    default_toc = path.with_suffix(".toc.json")
    explicit = {document_path(b["toc"]) for b in books if b["toc"]} - {default_toc}
    results = [b for b in books if b["has_result"]]
    receipts = [b for b in books if b["has_receipts"]]
    configured = [b for b in books if b["first"] or b["last"] or b["mode"] != LOCAL or b["layout"] != "auto"]
    options = {(b["mode"], b["first"], b["last"], b["layout"]) for b in configured}
    if any(b["token"] for b in books) or max(map(len, (explicit, results, receipts, options))) > 1:
        # Both entries have independent work. Keep each ID and its associations accessible.
        if not any(Path(b["pdf"]) == path for b in books):
            db.execute("UPDATE books SET pdf=? WHERE id=?", (str(path), books[0]["id"]))
        return False
    keep = (results or receipts or configured or books)[0]
    target = keep["id"]
    for stage, priority in (("review", ("已校对", "校对中", "待校对")),
                            ("writing", ("已写入", "写入失败", "已跳过", "已预览"))):
        values = [b[stage] for b in books if b[stage]]
        if values:
            value = next((s for s in priority if s in values), values[-1])
            db.execute(f"""INSERT INTO book_steps(book_id,{stage}) VALUES(?,?)
                       ON CONFLICT(book_id) DO UPDATE SET {stage}=excluded.{stage}""", (target, value))
    for b in receipts:
        if b["id"] != target:
            for table in ("ai_requests", "ai_pages"):
                db.execute(f"UPDATE {table} SET book_id=? WHERE book_id=?", (target, b["id"]))
    for b in books:
        if b["id"] != target:
            db.execute("UPDATE preferences SET value=? WHERE name IN ('selection','last_draft') AND value=?",
                       (str(target), str(b["id"])))
            db.execute("DELETE FROM books WHERE id=?", (b["id"],))
    task = (configured or [keep])[0]
    status = keep["status"] if keep["status"] != "待处理" else next(
        (b["status"] for b in reversed(books) if b["status"] != "待处理"), "待处理")
    db.execute("UPDATE books SET pdf=?,toc=?,mode=?,first=?,last=?,layout=?,status=? WHERE id=?",
               (str(path), str(next(iter(explicit), default_toc)), task["mode"], task["first"], task["last"],
                task["layout"], status, target))
    return True


class BookRegistry:
    """One durable book identity per PDF. Task results stay in the original v2.1 table."""

    def __init__(self, path):
        self.path = path
        self._db = None

    @property
    def db(self):
        if self._db is None:
            initialize(self.path)
            self._db = connect(self.path)
        return self._db

    def add(self, pairs, layout, *, current_id=None):
        """An absent JSON is implicit. Only a supplied JSON replaces a book's saved association."""
        ids = []
        with self.db as db:
            for pdf, toc in pairs:
                pdf = document_path(pdf)
                if pdf.suffix.lower() != ".pdf" or not pdf.is_file():
                    continue
                explicit = document_path(toc) if toc else None
                if explicit and (explicit.suffix.lower() != ".json" or not explicit.is_file()):
                    explicit = None
                if current_id is not None and self.id_for(pdf, current_id) == current_id and current_id >= 0:
                    if explicit:
                        db.execute("UPDATE books SET toc=? WHERE id=? AND toc IS NOT ?",
                                   (str(explicit), current_id, str(explicit)))
                    ids.append(current_id)
                    continue
                db.execute("""INSERT INTO books(pdf, mode, layout, toc, status) VALUES(?,?,?,?,?)
                    ON CONFLICT(pdf) DO UPDATE SET toc=excluded.toc
                    WHERE ? AND books.toc IS NOT excluded.toc""",
                    (str(pdf), LOCAL, layout, str(explicit or pdf.with_suffix(".toc.json")), "待处理", bool(explicit)))
                ids.append(db.execute("SELECT id FROM books WHERE pdf=?", (str(pdf),)).fetchone()[0])
        return ids

    def id_for(self, pdf, expected=None):
        path = document_path(pdf)
        if expected is None:
            row = self.db.execute("SELECT id FROM books WHERE pdf=?", (str(path),)).fetchone()
            return row[0] if row else -1
        row = self.db.execute("SELECT pdf FROM books WHERE id=?", (expected,)).fetchone()
        return expected if row and document_path(row[0]) == path else -1

    def recent_draft(self, *, with_position=False):
        if not self.path.is_file():
            return None
        row = self.db.execute("""SELECT b.id, b.pdf, r.value AS position
            FROM preferences p JOIN books b ON b.id=p.value
            LEFT JOIN preferences r ON r.name='last_draft_row'
            WHERE p.name='last_draft'""").fetchone()
        if row is None:
            return None
        book = row["id"], Path(row["pdf"])
        if not with_position:
            return book
        # The hint is optional. Never use it to choose a file or restore a draft.
        owner, _, number = (row["position"] or "").partition("/")
        valid = owner == str(row["id"]) and len(number) <= 8 and number.isdecimal()
        return (*book, int(number) if valid else None)

    def mark(self, pdf, *, review=None, writing=None, book_id=None, remember_draft=False, draft_index=None):
        """Completion events can update an existing row, never recreate a removed book."""
        with self.db as db:
            current = self.id_for(pdf, book_id)
            db.execute("""INSERT INTO book_steps(book_id, review, writing)
                SELECT id, coalesce(?, ''), coalesce(?, '') FROM books WHERE id=?
                ON CONFLICT(book_id) DO UPDATE SET
                    review=coalesce(?, book_steps.review), writing=coalesce(?, book_steps.writing)
                WHERE review IS NOT coalesce(?, review) OR writing IS NOT coalesce(?, writing)""",
                (review, writing, current, review, writing, review, writing))
            if remember_draft and current >= 0:
                position = f"{current}/{draft_index + 1}" if draft_index is not None else ""
                db.executemany("""INSERT INTO preferences(name, value) VALUES(?, ?)
                    ON CONFLICT(name) DO UPDATE SET value=excluded.value WHERE value<>excluded.value""",
                    [("last_draft", str(current)), ("last_draft_row", position)])

    def previewed(self, outcomes):
        with self.db as db:
            db.executemany("""INSERT INTO book_steps(book_id, writing)
                SELECT id, ? FROM books WHERE pdf=? ON CONFLICT(book_id) DO UPDATE SET writing=excluded.writing
                WHERE book_steps.writing NOT IN ('已写入', '写入失败', '已跳过') AND book_steps.writing IS NOT excluded.writing""",
                ((state, str(document_path(pdf))) for state, pdf in outcomes))

    def close(self):
        if self._db is not None:
            self._db.close()
            self._db = None


def recognize(book, credentials, cancel, progress, *, current_draft=None):
    from editor_session import restore_state, snapshot_state
    from toc_generation import Draft, generate_toc, load_draft, load_embedded_draft

    book = dict(book)
    pdf = document_path(book["pdf"])
    identity = pdf_identity(pdf)
    pages = []
    toc_identity = None
    mode = book["mode"]
    partial = False
    if mode == LOCAL:
        draft = generate_toc(pdf, toc_start=book["first"], toc_end=book["last"],
                             prefer_existing=bool(book.get("prefer_existing") and not book["first"]),
                             column_mode=book["layout"], cancel=cancel, progress=progress)
    else:
        import pymupdf
        from ai_checkpoints import draft_identity, open_receipts, signature
        from outline_ai import (OutlineContext, known_source_pages, locate_targets, order_page,
                                page_groups, resolve_levels, selected_pages)
        from source_preview import render_source_crop
        from vision_review import read_region, region_draft

        original = reference = None
        if mode == REVIEW:
            if current_draft is not None:
                original = current_draft
            elif book.get("review_state") is not None:
                original, _, _ = restore_state(book["review_state"])
            else:
                toc = review_json_path(book)
                if toc:
                    book["toc"] = str(toc)
                    reference = toc_identity = pdf_identity(toc)
                    original = load_draft(pdf, toc, trust_imported=False)
                else:
                    original = load_embedded_draft(pdf, cancel=cancel)
                    if original is None:
                        raise ValueError("PDF 没有内嵌书签，请载入校对草稿或选择已有目录 JSON。")
                    reference = EMBEDDED_REFERENCE
        elif mode != VISION:
            raise ValueError("不支持的书籍识别任务。")

        with pymupdf.open(pdf) as doc:
            count = doc.page_count
            if original is not None and (document_path(original.pdf_path) != pdf or original.page_count != count):
                raise ValueError("校对草稿与所选 PDF 的身份或页数不符。")
            numbers = selected_pages(book, original, count)
            known = known_source_pages(original)
            partial = mode == REVIEW and (book.get("partial_review", False) or not known or bool(known.difference(numbers)))
            groups = page_groups(numbers, known, partial)
            context = OutlineContext(original, book.get("numbering"))
            rect = (0, 0, 1, 1)
            parts = []
            rows = []
            reference = reference or draft_identity(original)
            key = signature(book, identity, credentials[:2], numbers, reference)
            legacy = signature(book, identity, credentials[:2], numbers, reference, legacy=True)
            with open_receipts(book, key, numbers, legacy=legacy) as (receipts, done):
                def check_request():
                    if (cancel.is_set() or pdf_identity(pdf) != identity or
                            toc_identity and pdf_identity(book["toc"]) != toc_identity):
                        raise ValueError("任务已停止或源文件已变化。")
                    if receipts:
                        receipts.check_book()
                for n, page in enumerate(numbers, start=1):
                    check_request()
                    if n > 1 and groups[page] != groups[numbers[n - 2]]:
                        context.headings.clear()
                    if n <= done:
                        progress(f"恢复已完成的目录原页 {page}（{n}/{len(numbers)}）")
                        result = receipts.read(page)
                    else:
                        if not credentials[2]:
                            raise ValueError("仍有目录页需要发送，请填写 API Key 后重试。")
                        progress(f"识别目录原页 {page}（{n}/{len(numbers)}）")
                        png = render_source_crop(pdf, page, rect, max_width=1800, max_height=1800, exact=True)
                        check_request()
                        result = read_region(*credentials, png, book["layout"], cancel, context.for_page(page))
                        del png
                    part = region_draft(result, pdf, count, page, rect)
                    order_page(part, book["layout"])
                    if receipts and n > done:
                        receipts.save(page, result)
                    parts.append(part)
                    rows.extend(part.entries)
                    context.advance(part.entries)
            if not rows and original is None:
                raise ValueError("所选页未读到目录，请检查页码范围。")
            run = []
            for i, part in enumerate(parts):
                run.extend(part.entries)
                if i + 1 == len(parts) or groups[numbers[i + 1]] != groups[numbers[i]]:
                    resolve_levels(run, book["layout"], partial=original is not None)
                    run = []
            directory = sorted(known.union(numbers))
            candidates = Draft(pdf, count, rows, directory, None, "AI 目录识别",
                               ["请核对标题、层级和目标页。"], [e.title for e in rows])
            if cancel.is_set():
                raise ValueError("已取消。")
            progress("在本地核对目录条目的正文目标页……")
            locate_targets(candidates, doc, original, cancel)
            draft = candidates if original is None else original
            if original is not None:
                pages = [snapshot_state(part) for part in parts]

    if cancel.is_set():
        raise ValueError("已取消。")
    if pdf_identity(pdf) != identity or toc_identity and toc_identity != pdf_identity(book["toc"]):
        raise ValueError("源文件已变化，请重新识别。")
    return {"identity": identity, "toc_identity": toc_identity, "draft": snapshot_state(draft),
            "pages": pages, "partial_review": partial, "toc": book["toc"] if toc_identity else ""}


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
            result = recognize(dict(book, checkpoint_db=str(path), worker_token=token), credentials, cancel, update)
            if cancel.is_set():
                update("已取消")
            else:
                with db:
                    db.execute("UPDATE books SET status='待校对',result=?,token=NULL WHERE id=? AND token=?",
                               (json.dumps(result, ensure_ascii=False), book["id"], token))
        except Exception as error:
            with db:
                db.execute("UPDATE books SET status=?,token=NULL WHERE id=? AND token=?",
                           ("已取消" if cancel.is_set() else f"失败：{error}", book["id"], token))
