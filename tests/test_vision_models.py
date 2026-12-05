"""Model discovery keeps the provider's IDs and only recommends plausible image-chat candidates."""
import io
import json
import unittest
from threading import Event
from unittest.mock import patch
from urllib.error import HTTPError

from vision_review import _MODEL_LIST_BYTES, list_models


class VisionModelListTests(unittest.TestCase):
    @patch("vision_review.build_opener")
    def test_lists_ids_without_images_and_keeps_provider_prefix(self, opener):
        base = "https://test.invalid/compatible/v1"
        data = {"data": [{"id": "z-Vision"}, {"id": "A-embedding"}, {"id": "z-Vision"}, {}, None]}
        for service in (base + "/", base + "/chat/completions"):
            with self.subTest(service=service):
                opener.return_value.open.return_value = io.BytesIO(json.dumps(data).encode())
                self.assertEqual(list_models(service, "demo", Event()), (("A-embedding", "z-Vision"), "z-Vision"))
                request = opener.return_value.open.call_args.args[0]
                self.assertEqual((request.get_method(), request.full_url, request.data),
                                 ("GET", base + "/models", None))
                self.assertEqual(request.get_header("Authorization"), "Bearer demo")
                redirect_handler = opener.call_args.args[0]
                self.assertIsNone(redirect_handler.redirect_request(
                    request, None, 302, "", {}, "https://other.invalid/models"))

    @patch("vision_review.build_opener")
    def test_candidate_prefers_stated_input_and_never_defaults_to_an_unrelated_service(self, opener):
        capable = {"id": "private-model", "architecture": {"input_modalities": ["text", "image"],
                   "output_modalities": ["text"]}, "endpoints": ["/v1/chat/completions"]}
        text_only = {"id": "misleading-vision", "architecture": {"input_modalities": ["text"]}}
        generation = {"id": "image-maker", "architecture": {"input_modalities": ["image"],
                      "output_modalities": ["image"]}}
        for rows, expected in (
                ([{"id": "qwen-vl"}, capable, text_only, generation], "private-model"),
                ([{"id": "embedding-one"}, {"id": "whisper-audio"}, text_only, generation], ""),
                ([{"id": "private-deployment"}, {"id": "text-embedding"}], "private-deployment"),
                ([{"id": "unknown-one"}, {"id": "unknown-two"}], "")):
            with self.subTest(rows=rows):
                opener.return_value.open.return_value = io.BytesIO(json.dumps({"data": rows}).encode())
                names, candidate = list_models("https://test.invalid", "demo", Event())
                self.assertCountEqual(names, [row["id"] for row in rows])
                self.assertEqual(candidate, expected)

    @patch("vision_review.build_opener")
    def test_official_account_aliases_are_pinned_only_when_listed_and_eligible(self, opener):
        sol, astra, mini = "gpt-6.2-sol", "gpt-6.2-astra", "gpt-4.1-mini"
        other = [{"id": "text-embedding"}, {"id": mini}]
        for rows, first, candidate in (
                (other + [{"id": astra}, {"id": sol}], (sol, astra), sol),
                (other + [{"id": astra}], (astra,), astra),
                (other + [{"id": astra}, {"id": sol, "input_modalities": ["text"]}], (astra,), astra),
                (other, (mini,), mini)):
            with self.subTest(rows=rows):
                opener.return_value.open.return_value = io.BytesIO(json.dumps({"data": rows}).encode())
                names, selected = list_models("https://API.OPENAI.COM:443/v1/chat/completions", "demo", Event())
                self.assertCountEqual(names, [row["id"] for row in rows])
                self.assertEqual((names[:len(first)], selected), (first, candidate))

    @patch("vision_review.build_opener")
    def test_invalid_or_cancelled_input_does_not_connect(self, opener):
        cancel = Event()
        cancel.set()
        for endpoint, key, stopped in (("http://test.invalid", "demo", Event()),
                                       ("https://test.invalid/?key=query", "demo", Event()),
                                       ("https://test.invalid", "demo\nextra", Event()),
                                       ("https://test.invalid", "demo", cancel)):
            with self.subTest(endpoint=endpoint), self.assertRaises(ValueError):
                list_models(endpoint, key, stopped)
        opener.assert_not_called()

    @patch("vision_review.build_opener")
    def test_malformed_endpoint_and_echoed_secret_never_appear_in_the_form(self, opener):
        key = "local-fixture-only"
        for bad in (f"https://{key}＠example.invalid/v1", f"https://test.invalid:{key}"):
            with self.assertRaises(ValueError) as result:
                list_models(bad, key, Event())
            self.assertNotIn(key, str(result.exception))
        opener.assert_not_called()
        rows = [{"id": key}, {"id": "invalid-" + key}, {"id": "vision-test"}]
        opener.return_value.open.return_value = io.BytesIO(json.dumps({"data": rows}).encode())
        self.assertEqual(list_models("https://test.invalid", key, Event()), (("vision-test",), "vision-test"))

    @patch("vision_review.build_opener")
    def test_unsupported_empty_and_oversized_lists(self, opener):
        for raw in (b'{"data":{}}', b'{"error": "private server message"}', b"?" * (_MODEL_LIST_BYTES + 1)):
            opener.return_value.open.return_value = io.BytesIO(raw)
            with self.assertRaisesRegex(ValueError, "填写模型名称"):
                list_models("https://test.invalid", "demo", Event())
        opener.return_value.open.return_value = io.BytesIO(b'{"data":[]}')
        self.assertEqual(list_models("https://test.invalid", "demo", Event()), ((), ""))
        opener.return_value.open.side_effect = HTTPError(
            "https://test.invalid/models", 401, "server detail", {}, io.BytesIO(b"sensitive response"))
        with self.assertRaisesRegex(ValueError, "HTTP 401") as result:
            list_models("https://test.invalid", "demo", Event())
        self.assertNotIn("server detail", str(result.exception))
        self.assertNotIn("sensitive response", str(result.exception))
