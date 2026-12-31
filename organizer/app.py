# -*- coding: utf-8 -*-
"""桌面整理控制器：托盘、皮肤、一键整理、右键菜单、桌面项变化监听。"""

from __future__ import annotations

import filecmp
import json
import logging
import os
import shutil
import sys
import time

from PySide6.QtCore import QObject, QPoint, QRect, QSize, Qt, QTimer
from PySide6.QtGui import QAction, QActionGroup, QColor, QIcon, QImage, QLinearGradient, QPainter, QPainterPath, QPen, QPixmap
from PySide6.QtWidgets import QDialog, QFileDialog, QMenu, QMessageBox, QProgressDialog, QSystemTrayIcon

from . import appinfo
from . import items as items_mod
from . import nativepark
from . import storage
from . import storage_ui
from . import store as store_mod
from . import theme as theme_mod
from . import updater
from . import update_ui
from . import watchdog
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
        # 任何入口（包括自测脚本直接实例化）都必须先拿到单实例锁，避免两个进程同时画桌面
        from . import singleton
        singleton.ensure_acquired()
        self.qapp = qapp
        self.store = store or store_mod.Store()
        self.icons = items_mod.IconProvider()
        self.items = []
        self.snapshot = ()
        self.folder_items = {}
        self.folder_missing = {}
        self._folder_snap = ()
        self._auto_pending = {}
        self._auto_backoff = {}
        self._sync_warned = False
        self._auto_moving = False
        self.overlay = None
        self.tray = None
        self._tray_menu = None
        self.icon_gate = win32desk.DesktopIconGate()
        self._watchdog = None
        self._paste_hook = None
        self._poll = QTimer(self)
        self._poll.timeout.connect(self._on_poll)
        self._poll.start(1500)
        self._update_tick = None
        self._check_thread = None
        self._download_thread = None
        self._progress = None
        self._updating = False
        self.main_window = None
        self._native_enabled = not bool(os.environ.get("WC_ORGANIZER_DISABLE_NATIVE"))
        self._native_sig = None
        self._native_relocated = {}
        self._native_retry = False
        self._native_syncing = False
        self._native_timer = QTimer(self)
        self._native_timer.setSingleShot(True)
        self._native_timer.timeout.connect(lambda: self._sync_native_desktop(force=True))
        self.qapp.aboutToQuit.connect(self._on_about_to_quit)

    # ------------------------------------------------------------------ 启动
    def start(self):
        self.qapp.setQuitOnLastWindowClosed(False)
        self.qapp.setWindowIcon(make_tray_icon())
        self.qapp.setApplicationDisplayName(APP_TITLE)
        was_first_run = bool(self.store.first_run)
        log.info("%s v%s 启动（frozen=%s）", APP_TITLE, appinfo.version_text(), updater.is_frozen())
        # 独立守护进程：强杀 / 崩溃时由它清掉裁剪区域并把停放图标放回原位
        self._watchdog = watchdog.start()
        if self._native_enabled:
            try:
                nativepark.restore_state()
            except Exception:  # noqa: BLE001
                log.exception("restore leftover native park state failed")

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

        if not self.store.native_mapping:
            self._migrate_native_mapping()
        self._scan_folders()
        screen = self.qapp.primaryScreen()
        self.overlay = OverlayWindow(self, screen)
        self.overlay.rebuild_panels()
        self.overlay.set_items(self.items, self.folder_items, self.folder_missing)

        self._build_tray()
        # 第二个实例启动时通过本地 IPC 唤起这里的主窗口
        try:
            from . import singleton
            self._ipc_server = singleton.start_ipc(on_show=lambda: self.open_window())
        except Exception:  # noqa: BLE001
            self._ipc_server = None

        if self.store.active:
            self.set_active(True, persist=False)
        else:
            self._sync_tray_menu()

        self._dev_hooks()
        # 原生桌面模式下系统桌面图标列表保持显示，Ctrl+V / 框选 / 右键都交还给资源管理器，
        # 不再安装全局粘贴钩子去抢桌面按键。
        self._paste_hook = None
        # 首次运行把主窗口打开一次，让新用户看见功能、皮肤、官网和设置；之后从托盘随时打开
        dev_env = any(os.environ.get(k) for k in ("WC_ORGANIZER_DIAG", "WC_ORGANIZER_SHOT", "WC_ORGANIZER_EXIT", "WC_ORGANIZER_WIN_SHOT"))
        if was_first_run and not dev_env:
            QTimer.singleShot(900, lambda: self.open_window("overview"))

        # 自动检查更新：启动后 5 秒查一次，之后每 30 分钟醒一次按间隔决定要不要真查
        self._update_tick = QTimer(self)
        self._update_tick.timeout.connect(self._auto_check_update)
        self._update_tick.start(updater.TICK_SECONDS * 1000)
        QTimer.singleShot(5000, self._auto_check_update)

    def work_rect(self):
        return self.qapp.primaryScreen().availableGeometry()

    # ------------------------------------------------------------------ 原生桌面映射
    def _migrate_native_mapping(self):
        """旧版是按类型隐式归类的；升级到原生桌面映射后，把当前已经分好组的项写进映射表，
        没分组（显式放回桌面）的保持原样。只执行一次。"""
        before = len(self.store.zones)
        for item in self.items:
            existing = self.store.assignments.get(item.key)
            if existing == store_mod.DESKTOP_ZONE:
                continue
            if existing and self.store.zone(existing) is not None:
                continue
            if item.kind in store_mod.SMART_ZONE_SPECS:
                self.store.ensure_smart_zone(item.kind)
            zid = self.store.category_zone_id(item.kind) or self.store.auto_zone_for(item.kind)
            if zid:
                self.store.assignments[item.key] = zid
        if len(self.store.zones) != before:
            work = self.work_rect()
            grouped = {}
            for item in self.items:
                zid = self.store.assignments.get(item.key)
                if zid and zid != store_mod.DESKTOP_ZONE:
                    grouped[zid] = grouped.get(zid, 0) + 1
            max_h = max(220, work.height() - 32)
            heights = {}
            for zone in self.store.zones:
                if storage.is_folder_zone(zone):
                    count = len(self.folder_items.get(zone["id"], [])) if hasattr(self, "folder_items") else 0
                else:
                    count = grouped.get(zone["id"], 0)
                heights[zone["id"]] = min(store_mod.recommended_height(count), max_h)
            self.store.layout_zones(work, heights, first_ids=("sys:system",))
        self.store.native_mapping = True
        self.store.save()
        log.info("native mapping migrated: %d assigned", sum(
            1 for it in self.items if self.store.assignments.get(it.key) not in (None, store_mod.DESKTOP_ZONE)))

    def _native_sync_soon(self):
        if not self._native_enabled:
            return
        if not self._native_timer.isActive():
            self._native_timer.start(30)

    def _panel_screen_rects(self):
        out = {}
        if self.overlay is None:
            return out, []
        rects = []
        for zid, panel in self.overlay.panels.items():
            origin = panel.mapToGlobal(QPoint(0, 0))
            rect = (int(origin.x()), int(origin.y()),
                    int(origin.x() + panel.width()), int(origin.y() + panel.height()))
            out[zid] = rect
            rects.append(rect)
        return out, rects

    def _sync_native_desktop(self, force=False, allow_relocate=True):
        """把映射表同步到系统原生桌面：

        - 已分组图标：记录原坐标，移动到所属分区面板矩形里（被窗口区域裁掉不显示）；
        - 未分组图标：留在系统桌面原生显示；如果被面板盖住，移到面板外的空网格；
        - 给 SysListView32 设区域：整屏减去所有面板矩形；面板外全部交还原生桌面。
        """
        if not self._native_enabled or not self.store.active or self.overlay is None:
            return
        if not self.overlay.isVisible():
            return
        if getattr(self.overlay, "_in_interaction", False):
            allow_relocate = False
        if self._native_syncing:
            self._native_sync_soon()
            return
        lv = nativepark.ensure_visible()
        if not lv:
            self._native_retry = True
            return
        zone_rects, panel_rects = self._panel_screen_rects()
        if not panel_rects:
            return
        # 列表窗口的裁剪区域比面板本身四周多留 16px：网格停靠位（76x100）才有完整格子可用，
        # 多出来的细边被裁掉，视觉上看不到；未分组图标也按这个扩大后的矩形避让。
        work = self.work_rect()
        wl, wt, wr, wb = work.left(), work.top(), work.right() + 1, work.bottom() + 1
        margin = 16
        clip_rects_by_zone = {}
        clip_rects = []
        for zid, (x1, y1, x2, y2) in zone_rects.items():
            cr = (max(wl, x1 - margin), max(wt, y1 - margin),
                  min(wr, x2 + margin), min(wb, y2 + margin))
            clip_rects_by_zone[zid] = cr
            clip_rects.append(cr)
        sig = (
            int(lv),
            tuple(sorted(panel_rects)),
            tuple(sorted((it.key, self.store.assignments.get(it.key)) for it in self.items)),
        )
        if not force and not self._native_retry and sig == self._native_sig:
            return
        self._native_syncing = True
        retry = False
        try:
            icons = nativepark.list_icons(lv)
            if not icons:
                self._native_retry = True
                return
            matched, _unmatched = nativepark.match_icons(icons, self.items)
            grouped = []
            ungrouped = []
            for item in self.items:
                zid = self.store.assignments.get(item.key)
                zone = self.store.zone(zid) if zid else None
                if zone is not None and zid != store_mod.DESKTOP_ZONE and not storage.is_folder_zone(zone):
                    grouped.append((item, zid))
                    self._native_relocated.pop(item.key, None)
                else:
                    ungrouped.append(item)
            metrics = nativepark.grid_metrics(icons)
            dirty = False
            for item, _zid in grouped:
                if item.key not in self.store.native_positions and item.key in matched:
                    ic = matched[item.key]
                    self.store.set_native_pos(item.key, ic["x"], ic["y"])
                    dirty = True
            # 分区里给已分组图标分配停放格（停在扩大后的面板裁剪矩形内，会被列表窗口裁掉）
            zslots = {}
            for zid, rect in clip_rects_by_zone.items():
                zslots[zid] = nativepark.grid_slots_in_rect(rect, metrics)
            used_slots = set()

            def take_slot(zid_pref):
                order = [zid_pref] + [z for z in zslots if z != zid_pref]
                for zid2 in order:
                    lst = zslots.get(zid2) or []
                    while lst:
                        cand = lst.pop(0)
                        if cand not in used_slots:
                            used_slots.add(cand)
                            return cand
                return None

            moves = []
            for item, zid in grouped:
                ic = matched.get(item.key)
                if ic is None:
                    retry = True
                    continue
                slot = take_slot(zid)
                if slot is None:
                    retry = True
                    log.warning("no native parking slot for %s", item.name)
                    continue
                if (ic["x"], ic["y"]) != slot:
                    moves.append((ic["index"], slot[0], slot[1]))
            # 未分组图标不能被面板（含裁剪细边）遮住：落在矩形里的移到面板外空网格
            occupied = []
            relocate = []
            for item in ungrouped:
                ic = matched.get(item.key)
                if ic is None:
                    continue
                cell = nativepark.point_icon_rect(ic["x"], ic["y"], metrics)
                if any(nativepark.rect_intersects(cell, r) for r in clip_rects):
                    prev = self._native_relocated.get(item.key)
                    if prev and tuple(prev.get("at") or ()) == (ic["x"], ic["y"]):
                        relocate.append((item, ic, prev["orig"]))
                    else:
                        orig = (ic["x"], ic["y"])
                        self._native_relocated[item.key] = {"orig": orig, "at": None}
                        relocate.append((item, ic, orig))
                else:
                    occupied.append((ic["x"], ic["y"]))
                    prev = self._native_relocated.get(item.key)
                    # 临时挪走的图标本来就在面板外了：只要还停在我们放的位置就继续记着，
                    # 用户自己拖到别处才忘掉，退出时不再强拉回原位。
                    if prev and not (prev.get("at") and tuple(prev["at"]) == (ic["x"], ic["y"])):
                        self._native_relocated.pop(item.key, None)
            if relocate and allow_relocate:
                work_tuple = (wl, wt, wr, wb)
                slots = nativepark.free_slots_outside_rects(
                    clip_rects, work_tuple, metrics, occupied=occupied, limit=len(relocate))
                for (item, ic, orig), slot in zip(relocate, slots):
                    moves.append((ic["index"], slot[0], slot[1]))
                    occupied.append(slot)
                    self._native_relocated[item.key] = {"orig": orig, "at": slot}
                if len(slots) < len(relocate):
                    retry = True
                    log.warning("not enough free desktop slots for %d ungrouped icons", len(relocate))
            nativepark.set_exclusion_rects(clip_rects, lv)
            if moves:
                nativepark.move_icons(moves)
            # 写恢复状态文件，崩溃/强退时守护进程按它还原
            entries = []
            for item, _zid in grouped:
                pos = self.store.native_positions.get(item.key)
                if not pos:
                    continue
                ic = matched.get(item.key)
                entries.append({
                    "name": ic["name"] if ic else item.name,
                    "x": int(pos[0]),
                    "y": int(pos[1]),
                })
            for item in ungrouped:
                rel = self._native_relocated.get(item.key)
                if not rel or not rel.get("at"):
                    continue
                ic = matched.get(item.key)
                entries.append({
                    "name": ic["name"] if ic else item.name,
                    "x": int(rel["orig"][0]),
                    "y": int(rel["orig"][1]),
                    "parked_x": int(rel["at"][0]),
                    "parked_y": int(rel["at"][1]),
                })
            if entries:
                nativepark.save_state(entries)
            else:
                nativepark.clear_state()
            if dirty:
                self.store.save()
            self._native_sig = sig
            self._native_retry = retry
        except Exception:  # noqa: BLE001
            log.exception("sync native desktop failed")
            self._native_retry = True
        finally:
            self._native_syncing = False

    def _restore_native_desktop(self):
        """退出整理 / 关闭程序：清掉列表裁剪区域，把所有停放图标移回原桌面坐标。"""
        if not self._native_enabled:
            return
        self._native_sig = None
        self._native_retry = False
        try:
            self.icon_gate.restore()
            lv = nativepark.ensure_visible()
            nativepark.clear_exclusion(lv)
            if lv:
                icons = nativepark.list_icons(lv)
                matched, _unmatched = nativepark.match_icons(icons, self.items)
                moves = []
                for key, pos in list(self.store.native_positions.items()):
                    ic = matched.get(key)
                    if ic is None:
                        continue
                    try:
                        moves.append((ic["index"], int(pos[0]), int(pos[1])))
                    except (TypeError, ValueError):
                        continue
                for key, rel in list(getattr(self, "_native_relocated", {}).items()):
                    ic = matched.get(key)
                    if ic is None or not rel or not rel.get("at") or not rel.get("orig"):
                        continue
                    try:
                        at = rel["at"]
                        # 只还原仍然停在临时位置的图标；用户自己拖动过的不覆盖
                        if abs(int(ic["x"]) - int(at[0])) > 4 or abs(int(ic["y"]) - int(at[1])) > 4:
                            continue
                        moves.append((ic["index"], int(rel["orig"][0]), int(rel["orig"][1])))
                    except (TypeError, ValueError):
                        continue
                if moves:
                    nativepark.move_icons(moves)
            self.store.native_positions.clear()
            if hasattr(self, "_native_relocated"):
                self._native_relocated.clear()
            nativepark.clear_state()
            self.store.save()
        except Exception:  # noqa: BLE001
            log.exception("restore native desktop failed")

    def _place_native_item_at_screen(self, key, sx, sy):
        """把某个桌面项在系统列表里的图标放到屏幕坐标 (sx, sy) 附近（用于从分区拖回桌面）。"""
        if not self._native_enabled:
            return False
        item = self._find_item(key)
        if item is None:
            return False
        lv = nativepark.ensure_visible()
        if not lv:
            return False
        icons = nativepark.list_icons(lv)
        matched, _unmatched = nativepark.match_icons(icons, [item])
        ic = matched.get(key)
        if ic is None:
            return False
        cx, cy = nativepark.screen_point_to_client(lv, int(sx), int(sy))
        return bool(nativepark.move_icons([(ic["index"], cx - 38, cy - 42)]))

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

        act_open = QAction("打开主窗口", menu)
        act_open.triggered.connect(lambda: self.open_window())
        menu.addAction(act_open)
        menu.addSeparator()

        act_active = QAction("开启桌面整理（已分组进分区，未分组留在原生桌面）", menu)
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
        act_desktop = QAction("全部放回桌面（不强制分组）", menu)
        act_desktop.triggered.connect(self.send_all_to_desktop)
        menu.addAction(act_desktop)
        act_snap = QAction("自动对齐吸附（按住 Alt 临时关闭）", menu)
        act_snap.setCheckable(True)
        act_snap.setChecked(self.store.snap)
        act_snap.triggered.connect(self._toggle_snap)
        menu.addAction(act_snap)

        # ---- 映射 / 收纳 ----
        cfg = storage.conf(self.store)
        act_map = QAction("映射文件夹为分区…", menu)
        act_map.triggered.connect(self.pick_mapped_folder)
        menu.addAction(act_map)
        act_store = QAction("收纳设置与整理…" if cfg.get("enabled") else "把桌面文件收纳到其他盘…", menu)
        act_store.triggered.connect(self.open_storage_wizard)
        menu.addAction(act_store)
        root = cfg.get("root") or ""
        if cfg.get("enabled") and root:
            missing_cats = [cat for cat in storage.STORAGE_KINDS
                            if storage.storage_zone_for_category(self.store, cat) is None]
            if missing_cats:
                sub = menu.addMenu("新建收纳分区")
                sub.setStyleSheet(MENU_QSS)
                for cat in missing_cats:
                    act_cat = QAction(storage.STORAGE_KIND_LABELS[cat], sub)
                    act_cat.triggered.connect(lambda _checked=False, c=cat: self.create_storage_zone(c))
                    sub.addAction(act_cat)
            recents = storage.recent_moved_entries(root, 10)
            if recents:
                rec_menu = menu.addMenu("最近收纳（可撤销）")
                rec_menu.setStyleSheet(MENU_QSS)
                for entry in recents:
                    label = "撤销：%s（%s）" % (
                        os.path.basename(entry.get("dst") or ""), storage.fmt_size(entry.get("size") or 0))
                    act_undo = QAction(label, rec_menu)
                    act_undo.triggered.connect(lambda _checked=False, eid=entry.get("id"): self.undo_last_move(eid))
                    rec_menu.addAction(act_undo)
                rec_menu.addSeparator()
                act_open_root = QAction("打开收纳文件夹", rec_menu)
                act_open_root.triggered.connect(lambda: self.open_path_in_explorer(root))
                rec_menu.addAction(act_open_root)

        theme_menu = menu.addMenu("皮肤（全部免费）")
        theme_menu.setStyleSheet(MENU_QSS)
        self._fill_theme_menu(theme_menu)

        menu.addSeparator()
        act_auto = QAction("开机自动启动", menu)
        act_auto.setCheckable(True)
        act_auto.setChecked(win32desk.is_autostart_enabled())
        act_auto.triggered.connect(self._toggle_autostart)
        menu.addAction(act_auto)

        act_close = QAction("关闭窗口时收进托盘", menu)
        act_close.setCheckable(True)
        act_close.setChecked(self.store.close_to_tray)
        act_close.triggered.connect(self._toggle_close_to_tray)
        menu.addAction(act_close)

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
        act_quit = QAction("退出桌面整理", menu)
        act_quit.triggered.connect(self.quit)
        menu.addAction(act_quit)

        self._tray_menu = menu
        self.tray.setContextMenu(menu)

    def _on_tray_activated(self, reason):
        if reason == QSystemTrayIcon.ActivationReason.DoubleClick:
            self.open_window()
        elif reason == QSystemTrayIcon.ActivationReason.Trigger:
            self.set_active(not self.store.active)

    # ------------------------------------------------------------------ 主窗口
    def make_window_icon(self):
        return make_tray_icon()

    def open_window(self, page=None):
        """打开主窗口（懒创建）；关窗口只是隐藏到托盘，不影响桌面整理。"""
        if self.main_window is None:
            from .window import MainWindow
            self.main_window = MainWindow(self)
        if page:
            self.main_window.show_page(page)
        self.main_window.show()
        self.main_window.raise_()
        self.main_window.activateWindow()
        self.main_window.refresh()
        return self.main_window

    def _refresh_window(self):
        win = getattr(self, "main_window", None)
        if win is not None and win.isVisible():
            win.refresh()

    def set_show_system(self, on):
        self.store.show_system = bool(on)
        self.store.save()
        self.rescan(force=True)
        self._sync_tray_menu()
        self.notify("已显示系统桌面项" if on else "已隐藏系统桌面项")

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
        keys = ("WC_ORGANIZER_DIAG", "WC_ORGANIZER_SHOT", "WC_ORGANIZER_EXIT", "WC_ORGANIZER_NO_UPDATE", "WC_ORGANIZER_WIN_SHOT")
        return any(os.environ.get(key) for key in keys)

    def _toggle_close_to_tray(self, checked):
        self.store.close_to_tray = bool(checked)
        self.store.save()
        self._sync_tray_menu()
        self._refresh_window()
        self.notify("已开启关闭窗口时收进托盘" if checked else "已关闭：点关闭按钮直接退出程序")

    def _toggle_snap(self, checked):
        self.store.snap = bool(checked)
        self.store.save()
        self._sync_tray_menu()
        self.notify("已开启自动对齐吸附（拖动时按住 Alt 可临时关闭）" if checked
                    else "已关闭自动对齐吸附")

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
                self.overlay.update_input_region()
                self.overlay.refresh_panels()
                if self._native_enabled:
                    QTimer.singleShot(0, lambda: self._sync_native_desktop(force=True))
            else:
                self._restore_native_desktop()
                self.overlay.hide()
        if persist:
            self._sync_tray_menu()
        self._refresh_window()

    def _on_about_to_quit(self):
        try:
            self._restore_native_desktop()
        except Exception:  # noqa: BLE001
            pass
        watchdog.stop(self._watchdog)

    def quit(self):
        if self._paste_hook is not None:
            try:
                self._paste_hook.uninstall()
            except Exception:  # noqa: BLE001
                pass
            self._paste_hook = None
        if self.overlay is not None:
            try:
                self.overlay.close_zorder_guard()
            except Exception:  # noqa: BLE001
                pass
        self._restore_native_desktop()
        self.store.save()
        if self.tray is not None:
            self.tray.hide()
        try:
            from . import singleton
            singleton.release()
        except Exception:  # noqa: BLE001
            pass
        self.qapp.quit()

    # ------------------------------------------------------------------ 定时巡检
    def _on_poll(self):
        if self.store.active and self.overlay is not None and self.overlay.isVisible():
            self.icon_gate.keep_hidden()
            win32desk.ensure_above_desktop(int(self.overlay.winId()))
            if self._native_enabled and self._native_retry:
                self._sync_native_desktop(force=False)
        self.rescan()

    def _scan_folders(self):
        """扫描所有映射 / 收纳分区绑定的真实文件夹。"""
        folder_items = {}
        folder_missing = {}
        snaps = []
        for zone in self.store.zones:
            if not storage.is_folder_zone(zone):
                continue
            zid = zone["id"]
            path = storage.zone_path(zone)
            if path and os.path.isdir(path):
                fitems, fsnap = items_mod.scan_folder(path)
                folder_items[zid] = fitems
                folder_missing[zid] = False
                snaps.append((zid, os.path.normcase(os.path.abspath(path)), fsnap))
            else:
                folder_items[zid] = []
                folder_missing[zid] = True
                snaps.append((zid, "", ()))
        snaps.sort(key=lambda entry: entry[0])
        self.folder_items = folder_items
        self.folder_missing = folder_missing
        self._folder_snap = tuple(snaps)

    def rescan(self, force=False):
        try:
            items, snap = items_mod.scan_desktop(self.store.show_system)
        except Exception:  # noqa: BLE001
            log.exception("scan desktop failed")
            return False
        prev_snap = self.snapshot
        prev_folder = self._folder_snap
        self.items, self.snapshot = items, snap
        self._scan_folders()
        changed = bool(force or snap != prev_snap or self._folder_snap != prev_folder)
        if changed:
            keys = {it.key for it in items}
            if self.store.prune_assignments(keys):
                self.store.save()
            if self.overlay is not None:
                self.overlay.set_items(items, self.folder_items, self.folder_missing)
            if self._native_enabled:
                self._native_sig = None
                self._native_sync_soon()
        # 自动收纳要看连续两轮巡检，桌面没变化时也得跑
        self._maybe_auto_move(items)
        if changed:
            self._refresh_window()
        return changed

    # ------------------------------------------------------------------ 自动收纳
    def _maybe_auto_move(self, items):
        cfg = storage.conf(self.store)
        if not (cfg.get("enabled") and cfg.get("auto") and cfg.get("root")):
            self._auto_pending.clear()
            return
        if self._updating or self._auto_moving:
            return
        root = cfg.get("root") or ""
        if not root or not os.path.isdir(root):
            return
        desktop = items_mod.user_desktop_dir()
        if storage.is_sync_desktop(desktop):
            if not self._sync_warned:
                self._sync_warned = True
                self.notify("桌面在同步盘里，为避免同步冲突，自动收纳先不启用；手动拖进收纳分区不受影响")
            return
        now = time.time()
        pending = {}
        ready = []
        for item in items:
            if not storage.is_auto_eligible(item, cfg):
                continue
            if self._auto_backoff.get(item.key, 0) > now:
                continue
            mtime = int(item.mtime)
            prev = self._auto_pending.get(item.key)
            if prev and prev[0] == int(item.size) and prev[1] == mtime:
                first = prev[2]
                if now - first >= 1.2:
                    ready.append(item)
                    continue
                pending[item.key] = (int(item.size), mtime, first)
            else:
                pending[item.key] = (int(item.size), mtime, now)
        self._auto_pending = pending
        for item in ready:
            QTimer.singleShot(0, lambda it=item: self.auto_move_item(it))

    def auto_move_item(self, item):
        if self._auto_moving or self._updating:
            return
        cfg = storage.conf(self.store)
        if not (cfg.get("enabled") and cfg.get("auto")):
            return
        if not item.path or not os.path.exists(item.path):
            return
        self._auto_moving = True
        try:
            res = self._move_desktop_auto(item, manual=False)
        finally:
            self._auto_moving = False
        if res is None:
            # 被占用 / 出错：60 秒内不反复试，避免刷提示
            self._auto_backoff[item.key] = time.time() + 60
            return
        dst, zone = res
        self.rescan(force=True)
        self._sync_tray_menu()
        self.notify("已自动收纳「%s」到 %s 盘（托盘菜单「最近收纳」可撤销）" % (
            item.name, storage.drive_tag(dst) or "其他"))

    # ------------------------------------------------------------------ 桌面项操作
    def _find_item(self, key):
        for item in self.items:
            if item.key == key:
                return item
        for fitems in self.folder_items.values():
            for item in fitems:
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
        if zid == store_mod.DESKTOP_ZONE:
            self.send_item_to_desktop(key)
            return
        item = self._find_item(key)
        zone = self.store.zone(zid)
        if item is None or zone is None:
            return
        if storage.is_folder_zone(zone):
            self.handle_zone_action(item, zid)
            return
        if zone.get("locked"):
            self.notify("分区「%s」已锁定，先解锁再放" % zone["name"])
            return
        self.store.assign(key, zid, item.kind)
        self.store.save()
        self.overlay.refresh_panels()
        self._native_sync_soon()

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
            self._native_sync_soon()
            self.notify("已把 %d 个桌面项放进「%s」" % (count, zone["name"]))
        elif paths:
            self.notify("这个分区只归类桌面图标；想把文件搬到别的盘，请拖进映射 / 收纳分区")

    def reset_item(self, key):
        self.store.reset_assign(key)
        if hasattr(self, "_native_relocated"):
            self._native_relocated.pop(key, None)
        self.store.save()
        self.overlay.refresh_panels()
        self._native_sync_soon()

    def reset_items(self, keys):
        """批量移出分组（放回原生桌面），只清映射表，不逐个刷新。"""
        changed = 0
        for key in keys:
            item = self._find_item(key)
            if item is None or getattr(item, "source", "desktop") == "folder":
                continue
            self.store.reset_assign(key)
            if hasattr(self, "_native_relocated"):
                self._native_relocated.pop(key, None)
            changed += 1
        if changed:
            self.store.save()
            self.overlay.refresh_panels()
            self._native_sync_soon()
        return changed

    def send_item_to_desktop(self, key, drop_pos=None, native_screen=None):
        """把图标放回系统原生桌面（不归任何分区），支持从分区拖出或右键选择。"""
        item = self._find_item(key)
        if item is None:
            return
        pos = None
        if drop_pos is not None:
            try:
                pos = (int(drop_pos[0]), int(drop_pos[1]))
            except (TypeError, ValueError):
                pos = None
        if getattr(item, "source", "desktop") == "folder":
            # 映射 / 收纳分区里的真实文件：先搬回桌面，再让它留在桌面自由区
            dest = self.move_folder_item_to_desktop(item)
            if dest is None:
                return
            new_key = os.path.normcase(os.path.abspath(dest))
            self.store.assign_desktop(new_key)
            if pos is not None:
                self.store.set_desktop_pos(new_key, pos[0], pos[1])
            self.store.save()
            self.overlay.refresh_panels()
            self._native_sync_soon()
            return
        self.store.assign_desktop(item.key)
        if hasattr(self, "_native_relocated"):
            self._native_relocated.pop(item.key, None)
        if pos is not None:
            self.store.set_desktop_pos(item.key, pos[0], pos[1])
        self.store.save()
        if native_screen is not None and self._native_enabled:
            try:
                self._place_native_item_at_screen(
                    item.key, int(native_screen[0]), int(native_screen[1]))
            except Exception:  # noqa: BLE001
                log.exception("place native item at drop point failed")
        self.overlay.refresh_panels()
        self._native_sig = None
        self._native_sync_soon()
        self.notify("已把「%s」放回桌面" % item.name)

    def send_items_to_desktop(self, keys, native_screen=None):
        """批量把图标放回原生桌面；多选拖回时按桌面网格错开落点，避免叠在一起。"""
        keys = [str(k) for k in keys if k]
        if not keys:
            return
        if len(keys) == 1:
            self.send_item_to_desktop(keys[0], native_screen=native_screen)
            return
        normal = []
        folder_keys = []
        for key in keys:
            item = self._find_item(key)
            if item is None:
                continue
            if getattr(item, "source", "desktop") == "folder":
                folder_keys.append(key)
            else:
                normal.append((key, item))
        for key in folder_keys:
            try:
                self.send_item_to_desktop(key, native_screen=native_screen)
            except Exception:  # noqa: BLE001
                log.exception("send folder item to desktop failed")
        if not normal:
            return
        for key, _item in normal:
            self.store.assign_desktop(key)
            if hasattr(self, "_native_relocated"):
                self._native_relocated.pop(key, None)
        self.store.save()
        if native_screen is not None and self._native_enabled:
            try:
                sx0, sy0 = int(native_screen[0]), int(native_screen[1])
            except (TypeError, ValueError):
                sx0, sy0 = 0, 0
            step_x, step_y, cols = 76, 100, 4
            try:
                max_x = max(0, int(self.overlay.width()) - cols * step_x - 60)
                max_y = max(0, int(self.overlay.height()) - step_y - 60)
                base_x = max(0, min(sx0, max_x))
                base_y = max(0, min(sy0, max_y))
            except Exception:  # noqa: BLE001
                base_x, base_y = max(0, sx0), max(0, sy0)
            for index, (key, _item) in enumerate(normal):
                col = index % cols
                row = index // cols
                try:
                    self._place_native_item_at_screen(
                        key, base_x + col * step_x, base_y + row * step_y)
                except Exception:  # noqa: BLE001
                    log.exception("place native item at drop point failed")
        self.overlay.refresh_panels()
        self._native_sig = None
        self._native_sync_soon()
        self.notify("已把 %d 个图标放回桌面" % len(normal))

    def _clipboard_local_paths(self):
        """剪贴板里从资源管理器复制的本地文件 / 快捷方式路径。"""
        paths = []
        seen = set()

        def _add(path):
            if not path:
                return
            norm = os.path.normcase(os.path.abspath(path))
            if norm in seen or not os.path.exists(path):
                return
            seen.add(norm)
            paths.append(path)

        # 先读 Qt 自己的剪贴板 MIME（测试和部分程序走这里）
        try:
            md = self.qapp.clipboard().mimeData()
            if md is not None and md.hasUrls():
                for url in md.urls():
                    if url.isLocalFile():
                        _add(url.toLocalFile())
        except Exception:  # noqa: BLE001
            pass
        # 资源管理器复制的文件 / 快捷方式经常只有系统 CF_HDROP / Shell IDList Array，直接读系统剪贴板兜底
        if not paths:
            try:
                for path in win32desk.read_clipboard_files():
                    _add(path)
            except Exception:  # noqa: BLE001
                log.exception("read clipboard files failed")
        return paths

    def _unique_desktop_dest(self, desktop_dir, name):
        dest = os.path.join(desktop_dir, name)
        if not os.path.exists(dest):
            return dest
        base, ext = os.path.splitext(name)
        i = 1
        while True:
            suffix = " - 副本" if i == 1 else " - 副本 (%d)" % i
            cand = os.path.join(desktop_dir, base + suffix + ext)
            if not os.path.exists(cand):
                return cand
            i += 1

    def _is_desktop_paste_target(self, fg_hwnd):
        if not self.store.active or self.overlay is None or not self.overlay.isVisible():
            return False
        try:
            return int(fg_hwnd) == int(self.overlay.winId()) or win32desk.is_desktop_layer_window(fg_hwnd)
        except Exception:  # noqa: BLE001
            return False

    def _trigger_desktop_paste(self):
        # 低级键盘钩子回调里只投递事件，真正复制文件放到主线程下一轮做
        QTimer.singleShot(0, self.paste_files_to_desktop)

    def paste_files_to_desktop(self):
        """把剪贴板里复制的文件 / 快捷方式粘贴到用户桌面，并作为桌面自由图标显示。"""
        paths = self._clipboard_local_paths()
        if not paths:
            self.notify("剪贴板里没有可粘贴的文件或图标")
            return 0
        desktop_dir = items_mod.user_desktop_dir()
        if not desktop_dir or not os.path.isdir(desktop_dir):
            self.notify("找不到桌面目录，粘贴失败")
            return 0
        copied = []
        failed = []
        for src in paths:
            name = os.path.basename(src.rstrip("\\/"))
            if not name:
                continue
            direct = os.path.join(desktop_dir, name)
            # 桌面根目录已经有同名且内容一样的文件（比如从桌面子文件夹复制回桌面）：
            # 不再生成「副本」，直接把这个已有图标放回桌面自由区
            if (os.path.abspath(src) != os.path.abspath(direct) and os.path.isfile(src)
                    and os.path.isfile(direct)):
                try:
                    if filecmp.cmp(src, direct, shallow=False):
                        copied.append(direct)
                        continue
                except OSError:
                    pass
            dst = self._unique_desktop_dest(desktop_dir, name)
            try:
                if os.path.isdir(src):
                    shutil.copytree(src, dst)
                else:
                    shutil.copy2(src, dst)
                copied.append(dst)
            except Exception:  # noqa: BLE001
                log.exception("paste desktop item failed: %s", src)
                failed.append(name)
        if not copied:
            self.notify("粘贴失败，没有文件被复制到桌面")
            return 0
        for dst in copied:
            self.store.assign_desktop(os.path.normcase(os.path.abspath(dst)))
        self.store.save()
        self.rescan(force=True)
        self._sync_tray_menu()
        if failed:
            self.notify("已粘贴 %d 个到桌面，%d 个失败" % (len(copied), len(failed)))
        else:
            self.notify("已粘贴 %d 个到桌面" % len(copied))
        return len(copied)

    def send_all_to_desktop(self):
        """把当前桌面项全部放回系统原生桌面，并把已经空掉的分区收成标题条腾出桌面空间。"""
        count = 0
        for item in self.items:
            if not item.virtual:
                self.store.assign_desktop(item.key)
                count += 1
        remaining = {}
        for item in self.items:
            zid = self.store.assignments.get(item.key)
            zone = self.store.zone(zid) if zid else None
            if zone is not None and zid != store_mod.DESKTOP_ZONE and not storage.is_folder_zone(zone):
                remaining[zid] = remaining.get(zid, 0) + 1
        for zone in self.store.zones:
            if not storage.is_folder_zone(zone) and remaining.get(zone["id"], 0) == 0:
                zone["collapsed"] = True
        self.store.save()
        self.overlay.refresh_panels()
        try:
            self.overlay.sync_geometry()
        except Exception:  # noqa: BLE001
            pass
        self._native_sig = None
        self._native_sync_soon()
        self.notify("已把 %d 个图标放回桌面，可随时拖回分区" % count)

    def refresh_icon(self, key):
        self.icons.invalidate(key)
        if self.overlay is not None:
            self.overlay.refresh_panels()
            for panel in self.overlay.panels.values():
                panel.icon_view.update()

    def refresh_icons(self, keys):
        for key in keys:
            self.icons.invalidate(key)
        if self.overlay is not None:
            self.overlay.refresh_panels()
            for panel in self.overlay.panels.values():
                panel.icon_view.update()

    # ------------------------------------------------------------------ 搬进 / 搬出文件夹分区
    def _folder_zone_of_path(self, path):
        try:
            target = os.path.normcase(os.path.abspath(os.path.dirname(path)))
        except (OSError, ValueError):
            return None
        for zone in self.store.zones:
            if not storage.is_folder_zone(zone):
                continue
            try:
                if os.path.normcase(os.path.abspath(storage.zone_path(zone))) == target:
                    return zone
            except (OSError, ValueError):
                continue
        return None

    def handle_item_drop(self, key, zid, drop_pos=None):
        item = self._find_item(key)
        if item is None:
            return
        if zid == store_mod.DESKTOP_ZONE:
            self.send_item_to_desktop(key, drop_pos)
            return
        self.handle_zone_action(item, zid)

    def handle_items_drop(self, keys, zid):
        """批量拖入 / 右键移到分区：普通分区一次写映射，映射/收纳分区逐个真实搬移。"""
        keys = [str(k) for k in keys if k]
        if not keys:
            return
        if len(keys) == 1:
            self.handle_item_drop(keys[0], zid)
            return
        if zid == store_mod.DESKTOP_ZONE:
            self.send_items_to_desktop(keys)
            return
        zone = self.store.zone(zid)
        if zone is None:
            return
        if zone.get("locked"):
            self.notify("分区「%s」已锁定，先解锁再放" % zone["name"])
            return
        if storage.is_folder_zone(zone):
            for key in keys:
                item = self._find_item(key)
                if item is not None:
                    self.handle_zone_action(item, zid)
            return
        count = 0
        for key in keys:
            item = self._find_item(key)
            if item is None:
                continue
            if getattr(item, "source", "desktop") == "folder":
                self.handle_zone_action(item, zid)
                count += 1
            elif self.store.assign(key, zid, item.kind):
                count += 1
        if count:
            self.store.save()
            self.overlay.refresh_panels()
            self._native_sync_soon()
            self.notify("已把 %d 个桌面项放进「%s」" % (count, zone["name"]))

    def handle_zone_action(self, item, zid):
        """右键「移到分区」/ 拖进分区：目标分区决定是虚拟归类还是真实搬家。"""
        if zid == store_mod.DESKTOP_ZONE:
            if item is not None:
                self.send_item_to_desktop(item.key)
            return
        zone = self.store.zone(zid)
        if zone is None or item is None:
            return
        if zone.get("locked"):
            self.notify("分区「%s」已锁定，先解锁再放" % zone["name"])
            return
        if storage.is_folder_zone(zone):
            if item.virtual:
                self.notify("系统图标不能搬")
                return
            if getattr(item, "source", "desktop") == "folder":
                current_zone = self._folder_zone_of_path(item.path)
                if current_zone is not None and current_zone["id"] == zid:
                    return
            res = self._move_item_to_zone(item, zone, manual=True)
            if res is None:
                return
            dst, target_zone = res
            self.rescan(force=True)
            self._sync_tray_menu()
            self.notify("已搬进「%s」：%s" % (target_zone["name"], os.path.basename(dst)))
        else:
            if getattr(item, "source", "desktop") == "folder":
                self.move_folder_item_to_desktop(item, zid)
            else:
                self.assign_item(item.key, zid)

    def _move_desktop_auto(self, item, manual=True):
        category = storage.auto_kind_for(item)
        if category is None:
            if manual:
                self.notify("这类项目不会自动搬：%s" % item.name)
            return None
        zone = storage.ensure_storage_zone(self.store, category)
        if zone is None:
            self.notify("还没配置收纳目录")
            return None
        if zone.get("locked"):
            return None
        self.store.save()
        return self._move_item_to_zone(item, zone, manual=manual)

    def _move_item_to_zone(self, item, zone, manual=True):
        """把真实文件 / 文件夹搬进映射或收纳分区绑定的文件夹。成功返回 (dst, zone)。"""
        cfg = storage.conf(self.store)
        root = cfg.get("root") or ""
        if item.virtual:
            self.notify("系统图标不能搬")
            return None
        if not item.path or not os.path.exists(item.path):
            self.notify("「%s」已经不在了，可能刚被移动或删除" % item.name)
            return None
        target_dir = storage.zone_path(zone)
        if not target_dir:
            self.notify("分区「%s」没有绑定文件夹" % zone["name"])
            return None
        if getattr(item, "source", "desktop") == "folder":
            try:
                if os.path.normcase(os.path.abspath(os.path.dirname(item.path))) == os.path.normcase(os.path.abspath(target_dir)):
                    return None
            except (OSError, ValueError):
                pass
        result = storage.safe_move(item.path, target_dir)
        if not result.ok:
            log.warning("move failed: %s -> %s: %s", item.path, target_dir, result.error)
            if manual:
                self.notify("搬不动「%s」：%s" % (item.name, result.error or "未知错误"))
            return None
        source_is_folder = getattr(item, "source", "desktop") == "folder"
        if storage.is_storage_zone(zone) and root:
            if source_is_folder:
                old_entry = storage.find_entry_by_dst(root, item.path)
                if old_entry is not None:
                    storage.update_entry(
                        root, old_entry["id"], dst=result.dst,
                        zone_id=zone["id"], zone_name=zone["name"], state="moved")
                else:
                    storage.record_move(
                        root, item.path, result.dst, kind=item.kind, zone_id=zone["id"],
                        zone_name=zone["name"], size=item.size, mtime=item.mtime,
                        source="manual")
            else:
                storage.record_move(
                    root, item.path, result.dst, kind=item.kind, zone_id=zone["id"],
                    zone_name=zone["name"], size=item.size, mtime=item.mtime,
                    source=("manual" if manual else "auto"))
        elif root and source_is_folder:
            # 从收纳分区挪去映射分区 / 别处：原记录不再算待还原
            storage.mark_moved_out(root, item.path, new_dst=result.dst, new_zone=zone["name"], state="moved_out")
        self.icons.invalidate(item.key)
        return result.dst, zone

    def move_folder_item_to_desktop(self, item, zid=None):
        """把映射 / 收纳分区里的文件搬回桌面；指定了桌面分区就顺便归到那个分区。"""
        if item is None or item.virtual:
            return None
        zone = self.store.zone(zid) if zid else None
        if zone is not None and storage.is_folder_zone(zone):
            zone = None
        desktop_dir = items_mod.user_desktop_dir()
        if not os.path.isdir(desktop_dir):
            self.notify("桌面目录不存在，搬不回去")
            return None
        result = storage.safe_move(item.path, desktop_dir)
        if not result.ok:
            self.notify("搬不回桌面：%s" % (result.error or "未知错误"))
            return None
        root = storage.conf(self.store).get("root") or ""
        if root:
            storage.mark_moved_out(root, item.path, new_dst=result.dst, state="restored")
        new_key = os.path.normcase(os.path.abspath(result.dst))
        new_kind = items_mod.classify_path(result.dst, os.path.isdir(result.dst))
        if zone is not None:
            self.store.assign(new_key, zone["id"], new_kind)
            self.store.save()
        self.icons.invalidate(item.key)
        self.rescan(force=True)
        self._sync_tray_menu()
        target_name = zone["name"] if zone is not None else "桌面"
        self.notify("已把「%s」搬回桌面%s" % (item.name, ("并放进「%s」" % target_name) if zone is not None else ""))
        return result.dst

    def handle_paths_drop(self, paths, zid):
        """外部文件拖进分区：桌面分区只做归类；映射 / 收纳分区 = 真实搬进来。"""
        zone = self.store.zone(zid)
        if zone is None:
            return
        if zone.get("locked"):
            self.notify("分区「%s」已锁定，先解锁再放" % zone["name"])
            return
        if not storage.is_folder_zone(zone):
            self.assign_paths(paths, zid)
            return
        cfg = storage.conf(self.store)
        root = cfg.get("root") or ""
        target_dir = storage.zone_path(zone)
        moved = 0
        moved_size = 0
        errors = []
        for path in paths:
            if not path or not os.path.exists(path):
                continue
            name = os.path.basename(path.rstrip("\\/"))
            is_dir = os.path.isdir(path)
            try:
                size = storage.path_size(path)
                mtime = os.path.getmtime(path)
            except OSError:
                size, mtime = 0, 0
            result = storage.safe_move(path, target_dir)
            if not result.ok:
                errors.append("%s：%s" % (name, result.error or "失败"))
                continue
            moved += 1
            moved_size += size
            if storage.is_storage_zone(zone) and root:
                storage.record_move(
                    root, path, result.dst,
                    kind=items_mod.classify_path(path, is_dir), zone_id=zone["id"],
                    zone_name=zone["name"], size=size, mtime=mtime, source="manual")
        if moved:
            self.store.save()
            self.rescan(force=True)
            self._sync_tray_menu()
            self.notify("已把 %d 个文件（%s）搬进「%s」" % (moved, storage.fmt_size(moved_size), zone["name"]))
        if errors:
            self.notify("有 %d 个没搬成：%s" % (len(errors), errors[0]))

    def undo_last_move(self, entry_id=None):
        root = storage.conf(self.store).get("root") or ""
        if not root:
            self.notify("还没有配置收纳目录")
            return False
        if entry_id is None:
            recents = storage.recent_moved_entries(root, 1)
            if not recents:
                self.notify("没有可以撤销的收纳记录")
                return False
            entry_id = recents[0]["id"]
        ok, detail = storage.undo_move(root, entry_id)
        if not ok:
            self.notify("撤销失败：%s" % detail)
            self._sync_tray_menu()
            return False
        self.rescan(force=True)
        self._sync_tray_menu()
        self.notify("已搬回桌面：%s" % os.path.basename(detail))
        return True

    # ------------------------------------------------------------------ 映射 / 收纳配置
    def open_path_in_explorer(self, path):
        if path and os.path.exists(path):
            try:
                os.startfile(path)  # noqa: S606
            except OSError as exc:
                self.notify("打不开：%s" % exc)
        else:
            self.notify("路径不存在：%s" % (path or "（空）"))

    def open_zone_folder(self, zid):
        zone = self.store.zone(zid)
        if zone is None:
            return
        self.open_path_in_explorer(storage.zone_path(zone))

    def add_mapped_zone(self, folder, notify=True):
        if not folder or not os.path.isdir(folder):
            self.notify("文件夹不存在：%s" % (folder or "（空）"))
            return None
        folder = os.path.abspath(folder)
        desktop = os.path.normcase(os.path.abspath(items_mod.user_desktop_dir()))
        if os.path.normcase(folder) == desktop:
            self.notify("这就是桌面本身，不用再映射")
            return None
        for zone in self.store.zones:
            if storage.is_mapped_zone(zone):
                try:
                    if os.path.normcase(os.path.abspath(storage.zone_path(zone))) == os.path.normcase(folder):
                        self.notify("这个文件夹已经映射成分区了：%s" % zone["name"])
                        return zone
                except (OSError, ValueError):
                    pass
        zone = storage.add_mapped_zone(self.store, folder)
        self.store.save()
        if self.overlay is not None:
            self.overlay.rebuild_panels()
        self.rescan(force=True)
        if notify:
            self.notify("已添加映射分区「%s」：显示这个文件夹，不动里面的东西" % zone["name"])
        return zone

    def pick_mapped_folder(self):
        folder = QFileDialog.getExistingDirectory(None, "选择要映射到桌面的文件夹", "")
        if not folder:
            return None
        return self.add_mapped_zone(folder)

    def open_storage_wizard(self):
        self.rescan(force=True)
        dlg = storage_ui.StorageDialog(self.store, self.items)
        if dlg.exec() != QDialog.DialogCode.Accepted:
            return False
        return self.apply_storage_options(dlg)

    def apply_storage_options(self, dlg):
        """把向导设置落盘，并按勾选迁移现有桌面文件。返回是否成功。"""
        opts = dlg.apply()
        root = opts["root"]
        err = storage.prepare_root(root)
        if err:
            QMessageBox.warning(None, "收纳到其他盘", "收纳目录建不了：\n%s" % err)
            return False
        # 换收纳根目录时，已有收纳分区跟着对新目录，别继续指着老地方
        for zone in self.store.zones:
            if not storage.is_storage_zone(zone):
                continue
            label = storage.STORAGE_KIND_LABELS.get(zone.get("cat") or "", "")
            if not label:
                continue
            zone["path"] = os.path.join(root, label)
            try:
                os.makedirs(zone["path"], exist_ok=True)
            except OSError:
                pass
        keys = list(opts.get("migrate_keys") or [])
        moved = 0
        moved_size = 0
        failed = []
        progress = None
        if keys:
            progress = QProgressDialog("正在搬到 %s …" % root, "", 0, len(keys), None)
            progress.setWindowTitle("把桌面文件收纳到其他盘")
            progress.setWindowModality(Qt.WindowModality.WindowModal)
            progress.setMinimumDuration(0)
            progress.setMinimumWidth(460)
            progress.setCancelButton(None)
            progress.setAutoClose(False)
            progress.setAutoReset(False)
            progress.show()
            self.qapp.processEvents()
        try:
            for idx, key in enumerate(keys):
                item = self._find_item(key)
                if item is None or not os.path.exists(item.path):
                    continue
                if progress is not None:
                    progress.setLabelText("正在搬第 %d / %d 个：%s\n%s" % (
                        idx + 1, len(keys), item.name, storage.fmt_size(item.size)))
                    progress.setValue(idx)
                    self.qapp.processEvents()
                res = self._move_desktop_auto(item, manual=True)
                if res is None:
                    failed.append(item.name)
                else:
                    moved += 1
                    moved_size += int(item.size or 0)
        finally:
            if progress is not None:
                progress.close()
        storage.ensure_zones_for_filled_categories(self.store)
        self.store.save()
        self._auto_pending.clear()
        self._auto_backoff.clear()
        if self.overlay is not None:
            self.overlay.rebuild_panels()
        self.rescan(force=True)
        self._sync_tray_menu()
        if moved:
            msg = "已把 %d 个文件（%s）搬到 %s" % (moved, storage.fmt_size(moved_size), root)
            if failed:
                msg += "；%d 个没搬成（%s），原件还在桌面" % (len(failed), "、".join(failed[:3]))
            self.notify(msg)
        else:
            self.notify("收纳设置已保存：%s" % root)
        self._refresh_window()
        return True

    def create_storage_zone(self, category):
        cfg = storage.conf(self.store)
        if not (cfg.get("enabled") and cfg.get("root")):
            return self.open_storage_wizard()
        zone = storage.ensure_storage_zone(self.store, category)
        if zone is None:
            return None
        try:
            os.makedirs(storage.zone_path(zone), exist_ok=True)
        except OSError as exc:
            self.notify("建不了文件夹：%s" % exc)
            return None
        self.store.save()
        if self.overlay is not None:
            self.overlay.rebuild_panels()
        self.rescan(force=True)
        self._sync_tray_menu()
        self._refresh_window()
        self.notify("已新建收纳分区「%s」" % zone["name"])
        return zone

    # ------------------------------------------------------------------ 分区操作
    def _find_new_zone_spot(self, w, h):
        """在屏幕可用区里找一块看得见、不压住已有分区的空地放新分区。"""
        if self.overlay is None:
            return None, None
        try:
            bounds = self.overlay.snap_bounds()
        except Exception:  # noqa: BLE001
            bounds = self.overlay.rect()
        left = bounds.left() + 16
        top = bounds.top() + 16
        right = bounds.right() - 16
        bottom = bounds.bottom() - 16
        max_w = max(120, right - left - w)
        max_h = max(120, bottom - top - h)
        existing = []
        for z in self.store.zones:
            try:
                zh = store_mod.HEADER_H if z.get("collapsed") else int(z["h"])
                existing.append((int(z["x"]), int(z["y"]), int(z["w"]), zh))
            except (KeyError, TypeError, ValueError):
                continue
        gap = 14

        def free(x, y):
            x, y = int(x), int(y)
            if x < left or y < top or x + w > right or y + h > bottom:
                return False
            for ex, ey, ew, eh in existing:
                if not (x + w + gap <= ex or ex + ew + gap <= x or y + h + gap <= ey or ey + eh + gap <= y):
                    return False
            return True

        # 先按与自动布局相近的列宽网格找（视觉上整齐）
        step_x = w + gap
        step_y = h + gap
        for y in range(top, top + max_h + 1, step_y):
            for x in range(left, left + max_w + 1, step_x):
                if free(x, y):
                    return x, y
        # 再按 8px 步长细找任意空隙
        for y in range(top, top + max_h + 1, 8):
            for x in range(left, left + max_w + 1, 8):
                if free(x, y):
                    return x, y
        # 屏幕真的排满了：层叠在左上角附近，至少保证看得见
        n = len(self.store.zones)
        return left + (n % 6) * 28, top + (n % 6) * 28

    def new_zone(self, x=None, y=None):
        existing = sum(1 for z in self.store.zones if z["name"].startswith("新分区"))
        name = "新分区 %d" % (existing + 1)
        if x is None or y is None:
            x, y = self._find_new_zone_spot(store_mod.ZONE_W, 260)
        zone = self.store.new_zone(name, x, y, h=260)
        self.store.save()
        if self.overlay is not None:
            self.overlay.rebuild_panels()
            self.overlay.update_input_region()
        self._native_sig = None
        self._native_sync_soon()
        self._refresh_window()
        panel = self.overlay.panels.get(zone["id"]) if self.overlay else None
        if panel is not None:
            panel.raise_()
            panel.start_rename()
        return zone

    def delete_zone(self, zid):
        zone = self.store.zone(zid)
        if zone is None:
            return
        if len(self.store.zones) <= 1:
            self.notify("至少要保留一个分区")
            return
        if storage.is_folder_zone(zone):
            kind_name = "收纳分区" if storage.is_storage_zone(zone) else "映射分区"
            if not self._confirm(
                    "删除%s" % kind_name,
                    "删除%s「%s」？\n\n只会去掉桌面上的这个分区入口：\n文件夹和里面的文件不会被删除，也不会被移动。\n\n文件夹位置：%s"
                    % (kind_name, zone["name"], storage.zone_path(zone) or "（未绑定）")):
                return
        elif not self._confirm("删除分区",
                               "删除分区「%s」？\n\n里面的图标不会丢：单独指定过这个分区的图标会回到按类型归类的分区。" % zone["name"]):
            return
        self.store.delete_zone(zid)
        self.store.save()
        if self.overlay is not None:
            self.overlay.rebuild_panels()
            self.overlay.update_input_region()
        self._native_sig = None
        self.rescan(force=True)
        self._sync_tray_menu()
        self._refresh_window()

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
        self._native_sync_soon()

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
        self._refresh_window()

    def organize_all(self):
        """一键整理：保留手动放回桌面的项，其余按类型和语义写入映射表、补建智能分区并重新平铺。"""
        self.rescan(force=True)
        valid = {it.key for it in self.items}
        self.store.prune_assignments(valid)
        for item in self.items:
            assigned = self.store.assignments.get(item.key)
            if assigned == store_mod.DESKTOP_ZONE:
                # 手动放回桌面的项：一键整理也留在原生桌面，不强制塞回分区
                continue
            if assigned and self.store.zone(assigned) is not None:
                continue
            if assigned is not None:
                self.store.assignments.pop(item.key, None)
            if item.kind in store_mod.SMART_ZONE_SPECS:
                self.store.ensure_smart_zone(item.kind)
        # 没进映射表的（未分组）按类型写入映射表；之后新出现的桌面项不会再被隐式收走
        for item in self.items:
            assigned = self.store.assignments.get(item.key)
            if assigned == store_mod.DESKTOP_ZONE:
                continue
            if assigned and self.store.zone(assigned) is not None:
                continue
            zid = self.store.category_zone_id(item.kind) or self.store.auto_zone_for(item.kind)
            if zid:
                self.store.assignments[item.key] = zid
        work = self.work_rect()
        grouped = {}
        for item in self.items:
            zid = self.store.assignments.get(item.key)
            zone = self.store.zone(zid) if zid else None
            if zone is not None and zid != store_mod.DESKTOP_ZONE and not storage.is_folder_zone(zone):
                grouped[zid] = grouped.get(zid, 0) + 1
        heights = {}
        max_h = max(220, work.height() - 32)
        for zone in self.store.zones:
            if storage.is_folder_zone(zone):
                count = len(self.folder_items.get(zone["id"], []))
            else:
                count = grouped.get(zone["id"], 0)
                if count:
                    zone["collapsed"] = False
            heights[zone["id"]] = min(store_mod.recommended_height(count), max_h)
        self.store.layout_zones(work, heights, first_ids=("sys:system",))
        self.store.save()
        self.overlay.rebuild_panels()
        self.overlay.update_input_region()
        self._native_sig = None
        self._native_sync_soon()
        self._refresh_window()
        kept = sum(1 for it in self.items if self.store.assignments.get(it.key) == store_mod.DESKTOP_ZONE)
        moved = max(0, len(self.items) - kept)
        if kept:
            self.notify("已整理 %d 个桌面项到 %d 个分区，%d 个留在桌面" % (moved, len(self.store.zones), kept))
        else:
            self.notify("已整理 %d 个桌面项到 %d 个分区" % (moved, len(self.store.zones)))

    # ------------------------------------------------------------------ 菜单
    def show_desktop_menu(self, global_pos):
        menu = styled_menu(None)
        act_window = QAction("打开主窗口…", menu)
        act_window.triggered.connect(lambda: self.open_window())
        menu.addAction(act_window)
        menu.addSeparator()
        act_paste = QAction("粘贴到桌面", menu)
        act_paste.triggered.connect(self.paste_files_to_desktop)
        menu.addAction(act_paste)
        act_new = QAction("新建分区", menu)
        act_new.triggered.connect(lambda: self.new_zone())
        menu.addAction(act_new)
        act_org = QAction("一键整理桌面", menu)
        act_org.triggered.connect(self.organize_all)
        menu.addAction(act_org)
        act_snap = QAction("自动对齐吸附（按住 Alt 临时关闭）", menu)
        act_snap.setCheckable(True)
        act_snap.setChecked(self.store.snap)
        act_snap.triggered.connect(self._toggle_snap)
        menu.addAction(act_snap)
        act_map = QAction("映射文件夹为分区…", menu)
        act_map.triggered.connect(self.pick_mapped_folder)
        menu.addAction(act_map)
        act_store = QAction("收纳设置与整理…" if storage.conf(self.store).get("enabled")
                            else "把桌面文件收纳到其他盘…", menu)
        act_store.triggered.connect(self.open_storage_wizard)
        menu.addAction(act_store)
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
        win_shot_path = os.environ.get("WC_ORGANIZER_WIN_SHOT")
        want_exit = os.environ.get("WC_ORGANIZER_EXIT")
        if not (diag_path or shot_path or win_shot_path or want_exit):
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

        def _take_win_shot():
            if not win_shot_path:
                return
            try:
                win = self.open_window("overview")
                self.qapp.processEvents()
                win.grab().save(win_shot_path, "PNG")
                log.info("window shot saved: %s", win_shot_path)
            except Exception:  # noqa: BLE001
                log.exception("window shot failed")

        def _run():
            _dump_diag()
            _take_shot()
            _take_win_shot()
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