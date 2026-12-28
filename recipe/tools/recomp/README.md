# Recomp build: Windows preview and Linux

Build from a Linux or WSL x86-64 checkout with Nix flakes enabled. Use a
path without spaces and run the commands from the repository root. Put your
own extracted US disc under `work/iso` with `SCUS_974.01` at its root and
`SYSTEM.BIN`, `MENU.BIN`, `OFFMN.BIN` and `GAME.BIN` under `ZZBIN`.
Keep the original image for runtime sector reads. The branch contains no
game image, generated game code, music, replacement models, saves or EXE.

The Windows preview (Objective 6) is the reference build; the native Linux
build (Objective 7) must reach feature parity with it. The objectives and
their status are in `docs/ROADMAP.md`, and the stage detail in
`docs/WINDOWS_PORT.md`.

## Prepare the tools

Start the pinned build shell and run the remaining Linux commands inside it.

```bash
nix develop --impure --expr 'import ./tools/recomp/trial.nix {}'
```

```bash
export W="$PWD/work/windows-preview"
mkdir -p "$W"
git clone https://github.com/ran-j/PS2Recomp.git "$W/PS2Recomp"
git -C "$W/PS2Recomp" checkout d21b8ac6cdb50e76e9f5417619cc07d5b4b4dac9
git -C "$W/PS2Recomp" apply "$PWD/tools/recomp/runtime.patch"
cmake -S "$W/PS2Recomp" -B "$W/linux" -G Ninja -DCMAKE_BUILD_TYPE=Release \
  -DPS2X_ENABLE_LTO=OFF -DPS2X_BUILD_STUDIO=OFF -DPS2X_BUILD_TEST=OFF \
  -DPS2X_BUILD_ANALYZER=OFF -DPS2X_ENABLE_SCCACHE=OFF
ninja -C "$W/linux" -j4 ps2_recomp ps2_runtime rlImGui imgui
```

## Generate the game code locally

```bash
python3 tools/recomp/make_input.py "$W/PS2Recomp" "$W/game"
"$W/linux/ps2xRecomp/ps2_recomp" "$W/game/config.toml"
"$W/linux/ps2xRecomp/ps2_recomp" "$W/game/game/config.toml"
python3 tools/recomp/vu_convert.py work/iso/ZZBIN/SYSTEM.BIN "$W/game/vu"
```

## Native Linux build (Objective 7)

The same converted code builds natively, without the cross toolchain. SDL3
provides the controllers: a DualSense maps to the PS2 pad button for button,
with analog L2/R2 and full pressure on the face buttons (the runtime reads
its keyboard too, on top of the pad). Per-frame runtime log tracing is off.
The raylib clone carries [raylib.patch](raylib.patch): its gamepad-name buffer
can overflow with long controller names, such as the DualSense's subdevices,
and abort at boot.
Both log flags are off: `PS2X_ENABLE_RUNTIME_LOGS` and, more importantly,
`PS2X_ENABLE_AGRESSIVE_LOGS`, which gates the per-frame GS/SIF trace that
drowns stdout otherwise. paraLLEl-GS supplies the Vulkan graphics renderer;
movie playback remains a step toward parity with the Windows preview.

```bash
export W="$PWD/work/recomp-linux"
mkdir -p "$W"
git clone https://github.com/ran-j/PS2Recomp.git "$W/PS2Recomp"
git -C "$W/PS2Recomp" checkout d21b8ac6cdb50e76e9f5417619cc07d5b4b4dac9
git -C "$W/PS2Recomp" apply "$PWD/tools/recomp/runtime.patch"
git clone --branch release-3.4.22 --depth 1 https://github.com/libsdl-org/SDL.git "$W/SDL"
git clone --branch 5.5 --depth 1 https://github.com/raysan5/raylib.git "$W/raylib"
git -C "$W/raylib" apply "$PWD/tools/recomp/raylib.patch"
export PS2X_PARALLEL_GS_DIR="$W/parallel-gs"
git clone https://github.com/Arntzen-Software/parallel-gs.git "$PS2X_PARALLEL_GS_DIR"
git -C "$PS2X_PARALLEL_GS_DIR" checkout e687f142dfdbe5ce43539528a45496023f74fa2d
git -C "$PS2X_PARALLEL_GS_DIR" submodule update --init --recursive
git -C "$PS2X_PARALLEL_GS_DIR" apply "$PWD/tools/recomp/parallel-gs.patch"
cmake -S "$W/PS2Recomp" -B "$W/linux" -G Ninja -DCMAKE_BUILD_TYPE=Release \
  -DPS2X_ENABLE_LTO=OFF -DPS2X_BUILD_STUDIO=OFF -DPS2X_BUILD_TEST=OFF \
  -DPS2X_BUILD_ANALYZER=OFF -DPS2X_ENABLE_SCCACHE=OFF \
  -DPS2X_SDL_DIR="$W/SDL" -DPS2X_PARALLEL_GS_DIR="$PS2X_PARALLEL_GS_DIR" \
  -DPS2X_ENABLE_RUNTIME_LOGS=OFF -DPS2X_ENABLE_AGRESSIVE_LOGS=OFF \
  -DFETCHCONTENT_SOURCE_DIR_RAYLIB="$W/raylib"
ninja -C "$W/linux" -j4 ps2_recomp ps2_runtime rlImGui imgui
python3 tools/recomp/make_input.py "$W/PS2Recomp" "$W/game"
"$W/linux/ps2xRecomp/ps2_recomp" "$W/game/config.toml"
"$W/linux/ps2xRecomp/ps2_recomp" "$W/game/game/config.toml"
python3 tools/recomp/vu_convert.py work/iso/ZZBIN/SYSTEM.BIN "$W/game/vu"
python3 tools/recomp/make_build.py "$W/game/cpp" "$W/linux" "$W/obj" -O2
ninja -C "$W/obj" -j4 game
```

Re-run `make_build.py` after a cmake change: it copies the runtime's link
libraries into the game's ninja file.

Run it from a directory holding the **full** extracted disc, as on
Windows: the IOP loads IRX modules such as `MODULES/SDRDRV.IRX` as host
files from that directory, so a partial extraction (for example one kept
only for the build tools) fails at boot with `failed to open IRX`.
`HSGF_ISO` is a separate thing: it points at the original image for
sector reads of game data. On NixOS, paraLLEl-GS loads `libvulkan.so.1`
dynamically, so expose the system library directory when launching from a
plain shell. The Vulkan ICDs are discovered automatically from
`/run/opengl-driver/share/vulkan/icd.d` and
`/run/current-system/sw/share/vulkan/icd.d`; do not hard-code a driver path.
If Vulkan initialization fails, the runtime reports that no graphics-card
renderer is available and falls back to the slower CPU renderer. The GPU smoke
test was run on a native NixOS host, not in the colleague's NixOS WSL devbox;
it does not verify loader discovery in that devbox, so keep the explicit
library path in its launch environment. With the disc at `work/iso` and the
image at the repository root (two levels up):

```bash
export LD_LIBRARY_PATH="/run/current-system/sw/lib${LD_LIBRARY_PATH:+:$LD_LIBRARY_PATH}"
export HSGF_ISO="$PWD/../../Hot Shots Golf Fore! (USA).iso"
export HSGF_SAVES="$PWD/../preview-saves-linux"
mkdir -p "$HSGF_SAVES"
"$W/obj/game" SCUS_974.01
```

Use `xvfb-run` without a display, `PS2X_HIDDEN=1` to keep the window off,
and `PS2X_SHOT=<file>` to save the next frame as `<file>.png`.

## Cross-compile for Windows

The following includes Vulkan graphics and SDL controllers. For movie
playback, build the decoder with [ffmpeg.sh](windows/ffmpeg.sh) after the
first setup, export `PS2X_FFMPEG_DIR` pointing at its output, then repeat
setup before generating the Ninja file.

```bash
export PS2X_PARALLEL_GS_DIR="$W/parallel-gs" PS2X_SDL_DIR="$W/SDL"
git clone https://github.com/Arntzen-Software/parallel-gs.git "$PS2X_PARALLEL_GS_DIR"
git -C "$PS2X_PARALLEL_GS_DIR" checkout e687f142dfdbe5ce43539528a45496023f74fa2d
git -C "$PS2X_PARALLEL_GS_DIR" submodule update --init --recursive
git -C "$PS2X_PARALLEL_GS_DIR" apply "$PWD/tools/recomp/parallel-gs.patch"
git clone --branch release-3.4.22 --depth 1 https://github.com/libsdl-org/SDL.git "$PS2X_SDL_DIR"
bash tools/recomp/windows/setup.sh "$W/PS2Recomp" "$W/linux" "$W/win"
python3 tools/recomp/make_build.py "$W/game/cpp" "$W/win/build" "$W/win/obj" -O2
ninja -C "$W/win/obj" -j4 game.exe
```

## Run and collaborate

On Linux, run the `game` ELF from the extracted disc directory with the
variables set in the [Linux section](#native-linux-build-objective-7).

Copy `game.exe` to Windows. In PowerShell, change to the extracted disc
directory and adjust the example paths below. Use a separate save directory.

```powershell
$env:HSGF_ISO = 'D:\Golf\Hot Shots Golf Fore! (USA).iso'
$env:HSGF_SAVES = 'D:\Golf\preview-saves'
New-Item -ItemType Directory -Force -Path $env:HSGF_SAVES
& 'D:\Golf\game.exe' SCUS_974.01
```

Optional local replacements use `HSGF_FILES`. See the
[tool notes](../README.md) and [port record](../../docs/decisions/2026-12-23-ps2recomp-trial.md).
Enable `PS2X_FRAME_LOG=1` and `PS2X_AUDIO_LOG=1` to investigate stalls.
The preview still has uneven frame times and intermittent crash reports.

Share commits on `recomp/windows-preview` or open a pull request against it.
After pulling, rebuild locally. If runtime patches changed, apply the new
patches to fresh pinned dependencies in a new build directory. Existing
installed executables do not update automatically.
