"""Draws the capture app's icons (a camera on the wiki's blue). Run once; the
PNGs are committed.  python tools/make_capture_icons.py"""
from pathlib import Path
from PIL import Image, ImageDraw

OUT = Path(__file__).resolve().parent.parent / "wiki" / "static" / "capture"
BLUE, WHITE = (31, 111, 235, 255), (255, 255, 255, 255)


def icon(size: int, inset: float, rounded: bool) -> Image.Image:
    s = size * 4                                   # draw large, shrink for smooth edges
    im = Image.new("RGBA", (s, s), (0, 0, 0, 0))
    d = ImageDraw.Draw(im)
    if rounded:
        d.rounded_rectangle((0, 0, s - 1, s - 1), radius=s * 0.22, fill=BLUE)
    else:
        d.rectangle((0, 0, s, s), fill=BLUE)
    a = s * inset                                  # the camera's box
    w = s - 2 * a
    left, right = a, a + w
    top, bottom = a + w * 0.22, a + w * 0.82
    d.rounded_rectangle((left, top, right, bottom), radius=w * 0.09, fill=WHITE)
    d.rounded_rectangle((a + w * 0.33, a + w * 0.12, a + w * 0.67, top + w * 0.08), radius=w * 0.04, fill=WHITE)
    cx, cy, r = s / 2, (top + bottom) / 2, w * 0.19
    d.ellipse((cx - r, cy - r, cx + r, cy + r), fill=BLUE)
    r2 = w * 0.11
    d.ellipse((cx - r2, cy - r2, cx + r2, cy + r2), fill=WHITE)
    return im.resize((size, size), Image.LANCZOS)


icon(192, 0.20, True).save(OUT / "icon-192.png", optimize=True)
icon(512, 0.20, True).save(OUT / "icon-512.png", optimize=True)
icon(512, 0.28, False).save(OUT / "icon-maskable-512.png", optimize=True)   # safe zone for round masks
icon(180, 0.20, False).convert("RGB").save(OUT / "icon-180.png", optimize=True)  # iOS rounds it itself
