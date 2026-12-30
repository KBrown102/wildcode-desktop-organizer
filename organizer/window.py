# -*- coding: utf-8 -*-
"""桌面整理主窗口：品牌展示、功能区、皮肤、设置与关于。

托盘右键「打开主窗口」或双击托盘图标打开；关窗口只是藏到托盘，不退出程序。
"""

from __future__ import annotations

import os
import time

from PySide6.QtCore import Qt, QUrl
from PySide6.QtGui import QColor, QDesktopServices, QIcon, QPainter, QPen
from PySide6.QtWidgets import (
    QButtonGroup, QCheckBox, QFrame, QGridLayout, QHBoxLayout, QLabel, QPushButton,
    QScrollArea, QStackedWidget, QVBoxLayout, QWidget,
)

from . import appinfo
from . import storage
from . import theme as theme_mod
from . import updater
from . import win32desk

QSS = """
QWidget {
    color: #d9e2f1;
    font-family: "Microsoft YaHei UI";
    font-size: 13px;
}
QWidget#shell {
    background: #0b101a;
    border: 1px solid #263149;
}
QWidget#page { background: #0b101a; }
QScrollArea { background: #0b101a; border: none; }
QScrollArea > QWidget > QWidget { background: #0b101a; }
QFrame#sidebar {
    background: #0f1624;
    border-right: 1px solid #1e2a3f;
}
QFrame#titleBar {
    background: #0b101a;
    border-bottom: 1px solid #182133;
}
QLabel#pageTitle { color: #eef3ff; font-size: 15px; font-weight: 600; }
QLabel#brandName { color: #f4f7ff; font-size: 15px; font-weight: 700; }
QLabel#brandSub { color: #8393ad; font-size: 11px; }
QLabel#kicker { color: #9db4e8; font-size: 11px; letter-spacing: 1px; }
QLabel#heroTitle { color: #f7f9ff; font-size: 25px; font-weight: 800; }
QLabel#heroSub { color: #a9b8d1; font-size: 13px; line-height: 1.55; }
QLabel#sectionTitle { color: #edf2ff; font-size: 16px; font-weight: 600; }
QLabel#sectionSub { color: #8494ae; font-size: 12px; }
QLabel#muted { color: #8494ae; font-size: 12px; }
QLabel#statValue { color: #f3f7ff; font-size: 24px; font-weight: 700; }
QLabel#statTitle { color: #8b9bb5; font-size: 11px; }
QLabel#pill {
    color: #dce7ff; background: #1b2943; border: 1px solid #2c3f66;
    border-radius: 10px; padding: 3px 10px; font-size: 11px;
}
QFrame#sidebarCard {
    background: #131c2d; border: 1px solid #22314c; border-radius: 10px;
}
QPushButton#navBtn {
    background: transparent; color: #aab9d2; border: none; border-radius: 8px;
    text-align: left; padding: 10px 13px; font-size: 13px;
}
QPushButton#navBtn:hover { background: #162136; color: #e7eeff; }
QPushButton#navBtn:checked { background: #1c2b46; color: #f2f6ff; font-weight: 600; }
QPushButton#primaryBtn {
    background: #5b7cfa; color: #ffffff; border: 1px solid #6d8dff;
    border-radius: 8px; padding: 9px 18px; font-weight: 600;
}
QPushButton#primaryBtn:hover { background: #6d8dff; }
QPushButton#primaryBtn:pressed { background: #4d6ce0; }
QPushButton#ghostBtn {
    background: #172238; color: #d9e4f8; border: 1px solid #2b3d5d;
    border-radius: 8px; padding: 9px 16px;
}
QPushButton#ghostBtn:hover { background: #1e2d49; border-color: #3a5078; }
QPushButton#linkBtn {
    background: transparent; color: #9dbbff; border: none; text-align: left;
    padding: 4px 0; font-size: 12px;
}
QPushButton#linkBtn:hover { color: #c8d9ff; }
QFrame#card {
    background: #111927; border: 1px solid #22304a; border-radius: 12px;
}
QFrame#heroCard {
    background: qlineargradient(x1:0, y1:0, x2:1, y2:1,
        stop:0 #14233f, stop:0.52 #191d38, stop:1 #241b38);
    border: 1px solid #30406b; border-radius: 14px;
}
QFrame#featureCard, QFrame#rowCard {
    background: #111927; border: 1px solid #22304a; border-radius: 11px;
}
QLabel#featureTitle { color: #eef3ff; font-size: 13px; font-weight: 600; }
QLabel#featureDesc { color: #93a4bf; font-size: 12px; }
QLabel#zoneName { color: #edf2ff; font-size: 13px; font-weight: 600; }
QLabel#zoneMeta { color: #8494ae; font-size: 12px; }
QLabel#aboutTitle { color: #f5f8ff; font-size: 24px; font-weight: 800; }
QCheckBox { color: #d7e1f2; spacing: 9px; padding: 5px 0; }
QCheckBox::indicator {
    width: 16px; height: 16px; border-radius: 4px;
    border: 1px solid #3b4f76; background: #0d1524;
}
QCheckBox::indicator:hover { border-color: #6b89c9; }
QCheckBox::indicator:checked { background: #5b7cfa; border-color: #5b7cfa; }
QScrollArea { background: transparent; border: none; }
QScrollBar:vertical { background: transparent; width: 8px; margin: 2px; }
QScrollBar::handle:vertical { background: #2a3a58; border-radius: 4px; min-height: 30px; }
QScrollBar::add-line:vertical, QScrollBar::sub-line:vertical { height: 0; }
"""


def _open_url(url):
    try:
        QDesktopServices.openUrl(QUrl(url))
    except Exception:  # noqa: BLE001
        pass


class _WindowButton(QPushButton):
    """自绘标题栏按钮：最小化 / 最大化 / 关闭。"""

    def __init__(self, kind, parent=None):
        super().__init__(parent)
        self.kind = kind
        self.setFixedSize(26, 24)
        self.setCursor(Qt.CursorShape.PointingHandCursor)
        self.setFlat(True)
        self.setStyleSheet("QPushButton { background: transparent; border: none; }")

    def enterEvent(self, event):  # noqa: N802
        self.update()
        super().enterEvent(event)

    def leaveEvent(self, event):  # noqa: N802
        self.update()
        super().leaveEvent(event)

    def paintEvent(self, _event):
        painter = QPainter(self)
        painter.setRenderHint(QPainter.RenderHint.Antialiasing, True)
        if self.underMouse():
            color = QColor("#c42b1c") if self.kind == "close" else QColor("#22304a")
            painter.setPen(Qt.PenStyle.NoPen)
            painter.setBrush(color)
            painter.drawRoundedRect(self.rect().adjusted(0, 0, -1, -1), 7, 7)
        pen = QPen(QColor("#ffffff") if (self.kind == "close" and self.underMouse()) else QColor("#cbd6ea"))
        pen.setWidthF(1.25)
        painter.setPen(pen)
        cx, cy = self.width() / 2.0, self.height() / 2.0
        if self.kind == "min":
            painter.drawLine(int(cx - 5), int(cy), int(cx + 5), int(cy))
        elif self.kind == "max":
            painter.drawRect(int(cx - 4), int(cy - 4), 8, 8)
        else:
            painter.drawLine(int(cx - 4), int(cy - 4), int(cx + 4), int(cy + 4))
            painter.drawLine(int(cx + 4), int(cy - 4), int(cx - 4), int(cy + 4))
        painter.end()


class _TitleBar(QFrame):
    def __init__(self, window, title_label):
        super().__init__(window)
        self._window = window
        self._drag_pos = None
        self.setObjectName("titleBar")
        self.setFixedHeight(46)
        layout = QHBoxLayout(self)
        layout.setContentsMargins(20, 0, 10, 0)
        layout.setSpacing(2)
        self.title_label = title_label
        self.title_label.setObjectName("pageTitle")
        layout.addWidget(self.title_label)
        layout.addStretch(1)
        btn_min = _WindowButton("min", self)
        btn_max = _WindowButton("max", self)
        btn_close = _WindowButton("close", self)
        btn_min.clicked.connect(window.showMinimized)
        btn_max.clicked.connect(window._toggle_max)
        btn_close.clicked.connect(window.close)
        for btn in (btn_min, btn_max, btn_close):
            layout.addWidget(btn)

    def mousePressEvent(self, event):  # noqa: N802
        if event.button() == Qt.MouseButton.LeftButton and not self._window.isMaximized():
            self._drag_pos = event.globalPosition().toPoint() - self._window.frameGeometry().topLeft()
            event.accept()
            return
        super().mousePressEvent(event)

    def mouseMoveEvent(self, event):  # noqa: N802
        if self._drag_pos is not None and event.buttons() & Qt.MouseButton.LeftButton:
            self._window.move(event.globalPosition().toPoint() - self._drag_pos)
            event.accept()
            return
        super().mouseMoveEvent(event)

    def mouseReleaseEvent(self, event):  # noqa: N802
        self._drag_pos = None
        super().mouseReleaseEvent(event)

    def mouseDoubleClickEvent(self, event):  # noqa: N802
        self._window._toggle_max()
        event.accept()


class _ThemeCard(QFrame):
    def __init__(self, theme, selected, on_pick, parent=None):
        super().__init__(parent)
        self.theme = theme
        self._on_pick = on_pick
        self.setObjectName("themeCard")
        self.setCursor(Qt.CursorShape.PointingHandCursor)
        self.setMinimumHeight(122)
        layout = QVBoxLayout(self)
        layout.setContentsMargins(12, 12, 12, 10)
        layout.setSpacing(8)

        preview = QFrame()
        preview.setFixedHeight(54)
        bg = theme["panel"]
        border = theme["border"]
        alpha = max(45, int(theme.get("border_a", 50) * 2.2))
        preview.setStyleSheet(
            "QFrame { background-color: %s; border: 1px solid rgba(%d,%d,%d,%.2f); border-radius: 8px; }"
            " QLabel { background: transparent; border: none; font-size: 11px; }"
            % (bg, QColor(border).red(), QColor(border).green(), QColor(border).blue(), min(255, alpha) / 255.0))
        pv = QHBoxLayout(preview)
        pv.setContentsMargins(9, 0, 9, 0)
        pv.setSpacing(6)
        title = QLabel("桌面分区")
        title.setStyleSheet("color: %s; font-weight: 600;" % theme["title"])
        pv.addWidget(title)
        pv.addStretch(1)
        dot = QLabel("●")
        dot.setStyleSheet("color: %s;" % theme["accent"])
        pv.addWidget(dot)
        layout.addWidget(preview)

        name = QLabel(theme["name"])
        name.setStyleSheet("color: #eef3ff; font-size: 13px; font-weight: 600;")
        layout.addWidget(name)
        desc = QLabel(theme["desc"])
        desc.setObjectName("featureDesc")
        desc.setWordWrap(True)
        layout.addWidget(desc)
        self.set_selected(selected)

    def set_selected(self, selected):
        color = self.theme["accent"] if selected else "#22304a"
        self.setStyleSheet(
            "QFrame#themeCard { background: #111927; border: %dpx solid %s; border-radius: 12px; }"
            % (2 if selected else 1, color))

    def mouseReleaseEvent(self, event):  # noqa: N802
        if event.button() == Qt.MouseButton.LeftButton:
            self._on_pick(self.theme["id"])
            event.accept()
            return
        super().mouseReleaseEvent(event)


class MainWindow(QWidget):
    def __init__(self, controller, parent=None):
        super().__init__(parent)
        self.controller = controller
        self.store = controller.store
        self._loading = False
        self._theme_cards = {}
        self._pages = {}
        self._nav_btn = {}
        self.setWindowTitle("%s v%s" % (appinfo.APP_TITLE, appinfo.version_text()))
        self.setWindowIcon(controller_icon(controller))
        self.setWindowFlags(Qt.WindowType.Window | Qt.WindowType.FramelessWindowHint)
        self.setMinimumSize(1000, 660)
        self.resize(1120, 760)
        self.setStyleSheet(QSS)
        self._build()
        self.refresh()

    # ------------------------------------------------------------------ 构建
    def _build(self):
        root = QVBoxLayout(self)
        root.setContentsMargins(0, 0, 0, 0)
        root.setSpacing(0)
        self.shell = QFrame()
        self.shell.setObjectName("shell")
        root.addWidget(self.shell)
        shell_layout = QVBoxLayout(self.shell)
        shell_layout.setContentsMargins(0, 0, 0, 0)
        shell_layout.setSpacing(0)

        self.title_label = QLabel("概览")
        self.title_bar = _TitleBar(self, self.title_label)
        shell_layout.addWidget(self.title_bar)

        body = QHBoxLayout()
        body.setContentsMargins(0, 0, 0, 0)
        body.setSpacing(0)
        shell_layout.addLayout(body, 1)

        body.addWidget(self._build_sidebar())
        self.stack = QStackedWidget()
        body.addWidget(self.stack, 1)

        self._add_page("overview", "概览", self._build_overview())
        self._add_page("zones", "分区", self._build_zones())
        self._add_page("themes", "皮肤", self._build_themes())
        self._add_page("settings", "设置", self._build_settings())
        self._add_page("about", "关于", self._build_about())
        self.show_page("overview")

    def _build_sidebar(self):
        side = QFrame()
        side.setObjectName("sidebar")
        side.setFixedWidth(224)
        layout = QVBoxLayout(side)
        layout.setContentsMargins(14, 18, 14, 14)
        layout.setSpacing(4)

        brand_row = QHBoxLayout()
        brand_row.setSpacing(10)
        logo = QLabel()
        logo.setFixedSize(40, 40)
        logo.setPixmap(controller_icon(self.controller).pixmap(40, 40))
        logo.setAlignment(Qt.AlignmentFlag.AlignCenter)
        brand_row.addWidget(logo)
        txt = QVBoxLayout()
        txt.setSpacing(2)
        name = QLabel("WildCode 桌面整理")
        name.setObjectName("brandName")
        sub = QLabel("v%s · 桌面工具家族" % appinfo.version_text())
        sub.setObjectName("brandSub")
        txt.addWidget(name)
        txt.addWidget(sub)
        brand_row.addLayout(txt, 1)
        layout.addLayout(brand_row)
        layout.addSpacing(18)

        group = QButtonGroup(side)
        group.setExclusive(True)
        nav_items = [
            ("overview", "概览", "看看桌面现在的状态"),
            ("zones", "分区", "管理桌面上的分区面板"),
            ("themes", "皮肤", "9 套免费皮肤，随时切换"),
            ("settings", "设置", "整理、收纳、更新与启动"),
            ("about", "关于", "产品信息与 WildCode"),
        ]
        for key, label, tooltip in nav_items:
            btn = QPushButton(label)
            btn.setObjectName("navBtn")
            btn.setCheckable(True)
            btn.setCursor(Qt.CursorShape.PointingHandCursor)
            btn.setToolTip(tooltip)
            btn.clicked.connect(lambda _checked=False, k=key: self.show_page(k))
            group.addButton(btn)
            layout.addWidget(btn)
            self._nav_btn[key] = btn

        layout.addStretch(1)
        card = QFrame()
        card.setObjectName("sidebarCard")
        cl = QVBoxLayout(card)
        cl.setContentsMargins(11, 10, 11, 10)
        cl.setSpacing(3)
        brand = QLabel("WildCode 野码")
        brand.setStyleSheet("color: #eef3ff; font-size: 12px; font-weight: 600;")
        cl.addWidget(brand)
        tag = QLabel("壁纸 · 工具箱 · 整理 · 获客雷达")
        tag.setObjectName("brandSub")
        tag.setWordWrap(True)
        cl.addWidget(tag)
        link = QPushButton("wildcode.cn ↗")
        link.setObjectName("linkBtn")
        link.setCursor(Qt.CursorShape.PointingHandCursor)
        link.clicked.connect(lambda: _open_url("https://wildcode.cn"))
        cl.addWidget(link)
        layout.addWidget(card)
        return side

    def _add_page(self, key, title, widget):
        scroll = QScrollArea()
        scroll.setWidgetResizable(True)
        scroll.setFrameShape(QFrame.Shape.NoFrame)
        scroll.setStyleSheet(
            "QScrollArea { background: #0b101a; border: none; }"
            " QScrollArea > QWidget { background: #0b101a; }"
            " QScrollArea > QWidget > QWidget { background: #0b101a; }")
        scroll.setWidget(widget)
        self.stack.addWidget(scroll)
        self._pages[key] = (title, scroll)

    def show_page(self, key):
        if key not in self._pages:
            key = "overview"
        title, widget = self._pages[key]
        self.stack.setCurrentWidget(widget)
        self.title_label.setText(title)
        if key in self._nav_btn:
            self._nav_btn[key].setChecked(True)
        self.refresh()

    def _toggle_max(self):
        if self.isMaximized():
            self.showNormal()
        else:
            self.showMaximized()

    def closeEvent(self, event):  # noqa: N802
        event.ignore()
        if self.store.close_to_tray:
            self.hide()
            if not self.store.data.get("close_to_tray_hinted"):
                self.store.data["close_to_tray_hinted"] = True
                self.store.save()
                self.controller.notify("桌面整理仍在托盘运行，右键托盘图标可以打开主窗口或退出。")
        else:
            self.controller.quit()

    # ------------------------------------------------------------------ 小部件
    def _page_base(self):
        page = QWidget()
        page.setObjectName("page")
        layout = QVBoxLayout(page)
        layout.setContentsMargins(24, 20, 24, 26)
        layout.setSpacing(14)
        return page, layout

    def _card(self):
        card = QFrame()
        card.setObjectName("card")
        layout = QVBoxLayout(card)
        layout.setContentsMargins(16, 14, 16, 14)
        layout.setSpacing(8)
        return card, layout

    def _section_head(self, layout, title, sub=""):
        t = QLabel(title)
        t.setObjectName("sectionTitle")
        layout.addWidget(t)
        if sub:
            s = QLabel(sub)
            s.setObjectName("sectionSub")
            s.setWordWrap(True)
            layout.addWidget(s)

    def _button(self, text, kind="ghost"):
        btn = QPushButton(text)
        btn.setObjectName("primaryBtn" if kind == "primary" else "ghostBtn")
        btn.setCursor(Qt.CursorShape.PointingHandCursor)
        return btn

    # ------------------------------------------------------------------ 概览
    def _build_overview(self):
        page, layout = self._page_base()

        hero = QFrame()
        hero.setObjectName("heroCard")
        hl = QHBoxLayout(hero)
        hl.setContentsMargins(24, 20, 24, 20)
        hl.setSpacing(18)
        left = QVBoxLayout()
        left.setSpacing(7)
        kicker = QLabel("WILDCODE DESKTOP ORGANIZER · v%s" % appinfo.version_text())
        kicker.setObjectName("kicker")
        left.addWidget(kicker)
        title = QLabel("把桌面图标，收进顺手的分区里")
        title.setObjectName("heroTitle")
        left.addWidget(title)
        sub = QLabel("系统图标藏起来，换成贴在壁纸上的半透明分区：自动归类、拖拽分区、映射真实文件夹，还能把大文件收纳到其他盘。纯本地运行，不登录、无广告、没有会员。")
        sub.setObjectName("heroSub")
        sub.setWordWrap(True)
        left.addWidget(sub)
        hl.addLayout(left, 1)
        big_icon = QLabel()
        big_icon.setFixedSize(96, 96)
        big_icon.setPixmap(controller_icon(self.controller).pixmap(92, 92))
        big_icon.setAlignment(Qt.AlignmentFlag.AlignCenter)
        hl.addWidget(big_icon, 0, Qt.AlignmentFlag.AlignTop)
        layout.addWidget(hero)

        status_card, sl = self._card()
        row = QHBoxLayout()
        row.setSpacing(10)
        self.ov_status = QLabel("")
        self.ov_status.setStyleSheet("color: #cfe0ff; font-size: 13px; font-weight: 600;")
        row.addWidget(self.ov_status, 1)
        self.ov_toggle = self._button("关闭桌面整理", "primary")
        self.ov_toggle.clicked.connect(self._toggle_active)
        row.addWidget(self.ov_toggle)
        sl.addLayout(row)
        actions = QHBoxLayout()
        actions.setSpacing(8)
        btn_org = self._button("一键整理桌面")
        btn_org.clicked.connect(self._organize_all)
        actions.addWidget(btn_org)
        btn_new = self._button("新建分区")
        btn_new.clicked.connect(self._new_zone)
        actions.addWidget(btn_new)
        btn_map = self._button("映射文件夹为分区…")
        btn_map.clicked.connect(self._pick_folder)
        actions.addWidget(btn_map)
        btn_store = self._button("收纳设置与整理…")
        btn_store.clicked.connect(self._open_storage)
        actions.addWidget(btn_store)
        actions.addStretch(1)
        sl.addLayout(actions)
        layout.addWidget(status_card)

        stats = QHBoxLayout()
        stats.setSpacing(10)
        self.stat_items = self._stat_card(stats, "桌面项")
        self.stat_zones = self._stat_card(stats, "桌面分区")
        self.stat_theme = self._stat_card(stats, "当前皮肤")
        self.stat_storage = self._stat_card(stats, "自动收纳")
        layout.addLayout(stats)

        sec = QLabel("能做什么")
        sec.setObjectName("sectionTitle")
        layout.addWidget(sec)
        grid = QGridLayout()
        grid.setSpacing(10)
        features = [
            ("隐藏系统图标，保留桌面文件", "只隐藏系统图标列表，关掉整理或退出立刻恢复原样；不改图标位置，也不动桌面文件。"),
            ("八大分区自动归类", "程序、文件夹、文档、图片、影音、压缩包、系统、其他；拖到别的分区就手动固定，放回即取消。"),
            ("映射分区显示真实文件夹", "把 D 盘资料目录挂到桌面当分区，里面的增删改自动刷新；拖图标进去就是搬进那个文件夹。"),
            ("收纳到其他盘，可撤销", "跨盘搬家先做 SHA-256 校验，每次记录写进收纳记录；托盘里能一步撤销，卸载前自动处理。"),
        ]
        for idx, (ft, fd) in enumerate(features):
            card = QFrame()
            card.setObjectName("featureCard")
            cl = QVBoxLayout(card)
            cl.setContentsMargins(14, 12, 14, 12)
            cl.setSpacing(5)
            t = QLabel(ft)
            t.setObjectName("featureTitle")
            cl.addWidget(t)
            d = QLabel(fd)
            d.setObjectName("featureDesc")
            d.setWordWrap(True)
            cl.addWidget(d)
            grid.addWidget(card, idx // 2, idx % 2)
        layout.addLayout(grid)
        layout.addStretch(1)
        return page

    def _stat_card(self, parent_layout, title):
        card = QFrame()
        card.setObjectName("card")
        cl = QVBoxLayout(card)
        cl.setContentsMargins(14, 12, 14, 12)
        cl.setSpacing(4)
        val = QLabel("0")
        val.setObjectName("statValue")
        cl.addWidget(val)
        cap = QLabel(title)
        cap.setObjectName("statTitle")
        cl.addWidget(cap)
        parent_layout.addWidget(card, 1)
        return val

    # ------------------------------------------------------------------ 分区
    def _build_zones(self):
        page, layout = self._page_base()
        head = QHBoxLayout()
        head.setSpacing(8)
        col = QVBoxLayout()
        col.setSpacing(2)
        t = QLabel("桌面分区")
        t.setObjectName("sectionTitle")
        col.addWidget(t)
        self.zones_info = QLabel("")
        self.zones_info.setObjectName("sectionSub")
        col.addWidget(self.zones_info)
        head.addLayout(col, 1)
        btn_org = self._button("一键整理")
        btn_org.clicked.connect(self._organize_all)
        head.addWidget(btn_org)
        btn_new = self._button("新建分区", "primary")
        btn_new.clicked.connect(self._new_zone)
        head.addWidget(btn_new)
        layout.addLayout(head)

        self.zones_box = QVBoxLayout()
        self.zones_box.setSpacing(8)
        layout.addLayout(self.zones_box)
        layout.addStretch(1)
        return page

    def _clear_layout(self, layout):
        while layout.count():
            item = layout.takeAt(0)
            widget = item.widget()
            if widget is not None:
                # 必须立刻脱离父级并从画面撤掉，等 deleteLater 会让旧卡片叠在新卡片上
                widget.hide()
                widget.setParent(None)
                widget.deleteLater()
            elif item.layout() is not None:
                self._clear_layout(item.layout())

    def _refresh_zones(self):
        self._clear_layout(self.zones_box)
        zones = list(self.store.zones)
        if not zones:
            empty = QLabel("还没有分区，点右上角「新建分区」开始。")
            empty.setObjectName("muted")
            self.zones_box.addWidget(empty)
            return
        for zone in zones:
            zid = zone["id"]
            is_folder = storage.is_folder_zone(zone)
            if is_folder:
                count = len(self.controller.folder_items.get(zid, []))
                kind_text = "收纳分区" if storage.is_storage_zone(zone) else "映射分区"
                meta = "%s · %d 项" % (kind_text, count)
                path = storage.zone_path(zone)
                if path:
                    meta += " · " + path
            else:
                count = sum(1 for it in self.controller.items
                            if self.store.zone_for(it.key, it.kind, it.name) == zid)
                meta = "桌面分区 · %d 项" % count
            card = QFrame()
            card.setObjectName("rowCard")
            rl = QHBoxLayout(card)
            rl.setContentsMargins(14, 10, 12, 10)
            rl.setSpacing(10)
            names = QVBoxLayout()
            names.setSpacing(2)
            n = QLabel(zone.get("name") or zid)
            n.setObjectName("zoneName")
            names.addWidget(n)
            m = QLabel(meta)
            m.setObjectName("zoneMeta")
            m.setWordWrap(True)
            names.addWidget(m)
            rl.addLayout(names, 1)
            if is_folder:
                open_btn = self._button("打开文件夹")
                open_btn.clicked.connect(lambda _c=False, z=zid: self.controller.open_zone_folder(z))
                rl.addWidget(open_btn)
            del_btn = self._button("删除")
            del_btn.clicked.connect(lambda _c=False, z=zid: self._delete_zone(z))
            rl.addWidget(del_btn)
            self.zones_box.addWidget(card)

    # ------------------------------------------------------------------ 皮肤
    def _build_themes(self):
        page, layout = self._page_base()
        self._section_head(layout, "皮肤（全部免费）", "9 套皮肤随壁纸切换；每个分区还可以在桌面标题栏菜单里单独调底色、透明度、字号和圆角。")
        grid = QGridLayout()
        grid.setSpacing(10)
        for idx, theme in enumerate(theme_mod.THEMES):
            card = _ThemeCard(theme, theme["id"] == theme_mod.DEFAULT_THEME, self._pick_theme)
            self._theme_cards[theme["id"]] = card
            grid.addWidget(card, idx // 3, idx % 3)
        layout.addLayout(grid)
        layout.addStretch(1)
        return page

    # ------------------------------------------------------------------ 设置
    def _build_settings(self):
        page, layout = self._page_base()
        self._section_head(layout, "设置", "这些开关和托盘菜单保持同步，改完立即写进本机配置。")

        card, cl = self._card()
        t = QLabel("桌面行为")
        t.setObjectName("featureTitle")
        cl.addWidget(t)
        self.cb_active = QCheckBox("开启桌面整理（隐藏系统桌面图标，显示分区面板）")
        self.cb_active.toggled.connect(self._on_active_toggled)
        cl.addWidget(self.cb_active)
        self.cb_snap = QCheckBox("自动对齐吸附（拖动时按住 Alt 临时关闭）")
        self.cb_snap.toggled.connect(self._on_snap_toggled)
        cl.addWidget(self.cb_snap)
        self.cb_system = QCheckBox("显示系统桌面项（此电脑 / 回收站 / 控制面板 / 网络）")
        self.cb_system.toggled.connect(self._on_system_toggled)
        cl.addWidget(self.cb_system)
        layout.addWidget(card)

        card, cl = self._card()
        t = QLabel("收纳到其他盘")
        t.setObjectName("featureTitle")
        cl.addWidget(t)
        self.storage_info = QLabel("")
        self.storage_info.setObjectName("muted")
        self.storage_info.setWordWrap(True)
        cl.addWidget(self.storage_info)
        row = QHBoxLayout()
        row.setSpacing(8)
        btn = self._button("打开收纳设置向导…", "primary")
        btn.clicked.connect(self._open_storage)
        row.addWidget(btn)
        self.btn_storage_open = self._button("打开收纳文件夹")
        self.btn_storage_open.clicked.connect(self._open_storage_folder)
        row.addWidget(self.btn_storage_open)
        row.addStretch(1)
        cl.addLayout(row)
        layout.addWidget(card)

        card, cl = self._card()
        t = QLabel("更新")
        t.setObjectName("featureTitle")
        cl.addWidget(t)
        self.update_info = QLabel("")
        self.update_info.setObjectName("muted")
        self.update_info.setWordWrap(True)
        cl.addWidget(self.update_info)
        self.cb_auto_update = QCheckBox("启动后自动检查更新（每天最多一次）")
        self.cb_auto_update.toggled.connect(self._on_auto_update_toggled)
        cl.addWidget(self.cb_auto_update)
        row = QHBoxLayout()
        btn_check = self._button("检查更新")
        btn_check.clicked.connect(lambda: self.controller.check_updates(manual=True))
        row.addWidget(btn_check)
        row.addStretch(1)
        cl.addLayout(row)
        layout.addWidget(card)

        card, cl = self._card()
        t = QLabel("启动")
        t.setObjectName("featureTitle")
        cl.addWidget(t)
        self.cb_autostart = QCheckBox("开机自动启动 WildCode 桌面整理")
        self.cb_autostart.toggled.connect(self._on_autostart_toggled)
        cl.addWidget(self.cb_autostart)
        self.cb_close_tray = QCheckBox("关闭窗口时收进托盘（关闭则直接退出程序）")
        self.cb_close_tray.toggled.connect(self._on_close_tray_toggled)
        cl.addWidget(self.cb_close_tray)
        layout.addWidget(card)
        layout.addStretch(1)
        return page

    # ------------------------------------------------------------------ 关于
    def _build_about(self):
        page, layout = self._page_base()
        card, cl = self._card()
        top = QHBoxLayout()
        top.setSpacing(16)
        logo = QLabel()
        logo.setFixedSize(84, 84)
        logo.setPixmap(controller_icon(self.controller).pixmap(80, 80))
        logo.setAlignment(Qt.AlignmentFlag.AlignCenter)
        top.addWidget(logo, 0, Qt.AlignmentFlag.AlignTop)
        col = QVBoxLayout()
        col.setSpacing(5)
        name = QLabel(appinfo.APP_TITLE)
        name.setObjectName("aboutTitle")
        col.addWidget(name)
        ver = QLabel("v%s · Windows 10 / 11 · 安装版 / 便携版 / 目录版" % appinfo.version_text())
        ver.setObjectName("sectionSub")
        col.addWidget(ver)
        desc = QLabel("把系统桌面图标藏起来，换成贴在壁纸上的半透明分区。自动归类、拖拽排序、映射真实文件夹、把桌面大文件收纳到其他盘，卸载前自动还原。纯本地运行，不登录、无广告、没有会员。")
        desc.setObjectName("heroSub")
        desc.setWordWrap(True)
        col.addWidget(desc)
        pills = QHBoxLayout()
        pills.setSpacing(6)
        for text in ("PySide6", "Win32 原生调用", "纯本地运行"):
            p = QLabel(text)
            p.setObjectName("pill")
            pills.addWidget(p)
        pills.addStretch(1)
        col.addLayout(pills)
        top.addLayout(col, 1)
        cl.addLayout(top)
        layout.addWidget(card)

        card, cl = self._card()
        t = QLabel("官网与反馈")
        t.setObjectName("featureTitle")
        cl.addWidget(t)
        links = [
            ("产品官网  organizer.wildcode.cn", appinfo.WEBSITE_URL),
            ("WildCode 主页  wildcode.cn", "https://wildcode.cn"),
            ("GitHub 仓库  KBrown102/wildcode-desktop-organizer", appinfo.APP_URL),
            ("邮件反馈  %s" % appinfo.FEEDBACK_EMAIL, "mailto:%s" % appinfo.FEEDBACK_EMAIL),
        ]
        for label, url in links:
            btn = QPushButton(label + "  ↗")
            btn.setObjectName("linkBtn")
            btn.setCursor(Qt.CursorShape.PointingHandCursor)
            btn.clicked.connect(lambda _c=False, u=url: _open_url(u))
            cl.addWidget(btn)
        layout.addWidget(card)

        card, cl = self._card()
        t = QLabel("WildCode 桌面工具系列")
        t.setObjectName("featureTitle")
        cl.addWidget(t)
        series = QLabel("桌面壁纸 · 工具箱 · 桌面整理 · 获客雷达\n四款 Windows 桌面工具，各有独立官网与安装包，统一图标、托盘菜单和窗口风格。")
        series.setObjectName("featureDesc")
        series.setWordWrap(True)
        cl.addWidget(series)
        row = QHBoxLayout()
        btn_home = self._button("逛 WildCode 主页", "primary")
        btn_home.clicked.connect(lambda: _open_url("https://wildcode.cn"))
        row.addWidget(btn_home)
        btn_upd = self._button("检查更新")
        btn_upd.clicked.connect(lambda: self.controller.check_updates(manual=True))
        row.addWidget(btn_upd)
        row.addStretch(1)
        cl.addLayout(row)
        layout.addWidget(card)

        foot = QLabel("© 2026 WildCode 野码 · %s v%s" % (appinfo.APP_TITLE, appinfo.version_text()))
        foot.setObjectName("muted")
        foot.setAlignment(Qt.AlignmentFlag.AlignCenter)
        layout.addWidget(foot)
        layout.addStretch(1)
        return page

    # ------------------------------------------------------------------ 刷新
    def refresh(self):
        self._loading = True
        try:
            store = self.store
            active = bool(store.active)
            self.ov_status.setText(
                "整理已开启：系统桌面图标已隐藏，桌面显示分区面板" if active
                else "整理已关闭：正在显示系统桌面图标")
            self.ov_toggle.setText("关闭桌面整理" if active else "开启桌面整理")
            self.stat_items.setText(str(len(self.controller.items)))
            self.stat_zones.setText(str(len(store.zones)))
            self.stat_theme.setText(store.theme().get("name") or store.theme_id)
            cfg = storage.conf(store)
            storage_on = bool(cfg.get("enabled") and cfg.get("root"))
            self.stat_storage.setText("已开启" if storage_on else "未开启")
            self.zones_info.setText("当前共 %d 个分区 · 点击下方按钮会同步到桌面面板" % len(store.zones))
            self._refresh_zones()
            for tid, card in self._theme_cards.items():
                card.set_selected(tid == store.theme_id)

            self.cb_active.setChecked(active)
            self.cb_snap.setChecked(bool(store.snap))
            self.cb_system.setChecked(bool(store.show_system))
            self.cb_auto_update.setChecked(bool(updater.state(store).get("auto", True)))
            self.cb_autostart.setChecked(bool(win32desk.is_autostart_enabled()))
            self.cb_close_tray.setChecked(bool(store.close_to_tray))
            if storage_on:
                self.storage_info.setText(
                    "收收纳根目录：%s\n自动收纳：%s · 大小阈值：%s MB · 文件会按类型搬进子目录，可从托盘撤销。"
                    % (cfg.get("root") or "", "已开启" if cfg.get("auto") else "关闭",
                       cfg.get("min_size_mb", 10)))
                self.btn_storage_open.setEnabled(True)
            else:
                self.storage_info.setText(
                    "还没有开启收纳。点「打开收纳设置向导…」选一个其他盘的目录，桌面大文件就能按类型搬过去，卸载前自动还原或留快捷方式。")
                self.btn_storage_open.setEnabled(False)
            self.update_info.setText(
                "当前版本 v%s · 上次检查：%s · 更新源：%s"
                % (appinfo.version_text(), updater.last_check_text(store),
                   updater.repo_name(store) or "未设置"))
        finally:
            self._loading = False

    def showEvent(self, event):  # noqa: N802
        super().showEvent(event)
        self.refresh()

    # ------------------------------------------------------------------ 动作
    def _toggle_active(self):
        self.controller.set_active(not self.store.active)
        self.refresh()

    def _on_active_toggled(self, checked):
        if self._loading:
            return
        if checked != bool(self.store.active):
            self.controller.set_active(checked)
        self.refresh()

    def _on_snap_toggled(self, checked):
        if self._loading:
            return
        self.controller._toggle_snap(checked)
        self.refresh()

    def _on_system_toggled(self, checked):
        if self._loading:
            return
        self.controller.set_show_system(checked)
        self.refresh()

    def _on_auto_update_toggled(self, checked):
        if self._loading:
            return
        self.controller._toggle_auto_update(checked)
        self.refresh()

    def _on_autostart_toggled(self, checked):
        if self._loading:
            return
        self.controller._toggle_autostart(checked)
        self.refresh()

    def _on_close_tray_toggled(self, checked):
        if self._loading:
            return
        self.controller._toggle_close_to_tray(checked)
        self.refresh()

    def _organize_all(self):
        self.controller.organize_all()
        self.refresh()

    def _new_zone(self):
        self.controller.new_zone()
        self.refresh()
        self.show_page("zones")

    def _pick_folder(self):
        self.controller.pick_mapped_folder()
        self.refresh()

    def _delete_zone(self, zid):
        self.controller.delete_zone(zid)
        self.refresh()

    def _pick_theme(self, theme_id):
        self.controller.set_theme(theme_id)
        self.refresh()

    def _open_storage(self):
        self.controller.open_storage_wizard()
        self.refresh()

    def _open_storage_folder(self):
        cfg = storage.conf(self.store)
        root = cfg.get("root") or ""
        if root and os.path.isdir(root):
            self.controller.open_path_in_explorer(root)


def controller_icon(controller):
    """拿主程序图标（托盘 / 标题栏共用）。"""
    try:
        return controller.make_window_icon()
    except Exception:  # noqa: BLE001
        return QIcon()