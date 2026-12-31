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
    """保证系统桌面图标列表处于显示状态（原生桌面模式不再整体隐藏图标列表）。"""

    def __init__(self):
        self.hidden_hwnd = 0

    def hide(self):
        return self.restore()

    def restore(self):
        lv = find_desktop_listview()
        if not lv:
            return False
        if not user32.IsWindowVisible(lv):
            user32.ShowWindow(lv, SW_SHOW)
        self.hidden_hwnd = lv
        return True

    def keep_hidden(self):
        """定时巡检：Explorer 重启后把新图标列表重新显示出来。"""
        return self.restore()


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


WS_EX_TOPMOST = 0x00000008
EVENT_SYSTEM_FOREGROUND = 0x0003
EVENT_OBJECT_REORDER = 0x8004
WINEVENT_OUTOFCONTEXT = 0x0000
WINEVENT_SKIPOWNPROCESS = 0x0002
_WinEventProc = ctypes.WINFUNCTYPE(None, wt.HANDLE, wt.DWORD, wt.HWND, wt.LONG, wt.LONG, wt.DWORD, wt.DWORD)
user32.SetWinEventHook.argtypes = [wt.DWORD, wt.DWORD, wt.HMODULE, _WinEventProc, wt.DWORD, wt.DWORD, wt.DWORD]
user32.SetWinEventHook.restype = wt.HANDLE
user32.UnhookWinEvent.argtypes = [wt.HANDLE]
user32.UnhookWinEvent.restype = wt.BOOL
user32.GetDesktopWindow.argtypes = []
user32.GetDesktopWindow.restype = wt.HWND
user32.IsWindow.argtypes = [wt.HWND]
user32.IsWindow.restype = wt.BOOL
user32.IsWindowVisible.argtypes = [wt.HWND]
user32.IsWindowVisible.restype = wt.BOOL


def desktop_zorder_target(hwnd):
    """WM_WINDOWPOSCHANGING 里该把窗口插到谁后面。

    返回:
        None   找不到桌面宿主，不干预
        "keep" 已经在桌面宿主正上方，保持原位（调用方加 SWP_NOZORDER）
        int    插到这个窗口后面（Z 序上紧挨在桌面宿主上方）；0 表示 HWND_TOP
               （桌面宿主被抬到普通窗口最顶时，放到非置顶层最顶就是它正上方）
    """
    host = find_desktop_host()
    if not host:
        return None
    prev = user32.GetWindow(ctypes.c_void_p(host), GW_HWNDPREV)
    if prev == hwnd:
        return "keep"
    if not prev:
        return 0
    try:
        ex = GetWindowLongPtrW(ctypes.c_void_p(int(prev)), GWL_EXSTYLE)
    except OSError:
        ex = 0
    # 不能插在置顶窗口（任务栏等）后面，否则自己也会被带上置顶层。
    if ex & WS_EX_TOPMOST:
        return 0
    return int(prev)


def ensure_above_desktop(hwnd):
    """窗口第一次显示 / Explorer 重启 / 显示桌面后，把它摆回桌面宿主正上方。"""
    target = desktop_zorder_target(hwnd)
    if target is None or target == "keep":
        return True
    try:
        user32.SetWindowPos(ctypes.c_void_p(hwnd), ctypes.c_void_p(int(target)), 0, 0, 0, 0,
                            SWP_NOMOVE | SWP_NOSIZE | SWP_NOACTIVATE)
        return True
    except OSError:
        return False


class DesktopZorderGuard:
    """监听前台/顶层 Z 序变化，立刻把桌面层窗口摆回桌面宿主正上方。

    点任务栏「显示桌面」/ Win+D 时系统会把 WorkerW（桌面宿主）抬到普通窗口最顶，
    桌面层窗口如果不跟着动就会被壁纸盖住，过一会儿巡检才拉回来，表现就是分组闪一下。
    这里只处理两类低频事件：前台窗口变化、桌面根窗口的 Z 序重排。
    """

    def __init__(self, hwnd):
        self.hwnd = int(hwnd)
        self._hooks = []
        self._busy = False
        self._desktop = int(user32.GetDesktopWindow() or 0)
        self._proc = _WinEventProc(self._on_event)
        flags = WINEVENT_OUTOFCONTEXT | WINEVENT_SKIPOWNPROCESS
        for lo, hi in ((EVENT_SYSTEM_FOREGROUND, EVENT_SYSTEM_FOREGROUND),
                       (EVENT_OBJECT_REORDER, EVENT_OBJECT_REORDER)):
            try:
                hook = user32.SetWinEventHook(lo, hi, None, self._proc, 0, 0, flags)
            except OSError:
                hook = None
            if hook:
                self._hooks.append(hook)

    def _on_event(self, _hook, event, event_hwnd, _id_object, _id_child, _thread, _time):
        if self._busy:
            return
        try:
            if event == EVENT_OBJECT_REORDER:
                if self._desktop and int(event_hwnd or 0) != self._desktop:
                    return
            elif event != EVENT_SYSTEM_FOREGROUND:
                return
            h = self.hwnd
            if not h or not user32.IsWindow(h) or not user32.IsWindowVisible(h):
                return
            self._busy = True
            try:
                ensure_above_desktop(h)
            finally:
                self._busy = False
        except Exception:  # noqa: BLE001
            self._busy = False

    def close(self):
        for hook in self._hooks:
            try:
                user32.UnhookWinEvent(hook)
            except Exception:  # noqa: BLE001
                pass
        self._hooks = []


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
# 桌面层 Ctrl+V 全局粘贴：桌面图标列表被隐藏后，键盘事件不会落到本程序，
# 用低级键盘钩子只拦截「前台是桌面或本程序桌面层」时的 Ctrl+V，其他程序照常粘贴
# ---------------------------------------------------------------------------
WH_KEYBOARD_LL = 13
WM_KEYDOWN = 0x0100
WM_SYSKEYDOWN = 0x0104
VK_CONTROL = 0x11
VK_MENU = 0x12
VK_V = 0x56
LRESULT = ctypes.c_ssize_t


class _KBDLLHOOKSTRUCT(ctypes.Structure):
    _fields_ = [
        ("vkCode", wt.DWORD),
        ("scanCode", wt.DWORD),
        ("flags", wt.DWORD),
        ("time", wt.DWORD),
        ("dwExtraInfo", ctypes.c_size_t),
    ]


_HOOKPROC = ctypes.WINFUNCTYPE(LRESULT, ctypes.c_int, wt.WPARAM, wt.LPARAM)
user32.SetWindowsHookExW.argtypes = [ctypes.c_int, _HOOKPROC, wt.HINSTANCE, wt.DWORD]
user32.SetWindowsHookExW.restype = wt.HHOOK
user32.UnhookWindowsHookEx.argtypes = [wt.HHOOK]
user32.UnhookWindowsHookEx.restype = wt.BOOL
user32.CallNextHookEx.argtypes = [wt.HHOOK, ctypes.c_int, wt.WPARAM, wt.LPARAM]
user32.CallNextHookEx.restype = LRESULT
user32.GetForegroundWindow.argtypes = []
user32.GetForegroundWindow.restype = wt.HWND
user32.GetAsyncKeyState.argtypes = [ctypes.c_int]
user32.GetAsyncKeyState.restype = ctypes.c_short


def is_desktop_layer_window(hwnd):
    """是否系统桌面窗口（WorkerW / Progman 或其子窗口）。"""
    if not hwnd:
        return False
    try:
        hwnd = int(hwnd)
        host = find_desktop_host()
        if host and hwnd == int(host):
            return True
        root = user32.GetAncestor(ctypes.c_void_p(hwnd), 2)  # GA_ROOT
        root = int(root or hwnd)
        if host and root == int(host):
            return True
        buf = ctypes.create_unicode_buffer(32)
        user32.GetClassNameW(root, buf, 32)
        return buf.value in ("WorkerW", "Progman")
    except Exception:  # noqa: BLE001
        return False


class DesktopPasteHook:
    """全局监听 Ctrl+V；只有 is_target(前台窗口) 为真时才触发回调并吞掉按键。"""

    def __init__(self, is_target, on_paste):
        self._is_target = is_target
        self._on_paste = on_paste
        self._hook = None
        self._proc = _HOOKPROC(self._callback)

    def install(self):
        if self._hook:
            return True
        try:
            kernel32 = ctypes.WinDLL("kernel32", use_last_error=True)
            kernel32.GetModuleHandleW.argtypes = [wt.LPCWSTR]
            kernel32.GetModuleHandleW.restype = wt.HMODULE
            hmod = kernel32.GetModuleHandleW(None)
            hook = user32.SetWindowsHookExW(WH_KEYBOARD_LL, self._proc, hmod, 0)
        except Exception:  # noqa: BLE001
            hook = None
        if not hook:
            raise ctypes.WinError(ctypes.get_last_error())
        self._hook = hook
        return True

    def uninstall(self):
        if self._hook:
            try:
                user32.UnhookWindowsHookEx(self._hook)
            except Exception:  # noqa: BLE001
                pass
            self._hook = None

    def _callback(self, n_code, w_param, l_param):
        try:
            if n_code >= 0 and w_param in (WM_KEYDOWN, WM_SYSKEYDOWN):
                kb = ctypes.cast(l_param, ctypes.POINTER(_KBDLLHOOKSTRUCT)).contents
                if kb.vkCode == VK_V and (user32.GetAsyncKeyState(VK_CONTROL) & 0x8000):
                    if not (user32.GetAsyncKeyState(VK_MENU) & 0x8000):
                        fg = user32.GetForegroundWindow()
                        if fg and self._is_target(int(fg)):
                            self._on_paste()
                            return 1
        except Exception:  # noqa: BLE001
            pass
        try:
            return user32.CallNextHookEx(None, n_code, w_param, l_param)
        except Exception:  # noqa: BLE001
            return 0


# ---------------------------------------------------------------------------
# 读取 Windows 剪贴板里的文件列表（CF_HDROP / Shell IDList Array）
# Qt 的 QClipboard.mimeData().urls() 有时读不到资源管理器复制的文件，
# 这里直接走系统剪贴板格式，保证复制的快捷方式 / 文件能粘贴到桌面
# ---------------------------------------------------------------------------
def _clipboard_formats_impl():
    """在已经 OpenClipboard 的前提下读取文件路径；失败返回空列表。"""
    paths = []
    CF_HDROP = 15
    try:
        if user32.IsClipboardFormatAvailable(CF_HDROP):
            handle = user32.GetClipboardData(CF_HDROP)
            if handle:
                shell32 = ctypes.WinDLL("shell32")
                shell32.DragQueryFileW.argtypes = [wt.HANDLE, wt.UINT, wt.LPWSTR, wt.UINT]
                shell32.DragQueryFileW.restype = wt.UINT
                count = shell32.DragQueryFileW(handle, 0xFFFFFFFF, None, 0)
                for i in range(int(count)):
                    buf = ctypes.create_unicode_buffer(1024)
                    shell32.DragQueryFileW(handle, i, buf, 1024)
                    if buf.value:
                        paths.append(buf.value)
    except Exception:  # noqa: BLE001
        paths = []
    if paths:
        return paths
    # 有些外壳项只有 Shell IDList Array（CIDA），按 PIDL 取路径
    try:
        fmt = user32.RegisterClipboardFormatW("Shell IDList Array")
        if fmt and user32.IsClipboardFormatAvailable(fmt):
            handle = user32.GetClipboardData(fmt)
            if handle:
                kernel32 = ctypes.WinDLL("kernel32", use_last_error=True)
                kernel32.GlobalLock.argtypes = [wt.HGLOBAL]
                kernel32.GlobalLock.restype = ctypes.c_void_p
                kernel32.GlobalUnlock.argtypes = [wt.HGLOBAL]
                kernel32.GlobalUnlock.restype = wt.BOOL
                ptr = kernel32.GlobalLock(handle)
                if ptr:
                    try:
                        cidl = ctypes.c_uint.from_address(ptr).value
                        offsets = (ctypes.c_uint * cidl).from_address(ptr + 4)
                        shell32 = ctypes.WinDLL("shell32")
                        shell32.SHGetPathFromIDListW.argtypes = [ctypes.c_void_p, wt.LPWSTR]
                        shell32.SHGetPathFromIDListW.restype = wt.BOOL
                        for i in range(cidl):
                            buf = ctypes.create_unicode_buffer(1024)
                            pidl = ctypes.c_void_p(ptr + offsets[i])
                            if shell32.SHGetPathFromIDListW(pidl, buf) and buf.value:
                                paths.append(buf.value)
                    finally:
                        kernel32.GlobalUnlock(handle)
    except Exception:  # noqa: BLE001
        pass
    return paths


def read_clipboard_files():
    """读取当前剪贴板里复制的本地文件 / 文件夹 / 快捷方式路径。"""
    try:
        user32.OpenClipboard.argtypes = [wt.HWND]
        user32.OpenClipboard.restype = wt.BOOL
        user32.CloseClipboard.argtypes = []
        user32.CloseClipboard.restype = wt.BOOL
        user32.IsClipboardFormatAvailable.argtypes = [wt.UINT]
        user32.IsClipboardFormatAvailable.restype = wt.BOOL
        user32.GetClipboardData.argtypes = [wt.UINT]
        user32.GetClipboardData.restype = wt.HANDLE
        user32.RegisterClipboardFormatW.argtypes = [wt.LPCWSTR]
        user32.RegisterClipboardFormatW.restype = wt.UINT
    except Exception:  # noqa: BLE001
        pass
    import time
    last = []
    for _ in range(5):
        opened = False
        try:
            opened = bool(user32.OpenClipboard(None))
        except Exception:  # noqa: BLE001
            opened = False
        if not opened:
            time.sleep(0.03)
            continue
        try:
            last = _clipboard_formats_impl()
        finally:
            try:
                user32.CloseClipboard()
            except Exception:  # noqa: BLE001
                pass
        if last:
            return last
        time.sleep(0.03)
    return last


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