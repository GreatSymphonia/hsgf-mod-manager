"""Format version 2: byte ranges, conflicts, forward-only data, discs, and version 1 side by side."""

from __future__ import annotations

import base64
import dataclasses
import hashlib
import io
import json
import random
import subprocess
import zipfile
import zlib
from pathlib import Path

import pytest
from conftest import create_v1_package, directory_record, directory_sector, make_system_iso
from typer.testing import CliRunner

from hsgf_mod_manager import discs
from hsgf_mod_manager.cli import app
from hsgf_mod_manager.iso9660 import SECTOR_SIZE, extract_iso, inspect_iso, read_iso_file
from hsgf_mod_manager.iso_writer import IsoPatchError, apply_packages_to_iso
from hsgf_mod_manager.package import (
    PackageError,
    apply_packages_to_tree,
    create_package,
    validate_package,
)

SYSTEM = "ZZBIN/SYSTEM.BIN"
USA = discs.DISCS[0]
ORIGINAL = random.Random(1).randbytes(4096)


class Workshop:
    """Makes packages from edits of one base tree."""

    def __init__(self, folder: Path, files: dict[str, bytes]):
        self.folder, self.files = folder, files
        self.base = self.tree("base", files)

    def tree(self, name: str, files: dict[str, bytes]) -> Path:
        for path, data in files.items():
            (self.folder / name / path).parent.mkdir(parents=True, exist_ok=True)
            (self.folder / name / path).write_bytes(data)
        return self.folder / name

    def package(self, name: str, edits: dict[str, dict[int, bytes] | bytes], create=create_package) -> Path:
        """An edit is new contents, or new bytes by offset."""
        new = {}
        for path, edit in edits.items():
            data = bytearray(self.files[path])
            for offset, value in edit.items() if isinstance(edit, dict) else ():
                data[offset : offset + len(value)] = value
            new[path] = bytes(data) if isinstance(edit, dict) else edit
        return create(
            base_tree=self.base, modified_tree=self.tree(f"{name}-tree", new), selected_paths=list(edits),
            operation_types={p: "patch_file" if isinstance(e, dict) else "replace_file" for p, e in edits.items()},
            output=self.folder / f"{name}.hsgf", package_id=f"org.test.{name}", name=name, version="1",
        )

    def apply(self, *packages: Path) -> dict[str, bytes]:
        out = self.folder / f"out{len(list(self.folder.glob('out*')))}"
        self.tree(out.name, self.files)
        apply_packages_to_tree(packages, out)
        return {path: (out / path).read_bytes() for path in self.files}


@pytest.fixture
def shop(tmp_path: Path) -> Workshop:
    return Workshop(tmp_path, {"ZZBIN/GAME.BIN": ORIGINAL, "MENU/TEXT.TXT": b"an old secret line\nkept\n"})


def _rewrite(package: Path, change) -> Path:
    """Edit the manifest and members of a package."""
    with zipfile.ZipFile(package) as archive:
        members = {name: archive.read(name) for name in archive.namelist()}
    manifest = json.loads(members["manifest.json"])
    change(manifest, members)
    members["manifest.json"] = json.dumps(manifest).encode()
    with zipfile.ZipFile(package, "w") as archive:
        for name, data in members.items():
            archive.writestr(name, data)
    return package


def test_ranges_hold_only_changed_bytes(shop: Workshop):
    package = shop.package("a", {"ZZBIN/GAME.BIN": {100: bytes(b ^ 1 for b in ORIGINAL[100:104]),
                                                    105: bytes([ORIGINAL[105] ^ 1])}})
    info = validate_package(package)
    assert info.version == 2
    operation = info.operations[0]
    assert [(r["offset"], r["length"]) for r in operation["ranges"]] == [(100, 4), (105, 1)]
    # The guard is the hash of the whole 64-byte block, not of the few bytes.
    assert operation["ranges"][1]["guard_sha256"] == hashlib.sha256(ORIGINAL[64:128]).hexdigest()


def test_two_packages_edit_one_file_in_any_order(shop: Workshop):
    # Neighbouring bytes, so both guards cover the other package's edit.
    a = shop.package("a", {"ZZBIN/GAME.BIN": {100: b"\x00\x01"}})
    b = shop.package("b", {"ZZBIN/GAME.BIN": {102: b"\x02\x03"}})
    expected = ORIGINAL[:100] + b"\x00\x01\x02\x03" + ORIGINAL[104:]
    assert shop.apply(a, b)["ZZBIN/GAME.BIN"] == shop.apply(b, a)["ZZBIN/GAME.BIN"] == expected


def test_overlapping_ranges_are_a_conflict_that_names_both(shop: Workshop):
    a = shop.package("a", {"ZZBIN/GAME.BIN": {100: b"\x00\x01\x02"}})
    same = shop.package("same", {"ZZBIN/GAME.BIN": {100: b"\x00\x01\x02"}})
    other = shop.package("other", {"ZZBIN/GAME.BIN": {100: b"\x00\x01\x09"}})
    partial = shop.package("partial", {"ZZBIN/GAME.BIN": {100: b"\x00\x01"}})
    assert shop.apply(a, same) == shop.apply(a)
    for conflicting, place in ((other, "0x64-0x66"), (partial, "0x64-0x65")):
        with pytest.raises(PackageError) as error:
            shop.apply(a, conflicting)
        for part in ("ZZBIN/GAME.BIN", '"a" (org.test.a)', f"org.test.{conflicting.stem}", "0x64-0x66", place):
            assert part in str(error.value)


def test_replacement_conflicts_with_any_other_change(shop: Workshop):
    a = shop.package("a", {"ZZBIN/GAME.BIN": ORIGINAL + b"longer"})
    b = shop.package("b", {"ZZBIN/GAME.BIN": {100: b"\x00"}})
    assert shop.apply(a)["ZZBIN/GAME.BIN"] == ORIGINAL + b"longer"
    for pair in ((a, b), (b, a), (a, a)):
        with pytest.raises(PackageError, match='Conflict in ZZBIN/GAME.BIN: .*"a".*replaces the whole file'):
            shop.apply(*pair)


def test_wrong_original_bytes_are_refused_and_nothing_is_written(shop: Workshop):
    text = shop.package("text", {"MENU/TEXT.TXT": b"new\n"})
    package = shop.package("a", {"ZZBIN/GAME.BIN": {100: b"\x00"}})
    # Any byte of the guarded block counts, also one the package does not change.
    shop.files = {**shop.files, "ZZBIN/GAME.BIN": ORIGINAL[:127] + b"\x00" + ORIGINAL[128:]}
    with pytest.raises(PackageError, match='"a".*Unexpected original bytes in ZZBIN/GAME.BIN at 0x64-0x64'):
        shop.apply(text, package)
    assert (shop.folder / "out0/MENU/TEXT.TXT").read_bytes() == shop.files["MENU/TEXT.TXT"]


def test_packages_hold_no_original_data(shop: Workshop):
    edited = bytes(b ^ 0xFF for b in ORIGINAL[:200]) + ORIGINAL[200:] + b"more"
    package = shop.package("a", {"ZZBIN/GAME.BIN": edited, "MENU/TEXT.TXT": b"something new\n"})
    folder = shop.folder / "reverse"
    folder.mkdir()
    with zipfile.ZipFile(package) as archive:
        everything = b"".join(archive.read(name) for name in archive.namelist())
        patches = [name for name in archive.namelist() if name.endswith(".patch")]
        archive.extractall(folder)
    assert len(patches) == 2
    assert b"secret" not in everything and b"kept" not in everything
    assert everything.count(b"\nliteral ") + everything.count(b"\ndelta ") == 2

    (folder / "ZZBIN").mkdir()
    (folder / "ZZBIN/GAME.BIN").write_bytes(edited)
    (folder / "MENU").mkdir()
    (folder / "MENU/TEXT.TXT").write_bytes(b"something new\n")
    subprocess.run(["git", "init", "-q"], cwd=folder, check=True)
    for patch in patches:
        result = subprocess.run(["git", "apply", "-R", "--binary", patch], cwd=folder,
                                capture_output=True, text=True, check=False)
        assert result.returncode and "reverse" in result.stderr
    assert (folder / "ZZBIN/GAME.BIN").read_bytes() == edited


def test_a_replacement_leaves_out_what_did_not_change(shop: Workshop):
    # The new part compresses well, so by default Git would store the whole new file.
    package = shop.package("a", {"ZZBIN/GAME.BIN": ORIGINAL[:256] + ORIGINAL[::-1].hex().encode()})
    patch = validate_package(package).patch_bytes["patches/0001.patch"]
    assert b"\ndelta " in patch
    hunk = patch.split(b"\n", 4)[4].strip().split(b"\n")
    data = zlib.decompress(b"".join(
        base64.b85decode(line[1:])[: line[0] - (64 if line[:1].isupper() else 70)] for line in hunk
    ))
    assert ORIGINAL[64:128] not in data
    shop.apply(package)


def test_a_patch_with_the_original_data_is_refused(shop: Workshop):
    v1 = shop.package("old", {"MENU/TEXT.TXT": ORIGINAL}, create=create_v1_package)
    with zipfile.ZipFile(v1) as archive:
        both_ways = archive.read("patches/0001-selected-files.patch")

    def change(manifest, members):
        members["patches/0001.patch"] = both_ways
        manifest["operations"][0]["patch_sha256"] = hashlib.sha256(both_ways).hexdigest()

    package = _rewrite(shop.package("a", {"MENU/TEXT.TXT": ORIGINAL}), change)
    with pytest.raises(PackageError, match="forward-only"):
        validate_package(package)


def test_add_file_is_refused(shop: Workshop):
    modified = shop.tree("added", {"EXTRA/NEW.DAT": b"new"})
    with pytest.raises(PackageError, match="add_file is not supported.*every row of it is in use"):
        create_package(base_tree=shop.base, modified_tree=modified, selected_paths=["EXTRA/NEW.DAT"],
                       operation_types={"EXTRA/NEW.DAT": "add_file"}, output=shop.folder / "x.hsgf",
                       package_id="x", name="x", version="1")
    package = shop.package("a", {"ZZBIN/GAME.BIN": {100: b"\x00"}})
    _rewrite(package, lambda manifest, members: manifest["operations"][0].update(type="add_file"))
    with pytest.raises(PackageError, match="add_file is not supported"):
        validate_package(package)


@pytest.mark.parametrize("change, message", [
    (lambda r: r.update(offset=-1), "offset must be"),
    (lambda r: r.update(offset=4096), "outside the file"),
    (lambda r: r.update(length=2), "does not match its length"),
    (lambda r: r.update(length=0, data=""), "not empty"),
    (lambda r: r.pop("guard_sha256"), "guard_sha256"),
])
def test_bad_ranges_are_refused(shop: Workshop, change, message: str):
    package = shop.package("a", {"ZZBIN/GAME.BIN": {100: b"\x00"}})
    _rewrite(package, lambda manifest, members: change(manifest["operations"][0]["ranges"][0]))
    with pytest.raises(PackageError, match=message):
        validate_package(package)


# Version 1 packages

def test_v1_and_v2_packages_mix(shop: Workshop):
    v1 = shop.package("v1", {"ZZBIN/GAME.BIN": {100: b"\x00\x01"}}, create=create_v1_package)
    v2 = shop.package("v2", {"ZZBIN/GAME.BIN": {102: b"\x02"}, "MENU/TEXT.TXT": b"new\n"})
    expected = {"ZZBIN/GAME.BIN": ORIGINAL[:100] + b"\x00\x01\x02" + ORIGINAL[103:], "MENU/TEXT.TXT": b"new\n"}
    assert shop.apply(v1, v2) == shop.apply(v2, v1) == expected

    for edit in ({"ZZBIN/GAME.BIN": {101: b"\x09\x09"}}, {"ZZBIN/GAME.BIN": ORIGINAL[:-1]}):
        with pytest.raises(PackageError, match='Conflict in ZZBIN/GAME.BIN: "v1".*"clash"'):
            shop.apply(v1, shop.package("clash", edit))


def test_two_v1_packages_on_one_file_are_a_named_conflict(shop: Workshop):
    a = shop.package("a", {"ZZBIN/GAME.BIN": {100: b"\x00"}}, create=create_v1_package)
    b = shop.package("b", {"ZZBIN/GAME.BIN": {200: b"\x00"}}, create=create_v1_package)
    with pytest.raises(PackageError, match='Conflict in ZZBIN/GAME.BIN: "a".*"b".*version 1'):
        shop.apply(a, b)


# Inside a Git checkout, git apply skips the files of a subfolder and still exits 0.

@pytest.mark.parametrize("create", [create_v1_package, create_package])
def test_apply_works_inside_a_git_checkout(shop: Workshop, create, monkeypatch):
    package = shop.package("a", {"MENU/TEXT.TXT": b"new\n"}, create=create)
    subprocess.run(["git", "init", "-q"], cwd=shop.folder, check=True)
    temp = shop.folder / "temp"
    temp.mkdir()
    monkeypatch.setattr("tempfile.tempdir", str(temp))
    assert shop.apply(package)["MENU/TEXT.TXT"] == b"new\n"


# Discs

def test_shipped_disc_descriptions():
    usa, mng4 = discs.load_discs()
    assert (usa.id, usa.serial, usa.system_base, usa.table_address, usa.table_rows) == (
        "hsgf-usa", "SCUS_974.01", 0x22CC80, 0x2F9900, 6174)
    assert (mng4.id, mng4.serial, mng4.system_base, mng4.table_address, mng4.table_rows) == (
        "mng4-v200", "SCPS_150.59", 0x18B500, 0x242EF0, 6344)


def test_the_boot_file_hash_decides_not_the_serial(tmp_path: Path):
    iso = tmp_path / "disc.iso"
    make_system_iso(iso)
    package = _system_package(tmp_path, iso, "a", {0x100: b"\x01"})
    other = tmp_path / "other.iso"
    other.write_bytes(iso.read_bytes().replace(b"BOOT", b"BETA"))  # same serial, another build
    with pytest.raises(IsoPatchError, match="Unsupported disc: SCUS_974.01"):
        apply_packages_to_iso([package], other, tmp_path / "out.iso")
    assert not (tmp_path / "out.iso").exists()
    result = CliRunner().invoke(app, ["iso", "inspect", str(other)])
    assert result.exit_code == 1 and "Unsupported disc" in result.output
    assert "[hsgf-usa]" in CliRunner().invoke(app, ["iso", "inspect", str(iso)]).output


def test_a_package_for_another_disc_is_refused(shop: Workshop, monkeypatch):
    usa, mng4 = discs.DISCS
    package = shop.package("a", {"ZZBIN/GAME.BIN": {100: b"\x00"}})
    # Same serial, other hash: only the hash tells these two apart.
    twin = dataclasses.replace(usa, id="twin", name="Twin", boot_sha256=hashlib.sha256(b"TWIN").hexdigest())
    monkeypatch.setattr(discs, "DISCS", (usa, mng4, twin))
    shop.files = {**shop.files, "SCUS_974.01": b"TWIN"}
    with pytest.raises(PackageError, match=r'"a".*is for Hot Shots Golf Fore! \(USA\), not for Twin'):
        shop.apply(package)


# The ISO and its file table

def _system_package(folder: Path, iso: Path, name: str, edits: dict[int, bytes], create=create_package) -> Path:
    base = folder / f"{name}-disc"
    extract_iso(iso, base)
    shop = Workshop(folder / name, {SYSTEM: (base / SYSTEM).read_bytes()})
    return shop.package(name, {SYSTEM: edits}, create)


@pytest.mark.parametrize("offset", [USA.table_start, USA.table_end - 1])
def test_an_edit_in_the_file_table_is_refused(tmp_path: Path, offset: int):
    iso = tmp_path / "disc.iso"
    make_system_iso(iso)
    with pytest.raises(PackageError, match="file table"):
        _system_package(tmp_path, iso, "a", {offset: b"\x01"})
    package = _system_package(tmp_path, iso, "b", {0x100: b"\x01"})
    _rewrite(package, lambda manifest, members: manifest["operations"][0]["ranges"][0].update(offset=offset))
    with pytest.raises(PackageError, match="file table"):
        validate_package(package)
    v1 = _system_package(tmp_path, iso, "old", {offset: b"\x01"}, create_v1_package)
    with pytest.raises(IsoPatchError, match='"old".*file table'):
        apply_packages_to_iso([v1], iso, tmp_path / "out.iso")


def test_edits_next_to_the_file_table_are_allowed(tmp_path: Path):
    iso = tmp_path / "disc.iso"
    make_system_iso(iso)
    _system_package(tmp_path, iso, "a", {USA.table_start - 1: b"\x01", USA.table_end: b"\x01"})


def _iso_with_assets(path: Path) -> dict[str, bytes]:
    """The synthetic disc plus two files with rows in the file table."""
    make_system_iso(path)
    image = io.BytesIO(path.read_bytes())
    old_sectors = len(image.getvalue()) // SECTOR_SIZE
    assets = {"ZZBIN/ONE.XB": b"one", "ZZBIN/TWO.XB": b"two"}
    records = [
        directory_record(b"\x00", 22, SECTOR_SIZE, flags=2),
        directory_record(b"\x01", 20, SECTOR_SIZE, flags=2),
        directory_record(b"SYSTEM.BIN;1", 23, 1_308_416),
    ]
    system = 23 * SECTOR_SIZE
    for row, (name, data) in enumerate(assets.items()):
        sector = old_sectors + row
        records.append(directory_record(name.split("/")[1].encode() + b";1", sector, len(data)))
        text = 0x100000 + 64 * row
        image.seek(system + text)
        image.write(b"\\" + name.replace("/", "\\").encode() + b";1\x00")
        image.seek(system + USA.table_start + 32 * row)
        for value in (USA.system_base + text, 0, sector, 0, sector, 0, 1, 0):
            image.write(value.to_bytes(4, "little"))
        image.seek(sector * SECTOR_SIZE)
        image.write(data.ljust(SECTOR_SIZE, b"\x00"))
    image.seek(22 * SECTOR_SIZE)
    image.write(directory_sector(records))
    path.write_bytes(image.getvalue())
    return assets


@pytest.mark.parametrize("create", [create_v1_package, create_package])
def test_resized_assets_together_with_a_system_edit(tmp_path: Path, create):
    iso = tmp_path / "disc.iso"
    files = _iso_with_assets(iso)
    tree = tmp_path / "tree"
    extract_iso(iso, tree)
    shop = Workshop(tmp_path / "shop", {**files, SYSTEM: (tree / SYSTEM).read_bytes()})
    new = {"ZZBIN/ONE.XB": b"1" * 5000, "ZZBIN/TWO.XB": b"2" * 3000}
    mod = shop.package("mod", {**new, SYSTEM: {0x100: b"\x01"}}, create)
    other = shop.package("other", {SYSTEM: {0x101: b"\x02"}})
    source = iso.read_bytes()
    apply_packages_to_iso([mod, other], iso, tmp_path / "out.iso")
    apply_packages_to_iso([other, mod], iso, tmp_path / "swapped.iso")
    assert (tmp_path / "out.iso").read_bytes() == (tmp_path / "swapped.iso").read_bytes()
    assert iso.read_bytes() == source

    out = tmp_path / "out.iso"
    identity = inspect_iso(out)
    system = read_iso_file(out, identity.find(SYSTEM))
    assert system[0x100:0x102] == b"\x01\x02"
    for row, (path, data) in enumerate(new.items()):
        entry = identity.find(path)
        assert read_iso_file(out, entry) == data
        at = USA.table_start + 32 * row
        first_sector, last, count = (int.from_bytes(system[at + o : at + o + 4], "little") for o in (8, 16, 24))
        assert (first_sector, last, count) == (entry.extent, entry.extent + count - 1, -(-len(data) // SECTOR_SIZE))
    assert identity.sector_count * SECTOR_SIZE == out.stat().st_size

    # A disc that already has the mod is still known, and takes packages that fit it.
    more = _system_package(tmp_path, out, "more", {0x4000: b"\x07"})
    apply_packages_to_iso([more], out, tmp_path / "twice.iso")


def test_cli_creates_and_applies_two_packages(shop: Workshop):
    packages = []
    for name, offset in (("one", 100), ("two", 300)):
        tree = shop.tree(name, {"ZZBIN/GAME.BIN": ORIGINAL[:offset] + b"\x00" + ORIGINAL[offset + 1 :]})
        packages.append(shop.folder / f"{name}.hsgf")
        result = CliRunner().invoke(app, [
            "package", "create", "--output", str(packages[-1]), "--base-tree", str(shop.base),
            "--modified-tree", str(tree), "--id", name, "--name", name, "--version", "1",
            "--file", "ZZBIN/GAME.BIN",
        ])
        assert result.exit_code == 0, result.output
    result = CliRunner().invoke(app, [
        "patch", "apply-tree", "--package", str(packages[0]), "--package", str(packages[1]),
        "--base-tree", str(shop.base), "--output-tree", str(shop.folder / "applied"),
    ])
    assert result.exit_code == 0, result.output
    data = (shop.folder / "applied/ZZBIN/GAME.BIN").read_bytes()
    assert (data[100], data[300]) == (0, 0)
