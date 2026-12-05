"""Model discovery tolerates transient reads; billable image submissions stay single-shot."""
from ctypes import memmove
from http.client import IncompleteRead
from io import BytesIO
import os
import socket
import ssl
from threading import Event
import unittest
from unittest.mock import patch
from urllib.error import HTTPError, URLError
from urllib.request import Request

from vision_network import WindowsHTTPS, https_handlers
from vision_review import list_models, read_region


class DiscoveryNetworkTests(unittest.TestCase):
    @patch("vision_review.build_opener")
    def test_transient_get_retries_same_endpoint_then_lists_models(self, opener):
        opener.return_value.open.side_effect = [
            URLError(TimeoutError()), BytesIO(b'{"data":[{"id":"test-vision"}]}')]
        self.assertEqual(list_models("https://provider.invalid/v1", "test", Event()), (("test-vision",), "test-vision"))
        calls = opener.return_value.open.call_args_list
        self.assertEqual([call.args[0].full_url for call in calls], ["https://provider.invalid/v1/models"] * 2)

    @patch("vision_review.build_opener")
    def test_truncated_model_list_retries_but_partial_image_reply_is_not_resubmitted(self, opener):
        def partial():
            response = BytesIO(b'{"data":[')
            response.headers = {"Content-Length": "200"}
            return response
        for failure in (IncompleteRead(b"truncated"), partial()):
            with self.subTest(failure=failure):
                opener.reset_mock()
                opener.return_value.open.side_effect = [failure, BytesIO(b'{"data":[{"id":"one-vision"}]}')]
                self.assertEqual(list_models("https://provider.invalid", "demo", Event()),
                                 (("one-vision",), "one-vision"))
                self.assertEqual(opener.return_value.open.call_count, 2)
        opener.reset_mock()
        opener.return_value.open.side_effect = [partial()]
        with self.assertRaisesRegex(ValueError, "不完整"):
            read_region("https://provider.invalid", "model", "demo", b"fixture", "auto", Event())
        self.assertEqual(opener.return_value.open.call_count, 1)

    @patch("vision_review.build_opener")
    def test_cancel_during_failure_skips_second_request(self, opener):
        stopped = Event()
        def stop(*args, **kwargs):
            stopped.set()
            raise TimeoutError
        opener.return_value.open.side_effect = stop
        with self.assertRaisesRegex(ValueError, "取消"):
            list_models("https://provider.invalid", "test", stopped)
        self.assertEqual(opener.return_value.open.call_count, 1)

    @patch("vision_review.build_opener")
    def test_diagnosis_does_not_show_server_messages_or_send_again(self, opener):
        for error, category in ((FileNotFoundError(2, "private detail", "private.pem"), "本地文件"),
                                (URLError(ssl.SSLCertVerificationError("private detail")), "TLS"),
                                (URLError(socket.gaierror(-2, "private detail")), "DNS"),
                                (HTTPError("", 407, "private detail", {}, None), "代理"),
                                (HTTPError("", 404, "private detail", {}, None), "版本路径")):
            with self.subTest(category=category):
                opener.reset_mock()
                opener.return_value.open.side_effect = error
                with self.assertRaisesRegex(ValueError, category) as result:
                    list_models("https://provider.invalid", "fixture", Event())
                self.assertNotIn("private detail", str(result.exception))
                self.assertEqual(opener.return_value.open.call_count, 1)

    @patch("vision_review.build_opener")
    def test_image_post_is_not_replayed_on_timeout(self, opener):
        opener.return_value.open.side_effect = URLError(TimeoutError())
        with self.assertRaisesRegex(ValueError, "超时"):
            read_region("https://provider.invalid", "model", "fixture", b"sample", "auto", Event())
        self.assertEqual(opener.return_value.open.call_count, 1)

    @patch("vision_network.sys.platform", "win32")
    def test_routes_honor_windows_default_explicit_proxy_bypass_and_custom_ca(self):
        for env, expected in (({}, (4, None)),
                              ({"HTTPS_PROXY":"http://127.0.0.1:8080"}, (3, "127.0.0.1:8080")),
                              ({"ALL_PROXY":"http://127.0.0.1:8080", "NO_PROXY":"provider.invalid"}, (1, None)),
                              ({"SSL_CERT_FILE":"custom-cert"}, None),
                              ({"HTTPS_PROXY":"http://name:pass@proxy.invalid"}, None)):
            with self.subTest(env=env), patch.dict(os.environ, env, clear=True):
                handlers = https_handlers("provider.invalid", 80)
                native = next((h for h in handlers if isinstance(h, WindowsHTTPS)), None)
                self.assertEqual((native.access,native.proxy) if native else None, expected)

    @patch("vision_network._winhttp")
    def test_native_request_reads_only_bounded_bytes_over_https_and_releases_handles(self, winhttp):
        dll = winhttp.return_value
        dll.WinHttpOpen.return_value = 1
        dll.WinHttpConnect.return_value = 2
        dll.WinHttpOpenRequest.return_value = 3
        def query(handle, code, header, result, size, index):
            result._obj.value = 200 if code == (19 | 0x20000000) else 64
            return True
        def read(handle, data, max_count, result):
            self.assertEqual(max_count, 64)
            memmove(data, b"x" * max_count, max_count)
            result._obj.value = max_count
            return True
        dll.WinHttpQueryHeaders.side_effect = query
        dll.WinHttpReadData.side_effect = read
        handler = WindowsHTTPS(4, None, 63)
        request = Request("https://provider.invalid/v1/chat/completions", data=b"test-image",
                          headers={"Authorization": "Bearer fixture", "Content-Type":"application/json"})
        request.timeout = 5
        with handler.https_open(request) as response:
            self.assertEqual(response.read(), b"x" * 64)
            self.assertEqual(response.headers["Content-Length"], "64")
        args = dll.WinHttpSendRequest.call_args.args
        self.assertIn("Bearer fixture", args[1])
        self.assertEqual(args[3:6], (b"test-image", 10, 10))
        self.assertEqual(dll.WinHttpSetOption.call_args.args[2]._obj.value, 7)
        self.assertEqual(dll.WinHttpOpenRequest.call_args.args[-1], 0x00800000)
        self.assertEqual([c.args[0] for c in dll.WinHttpCloseHandle.call_args_list], [3,2,1])
