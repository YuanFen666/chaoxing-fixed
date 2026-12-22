# -*- coding: utf-8 -*-
"""生成网课控制台的图标（多尺寸 .ico + 256 png）。
设计：深色圆角方底 + 靛蓝进度环 + 绿色完成弧 + 白色「网」字。
跑法：python ui\make_icon.py
"""
from pathlib import Path

from PIL import Image, ImageDraw, ImageFont

UI = Path(__file__).resolve().parent
OUT_ICO = UI / "static" / "icon.ico"
OUT_PNG = UI / "static" / "icon-256.png"
OUT_BIG = UI / "static" / "icon-512.png"

S = 1024
BG_TOP = (23, 28, 44)
BG_BOT = (10, 12, 18)
ACCENT = (91, 124, 250)
OK = (61, 220, 151)


def rounded(size, radius):
    m = Image.new("L", (size, size), 0)
    ImageDraw.Draw(m).rounded_rectangle([0, 0, size - 1, size - 1], radius, fill=255)
    return m


def main() -> int:
    img = Image.new("RGBA", (S, S), (0, 0, 0, 0))
    # 1) 竖向渐变底
    grad = Image.new("RGBA", (S, S))
    gd = ImageDraw.Draw(grad)
    for y in range(S):
        t = y / (S - 1)
        gd.line([(0, y), (S, y)],
                fill=(int(BG_TOP[0] + (BG_BOT[0] - BG_TOP[0]) * t),
                      int(BG_TOP[1] + (BG_BOT[1] - BG_TOP[1]) * t),
                      int(BG_TOP[2] + (BG_BOT[2] - BG_TOP[2]) * t), 255))
    img.paste(grad, (0, 0), rounded(S, 200))

    # 2) 中心柔光
    glow = Image.new("RGBA", (S, S), (0, 0, 0, 0))
    ImageDraw.Draw(glow).ellipse([110, 60, S - 110, S - 60], fill=(91, 124, 250, 46))
    img = Image.alpha_composite(img, glow)

    # 3) 进度环：底环 + 靛蓝 270° + 绿色收尾
    d = ImageDraw.Draw(img)
    box = [196, 196, S - 196, S - 196]
    d.arc(box, 0, 360, fill=(42, 52, 78, 255), width=46)
    d.arc(box, -90, 190, fill=ACCENT + (255,), width=46)
    d.arc(box, 190, 236, fill=OK + (255,), width=46)
    # 环上小圆点（起点）
    d.ellipse([S / 2 - 24, 172, S / 2 + 24, 220], fill=(255, 255, 255, 255))

    # 4) 中间的「网」字
    font = None
    for name in ("msyhbd.ttc", "msyh.ttc", "simhei.ttf", "Deng.ttf"):
        p = Path("C:/Windows/Fonts") / name
        if p.exists():
            try:
                font = ImageFont.truetype(str(p), 430, index=0)
                break
            except OSError:
                continue
    if font is None:
        raise SystemExit("找不到中文字体")
    txt = "网"
    bb = d.textbbox((0, 0), txt, font=font)
    w, h = bb[2] - bb[0], bb[3] - bb[1]
    d.text(((S - w) / 2 - bb[0], (S - h) / 2 - bb[1] - 6), txt,
           font=font, fill=(240, 244, 255, 255))

    img.save(OUT_BIG)
    img.resize((256, 256), Image.LANCZOS).save(OUT_PNG)
    sizes = [(256, 256), (128, 128), (64, 64), (48, 48), (32, 32), (24, 24), (16, 16)]
    img.save(OUT_ICO, format="ICO", sizes=sizes)
    print("ok", OUT_ICO.stat().st_size, OUT_PNG.stat().st_size)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
