"""Shared fixtures for the HSGF Mod Manager test suite."""

from __future__ import annotations

import struct
from pathlib import Path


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
