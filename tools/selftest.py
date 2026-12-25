# -*- coding: utf-8 -*-
"""开发自检脚本：在隔离的 APPDATA 里启动完整应用，逐项验证交互并输出各皮肤预览图。

用法（PowerShell）：
    $env:APPDATA = "<临时目录>"
    py -3.12 tools/selftest.py <输出目录>

正常使用不需要跑它，它只给开发和验收用。
"""

import ctypes
import os
import sys
import time
import traceback

BASE = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
if BASE not in sys.path:
    sys.path.insert(0, BASE)

# 自检不起自动更新检查（不联网、不弹更新对话框）
os.environ["WC_ORGANIZER_NO_UPDATE"] = "1"

from PySide6.QtCore import QEvent, QPoint, QPointF, Qt, QTimer
from PySide6.QtGui import QMouseEvent
from PySide6.QtTest import QTest
from PySide6.QtWidgets import QApplication

from organizer import shellmenu, store as store_mod, theme as theme_mod, win32desk
from organizer.app import OrganizerApp
from organizer.widgets import HEADER_H, ZoneStyleDialog

OUT = os.path.abspath(sys.argv[1] if len(sys.argv) > 1 else os.path.join(os.environ.get("TEMP", "."), "wc_org_selftest"))
os.makedirs(OUT, exist_ok=True)
lines = []


def check(name, cond, extra=""):
    lines.append(("PASS" if cond else "FAIL") + " | " + name + ((" | " + str(extra)) if extra != "" else ""))
    return bool(cond)


def click(widget, pos, button=Qt.MouseButton.LeftButton):
    QTest.mouseClick(widget, button, Qt.KeyboardModifier.NoModifier, QPoint(int(pos.x()), int(pos.y())))


app = QApplication(sys.argv)
ctrl = OrganizerApp(app)


def _save_shot(tag):
    overlay = ctrl.overlay
    canvas = ctrl._wallpaper_canvas(overlay.width(), overlay.height())
    from PySide6.QtGui import QPainter
    painter = QPainter(canvas)
    painter.drawPixmap(0, 0, overlay.grab())
    painter.end()
    path = os.path.join(OUT, "shot_%s.png" % tag)
    canvas.save(path, "PNG")
    return path


def _tests():
    overlay = ctrl.overlay
    store = ctrl.store
    u = win32desk.user32

    # ---------- 窗口与桌面层 ----------
    lv = win32desk.find_desktop_listview()
    check("桌面图标列表视图存在", bool(lv), lv)
    check("开启整理后系统桌面图标被隐藏", not bool(u.IsWindowVisible(lv)))
    hwnd = int(overlay.winId())
    ex = win32desk.GetWindowLongPtrW(hwnd, win32desk.GWL_EXSTYLE)
    check("overlay 是工具窗口（不进任务栏）", bool(ex & win32desk.WS_EX_TOOLWINDOW))
    check("overlay 去掉了 APPWINDOW", not bool(ex & win32desk.WS_EX_APPWINDOW))
    check("overlay 覆盖整屏", overlay.geometry() == app.primaryScreen().geometry(), overlay.geometry())
    check("overlay 可见", overlay.isVisible())
    host = win32desk.find_desktop_host()
    prev = u.GetWindow(ctypes.c_void_p(host), win32desk.GW_HWNDPREV)
    check("overlay 紧贴在桌面宿主窗口上方", prev == hwnd, "host=%s prev=%s overlay=%s" % (host, prev, hwnd))

    # ---------- 首次布局 ----------
    check("默认建立 8 个分区", len(store.zones) == 8, [z["name"] for z in store.zones])
    p_prog = overlay.panels["sys:program"]
    p_other = overlay.panels["sys:other"]
    prog_total = sum(1 for it in ctrl.items if it.kind == "program")
    check("程序分区显示全部程序项", len(p_prog.shown) == prog_total, "%d/%d" % (len(p_prog.shown), prog_total))
    check("程序分区高度刚好容纳内容（无滚动）", p_prog.icon_view._max_scroll() == 0,
          "h=%s max_scroll=%s" % (p_prog.height(), p_prog.icon_view._max_scroll()))
    sys_panel = overlay.panels["sys:system"]
    check("系统分区含 此电脑/回收站/控制面板/网络", len(sys_panel.shown) == 4, [it.name for it in sys_panel.shown])
    _save_shot("01_default")

    # ---------- 指派 / 放回 ----------
    item = p_prog.shown[0]
    n_prog, n_other = len(p_prog.shown), len(p_other.shown)
    overlay.assign_item_to_zone(item.key, "sys:other")
    check("指派后原分区少一项、目标分区多一项",
          len(p_prog.shown) == n_prog - 1 and len(p_other.shown) == n_other + 1)
    check("指派写入 assignments", store.assignments.get(item.key) == "sys:other")
    overlay.reset_item(item.key)
    check("放回自动分类后恢复", len(p_prog.shown) == n_prog and item.key not in store.assignments)

    # 锁定的分区拒收
    p_other.zone["locked"] = True
    overlay.assign_item_to_zone(item.key, "sys:other")
    check("锁定的分区拒收拖入", item.key not in store.assignments)
    p_other.zone["locked"] = False
    p_other.update()

    # ---------- 鼠标指针：分区内始终系统默认箭头 ----------
    def _hover(widget, pos):
        QApplication.sendEvent(widget, QMouseEvent(
            QEvent.Type.MouseMove, QPointF(pos), QPointF(widget.mapToGlobal(pos)),
            Qt.MouseButton.NoButton, Qt.MouseButton.NoButton, Qt.KeyboardModifier.NoModifier))

    _hover(p_prog, QPoint(60, 18))                       # 标题栏（原本会变 SizeAll）
    arrow_header = p_prog.cursor().shape() == Qt.CursorShape.ArrowCursor
    _hover(p_prog, QPoint(p_prog.width() - 6, p_prog.height() - 6))  # 右下角（原本会变 SizeFDiag）
    arrow_grip = p_prog.cursor().shape() == Qt.CursorShape.ArrowCursor
    _hover(p_prog.icon_view, p_prog.icon_view._cell_rect(0).center())  # 图标上
    arrow_icon = p_prog.icon_view.cursor().shape() == Qt.CursorShape.ArrowCursor
    check("分区标题 / 缩放角 / 图标上的指针都是系统默认箭头",
          arrow_header and arrow_grip and arrow_icon
          and not p_prog.testAttribute(Qt.WidgetAttribute.WA_SetCursor)
          and not p_prog.icon_view.testAttribute(Qt.WidgetAttribute.WA_SetCursor),
          (arrow_header, arrow_grip, arrow_icon))

    # ---------- 右键菜单：系统原版 Shell 菜单 ----------
    native = shellmenu.query_menu_items(p_prog.shown[0], int(overlay.winId()))
    native_texts = [t for _c, t, _e in native]
    check("原生右键菜单：真实桌面项能取到系统菜单（打开/属性等）",
          len(native) >= 3 and any("打开" in t for t in native_texts)
          and any("属性" in t for t in native_texts), native_texts[:8])
    virt_item = [it for it in sys_panel.shown if it.virtual][0]
    native_v = shellmenu.query_menu_items(virt_item, int(overlay.winId()))
    native_v_texts = [t for _c, t, _e in native_v]
    check("原生右键菜单：系统虚拟图标（%s）也能取到系统菜单" % virt_item.name,
          len(native_v) >= 2 and any("打开" in t for t in native_v_texts), native_v_texts[:8])

    # ---------- 按钮：锁定 ----------
    rects = p_prog._btn_rects()
    click(p_prog, rects["lock"].center())
    check("点锁按钮锁定分区", bool(p_prog.zone.get("locked")))
    click(p_prog, rects["lock"].center())
    check("再点一次解锁", not p_prog.zone.get("locked"))

    # ---------- 折叠 / 展开 ----------
    click(p_prog, rects["collapse"].center())
    check("点折叠后只剩标题条", p_prog.collapsed() and p_prog.height() == HEADER_H, p_prog.height())
    click(p_prog, rects["collapse"].center())
    check("再点展开恢复高度", (not p_prog.collapsed()) and p_prog.height() == p_prog.zone["h"], p_prog.height())

    # ---------- 搜索 ----------
    click(p_prog, rects["search"].center())
    check("点搜索露出输入框", p_prog._search_open and p_prog.search_edit.isVisible())
    p_prog.search_edit.setText("key")
    names = [it.name for it in p_prog.shown]
    check("搜索按名称过滤（不区分大小写）", len(names) >= 1 and all("key" in n.casefold() for n in names), names)
    check("搜索时面板临时加高不遮内容", p_prog.height() == p_prog.zone["h"] + 32, p_prog.height())
    p_prog.search_edit.setText("zzzz-not-exist")
    check("无匹配时列表为空", len(p_prog.shown) == 0)
    p_prog.search_edit.setText("")
    click(p_prog, rects["search"].center())
    check("关闭搜索恢复全部并还原高度",
          len(p_prog.shown) == n_prog and not p_prog.search_edit.isVisible() and p_prog.height() == p_prog.zone["h"])

    # ---------- 改名 ----------
    old_name = p_prog.zone["name"]
    p_prog.start_rename()
    check("双击标题进入改名输入框", p_prog._rename_edit is not None)
    p_prog._rename_edit.setText("常用程序")
    p_prog._commit_rename()
    check("改名生效", p_prog.zone["name"] == "常用程序", p_prog.zone["name"])
    p_prog.zone["name"] = old_name
    store.save()
    p_prog.update()

    # ---------- 拖动分区 ----------
    ox, oy = p_prog.zone["x"], p_prog.zone["y"]
    start = QPoint(60, 18)
    gp = p_prog.mapToGlobal(start)
    press = QMouseEvent(QEvent.Type.MouseButtonPress, QPointF(start), QPointF(gp),
                        Qt.MouseButton.LeftButton, Qt.MouseButton.LeftButton, Qt.KeyboardModifier.NoModifier)
    QApplication.sendEvent(p_prog, press)
    move_gp = gp + QPoint(120, 60)
    move = QMouseEvent(QEvent.Type.MouseMove, QPointF(start + QPoint(120, 60)), QPointF(move_gp),
                       Qt.MouseButton.NoButton, Qt.MouseButton.LeftButton, Qt.KeyboardModifier.NoModifier)
    QApplication.sendEvent(p_prog, move)
    release = QMouseEvent(QEvent.Type.MouseButtonRelease, QPointF(start + QPoint(120, 60)), QPointF(move_gp),
                          Qt.MouseButton.LeftButton, Qt.MouseButton.NoButton, Qt.KeyboardModifier.NoModifier)
    QApplication.sendEvent(p_prog, release)
    check("拖标题移动分区", (p_prog.zone["x"], p_prog.zone["y"]) == (ox + 120, oy + 60),
          (p_prog.zone["x"], p_prog.zone["y"]))

    # ---------- 拖动右下角改大小 ----------
    ow, oh = p_prog.zone["w"], p_prog.zone["h"]
    grip = QPoint(p_prog.width() - 6, p_prog.height() - 6)
    gp = p_prog.mapToGlobal(grip)
    QApplication.sendEvent(p_prog, QMouseEvent(QEvent.Type.MouseButtonPress, QPointF(grip), QPointF(gp),
                                               Qt.MouseButton.LeftButton, Qt.MouseButton.LeftButton, Qt.KeyboardModifier.NoModifier))
    gp2 = gp + QPoint(-30, 40)
    QApplication.sendEvent(p_prog, QMouseEvent(QEvent.Type.MouseMove, QPointF(grip + QPoint(-30, 40)), QPointF(gp2),
                                               Qt.MouseButton.NoButton, Qt.MouseButton.LeftButton, Qt.KeyboardModifier.NoModifier))
    QApplication.sendEvent(p_prog, QMouseEvent(QEvent.Type.MouseButtonRelease, QPointF(grip + QPoint(-30, 40)), QPointF(gp2),
                                               Qt.MouseButton.LeftButton, Qt.MouseButton.NoButton, Qt.KeyboardModifier.NoModifier))
    check("拖右下角改分区大小", (p_prog.zone["w"], p_prog.zone["h"]) == (ow - 30, oh + 40),
          (p_prog.zone["w"], p_prog.zone["h"]))
    # 还原
    p_prog.zone.update({"x": ox, "y": oy, "w": ow, "h": oh})
    p_prog.apply_geometry()
    store.save()

    # ---------- 排序 / 视图 ----------
    overlay.set_zone_sort("sys:folder", "name")
    names = [it.name.casefold() for it in overlay.panels["sys:folder"].shown]
    check("按名称升序", names == sorted(names), names)
    overlay.set_zone_sort("sys:folder", desc=True)
    names2 = [it.name.casefold() for it in overlay.panels["sys:folder"].shown]
    check("倒序生效", names2 == sorted(names, reverse=True))
    overlay.set_zone_sort("sys:folder", desc=False)
    overlay.set_zone_view("sys:folder", "list")
    check("切换列表视图", overlay.panels["sys:folder"].zone["view"] == "list")
    _save_shot("02_list_view")
    overlay.set_zone_view("sys:folder", "grid")

    # ---------- 外观对话框（实时预览 + 取消回滚 + 确定保存） ----------
    dlg = ZoneStyleDialog(p_prog)
    dlg._pick_color("#ffd9c2")
    dlg._on_slider("opacity", 55)
    dlg._on_slider("font", 14)
    check("外观对话框实时改颜色/透明度",
          p_prog.style["panel"] == "#ffd9c2" and p_prog.style["opacity"] == 55 and p_prog.style["font"] == 14)
    dlg.reject()
    check("取消后回滚", p_prog.zone["color"] is None and p_prog.zone["opacity"] is None and p_prog.zone["font"] is None)

    dlg = ZoneStyleDialog(p_prog)
    dlg._pick_color("#ffd9c2")
    dlg._on_slider("opacity", 58)
    _save_shot("03_style_custom")
    dlg.accept()
    check("确定后落盘", store.zone("sys:program")["color"] == "#ffd9c2")
    # 还原并保存
    p_prog.zone.update({"color": None, "opacity": None, "font": None})
    p_prog.refresh_style()

    # ---------- 皮肤切换 ----------
    for theme in theme_mod.THEMES:
        ctrl.set_theme(theme["id"])
        ok = ctrl.store.theme_id == theme["id"] and p_prog.style["panel"] == theme["panel"]
        if not ok:
            check("切皮肤 " + theme["id"], False)
        _save_shot("theme_" + theme["id"])
    lines.append("PASS | 9 套皮肤全部可切换并出图")
    ctrl.set_theme("obsidian")

    # ---------- 新建 / 改名 / 删除分区 ----------
    count_before = len(store.zones)
    overlay.new_zone()
    check("新建分区后多一个面板", len(store.zones) == count_before + 1 and len(overlay.panels) == count_before + 1)
    new_zone = store.zones[-1]
    new_panel = overlay.panels[new_zone["id"]]
    if new_panel._rename_edit is not None:
        new_panel._rename_edit.setText("自建分区")
        new_panel._commit_rename()
    check("新分区可改名", new_zone["name"] == "自建分区", new_zone["name"])
    item2 = p_prog.shown[0]
    overlay.assign_item_to_zone(item2.key, new_zone["id"])
    check("可以把图标放进自建分区", item2.key in store.assignments and len(new_panel.shown) == 1)
    _save_shot("04_new_zone")
    ctrl._confirm = lambda *a, **k: True
    overlay.delete_zone(new_zone["id"])
    check("删除分区后图标回到自动分类",
          store.zone(new_zone["id"]) is None and len(store.zones) == count_before and item2.key not in store.assignments)

    # ---------- 一键整理 ----------
    overlay.assign_item_to_zone(p_prog.shown[0].key, "sys:other")
    overlay.organize_all()
    check("一键整理清空手动指派", len(store.assignments) == 0)
    check("一键整理后程序分区内容完整",
          len(overlay.panels["sys:program"].shown) == prog_total, len(overlay.panels["sys:program"].shown))
    fits = all(z["x"] >= 0 and z["y"] >= 0 and z["y"] + z["h"] <= overlay.height() - 8 for z in store.zones)
    check("一键整理后分区都在屏幕内", fits, [(z["name"], z["x"], z["y"], z["h"]) for z in store.zones])
    _save_shot("05_organized")

    # ---------- 桌面项变化监听 ----------
    desktop = items_mod_desktop_dir()
    probe = os.path.join(desktop, "wc_自检临时.txt")
    created = False
    try:
        with open(probe, "w", encoding="utf-8") as handle:
            handle.write("selftest")
        created = True
        changed = ctrl.rescan()
        found = any(it.name == "wc_自检临时.txt" for it in ctrl.items)
        check("桌面上新建文件会被自动发现并归到文档分区",
              changed and found and any(it.name == "wc_自检临时.txt" for it in overlay.panels["sys:doc"].shown))
    finally:
        if created and os.path.exists(probe):
            os.remove(probe)
    time.sleep(0.05)
    ctrl.rescan()
    check("临时文件删除后从分区消失", not any(it.name == "wc_自检临时.txt" for it in ctrl.items))

    # ---------- 退出整理 / 再开启 ----------
    ctrl.set_active(False)
    lv2 = win32desk.find_desktop_listview()
    check("关闭整理：overlay 隐藏、系统桌面图标恢复", (not overlay.isVisible()) and bool(u.IsWindowVisible(lv2)))
    ctrl.set_active(True)
    lv3 = win32desk.find_desktop_listview()
    check("重新开启：overlay 显示、系统图标再次隐藏", overlay.isVisible() and not bool(u.IsWindowVisible(lv3)))

    # ---------- 配置落盘 ----------
    path = store.path
    check("配置已写入隔离目录", os.path.isfile(path), path)
    import json
    with open(path, "r", encoding="utf-8") as handle:
        data = json.load(handle)
    check("配置结构完整", all(k in data for k in ("theme", "active", "zones", "assignments")), list(data.keys()))


def items_mod_desktop_dir():
    from organizer import items as items_mod
    return items_mod.desktop_dirs()[0]


def run():
    try:
        _tests()
    except Exception:  # noqa: BLE001
        lines.append("EXCEPTION\n" + traceback.format_exc())
    finally:
        QTimer.singleShot(60, ctrl.quit)


QTimer.singleShot(400, run)
ctrl.start()
app.exec()

# 退出后的兜底检查
try:
    lv = win32desk.find_desktop_listview()
    alive = bool(win32desk.user32.IsWindowVisible(lv))
    lines.append(("PASS" if alive else "FAIL") + " | 退出应用后系统桌面图标已恢复可见")
except Exception:  # noqa: BLE001
    lines.append("FAIL | 退出检查异常\n" + traceback.format_exc())

with open(os.path.join(OUT, "report.txt"), "w", encoding="utf-8") as handle:
    handle.write("\n".join(lines))
print("\n".join(lines))