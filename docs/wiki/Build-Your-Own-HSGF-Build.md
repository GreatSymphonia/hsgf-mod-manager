# Build Your Own HSGF Build

The build backend is implemented by `hsgf build`. It prepares the pinned sources, converts the disc, compiles the runtime and the game, and writes a launch recipe.

## Quick start

```bash
hsgf build "/path/to/Hot Shots Golf Fore! (USA).iso" --name hsgf --jobs 4
```

Requirements:

- Linux: start the Nix development shell (`nix develop`) so `git`, `cmake`, `ninja`, and the C++ toolchain are available.
- Windows: run `. .\scripts\windows-env.ps1` first. See [Requirements and Setup](Requirements-and-Setup.md#windows).
- The first run clones SDL, raylib, and paraLLEl-GS, so it needs network access.
- A full build is long; expect it to take a while on the first run.

## What the command does

1. Locates the `hsgf-decomp` checkout (the `third_party/hsgf-decomp` submodule by default, or `--decomp`).
2. Extracts your ISO into the decomp `work/iso` area, read-only with respect to the image.
3. Prepares pinned dependencies under `work/build/<name>/deps`: PS2Recomp at the pinned revision (plus the runtime patch), SDL, raylib (plus the host-port patch), and paraLLEl-GS (plus the renderer patch).
4. Builds the runtime (`ps2_recomp`, `ps2_runtime`, and ImGui targets).
5. Converts the disc code and VU programs to C++.
6. Compiles the game ELF.
7. Writes `run.env`, or `play.bat` on Windows (the launch recipe) and `build-info.json` (a machine-readable record).

Each step is idempotent: a marker records its inputs, and an unchanged step is skipped. Use `--force <step>` to redo a single step.

## Options

```text
hsgf build ISO [OPTIONS]
  --package <file>     .hsgf package to apply before building; repeat for more
  --name <name>        Build name; also the workdir subdirectory (default hsgf)
  --workdir <path>     Build workspace root (default work/build)
  --jobs, -j <n>       Parallel compile jobs (default 4)
  --decomp <dir>       Explicit hsgf-decomp checkout
  --ps2recomp-source   Local PS2Recomp checkout to clone from (default: submodule, else GitHub)
  --list               Show the plan and marker status without building
  --force <step>       Re-run a step even if its marker is up to date
  --json               Emit machine-readable progress lines on stdout
```

## Build with patches applied

```bash
hsgf build "/path/to/Hot Shots Golf Fore! (USA).iso" \
  --package /path/to/example.hsgf \
  --name hsgf
```

Repeat `--package` for more packages. They are checked and applied together, and the build uses one patched ISO, `patched/patched.iso` in the build folder. The original ISO is never modified.

A package can also carry files for the recompiled game, such as extra golfers. They go to `files` in the build folder, and the launch file sets `HSGF_FILES` to it. The build stops if the recipe lacks a feature that a package needs.

## Launching the result

On Windows, double-click `work\build\hsgf\play.bat`. The game's output goes to `game.log` in the same folder.

On Linux, run the game from the extracted disc directory using the generated recipe:

```bash
source work/build/hsgf/run.env
```

On NixOS, also export `LD_LIBRARY_PATH=/run/current-system/sw/lib` when launching from a plain shell so the Vulkan loader is found.
