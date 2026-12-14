"""Draw the app icon: assets/icon.ico (exe, installer) and
app/static/icon.png (window and page icon).

    .venv\\Scripts\\python.exe assets\\make_icon.py
"""

from pathlib import Path

from PIL import Image, ImageDraw

HERE = Path(__file__).resolve().parent
SIZE = 1024                     # drawn large, scaled down for each size
BLUE = (47, 111, 223)
DARK_BLUE = (31, 78, 170)
WHITE = (255, 255, 255)


def draw():
    s = SIZE / 256

    # rounded tile, blue fading slightly darker towards the bottom
    gradient = Image.new("RGBA", (SIZE, SIZE))
    g = ImageDraw.Draw(gradient)
    for y in range(SIZE):
        t = y / (SIZE - 1)
        g.line([(0, y), (SIZE, y)], fill=tuple(
            round(a + (b - a) * t) for a, b in zip(BLUE, DARK_BLUE)) + (255,))
    mask = Image.new("L", (SIZE, SIZE), 0)
    ImageDraw.Draw(mask).rounded_rectangle(
        (8 * s, 8 * s, 248 * s, 248 * s), 56 * s, fill=255)
    image = Image.new("RGBA", (SIZE, SIZE), (0, 0, 0, 0))
    image.paste(gradient, (0, 0), mask)
    d = ImageDraw.Draw(image)

    # down arrow
    d.rounded_rectangle((112 * s, 52 * s, 144 * s, 150 * s), 12 * s, fill=WHITE)
    d.polygon([(74 * s, 120 * s), (182 * s, 120 * s), (128 * s, 176 * s)],
              fill=WHITE)
    # tray
    d.rounded_rectangle((60 * s, 186 * s, 196 * s, 210 * s), 12 * s, fill=WHITE)
    return image


def android_foreground():
    """The arrow and tray alone, inside the adaptive icon's safe zone."""
    image = Image.new("RGBA", (SIZE, SIZE), (0, 0, 0, 0))
    d = ImageDraw.Draw(image)
    s = SIZE / 256 * 0.62
    o = SIZE * (1 - 0.62) / 2
    def box(x0, y0, x1, y1):
        return (o + x0 * s, o + y0 * s, o + x1 * s, o + y1 * s)
    d.rounded_rectangle(box(112, 52, 144, 150), 12 * s, fill=WHITE)
    d.polygon([(o + x * s, o + y * s) for x, y in
               ((74, 120), (182, 120), (128, 176))], fill=WHITE)
    d.rounded_rectangle(box(60, 186, 196, 210), 12 * s, fill=WHITE)
    target = (HERE.parent / "android" / "app" / "src" / "main" / "res"
              / "mipmap-xxxhdpi" / "ic_launcher_foreground.png")
    image.resize((432, 432), Image.LANCZOS).save(target)


def main():
    android_foreground()
    image = draw()
    image.save(HERE / "icon.ico",
               sizes=[(16, 16), (24, 24), (32, 32), (48, 48), (64, 64),
                      (128, 128), (256, 256)])
    image.resize((256, 256), Image.LANCZOS).save(
        HERE.parent / "app" / "static" / "icon.png")
    image.resize((512, 512), Image.LANCZOS).save(HERE / "icon-preview.png")


if __name__ == "__main__":
    main()
