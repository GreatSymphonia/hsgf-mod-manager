"""Fit a source model onto a golfer's skeleton (Jak or Ratchet) and skin it.

Method
  1. The source is normalised (sources.normalised: Y up, facing -Z, target height).
  2. Each part is welded on (position, uv), decimated with fast_simplification, and its
     texture coordinates are re-projected from the closest point of the original part.
  3. Joint landmarks were read by hand from grid renders (landmark_view.py). Each source
     segment (joint a -> joint b) maps to a target segment taken from the golfer's bind pose.
     A vertex is assigned to nearby segments with soft weights (distance to the segment);
     its position relative to the segment is rotated onto the target segment direction and
     stretched along it. This turns A-poses into the T-pose of the game's skeletons and
     moves every joint onto the target joint.
  4. The same weights become the skin weights (at most 2 bones per vertex).

Coordinates: Y up, model faces -Z, the character's left is -X. Game space is (x, -y, -z).
"""
import numpy as np
from scipy.spatial import cKDTree
import fast_simplification

# ---------------------------------------------------------------- landmarks (source)
# symmetric models: right side given with +x, mirrored for the left side

def _sym(c, arm, leg):
    lm = dict(c)
    for side, sx in (('R', 1.0), ('L', -1.0)):
        for k, (x, y, z) in arm.items():
            lm[side + k] = (sx * x, y, z)
        for k, (x, y, z) in leg.items():
            lm[side + k] = (sx * x, y, z)
    return lm

GUARD = _sym({'PEL': (0, 0.90, 0), 'CHEST': (0, 1.20, 0), 'NECK': (0, 1.46, -0.06), 'HEAD': (0, 1.56, -0.10), 'TOP': (0, 1.84, -0.10)},
             {'CLV': (0.10, 1.40, 0), 'SH': (0.40, 1.36, 0), 'EL': (0.61, 0.98, 0), 'WR': (0.72, 0.62, 0), 'TIP': (0.74, 0.47, 0)},
             {'HIP': (0.12, 0.86, 0), 'KN': (0.15, 0.47, 0), 'AN': (0.17, 0.12, 0.02), 'TOE': (0.17, 0.03, -0.13), 'TT': (0.17, 0.02, -0.30)})

LANDMARKS = {
    'freedom': GUARD, 'elite': GUARD, 'krimzon': GUARD,
    'jak1': _sym({'PEL': (0, 0.74, 0), 'CHEST': (0, 0.98, 0), 'NECK': (0, 1.12, 0), 'HEAD': (0, 1.20, 0), 'TOP': (0, 1.84, 0)},
                 {'CLV': (0.05, 1.08, 0), 'SH': (0.15, 1.06, 0), 'EL': (0.43, 1.05, 0), 'WR': (0.72, 1.02, 0), 'TIP': (1.00, 1.00, 0)},
                 {'HIP': (0.08, 0.72, 0), 'KN': (0.08, 0.38, 0), 'AN': (0.09, 0.09, 0.02), 'TOE': (0.09, 0.03, -0.12), 'TT': (0.09, 0.02, -0.26)}),
    'torn': _sym({'PEL': (0, 0.88, 0), 'CHEST': (0, 1.20, 0), 'NECK': (0, 1.42, 0), 'HEAD': (0, 1.50, 0), 'TOP': (0, 1.84, 0)},
                 {'CLV': (0.05, 1.40, 0), 'SH': (0.15, 1.38, 0), 'EL': (0.50, 1.38, 0), 'WR': (0.85, 1.38, 0), 'TIP': (1.08, 1.38, 0)},
                 {'HIP': (0.08, 0.85, 0), 'KN': (0.08, 0.48, 0), 'AN': (0.09, 0.09, 0.02), 'TOE': (0.09, 0.03, -0.10), 'TT': (0.09, 0.02, -0.22)}),
    'tux': dict(_sym({'PEL': (0, 0.48, 0), 'CHEST': (0, 0.80, 0), 'NECK': (0, 0.98, 0), 'HEAD': (0, 1.06, 0), 'TOP': (0, 1.50, 0)},
                     {'CLV': (0.05, 0.97, 0), 'SH': (0.13, 0.97, 0), 'EL': (0.45, 0.97, 0), 'WR': (0.78, 0.97, 0), 'TIP': (0.96, 0.97, 0)},
                     {'HIP': (0.06, 0.45, 0), 'KN': (0.06, 0.25, 0), 'AN': (0.07, 0.07, 0.02), 'TOE': (0.07, 0.03, -0.12), 'TT': (0.07, 0.02, -0.28)}),
                **{'TAIL0': (0, 0.47, 0.06), 'TAIL1': (0, 0.47, 0.55)}),
    # Klaww: hunched boss; his right arm (+x) ends in a giant cannon that hangs to the ground
    'klaww': {'PEL': (0, 0.78, 0), 'CHEST': (0, 1.20, 0), 'NECK': (0, 1.48, -0.05), 'HEAD': (0, 1.58, -0.08), 'TOP': (0, 1.84, -0.08),
              'RCLV': (0.15, 1.35, 0), 'RSH': (0.55, 1.30, 0), 'REL': (0.85, 1.05, 0), 'RWR': (0.90, 0.55, 0), 'RTIP': (0.95, 0.20, 0),
              'LCLV': (-0.15, 1.30, 0), 'LSH': (-0.55, 1.20, 0), 'LEL': (-0.72, 0.92, 0), 'LWR': (-0.90, 0.60, 0), 'LTIP': (-1.00, 0.35, 0),
              'RHIP': (0.12, 0.72, 0), 'RKN': (0.15, 0.38, 0), 'RAN': (0.17, 0.10, 0.02), 'RTOE': (0.17, 0.03, -0.13), 'RTT': (0.17, 0.02, -0.28),
              'LHIP': (-0.12, 0.72, 0), 'LKN': (-0.15, 0.38, 0), 'LAN': (-0.17, 0.10, 0.02), 'LTOE': (-0.17, 0.03, -0.13), 'LTT': (-0.17, 0.02, -0.28)},
}

# ---------------------------------------------------------------- segments
# (source joint a, source joint b, target node a, target node b, skin bone)
def segments(golfer):
    neck = 'Bip01 Neck' if golfer == 23 else 'Bip01 首'
    segs = [('PEL', 'CHEST', 'Bip01 Pelvis', 'Bip01 Spine2', 'Bip01 Spine1'),
            ('CHEST', 'NECK', 'Bip01 Spine2', neck, 'Bip01 Spine2'),
            ('NECK', 'HEAD', neck, 'Bip01 Head', neck),
            ('HEAD', 'TOP', 'Bip01 Head', 'Bip01 HeadNub', 'Bip01 Head')]
    for s in 'LR':
        segs += [(s + 'CLV', s + 'SH', 'Bip01 %s Clavicle' % s, 'Bip01 %s UpperArm' % s, 'Bip01 %s Clavicle' % s),
                 (s + 'SH', s + 'EL', 'Bip01 %s UpperArm' % s, 'Bip01 %s Forearm' % s, 'Bip01 %s UpperArm' % s),
                 (s + 'EL', s + 'WR', 'Bip01 %s Forearm' % s, 'Bip01 %s Hand' % s, 'Bip01 %s Forearm' % s),
                 (s + 'WR', s + 'TIP', 'Bip01 %s Hand' % s, 'Bip01 %s Finger2Nub' % s, 'Bip01 %s Hand' % s),
                 (s + 'HIP', s + 'KN', 'Bip01 %s Thigh' % s, 'Bip01 %s Calf' % s, 'Bip01 %s Thigh' % s),
                 (s + 'KN', s + 'AN', 'Bip01 %s Calf' % s, 'Bip01 %s Foot' % s, 'Bip01 %s Calf' % s),
                 (s + 'AN', s + 'TOE', 'Bip01 %s Foot' % s, 'Bip01 %s Toe0' % s, 'Bip01 %s Foot' % s),
                 (s + 'TOE', s + 'TT', 'Bip01 %s Toe0' % s, 'Bip01 %s Toe0Nub' % s, 'Bip01 %s Toe0' % s)]
    if golfer == 22:
        segs.append(('TAIL0', 'TAIL1', 'Bip01 Tail', 'Bip01 Tail4', 'Bip01 Tail1'))
    return segs


def _seg_dist(P, a, b):
    d = b - a
    t = np.clip(((P - a) @ d) / (d @ d), 0, 1)
    return np.linalg.norm(P - (a + t[:, None] * d), axis=1), t


def _rot(u, v):
    """minimal rotation (row-vector convention: x @ R) taking unit u onto unit v"""
    u = u / np.linalg.norm(u); v = v / np.linalg.norm(v)
    c = u @ v; w = np.cross(u, v); s = np.linalg.norm(w)
    if s < 1e-9:
        return np.eye(3) if c > 0 else -np.eye(3)
    k = w / s
    K = np.array([[0, -k[2], k[1]], [k[2], 0, -k[0]], [-k[1], k[0], 0]])
    R = np.eye(3) + s * K + (1 - c) * K @ K      # column convention: v = R u
    return R.T


# ---------------------------------------------------------------- decimation
def decimate(part, ratio, weld_uv=True):
    P, UV, F = part['P'], part['UV'], part['F']
    if len(F) < 40 or ratio >= 0.999:
        return part
    # weld on position + uv so texture seams stay borders
    key = np.round(np.hstack([P * 1e4, UV * 1e4]) if weld_uv else P * 1e4).astype(np.int64)
    uk, inv = np.unique(key, axis=0, return_inverse=True)
    inv = inv.reshape(-1)
    Pw = np.zeros((len(uk), 3)); Pw[inv] = P
    Fw = inv[F]
    Fw = Fw[(Fw[:, 0] != Fw[:, 1]) & (Fw[:, 1] != Fw[:, 2]) & (Fw[:, 0] != Fw[:, 2])]
    if len(Fw) < 40:
        return part
    P2, F2 = fast_simplification.simplify(Pw.astype(np.float32), Fw.astype(np.int64), 1 - ratio, agg=5)
    P2 = np.asarray(P2, float)
    # re-project texture coordinates and normals from the original surface
    UV2, N2 = _project(P2, P, UV, part['N'], F)
    return dict(part, P=P2, UV=UV2, N=N2, F=np.asarray(F2))


def _project(Q, P, UV, N, F):
    cen = P[F].mean(1)
    tree = cKDTree(cen)
    _, cand = tree.query(Q, k=min(8, len(F)))
    cand = np.atleast_2d(cand)
    best = np.full(len(Q), np.inf); buv = np.zeros((len(Q), 2)); bn = np.zeros((len(Q), 3))
    for j in range(cand.shape[1]):
        f = F[cand[:, j]]
        a, b, c = P[f[:, 0]], P[f[:, 1]], P[f[:, 2]]
        w = _closest_bary(Q, a, b, c)
        X = w[:, :1] * a + w[:, 1:2] * b + w[:, 2:] * c
        dist = np.linalg.norm(Q - X, axis=1)
        m = dist < best
        best[m] = dist[m]
        uv = w[:, :1] * UV[f[:, 0]] + w[:, 1:2] * UV[f[:, 1]] + w[:, 2:] * UV[f[:, 2]]
        nn = w[:, :1] * N[f[:, 0]] + w[:, 1:2] * N[f[:, 1]] + w[:, 2:] * N[f[:, 2]]
        buv[m] = uv[m]; bn[m] = nn[m]
    bn /= np.linalg.norm(bn, axis=1, keepdims=True) + 1e-12
    return buv, bn


def _closest_bary(p, a, b, c):
    """barycentric coordinates of the closest point on each triangle (clamped)"""
    ab, ac, ap = b - a, c - a, p - a
    d00 = (ab * ab).sum(1); d01 = (ab * ac).sum(1); d11 = (ac * ac).sum(1)
    d20 = (ap * ab).sum(1); d21 = (ap * ac).sum(1)
    den = d00 * d11 - d01 * d01 + 1e-20
    v = (d11 * d20 - d01 * d21) / den; w = (d00 * d21 - d01 * d20) / den
    u = 1 - v - w
    W = np.stack([u, v, w], 1)
    W = np.clip(W, 0, None)
    W /= W.sum(1, keepdims=True) + 1e-20
    return W


# ---------------------------------------------------------------- rigid fit + skin
ARM = ('SH', 'EL', 'WR', 'TIP')


def rigid_fit(parts, name, golfer, nodes, sigma=0.035):
    """Keep the source model's shape. The model is already scaled uniformly to the target
    height (sources.normalised). Torso, head and legs stay where they are; each arm is
    turned rigidly, segment by segment, about its own source joints so that it points the
    way the target skeleton's arm points (A-pose -> the target's bind pose). No segment is
    stretched. Returns (parts with P, N and 'skin', joints) where joints maps target node
    names to the joint positions of the fitted model (Y up), so the skeleton can be moved
    onto the model if the animations carry only rotations."""
    lm = {k: np.array(v, float) for k, v in LANDMARKS[name].items()}
    byname = {n.name: n for n in nodes}

    def tpos(nm):
        t = byname[nm].world[3, :3]
        return np.array([t[0], -t[1], -t[2]])
    segs = segments(golfer)
    # per segment: rotation R, source pivot, new pivot (row vectors: q = (p - piv) @ R + new)
    xf = []
    newj = dict(lm)
    tgt_dir = {}
    for a, b, ta, tb, bone in segs:
        tgt_dir[(a, b)] = tpos(tb) - tpos(ta)
    rot = {}
    for s in 'LR':
        new = lm[s + 'SH'].copy()
        newj[s + 'SH'] = new
        for j0, j1 in zip(ARM[:-1], ARM[1:]):
            R = _rot(lm[s + j1] - lm[s + j0], tgt_dir[(s + j0, s + j1)])
            rot[s + j0] = (R, lm[s + j0], newj[s + j0])
            newj[s + j1] = (lm[s + j1] - lm[s + j0]) @ R + newj[s + j0]
    for a, b, ta, tb, bone in segs:
        if a in rot:
            xf.append(rot[a] + (byname[bone].index,))
        else:
            xf.append((np.eye(3), lm[a], lm[a], byname[bone].index))
    out = []
    for p in parts:
        P = p['P']
        D = np.stack([_seg_dist(P, lm[a], lm[b])[0] for a, b, *_ in segs], 1)
        # arm segments only claim vertices outside the shoulder line of their side
        # and nothing above the head joint follows an arm (Ratchet's ears reach past his shoulders)
        for j, (a, b, ta, tb, bone) in enumerate(segs):
            if a[0] in 'LR' and a[1:] in ('CLV', 'SH', 'EL', 'WR'):
                D[P[:, 1] > lm['HEAD'][1], j] = np.inf
            if a[0] in 'LR' and a[1:] in ('SH', 'EL', 'WR'):
                side = a[0]
                lim = (abs(lm[side + 'CLV'][0]) + abs(lm[side + 'SH'][0])) / 2
                sx = -1 if side == 'L' else 1
                D[P[:, 0] * sx < lim, j] = np.inf
        dmin = D.min(1, keepdims=True)
        W = np.exp(-np.minimum(D - dmin, 50) / sigma)
        W[D - dmin > 4 * sigma] = 0
        order = np.argsort(-W, axis=1)
        keep = np.zeros_like(W, bool)
        rows = np.arange(len(P))
        keep[rows, order[:, 0]] = True; keep[rows, order[:, 1]] = True
        W = np.where(keep, W, 0)
        W /= W.sum(1, keepdims=True)
        newP = np.zeros_like(P); newN = np.zeros_like(P)
        for j, (R, piv, npiv, bi) in enumerate(xf):
            m = W[:, j] > 0
            if not m.any():
                continue
            newP[m] += W[m, j:j + 1] * ((P[m] - piv) @ R + npiv)
            newN[m] += W[m, j:j + 1] * (p['N'][m] @ R)
        newN /= np.linalg.norm(newN, axis=1, keepdims=True) + 1e-12
        skin = []
        for i in range(len(P)):
            js = np.nonzero(W[i] > 0.02)[0]
            ws = W[i, js] / W[i, js].sum()
            skin.append([(xf[j][3], float(w)) for j, w in zip(js, ws)])
        out.append(dict(p, P=newP, N=newN, skin=skin))
    joints = {}
    for a, b, ta, tb, bone in segs:
        joints.setdefault(ta, newj[a]); joints.setdefault(tb, newj[b])
    return out, joints
