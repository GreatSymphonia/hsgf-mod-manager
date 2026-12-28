#!/usr/bin/env python3
"""Copy the files a modified disc image changes into a folder the port can use.

Usage: python tools/recomp/files_from_iso.py ORIGINAL.iso MODIFIED.iso OUT_DIR [PREFIX...]

Compares both images file by file and writes each changed file to OUT_DIR under
its disc path. PREFIX limits it to paths that start with one of them, such as
PC/PC21. Both images are only read. The port uses OUT_DIR when HSGF_FILES names
it. Program files (ZZBIN and the main executable) are listed but not copied:
their code is already converted, so changes to it have no effect there.
"""

import os
import sys

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, os.path.join(HERE, "..", "costume"))
import isopatch  # noqa: E402

CHUNK = 1 << 20


def listing(image):
    """Disc path -> (first sector, size) for every file."""
    return {path.split(";")[0].strip("\\").replace("\\", "/").upper(): (sector, size)
            for path, _, _, sector, size, folder in isopatch.iso_records(image) if not folder}


def same(a, at_a, b, at_b, size):
    a.seek(at_a * isopatch.SECTOR)
    b.seek(at_b * isopatch.SECTOR)
    while size > 0:
        n = min(size, CHUNK)
        if a.read(n) != b.read(n):
            return False
        size -= n
    return True


def is_program(path):
    return path.startswith("ZZBIN/") or "/" not in path


def changed_files(original, modified, prefixes=()):
    old, new = listing(original), listing(modified)
    out = []
    for path in sorted(new):
        if prefixes and not path.startswith(tuple(p.upper().strip("/") for p in prefixes)):
            continue
        sector, size = new[path]
        if path not in old or old[path][1] != size or not same(original, old[path][0], modified, sector, size):
            out.append((path, sector, size, path in old))
    return out


def main():
    if len(sys.argv) < 4:
        sys.exit(__doc__)
    out = sys.argv[3]
    copied = 0
    with open(sys.argv[1], "rb") as original, open(sys.argv[2], "rb") as modified:
        for path, sector, size, known in changed_files(original, modified, sys.argv[4:]):
            if is_program(path) or not known:
                print(f"skipped {path}: " + ("program file" if known else "not on the original disc"))
                continue
            target = os.path.join(out, *path.split("/"))
            os.makedirs(os.path.dirname(target), exist_ok=True)
            modified.seek(sector * isopatch.SECTOR)
            with open(target, "wb") as f:
                f.write(modified.read(size))
            copied += 1
    print(f"{copied} files written to {out}")


if __name__ == "__main__":
    main()
