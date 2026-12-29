# Known Limitations

- The format and tooling are **experimental**; v1 details may change.
- Version 1 runs on NixOS/Linux and Windows 10/11. macOS is planned.
- On Windows the game build needs MinGW-w64 GCC and a path without spaces, and it has no movie playback.
- The build backend orchestrates the pinned recipe but the end-to-end build has not yet been exercised to completion in CI; the pinned steps in `third_party/hsgf-decomp/tools/recomp/README.md` remain the reference.
- The desktop UI is a first cut that drives the `build` command; the full set of CLI operations is not yet exposed in it.
- Only `SCUS_974.01` is documented and tested as the base serial.
- `add_file` is intentionally conservative: it only succeeds when a free `SYSTEM.BIN` table row, unused path-string space, and an empty ISO9660 directory-record slot are proven. A new file the game does not address is inert.
- Git binary patches express bytes, not intent. Review executable changes separately and test them in game.
- Packages cannot add PS2Recomp host hooks by themselves. Features implemented in the runtime, such as widescreen, are controlled by host settings and code rather than ISO patches.
- Dependency, conflict, and override rules for multi-package profiles remain open questions in the format standard.
