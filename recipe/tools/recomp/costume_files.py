"""Build Windows golfer archives with the costume mod's local model tools."""
from pathlib import Path
import tempfile
from unittest.mock import patch

import numpy as np
import third_page
import assemble
import fit
import mdl
import sources
import xbwrite
import xe


def assets(path, golfer):
    return {n[-3:].lower(): bytes(d) for n, d in xe.parse(str(path))
            if f"pc{golfer}_t" in n.lower() and n.lower().endswith((".mdl", ".mtl", ".mti"))}


def simplify(parts, target):
    """Share one position map across material and UV seams. Keep UV splits."""
    points = np.vstack([part["P"] for part in parts])
    faces = np.vstack([part["F"] + base for part, base in zip(
        parts, np.cumsum([0] + [len(p["P"]) for p in parts]))])
    if len(faces) <= target:
        return parts
    low, high = 0., .16
    for _ in range(12):
        step = (low + high) / 2
        cells = np.rint(points / step).astype(np.int32)
        _, index = np.unique(cells, axis=0, return_inverse=True)
        index = index.ravel()
        triangles = index[faces]
        keep = np.all(triangles != np.roll(triangles, 1, axis=1), axis=1)
        if keep.sum() > target:
            low = step
        else:
            high = step
    counts = np.bincount(index)
    means = np.column_stack([np.bincount(index, weights=v) / counts for v in points.T])
    result = []
    start = 0
    for part in parts:
        n = len(part["P"])
        ids = index[start:start + n]
        start += n
        f = part["F"]
        pick = np.all(ids[f] != np.roll(ids[f], 1, axis=1), axis=1)
        if not pick.any():
            continue
        # Merge close texture coordinates only within a material.
        key = np.column_stack((ids, np.rint(part["UV"] * 12)))
        _, first, inverse = np.unique(key, axis=0, return_index=True, return_inverse=True)
        result.append(dict(part, P=means[ids[first]], F=inverse.ravel()[f[pick]],
                           N=part["N"][first], UV=part["UV"][first]))
    return result



def convert(disc, g, name, preview):
    normalised = sources.normalised
    target = (2050 if name in ("krimzon", "freedom", "elite") else 3200) if preview else 3900

    def mesh(*args, **kwargs):
        parts = simplify(normalised(*args, **kwargs), target)
        if name == "Kratos":
            # All six source materials occupy tile (3, 3). The host
            # clamps at the edge instead of repeating this tile.
            for part in parts:
                part["UV"] = part["UV"] - 3.0
        if name == "PaRappa":
            # Separate the paper layers enough for the guest depth buffer.
            for part in parts:
                part["P"][:, 2] *= 8
        if name == "Homer":
            # Untextured objects otherwise receive the host's grey material.
            solids = {}
            for part in parts:
                if part.get("tex") is None:
                    rgb = tuple(round(255 * channel) for channel in part["kd"])
                    if rgb not in solids:
                        solids[rgb] = np.full((8, 8, 4), (*rgb, 255), dtype=np.uint8)
                    part["tex"] = solids[rgb]
        return parts

    rigid_fit = fit.rigid_fit

    def fitted(parts, key, golfer, nodes):
        fitted_parts, joints = rigid_fit(parts, key, golfer, nodes)
        if key == "PaRappa":
            # Keep the face, eyes, ears and hat in a single plane during
            # head turns. The lowest face layer ends above the shoulders.
            head = next(n.index for n in nodes if n.name == "Bip01 Head")
            for src, dst in zip(parts, fitted_parts):
                mask = src["P"][:, 1] >= .75
                for field in ("P", "N"):
                    dst[field][mask] = src[field][mask]
                for index in np.flatnonzero(mask):
                    dst["skin"][index] = [(head, 1.)]
        return fitted_parts, joints

    with patch.object(sources, "normalised", mesh), patch.object(fit, "rigid_fit", fitted):
        return fit_host(disc, g, name, preview)


def fit_host(disc, g, name, preview):
    """Keep host animation indices and adapt the missing terminal bones on human rigs."""
    original = assets(disc / f"PC/PC{g}/PC{g}00.XB", g)
    nodes, _ = mdl.read_nodes(original["mdl"])
    body = next((n.name for n in nodes if "body" in n.name.lower()), None)
    if name == "tux":
        data = assemble.costume(name, target_tris=1000000, tex_max=64 if preview else 128)
        return dict(zip(("mdl", "mtl", "mti"), data))
    segments = fit.segments(23)
    if g < 22:
        segments = [(a, b, ta, tb.replace("Finger2Nub", "Finger22").replace("HeadNub", "Head")
                     .replace("Toe0Nub", "Toe0"), bone) for a, b, ta, tb, bone in segments]
    if g == 22:
        segments = [(a, b, ta.replace("Neck", "首"), tb.replace("Neck", "首"), bone.replace("Neck", "首"))
                    for a, b, ta, tb, bone in segments]
    with tempfile.TemporaryDirectory(dir=disc.parent) as tmp:
        stem = Path(tmp) / "host"
        stem.with_suffix(".mdl").write_bytes(original["mdl"])
        # The writer copies a fixed inline texture group, independent of the skin.
        stem.with_suffix(".mtl").write_bytes(Path(assemble.ORIG[23] + ".mtl").read_bytes())
        with (patch.dict(assemble.ORIG, {23: str(stem)}), patch.dict(assemble.BODY, {23: body}),
              patch.object(fit, "segments", lambda _: segments)):
            data = assemble.costume(name, target_tris=1000000, tex_max=64 if preview else 128)
    return dict(zip(("mdl", "mtl", "mti"), data))


def archive(src, dst, g, model, extra=()):
    new = {n: model[n[-3:].lower()] for n, _ in xe.parse(str(src))
           if f"pc{g}_t" in n.lower() and n[-3:].lower() in model and
           ("M_CHAR" not in src.parts or "_c00." in n.lower())}
    if len(new) != 3:
        raise ValueError((src, list(new)))
    dst.parent.mkdir(parents=True, exist_ok=True)
    dst.write_bytes(xbwrite.rewrite(str(src), new, extra, keep_packed=True))


def build(disc, home, g, names):
    menu = Path(f"MENU/M_CHAR/COL0/MC{g}.XB")
    preview, additions = None, []
    for c, name in enumerate(names):
        if name is None:
            preview = assets(disc / menu, g)
            continue
        print(g, c, name, flush=True)
        model = convert(disc, g, name, False)
        for rel in (f"PC/PC{g}/PC{g}{c:02}.XB", f"RESULT/PC{g}/COL{c:02}.XB"):
            archive(disc / rel, home / rel, g, model)
        light = convert(disc, g, name, True)
        if not c:
            preview = light
        else:
            stem = f".\\data\\pc\\pc{g}\\{c+1:02}p\\pc{g}_t{3 if g == 23 else 11:02}_c{c:02}"
            additions.extend((stem + "." + ext, light[ext.lower()]) for ext in ("mdl", "MTL", "MTI"))
    archive(disc / menu, home / menu, g, preview, additions)
