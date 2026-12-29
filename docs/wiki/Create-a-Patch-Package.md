# Create a Patch Package

Create two extracted disc trees: an untouched base tree and a modified copy. Select the files you want to ship and choose an operation for each path.

| Operation | Use |
| --- | --- |
| `patch_file` (`--file`) | Changed bytes in a file that keeps its size; combines with other packages |
| `replace_file` (`--replace`) | New contents of any size; no other package can change the file |
| `add_file` (`--add`) | Refused: the game's file table has no free row |

```bash
hsgf package create \
  --base-tree /path/to/work/base-disc \
  --modified-tree /path/to/work/modified-disc \
  --output /path/to/work/my-mod.hsgf \
  --id org.example.my-mod \
  --name "My Mod" \
  --version 1.0.0 \
  --readme "Describe what the mod changes and how to test it." \
  --file ZZBIN/MENU.BIN \
  --replace PC/PC21/PC2100.XB
```

The disc is recognised by the boot file in the base tree. If the tree has none, the tool assumes the USA disc; use `--disc mng4-v200` for Minna no Golf 4 v2.00.

If you take `ZZBIN/SYSTEM.BIN` from a modified ISO, copy the file table back from the original first. The tool refuses a change to it, because the ISO builder writes it.

The package holds new data only, so nobody can get the original files out of it. See the [format](Package-Format-v2.md).

## Files for the recompiled game

`--recomp-tree <folder>` adds a folder laid out like `HSGF_FILES`, with `PAGE3`, `OUTFIT` or `MUSIC/HSG3` in it. Use it alone or together with `--file` and `--replace`. Keep the full base tree at hand: files made from a disc file are then stored as changes to it, not whole. Do not package files made from another game's disc.

## Risk and documentation

- Prefer `patch_file` for small isolated changes.
- Structural changes to tables, pointers, or program files can break the game even if the patch applies byte-for-byte.
- Describe the base game revision, testing, credits, and permissions in the package README. Do not include the ISO or unmodified game files.
