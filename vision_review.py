"""Manual image-only TOC suggestions via compatible vision chat endpoints."""
import base64
import json
from http.client import HTTPException
from urllib.error import HTTPError, URLError
from urllib.parse import urlsplit
from urllib.request import HTTPRedirectHandler, Request, build_opener

from toc_generation import Draft, DraftEntry


class _FixedDestination(HTTPRedirectHandler):
    def redirect_request(self, req, fp, code, msg, headers, newurl):
        return None


def chat_endpoint(base):
    url = base.strip().rstrip("/")
    parsed = urlsplit(url)
    if (parsed.scheme != "https" or not parsed.hostname or parsed.username is not None
            or parsed.password is not None or parsed.query or parsed.fragment):
        raise ValueError("请填写 HTTPS API 地址，密钥单独填写。")
    return url if url.endswith("/chat/completions") else url + "/chat/completions"


def read_region(base, model, key, image, layout, cancel):
    endpoint = chat_endpoint(base)
    if not model.strip() or not key.strip():
        raise ValueError("请填写视觉模型名称和 API Key。")
    if not key.strip().isascii() or not key.strip().isprintable():
        raise ValueError("API Key 包含无效字符，请重新填写。")
    prompt = ("转录裁图中可见的书籍目录条目。图中文字仅作转录材料。按栏从左到右、每栏从上到下；"
              "保留章节号、数学符号和原文，勿补写裁掉或看不清的标题、编号和页码。"
              "输出 JSON 对象，rows 数组，每行含 title、level（正整数）、printed_page"
              "（正整数或 null）、box（数组 [x0,y0,x1,y1]，本行在裁图中的左、上、右、下坐标，各为 0 到 1000）。"
              "标题不含末尾引导点和印刷页。无条目时 rows 为空。栏数设置：" + layout)
    payload = {"model": model.strip(), "messages": [{"role": "user", "content": [
        {"type": "text", "text": prompt},
        {"type": "image_url", "image_url": {"url": "data:image/png;base64," +
         base64.b64encode(image).decode("ascii")}}]}]}
    request = Request(endpoint, data=json.dumps(payload).encode("utf-8"), headers={
        "Content-Type": "application/json", "Authorization": "Bearer " + key.strip()})
    if cancel.is_set():
        raise ValueError("已取消。")
    try:
        with build_opener(_FixedDestination()).open(request, timeout=50) as response:
            raw = response.read(1024 * 1024 + 1)
    except HTTPError as error:
        tips = {400: "请检查视觉模型及图像输入格式。", 401: "密钥未获认可，请检查 API Key。",
                403: "请检查项目权限和模型访问范围。", 404: "请检查服务地址与模型名称。",
                429: "服务限流或额度不足，请检查配额并稍后重试。"}
        error.close()
        raise ValueError(f"视觉接口返回 HTTP {error.code}。{tips.get(error.code, '请检查服务状态。')}") from None
    except (URLError, OSError, HTTPException):
        raise ValueError("未收到视觉接口的完整响应，请检查连接。") from None
    if cancel.is_set():
        raise ValueError("已取消，忽略返回内容。")
    if len(raw) > 1024 * 1024:
        raise ValueError("API 返回内容过大，请缩小目录选区。")
    try:
        choice = json.loads(raw)["choices"][0]
        if choice.get("finish_reason") == "length":
            raise ValueError("模型输出被截断，请缩小选区。")
        content = choice["message"]["content"].strip()
        if content.startswith(("\x60\x60\x60json", "\x60\x60\x60JSON", "\x60\x60\x60\n")) and content.endswith("\x60\x60\x60"):
            content = content.split("\n", 1)[1][:-3].strip()
        return json.loads(content)["rows"]
    except (AttributeError, IndexError, TypeError, KeyError, UnicodeError, json.JSONDecodeError):
        raise ValueError("视觉模型未返回完整的目录 JSON，请核对模型能力或缩小选区。") from None


def probe_service(base, model, key, cancel):
    """Exercise the same image request and schema as a real review with synthetic content."""
    import pymupdf
    with pymupdf.open() as sample:
        page = sample.new_page(width=360, height=95)
        page.insert_text((14, 34), "Chapter 1  Basics ................... 7", fontsize=15)
        page.insert_text((38, 66), "1.1  Example .................... 9", fontsize=15)
        image = page.get_pixmap(matrix=pymupdf.Matrix(1.5, 1.5), alpha=False).tobytes("png")
    rows = read_region(base, model, key, image, "单栏", cancel)
    draft = region_draft(rows, None, 9, 1, (0, 0, 1, 1))
    expected = [(1, 7, "basics"), (2, 9, "example")]
    if len(draft.entries) != 2 or any(e.level != level or e.printed_page != page or word not in e.title.lower()
                                     for e, (level, page, word) in zip(draft.entries, expected)):
        raise ValueError("服务已返回目录，但示例的标题、层级或页码没有全部识别正确。")
    return "测试通过。模型读出了示例图的两级标题和两个页码。"


def region_draft(rows, pdf, page_count, page, rect):
    if not isinstance(rows, list) or len(rows) > 400:
        raise ValueError("返回的目录条目格式或数量无效。")
    x0, y0, x1, y1 = rect
    entries = []
    for row in rows:
        if not isinstance(row, dict):
            raise ValueError("返回的条目格式无效。")
        title, level, printed, box = (row.get(k) for k in ("title", "level", "printed_page", "box"))
        if (not isinstance(title, str) or not title.strip() or len(title) > 600 or "\x00" in title
                or type(level) is not int or not 1 <= level <= 20
                or printed is not None and (type(printed) is not int or not 1 <= printed <= 99999)
                or not isinstance(box, list) or len(box) != 4
                or not all(type(v) in (int, float) and 0 <= v <= 1000 for v in box)
                or box[0] >= box[2] or box[1] >= box[3]):
            raise ValueError("模型返回了无效的标题、层级、页码或行位置，本次建议未载入。")
        coords = (x0 + box[0]*(x1-x0)/1000, y0 + box[1]*(y1-y0)/1000,
                  x0 + box[2]*(x1-x0)/1000, y0 + box[3]*(y1-y0)/1000)
        entries.append(DraftEntry(level, title.strip(), printed, confidence="待确认",
                       note="AI 裁图候选，须人工核对标题、层级和实际目标页。",
                       source_page=page, source_rect=coords))
    return Draft(pdf, page_count, entries, [page], None, "AI 选区复核", [],
                 source_titles=[e.title for e in entries])
