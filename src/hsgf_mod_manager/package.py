"""Experimental .hsgf ZIP package creation, validation, and file-tree application.

New packages are format version 2; version 1 packages can still be read and applied.
"""

from __future__ import annotations

import base64
import hashlib
import json
import os
import re
import subprocess
import tempfile
import zipfile
import zlib
from collections.abc import Iterable, Mapping, Sequence
from dataclasses import dataclass
from pathlib import Path, PurePosixPath
from typing import Any

from . import discs
from .discs import SYSTEM_PATH, Disc, DiscError, disc_by_hash, disc_by_id, identify_tree

FORMAT_ID = "hsgf-patch-package"
FORMAT_VERSION = 2
MANIFEST_NAME = "manifest.json"
README_NAME = "README.md"
MAX_ARCHIVE_BYTES = 2 * 1024 * 1024 * 1024
MAX_MEMBER_BYTES = 1024 * 1024 * 1024
MAX_COMPRESSION_RATIO = 1000
ALLOWED_OPERATIONS = {"replace_file", "patch_file", "add_file"}
# A guard covers whole blocks of the original: the hash of a few bytes alone can
# be reversed by trying all values.
GUARD_BLOCK = 64
# What the recompiled game reads from its HSGF_FILES folder: the paths, and the
# source file in the recipe that gives a build the feature.
RECOMP_FEATURES = {
    "golfer-page": (("PAGE3/",), "golfer_page.h"),
    "jak-outfit": (("OUTFIT/", "MENU/M_CHAR/COL4/MC23.XB"), "jak_outfit.h"),
    "hsg3-music": (("MUSIC/HSG3/",), "music.h"),
}
ADD_FILE_REFUSED = (
    "add_file is not supported in format version 2: the game finds files through a table "
    "in SYSTEM.BIN, and every row of it is in use"
)
# Git for Windows converts line endings by default, which would change patched files.
GIT_EXACT_BYTES = ("-c", "core.autocrlf=false", "-c", "core.safecrlf=false")


class PackageError(ValueError):
    """A package is malformed, unsafe, or incompatible with the requested operation."""


@dataclass(frozen=True)
class PackageInfo:
    path: Path
    manifest: dict[str, Any]
    patch_bytes: dict[str, bytes]

    @property
    def version(self) -> int:
        return self.manifest["format_version"]

    @property
    def label(self) -> str:
        return f'"{self.manifest["name"]}" ({self.manifest["id"]})'

    @property
    def operations(self) -> list[dict[str, Any]]:
        return self.manifest.get("operations", [])

    @property
    def recomp_files(self) -> list[dict[str, Any]]:
        return self.manifest.get("recomp", {}).get("files", []) if self.version == 2 else []


def sha256_bytes(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()


def sha256_file(path: str | Path) -> str:
    digest = hashlib.sha256()
    with Path(path).open("rb") as stream:
        for block in iter(lambda: stream.read(1024 * 1024), b""):
            digest.update(block)
    return digest.hexdigest()


def _safe_archive_path(name: str) -> str:
    if "\\" in name or name.startswith("/"):
        raise PackageError(f"Unsafe archive path: {name!r}")
    path = PurePosixPath(name)
    if path.is_absolute() or any(part in ("", ".", "..") for part in path.parts):
        raise PackageError(f"Unsafe archive path: {name!r}")
    if path.parts and ":" in path.parts[0]:
        raise PackageError(f"Drive-qualified archive path: {name!r}")
    return path.as_posix()


def _normal_target(path: str) -> str:
    if "\\" in path:
        raise PackageError(f"Use '/' in target paths: {path!r}")
    normalized = _safe_archive_path(path)
    return normalized.upper()


def _validate_manifest(manifest: Any) -> dict[str, Any]:
    if not isinstance(manifest, dict):
        raise PackageError("manifest.json must contain a JSON object")
    if manifest.get("format") != FORMAT_ID:
        raise PackageError(f"Unsupported package format: {manifest.get('format')!r}")
    if manifest.get("format_version") not in (1, FORMAT_VERSION):
        raise PackageError(f"Unsupported format version: {manifest.get('format_version')!r}")
    for field in ("id", "name", "version"):
        if not isinstance(manifest.get(field), str) or not manifest[field].strip():
            raise PackageError(f"Manifest field {field!r} must be a non-empty string")
    if manifest["format_version"] == 1:
        _validate_v1(manifest)
    else:
        _validate_v2(manifest)
    return manifest


def _validate_v1(manifest: dict[str, Any]) -> None:
    game = manifest.get("game")
    if not isinstance(game, dict) or not isinstance(game.get("serial"), str):
        raise PackageError("Manifest game.serial is required")
    patches = manifest.get("patches")
    operations = manifest.get("operations")
    if not isinstance(patches, list) or not patches:
        raise PackageError("Manifest patches must be a non-empty array")
    if not isinstance(operations, list) or not operations:
        raise PackageError("Manifest operations must be a non-empty array")
    listed_patch_paths: set[str] = set()
    for patch in patches:
        if not isinstance(patch, dict):
            raise PackageError("Each patches entry must be an object")
        path = _safe_archive_path(patch.get("path", ""))
        if not path.startswith("patches/") or not path.endswith(".patch"):
            raise PackageError("Git patch files must be stored under patches/ with a .patch suffix")
        if path in listed_patch_paths:
            raise PackageError(f"Duplicate patch path: {path}")
        listed_patch_paths.add(path)
        if not _is_sha256(patch.get("sha256")):
            raise PackageError(f"Invalid SHA-256 for patch {path}")
    seen_targets: set[str] = set()
    for operation in operations:
        if not isinstance(operation, dict):
            raise PackageError("Each operations entry must be an object")
        kind = operation.get("type")
        if kind not in ALLOWED_OPERATIONS:
            raise PackageError(f"Unsupported operation type: {kind!r}")
        target = _normal_target(operation.get("target", ""))
        if target in seen_targets:
            raise PackageError(f"Target occurs more than once in manifest: {target}")
        seen_targets.add(target)
        patch_path = _safe_archive_path(operation.get("patch", ""))
        if patch_path not in listed_patch_paths:
            raise PackageError(f"Operation references an unlisted patch: {patch_path}")
        if kind == "add_file":
            if operation.get("before_sha256") is not None:
                raise PackageError("add_file must not have before_sha256")
        elif not _is_sha256(operation.get("before_sha256")):
            raise PackageError(f"{kind} requires a valid before_sha256")
        if not _is_sha256(operation.get("after_sha256")):
            raise PackageError(f"{kind} requires a valid after_sha256")
        if not _is_nonnegative_int(operation.get("after_size")):
            raise PackageError(f"{kind} requires a non-negative after_size")
        if kind != "add_file" and not _is_nonnegative_int(operation.get("before_size")):
            raise PackageError(f"{kind} requires a non-negative before_size")
        if kind == "patch_file":
            diff_kind = operation.get("diff_kind")
            if diff_kind not in ("text", "binary"):
                raise PackageError(f"patch_file requires diff_kind=text or binary: {target}")
            if operation.get("same_size") is True and operation["before_size"] != operation["after_size"]:
                raise PackageError(f"same-size patch changes size: {target}")
            if diff_kind == "binary" and operation.get("same_size") is not True:
                raise PackageError(f"binary patch_file must be guarded as same-size: {target}")


def _validate_v2(manifest: dict[str, Any]) -> None:
    disc = _manifest_disc(manifest)
    operations = _objects(manifest.get("operations", []), "operations")
    recomp = manifest.get("recomp", {})
    if not isinstance(recomp, dict):
        raise PackageError("recomp must be an object")
    files = _objects(recomp.get("files", []), "recomp.files")
    if not operations and not files:
        raise PackageError("The package changes nothing")
    seen: set[str] = set()
    for operation in operations:
        kind = operation.get("type")
        if kind == "add_file":
            raise PackageError(ADD_FILE_REFUSED)
        if kind not in ALLOWED_OPERATIONS:
            raise PackageError(f"Unsupported operation type: {kind!r}")
        target = operation.get("target")
        if _checked_path(target).upper() != target:
            raise PackageError(f"Targets must be in capitals: {target!r}")
        if target in seen:
            raise PackageError(f"Target occurs more than once in manifest: {target}")
        seen.add(target)
        if kind == "patch_file":
            _validate_ranges(operation, disc)
        else:
            if target == SYSTEM_PATH:
                raise PackageError(f"{SYSTEM_PATH} cannot be replaced; use patch_file")
            _check_fields(operation, target, hashes=("before_sha256", "after_sha256", "patch_sha256"),
                          sizes=("before_size", "after_size"))
    requires = recomp.get("requires", [])
    if not isinstance(requires, list):
        raise PackageError("recomp.requires must be an array")
    for feature in requires:
        if not isinstance(feature, str) or feature not in RECOMP_FEATURES:
            raise PackageError(f"Unknown feature of the recompiled game: {feature!r}")
    seen.clear()
    for file in files:
        path = _checked_path(file.get("path"))
        if path.casefold() in seen:
            raise PackageError(f"Path occurs more than once in recomp.files: {path}")
        seen.add(path.casefold())
        if _recomp_feature(path) not in requires:
            raise PackageError(f"recomp.requires must name {_recomp_feature(path)} for {path}")
        _check_fields(file, path, hashes=("sha256",), sizes=("size",))
        if "source" in file:
            _checked_path(file["source"])
            _check_fields(file, path, hashes=("source_sha256", "patch_sha256"), sizes=("source_size",))


def _validate_ranges(operation: dict[str, Any], disc: Disc) -> None:
    target = operation["target"]
    _check_fields(operation, target, sizes=("size",))
    ranges = _objects(operation.get("ranges"), f"ranges of {target}")
    if not ranges:
        raise PackageError(f"patch_file has no ranges: {target}")
    end = 0
    for item in ranges:
        _check_fields(item, target, hashes=("guard_sha256",), sizes=("offset", "length"))
        if item["offset"] < end or not item["length"]:
            raise PackageError(f"Ranges must be sorted, separate and not empty: {target}")
        end = item["offset"] + item["length"]
        if end > operation["size"]:
            raise PackageError(f"Range is outside the file: {target} at {_place(item)}")
        data = item.get("data")
        if not isinstance(data, str) or not re.fullmatch(r"[0-9a-fA-F]*", data) or len(data) != 2 * item["length"]:
            raise PackageError(f"Range data does not match its length: {target} at {_place(item)}")
        if target == SYSTEM_PATH and item["offset"] < disc.table_end and end > disc.table_start:
            raise PackageError(
                f"{target} at {_place(item)} is in the file table "
                f"({disc.table_start:#x}-{disc.table_end - 1:#x}), which only the ISO builder may write; "
                "a modified tree must keep the original table"
            )


def _manifest_disc(manifest: dict[str, Any]) -> Disc:
    disc = manifest.get("disc")
    if not isinstance(disc, dict) or not isinstance(disc.get("serial"), str):
        raise PackageError("Manifest disc.serial is required")
    if not _is_sha256(disc.get("boot_sha256")):
        raise PackageError("Manifest disc.boot_sha256 is required")
    try:
        return disc_by_hash(disc["serial"], disc["boot_sha256"].lower())
    except DiscError as exc:
        raise PackageError(str(exc)) from exc


def _objects(value: Any, what: str) -> list[dict[str, Any]]:
    if not isinstance(value, list) or not all(isinstance(item, dict) for item in value):
        raise PackageError(f"{what} must be an array of objects")
    return value


def _check_fields(
    entry: dict[str, Any], where: str, *, hashes: Sequence[str] = (), sizes: Sequence[str] = ()
) -> None:
    for field in hashes:
        if not _is_sha256(entry.get(field)):
            raise PackageError(f"{field} must be a SHA-256: {where}")
    for field in sizes:
        if not _is_nonnegative_int(entry.get(field)):
            raise PackageError(f"{field} must be a non-negative integer: {where}")


def _checked_path(path: Any) -> str:
    if not isinstance(path, str) or not re.fullmatch(r'[^\x00-\x1f\x7f-\U0010ffff"\\:*?<>|]+', path):
        raise PackageError(f"Unsupported characters in path: {path!r}")
    if _safe_archive_path(path) != path:
        raise PackageError(f"Unsafe path: {path!r}")
    return path


def _recomp_feature(path: str) -> str:
    for feature, (places, _) in RECOMP_FEATURES.items():
        if any(path.startswith(place) if place.endswith("/") else path == place for place in places):
            return feature
    raise PackageError(f"The recompiled game reads no extra file at {path}; change disc files with operations")


def _payloads(manifest: dict[str, Any]) -> dict[str, tuple[str, str | None]]:
    """Payload members: SHA-256, and for a version 2 patch the path it must be about."""
    if manifest["format_version"] == 1:
        return {patch["path"]: (patch["sha256"], None) for patch in manifest["patches"]}
    found: dict[str, tuple[str, str | None]] = {}

    def add(member: Any, digest: str, target: str | None, folder: str) -> None:
        if not _checked_path(member).startswith(folder):
            raise PackageError(f"Payload must be in {folder}: {member}")
        if member in found:
            raise PackageError(f"Payload is used twice: {member}")
        found[member] = (digest.lower(), target)

    for operation in manifest.get("operations", []):
        if operation["type"] == "replace_file":
            add(operation.get("patch"), operation["patch_sha256"], operation["target"], "patches/")
    for file in manifest.get("recomp", {}).get("files", []):
        if "source" in file:
            add(file.get("patch"), file["patch_sha256"], file["path"], "recomp/")
        else:
            add(file.get("data"), file["sha256"], None, "recomp/")
    return found


def _check_forward_patch(patch: bytes, target: str) -> None:
    """Accept one file, one binary hunk, and nothing that holds original data."""
    header = (
        re.escape(f"diff --git a/{target} b/{target}\n".encode("ascii"))
        + rb"index [0-9a-f]{40}\.\.[0-9a-f]{40} 100644\nGIT binary patch\n(literal|delta) [0-9]+\n"
    )
    if not re.match(header, patch) or patch.find(b"\n\n") != len(patch) - 2:
        raise PackageError(f"Patch must be a single forward-only Git binary patch of {target}")


def _is_nonnegative_int(value: Any) -> bool:
    return isinstance(value, int) and not isinstance(value, bool) and value >= 0


def _is_sha256(value: Any) -> bool:
    if not isinstance(value, str) or len(value) != 64:
        return False
    try:
        int(value, 16)
        return True
    except ValueError:
        return False


def validate_package(package_path: str | Path) -> PackageInfo:
    path = Path(package_path)
    if path.stat().st_size > MAX_ARCHIVE_BYTES:
        raise PackageError("Package exceeds the maximum compressed size")
    try:
        archive = zipfile.ZipFile(path, "r")
    except (OSError, zipfile.BadZipFile) as exc:
        raise PackageError(f"Not a readable ZIP package: {path}") from exc
    with archive:
        members: dict[str, zipfile.ZipInfo] = {}
        folded: set[str] = set()
        total_uncompressed = 0
        for member in archive.infolist():
            name = _safe_archive_path(member.filename.rstrip("/"))
            if member.is_dir():
                continue
            if name in members or name.casefold() in folded:
                raise PackageError(f"Duplicate or case-colliding archive entry: {name}")
            members[name] = member
            folded.add(name.casefold())
            if member.flag_bits & 0x1:
                raise PackageError(f"Encrypted ZIP entries are not supported: {name}")
            mode = (member.external_attr >> 16) & 0xF000
            if mode == 0xA000:
                raise PackageError(f"ZIP symlinks are not allowed: {name}")
            if member.file_size > MAX_MEMBER_BYTES:
                raise PackageError(f"Archive member exceeds the size limit: {name}")
            total_uncompressed += member.file_size
            if member.file_size and member.compress_size == 0:
                raise PackageError(f"Invalid compressed-size metadata: {name}")
            if member.compress_size and member.file_size / member.compress_size > MAX_COMPRESSION_RATIO:
                raise PackageError(f"Suspicious compression ratio: {name}")
        if MANIFEST_NAME not in members or README_NAME not in members:
            raise PackageError("Package must contain manifest.json and README.md")
        if total_uncompressed > MAX_ARCHIVE_BYTES:
            raise PackageError("Package exceeds the total uncompressed-size limit")
        try:
            manifest = json.loads(archive.read(MANIFEST_NAME))
        except (json.JSONDecodeError, UnicodeDecodeError) as exc:
            raise PackageError("manifest.json is not valid UTF-8 JSON") from exc
        manifest = _validate_manifest(manifest)
        payloads = _payloads(manifest)
        expected = {MANIFEST_NAME, README_NAME, *payloads}
        actual = set(members)
        if actual != expected:
            unknown = sorted(actual - expected)
            missing = sorted(expected - actual)
            details = []
            if unknown:
                details.append(f"unlisted entries: {', '.join(unknown)}")
            if missing:
                details.append(f"missing entries: {', '.join(missing)}")
            raise PackageError("Package contents do not match manifest (" + "; ".join(details) + ")")
        patch_bytes: dict[str, bytes] = {}
        for member_path, (digest, target) in payloads.items():
            data = archive.read(member_path)
            if sha256_bytes(data) != digest:
                raise PackageError(f"Patch checksum mismatch: {member_path}")
            if target is not None:
                _check_forward_patch(data, target)
            patch_bytes[member_path] = data
    return PackageInfo(path=path, manifest=manifest, patch_bytes=patch_bytes)


def apply_package_to_tree(
    package_path: str | Path, tree: str | Path, *, git_executable: str = "git"
) -> list[str]:
    return apply_packages_to_tree([package_path], tree, git_executable=git_executable)


def apply_packages_to_tree(
    package_paths: Iterable[str | Path], tree: str | Path, *, git_executable: str = "git"
) -> list[str]:
    """Check all packages against a disposable tree, then apply them; return the changed files."""
    infos = [validate_package(path) for path in package_paths]
    root = Path(tree).resolve()
    if not root.is_dir():
        raise PackageError(f"Target tree does not exist: {root}")
    try:
        disc = identify_tree(root)
    except DiscError as exc:
        raise PackageError(str(exc)) from exc
    # Without a boot file the packages say which disc it is, and their guards decide.
    apply_to_tree(infos, root, disc or _package_disc(infos[0]), git_executable=git_executable)
    return changed_targets(infos)


def _package_disc(info: PackageInfo) -> Disc:
    if info.version == 2:
        return _manifest_disc(info.manifest)
    serial = info.manifest["game"]["serial"].upper()
    for disc in discs.DISCS:
        if disc.serial == serial:
            return disc
    raise PackageError(f"Unsupported disc: {serial}")


def changed_targets(infos: Iterable[PackageInfo]) -> list[str]:
    """Disc files the packages change, each once, in package order."""
    return list(dict.fromkeys(
        _normal_target(operation["target"]) for info in infos for operation in info.operations
    ))


def check_packages(infos: Sequence[PackageInfo], disc: Disc) -> None:
    """Find a wrong disc and every conflict that shows without looking at the disc's files."""
    changes: dict[str, list[tuple[PackageInfo, dict[str, Any]]]] = {}
    recomp: dict[str, tuple[PackageInfo, str]] = {}
    for info in infos:
        wanted = _package_disc(info)
        # Version 1 names only the serial; its file guards do the rest.
        if wanted.serial != disc.serial or (info.version == 2 and wanted != disc):
            raise PackageError(f"{info.label} is for {wanted.name}, not for {disc.name}")
        for operation in info.operations:
            target = _normal_target(operation["target"])
            for other, other_operation in changes.setdefault(target, []):
                _check_pair(target, other, other_operation, info, operation)
            changes[target].append((info, operation))
        for file in info.recomp_files:
            other, digest = recomp.setdefault(file["path"].casefold(), (info, file["sha256"].lower()))
            if digest != file["sha256"].lower():
                raise PackageError(
                    f"Conflict: {other.label} and {info.label} both have {file['path']} for the recompiled game"
                )


def _check_pair(
    target: str, first: PackageInfo, first_operation: dict[str, Any],
    second: PackageInfo, second_operation: dict[str, Any],
) -> None:
    for info, operation in ((first, first_operation), (second, second_operation)):
        if info.version == 2 and operation["type"] == "replace_file":
            raise PackageError(
                f"Conflict in {target}: {first.label} and {second.label} both change it, "
                f"and {info.label} replaces the whole file"
            )
    if first.version == 1 or second.version == 1:
        return  # known only once the version 1 patch is applied
    left, right = first_operation["ranges"], second_operation["ranges"]
    i = j = 0
    while i < len(left) and j < len(right):
        a, b = left[i], right[j]
        if a["offset"] + a["length"] <= b["offset"]:
            i += 1
        elif b["offset"] + b["length"] <= a["offset"]:
            j += 1
        elif (a["offset"], a["data"].lower()) == (b["offset"], b["data"].lower()):
            i += 1
            j += 1
        else:
            raise PackageError(
                f"Conflict in {target}: {first.label} changes {_place(a)} and {second.label} changes {_place(b)}"
            )


def _place(item: dict[str, Any]) -> str:
    return f"{item['offset']:#x}-{item['offset'] + item['length'] - 1:#x}"


def _guard_hash(data: bytes, offset: int, length: int) -> str:
    start = offset // GUARD_BLOCK * GUARD_BLOCK
    return sha256_bytes(data[start : -(-(offset + length) // GUARD_BLOCK) * GUARD_BLOCK])


def apply_to_tree(
    infos: Sequence[PackageInfo], root: Path, disc: Disc, *, git_executable: str = "git"
) -> None:
    """Check every guard on the unchanged tree, then apply version 1 and version 2 packages."""
    root = root.resolve()  # the temporary folder can be a link or a short Windows name
    check_packages(infos, disc)
    operations = [(info, operation) for info in infos if info.version == 2 for operation in info.operations]
    originals: dict[str, bytes] = {}
    for info, operation in operations:
        target = operation["target"]
        path = _tree_target(root, target)
        if not path.is_file():
            raise PackageError(f"{info.label}: file is missing: {target}")
        if operation["type"] == "replace_file":
            if path.stat().st_size != operation["before_size"]:
                raise PackageError(f"{info.label}: Base size mismatch: {target}")
            if sha256_file(path) != operation["before_sha256"].lower():
                raise PackageError(f"{info.label}: Base SHA-256 mismatch: {target}")
            continue
        data = originals.setdefault(target, path.read_bytes())
        if len(data) != operation["size"]:
            raise PackageError(f"{info.label}: Base size mismatch: {target}")
        for item in operation["ranges"]:
            if _guard_hash(data, item["offset"], item["length"]) != item["guard_sha256"].lower():
                raise PackageError(f"{info.label}: Unexpected original bytes in {target} at {_place(item)}")

    changed_by: dict[str, PackageInfo] = {}
    for info in infos:
        if info.version == 1:
            _apply_v1(info, root, disc, changed_by, git_executable)

    for info, operation in operations:
        target = operation["target"]
        path = _tree_target(root, target)
        if operation["type"] == "replace_file":
            patch = info.patch_bytes[operation["patch"]]
            data = apply_forward_patch(path.read_bytes(), patch, target, git_executable)
            if len(data) != operation["after_size"] or sha256_bytes(data) != operation["after_sha256"].lower():
                raise PackageError(f"{info.label}: Result SHA-256 mismatch: {target}")
            path.write_bytes(data)
            continue
        original, current = originals[target], bytearray(path.read_bytes())
        for item in operation["ranges"]:
            place = slice(item["offset"], item["offset"] + item["length"])
            new = bytes.fromhex(item["data"])
            if len(current) != len(original) or current[place] not in (original[place], new):
                raise PackageError(
                    f"Conflict in {target}: {changed_by[target].label} and {info.label} "
                    f"both change {_place(item)}"
                )
            current[place] = new
        path.write_bytes(current)


def _run_git(arguments: Sequence[str], folder: Path, git_executable: str) -> bytes:
    """Run Git on plain files in ``folder``, even if a parent folder is a Git checkout.

    Inside a checkout, ``git apply`` skips the files of a subfolder and still succeeds.
    """
    env = {
        key: value for key, value in os.environ.items()
        if key not in ("GIT_DIR", "GIT_WORK_TREE", "GIT_INDEX_FILE")
    }
    env["GIT_CEILING_DIRECTORIES"] = str(folder.resolve().parent)
    env["GIT_DEFAULT_HASH"] = "sha1"  # the patch format has 40-digit IDs
    result = subprocess.run(
        [git_executable, *GIT_EXACT_BYTES, *arguments], cwd=folder, env=env, capture_output=True, check=False
    )
    if result.returncode:
        raise PackageError(f"Git failed: {result.stderr.decode('utf-8', 'replace').strip()}")
    return result.stdout


def apply_forward_patch(before: bytes, patch: bytes, target: str, git_executable: str = "git") -> bytes:
    with tempfile.TemporaryDirectory(prefix="hsgf-patch-") as temp:
        folder = Path(temp) / "files"
        path = _tree_target(folder.resolve(), target)
        path.parent.mkdir(parents=True)
        path.write_bytes(before)
        patch_path = Path(temp) / "change.patch"
        patch_path.write_bytes(patch)
        _run_git(["apply", "--binary", str(patch_path)], folder, git_executable)
        return path.read_bytes()


def _apply_v1(
    info: PackageInfo, root: Path, disc: Disc, changed_by: dict[str, PackageInfo], git_executable: str
) -> None:
    """Apply a version 1 package, whose guards cover whole files."""
    system_path = root / SYSTEM_PATH
    table = slice(disc.table_start, disc.table_end)
    edits_system = any(_normal_target(operation["target"]) == SYSTEM_PATH for operation in info.operations)
    old_table = system_path.read_bytes()[table] if edits_system and system_path.is_file() else None
    for operation in info.operations:
        target = _normal_target(operation["target"])
        target_path = _tree_target(root, operation["target"])
        exists = target_path.is_file()
        if operation["type"] == "add_file":
            if exists:
                raise PackageError(f"{info.label}: add_file target already exists: {target}")
            continue
        if not exists:
            raise PackageError(f"{info.label}: Patch target is missing: {target}")
        if (
            target_path.stat().st_size != operation["before_size"]
            or sha256_file(target_path) != operation["before_sha256"]
        ):
            if target in changed_by:
                raise PackageError(
                    f"Conflict in {target}: {changed_by[target].label} changed it, and {info.label} "
                    "is a version 1 package that needs the whole file as it was"
                )
            raise PackageError(f"{info.label}: Base SHA-256 mismatch: {target}")
    with tempfile.TemporaryDirectory(prefix="hsgf-patch-") as temp:
        for number, patch_data in enumerate(info.patch_bytes.values()):
            patch_path = Path(temp) / f"{number}.patch"
            patch_path.write_bytes(patch_data)
            for check in (["--check"], []):
                _run_git(["apply", "--binary", *check, str(patch_path)], root, git_executable)
    for operation in info.operations:
        target = _normal_target(operation["target"])
        target_path = _tree_target(root, operation["target"])
        if not target_path.is_file():
            raise PackageError(f"{info.label}: Patch did not produce target: {target}")
        if target_path.stat().st_size != operation["after_size"]:
            raise PackageError(f"{info.label}: Result size mismatch: {target}")
        if sha256_file(target_path) != operation["after_sha256"]:
            raise PackageError(f"{info.label}: Result SHA-256 mismatch: {target}")
        changed_by[target] = info
    if old_table is not None and system_path.read_bytes()[table] != old_table:
        raise PackageError(f"{info.label} changes the file table in {SYSTEM_PATH}, which only the ISO builder may write")


def _tree_target(root: Path, relative: str) -> Path:
    _normal_target(relative)
    target = root.joinpath(*PurePosixPath(relative).parts).resolve()
    if root != target and root not in target.parents:
        raise PackageError(f"Target escapes the staging tree: {relative}")
    return target


def create_package(
    *,
    base_tree: str | Path,
    modified_tree: str | Path,
    selected_paths: Iterable[str] = (),
    operation_types: Mapping[str, str] | None = None,
    output: str | Path,
    package_id: str,
    name: str,
    version: str,
    disc: str | None = None,
    recomp_tree: str | Path | None = None,
    readme: str = "Patch package generated with HSGF Mod Manager.",
    git_executable: str = "git",
) -> Path:
    """Build a version 2 .hsgf archive from selected base/result files."""
    base = Path(base_tree).resolve()
    modified = Path(modified_tree).resolve()
    if not base.is_dir() or not modified.is_dir():
        raise PackageError("Base and modified trees must be existing directories")
    selected = list(selected_paths)
    if not selected and recomp_tree is None:
        raise PackageError("Select at least one file")
    normalized = [_normal_target(item) for item in selected]
    if len(set(normalized)) != len(normalized):
        raise PackageError("Selected paths contain duplicates or case-only collisions")
    disc_info = _new_package_disc(base, disc)
    operations: list[dict[str, Any]] = []
    payloads: dict[str, bytes] = {}
    for number, relative in enumerate(selected, 1):
        kind = (operation_types or {}).get(relative)
        if kind == "add_file":
            raise PackageError(ADD_FILE_REFUSED)
        if kind not in ALLOWED_OPERATIONS:
            raise PackageError(f"Select an operation type for {relative}")
        target = _checked_path(_normal_target(relative))
        source, result = _tree_target(base, relative), _tree_target(modified, relative)
        if not source.is_file() or not result.is_file():
            raise PackageError(f"Existing-file operation requires both files: {relative}")
        before, after = source.read_bytes(), result.read_bytes()
        if before == after:
            raise PackageError(f"Selected file is unchanged: {relative}")
        if kind == "patch_file":
            if len(before) != len(after):
                raise PackageError(f"patch_file must preserve size: {relative}; use replace_file to resize")
            operation = {"size": len(before), "ranges": _changed_ranges(before, after)}
        else:
            patch = _make_forward_patch(before, after, target, git_executable)
            member = f"patches/{number:04d}.patch"
            payloads[member] = patch
            operation = {
                "before_size": len(before),
                "before_sha256": sha256_bytes(before),
                "after_size": len(after),
                "after_sha256": sha256_bytes(after),
                "patch": member,
                "patch_sha256": sha256_bytes(patch),
            }
        operations.append({"type": kind, "target": target, **operation})
    manifest: dict[str, Any] = {
        "format": FORMAT_ID,
        "format_version": FORMAT_VERSION,
        "id": package_id,
        "name": name,
        "version": version,
        "authors": [],
        "disc": {"name": disc_info.name, "serial": disc_info.serial, "boot_sha256": disc_info.boot_sha256},
        "operations": operations,
    }
    if recomp_tree is not None:
        manifest["recomp"] = _recomp_section(Path(recomp_tree).resolve(), base, payloads, git_executable)
    _validate_manifest(manifest)
    output_path = Path(output).resolve()
    manifest_bytes = (json.dumps(manifest, indent=2) + "\n").encode("utf-8")
    try:
        output_path.parent.mkdir(parents=True, exist_ok=True)
        with zipfile.ZipFile(output_path, "w", compression=zipfile.ZIP_DEFLATED, compresslevel=6) as archive:
            archive.writestr(MANIFEST_NAME, manifest_bytes)
            archive.writestr(README_NAME, readme.rstrip() + "\n")
            for member, data in payloads.items():
                archive.writestr(member, data)
    except OSError as exc:
        raise PackageError(f"Could not write package: {exc}") from exc
    validate_package(output_path)
    return output_path


def _new_package_disc(base: Path, disc_id: str | None) -> Disc:
    try:
        found = identify_tree(base)
        chosen = disc_by_id(disc_id) if disc_id else found or discs.DISCS[0]
    except DiscError as exc:
        raise PackageError(str(exc)) from exc
    if found is not None and found != chosen:
        raise PackageError(f"The base tree is {found.name}, not {chosen.name}")
    return chosen


def _changed_ranges(before: bytes, after: bytes) -> list[dict[str, Any]]:
    """Every run of changed bytes; never an unchanged byte, which would be original data."""
    runs: list[list[int]] = []
    for block in range(0, len(before), 4096):
        old, new = before[block : block + 4096], after[block : block + 4096]
        if old == new:
            continue
        for offset, (a, b) in enumerate(zip(old, new, strict=True), block):
            if a != b:
                if runs and runs[-1][1] == offset:
                    runs[-1][1] = offset + 1
                else:
                    runs.append([offset, offset + 1])
    return [
        {
            "offset": start,
            "length": end - start,
            "guard_sha256": _guard_hash(before, start, end - start),
            "data": after[start:end].hex(),
        }
        for start, end in runs
    ]


def _make_forward_patch(before: bytes, after: bytes, target: str, git_executable: str) -> bytes:
    with tempfile.TemporaryDirectory(prefix="hsgf-create-") as temp:
        repo = Path(temp)
        _run_git(["init", "-q"], repo, git_executable)
        # Text hunks carry original lines, so treat every file as binary.
        attributes = repo / ".git" / "info" / "attributes"
        attributes.parent.mkdir(exist_ok=True)
        attributes.write_text("* -diff -text -filter -ident\n")
        path = _tree_target(repo.resolve(), target)
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_bytes(before)
        _run_git(["--literal-pathspecs", "add", "--force", "--", target], repo, git_executable)
        path.write_bytes(after)
        patch = _run_git(
            # Git keeps the smaller of "literal" (the whole new file) and "delta". Without
            # compression that is nearly always the delta, which leaves out what did not change.
            ["-c", "core.compression=0", "--literal-pathspecs", "diff", "--binary", "--full-index", "--no-ext-diff", "--no-color",
             "--src-prefix=a/", "--dst-prefix=b/", "--", target],
            repo, git_executable,
        )
    # Git writes the new data first, then the original data for going back. Drop the latter.
    forward = _compress_hunk(patch[: patch.index(b"\n\n")])
    _check_forward_patch(forward, target)
    return forward


def _compress_hunk(patch: bytes) -> bytes:
    """Compress the data of a Git binary patch that was made without compression."""
    *header, rest = patch.split(b"\n", 4)
    # Each line is a letter for its length, 1 to 52 bytes, and the data in base 85.
    letters = b"ABCDEFGHIJKLMNOPQRSTUVWXYZabcdefghijklmnopqrstuvwxyz"
    data = zlib.compress(zlib.decompress(b"".join(
        base64.b85decode(line[1:])[: letters.index(line[0]) + 1] for line in rest.split(b"\n")
    )), 9)
    lines = [
        letters[len(chunk) - 1 : len(chunk)] + base64.b85encode(chunk, pad=True)
        for chunk in (data[start : start + 52] for start in range(0, len(data), 52))
    ]
    return b"\n".join([*header, *lines, b"", b""])


def _recomp_section(
    tree: Path, base: Path, payloads: dict[str, bytes], git_executable: str
) -> dict[str, Any]:
    """Describe a folder for HSGF_FILES. Files made from a disc file are stored as changes to it."""
    disc_files: dict[int, list[Path]] = {}
    for path in base.rglob("*"):
        if path.is_file():
            disc_files.setdefault(path.stat().st_size, []).append(path)
    files: list[dict[str, Any]] = []
    # Path sorts without regard to case on Windows; the package must not depend on the system.
    found = sorted((path for path in tree.rglob("*") if path.is_file()), key=lambda path: path.relative_to(tree).parts)
    for number, path in enumerate(found, 1):
        relative = _checked_path(path.relative_to(tree).as_posix())
        _recomp_feature(relative)
        if _tree_target(base, relative.upper()).is_file():
            raise PackageError(f"{relative} is a file of the disc; use replace_file")
        data = path.read_bytes()
        if any(same.read_bytes() == data for same in disc_files.get(len(data), [])):
            raise PackageError(f"{relative} is an unmodified file of the disc")
        entry: dict[str, Any] = {"path": relative, "size": len(data), "sha256": sha256_bytes(data)}
        parts = relative.upper().split("/")
        ends = ("/".join(parts[start:]) for start in range(1, len(parts)))
        source = next((end for end in ends if _tree_target(base, end).is_file()), None)
        if source is None:
            entry["data"] = member = f"recomp/{number:04d}.bin"
            payloads[member] = data
        else:
            before = _tree_target(base, source).read_bytes()
            entry["patch"] = member = f"recomp/{number:04d}.patch"
            payloads[member] = _make_forward_patch(before, data, relative, git_executable)
            entry |= {
                "source": source,
                "source_size": len(before),
                "source_sha256": sha256_bytes(before),
                "patch_sha256": sha256_bytes(payloads[member]),
            }
        files.append(entry)
    if not files:
        raise PackageError(f"No files for the recompiled game in {tree}")
    return {"requires": sorted({_recomp_feature(file["path"]) for file in files}), "files": files}
