"""Unpacker for Hot Shots Golf Fore! 'xe' (.XB) containers.

Format (reverse-engineered from ZZBIN/SYSTEM.BIN, routines at 0x80E0 / 0x8200 / 0x82E0):
  header : 'xe\\0\\1', u32 n, n x (u32 size, u32 type<<28 | offset/4), u32 table_usize, u32 table_csize
           type 3 = stored raw at that offset with no blob header
  table  : n x (u8 namelen, u8 ?, name, NUL) -- stored if table_csize==0 else LZ
           (table_csize counts a virtual 8-byte header)
  files  : 4-aligned blobs: u32 usize, u32 csize, payload
           payload = LZ stream, or Huffman (first byte = max code length) whose
           output is itself a blob.
"""
import struct, sys, os

class Bad(Exception):
    pass

def lz(src, pos, usize):
    out = bytearray()
    p = pos
    while len(out) < usize:
        b = src[p]
        if b & 3 == 0:
            L = (b >> 2) + 1
            out += src[p+1:p+1+L]; p += 1 + L
            continue
        if b & 1:
            v = b | src[p+1] << 8; p += 2
            L = ((v >> 1) & 7) + 3; D = v >> 4
        else:
            v = b | src[p+1] << 8 | src[p+2] << 16; p += 3
            L = ((v >> 2) & 0x3FF) + 3; D = v >> 12
        s = len(out) - D
        if D <= 0 or s < 0:
            raise Bad('bad dist %d at %d' % (D, len(out)))
        if D >= L:
            out += out[s:s+L]
        else:
            for i in range(L):
                out.append(out[s + i])
    if len(out) != usize:
        out = out[:usize]
    return bytes(out), p

def huff(src, pos, usize):
    """returns (data, position after table) -- mirrors SYSTEM.BIN 0x80E0/0x8200."""
    maxlen = src[pos]; q = pos + 1
    tlen = [0] * 1024; tsym = [0] * 1024
    code = 0
    for L in range(1, maxlen + 1):
        cnt = src[q]; q += 1
        stride = 1 << L
        for _ in range(cnt):
            sym = src[q]; q += 1
            r = 0; c = code
            for _ in range(L):
                r = (r << 1) | (c & 1); c >>= 1
            k = r
            while k < 1024:
                tlen[k] = L; tsym[k] = sym; k += stride
            if L < 11:
                code += 1
        code <<= 1
    if q & 1:
        q += 1
    out = bytearray(usize)
    acc = 0; nb = 0; p = q; n = len(src)
    for i in range(usize):
        if nb < 16:
            acc |= (src[p] | (src[p+1] << 8) if p + 1 < n else 0) << nb; p += 2; nb += 16
        e = acc & 0x3FF
        L = tlen[e]
        if L == 0:
            raise Bad('huff: empty code')
        if L < 11:
            out[i] = tsym[e]; acc >>= L; nb -= L
        else:
            acc >>= 10; nb -= 10
            if nb < 16:
                acc |= (src[p] | (src[p+1] << 8) if p + 1 < n else 0) << nb; p += 2; nb += 16
            out[i] = acc & 0xFF; acc >>= 8; nb -= 8
    return bytes(out), p - (nb // 16) * 2

def unpack_blob(src, pos, expect=None):
    """returns (data, end_pos_of_blob)"""
    usize, csize = struct.unpack_from('<II', src, pos)
    if expect is not None and usize > expect * 2 + 4096:
        raise Bad('implausible size')
    if expect is not None and usize == expect and csize and src[pos+8] & 3:
        # flagged entries: Huffman output is the file itself
        return huff(src, pos + 8, usize)
    body = pos + 8
    if csize == 0:
        return src[body:body+usize], body + usize
    # a Huffman table can start with maxlen 4/8/12/16, which looks like an LZ literal run;
    # LZ output must be the file itself, so a size mismatch means Huffman
    if src[body] & 3 == 0 and not (expect is not None and usize != expect and src[body] in (4, 8, 12, 16)):
        data, _ = lz(src, body, usize)
        return data, pos + csize
    h, end = huff(src, body, usize)
    data, _ = unpack_blob(h, 0, expect)
    return data, end

def blob_end(src, pos, expect=None):
    """end of a blob without decoding it (Huffman: table end + csize)."""
    usize, csize = struct.unpack_from('<II', src, pos)
    body = pos + 8
    if csize == 0:
        return body + usize
    if src[body] & 3 == 0 and not (expect is not None and usize != expect and src[body] in (4, 8, 12, 16)):
        return pos + csize
    q = body; ml = src[q]; q += 1
    if ml == 0 or ml > 16:
        raise Bad('bad huff table')
    for _ in range(ml):
        q += 1 + src[q]
    q += q & 1
    return q + csize

def parse(path, want=None):
    """want: optional predicate on the name; unwanted entries are skipped undecoded."""
    src = open(path, 'rb').read()
    if src[:4] != b'xe\x00\x01':
        raise Bad('not xe')
    n = struct.unpack_from('<I', src, 4)[0]
    vals = struct.unpack_from('<%dI' % (2 * n + 2), src, 8)
    fsizes = [vals[2*i] for i in range(n)]
    tu, tc = vals[2*n], vals[2*n + 1]
    p = 8 + 4 * (2 * n + 2)
    if tc == 0:
        table = src[p:p+tu]; p += tu
    else:
        table, _ = lz(src, p, tu); p += tc - 8
    names = []
    q = 0
    for i in range(n):
        L = table[q]
        names.append(table[q+2:q+2+L].decode('latin-1')); q += 2 + L + 1
    files = []
    for i in range(n):
        p = (p + 3) & ~3
        typ, off = vals[2*i + 1] >> 28, (vals[2*i + 1] & 0x0FFFFFFF) * 4
        if typ == 3:      # stored raw, no blob header (only 2 entries on the disc use this)
            data = src[off:off + fsizes[i]]; p = off + fsizes[i]
            if want is None or want(names[i]):
                files.append((names[i], data))
            continue
        if want is not None and not want(names[i]):
            usize = struct.unpack_from('<I', src, p)[0]
            if not (usize > fsizes[i] * 2 + 4096 or usize == 0 and fsizes[i]):
                try:
                    q = blob_end(src, p, fsizes[i])
                    if q <= len(src):
                        p = q; continue
                except (Bad, IndexError):
                    pass
            # odd alignment: decode this one normally below
        # tolerate small misalignment: find a plausible blob header
        for adj in (0, 4, -4, 8):
            try:
                if struct.unpack_from('<I', src, p + adj)[0] > 0x4000000:
                    continue
                data, np_ = unpack_blob(src, p + adj, fsizes[i])
                if len(data) == fsizes[i]:
                    p = np_; break
            except (Bad, IndexError, struct.error):
                continue
        else:
            if want is not None:      # a skip went wrong earlier: redo without skipping
                return [(n, d) for n, d in parse(path) if want(n)]
            raise Bad('file %d (%s) failed at %X' % (i, names[i], p))
        if want is None or want(names[i]):
            files.append((names[i], data))
    return files

if __name__ == '__main__':
    for name, data in parse(sys.argv[1]):
        print(name, len(data), data[:16].hex(' '))
