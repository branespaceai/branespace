"""Prepare a disposable Linux CPython base from explicit pinned local inputs.

Requires matching aarch64/x86-64 glibc Linux, readelf, patchelf and ps. No network, host
installation, service registration or release qualification is performed.
The original malformed CRT declaration remains an explicit release blocker.
"""

from __future__ import annotations

import argparse
import hashlib
import json
import platform
import re
from pathlib import Path

from tools.release_foundation.errors import ReleaseValidationError
from tools.web_shell.linux import native, python_input
from tools.web_shell.linux.python_archive import extract_runtime, runtime_inventory
from tools.web_shell.linux.python_notices import NoticeInputs

ELF_IMAGE_COUNT = 16
BUILD_PATHS = {
    "lib/libtcl9.0.so": "/tools/deps/lib",
    "lib/libtcl9tk9.0.so": "/tools/deps/lib:/tools/deps/lib",
}
ORIGIN_PATHS = {
    "bin/python3.14": "$ORIGIN/../lib",
    "lib/python3.14/lib-dynload/_tkinter.cpython-314-aarch64-linux-gnu.so": "$ORIGIN/../..",
}
SYSTEM_LIBRARIES = {
    "libc.so.6",
    "libdl.so.2",
    "libpthread.so.0",
    "libm.so.6",
    "librt.so.1",
    "libutil.so.1",
    "ld-linux-aarch64.so.1",
}
_X86_64_GLIBC_REQUIREMENTS = {
    "GLIBC_2.2.5",
    "GLIBC_2.3",
    "GLIBC_2.3.2",
    "GLIBC_2.3.3",
    "GLIBC_2.3.4",
    *(f"GLIBC_2.{minor}" for minor in range(4, 18)),
}
_KNOWN_CRT_BLOCKER = {
    "code": "unrecognized_crt_declaration",
    "values": ["glibc-dynamic", "glibc-max-symbol-version:2.17)"],
}
_PROBE = r"""
import bz2, compression.zstd, ctypes, json, lzma, platform, readline, sqlite3, ssl, sys, tkinter, zlib
from pathlib import Path
root = Path(sys.argv[2])
assert platform.python_version() == '3.14.8' and platform.machine() == sys.argv[1]
assert Path(sys.prefix) == root and sys.prefix == sys.base_prefix
assert all(Path(p).is_relative_to(root) for p in sys.path)
for module in (bz2, lzma, zlib, compression.zstd):
    assert module.decompress(module.compress(b'Branespace Python probe')) == b'Branespace Python probe'
with sqlite3.connect(':memory:') as db:
    assert db.execute('select 42').fetchone() == (42,)
assert ssl.create_default_context().check_hostname
ctypes.CDLL(None)
tcl = tkinter.Tcl()
assert tcl.eval('expr {6 * 7}') == '42'
images = []
for p in root.rglob('*'):
    if p.is_symlink() or not p.is_file():
        continue
    with p.open('rb') as stream:
        elf = stream.read(4) == b'\x7fELF'
    if elf and p != root / 'bin/python3.14':
        ctypes.CDLL(str(p))
        images.append(p.relative_to(root).as_posix())
maps = Path('/proc/self/maps').read_text().splitlines()
mapped = sorted({line.split(maxsplit=5)[-1] for line in maps if '/' in line})
assert not any(p.startswith(('/tools/', '/build/', '/usr/local/')) for p in mapped)
print(json.dumps({'python': platform.python_version(), 'prefix': sys.prefix,
    'machine': platform.machine(), 'libc': platform.libc_ver(), 'loaded_images': sorted(images),
    'openssl': ssl.OPENSSL_VERSION, 'sqlite': sqlite3.sqlite_version,
    'tcl': tcl.eval('info patchlevel'), 'mapped_files': mapped}))
"""


def _write_json(path: Path, value: object) -> None:
    path.write_text(json.dumps(value, indent=2, sort_keys=True) + "\n")
    path.chmod(0o600)


def _inspect(
    runtime: Path, workspace: Path, *, normalized: bool, architecture: str = "aarch64"
) -> dict[str, dict]:
    selected = python_input.input_for_architecture(architecture)
    images = {}
    for path in sorted(runtime.rglob("*")):
        if path.is_symlink() or not path.is_file():
            continue
        with path.open("rb") as stream:
            if stream.read(4) != b"\x7fELF":
                continue
        name = path.relative_to(runtime).as_posix()
        label = f"elf-{'after' if normalized else 'before'}-{len(images)}"
        facts = native.inspect_elf(
            path,
            workspace=workspace,
            label=label,
            expected_machine=selected.elf_machine,
            expected_type=2 if architecture == "x86_64" and name == "bin/python3.14" else 3,
        )
        program = native.run(
            ["/usr/bin/readelf", "--program-headers", "--wide", str(path)],
            workspace=workspace,
            label=label + "-program",
        ).decode("utf-8")
        facts["interpreters"] = re.findall(r"Requesting program interpreter: ([^\]]+)", program)
        loader = (
            "/lib/ld-linux-aarch64.so.1"
            if architecture == "aarch64"
            else "/lib64/ld-linux-x86-64.so.2"
        )
        expected_interpreters = [loader] if name == "bin/python3.14" else []
        paths = {
            name.replace("aarch64", architecture): value for name, value in ORIGIN_PATHS.items()
        }
        if not normalized:
            paths.update(BUILD_PATHS)
        expected_paths = [paths[name]] if name in paths else []
        allowed = {
            name.replace("ld-linux-aarch64.so.1", "ld-linux-x86-64.so.2")
            if architecture == "x86_64"
            else name
            for name in SYSTEM_LIBRARIES
        }
        if name.endswith(f"/_tkinter.cpython-314-{architecture}-linux-gnu.so"):
            allowed.update({"libtcl9tk9.0.so", "libtcl9.0.so"})
        if name == "lib/libpython3.so":
            allowed.add("$ORIGIN/../lib/libpython3.14.so.1.0")
        versions_valid = facts["versions"] == ["GLIBC_2.17"]
        if architecture == "x86_64":
            versions_valid = (
                bool(facts["versions"]) and set(facts["versions"]) <= _X86_64_GLIBC_REQUIREMENTS
            )
            if name in {"bin/python3.14", "lib/libpython3.14.so.1.0"}:
                versions_valid = versions_valid and "GLIBC_2.17" in facts["versions"]
        if (
            not versions_valid
            or facts["search_paths"] != expected_paths
            or facts["interpreters"] != expected_interpreters
            or set(facts["needed"]) - allowed
            or len(facts["sonames"]) > 1
            or any("/" in s for s in facts["sonames"])
        ):
            raise ReleaseValidationError("Python ELF requirements differ from the examined input")
        images[name] = facts
    if len(images) != ELF_IMAGE_COUNT or not {"bin/python3.14", *BUILD_PATHS} <= images.keys():
        raise ReleaseValidationError(
            "Python native image inventory differs from the examined input"
        )
    return images


def _probe(runtime: Path, workspace: Path, label: str, *, architecture: str = "aarch64") -> dict:
    raw = native.run(
        [str(runtime / "bin/python3.14"), "-I", "-B", "-c", _PROBE, architecture, str(runtime)],
        workspace=workspace,
        label=label,
    )
    try:
        result = json.loads(raw)
    except (ValueError, UnicodeError) as error:
        raise ReleaseValidationError("Prepared Python probe did not return JSON") from error
    if (
        not isinstance(result, dict)
        or result.get("python") != python_input.PYTHON_VERSION
        or result.get("prefix") != str(runtime)
        or result.get("machine") != architecture
        or len(result.get("loaded_images", [])) != ELF_IMAGE_COUNT - 1
    ):
        raise ReleaseValidationError("Prepared Python probe identity is incorrect")
    return result


def prepare_python(
    archive: Path,
    *,
    notices: NoticeInputs,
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
            "Prepare this Python base on its selected architecture of glibc Linux"
        )
    for path in (workspace, output):
        if (
            not path.is_absolute()
            or path.parent.resolve(strict=True) != path.parent
            or path.exists()
            or path.is_symlink()
        ):
            raise ReleaseValidationError(
                "Python preparation requires fresh canonical absolute paths"
            )
    if output.is_relative_to(workspace) or workspace.is_relative_to(output):
        raise ReleaseValidationError("Python output and workspace must be separate")
    inspection = python_input.inspect_python_input(
        archive, notice_inputs=notices, architecture=architecture
    )
    if inspection.report["blockers"] != [_KNOWN_CRT_BLOCKER]:
        raise ReleaseValidationError("Python provenance differs from the examined pinned input")
    workspace.mkdir(mode=0o700)
    native.private_directory(workspace)
    payload = workspace / "payload"
    payload.mkdir(mode=0o700)
    provenance = payload / "provenance"
    provenance.mkdir(mode=0o700)
    (provenance / "licenses").mkdir(mode=0o700)
    for name, raw in {
        "PYTHON.json": inspection.metadata,
        "upstream-downloads.json": inspection.notice_manifest,
        **inspection.licenses,
    }.items():
        if raw is None:
            raise ReleaseValidationError("Python source notice manifest is required")
        path = provenance / name
        path.write_bytes(raw)
        path.chmod(0o600)
    _write_json(provenance / "inspection.json", inspection.report)
    runtime = payload / "runtime"
    extract_runtime(archive, runtime, architecture=architecture)
    original_files = runtime_inventory(runtime)
    tools = {
        name: native.run([f"/usr/bin/{name}", "--version"], workspace=workspace, label=name)
        .decode("utf-8")
        .strip()
        for name in ("readelf", "patchelf")
    }
    before = _inspect(runtime, workspace, normalized=False, architecture=architecture)
    for index, name in enumerate(BUILD_PATHS):
        native.run(
            ["/usr/bin/patchelf", "--remove-rpath", str(runtime / name)],
            workspace=workspace,
            label=f"remove-build-path-{index}",
        )
    after = _inspect(runtime, workspace, normalized=True, architecture=architecture)
    for name in before:
        for field in ("needed", "versions", "sonames", "interpreters"):
            if before[name][field] != after[name][field]:
                raise ReleaseValidationError("Python native repair changed an unrelated ELF fact")
    files = runtime_inventory(runtime)
    changed = {
        name
        for name in files.keys() | original_files.keys()
        if files.get(name) != original_files.get(name)
    }
    if changed != set(BUILD_PATHS):
        raise ReleaseValidationError("Python native repair changed unexpected payload entries")
    first_probe = _probe(runtime, workspace, "python-before-relocation", architecture=architecture)
    relocated = workspace / "relocated payload"
    payload.rename(relocated)
    runtime = relocated / "runtime"
    last_probe = _probe(runtime, workspace, "python-after-relocation", architecture=architecture)
    if runtime_inventory(runtime) != files:
        raise ReleaseValidationError("Python runtime changed while probing or relocating")
    report = {
        "mode": "R&D Linux Python base preparation",
        "release_qualified": False,
        "publication_eligible": False,
        "license_policy_approved": False,
        "architecture": architecture,
        "source": inspection.report["source"],
        "input_blockers": inspection.report["blockers"],
        "metadata_sha256": hashlib.sha256(inspection.metadata).hexdigest(),
        "measured_max_glibc_requirement": "2.17",
        "native_images_before": before,
        "native_images_after": after,
        "changed_paths": sorted(changed),
        "tools": tools,
        "probes": [first_probe, last_probe],
        "provenance_files": runtime_inventory(relocated / "provenance"),
        "files": files,
        "limits": [
            "Measured native requirements do not repair upstream claims or qualify an OS range.",
            "This is the Python base; application dependencies, CA roots and Shell are separate.",
            "No desktop login, GUI display, service or database connection was exercised.",
        ],
    }
    _write_json(relocated / "preparation.json", report)
    if output.exists() or output.is_symlink():
        raise ReleaseValidationError("Python output appeared during preparation")
    relocated.rename(output)
    return report


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--architecture", choices=python_input.ARCHITECTURES, default="aarch64")
    for name in (
        "archive",
        "build-manifest",
        "zstd-source",
        "zlib-ng-source",
        "workspace",
        "output",
    ):
        parser.add_argument("--" + name, type=Path, required=True)
    args = parser.parse_args()
    try:
        report = prepare_python(
            args.archive,
            notices=NoticeInputs(args.build_manifest, args.zstd_source, args.zlib_ng_source),
            workspace=args.workspace,
            output=args.output,
            architecture=args.architecture,
        )
    except (ReleaseValidationError, OSError) as error:
        parser.exit(1, f"Python preparation failed: {error}\n")
    print(
        json.dumps(
            {
                "prepared": str(args.output),
                "release_qualified": False,
                "native_images": len(report["native_images_after"]),
                "input_blockers": report["input_blockers"],
            }
        )
    )
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
