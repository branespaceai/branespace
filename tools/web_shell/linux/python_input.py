"""Capture the pinned Linux CPython input and check its declared provenance.

No archive code is executed or extracted as a runtime. This is a packaging
preflight, not an ABI audit, license-policy disposition or release qualification.
The full upstream archive is required: install-only omits native license texts.
Missing texts can be recovered from the separately pinned upstream build sources.
"""

from __future__ import annotations

import argparse
import hashlib
import io
import json
import re
import tarfile
from dataclasses import dataclass
from pathlib import Path, PurePosixPath

from branespace.kernel.domain.substrate.json_values import json_object_without_duplicate_keys
from tools.release_foundation.bundle_io import read_regular_input
from tools.release_foundation.errors import ReleaseValidationError
from tools.web_shell.linux.python_notices import NoticeInputs, inspect_source_notices

PYTHON_VERSION = "3.14.8"
TARGET = "aarch64-unknown-linux-gnu"
SOURCE_URL = (
    "https://github.com/astral-sh/python-build-standalone/releases/download/20261013/"
    "cpython-3.14.8%2B20261013-aarch64-unknown-linux-gnu-pgo%2Blto-full.tar.zst"
)
SOURCE_SHA256 = "45fe97bf0d07d7cef3fee5f1cab6e4a7d7e99a22e0d5f842e005ef61a9656c73"
X86_64_TARGET = "x86_64-unknown-linux-gnu"
X86_64_SOURCE_URL = (
    "https://github.com/astral-sh/python-build-standalone/releases/download/20261013/"
    "cpython-3.14.8%2B20261013-x86_64-unknown-linux-gnu-pgo%2Blto-full.tar.zst"
)
X86_64_SOURCE_SHA256 = "6ea47477c59736c51914214a1608cc4fceb37a238e5b0ba6bb351bb665d6aca6"
ARCHITECTURES = ("aarch64", "x86_64")
MAX_MEMBERS = 10_000
MAX_UNPACKED_BYTES = 512 * 1024 * 1024
MAX_METADATA_BYTES = 512 * 1024
MAX_LICENSE_BYTES = 256 * 1024
_LICENSE_PATH = re.compile(r"licenses/[A-Za-z0-9][A-Za-z0-9._+-]*\Z")
_GLIBC_FEATURE = re.compile(r"glibc-max-symbol-version:([0-9]+\.[0-9]+)\Z")


@dataclass(frozen=True)
class PythonInputTarget:
    architecture: str
    triple: str
    source_url: str
    source_sha256: str
    elf_machine: int


def input_for_architecture(architecture: str) -> PythonInputTarget:
    """Select one reviewed input; never infer a target from untrusted metadata."""
    if architecture == "aarch64":
        return PythonInputTarget(architecture, TARGET, SOURCE_URL, SOURCE_SHA256, 183)
    if architecture == "x86_64":
        return PythonInputTarget(
            architecture, X86_64_TARGET, X86_64_SOURCE_URL, X86_64_SOURCE_SHA256, 62
        )
    raise ReleaseValidationError("Linux Python input architecture is not supported")


@dataclass(frozen=True)
class PythonInputInspection:
    metadata: bytes
    licenses: dict[str, bytes]
    report: dict[str, object]
    notice_manifest: bytes | None = None


def _path(name: str) -> PurePosixPath:
    value = PurePosixPath(name)
    if (
        not name
        or value.as_posix() != name
        or value.is_absolute()
        or ".." in value.parts
        or "\\" in name
        or any(ord(character) < 32 or ord(character) == 127 for character in name)
        or len(name) > 1024
        or value.parts[0] != "python"
    ):
        raise ReleaseValidationError("Python archive contains a noncanonical path")
    return value


def _read_member(stream: tarfile.TarFile, member: tarfile.TarInfo, maximum: int) -> bytes:
    if not member.isfile() or not 0 < member.size <= maximum:
        raise ReleaseValidationError("Python provenance must be a bounded regular file")
    source = stream.extractfile(member)
    if source is None:
        raise ReleaseValidationError("Python provenance file is unreadable")
    with source:
        contents = source.read(maximum + 1)
    if len(contents) != member.size:
        raise ReleaseValidationError("Python provenance file is truncated")
    return contents


def _metadata(raw: bytes, *, target: str = TARGET) -> dict:
    try:
        value = json.loads(raw, object_pairs_hook=json_object_without_duplicate_keys)
    except (ValueError, UnicodeError, RecursionError) as error:
        raise ReleaseValidationError("Python metadata is not a unique-key JSON object") from error
    expected = {
        "version": "8",
        "target_triple": target,
        "python_version": PYTHON_VERSION,
        "build_options": "pgo+lto",
        "python_exe": "install/bin/python3.14",
        "libpython_link_mode": "shared",
    }
    if not isinstance(value, dict) or any(value.get(key) != item for key, item in expected.items()):
        raise ReleaseValidationError("Python metadata differs from the pinned runtime identity")
    return value


def _license_references(metadata: dict) -> set[str]:
    primary = metadata.get("license_path")
    if not isinstance(primary, str):
        raise ReleaseValidationError("Python primary license reference is malformed")
    references = {primary}
    build = metadata.get("build_info")
    if not isinstance(build, dict) or not isinstance(build.get("core"), dict):
        raise ReleaseValidationError("Python build provenance is unavailable")
    extensions = build.get("extensions")
    if not isinstance(extensions, dict):
        raise ReleaseValidationError("Python extension provenance is unavailable")
    components = [build["core"]]
    for variants in extensions.values():
        if not isinstance(variants, list) or not variants:
            raise ReleaseValidationError("Python extension provenance is malformed")
        components.extend(variants)
    for component in components:
        if not isinstance(component, dict):
            raise ReleaseValidationError("Python component provenance is malformed")
        paths = component.get("license_paths", [])
        if not isinstance(paths, list) or any(not isinstance(path, str) for path in paths):
            raise ReleaseValidationError("Python component license references are malformed")
        references.update(paths)
    if any(not isinstance(path, str) or not _LICENSE_PATH.fullmatch(path) for path in references):
        raise ReleaseValidationError("Python license references must stay inside licenses/")
    return references


def inspect_python_input(
    path: Path, *, notice_inputs: NoticeInputs | None = None, architecture: str = "aarch64"
) -> PythonInputInspection:
    """Inspect captured authenticated bytes without importing the candidate Python."""
    selected = input_for_architecture(architecture)
    contents = read_regular_input(path, label="standalone Linux CPython archive")
    digest = hashlib.sha256(contents).hexdigest()
    if digest != selected.source_sha256:
        raise ReleaseValidationError("standalone Linux CPython archive digest differs from its pin")
    metadata_bytes = b""
    licenses: dict[str, bytes] = {}
    names: set[str] = set()
    total = 0
    runtime_files = 0
    native_images: dict[str, int] = {}
    try:
        with tarfile.open(fileobj=io.BytesIO(contents), mode="r|zst") as archive:
            for member in archive:
                name = _path(member.name).as_posix()
                if name in names:
                    raise ReleaseValidationError("Python archive repeats an entry")
                names.add(name)
                total += member.size
                if len(names) > MAX_MEMBERS or member.size < 0 or total > MAX_UNPACKED_BYTES:
                    raise ReleaseValidationError("Python archive exceeds its inspection bounds")
                if not (member.isfile() or member.isdir() or member.issym()):
                    raise ReleaseValidationError("Python archive contains an unsupported entry")
                if name == "python/PYTHON.json":
                    metadata_bytes = _read_member(archive, member, MAX_METADATA_BYTES)
                elif name.startswith("python/licenses/") and not member.isdir():
                    relative = name.removeprefix("python/")
                    if not _LICENSE_PATH.fullmatch(relative):
                        raise ReleaseValidationError("Python license path is malformed")
                    text = _read_member(archive, member, MAX_LICENSE_BYTES)
                    try:
                        decoded = text.decode("utf-8")
                    except UnicodeError as error:
                        raise ReleaseValidationError("Python license text is not UTF-8") from error
                    if not decoded.strip() or "\0" in decoded:
                        raise ReleaseValidationError("Python license text is empty or binary")
                    licenses[relative] = text
                elif name.startswith("python/install/") and member.isfile():
                    runtime_files += 1
                    with archive.extractfile(member) as source:
                        header = source.read(20)
                    if header.startswith(b"\x7fELF"):
                        if len(header) < 20 or header[4:7] != b"\x02\x01\x01":
                            raise ReleaseValidationError("Python input contains unsupported ELF")
                        native_images[name.removeprefix("python/install/")] = int.from_bytes(
                            header[18:20], "little"
                        )
    except (tarfile.TarError, OSError, EOFError) as error:
        raise ReleaseValidationError("standalone Linux CPython archive is unreadable") from error
    metadata = _metadata(metadata_bytes, target=selected.triple)
    references = _license_references(metadata)
    archive_license_paths = sorted(licenses)
    supplement = inspect_source_notices(notice_inputs) if notice_inputs is not None else None
    if supplement is not None:
        for name, text in supplement.licenses.items():
            if name in licenses and licenses[name] != text:
                raise ReleaseValidationError(
                    "Source notice conflicts with the Python archive notice"
                )
            licenses[name] = text
    missing = sorted(references - licenses.keys())
    blockers: list[dict[str, object]] = []
    if missing:
        blockers.append({"code": "declared_license_text_missing", "paths": missing})
    features = metadata.get("crt_features")
    if not isinstance(features, list) or any(not isinstance(item, str) for item in features):
        raise ReleaseValidationError("Python CRT declarations are malformed")
    versions = [match[1] for item in features if (match := _GLIBC_FEATURE.fullmatch(item))]
    valid_crt = (
        len(features) == 2
        and len(versions) == 1
        and set(features) == {"glibc-dynamic", f"glibc-max-symbol-version:{versions[0]}"}
    )
    if not valid_crt:
        blockers.append({"code": "unrecognized_crt_declaration", "values": features})
    if native_images.get("bin/python3.14") != selected.elf_machine or any(
        machine != selected.elf_machine for machine in native_images.values()
    ):
        blockers.append({"code": "native_architecture_mismatch"})
    report: dict[str, object] = {
        "mode": "R&D input preflight",
        "release_qualified": False,
        "publication_eligible": False,
        "source": {"url": selected.source_url, "sha256": digest, "bytes": len(contents)},
        "target": selected.triple,
        "architecture": selected.architecture,
        "python_version": PYTHON_VERSION,
        "metadata_sha256": hashlib.sha256(metadata_bytes).hexdigest(),
        "archive_members": len(names),
        "archive_unpacked_bytes": total,
        "runtime_regular_files": runtime_files,
        "elf_image_count": len(native_images),
        "elf_architecture_ids": sorted(set(native_images.values())),
        "declared_glibc_floor": versions[0] if valid_crt else None,
        "declared_license_paths": sorted(references),
        "archive_license_paths": archive_license_paths,
        "license_files": {
            name: {"sha256": hashlib.sha256(text).hexdigest(), "bytes": len(text)}
            for name, text in sorted(licenses.items())
        },
        "blockers": blockers,
        "limits": [
            "Declared license coverage is not a license-policy decision or full component audit.",
            "An upstream glibc declaration is not measured symbol or host compatibility evidence.",
            "ELF header inspection does not verify dependency resolution or native execution.",
            "No runtime, installer, compatibility lock or release artifact is produced.",
        ],
    }
    if supplement is not None:
        report["supplemental_notice_provenance"] = supplement.report
    return PythonInputInspection(
        metadata_bytes, licenses, report, supplement.manifest if supplement is not None else None
    )


def capture_python_input(
    archive: Path,
    output: Path,
    *,
    notice_inputs: NoticeInputs | None = None,
    architecture: str = "aarch64",
) -> dict[str, object]:
    """Retain exact provenance texts; report known blockers without repairing claims."""
    if not output.is_absolute() or output.parent.resolve(strict=True) != output.parent:
        raise ReleaseValidationError("Python input capture requires a canonical absolute parent")
    inspection = inspect_python_input(
        archive, notice_inputs=notice_inputs, architecture=architecture
    )
    output.mkdir(mode=0o700)  # Existing directories and links are deliberately refused.
    (output / "licenses").mkdir(mode=0o700)
    for relative, contents in inspection.licenses.items():
        path = output / relative
        path.write_bytes(contents)
        path.chmod(0o600)
    (output / "PYTHON.json").write_bytes(inspection.metadata)
    (output / "PYTHON.json").chmod(0o600)
    if inspection.notice_manifest is not None:
        manifest = output / "upstream-downloads.json"
        manifest.write_bytes(inspection.notice_manifest)
        manifest.chmod(0o600)
    report = output / "inspection.json"
    report.write_text(json.dumps(inspection.report, indent=2, sort_keys=True) + "\n")
    report.chmod(0o600)
    return inspection.report


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--architecture", choices=ARCHITECTURES, default="aarch64")
    parser.add_argument("--archive", type=Path, required=True)
    parser.add_argument("--output", type=Path, required=True)
    parser.add_argument("--build-manifest", type=Path)
    parser.add_argument("--zstd-source", type=Path)
    parser.add_argument("--zlib-ng-source", type=Path)
    args = parser.parse_args()
    sources = (args.build_manifest, args.zstd_source, args.zlib_ng_source)
    if any(sources) and not all(sources):
        parser.error(
            "supplemental notices require --build-manifest, --zstd-source and --zlib-ng-source"
        )
    try:
        report = capture_python_input(
            args.archive,
            args.output,
            notice_inputs=NoticeInputs(*sources) if all(sources) else None,
            architecture=args.architecture,
        )
    except (ReleaseValidationError, OSError) as error:
        parser.exit(2, f"Python input preflight failed: {error}\n")
    print(json.dumps({"blockers": report["blockers"], "release_qualified": False}))
    return 1 if report["blockers"] else 0


if __name__ == "__main__":
    raise SystemExit(main())
