# -*- coding: utf-8 -*-
"""桌面整理控制器：托盘、皮肤、一键整理、右键菜单、桌面项变化监听。"""

from __future__ import annotations

import json
import logging
import os
import sys
import time

from PySide6.QtCore import QObject, QPoint, QRect, QSize, Qt, QTimer
from PySide6.QtGui import QAction, QActionGroup, QColor, QIcon, QImage, QLinearGradient, QPainter, QPainterPath, QPen, QPixmap
from PySide6.QtWidgets import QMenu, QMessageBox, QProgressDialog, QSystemTrayIcon

from . import appinfo
from . import items as items_mod
from . import store as store_mod
from . import theme as theme_mod
from . import updater
from . import update_ui
from . import win32desk
from .widgets import MENU_QSS, OverlayWindow, styled_menu

log = logging.getLogger("wc_organizer")

APP_TITLE = appinfo.APP_TITLE


def _asset_path(*parts):
    """开发态取仓库根，PyInstaller 冻结后取解包目录（assets 已通过 --add-data 打进包）。"""
    base = getattr(sys, "_MEIPASS", None)
    if not base:
        base = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
    return os.path.join(base, *parts)


def make_tray_icon():
    """托盘 / 窗口共用图标：优先读随包的 assets/app.ico（黑金代码框 + 白色四格）。"""
    icon = QIcon(_asset_path("assets", "app.ico"))
    if not icon.isNull():
        return icon

    # 兜底：app.ico 丢了也不画回旧蓝紫图标，临时画一个深墨底 + 金边 + 四白格
    pm = QPixmap(64, 64)
    pm.fill(Qt.GlobalColor.transparent)
    p = QPainter(pm)
    p.setRenderHint(QPainter.RenderHint.Antialiasing, True)
    path = QPainterPath()
    path.addRoundedRect(4, 4, 56, 56, 14, 14)
    grad = QLinearGradient(2, 2, 62, 62)
    grad.setColorAt(0.0, QColor("#272C39"))
    grad.setColorAt(1.0, QColor("#0E1118"))
    p.fillPath(path, grad)
    p.setPen(QPen(QColor("#E5B654"), 1.4))
    p.drawPath(path)
    p.setPen(Qt.PenStyle.NoPen)
    p.setBrush(QColor(255, 255, 255, 242))
    for cx, cy in ((18, 18), (34, 18), (18, 34), (34, 34)):
        cell = QPainterPath()
        cell.addRoundedRect(cx, cy, 12, 12, 3, 3)
        p.fillPath(cell, QColor(255, 255, 255, 242))
    p.end()
    return QIcon(pm)


class OrganizerApp(QObject):
    def __init__(self, qapp, store=None):
        super().__init__()
        self.qapp = qapp
        self.store = store or store_mod.Store()
        self.icons = items_mod.IconProvider()
        self.items = []
        self.snapshot = ()
        self.overlay = None
        self.tray = None
        self._tray_menu = None
        self.icon_gate = win32desk.DesktopIconGate()
        self._poll = QTimer(self)
        self._poll.timeout.connect(self._on_poll)
        self._poll.start(1500)
        self._update_tick = None
        self._check_thread = None
        self._download_thread = None
        self._progress = None
        self._updating = False
        self.qapp.aboutToQuit.connect(self._on_about_to_quit)

    # ------------------------------------------------------------------ 启动
    def start(self):
        self.qapp.setQuitOnLastWindowClosed(False)
        self.qapp.setWindowIcon(make_tray_icon())
        self.qapp.setApplicationDisplayName(APP_TITLE)
        log.info("%s v%s 启动（frozen=%s）", APP_TITLE, appinfo.version_text(), updater.is_frozen())

        self.items, self.snapshot = items_mod.scan_desktop(self.store.show_system)
        work = self.work_rect()
        if self.store.first_run:
            # 此刻分区还没建出来，直接按类型映射到将要创建的默认分区 id
            counts = {}
            for item in self.items:
                zid = store_mod.CATEGORY_TO_ZONE.get(item.kind, "sys:other")
                counts[zid] = counts.get(zid, 0) + 1
            heights = {
                zid: min(store_mod.recommended_height(counts.get(zid, 0)), max(220, work.height() - 32))
                for zid, _name, _kind in store_mod.CATEGORY_ZONES
            }
            self.store.ensure_defaults(work, heights)
            self.store.save()
            log.info("first run: created %d zones for %d items", len(self.store.zones), len(self.items))
        else:
            self.store.ensure_defaults(work, {})

        screen = self.qapp.primaryScreen()
        self.overlay = OverlayWindow(self, screen)
        self.overlay.rebuild_panels()
        self.overlay.set_items(self.items)

        self._build_tray()

        if self.store.active:
            self.set_active(True, persist=False)
        else:
            self._sync_tray_menu()

        self._dev_hooks()

        # 自动检查更新：启动后 5 秒查一次，之后每 30 分钟醒一次按间隔决定要不要真查
        self._update_tick = QTimer(self)
        self._update_tick.timeout.connect(self._auto_check_update)
        self._update_tick.start(updater.TICK_SECONDS * 1000)
        QTimer.singleShot(5000, self._auto_check_update)

    def work_rect(self):
        return self.qapp.primaryScreen().availableGeometry()

    # ------------------------------------------------------------------ 托盘
    def _build_tray(self):
        if not QSystemTrayIcon.isSystemTrayAvailable():
            log.warning("system tray is not available")
            return
        tray = QSystemTrayIcon(make_tray_icon(), self)
        tray.setToolTip("%s v%s" % (APP_TITLE, appinfo.version_text()))
        tray.activated.connect(self._on_tray_activated)
        tray.show()
        self.tray = tray
        self._sync_tray_menu()

    def _sync_tray_menu(self):
        if self.tray is None:
            return
        menu = QMenu()
        menu.setStyleSheet(MENU_QSS)

        act_active = QAction("开启桌面整理（隐藏系统桌面图标）", menu)
        act_active.setCheckable(True)
        act_active.setChecked(self.store.active)
        act_active.triggered.connect(lambda checked: self.set_active(checked))
        menu.addAction(act_active)

        menu.addSeparator()
        act_new = QAction("新建分区", menu)
        act_new.triggered.connect(lambda: self.new_zone())
        menu.addAction(act_new)
        act_org = QAction("一键整理桌面", menu)
        act_org.triggered.connect(self.organize_all)
        menu.addAction(act_org)

        theme_menu = menu.addMenu("皮肤（全部免费）")
        theme_menu.setStyleSheet(MENU_QSS)
        self._fill_theme_menu(theme_menu)

        menu.addSeparator()
        act_check = QAction("检查更新（当前 v%s）" % appinfo.version_text(), menu)
        act_check.triggered.connect(lambda: self.check_updates(manual=True))
        menu.addAction(act_check)
        act_auto_upd = QAction("自动检查更新（启动后 / 每天一次）", menu)
        act_auto_upd.setCheckable(True)
        act_auto_upd.setChecked(bool(updater.state(self.store).get("auto", True)))
        act_auto_upd.triggered.connect(self._toggle_auto_update)
        menu.addAction(act_auto_upd)

        menu.addSeparator()
        act_auto = QAction("开机自动启动", menu)
        act_auto.setCheckable(True)
        act_auto.setChecked(win32desk.is_autostart_enabled())
        act_auto.triggered.connect(self._toggle_autostart)
        menu.addAction(act_auto)

        menu.addSeparator()
        act_quit = QAction("退出桌面整理", menu)
        act_quit.triggered.connect(self.quit)
        menu.addAction(act_quit)

        self._tray_menu = menu
        self.tray.setContextMenu(menu)

    def _on_tray_activated(self, reason):
        if reason in (QSystemTrayIcon.ActivationReason.Trigger, QSystemTrayIcon.ActivationReason.DoubleClick):
            self.set_active(not self.store.active)

    def _fill_theme_menu(self, menu):
        group = QActionGroup(menu)
        group.setExclusive(True)
        for theme in theme_mod.THEMES:
            act = QAction("%s  ·  %s" % (theme["name"], theme["desc"]), menu)
            act.setCheckable(True)
            act.setChecked(theme["id"] == self.store.theme_id)
            act.triggered.connect(lambda _checked=False, tid=theme["id"]: self.set_theme(tid))
            group.addAction(act)
            menu.addAction(act)

    def _toggle_autostart(self, checked):
        if win32desk.set_autostart(checked):
            self.notify("已开启开机自启" if checked else "已关闭开机自启")
        else:
            self.notify("设置开机自启失败")
        self._sync_tray_menu()

    # ------------------------------------------------------------------ 更新
    def _dev_mode(self):
        """开发自检/自动化环境里不自动联网查更新。"""
        keys = ("WC_ORGANIZER_DIAG", "WC_ORGANIZER_SHOT", "WC_ORGANIZER_EXIT", "WC_ORGANIZER_NO_UPDATE")
        return any(os.environ.get(key) for key in keys)

    def _toggle_auto_update(self, checked):
        updater.save_state(self.store, auto=bool(checked))
        self._sync_tray_menu()
        self.notify("已开启自动检查更新" if checked else "已关闭自动检查更新")

    def _auto_check_update(self):
        if self._dev_mode() or self._updating or self._check_thread is not None:
            return
        allowed, _why = updater.should_auto_check(self.store)
        if not allowed:
            return
        self._start_check(manual=False)

    def check_updates(self, manual=True):
        if self._updating:
            return
        if self._check_thread is not None:
            if manual:
                self.notify("正在检查更新，稍等…")
            return
        self._start_check(manual=manual)

    def _start_check(self, manual):
        thread = update_ui.UpdateCheckThread(updater.repo_name(self.store), self)
        thread.result.connect(lambda info, m=manual: self._on_checked(info, m))
        thread.finished.connect(thread.deleteLater)
        self._check_thread = thread
        thread.start()

    def _on_checked(self, info, manual):
        self._check_thread = None
        updater.mark_checked(self.store)
        if not info.get("ok"):
            log.info("update check failed: %s", info.get("error"))
            if manual:
                QMessageBox.warning(None, "检查更新", "检查更新失败：\n%s" % (info.get("error") or "未知错误"))
            return
        if not info.get("has_update"):
            if manual:
                QMessageBox.information(None, "检查更新",
                                        "当前已是最新版本（v%s）。" % appinfo.version_text())
            return
        if not manual and not updater.needs_attention(self.store, info):
            return
        self._prompt_update(info, manual)

    def _prompt_update(self, info, manual):
        dialog = update_ui.UpdateDialog(info, manual=manual, parent=None)
        dialog.exec()
        if dialog.choice == "skip":
            updater.skip_version(self.store, info.get("version"))
            self.notify("已跳过 v%s，自动检查不再提示" % info.get("version"))
        elif dialog.choice == "update":
            self._start_download(info)

    def _start_download(self, info):
        if self._updating:
            return
        asset = info.get("target")
        if not asset:
            QMessageBox.warning(None, "更新", "这个版本没有找到可用的升级包。")
            return
        self._updating = True
        thread = update_ui.UpdateDownloadThread(asset, updater.download_dir(), self)
        thread.progress.connect(lambda done, total: self._on_download_progress(asset, done, total))
        thread.done.connect(lambda ok, path, error: self._on_downloaded(ok, path, error, info))
        thread.finished.connect(thread.deleteLater)
        self._download_thread = thread

        box = QProgressDialog("正在连接下载…", "取消", 0, int(asset.get("size") or 0), None)
        box.setWindowTitle("下载更新 v%s" % info.get("version"))
        box.setWindowModality(Qt.WindowModality.WindowModal)
        box.setMinimumDuration(0)
        box.setMinimumWidth(460)
        box.setAutoClose(False)
        box.setAutoReset(False)
        box.setValue(0)
        box.canceled.connect(thread.cancel)
        self._progress = box
        thread.start()
        box.show()

    def _on_download_progress(self, asset, done, total):
        box = self._progress
        if box is None:
            return
        total = int(total or asset.get("size") or 0) or done
        if box.maximum() != total:
            box.setMaximum(total)
        box.setValue(min(done, total))
        box.setLabelText("正在下载 %s\n%.1f / %.1f MB（%d%%）" % (
            asset.get("name") or "", done / 1048576.0, total / 1048576.0,
            int(done * 100 / max(1, total))))

    def _on_downloaded(self, ok, path, error, info):
        if self._progress is not None:
            self._progress.close()
            self._progress = None
        self._download_thread = None
        self._updating = False
        if not ok:
            log.info("update download failed: %s", error)
            if error == "已取消下载":
                self.notify("已取消下载更新")
            else:
                QMessageBox.warning(None, "下载更新", "下载失败：\n%s" % error)
            return
        log.info("update downloaded: %s", path)
        if not updater.is_frozen():
            target = updater.open_release_page(info.get("html_url"))
            QMessageBox.information(
                None, "更新已下载",
                "当前是源码运行，不会自动覆盖安装。\n\n安装包已下载到：\n%s\n\n已为你打开发布页：\n%s" % (path, target))
            return
        version = info.get("version") or ""
        if updater.installed_by_setup():
            # 先恢复桌面图标、退出本进程，再调起安装包；静默装完由安装包重新拉起新版
            self.quit()
            started, message = updater.install(path)
            if not started:
                QMessageBox.warning(None, "更新失败", message)
            else:
                log.info("update installer started: %s", path)
        else:
            self.quit()
            started, message = updater.apply_portable(path, sys.executable)
            if not started:
                QMessageBox.warning(None, "更新失败", message)
            else:
                log.info("portable self-replace started for v%s", version)

    # ------------------------------------------------------------------ 开关
    def set_active(self, on, persist=True):
        self.store.active = bool(on)
        if persist:
            self.store.save()
        if self.overlay is not None:
            if on:
                self.overlay.show()
                win32desk.pin_desktop_window(int(self.overlay.winId()))
                self.icon_gate.hide()
                self.overlay.refresh_panels()
            else:
                self.overlay.hide()
                self.icon_gate.restore()
        if persist:
            self._sync_tray_menu()

    def _on_about_to_quit(self):
        try:
            self.icon_gate.restore()
        except Exception:  # noqa: BLE001
            pass

    def quit(self):
        self.store.save()
        self.icon_gate.restore()
        if self.tray is not None:
            self.tray.hide()
        self.qapp.quit()

    # ------------------------------------------------------------------ 定时巡检
    def _on_poll(self):
        if self.store.active and self.overlay is not None and self.overlay.isVisible():
            self.icon_gate.keep_hidden()
            win32desk.ensure_above_desktop(int(self.overlay.winId()))
        self.rescan()

    def rescan(self, force=False):
        try:
            items, snap = items_mod.scan_desktop(self.store.show_system)
        except Exception:  # noqa: BLE001
            log.exception("scan desktop failed")
            return False
        if not force and snap == self.snapshot:
            return False
        self.items, self.snapshot = items, snap
        keys = {it.key for it in items}
        if self.store.prune_assignments(keys):
            self.store.save()
        if self.overlay is not None:
            self.overlay.set_items(items)
        return True

    # ------------------------------------------------------------------ 桌面项操作
    def _find_item(self, key):
        for item in self.items:
            if item.key == key:
                return item
        return None

    def open_item(self, item):
        if not items_mod.open_item(item):
            self.notify("打不开「%s」" % item.name)

    def reveal_item(self, item):
        items_mod.reveal_item(item)

    def copy_text(self, text):
        self.qapp.clipboard().setText(text)

    def assign_item(self, key, zid):
        item = self._find_item(key)
        zone = self.store.zone(zid)
        if item is None or zone is None:
            return
        if zone.get("locked"):
            self.notify("分区「%s」已锁定，先解锁再放" % zone["name"])
            return
        self.store.assign(key, zid, item.kind)
        self.store.save()
        self.overlay.refresh_panels()

    def assign_paths(self, paths, zid):
        zone = self.store.zone(zid)
        if zone is None:
            return
        if zone.get("locked"):
            self.notify("分区「%s」已锁定，先解锁再放" % zone["name"])
            return
        count = 0
        for path in paths:
            key = os.path.normcase(os.path.abspath(path))
            item = self._find_item(key)
            if item is not None and not item.virtual:
                self.store.assign(key, zid, item.kind)
                count += 1
        if count:
            self.store.save()
            self.overlay.refresh_panels()
            self.notify("已把 %d 个桌面项放进「%s」" % (count, zone["name"]))
        elif paths:
            self.notify("只收桌面上的项目；其他位置的文件不会搬动")

    def reset_item(self, key):
        self.store.reset_assign(key)
        self.store.save()
        self.overlay.refresh_panels()

    def refresh_icon(self, key):
        self.icons.invalidate(key)
        self.overlay.refresh_panels()
        for panel in self.overlay.panels.values():
            panel.icon_view.update()

    # ------------------------------------------------------------------ 分区操作
    def new_zone(self, x=None, y=None):
        existing = sum(1 for z in self.store.zones if z["name"].startswith("新分区"))
        name = "新分区 %d" % (existing + 1)
        zone = self.store.new_zone(name, x, y, h=260)
        self.store.save()
        if self.overlay is not None:
            self.overlay.rebuild_panels()
        panel = self.overlay.panels.get(zone["id"]) if self.overlay else None
        if panel is not None:
            panel.start_rename()
        return zone

    def delete_zone(self, zid):
        zone = self.store.zone(zid)
        if zone is None:
            return
        if len(self.store.zones) <= 1:
            self.notify("至少要保留一个分区")
            return
        if not self._confirm("删除分区",
                             "删除分区「%s」？\n\n里面的图标不会丢：单独指定过这个分区的图标会回到按类型归类的分区。" % zone["name"]):
            return
        self.store.delete_zone(zid)
        self.store.save()
        self.overlay.rebuild_panels()

    def set_zone_sort(self, zid, sort_key=None, desc=None):
        zone = self.store.zone(zid)
        if zone is None:
            return
        if sort_key is not None and sort_key in ("name", "type", "mtime", "size"):
            zone["sort"] = sort_key
        if desc is not None:
            zone["desc"] = bool(desc)
        self.store.save()
        self.overlay.refresh_panels()

    def set_zone_view(self, zid, view):
        zone = self.store.zone(zid)
        if zone is None or view not in ("grid", "list"):
            return
        zone["view"] = view
        self.store.save()
        self.overlay.refresh_panels()

    def set_theme(self, theme_id):
        if theme_id not in theme_mod.THEME_BY_ID:
            return
        self.store.theme_id = theme_id
        self.store.save()
        if self.overlay is not None:
            self.overlay.refresh_theme()
        self._sync_tray_menu()

    def organize_all(self):
        """一键整理：清掉手动指派，全部按类型归类，并把分区重新平铺。"""
        self.store.assignments.clear()
        self.rescan(force=True)
        work = self.work_rect()
        grouped = {}
        for item in self.items:
            zid = self.store.zone_for(item.key, item.kind)
            grouped[zid] = grouped.get(zid, 0) + 1
        heights = {}
        max_h = max(220, work.height() - 32)
        for zone in self.store.zones:
            count = grouped.get(zone["id"], 0)
            heights[zone["id"]] = min(store_mod.recommended_height(count), max_h)
        self.store.layout_zones(work, heights)
        self.store.save()
        self.overlay.rebuild_panels()
        self.notify("已整理 %d 个桌面项到 %d 个分区" % (len(self.items), len(self.store.zones)))

    # ------------------------------------------------------------------ 菜单
    def show_desktop_menu(self, global_pos):
        menu = styled_menu(None)
        act_new = QAction("新建分区", menu)
        act_new.triggered.connect(lambda: self.new_zone())
        menu.addAction(act_new)
        act_org = QAction("一键整理桌面", menu)
        act_org.triggered.connect(self.organize_all)
        menu.addAction(act_org)
        menu.addSeparator()

        theme_menu = menu.addMenu("皮肤（全部免费）")
        theme_menu.setStyleSheet(MENU_QSS)
        self._fill_theme_menu(theme_menu)

        menu.addSeparator()
        act_native = QAction("显示系统桌面图标（退出整理）", menu)
        act_native.triggered.connect(lambda: self.set_active(False))
        menu.addAction(act_native)
        act_refresh = QAction("刷新桌面", menu)
        act_refresh.triggered.connect(lambda: self.rescan(force=True))
        menu.addAction(act_refresh)

        menu.addSeparator()
        act_quit = QAction("退出桌面整理", menu)
        act_quit.triggered.connect(self.quit)
        menu.addAction(act_quit)
        menu.exec(global_pos)

    # ------------------------------------------------------------------ 杂项
    def notify(self, text, title=APP_TITLE):
        log.info("notify: %s", text)
        if self.tray is not None and self.tray.isVisible():
            self.tray.showMessage(title, text, QSystemTrayIcon.MessageIcon.Information, 2600)

    def _confirm(self, title, text):
        box = QMessageBox()
        box.setWindowTitle(title)
        box.setText(text)
        box.setIcon(QMessageBox.Icon.Question)
        box.setStandardButtons(QMessageBox.StandardButton.Yes | QMessageBox.StandardButton.No)
        box.setDefaultButton(QMessageBox.StandardButton.No)
        box.setWindowFlags(box.windowFlags() | Qt.WindowType.WindowStaysOnTopHint)
        return box.exec() == QMessageBox.StandardButton.Yes

    # ------------------------------------------------------------------ 开发自检
    def _dev_hooks(self):
        """开发自检用环境变量：WC_ORGANIZER_DIAG / WC_ORGANIZER_SHOT / WC_ORGANIZER_EXIT。

        正常双击运行不会设置这些变量，不影响使用。
        """
        diag_path = os.environ.get("WC_ORGANIZER_DIAG")
        shot_path = os.environ.get("WC_ORGANIZER_SHOT")
        want_exit = os.environ.get("WC_ORGANIZER_EXIT")
        if not (diag_path or shot_path or want_exit):
            return

        def _dump_diag():
            report = {
                "version": appinfo.version_text(),
                "theme": self.store.theme_id,
                "active": self.store.active,
                "items": len(self.items),
                "update": updater.state(self.store),
                "zones": [],
            }
            for zone in self.store.zones:
                panel = self.overlay.panels.get(zone["id"])
                report["zones"].append({
                    "id": zone["id"], "name": zone["name"],
                    "x": zone["x"], "y": zone["y"], "w": zone["w"], "h": zone["h"],
                    "shown": len(panel.shown) if panel else 0,
                    "total": len(panel.items) if panel else 0,
                    "panel_geo": [panel.x(), panel.y(), panel.width(), panel.height()] if panel else None,
                })
            if diag_path:
                with open(diag_path, "w", encoding="utf-8") as handle:
                    json.dump(report, handle, ensure_ascii=False, indent=1)

        def _take_shot():
            if not shot_path:
                return
            try:
                overlay_pm = self.overlay.grab()
                w = self.overlay.width()
                h = self.overlay.height()
                canvas = self._wallpaper_canvas(w, h)
                painter = QPainter(canvas)
                painter.setRenderHint(QPainter.RenderHint.SmoothPixmapTransform, True)
                painter.drawPixmap(0, 0, overlay_pm)
                painter.end()
                canvas.save(shot_path, "PNG")
                log.info("shot saved: %s", shot_path)
            except Exception:  # noqa: BLE001
                log.exception("shot failed")

        def _run():
            _dump_diag()
            _take_shot()
            if want_exit:
                self.quit()

        QTimer.singleShot(1600, _run)

    def _wallpaper_canvas(self, w, h):
        """取当前壁纸铺满画布，作为预览截图的背景（不是真的截屏）。"""
        candidates = []
        try:
            import winreg
            with winreg.OpenKey(winreg.HKEY_CURRENT_USER, r"Control Panel\Desktop") as key:
                value, _kind = winreg.QueryValueEx(key, "WallPaper")
                if value:
                    candidates.append(os.path.expandvars(value))
        except OSError:
            pass
        themes_dir = os.path.join(os.environ.get("APPDATA", ""), "Microsoft", "Windows", "Themes")
        candidates.append(os.path.join(themes_dir, "TranscodedWallpaper"))
        cached = os.path.join(themes_dir, "CachedFiles")
        if os.path.isdir(cached):
            for name in sorted(os.listdir(cached)):
                if name.lower().endswith((".jpg", ".jpeg", ".png", ".bmp")):
                    candidates.append(os.path.join(cached, name))
        canvas = QImage(w, h, QImage.Format.Format_ARGB32_Premultiplied)
        canvas.fill(QColor("#1a2233"))
        for path in candidates:
            if not path or not os.path.isfile(path):
                continue
            img = QImage(path)  # 先按扩展名读
            if img.isNull():
                try:
                    with open(path, "rb") as handle:
                        img = QImage.fromData(handle.read())  # 无扩展名的 TranscodedWallpaper 走内容识别
                except OSError:
                    img = QImage()
            if img.isNull():
                continue
            img = img.scaled(w, h, Qt.AspectRatioMode.KeepAspectRatioByExpanding,
                             Qt.TransformationMode.SmoothTransformation)
            painter = QPainter(canvas)
            x = (w - img.width()) // 2
            y = (h - img.height()) // 2
            painter.drawImage(x, y, img)
            painter.end()
            break
        return canvas