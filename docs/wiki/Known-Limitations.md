# Known Limitations

- The format and tooling are **experimental**; details may change.
- The tool runs on NixOS/Linux and Windows 10/11. macOS is planned.
- On Windows the game build needs MinGW-w64 GCC and a path without spaces, and it has no movie playback.
- The build backend orchestrates the pinned recipe but the end-to-end build has not yet been exercised to completion in CI; the pinned steps in `third_party/hsgf-decomp/tools/recomp/README.md` remain the reference.
- The desktop UI is a first cut that drives the `build` command; the full set of CLI operations is not yet exposed in it.
- Two discs are known: Hot Shots Golf Fore! (USA), and Minna no Golf 4 v2.00 for packages only. No Minna no Golf 4 ISO has been written yet.
- Packages cannot add files to the disc. Every row of the game's file table is in use.
- Two packages that need a new version of the same asset conflict, even if they change different parts of an `.XB` archive.
- Packages express bytes, not intent. Review executable changes separately and test them in game.
- Packages cannot add PS2Recomp host hooks by themselves. Features implemented in the runtime, such as widescreen, are controlled by host settings and code rather than ISO patches.
- Packages cannot depend on each other or override each other.
