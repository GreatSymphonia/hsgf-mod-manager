# HSGF Mod Manager

This desktop and command-line tool helps you create a personal Hot Shots Golf Fore! recompilation and apply experimental `.hsgf` patch packages before compilation.

> Experimental. It does not ship the ISO, game data, generated code, or prebuilt executables. You provide your own supported USA ISO.

## What you can do

- Inspect and extract your own ISO into a staging tree.
- Validate and apply `.hsgf` packages to a **separate patched ISO copy**; the original image is never modified.
- Create `.hsgf` packages by selecting the files you changed between a base and modified extraction.
- Build a personal recompilation from an ISO (optionally with patches applied first) via `hsgf build`.
- Use the desktop UI or the `hsgf` CLI directly.

## Start here

- [Requirements and setup](Requirements-and-Setup.md)
- [Build your own HSGF build](Build-Your-Own-HSGF-Build.md)
- [Apply a patch package](Apply-a-Patch-Package.md)
- [Create a patch package](Create-a-Patch-Package.md)
- [Package format v2](Package-Format-v2.md), and the older [v1](Package-Format-v1.md)
- [Known limitations](Known-Limitations.md)
