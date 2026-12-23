"""Draws the dirt on the tablet's screen (dust, grime, wipe marks, fingerprints, scratches) and puts it into
web/index.html as a data URI (--dirt). Same picture on every run. Usage: python tools/make_dirt.py [index.html]"""
import base64
import io
import math
import random
import re
import sys
from pathlib import Path

from PIL import Image, ImageChops, ImageDraw, ImageFilter

W, H = 1000, 640
R = random.Random(42)


def noise(w: int, h: int, lo: int, hi: int) -> Image.Image:
    """Clouds: random dots blown up, five sizes on top of each other. lo..hi of the range becomes black..white."""
    im = None
    for k in range(5):
        a, b = w << k, h << k
        o = Image.frombytes("L", (a, b), bytes(R.randrange(256) for _ in range(a * b))).resize((W, H), Image.BICUBIC)
        im = o if im is None else Image.blend(im, o, (.42, .3, .2, .14)[k - 1])
    return im.point(lambda v: max(0, min(255, (v - lo) * 255 // (hi - lo))))


def scale(im: Image.Image, f: float) -> Image.Image:
    return im.point(lambda v: int(v * f))


def edge() -> Image.Image:
    """White at the rim, black in the middle: nobody wipes the corners."""
    im = Image.new("L", (W, H), 255)
    ImageDraw.Draw(im).rounded_rectangle((55, 45, W - 55, H - 45), 90, fill=0)
    return im.filter(ImageFilter.GaussianBlur(42))


def patch(n: int, size: tuple[int, int], lo: int, hi: int) -> Image.Image:
    """Small clouds for one print."""
    im = Image.frombytes("L", (n, n), bytes(R.randrange(256) for _ in range(n * n))).resize(size, Image.BICUBIC)
    return im.point(lambda v: max(0, min(255, (v - lo) * 255 // (hi - lo))))


def fingerprint(w: int, angle: float, lean: float, drag: int = 0) -> Image.Image:
    """A touch, w px wide: fine ridges that run up, round a core and down again (a loop), pressed unevenly, half smudged.
    drag > 0: the finger slid that far."""
    k = 3  # drawn larger, then scaled down
    W2, H2 = w * k, int(w * 1.35) * k
    wx, wy = patch(4, (W2, H2), 0, 255).load(), patch(4, (W2, H2), 0, 255).load()
    ridge = Image.new("L", (W2, H2))
    px = ridge.load()
    cx, cy, pitch = W2 * .5, H2 * .46, 3.5 * k
    for y in range(H2):
        for x in range(W2):
            u, v = x + (wx[x, y] - 128) * .035 * k, y + (wy[x, y] - 128) * .035 * k
            below = max(0.0, v - cy)
            dx = u - cx - lean * below - .0016 / k * lean * below * below
            r = math.hypot(dx, min(0.0, v - cy) * .86)  # arches above the core, legs below it
            px[x, y] = int(127 + 127 * math.sin(r / pitch * 2 * math.pi))
    # where the skin really touched: an uneven oval, one side pressed harder
    area = Image.new("L", (W2, H2), 0)
    ImageDraw.Draw(area).ellipse((W2 * .12, H2 * .08, W2 * .88, H2 * .92), fill=255)
    area = area.filter(ImageFilter.GaussianBlur(W2 / 16))
    area = ImageChops.multiply(area, patch(4, (W2, H2), -160, 200))
    ridge = ImageChops.multiply(ridge, patch(5, (W2, H2), -40, 200))  # ridges only here and there
    im = ImageChops.multiply(ImageChops.lighter(ridge, Image.new("L", (W2, H2), 60)), area)
    if drag:
        out = Image.new("L", (W2, H2 + drag * k), 0)
        for i in range(0, drag * k, 2):
            layer = Image.new("L", out.size, 0)
            layer.paste(scale(im, .75 * (1 - i / (drag * k)) ** 1.5), (0, i))
            out = ImageChops.lighter(out, layer)
        im = out.filter(ImageFilter.GaussianBlur(k))
    im = im.resize((im.width // k, im.height // k), Image.LANCZOS)
    return im.rotate(angle, Image.BICUBIC, expand=True)


def dirt() -> Image.Image:
    rim = edge()
    light = scale(noise(5, 3, 80, 200), .07)                                     # haze
    light = ImageChops.lighter(light, scale(ImageChops.multiply(noise(12, 8, 85, 190), rim), .24))  # dust at the rim
    # wiped once with a sleeve: arcs of fine streaks
    wipe = Image.new("L", (W, H), 0)
    d = ImageDraw.Draw(wipe)
    for cx, cy, r0, n, a0, a1 in ((330, 980, 560, 46, 235, 300), (900, -260, 640, 38, 95, 142)):
        for i in range(n):
            r = r0 + i * 3.1 + R.uniform(-1, 1)
            s = a0 + R.uniform(0, 14)
            d.arc((cx - r, cy - r, cx + r, cy + r), s, a1 - R.uniform(0, 18), fill=R.randrange(14, 62), width=R.choice((1, 2, 3)))
    light = ImageChops.lighter(light, wipe.filter(ImageFilter.GaussianBlur(1)))
    for x, y, w, ang, lean, drag, f in ((600, 440, 76, 28, .5, 0, .62), (668, 497, 70, 40, .45, 0, .42), (215, 505, 80, -24, -.5, 0, .55),
                                        (905, 455, 74, 52, .4, 110, .40), (395, 560, 66, -62, -.3, 150, .34)):
        full = Image.new("L", (W, H), 0)
        fp = scale(fingerprint(w, ang, lean, drag), f)
        full.paste(fp, (x - fp.width // 2, y - fp.height // 2))
        light = ImageChops.lighter(light, full)
    d = ImageDraw.Draw(light)
    for _ in range(620):  # dust, denser at the rim
        x, y = R.randrange(W), R.randrange(H)
        if R.random() < .3 + rim.getpixel((x, y)) / 255:
            r = R.choice((.5, .5, .7, .9, 1.3))
            d.ellipse((x - r, y - r, x + r, y + r), fill=R.randrange(50, 150))
    for _ in range(9):  # lint
        x, y, a = R.randrange(W), R.randrange(H), R.uniform(0, 6)
        pts = [(x, y)]
        for _ in range(9):
            a += R.uniform(-.6, .6)
            pts.append((pts[-1][0] + 3 * math.cos(a), pts[-1][1] + 3 * math.sin(a)))
        d.line(pts, fill=95, width=1)
    for _ in range(16):  # scratches
        x, y, a, n = R.randrange(W), R.randrange(H), R.uniform(-.7, .5), R.randrange(40, 210)
        d.line((x, y, x + n * math.cos(a), y + n * math.sin(a)), fill=R.randrange(35, 90), width=1)
    dark = scale(ImageChops.multiply(noise(9, 6, 80, 190), rim), .30)            # grime in the corners
    dark = ImageChops.lighter(dark, scale(noise(6, 4, 130, 210), .12))
    out = Image.merge("RGBA", (*(Image.new("L", (W, H), c) for c in (30, 21, 11)), dark))
    return Image.alpha_composite(out, Image.merge("RGBA", (*(Image.new("L", (W, H), c) for c in (206, 192, 166)), light)))


if __name__ == "__main__":
    page = Path(sys.argv[1]) if len(sys.argv) > 1 else Path(__file__).parent.parent / "web" / "index.html"
    buf = io.BytesIO()
    dirt().save(buf, "WEBP", quality=20, alpha_quality=70, method=6)
    html = page.read_bytes().decode("utf-8")
    html, n = re.subn(r"--dirt: url\([^)]*\)", lambda _: f"--dirt: url(data:image/webp;base64,{base64.b64encode(buf.getvalue()).decode()})", html)
    if n != 1:
        sys.exit("--dirt not found in the page")
    page.write_bytes(html.encode("utf-8"))
    print(f"{len(buf.getvalue()) // 1024} KB")
