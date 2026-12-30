"""Read-only draft review, explicit title edits and local recognition proposals.

These helpers never write a PDF/JSON or modify the supplied draft.  A proposal
is editor-only state, not a change to the published directory JSON schema.
"""

from __future__ import annotations

from bisect import bisect_left
from copy import deepcopy
from dataclasses import dataclass, replace
import math
import re

from bookmarks_core import BookmarkError, normalized_mapping, page_mapper
from bookmark_destinations import label_rules, target_point
from toc_generation import (Draft, DraftEntry, _CHAPTER, _FRONT, _LEVEL_ROOT, _PART,
                            _ROOT, _heading_number, _level,
                            _spaced_generated_title, apply_mapping, mapping_rows, section_titles)


class StaleRecognition(BookmarkError):
    """The local draft changed after the comparison was rendered."""


@dataclass(frozen=True)
class ReviewIssue:
    index: int | None
    severity: str
    category: str
    code: str
    message: str
    related_index: int | None = None


@dataclass(frozen=True)
class MappingSample:
    index: int
    title: str
    before: int | None
    after: int | None
    was_confirmed: bool
    printed: int


@dataclass(frozen=True)
class MappingPreview:
    changed: int
    needs_review: int
    uncovered: int
    out_of_range: int
    samples: tuple[MappingSample, ...]
    protected: tuple[MappingSample, ...] = ()


@dataclass(frozen=True)
class TitleChange:
    index: int
    before: str
    after: str


@dataclass(frozen=True)
class RecognitionRecord:
    id: str
    kind: str
    existing_indices: tuple[int, ...]
    candidate_index: int | None
    before: DraftEntry | None
    after: DraftEntry | None
    protected: bool
    source_page: int | None
    source_rect: tuple[float, float, float, float] | None
    insert_before: int | None = None
    message: str = ""
    parent_id: str | None = None
    source_title: str | None = None


@dataclass(frozen=True)
class RecognitionDiff:
    records: tuple[RecognitionRecord, ...]
    source_page: int
    source_rect: tuple[float, float, float, float] | None
    base_entries: tuple[DraftEntry, ...]
    pdf_path: object
    page_count: int
    mapping: dict | None
    base_source_titles: tuple[str, ...] | None = None

    def matches_draft(self, draft):
        return (draft is not None and draft.pdf_path == self.pdf_path and draft.page_count == self.page_count
                and draft.mapping == self.mapping and tuple(draft.entries) == self.base_entries
                and (tuple(draft.source_titles) if draft.source_titles is not None else None) == self.base_source_titles)

    def has_line(self, record):
        """A whole crop, or a whole page returned as a box, cannot localise a line."""
        box = record.source_rect
        return bool(_positive(record.source_page) and record.source_page <= self.page_count and box
                    and box != self.source_rect and box[3] - box[1] <= .16)

    def evidence(self, record, ai):
        # State what is observable. A matching page number need not be independent evidence.
        old, new = record.before, record.after
        entry = new or old
        source = f"第 {record.source_page} 页行框" if self.has_line(record) else "未定位原行"
        title = "草稿标题" if not new else "AI 标题建议" if ai else "本地识别标题"
        if old and new and old.title == new.title:
            title = "标题未变"
        page = entry.pdf_page
        if not _positive(page) or page > self.page_count:
            basis = "PDF 页待定位"
        elif not new:
            basis = f"草稿 PDF 第 {page} 页"
        elif self.mapping and _positive(entry.printed_page) and page_mapper(self.mapping)(entry.printed_page) == page:
            basis = f"符合映射 {entry.printed_page} → {page}"
        elif old and old.pdf_page == page:
            basis = f"PDF 第 {page} 页与草稿一致"
        else:
            basis = f"候选 PDF 第 {page} 页待核"
        return f"{title} · {source}　{basis}"


def _positive(value):
    return type(value) is int and value > 0


def hierarchy_issues(entries):
    """Return all structural save blockers, using the serializer's level rule."""
    issues, previous = [], 0
    for index, entry in enumerate(entries):
        if not _positive(entry.level):
            issues.append(ReviewIssue(index, "error", "hierarchy", "invalid_level", "层级必须是正整数。"))
            previous = 0
        else:
            if entry.level > previous + 1:
                issues.append(ReviewIssue(index, "error", "hierarchy", "level_jump",
                    "层级跳级：首项须为 1，后续最多增加一级。"))
            previous = entry.level
    return issues


def outline_parents(levels):
    """Nearest shallower row in the complete preorder, including collapsed branches."""
    parents, stack = [], []
    for index, level in enumerate(levels):
        while stack and levels[stack[-1]] >= level:
            stack.pop()
        parents.append(stack[-1] if stack else None)
        stack.append(index)
    return parents


def level_preview(entries, indices, anchor, levels, fits):
    """Describe the proposed hierarchy, including unselected rows that gain a new parent."""
    before = outline_parents([entry.level for entry in entries])
    after = outline_parents(levels)
    chosen = set(indices)
    moved = [i for i, (a, b) in enumerate(zip(before, after)) if a != b and i not in chosen]

    def label(index, size):
        if index is None:
            return "顶层"
        item = f"第 {index+1} 项"
        if not size:
            return item
        title = " ".join(entries[index].title.split())
        return f"{item}「{title[:size]}{'…' if len(title) > size else ''}」"

    # Fit complete relationships before spending space on individual titles.
    start = f"选 {len(chosen)} 项 · 第 {anchor+1} 项 " if len(chosen) > 1 else ""
    for size in (16, 9, 5, 0):
        text = start + f"{levels[anchor]} 级 · 上级 {label(after[anchor], size)}"
        if moved:
            parent = after[moved[0]]
            text += f" · 未选{label(moved[0], size)}"
            text += "也转到此上级" if parent == after[anchor] else "改属" + label(parent, 0)
            if len(moved) > 1:
                text += f"（另 {len(moved)-1} 项受影响）"
        if fits(text):
            break
    return text


@dataclass
class ChapterIssues:
    root: int
    matched: int = 0
    total: int = 0
    errors: int = 0
    first: int | None = None


def issue_chapters(entries, scope, issues, errors):
    """Group by top-level position, not title. Each in-scope problem row counts once."""
    chapters = []
    for index, entry in enumerate(entries):
        if index == 0 or entry.level == 1:
            root = index
        if index not in scope:
            continue
        if not chapters or chapters[-1].root != root:
            chapters.append(ChapterIssues(root))
        row = chapters[-1]
        row.matched += 1
        if index in issues:
            row.total += 1
            row.errors += index in errors
            if row.first is None:
                row.first = index
    return sorted(chapters, key=lambda row: (-row.total, -row.errors))


def _parents(entries, groups=None):
    stack, parents = [], []
    for index, entry in enumerate(entries):
        if groups and index and groups[entry.source_page] != groups[entries[index - 1].source_page]:
            stack.clear()
        if not _positive(entry.level):
            parents.append(None)
            stack.clear()
            continue
        while stack and entries[stack[-1]].level >= entry.level:
            stack.pop()
        parents.append(stack[-1] if stack and entries[stack[-1]].level == entry.level - 1 else None)
        stack.append(index)
    return parents


_SECTION_NUMBER = re.compile(r"^\s*(?:§\s*)?(\d+(?:\s*[.．]\s*\d+)*)(?:\s+|[.．](?!\s*\d)\s*)(\S.*)$")
_SPECIAL_ROOT = re.compile(r"^(?:目录|前言|序言|序|致谢|附录|索引|参考文献|符号表|习题解答|"
                           r"contents\b|preface\b|foreword\b|appendix\b|index\b|references\b)", re.I)


def diagnose_draft(draft, *, numbering_style=None, require_confirmation=True):
    """List blockers separately from conservative, non-correcting warnings.

    Number gaps are compared only between siblings with the same number prefix.
    Each chapter starts a new sequence; special front/back matter is excluded
    from numbering/page-order hints.  No missing title or number is invented.
    """
    if numbering_style not in (None, "chapter_section", "section", "preserve"):
        raise BookmarkError("请选择章.节编号、节编号或保持识别编号。")
    issues = hierarchy_issues(draft.entries)
    if not draft.entries:
        issues.append(ReviewIssue(None, "error", "hierarchy", "empty_directory", "目录为空，请先识别或添加条目。"))
    # Reuse validation rather than maintaining a second segment-map contract.
    if draft.mapping is not None:
        try:
            normalized_mapping(draft.mapping, draft.page_count)
        except BookmarkError as error:
            issues.append(ReviewIssue(None, "error", "page", "invalid_mapping", str(error)))
    if draft.page_labels is not None:
        try:
            label_rules(draft.page_labels, draft.page_count)
        except ValueError as error:
            issues.append(ReviewIssue(None, "error", "page", "invalid_labels", str(error)))
    parents = _parents(draft.entries)
    chapter_numbers = []
    for entry in draft.entries:
        title = entry.title.strip() if isinstance(entry.title, str) else ""
        heading = _CHAPTER.match(title)
        number = None
        if heading and not _PART.match(title):
            number = _heading_number(re.sub(r"^chapter\s+|^第\s*|\s*章$", "", heading[0], flags=re.I).strip())
        chapter_numbers.append(number)
    has_chapters = any(n is not None for n in chapter_numbers)
    missing_chapters = set()
    duplicate, sequence = {}, {}
    root, previous_page = None, None
    special = False
    for index, entry in enumerate(draft.entries):
        title_valid = isinstance(entry.title, str) and bool(entry.title.strip()) and "\x00" not in entry.title
        if not title_valid:
            issues.append(ReviewIssue(index, "error", "title", "invalid_title", "标题不能为空或包含空字符。"))
        if entry.pdf_page is None:
            issues.append(ReviewIssue(index, "error", "page", "unknown_target", "目标 PDF 页未知，请校正。"))
        elif not _positive(entry.pdf_page):
            issues.append(ReviewIssue(index, "error", "page", "invalid_target", "目标 PDF 页必须是正整数。"))
        elif entry.pdf_page > draft.page_count:
            issues.append(ReviewIssue(index, "error", "page", "target_out_of_range",
                f"目标超出 PDF 的 {draft.page_count} 页。"))
        if entry.printed_page is not None and not _positive(entry.printed_page):
            issues.append(ReviewIssue(index, "error", "page", "invalid_printed_page", "印刷页码必须是正整数或留空。"))
        if entry.target_point is not None:
            try:
                target_point(entry.target_point)
            except ValueError as error:
                issues.append(ReviewIssue(index, "error", "page", "invalid_target_point", str(error)))
        if require_confirmation and entry.confirmed is not True:
            issues.append(ReviewIssue(index, "error", "confirmation", "unconfirmed", "尚未人工确认，请校对后确认。"))
        if entry.confidence == "低" and not entry.confirmed:
            source = "OCR " if "OCR" in draft.method.upper() else ""
            issues.append(ReviewIssue(index, "warning", "title", "low_confidence",
                f"{source}识别可信度低，可对照原页检查标题和编号。"))
        if entry.level == 1:
            root, previous_page = index, None
            special = bool(title_valid and _SPECIAL_ROOT.match(entry.title.strip()))
        if not title_valid:
            continue
        parent = parents[index]
        if chapter_numbers[index] is None and parent is not None:
            chapter_numbers[index] = chapter_numbers[parent]
        section = _SECTION_NUMBER.match(entry.title)
        if section and re.search(r"[.．]", section[1]):
            expected = int(re.split(r"[.．]", section[1], maxsplit=1)[0])
            owner = chapter_numbers[index]
            missing = (owner is not None and expected != owner or parent is None
                       and (has_chapters or "未识别到完整上级标题" in entry.note))
            if missing and expected not in missing_chapters:
                missing_chapters.add(expected)
                issues.append(ReviewIssue(index, "warning", "hierarchy", "missing_chapter",
                    f"节号 {section[1]} 缺少对应的第 {expected} 章上级，请对照原目录核对章名和层级。"))
        page_key = ("pdf", entry.pdf_page) if _positive(entry.pdf_page) else ("printed", entry.printed_page)
        if _positive(page_key[1]):
            key = (parents[index], entry.title.strip(), page_key)
            if key in duplicate:
                issues.append(ReviewIssue(index, "warning", "title", "possible_duplicate",
                    f"与第 {duplicate[key] + 1} 项同属一个父项、同标题且同页，请核对是否重复。"))
            else:
                duplicate[key] = index
        if not special and root is not None and _positive(entry.pdf_page):
            if previous_page is not None and entry.pdf_page < previous_page[1]:
                issues.append(ReviewIssue(index, "warning", "page", "page_reversal",
                    f"同章目标页比第 {previous_page[0] + 1} 项靠前；可能是映射、排序或正文重新起算，请人工核对。"))
            previous_page = (index, entry.pdf_page)
        if special or not _positive(entry.level) or entry.level == 1:
            continue
        match = section
        if not match:
            continue
        number = tuple(int(part) for part in re.split(r"\s*[.．]\s*", match[1]))
        # A chapter-local '1. Title' is legitimate even after chapter N.
        if numbering_style == "section" and entry.level == 2 and len(number) != 1:
            continue
        key = (parents[index], number[:-1])
        previous = sequence.get(key)
        if previous is not None and number[-1] > previous[1] + 1:
            earlier = ".".join(map(str, (*number[:-1], previous[1])))
            issues.append(ReviewIssue(index, "warning", "hierarchy", "number_gap",
                f"节号从 {earlier} 跳到 {match[1]}，疑似漏节。请对照第 {previous[0] + 1} 项与当前行之间的原文。",
                related_index=previous[0]))
        sequence[key] = (index, number[-1])
    return issues


def preview_mapping(draft, mapping, *, sample_limit=5, include_manual=False, preserve_points=False):
    """Preview exactly what apply_mapping does; never alter the source draft.

    ``needs_review`` counts previously confirmed entries which lose confirmation,
    including unchanged targets. Entries without a printed page remain intact.
    """
    if type(sample_limit) is not int or sample_limit < 0:
        raise ValueError("样例数量必须是非负整数。")
    clean = normalized_mapping(mapping, draft.page_count)
    changed = needs_review = uncovered = out_of_range = 0
    samples, boundaries = {}, {}
    previous = None
    protected = {}
    rows = mapping_rows(draft, clean, protected=protected, include_manual=include_manual,
                        preserve_points=preserve_points)
    for index, raw, after in rows:
        before = draft.entries[index]
        changed += before.pdf_page != after
        needs_review += before.confirmed is True
        uncovered += raw is None
        out_of_range += raw is not None and not 1 <= raw <= draft.page_count
        # Reserve paired examples where the rule changes instead of always showing chapter 1.
        offset = None if after is None else after - before.printed_page
        if previous and offset != previous[2] and len(boundaries) + 2 <= sample_limit:
            boundaries[previous[0]] = previous[1]
            boundaries[index] = after
        previous = index, after, offset
        if len(samples) < sample_limit:
            samples[index] = after
    def sample(index, after):
        row = draft.entries[index]
        return MappingSample(index, row.title, row.pdf_page, after, row.confirmed is True, row.printed_page)

    examples = tuple(sample(*item) for item in sorted(list((boundaries | samples).items())[:sample_limit]))
    kept = tuple(sample(i, after) for i, after in protected.items())
    return MappingPreview(changed, needs_review, uncovered, out_of_range, examples, kept)


def _indices(indices, count):
    result = list(indices)
    if any(type(index) is not int or not 0 <= index < count for index in result):
        raise BookmarkError("选择的条目已变化，请重新选择。")
    return sorted(set(result))


def preview_titles(draft, indices, *, find=None, replace="", prefix="", suffix="",
                   remove_prefix="", remove_suffix="", strip=False, collapse_spaces=False):
    """Preview literal edits for explicit selections only, returning changes.

    Order: remove prefix/suffix, literal replacement, whitespace options, then
    add prefix/suffix. No regex substitution, numbering or symbol normalization.
    """
    for value in (replace, prefix, suffix, remove_prefix, remove_suffix):
        if not isinstance(value, str) or "\x00" in value:
            raise BookmarkError("标题编辑内容必须是不含空字符的文字。")
    if find is not None and (not isinstance(find, str) or not find or "\x00" in find):
        raise BookmarkError("查找文字不能为空；不替换时请留为 None。")
    if type(strip) is not bool or type(collapse_spaces) is not bool:
        raise BookmarkError("空白处理选项必须为布尔值。")
    result = []
    for index in _indices(indices, len(draft.entries)):
        before = draft.entries[index].title
        if not isinstance(before, str):
            raise BookmarkError(f"第 {index + 1} 项标题不是文字。")
        after = before
        if remove_prefix and after.startswith(remove_prefix):
            after = after[len(remove_prefix):]
        if remove_suffix and after.endswith(remove_suffix):
            after = after[:-len(remove_suffix)]
        if find is not None:
            after = after.replace(find, replace)
        if strip:
            after = after.strip()
        if collapse_spaces:
            after = re.sub(r"\s+", " ", after)
        after = prefix + after + suffix
        if after != before:
            result.append(TitleChange(index, before, after))
    return result


def _rect(value):
    if value is None:
        return None
    if (not isinstance(value, (tuple, list)) or len(value) != 4
            or any(type(v) not in (int, float) or not math.isfinite(v) for v in value)
            or not 0 <= value[0] < value[2] <= 1 or not 0 <= value[1] < value[3] <= 1):
        raise BookmarkError("来源区域必须是 0–1 范围的有效矩形。")
    return tuple(value)


def _in_region(entry, page, region):
    if entry.source_page != page:
        return False
    rect = _rect(entry.source_rect)
    if rect is None:
        return False
    if region is None:
        return True
    x, y = (rect[0] + rect[2]) / 2, (rect[1] + rect[3]) / 2
    return region[0] <= x <= region[2] and region[1] <= y <= region[3]


def _same_row(left, right):
    """Compare physical rows, keeping left/right columns independent."""
    if left is None or right is None:
        return False
    vertical = max(0, min(left[3], right[3]) - max(left[1], right[1]))
    horizontal = max(0, min(left[2], right[2]) - max(left[0], right[0]))
    return (vertical >= min(left[3] - left[1], right[3] - right[1]) * .5
            and horizontal >= min(left[2] - left[0], right[2] - right[0]) * .3)


def _content(entry):
    return entry.level, entry.title, entry.printed_page, entry.pdf_page


def _protected_entry(entry):
    return (entry.confirmed is True or entry.reset_point or entry.confidence == "已导入"
            or any(word in (entry.confidence + entry.note) for word in ("手工", "人工修改")))


def contextualize_candidates(draft, candidates, *, source_page, source_rect=None,
                             numbering_style="chapter_section", protected_indices=()):
    """Restore one-page OCR proposals in the complete draft's chapter context.

    The generator's synthetic directory root is excluded. Unique physical rows
    retain their old levels; new unlabeled rows require a unique neighboring
    level offset. Ambiguous rows lose their source rectangle and cannot be
    accepted automatically. Only candidate titles are formatted; all original
    entries and their original mapping remain untouched.
    """
    if not isinstance(candidates, Draft):
        raise BookmarkError("局部识别候选须为包含原始标题的草稿。")
    if not _positive(source_page) or source_page > draft.page_count:
        raise BookmarkError("请选择有效的目录 PDF 页。")
    if draft.pdf_path != candidates.pdf_path or draft.page_count != candidates.page_count:
        raise BookmarkError("PDF 身份或页数已变化，请重新加载后再生成局部候选。")
    region = _rect(source_rect)
    if (draft.source_titles is not None
            and (len(draft.source_titles) != len(draft.entries)
                 or any(not isinstance(title, str) for title in draft.source_titles))):
        raise BookmarkError("原始标题与当前目录条目不一致，请先恢复草稿来源。")
    if (candidates.source_titles is not None
            and (len(candidates.source_titles) != len(candidates.entries)
                 or any(not isinstance(title, str) for title in candidates.source_titles))):
        raise BookmarkError("候选原始标题与条目不一致。")
    result = deepcopy(candidates)
    retained = [i for i, entry in enumerate(result.entries) if entry.source_page == source_page
                and (entry.source_rect is None or _in_region(entry, source_page, region))]
    result.entries = [result.entries[i] for i in retained]
    result.source_titles = [candidates.source_titles[i] if candidates.source_titles is not None
                            else candidates.entries[i].title for i in retained]
    result.mapping = deepcopy(draft.mapping)
    raw_levels = [entry.level for entry in result.entries]
    scope = [i for i, entry in enumerate(draft.entries) if _in_region(entry, source_page, region)]
    options = {ci: [i for i in scope if _same_row(entry.source_rect, draft.entries[i].source_rect)]
               for ci, entry in enumerate(result.entries)}
    claims = {}
    for ci, matches in options.items():
        if len(matches) == 1:
            claims.setdefault(matches[0], []).append(ci)
    matches = {ci: indices[0] for ci, indices in options.items()
               if len(indices) == 1 and len(claims[indices[0]]) == 1}
    parents = _parents(draft.entries)

    def chapter_at(index):
        while index is not None:
            entry = draft.entries[index]
            title = entry.title.strip()
            chinese = re.match(r"^第\s*([\d一二三四五六七八九十百零〇]+)\s*章", title)
            english = re.match(r"^chapter\s+(\w+)", title, re.I)
            if chinese or english:
                return entry.level, _heading_number((chinese or english)[1])
            index = parents[index]
        return None

    def uncertain(entry, reason):
        entry.source_rect = None
        entry.note += " 局部层级待人工定位：" + reason

    for ci, (entry, raw) in enumerate(zip(result.entries, result.source_titles)):
        if ci in matches:
            entry.level = draft.entries[matches[ci]].level
            if candidates.method == "AI 选区复核" and raw_levels[ci] != entry.level:
                number = _SECTION_NUMBER.match(raw)
                chapter = chapter_at(matches[ci])
                parts = re.split(r"\s*[.．]\s*", number[1]) if number else []
                if (chapter and len(parts) >= 2 and int(parts[0]) == chapter[1]
                        and raw_levels[ci] == chapter[0] + len(parts) - 1):
                    entry.level = raw_levels[ci]
                else:
                    entry.note += f" 模型建议 {raw_levels[ci]} 级，当前上下文为 {entry.level} 级，请手工核对。"
            continue
        if options[ci]:
            uncertain(entry, "来源行不能唯一匹配。")
            continue
        anchors = sorted(matches, key=lambda other: (abs(other - ci), other))
        contexts = [chapter_at(matches[other]) for other in anchors[:2]]
        contexts = [context for context in contexts if context is not None]
        context = contexts[0] if contexts and len(set(contexts)) == 1 else None
        if _PART.match(raw) or _FRONT.match(raw) or _ROOT.match(raw) or _LEVEL_ROOT.match(raw):
            entry.level = 1
        elif _CHAPTER.match(raw):
            entry.level = context[0] if context else 1
        elif (intrinsic := _level(raw)) > 1 or _SECTION_NUMBER.match(raw):
            number = _SECTION_NUMBER.match(raw)
            parts = tuple(int(part) for part in re.split(r"\s*[.．]\s*", number[1])) if number else ()
            if context and len(parts) > 1 and parts[0] != context[1]:
                uncertain(entry, "节编号与相邻已知章节不一致。")
            elif context:
                entry.level = (intrinsic if intrinsic > 1 else 2) + context[0] - 1
            elif intrinsic > 1:
                entry.level = intrinsic
            else:
                uncertain(entry, "单个节号缺少明确上级章节。")
        else:
            offsets = {draft.entries[matches[other]].level - raw_levels[other]
                       for other in anchors if raw_levels[other] == raw_levels[ci]}
            if len(offsets) == 1 and _positive(raw_levels[ci] + next(iter(offsets))):
                entry.level = raw_levels[ci] + next(iter(offsets))
            else:
                uncertain(entry, "无编号条目缺少一致的相邻层级锚点。")
    if draft.mapping is not None:
        evidence = [(entry.confidence, entry.note) for entry in result.entries]
        apply_mapping(result, draft.mapping)
        for entry, (confidence, note) in zip(result.entries, evidence):
            entry.confidence = confidence if entry.pdf_page is not None else "待确认"
            entry.note = note + " 已按原草稿映射核对候选目标；仍须人工确认。"
    else:
        for ci, entry in enumerate(result.entries):
            old = draft.entries[matches[ci]] if ci in matches else None
            entry.pdf_page = old.pdf_page if old is not None and old.printed_page == entry.printed_page else None
    for entry in result.entries:
        entry.confirmed = False
    proposal = diff_recognition(draft, result, source_page=source_page, source_rect=region,
                                numbering_style=numbering_style, protected_indices=protected_indices)
    for record in proposal.records:
        if record.after is not None:
            result.entries[record.candidate_index].title = record.after.title
    return result


def diff_recognition(draft, candidates, *, source_page, source_rect=None, protected_indices=(),
                     numbering_style=None):
    """Compare a local OCR pass without replacing existing or missing entries.

    A unique physical row is the primary match; exact title plus target/printed
    page breaks geometric ties only when unique on both sides. No fuzzy title
    match is used. Unknown sources and uncertain insertion parents are explicit
    ambiguous records, which cannot be accepted by merge_recognition.
    """
    if not _positive(source_page) or source_page > draft.page_count:
        raise BookmarkError("请选择有效的目录 PDF 页。")
    region = _rect(source_rect)
    protected = set(_indices(protected_indices, len(draft.entries)))
    candidate_sources = candidates.source_titles if isinstance(candidates, Draft) else None
    candidates = list(candidates.entries if isinstance(candidates, Draft) else candidates)
    if candidate_sources is not None and len(candidate_sources) != len(candidates):
        raise BookmarkError("候选原始标题与条目数量不一致，请重新识别。")
    if candidate_sources is not None and any(not isinstance(title, str) for title in candidate_sources):
        raise BookmarkError("候选原始标题必须是文字。")
    scope = [i for i, entry in enumerate(draft.entries) if _in_region(entry, source_page, region)]
    possibilities = {}
    for ci, candidate in enumerate(candidates):
        if not _in_region(candidate, source_page, region):
            possibilities[ci] = None
            continue
        options = [i for i in scope if _same_row(draft.entries[i].source_rect, candidate.source_rect)]
        if len(options) > 1:
            exact = [i for i in options if draft.entries[i].title == candidate.title
                     and (draft.entries[i].pdf_page == candidate.pdf_page if candidate.pdf_page is not None
                          else draft.entries[i].printed_page == candidate.printed_page
                          and candidate.printed_page is not None)]
            if len(exact) == 1:
                options = exact
        possibilities[ci] = options
    return _compare_recognition(draft, candidates, candidate_sources, possibilities, scope,
                                protected, source_page, region, numbering_style=numbering_style)


def _format_review_titles(draft, records, style):
    """Compare titles in the book's numbering style; retain the model's literal source for later use."""
    sources = draft.source_titles if draft.source_titles is not None else [entry.title for entry in draft.entries]
    previous = section_titles(draft, style, source_titles=sources)
    matches, additions = {}, {}
    for record in records:
        if record.kind in ("existing", "change"):
            matches[record.existing_indices[0]] = record
        elif record.kind == "new":
            additions.setdefault(record.insert_before, []).append(record)

    # The parent chapter and reserved section numbers can be on a different source page.
    context = []
    for index in range(len(draft.entries) + 1):
        for record in additions.get(index, ()):
            context.append((record.after, record.source_title, record))
        if index < len(draft.entries):
            record = matches.get(index)
            context.append((record.after, record.source_title, record) if record else
                           (draft.entries[index], sources[index], None))
    titles = section_titles(replace(draft, entries=[entry for entry, _, _ in context]), style,
                            source_titles=[raw for _, raw, _ in context])
    for (entry, raw, record), title in zip(context, titles):
        if record is None:
            continue
        old = record.before
        if old is not None:
            index = record.existing_indices[0]
            if old.title == raw and (draft.source_titles is None or record.protected):
                # A corroborated imported or manually chosen title needs no new numbering.
                title = old.title
            elif (old.title == previous[index] and _spaced_generated_title(sources[index]) == _spaced_generated_title(raw)
                  and (old.level, old.printed_page, old.pdf_page) == (entry.level, entry.printed_page, entry.pdf_page)):
                title = old.title
        if title == entry.title:
            continue
        after = replace(entry, title=title)
        kind = record.kind
        if old is not None and record.parent_id is None:
            kind = "existing" if _content(old) == _content(after) else "change"
        records[record.candidate_index] = replace(record, after=after, kind=kind)


def _compare_recognition(draft, candidates, candidate_sources, possibilities, scope, protected,
                         source_page, region, *, whole_book=False, numbering_style=None, groups=None):
    """Apply the same row, parent and manual protection rules to page or book evidence."""
    claims = {}
    for ci, options in possibilities.items():
        if options is not None and len(options) == 1:
            claims.setdefault(options[0], []).append(ci)
    matches = {ci: options[0] for ci, options in possibilities.items()
               if options is not None and len(options) == 1 and len(claims[options[0]]) == 1}
    used = set(matches.values())
    matched_indices = sorted(matches)
    parents = _parents(draft.entries)
    candidate_parents = _parents(candidates, groups)
    records = []
    for ci, candidate in enumerate(candidates):
        options = possibilities[ci]
        existing = matches.get(ci)
        before = draft.entries[existing] if existing is not None else None
        locked = existing is not None and (existing in protected or _protected_entry(before))
        kind = "existing" if before is not None and _content(before) == _content(candidate) else "change" if before is not None else "new"
        insert_before, message, parent_id = None, "", None
        if whole_book and existing is not None and candidate_parents[ci] is not None:
            parent = candidate_parents[ci]
            if parent not in matches or matches[parent] != parents[existing]:
                kind, parent_id = "change", f"candidate:{parent}"
                message = "本目录原页显示其父章节与现有目录不同，请一并核对。"
        if existing is None and options:
            kind, message = "ambiguous", "多个来源行或多个候选争用同一行，不能自动匹配。"
        elif options is None:
            kind = "ambiguous"
            message = candidate.note if "局部层级待人工定位" in candidate.note else "来源未知或不在本次区域内，请手工定位。"
        elif existing is None:
            # Candidate order already reflects recognition's single/two-column
            # reading order; do not resort the page merely by its Y coordinate.
            at = bisect_left(matched_indices, ci)
            previous = matched_indices[at - 1] if at else None
            following = matched_indices[at] if at < len(matched_indices) else None
            if groups:
                group = groups[candidate.source_page]
                if previous is not None and groups[candidates[previous].source_page] != group:
                    previous = None
                if following is not None and groups[candidates[following].source_page] != group:
                    following = None
            left = (previous, matches[previous]) if previous is not None else None
            right = (following, matches[following]) if following is not None else None
            if left is not None and right is not None and left[1] >= right[1]:
                kind, message = "ambiguous", "相邻来源的目录顺序冲突，请先人工校正。"
            elif whole_book and ((left is not None and right is not None and right[1] > left[1] + 1)
                    or (left is None and right is not None and any(
                        entry.title.strip() != "目录" or entry.pdf_page != source_page
                        for entry in draft.entries[:right[1]]))
                    or (right is None and left is not None and left[1] + 1 < len(draft.entries))):
                kind, message = "ambiguous", "相邻位置有未能定位的原条目，请核对新增条目的顺序。"
            elif right is not None:
                insert_before = right[1]
            elif left is not None:
                insert_before = left[1] + 1
            elif not draft.entries:
                insert_before = 0
            else:
                kind, message = "ambiguous", "没有可唯一定位的相邻来源行，请使用添加操作。"
            parent = candidate_parents[ci]
            if kind == "new" and candidate.level > 1:
                if parent is not None:
                    parent_id = f"candidate:{parent}"
                    if parent in matches:
                        # The insertion must stay inside its recognized parent.
                        expected = matches[parent]
                        at = insert_before
                        ancestry = []
                        while at is not None and at > 0:
                            at = at - 1 if not ancestry else parents[at]
                            if at is None:
                                break
                            ancestry.append(at)
                            if draft.entries[at].level < candidate.level:
                                break
                        if expected not in ancestry and insert_before != expected + 1:
                            kind, message = "ambiguous", "候选插入位置与父章节不一致。"
                else:
                    # A cropped page can start in the middle of a chapter. Two
                    # neighboring anchors must agree about that parent.
                    inferred = []
                    for anchor in (left, right):
                        if anchor is None:
                            continue
                        at = anchor[1]
                        while at is not None and draft.entries[at].level >= candidate.level:
                            at = parents[at]
                        if at is not None and draft.entries[at].level == candidate.level - 1:
                            inferred.append(at)
                    if len(set(inferred)) == 1:
                        parent_id = f"existing:{inferred[0]}"
                    else:
                        kind, message = "ambiguous", "无法唯一确定新增条目的父章节，请手工添加。"
        records.append(RecognitionRecord(f"candidate:{ci}", kind,
            (existing,) if existing is not None else tuple(options or ()), ci,
            deepcopy(before), deepcopy(candidate), bool(locked), candidate.source_page if whole_book else source_page,
            _rect(candidate.source_rect), insert_before, message, parent_id,
            candidate_sources[ci] if candidate_sources is not None else candidate.title))
    for index in scope:
        if index not in used:
            entry = draft.entries[index]
            records.append(RecognitionRecord(f"missing:{index}", "missing", (index,), None,
                deepcopy(entry), None, index in protected or _protected_entry(entry), entry.source_page if whole_book else source_page,
                _rect(entry.source_rect), message="本次未识别到，原条目保留，不会自动删除。"))
    if numbering_style is not None:
        _format_review_titles(draft, records, numbering_style)
    return RecognitionDiff(tuple(records), source_page, region, tuple(deepcopy(draft.entries)),
                           draft.pdf_path, draft.page_count, deepcopy(draft.mapping),
                           tuple(draft.source_titles) if draft.source_titles is not None else None)


def merge_recognition(draft, diff, accepted_ids, *, allow_protected=()):
    """Return a new draft after explicit adoption; reject stale/ambiguous edits.

    Missing rows are always retained. Every changed/new row becomes unconfirmed.
    The caller records the returned draft as one normal undoable transaction.
    """
    if not diff.matches_draft(draft):
        raise StaleRecognition("草稿已变化，请按最新草稿重新对照后再应用。")
    selected = set(accepted_ids)
    overrides = set(allow_protected)
    records = {record.id: record for record in diff.records}
    if selected - records.keys() or overrides - selected:
        raise BookmarkError("候选选择无效，请重新选择。")
    result = deepcopy(draft)
    additions = {}
    changed_indices = set()
    if (result.source_titles is not None
            and (len(result.source_titles) != len(result.entries)
                 or any(not isinstance(title, str) for title in result.source_titles))):
        raise BookmarkError("原始标题与当前目录条目不一致，请先恢复草稿来源。")
    source_by_entry = ({id(entry): source for entry, source in zip(result.entries, result.source_titles)}
                       if result.source_titles is not None else None)
    for record in diff.records:
        if record.id not in selected:
            continue
        if record.kind in ("ambiguous", "missing"):
            raise BookmarkError("歧义候选或本次缺失的条目不能自动合并；请手工校对。")
        if record.kind == "existing":
            continue
        if record.protected and record.id not in overrides:
            raise BookmarkError("此条目受到保护。请核对差异后明确允许替换。")
        if record.parent_id and record.parent_id.startswith("candidate:"):
            parent = records[record.parent_id]
            if parent.kind == "ambiguous" or (parent.kind == "new" and parent.id not in selected):
                raise BookmarkError("请同时接受新增父章节，或手工校对父章节后再合并。")
        entry = deepcopy(record.after)
        if not isinstance(entry.title, str) or not entry.title.strip() or "\x00" in entry.title:
            raise BookmarkError("候选标题为空或无效，不能合并。")
        entry.confirmed = False
        entry.note = (entry.note + " 局部重识别结果，请重新核对标题、层级与目标页。").strip()
        source_title = record.source_title
        if record.kind == "change":
            index = record.existing_indices[0]
            prior = result.entries[index]
            if source_by_entry is not None and entry.title == prior.title:
                source_title = source_by_entry[id(prior)]
            if entry.pdf_page == prior.pdf_page and entry.target_point is None:
                entry.target_point = prior.target_point
                entry.reset_point = prior.reset_point
            result.entries[index] = entry
            changed_indices.add(index)
        elif record.kind == "new":
            additions.setdefault(record.insert_before, []).append((record.candidate_index, record.id, entry))
        if source_by_entry is not None:
            source_by_entry[id(entry)] = source_title
    merged = []
    for index in range(len(result.entries) + 1):
        merged.extend(entry for _, _, entry in sorted(additions.get(index, [])))
        if index < len(result.entries):
            merged.append(result.entries[index])
    errors = hierarchy_issues(merged)
    if errors:
        raise BookmarkError(f"合并会造成目录层级错误：第 {errors[0].index + 1} 项，{errors[0].message}")
    # Catch a structurally valid but wrong parent when a subset of proposed
    # chapter headings was declined. Entry identity survives our local copy.
    merged_parents = _parents(merged)
    positions = {id(entry): index for index, entry in enumerate(merged)}
    original_parents = _parents(draft.entries)
    for index, entry in enumerate(result.entries):
        if index in changed_indices:
            # A reviewed level change may deliberately correct this row's
            # parent. It must not silently reparent a different untouched row.
            continue
        if original_parents[index] is None:
            expected = None
        else:
            expected = positions[id(result.entries[original_parents[index]])]
        if merged_parents[positions[id(entry)]] != expected:
            raise BookmarkError("合并会改变原条目的父章节；请先手工调整层级后再重识别。")
    candidate_entries = {record.id: result.entries[record.existing_indices[0]]
                         for record in diff.records if record.existing_indices and record.kind in ("existing", "change")}
    for additions_at in additions.values():
        for _, record_id, entry in additions_at:
            candidate_entries[record_id] = entry
    for record in diff.records:
        parent_id = record.parent_id
        if not parent_id or record.id not in selected or record.kind not in ("new", "change"):
            continue
        expected = result.entries[int(parent_id.split(":")[1])] if parent_id.startswith("existing:") else candidate_entries[parent_id]
        if merged_parents[positions[id(candidate_entries[record.id])]] != positions[id(expected)]:
            raise BookmarkError("所选条目的父章节不一致，请手工校对后再合并。")
    result.entries = merged
    if source_by_entry is not None:
        result.source_titles = [source_by_entry[id(entry)] for entry in merged]
    return result


def deletion_signature(entry):
    """Compare the same source row only. Do not suppress a repeated title elsewhere."""
    import re
    title = re.sub(r"\s+", " ", entry.title.strip())
    title = re.sub(r"^(\d+(?:\.\d+)+)\.(?=\s)", r"\1", title)
    return title, entry.printed_page, entry.source_page


def respect_editor_choices(diff, deleted, *, preserve_numbering=False, show_deleted=False):
    """Hide rejected inserts and avoid adding a dot to a user's section number."""
    import re
    from dataclasses import replace
    suppressed = set()
    rows = []
    for record in diff.records:
        old, new = record.before, record.after
        if record.parent_id in suppressed or (
                new and record.kind in ("new", "ambiguous") and not record.existing_indices
                and deletion_signature(new) in deleted and (new.source_page or new.printed_page)):
            suppressed.add(record.id)
            record = replace(record, protected=True) if show_deleted else replace(record, kind="existing")
        elif not preserve_numbering and old and new and record.kind == "change":
            plain = re.sub(r"^(\d+(?:\.\d+)+)\.(?=\s)", r"\1", new.title)
            if plain == old.title and new.title != plain:
                new = replace(new, title=old.title)
                kind = "existing" if _content(new) == _content(old) and not record.parent_id else record.kind
                record = replace(record, kind=kind, after=new, source_title=old.title)
        rows.append(record)
    return replace(diff, records=tuple(rows))


def changed_fields(record):
    if record.kind != "change" or record.parent_id or not record.before:
        return ()
    old, new = record.before, record.after
    return tuple(key for key, changed in (
        ("title", old.title != new.title),
        ("level", old.level != new.level),
        ("page", (old.printed_page, old.pdf_page) != (new.printed_page, new.pdf_page)),
    ) if changed)


def format_only(record):
    """Quote shape and redundant spaces can wait. Preserve word boundaries and primes."""
    if changed_fields(record) != ("title",):
        return False
    quotes = str.maketrans("“”‘’", "\"\"''")
    def normalize(text):
        return " ".join(text.translate(quotes).split())
    return normalize(record.before.title) == normalize(record.after.title)


def linked_changes(records):
    """Only link proposals that actually depend on another changing parent."""
    changes = {r.id for r in records if r.kind in ("change", "new")}
    neighbours = {}
    for record in records:
        if record.id in changes and record.parent_id in changes:
            neighbours.setdefault(record.id, set()).add(record.parent_id)
            neighbours.setdefault(record.parent_id, set()).add(record.id)
    groups = {}
    for key in neighbours:
        if key in groups:
            continue
        group, stack = set(), [key]
        while stack:
            item = stack.pop()
            if item not in group:
                group.add(item)
                stack.extend(neighbours[item] - group)
        for item in group:
            groups[item] = group
    return groups


def restrict_change(diff, record, field):
    """Expose one changed field without implicitly accepting sibling edits."""
    from dataclasses import replace
    if record.kind != "change" or record.parent_id or not record.before or record.id in linked_changes(diff.records):
        raise ValueError("涉及新增或上级变更，请完整核对。")
    old, new = record.before, record.after
    fields = {"title": ("title",), "level": ("level",), "page": ("pdf_page", "printed_page", "target_point", "reset_point")}[field]
    after = replace(old, **{name: getattr(new, name) for name in fields})
    if old == after:
        raise ValueError("该字段没有变化。")
    changed = replace(record, after=after, source_title=after.title)
    return replace(diff, records=tuple(changed if r.id == record.id else r for r in diff.records))
