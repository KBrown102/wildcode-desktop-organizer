# -*- coding: utf-8 -*-
"""程序标识：标题、版本号、更新源。

版本号只在这里写一处（`__version__`），托盘提示、更新比较、安装包文件名都从这里取；
打包时 exe 的文件版本由 tools/version_info.txt 决定，两处一起改用 tools/bump_version.py。
"""

APP_TITLE = "WildCode 桌面整理"
__version__ = "1.1.0.0"
APP_ID = "WildCodeDesktopOrganizer"
PUBLISHER = "WildCode"
APP_URL = "https://github.com/KBrown102/wildcode-desktop-organizer"
WEBSITE_URL = "https://organizer.wildcode.cn"
STUDIO_URL = "https://wildcode.club"
FEEDBACK_EMAIL = "835311973@qq.com"
# 内置更新源：留空则自动检查直接跳过；换仓库只改这一行
DEFAULT_UPDATE_REPO = "KBrown102/wildcode-desktop-organizer"
UPDATE_URL = "https://github.com/%s/releases"


def version_tuple(text=None):
    """把 "1.0.0.0" / "v1.0.1" 解析成整数元组，解析不了的段按 0 处理。"""
    source = (text or __version__).strip().lstrip("vV")
    parts = []
    for chunk in source.replace("-", ".").replace("_", ".").split("."):
        digits = ""
        for char in chunk:
            if char.isdigit():
                digits += char
            else:
                break
        parts.append(int(digits) if digits else 0)
    return tuple(parts) if parts else (0,)


def version_text():
    """展示用版本（四段）。"""
    return ".".join(str(part) for part in version_tuple(__version__))


def short_version():
    """两段短版本，例如 v1.0。"""
    return "v" + ".".join(str(part) for part in version_tuple(__version__)[:2])