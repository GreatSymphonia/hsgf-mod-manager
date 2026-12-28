#!/usr/bin/env python3
"""Turn the game's vector programs (VU1 and VU0 microcode) into C++.

Usage: python tools/recomp/vu_convert.py SYSTEM.BIN OUT_DIR

SYSTEM.BIN holds one shared program and several endings that the game loads
over its last part. Each ending gives one file, OUT_DIR/vu_<n>.cpp, and
vu_table.cpp picks the one that matches the code in memory. The code that the
game loads before it, for VU0, gives vu0_<n>.cpp. The output comes from the
game, so keep it under work/.

What the C++ keeps from the hardware: the order of the two instructions of a
pair, waits for registers, the delay of Q, of the MAC and clip flags, and of
integer registers in branches. The status flags are kept in VU0 programs only,
where a test can see them; products that overflow inside a sum do not reach
the sticky flags. A VU1 program that reads the status flags, a VU0 program that
uses data memory, and any use of the EFU or the D and T bits is refused.
"""

import os
import struct
import sys

LANES = {8: 0, 4: 1, 2: 2, 1: 3}
NOPS = (0, 0x8000033C)
BRANCHES = {0x20, 0x21, 0x24, 0x25, 0x28, 0x29, 0x2C, 0x2D, 0x2E, 0x2F}
CONDITIONAL = {0x28: "{s} == {t}", 0x29: "{s} != {t}", 0x2C: "{s} < 0", 0x2D: "{s} > 0", 0x2E: "{s} <= 0", 0x2F: "{s} >= 0"}
MAX_FLAG_DISTANCE = 4
STATUS_TESTS = {0x14, 0x16, 0x17}
STATUS_SET = 0x15
MEMORY = {0x00, 0x01, 0x04, 0x05, 0x33E, 0x33F, 0x334, 0x335, 0x336, 0x337, 0x36C}
# The game also names entry points in the data it sends. These were seen in use;
# any other one is left to the interpreter.
SENT_ENTRIES = {0x3900, 0x3910, 0x3918, 0x39C8, 0x39D0, 0x3C70}


def blend(dest):
    """Destination bits xyzw (x highest) as a blend mask (x lowest)."""
    return (dest >> 3 & 1) | (dest >> 1 & 2) | (dest << 1 & 4) | (dest << 3 & 8)


def lanes(dest):
    return [i for i in range(4) if dest >> (3 - i) & 1]


def signed(value, bits):
    return value - (1 << bits) if value >> (bits - 1) & 1 else value


def lower_op(word):
    """Primary opcode; 0x200 + n for register forms, 0x300 + n for the long ones."""
    if word in NOPS:
        return None
    high = word >> 25
    if high != 0x40:
        return high
    low = word & 63
    return 0x200 + low if low < 0x3C else 0x300 + (word & 3 | word >> 4 & 0x7C)


def upper_op(word):
    low = word & 63
    return low if low < 0x3C else 0x100 + (word & 3 | word >> 4 & 0x7C)


class Unsupported(Exception):
    pass


class Upper:
    """One upper instruction: what it reads, writes, and its C++ value."""

    def __init__(self, word):
        op = upper_op(word)
        self.dest, ft, fs, fd = word >> 21 & 15, word >> 16 & 31, word >> 11 & 31, word >> 6 & 31
        self.reads, self.target, self.fmac, self.clip, self.uses_q = {}, None, False, False, False
        self.value = None
        kind = op & 0xFF
        special = op >= 0x100
        if special and kind in (0x2F, 0x30):
            return
        if op in range(0x30, 0x3C) or kind > 0x2F or special and kind == 0x2B:
            raise Unsupported(f"upper {word:08x}")
        s, t = f"v[{fs}]", f"v[{ft}]"
        if special and kind == 0x1F:
            self.clip = f"vu::clipFlags({s}, {t})"
            self.read(fs, 14), self.read(ft, 1)
            return
        self.read(fs, self.dest)
        if special and 0x10 <= kind <= 0x17:
            scale = ("1.0f", "16.0f", "4096.0f", "32768.0f")[kind & 3]
            self.value = f"vu::toFloat({s}, 1.0f / {scale})" if kind < 0x14 else f"vu::toInt(vu::normal({s}), {scale})"
            self.target = ft
            return
        if special and kind == 0x1D:
            self.value, self.target = f"vu::absolute(vu::normal({s}))", ft
            return
        # right operand
        if kind <= 0x1B:
            right, form = f"vu::lane<{kind & 3}>({t})", kind >> 2
            self.read(ft, 8 >> (kind & 3))
            name = ("add", "sub", "madd", "msub", "max", "min", "mul")[form]
        elif kind in (0x1C, 0x20, 0x21, 0x24, 0x25):
            right, self.uses_q = "Q", True
            name = {0x1C: "mul", 0x20: "add", 0x21: "madd", 0x24: "sub", 0x25: "msub"}[kind]
        elif kind in (0x1D, 0x1E, 0x1F, 0x22, 0x23, 0x26, 0x27):
            right = "I"
            name = {0x1D: "max", 0x1E: "mul", 0x1F: "min", 0x22: "add", 0x23: "madd", 0x26: "sub", 0x27: "msub"}[kind]
        else:
            right = t
            name = {0x28: "add", 0x29: "madd", 0x2A: "mul", 0x2B: "max", 0x2C: "sub", 0x2D: "msub", 0x2E: "cross",
                    0x2F: "min"}[kind]
            self.read(ft, 14 if kind == 0x2E else self.dest)
        if name in ("max", "min"):
            if special:
                raise Unsupported(f"upper {word:08x}")
            r = right if right == "I" else right.replace(t, f"vu::normal({t})")
            self.value = f"_mm_{name}_ps(vu::normal({s}), {r})"
        else:
            self.fmac = True
            r = right if right in "QI" else right.replace(t, f"vu::clamp({t})")
            left = f"vu::clamp({s})"
            if name == "cross":
                product = f"_mm_mul_ps(vu::yzx({left}), vu::zxy({r}))"
                full = product if special else f"vu::msub(acc, {product})"
                self.value = f"_mm_blend_ps({full}, _mm_setzero_ps(), 8)"
            elif name[0] == "m" and name != "mul":
                self.value = f"vu::{name}(acc, _mm_mul_ps({left}, {r}))"
            else:
                self.value = f"_mm_{name}_ps({left}, {r})"
        self.target = "acc" if special else fd

    def read(self, reg, dest):
        if reg and dest:
            self.reads[reg] = self.reads.get(reg, 0) | dest


class Pair:
    def __init__(self, code, pc):
        self.pc = pc
        self.low, self.up = struct.unpack_from("<II", code, pc)
        if self.up >> 27 & 3:
            raise Unsupported("D or T bit")
        self.immediate, self.ends = bool(self.up >> 31), bool(self.up >> 30 & 1)
        self.upper = Upper(self.up)
        self.op = None if self.immediate else lower_op(self.low)
        w = self.low
        self.dest, self.t, self.s, self.d = w >> 21 & 15, w >> 16 & 31, w >> 11 & 31, w >> 6 & 31
        self.imm11 = signed(w & 0x7FF, 11)
        self.vf_reads, self.vf_write, self.vf_latency = {}, None, 4
        self.vi_reads, self.vi_write, self.vi_latency, self.delays = [], 0, 1, False
        self.usage()
        up = self.upper
        self.dropped = self.vf_write and up.target == self.vf_write[0] and up.dest and self.vf_write[1]

    @property
    def imm12(self):
        return self.low >> 10 & 0x800 | self.low & 0x7FF

    @property
    def branch(self):
        return self.op in BRANCHES

    @property
    def target(self):
        return (self.pc + 8 + self.imm11 * 8) & 0x3FFF

    def usage(self):
        op, t, s, d = self.op, self.t, self.s, self.d
        it, is_, id_ = t & 15, s & 15, d & 15
        lane = lambda shift: 8 >> (self.low >> shift & 3)
        def vf(reg, dest):
            if reg and dest:
                self.vf_reads[reg] = self.vf_reads.get(reg, 0) | dest
        if op is None or op in (0x20, 0x33B, 0x11, STATUS_SET):
            pass
        elif op == 0x00:
            self.vi_reads, self.vf_write = [is_], (t, self.dest)
        elif op == 0x01:
            self.vi_reads = [it]
            vf(s, self.dest)
        elif op in (0x04, 0x33E):
            self.vi_reads, self.vi_write, self.vi_latency = [is_], it, 4
        elif op in (0x05, 0x33F):
            self.vi_reads = [is_, it]
        elif op in (0x08, 0x09, 0x232):
            self.vi_reads, self.vi_write, self.delays = [is_], it, True
        elif op in (0x10, 0x12, 0x13):
            self.vi_write = 1
        elif op in (0x18, 0x1A, 0x1B):
            self.vi_reads, self.vi_write = [is_], it
        elif op in (0x1C, 0x21, 0x368, 0x369) or op in STATUS_TESTS:
            self.vi_write = it
        elif op == 0x24:
            self.vi_reads = [is_]
        elif op == 0x25:
            self.vi_reads, self.vi_write = [is_], it
        elif op in (0x28, 0x29):
            self.vi_reads = [is_, it]
        elif op in CONDITIONAL:
            self.vi_reads = [is_]
        elif op in (0x230, 0x231, 0x234, 0x235):
            self.vi_reads, self.vi_write, self.delays = [is_, it], id_, True
        elif op in (0x330, 0x331):
            vf(s, 15 if op == 0x331 else self.dest)
            self.vf_write = (t, self.dest)
        elif op in (0x334, 0x336):
            self.vi_reads, self.vi_write, self.delays, self.vf_write = [is_], is_, True, (t, self.dest)
        elif op in (0x335, 0x337):
            self.vi_reads, self.vi_write, self.delays = [it], it, True
            vf(s, self.dest)
        elif op in (0x338, 0x339, 0x33A):
            if op != 0x339:
                vf(s, lane(21))
            vf(t, lane(23))
        elif op == 0x33C:
            vf(s, lane(21))
            self.vi_write, self.delays = it, True
        elif op == 0x33D:
            self.vi_reads, self.vf_write = [is_], (t, self.dest)
        elif op in (0x340, 0x341):
            self.vf_write = (t, self.dest)
        elif op in (0x342, 0x343):
            vf(s, lane(21))
        elif op == 0x36C:
            self.vi_reads = [is_]
        else:
            raise Unsupported(f"lower {self.low:08x} at {self.pc:04x}")
        self.vi_reads = [r for r in self.vi_reads if r]
        if self.vf_write and not (self.vf_write[0] and self.vf_write[1]):
            self.vf_write = None

    def lower_text(self, cycle):
        """C++ for the lower instruction: (lines, value for the VF register or None)."""
        op, dest = self.op, self.dest
        it, is_, id_ = self.t & 15, self.s & 15, self.d & 15
        vi = lambda r: f"vi[{r}]" if r else "0"
        out = []

        def put(reg, text):
            if reg:
                out.append(f"vi[{reg}] = {text};")
        address = lambda r: f"static_cast<uint32_t>({vi(r)} + {self.imm11}) * 16u"
        plain = lambda r: f"static_cast<uint32_t>({vi(r)}) * 16u"
        component = LANES[max(b for b in (8, 4, 2, 1) if dest & b)] if dest else 3
        source = f"v[{self.s}]"

        def store(where, text):
            if dest:
                out.append(f"vu::store<{blend(dest)}>(kick, {cycle}, {where}, {text});")
        if op is None or op == 0x33B or self.branch and op not in (0x21, 0x25):
            return out, None
        if op == 0x00:
            return out, f"vu::load(data, {address(is_)})"
        if op == 0x01:
            store(address(it), source)
        elif op == 0x04:
            put(it, f"vu::loadWord(data, {address(is_)}, {component})")
        elif op == 0x33E:
            put(it, f"vu::loadWord(data, {plain(is_)}, {component})")
        elif op in (0x05, 0x33F):
            store(address(is_) if op == 5 else plain(is_), f"vu::words(static_cast<uint16_t>({vi(it)}))")
        elif op in (0x08, 0x09):
            put(it, f"static_cast<int16_t>({vi(is_)} {'+-'[op & 1]} {self.low & 0x7FF | self.low >> 10 & 0x7800})")
        elif op == 0x232:
            put(it, f"static_cast<int16_t>({vi(is_)} + {signed(self.low >> 6 & 31, 5)})")
        elif op in (0x230, 0x231):
            put(id_, f"static_cast<int16_t>({vi(is_)} {'+-'[op & 1]} {vi(it)})")
        elif op in (0x234, 0x235):
            put(id_, f"{vi(is_)} {'&|'[op & 1]} {vi(it)}")
        elif op in (0x10, 0x12, 0x13):
            imm = f"{self.low & 0xFFFFFF}u"
            clip = f"clip.read({cycle})"
            put(1, {0x10: f"{clip} == {imm}", 0x12: f"({clip} & {imm}) != 0u", 0x13: f"({clip} | {imm}) == 0xFFFFFFu"}[op])
        elif op == 0x11:
            pass  # handled with CLIP
        elif op == STATUS_SET:
            pass  # handled with the FMAC flags
        elif op in STATUS_TESTS:
            put(it, f"static_cast<int32_t>(status.read({cycle}, q) {({0x14: '==', 0x16: '&', 0x17: '|'})[op]} {self.imm12}u)")
        elif op == 0x1C:
            put(it, f"static_cast<int32_t>(clip.read({cycle}) & 0xFFFu)")
        elif op in (0x18, 0x1A, 0x1B):
            mac, r = f"mac.read({cycle})", f"static_cast<uint16_t>({vi(is_)})"
            put(it, {0x18: f"{mac} == {r}", 0x1A: f"static_cast<int32_t>({mac} & {r})",
                     0x1B: f"static_cast<int32_t>({mac} | {r})"}[op])
        elif op in (0x21, 0x25):
            put(it, str((self.pc + 16) // 8))
        elif op == 0x330:
            return out, source
        elif op == 0x331:
            return out, f"vu::rotate({source})"
        elif op == 0x334:
            out.append(f"const __m128 loaded = vu::load(data, {plain(is_)});")
            put(is_, f"static_cast<int16_t>({vi(is_)} + 1)")
            return out, "loaded"
        elif op == 0x336:
            put(is_, f"static_cast<int16_t>({vi(is_)} - 1)")
            return out, f"vu::load(data, {plain(is_)})"
        elif op == 0x335:
            store(plain(it), source)
            put(it, f"static_cast<int16_t>({vi(it)} + 1)")
        elif op == 0x337:
            put(it, f"static_cast<int16_t>({vi(it)} - 1)")
            store(plain(it), source)
        elif op in (0x338, 0x339, 0x33A):
            get = lambda reg, shift: f"vu::get<{self.low >> shift & 3}>(vu::clamp(v[{reg}]))"
            a, b = get(self.s, 21), get(self.t, 23)
            text = {0x338: f"vu::divide({a}, {b})", 0x339: f"vu::root({b})", 0x33A: f"vu::divideRoot({a}, {b})"}[op]
            fault = {0x338: f"vu::divideFault({a}, {b})", 0x339: f"vu::rootFault({b})", 0x33A: f"vu::divideRootFault({a}, {b})"}[op]
            out.append(f"q.start({cycle}, {13 if op == 0x33A else 7}u, {text}, {fault});")
        elif op == 0x33C:
            put(it, f"static_cast<int16_t>(vu::word<{self.low >> 21 & 3}>({source}))")
        elif op == 0x33D:
            return out, f"vu::words(static_cast<uint32_t>(static_cast<int32_t>(static_cast<int16_t>({vi(is_)}))))"
        elif op in (0x340, 0x341):
            if op == 0x340:
                out.append("r = (((r << 1) ^ (r >> 4 & 1u) ^ (r >> 22 & 1u)) & 0x7FFFFFu) | 0x3F800000u;")
            return out, "vu::words(r)"
        elif op in (0x342, 0x343):
            word = f"vu::word<{self.low >> 21 & 3}>({source})"
            out.append(f"r = 0x3F800000u | (({word}{' ^ r' if op == 0x343 else ''}) & 0x7FFFFFu);")
        elif op == 0x368:
            put(it, "state.top & 0x3FF")
        elif op == 0x369:
            put(it, "state.itop & 0x3FF")
        return out, None


class Program:
    def __init__(self, code, size, name, vu0=False):
        self.name, self.size, self.vu0 = name, size, vu0
        self.pairs = {}
        self.refused = {}
        for pc in range(0, size, 8):
            try:
                pair = Pair(code, pc)
                if pair.op in MEMORY if vu0 else pair.op == STATUS_SET or pair.op in STATUS_TESTS:
                    raise Unsupported("data memory" if vu0 else "status flags")
                self.pairs[pc] = pair
            except Unsupported as why:
                self.refused[pc] = str(why)
        self.find_blocks()
        self.find_flag_writers()

    def find_blocks(self):
        """A block starts at every place a program or a jump can arrive."""
        starts = {0} | (set() if self.vu0 else SENT_ENTRIES)
        for pc, p in self.pairs.items():
            if p.op == 0x08 and p.s & 15 == 0:  # a constant that may be a place to jump to
                starts.add((p.low & 0x7FF | p.low >> 10 & 0x7800) * 8)
            if p.branch:
                starts.add(pc + 16)
                if p.op not in (0x24, 0x25):
                    starts.add(p.target)
            if p.ends:
                starts.add(pc + 16)
        self.starts = {s for s in starts if s in self.pairs}
        self.loops = {p.target for p in self.pairs.values() if p.branch and p.op not in (0x24, 0x25) and p.target <= p.pc}

    def block(self, start):
        """Pairs of the block, with the delay slot of its branch or end."""
        out, pc = [], start
        while pc in self.pairs and (pc == start or pc not in self.starts):
            p = self.pairs[pc]
            out.append(p)
            if p.branch or p.ends:
                slot = self.pairs.get(pc + 8)
                if slot is None or slot.branch or slot.ends:
                    raise Unsupported(f"delay slot at {pc + 8:04x}")
                return out + [slot], True
            pc += 8
        return out, False

    def find_flag_writers(self):
        """FMAC instructions whose flags a test can see: walk back from it."""
        self.keep_mac, self.keep_status = set(), set()
        before = {}
        for start in self.starts:
            try:
                pairs, closed = self.block(start)
            except Unsupported:
                continue
            for a, b in zip(pairs, pairs[1:]):
                before.setdefault(b.pc, set()).add(a.pc)
            last = pairs[-1].pc
            after = []
            if not closed:
                after = [last + 8]
            else:
                b = pairs[-2]
                if b.op in (0x24, 0x25) or b.ends:
                    after = []
                else:
                    after = [b.target] + ([b.pc + 16] if b.op in CONDITIONAL else [])
            for a in after:
                before.setdefault(a, set()).add(last)
        entered = {p.pc + 16 for p in self.pairs.values() if p.op in (0x21, 0x25) or p.ends} | {0}
        for p in self.pairs.values():
            if p.op not in (0x18, 0x1A, 0x1B) and p.op not in STATUS_TESTS:
                continue
            status = p.op in STATUS_TESTS
            sticky = status and (p.op != 0x16 or p.imm12 & 0xFC0)
            keep = self.keep_status if status else self.keep_mac
            todo, seen = [(p.pc, 0)], set()
            while todo:
                pc, distance = todo.pop()
                if pc in entered and not status:
                    raise Unsupported(f"MAC flags at {p.pc:04x} come from outside")
                for a in before.get(pc, ()):
                    if (a, min(distance + 1, 9)) in seen:
                        continue
                    seen.add((a, min(distance + 1, 9)))
                    q = self.pairs[a]
                    if q.upper.fmac and q.upper.dest:
                        keep.add(a)
                        if distance + 1 >= MAX_FLAG_DISTANCE and not sticky:
                            continue
                    if sticky and q.op == STATUS_SET and distance + 1 >= MAX_FLAG_DISTANCE:  # replaced all sticky flags
                        continue
                    todo.append((a, distance + 1))

    # -- code for one block ---------------------------------------------------

    def emit_block(self, start):
        pairs, closed = self.block(start)
        needed = set()
        while True:
            lines, missing = self.try_block(pairs, closed, needed)
            if missing <= needed:
                return lines
            needed |= missing

    def try_block(self, pairs, closed, needed):
        """needed: pairs that must write down when their results are ready."""
        out, missing = [], set()
        k, segment = 0, 0  # cycles since `cycle` was last brought up to date
        writer = {}  # (kind, reg, lane) -> (segment, ready offset, pair index)
        cyc = lambda extra=0: f"cycle + {k + extra}u" if k + extra else "cycle"
        condition = None
        for index, p in enumerate(pairs):
            up = p.upper
            out.append(f"// {p.pc:04x}: {p.up:08x} {p.low:08x}")
            # waits
            fixed, moving = k, []
            keys = [("v", r, i) for reads in (up.reads, p.vf_reads) for r, d in reads.items() for i in lanes(d)]
            keys += [("i", r, 0) for r in p.vi_reads]
            for key in dict.fromkeys(keys):
                if key in writer:
                    seg, ready, who = writer[key]
                    if seg == segment:
                        fixed = max(fixed, ready)
                    elif index - who < 4:
                        moving.append(key)
                        missing.add(who)
                elif index < 3:
                    moving.append(key)
            stops = p.op in (0x338, 0x339, 0x33A, 0x33B, 0x36C)
            k = fixed
            if moving or stops:
                if k:
                    out.append(f"cycle += {k}u;")
                k, segment = 0, segment + 1
                if moving:
                    groups = {}
                    for kind, r, i in moving:
                        groups.setdefault((kind, r), []).append(i)
                    checks = [f"wait(ready{kind.upper()}[{r}]" + (f"[{i}]" if kind == "v" else "") + ");"
                              for (kind, r), ii in groups.items() for i in ii]
                    known = any(key in writer for key in moving)
                    text = " ".join(checks)
                    out.append(text if known else f"if (busy > cycle) {{ {text} }}")
                if p.op in (0x338, 0x339, 0x33A, 0x33B):
                    out.append("cycle = q.wait(cycle);")
            now = cyc()
            if p.op == 0x36C:
                r = p.s & 15
                out.append(f"cycle = kick.begin(cycle, static_cast<uint32_t>(vi[{r}]) * 16u);" if r else "cycle = kick.begin(cycle, 0u);")
            # upper value, from the old registers
            body = []
            if up.uses_q and up.dest and (up.target != 0 or p.pc in self.keep_mac | self.keep_status):
                body.append(f"const __m128 Q = q.read({now});")
            wants = up.value and up.dest and up.target != 0
            if up.value and up.dest and (wants or p.pc in self.keep_mac | self.keep_status):
                body.append(f"const __m128 result = {up.value};")
                if p.pc in self.keep_mac:
                    body.append(f"mac.write({now}, vu::macFlags(result, {up.dest}u));")
                if p.pc in self.keep_status:
                    body.append(f"status.write({now}, vu::macFlags(result, {up.dest}u), {str(p.op != STATUS_SET).lower()});")
            if p.op == STATUS_SET:
                body.append(f"status.set({now}, {p.imm12 & 0xFC0}u);")
            if up.clip:
                body.append(f"clipWork = ((clipWork << 6) | {up.clip}) & 0xFFFFFFu;")
            if p.op == 0x11:
                body.append(f"clipWork = {p.low & 0xFFFFFF}u;")
            if up.clip or p.op == 0x11:
                body.append(f"clip.write({now}, clipWork);")
            # branch condition and the value a following branch may still see
            if p.branch and p.op in CONDITIONAL:
                before = pairs[index - 1] if index else None

                def operand(r):
                    if not r:
                        return "0"
                    if before is None:
                        return f"static_cast<int16_t>(oldReg == {r} ? oldValue : vi[{r}])"
                    if before.vi_write == r and before.delays:
                        return "static_cast<int16_t>(old)"
                    return f"static_cast<int16_t>(vi[{r}])"
                condition = CONDITIONAL[p.op].format(s=operand(p.s & 15), t=operand(p.t & 15))
                body.append(f"taken = {condition};")
            elif p.op in (0x24, 0x25):
                r = p.s & 15
                body.append(f"pc = (static_cast<uint32_t>(static_cast<uint16_t>({f'vi[{r}]' if r else '0'})) * 8u) & 0x3FFFu;")
            follower = pairs[index + 1] if index + 1 < len(pairs) else None
            if p.delays and p.vi_write and (follower and follower.op in CONDITIONAL):
                body.append(f"old = vi[{p.vi_write}];")
            if follower is None:
                body.append(f"oldReg = {p.vi_write if p.delays else 0};" + (f" oldValue = vi[{p.vi_write}];" if p.delays and p.vi_write else ""))
            text, value = p.lower_text(now)
            body += text
            if value and p.vf_write and not p.dropped:
                r, d = p.vf_write
                body.append(f"v[{r}] = {value};" if d == 15 else f"v[{r}] = _mm_blend_ps(v[{r}], {value}, {blend(d)});")
            if wants:
                r = up.target
                place = "acc" if r == "acc" else f"v[{r}]"
                body.append(f"{place} = result;" if up.dest == 15 else f"{place} = _mm_blend_ps({place}, result, {blend(up.dest)});")
            if p.immediate:
                body.append(f"I = _mm_set1_ps(vu::number(0x{p.low:08x}u));")
            if body:
                out.append("{ " + "\n  ".join(body) + " }")
            # when results are ready
            writes = []
            if p.vf_write and not p.dropped:
                writes.append(("v", p.vf_write[0], lanes(p.vf_write[1]), p.vf_latency))
            if up.target not in (None, "acc", 0) and up.dest:
                writes.append(("v", up.target, lanes(up.dest), 4))
            if p.vi_write:
                writes.append(("i", p.vi_write, [0], p.vi_latency))
            for kind, r, ii, latency in writes:
                for i in ii:
                    writer[(kind, r, i)] = (segment, k + latency, index)
                if index in needed:
                    out.append(self.note(kind, r, ii, cyc(latency)))
            k += 1
        # what the next block may have to wait for
        late = []
        for (kind, r, i), (seg, ready, who) in writer.items():
            if who in needed:
                if len(pairs) - who <= 3:
                    late.append(None)
                continue
            if seg == segment and ready > k or seg != segment and len(pairs) - who <= 3:
                if seg == segment:
                    late.append(ready)
                    out.append(self.note(kind, r, [i], f"cycle + {ready}u"))
                else:
                    missing.add(who)
            elif len(pairs) <= 3:  # an older, later time may still be written down
                out.append(self.note(kind, r, [i], "0u"))
        if late:
            out.append(f"busy = cycle + {max([k + 3] + [x for x in late if x])}u;")
        out.append(f"cycle += {k}u;")
        if closed:
            b = pairs[-2]
            following = b.pc + 16
            if b.ends:
                goes = {None: str(following)}.get(b.op if b.branch else None)
                if b.op in CONDITIONAL:
                    goes = f"taken ? {b.target}u : {following}u"
                elif b.op in (0x24, 0x25):
                    goes = "pc"
                elif b.branch:
                    goes = f"{b.target}u"
                out.append(f"pc = {goes}; goto finish;")
            elif b.op in CONDITIONAL:
                out.append(f"if (taken) {self.go(b.target)}")
                out.append(self.go(following))
            elif b.op in (0x24, 0x25):
                out.append("goto dispatch;")
            else:
                out.append(self.go(b.target))
        else:
            out.append(self.go(pairs[-1].pc + 8))
        return out, missing

    @staticmethod
    def note(kind, r, ii, text):
        if kind == "i":
            return f"readyI[{r}] = {text};"
        return " ".join(f"readyV[{r}][{i}] = {text};" for i in ii)

    def go(self, pc):
        return f"goto L{pc:04x};" if pc in self.starts and pc not in self.refused else f"{{ pc = {pc}u; goto leave; }}"

    def emit(self):
        out = ['#include "vu_support.h"', "", "// Made by tools/recomp/vu_convert.py from the game's own code. Do not publish.",
               f"bool {self.name}(VU1State &state, uint8_t *data, const vu::Sink &sink, uint32_t limit)", "{",
               "vu::Status status{state.status};" if self.vu0 else "vu::Kick kick{data, sink};",
               "const vu::FloatMode mode;", "__m128 v[32];", "int32_t vi[16];",
               "for (int i = 0; i < 32; ++i) v[i] = _mm_loadu_ps(state.vf[i]);",
               "v[0] = _mm_set_ps(1.0f, 0.0f, 0.0f, 0.0f);",
               "std::memcpy(vi, state.vi, sizeof vi); vi[0] = 0;",
               "__m128 acc = _mm_loadu_ps(state.acc), I = _mm_set1_ps(state.i);",
               "vu::Quotient q{state.q}; vu::Delayed clip, mac; clip.now = state.clip & 0xFFFFFFu; mac.now = state.mac;",
               "uint32_t clipWork = clip.now, r = state.r, pc = state.pc, cycle = 0u, busy = 0u;",
               "uint32_t readyV[32][4] = {}, readyI[16] = {};",
               "int32_t old = 0, oldReg = 0, oldValue = 0; bool taken = false, ended = false;",
               "const auto wait = [&cycle](uint32_t ready) { cycle = std::max(cycle, ready); };",
               "dispatch: if (cycle > limit) goto leave;", "switch (pc) {"]
        blocks, usable = [], []
        for start in sorted(self.starts):
            try:
                body = self.emit_block(start)
            except Unsupported as why:
                self.refused[start] = str(why)
        for start in sorted(self.starts):
            if start in self.refused:
                continue
            body = self.emit_block(start)
            usable.append(start)
            blocks.append(f"L{start:04x}:")
            if start in self.loops:
                blocks.append(f"if (cycle > limit) {{ pc = {start}u; goto leave; }}")
            blocks += body
        out += [f"case {s}: goto L{s:04x};" for s in usable]
        out += ["default: goto leave; }"] + blocks
        out += ["finish: ended = true;", "leave:",
                "q.wait(0u); state.status = status.finish(q);" if self.vu0 else "if (kick.length != 0u) kick.send();",
                "for (int i = 1; i < 32; ++i) _mm_storeu_ps(state.vf[i], v[i]);",
                "std::memcpy(state.vi, vi, sizeof vi);", "_mm_storeu_ps(state.acc, acc);",
                "state.i = _mm_cvtss_f32(I); q.wait(0u); state.q = q.now; clip.finish(); state.clip = clip.now;",
                "mac.finish(); state.mac = mac.now; state.r = r; state.pc = pc; state.cycles += cycle;",
                "return ended;", "}", ""]
        return "\n".join(out)


def find_uploads(image):
    """Code uploads (VIF MPG) in a file: [(address, code)], in file order."""
    out, at = [], 0
    while at + 8 <= len(image):
        word, = struct.unpack_from("<I", image, at)
        count, address = word >> 16 & 255 or 256, (word & 0xFFFF) * 8
        body = image[at + 4:at + 4 + count * 8]
        if word >> 24 & 0x7F == 0x4A and address + count * 8 <= 0x4000 and at % 8 == 4 and len(body) == count * 8 and plausible(body):
            out.append((address, body))
            at += 4 + count * 8
        else:
            at += 4
    return out


def plausible(body):
    """Most upper halves of real code are plain instructions."""
    good = 0
    for at in range(0, len(body), 8):
        try:
            Pair(body, at)
            good += 1
        except Unsupported:
            pass
    return good * 8 >= len(body) * 0.95


def images(image):
    """Uploads grouped by the memory they fill: a new one starts at address 0."""
    out = []
    for address, body in find_uploads(image):
        if address == 0 or not out:
            out.append([])
        out[-1].append((address, body))
    return out


def programs(uploads):
    """The shared part and every ending as complete programs: [(code, base size)]."""
    base, counts = b"", {}
    for address, body in uploads:
        if address == len(base):  # the first ending is joined too, and cut off below
            base += body
        counts.setdefault(address, []).append(body)
    split = max((a for a, b in counts.items() if len(b) > 1), default=None)
    if split is None:
        return [(base, len(base))]
    base = base[:split]
    return [(base + body, split) for body in counts[split]]


def fnv(data):
    h = 0xCBF29CE484222325
    for word, in struct.iter_unpack("<Q", data):
        h = ((h ^ word) * 0x100000001B3) & 0xFFFFFFFFFFFFFFFF
    return h


def main():
    if len(sys.argv) != 3:
        sys.exit(__doc__)
    with open(sys.argv[1], "rb") as f:
        *small, main_image = images(f.read())
    os.makedirs(sys.argv[2], exist_ok=True)
    declared = []

    def convert(n, code, split, vu0):
        name = f"convertedVu0_{n}" if vu0 else f"convertedVu{n}"
        program = Program(code, len(code), name, vu0)
        text = program.emit()
        with open(os.path.join(sys.argv[2], f"vu0_{n}.cpp" if vu0 else f"vu_{n}.cpp"), "w") as f:
            f.write(text)
        declared.append(f"bool {name}(VU1State &, uint8_t *, const vu::Sink &, uint32_t);")
        print(f"{'VU0 ' if vu0 else ''}program {n}: {len(code) // 8} instruction pairs, {len(program.starts)} blocks, "
              f"{len(program.refused)} left to the interpreter {sorted(set(program.refused.values()))}")
        return f"{{0x{fnv(code[:split]):016x}ull, 0x{fnv(code[split:]):016x}ull, {split}u, {len(code) - split}u, {name}}},"

    rows = [convert(n, code, split, False) for n, (code, split) in enumerate(programs(main_image))]
    rows0 = [convert(n, *programs(group)[0], True) for n, group in enumerate(small)]
    with open(os.path.join(sys.argv[2], "vu_table.cpp"), "w") as f:
        f.write(TABLE % ("\n".join(declared), "\n".join(rows), "\n".join(rows0)))


TABLE = """#include "vu_support.h"

#include <vector>

%s

namespace
{
using Function = bool (*)(VU1State &, uint8_t *, const vu::Sink &, uint32_t);
struct Entry { uint64_t base, ending; uint32_t split, size; Function function; };
const std::vector<Entry> kEntries = {
%s
};
const std::vector<Entry> kEntries0 = {
%s
};

uint64_t hash(const uint8_t *at, uint32_t size)
{
    uint64_t h = 0xCBF29CE484222325ull;
    for (uint32_t i = 0u; i < size; i += 8u)
    {
        uint64_t word;
        std::memcpy(&word, at + i, 8u);
        h = (h ^ word) * 0x100000001B3ull;
    }
    return h;
}
}

namespace
{
struct Choice { uint64_t seen = ~0ull; Function function = nullptr; };

Function choose(Choice &last, const std::vector<Entry> &entries, const uint8_t *code, uint64_t generation)
{
    if (last.seen != generation)
    {
        last = {generation, nullptr};
        for (const Entry &e : entries)
            if (e.base == hash(code, e.split) && e.ending == hash(code + e.split, e.size))
                last.function = e.function;
    }
    return last.function;
}
}

bool runConvertedVu(const uint8_t *code, uint64_t generation, VU1State &state, uint8_t *data, const vu::Sink &sink,
                    uint32_t maxCycles)
{
    static Choice last;
    const Function function = choose(last, kEntries, code, generation);
    return function != nullptr && function(state, data, sink, maxCycles);
}

bool runConvertedVu0(const uint8_t *code, uint64_t generation, VU1State &state, uint32_t maxCycles)
{
    static Choice last;
    static const vu::Sink none;
    const Function function = choose(last, kEntries0, code, generation);
    return function != nullptr && function(state, nullptr, none, maxCycles);
}
"""

if __name__ == "__main__":
    main()
