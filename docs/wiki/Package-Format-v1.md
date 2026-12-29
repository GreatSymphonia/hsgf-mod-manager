# Experimental `.hsgf` Patch Package Format (Version 1)

> Replaced by [version 2](Package-Format-v2.md). The tool still reads and applies version 1 packages, but no longer makes them.

A `.hsgf` file is a ZIP archive:

```text
example.hsgf
├── manifest.json
├── README.md
└── patches/
    └── 0001-selected-files.patch
```

The patch file is generated with `git diff --binary --full-index`. All target paths are relative to the extracted disc tree, use `/`, and are matched case-insensitively.

The manifest declares:

- `format`: `hsgf-patch-package`
- `format_version`: `1`
- `id`, `name`, `version`
- `game.serial` (`SCUS_974.01`) and `game.region`
- `patches`: patch path and SHA-256
- `operations`: ordered list of `replace_file`, `patch_file`, and `add_file`, each with before/after SHA-256, before/after size, and the patch path

`patch_file` is recorded as `text` (unified hunks, may change size) or `binary` (same-size guarded edit). `add_file` carries no `before_sha256`.

Validation rejects absolute paths, `..`, duplicate or case-colliding ZIP entries, symlinks, encrypted entries, unlisted members, checksum mismatches, and missing or changed base files. Apply runs `git apply --binary --check` before modifying the staging tree and checks every result hash afterwards.

The canonical design discussion is `docs/decisions/2026-12-28-hsgf-package-format.md` in `third_party/hsgf-decomp`.
