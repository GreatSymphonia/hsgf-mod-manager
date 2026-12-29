"""PS2Recomp build backend: converts and compiles a (patched) disc.

The pipeline mirrors the pinned recipe in the hsgf-decomp repository's
``tools/recomp/README.md``: prepare dependency checkouts, build the runtime,
convert the disc's code to C++, and compile the game ELF. Steps are idempotent
through input-bound markers under ``<workdir>/.build``.
"""

from __future__ import annotations

import json
import shlex
import shutil
import subprocess
import sys
from collections.abc import Callable
from dataclasses import dataclass
from datetime import UTC, datetime
from pathlib import Path
from typing import IO, Any

from .iso9660 import extract_iso, inspect_iso
from .package import sha256_file

GAME_SERIAL = "SCUS_974.01"

PS2RECOMP_REPO = "https://github.com/ran-j/PS2Recomp.git"
PS2RECOMP_REV = "d21b8ac6cdb50e76e9f5417619cc07d5b4b4dac9"
SDL_REPO = "https://github.com/libsdl-org/SDL.git"
SDL_BRANCH = "release-3.4.22"
RAYLIB_REPO = "https://github.com/raysan5/raylib.git"
RAYLIB_BRANCH = "5.5"
PARALLEL_GS_REPO = "https://github.com/Arntzen-Software/parallel-gs.git"
PARALLEL_GS_REV = "e687f142dfdbe5ce43539528a45496023f74fa2d"

RUNTIME_TARGETS = ("ps2_recomp", "ps2_runtime", "rlImGui", "imgui")
REQUIRED_TOOLS = ("git", "cmake", "ninja", "cc", "c++")


class BuildError(ValueError):
    """The build cannot proceed as specified."""


LogFn = Callable[[str], None]


@dataclass(frozen=True)
class BuildConfig:
    """Resolved build inputs. All paths are absolute."""

    iso: Path
    decomp: Path
    workdir: Path
    name: str = "hsgf"
    jobs: int = 4
    ps2recomp_source: Path | None = None
    packages: tuple[Path, ...] = ()

    @property
    def recomp_dir(self) -> Path:
        return self.decomp / "tools" / "recomp"

    @property
    def deps(self) -> Path:
        return self.workdir / "deps"

    @property
    def ps2recomp(self) -> Path:
        return self.deps / "PS2Recomp"

    @property
    def sdl(self) -> Path:
        return self.deps / "SDL"

    @property
    def raylib(self) -> Path:
        return self.deps / "raylib"

    @property
    def parallel_gs(self) -> Path:
        return self.deps / "parallel-gs"

    @property
    def runtime(self) -> Path:
        return self.workdir / "runtime"

    @property
    def game_out(self) -> Path:
        return self.workdir / "game"

    @property
    def obj(self) -> Path:
        return self.workdir / "obj"

    @property
    def disc(self) -> Path:
        """Extracted disc tree, where the conversion scripts expect it."""
        return self.decomp / "work" / "iso"

    @property
    def markers(self) -> Path:
        return self.workdir / ".build"

    @property
    def log_path(self) -> Path:
        return self.workdir / "build.log"

    @property
    def game(self) -> Path:
        return self.obj / "game"


def _repo_root() -> Path:
    """Root of the hsgf-mod-manager checkout that installed this package."""
    return Path(__file__).resolve().parents[2]


def find_decomp(explicit: Path | None = None) -> Path:
    """Locate the hsgf-decomp checkout that supplies the conversion tools.

    Resolution order:

    1. ``--decomp`` when given; it must contain ``tools/recomp``.
    2. The current directory, when running inside a research checkout
       (or inside the submodule itself) whose root holds ``tools/recomp``.
    3. The ``third_party/hsgf-decomp`` submodule of this repository.
    """
    if explicit is not None:
        if not (explicit / "tools" / "recomp").is_dir():
            raise BuildError(f"No recipe tree (tools/recomp) at {explicit}")
        return explicit.resolve()
    repo_root = _repo_root()
    for candidate in (
        Path.cwd(),
        repo_root / "third_party" / "hsgf-decomp",
        Path.cwd() / "third_party" / "hsgf-decomp",
    ):
        if (candidate / "tools" / "recomp").is_dir():
            return candidate.resolve()
    raise BuildError(
        "Cannot locate the hsgf-decomp recipe tree (tools/recomp). Run "
        "inside a checkout that contains it, or pass --decomp."
    )


def missing_tools() -> list[str]:
    return [tool for tool in REQUIRED_TOOLS if shutil.which(tool) is None]


def cmake_args(cfg: BuildConfig) -> list[str]:
    return [
        "cmake",
        "-S", str(cfg.ps2recomp),
        "-B", str(cfg.runtime),
        "-G", "Ninja",
        "-DCMAKE_BUILD_TYPE=Release",
        "-DPS2X_ENABLE_LTO=OFF",
        "-DPS2X_BUILD_STUDIO=OFF",
        "-DPS2X_BUILD_TEST=OFF",
        "-DPS2X_BUILD_ANALYZER=OFF",
        "-DPS2X_ENABLE_SCCACHE=OFF",
        f"-DPS2X_SDL_DIR={cfg.sdl}",
        f"-DPS2X_PARALLEL_GS_DIR={cfg.parallel_gs}",
        "-DPS2X_ENABLE_RUNTIME_LOGS=OFF",
        "-DPS2X_ENABLE_AGRESSIVE_LOGS=OFF",
        f"-DFETCHCONTENT_SOURCE_DIR_RAYLIB={cfg.raylib}",
    ]


@dataclass(frozen=True)
class Step:
    """One build step and the inputs its up-to-date marker depends on."""

    id: str
    title: str
    inputs: dict[str, Any]


def plan(cfg: BuildConfig) -> list[Step]:
    iso_sha = sha256_file(cfg.iso)
    source = str(cfg.ps2recomp_source) if cfg.ps2recomp_source else PS2RECOMP_REPO
    return [
        Step("extract", "Extract the disc into the decomp work area", {"iso_sha256": iso_sha}),
        Step("deps-ps2recomp", "Prepare the pinned PS2Recomp working copy",
             {"rev": PS2RECOMP_REV, "source": source}),
        Step("deps-sdl", "Prepare SDL", {"repo": SDL_REPO, "branch": SDL_BRANCH}),
        Step("deps-raylib", "Prepare raylib with the host port patch",
             {"repo": RAYLIB_REPO, "branch": RAYLIB_BRANCH}),
        Step("deps-parallel-gs", "Prepare paraLLEl-GS with the renderer patch",
             {"repo": PARALLEL_GS_REPO, "rev": PARALLEL_GS_REV}),
        Step("runtime", "Configure and build the PS2Recomp runtime",
             {"cmake": cmake_args(cfg), "targets": list(RUNTIME_TARGETS)}),
        Step("convert", "Convert the disc code and VU programs to C++",
             {"iso_sha256": iso_sha, "rev": PS2RECOMP_REV}),
        Step("game", "Compile the converted game code", {"iso_sha256": iso_sha}),
        Step("finalize", "Write the launch recipe", {}),
    ]


def _marker_path(cfg: BuildConfig, step: Step) -> Path:
    return cfg.markers / f"{step.id}.json"


def step_status(cfg: BuildConfig, step: Step) -> str:
    """Return 'done', 'stale', or 'pending' for a step's marker."""
    marker = _marker_path(cfg, step)
    try:
        payload = json.loads(marker.read_text())
    except (OSError, json.JSONDecodeError):
        return "pending"
    return "done" if payload.get("inputs") == step.inputs else "stale"


def _write_marker(cfg: BuildConfig, step: Step) -> None:
    cfg.markers.mkdir(parents=True, exist_ok=True)
    _marker_path(cfg, step).write_text(json.dumps({"inputs": step.inputs}, indent=2, sort_keys=True) + "\n")


@dataclass
class _Context:
    """Per-run execution context passed to step runners."""

    log: LogFn
    child_log: IO[Any] | None = None


def _spawn(cfg: BuildConfig, ctx: _Context, args: list[str]) -> None:
    line = " ".join(shlex.quote(arg) for arg in args)
    ctx.log(f"  $ {line}")
    if ctx.child_log is not None:
        result = subprocess.run(args, stdout=ctx.child_log, stderr=subprocess.STDOUT, check=False)
    else:
        result = subprocess.run(args, check=False)
    if result.returncode:
        raise BuildError(f"Command failed ({result.returncode}): {line}")


def _reset(path: Path) -> None:
    if path.exists() or path.is_symlink():
        shutil.rmtree(path, ignore_errors=True)


def run_extract(cfg: BuildConfig, ctx: _Context) -> None:
    identity = inspect_iso(cfg.iso)
    if identity.find(GAME_SERIAL) is None:
        raise BuildError(f"Image does not contain the boot file {GAME_SERIAL}")
    _reset(cfg.disc)
    extract_iso(cfg.iso, cfg.disc)
    ctx.log(f"Extracted {len(identity.files)} files to {cfg.disc}")


def run_ps2recomp(cfg: BuildConfig, ctx: _Context) -> None:
    cfg.deps.mkdir(parents=True, exist_ok=True)
    source = str(cfg.ps2recomp_source) if cfg.ps2recomp_source else PS2RECOMP_REPO
    _reset(cfg.ps2recomp)
    _spawn(cfg, ctx, ["git", "clone", "--quiet", source, str(cfg.ps2recomp)])
    _spawn(cfg, ctx, ["git", "-C", str(cfg.ps2recomp), "checkout", PS2RECOMP_REV])
    _spawn(cfg, ctx, ["git", "-C", str(cfg.ps2recomp), "apply", str(cfg.recomp_dir / "runtime.patch")])


def run_sdl(cfg: BuildConfig, ctx: _Context) -> None:
    cfg.deps.mkdir(parents=True, exist_ok=True)
    _reset(cfg.sdl)
    _spawn(cfg, ctx, ["git", "clone", "--quiet", "--depth", "1", "--branch", SDL_BRANCH, SDL_REPO, str(cfg.sdl)])


def run_raylib(cfg: BuildConfig, ctx: _Context) -> None:
    cfg.deps.mkdir(parents=True, exist_ok=True)
    _reset(cfg.raylib)
    _spawn(cfg, ctx, ["git", "clone", "--quiet", "--depth", "1", "--branch", RAYLIB_BRANCH, RAYLIB_REPO, str(cfg.raylib)])
    _spawn(cfg, ctx, ["git", "-C", str(cfg.raylib), "apply", str(cfg.recomp_dir / "raylib.patch")])


def run_parallel_gs(cfg: BuildConfig, ctx: _Context) -> None:
    cfg.deps.mkdir(parents=True, exist_ok=True)
    _reset(cfg.parallel_gs)
    _spawn(cfg, ctx, ["git", "clone", "--quiet", PARALLEL_GS_REPO, str(cfg.parallel_gs)])
    _spawn(cfg, ctx, ["git", "-C", str(cfg.parallel_gs), "checkout", PARALLEL_GS_REV])
    _spawn(cfg, ctx, ["git", "-C", str(cfg.parallel_gs), "submodule", "update", "--init", "--recursive"])
    _spawn(cfg, ctx, ["git", "-C", str(cfg.parallel_gs), "apply", str(cfg.recomp_dir / "parallel-gs.patch")])


def run_runtime(cfg: BuildConfig, ctx: _Context) -> None:
    _spawn(cfg, ctx, cmake_args(cfg))
    _spawn(cfg, ctx, ["ninja", "-C", str(cfg.runtime), f"-j{cfg.jobs}", *RUNTIME_TARGETS])


def run_convert(cfg: BuildConfig, ctx: _Context) -> None:
    recompiler = cfg.runtime / "ps2xRecomp" / "ps2_recomp"
    if not recompiler.is_file():
        raise BuildError(f"Recompiler is missing: {recompiler}; run the runtime step first")
    _spawn(cfg, ctx, [sys.executable, str(cfg.recomp_dir / "make_input.py"),
                      str(cfg.ps2recomp), str(cfg.game_out)])
    _spawn(cfg, ctx, [str(recompiler), str(cfg.game_out / "config.toml")])
    _spawn(cfg, ctx, [str(recompiler), str(cfg.game_out / "game" / "config.toml")])
    _spawn(cfg, ctx, [sys.executable, str(cfg.recomp_dir / "vu_convert.py"),
                      str(cfg.disc / "ZZBIN" / "SYSTEM.BIN"), str(cfg.game_out / "vu")])


def run_game(cfg: BuildConfig, ctx: _Context) -> None:
    _spawn(cfg, ctx, [sys.executable, str(cfg.recomp_dir / "make_build.py"),
                      str(cfg.game_out / "cpp"), str(cfg.runtime), str(cfg.obj), "-O2"])
    _spawn(cfg, ctx, ["ninja", "-C", str(cfg.obj), f"-j{cfg.jobs}", "game"])


def run_finalize(cfg: BuildConfig, ctx: _Context) -> None:
    cfg.workdir.mkdir(parents=True, exist_ok=True)
    recipe = f"""# Launch recipe generated by hsgf build ({cfg.name}).
# Run the game from the extracted disc directory: the IOP loads IRX
# modules from that directory, and HSGF_ISO is the sector-read source.
export HSGF_ISO="{cfg.iso}"
export HSGF_SAVES="{cfg.workdir / 'saves'}"
mkdir -p "$HSGF_SAVES"
# On NixOS, when launching from a plain shell, also export:
# export LD_LIBRARY_PATH="/run/current-system/sw/lib${{LD_LIBRARY_PATH:+:$LD_LIBRARY_PATH}}"
cd "{cfg.disc}"
exec "{cfg.game}" {GAME_SERIAL}
"""
    (cfg.workdir / "run.env").write_text(recipe)
    info = {
        "name": cfg.name,
        "created_utc": datetime.now(UTC).isoformat(timespec="seconds"),
        "iso": str(cfg.iso),
        "iso_sha256": sha256_file(cfg.iso),
        "packages": [str(path) for path in cfg.packages],
        "decomp": str(cfg.decomp),
        "workdir": str(cfg.workdir),
        "disc": str(cfg.disc),
        "game": str(cfg.game),
        "ps2recomp_rev": PS2RECOMP_REV,
        "runtime_targets": list(RUNTIME_TARGETS),
    }
    (cfg.workdir / "build-info.json").write_text(json.dumps(info, indent=2) + "\n")
    ctx.log(f"Launch recipe written to {cfg.workdir / 'run.env'}")


DEFAULT_RUNNERS: dict[str, Callable[[BuildConfig, _Context], None]] = {
    step.id: runner
    for step, runner in (
        (Step("extract", "", {}), run_extract),
        (Step("deps-ps2recomp", "", {}), run_ps2recomp),
        (Step("deps-sdl", "", {}), run_sdl),
        (Step("deps-raylib", "", {}), run_raylib),
        (Step("deps-parallel-gs", "", {}), run_parallel_gs),
        (Step("runtime", "", {}), run_runtime),
        (Step("convert", "", {}), run_convert),
        (Step("game", "", {}), run_game),
        (Step("finalize", "", {}), run_finalize),
    )
}


def run_build(
    cfg: BuildConfig,
    *,
    log: LogFn,
    child_log: IO[Any] | None = None,
    runners: dict[str, Callable[[BuildConfig, _Context], None]] | None = None,
    force: set[str] | None = None,
    on_step: Callable[[str, str], None] | None = None,
) -> dict[str, str]:
    """Run the plan; return {step id: 'done' | 'skipped'}."""
    missing = missing_tools()
    if missing:
        raise BuildError(
            "Missing build tools: " + ", ".join(missing) +
            ". Start the Nix development shell (nix develop) first."
        )
    runners = runners or DEFAULT_RUNNERS
    ctx = _Context(log=log, child_log=child_log)
    force = force or set()
    summary: dict[str, str] = {}
    for step in plan(cfg):
        if step.id not in force and step_status(cfg, step) == "done":
            log(f"[skip] {step.id}: {step.title} (up to date)")
            summary[step.id] = "skipped"
            if on_step is not None:
                on_step(step.id, "skipped")
            continue
        log(f"[run] {step.id}: {step.title}")
        if on_step is not None:
            on_step(step.id, "started")
        runners[step.id](cfg, ctx)
        _write_marker(cfg, step)
        summary[step.id] = "done"
        if on_step is not None:
            on_step(step.id, "done")
    return summary


def build_list(cfg: BuildConfig) -> str:
    """Render the plan with each step's current marker status."""
    lines = [
        f"Build: {cfg.name}",
        f"ISO    : {cfg.iso}",
    ]
    if cfg.packages:
        lines.append(f"packages: {len(cfg.packages)} applied in order before the build")
        for package in cfg.packages:
            lines.append(f"          {package}")
    lines += [
        f"decomp : {cfg.decomp}",
        f"workdir: {cfg.workdir}",
        "",
        f"{'step':<16} {'status':<8} description",
    ]
    for step in plan(cfg):
        lines.append(f"{step.id:<16} {step_status(cfg, step):<8} {step.title}")
    return "\n".join(lines)


@dataclass(frozen=True)
class ChainResult:
    iso: Path
    applied: tuple[Path, ...]


def chain_packages(iso: Path, packages: list[Path], output_dir: Path) -> ChainResult:
    """Apply packages in order, each to the previous result's ISO."""
    from .iso_writer import apply_package_to_iso

    output_dir.mkdir(parents=True, exist_ok=True)
    current = iso
    applied: list[Path] = []
    for index, package in enumerate(packages):
        target = output_dir / f"{index:02d}-{package.stem}.iso"
        apply_package_to_iso(package, current, target)
        applied.append(target)
        current = target
    return ChainResult(iso=current, applied=tuple(applied))
