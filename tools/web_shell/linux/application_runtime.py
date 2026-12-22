"""Assemble a disposable Linux application runtime from exact prepared inputs.

The explicit Python preparation-record digest authenticates the caller's local
base selection. Wheel bytes and starter Git inputs remain independently pinned.
This command performs no downloads, instance setup, service registration or
release qualification. Native wheels must already have been prepared on their
matching ABI builder; their derived hashes belong in the supplied wheel lock.
Pinned Tcl/Tk source inputs rebuild Tk with Xft; the recorded native font
libraries and installed fonts remain explicit desktop OS prerequisites.
"""

from __future__ import annotations

import argparse
import hashlib
import json
import platform
import re
import shutil
from pathlib import Path

from branespace.kernel.domain.substrate.json_values import json_object_without_duplicate_keys
from tools.release_foundation.bundle_io import read_regular_input, write_file
from tools.release_foundation.errors import ReleaseValidationError
from tools.release_foundation.python_wheel import inspect_locked_wheelhouse
from tools.web_shell.distribution.desktop_dependencies import (
    TLS_PROBE,
    install_dependencies,
    prepare_tls_bundle,
)
from tools.web_shell.distribution.starter_plugins import PluginSource, capture_starter_plugins
from tools.web_shell.linux import desktop_entry, launcher, native, python_input, tk_runtime
from tools.web_shell.linux.python_archive import runtime_inventory
from tools.web_shell.native.commands import run_step
from tools.web_shell.native.runtime_files import private_tree

_SYSTEM_LIBRARIES = {
    "libc.so.6",
    "libdl.so.2",
    "libpthread.so.0",
    "libm.so.6",
    "librt.so.1",
    "libutil.so.1",
    "libgcc_s.so.1",
    "libstdc++.so.6",
    "libz.so.1",
    "libresolv.so.2",
} | tk_runtime.SYSTEM_LIBRARIES
_PROBE = r"""
import importlib,importlib.metadata,json,platform,sys
from pathlib import Path
root = Path(sys.argv[1])
assert platform.python_version() == '3.14.8' and platform.machine() == sys.argv[2]
assert Path(sys.prefix) == root and sys.prefix == sys.base_prefix
assert all(Path(p).is_relative_to(root) for p in sys.path)
for name in ('fastapi','uvicorn','pydantic','cryptography.hazmat.bindings._rust',
             'PIL.Image','numpy','usearch.index','authlib','httpx2','joserfc',
             'tuf','psycopg','oracledb','pymysql','pyodbc','tkinter'):
    importlib.import_module(name)
import pyodbc,oracledb,sqlite3,tkinter,numpy
from usearch.index import Index
index=Index(ndim=3,metric='cos',dtype='f32')
vector=numpy.array([1.,0.,0.],dtype=numpy.float32)
index.add(42,vector)
match=index.search(vector,1)[0]
assert match.key==42 and match.distance<=0.001
drivers = pyodbc.drivers()
assert oracledb.is_thin_mode()
assert tkinter.Tcl().eval('expr {6 * 7}') == '42'
with sqlite3.connect(':memory:') as db:
    assert db.execute('select 42').fetchone() == (42,)
maps = Path('/proc/self/maps').read_text().splitlines()
odbc = {line.split(maxsplit=5)[-1] for line in maps if '/libodbc.' in line}
assert odbc == {str(root / 'lib/python3.14/site-packages/pyodbc.libs/libodbc.so.2')}
print(json.dumps({'python':platform.python_version(),'prefix':sys.prefix,
    'packages':{d.metadata['Name'].lower().replace('_','-'):d.version
                for d in importlib.metadata.distributions()},'odbc_manager':next(iter(odbc)),
    'odbc_drivers':drivers,'architecture':platform.machine(),'ann_search_passed':True}))
"""


NOTICE_VERSIONS = {
    "cryptography": "46.0.7",
    "numkong": "7.8.7",
    "numpy": "2.5.2",
    "pillow": "12.3.0",
    "psycopg-binary": "3.3.6",
    "pydantic-core": "2.46.4",
    "pyodbc": "5.3.0",
}


def native_notices(versions: dict[str, str]) -> bytes:
    path = Path(__file__).resolve().parents[3] / "docs/release/licenses/Linux.txt"
    raw = read_regular_input(path, label="Linux native notices")
    if not NOTICE_VERSIONS.items() <= versions.items() or hashlib.sha256(raw).hexdigest() != (
        "69c6787e9bee24bf0b43ea68e4b77fefa5c639ccc8edcf3fa10655321ab19390"
    ):
        raise ReleaseValidationError("Linux native dependency notices require review")
    return raw


def _write_json(path: Path, value: object) -> None:
    path.write_text(json.dumps(value, indent=2, sort_keys=True) + "\n")
    path.chmod(0o600)


def copy_python_base(
    base: Path, expected_digest: str, payload: Path, *, architecture: str = "aarch64"
) -> dict:
    target = python_input.input_for_architecture(architecture)
    native.private_directory(base)
    native.private_directory(base / "runtime")
    native.private_directory(base / "provenance")
    raw = read_regular_input(base / "preparation.json", label="Python preparation record")
    if hashlib.sha256(raw).hexdigest() != expected_digest:
        raise ReleaseValidationError("Python preparation record differs from its explicit digest")
    try:
        record = json.loads(raw, object_pairs_hook=json_object_without_duplicate_keys)
    except (ValueError, UnicodeError) as error:
        raise ReleaseValidationError("Python preparation record is malformed") from error
    if (
        not isinstance(record, dict)
        or record.get("release_qualified") is not False
        or not isinstance(record.get("source"), dict)
        or record.get("architecture") != architecture
        or record.get("source", {}).get("sha256") != target.source_sha256
        or not isinstance(record.get("input_blockers"), list)
        or record.get("files") != runtime_inventory(base / "runtime")
        or record.get("provenance_files") != runtime_inventory(base / "provenance")
    ):
        raise ReleaseValidationError("Python base differs from its captured runtime or provenance")
    for directory in ("runtime", "provenance"):
        shutil.copytree(base / directory, payload / directory, symlinks=True)
        if (
            runtime_inventory(payload / directory)
            != record["files" if directory == "runtime" else "provenance_files"]
        ):
            raise ReleaseValidationError("Python base changed while being copied")
    write_file(payload, "python-base-preparation.json", raw)
    return record


def inspect_native_runtime(
    runtime: Path, workspace: Path, *, label_prefix: str = "runtime", architecture: str = "aarch64"
) -> dict[str, dict]:
    """Measure dependencies of every installed image; do not infer an OS range."""
    selected = python_input.input_for_architecture(architecture)
    system_libraries = _SYSTEM_LIBRARIES | (
        {"ld-linux-x86-64.so.2", "libmvec.so.1"}
        if architecture == "x86_64"
        else {"ld-linux-aarch64.so.1"}
    )
    images = {}
    for path in sorted(runtime.rglob("*")):
        if path.is_symlink() or not path.is_file():
            continue
        with path.open("rb") as stream:
            if stream.read(4) != b"\x7fELF":
                continue
        label = f"{label_prefix}-native-{len(images)}"
        facts = native.inspect_elf(
            path,
            workspace=workspace,
            label=label,
            expected_machine=selected.elf_machine,
            expected_type=2
            if architecture == "x86_64" and path == runtime / "bin/python3.14"
            else 3,
        )
        search_entries = [entry for paths in facts["search_paths"] for entry in paths.split(":")]
        search_entries.extend(name for name in facts["needed"] if "/" in name)
        for search in search_entries:
            if not (search == "$ORIGIN" or search.startswith("$ORIGIN/")):
                raise ReleaseValidationError("runtime has a nonrelative native search path")
            target = (
                path.parent / search.removeprefix("$ORIGIN/")
                if search != "$ORIGIN"
                else path.parent
            )
            if not target.resolve(strict=True).is_relative_to(runtime):
                raise ReleaseValidationError("runtime native search path escapes its payload")
        if "GLIBC_PRIVATE" in facts["versions"]:
            raise ReleaseValidationError("runtime uses a private glibc interface")
        versions = [
            tuple(map(int, v[6:].split(".")))
            for v in facts["versions"]
            if re.fullmatch(r"GLIBC_[0-9.]+", v)
        ]
        if versions and max(versions) > (2, 28):
            raise ReleaseValidationError("runtime exceeds the examined glibc 2.28 requirements")
        output = native.run(
            ["/usr/bin/ldd", str(path)], workspace=workspace, label=label + "-loads"
        ).decode()
        if "not found" in output:
            raise ReleaseValidationError("runtime has an unresolved native dependency")
        resolved = dict(re.findall(r"^\s*(\S+) => (/.*?) \(0x[0-9a-f]+\)", output, re.MULTILINE))
        for filename in re.findall(r"^\s*(/.*?) \(0x[0-9a-f]+\)", output, re.MULTILINE):
            resolved[Path(filename).name] = filename
        if any(Path(name).name not in resolved for name in facts["needed"]):
            raise ReleaseValidationError("runtime dependency resolution is incomplete")
        for name, filename in resolved.items():
            target = Path(filename).resolve(strict=True)
            if not target.is_relative_to(runtime) and (
                name not in system_libraries
                or not any(
                    target.is_relative_to(root)
                    for root in map(Path, ("/lib", "/lib64", "/usr/lib", "/usr/lib64"))
                )
            ):
                raise ReleaseValidationError("runtime depends on an unbundled non-system library")
        facts["resolved_libraries"] = resolved
        images[path.relative_to(runtime).as_posix()] = facts
    if not images:
        raise ReleaseValidationError("runtime has no native interpreter")
    return images


def prepare_runtime(
    *,
    python_base: Path,
    expected_python_preparation_sha256: str,
    wheelhouse: Path,
    dependency_lock: Path,
    plugin_sources: tuple[PluginSource, ...],
    tcl_source: Path,
    tk_source: Path,
    workspace: Path,
    output: Path,
    architecture: str = "aarch64",
) -> dict:
    python_input.input_for_architecture(architecture)
    if (
        platform.system() != "Linux"
        or platform.machine() != architecture
        or platform.libc_ver()[0] != "glibc"
    ):
        raise ReleaseValidationError(
            "Prepare this application runtime on its selected architecture of glibc Linux"
        )
    for path in (workspace, output):
        if (
            not path.is_absolute()
            or path.parent.resolve(strict=True) != path.parent
            or path.exists()
            or path.is_symlink()
        ):
            raise ReleaseValidationError("Application preparation needs fresh canonical paths")
        if any(
            path.is_relative_to(root)
            for root in (python_base, wheelhouse, *(s.root for s in plugin_sources))
        ):
            raise ReleaseValidationError("Application preparation must stay outside its inputs")
    if output.is_relative_to(workspace) or workspace.is_relative_to(output):
        raise ReleaseValidationError("Application workspace and output must be separate")
    lock = read_regular_input(dependency_lock, label="Linux application wheel lock")
    wheels = inspect_locked_wheelhouse(wheelhouse, lock)
    versions = {name: wheel.version for name, wheel in wheels.items()}
    notices = native_notices(versions)
    workspace.mkdir(mode=0o700)
    payload = workspace / "payload"
    payload.mkdir(mode=0o700)
    try:
        base_record = copy_python_base(
            python_base, expected_python_preparation_sha256, payload, architecture=architecture
        )
        write_file(payload / "provenance", "Linux.txt", notices)
        starter = payload / "starter"
        starter.mkdir(mode=0o700)
        capture_starter_plugins(plugin_sources, starter)
        starter_bytes = (starter / "starter-plugins.json").read_bytes()
        runtime = payload / "runtime"
        font_renderer = tk_runtime.install_tk(
            runtime,
            tcl_source=tcl_source,
            tk_source=tk_source,
            workspace=workspace,
            provenance=payload / "provenance",
            architecture=architecture,
        )
        # Discard only this copied base's bundled pip and README. The selected
        # application wheel closure supplies every site-packages payload anew.
        site = runtime / "lib/python3.14/site-packages"
        if site.is_symlink() or site.resolve(strict=True) != site:
            raise ReleaseValidationError("Python base site-packages is not a private directory")
        shutil.rmtree(site)
        site.mkdir(mode=0o700)
        install_dependencies(
            runtime, workspace=workspace, wheels=wheels, starter_inventory=json.loads(starter_bytes)
        )
        tls = prepare_tls_bundle(runtime, wheels=wheels)
        launcher.install_launcher(payload, workspace=workspace)
        desktop_files = desktop_entry.install_desktop(payload)
        command_files = runtime_inventory(payload / "bin")
        native_images = inspect_native_runtime(runtime, workspace, architecture=architecture)
        command_images = inspect_native_runtime(
            payload / "bin", workspace, label_prefix="command", architecture=architecture
        )
        private_tree(runtime)
        files = runtime_inventory(runtime)
        record = {
            "schema": "branespace.desktop_runtime_preparation.v1",
            "release_qualified": False,
            "publication_eligible": False,
            "license_policy_approved": False,
            "architecture": architecture,
            "python_preparation_sha256": expected_python_preparation_sha256,
            "input_blockers": base_record["input_blockers"],
            "dependency_lock_sha256": hashlib.sha256(lock).hexdigest(),
            "starter_inventory_sha256": hashlib.sha256(starter_bytes).hexdigest(),
            "packages": {
                name: {"version": w.version, "sha256": w.sha256}
                for name, w in sorted(wheels.items())
            },
            "wheel_native_images": native_images,
            "command_native_images": command_images,
            "observed_system_libraries": sorted(
                {
                    name
                    for image in (*native_images.values(), *command_images.values())
                    for name, filename in image["resolved_libraries"].items()
                    if not Path(filename).resolve(strict=True).is_relative_to(runtime)
                }
            ),
            "tls_trust": tls,
            "command_files": command_files,
            "desktop_files": desktop_files,
            "font_renderer": font_renderer,
            "provenance_files": runtime_inventory(payload / "provenance"),
            "files": files,
            "limits": [
                "No desktop login, OS-range qualification or database connection was exercised.",
                "System zlib and the recorded libc/C++ libraries remain installer prerequisites.",
                "Native commands require Linux /proc/self/exe and the recorded libc libraries.",
                "The desktop window requires X11, the recorded Xft/fontconfig library closure and installed fonts.",
                "Actual graphical login, font selection and display scaling need independent native checks.",
            ],
        }
        _write_json(runtime / "desktop-runtime.json", record)
        probes = []
        for label in ("before-relocation", "after-relocation"):
            if label == "after-relocation":
                moved = workspace / "relocated payload"
                payload.rename(moved)
                payload, runtime = moved, moved / "runtime"
            run_step(
                [str(runtime / "bin/python3.14"), "-I", "-B", "-c", TLS_PROBE],
                workspace=workspace,
                label="tls-" + label,
            )
            probe = json.loads(
                run_step(
                    [
                        str(runtime / "bin/python3.14"),
                        "-I",
                        "-B",
                        "-c",
                        _PROBE,
                        str(runtime),
                        architecture,
                    ],
                    workspace=workspace,
                    label=label,
                )
            )
            if probe["packages"] != versions:
                raise ReleaseValidationError("Runtime probe found a different package closure")
            launcher.probe_launcher(
                payload, workspace=workspace, label=label, version=wheels["branespace"].version
            )
            probes.append(probe)
        current = runtime_inventory(runtime)
        current.pop("desktop-runtime.json")
        if current != files:
            raise ReleaseValidationError("Application runtime changed during relocation probes")
        if runtime_inventory(payload / "bin") != command_files:
            raise ReleaseValidationError("Linux command launcher changed during relocation probes")
        _write_json(payload / "application-preparation.json", {"runtime": record, "probes": probes})
        output.mkdir(mode=0o700)  # Exclusive publication; never replace an existing result.
        for path in payload.iterdir():
            path.rename(output / path.name)
        return record
    except BaseException as error:
        _write_json(workspace / "failure.json", {"error_type": type(error).__name__})
        raise


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--architecture", choices=python_input.ARCHITECTURES, default="aarch64")
    for name in (
        "python-base",
        "wheelhouse",
        "dependency-lock",
        "tcl-source",
        "tk-source",
        "workspace",
        "output",
    ):
        parser.add_argument("--" + name, type=Path, required=True)
    parser.add_argument("--expected-python-preparation-sha256", required=True)
    parser.add_argument("--plugin-source", nargs=3, action="append", required=True)
    args = parser.parse_args()
    try:
        report = prepare_runtime(
            python_base=args.python_base,
            architecture=args.architecture,
            expected_python_preparation_sha256=args.expected_python_preparation_sha256,
            wheelhouse=args.wheelhouse,
            dependency_lock=args.dependency_lock,
            tcl_source=args.tcl_source,
            tk_source=args.tk_source,
            plugin_sources=tuple(
                PluginSource(Path(root), commit, catalog)
                for root, commit, catalog in args.plugin_source
            ),
            workspace=args.workspace,
            output=args.output,
        )
    except (ReleaseValidationError, OSError) as error:
        parser.exit(1, f"Application preparation failed: {error}\n")
    print(
        json.dumps(
            {
                "prepared": str(args.output),
                "packages": len(report["packages"]),
                "release_qualified": False,
            }
        )
    )
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
