#!/usr/bin/env python3
"""Write a ninja file that compiles converted code against PS2Recomp's runtime.

Usage: python tools/recomp/make_build.py CPP_DIR TOOL_BUILD_DIR OUT_DIR [-O0|-O1|-O2]

A TOOL_BUILD_DIR configured for Windows gives a Windows build (game.exe).

CPP_DIR is PS2Recomp's output, TOOL_BUILD_DIR its CMake build folder (compiler
flags come from its compile_commands.json). Any .cpp next to this script is
compiled too, and so are the vertex programs of vu_convert.py in CPP_DIR/../vu.
CPP_DIR/../game/cpp, when present, holds GAME.BIN's functions;
the port swaps them in when the game loads that file. Functions are grouped into files of similar size, because
starting the compiler 5,500 times costs more than the code itself.
CPP_DIR/../icon.ico, when present, becomes the icon of a Windows build.
"""

import glob
import json
import os
import re
import sys

BATCH = 700_000  # bytes of source per compiler run


def write_changed(path, text):
    """Write a file only when its text differs, so ninja does not rebuild everything."""
    if os.path.exists(path):
        with open(path) as fh:
            if fh.read() == text:
                return
    with open(path, "w") as fh:
        fh.write(text)


def write_table(folder, name, out, header):
    """Turn PS2Recomp's table initialiser into a plain list the port can apply or undo."""
    with open(os.path.join(folder, "register_functions.cpp")) as fh:
        rows = re.findall(r"FunctionTable\[\d+\] = (\S+); // (0x[0-9a-f]+)", fh.read())
    text = "".join(f"    {{{address}u, {function}}},\n" for function, address in rows)
    path = os.path.join(out, f"table_{name}.cpp")
    write_changed(path, f'#include "{header}"\n'
                        f"extern const FunctionEntry table_{name}[] = {{\n{text}}};\n"
                        f"extern const unsigned table_{name}_size = {len(rows)}u;\n")
    return path


def make_batches(folder, name, out):
    """Write files that each include converted functions of similar total size."""
    batches, size = [[]], 0
    for path in sorted(glob.glob(os.path.join(folder, "hsgf_*.cpp"))):
        if size > BATCH:
            batches.append([])
            size = 0
        batches[-1].append(path)
        size += os.path.getsize(path)
    units = []
    for i, paths in enumerate(batches):
        units.append(os.path.join(out, f"{name}_{i:03}.cpp"))
        write_changed(units[-1], "".join(f'#include "{p}"\n' for p in paths))
    return units


def main():
    if len(sys.argv) not in (4, 5):
        print(__doc__)
        return 2
    cpp, tool, out = (os.path.abspath(p) for p in sys.argv[1:4])
    level = sys.argv[4] if len(sys.argv) == 5 else "-O1"
    with open(os.path.join(tool, "compile_commands.json")) as fh:
        command = next(c["command"] for c in json.load(fh)
                       if "ps2EntryRunner.dir" in c["command"] and "Unity" in c["file"])
    compiler = command.split()[0]
    flags = " ".join(re.findall(r"(?<=\s)(?:-D|-I)\S+", command)) + f" -I{cpp} -std=gnu++20 -msse4.1 -w {level}"
    os.makedirs(out, exist_ok=True)
    here = os.path.dirname(os.path.abspath(__file__))
    header = os.path.join(here, "function_table.h")
    units = make_batches(cpp, "batch", out) + [write_table(cpp, "main", out, header)]
    game = os.path.join(os.path.dirname(cpp), "game", "cpp")
    game_units = []
    if os.path.isdir(game):
        game_units = make_batches(game, "game", out) + [write_table(game, "game", out, header)]
    with open(os.path.join(tool, "build.ninja")) as fh:
        rule = re.search(r"build ps2xRuntime/ps2EntryRunner(\.exe)?[: ].*?\n\n", fh.read(), re.S)
    libs = re.search(r"LINK_LIBRARIES = (.*)", rule[0])[1]
    windows = rule[1] or ""
    if windows:  # cross-compiled: static, and object files with many sections
        libs = re.search(r"LINK_FLAGS = (.*)", rule[0])[1] + " " + libs
        flags += " -Wa,-mbig-obj"
        # raylib and user32 both have a CloseWindow and a ShowCursor: raylib's must be found first.
        words = libs.split()
        libs = " ".join([w for w in words if not w.startswith("-l")] + [w for w in words if w.startswith("-l")])
    libs = re.sub(r"(?<!\S)(?=(?:ps2x|_deps|parallel-gs)\S+\.a)", tool + "/", libs)
    units += sorted(glob.glob(os.path.join(here, "*.cpp")))
    source = os.path.join(os.path.dirname(re.search(r"-I(\S+ps2xRuntime/include)", command)[1]), "src")
    units += [os.path.join(source, "main.cpp"), os.path.join(source, "lib", "ps2_debug_panel.cpp")]
    header = os.path.join(out, "pre.hpp")  # precompiled
    write_changed(header, "".join(f'#include "{h}"\n' for h in (
        "ps2_runtime_macros.h", "ps2_runtime.h", "ps2_recompiled_functions.h",
        "ps2_recompiled_stubs.h", "ps2_syscalls.h", "ps2_stubs.h")))
    if game_units:  # its own copy: GAME.BIN has a different function header
        with open(header) as fh:
            write_changed(os.path.join(out, "pregame.hpp"), fh.read())
    with open(os.path.join(out, "build.ninja"), "w") as fh:
        fh.write(f"cxx = {compiler}\nflags = {flags}\n"
                 "rule pch\n  command = $cxx $flags -x c++-header $in -o $out\n"
                 "rule cc\n  command = $cxx $flags -MD -MF $out.d -include pre.hpp -c $in -o $out\n"
                 "  depfile = $out.d\n  deps = gcc\n"
                 f"rule ccgame\n  command = $cxx -I{game} $flags -MD -MF $out.d -include pregame.hpp -c $in -o $out\n"
                 "  depfile = $out.d\n  deps = gcc\n"
                 f"rule ccvu\n  command = $cxx $flags -O2 -frounding-math -I{here} -MD -MF $out.d -c $in -o $out\n"
                 "  depfile = $out.d\n  deps = gcc\n"
                 "rule link\n  command = $cxx -o $out $in $libs\n"
                 f"build pre.hpp.gch: pch pre.hpp | {cpp}/ps2_recompiled_functions.h {cpp}/ps2_recompiled_stubs.h\n")
        objects = []
        if game_units:
            fh.write(f"build pregame.hpp.gch: pch pregame.hpp | {game}/ps2_recompiled_functions.h\n"
                     f"  flags = -I{game} $flags\n")
        for unit in game_units:
            obj = os.path.basename(unit)[:-4] + ".o"
            objects.append(obj)
            fh.write(f"build {obj}: ccgame {unit} | pregame.hpp.gch\n")
        for unit in units:
            obj = os.path.basename(unit)[:-4] + ".o"
            objects.append(obj)
            fh.write(f"build {obj}: cc {unit} | pre.hpp.gch\n")
        for unit in sorted(glob.glob(os.path.join(os.path.dirname(cpp), "vu", "*.cpp"))):
            obj = os.path.basename(unit)[:-4] + ".o"
            objects.append(obj)
            fh.write(f"build {obj}: ccvu {unit}\n")
        icon = os.path.join(os.path.dirname(cpp), "icon.ico")
        if windows and os.path.isfile(icon):  # GLFW gives its window the icon with this name
            write_changed(os.path.join(out, "icon.rc"), f'GLFW_ICON ICON "{icon}"\n')
            windres = re.sub(r"[^/-]+$", "windres", compiler)
            fh.write(f"rule icon\n  command = PATH={os.path.dirname(compiler)}:$$PATH {windres} $in $out\nbuild icon.o: icon icon.rc | {icon}\n")
            objects.append("icon.o")
        fh.write(f"build game{windows}: link {' '.join(objects)}\n  libs = {libs}\n")
    print(f"{len(units)} files, {len(game_units)} for GAME.BIN")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
