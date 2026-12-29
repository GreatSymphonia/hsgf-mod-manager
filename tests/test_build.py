from __future__ import annotations

from pathlib import Path

import pytest
from conftest import make_system_iso, make_test_iso

from hsgf_mod_manager import build as buildmod
from hsgf_mod_manager.build import (
    BuildConfig,
    BuildError,
    build_list,
    cmake_args,
    find_decomp,
    plan,
    prepare_packages,
    run_build,
    step_status,
)
from hsgf_mod_manager.package import PackageError, create_package, validate_package


def _decomp(root: Path) -> Path:
    (root / "tools" / "recomp").mkdir(parents=True, exist_ok=True)
    return root


def _config(tmp_path: Path, **overrides) -> BuildConfig:
    decomp = _decomp(tmp_path / "decomp")
    iso = tmp_path / "disc.iso"
    make_test_iso(iso)
    values = {
        "iso": iso,
        "decomp": decomp,
        "workdir": tmp_path / "build",
        "name": "test",
        "jobs": 2,
    }
    values.update(overrides)
    return BuildConfig(**values)


def _recorder():
    calls: list[str] = []

    def make(step_id: str):
        def runner(cfg: BuildConfig, ctx) -> None:
            calls.append(step_id)
        return runner

    return calls, make


def test_find_decomp_submodule(monkeypatch, tmp_path: Path):
    # The hsgf-mod-manager checkout case: the recipe lives in the
    # third_party/hsgf-decomp submodule, not at the repo root.
    monkeypatch.setattr(buildmod, "_repo_root", lambda: tmp_path)
    submodule = tmp_path / "third_party" / "hsgf-decomp"
    (submodule / "tools" / "recomp").mkdir(parents=True)
    monkeypatch.chdir(tmp_path)  # cwd itself has no tools/recomp
    found = find_decomp()
    assert found == submodule.resolve()


def test_find_decomp_cwd(monkeypatch, tmp_path: Path):
    # Running inside a research checkout (or the submodule itself): the
    # current directory holds tools/recomp directly.
    monkeypatch.setattr(buildmod, "_repo_root", lambda: tmp_path / "nowhere")
    _decomp(tmp_path)
    monkeypatch.chdir(tmp_path)
    found = find_decomp()
    assert found == tmp_path.resolve()


def test_find_decomp_explicit(monkeypatch, tmp_path: Path):
    explicit = _decomp(tmp_path / "elsewhere")
    monkeypatch.chdir(tmp_path)
    assert find_decomp(explicit) == explicit.resolve()
    bad = tmp_path / "no-recipe"
    bad.mkdir()
    with pytest.raises(BuildError):
        find_decomp(bad)


def test_find_decomp_missing(monkeypatch, tmp_path: Path):
    # No recipe anywhere reachable: cwd empty, no submodule, no explicit.
    monkeypatch.setattr(buildmod, "_repo_root", lambda: tmp_path)
    monkeypatch.chdir(tmp_path)
    with pytest.raises(BuildError):
        find_decomp()


def test_plan_orders_steps(tmp_path: Path):
    cfg = _config(tmp_path)
    ids = [step.id for step in plan(cfg)]
    assert ids == [
        "extract",
        "deps-ps2recomp",
        "deps-sdl",
        "deps-raylib",
        "deps-parallel-gs",
        "runtime",
        "convert",
        "game",
        "finalize",
    ]


def test_plan_inputs_bind_isos(tmp_path: Path):
    cfg = _config(tmp_path)
    first = {step.id: step.inputs for step in plan(cfg)}
    other_iso = tmp_path / "other.iso"
    make_test_iso(other_iso)
    cfg2 = _config(tmp_path, iso=other_iso)
    second = {step.id: step.inputs for step in plan(cfg2)}
    assert first["extract"] == second["extract"]  # synthetic ISOs are byte-identical


def test_cmake_args_pins_dependencies(tmp_path: Path):
    cfg = _config(tmp_path)
    args = cmake_args(cfg)
    assert f"-DPS2X_SDL_DIR={cfg.sdl.as_posix()}" in args
    assert f"-DPS2X_PARALLEL_GS_DIR={cfg.parallel_gs.as_posix()}" in args
    assert f"-DFETCHCONTENT_SOURCE_DIR_RAYLIB={cfg.raylib.as_posix()}" in args
    assert "-DPS2X_ENABLE_AGRESSIVE_LOGS=OFF" in args
    assert "Ninja" in args


def test_find_decomp_requires_tools_dir(tmp_path: Path):
    bare = tmp_path / "bare"
    bare.mkdir()
    with pytest.raises(BuildError, match="No recipe tree"):
        find_decomp(bare)


def test_missing_tools_reports_gaps(monkeypatch):
    monkeypatch.setattr(buildmod.shutil, "which", lambda tool: None)
    assert buildmod.missing_tools(windows=False) == list(buildmod.REQUIRED_TOOLS)
    assert buildmod.missing_tools(windows=True) == ["git", "cmake", "ninja", "gcc", "g++"]


def test_step_status_lifecycle(tmp_path: Path):
    cfg = _config(tmp_path)
    steps = {step.id: step for step in plan(cfg)}
    assert step_status(cfg, steps["extract"]) == "pending"
    buildmod._write_marker(cfg, steps["extract"])
    assert step_status(cfg, steps["extract"]) == "done"
    # A changed input makes the marker stale.
    different_iso = tmp_path / "different.iso"
    make_test_iso(different_iso)
    different_iso.write_bytes(different_iso.read_bytes() + b"X")
    other = BuildConfig(**{**cfg.__dict__, "iso": different_iso})
    other_steps = {step.id: step for step in plan(other)}
    assert step_status(other, other_steps["extract"]) == "stale"


def test_run_extract_populates_disc(tmp_path: Path, monkeypatch):
    cfg = _config(tmp_path)
    monkeypatch.setattr(buildmod, "missing_tools", list)
    ctx = buildmod._Context(log=lambda line: None)
    buildmod.run_extract(cfg, ctx)
    assert (cfg.disc / "SCUS_974.01").read_bytes() == b"BOOT"
    assert (cfg.disc / "ZZBIN" / "SYSTEM.BIN").read_bytes() == b"SYSTEM"


def test_run_extract_rejects_foreign_serial(tmp_path: Path):
    cfg = _config(tmp_path)
    bad = tmp_path / "bad.iso"
    _make_iso_with_boot(bad, b"OTHER_1.01")
    ctx = buildmod._Context(log=lambda line: None)
    with pytest.raises(BuildError, match="boot file"):
        buildmod.run_extract(BuildConfig(**{**cfg.__dict__, "iso": bad}), ctx)


def _make_iso_with_boot(path: Path, boot_name: bytes) -> None:
    from conftest import both_u32, directory_record, directory_sector

    sector = 2048
    image = bytearray(24 * sector)
    pvd = memoryview(image)[16 * sector : 17 * sector]
    pvd[0:7] = bytes((1,)) + b"CD001" + bytes((1,))
    pvd[40:72] = b"HSGF TEST".ljust(32, b" ")
    pvd[80:88] = both_u32(24)
    root = directory_record(b"\x00", 20, sector, flags=2)
    pvd[156 : 156 + len(root)] = root
    root_dir = directory_sector([
        directory_record(b"\x00", 20, sector, flags=2),
        directory_record(b"\x01", 20, sector, flags=2),
        directory_record(boot_name, 21, 4),
    ], sector)
    image[20 * sector : 21 * sector] = root_dir
    image[21 * sector : 21 * sector + 4] = b"BOOT"
    path.write_bytes(image)


def test_run_build_runs_all_and_writes_markers(tmp_path: Path, monkeypatch):
    cfg = _config(tmp_path)
    monkeypatch.setattr(buildmod, "missing_tools", list)
    calls, make = _recorder()
    runners = {step.id: make(step.id) for step in plan(cfg)}
    summary = run_build(cfg, log=lambda line: None, runners=runners)
    assert summary == {step.id: "done" for step in plan(cfg)}
    assert len(calls) == len(plan(cfg))
    for step in plan(cfg):
        assert step_status(cfg, step) == "done"


def test_run_build_skips_current_markers(tmp_path: Path, monkeypatch):
    cfg = _config(tmp_path)
    monkeypatch.setattr(buildmod, "missing_tools", list)
    calls, make = _recorder()
    runners = {step.id: make(step.id) for step in plan(cfg)}
    run_build(cfg, log=lambda line: None, runners=runners)
    calls.clear()
    summary = run_build(cfg, log=lambda line: None, runners=runners)
    assert all(status == "skipped" for status in summary.values())
    assert calls == []


def test_run_build_force_reruns(tmp_path: Path, monkeypatch):
    cfg = _config(tmp_path)
    monkeypatch.setattr(buildmod, "missing_tools", list)
    calls, make = _recorder()
    runners = {step.id: make(step.id) for step in plan(cfg)}
    run_build(cfg, log=lambda line: None, runners=runners)
    calls.clear()
    run_build(cfg, log=lambda line: None, runners=runners, force={"extract"})
    assert calls == ["extract"]


def test_run_build_missing_tools_raises(tmp_path: Path, monkeypatch):
    cfg = _config(tmp_path)
    monkeypatch.setattr(buildmod.shutil, "which", lambda tool: None)
    with pytest.raises(BuildError, match="Missing build tools"):
        run_build(cfg, log=lambda line: None)


def test_build_list_renders_plan(tmp_path: Path):
    cfg = _config(tmp_path)
    text = build_list(cfg)
    assert "Build: test" in text
    assert "extract" in text
    assert "pending" in text


def test_prepare_packages_writes_one_iso(tmp_path: Path):
    iso = tmp_path / "disc.iso"
    make_system_iso(iso)
    cfg = BuildConfig(iso=iso, decomp=_decomp(tmp_path / "decomp"), workdir=tmp_path / "build",
                      name="test", jobs=2)
    base_tree = tmp_path / "base"
    buildmod.extract_iso(cfg.iso, base_tree)
    modified_tree = tmp_path / "modified"
    buildmod.extract_iso(cfg.iso, modified_tree)
    target = modified_tree / "SCUS_974.01"
    target.write_bytes(b"BOAT")  # same size, changed content
    package = tmp_path / "mod.hsgf"
    create_package(
        base_tree=base_tree,
        modified_tree=modified_tree,
        selected_paths=["SCUS_974.01"],
        operation_types={"SCUS_974.01": "patch_file"},
        output=package,
        package_id="org.test.mod",
        name="Test",
        version="1.0.0",
        readme="Patch the boot file.",
    )
    for _ in range(2):  # a second build replaces the ISO of the first
        result = prepare_packages(cfg.iso, [package], cfg.workdir, cfg.recomp_dir)
        assert [result] == list((cfg.workdir / "patched").iterdir())
        entry = buildmod.inspect_iso(result).find("SCUS_974.01")
        assert buildmod.read_iso_file(result, entry) == b"BOAT"


def test_cli_build_list(tmp_path: Path):
    from typer.testing import CliRunner

    from hsgf_mod_manager.cli import app

    iso = tmp_path / "disc.iso"
    make_test_iso(iso)
    decomp = tmp_path / "decomp"
    (decomp / "tools" / "recomp").mkdir(parents=True)
    result = CliRunner().invoke(
        app,
        [
            "build",
            str(iso),
            "--decomp", str(decomp),
            "--workdir", str(tmp_path / "work"),
            "--name", "t",
            "--list",
        ],
    )
    assert result.exit_code == 0
    assert "extract" in result.output
    assert "pending" in result.output


def test_cli_build_list_shows_packages(tmp_path: Path):
    from typer.testing import CliRunner

    from hsgf_mod_manager.cli import app

    iso = tmp_path / "disc.iso"
    make_test_iso(iso)
    decomp = tmp_path / "decomp"
    (decomp / "tools" / "recomp").mkdir(parents=True)
    first = tmp_path / "alpha.hsgf"
    second = tmp_path / "beta.hsgf"
    first.write_text("")
    second.write_text("")
    result = CliRunner().invoke(
        app,
        [
            "build",
            str(iso),
            "--decomp", str(decomp),
            "--workdir", str(tmp_path / "work"),
            "--name", "t",
            "--package", str(first),
            "--package", str(second),
            "--list",
        ],
    )
    assert result.exit_code == 0
    assert "2 applied in order before the build" in result.output
    assert str(first) in result.output
    assert str(second) in result.output


def test_cli_build_json_emits_events(tmp_path: Path, monkeypatch):
    import json as jsonlib

    from typer.testing import CliRunner

    from hsgf_mod_manager import cli

    iso = tmp_path / "disc.iso"
    make_test_iso(iso)
    decomp = tmp_path / "decomp"
    (decomp / "tools" / "recomp").mkdir(parents=True)
    calls = {}

    def fake_run_build(config, *, log, child_log=None, runners=None, force=None, on_step=None):
        calls["config"] = config
        if on_step is not None:
            on_step("extract", "started")
            on_step("extract", "done")
        return {"extract": "done"}

    monkeypatch.setattr(cli, "run_build", fake_run_build)
    result = CliRunner().invoke(
        cli.app,
        [
            "build",
            str(iso),
            "--decomp", str(decomp),
            "--workdir", str(tmp_path / "work"),
            "--name", "t",
            "--json",
        ],
    )
    assert result.exit_code == 0, result.output
    events = [jsonlib.loads(line) for line in result.output.splitlines() if line.strip()]
    kinds = [event["type"] for event in events]
    assert kinds == ["build-start", "step", "step", "build-done"]
    assert Path(events[3]["game"]).stem == "game"
    assert calls["config"].workdir.name == "t"


def test_cli_build_reports_errors(tmp_path: Path, monkeypatch):
    from typer.testing import CliRunner

    import hsgf_mod_manager.build as buildmod
    from hsgf_mod_manager.cli import app

    iso = tmp_path / "disc.iso"
    make_test_iso(iso)
    monkeypatch.setattr(buildmod, "_repo_root", lambda: tmp_path / "no-repo")
    monkeypatch.chdir(tmp_path)
    result = CliRunner().invoke(app, ["build", str(iso), "--list"])
    # No decomp checkout at the default location and none provided.
    assert result.exit_code == 2
    assert "Error" in result.output


def test_prepare_packages_without_packages_keeps_the_iso(tmp_path: Path):
    cfg = _config(tmp_path)
    assert prepare_packages(cfg.iso, [], cfg.workdir, cfg.recomp_dir) == cfg.iso
    assert not cfg.files.exists()


def _recomp_package(tmp_path: Path, iso: Path) -> Path:
    base, modified, extra = (tmp_path / name for name in ("base", "modified", "extra"))
    for folder in (base, modified):
        buildmod.extract_iso(iso, folder)
    (modified / "SCUS_974.01").write_bytes(b"BOAT")
    (extra / "PAGE3/21/ZZBIN").mkdir(parents=True)
    (extra / "PAGE3/21/name.txt").write_bytes(b"Test")
    (extra / "PAGE3/21/ZZBIN/SYSTEM.BIN").write_bytes(b"made from a disc file")
    return create_package(
        base_tree=base, modified_tree=modified, selected_paths=["SCUS_974.01"],
        operation_types={"SCUS_974.01": "patch_file"}, recomp_tree=extra,
        output=tmp_path / "golfer.hsgf", package_id="org.test.golfer", name="Golfer", version="1.0.0",
    )


@pytest.mark.parametrize("windows, line", [
    (False, 'export HSGF_FILES="{}"\n'), (True, 'set "HSGF_FILES={}"\n'),
])
def test_recomp_files_reach_the_build(tmp_path: Path, windows: bool, line: str):
    iso = tmp_path / "disc.iso"
    make_system_iso(iso)
    cfg = _config(tmp_path / "work", iso=iso, windows=windows)
    package = _recomp_package(tmp_path, iso)
    info = validate_package(package)
    assert info.manifest["recomp"]["requires"] == ["golfer-page"]
    assert [file.get("source") for file in info.recomp_files] == ["ZZBIN/SYSTEM.BIN", None]

    with pytest.raises(BuildError, match='"Golfer".*golfer-page.*golfer_page.h'):
        prepare_packages(iso, [package], cfg.workdir, cfg.recomp_dir)
    (cfg.recomp_dir / "golfer_page.h").write_text("")
    patched = prepare_packages(iso, [package], cfg.workdir, cfg.recomp_dir)

    found = {path.relative_to(cfg.files).as_posix(): path.read_bytes()
             for path in cfg.files.rglob("*") if path.is_file()}
    assert found == {
        "PAGE3/21/name.txt": b"Test",
        "PAGE3/21/ZZBIN/SYSTEM.BIN": b"made from a disc file",
        "SCUS_974.01": b"BOAT",  # changed disc files come along
    }
    cfg = BuildConfig(**{**cfg.__dict__, "iso": patched})
    finalize = plan(cfg)[-1]
    buildmod.run_finalize(cfg, buildmod._Context(log=lambda text: None))
    buildmod._write_marker(cfg, finalize)
    assert line.format(cfg.files) in cfg.launcher.read_text(encoding="utf-8")

    # The next build without the package drops the files and rewrites the launch file.
    prepare_packages(iso, [], cfg.workdir, cfg.recomp_dir)
    assert not cfg.files.exists()
    assert step_status(cfg, plan(cfg)[-1]) == "stale"
    assert "HSGF_FILES" not in (buildmod._play_bat if windows else buildmod._run_env)(cfg)


def test_recomp_tree_rules(tmp_path: Path):
    iso = tmp_path / "disc.iso"
    make_system_iso(iso)
    base, extra = tmp_path / "base", tmp_path / "extra"
    buildmod.extract_iso(iso, base)

    def create(path: str, data: bytes):
        buildmod._reset(extra)
        (extra / path).parent.mkdir(parents=True)
        (extra / path).write_bytes(data)
        return create_package(base_tree=base, modified_tree=base, recomp_tree=extra, output=tmp_path / "x.hsgf",
                              package_id="org.test.x", name="X", version="1")

    with pytest.raises(PackageError, match="reads no extra file"):
        create("OTHER/file.bin", b"x")
    with pytest.raises(PackageError, match="unmodified file of the disc"):
        create("PAGE3/12/copy.bin", b"BOOT")

    # Recompiled-game files alone need no patched ISO.
    package = create("OUTFIT/23.png", b"picture")
    recomp = _decomp(tmp_path / "decomp") / "tools" / "recomp"
    (recomp / "jak_outfit.h").write_text("")
    assert prepare_packages(iso, [package], tmp_path / "build", recomp) == iso
    assert (tmp_path / "build/files/OUTFIT/23.png").read_bytes() == b"picture"

    other = package.rename(tmp_path / "other.hsgf")
    package = create("OUTFIT/23.png", b"another")
    with pytest.raises(PackageError, match="Conflict: .*OUTFIT/23.png"):
        prepare_packages(iso, [other, package], tmp_path / "build", recomp)
