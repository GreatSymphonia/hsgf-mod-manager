"""Preserving ISO9660 writer for guarded file replacements and additions."""

from __future__ import annotations

import math
import shutil
import struct
import tempfile
from dataclasses import dataclass
from pathlib import Path
from typing import Any

from .iso9660 import (
    SECTOR_SIZE,
    IsoEntry,
    extract_iso,
    inspect_iso,
    normalize_disc_path,
    read_iso_file,
)
from .package import PackageError, apply_package_to_tree, sha256_bytes, validate_package

SYSTEM_BASE = 0x22CC80
SYSTEM_TABLE_VA = 0x2F9900
SYSTEM_TABLE_COUNT = 6174


@dataclass(frozen=True)
class TableRow:
    index: int
    offset: int
    path: str
    name_offset: int
    start_sector: int
    end_sector: int
    sector_count: int


class IsoPatchError(ValueError):
    """The image cannot be patched without guessing or corrupting indexes."""


def apply_package_to_iso(
    package_path: str | Path,
    base_iso: str | Path,
    output_iso: str | Path,
) -> Path:
    """Apply a package to a disposable extraction and emit a separate ISO copy."""
    package = validate_package(package_path)
    identity = inspect_iso(base_iso)
    serial = package.manifest["game"]["serial"].upper()
    if identity.find(serial) is None:
        raise IsoPatchError(f"Source image does not contain the required boot file {serial}")
    try:
        with tempfile.TemporaryDirectory(prefix="hsgf-iso-apply-") as temp:
            tree = Path(temp) / "disc"
            extract_iso(base_iso, tree)
            apply_package_to_tree(package_path, tree)
            return patch_iso_from_tree(
                base_iso,
                output_iso,
                tree,
                package.manifest["operations"],
            )
    except (OSError, PackageError) as exc:
        raise IsoPatchError(str(exc)) from exc


def _read_u32(data: bytes | bytearray, offset: int) -> int:
    return struct.unpack_from("<I", data, offset)[0]


def _write_both_u32(data: bytearray, offset: int, value: int) -> None:
    struct.pack_into("<I", data, offset, value)
    struct.pack_into(">I", data, offset + 4, value)


def _write_both_u16(data: bytearray, offset: int, value: int) -> None:
    struct.pack_into("<H", data, offset, value)
    struct.pack_into(">H", data, offset + 2, value)


def _table_rows(system: bytes | bytearray) -> tuple[dict[str, TableRow], list[int], int]:
    start = SYSTEM_TABLE_VA - SYSTEM_BASE
    end = start + SYSTEM_TABLE_COUNT * 32
    if start < 0 or end > len(system):
        raise IsoPatchError("SYSTEM.BIN file table is outside the file")
    rows: dict[str, TableRow] = {}
    free: list[int] = []
    max_name_end = 0
    for index in range(SYSTEM_TABLE_COUNT):
        row_offset = start + index * 32
        pointer = _read_u32(system, row_offset)
        if pointer in (0, 0xFFFFFFFF):
            free.append(index)
            continue
        name_offset = pointer - SYSTEM_BASE
        if name_offset < 0 or name_offset >= len(system):
            raise IsoPatchError(f"Invalid SYSTEM.BIN name pointer in table row {index}")
        terminator = system.find(b"\x00", name_offset, min(len(system), name_offset + 512))
        if terminator < 0:
            raise IsoPatchError(f"Unterminated SYSTEM.BIN path in table row {index}")
        try:
            name = system[name_offset:terminator].decode("ascii")
        except UnicodeDecodeError as exc:
            raise IsoPatchError(f"Non-ASCII SYSTEM.BIN path in table row {index}") from exc
        path = normalize_disc_path(name)
        if path in rows:
            raise IsoPatchError(f"Duplicate SYSTEM.BIN path: {path}")
        rows[path] = TableRow(
            index=index,
            offset=row_offset,
            path=path,
            name_offset=name_offset,
            start_sector=_read_u32(system, row_offset + 8),
            end_sector=_read_u32(system, row_offset + 16),
            sector_count=_read_u32(system, row_offset + 24),
        )
        max_name_end = max(max_name_end, terminator + 1)
    return rows, free, max_name_end


def _name_storage(system: bytes | bytearray, max_name_end: int, table_start: int, path: str) -> int:
    encoded = ("\\" + path.replace("/", "\\")).encode("ascii") + b"\x00"
    candidate = max_name_end
    while candidate + len(encoded) <= table_start:
        if not any(system[candidate : candidate + len(encoded)]):
            return candidate
        candidate += 1
    raise IsoPatchError("No verified free path-string space remains before the SYSTEM.BIN file table")


def _build_directory_record(name: str, extent: int, size: int) -> bytes:
    identifier = (name + ";1").encode("ascii")
    if not identifier or len(identifier) > 221:
        raise IsoPatchError("ISO file identifier is too long")
    length = 33 + len(identifier) + (1 if len(identifier) % 2 == 0 else 0)
    record = bytearray(length)
    record[0] = length
    record[1] = 0
    _write_both_u32(record, 2, extent)
    _write_both_u32(record, 10, size)
    record[18:25] = bytes((126, 1, 1, 0, 0, 0, 0))
    record[25] = 0
    record[26:28] = b"\x00\x00"
    _write_both_u16(record, 28, 1)
    record[32] = len(identifier)
    record[33 : 33 + len(identifier)] = identifier
    return bytes(record)


def _reserve_directory_record(
    image_path: Path,
    extent: int,
    size: int,
    record: bytes,
    sector_patches: dict[int, bytearray],
    display_path: str,
) -> None:
    directory_data = read_iso_file(image_path, IsoEntry(display_path, extent, size, True, 0, 0, display_path))
    for offset, value in enumerate(directory_data):
        if value != 0:
            continue
        sector_number = extent + offset // SECTOR_SIZE
        sector_offset = offset % SECTOR_SIZE
        next_sector = ((offset // SECTOR_SIZE) + 1) * SECTOR_SIZE
        if offset + len(record) > min(next_sector, len(directory_data)):
            continue
        sector_data = sector_patches.setdefault(sector_number, bytearray(_read_sector(image_path, sector_number)))
        if any(sector_data[sector_offset : sector_offset + len(record)]):
            continue
        sector_data[sector_offset : sector_offset + len(record)] = record
        return
    raise IsoPatchError(f"No empty directory-record space for a new file in {display_path or '/'}")


def patch_iso_from_tree(
    base_iso: str | Path,
    output_iso: str | Path,
    patched_tree: str | Path,
    operations: list[dict[str, Any]],
) -> Path:
    """Write selected, already-validated tree changes into a new ISO copy.

    Existing same-size files are updated in place. Resized existing files are
    appended and both the game file table and ISO directory record are updated.
    New files are accepted only when free table/name/directory space is proven.
    """
    base_path = Path(base_iso).resolve()
    output_path = Path(output_iso).resolve()
    if base_path == output_path:
        raise IsoPatchError("Output ISO must not be the source ISO")
    if output_path.exists():
        raise IsoPatchError(f"Output already exists: {output_path}")
    identity = inspect_iso(base_path)
    source_files = {entry.path: entry for entry in identity.files}
    directories = {entry.path: entry for entry in identity.directories}
    tree = Path(patched_tree).resolve()
    if not tree.is_dir():
        raise IsoPatchError(f"Patched tree is missing: {tree}")

    system_entry = identity.find("ZZBIN/SYSTEM.BIN")
    if system_entry is None:
        raise IsoPatchError("ISO is missing ZZBIN/SYSTEM.BIN")
    system_source = read_iso_file(base_path, system_entry)
    system = bytearray((tree / "ZZBIN" / "SYSTEM.BIN").read_bytes())
    if len(system) != system_entry.size:
        raise IsoPatchError("SYSTEM.BIN must remain the same size")
    base_rows, free_rows, max_name_end = _table_rows(system_source)
    current_rows, _, _ = _table_rows(system)
    table_start = SYSTEM_TABLE_VA - SYSTEM_BASE

    changed: list[tuple[dict[str, Any], str, bytes, IsoEntry | None]] = []
    for operation in operations:
        target = normalize_disc_path(operation["target"])
        result_path = tree.joinpath(*target.split("/"))
        if not result_path.is_file():
            raise IsoPatchError(f"Patched file is missing: {target}")
        data = result_path.read_bytes()
        entry = source_files.get(target)
        if operation["type"] == "add_file" and entry is not None:
            raise IsoPatchError(f"Cannot add a file that already exists: {target}")
        if operation["type"] != "add_file" and entry is None:
            raise IsoPatchError(f"Existing ISO file not found: {target}")
        if target == "ZZBIN/SYSTEM.BIN" and len(data) != system_entry.size:
            raise IsoPatchError("SYSTEM.BIN replacements must preserve size")
        changed.append((operation, target, data, entry))

    try:
        shutil.copyfile(base_path, output_path)
        with output_path.open("r+b") as output:
            original_size = base_path.stat().st_size
            next_sector = original_size // SECTOR_SIZE
            directory_sectors: dict[int, bytearray] = {}
            needs_system_write = False

            for operation, target, data, entry in changed:
                is_system = target == "ZZBIN/SYSTEM.BIN"
                if is_system:
                    output.seek(system_entry.extent * SECTOR_SIZE)
                    output.write(data)
                    system[:] = data
                    needs_system_write = True
                    continue

                if entry is None:
                    parent_name, separator, basename = target.rpartition("/")
                    if not separator:
                        parent = None
                        parent_extent, parent_size = _root_directory(base_path)
                        parent_display = ""
                    else:
                        parent = directories.get(parent_name)
                        if parent is None:
                            raise IsoPatchError(f"Parent directory does not exist: {parent_name}")
                        parent_extent, parent_size = parent.extent, parent.size
                        parent_display = parent.path
                    if target in base_rows:
                        raise IsoPatchError(f"New path already occupies a SYSTEM.BIN table entry: {target}")
                    if not free_rows:
                        raise IsoPatchError("No unused SYSTEM.BIN file-table entry is available")
                    row_index = free_rows.pop(0)
                    name_offset = _name_storage(system, max_name_end, table_start, target)
                    name_bytes = ("\\" + target.replace("/", "\\")).encode("ascii") + b"\x00"
                    system[name_offset : name_offset + len(name_bytes)] = name_bytes
                    row_offset = table_start + row_index * 32
                    struct.pack_into("<I", system, row_offset, SYSTEM_BASE + name_offset)
                    file_start = next_sector
                    next_sector = _append_data(output, next_sector, data)
                    _write_table_extent(system, row_offset, file_start, next_sector - file_start)
                    new_record = _build_directory_record(basename, file_start, len(data))
                    if parent is None:
                        _reserve_raw_directory(
                            base_path, parent_extent, parent_size, new_record, directory_sectors
                        )
                    else:
                        _reserve_directory_record(
                            base_path,
                            parent_extent,
                            parent_size,
                            new_record,
                            directory_sectors,
                            parent_display,
                        )
                    needs_system_write = True
                    continue

                if len(data) == entry.size:
                    output.seek(entry.extent * SECTOR_SIZE)
                    output.write(data)
                    continue

                table_row = base_rows.get(target)
                current_row = current_rows.get(target)
                if table_row is None or current_row is None:
                    raise IsoPatchError(f"No matching game file-table entry for resized file: {target}")
                if current_row.start_sector != table_row.start_sector or current_row.sector_count != table_row.sector_count:
                    raise IsoPatchError(f"Patch conflicts with automatic file-table update for {target}")
                file_start = next_sector
                next_sector = _append_data(output, next_sector, data)
                _write_table_extent(system, table_row.offset, file_start, next_sector - file_start)
                directory_record = bytearray(_read_sector(base_path, entry.record_sector))
                record_length = directory_record[entry.record_offset]
                if record_length < 34:
                    raise IsoPatchError(f"Invalid directory record for {target}")
                record = bytearray(directory_record[entry.record_offset : entry.record_offset + record_length])
                _write_both_u32(record, 2, file_start)
                _write_both_u32(record, 10, len(data))
                directory_record[entry.record_offset : entry.record_offset + record_length] = record
                directory_sectors[entry.record_sector] = directory_record
                needs_system_write = True

            for sector, contents in directory_sectors.items():
                output.seek(sector * SECTOR_SIZE)
                output.write(contents)

            if needs_system_write:
                if len(system) != system_entry.size:
                    raise IsoPatchError("SYSTEM.BIN grew while updating the file table")
                output.seek(system_entry.extent * SECTOR_SIZE)
                output.write(system)

            final_sector_count = next_sector
            if final_sector_count > 0xFFFFFFFF:
                raise IsoPatchError("ISO would exceed the 32-bit volume-size limit")
            pvd = bytearray(_read_sector(base_path, 16))
            _write_both_u32(pvd, 80, final_sector_count)
            output.seek(16 * SECTOR_SIZE)
            output.write(pvd)
            output.truncate(final_sector_count * SECTOR_SIZE)
    except Exception:
        output_path.unlink(missing_ok=True)
        raise

    verified = inspect_iso(output_path)
    for operation in operations:
        target = normalize_disc_path(operation["target"])
        entry = verified.find(target)
        if entry is None:
            raise IsoPatchError(f"Output ISO is missing {target}")
        if entry.size != operation["after_size"]:
            raise IsoPatchError(f"Output ISO has unexpected size for {target}")
        if sha256_bytes(read_iso_file(output_path, entry)) != operation["after_sha256"]:
            raise IsoPatchError(f"Output ISO checksum mismatch for {target}")
    return output_path


def _write_table_extent(system: bytearray, row_offset: int, start_sector: int, sectors: int) -> None:
    struct.pack_into("<IIIIII", system, row_offset + 8, start_sector, 0, start_sector + sectors - 1, 0, sectors, 0)


def _append_data(output, start_sector: int, data: bytes) -> int:
    sectors = math.ceil(len(data) / SECTOR_SIZE)
    output.seek(start_sector * SECTOR_SIZE)
    output.write(data)
    output.write(bytes(sectors * SECTOR_SIZE - len(data)))
    return start_sector + sectors


def _read_sector(path: Path, sector: int) -> bytes:
    with path.open("rb") as image:
        image.seek(sector * SECTOR_SIZE)
        data = image.read(SECTOR_SIZE)
    if len(data) != SECTOR_SIZE:
        raise IsoPatchError(f"Cannot read ISO sector {sector}")
    return data


def _root_directory(image_path: Path) -> tuple[int, int]:
    sector = _read_sector(image_path, 16)
    record = sector[156:190]
    if record[0] < 34:
        raise IsoPatchError("Invalid root directory record")
    extent = struct.unpack_from("<I", record, 2)[0]
    size = struct.unpack_from("<I", record, 10)[0]
    return extent, size


def _reserve_raw_directory(
    image_path: Path,
    extent: int,
    size: int,
    record: bytes,
    sector_patches: dict[int, bytearray],
) -> None:
    _reserve_directory_record(image_path, extent, size, record, sector_patches, "")
