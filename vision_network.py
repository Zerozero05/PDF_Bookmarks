"""HTTPS for AI requests, using Windows user proxy and TLS settings on desktop."""
import ctypes as ct
from contextlib import ExitStack
from email.message import Message
from functools import lru_cache
from io import BytesIO
import os
import sys
from urllib.error import HTTPError
from urllib.parse import urlsplit
from urllib.request import (HTTPSHandler, ProxyHandler, getproxies_environment,
                            proxy_bypass_environment)
from urllib.response import addinfourl


@lru_cache(maxsize=1)
def _winhttp():
    from ctypes import wintypes as w
    dll = ct.WinDLL("winhttp.dll", use_last_error=True, winmode=0x800)  # System32
    handle, number, string, pointer = w.HANDLE, w.DWORD, w.LPCWSTR, ct.c_void_p
    def define(name, result, *args):
        function = getattr(dll, name)
        function.restype, function.argtypes = result, args
    define("WinHttpOpen", handle, string, number, string, string, number)
    define("WinHttpSetTimeouts", w.BOOL, handle, ct.c_int, ct.c_int, ct.c_int, ct.c_int)
    define("WinHttpConnect", handle, handle, string, w.WORD, number)
    define("WinHttpOpenRequest", handle, handle, string, string, string, string, pointer, number)
    define("WinHttpSetOption", w.BOOL, handle, number, pointer, number)
    define("WinHttpSendRequest", w.BOOL, handle, string, number, pointer, number, number, ct.c_size_t)
    define("WinHttpReceiveResponse", w.BOOL, handle, pointer)
    define("WinHttpQueryHeaders", w.BOOL, handle, number, string, pointer, pointer, pointer)
    define("WinHttpReadData", w.BOOL, handle, pointer, number, pointer)
    define("WinHttpCloseHandle", w.BOOL, handle)
    return dll


def _checked(result):
    if not result:
        raise ct.WinError(ct.get_last_error())
    return result


class WindowsHTTPS(HTTPSHandler):
    """One bounded WinHTTP exchange. No cookies, redirects, or automatic credentials."""

    def __init__(self, access, proxy, limit):
        super().__init__()
        self.access, self.proxy, self.limit = access, proxy, limit

    def https_open(self, req):
        url = urlsplit(req.full_url)
        dll = _winhttp()
        timeout = int(req.timeout * 1000)
        with ExitStack() as handles:
            def own(handle):
                _checked(handle)
                handles.callback(dll.WinHttpCloseHandle, handle)
                return handle
            session = own(dll.WinHttpOpen("PDF_Bookmarks", self.access, self.proxy, None, 0))
            _checked(dll.WinHttpSetTimeouts(session, timeout, timeout, timeout, timeout))
            connection = own(dll.WinHttpConnect(session, url.hostname, url.port or 443, 0))
            request = own(dll.WinHttpOpenRequest(connection, req.get_method(), url.path or "/",
                                                 None, None, None, 0x00800000))  # WINHTTP_FLAG_SECURE
            disabled = ct.c_uint32(1 | 2 | 4)
            _checked(dll.WinHttpSetOption(request, 63, ct.byref(disabled), ct.sizeof(disabled)))
            headers = "".join(f"{k}: {v}\r\n" for k, v in req.header_items()
                              if k.lower() in {"accept", "authorization", "content-type"})
            data = req.data
            size = len(data) if data else 0
            _checked(dll.WinHttpSendRequest(request, headers, 0xffffffff, data, size, size, 0))
            _checked(dll.WinHttpReceiveResponse(request, None))
            status, count = ct.c_uint32(), ct.c_uint32(4)
            _checked(dll.WinHttpQueryHeaders(request, 19 | 0x20000000, None, ct.byref(status), ct.byref(count), None))
            if not 200 <= status.value < 300:
                raise HTTPError(req.full_url, status.value, "HTTP response", {}, None)
            headers_out = Message()
            length, count = ct.c_uint32(), ct.c_uint32(4)
            if dll.WinHttpQueryHeaders(request, 5 | 0x20000000, None, ct.byref(length), ct.byref(count), None):
                headers_out["Content-Length"] = str(length.value)
            body = BytesIO()
            chunk = ct.create_string_buffer(64 * 1024)
            while body.tell() <= self.limit:
                wanted = min(len(chunk), self.limit + 1 - body.tell())
                _checked(dll.WinHttpReadData(request, chunk, wanted, ct.byref(count)))
                if not count.value:
                    break
                body.write(chunk.raw[:count.value])
            body.seek(0)
        response = addinfourl(body, headers_out, req.full_url, status.value)
        response.msg = "OK"
        return response


def https_handlers(host, limit):
    """Respect explicit proxy/trust overrides; otherwise let Windows resolve its own routes."""
    env = getproxies_environment()
    explicit = env.get("https") or env.get("all")
    portable = (ProxyHandler(dict(env, https=explicit)),) if explicit else ()
    if sys.platform != "win32" or os.getenv("SSL_CERT_FILE") or os.getenv("SSL_CERT_DIR"):
        return portable
    access, proxy = 4, None  # WINHTTP_ACCESS_TYPE_AUTOMATIC_PROXY includes current-user PAC and bypass rules.
    if proxy_bypass_environment(host, env):
        access = 1  # WINHTTP_ACCESS_TYPE_NO_PROXY
    elif explicit:
        parsed = urlsplit(explicit if "://" in explicit else "http://" + explicit)
        if parsed.scheme != "http" or not parsed.hostname or parsed.username is not None or parsed.password is not None:
            return portable
        access, proxy = 3, parsed.netloc  # WINHTTP_ACCESS_TYPE_NAMED_PROXY
    return ProxyHandler({}), WindowsHTTPS(access, proxy, limit)
