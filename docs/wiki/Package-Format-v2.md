# `.hsgf` Patch Package Format, Version 2

> Status: experimental. The format can change before 1.0.

This is a summary. The rules are in the decision record `docs/decisions/2026-12-28-hsgf-package-format-v2.md` in `hsgf-decomp`. New packages are version 2; [version 1](Package-Format-v1.md) packages can still be applied.

```text
example.hsgf
├── manifest.json
├── README.md
├── patches/0001.patch     one per replaced file
└── recomp/0001.bin        files for the recompiled game (.patch if made from a disc file)
```

## Operations

| Operation | What it stores | What it checks |
| --- | --- | --- |
| `patch_file` | byte ranges: `offset`, `length`, new `data`; the file keeps its size | the hash of the original 64-byte blocks each range is in |
| `replace_file` | a Git binary patch without the original data; any size | the hash of the whole original file |
| `add_file` | refused: every row of the game's file table is in use | |

- `ZZBIN/SYSTEM.BIN` can only be changed with `patch_file`, and not in its file table. Only the ISO builder writes that.
- Packages hold new data only. The original file cannot be rebuilt from a package.

## Several packages

All packages are checked against the unchanged files, then applied together, and one ISO is written. The order does not matter for version 2 packages.

| Two packages | Result |
| --- | --- |
| change different bytes of a file | both apply |
| write the same bytes to the same range | both apply |
| have ranges that overlap in any other way | conflict |
| change a file that one of them replaces | conflict |

A conflict names both packages, the file, and the place.

Version 1 packages are applied first, in the order given. They need the whole file as it was, so two of them cannot change the same file unless the second was made on top of the first.

## Discs

The manifest names its disc by serial and by the SHA-256 of the boot file. The hash decides, because different versions of the game share a serial. `src/hsgf_mod_manager/discs.json` describes the supported discs:

- `hsgf-usa`: Hot Shots Golf Fore! (USA), `SCUS_974.01`
- `mng4-v200`: Minna no Golf 4 (Japan) (v2.00), `SCPS_150.59`

## Files for the recompiled game

The recompiled game reads extra files from the folder named by `HSGF_FILES`. A package can carry them:

| Feature | Paths |
| --- | --- |
| `golfer-page` | `PAGE3/` |
| `jak-outfit` | `OUTFIT/`, `MENU/M_CHAR/COL4/MC23.XB` |
| `hsg3-music` | `MUSIC/HSG3/` |

`hsgf build` stops if its recipe lacks a feature the package needs. Otherwise it fills `<workdir>/files` and sets `HSGF_FILES` in the launch file. Disc files that the same package changes are copied there too, because the game looks for some of them.
