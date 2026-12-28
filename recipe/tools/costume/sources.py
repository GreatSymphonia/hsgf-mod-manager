"""The source models for the costume mod and how to normalise them.

normalised(name) returns the parts (see geom.py) in a common frame: Y up, facing -Z (the
game's own models face -Z after the Y-down flip), feet at y = 0, centred on x = z = 0, and
scaled so the model's height equals the target golfer's height.
"""
import os
import numpy as np
import geom

ROOT = '/mnt/d/WSL/downloads/HSGF'
JAK_H = 1.84      # Jak's HeadNub height (bind pose, Y up)
RATCHET_H = 1.50

SOURCES = {
    # name: (path, loader, golfer, colour slot, rotation fix, target height)
    'freedom': ('PlayStation 2 - Jak 3 - Characters - Freedom Fighter/FreedomFighters/GuardB.obj', 'obj', 23, 1),
    'jak1':    ('PlayStation 2 - Jak 3 - Model Viewer - Jak (Precursor Legacy)/JDJak/jak.obj', 'obj', 23, 2),
    'klaww':   ('PlayStation 2 - Jak 3 - Model Viewer - Klaww/JDKlaww/klaww.obj', 'obj', 23, 3),
    'torn':    ('PlayStation 2 - Jak II - Characters - Torn/Torn.dae', 'dae', 23, 4),
    'elite':   ('PlayStation 2 - Jak II - Enemies & Bosses (Other) - Elite Guard/EliteGuard/GuardY.obj', 'obj', 23, 5),
    'krimzon': ('PlayStation 2 - Jak II - Enemies & Bosses (Other) - Krimzon Guard/KrimzonGuard/GuardR.obj', 'obj', 23, 6),
    'tux':     ('Playstation 2 - Ratchet Tuxedo/Tux/Tux.obj', 'obj', 22, 1),
}

# rotation applied before normalising (row vectors, v' = v @ R); chosen from preview renders
_a = np.radians(-90)
ROT = {'torn': np.array([[1, 0, 0], [0, np.cos(_a), np.sin(_a)], [0, -np.sin(_a), np.cos(_a)]])}


def _torn_eye():
    """Torn's eyeballs reference only the white 4x4 'programmer_eye' base; the iris and
    pupil are separate layers in the download (Readme.txt). Composite them into one map."""
    from PIL import Image
    d = os.path.join(ROOT, 'PlayStation 2 - Jak II - Characters - Torn')
    base = Image.new('RGBA', (64, 64), (235, 235, 235, 255))
    iris = Image.open(os.path.join(d, 'torn-eye.png')).convert('RGBA')
    a = np.asarray(iris).astype(int)
    ys, xs = np.nonzero(a[..., :3].sum(-1) < 600)          # the blue oval inside a white border
    iris = iris.crop((xs.min(), ys.min(), xs.max() + 1, ys.max() + 1)).resize((30, 34), Image.LANCZOS)
    pupil = Image.open(os.path.join(d, 'autoeye-pupil.png')).convert('RGBA').resize((14, 14), Image.LANCZOS)
    base.alpha_composite(iris, (17, 15))
    base.alpha_composite(pupil, (25, 25))
    return np.asarray(base)


def raw(name):
    path, kind = SOURCES[name][:2]
    p = os.path.join(ROOT, path)
    parts = geom.load_dae(p) if kind == 'dae' else geom.load_obj(p)
    if name == 'torn':
        for q in parts:
            if 'programmer_eye' in (q.get('texpath') or ''):
                q['tex'] = _torn_eye()
    return parts


def normalised(name, rot=None, yaw=0.0):
    parts = raw(name)
    R = ROT.get(name, np.eye(3)) if rot is None else rot
    a = np.radians(yaw)
    Ry = np.array([[np.cos(a), 0, -np.sin(a)], [0, 1, 0], [np.sin(a), 0, np.cos(a)]])
    R = R @ Ry
    for p in parts:
        p['P'] = p['P'] @ R
        p['N'] = p['N'] @ R
    lo, hi = geom.bbox(parts)
    h = JAK_H if SOURCES[name][2] == 23 else RATCHET_H
    s = h / (hi[1] - lo[1])
    off = np.array([(lo[0] + hi[0]) / 2, lo[1], (lo[2] + hi[2]) / 2])
    for p in parts:
        p['P'] = (p['P'] - off) * s
    return parts
