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
import os
import platform
import re
import shutil
import stat
import zipfile
from pathlib import Path

from tools.release_foundation.bundle_io import read_regular_input
from tools.release_foundation.errors import ReleaseValidationError
from tools.release_foundation.process import run_captured_process_result
from tools.release_foundation.python_wheel import LockedWheel, locked_wheel_scripts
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
LIBRARY = "pyodbc.libs/libodbc.so.2"
DIST_INFO = "pyodbc-5.3.0.dist-info"
RPATH = "$ORIGIN/pyodbc.libs"
CONFIGURE_OPTIONS = (
    "--prefix=/branespace-native",
    "--sysconfdir=/etc",
    "--with-included-ltdl",
    "--disable-static",
    "--disable-readline",
    "--disable-drivers",
    "--disable-gui",
    "CC=/usr/bin/gcc",
    "CXX=/usr/bin/g++",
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


def _digest(contents: bytes) -> str:
    return hashlib.sha256(contents).hexdigest()


def _private_directory(path: Path) -> None:
    info = path.lstat()
    if (
        not path.is_absolute()
        or path.resolve(strict=True) != path
        or not stat.S_ISDIR(info.st_mode)
        or stat.S_IMODE(info.st_mode) != 0o700
        or info.st_uid != os.geteuid()
    ):
        raise ReleaseValidationError("Linux wheel workspace must be canonical, owned and private")


def _run(command: list[str], *, workspace: Path, label: str, timeout: int = 30) -> bytes:
    state = workspace / "progress.json"
    state.write_text(json.dumps({"phase": label, "state": "running"}) + "\n")
    state.chmod(0o600)
    try:
        result = run_captured_process_result(
            command,
            cwd=workspace,
            environment={
                "HOME": str(workspace),
                "PATH": "/usr/bin:/bin",
                "LANG": "C",
                "LC_ALL": "C",
            },
            timeout_seconds=timeout,
            label=label,
            child_umask=0o077,
        )
        log = workspace / (label + ".log")
        log.write_bytes(result.stdout + result.stderr)
        log.chmod(0o600)
        if result.returncode:
            raise ReleaseValidationError(f"{label} failed; see the private preparation log")
    except BaseException:
        state.write_text(json.dumps({"phase": label, "state": "failed"}) + "\n")
        raise
    state.write_text(json.dumps({"phase": label, "state": "passed"}) + "\n")
    return result.stdout


def _elf(path: Path, *, workspace: Path, label: str) -> dict[str, object]:
    if not path.is_absolute() or path.resolve(strict=True) != path:
        raise ReleaseValidationError("native image path must not traverse a link")
    raw = read_regular_input(path, label="Linux native image")
    if (
        len(raw) < 64
        or raw[:7] != b"\x7fELF\x02\x01\x01"
        or int.from_bytes(raw[16:18], "little") != 3
        or int.from_bytes(raw[18:20], "little") != 183
    ):
        raise ReleaseValidationError("native dependency must be an ELF64 AArch64 shared object")
    dynamic = _run(
        ["/usr/bin/readelf", "--dynamic", "--wide", str(path)],
        workspace=workspace,
        label=label + "-dynamic",
    ).decode("utf-8")
    versions = _run(
        ["/usr/bin/readelf", "--version-info", "--wide", str(path)],
        workspace=workspace,
        label=label + "-versions",
    ).decode("utf-8")
    needed = re.findall(r"\(NEEDED\).*Shared library: \[([^\]]+)\]", dynamic)
    if not needed or len(needed) != len(set(needed)) or "Version needs section" not in versions:
        raise ReleaseValidationError("native dependency lacks unambiguous ELF requirements")
    return {
        "sha256": _digest(raw),
        "needed": sorted(needed),
        "versions": sorted(
            set(re.findall(r"Name: ([^\s]+)", versions.split("Version needs section", 1)[1]))
        ),
        "search_paths": re.findall(r"\((?:RUNPATH|RPATH)\).*\[([^\]]*)\]", dynamic),
        "sonames": re.findall(r"\(SONAME\).*Library soname: \[([^\]]+)\]", dynamic),
    }


def _require_extension(facts: dict[str, object], *, relocated: bool) -> None:
    if (
        set(facts["needed"]) != _EXTENSION_NEEDED
        or set(facts["versions"]) != _EXTENSION_VERSIONS
        or facts["search_paths"] != ([RPATH] if relocated else [])
        or facts["sonames"]
    ):
        raise ReleaseValidationError("pyodbc native requirements differ from the reviewed input")


def prepare_pyodbc(
    wheel: LockedWheel, *, unixodbc_source: Path, workspace: Path
) -> tuple[LockedWheel, dict[str, object]]:
    """Build and derive from exact inputs, preserving the wheel's existing ABI floor."""
    if (
        platform.system() != "Linux"
        or platform.machine() != "aarch64"
        or platform.libc_ver()[0] != "glibc"
        or wheel.filename != WHEEL_FILENAME
        or wheel.sha256 != WHEEL_SHA256
        or wheel.version != "5.3.0"
    ):
        raise ReleaseValidationError(
            "Linux pyodbc requires its reviewed native glibc/aarch64 input"
        )
    if locked_wheel_scripts(wheel):
        raise ReleaseValidationError("Linux pyodbc must not install standalone scripts")
    contents = read_regular_input(unixodbc_source, label="unixODBC source")
    if _digest(contents) != UNIXODBC_SHA256:
        raise ReleaseValidationError("unixODBC source differs from its exact upstream pin")
    _private_directory(workspace)
    work = workspace / "linux-odbc"
    work.mkdir(mode=0o700)
    tree = work / "wheel"
    tree.mkdir(mode=0o700)
    with zipfile.ZipFile(io.BytesIO(wheel.contents)) as archive:
        archive.extractall(tree)  # Validated by the complete locked wheel/RECORD check above.
    extension = tree / EXTENSION
    before = _elf(extension, workspace=work, label="input-extension")
    _require_extension(before, relocated=False)
    if (tree / "pyodbc.libs").exists():
        raise ReleaseValidationError("pyodbc already contains an unreviewed native directory")
    source = extract_unixodbc_source(contents, work / "source")
    build = work / "build"
    build.mkdir(mode=0o700)
    compiler = (
        _run(["/usr/bin/gcc", "--version"], workspace=build, label="compiler").decode().strip()
    )
    patcher = (
        _run(["/usr/bin/patchelf", "--version"], workspace=build, label="patcher").decode().strip()
    )
    reader = (
        _run(["/usr/bin/readelf", "--version"], workspace=build, label="elf-reader")
        .decode()
        .strip()
    )
    _run(
        [str(source / "configure"), *CONFIGURE_OPTIONS],
        workspace=build,
        label="configure",
        timeout=120,
    )
    _run(["/usr/bin/make", "-j2"], workspace=build, label="make", timeout=240)
    built = build / "DriverManager/.libs/libodbc.so.2.0.0"
    manager = _elf(built, workspace=build, label="manager")
    if (
        set(manager["needed"]) != _MANAGER_NEEDED
        or set(manager["versions"]) != {"GLIBC_2.17"}
        or manager["search_paths"]
        or manager["sonames"] != ["libodbc.so.2"]
    ):
        raise ReleaseValidationError(
            "unixODBC build changes the wheel's ABI or native dependencies"
        )
    (tree / "pyodbc.libs").mkdir(mode=0o700)
    shutil.copyfile(built, tree / LIBRARY)
    _run(
        ["/usr/bin/patchelf", "--set-rpath", RPATH, str(extension)],
        workspace=work,
        label="relocate-extension",
    )
    after = _elf(extension, workspace=work, label="derived-extension")
    _require_extension(after, relocated=True)
    recipe = {
        "source": {"url": UNIXODBC_URL, "sha256": UNIXODBC_SHA256, "version": UNIXODBC_VERSION},
        "architecture": "aarch64",
        "system_configuration": "/etc",
        "host": {"libc": list(platform.libc_ver()), "kernel": platform.release()},
        "compiler": compiler,
        "patcher": patcher,
        "elf_reader": reader,
        "build": {
            "configure_options": list(CONFIGURE_OPTIONS),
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
    changes = {EXTENSION: extension.read_bytes(), LIBRARY: (tree / LIBRARY).read_bytes()}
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
            wheel, unixodbc_source=args.unixodbc_source, workspace=args.workspace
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
