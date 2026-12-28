# HSGF Mod Manager

Desktop and command-line tooling for building a personal Hot Shots Golf Fore! recompilation from an owner-supplied ISO, applying `.hsgf` patch packages before compilation, and creating packages from selected files.

> **Experimental:** Version 1 is under active development. It does not include game data, a game image, generated game code, or a prebuilt executable. Users provide their own compatible ISO. The tool never uploads or modifies the source ISO.

## Current scope

- Python CLI: `hsgf`.
- Desktop UI: Tauri 2 + Svelte; it calls the CLI rather than duplicating patch logic.
- Patch transport: Git-compatible `git diff --binary --full-index` patches inside a ZIP `.hsgf` archive.
- Build environment: pinned Nix flake, Linux/NixOS first. Windows and macOS are later targets.
- Profiles: TOML.

## Development

```bash
nix develop
uv sync --all-extras
uv run hsgf --help
uv run pytest
```

## User workflow (planned)

1. Select a supported USA ISO and an output folder.
2. Validate it and create a private build workspace.
3. Add one or more `.hsgf` packages in an ordered TOML profile.
4. Apply patches to a staged extraction, validate the result, and build a separate patched ISO.
5. Run the pinned PS2Recomp build from that patched source and keep the generated executable and data local.
6. To author a patch, select the files changed from the base tree, choose an operation, enter package metadata, and export `.hsgf`.

See the [GitHub Wiki](https://github.com/GreatSymphonia/hsgf-mod-manager/wiki) for the user guide and the [experimental format notes](DOCS_FORMAT_V1.md).

## Build inputs

- `recipe/`: the vendored HSGF recompilation recipe (build scripts, runtime patches, port headers, and function lists), exported from the private research repository. See `recipe/README.md` for provenance and sync rules.
- `third_party/PS2Recomp`: pinned upstream PS2Recomp at `d21b8ac` (GPL-3.0).

Clone with `--recurse-submodules`. Our patches are applied by the build backend to a working copy of the pinned PS2Recomp source; the submodule itself stays unmodified.

## Legal and licensing

Original code and documentation in this repository are MIT-licensed; see [LICENSE](LICENSE) and [THIRD_PARTY_NOTICES.md](THIRD_PARTY_NOTICES.md). PS2Recomp and other third-party components keep their own licenses.

Use only an ISO you own or are authorized to examine. Do not include the ISO or unmodified game files in a package.
