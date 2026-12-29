# -*- coding: utf-8 -*-
"""PyInstaller 打包（便携版 + 目录版）。

    python tools\\build_exe.py --mode both        # 便携版 + 目录版（默认）
    python tools\\build_exe.py --mode portable    # 只出单文件便携版
    python tools\\build_exe.py --mode onedir      # 只出目录版（安装包的原料）

产物：
    目录版   dist\\WildCodeDesktopOrganizer\\WildCodeDesktopOrganizer.exe
    便携版   dist\\WildCode-DesktopOrganizer-<版本>-portable.exe   （单文件，双击即用）

目录版是安装包的原料（启动快、没有 %TEMP%\\_MEIxxxx 解压目录，不怕清理软件误删）；
便携版每次启动解压到临时目录，适合发给别人直接跑，也用于便携版的自动升级自替换。

打包完会用 tools\\sign.py 盖 WildCode 签名（找不到证书/signtool 时跳过，不阻塞）；
目录版 exe 必须在打安装包之前签好，安装包里带的就是签过名的文件。
"""

import argparse
import os
import re
import shutil
import subprocess
import sys

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
if ROOT not in sys.path:
    sys.path.insert(0, ROOT)
TOOLS = os.path.join(ROOT, "tools")
if TOOLS not in sys.path:
    sys.path.insert(0, TOOLS)

APP_NAME = "WildCodeDesktopOrganizer"

# 运行时 import 的都是显式模块；这里仍全部点名，防止以后改成延迟导入时漏进包
HIDDEN_IMPORTS = [
    "organizer",
    "organizer.app",
    "organizer.appinfo",
    "organizer.items",
    "organizer.storage",
    "organizer.storage_ui",
    "organizer.store",
    "organizer.theme",
    "organizer.update_ui",
    "organizer.updater",
    "organizer.watchdog",
    "organizer.widgets",
    "organizer.window",
    "organizer.win32desk",
]

# PySide6 装了整套（3D / WebEngine / Quick / Multimedia…），这里只用到 QtCore + QtGui + QtWidgets
EXCLUDES = [
    "tkinter",
    "unittest",
    "pydoc_data",
    "PySide6.Qt3DAnimation", "PySide6.Qt3DCore", "PySide6.Qt3DExtras", "PySide6.Qt3DInput",
    "PySide6.Qt3DLogic", "PySide6.Qt3DRender",
    "PySide6.QtAxContainer", "PySide6.QtBluetooth", "PySide6.QtCanvasPainter",
    "PySide6.QtCharts", "PySide6.QtDataVisualization", "PySide6.QtDesigner", "PySide6.QtGraphs",
    "PySide6.QtGraphsWidgets", "PySide6.QtHelp", "PySide6.QtHttpServer", "PySide6.QtLocation",
    "PySide6.QtMultimedia", "PySide6.QtMultimediaWidgets", "PySide6.QtNetworkAuth",
    "PySide6.QtNfc", "PySide6.QtPdf", "PySide6.QtPdfWidgets", "PySide6.QtPositioning",
    "PySide6.QtPrintSupport", "PySide6.QtQml", "PySide6.QtQuick", "PySide6.QtQuick3D",
    "PySide6.QtQuickControls2", "PySide6.QtQuickTest", "PySide6.QtQuickWidgets",
    "PySide6.QtRemoteObjects", "PySide6.QtScxml", "PySide6.QtSensors", "PySide6.QtSerialBus",
    "PySide6.QtSerialPort", "PySide6.QtSpatialAudio", "PySide6.QtSql", "PySide6.QtStateMachine",
    "PySide6.QtSvg", "PySide6.QtSvgWidgets", "PySide6.QtTest", "PySide6.QtTextToSpeech",
    "PySide6.QtUiTools", "PySide6.QtWebChannel", "PySide6.QtWebEngineCore",
    "PySide6.QtWebEngineQuick", "PySide6.QtWebEngineWidgets", "PySide6.QtWebSockets",
    "PySide6.QtWebView", "PySide6.QtXml",
]


def read_version():
    with open(os.path.join(ROOT, "organizer", "appinfo.py"), "r", encoding="utf-8") as handle:
        found = re.search(r'__version__ = "([^"]*)"', handle.read())
    return found.group(1) if found else "0.0.0.0"


def dist_dir():
    return os.path.join(ROOT, "dist")


def onedir_dir():
    return os.path.join(dist_dir(), APP_NAME)


def onedir_exe():
    return os.path.join(onedir_dir(), APP_NAME + ".exe")


def portable_raw():
    """PyInstaller 单文件模式的原始输出名。"""
    return os.path.join(dist_dir(), APP_NAME + ".exe")


def portable_path(version=None):
    version = version or read_version()
    return os.path.join(dist_dir(), "WildCode-DesktopOrganizer-%s-portable.exe" % version)


def installer_path(version=None):
    version = version or read_version()
    return os.path.join(dist_dir(), "WildCode-Desktop-Organizer-Setup-%s.exe" % version)


def kill_running():
    """只关掉本仓库 dist 下还在跑的旧进程；已安装到 Program Files 的实例不动，避免打包把用户桌面图标藏起来后进程被强杀。"""
    script = r"""
$root = $env:WC_REPO_ROOT
Get-CimInstance Win32_Process | Where-Object {
    $_.Name -eq 'WildCodeDesktopOrganizer.exe' -or $_.Name -like 'WildCode-DesktopOrganizer-*-portable.exe'
} | Where-Object {
    $_.ExecutablePath -and $_.ExecutablePath.StartsWith($root, [StringComparison]::OrdinalIgnoreCase)
} | ForEach-Object {
    Stop-Process -Id $_.ProcessId -Force -ErrorAction SilentlyContinue
}
"""
    try:
        subprocess.run(
            ["powershell", "-NoProfile", "-NonInteractive", "-Command", script],
            env=dict(os.environ, WC_REPO_ROOT=ROOT),
            capture_output=True,
            timeout=30,
        )
    except Exception:  # noqa: BLE001
        pass


def pyinstaller_args(mode):
    args = [
        sys.executable, "-m", "PyInstaller",
        "--noconfirm", "--clean", "--windowed",
        "--name", APP_NAME,
        "--icon", os.path.join(ROOT, "assets", "app.ico"),
        "--add-data", os.path.join(ROOT, "assets") + os.pathsep + "assets",
        "--version-file", os.path.join(TOOLS, "version_info.txt"),
        "--distpath", dist_dir(),
        "--workpath", os.path.join(ROOT, "build"),
        "--specpath", os.path.join(ROOT, "build"),
    ]
    for name in HIDDEN_IMPORTS:
        args += ["--hidden-import", name]
    for name in EXCLUDES:
        args += ["--exclude-module", name]
    args.append("--onefile" if mode == "portable" else "--onedir")
    args.append(os.path.join(ROOT, "main.py"))
    return args


def sign_file(path):
    try:
        import sign
    except ImportError:
        print("[签名] 找不到 tools\\sign.py，跳过")
        return "skipped"
    status, detail = sign.sign_file(path)
    print("[签名] %s -> %s %s" % (os.path.basename(path), status, detail))
    return status


def clean_old_outputs():
    """清掉上一次打包留下的同名产物，避免把旧版本混进安装包。"""
    for path in (portable_raw(), onedir_dir()):
        if os.path.isdir(path):
            shutil.rmtree(path, ignore_errors=True)
        elif os.path.isfile(path):
            try:
                os.remove(path)
            except OSError:
                pass


def build(mode, sign=True, clean=True):
    if clean:
        clean_old_outputs()
    version = read_version()
    env = dict(os.environ)
    env.pop("PYTHONPATH", None)  # 外部 PYTHONPATH 会把无关包带进扫描
    print("[打包] %s（版本 %s）" % (mode, version))
    code = subprocess.call(pyinstaller_args(mode), cwd=ROOT, env=env)
    if code != 0:
        print("[失败] %s 打包退出码 %d" % (mode, code))
        return code
    if mode == "onedir":
        target = onedir_exe()
        if not os.path.isfile(target):
            print("[失败] 没找到产物：%s" % target)
            return 1
        if sign:
            sign_file(target)
        print("[产物] 目录版 %s（%s，%.1f MB）" % (target, _dir_size(onedir_dir()), _dir_size(onedir_dir()) / 1048576.0))
    else:
        raw = portable_raw()
        if not os.path.isfile(raw):
            print("[失败] 没找到产物：%s" % raw)
            return 1
        if sign:
            sign_file(raw)
        target = portable_path(version)
        if os.path.isfile(target):
            os.remove(target)
        os.replace(raw, target)
        print("[产物] 便携版 %s（%.1f MB）" % (target, os.path.getsize(target) / 1048576.0))
    return 0


def _dir_size(folder):
    total = 0
    for base, _dirs, files in os.walk(folder):
        for name in files:
            try:
                total += os.path.getsize(os.path.join(base, name))
            except OSError:
                pass
    return total


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--mode", choices=("portable", "onedir", "both"), default="both")
    parser.add_argument("--no-sign", action="store_true")
    args = parser.parse_args()
    if not os.path.isfile(os.path.join(ROOT, "assets", "app.ico")):
        print("[提示] 缺少 assets\\app.ico，先生成：py -3.12 tools\\make_icon.py")
        return 1
    kill_running()
    modes = ["portable", "onedir"] if args.mode == "both" else [args.mode]
    for mode in modes:
        code = build(mode, sign=not args.no_sign)
        if code:
            return code
    return 0


if __name__ == "__main__":
    sys.exit(main())