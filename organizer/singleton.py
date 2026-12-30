# -*- coding: utf-8 -*-
"""单实例保护：Windows 命名内核互斥体 + 本地 IPC 唤起已有窗口。

为什么不用 QLockFile：锁文件在进程被强杀、磁盘 IO 卡顿或不同启动目录下可能残留/误判，
自测脚本直接实例化 OrganizerApp 时也能绕过入口锁。命名互斥体由内核维护，进程退出
（包括崩溃、被任务管理器结束）会自动释放，不会留下死锁；并且放在 OrganizerApp 里，
任何绕过 main.py 的启动路径也会被拦住，不可能再出现两个进程同时接管桌面。
"""

from __future__ import annotations

import ctypes
import logging
import os

log = logging.getLogger("wc_organizer")

MUTEX_NAME = "Local\\WildCodeDesktopOrganizer.SingleInstance.v1"
IPC_SERVER_NAME = "WildCodeDesktopOrganizer-IPC-v1"

_handle = None
_acquired = False
_ipc_server = None
_mutex_owned_pid = None


class AlreadyRunning(RuntimeError):
    """已有另一个桌面整理进程在运行。"""


def acquire():
    """尝试拿单实例锁。同进程重复调用直接成功；别的进程已持有返回 False。"""
    global _handle, _acquired, _mutex_owned_pid
    if _acquired:
        return True
    if os.name == "nt":
        try:
            kernel32 = ctypes.WinDLL("kernel32", use_last_error=True)
            kernel32.CreateMutexW.argtypes = [ctypes.c_void_p, ctypes.c_bool, ctypes.c_wchar_p]
            kernel32.CreateMutexW.restype = ctypes.c_void_p
            handle = kernel32.CreateMutexW(None, False, MUTEX_NAME)
            if not handle:
                log.error("CreateMutexW failed: %s", ctypes.get_last_error())
                return False
            err = ctypes.get_last_error()
            if err == 183:  # ERROR_ALREADY_EXISTS
                kernel32.CloseHandle(ctypes.c_void_p(handle))
                return False
            _handle = handle
            _acquired = True
            _mutex_owned_pid = os.getpid()
            return True
        except Exception:  # noqa: BLE001
            log.exception("named mutex failed")
            return False
    # 非 Windows 兜底（开发环境）
    try:
        from PySide6.QtCore import QLockFile
        lock_path = os.path.join(os.path.expanduser("~"), ".wildcode_desktop_organizer.lock")
        lock = QLockFile(lock_path)
        lock.setStaleLockTime(0)
        if not lock.tryLock(0):
            return False
        _handle = lock
        _acquired = True
        _mutex_owned_pid = os.getpid()
        return True
    except Exception:  # noqa: BLE001
        return False


def release():
    global _handle, _acquired, _mutex_owned_pid, _ipc_server
    stop_ipc()
    if not _acquired:
        return
    try:
        if os.name == "nt" and _handle:
            ctypes.WinDLL("kernel32").CloseHandle(ctypes.c_void_p(_handle))
        elif _handle is not None and hasattr(_handle, "unlock"):
            _handle.unlock()
    except Exception:  # noqa: BLE001
        pass
    _handle = None
    _acquired = False
    _mutex_owned_pid = None


def is_acquired():
    return bool(_acquired)


def ensure_acquired():
    if not acquire():
        raise AlreadyRunning("WildCode 桌面整理已经在运行了")


def notify_existing(timeout_ms=500):
    """让已经运行的实例把主窗口弹出来；成功返回 True。"""
    try:
        from PySide6.QtNetwork import QLocalSocket
        sock = QLocalSocket()
        sock.connectToServer(IPC_SERVER_NAME)
        if not sock.waitForConnected(timeout_ms):
            return False
        sock.write(b"show")
        sock.flush()
        sock.waitForBytesWritten(timeout_ms)
        sock.disconnectFromServer()
        return True
    except Exception:  # noqa: BLE001
        return False


def start_ipc(on_show=None):
    """在当前（持锁的）进程里启动本地 IPC 监听，第二个实例可唤起主窗口。"""
    global _ipc_server
    try:
        from PySide6.QtNetwork import QLocalServer
        if _ipc_server is not None:
            return _ipc_server
        server = QLocalServer()
        # 持锁进程才有资格监听；先清理可能残留的同名管道
        try:
            QLocalServer.removeServer(IPC_SERVER_NAME)
        except Exception:  # noqa: BLE001
            pass
        if not server.listen(IPC_SERVER_NAME):
            log.warning("ipc listen failed: %s", server.errorString())
            return None
        def _on_conn():
            while server.hasPendingConnections():
                conn = server.nextPendingConnection()
                if conn is None:
                    continue
                conn.waitForReadyRead(200)
                data = bytes(conn.readAll()).decode("utf-8", "ignore").strip()
                conn.disconnectFromServer()
                conn.deleteLater()
                if on_show is not None and data == "show":
                    try:
                        on_show()
                    except Exception:  # noqa: BLE001
                        log.exception("ipc show handler failed")
        server.newConnection.connect(_on_conn)
        _ipc_server = server
        return server
    except Exception:  # noqa: BLE001
        log.exception("ipc server failed")
        return None


def stop_ipc():
    global _ipc_server
    if _ipc_server is not None:
        try:
            _ipc_server.close()
        except Exception:  # noqa: BLE001
            pass
        _ipc_server = None
