from __future__ import annotations

import hashlib
import os
import struct
import tempfile
from pathlib import Path

import pytest
from conftest import make_system_iso

from hsgf_mod_manager.iso9660 import SECTOR_SIZE, extract_iso, inspect_iso, read_iso_file
from hsgf_mod_manager.iso_writer import apply_package_to_iso
from hsgf_mod_manager.package import create_package

SYSTEM_BASE = 0x22CC80
SYSTEM_POWER = 0x363110 - SYSTEM_BASE
SYSTEM_SIZE = 1_308_416


def _both_u32(value: int) -> bytes:
    return struct.pack("<I", value) + struct.pack(">I", value)


def _record(name: bytes, extent: int, size: int, flags: int = 0) -> bytes:
    length = 33 + len(name) + (1 if len(name) % 2 == 0 else 0)
    record = bytearray(length)
    record[0] = length
    record[2:10] = _both_u32(extent)
    record[10:18] = _both_u32(size)
    record[18:25] = bytes((126, 1, 1, 0, 0, 0, 0))
    record[25] = flags
    record[28:32] = b"\x01\x00\x01\x00"
    record[32] = len(name)
    record[33 : 33 + len(name)] = name
    return bytes(record)


def _directory(entries: list[bytes]) -> bytes:
    content = b"".join(entries)
    return content + bytes(SECTOR_SIZE - len(content))


def _iso_fixture(path: Path) -> None:
    system_sectors = (SYSTEM_SIZE + SECTOR_SIZE - 1) // SECTOR_SIZE
    volume_sectors = 23 + system_sectors
    image = bytearray(volume_sectors * SECTOR_SIZE)
    pvd = memoryview(image)[16 * SECTOR_SIZE : 17 * SECTOR_SIZE]
    pvd[0:7] = bytes((1,)) + b"CD001" + bytes((1,))
    pvd[40:72] = b"HSGF TEST".ljust(32, b" ")
    pvd[80:88] = _both_u32(volume_sectors)
    root = _record(b"\x00", 20, SECTOR_SIZE, flags=2)
    pvd[156 : 156 + len(root)] = root
    image[20 * SECTOR_SIZE : 21 * SECTOR_SIZE] = _directory([
        _record(b"\x00", 20, SECTOR_SIZE, flags=2),
        _record(b"\x01", 20, SECTOR_SIZE, flags=2),
        _record(b"SCUS_974.01;1", 21, 4),
        _record(b"ZZBIN", 22, SECTOR_SIZE, flags=2),
    ])
    image[21 * SECTOR_SIZE : 21 * SECTOR_SIZE + 4] = b"BOOT"
    image[22 * SECTOR_SIZE : 23 * SECTOR_SIZE] = _directory([
        _record(b"\x00", 22, SECTOR_SIZE, flags=2),
        _record(b"\x01", 20, SECTOR_SIZE, flags=2),
        _record(b"SYSTEM.BIN;1", 23, SYSTEM_SIZE),
    ])
    image[23 * SECTOR_SIZE : 23 * SECTOR_SIZE + SYSTEM_SIZE] = bytes(SYSTEM_SIZE)
    path.write_bytes(image)


def test_same_size_system_patch_creates_verified_iso_copy(tmp_path: Path):
    original = tmp_path / "original.iso"
    _iso_fixture(original)
    base_tree = tmp_path / "base"
    modified_tree = tmp_path / "modified"
    base_tree.mkdir()
    modified_tree.mkdir()
    system = bytes(SYSTEM_SIZE)
    (base_tree / "ZZBIN").mkdir()
    (modified_tree / "ZZBIN").mkdir()
    (base_tree / "ZZBIN/SYSTEM.BIN").write_bytes(system)
    patched = bytearray(system)
    patched[SYSTEM_POWER : SYSTEM_POWER + 4] = struct.pack("<f", 1.10)
    (modified_tree / "ZZBIN/SYSTEM.BIN").write_bytes(patched)
    package = tmp_path / "power-test.hsgf"
    create_package(
        base_tree=base_tree,
        modified_tree=modified_tree,
        selected_paths=["ZZBIN/SYSTEM.BIN"],
        operation_types={"ZZBIN/SYSTEM.BIN": "patch_file"},
        output=package,
        package_id="org.example.power-test",
        name="Power test",
        version="0.1.0",
    )

    output = tmp_path / "patched.iso"
    before_hash = hashlib.sha256(original.read_bytes()).hexdigest()
    apply_package_to_iso(package, original, output)
    assert hashlib.sha256(original.read_bytes()).hexdigest() == before_hash
    assert output.exists()
    system_entry = inspect_iso(output).find("ZZBIN/SYSTEM.BIN")
    assert system_entry is not None
    assert read_iso_file(output, system_entry) == bytes(patched)


@pytest.mark.skipif(os.name == "nt", reason="links need extra rights on Windows")
def test_the_temporary_folder_may_be_a_link(tmp_path: Path, monkeypatch):
    iso = tmp_path / "disc.iso"
    make_system_iso(iso)
    for folder in ("base", "modified"):
        extract_iso(iso, tmp_path / folder)
    (tmp_path / "modified/SCUS_974.01").write_bytes(b"BOAT")
    package = create_package(
        base_tree=tmp_path / "base", modified_tree=tmp_path / "modified", selected_paths=["SCUS_974.01"],
        operation_types={"SCUS_974.01": "patch_file"}, output=tmp_path / "a.hsgf",
        package_id="org.test.a", name="a", version="1",
    )
    (tmp_path / "real").mkdir()
    (tmp_path / "link").symlink_to(tmp_path / "real")
    monkeypatch.setattr(tempfile, "tempdir", str(tmp_path / "link"))
    apply_package_to_iso(package, iso, tmp_path / "out.iso")
    assert (tmp_path / "out.iso").is_file()
