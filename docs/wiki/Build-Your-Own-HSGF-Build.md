# Build Your Own HSGF Build

> Status: the NixOS build backend is not yet implemented end to end. The ISO staging commands below are implemented; the PS2Recomp conversion and compilation step is being integrated.

## 1. Check and extract your ISO

```bash
hsgf iso inspect "/path/to/Hot Shots Golf Fore! (USA).iso"
hsgf iso extract "/path/to/Hot Shots Golf Fore! (USA).iso" /path/to/work/base-disc
```

The tool verifies ISO9660 records and refuses non-regular paths. It never writes to the source ISO.

## 2. Apply patches before conversion

Put your ordered `.hsgf` packages into a TOML profile and apply them to produce a separate patched ISO. See [Apply a patch package](Apply-a-Patch-Package.md).

## 3. Convert and compile

Use the pinned build steps in `third_party/hsgf-decomp/tools/recomp/README.md` with the patched extraction as the source tree. Regenerate converted C++, VU programs, and the final executable after applying patches to program files. Keep generated outputs under a local work directory; do not commit them.

The build requires the upstream runtime patch in `third_party/hsgf-decomp/tools/recomp/runtime.patch`, the raylib patch in `third_party/hsgf-decomp/tools/recomp/raylib.patch`, SDL, raylib, and paraLLEl-GS. Their revisions and CMake flags are listed in that README. `third_party/PS2Recomp` is pinned to `d21b8ac` and is kept unmodified; apply patches in a working copy.
