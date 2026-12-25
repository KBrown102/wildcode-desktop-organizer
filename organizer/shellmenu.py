# -*- coding: utf-8 -*-
"""系统原版右键菜单：用 Windows Shell 的 IContextMenu 给桌面项弹原生菜单。

右键图标时弹的和系统桌面一样：打开、打开方式、发送到、剪切 / 复制、删除、属性，
以及装了压缩软件、Git 等之后挂上去的菜单项，全都由 Shell 自己生成、自己执行。
在原生菜单末尾再追加本工具自己的几项：移到分区 / 放回自动分类 / 刷新图标。

全部用 ctypes 调 COM 虚表，不依赖 pywin32。
"""

from __future__ import annotations

import ctypes
import ctypes.wintypes as wt
import os

ole32 = ctypes.WinDLL("ole32")
shell32 = ctypes.WinDLL("shell32")
user32 = ctypes.WinDLL("user32", use_last_error=True)

HRESULT = ctypes.c_long

CMF_NORMAL = 0x00000000
CMF_EXPLORE = 0x00000004

MF_STRING = 0x00000000
MF_POPUP = 0x00000010
MF_SEPARATOR = 0x00000800
MF_CHECKED = 0x00000008

TPM_RIGHTBUTTON = 0x0002
TPM_RETURNCMD = 0x0100
SW_SHOWNORMAL = 1
WM_NULL = 0

# Shell 的命令号从 1 开始；我们把 Shell 的上限压到 0x5FFF，自有命令从 0x6000 起，互不冲突
SHELL_CMD_LAST = 0x5FFF
CMD_BASE = 0x6000
CMD_MOVE_BASE = CMD_BASE
MOVE_MAX = 0x1F0
CMD_RESET = CMD_BASE + 0x200
CMD_REFRESH = CMD_BASE + 0x201

# 系统虚拟图标的 Shell 命名空间路径
VIRTUAL_NAMES = {
    "sys:computer": "::{20D04FE0-3AEA-1069-A2D8-08002B30309D}",
    "sys:recycle": "::{645FF040-5081-101B-9F08-00AA002F954E}",
    "sys:control": "::{26EE0668-A00A-44D7-9371-BEB064C98683}",
    "sys:network": "::{208D2C60-3AEA-1069-A2D7-08002B30309D}",
}


class GUID(ctypes.Structure):
    _fields_ = [
        ("Data1", wt.DWORD),
        ("Data2", wt.WORD),
        ("Data3", wt.WORD),
        ("Data4", ctypes.c_ubyte * 8),
    ]


def _guid(data1, data2, data3, tail):
    return GUID(data1, data2, data3, (ctypes.c_ubyte * 8)(*tail))


IID_IShellFolder = _guid(0x000214E6, 0, 0, (0xC0, 0, 0, 0, 0, 0, 0, 0x46))
IID_IContextMenu = _guid(0x000214E4, 0, 0, (0xC0, 0, 0, 0, 0, 0, 0, 0x46))


class CMINVOKECOMMANDINFOEX(ctypes.Structure):
    _fields_ = [
        ("cbSize", wt.DWORD),
        ("fMask", wt.DWORD),
        ("hwnd", wt.HWND),
        ("lpVerb", ctypes.c_void_p),
        ("lpParameters", ctypes.c_void_p),
        ("lpDirectory", ctypes.c_void_p),
        ("nShow", ctypes.c_int),
        ("dwHotKey", wt.DWORD),
        ("hIcon", wt.HANDLE),
        ("lpTitle", ctypes.c_void_p),
        ("lpVerbW", ctypes.c_void_p),
        ("lpParametersW", ctypes.c_void_p),
        ("lpDirectoryW", ctypes.c_void_p),
        ("lpTitleW", ctypes.c_void_p),
        ("ptInvoke", wt.POINT),
    ]


shell32.SHParseDisplayName.argtypes = [
    wt.LPCWSTR, ctypes.c_void_p, ctypes.POINTER(ctypes.c_void_p), wt.DWORD, ctypes.POINTER(wt.DWORD),
]
shell32.SHParseDisplayName.restype = HRESULT

shell32.SHBindToParent.argtypes = [
    ctypes.c_void_p, ctypes.c_void_p, ctypes.POINTER(ctypes.c_void_p), ctypes.POINTER(ctypes.c_void_p),
]
shell32.SHBindToParent.restype = HRESULT

ole32.CoTaskMemFree.argtypes = [ctypes.c_void_p]
ole32.CoTaskMemFree.restype = None

user32.CreatePopupMenu.argtypes = []
user32.CreatePopupMenu.restype = wt.HMENU
user32.AppendMenuW.argtypes = [wt.HMENU, wt.UINT, ctypes.c_size_t, wt.LPCWSTR]
user32.AppendMenuW.restype = wt.BOOL
user32.DestroyMenu.argtypes = [wt.HMENU]
user32.DestroyMenu.restype = wt.BOOL
user32.TrackPopupMenuEx.argtypes = [wt.HMENU, wt.UINT, ctypes.c_int, ctypes.c_int, wt.HWND, ctypes.c_void_p]
user32.TrackPopupMenuEx.restype = wt.UINT
user32.SetForegroundWindow.argtypes = [wt.HWND]
user32.SetForegroundWindow.restype = wt.BOOL
user32.PostMessageW.argtypes = [wt.HWND, wt.UINT, wt.WPARAM, wt.LPARAM]
user32.PostMessageW.restype = wt.BOOL


def _vtable(ptr):
    table = ctypes.cast(ptr, ctypes.POINTER(ctypes.c_void_p))[0]
    return ctypes.cast(table, ctypes.POINTER(ctypes.c_void_p))


def _release(ptr):
    if not ptr:
        return
    try:
        fn = ctypes.WINFUNCTYPE(ctypes.c_ulong, ctypes.c_void_p)(_vtable(ptr)[2])
        fn(ptr)
    except Exception:  # noqa: BLE001
        pass


def _ensure_ole():
    try:
        ole32.OleInitialize(None)
    except Exception:  # noqa: BLE001
        pass


def shell_name_for(item):
    """桌面项对应的 Shell 解析名。虚拟图标用 CLSID，真实文件用绝对路径。"""
    if getattr(item, "virtual", False):
        key = getattr(item, "key", "")
        if key in VIRTUAL_NAMES:
            return VIRTUAL_NAMES[key]
        return getattr(item, "shell", "") or ""
    path = getattr(item, "path", "") or ""
    if not path or not os.path.exists(path):
        return ""
    return os.path.abspath(path)


def _bind(path):
    """解析路径 → (pidl, IShellFolder*, 子 pidl)。失败返回 (None, None, None)。"""
    pidl = ctypes.c_void_p()
    attrs = wt.DWORD(0)
    hr = shell32.SHParseDisplayName(path, None, ctypes.byref(pidl), 0, ctypes.byref(attrs))
    if hr != 0 or not pidl.value:
        return None, None, None
    folder = ctypes.c_void_p()
    child = ctypes.c_void_p()
    hr = shell32.SHBindToParent(pidl, ctypes.byref(IID_IShellFolder), ctypes.byref(folder), ctypes.byref(child))
    if hr != 0 or not folder.value or not child.value:
        ole32.CoTaskMemFree(pidl)
        return None, None, None
    return pidl, folder, child


def _context_menu(folder, child, hwnd):
    """IShellFolder::GetUIObjectOf(子项, IID_IContextMenu)。"""
    pcm = ctypes.c_void_p()
    arr = (ctypes.c_void_p * 1)(child)
    fn = ctypes.WINFUNCTYPE(
        HRESULT, ctypes.c_void_p, wt.HWND, wt.UINT, ctypes.POINTER(ctypes.c_void_p),
        ctypes.c_void_p, ctypes.c_void_p, ctypes.POINTER(ctypes.c_void_p),
    )(_vtable(folder)[10])  # GetUIObjectOf 在 IShellFolder 虚表第 10 格
    hr = fn(folder, hwnd, 1, arr, ctypes.byref(IID_IContextMenu), None, ctypes.byref(pcm))
    if hr != 0 or not pcm.value:
        return None
    return pcm.value


def query_menu_items(item, hwnd=0):
    """只构建原生菜单不弹出，返回 [(命令号, 文本, 是否可用)]，给自检核对用。"""
    _ensure_ole()
    name = shell_name_for(item)
    if not name:
        return []
    pidl, folder, child = _bind(name)
    if not folder:
        return []
    try:
        pcm = _context_menu(folder, child, hwnd)
        if not pcm:
            return []
        try:
            hmenu = user32.CreatePopupMenu()
            fn = ctypes.WINFUNCTYPE(
                HRESULT, ctypes.c_void_p, wt.HMENU, wt.UINT, wt.UINT, wt.UINT, wt.UINT,
            )(_vtable(pcm)[3])  # QueryContextMenu
            fn(pcm, hmenu, 0, 1, SHELL_CMD_LAST, CMF_NORMAL | CMF_EXPLORE)
            count = user32.GetMenuItemCount(hmenu)
            result = []
            for index in range(max(0, count)):
                buf = ctypes.create_unicode_buffer(256)
                cmd = user32.GetMenuItemID(hmenu, index)
                user32.GetMenuStringW(hmenu, index, buf, 255, 0x00000400)  # MF_BYPOSITION
                state = user32.GetMenuState(hmenu, index, 0x00000400)
                # -1 是分隔线 / 子菜单；子菜单没有命令号
                result.append((cmd if cmd != 0xFFFFFFFF else -1, buf.value, not bool(state & 0x3)))
            user32.DestroyMenu(hmenu)
            return result
        finally:
            _release(pcm)
    finally:
        _release(folder)
        ole32.CoTaskMemFree(pidl)


def show_menu(hwnd, item, x, y, zones=None, current_zone=None, can_reset=False):
    """在屏幕坐标 (x, y) 弹原生右键菜单（末尾带本工具的自有项）。

    返回:
        None               取消
        ("zone", zid)      选了「移到分区 → 某分区」
        ("reset", None)    选了「放回自动分类」
        ("refresh", None)  选了「刷新图标」
        ("shell", None)    选了系统原生命令（已经由 Shell 执行）
        ("fallback", None) 原生菜单起不来，调用方走旧的 Qt 菜单兜底
    """
    _ensure_ole()
    name = shell_name_for(item)
    if not name:
        return ("fallback", None)
    pidl, folder, child = _bind(name)
    if not folder:
        return ("fallback", None)
    pcm = None
    hmenu = user32.CreatePopupMenu()
    sub_menu = None
    try:
        pcm = _context_menu(folder, child, hwnd)
        if not pcm:
            return ("fallback", None)

        query = ctypes.WINFUNCTYPE(
            HRESULT, ctypes.c_void_p, wt.HMENU, wt.UINT, wt.UINT, wt.UINT, wt.UINT,
        )(_vtable(pcm)[3])
        query(pcm, hmenu, 0, 1, SHELL_CMD_LAST, CMF_NORMAL | CMF_EXPLORE)

        # ---- 追加本工具的自有项 ----
        user32.AppendMenuW(hmenu, MF_SEPARATOR, 0, None)
        zone_list = list(zones or [])
        move_ids = {}
        if zone_list:
            sub_menu = user32.CreatePopupMenu()
            for i, zone in enumerate(zone_list[:MOVE_MAX]):
                cmd = CMD_MOVE_BASE + i
                flags = MF_STRING | (MF_CHECKED if zone.get("id") == current_zone else 0)
                user32.AppendMenuW(sub_menu, flags, cmd, zone.get("name") or zone.get("id"))
                move_ids[cmd] = zone.get("id")
            user32.AppendMenuW(hmenu, MF_POPUP, int(sub_menu), "移到分区")
        if can_reset:
            user32.AppendMenuW(hmenu, MF_STRING, CMD_RESET, "放回自动分类")
        user32.AppendMenuW(hmenu, MF_STRING, CMD_REFRESH, "刷新图标")

        try:
            user32.SetForegroundWindow(hwnd)
        except Exception:  # noqa: BLE001
            pass
        cmd = user32.TrackPopupMenuEx(hmenu, TPM_RETURNCMD | TPM_RIGHTBUTTON, int(x), int(y), hwnd, None)
        try:
            user32.PostMessageW(hwnd, WM_NULL, 0, 0)
        except Exception:  # noqa: BLE001
            pass
        if not cmd:
            return None
        if cmd in move_ids:
            return ("zone", move_ids[cmd])
        if cmd == CMD_RESET:
            return ("reset", None)
        if cmd == CMD_REFRESH:
            return ("refresh", None)
        if 1 <= cmd <= SHELL_CMD_LAST:
            _invoke(pcm, hwnd, cmd, x, y)
            return ("shell", None)
        return None
    finally:
        if sub_menu:
            user32.DestroyMenu(sub_menu)
        if hmenu:
            user32.DestroyMenu(hmenu)
        if pcm:
            _release(pcm)
        _release(folder)
        ole32.CoTaskMemFree(pidl)


def _invoke(pcm, hwnd, cmd, x, y):
    """IContextMenu::InvokeCommand：lpVerb 传命令偏移（idCmdFirst=1，所以是 cmd-1）。"""
    info = CMINVOKECOMMANDINFOEX()
    ctypes.memset(ctypes.byref(info), 0, ctypes.sizeof(info))
    info.cbSize = ctypes.sizeof(CMINVOKECOMMANDINFOEX)
    info.fMask = 0
    info.hwnd = hwnd
    info.lpVerb = cmd - 1
    info.nShow = SW_SHOWNORMAL
    info.ptInvoke = wt.POINT(int(x), int(y))
    invoke = ctypes.WINFUNCTYPE(HRESULT, ctypes.c_void_p, ctypes.POINTER(CMINVOKECOMMANDINFOEX))(
        _vtable(pcm)[4])  # InvokeCommand
    return invoke(pcm, ctypes.byref(info))


def invoke_shell_command(item, cmd, hwnd=0, x=0, y=0):
    """不弹菜单、直接执行某个 Shell 命令（给自检用）。成功返回 True。"""
    _ensure_ole()
    name = shell_name_for(item)
    if not name:
        return False
    pidl, folder, child = _bind(name)
    if not folder:
        return False
    pcm = None
    hmenu = user32.CreatePopupMenu()
    try:
        pcm = _context_menu(folder, child, hwnd)
        if not pcm:
            return False
        # 必须先 QueryContextMenu：多数 Shell 扩展这时候才把命令号和内部处理函数对上
        query = ctypes.WINFUNCTYPE(
            HRESULT, ctypes.c_void_p, wt.HMENU, wt.UINT, wt.UINT, wt.UINT, wt.UINT,
        )(_vtable(pcm)[3])
        query(pcm, hmenu, 0, 1, SHELL_CMD_LAST, CMF_NORMAL | CMF_EXPLORE)
        return _invoke(pcm, hwnd, int(cmd), x, y) == 0
    finally:
        if hmenu:
            user32.DestroyMenu(hmenu)
        if pcm:
            _release(pcm)
        _release(folder)
        ole32.CoTaskMemFree(pidl)