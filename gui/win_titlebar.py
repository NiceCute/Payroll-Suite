"""Đồng bộ tức thì màu thanh tiêu đề (Non-Client Title Bar) Windows 10/11 theo chế độ Sáng/Tối."""

from __future__ import annotations

import ctypes
from ctypes import wintypes
import sys
from typing import Any

from PySide6.QtCore import Qt
from PySide6.QtGui import QWindow
from PySide6.QtWidgets import QApplication, QWidget

DWMWA_USE_IMMERSIVE_DARK_MODE = 20
DWMWA_USE_IMMERSIVE_DARK_MODE_FALLBACK = 19
WM_NCACTIVATE = 0x0086

SWP_NOSIZE, SWP_NOMOVE, SWP_NOZORDER = 0x0001, 0x0002, 0x0004
SWP_NOACTIVATE, SWP_FRAMECHANGED, SWP_NOOWNERZORDER = 0x0010, 0x0020, 0x0200
SWP_FRAME_FLAGS = SWP_NOMOVE | SWP_NOSIZE | SWP_NOZORDER | SWP_NOOWNERZORDER | SWP_NOACTIVATE | SWP_FRAMECHANGED

RDW_INVALIDATE, RDW_UPDATENOW, RDW_FRAME = 0x0001, 0x0100, 0x0400
RDW_FRAME_FLAGS = RDW_FRAME | RDW_INVALIDATE | RDW_UPDATENOW

_NON_TITLED_TYPES = (
    Qt.WindowType.Popup, Qt.WindowType.ToolTip, Qt.WindowType.SplashScreen,
    Qt.WindowType.SubWindow, Qt.WindowType.Desktop,
)


def _bind(fn: Any, argtypes: list[Any], restype: Any) -> Any:
    fn.argtypes = argtypes
    fn.restype = restype
    return fn


class _Win32TitlebarApi:
    """Ràng buộc đầy đủ chữ ký 64-bit (argtypes & restype) cho DWM/User32."""

    def __init__(self) -> None:
        dwmapi, user32 = ctypes.WinDLL("dwmapi"), ctypes.WinDLL("user32")
        c_int, rect_p, hwnd_t = ctypes.c_int, ctypes.POINTER(wintypes.RECT), wintypes.HWND
        msg_args = [hwnd_t, wintypes.UINT, wintypes.WPARAM, wintypes.LPARAM]
        dwm_args = [hwnd_t, wintypes.DWORD, wintypes.LPCVOID, wintypes.DWORD]
        swp_args = [hwnd_t, hwnd_t, c_int, c_int, c_int, c_int, wintypes.UINT]
        self.DwmSetWindowAttribute = _bind(dwmapi.DwmSetWindowAttribute, dwm_args, wintypes.LONG)
        self.SetWindowPos = _bind(user32.SetWindowPos, swp_args, wintypes.BOOL)
        self.RedrawWindow = _bind(user32.RedrawWindow, [wintypes.HWND, rect_p, wintypes.HRGN, wintypes.UINT], wintypes.BOOL)
        self.DefWindowProcW = _bind(user32.DefWindowProcW, msg_args, wintypes.LPARAM)
        self.SendMessageW = _bind(user32.SendMessageW, msg_args, wintypes.LPARAM)
        self.GetForegroundWindow = _bind(user32.GetForegroundWindow, [], wintypes.HWND)
        self.GetActiveWindow = _bind(user32.GetActiveWindow, [], wintypes.HWND)
        self.IsWindow = _bind(user32.IsWindow, [wintypes.HWND], wintypes.BOOL)
        self.IsWindowVisible = _bind(user32.IsWindowVisible, [wintypes.HWND], wintypes.BOOL)


_win32_api: _Win32TitlebarApi | None = None


def _get_win32_api() -> _Win32TitlebarApi | None:
    global _win32_api
    if sys.platform != "win32":
        return None
    if _win32_api is None:
        _win32_api = _Win32TitlebarApi()
    return _win32_api


def _has_standard_titlebar(flags: Qt.WindowType) -> bool:
    if bool(flags & Qt.WindowType.FramelessWindowHint):
        return False
    return (flags & Qt.WindowType.WindowType_Mask) not in _NON_TITLED_TYPES


def _extract_hwnd(window_or_widget: QWindow | QWidget | None) -> int:
    if isinstance(window_or_widget, QWidget):
        if not window_or_widget.isWindow() or not window_or_widget.isVisible():
            return 0
        if not _has_standard_titlebar(window_or_widget.windowFlags()):
            return 0
        handle = window_or_widget.windowHandle()
        return int(handle.winId()) if handle is not None and handle.isVisible() else 0
    if isinstance(window_or_widget, QWindow):
        if not window_or_widget.isVisible() or not _has_standard_titlebar(window_or_widget.flags()):
            return 0
        return int(window_or_widget.winId())
    return 0


def apply_window_titlebar(window_or_widget: QWindow | QWidget | None, dark: bool) -> bool:
    """Đặt DWM dark/light title bar và ép Windows 10 vẽ lại Non-Client ngay lập tức."""
    if sys.platform != "win32":
        return False
    hwnd = _extract_hwnd(window_or_widget)
    api = _get_win32_api()
    if hwnd <= 0 or api is None or not api.IsWindow(hwnd) or not api.IsWindowVisible(hwnd):
        return False
    val = ctypes.c_int(1 if dark else 0)
    size = ctypes.sizeof(val)
    hr = api.DwmSetWindowAttribute(hwnd, DWMWA_USE_IMMERSIVE_DARK_MODE, ctypes.byref(val), size)
    if hr != 0:
        hr = api.DwmSetWindowAttribute(hwnd, DWMWA_USE_IMMERSIVE_DARK_MODE_FALLBACK, ctypes.byref(val), size)
    if hr != 0:
        return False
    is_active = hwnd in (int(api.GetForegroundWindow() or 0), int(api.GetActiveWindow() or 0))
    first, second = (0, 1) if is_active else (1, 0)
    api.SetWindowPos(hwnd, 0, 0, 0, 0, 0, SWP_FRAME_FLAGS)
    api.DefWindowProcW(hwnd, WM_NCACTIVATE, first, 0)
    api.DefWindowProcW(hwnd, WM_NCACTIVATE, second, 0)
    api.RedrawWindow(hwnd, None, None, RDW_FRAME_FLAGS)
    return True


def sync_app_titlebars(app: QApplication | None, dark: bool) -> int:
    """Đồng bộ thanh tiêu đề cho mọi cửa sổ cấp cao đang hiển thị của ứng dụng."""
    if sys.platform != "win32" or app is None:
        return 0
    return sum(1 for w in app.topLevelWidgets() if apply_window_titlebar(w, dark))
