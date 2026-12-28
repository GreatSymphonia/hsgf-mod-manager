"""Write the mesh section of a Hot Shots Golf Fore! .mdl model.

The node list (skeleton) is copied from an existing model; only the objects are built here.
See /mnt/d/WSL/downloads/HSGF/03-models/MDL_FORMAT.md and tools/xb-tools/mdl.py for the
format. Fields that the format note lists as unknown and that this writer fills in:

  batch qword 4  (E, 3, N, C)   E = skin entries, 3 / N / C = packet qword index of the
                                 position, normal and colour data (C = -1: constant colour)
  batch qword 5  (T, bytes[nmorph, 0, nchunk, 0], 0, 0)   T = packet index of the texcoords
  group word 7   number of batches in the group
  tag qword      (0x8000 | nv, E, 0, 0)
  tail           u8 entry start of each vertex (nv + 1 values), u8 first strip index of each
                 drawn triangle, then per triangle a bounding box (min, max; w = 0)

A vertex is a dict: infl = [(slot, (x, y, z), (nx, ny, nz), weight)], positions in the
bone's local space (not pre-weighted: the writer multiplies by the weight), adc (strip
restart), uv = (s, t, winding +-1), col = RGBA bytes.
"""
import struct
import numpy as np

STCYCL = 0x01000404


def _f(x):
    return struct.pack('<f', x)


def _unpack(cmd, addr, num, usn=False):
    return struct.pack('<IIII', 0, 0, STCYCL, (cmd << 24) | ((num & 0xFF) << 16) | 0x8000 | (0x4000 if usn else 0) | addr)


def batch(verts, world_of_slot, nmorph=0, premultiplied=False):
    """verts: list of vertex dicts; world_of_slot(slot) -> 4x4 bind-pose world matrix (M0).
    Returns the batch bytes (header, VIF packet, tail)."""
    nv = len(verts)
    entries = []                 # (slot, pos*w, w, nrm*w, ctrl)
    starts = []
    for vi, v in enumerate(verts):
        starts.append(len(entries))
        infl = v['infl']
        for k, (slot, pos, nrm, w) in enumerate(infl):
            ctrl = (slot << 3) | (0x2000 if k + 1 < len(infl) else 0) | (0x8000 if v['adc'] else 0)   # restart flag on every entry (as in Jak's model)
            if premultiplied:
                entries.append((slot, list(pos), w, list(nrm), ctrl))
            else:
                entries.append((slot, [p * w for p in pos], w, [n * w for n in nrm], ctrl))
    starts.append(len(entries))
    E = len(entries)
    assert nv <= 255 and E <= 255
    pk = bytearray()
    pk += _unpack(0x6C, 0x35, 1)
    pk += struct.pack('<IIII', 0x8000 | nv, E, 0, 0)
    pk += _unpack(0x6C, 0x36, E)
    ipos = len(pk) // 16
    for e in entries:
        pk += struct.pack('<4f', *e[1], e[2])
    pk += _unpack(0x6D, 0x5E, E)
    inrm = len(pk) // 16
    for e in entries:
        n = [int(c) for c in e[3]] if premultiplied else [max(-32768, min(32767, int(round(c * 16384)))) for c in e[3]]
        pk += struct.pack('<hhhH', *n, e[4])
    pk += bytes((-len(pk)) % 16)
    pk += _unpack(0x6E, 0x86, nv, usn=True)
    icol = len(pk) // 16
    for v in verts:
        pk += bytes(v['col'])
    pk += bytes((-len(pk)) % 16)
    pk += _unpack(0x6C, 0xAE, nv)
    itex = len(pk) // 16
    for v in verts:
        s, t, wnd = v['uv']
        pk += struct.pack('<4f', s, t, 1.0, wnd)
    A = len(pk) // 16
    # geometry in model space (bind pose)
    def bind(v):
        acc = np.zeros(4)
        for slot, pos, nrm, w in v['infl']:
            q = np.array(list(pos) + [w]) if premultiplied else np.array(list(pos) + [1.0]) * w
            acc += q @ world_of_slot(slot)
        return acc[:3]
    P = np.array([bind(v) for v in verts])
    tris = [k - 2 for k in range(2, nv) if not verts[k]['adc']]
    B = len(tris)
    lo, hi = P.min(0), P.max(0)
    c = (lo + hi) / 2
    lo, hi = c + (lo - c) * 1.1, c + (hi - c) * 1.1        # the game's own models carry a 10% margin
    rad = 1.1 * float(np.sqrt(((P - c) ** 2).sum(1)).max())
    out = bytearray()
    out += struct.pack('<4f', *lo, 1.0) + struct.pack('<4f', *hi, 1.0) + struct.pack('<4f', *c, 1.0)
    out += struct.pack('<fIII', rad, A, B, nv)
    out += struct.pack('<IIIi', E, 3, inrm, icol)
    out += struct.pack('<IBBBBII', itex, nmorph, 0, 0, 0, 0, 0)
    out += pk
    tail = bytearray(starts)
    tail += bytes((-len(tail)) % 16)
    tail += bytes(tris)
    tail += bytes((-len(tail)) % 16)
    for k in tris:
        q = P[k:k + 3]
        a, b = q.min(0), q.max(0)
        tail += struct.pack('<4f', *a, 0.0) + struct.pack('<4f', *b, 0.0)
    out += tail
    return bytes(out), {'A': A, 'B': B, 'nv': nv, 'E': E, 'inrm': inrm, 'icol': icol, 'itex': itex}
