"""Draws tools/win-gui/hazync.ico from the logo's own geometry (brand.py: https://hazync.org/favicon.svg).

The favicon is three rectangles in a 32x32 viewBox, so it is drawn here exactly, at each size Windows asks an icon
for, supersampled 8x for the rounded corner. Deterministic: same Pillow, same bytes. Run: python3 make_icon.py
"""
import os
from PIL import Image, ImageDraw

SIZES = (16, 20, 24, 32, 40, 48, 64, 128, 256)
SS = 8


def draw(n):
    s = n * SS / 32.0
    im = Image.new("RGBA", (n * SS, n * SS), (0, 0, 0, 0))
    d = ImageDraw.Draw(im)
    d.rounded_rectangle([0, 0, 32 * s - 1, 32 * s - 1], radius=6 * s, fill="#e3e7ea")
    d.rectangle([5 * s, 10 * s, 22 * s - 1, 22 * s - 1], fill="#16212b")
    d.rectangle([22 * s, 10 * s, 27 * s - 1, 22 * s - 1], fill="#c46a0c")
    return im.resize((n, n), Image.LANCZOS)


if __name__ == "__main__":
    out = os.path.join(os.path.dirname(os.path.abspath(__file__)), "hazync.ico")
    big = draw(256)
    big.save(out, format="ICO", sizes=[(n, n) for n in SIZES], append_images=[draw(n) for n in SIZES[:-1]])
    print(out)
