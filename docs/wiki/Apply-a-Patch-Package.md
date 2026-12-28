# Apply a Patch Package

A `.hsgf` package is a ZIP with a manifest, README, and Git binary/text patch data. Every base and result file is guarded by SHA-256 and size.

## Validate first

```bash
hsgf package validate /path/to/example.hsgf
```

## Apply to a separate ISO copy

```bash
hsgf patch apply-iso \
  --package /path/to/example.hsgf \
  --base-iso "/path/to/Hot Shots Golf Fore! (USA).iso" \
  --output-iso /path/to/work/patched.iso
```

This applies the Git patch to a disposable extraction, checks each before/after hash, writes a **new ISO**, updates the affected ISO9660 records and, where necessary, the game's file table in `SYSTEM.BIN`, and re-reads the output to verify every patched file. The original ISO is only read.

## Apply to a staging tree

```bash
hsgf patch apply-tree \
  --package /path/to/example.hsgf \
  --base-tree /path/to/work/base-disc \
  --output-tree /path/to/work/patched-disc
```

`apply-tree` is useful for inspecting the resulting file tree. `apply-iso` is the entry point for generating a patched disc for the build.

## Profiles (planned)

Application order is specified by a TOML profile. The profile is separate from the package so each user can maintain a private load order. Conflict and dependency resolution are planned; v1 rejects overlapping targets on the same path unless the profile explicitly resolves them.
