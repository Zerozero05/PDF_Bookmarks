"""Opt-in exports, isolated from the in-place bookmark writer."""
from collections import defaultdict
from pathlib import Path
import os
import tempfile

from bookmarks_core import _check_document, _sha256
from toc_generation import _cancelled


def markdown(draft):
    lines = []
    for row in draft.entries:
        title = row.title.replace("\\", "\\\\").replace("[", "\\[").replace("]", "\\]")
        title = " ".join(title.splitlines())
        if row.pdf_page and 1 <= row.pdf_page <= draft.page_count:
            title = f"[{title}]({draft.pdf_path.as_uri()}#page={row.pdf_page})"
        lines.append("  " * (row.level-1) + "- " + title)
    return "\n".join(lines) + "\n"


def export_links(draft, output, cancel):
    import pymupdf
    from session_cache import pdf_identity
    path = Path(output)
    if path.suffix.lower() != ".pdf" or path.exists() or path.is_symlink():
        raise ValueError("请为副本选择未使用的 PDF 文件名。")
    identity = pdf_identity(draft.pdf_path)
    digest = _sha256(draft.pdf_path)
    by_page = defaultdict(list)
    for row in draft.entries:
        if row.source_page and row.source_rect and row.pdf_page and row.source_page != row.pdf_page:
            by_page[row.source_page].append(row)
    created = defaultdict(list)
    skipped = 0
    with tempfile.TemporaryDirectory(dir=path.parent, prefix=".links-") as folder:
        tmp = Path(folder) / "output.pdf"
        with pymupdf.open(draft.pdf_path) as doc:
            _check_document(doc)
            original = doc.get_toc()
            for number, rows in by_page.items():
                _cancelled(cancel)
                page = doc[number-1]
                occupied = [link["from"] for link in page.get_links()]
                for row in rows:
                    target = doc[row.pdf_page - 1]
                    if (page.rotation or target.rotation or page.cropbox != page.mediabox
                            or target.cropbox != target.mediabox or any(page.cropbox_position) or any(target.cropbox_position)):
                        skipped += 1
                        continue
                    x, y, u, v = row.source_rect
                    box = pymupdf.Rect(x*page.rect.width, y*page.rect.height, u*page.rect.width, v*page.rect.height)
                    if box.is_empty or not page.rect.contains(box) or any(box.intersects(old) for old in occupied):
                        skipped += 1
                        continue
                    a, b = row.target_point or (0., 0.)
                    page.insert_link(dict(kind=pymupdf.LINK_GOTO, page=row.pdf_page-1, **{"from": box},
                                          to=pymupdf.Point(target.rect.width*a, target.rect.height*b)))
                    created[number].append((box, row.pdf_page-1, (target.rect.width*a, target.rect.height*b)))
                    occupied.append(box)
            if not created:
                raise ValueError("没有可新增链接的目录行。需要原行坐标，已跳过已有链接、旋转和裁切页面。")
            doc.save(tmp, encryption=pymupdf.PDF_ENCRYPT_KEEP)
        with pymupdf.open(tmp) as verify:
            if verify.is_repaired or verify.get_toc() != original or len(verify) != draft.page_count:
                raise ValueError("副本的页面或原书签验证失败。")
            for n, rows in created.items():
                links = verify[n - 1].get_links()
                for box, target, point in rows:
                    if not any(item["kind"] == pymupdf.LINK_GOTO and item.get("page") == target
                               and all(abs(x-y) < .1 for x,y in zip(item["from"], box))
                               and item.get("to") is not None
                               and all(abs(x-y) < .1 for x,y in zip(item["to"], point)) for item in links):
                        raise ValueError(f"第 {n} 页链接验证失败。")
        if pdf_identity(draft.pdf_path) != identity or _sha256(draft.pdf_path) != digest:
            raise ValueError("原书在处理时已改变，请重新打开。")
        _cancelled(cancel)
        os.link(tmp, path)  # Same volume, exclusive publication. Never replace an existing destination.
    return f"已另存 {path.name}，新增 {sum(map(len, created.values()))} 个链接，跳过 {skipped} 个区域。"


def verify_volumes(files, combined, cancel):
    """Check page ranges against the open destination, without rendering scanned pages."""
    import pymupdf
    from outline_evidence import key

    def sample(page):
        return key(page.get_text("text", sort=True)).replace(" ", "")

    seen, ranges, offset = set(), [], 0
    for file in files:
        _cancelled(cancel)
        path = Path(file)
        stat = path.stat()
        identity = (stat.st_dev, stat.st_ino) if stat.st_ino else path.resolve()
        if identity in seen or (combined.name and path.samefile(combined.name)):
            raise ValueError(f"来源重复或包含合订本自身：{path.name}。请重新选择分册。")
        seen.add(identity)
        with pymupdf.open(path) as source:
            size = len(source)
            if not size or not source.is_pdf or source.needs_pass or offset + size > len(combined):
                raise ValueError(f"请核对分册 {path.name} 的格式、权限和页数。")
            checked = 0
            for i in sorted({0, size//4, size//2, 3*size//4, size-1}):
                _cancelled(cancel)
                left, right = sample(source[i]), sample(combined[offset+i])
                if min(len(left), len(right)) < 8:
                    continue
                if left != right:
                    raise ValueError(f"{path.name} 第 {i+1} 页与合订本第 {offset+i+1} 页文字不符，"
                                     "请核对分册顺序或增删页。")
                checked += 1
            ranges.append((path.name, offset+1, offset+size, checked))
            offset += size
    if offset != len(combined):
        raise ValueError(f"来源共 {offset} 页，与合订本 {len(combined)} 页不一致，已停止合并。")
    return ranges


def import_books(files, count, cancel, *, combined=False):
    from toc_generation import load_embedded_draft
    result = []
    offset = 0
    for file in files:
        _cancelled(cancel)
        other = load_embedded_draft(file, cancel=cancel)
        if not other or not other.entries:
            raise ValueError(f"{Path(file).name} 中没有可用书签。")
        for entry in other.entries:
            if combined and entry.pdf_page:
                entry.pdf_page += offset
            else:
                entry.pdf_page = entry.target_point = None
            entry.confirmed = False
            entry.note = "来自其他版本，请核对目标页。"
            result.append(entry)
        offset += other.page_count
    if combined and offset != count:
        raise ValueError(f"来源共 {offset} 页，与合订本 {count} 页不一致，已停止合并。")
    return result
