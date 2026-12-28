# HSGF recompilation recipe

Vendored build recipe for the Hot Shots Golf Fore! (USA, `SCUS_974.01`)
PS2Recomp port. It is a verbatim export of the build inputs that used to be
pulled in as the private `third_party/hsgf-decomp` submodule, so a fresh clone
of this repository is enough to reproduce a personal build from an
owner-supplied ISO. No game data is included; you must own the disc.

## Provenance and sync

- Source: <https://github.com/GreatSymphonia/hsgf-decomp> (private research
  repository), revision `984ad3f18922327ec855ea54ebb16c3cadff3f8c`
  (branch `recomp/linux-preview`), exported 2026-12-28.
- The research repository stays the source of truth. Re-export with:

  ```bash
  git -C <hsgf-decomp> archive 984ad3f \
    tools/recomp tools/game_inventory.py \
    tools/costume/assemble.py tools/costume/fit.py tools/costume/geom.py \
    tools/costume/huffpack.py tools/costume/icons.py tools/costume/isopatch.py \
    tools/costume/lzopt.py tools/costume/lzpack.py tools/costume/mdlwrite.py \
    tools/costume/mtlwrite.py tools/costume/sources.py tools/costume/xbwrite.py \
    tools/xb-tools/mdl.py tools/xb-tools/xe.py \
    data/exe-functions.csv data/system-functions.csv \
    data/hardware-functions.csv data/game-functions.csv \
    data/function-map.csv data/game-systems.csv \
  | tar -x -C recipe --strip-components=0
  ```

  (adjust the revision after each research milestone; do not hand-edit files
  here, they are overwritten by the next export.)

## Layout

This directory acts as the root the scripts expect: they compute their project
root as two levels above `tools/recomp/*.py`, read function lists from
`data/`, and read the disc from `work/iso/`. Run every command from this
directory.

- `tools/recomp/` — the build pipeline: `make_input.py` (assembles the
  PS2Recomp input from `work/iso` and `data/`), `vu_convert.py` (VU microcode
  to C++), `make_build.py` (compile flags and Makefiles), the runtime/raylib/
  paraLLEl-GS patches, port headers, and `windows/setup.sh`. The full
  step-by-step procedure is `tools/recomp/README.md`.
- `tools/game_inventory.py`, `tools/costume/`, `tools/xb-tools/` — helper
  libraries the pipeline scripts import.
- `data/` — function lists (Ghidra-export format) and the symbol map.

`work/` (disc extraction and build outputs) is gitignored by the repository
root `.gitignore`.

## Notes

- The asset-generation scripts in `tools/recomp/` (`costume_files.py`,
  `golfer_art.py`, `grid_models.py`, ...) author costume and menu assets and
  need external reference assets configured via `sources.ROOT` in
  `tools/costume/sources.py`; they are not part of the game build.
- Third-party components (PS2Recomp, SDL, raylib, paraLLEl-GS) are fetched at
  pinned revisions by the build; see `THIRD_PARTY_NOTICES.md` at the
  repository root.
