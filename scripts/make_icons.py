"""Build every app icon file from packaging/icons/talent-search.svg.

Writes talent-search.ico (Windows), talent-search.icns and talent-search-mac-1024.png (macOS, on Apple's
824-in-1024 grid with a soft shadow) and 256/512 px PNGs (Linux, the README, the web page) next to the SVG.
The outputs are committed, so builds never run this. Run it again only after changing the SVG:

    python -m venv /tmp/iconenv && /tmp/iconenv/bin/pip install cairosvg pillow
    /tmp/iconenv/bin/python scripts/make_icons.py .
"""
import io, sys
from pathlib import Path
import cairosvg
from PIL import Image, ImageFilter

repo = Path(sys.argv[1])
src = repo / "packaging/icons/talent-search.svg"

def render(size):
    return Image.open(io.BytesIO(cairosvg.svg2png(url=str(src), output_width=size, output_height=size))).convert("RGBA")

out = repo / "packaging/icons"
# Windows: full-bleed, every size Explorer and the taskbar ask for.
render(256).save(out / "talent-search.ico", sizes=[(s, s) for s in (16, 20, 24, 32, 40, 48, 64, 128, 256)])
# PNGs for Linux, the README and the web page.
for s in (512, 256):
    render(s).save(out / f"talent-search-{s}.png", optimize=True)
# macOS: Apple's grid puts the rounded square at 824 of 1024 with a soft shadow below it.
canvas = Image.new("RGBA", (1024, 1024), (0, 0, 0, 0))
body = render(824)
shadow = Image.new("RGBA", (1024, 1024), (0, 0, 0, 0))
mask = body.split()[3].point(lambda a: int(a * 0.32))
shadow.paste(Image.new("RGBA", body.size, (20, 14, 8, 255)), (100, 112), mask)
shadow = shadow.filter(ImageFilter.GaussianBlur(14))
canvas.alpha_composite(shadow)
canvas.alpha_composite(body, (100, 100))
canvas.save(out / "talent-search.icns", sizes=[(16, 16), (32, 32), (64, 64), (128, 128), (256, 256), (512, 512), (1024, 1024)])
canvas.save(out / "talent-search-mac-1024.png", optimize=True)
