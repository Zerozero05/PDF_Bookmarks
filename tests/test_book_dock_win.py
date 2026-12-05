"""Win32 monitor geometry in virtual desktop coordinates, including the caption and frame."""
import ctypes
from ctypes import wintypes
import unittest
from unittest.mock import Mock, patch

import book_dock_win


class ExteriorBoundsTests(unittest.TestCase):
    def test_signed_monitor_uses_both_ends_of_dpi_converted_visible_frame(self):
        owner, user, dwm = Mock(), Mock(), Mock()
        owner.winfo_ismapped.return_value = True
        work = wintypes.RECT(-1600, 50, 0, 900)

        def monitor_info(handle, info):
            obj = ctypes.cast(info, ctypes.POINTER(book_dock_win._MonitorInfo)).contents
            obj.rcWork = work
            return True

        def put_rect(pointer, edges):
            rect = ctypes.cast(pointer, ctypes.POINTER(wintypes.RECT)).contents
            rect.left, rect.top, rect.right, rect.bottom = edges

        def visible(hwnd, attribute, pointer, size):
            put_rect(pointer, (-2500, 180, -1500, 1340))
            return 0

        def dpi(hwnd, pointer):
            point = ctypes.cast(pointer, ctypes.POINTER(wintypes.POINT)).contents
            point.x, point.y = point.x // 2, point.y // 2
            return True

        user.GetMonitorInfoW.side_effect = monitor_info
        dwm.DwmGetWindowAttribute.side_effect = visible
        user.PhysicalToLogicalPointForPerMonitorDPI.side_effect = dpi
        with patch.object(book_dock_win, "_api", return_value=(user, dwm)), \
                patch.object(book_dock_win.sys, "platform", "win32"):
            self.assertEqual(book_dock_win.exterior_bounds(owner, "left", 200), (-1450, 90, 200, 580))
            self.assertEqual(book_dock_win.exterior_bounds(owner, "right", 200), (-750, 90, 200, 580))
            work.top = 95
            self.assertIsNone(book_dock_win.exterior_bounds(owner, "right", 200))
            work.top, work.bottom = 50, 665
            self.assertIsNone(book_dock_win.exterior_bounds(owner, "left", 200))
            work.bottom = 900
            dwm.DwmGetWindowAttribute.return_value = -1
            dwm.DwmGetWindowAttribute.side_effect = None
            self.assertIsNone(book_dock_win.exterior_bounds(owner, "right", 200))
            dwm.DwmGetWindowAttribute.side_effect = visible
            user.PhysicalToLogicalPointForPerMonitorDPI.side_effect = [True, False]
            self.assertIsNone(book_dock_win.exterior_bounds(owner, "right", 200))
