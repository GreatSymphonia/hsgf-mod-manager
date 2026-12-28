#!/usr/bin/env python3
"""Make Jak's second outfit, from his Jak II game, for the Windows port trial.

Usage: python tools/recomp/jak2_outfit.py ALPHA_DIR DISC_DIR FILES_DIR

The alpha of 2004-05-07 has this outfit; the final disc does not. ALPHA_DIR and
DISC_DIR are the extracted files of the alpha and of the final USA disc; both are
only read. Writes to FILES_DIR, which the port uses when HSGF_FILES names it:

  PC/PC23/PC2304.XB         the golfer in a round
  RESULT/PC23/COL04.XB      the results screen
  MENU/M_CHAR/COL4/MC23.XB  Character Select; tools/recomp/jak_outfit.h adds it
  KC/KC23C04.XB             the small figure of a waiting golfer
  INP/SMPLY23U.XB           the portrait shown during a round
  OUTFIT/23.png             the portrait on Character Select, 64x64; can be edited
  MENU/M_MENU1/MENU06.XB    the portraits, with those of FILES_DIR/PAGE3 if any

Only the model, its materials and its textures are the alpha's. Movements and
voice are the final Jak's, because the alpha still used another golfer's. The
alpha has no small figure or portrait of its own for the outfit: the figure is
made with small_figure.py and the portrait is drawn from the model.
Needs Pillow and NumPy: nix shell --impure -f tools/costume/py.nix --command python3 ...
"""

import collections
import os
import sys

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path[:0] = [HERE, os.path.join(HERE, "..", "costume"), os.path.join(HERE, "..", "xb-tools")]
import small_figure  # noqa: E402
import third_page  # noqa: E402
import xbwrite  # noqa: E402
import xe  # noqa: E402

ROUND, RESULT = "PC/PC23/PC2304.XB", "RESULT/PC23/COL04.XB"
MENU, MENU_FIRST = "MENU/M_CHAR/COL4/MC23.XB", "MENU/M_CHAR/COL0/MC23.XB"
FIGURE = "KC/KC23C04.XB"
ROUND_PICTURES = "INP/SMPLY23U.XB"  # the game reads this one for outfits 4 to 7
LOOK = (".mdl", ".mtl", ".mti", ".noi")


def base(name):
    return name.replace("/", "\\").split("\\")[-1].lower()


def mix(names_from, take):
    """New contents for the archive `names_from`: {name in it: data}, for each file
    `take(base name)` returns data for."""
    new = {}
    for name, _ in xe.parse(names_from):
        data = take(base(name))
        if data is not None:
            new[name] = bytes(data)
    return new


def look(archive):
    """The outfit's own files in one of the alpha's archives, by ending."""
    return {base(n)[-4:]: bytes(d) for n, d in xe.parse(archive) if base(n).startswith("pc23_t03_c04") and base(n)[-4:] in LOOK}


def write(out, path, data, original):
    target = os.path.join(out, *path.split("/"))
    os.makedirs(os.path.dirname(target), exist_ok=True)
    with open(target, "wb") as f:
        f.write(data)
    print(f"{path}: {len(data)} bytes, {os.path.getsize(original)} in {original}")


# How the disc's two portraits of Jak were drawn, found by drawing his first outfit until
# it matched: the resting pose with lowered arms, seen from close by. Angles in degrees;
# the middle in picture widths from the centre; the width in model units. The light is what
# makes his first outfit as bright as in the portrait, by the way each surface faces (see lit).
# The gaze slides the picture of the iris over the eye (right, up) and scales it (width,
# height). It is for the alpha's model, which has a larger iris on its picture than the disc's.
Pose = collections.namedtuple("Pose", "view head arms middle width nearness gaze light")
SELECT_POSE = Pose((161.2, 1.5, -0.1), (1.6, -2.3, -0.9), (50, 27), (0.05, -0.09), 0.51, 1.3, (0.0682, -0.0769, 0.9889, 1.0616),
                   (0.76, 0.086, 0.083, 0.031, 0.078, 0.334, 0.071, 0.076, -0.013))
ROUND_POSE = Pose((208.0, 6.3, 0.3), (0.8, -0.4, -0.2), (39, 45), (-0.01, -0.11), 0.54, 1.05, (0.0459, -0.0795, 0.9889, 1.0616),
                  (0.511, 0.109, 0.11, 0.503, 0.293, 0.233, -0.137, 0.274, -0.011))
MARGIN = 3  # the portraits on Character Select leave this many pixels free on each side
RADIUS = 30.5  # those of a round are cut to a circle


def turned(angles):
    import numpy as np

    (cy, sy), (cp, sp), (cr, sr) = ((np.cos(a), np.sin(a)) for a in np.radians(angles))
    return (np.array([[1, 0, 0], [0, cp, -sp], [0, sp, cp]]) @ np.array([[cy, 0, sy], [0, 1, 0], [-sy, 0, cy]])
            @ np.array([[cr, -sr, 0], [sr, cr, 0], [0, 0, 1]]))


def posed(nodes, pose):
    """World matrices of the bones for the portrait."""
    import numpy as np

    worlds, number = [np.array(n.world, float) for n in nodes], {n.name: i for i, n in enumerate(nodes)}
    for name, angles in (("Bip01 Head", pose.head), ("Bip01 L UpperArm", (0, 0, pose.arms[0])),
                         ("Bip01 R UpperArm", (0, 0, -pose.arms[1]))):
        top, turn = number[name], turned(angles)
        centre = worlds[top][3, :3].copy()
        for i in range(len(nodes)):
            above = i
            while above >= 0 and above != top:
                above = nodes[above].parent
            if above == top:
                worlds[i][:3, :3] = worlds[i][:3, :3] @ turn
                worlds[i][3, :3] = (worlds[i][3, :3] - centre) @ turn + centre
    return worlds, worlds[number["Bip01 Head"]][3, :3]


def posed_parts(model, pose):
    """The model as the pictures' camera sees it, for geom.render."""
    import numpy as np

    import images
    import mdl

    nodes, at = mdl.read_nodes(model[".mdl"])
    objects, _ = mdl.read_meshes(model[".mdl"], at, len(nodes))
    materials = mdl.read_materials(model[".mtl"])
    pictures = [picture for _, picture in images.mtl(model[".mtl"], model[".mti"])]
    worlds, head = posed(nodes, pose)
    up, view = np.array((1, -1, -1)), turned(pose.view).T
    parts = []
    for number, thing in enumerate(objects):
        points, normals, places, faces = [], [], [], []
        for group in thing["groups"]:
            for batch in group["batches"]:
                first = len(points)
                for v in batch["verts"]:
                    p = sum(np.array(f["pos"]) @ worlds[f["bone"]] for f in v["infl"])
                    points.append((p[:3] * up - head * up - (0, 0.1, 0)) @ view)
                    normals.append(sum(np.array(f["nrm"]) @ worlds[f["bone"]][:3, :3] for f in v["infl"]) * up @ view)
                    places.append((v["uv"][0], 1 - v["uv"][1]))
                faces += [(first + a, first + b, first + c)
                          for a, b, c in mdl.triangles(batch["verts"], lambda i, v: v["uv"][3] < 0)]
        if faces:
            texture = materials[number]["tex"]
            picture = pictures[texture].copy() if texture >= 0 else None
            if picture is not None:
                picture[..., 3] = 255
            points, places, faces = np.array(points), np.array(places), np.array(faces)
            if materials[number]["name"] == "eye":
                places[:, 1] = (places[:, 1] + 0.05) % 1 - 0.05  # some are a whole picture higher
                places = (places - 0.5 - pose.gaze[:2]) / pose.gaze[2:] + 0.5
            near = 1 / (1 - pose.nearness * points[:, 2:])
            points = np.hstack([points[:, :2] * near / pose.width + pose.middle, points[:, 2:]])
            parts.append({"P": points, "F": faces, "UV": places, "N": np.array(normals), "tex": picture, "kd": (1, 1, 1), "name": str(number)})
    return parts


def surfaces(parts):
    """The picture without light, how much of each pixel is covered, and which way the surface faces there."""
    import numpy as np

    import geom

    def drawn(facing, plain):
        shown = [dict(p, N=facing(p["N"]), **({"tex": None} if plain else {})) for p in parts]
        return geom.render(shown, W=512, H=512, center=(0, 0, 0), size=0.92, bg=(0, 0, 0)).astype(float)

    # geom.py has one light of its own. Facing it, everything has its full colour; and the
    # angle to it can carry one direction of the surface at a time.
    light = np.array((0.35, 0.6, 0.72)) / np.linalg.norm((0.35, 0.6, 0.72))
    side = np.cross(light, (0, 1, 0))
    side /= np.linalg.norm(side)
    colour = drawn(lambda n: np.tile(light, (len(n), 1)), False)

    def carried(axis):
        def facing(n):
            v = (n[:, axis:axis + 1] / (np.linalg.norm(n, axis=1, keepdims=True) + 1e-9) + 1) / 2
            return v * light + np.sqrt(1 - v * v) * side
        return ((drawn(facing, True)[..., 0] / 255 - 0.4) / 0.6) * 2 - 1

    return colour[..., :3], colour[..., 3] / 255, np.stack([carried(k) for k in range(3)], -1)


def lit(facing, light):
    """Brightness of surfaces facing these ways; x is right, y up and z towards the viewer."""
    import numpy as np

    x, y, z = np.moveaxis(facing / (np.linalg.norm(facing, axis=-1, keepdims=True) + 1e-9), -1, 0)
    terms = (np.ones_like(x), x, y, z, x * y, y * z, 3 * z * z - 1, x * z, x * x - y * y)
    return np.maximum(sum(a * t for a, t in zip(light, terms)), 0)


def portrait(model, pose):
    """Head and shoulders from the model, 64x64, in the pose and light of a portrait of the first outfit."""
    import numpy as np
    from PIL import Image

    colour, covered, facing = surfaces(posed_parts(model, pose))
    colour = np.minimum(colour * lit(facing, pose.light)[..., None], 255) * covered[..., None]
    small = np.dstack([colour, covered * 255]).reshape(64, 8, 64, 8, 4).mean((1, 3))
    small[..., :3] /= np.maximum(small[..., 3:] / 255, 1e-6)
    return Image.fromarray(small.round().clip(0, 255).astype(np.uint8), "RGBA")


def select_portrait(model):
    from PIL import Image

    out, box = Image.new("RGBA", (64, 64)), (MARGIN, MARGIN, 64 - MARGIN, 64 - MARGIN)
    out.paste(portrait(model, SELECT_POSE).crop(box), box)
    return out


def round_portrait(model):
    import numpy as np
    from PIL import Image

    pixels = np.asarray(portrait(model, ROUND_POSE)).copy()
    y, x = np.mgrid[:64, :64] - 31.5
    pixels[..., 3] = pixels[..., 3] * np.clip(RADIUS + 0.5 - np.hypot(x, y), 0, 1)
    pixels[pixels[..., 3] == 0] = 0
    return Image.fromarray(pixels, "RGBA")


def tim2(original, image):
    """A 64x64 picture with 256 colours in the place of `original`, a TIM2 of the same kind."""
    header = 16 + int.from_bytes(original[16 + 12:16 + 14], "little")
    colours = header + 64 * 64
    if original[16 + 18:16 + 20] != b"\x03\x05" or len(original) != colours + 1024:
        raise SystemExit("the portrait of a round is not the kind of picture expected")
    small = image.quantize(256, method=2, kmeans=8)
    palette = bytearray(bytes(small.getpalette("RGBA")).ljust(1024, b"\0"))
    if max(original[colours + 3::4]) <= 128:  # some pictures count to 128, those of a round to 255
        palette[3::4] = bytes((a + 1) // 2 for a in palette[3::4])
    # the PS2 keeps the second and third eight of each 32 colours swapped
    stored = b"".join(palette[4 * k:4 * k + 4] for i in range(256) for k in [(i & ~0x18) | (i & 8) << 1 | (i & 16) >> 1])
    return original[:header] + small.tobytes() + stored


def figure(disc_figure, model, still):
    new = {}
    for name, data in xe.parse(disc_figure):
        ending = base(name)[-4:]
        if ending == ".ani":
            new[name] = small_figure.fit(bytes(data), still)
        elif ending in LOOK:
            new[name] = model[ending]
    return new


def main():
    if len(sys.argv) != 4:
        sys.exit(__doc__)
    alpha, disc, out = sys.argv[1:]

    def a(path):
        return os.path.join(alpha, *path.split("/"))

    def d(path):
        return os.path.join(disc, *path.split("/"))

    model = look(a(ROUND))
    for path in (ROUND, RESULT):
        mine = look(a(path))
        new = mix(d(path), lambda name: mine.get(name[-4:]))
        write(out, path, xbwrite.rewrite(d(path), new, keep_packed=True), d(path))

    # The disc has no such archive: take the alpha's and put the final's movements and club in.
    final = {base(n): bytes(data) for n, data in xe.parse(d(MENU_FIRST)) if not base(n).startswith("pc23")}
    write(out, MENU, xbwrite.rewrite(a(MENU), mix(a(MENU), final.get), keep_packed=True), a(MENU))

    write(out, FIGURE, xbwrite.rewrite(d(FIGURE), figure(d(FIGURE), model, final["win_23.ani"]), keep_packed=True), d(FIGURE))

    write(out, ROUND_PICTURES, xbwrite.rewrite(d(ROUND_PICTURES), {
        name: tim2(bytes(data), round_portrait(model)) for name, data in xe.parse(d(ROUND_PICTURES)) if base(name) == "23u.tm2"},
        keep_packed=True), d(ROUND_PICTURES))

    picture = os.path.join(out, "OUTFIT", "23.png")
    if not os.path.exists(picture):
        os.makedirs(os.path.dirname(picture), exist_ok=True)
        select_portrait(model).save(picture)
    third_page.draw_sheet(d(third_page.SHEET), out)


if __name__ == "__main__":
    main()
