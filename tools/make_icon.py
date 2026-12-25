# -*- coding: utf-8 -*-
"""生成托盘 / exe / 安装包共用的图标 assets/app.ico。

源图：assets/app_icon_1024.png（WildCode 黑金代码框 + 白色四格，透明底；矢量源 assets/app_icon.svg）。
只依赖 Pillow。改完源图重新执行：
    py -3.12 tools/make_icon.py
"""

import os
import sys

from PIL import Image

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
SRC = os.path.join(ROOT, "assets", "app_icon_1024.png")
OUT = os.path.join(ROOT, "assets", "app.ico")
SIZES = [(16, 16), (20, 20), (24, 24), (32, 32), (40, 40), (48, 48), (64, 64), (128, 128), (256, 256)]


def main():
    if not os.path.isfile(SRC):
        print("缺少源图：%s" % SRC)
        return 1
    image = Image.open(SRC).convert("RGBA")
    if image.width != image.height:
        print("源图不是正方形：%d×%d" % image.size)
        return 1
    os.makedirs(os.path.dirname(OUT), exist_ok=True)
    image.save(OUT, format="ICO", sizes=SIZES)
    print("已生成 %s（%d 字节）" % (OUT, os.path.getsize(OUT)))
    return 0


if __name__ == "__main__":
    sys.exit(main())
