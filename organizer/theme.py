# -*- coding: utf-8 -*-
"""皮肤（主题）定义。

这里所有皮肤都是免费的，没有 VIP 专属，也没有在线皮肤商城。
每个分区可以在当前皮肤的基础上单独覆盖 颜色 / 透明度 / 字号 / 圆角。
"""

from __future__ import annotations

DEFAULT_THEME = "obsidian"

# 字段说明：
#   panel      面板底色 #rrggbb
#   opacity    默认不透明度 0-100
#   border     描边色 #rrggbb
#   border_a   描边透明度 0-255
#   title      分区标题色
#   text       图标名称色
#   muted      次要文字 / 计数色
#   accent     选中、拖拽提示、强调色
#   radius     默认圆角
#   dark       是否深色皮肤（决定高光 / 阴影的方向）
THEMES = [
    {
        "id": "obsidian", "name": "曜石", "desc": "深色半透明，配亮色和暗色壁纸都不抢戏",
        "panel": "#0f131b", "opacity": 72, "border": "#ffffff", "border_a": 30,
        "title": "#f5f7fb", "text": "#e8ecf4", "muted": "#98a2b8",
        "accent": "#5b8cff", "radius": 16, "dark": True,
    },
    {
        "id": "mist", "name": "雾白", "desc": "白色毛玻璃，干净、信息清楚",
        "panel": "#ffffff", "opacity": 80, "border": "#000000", "border_a": 22,
        "title": "#16202c", "text": "#253245", "muted": "#6c7a8c",
        "accent": "#2f6fed", "radius": 16, "dark": False,
    },
    {
        "id": "amber", "name": "暖橙", "desc": "夜间护眼的暖色深底",
        "panel": "#1d1610", "opacity": 76, "border": "#ffb066", "border_a": 46,
        "title": "#ffeeda", "text": "#f4e6d6", "muted": "#b79c82",
        "accent": "#ff9a45", "radius": 16, "dark": True,
    },
    {
        "id": "sakura", "name": "樱粉", "desc": "浅粉底 + 玫红强调，偏柔和的桌面",
        "panel": "#fff0f4", "opacity": 82, "border": "#ff7aa2", "border_a": 60,
        "title": "#6f2842", "text": "#5a2a3c", "muted": "#a06e80",
        "accent": "#ff6b9a", "radius": 18, "dark": False,
    },
    {
        "id": "matcha", "name": "抹茶", "desc": "浅绿底 + 草木绿强调，安静耐看",
        "panel": "#eef5e8", "opacity": 82, "border": "#5f9a4a", "border_a": 66,
        "title": "#23421f", "text": "#2d452a", "muted": "#6f8a69",
        "accent": "#4e9a3d", "radius": 16, "dark": False,
    },
    {
        "id": "ocean", "name": "海盐", "desc": "浅蓝底 + 湖蓝强调，清爽",
        "panel": "#e9f3ff", "opacity": 82, "border": "#4b8fe0", "border_a": 62,
        "title": "#14355e", "text": "#1d3c61", "muted": "#64809e",
        "accent": "#2f7fe6", "radius": 16, "dark": False,
    },
    {
        "id": "violet", "name": "暮紫", "desc": "深紫半透明，强调色偏亮紫",
        "panel": "#15122a", "opacity": 78, "border": "#a78bfa", "border_a": 56,
        "title": "#efeaff", "text": "#e4defa", "muted": "#9a90bc",
        "accent": "#a78bfa", "radius": 16, "dark": True,
    },
    {
        "id": "minimal", "name": "线框", "desc": "几乎全透明，只留一圈细线和文字",
        "panel": "#0a0c10", "opacity": 16, "border": "#ffffff", "border_a": 70,
        "title": "#ffffff", "text": "#ffffff", "muted": "#c8ced8",
        "accent": "#ffffff", "radius": 12, "dark": True,
    },
    {
        "id": "paper", "name": "纸感", "desc": "米黄纸面，接近实底，适合花花绿绿的壁纸",
        "panel": "#f6efe0", "opacity": 88, "border": "#b59b6d", "border_a": 90,
        "title": "#3c2f1c", "text": "#3c2f1c", "muted": "#8a7a5f",
        "accent": "#b4602a", "radius": 10, "dark": False,
    },
]

THEME_BY_ID = {t["id"]: t for t in THEMES}

DEFAULT_FONT_SIZE = 12
DEFAULT_FONT_FAMILY = "Microsoft YaHei UI"


def get_theme(theme_id):
    """按 id 取皮肤，找不到回落到默认皮肤。"""
    return THEME_BY_ID.get(theme_id) or THEME_BY_ID[DEFAULT_THEME]


def resolve_style(zone, theme):
    """把「皮肤默认 + 分区覆盖」合成一份最终样式。

    zone 里的 color / opacity / font / radius 为 None 时表示跟随皮肤。
    """
    style = {
        "panel": zone.get("color") or theme["panel"],
        "opacity": zone.get("opacity") if zone.get("opacity") is not None else theme["opacity"],
        "border": theme["border"],
        "border_a": theme["border_a"],
        "title": theme["title"],
        "text": theme["text"],
        "muted": theme["muted"],
        "accent": theme["accent"],
        "radius": zone.get("radius") if zone.get("radius") is not None else theme["radius"],
        "font": zone.get("font") or DEFAULT_FONT_SIZE,
        "dark": theme["dark"],
    }
    return style