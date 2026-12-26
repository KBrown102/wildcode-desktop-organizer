# -*- coding: utf-8 -*-
"""收纳到其他盘：设置 / 迁移向导对话框 + 卸载前还原流程。"""

from __future__ import annotations

import ctypes
import logging
import os
import sys
import tempfile

from PySide6.QtCore import Qt
import ctypes.wintypes as wt
from PySide6.QtWidgets import (
    QCheckBox, QComboBox, QDialog, QGroupBox, QHBoxLayout, QLabel, QLineEdit, QListWidget,
    QMessageBox, QPushButton, QRadioButton, QSpinBox, QVBoxLayout,
)

from . import appinfo
from . import items as items_mod
from . import storage
from . import win32desk

log = logging.getLogger("wc_organizer")

STORAGE_QSS = """
QDialog { background: #171b22; color: #e8ecf4; font-family: "Microsoft YaHei UI"; font-size: 13px; }
QLabel { color: #d5dbe6; font-family: "Microsoft YaHei UI"; font-size: 13px; }
QLabel#dlgTitle { color: #f3f5f9; font-size: 16px; font-weight: 600; }
QLabel#dlgMuted { color: #93a0b5; font-size: 12px; }
QLabel#dlgPath { color: #ffd98a; font-size: 13px; }
QComboBox, QLineEdit, QSpinBox, QListWidget {
    background: #202734; color: #e8ecf4; border: 1px solid #334055;
    border-radius: 6px; padding: 5px 8px; font-family: "Microsoft YaHei UI"; font-size: 13px;
}
QComboBox::drop-down { border: none; width: 20px; }
QComboBox QAbstractItemView { background: #202734; color: #e8ecf4; selection-background-color: #2c4a8a; }
QListWidget { padding: 2px; }
QCheckBox { color: #d5dbe6; spacing: 7px; }
QRadioButton { color: #e3e8f1; spacing: 8px; }
QGroupBox {
    border: 1px solid #2c3442; border-radius: 8px; margin-top: 12px; padding: 12px 10px 6px 10px;
}
QGroupBox::title { subcontrol-origin: margin; left: 10px; padding: 0 4px; color: #b8c4d9; }
QPushButton#dlgBtn {
    background: #232a36; color: #e8ecf4; border: 1px solid #344052;
    border-radius: 8px; padding: 7px 16px; font-family: "Microsoft YaHei UI"; font-size: 13px;
}
QPushButton#dlgBtn:hover { background: #2c3646; }
QPushButton#dlgPrimary {
    background: #3b6fe0; color: #ffffff; border: none; border-radius: 8px;
    padding: 7px 18px; font-family: "Microsoft YaHei UI"; font-size: 13px; font-weight: 600;
}
QPushButton#dlgPrimary:hover { background: #4b7fef; }
QPushButton#dlgPrimary:disabled { background: #2b3242; color: #6c7688; }
"""


def _drive_text(drive):
    mark = "（系统盘，不建议）" if drive["is_system"] else ""
    label = (" " + drive["label"]) if drive.get("label") else ""
    return "%s%s%s  ·  可用 %s / 共 %s" % (
        drive["letter"], label, mark, storage.fmt_size(drive["free"]), storage.fmt_size(drive["total"]))


class StorageDialog(QDialog):
    """把桌面文件收纳到其他盘：选盘、选类型、大小阈值、自动收纳开关、迁移预览。"""

    def __init__(self, store, items, parent=None):
        super().__init__(parent)
        self.store = store
        self.items = list(items or [])
        self.cfg = storage.conf(store)
        self.drives = storage.fixed_drives()
        self.options = {}
        self.migrate_keys = []
        self.candidates = []
        self.kind_checks = {}

        self.setWindowTitle("把桌面文件收纳到其他盘")
        self.setModal(True)
        self.setMinimumWidth(600)
        self.setStyleSheet(STORAGE_QSS)
        self.setWindowFlag(Qt.WindowType.WindowStaysOnTopHint, True)

        layout = QVBoxLayout(self)
        layout.setContentsMargins(22, 18, 22, 18)
        layout.setSpacing(10)

        title = QLabel("把桌面文件收纳到其他盘")
        title.setObjectName("dlgTitle")
        layout.addWidget(title)

        intro = QLabel(
            "桌面本身就在 C 盘里。选一个空间大的盘，把桌面上的大文件搬过去：\n"
            "搬家会走「复制 → 校验文件内容 → 删原件」，中途失败两边都留原件，不会丢文件。"
        )
        intro.setWordWrap(True)
        intro.setObjectName("dlgMuted")
        layout.addWidget(intro)

        # ---- 目标位置 ----
        target_box = QGroupBox("收纳到哪里")
        target_layout = QVBoxLayout(target_box)
        target_layout.setSpacing(8)

        row = QHBoxLayout()
        row.addWidget(QLabel("目标盘"))
        self.drive_combo = QComboBox()
        for drive in self.drives:
            self.drive_combo.addItem(_drive_text(drive), drive["root"])
        row.addWidget(self.drive_combo, 1)
        target_layout.addLayout(row)

        row2 = QHBoxLayout()
        row2.addWidget(QLabel("文件夹名"))
        self.folder_edit = QLineEdit()
        self.folder_edit.setPlaceholderText(storage.default_storage_folder_name())
        row2.addWidget(self.folder_edit, 1)
        target_layout.addLayout(row2)

        self.path_label = QLabel("")
        self.path_label.setObjectName("dlgPath")
        self.path_label.setTextInteractionFlags(Qt.TextInteractionFlag.TextSelectableByMouse)
        target_layout.addWidget(self.path_label)
        layout.addWidget(target_box)

        # ---- 收哪些 ----
        rule_box = QGroupBox("收哪些文件（可以随时改）")
        rule_layout = QVBoxLayout(rule_box)
        rule_layout.setSpacing(8)

        kinds_row = QHBoxLayout()
        kinds_row.setSpacing(14)
        for key in storage.STORAGE_KINDS:
            chk = QCheckBox(storage.STORAGE_KIND_LABELS[key])
            if key == "installer":
                chk.setToolTip("桌面上的 .exe / .msi 安装包（大文件）")
            chk.setChecked(key in (self.cfg.get("kinds") or storage.DEFAULT_KINDS))
            chk.toggled.connect(self._refresh_preview)
            kinds_row.addWidget(chk)
            self.kind_checks[key] = chk
        kinds_row.addStretch(1)
        rule_layout.addLayout(kinds_row)

        size_row = QHBoxLayout()
        size_row.addWidget(QLabel("只搬大于"))
        self.size_spin = QSpinBox()
        self.size_spin.setRange(0, 102400)
        self.size_spin.setSingleStep(5)
        self.size_spin.setSuffix(" MB")
        self.size_spin.setSpecialValueText("不限大小")
        self.size_spin.setValue(max(0, int(self.cfg.get("min_size_mb", storage.DEFAULT_MIN_SIZE_MB) or 0)))
        self.size_spin.valueChanged.connect(self._refresh_preview)
        size_row.addWidget(self.size_spin)
        size_row.addWidget(QLabel("的文件（设为 0 就是不限大小）"))
        size_row.addStretch(1)
        rule_layout.addLayout(size_row)

        self.auto_check = QCheckBox("以后桌面新出现这类文件时，自动搬到这里（默认关闭，勾了才自动搬）")
        self.auto_check.setChecked(bool(self.cfg.get("auto", False)))
        rule_layout.addWidget(self.auto_check)

        keep_hint = QLabel(
            "不会被自动搬走：快捷方式（.lnk/.url）、文件夹、系统图标、OneDrive/坚果云等同步盘桌面，以及正在写入的文件。\n"
            "想收某个文件夹？把它直接拖进收纳分区就行；文件夹只在你手动拖的时候才会搬。"
        )
        keep_hint.setObjectName("dlgMuted")
        keep_hint.setWordWrap(True)
        rule_layout.addWidget(keep_hint)
        layout.addWidget(rule_box)

        # ---- 现有文件预览 ----
        self.preview_box = QGroupBox("现在桌面上的文件")
        preview_layout = QVBoxLayout(self.preview_box)
        preview_layout.setSpacing(6)
        self.preview_summary = QLabel("")
        self.preview_summary.setWordWrap(True)
        preview_layout.addWidget(self.preview_summary)
        self.preview_list = QListWidget()
        self.preview_list.setMaximumHeight(112)
        self.preview_list.setSelectionMode(QListWidget.SelectionMode.NoSelection)
        preview_layout.addWidget(self.preview_list)
        self.migrate_check = QCheckBox("同时把上面这些现在符合条件、且大于阈值的文件搬过去")
        self.migrate_check.setChecked(True)
        preview_layout.addWidget(self.migrate_check)
        layout.addWidget(self.preview_box)

        # ---- 按钮 ----
        footer = QHBoxLayout()
        footer.addStretch(1)
        cancel_btn = QPushButton("取消")
        cancel_btn.setObjectName("dlgBtn")
        cancel_btn.clicked.connect(self.reject)
        footer.addWidget(cancel_btn)
        self.ok_btn = QPushButton("开始收纳")
        self.ok_btn.setObjectName("dlgPrimary")
        self.ok_btn.clicked.connect(self.accept)
        footer.addWidget(self.ok_btn)
        layout.addLayout(footer)

        self._init_from_config()
        self._refresh_preview()

    # ---- 初始化 ----
    def _init_from_config(self):
        cfg_root = (self.cfg.get("root") or "").strip()
        if not self.drives:
            self.path_label.setText("没有找到可用的固定硬盘（只支持本地固定盘，不认 U 盘 / 网络盘）")
            self.ok_btn.setEnabled(False)
            return
        drive_root = ""
        folder_name = storage.default_storage_folder_name()
        if cfg_root:
            cfg_drive = os.path.splitdrive(cfg_root)[0] + "\\"
            for idx in range(self.drive_combo.count()):
                if self.drive_combo.itemData(idx).casefold() == cfg_drive.casefold():
                    drive_root = self.drive_combo.itemData(idx)
                    self.drive_combo.setCurrentIndex(idx)
                    break
            folder_name = os.path.basename(cfg_root.rstrip("\\/")) or folder_name
        if not drive_root:
            # 默认选剩余空间最大的非系统盘
            best = None
            for idx, drive in enumerate(self.drives):
                if drive["is_system"]:
                    continue
                if best is None or drive["free"] > best["free"]:
                    best = drive
            if best is not None:
                for idx in range(self.drive_combo.count()):
                    if self.drive_combo.itemData(idx) == best["root"]:
                        self.drive_combo.setCurrentIndex(idx)
                        break
        self.folder_edit.setText(folder_name)
        self.ok_btn.setText("开始收纳" if not self.cfg.get("enabled") else "保存设置")
        self.drive_combo.currentIndexChanged.connect(self._refresh_preview)
        self.folder_edit.textChanged.connect(self._refresh_preview)

    # ---- 当前表单 → 配置 ----
    def current_root(self):
        drive_root = self.drive_combo.currentData() if self.drive_combo.count() else ""
        if not drive_root:
            return ""
        name = self.folder_edit.text().strip() or storage.default_storage_folder_name()
        # 只取文件夹名，去掉用户不小心带进来的路径分隔符
        name = name.replace("/", "").replace("\\", "").strip(" .") or storage.default_storage_folder_name()
        return os.path.join(drive_root, name)

    def _collect(self):
        root = self.current_root()
        kinds = [key for key, chk in self.kind_checks.items() if chk.isChecked()]
        min_mb = int(self.size_spin.value())
        auto = bool(self.auto_check.isChecked())
        probe = {"kinds": kinds, "min_size_mb": min_mb, "root": root, "enabled": True, "auto": auto}
        cands = storage.auto_candidates(self.items, probe)
        return {
            "root": root,
            "auto": auto,
            "min_size_mb": min_mb,
            "kinds": kinds,
            "candidates": cands,
            "migrate": bool(self.migrate_check.isChecked() and cands),
        }

    def _refresh_preview(self, *_args):
        root = self.current_root()
        self.path_label.setText("收纳根目录：%s" % (root or "（未选择）"))
        state = self._collect()
        cands = state["candidates"]
        self.candidates = cands
        self.preview_list.clear()
        for item in cands[:30]:
            self.preview_list.addItem("%s    %s" % (item.name, storage.fmt_size(item.size)))
        if len(cands) > 30:
            self.preview_list.addItem("…… 还有 %d 个" % (len(cands) - 30))
        total = sum(int(it.size or 0) for it in cands)
        if cands:
            self.preview_summary.setText("符合当前条件的有 %d 个文件，共 %s：" % (len(cands), storage.fmt_size(total)))
            self.migrate_check.setVisible(True)
            self.migrate_check.setEnabled(True)
        else:
            self.preview_summary.setText("现在桌面上没有符合当前条件的文件；设置好后，可以把文件直接拖进收纳分区，或勾选上面的自动收纳。")
            self.migrate_check.setVisible(False)

    # ---- 确认 ----
    def accept(self):
        if not self.drives:
            return
        root = self.current_root()
        if not root:
            QMessageBox.warning(self, "收纳到其他盘", "先选一个目标盘。")
            return
        drive_root = os.path.splitdrive(root)[0] + "\\"
        if drive_root.upper() == storage.system_drive():
            answer = QMessageBox.question(
                self, "收进 C 盘？",
                "你选的 C: 是系统盘，文件搬到 C 盘其他位置并不能省 C 盘空间。\n\n确定还要用 C 盘吗？",
                QMessageBox.StandardButton.Yes | QMessageBox.StandardButton.No,
                QMessageBox.StandardButton.No)
            if answer != QMessageBox.StandardButton.Yes:
                return
        if os.path.exists(root) and not os.path.isdir(root):
            QMessageBox.warning(self, "收纳到其他盘", "这个路径已经存在一个同名文件，不是文件夹：\n%s" % root)
            return
        # 只有真的选了「同时搬走」才迁移；只配置不迁移时也保留候选
        state = self._collect()
        need_migrate = bool(self.migrate_check.isChecked() and state["candidates"])
        super().accept()

    def apply(self):
        """把表单写进配置并落盘（accept 之后由 app 调；自检也可以直接调）。"""
        state = self._collect()
        cfg = storage.conf(self.store)
        cfg["root"] = state["root"]
        cfg["enabled"] = True
        cfg["auto"] = bool(state["auto"])
        cfg["min_size_mb"] = int(state["min_size_mb"])
        cfg["kinds"] = list(state["kinds"])
        self.store.save()
        self.migrate_keys = [it.key for it in state["candidates"]] if (state["migrate"] and self.migrate_check.isChecked()) else []
        self.options = {
            "root": state["root"], "auto": state["auto"],
            "min_size_mb": state["min_size_mb"], "kinds": list(state["kinds"]),
            "migrate_keys": list(self.migrate_keys),
            "candidate_count": len(state["candidates"]),
            "candidate_size": sum(int(it.size or 0) for it in state["candidates"]),
        }
        return self.options


# ---------------------------------------------------------------------------
# 卸载前还原流程
# ---------------------------------------------------------------------------

class UninstallRestoreDialog(QDialog):
    """卸载前问一句：搬出去的文件怎么处理。"""

    def __init__(self, pending, total, root, desktop_dir, free_bytes, parent=None):
        super().__init__(parent)
        self.mode = "shortcut"
        self.setWindowTitle("卸载 %s" % appinfo.APP_TITLE)
        self.setModal(True)
        self.setMinimumWidth(560)
        self.setStyleSheet(STORAGE_QSS)
        self.setWindowFlag(Qt.WindowType.WindowStaysOnTopHint, True)

        layout = QVBoxLayout(self)
        layout.setContentsMargins(22, 18, 22, 18)
        layout.setSpacing(10)

        title = QLabel("卸载前，先处理之前收纳到其他盘的文件")
        title.setObjectName("dlgTitle")
        layout.addWidget(title)

        info = QLabel(
            "你之前用「收纳到其他盘」搬走了 %d 个文件，约 %s，现在放在：\n%s\n\n"
            "卸载程序不会删除这些文件；桌面的 C 盘现在还剩 %s。你想怎么处理它们？"
            % (len(pending), storage.fmt_size(total), root, storage.fmt_size(free_bytes)))
        info.setWordWrap(True)
        layout.addWidget(info)

        enough = free_bytes >= int(total) + storage.SPACE_MARGIN
        self.move_radio = QRadioButton("搬回桌面原来的位置（推荐）")
        self.move_radio.setEnabled(enough)
        if enough:
            self.move_radio.setChecked(True)
            note_move = "需要约 %s（含 64 MB 余量），当前空间够。" % storage.fmt_size(int(total) + storage.SPACE_MARGIN)
        else:
            note_move = "当前 C 盘空间不够放回全部文件，所以这一项不可选。"
        move_note = QLabel("　　" + note_move)
        move_note.setObjectName("dlgMuted")
        move_note.setWordWrap(True)
        layout.addWidget(self.move_radio)
        layout.addWidget(move_note)

        self.shortcut_radio = QRadioButton("只留快捷方式：文件留在收纳目录，桌面放对应的快捷方式（不占 C 盘空间）")
        self.shortcut_radio.setChecked(not enough)
        layout.addWidget(self.shortcut_radio)

        self.none_radio = QRadioButton("什么都不动：文件留在收纳目录，桌面不放快捷方式")
        layout.addWidget(self.none_radio)

        tip = QLabel("不管选哪个，都会在桌面留一份「%s」，写清楚文件在哪、以后怎么找。" % storage.NOTE_FILENAME)
        tip.setObjectName("dlgMuted")
        tip.setWordWrap(True)
        layout.addWidget(tip)

        footer = QHBoxLayout()
        footer.addStretch(1)
        ok_btn = QPushButton("继续卸载")
        ok_btn.setObjectName("dlgPrimary")
        ok_btn.clicked.connect(self._on_ok)
        footer.addWidget(ok_btn)
        layout.addLayout(footer)

    def _on_ok(self):
        if self.move_radio.isChecked():
            self.mode = "move"
        elif self.shortcut_radio.isChecked():
            self.mode = "shortcut"
        else:
            self.mode = "none"
        self.accept()


def normalize_uninstall_mode(mode):
    return mode if mode in ("move", "shortcut", "none") else None


def upgrade_flag_path():
    """安装器覆盖升级时留下的标记文件（见 tools/installer/*.iss [Code]）。"""
    return os.path.join(tempfile.gettempdir(), "WildCodeDesktopOrganizer.upgrade.flag")


def parent_cmdline():
    """读父进程命令行（ctypes，不拉起额外进程）。失败返回空串。"""
    if os.name != "nt":
        return ""
    try:
        kernel32 = ctypes.WinDLL("kernel32", use_last_error=True)
        ntdll = ctypes.WinDLL("ntdll")
        kernel32.GetCurrentProcess.restype = wt.HANDLE
        kernel32.OpenProcess.restype = wt.HANDLE
        kernel32.OpenProcess.argtypes = [wt.DWORD, wt.BOOL, wt.DWORD]
        kernel32.CloseHandle.argtypes = [wt.HANDLE]
        ntdll.NtQueryInformationProcess.argtypes = [
            wt.HANDLE, wt.ULONG, ctypes.c_void_p, wt.ULONG, ctypes.POINTER(wt.ULONG)]
        ntdll.NtQueryInformationProcess.restype = ctypes.c_long

        class PROCESS_BASIC_INFORMATION(ctypes.Structure):
            _fields_ = [
                ("Reserved1", ctypes.c_void_p),
                ("PebBaseAddress", ctypes.c_void_p),
                ("Reserved2", ctypes.c_void_p * 2),
                ("UniqueProcessId", ctypes.c_void_p),
                ("InheritedFromUniqueProcessId", ctypes.c_void_p),
            ]

        pbi = PROCESS_BASIC_INFORMATION()
        ret_len = wt.ULONG()
        status = ntdll.NtQueryInformationProcess(
            kernel32.GetCurrentProcess(), 0, ctypes.byref(pbi),
            ctypes.sizeof(pbi), ctypes.byref(ret_len))
        if status != 0 or not pbi.InheritedFromUniqueProcessId:
            return ""
        ppid = int(pbi.InheritedFromUniqueProcessId)
        PROCESS_QUERY_LIMITED_INFORMATION = 0x1000
        h = kernel32.OpenProcess(PROCESS_QUERY_LIMITED_INFORMATION, False, ppid)
        if not h:
            return ""
        try:
            size = wt.ULONG(0)
            buf = ctypes.create_string_buffer(4096)
            ret_len = wt.ULONG()
            status = ntdll.NtQueryInformationProcess(
                h, 60, buf, ctypes.sizeof(buf), ctypes.byref(ret_len))
            if status != 0:
                return ""
            length = ctypes.c_ushort.from_address(ctypes.addressof(buf)).value
            ptr = ctypes.c_size_t.from_address(ctypes.addressof(buf) + 8).value
            if not length or not ptr:
                return ""
            return ctypes.wstring_at(ptr, length // 2)
        finally:
            kernel32.CloseHandle(h)
    except Exception:  # noqa: BLE001
        return ""


def uninstall_was_silent():
    """父进程是带 /SILENT 或 /VERYSILENT 的卸载器（自动更新/静默卸载）。"""
    cmd = parent_cmdline().lower()
    return ("/silent" in cmd) or ("/verysilent" in cmd)


def run_uninstall_restore(silent=False, desktop_dir=None, root_override=None, mode=None,
                          free_override=None, interactive=None, parent=None):
    """卸载前还原主流程（CLI --uninstall-restore 和自检共用）。

    返回 dict：mode / summary / note_path / root / pending / total / missing。
    """
    # 覆盖升级 / 自动更新时，新安装器留了标记：旧卸载器只清程序文件，不搬回、不写说明
    if os.path.isfile(upgrade_flag_path()):
        log.info("uninstall restore skipped: upgrade flag present")
        return {"mode": "skipped", "summary": {}, "note_path": None, "root": "",
                "pending": [], "total": 0, "missing": [], "skipped": True}
    if not silent and uninstall_was_silent():
        silent = True
    desktop_dir = desktop_dir or os.environ.get("WC_ORGANIZER_TEST_DESKTOP") or items_mod.user_desktop_dir()

    # 先把系统桌面图标露出来（万一上次被强杀没恢复）
    try:
        win32desk.DesktopIconGate().restore()
    except Exception:  # noqa: BLE001
        pass

    root = (root_override or "").strip() if root_override is not None else ""
    if root_override is None:
        try:
            from .store import Store
            root = (storage.conf(Store()).get("root") or "").strip()
        except Exception:  # noqa: BLE001
            root = ""

    pending, missing, total = ([], [], 0)
    if root and os.path.isdir(root):
        pending, missing, total = storage.plan_restore(root)

    chosen = normalize_uninstall_mode(mode)
    if pending:
        free = int(free_override) if free_override is not None else storage._disk_free(desktop_dir)
        if chosen is None:
            use_dialog = (not silent) if interactive is None else bool(interactive)
            if use_dialog:
                try:
                    dlg = UninstallRestoreDialog(pending, total, root, desktop_dir, free, parent=parent)
                    if dlg.exec() != QDialog.DialogCode.Accepted:
                        chosen = None
                    else:
                        chosen = dlg.mode
                except Exception:  # noqa: BLE001
                    log.exception("uninstall restore dialog failed")
                    chosen = None
            if chosen is None:
                chosen = storage.choose_silent_mode(total, desktop_dir, free_override=free)
    else:
        chosen = chosen or "none"

    summary = storage.execute_restore(
        root, desktop_dir, chosen or "none", pending,
        free_override=free_override,
    ) if (pending or chosen == "none") else {
        "mode": chosen or "none", "total": len(pending), "restored": 0, "shortcut": 0,
        "kept": 0, "failed": 0, "missing": 0, "restored_items": [], "shortcut_items": [],
        "kept_items": [], "failed_items": [], "lnks": [], "errors": [],
    }

    # 已经不在收纳目录里的记录也标一下，别再被当成待还原
    if missing and root:
        journal = storage.load_journal(root)
        changed = False
        for entry in journal.get("entries", []):
            if entry.get("state", "moved") == "moved":
                dst = entry.get("dst") or ""
                if not dst or not os.path.exists(dst):
                    entry["state"] = "missing"
                    changed = True
        if changed:
            try:
                storage.save_journal(root, journal)
            except OSError:
                pass

    note_text = storage.build_uninstall_note(
        root=root, mode=summary.get("mode", "none"), summary=summary,
        pending_count=len(pending) + len(missing), pending_total=total,
        missing_count=len(missing),
    )
    note_path = storage.write_uninstall_note(desktop_dir, note_text)
    if not note_path:
        log.warning("卸载说明写不进桌面：%s", desktop_dir)
    log.info(
        "uninstall restore done: mode=%s pending=%d restored=%d shortcut=%d kept=%d failed=%d note=%s",
        summary.get("mode"), len(pending), summary.get("restored", 0),
        summary.get("shortcut", 0), summary.get("kept", 0), summary.get("failed", 0), note_path,
    )
    return {
        "mode": summary.get("mode", "none"),
        "summary": summary,
        "note_path": note_path,
        "root": root,
        "pending": len(pending),
        "total": total,
        "missing": len(missing),
    }