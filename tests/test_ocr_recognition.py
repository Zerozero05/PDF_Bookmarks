"""Scanned-directory OCR regressions use synthetic PDFs and local fake outputs."""

from pathlib import Path
import sys
import tempfile
from types import SimpleNamespace
import threading
import unittest
from unittest.mock import patch

import numpy as np
import pymupdf

import toc_generation as generation


def output(rows):
    boxes = np.array([[[20, 50 + i * 30], [260, 50 + i * 30],
                       [260, 70 + i * 30], [20, 70 + i * 30]] for i in range(len(rows))])
    return SimpleNamespace(boxes=boxes, txts=rows, scores=[.98] * len(rows))


class OCRRecognitionTests(unittest.TestCase):
    def setUp(self):
        temporary = tempfile.TemporaryDirectory(prefix="pdf-bookmarks-ocr-")
        self.addCleanup(temporary.cleanup)
        self.pdf = Path(temporary.name) / "扫描目录.pdf"
        with pymupdf.open() as document:
            for _ in range(5):
                document.new_page(width=300, height=400)
            document.save(self.pdf)
        self.original = self.pdf.read_bytes()

    def recognize(self, upright, classified):
        class Engine:
            use_cls = True

            def __call__(self, image, use_cls=None, **kwargs):
                if use_cls is not None:
                    self.use_cls = use_cls
                return output(classified if self.use_cls else upright)

        engine = Engine()
        with patch.object(generation, "_engine", return_value=engine):
            draft = generation.generate_toc(self.pdf, toc_start=1, toc_end=1, offset=1)
        self.assertEqual(self.pdf.read_bytes(), self.original)
        self.assertFalse(any(entry.confirmed for entry in draft.entries))
        self.assertTrue(engine.use_cls, "OCR retry must restore angle-classification state")
        return draft

    def test_ocr_blas_limit_respects_process_settings_and_unwinds_on_import_error(self):
        key = "OPENBLAS_NUM_THREADS"
        for defined in ("", key, "OMP_NUM_THREADS", "GOTO_NUM_THREADS", "OPENBLAS_DEFAULT_NUM_THREADS"):
            env = {defined: "4"} if defined else {}
            expected = env.copy() if defined else {key: "1"}
            seen = []

            def unavailable(name, *_args, **_kwargs):
                seen.append((name, env.copy()))
                raise ImportError("unavailable")

            with patch.object(generation, "os", SimpleNamespace(environ=env)):
                with patch("builtins.__import__", side_effect=unavailable):
                    with self.assertRaises(ImportError):
                        generation._ocr_arrays()
                self.assertEqual(seen, [("numpy", expected)])
                self.assertEqual(env, {defined: "4"} if defined else {})
                self.assertIs(generation._ocr_arrays(), np)
                self.assertEqual(env, {defined: "4"} if defined else {})

    def test_only_identical_classification_pixels_avoid_second_read(self):
        # Same crop dimensions and almost identical pixels must still permit correction.
        rows = ["Contents", "第一章 基础 .... 1", "§1.1 定义 .... 2"]
        crops = [np.zeros((5, 7, 3), dtype=np.uint8) for _ in rows]

        class LocalOCR:
            use_cls = True

            def __init__(self, params):
                self.calls = []

            def run_ocr_steps(self, image, record):
                return None, SimpleNamespace(img_list=self.aligned), output(rows), crops

            def __call__(self, image, use_cls):
                self.calls.append(use_cls)
                return self.run_ocr_steps(image, {})[2]

        module = SimpleNamespace(RapidOCR=LocalOCR, __file__=str(self.pdf))
        with patch.dict(sys.modules, rapidocr=module), patch.object(generation, "_OCR", None), \
                patch.object(Path, "is_file", return_value=True):
            engine = generation._engine()
        changed = [item.copy() for item in crops]
        changed[-1][0, 0, 0] = 1
        with pymupdf.open(self.pdf) as document:
            pix = document[0].get_pixmap()
        with patch.object(generation, "_engine", return_value=engine):
            for aligned, calls in (([item.copy() for item in crops], [True]),
                                   (changed, [True, False]), (crops[:2], [True, False]),
                                   (None, [True, False]), (crops, [True])):
                engine.aligned = aligned
                engine.calls.clear()
                self.assertEqual(len(generation._ocr_lines(pix)), 3)
                self.assertEqual(engine.calls, calls)

    def test_inverted_toc_restores_reading_order_and_original_source_location(self):
        reversed_rows = ["9 Solutions 5", "5 Equations 4", "4 Geometry 3", "Contents"]
        corrected = ["Contents", "1 Geometry 2", "2 Equations 3", "3 Solutions 4"]
        with pymupdf.open(self.pdf) as document:
            pix = document[0].get_pixmap()
        with patch.object(generation, "_engine") as factory:
            engine = factory.return_value
            engine.use_cls = True
            engine.same_orientation = True
            engine.mostly_inverted = True
            engine.side_effect = [output(reversed_rows), output(corrected)]
            lines = generation._ocr_lines(pix, column_mode="single")
            self.assertEqual([row[1] for row in generation._parse(lines)], [2, 3, 4])
            self.assertEqual(lines[1].rect, (40, 300, 280, 320))
            self.assertGreater(lines[1].rect[1], lines[2].rect[1])
            self.assertTrue(engine.use_cls)
        self.assertEqual(self.pdf.read_bytes(), self.original)

    def test_wrong_orientation_vote_does_not_replace_good_or_more_complete_rows(self):
        good = ["Contents", "1 Geometry 2", "2 Equations 3", "3 Solutions 4"]
        bad = ["9 Solutions 5", "5 Equations 4", "4 Geometry 3", "Contents"]
        with pymupdf.open(self.pdf) as document:
            pix = document[0].get_pixmap()
        with patch.object(generation, "_engine") as factory:
            engine = factory.return_value
            engine.use_cls = True
            engine.same_orientation = True
            for original, vote, retry in ((bad, False, None), (good, True, None),
                                          (bad, True, good[:-1]), (bad, True, bad)):
                engine.mostly_inverted = vote
                engine.reset_mock()
                engine.side_effect = [output(original)] + ([output(retry)] if retry else [])
                lines = generation._ocr_lines(pix)
                self.assertEqual([row.text for row in lines], original)
                self.assertEqual(engine.call_count, 2 if retry else 1)

    def test_detection_without_recognized_text_retries_and_reports_unreadable_rows(self):
        good = output(["Contents", "第一章 基础 .... 1", "第二章 定义 .... 2"])
        detected = SimpleNamespace(boxes=good.boxes, scores=good.scores)
        with pymupdf.open(self.pdf) as document:
            pix = document[0].get_pixmap()
        with patch.object(generation, "_engine") as factory:
            engine = factory.return_value
            engine.use_cls = True
            engine.same_orientation = False
            for pair in ((detected, good), (good, detected)):
                engine.side_effect = pair
                self.assertEqual(len(generation._ocr_lines(pix)), 3)
            engine.side_effect = [detected, detected]
            with self.assertRaisesRegex(generation.BookmarkError, "文字区域"):
                generation._ocr_lines(pix)
            self.assertTrue(engine.use_cls)

    def test_rejected_page_turn_keeps_the_original_retry_and_cancellation(self):
        bad = ["9 Solutions 5", "5 Equations 4", "4 Geometry 3", "Contents"]
        good = ["Contents", "1 Geometry 2", "2 Equations 3", "3 Solutions 4"]
        cancel = threading.Event()
        with pymupdf.open(self.pdf) as document:
            pix = document[0].get_pixmap()
        with patch.object(generation, "_engine") as factory:
            engine = factory.return_value
            engine.use_cls = True

            def scan(image, use_cls):
                engine.use_cls = use_cls
                engine.mostly_inverted = engine.call_count == 1
                engine.same_orientation = engine.call_count == 2
                if not use_cls:
                    return output(good)
                return output(bad if engine.mostly_inverted else good[:2])

            engine.side_effect = scan
            self.assertEqual([line.text for line in generation._ocr_lines(pix)], good)
            self.assertEqual([call.kwargs["use_cls"] for call in engine.call_args_list], [True, True, False])
            self.assertTrue(engine.use_cls)
            engine.reset_mock()

            def stop_early(image, use_cls):
                cancel.set()
                return scan(image, use_cls)

            engine.side_effect = stop_early
            with self.assertRaisesRegex(generation.BookmarkError, "取消"):
                generation._ocr_lines(pix, cancel)
            self.assertEqual(engine.call_count, 1)
            self.assertTrue(engine.use_cls)

    def test_upright_toc_rows_mistakenly_rotated_are_recovered(self):
        upright = ["Contents", "第一章 基础 .... 1", "§1.1 定义 .... 2", "第二章 应用 .... 3", "§2.1 示例 .... 4"]
        classified = ["Contents", "第一章 基础 .... 1", "乙…………错误§", "乱…………转翻", "§2.1 示例 .... 4"]
        draft = self.recognize(upright, classified)
        self.assertEqual([entry.title for entry in draft.entries],
                         ["目录", "第一章 基础", "1.1 定义", "第二章 应用", "2.1 示例"])
        self.assertEqual([entry.pdf_page for entry in draft.entries], [1, 2, 3, 4, 5])

    def test_upside_down_scans_keep_better_angle_corrected_result(self):
        classified = ["Contents", "第一章 基础 .... 1", "§1.1 定义 .... 2", "第二章 应用 .... 3", "§2.1 示例 .... 4"]
        upright = ["错误", "乱……第", "己……§", "错误", "错误"]
        draft = self.recognize(upright, classified)
        self.assertEqual([entry.title for entry in draft.entries],
                         ["目录", "第一章 基础", "1.1 定义", "第二章 应用", "2.1 示例"])

    def test_normal_ocr_with_equal_alternatives_keeps_existing_mapping_and_titles(self):
        rows = ["Contents", "第一章 基础 .... 1", "§1.1 定义 .... 2"]
        draft = self.recognize(rows, rows)
        self.assertEqual(draft.mapping, {"offset": 1})
        self.assertEqual([entry.title for entry in draft.entries], ["目录", "第一章 基础", "1.1 定义"])

    def refine(self, old, new, score=.999):
        image = np.full((100, 300, 3), 255, dtype=np.uint8)
        image[50:70, 25:105] = 0
        for x in range(125, 260, 10):
            image[60:62, x:x + 2] = 0
        pix = pymupdf.Pixmap(pymupdf.csRGB, 300, 100, image.tobytes(), False)
        line = generation._Line(old + " ...... 12", 20, 60, 20, .8)
        engine = SimpleNamespace(
            cls_and_rotate=lambda crops: (crops, None),
            recognize_txt=lambda crops: SimpleNamespace(txts=[new], scores=[score]),
        )
        generation._refine_ocr_titles(pix, [line], engine, None)
        return line

    def test_short_title_retry_recovers_missing_character_and_keeps_page(self):
        line = self.refine("第章基础", "第一章 基础")
        self.assertEqual(generation._parse([line])[0][:2], ("第一章基础", 12))
        self.assertEqual(line.score, .8, "Title-only recognition must retain the page confidence cap")

    def test_short_title_retry_rejects_truncation_despite_high_confidence(self):
        line = self.refine("部分习题答案和提示", "部分习题答案和提")
        self.assertEqual(generation._parse([line])[0][:2], ("部分习题答案和提示", 12))

    def test_short_title_retry_does_not_change_existing_numbers(self):
        for old, new in (("§1.1 基础", "§1.11 基础"), ("第一章 基础", "第二章 基础"),
                         ("1.11 基础", "11.1 基础"), ("1.2.3 基础", "12.3 基础"),
                         ("第一节 基础", "第二节 基础"), ("§1 基础知识", "§2 基础知识"),
                         ("Section 1.11 Basics", "Section 11.1 Basics")):
            with self.subTest(old=old):
                line = self.refine(old, new)
                self.assertEqual(generation._parse([line])[0][0], generation._clean(old))

    def test_short_title_retry_allows_spacing_and_dot_normalization(self):
        line = self.refine("§1．1 基础", "1.1 基础知识")
        self.assertEqual(generation._parse([line])[0][:2], ("1.1 基础知识", 12))
        self.assertEqual(line.score, .8)

    def test_short_title_retry_rejects_numeric_unrelated_and_low_score_text(self):
        for new, score in (("12", .999), ("完全无关的其他标题", .999), ("第一章 基础", .7)):
            with self.subTest(new=new):
                line = self.refine("第章基础", new, score)
                self.assertEqual(generation._parse([line])[0][0], "第章基础")

    def test_cancellation_during_orientation_retry_restores_engine_state(self):
        cancel = threading.Event()

        class Engine:
            use_cls = True

            def __call__(self, image, use_cls=None):
                self.use_cls = use_cls
                cancel.set()
                return output(["Contents", "第一章 基础 .... 1", "§1.1 定义 .... 2"])

        engine = Engine()
        with patch.object(generation, "_engine", return_value=engine):
            with self.assertRaisesRegex(generation.BookmarkError, "取消"):
                generation.generate_toc(self.pdf, toc_start=1, toc_end=1, offset=1, cancel=cancel)
        self.assertTrue(engine.use_cls)
        self.assertEqual(self.pdf.read_bytes(), self.original)

    def test_failure_during_orientation_retry_restores_engine_state(self):
        class Engine:
            use_cls = True

            def __call__(self, image, use_cls=None):
                self.use_cls = use_cls
                if not use_cls:
                    raise RuntimeError("OCR retry failed")
                return output(["Contents", "第一章 基础 .... 1", "§1.1 定义 .... 2"])

        engine = Engine()
        with pymupdf.open(self.pdf) as document:
            pix = document[0].get_pixmap()
        with patch.object(generation, "_engine", return_value=engine):
            with self.assertRaisesRegex(RuntimeError, "OCR retry failed"):
                generation._ocr_lines(pix)
        self.assertTrue(engine.use_cls)
        self.assertEqual(self.pdf.read_bytes(), self.original)


if __name__ == "__main__":
    unittest.main()
