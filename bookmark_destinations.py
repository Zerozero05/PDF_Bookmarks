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
    if not any("target_point" in row for row in preview):
        return
    for xref, row in zip(document.get_outline_xrefs(), preview):
        if "target_point" in row:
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
    if not any("target_point" in row for row in preview):
        return
    import re
    for xref, row in zip(document.get_outline_xrefs(), preview):
        if "target_point" not in row:
            continue
        page = document[row["pdf_page"] - 1]
        kind, raw = document.xref_get_key(xref, "Dest")
        fields = re.findall(r"/XYZ|[^\s\[\]/]+", raw)
        if kind != "array" or len(fields) != 7 or fields[:4] != [str(page.xref), "0", "R", "/XYZ"]:
            raise ValueError("书签页内落点未通过写后校验。")
        if any(abs(float(n) - wanted) > .02 for n, wanted in zip(fields[4:6], destination(page, row["target_point"]))):
            raise ValueError("书签页内坐标未通过写后校验。")
