"""The app's artwork: the header strip (a clip being trimmed on a timeline) and the window icon.

python ui_art.py   rebuilds assets/hero.png and assets/icon.ico (the app only reads those two files)."""
import math
from pathlib import Path

from PIL import Image, ImageDraw, ImageFont

import sys
HERE = Path(sys.executable).resolve().parent if getattr(sys, "frozen", False) else Path(__file__).resolve().parent
ASSETS = HERE / "assets"
TITLE_FONT = r"C:\Windows\Fonts\seguibl.ttf"
TEXT_FONT = r"C:\Windows\Fonts\segoeui.ttf"

BG = (17, 16, 19)
BAR = (58, 56, 63)
ACCENT = (255, 106, 61)
WHITE = (244, 242, 239)
MUTED = (165, 162, 168)
SS = 2      # drawn this much bigger, then shrunk, for smooth edges


def _wave(i):
    """A made-up but song-like level for bar i, 0..1: phrases, beats and a little grit."""
    phrase = 0.55 + 0.45 * math.sin(i * 0.031 + 1.1) * math.sin(i * 0.0127 + 0.4)
    beat = 0.5 + 0.5 * abs(math.sin(i * 0.26))
    grit = 0.5 + 0.5 * math.sin(i * 1.73 + math.sin(i * 0.61) * 3)
    return min(1.0, max(0.08, phrase * (0.45 * beat + 0.55 * grit)))


def hero(w=3400, h=240):
    """The strip, at 2x. The app cuts it from the left to fit the window, so the name always shows."""
    img = Image.new("RGB", (w * SS, h * SS), BG)
    d = ImageDraw.Draw(img)
    sel_a, sel_b = 1020 * SS, 1500 * SS     # the selected clip
    play = 1305 * SS
    mid = h * SS * 0.5
    step, width = 14 * SS, 7 * SS
    max_h = h * SS * 0.62
    start = 560 * SS
    for i, x in enumerate(range(start, w * SS, step)):
        bar_h = max(width, _wave(i) * max_h)
        inside = sel_a <= x <= sel_b - width
        if inside:
            color = ACCENT
        else:
            k = min(1.0, (x - start) / (130 * SS))      # the wave grows out of the background, next to the name
            color = tuple(int(BG[c] + (BAR[c] - BG[c]) * k) for c in range(3))
        d.rounded_rectangle((x, mid - bar_h / 2, x + width, mid + bar_h / 2), radius=width // 2, fill=color)
    # the clip's frame and its trim handles
    top, bottom = h * SS * 0.1, h * SS * 0.9
    d.rounded_rectangle((sel_a - 14 * SS, top, sel_b + 14 * SS, bottom), radius=14 * SS, outline=ACCENT, width=3 * SS)
    for x in (sel_a - 14 * SS, sel_b + 14 * SS):
        d.rounded_rectangle((x - 7 * SS, top + 34 * SS, x + 7 * SS, bottom - 34 * SS), radius=7 * SS, fill=ACCENT)
    # the playhead
    d.rectangle((play - 2 * SS, top - 4 * SS, play + 2 * SS, bottom + 4 * SS), fill=WHITE)
    d.ellipse((play - 10 * SS, top - 16 * SS, play + 10 * SS, top + 4 * SS), fill=WHITE)
    # the name
    d.text((40 * SS, 54 * SS), "rhyclip", font=ImageFont.truetype(TITLE_FONT, 84 * SS), fill=WHITE)
    d.text((44 * SS, 164 * SS), "replay in, video out", font=ImageFont.truetype(TEXT_FONT, 30 * SS), fill=MUTED)
    return img.resize((w, h), Image.LANCZOS)


def icon(size=256):
    """Dark square, coral play triangle between two trim handles."""
    s = size * 4
    img = Image.new("RGBA", (s, s), (0, 0, 0, 0))
    d = ImageDraw.Draw(img)
    d.rounded_rectangle((0, 0, s - 1, s - 1), radius=s * 0.2, fill=BG + (255,))
    for x in (s * 0.16, s * 0.76):
        d.rounded_rectangle((x, s * 0.2, x + s * 0.08, s * 0.8), radius=s * 0.04, fill=WHITE + (255,))
    d.polygon([(s * 0.36, s * 0.27), (s * 0.68, s * 0.5), (s * 0.36, s * 0.73)], fill=ACCENT + (255,))
    return img.resize((size, size), Image.LANCZOS)


if __name__ == "__main__":
    ASSETS.mkdir(exist_ok=True)
    hero().save(ASSETS / "hero.png", optimize=True)
    icon().save(ASSETS / "icon.ico", sizes=[(16, 16), (24, 24), (32, 32), (48, 48), (64, 64), (128, 128), (256, 256)])
    print("assets written:", ", ".join("%s %d KB" % (p.name, p.stat().st_size // 1024) for p in sorted(ASSETS.iterdir())))
