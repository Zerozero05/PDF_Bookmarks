"""Regressions for reading order, unprinted chapter pages and selective adoption."""
from pathlib import Path
import unittest

from editor_session import UndoHistory
from review_tools import diagnose_draft
from toc_generation import Draft, DraftEntry, _column_reading_order, _Line, _parse


def row(text, column, y, *, width=90):
    left = 210 if column == 1 else 0
    x = left + 10
    return _Line(text, x, y, 10, .97, column=column, left=left, right=left + 200,
                 rect=(x, y - 5, x + width, y + 5))


class BandedDirectoryTests(unittest.TestCase):
    def test_read_each_pair_of_columns_before_the_next_chapter(self):
        header = row("第二章 周期解", -1, 50, width=280)
        cells = [row("上左 ... 3", 0, 10), row("下左 ... 6", 0, 75),
                 row("上右 ... 4", 1, 12), row("下右 ... 9", 1, 77)]
        lines = _column_reading_order([header], cells)
        layout, sources = [], []
        results = _parse(lines, layout=layout, sources=sources)
        self.assertEqual([r[1] for r in results], [3, 4, None, 6, 9])
        self.assertEqual(results[2][0].replace(" ", ""), "第二章周期解")
        self.assertEqual(sources[2], header.rect)
        self.assertEqual(len(layout), len(sources))

        number = row("5", 1, 51)
        with_number = _column_reading_order([header], cells[:2] + [cells[2], number, cells[3]])
        results = _parse(with_number, layout=[])
        self.assertEqual([r[1] for r in results], [3, 4, 5, 6, 9])

    def test_long_wrap_keeps_source_bounds_and_stays_in_its_column(self):
        start = row("关于一个非线性系统的", 0, 10, width=150)
        end = row("稳定性判据 ... 7", 0, 23)
        sources = []
        parsed = _parse([start, end], sources=sources)
        self.assertEqual(parsed[0][:2], ("关于一个非线性系统的 稳定性判据", 7))
        self.assertEqual(sources[0], (10, 5, 160, 28))
        for other in (row("1.2 新标题 ... 8", 0, 23), row("独立条目 ... 8", 1, 23)):
            parsed = _parse([start, other])
            self.assertEqual(len(parsed), 1)
            self.assertNotIn(start.text, parsed[0][0])

    def test_gap_reports_both_printed_labels(self):
        draft = Draft(Path("synthetic.pdf"), 12, [
            DraftEntry(1, "第一章 方法", 1, 1), DraftEntry(2, "1.1 定义", 1, 1),
            DraftEntry(2, "1.4 算法", 4, 4)], [], None, "text", [])
        gaps = [issue for issue in diagnose_draft(draft) if issue.code == "number_gap"]
        self.assertEqual(len(gaps), 1)
        self.assertIn("1.1 跳到 1.4", gaps[0].message)


class SelectiveAdoptionHistoryTests(unittest.TestCase):
    def test_review_position_follows_the_undo_branch_and_limit(self):
        history = UndoHistory(limit=2)
        history.reset({"title": "old"})
        view = ("查询", "校对疑点", [1], "1", 0., .4)
        history.record({"title": "adopted"}, view_before=view)
        self.assertEqual(history.undo(), {"title": "old"})
        self.assertEqual(history.review_view, view)
        self.assertEqual(history.redo(), {"title": "adopted"})
        self.assertIsNone(history.review_view)
        history.undo()
        history.record({"title": "manual"})
        self.assertFalse(history.can_redo)
        history.record({"title": "later"})
        self.assertEqual(history.undo(), {"title": "manual"})
        self.assertFalse(history.can_undo)
        self.assertIsNone(history.review_view)
