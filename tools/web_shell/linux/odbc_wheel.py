"""Prepare the examined Linux pyodbc wheel with a private unixODBC manager.

Run in a disposable native Linux builder with gcc, g++, make, GNU readelf,
patchelf and ps installed. Inputs are local and exact; no download or host installation
occurs. The derived wheel is preparation material, never release qualification.
"""

from __future__ import annotations

import argparse
import hashlib
import io
import json
import platform
import shutil
import zipfile
from dataclasses import dataclass
from pathlib import Path

from tools.release_foundation.bundle_io import read_regular_input
from tools.release_foundation.errors import ReleaseValidationError
from tools.release_foundation.python_wheel import LockedWheel, locked_wheel_scripts
from tools.web_shell.linux import native
from tools.web_shell.native.unixodbc import (
    UNIXODBC_SHA256,
    UNIXODBC_URL,
    UNIXODBC_VERSION,
    extract_unixodbc_source,
    source_notice_payloads,
)
from tools.web_shell.native.wheels import derive_wheel

WHEEL_FILENAME = (
    "pyodbc-5.3.0-cp314-cp314-manylinux2014_aarch64."
    "manylinux_2_17_aarch64.manylinux_2_28_aarch64.whl"
)
WHEEL_SHA256 = "cf18797a12e70474e1b7f5027deeeccea816372497e3ff2d46b15bec2d18a0cc"
EXTENSION = "pyodbc.cpython-314-aarch64-linux-gnu.so"
X86_64_WHEEL_FILENAME = (
    "pyodbc-5.3.0-cp314-cp314-manylinux2014_x86_64.manylinux_2_17_x86_64.manylinux_2_28_x86_64.whl"
)
X86_64_WHEEL_SHA256 = "08b2439500e212625471d32f8fde418075a5ddec556e095e5a4ba56d61df2dc6"
X86_64_EXTENSION = "pyodbc.cpython-314-x86_64-linux-gnu.so"
ARCHITECTURES = ("aarch64", "x86_64")
LIBRARY = "pyodbc.libs/libodbc.so.2"
DIST_INFO = "pyodbc-5.3.0.dist-info"
RPATH = "$ORIGIN/pyodbc.libs"
_COMMON_CONFIGURE_OPTIONS = (
    "--prefix=/branespace-native",
    "--sysconfdir=/etc",
    "--with-included-ltdl",
    "--disable-static",
    "--disable-readline",
    "--disable-drivers",
    "--disable-gui",
    "CC=/usr/bin/gcc",
    "CXX=/usr/bin/g++",
)
CONFIGURE_OPTIONS = _COMMON_CONFIGURE_OPTIONS + (
    "CFLAGS=-O2 -march=armv8-a",
    "CXXFLAGS=-O2 -march=armv8-a",
)
_MANAGER_NEEDED = {"libdl.so.2", "libpthread.so.0", "libc.so.6"}
_EXTENSION_NEEDED = {
    "libodbc.so.2",
    "libstdc++.so.6",
    "libm.so.6",
    "libgcc_s.so.1",
    "libpthread.so.0",
    "libc.so.6",
}
_EXTENSION_VERSIONS = {"CXXABI_1.3", "GCC_3.0", "GLIBC_2.17"}


@dataclass(frozen=True)
class ODBCInputTarget:
    architecture: str
    filename: str
    sha256: str
    extension: str
    elf_machine: int
    consumer_versions: frozenset[str]
    manager_versions: frozenset[str]
    configure_options: tuple[str, ...]


def input_for_architecture(architecture: str) -> ODBCInputTarget:
    """Select examined native bytes and ABI; a filename cannot select its own policy."""
    if architecture == "aarch64":
        return ODBCInputTarget(
            architecture,
            WHEEL_FILENAME,
            WHEEL_SHA256,
            EXTENSION,
            183,
            frozenset(_EXTENSION_VERSIONS),
            frozenset({"GLIBC_2.17"}),
            CONFIGURE_OPTIONS,
        )
    if architecture == "x86_64":
        return ODBCInputTarget(
            architecture,
            X86_64_WHEEL_FILENAME,
            X86_64_WHEEL_SHA256,
            X86_64_EXTENSION,
            62,
            frozenset({"CXXABI_1.3", "GCC_3.0", "GLIBC_2.2.5", "GLIBC_2.14"}),
            frozenset({"GLIBC_2.3", "GLIBC_2.3.2", "GLIBC_2.2.5", "GLIBC_2.17", "GLIBC_2.14"}),
            _COMMON_CONFIGURE_OPTIONS
            + (
                "CFLAGS=-O2 -march=x86-64 -mtune=generic",
                "CXXFLAGS=-O2 -march=x86-64 -mtune=generic",
            ),
        )
    raise ReleaseValidationError("Linux pyodbc input architecture is not supported")


def _digest(contents: bytes) -> str:
    return hashlib.sha256(contents).hexdigest()


def _require_extension(
    facts: dict[str, object], *, target: ODBCInputTarget, relocated: bool
) -> None:
    if (
        set(facts["needed"]) != _EXTENSION_NEEDED
        or set(facts["versions"]) != target.consumer_versions
        or facts["search_paths"] != ([RPATH] if relocated else [])
        or facts["sonames"]
    ):
        raise ReleaseValidationError("pyodbc native requirements differ from the reviewed input")


def prepare_pyodbc(
    wheel: LockedWheel, *, unixodbc_source: Path, workspace: Path, architecture: str = "aarch64"
) -> tuple[LockedWheel, dict[str, object]]:
    """Build and derive from exact inputs, preserving the wheel's existing ABI floor."""
    target = input_for_architecture(architecture)
    if (
        platform.system() != "Linux"
        or platform.machine() != target.architecture
        or platform.libc_ver()[0] != "glibc"
        or wheel.filename != target.filename
        or wheel.sha256 != target.sha256
        or wheel.version != "5.3.0"
    ):
        raise ReleaseValidationError(
            f"Linux pyodbc requires its reviewed native glibc/{architecture} input"
        )
    if locked_wheel_scripts(wheel):
        raise ReleaseValidationError("Linux pyodbc must not install standalone scripts")
    contents = read_regular_input(unixodbc_source, label="unixODBC source")
    if _digest(contents) != UNIXODBC_SHA256:
        raise ReleaseValidationError("unixODBC source differs from its exact upstream pin")
    native.private_directory(workspace)
    work = workspace / "linux-odbc"
    work.mkdir(mode=0o700)
    tree = work / "wheel"
    tree.mkdir(mode=0o700)
    with zipfile.ZipFile(io.BytesIO(wheel.contents)) as archive:
        archive.extractall(tree)  # Validated by the complete locked wheel/RECORD check above.
    extension = tree / target.extension
    before = native.inspect_elf(
        extension, workspace=work, label="input-extension", expected_machine=target.elf_machine
    )
    _require_extension(before, target=target, relocated=False)
    if (tree / "pyodbc.libs").exists():
        raise ReleaseValidationError("pyodbc already contains an unreviewed native directory")
    source = extract_unixodbc_source(contents, work / "source")
    build = work / "build"
    build.mkdir(mode=0o700)
    compiler = (
        native.run(["/usr/bin/gcc", "--version"], workspace=build, label="compiler")
        .decode()
        .strip()
    )
    patcher = (
        native.run(["/usr/bin/patchelf", "--version"], workspace=build, label="patcher")
        .decode()
        .strip()
    )
    reader = (
        native.run(["/usr/bin/readelf", "--version"], workspace=build, label="elf-reader")
        .decode()
        .strip()
    )
    native.run(
        [str(source / "configure"), *target.configure_options],
        workspace=build,
        label="configure",
        timeout=240,
    )
    native.run(["/usr/bin/make", "-j2"], workspace=build, label="make", timeout=240)
    built = build / "DriverManager/.libs/libodbc.so.2.0.0"
    manager = native.inspect_elf(
        built, workspace=build, label="manager", expected_machine=target.elf_machine
    )
    if (
        set(manager["needed"]) != _MANAGER_NEEDED
        or set(manager["versions"]) != target.manager_versions
        or manager["search_paths"]
        or manager["sonames"] != ["libodbc.so.2"]
    ):
        raise ReleaseValidationError(
            "unixODBC build changes the wheel's ABI or native dependencies"
        )
    (tree / "pyodbc.libs").mkdir(mode=0o700)
    shutil.copyfile(built, tree / LIBRARY)
    native.run(
        ["/usr/bin/patchelf", "--set-rpath", RPATH, str(extension)],
        workspace=work,
        label="relocate-extension",
    )
    after = native.inspect_elf(
        extension, workspace=work, label="derived-extension", expected_machine=target.elf_machine
    )
    _require_extension(after, target=target, relocated=True)
    recipe = {
        "source": {"url": UNIXODBC_URL, "sha256": UNIXODBC_SHA256, "version": UNIXODBC_VERSION},
        "architecture": target.architecture,
        "system_configuration": "/etc",
        "host": {"libc": list(platform.libc_ver()), "kernel": platform.release()},
        "compiler": compiler,
        "patcher": patcher,
        "elf_reader": reader,
        "build": {
            "configure_options": list(target.configure_options),
            "make_arguments": ["-j2"],
            "out_of_tree": True,
        },
        "built_library_sha256": manager["sha256"],
        "manager_elf": manager,
        "consumer_before": before,
        "consumer_after": after,
        "release_qualified": False,
        "license_policy_approved": False,
    }
    changes = {target.extension: extension.read_bytes(), LIBRARY: (tree / LIBRARY).read_bytes()}
    changes.update(
        source_notice_payloads(
            contents,
            source=source,
            recipe=recipe,
            metadata_bytes=(tree / DIST_INFO / "METADATA").read_bytes(),
        )
    )
    derived = derive_wheel(wheel, changes)
    return derived, {
        "mode": "R&D native wheel preparation",
        "release_qualified": False,
        "publication_eligible": False,
        "upstream_sha256": wheel.sha256,
        "derived_sha256": derived.sha256,
        "unixodbc": recipe,
        "limits": [
            "No SQL Server driver, configuration or connection is installed or created.",
            "An ABI inspection is not platform qualification or license-policy approval.",
        ],
    }


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--architecture", choices=ARCHITECTURES, default="aarch64")
    parser.add_argument("--wheel", type=Path, required=True)
    parser.add_argument("--unixodbc-source", type=Path, required=True)
    parser.add_argument("--workspace", type=Path, required=True)
    parser.add_argument("--output", type=Path, required=True)
    args = parser.parse_args()
    try:
        for path in (args.workspace, args.output):
            if not path.is_absolute() or path.parent.resolve(strict=True) != path.parent:
                raise ReleaseValidationError("native preparation needs canonical absolute parents")
            if path.exists() or path.is_symlink():
                raise ReleaseValidationError(
                    "native preparation does not replace existing directories"
                )
        contents = read_regular_input(args.wheel, label="Linux pyodbc wheel")
        wheel = LockedWheel(args.wheel.name, "5.3.0", _digest(contents), contents)
        args.workspace.mkdir(mode=0o700)
        derived, report = prepare_pyodbc(
            wheel,
            unixodbc_source=args.unixodbc_source,
            workspace=args.workspace,
            architecture=args.architecture,
        )
        args.output.mkdir(mode=0o700)
        artifact = args.output / derived.filename
        artifact.write_bytes(derived.contents)
        artifact.chmod(0o600)
        receipt = args.output / "preparation.json"
        receipt.write_text(json.dumps(report, indent=2, sort_keys=True) + "\n")
        receipt.chmod(0o600)
    except (ReleaseValidationError, OSError) as error:
        parser.exit(2, f"Linux native preparation failed: {error}\n")
    print(json.dumps({"derived_sha256": derived.sha256, "release_qualified": False}))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
