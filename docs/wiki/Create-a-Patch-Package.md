# Create a Patch Package

Create two extracted disc trees: an untouched base tree and a modified copy. Select the files you want to ship and choose one of three operations for each path.

| Operation | Use |
| --- | --- |
| `patch_file` (`--file`) | Git text hunks or same-size guarded binary edit |
| `replace_file` (`--replace`) | Complete file replacement, may change size |
| `add_file` (`--add`) | New file appended to the ISO, with index updates |

```bash
hsgf package create \
  --base-tree /path/to/work/base-disc \
  --modified-tree /path/to/work/modified-disc \
  --output /path/to/work/my-mod.hsgf \
  --id org.example.my-mod \
  --name "My Mod" \
  --version 1.0.0 \
  --readme "Describe what the mod changes and how to test it." \
  --file MENU/LABEL.TXT \
  --replace PC/PC21/PC2100.XB
```

The tool generates a `git diff --binary --full-index` patch in a temporary repository, records before/after sizes and SHA-256 hashes in `manifest.json`, writes `README.md`, validates the resulting ZIP, and refuses path traversal, case collisions, symlinks, encrypted entries, and unlisted members.

## Risk and documentation

- Prefer `patch_file` for small isolated changes.
- Structural changes to tables, pointers, or program files can break the game even if the patch applies byte-for-byte.
- `add_file` requires proven free space in the game's `SYSTEM.BIN` file table, free path-string space, and free ISO directory-record space. The tool fails if any of those cannot be established.
- Describe the base game revision, testing, credits, and permissions in the package README. Do not include the ISO or unmodified game files.
