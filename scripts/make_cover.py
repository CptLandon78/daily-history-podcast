#!/usr/bin/env python3
from PIL import Image, ImageDraw, ImageFont, ImageFilter
import random
W = 1400
NAVY_TOP, NAVY_BOT = (14, 24, 52), (6, 11, 28)
GOLD, GOLD_DIM = (214, 178, 94), (150, 122, 62)
img = Image.new("RGB", (W, W))
px = img.load()
for y in range(W):
    t = y / W
    c = tuple(int(NAVY_TOP[i] * (1 - t) + NAVY_BOT[i] * t) for i in range(3))
    for x in range(W): px[x, y] = c
# vignette
v = Image.new("L", (W, W), 0); ImageDraw.Draw(v).ellipse((-200, -200, W + 200, W + 200), fill=255)
v = v.filter(ImageFilter.GaussianBlur(200))
img = Image.composite(img, Image.new("RGB", (W, W), (3, 6, 16)), v)
d = ImageDraw.Draw(img)
# double border
for inset, w in ((60, 5), (88, 2)): d.rectangle((inset, inset, W - inset, W - inset), outline=GOLD, width=w)
# corner ornaments
for cx, cy in ((60, 60), (W - 60, 60), (60, W - 60), (W - 60, W - 60)):
    d.ellipse((cx - 14, cy - 14, cx + 14, cy + 14), fill=GOLD)
CIN = "/usr/share/fonts/truetype/sand-box/google/Cinzel/Cinzel-VariableFont_wght.ttf"
COR = "/usr/share/fonts/truetype/sand-box/google/Cormorant Garamond/CormorantGaramond-Italic-VariableFont_wght.ttf"
def font(path, size, wght=None):
    f = ImageFont.truetype(path, size)
    if wght:
        try: f.set_variation_by_axes([wght])
        except Exception: pass
    return f
def centered(text, y, f, fill, spacing=0):
    # manual letter spacing
    widths = [d.textlength(ch, font=f) for ch in text]
    total = sum(widths) + spacing * (len(text) - 1)
    x = (W - total) / 2
    for ch, w in zip(text, widths):
        d.text((x, y), ch, font=f, fill=fill); x += w + spacing
def rule(y, half=300):
    d.line((W / 2 - half, y, W / 2 - 20, y), fill=GOLD, width=3)
    d.line((W / 2 + 20, y, W / 2 + half, y), fill=GOLD, width=3)
    d.polygon([(W / 2, y - 10), (W / 2 + 12, y), (W / 2, y + 10), (W / 2 - 12, y)], fill=GOLD)
centered("— A PODCAST OF —", 330, font(CIN, 38, 500), GOLD_DIM, 6)
centered("DAILY", 440, font(CIN, 210, 700), GOLD, 14)
centered("HISTORY", 670, font(CIN, 210, 700), GOLD, 14)
rule(960)
centered("1400 – 1815", 1010, font(CIN, 110, 600), GOLD, 8)
centered("one year at a time", 1180, font(COR, 62), GOLD_DIM, 3)
img.save("cover.jpg", "JPEG", quality=88, optimize=True)
print(img.size)
