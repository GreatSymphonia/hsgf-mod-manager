#!/usr/bin/env python3
"""List every function of GAME.BIN, SYSTEM.BIN and the main executable.

Writes data/game-functions.csv, data/system-functions.csv and data/exe-functions.csv.

Usage:
  python tools/game_inventory.py build    # scan the extracted disc, rewrite the CSVs
  python tools/game_inventory.py report   # progress from the CSVs and the function map

Names and statuses come from data/function-map.csv, which stays the source of
truth; the inventory is generated, so never edit it by hand.
"""

from __future__ import annotations

import bisect
import collections
import csv
import glob
import os
import struct
import sys

ROOT = os.path.abspath(os.path.join(os.path.dirname(__file__), ".."))
MAP = os.path.join(ROOT, "data", "function-map.csv")
SYSTEMS = os.path.join(ROOT, "data", "game-systems.csv")
FILES = {  # program file: (inventory, section name in the function map)
    "GAME": ("game-functions.csv", "GAME.BIN"),
    "SYSTEM": ("system-functions.csv", "SYSTEM.BIN"),
    "SCUS": ("exe-functions.csv", "SCUS_974.01"),
}
HEADER = 0x40
OVERLAYS = ("GAME", "MENU", "MOVIE", "OFFMN", "ONMN")
FIELDS = ["address", "size", "name", "status", "system", "found_by", "callers", "other_files",
          "callees", "outside_callees", "tables", "uses_tables", "code_refs", "data_refs",
          "hardware", "strings"]
# Code of the main executable: the main block, then small islands inside its data.
# Left out: two kernel patches at 0x1D7C40 and 0x1D82B0, which run from 0x80075000 up.
EXE_CODE = [
    (0x100000, 0x1D7B00),
    (0x1E9B60, 0x1EA978),  # encryption
    (0x1ECE50, 0x1EEE00),  # encryption
    (0x1F1500, 0x1F1FD0),  # C++ start-up functions
]
TABLE_AREA = EXE_CODE[0][1]  # its object tables sit above this address
JR_RA, JR_T9 = 0x03E00008, 0x03200008
# PS2 hardware registers by address block; 0xB... is the same block, uncached.
REGISTERS = [
    (0x10000000, 0x10002000, "timer"), (0x10002000, 0x10003000, "ipu"), (0x10003000, 0x10003800, "gif"),
    (0x10003800, 0x10004000, "vif"), (0x10004000, 0x10006000, "vif"), (0x10006000, 0x10007000, "gif"),
    (0x10007000, 0x10008000, "ipu"), (0x10008000, 0x1000F000, "dma"), (0x1000F000, 0x1000F080, "interrupt"),
    (0x1000F100, 0x1000F200, "serial"), (0x1000F200, 0x1000F500, "sif"), (0x1000F500, 0x10010000, "dma"),
    (0x11000000, 0x11010000, "vu_memory"), (0x12000000, 0x12002000, "gs"), (0x70000000, 0x70004000, "scratchpad"),
]
STORES = {40, 41, 43, 57, 61, 63, 31}
LOADS = {32, 33, 35, 36, 37, 39, 49, 55, 30}


class Image:
    """A loaded program file: code range plus everything mapped from the file."""

    def __init__(self, name, data, base, start, end):
        self.name, self.data, self.base, self.start, self.end = name, data, base, start, end
        self.code = [(start, end)]
        self.startup = []  # functions run once, straight after the file is loaded
        self.limit = base + len(data)

    def word(self, addr):
        return struct.unpack_from("<I", self.data, addr - self.base)[0]

    @classmethod
    def overlay(cls, name, data):
        magic, _id, base, text = struct.unpack_from("<4s3I", data, 0)
        if magic != b"MWo3":
            raise ValueError(f"{name}: not an MWo3 file")
        img = cls(name, data, base, base + HEADER, base + HEADER + text)
        # Start-up functions sit behind the data, just before their pointer table.
        low, high = struct.unpack_from("<2I", data, 24)
        img.startup = [img.word(a) for a in range(low, high, 4)]
        if img.startup:
            img.code.append((min(img.startup), low))
        return img

    @classmethod
    def elf(cls, name, data):
        """First load segment of the main executable, which mixes code and data."""
        off = struct.unpack_from("<I", data, 28)[0]
        _t, start, base, _p, size = struct.unpack_from("<5I", data, off)
        img = cls(name, data[start:start + size], base, *EXE_CODE[0])
        img.code = EXE_CODE
        return img


def signed(value):
    return value - 0x10000 if value & 0x8000 else value


def jump_target(addr, word):
    return (addr + 4) & 0xF0000000 | (word & 0x3FFFFFF) << 2


def branch_target(addr, word):
    """Target of a conditional or relative branch, or None."""
    op = word >> 26
    if op in (1, 4, 5, 6, 7, 20, 21, 22, 23) or op in (16, 17, 18) and word >> 21 & 31 == 8:
        if op == 1 and 8 <= (word >> 16 & 31) <= 15:
            return None  # traps, mtsab, mtsah
        return addr + 4 + signed(word & 0xFFFF) * 4
    return None


def find_functions(img, called=frozenset()):
    """Return {start: end} for every code range of the file.

    called holds addresses other code calls. A function ends, plus its delay
    slot, when no earlier branch goes past that point and it reaches:
    - `jr ra`;
    - a tail call (`j`, `jr t9`) followed by padding, a new stack frame, or a
      called address;
    - a jump back that ends an endless loop, followed by a new stack frame;
    - anything else that may not return (jump back, `jr`, call, `break`,
      `syscall`) when the next code is a called address.
    """
    found = {}
    for low, high in img.code:
        addr = low
        while addr < high:
            # Padding, unless something calls it: a few functions start with nops.
            while addr < high and img.word(addr) == 0 and addr not in called:
                addr += 4
            if addr >= high:
                break
            start = far = addr
            while addr < high:
                word = img.word(addr)
                target = branch_target(addr, word)
                if target is not None:
                    far = max(far, target)
                if far <= addr + 4:
                    if word == JR_RA:
                        # A few library stubs have the next function in the delay slot.
                        addr += 4 if addr + 4 in called else 8
                        break
                    tail = word >> 26 == 2 or word == JR_T9
                    trap = word & 0xFC00003F in (0x0C, 0x0D)  # no delay slot
                    if tail or trap or word >> 16 == 0x1000 or word >> 26 == 3 or word & 0xFC1FFFFF == 8:
                        after = addr + (4 if trap else 8)
                        line = (after + 15) & ~15
                        padded = tail and all(img.word(a) == 0 for a in range(after, min(high, line), 4))
                        while after < high and img.word(after) == 0:
                            after += 4
                        loop = word >> 16 == 0x1000 and word & 0x8000
                        new_frame = (tail or loop) and after < high and img.word(after) & 0xFFFF8000 == 0x27BD8000
                        if after in called or new_frame or padded and (after % 16 == 0 or after >= high):
                            addr += 4 if trap else 8
                            break
                addr += 4
            found[start] = min(addr, high)
    return found


def text_at(img, addr):
    """Printable string starting exactly at addr in the file's data, or None."""
    if not img.end <= addr < img.limit or addr > img.end and img.data[addr - img.base - 1]:
        return None
    raw = img.data[addr - img.base:img.data.find(b"\0", addr - img.base)]
    if len(raw) >= 4 and all(32 <= c < 127 or c in (9, 10) for c in raw):
        return raw.decode("ascii")
    return None


def references(img, start, end):
    """Return (calls, address constants) made by the code in start..end.

    Constants are lui + addiu pairs, followed in address order only.
    """
    regs, calls, consts = {}, [], []
    for addr in range(start, end - 3, 4):
        word = img.word(addr)
        op, rs, rt = word >> 26, word >> 21 & 31, word >> 16 & 31
        if op in (2, 3):
            calls.append(jump_target(addr, word))
        elif op == 15:
            regs[rt] = (word & 0xFFFF) << 16
        elif op == 9 and rs in regs:
            consts.append(regs[rs] + signed(word & 0xFFFF))
            if rt == rs:
                del regs[rs]
    return calls, consts


def pointer_runs(img, start, end, lo, hi):
    """Runs of consecutive words in start..end that point into lo..hi: [(addr, [pointers])]."""
    runs, addr = [], (start + 3) & ~3
    while addr + 4 <= end:
        begin, ptrs = addr, []
        while addr + 4 <= end and lo <= img.word(addr) < hi and img.word(addr) % 4 == 0:
            ptrs.append(img.word(addr))
            addr += 4
        if ptrs:
            runs.append((begin, ptrs))
        else:
            addr += 4
    return runs


def load(folder):
    images = {}
    for name in OVERLAYS + ("SYSTEM",):
        with open(os.path.join(folder, "ZZBIN", name + ".BIN"), "rb") as fh:
            images[name] = Image.overlay(name, fh.read())
    with open(glob.glob(os.path.join(folder, "SCUS_*"))[0], "rb") as fh:
        images["SCUS"] = Image.elf("SCUS", fh.read())
    return images


def object_tables(scus, is_code):
    """Return {base: [slots]} for the C++ object tables in the main executable.

    A table is two zero words, then code pointers; one zero word is an empty
    slot and two end the table. Slot n is at base + 4 * n, so slots start at 2.
    """
    tables, addr = {}, max(TABLE_AREA, scus.base)
    while addr + 12 <= scus.limit:
        if scus.word(addr) or scus.word(addr + 4) or not is_code(scus.word(addr + 8)):
            addr += 4
            continue
        slots, at = [], addr + 8
        while at + 8 <= scus.limit:
            word = scus.word(at)
            if word and not is_code(word) or not word and not scus.word(at + 4):
                break
            slots.append(word)
            at += 4
        tables[addr] = slots
        addr = at
    return tables


def load_systems():
    """Hand-kept address ranges, each covering one part of the game."""
    with open(SYSTEMS, newline="") as fh:
        return [(int(r["start"], 16), int(r["end"], 16), r["system"]) for r in csv.DictReader(fh)]


def register_block(addr):
    if addr >> 28 == 0xB:
        addr -= 0xA0000000
    return next((name for low, high, name in REGISTERS if low <= addr < high), None)


def hardware(img, start, end):
    """Describe direct hardware use: system calls, then register blocks read (r) or written (w).

    Follows constants through the function in address order, so an access through
    a pointer that comes from elsewhere is missed.
    """
    calls, blocks, values = [], collections.defaultdict(set), {0: 0}
    for addr in range(start, end - 3, 4):
        word = img.word(addr)
        op, rs, rt, rd, low = word >> 26, word >> 21 & 31, word >> 16 & 31, word >> 11 & 31, word & 0xFFFF
        if op == 15:
            values[rt] = low << 16
        elif op == 13 and rs in values:
            values[rt] = values[rs] | low
        elif op in (9, 25) and rs in values:
            values[rt] = (values[rs] + signed(low)) & 0xFFFFFFFF
        elif op in STORES or op in LOADS:
            block = register_block((values[rs] + signed(low)) & 0xFFFFFFFF) if rs in values else None
            if block:
                blocks[block].add("w" if op in STORES else "r")
            if op in LOADS and op != 49:  # lwc1 loads a float register
                values.pop(rt, None)
        elif word == 0x0C and 3 in values:
            calls.append(f"syscall {signed(values[3] & 0xFFFF):#x}")
        elif op == 0 and word & 63 in (0x21, 0x25, 0x2D) and rt == 0 and rs in values:
            values[rd] = values[rs]
        elif op in (0, 28):
            values.pop(rd, None)
        elif op in (8, 10, 11, 12, 13, 14, 24, 9, 25):
            values.pop(rt, None)
        elif op == 3:  # a call may change every temporary register
            for reg in (*range(2, 16), 24, 25):
                values.pop(reg, None)
        values[0] = 0
    return ";".join(calls + [f"{name}:{''.join(sorted(use))}" for name, use in sorted(blocks.items())])


class Program:
    """All program files with their functions and the calls between them."""

    def __init__(self, folder):
        self.images = load(folder)
        self.calls = {}
        for name, img in self.images.items():
            self.calls[name] = collections.Counter(
                t for low, high in img.code for t in references(img, low, high)[0])
        self.funcs = {}
        for name, img in self.images.items():
            # Overlays share addresses, so only the resident files' calls count
            # everywhere. ONMN.BIN holds scrambled data that looks like calls.
            sources = [name] + [n for n in self.images if n not in (name, "ONMN")]
            if name in OVERLAYS:
                sources = [name]
            called = {t for n in sources for t in self.calls[n]} | set(img.startup)
            for low, high in img.code:  # start-up functions are only in a pointer list
                if name == "SCUS" and low == EXE_CODE[3][0]:
                    called |= {low}
            self.funcs[name] = find_functions(img, called)
        self.tables = object_tables(self.images["SCUS"], self.is_code)

    def is_code(self, word):
        return any(word in f for f in self.funcs.values())


def build(program, name):
    """Return the inventory rows of one program file."""
    img, funcs = program.images[name], program.funcs[name]
    refs = {s: references(img, s, e) for s, e in funcs.items()}
    used = {c for _calls, consts in refs.values() for c in consts}
    overlay_base = program.images["GAME"].base
    tables, slots_of = {}, collections.defaultdict(list)
    for base, slots in program.tables.items():
        overlay = [w for w in slots if w >= overlay_base]
        # Overlays share addresses: a table is ours only if we use it and hold
        # all of its overlay slots.
        if name in OVERLAYS and not (base in used and overlay and all(w in funcs for w in overlay)):
            continue
        tables[base] = slots
        for n, word in enumerate(slots, start=2):
            if word in funcs:
                slots_of[word].append(f"{base:#x}:{n}")

    callers, code_refs, data_refs = (collections.Counter() for _ in range(3))
    for start, (calls, consts) in refs.items():
        callers.update({t for t in calls if t != start})
        code_refs.update(set(consts))
    for _addr, ptrs in pointer_runs(img, img.end, img.limit, img.start, img.end):
        data_refs.update(ptrs)

    def others(start):
        """Call instructions in other files that can be loaded at the same time."""
        names = [n for n in program.images if n != name and not (name in OVERLAYS and n in OVERLAYS)]
        return ";".join(f"{n}:{program.calls[n][start]}" for n in names if program.calls[n][start])

    with open(MAP, newline="") as fh:
        known = {int(r["address"], 16): r for r in csv.DictReader(fh) if r["section"] == FILES[name][1]}
    systems = load_systems() if name == "GAME" else []
    rows = []
    for start, end in sorted(funcs.items()):
        calls, consts = set(refs[start][0]), refs[start][1]
        texts = [t for c in dict.fromkeys(consts) for t in [text_at(img, c)] if t]
        entry = known.get(start, {})
        other = others(start)
        found = ("call" if callers[start] else "other_file" if other else
                 "table" if slots_of[start] else "code_ref" if code_refs[start] else
                 "data_ref" if data_refs[start] or start in img.startup else "scan")
        rows.append({
            "address": f"{start:#x}", "size": end - start,
            "name": entry.get("name") or f"sub_{start:x}", "status": entry.get("status", "unlisted"),
            "system": next((n for lo, hi, n in systems if lo <= start < hi), ""),
            "found_by": found, "callers": callers[start], "other_files": other,
            "callees": sum(t in funcs and t != start for t in calls),
            "outside_callees": sum(t not in funcs for t in calls),
            "tables": ";".join(slots_of[start]),
            "uses_tables": ";".join(f"{c:#x}" for c in sorted(set(consts) & set(tables))),
            "code_refs": code_refs[start], "data_refs": data_refs[start],
            "hardware": hardware(img, start, end),
            "strings": " | ".join(" ".join(t.split())[:60] for t in texts[:8]),
        })
    return rows


def report(rows, known):
    """Return progress lines. known holds the function map rows of this file."""
    status = {int(r["address"], 16): r["status"] for r in known}
    total, size = len(rows), sum(int(r["size"]) for r in rows)
    groups = collections.defaultdict(lambda: [0, 0])
    for r in rows:
        for key in (status.get(int(r["address"], 16), "unlisted"), "found by " + r["found_by"],
                    "in " + r["system"] if r["system"] else None):
            if key is None:
                continue
            groups[key][0] += 1
            groups[key][1] += int(r["size"])
    lines = [f"{total} functions, {size} code bytes"]
    order = ["verified", "typed", "named", "unidentified", "unlisted"]
    for key in order + sorted(k for k in groups if k.startswith(("found", "in "))):
        if key in groups:
            n, b = groups[key]
            lines.append(f"  {key:26} {n:5} {100 * n / total:6.2f}%  {b:8} bytes {100 * b / size:6.2f}%")
    starts = {int(r["address"], 16) for r in rows}
    lines += [f"  not a function here: {r['address']} {r['name']}"
              for r in known if int(r["address"], 16) not in starts]
    return lines


def main():
    command = sys.argv[1] if len(sys.argv) == 2 else ""
    if command not in ("build", "report"):
        print(__doc__)
        return 2
    program = Program(os.path.join(ROOT, "work", "iso")) if command == "build" else None
    for name, (out, section) in FILES.items():
        path = os.path.join(ROOT, "data", out)
        if program:
            with open(path, "w", newline="") as fh:
                writer = csv.DictWriter(fh, FIELDS, lineterminator="\n")
                writer.writeheader()
                writer.writerows(build(program, name))
        with open(path, newline="") as fh:
            rows = list(csv.DictReader(fh))
        with open(MAP, newline="") as fh:
            known = [r for r in csv.DictReader(fh) if r["section"] == section]
        print(f"{section}: " + "\n".join(report(rows, known)))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
