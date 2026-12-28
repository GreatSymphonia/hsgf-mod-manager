"""Build a costume .mdl/.MTL/.MTI for Jak (golfer 23) or Ratchet (golfer 22).

The golfer's own skeleton is kept (node names, hierarchy, rotations) but the joints that
the fit names are moved onto the costume's own joints, so the costume keeps its shape and
still plays the golfer's animations (the animations carry rotations only for these bones:
doubling Jak's forearm translation in the .mdl lengthened his arm in game, 2026-12-08).
Every costume object is skinned to the golfer's body mesh node; one object per material.
"""
import struct, sys, os
import numpy as np
HERE = os.path.dirname(os.path.abspath(__file__))
sys.path[:0] = [HERE, os.path.join(HERE, '..', 'xb-tools')]
import mdl, mdlwrite, mtlwrite, sources, fit

REPO = os.path.abspath(os.path.join(HERE, '..', '..'))
ORIG = {23: REPO + '/work/costumes/orig/PC2300/pc23_t03_c00', 22: REPO + '/work/costumes/orig/PC2200/pc22_t11_c00'}
BODY = {23: 'jak_body', 22: None}          # skinned mesh node (Ratchet: node 1)
MAXV = 40                                   # VU layout: 40 vertices / 40 skin entries per batch
FLIP = np.diag([1.0, -1.0, -1.0])           # Y-up fit space <-> game space


def node_offsets(d):
    """offsets of each node's three matrices (world, local, inverse world)"""
    offs = []; p = 0
    while True:
        rad, idx, nlen, flags = struct.unpack_from('<fIII', d, p + 0x40)
        if nlen > 256 or idx != len(offs):
            break
        q = p + 0x50 + ((nlen + 15) & ~15)
        offs.append(q); p = q + 192
    return offs, p


def move_skeleton(d, nodes, joints):
    """returns (new node section bytes, new world matrices)"""
    offs, end = node_offsets(d)
    out = bytearray(d[:end])
    W = [None] * len(nodes)
    for n in nodes:
        if n.parent < 0:
            w = n.world.copy()
        else:
            w = n.local @ W[n.parent]
        if n.name in joints:
            w = w.copy(); w[3, :3] = np.asarray(joints[n.name]) @ FLIP
        W[n.index] = w
        loc = w @ np.linalg.inv(W[n.parent]) if n.parent >= 0 else n.local
        q = offs[n.index]
        struct.pack_into('<16f', out, q, *w.ravel())
        struct.pack_into('<16f', out, q + 64, *loc.ravel())
        struct.pack_into('<16f', out, q + 128, *np.linalg.inv(w).ravel())
    return bytes(out), W


def strips(F):
    """greedy triangle strips; returns list of vertex-index lists"""
    from collections import defaultdict
    edge = defaultdict(list)
    for t, (a, b, c) in enumerate(F):
        for e in ((a, b), (b, c), (c, a)):
            edge[frozenset(e)].append(t)
    used = np.zeros(len(F), bool)
    out = []
    for t0 in range(len(F)):
        if used[t0]:
            continue
        used[t0] = True
        s = list(F[t0])
        while True:
            cand = [t for t in edge[frozenset(s[-2:])] if not used[t]]
            if not cand:
                break
            t = cand[0]; used[t] = True
            s.append([v for v in F[t] if v not in s[-2:]][0])
        out.append(s)
    return out


def costume(name, target_tris=3000, tex_max=256):
    golfer = sources.SOURCES[name][2]
    d = open(ORIG[golfer] + '.mdl', 'rb').read()
    nodes, p = mdl.read_nodes(d)
    byname = {n.name: n for n in nodes}
    body = byname[BODY[golfer]].index if BODY[golfer] else 1
    parts = sources.normalised(name, rot=sources.ROT.get(name), yaw=180)
    tot = sum(len(q['F']) for q in parts)
    r = min(1.0, target_tris / tot)
    parts = [fit.decimate(q, r, weld_uv=target_tris >= 2000) for q in parts]
    parts, joints = fit.rigid_fit(parts, name, golfer, nodes)
    nodesec, W = move_skeleton(d, nodes, joints)

    # textures: one per distinct source image
    texid, textures = {}, []
    mats = []
    objects = bytearray()
    nobj = 0
    for k, part in enumerate(parts):
        tex = part.get('tex')
        ti = -1
        blend = 5
        if tex is not None:
            key = part.get('texpath') or id(tex)
            if key not in texid:
                img = tex if tex.shape[-1] == 4 else np.dstack([tex, np.full(tex.shape[:2], 255, np.uint8)])
                texid[key] = len(textures); textures.append(mtlwrite.prepare(np.ascontiguousarray(img, np.uint8), tex_max))
            ti = texid[key]
            if (textures[ti][..., 3] < 250).any():
                blend = 25
        ob = object_bytes(part, W, body, alpha=blend == 25, textured=ti >= 0)
        if ob is None:
            continue
        objects += ob; nobj += 1
        mats.append(('%s%02d' % (name[:10], k), ti, blend))
    # morph-name tail copied from the golfer's own model
    _, tail = mesh_tail(d, p)
    out = nodesec + bytes(16) + struct.pack('<I', nobj) + bytes(12) + bytes(objects) + tail
    own_mtl = open(ORIG[golfer] + '.mtl', 'rb').read()
    M, T = mtlwrite.build(textures, mats, own_mtl, mtlwrite.GROUP1[golfer])
    return out, M, T


def mesh_tail(d, p):
    """skip the original objects; return (offset, bytes) of what follows them"""
    nobj = struct.unpack_from('<I', d, p + 16)[0]; q = p + 32
    import vif
    for _ in range(nobj):
        ngrp = struct.unpack_from('<I', d, q)[0]; g = q + 16
        for _ in range(ngrp):
            NVtot = struct.unpack_from('<I', d, g + 36)[0]
            b = g + 64; snv = 0
            while snv < NVtot:
                A, B, nv = struct.unpack_from('<3i', d, b + 52); X = struct.unpack_from('<i', d, b + 76)[0]
                nmorph, _, nchunk = struct.unpack_from('<3B', d, b + 84)
                t = b + 96 + A * 16 + ((nv + 1 + 15) // 16 + (B + 15) // 16 + 2 * B) * 16
                for _ in range(nchunk):
                    code = struct.unpack_from('<I', d, t + 4)[0]; cmd = (code >> 24) & 0x7F; num = (code >> 16) & 0xFF or 256
                    comps, bits = vif.FMT[((cmd >> 2) & 3, cmd & 3)]
                    t = (t + 8 + ((num * comps * bits // 8 + 3) & ~3) + 15) & ~15
                for _ in range(nmorph):
                    t += 16 + struct.unpack_from('<I', d, t)[0] * 16
                if X == -1:
                    t += 16
                snv += nv; b = t
            g = b
        q = g
    return q, d[q:]


def object_bytes(part, W, body, alpha=False, textured=True):
    P = part['P'] @ FLIP                       # game space
    N = part['N'] @ FLIP
    UV = part['UV']
    F = np.asarray(part['F'])
    skin = part['skin']
    if len(F) == 0:
        return None
    # group triangles by bone set (<= 6 bones per group)
    tb = [frozenset(b for v in f for b, _ in skin[v]) for f in F]
    order = sorted(range(len(F)), key=lambda t: sorted(tb[t]))
    groups = []
    cur, bones = [], set()
    for t in order:
        u = bones | tb[t]
        if len(u) > 6 and cur:
            groups.append((cur, sorted(bones))); cur, bones = [], set(); u = set(tb[t])
        cur.append(t); bones = u
    if cur:
        groups.append((cur, sorted(bones)))
    out = bytearray()
    for tris, pal in groups:
        slot = {b: i for i, b in enumerate(pal)}
        inv = {b: np.linalg.inv(W[b]) for b in pal}

        def vert(v, adc, wnd):
            infl = []
            for b, w in skin[v]:
                pl = np.append(P[v], 1.0) @ inv[b]
                nl = N[v] @ W[b][:3, :3].T
                infl.append((slot[b], tuple(pl[:3]), tuple(nl), w))
            s, t = UV[v]
            return {'infl': infl, 'adc': adc, 'uv': (float(s), float(1.0 - t), wnd), 'col': (128, 128, 128, 128)}

        Fg = F[tris]
        src = {frozenset(f): tuple(f) for f in Fg}
        batches = []
        cur = []

        def ent(vs):
            return sum(len(skin[x[0]]) for x in vs)
        for s in strips(Fg):
            seq = []
            for k, v in enumerate(s):
                wnd = 1.0
                if k >= 2:
                    tri = (s[k - 2], s[k - 1], s[k])
                    o = src[frozenset(tri)]
                    wnd = 1.0 if any(tri == o[j:] + o[:j] for j in range(3)) else -1.0
                seq.append((v, wnd))
            k = 0
            while k < len(seq):
                # a strip (re)start needs 3 vertices in this batch
                start = seq[k:k + 3] if k == 0 else [seq[k - 2], seq[k - 1], seq[k]]
                if len(cur) + 3 > MAXV or ent(cur) + ent(start) > MAXV:
                    batches.append(cur); cur = []
                cur += [(start[0][0], True, start[0][1]), (start[1][0], True, start[1][1]), (start[2][0], False, start[2][1])]
                k = k + 3 if k == 0 else k + 1
                while k < len(seq) and len(cur) + 1 <= MAXV and ent(cur) + len(skin[seq[k][0]]) <= MAXV:
                    cur.append((seq[k][0], False, seq[k][1])); k += 1
        if cur:
            batches.append(cur)
        batches = [[vert(v, adc, wnd) for v, adc, wnd in bv] for bv in batches]
        if not batches:
            continue
        datas = [mdlwrite.batch(bv, lambda sl: W[pal[sl]]) for bv in batches]
        Btot = sum(i['B'] for _, i in datas); NV = sum(i['nv'] for _, i in datas)
        flags = 0x700C if alpha else (0x300C if textured else 0x200C)
        hdr = struct.pack('<7I', len(pal), *(list(pal) + [0] * (6 - len(pal))))
        hdr += struct.pack('<9I', len(datas), Btot, NV, body << 16, 0x10000, flags, 0, 0, 0)
        out += hdr + b''.join(b for b, _ in datas)
    ngrp = len(groups)
    return struct.pack('<4I', ngrp, (4057 if alpha else 4080) if textured else 0, 0x20002, 0) + bytes(out)
