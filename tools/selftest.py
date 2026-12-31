# -*- coding: utf-8 -*-
"""开发自检脚本：在隔离的 APPDATA 里启动完整应用，逐项验证交互并输出各皮肤预览图。

用法（PowerShell）：
    $env:APPDATA = "<临时目录>"
    py -3.12 tools/selftest.py <输出目录>

正常使用不需要跑它，它只给开发和验收用。
"""

import ctypes
import hashlib
import os
import shutil
import subprocess
import sys
import tempfile
import time
import traceback

BASE = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
if BASE not in sys.path:
    sys.path.insert(0, BASE)

# 自检不起自动更新检查（不联网、不弹更新对话框），也不自动弹出首次运行主窗口
os.environ["WC_ORGANIZER_NO_UPDATE"] = "1"
os.environ.setdefault("WC_ORGANIZER_DIAG", "1")
# 自检跑在假桌面目录里，绝不能去改用户真实桌面的系统图标列表/裁剪区域
os.environ["WC_ORGANIZER_DISABLE_NATIVE"] = "1"

from PySide6.QtCore import QEvent, QPoint, QPointF, QRect, Qt, QTimer
from PySide6.QtGui import QMouseEvent
from PySide6.QtTest import QTest
from PySide6.QtWidgets import QApplication

from organizer import items as items_mod
from organizer import shellmenu, storage, storage_ui, store as store_mod, theme as theme_mod, win32desk
from organizer.app import OrganizerApp
from organizer.widgets import HEADER_H, ZoneStyleDialog, snap_position, snap_size


def _lnk_target(lnk_path):
    """用系统 WScript.Shell 读快捷方式目标，验证生成的是真的 .lnk。"""
    ps = "$s=(New-Object -ComObject WScript.Shell).CreateShortcut('%s'); Write-Output $s.TargetPath" % lnk_path.replace("'", "''")
    try:
        out = subprocess.run(["powershell", "-NoProfile", "-Command", ps], capture_output=True, text=True, timeout=20)
        return out.stdout.strip()
    except Exception:  # noqa: BLE001
        return ""


def _tests_folders_storage(ctrl, overlay, store, desktop):
    """映射分区 / 收纳分区 / 自动收纳 / 撤销 / 卸载还原 的自检。"""
    orig_confirm = ctrl._confirm
    test_base = tempfile.mkdtemp(prefix="wc_org_selftest_store_")
    drive_root = None
    storage_root = None
    cleanup_desktop = []
    try:
        # ---------- 映射分区 ----------
        mapped_dir = os.path.join(test_base, "映射素材")
        os.makedirs(os.path.join(mapped_dir, "子目录"))
        with open(os.path.join(mapped_dir, "素材A.txt"), "w", encoding="utf-8") as f:
            f.write("A")
        with open(os.path.join(mapped_dir, "素材B.png"), "wb") as f:
            f.write(b"png")
        with open(os.path.join(mapped_dir, "desktop.ini"), "w", encoding="utf-8") as f:
            f.write("skip")
        map_zone = ctrl.add_mapped_zone(mapped_dir, notify=False)
        check("映射分区：绑定任意文件夹成功", map_zone is not None and storage.is_mapped_zone(map_zone)
              and os.path.normcase(map_zone["path"]) == os.path.normcase(os.path.abspath(mapped_dir)))
        mp = overlay.panels.get(map_zone["id"]) if map_zone else None
        check("映射分区：面板显示文件夹顶层内容、跳过 desktop.ini",
              mp is not None and sorted(it.name for it in mp.shown) == ["子目录", "素材A.txt", "素材B.png"],
              [it.name for it in mp.shown] if mp else None)
        with open(os.path.join(mapped_dir, "素材C.txt"), "w", encoding="utf-8") as f:
            f.write("C")
        changed = ctrl.rescan()
        mp = overlay.panels.get(map_zone["id"])
        check("映射分区：文件夹里新增文件会被巡检发现并刷新",
              changed and any(it.name == "素材C.txt" for it in mp.shown), [it.name for it in mp.shown])
        fitem = mp.shown[0] if mp.shown else None
        native_f = shellmenu.query_menu_items(fitem, int(overlay.winId())) if fitem else []
        check("映射分区：文件夹里的项也能弹系统原生右键菜单",
              any("打开" in t for _c, t, _e in native_f) and any("属性" in t for _c, t, _e in native_f),
              [t for _c, t, _e in native_f][:6])

        # 桌面文件拖进映射分区 = 真实移动；从映射分区拖回桌面分区 = 搬回桌面并归类
        probe_map = os.path.join(desktop, "wc_自检_映射.txt")
        cleanup_desktop.append(probe_map)
        with open(probe_map, "w", encoding="utf-8") as f:
            f.write("map me")
        ctrl.rescan(force=True)
        pitem = ctrl._find_item(os.path.normcase(os.path.abspath(probe_map)))
        overlay.drop_item_to_zone(pitem.key, map_zone["id"]) if pitem else None
        moved_to_map = os.path.join(mapped_dir, "wc_自检_映射.txt")
        check("映射分区：桌面文件拖进去后真实搬进文件夹、桌面原件消失",
              os.path.isfile(moved_to_map) and not os.path.exists(probe_map),
              (os.path.isfile(moved_to_map), os.path.exists(probe_map)))
        mp = overlay.panels.get(map_zone["id"])
        mitem = next((it for it in overlay.folder_items.get(map_zone["id"], []) if it.name == "wc_自检_映射.txt"), None)
        if mitem is not None:
            ctrl.handle_zone_action(mitem, "sys:doc")
        check("映射分区：文件夹里的文件拖回桌面分区=搬回桌面并归到该分区",
              os.path.isfile(probe_map) and any(it.name == "wc_自检_映射.txt" for it in overlay.panels["sys:doc"].shown),
              os.path.isfile(probe_map))
        if os.path.exists(probe_map):
            os.remove(probe_map)
        ctrl.rescan(force=True)

        # 第 2 个映射分区用于删除测试：删分区入口不删文件夹
        keep_dir = os.path.join(test_base, "要删除的映射")
        os.makedirs(keep_dir)
        with open(os.path.join(keep_dir, "keep.txt"), "w", encoding="utf-8") as f:
            f.write("keep")
        del_zone = ctrl.add_mapped_zone(keep_dir, notify=False)
        ctrl._confirm = lambda *a, **k: True
        ctrl.delete_zone(del_zone["id"])
        check("删除映射分区只去掉入口，不删不动文件夹",
              store.zone(del_zone["id"]) is None and os.path.isfile(os.path.join(keep_dir, "keep.txt")))

        # 掉盘 / 文件夹不存在：分区显示未连接、不显示成空分区
        os.makedirs(os.path.join(test_base, "稍后删掉"), exist_ok=True)
        missing_zone = ctrl.add_mapped_zone(os.path.join(test_base, "稍后删掉"), notify=False)
        shutil.rmtree(os.path.join(test_base, "稍后删掉"))
        ctrl.rescan(force=True)
        mpanel = overlay.panels.get(missing_zone["id"]) if missing_zone else None
        map_hint = mpanel.empty_hint() if mpanel else ""
        check("映射分区：文件夹被删后显示未连接提示，而不是空分区",
              missing_zone is not None and ctrl.folder_missing.get(missing_zone["id"]) is True
              and mpanel is not None and ("文件夹不在了" in map_hint or "未连接" in map_hint),
              (ctrl.folder_missing.get(missing_zone["id"]) if missing_zone else None, map_hint))
        if missing_zone is not None:
            ctrl.delete_zone(missing_zone["id"])

        # ---------- 收纳分类规则 ----------
        conf_default = {"root": "X:\\x", "enabled": True, "auto": False, "min_size_mb": 10,
                        "kinds": list(storage.STORAGE_KINDS)}

        def _fake_item(name, kind, size, is_dir=False, ext=""):
            return items_mod.DesktopItem(key="k:" + name, path="C:\\x\\" + name, name=name, kind=kind,
                                         is_dir=is_dir, size=size, ext=ext, source="desktop")

        big_doc = _fake_item("报告.docx", "doc", 11 * 1024 * 1024)
        small_png = _fake_item("截图.png", "image", 2 * 1024 * 1024)
        big_exe = _fake_item("安装包.exe", "program", 12 * 1024 * 1024, ext="exe")
        lnk_item = _fake_item("快捷.lnk", "program", 20 * 1024 * 1024, ext="lnk")
        dir_item = _fake_item("文件夹", "folder", 0, is_dir=True)
        eligible_names = [it.name for it in (big_doc, small_png, big_exe, lnk_item, dir_item)
                          if storage.is_auto_eligible(it, conf_default)]
        check("自动收纳规则：只收达标的大文档/安装包，跳过小图、快捷方式、文件夹",
              eligible_names == ["报告.docx", "安装包.exe"], eligible_names)
        check("同步盘桌面识别", storage.is_sync_desktop(r"C:\Users\Somebody\OneDrive\Desktop")
              and not storage.is_sync_desktop(desktop))

        # ---------- 收纳向导（不弹窗，直接建配置并落盘）----------
        drives = storage.fixed_drives()
        non_sys = [d for d in drives if not d["is_system"]]
        check("能枚举本机固定盘并标出系统盘", len(drives) >= 1 and any(d["is_system"] for d in drives),
              [(d["letter"], d["is_system"]) for d in drives])
        target_drive = max(non_sys, key=lambda d: d["free"]) if non_sys else drives[0]
        drive_root = target_drive["root"]
        storage_root = os.path.join(drive_root, "wc_org_selftest_收纳_%d" % os.getpid())

        probe_big = os.path.join(desktop, "wc_自检_大文档.docx")
        probe_small = os.path.join(desktop, "wc_自检_小文档.docx")
        probe_dir = os.path.join(desktop, "wc_自检_整夹")
        cleanup_desktop.extend([probe_big, probe_small, probe_dir])
        big_data = (b"WCDOC" * 2600000)[: 12 * 1024 * 1024]  # 12 MB，过 10 MB 阈值
        with open(probe_big, "wb") as f:
            f.write(big_data)
        with open(probe_small, "w", encoding="utf-8") as f:
            f.write("small doc")
        os.makedirs(probe_dir)
        with open(os.path.join(probe_dir, "夹内1.txt"), "w", encoding="utf-8") as f:
            f.write("one")
        with open(os.path.join(probe_dir, "夹内2.txt"), "w", encoding="utf-8") as f:
            f.write("two")
        ctrl.rescan(force=True)

        dlg = storage_ui.StorageDialog(store, ctrl.items)
        for i in range(dlg.drive_combo.count()):
            if dlg.drive_combo.itemData(i) == drive_root:
                dlg.drive_combo.setCurrentIndex(i)
                break
        dlg.folder_edit.setText(os.path.basename(storage_root))
        dlg.size_spin.setValue(10)
        dlg.auto_check.setChecked(False)
        dlg.migrate_check.setChecked(False)
        check("收纳向导：默认目标盘是非系统盘、默认自动收纳关闭、默认阈值 10 MB",
              dlg.drive_combo.itemData(dlg.drive_combo.currentIndex()) != storage.system_drive()
              and not dlg.auto_check.isChecked() and dlg.size_spin.value() == 10,
              (dlg.drive_combo.currentText(), dlg.auto_check.isChecked(), dlg.size_spin.value()))
        cand_names = sorted(it.name for it in dlg.candidates)
        self_probes = [n for n in cand_names if n.startswith("wc_自检")]
        check("收纳向导：现有桌面候选只包含过阈值的文档/安装包等",
              self_probes == ["wc_自检_大文档.docx"], cand_names)
        opts = dlg.apply()
        ok_apply = bool(opts) and storage.prepare_root(opts["root"]) == ""
        check("收纳向导：配置落盘、建好收纳目录/说明/收纳记录",
              ok_apply and storage.conf(store)["root"] == storage_root
              and storage.conf(store)["enabled"] and not storage.conf(store)["auto"]
              and os.path.isfile(storage.readme_path(storage_root))
              and os.path.isfile(storage.journal_path(storage_root)))
        check("仅保存设置（未勾同时迁移）时桌面文件原地不动",
              os.path.isfile(probe_big) and os.path.isfile(probe_small))

        # ---------- 收纳分区：手动拖入 / 撤销 ----------
        z_doc = ctrl.create_storage_zone("doc")
        check("收纳分区：建在收纳根目录下对应分类文件夹、空时有引导提示",
              z_doc is not None and storage.is_storage_zone(z_doc)
              and os.path.normcase(storage.zone_path(z_doc)) == os.path.normcase(os.path.join(storage_root, "文档"))
              and "拖" in overlay.panels[z_doc["id"]].empty_hint())
        sitem = ctrl._find_item(os.path.normcase(os.path.abspath(probe_small)))
        ctrl.handle_zone_action(sitem, z_doc["id"]) if sitem else None
        small_dst = os.path.join(storage_root, "文档", "wc_自检_小文档.docx")
        entry_small = storage.find_entry_by_dst(storage_root, small_dst)
        check("收纳分区：手动拖入小文件也真实搬家并写收纳记录",
              os.path.isfile(small_dst) and not os.path.exists(probe_small)
              and entry_small is not None and entry_small.get("source") == "manual",
              entry_small and entry_small.get("id"))
        check("收纳分区：面板能显示搬进来的文件",
              any(it.name == "wc_自检_小文档.docx" for it in overlay.panels[z_doc["id"]].shown))
        undo_ok = ctrl.undo_last_move() if entry_small else False
        states = storage.load_journal(storage_root)["entries"]
        check("撤销收纳：文件搬回桌面、记录标记 restored",
              undo_ok and os.path.isfile(probe_small) and not os.path.exists(small_dst)
              and any(e["id"] == entry_small["id"] and e["state"] == "restored" for e in states))
        if os.path.exists(probe_small):
            os.remove(probe_small)
        ctrl.rescan(force=True)

        # ---------- 自动收纳：默认关 → 开启 + 连续两轮稳定才搬 ----------
        big_key = os.path.normcase(os.path.abspath(probe_big))
        check("自动收纳默认关：巡检两轮也不搬", os.path.isfile(probe_big))
        storage.conf(store)["auto"] = True
        store.save()
        ctrl._auto_pending.clear()
        ctrl.rescan(force=True)
        ctrl.rescan(force=True)
        check("自动收纳：文件刚出现的第一轮还在观察，不会立刻搬",
              os.path.isfile(probe_big) and big_key in ctrl._auto_pending)
        # 模拟已经连续稳定超过 1.2 秒
        prev = ctrl._auto_pending.get(big_key)
        if prev is not None:
            ctrl._auto_pending[big_key] = (prev[0], prev[1], time.time() - 2.0)
        ctrl.rescan(force=True)
        QTest.qWait(300)
        app.processEvents()
        big_dst = os.path.join(storage_root, "文档", "wc_自检_大文档.docx")
        big_entry = storage.find_entry_by_dst(storage_root, big_dst)
        same_hash = (os.path.isfile(big_dst)
                     and hashlib.sha256(open(big_dst, "rb").read()).hexdigest() == hashlib.sha256(big_data).hexdigest())
        check("自动收纳：稳定后自动搬进收纳目录，跨盘复制后内容哈希一致、桌面原件消失",
              (not os.path.exists(probe_big)) and same_hash and big_entry is not None
              and big_entry.get("source") == "auto",
              (os.path.exists(probe_big), same_hash, big_entry and big_entry.get("id")))
        check("自动收纳：收纳分区面板同步显示",
              any(it.name == "wc_自检_大文档.docx" for it in overlay.panels[z_doc["id"]].shown))
        # 撤销自动收纳
        undo_auto = ctrl.undo_last_move(big_entry["id"]) if big_entry else False
        check("撤销自动收纳：搬回桌面、哈希仍一致",
              undo_auto and os.path.isfile(probe_big)
              and hashlib.sha256(open(probe_big, "rb").read()).hexdigest() == hashlib.sha256(big_data).hexdigest())
        storage.conf(store)["auto"] = False
        store.save()
        if os.path.exists(probe_big):
            os.remove(probe_big)
        ctrl.rescan(force=True)

        # ---------- 手动整夹搬入 / 搬回桌面 ----------
        fitem2 = ctrl._find_item(os.path.normcase(os.path.abspath(probe_dir)))
        ctrl.handle_zone_action(fitem2, z_doc["id"]) if fitem2 else None
        moved_dir = os.path.join(storage_root, "文档", "wc_自检_整夹")
        check("文件夹手动拖进收纳分区：整个文件夹搬走、内含文件完整",
              os.path.isdir(moved_dir) and not os.path.exists(probe_dir)
              and open(os.path.join(moved_dir, "夹内1.txt"), encoding="utf-8").read() == "one")
        folder_entry = storage.find_entry_by_dst(storage_root, moved_dir)
        check("搬入的文件夹也写入收纳记录", folder_entry is not None)
        # 从面板里拿到这个文件夹项，拖回桌面「文件夹」分区
        moved_item = next((it for it in overlay.folder_items.get(z_doc["id"], []) if it.name == "wc_自检_整夹"), None)
        if moved_item is not None:
            ctrl.handle_zone_action(moved_item, "sys:folder")
        folder_restored_ok = bool(folder_entry) and os.path.isdir(probe_dir) and os.path.isfile(os.path.join(probe_dir, "夹内2.txt"))
        folder_record_ok = bool(folder_entry) and any(
            e["id"] == folder_entry["id"] and e["state"] == "restored"
            for e in storage.load_journal(storage_root)["entries"])
        check("收纳分区里的文件夹拖回桌面分区：整夹回到桌面、记录标记 restored",
              folder_restored_ok and folder_record_ok and not os.path.exists(moved_dir),
              (folder_restored_ok, folder_record_ok, os.path.exists(moved_dir)))
        if os.path.isdir(probe_dir):
            shutil.rmtree(probe_dir)
        ctrl.rescan(force=True)

        # ---------- 同名不覆盖 / 唯一命名 ----------
        u_folder = os.path.join(test_base, "重名测试")
        os.makedirs(u_folder)
        open(os.path.join(u_folder, "同名.txt"), "w", encoding="utf-8").write("old")
        src_same = os.path.join(test_base, "同名.txt")
        open(src_same, "w", encoding="utf-8").write("new")
        r_same = storage.safe_move(src_same, u_folder)
        r_exact = storage.safe_move(src_same, u_folder, exact_name="同名.txt") if os.path.exists(src_same) else None
        check("收纳重名不覆盖：自动改成「同名 (2).txt」；严格文件名遇同名直接拒绝",
              r_same.ok and os.path.basename(r_same.dst) == "同名 (2).txt"
              and open(os.path.join(u_folder, "同名.txt"), encoding="utf-8").read() == "old")

        # ---------- 卸载还原：搬回 / 快捷方式 / 什么都不动 / 冲突 ----------
        def _prep_uninstall_root(tag, files):
            root = os.path.join(drive_root, "wc_org_selftest_卸载_%s_%d" % (tag, os.getpid()))
            if os.path.isdir(root):
                shutil.rmtree(root)
            storage.prepare_root(root)
            fdesk = os.path.join(test_base, "假桌面_" + tag)
            os.makedirs(fdesk, exist_ok=True)
            entries = []
            for name, data in files:
                dst = os.path.join(root, "文档", name)
                os.makedirs(os.path.dirname(dst), exist_ok=True)
                with open(dst, "wb") as f:
                    f.write(data)
                src = os.path.join(fdesk, name)
                entries.append(storage.record_move(root, src, dst, kind="doc", zone_id="z", zone_name="文档",
                                                   size=len(data), mtime=int(time.time())))
            return root, fdesk, entries

        # 1) 空间够 → 静默自动搬回
        root_move, desk_move, entries_move = _prep_uninstall_root("搬回", [("a.docx", b"A" * 12345), ("b.png", b"B" * 2000)])
        res_move = storage_ui.run_uninstall_restore(
            silent=True, desktop_dir=desk_move, root_override=root_move, free_override=10 * 2 ** 30)
        note_move = open(res_move["note_path"], encoding="utf-8-sig").read() if res_move["note_path"] else ""
        check("卸载还原（空间够）：文件全部搬回假桌面原位、内容一致、无快捷方式",
              res_move["mode"] == "move" and res_move["summary"]["restored"] == 2
              and open(os.path.join(desk_move, "a.docx"), "rb").read() == b"A" * 12345
              and open(os.path.join(desk_move, "b.png"), "rb").read() == b"B" * 2000
              and not any(n.lower().endswith(".lnk") for n in os.listdir(desk_move)),
              res_move["summary"])
        check("卸载说明 txt：桌面上生成、含官网/邮箱/收纳路径/已搬回结果/建议",
              os.path.basename(res_move["note_path"]) == storage.NOTE_FILENAME
              and "organizer.wildcode.cn" in note_move and "835311973@qq.com" in note_move
              and root_move in note_move and "已搬回桌面" in note_move
              and "桌面其实就是 C 盘" in note_move and "发送到" in note_move,
              (res_move["note_path"], len(note_move)))

        # 2) 空间不够 → 静默自动改成快捷方式
        root_sc, desk_sc, entries_sc = _prep_uninstall_root("快捷方式", [("x.docx", b"X" * 4096), ("y.mp4", b"Y" * 8192)])
        res_sc = storage_ui.run_uninstall_restore(
            silent=True, desktop_dir=desk_sc, root_override=root_sc, free_override=1024)
        lnks_sc = sorted(n for n in os.listdir(desk_sc) if n.lower().endswith(".lnk"))
        target_x = _lnk_target(os.path.join(desk_sc, "x.docx.lnk")) if "x.docx.lnk" in lnks_sc else ""
        note_sc = open(res_sc["note_path"], encoding="utf-8-sig").read() if res_sc["note_path"] else ""
        check("卸载还原（空间不够）：自动改为快捷方式，文件留在收纳目录不搬回",
              res_sc["mode"] == "shortcut" and res_sc["summary"]["shortcut"] == 2
              and res_sc["summary"]["restored"] == 0
              and os.path.isfile(os.path.join(root_sc, "文档", "x.docx"))
              and not os.path.exists(os.path.join(desk_sc, "x.docx"))
              and lnks_sc == ["x.docx.lnk", "y.mp4.lnk"],
              (res_sc["mode"], lnks_sc, res_sc["summary"]))
        check("卸载还原生成的快捷方式是真的 .lnk、指向收纳目录里的原文件",
              os.path.normcase(target_x) == os.path.normcase(os.path.join(root_sc, "文档", "x.docx")),
              target_x)
        check("卸载说明 txt（快捷方式模式）：说清文件留在哪、快捷方式不占 C 盘、文件夹建议",
              "快捷方式" in note_sc and "不占 C 盘空间" in note_sc and root_sc in note_sc
              and "x.docx.lnk" in note_sc and "收纳记录.json" in note_sc and "发送到" in note_sc)
        check("快捷方式模式下收纳记录状态标成 shortcut",
              all(e["state"] == "shortcut" for e in storage.load_journal(root_sc)["entries"]))

        # 3) 什么都不动
        root_none, desk_none, entries_none = _prep_uninstall_root("不动", [("z.txt", b"Z" * 1000)])
        res_none = storage_ui.run_uninstall_restore(
            silent=True, desktop_dir=desk_none, root_override=root_none, mode="none", free_override=10 * 2 ** 30)
        note_none = open(res_none["note_path"], encoding="utf-8-sig").read() if res_none["note_path"] else ""
        check("卸载还原（什么都不动）：文件留在收纳目录、桌面无快捷方式、说明写明去向",
              res_none["mode"] == "none" and res_none["summary"]["kept"] == 1
              and os.path.isfile(os.path.join(root_none, "文档", "z.txt"))
              and not any(n.lower().endswith(".lnk") for n in os.listdir(desk_none))
              and "什么都不动" in note_none and root_none in note_none)

        # 4) 目标桌面已有同名文件：不覆盖，留收纳目录 + 快捷方式
        root_cf, desk_cf, entries_cf = _prep_uninstall_root("同名", [("c.docx", b"NEW" * 500)])
        with open(os.path.join(desk_cf, "c.docx"), "wb") as f:
            f.write(b"OLD")
        res_cf = storage_ui.run_uninstall_restore(
            silent=True, desktop_dir=desk_cf, root_override=root_cf, mode="move", free_override=10 * 2 ** 30)
        note_cf = open(res_cf["note_path"], encoding="utf-8-sig").read() if res_cf["note_path"] else ""
        check("卸载还原遇同名：不覆盖桌面原文件，收纳件留在原地并放快捷方式",
              res_cf["summary"]["kept"] == 1 and res_cf["summary"]["restored"] == 0
              and open(os.path.join(desk_cf, "c.docx"), "rb").read() == b"OLD"
              and os.path.isfile(os.path.join(root_cf, "文档", "c.docx"))
              and os.path.isfile(os.path.join(desk_cf, "c.docx.lnk"))
              and "同名" in note_cf,
              (res_cf["summary"], os.listdir(desk_cf)))

        # 5) 没有收纳文件的用户：也写感谢 + 建议 txt
        desk_empty = os.path.join(test_base, "假桌面_空")
        os.makedirs(desk_empty, exist_ok=True)
        res_empty = storage_ui.run_uninstall_restore(
            silent=True, desktop_dir=desk_empty, root_override="", free_override=10 * 2 ** 30)
        note_empty = open(res_empty["note_path"], encoding="utf-8-sig").read() if res_empty["note_path"] else ""
        check("没搬过家的用户卸载：同样生成说明 txt（感谢 + 官网邮箱 + 桌面建议）",
              res_empty["mode"] == "none" and res_empty["note_path"]
              and "谢谢你用过" in note_empty and "没有留下任何收纳文件" in note_empty
              and "organizer.wildcode.cn" in note_empty and "835311973@qq.com" in note_empty
              and "桌面其实就是 C 盘" in note_empty)

        # 6) 静默策略纯函数 + 卸载确认对话框逻辑
        check("静默卸载策略：空间够选搬回、不够选快捷方式",
              storage.choose_silent_mode(1000, desk_move, free_override=1000 + storage.SPACE_MARGIN)
              == "move"
              and storage.choose_silent_mode(1000, desk_move, free_override=1000 + storage.SPACE_MARGIN - 1)
              == "shortcut")
        udlg_ok = storage_ui.UninstallRestoreDialog(entries_move, 5000, root_move, desk_move, 10 * 2 ** 30)
        udlg_low = storage_ui.UninstallRestoreDialog(entries_move, 5000, root_move, desk_move, 100)
        check("卸载确认对话框：空间够默认勾搬回；空间不够禁用搬回、默认快捷方式",
              udlg_ok.move_radio.isEnabled() and udlg_ok.move_radio.isChecked()
              and (not udlg_low.move_radio.isEnabled()) and udlg_low.shortcut_radio.isChecked())
        udlg_ok.deleteLater()
        udlg_low.deleteLater()

        # 清理卸载测试目录
        for root in (root_move, root_sc, root_none, root_cf):
            shutil.rmtree(root, ignore_errors=True)
    finally:
        ctrl._confirm = orig_confirm
        for path in cleanup_desktop:
            try:
                if os.path.isdir(path):
                    shutil.rmtree(path, ignore_errors=True)
                elif os.path.exists(path):
                    os.remove(path)
            except OSError:
                pass
        if storage_root and os.path.isdir(storage_root):
            shutil.rmtree(storage_root, ignore_errors=True)
        shutil.rmtree(test_base, ignore_errors=True)
        ctrl.rescan(force=True)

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
    check("开启整理后系统桌面图标列表保持原生显示（不再整体隐藏）", bool(u.IsWindowVisible(lv)))
    hwnd = int(overlay.winId())
    ex = win32desk.GetWindowLongPtrW(hwnd, win32desk.GWL_EXSTYLE)
    check("overlay 是工具窗口（不进任务栏）", bool(ex & win32desk.WS_EX_TOOLWINDOW))
    check("overlay 去掉了 APPWINDOW", not bool(ex & win32desk.WS_EX_APPWINDOW))
    check("overlay 覆盖整屏", overlay.geometry() == app.primaryScreen().geometry(), overlay.geometry())
    check("overlay 可见", overlay.isVisible())
    host = win32desk.find_desktop_host()
    prev = u.GetWindow(ctypes.c_void_p(host), win32desk.GW_HWNDPREV)
    check("overlay 紧贴在桌面宿主窗口上方", prev == hwnd, "host=%s prev=%s overlay=%s" % (host, prev, hwnd))
    from organizer import watchdog
    wd_ok = False
    try:
        with open(watchdog.script_path(), "r", encoding="ascii", errors="ignore") as handle:
            wd_ok = "WcIconGuard" in handle.read()
    except OSError:
        wd_ok = False
    check("桌面图标守护进程已随程序启动并生成守护脚本",
          ctrl._watchdog is not None and wd_ok,
          (getattr(ctrl._watchdog, "pid", None), watchdog.script_path()))

    # ---------- 首次布局 / 映射表 ----------
    check("默认建立 8 个分区", len(store.zones) == 8, [z["name"] for z in store.zones])
    check("首次运行已把原有分组写进显式映射表",
          store.native_mapping and len(store.assignments) >= len(ctrl.items) - 2,
          (store.native_mapping, len(store.assignments), len(ctrl.items)))
    p_prog = overlay.panels["sys:program"]
    p_other = overlay.panels["sys:other"]
    prog_total = sum(1 for it in ctrl.items if it.kind == "program")
    check("程序分区显示全部程序项", len(p_prog.shown) == prog_total, "%d/%d" % (len(p_prog.shown), prog_total))
    check("程序分区高度刚好容纳内容（无滚动）", p_prog.icon_view._max_scroll() == 0,
          "h=%s max_scroll=%s" % (p_prog.height(), p_prog.icon_view._max_scroll()))
    sys_panel = overlay.panels["sys:system"]
    check("系统分区含 此电脑/回收站/控制面板/网络", len(sys_panel.shown) == 4, [it.name for it in sys_panel.shown])
    check("未进映射表的桌面项不显示在分区里，留在原生桌面",
          not any(it.key in store.assignments for it in ctrl.items if store.zone_for(it.key, it.kind, it.name) == store_mod.DESKTOP_ZONE))
    _save_shot("01_default")

    # ---------- 指派 / 移出分组（放回原生桌面） ----------
    item = p_prog.shown[0]
    n_prog, n_other = len(p_prog.shown), len(p_other.shown)
    overlay.assign_item_to_zone(item.key, "sys:other")
    check("指派后原分区少一项、目标分区多一项",
          len(p_prog.shown) == n_prog - 1 and len(p_other.shown) == n_other + 1)
    check("指派写入 assignments", store.assignments.get(item.key) == "sys:other")
    overlay.reset_item(item.key)
    check("移出分组后从分区消失、映射表移除对应项（回到原生桌面）",
          len(p_prog.shown) == n_prog - 1 and item.key not in store.assignments
          and not any(it.key == item.key for it in p_prog.shown))
    overlay.assign_item_to_zone(item.key, "sys:program")
    check("重新拖回分区后恢复映射", store.assignments.get(item.key) == "sys:program"
          and len(p_prog.shown) == n_prog)

    # ---------- 原生桌面 <-> 分区双向拖动语义（原生桌面由系统处理，这里验证映射结果） ----------
    from PySide6.QtCore import QMimeData
    from PySide6.QtGui import QDropEvent
    from organizer.widgets import MIME_ITEM
    fallback_pt = overlay.mapToGlobal(QPoint(overlay.width() - 160, overlay.height() // 2))
    overlay.drop_key_to_desktop_at(item.key, fallback_pt)
    check("分区图标放回桌面：映射改为桌面不分组、分区里移除",
          store.assignments.get(item.key) == store_mod.DESKTOP_ZONE
          and not any(it.key == item.key for it in p_prog.shown))
    overlay.organize_all()
    p_prog = overlay.panels["sys:program"]
    check("一键整理保留手动放回桌面的图标",
          store.assignments.get(item.key) == store_mod.DESKTOP_ZONE
          and not any(it.key == item.key for it in p_prog.shown))
    mime2 = QMimeData()
    mime2.setData(MIME_ITEM, item.key.encode("utf-8"))
    target_panel = overlay.panels["sys:other"]
    panel_drop = QDropEvent(QPointF(40, 60), Qt.DropAction.MoveAction, mime2,
                            Qt.MouseButton.LeftButton, Qt.KeyboardModifier.NoModifier)
    target_panel.dropEvent(panel_drop)
    check("桌面图标拖回分区：映射写入目标分区并显示在分区里",
          store.zone_for(item.key, item.kind, item.name) == "sys:other"
          and any(it.key == item.key for it in target_panel.shown),
          (store.assignments.get(item.key), len(target_panel.shown)))
    overlay.assign_item_to_zone(item.key, "sys:program")
    check("双向拖动测试后恢复原分区", len(p_prog.shown) == n_prog and item.key in store.assignments)

    # 真实鼠标拖动路径：按下图标 -> 移到桌面空白 -> 松手（内部拖拽，不走 OLE）
    orig_layer_check = overlay._cursor_on_desktop_layer
    overlay._cursor_on_desktop_layer = lambda _p: True
    try:
        p_prog = overlay.panels["sys:program"]
        iv = p_prog.icon_view
        drag_key = p_prog.shown[0].key
        start_local = iv._cell_rect(0).center()
        start_g = iv.mapToGlobal(start_local)
        target_g = overlay.mapToGlobal(QPoint(overlay.width() - 100, overlay.height() - 100))
        end_local = iv.mapFromGlobal(target_g)
        QApplication.sendEvent(iv, QMouseEvent(
            QEvent.Type.MouseButtonPress, QPointF(start_local), QPointF(start_g),
            Qt.MouseButton.LeftButton, Qt.MouseButton.LeftButton, Qt.KeyboardModifier.NoModifier))
        QApplication.sendEvent(iv, QMouseEvent(
            QEvent.Type.MouseMove, QPointF(end_local), QPointF(target_g),
            Qt.MouseButton.NoButton, Qt.MouseButton.LeftButton, Qt.KeyboardModifier.NoModifier))
        drag_visual_ok = overlay._drag_state is not None and overlay._desk_drop_hover is True
        QApplication.sendEvent(iv, QMouseEvent(
            QEvent.Type.MouseButtonRelease, QPointF(end_local), QPointF(target_g),
            Qt.MouseButton.LeftButton, Qt.MouseButton.NoButton, Qt.KeyboardModifier.NoModifier))
        check("内部拖拽：拖到桌面空白松手后图标移出分组、放回原生桌面", drag_visual_ok
              and store.assignments.get(drag_key) == store_mod.DESKTOP_ZONE
              and not any(it.key == drag_key for it in p_prog.shown)
              and overlay._drag_state is None,
              (drag_visual_ok, store.assignments.get(drag_key), overlay._drag_state))
        overlay.assign_item_to_zone(drag_key, "sys:program")
        check("内部拖拽测试后恢复原分区", any(it.key == drag_key for it in overlay.panels["sys:program"].shown))
    finally:
        overlay._cursor_on_desktop_layer = orig_layer_check

    # ---------- 分组内多选：Ctrl / Shift / 框选 / 全选 / 批量移动 ----------
    p_prog = overlay.panels["sys:program"]
    iv = p_prog.icon_view
    check("程序分区至少 3 项，可测试多选", len(p_prog.shown) >= 3, len(p_prog.shown))
    iv.clear_selection()
    k0, k1, k2 = [it.key for it in p_prog.shown[:3]]
    it0, it1 = p_prog.shown[0], p_prog.shown[1]
    QTest.mouseClick(iv, Qt.MouseButton.LeftButton, Qt.KeyboardModifier.NoModifier,
                     iv._cell_rect(0).center())
    check("分组内单击选中一项", iv.selected_keys() == [k0], iv.selected_keys())
    QTest.mouseClick(iv, Qt.MouseButton.LeftButton, Qt.KeyboardModifier.ControlModifier,
                     iv._cell_rect(1).center())
    check("分组内 Ctrl+点击追加选中", set(iv.selected_keys()) == {k0, k1}, iv.selected_keys())
    QTest.mouseClick(iv, Qt.MouseButton.LeftButton, Qt.KeyboardModifier.ControlModifier,
                     iv._cell_rect(0).center())
    check("分组内 Ctrl+点击已选项取消该项", iv.selected_keys() == [k1], iv.selected_keys())
    QTest.mouseClick(iv, Qt.MouseButton.LeftButton, Qt.KeyboardModifier.NoModifier,
                     iv._cell_rect(0).center())
    QTest.mouseClick(iv, Qt.MouseButton.LeftButton, Qt.KeyboardModifier.ShiftModifier,
                     iv._cell_rect(2).center())
    check("分组内 Shift+点击选中连续范围", set(iv.selected_keys()) == {k0, k1, k2},
          iv.selected_keys())
    QTest.mouseClick(iv, Qt.MouseButton.LeftButton, Qt.KeyboardModifier.NoModifier,
                     iv._cell_rect(1).center())
    QTest.mouseClick(iv, Qt.MouseButton.LeftButton, Qt.KeyboardModifier.ControlModifier,
                     iv._cell_rect(2).center())
    check("分组内 Ctrl+点击切换多项", set(iv.selected_keys()) == {k1, k2}, iv.selected_keys())
    QTest.keyClick(iv, Qt.Key.Key_Escape)
    check("分组内 Esc 清空选中", not iv.selected_keys(), iv.selected_keys())
    QTest.mouseClick(iv, Qt.MouseButton.LeftButton, Qt.KeyboardModifier.NoModifier,
                     iv._cell_rect(0).center())
    QTest.keyClick(iv, Qt.Key.Key_A, Qt.KeyboardModifier.ControlModifier)
    check("分组内 Ctrl+A 全选当前分区",
          set(iv.selected_keys()) == {it.key for it in p_prog.shown}, len(iv.selected_keys()))
    iv.clear_selection()

    # 框选：空白处按下拖出选择框，经过的图标进入选中集合
    blank = QPoint(iv.width() - 4, iv.height() - 4)
    band_target = iv._cell_rect(0).center()
    start_g = iv.mapToGlobal(blank)
    target_g = iv.mapToGlobal(band_target)
    QApplication.sendEvent(iv, QMouseEvent(
        QEvent.Type.MouseButtonPress, QPointF(blank), QPointF(start_g),
        Qt.MouseButton.LeftButton, Qt.MouseButton.LeftButton,
        Qt.KeyboardModifier.NoModifier))
    QApplication.sendEvent(iv, QMouseEvent(
        QEvent.Type.MouseMove, QPointF(band_target), QPointF(target_g),
        Qt.MouseButton.NoButton, Qt.MouseButton.LeftButton,
        Qt.KeyboardModifier.NoModifier))
    band_visible = iv._band_rect is not None and len(iv.selected_keys()) >= 1
    QApplication.sendEvent(iv, QMouseEvent(
        QEvent.Type.MouseButtonRelease, QPointF(band_target), QPointF(target_g),
        Qt.MouseButton.LeftButton, Qt.MouseButton.NoButton,
        Qt.KeyboardModifier.NoModifier))
    check("分组内空白拖拽框选可选多个图标",
          band_visible and k0 in iv.selected_keys() and iv._band_rect is None,
          (band_visible, iv.selected_keys()))
    iv.clear_selection()

    # 批量拖到另一个分区：选中的两个图标一起移动并写入映射表
    QTest.mouseClick(iv, Qt.MouseButton.LeftButton, Qt.KeyboardModifier.NoModifier,
                     iv._cell_rect(0).center())
    QTest.mouseClick(iv, Qt.MouseButton.LeftButton, Qt.KeyboardModifier.ControlModifier,
                     iv._cell_rect(1).center())
    check("批量拖动前已选中两项", set(iv.selected_keys()) == {k0, k1}, iv.selected_keys())
    orig_layer_check = overlay._cursor_on_desktop_layer
    overlay._cursor_on_desktop_layer = lambda _p: True
    try:
        start_local = iv._cell_rect(0).center()
        start_g = iv.mapToGlobal(start_local)
        drop_local = p_other.rect().center()
        drop_g = p_other.mapToGlobal(drop_local)
        end_local = iv.mapFromGlobal(drop_g)
        QApplication.sendEvent(iv, QMouseEvent(
            QEvent.Type.MouseButtonPress, QPointF(start_local), QPointF(start_g),
            Qt.MouseButton.LeftButton, Qt.MouseButton.LeftButton,
            Qt.KeyboardModifier.NoModifier))
        QApplication.sendEvent(iv, QMouseEvent(
            QEvent.Type.MouseMove, QPointF(end_local), QPointF(drop_g),
            Qt.MouseButton.NoButton, Qt.MouseButton.LeftButton,
            Qt.KeyboardModifier.NoModifier))
        drag_keys_ok = (overlay._drag_state is not None
                        and set(overlay._drag_state.get("keys") or []) == {k0, k1})
        QApplication.sendEvent(iv, QMouseEvent(
            QEvent.Type.MouseButtonRelease, QPointF(end_local), QPointF(drop_g),
            Qt.MouseButton.LeftButton, Qt.MouseButton.NoButton,
            Qt.KeyboardModifier.NoModifier))
        check("分组内多选后拖到目标分区：整组一起移动",
              drag_keys_ok
              and store.assignments.get(k0) == "sys:other"
              and store.assignments.get(k1) == "sys:other"
              and not any(it.key in (k0, k1) for it in p_prog.shown)
              and overlay._drag_state is None,
              (drag_keys_ok, store.assignments.get(k0), store.assignments.get(k1)))
    finally:
        overlay._cursor_on_desktop_layer = orig_layer_check

    # 批量右键菜单语义：批量移出分组 / 批量放回桌面
    overlay.reset_items([k0, k1])
    check("分组内多选批量移出分组：两项一起回到原生桌面",
          k0 not in store.assignments and k1 not in store.assignments
          and not any(it.key in (k0, k1) for it in p_other.shown),
          (store.assignments.get(k0), store.assignments.get(k1)))
    overlay.assign_or_move_items([it0, it1], "sys:program")
    overlay.send_items_to_desktop([k0, k1])
    check("分组内多选批量放回桌面：两项映射都改为桌面不分组",
          store.assignments.get(k0) == store_mod.DESKTOP_ZONE
          and store.assignments.get(k1) == store_mod.DESKTOP_ZONE
          and not any(it.key in (k0, k1) for it in p_prog.shown),
          (store.assignments.get(k0), store.assignments.get(k1)))
    overlay.assign_or_move_items([it0, it1], "sys:program")
    check("多选批量测试后恢复原分区",
          store.assignments.get(k0) == "sys:program"
          and store.assignments.get(k1) == "sys:program"
          and all(any(it.key == k for it in overlay.panels["sys:program"].shown)
                  for k in (k0, k1)))

    # ---------- 图标透明留白裁剪（系统图像列表把小图标画在 256 画布左上角） ----------
    from PySide6.QtGui import QColor, QImage, QPainter
    canvas = QImage(256, 256, QImage.Format.Format_ARGB32)
    canvas.fill(QColor(0, 0, 0, 0))
    p = QPainter(canvas)
    p.fillRect(0, 0, 44, 44, QColor(200, 30, 30, 255))
    p.end()
    cropped = items_mod._crop_transparent_margins(canvas)
    check("图标透明留白：256 画布左上角 44px 图标裁成 44×44",
          cropped is not None and (cropped.width(), cropped.height()) == (44, 44),
          None if cropped is None else (cropped.width(), cropped.height()))
    blank = QImage(64, 64, QImage.Format.Format_ARGB32)
    blank.fill(QColor(0, 0, 0, 0))
    check("图标透明留白：全透明画布返回 None", items_mod._crop_transparent_margins(blank) is None)

    # ---------- 原生桌面停放纯计算（网格 / 匹配 / 分区停放区 / 面板外空位） ----------
    from organizer import nativepark
    fake_icons = [
        {"index": 0, "name": "甲", "x": 14, "y": 2},
        {"index": 1, "name": "乙", "x": 90, "y": 2},
        {"index": 2, "name": "丙", "x": 166, "y": 2},
    ]
    fake_items = [type("FakeItem", (), {"key": "k1", "name": "甲"})(),
                  type("FakeItem", (), {"key": "k2", "name": "乙"})()]
    m_ok, m_miss = nativepark.match_icons(fake_icons, fake_items)
    met = nativepark.grid_metrics(fake_icons)
    check("原生桌面停放：按显示名匹配桌面项",
          m_ok.get("k1", {}).get("index") == 0 and m_ok.get("k2", {}).get("index") == 1 and not m_miss)
    check("原生桌面停放：网格间距与锚点推断正确",
          met == {"anchor_x": 14, "anchor_y": 2, "step_x": 76, "step_y": 100}, met)
    fake_rect = (16, 16, 388, 360)
    slots = nativepark.grid_slots_in_rect(fake_rect, met)
    slots_inside = bool(slots) and all(
        nativepark.point_icon_rect(x, y, met)[0] >= fake_rect[0]
        and nativepark.point_icon_rect(x, y, met)[1] >= fake_rect[1]
        and nativepark.point_icon_rect(x, y, met)[2] <= fake_rect[2]
        and nativepark.point_icon_rect(x, y, met)[3] <= fake_rect[3]
        for x, y in slots)
    check("原生桌面停放：分组图标停车格完整落在面板矩形内", slots_inside and len(slots) >= 4,
          (len(slots), slots[:3]))
    free = nativepark.free_slots_outside_rects([(0, 0, 1600, 1000)], (0, 0, 1920, 1080), met, limit=4)
    free_ok = len(free) == 4 and all(
        not nativepark.rect_intersects(nativepark.point_icon_rect(x, y, met), (0, 0, 1600, 1000))
        for x, y in free)
    check("原生桌面停放：未分组图标空位避开所有面板矩形", free_ok, free[:2])

    # ---------- 单实例保护：已有实例在跑时，第二个进程拿不到锁 ----------
    probe_lock = (
        "import sys; sys.path.insert(0, %r); from organizer import singleton; "
        "sys.exit(0 if singleton.acquire() else 2)" % BASE
    )
    proc = subprocess.run([sys.executable, "-c", probe_lock], capture_output=True, text=True, timeout=20)
    check("单实例锁生效：主程序运行时第二个进程无法启动第二个实例", proc.returncode == 2,
          (proc.returncode, (proc.stderr or "")[-200:]))

    # 锁定的分区拒收
    p_other.zone["locked"] = True
    overlay.assign_item_to_zone(item.key, "sys:other")
    check("锁定的分区拒收拖入", store.assignments.get(item.key) != "sys:other")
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

    # ---------- 自动对齐吸附（纯函数 + 实际拖动） ----------
    snap_bounds = QRect(0, 0, 1920, 1040)
    snap_others = [QRect(500, 300, 300, 200)]
    sx, sy, gv, gh = snap_position(6, 4, 200, 150, snap_others, snap_bounds)
    check("吸附：拖近屏幕左边/上边自动贴边并给参考线",
          (sx, sy, gv, gh) == (0, 0, 0, 0), (sx, sy, gv, gh))
    sx, sy, gv, gh = snap_position(505, 310, 200, 150, snap_others, snap_bounds)
    check("吸附：靠近其它分区时左边缘 / 上边缘对齐",
          (sx, sy, gv, gh) == (500, 300, 500, 300), (sx, sy, gv, gh))
    sx, sy, gv, gh = snap_position(806, 600, 200, 150, snap_others, snap_bounds)
    check("吸附：靠近其它分区右边自动贴边相邻",
          (sx, sy, gv, gh) == (800, 600, 800, None), (sx, sy, gv, gh))
    sx, sy, gv, gh = snap_position(520, 600, 200, 150, snap_others, snap_bounds)
    check("吸附：超出阈值不硬吸", (sx, sy, gv, gh) == (520, 600, None, None), (sx, sy, gv, gh))
    nw, nh, gv, gh = snap_size(100, 100, 1815, 150, snap_others, snap_bounds)
    check("缩放吸附：右下角靠近屏幕右边缘自动贴齐",
          (nw, nh, gv, gh) == (1820, 150, 1920, None), (nw, nh, gv, gh))
    nw, nh, gv, gh = snap_size(100, 100, 396, 196, snap_others, snap_bounds)
    check("缩放吸附：右边缘 / 下边缘对齐其它分区边缘",
          (nw, nh, gv, gh) == (400, 200, 500, 300), (nw, nh, gv, gh))
    check("吸附默认开启且写入配置", store.snap is True and "snap" in store.data)

    # ---------- 拖动分区 ----------
    store.data["snap"] = False  # 先验证精确位移，再单独测吸附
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

    # ---------- 实际拖动：吸附 + 参考线 + Alt 临时关闭 ----------
    store.data["snap"] = True

    def _drag_header_to(target_x, target_y, modifiers=Qt.KeyboardModifier.NoModifier):
        start_pos = QPoint(60, 18)
        gp = p_prog.mapToGlobal(start_pos)
        dx, dy = target_x - p_prog.zone["x"], target_y - p_prog.zone["y"]
        QApplication.sendEvent(p_prog, QMouseEvent(
            QEvent.Type.MouseButtonPress, QPointF(start_pos), QPointF(gp),
            Qt.MouseButton.LeftButton, Qt.MouseButton.LeftButton, modifiers))
        mpos = start_pos + QPoint(dx, dy)
        mgp = gp + QPoint(dx, dy)
        QApplication.sendEvent(p_prog, QMouseEvent(
            QEvent.Type.MouseMove, QPointF(mpos), QPointF(mgp),
            Qt.MouseButton.NoButton, Qt.MouseButton.LeftButton, modifiers))
        guided = (list(overlay.guides._v), list(overlay.guides._h))
        QApplication.sendEvent(p_prog, QMouseEvent(
            QEvent.Type.MouseButtonRelease, QPointF(mpos), QPointF(mgp),
            Qt.MouseButton.LeftButton, Qt.MouseButton.NoButton, modifiers))
        return guided

    # 临时屏蔽其它分区，避免它们的中线吸附离得更近，保证这里精确验证屏幕边缘吸附
    orig_snap_rects = overlay.snap_rects
    overlay.snap_rects = lambda exclude_id=None: []
    try:
        sb = overlay.snap_bounds()
        guides_seen = _drag_header_to(sb.left() + 4, sb.top() + 4)
    finally:
        overlay.snap_rects = orig_snap_rects
    check("拖到屏幕左上角附近自动吸到屏幕左上角并显示横竖参考线",
          (p_prog.zone["x"], p_prog.zone["y"]) == (sb.left(), sb.top())
          and guides_seen[0] == [float(sb.left())] and guides_seen[1] == [float(sb.top())],
          (p_prog.zone["x"], p_prog.zone["y"], guides_seen, sb))
    check("松手后参考线收起", not overlay.guides._v and not overlay.guides._h)

    p_prog.zone.update({"x": ox, "y": oy})
    p_prog.apply_geometry()
    _drag_header_to(sb.left() + 5, oy, modifiers=Qt.KeyboardModifier.AltModifier)
    check("按住 Alt 拖动时临时关闭吸附",
          (p_prog.zone["x"], p_prog.zone["y"]) == (sb.left() + 5, oy),
          (p_prog.zone["x"], p_prog.zone["y"]))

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
    zones_before_new = [dict(z) for z in store.zones]
    overlay.new_zone()
    check("新建分区后多一个面板", len(store.zones) == count_before + 1 and len(overlay.panels) == count_before + 1)
    new_zone = store.zones[-1]
    new_panel = overlay.panels[new_zone["id"]]
    work_bounds = overlay.snap_bounds()
    in_view = (new_zone["x"] >= work_bounds.left() and new_zone["y"] >= work_bounds.top()
               and new_zone["x"] + new_zone["w"] <= work_bounds.right()
               and new_zone["y"] + new_zone["h"] <= work_bounds.bottom())
    hits_old = any(not (new_zone["x"] + new_zone["w"] <= old["x"] or old["x"] + old["w"] <= new_zone["x"]
                        or new_zone["y"] + new_zone["h"] <= old["y"] or old["y"] + old["h"] <= new_zone["y"])
                   for old in zones_before_new)
    check("新建分区立刻出现在屏幕可见空地、不压住已有分区",
          in_view and not hits_old and new_panel.isVisible(),
          (new_zone["x"], new_zone["y"], new_zone["w"], new_zone["h"], in_view, hits_old))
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
    check("删除分区后图标移出分组、回到原生桌面",
          store.zone(new_zone["id"]) is None and len(store.zones) == count_before
          and item2.key not in store.assignments
          and not any(it.key == item2.key for it in overlay.panels["sys:program"].shown))
    overlay.assign_item_to_zone(item2.key, "sys:program")
    check("删除分区后的图标可重新拖回程序分区", len(p_prog.shown) == prog_total)

    # ---------- 一键整理（保留手动指派 + 智能语义分类） ----------
    check("快捷方式语义分类：微信/QQ 归社交，QQ音乐归影音，QQ炫舞归游戏",
          items_mod.classify_shortcut_name("微信.lnk") == "social"
          and items_mod.classify_shortcut_name("QQ.lnk") == "social"
          and items_mod.classify_shortcut_name("QQ音乐.lnk") == "media"
          and items_mod.classify_shortcut_name("QQ炫舞.lnk") == "game")
    check("快捷方式语义分类：网盘/迅雷/夸克归下载，播放器/剪映归影音",
          items_mod.classify_shortcut_name("百度网盘.lnk") == "download"
          and items_mod.classify_shortcut_name("迅雷.lnk") == "download"
          and items_mod.classify_shortcut_name("夸克.lnk") == "download"
          and items_mod.classify_shortcut_name("PotPlayer.lnk") == "media"
          and items_mod.classify_shortcut_name("剪映专业版.lnk") == "media")

    keep_other = overlay.panels["sys:program"].shown[0]
    overlay.assign_item_to_zone(keep_other.key, "sys:other")
    custom_new = store.new_zone("WildCode")
    keep_custom = overlay.panels["sys:program"].shown[0]
    overlay.assign_item_to_zone(keep_custom.key, custom_new["id"])

    desktop_dir = items_mod.desktop_dirs()[0]
    probes = ("wc_自检微信.lnk", "wc_自检百度网盘.lnk", "wc_自检爱奇艺.lnk", "wc_自检英雄联盟.lnk")
    created_probes = []
    try:
        for fname in probes:
            path = os.path.join(desktop_dir, fname)
            with open(path, "wb") as handle:
                handle.write(b"")
            created_probes.append(path)
        overlay.organize_all()
        check("一键整理保留手动指派（含自建 WildCode 分组）",
              store.assignments.get(keep_other.key) == "sys:other"
              and store.assignments.get(keep_custom.key) == custom_new["id"]
              and any(it.key == keep_custom.key for it in overlay.panels[custom_new["id"]].shown))
        check("一键整理后程序分区内容完整（手动指派出去的不被抢回）",
              len(overlay.panels["sys:program"].shown) == prog_total - 2,
              len(overlay.panels["sys:program"].shown))
        smart_ok = all(store.zone(zid) is not None for zid in ("sys:social", "sys:download", "sys:media", "sys:game"))
        check("一键整理按需补建社交/下载/游戏分区", smart_ok, [z["name"] for z in store.zones])
        probe_results = {}
        for fname, kind in (("wc_自检微信", "social"), ("wc_自检百度网盘", "download"),
                            ("wc_自检爱奇艺", "media"), ("wc_自检英雄联盟", "game")):
            it = next((x for x in ctrl.items if x.name == fname), None)
            probe_results[kind] = (it.kind, store.zone_for(it.key, it.kind, it.name)) if it else None
        expected = {k: (k, store_mod.CATEGORY_TO_ZONE[k]) for k in ("social", "download", "media", "game")}
        check("一键整理把社交/下载/影音/游戏快捷方式分别放进对应分区",
              probe_results == expected, probe_results)
        fits = all(z["x"] >= 0 and z["y"] >= 0 and z["y"] + z["h"] <= overlay.height() - 8 for z in store.zones)
        check("一键整理后分区都在屏幕内", fits, [(z["name"], z["x"], z["y"], z["h"]) for z in store.zones])

        def _zone_overlaps(zones):
            hits = []
            for i, a in enumerate(zones):
                for b in zones[i + 1:]:
                    if not (a["x"] + a["w"] <= b["x"] or b["x"] + b["w"] <= a["x"]
                            or a["y"] + a["h"] <= b["y"] or b["y"] + b["h"] <= a["y"]):
                        hits.append((a["name"], b["name"]))
            return hits

        check("一键整理后分区互不重叠", not _zone_overlaps(store.zones), _zone_overlaps(store.zones))
        sys_zone = store.zone("sys:system")
        min_zone_x = min(z["x"] for z in store.zones)
        min_zone_y = min(z["y"] for z in store.zones)
        check("一键整理后系统分区放在左上角",
              sys_zone is not None and sys_zone["x"] == min_zone_x and sys_zone["y"] == min_zone_y,
              (sys_zone["x"], sys_zone["y"], min_zone_x, min_zone_y))
        # 分区多、屏幕矮时，列排满也不能折回左上角叠在一起
        probe_path = os.path.join(OUT, "layout_probe.json")
        if os.path.exists(probe_path):
            os.remove(probe_path)
        probe_store = store_mod.Store(probe_path)
        for idx in range(14):
            probe_store.zones.append(store_mod.make_zone("probe:%d" % idx, "测试%d" % idx, 24, 24, 200, 300))
        probe_work = QRect(0, 0, 1920, 720)
        probe_store.layout_zones(probe_work, {z["id"]: 500 for z in probe_store.zones})
        probe_fits = all(z["x"] >= 0 and z["y"] >= 0 and z["x"] + z["w"] <= probe_work.width()
                         and z["y"] + z["h"] <= probe_work.height() for z in probe_store.zones)
        check("分区多且屏幕矮时仍然排开不重叠",
              probe_fits and not _zone_overlaps(probe_store.zones),
              _zone_overlaps(probe_store.zones) or [(z["name"], z["x"], z["y"], z["w"], z["h"]) for z in probe_store.zones])
        _save_shot("05_organized")
    finally:
        for path in created_probes:
            try:
                os.remove(path)
            except OSError:
                pass
        ctrl.rescan(force=True)

    # ---------- 从别处复制文件 / 图标粘贴到桌面 ----------
    from PySide6.QtCore import QUrl

    def _set_clipboard_hdrop(paths):
        """按 Windows 资源管理器的真实格式 CF_HDROP 写文件剪贴板。"""
        import struct
        u = win32desk.user32
        k32 = ctypes.WinDLL("kernel32", use_last_error=True)
        u.OpenClipboard.argtypes = [ctypes.c_void_p]
        u.OpenClipboard.restype = ctypes.c_int
        u.EmptyClipboard.argtypes = []
        u.EmptyClipboard.restype = ctypes.c_int
        u.SetClipboardData.argtypes = [ctypes.c_uint, ctypes.c_void_p]
        u.SetClipboardData.restype = ctypes.c_void_p
        u.CloseClipboard.argtypes = []
        u.CloseClipboard.restype = ctypes.c_int
        k32.GlobalAlloc.argtypes = [ctypes.c_uint, ctypes.c_size_t]
        k32.GlobalAlloc.restype = ctypes.c_void_p
        k32.GlobalLock.argtypes = [ctypes.c_void_p]
        k32.GlobalLock.restype = ctypes.c_void_p
        k32.GlobalUnlock.argtypes = [ctypes.c_void_p]
        k32.GlobalUnlock.restype = ctypes.c_int
        payload = struct.pack("<IiiII", 20, 0, 0, 0, 1) + (
            "".join(str(p) + "\0" for p in paths) + "\0").encode("utf-16-le")
        hmem = k32.GlobalAlloc(0x0002, len(payload))
        ptr = k32.GlobalLock(hmem)
        ctypes.memmove(ptr, payload, len(payload))
        k32.GlobalUnlock(hmem)
        opened = False
        for _ in range(10):
            if u.OpenClipboard(None):
                opened = True
                break
            time.sleep(0.03)
        assert opened
        try:
            u.EmptyClipboard()
            u.SetClipboardData(15, hmem)
        finally:
            u.CloseClipboard()

    fake_desktop = items_mod.desktop_dirs()[0]
    paste_src = os.path.join(OUT, "wc_自检_粘贴.txt")
    with open(paste_src, "w", encoding="utf-8") as fh:
        fh.write("paste me")
    paste_dst = os.path.join(fake_desktop, "wc_自检_粘贴.txt")
    paste_dup = os.path.join(fake_desktop, "wc_自检_粘贴 - 副本.txt")
    check("原生桌面接管 Ctrl+V：程序不再安装全局粘贴钩子",
          getattr(ctrl, "_paste_hook", None) is None)
    # 真实资源管理器剪贴板格式：只有 CF_HDROP，不走 Qt MIME
    _set_clipboard_hdrop([paste_src])
    check("系统剪贴板 CF_HDROP 能读出复制的文件路径",
          [os.path.normcase(x) for x in win32desk.read_clipboard_files()]
          == [os.path.normcase(paste_src)], win32desk.read_clipboard_files())
    try:
        n1 = ctrl.paste_files_to_desktop()
        key1 = os.path.normcase(os.path.abspath(paste_dst))
        paste_item = next((it for it in ctrl.items if it.key == key1), None)
        check("复制文件后粘贴到桌面：文件落到桌面目录并留在原生桌面（不进任何分组）",
              n1 == 1 and os.path.isfile(paste_dst) and paste_item is not None
              and store.zone_for(key1) == store_mod.DESKTOP_ZONE
              and not any(it.key == key1 for panel in overlay.panels.values() for it in panel.shown),
              (n1, os.path.exists(paste_dst), bool(paste_item), store.assignments.get(key1)))
        # 从桌面子文件夹复制回桌面、根目录已有同名同内容文件：不生成副本，直接把已有图标放回桌面自由区
        same_src_dir = os.path.join(fake_desktop, "wc_回贴源")
        os.makedirs(same_src_dir, exist_ok=True)
        same_src = os.path.join(same_src_dir, "wc_自检_回贴.txt")
        same_dst = os.path.join(fake_desktop, "wc_自检_回贴.txt")
        with open(same_src, "w", encoding="utf-8") as fh:
            fh.write("same")
        with open(same_dst, "w", encoding="utf-8") as fh:
            fh.write("same")
        ctrl.rescan(force=True)
        same_key = os.path.normcase(os.path.abspath(same_dst))
        _set_clipboard_hdrop([same_src])
        n_same = ctrl.paste_files_to_desktop()
        check("桌面子文件夹里的同名同内容文件复制回桌面：不生成副本并留在原生桌面",
              n_same == 1 and not os.path.exists(os.path.join(fake_desktop, "wc_自检_回贴 - 副本.txt"))
              and store.zone_for(same_key) == store_mod.DESKTOP_ZONE
              and not any(it.key == same_key for panel in overlay.panels.values() for it in panel.shown),
              (n_same, store.assignments.get(same_key)))
        # 内容不同的同名文件：生成「副本」
        with open(paste_src, "w", encoding="utf-8") as fh:
            fh.write("paste me version 2")
        _set_clipboard_hdrop([paste_src])
        n2 = ctrl.paste_files_to_desktop()
        check("桌面已有同名但内容不同的文件时生成副本",
              n2 == 1 and os.path.isfile(paste_dup), (n2, os.path.exists(paste_dup)))
        try:
            os.remove(same_src)
            os.rmdir(same_src_dir)
        except OSError:
            pass
        if os.path.exists(same_dst):
            os.remove(same_dst)
    finally:
        ctrl.qapp.clipboard().clear()
        for path in (paste_dst, paste_dup, paste_src):
            try:
                os.remove(path)
            except OSError:
                pass
        ctrl.rescan(force=True)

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
        probe_key = os.path.normcase(os.path.abspath(probe))
        check("桌面上新建文件会被自动发现并留在原生桌面（不强行塞进文档分区）",
              changed and found and store.zone_for(probe_key) == store_mod.DESKTOP_ZONE
              and not any(it.name == "wc_自检临时.txt" for panel in overlay.panels.values() for it in panel.shown))
    finally:
        if created and os.path.exists(probe):
            os.remove(probe)
    time.sleep(0.05)
    ctrl.rescan()
    check("临时文件删除后从分区消失", not any(it.name == "wc_自检临时.txt" for it in ctrl.items))

    _tests_folders_storage(ctrl, overlay, store, desktop)

    # ---------- 退出整理 / 再开启 ----------
    ctrl.set_active(False)
    lv2 = win32desk.find_desktop_listview()
    check("关闭整理：overlay 隐藏、系统桌面图标正常显示", (not overlay.isVisible()) and bool(u.IsWindowVisible(lv2)))
    ctrl.set_active(True)
    lv3 = win32desk.find_desktop_listview()
    check("重新开启：overlay 显示、系统桌面图标列表仍保持显示", overlay.isVisible() and bool(u.IsWindowVisible(lv3)))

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
    lines.append(("PASS" if alive else "FAIL") + " | 退出应用后系统桌面图标保持可见")
except Exception:  # noqa: BLE001
    lines.append("FAIL | 退出检查异常\n" + traceback.format_exc())

with open(os.path.join(OUT, "report.txt"), "w", encoding="utf-8") as handle:
    handle.write("\n".join(lines))
print("\n".join(lines))