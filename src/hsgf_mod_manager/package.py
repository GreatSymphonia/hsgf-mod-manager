"""Experimental .hsgf ZIP package creation, validation, and file-tree application."""

from __future__ import annotations

import hashlib
import json
import subprocess
import tempfile
import zipfile
from collections.abc import Iterable, Mapping
from dataclasses import dataclass
from pathlib import Path, PurePosixPath
from typing import Any

FORMAT_ID = "hsgf-patch-package"
FORMAT_VERSION = 1
MANIFEST_NAME = "manifest.json"
README_NAME = "README.md"
MAX_ARCHIVE_BYTES = 2 * 1024 * 1024 * 1024
MAX_MEMBER_BYTES = 1024 * 1024 * 1024
MAX_COMPRESSION_RATIO = 1000
ALLOWED_OPERATIONS = {"replace_file", "patch_file", "add_file"}
# Git for Windows converts line endings by default, which would change patched files.
GIT_EXACT_BYTES = ("-c", "core.autocrlf=false", "-c", "core.safecrlf=false")


class PackageError(ValueError):
    """A package is malformed, unsafe, or incompatible with the requested operation."""


@dataclass(frozen=True)
class PackageInfo:
    path: Path
    manifest: dict[str, Any]
    patch_bytes: dict[str, bytes]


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
    if manifest.get("format_version") != FORMAT_VERSION:
        raise PackageError(f"Unsupported format version: {manifest.get('format_version')!r}")
    for field in ("id", "name", "version"):
        if not isinstance(manifest.get(field), str) or not manifest[field].strip():
            raise PackageError(f"Manifest field {field!r} must be a non-empty string")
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
    return manifest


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
        expected = {MANIFEST_NAME, README_NAME}
        expected.update(patch["path"] for patch in manifest["patches"])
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
        for patch in manifest["patches"]:
            data = archive.read(patch["path"])
            if sha256_bytes(data) != patch["sha256"]:
                raise PackageError(f"Patch checksum mismatch: {patch['path']}")
            patch_bytes[patch["path"]] = data
    return PackageInfo(path=path, manifest=manifest, patch_bytes=patch_bytes)


def apply_package_to_tree(
    package_path: str | Path,
    tree: str | Path,
    *,
    git_executable: str = "git",
) -> list[str]:
    """Apply a package to a staging tree and verify each pre/postcondition."""
    info = validate_package(package_path)
    root = Path(tree).resolve()
    if not root.is_dir():
        raise PackageError(f"Target tree does not exist: {root}")
    for operation in info.manifest["operations"]:
        target_path = _tree_target(root, operation["target"])
        kind = operation["type"]
        exists = target_path.is_file()
        if kind == "add_file" and exists:
            raise PackageError(f"add_file target already exists: {operation['target']}")
        if kind != "add_file" and not exists:
            raise PackageError(f"Patch target is missing: {operation['target']}")
        if exists:
            if target_path.stat().st_size != operation["before_size"]:
                raise PackageError(f"Base size mismatch: {operation['target']}")
            if sha256_file(target_path) != operation["before_sha256"]:
                raise PackageError(f"Base SHA-256 mismatch: {operation['target']}")
    with tempfile.TemporaryDirectory(prefix="hsgf-patch-") as temp:
        patch_root = Path(temp)
        for patch_path, patch_data in info.patch_bytes.items():
            destination = patch_root.joinpath(*PurePosixPath(patch_path).parts)
            destination.parent.mkdir(parents=True, exist_ok=True)
            destination.write_bytes(patch_data)
            result = subprocess.run(
                [git_executable, *GIT_EXACT_BYTES, "apply", "--binary", "--check", str(destination)],
                cwd=root,
                text=True,
                capture_output=True,
                check=False,
            )
            if result.returncode:
                raise PackageError(f"Git patch preflight failed: {result.stderr.strip()}")
            result = subprocess.run(
                [git_executable, *GIT_EXACT_BYTES, "apply", "--binary", str(destination)],
                cwd=root,
                text=True,
                capture_output=True,
                check=False,
            )
            if result.returncode:
                raise PackageError(f"Git patch application failed: {result.stderr.strip()}")
    for operation in info.manifest["operations"]:
        target_path = _tree_target(root, operation["target"])
        if not target_path.is_file():
            raise PackageError(f"Patch did not produce target: {operation['target']}")
        if target_path.stat().st_size != operation["after_size"]:
            raise PackageError(f"Result size mismatch: {operation['target']}")
        if sha256_file(target_path) != operation["after_sha256"]:
            raise PackageError(f"Result SHA-256 mismatch: {operation['target']}")
    return [operation["target"] for operation in info.manifest["operations"]]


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
    selected_paths: Iterable[str],
    operation_types: Mapping[str, str],
    output: str | Path,
    package_id: str,
    name: str,
    version: str,
    serial: str = "SCUS_974.01",
    region: str = "USA",
    readme: str = "Patch package generated with HSGF Mod Manager.",
    git_executable: str = "git",
) -> Path:
    """Build an experimental .hsgf archive from selected base/result files."""
    base = Path(base_tree).resolve()
    modified = Path(modified_tree).resolve()
    if not base.is_dir() or not modified.is_dir():
        raise PackageError("Base and modified trees must be existing directories")
    selected = list(selected_paths)
    if not selected:
        raise PackageError("Select at least one file")
    normalized = [_normal_target(item) for item in selected]
    if len(set(normalized)) != len(normalized):
        raise PackageError("Selected paths contain duplicates or case-only collisions")
    output_path = Path(output).resolve()
    output_path.parent.mkdir(parents=True, exist_ok=True)
    operations: list[dict[str, Any]] = []
    with tempfile.TemporaryDirectory(prefix="hsgf-create-") as temp:
        repo = Path(temp)
        subprocess.run([git_executable, "init", "-q"], cwd=repo, check=True)
        subprocess.run([git_executable, "config", "core.autocrlf", "false"], cwd=repo, check=True)
        subprocess.run([git_executable, "config", "core.quotepath", "false"], cwd=repo, check=True)
        subprocess.run([git_executable, "config", "user.name", "HSGF Mod Manager"], cwd=repo, check=True)
        subprocess.run([git_executable, "config", "user.email", "hsgf-mod-manager@localhost"], cwd=repo, check=True)
        for relative in selected:
            safe = _normal_target(relative)
            source = _tree_target(base, relative)
            target = _tree_target(modified, relative)
            staged = repo.joinpath(*PurePosixPath(relative).parts)
            kind = operation_types.get(relative)
            if kind not in ALLOWED_OPERATIONS:
                raise PackageError(f"Select an operation type for {relative}")
            if kind == "add_file":
                if source.exists() or not target.is_file():
                    raise PackageError(f"add_file requires a new file in the modified tree: {relative}")
                before_data = None
                after_data = target.read_bytes()
            else:
                if not source.is_file() or not target.is_file():
                    raise PackageError(f"Existing-file operation requires both files: {relative}")
                before_data = source.read_bytes()
                after_data = target.read_bytes()
                diff_kind = "binary" if b"\x00" in before_data + after_data else "text"
                if kind == "patch_file" and diff_kind == "binary" and len(before_data) != len(after_data):
                    raise PackageError(f"Binary patch_file must preserve size: {relative}; use replace_file to resize")
            staged.parent.mkdir(parents=True, exist_ok=True)
            if before_data is not None:
                staged.write_bytes(before_data)
            operation = {
                "type": kind,
                "target": safe,
                "before_sha256": sha256_bytes(before_data) if before_data is not None else None,
                "before_size": len(before_data) if before_data is not None else None,
                "after_sha256": sha256_bytes(after_data),
                "after_size": len(after_data),
            }
            if kind == "patch_file":
                operation["diff_kind"] = diff_kind
                operation["same_size"] = len(before_data) == len(after_data)
            operations.append(operation)
        subprocess.run([git_executable, "add", "--all"], cwd=repo, check=True)
        subprocess.run([git_executable, "commit", "--allow-empty", "-qm", "base"], cwd=repo, check=True)
        for relative in selected:
            target = _tree_target(modified, relative)
            staged = repo.joinpath(*PurePosixPath(relative).parts)
            if operation_types[relative] == "add_file":
                staged.parent.mkdir(parents=True, exist_ok=True)
                staged.write_bytes(target.read_bytes())
                subprocess.run([git_executable, "add", "-N", "--", relative], cwd=repo, check=True)
            else:
                staged.write_bytes(target.read_bytes())
        patch_result = subprocess.run(
            [git_executable, "diff", "--binary", "--full-index", "--no-ext-diff", "--", *selected],
            cwd=repo,
            capture_output=True,
            check=True,
        )
        patch_data = patch_result.stdout
        if not patch_data:
            raise PackageError("Selected files contain no changes")
    patch_relative = "patches/0001-selected-files.patch"
    for operation in operations:
        operation["patch"] = patch_relative
    manifest = {
        "format": FORMAT_ID,
        "format_version": FORMAT_VERSION,
        "id": package_id,
        "name": name,
        "version": version,
        "authors": [],
        "game": {"id": "hot-shots-golf-fore", "serial": serial, "region": region},
        "patches": [{"path": patch_relative, "sha256": sha256_bytes(patch_data)}],
        "operations": operations,
    }
    manifest_bytes = (json.dumps(manifest, indent=2, sort_keys=True) + "\n").encode("utf-8")
    try:
        with zipfile.ZipFile(output_path, "w", compression=zipfile.ZIP_DEFLATED, compresslevel=6) as archive:
            archive.writestr(MANIFEST_NAME, manifest_bytes)
            archive.writestr(README_NAME, readme.rstrip() + "\n")
            archive.writestr(patch_relative, patch_data, compress_type=zipfile.ZIP_STORED)
    except OSError as exc:
        raise PackageError(f"Could not write package: {exc}") from exc
    validate_package(output_path)
    return output_path
