"""Draws the app icon (our own hexagon mark, matching the dashboard's i-logo) as a multi-size .ico."""

import math
import sys
from pathlib import Path

from PIL import Image, ImageDraw, ImageFilter

CYAN = (79, 216, 255, 255)
GLOW = (79, 216, 255, 140)
BG = (6, 24, 36, 255)


def hexagon(cx, cy, r):
    return [(cx + r * math.cos(math.radians(a)), cy + r * math.sin(math.radians(a))) for a in range(-90, 270, 60)]


def draw(size: int) -> Image.Image:
    s = size * 4  # supersample, then shrink for smooth edges
    img = Image.new("RGBA", (s, s), (0, 0, 0, 0))
    d = ImageDraw.Draw(img)
    c = s / 2
    d.polygon(hexagon(c, c, s * 0.48), fill=BG)
    w = max(4, int(s * 0.05))
    glow = Image.new("RGBA", (s, s), (0, 0, 0, 0))
    g = ImageDraw.Draw(glow)
    outer, inner = hexagon(c, c, s * 0.42), hexagon(c, c, s * 0.2)
    g.line(outer + [outer[0]], fill=GLOW, width=w * 3, joint="curve")
    img = Image.alpha_composite(img, glow.filter(ImageFilter.GaussianBlur(s * 0.03)))
    d = ImageDraw.Draw(img)
    d.line(outer + [outer[0]], fill=CYAN, width=w, joint="curve")
    d.line(inner + [inner[0]], fill=CYAN, width=w, joint="curve")
    for i in (0, 1, 5):  # spokes from the inner to the outer hexagon, like the dashboard logo
        d.line([inner[i], outer[i]], fill=CYAN, width=w)
    return img.resize((size, size), Image.LANCZOS)


def web_icons(folder: Path) -> None:
    """The icons of the installable web app (checked in under web/)."""
    for n in (192, 512):
        draw(n).save(folder / f"icon-{n}.png", optimize=True)
    # maskable: Android cuts its own shape, so the mark sits on a full square inside the safe zone
    img = Image.new("RGBA", (512, 512), BG)
    mark = draw(360)
    img.alpha_composite(mark, (76, 76))
    img.convert("RGB").save(folder / "icon-maskable-512.png", optimize=True)


def main(out: Path) -> None:
    out.parent.mkdir(parents=True, exist_ok=True)
    sizes = [16, 24, 32, 48, 64, 128, 256]
    big = draw(256)
    big.save(out, sizes=[(n, n) for n in sizes])
    big.save(out.with_suffix(".png"))
    print(f"Icon: {out}")


if __name__ == "__main__":
    if sys.argv[1:2] == ["--web"]:
        web_icons(Path(__file__).resolve().parent.parent / "web")
        sys.exit()
    main(Path(sys.argv[1]) if len(sys.argv) > 1 else Path("build-assets/icon.ico"))
