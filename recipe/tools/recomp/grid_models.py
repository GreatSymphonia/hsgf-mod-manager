"""Build the eleven local model replacements beside Sly. See tools/README.md."""
from pathlib import Path
import sys
from concurrent.futures import ProcessPoolExecutor
from unittest.mock import patch

import numpy as np
import costume_files
import icons

import fit
import geom
import sources
import small_figure
from PIL import Image

# File, pelvis height, shoulder height, shoulder half-width, wrist x/y,
# fingertip x/y, ankle half-width and centre of the face, in a 1.84 unit pose.
MODELS = {
    12: ("Coco", "Coco.obj", .70, .91, .12, .46, .88, .59, .85, .09, 1.22),
    14: ("Tidus", "Tidus - LP.obj", .91, 1.49, .20, .54, 1.17, .70, 1.02, .10, 1.67),
    15: ("Sora", "Sora_KH1.obj", .83, 1.34, .18, .56, 1.35, .83, 1.36, .11, 1.57),
    17: ("Kratos", "MDL_hero.obj", .92, 1.50, .23, .61, 1.13, .67, .93, .16, 1.68),
    18: ("Goku", "0424_08398000.obj", .80, 1.23, .22, .64, 1.22, .88, 1.21, .29, 1.45),
    19: ("PaRappa", "para_para.obj", .35, .64, .13, .46, .63, .67, .62, .21, 1.12),
    20: ("Homer", "Homer.obj", .63, 1.04, .23, .61, 1.03, .83, 1.00, .12, 1.42),
    22: ("Sonic", "Sonic.obj", .73, 1.07, .13, .50, 1.07, .87, 1.07, .15, 1.38),

}


def landmarks(row):
    _, _, hip, sh, x, wx, wy, tx, ty, foot, face = row
    return fit._sym(
        dict(PEL=(0, hip, 0), CHEST=(0, (hip+sh)/2, 0), NECK=(0, sh+.04, 0),
             HEAD=(0, (face+sh)/2, 0), TOP=(0, 1.84, 0)),
        dict(CLV=(x*.4, sh, 0), SH=(x, sh, 0), EL=((x+wx)/2, (sh+wy)/2, 0),
             WR=(wx, wy, 0), TIP=(tx, ty, 0)),
        dict(HIP=(.10, hip, 0), KN=((foot+.10)/2, hip*.55, 0), AN=(foot, .10, 0),
             TOE=(foot, .04, -.12), TT=(foot, .02, -.23)))

GROUPS = {13: ("Klaww", ["klaww"]), 16: ("Torn", ["torn"]),
          23: ("Krimzon", ["krimzon", "freedom", "elite"])}


def sonic_parts(path):
    # Spare glove poses and a spare mouth are parked above the bind pose.
    parts = geom.load_obj(path)
    for part in parts:
        xyz = part["P"]
        spare = ((abs(xyz[:, 0]) >= .29) & (xyz[:, 1] > .72)) | (xyz[:, 1] > 1.11)
        faces = part["F"][~spare[part["F"]].any(axis=1)]
        keep, indices = np.unique(faces, return_inverse=True)
        part["F"] = indices.reshape(-1, 3)
        for key in ("P", "N", "UV"):
            part[key] = part[key][keep]
    return parts


# Eye height, crop, yaw, pitch and roll fitted to the original 64-pixel portraits.
PORTRAITS = {
    12: (1.18, .59, -9, 4, -7), 13: (1.60, .59, 160, -7, 3),
    14: (1.66, .39, -19, 6, 4), 15: (1.55, .50, 21, 7, -5),
    16: (1.58, .47, 198, 5, -6), 17: (1.68, .32, 9, 5, -3),
    18: (1.45, .39, 20, 6, -5), 19: (1.12, .88, -6, 0, 8),
    20: (1.40, .65, 13, -6, -4), 22: (1.35, .73, -12, 6, -6),
    23: (1.60, .52, 160, 8, 5),
}


def headshot(g, name):
    y, size, yaw, pitch, roll = PORTRAITS[g]
    parts = sources.normalised(name, yaw=180)
    lm = fit.LANDMARKS[name]
    # Lower the arms from the pose in the source files before framing the face.
    for part in parts:
        p = part["P"]
        # Trim the forearms before bending the upper arms. This also keeps
        # flat cards for fingers from stretching across a portrait.
        center = p[part["F"]].mean(axis=1)
        wrist = lm["RWR"]
        shoulder = lm["RSH"]
        outer = (abs(wrist[0]) + abs(shoulder[0])) * .5
        hide = (abs(center[:, 0]) > outer) & (center[:, 1] < shoulder[1] + .15)
        if g in (19, 22):
            hide |= (abs(center[:, 0]) > .20) & (center[:, 1] < shoulder[1] + .11)
        part["F"] = part["F"][~hide]
        for side, sign in (("L", -1), ("R", 1)):
            shoulder = np.array(lm[side + "SH"])
            arm = (sign * p[:, 0] > abs(shoulder[0])) & (p[:, 1] < shoulder[1] + .09)
            if g in (19, 22):
                continue
            angle = np.radians(-sign * 72)
            c, s = np.cos(angle), np.sin(angle)
            rotation = np.array([[c, s, 0], [-s, c, 0], [0, 0, 1]])
            p[arm] = (p[arm] - shoulder) @ rotation + shoulder
            part["N"][arm] = part["N"][arm] @ rotation
    img = geom.render(parts, W=320, H=320, yaw=yaw, pitch=pitch,
                      center=(0, y, lm["HEAD"][2]), size=size * 1.24)
    # Soft warm fill in the shadows before quantisation to the game's palette.
    rgb = img[:, :, :3] / 255.
    img[:, :, :3] = np.clip(255 * rgb ** .84 * [1.04, 1.00, .96] + 6, 0, 255)
    return Image.fromarray(img).rotate(roll, Image.Resampling.BICUBIC).crop(
        (32, 32, 288, 288)).resize((64, 64), Image.Resampling.LANCZOS)


def build(g, root, disc, out):
    if g == 20:
        with patch.object(sources, "raw", lambda name: geom.load_obj(
                sources.SOURCES[name][0], skip_materials=("homer_sprite_material",))):
            return build_one(g, root, disc, out)
    if g == 22:
        with patch.object(sources, "raw", lambda name: sonic_parts(sources.SOURCES[name][0])):
            return build_one(g, root, disc, out)
    return build_one(g, root, disc, out)


def build_one(g, root, disc, out):
    sources.ROOT = str(root)
    if g in (0, 1):
        host, key = ((23, "jak1"), (22, "tux"))[g]
        costume_files.build(disc, out, host, [None, key])
        Image.fromarray(icons.headshot(key, px=32)).save(out / "OUTFIT" / f"{host}-1.png")
        (out / "KC").mkdir(exist_ok=True)
        small_figure.make_one(str(disc / "KC"), str(out), host, 1)
        return
    home = out / "PAGE3" / str(g)
    home.mkdir(parents=True, exist_ok=True)
    if g in GROUPS:
        name, names = GROUPS[g]
        for c, key in enumerate(names[1:], 1):
            Image.fromarray(icons.headshot(key, px=32)).save(out / "OUTFIT" / f"guard-{c}.png")
    else:
        row = MODELS[g]
        name, file = row[:2]
        path, = root.rglob(file)
        sources.SOURCES[name] = (str(path), path.suffix[1:], 23, 0)
        if name != "Kratos":
            sources.ROT[name] = np.diag([-1., 1., -1.])
        fit.LANDMARKS[name] = landmarks(row)
        names = [name]
    headshot(g, names[0]).save(home / "face.png")
    if "--faces" in sys.argv:
        return
    # The portrait camera sees the opposite side from the host rig.
    if g in MODELS:
        sources.ROT[name] = np.diag([-1., 1., -1.]) if name == "Kratos" else np.eye(3)
    (home / "name.txt").write_text(name)
    (home / "about.txt").write_text(("Krimzon Guard" if g == 23 else name) + "\n ")
    costume_files.build(disc, home, g, names)
    (home / "KC").mkdir(exist_ok=True)
    for slot in range(len(names)):
        small_figure.make_one(str(disc / "KC"), str(home), g, slot)


if __name__ == "__main__":
    models, disc, output = map(Path, sys.argv[1:4])
    (output / "OUTFIT").mkdir(exist_ok=True, parents=True)
    with ProcessPoolExecutor(max_workers=4) as pool:
        jobs = [pool.submit(build, int(g), models, disc, output) for g in sys.argv[4:] if g != "--faces"]
        for job in jobs:
            job.result()
