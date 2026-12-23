# -*- coding: utf-8 -*-
"""生成「虫子酒馆 / BugTavern」图标（无需外部素材）。

口径（2026-11-30 用户定）：**去掉外圈描边**；深木圆角底 + 米白虫形，
同一符号复用到窗口标题栏品牌位（`adapters/ui/index.html` 的内联 SVG，形状一致）。
"""
import os
from PIL import Image, ImageDraw

HERE = os.path.dirname(os.path.abspath(__file__))
ROOT = os.path.dirname(HERE)
OUT = os.path.join(ROOT, "bugtavern.ico")

BG = (26, 20, 16, 255)
BUG = (236, 227, 212, 255)   # = 界面 --ink（标题栏那个虫子是米白，图标要对齐，用户 2026-11-30）


def draw(size: int) -> Image.Image:
    s = size * 4                      # 先大后缩，边缘干净
    im = Image.new("RGBA", (s, s), (0, 0, 0, 0))
    d = ImageDraw.Draw(im)
    r = int(s * 0.26)
    m = int(s * 0.04)
    d.rounded_rectangle([m, m, s - m, s - m], radius=r, fill=BG)      # 不描边（去掉外圈白边）
    cx, cy = s * 0.5, s * 0.555
    bw, bh = s * 0.34, s * 0.40
    # 身体
    d.ellipse([cx - bw / 2, cy - bh / 2, cx + bw / 2, cy + bh / 2], fill=BUG)
    # 头
    d.ellipse([cx - s * 0.12, cy - bh * 0.92, cx + s * 0.12, cy - bh * 0.46], fill=BUG)
    # 触角
    d.line([cx - s * 0.05, cy - bh * 0.78, cx - s * 0.21, cy - bh * 1.12], fill=BUG, width=max(2, s // 24))
    d.line([cx + s * 0.05, cy - bh * 0.78, cx + s * 0.21, cy - bh * 1.12], fill=BUG, width=max(2, s // 24))
    # 腿
    for k in (-1, 0, 1):
        y = cy + k * bh * 0.30
        d.line([cx - bw * 0.40, y, cx - bw * 1.02, y + k * bh * 0.20], fill=BUG, width=max(2, s // 24))
        d.line([cx + bw * 0.40, y, cx + bw * 1.02, y + k * bh * 0.20], fill=BUG, width=max(2, s // 24))
    # 中缝与头身分界：用底色切，不加白线
    d.line([cx, cy - bh * 0.34, cx, cy + bh * 0.44], fill=BG, width=max(2, s // 30))
    d.line([cx - s * 0.11, cy - bh * 0.46, cx + s * 0.11, cy - bh * 0.46],
           fill=BG, width=max(2, s // 34))
    return im.resize((size, size), Image.LANCZOS)


def main() -> int:
    sizes = [16, 24, 32, 48, 64, 128, 256]
    imgs = [draw(x) for x in sizes]
    imgs[-1].save(OUT, format="ICO", sizes=[(x, x) for x in sizes], append_images=imgs[:-1])
    png_dir = os.path.join(ROOT, "assets")
    os.makedirs(png_dir, exist_ok=True)
    draw(256).save(os.path.join(png_dir, "logomark.png"))
    print("icon ->", OUT, os.path.getsize(OUT), "bytes")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
