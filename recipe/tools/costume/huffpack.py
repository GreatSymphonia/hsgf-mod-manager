"""Huffman stage of the 'xe' blob format (inverse of xe.huff), for type 0 entries.

A type 0 entry is a blob whose payload is Huffman coded and decodes to a second blob
(u32 usize, u32 csize, LZ stream). Layout of the payload: u8 longest code length, then for
each length 1..longest: u8 count and that many symbols; padding to an even address; then
the codes, first bit in the lowest bit, in 16-bit little-endian words. The decoder looks up
10 bits at a time (11 marks an escape, not used here), so codes are at most 10 bits long.
"""
import collections
import heapq
import struct

MAXBITS = 10


def lengths(freq):
    """code length per symbol, at most MAXBITS (package-merge)."""
    syms = sorted(freq, key=lambda s: (freq[s], s))
    if len(syms) == 1:                       # the table must have no empty entry
        syms.append((syms[0] + 1) & 0xFF)
    leaves = [(freq.get(s, 0), (s,)) for s in syms]
    row = list(leaves)
    for _ in range(MAXBITS - 1):
        pairs = [(row[i][0] + row[i + 1][0], row[i][1] + row[i + 1][1]) for i in range(0, len(row) - 1, 2)]
        row = list(heapq.merge(leaves, pairs, key=lambda t: t[0]))
    out = collections.Counter()
    for _, group in row[:2 * len(leaves) - 2]:
        out.update(group)
    return out


def encode(data):
    """payload (table + codes) for bytes that will sit at an even address; (table size, payload)."""
    ln = lengths(collections.Counter(data))
    top = max(ln.values())
    assert top <= MAXBITS and sum(1 << (top - v) for v in ln.values()) == 1 << top
    table = bytearray((top,))
    bits = {}
    code = 0
    for L in range(1, top + 1):
        level = sorted(s for s, v in ln.items() if v == L)
        table.append(len(level))
        table += bytes(level)
        for s in level:
            bits[s] = format(code, '0%db' % L)
            code += 1
        code <<= 1
    if len(table) & 1:
        table.append(0)
    stream = ''.join([bits[b] for b in data])
    stream += '0' * (-len(stream) % 16)
    n = len(stream) // 8
    return len(table), bytes(table) + int(stream[::-1], 2).to_bytes(n, 'little')


def pack(lz_stream, usize):
    """type 0 blob around an LZ stream that unpacks to usize bytes."""
    inner = struct.pack('<II', usize, 8 + len(lz_stream)) + lz_stream
    tab, payload = encode(inner)
    return struct.pack('<II', len(inner), len(payload) - tab) + payload
