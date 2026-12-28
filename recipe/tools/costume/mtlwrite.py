"""Write a Hot Shots Golf Fore! .MTL (materials + texture descriptors) and .MTI (texture data).

Layout, as read from Jak's and Ratchet's own files (see 03-models/MDL_FORMAT.md, section 4):

  .MTL  u32 material count, 12 zero bytes
        group 0: u32 k, 12 zero bytes, k x 0x50-byte descriptors   (its data is the .MTI)
        group 1: copied verbatim from the golfer's own file: header, one 32x32 4-bit
                 descriptor and its inline data (not referenced by any material; the code
                 may use it, so it is kept)
        material records, one per mesh object (64 bytes each with a 16-byte name)
  .MTI  per texture: 8-bit indices (linear, no swizzle), then a 256 x RGBA CLUT in CSM1
        order (entries 8-15 and 16-23 of each 32 swapped); alpha 0x80 = opaque.

Descriptor: +0 u16 CLUT entries (0x100), +2/+4 used w/h, +6/+8 w/h, +A/+B log2 w/h,
+C psm 0x13 (8-bit), +E 1 when the alpha channel is not fully opaque (checked on all 29
of Jak's and Ratchet's textures), +F extra mip levels (0), +10 u32 byte count, u16 w, u16 h.

Material record: +00 f32 RGBA (128 = 1.0), +10 f32 x3 (lighting terms, copied from Jak's
'skin'), u16 name length incl. NUL, u16 blend (5 opaque, 25 alpha), +20 s16 texture,
u16 0xFFFF, 4 flag bytes (0), 8 zero bytes, +30 name padded to 16.
"""
import struct
import numpy as np
from PIL import Image


def _csm1(pal):
    idx = np.arange(256); b = idx & ~0x1F; r = idx & 0x1F
    r = np.where((r >= 8) & (r < 16), r + 8, np.where((r >= 16) & (r < 24), r - 8, r))
    return pal[b | r]


def _pow2(n, lo=8, hi=256):
    p = lo
    while p < n and p < hi:
        p *= 2
    return p


def prepare(img, max_size=256):
    """RGBA uint8 array -> power-of-two RGBA array no larger than max_size."""
    h, w = img.shape[:2]
    W, H = min(_pow2(w, 8, 1024), max_size), min(_pow2(h, 8, 1024), max_size)
    if (W, H) != (w, h):
        img = np.asarray(Image.fromarray(img, 'RGBA').resize((W, H), Image.LANCZOS))
    return img


def encode(img):
    """RGBA uint8 (h, w, 4) -> (indices bytes, CLUT bytes, has_alpha)."""
    h, w = img.shape[:2]
    a = img[..., 3]
    has_alpha = bool((a < 250).any())
    im = Image.fromarray(img, 'RGBA')
    q = im.quantize(256, method=Image.FASTOCTREE if has_alpha else Image.MEDIANCUT, dither=Image.NONE) \
        if has_alpha else im.convert('RGB').quantize(256, method=Image.MEDIANCUT, dither=Image.NONE)
    ix = np.asarray(q, np.uint8)
    pal = np.zeros((256, 4), np.uint8)
    p = np.array(q.getpalette()[:768], np.uint8).reshape(-1, 3)
    pal[:len(p), :3] = p
    if has_alpha:
        # alpha per palette entry = mean source alpha of its pixels
        for k in np.unique(ix):
            pal[k, 3] = int(a[ix == k].mean())
    else:
        pal[:, 3] = 255
    pal[:, 3] = (pal[:, 3].astype(np.uint16) * 128 + 127) // 255
    return ix.tobytes(), _csm1(pal).tobytes(), has_alpha


def descriptor(w, h, has_alpha):
    d = bytearray(0x50)
    struct.pack_into('<5H', d, 0, 0x100, w, h, w, h)
    d[0xA] = w.bit_length() - 1; d[0xB] = h.bit_length() - 1
    d[0xC] = 0x13; d[0xE] = 1 if has_alpha else 0; d[0xF] = 0
    struct.pack_into('<IHH', d, 0x10, w * h, w, h)
    return bytes(d)


def material(name, tex, blend=5, rgba=(128.0, 128.0, 128.0, 128.0), terms=(0.1, 0.1, 0.0)):
    nm = name.encode('ascii')[:15] + b'\0'
    r = bytearray(struct.pack('<4f', *rgba) + struct.pack('<3f', *terms))
    r += struct.pack('<HH', len(nm), blend)
    r += struct.pack('<hH4B', tex, 0xFFFF, 0, 0, 0, 0) + bytes(8)
    r += nm + bytes((-len(nm)) % 16)
    return bytes(r)


def build(textures, materials, own_mtl, group1_span):
    """textures: list of RGBA arrays (power-of-two); materials: list of (name, tex index or -1,
    blend); own_mtl: the golfer's original .mtl bytes; group1_span: (start, end) of its group 1
    header + descriptor + inline data. Returns (mtl bytes, mti bytes)."""
    descs, mti = [], bytearray()
    for img in textures:
        h, w = img.shape[:2]
        px, clut, al = encode(img)
        descs.append(descriptor(w, h, al))
        mti += px + bytes((-len(px)) % 16) + clut
    mtl = bytearray(struct.pack('<I', len(materials)) + bytes(12))
    mtl += struct.pack('<I', len(textures)) + bytes(12) + b''.join(descs)
    mtl += own_mtl[group1_span[0]:group1_span[1]]
    for nm, tex, blend in materials:
        mtl += material(nm, tex, blend)
    return bytes(mtl), bytes(mti)


# group 1 spans in the golfers' own .mtl files (header + descriptor + inline 32x32 4-bit data)
GROUP1 = {23: (0x7f0, 0xaa0), 22: (0x160, 0x410)}
