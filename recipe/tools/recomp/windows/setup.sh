#!/usr/bin/env bash
# Set up and build PS2Recomp's runtime for Windows, cross-compiled on Linux.
#
# Usage: tools/recomp/windows/setup.sh PS2RECOMP_DIR LINUX_BUILD_DIR OUT_DIR
#
# The compiler comes from the nixpkgs version pinned in shell.nix of the trial
# and is linked into OUT_DIR; nothing is installed. Library sources are reused
# from LINUX_BUILD_DIR/_deps. Run it where cmake and ninja are available. Then:
#   python tools/recomp/make_build.py CPP_DIR OUT_DIR/build OUT_DIR/obj
#   ninja -C OUT_DIR/obj        # gives game.exe
# Set PS2X_PARALLEL_GS_DIR to a paraLLEl-GS checkout to draw on the graphics card,
# PS2X_SDL_DIR to an SDL 3 checkout for controllers, and PS2X_FFMPEG_DIR to the output
# folder of ffmpeg.sh for movies.
set -e
[ $# = 3 ] || { sed -n 2,13p "$0"; exit 2; }
source=$(realpath "$1"); deps=$(realpath "$2")/_deps; mkdir -p "$3"; out=$(realpath "$3")
pkgs='(builtins.getFlake "github:NixOS/nixpkgs/2ced669bc364aaadc953d5891c0d3edb6f521a00").legacyPackages.x86_64-linux.pkgsCross.mingwW64'
nix build --impure --expr "$pkgs.stdenv.cc" -o "$out/cross"
nix build --impure --expr "with $pkgs; symlinkJoin { name = \"mcf\"; paths = [ windows.mcfgthreads windows.mcfgthreads.dev ]; }" -o "$out/mcf"
tool=$out/cross/bin/x86_64-w64-mingw32
# No AVX: this compiler does not align the stack for it on Windows.
cat > "$out/toolchain.cmake" <<END
set(CMAKE_SYSTEM_NAME Windows)
set(CMAKE_SYSTEM_PROCESSOR AMD64)
set(CMAKE_C_COMPILER $tool-gcc)
set(CMAKE_CXX_COMPILER $tool-g++)
set(CMAKE_RC_COMPILER $tool-windres)
set(CMAKE_AR $tool-ar)
set(CMAKE_RANLIB $tool-ranlib)
set(CMAKE_CXX_FLAGS_INIT "-msse4.1 -mpopcnt -fno-math-errno -I$out/mcf/include")
set(CMAKE_C_FLAGS_INIT "-msse4.1 -mpopcnt -fno-math-errno -I$out/mcf/include")
set(CMAKE_EXE_LINKER_FLAGS_INIT "-static -L$out/mcf/lib")
END
reuse=()
for name in raylib imgui rlimgui fmt elfio toml11 rabbitizer libdwarf; do
  reuse+=("-DFETCHCONTENT_SOURCE_DIR_${name^^}=$deps/$name-src")
done
[ -z "$PS2X_PARALLEL_GS_DIR" ] || reuse+=("-DPS2X_PARALLEL_GS_DIR=$(realpath "$PS2X_PARALLEL_GS_DIR")")
[ -z "$PS2X_SDL_DIR" ] || reuse+=("-DPS2X_SDL_DIR=$(realpath "$PS2X_SDL_DIR")")
[ -z "$PS2X_FFMPEG_DIR" ] || reuse+=("-DPS2X_FFMPEG_DIR=$(realpath "$PS2X_FFMPEG_DIR")")
cmake -S "$source" -B "$out/build" -G Ninja -DCMAKE_TOOLCHAIN_FILE="$out/toolchain.cmake" -DCMAKE_BUILD_TYPE=Release \
  -DPS2X_BUILD_RECOMP=OFF -DPS2X_BUILD_ANALYZER=OFF -DPS2X_BUILD_TEST=OFF -DPS2X_BUILD_STUDIO=OFF -DPS2X_ENABLE_LTO=OFF \
  -DPS2X_ENABLE_AGRESSIVE_LOGS=OFF -DPS2X_ENABLE_FFMPEG=OFF -DPS2X_ENABLE_SCCACHE=OFF "${reuse[@]}"
ninja -C "$out/build" ps2_runtime rlImGui imgui raylib
