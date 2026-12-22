# -*- coding: utf-8 -*-
"""生成 6 个图标候选，拼成一张对比图给人挑。"""
from PIL import Image, ImageDraw, ImageFont
import math, os

S = 512                     # 每个图标画布
R = 108                     # 圆角
OUT = os.path.join(os.path.dirname(os.path.abspath(__file__)), "icon_options.png")
FONT = "C:/Windows/Fonts/msyhbd.ttc"

def grad(size, top, bottom):
    im = Image.new("RGB", (1, size), top)
    d = ImageDraw.Draw(im)
    for y in range(size):
        t = y / max(1, size - 1)
        d.point((0, y), (
            int(top[0] + (bottom[0] - top[0]) * t),
            int(top[1] + (bottom[1] - top[1]) * t),
            int(top[2] + (bottom[2] - top[2]) * t)))
    return im.resize((size, size))

def base(top, bottom, pad=0):
    canvas = Image.new("RGBA", (S, S), (0, 0, 0, 0))
    g = grad(S, top, bottom).convert("RGBA")
    mask = Image.new("L", (S, S), 0)
    ImageDraw.Draw(mask).rounded_rectangle([pad, pad, S - 1 - pad, S - 1 - pad], R, fill=255)
    canvas.paste(g, (0, 0), mask)
    return canvas

def ic_play_bar():                                  # A 播放 + 进度条
    im = base((26, 34, 58), (12, 16, 26))
    d = ImageDraw.Draw(im)
    d.polygon([(196, 156), (196, 336), (352, 246)], fill=(255, 255, 255, 235))
    d.rounded_rectangle([128, 386, 384, 404], 9, fill=(255, 255, 255, 60))
    d.rounded_rectangle([128, 386, 318, 404], 9, fill=(91, 124, 250, 255))
    return im

def ic_book_check():                                # B 书本 + 对勾
    im = base((16, 40, 40), (8, 22, 22))
    d = ImageDraw.Draw(im)
    d.rounded_rectangle([132, 150, 380, 360], 22, fill=(240, 246, 245, 240))
    d.rounded_rectangle([132, 150, 172, 360], 0, fill=(61, 220, 151, 255))
    for i, y in enumerate((196, 246, 296)):
        d.rounded_rectangle([200, y, 340 - i * 34, y + 14], 7, fill=(150, 165, 170, 255))
    d.line([(206, 372), (256, 408), (352, 330)], fill=(61, 220, 151, 255), width=26, joint="curve")
    return im

def ic_ring_check():                                # C 进度环 + 对勾
    im = base((22, 20, 46), (12, 11, 26))
    d = ImageDraw.Draw(im)
    d.arc([126, 126, 386, 386], -90, 170, fill=(52, 60, 96, 255), width=38)
    d.arc([126, 126, 386, 386], -90, 186, fill=(122, 96, 250, 255), width=38)
    d.line([(196, 262), (240, 306), (330, 214)], fill=(255, 255, 255, 240), width=24, joint="curve")
    return im

def ic_cap():                                       # D 学士帽
    im = base((40, 26, 60), (20, 12, 32))
    d = ImageDraw.Draw(im)
    d.polygon([(256, 132), (416, 208), (256, 284), (96, 208)], fill=(255, 255, 255, 240))
    d.rectangle([180, 236, 332, 300], fill=(255, 255, 255, 240))
    d.rounded_rectangle([180, 296, 332, 336], 20, fill=(255, 255, 255, 240))
    d.line([(390, 216), (390, 320)], fill=(255, 200, 84, 255), width=14)
    d.ellipse([378, 312, 402, 336], fill=(255, 200, 84, 255))
    return im

def ic_monitor_ok():                                # E 屏幕 + 对勾
    im = base((18, 30, 52), (10, 16, 28))
    d = ImageDraw.Draw(im)
    d.rounded_rectangle([116, 140, 396, 330], 26, outline=(126, 154, 255, 255), width=20)
    d.line([(206, 388), (306, 388)], fill=(126, 154, 255, 255), width=18)
    d.line([(256, 332), (256, 386)], fill=(126, 154, 255, 255), width=18)
    d.line([(190, 236), (240, 286), (330, 190)], fill=(61, 220, 151, 255), width=24, joint="curve")
    return im

def ic_flat_letter():                               # F 单色扁平 C + 播放点
    im = base((36, 44, 62), (24, 30, 44))
    d = ImageDraw.Draw(im)
    d.arc([132, 132, 380, 380], 40, 320, fill=(255, 255, 255, 235), width=44)
    d.ellipse([236, 236, 300, 300], fill=(91, 124, 250, 255))
    return im

cands = [("A 播放+进度", ic_play_bar), ("B 书本+勾", ic_book_check),
         ("C 进度环+勾", ic_ring_check), ("D 学士帽", ic_cap),
         ("E 屏幕+勾", ic_monitor_ok), ("F 单色 C", ic_flat_letter)]

cell, gap, label_h = 512, 40, 56
cols, rows = 3, 2
W = cols * cell + (cols + 1) * gap
H = rows * (cell + label_h) + (rows + 1) * gap
sheet = Image.new("RGB", (W, H), (250, 250, 252))
d = ImageDraw.Draw(sheet)
f = ImageFont.truetype(FONT, 34)
for i, (name, fn) in enumerate(cands):
    r, c = divmod(i, cols)
    x = gap + c * (cell + gap)
    y = gap + r * (cell + label_h + gap)
    sheet.paste(Image.new("RGB", (cell, cell), (232, 234, 240)), (x, y))
    sheet.paste(fn().convert("RGB"), (x, y), fn().split()[3])
    tw = d.textlength(name, font=f)
    d.text((x + (cell - tw) / 2, y + cell + 10), name, font=f, fill=(40, 44, 56))
sheet.save(OUT, "PNG")
print("已生成", OUT, sheet.size)

# 顺手存单独大图，选定后可直接用
d2 = os.path.join(os.path.dirname(OUT), "cand")
os.makedirs(d2, exist_ok=True)
for name, fn in cands:
    im = fn()
    im.resize((256, 256), Image.LANCZOS).save(os.path.join(d2, name.split()[0] + ".png"))
print("单图 ->", d2)
