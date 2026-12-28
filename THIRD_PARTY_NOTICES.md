# Third-Party Notices

## PS2Recomp

- Repository: <https://github.com/ran-j/PS2Recomp>
- Pinned revision: `d21b8ac6cdb50e76e9f5417619cc07d5b4b4dac9`
- Location: `third_party/PS2Recomp` (Git submodule)
- License: GNU General Public License v3.0, as stated by the upstream `LICENSE` file.

The submodule is unmodified upstream source. The MIT license at the root of this repository applies only to original HSGF Mod Manager code and documentation. It does not replace the PS2Recomp license or the licenses of its dependencies.

## HSGF recompilation source

- Upstream research repository: <https://github.com/GreatSymphonia/hsgf-decomp> (private).
- Location: `recipe/`, a verbatim vendored export of revision `984ad3f18922327ec855ea54ebb16c3cadff3f8c` (branch `recomp/linux-preview`); see `recipe/README.md`.
- The recipe is included as a build input; it is not relicensed by this repository's MIT license.

## Build-time dependencies

The Nix flake pins the package set. The build workflow also fetches SDL, raylib, and paraLLEl-GS at the revisions documented in the build backend. Their source licenses remain applicable to those components.
