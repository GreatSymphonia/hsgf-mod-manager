"""Windows behaviour. Everything runs on any host, except where Windows itself is the subject."""

from __future__ import annotations

import os
import stat
import subprocess
import sys
from pathlib import Path

import pytest
from conftest import create_v1_package, make_test_iso

from hsgf_mod_manager import build as buildmod
from hsgf_mod_manager.build import BuildConfig, BuildError, cmake_args, run_build
from hsgf_mod_manager.package import apply_package_to_tree, create_package


def _config(tmp_path: Path, **overrides) -> BuildConfig:
    iso = tmp_path / "disc.iso"
    if not iso.exists():
        make_test_iso(iso)
    values = {"iso": iso, "decomp": tmp_path / "decomp", "workdir": tmp_path / "build", "windows": True}
    return BuildConfig(**{**values, **overrides})


def test_programs_have_the_exe_suffix(tmp_path: Path):
    cfg = _config(tmp_path)
    assert cfg.game.name == "game.exe"
    assert cfg.recompiler.name == "ps2_recomp.exe"
    assert _config(tmp_path, windows=False).game.name == "game"


def test_cmake_uses_mingw_only_on_windows(tmp_path: Path):
    assert "-DCMAKE_CXX_COMPILER=g++" in cmake_args(_config(tmp_path))
    assert not any("COMPILER" in arg for arg in cmake_args(_config(tmp_path, windows=False)))


def test_child_environment_turns_off_line_ending_conversion(tmp_path: Path, monkeypatch):
    monkeypatch.setenv("GIT_CONFIG_COUNT", "1")
    monkeypatch.setenv("GIT_CONFIG_KEY_0", "user.name")
    env = buildmod._child_env(_config(tmp_path))
    assert env["GIT_CONFIG_COUNT"] == "3"
    assert env["GIT_CONFIG_KEY_0"] == "user.name"
    assert (env["GIT_CONFIG_KEY_1"], env["GIT_CONFIG_VALUE_1"]) == ("core.autocrlf", "false")
    assert buildmod._child_env(_config(tmp_path, windows=False)) is None


def test_generated_files_accept_drive_paths(tmp_path: Path):
    config = tmp_path / "config.toml"
    config.write_text('input = "C:\\Users\\me\\game/hsgf.elf"\n')
    buildmod._forward_slashes(config)
    assert config.read_text() == 'input = "C:/Users/me/game/hsgf.elf"\n'

    ninja = tmp_path / "build.ninja"
    ninja.write_text(
        "cxx = C:\\mingw\\g++.exe\n"
        "build a.o: cc C:\\b\\a.cpp | D:/b/x.h pre.hpp.gch\n"
        "build game.exe: link a.o\n"
    )
    buildmod._escape_drive_colons(ninja)
    once = ninja.read_text()
    assert once == (
        "cxx = C:\\mingw\\g++.exe\n"
        "build a.o: cc C$:\\b\\a.cpp | D$:/b/x.h pre.hpp.gch\n"
        "build game.exe: link a.o\n"
    )
    buildmod._escape_drive_colons(ninja)
    assert ninja.read_text() == once


def test_recipe_script_sees_forward_slashes(tmp_path: Path):
    script = tmp_path / "script.py"
    script.write_text(
        "import os, re, sys\n"
        "folder = os.path.abspath(sys.argv[1])\n"
        "print(re.sub('^', folder, ''))\n"
    )
    args = [sys.executable, "-c", buildmod._FORWARD_SLASH_RUNNER, str(script), str(tmp_path)]
    result = subprocess.run(args, capture_output=True, text=True, check=True)
    assert result.stdout.strip() == tmp_path.as_posix()


def test_finalize_writes_a_batch_file(tmp_path: Path):
    cfg = _config(tmp_path, workdir=tmp_path / "100%")
    buildmod.run_finalize(cfg, buildmod._Context(log=lambda line: None))
    raw = (cfg.workdir / "play.bat").read_bytes()
    assert raw.count(b"\n") == raw.count(b"\r\n") > 0
    text = raw.decode("utf-8")
    assert "100%%" in text
    assert "game.exe" in text
    assert not (cfg.workdir / "run.env").exists()


def test_build_rejects_paths_with_spaces(tmp_path: Path, monkeypatch):
    monkeypatch.setattr(buildmod, "missing_tools", list)
    with pytest.raises(BuildError, match="without spaces"):
        run_build(_config(tmp_path, workdir=tmp_path / "my build"), log=lambda line: None)


def test_reset_removes_read_only_files(tmp_path: Path):
    folder = tmp_path / "checkout"
    folder.mkdir()
    (folder / "object").write_bytes(b"x")
    (folder / "object").chmod(stat.S_IREAD)
    buildmod._reset(folder)
    assert not folder.exists()


def test_reset_unlinks_a_link_and_keeps_its_target(tmp_path: Path):
    target = tmp_path / "real"
    target.mkdir()
    (target / "keep").write_text("x")
    link = tmp_path / "link"
    if os.name == "nt":
        import _winapi

        _winapi.CreateJunction(str(target), str(link))
    else:
        link.symlink_to(target)
    buildmod._reset(link)
    assert not link.exists()
    assert (target / "keep").exists()


@pytest.mark.parametrize("create, kind", [(create_v1_package, "patch_file"), (create_package, "replace_file")])
def test_text_patch_ignores_the_users_line_ending_setting(tmp_path: Path, monkeypatch, create, kind):
    base, modified, applied = (tmp_path / name for name in ("base", "modified", "applied"))
    for folder, text in ((base, b"one\ntwo\n"), (modified, b"one\n2\n"), (applied, b"one\ntwo\n")):
        folder.mkdir()
        (folder / "LABEL.TXT").write_bytes(text)
    settings = tmp_path / "gitconfig"
    settings.write_text("[core]\n\tautocrlf = true\n")  # Git for Windows' default
    monkeypatch.setenv("GIT_CONFIG_GLOBAL", str(settings))
    package = tmp_path / "text.hsgf"
    create(
        base_tree=base, modified_tree=modified, selected_paths=["LABEL.TXT"],
        operation_types={"LABEL.TXT": kind}, output=package,
        package_id="org.test.text", name="Text", version="1.0.0",
    )
    apply_package_to_tree(package, applied)
    assert (applied / "LABEL.TXT").read_bytes() == b"one\n2\n"
