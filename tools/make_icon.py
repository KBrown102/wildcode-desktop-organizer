# -*- coding: utf-8 -*-
"""生成托盘 / exe / 安装包共用的图标 assets/app.ico（蓝色四格圆角图标，和托盘里画的一样）。

只依赖 Pillow。改完图标重新执行：
    py -3.12 tools\\make_icon.py
"""

import os
import sys

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
OUT = os.path.join(ROOT, "assets", "app.ico")

S = 512        # 超采样基准尺寸
BASE = 256     # 写入 ICO 的主尺寸
COLOR_A = (0x5B, 0x8C, 0xFF)
COLOR_B = (0x7C, 0x5C, 0xFF)
SIZES = [(16, 16), (20, 20), (24, 24), (32, 32), (40, 40), (48, 48), (64, 64), (128, 128), (256, 256)]


def build_image():
    from PIL import Image, ImageDraw

    grad = Image.new("RGBA", (S, S))
    px = grad.load()
    for y in range(S):
        for x in range(S):
            t = (x + y) / (2.0 * (S - 1))
            px[x, y] = (
                int(COLOR_A[0] + (COLOR_B[0] - COLOR_A[0]) * t),
                int(COLOR_A[1] + (COLOR_B[1] - COLOR_A[1]) * t),
                int(COLOR_A[2] + (COLOR_B[2] - COLOR_A[2]) * t),
                255,
            )

    mask = Image.new("L", (S, S), 0)
    ImageDraw.Draw(mask).rounded_rectangle([10, 10, S - 10, S - 10], radius=int(S * 0.22), fill=255)

    img = Image.new("RGBA", (S, S), (0, 0, 0, 0))
    img.paste(grad, (0, 0), mask)

    draw = ImageDraw.Draw(img)
    k = S / 64.0
    for cx, cy in ((18, 18), (34, 18), (18, 34), (34, 34)):
        x0, y0 = int(cx * k), int(cy * k)
        x1, y1 = int((cx + 12) * k), int((cy + 12) * k)
        draw.rounded_rectangle([x0, y0, x1 - 1, y1 - 1], radius=int(3 * k), fill=(255, 255, 255, 235))
    return img.resize((BASE, BASE), Image.LANCZOS)


def main():
    try:
        from PIL import Image
    except ImportError:
        print("缺少 Pillow：py -3.12 -m pip install pillow")
        return 1
    os.makedirs(os.path.dirname(OUT), exist_ok=True)
    image = build_image()
    image.save(OUT, format="ICO", sizes=SIZES)
    print("已生成 %s（%d 字节）" % (OUT, os.path.getsize(OUT)))
    return 0


if __name__ == "__main__":
    sys.exit(main())