"""Descriptions of the supported discs, and how to tell which one is in hand."""

from __future__ import annotations

import hashlib
import json
from collections.abc import Callable
from dataclasses import dataclass
from pathlib import Path

from .iso9660 import IsoIdentity, inspect_iso, read_iso_file

SYSTEM_PATH = "ZZBIN/SYSTEM.BIN"
TABLE_ROW_SIZE = 32


class DiscError(ValueError):
    """The disc is not one this tool has a description of."""


@dataclass(frozen=True)
class Disc:
    id: str
    name: str
    serial: str  # also the name of the boot file
    boot_sha256: str
    system_base: int  # where SYSTEM.BIN is loaded
    table_address: int
    table_rows: int

    @property
    def table_start(self) -> int:
        """Offset of the file table in SYSTEM.BIN."""
        return self.table_address - self.system_base

    @property
    def table_end(self) -> int:
        return self.table_start + self.table_rows * TABLE_ROW_SIZE


def load_discs() -> tuple[Disc, ...]:
    entries = json.loads(Path(__file__).with_name("discs.json").read_text(encoding="utf-8"))
    for entry in entries:
        for field in ("system_base", "table_address"):
            entry[field] = int(entry[field], 16)
    return tuple(Disc(**entry) for entry in entries)


DISCS = load_discs()


def disc_by_id(disc_id: str) -> Disc:
    for disc in DISCS:
        if disc.id == disc_id:
            return disc
    raise DiscError(f"Unknown disc {disc_id!r}; known: {', '.join(disc.id for disc in DISCS)}")


def disc_by_hash(serial: str, boot_sha256: str) -> Disc:
    """The serial alone is not enough: other builds of the game share it."""
    for disc in DISCS:
        if (disc.serial, disc.boot_sha256) == (serial, boot_sha256):
            return disc
    raise DiscError(
        f"Unsupported disc: {serial} with boot file SHA-256 {boot_sha256}. "
        "Other versions of the game can have the same serial."
    )


def _identify(read: Callable[[str], bytes | None]) -> Disc | None:
    for serial in dict.fromkeys(disc.serial for disc in DISCS):
        boot = read(serial)
        if boot is not None:
            return disc_by_hash(serial, hashlib.sha256(boot).hexdigest())
    return None


def identify_tree(tree: Path) -> Disc | None:
    """The disc a folder was extracted from; None if the folder has no boot file."""

    def read(serial: str) -> bytes | None:
        path = tree / serial
        return path.read_bytes() if path.is_file() else None

    return _identify(read)


def identify_iso(image: str | Path, identity: IsoIdentity | None = None) -> Disc:
    identity = identity or inspect_iso(image)

    def read(serial: str) -> bytes | None:
        entry = identity.find(serial)
        return read_iso_file(image, entry) if entry else None

    disc = _identify(read)
    if disc is None:
        raise DiscError("Unsupported disc: the image has no boot file of a known version")
    return disc
