#!/usr/bin/env python3
"""Put golfers on the third Character Select page of the Windows port trial.

Usage: python tools/recomp/third_page.py add ORIGINAL.iso MODIFIED.iso FILES_DIR GOLFER NAME
       python tools/recomp/third_page.py sheet ORIGINAL_MENU06.XB FILES_DIR

add    takes a golfer from a modified disc image, where it stands in for golfer
       GOLFER (12 to 23), and writes FILES_DIR/PAGE3/GOLFER: its changed files,
       golfer.bin (stats), name.txt (NAME, at most 7 letters), face.png (64x64)
       and name.png (80x32). The two pictures can be edited or drawn anew.
       An about.txt with two lines replaces the text at the bottom of the
       screen, which is otherwise that of golfer GOLFER. Without a small
       figure of its own (KC), the golfer gets one from small_figure.py.
sheet  draws every golfer's face.png and name.png into the spare corners of the
       Character Select pictures and writes FILES_DIR/MENU/M_MENU1/MENU06.XB.
       Run it after each add and after changing a picture.

sheet also draws OUTFIT/23.png, the portrait of Jak's second outfit
(jak2_outfit.py).

Disc images and the original archive are only read. The golfer appears in the
same place on page three as golfer GOLFER has on page two. Needs Pillow:
nix shell --impure -f tools/costume/py.nix --command python3 ...
"""

import os
import sys
import tempfile

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path[:0] = [HERE, os.path.join(HERE, "..", "costume"), os.path.join(HERE, "..", "xb-tools")]
import files_from_iso  # noqa: E402
import isopatch  # noqa: E402
import small_figure  # noqa: E402
import xbwrite  # noqa: E402
import xe  # noqa: E402

SHEET = "MENU/M_MENU1/MENU06.XB"
CONFIRM = "MENU/M_MENU1/MENU0C.XB"  # the names on the confirmation screen
SYSTEM, SYSTEM_BASE = "ZZBIN/SYSTEM.BIN", 0x22CC80
RECORDS, RECORD_SIZE = 0x363110, 32
SIZE = 512
FACE, NAME = (64, 64), (80, 32)
FIRST_TILE = 50
OUTFIT_PLACES = {"23-1": (384, 448), "22-1": (416, 448), "guard-1": (448, 448), "guard-2": (480, 448)}
# golfer_page.h has the same places
NAME_PLACES = [(416, 288 + 32 * i) for i in range(7)] + [(80 * i, 480) for i in range(5)]


def golfer_folders(golfer):
    """Where the disc keeps what belongs to one golfer. Voices go by name codes,
    so all of them are compared."""
    return [f"PC/PC{golfer}/", f"KC/KC{golfer}C", f"RESULT/PC{golfer}/", "SND/PC_GAME/", "SND/PC_HONOR/", f"MENU/M_VOICE/MEPC{golfer}.",
            f"MENU/M_VOICE/TST{golfer}.", f"INP/SMPLY{golfer}", CONFIRM] + [
            f"MENU/M_CHAR/{folder}/MC{golfer}." for folder in ("COL0", "COL1", "COL2", "COL3", "COL4", "COL5", "COL6", "COL7", "MMCHAR")]


def face_place(cell):
    tile = FIRST_TILE + cell
    return tile % 8 * 64, tile // 8 * 64


def picture(archive, sheet):
    """Name in the archive and data of a chara_chipset picture."""
    for name, data in xe.parse(archive):
        if name.endswith(f"chara_chipset{sheet}.tm2"):
            return name, bytearray(data)
    raise SystemExit(f"{archive}: no chara_chipset{sheet}.tm2")


def palette(data):
    """The 256 colours by pixel value. Unless the picture says its palette is in
    plain order, the PS2 keeps the second and third eight of each 32 swapped."""
    raw = data[-1024:]
    colours = [tuple(raw[4 * i:4 * i + 4]) for i in range(256)]
    if data[16 + 18] & 0x80:
        return colours
    return [colours[(i & ~0x18) | (i & 8) << 1 | (i & 16) >> 1] for i in range(256)]


def cut(data, place, size):
    from PIL import Image

    colours, out = palette(data), Image.new("RGBA", size)
    out.putdata([colours[data[64 + (place[1] + y) * SIZE + place[0] + x]] for y in range(size[1]) for x in range(size[0])])
    return out


def paste(data, place, image):
    colours, best = palette(data), {}
    pixels = image.convert("RGBA").load()
    for y in range(image.height):
        for x in range(image.width):
            want = pixels[x, y]
            if want not in best:
                # the colour matters as much as the pixel is solid
                best[want] = min(range(256), key=lambda i: want[3] * sum((a - b) ** 2 for a, b in zip(want[:3], colours[i]))
                                 + 1024 * (want[3] - colours[i][3]) ** 2)
            data[64 + (place[1] + y) * SIZE + place[0] + x] = best[want]


def add(original, modified, out, golfer, name):
    if not 12 <= golfer <= 23:
        raise SystemExit("GOLFER must be 12 to 23")
    if not 1 <= len(name) <= 7 or not name.isascii():
        raise SystemExit("NAME must have 1 to 7 plain letters")
    home = os.path.join(out, "PAGE3", str(golfer))
    count, has_figure = 0, False
    with open(original, "rb") as old, open(modified, "rb") as new:
        def write(path, data):
            target = os.path.join(home, *path.split("/"))
            os.makedirs(os.path.dirname(target), exist_ok=True)
            with open(target, "wb") as f:
                f.write(data)

        disc = files_from_iso.listing(new)

        def read(path):
            sector, size = disc[path]
            new.seek(sector * isopatch.SECTOR)
            return new.read(size)

        for path, _, _, known in files_from_iso.changed_files(old, new, golfer_folders(golfer)):
            if known:
                write(path, read(path))
                count += 1
                has_figure |= path.startswith("KC/")
        at = RECORDS + RECORD_SIZE * golfer - SYSTEM_BASE
        write("golfer.bin", read(SYSTEM)[at:at + RECORD_SIZE])
        write("name.txt", name.encode())
        write("sheet.tmp", read(SHEET))
        if not has_figure:
            with tempfile.TemporaryDirectory() as folder:
                for path, (sector, size) in files_from_iso.listing(old).items():
                    if path.startswith(f"KC/KC{golfer}C"):
                        old.seek(sector * isopatch.SECTOR)
                        with open(os.path.join(folder, os.path.basename(path)), "wb") as f:
                            f.write(old.read(size))
                small_figure.make(folder, home, golfer)
    sheet = os.path.join(home, "sheet.tmp")
    tile = golfer * 2
    cut(picture(sheet, 3)[1], (tile % 8 * 64, tile // 8 * 64), FACE).save(os.path.join(home, "face.png"))
    cut(picture(sheet, 1)[1], (416, 48 + 32 * (golfer - 12)), NAME).save(os.path.join(home, "name.png"))
    os.remove(sheet)
    print(f"{name}: {count} files, stats and pictures written to {home}")


def draw_sheet(original, out):
    from PIL import Image

    names, names_data = picture(original, 2)
    faces, faces_data = picture(original, 3)
    drawn = 0
    for cell in range(12):
        home = os.path.join(out, "PAGE3", str(12 + cell))
        for data, place, file, size in ((faces_data, face_place(cell), "face.png", FACE),
                                        (names_data, NAME_PLACES[cell], "name.png", NAME)):
            path = os.path.join(home, file)
            if os.path.exists(path):
                image = Image.open(path)
                if image.size != size:
                    raise SystemExit(f"{path}: must be {size[0]}x{size[1]}")
                paste(data, place, image)
                drawn += 1
    # The top halves of the last two tiles hold four costume portraits.
    for key, place in OUTFIT_PLACES.items():
        path = os.path.join(out, "OUTFIT", key + ".png")
        if os.path.isfile(path):
            with Image.open(path) as icon:
                if icon.size != (32, 32):
                    raise ValueError(path)
                paste(faces_data, place, icon)
            drawn += 1
    second = os.path.join(out, "OUTFIT", "23.png")  # from jak2_outfit.py
    if os.path.exists(second):
        tile = 2 * 23 + 1
        paste(faces_data, (tile % 8 * 64, tile // 8 * 64), Image.open(second))
        drawn += 1
    target = os.path.join(out, *SHEET.split("/"))
    os.makedirs(os.path.dirname(target), exist_ok=True)
    new = xbwrite.rewrite(original, {names: bytes(names_data), faces: bytes(faces_data)}, keep_packed=True)
    with open(target, "wb") as f:
        f.write(new)
    print(f"{drawn} pictures drawn, {target}: {len(new)} bytes, {os.path.getsize(original)} on the disc")


def main():
    args = sys.argv[1:]
    if len(args) == 6 and args[0] == "add":
        add(args[1], args[2], args[3], int(args[4]), args[5])
    elif len(args) == 3 and args[0] == "sheet":
        draw_sheet(args[1], args[2])
    else:
        sys.exit(__doc__)


if __name__ == "__main__":
    main()
