# Apply a Patch Package

A `.hsgf` package is a ZIP with a manifest, a README, and the changes. It checks the original data before it changes anything. See the [format](Package-Format-v2.md).

## Validate first

```bash
hsgf package validate /path/to/example.hsgf
```

## Apply to a separate ISO copy

```bash
hsgf patch apply-iso \
  --package /path/to/first.hsgf \
  --package /path/to/second.hsgf \
  --base-iso "/path/to/Hot Shots Golf Fore! (USA).iso" \
  --output-iso /path/to/work/patched.iso
```

This identifies the disc by its boot file, checks all packages against the original files, applies them together, and writes one **new ISO**. It updates the ISO9660 records and the game's file table in `SYSTEM.BIN` for resized files, then reads every changed file back. The original ISO is only read. You need free space for one more ISO.

## Conflicts

Packages combine when they change different bytes. If two packages want the same place, or one replaces a file the other changes, nothing is written and the error names both packages, the file and the place. Leave one of them out.

## Apply to a staging tree

```bash
hsgf patch apply-tree \
  --package /path/to/example.hsgf \
  --base-tree /path/to/work/base-disc \
  --output-tree /path/to/work/patched-disc
```

`apply-tree` is useful for inspecting the resulting file tree. `apply-iso` is the entry point for generating a patched disc for the build.

Files for the recompiled game are left out here; only `hsgf build` uses them.

## Profiles (planned)

A TOML profile will name the packages of a mod set, so each user can keep a private one.
