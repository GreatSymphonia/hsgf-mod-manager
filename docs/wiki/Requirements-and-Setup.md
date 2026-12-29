# Requirements and Setup

Version 1 runs on **Linux/NixOS** with Nix flakes enabled and on **Windows 10/11**. macOS is planned for a later version.

## Requirements (Linux)

- A supported USA ISO: `Hot Shots Golf Fore! (USA).iso` (`SCUS_974.01`), owned by you.
- Nix with flakes enabled, on `x86_64-linux`.
- Disk space for several copies of the ISO, an extracted disc tree, and build artifacts.

## Setup (Linux)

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

## Windows

You need Git, uv, and MinGW-w64 GCC with CMake and Ninja. The recipe is written for GCC, so Visual Studio's compiler does not work for the game build. WinLibs has GCC, CMake and Ninja in one package:

```powershell
winget install --exact --id Git.Git
winget install --exact --id astral-sh.uv
winget install --exact --id BrechtSanders.WinLibs.POSIX.UCRT
```

Then, in a new PowerShell window:

```powershell
git clone --recurse-submodules https://github.com/GreatSymphonia/hsgf-mod-manager.git C:\hsgf-mod-manager
cd C:\hsgf-mod-manager
. .\scripts\windows-env.ps1
hsgf --help
```

If PowerShell refuses to run scripts, allow them for this window only with `Set-ExecutionPolicy -Scope Process RemoteSigned`.

- Use a folder **without spaces** in its path, and a short one. The build stops with a message if the build or recipe path has a space. The ISO path may have spaces.
- Dot-source the script (the leading `. `) in each new window, or activate `.venv` yourself.

## Building the desktop UI

The UI lives under `ui/` and is a Tauri 2 + Svelte app that drives the `hsgf` CLI. Inside the Nix development shell (which provides Node.js, cargo, and the GTK/WebKit libraries):

```bash
cd ui
npm install
npm run tauri dev      # development
npm run tauri build    # production bundle
```

The UI locates the CLI from `PATH` (or `HSGF_CLI`), so make sure the `hsgf` command is on your `PATH`.

On Windows the UI also needs [Node.js](https://nodejs.org) and [Rust](https://rustup.rs) with the Visual Studio C++ Build Tools. Run the same `npm` commands from the window where you ran `windows-env.ps1`, so the UI finds `hsgf`. WebView2 is already part of Windows 11.
