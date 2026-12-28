"""Tighter LZ parse for the 'xe' blob format; same tokens as lzpack.

Chooses literals and matches by least cost over the whole file instead of greedily. Costs
are in eighths of a byte, with literals a little cheaper than a byte because the stream is
Huffman coded afterwards. A match of LONG bytes or more is taken at once (flat areas).
"""
from lzpack import MAXD, MAXL

LONG = 96
LIT, SHORT, FAR = 7, 15, 22


def matches(data, chain=48):
    """longest match (length, distance) at each position, and the nearest for short lengths."""
    n = len(data)
    head, prev = {}, [-1] * n
    best = [None] * n
    i = 0
    while i < n - 2:
        key = data[i:i + 3]
        j = head.get(key, -1)
        L = D = 0
        c = chain
        lim = min(MAXL, n - i)
        while j >= 0 and i - j <= MAXD and c:
            if data[j + L:j + L + 1] == data[i + L:i + L + 1] and data[j:j + L] == data[i:i + L]:
                k = L
                while k + 32 <= lim and data[j + k:j + k + 32] == data[i + k:i + k + 32]:
                    k += 32
                while k < lim and data[j + k] == data[i + k]:
                    k += 1
                if k > L:
                    L, D = k, i - j
                    if L == lim or L >= LONG:
                        break
            j = prev[j]
            c -= 1
        if L >= 3:
            best[i] = L, D
        stop = i + (L if L >= LONG else 1)
        while i < stop:
            if i + 2 < n:
                key = data[i:i + 3]
                prev[i] = head.get(key, -1)
                head[key] = i
            i += 1
    return best


def compress(data):
    data = bytes(data)
    n = len(data)
    best = matches(data)
    cost = [0] * (n + 1)
    take = [1] * n
    for i in range(n - 1, -1, -1):
        c, t = cost[i + 1] + LIT, 1
        m = best[i]
        if m:
            L = m[0]
            if L >= LONG:
                c, t = cost[i + L] + FAR, L
            else:
                for k in range(3, L + 1):
                    v = cost[i + k] + (SHORT if k <= 10 else FAR)
                    if v < c:
                        c, t = v, k
        cost[i], take[i] = c, t
    out = bytearray()
    i = lit = 0
    while i <= n:
        t = take[i] if i < n else 0
        if t == 1:
            i += 1
            continue
        while lit < i:                       # literal runs of up to 64 bytes
            k = min(64, i - lit)
            out.append((k - 1) << 2)
            out += data[lit:lit + k]
            lit += k
        if i == n:
            break
        D = best[i][1]
        if t <= 10:
            out += (1 | (t - 3) << 1 | D << 4).to_bytes(2, 'little')
        else:
            out += (2 | (t - 3) << 2 | D << 12).to_bytes(3, 'little')
        i += t
        lit = i
    return bytes(out)
