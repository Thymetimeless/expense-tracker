"""Draw the app icons (run once, the PNG files are committed): python -m scripts.make_icons"""

from __future__ import annotations

from pathlib import Path

from PIL import Image, ImageDraw

OUT = Path(__file__).resolve().parent.parent / "app" / "static" / "icons"
BLUE = (31, 111, 235)
WHITE = (255, 255, 255)


def draw(size: int, *, maskable: bool) -> Image.Image:
    """Three rising bars on a blue tile. Maskable icons keep the art inside the safe 60% circle."""
    scale = 4  # draw big, then shrink for smooth edges
    big = size * scale
    image = Image.new("RGBA", (big, big), (0, 0, 0, 0))
    pen = ImageDraw.Draw(image)
    if maskable:
        pen.rectangle((0, 0, big, big), fill=BLUE)  # the platform applies its own mask
        art = 0.5
    else:
        pen.rounded_rectangle((0, 0, big - 1, big - 1), radius=int(big * 0.22), fill=BLUE)
        art = 0.62
    span = big * art
    left = (big - span) / 2
    base = big * 0.5 + span / 2
    width = span / 4.2
    gap = (span - 3 * width) / 2
    for index, height in enumerate((0.45, 0.72, 1.0)):
        x0 = left + index * (width + gap)
        pen.rounded_rectangle((x0, base - span * height, x0 + width, base), radius=int(width * 0.22), fill=WHITE)
    return image.resize((size, size), Image.LANCZOS)


def main() -> None:
    OUT.mkdir(parents=True, exist_ok=True)
    draw(192, maskable=False).save(OUT / "icon-192.png", optimize=True)
    draw(512, maskable=False).save(OUT / "icon-512.png", optimize=True)
    draw(512, maskable=True).save(OUT / "icon-maskable-512.png", optimize=True)
    apple = draw(180, maskable=True).convert("RGB")  # iOS rounds the corners itself and dislikes transparency
    apple.save(OUT / "apple-touch-icon.png", optimize=True)


if __name__ == "__main__":
    main()
