# -*- coding: utf-8 -*-
"""桌面项：扫描用户桌面 + 公共桌面，按类型归类，提取高清系统图标。

只读：这里不移动、不改名、不删除任何桌面文件。整理只发生在「这个分区显示哪些图标」，
真实的桌面文件始终留在原处，关掉本程序就回到系统桌面。
"""

from __future__ import annotations

import ctypes
import ctypes.wintypes as wt
import os
import subprocess
import uuid
from dataclasses import dataclass

from PySide6.QtCore import QFileInfo
from PySide6.QtGui import QImage, QPixmap
from PySide6.QtWidgets import QFileIconProvider

user32 = ctypes.WinDLL("user32", use_last_error=True)
gdi32 = ctypes.WinDLL("gdi32", use_last_error=True)
shell32 = ctypes.WinDLL("shell32", use_last_error=True)

# ---------------------------------------------------------------------------
# Win32 结构 / 原型
# ---------------------------------------------------------------------------

CSIDL_CONTROLS = 0x0003
CSIDL_BITBUCKET = 0x000A
CSIDL_DRIVES = 0x0011
CSIDL_NETWORK = 0x0012
CSIDL_DESKTOPDIRECTORY = 0x0010
CSIDL_COMMON_DESKTOPDIRECTORY = 0x0019

SHGFI_ICON = 0x0100
SHGFI_PIDL = 0x0008
SHGFI_SYSICONINDEX = 0x4000
SHIL_LARGE = 0
SHIL_SMALL = 1
SHIL_EXTRALARGE = 2
SHIL_JUMBO = 4
ILD_TRANSPARENT = 1


class GUID(ctypes.Structure):
    _fields_ = [
        ("Data1", ctypes.c_ulong),
        ("Data2", ctypes.c_ushort),
        ("Data3", ctypes.c_ushort),
        ("Data4", ctypes.c_ubyte * 8),
    ]

    def __init__(self, text):
        super().__init__()
        u = uuid.UUID(text)
        self.Data1 = u.time_low
        self.Data2 = u.time_mid
        self.Data3 = u.time_hi_version
        for i in range(8):
            self.Data4[i] = u.bytes[8 + i]


IID_IImageList = GUID("{46EB5926-582E-4017-9FDF-E8998DAA0950}")


class SHFILEINFOW(ctypes.Structure):
    _fields_ = [
        ("hIcon", wt.HANDLE),
        ("iIcon", ctypes.c_int),
        ("dwAttributes", wt.DWORD),
        ("szDisplayName", wt.WCHAR * 260),
        ("szTypeName", wt.WCHAR * 80),
    ]


class ICONINFO(ctypes.Structure):
    _fields_ = [
        ("fIcon", wt.BOOL),
        ("xHotspot", wt.DWORD),
        ("yHotspot", wt.DWORD),
        ("hbmMask", wt.HANDLE),
        ("hbmColor", wt.HANDLE),
    ]


class BITMAP(ctypes.Structure):
    _fields_ = [
        ("bmType", ctypes.c_long),
        ("bmWidth", ctypes.c_long),
        ("bmHeight", ctypes.c_long),
        ("bmWidthBytes", ctypes.c_long),
        ("bmPlanes", wt.WORD),
        ("bmBitsPixel", wt.WORD),
        ("bmBits", ctypes.c_void_p),
    ]


class BITMAPINFOHEADER(ctypes.Structure):
    _fields_ = [
        ("biSize", wt.DWORD),
        ("biWidth", ctypes.c_long),
        ("biHeight", ctypes.c_long),
        ("biPlanes", wt.WORD),
        ("biBitCount", wt.WORD),
        ("biCompression", wt.DWORD),
        ("biSizeImage", wt.DWORD),
        ("biXPelsPerMeter", ctypes.c_long),
        ("biYPelsPerMeter", ctypes.c_long),
        ("biClrUsed", wt.DWORD),
        ("biClrImportant", wt.DWORD),
    ]


class BITMAPINFO(ctypes.Structure):
    _fields_ = [("bmiHeader", BITMAPINFOHEADER), ("bmiColors", wt.DWORD * 3)]


shell32.SHGetFileInfoW.argtypes = [
    ctypes.c_void_p, wt.DWORD, ctypes.POINTER(SHFILEINFOW), ctypes.c_uint, ctypes.c_uint,
]
shell32.SHGetFileInfoW.restype = ctypes.c_size_t
shell32.SHGetSpecialFolderLocation.argtypes = [wt.HWND, ctypes.c_int, ctypes.POINTER(ctypes.c_void_p)]
shell32.SHGetSpecialFolderLocation.restype = ctypes.c_long
shell32.SHGetFolderPathW.argtypes = [wt.HWND, ctypes.c_int, wt.HANDLE, wt.DWORD, wt.LPWSTR]
shell32.SHGetFolderPathW.restype = ctypes.c_long
shell32.SHGetImageList.argtypes = [ctypes.c_int, ctypes.POINTER(GUID), ctypes.POINTER(ctypes.c_void_p)]
shell32.SHGetImageList.restype = ctypes.c_long

user32.GetIconInfo.argtypes = [wt.HANDLE, ctypes.POINTER(ICONINFO)]
user32.GetIconInfo.restype = wt.BOOL
user32.GetDC.argtypes = [wt.HWND]
user32.GetDC.restype = wt.HDC
user32.ReleaseDC.argtypes = [wt.HWND, wt.HDC]
user32.DestroyIcon.argtypes = [wt.HANDLE]

gdi32.GetObjectW.argtypes = [wt.HANDLE, ctypes.c_int, ctypes.c_void_p]
gdi32.GetObjectW.restype = ctypes.c_int
gdi32.GetDIBits.argtypes = [
    wt.HDC, wt.HBITMAP, ctypes.c_uint, ctypes.c_uint, ctypes.c_void_p,
    ctypes.POINTER(BITMAPINFO), ctypes.c_uint,
]
gdi32.GetDIBits.restype = ctypes.c_int
gdi32.DeleteObject.argtypes = [wt.HANDLE]

ole32 = ctypes.WinDLL("ole32")
ole32.CoTaskMemFree.argtypes = [ctypes.c_void_p]

# ---------------------------------------------------------------------------
# 分类
# ---------------------------------------------------------------------------

KIND_LABELS = {
    "program": "程序", "folder": "文件夹", "doc": "文档", "image": "图片",
    "media": "影音", "social": "社交", "download": "下载", "game": "游戏",
    "archive": "压缩包", "system": "系统", "other": "其他",
}

_EXT_KIND = {}
for _ext in (".lnk", ".exe", ".url", ".bat", ".cmd", ".msi", ".ps1", ".vbs", ".com", ".scr"):
    _EXT_KIND[_ext] = "program"
for _ext in (".doc", ".docx", ".xls", ".xlsx", ".xlsm", ".ppt", ".pptx", ".txt", ".md",
             ".pdf", ".wps", ".et", ".dps", ".rtf", ".csv", ".one", ".epub", ".mht", ".ofd"):
    _EXT_KIND[_ext] = "doc"
for _ext in (".jpg", ".jpeg", ".png", ".gif", ".bmp", ".webp", ".psd", ".svg", ".ico",
             ".tif", ".tiff", ".ai", ".heic", ".raw", ".cr2", ".nef"):
    _EXT_KIND[_ext] = "image"
for _ext in (".mp3", ".wav", ".flac", ".aac", ".m4a", ".ogg", ".wma", ".mp4", ".mkv",
             ".avi", ".mov", ".wmv", ".flv", ".ts", ".rmvb", ".webm"):
    _EXT_KIND[_ext] = "media"
for _ext in (".zip", ".rar", ".7z", ".tar", ".gz", ".bz2", ".xz", ".iso", ".tgz"):
    _EXT_KIND[_ext] = "archive"

# 快捷方式不再一律塞进「程序」：按名字和用户桌面上已有的分类文件夹识别语义
_SHORTCUT_EXTS = {".lnk", ".url", ".appref-ms"}
_CATEGORY_FOLDER_ALIASES = {
    "影音": "media", "视频": "media", "音乐": "media", "影视": "media",
    "社交": "social", "聊天": "social", "通讯": "social",
    "下载": "download", "网盘": "download",
    "游戏": "game",
}

_SOCIAL_WORDS = (
    "微信", "wechat", "weixin", "企业微信", "钉钉", "dingtalk", "飞书", "lark",
    "抖音聊天", "telegram", "discord", "kook", "whatsapp", "微博", "陌陌", "探探",
    "yy语音", "腾讯会议", "zoom", "teams", "slack",
)
_DOWNLOAD_WORDS = (
    "百度网盘", "baidunetdisk", "迅雷", "thunder", "motrix", "qbittorrent", "utorrent",
    "bittorrent", "internet download manager", "idman", "free download manager", "fdm",
    "gopeed", "aria2", "neat download", "阿里云盘", "aliyundrive", "天翼云盘", "微云",
    "115网盘", "115", "下载", "网盘",
)
_GAME_WORDS = (
    "steam", "wegame", "epic games", "英雄联盟", "league of legends", "qq炫舞", "炫舞",
    "mumu", "模拟器", "emulator", "fc模拟器", "红白机", "小霸王", "街机", "crazygames",
    "yorg", "galgame", "fitgirl", "repack", "雷神加速器", "uu加速器", "游戏",
)
_MEDIA_WORDS = (
    "爱奇艺", "iqiyi", "哔哩哔哩", "bilibili", "优酷", "youku", "腾讯视频", "芒果tv",
    "央视影音", "potplayer", "vlc", "网易云音乐", "qq音乐", "酷狗音乐", "酷我音乐",
    "汽水音乐", "咪咕音乐", "spotify", "foobar2000", "剪映", "capcut", "obs", "直播伴侣",
    "迷电音", "迷音", "干声", "抖音", "快手", "影视", "影院", "音乐",
)


def _name_key(name):
    text = os.path.basename((name or "").strip())
    low = text.casefold()
    for ext in _SHORTCUT_EXTS:
        if low.endswith(ext):
            text = text[:-len(ext)]
            break
    return " ".join(text.casefold().split())


def build_category_hints(desktop_dirs_list):
    """学习用户桌面上已有的「影音 / 社交 / 下载 / 游戏」文件夹，记住里面快捷方式的归属。"""
    hints = {}
    for desktop in desktop_dirs_list:
        try:
            entries = list(os.scandir(desktop))
        except OSError:
            continue
        for entry in entries:
            try:
                if not entry.is_dir():
                    continue
            except OSError:
                continue
            category = _CATEGORY_FOLDER_ALIASES.get(entry.name.strip())
            if not category:
                continue
            try:
                children = list(os.scandir(entry.path))
            except OSError:
                continue
            for child in children:
                try:
                    if not child.is_file():
                        continue
                except OSError:
                    continue
                if os.path.splitext(child.name)[1].lower() not in _SHORTCUT_EXTS:
                    continue
                key = _name_key(child.name)
                if key:
                    hints.setdefault(key, category)
    return hints


def classify_shortcut_name(name):
    """按应用名判断桌面快捷方式属于 影音 / 社交 / 下载 / 游戏，认不出返回 None。"""
    low = _name_key(name)
    if not low:
        return None
    # QQ 音乐、QQ 炫舞等含 QQ 但不是聊天软件，先排除
    if "qq" in low and not any(word in low for word in ("音乐", "炫舞", "浏览器", "影音", "视频", "游戏", "阅读")):
        return "social"
    if low == "yy" or low.startswith("yy "):
        return "social"
    if any(word in low for word in _SOCIAL_WORDS):
        return "social"
    if "夸克" in low:
        return "download"
    if any(word in low for word in _DOWNLOAD_WORDS):
        return "download"
    if any(word in low for word in _GAME_WORDS):
        return "game"
    if any(word in low for word in _MEDIA_WORDS):
        return "media"
    return None


def classify_path(path, is_dir, hints=None):
    if is_dir:
        return "folder"
    ext = os.path.splitext(path)[1].lower()
    kind = _EXT_KIND.get(ext, "other")
    if kind == "program" and ext in _SHORTCUT_EXTS:
        base = os.path.basename(path)
        key = _name_key(base)
        if hints and key in hints:
            return hints[key]
        semantic = classify_shortcut_name(base)
        if semantic:
            return semantic
    return kind


# ---------------------------------------------------------------------------
# 桌面项
# ---------------------------------------------------------------------------

@dataclass
class DesktopItem:
    key: str
    path: str
    name: str
    kind: str
    is_dir: bool = False
    virtual: bool = False
    shell: str = ""
    csidl: int = 0
    mtime: float = 0.0
    size: int = 0
    ext: str = ""
    source: str = "desktop"  # desktop = 桌面项；folder = 映射 / 收纳分区里真实文件夹的项


# 系统虚拟图标：它们不在桌面文件夹里，但系统桌面上默认能看到，这里用同样的方式补上
VIRTUAL_SPECS = [
    ("sys:computer", "此电脑", CSIDL_DRIVES, "shell:MyComputerFolder"),
    ("sys:recycle", "回收站", CSIDL_BITBUCKET, "shell:RecycleBinFolder"),
    ("sys:control", "控制面板", CSIDL_CONTROLS, "shell:ControlPanelFolder"),
    ("sys:network", "网络", CSIDL_NETWORK, "shell:NetworkPlacesFolder"),
]


def _shell_folder(csidl, fallback):
    buf = ctypes.create_unicode_buffer(520)
    try:
        hr = shell32.SHGetFolderPathW(None, csidl, None, 0, buf)
        if hr == 0 and buf.value:
            return buf.value
    except OSError:
        pass
    return fallback


def desktop_dirs():
    """用户桌面 + 公共桌面（去重、只返回存在的目录）。"""
    user = _shell_folder(CSIDL_DESKTOPDIRECTORY, os.path.join(os.path.expanduser("~"), "Desktop"))
    common = _shell_folder(CSIDL_COMMON_DESKTOPDIRECTORY, os.path.join(os.environ.get("PUBLIC", r"C:\Users\Public"), "Desktop"))
    dirs = []
    seen = set()
    for path in (user, common):
        norm = os.path.normcase(os.path.abspath(path))
        if norm in seen or not os.path.isdir(path):
            continue
        seen.add(norm)
        dirs.append(path)
    return dirs


def _hidden_or_system(stat_result):
    attrs = getattr(stat_result, "st_file_attributes", 0)
    return bool(attrs & 0x2) or bool(attrs & 0x4)  # FILE_ATTRIBUTE_HIDDEN / SYSTEM


def user_desktop_dir():
    """用户自己的桌面目录（不包含公共桌面）。"""
    return _shell_folder(CSIDL_DESKTOPDIRECTORY, os.path.join(os.path.expanduser("~"), "Desktop"))


def _scan_dir(folder, prefix="", source="desktop", show_system=False, category_hints=None):
    items = []
    snap = []
    try:
        entries = list(os.scandir(folder))
    except OSError:
        return items, tuple(snap)
    for entry in entries:
        name = entry.name
        low = name.lower()
        if low == "desktop.ini" or low.startswith("~$") or name.startswith("."):
            continue
        try:
            st = entry.stat(follow_symlinks=False)
        except OSError:
            continue
        if _hidden_or_system(st):
            continue
        try:
            is_dir = entry.is_dir()
        except OSError:
            is_dir = False
        path = entry.path
        key = prefix + os.path.normcase(os.path.abspath(path))
        display = name
        if not is_dir and low.endswith((".lnk", ".url")):
            display = name[:-4]
        kind = classify_path(path, is_dir, hints=category_hints)
        ext = "" if is_dir else os.path.splitext(name)[1].lower().lstrip(".")
        items.append(DesktopItem(
            key=key, path=path, name=display, kind=kind, is_dir=is_dir,
            mtime=st.st_mtime, size=0 if is_dir else st.st_size, ext=ext,
            source=source,
        ))
        snap.append((key, int(st.st_mtime_ns), st.st_size, is_dir))
    snap.sort()
    items.sort(key=lambda it: it.name.casefold())
    return items, tuple(snap)


def scan_desktop(show_system=True):
    """扫描桌面，返回 (items, snapshot)。snapshot 用来判断桌面有没有变化。"""
    items = []
    snap = []
    dirs = desktop_dirs()
    hints = build_category_hints(dirs)
    for folder in dirs:
        part, part_snap = _scan_dir(folder, prefix="", source="desktop", show_system=True,
                                    category_hints=hints)
        items.extend(part)
        snap.extend(part_snap)

    if show_system:
        for key, name, csidl, shell in VIRTUAL_SPECS:
            items.append(DesktopItem(
                key=key, path=key, name=name, kind="system", is_dir=False,
                virtual=True, shell=shell, csidl=csidl,
            ))
            snap.append((key, 0, 0, False))

    snap.sort()
    items.sort(key=lambda it: it.name.casefold())
    return items, tuple(snap)


def scan_folder(folder):
    """扫描一个真实文件夹的顶层内容（映射分区 / 收纳分区用）。

    key 统一加 "f:" 前缀，避免和桌面项的 key（绝对路径小写）撞车。
    文件夹不存在时返回空列表，调用方根据 os.path.isdir 判断「盘掉线 / 文件夹没了」。
    """
    if not folder or not os.path.isdir(folder):
        return [], ()
    return _scan_dir(folder, prefix="f:", source="folder", show_system=False)


# ---------------------------------------------------------------------------
# 图标提取：系统图像列表（256 → 48 → 32 → 16 逐级回落）
# ---------------------------------------------------------------------------

_imagelists = {}
_icon_provider = None


def _get_imagelist(shil):
    if shil in _imagelists:
        return _imagelists[shil]
    ptr = ctypes.c_void_p()
    try:
        hr = shell32.SHGetImageList(shil, ctypes.byref(IID_IImageList), ctypes.byref(ptr))
    except OSError:
        hr = -1
    if hr != 0 or not ptr.value:
        _imagelists[shil] = None
        return None
    _imagelists[shil] = ptr
    return ptr


def _imagelist_get_icon(index, shil):
    ptr = _get_imagelist(shil)
    if ptr is None:
        return None
    try:
        vtbl = ctypes.cast(ptr, ctypes.POINTER(ctypes.POINTER(ctypes.c_void_p))).contents
        proto = ctypes.WINFUNCTYPE(ctypes.c_long, ctypes.c_void_p, ctypes.c_int, ctypes.c_uint, ctypes.POINTER(ctypes.c_void_p))
        get_icon = proto(vtbl[10])
        hicon = ctypes.c_void_p()
        hr = get_icon(ptr, int(index), ILD_TRANSPARENT, ctypes.byref(hicon))
        if hr == 0 and hicon.value:
            return hicon.value
    except (OSError, ValueError):
        pass
    return None


def _crop_transparent_margins(img):
    """裁掉图标四周的透明留白，返回紧贴可见像素的 QImage；全透明返回 None。

    系统图像列表偶尔会把小图标画在 256×256 画布的左上角，其余全透明
    （如「起凡游戏平台」「抖音聊天」）。直接按画布缩放会变成左上角一小块，
    先裁到透明边界，再交给界面按 44px 居中缩放。
    """
    if img is None or img.isNull():
        return None
    if img.format() != QImage.Format.Format_ARGB32:
        img = img.convertToFormat(QImage.Format.Format_ARGB32)
    w, h = img.width(), img.height()
    bpl = img.bytesPerLine()
    data = bytes(img.constBits())
    left, top, right, bottom = w, h, -1, -1
    for y in range(h):
        row = data[y * bpl:y * bpl + w * 4]
        alpha = row[3::4]
        if not any(alpha):
            continue
        first = next(i for i, a in enumerate(alpha) if a)
        last = len(alpha) - 1 - next(i for i, a in enumerate(reversed(alpha)) if a)
        if first < left:
            left = first
        if last > right:
            right = last
        if top == h:
            top = y
        bottom = y
    if right < left or bottom < top:
        return None
    if left == 0 and top == 0 and right == w - 1 and bottom == h - 1:
        return img
    return img.copy(left, top, right - left + 1, bottom - top + 1)


def _hicon_to_qimage(hicon):
    ii = ICONINFO()
    if not user32.GetIconInfo(ctypes.c_void_p(hicon), ctypes.byref(ii)):
        return None
    try:
        if not ii.hbmColor:
            return None
        bmp = BITMAP()
        if not gdi32.GetObjectW(ii.hbmColor, ctypes.sizeof(bmp), ctypes.byref(bmp)):
            return None
        w, h = int(bmp.bmWidth), int(bmp.bmHeight)
        if w <= 0 or h <= 0 or w > 512 or h > 512:
            return None
        hdc = user32.GetDC(None)
        if not hdc:
            return None
        try:
            bi = BITMAPINFO()
            bi.bmiHeader.biSize = ctypes.sizeof(BITMAPINFOHEADER)
            bi.bmiHeader.biWidth = w
            bi.bmiHeader.biHeight = -h
            bi.bmiHeader.biPlanes = 1
            bi.bmiHeader.biBitCount = 32
            bi.bmiHeader.biCompression = 0
            buf = ctypes.create_string_buffer(w * h * 4)
            lines = gdi32.GetDIBits(hdc, ii.hbmColor, 0, h, buf, ctypes.byref(bi), 0)
            if not lines:
                return None
            img = QImage(buf, w, h, w * 4, QImage.Format.Format_ARGB32).copy()
        finally:
            user32.ReleaseDC(None, hdc)
        if img.isNull():
            return None
        # 纯 Bitmap 图标没有 alpha：按透明边界判断，全透明放弃，交给后备方案或下一级尺寸
        return _crop_transparent_margins(img)
    finally:
        if ii.hbmColor:
            gdi32.DeleteObject(ii.hbmColor)
        if ii.hbmMask:
            gdi32.DeleteObject(ii.hbmMask)
        user32.DestroyIcon(ctypes.c_void_p(hicon))


def _sys_index_for_path(path):
    sfi = SHFILEINFOW()
    ret = shell32.SHGetFileInfoW(
        ctypes.cast(ctypes.c_wchar_p(path), ctypes.c_void_p), 0,
        ctypes.byref(sfi), ctypes.sizeof(sfi), SHGFI_SYSICONINDEX,
    )
    return sfi.iIcon if ret else -1


def _sys_index_for_csidl(csidl):
    pidl = ctypes.c_void_p()
    try:
        hr = shell32.SHGetSpecialFolderLocation(None, csidl, ctypes.byref(pidl))
        if hr != 0 or not pidl.value:
            return -1
        sfi = SHFILEINFOW()
        ret = shell32.SHGetFileInfoW(
            pidl, 0, ctypes.byref(sfi), ctypes.sizeof(sfi), SHGFI_SYSICONINDEX | SHGFI_PIDL,
        )
        return sfi.iIcon if ret else -1
    finally:
        if pidl.value:
            ole32.CoTaskMemFree(pidl)


def extract_icon_image(item):
    """返回 QImage；失败返回 None。"""
    index = _sys_index_for_csidl(item.csidl) if item.virtual else _sys_index_for_path(item.path)
    if index is None or index < 0:
        return None
    for shil in (SHIL_JUMBO, SHIL_EXTRALARGE, SHIL_LARGE, SHIL_SMALL):
        hicon = _imagelist_get_icon(index, shil)
        if hicon:
            img = _hicon_to_qimage(hicon)
            if img is not None and not img.isNull():
                return img
    return None


class IconProvider:
    """图标缓存：key -> QPixmap。桌面项图标一般不变，变了就单条失效。"""

    def __init__(self, limit=800):
        self._cache = {}
        self._limit = limit
        self._fallback = QFileIconProvider()

    def icon(self, item):
        pix = self._cache.get(item.key)
        if pix is not None:
            return pix
        img = None
        try:
            img = extract_icon_image(item)
        except Exception:  # noqa: BLE001
            img = None
        if img is not None and not img.isNull():
            pix = QPixmap.fromImage(img)
        else:
            try:
                target = item.path if not item.virtual else "C:\\Windows\\explorer.exe"
                qicon = self._fallback.icon(QFileInfo(target))
                pix = qicon.pixmap(64, 64)
            except Exception:  # noqa: BLE001
                pix = QPixmap(48, 48)
        if len(self._cache) >= self._limit:
            self._cache.clear()
        self._cache[item.key] = pix
        return pix

    def invalidate(self, key=None):
        if key is None:
            self._cache.clear()
        else:
            self._cache.pop(key, None)


# ---------------------------------------------------------------------------
# 打开 / 定位
# ---------------------------------------------------------------------------

def open_item(item):
    """打开桌面项：真实文件交系统默认程序；系统虚拟图标走 explorer shell:。"""
    try:
        if item.virtual:
            subprocess.Popen(["explorer.exe", item.shell])
        else:
            os.startfile(item.path)  # noqa: S606 - 桌面上的东西就是让用户自己决定要不要打开
        return True
    except OSError:
        return False


def reveal_item(item):
    """在资源管理器里定位：文件选中它，文件夹直接打开。"""
    if item.virtual or not item.path:
        return False
    try:
        if item.is_dir:
            subprocess.Popen(["explorer.exe", item.path])
        else:
            subprocess.Popen('explorer.exe /select,"%s"' % item.path.replace('"', ""))
        return True
    except OSError:
        return False