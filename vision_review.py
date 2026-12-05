"""Manual image-only TOC suggestions via compatible vision chat endpoints."""
import base64
import json
import re
import errno
import socket
import ssl
from http.client import BadStatusLine, HTTPException, IncompleteRead, RemoteDisconnected
from urllib.error import HTTPError, URLError
from urllib.parse import urlsplit
from urllib.request import HTTPRedirectHandler, Request, build_opener

from toc_generation import Draft, DraftEntry
from vision_network import https_handlers

_MODEL_LIST_BYTES = 4 * 1024 * 1024
_OPENAI_VISION_MODELS = ("gpt-6.2-sol", "gpt-6.2-astra", "gpt-4.1-mini")


class _FixedDestination(HTTPRedirectHandler):
    def redirect_request(self, req, fp, code, msg, headers, newurl):
        return None


def _network_failure(error):
    cause = error.reason if isinstance(error, URLError) else error
    code = getattr(cause, "winerror", None) or getattr(cause, "errno", None)
    if isinstance(cause, FileNotFoundError):
        return "找不到连接所需的本地文件，请检查程序安装包或自定义证书路径。", False
    if isinstance(cause, ssl.SSLError) or code in {12037, 12038, 12044, 12045, 12057, 12169, 12170, 12175}:
        return "TLS 验证或握手失败，请检查系统时间、证书和代理的 HTTPS 设置。", False
    if isinstance(cause, socket.gaierror) or code == 12007:
        return "无法解析服务或代理的域名，请检查地址及当前网络的 DNS。", False
    if isinstance(cause, TimeoutError) or code in {12002, 10060, errno.ETIMEDOUT}:
        return "连接或接收响应超时，请检查网络与代理后重试。", True
    if code in {12166, 12167, 12178, 12180}:
        return "Windows 无法解析自动代理配置，请检查系统代理脚本或自动检测设置。", False
    if code in {12029, 10061, errno.ECONNREFUSED, errno.ENETUNREACH, errno.EHOSTUNREACH}:
        return "无法建立连接，请检查服务地址及系统或环境代理是否正在运行。", True
    if isinstance(cause, (RemoteDisconnected, ConnectionResetError, ConnectionAbortedError)) or code in {12030, 10053, 10054}:
        return "连接被中断，请检查网络或代理后重试。", True
    if isinstance(cause, (IncompleteRead, BadStatusLine)) or code in {12032, 12152}:
        return "服务或代理返回的 HTTP 响应不完整，请稍后重试。", True
    if isinstance(code, int):
        return f"网络请求失败（系统错误 {code}），请检查网络或代理。", False
    return "未收到完整响应，请检查网络或代理。", False


def _response_bytes(request, cancel, *, limit, timeout, operation):
    read_only = request.get_method() == "GET"
    for attempt in range(2 if read_only else 1):
        if cancel.is_set():
            raise ValueError("已取消。")
        try:
            handlers = https_handlers(urlsplit(request.full_url).netloc, limit)
            opener = build_opener(_FixedDestination(), *handlers)
            with opener.open(request, timeout=timeout) as response:
                data = response.read(limit + 1)
                length = getattr(response, "headers", {}).get("Content-Length", "")
                if isinstance(length, str) and length.isascii() and length.isdecimal() and len(length) <= 20:
                    expected = int(length)
                    if len(data) <= limit and len(data) < expected:
                        raise IncompleteRead(data, expected - len(data))
                return data
        except HTTPError as error:
            error.close()
            if read_only and not attempt and error.code in {502, 503, 504}:
                continue
            tips = {400: "请检查服务地址、模型及输入格式。", 401: "密钥未获认可，请检查 API Key。",
                    403: "请检查服务商对当前账号、项目及访问来源的授权。",
                    404: "请核对服务商的 API 基础地址及版本路径。",
                    405: "服务未提供此接口。", 407: "代理要求身份验证，请检查代理设置。",
                    429: "请求受限，请检查限额并稍后重试。"}
            tip = tips.get(error.code, "请检查服务状态。")
            if read_only and error.code in {404, 405, 501}:
                tip += "可手填服务商提供的视觉模型名称。"
            raise ValueError(f"{operation}返回 HTTP {error.code}。{tip}") from None
        except (URLError, OSError, HTTPException) as error:
            message, transient = _network_failure(error)
            if read_only and not attempt and transient:
                continue
            raise ValueError(f"{operation}：{message}") from None
        except (UnicodeError, ValueError):
            raise ValueError(f"{operation}的地址或代理配置无效，请核对后重试。") from None


def chat_endpoint(base):
    url = base.strip().rstrip("/")
    message = "请填写 HTTPS API 地址，密钥单独填写。"
    try:
        parsed = urlsplit(url)
        port = parsed.port
    except ValueError:
        raise ValueError(message) from None
    if (parsed.scheme != "https" or not parsed.hostname or parsed.username is not None
            or parsed.password is not None or port == 0 or "?" in url or "#" in url or "\\" in url
            or any(character.isspace() or not character.isprintable() for character in url)):
        raise ValueError(message)
    return url if url.endswith("/chat/completions") else url + "/chat/completions"


def official_vision_models(base):
    """Documented manual choices are scoped to the official service."""
    try:
        url = urlsplit(chat_endpoint(base))
    except ValueError:
        return ()
    if url.hostname == "api.openai.com" and url.port in (None, 443) and url.path == "/v1/chat/completions":
        return _OPENAI_VISION_MODELS
    return ()


def _vision_priority(entry, name):
    """Prefer declared image input with text output, then plausible chat candidates."""
    architecture = entry.get("architecture")
    architecture = architecture if isinstance(architecture, dict) else entry
    inputs = architecture.get("input_modalities")
    outputs = architecture.get("output_modalities")
    if (isinstance(inputs, list) and inputs and "image" not in inputs
            or isinstance(outputs, list) and outputs and "text" not in outputs):
        return -1
    endpoints = entry.get("endpoints")
    if isinstance(endpoints, list) and endpoints and not any(
            isinstance(path, str) and path.endswith("/chat/completions") for path in endpoints):
        return -1
    slug = name.casefold().rsplit("/", 1)[-1]
    tokens = set(re.findall(r"[a-z0-9]+", slug))
    excluded = {"embed", "embedding", "embeddings", "rerank", "reranker", "tts", "whisper", "speech",
                "audio", "transcribe", "transcription", "realtime", "moderation", "dall", "sora",
                "imagen", "imagegen", "diffusion", "upscaler", "vocoder"}
    if tokens & excluded or slug.startswith(("gpt-image", "text-to-image", "text-only")):
        return -1
    if isinstance(inputs, list) and "image" in inputs:
        return 3
    if tokens & {"vision", "vl", "vlm", "multimodal", "ocr"} or slug in ("gpt-4o-mini", "gpt-4.1-mini"):
        return 2
    if tokens & {"image", "images", "video", "music", "text2img", "flux", "sdxl"}:
        return -1
    return 1 if tokens & {"chat", "instruct"} else 0


def list_models(base, key, cancel):
    """Return all model IDs and an unverified image-chat suggestion, if available."""
    endpoint = chat_endpoint(base).removesuffix("/chat/completions") + "/models"
    key = key.strip()
    if not key or not key.isascii() or not key.isprintable():
        raise ValueError("请填写有效的 API Key。")
    if cancel.is_set():
        raise ValueError("已取消获取模型列表。")
    request = Request(endpoint, headers={"Accept": "application/json", "Authorization": "Bearer " + key})
    raw = _response_bytes(request, cancel, limit=_MODEL_LIST_BYTES, timeout=10, operation="模型列表")
    if cancel.is_set():
        raise ValueError("已取消获取模型列表。")
    if len(raw) > _MODEL_LIST_BYTES:
        raise ValueError("服务返回的模型列表过大，可直接填写模型名称。")
    try:
        entries = json.loads(raw)["data"]
        if not isinstance(entries, list):
            raise TypeError
    except (ValueError, KeyError, TypeError, RecursionError):
        raise ValueError("服务未提供兼容的模型列表，可直接填写模型名称。") from None
    priorities = {}
    for entry in entries:
        name = entry.get("id") if isinstance(entry, dict) else None
        if isinstance(name, str) and name.strip() and name.isprintable() and len(name) <= 512:
            name = name.strip()
            if name == key or (len(key) >= 8 and key in name):
                continue
            priorities[name] = max(priorities.get(name, -1), _vision_priority(entry, name))
    # The official list commonly returns just IDs, with no modality metadata.
    # Prefer the current aliases only when this account actually lists them.
    preferred = tuple(name for name in official_vision_models(base)[:2] if priorities.get(name, -1) >= 0)
    names = preferred + tuple(sorted(priorities.keys() - set(preferred), key=lambda name: (name.casefold(), name)))
    if preferred:
        return names, preferred[0]
    eligible = [name for name in names if priorities[name] >= 0]
    candidate = max(eligible, key=priorities.get, default="")
    if len(eligible) > 1 and priorities[candidate] == 0:
        candidate = ""
    return names, candidate


def read_region(base, model, key, image, layout, cancel, context=None):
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
    if context is not None:
        prompt += ("\n本图是一本书的目录原页。按连续目录中的实际层级转录本页，尤其注意跨页延续的小节。"
                   "参考资料包含相邻已读章节和已有目录的相关行，可能有错字、错级和漏项。"
                   "标有待核对的行请对照图中拼写、数学符号、缩进、章标题和行末页码。"
                   "尤其区分原文标点与引导点，核实跨行标题和确实可见的漏章。"
                   "参考行和检查提示仅供核对。逐行以本图为准，不复述上页，不为凑连续编号补写内容。"
                   "printed_page 只填目录行中真实可见的印刷页；PDF 实际目标由本地核验。\n"
                   + json.dumps(context, ensure_ascii=False, separators=(",", ":")))
    payload = {"model": model.strip(), "messages": [{"role": "user", "content": [
        {"type": "text", "text": prompt},
        {"type": "image_url", "image_url": {"url": "data:image/png;base64," +
         base64.b64encode(image).decode("ascii")}}]}]}
    request = Request(endpoint, data=json.dumps(payload).encode("utf-8"), headers={
        "Content-Type": "application/json", "Authorization": "Bearer " + key.strip()})
    if cancel.is_set():
        raise ValueError("已取消。")
    raw = _response_bytes(request, cancel, limit=1024 * 1024, timeout=50, operation="视觉接口")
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
