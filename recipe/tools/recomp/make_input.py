#!/usr/bin/env python3
"""Prepare the input PS2Recomp needs from our function lists.

Usage: python tools/recomp/make_input.py PS2RECOMP_DIR OUT_DIR

Reads work/iso, data/{exe,system}-functions.csv and data/hardware-functions.csv.
Writes to OUT_DIR:
  hsgf.elf       main executable, SYSTEM.BIN, MENU.BIN and OFFMN.BIN together, with
                 code and data in separate sections (only for conversion)
  functions.csv  function list in PS2Recomp's Ghidra export format
  config.toml    settings, with Sony functions bound to PS2Recomp's versions
and the same three files in OUT_DIR/game for GAME.BIN, which is converted on
its own because it loads over MENU.BIN and OFFMN.BIN.
"""

import csv
import os
import re
import struct
import sys

ROOT = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
sys.path.insert(0, os.path.join(ROOT, "tools"))
import game_inventory as gi  # noqa: E402

ENTRY = 0x100008
LISTS = {"SCUS": "exe-functions.csv", "SYSTEM": "system-functions.csv"}
SCANNED = ["MENU", "OFFMN"]  # no CSV yet; these two can be loaded together
# Files that load over the ones above. Each is converted separately and the port
# swaps function tables. MOVIE and ONMN (scrambled code) are not done.
SWAPPED = {"GAME": "game-functions.csv"}


def sections(img):
    """Return (start, end, is_code) for the whole file, in address order."""
    out, at = [], img.base
    for low, high in img.code:
        if at < low:
            out.append((at, low, False))
        out.append((low, high, True))
        at = high
    if at < img.limit:
        out.append((at, img.limit, False))
    return out


def make_elf(images, entry=ENTRY):
    """Return an ELF file with one load segment per image and one section per range."""
    names = b"\0.text\0.data\0.shstrtab\0"
    phoff, body = 52, b""
    start = (phoff + 32 * len(images) + 127) & ~127
    phs, shs = [], [struct.pack("<10I", *[0] * 10)]
    for img in images:
        off = start + len(body)
        phs.append(struct.pack("<8I", 1, off, img.base, img.base, len(img.data), len(img.data), 7, 0x80))
        for low, high, code in sections(img):
            shs.append(struct.pack("<10I", 1 if code else 7, 1, 6 if code else 3, low,
                                   off + low - img.base, high - low, 0, 0, 16, 0))
        body += img.data + bytes(-len(img.data) % 128)
    shs.append(struct.pack("<10I", 13, 3, 0, 0, start + len(body), len(names), 0, 0, 1, 0))
    body += names + bytes(-len(names) % 16)
    head = struct.pack("<16sHHIIIIIHHHHHH", b"\x7fELF\x01\x01\x01" + bytes(9), 2, 8, 1, entry, phoff,
                       start + len(body), 0x20924001, 52, 32, len(phs), 40, len(shs), len(shs) - 1)
    return (head + b"".join(phs)).ljust(start, b"\0") + body + b"".join(shs)


def runtime_handlers(folder):
    """Return the names PS2Recomp's runtime implements."""
    with open(os.path.join(folder, "ps2xRuntime", "include", "ps2_call_list.h")) as fh:
        text = fh.read()
    return set(re.findall(r"\bX\((\w+)\)", text))


def bindings(rows, handlers):
    """Return the stub list: Sony functions the runtime has, and no-ops for the rest we drop."""
    out = []
    for row in rows:
        if row["sdk_name"] in handlers:
            out.append(f"{row['sdk_name']}@{row['address']}")
        elif row["area"] in ("cache", "tlb") or row["name"] == "kernel_library_init":
            out.append(f"ret0@{row['address']}")
    return out


def listed(path):
    """Return (name, start, size) for each row of a function list in data/."""
    with open(os.path.join(ROOT, "data", path), newline="") as fh:
        return [(row["name"], int(row["address"], 16), int(row["size"])) for row in csv.DictReader(fh)]


def write_set(out, images, functions, stubs, entry=ENTRY):
    """Write one converter input: the ELF, the function list and the settings."""
    os.makedirs(os.path.join(out, "cpp"), exist_ok=True)
    with open(os.path.join(out, "hsgf.elf"), "wb") as fh:
        fh.write(make_elf(images, entry))
    with open(os.path.join(out, "functions.csv"), "w") as fh:
        fh.write("Name,Start,End,Size\n")
        fh.writelines(f"{n},{start:#x},{start + size:#x},{size}\n" for n, start, size in functions)
    with open(os.path.join(out, "config.toml"), "w") as fh:
        fh.write(f'[general]\ninput = "{out}/hsgf.elf"\nghidra_output = "{out}/functions.csv"\n'
                 f'output = "{out}/cpp"\nsingle_file_output = false\noutput_worker_threads = 6\n'
                 'patch_syscalls = false\npatch_cop0 = false\npatch_cache = true\nskip = []\nstubs = [\n')
        fh.writelines(f'  "{s}",\n' for s in stubs)
        fh.write("]\n")


def main():
    if len(sys.argv) != 3:
        print(__doc__)
        return 2
    tool, out = sys.argv[1], os.path.abspath(sys.argv[2])
    program = gi.Program(os.path.join(ROOT, "work", "iso"))
    images = program.images
    # The prefix keeps names like malloc apart from the host's own.
    functions = [(f"hsgf_{n}", start, size) for path in LISTS.values() for n, start, size in listed(path)]
    functions += [(f"hsgf_sub_{start:x}", start, end - start)
                  for name in SCANNED for start, end in sorted(program.funcs[name].items())]
    with open(os.path.join(ROOT, "data", "hardware-functions.csv"), newline="") as fh:
        stubs = bindings(list(csv.DictReader(fh)), runtime_handlers(tool))
    write_set(out, [images[name] for name in [*LISTS, *SCANNED]], functions, stubs)
    for name, path in SWAPPED.items():
        rows = [(f"hsgf_{name.lower()}_{n}", start, size) for n, start, size in listed(path)]
        write_set(os.path.join(out, name.lower()), [images[name]], rows, [], rows[0][1])
        print(f"{name}: {len(rows)} functions")
    print(f"{len(functions)} functions, {len(stubs)} bound: {sum(not s.startswith('ret0') for s in stubs)} "
          f"to the runtime, {sum(s.startswith('ret0') for s in stubs)} to do nothing")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
