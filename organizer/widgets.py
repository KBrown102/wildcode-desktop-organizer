# -*- coding: utf-8 -*-
"""桌面层界面：OverlayWindow（逐屏透明置底窗）、ZonePanel（分区面板）、IconView（图标网格）。

设计要点：
- OverlayWindow 用逐像素透明（WA_TranslucentBackground），没有边框、不进任务栏；
  通过 nativeEvent 拦 WM_WINDOWPOSCHANGING 强制贴底，永远不会盖到别的程序上面。
- ZonePanel 全部自绘（圆角、半透明、描边、按钮），不依赖系统控件外观，切换皮肤即时生效。
- 图标用系统图像列表的 256px 版本缩放，高分屏也清楚。
"""

from __future__ import annotations

import ctypes
import ctypes.wintypes as wt
import logging
import os

from PySide6.QtCore import QEvent, QMimeData, QPoint, QPointF, QRect, QRectF, QSize, Qt, QTimer
from PySide6.QtGui import (
    QAction, QActionGroup, QBrush, QColor, QCursor, QDrag, QFont, QFontMetrics, QLinearGradient,
    QPainter, QPainterPath, QPen, QPixmap, QRegion,
)
from PySide6.QtWidgets import QDialog, QHBoxLayout, QLabel, QLineEdit, QMenu, QPushButton, QSlider, QVBoxLayout, QWidget

from . import shellmenu
from . import storage
from . import store as store_mod
from . import theme as theme_mod
from . import win32desk

log = logging.getLogger("wc_organizer")

MIME_ITEM = "application/x-wc-desktop-item"
HEADER_H = store_mod.HEADER_H
SEARCH_H = 32
GRID_CELL_W = store_mod.CELL_W
GRID_CELL_H = store_mod.CELL_H
GRID_PAD = store_mod.GRID_PAD
ICON_SIZE = 44
LIST_ROW_H = 38
BTN_SIZE = 28

MDL2 = "Segoe MDL2 Assets"
GLYPH_SEARCH = "\uE721"
GLYPH_UNLOCK = "\uE785"
GLYPH_LOCK = "\uE72E"
GLYPH_COLLAPSE = "\uE70E"
GLYPH_EXPAND = "\uE70D"
GLYPH_MORE = "\uE712"

MENU_QSS = """
QMenu {
    background-color: #171b22; color: #e8ecf4; border: 1px solid #2c3442;
    padding: 6px; font-family: "Microsoft YaHei UI"; font-size: 13px;
}
QMenu::item { padding: 6px 26px 6px 12px; border-radius: 4px; }
QMenu::item:selected { background-color: #2c4a8a; }
QMenu::item:disabled { color: #667085; }
QMenu::separator { height: 1px; background: #2c3442; margin: 5px 8px; }
QMenu::indicator { width: 14px; height: 14px; margin-left: 4px; }
QMenu::right-arrow { width: 10px; height: 10px; }
"""


def qcolor(hex_color, alpha=255):
    color = QColor(hex_color)
    color.setAlpha(max(0, min(255, int(alpha))))
    return color


def rgba_css(hex_color, alpha):
    c = QColor(hex_color)
    return "rgba(%d, %d, %d, %.3f)" % (c.red(), c.green(), c.blue(), alpha / 255.0)


def styled_menu(parent):
    menu = QMenu(parent)
    menu.setStyleSheet(MENU_QSS)
    menu.setAttribute(Qt.WA_TranslucentBackground, False)
    return menu


def fmt_size(num):
    value = float(num or 0)
    for unit in ("B", "KB", "MB", "GB", "TB"):
        if value < 1024 or unit == "TB":
            return ("%d %s" % (value, unit)) if unit == "B" else ("%.1f %s" % (value, unit))
        value /= 1024.0
    return ""


def fmt_time(ts):
    import time as _time
    try:
        return _time.strftime("%Y-%m-%d %H:%M", _time.localtime(ts))
    except (OSError, ValueError):
        return ""


def wrap_two_lines(text, fm, width):
    """最多两行：第一行按宽度折，第二行放不下就省略号。"""
    if fm.horizontalAdvance(text) <= width:
        return [text]
    line1 = ""
    index = 0
    for ch in text:
        if fm.horizontalAdvance(line1 + ch) > width:
            break
        line1 += ch
        index += 1
    rest = text[index:]
    if not rest:
        return [line1]
    return [line1, fm.elidedText(rest, Qt.TextElideMode.ElideRight, width)]


# ===========================================================================
# 图标视图
# ===========================================================================

class IconView(QWidget):
    def __init__(self, panel):
        super().__init__(panel)
        self.panel = panel
        self.items = []
        self._hover = -1
        self._selected_keys = set()
        self._anchor_key = None
        self._scroll = 0
        self._press_index = -1
        self._press_pos = None
        self._press_button = None
        self._press_key = None
        self._press_had_multi = False
        self._drag_started = False
        self._band_start = None
        self._band_rect = None
        self._band_ctrl = False
        self._band_base = set()
        self.setMouseTracking(True)
        self.setFocusPolicy(Qt.FocusPolicy.StrongFocus)
        self.setAttribute(Qt.WidgetAttribute.WA_TranslucentBackground, True)

    # ---- 数据 ----
    @property
    def _selected(self):
        """兼容旧代码：仅单选时返回选中项的 key，多选或未选返回 None。"""
        if len(self._selected_keys) == 1:
            return next(iter(self._selected_keys))
        return None

    @_selected.setter
    def _selected(self, value):
        self._selected_keys = {value} if value else set()
        self._anchor_key = value if value else None
        self._band_rect = None
        self._band_start = None

    def set_items(self, items):
        self.items = list(items)
        valid = {it.key for it in self.items}
        self._selected_keys &= valid
        if self._anchor_key not in valid:
            self._anchor_key = None
        if self._press_key not in valid:
            self._press_key = None
        self._clamp_scroll()
        self.update()

    def selected_item(self):
        for it in self.items:
            if it.key in self._selected_keys:
                return it
        return None

    def selected_items(self):
        return [it for it in self.items if it.key in self._selected_keys]

    def selected_keys(self):
        return [it.key for it in self.items if it.key in self._selected_keys]

    def clear_selection(self, update=True):
        self._selected_keys.clear()
        self._anchor_key = None
        self._band_start = None
        self._band_rect = None
        self._press_had_multi = False
        if update:
            self.update()

    def select_all(self):
        self._focus_panel()
        self._selected_keys = {it.key for it in self.items}
        self._anchor_key = self.items[0].key if self.items else None
        self._band_start = None
        self._band_rect = None
        self.update()

    def _focus_panel(self):
        """清掉其他分区的选中态，保证同一时间只有一个分区处于多选状态。"""
        try:
            self.setFocus(Qt.FocusReason.MouseFocusReason)
            for panel in self.panel.overlay.panels.values():
                if panel is not self.panel:
                    panel.icon_view.clear_selection(update=True)
        except Exception:  # noqa: BLE001
            pass

    def _is_list(self):
        return self.panel.zone.get("view") == "list"

    def _cols(self):
        if self._is_list():
            return 1
        return max(1, self.width() // GRID_CELL_W)

    def _cell_size(self):
        if self._is_list():
            return self.width(), LIST_ROW_H
        cols = self._cols()
        return max(1, self.width() // cols), GRID_CELL_H

    def _content_height(self):
        if not self.items:
            return 0
        if self._is_list():
            rows = len(self.items)
            return GRID_PAD + rows * LIST_ROW_H + GRID_PAD
        cols = self._cols()
        rows = (len(self.items) + cols - 1) // cols
        return GRID_PAD + rows * GRID_CELL_H + GRID_PAD

    def _max_scroll(self):
        return max(0, self._content_height() - self.height())

    def _clamp_scroll(self):
        self._scroll = max(0, min(self._scroll, self._max_scroll()))

    def _cell_rect(self, index):
        cw, ch = self._cell_size()
        if self._is_list():
            return QRect(0, GRID_PAD + index * ch - self._scroll, cw, ch)
        cols = self._cols()
        col = index % cols
        row = index // cols
        return QRect(col * cw, GRID_PAD + row * ch - self._scroll, cw, ch)

    def _index_at(self, pos):
        point = QPoint(pos)
        for i in range(len(self.items)):
            if self._cell_rect(i).contains(point):
                return i
        return -1

    # ---- 绘制 ----
    def paintEvent(self, _event):
        painter = QPainter(self)
        painter.setRenderHint(QPainter.RenderHint.Antialiasing, True)
        painter.setRenderHint(QPainter.RenderHint.SmoothPixmapTransform, True)
        st = self.panel.style
        if not self.items:
            font = QFont(theme_mod.DEFAULT_FONT_FAMILY)
            font.setPixelSize(max(11, st["font"] - 1))
            painter.setFont(font)
            painter.setPen(qcolor(st["muted"], 170))
            hint = self.panel.empty_hint()
            painter.drawText(self.rect(), Qt.AlignmentFlag.AlignCenter, hint)
            self._paint_band(painter, st)
            return

        if self._is_list():
            self._paint_list(painter, st)
        else:
            self._paint_grid(painter, st)
        self._paint_band(painter, st)
        self._paint_scrollbar(painter, st)

    def _paint_band(self, painter, st):
        if self._band_rect is None:
            return
        rect = self._band_rect.normalized().intersected(self.rect())
        if rect.width() < 2 and rect.height() < 2:
            return
        painter.fillRect(rect, qcolor(st["accent"], 42))
        painter.setPen(QPen(qcolor(st["accent"], 190), 1))
        painter.setBrush(Qt.BrushStyle.NoBrush)
        painter.drawRect(rect.adjusted(0, 0, -1, -1))
        painter.setBrush(Qt.BrushStyle.NoBrush)

    def _paint_selection(self, painter, rect, st, active):
        if not active:
            return
        path = QPainterPath()
        path.addRoundedRect(QRectF(rect).adjusted(2, 2, -2, -2), 12, 12)
        painter.fillPath(path, qcolor(st["accent"], 44))
        painter.setPen(QPen(qcolor(st["accent"], 140), 1))
        painter.drawPath(path)

    def _paint_grid(self, painter, st):
        view_h = self.height()
        label_font = QFont(theme_mod.DEFAULT_FONT_FAMILY)
        label_font.setPixelSize(max(10, st["font"]))
        fm = QFontMetrics(label_font)
        for i, item in enumerate(self.items):
            cell = self._cell_rect(i)
            if cell.bottom() < 0 or cell.top() > view_h:
                continue
            hovered = i == self._hover
            selected = item.key in self._selected_keys
            self._paint_selection(painter, cell, st, hovered or selected)

            pix = self.panel.overlay.icons.icon(item)
            icon_rect = QRect(0, 0, ICON_SIZE, ICON_SIZE)
            icon_rect.moveCenter(QPoint(cell.center().x(), cell.top() + 8 + ICON_SIZE // 2))
            target = QRect(icon_rect)
            if pix.width() > 0 and pix.height() > 0:
                # 44px 展示，256px 源图有缩放收益；32px 图标保持 1:1 更清晰
                src = max(pix.width(), pix.height())
                if src >= 64:
                    target = QRect(icon_rect.x() - 4, icon_rect.y() - 4, ICON_SIZE + 8, ICON_SIZE + 8)
                painter.drawPixmap(target, pix)

            painter.setFont(label_font)
            painter.setPen(qcolor(st["title"] if selected else st["text"], 245))
            text_rect = QRect(cell.left() + 3, cell.top() + 8 + ICON_SIZE + 6, cell.width() - 6, fm.lineSpacing() * 2 + 2)
            lines = wrap_two_lines(item.name, fm, text_rect.width())
            line_y = text_rect.top()
            for line in lines[:2]:
                painter.drawText(QRect(text_rect.left(), line_y, text_rect.width(), fm.lineSpacing()),
                                 int(Qt.AlignmentFlag.AlignHCenter | Qt.AlignmentFlag.AlignVCenter), line)
                line_y += fm.lineSpacing()

    def _paint_list(self, painter, st):
        view_h = self.height()
        name_font = QFont(theme_mod.DEFAULT_FONT_FAMILY)
        name_font.setPixelSize(max(11, st["font"]))
        fm = QFontMetrics(name_font)
        meta_font = QFont(theme_mod.DEFAULT_FONT_FAMILY)
        meta_font.setPixelSize(max(10, st["font"] - 2))
        for i, item in enumerate(self.items):
            row = self._cell_rect(i)
            if row.bottom() < 0 or row.top() > view_h:
                continue
            selected = item.key in self._selected_keys
            active = (i == self._hover) or selected
            if active:
                path = QPainterPath()
                path.addRoundedRect(QRectF(row).adjusted(2, 2, -2, -2), 8, 8)
                painter.fillPath(path, qcolor(st["accent"], 40 if not selected else 70))
            pix = self.panel.overlay.icons.icon(item)
            icon_rect = QRect(row.left() + 10, row.center().y() - 12, 24, 24)
            painter.drawPixmap(icon_rect, pix)
            painter.setFont(name_font)
            painter.setPen(qcolor(st["title"] if selected else st["text"], 245))
            meta = ""
            if item.virtual:
                meta = "系统"
            elif item.is_dir:
                meta = "文件夹"
            else:
                meta = fmt_size(item.size) if item.size else (item.ext.upper() if item.ext else "")
            meta_w = 0
            if meta:
                painter.setFont(meta_font)
                painter.setPen(qcolor(st["muted"], 200))
                meta_w = QFontMetrics(meta_font).horizontalAdvance(meta) + 14
                painter.drawText(QRect(row.right() - meta_w - 8, row.top(), meta_w, row.height()),
                                 int(Qt.AlignmentFlag.AlignRight | Qt.AlignmentFlag.AlignVCenter), meta)
            painter.setFont(name_font)
            painter.setPen(qcolor(st["text"], 245))
            name_rect = QRect(row.left() + 42, row.top(), row.width() - 42 - meta_w - 12, row.height())
            painter.drawText(name_rect, int(Qt.AlignmentFlag.AlignLeft | Qt.AlignmentFlag.AlignVCenter),
                             fm.elidedText(item.name, Qt.TextElideMode.ElideRight, name_rect.width()))

    def _paint_scrollbar(self, painter, st):
        max_scroll = self._max_scroll()
        if max_scroll <= 0:
            return
        track_h = self.height() - 8
        content_h = max(1, self._content_height())
        thumb_h = max(26, int(track_h * self.height() / content_h))
        travel = track_h - thumb_h
        thumb_y = 4 + int(travel * (self._scroll / max_scroll))
        painter.setPen(Qt.PenStyle.NoPen)
        painter.setBrush(qcolor(st["muted"], 70))
        painter.drawRoundedRect(QRectF(self.width() - 6, thumb_y, 3, thumb_h), 1.5, 1.5)

    # ---- 交互 ----
    def wheelEvent(self, event):
        delta = event.angleDelta().y()
        if delta:
            step = LIST_ROW_H * 2 if self._is_list() else GRID_CELL_H * 0.8
            self._scroll -= int(delta / 120.0 * step)
            self._clamp_scroll()
            self.update()
            event.accept()
        else:
            super().wheelEvent(event)

    def mousePressEvent(self, event):
        index = self._index_at(event.position().toPoint())
        pos = event.position().toPoint()
        global_pos = event.globalPosition().toPoint()
        self._press_button = event.button()
        self._drag_started = False
        if event.button() != Qt.MouseButton.LeftButton:
            event.accept()
            return

        self._focus_panel()
        self._press_pos = global_pos
        mods = event.modifiers()
        ctrl = bool(mods & Qt.KeyboardModifier.ControlModifier)
        shift = bool(mods & Qt.KeyboardModifier.ShiftModifier)
        self._press_had_multi = False
        self._band_start = None
        self._band_rect = None

        if index >= 0:
            key = self.items[index].key
            self._press_index = index
            self._press_key = key
            keys_in_order = [it.key for it in self.items]
            if shift and self._anchor_key in keys_in_order:
                anchor_index = keys_in_order.index(self._anchor_key)
                lo, hi = sorted((anchor_index, index))
                range_keys = set(keys_in_order[lo:hi + 1])
                self._selected_keys = (self._selected_keys | range_keys) if ctrl else range_keys
            elif ctrl:
                if key in self._selected_keys:
                    self._selected_keys.discard(key)
                    # 刚取消选中的项目不再作为拖拽起点，避免拖动已取消的项
                    self._press_index = -1
                else:
                    self._selected_keys.add(key)
                self._anchor_key = key
            else:
                if key not in self._selected_keys:
                    self._selected_keys = {key}
                    self._anchor_key = key
                else:
                    # 在已选中的项目上按下时保留整组选中，松手未拖动再收成单项
                    self._press_had_multi = len(self._selected_keys) > 1
                    self._anchor_key = key
        else:
            # 空白处按下开始框选；Ctrl 用于追加框选
            self._press_index = -1
            self._press_key = None
            self._band_start = pos
            self._band_ctrl = ctrl
            self._band_base = set(self._selected_keys) if ctrl else set()
            if not ctrl:
                self._selected_keys.clear()
                self._anchor_key = None
        self.update()
        event.accept()

    def mouseMoveEvent(self, event):
        global_pos = event.globalPosition().toPoint()
        if self._band_start is not None:
            if event.buttons() & Qt.MouseButton.LeftButton:
                pos = event.position().toPoint()
                diff = pos - self._band_start
                if diff.manhattanLength() >= 4:
                    band = QRect(self._band_start, pos).normalized()
                    self._band_rect = band
                    picked = {
                        self.items[i].key for i in range(len(self.items))
                        if self._cell_rect(i).adjusted(2, 2, -2, -2).intersects(band)
                    }
                    self._selected_keys = (
                        (self._band_base | picked) if self._band_ctrl else picked
                    )
                self.update()
                event.accept()
                return
            self._band_start = None
            self._band_rect = None

        if self._drag_started:
            self.panel.overlay.update_item_drag(global_pos)
            event.accept()
            return
        index = self._index_at(event.position().toPoint())
        if index != self._hover:
            self._hover = index
            self.update()
        if (self._press_button == Qt.MouseButton.LeftButton and self._press_index >= 0
                and not self._drag_started and self._press_pos is not None):
            moved = (global_pos - self._press_pos).manhattanLength()
            if moved >= 8:
                self._drag_started = True
                self._start_drag(self._press_index, global_pos)
                self.panel.overlay.update_item_drag(global_pos)

    def mouseReleaseEvent(self, event):
        if self._drag_started:
            self._drag_started = False
            self.panel.overlay.finish_item_drag(event.globalPosition().toPoint())
        elif self._band_start is not None:
            self._band_start = None
            self._band_rect = None
            self._band_base = set()
            self._band_ctrl = False
        elif self._press_had_multi and self._press_key:
            if any(it.key == self._press_key for it in self.items):
                self._selected_keys = {self._press_key}
        self._press_button = None
        self._press_index = -1
        self._press_pos = None
        self._press_key = None
        self._press_had_multi = False
        self.update()

    def keyPressEvent(self, event):
        if (event.key() == Qt.Key.Key_A
                and (event.modifiers() & Qt.KeyboardModifier.ControlModifier)):
            self.select_all()
            event.accept()
            return
        if event.key() == Qt.Key.Key_Escape:
            self.clear_selection()
            event.accept()
            return
        super().keyPressEvent(event)

    def mouseDoubleClickEvent(self, event):
        index = self._index_at(event.position().toPoint())
        if index >= 0 and event.button() == Qt.MouseButton.LeftButton:
            self.panel.overlay.open_item(self.items[index])
        event.accept()

    def leaveEvent(self, _event):
        if self._hover != -1:
            self._hover = -1
            self.update()

    def contextMenuEvent(self, event):
        # 注意：QContextMenuEvent 只有 pos()/globalPos()，没有 position()（之前写成 position() 右键会抛异常、菜单弹不出来）
        index = self._index_at(event.pos())
        if index >= 0:
            item = self.items[index]
            self._focus_panel()
            self._band_start = None
            self._band_rect = None
            if item.key not in self._selected_keys:
                self._selected_keys = {item.key}
                self._anchor_key = item.key
            self.update()
            self.panel.show_item_menu(item, event.globalPos())
        else:
            self.panel.show_header_menu(event.globalPos())
        event.accept()

    def _start_drag(self, index, global_pos=None):
        if self.panel.zone.get("locked"):
            return
        if not (0 <= index < len(self.items)):
            return
        item = self.items[index]
        if global_pos is None:
            global_pos = QCursor.pos()
        keys = self.selected_keys() if item.key in self._selected_keys else [item.key]
        if item.key not in keys:
            keys.insert(0, item.key)
        # 分区与桌面自由区都在同一个全屏 overlay 里，直接用鼠标抓取做内部拖拽，
        # 不走 Windows OLE 的 QDrag，避免透明桌面层收不到拖放事件、指针出现禁止符号。
        self.panel.overlay.begin_item_drag(
            item, global_pos, source_zone=self.panel.zone["id"], source="panel", keys=keys)


# ===========================================================================
# 分区面板
# ===========================================================================

SNAP_THRESHOLD = 12


def _closest_snap(value, candidates, threshold):
    """candidates: [(目标位置, 参考线坐标)]；返回 (位移, 参考线) 或 None。"""
    best = None
    for target, guide in candidates:
        delta = target - value
        if abs(delta) <= threshold and (best is None or abs(delta) < abs(best[0])):
            best = (delta, guide)
    return best


def snap_position(x, y, w, h, rects, bounds, threshold=SNAP_THRESHOLD):
    """拖动分区时的磁吸：元素边缘/中线对齐屏幕可用区和其它分区，也支持贴边相邻。

    返回 (x, y, 竖参考线或 None, 横参考线或 None)。
    """
    left = int(bounds.left())
    top = int(bounds.top())
    right = left + int(bounds.width())
    bottom = top + int(bounds.height())
    vx = [
        (left, left),
        (right - w, right),
        (left + (bounds.width() - w) // 2, left + bounds.width() // 2),
    ]
    hy = [
        (top, top),
        (bottom - h, bottom),
        (top + (bounds.height() - h) // 2, top + bounds.height() // 2),
    ]
    for rect in rects:
        ox, oy = int(rect.x()), int(rect.y())
        ow, oh = int(rect.width()), int(rect.height())
        vx.extend([
            (ox, ox),
            (ox + ow - w, ox + ow),
            (ox + (ow - w) // 2, ox + ow // 2),
            (ox + ow, ox + ow),
            (ox - w, ox),
        ])
        hy.extend([
            (oy, oy),
            (oy + oh - h, oy + oh),
            (oy + (oh - h) // 2, oy + oh // 2),
            (oy + oh, oy + oh),
            (oy - h, oy),
        ])
    bx = _closest_snap(x, vx, threshold)
    by = _closest_snap(y, hy, threshold)
    nx = x + (bx[0] if bx else 0)
    ny = y + (by[0] if by else 0)
    return int(round(nx)), int(round(ny)), (bx[1] if bx else None), (by[1] if by else None)


def snap_size(x, y, w, h, rects, bounds, threshold=SNAP_THRESHOLD):
    """拖右下角改大小时的磁吸：右边缘 / 下边缘对齐屏幕可用区和其它分区边缘、中线。"""
    left = int(bounds.left())
    top = int(bounds.top())
    right = left + int(bounds.width())
    bottom = top + int(bounds.height())
    vx = [(right, right), (left, left), (left + bounds.width() // 2, left + bounds.width() // 2)]
    hy = [(bottom, bottom), (top, top), (top + bounds.height() // 2, top + bounds.height() // 2)]
    for rect in rects:
        ox, oy = int(rect.x()), int(rect.y())
        ow, oh = int(rect.width()), int(rect.height())
        vx.extend([(ox, ox), (ox + ow, ox + ow), (ox + ow // 2, ox + ow // 2)])
        hy.extend([(oy, oy), (oy + oh, oy + oh), (oy + oh // 2, oy + oh // 2)])
    bx = _closest_snap(x + w, vx, threshold)
    by = _closest_snap(y + h, hy, threshold)
    nw = w + (bx[0] if bx else 0)
    nh = h + (by[0] if by else 0)
    return int(round(nw)), int(round(nh)), (bx[1] if bx else None), (by[1] if by else None)


class SnapGuides(QWidget):
    """拖动 / 缩放时盖在各分区上面的对齐参考线层。"""

    def __init__(self, parent):
        super().__init__(parent)
        self._v = []
        self._h = []
        self.setAttribute(Qt.WidgetAttribute.WA_TransparentForMouseEvents, True)
        self.setAttribute(Qt.WidgetAttribute.WA_TranslucentBackground, True)
        self.hide()

    @staticmethod
    def _list(value):
        if value is None:
            return []
        if isinstance(value, (list, tuple, set)):
            return [float(v) for v in value if v is not None]
        return [float(value)]

    def set_lines(self, vertical=None, horizontal=None):
        self._v = self._list(vertical)
        self._h = self._list(horizontal)
        if not self._v and not self._h:
            self.hide()
            return
        parent = self.parentWidget()
        if parent is not None:
            self.setGeometry(parent.rect())
            self.raise_()
        self.show()
        self.update()

    def clear(self):
        if self._v or self._h or self.isVisible():
            self._v, self._h = [], []
            self.hide()

    def paintEvent(self, _event):
        if not self._v and not self._h:
            return
        painter = QPainter(self)
        painter.setRenderHint(QPainter.RenderHint.Antialiasing, True)
        w, h = self.width(), self.height()
        for x in self._v:
            x = min(max(x, 0.5), w - 0.5)
            painter.setPen(QPen(QColor(91, 140, 255, 55), 4))
            painter.drawLine(QPointF(x, 0), QPointF(x, h))
            painter.setPen(QPen(QColor(150, 190, 255, 235), 1))
            painter.drawLine(QPointF(x, 0), QPointF(x, h))
        for y in self._h:
            y = min(max(y, 0.5), h - 0.5)
            painter.setPen(QPen(QColor(91, 140, 255, 55), 4))
            painter.drawLine(QPointF(0, y), QPointF(w, y))
            painter.setPen(QPen(QColor(150, 190, 255, 235), 1))
            painter.drawLine(QPointF(0, y), QPointF(w, y))


class ZonePanel(QWidget):
    def __init__(self, overlay, zone):
        super().__init__(overlay)
        self.overlay = overlay
        self.zone = zone
        self.items = []
        self.shown = []
        self._search_open = False
        self._hover_btn = None
        self._pressed_btn = None
        self._move_origin = None
        self._resize_origin = None
        self._snap_on_drag = True
        self._drop_active = False
        self._rename_edit = None
        self._style_dialog = None
        self.missing = False  # 映射 / 收纳分区绑定的盘或文件夹是否不在了

        self.setAcceptDrops(True)
        self.setMouseTracking(True)
        self.setAttribute(Qt.WidgetAttribute.WA_TranslucentBackground, True)

        self.search_edit = QLineEdit(self)
        self.search_edit.setClearButtonEnabled(True)
        self.search_edit.textChanged.connect(self._apply_filter)
        self.search_edit.hide()

        self.icon_view = IconView(self)
        self.apply_geometry()

    # ---- 样式 ----
    @property
    def style(self):
        return theme_mod.resolve_style(self.zone, self.overlay.store.theme())

    def refresh_style(self):
        st = self.style
        font = theme_mod.DEFAULT_FONT_FAMILY
        text = st["text"]
        bg = "rgba(255,255,255,0.10)" if st["dark"] else "rgba(0,0,0,0.06)"
        border = rgba_css(st["accent"], 110)
        self.search_edit.setStyleSheet(
            "QLineEdit { background: %s; border: 1px solid %s; border-radius: 8px;"
            " padding: 2px 8px; color: %s; font-family: '%s'; font-size: %dpx;"
            " selection-background-color: %s; }"
            % (bg, border, text, font, max(11, st["font"]), rgba_css(st["accent"], 170))
        )
        self.search_edit.setPlaceholderText("在「%s」里查找" % self.zone["name"])
        self.update()

    # ---- 几何 ----
    def collapsed(self):
        return bool(self.zone.get("collapsed"))

    def apply_geometry(self):
        w = int(self.zone["w"])
        h = HEADER_H if self.collapsed() else int(self.zone["h"])
        if self._search_open and not self.collapsed():
            h += SEARCH_H
        self.setGeometry(int(self.zone["x"]), int(self.zone["y"]), w, h)
        self._layout_children()
        try:
            if self in self.overlay.panels.values():
                self.overlay.on_panels_changed()
        except Exception:  # noqa: BLE001
            pass

    def _layout_children(self):
        w, h = self.width(), self.height()
        collapsed = self.collapsed()
        self.search_edit.setVisible(self._search_open and not collapsed)
        self.icon_view.setVisible(not collapsed)
        if collapsed:
            return
        top = HEADER_H
        if self._search_open:
            self.search_edit.setGeometry(12, HEADER_H + 1, w - 24, SEARCH_H - 5)
            top += SEARCH_H
        self.icon_view.setGeometry(6, top, w - 12, max(0, h - top - 6))

    def resizeEvent(self, event):
        super().resizeEvent(event)
        self._layout_children()

    # ---- 数据 ----
    def empty_hint(self):
        """空分区 / 掉盘时面板中央显示的提示。"""
        zone = self.zone
        if zone.get("locked"):
            return "空分区"
        if storage.is_folder_zone(zone):
            if self.missing:
                path = storage.zone_path(zone)
                drive = storage.drive_tag(path)
                try:
                    drive_ok = bool(drive) and os.path.isdir(drive.rstrip("\\/") + "\\")
                except OSError:
                    drive_ok = False
                if drive and not drive_ok:
                    return "%s 未连接" % drive
                return "文件夹不在了"
            if storage.is_storage_zone(zone):
                return "把桌面文件拖进来，会搬到这里"
            return "文件夹是空的"
        if str(zone.get("id", "")).startswith("c:"):
            return "把桌面图标拖进来"
        return "暂时没有这类项"

    def set_items(self, items):
        self.items = list(items)
        self._apply_filter()

    def _apply_filter(self, *_args):
        text = self.search_edit.text().strip().casefold() if self._search_open else ""
        if text:
            self.shown = [it for it in self.items if text in it.name.casefold()]
        else:
            self.shown = list(self.items)
        self.icon_view.set_items(self.shown)
        self.update()

    # ---- 按钮 ----
    def _buttons(self):
        buttons = ["menu", "collapse", "lock"]
        if not self.collapsed() or True:
            buttons.append("search")
        return buttons

    def _btn_rects(self):
        rects = {}
        ordered = ["search", "lock", "collapse", "menu"]
        right = self.width() - 8
        for name in reversed(ordered):
            rect = QRect(right - BTN_SIZE, (HEADER_H - BTN_SIZE) // 2, BTN_SIZE, BTN_SIZE)
            rects[name] = rect
            right -= BTN_SIZE + 2
        return rects

    def _btn_at(self, pos):
        for name, rect in self._btn_rects().items():
            if rect.contains(pos):
                return name
        return None

    def _btn_glyph(self, name):
        if name == "search":
            return GLYPH_SEARCH
        if name == "lock":
            return GLYPH_LOCK if self.zone.get("locked") else GLYPH_UNLOCK
        if name == "collapse":
            return GLYPH_EXPAND if self.collapsed() else GLYPH_COLLAPSE
        return GLYPH_MORE

    def _btn_tip(self, name):
        if name == "search":
            return "在分区内查找"
        if name == "lock":
            return "已锁定：点一下解锁" if self.zone.get("locked") else "锁定位置"
        if name == "collapse":
            return "展开" if self.collapsed() else "折叠成标题条"
        return "分区菜单"

    def _on_btn(self, name):
        if name == "search":
            self.toggle_search()
        elif name == "lock":
            self.zone["locked"] = not self.zone.get("locked")
            self.overlay.store.save()
            self.update()
        elif name == "collapse":
            self.set_collapsed(not self.collapsed())
        elif name == "menu":
            rect = self._btn_rects()["menu"]
            self.show_header_menu(self.mapToGlobal(QPoint(rect.left(), rect.bottom() + 2)))

    def toggle_search(self):
        self._search_open = not self._search_open
        if not self._search_open:
            self.search_edit.blockSignals(True)
            self.search_edit.clear()
            self.search_edit.blockSignals(False)
        self.apply_geometry()
        self._apply_filter()
        if self._search_open and not self.collapsed():
            self.search_edit.setFocus(Qt.FocusReason.ShortcutFocusReason)

    def set_collapsed(self, collapsed):
        self.zone["collapsed"] = bool(collapsed)
        if collapsed and self._search_open:
            self._search_open = False
            self.search_edit.blockSignals(True)
            self.search_edit.clear()
            self.search_edit.blockSignals(False)
        self.apply_geometry()
        self._apply_filter()
        self.overlay.store.save()
        self.update()

    # ---- 重命名 ----
    def start_rename(self):
        if self._rename_edit is not None or self.zone.get("locked"):
            return
        st = self.style
        edit = QLineEdit(self)
        edit.setText(self.zone["name"])
        edit.setGeometry(10, 8, max(80, self.width() - 132), 28)
        edit.setStyleSheet(
            "QLineEdit { background: %s; color: %s; border: 1px solid %s; border-radius: 6px;"
            " padding: 2px 6px; font-family: '%s'; font-size: 14px; font-weight: 600; }"
            % ("rgba(255,255,255,0.12)" if st["dark"] else "rgba(0,0,0,0.07)",
               st["title"], rgba_css(st["accent"], 180), theme_mod.DEFAULT_FONT_FAMILY)
        )
        edit.returnPressed.connect(self._commit_rename)
        edit.installEventFilter(self)
        edit.show()
        edit.setFocus(Qt.FocusReason.MouseFocusReason)
        edit.selectAll()
        self._rename_edit = edit

    def _commit_rename(self):
        if self._rename_edit is None:
            return
        name = self._rename_edit.text().strip()
        if name:
            self.zone["name"] = name[:24]
            self.overlay.store.save()
        self._end_rename()

    def _cancel_rename(self):
        self._end_rename()

    def _end_rename(self):
        edit = self._rename_edit
        self._rename_edit = None
        if edit is not None:
            edit.removeEventFilter(self)
            edit.hide()
            edit.deleteLater()
        self.refresh_style()
        self.update()

    def eventFilter(self, obj, event):
        if obj is self._rename_edit:
            if event.type() == QEvent.Type.KeyPress and event.key() == Qt.Key.Key_Escape:
                self._cancel_rename()
                return True
            if event.type() == QEvent.Type.FocusOut:
                QTimer.singleShot(0, self._commit_rename)
                return False
        return super().eventFilter(obj, event)

    # ---- 外观对话框 ----
    def open_style_dialog(self):
        if self._style_dialog is not None:
            self._style_dialog.raise_()
            self._style_dialog.activateWindow()
            return
        dlg = ZoneStyleDialog(self)
        self._style_dialog = dlg
        dlg.exec()
        self._style_dialog = None
        self.refresh_style()

    # ---- 自绘 ----
    def paintEvent(self, _event):
        painter = QPainter(self)
        painter.setRenderHint(QPainter.RenderHint.Antialiasing, True)
        st = self.style
        w, h = self.width(), self.height()
        radius = float(st["radius"])
        body = QRectF(0.5, 0.5, w - 1.0, h - 1.0)
        path = QPainterPath()
        path.addRoundedRect(body, radius, radius)

        bg = QColor(st["panel"])
        bg.setAlphaF(max(5.0, min(100.0, float(st["opacity"]))) / 100.0)
        painter.fillPath(path, bg)

        # 顶部一道很淡的高光，让半透明面板不像一块平涂色块
        painter.save()
        painter.setClipPath(path)
        if st["dark"]:
            grad = QLinearGradient(0, 0, 0, min(h, 110))
            grad.setColorAt(0.0, QColor(255, 255, 255, 20))
            grad.setColorAt(1.0, QColor(255, 255, 255, 0))
            painter.fillRect(QRectF(0, 0, w, min(h, 110)), QBrush(grad))
            painter.fillRect(QRectF(0, h - 46, w, 46), QColor(0, 0, 0, 26))
        else:
            grad = QLinearGradient(0, 0, 0, min(h, 110))
            grad.setColorAt(0.0, QColor(255, 255, 255, 120))
            grad.setColorAt(1.0, QColor(255, 255, 255, 0))
            painter.fillRect(QRectF(0, 0, w, min(h, 110)), QBrush(grad))
        painter.restore()

        if self._drop_active and not self.zone.get("locked"):
            pen = QPen(qcolor(st["accent"], 230), 2)
        else:
            pen = QPen(qcolor(st["border"], st["border_a"]), 1)
        painter.setPen(pen)
        painter.setBrush(Qt.BrushStyle.NoBrush)
        painter.drawPath(path)

        # 拖入高亮时补一圈淡光
        if self._drop_active and not self.zone.get("locked"):
            glow = QPen(qcolor(st["accent"], 60), 5)
            painter.setPen(glow)
            painter.drawPath(path)

        # ---- 标题栏 ----
        title_font = QFont(theme_mod.DEFAULT_FONT_FAMILY)
        title_font.setPixelSize(max(12, int(st["font"]) + 2))
        title_font.setWeight(QFont.Weight.DemiBold)
        painter.setFont(title_font)
        tmetrics = QFontMetrics(title_font)

        count_text = str(len(self.shown)) if self.shown is not self.items else str(len(self.items))
        if self._search_open and self.search_edit.text().strip():
            count_text = "%d / %d" % (len(self.shown), len(self.items))
        btns = self._btn_rects()
        left_x = 16
        right_limit = btns["search"].left() - 10
        count_color = qcolor(st["muted"], 230)
        meta_font = QFont(theme_mod.DEFAULT_FONT_FAMILY)
        meta_font.setPixelSize(max(11, int(st["font"]) - 1))
        painter.setFont(meta_font)
        cmetrics = QFontMetrics(meta_font)
        count_w = cmetrics.horizontalAdvance(count_text)
        painter.setPen(count_color)
        painter.drawText(QRect(0, 0, right_limit - count_w - 6, HEADER_H),
                         int(Qt.AlignmentFlag.AlignRight | Qt.AlignmentFlag.AlignVCenter), count_text)

        painter.setFont(title_font)
        painter.setPen(qcolor(st["title"], 250))
        title_w = max(20, right_limit - count_w - 10 - left_x)
        title = tmetrics.elidedText(self.zone["name"], Qt.TextElideMode.ElideRight, title_w)
        painter.drawText(QRect(left_x, 0, title_w, HEADER_H),
                         int(Qt.AlignmentFlag.AlignLeft | Qt.AlignmentFlag.AlignVCenter), title)

        # 按钮
        glyph_font = QFont(MDL2)
        glyph_font.setPixelSize(13)
        painter.setFont(glyph_font)
        for name, rect in btns.items():
            hovered = name == self._hover_btn
            pressed = name == self._pressed_btn
            active_lock = name == "lock" and self.zone.get("locked")
            if hovered or pressed or active_lock:
                hl = QPainterPath()
                hl.addRoundedRect(QRectF(rect).adjusted(1, 1, -1, -1), 7, 7)
                if active_lock and not hovered:
                    painter.fillPath(hl, qcolor(st["accent"], 56))
                else:
                    painter.fillPath(hl, QColor(255, 255, 255, 34 if st["dark"] else 24) if not pressed else qcolor(st["accent"], 90))
            color = qcolor(st["accent"] if active_lock else st["title"], 240 if (hovered or active_lock) else 185)
            painter.setPen(color)
            painter.drawText(rect, int(Qt.AlignmentFlag.AlignCenter), self._btn_glyph(name))

        # 调整大小的小把手
        if not self.collapsed() and not self.zone.get("locked"):
            painter.setPen(QPen(qcolor(st["muted"], 130), 1.4))
            bx, by = w - 6, h - 6
            for step in (4, 8):
                painter.drawLine(QPointF(bx - step, by - 1), QPointF(bx - 1, by - step))

    # ---- 鼠标 ----
    def _snap_active(self, event):
        """设置里开了吸附，且没有按住 Alt 临时关闭。"""
        try:
            enabled = bool(self.overlay.store.snap)
        except Exception:  # noqa: BLE001
            enabled = True
        return enabled and not (event.modifiers() & Qt.KeyboardModifier.AltModifier)

    def _grip_at(self, pos):
        if self.collapsed() or self.zone.get("locked"):
            return False
        return pos.x() >= self.width() - 18 and pos.y() >= self.height() - 18

    def mousePressEvent(self, event):
        pos = event.position().toPoint()
        if event.button() == Qt.MouseButton.LeftButton:
            btn = self._btn_at(pos) if pos.y() < HEADER_H else None
            if btn:
                self._pressed_btn = btn
                self.update()
                return
            if self._grip_at(pos):
                self._resize_origin = (event.globalPosition().toPoint(), self.zone["w"], self.zone["h"])
                self.overlay.begin_panel_interaction()
                return
            if pos.y() < HEADER_H and not self.zone.get("locked"):
                self._move_origin = (event.globalPosition().toPoint(), self.zone["x"], self.zone["y"])
                self.overlay.begin_panel_interaction()
                self.raise_()
                return
        super().mousePressEvent(event)

    def mouseMoveEvent(self, event):
        pos = event.position().toPoint()
        hover = self._btn_at(pos) if pos.y() < HEADER_H else None
        if hover != self._hover_btn:
            self._hover_btn = hover
            self.update()
        # 指针保持系统默认箭头：不按位置改光标形状（拖动 / 缩放功能不受影响）

        if self._move_origin is not None:
            origin, ox, oy = self._move_origin
            delta = event.globalPosition().toPoint() - origin
            max_x = max(0, self.overlay.width() - 80)
            max_y = max(0, self.overlay.height() - 40)
            nx = max(-self.width() + 120, min(ox + delta.x(), max_x))
            ny = max(0, min(oy + delta.y(), max_y))
            if self._snap_active(event):
                rects = self.overlay.snap_rects(exclude_id=self.zone.get("id"))
                bounds = self.overlay.snap_bounds()
                nx, ny, guide_v, guide_h = snap_position(
                    int(nx), int(ny), self.width(), self.height(), rects, bounds)
                nx = max(-self.width() + 120, min(nx, max_x))
                ny = max(0, min(ny, max_y))
                self.overlay.show_snap_guides(guide_v, guide_h)
            else:
                self.overlay.hide_snap_guides()
            self.zone["x"], self.zone["y"] = int(nx), int(ny)
            self.move(int(nx), int(ny))
            self.overlay.on_panels_changed()
        elif self._resize_origin is not None:
            origin, ow, oh = self._resize_origin
            delta = event.globalPosition().toPoint() - origin
            bounds = self.overlay.snap_bounds()
            max_w = max(260, min(960, bounds.right() + 1 - int(self.zone["x"])))
            max_h = max(150, bounds.bottom() + 1 - int(self.zone["y"]))
            nw = max(260, min(ow + delta.x(), max_w))
            nh = max(150, min(oh + delta.y(), max_h))
            if self._snap_active(event):
                rects = self.overlay.snap_rects(exclude_id=self.zone.get("id"))
                nw, nh, guide_v, guide_h = snap_size(
                    int(self.zone["x"]), int(self.zone["y"]), nw, nh, rects, bounds)
                nw = max(260, min(nw, max_w))
                nh = max(150, min(nh, max_h))
                self.overlay.show_snap_guides(guide_v, guide_h)
            else:
                self.overlay.hide_snap_guides()
            self.zone["w"] = int(nw)
            self.zone["h"] = int(nh)
            self.apply_geometry()
            self.overlay.on_panels_changed()
            self.update()

    def mouseReleaseEvent(self, event):
        if self._pressed_btn is not None:
            btn = self._pressed_btn
            self._pressed_btn = None
            pos = event.position().toPoint()
            if self._btn_at(pos) == btn:
                self._on_btn(btn)
            self.update()
            return
        if self._move_origin is not None or self._resize_origin is not None:
            self._move_origin = None
            self._resize_origin = None
            self.overlay.hide_snap_guides()
            self.overlay.store.save()
            self.overlay.end_panel_interaction()
            self.overlay.relayout_desktop()

    def mouseDoubleClickEvent(self, event):
        pos = event.position().toPoint()
        if event.button() == Qt.MouseButton.LeftButton and pos.y() < HEADER_H and not self._btn_at(pos):
            self.start_rename()

    def leaveEvent(self, _event):
        if self._hover_btn:
            self._hover_btn = None
            self.update()

    def contextMenuEvent(self, event):
        pos = event.pos()
        if pos.y() < HEADER_H and not self.collapsed():
            self.show_header_menu(event.globalPos())
        else:
            self.show_header_menu(event.globalPos())
        event.accept()

    def wheelEvent(self, event):
        event.ignore()

    # ---- 拖放 ----
    def _mime_ok(self, mime):
        if self.zone.get("locked"):
            return False
        if mime.hasFormat(MIME_ITEM):
            return True
        if mime.hasUrls():
            return any(u.isLocalFile() for u in mime.urls())
        return False

    def _is_external_urls(self, mime):
        return (not mime.hasFormat(MIME_ITEM)) and mime.hasUrls()

    def dragEnterEvent(self, event):
        log.debug("IconView dragEnter zone=%s formats=%s urls=%s", self.zone.get("id"), event.mimeData().formats(), event.mimeData().urls()[:3])
        if self._mime_ok(event.mimeData()):
            self._drop_active = True
            self.update()
            if self._is_external_urls(event.mimeData()):
                event.setDropAction(Qt.DropAction.CopyAction)
                event.accept()
            else:
                event.acceptProposedAction()
        else:
            event.ignore()

    def dragMoveEvent(self, event):
        if self._drop_active:
            if self._is_external_urls(event.mimeData()):
                event.setDropAction(Qt.DropAction.CopyAction)
                event.accept()
            else:
                event.acceptProposedAction()

    def dragLeaveEvent(self, _event):
        if self._drop_active:
            self._drop_active = False
            self.update()

    def dropEvent(self, event):
        self._drop_active = False
        self.update()
        mime = event.mimeData()
        if mime.hasFormat(MIME_ITEM):
            key = bytes(mime.data(MIME_ITEM)).decode("utf-8", "ignore")
            self.overlay.drop_item_to_zone(key, self.zone["id"])
            event.acceptProposedAction()
        elif mime.hasUrls():
            paths = [u.toLocalFile() for u in mime.urls() if u.isLocalFile()]
            self.overlay.drop_paths_to_zone(paths, self.zone["id"])
            # 外部拖拽统一回报复制：桌面项只是被本工具映射停放，不能被资源管理器当成移动而删源文件
            event.setDropAction(Qt.DropAction.CopyAction)
            event.accept()

    # ---- 菜单 ----
    def show_item_menu(self, item, global_pos):
        """右键图标：单选弹系统原版菜单；多选时弹批量菜单。"""
        overlay = self.overlay
        selected = self.icon_view.selected_items()
        if len(selected) > 1 and any(it.key == item.key for it in selected):
            self._show_multi_item_menu(selected, global_pos)
            return
        store = overlay.store
        folder_item = getattr(item, "source", "desktop") == "folder"
        if item.virtual:
            # 系统图标不能搬进文件夹分区，别把它们列出来误导
            zones = [{"id": z["id"], "name": z["name"]} for z in store.zones if not storage.is_folder_zone(z)]
        else:
            zones = [{"id": z["id"], "name": z["name"]} for z in store.zones]
        zones = [{"id": store_mod.DESKTOP_ZONE, "name": store_mod.DESKTOP_ZONE_LABEL}] + zones
        current = self.zone["id"] if folder_item else store.zone_for(item.key, item.kind, item.name)
        try:
            result = shellmenu.show_menu(
                int(overlay.winId()), item, global_pos.x(), global_pos.y(),
                zones=zones, current_zone=current,
                can_reset=(not folder_item) and item.key in store.assignments)
        except Exception:  # noqa: BLE001
            log.exception("native item menu failed")
            result = ("fallback", None)
        if result is None:
            return
        action, value = result
        if action == "zone":
            overlay.assign_or_move_item(item, value)
        elif action == "reset":
            overlay.reset_item(item.key)
        elif action == "refresh":
            overlay.refresh_icon(item.key)
        elif action == "shell":
            # 删除 / 重命名 / 解压之类由 Shell 去做，等一拍再刷新列表（轮询也会兜底）
            QTimer.singleShot(450, overlay.rescan_now)
        elif action == "fallback":
            self._show_simple_item_menu(item, global_pos)

    def _show_multi_item_menu(self, items, global_pos):
        """多选图标的右键菜单：批量移到分区 / 移出分组 / 刷新。"""
        overlay = self.overlay
        menu = styled_menu(self)
        header = QAction("已选 %d 项" % len(items), menu)
        header.setEnabled(False)
        menu.addAction(header)
        menu.addSeparator()

        has_virtual = any(it.virtual for it in items)
        move_menu = menu.addMenu("移到分区")
        move_menu.setStyleSheet(MENU_QSS)
        moved_zones = [{"id": store_mod.DESKTOP_ZONE, "name": store_mod.DESKTOP_ZONE_LABEL}]
        moved_zones.extend(overlay.store.zones)
        for z in moved_zones:
            if has_virtual and storage.is_folder_zone(z):
                continue
            act = QAction(z["name"], move_menu)
            act.triggered.connect(
                lambda _checked=False, zid=z["id"], its=list(items):
                    overlay.assign_or_move_items(its, zid))
            move_menu.addAction(act)

        resettable = [
            it for it in items
            if getattr(it, "source", "desktop") != "folder"
            and it.key in overlay.store.assignments
        ]
        if resettable:
            act_reset = QAction("移出分组（放回原生桌面）", menu)
            act_reset.triggered.connect(
                lambda _checked=False, keys=[it.key for it in resettable]:
                    overlay.reset_items(keys))
            menu.addAction(act_reset)

        menu.addSeparator()
        act_refresh = QAction("刷新图标", menu)
        act_refresh.triggered.connect(
            lambda _checked=False, keys=[it.key for it in items]: overlay.refresh_icons(keys))
        menu.addAction(act_refresh)
        menu.exec(global_pos)

    def _show_simple_item_menu(self, item, global_pos):
        """旧版简化菜单：只在原生 Shell 菜单起不来时兜底。"""
        overlay = self.overlay
        menu = styled_menu(self)
        act_open = QAction("打开", menu)
        act_open.triggered.connect(lambda: overlay.open_item(item))
        menu.addAction(act_open)
        if not item.virtual:
            act_reveal = QAction("打开所在位置", menu)
            act_reveal.triggered.connect(lambda: overlay.reveal_item(item))
            menu.addAction(act_reveal)
            act_copy = QAction("复制路径", menu)
            act_copy.triggered.connect(lambda: overlay.copy_text(item.path))
            menu.addAction(act_copy)
        menu.addSeparator()

        move_menu = menu.addMenu("移到分区")
        move_menu.setStyleSheet(MENU_QSS)
        folder_item = getattr(item, "source", "desktop") == "folder"
        current = self.zone["id"] if folder_item else overlay.store.zone_for(item.key, item.kind, item.name)
        move_zones = [{"id": store_mod.DESKTOP_ZONE, "name": store_mod.DESKTOP_ZONE_LABEL}]
        move_zones.extend(overlay.store.zones)
        for z in move_zones:
            if item.virtual and storage.is_folder_zone(z):
                continue
            act = QAction(z["name"], move_menu)
            act.setCheckable(True)
            act.setChecked(z["id"] == current)
            act.triggered.connect(lambda _checked=False, zid=z["id"], it=item: overlay.assign_or_move_item(it, zid))
            move_menu.addAction(act)

        if (not folder_item) and item.key in overlay.store.assignments:
            act_reset = QAction("移出分组（放回原生桌面）", menu)
            act_reset.triggered.connect(lambda: overlay.reset_item(item.key))
            menu.addAction(act_reset)

        menu.addSeparator()
        act_refresh = QAction("刷新图标", menu)
        act_refresh.triggered.connect(lambda: overlay.refresh_icon(item.key))
        menu.addAction(act_refresh)
        menu.exec(global_pos)

    def show_header_menu(self, global_pos):
        overlay = self.overlay
        menu = styled_menu(self)

        act_select_all = QAction("全选此分区图标", menu)
        act_select_all.setEnabled(bool(self.shown) and not self.collapsed())
        act_select_all.triggered.connect(lambda: self.icon_view.select_all())
        menu.addAction(act_select_all)
        menu.addSeparator()

        if storage.is_folder_zone(self.zone):
            act_open_dir = QAction("打开文件夹位置", menu)
            act_open_dir.setEnabled(not self.missing)
            act_open_dir.triggered.connect(lambda: overlay.open_zone_folder(self.zone["id"]))
            menu.addAction(act_open_dir)
            menu.addSeparator()

        act_rename = QAction("重命名分区", menu)
        act_rename.setEnabled(not self.zone.get("locked"))
        act_rename.triggered.connect(self.start_rename)
        menu.addAction(act_rename)

        act_style = QAction("外观…", menu)
        act_style.triggered.connect(self.open_style_dialog)
        menu.addAction(act_style)

        sort_menu = menu.addMenu("排序")
        sort_menu.setStyleSheet(MENU_QSS)
        group = QActionGroup(sort_menu)
        group.setExclusive(True)
        for key, label in (("name", "名称"), ("type", "类型"), ("mtime", "修改时间"), ("size", "大小")):
            act = QAction(label, sort_menu)
            act.setCheckable(True)
            act.setChecked(self.zone.get("sort", "name") == key)
            act.triggered.connect(lambda _c=False, k=key: overlay.set_zone_sort(self.zone["id"], k))
            group.addAction(act)
            sort_menu.addAction(act)
        sort_menu.addSeparator()
        act_desc = QAction("倒序", sort_menu)
        act_desc.setCheckable(True)
        act_desc.setChecked(bool(self.zone.get("desc")))
        act_desc.triggered.connect(lambda checked: overlay.set_zone_sort(self.zone["id"], desc=checked))
        sort_menu.addAction(act_desc)

        view_menu = menu.addMenu("视图")
        view_menu.setStyleSheet(MENU_QSS)
        vgroup = QActionGroup(view_menu)
        vgroup.setExclusive(True)
        for key, label in (("grid", "大图标"), ("list", "列表")):
            act = QAction(label, view_menu)
            act.setCheckable(True)
            act.setChecked(self.zone.get("view", "grid") == key)
            act.triggered.connect(lambda _c=False, k=key: overlay.set_zone_view(self.zone["id"], k))
            vgroup.addAction(act)
            view_menu.addAction(act)

        act_collapse = QAction("展开分区" if self.collapsed() else "折叠成标题条", menu)
        act_collapse.triggered.connect(lambda: self.set_collapsed(not self.collapsed()))
        menu.addAction(act_collapse)

        act_lock = QAction("解锁分区" if self.zone.get("locked") else "锁定位置与内容", menu)
        act_lock.triggered.connect(lambda: self._on_btn("lock"))
        menu.addAction(act_lock)

        menu.addSeparator()
        act_new = QAction("新建分区", menu)
        act_new.triggered.connect(lambda: overlay.new_zone())
        menu.addAction(act_new)
        act_map = QAction("映射文件夹为分区…", menu)
        act_map.triggered.connect(lambda: overlay.map_folder_dialog())
        menu.addAction(act_map)
        act_store = QAction("把桌面文件收纳到其他盘…" if not storage.conf(overlay.store).get("enabled")
                            else "收纳设置与整理…", menu)
        act_store.triggered.connect(lambda: overlay.open_storage_wizard())
        menu.addAction(act_store)

        act_del = QAction("删除这个分区", menu)
        act_del.setEnabled(len(overlay.store.zones) > 1)
        act_del.triggered.connect(lambda: overlay.delete_zone(self.zone["id"]))
        menu.addAction(act_del)

        menu.addSeparator()
        act_organize = QAction("一键整理桌面", menu)
        act_organize.triggered.connect(overlay.organize_all)
        menu.addAction(act_organize)
        menu.exec(global_pos)


# ===========================================================================
# 分区外观对话框
# ===========================================================================

SWATCHES = [
    "#0f131b", "#1d1610", "#15122a", "#2b2f36", "#3a3f4b",
    "#ffffff", "#fff0f4", "#eef5e8", "#e9f3ff", "#f6efe0",
    "#ffd9c2", "#c9e4ff", "#d9d2ff", "#c9f2e4",
]

DIALOG_QSS = """
QDialog { background: transparent; }
QLabel { color: #d5dbe6; font-family: "Microsoft YaHei UI"; font-size: 13px; }
QLabel#dlgTitle { color: #f3f5f9; font-size: 15px; font-weight: 600; }
QLabel#dlgValue { color: #9fb4d8; font-size: 12px; min-width: 44px; }
QPushButton#dlgBtn { background: #232a36; color: #e8ecf4; border: 1px solid #344052;
    border-radius: 8px; padding: 7px 16px; font-family: "Microsoft YaHei UI"; font-size: 13px; }
QPushButton#dlgBtn:hover { background: #2c3646; }
QPushButton#dlgPrimary { background: #3b6fe0; color: #ffffff; border: none;
    border-radius: 8px; padding: 7px 18px; font-family: "Microsoft YaHei UI"; font-size: 13px; font-weight: 600; }
QPushButton#dlgPrimary:hover { background: #4b7fef; }
QPushButton#dlgClose { background: transparent; color: #9aa3b5; border: none; font-size: 16px; padding: 2px 8px; }
QPushButton#dlgClose:hover { color: #ffffff; }
QSlider::groove:horizontal { height: 4px; background: #2c3442; border-radius: 2px; }
QSlider::sub-page:horizontal { background: #4b7fef; border-radius: 2px; }
QSlider::handle:horizontal { width: 14px; height: 14px; margin: -5px 0; border-radius: 7px; background: #e8ecf4; }
"""


class SwatchButton(QPushButton):
    def __init__(self, color_hex, parent=None, checked=False):
        super().__init__(parent)
        self.color_hex = color_hex
        self.setFixedSize(26, 26)
        self.setCursor(Qt.CursorShape.PointingHandCursor)
        self.setCheckable(True)
        self.setChecked(checked)

    def paintEvent(self, _event):
        p = QPainter(self)
        p.setRenderHint(QPainter.RenderHint.Antialiasing, True)
        c = QColor(self.color_hex) if self.color_hex else QColor(60, 68, 82)
        p.setBrush(c)
        p.setPen(QPen(QColor("#ffffff") if self.isChecked() else QColor(255, 255, 255, 46), 2 if self.isChecked() else 1))
        p.drawRoundedRect(QRectF(1.5, 1.5, 23, 23), 7, 7)
        if not self.color_hex:  # 「跟随皮肤」：画一条斜线
            p.setPen(QPen(QColor("#9aa3b5"), 1.4))
            p.drawLine(QPointF(6, 20), QPointF(20, 6))


class ZoneStyleDialog(QDialog):
    def __init__(self, panel):
        super().__init__(panel)
        self.panel = panel
        self.zone = panel.zone
        self._original = {k: self.zone.get(k) for k in ("color", "opacity", "font", "radius")}
        self._drag_offset = None
        self.setWindowFlags(Qt.WindowType.Dialog | Qt.WindowType.FramelessWindowHint | Qt.WindowType.WindowStaysOnTopHint)
        self.setAttribute(Qt.WidgetAttribute.WA_TranslucentBackground, True)
        self.setModal(True)
        self.setStyleSheet(DIALOG_QSS)
        self.setFixedWidth(418)

        layout = QVBoxLayout(self)
        layout.setContentsMargins(22, 18, 22, 18)
        layout.setSpacing(12)

        head = QHBoxLayout()
        title = QLabel("分区外观 · %s" % self.zone["name"])
        title.setObjectName("dlgTitle")
        head.addWidget(title)
        head.addStretch(1)
        close_btn = QPushButton("✕")
        close_btn.setObjectName("dlgClose")
        close_btn.clicked.connect(self.reject)
        head.addWidget(close_btn)
        layout.addLayout(head)

        # 颜色
        row = QHBoxLayout()
        row.setSpacing(6)
        hint = QLabel("面板颜色")
        hint.setFixedWidth(70)
        row.addWidget(hint)
        self.swatches = []
        btn_free = SwatchButton(None)
        btn_free.setToolTip("跟随皮肤")
        btn_free.clicked.connect(lambda: self._pick_color(None))
        row.addWidget(btn_free)
        self.swatches.append(btn_free)
        for hex_color in SWATCHES:
            btn = SwatchButton(hex_color)
            btn.clicked.connect(lambda _c=False, h=hex_color: self._pick_color(h))
            row.addWidget(btn)
            self.swatches.append(btn)
        self.custom_btn = QPushButton("自定义…")
        self.custom_btn.setObjectName("dlgBtn")
        self.custom_btn.setFixedHeight(26)
        self.custom_btn.clicked.connect(self._custom_color)
        row.addWidget(self.custom_btn)
        layout.addLayout(row)

        self.sliders = {}
        for key, label, lo, hi in (("opacity", "不透明度", 10, 100), ("font", "文字大小", 10, 20), ("radius", "圆角", 0, 28)):
            layout.addLayout(self._make_slider_row(key, label, lo, hi))

        footer = QHBoxLayout()
        reset_btn = QPushButton("跟随皮肤默认")
        reset_btn.setObjectName("dlgBtn")
        reset_btn.clicked.connect(self._reset)
        footer.addWidget(reset_btn)
        footer.addStretch(1)
        cancel_btn = QPushButton("取消")
        cancel_btn.setObjectName("dlgBtn")
        cancel_btn.clicked.connect(self.reject)
        footer.addWidget(cancel_btn)
        ok_btn = QPushButton("确定")
        ok_btn.setObjectName("dlgPrimary")
        ok_btn.clicked.connect(self.accept)
        footer.addWidget(ok_btn)
        layout.addLayout(footer)

        self._sync_controls()

    def _make_slider_row(self, key, label, lo, hi):
        row = QHBoxLayout()
        text = QLabel(label)
        text.setFixedWidth(70)
        row.addWidget(text)
        slider = QSlider(Qt.Orientation.Horizontal)
        slider.setRange(lo, hi)
        slider.valueChanged.connect(lambda v, k=key: self._on_slider(k, v))
        row.addWidget(slider, 1)
        value_label = QLabel("")
        value_label.setObjectName("dlgValue")
        value_label.setAlignment(Qt.AlignmentFlag.AlignRight | Qt.AlignmentFlag.AlignVCenter)
        row.addWidget(value_label)
        self.sliders[key] = (slider, value_label)
        return row

    def _theme_default(self, key):
        if key == "font":
            return theme_mod.DEFAULT_FONT_SIZE
        return self.panel.overlay.store.theme()[key]

    def _sync_controls(self):
        st = self.panel.style
        current = self.zone.get("color")
        for btn in self.swatches:
            btn.setChecked(btn.color_hex == current)
            btn.update()
        self.custom_btn.setStyleSheet(
            "border-color: #6fa0ff;" if (current and current.upper() not in [s.upper() for s in SWATCHES if s]) else "")
        for key, (slider, value_label) in self.sliders.items():
            value = self.zone.get(key)
            if value is None:
                value = self._theme_default(key)
            slider.blockSignals(True)
            slider.setValue(int(value))
            slider.blockSignals(False)
            value_label.setText(("%d%%" % value) if key == "opacity" else ("%d px" % value))

    def _apply_live(self):
        self.panel.refresh_style()
        self.panel.update()

    def _pick_color(self, hex_color):
        self.zone["color"] = hex_color
        self._sync_controls()
        self._apply_live()

    def _custom_color(self):
        from PySide6.QtWidgets import QColorDialog
        start = QColor(self.zone.get("color") or self.panel.style["panel"])
        color = QColorDialog.getColor(start, self, "选择面板颜色")
        if color.isValid():
            self.zone["color"] = color.name()
            self._sync_controls()
            self._apply_live()

    def _on_slider(self, key, value):
        self.zone[key] = int(value)
        slider, label = self.sliders[key]
        label.setText(("%d%%" % value) if key == "opacity" else ("%d px" % value))
        self._apply_live()

    def _reset(self):
        for key in ("color", "opacity", "font", "radius"):
            self.zone[key] = None
        self._sync_controls()
        self._apply_live()

    def mousePressEvent(self, event):
        if event.button() == Qt.MouseButton.LeftButton and event.position().y() < 48:
            self._drag_offset = event.globalPosition().toPoint() - self.frameGeometry().topLeft()
        super().mousePressEvent(event)

    def mouseMoveEvent(self, event):
        if self._drag_offset is not None and event.buttons() & Qt.MouseButton.LeftButton:
            self.move(event.globalPosition().toPoint() - self._drag_offset)
        super().mouseMoveEvent(event)

    def mouseReleaseEvent(self, event):
        self._drag_offset = None
        super().mouseReleaseEvent(event)

    def paintEvent(self, _event):
        p = QPainter(self)
        p.setRenderHint(QPainter.RenderHint.Antialiasing, True)
        path = QPainterPath()
        path.addRoundedRect(QRectF(0.5, 0.5, self.width() - 1, self.height() - 1), 16, 16)
        p.fillPath(path, QColor("#14181f"))
        p.setPen(QPen(QColor(255, 255, 255, 30), 1))
        p.drawPath(path)

    def done(self, result):
        if result != QDialog.DialogCode.Accepted:
            for key, value in self._original.items():
                self.zone[key] = value
            self._apply_live()
        else:
            self.panel.overlay.store.save()
        super().done(result)


# ===========================================================================
# 逐屏桌面层窗口
# ===========================================================================

class OverlayWindow(QWidget):
    def __init__(self, app_controller, screen):
        super().__init__(None, Qt.WindowType.FramelessWindowHint | Qt.WindowType.Tool)
        self.app = app_controller
        self.screen = screen
        self.items = []
        self.folder_items = {}
        self.folder_missing = {}
        self.panels = {}
        self.setAttribute(Qt.WidgetAttribute.WA_TranslucentBackground, True)
        self.setAttribute(Qt.WidgetAttribute.WA_ShowWithoutActivating, True)
        self.setGeometry(screen.geometry())
        self.guides = SnapGuides(self)
        self.setMouseTracking(True)
        self.setFocusPolicy(Qt.FocusPolicy.StrongFocus)
        self.setAcceptDrops(True)
        self.setWindowTitle("WildCode 桌面整理")
        # 桌面自由区（不归任何分区的图标，画在桌面空白处）
        self.desktop_items = []
        self._desk_cells = {}
        self._desk_hover = None
        self._desk_selected = set()
        self._desk_press = None
        self._desk_drag_started = False
        self._desk_drop_hover = False
        self._desk_band_start = None
        self._desk_band_rect = None
        self._desk_band_base = set()
        self._desk_band_ctrl = False
        self._drag_state = None
        self._in_interaction = False
        self._zorder_guard = None

    # ---- 常用旁路 ----
    @property
    def store(self):
        return self.app.store

    @property
    def icons(self):
        return self.app.icons

    # ---- 本地窗口样式：始终贴底 + 排除出 Win+D / 任务栏 ----
    def showEvent(self, event):
        super().showEvent(event)
        try:
            win32desk.pin_desktop_window(int(self.winId()))
            if not os.environ.get("WC_ORGANIZER_DISABLE_NATIVE") and self._zorder_guard is None:
                self._zorder_guard = win32desk.DesktopZorderGuard(int(self.winId()))
        except Exception:  # noqa: BLE001
            pass
        QTimer.singleShot(0, self.update_input_region)

    def close_zorder_guard(self):
        guard = self._zorder_guard
        self._zorder_guard = None
        if guard is not None:
            try:
                guard.close()
            except Exception:  # noqa: BLE001
                pass

    # ---- 原生桌面模式：窗口只占各分区面板矩形，其余桌面完全交给 Windows ----
    def update_input_region(self):
        if self._in_interaction:
            return
        region = QRegion()
        for panel in self.panels.values():
            if panel.isVisible():
                region = region.united(QRegion(panel.geometry()))
        if region.isEmpty():
            self.clearMask()
        else:
            self.setMask(region)

    def on_panels_changed(self):
        if not self._in_interaction:
            self.update_input_region()
        app = self.app
        if app is not None and getattr(app, "_native_enabled", False):
            app._native_sig = None
            app._native_sync_soon()

    def begin_panel_interaction(self):
        self._in_interaction = True
        self.clearMask()

    def end_panel_interaction(self):
        self._in_interaction = False
        self.update_input_region()
        app = self.app
        if app is not None and getattr(app, "_native_enabled", False):
            app._native_sig = None
            app._native_sync_soon()

    def closeEvent(self, event):
        # 桌面层窗口被关掉（任务管理器结束任务、外部 WM_CLOSE）时按「退出桌面整理」处理：
        # 恢复系统桌面图标、落盘配置，不留一个没有界面的托盘进程。
        self.close_zorder_guard()
        event.accept()
        QTimer.singleShot(0, self.app.quit)

    def nativeEvent(self, event_type, message):
        try:
            msg = wt.MSG.from_address(int(message))
            if msg.message == win32desk.WM_WINDOWPOSCHANGING:
                wp = win32desk.WINDOWPOS.from_address(msg.lParam)
                # 注意：这里不能调 self.winId()，会触发窗口创建 → 再进 WM_WINDOWPOSCHANGING 递归
                target = win32desk.desktop_zorder_target(int(msg.hwnd))
                if target == "keep":
                    wp.flags |= win32desk.SWP_NOZORDER
                elif target is not None:
                    wp.hwndInsertAfter = target
        except Exception:  # noqa: BLE001
            pass
        return super().nativeEvent(event_type, message)

    # ---- 面板生命周期 ----
    def rebuild_panels(self):
        for panel in self.panels.values():
            panel.hide()
            panel.setParent(None)
            panel.deleteLater()
        self.panels = {}
        for zone in self.app.store.zones:
            panel = ZonePanel(self, zone)
            panel.refresh_style()
            panel.show()
            self.panels[zone["id"]] = panel
        self.update_input_region()
        self.refresh_panels()
        self.on_panels_changed()

    def snap_bounds(self):
        """屏幕可用区（扣掉任务栏）在 overlay 坐标系里的矩形。"""
        try:
            work = self.app.work_rect()
            geo = self.geometry()
            return QRect(int(work.x() - geo.x()), int(work.y() - geo.y()),
                         int(work.width()), int(work.height()))
        except Exception:  # noqa: BLE001
            return self.rect()

    def snap_rects(self, exclude_id=None):
        """参与吸附的其它分区矩形；折叠的分区按标题条高度算。"""
        rects = []
        for zone in self.store.zones:
            if exclude_id is not None and zone.get("id") == exclude_id:
                continue
            try:
                w = int(zone["w"])
                h = store_mod.HEADER_H if zone.get("collapsed") else int(zone["h"])
                rects.append(QRect(int(zone["x"]), int(zone["y"]), w, h))
            except (KeyError, TypeError, ValueError):
                continue
        return rects

    def show_snap_guides(self, vertical=None, horizontal=None):
        self.guides.set_lines(vertical, horizontal)

    def hide_snap_guides(self):
        self.guides.clear()

    def sync_geometry(self):
        for zid, panel in self.panels.items():
            zone = self.app.store.zone(zid)
            if zone is not None:
                panel.zone = zone
                panel.apply_geometry()
                panel.update()
        self.update_input_region()
        self.on_panels_changed()
        self.relayout_desktop()

    def refresh_theme(self):
        for panel in self.panels.values():
            panel.refresh_style()
        self.update()

    def set_items(self, items, folder_items=None, folder_missing=None):
        self.items = items
        if folder_items is not None:
            self.folder_items = folder_items
        if folder_missing is not None:
            self.folder_missing = folder_missing
        self.refresh_panels()

    def refresh_panels(self):
        store = self.app.store
        grouped = {zid: [] for zid in self.panels}
        for item in self.items:
            zid = store.zone_for(item.key, item.kind, item.name)
            if zid != store_mod.DESKTOP_ZONE and zid in grouped:
                grouped[zid].append(item)
        # 没归组的图标已经回到系统原生桌面显示，不再由 overlay 重画
        self.desktop_items = []
        self._desk_cells = {}
        self._desk_selected = set()
        for zid, panel in self.panels.items():
            zone = panel.zone
            if storage.is_folder_zone(zone):
                panel.missing = bool(self.folder_missing.get(zid))
                panel.set_items(sort_items(self.folder_items.get(zid, []), panel.zone))
            else:
                panel.missing = False
                panel.set_items(sort_items(grouped[zid], panel.zone))
        self.update()

    # ---- 桌面自由区：布局 / 绘制 / 交互 ----
    def _desktop_grid(self):
        bounds = self.snap_bounds()
        left = bounds.left() + 8
        top = bounds.top() + 8
        cols = max(1, (bounds.width() - 16) // GRID_CELL_W)
        rows = max(1, (bounds.height() - 16) // GRID_CELL_H)
        return bounds, left, top, cols, rows

    def _desktop_cell_at(self, col, row):
        _bounds, left, top, cols, rows = self._desktop_grid()
        col = max(0, min(int(col), cols - 1))
        row = max(0, min(int(row), rows - 1))
        return QRect(left + col * GRID_CELL_W, top + row * GRID_CELL_H, GRID_CELL_W, GRID_CELL_H)

    def _desktop_cell_for_point(self, point):
        _bounds, left, top, cols, rows = self._desktop_grid()
        col = max(0, min(int((point.x() - left) // GRID_CELL_W), cols - 1))
        row = max(0, min(int((point.y() - top) // GRID_CELL_H), rows - 1))
        return self._desktop_cell_at(col, row)

    def _panel_rects(self):
        rects = []
        for panel in self.panels.values():
            try:
                rects.append(panel.geometry().adjusted(-6, -6, 6, 6))
            except Exception:  # noqa: BLE001
                pass
        return rects

    def _layout_desktop(self):
        """给桌面自由区的图标排位：优先用记住的位置，冲突/新图标按空位网格排开。"""
        cells = {}
        if not self.desktop_items:
            self._desk_cells = cells
            st = self.store
            for key in list(st.desktop_positions.keys()):
                if not any(it.key == key for it in self.items):
                    st.pop_desktop_pos(key)
            return
        bounds, left, top, cols, rows = self._desktop_grid()
        panel_rects = self._panel_rects()
        occupied = set()
        pending = []
        # 第一轮：已记住的位置
        for item in self.desktop_items:
            pos = self.store.desktop_positions.get(item.key)
            placed = False
            if isinstance(pos, (list, tuple)) and len(pos) >= 2:
                try:
                    col = int(round((float(pos[0]) - left) / GRID_CELL_W))
                    row = int(round((float(pos[1]) - top) / GRID_CELL_H))
                except (TypeError, ValueError):
                    col = row = -1
                if 0 <= col < cols and 0 <= row < rows:
                    cell = self._desktop_cell_at(col, row)
                    if (col, row) not in occupied and not any(cell.intersects(pr) for pr in panel_rects):
                        occupied.add((col, row))
                        cells[item.key] = cell
                        placed = True
            if not placed:
                pending.append(item)
        # 第二轮：空位按行优先找，不压到分区面板
        for item in pending:
            found = None
            for row in range(rows):
                for col in range(cols):
                    if (col, row) in occupied:
                        continue
                    cell = self._desktop_cell_at(col, row)
                    if any(cell.intersects(pr) for pr in panel_rects):
                        continue
                    found = (col, row, cell)
                    break
                if found:
                    break
            if found is None:
                # 面板占满屏幕时至少别丢图标，找个没被占用的格子
                for row in range(rows):
                    for col in range(cols):
                        if (col, row) not in occupied:
                            found = (col, row, self._desktop_cell_at(col, row))
                            break
                    if found:
                        break
            if found is None:
                continue
            col, row, cell = found
            occupied.add((col, row))
            cells[item.key] = cell
            self.store.set_desktop_pos(item.key, cell.x(), cell.y())
        self._desk_cells = cells
        if self._desk_selected:
            self._desk_selected = {k for k in self._desk_selected if k in cells}
        if self._desk_hover and self._desk_hover not in cells:
            self._desk_hover = None

    def relayout_desktop(self):
        self._layout_desktop()
        self.update()

    def _desktop_item_at(self, pos):
        point = QPoint(pos)
        for item in self.desktop_items:
            cell = self._desk_cells.get(item.key)
            if cell is not None and cell.contains(point):
                return item
        return None

    def _desktop_style(self):
        try:
            return theme_mod.resolve_style({}, self.store.theme())
        except Exception:  # noqa: BLE001
            return {"accent": "#e8ecf4", "font": 12}

    def paintEvent(self, _event):
        painter = QPainter(self)
        painter.setRenderHint(QPainter.RenderHint.Antialiasing, True)
        painter.setRenderHint(QPainter.RenderHint.SmoothPixmapTransform, True)
        st = self._desktop_style()
        accent = st.get("accent", "#ffffff")
        if self.desktop_items:
            font = QFont(theme_mod.DEFAULT_FONT_FAMILY)
            font.setPixelSize(max(11, int(st.get("font", 12))))
            fm = QFontMetrics(font)
            icon_sz = 52
            for item in self.desktop_items:
                cell = self._desk_cells.get(item.key)
                if cell is None:
                    continue
                active = item.key == self._desk_hover or item.key in self._desk_selected
                if active:
                    path = QPainterPath()
                    path.addRoundedRect(QRectF(cell).adjusted(3, 3, -3, -3), 12, 12)
                    painter.fillPath(path, qcolor(accent, 46))
                    painter.setPen(QPen(qcolor(accent, 130), 1))
                    painter.drawPath(path)
                pix = self.icons.icon(item)
                icon_rect = QRect(0, 0, icon_sz, icon_sz)
                icon_rect.moveCenter(QPoint(cell.center().x(), cell.top() + 8 + icon_sz // 2))
                if pix.width() > 0 and pix.height() > 0:
                    painter.drawPixmap(icon_rect, pix)
                painter.setFont(font)
                text_rect = QRect(cell.left() + 3, cell.top() + 8 + icon_sz + 5, cell.width() - 6, fm.lineSpacing() * 2 + 2)
                lines = wrap_two_lines(item.name, fm, text_rect.width())
                line_y = text_rect.top()
                for line in lines[:2]:
                    line_rect = QRect(text_rect.left(), line_y, text_rect.width(), fm.lineSpacing())
                    flags = int(Qt.AlignmentFlag.AlignHCenter | Qt.AlignmentFlag.AlignVCenter)
                    # 桌面壁纸深浅不定：白色字 + 深色投影，保证看得清
                    painter.setPen(QColor(0, 0, 0, 190))
                    painter.drawText(line_rect.translated(1, 1), flags, line)
                    painter.setPen(QColor(255, 255, 255, 248))
                    painter.drawText(line_rect, flags, line)
                    line_y += fm.lineSpacing()
        band = self._desk_band_rect
        if band is not None and not band.isEmpty():
            painter.setBrush(qcolor(accent, 42))
            painter.setPen(QPen(qcolor(accent, 210), 1, Qt.PenStyle.SolidLine))
            painter.drawRect(band)
        state = self._drag_state
        if state is not None:
            # 拖拽中：目标为空桌面时给落点格子一个半透明提示
            if self._desk_drop_hover and state.get("hover_panel") is None:
                local = self.mapFromGlobal(state["pos"])
                if self.rect().contains(local):
                    cell = self._desktop_cell_for_point(local)
                    path = QPainterPath()
                    path.addRoundedRect(QRectF(cell).adjusted(2, 2, -2, -2), 12, 12)
                    painter.fillPath(path, qcolor(accent, 36))
                    painter.setPen(QPen(qcolor(accent, 150), 1, Qt.PenStyle.DashLine))
                    painter.drawPath(path)
            # 跟随指针的图标虚影
            pix = state.get("pix")
            if pix is not None and not pix.isNull():
                local = self.mapFromGlobal(state["pos"])
                rect = QRect(0, 0, 56, 56)
                rect.moveCenter(local)
                painter.setOpacity(0.88)
                painter.drawPixmap(rect, pix)
                painter.setOpacity(1.0)
                extra = len(state.get("keys") or []) - 1
                if extra > 0:
                    badge = QRect(rect.right() - 10, rect.top() + 2, 26, 22)
                    painter.setPen(Qt.PenStyle.NoPen)
                    painter.setBrush(qcolor(accent, 235))
                    painter.drawRoundedRect(badge, 10, 10)
                    painter.setPen(QColor("#11151b"))
                    bf = QFont(theme_mod.DEFAULT_FONT_FAMILY)
                    bf.setPixelSize(11)
                    bf.setBold(True)
                    painter.setFont(bf)
                    painter.drawText(badge, int(Qt.AlignmentFlag.AlignCenter), "+%d" % extra)
        painter.end()

    def mouseMoveEvent(self, event):
        global_pos = event.globalPosition().toPoint()
        if self._desk_band_start is not None:
            if event.buttons() & Qt.MouseButton.LeftButton:
                pos = event.position().toPoint()
                diff = pos - self._desk_band_start
                if diff.manhattanLength() >= 4:
                    band = QRect(self._desk_band_start, pos).normalized()
                    self._desk_band_rect = band
                    picked = {
                        it.key for it in self.desktop_items
                        if self._desk_cells.get(it.key) is not None
                        and self._desk_cells[it.key].intersects(band)
                    }
                    self._desk_selected = (set(self._desk_band_base) | picked) if self._desk_band_ctrl else picked
                self.update()
                event.accept()
                return
            self._desk_band_start = None
            self._desk_band_rect = None
        if self._desk_drag_started and self._drag_state is not None:
            self.update_item_drag(global_pos)
            event.accept()
            return
        pos = event.position().toPoint()
        item = self._desktop_item_at(pos)
        key = item.key if item is not None else None
        if key != self._desk_hover:
            self._desk_hover = key
            self.update()
        if (self._desk_press is not None and not self._desk_drag_started
                and (global_pos - self._desk_press[1]).manhattanLength() >= 8):
            press_key = self._desk_press[0]
            press_item = next((it for it in self.desktop_items if it.key == press_key), None)
            self._desk_press = None
            self._desk_drag_started = True
            if press_item is not None:
                keys = [it.key for it in self.desktop_items
                        if it.key in self._desk_selected and it.key in self._desk_cells]
                if press_key not in keys:
                    keys = [press_key]
                self._start_desktop_drag(press_item, global_pos, keys=keys)
                self.update_item_drag(global_pos)
        event.accept()

    def _start_desktop_drag(self, item, global_pos=None, keys=None):
        if global_pos is None:
            global_pos = QCursor.pos()
        self.begin_item_drag(item, global_pos, source_zone=None, source="desktop", keys=keys)

    def mousePressEvent(self, event):
        # 点空白处：取消各分区的选中
        for panel in self.panels.values():
            panel.icon_view.clear_selection(update=True)
        pos = event.position().toPoint()
        item = self._desktop_item_at(pos)
        ctrl = bool(event.modifiers() & Qt.KeyboardModifier.ControlModifier)
        if event.button() == Qt.MouseButton.LeftButton and item is not None:
            if ctrl:
                if item.key in self._desk_selected:
                    self._desk_selected.discard(item.key)
                else:
                    self._desk_selected.add(item.key)
                self._desk_press = None
                self._desk_drag_started = False
                self.update()
                event.accept()
                return
            if item.key not in self._desk_selected:
                self._desk_selected = {item.key}
            self._desk_press = (item.key, event.globalPosition().toPoint())
            self._desk_drag_started = False
            self.update()
            event.accept()
            return
        if item is None:
            if event.button() == Qt.MouseButton.LeftButton:
                self._desk_band_start = pos
                self._desk_band_rect = None
                self._desk_band_ctrl = ctrl
                self._desk_band_base = set(self._desk_selected) if ctrl else set()
                if not ctrl:
                    self._desk_selected = set()
                self._desk_press = None
            else:
                self._desk_selected = set()
            self.setFocus(Qt.FocusReason.MouseFocusReason)
            self.update()
        event.accept()

    def keyPressEvent(self, event):
        if (event.key() == Qt.Key.Key_V
                and (event.modifiers() & Qt.KeyboardModifier.ControlModifier)):
            self.app.paste_files_to_desktop()
            event.accept()
            return
        if (event.key() == Qt.Key.Key_A
                and (event.modifiers() & Qt.KeyboardModifier.ControlModifier)):
            self._desk_selected = {
                it.key for it in self.desktop_items if it.key in self._desk_cells
            }
            self.update()
            event.accept()
            return
        if event.key() == Qt.Key.Key_Escape:
            self._desk_band_start = None
            self._desk_band_rect = None
            self._desk_selected = set()
            self.update()
            event.accept()
            return
        super().keyPressEvent(event)

    def mouseReleaseEvent(self, event):
        if self._desk_band_start is not None:
            self._desk_band_start = None
            self._desk_band_rect = None
            self._desk_band_base = set()
            self._desk_band_ctrl = False
        if self._desk_drag_started or self._drag_state is not None:
            self.finish_item_drag(event.globalPosition().toPoint())
        self._desk_press = None
        self._desk_drag_started = False
        self.update()
        event.accept()

    def mouseDoubleClickEvent(self, event):
        item = self._desktop_item_at(event.position().toPoint())
        if item is not None and event.button() == Qt.MouseButton.LeftButton:
            self.app.open_item(item)
            event.accept()

    def contextMenuEvent(self, event):
        item = self._desktop_item_at(event.pos())
        if item is not None:
            self.show_desktop_item_menu(item, event.globalPos())
        else:
            self.app.show_desktop_menu(event.globalPos())
        event.accept()

    def show_desktop_item_menu(self, item, global_pos):
        """桌面自由区图标的右键菜单：原生 Shell 菜单 + 本工具的移到分区/刷新。"""
        store = self.store
        zones = []
        for z in store.zones:
            if item.virtual and storage.is_folder_zone(z):
                continue
            zones.append({"id": z["id"], "name": z["name"]})
        zones = [{"id": store_mod.DESKTOP_ZONE, "name": store_mod.DESKTOP_ZONE_LABEL}] + zones
        current = store.zone_for(item.key, item.kind, item.name)
        try:
            result = shellmenu.show_menu(
                int(self.winId()), item, global_pos.x(), global_pos.y(),
                zones=zones, current_zone=current,
                can_reset=item.key in store.assignments)
        except Exception:  # noqa: BLE001
            log.exception("native desktop item menu failed")
            result = ("fallback", None)
        if result is None:
            return
        action, value = result
        if action == "zone":
            self.app.handle_zone_action(item, value)
        elif action == "reset":
            self.reset_item(item.key)
        elif action == "refresh":
            self.refresh_icon(item.key)
        elif action == "shell":
            QTimer.singleShot(450, self.rescan_now)
        elif action == "fallback":
            self._show_simple_desktop_menu(item, global_pos)

    def _show_simple_desktop_menu(self, item, global_pos):
        menu = styled_menu(None)
        act_open = QAction("打开", menu)
        act_open.triggered.connect(lambda: self.open_item(item))
        menu.addAction(act_open)
        if not item.virtual:
            act_reveal = QAction("打开所在位置", menu)
            act_reveal.triggered.connect(lambda: self.reveal_item(item))
            menu.addAction(act_reveal)
            act_copy = QAction("复制路径", menu)
            act_copy.triggered.connect(lambda: self.copy_text(item.path))
            menu.addAction(act_copy)
        menu.addSeparator()
        move_menu = menu.addMenu("移到分区")
        move_menu.setStyleSheet(MENU_QSS)
        current = self.store.zone_for(item.key, item.kind, item.name)
        move_zones = [{"id": store_mod.DESKTOP_ZONE, "name": store_mod.DESKTOP_ZONE_LABEL}] + list(self.store.zones)
        for z in move_zones:
            if item.virtual and storage.is_folder_zone(z):
                continue
            act = QAction(z["name"], move_menu)
            act.setCheckable(True)
            act.setChecked(z["id"] == current)
            act.triggered.connect(lambda _checked=False, zid=z["id"], it=item: self.assign_or_move_item(it, zid))
            move_menu.addAction(act)
        if item.key in self.store.assignments:
            act_reset = QAction("移出分组（放回原生桌面）", menu)
            act_reset.triggered.connect(lambda: self.reset_item(item.key))
            menu.addAction(act_reset)
        menu.addSeparator()
        act_refresh = QAction("刷新图标", menu)
        act_refresh.triggered.connect(lambda: self.refresh_icon(item.key))
        menu.addAction(act_refresh)
        menu.exec(global_pos)

    # ---- 内部拖拽（分区 <-> 桌面自由区，全在自己的 overlay 里，不走 OLE）----
    def _cursor_on_desktop_layer(self, global_pos):
        """指针位置是否在本程序桌面层（overlay 自己或系统桌面）上，没有被别的软件窗口挡住。"""
        try:
            pt = wt.POINT(int(global_pos.x()), int(global_pos.y()))
            hit = win32desk.user32.WindowFromPoint(pt)
            if not hit:
                return self.frameGeometry().contains(global_pos)
            root = win32desk.user32.GetAncestor(ctypes.c_void_p(hit), 2)  # GA_ROOT
            root = int(root or hit)
            if root == int(self.winId()) or int(hit) == int(self.winId()):
                return True
            host = win32desk.find_desktop_host()
            return bool(host and root == int(host))
        except Exception:  # noqa: BLE001
            return self.frameGeometry().contains(global_pos)

    def begin_item_drag(self, item, global_pos, source_zone=None, source="panel", keys=None):
        if item is None:
            return
        pix = self.icons.icon(item).scaled(
            56, 56, Qt.AspectRatioMode.KeepAspectRatio, Qt.TransformationMode.SmoothTransformation)
        self._clear_drag_hover()
        drag_keys = [item.key]
        if keys:
            drag_keys.extend(str(k) for k in keys if k and k != item.key)
        self._drag_state = {
            "item": item,
            "key": item.key,
            "keys": drag_keys,
            "pix": pix,
            "pos": QPoint(int(global_pos.x()), int(global_pos.y())),
            "source": source,
            "source_zone": source_zone,
            "hover_panel": None,
        }
        self._desk_drop_hover = False
        self.update()

    def _clear_drag_hover(self):
        state = self._drag_state
        if state is not None:
            panel = state.get("hover_panel")
            if panel is not None:
                try:
                    panel._drop_active = False
                    panel.update()
                except Exception:  # noqa: BLE001
                    pass
                state["hover_panel"] = None
        else:
            for panel in self.panels.values():
                if getattr(panel, "_drop_active", False):
                    panel._drop_active = False
                    panel.update()
        self._desk_drop_hover = False

    def update_item_drag(self, global_pos):
        state = self._drag_state
        if state is None:
            return
        state["pos"] = QPoint(int(global_pos.x()), int(global_pos.y()))
        allowed = self._cursor_on_desktop_layer(global_pos)
        target = self.panel_at_global(global_pos) if allowed else None
        if target is not None and target.zone.get("locked"):
            target = None
        if target is not None and state.get("source") == "panel" and target.zone.get("id") == state.get("source_zone"):
            target = None
        old_panel = state.get("hover_panel")
        if old_panel is not None and old_panel is not target:
            old_panel._drop_active = False
            old_panel.update()
        if target is not None:
            target._drop_active = True
            target.update()
            state["hover_panel"] = target
            self._desk_drop_hover = False
        else:
            state["hover_panel"] = None
            # 只有落在桌面层空白处才提示可放回桌面；指针在别的软件窗口上时不显示落点
            self._desk_drop_hover = bool(allowed)
        self.update()

    def finish_item_drag(self, global_pos):
        state = self._drag_state
        self._drag_state = None
        self._clear_drag_hover()
        self.update()
        if state is None:
            return
        if not self._cursor_on_desktop_layer(global_pos):
            self.update()
            return
        key = state["key"]
        keys = list(state.get("keys") or [key])
        panel = self.panel_at_global(global_pos)
        if panel is not None:
            if panel.zone.get("locked"):
                self.app.notify("分区「%s」已锁定，先解锁再放" % panel.zone["name"])
                return
            if state.get("source") == "panel" and panel.zone.get("id") == state.get("source_zone"):
                return
            try:
                self.app.handle_items_drop(keys, panel.zone["id"])
            except Exception:  # noqa: BLE001
                log.exception("internal drag drop to zone failed")
            return
        # 落在面板外的原生桌面上：把分区里的图标移出分组，系统列表坐标放到落点附近
        if state.get("source") == "desktop":
            # 原生桌面图标由 Explorer 自己拖，不经过这里
            self.update()
            return
        try:
            self.app.send_items_to_desktop(
                keys, native_screen=(global_pos.x(), global_pos.y()))
        except Exception:  # noqa: BLE001
            log.exception("internal drag drop to desktop failed")
        self.update()

    # ---- 桌面空白处接受拖放（分区图标拖回桌面）----
    def panel_at_global(self, global_pos):
        """返回屏幕坐标所在的可见分区面板，不在任何分区上返回 None。"""
        for panel in self.panels.values():
            try:
                if not panel.isVisible():
                    continue
                local = panel.mapFromGlobal(global_pos)
                if panel.rect().contains(local):
                    return panel
            except Exception:  # noqa: BLE001
                continue
        return None

    def is_pointer_over_overlay(self, global_pos):
        """真实屏幕坐标是否落在本程序的桌面层窗口上（上面没有压着别的程序窗口）。"""
        try:
            hwnd = int(self.winId())
            pt = wt.POINT(int(global_pos.x()), int(global_pos.y()))
            hit = win32desk.user32.WindowFromPoint(pt)
            if not hit:
                return False
            root = win32desk.user32.GetAncestor(ctypes.c_void_p(hit), 2)  # GA_ROOT
            return int(root or hit) == hwnd or int(hit) == hwnd
        except Exception:  # noqa: BLE001
            return self.frameGeometry().contains(global_pos)

    def drop_key_to_desktop_at(self, key, global_pos):
        """把指定桌面项放回屏幕坐标 global_pos 对应的原生桌面位置。"""
        self.app.send_item_to_desktop(key, native_screen=(global_pos.x(), global_pos.y()))

    @staticmethod
    def _mime_local_urls(mime):
        if mime is None or not mime.hasUrls():
            return []
        return [u.toLocalFile() for u in mime.urls() if u.isLocalFile()]

    def dragEnterEvent(self, event):
        if event.mimeData().hasFormat(MIME_ITEM):
            self._desk_drop_hover = True
            self.update()
            event.acceptProposedAction()
        elif self._mime_local_urls(event.mimeData()):
            # 从资源管理器拖桌面图标到分区标题 / 面板空白处（图标区由 IconView 自己接）
            log.debug("Overlay dragEnter urls=%s", self._mime_local_urls(event.mimeData())[:3])
            event.setDropAction(Qt.DropAction.CopyAction)
            event.accept()
        else:
            event.ignore()

    def dragMoveEvent(self, event):
        if event.mimeData().hasFormat(MIME_ITEM):
            event.acceptProposedAction()
        elif self._mime_local_urls(event.mimeData()):
            event.setDropAction(Qt.DropAction.CopyAction)
            event.accept()

    def dragLeaveEvent(self, event):
        self._desk_drop_hover = False
        self.update()
        super().dragLeaveEvent(event)

    def dropEvent(self, event):
        self._desk_drop_hover = False
        mime = event.mimeData()
        if mime.hasFormat(MIME_ITEM):
            key = bytes(mime.data(MIME_ITEM)).decode("utf-8", "ignore")
            if self.panel_at_global(self.mapToGlobal(event.position().toPoint())) is not None:
                self.app.handle_item_drop(key, store_mod.DESKTOP_ZONE)
            else:
                self.app.send_item_to_desktop(key)
            event.acceptProposedAction()
            return
        paths = self._mime_local_urls(mime)
        if paths:
            gp = event.globalPosition().toPoint() if hasattr(event, "globalPosition") else self.mapToGlobal(event.position().toPoint())
            panel = self.panel_at_global(gp)
            log.debug("Overlay drop paths=%s panel=%s", paths[:3], panel.zone.get("id") if panel else None)
            if panel is not None:
                self.app.handle_paths_drop(paths, panel.zone["id"])
            event.setDropAction(Qt.DropAction.CopyAction)
            event.accept()
            return
        event.ignore()

    # ---- 给面板用的入口 ----
    def open_item(self, item):
        self.app.open_item(item)

    def reveal_item(self, item):
        self.app.reveal_item(item)

    def copy_text(self, text):
        self.app.copy_text(text)

    def assign_item_to_zone(self, key, zid):
        self.app.assign_item(key, zid)

    def assign_paths_to_zone(self, paths, zid):
        self.app.assign_paths(paths, zid)

    def drop_item_to_zone(self, key, zid):
        self.app.handle_item_drop(key, zid)

    def drop_paths_to_zone(self, paths, zid):
        self.app.handle_paths_drop(paths, zid)

    def assign_or_move_item(self, item, zid):
        self.app.handle_zone_action(item, zid)

    def assign_or_move_items(self, items, zid):
        self.app.handle_items_drop([it.key for it in items], zid)

    def open_zone_folder(self, zid):
        self.app.open_zone_folder(zid)

    def map_folder_dialog(self):
        self.app.pick_mapped_folder()

    def open_storage_wizard(self):
        self.app.open_storage_wizard()

    def reset_item(self, key):
        self.app.reset_item(key)

    def reset_items(self, keys):
        self.app.reset_items(keys)

    def send_items_to_desktop(self, keys, native_screen=None):
        self.app.send_items_to_desktop(keys, native_screen=native_screen)

    def refresh_icon(self, key):
        self.app.refresh_icon(key)

    def refresh_icons(self, keys):
        self.app.refresh_icons(keys)

    def set_zone_sort(self, zid, sort_key=None, desc=None):
        self.app.set_zone_sort(zid, sort_key, desc)

    def set_zone_view(self, zid, view):
        self.app.set_zone_view(zid, view)

    def new_zone(self, x=None, y=None):
        self.app.new_zone(x, y)

    def delete_zone(self, zid):
        self.app.delete_zone(zid)

    def organize_all(self):
        self.app.organize_all()

    def rescan_now(self):
        self.app.rescan(force=True)
        for panel in self.panels.values():
            panel.icon_view.update()



def sort_items(items, zone):
    key_name = zone.get("sort", "name")
    if key_name == "mtime":
        key_func = lambda it: (it.mtime, it.name.casefold())  # noqa: E731
    elif key_name == "size":
        key_func = lambda it: (it.size, it.name.casefold())  # noqa: E731
    elif key_name == "type":
        key_func = lambda it: (it.ext or it.kind, it.name.casefold())  # noqa: E731
    else:
        key_func = lambda it: it.name.casefold()  # noqa: E731
    return sorted(items, key=key_func, reverse=bool(zone.get("desc")))