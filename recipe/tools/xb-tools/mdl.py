"""Hot Shots Golf Fore! (PS2) .mdl model reader + OBJ exporter.

FORMAT (all little-endian, 16-byte aligned)
-------------------------------------------
Node list (node 0 = scene root "ｼｰﾝ ﾙｰﾄ"), one record per node:
  +00 u32 code      0 = next sibling of an earlier node; n>0 = first child of the
                    previous node, which has n children (root: total size, ignored)
  +04 12 bytes 0
  +10 vec4 bbox min, +20 vec4 bbox max, +30 vec4 centre
  +40 f32 radius, u32 index, u32 namelen (incl. NUL), u32 flags (1 = biped bone,
      0x40000 = skinned mesh node)
  +50 name (Shift-JIS), padded to 16
  then 3 row-major 4x4 matrices (row-vector convention, v' = v @ M):
      M0 = world (bind pose), M1 = local, M2 = (unused here)
  world(child) = local(child) @ world(parent)   (verified to ~1e-8)
Mesh section: 16 zero bytes, u32 nObjects (+12), then nObjects objects:
  object header: u32 nGroups, u32 ?, u32 ?, u32 0     (object i uses material i)
  group:  u32 nBones, u32 bone[6], u32 ?             (2 qwords)
          u32 totalStrips, u32 totalVerts, u16 ?, u16 meshNode, u32 ?
          u32 flags (low 16 = 0x?00C), 12 bytes
          then batches until their vertex counts add up to totalVerts
  batch:  vec4 bbox min, max, centre
          f32 radius, u32 A (VIF qwords), u32 B (strips), u32 nv
          u32 nv, u32 3, u32 ?, s32 X (-1 => batch ends with a 0x80808080 qword)
          u32 ?, u8 nMorph, u8 0, u8 nWeightChunks, u8 ?, 8 bytes
          VIF1 packet (A qwords) uploading to VU1:
             0x35 tag (nv), 0x36 position xyzw f32 (bone-local),
             0x5E normal xyz s16 (/16384) + w: bit15 = no-kick (strip start),
                  (w & 0x7FFF) >> 3 = index into the group's bone list,
             0x86 colour RGBA (V4-8, or constant via STROW/mask),
             0xAE texcoord S,T,Q f32 + w = +-1 (strip winding)
          tail: u8[nv+1] (padded), u8[B] strip starts (padded), 2*B vec4 (edge
                points), nWeightChunks VIF chunks (STCYCL + UNPACK), nMorph morph
                entries (u32 size,n,3,0 + size qwords of VIF deltas dx,dy,dz,vertex),
                [0x80808080 qword if X == -1]
After the objects: u32 count, then morph-target names (u32 len, name).
"""
import sys, os, struct, math, re
import numpy as np
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import vif

class Node:
    pass

def read_nodes(d):
    nodes = []; p = 0
    while True:
        code = struct.unpack_from('<I', d, p)[0]
        rad, idx, nlen, flags = struct.unpack_from('<fIII', d, p + 0x40)
        if nlen > 256 or idx != len(nodes):
            break
        n = Node()
        n.code, n.index, n.flags = code, idx, flags
        n.name = d[p + 0x50:p + 0x50 + nlen].split(b'\0')[0].decode('cp932', 'replace')
        q = p + 0x50 + ((nlen + 15) & ~15)
        n.world, n.local, n.m2 = [np.array(struct.unpack_from('<16f', d, q + 64 * k)).reshape(4, 4) for k in range(3)]
        nodes.append(n); p = q + 192
    # hierarchy from the code field (stack of parents with remaining child counts)
    stack = []
    for i, n in enumerate(nodes):
        if i == 0:
            n.parent = -1; continue
        if n.code > 0:
            n.parent = i - 1; stack.append([i - 1, n.code - 1])
        else:
            while stack and stack[-1][1] == 0:
                stack.pop()
            n.parent = stack[-1][0] if stack else 0
            if stack: stack[-1][1] -= 1
        # nodes whose parent stack is exhausted belong to the root
    return nodes, p

def read_meshes(d, p, nnodes):
    assert d[p:p + 16] == bytes(16), 'mesh section marker'
    nobj = struct.unpack_from('<I', d, p + 16)[0]
    q = p + 32
    objects = []
    for oi in range(nobj):
        ngrp = struct.unpack_from('<I', d, q)[0]
        g = q + 16
        obj = {'groups': []}
        for gi in range(ngrp):
            w = struct.unpack_from('<8I', d, g)
            nb = w[0]
            if not 1 <= nb <= 6:
                raise ValueError('bad group header at %X' % g)
            bones = list(w[1:1 + nb])
            Btot, NVtot, ga, gb = struct.unpack_from('<4I', d, g + 32)
            grp = {'bones': bones, 'mesh_node': ga >> 16, 'batches': []}
            b = g + 64; snv = 0
            while snv < NVtot:
                A, B, nv = struct.unpack_from('<3i', d, b + 52)
                X = struct.unpack_from('<i', d, b + 76)[0]
                nmorph, _, nchunk = struct.unpack_from('<3B', d, b + 84)
                vs = b + 96
                mem, ev, _ = vif.run(d, vs, vs + A * 16)
                # skin entries: position/normal blocks may hold more entries than vertices.
                # An entry with normal.w bit 0x2000 continues into the next entry (same vertex).
                # position.w = bone weight, xyz already multiplied by it; normal also pre-weighted.
                nent = [e[2] for e in ev if e[0] == 'unpack' and e[1] == 0x36]
                nent = nent[0] if nent else nv
                verts = []; e = 0
                for i in range(nv):
                    infl = []; first = None
                    while True:
                        if e >= nent:
                            raise ValueError('skin entries exhausted at batch %X' % b)
                        pos = [vif.f(x) for x in mem[0x36 + e]]
                        nr = mem[0x5E + e]
                        nw = nr[3] & 0xFFFF
                        slot = (nw & 0x1FFF) >> 3
                        if slot >= len(bones):
                            raise ValueError('bone slot %d out of range at batch %X' % (slot, b))
                        infl.append({'bone': bones[slot], 'pos': pos, 'nrm': [vif.s16(x) / 16384.0 for x in nr[:3]], 'entry': e})
                        if first is None: first = nw
                        e += 1
                        if not nw & 0x2000:
                            break
                    col = [c & 0xFF for c in mem.get(0x86 + i, [128] * 4)]
                    uv = [vif.f(x) for x in mem[0xAE + i]]
                    verts.append({'infl': infl, 'adc': bool(first & 0x8000), 'col': col, 'uv': uv,
                                  'bone': infl[0]['bone'], 'pos': infl[0]['pos'], 'nrm': infl[0]['nrm']})
                if e != nent:
                    raise ValueError('batch %X: %d skin entries left over' % (b, nent - e))
                t = vs + A * 16 + ((nv + 1 + 15) // 16 + (B + 15) // 16 + 2 * B) * 16
                for _ in range(nchunk):
                    if struct.unpack_from('<I', d, t)[0] != 0x01000404:
                        raise ValueError('weight chunk expected at %X' % t)
                    code = struct.unpack_from('<I', d, t + 4)[0]
                    cmd = (code >> 24) & 0x7F; num = (code >> 16) & 0xFF or 256
                    comps, bits = vif.FMT[((cmd >> 2) & 3, cmd & 3)]
                    t = (t + 8 + ((num * comps * bits // 8 + 3) & ~3) + 15) & ~15
                morphs = []
                for _ in range(nmorph):
                    sz, n, three, z = struct.unpack_from('<4I', d, t)
                    deltas = []
                    if sz:
                        mm, _, _ = vif.run(d, t + 16, t + 16 + sz * 16)
                        for k in range(n):
                            v = mm[5 + k]
                            deltas.append((v[3], [vif.f(v[0]), vif.f(v[1]), vif.f(v[2])]))
                    morphs.append(deltas)
                    t += 16 + sz * 16
                color = None
                if X == -1:                       # batch ends with its constant RGBA colour
                    color = list(d[t:t + 4])
                    t += 16
                grp['batches'].append({'verts': verts, 'morphs': morphs, 'color': color})
                snv += nv; b = t
            obj['groups'].append(grp)
            g = b
        objects.append(obj); q = g
    # morph names
    names = []
    try:
        cnt = struct.unpack_from('<I', d, q)[0]; r = q + 16
        for _ in range(cnt):
            ln = struct.unpack_from('<I', d, r)[0]
            names.append(d[r + 16:r + 16 + ln].split(b'\0')[0].replace(b'\x01', b' ').decode('cp932', 'replace'))
            r += 16 + ((ln + 15) & ~15)
    except Exception:
        pass
    return objects, names

def read_materials(mtl):
    """MTL: u32 material count at 0; texture section; then the material records at the end:
       +00 f32 RGBA (128 = 1.0), +10 f32 x3, u16 namelen, u16 ?, +20 s16 texture index (-1 none),
       u16 second texture, flags..., +30 name (namelen bytes incl. NUL, padded to 16).
       The record block is located as the unique start that yields exactly `count` records
       ending at EOF with sane colours."""
    cnt = struct.unpack_from('<I', mtl, 0)[0]
    def parse_from(s):
        mats = []; r = s
        for i in range(cnt):
            if r + 48 > len(mtl): return None
            rgba = struct.unpack_from('<4f', mtl, r)
            if not all(0.0 <= c <= 512.0 for c in rgba): return None
            nl = struct.unpack_from('<H', mtl, r + 28)[0]
            if nl > 64: return None
            tex = struct.unpack_from('<h', mtl, r + 32)[0]
            if not -1 <= tex < 256: return None
            raw = mtl[r + 48:r + 48 + nl]
            if nl and (raw[-1:] != b'\0' or b'\0' in raw[:-1]): return None
            name = raw.split(b'\0')[0].decode('cp932', 'replace')
            blend = struct.unpack_from('<H', mtl, r + 30)[0]     # 5 = opaque, 25 = alpha cutout/blend
            mats.append({'name': name or 'mat%d' % i, 'rgba': [c / 128.0 for c in rgba], 'tex': tex, 'blend': blend})
            r += 48 + ((nl + 15) & ~15)
        return mats if r == len(mtl) else None
    for s in range(16, len(mtl) - 47, 16):
        m = parse_from(s)
        if m is not None:
            return m
    raise ValueError('material records not found')

def triangles(verts, flip_rule):
    """strip -> triangles; flip_rule(i, v) True means use (i-1, i-2, i)."""
    tris = []
    for i in range(2, len(verts)):
        if verts[i]['adc']:
            continue
        a, b, c = i - 2, i - 1, i
        if flip_rule(i, verts[i]):
            a, b = b, a
        tris.append((a, b, c))
    return tris

def is_collision_name(n):
    return bool(re.search(r'col(l|i)?$', n.lower()) or '_col' in n.lower() or re.search(r'Col[A-Z]', n)) and n.lower() != 'color'

def is_helper(m):
    """material of an object the game never draws (see build)"""
    name, rgba, untex = m['name'], m['rgba'], m['tex'] < 0
    if name.lower() == 'sankaku': return True
    if untex and is_collision_name(name): return True
    if untex and abs(rgba[0] - 1) < 0.02 and rgba[1] < 0.02 and abs(rgba[2] - 1) < 0.02: return True
    return False

def build(d, mtl=None):
    nodes, p = read_nodes(d)
    objects, morph_names = read_meshes(d, p, len(nodes))
    mats = read_materials(mtl) if mtl else None
    # 'sankaku' (= triangle) objects are single-triangle helper markers from the artists' tool; the game never
    # draws them (on Louise it sits in front of her mouth). Keep the slot so materials stay aligned, drop the mesh.
    # Also dropped: untextured collision hulls (materials like 'h-house_col', 'barrel_coll'; they lie on the real
    # surfaces and z-fight) and untextured magenta (1,0,1) helper triangles. Textured '*Col' terrain layers are
    # the visible collars/fringes and are kept.
    # Most golfers and caddies also have the same marker under another material name (Jak: '21 - Default', others:
    # 'white breath' in Japanese), so on character skeletons any untextured object that is exactly one triangle
    # is dropped too, whatever it is called.
    if mats:
        rig = any(str(n.name).startswith('Bip01') for n in nodes)
        one_tri = lambda o: sum(len(b['verts']) for g in o['groups'] for b in g['batches']) == 3
        for i, m in enumerate(mats):
            if i < len(objects) and (is_helper(m) or (rig and m['tex'] < 0 and one_tri(objects[i]))):
                objects[i] = dict(objects[i]); objects[i]['groups'] = []
    return nodes, objects, morph_names, mats

# The game's space is Y-down. Rotating 180 deg about X (x, -y, -z) gives a right-handed Y-up
# model facing -Z with feet at y=0; verified unmirrored ('Bip01 L Hand' ends up at -X).
YUP = np.array([1.0, -1.0, -1.0])

def world_vertex(nodes, v, yup=True):
    """bind-pose position = sum_i (x,y,z,w)_i @ world(bone_i)  (w = weight, xyz pre-weighted)"""
    p = np.zeros(3); n = np.zeros(3)
    for it in v['infl']:
        M = nodes[it['bone']].world
        p += (np.array(it['pos']) @ M)[:3]
        n += np.array(it['nrm']) @ M[:3, :3]
    ln = np.linalg.norm(n)
    n = n / ln if ln else n
    if yup:
        p = p * YUP; n = n * YUP
    return p, n

def winding_check(nodes, objects):
    """returns agreement of face normals with vertex normals for candidate rules"""
    rules = {
        'uvw<0 flips': lambda i, v: v['uv'][3] < 0,
        'uvw>0 flips': lambda i, v: v['uv'][3] > 0,
        'odd flips': lambda i, v: i % 2 == 1,
        'even flips': lambda i, v: i % 2 == 0,
    }
    score = {k: [0, 0] for k in rules}
    for obj in objects:
        for g in obj['groups']:
            for b in g['batches']:
                wv = [world_vertex(nodes, v) for v in b['verts']]
                for name, rule in rules.items():
                    for a, bb, c in triangles(b['verts'], rule):
                        fn = np.cross(wv[bb][0] - wv[a][0], wv[c][0] - wv[a][0])
                        vn = wv[a][1] + wv[bb][1] + wv[c][1]
                        if np.linalg.norm(fn) < 1e-12: continue
                        score[name][0 if fn @ vn > 0 else 1] += 1
    return {k: v[0] / max(1, sum(v)) for k, v in score.items()}

def export_obj(path, nodes, objects, mats, tex_files, rule):
    base = os.path.splitext(path)[0]
    mtlname = os.path.basename(base) + '.mtl'
    with open(base + '.mtl', 'w', encoding='utf-8') as f:
        for i, obj in enumerate(objects):
            m = mats[i] if mats and i < len(mats) else {'name': 'mat%d' % i, 'rgba': [1, 1, 1, 1], 'tex': -1}
            f.write('newmtl m%02d_%s\nKd %.3f %.3f %.3f\nd %.3f\n' % (i, m['name'], *[min(1, c) for c in m['rgba'][:3]], min(1, m['rgba'][3])))
            if m['tex'] >= 0 and m['tex'] < len(tex_files):
                f.write('map_Kd %s\n' % tex_files[m['tex']])
            f.write('\n')
    vi = 1
    with open(path, 'w', encoding='utf-8') as f:
        f.write('# exported from Hot Shots Golf Fore! .mdl\nmtllib %s\n' % mtlname)
        for i, obj in enumerate(objects):
            m = mats[i] if mats and i < len(mats) else {'name': 'mat%d' % i}
            f.write('o obj%02d_%s\nusemtl m%02d_%s\n' % (i, m['name'], i, m['name']))
            for g in obj['groups']:
                for b in g['batches']:
                    vs = b['verts']
                    for v in vs:
                        p, n = world_vertex(nodes, v)
                        f.write('v %.6f %.6f %.6f\n' % tuple(p))
                        f.write('vn %.5f %.5f %.5f\n' % tuple(n))
                        f.write('vt %.6f %.6f\n' % (v['uv'][0], 1.0 - v['uv'][1]))
                    for a, bb, c in triangles(vs, rule):
                        f.write('f %d/%d/%d %d/%d/%d %d/%d/%d\n' % ((vi + a,) * 3 + (vi + bb,) * 3 + (vi + c,) * 3))
                    vi += len(vs)
    return vi - 1

if __name__ == '__main__':
    d = open(sys.argv[1], 'rb').read()
    nodes, p = read_nodes(d)
    print('%d nodes, mesh section at %X' % (len(nodes), p))
    for n in nodes:
        print('  %2d %-24s parent=%2d flags=%X' % (n.index, n.name, n.parent, n.flags))
    objects, names = read_meshes(d, p, len(nodes))
    nv = sum(len(b['verts']) for o in objects for g in o['groups'] for b in g['batches'])
    print('%d objects, %d vertices, %d morph names' % (len(objects), nv, len(names)))
    print(winding_check(nodes, objects))
