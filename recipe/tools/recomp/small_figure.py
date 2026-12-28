#!/usr/bin/env python3
"""Make the small figure of a golfer who waits down the course while others play.

Usage: python tools/recomp/small_figure.py DISC_KC_DIR FILES_DIR GOLFER

With several players, golfers whose turn it is not stand near their balls. The
game has a separate small model for that, KC/KC<golfer>C<outfit>.XB, with nine
short animations. For a golfer in FILES_DIR/PAGE3/GOLFER this writes the eight KC
files: the golfer's own full model, moved by the original figure's animations.

The joints take the original's angles but keep the new golfer's own bone lengths,
and bones the original lacks, such as a tail, keep the pose of the golfer's menu
animation. DISC_KC_DIR is the disc's KC folder; it is only read.
"""

import os
import struct
import sys
from concurrent.futures import ProcessPoolExecutor

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path[:0] = [os.path.join(HERE, "..", "costume"), os.path.join(HERE, "..", "xb-tools")]
import xbwrite  # noqa: E402
import xe  # noqa: E402


def read_track(d, o):
    """Key times and values of a track; see tools/xb-tools/ani.py for the layout."""
    n = struct.unpack_from("<I", d, o)[0]
    times = struct.unpack_from(f"<{n}I", d, o + 16)
    o += 16 + 16 * ((n + 3) // 4)
    return [(t, struct.unpack_from("<4f", d, o + 16 * i)) for i, t in enumerate(times)], o + 16 * n


def write_track(keys):
    n = len(keys)
    times = struct.pack(f"<{n}I", *(t for t, _ in keys))
    return (struct.pack("<4I", n, 0, 0, 0) + times + bytes(-len(times) % 16)
            + b"".join(struct.pack("<4f", *v) for _, v in keys))


def read_ani(d):
    """Header and bones. A bone is [name, first rows as stored, rotation, position, child count row]."""
    o = struct.unpack_from("<I", d, 0)[0]
    head, left, bones = d[:o + 16], struct.unpack_from("<I", d, o)[0], []
    o += 16
    while left:
        length = 16 + 16 * ((struct.unpack_from("<I", d, o)[0] + 15) // 16)
        rows = d[o:o + length]
        rotation, o = read_track(d, o + length)
        position, o = read_track(d, o)
        bones.append([rows[16:].split(b"\0")[0].decode("shift_jis", "replace"), rows, rotation, position, d[o:o + 16]])
        left += struct.unpack_from("<I", d, o)[0] - 1
        o += 16
    return head, bones, d[o:]


def write_ani(head, bones, tail=b""):
    return head + b"".join(rows + write_track(r) + write_track(p) + kids for _, rows, r, p, kids in bones) + tail


def fit(small, own):
    """The movement of the animation `small` on the bones of `own`."""
    moves = {b[0]: b for b in read_ani(small)[1] if b[0].startswith("Bip01")}
    head, frame, tail = read_ani(own)
    # The hips' height sets how far the whole body moves.
    hips = next(b[3][0][1][1] for b in frame if b[0] == "Bip01")
    size = hips / moves["Bip01"][3][0][1][1]
    out = []
    for name, rows, rotation, position, kids in frame:
        turn, place = ([(0, v) for _, v in track[:1]] for track in (rotation, position))
        if name in moves and moves[name][2]:
            turn = moves[name][2]
        if name == "Bip01":
            place = [(t, (x * size, y * size, z * size, w)) for t, (x, y, z, w) in moves[name][3]]
        out.append([name, rows, turn, place, kids])
    return write_ani(head, out, tail)


def files(archive):
    return {name.replace("/", "\\").split("\\")[-1].lower(): bytes(data) for name, data in xe.parse(archive)}


def make_one(disc_kc, home, golfer, outfit):
    still = files(os.path.join(home, "MENU", "M_CHAR", "COL0", f"MC{golfer}.XB"))[f"win_{golfer}.ani"]
    own = files(os.path.join(home, "PC", f"PC{golfer}", f"PC{golfer}{outfit:02d}.XB"))
    model = {ending: next(d for n, d in own.items() if n.endswith(ending)) for ending in (".mdl", ".mtl", ".mti")}
    name = f"KC{golfer}C{outfit:02d}.XB"
    original = os.path.join(disc_kc, name)
    new = {}
    for path, data in xe.parse(original):
        ending = path[-4:].lower()
        if ending in model:
            new[path] = model[ending]
        elif ending == ".ani":
            new[path] = fit(bytes(data), still)
    packed = xbwrite.rewrite(original, new, keep_packed=True)
    with open(os.path.join(home, "KC", name), "wb") as f:
        f.write(packed)
    return f"{name}: {len(packed)} bytes, {os.path.getsize(original)} on the disc"


def make(disc_kc, home, golfer):
    os.makedirs(os.path.join(home, "KC"), exist_ok=True)
    with ProcessPoolExecutor(4) as pool:
        for line in pool.map(make_one, *zip(*((disc_kc, home, golfer, outfit) for outfit in range(8)))):
            print(line)


def main():
    if len(sys.argv) != 4:
        sys.exit(__doc__)
    make(sys.argv[1], os.path.join(sys.argv[2], "PAGE3", sys.argv[3]), int(sys.argv[3]))


if __name__ == "__main__":
    main()
