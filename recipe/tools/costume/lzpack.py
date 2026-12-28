"""LZ compressor for the Hot Shots Golf Fore! 'xe' blob format (inverse of xe.lz).

Token forms, chosen by the low bits of the first byte:
  b & 3 == 0   literal run: L = (b >> 2) + 1 (1..64) bytes follow
  b & 1 == 1   2-byte match: v = u16; L = ((v >> 1) & 7) + 3 (3..10), D = v >> 4 (1..4095)
  b & 3 == 2   3-byte match: v = u24; L = ((v >> 2) & 0x3FF) + 3 (3..1026), D = v >> 12 (1..4095)
Greedy parse with hash chains; good enough to stay near the original archive sizes.
"""
MAXD = 4095
MAXL = 1026


def compress(data, chain=24):
    n = len(data)
    out = bytearray()
    lit = bytearray()
    head = {}
    prev = [-1] * n

    def flush():
        i = 0
        while i < len(lit):
            k = lit[i:i + 64]
            out.append((len(k) - 1) << 2)
            out.extend(k)
            i += 64
        lit.clear()

    def insert(i):
        if i + 2 < n:
            key = data[i:i + 3]
            prev[i] = head.get(key, -1)
            head[key] = i

    i = 0
    while i < n:
        bestL = 0; bestD = 0
        if i + 2 < n:
            j = head.get(data[i:i + 3], -1)
            c = chain
            lim = min(MAXL, n - i)
            while j >= 0 and i - j <= MAXD and c:
                if data[j + bestL:j + bestL + 1] == data[i + bestL:i + bestL + 1] or bestL == 0:
                    L = 0
                    while L < lim and data[j + L] == data[i + L]:
                        L += 1
                    if L > bestL:
                        bestL, bestD = L, i - j
                        if L == lim:
                            break
                j = prev[j]; c -= 1
        if bestL >= 3 and not (bestL == 3 and bestD > 4095):
            flush()
            if bestL <= 10:
                v = 1 | ((bestL - 3) << 1) | (bestD << 4)
                out += bytes((v & 0xFF, v >> 8))
            else:
                v = 2 | ((bestL - 3) << 2) | (bestD << 12)
                out += bytes((v & 0xFF, (v >> 8) & 0xFF, v >> 16))
            for k in range(i, i + bestL):
                insert(k)
            i += bestL
        else:
            lit.append(data[i]); insert(i); i += 1
    flush()
    return bytes(out)
