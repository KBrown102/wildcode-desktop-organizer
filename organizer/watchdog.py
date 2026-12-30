# -*- coding: utf-8 -*-
"""桌面图标守护进程：主程序被强杀 / 崩溃没来得及恢复图标时，由独立小进程把桌面图标重新显示出来。

做法：主程序启动时拉起一个隐藏的 PowerShell 子进程（不随 Qt 窗口退出），它只做一件事——
等主进程句柄结束后调用 user32 ShowWindow(FolderView, SW_SHOW)。
正常退出时主程序自己已经恢复图标，并主动结束守护进程；非正常退出时守护进程兜底。
"""

from __future__ import annotations

import logging
import os
import subprocess
import sys
import tempfile

from . import store as store_mod

log = logging.getLogger("wc_organizer")

# 只写 ASCII，避免 Windows PowerShell 5.1 读 UTF-8 无 BOM 脚本时中文乱码
_PS_SCRIPT = r"""param([int]$ParentPid, [string]$RestoreExe = "")
$ErrorActionPreference = 'SilentlyContinue'
try {
    $p = Get-Process -Id $ParentPid -ErrorAction Stop
    $p.WaitForExit()
} catch {}
Add-Type -TypeDefinition @"
using System;
using System.Runtime.InteropServices;
public static class WcIconGuard {
    [DllImport("user32.dll", CharSet = CharSet.Unicode)]
    static extern IntPtr FindWindowW(string lpClassName, string lpWindowName);
    [DllImport("user32.dll", CharSet = CharSet.Unicode)]
    static extern IntPtr FindWindowExW(IntPtr hWndParent, IntPtr hWndChildAfter, string lpszClass, string lpszWindow);
    [DllImport("user32.dll")]
    static extern bool ShowWindow(IntPtr hWnd, int nCmdShow);
    [DllImport("user32.dll")]
    static extern bool EnumWindows(EnumProc lpEnumFunc, IntPtr lParam);
    delegate bool EnumProc(IntPtr hWnd, IntPtr lParam);

    public static void Restore() {
        IntPtr progman = FindWindowW("Progman", null);
        IntPtr defview = progman != IntPtr.Zero
            ? FindWindowExW(progman, IntPtr.Zero, "SHELLDLL_DefView", null)
            : IntPtr.Zero;
        if (defview == IntPtr.Zero) {
            IntPtr found = IntPtr.Zero;
            EnumWindows(delegate(IntPtr hWnd, IntPtr lParam) {
                if (found != IntPtr.Zero) return false;
                IntPtr dv = FindWindowExW(hWnd, IntPtr.Zero, "SHELLDLL_DefView", null);
                if (dv != IntPtr.Zero) {
                    found = dv;
                    return false;
                }
                return true;
            }, IntPtr.Zero);
            defview = found;
        }
        if (defview == IntPtr.Zero) return;
        IntPtr lv = FindWindowExW(defview, IntPtr.Zero, "SysListView32", "FolderView");
        if (lv == IntPtr.Zero) return;
        ShowWindow(lv, 5);
        ShowWindow(lv, 5);
    }
}
"@
[WcIconGuard]::Restore()
if ($RestoreExe -and (Test-Path -LiteralPath $RestoreExe)) {
    try {
        Start-Process -FilePath $RestoreExe -ArgumentList '--restore-park' -WindowStyle Hidden -Wait
    } catch {}
}
"""


def script_path():
    try:
        base = store_mod.config_dir()
    except Exception:  # noqa: BLE001
        base = tempfile.gettempdir()
    return os.path.join(base, "icon_watchdog.ps1")


def ensure_script():
    path = script_path()
    try:
        old = ""
        if os.path.isfile(path):
            with open(path, "r", encoding="ascii", errors="ignore") as handle:
                old = handle.read()
        if old != _PS_SCRIPT:
            with open(path, "w", encoding="ascii", newline="\r\n") as handle:
                handle.write(_PS_SCRIPT)
        return path
    except OSError:
        log.warning("icon watchdog script write failed", exc_info=True)
        return None


def powershell_exe():
    root = os.environ.get("SystemRoot") or r"C:\Windows"
    candidate = os.path.join(root, "System32", "WindowsPowerShell", "v1.0", "powershell.exe")
    if os.path.isfile(candidate):
        return candidate
    return "powershell.exe"


def start(parent_pid=None, detach=True):
    """给 parent_pid 拉起守护进程；返回 Popen 或 None。失败永远不影响主程序启动。"""
    if os.name != "nt":
        return None
    if os.environ.get("WC_ORGANIZER_NO_WATCHDOG"):
        return None
    try:
        path = ensure_script()
        if not path:
            return None
        pid = int(parent_pid if parent_pid is not None else os.getpid())
        cmd = [
            powershell_exe(), "-NoProfile", "-NonInteractive",
            "-WindowStyle", "Hidden", "-ExecutionPolicy", "Bypass",
            "-File", path, "-ParentPid", str(pid),
        ]
        if getattr(sys, "frozen", False):
            cmd += ["-RestoreExe", sys.executable]
        flags = getattr(subprocess, "CREATE_NO_WINDOW", 0x08000000) if detach else 0
        proc = subprocess.Popen(
            cmd,
            stdin=subprocess.DEVNULL,
            stdout=subprocess.DEVNULL,
            stderr=subprocess.DEVNULL,
            creationflags=flags,
            close_fds=True,
        )
        log.info("icon watchdog started pid=%s parent=%s", proc.pid, pid)
        return proc
    except Exception:  # noqa: BLE001
        log.warning("icon watchdog start failed", exc_info=True)
        return None


def stop(proc):
    """正常退出时主动结束守护进程（此时主程序已经自己恢复图标）。"""
    if proc is None:
        return
    try:
        if proc.poll() is None:
            proc.terminate()
    except Exception:  # noqa: BLE001
        pass


if __name__ == "__main__":
    # 手动测试：python -m organizer.watchdog <pid>
    start(int(sys.argv[1]) if len(sys.argv) > 1 else os.getppid())