"""Mesh loading and preview rendering for the costume pipeline.

A mesh is a list of parts; each part is a dict:
  name   material name
  tex    RGBA uint8 image (H, W, 4) or None
  kd     diffuse colour (r, g, b) in 0..1
  P      (n, 3) float positions (model units, Y up)
  UV     (n, 2) float texture coordinates (OpenGL convention, v up)
  N      (n, 3) float normals
  F      (m, 3) int triangles indexing P/UV/N of this part
Vertices are unwelded per part (one entry per distinct position/uv/normal triple).
"""
import os, math
import numpy as np
from PIL import Image


def read_image(path):
    return np.asarray(Image.open(path).convert('RGBA'))


def _face_normals(P, F):
    n = np.cross(P[F[:, 1]] - P[F[:, 0]], P[F[:, 2]] - P[F[:, 0]])
    return n / (np.linalg.norm(n, axis=1, keepdims=True) + 1e-12)


def smooth_normals(P, F):
    acc = np.zeros_like(P)
    fn = np.cross(P[F[:, 1]] - P[F[:, 0]], P[F[:, 2]] - P[F[:, 0]])
    for k in range(3):
        np.add.at(acc, F[:, k], fn)
    return acc / (np.linalg.norm(acc, axis=1, keepdims=True) + 1e-12)


def load_obj(path, skip_materials=()):
    base = os.path.dirname(path)
    V, T, N = [], [], []
    mats, order = {}, []
    groups = {}          # material -> list of corner triples
    cur = None
    for line in open(path, encoding='utf-8', errors='replace'):
        s = line.split()
        if not s:
            continue
        if s[0] == 'mtllib':
            m = None
            for l2 in open(os.path.join(base, ' '.join(s[1:])), encoding='utf-8', errors='replace'):
                t = l2.split()
                if not t:
                    continue
                if t[0] == 'newmtl':
                    m = t[1]; mats[m] = {'kd': (1, 1, 1), 'tex': None, 'texpath': None}
                elif t[0] == 'Kd' and m:
                    mats[m]['kd'] = tuple(map(float, t[1:4]))
                elif t[0] == 'map_Kd' and m:
                    p = os.path.join(base, ' '.join(t[1:]))
                    if os.path.exists(p):
                        mats[m]['texpath'] = p
        elif s[0] == 'v':
            V.append([float(x) for x in s[1:4]])
        elif s[0] == 'vt':
            T.append([float(x) for x in s[1:3]])
        elif s[0] == 'vn':
            N.append([float(x) for x in s[1:4]])
        elif s[0] == 'usemtl':
            cur = s[1]
            if cur not in groups:
                groups[cur] = []; order.append(cur)
        elif s[0] == 'f':
            cs = []
            for c in s[1:]:
                k = c.split('/')
                vi = int(k[0]); ti = int(k[1]) if len(k) > 1 and k[1] else 0
                ni = int(k[2]) if len(k) > 2 and k[2] else 0
                cs.append((vi - 1 if vi > 0 else len(V) + vi, ti - 1 if ti > 0 else (len(T) + ti if ti else -1),
                           ni - 1 if ni > 0 else (len(N) + ni if ni else -1)))
            if cur is None:
                cur = '_default'; groups[cur] = []; order.append(cur)
            for i in range(1, len(cs) - 1):
                groups[cur].append((cs[0], cs[i], cs[i + 1]))
    V = np.array(V, float); T = np.array(T, float) if T else np.zeros((1, 2)); N = np.array(N, float) if N else None
    parts = []
    for m in order:
        if m in skip_materials or not groups[m]:
            continue
        corners = np.array(groups[m]).reshape(-1, 3)
        key, inv = np.unique(corners, axis=0, return_inverse=True)
        inv = inv.reshape(-1)
        P = V[key[:, 0]]
        UV = np.where(key[:, 1:2] >= 0, T[np.maximum(key[:, 1], 0)], 0.0)
        F = inv.reshape(-1, 3)
        if N is not None and (key[:, 2] >= 0).all():
            NN = N[key[:, 2]]
        else:
            NN = smooth_normals(P, F)
        mt = mats.get(m, {'kd': (1, 1, 1), 'texpath': None})
        parts.append({'name': m, 'kd': mt['kd'], 'texpath': mt.get('texpath'),
                      'tex': read_image(mt['texpath']) if mt.get('texpath') else None,
                      'P': P, 'UV': UV, 'N': NN, 'F': F})
    return parts


def load_dae(path):
    """Static geometry from a Collada file (bind shape, scene transforms applied)."""
    import collada
    base = os.path.dirname(path)
    d = collada.Collada(path, ignore=[collada.common.DaeUnsupportedError, collada.common.DaeBrokenRefError])
    parts = []
    bound = list(d.scene.objects('geometry'))
    if bound:
        for geom in bound:
            for prim in geom.primitives():
                parts.append(_dae_part(prim.triangleset() if hasattr(prim, 'triangleset') else prim, base))
    else:   # skinned file: use the unbound geometry (bind shape)
        for geom in d.geometries:
            for prim in geom.primitives:
                tri = prim.triangleset() if hasattr(prim, 'triangleset') else prim
                tri.material = d.materials[tri.material] if isinstance(tri.material, str) and tri.material in d.materials else _find_mat(d, tri.material)
                parts.append(_dae_part(tri, base))
    return parts


def _find_mat(d, symbol):
    for node in d.scene.nodes if d.scene else []:
        for n in node.iter():
            if hasattr(n, 'materials'):
                for mn in n.materials:
                    if mn.symbol == symbol:
                        return mn.target
    for m in d.materials:
        if m.id == symbol or m.name == symbol:
            return m
    return None


def _dae_part(tri, base):
    vi = tri.vertex_index.reshape(-1, 3)
    P0 = tri.vertex
    ti = tri.texcoord_indexset[0].reshape(-1, 3) if len(tri.texcoord_indexset) else None
    ni = tri.normal_index.reshape(-1, 3) if tri.normal is not None else None
    corners = np.stack([vi, ti if ti is not None else np.zeros_like(vi), ni if ni is not None else np.zeros_like(vi)], -1).reshape(-1, 3)
    key, inv = np.unique(corners, axis=0, return_inverse=True)
    P = P0[key[:, 0]]
    UV = tri.texcoordset[0][key[:, 1]] if ti is not None else np.zeros((len(key), 2))
    F = inv.reshape(-1, 3)
    NN = tri.normal[key[:, 2]] if ni is not None else smooth_normals(P, F)
    name, texpath, kd = 'mat', None, (1, 1, 1)
    mat = tri.material
    if mat is not None:
        name = mat.id
        eff = mat.effect
        if hasattr(eff.diffuse, 'sampler'):
            img = eff.diffuse.sampler.surface.image
            p = os.path.join(base, os.path.basename(img.path))
            if os.path.exists(p):
                texpath = p
        elif isinstance(eff.diffuse, tuple):
            kd = tuple(eff.diffuse[:3])
    return {'name': name, 'kd': kd, 'texpath': texpath, 'tex': read_image(texpath) if texpath else None,
            'P': np.asarray(P, float), 'UV': np.asarray(UV, float), 'N': np.asarray(NN, float), 'F': F}


def bbox(parts):
    allp = np.concatenate([p['P'] for p in parts])
    return allp.min(0), allp.max(0)


def render(parts, yaw=0.0, W=360, H=520, center=None, size=None, pitch=0.0, bg=(40, 44, 52)):
    """Textured z-buffer render, orthographic, Y up."""
    lo, hi = bbox(parts)
    c = (lo + hi) / 2 if center is None else np.asarray(center)
    sz = (hi - lo).max() if size is None else size
    a, b = math.radians(yaw), math.radians(pitch)
    Ry = np.array([[math.cos(a), 0, math.sin(a)], [0, 1, 0], [-math.sin(a), 0, math.cos(a)]])
    Rx = np.array([[1, 0, 0], [0, math.cos(b), -math.sin(b)], [0, math.sin(b), math.cos(b)]])
    R = Rx @ Ry
    s = 0.92 * min(W, H) / sz
    zb = np.full((H, W), -1e18)
    img = np.zeros((H, W, 4)); img[..., :3] = bg; img[..., 3] = 0
    L = np.array([0.35, 0.6, 0.72]); L /= np.linalg.norm(L)
    for part in parts:
        P = (part['P'] - c) @ R.T
        X = W / 2 + P[:, 0] * s; Y = H / 2 - P[:, 1] * s; Z = P[:, 2]
        Nn = part['N'] @ R.T
        tex = part['tex']; UV = part['UV']
        for f in part['F']:
            x, y, z = X[f], Y[f], Z[f]
            den = (y[1] - y[2]) * (x[0] - x[2]) + (x[2] - x[1]) * (y[0] - y[2])
            if abs(den) < 1e-12:
                continue
            x0, x1 = int(max(0, math.floor(x.min()))), int(min(W - 1, math.ceil(x.max())))
            y0, y1 = int(max(0, math.floor(y.min()))), int(min(H - 1, math.ceil(y.max())))
            if x0 > x1 or y0 > y1:
                continue
            gx, gy = np.meshgrid(np.arange(x0, x1 + 1) + 0.5, np.arange(y0, y1 + 1) + 0.5)
            w0 = ((y[1] - y[2]) * (gx - x[2]) + (x[2] - x[1]) * (gy - y[2])) / den
            w1 = ((y[2] - y[0]) * (gx - x[2]) + (x[0] - x[2]) * (gy - y[2])) / den
            w2 = 1 - w0 - w1
            inside = (w0 >= 0) & (w1 >= 0) & (w2 >= 0)
            if not inside.any():
                continue
            zz = w0 * z[0] + w1 * z[1] + w2 * z[2]
            sub = zb[y0:y1 + 1, x0:x1 + 1]
            if tex is not None:
                th, tw = tex.shape[:2]
                u = w0 * UV[f[0], 0] + w1 * UV[f[1], 0] + w2 * UV[f[2], 0]
                v = w0 * UV[f[0], 1] + w1 * UV[f[1], 1] + w2 * UV[f[2], 1]
                tx = np.floor(u * tw).astype(int) % tw; ty = np.floor((1 - v) * th).astype(int) % th
                col = tex[ty, tx].astype(float)
            else:
                col = np.ones(gx.shape + (4,)) * np.array(list(part['kd']) + [1]) * 255
            upd = inside & (zz > sub) & (col[..., 3] > 40)
            if not upd.any():
                continue
            n = w0[..., None] * Nn[f[0]] + w1[..., None] * Nn[f[1]] + w2[..., None] * Nn[f[2]]
            n /= np.linalg.norm(n, axis=-1, keepdims=True) + 1e-9
            shade = 0.4 + 0.6 * np.clip(np.abs(n @ L), 0, 1)
            sub[upd] = zz[upd]
            reg = img[y0:y1 + 1, x0:x1 + 1]
            rgb = col[..., :3] * shade[..., None]
            reg[upd, :3] = rgb[upd]; reg[upd, 3] = 255
    return np.clip(img, 0, 255).astype(np.uint8)


def sheet(images, path):
    h = max(i.shape[0] for i in images)
    out = np.concatenate([np.pad(i, ((0, h - i.shape[0]), (0, 0), (0, 0))) for i in images], 1)
    Image.fromarray(out).save(path)
