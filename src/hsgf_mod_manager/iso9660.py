"""Read-only ISO9660 inspection and extraction helpers."""

from __future__ import annotations

import struct
from collections.abc import Collection
from dataclasses import dataclass
from pathlib import Path, PurePosixPath
from typing import BinaryIO

SECTOR_SIZE = 2048
MAX_DIRECTORY_BYTES = 64 * 1024 * 1024
MAX_FILE_BYTES = 4 * 1024 * 1024 * 1024


class IsoError(ValueError):
    """The image is not a supported ISO9660 image."""


@dataclass(frozen=True)
class IsoEntry:
    path: str
    extent: int
    size: int
    is_directory: bool
    record_sector: int
    record_offset: int
    raw_name: str


@dataclass(frozen=True)
class IsoIdentity:
    volume_id: str
    sector_count: int
    files: tuple[IsoEntry, ...]
    directories: tuple[IsoEntry, ...]

    def find(self, path: str) -> IsoEntry | None:
        wanted = normalize_disc_path(path)
        return next((entry for entry in self.files if entry.path == wanted), None)


def normalize_disc_path(path: str) -> str:
    """Normalize a game-disc path to uppercase slash-separated form."""
    value = path.replace("\\", "/").strip("/")
    parts = []
    for part in value.split("/"):
        if not part or part == ".":
            continue
        if part == "..":
            raise IsoError("Disc paths may not contain '..'")
        parts.append(part.split(";", 1)[0].upper())
    return "/".join(parts)


def _both_endian_u32(data: bytes, offset: int, field: str) -> int:
    little = struct.unpack_from("<I", data, offset)[0]
    big = struct.unpack_from(">I", data, offset + 4)[0]
    if little != big:
        raise IsoError(f"Invalid both-endian ISO field: {field}")
    return little


def _record_extent_size(record: bytes) -> tuple[int, int]:
    if len(record) < 18:
        raise IsoError("Truncated ISO directory record")
    extent = _both_endian_u32(record, 2, "extent")
    size = _both_endian_u32(record, 10, "data length")
    return extent, size


def _read_at(file: BinaryIO, offset: int, size: int) -> bytes:
    file.seek(offset)
    data = file.read(size)
    if len(data) != size:
        raise IsoError("Unexpected end of ISO image")
    return data


def inspect_iso(path: str | Path) -> IsoIdentity:
    """Read a primary volume descriptor and enumerate regular files."""
    image_path = Path(path)
    image_size = image_path.stat().st_size
    if image_size < 18 * SECTOR_SIZE or image_size % SECTOR_SIZE:
        raise IsoError("Image size must be a whole number of 2048-byte sectors")

    files: list[IsoEntry] = []
    directories: list[IsoEntry] = []
    seen_dirs: set[tuple[int, int]] = set()
    with image_path.open("rb") as image:
        pvd = _read_at(image, 16 * SECTOR_SIZE, SECTOR_SIZE)
        if pvd[0] != 1 or pvd[1:6] != b"CD001" or pvd[6] != 1:
            raise IsoError("Primary ISO9660 volume descriptor not found at sector 16")
        volume_id = pvd[40:72].decode("ascii", errors="replace").strip()
        sector_count = _both_endian_u32(pvd, 80, "volume space size")
        root_length = pvd[156]
        if root_length < 34:
            raise IsoError("Invalid ISO root directory record")
        root = pvd[156 : 156 + root_length]
        root_extent, root_size = _record_extent_size(root)
        pending: list[tuple[str, int, int]] = [("", root_extent, root_size)]
        while pending:
            parent, extent, size = pending.pop()
            marker = (extent, size)
            if marker in seen_dirs:
                continue
            seen_dirs.add(marker)
            if size > MAX_DIRECTORY_BYTES:
                raise IsoError(f"Directory exceeds safety limit: {parent or '/'}")
            contents = _read_at(image, extent * SECTOR_SIZE, size)
            offset = 0
            while offset < size:
                if contents[offset] == 0:
                    offset = ((offset // SECTOR_SIZE) + 1) * SECTOR_SIZE
                    continue
                length = contents[offset]
                if length < 34 or offset + length > len(contents):
                    raise IsoError(f"Invalid directory entry in {parent or '/'}")
                record = contents[offset : offset + length]
                name_length = record[32]
                if 33 + name_length > length:
                    raise IsoError("Invalid ISO file identifier length")
                name_raw = record[33 : 33 + name_length]
                if name_raw not in (b"\x00", b"\x01"):
                    try:
                        name = name_raw.decode("ascii").split(";", 1)[0]
                    except UnicodeDecodeError as exc:
                        raise IsoError("Non-ASCII ISO path requires explicit support") from exc
                    normalized_name = name.upper()
                    relative = f"{parent}/{normalized_name}".strip("/")
                    item_extent, item_size = _record_extent_size(record)
                    is_directory = bool(record[25] & 0x02)
                    entry = IsoEntry(
                        path=relative,
                        extent=item_extent,
                        size=item_size,
                        is_directory=is_directory,
                        record_sector=extent + offset // SECTOR_SIZE,
                        record_offset=offset % SECTOR_SIZE,
                        raw_name=name,
                    )
                    if is_directory:
                        directories.append(entry)
                        pending.append((relative, item_extent, item_size))
                    else:
                        if item_size > MAX_FILE_BYTES:
                            raise IsoError(f"File exceeds safety limit: {relative}")
                        files.append(entry)
                offset += length
    return IsoIdentity(
        volume_id=volume_id,
        sector_count=sector_count,
        files=tuple(files),
        directories=tuple(directories),
    )


def read_iso_file(image_path: str | Path, entry: IsoEntry) -> bytes:
    with Path(image_path).open("rb") as image:
        return _read_at(image, entry.extent * SECTOR_SIZE, entry.size)


def extract_iso(
    image_path: str | Path, output_dir: str | Path, paths: Collection[str] | None = None
) -> IsoIdentity:
    """Extract regular files, or only those in ``paths``; never writes into the image."""
    identity = inspect_iso(image_path)
    root = Path(output_dir)
    root.mkdir(parents=True, exist_ok=True)
    with Path(image_path).open("rb") as image:
        for entry in identity.files:
            if paths is not None and entry.path not in paths:
                continue
            relative = PurePosixPath(entry.path)
            if relative.is_absolute() or ".." in relative.parts:
                raise IsoError(f"Unsafe path in image: {entry.path}")
            target = root.joinpath(*relative.parts)
            target.parent.mkdir(parents=True, exist_ok=True)
            target.write_bytes(_read_at(image, entry.extent * SECTOR_SIZE, entry.size))
    return identity
