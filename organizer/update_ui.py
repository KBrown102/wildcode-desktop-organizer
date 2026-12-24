# -*- coding: utf-8 -*-
"""更新相关界面与后台线程：检查线程、下载线程、发现新版本对话框。"""

from __future__ import annotations

import time

from PySide6.QtCore import QThread, Qt, Signal
from PySide6.QtWidgets import QDialog, QHBoxLayout, QLabel, QPlainTextEdit, QPushButton, QVBoxLayout

from . import appinfo, updater

UPDATE_QSS = """
QDialog { background: #161b24; }
QLabel { color: #d5dbe6; font-family: "Microsoft YaHei UI"; font-size: 13px; }
QLabel#updTitle { color: #f3f5f9; font-size: 17px; font-weight: 600; }
QLabel#updSub { color: #9fb4d8; font-size: 12px; }
QLabel#updHint { color: #f0b35a; font-size: 12px; }
QPlainTextEdit { background: #0f131b; color: #dfe5ef; border: 1px solid #2c3442;
    border-radius: 8px; padding: 8px; font-family: "Microsoft YaHei UI"; font-size: 12px; }
QPushButton#updBtn { background: #232a36; color: #e8ecf4; border: 1px solid #344052;
    border-radius: 8px; padding: 8px 18px; font-family: "Microsoft YaHei UI"; font-size: 13px; }
QPushButton#updBtn:hover { background: #2c3646; }
QPushButton#updPrimary { background: #3b6fe0; color: #ffffff; border: none;
    border-radius: 8px; padding: 8px 22px; font-family: "Microsoft YaHei UI"; font-size: 13px; font-weight: 600; }
QPushButton#updPrimary:hover { background: #4b7fef; }
"""


def fmt_size(num):
    value = float(num or 0)
    for unit in ("B", "KB", "MB", "GB"):
        if value < 1024 or unit == "GB":
            return ("%d %s" % (value, unit)) if unit == "B" else ("%.1f %s" % (value, unit))
        value /= 1024.0
    return ""


def fmt_time(iso_text):
    text = str(iso_text or "").strip()
    if not text:
        return ""
    try:
        stamp = time.strptime(text[:19], "%Y-%m-%dT%H:%M:%S")
    except ValueError:
        return text[:16]
    return time.strftime("%Y-%m-%d %H:%M", stamp)


class UpdateCheckThread(QThread):
    """后台读 GitHub releases/latest；结果用 result(dict) 发回主线程。"""

    result = Signal(dict)

    def __init__(self, repo=None, parent=None):
        super().__init__(parent)
        self.repo = repo

    def run(self):
        try:
            info = updater.check(self.repo)
        except Exception as exc:  # noqa: BLE001
            info = {"ok": False, "error": "检查更新出错：%s" % exc}
        self.result.emit(info)


class UpdateDownloadThread(QThread):
    """后台下载升级包；progress(已下载, 总大小)，done(ok, path, error)。"""

    progress = Signal(int, int)
    done = Signal(bool, str, str)

    def __init__(self, asset, dest_dir=None, parent=None):
        super().__init__(parent)
        self.asset = asset
        self.dest_dir = dest_dir
        self._cancel = False

    def cancel(self):
        self._cancel = True

    def run(self):
        try:
            ok, path, error = updater.download(
                self.asset,
                dest_dir=self.dest_dir,
                progress=lambda done, total: self.progress.emit(int(done), int(total)),
                cancel=lambda: self._cancel,
            )
        except Exception as exc:  # noqa: BLE001
            ok, path, error = False, "", "下载出错：%s" % exc
        self.done.emit(bool(ok), path, error)


class UpdateDialog(QDialog):
    """发现新版本对话框。exec() 之后看 self.choice：update / later / skip。"""

    def __init__(self, info, manual=True, parent=None):
        super().__init__(parent)
        self.info = info or {}
        self.manual = manual
        self.choice = "later"
        self.setWindowTitle("发现新版本")
        self.setStyleSheet(UPDATE_QSS)
        self.setMinimumWidth(540)
        self.setWindowFlag(Qt.WindowType.WindowStaysOnTopHint, True)

        version = self.info.get("version") or ""
        target = self.info.get("target") or self.info.get("asset") or {}
        layout = QVBoxLayout(self)
        layout.setContentsMargins(22, 20, 22, 18)
        layout.setSpacing(10)

        title = QLabel("发现新版本  v%s" % version)
        title.setObjectName("updTitle")
        layout.addWidget(title)

        sub_bits = ["当前版本 v%s → v%s" % (appinfo.version_text(), version)]
        published = fmt_time(self.info.get("published_at"))
        if published:
            sub_bits.append("发布时间 %s" % published)
        sub = QLabel(" · ".join(sub_bits))
        sub.setObjectName("updSub")
        layout.addWidget(sub)

        if target.get("name"):
            size_bits = []
            if target.get("size"):
                size_bits.append(fmt_size(target["size"]))
            asset_line = QLabel("升级包：%s%s" % (target["name"], ("（%s）" % "，".join(size_bits)) if size_bits else ""))
            asset_line.setObjectName("updSub")
            asset_line.setWordWrap(True)
            layout.addWidget(asset_line)

        notes = QPlainTextEdit()
        notes.setReadOnly(True)
        notes.setPlainText(str(self.info.get("notes") or "（这个版本没有填写更新说明）"))
        notes.setMinimumHeight(180)
        notes.setMaximumHeight(260)
        layout.addWidget(notes)

        if not updater.is_frozen():
            hint = QLabel("当前是源码运行：下载后打开发布页，不会自动覆盖安装。")
            hint.setObjectName("updHint")
            hint.setWordWrap(True)
            layout.addWidget(hint)

        row = QHBoxLayout()
        row.setSpacing(10)
        btn_skip = QPushButton("跳过此版本")
        btn_skip.setObjectName("updBtn")
        btn_skip.setToolTip("自动检查不再提示这个版本；以后手动点「检查更新」还能看到")
        btn_skip.clicked.connect(lambda: self._finish("skip"))
        row.addWidget(btn_skip)
        row.addStretch(1)
        btn_later = QPushButton("稍后")
        btn_later.setObjectName("updBtn")
        btn_later.clicked.connect(lambda: self._finish("later"))
        row.addWidget(btn_later)
        btn_now = QPushButton("立即更新")
        btn_now.setObjectName("updPrimary")
        btn_now.setDefault(True)
        btn_now.clicked.connect(lambda: self._finish("update"))
        row.addWidget(btn_now)
        layout.addLayout(row)

    def _finish(self, choice):
        self.choice = choice
        if choice == "update":
            self.accept()
        else:
            self.reject()