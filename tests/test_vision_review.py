"""The optional visual review sends one image and leaves adoption to the editor."""
import base64
import io
import json
from pathlib import Path
from threading import Event
import unittest
from unittest.mock import patch

from vision_review import chat_endpoint, read_region, region_draft


class VisionReviewTests(unittest.TestCase):
    def test_endpoint_and_credential_separation(self):
        base = "https://example.invalid/v1"
        self.assertEqual(chat_endpoint(base + "/"), base + "/chat/completions")
        self.assertEqual(chat_endpoint(base + "/chat/completions"), base + "/chat/completions")
        for bad in ("http://example.invalid", base + "?key=bad", "https://user@example.invalid/v1"):
            with self.subTest(bad=bad), self.assertRaises(ValueError):
                chat_endpoint(bad)

    @patch("vision_review.build_opener")
    def test_payload_is_one_crop_and_instructions(self, opener):
        row = {"title": "1.2 连续性", "level": 2, "printed_page": 8,
               "box": [100, 150, 900, 230]}
        reply = {"choices": [{"message": {"content": json.dumps({"rows": [row]})}}]}
        opener.return_value.open.return_value = io.BytesIO(json.dumps(reply).encode())
        image = b"synthetic selected crop"
        rows = read_region("https://example.invalid/v1", "vision", "local-demo-key",
                           image, "双栏", Event())
        self.assertEqual(rows, [row])
        request = opener.return_value.open.call_args.args[0]
        payload = json.loads(request.data)
        self.assertEqual(set(payload), {"model", "messages"})
        self.assertEqual(len(payload["messages"]), 1)
        instruction, crop = payload["messages"][0]["content"]
        self.assertIn("双栏", instruction["text"])
        self.assertEqual(crop["image_url"]["url"], "data:image/png;base64," + base64.b64encode(image).decode())
        self.assertNotIn("local-demo-key", request.data.decode())

    @patch("vision_review.build_opener")
    def test_pre_cancelled_request_stays_local(self, opener):
        cancel = Event()
        cancel.set()
        with self.assertRaisesRegex(ValueError, "取消"):
            read_region("https://example.invalid/v1", "vision", "local-key", b"crop", "自动", cancel)
        opener.assert_not_called()

    @patch("vision_review.build_opener")
    def test_document_request_sends_outline_as_reference_and_only_one_page_image(self, opener):
        context = {"目录原页": 3, "原目录参考": [{"title": "旧目录原文", "level": 2, "printed_page": 4}]}
        reply = {"choices": [{"message": {"content": '{"rows":[]}'}}]}
        opener.return_value.open.return_value = io.BytesIO(json.dumps(reply).encode())
        self.assertEqual(read_region("https://example.invalid/v1", "visual", "local-key",
                                     b"page image", "single", Event(), context), [])
        content = json.loads(opener.return_value.open.call_args.args[0].data)["messages"][0]["content"]
        self.assertEqual([part["type"] for part in content], ["text", "image_url"])
        self.assertEqual(json.loads(content[0]["text"].splitlines()[-1]), context)

    def test_coordinates_return_to_original_page_without_inventing_target(self):
        row = {"title": "1.2 连续性", "level": 2, "printed_page": None,
               "box": [0, 250, 500, 750]}
        draft = region_draft([row], Path("sample.pdf"), 22, 2, (.25, 0, .75, 1))
        entry, = draft.entries
        self.assertEqual(entry.source_rect, (.25, .25, .5, .75))
        self.assertEqual(entry.source_page, 2)
        self.assertFalse(entry.confirmed)
        self.assertIsNone(entry.pdf_page)
        self.assertIsNone(entry.printed_page)

    def test_malformed_row_rejects_the_response_as_a_unit(self):
        row = {"title": "绪论", "level": 1, "printed_page": 2, "box": [0, 0, 900, 100]}
        for replacement in ({"title": ""}, {"level": True}, {"printed_page": -1},
                            {"box": [5, 3, 2, 8]}, {"box": [0, 0, 901, 1001]}):
            with self.subTest(replacement=replacement), self.assertRaises(ValueError):
                region_draft([row, row | replacement], Path("sample.pdf"), 22, 2, (0, 0, 1, 1))
