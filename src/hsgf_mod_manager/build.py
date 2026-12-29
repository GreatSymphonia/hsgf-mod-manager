"""PS2Recomp build backend: converts and compiles a (patched) disc.

The pipeline mirrors the pinned recipe in the hsgf-decomp repository's
``tools/recomp/README.md``: prepare dependency checkouts, build the runtime,
convert the disc's code to C++, and compile the game ELF. Steps are idempotent
through input-bound markers under ``<workdir>/.build``.
"""

from __future__ import annotations

import json
import os
import re
import shlex
import shutil
import stat
import subprocess
import sys
from collections.abc import Callable
from dataclasses import dataclass
from datetime import UTC, datetime
from pathlib import Path
from typing import IO, Any

from .discs import identify_iso
from .iso9660 import extract_iso, inspect_iso, read_iso_file
from .iso_writer import apply_packages_to_iso
from .package import (
    RECOMP_FEATURES,
    PackageInfo,
    apply_forward_patch,
    changed_targets,
    check_packages,
    sha256_bytes,
    sha256_file,
    validate_package,
)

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
# The recipe reads GCC-style commands, so Windows needs MinGW-w64 GCC, not MSVC.
WINDOWS_REQUIRED_TOOLS = ("git", "cmake", "ninja", "gcc", "g++")
# The same flags as the recipe's cross build. No AVX: GCC does not align the
# stack for it on Windows.
WINDOWS_COMPILE_FLAGS = "-msse4.1 -mpopcnt -fno-math-errno"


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
    windows: bool = os.name == "nt"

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
    def files(self) -> Path:
        """Extra files from packages; the game reads them if HSGF_FILES names the folder."""
        return self.workdir / "files"

    @property
    def markers(self) -> Path:
        return self.workdir / ".build"

    @property
    def log_path(self) -> Path:
        return self.workdir / "build.log"

    @property
    def exe_suffix(self) -> str:
        return ".exe" if self.windows else ""

    @property
    def recompiler(self) -> Path:
        return self.runtime / "ps2xRecomp" / f"ps2_recomp{self.exe_suffix}"

    @property
    def game(self) -> Path:
        return self.obj / f"game{self.exe_suffix}"

    @property
    def launcher(self) -> Path:
        """What the user starts: a batch file on Windows, a shell recipe elsewhere."""
        return self.workdir / ("play.bat" if self.windows else "run.env")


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


def missing_tools(windows: bool = os.name == "nt") -> list[str]:
    tools = WINDOWS_REQUIRED_TOOLS if windows else REQUIRED_TOOLS
    return [tool for tool in tools if shutil.which(tool) is None]


def cmake_args(cfg: BuildConfig) -> list[str]:
    windows_args = [
        "-DCMAKE_C_COMPILER=gcc",
        "-DCMAKE_CXX_COMPILER=g++",
        f"-DCMAKE_C_FLAGS={WINDOWS_COMPILE_FLAGS}",
        f"-DCMAKE_CXX_FLAGS={WINDOWS_COMPILE_FLAGS}",
        "-DCMAKE_EXE_LINKER_FLAGS=-static",
        # The runtime's prebuilt FFmpeg for Windows is made for MSVC.
        "-DPS2X_ENABLE_FFMPEG=OFF",
    ] if cfg.windows else []
    return [
        "cmake",
        "-S", cfg.ps2recomp.as_posix(),
        "-B", cfg.runtime.as_posix(),
        "-G", "Ninja",
        "-DCMAKE_BUILD_TYPE=Release",
        "-DPS2X_ENABLE_LTO=OFF",
        "-DPS2X_BUILD_STUDIO=OFF",
        "-DPS2X_BUILD_TEST=OFF",
        "-DPS2X_BUILD_ANALYZER=OFF",
        "-DPS2X_ENABLE_SCCACHE=OFF",
        f"-DPS2X_SDL_DIR={cfg.sdl.as_posix()}",
        f"-DPS2X_PARALLEL_GS_DIR={cfg.parallel_gs.as_posix()}",
        "-DPS2X_ENABLE_RUNTIME_LOGS=OFF",
        "-DPS2X_ENABLE_AGRESSIVE_LOGS=OFF",
        f"-DFETCHCONTENT_SOURCE_DIR_RAYLIB={cfg.raylib.as_posix()}",
        *windows_args,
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
        Step("finalize", "Write the launch recipe",
             {"iso": str(cfg.iso), "iso_sha256": iso_sha, "files": cfg.files.is_dir()}),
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


def _child_env(cfg: BuildConfig) -> dict[str, str] | None:
    """Environment for build commands; None keeps the current one."""
    if not cfg.windows:
        return None
    env = dict(os.environ)
    # The recipe's scripts open files with Python's default encoding.
    env["PYTHONUTF8"] = "1"
    # Through the environment, the settings also reach submodules and CMake's own
    # clones. Git for Windows converts line endings by default, which breaks the
    # recipe's patches, and paraLLEl-GS has paths longer than 260 characters.
    count = int(env.get("GIT_CONFIG_COUNT", "0"))
    for key, value in (("core.autocrlf", "false"), ("core.longpaths", "true")):
        env[f"GIT_CONFIG_KEY_{count}"] = key
        env[f"GIT_CONFIG_VALUE_{count}"] = value
        count += 1
    env["GIT_CONFIG_COUNT"] = str(count)
    return env


def _spawn(cfg: BuildConfig, ctx: _Context, args: list[str]) -> None:
    line = " ".join(shlex.quote(arg) for arg in args)
    ctx.log(f"  $ {line}")
    if ctx.child_log is not None:
        result = subprocess.run(args, stdout=ctx.child_log, stderr=subprocess.STDOUT,
                                env=_child_env(cfg), check=False)
    else:
        result = subprocess.run(args, env=_child_env(cfg), check=False)
    if result.returncode:
        raise BuildError(f"Command failed ({result.returncode}): {line}")


def _make_writable_and_retry(function: Callable[[str], Any], path: str, _exc: BaseException) -> None:
    os.chmod(path, stat.S_IWRITE)
    function(path)


def _reset(path: Path) -> None:
    """Remove a folder. A link is only unlinked, never followed."""
    if path.is_symlink():
        path.unlink()
    elif path.is_junction():
        path.rmdir()
    elif path.exists() and os.name == "nt":
        # Git marks its object files read-only, and Windows does not delete those.
        shutil.rmtree(path, onexc=_make_writable_and_retry)
    elif path.exists():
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


def _forward_slashes(path: Path) -> None:
    """make_input.py writes paths into TOML strings, where a backslash starts an escape."""
    path.write_text(path.read_text(encoding="utf-8").replace("\\", "/"), encoding="utf-8")


def _escape_drive_colons(path: Path) -> None:
    """make_build.py writes ``build x.o: cc C:\\...``; Ninja needs that second colon escaped."""
    lines = path.read_text(encoding="utf-8").split("\n")
    path.write_text("\n".join(
        re.sub(r"(?<= )([A-Za-z]):(?=[\\/])", r"\1$:", line) if line.startswith("build ") else line
        for line in lines
    ), encoding="utf-8")


def run_convert(cfg: BuildConfig, ctx: _Context) -> None:
    recompiler = cfg.recompiler
    if not recompiler.is_file():
        raise BuildError(f"Recompiler is missing: {recompiler}; run the runtime step first")
    _spawn(cfg, ctx, [sys.executable, str(cfg.recomp_dir / "make_input.py"),
                      str(cfg.ps2recomp), str(cfg.game_out)])
    if cfg.windows:
        _forward_slashes(cfg.game_out / "config.toml")
        _forward_slashes(cfg.game_out / "game" / "config.toml")
    _spawn(cfg, ctx, [str(recompiler), str(cfg.game_out / "config.toml")])
    _spawn(cfg, ctx, [str(recompiler), str(cfg.game_out / "game" / "config.toml")])
    _spawn(cfg, ctx, [sys.executable, str(cfg.recomp_dir / "vu_convert.py"),
                      str(cfg.disc / "ZZBIN" / "SYSTEM.BIN"), str(cfg.game_out / "vu")])


# make_build.py uses a folder from os.path.abspath as a regex replacement, where
# a backslash starts an escape. This runs it with forward slashes instead.
_FORWARD_SLASH_RUNNER = """
import os, runpy, sys
abspath = os.path.abspath
os.path.abspath = lambda path: abspath(path).replace(os.sep, "/")
del sys.argv[0]
runpy.run_path(sys.argv[0], run_name="__main__")
"""


def run_game(cfg: BuildConfig, ctx: _Context) -> None:
    runner = ["-c", _FORWARD_SLASH_RUNNER] if cfg.windows else []
    _spawn(cfg, ctx, [sys.executable, *runner, str(cfg.recomp_dir / "make_build.py"),
                      str(cfg.game_out / "cpp"), str(cfg.runtime), str(cfg.obj), "-O2"])
    if cfg.windows:
        _escape_drive_colons(cfg.obj / "build.ninja")
    _spawn(cfg, ctx, ["ninja", "-C", str(cfg.obj), f"-j{cfg.jobs}", cfg.game.name])


def _play_bat(cfg: BuildConfig) -> str:
    def quoted(value: Path) -> str:
        return str(value).replace("%", "%%")

    files = f'set "HSGF_FILES={quoted(cfg.files)}"\n' if cfg.files.is_dir() else ""
    return f"""@echo off
rem Launch file generated by hsgf build ({cfg.name}).
rem The game loads its IRX modules from the extracted disc folder, and
rem HSGF_ISO is the source for sector reads.
chcp 65001 >nul
setlocal
set "HSGF_ISO={quoted(cfg.iso)}"
{files}set "HSGF_SAVES={quoted(cfg.workdir / 'saves')}"
if not exist "%HSGF_SAVES%" mkdir "%HSGF_SAVES%"
cd /d "{quoted(cfg.disc)}"
"{quoted(cfg.game)}" {GAME_SERIAL} > "{quoted(cfg.workdir / 'game.log')}" 2>&1
"""


def _run_env(cfg: BuildConfig) -> str:
    files = f'export HSGF_FILES="{cfg.files}"\n' if cfg.files.is_dir() else ""
    return f"""# Launch recipe generated by hsgf build ({cfg.name}).
# Run the game from the extracted disc directory: the IOP loads IRX
# modules from that directory, and HSGF_ISO is the sector-read source.
export HSGF_ISO="{cfg.iso}"
{files}export HSGF_SAVES="{cfg.workdir / 'saves'}"
mkdir -p "$HSGF_SAVES"
# On NixOS, when launching from a plain shell, also export:
# export LD_LIBRARY_PATH="/run/current-system/sw/lib${{LD_LIBRARY_PATH:+:$LD_LIBRARY_PATH}}"
cd "{cfg.disc}"
exec "{cfg.game}" {GAME_SERIAL}
"""


def run_finalize(cfg: BuildConfig, ctx: _Context) -> None:
    cfg.workdir.mkdir(parents=True, exist_ok=True)
    if cfg.windows:
        cfg.launcher.write_text(_play_bat(cfg), encoding="utf-8", newline="\r\n")
    else:
        cfg.launcher.write_text(_run_env(cfg))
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
    ctx.log(f"Launch recipe written to {cfg.launcher}")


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
            (". See the Windows section of docs/wiki/Requirements-and-Setup.md." if cfg.windows
             else ". Start the Nix development shell (nix develop) first.")
        )
    if cfg.windows:
        for path in (cfg.workdir, cfg.decomp):
            if " " in str(path):  # common in user folders; the recipe splits commands at spaces
                raise BuildError(f"The build needs a path without spaces: {path}")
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


def prepare_packages(iso: Path, packages: list[Path], workdir: Path, recomp_dir: Path) -> Path:
    """Apply packages in one pass and return the ISO to build from.

    Files for the recompiled game go to ``<workdir>/files``.
    """
    infos = [validate_package(package) for package in packages]
    extra = [info for info in infos if info.recomp_files]
    for info in extra:
        for feature in info.manifest["recomp"]["requires"]:
            source = RECOMP_FEATURES[feature][1]
            if not (recomp_dir / source).is_file():
                raise BuildError(f"{info.label} needs a build with {feature}, but {recomp_dir} has no {source}")
    result = iso
    if infos:
        check_packages(infos, identify_iso(iso))
    if changed_targets(infos):
        (workdir / "patched").mkdir(parents=True, exist_ok=True)
        result = apply_packages_to_iso(packages, iso, workdir / "patched" / "patched.iso", overwrite=True)
    folder = workdir / "files"
    _reset(folder)
    for info in extra:
        _write_extra_files(info, iso, result, folder)
    return result


def _write_extra_files(info: PackageInfo, base_iso: Path, patched_iso: Path, folder: Path) -> None:
    base, patched = inspect_iso(base_iso), inspect_iso(patched_iso)
    contents: dict[str, bytes] = {}
    for file in info.recomp_files:
        path = file["path"]
        if base.find(path):
            raise BuildError(f"{info.label}: {path} is a file of the disc and cannot be an extra file")
        if "source" not in file:
            contents[path] = info.patch_bytes[file["data"]]
        else:
            entry = base.find(file["source"])
            source = read_iso_file(base_iso, entry) if entry else b""
            if entry is None or sha256_bytes(source) != file["source_sha256"].lower():
                raise BuildError(f"{info.label}: {file['source']} is not the expected original for {path}")
            contents[path] = apply_forward_patch(source, info.patch_bytes[file["patch"]], path)
        if sha256_bytes(contents[path]) != file["sha256"].lower():
            raise BuildError(f"{info.label}: Result SHA-256 mismatch: {path}")
    # The game switches some features on by finding changed disc files in the folder too.
    for target in changed_targets([info]):
        entry = patched.find(target)
        if entry and not target.startswith("ZZBIN/"):  # program code is built in
            contents[target] = read_iso_file(patched_iso, entry)
    for path, data in contents.items():
        destination = folder.joinpath(*path.split("/"))
        destination.parent.mkdir(parents=True, exist_ok=True)
        destination.write_bytes(data)
