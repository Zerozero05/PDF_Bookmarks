"""Attach the book panel to the owner's visible frame on its current Windows monitor."""
import ctypes
from ctypes import wintypes
from functools import lru_cache
import sys


class _MonitorInfo(ctypes.Structure):
    _fields_ = [("cbSize", wintypes.DWORD), ("rcMonitor", wintypes.RECT),
                ("rcWork", wintypes.RECT), ("dwFlags", wintypes.DWORD)]


@lru_cache(maxsize=1)
def _api():
    user = ctypes.WinDLL("user32", use_last_error=True)
    dwm = ctypes.WinDLL("dwmapi", use_last_error=True)
    hwnd, rect, point = wintypes.HWND, ctypes.POINTER(wintypes.RECT), ctypes.POINTER(wintypes.POINT)
    signatures = (
        (user.GetAncestor, hwnd, [hwnd, wintypes.UINT]),
        (user.MonitorFromWindow, wintypes.HANDLE, [hwnd, wintypes.DWORD]),
        (user.GetMonitorInfoW, wintypes.BOOL, [wintypes.HANDLE, ctypes.POINTER(_MonitorInfo)]),
        (user.PhysicalToLogicalPointForPerMonitorDPI, wintypes.BOOL, [hwnd, point]),
        (user.GetWindowLongPtrW, ctypes.c_ssize_t, [hwnd, ctypes.c_int]),
        (user.SetWindowLongPtrW, ctypes.c_ssize_t, [hwnd, ctypes.c_int, ctypes.c_ssize_t]),
        (user.SetWindowPos, wintypes.BOOL, [hwnd, hwnd, ctypes.c_int, ctypes.c_int,
                                            ctypes.c_int, ctypes.c_int, wintypes.UINT]),
        (dwm.DwmGetWindowAttribute, ctypes.c_long, [hwnd, wintypes.DWORD, rect, wintypes.DWORD]),
    )
    for function, result, args in signatures:
        function.restype, function.argtypes = result, args
    return user, dwm


def exterior_bounds(owner, side, width):
    """Fit the entire visible owner frame on one side, in SetWindowPos coordinates."""
    if sys.platform != "win32" or not owner.winfo_ismapped():
        return None
    user, dwm = _api()
    hwnd = user.GetAncestor(owner.winfo_id(), 2)  # GA_ROOT, including the native title bar.
    monitor = user.MonitorFromWindow(hwnd, 2)  # MONITOR_DEFAULTTONEAREST
    info = _MonitorInfo()
    info.cbSize = ctypes.sizeof(info)
    frame = wintypes.RECT()
    if not monitor or not user.GetMonitorInfoW(monitor, ctypes.byref(info)):
        return None

    # DWMWA_EXTENDED_FRAME_BOUNDS excludes invisible resize borders. It uses
    # physical pixels, so convert both corners before comparing with rcWork.
    if dwm.DwmGetWindowAttribute(hwnd, 9, ctypes.byref(frame), ctypes.sizeof(frame)) != 0:
        return None
    first = wintypes.POINT(frame.left, frame.top)
    last = wintypes.POINT(frame.right, frame.bottom)
    if (not user.PhysicalToLogicalPointForPerMonitorDPI(hwnd, ctypes.byref(first))
            or not user.PhysicalToLogicalPointForPerMonitorDPI(hwnd, ctypes.byref(last))):
        return None

    work = info.rcWork
    x = first.x - width if side == "left" else last.x
    if (x < work.left or x + width > work.right or first.y < work.top
            or last.y > work.bottom or last.y <= first.y):
        return None
    return x, first.y, width, last.y - first.y


def attach(owner, popup):
    """Make a separately mapped Tk wrapper an owned tool window that accepts keyboard focus."""
    user, _ = _api()
    parent = user.GetAncestor(owner.winfo_id(), 2)
    panel = user.GetAncestor(popup.winfo_id(), 2)
    if not panel or not parent or panel == parent:
        raise OSError("书籍侧栏尚无独立的原生窗口。")
    style = user.GetWindowLongPtrW(panel, -20)
    # TOOLWINDOW, without APPWINDOW or NOACTIVATE: no taskbar entry; rows can receive focus.
    style = (style | 0x80) & ~(0x40000 | 0x08000000)
    for field, value in ((-8, parent), (-20, style)):
        ctypes.set_last_error(0)
        if not user.SetWindowLongPtrW(panel, field, value) and ctypes.get_last_error():
            raise ctypes.WinError(ctypes.get_last_error())
    # FRAMECHANGED | NOMOVE | NOSIZE | NOZORDER | NOACTIVATE
    if not user.SetWindowPos(panel, None, 0, 0, 0, 0, 0x37):
        raise ctypes.WinError(ctypes.get_last_error())
    popup._book_dock_hwnd = panel


def move(popup, bounds):
    """Position only the attached wrapper, in signed screen coordinates, retaining focus."""
    user, _ = _api()
    panel = user.GetAncestor(popup.winfo_id(), 2)
    if not panel or panel != getattr(popup, "_book_dock_hwnd", None):
        raise OSError("书籍侧栏的原生窗口已变更。")
    if not user.SetWindowPos(panel, None, *bounds, 0x14):  # NOZORDER | NOACTIVATE
        raise ctypes.WinError(ctypes.get_last_error())
