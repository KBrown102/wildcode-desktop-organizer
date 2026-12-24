# -*- coding: utf-8 -*-
"""改版本号：一条命令同步两处。

    python tools\\bump_version.py 1.0.1        # 自动补成 1.0.1.0
    python tools\\bump_version.py 1.0.1.0

会改：
    organizer\\appinfo.py       __version__（托盘提示、更新比较、安装包文件名都用它）
    tools\\version_info.txt     exe 文件版本（必须无 BOM，PyInstaller 才不报错）
"""

import os
import re
import sys

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
APPINFO = os.path.join(ROOT, "organizer", "appinfo.py")
VERSION_INFO = os.path.join(ROOT, "tools", "version_info.txt")


def normalize(text):
    parts = [chunk for chunk in str(text).strip().lstrip("vV").split(".") if chunk != ""]
    if not parts or not all(part.isdigit() for part in parts):
        raise ValueError("版本号只能是数字点段，例如 1.0.1 或 1.0.1.0")
    while len(parts) < 4:
        parts.append("0")
    return parts[:4]


def current():
    with open(APPINFO, "r", encoding="utf-8") as handle:
        source = handle.read()
    found = re.search(r'__version__ = "([^"]*)"', source)
    return found.group(1) if found else ""


def set_version(version_text):
    parts = normalize(version_text)
    version = ".".join(parts)
    tuple_literal = "(%s)" % ", ".join(parts)

    with open(APPINFO, "r", encoding="utf-8") as handle:
        source = handle.read()
    updated, count = re.subn(r'__version__ = "[^"]*"', '__version__ = "%s"' % version, source)
    if count != 1:
        raise RuntimeError("appinfo.py 里没找到唯一的 __version__ 赋值")
    with open(APPINFO, "w", encoding="utf-8") as handle:
        handle.write(updated)

    with open(VERSION_INFO, "r", encoding="utf-8") as handle:
        source = handle.read()
    source = re.sub(r"filevers=\([^)]*\)", "filevers=%s" % tuple_literal, source)
    source = re.sub(r"prodvers=\([^)]*\)", "prodvers=%s" % tuple_literal, source)
    source = re.sub(r"StringStruct\('FileVersion', '[^']*'\)",
                    "StringStruct('FileVersion', '%s')" % version, source)
    source = re.sub(r"StringStruct\('ProductVersion', '[^']*'\)",
                    "StringStruct('ProductVersion', '%s')" % version, source)
    with open(VERSION_INFO, "w", encoding="utf-8", newline="") as handle:
        handle.write(source)
    return version


def main():
    if len(sys.argv) != 2:
        print(__doc__)
        print("当前版本：%s" % current())
        return 2
    try:
        version = set_version(sys.argv[1])
    except (ValueError, RuntimeError) as exc:
        print(exc)
        return 2
    print("版本已改为 %s（organizer/appinfo.py + tools/version_info.txt）" % version)
    return 0


if __name__ == "__main__":
    sys.exit(main())