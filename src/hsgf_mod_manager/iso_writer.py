"""Preserving ISO9660 writer for guarded file replacements and additions."""

from __future__ import annotations

import math
import shutil
import struct
import tempfile
from collections.abc import Iterable
from dataclasses import dataclass
from pathlib import Path

from .discs import SYSTEM_PATH, TABLE_ROW_SIZE, Disc, DiscError, identify_iso
from .iso9660 import (
    SECTOR_SIZE,
    IsoEntry,
    extract_iso,
    inspect_iso,
    normalize_disc_path,
    read_iso_file,
)
from .package import PackageError, apply_to_tree, changed_targets, validate_package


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
    return apply_packages_to_iso([package_path], base_iso, output_iso)


def apply_packages_to_iso(
    package_paths: Iterable[str | Path],
    base_iso: str | Path,
    output_iso: str | Path,
    *,
    overwrite: bool = False,
) -> Path:
    """Apply packages to a disposable copy of the files they change and write one new ISO."""
    try:
        infos = [validate_package(path) for path in package_paths]
        disc = identify_iso(base_iso)
        targets = changed_targets(infos)
        if not targets:
            raise IsoPatchError("The packages change nothing on the disc")
        with tempfile.TemporaryDirectory(prefix="hsgf-iso-apply-") as temp:
            tree = Path(temp) / "disc"
            extract_iso(base_iso, tree, {*targets, SYSTEM_PATH})
            apply_to_tree(infos, tree, disc)
            return patch_iso_from_tree(
                base_iso, output_iso, tree, targets, disc, overwrite=overwrite
            )
    except (OSError, DiscError, PackageError) as exc:
        raise IsoPatchError(str(exc)) from exc


def _read_u32(data: bytes | bytearray, offset: int) -> int:
    return struct.unpack_from("<I", data, offset)[0]


def _write_both_u32(data: bytearray, offset: int, value: int) -> None:
    struct.pack_into("<I", data, offset, value)
    struct.pack_into(">I", data, offset + 4, value)


def _write_both_u16(data: bytearray, offset: int, value: int) -> None:
    struct.pack_into("<H", data, offset, value)
    struct.pack_into(">H", data, offset + 2, value)


def _table_rows(
    system: bytes | bytearray, disc: Disc
) -> tuple[dict[str, TableRow], list[int], int]:
    start = disc.table_start
    if disc.table_end > len(system):
        raise IsoPatchError("SYSTEM.BIN file table is outside the file")
    rows: dict[str, TableRow] = {}
    free: list[int] = []
    max_name_end = 0
    for index in range(disc.table_rows):
        row_offset = start + index * TABLE_ROW_SIZE
        pointer = _read_u32(system, row_offset)
        if pointer in (0, 0xFFFFFFFF):
            free.append(index)
            continue
        name_offset = pointer - disc.system_base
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
    targets: Iterable[str],
    disc: Disc,
    *,
    overwrite: bool = False,
) -> Path:
    """Write the changed files of an already-checked tree into a new ISO copy.

    Existing same-size files are updated in place. Resized existing files are
    appended and both the game file table and ISO directory record are updated.
    New files (version 1 packages only) are accepted only when free
    table/name/directory space is proven.
    """
    base_path = Path(base_iso).resolve()
    output_path = Path(output_iso).resolve()
    if base_path == output_path:
        raise IsoPatchError("Output ISO must not be the source ISO")
    if output_path.exists() and not overwrite:
        raise IsoPatchError(f"Output already exists: {output_path}")
    identity = inspect_iso(base_path)
    source_files = {entry.path: entry for entry in identity.files}
    directories = {entry.path: entry for entry in identity.directories}
    tree = Path(patched_tree).resolve()
    if not tree.is_dir():
        raise IsoPatchError(f"Patched tree is missing: {tree}")

    system_entry = identity.find(SYSTEM_PATH)
    if system_entry is None:
        raise IsoPatchError(f"ISO is missing {SYSTEM_PATH}")
    system_source = read_iso_file(base_path, system_entry)
    system = bytearray((tree / SYSTEM_PATH).read_bytes())
    if len(system) != system_entry.size:
        raise IsoPatchError("SYSTEM.BIN must remain the same size")
    table_start, table_end = disc.table_start, disc.table_end
    if system[table_start:table_end] != system_source[table_start:table_end]:
        raise IsoPatchError("The file table in SYSTEM.BIN was changed; only the ISO builder writes it")
    base_rows, free_rows, max_name_end = _table_rows(system_source, disc)

    changed: dict[str, bytes] = {}
    for target in sorted(normalize_disc_path(target) for target in targets):
        result_path = tree.joinpath(*target.split("/"))
        if not result_path.is_file():
            raise IsoPatchError(f"Patched file is missing: {target}")
        changed[target] = result_path.read_bytes()

    try:
        output_path.unlink(missing_ok=True)
        shutil.copyfile(base_path, output_path)
        with output_path.open("r+b") as output:
            original_size = base_path.stat().st_size
            next_sector = original_size // SECTOR_SIZE
            directory_sectors: dict[int, bytearray] = {}
            needs_system_write = SYSTEM_PATH in changed

            for target, data in changed.items():
                if target == SYSTEM_PATH:
                    continue  # written last, with the updated table
                entry = source_files.get(target)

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
                    row_offset = table_start + row_index * TABLE_ROW_SIZE
                    struct.pack_into("<I", system, row_offset, disc.system_base + name_offset)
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
                if table_row is None:
                    raise IsoPatchError(f"No matching game file-table entry for resized file: {target}")
                file_start = next_sector
                next_sector = _append_data(output, next_sector, data)
                _write_table_extent(system, table_row.offset, file_start, next_sector - file_start)
                # Files of one directory share sectors: keep the changes made so far.
                directory_sector = directory_sectors.setdefault(
                    entry.record_sector, bytearray(_read_sector(base_path, entry.record_sector))
                )
                if directory_sector[entry.record_offset] < 34:
                    raise IsoPatchError(f"Invalid directory record for {target}")
                _write_both_u32(directory_sector, entry.record_offset + 2, file_start)
                _write_both_u32(directory_sector, entry.record_offset + 10, len(data))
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

        if needs_system_write:
            changed[SYSTEM_PATH] = bytes(system)
        verified = inspect_iso(output_path)
        for target, data in changed.items():
            entry = verified.find(target)
            if entry is None or read_iso_file(output_path, entry) != data:
                raise IsoPatchError(f"Output ISO does not hold the expected data for {target}")
    except Exception:
        output_path.unlink(missing_ok=True)
        raise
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
