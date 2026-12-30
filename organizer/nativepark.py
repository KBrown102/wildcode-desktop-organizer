# -*- coding: utf-8 -*-
"""原生桌面图标整理：读取/移动桌面 SysListView32 图标位置，给桌面图标列表开洞，
以及为分组图标分配「停放」位置（停在分区面板矩形内，被列表视图的窗口区域裁掉）。

思路：
- 不隐藏整个系统桌面图标列表，也不移动桌面文件；
- 未分组图标继续由 Windows 原生桌面显示与操作；
- 已分组图标仍在系统桌面列表里，只是坐标被移进对应分区面板的区域里，
  同时给 SysListView32 设置窗口区域（整屏减去所有面板矩形），这些图标被裁掉不显示；
- 程序自己的分区面板画这些已分组图标，并把鼠标区域限制在面板矩形内，
  面板之外的桌面完全交还给 Windows 原生桌面。
"""

from __future__ import annotations

import ctypes
import ctypes.wintypes as wt
import json
import math
import os
import time

from . import store as store_mod
from . import win32desk

user32 = win32desk.user32
kernel32 = ctypes.WinDLL("kernel32", use_last_error=True)
gdi32 = ctypes.WinDLL("gdi32", use_last_error=True)

LVM_GETITEMCOUNT = 0x1004
LVM_SETITEMPOSITION = 0x100F
LVM_GETITEMPOSITION = 0x1010
LVM_GETITEMTEXTW = 0x1073
LVIF_TEXT = 0x0001
SMTO_ABORTIFHUNG = 0x0002

PROCESS_VM_OPERATION = 0x0008
PROCESS_VM_READ = 0x0010
PROCESS_VM_WRITE = 0x0020
PROCESS_QUERY_INFORMATION = 0x0400
MEM_COMMIT = 0x1000
MEM_RESERVE = 0x2000
PAGE_READWRITE = 0x04
MEM_RELEASE = 0x8000

RGN_AND = 1
RGN_OR = 2
RGN_DIFF = 4


class POINT(ctypes.Structure):
    _fields_ = [("x", ctypes.c_long), ("y", ctypes.c_long)]


class LVITEMW(ctypes.Structure):
    _fields_ = [
        ("mask", wt.UINT),
        ("iItem", ctypes.c_int),
        ("iSubItem", ctypes.c_int),
        ("state", wt.UINT),
        ("stateMask", wt.UINT),
        ("pszText", ctypes.c_void_p),
        ("cchTextMax", ctypes.c_int),
        ("iImage", ctypes.c_int),
        ("lParam", ctypes.c_ssize_t),
        ("iIndent", ctypes.c_int),
        ("iGroupId", ctypes.c_int),
        ("cColumns", wt.UINT),
        ("puColumns", ctypes.c_void_p),
        ("piColFmt", ctypes.c_void_p),
        ("iGroup", ctypes.c_int),
    ]


def _setup():
    user32.SendMessageTimeoutW.argtypes = [
        wt.HWND, wt.UINT, wt.WPARAM, wt.LPARAM, wt.UINT, wt.UINT, ctypes.POINTER(ctypes.c_size_t),
    ]
    user32.SendMessageTimeoutW.restype = wt.LPARAM
    user32.GetWindowThreadProcessId.argtypes = [wt.HWND, ctypes.POINTER(wt.DWORD)]
    user32.GetWindowThreadProcessId.restype = wt.DWORD
    user32.GetClientRect.argtypes = [wt.HWND, ctypes.POINTER(wt.RECT)]
    user32.GetClientRect.restype = wt.BOOL
    user32.MapWindowPoints.argtypes = [wt.HWND, wt.HWND, ctypes.POINTER(POINT), wt.UINT]
    user32.MapWindowPoints.restype = ctypes.c_int
    user32.SetWindowRgn.argtypes = [wt.HWND, wt.HRGN, wt.BOOL]
    user32.SetWindowRgn.restype = ctypes.c_int
    user32.IsWindowVisible.argtypes = [wt.HWND]
    user32.IsWindowVisible.restype = wt.BOOL
    user32.ShowWindow.argtypes = [wt.HWND, ctypes.c_int]
    user32.ShowWindow.restype = wt.BOOL
    kernel32.OpenProcess.argtypes = [wt.DWORD, wt.BOOL, wt.DWORD]
    kernel32.OpenProcess.restype = wt.HANDLE
    kernel32.CloseHandle.argtypes = [wt.HANDLE]
    kernel32.CloseHandle.restype = wt.BOOL
    kernel32.VirtualAllocEx.argtypes = [wt.HANDLE, ctypes.c_void_p, ctypes.c_size_t, wt.DWORD, wt.DWORD]
    kernel32.VirtualAllocEx.restype = ctypes.c_void_p
    kernel32.VirtualFreeEx.argtypes = [wt.HANDLE, ctypes.c_void_p, ctypes.c_size_t, wt.DWORD]
    kernel32.VirtualFreeEx.restype = wt.BOOL
    kernel32.WriteProcessMemory.argtypes = [
        wt.HANDLE, ctypes.c_void_p, ctypes.c_void_p, ctypes.c_size_t, ctypes.POINTER(ctypes.c_size_t),
    ]
    kernel32.WriteProcessMemory.restype = wt.BOOL
    kernel32.ReadProcessMemory.argtypes = [
        wt.HANDLE, ctypes.c_void_p, ctypes.c_void_p, ctypes.c_size_t, ctypes.POINTER(ctypes.c_size_t),
    ]
    kernel32.ReadProcessMemory.restype = wt.BOOL
    gdi32.CreateRectRgn.argtypes = [ctypes.c_int, ctypes.c_int, ctypes.c_int, ctypes.c_int]
    gdi32.CreateRectRgn.restype = wt.HRGN
    gdi32.CombineRgn.argtypes = [wt.HRGN, wt.HRGN, wt.HRGN, ctypes.c_int]
    gdi32.CombineRgn.restype = ctypes.c_int
    gdi32.DeleteObject.argtypes = [wt.HANDLE]
    gdi32.DeleteObject.restype = wt.BOOL


_setup()


def _send(lv, msg, wparam=0, lparam=0, timeout=800):
    result = ctypes.c_size_t(0)
    try:
        ok = user32.SendMessageTimeoutW(
            lv, msg, wparam, lparam, SMTO_ABORTIFHUNG, timeout, ctypes.byref(result))
    except Exception:  # noqa: BLE001
        return False, 0
    return bool(ok), int(result.value)


class _LvProcess:
    """打开资源管理器进程并申请一块远程缓冲区，用来跨进程读取图标文字/位置。"""

    def __init__(self, lv):
        self.lv = lv
        self.hproc = None
        self.base = None

    def __enter__(self):
        pid = wt.DWORD(0)
        user32.GetWindowThreadProcessId(self.lv, ctypes.byref(pid))
        if not pid.value:
            raise OSError("no desktop listview pid")
        self.hproc = kernel32.OpenProcess(
            PROCESS_VM_OPERATION | PROCESS_VM_READ | PROCESS_VM_WRITE | PROCESS_QUERY_INFORMATION,
            False, pid.value)
        if not self.hproc:
            raise ctypes.WinError(ctypes.get_last_error())
        self.base = kernel32.VirtualAllocEx(
            self.hproc, None, 4096, MEM_COMMIT | MEM_RESERVE, PAGE_READWRITE)
        if not self.base:
            self._close_proc()
            raise ctypes.WinError(ctypes.get_last_error())
        return self

    def _close_proc(self):
        try:
            if self.hproc:
                kernel32.CloseHandle(self.hproc)
        except Exception:  # noqa: BLE001
            pass
        self.hproc = None

    def __exit__(self, *_exc):
        try:
            if self.hproc and self.base:
                kernel32.VirtualFreeEx(self.hproc, self.base, 0, MEM_RELEASE)
        except Exception:  # noqa: BLE001
            pass
        self._close_proc()
        return False

    def read_text(self, index):
        item = LVITEMW()
        item.mask = LVIF_TEXT
        item.iItem = int(index)
        item.iSubItem = 0
        item.pszText = self.base + 512
        item.cchTextMax = 260
        kernel32.WriteProcessMemory(self.hproc, self.base, ctypes.byref(item), ctypes.sizeof(item), None)
        ok, _ = _send(self.lv, LVM_GETITEMTEXTW, index, self.base)
        if not ok:
            return ""
        buf = ctypes.create_unicode_buffer(260)
        kernel32.ReadProcessMemory(self.hproc, self.base + 512, buf, 520, None)
        return buf.value

    def read_pos(self, index):
        ok, _ = _send(self.lv, LVM_GETITEMPOSITION, index, self.base)
        if not ok:
            return None
        point = POINT()
        kernel32.ReadProcessMemory(self.hproc, self.base, ctypes.byref(point), ctypes.sizeof(point), None)
        return int(point.x), int(point.y)


def ensure_visible(lv=None):
    lv = lv or win32desk.find_desktop_listview()
    if not lv:
        return 0
    if not user32.IsWindowVisible(lv):
        user32.ShowWindow(lv, win32desk.SW_SHOW)
    return lv


def list_icons(lv=None):
    """返回 [{'index','name','x','y'}]；找不到桌面图标列表返回空列表。"""
    lv = ensure_visible(lv)
    if not lv:
        return []
    ok, count = _send(lv, LVM_GETITEMCOUNT, timeout=500)
    if not ok or count <= 0:
        return []
    try:
        with _LvProcess(lv) as proc:
            out = []
            for i in range(int(count)):
                pos = proc.read_pos(i)
                if pos is None:
                    continue
                out.append({
                    "index": i,
                    "name": proc.read_text(i),
                    "x": pos[0],
                    "y": pos[1],
                })
            return out
    except Exception:  # noqa: BLE001
        return []


def move_icons(moves):
    """moves: [(lv_index, x, y), ...]，批量移动系统桌面图标坐标。返回成功移动数。"""
    lv = ensure_visible()
    if not lv:
        return 0
    count = 0
    for index, x, y in moves:
        lp = ((int(y) & 0xFFFF) << 16) | (int(x) & 0xFFFF)
        ok, _res = _send(lv, LVM_SETITEMPOSITION, int(index), lp, timeout=600)
        if ok:
            count += 1
    return count


def _screen_rect_to_lv(lv, rect):
    """矩形 (left, top, right, bottom) 从屏幕坐标转到桌面图标列表客户区坐标。"""
    left, top, right, bottom = [int(v) for v in rect]
    pts = (POINT * 2)(POINT(left, top), POINT(right, bottom))
    user32.MapWindowPoints(None, lv, pts, 2)
    x1, y1, x2, y2 = int(pts[0].x), int(pts[0].y), int(pts[1].x), int(pts[1].y)
    if x2 < x1:
        x1, x2 = x2, x1
    if y2 < y1:
        y1, y2 = y2, y1
    return x1, y1, x2, y2


def screen_point_to_client(lv, x, y):
    pts = (POINT * 1)(POINT(int(x), int(y)))
    user32.MapWindowPoints(None, lv, pts, 1)
    return int(pts[0].x), int(pts[0].y)


def set_exclusion_rects(rects, lv=None):
    """给桌面图标列表设置裁剪区域：整屏减去各面板矩形（屏幕坐标 left,top,right,bottom）。"""
    lv = ensure_visible(lv)
    if not lv:
        return False
    rc = wt.RECT()
    if not user32.GetClientRect(lv, ctypes.byref(rc)):
        return False
    full = gdi32.CreateRectRgn(0, 0, int(rc.right), int(rc.bottom))
    if not full:
        return False
    try:
        for rect in rects:
            x1, y1, x2, y2 = _screen_rect_to_lv(lv, rect)
            cut = gdi32.CreateRectRgn(x1, y1, x2, y2)
            if not cut:
                continue
            gdi32.CombineRgn(full, full, cut, RGN_DIFF)
            gdi32.DeleteObject(cut)
        if user32.SetWindowRgn(lv, full, True):
            return True
        gdi32.DeleteObject(full)
        return False
    except Exception:  # noqa: BLE001
        try:
            gdi32.DeleteObject(full)
        except Exception:  # noqa: BLE001
            pass
        return False


def clear_exclusion(lv=None):
    lv = ensure_visible(lv)
    if not lv:
        return False
    try:
        return bool(user32.SetWindowRgn(lv, None, True))
    except Exception:  # noqa: BLE001
        return False


# ---------------------------------------------------------------------------
# 纯计算：网格、匹配、停车位
# ---------------------------------------------------------------------------

def _norm(name):
    return " ".join(str(name or "").split()).casefold()


def grid_metrics(icons):
    """根据现有图标坐标推断 Windows 桌面图标网格的间距和锚点。"""
    xs = sorted({int(ic.get("x", 0)) for ic in icons or []})
    ys = sorted({int(ic.get("y", 0)) for ic in icons or []})

    def _step(vals, default):
        diffs = [vals[i + 1] - vals[i] for i in range(len(vals) - 1) if 0 < vals[i + 1] - vals[i] <= 260]
        if not diffs:
            return default
        step = 0
        for d in diffs:
            step = math.gcd(step, d)
        if step < 30 or step > 200:
            return default
        return step

    step_x = _step(xs, 76)
    step_y = _step(ys, 100)
    anchor_x = (xs[0] % step_x) if xs else 14
    anchor_y = (ys[0] % step_y) if ys else 2
    return {"anchor_x": int(anchor_x), "anchor_y": int(anchor_y),
            "step_x": int(step_x), "step_y": int(step_y)}


def match_icons(icons, items):
    """把系统列表图标按显示名匹配到扫描出来的桌面项 key。"""
    pool = {}
    for ic in icons or []:
        pool.setdefault(_norm(ic.get("name")), []).append(dict(ic))
    matched = {}
    unmatched_items = []
    for item in items or []:
        bucket = pool.get(_norm(item.name))
        if bucket:
            matched[item.key] = bucket.pop(0)
        else:
            unmatched_items.append(item)
    return matched, unmatched_items


def point_icon_rect(x, y, metrics):
    """图标占位约 72x84，用于判断是否落在面板区域内。"""
    return (int(x) - 2, int(y) - 2, int(x) + 72, int(y) + 84)


def rect_intersects(a, b):
    return not (a[2] <= b[0] or b[2] <= a[0] or a[3] <= b[1] or b[3] <= a[1])


def grid_slots_in_rect(rect, metrics, pad=2):
    """返回落在面板矩形内（图标占位完整在矩形里）的网格坐标列表。"""
    left, top, right, bottom = [int(v) for v in rect]
    ax, ay = metrics["anchor_x"], metrics["anchor_y"]
    sx, sy = metrics["step_x"], metrics["step_y"]
    c0 = math.ceil((left + pad - ax) / float(sx))
    c1 = math.floor((right - pad - 72 - ax) / float(sx))
    r0 = math.ceil((top + pad - ay) / float(sy))
    r1 = math.floor((bottom - pad - 84 - ay) / float(sy))
    slots = []
    for r in range(r0, r1 + 1):
        for c in range(c0, c1 + 1):
            x = ax + c * sx
            y = ay + r * sy
            icon = point_icon_rect(x, y, metrics)
            if icon[0] >= left + pad and icon[1] >= top + pad and icon[2] <= right - pad and icon[3] <= bottom - pad:
                slots.append((int(x), int(y)))
    return slots


def free_slots_outside_rects(outside_rects, work_rect, metrics, occupied=None, limit=None):
    """返回不在任何面板矩形内的网格坐标列表（按行优先），并避开 occupied 里的图标位置。"""
    wl, wt_, wr, wb = [int(v) for v in work_rect]
    ax, ay = metrics["anchor_x"], metrics["anchor_y"]
    sx, sy = metrics["step_x"], metrics["step_y"]
    occ = set()
    for x, y in occupied or []:
        occ.add((int(x), int(y)))
    c0 = math.ceil((wl - ax) / float(sx))
    c1 = math.floor((wr - 72 - ax) / float(sx))
    r0 = math.ceil((wt_ - ay) / float(sy))
    r1 = math.floor((wb - 84 - ay) / float(sy))
    out = []
    for r in range(r0, r1 + 1):
        for c in range(c0, c1 + 1):
            x = ax + c * sx
            y = ay + r * sy
            icon = point_icon_rect(x, y, metrics)
            if icon[0] < wl or icon[1] < wt_ or icon[2] > wr or icon[3] > wb:
                continue
            if any(rect_intersects(icon, rr) for rr in outside_rects or []):
                continue
            if any(abs(x - ox) <= 4 and abs(y - oy) <= 4 for ox, oy in occ):
                continue
            out.append((int(x), int(y)))
            if limit and len(out) >= limit:
                return out
    return out


# ---------------------------------------------------------------------------
# 崩溃 / 退出恢复状态文件
# ---------------------------------------------------------------------------

def state_path():
    try:
        base = store_mod.config_dir()
    except Exception:  # noqa: BLE001
        base = os.environ.get("TEMP") or "."
    return os.path.join(base, "native_park.json")


def save_state(entries):
    """entries: [{'name','x','y'}] —— 记录已分组图标原来的桌面坐标，供异常退出恢复。"""
    path = state_path()
    try:
        tmp = path + ".tmp"
        with open(tmp, "w", encoding="utf-8") as handle:
            json.dump({"entries": list(entries)}, handle, ensure_ascii=False, indent=1)
        os.replace(tmp, path)
        return True
    except OSError:
        return False


def read_state():
    try:
        with open(state_path(), "r", encoding="utf-8") as handle:
            data = json.load(handle)
        entries = data.get("entries") if isinstance(data, dict) else None
        return entries if isinstance(entries, list) else []
    except (OSError, ValueError):
        return []


def clear_state():
    try:
        os.remove(state_path())
    except OSError:
        pass


def restore_state():
    """清掉列表窗口裁剪区域，并按状态文件把停放图标移回原位。"""
    lv = ensure_visible()
    clear_exclusion(lv)
    entries = read_state()
    if not entries or not lv:
        clear_state()
        return 0
    icons = list_icons(lv)
    pool = {}
    for ic in icons:
        pool.setdefault(_norm(ic.get("name")), []).append(ic)
    moves = []
    for ent in entries:
        name = _norm(ent.get("name"))
        bucket = pool.get(name)
        if not bucket:
            continue
        ic = bucket.pop(0)
        try:
            # 未分组但为了避让面板被临时挪走的图标：只有当它还在临时位置时才还原，
            # 用户自己重新摆过就不覆盖。
            if "parked_x" in ent and "parked_y" in ent:
                px, py = int(ent["parked_x"]), int(ent["parked_y"])
                if abs(int(ic["x"]) - px) > 4 or abs(int(ic["y"]) - py) > 4:
                    continue
            moves.append((ic["index"], int(ent.get("x", ic["x"])), int(ent.get("y", ic["y"]))))
        except (TypeError, ValueError):
            continue
    moved = move_icons(moves) if moves else 0
    clear_state()
    return moved
