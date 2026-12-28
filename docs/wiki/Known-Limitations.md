# Known Limitations

- The format and tooling are **experimental**; v1 details may change.
- Version 1 targets NixOS/Linux. Windows and macOS are planned.
- The automated end-to-end PS2Recomp build backend is not yet complete; use the pinned steps in `third_party/hsgf-decomp/tools/recomp/README.md` until the command is integrated.
- The desktop UI is planned and will call the CLI.
- Only `SCUS_974.01` is documented and tested as the base serial.
- `add_file` is intentionally conservative: it only succeeds when a free `SYSTEM.BIN` table row, unused path-string space, and an empty ISO9660 directory-record slot are proven. A new file the game does not address is inert.
- Git binary patches express bytes, not intent. Review executable changes separately and test them in game.
- Packages cannot add PS2Recomp host hooks by themselves. Features implemented in the runtime, such as widescreen, are controlled by host settings and code rather than ISO patches.
- Dependency, conflict, and override rules for multi-package profiles remain open questions in the format standard.
