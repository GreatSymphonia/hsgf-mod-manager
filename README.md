# HSGF Mod Manager

Desktop and command-line tooling for building a personal Hot Shots Golf Fore! recompilation from an owner-supplied ISO, applying `.hsgf` patch packages before compilation, and creating packages from selected files.

> **Experimental:** The tool is under active development. It does not include game data, a game image, generated game code, or a prebuilt executable. Users provide their own compatible ISO. The tool never uploads or modifies the source ISO.

## Current scope

- Python CLI: `hsgf` with `iso`, `package`, `patch`, and `build` subcommands.
- Build backend: `hsgf build` prepares the pinned PS2Recomp, SDL, raylib, and paraLLEl-GS checkouts, runs the conversion pipeline, compiles the runtime and the game, and writes a launch recipe. Steps are idempotent through input-bound markers, and `--json` streams progress for machines or UIs.
- Desktop UI: Tauri 2 + Svelte under `ui/`; it calls the CLI rather than duplicating patch logic.
- Packages: `.hsgf` ZIP archives with guarded byte ranges and forward-only Git binary patches ([format version 2](DOCS_FORMAT_V2.md)). Version 1 packages can still be applied.
- Discs: Hot Shots Golf Fore! (USA) for everything; Minna no Golf 4 v2.00 for packages only.
- Build environment: pinned Nix flake on Linux/NixOS; native Windows 10/11 with MinGW-w64 GCC. macOS is a later target.
- Profiles: TOML (planned).

## Development

With direnv (needs the `use flake` hook, e.g. home-manager `programs.direnv` + `nix-direnv`):

```bash
direnv allow      # once, per machine
hsgf --help       # shell, tools, and CLI are ready
uv run pytest
```

The `.envrc` loads the flake devShell and creates the project virtualenv
on first entry, so no manual `PATH` surgery is needed. Without direnv,
the equivalent is:

```bash
nix develop
uv sync
export PATH="$PWD/.venv/bin:$PATH"
hsgf --help
```

### Windows

In PowerShell, from the repository root:

```powershell
. .\scripts\windows-env.ps1   # lists missing tools, or sets up the CLI
hsgf --help
```

See [Requirements and Setup](docs/wiki/Requirements-and-Setup.md#windows) for the tools it needs.

## Build a personal copy

```bash
hsgf build "/path/to/Hot Shots Golf Fore! (USA).iso" --name hsgf --jobs 4
```

The command locates the `third_party/hsgf-decomp` checkout, extracts the disc, prepares the pinned dependencies under `work/build/<name>`, converts the code, builds the runtime and the game, and writes a launch file (`run.env` on Linux, `play.bat` on Windows) plus `build-info.json`. Re-running is idempotent: up-to-date steps are skipped. Use `--list` to preview the plan, `--force <step>` to redo one step, and `--json` for machine-readable progress. To build with packages applied first (repeat `--package` for more):

```bash
hsgf build "/path/to/Hot Shots Golf Fore! (USA).iso" \
  --package /path/to/example.hsgf \
  --name hsgf
```

The first run clones SDL, raylib, and paraLLEl-GS, so it needs network access. A full build is long; on Linux, keep the Nix development shell active so `git`, `cmake`, `ninja`, and the C++ toolchain are available.

## User workflow

1. Select a supported ISO and an output folder.
2. Validate it (`hsgf iso inspect`) and create a private build workspace.
3. Choose one or more `.hsgf` packages.
4. Check and apply them together, and write one separate patched ISO (`hsgf patch apply-iso`).
5. Run the pinned PS2Recomp build from that patched source and keep the generated executable and data local (`hsgf build`).
6. To author a patch, select the files changed from the base tree, choose an operation, enter package metadata, and export `.hsgf` (`hsgf package create`).

See the [GitHub Wiki](https://github.com/GreatSymphonia/hsgf-mod-manager/wiki) for the user guide and the [package format](DOCS_FORMAT_V2.md).

## Submodules

- `third_party/hsgf-decomp`: pinned source of our HSGF recompilation (tools, function maps, runtime patches, and the format decision record).
- `third_party/PS2Recomp`: pinned upstream PS2Recomp at `d21b8ac` (GPL-3.0).

Clone with `--recurse-submodules`. Our patches are applied by the build backend to a working copy of the pinned PS2Recomp source; the submodule itself stays unmodified.

## Legal and licensing

Original code and documentation in this repository are MIT-licensed; see [LICENSE](LICENSE) and [THIRD_PARTY_NOTICES.md](THIRD_PARTY_NOTICES.md). PS2Recomp and other third-party components keep their own licenses.

Use only an ISO you own or are authorized to examine. Do not include the ISO or unmodified game files in a package.
