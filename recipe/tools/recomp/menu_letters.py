"""A typeface cut from the labels of the game's Options menu.

letters(chips) returns {character: alpha image, 16 pixels of capitals on row 0 to 15 and 3 rows below}. The labels
hold 31 different characters; b is their d turned round, and R, U, N, E and O are drawn with the same stroke.
write() sets a text in it. Used by options_sheet.py.
"""

TEXTS = ["BGM", "Gimme Putt", "Gallery", "Menu Character", "Wallpaper", "Loading Message", "HSG CD/Music", "HSG CD/Voice",
         "Movie Theater", "Password", "Load", "Save"]
FONT = "/mnt/c/Windows/Fonts/ARLRDBD.TTF"  # only for how wide letters are, to find where to cut
LEFT, TOP, HEIGHT = 330, 8, 19  # row n's letters start at y 32n + 8
STEM = 4.6
SCALE = 8


def cut_word(alpha, word, font):
    """Cut a word where the columns between letters are emptiest, near where they should be."""
    left, _, right, _ = alpha.getbbox()
    columns = [sum(alpha.crop((x, 0, x + 1, alpha.height)).tobytes()) / 255 for x in range(left, right)]
    total, at, expected = font.getlength(word), 0.0, []
    for letter in word[:-1]:
        at += font.getlength(letter)
        expected.append(at / total * len(columns))
    # best[x]: cheapest way to have made the cuts so far with the last one before column x
    best, back = {0: 0.0}, []
    for want in expected:
        now, source = {}, {}
        for x in range(max(1, round(want) - 5), min(len(columns), round(want) + 6)):
            before = min((p for p in best if p < x - 2), key=best.get, default=None)
            if before is not None:
                now[x] = best[before] + columns[x] + 0.12 * abs(x - want)
                source[x] = before
        best = now
        back.append(source)
    cuts = [min(best, key=best.get)] if back else []
    for source in reversed(back[1:]):
        cuts.append(source[cuts[-1]])
    edges = [0] + sorted(cuts) + [len(columns)]
    for letter, a, b in zip(word, edges, edges[1:]):
        piece = alpha.crop((left + a, 0, left + b, alpha.height))
        box = piece.point(lambda v: v if v > 40 else 0).getbbox()
        yield letter, piece.crop((box[0], 0, box[2], alpha.height))


def drawn():
    from PIL import Image, ImageDraw

    s, w, h = SCALE, STEM, 16.0

    def new(width):
        image = Image.new("L", (round(width * s), HEIGHT * s))
        pen = ImageDraw.Draw(image)

        def bar(x0, y0, x1, y1, r=1.0):
            pen.rounded_rectangle((x0 * s, y0 * s, x1 * s - 1, y1 * s - 1), r * s, 255)
        return image, pen, bar

    def done(image):
        # the sheet's capitals are 14.5 pixels high and start one below the top
        small = image.resize((round(image.width / s * 0.91), round(HEIGHT * 0.91)), Image.LANCZOS)
        whole = Image.new("L", (small.width, HEIGHT))
        whole.paste(small, (0, 1))
        return whole

    out = {}
    image, pen, bar = new(13)
    bar(0, 0, w, h), bar(0, 0, 12.6, 4.1), bar(0, 6.1, 11.8, 9.8), bar(0, 11.9, 13, h)
    out["E"] = done(image)
    image, pen, bar = new(15)
    bar(0, 0, w, h), bar(15 - w, 0, 15, h)
    pen.polygon([(0.6 * s, 0.4 * s), (5.4 * s, 0.2 * s), (14.4 * s, 15.6 * s), (9.6 * s, 15.8 * s)], 255)
    out["N"] = done(image)
    image, pen, bar = new(15)
    bar(0, 0, w, 11, 1.2), bar(15 - w, 0, 15, 11, 1.2)
    pen.ellipse((0, 3.5 * s, 15 * s - 1, h * s - 1), 255)
    pen.rectangle((w * s, 0, (15 - w) * s, 9.2 * s), 0)
    pen.pieslice((w * s, 5.4 * s, (15 - w) * s, 12.1 * s), 0, 180, 0)
    pen.rectangle((0, 3 * s, w * s - 1, 9.5 * s), 255), pen.rectangle(((15 - w) * s + 1, 3 * s, 15 * s, 9.5 * s), 255)
    out["U"] = done(image)
    image, pen, bar = new(16)
    pen.ellipse((0, -0.3 * s, 16 * s - 1, 16.3 * s), 255)
    pen.ellipse((w * s, 3.8 * s, (16 - w) * s, 12.2 * s), 0)
    out["O"] = done(image)
    image, pen, bar = new(14.5)
    bar(0, 0, 13.3, 10.2, 4.6), bar(0, 0, 6, 10), bar(0, 0, w, h)
    pen.rounded_rectangle((w * s, 3.8 * s, 9 * s, 6.5 * s), 1.2 * s, 0)
    pen.polygon([(5.2 * s, 9 * s), (10.4 * s, 9 * s), (14.4 * s, 15.2 * s), (13.6 * s, 16 * s), (9.6 * s, 16 * s), (8.8 * s, 15.4 * s)], 255)
    out["R"] = done(image)
    return out


def letters(sheet):
    """`sheet`: the chipset picture as RGBA."""
    from PIL import ImageFont, ImageOps

    font = ImageFont.truetype(FONT, 100)
    alpha = sheet.getchannel("A")
    out = drawn()
    for row, text in enumerate(TEXTS):
        strip = alpha.crop((LEFT, 32 * row + TOP, 512, 32 * row + TOP + HEIGHT))
        # words, by the widest gaps
        filled = [x for x in range(strip.width) if strip.crop((x, 0, x + 1, HEIGHT)).getextrema()[1] > 60]
        gaps = sorted(((b - a, a, b) for a, b in zip(filled, filled[1:]) if b - a > 1), reverse=True)[:text.count(" ")]
        edges = [filled[0]] + [x for _, a, b in sorted(gaps, key=lambda g: g[1]) for x in (a + 1, b)] + [filled[-1] + 1]
        for word, x0, x1 in zip(text.split(" "), edges[::2], edges[1::2]):
            for letter, image in cut_word(strip.crop((x0, 0, x1, HEIGHT)), word, font):
                out.setdefault(letter, image)
    out["b"] = ImageOps.mirror(out["d"])
    return out


def switch_word(sheet, alphabet, text):
    """IN, OUT, SD, HD, FORE or HSG3 in the letters of the sheet's ON and OFF, which are larger: 18 rows."""
    from PIL import Image, ImageDraw

    s, rows, stem = SCALE, 18, 5
    strip = sheet.getchannel("A").crop((12, 284, 60, 284 + rows))
    left, _, right, _ = strip.getbbox()
    middle = min(range(left + 11, left + 19), key=lambda x: sum(strip.crop((x, 0, x + 1, rows)).tobytes()))
    parts = {"O": strip.crop((left, 0, middle, rows)), "N": strip.crop((middle, 0, right, rows))}

    def new(width):
        image = Image.new("L", (width * s, rows * s))
        return image, ImageDraw.Draw(image)

    image, pen = new(stem)
    pen.rectangle((0, 4, stem * s, 17.4 * s), 255)
    parts["I"] = image
    image, pen = new(14)
    pen.rectangle((0, 4, 14 * s, 4.4 * s), 255)
    pen.rectangle((4.5 * s, 4, 9.5 * s - 1, 17.4 * s), 255)
    parts["T"] = image
    image, pen = new(14)
    pen.ellipse((0, 4.6 * s, 14 * s - 1, 17.8 * s), 255)
    pen.rectangle((0, 4, 14 * s, 11 * s), 255)
    pen.ellipse((stem * s, 6.4 * s, 9 * s, 13.6 * s), 0)
    pen.rectangle((stem * s, 0, 9 * s, 10.5 * s), 0)
    parts["U"] = image
    digits = sheet.getchannel("A")  # the row at the bottom, 16 pixels each
    three = digits.crop((48, 484, 64, 504))
    # Ignore the digit's faint padding and match the switch's capital G.
    three = three.crop(three.point(lambda a: 255 if a >= 64 else 0).getbbox())
    parts["3"] = three.resize((round(alphabet["G"].width * rows / 15), rows), Image.LANCZOS)
    off = sheet.getchannel("A").crop((76, 284, 140, 284 + rows))
    off = off.crop((off.getbbox()[0], 0, off.getbbox()[2], rows))
    cut = min(range(off.width - 16, off.width - 9), key=lambda x: sum(off.crop((x, 0, x + 1, rows)).tobytes()))
    parts["F"] = off.crop((cut, 0, off.width, rows))
    for letter in set(text) - set(parts):  # the labels' letters, 15 rows from the second, made as large
        small = alphabet[letter].crop((0, 1, alphabet[letter].width, 16))
        parts[letter] = small.resize((round(small.width * rows / 15), rows), Image.LANCZOS)
    parts = [p if p.height == rows else p.resize((p.width // s, rows), Image.LANCZOS) for p in map(parts.get, text)]
    out, x = Image.new("L", (sum(p.width + 1 for p in parts) - 1, rows)), 0
    for part in parts:
        out.paste(part, (x, 0))
        x += part.width + 1
    return out


def write(alphabet, text, gap=2, space=8):
    """The text as one alpha image."""
    from PIL import Image, ImageChops

    width = sum(space if c == " " else alphabet[c].width + gap for c in text)
    out, x = Image.new("L", (width, HEIGHT)), 0
    for c in text:
        if c == " ":
            x += space
            continue
        layer = Image.new("L", out.size)
        layer.paste(alphabet[c], (x, 0))
        out = ImageChops.lighter(out, layer)
        x += alphabet[c].width + gap
    return out.crop((0, 0, out.getbbox()[2], HEIGHT))
