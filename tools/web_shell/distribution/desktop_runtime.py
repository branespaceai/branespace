#!/usr/bin/env python3
"""Prepare a disposable macOS runtime from explicit immutable inputs.

No installer scripts, project build backends, network downloads, system Python
installation, service registration or release qualification are performed here.
The explicit pinned unixODBC source input is compiled privately for pyodbc.
Optional Developer ID signing uses the operator's Keychain and Apple's timestamp service.
"""

from __future__ import annotations

import argparse
import hashlib
import json
import os
import platform
import stat
import sys
import tempfile
from itertools import chain
from pathlib import Path

ROOT = Path(__file__).resolve().parents[3]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from branespace.app.runtime.desktop.files import directory  # noqa: E402
from tools.release_foundation.bundle_io import read_regular_input  # noqa: E402
from tools.release_foundation.errors import ReleaseValidationError  # noqa: E402
from tools.release_foundation.python_wheel import inspect_locked_wheelhouse  # noqa: E402
from tools.web_shell.distribution.desktop_dependencies import (  # noqa: E402
    TLS_PROBE,
    install_dependencies,
    prepare_tls_bundle,
)
from tools.web_shell.distribution.macos_python import (  # noqa: E402
    PYTHON_SHA256,
    PYTHON_URL,
    DeveloperID,
    extract_python,
    inspect_wheel_native_images,
    private_tree,
    probe_python,
    relocate_python,
    run_step,
    sign_python_runtime,
)
from tools.web_shell.distribution.macos_wheels import prepare_native_wheels  # noqa: E402
from tools.web_shell.distribution.starter_plugins import (  # noqa: E402
    PluginSource,
    capture_starter_plugins,
)

INVENTORY_NAME = "desktop-runtime.json"


def installed_file_mode(mode: int) -> int:
    if not 0 <= mode <= 0o777 or mode & 0o022:
        raise ReleaseValidationError("unsafe file permissions in macOS preparation")
    return 0o444 | (mode & 0o200) | (0o111 if mode & 0o111 else 0)


def installed_inventory(records: dict) -> dict:
    """Keep preparation bytes, link targets and executable intent exactly bound."""
    return {
        name: {**entry, "mode": installed_file_mode(entry["mode"])}
        if isinstance(entry, dict) and type(entry.get("mode")) is int
        else entry
        for name, entry in records.items()
    }


def distribution_modes(app: Path, *, prepare: bool = False) -> None:
    """Apply modes only to the private distributable copy, or strictly check it."""
    if app.resolve(strict=True) != app or not stat.S_ISDIR(app.lstat().st_mode):
        raise ReleaseValidationError("macOS application requires a physical directory")
    for path in chain((app,), app.rglob("*")):
        info = path.lstat()
        is_link = stat.S_ISLNK(info.st_mode)
        # Darwin checks the link’s own read permission during bundle verification.
        # Native installation adopts these links into root ownership.
        if is_link or stat.S_ISDIR(info.st_mode):
            expected = 0o555 | (info.st_mode & 0o200)
        elif stat.S_ISREG(info.st_mode) and info.st_nlink == 1:
            expected = installed_file_mode(stat.S_IMODE(info.st_mode))
        else:
            raise ReleaseValidationError("unsupported entry in macOS application")
        mode = stat.S_IMODE(info.st_mode)
        if mode & 0o7000 or (not is_link and mode & 0o022):
            raise ReleaseValidationError("unsafe permissions in macOS application")
        if mode != expected:
            if not prepare:
                raise ReleaseValidationError("macOS application is inaccessible to installed users")
            path.chmod(expected, follow_symlinks=False)


def runtime_inventory(runtime: Path) -> dict[str, object]:
    """Compare relative payload bytes/modes, never timestamps or build paths."""
    private_tree(runtime)
    return inspect_runtime_inventory(runtime)


def inspect_runtime_inventory(runtime: Path) -> dict[str, object]:
    """Read an already checked tree without repairing modes or changing signed bytes."""
    records = payload_inventory(runtime)
    records.pop(INVENTORY_NAME, None)
    return records


def payload_inventory(root: Path) -> dict[str, object]:
    """Capture every relative entry in an already checked private payload tree."""
    records = {}
    for path in sorted(root.rglob("*")):
        relative = path.relative_to(root).as_posix()
        if path.is_symlink():
            records[relative] = {"link": os.readlink(path)}
        elif path.is_file():
            records[relative] = {
                "sha256": hashlib.sha256(path.read_bytes()).hexdigest(),
                "size": path.stat().st_size,
                "mode": path.stat().st_mode & 0o777,
            }
        else:
            records[relative] = {"directory": True}
    return records


def prepare_runtime(
    *,
    package: Path,
    wheelhouse: Path,
    dependency_lock: Path,
    plugin_sources: tuple[PluginSource, ...],
    output: Path,
    signing: DeveloperID | None = None,
    unixodbc_source: Path | None = None,
) -> Path:
    if sys.platform != "darwin" or platform.machine() not in {"arm64", "x86_64"}:
        raise ReleaseValidationError("prepare each macOS runtime on its matching native host")
    if not output.is_absolute() or output.exists() or output.is_symlink():
        raise ReleaseValidationError("runtime output must be a new absolute directory")
    directory(output.parent)
    if output.parent.resolve() != output.parent:
        raise ReleaseValidationError("runtime output parent must be canonical")
    if any(output.is_relative_to(path) for path in (wheelhouse, *(s.root for s in plugin_sources))):
        raise ReleaseValidationError("runtime output must be separate from its inputs")
    lock_bytes = read_regular_input(dependency_lock, label="desktop dependency lock")
    wheels = inspect_locked_wheelhouse(wheelhouse, lock_bytes)
    # Keep failure diagnostics. Only the fully verified payload is published;
    # this private sibling is disposable R&D evidence, not a release receipt.
    workspace = Path(tempfile.mkdtemp(prefix=".runtime-preparation-", dir=output.parent))
    try:
        payload = workspace / "payload"
        payload.mkdir(mode=0o700)
        starter = payload / "starter"
        starter.mkdir(mode=0o700)
        capture_starter_plugins(plugin_sources, starter)
        starter_bytes = (starter / "starter-plugins.json").read_bytes()
        runtime = payload / "runtime"
        extract_python(package, workspace=workspace, runtime=runtime)
        binaries = relocate_python(runtime, workspace=workspace)
        signed_python = (
            sign_python_runtime(runtime, signing=signing, workspace=workspace)
            if signing is not None
            else None
        )
        identity = probe_python(runtime, workspace=workspace, label="python-before-install")
        if identity["machine"] != platform.machine():
            raise ReleaseValidationError("prepared Python is not native to this build host")
        install_wheels, transformations = prepare_native_wheels(
            wheels, workspace=workspace, signing=signing, unixodbc_source=unixodbc_source
        )
        install_dependencies(
            runtime,
            workspace=workspace,
            wheels=install_wheels,
            starter_inventory=json.loads(starter_bytes),
        )
        tls = prepare_tls_bundle(runtime, wheels=install_wheels)
        wheel_images = inspect_wheel_native_images(runtime, workspace=workspace)
        original_inventory = runtime_inventory(runtime)
        relocated = workspace / "relocated payload"
        payload.rename(relocated)
        runtime = relocated / "runtime"
        probe_python(runtime, workspace=workspace, label="python-after-relocation")
        if runtime_inventory(runtime) != original_inventory:
            raise ReleaseValidationError("runtime payload changed during relocation")
        record = {
            "schema": "branespace.desktop_runtime_preparation.v1",
            "release_qualified": False,
            "architecture": identity["machine"],
            "python": {"url": PYTHON_URL, "sha256": PYTHON_SHA256, "build": identity["build"]},
            "dependency_lock_sha256": hashlib.sha256(lock_bytes).hexdigest(),
            "starter_inventory_sha256": hashlib.sha256(starter_bytes).hexdigest(),
            "packages": {
                name: {"version": wheel.version, "sha256": wheel.sha256}
                for name, wheel in sorted(wheels.items())
            },
            "installed_packages": {
                name: {"version": wheel.version, "sha256": wheel.sha256}
                for name, wheel in sorted(install_wheels.items())
            },
            "python_native_images": binaries,
            "python_signing": signed_python,
            "wheel_native_images": wheel_images,
            "wheel_transformations": transformations,
            "tls_trust": tls,
            "limitations": [
                (
                    "Runtime signing is not app/container signing, notarization or qualification."
                    if signing is not None
                    else "Ad-hoc native signatures are not Developer ID signing or notarization."
                ),
                "Clean-machine and other-architecture qualification remain pending.",
            ],
            "files": original_inventory,
        }
        report = runtime / INVENTORY_NAME
        report.write_text(json.dumps(record, indent=2, sort_keys=True) + "\n")
        report.chmod(0o600)
        trust = json.loads(
            run_step(
                [str(runtime / "bin/python3.14"), "-I", "-B", "-c", TLS_PROBE],
                workspace=workspace,
                label="bundled-tls-after-relocation",
            )
        )
        if trust["sha256"] != tls["sha256"]:
            raise ReleaseValidationError("runtime TLS probe did not use the pinned bundle")
        output.mkdir(mode=0o700)
        try:
            # A single rename publishes all the verified files under an
            # exclusively reserved output directory; existing output is refused.
            relocated.rename(output / "prepared")
        except BaseException:
            output.rmdir()
            raise
        (workspace / "progress.json").write_text('{"phase":"complete","state":"passed"}\n')
    except BaseException as error:
        (workspace / "failure.json").write_text(
            json.dumps({"error_type": type(error).__name__}) + "\n"
        )
        (workspace / "failure.json").chmod(0o600)
        raise ReleaseValidationError(
            f"runtime preparation failed; private diagnostics: {workspace}"
        ) from error
    return output / "prepared/runtime"


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--python-installer", type=Path, required=True)
    parser.add_argument("--wheelhouse", type=Path, required=True)
    parser.add_argument("--dependency-lock", type=Path, required=True)
    parser.add_argument(
        "--unixodbc-source",
        type=Path,
        required=True,
        help="Exact unixODBC 2.3.14 source archive for the bundled SQL Server Python driver.",
    )
    parser.add_argument("--output", type=Path, required=True)
    parser.add_argument(
        "--signing-identity", help="Exact Developer ID certificate SHA-1 in Keychain."
    )
    parser.add_argument(
        "--signing-team-id", help="Expected Apple team; required with signing identity."
    )
    parser.add_argument(
        "--plugin-source",
        nargs=3,
        action="append",
        required=True,
        metavar=("REPOSITORY", "COMMIT", "CATALOG"),
    )
    args = parser.parse_args()
    try:
        signing = (
            DeveloperID(args.signing_identity, args.signing_team_id)
            if args.signing_identity is not None or args.signing_team_id is not None
            else None
        )
        runtime = prepare_runtime(
            package=args.python_installer,
            wheelhouse=args.wheelhouse,
            dependency_lock=args.dependency_lock,
            output=args.output,
            signing=signing,
            unixodbc_source=args.unixodbc_source,
            plugin_sources=tuple(
                PluginSource(Path(root), commit, catalog)
                for root, commit, catalog in args.plugin_source
            ),
        )
    except (OSError, ValueError, ReleaseValidationError) as error:
        print(f"Runtime preparation failed: {error}", file=sys.stderr)
        return 1
    print(f"R&D runtime prepared: {runtime}")
    print(
        "App/container signing, notarization, clean-machine and release qualification remain separate."
    )
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
