# -*- coding: utf-8 -*-
"""Windows 桌面层相关：找到系统桌面图标列表并隐藏 / 恢复、把窗口钉在桌面最底层、
开机自启（HKCU Run）。

说明：隐藏的是系统桌面的图标列表视图（SysListView32 "FolderView"）。它只是「不显示」，
桌面文件、图标位置、壁纸都不动；退出或点「显示系统桌面图标」立刻原样恢复。
"""

from __future__ import annotations

import ctypes
import ctypes.wintypes as wt
import os
import sys

user32 = ctypes.WinDLL("user32", use_last_error=True)
dwmapi = ctypes.WinDLL("dwmapi")

SW_HIDE = 0
SW_SHOW = 5
SWP_NOSIZE = 0x0001
SWP_NOMOVE = 0x0002
SWP_NOZORDER = 0x0004
SWP_NOACTIVATE = 0x0010
GWL_EXSTYLE = -20
WS_EX_TOOLWINDOW = 0x00000080
WS_EX_APPWINDOW = 0x00040000
DWMWA_EXCLUDED_FROM_PEEK = 12
WM_WINDOWPOSCHANGING = 0x0046
HWND_BOTTOM = 1

GetWindowLongPtrW = user32.GetWindowLongPtrW
GetWindowLongPtrW.argtypes = [wt.HWND, ctypes.c_int]
GetWindowLongPtrW.restype = ctypes.c_ssize_t
SetWindowLongPtrW = user32.SetWindowLongPtrW
SetWindowLongPtrW.argtypes = [wt.HWND, ctypes.c_int, ctypes.c_ssize_t]
SetWindowLongPtrW.restype = ctypes.c_ssize_t
user32.SetWindowPos.argtypes = [wt.HWND, wt.HWND, ctypes.c_int, ctypes.c_int, ctypes.c_int, ctypes.c_int, ctypes.c_uint]
user32.SetWindowPos.restype = wt.BOOL


class WINDOWPOS(ctypes.Structure):
    _fields_ = [
        ("hwnd", wt.HWND),
        ("hwndInsertAfter", wt.HWND),
        ("x", ctypes.c_int),
        ("y", ctypes.c_int),
        ("cx", ctypes.c_int),
        ("cy", ctypes.c_int),
        ("flags", ctypes.c_uint),
    ]


def find_desktop_listview():
    """找到系统桌面放图标的那个列表视图窗口；找不到返回 0。"""
    progman = user32.FindWindowW("Progman", None)
    defview = user32.FindWindowExW(progman, 0, "SHELLDLL_DefView", None) if progman else 0
    if not defview:
        # Win10/11 的桌面在 WorkerW 里（壁纸轮播 / 动态壁纸时更常见）
        found = []

        @ctypes.WINFUNCTYPE(wt.BOOL, wt.HWND, wt.LPARAM)
        def _enum(hwnd, _lparam):
            buf = ctypes.create_unicode_buffer(32)
            user32.GetClassNameW(hwnd, buf, 32)
            if buf.value == "WorkerW":
                dv = user32.FindWindowExW(hwnd, 0, "SHELLDLL_DefView", None)
                if dv:
                    found.append(dv)
                    return False
            return True

        try:
            user32.EnumWindows(_enum, 0)
        except OSError:
            pass
        defview = found[0] if found else 0
    if not defview:
        return 0
    return user32.FindWindowExW(defview, 0, "SysListView32", "FolderView") or 0


class DesktopIconGate:
    """系统桌面图标列表的显示 / 隐藏开关。"""

    def __init__(self):
        self.hidden_hwnd = 0

    def hide(self):
        lv = find_desktop_listview()
        if not lv:
            return False
        if user32.IsWindowVisible(lv):
            user32.ShowWindow(lv, SW_HIDE)
        self.hidden_hwnd = lv
        return True

    def restore(self):
        lv = self.hidden_hwnd or find_desktop_listview()
        if lv and user32.IsWindow(lv):
            user32.ShowWindow(lv, SW_SHOW)
        self.hidden_hwnd = 0

    def keep_hidden(self):
        """定时巡检：Explorer 重启会换新句柄；用户手动显示桌面图标时也重新藏回去。"""
        if not self.hidden_hwnd or not user32.IsWindow(self.hidden_hwnd):
            return self.hide()
        if user32.IsWindowVisible(self.hidden_hwnd):
            user32.ShowWindow(self.hidden_hwnd, SW_HIDE)
        return True


def find_desktop_host():
    """返回承载桌面图标列表（SHELLDLL_DefView）的顶层窗口。

    Win10/11 常见是某个 WorkerW，老系统是 Progman。桌面层窗口要贴在它「正上方」：
    比壁纸/桌面图标层高，比所有普通程序窗口低。
    """
    progman = user32.FindWindowW("Progman", None) or 0
    host = 0
    if progman and user32.FindWindowExW(progman, 0, "SHELLDLL_DefView", None):
        host = progman
    if not host:
        found = []

        @ctypes.WINFUNCTYPE(wt.BOOL, wt.HWND, wt.LPARAM)
        def _enum(hwnd, _lparam):
            buf = ctypes.create_unicode_buffer(32)
            user32.GetClassNameW(hwnd, buf, 32)
            if buf.value == "WorkerW":
                dv = user32.FindWindowExW(hwnd, 0, "SHELLDLL_DefView", None)
                if dv:
                    found.append(hwnd)
                    return False
            return True

        try:
            user32.EnumWindows(_enum, 0)
        except OSError:
            pass
        host = found[0] if found else 0
    return host


user32.GetWindow.argtypes = [ctypes.c_void_p, ctypes.c_uint]
user32.GetWindow.restype = ctypes.c_void_p
user32.SetWindowPos.argtypes = [ctypes.c_void_p, ctypes.c_void_p, ctypes.c_int, ctypes.c_int, ctypes.c_int, ctypes.c_int, ctypes.c_uint]
user32.SetWindowPos.restype = wt.BOOL
GW_HWNDPREV = 3


def desktop_zorder_target(hwnd):
    """WM_WINDOWPOSCHANGING 里该把窗口插到谁后面。

    返回:
        None   找不到桌面宿主，不干预
        "keep" 已经在桌面宿主正上方，保持原位（调用方加 SWP_NOZORDER）
        int    插到这个窗口后面（Z 序上紧挨在桌面宿主上方）
    """
    host = find_desktop_host()
    if not host:
        return None
    prev = user32.GetWindow(ctypes.c_void_p(host), GW_HWNDPREV)
    if prev == hwnd:
        return "keep"
    if not prev:
        return "keep"
    return int(prev)


def ensure_above_desktop(hwnd):
    """窗口第一次显示 / Explorer 重启后，把它摆回桌面宿主正上方。"""
    target = desktop_zorder_target(hwnd)
    if target is None or target == "keep":
        return True
    try:
        user32.SetWindowPos(ctypes.c_void_p(hwnd), ctypes.c_void_p(target), 0, 0, 0, 0,
                            SWP_NOMOVE | SWP_NOSIZE | SWP_NOACTIVATE)
        return True
    except OSError:
        return False


def pin_desktop_window(hwnd):
    """把窗口变成桌面层窗口：不进任务栏 / 不参与 Alt-Tab / Win+D 不被最小化 / 贴在桌面正上方。"""
    try:
        ex = GetWindowLongPtrW(ctypes.c_void_p(hwnd), GWL_EXSTYLE)
        ex = (ex | WS_EX_TOOLWINDOW) & ~WS_EX_APPWINDOW
        SetWindowLongPtrW(ctypes.c_void_p(hwnd), GWL_EXSTYLE, ex)
    except OSError:
        pass
    try:
        value = ctypes.c_int(1)
        dwmapi.DwmSetWindowAttribute(ctypes.c_void_p(hwnd), DWMWA_EXCLUDED_FROM_PEEK,
                                     ctypes.byref(value), ctypes.sizeof(value))
    except OSError:
        pass
    ensure_above_desktop(hwnd)


# ---------------------------------------------------------------------------
# 开机自启
# ---------------------------------------------------------------------------

RUN_KEY = r"Software\Microsoft\Windows\CurrentVersion\Run"
AUTOSTART_NAME = "WildCodeDesktopOrganizer"


def autostart_command():
    if getattr(sys, "frozen", False):
        return '"%s"' % sys.executable
    exe = sys.executable
    pyw = os.path.join(os.path.dirname(exe), "pythonw.exe")
    if os.path.exists(pyw):
        exe = pyw
    script = os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))), "main.py")
    return '"%s" "%s"' % (exe, script)


def is_autostart_enabled():
    try:
        import winreg
        with winreg.OpenKey(winreg.HKEY_CURRENT_USER, RUN_KEY, 0, winreg.KEY_READ) as key:
            value, _kind = winreg.QueryValueEx(key, AUTOSTART_NAME)
            return bool(value)
    except OSError:
        return False


def set_autostart(enabled):
    try:
        import winreg
        with winreg.OpenKey(winreg.HKEY_CURRENT_USER, RUN_KEY, 0, winreg.KEY_SET_VALUE) as key:
            if enabled:
                winreg.SetValueEx(key, AUTOSTART_NAME, 0, winreg.REG_SZ, autostart_command())
            else:
                try:
                    winreg.DeleteValue(key, AUTOSTART_NAME)
                except FileNotFoundError:
                    pass
        return True
    except OSError:
        return False