# -*- coding: utf-8 -*-
"""把目录版打成正式安装包（Inno Setup 6）。

前置：python tools\\build_exe.py --mode onedir 产出 dist\\WildCodeDesktopOrganizer\\
    python tools\\build_installer.py

产物：dist\\WildCode-Desktop-Organizer-Setup-<版本>.exe（免 UAC，默认装到用户程序目录，
带开始菜单、可选桌面图标、控制面板卸载项；用户配置在 %APPDATA%\\WildCodeDesktopOrganizer，卸载不删）。

需要 Inno Setup 6 的 ISCC.exe：依次找
    %INNO_SETUP_ISCC%
    %LOCALAPPDATA%\\Programs\\Inno Setup 6\\ISCC.exe
    C:\\Program Files (x86)\\Inno Setup 6\\ISCC.exe
    C:\\Program Files\\Inno Setup 6\\ISCC.exe
    PATH 里的 iscc
"""

import argparse
import os
import subprocess
import sys

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
TOOLS = os.path.join(ROOT, "tools")
for _path in (ROOT, TOOLS):
    if _path not in sys.path:
        sys.path.insert(0, _path)

APP_NAME = "WildCodeDesktopOrganizer"
SCRIPT = os.path.join(TOOLS, "installer", "WildCodeDesktopOrganizer.iss")


def find_iscc():
    candidates = [
        os.environ.get("INNO_SETUP_ISCC"),
        os.path.join(os.environ.get("LOCALAPPDATA", ""), "Programs", "Inno Setup 6", "ISCC.exe"),
        r"C:\Program Files (x86)\Inno Setup 6\ISCC.exe",
        r"C:\Program Files\Inno Setup 6\ISCC.exe",
    ]
    for path in candidates:
        if path and os.path.isfile(path):
            return path
    for root in (os.environ.get("PATH", "") or "").split(";"):
        root = root.strip()
        if not root:
            continue
        for name in ("ISCC.exe", "iscc.exe"):
            path = os.path.join(root, name)
            if os.path.isfile(path):
                return path
    return ""


def build(sign=True):
    import build_exe  # noqa: E402
    import sign as sign_mod  # noqa: E402

    version = build_exe.read_version()
    onedir_exe = build_exe.onedir_exe()
    if not os.path.isfile(onedir_exe):
        print("缺少目录版产物：%s" % onedir_exe)
        print("先执行：py -3.12 tools\\build_exe.py --mode onedir")
        return 1
    iscc = find_iscc()
    if not iscc:
        print("没找到 ISCC.exe（Inno Setup 6）。安装方式：winget install --id JRSoftware.InnoSetup -e")
        return 1

    command = [
        iscc,
        "/DMyAppVersion=%s" % version,
        "/DMyAppDir=%s" % build_exe.onedir_dir(),
        "/DMySourceRoot=%s" % ROOT,
        SCRIPT,
    ]
    print("版本 %s，ISCC：%s" % (version, iscc))
    code = subprocess.call(command, cwd=os.path.join(TOOLS, "installer"))
    if code != 0:
        print("打包安装包失败，退出码 %d" % code)
        return code

    target = build_exe.installer_path(version)
    if not os.path.isfile(target):
        print("没找到安装包：%s" % target)
        return 1
    if sign:
        status, detail = sign_mod.sign_file(target)
        print("[签名] %s -> %s %s" % (os.path.basename(target), status, detail))
    print("[产物] 安装包 %s（%.1f MB）" % (target, os.path.getsize(target) / 1048576.0))
    return 0


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--no-sign", action="store_true")
    args = parser.parse_args()
    return build(sign=not args.no_sign)


if __name__ == "__main__":
    sys.exit(main())