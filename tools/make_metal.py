"""Draws the brushed metal grain of the keys (a small seamless tile of fine horizontal streaks) and puts it into
web/index.html as a data URI (--brush). Same picture on every run. Usage: python tools/make_metal.py [index.html]"""
import base64
import io
import random
import re
import sys
from pathlib import Path

from PIL import Image

N = 128


def grain() -> Image.Image:
    rnd = random.Random(7)
    img = Image.new("LA", (N, N))
    px = img.load()
    for y in range(N):
        line = rnd.gauss(0, 7)  # each line has its own tone, and streaks that fade in and out along it
        row = [line] * N
        for _ in range(5):
            start, length, tone = rnd.randrange(N), rnd.randrange(18, 90), rnd.gauss(0, 10)
            for i in range(length):
                row[(start + i) % N] += tone * min(1, i / 8, (length - i) / 8)
        for x, v in enumerate(row):
            px[x, y] = (255 if v > 0 else 0, min(34, int(abs(v))))
    return img


def main() -> None:
    page = Path(sys.argv[1] if len(sys.argv) > 1 else Path(__file__).resolve().parent.parent / "web" / "index.html")
    buf = io.BytesIO()
    grain().convert("RGBA").save(buf, "WEBP", quality=30, alpha_quality=80, method=6)
    html = page.read_bytes().decode("utf-8")
    html, n = re.subn(r"--brush: url\([^)]*\)", lambda _: f"--brush: url(data:image/webp;base64,{base64.b64encode(buf.getvalue()).decode()})", html)
    if n != 1:
        sys.exit("--brush not found in the page")
    page.write_bytes(html.encode("utf-8"))
    print(f"{len(buf.getvalue())} bytes")


if __name__ == "__main__":
    main()
