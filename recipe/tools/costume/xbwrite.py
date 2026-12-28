"""Rewrite a Hot Shots Golf Fore! 'xe' (.XB) archive with new file contents.

Layout (see docs/analysis/formats/xb-container.md and tools/xb-tools/xe.py):
  'xe\\0\\1', u32 n, n x (u32 size, u32 type << 28 | offset / 4), u32 table_usize, u32 table_csize
  name table (LZ-compressed on the disc): n x (u8 namelen, u8 hash, name, NUL)
  files: 4-byte aligned blobs (u32 usize, u32 csize, payload); offset points at the blob

The name table is kept byte for byte and only the file data is replaced. Every file is
LZ-compressed with lzpack (csize = 8 + compressed length) and marked type 2 in the header.
The type nibble picks the decoder (SYSTEM sub_234a00): 0 = Huffman then LZ, 1 = Huffman
only, 2 = LZ only, 3 = raw copy. Keeping type 0 on other data makes the game decode garbage
and hang on "Now Loading" (2026-12-08 test).
"""
import struct, os, sys

sys.path.insert(0, os.path.join(os.path.dirname(os.path.abspath(__file__)), '..', 'xb-tools'))
import xe
import lzpack
import huffpack
import lzopt


def name_hash(name):
    """one-byte name hash (SYSTEM sub_234750): rotate left by one, xor the next byte"""
    h = 0
    for c in name.encode('latin-1'):
        h = (((h << 1) | (h >> 7)) & 0xFF) ^ c
    return h


def rewrite(orig_path, replace, add=(), keep_packed=False, squeeze=False):
    """orig_path: original archive; replace: {name: bytes}; add: [(name, bytes)] appended
    (names use backslashes). Returns new archive bytes.
    keep_packed: copy the files that are not replaced as they are packed on the disc and
    Huffman-code the new ones (type 0, as Sony does), so the archive stays near its original
    size. Load buffers are tight: MnG4's MENU21.XB fails to load when 15 KB larger. If the
    result is still larger than the original, it is made again with `squeeze`: files that
    are not replaced are repacked too where that is smaller."""
    src = open(orig_path, 'rb').read()
    n = struct.unpack_from('<I', src, 4)[0]
    tu, tc = struct.unpack_from('<II', src, 8 + 8 * n)
    head0 = 8 + 8 * n + 8
    table = src[head0:head0 + (tc - 8 if tc else tu)]
    files = xe.parse(orig_path)
    assert len(files) == n
    packed = {}
    if keep_packed:
        ent = [struct.unpack_from('<II', src, 8 + 8 * i) for i in range(n)]
        offs0 = [(v & 0x0FFFFFFF) * 4 for _, v in ent]
        stops = sorted(set(offs0)) + [len(src)]
        for i, ((nm, _), (size, v)) in enumerate(zip(files, ent)):
            if nm not in replace:
                packed[i] = size, v >> 28, src[offs0[i]:stops[stops.index(offs0[i]) + 1]]
    if add:
        raw = xe.lz(src, head0, tu)[0] if tc else table
        for nm, _ in add:
            b = nm.encode('latin-1')
            raw += bytes((len(b), name_hash(nm))) + b + b'\0'
        files = files + list(add)
        n = len(files)
        tu = len(raw)
        table = lzpack.compress(raw)
        tc = len(table) + 8
    head = 8 + 8 * n + 8
    unknown = set(replace) - {nm for nm, _ in files}
    if unknown:
        raise KeyError('names not in archive: %s' % sorted(unknown))
    p = head + len(table)
    body = bytearray()
    sizes, offs, types = [], [], []
    for i, (nm, data) in enumerate(files):
        data = replace.get(nm, data)
        p = (p + 3) & ~3
        pad = p - (head + len(table) + len(body))
        if i in packed:
            size, kind, blob = packed[i]
            if squeeze and data and kind != 3:
                coded = huffpack.pack(lzopt.compress(data), len(data))
                if len(coded) < len(blob):
                    blob, kind = coded, 0
            body += bytes(pad) + blob
            offs.append(p); sizes.append(size); types.append(kind)
            p += len(blob)
            continue
        c = (lzopt if keep_packed else lzpack).compress(data)
        blob, kind = struct.pack('<II', len(data), 8 + len(c)) + c, 2
        if keep_packed and data:
            coded = huffpack.pack(c, len(data))
            if len(coded) < len(blob):
                blob, kind = coded, 0
        body += bytes(pad) + blob
        offs.append(p); sizes.append(len(data)); types.append(kind)
        p += len(blob)
    out = bytearray(src[:4] + struct.pack('<I', n))
    for s, o, k in zip(sizes, offs, types):
        out += struct.pack('<II', s, (k << 28) | (o // 4))
    out += struct.pack('<II', tu, tc) + table + body
    out += bytes((-len(out)) % 16)
    if keep_packed and not squeeze and len(out) > len(src):
        return rewrite(orig_path, replace, add, True, True)
    return bytes(out)


if __name__ == '__main__':
    # round-trip check: rewrite an archive with its own contents and read it back
    data = rewrite(sys.argv[1], {})
    open(sys.argv[2], 'wb').write(data)
    assert xe.parse(sys.argv[2]) == xe.parse(sys.argv[1]), 'round trip mismatch'
    print('ok', len(data), 'bytes')
