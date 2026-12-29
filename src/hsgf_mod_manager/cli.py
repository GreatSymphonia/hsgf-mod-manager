"""Command-line interface for HSGF Mod Manager."""

from __future__ import annotations

import dataclasses
import json
import shutil
import sys
from pathlib import Path
from typing import Annotated

import typer

from . import __version__
from .build import (
    BuildConfig,
    BuildError,
    build_list,
    find_decomp,
    plan,
    prepare_packages,
    run_build,
)
from .discs import SYSTEM_PATH, DiscError, identify_iso
from .iso9660 import IsoError, extract_iso, inspect_iso
from .iso_writer import IsoPatchError, apply_packages_to_iso
from .package import PackageError, apply_packages_to_tree, create_package, validate_package

ERRORS = (OSError, BuildError, DiscError, IsoError, IsoPatchError, PackageError)

app = typer.Typer(
    name="hsgf",
    help="Create and apply experimental .hsgf patch packages and build personal HSGF copies.",
    no_args_is_help=True,
)
iso_app = typer.Typer(help="Inspect and stage owner-supplied ISO images.", no_args_is_help=True)
package_app = typer.Typer(help="Create and validate .hsgf packages.", no_args_is_help=True)
patch_app = typer.Typer(help="Apply .hsgf packages to staging trees.", no_args_is_help=True)
app.add_typer(iso_app, name="iso")
app.add_typer(package_app, name="package")
app.add_typer(patch_app, name="patch")


def _fail(message: str) -> None:
    typer.echo(f"Error: {message}", err=True)
    raise typer.Exit(2)


@app.callback()
def main() -> None:
    """HSGF Mod Manager."""
    if sys.platform == "win32":
        # Piped output uses the ANSI code page by default; the desktop UI reads UTF-8.
        for stream in (sys.stdout, sys.stderr):
            if not stream.isatty() and hasattr(stream, "reconfigure"):
                stream.reconfigure(encoding="utf-8")


@app.command()
def version() -> None:
    """Print the tool version."""
    typer.echo(__version__)


@iso_app.command("inspect")
def iso_inspect(image: Annotated[Path, typer.Argument(exists=True, dir_okay=False)]) -> None:
    """Read-only validation and inventory summary for an ISO."""
    try:
        identity = inspect_iso(image)
    except ERRORS as exc:
        _fail(str(exc))
    paths = {entry.path for entry in identity.files}
    try:
        disc, problem = identify_iso(image, identity), ""
    except (OSError, DiscError) as exc:
        disc, problem = None, str(exc)
    system = SYSTEM_PATH in paths
    typer.echo(f"Volume: {identity.volume_id}")
    typer.echo(f"Sectors: {identity.sector_count}")
    typer.echo(f"Files: {len(identity.files)}")
    typer.echo(f"Disc: {disc.name} [{disc.id}]" if disc else problem)
    typer.echo(f"ZZBIN/SYSTEM.BIN: {'yes' if system else 'no'}")
    if disc is None or not system:
        raise typer.Exit(1)


@iso_app.command("extract")
def iso_extract(
    image: Annotated[Path, typer.Argument(exists=True, dir_okay=False)],
    output: Annotated[Path, typer.Argument()],
) -> None:
    """Extract regular files to a new staging directory without changing the ISO."""
    if output.exists():
        _fail(f"Output already exists: {output}")
    try:
        identity = extract_iso(image, output)
    except ERRORS as exc:
        if output.exists():
            shutil.rmtree(output, ignore_errors=True)
        _fail(str(exc))
    typer.echo(f"Extracted {len(identity.files)} files to {output}")


@package_app.command("validate")
def package_validate(package: Annotated[Path, typer.Argument(exists=True, dir_okay=False)]) -> None:
    """Validate ZIP safety, manifest, payload checksums, and operation declarations."""
    try:
        info = validate_package(package)
    except ERRORS as exc:
        _fail(str(exc))
    typer.echo(f"Valid .hsgf package: {info.manifest['name']} {info.manifest['version']}")
    typer.echo(f"ID: {info.manifest['id']}")
    disc = info.manifest["disc" if info.version == 2 else "game"]
    typer.echo(f"Format version: {info.version}")
    typer.echo(f"Game serial: {disc['serial']}")
    typer.echo(f"Operations: {len(info.operations)}")
    if info.recomp_files:
        typer.echo(f"Files for the recompiled game: {len(info.recomp_files)}")


@package_app.command("create")
def package_create(
    output: Annotated[Path, typer.Option("--output", "-o", help="Output .hsgf archive")],
    base_tree: Annotated[Path, typer.Option("--base-tree", exists=True, file_okay=False)],
    modified_tree: Annotated[Path, typer.Option("--modified-tree", exists=True, file_okay=False)],
    package_id: Annotated[str, typer.Option("--id", help="Stable package identifier")],
    name: Annotated[str, typer.Option("--name")],
    version: Annotated[str, typer.Option("--version", help="Package version, e.g. 1.0.0")],
    patch_files: Annotated[list[str] | None, typer.Option("--file", help="Changed file of the same size, stored as byte ranges")]=None,
    replace_files: Annotated[list[str] | None, typer.Option("--replace", help="Whole-file replacement, any size")]=None,
    add_files: Annotated[list[str] | None, typer.Option("--add", help="Refused: new disc files are not supported")]=None,
    recomp_tree: Annotated[Path | None, typer.Option("--recomp-tree", exists=True, file_okay=False, help="Folder of extra files for the recompiled game (HSGF_FILES)")]=None,
    disc: Annotated[str | None, typer.Option("--disc", help="hsgf-usa or mng4-v200; needed only if the base tree has no boot file")]=None,
    readme: Annotated[str, typer.Option("--readme", help="Short package documentation")]= "Patch package created with HSGF Mod Manager.",
) -> None:
    """Create a package from selected files in two extracted disc trees."""
    patch_files = patch_files or []
    replace_files = replace_files or []
    add_files = add_files or []
    selected = patch_files + replace_files + add_files
    if len(set(selected)) != len(selected):
        _fail("A file may be selected only once")
    operations = {path: "patch_file" for path in patch_files}
    operations.update({path: "replace_file" for path in replace_files})
    operations.update({path: "add_file" for path in add_files})
    try:
        result = create_package(
            base_tree=base_tree,
            modified_tree=modified_tree,
            selected_paths=selected,
            operation_types=operations,
            output=output,
            package_id=package_id,
            name=name,
            version=version,
            disc=disc,
            recomp_tree=recomp_tree,
            readme=readme,
        )
    except ERRORS as exc:
        _fail(str(exc))
    typer.echo(f"Created {result}")


@patch_app.command("apply-tree")
def patch_apply_tree(
    packages: Annotated[list[Path], typer.Option("--package", exists=True, dir_okay=False, help="Repeat for more packages")],
    base_tree: Annotated[Path, typer.Option("--base-tree", exists=True, file_okay=False)],
    output_tree: Annotated[Path, typer.Option("--output-tree")],
) -> None:
    """Apply packages in one pass to a copy of an extracted tree."""
    if output_tree.exists():
        _fail(f"Output tree already exists: {output_tree}")
    try:
        shutil.copytree(base_tree, output_tree)
        changed = apply_packages_to_tree(packages, output_tree)
    except ERRORS as exc:
        shutil.rmtree(output_tree, ignore_errors=True)
        _fail(str(exc))
    typer.echo(f"Applied {len(packages)} package(s) to {output_tree}")
    for path in changed:
        typer.echo(f"  updated {path}")
    _note_recomp_files(packages)


@patch_app.command("apply-iso")
def patch_apply_iso(
    packages: Annotated[list[Path], typer.Option("--package", exists=True, dir_okay=False, help="Repeat for more packages")],
    base_iso: Annotated[Path, typer.Option("--base-iso", exists=True, dir_okay=False)],
    output_iso: Annotated[Path, typer.Option("--output-iso")],
) -> None:
    """Apply packages in one pass and write one separate patched ISO."""
    try:
        result = apply_packages_to_iso(packages, base_iso, output_iso)
    except ERRORS as exc:
        _fail(str(exc))
    typer.echo(f"Created patched ISO copy: {result}")
    _note_recomp_files(packages)


def _note_recomp_files(packages: list[Path]) -> None:
    if any(validate_package(package).recomp_files for package in packages):
        typer.echo("Files for the recompiled game were left out; only 'hsgf build' uses them")


@app.command("build")
def build(
    iso: Annotated[Path, typer.Argument(exists=True, dir_okay=False, help="Base ISO to build from")],
    packages: Annotated[
        list[Path] | None,
        typer.Option("--package", exists=True, dir_okay=False, help=".hsgf package to apply before the build; repeat for more"),
    ] = None,
    workdir: Annotated[Path, typer.Option("--workdir", help="Build workspace root (default work/build)")]= Path("work/build"),
    name: Annotated[str, typer.Option("--name", help="Build name; also the subdirectory")]= "hsgf",
    jobs: Annotated[int, typer.Option("--jobs", "-j", min=1)]= 4,
    decomp: Annotated[Path | None, typer.Option("--decomp", file_okay=False)]= None,
    ps2recomp_source: Annotated[
        Path | None,
        typer.Option("--ps2recomp-source", file_okay=False, help="Local PS2Recomp checkout to clone from (default: third_party submodule if present, else GitHub)"),
    ] = None,
    list_only: Annotated[bool, typer.Option("--list", help="Show the plan and marker status without building")]= False,
    force: Annotated[
        list[str] | None,
        typer.Option("--force", help="Re-run a step even if its marker is up to date"),
    ] = None,
    json_out: Annotated[bool, typer.Option("--json", help="Emit machine-readable progress lines on stdout")]= False,
) -> None:
    """Build a personal HSGF recompilation from an ISO, applying packages first."""
    packages = packages or []

    def human(message: str) -> None:
        if not json_out:
            typer.echo(message)

    try:
        decomp_dir = find_decomp(decomp)
        build_root = workdir.resolve() / name
        source = ps2recomp_source
        if source is None:
            candidate = decomp_dir.parent.parent / "third_party" / "PS2Recomp"
            if candidate.is_dir() and (candidate / "CMakeLists.txt").is_file():
                source = candidate
        config = BuildConfig(
            iso=iso.resolve(),
            decomp=decomp_dir,
            workdir=build_root,
            name=name,
            jobs=jobs,
            ps2recomp_source=source,
            packages=tuple(packages),
        )
        if list_only:
            typer.echo(build_list(config))
            return
        patched = prepare_packages(config.iso, packages, build_root, config.recomp_dir)
        if patched != config.iso:
            config = dataclasses.replace(config, iso=patched)
            human(f"Patched ISO ready: {patched}")
        if json_out:
            build_root.mkdir(parents=True, exist_ok=True)
            child_log = config.log_path.open("a", encoding="utf-8")

            def log(message: str) -> None:
                child_log.write(message + "\n")
                child_log.flush()
        else:
            child_log = None

            def log(message: str) -> None:
                typer.echo(message)
        try:
            if json_out:
                typer.echo(json.dumps({"type": "build-start", "name": name, "iso": str(config.iso),
                                       "workdir": str(config.workdir), "steps": [s.id for s in plan(config)]}))
            run_build(
                config,
                log=log,
                child_log=child_log,
                force=set(force) if force else None,
                on_step=(lambda step_id, status: typer.echo(json.dumps(
                    {"type": "step", "step": step_id, "status": status}
                ))) if json_out else None,
            )
        finally:
            if child_log is not None:
                child_log.close()
    except ERRORS as exc:
        if json_out:
            typer.echo(json.dumps({"type": "build-error", "message": str(exc)}))
        _fail(str(exc))
    if json_out:
        typer.echo(json.dumps({"type": "build-done", "name": name, "game": str(config.game),
                               "disc": str(config.disc), "recipe": str(config.launcher)}))
    human("")
    human(f"Build finished: {config.game}")
    hint = "double-click it or run it" if config.windows else "source it or read the command"
    human(f"Launch with: {config.launcher} ({hint})")
    human(f"Full log   : {config.log_path}")


if __name__ == "__main__":
    app()
