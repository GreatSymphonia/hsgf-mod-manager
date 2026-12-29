from __future__ import annotations

import json
import zipfile
from pathlib import Path

import pytest
from conftest import create_v1_package

from hsgf_mod_manager.package import (
    PackageError,
    apply_package_to_tree,
    create_package,
    validate_package,
)


def _trees(tmp_path: Path, old: bytes, new: bytes, target: str = "ZZBIN/SYSTEM.BIN"):
    base = tmp_path / "base"
    modified = tmp_path / "modified"
    (base / Path(target).parent).mkdir(parents=True)
    (modified / Path(target).parent).mkdir(parents=True)
    (base / target).write_bytes(old)
    (modified / target).write_bytes(new)
    return base, modified


def test_v1_validate_and_apply_fixed_size_binary_patch(tmp_path: Path):
    base, modified = _trees(tmp_path, b"prefix\x00\xaeG\x81?suffix", b"prefix\x00\xcd\xcc\x8c?suffix")
    output = tmp_path / "stat-test.hsgf"
    create_v1_package(
        base_tree=base,
        modified_tree=modified,
        selected_paths=["ZZBIN/SYSTEM.BIN"],
        operation_types={"ZZBIN/SYSTEM.BIN": "patch_file"},
        output=output,
        package_id="org.example.power-test",
        name="Power test",
        version="0.1.0",
    )

    info = validate_package(output)
    operation = info.manifest["operations"][0]
    assert operation["type"] == "patch_file"
    assert operation["diff_kind"] == "binary"
    assert operation["same_size"] is True

    destination = tmp_path / "applied"
    destination.mkdir()
    (destination / "ZZBIN").mkdir()
    (destination / "ZZBIN/SYSTEM.BIN").write_bytes((base / "ZZBIN/SYSTEM.BIN").read_bytes())
    assert apply_package_to_tree(output, destination) == ["ZZBIN/SYSTEM.BIN"]
    assert (destination / "ZZBIN/SYSTEM.BIN").read_bytes() == (modified / "ZZBIN/SYSTEM.BIN").read_bytes()
    assert (base / "ZZBIN/SYSTEM.BIN").read_bytes() != (destination / "ZZBIN/SYSTEM.BIN").read_bytes()


def test_v1_text_hunks_may_change_file_size(tmp_path: Path):
    base, modified = _trees(tmp_path, b"old label\n", b"a longer replacement label\n", "MENU/LABEL.TXT")
    output = tmp_path / "text-test.hsgf"
    create_v1_package(
        base_tree=base,
        modified_tree=modified,
        selected_paths=["MENU/LABEL.TXT"],
        operation_types={"MENU/LABEL.TXT": "patch_file"},
        output=output,
        package_id="org.example.text-test",
        name="Text test",
        version="0.1.0",
    )
    info = validate_package(output)
    assert info.manifest["operations"][0]["diff_kind"] == "text"
    assert info.manifest["operations"][0]["same_size"] is False
    destination = tmp_path / "applied-text"
    destination.mkdir()
    (destination / "MENU").mkdir()
    (destination / "MENU/LABEL.TXT").write_bytes((base / "MENU/LABEL.TXT").read_bytes())
    apply_package_to_tree(output, destination)
    assert (destination / "MENU/LABEL.TXT").read_bytes() == b"a longer replacement label\n"


def test_v1_add_file_is_encoded_as_a_git_new_file(tmp_path: Path):
    base = tmp_path / "base-add"
    modified = tmp_path / "modified-add"
    base.mkdir()
    (modified / "EXTRA").mkdir(parents=True)
    (modified / "EXTRA/NEW.DAT").write_bytes(b"new file data\x00")
    output = tmp_path / "add-test.hsgf"
    create_v1_package(
        base_tree=base,
        modified_tree=modified,
        selected_paths=["EXTRA/NEW.DAT"],
        operation_types={"EXTRA/NEW.DAT": "add_file"},
        output=output,
        package_id="org.example.add-test",
        name="Add test",
        version="0.1.0",
    )
    destination = tmp_path / "applied-add"
    destination.mkdir()
    apply_package_to_tree(output, destination)
    assert (destination / "EXTRA/NEW.DAT").read_bytes() == b"new file data\x00"


def test_reject_case_colliding_zip_paths(tmp_path: Path):
    archive_path = tmp_path / "unsafe.hsgf"
    manifest = {
        "format": "hsgf-patch-package",
        "format_version": 1,
        "id": "org.example.bad",
        "name": "bad",
        "version": "0.0.1",
        "game": {"serial": "SCUS_974.01"},
        "patches": [{"path": "patches/change.patch", "sha256": "0" * 64}],
        "operations": [],
    }
    with zipfile.ZipFile(archive_path, "w") as archive:
        archive.writestr("manifest.json", json.dumps(manifest))
        archive.writestr("README.md", "bad")
        archive.writestr("patches/change.patch", "")
        archive.writestr("Readme.md", "case collision")
    with pytest.raises(PackageError, match="case-colliding"):
        validate_package(archive_path)


@pytest.mark.parametrize("create", [create_v1_package, create_package])
def test_reject_stale_base_before_applying(tmp_path: Path, create):
    base, modified = _trees(tmp_path, b"before", b"after!", "ZZBIN/GAME.BIN")
    package = tmp_path / "stale.hsgf"
    create(
        base_tree=base,
        modified_tree=modified,
        selected_paths=["ZZBIN/GAME.BIN"],
        operation_types={"ZZBIN/GAME.BIN": "replace_file"},
        output=package,
        package_id="org.example.stale",
        name="Stale guard",
        version="0.1.0",
    )
    destination = tmp_path / "stale-tree"
    destination.mkdir()
    (destination / "ZZBIN").mkdir()
    (destination / "ZZBIN/GAME.BIN").write_bytes(b"not the expected base")
    with pytest.raises(PackageError, match="Base size mismatch|Base SHA-256 mismatch"):
        apply_package_to_tree(package, destination)
