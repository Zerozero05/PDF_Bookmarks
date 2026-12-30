"""Local, read-only evidence for bookmark creation and target review."""
from collections import Counter, defaultdict
from dataclasses import dataclass
import re
import unicodedata

from toc_generation import DraftEntry, _CHAPTER, _FRONT, _LEVEL_ROOT, _ROOT, _cancelled, _hierarchy, _level

_NUMBER = re.compile(r"^(?:chapter\s+\w+|第\s*[零〇一二三四五六七八九十百千\d]+\s*(?:小节|[篇章节部卷])|(?:[A-Z]\.)?\d+(?:\.\d+){0,6}[.)]?(?=\s|[一-鿿]))", re.I)
_MATH = re.compile(r"^(?:theorem|definition|lemma|proposition|corollary|定理|定义|引理|命题|推论)\s*[\d.一二三四五六七八九十]+", re.I)
_IGNORE = re.compile(r"^(?:proof\b|example\b|figure\b|table\s+\d|证明|例题|例\s*\d|图\s*\d|表\s*\d)|[.…·]{3,}\s*\d+$", re.I)


def key(title):
    # Keep number boundaries, signs, primes and variable case in mathematical titles.
    text = unicodedata.normalize("NFC", title).strip()
    text = re.sub(r"^(\d+(?:\.\d+)*)\.(?=\s)", r"\1", text)
    return " ".join(text.split())


@dataclass(frozen=True)
class Heading:
    page: int
    text: str
    size: float
    bold: bool
    rect: tuple

    @property
    def point(self):
        x, y = self.rect[:2]
        return max(0, x - .015), max(0, y - .025)

    @property
    def style(self):
        return (self.size, self.bold)


def lines(page):
    import pymupdf
    # Exclude embedded images even on high resolution scanned pages.
    flags = pymupdf.TEXTFLAGS_DICT & ~pymupdf.TEXT_PRESERVE_IMAGES
    w, h = page.rect.width, page.rect.height
    for block in page.get_text("dict", flags=flags, sort=True)["blocks"]:
        for line in block.get("lines", ()):
            spans = [s for s in line["spans"] if s["text"].strip()]
            if not spans:
                continue
            text = " ".join("".join(s["text"] for s in line["spans"]).split())
            if not text or len(text) > 220:
                continue
            span = max(spans, key=lambda s: len(s["text"].strip()))
            box = pymupdf.Rect(line["bbox"]) * page.rotation_matrix
            rect = tuple(min(1., max(0., v / d)) for v, d in zip(box, (w, h, w, h)))
            yield Heading(page.number + 1, text, round(span["size"] * 2) / 2, bool(span["flags"] & 16), rect)


def linked_targets(doc, entries, cancel=None):
    """Use internal links with a unique geometric match. Never follow an external action."""
    import pymupdf
    pages = defaultdict(list)
    for i, row in enumerate(entries):
        if row.source_page and 1 <= row.source_page <= len(doc) and row.source_rect:
            pages[row.source_page].append((i, row.source_rect))
    for number, rows in pages.items():
        _cancelled(cancel)
        page = doc[number - 1]
        w, h = page.rect.width, page.rect.height
        links = [(link["from"], link["page"] + 1) for link in page.get_links()
                 if link.get("kind") == pymupdf.LINK_GOTO and 0 <= link.get("page", -1) < len(doc)]
        for i, (x, y, right, bottom) in rows:
            rect = pymupdf.Rect(x*w, y*h, right*w, bottom*h)
            targets = {target for box, target in links if target != number and
                       rect.intersects(box) and y*h <= (box.y0+box.y1)/2 <= bottom*h}
            if len(targets) == 1:
                yield i, targets.pop()


def fill_from_links(doc, draft, cancel):
    directory = set(draft.toc_pages)
    for i, number in linked_targets(doc, draft.entries, cancel):
        if number in directory:
            continue
        entry = draft.entries[i]
        if entry.confirmed or entry.target_point or entry.reset_point:
            continue
        if entry.pdf_page is None:
            entry.pdf_page = number
            entry.note = "原目录内部链接，建议抽查跳转。"
            draft.preserve_printed_pages = True
        elif number != entry.pdf_page:
            entry.confidence = "低"
            entry.note += f" 原目录链接指向 PDF 第 {number} 页，请复核。"


def scan(doc, skip, cancel, progress, *, styles=()):
    """One pass over text only. Retain short candidate lines, never rendered pages."""
    candidates, sizes, fingerprints = [], Counter(), {}
    warnings = []
    previous = None
    for page in doc:
        n = page.number + 1
        _cancelled(cancel)
        if n in skip:
            continue
        if n == 1 or n % 20 == 0:
            progress(f"检查正文标题 · {n}/{len(doc)}")
        rows = list(lines(page))
        sizes.update(row.size for row in rows)
        if len(rows) >= 5:
            fingerprint = hash(tuple(row.text for row in rows))
            if fingerprint in fingerprints:
                warnings.append(f"第 {fingerprints[fingerprint]}、{n} 页文字相同，疑似重复。")
            fingerprints[fingerprint] = n
        folios = {int(r.text) for r in rows if r.rect[1] > .89 and re.fullmatch(r"\d{1,5}", r.text)}
        if len(folios) == 1:
            folio = folios.pop()
            if previous and previous[0] == n-1 and folio != previous[1]+1:
                warnings.append(f"第 {n} 页页脚从 {previous[1]} 跳至 {folio}，请检查缺页或重新编号。")
            previous = n, folio
        common = Counter(row.size for row in rows).most_common(1)
        for row in rows:
            if not 2 <= len(row.text) <= 160 or _IGNORE.search(row.text) or not key(row.text):
                continue
            if (row.bold or row.size > common[0][0] or row.style in styles or _NUMBER.match(row.text)
                    or _MATH.match(row.text) or row.rect[1] < .30):
                if len(candidates) >= 60000:
                    from bookmarks_core import BookmarkError
                    raise BookmarkError("正文候选行过多，已停止分析。可指定目录页进行识别。")
                candidates.append(row)
    repeats = Counter(key(r.text) for r in candidates if r.rect[1] < .13 or r.rect[1] > .88)
    body = sizes.most_common(1)[0][0] if sizes else 0
    return [r for r in candidates if not (repeats[key(r.text)] >= 3 and
            (r.rect[1] < .13 or r.rect[1] > .88))], body, warnings


def discover(rows, body, *, math=False, styles=()):
    selected = []
    for r in rows:
        if math:
            if _MATH.match(r.text):
                selected.append(r)
        elif not _MATH.match(r.text) and not re.search(r"[=∑∫]|[。；;]$", r.text):
            if styles:
                if r.style in styles:
                    selected.append(r)
            elif r.size >= body + 1.5 or (r.bold and r.size >= body) or (
                    _NUMBER.match(r.text) and r.size >= body and len(r.text) <= 90):
                selected.append(r)
    ranks = list(styles) or sorted({r.style for r in selected}, reverse=True)
    entries = []
    roles = []
    if not styles and not math:
        roles = _hierarchy([(r.text, None, None, None) for r in selected],
                           [(r.page, r.rect[0]) for r in selected])
    for index, r in enumerate(selected):
        level = 1 if math else ranks.index(r.style) + 1
        if roles:
            if _level(r.text) > 1 or any(p.match(r.text) for p in (_CHAPTER, _ROOT, _FRONT, _LEVEL_ROOT)):
                level = roles[index][0]
            elif _NUMBER.match(r.text):
                level = 1
        level = min(level, 9, entries[-1].level+1 if entries else 1)
        entries.append(DraftEntry(level, r.text, None, r.page, "待确认", "正文样式候选，请抽查标题。",
                                  target_point=r.point))
    return entries


@dataclass(frozen=True)
class Fix:
    index: int
    page: int
    point: tuple | None
    reason: str


def audit(doc, draft, rows, protected=(), cancel=None, warnings=None, *, body=None, anchors=None):
    by_title = defaultdict(list)
    for row in rows:
        by_title[key(row.text)].append(row)
    directory = set(draft.toc_pages)
    links = {i: page for i, page in linked_targets(doc, draft.entries, cancel) if page not in directory}
    groups = []
    for i, entry in enumerate(draft.entries):
        _cancelled(cancel)
        locked = entry.confirmed or entry.reset_point or i in protected
        if entry.title == "目录" or (locked and anchors is None):
            continue
        title = key(entry.title)
        short = len(title) < 4
        chinese = re.fullmatch(r"[一-鿿\d]{2,3}", title) and re.search("[一-鿿]", title)
        matches = by_title.get(title, ()) if not short or chinese else ()
        heading = matches[0] if len(matches) == 1 else None
        link = links.get(i)
        if heading and link and link != heading.page:
            if warnings is not None and not locked:
                warnings.append(f"《{entry.title}》正文在第 {heading.page} 页，内部链接到第 {link} 页，保留原值。")
            continue
        if heading and short:
            # Short words are common in the body. Require independent layout or link evidence.
            prominent = heading.bold or (body and heading.size >= body + 1.5)
            if not (link == heading.page or (prominent and heading.rect[1] < .45)):
                heading = None
        number = heading.page if heading else link
        if not number or not 1 <= number <= draft.page_count or number in directory:
            if warnings is not None and not locked and len(matches) > 1 and entry.pdf_page not in {r.page for r in matches}:
                warnings.append(f"《{entry.title}》有多处同名标题，需手动定位。")
            continue
        point = heading.point if heading else None
        why = "正文标题" if heading else "原目录链接"
        if anchors is not None and number == entry.pdf_page:
            anchors[i] = why
        if locked or (number == entry.pdf_page and (entry.target_point or not point)):
            continue
        delta = number - entry.pdf_page if entry.pdf_page else None
        fix = Fix(i, number, point, why)
        if (delta and groups and groups[-1][0] == delta and groups[-1][1][-1].index == i-1
                and _same_page_run(draft.entries[i-1], entry)):
            groups[-1][1].append(fix)
        else:
            groups.append((delta, [fix]))
    return groups


def _same_page_run(left, right):
    a, b = left.printed_page, right.printed_page
    return (a is None and b is None) or (a and b and b >= a and
            left.pdf_page - a == right.pdf_page - b)


def audit_detail(draft, fixes, anchors):
    """Show the observed boundary, never extrapolate to pages between two headings."""
    entries = draft.entries
    first = fixes[0]
    start = first.index
    row = entries[start]
    lines = []
    if row.pdf_page != first.page:
        before = []
        for index in range(start - 1, max(-1, start - 3), -1):
            prev, following = entries[index:index+2]
            if (index not in anchors or not prev.printed_page or not following.printed_page
                    or prev.printed_page >= following.printed_page
                    or prev.pdf_page >= (first.page if index + 1 == start else following.pdf_page)):
                break
            before.append(f"印刷 {prev.printed_page} → PDF {prev.pdf_page}（偏移 {prev.pdf_page-prev.printed_page:+d}）")
        if row.printed_page:
            old = before[0] if before else "前项无连续依据"
            lines.append(f"{old}　｜　候选 印刷 {row.printed_page} → PDF {first.page}（偏移 {first.page-row.printed_page:+d}）")
            if len(before) > 1:
                lines.append(f"再前一项　{before[1]}")
        else:
            lines.append("无可比数字印刷页，仅核对 PDF 目标。")
    for fix in fixes:
        entry = entries[fix.index]
        printed = f"印刷 {entry.printed_page} · " if entry.printed_page else ""
        lines.append(f"第 {fix.index+1} 项　{printed}PDF {entry.pdf_page or '—'} → {fix.page} · {fix.reason}　{entry.title}")
    return "\n".join(lines)
