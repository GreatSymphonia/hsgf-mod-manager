# Requirements and Setup

Version 1 targets **Linux/NixOS** with Nix flakes enabled. Windows and macOS are planned for later versions.

## Requirements

- A supported USA ISO: `Hot Shots Golf Fore! (USA).iso` (`SCUS_974.01`), owned by you.
- Nix with flakes enabled, on `x86_64-linux`.
- Disk space for several copies of the ISO, an extracted disc tree, and build artifacts.

## Setup

```bash
git clone --recurse-submodules https://github.com/GreatSymphonia/hsgf-mod-manager.git
cd hsgf-mod-manager
nix develop
uv sync --all-extras
uv run hsgf --help
```

The `third_party/hsgf-decomp` submodule provides the pinned recompilation tools and function lists. `third_party/PS2Recomp` is the pinned upstream GPL-3.0 runtime and recompiler.

To update submodules after pulling:

```bash
git submodule update --init --recursive
```

Never place the ISO or extracted game files in the repository tree; use a separate work folder.

## Building the desktop UI

The UI lives under `ui/` and is a Tauri 2 + Svelte app that drives the `hsgf` CLI. Inside the Nix development shell (which provides Node.js, cargo, and the GTK/WebKit libraries):

```bash
cd ui
npm install
npm run tauri dev      # development
npm run tauri build    # production bundle
```

The UI locates the CLI from `PATH` (or `HSGF_CLI`), so make sure the `hsgf` command is on your `PATH`.
