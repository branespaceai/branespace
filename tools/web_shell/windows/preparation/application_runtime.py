"""Compose the native Windows runtime, starter catalog and desktop entry.

All inputs are selected locally and pinned before execution. This offline R&D
builder creates no instance, service registration, signature or release evidence.
Authenticated release files and installed application verification follow this
preparation; the output alone is not an installable release.
"""

from __future__ import annotations

import argparse
import hashlib
import json
import re
from contextlib import suppress
from pathlib import Path

from branespace.app.runtime.desktop.files import json_bytes, write_bytes
from branespace.bootstrap.windows.custody import create_private_directory, private_directory
from tools.release_foundation.bundle_io import read_regular_input
from tools.release_foundation.errors import ReleaseValidationError
from tools.web_shell.distribution.desktop_dependencies import TLS_PROBE
from tools.web_shell.windows.preparation import (
    commands,
    dependencies,
    desktop_entry,
    python_input,
    python_runtime,
    starter,
    tree,
    wheels,
)

_PROBE = r"""
import importlib,importlib.metadata,json,platform,sys,sysconfig
from pathlib import Path
from branespace.app.runtime.desktop.catalog import catalog_roots,starter_plugin_ids
from branespace.app.runtime.desktop.selection import runtime_path
resources=Path(sys.argv[1]);runtime=resources/'runtime'
assert sys.platform=='win32' and sysconfig.get_platform()==sys.argv[2]
assert platform.python_version()=='3.14.8' and sys.flags.isolated
assert runtime_path(sys.executable)==runtime/'python.exe'
assert runtime_path(sys.prefix)==runtime and sys.prefix==sys.base_prefix
for name in ('fastapi','uvicorn','pydantic','PIL.Image','numpy','usearch.index',
             'cryptography.hazmat.bindings._rust','authlib','httpx2','joserfc','tuf',
             'psycopg','oracledb','pymysql','pyodbc','tkinter',
             'branespace.kernel.domain.agents.sequential.computer.sequential_computer_execution_authority'):
    importlib.import_module(name)
if sys.argv[2]=='win-arm64':
    from psycopg import pq
    assert pq.__impl__=='binary' and pq.version()>0
import tkinter,oracledb,sqlite3,numpy
from usearch.index import Index
index=Index(ndim=3,metric='cos',dtype='f32')
vector=numpy.array([1.,0.,0.],dtype=numpy.float32)
index.add(42,vector)
match=index.search(vector,1)[0]
assert match.key==42 and match.distance<=0.001
assert tkinter.Tcl().eval('expr {6 * 7}')=='42' and oracledb.is_thin_mode()
with sqlite3.connect(':memory:') as db:
    assert db.execute('select 42').fetchone()==(42,)
assert catalog_roots(resources)==(resources/'plugins',)
for module in tuple(sys.modules.values()):
    origin=getattr(module,'__file__',None)
    if origin and not origin.startswith('<'):
        assert runtime_path(origin).is_relative_to(runtime),origin
packages={d.metadata['Name'].lower().replace('_','-'):d.version
          for d in importlib.metadata.distributions()}
print(json.dumps({'packages':packages,'starter_plugins':sorted(starter_plugin_ids()),
    'module_origins_inside_runtime':True,'isolated':True,'ann_search_passed':True}))
"""


def capture_launchers(
    images: dict[str, tuple[Path, str]], *, architecture: str = "x86_64"
) -> dict[str, bytes]:
    target = python_input.python_target(architecture)
    if set(images) != {"Branespace.exe", "BranespaceService.exe"}:
        raise ReleaseValidationError("Both explicitly pinned Windows launchers are required")
    captured = {}
    for name, (path, digest) in images.items():
        if re.fullmatch(r"[0-9a-f]{64}", digest) is None:
            raise ReleaseValidationError("Windows launcher pin is malformed")
        raw = read_regular_input(path, label="prepared Windows launcher")
        if not 0 < len(raw) <= 4 * 1024 * 1024 or not raw.startswith(b"MZ"):
            raise ReleaseValidationError("Prepared Windows launcher is not a bounded native image")
        if hashlib.sha256(raw).hexdigest() != digest:
            raise ReleaseValidationError("Prepared Windows launcher differs from its explicit pin")
        python_input.require_pe_image(raw, machine=target.machine, executable=True)
        captured[name] = raw
    return captured


def _fresh_paths(workspace: Path, output: Path, sources: tuple[Path, ...]) -> None:
    for path in (workspace, output):
        if (
            not path.is_absolute()
            or path.parent.resolve(strict=True) != path.parent
            or path.exists()
            or path.is_symlink()
            or any(source.is_relative_to(path) or path.is_relative_to(source) for source in sources)
        ):
            raise ReleaseValidationError("Application preparation requires fresh separate paths")
    if workspace.is_relative_to(output) or output.is_relative_to(workspace):
        raise ReleaseValidationError("Application output and workspace must be separate")
    if workspace.drive != output.drive:
        raise ReleaseValidationError("Application publication requires the same local volume")


def _probe(application: Path, workspace: Path, label: str, abi: str) -> tuple[dict, dict]:
    # The product launchers use this same spelling; no LongPathsEnabled setting is needed.
    interpreter = "\\\\?\\" + str(application / "runtime/python.exe")
    result = json.loads(
        commands.run_step(
            [interpreter, "-I", "-B", "-c", _PROBE, str(application), abi],
            workspace=workspace,
            label=label,
            timeout=60,
        )
    )
    trust = json.loads(
        commands.run_step(
            [interpreter, "-I", "-B", "-c", TLS_PROBE],
            workspace=workspace,
            label="tls-" + label,
            timeout=30,
        )
    )
    return result, trust


def prepare_runtime(
    *,
    python_archive: Path,
    wheelhouse: Path,
    dependency_lock: Path,
    starter_archive: Path,
    expected_starter_sha256: str,
    launchers: dict[str, tuple[Path, str]],
    workspace: Path,
    output: Path,
    architecture: str = "x86_64",
) -> dict:
    target = python_runtime.require_native_target(architecture)
    _fresh_paths(
        workspace,
        output,
        (
            python_archive,
            wheelhouse,
            dependency_lock,
            starter_archive,
            *(path for path, _ in launchers.values()),
        ),
    )
    lock = read_regular_input(dependency_lock, label="Windows dependency lock")
    captured = wheels.capture_wheels(wheelhouse, lock)
    starter_files, starter_inventory = starter.read_starter(
        starter_archive, expected_starter_sha256
    )
    images = capture_launchers(launchers, architecture=architecture)
    create_private_directory(workspace)
    try:
        application = workspace / "application"
        tree.write_tree(application, starter_files)
        runtime = python_runtime.prepare_runtime(
            archive=python_archive, output=workspace / "python-base", architecture=architecture
        )
        runtime.rename(application / "runtime")
        runtime = application / "runtime"
        packages = dependencies.install_dependencies(
            runtime,
            workspace=workspace / "dependencies",
            wheels=captured,
            starter_inventory=starter_inventory,
        )
        trust = dependencies.prepare_tls(runtime, wheels=captured)
        tree.write_tree(application / "bin", images)
        desktop = desktop_entry.prepare_desktop(application)
        files = python_runtime.runtime_inventory(runtime)
        record = {
            "schema": "branespace.desktop_runtime_preparation.v1",
            "release_qualified": False,
            "publication_eligible": False,
            "architecture": architecture,
            "python_archive_sha256": target.sha256,
            "dependency_lock_sha256": hashlib.sha256(lock).hexdigest(),
            "starter_archive_sha256": expected_starter_sha256,
            "starter_inventory_sha256": hashlib.sha256(
                starter_files[starter.INVENTORY]
            ).hexdigest(),
            "packages": packages,
            "tls_trust": trust,
            "desktop": desktop,
            "launchers": tree.inventory(images),
            "files": files,
        }
        with private_directory(runtime) as parent:
            tree.write_file(
                parent.api,
                parent.handle,
                "desktop-runtime.json",
                (json.dumps(record, sort_keys=True) + "\n").encode(),
            )
        before = tree.inventory(tree.read_tree(application))
        probes = []
        for label in ("assembled", "relocated"):
            if label == "relocated":
                moved = workspace / "relocated application with spaces"
                application.rename(moved)
                application = moved
            probe, tls = _probe(application, workspace, label, target.abi)
            if probe["packages"] != {name: wheel.version for name, wheel in captured.items()}:
                raise ReleaseValidationError("Prepared application package closure differs")
            if set(probe["starter_plugins"]) != set(starter_inventory["plugins"]):
                raise ReleaseValidationError("Prepared application starter catalog differs")
            if tls["sha256"] != trust["sha256"]:
                raise ReleaseValidationError("Prepared application TLS trust differs")
            probes.append({"runtime": probe, "tls": tls})
        if tree.inventory(tree.read_tree(application)) != before:
            raise ReleaseValidationError("Prepared application changed during verification")
        write_bytes(
            application / "application-preparation.json",
            json_bytes(
                {
                    "qualified": False,
                    "probes": probes,
                    "relocation_unchanged": True,
                    "release_inputs_attached": False,
                    "instance_created": False,
                }
            ),
        )
        application.rename(output)  # Windows refuses an existing destination.
        return record
    except BaseException as error:
        with suppress(Exception):
            write_bytes(
                workspace / "failure.json",
                json_bytes(
                    {
                        "qualified": False,
                        "error_type": type(error).__name__,
                        "files_retained": True,
                    }
                ),
            )
        raise


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--architecture", choices=("x86_64", "arm64"), default="x86_64")
    for name in (
        "python-archive",
        "wheelhouse",
        "dependency-lock",
        "starter-archive",
        "service-launcher",
        "desktop-launcher",
        "workspace",
        "output",
    ):
        parser.add_argument("--" + name, type=Path, required=True)
    for name in ("expected-starter-sha256", "service-launcher-sha256", "desktop-launcher-sha256"):
        parser.add_argument("--" + name, required=True)
    args = parser.parse_args()
    try:
        record = prepare_runtime(
            python_archive=args.python_archive,
            wheelhouse=args.wheelhouse,
            dependency_lock=args.dependency_lock,
            starter_archive=args.starter_archive,
            expected_starter_sha256=args.expected_starter_sha256,
            launchers={
                "Branespace.exe": (args.desktop_launcher, args.desktop_launcher_sha256),
                "BranespaceService.exe": (args.service_launcher, args.service_launcher_sha256),
            },
            workspace=args.workspace,
            output=args.output,
            architecture=args.architecture,
        )
    except (OSError, RuntimeError, ValueError) as error:
        parser.exit(1, f"Windows application preparation failed: {error}\n")
    print(
        json.dumps(
            {"qualified": False, "prepared": str(args.output), "packages": len(record["packages"])}
        )
    )
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
