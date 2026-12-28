from __future__ import annotations

import struct
from pathlib import Path

from hsgf_mod_manager.iso9660 import SECTOR_SIZE, extract_iso, inspect_iso


def _both_u32(value: int) -> bytes:
    return struct.pack("<I", value) + struct.pack(">I", value)


def _record(name: bytes, extent: int, size: int, flags: int = 0) -> bytes:
    length = 33 + len(name) + (1 if len(name) % 2 == 0 else 0)
    record = bytearray(length)
    record[0] = length
    record[1] = 0
    record[2:10] = _both_u32(extent)
    record[10:18] = _both_u32(size)
    record[18:25] = bytes((126, 1, 1, 0, 0, 0, 0))
    record[25] = flags
    record[26:28] = b"\x00\x00"
    record[28:32] = b"\x01\x00\x01\x00"
    record[32] = len(name)
    record[33 : 33 + len(name)] = name
    return bytes(record)


def _directory(entries: list[bytes]) -> bytes:
    data = b"".join(entries)
    return data + bytes(SECTOR_SIZE - len(data))


def _make_iso(path: Path) -> None:
    image = bytearray(24 * SECTOR_SIZE)
    pvd = memoryview(image)[16 * SECTOR_SIZE : 17 * SECTOR_SIZE]
    pvd[0:7] = bytes((1,)) + b"CD001" + bytes((1,))
    pvd[40:72] = b"HSGF TEST".ljust(32, b" ")
    pvd[80:88] = _both_u32(24)
    root = _record(b"\x00", 20, SECTOR_SIZE, flags=2)
    pvd[156 : 156 + len(root)] = root
    root_dir = _directory([
        _record(b"\x00", 20, SECTOR_SIZE, flags=2),
        _record(b"\x01", 20, SECTOR_SIZE, flags=2),
        _record(b"SCUS_974.01;1", 21, 4),
        _record(b"ZZBIN", 22, SECTOR_SIZE, flags=2),
    ])
    zzbin_dir = _directory([
        _record(b"\x00", 22, SECTOR_SIZE, flags=2),
        _record(b"\x01", 20, SECTOR_SIZE, flags=2),
        _record(b"SYSTEM.BIN;1", 23, 6),
    ])
    image[20 * SECTOR_SIZE : 21 * SECTOR_SIZE] = root_dir
    image[21 * SECTOR_SIZE : 21 * SECTOR_SIZE + 4] = b"BOOT"
    image[22 * SECTOR_SIZE : 23 * SECTOR_SIZE] = zzbin_dir
    image[23 * SECTOR_SIZE : 23 * SECTOR_SIZE + 6] = b"SYSTEM"
    path.write_bytes(image)


def test_inspect_and_extract_minimal_iso(tmp_path: Path):
    image = tmp_path / "test.iso"
    output = tmp_path / "files"
    _make_iso(image)

    inventory = inspect_iso(image)
    assert inventory.volume_id == "HSGF TEST"
    assert inventory.sector_count == 24
    assert inventory.find("scus_974.01") is not None
    assert inventory.find("ZZBIN/SYSTEM.BIN") is not None

    extract_iso(image, output)
    assert (output / "SCUS_974.01").read_bytes() == b"BOOT"
    assert (output / "ZZBIN/SYSTEM.BIN").read_bytes() == b"SYSTEM"
