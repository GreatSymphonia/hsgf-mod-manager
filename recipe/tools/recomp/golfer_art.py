"""Compose local name plates and round portraits from the player's own files.

Run after grid_models.py with DISC_DIR and FILES_DIR. Regenerates MENU06.XB.
"""
from pathlib import Path
import sys

import numpy as np
from scipy.ndimage import distance_transform_edt
from PIL import Image, ImageDraw, ImageOps

import third_page as tp
import jak2_outfit as jak
import xbwrite
import xe

CAST = ("Phoebe Mike Emma Sam Misaki Brad Chaos Regis Maya Falcon Renee Z "
        "Mel Allan Tiffany Kamala Toni T-Bone Lin Louise Zeus Hubert Ratchet Jak").split()


def runs(mask):
    boundaries = np.where(np.diff(np.r_[0, mask.any(0), 0]))[0].tolist()
    return list(zip(boundaries[::2], boundaries[1::2]))


def alphabet(words, hud=False):
    glyphs = {}
    for text, image in words:
        alpha = np.asarray(image)
        for threshold in ([200, 175, 150] if hud else [128, 170, 204, 230, 250]):
            spans = runs(alpha >= threshold)
            if len(spans) != len(text):
                continue
            for char, (a, b) in zip(text, spans):
                glyphs.setdefault(char, image.crop((int(a), 0, int(b), image.height)))
            break
    return glyphs


def missing(font, names):
    # Match the case height of existing letters rather than scaling a whole name.
    lower = font["o"].point(lambda a: 255 if a > 100 else 0).getbbox()
    y, bottom = lower[1], lower[3]
    def scale(source, width, height, top):
        piece = font[source]
        result = Image.new("L", piece.size if width == piece.width else (width, piece.height))
        result.paste(piece.crop(piece.getbbox()).resize((width, height), Image.Resampling.LANCZOS), (0, top))
        return result
    if "G" not in font:
        g = font["C"].copy()
        x, h = g.width, g.getbbox()[3]
        pen = ImageDraw.Draw(g)
        pen.rectangle((x//2, h-7, x-1, h-5), 255)
        pen.rectangle((x-4, h-6, x-1, h-2), 255)
        font["G"] = g
    font["w"] = ImageOps.flip(font["m"].crop((0, y, font["m"].width, bottom)))
    w = Image.new("L", font["m"].size)
    w.paste(font["w"], (0, y))
    font["w"] = w
    font["z"] = scale("Z", font["s"].width, bottom-y, y)
    if "p" not in font:
        p = Image.new("L", font["P"].size)
        p.paste(ImageOps.flip(font["b"].crop(font["b"].getbbox())), (0, y))
        font["p"] = p
    absent = set("".join(names)) - font.keys()
    if absent:
        raise ValueError(sorted(absent))


def label(font, text, width, gap=1):
    pieces = [font[c] for c in text]
    size = sum(p.width for p in pieces) + gap * (len(pieces)-1)
    result = Image.new("L", (size, pieces[0].height))
    x = 0
    for piece in pieces:
        result.paste(piece, (x, 0))
        x += piece.width + gap
    if size > width:
        result = result.resize((width, result.height), Image.Resampling.LANCZOS)
    return result


def nameplate(font, text, confirm=False):
    mask = label(font, text, 80 if confirm else 76)
    canvas = Image.new("RGBA", (88 if confirm else 80, 32))
    x = (88-mask.width)//2 if confirm else 3
    ink = (255, 255, 255, 255) if confirm else (125, 107, 94, 255)
    canvas.paste(ink, (x, 0, x+mask.width, 32), mask)
    return canvas


def hud_mask(data):
    packed = np.frombuffer(data[64:-64], np.uint8)
    index = np.stack((packed % 16, packed // 16), 1).reshape(32, 112)
    return Image.fromarray(np.frombuffer(data[-64:], np.uint8).reshape(16, 4)[index, 0])


def hud_name(font, text, data):
    letters = label(font, text, 104, gap=4)
    base = Image.new("L", (112, 32))
    base.paste(letters, ((112-letters.width)//2, 0))
    fill = np.clip((np.asarray(base, float)-31)/189, 0, 1)
    alpha = np.clip(3.5 - distance_transform_edt(fill < .35), 0, 1) * 255
    palette = np.frombuffer(data[-64:], np.uint8).reshape(16, 4).astype(float)
    dist = (31 + 189*fill[:, :, None] - palette[:, 0])**2 + (alpha[:, :, None] - palette[:, 3])**2
    pixels = dist.argmin(2).astype("uint8")
    pixels[alpha == 0] = palette[:, 3].argmin()
    return data[:64] + (pixels[:, ::2] | (pixels[:, 1::2] << 4)).tobytes() + data[-64:]


def circle(path):
    with Image.open(path) as img:
        pixels = np.array(img.convert("RGBA").resize((64, 64), Image.Resampling.LANCZOS))
    y, x = np.mgrid[:64, :64] - 31.5
    pixels[:, :, 3] = pixels[:, :, 3] * np.clip(jak.RADIUS+.5-np.hypot(x, y), 0, 1)
    pixels[pixels[:, :, 3] == 0] = 0
    return Image.fromarray(pixels)


def entry(path, suffix):
    return next((n, bytes(d)) for n, d in xe.parse(str(path)) if n.endswith(suffix))


def alphabets(disc, names):
    select = tp.picture(str(disc / tp.SHEET), 1)[1]
    _, confirm = entry(disc / tp.CONFIRM, "skakuninchip03.tm2")
    words = [[], [], []]
    for g, text in enumerate(CAST):
        a = tp.cut(select, (320 + 96*(g//12), 48+32*(g%12)), tp.NAME)
        b = tp.cut(confirm, (328 + 96*(g//16), 32*(g%16)), (88, 32))
        _, hud = entry(disc / f"INP/SMPLY{g:02}.XB", f"guts_pc{g:02}.tm2")
        for bank, mask in zip(words, [a.getchannel("A"), b.getchannel("A"), hud_mask(hud)]):
            bank.append((text, mask))
    fonts = []
    for i, bank in enumerate(words):
        font = alphabet(bank, i == 2)
        if i == 1:
            # Hubert's H touches the next character at the antialiased edge.
            hub = bank[21][1]
            x = hub.getbbox()[0]
            font["H"] = hub.crop((x, 0, x+14, 32))
            greg = tp.cut(confirm, (424, 352), (88, 32)).getchannel("A")
            a, b = runs(np.asarray(greg) >= 240)[0]
            font["G"] = greg.crop((int(a), 0, int(b), 32))
        missing(font, names)
        fonts.append(font)
    return fonts

def build(disc, out):
    players = {g: (out / "PAGE3" / str(g) / "name.txt").read_text().strip()
               for g in range(12, 24) if g != 21}
    select, confirm, hud = alphabets(disc, players.values())
    original = disc / tp.CONFIRM
    sheet, data = entry(original, "skakuninchip03.tm2")
    for g, name in players.items():
        home = out / "PAGE3" / str(g)
        nameplate(select, name).save(home / "name.png")
        image = bytearray(data)
        tp.paste(image, (328 + 96*(g//16), 32*(g%16)), nameplate(confirm, name, True))
        dst = home / tp.CONFIRM
        dst.parent.mkdir(parents=True, exist_ok=True)
        if not dst.exists() or entry(dst, "skakuninchip03.tm2")[1] != image:
            dst.write_bytes(xbwrite.rewrite(str(original), {sheet: bytes(image)}, keep_packed=True))
        variants = {1: "guard-1", 2: "guard-2"} if g == 23 else {}
        write_hud(disc, out, home, g, variants, hud, name)
    for g in (22, 23):
        write_hud(disc, out, out, g, {1: f"{g}-1"})
    tp.draw_sheet(str(disc / tp.SHEET), str(out))


def write_hud(disc, out, home, g, variants, font=None, name=None):
    for upper in (("", "U") if name else ("",)):
        rel = f"INP/SMPLY{g}{upper}.XB"
        original = disc / rel
        picture, data = entry(original, f"\\{g}{upper.lower()}.tm2")
        new = {}
        if name:
            new[picture] = jak.tim2(data, circle(home / "face.png"))
            plate, old = entry(original, f"guts_pc{g}.tm2")
            new[plate] = hud_name(font, name, old)
        extra = [(f"data\\inpane\\pc\\{g}c{slot}.tm2", jak.tim2(data, circle(out / "OUTFIT" / (key + ".png"))))
                 for slot, key in variants.items()]
        (home / "INP").mkdir(exist_ok=True)
        path = home / rel
        path.write_bytes(xbwrite.rewrite(str(original), new, extra, keep_packed=True))
        actual = dict(xe.parse(str(path)))
        for key, value in list(new.items()) + extra:
            if bytes(actual[key]) != value:
                raise ValueError((rel, key))


if __name__ == "__main__":
    build(*map(Path, sys.argv[1:]))
