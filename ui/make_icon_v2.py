# -*- coding: utf-8 -*-
"""网课控制台图标 v2：播放三角 + 进度条（用户选定的 A 方案）。
画 1024 → 导出 icon.ico(16~256) / icon-256.png / icon-512.png / icon-1024.png
"""
from PIL import Image, ImageDraw, ImageFilter
import os

S = 1024
HERE = os.path.dirname(os.path.abspath(__file__))
STATIC = os.path.join(HERE, "static")
RAD = 216                      # 圆角半径（相对 1024）

def vgrad(size, top, bottom):
    strip = Image.new("RGB", (1, size))
    d = ImageDraw.Draw(strip)
    for y in range(size):
        t = y / (size - 1)
        # 轻微 gamma，让上部亮一点
        tt = t ** 0.88
        d.point((0, y), tuple(int(a + (b - a) * tt) for a, b in zip(top, bottom)))
    return strip.resize((size, size))

def build(size=1024, rounded=True, bg=True):
    im = Image.new("RGBA", (size, size), (0, 0, 0, 0))
    if bg:
        g = vgrad(size, (32, 42, 72), (14, 18, 30)).convert("RGBA")
        mask = Image.new("L", (size, size), 0)
        md = ImageDraw.Draw(mask)
        if rounded:
            md.rounded_rectangle([0, 0, size - 1, size - 1], int(RAD * size / 1024), fill=255)
        else:
            md.rectangle([0, 0, size, size], fill=255)
        im.paste(g, (0, 0), mask)

        # 中心柔光（让三角更跳）
        glow = Image.new("RGBA", (size, size), (0, 0, 0, 0))
        gd = ImageDraw.Draw(glow)
        cx, r = size * 0.5, size * 0.30
        gd.ellipse([cx - r * 1.5, size * 0.30, cx + r * 1.5, size * 0.72],
                   fill=(91, 124, 250, 46))
        im.alpha_composite(glow.filter(ImageFilter.GaussianBlur(size * 0.09)))

    d = ImageDraw.Draw(im)
    k = size / 1024.0

    # 播放三角（右侧略宽，视觉重心居中）
    tri = [(400 * k, 318 * k), (400 * k, 660 * k), (706 * k, 489 * k)]
    d.polygon(tri, fill=(255, 255, 255, 245))

    # 进度条：底槽 + 已完成段 + 端点圆
    y0, y1 = 772 * k, 800 * k
    x0, x1 = 268 * k, 756 * k
    frac = 0.66
    xp = x0 + (x1 - x0) * frac
    d.rounded_rectangle([x0, y0, x1, y1], (y1 - y0) / 2, fill=(255, 255, 255, 56))
    d.rounded_rectangle([x0, y0, xp, y1], (y1 - y0) / 2, fill=(86, 128, 255, 255))
    d.ellipse([xp - 22 * k, (y0 + y1) / 2 - 22 * k, xp + 22 * k, (y0 + y1) / 2 + 22 * k],
              fill=(255, 255, 255, 240))
    return im

os.makedirs(STATIC, exist_ok=True)
big = build(1024)
big.save(os.path.join(STATIC, "icon-1024.png"))
big.resize((512, 512), Image.LANCZOS).save(os.path.join(STATIC, "icon-512.png"))
big.resize((256, 256), Image.LANCZOS).save(os.path.join(STATIC, "icon-256.png"))

# ico：小尺寸单独重画（不加圆角阴影细节，线条加粗），保证 16/32 也认得出
ico_path = os.path.join(STATIC, "icon.ico")
sizes = [16, 24, 32, 48, 64, 128, 256]
frames = []
for s in sizes:
    frames.append(build(s).resize((s, s), Image.LANCZOS))
frames[-1].save(ico_path, format="ICO",
                sizes=[(s, s) for s in sizes], append_images=frames[:-1])
print("ico:", ico_path, os.path.getsize(ico_path), "bytes")
print("png:", os.path.getsize(os.path.join(STATIC, "icon-256.png")), "bytes")

# Windows 的快捷方式/托盘都不认中文路径里的 ico，另存一份到纯 ASCII 目录
import shutil
ascii_dir = r"C:\Users\Public"
os.makedirs(ascii_dir, exist_ok=True)
_dst = os.path.join(ascii_dir, "chaoxingui-icon.ico")
try:
    if os.path.exists(_dst):
        os.remove(_dst)
    shutil.copyfile(ico_path, _dst)
except OSError as e:
    print("ascii copy skipped:", e)
print("ascii copy:", _dst)
