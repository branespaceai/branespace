"""Prepare the unsigned Windows x64 service or desktop launcher on a Linux MinGW builder.

This is a disposable R&D build, not application assembly, signing or release
qualification. It downloads nothing and neither installs nor executes the image.
"""

from __future__ import annotations

import argparse
import hashlib
import json
import platform
import re
import struct
import tempfile
import xml.etree.ElementTree as ET
from pathlib import Path

from tools.release_foundation.bundle_io import canonical_absent_output, read_regular_input
from tools.release_foundation.errors import ReleaseValidationError
from tools.release_foundation.publication import publish_directory_no_replace
from tools.web_shell.native.commands import run_step

_SOURCES = (
    "launcher.py",
    "BranespaceService.c",
    "application_lease.c",
    "application_lease.h",
    "application_files.c",
    "application_files.h",
    "arguments.h",
    "BranespaceService.rc",
    "BranespaceService.manifest",
)
_TOOLS = {name: "/usr/bin/x86_64-w64-mingw32-" + name for name in ("gcc", "windres", "objdump")}
_ENTRYPOINTS = {"service": "BranespaceService", "desktop": "Branespace"}
_IMPORTS = {"kernel32.dll", "msvcrt.dll", "shell32.dll", "advapi32.dll"}


def _unpack(data: bytes, offset: int, format: str) -> tuple:
    if offset < 0 or offset + struct.calcsize(format) > len(data):
        raise ReleaseValidationError("Windows launcher image has a truncated structure")
    return struct.unpack_from(format, data, offset)


def _manifest_bytes(
    image: bytes, optional: int, sections: int, section_count: int, icon: bytes | None
) -> bytes:
    """Verify the selected desktop artwork and return the single application manifest."""
    entries = [_unpack(image, sections + index * 40 + 12, "<III") for index in range(section_count)]

    def at_rva(rva: int, size: int) -> bytes:
        matches = [
            pointer + rva - address
            for address, raw_size, pointer in entries
            if size > 0 and address <= rva and rva + size <= address + raw_size
        ]
        if len(matches) != 1 or matches[0] + size > len(image):
            raise ReleaseValidationError("Windows launcher resource has invalid file backing")
        return image[matches[0] : matches[0] + size]

    rva, size = _unpack(image, optional + 112 + 2 * 8, "<II")
    if size > 65536:
        raise ReleaseValidationError("Windows launcher resource exceeds its bound")
    resource = at_rva(rva, size)

    def children(offset: int, *, leaves: bool = False) -> dict[int, int]:
        named, numbered = _unpack(resource, offset + 12, "<HH")
        if named or not 1 <= numbered <= 32:
            raise ReleaseValidationError("Windows launcher resource directory is ambiguous")
        result = {}
        for index in range(numbered):
            identifier, target = _unpack(resource, offset + 16 + index * 8, "<II")
            if identifier > 65535 or identifier in result or bool(target & 0x80000000) == leaves:
                raise ReleaseValidationError("Windows launcher resource entry is ambiguous")
            result[identifier] = target & 0x7FFFFFFF
        return result

    def data(offset: int) -> bytes:
        languages = children(offset, leaves=True)
        if len(languages) != 1:
            raise ReleaseValidationError("Windows launcher resource language is ambiguous")
        leaf = next(iter(languages.values()))
        data_rva, data_size, codepage, reserved = _unpack(resource, leaf, "<IIII")
        if data_size > 16384 or codepage not in (0, 65001) or reserved:
            raise ReleaseValidationError("Windows launcher resource descriptor is invalid")
        return at_rva(data_rva, data_size)

    types = children(0)
    if set(types) != ({3, 14, 24} if icon is not None else {24}):
        raise ReleaseValidationError("Windows launcher resource types differ from its inputs")
    manifests = children(types[24])
    if set(manifests) != {1}:
        raise ReleaseValidationError("Windows launcher manifest resource is ambiguous")
    if icon is not None:
        groups, images = children(types[14]), children(types[3])
        if set(groups) != {1} or _unpack(icon, 0, "<HHH") != (0, 1, len(images)):
            raise ReleaseValidationError("Windows launcher icon directory differs")
        group = data(groups[1])
        if len(group) != 6 + 14 * len(images) or group[:6] != icon[:6]:
            raise ReleaseValidationError("Windows launcher icon group differs")
        used = set()
        for index in range(len(images)):
            entry, source = 6 + 14 * index, 6 + 16 * index
            number = _unpack(group, entry + 12, "<H")[0]
            length, start = _unpack(icon, source + 8, "<II")
            if (
                group[entry : entry + 12] != icon[source : source + 12]
                or number in used
                or number not in images
                or start + length > len(icon)
                or data(images[number]) != icon[start : start + length]
            ):
                raise ReleaseValidationError(
                    "Windows launcher embedded icon differs from its input"
                )
            used.add(number)
    return data(manifests[1])


def inspect_image(
    image: bytes,
    *,
    manifest: bytes,
    imports_report: bytes,
    entrypoint: str = "service",
    icon: bytes | None = None,
) -> dict:
    """Check this preparation profile; this is not an Authenticode verifier."""
    if entrypoint not in _ENTRYPOINTS:
        raise ReleaseValidationError("Unknown Windows launcher entrypoint")
    if not 256 <= len(image) <= 16 * 1024 * 1024 or image[:2] != b"MZ":
        raise ReleaseValidationError("Windows launcher is not a bounded PE image")
    pe = _unpack(image, 0x3C, "<I")[0]
    if image[pe : pe + 4] != b"PE\0\0":
        raise ReleaseValidationError("Windows launcher PE signature is invalid")
    machine, count, stamp, _, _, size, flags = _unpack(image, pe + 4, "<HHIIIHH")
    optional = pe + 24
    if (
        machine != 0x8664
        or not 1 <= count <= 96
        or stamp != 0
        or size != 240
        or not flags & 2
        or flags & 0x2000
        or _unpack(image, optional, "<H")[0] != 0x20B
        or _unpack(image, optional + 68, "<H")[0] != 2
        or _unpack(image, optional + 70, "<H")[0] & 0x160 != 0x160
        or _unpack(image, optional + 108, "<I")[0] != 16
    ):
        raise ReleaseValidationError("Windows launcher lacks the required x64 GUI image profile")
    # Preparation produces an unsigned image with no delayed dependency loading.
    for index in (4, 13):
        if _unpack(image, optional + 112 + index * 8, "<II") != (0, 0):
            raise ReleaseValidationError("Windows launcher has an unexpected image directory")
    embedded = _manifest_bytes(image, optional, optional + size, count, icon)
    if embedded != manifest or len(manifest) > 16384 or b"<!" in manifest:
        raise ReleaseValidationError("Windows launcher embedded manifest differs from its input")
    try:
        root = ET.fromstring(manifest)
        levels = root.findall(".//{urn:schemas-microsoft-com:asm.v3}requestedExecutionLevel")
        identities = root.findall("{urn:schemas-microsoft-com:asm.v1}assemblyIdentity")
        if (
            root.tag != "{urn:schemas-microsoft-com:asm.v1}assembly"
            or root.get("manifestVersion") != "1.0"
            or len(levels) != 1
            or levels[0].attrib != {"level": "asInvoker", "uiAccess": "false"}
            or len(identities) != 1
            or identities[0].get("processorArchitecture") != "amd64"
            or identities[0].get("name")
            != (
                "Branespace.Desktop.RnD"
                if entrypoint == "desktop"
                else "Branespace.PersonalService.RnD"
            )
        ):
            raise ValueError("unsupported manifest")
        report = imports_report.decode("ascii")
    except (ET.ParseError, ValueError, UnicodeError) as error:
        raise ReleaseValidationError(
            "Windows launcher manifest or import report is invalid"
        ) from error
    libraries = re.findall(r"^\s*DLL Name:\s*(\S+)\s*$", report, re.MULTILINE)
    expected_imports = _IMPORTS | (
        {"user32.dll", "bcrypt.dll"} if entrypoint == "desktop" else set()
    )
    if (
        len(libraries) != len(expected_imports)
        or {name.lower() for name in libraries} != expected_imports
    ):
        raise ReleaseValidationError("Windows launcher has unexpected native dependencies")
    return {
        "architecture": "x86_64",
        "subsystem": "windows_gui",
        "dll_characteristics": _unpack(image, optional + 70, "<H")[0],
        "imports": sorted(libraries, key=str.lower),
        "manifest_sha256": hashlib.sha256(embedded).hexdigest(),
        "requested_execution_level": "asInvoker",
        "ui_access": False,
    }


def _write_json(path: Path, value: object) -> None:
    path.write_text(json.dumps(value, indent=2, sort_keys=True) + "\n", encoding="utf-8")
    path.chmod(0o600)


def prepare_launcher(*, workspace: Path, output: Path, entrypoint: str = "service") -> dict:
    if platform.system() != "Linux":
        raise ReleaseValidationError("Prepare the Windows launcher on a Linux MinGW builder")
    if entrypoint not in _ENTRYPOINTS:
        raise ReleaseValidationError("Unknown Windows launcher entrypoint")
    stem = _ENTRYPOINTS[entrypoint]
    image_name = stem + ".exe"
    source_names = (
        _SOURCES
        if entrypoint == "service"
        else (
            "launcher.py",
            "Branespace.c",
            "Branespace.ico",
            "application_lease.c",
            "application_lease.h",
            "application_files.c",
            "application_files.h",
            "arguments.h",
            "desktop_arguments.h",
            "consumer_command.c",
            "consumer_command.h",
            "consumer_registry.c",
            "consumer_registry.h",
            "consumer_record.c",
            "owner_channel.c",
            "owner_channel.h",
            "owner_command.c",
            "owner_command.h",
            "Branespace.rc",
            "Branespace.manifest",
        )
    )
    source = Path(__file__).resolve().parents[1]
    for path in (workspace, output):
        if path != canonical_absent_output(path, forbidden_roots=(source,)):
            raise ReleaseValidationError(
                "Launcher preparation requires new canonical absolute paths"
            )
    if output.is_relative_to(workspace) or workspace.is_relative_to(output):
        raise ReleaseValidationError("Launcher workspace and output must be separate")
    captured = {
        name: read_regular_input(
            source
            / (
                "preparation"
                if name.endswith(".py")
                else "custody"
                if name.startswith(("application_", "consumer_", "owner_"))
                else "launchers"
            )
            / name,
            label="launcher source",
        )
        for name in source_names
    }
    if any(len(raw) > 65536 for raw in captured.values()):
        raise ReleaseValidationError("Launcher source exceeds its preparation bound")
    workspace.mkdir(mode=0o700)
    try:
        for name, raw in captured.items():
            path = workspace / name
            path.write_bytes(raw)
            path.chmod(0o600)
        versions = {}
        for name, command in _TOOLS.items():
            raw = run_step(
                [command, "--version"], workspace=workspace, label=name + "-version", timeout=15
            )
            version = raw.decode("ascii").strip()
            if not version or len(version) > 8192:
                raise ReleaseValidationError("Compiler version report exceeds its bound")
            versions[name] = {"path": command, "version": version}
        run_step(
            [_TOOLS["windres"], stem + ".rc", "-O", "coff", "-o", "manifest.o"],
            workspace=workspace,
            label="compile-resource",
            timeout=60,
        )
        run_step(
            [
                _TOOLS["gcc"],
                "-std=c11",
                "-Wall",
                "-Wextra",
                "-Werror",
                "-Wconversion",
                "-O2",
                "-static-libgcc",
                "-municode",
                "-mwindows",
                stem + ".c",
                "application_lease.c",
                "application_files.c",
                *(
                    [
                        "consumer_command.c",
                        "consumer_registry.c",
                        "consumer_record.c",
                        "owner_channel.c",
                        "owner_command.c",
                    ]
                    if entrypoint == "desktop"
                    else []
                ),
                "manifest.o",
                "-lshell32",
                "-ladvapi32",
                *(["-luser32", "-lbcrypt"] if entrypoint == "desktop" else []),
                "-Wl,--dynamicbase,--nxcompat,--high-entropy-va,--no-insert-timestamp",
                "-o",
                image_name,
            ],
            workspace=workspace,
            label="compile-launcher",
            timeout=120,
        )
        report = run_step(
            [_TOOLS["objdump"], "-p", image_name],
            workspace=workspace,
            label="inspect-image",
            timeout=30,
        )
        image = read_regular_input(workspace / image_name, label="compiled Windows launcher")
        inspection = inspect_image(
            image,
            manifest=captured[stem + ".manifest"],
            imports_report=report,
            entrypoint=entrypoint,
            icon=captured.get("Branespace.ico"),
        )
        record = {
            "schema": f"branespace.windows_{entrypoint}_launcher_preparation.v1",
            "entrypoint": entrypoint,
            "release_qualified": False,
            "publication_eligible": False,
            "signed": False,
            "sources": {
                name: {"sha256": hashlib.sha256(raw).hexdigest(), "bytes": len(raw)}
                for name, raw in captured.items()
            },
            "toolchain": versions,
            "image": {
                "name": image_name,
                "sha256": hashlib.sha256(image).hexdigest(),
                "bytes": len(image),
            },
            "inspection": inspection,
            "limits": [
                "Compiler versions are observations, not a complete toolchain/dependency lock.",
                "This command does not execute Windows, install a task or assemble an application.",
                "Publisher signing, redistribution review and release qualification remain separate.",
            ],
        }
        stage = Path(tempfile.mkdtemp(prefix=".windows-launcher-", dir=output.parent))
        (stage / image_name).write_bytes(image)
        (stage / image_name).chmod(0o600)
        _write_json(stage / "preparation.json", record)
        _write_json(workspace / "progress.json", {"phase": "publish", "state": "running"})
        publish_directory_no_replace(stage, output)
        _write_json(workspace / "progress.json", {"phase": "complete", "state": "passed"})
        return record
    except BaseException as error:
        # Preserve all diagnostics and any published-but-unconfirmed output.
        _write_json(workspace / "failure.json", {"error_type": type(error).__name__})
        raise


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--entrypoint", choices=tuple(_ENTRYPOINTS), default="service")
    parser.add_argument("--workspace", type=Path, required=True)
    parser.add_argument("--output", type=Path, required=True)
    args = parser.parse_args()
    try:
        record = prepare_launcher(
            workspace=args.workspace, output=args.output, entrypoint=args.entrypoint
        )
    except OSError, ValueError, ReleaseValidationError:
        parser.exit(
            1, "Launcher preparation was not confirmed; preserve the workspace and any output.\n"
        )
    print(
        json.dumps(
            {"state": "prepared", "sha256": record["image"]["sha256"], "release_qualified": False}
        )
    )
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
