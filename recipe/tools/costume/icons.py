"""Costume icons for the outfit grid (chara_chipset3.tm2 in MENU/M_MENU1/MENU06.XB).

The atlas is a 512x512 8-bit TIM2 with one 256-colour palette (32-bit, linear order) shared
by every icon; tiles are 64x64, 8 per row. The grid draws tile (u >> 2) + golfer * 2 for
cell u; the OFFMN patch (see build_iso.py) redirects Jak's cells 1-6 to tiles 50-55 and
Ratchet's cell 1 to tile 56, which are empty in the original atlas.

Headshots are rendered from the costume source models and matched to the existing palette
(nearest colour in RGBA; this TIM2 palette uses alpha 0..0xFF, not the PS2 0..0x80).
"""
import sys, os
import numpy as np
from PIL import Image
HERE = os.path.dirname(os.path.abspath(__file__))
sys.path[:0] = [HERE, os.path.join(HERE, '..', 'xb-tools')]
import sources, geom, fit

TILE = {'freedom': 50, 'jak1': 51, 'klaww': 52, 'torn': 53, 'elite': 54, 'krimzon': 55, 'tux': 56}
# framing per costume (eye height, view size), matched to Jak's own icon: a tight face
# close-up, turned about 20 degrees and seen slightly from above
FRAME = {'freedom': (1.62, 0.56), 'elite': (1.62, 0.56), 'krimzon': (1.62, 0.56), 'jak1': (1.47, 0.56),
         'klaww': (1.63, 0.58), 'torn': (1.60, 0.48), 'tux': (1.29, 0.90)}
YAW, PITCH, ROLL, ZOOM = 155, 5, -10, 0.8     # Jak's icon: turned to the viewer's left, seen from slightly above, head leaning right
# Ratchet's own icon is front-on and level, with the whole head and ears in frame
POSE = {'tux': (180, 6, 0, 1.0)}


def headshot(name, px=64, yaw=None):
    parts = sources.normalised(name, rot=sources.ROT.get(name), yaw=180)
    cy, size = FRAME[name]
    y0, pitch, roll, zoom = POSE.get(name, (YAW, PITCH, ROLL, ZOOM))
    size *= zoom
    hx, _, hz = fit.LANDMARKS[name]['HEAD']      # heads sit forward of the centre line
    img = geom.render(parts, yaw=yaw if yaw is not None else y0, pitch=pitch, W=320, H=320,
                      center=(hx, cy - 0.05 * size, hz), size=size, bg=(0, 0, 0))
    im = Image.fromarray(img, 'RGBA').rotate(roll, Image.BICUBIC).crop((32, 32, 288, 288))
    im = im.resize((px, px), Image.LANCZOS)
    return np.asarray(im)


def tim2_parts(d):
    hsz = 0x30; p = 0x10
    img_off = p + hsz; isz = 512 * 512
    return img_off, img_off + isz


def place(tm2, icons):
    """icons: {tile: RGBA 64x64}; returns new TIM2 bytes"""
    d = bytearray(tm2)
    io, co = tim2_parts(d)
    pal = np.frombuffer(bytes(d[co:co + 1024]), np.uint8).reshape(256, 4).astype(int)
    ix = np.frombuffer(bytes(d[io:io + 512 * 512]), np.uint8).reshape(512, 512).copy()
    for tile, rgba in icons.items():
        q = rgba.astype(int).copy()
        q[q[..., 3] < 0x40] = 0          # this palette stores alpha as 0..255 (0xFF opaque)
        flat = q.reshape(-1, 4)
        dist = ((flat[:, None, :3] - pal[None, :, :3]) ** 2).sum(-1) + 6 * (flat[:, None, 3] - pal[None, :, 3]) ** 2
        best = dist.argmin(1).reshape(64, 64)
        y, x = (tile // 8) * 64, (tile % 8) * 64
        ix[y:y + 64, x:x + 64] = best
    d[io:io + 512 * 512] = ix.tobytes()
    return bytes(d)


if __name__ == '__main__':
    out = sys.argv[1]
    ims = [headshot(n, 128) for n in TILE]
    Image.fromarray(np.concatenate(ims, 1)).save(out)
