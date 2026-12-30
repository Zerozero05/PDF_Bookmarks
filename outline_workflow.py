"""Small, on-demand operations on chapter text and bounded samples of a PDF."""
from dataclasses import dataclass
import re

from bookmarks_core import page_mapper
from toc_generation import DraftEntry, _CHAPTER, _FRONT, _LEVEL_ROOT, _ROOT, _level


def subtree_end(entries, index):
    end = index + 1
    while end < len(entries) and entries[end].level > entries[index].level:
        end += 1
    return end


def parse_outline(text, mapping, count):
    """Only explicit leaders, tabs or multiple spaces delimit a terminal page."""
    if len(text) > 512_000:
        raise ValueError("请分章粘贴，每次最多 512,000 个字符。")
    entries, indent_stack = [], []
    lines = [s.rstrip() for s in text.splitlines() if s.strip()]
    if not lines or len(lines) > 2000:
        raise ValueError("每次请粘贴 1–2000 行目录。")
    # A block can be pasted without its parent. Its shallowest numbering
    # becomes relative level 1, then the caller attaches the whole block.
    levels = []
    map_page = page_mapper(mapping or None)
    for index, line in enumerate(lines, 1):
        body = line.lstrip()
        indent = len(line[:len(line)-len(body)].expandtabs(4))
        suffix = re.search(r"(?:\.{2,}|…+|[·．]{2,}|\t+|\s{2,})\s*(\d{1,6}|[ivxlcdm]+)\s*$", body, re.I)
        title = (body[:suffix.start()] if suffix else body).strip()
        if not title or "\x00" in title or len(title) > 1000:
            raise ValueError(f"第 {index} 行需要有效标题（最多 1000 字）。")
        page_text = suffix[1] if suffix else ""
        printed = int(page_text) if page_text.isdecimal() else None
        if printed == 0:
            raise ValueError(f"第 {index} 行的印刷页应大于零。")
        target = map_page(printed) if printed is not None else None
        if target is not None and not 1 <= target <= count:
            target = None
        while indent_stack and indent < indent_stack[-1]:
            indent_stack.pop()
        if not indent_stack or indent > indent_stack[-1]:
            indent_stack.append(indent)
        explicit = _level(title)
        level = max(explicit, len(indent_stack))
        note = "来自粘贴文本，请核对标题、层级和目标页。"
        if page_text and printed is None:
            note += f" 原文页码 {page_text}，请指定实际 PDF 页。"
        levels.append(level)
        entries.append(DraftEntry(level, title, printed, target, note=note))
    base = min(levels)
    for i, entry in enumerate(entries):
        entry.level -= base - 1
        if entry.level > (entries[i - 1].level + 1 if i else 1) or entry.level > 20:
            raise ValueError(f"第 {i + 1} 行缺少上级标题，请调整缩进或编号后再预览。")
    return entries


def insertion_range(draft, index, mode):
    if index is None:
        if mode != "追加到目录末尾":
            raise ValueError("请先选中一项作为插入或替换位置。")
        return len(draft.entries), len(draft.entries), 1
    end = subtree_end(draft.entries, index)
    if mode == "替换所选项及子项":
        return index, end, draft.entries[index].level
    if mode == "追加为所选项的子项":
        return end, end, draft.entries[index].level + 1
    return len(draft.entries), len(draft.entries), 1


@dataclass(frozen=True)
class Calibration:
    index: int
    title: str
    printed: int
    before: int | None
    after: int


def calibration(entries, selected, anchor, target, count, protected):
    if anchor is None or entries[anchor].printed_page is None or not 1 <= target <= count:
        raise ValueError("请选择有印刷页的条目，并在预览中打开它的实际目标页。")
    if len(selected) > 1:
        indices = sorted(selected)
        if indices[-1] - indices[0] + 1 != len(indices):
            raise ValueError("分段校准需要连续的条目，请用 Shift 选择范围。")
    else:
        # Starting part-way through a chapter must not modify earlier entries.
        boundary = next((i for i in range(anchor + 1, len(entries))
                         if entries[i].level == 1 or _CHAPTER.match(entries[i].title)
                         or _ROOT.match(entries[i].title) or _LEVEL_ROOT.match(entries[i].title)), len(entries))
        indices = range(anchor, boundary)
    offset = target - entries[anchor].printed_page
    rows, previous = [], None
    for i in indices:
        e = entries[i]
        if e.printed_page is None:
            continue
        if previous is not None and e.printed_page < previous:
            raise ValueError("所选范围出现印刷页重新起算，请缩小校准范围。")
        previous = e.printed_page
        after = e.printed_page + offset
        if 1 <= after <= count and after != e.pdf_page and i not in protected and not e.confirmed:
            rows.append(Calibration(i, e.title, e.printed_page, e.pdf_page, after))
    return rows


def sample_pages(pdf, changes, cancel):
    """At most five pages; read text only from the header and footer strips."""
    import pymupdf
    result = {}
    if not changes:
        return result
    indices = sorted({round((len(changes)-1)*i/4) for i in range(5)})
    with pymupdf.open(pdf) as doc:
        for i in indices:
            if cancel.is_set():
                break
            row = changes[i]
            page = doc[row.after - 1]
            # get_text clip coordinates use the unrotated page; use a rotated
            # display strip so sideways scans don't accidentally probe body text.
            rect = page.rect
            def strip(lo, hi):
                clip = pymupdf.Rect(0, rect.height*lo, rect.width, rect.height*hi) * page.derotation_matrix
                return page.get_text("text", clip=clip)
            header = re.sub(r"\s+", "", strip(0, .34)).casefold()
            heading = re.sub(r"\s+", "", row.title).casefold()
            footer = {int(n) for n in re.findall(r"(?m)^\s*(\d{1,5})\s*$", strip(.89, 1))}
            if len(footer) == 1 and row.printed not in footer:
                result[row.index] = "页脚冲突"
            elif heading and heading in header or row.printed in footer:
                result[row.index] = "标题或页脚相符"
            else:
                result[row.index] = "未取得文字证据"
    return result
