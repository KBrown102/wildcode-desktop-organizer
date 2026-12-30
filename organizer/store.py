# -*- coding: utf-8 -*-
"""配置读写：分区、归类（assignments）、当前皮肤。

数据只落在本机用户目录，不写安装目录、不联网：
    %APPDATA%\\WildCodeDesktopOrganizer\\config.json
"""

from __future__ import annotations

import json
import os
import time
import uuid

from . import theme as theme_mod

APP_NAME = "WildCode 桌面整理"
CONFIG_DIR_NAME = "WildCodeDesktopOrganizer"

# 默认的 8 个分区：前 6 个按类型自动归类，系统放「此电脑 / 回收站」等，最后是兜底的其他
CATEGORY_ZONES = [
    ("sys:program", "程序", "program"),
    ("sys:folder", "文件夹", "folder"),
    ("sys:doc", "文档", "doc"),
    ("sys:image", "图片", "image"),
    ("sys:media", "影音", "media"),
    ("sys:archive", "压缩包", "archive"),
    ("sys:system", "系统", "system"),
    ("sys:other", "其他", "other"),
]
CATEGORY_TO_ZONE = {kind: zid for zid, _name, kind in CATEGORY_ZONES}

# 按应用语义识别出来的分区：默认布局不强行摆出来，一键整理遇到对应快捷方式时再自动补建
SMART_ZONE_SPECS = {
    "media": ("sys:media", "影音"),
    "social": ("sys:social", "社交"),
    "download": ("sys:download", "下载"),
    "game": ("sys:game", "游戏"),
}
for _kind, (_zid, _name) in SMART_ZONE_SPECS.items():
    CATEGORY_TO_ZONE[_kind] = _zid
SMART_ZONE_LABELS = {kind: name for kind, (_zid, name) in SMART_ZONE_SPECS.items()}

ZONE_W = 372
# 特殊「桌面区」：不归任何分区，图标自由留在桌面空白处
DESKTOP_ZONE = "__desktop__"
DESKTOP_ZONE_LABEL = "桌面（不分组）"
HEADER_H = 44
CELL_W = 88
CELL_H = 98
GRID_PAD = 10


def config_dir():
    base = os.environ.get("APPDATA") or os.path.expanduser("~")
    path = os.path.join(base, CONFIG_DIR_NAME)
    os.makedirs(path, exist_ok=True)
    return path


def default_config_path():
    return os.path.join(config_dir(), "config.json")


def make_zone(zid, name, x=24, y=24, w=ZONE_W, h=280, kind="desktop", path="", cat=""):
    return {
        "id": zid,
        "name": name,
        "x": int(x), "y": int(y), "w": int(w), "h": int(h),
        "color": None,        # None = 跟随皮肤
        "opacity": None,      # 0-100，None = 跟随皮肤
        "font": None,         # 像素字号，None = 默认 12
        "radius": None,       # None = 跟随皮肤
        "collapsed": False,
        "locked": False,
        "view": "grid",       # grid | list
        "sort": "name",       # name | type | mtime | size
        "desc": False,
        "kind": kind,         # desktop 桌面分区 | mapped 映射分区 | storage 收纳分区
        "path": path,         # 映射 / 收纳分区绑定的真实文件夹
        "cat": cat,           # 收纳分区的分类（doc/image/media/archive/other/installer）
    }


def recommended_height(count, w=ZONE_W, extra_top=0):
    """按图标数量算一个刚好放下内容的面板高度（不含滚动）。"""
    if count <= 0:
        return HEADER_H + 76
    cols = max(1, (w - GRID_PAD * 2) // CELL_W)
    rows = max(1, (count + cols - 1) // cols)
    # 标题栏 44 + 图标区下边距 6 + 上下留白 20 + 每行 98，刚好不出滚动条
    return HEADER_H + 6 + GRID_PAD * 2 + rows * CELL_H


class Store:
    def __init__(self, path=None):
        self.path = path or default_config_path()
        self.data = self._load()
        self._normalize()

    # ---------- 读写 ----------
    def _load(self):
        try:
            with open(self.path, "r", encoding="utf-8") as handle:
                data = json.load(handle)
            if isinstance(data, dict):
                return data
        except (OSError, ValueError):
            pass
        return {}

    def _normalize(self):
        data = self.data
        data.setdefault("version", 1)
        data.setdefault("active", True)
        data.setdefault("theme", theme_mod.DEFAULT_THEME)
        data.setdefault("show_system", True)
        data.setdefault("snap", True)
        if not isinstance(data.get("snap"), bool):
            data["snap"] = True
        data.setdefault("close_to_tray", True)
        if not isinstance(data.get("close_to_tray"), bool):
            data["close_to_tray"] = True
        data.setdefault("close_to_tray_hinted", False)
        data.setdefault("zones", [])
        data.setdefault("assignments", {})
        if not isinstance(data.get("desktop_pos"), dict):
            data["desktop_pos"] = {}
        if not isinstance(data.get("native_pos"), dict):
            data["native_pos"] = {}
        data.setdefault("native_mapping", False)
        data.setdefault("created_at", int(time.time()))
        data.setdefault("update", {"auto": True, "interval_hours": 24, "last_check": 0, "skipped": ""})
        data.setdefault("storage", {})
        storage = data["storage"]
        if isinstance(storage, dict):
            storage.setdefault("root", "")
            storage.setdefault("enabled", False)
            storage.setdefault("auto", False)
            storage.setdefault("min_size_mb", 10)
            storage.setdefault("kinds", ["doc", "image", "media", "archive", "installer", "other"])
        for zone in data.get("zones", []):
            if isinstance(zone, dict):
                zone.setdefault("kind", "desktop")
                zone.setdefault("path", "")
                zone.setdefault("cat", "")

    def save(self):
        self._normalize()
        tmp = self.path + ".tmp"
        try:
            os.makedirs(os.path.dirname(self.path), exist_ok=True)
            with open(tmp, "w", encoding="utf-8") as handle:
                json.dump(self.data, handle, ensure_ascii=False, indent=1)
            os.replace(tmp, self.path)
        except OSError:
            pass

    # ---------- 简单属性 ----------
    @property
    def zones(self):
        return self.data["zones"]

    @property
    def assignments(self):
        return self.data["assignments"]

    @property
    def desktop_positions(self):
        return self.data.setdefault("desktop_pos", {})

    def set_desktop_pos(self, key, x, y):
        self.desktop_positions[key] = [int(x), int(y)]

    def pop_desktop_pos(self, key):
        self.desktop_positions.pop(key, None)

    @property
    def native_positions(self):
        """已分组图标停放前在系统桌面上的原始坐标：key -> [x, y]。"""
        return self.data.setdefault("native_pos", {})

    def set_native_pos(self, key, x, y):
        self.native_positions[key] = [int(x), int(y)]

    def pop_native_pos(self, key):
        self.native_positions.pop(key, None)

    @property
    def native_mapping(self):
        return bool(self.data.get("native_mapping", False))

    @native_mapping.setter
    def native_mapping(self, value):
        self.data["native_mapping"] = bool(value)

    @property
    def first_run(self):
        return not self.data["zones"]

    @property
    def active(self):
        return bool(self.data.get("active", True))

    @active.setter
    def active(self, value):
        self.data["active"] = bool(value)

    @property
    def show_system(self):
        return bool(self.data.get("show_system", True))

    @show_system.setter
    def show_system(self, value):
        self.data["show_system"] = bool(value)

    @property
    def snap(self):
        """拖动 / 缩放分区时是否自动对齐吸附其他分区和屏幕边缘。"""
        return bool(self.data.get("snap", True))

    @snap.setter
    def snap(self, value):
        self.data["snap"] = bool(value)

    @property
    def close_to_tray(self):
        """点主窗口关闭按钮时是收进托盘还是直接退出。"""
        return bool(self.data.get("close_to_tray", True))

    @close_to_tray.setter
    def close_to_tray(self, value):
        self.data["close_to_tray"] = bool(value)

    @property
    def theme_id(self):
        return self.data.get("theme", theme_mod.DEFAULT_THEME)

    @theme_id.setter
    def theme_id(self, value):
        self.data["theme"] = value

    def theme(self):
        return theme_mod.get_theme(self.theme_id)

    # ---------- 分区 ----------
    def zone(self, zid):
        for zone in self.zones:
            if zone["id"] == zid:
                return zone
        return None

    def category_zone_id(self, category):
        """找到某分类应落入的分区：内置分区优先，其次用户自建的同名分区。"""
        builtin = CATEGORY_TO_ZONE.get(category)
        if builtin and self.zone(builtin) is not None:
            return builtin
        label = SMART_ZONE_LABELS.get(category)
        if label:
            target = label.strip().casefold()
            for zone in self.zones:
                if zone.get("kind", "desktop") != "desktop":
                    continue
                if zone.get("name", "").strip().casefold() == target:
                    return zone["id"]
        return None

    def ensure_smart_zone(self, category):
        """一键整理时按需补建 社交 / 下载 / 游戏 / 影音 分区，已有同名自建分区就直接用。"""
        zid = self.category_zone_id(category)
        if zid:
            return self.zone(zid)
        spec = SMART_ZONE_SPECS.get(category)
        if spec is None:
            return None
        builtin_id, name = spec
        zone = make_zone(builtin_id, name, 24, 24, ZONE_W, 200)
        self.zones.append(zone)
        return zone

    def auto_zone_for(self, category):
        """按类型 / 语义算默认要进的分区（只用于一键整理，不再作为隐式归类）。"""
        if category in SMART_ZONE_SPECS:
            smart = self.category_zone_id(category)
            if smart:
                return smart
        auto = CATEGORY_TO_ZONE.get(category)
        if auto and self.zone(auto) is not None:
            return auto
        other = self.zone("sys:other")
        if other is not None:
            return other["id"]
        return self.zones[0]["id"] if self.zones else None

    def zone_for(self, key, category=None, name=""):
        """某个桌面项现在归哪个分区：只认映射表里的显式分组；没进映射表的留在原生桌面。"""
        zid = self.assignments.get(key)
        if zid and zid != DESKTOP_ZONE and self.zone(zid) is not None:
            return zid
        return DESKTOP_ZONE

    def assign(self, key, zid, category=None):
        """把桌面项放进指定分区：写入映射表（不再靠自动分类隐式归组）。"""
        if not key:
            return False
        if zid == DESKTOP_ZONE:
            self.assignments[key] = DESKTOP_ZONE
            self.pop_native_pos(key)
            return True
        if self.zone(zid) is None:
            return False
        self.assignments[key] = zid
        return True

    def assign_desktop(self, key):
        """放回桌面自由区：移出映射表分组，由系统原生桌面显示。"""
        if not key:
            return False
        self.assignments[key] = DESKTOP_ZONE
        self.pop_desktop_pos(key)
        self.pop_native_pos(key)
        return True

    def reset_assign(self, key):
        self.assignments.pop(key, None)
        self.pop_desktop_pos(key)
        self.pop_native_pos(key)

    def prune_assignments(self, valid_keys):
        """删掉已经不存在的桌面项对应的指派。"""
        removed = 0
        for key in list(self.assignments.keys()):
            if key not in valid_keys:
                del self.assignments[key]
                removed += 1
        for key in list(self.desktop_positions.keys()):
            if key not in valid_keys:
                del self.desktop_positions[key]
        for key in list(self.native_positions.keys()):
            if key not in valid_keys:
                del self.native_positions[key]
        return removed

    def new_zone(self, name, x=None, y=None, w=ZONE_W, h=None, kind="desktop", path="", cat=""):
        zid = "c:" + uuid.uuid4().hex[:8]
        if x is None or y is None:
            x, y = self._free_spot(w, h or 250)
        zone = make_zone(zid, name, x, y, w, h or 250, kind=kind, path=path, cat=cat)
        self.zones.append(zone)
        return zone

    def _free_spot(self, w, h):
        """在已有分区右下角之外找一块不重叠的空位（找不到就错开叠放）。"""
        max_x = 24
        max_y = 24
        for zone in self.zones:
            max_x = max(max_x, zone["x"] + zone["w"])
            max_y = max(max_y, zone["y"] + zone["h"])
        cand_y = 24
        cand_x = max_x + 14
        # 超出常见屏幕宽度就往下一行放
        if cand_x + w > 1860:
            cand_x = 24
            cand_y = max_y + 14
        return cand_x, cand_y

    def delete_zone(self, zid):
        zone = self.zone(zid)
        if zone is None or len(self.zones) <= 1:
            return False
        self.zones.remove(zone)
        for key, target in list(self.assignments.items()):
            if target == zid:
                del self.assignments[key]
                self.pop_native_pos(key)
        return True

    # ---------- 布局 ----------
    def ensure_defaults(self, work, heights=None):
        """首次运行：建好 8 个默认分区并平铺。已有配置时只补缺失的兜底分区。"""
        if not self.zones:
            for zid, name, _kind in CATEGORY_ZONES:
                self.zones.append(make_zone(zid, name, 24, 24, ZONE_W, 200))
            self.layout_zones(work, heights or {})
            return True
        if self.zone("sys:other") is None:
            # 至少留一个兜底分区，避免所有分区被删光之后新出现的桌面项无处安放
            zone = make_zone("sys:other", "其他", 24, 24, ZONE_W, 200)
            self.zones.append(zone)
        return False

    def layout_zones(self, work, heights=None, first_ids=None):
        """把全部分区排开不重叠：优先按期望高度分列；列数超一屏时压矮均摊，绝不折回覆盖。

        heights: {zid: px}，只作为期望高度。
        first_ids: 需要优先摆到最前面的分区 id（例如一键整理时把系统分区放左上角）。
        """
        n = len(self.zones)
        if n == 0:
            return
        ordered = list(self.zones)
        if first_ids:
            front = [z for fid in first_ids for z in ordered if z["id"] == fid]
            front_ids = {z["id"] for z in front}
            ordered = front + [z for z in ordered if z["id"] not in front_ids]
        margin = 16
        gap = 14
        w = ZONE_W
        left = work.x() + margin
        top = work.y() + margin
        avail_w = max(w, work.width() - margin * 2)
        col_h = max(HEADER_H, work.height() - margin * 2)
        max_cols = max(1, (avail_w + gap) // (w + gap))
        desired = {}
        for zone in self.zones:
            h = int((heights or {}).get(zone["id"], zone.get("h", 300)))
            desired[zone["id"]] = max(HEADER_H, min(h, col_h))
        # 先按期望高度竖着装列，能几列装下就几列，不白白压矮分区
        columns = []
        current = []
        used = 0
        for zone in ordered:
            h = desired[zone["id"]]
            need = (gap if current else 0) + h
            if current and used + need > col_h:
                columns.append(current)
                current = []
                used = 0
                need = h
            current.append(zone)
            used += need
        if current:
            columns.append(current)
        if len(columns) <= max_cols:
            for col_idx, col_zones in enumerate(columns):
                x = left + col_idx * (w + gap)
                y = top
                for zone in col_zones:
                    h = desired[zone["id"]]
                    zone["x"], zone["y"], zone["w"], zone["h"] = int(x), int(y), int(w), int(h)
                    y += h + gap
            return
        # 期望高度需要的列数超出一屏：固定用最大列数，按每列行数均摊高度，保证不重叠也不出屏
        cols = min(n, max_cols)
        rows = (n + cols - 1) // cols
        max_h = max(HEADER_H, (col_h - (rows - 1) * gap) // rows)
        col_ys = {}
        for idx, zone in enumerate(ordered):
            col = idx // rows
            x = left + col * (w + gap)
            y = col_ys.get(col, top)
            h = max(HEADER_H, min(desired[zone["id"]], max_h))
            zone["x"], zone["y"], zone["w"], zone["h"] = int(x), int(y), int(w), int(h)
            col_ys[col] = y + h + gap