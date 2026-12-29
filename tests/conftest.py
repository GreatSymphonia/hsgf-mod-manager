"""Shared fixtures for the HSGF Mod Manager test suite."""

from __future__ import annotations

import dataclasses
import hashlib
import json
import struct
import subprocess
import zipfile
from pathlib import Path

import pytest

from hsgf_mod_manager import discs


@pytest.fixture(autouse=True)
def synthetic_disc(monkeypatch):
    """The made-up discs have b"BOOT" as boot file; let that stand for the USA disc."""
    usa, *others = discs.DISCS
    boot = hashlib.sha256(b"BOOT").hexdigest()
    monkeypatch.setattr(discs, "DISCS", (dataclasses.replace(usa, boot_sha256=boot), *others))


def create_v1_package(
    *, base_tree: Path, modified_tree: Path, selected_paths: list[str],
    operation_types: dict[str, str], output: Path, package_id: str, name: str, version: str,
) -> Path:
    """Make a package as the version 1 tool did; the current tool only reads them."""
    repo = output.parent / (output.name + "-repo")
    repo.mkdir()

    def git(*args: str) -> bytes:
        settings = ["-c", "core.autocrlf=false", "-c", "core.safecrlf=false"]
        return subprocess.run(["git", *settings, *args], cwd=repo, check=True, capture_output=True).stdout

    git("init", "-q")
    operations = []
    for path in selected_paths:
        kind, staged = operation_types[path], repo / path
        staged.parent.mkdir(parents=True, exist_ok=True)
        before = None if kind == "add_file" else (base_tree / path).read_bytes()
        after = (modified_tree / path).read_bytes()
        if before is not None:
            staged.write_bytes(before)
            git("add", "--", path)
        else:
            staged.write_bytes(b"")
            git("add", "-N", "--", path)
        staged.write_bytes(after)
        operation = {
            "type": kind, "target": path.upper(), "patch": "patches/0001-selected-files.patch",
            "before_sha256": None if before is None else hashlib.sha256(before).hexdigest(),
            "before_size": None if before is None else len(before),
            "after_sha256": hashlib.sha256(after).hexdigest(), "after_size": len(after),
        }
        if kind == "patch_file":
            operation["diff_kind"] = "binary" if b"\x00" in before + after else "text"
            operation["same_size"] = len(before) == len(after)
        operations.append(operation)
    patch = git("diff", "--binary", "--full-index", "--no-ext-diff", "--", *selected_paths)
    manifest = {
        "format": "hsgf-patch-package", "format_version": 1,
        "id": package_id, "name": name, "version": version, "authors": [],
        "game": {"id": "hot-shots-golf-fore", "serial": "SCUS_974.01", "region": "USA"},
        "patches": [{"path": "patches/0001-selected-files.patch", "sha256": hashlib.sha256(patch).hexdigest()}],
        "operations": operations,
    }
    with zipfile.ZipFile(output, "w", zipfile.ZIP_DEFLATED) as archive:
        archive.writestr("manifest.json", json.dumps(manifest))
        archive.writestr("README.md", "Version 1 package.\n")
        archive.writestr("patches/0001-selected-files.patch", patch, zipfile.ZIP_STORED)
    return output


def both_u32(value: int) -> bytes:
    return struct.pack("<I", value) + struct.pack(">I", value)


def directory_record(name: bytes, extent: int, size: int, flags: int = 0) -> bytes:
    length = 33 + len(name) + (1 if len(name) % 2 == 0 else 0)
    record = bytearray(length)
    record[0] = length
    record[1] = 0
    record[2:10] = both_u32(extent)
    record[10:18] = both_u32(size)
    record[18:25] = bytes((126, 1, 1, 0, 0, 0, 0))
    record[25] = flags
    record[26:28] = b"\x00\x00"
    record[28:32] = b"\x01\x00\x01\x00"
    record[32] = len(name)
    record[33 : 33 + len(name)] = name
    return bytes(record)


def directory_sector(entries: list[bytes], sector_size: int = 2048) -> bytes:
    data = b"".join(entries)
    return data + bytes(sector_size - len(data))


def make_system_iso(path: Path, system_size: int = 1_308_416, sector_size: int = 2048) -> None:
    """Write a synthetic ISO whose SYSTEM.BIN has the real size and table room."""
    system_sectors = (system_size + sector_size - 1) // sector_size
    volume_sectors = 23 + system_sectors
    image = bytearray(volume_sectors * sector_size)
    pvd = memoryview(image)[16 * sector_size : 17 * sector_size]
    pvd[0:7] = bytes((1,)) + b"CD001" + bytes((1,))
    pvd[40:72] = b"HSGF TEST".ljust(32, b" ")
    pvd[80:88] = both_u32(volume_sectors)
    root = directory_record(b"\x00", 20, sector_size, flags=2)
    pvd[156 : 156 + len(root)] = root
    image[20 * sector_size : 21 * sector_size] = directory_sector([
        directory_record(b"\x00", 20, sector_size, flags=2),
        directory_record(b"\x01", 20, sector_size, flags=2),
        directory_record(b"SCUS_974.01;1", 21, 4),
        directory_record(b"ZZBIN", 22, sector_size, flags=2),
    ], sector_size)
    image[21 * sector_size : 21 * sector_size + 4] = b"BOOT"
    image[22 * sector_size : 23 * sector_size] = directory_sector([
        directory_record(b"\x00", 22, sector_size, flags=2),
        directory_record(b"\x01", 20, sector_size, flags=2),
        directory_record(b"SYSTEM.BIN;1", 23, system_size),
    ], sector_size)
    image[23 * sector_size : 23 * sector_size + system_size] = bytes(system_size)
    path.write_bytes(image)


def make_test_iso(path: Path, sector_size: int = 2048) -> None:
    """Write a minimal synthetic ISO with SCUS_974.01 and ZZBIN/SYSTEM.BIN."""
    image = bytearray(24 * sector_size)
    pvd = memoryview(image)[16 * sector_size : 17 * sector_size]
    pvd[0:7] = bytes((1,)) + b"CD001" + bytes((1,))
    pvd[40:72] = b"HSGF TEST".ljust(32, b" ")
    pvd[80:88] = both_u32(24)
    root = directory_record(b"\x00", 20, sector_size, flags=2)
    pvd[156 : 156 + len(root)] = root
    root_dir = directory_sector([
        directory_record(b"\x00", 20, sector_size, flags=2),
        directory_record(b"\x01", 20, sector_size, flags=2),
        directory_record(b"SCUS_974.01;1", 21, 4),
        directory_record(b"ZZBIN", 22, sector_size, flags=2),
    ], sector_size)
    zzbin_dir = directory_sector([
        directory_record(b"\x00", 22, sector_size, flags=2),
        directory_record(b"\x01", 20, sector_size, flags=2),
        directory_record(b"SYSTEM.BIN;1", 23, 6),
    ], sector_size)
    image[20 * sector_size : 21 * sector_size] = root_dir
    image[21 * sector_size : 21 * sector_size + 4] = b"BOOT"
    image[22 * sector_size : 23 * sector_size] = zzbin_dir
    image[23 * sector_size : 23 * sector_size + 6] = b"SYSTEM"
    path.write_bytes(image)
