"""Whole-directory recognition, source evidence and explicit comparison with an existing outline."""
from collections import Counter, defaultdict
from bisect import bisect_right
from copy import deepcopy
from difflib import SequenceMatcher
from itertools import chain

from bookmarks_core import BookmarkError
from review_tools import _compare_recognition, _indices, _same_row, diagnose_draft
from toc_generation import (Draft, _CHAPTER, _FRONT, _LEVEL_ROOT, _PART, _ROOT, _body_reader, _locate_chapter_openings,
                            _hierarchy, _level, _normal, _resolve_page_labels, apply_generated_mapping,
                            infer_body_mapping)


def selected_pages(book, original, count):
    pages = book.get("toc_pages")
    first, last = book.get("first"), book.get("last")
    if pages is None and first is None and last is None and original is not None:
        pages = original.toc_pages
    if pages is None:
        if not all(type(v) is int and 1 <= v <= count for v in (first, last)) or last < first:
            raise ValueError("请填写本书实际目录 PDF 页范围。")
        pages = range(first, last + 1)
    if not pages or any(type(p) is not int or not 1 <= p <= count for p in pages):
        raise ValueError("请指定有效的目录 PDF 页。")
    return sorted(set(pages))


def known_source_pages(draft):
    if draft is None:
        return set()
    return {p for p in chain(draft.toc_pages, (entry.source_page for entry in draft.entries))
            if type(p) is int and 1 <= p <= draft.page_count}


def page_groups(pages, known, partial):
    """Keep continuation across a blank leaf, but break across omitted directory evidence."""
    known = sorted(known)
    groups = {}
    run = 0
    previous = 0
    for page in pages:
        if partial and previous and page > previous + 1:
            index = bisect_right(known, previous)
            if not known or index < len(known) and known[index] < page:
                run += 1
        groups[page] = run
        previous = page
    return groups


def review_hints(draft, numbering_style=None):
    """Local signals for reviewing visible source rows. Awaiting confirmation alone is routine."""
    hints = defaultdict(list)
    for issue in diagnose_draft(draft, numbering_style=numbering_style, require_confirmation=False):
        if issue.index is not None:
            hints[issue.index].append(issue.message)
            if issue.code == "number_gap" and issue.related_index is not None:
                previous = draft.entries[issue.related_index]
                if previous.source_page and previous.source_page != draft.entries[issue.index].source_page:
                    hints[issue.related_index].append("下一个同级编号跳号，核对本页末尾是否有清晰可见的遗漏标题。")
    return hints


def review_scopes(draft, selection, numbering_style, *, focus=""):
    """A deliberate selection or filter limits the initial page list, even on a retry."""
    hints = review_hints(draft, numbering_style)
    def source(index):
        page = draft.entries[index].source_page
        return page if type(page) is int and 1 <= page <= draft.page_count else None
    pages = known_source_pages(draft)
    issues = {p for i in hints if (p := source(i)) is not None}
    selected = {p for i in selection if (p := source(i)) is not None}
    unknown = sum(source(i) is None for i in hints)
    scopes = {}
    if pages:
        scopes["全部已知目录页"] = sorted(pages)
    if issues and issues != pages and not (focus and issues == selected):
        scopes["疑点所在页"] = sorted(issues)
    if focus:
        unknown = sum(source(i) is None for i in selection)
        if selected and selected != pages:
            scopes[focus] = sorted(selected)
    elif selected and all(source(i) is not None for i in selection) and selected not in (issues, pages):
        scopes["所选条目所在页"] = sorted(selected)
    return scopes, unknown


class OutlineContext:
    """Limit each request to the page's outline neighborhood and its preceding chapter path."""
    def __init__(self, original, numbering_style=None):
        self.entries = original.entries if original is not None else []
        self.hints = review_hints(original, numbering_style) if original is not None else {}
        self.locations = defaultdict(list)
        self.anchors = defaultdict(list)
        for i, entry in enumerate(self.entries):
            if entry.source_page is not None:
                self.locations[entry.source_page].append(i)
            self.anchors[_normal(entry.title), entry.printed_page].append(i)
        self.cursor = 0
        self.headings = []

    def for_page(self, page):
        located = self.locations.get(page, [])
        start = max(0, (located[0] if located else self.cursor) - 4)
        indices = (list(range(start, located[0])) + located if located else range(start, len(self.entries)))
        rows, size = [], 0
        # Prioritize this page's first rows in very dense catalogs. The offline comparison uses every row.
        for index in indices:
            entry = self.entries[index]
            row = {"title": entry.title, "level": entry.level, "printed_page": entry.printed_page,
                   "pdf_page": entry.pdf_page, "source_page": entry.source_page}
            notes = self.hints.get(index, ())
            if notes:
                row["待核对"] = notes
            size += len(entry.title) + sum(map(len, notes)) + 70
            if size > 18000 and rows:
                break
            rows.append(row)
        return {"目录原页": page, "前页章节": list(self.headings), "原目录参考": rows}

    def advance(self, rows):
        for entry in rows:
            level = entry.level
            if _PART.match(entry.title) or _FRONT.match(entry.title) or _ROOT.match(entry.title):
                level = 1
            elif _CHAPTER.match(entry.title):
                level = 2 if any(_PART.match(e["title"]) for e in self.headings) else 1
            elif _level(entry.title) > 1:
                chapter = next((e for e in reversed(self.headings) if _CHAPTER.match(e["title"])), None)
                level = _level(entry.title) + (chapter["level"] - 1 if chapter else 0)
            while self.headings and self.headings[-1]["level"] >= level:
                self.headings.pop()
            self.headings.append({"level": level, "title": entry.title})
            matches = self.anchors.get((_normal(entry.title), entry.printed_page), ())
            if len(matches) == 1 and matches[0] >= self.cursor:
                self.cursor = matches[0] + 1


def order_page(part, layout):
    """Use row geometry for single columns and for pages with two clearly separated columns."""
    left = [e for e in part.entries if e.source_rect[2] <= .52]
    right = [e for e in part.entries if e.source_rect[0] >= .48]

    def top(entry):
        return entry.source_rect[1], entry.source_rect[0]

    if layout == "single":
        part.entries.sort(key=top)
    elif (left and right and len(left) + len(right) == len(part.entries)
          and max(e.source_rect[2] for e in left) < min(e.source_rect[0] for e in right)
          and (layout == "double" or
               max(min(e.source_rect[1] for e in group) for group in (left, right)) <
               min(max(e.source_rect[3] for e in group) for group in (left, right)))):
        part.entries[:] = sorted(left, key=top) + sorted(right, key=top)
    # Spanning headings or an irregular gutter do not establish a unique alternative order.
    part.source_titles = [e.title for e in part.entries]


def resolve_levels(entries, layout, *, partial=False):
    """Use explicit chapter/section structure across page breaks; preserve visible titles."""
    lines = [(e.title, e.printed_page, 1., "") for e in entries]
    positions = []
    for entry in entries:
        x = entry.source_rect[0]
        right = layout == "double" and x >= .5
        positions.append(((entry.source_page, int(right)), (x - .5 if right else x)))
    previous = 0
    for entry, (level, note) in zip(entries, _hierarchy(lines, positions)):
        intrinsic = _level(entry.title)
        explicit = (_CHAPTER.match(entry.title) or _PART.match(entry.title) or _ROOT.match(entry.title)
                    or _FRONT.match(entry.title) or _LEVEL_ROOT.match(entry.title) or intrinsic > 1)
        if intrinsic > 1 and level < intrinsic:
            entry.level = intrinsic
            note = "目录原图中缺少可定位的上级；请人工核对，未补写章节。"
        elif explicit:
            entry.level = level
        elif not partial and entry.level > previous + 1:
            entry.level = previous + 1
            note = "图中层级缺少可见父项，请核对。"
        else:
            note = ""
        if note:
            entry.note += " " + note
        previous = entry.level


def locate_targets(draft, doc, original, cancel):
    """Take targets from draft mapping, PDF labels or independently sampled local body text/OCR."""
    directory = set(draft.toc_pages)
    if original is not None and original.mapping is not None:
        apply_generated_mapping(draft, original.mapping)
    elif not _resolve_page_labels(draft, doc, anchors=original.entries if original else (), cancel=cancel):
        unresolved = [e for e in draft.entries if e.printed_page is not None and e.pdf_page is None
                      and not _FRONT.match(e.title)]
        if unresolved:
            body = Draft(draft.pdf_path, draft.page_count, deepcopy(unresolved), draft.toc_pages,
                         None, draft.method, [])
            try:
                infer_body_mapping(body, _body_reader(doc, cancel), require_sample=True, doc=doc, cancel=cancel)
            except BookmarkError as error:
                if cancel.is_set():
                    raise
                body.notes.append(f"本地正文页证据未能读取：{error}")
            if all(e.pdf_page is not None or not _FRONT.match(e.title) for e in draft.entries
                   if e.printed_page is not None):
                draft.mapping = body.mapping
            for entry, verified in zip(unresolved, body.entries):
                entry.pdf_page, entry.note = verified.pdf_page, verified.note
            draft.preserve_printed_pages |= body.preserve_printed_pages
            draft.notes.extend(body.notes)
    _locate_chapter_openings(draft, doc, cancel)
    # Model boxes identify the printed row, never a page number to trust blindly.
    from outline_evidence import fill_from_links
    fill_from_links(doc, draft, cancel)
    excluded = False
    for entry in draft.entries:
        if entry.pdf_page in directory:
            entry.pdf_page = None
            entry.target_point = None
            excluded = True
        if entry.pdf_page is None:
            entry.note += " 正文目标缺少独立证据，请定位实际页。"
    if excluded:
        # Exporters may use a map to infer targets again. The remaining per-row evidence is still useful.
        draft.mapping = None


def document_diff(draft, parts, *, protected_indices=(), numbering_style="chapter_section", partial=False):
    """Compare all source pages in reading order. Originals and candidates are never modified."""
    parts = sorted(parts, key=lambda part: part.toc_pages[0] if part.toc_pages else 0)
    if not parts or any(len(part.toc_pages) != 1 or part.pdf_path != draft.pdf_path
                        or part.page_count != draft.page_count for part in parts):
        raise BookmarkError("候选的 PDF 身份、页数或目录原页不符。")
    pages = [part.toc_pages[0] for part in parts]
    if len(set(pages)) != len(pages) or any(type(p) is not int or not 1 <= p <= draft.page_count for p in pages):
        raise BookmarkError("目录原页重复或超出 PDF 范围。")
    rows, raw = [], []
    for page, part in zip(pages, parts):
        if any(e.source_page != page or e.source_rect is None for e in part.entries):
            raise BookmarkError("AI 条目的来源与本次目录原页不符。")
        if part.source_titles is not None and len(part.source_titles) != len(part.entries):
            raise BookmarkError("AI 条目和来源标题数量不符。")
        rows.extend(part.entries)
        raw.extend(part.source_titles if part.source_titles is not None else [e.title for e in part.entries])
    known, titles, printed, targets = (defaultdict(list) for _ in range(4))
    scope = []
    included = set(pages)
    for i, entry in enumerate(draft.entries):
        if entry.source_page is not None and entry.source_page not in included:
            continue
        if i == 0 and entry.title == "目录" and entry.source_page is None and "目录起始 PDF 页。" in entry.note:
            # Local recognition creates this navigation bookmark. It has no printed source row to proofread.
            continue
        # A bookmark with no source row may still match a candidate by title or target.
        # On a partial read, absence from the chosen pages says nothing about that bookmark.
        if not partial or entry.source_page in included:
            scope.append(i)
        if entry.source_rect is not None and entry.source_page is not None:
            known[entry.source_page].append(i)
            continue
        names = {_normal(entry.title)}
        if draft.source_titles and len(draft.source_titles) == len(draft.entries):
            names.add(_normal(draft.source_titles[i]))
        for name in names:
            titles[name].append(i)
        if entry.printed_page is not None:
            printed[entry.printed_page].append(i)
        elif entry.pdf_page is not None:
            targets[entry.pdf_page].append(i)

    options = {}
    for ci, row in enumerate(rows):
        geometric = [i for i in known[row.source_page]
                     if _same_row(draft.entries[i].source_rect, row.source_rect)]
        name = _normal(row.title)
        exact = [i for i in titles.get(name, ()) if draft.entries[i].source_page in (None, row.source_page)]
        if geometric:
            exact_rows = [i for i in geometric if _normal(draft.entries[i].title) == name
                          and row.printed_page is not None and draft.entries[i].printed_page == row.printed_page]
            options[ci] = exact_rows or geometric
        elif exact:
            same_page = [i for i in exact if row.printed_page is not None
                         and draft.entries[i].printed_page == row.printed_page]
            same_target = [i for i in exact if row.pdf_page is not None and draft.entries[i].pdf_page == row.pdf_page]
            options[ci] = same_page or same_target or exact
        else:
            similar = [i for i in printed.get(row.printed_page, ())
                       if draft.entries[i].source_page in (None, row.source_page)
                       and len(name) >= 4 and SequenceMatcher(None, name, _normal(draft.entries[i].title)).ratio() >= .72]
            if not similar and row.pdf_page is not None and len(name) >= 4:
                # Embedded outlines carry PDF destinations but usually no printed-page labels.
                similar = [i for i in targets.get(row.pdf_page, ())
                           if draft.entries[i].source_page in (None, row.source_page)
                           and SequenceMatcher(None, name, _normal(draft.entries[i].title)).ratio() >= .72]
            options[ci] = similar
    counts = Counter(indices[0] for indices in options.values() if len(indices) == 1)
    pairs = [(ci, ids[0]) for ci, ids in options.items() if len(ids) == 1 and counts[ids[0]] == 1]
    # Conflicting evidence cannot establish a new order. Flag both sides of each inversion.
    maximum, minimum = -1, len(draft.entries)
    conflicts = set()
    for ci, index in pairs:
        if index < maximum:
            conflicts.add(ci)
        maximum = max(maximum, index)
    for ci, index in reversed(pairs):
        if index > minimum:
            conflicts.add(ci)
        minimum = min(minimum, index)
    for ci in conflicts:
        options[ci] = None
    for ci, index in pairs:
        if ci in conflicts:
            continue
        row, old = rows[ci], draft.entries[index]
        # Only matched candidates with missing evidence may need a private copy.
        if row.printed_page is None or row.pdf_page is None:
            row = rows[ci] = deepcopy(row)
        if row.printed_page is None:
            row.printed_page = old.printed_page
        if row.pdf_page is None and old.pdf_page is not None:
            if old.pdf_page not in included and (row.printed_page == old.printed_page or old.printed_page is None):
                row.pdf_page = old.pdf_page
                row.note += " 沿用匹配的原条目目标，请核对。"
            else:
                # The printed page changed but nothing supports a replacement PDF destination.
                options[ci] = None
    return _compare_recognition(draft, rows, raw, options, scope,
                                set(_indices(protected_indices, len(draft.entries))),
                                pages[0], None, whole_book=True, numbering_style=numbering_style,
                                groups=page_groups(pages, known_source_pages(draft), True) if partial else None)
