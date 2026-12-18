"""Optional bookmark positions and reader page labels, in display-page coordinates."""

def target_point(value):
    if (not isinstance(value, (list, tuple)) or len(value) != 2
            or any(type(n) not in (float, int) or not 0 <= n <= 1 for n in value)):
        raise ValueError("页内落点须为两个 0–1 的相对坐标。")
    return tuple(value)


def label_rules(spec, count):
    if not isinstance(spec, dict) or "body" not in spec or set(spec) - {"front", "body"}:
        raise ValueError("阅读器页标需要正文第 1 页，可选前言第 i 页。")
    body, front = spec["body"], spec.get("front")
    if any(type(n) is not int or not 1 <= n <= count for n in spec.values()) or front is not None and front >= body:
        raise ValueError("请填写有效的 PDF 实际页；前言起点须在正文之前。")
    rules = []
    if (front or body) > 1:
        rules.append(dict(startpage=0, prefix="", style="", firstpagenum=1))
    if front:
        rules.append(dict(startpage=front-1, prefix="", style="r", firstpagenum=1))
    rules.append(dict(startpage=body-1, prefix="", style="D", firstpagenum=1))
    return rules


def draw_point(canvas, width, height, point, *, tag, origin=0):
    x, y = (origin + size * unit for size, unit in zip((width, height), point))
    for color, stroke in (("white", 4), ("#185d85", 2)):
        canvas.create_oval(x-6, y-6, x+6, y+6, outline=color, width=stroke, tags=tag)
        canvas.create_line(x+6, y, x+22, y, fill=color, width=stroke, tags=tag)


def destination(page, point):
    import pymupdf
    x, y = target_point(point)
    local = pymupdf.Point(page.rect.width * x, page.rect.height * y) * page.derotation_matrix
    box = page.cropbox
    return (local.x + box.x0, page.mediabox.y1 - box.y0 - local.y)


def apply_extras(document, preview, labels):
    if labels is not None:
        document.set_page_labels(label_rules(labels, document.page_count))
    if not any("target_point" in row or row.get("reset_point") for row in preview):
        return
    for xref, row in zip(document.get_outline_xrefs(), preview):
        if row.get("reset_point"):
            page = document[row["pdf_page"] - 1]
            document.xref_set_key(xref, "A", "null")
            document.xref_set_key(xref, "Dest", f"[{page.xref} 0 R /Fit]")
        elif "target_point" in row:
            page = document[row["pdf_page"] - 1]
            x, y = destination(page, row["target_point"])
            document.xref_set_key(xref, "A", "null")
            document.xref_set_key(xref, "Dest", f"[{page.xref} 0 R /XYZ {x:.6f} {y:.6f} null]")


def existing_point(document, xref, page_number):
    """Re-use explicit XYZ destinations, preserving the clicked point after rotation."""
    import pymupdf
    import re
    kind, raw = document.xref_get_key(xref, "Dest")
    if kind != "array" and document.xref_get_key(xref, "A/S") == ("name", "/GoTo"):
        kind, raw = document.xref_get_key(xref, "A/D")
    if kind != "array":
        return None
    fields = re.findall(r"/XYZ|[^\s\[\]/]+", raw)
    if len(fields) != 7 or fields[3] != "/XYZ":
        return None
    page = document[page_number-1]
    if fields[:3] != [str(page.xref), "0", "R"] or "null" in fields[4:6]:
        return None
    try:
        x, y = float(fields[4]), float(fields[5])
    except ValueError:
        return None
    local = pymupdf.Point(x-page.cropbox.x0, page.mediabox.y1-page.cropbox.y0-y) * page.rotation_matrix
    point = local.x/page.rect.width, local.y/page.rect.height
    return point if all(0 <= n <= 1 for n in point) else None


def verify_extras(document, preview, labels):
    if labels is not None:
        actual = [dict(style="", firstpagenum=1, prefix="") | rule for rule in document.get_page_labels()]
        if actual != label_rules(labels, document.page_count):
            raise ValueError("阅读器页标未通过写后校验。")
    if not any("target_point" in row or row.get("reset_point") for row in preview):
        return
    import re
    for xref, row in zip(document.get_outline_xrefs(), preview):
        if row.get("reset_point"):
            ref = document[row["pdf_page"] - 1].xref
            kind, raw = document.xref_get_key(xref, "Dest")
            if (kind != "array" or not re.fullmatch(rf"\[\s*{ref}\s+0\s+R\s*/Fit\s*\]", raw)
                    or document.xref_get_key(xref, "A")[0] != "null"):
                raise ValueError("书签整页定位未通过写后校验。")
            continue
        if "target_point" not in row:
            continue
        page = document[row["pdf_page"] - 1]
        kind, raw = document.xref_get_key(xref, "Dest")
        fields = re.findall(r"/XYZ|[^\s\[\]/]+", raw)
        if kind != "array" or len(fields) != 7 or fields[:4] != [str(page.xref), "0", "R", "/XYZ"]:
            raise ValueError("书签页内落点未通过写后校验。")
        if any(abs(float(n) - wanted) > .02 for n, wanted in zip(fields[4:6], destination(page, row["target_point"]))):
            raise ValueError("书签页内坐标未通过写后校验。")


def same_point(a, b):
    return a == b if a is None or b is None else all(abs(x-y) < .000001 for x, y in zip(a, b))


def match_original(existing, proposed):
    """Keep exact rows across inserts. A rename is local only at a stable index and page."""
    from collections import defaultdict, deque
    available = defaultdict(deque)
    for i, row in enumerate(existing):
        available[tuple(row)].append(i)
    matched = {}
    for i, row in enumerate(proposed):
        indices = available.get(tuple(row))
        if indices:
            matched[i] = indices.popleft()
    if len(existing) == len(proposed):
        used = set(matched.values())
        for i, (before, after) in enumerate(zip(existing, proposed)):
            if i not in matched and i not in used and before[0] == after[0] and (
                    before[1] == after[1] or before[2] == after[2]):
                matched[i] = i
    return matched


def update_outline(doc, plan):
    """Patch stable outlines in place. Reapply matched styles and destinations after structural edits."""
    import pymupdf
    refs = doc.get_outline_xrefs()
    if not refs:
        doc.set_toc(plan.rows)
        return {}, plan.preview
    matches = match_original(plan.existing, plan.rows)
    stable = len(refs) == len(plan.rows) == len(matches) and all(i == j for i, j in matches.items())
    original = {}
    for i, ref in enumerate(refs):
        # Incremental updates can leave /A null next to the new /Dest.
        # A null PDF dictionary value is equivalent to an absent key.
        keys = {k for k in doc.xref_get_keys(ref) if doc.xref_get_key(ref, k)[0] != "null"}
        if ("A" in keys and (doc.xref_get_key(ref, "A/S")[1] != "/GoTo"
                             or doc.xref_get_key(ref, "A/Next")[0] != "null")) or "SE" in keys:
            raise ValueError(f"第 {i+1} 个原书签有特殊动作或结构关联，无法安全替换。请先保存目录 JSON。")
        original[i] = {k: doc.xref_get_key(ref, k) for k in ("F", "C", "A", "Dest") if k in keys}
        if not stable and any(kind not in ("array", "dict", "int", "name", "xref", "null")
                              for kind, _ in original[i].values()):
            raise ValueError("存在无法安全重建的命名目标，请保留原书签结构。")
    if not stable:
        doc.set_toc(plan.rows)
        refs = doc.get_outline_xrefs()
    unchanged = {}
    changed = list(plan.preview)
    for new, old in matches.items():
        ref = refs[new]
        before, after = plan.existing[old], plan.rows[new]
        if stable and before[1] != after[1]:
            doc.xref_set_key(ref, "Title", pymupdf.get_pdf_str(after[1]))
        point = plan.preview[new].get("target_point")
        keep = not plan.preview[new].get("reset_point") and before[2] == after[2] and (point is None or (
            old < len(plan.original_points) and same_point(point, plan.original_points[old])))
        if keep:
            changed[new] = {}
        elif point is None and stable and not plan.preview[new].get("reset_point"):
            doc.xref_set_key(ref, "A", "null")
            doc.xref_set_key(ref, "Dest", f"[{doc[after[2]-1].xref} 0 R /Fit]")
        attrs = {k: v for k, v in original[old].items() if k in ("F", "C") or keep}
        if not stable:
            if keep and "Dest" in attrs:
                doc.xref_set_key(ref, "A", "null")
            for k, (_, raw) in attrs.items():
                doc.xref_set_key(ref, k, raw)
        unchanged[new] = attrs
    return unchanged, changed


def verify_preserved(doc, expected):
    if not expected:
        return
    refs = doc.get_outline_xrefs()
    for i, attrs in expected.items():
        if i >= len(refs) or any(doc.xref_get_key(refs[i], key) != value for key, value in attrs.items()):
            raise ValueError(f"第 {i+1} 项原书签样式或定位发生变化，已停止写入。")


def style_chapters(doc, plan, preserved, style):
    if style not in {"bold", "blue", "italic"}:
        raise ValueError("无效的书签样式。")
    for i, (ref, row) in enumerate(zip(doc.get_outline_xrefs(), plan.rows)):
        if row[0] != 1:
            continue
        attrs = preserved.setdefault(i, {})
        kind, raw = doc.xref_get_key(ref, "F")
        flags = int(raw) if kind == "int" else 0
        doc.xref_set_key(ref, "F", str(flags | (1 if style == "italic" else 2)))
        attrs["F"] = doc.xref_get_key(ref, "F")
        if style == "blue":
            doc.xref_set_key(ref, "C", "[0.15 0.31 0.53]")
            attrs["C"] = doc.xref_get_key(ref, "C")
