"""Read-only TOC recognition and explicitly reviewed JSON drafts.

OCR is local and loaded only for pages without useful text.  Recognition is a
draft: page evidence and recognition confidence never replace user confirmation.
"""

from __future__ import annotations

from collections import Counter
from contextlib import contextmanager
from contextvars import ContextVar
from copy import deepcopy
from dataclasses import dataclass, field
from functools import lru_cache, wraps
import json
import os
from pathlib import Path
import re
import tempfile
from time import perf_counter

from bookmarks_core import BookmarkError, inspect_pdf, normalized_mapping, page_mapper
from session_cache import pdf_identity


@dataclass
class DraftEntry:
    level: int
    title: str
    printed_page: int | None
    pdf_page: int | None = None
    confidence: str = "待确认"
    note: str = ""
    confirmed: bool = False
    source_page: int | None = None
    source_rect: tuple[float, float, float, float] | None = None
    target_point: tuple[float, float] | None = None
    reset_point: bool = False


@dataclass
class Draft:
    pdf_path: Path
    page_count: int
    entries: list[DraftEntry]
    toc_pages: list[int]
    mapping: dict | None
    method: str
    notes: list[str]
    source_titles: list[str] | None = None
    page_labels: dict | None = None
    preserve_printed_pages: bool = False


@dataclass
class _Line:
    text: str
    x: float
    y: float
    height: float
    score: float
    numbers: list[tuple[int, float]] = field(default_factory=list)
    column: int = 0
    left: float = 0
    right: float | None = None
    rect: tuple[float, float, float, float] | None = None


_PART = re.compile(r"^(?:第\s*[\d一二三四五六七八九十百零〇]+\s*[篇部卷]|part\s+(?:[\divxlcdm]+|one|two|three|four|five|six|seven|eight|nine|ten)\b)", re.I)
_CHAPTER = re.compile(r"^(?:第\s*[\d一二三四五六七八九十百零〇]+\s*[章篇部卷]|(?:chapter|part)\s+(?:[\divxlcdm]+|one|two|three|four|five|six|seven|eight|nine|ten)\b)", re.I)
_FRONT = re.compile(r"^(?:前言|序言|自序|序|致谢|出版说明|preface|foreword|acknowledg)", re.I)
_ROOT = re.compile(r"^(?:附录|参考文献|索引|习题解答|appendix|references|bibliography|index|(?:外国)?(?:数学家)?译名对照表$|关键词索引$|(?:部分)?习题答案(?:和提示)?$|(?:《[^》]+》)?(?:已出版书目|出版书目)$)", re.I)
_LEVEL_ROOT = re.compile(r"^(?:符号表|注释|prologue\b|notes\s+and\s+comments|list\s+of\s+(?:special\s+)?symbols)", re.I)
_PAGE = re.compile(r"^(.*?)(?:\s|[.．·…⋯_—-])+([A-Za-z]-\d{1,5}|\d{1,5}|[ivxlcdmIVXLCDM]{1,10})\s*$")
_NUM = re.compile(r"^[\s\-—–·.]*([0-9]{1,5})[\s\-—–·.]*$")
_BARE_SECTION = re.compile(r"[§S]?\s*\d+(?:\s*[.．]\s*\d+)+\s*[.．]?", re.I)
_OCR = None
_OCR_BATCH_SIZE = 8
_TIMINGS = ContextVar("toc_generation_timings", default=None)


def _metric_count(name):
    metrics = _TIMINGS.get()
    if metrics is not None:
        metrics[name] += 1


@contextmanager
def _timed_phase(name):
    metrics = _TIMINGS.get()
    if metrics is None:
        yield
        return
    started = perf_counter()
    try:
        yield
    finally:
        metrics[name] += perf_counter() - started


def _generation_timings(function):
    """Measure only this call, including failure; never put timing in a Draft."""
    @wraps(function)
    def measured(*args, **kwargs):
        metrics = kwargs.get("timings")
        if metrics is not None and not isinstance(metrics, dict):
            raise BookmarkError("识别计时须使用字典。")
        token = _TIMINGS.set(metrics)
        started = perf_counter() if metrics is not None else None
        if metrics is not None:
            metrics.update({"extraction_seconds": 0., "render_seconds": 0., "ocr_seconds": 0.,
                            "refinement_seconds": 0., "total_seconds": 0., "cache_hits": 0,
                            "cache_misses": 0, "local_cache_hits": 0, "extraction_pages": 0,
                            "text_pages": 0, "ocr_pages": 0, "ocr_calls": 0, "refinement_batches": 0,
                            "status": "running",
                            "timing_note": "Wall-clock seconds; OCR includes refinement inference. Do not sum overlapping phases. Counts include completed work only; cache hits do not replay earlier timings."})
        try:
            result = function(*args, **kwargs)
            if metrics is not None:
                metrics["status"] = "completed"
            return result
        except BaseException:
            if metrics is not None:
                cancel = kwargs.get("cancel")
                metrics["status"] = "cancelled" if cancel is not None and cancel.is_set() else "failed"
            raise
        finally:
            if metrics is not None:
                metrics["total_seconds"] = perf_counter() - started
            _TIMINGS.reset(token)
    return measured


def _integer(value, label, *, positive=False):
    if type(value) is not int or (positive and value < 1):
        raise BookmarkError(f"{label} 必须是{'正' if positive else ''}整数。")
    return value


def _cancelled(cancel):
    if cancel is not None and cancel.is_set():
        raise BookmarkError("已取消识别；原 PDF 未修改。")


def mapping_rows(draft, clean, *, protected=None, include_manual=False, preserve_points=False):
    """Return mapped rows and, when requested, separate explicit exceptions."""
    map_page = page_mapper(clean)
    previous = page_mapper(draft.mapping) if protected is not None else None
    for index, entry in enumerate(draft.entries):
        if entry.printed_page is None:
            continue
        printed = _integer(entry.printed_page, "印刷页码", positive=True)
        raw = map_page(printed)
        target = raw if raw is not None and 1 <= raw <= draft.page_count else None
        # A valid, explicit location is independent of the book's general rule.
        # An ordinary mapped page stays eligible, even if its title was edited.
        if (protected is not None and (not include_manual or target is None)
                and entry.pdf_page is not None and 1 <= entry.pdf_page <= draft.page_count):
            # Only the interactive editor locks a page because it has coordinates.
            # A programmatic remap can move it and must then discard the old point.
            positioned = entry.reset_point or entry.target_point is not None
            exception = entry.confidence in ("手工校正", "已导入") and previous(printed) != entry.pdf_page
            if exception or (preserve_points and positioned):
                protected[index] = target
                continue
        yield index, raw, target


def apply_mapping(draft, mapping, *, include_manual=False, preserve_points=False):
    """Validate all printed pages before changing even the first destination."""
    clean = normalized_mapping(mapping, draft.page_count)
    protected = {}
    rows = mapping_rows(draft, clean, protected=protected, include_manual=include_manual,
                        preserve_points=preserve_points)
    targets = [(i, target) for i, _, target in rows]
    draft.mapping = clean
    if protected:
        draft.preserve_printed_pages = True
    for index, target in targets:
        entry = draft.entries[index]
        if entry.pdf_page != target:
            entry.target_point = None
        entry.pdf_page = target
        entry.confirmed = False
        entry.confidence = "待确认"
        entry.note = "已按指定映射计算，请核对目标页。" if target else "此印刷页码未被映射覆盖或目标超出 PDF；请校正。"
    return len(protected)


class OutlineEntryError(BookmarkError):
    def __init__(self, index, message):
        super().__init__(f"第 {index + 1} 项：{message}")
        self.index = index


def _output_node(entry, previous, page_count, map_page, keep_printed, require_confirmation):
    level = _integer(entry.level, "层级", positive=True)
    if level > previous + 1:
        raise BookmarkError("层级跳级，首项须为 1，后续最多增加一级。")
    if not isinstance(entry.title, str) or not entry.title.strip() or "\x00" in entry.title:
        raise BookmarkError("标题不能为空或包含空字符。")
    if entry.pdf_page is None:
        raise BookmarkError("目标页未知，请填写 PDF 实际页或补全定位。")
    target = _integer(entry.pdf_page, "PDF 实际页", positive=True)
    if target > page_count:
        raise BookmarkError(f"目标超出 PDF 的 {page_count} 页。")
    printed = entry.printed_page
    if printed is not None:
        _integer(printed, "印刷页码", positive=True)
    node = {"title": entry.title.strip()}
    if printed is not None and map_page(printed) == target:
        node["page"] = printed
    else:
        node["pdf_page"] = target
        # Older drafts could contain a hand-edited pair without the draft-wide flag.
        if printed is not None and (keep_printed or entry.confidence == "手工校正"):
            node["printed_page"] = printed
    if entry.target_point is not None:
        if entry.reset_point:
            raise BookmarkError("整页定位与页内落点不能同时使用。")
        from bookmark_destinations import target_point
        node["target_point"] = list(target_point(entry.target_point))
    elif entry.reset_point:
        node["reset_point"] = True
    if require_confirmation and entry.confirmed is not True:
        raise BookmarkError("尚未确认，请核对后按 Enter。")
    return node


def to_toc(draft, *, require_confirmation=True):
    """Serialize valid destinations. Manual review is an independent output policy."""
    if not draft.entries:
        raise BookmarkError("目录为空，请先识别或添加条目。")
    mapping = normalized_mapping(draft.mapping, draft.page_count) if draft.mapping is not None else None
    map_page = page_mapper(mapping)
    roots, parents = [], []
    previous = 0
    extended = draft.page_labels is not None or any(e.target_point is not None or e.reset_point for e in draft.entries)
    keep_printed = extended or draft.preserve_printed_pages
    for index, entry in enumerate(draft.entries):
        try:
            node = _output_node(entry, previous, draft.page_count, map_page, keep_printed, require_confirmation)
        except (BookmarkError, ValueError) as error:
            raise OutlineEntryError(index, str(error)) from error
        level = entry.level
        if "printed_page" in node:
            extended = True
        parents = parents[:level - 1]
        if level == 1:
            roots.append(node)
        else:
            parents[-1].setdefault("children", []).append(node)
        parents.append(node)
        previous = level
    result = {"version": 2 if extended else 1, "bookmarks": roots}
    if draft.page_labels is not None:
        from bookmark_destinations import label_rules
        label_rules(draft.page_labels, draft.page_count)
        result["page_labels"] = dict(draft.page_labels)
    if mapping is not None:
        result["mapping"] = mapping
    return result


def save_toc(draft, path, *, require_confirmation=True, expected_revision=None):
    """Validate a temporary JSON, then atomically save it; never write the PDF."""
    path = Path(path).expanduser().absolute()
    if path.suffix.lower() != ".json" or path.name.casefold() == "jasminum-outline.json":
        raise BookmarkError("请选择 .json 目录文件；不能覆盖 PDF 或茉莉花缓存。")
    if path.is_symlink() or path.resolve() == draft.pdf_path.resolve():
        raise BookmarkError("目录输出不能是符号链接或原 PDF。")
    if path.exists() and path.samefile(draft.pdf_path):
        raise BookmarkError("目录输出与原 PDF 指向同一文件。")
    if path.is_file():
        with path.open("rb") as stream:
            if stream.read(1024).lstrip().startswith(b"%PDF-"):
                raise BookmarkError("输出文件实际包含 PDF；不能覆盖，请选择新的 JSON 文件名。")
    data = to_toc(draft, require_confirmation=require_confirmation)
    temporary = None
    try:
        path.parent.mkdir(parents=True, exist_ok=True)
        with tempfile.NamedTemporaryFile(mode="w", encoding="utf-8", suffix=".json", prefix=".toc-", dir=path.parent, delete=False) as stream:
            temporary = Path(stream.name)
            json.dump(data, stream, ensure_ascii=False, indent=2)
            stream.write("\n")
            stream.flush()
            os.fsync(stream.fileno())
        plan = inspect_pdf(draft.pdf_path, temporary)
        if plan.page_count != draft.page_count:
            raise BookmarkError("PDF 页数已变化，请重新识别。")
        if expected_revision is not None and pdf_identity(draft.pdf_path)[1:] != expected_revision:
            raise BookmarkError("PDF 自载入后已经改变，请重新载入后保存目录。")
        os.replace(temporary, path)
        return path
    finally:
        if temporary is not None:
            temporary.unlink(missing_ok=True)


def load_draft(pdf_path, toc_path, *, trust_imported=True):
    if Path(toc_path).name.casefold().endswith(".ai-draft.json"):
        from document_review_ui import load_candidate
        candidate = load_candidate(pdf_path, toc_path)
        if candidate is not None:
            return candidate
    plan = inspect_pdf(pdf_path, toc_path)
    with Path(toc_path).open(encoding="utf-8-sig") as stream:
        data = json.load(stream)
    entries = [DraftEntry(row["level"], row["title"], row["printed_page"], row["pdf_page"], "已导入", "来自已校验的 JSON。", trust_imported,
                          target_point=row.get("target_point"), reset_point=row.get("reset_point", False))
               for row in plan.preview]
    return Draft(plan.pdf_path, plan.page_count, entries, [], data.get("mapping"), "导入 JSON", [], page_labels=plan.page_labels,
                 preserve_printed_pages=data.get("version") == 2)


def _ocr_arrays():
    """Limit only the default OpenBLAS pool during NumPy's first import."""
    # OCR uses ONNX's own inference threads. On Windows each extra worker in
    # NumPy's separate BLAS pool can commit 32 MiB even for a one-page scan.
    key = "OPENBLAS_NUM_THREADS"
    default = not any(name in os.environ for name in (
        key, "OPENBLAS_DEFAULT_NUM_THREADS", "GOTO_NUM_THREADS", "OMP_NUM_THREADS"))
    if default:
        os.environ[key] = "1"
    try:
        import numpy as np
        return np
    finally:
        if default:
            del os.environ[key]


def _engine():
    global _OCR
    if _OCR is None:
        try:
            np = _ocr_arrays()
            import rapidocr

            class DirectoryOCR(rapidocr.RapidOCR):
                def run_ocr_steps(self, img, op_record):
                    # RapidOCR 3.9.2 exposes the original and classified crops
                    # here, before output filtering. Retain only the comparison.
                    result = super().run_ocr_steps(img, op_record)
                    _, classified, recognition, crops = result
                    aligned = classified.img_list
                    self.same_orientation = self.mostly_inverted = False
                    if crops and recognition.txts is not None and aligned is not None and len(crops) == len(aligned):
                        changed = [not np.array_equal(a, b) for a, b in zip(crops, aligned)]
                        self.same_orientation = not any(changed)
                        # Isolated digits (especially 6 and 9) are unreliable angle cues.
                        wide = [flip for flip, crop in zip(changed, crops) if crop.shape[1] >= 2 * crop.shape[0]]
                        self.mostly_inverted = sum(wide) >= 3 and sum(wide) * 4 >= len(wide) * 3
                    return result

            models = Path(rapidocr.__file__).parent / "models"
            files = {"Det": "PP-OCRv6_det_small.onnx", "Cls": "ch_ppocr_mobile_v2.0_cls_mobile.onnx", "Rec": "PP-OCRv6_rec_small.onnx"}
            params = {"Global.log_level": "error", "EngineConfig.onnxruntime.intra_op_num_threads": 2, "EngineConfig.onnxruntime.inter_op_num_threads": 1}
            for task, name in files.items():
                model = models / name
                if not model.is_file():
                    raise BookmarkError(f"本地 OCR 模型缺失：{name}。请使用完整安装包；不会联网下载。")
                params[f"{task}.model_path"] = str(model)
            _OCR = DirectoryOCR(params=params)
        except BookmarkError:
            raise
        except Exception as error:
            raise BookmarkError(f"无法启动本地 OCR，请检查完整安装包：{error}") from error
    return _OCR


def _column_reading_order(spanning, columns):
    """A full-width chapter starts a new pair of columns below its baseline."""
    if not columns:
        return list(spanning)
    first = min(row.y for row in columns)
    headers = sorted((line for line in spanning if _CHAPTER.match(line.text.strip())), key=lambda row: row.y)
    ordinary = [line for line in spanning if not _CHAPTER.match(line.text.strip())]
    result = [line for line in ordinary if line.y < first]
    remaining = list(columns)
    for header in headers:
        before, after = [], []
        page_cells = []
        for line in remaining:
            same_row = abs(line.y - header.y) <= max(header.height, line.height) * .5
            if same_row and line.text.strip().isdecimal():
                page_cells.append(line)
            elif same_row and line.text.strip() and line.text.strip() in header.text:
                continue
            else:
                (before if line.y < header.y else after).append(line)
        result.extend(before)
        if len(page_cells) == 1 and not _PAGE.match(header.text) and page_cells[0].x > header.x:
            from dataclasses import replace
            from pymupdf import Rect
            cell = page_cells[0]
            box = tuple(Rect(header.rect) | Rect(cell.rect)) if header.rect and cell.rect else header.rect
            header = replace(header, text=header.text + " " + cell.text.strip(), rect=box,
                             score=min(header.score, cell.score))
        result.append(header)
        remaining = after
    return result + remaining + [line for line in ordinary if line.y >= first]


def _group_boxes(boxes, *, column_mode="auto", page_width=None, split=None):
    """Keep independent TOC columns separate before joining baseline boxes."""
    if not boxes:
        return []
    if split is not None:
        return _forced_columns(boxes, page_width, split=split)
    if column_mode == "single":
        return _baseline_lines(boxes)
    if column_mode == "double":
        automatic = _group_boxes(boxes)
        if len({line.column for line in automatic if line.right is not None}) == 2:
            return automatic
        return _forced_columns(boxes, page_width)
    ordinary = _baseline_lines(boxes)
    edges = sorted({edge for box in boxes for edge in (box[0], box[2])})
    extent = edges[-1] - edges[0]
    heights = sorted(max(box[3] - box[1], 1) for box in boxes)
    gap = max(heights[len(heights) // 2] * .6, extent * .012)
    candidates = [(a + b) / 2 for a, b in zip(edges, edges[1:])
                  if b - a >= gap and edges[0] + extent * .2 < (a + b) / 2 < edges[0] + extent * .8]
    best = None
    for boundary in candidates:
        left = _baseline_lines([box for box in boxes if box[2] <= boundary],
                               column=0, left=edges[0], right=boundary)
        right = _baseline_lines([box for box in boxes if box[0] >= boundary],
                                column=1, left=boundary, right=edges[-1])
        # A large title-to-page gap is not a column gutter: both sides must
        # contain independently readable titles with their own terminal pages.
        def entries(lines):
            return [line for line in lines if (parsed := _parse([line]))
                    and _normal(parsed[0][0]) not in {"chapter", "part", "section", "subsection", "sec", "appendix", "附录"}
                    and not re.fullmatch(r"[A-Za-z](?:\s*[\^_]\s*[A-Za-z0-9]+)?", parsed[0][0])]

        left_entries, right_entries = entries(left), entries(right)
        if min(len(left_entries), len(right_entries)) < 2:
            continue
        if min(len(left_entries) / max(len(left), 1), len(right_entries) / max(len(right), 1)) < .5:
            continue
        overlap = min(max(line.y for line in left_entries), max(line.y for line in right_entries)) - max(
            min(line.y for line in left_entries), min(line.y for line in right_entries))
        if overlap < heights[len(heights) // 2]:
            continue
        spanning = _baseline_lines([box for box in boxes if box[0] < boundary < box[2]], column=-1)
        first = min(line.y for line in left_entries + right_entries)
        last = max(line.y for line in left_entries + right_entries)
        # A spanning header above the columns is fine; an actual entry crossing
        # the proposed gutter makes this layout ambiguous, so retain one column.
        if any(first <= line.y <= last and _parse([line]) and not _CHAPTER.match(line.text.strip())
               for line in spanning):
            continue
        if any(_CHAPTER.match(line.text.strip()) and any(
                abs(row.y - line.y) < max(row.height, line.height) * .5 for row in left_entries + right_entries)
                for line in spanning):
            continue
        score = (len(left_entries) + len(right_entries), min(len(left_entries), len(right_entries)))
        if best is None or score > best[0]:
            best = (score, _column_reading_order(spanning, left + right))
    return best[1] if best is not None else ordinary


def _forced_columns(boxes, page_width, *, split=None):
    """Use a geometric gutter for the user's explicit two-column choice."""
    left_edge = 0 if page_width is not None else min(box[0] for box in boxes)
    right_edge = page_width if page_width is not None else max(box[2] for box in boxes)
    middle = (left_edge + right_edge) / 2
    left = [box for box in boxes if box[2] <= middle]
    right = [box for box in boxes if box[0] >= middle]
    body = boxes
    if left and right:
        first = max(min(box[1] for box in left), min(box[1] for box in right))
        last = min(max(box[3] for box in left), max(box[3] for box in right))
        if first <= last:
            # Centered headers/footers must not hide an otherwise clear gutter.
            body = [box for box in boxes if box[3] >= first and box[1] <= last]
    occupied = []
    for start, end in sorted((box[0], box[2]) for box in body):
        if occupied and start <= occupied[-1][1]:
            occupied[-1][1] = max(occupied[-1][1], end)
        else:
            occupied.append([start, end])
    extent = right_edge - left_edge
    gutters = [(end + start) / 2 for (_, end), (start, _) in zip(occupied, occupied[1:])
               if left_edge + extent * .2 < (end + start) / 2 < left_edge + extent * .8]
    boundary = split if split is not None else min(gutters, key=lambda value: abs(value - middle)) if gutters else middle
    if split is not None:
        left_boxes = [box for box in boxes if box[2] <= boundary]
        right_boxes = [box for box in boxes if box[0] >= boundary]
        if _parse(_baseline_lines(left_boxes)) and _parse(_baseline_lines(right_boxes)):
            # Keep the user's gutter, but avoid excessive outer whitespace
            # shrinking the column detector enough to miss entire TOC rows.
            left_edge = max(left_edge, min(box[0] for box in left_boxes) - 5)
            right_edge = min(right_edge, max(box[2] for box in right_boxes) + 5)
    left_lines = _baseline_lines([box for box in boxes if box[2] <= boundary],
                                 column=0, left=left_edge, right=boundary)
    right_lines = _baseline_lines([box for box in boxes if box[0] >= boundary],
                                  column=1, left=boundary, right=right_edge)
    spanning = _baseline_lines([box for box in boxes if box[0] < boundary < box[2]], column=-1)
    return _column_reading_order(spanning, left_lines + right_lines)


def _baseline_lines(boxes, *, column=0, left=0, right=None):
    """Join title fragments and their page only inside one established column."""
    rows = []
    for x0, y0, x1, y1, text, score in sorted(boxes, key=lambda box: ((box[1] + box[3]) / 2, box[0])):
        middle, height = (y0 + y1) / 2, max(y1 - y0, 1)
        match = next((row for row in reversed(rows[-3:]) if abs(row[0] - middle) <= max(row[1], height) * .48), None)
        if match is None:
            rows.append([middle, height, [(x0, text, score, x1, y0, y1)]])
        else:
            match[2].append((x0, text, score, x1, y0, y1))
            match[1] = max(match[1], height)
    return [_Line(" ".join(part[1] for part in sorted(parts)), min(part[0] for part in parts), middle, height, min(part[2] for part in parts), [(int(match.group(1)), part[0]) for part in parts if (match := _NUM.match(part[1]))], column, left, right,
                  (min(part[0] for part in parts), min(part[4] for part in parts),
                   max(part[3] for part in parts), max(part[5] for part in parts))) for middle, height, parts in rows]


def _clean(text):
    text = re.sub(r"[.．·…⋯_](?:\s*[.．·…⋯_])+", " ", text)
    text = re.sub(r"[.．·…⋯_]\s*$", "", text).strip()
    text = re.sub(r"(?<=[\u3400-\u9fff])\s+(?=[\u3400-\u9fff])", "", text)
    return re.sub(r"\s+", " ", text)


def _normal(text):
    return re.sub(r"[^\w\u3400-\u9fff]", "", text).casefold()


def _heading_number(text):
    """Read the chapter/section numerals already supported by recognition."""
    if text.isdecimal():
        return int(text)
    digits = dict(zip("零〇一二三四五六七八九", (0, 0, 1, 2, 3, 4, 5, 6, 7, 8, 9)))
    if all(char in digits for char in text):
        return int("".join(str(digits[char]) for char in text))
    if all(char in digits or char in "十百" for char in text):
        total, value = 0, 0
        for char in text:
            if char in "十百":
                total += (value or 1) * {"十": 10, "百": 100}[char]
                value = 0
            else:
                value = digits[char]
        return total + value
    words = "one two three four five six seven eight nine ten".split()
    if text.casefold() in words:
        return words.index(text.casefold()) + 1
    if not re.fullmatch(r"[ivxlcdm]+", text, re.I):
        return None
    total, previous = 0, 0
    for char in reversed(text.upper()):
        value = {"I": 1, "V": 5, "X": 10, "L": 50, "C": 100, "D": 500, "M": 1000}[char]
        total += -value if value < previous else value
        previous = max(previous, value)
    return total


_TITLE_NUMERAL = r"[\d一二三四五六七八九十百零〇]+"
_NUMBER_END_DOT = re.compile(r"^((?:§\s*)?\d+(?:\s*[.．]\s*\d+)+)[.．](?:\s+(?=\S)|(?=[\u3400-\u9fff]))")
_TITLE_PREFIX = re.compile(rf"^(?:第\s*{_TITLE_NUMERAL}\s*(?:小节|章|节|篇|部|卷)|"
                        rf"(?:chapter|part)\s+(?:[\divxlcdm]+|one|two|three|four|five|six|seven|eight|nine|ten)\b|"
                        rf"(?:section\s+|sec\.\s*)\d+(?:\s*[.．]\s*\d+)*(?![\d.．])|"
                        rf"§?\s*\d+(?:\s*[.．]\s*\d+)+(?![\d.．])|§\s*\d+(?![\d.．])|\d+(?=\s|$)|"
                        rf"[一二三四五六七八九十百]+[、．]|[（(][一二三四五六七八九十百]+[）)])", re.I)


def _spaced_generated_title(title):
    if match := _TITLE_PREFIX.match(title):
        label = match[0].lstrip("§").strip()
        if re.match(r"^(?:chapter|part|section)\b|^sec\.", label, re.I):
            label = re.sub(r"\s+", " ", label)
        else:
            label = re.sub(r"\s+", "", label)
        return (label + " " + title[match.end():].strip()).rstrip()
    return title


def _section_label(title, chapter):
    """Return a reliable direct-section number and its unnumbered title."""
    numbered = re.sub(r"^(?:section\s+|sec\.\s*)", "", title, flags=re.I)
    match = re.match(r"^(\d+(?:[.．]\d+)*)(?:\s+|[.．]\s*|$)(.*)$", numbered)
    if match:
        parts = re.split(r"[.．]", match[1])
        if len(parts) == 1:
            return int(parts[0]), match[2]
        if len(parts) == 2 and int(parts[0]) == chapter:
            return int(parts[1]), match[2]
        return None, None
    match = re.match(rf"^(?:第\s*({_TITLE_NUMERAL})\s*节|([一二三四五六七八九十百]+)[、．])\s*(.*)$", title)
    if match:
        return _heading_number(match[1] or match[2]), match[3]
    return None, None


def section_titles(draft, style="chapter_section", *, source_titles=None):
    """Return automatic-draft title choices without changing its other evidence.

    ``section`` uses a chapter-local ``1. Title``; ``preserve`` keeps the
    recognized labels and only applies the existing spacing/section-sign rule.
    Sources must follow the current entry order; the editor tracks them by entry
    identity so moving, deleting or editing an entry cannot reuse another title.
    Imported/manual drafts have no automatic sources and remain verbatim.
    """
    if style not in ("chapter_section", "section", "preserve"):
        raise BookmarkError("请选择章.节编号、节编号或保持识别编号。")
    sources = draft.source_titles if source_titles is None else source_titles
    if sources is None:
        return [entry.title for entry in draft.entries]
    if len(sources) != len(draft.entries) or any(not isinstance(title, str) for title in sources):
        raise BookmarkError("原始标题与当前目录条目不一致，请重新识别后再选择编号方式。")
    titles = []
    for entry, title in zip(draft.entries, sources):
        if style == "chapter_section" and entry.level > 1:
            # A final separator in "1.2. Title" is distinct from the dots in
            # the section number and from punctuation in the title itself.
            title = _NUMBER_END_DOT.sub(r"\1 ", title, count=1)
        titles.append(_spaced_generated_title(title))
    if style == "preserve":
        return titles
    chapter, chapter_level, sequence, reserved = None, 0, 0, set()
    for index, (entry, title) in enumerate(zip(draft.entries, titles)):
        chinese = re.match(rf"^第\s*({_TITLE_NUMERAL})\s*章", title)
        english = _CHAPTER.match(title) if re.match(r"^chapter\b", title, re.I) else None
        if chinese or english:
            chapter = _heading_number(chinese[1] if chinese else english[0].split()[1])
            chapter_level, sequence, reserved = entry.level, 0, set()
            for following, source in zip(draft.entries[index + 1:], titles[index + 1:]):
                if following.level <= chapter_level:
                    break
                if following.level == chapter_level + 1:
                    number, _ = _section_label(source, chapter)
                    if number is not None:
                        reserved.add(number)
        elif entry.level <= chapter_level or _PART.match(title) or _ROOT.match(title) or _FRONT.match(title) or _LEVEL_ROOT.match(title):
            chapter = None
        elif chapter is not None and entry.level == chapter_level + 1:
            number, body = _section_label(title, chapter)
            if number is None:
                # Ambiguous labels and explicit deeper numbering are retained.
                if _TITLE_PREFIX.match(title) or _level(title) != 1:
                    continue
                number, body = sequence + 1, title
                while number in reserved:
                    number += 1
            sequence = max(sequence, number)
            label = f"{chapter}.{number}" if style == "chapter_section" else f"{number}."
            titles[index] = (label + " " + body).rstrip()
    return titles


def _format_generated_titles(draft):
    """Format automatic titles after page evidence, leaving imported titles alone."""
    numeral, prefix = _TITLE_NUMERAL, _TITLE_PREFIX
    if draft.source_titles is None:
        draft.source_titles = [entry.title for entry in draft.entries]

    def section_number(title, chapter):
        numbered = re.sub(r"^(?:section\s+|sec\.\s*)", "", title, flags=re.I)
        match = re.match(r"^(\d+)(?:[.．](\d+))?(?=\s|$)", numbered)
        if match:
            return int(match[2]) if match[2] and int(match[1]) == chapter else (int(match[1]) if not match[2] else None)
        match = re.match(rf"^(?:第\s*({numeral})\s*节|([一二三四五六七八九十百]+)[、．])", title)
        return _heading_number(match[1] or match[2]) if match else None

    for entry in draft.entries:
        entry.title = _spaced_generated_title(entry.title)

    chapter, chapter_level, sequence, reserved = None, 0, 0, set()
    for index, entry in enumerate(draft.entries):
        match = re.match(rf"^第\s*({numeral})\s*章", entry.title)
        english = _CHAPTER.match(entry.title) if re.match(r"^chapter\b", entry.title, re.I) else None
        if match or english:
            chapter = _heading_number(match[1] if match else english[0].split()[1])
            chapter_level, sequence, reserved = entry.level, 0, set()
            # Reserve existing numbers even when they appear after a missing one.
            for following in draft.entries[index + 1:]:
                if following.level <= chapter_level:
                    break
                if following.level == chapter_level + 1:
                    number = section_number(following.title, chapter)
                    if number is not None:
                        reserved.add(number)
        elif entry.level <= chapter_level or _PART.match(entry.title) or _ROOT.match(entry.title) or _FRONT.match(entry.title) or _LEVEL_ROOT.match(entry.title):
            chapter = None
        elif chapter is not None and entry.level == chapter_level + 1:
            number = section_number(entry.title, chapter)
            if number is not None:
                sequence = max(sequence, number)
            elif not prefix.match(entry.title) and _level(entry.title) == 1:
                sequence += 1
                while sequence in reserved:
                    sequence += 1
                entry.title = f"{chapter}.{sequence} {entry.title}"
                entry.note += " 根据章内顺序补充节编号，请核对。"
    return draft


def _level(title):
    if _CHAPTER.match(title) or _FRONT.match(title) or _ROOT.match(title) or _LEVEL_ROOT.match(title):
        return 1
    if re.match(r"^(?:subsection\b|subsec\.|第\s*[\d一二三四五六七八九十百]+\s*小节|[（(][一二三四五六七八九十百]+[）)])", title, re.I):
        return 3
    numbered = re.match(r"^(?:[§S]|section\s+|sec\.\s*)?\s*(\d+(?:\s*[.．]\s*\d+)+)", title, re.I)
    if numbered:
        return min(len(re.split(r"[.．]", numbered.group(1))), 5)
    appendix_number = re.match(r"^[A-Z]((?:[.．]\s*\d+)+)(?:\s|[.．、:]|$)", title)
    if appendix_number:
        return min(appendix_number.group(1).count(".") + appendix_number.group(1).count("．") + 1, 5)
    if re.match(r"^(?:§\s*\d+|第\s*[\d一二三四五六七八九十百]+\s*节|section\b|sec\.|[一二三四五六七八九十百]+[、．])", title, re.I):
        return 2
    return 1


def _hierarchy(parts, layout):
    """Use heading roles across pages; indentation is only a reviewable hint."""
    # Compare indentation only within one page/column and chapter; the semantic
    # chapter context still continues across columns and directory page breaks.
    groups, bases, anchor = [], {}, 0
    for (title, _, _, _), (page, x) in zip(parts, layout):
        if _CHAPTER.match(title) or _FRONT.match(title) or _ROOT.match(title) or _LEVEL_ROOT.match(title):
            anchor += 1
        key = (page, anchor)
        groups.append(key)
        if not (_CHAPTER.match(title) or _FRONT.match(title) or _ROOT.match(title) or _LEVEL_ROOT.match(title)):
            bases[key] = min(bases.get(key, x), x)
    # An isolated bibliography keeps its book-level role. Repeated lists inside
    # different chapters provide stronger evidence for a chapter bibliography.
    chapters = set()
    owner = None
    chapter_refs = set()
    last_chapter = -1
    for i, (title, _, _, _) in enumerate(parts):
        if _CHAPTER.match(title) and not _PART.match(title):
            owner = last_chapter = i
        elif re.fullmatch(r"参考文献|references|bibliography", title.strip(), re.I) and owner is not None:
            chapter_refs.add(i)
            chapters.add(owner)
        elif _FRONT.match(title) or _ROOT.match(title):
            owner = None
    interior_refs = {i for i in chapter_refs if i < last_chapter} if len(chapters) >= 2 else set()
    result, previous, part, parent = [], 0, False, None
    for i, ((title, _, _, _), (_, x), group) in enumerate(zip(parts, layout, groups)):
        local, note = _level(title), ""
        if _PART.match(title):
            level, part, parent = 1, True, None
        elif _CHAPTER.match(title):
            level = 2 if part else 1
            parent = level
        elif i in interior_refs and parent is not None:
            level = parent + 1
            note = "不同章节重复出现参考文献，按章内条目处理，请核对。"
        elif _FRONT.match(title) or _ROOT.match(title) or _LEVEL_ROOT.match(title):
            level, part = 1, False
            parent = 1 if re.match(r"^(?:附录|appendix\b)", title, re.I) else None
        elif local > 1:
            level = local + (parent - 1 if parent is not None else int(part))
        elif parent is not None:
            level = parent + 1
            note = "根据最近的章/附录推断为子目录，请核对层级。"
            if x - bases.get(group, x) >= .035:
                level += 1
                note = "根据章内较深缩进推断为小节，请核对层级。"
        elif part:
            level = 2
            note = "根据最近的篇/部推断为子目录，请核对层级。"
        else:
            level = 1
        level = min(level, 5)
        if level > previous + 1:
            level = previous + 1
            note = "未识别到完整上级标题，已避免层级跳级；请核对层级。"
        result.append((level, note))
        previous = level
    return result


def _parse(lines, *, layout=None, sources=None):
    from pymupdf import Rect

    parsed = []
    pending = ""
    pending_x = None
    pending_rect = None
    pending_line = None
    column = None
    for index, line in enumerate(lines):
        if line.column != column:
            pending, pending_x, pending_rect, column = "", None, None, line.column
        if pending_line is not None and line.y - pending_line.y > max(line.height, pending_line.height) * 2:
            pending = ""
        raw = line.text.strip()
        # A detected label alone is not a title followed by a terminal page.
        if _BARE_SECTION.fullmatch(raw):
            pending, pending_x, pending_rect, pending_line = _clean(raw), line.x, line.rect, line
            continue
        heading = _CHAPTER.match(raw)
        if (layout is not None and line.column == -1 and heading and raw[heading.end():].strip()
                and not _PAGE.match(raw) and index+1 < len(lines) and lines[index+1].column != -1):
            parsed.append((_clean(raw), None, line.score, ""))
            layout.append((line.column, line.x, line.left, line.right))
            if sources is not None:
                sources.append(line.rect)
            pending = ""
            continue
        if heading and not raw[heading.end():].strip():
            pending, pending_x = _clean(raw), line.x
            pending_rect = line.rect
            pending_line = line
            continue
        match = _PAGE.match(raw)
        if not match:
            labelled = heading or re.match(r"^[§S]?\s*\d+[.．]\d+", raw)
            # An unnumbered wrap must reach well into its own confirmed column
            # and have a close, aligned continuation with an actual printed page.
            following = lines[index+1] if index+1 < len(lines) else None
            # A chapter name can end in leaders even when its page number is
            # missing from the text layer. Keep both lines and their geometry.
            if pending and _CHAPTER.fullmatch(pending) and not labelled and _level(raw) == 1:
                height = max(line.height, pending_line.height)
                leaders = re.search(r"[.．·…⋯_](?:\s*[.．·…⋯_]){2,}\s*$", raw)
                next_section = (following is not None and following.column == line.column
                                and _level(following.text.strip()) > 1)
                name = _clean(raw)
                if (name and any(c.isalpha() for c in name) and not _ROOT.match(name)
                        and not _FRONT.match(name) and not _LEVEL_ROOT.match(name)
                        and 0 < line.y - pending_line.y <= 2 * height
                        and abs(line.x - pending_x) <= 2 * height and (leaders or next_section)):
                    parsed.append((pending + " " + name, None, min(line.score, pending_line.score), ""))
                    if layout is not None:
                        layout.append((line.column, pending_x, line.left, line.right))
                    if sources is not None:
                        sources.append(tuple(Rect(pending_rect) | Rect(line.rect))
                                       if pending_rect is not None and line.rect is not None else None)
                    pending = ""
                    continue
            wrapped = (following is not None and line.right is not None and line.rect and
                       following.column == line.column and 0 < following.y-line.y <= 1.7*line.height and
                       abs(line.x-following.x) <= 1.5*line.height and
                       line.rect[2]-line.x >= .58*(line.right-line.left) and
                       _PAGE.match(following.text.strip()) and not _ROOT.match(raw) and
                       not _FRONT.match(raw) and not _LEVEL_ROOT.match(raw))
            if (labelled or wrapped) and not re.search(r"[.．·…⋯_](?:\s*[.．·…⋯_]){2}", raw):
                if pending and wrapped and not labelled:
                    pending += " " + _clean(raw)
                    pending_rect = tuple(Rect(pending_rect) | Rect(line.rect)) if pending_rect else None
                    pending_line = line
                    continue
                pending = _clean(raw)
                pending_x = line.x
                pending_rect = line.rect
                pending_line = line
            else:
                pending = ""
            continue
        title = _clean(match.group(1))
        if not title or _normal(title) in {"目录", "contents", "tableofcontents"} or _NUM.match(title) or _BARE_SECTION.fullmatch(title):
            continue
        x = line.x
        rect = line.rect
        label_only = _CHAPTER.fullmatch(pending) or _BARE_SECTION.fullmatch(pending)
        independent = not label_only and (_ROOT.fullmatch(title) or _FRONT.fullmatch(title)
                                           or _LEVEL_ROOT.fullmatch(title))
        if pending and not (_CHAPTER.match(title) or independent or re.match(r"^[§S]?\s*\d+[.．]\d+", title)):
            title = pending + " " + title
            x = pending_x
            rect = (tuple(Rect(pending_rect) | Rect(rect))
                    if pending_rect is not None and rect is not None else None)
        pending = ""
        page_text = match.group(2)
        printed = int(page_text) if page_text.isdecimal() and int(page_text) > 0 else None
        parsed.append((title, printed, line.score, page_text))
        if layout is not None:
            layout.append((line.column, x, line.left, line.right))
        if sources is not None:
            sources.append(rect)
    return parsed


def _looks_toc(lines, parsed):
    header = any(_normal(line.text) in {"目录", "目", "contents", "tableofcontents"} for line in lines)
    numbered = sum(bool(_CHAPTER.match(title) or re.match(r"^[§S]?\s*\d+[.．]\d+", title)) for title, _, _, _ in parsed)
    return (header and len(parsed) >= 2) or (len(parsed) >= 5 and numbered >= 3)


def _toc_continues(lines, parsed):
    numbered = sum(bool(_CHAPTER.match(title) or re.match(r"^[§S]?\s*\d+[.．]\d+", title))
                   for title, _, _, _ in parsed)
    return bool(parsed) and (numbered >= 2 or any(_ROOT.match(title) for title, _, _, _ in parsed)
                             or _looks_toc(lines, parsed))


def suggest_toc_pages(pdf_path, column_mode, cancel, *, first_heading=False):
    """Suggest a bounded run of printed contents pages from text, without loading OCR."""
    import pymupdf
    pages = []
    with pymupdf.open(pdf_path) as doc:
        if doc.needs_pass:
            return []
        for number in range(1, min(doc.page_count, 39) + 1):
            _cancelled(cancel)
            if number > (pages[0] + 14 if pages else 25):
                break
            page = doc[number - 1]
            words = page.get_text("words")
            if first_heading and not any(_normal(w[4]) in {"目", "目录", "contents", "tableofcontents"} for w in words):
                continue
            boxes = [(x0, y0, x1, y1, word, 1.) for x0, y0, x1, y1, word, *_ in words]
            lines = _group_boxes(boxes, column_mode=column_mode, page_width=page.rect.width) if boxes else []
            parsed = _parse(lines)
            if first_heading:
                if len(parsed) >= 2 and any(_normal(line.text) in {"目录", "contents", "tableofcontents"} for line in lines):
                    return [number]
                continue
            looks_like_contents = _toc_continues(lines, parsed) if pages else _looks_toc(lines, parsed)
            if looks_like_contents:
                pages.append(number)
            elif pages:
                break
    return pages


def _title_crop(image, line):
    """Find a repeated pixel dot leader without guessing the title width."""
    import cv2

    height = line.height
    crop = image[max(0, int(line.y - height / 2) - 5):int(line.y + height / 2) + 5,
                 max(0, int(line.x) - 5):int(line.right) if line.right is not None else image.shape[1]]
    if not crop.size:
        return None
    _, ink = cv2.threshold(cv2.cvtColor(crop, cv2.COLOR_RGB2GRAY), 0, 255,
                          cv2.THRESH_BINARY_INV | cv2.THRESH_OTSU)
    _, _, stats, centers = cv2.connectedComponentsWithStats(ink, 8)
    dots = sorted([(stat, center) for stat, center in zip(stats[1:], centers[1:])
                   if stat[2] <= height * .2 and stat[3] <= height * .2
                   and 2 <= stat[4] <= height * height * .04], key=lambda item: item[0][0])
    runs, run = [], []
    for dot in dots:
        if run and not (abs(dot[1][1] - run[-1][1][1]) < height * .15
                        and 0 < dot[1][0] - run[-1][1][0] < height * .7):
            if len(run) >= 6:
                runs.append(run)
            run = []
        run.append(dot)
    if len(run) >= 6:
        runs.append(run)
    end = int(max(runs, key=len)[0][0][0]) - 1 if runs else 0
    return crop[:, :end] if end > height else None


def _ocr_label(text):
    match = _CHAPTER.match(text) or re.match(
        r"^(?:[§S]?\s*\d+(?:\s*[.．]\s*\d+)*|"
        r"第\s*[\d一二三四五六七八九十百零〇]+\s*(?:小节|节)|"
        r"(?:section|subsection|sec\.)\s*\d+(?:\s*[.．]\s*\d+)*|"
        r"[一二三四五六七八九十百]+[、．]|[（(][一二三四五六七八九十百]+[）)])", text, re.I)
    if match:
        return re.sub(r"^[§S](?=\s*\d)|\s+", "", match[0]).replace("．", ".").casefold()


def _recognize_crops(engine, crops, cancel, *, rotate=False):
    """Bound retries to small batches; one inference itself is not interruptible.

    Preserve positional correspondence even if a batch has no readings. This
    prevents the next batch's title/page from being assigned to the wrong row.
    """
    texts, scores = [], []
    for start in range(0, len(crops), _OCR_BATCH_SIZE):
        _cancelled(cancel)
        batch = crops[start:start + _OCR_BATCH_SIZE]
        with _timed_phase("refinement_seconds"):
            if rotate:
                batch, _ = engine.cls_and_rotate(batch)
                _cancelled(cancel)
            result = engine.recognize_txt(batch)
            _metric_count("refinement_batches")
        _cancelled(cancel)
        count = min(len(batch), len(result.txts), len(result.scores)) if (
            result.txts is not None and result.scores is not None) else 0
        texts.extend(list(result.txts[:count]) if count else [])
        scores.extend(list(result.scores[:count]) if count else [])
        texts.extend([""] * (len(batch) - count))
        scores.extend([0.0] * (len(batch) - count))
    return texts, scores


def _scan_pixels(pix):
    """Borrow the rendered page for this pass only; never store the view."""
    import numpy as np

    data = pix.samples_mv if hasattr(pix, "samples_mv") else pix.samples
    return np.frombuffer(data, dtype=np.uint8).reshape(pix.height, pix.width, pix.n)


def _refine_ocr_titles(pix, lines, engine, cancel):
    """Re-read image-backed short titles, retaining the original page numbers."""
    from difflib import SequenceMatcher

    image = _scan_pixels(pix)
    candidates = []
    for line in lines:
        _cancelled(cancel)
        parsed = _parse([line])
        if parsed and (crop := _title_crop(image, line)) is not None:
            candidates.append((line, parsed[0][0], _PAGE.match(line.text)[2], crop))
    if not candidates:
        return
    texts, scores = _recognize_crops(engine, [item[3] for item in candidates], cancel, rotate=True)
    for (line, old_title, page, _), text, score in zip(candidates, texts, scores):
        title = _clean(text)
        old_key, key = _normal(old_title), _normal(title)
        old_label = _ocr_label(old_title)
        if old_label is not None and _ocr_label(title) != old_label:
            continue
        if (title and not _NUM.match(title) and len(key) >= len(old_key)
                and score >= max(.92, line.score) and SequenceMatcher(None, old_key, key).ratio() >= .7):
            line.text = f"{title} {page}"


def _same_ocr_entry(original, candidate):
    """An extra OCR pass must agree with existing text, labels, and page ink."""
    from difflib import SequenceMatcher

    parsed = _parse([candidate])
    number = _NUM.match(re.sub(r"[.．·…⋯_]", " ", original.text))
    if number:
        return bool(parsed) and parsed[0][1] == int(number[1])
    label = _ocr_label(original.text)
    if label is not None and _ocr_label(candidate.text) != label:
        return False
    old = _normal(_clean(original.text))
    new = _normal(parsed[0][0] if parsed else _clean(candidate.text))
    return bool(old and new) and (SequenceMatcher(None, old, new).ratio() >= .7 or old in new or new in old)


def _merge_ocr_lines(original, additional):
    """Keep complete original rows; add independently detected missing rows."""
    result = list(original)
    for line in additional:
        match = min((old for old in result if abs(old.y - line.y) <= max(old.height, line.height) * .6),
                    key=lambda old: abs(old.y - line.y), default=None)
        if match is None:
            result.append(line)
        elif (not _parse([match]) and _same_ocr_entry(match, line)
              and (_parse([line]) or len(_normal(line.text)) > len(_normal(match.text)))):
            line.score = min(match.score, line.score)
            result[result.index(match)] = line
    return sorted(result, key=lambda line: line.y)


def _recover_ocr_rows(image, lines, engine, cancel):
    """Retry incomplete column rows without inventing a page or changing labels."""
    import cv2

    missing = [line for line in lines if line.right is not None and not _parse([line])]
    crops = [image[max(0, int(line.y - line.height * .8)):int(line.y + line.height * .8),
                   max(0, int(line.left) - 5):int(line.right)] for line in missing]
    if not crops:
        return
    texts, scores = _recognize_crops(engine, crops, cancel)
    for line, crop, text, score in zip(missing, crops, texts, scores):
        _cancelled(cancel)
        candidate = _Line(str(text), line.x, line.y, line.height, float(score),
                          column=line.column, left=line.left, right=line.right)
        if not _parse([candidate]) or score < .7 or not _same_ocr_entry(line, candidate):
            continue
        # A number-only detection has no title position. Recover its ink start
        # from this same row, otherwise it would look like a deeply nested item.
        _, ink = cv2.threshold(cv2.cvtColor(crop, cv2.COLOR_RGB2GRAY), 0, 255,
                              cv2.THRESH_BINARY_INV | cv2.THRESH_OTSU)
        _, _, stats, _ = cv2.connectedComponentsWithStats(ink, 8)
        starts = [stat[0] for stat in stats[1:] if stat[3] >= line.height * .25 and stat[4] >= 3]
        if starts:
            candidate.x = float(max(0, int(line.left) - 5) + min(starts))
        candidate.score = min(line.score, candidate.score)
        candidate.rect = (candidate.x, max(0, line.y - line.height * .8),
                          min(image.shape[1], line.right), min(image.shape[0], line.y + line.height * .8))
        lines[lines.index(line)] = candidate


def _recover_leader_rows(pix, lines, engine, cancel):
    """Read title/page ink separately where a long dotted leader joins them.

    Dot components locate actual rows, including rows missed by text detection.
    Existing column boundaries and complete readings are retained; no page or
    heading is supplied from numbering order or another row.
    """
    import cv2
    import numpy as np
    from difflib import SequenceMatcher
    from pymupdf import Rect

    _cancelled(cancel)
    if not lines:
        return lines
    heights = sorted(line.height for line in lines)
    height = heights[len(heights) // 2]
    image = _scan_pixels(pix)
    _, ink = cv2.threshold(cv2.cvtColor(image, cv2.COLOR_RGB2GRAY), 0, 255,
                          cv2.THRESH_BINARY_INV | cv2.THRESH_OTSU)
    _, labels, stats, _ = cv2.connectedComponentsWithStats(ink, 8)
    dots = [index for index, box in enumerate(stats[1:], 1)
            if box[2] <= height * .25 and box[3] <= height * .25 and 2 <= box[4] <= height * height * .06]
    if not dots:
        return lines
    mask = np.isin(labels, dots).astype(np.uint8) * 255
    closed = cv2.morphologyEx(mask, cv2.MORPH_CLOSE,
                             np.ones((max(1, int(height * .12)), max(3, int(height * .7))), np.uint8))
    _, _, runs, _ = cv2.connectedComponentsWithStats(closed, 8)
    runs = [box for box in runs[1:] if box[2] >= height * 3 and box[3] < height * .5]
    bounds = sorted({(line.column, line.left, line.right) for line in lines if line.right is not None})
    if not bounds:
        bounds = [(0, 0, pix.width)]
    candidates, crops = [], []

    def trim(x0, y0, x1, y1):
        x0, y0 = max(0, int(x0)), max(0, int(y0))
        x1, y1 = min(pix.width, int(x1)), min(pix.height, int(y1))
        _, _, components, _ = cv2.connectedComponentsWithStats(ink[y0:y1, x0:x1], 8)
        glyphs = [box for box in components[1:]
                  if (box[3] >= height * .25 or box[2] >= height * .35) and box[4] >= 3]
        if not glyphs:
            return None
        a, b = min(box[0] for box in glyphs), min(box[1] for box in glyphs)
        c, d = max(box[0] + box[2] for box in glyphs), max(box[1] + box[3] for box in glyphs)
        pad = max(2, int(height * .12))
        rect = (max(x0, x0 + a - pad), max(y0, y0 + b - pad),
                min(x1, x0 + c + pad), min(y1, y0 + d + pad))
        return image[rect[1]:rect[3], rect[0]:rect[2]], rect

    for column, left, right in bounds:
        column_runs = [box for box in runs if left <= box[0] and box[0] + box[2] <= right]
        # Two independent leaders on one baseline need established columns.
        column_runs = sorted((box for box in column_runs if not any(
            other is not box and abs(float(other[1]) - float(box[1])) < height * .5
            for other in column_runs)), key=lambda box: box[1])
        for index, box in enumerate(column_runs):
            _cancelled(cancel)
            x, y, width, run_height = map(int, box[:4])
            center = y + run_height / 2
            y0 = max(center - height, (float(column_runs[index - 1][1]) + center) / 2 if index else center - height * .8)
            y1 = min(center + height, (float(column_runs[index + 1][1]) + center) / 2 if index + 1 < len(column_runs) else center + height * .8)
            title = trim(left, y0, x + height * .35, y1)
            page = trim(x + width - height * .15, y0, right, y1)
            if title is not None and page is not None:
                candidates.append((column, left, right, title[1], page[1]))
                crops.extend((title[0], page[0]))
    if not crops:
        return lines
    texts, scores = _recognize_crops(engine, crops, cancel)
    recovered = []
    pairs = zip(candidates, zip(texts[::2], texts[1::2]), zip(scores[::2], scores[1::2]))
    for (column, left, right, title_rect, page_rect), texts, scores in pairs:
        title, page = (_clean(str(text)) for text in texts)
        score = min(map(float, scores))
        if score < .8 or not re.fullmatch(r"\d{1,5}|[ivxlcdmIVXLCDM]{1,10}", page):
            continue
        rect = tuple(Rect(title_rect) | Rect(page_rect))
        line = _Line(f"{title} {page}", title_rect[0], (rect[1] + rect[3]) / 2,
                     rect[3] - rect[1], score, column=column, left=left, right=right, rect=rect)
        if _parse([line]):
            recovered.append(line)
    if not recovered:
        return lines
    combined = []
    for column, _, _ in bounds:
        original = [line for line in lines if line.column == column]
        additional = [line for line in recovered if line.column == column]
        for line in additional:
            old = min((row for row in original if abs(row.y - line.y) <= max(row.height, line.height) * .6),
                      key=lambda row: abs(row.y - line.y), default=None)
            parsed = _parse([old]) if old is not None else []
            current = _parse([line])[0]
            old_key = _normal(parsed[0][0]) if parsed else ""
            key = _normal(current[0])
            # A reliable same-image reread can repair a low-score full row,
            # but must agree on its label and page, retaining the confidence cap.
            if (parsed and old.score < .8 and line.score >= .92 and parsed[0][1] == current[1]
                    and _ocr_label(parsed[0][0]) == _ocr_label(current[0])
                    and not (key != old_key and key in old_key)
                    and SequenceMatcher(None, old_key, key).ratio() >= .85):
                line.score = min(old.score, line.score)
                line.x, line.y, line.height, line.rect = old.x, old.y, old.height, old.rect
                original[original.index(old)] = line
        combined.extend(_merge_ocr_lines(original, additional))
    columns = {column for column, _, _ in bounds}
    spanning = [line for line in lines if line.column not in columns]
    return _column_reading_order(spanning, combined)


def _merged_column_probe(lines, pix):
    """Return a clear central gutter and rows with two printed page numbers."""
    import numpy as np

    leader_page = re.compile(r"(?:[.．·…⋯_]\s*){2,}(\d{1,5})(?!\d)")
    evidence = []
    for line in lines:
        matches = list(leader_page.finditer(line.text))
        if len(matches) == 2 and not line.text[matches[1].end():].strip():
            middle = line.text[matches[0].end():matches[1].start()]
            if re.search(r"[A-Za-z\u3400-\u9fff]", middle):
                evidence.append((line, int(matches[0][1]), int(matches[1][1])))
    if len(evidence) < 2:
        return None
    pixels = _scan_pixels(pix)
    width = pixels.shape[1]
    start, end = int(width*.28), int(width*.72)
    if end <= start:
        return None
    # Sample the affected rows only. Marginal notes, a spanning header and
    # page shadows outside this band cannot decide reading order.
    ink = np.zeros(end-start, dtype=bool)
    for row, _, _ in evidence:
        top = max(0, int(row.y - row.height*.45))
        bottom = min(pixels.shape[0], int(row.y + row.height*.45) + 1)
        ink |= (pixels[top:bottom:2, start:end, 0] < 155).any(axis=0)
    transitions = np.diff(np.r_[False, ~ink, False].astype(np.int8))
    minimum = max(5, int(width*.01))
    gaps = [(int(a), int(b)) for a, b in zip(np.where(transitions==1)[0], np.where(transitions==-1)[0])
            if b-a >= minimum]
    if not gaps:
        return None
    a, b = min(gaps, key=lambda pair: abs(start + sum(pair)/2 - width/2))
    return start + (a+b)/2, evidence


def _folio_order(parsed):
    pages = [page for _, page, _, _ in parsed if page is not None]
    return pages, sum(a > b for a, b in zip(pages, pages[1:]))


def _inverted_toc(pix, lines, cancel, column_mode, split):
    """Fix a page scanned upside down without changing its PDF or evidence coordinates."""
    # Per-word classification can make words legible but leave chapter numbers
    # where the page numbers should be. Keep a coherent reading order intact.
    current, reversals = _folio_order(_parse(lines))
    if len(current) >= 3 and reversals * 2 < len(current):
        return None
    _cancelled(cancel)
    from pymupdf import Pixmap

    w, h = pix.width, pix.height
    turned = Pixmap(pix.colorspace, w, h, _scan_pixels(pix)[::-1, ::-1].tobytes(), pix.alpha)
    other = _ocr_lines(turned, cancel, column_mode=column_mode,
                       split=w - split if split is not None else None, try_turn=False)
    pages, reversals = _folio_order(_parse(other))
    if len(pages) < max(3, len(current)) or pages[0] == pages[-1] or reversals:
        return None
    for line in other:
        if line.rect:
            x0, y0, x1, y1 = line.rect
            line.rect = (w - x1, h - y1, w - x0, h - y0)
    return other


def _ocr_lines(pix, cancel=None, *, column_mode="auto", split=None, try_turn=True):
    """Compare TOC orientations; long leaders can fool the angle classifier."""
    engine = _engine()
    original_cls = engine.use_cls
    image = pix.tobytes("png")
    identical = False

    def recognize(use_cls, crop=None, *, start=0, column=0, left=0, right=None):
        nonlocal identical
        _cancelled(cancel)
        output = engine(image if crop is None else crop, use_cls=use_cls)
        identical = getattr(engine, "same_orientation", False) is True
        _metric_count("ocr_calls")
        if output.boxes is None:
            return []
        # A failed classifier or recognizer can return detection boxes alone.
        if getattr(output, "txts", None) is None:
            return None
        boxes = [
            (float(min(box[:, 0])) + start, float(min(box[:, 1])), float(max(box[:, 0])) + start,
             float(max(box[:, 1])), str(text), float(score))
            for box, text, score in zip(output.boxes, output.txts, output.scores)
        ]
        if crop is None:
            return (_group_boxes(boxes) if column_mode == "auto" and split is None else
                    _group_boxes(boxes, column_mode=column_mode, page_width=pix.width, split=split))
        return _baseline_lines(boxes, column=column, left=left, right=right)

    def quality(lines):
        parsed = _parse(lines)
        return len(parsed), sum(score for _, _, score, _ in parsed), -_folio_order(parsed)[1]

    def best_orientation(classified, **region):
        if classified and identical:
            _cancelled(cancel)
            return classified
        upright = recognize(False, **region)
        if classified is None or upright is None:
            if classified or upright:
                return classified or upright
            raise BookmarkError("已检测到文字区域，但未能读出文字。请检查目录页或缩小识别范围。")
        return max(classified, upright, key=quality)

    try:
        lines = recognize(True)
        if lines and try_turn and getattr(engine, "mostly_inverted", False) is True:
            # Check before re-reading columns in the wrong orientation.
            turned = _inverted_toc(pix, lines, cancel, column_mode, split)
            if turned:
                return turned
        leaders = sum(bool(re.search(r"[.．·…⋯](?:\s*[.．·…⋯]){3}", line.text)) for line in lines or ())
        if (lines is None or column_mode == "double" or split is not None
                or _looks_toc(lines, _parse(lines)) or leaders >= 2):
            lines = best_orientation(lines)
            bounds = sorted({(line.column, line.left, line.right) for line in lines if line.right is not None})
            probe = None
            if column_mode == "auto" and split is None and not bounds and leaders >= 2:
                probe = _merged_column_probe(lines, pix)
                if probe:
                    bounds = [(0, 0, probe[0]), (1, probe[0], pix.width)]
            if (column_mode == "double" or split is not None) and len(bounds) != 2:
                boundary = split if split is not None else pix.width / 2
                bounds = [(0, 0, boundary), (1, boundary, pix.width)]
            if len(bounds) == 2:
                pixels = _scan_pixels(pix)
                columns = []
                for column, left, right in bounds:
                    margin = 0 if split is not None else 5
                    start = max(0, int(left) - margin)
                    crop = pixels[:, start:min(pix.width, int(right) + margin)]
                    region = dict(crop=crop, start=start, column=column, left=left, right=right)
                    best = best_orientation(recognize(True, **region), **region)
                    columns.extend(_merge_ocr_lines([line for line in lines if not probe and line.column == column],
                                                    best))
                _recover_ocr_rows(pixels, columns, engine, cancel)
                if probe:
                    # Require independent readings of both printed pages on the
                    # same baseline. Reject ambiguous crops as a whole.
                    pairs = [(line, _parse([line])) for line in columns]
                    matched = {id(old) for old, left_page, right_page in probe[1]
                               if all(any(row.column == col and parsed and parsed[0][1] == number
                                          and abs(row.y-old.y) <= max(row.height, old.height)*.65
                                          for row, parsed in pairs)
                                      for col, number in enumerate((left_page, right_page)))}
                    def retained(old):
                        original = _parse([old])
                        return not original or any(parsed and parsed[0][:2] == original[0][:2]
                            and abs(row.y-old.y) <= max(row.height, old.height)*.65 for row, parsed in pairs)
                    if len(matched) != len(probe[1]) or any(id(old) not in matched and not retained(old) for old in lines):
                        columns = []
                if columns:
                    first = min(line.y for line in columns)
                    spanning = [line for line in lines if line.right is None]
                    if probe:
                        spanning = [line for line in spanning if not _parse([line]) and line.y < first]
                    if split is not None or probe:
                        # Two independently recovered rows supersede an old OCR
                        # box that merged both sides of the user's separator.
                        spanning = [line for line in spanning if not all(any(
                            row.column == column and abs(row.y - line.y) <= max(row.height, line.height) * .6
                            and _parse([row]) for row in columns) for column in (0, 1))]
                    lines = _column_reading_order(spanning, columns)
            _refine_ocr_titles(pix, lines, engine, cancel)
            lines = _recover_leader_rows(pix, lines, engine, cancel)
        return lines
    finally:
        # RapidOCR call options persist on its singleton; keep later pages safe.
        engine.use_cls = original_cls


def _page_regions(value, count):
    """Validate page-local display coordinates without changing caller data."""
    if value is None:
        return {}
    if not isinstance(value, dict):
        raise BookmarkError("目录识别区域须按实际 PDF 页码指定。")
    result = {}
    for number, options in value.items():
        if type(number) is not int or not 1 <= number <= count:
            raise BookmarkError(f"识别区域页码必须在 PDF 的 1–{count} 页之间。")
        if not isinstance(options, dict) or set(options) - {"rect", "split", "mode"}:
            raise BookmarkError("识别区域仅支持 rect、split 和 mode。")
        mode = options.get("mode")
        if "mode" in options and mode not in ("auto", "single", "double"):
            raise BookmarkError("目录栏数须选择自动、单栏或双栏。")
        rect = options.get("rect", (0, 0, 1, 1))
        if (not isinstance(rect, (list, tuple)) or len(rect) != 4
                or any(type(v) not in (int, float) or not 0 <= v <= 1 for v in rect)
                or not (rect[0] < rect[2] and rect[1] < rect[3])):
            raise BookmarkError("识别区域须为 0–1 范围内的有效矩形 [左, 上, 右, 下]。")
        split = options.get("split")
        if "split" in options and (type(split) not in (int, float) or not rect[0] < split < rect[2]):
            raise BookmarkError("人工分栏线须位于识别区域内部，按整页宽度的 0–1 比例指定。")
        result[number] = dict(options)
        if "rect" in options:
            result[number]["rect"] = tuple(rect)
    return result


def _normalized_source(rect, page_rect):
    if rect is None:
        return None
    from pymupdf import Rect

    clipped = Rect(rect) & page_rect
    if clipped.is_empty:
        return None
    return ((clipped.x0 - page_rect.x0) / page_rect.width,
            (clipped.y0 - page_rect.y0) / page_rect.height,
            (clipped.x1 - page_rect.x0) / page_rect.width,
            (clipped.y1 - page_rect.y0) / page_rect.height)


def _embedded_outline(doc, path, cancel=None):
    from bookmark_destinations import existing_point
    if not doc.outline:
        return None
    entries = []
    count = doc.page_count
    xrefs = doc.get_outline_xrefs()
    for index, (level, title, page) in enumerate(doc.get_toc()):
        _cancelled(cancel)
        target = page if 1 <= page <= count else None
        point = existing_point(doc, xrefs[index], target) if target and index < len(xrefs) else None
        entries.append(DraftEntry(level, title, None, target, "待确认", "来自已有 PDF 书签，请检查完整性。",
                                  target_point=point))
    if entries:
        return Draft(path, count, entries, [], None, "已有 PDF 书签", ["已载入原书签，可直接编辑或用 AI 校对。"])


def load_embedded_draft(pdf_path, *, cancel=None):
    """Read only the embedded outline. Absence of bookmarks never starts recognition."""
    import pymupdf
    path = Path(pdf_path).expanduser().absolute()
    _cancelled(cancel)
    with pymupdf.open(path) as doc:
        if not doc.is_pdf or doc.needs_pass or not doc.page_count:
            raise BookmarkError("PDF 为空、无法读取或需要密码。")
        return _embedded_outline(doc, path, cancel)


@_generation_timings
def generate_toc(pdf_path, *, toc_start=None, toc_end=None, offset=None, prefer_existing=False, progress=None, cancel=None, column_mode="auto", page_regions=None, force_ocr_pages=None, session_cache=None, timings=None, quick_open=False):
    """Recognize a reviewable draft without changing the PDF or its caches.

    ``page_regions`` maps actual PDF pages to optional normalized display
    ``rect``, ``split`` and per-page ``mode``. A separator overrides automatic
    layout, but regions never restrict the independent body-page evidence.
    Observed source locations stay in the draft and are not exported to JSON.
    Quick open uses the first heading detected by suggest_toc_pages, without OCR.
    ``force_ocr_pages`` only overrides directory reads on those actual PDF
    pages. Body-page evidence still uses its independent, full-page path.
    ``session_cache`` is optional and never stores edited Draft objects.
    ``timings`` optionally receives current-run wall-clock phases and completed
    counts, including partial work on cancellation/failure. OCR time includes
    refinement inference, while rendering/extraction exclude grouping/parsing;
    these values are not an additive breakdown of total wall-clock time.
    """
    if column_mode not in ("auto", "single", "double"):
        raise BookmarkError("目录栏数须选择自动、单栏或双栏。")
    path = Path(pdf_path).expanduser().absolute()
    if not path.is_file() or path.suffix.lower() != ".pdf":
        raise BookmarkError("请选择可读取的 PDF 文件。")
    report = progress if progress is not None else lambda message: None
    _cancelled(cancel)
    import pymupdf

    with pymupdf.open(path) as doc:
        if not doc.is_pdf or doc.needs_pass or doc.page_count < 1:
            raise BookmarkError("PDF 为空、无法读取或需要密码。")
        count = doc.page_count
        regions = _page_regions(page_regions, count)
        forced = set()
        if force_ocr_pages is not None:
            if not isinstance(force_ocr_pages, (list, tuple, set, frozenset, range)):
                raise BookmarkError("强制 OCR 页须是实际 PDF 页码列表。")
            for number in force_ocr_pages:
                if not 1 <= _integer(number, "强制 OCR 页", positive=True) <= count:
                    raise BookmarkError(f"强制 OCR 页须在 PDF 的 1–{count} 页之间。")
                forced.add(number)
        for value, name in ((toc_start, "目录起始页"), (toc_end, "目录结束页")):
            if value is not None and not 1 <= _integer(value, name, positive=True) <= count:
                raise BookmarkError(f"{name} 必须在 PDF 的 1–{count} 页之间。")
        if toc_end is not None and toc_start is None:
            raise BookmarkError("指定目录结束页时须同时指定起始页。")
        if toc_start is not None and toc_end is not None and toc_end < toc_start:
            raise BookmarkError("目录结束页不能早于起始页。")
        if offset is not None:
            _integer(offset, "固定偏移")
        if prefer_existing:
            existing = _embedded_outline(doc, path, cancel)
            if existing is not None:
                return existing

        cache, methods = {}, set()
        document_identity = pdf_identity(path) if session_cache is not None else None

        def read(number, *, directory=True):
            _cancelled(cancel)
            region = regions.get(number) if directory else None
            forced_ocr = directory and number in forced
            mode = region.get("mode", column_mode) if region else column_mode
            key = (number, tuple(region.get("rect", (0, 0, 1, 1))) if region else None,
                   region.get("split") if region else None, mode, forced_ocr)
            if key in cache:
                _metric_count("local_cache_hits")
            if key not in cache and session_cache is not None:
                saved = session_cache.get("recognition", key, document=document_identity)
                if saved is not None:
                    _metric_count("cache_hits")
                    lines, width, height, method = saved
                    methods.add(method)
                    cache[key] = lines, width, height
                else:
                    _metric_count("cache_misses")
            if key not in cache:
                report(f"读取 PDF 第 {number}/{count} 页……")
                page = doc[number - 1]
                words = []
                if not forced_ocr:
                    with _timed_phase("extraction_seconds"):
                        words = page.get_text("words")
                        _metric_count("extraction_pages")
                clip = page.rect
                split = None
                if region:
                    x0, y0, x1, y1 = region.get("rect", (0, 0, 1, 1))
                    clip = pymupdf.Rect(x0 * page.rect.width, y0 * page.rect.height,
                                        x1 * page.rect.width, y1 * page.rect.height)
                    selected = []
                    for a, b, c, d, text, *_ in words:
                        bounds = pymupdf.Rect(a, b, c, d) * page.rotation_matrix
                        if clip.contains(bounds):
                            selected.append((bounds.x0 - clip.x0, bounds.y0 - clip.y0,
                                             bounds.x1 - clip.x0, bounds.y1 - clip.y0, text))
                    words = selected
                    if "split" in region:
                        split = region["split"] * page.rect.width - clip.x0
                useful = "".join(str(word[4]) for word in words)
                if not forced_ocr and len(useful) >= 8 and useful.count("�") < len(useful) * .1 and not (region and page.rotation):
                    boxes = [(a, b, c, d, str(text), 1.0) for a, b, c, d, text, *_ in words]
                    lines = (_group_boxes(boxes) if mode == "auto" and split is None else
                             _group_boxes(boxes, column_mode=mode, page_width=clip.width, split=split))
                    width, height = page.rect.width, page.rect.height
                    for line in lines:
                        if region:
                            line.x += clip.x0
                            line.y += clip.y0
                            line.left += clip.x0
                            line.numbers = [(number, x + clip.x0) for number, x in line.numbers]
                            if line.right is not None:
                                line.right += clip.x0
                            bounds = (pymupdf.Rect(line.rect) + (clip.x0, clip.y0, clip.x0, clip.y0)
                                      if line.rect is not None else None)
                        else:
                            bounds = pymupdf.Rect(line.rect) * page.rotation_matrix if line.rect is not None else None
                        line.rect = _normalized_source(bounds, page.rect)
                    method = "文字提取"
                    _metric_count("text_pages")
                elif quick_open:
                    return [], page.rect.width, page.rect.height
                else:
                    report(f"本地 OCR：PDF 第 {number}/{count} 页……")
                    scale = min(4.0, 1900 / max(page.rect.width, page.rect.height))
                    with _timed_phase("render_seconds"):
                        pix = page.get_pixmap(matrix=pymupdf.Matrix(scale, scale), alpha=False,
                                              **({"clip": clip} if region else {}))
                    if pix.width < 1 or pix.height < 1:
                        raise BookmarkError("识别区域过小，请扩大后再试。")
                    split_pixels = region["split"] * page.rect.width * scale - pix.x if split is not None else None
                    with _timed_phase("ocr_seconds"):
                        lines = (_ocr_lines(pix, cancel) if mode == "auto" and split_pixels is None else
                                 _ocr_lines(pix, cancel, column_mode=mode, **({"split": split_pixels} if split_pixels is not None else {})))
                        _metric_count("ocr_pages")
                    width, height = pix.width, pix.height
                    for line in lines:
                        bounds = (tuple((value + (pix.x if index % 2 == 0 else pix.y)) / scale
                                        for index, value in enumerate(line.rect)) if line.rect is not None else None)
                        line.rect = _normalized_source(bounds, page.rect)
                        if region:
                            line.x, line.y = (line.x + pix.x) / scale, (line.y + pix.y) / scale
                            line.height /= scale
                            line.left = (line.left + pix.x) / scale
                            line.numbers = [(number, (x + pix.x) / scale) for number, x in line.numbers]
                            if line.right is not None:
                                line.right = (line.right + pix.x) / scale
                    if region:
                        width, height = page.rect.width, page.rect.height
                    method = "本地 OCR"
                _cancelled(cancel)
                methods.add(method)
                cache[key] = (lines, width, height)
                if session_cache is not None:
                    session_cache.put("recognition", key, (lines, width, height, method), document=document_identity)
            return cache[key]

        toc_pages, parts, layout, locations = [], [], [], []
        first = toc_start
        if first is None:
            for number in range(1, min(count, 25) + 1):
                lines, _, _ = read(number)
                parsed = _parse(lines)
                if _looks_toc(lines, parsed):
                    first = number
                    break
        if first is None:
            raise BookmarkError("前 25 页未找到可识别目录。请指定目录起止 PDF 页后再试，或导入已有 toc.json。")
        end = toc_end if toc_end is not None else min(count, first + 14)
        for number in range(first, end + 1):
            lines, width, _ = read(number)
            page_layout, source_rects = [], []
            parsed = _parse(lines, layout=page_layout, sources=source_rects)
            if toc_end is None and number > first and not _toc_continues(lines, parsed):
                break
            toc_pages.append(number)
            parts.extend(parsed)
            locations.extend((number, rect) for rect in source_rects)
            layout.extend(((number, column), (x - left) / (right - left) if right is not None else x / width)
                          for column, x, left, right in page_layout)
        if not parts:
            raise BookmarkError("指定页未识别出标题和页码，请检查目录页范围或使用手工编辑。")
        entries = [DraftEntry(1, "目录", None, first, "高", "目录起始 PDF 页。")]
        seen, notes = set(), []
        named_labels = _unique_folios(doc, {raw for _, printed, _, raw in parts
                                             if not printed and raw and not raw.isdecimal()}, toc_pages, cancel)
        for (title, printed, score, page_text), (level, hierarchy_note), (number, source_rect) in zip(parts, _hierarchy(parts, layout), locations):
            key = (title, printed if printed is not None else page_text)
            if key in seen:
                continue
            seen.add(key)
            entry = DraftEntry(level, title, printed, confidence="中" if score >= .92 else "低", note="文字提取标题，需检查。" if score == 1.0 else f"OCR 标题分数 {score:.2f}，需检查错字。")
            if source_rect is not None:
                entry.source_page, entry.source_rect = number, source_rect
            if hierarchy_note:
                entry.note += " " + hierarchy_note
            label_page = named_labels.get(page_text)
            if label_page:
                entry.pdf_page = label_page
                entry.note += f" 由 PDF 唯一页标 {page_text} 定位。"
            elif printed is None:
                entry.note += (f" 非阿拉伯或无效印刷页码 {page_text!r}，请指定实际 PDF 页。" if page_text
                               else " 原目录未读出印刷页，请核对目标页。")
            if _FRONT.match(title) and not label_page:
                entry.printed_page = None
                entry.note += f" 前置部分的 {page_text} 可能另起页码，不套用正文偏移。"
                target = next((number for number in range(1, first) if any(_normal(line.text) == _normal(title) for line in read(number, directory=False)[0])), None)
                entry.pdf_page = target
            entries.append(entry)
        draft = Draft(path, count, entries, toc_pages, None, " + ".join(sorted(methods)), notes)

        if offset is not None:
            apply_generated_mapping(draft, {"offset": offset})
            notes.append("使用用户指定固定偏移；仍须检查中途缺页或插页。")
        elif not _resolve_page_labels(draft, doc, cancel=cancel, recover=not quick_open) and infer_body_mapping(
                draft, lambda number: read(number, directory=False), doc=None if quick_open else doc,
                require_sample=quick_open, cancel=cancel):
            draft.method = " + ".join(sorted(methods))
        _locate_chapter_openings(draft, doc, cancel)
        if offset is None:
            from outline_evidence import fill_from_links
            fill_from_links(doc, draft, cancel)
        return _format_generated_titles(draft)


def apply_generated_mapping(draft, mapping):
    entries = draft.entries
    evidence = [(entry.confidence, entry.note) for entry in entries]
    apply_mapping(draft, mapping)
    for entry, (confidence, note) in zip(entries, evidence):
        if entry.printed_page is not None:
            entry.confidence = confidence if entry.pdf_page is not None else "待确认"
            entry.note = note + " " + entry.note


def _unique_folios(doc, wanted, directory, cancel):
    """Only use explicit, unique labels. Do not extrapolate across numbering restarts."""
    if not wanted or not doc.get_page_labels():
        return {}
    found = {}
    for page in doc:
        _cancelled(cancel)
        label = page.get_label()
        if label in wanted:
            n = page.number + 1
            found[label] = None if label in found or n in directory else n
    return found


def _resolve_page_labels(draft, doc, *, anchors=(), cancel=None, recover=True):
    """Resolve explicit decimal folios by range, including holes and numbering restarts."""
    rules = sorted(doc.get_page_labels(), key=lambda rule: rule["startpage"])
    if not any((rule.get("style") == "D" and not rule.get("prefix"))
               or (rule.get("style", "") in ("", "D") and rule.get("prefix", "").isdecimal())
               for rule in rules):
        return False
    directory = set(draft.toc_pages)
    used = [e for e in draft.entries if e.printed_page is not None and not _FRONT.match(e.title)]
    # Some PDFs embed a plain physical page counter despite having an unnumbered cover.
    if (len(rules) == 1 and rules[0].get("style") == "D" and not rules[0].get("prefix")
            and rules[0]["startpage"] == 0 and rules[0].get("firstpagenum", 1) == 1
            and (any(e.printed_page in directory for e in used)
                 or any(e.confirmed and e.printed_page is not None and e.pdf_page != e.printed_page
                        for e in anchors))):
        return False
    wanted = {str(e.printed_page) for e in used}
    targets = {}
    for i, rule in enumerate(rules):
        start = rule["startpage"]
        stop = rules[i + 1]["startpage"] if i + 1 < len(rules) else doc.page_count
        style, prefix = rule.get("style", ""), rule.get("prefix", "")
        if style not in ("", "D") or prefix and not prefix.isdecimal():
            continue
        for page in range(start, stop):
            label = prefix + (str(rule.get("firstpagenum", 1) + page - start) if style else "")
            if label in wanted:
                targets[label] = None if label in targets else page + 1
    resolved = 0
    offsets = Counter()
    remaining = []
    for entry in used:
        target = targets.get(str(entry.printed_page))
        if target is not None and target not in directory:
            entry.pdf_page = target
            entry.note += " 由 PDF 内唯一的印刷页标签定位。"
            resolved += 1
            offsets[target - entry.printed_page] += 1
        elif str(entry.printed_page) not in targets:
            remaining.append(entry)
    if remaining and recover:
        # A partially labelled book may still have printed folios on unlabelled pages.
        # Keep duplicates unresolved and never substitute a page with a different numeric label.
        search_offsets = [offset for offset, _ in offsets.most_common(2)]
        confirmed = Counter(e.pdf_page - e.printed_page for e in anchors if e.confirmed and e.pdf_page and e.printed_page)
        search_offsets.extend(offset for offset, _ in confirmed.most_common(2))
        if directory:
            search_offsets.append(max(directory))
        if search_offsets:
            resolved += _recover_folios(doc, remaining, directory, search_offsets, cancel, check_label=True)
    if resolved:
        draft.preserve_printed_pages = True
    draft.notes.append(f"依据 PDF 页标与正文页码定位 {resolved} 项；缺号、重复页标及指回目录原页的目标需核对。")
    return True


def _body_reader(doc, cancel, progress=None):
    import pymupdf

    @lru_cache(maxsize=10)
    def read(number):
        _cancelled(cancel)
        if progress:
            progress(f"核对正文目标 · PDF 第 {number} 页")
        page = doc[number - 1]
        if not page.get_contents():
            return [], page.rect.width, page.rect.height
        words = page.get_text("words")
        if words:
            boxes = [(*tuple(pymupdf.Rect(w[:4]) * page.rotation_matrix), w[4], 1.) for w in words]
            return _group_boxes(boxes), page.rect.width, page.rect.height
        scale = min(2., 1500 / max(page.rect.width, page.rect.height))
        pix = page.get_pixmap(matrix=pymupdf.Matrix(scale, scale), alpha=False)
        return _ocr_lines(pix, cancel), pix.width, pix.height
    return read


def _locate_chapter_openings(draft, doc, cancel):
    """Verify a chapter without a folio against the actual heading near its first located child."""
    directory = set(draft.toc_pages)
    for index, entry in enumerate(draft.entries):
        if entry.confirmed or entry.printed_page is not None or 1 <= (entry.pdf_page or 0) <= draft.page_count:
            continue
        chapter = _CHAPTER.match(entry.title)
        if not chapter or not _normal(entry.title[chapter.end():]):
            continue
        for child_index in range(index + 1, len(draft.entries)):
            child = draft.entries[child_index]
            if child.level <= entry.level:
                break
            if not 1 <= (child.pdf_page or 0) <= draft.page_count or child.pdf_page in directory:
                continue
            matches = []
            title = _normal(entry.title)
            for page in range(max(1, child.pdf_page - 2), child.pdf_page + 1):
                _cancelled(cancel)
                if page in directory:
                    continue
                body = doc[page - 1]
                clip = body.rect * body.derotation_matrix
                clip.y1 = clip.y0 + clip.height * .55
                lines = [_normal(s) for s in body.get_text("text", clip=clip).splitlines() if s.strip()][:10]
                if any("".join(lines[start:start + span]) == title for start in range(len(lines))
                       for span in (1, 2, 3)):
                    matches.append(page)
            if len(matches) == 1:
                entry.pdf_page, entry.target_point = matches[0], None
                entry.note += " 已在正文章首核对完整章号与章名。"
            break


def neighbouring_target(draft, index):
    """A page to inspect, never a mapping or a reason to accept a bookmark."""
    if index is None or not 0 < index < len(draft.entries) - 1:
        return None
    before, entry, after = draft.entries[index-1:index+2]
    if (entry.confirmed or entry.target_point is not None
            or any(type(row.printed_page) is not int or row.printed_page < 1 or _FRONT.match(row.title)
                   for row in (before, entry, after))
            or not before.printed_page < entry.printed_page < after.printed_page
            or any(type(row.pdf_page) is not int or not 1 <= row.pdf_page <= draft.page_count
                   or row.pdf_page in draft.toc_pages for row in (before, after))
            or type(entry.pdf_page) is int and 1 <= entry.pdf_page <= draft.page_count):
        return None
    offset = before.pdf_page - before.printed_page
    page = entry.printed_page + offset
    if (after.pdf_page - after.printed_page != offset or page in draft.toc_pages
            or page == entry.source_page):
        return None
    if draft.mapping is not None:
        try:
            mapping = normalized_mapping(draft.mapping, draft.page_count)
        except BookmarkError:
            return None
        if "segments" in mapping and not any(
                segment["printed_start"] <= before.printed_page and after.printed_page <= segment["printed_end"]
                for segment in mapping["segments"]):
            return None
        if page_mapper(mapping)(entry.printed_page) != page:
            return None
    return page


def resolve_missing_targets(draft, *, cancel=None, progress=None):
    """Return a draft with new independent evidence for unresolved, unconfirmed entries only."""
    import pymupdf

    identity = pdf_identity(draft.pdf_path)
    repaired = deepcopy(draft)
    unresolved = [e for e in repaired.entries if not e.confirmed and e.printed_page is not None
                  and not _FRONT.match(e.title) and not (e.pdf_page and 1 <= e.pdf_page <= draft.page_count)]
    candidates = Draft(draft.pdf_path, draft.page_count, deepcopy(unresolved), list(draft.toc_pages), None,
                       draft.method, [])
    for entry in candidates.entries:
        entry.pdf_page = entry.target_point = None
    with pymupdf.open(draft.pdf_path) as doc:
        if doc.page_count != draft.page_count:
            raise BookmarkError("PDF 页数已变化，请重新载入。")
        _cancelled(cancel)
        if draft.mapping is not None:
            apply_generated_mapping(candidates, draft.mapping)
        elif candidates.entries and not _resolve_page_labels(candidates, doc, anchors=draft.entries, cancel=cancel):
            if candidates.toc_pages:
                infer_body_mapping(candidates, _body_reader(doc, cancel, progress),
                                   require_sample=True, doc=doc, cancel=cancel)
            offsets = Counter(e.pdf_page - e.printed_page for e in draft.entries
                              if e.confirmed and e.printed_page and e.pdf_page and 1 <= e.pdf_page <= draft.page_count)
            if offsets and any(e.pdf_page is None for e in candidates.entries):
                _recover_folios(doc, candidates.entries, set(draft.toc_pages),
                                [offset for offset, _ in offsets.most_common(2)], cancel)
        directory = set(draft.toc_pages)
        for entry, candidate in zip(unresolved, candidates.entries):
            if candidate.pdf_page is not None and candidate.pdf_page not in directory:
                entry.pdf_page, entry.target_point = candidate.pdf_page, None
                entry.note, entry.confidence = candidate.note, candidate.confidence
        # Front matter may have neither an Arabic folio nor a usable page label.
        # Reuse only unambiguous internal links for still unresolved rows.
        from outline_evidence import linked_targets
        missing = [e for e in repaired.entries if not e.confirmed and not e.reset_point
                   and not (e.pdf_page and 1 <= e.pdf_page <= repaired.page_count)]
        for i, number in linked_targets(doc, missing, cancel):
            if number not in directory:
                entry = missing[i]
                entry.pdf_page, entry.target_point = number, None
                entry.note = "已按原目录内部链接补全目标页，请抽查。"
        _locate_chapter_openings(repaired, doc, cancel)
    if pdf_identity(draft.pdf_path) != identity:
        raise BookmarkError("核对期间 PDF 已变化，请重新载入。")
    resolved = sum(before.pdf_page != after.pdf_page for before, after in zip(draft.entries, repaired.entries))
    if resolved:
        repaired.preserve_printed_pages = True
    pending = sum(not (e.pdf_page and 1 <= e.pdf_page <= draft.page_count) for e in repaired.entries)
    repaired.notes.append(f"已补全 {resolved} 项目标页，仍有 {pending} 项待定位。")
    return repaired


def _recover_folios(doc, entries, directory, offsets, cancel, *, check_label=False):
    """Only keep a local match backed by a second consecutive printed folio on the neighboring page."""
    offsets = list(dict.fromkeys(offsets))
    # A few scanned pages can establish local evidence. Never start a whole-book OCR pass here.
    image_budget = 12
    image_reader = _body_reader(doc, cancel)
    @lru_cache(maxsize=512)
    def folio(number):
        nonlocal image_budget
        _cancelled(cancel)
        if number in directory or not 1 <= number <= doc.page_count:
            return None
        import pymupdf
        page = doc[number - 1]
        words = page.get_text("words")
        if words:
            boxes = [(*tuple(pymupdf.Rect(w[:4]) * page.rotation_matrix), w[4], 1.) for w in words]
            lines = _baseline_lines(boxes)
            width, height = page.rect.width, page.rect.height
        elif image_budget and page.get_contents():
            image_budget -= 1
            try:
                lines, width, height = image_reader(number)
            except BookmarkError:
                _cancelled(cancel)
                return None
        else:
            return None
        if not lines:
            return None
        found = set()
        for line in (lines[0], lines[-1]):
            if .15 < line.y / height < .85:
                continue
            tokens = line.text.split()
            if not tokens:
                continue
            for token, x in ((tokens[0], line.x), (tokens[-1], line.rect[2] if line.rect else line.x)):
                if _NUM.fullmatch(token) and token.isascii() and token.isdecimal():
                    if len(tokens) == 1 or x < .25 * width or x > .7 * width:
                        found.add(int(token))
        if len(found) == 1:
            value = found.pop()
            label = page.get_label() if check_label else ""
            if not label.isdecimal() or int(label) == value:
                return value
        return None
    resolved = 0
    for entry in entries:
        if entry.pdf_page is not None or not entry.printed_page:
            continue
        printed = entry.printed_page
        possible = {printed + offset + delta for offset in offsets for delta in range(-2, 3)}
        matches = [page for page in possible if folio(page) == printed and
                   (folio(page - 1) == printed - 1 or folio(page + 1) == printed + 1)]
        if len(matches) == 1:
            entry.pdf_page = matches[0]
            entry.note += " 正文与相邻页的连续印刷页码支持此目标。"
            resolved += 1
    return resolved


def _heading_offsets(entries, mixed):
    """Use a standalone folio only when the corresponding full heading is inside the page."""
    if len(mixed) < 2:
        return []
    wanted = {name for _, _, headings in mixed for name in headings if sum(c.isalpha() for c in name) >= 3}
    titles, previous = {}, 0
    for entry in entries:
        if not entry.printed_page or _FRONT.match(entry.title):
            continue
        if entry.printed_page < previous:
            return []
        previous = entry.printed_page
        key = "".join(entry.title.split())
        if key in wanted:
            titles[key] = None if key in titles else entry.printed_page
    return [number - page for number, page, headings in mixed
            if any(titles.get(name) == page for name in headings)]


def infer_body_mapping(draft, read, *, require_sample=False, doc=None, cancel=None):
    """Compare independent body-page evidence from a local reader before suggesting targets."""
    count, toc_pages, entries, notes = draft.page_count, draft.toc_pages, draft.entries, draft.notes

    # At most seven initial pages and six independent checks. The AI and
    # repair callers need not OCR the same sample again to verify a title.
    @lru_cache(maxsize=13)
    def evidence(number):
        lines, width, height = read(number)
        numbers, standalone = [], set()
        for line in lines:
            if line.y < height * .12 or line.y > height * .88:
                if match := _NUM.match(line.text):
                    value = int(match.group(1))
                    numbers.append(value)
                    standalone.add(value)
                else:
                    numbers.extend(value for value, x in line.numbers if x < width * .2 or x > width * .7)
        return list(dict.fromkeys(numbers)), standalone, [(line.text, line.y / height) for line in lines[:12]]

    votes, mixed = [], []
    for number in range(toc_pages[-1] + 1, min(count, toc_pages[-1] + 7) + 1):
        _cancelled(cancel)
        values, alone, lines = evidence(number)
        if len(values) == 1:
            votes.append(number - values[0])
        elif len(alone) == 1:
            headings = {"".join(text.split()) for text, y in lines if .12 <= y <= .55}
            mixed.append((number, next(iter(alone)), headings))
    matches = _heading_offsets(entries, mixed) if len(votes) < 2 else []
    from_headings = len(matches) >= 2 and len(set(votes + matches)) == 1
    if from_headings:
        votes.extend(matches)
    counts = Counter(votes)
    candidates = counts.most_common()
    if not candidates or candidates[0][1] < 2 or (len(candidates) > 1 and candidates[1][1] == candidates[0][1]):
        notes.append("页码依据不足。请补全定位，或设置固定偏移、分段映射。")
        return
    suggested = candidates[0][0]
    printed_entries = [entry for entry in entries if entry.printed_page is not None]
    if not printed_entries:
        notes.append("目录未包含可用于正文映射的阿拉伯页码，请逐项指定实际 PDF 页。")
        return
    sample_indices = sorted({round(index * (len(printed_entries) - 1) / 5) for index in range(6)})
    verified, conflicts = [], []
    directory = set(toc_pages)
    # Even a non-sampled entry must not send the reader back to the contents.
    targets = (entry.printed_page + suggested for entry in printed_entries)
    invalid = {page for page in targets if page in directory or not 1 <= page <= count}
    if invalid:
        conflicts.append("部分推算目标落在目录页或超出 PDF 范围")
    for index in sample_indices:
        _cancelled(cancel)
        entry = printed_entries[index]
        target = entry.printed_page + suggested
        if target in invalid:
            continue
        numbers, alone, lines = evidence(target)
        if from_headings and numbers and (entry.printed_page not in numbers
                                         or len(numbers) > 1 and alone != {entry.printed_page}):
            conflicts.append(f"印刷 {entry.printed_page} 页与预计 PDF {target} 页的独立页码不符")
            continue
        title_key = _normal(entry.title)
        heading = any(title_key and (title_key in key or key in title_key and len(key) >= 5)
                      for key in (_normal(text) for text, _ in lines))
        if entry.printed_page in numbers or heading:
            verified.append((entry, target))
        elif numbers or from_headings:
            conflicts.append(f"印刷 {entry.printed_page} 页的预计 PDF {target} 页，页眉/脚为 {numbers}")
    if conflicts:
        notes.append("发现页码不一致，可能有缺页、插页或页码重启；请使用分段映射。" + "；".join(conflicts))
        for entry, target in verified:
            if target not in toc_pages:
                entry.pdf_page = target
                entry.note += " 此目标有页码或标题证据，整体映射仍待校正。"
        if doc is not None and all(a.printed_page <= b.printed_page for a, b in zip(printed_entries, printed_entries[1:])):
            recovered = _recover_folios(doc, printed_entries, set(toc_pages), [suggested], cancel)
            if recovered:
                draft.preserve_printed_pages = True
                notes.append(f"逐项目标页核对另外找回 {recovered} 项。")
        return
    if require_sample and not verified:
        notes.append("正文起始页提示了偏移，但抽样目标页未提供一致的标题或页码；请核对映射。")
        return
    apply_generated_mapping(draft, {"offset": suggested})
    for entry, target in verified:
        if entry.confidence != "低":
            entry.confidence = "高"
        entry.note += " 目标页有独立页码或标题证据；标题仍需校对。"
    origin = "（已对照标题）" if from_headings else ""
    offset = f"{suggested:+d}" if suggested else "0"
    notes.append(f"建议偏移 {offset}，正文开头 {counts[suggested]} 页一致{origin}。"
                 f"抽查 {len(sample_indices)} 项，{len(verified)} 项有定位依据。请核对落点。")
    return True
