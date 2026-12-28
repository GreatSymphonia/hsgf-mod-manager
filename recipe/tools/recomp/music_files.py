#!/usr/bin/env python3
"""Prepare Hot Shots Golf 3's music for the Music row of the Windows port trial.

Usage: python tools/recomp/music_files.py HSGF.iso HSG3.iso FILES_DIR

Both games keep a song as a sequence, an instrument list and samples, in the same formats. This puts Hot Shots
Golf 3's songs into archives named like Hot Shots Golf Fore!'s, in FILES_DIR/MUSIC/HSG3/: ANY/ holds the songs for
menus and events, SEASON0/ to SEASON3/ those of the shared courses, which have one song per season. music.h has the
game side. The disc images are only read. The results are Sony's music: never put them in Git or in a release.
"""

import os
import struct
import sys
import tempfile
from multiprocessing import Pool

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path[:0] = [os.path.join(HERE, "..", "costume"), os.path.join(HERE, "..", "xb-tools")]
import isopatch  # noqa: E402
import xe  # noqa: E402

# Fore!'s song: Hot Shots Golf 3's song. What each is for is in docs/analysis/assets/hsg3-music.md.
SONGS = {
    "s_00": "s_1",  # title
    "s_01": "s_2",  # main menu
    "s_02": "s_3",  # course and character select
    "s_03": "s_11",  # VS mode
    "s_04": "s_10",  # scorecard; "Relax", which Hot Shots Golf 3 plays only in its sound test
    "s_05": "s_9",  # VS scoreboard; there, a tournament's third kind of result
    "s_06": "s_8",  # tournament complete; there, the results
    "s_07": "s_7",  # good job; there, a tournament won
    "s_08": "s_6",  # status; there, character profiles
    "s_09": "s_12",  # VTR
    "s_10": "s_5",  # shop
    "s_11": "s_11",  # sudden death
}
MENU = [f"s_{i:02}" for i in range(11)]  # MENU/M_SND/SND00 to SND10
IN_ROUND = ["s_04", "s_05", "s_06", "s_09", "s_11"]
COURSES = 5  # Mt. Sakura, Aloha Beach, Western Valley, Bagpipe and United Forest have the same numbers
SONG_ROOM = 0x18C800 - 0x12A800  # sound memory for a song's samples


def replace_files(archive, new):
    """The archive with other contents, stored without packing. `new`: {end of the name: bytes}."""
    count = struct.unpack_from("<I", archive, 4)[0]
    unpacked, packed = struct.unpack_from("<II", archive, 8 + 8 * count)
    start = 16 + 8 * count
    table = archive[start:start + (packed - 8 if packed else unpacked)]
    names, at = (xe.lz(archive, start, unpacked)[0] if packed else table), 0
    entries, body, place = b"", b"", start + len(table)
    for _ in range(count):
        name = names[at + 2:at + 2 + names[at]].decode("latin-1")
        at += names[at] + 3
        data = new[name.rsplit(".", 1)[1].lower()]
        fill = -place % 4
        body += bytes(fill) + struct.pack("<II", len(data), 0) + data
        entries += struct.pack("<II", len(data), 2 << 28 | (place + fill) // 4)
        place += fill + 8 + len(data)
    out = archive[:8] + entries + struct.pack("<II", unpacked, packed) + table + body
    return out + bytes(-len(out) % 16)


def read_disc(path, wanted):
    """{name: contents} of the files for which wanted(name) is true."""
    found = {}
    with open(path, "rb") as disc:
        for name, _, _, sector, size, folder in isopatch.iso_records(disc):
            name = name.split(";")[0].lstrip("\\").replace("\\", "/").upper()
            if not folder and wanted(name):
                disc.seek(2048 * sector)
                found[name] = disc.read(size)
    return found


def unpack(archive):
    with tempfile.NamedTemporaryFile(suffix=".xb") as file:
        file.write(archive)
        file.flush()
        return {name.replace("\\", "/").rsplit("/", 1)[-1].lower(): data for name, data in xe.parse(file.name)}


def jobs():
    """(folder, file on Fore!'s disc, Hot Shots Golf 3's song)"""
    for i, song in enumerate(MENU):
        yield "ANY", f"MENU/M_SND/SND{i:02}.XB", SONGS[song]
    for song in IN_ROUND:
        for part in ("_SQ", "_BD") if song > "s_05" else ("",):
            yield "ANY", f"SND/BGM/{song.upper()}{part}.XB", SONGS[song]
    for course in range(1, COURSES + 1):
        for season in range(4):  # Fore! has one song for spring and summer and one for fall and winter
            for part in ("_SQ", "_BD"):
                yield f"SEASON{season}", f"SND/BGM/C{course:02}_{season // 2 + 1}{part}.XB", f"c{course}_{season + 1}"


def main():
    if len(sys.argv) != 4:
        sys.exit(__doc__)
    fore, third, files = sys.argv[1:]
    work = list(jobs())
    targets = {target for _, target, _ in work}
    ours = read_disc(fore, targets.__contains__)
    if targets - set(ours):
        sys.exit(f"not on {fore}: {sorted(targets - set(ours))}")
    theirs = read_disc(third, lambda name: name.startswith("MENU/M_SND/SND"))
    with Pool(min(8, os.cpu_count() or 1)) as pool:
        songs = {name: data for part in pool.map(unpack, theirs.values()) for name, data in part.items()}
    for folder, target, song in work:
        parts = {end: songs[f"{song}.{end}"] for end in ("hd", "sq", "bd")}
        if parts["hd"][12:16] != b"SShd" or parts["sq"][12:16] != b"SSsq" or len(parts["bd"]) > SONG_ROOM:
            sys.exit(f"{song} is not a song this game can play")
        path = os.path.join(files, "MUSIC", "HSG3", folder, *target.split("/"))
        os.makedirs(os.path.dirname(path), exist_ok=True)
        with open(path, "wb") as out:
            out.write(replace_files(ours[target], parts))
    print(f"{len(work)} files in {os.path.join(files, 'MUSIC', 'HSG3')}")


if __name__ == "__main__":
    main()
