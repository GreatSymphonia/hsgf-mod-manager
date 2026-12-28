#!/usr/bin/env python3
"""Draw the new Options rows into the menu's pictures, for the Windows port trial.

Usage: python tools/recomp/options_sheet.py ORIGINAL_MENU11.XB FILES_DIR [PREVIEW.png [CONTROLLER.png]]

Writes FILES_DIR/MENU/M_MENU1/MENU11.XB: the original with labels, value words and
pictures added in empty corners. options_menu.h has the same places.
CONTROLLER.png is a scan of the controller on page 12 of the manual, to use in place of a drawn one. It
is Sony's: keep it in work/. The original
archive is only read. The letters are cut from the menu's own (menu_letters.py). Needs
Pillow: nix shell --impure -f tools/costume/py.nix --command python3 ...
"""

import math
import os
import sys

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path[:0] = [HERE, os.path.join(HERE, "..", "costume"), os.path.join(HERE, "..", "xb-tools")]
import menu_letters  # noqa: E402
import xbwrite  # noqa: E402
import xe  # noqa: E402
from third_page import SIZE, cut, palette, paste  # noqa: E402

SHEET = "MENU/M_MENU1/MENU11.XB"
# Label: 200x40 cell, text centred 93 pixels in, capitals from y 8 to 24. The first four are where the
# game itself looks for row types 12 to 15.
LABELS = {"Picture": (328, 384), "Widescreen": (328, 416), "HUD Position": (328, 448), "Reverb": (328, 480), "Music": (128, 328), "Controller": (100, 376)}
LABEL_MIDDLE, LABEL_TOP = 93, 8
# Value words: 64x40 cells, blue for the first choice and red for the second, like OFF and ON
# in the menu. The lever covers the left end for the first and the right end for the second.
WORD_WIDTH = 47
BLUE, RED = (0, 40, 150), (160, 24, 8)
WORDS = {"SD": ((256, 0), BLUE), "HD": ((256, 40), RED), "IN": ((256, 80), BLUE), "OUT": ((256, 120), RED),
         "HSG3": ((256, 160), BLUE), "FORE": ((256, 200), RED)}
# Pictures: 128x128 cells of the other sheet
PICTURES = {"picture": (0, 384), "widescreen": (128, 384), "hud": (256, 384), "controller": (384, 384)}
MUSIC = (112, 168)  # 96x96, on the sheet of the labels: that of the pictures is full


def label(alphabet, text):
    from PIL import Image

    mask = menu_letters.write(alphabet, text)
    out, alpha = Image.new("RGBA", (184, 32), (255, 255, 255, 0)), Image.new("L", (184, 32))
    alpha.paste(mask, (LABEL_MIDDLE - mask.width // 2, LABEL_TOP))
    out.putalpha(alpha)
    return out


def word(mask, colour, top):
    from PIL import Image

    if mask.width > WORD_WIDTH:
        mask = mask.resize((WORD_WIDTH, mask.height), Image.LANCZOS)
    out, alpha = Image.new("RGBA", (64, 40), colour + (0,)), Image.new("L", (64, 40))
    alpha.paste(mask, ((37 if colour == BLUE else 27) - mask.width // 2, top))
    out.putalpha(alpha)
    return out


def make_room(data, images, wanted=48):
    """Give the picture `wanted` colours for new images, by joining the ones in use that are most alike."""
    from PIL import Image

    pixels, colours = data[64:64 + SIZE * SIZE], palette(data)
    used = [0] * 256
    for value in pixels:
        used[value] += 1
    alive, moved = {i for i in range(256) if used[i]}, {}

    def apart(a, b):
        (r, g, b0, a0), (r1, g1, b1, a1) = colours[a], colours[b]
        return (min(a0, a1) / 255) ** 2 * ((r - r1) ** 2 + (g - g1) ** 2 + (b0 - b1) ** 2) + (a0 - a1) ** 2

    pairs = sorted(((apart(a, b) * min(used[a], used[b]) ** 0.5, a, b) for a in alive for b in alive if a < b))
    for _, a, b in pairs:
        if 256 - len(alive) >= wanted:
            break
        if a in alive and b in alive:
            keep, drop = (a, b) if used[a] >= used[b] else (b, a)
            alive.remove(drop)
            moved[drop] = keep
            used[keep] += used[drop]
    for drop in moved:
        while moved[drop] in moved:
            moved[drop] = moved[moved[drop]]
    table = bytes(moved.get(i, i) for i in range(256))
    data[64:64 + SIZE * SIZE] = pixels.translate(table)
    solid = b"".join(bytes(p[:3]) for image in images for p in image.get_flattened_data() if p[3] > 200)
    few = Image.frombytes("RGB", (len(solid) // 3, 1), solid).quantize(wanted, Image.MEDIANCUT).getpalette()
    free = [i for i in range(256) if i not in alive]
    plain = data[16 + 18] & 0x80
    for n, i in enumerate(free[:len(few) // 3]):
        at = i if plain else (i & ~0x18) | (i & 8) << 1 | (i & 16) >> 1
        data[len(data) - 1024 + 4 * at:len(data) - 1024 + 4 * at + 4] = bytes(few[3 * n:3 * n + 3]) + bytes([255])


# --- Pictures, drawn four times too large --------------------------------------------------------------

BIG = 4 * 128


def scene(size):
    """A fairway with a flag, for the screens."""
    from PIL import Image, ImageDraw

    w, h = size
    out = Image.new("RGB", size)
    pen = ImageDraw.Draw(out)
    for y in range(h):
        t = y / h
        pen.line((0, y, w, y), (int(60 + 130 * t), int(140 + 90 * t), 240))
    for x, y, r in ((0.2, 0.2, 0.09), (0.28, 0.17, 0.11), (0.37, 0.21, 0.08), (0.78, 0.28, 0.07), (0.85, 0.26, 0.09)):
        pen.ellipse(((x - r * h / w) * w, (y - r * 0.6) * h, (x + r * h / w) * w, (y + r * 0.6) * h), (250, 252, 255))
    pen.polygon([(0.05 * w, 0.62 * h), (0.32 * w, 0.3 * h), (0.6 * w, 0.62 * h)], (90, 120, 170))
    pen.polygon([(0.24 * w, 0.4 * h), (0.32 * w, 0.3 * h), (0.4 * w, 0.4 * h), (0.34 * w, 0.38 * h), (0.3 * w, 0.42 * h)], (250, 250, 255))
    pen.ellipse((-0.4 * w, 0.52 * h, 0.8 * w, 1.6 * h), (50, 140, 50))
    pen.ellipse((0.2 * w, 0.58 * h, 1.5 * w, 1.7 * h), (80, 180, 60))
    pen.ellipse((0.5 * w, 0.68 * h, 0.92 * w, 0.84 * h), (130, 220, 90))
    pen.line((0.7 * w, 0.32 * h, 0.7 * w, 0.76 * h), (240, 240, 240), max(3, w // 60))
    pen.polygon([(0.7 * w, 0.32 * h), (0.86 * w, 0.4 * h), (0.7 * w, 0.48 * h)], (230, 40, 30))
    return out


def screen(out, box):
    """A television with the scene on it."""
    from PIL import Image, ImageDraw

    x0, y0, x1, y1 = box
    pen, middle = ImageDraw.Draw(out), (x0 + x1) // 2
    pen.polygon([(middle - 30, y1 - 5), (middle + 30, y1 - 5), (middle + 44, y1 + 34), (middle - 44, y1 + 34)], (60, 64, 76, 255))
    pen.rounded_rectangle((middle - 90, y1 + 28, middle + 90, y1 + 48), 10, (90, 96, 112, 255), (24, 24, 30, 255), 5)
    pen.rounded_rectangle(box, 26, (70, 76, 92, 255), (24, 24, 30, 255), 7)
    pen.rounded_rectangle((x0 + 9, y0 + 9, x1 - 9, y0 + 24), 8, (130, 138, 158, 255))
    inner = (x0 + 24, y0 + 28, x1 - 24, y1 - 28)
    size = (inner[2] - inner[0], inner[3] - inner[1])
    out.paste(scene(size), inner[:2])
    shine = Image.new("L", size)
    ImageDraw.Draw(shine).polygon([(0, 0), (size[0] * 0.4, 0), (size[0] * 0.15, size[1]), (0, size[1])], 45)
    out.paste(Image.new("RGB", size, (255, 255, 255)), inner[:2], shine)
    return inner


def arrow(pen, start, end, width, colour=(255, 84, 72, 255)):
    """An outlined arrow, like the one on the Gimme Putt picture."""
    (ax, ay), (bx, by) = start, end
    long = math.hypot(bx - ax, by - ay)
    ux, uy = (bx - ax) / long, (by - ay) / long
    head = width * 1.6

    def shape(grow):
        w, h = width / 2 + grow, width * 1.25 + grow * 1.6
        ex, ey, sx, sy = bx + ux * grow * 1.6, by + uy * grow * 1.6, ax - ux * grow, ay - uy * grow
        nx, ny = bx - ux * (head + grow), by - uy * (head + grow)
        return [(sx - uy * w, sy + ux * w), (nx - uy * w, ny + ux * w), (nx - uy * h, ny + ux * h), (ex, ey),
                (nx + uy * h, ny - ux * h), (nx + uy * w, ny - ux * w), (sx + uy * w, sy - ux * w)]
    pen.polygon(shape(9), (24, 16, 20, 255))
    pen.polygon(shape(0), colour)


def star(pen, x, y, r):
    points = []
    for i in range(8):
        size, angle = (r if i % 2 == 0 else r * 0.28), math.pi * i / 4
        points.append((x + size * math.sin(angle), y - size * math.cos(angle)))
    pen.polygon(points, (255, 240, 90, 255), (120, 80, 0, 255), 4)


def draw_picture():
    from PIL import Image, ImageDraw

    out = Image.new("RGBA", (BIG, BIG), (24, 24, 30, 0))
    screen(out, (70, 90, 442, 390))
    pen = ImageDraw.Draw(out)
    star(pen, 420, 105, 78)
    star(pen, 92, 372, 52)
    star(pen, 340, 62, 34)
    return out


def draw_widescreen():
    from PIL import Image, ImageDraw

    out = Image.new("RGBA", (BIG, BIG), (24, 24, 30, 0))
    screen(out, (14, 120, 498, 388))
    pen = ImageDraw.Draw(out)
    arrow(pen, (225, 254), (52, 254), 44)
    arrow(pen, (287, 254), (460, 254), 44)
    return out


def draw_hud():
    from PIL import Image, ImageDraw

    out = Image.new("RGBA", (BIG, BIG), (24, 24, 30, 0))
    x0, y0, x1, y1 = screen(out, (14, 120, 498, 388))
    pen = ImageDraw.Draw(out)
    black = (24, 24, 30, 255)
    pen.rectangle((x0 + 14, y0 + 14, x0 + 70, y0 + 54), (225, 30, 30, 255), black, 5)
    pen.ellipse((x0 + 14, y1 - 74, x0 + 74, y1 - 14), (255, 160, 190, 255), black, 5)
    pen.ellipse((x1 - 74, y1 - 74, x1 - 14, y1 - 14), (240, 240, 245, 255), black, 5)
    pen.polygon([(x1 - 76, y0 + 34), (x1 - 40, y0 + 10), (x1 - 40, y0 + 24), (x1 - 12, y0 + 24), (x1 - 12, y0 + 46), (x1 - 40, y0 + 46),
                 (x1 - 40, y0 + 60)], (40, 190, 240, 255), black)
    pen.rounded_rectangle((x0 + 110, y1 - 40, x1 - 110, y1 - 14), 6, (90, 90, 10, 255), black, 5)
    pen.rectangle((x1 - 160, y1 - 38, x1 - 148, y1 - 16), (255, 255, 255, 255))
    arrow(pen, (205, 236), (112, 236), 28, (255, 214, 60, 255))
    arrow(pen, (307, 236), (400, 236), 28, (255, 214, 60, 255))
    return out


def draw_controller():
    from PIL import Image, ImageDraw

    out = Image.new("RGBA", (BIG, BIG), (24, 24, 30, 0))
    pen = ImageDraw.Draw(out)

    def body(grow, colour):
        pen.rounded_rectangle((84 - grow, 132 - grow, 428 + grow, 300 + grow), 74 + grow, colour)
        for side in (-1, 1):
            for i in range(24):  # the grips
                t = i / 23
                x, y, r = 256 + side * (128 + 54 * t), 222 + 160 * t, 66 - 20 * t
                pen.ellipse((x - r - grow, y - r - grow, x + r + grow, y + r + grow), colour)
    for side in (-1, 1):  # shoulder buttons
        pen.rounded_rectangle((256 + side * 126 - 56, 98, 256 + side * 126 + 56, 170), 24, (50, 54, 66, 255), (24, 24, 30, 255), 8)
    body(9, (24, 24, 30, 255))
    body(0, (84, 90, 110, 255))
    pen.rounded_rectangle((110, 142, 402, 168), 13, (128, 136, 160, 255))
    pen.rounded_rectangle((136, 198, 160, 278), 6, (24, 24, 30, 255))
    pen.rounded_rectangle((108, 226, 188, 250), 6, (24, 24, 30, 255))
    for x, y, colour in ((364, 198, (80, 220, 170, 255)), (402, 236, (240, 80, 80, 255)), (364, 274, (110, 160, 250, 255)),
                         (326, 236, (240, 130, 200, 255))):
        pen.ellipse((x - 21, y - 21, x + 21, y + 21), colour, (24, 24, 30, 255), 5)
    for x in (204, 308):
        pen.ellipse((x - 38, 278, x + 38, 354), (36, 38, 48, 255), (16, 16, 20, 255), 5)
        pen.ellipse((x - 24, 288, x + 24, 336), (110, 116, 136, 255))
    for x in (228, 266):
        pen.rounded_rectangle((x, 220, x + 22, 234), 6, (24, 24, 30, 255))
    return out


def draw_music():
    """A record in its sleeve, and notes."""
    from PIL import Image, ImageDraw

    out = Image.new("RGBA", (BIG, BIG), (24, 24, 30, 0))
    pen = ImageDraw.Draw(out)
    black = (24, 24, 30, 255)
    pen.ellipse((196, 118, 500, 422), black)
    for r, shade in ((142, 58), (128, 40), (112, 58), (96, 40), (80, 58)):
        pen.ellipse((348 - r, 270 - r, 348 + r, 270 + r), (shade, shade, shade + 8, 255))
    pen.polygon([(348, 270), (428, 150), (462, 184)], (120, 120, 136, 255))
    pen.ellipse((300, 222, 396, 318), (230, 40, 30, 255), black, 6)
    pen.ellipse((336, 258, 360, 282), (250, 250, 250, 255))
    pen.rounded_rectangle((16, 104, 330, 436), 14, black)
    out.paste(scene((294, 312)), (26, 114))
    # The outline of the whole note first, then its colour, so that no line crosses where a stem meets its dot.
    # Each stem ends in the middle of its dot, at the right edge.
    beam = [(122, 184), (274, 156), (274, 300), (252, 300), (252, 204), (144, 222), (144, 330), (122, 330)]
    dots = [(68, 304, 144, 356), (198, 274, 274, 326)]
    pen.line(beam + beam[:2], black, 16, "curve")
    for x0, y0, x1, y1 in dots:
        pen.ellipse((x0 - 8, y0 - 8, x1 + 8, y1 + 8), black)
    yellow = (255, 214, 60, 255)
    pen.polygon(beam, yellow)
    for dot in dots:
        pen.ellipse(dot, yellow)
    return out


def from_manual(path):
    """The controller from a scan of page 12 of the game's manual, cut from its yellow paper and lines."""
    from PIL import Image, ImageChops, ImageFilter

    scan = Image.open(path).convert("RGB")
    red, green, _ = scan.split()
    dark = ImageChops.darker(red, green).point(lambda v: 255 if v < 150 else 0)
    # the lines to the names are thin: rub them out, then keep what hangs together with the middle
    solid = dark.filter(ImageFilter.MinFilter(9)).filter(ImageFilter.MaxFilter(9))
    from PIL import ImageDraw

    outside = Image.new("L", (solid.width + 2, solid.height + 2))
    outside.paste(solid, (1, 1))
    ImageDraw.floodfill(outside, (0, 0), 128)  # paper; buttons inside stay
    shape = outside.point(lambda v: 0 if v == 128 else 255).crop((1, 1, solid.width + 1, solid.height + 1))
    seed = max(((x, y) for y in range(0, shape.height, 8) for x in range(0, shape.width, 8) if shape.getpixel((x, y))),
               key=lambda p: -abs(p[0] - shape.width / 2) - abs(p[1] - shape.height / 2))
    ImageDraw.floodfill(shape, seed, 200)
    shape = shape.point(lambda v: 255 if v == 200 else 0)
    box = shape.getbbox()
    soft = shape.filter(ImageFilter.MinFilter(3)).filter(ImageFilter.GaussianBlur(1.5))
    light = scan.point(lambda v: min(255, int(24 + v * 1.15)))  # black on a dark panel would vanish
    out = light.convert("RGBA")
    out.putalpha(soft)
    out = out.crop(box)
    scale = (BIG - 16) / max(out.size)
    out = out.resize((round(out.width * scale), round(out.height * scale)), Image.LANCZOS)
    whole = Image.new("RGBA", (BIG, BIG), (24, 24, 30, 0))
    whole.paste(out, ((BIG - out.width) // 2, (BIG - out.height) // 2))
    return whole


def small(image):
    from PIL import Image

    out = image.resize((128, 128), Image.LANCZOS)
    return out


def main():
    if len(sys.argv) not in (3, 4, 5):
        sys.exit(__doc__)
    from PIL import Image

    original, files = sys.argv[1:3]
    sheets = {}
    for name, data in xe.parse(original):
        for key in ("chipset", "view"):
            if name.endswith(f"optionmenu_{key}.tm2"):
                sheets[key] = (name, bytearray(data))
    chips, view = sheets["chipset"][1], sheets["view"][1]
    alphabet = menu_letters.letters(cut(chips, (0, 0), (SIZE, SIZE)))
    places = [(chips, place, label(alphabet, text)) for text, place in LABELS.items()]
    sheet = cut(chips, (0, 0), (SIZE, SIZE))
    for text, (place, colour) in WORDS.items():
        places.append((chips, place, word(menu_letters.switch_word(sheet, alphabet, text), colour, 12)))
    drawn = {name: globals()[f"draw_{name}"]() for name in PICTURES}
    if len(sys.argv) == 5:
        drawn["controller"] = from_manual(sys.argv[4])
    places.append((chips, MUSIC, draw_music().resize((96, 96), Image.LANCZOS)))
    places += [(view, PICTURES[name], small(image)) for name, image in drawn.items()]
    for data, place, image in places:
        if any(a for a in cut(data, place, image.size).getchannel("A").tobytes()):
            raise SystemExit(f"the place at {place} is not empty")
    make_room(chips, [image for data, place, image in places if data is chips and place == MUSIC], 40)
    make_room(view, [image for data, _, image in places if data is view])
    for data, place, image in places:
        paste(data, place, image)
    new = xbwrite.rewrite(original, {name: bytes(data) for name, data in sheets.values()}, keep_packed=True)
    target = os.path.join(files, *SHEET.split("/"))
    os.makedirs(os.path.dirname(target), exist_ok=True)
    with open(target, "wb") as f:
        f.write(new)
    print(f"{target}: {len(new)} bytes, {os.path.getsize(original)} on the disc")
    if len(sys.argv) >= 4:
        both = Image.new("RGB", (1024, 512), (90, 60, 110))
        for i, data in enumerate((chips, view)):
            sheet = cut(data, (0, 0), (512, 512))
            both.paste(sheet, (512 * i, 0), sheet.getchannel("A"))
        both.save(sys.argv[3])


if __name__ == "__main__":
    main()
