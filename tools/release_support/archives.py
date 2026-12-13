"""Exact source, wheel, sdist, RECORD, and checksum validation."""

from __future__ import annotations

import base64
import configparser
import csv
import hashlib
import io
import os
import stat
import tarfile
import zipfile
from collections.abc import Mapping, Sequence
from email.message import Message
from email.parser import BytesParser
from pathlib import Path, PurePosixPath

from tools.release_foundation.process import run_captured_process_bytes
from tools.release_foundation.repository import (
    git_object_authority_snapshot,
    require_git_object_authority_current,
)
from tools.release_foundation.trusted_tools import (
    trusted_git_environment,
    trusted_git_executable,
)
from tools.release_support.identity import (
    CONSOLE_ENTRY_POINTS,
    CORE_DATABASE_PROFILE_FILES,
    CORE_LEGAL_SOURCE_FILES,
    CORE_MIGRATION_ROOTS,
    CORE_ONBOARDING_POLICY_FILES,
    CORE_OPTIONAL_REQUIREMENTS,
    CORE_SOURCE_ONLY_DOCUMENTS,
    CORE_VERSION,
    EXPECTED_SDIST_REQUIRES,
    EXPECTED_SDIST_SETUP_CFG,
    EXPECTED_WHEEL_REQUIREMENTS,
    MAX_ARCHIVE_MEMBER_BYTES,
    REPOSITORY_ROOT,
    SDIST_EGG_INFO_FILES,
    SDIST_ROOT_GENERATED_FILES,
    SOURCE_DATE_EPOCH,
    WHEEL_DIST_INFO_FILES,
    ReleaseArtifacts,
    ReleaseValidationError,
)


def validate_wheel(
    path: Path,
    *,
    source_payloads: Mapping[str, bytes] | None = None,
) -> None:
    if path.is_symlink() or not path.is_file():
        raise ReleaseValidationError(f"wheel is not a regular file: {path}")
    expected_name = f"branespace-{CORE_VERSION}-py3-none-any.whl"
    if path.name != expected_name:
        raise ReleaseValidationError(f"unexpected wheel filename: {path.name}")
    release_payloads = release_source_payloads() if source_payloads is None else source_payloads
    source_files = {
        name: contents
        for name, contents in release_payloads.items()
        if name.startswith("branespace/")
    }
    dist_info = f"branespace-{CORE_VERSION}.dist-info"
    expected_members = set(source_files) | {f"{dist_info}/{name}" for name in WHEEL_DIST_INFO_FILES}
    with zipfile.ZipFile(path) as archive:
        members = archive.infolist()
        names = tuple(member.filename for member in members)
        _validate_archive_names(names, archive_name=path.name)
        _require_exact_archive_members(
            names,
            expected=expected_members,
            archive_name=path.name,
        )
        for member in members:
            mode = member.external_attr >> 16
            permissions = stat.S_IMODE(mode)
            if (
                member.is_dir()
                or not stat.S_ISREG(mode)
                or member.flag_bits & 0x1
                or permissions & 0o7111
                or member.file_size > MAX_ARCHIVE_MEMBER_BYTES
            ):
                raise ReleaseValidationError(f"wheel contains an unsafe member: {member.filename}")
        _validate_zip_source_payload(
            archive,
            expected_sources={
                **source_files,
                **{
                    f"{dist_info}/licenses/{name}": release_payloads[name]
                    for name in CORE_LEGAL_SOURCE_FILES
                },
            },
            archive_name=path.name,
        )
        _reject_excluded_package_payload(names, prefix="", archive_name=path.name)
        _validate_distribution_metadata(
            archive.read(f"{dist_info}/METADATA"),
            context="wheel",
        )
        _validate_wheel_descriptor(archive.read(f"{dist_info}/WHEEL"))
        _validate_entry_points(
            archive.read(f"{dist_info}/entry_points.txt"),
            context="wheel",
        )
        if archive.read(f"{dist_info}/top_level.txt") != b"branespace\n":
            raise ReleaseValidationError("wheel top_level.txt is invalid")
        _validate_wheel_record(
            archive,
            record_name=f"{dist_info}/RECORD",
            expected_members=expected_members,
        )


def validate_sdist(
    path: Path,
    *,
    source_payloads: Mapping[str, bytes] | None = None,
) -> None:
    _validate_sdist(
        path,
        require_normalized_metadata=True,
        source_payloads=source_payloads,
    )


def validate_raw_sdist(
    path: Path,
    *,
    source_payloads: Mapping[str, bytes] | None = None,
) -> None:
    _validate_sdist(
        path,
        require_normalized_metadata=False,
        source_payloads=source_payloads,
    )


def _validate_sdist(
    path: Path,
    *,
    require_normalized_metadata: bool,
    source_payloads: Mapping[str, bytes] | None,
) -> None:
    if path.is_symlink() or not path.is_file():
        raise ReleaseValidationError(f"sdist is not a regular file: {path}")
    expected_name = f"branespace-{CORE_VERSION}.tar.gz"
    if path.name != expected_name:
        raise ReleaseValidationError(f"unexpected sdist filename: {path.name}")
    prefix = f"branespace-{CORE_VERSION}"
    source_files = release_source_payloads() if source_payloads is None else source_payloads
    source_members = {f"{prefix}/{name}": source for name, source in source_files.items()}
    egg_info = f"{prefix}/branespace.egg-info"
    expected_files = (
        set(source_members)
        | {f"{prefix}/{name}" for name in SDIST_ROOT_GENERATED_FILES}
        | {f"{egg_info}/{name}" for name in SDIST_EGG_INFO_FILES}
    )
    expected_directories = _sdist_parent_directories(expected_files, root=prefix)
    expected_members = expected_files | expected_directories
    with tarfile.open(path, mode="r:gz") as archive:
        members = archive.getmembers()
        names = tuple(member.name for member in members)
        _validate_archive_names(names, archive_name=path.name)
        _require_exact_archive_members(
            names,
            expected=expected_members,
            archive_name=path.name,
        )
        for member in members:
            if member.name in expected_files and not member.isfile():
                raise ReleaseValidationError(f"sdist contains an unsafe member: {member.name}")
            if member.name in expected_directories and not member.isdir():
                raise ReleaseValidationError(f"sdist contains an unsafe member: {member.name}")
            if member.isfile() and member.size > MAX_ARCHIVE_MEMBER_BYTES:
                raise ReleaseValidationError(f"sdist contains an unsafe member: {member.name}")
            if require_normalized_metadata:
                expected_mode = 0o755 if member.isdir() else 0o644
                metadata = (
                    member.mode,
                    member.mtime,
                    member.uid,
                    member.gid,
                    member.uname,
                    member.gname,
                )
                expected_metadata = (
                    expected_mode,
                    SOURCE_DATE_EPOCH,
                    0,
                    0,
                    "",
                    "",
                )
                if metadata != expected_metadata:
                    raise ReleaseValidationError(
                        f"sdist member metadata is not normalized: {member.name}"
                    )
        _validate_tar_source_payload(
            archive,
            expected_sources=source_members,
            archive_name=path.name,
        )
        _reject_excluded_package_payload(names, prefix=f"{prefix}/", archive_name=path.name)
        root_metadata = _read_tar_member(archive, f"{prefix}/PKG-INFO")
        egg_metadata = _read_tar_member(archive, f"{egg_info}/PKG-INFO")
        if root_metadata != egg_metadata:
            raise ReleaseValidationError("sdist PKG-INFO copies differ")
        _validate_distribution_metadata(root_metadata, context="sdist")
        _validate_entry_points(
            _read_tar_member(archive, f"{egg_info}/entry_points.txt"),
            context="sdist",
        )
        if _read_tar_member(archive, f"{egg_info}/top_level.txt") != b"branespace\n":
            raise ReleaseValidationError("sdist top_level.txt is invalid")
        if _read_tar_member(archive, f"{egg_info}/dependency_links.txt") != b"\n":
            raise ReleaseValidationError("sdist dependency_links.txt is invalid")
        if _read_tar_member(archive, f"{egg_info}/requires.txt") != EXPECTED_SDIST_REQUIRES:
            raise ReleaseValidationError("sdist requires.txt is invalid")
        if _read_tar_member(archive, f"{prefix}/setup.cfg") != EXPECTED_SDIST_SETUP_CFG:
            raise ReleaseValidationError("sdist setup.cfg is invalid")
        _validate_sdist_sources_manifest(
            _read_tar_member(archive, f"{egg_info}/SOURCES.txt"),
            expected_sources=set(source_files)
            | {f"branespace.egg-info/{name}" for name in SDIST_EGG_INFO_FILES},
        )


def _require_exact_archive_members(
    names: Sequence[str],
    *,
    expected: set[str],
    archive_name: str,
) -> None:
    found = set(names)
    if found == expected:
        return
    missing = tuple(sorted(expected - found))
    unexpected = tuple(sorted(found - expected))
    raise ReleaseValidationError(
        f"{archive_name} payload differs from the exact release source: "
        f"missing={missing}, unexpected={unexpected}"
    )


def _validate_zip_source_payload(
    archive: zipfile.ZipFile,
    *,
    expected_sources: Mapping[str, bytes],
    archive_name: str,
) -> None:
    for name, expected in expected_sources.items():
        if archive.read(name) != expected:
            raise ReleaseValidationError(f"{archive_name} source payload differs at {name}")


def _validate_tar_source_payload(
    archive: tarfile.TarFile,
    *,
    expected_sources: Mapping[str, bytes],
    archive_name: str,
) -> None:
    for name, expected in expected_sources.items():
        if _read_tar_member(archive, name) != expected:
            raise ReleaseValidationError(f"{archive_name} source payload differs at {name}")


def _validate_distribution_metadata(contents: bytes, *, context: str) -> None:
    metadata = BytesParser().parsebytes(contents)
    if metadata.defects:
        raise ReleaseValidationError(f"{context} distribution metadata is malformed")
    if _single_metadata_header(metadata, "License-Expression", context=context) != "AGPL-3.0-only":
        raise ReleaseValidationError(f"{context} project license expression is invalid")
    legal_files = metadata.get_all("License-File", ())
    if len(legal_files) != len(CORE_LEGAL_SOURCE_FILES) or set(legal_files) != set(
        CORE_LEGAL_SOURCE_FILES
    ):
        raise ReleaseValidationError(f"{context} project legal file declarations are invalid")
    if _single_metadata_header(metadata, "Metadata-Version", context=context) != "2.4":
        raise ReleaseValidationError(f"{context} Metadata-Version is invalid")
    if _single_metadata_header(metadata, "Name", context=context) != "branespace":
        raise ReleaseValidationError(f"{context} distribution name is invalid")
    if _single_metadata_header(metadata, "Version", context=context) != CORE_VERSION:
        raise ReleaseValidationError(f"{context} distribution version is invalid")
    python_specifiers = {
        value.strip()
        for value in _single_metadata_header(
            metadata,
            "Requires-Python",
            context=context,
        ).split(",")
    }
    if python_specifiers != {">=3.14", "<3.15"}:
        raise ReleaseValidationError(f"{context} Requires-Python is invalid")
    extras = tuple(metadata.get_all("Provides-Extra", ()))
    if len(extras) != len(CORE_OPTIONAL_REQUIREMENTS) or set(extras) != set(
        CORE_OPTIONAL_REQUIREMENTS
    ):
        raise ReleaseValidationError(f"{context} extras are invalid")
    requirements = tuple(metadata.get_all("Requires-Dist", ()))
    if (
        len(requirements) != len(EXPECTED_WHEEL_REQUIREMENTS)
        or frozenset(requirements) != EXPECTED_WHEEL_REQUIREMENTS
    ):
        raise ReleaseValidationError(
            f"{context} dependency metadata is invalid: {sorted(requirements)}"
        )


def _single_metadata_header(metadata: Message, name: str, *, context: str) -> str:
    values = metadata.get_all(name, ())
    if len(values) != 1 or not isinstance(values[0], str):
        raise ReleaseValidationError(f"{context} must contain exactly one {name} header")
    return values[0]


def _validate_wheel_descriptor(contents: bytes) -> None:
    descriptor = BytesParser().parsebytes(contents)
    expected = {
        "Wheel-Version": "1.0",
        "Generator": "setuptools (83.0.0)",
        "Root-Is-Purelib": "true",
        "Tag": "py3-none-any",
    }
    if descriptor.defects or set(descriptor) != set(expected):
        raise ReleaseValidationError("wheel WHEEL descriptor has invalid fields")
    for name, value in expected.items():
        if _single_metadata_header(descriptor, name, context="wheel WHEEL") != value:
            raise ReleaseValidationError(f"wheel WHEEL {name} is invalid")


def _validate_entry_points(contents: bytes, *, context: str) -> None:
    parser = configparser.ConfigParser(interpolation=None, strict=True)
    parser.optionxform = str
    try:
        parser.read_string(contents.decode("utf-8"))
    except (UnicodeError, configparser.Error) as exc:
        raise ReleaseValidationError(f"{context} entry_points.txt is malformed") from exc
    if parser.defaults() or parser.sections() != ["console_scripts"]:
        raise ReleaseValidationError(f"{context} entry_points.txt has unexpected sections")
    if dict(parser.items("console_scripts", raw=True)) != CONSOLE_ENTRY_POINTS:
        raise ReleaseValidationError(
            f"{context} console entry points do not match the release contract"
        )


def _validate_wheel_record(
    archive: zipfile.ZipFile,
    *,
    record_name: str,
    expected_members: set[str],
) -> None:
    try:
        record_text = archive.read(record_name).decode("utf-8")
    except UnicodeError as exc:
        raise ReleaseValidationError("wheel RECORD is not UTF-8") from exc
    rows = tuple(csv.reader(io.StringIO(record_text, newline="")))
    if any(len(row) != 3 for row in rows):
        raise ReleaseValidationError("wheel RECORD contains an invalid row")
    by_name: dict[str, tuple[str, str]] = {}
    for name, digest, size in rows:
        if name in by_name:
            raise ReleaseValidationError(f"wheel RECORD contains duplicate path: {name}")
        by_name[name] = (digest, size)
    if set(by_name) != expected_members:
        raise ReleaseValidationError("wheel RECORD paths do not match the exact wheel payload")
    for name in sorted(expected_members):
        digest, size = by_name[name]
        if name == record_name:
            if digest or size:
                raise ReleaseValidationError("wheel RECORD must leave its own hash and size empty")
            continue
        contents = archive.read(name)
        encoded_digest = base64.urlsafe_b64encode(hashlib.sha256(contents).digest()).rstrip(b"=")
        if digest != f"sha256={encoded_digest.decode('ascii')}" or size != str(len(contents)):
            raise ReleaseValidationError(f"wheel RECORD does not authenticate {name}")


def _sdist_parent_directories(files: set[str], *, root: str) -> set[str]:
    directories = {root}
    root_path = PurePosixPath(root)
    for name in files:
        parent = PurePosixPath(name).parent
        while parent != PurePosixPath("."):
            directories.add(parent.as_posix())
            if parent == root_path:
                break
            parent = parent.parent
    return directories


def _read_tar_member(archive: tarfile.TarFile, name: str) -> bytes:
    member = archive.getmember(name)
    contents = archive.extractfile(member)
    if contents is None:
        raise ReleaseValidationError(f"cannot read sdist member: {name}")
    with contents:
        return contents.read()


def _validate_sdist_sources_manifest(contents: bytes, *, expected_sources: set[str]) -> None:
    try:
        text = contents.decode("utf-8")
    except UnicodeError as exc:
        raise ReleaseValidationError("sdist SOURCES.txt is not UTF-8") from exc
    lines = tuple(text.splitlines())
    if "\r" in text or not lines or "" in lines or len(lines) != len(set(lines)):
        raise ReleaseValidationError("sdist SOURCES.txt is malformed")
    if set(lines) != expected_sources:
        raise ReleaseValidationError("sdist SOURCES.txt does not match the exact source payload")


def stage_release_source(
    destination: Path,
    *,
    source_payloads: Mapping[str, bytes] | None = None,
) -> None:
    payloads = release_source_payloads() if source_payloads is None else source_payloads
    normalized: dict[PurePosixPath, bytes] = {}
    directories: set[PurePosixPath] = set()
    for relative, contents in payloads.items():
        if type(relative) is not str or type(contents) is not bytes:
            raise ReleaseValidationError("release source payload is invalid")
        _validate_release_source_name(relative)
        path = PurePosixPath(relative)
        if path.as_posix() != relative or path in normalized:
            raise ReleaseValidationError("release source payload path is not canonical")
        normalized[path] = contents
        directories.update(parent for parent in path.parents if parent != PurePosixPath("."))
    if set(normalized) & directories:
        raise ReleaseValidationError("release source payload has a file-directory collision")
    _create_staging_directory(destination)
    for relative in sorted(directories, key=lambda path: (len(path.parts), path.as_posix())):
        _create_staging_directory(destination.joinpath(*relative.parts))
    for relative, contents in sorted(normalized.items(), key=lambda item: item[0].as_posix()):
        _write_staged_regular_file(destination.joinpath(*relative.parts), contents)


def _create_staging_directory(path: Path) -> None:
    descriptor = -1
    try:
        path.mkdir(mode=0o755)
        descriptor = os.open(
            path,
            os.O_RDONLY
            | getattr(os, "O_DIRECTORY", 0)
            | getattr(os, "O_CLOEXEC", 0)
            | getattr(os, "O_NOFOLLOW", 0),
        )
        os.fchmod(descriptor, 0o755)
        opened = os.fstat(descriptor)
        named = path.lstat()
    except OSError as exc:
        raise ReleaseValidationError("cannot create the canonical release staging tree") from exc
    finally:
        if descriptor >= 0:
            os.close(descriptor)
    if (
        not stat.S_ISDIR(opened.st_mode)
        or stat.S_IMODE(opened.st_mode) != 0o755
        or opened.st_uid != os.geteuid()
        or (opened.st_dev, opened.st_ino) != (named.st_dev, named.st_ino)
    ):
        raise ReleaseValidationError("release staging directory identity is invalid")


def _write_staged_regular_file(path: Path, contents: bytes) -> None:
    descriptor = -1
    try:
        descriptor = os.open(
            path,
            os.O_WRONLY
            | os.O_CREAT
            | os.O_EXCL
            | getattr(os, "O_CLOEXEC", 0)
            | getattr(os, "O_NOFOLLOW", 0),
            0o644,
        )
        os.fchmod(descriptor, 0o644)
        remaining = memoryview(contents)
        while remaining:
            written = os.write(descriptor, remaining)
            if written <= 0:
                raise ReleaseValidationError("release source staging write made no progress")
            remaining = remaining[written:]
        opened = os.fstat(descriptor)
        named = path.lstat()
    except OSError as exc:
        raise ReleaseValidationError("cannot write the canonical release staging tree") from exc
    finally:
        if descriptor >= 0:
            os.close(descriptor)
    if (
        not stat.S_ISREG(opened.st_mode)
        or stat.S_IMODE(opened.st_mode) != 0o644
        or opened.st_uid != os.geteuid()
        or opened.st_nlink != 1
        or opened.st_size != len(contents)
        or (opened.st_dev, opened.st_ino) != (named.st_dev, named.st_ino)
    ):
        raise ReleaseValidationError("release staging file identity is invalid")


def release_source_payloads() -> dict[str, bytes]:
    payloads: dict[str, bytes] = {}
    for relative, source in release_source_files().items():
        try:
            payloads[relative] = source.read_bytes()
        except OSError as exc:
            raise ReleaseValidationError(f"cannot read release source {source}: {exc}") from exc
    return payloads


def release_source_payloads_from_git(runtime_pin: str) -> dict[str, bytes]:
    """Load the exact package whitelist from one immutable Core commit."""
    listing = _git_bytes(
        "ls-tree",
        "-rz",
        "--full-tree",
        runtime_pin,
        "--",
        "pyproject.toml",
        "README.md",
        *CORE_LEGAL_SOURCE_FILES,
        "branespace",
    )
    objects_by_path: dict[str, str] = {}
    for raw_record in listing.split(b"\0"):
        if not raw_record:
            continue
        try:
            descriptor, encoded_path = raw_record.split(b"\t", 1)
            mode, object_type, object_id = descriptor.decode("ascii").split(" ")
            relative = encoded_path.decode("utf-8")
        except (UnicodeError, ValueError) as exc:
            raise ReleaseValidationError("Git returned a malformed release tree") from exc
        if mode != "100644" or object_type != "blob":
            raise ReleaseValidationError(f"release Git tree contains an unsafe entry: {relative}")
        if relative in CORE_SOURCE_ONLY_DOCUMENTS:
            continue
        _validate_release_source_name(relative)
        if relative in objects_by_path:
            raise ReleaseValidationError(f"release Git tree repeats a path: {relative}")
        objects_by_path[relative] = object_id
    if not {"README.md", "pyproject.toml", *CORE_LEGAL_SOURCE_FILES}.issubset(objects_by_path):
        raise ReleaseValidationError("release Git tree is missing required project metadata")
    if not any(name.startswith("branespace/") for name in objects_by_path):
        raise ReleaseValidationError("release Git tree has no Branespace package")
    blobs = _git_blob_payloads(tuple(sorted(set(objects_by_path.values()))))
    return {name: blobs[object_id] for name, object_id in sorted(objects_by_path.items())}


def release_source_files() -> dict[str, Path]:
    files = {
        relative: REPOSITORY_ROOT / relative
        for relative in ("pyproject.toml", "README.md", *CORE_LEGAL_SOURCE_FILES)
    }
    package_root = REPOSITORY_ROOT / "branespace"
    if package_root.is_symlink() or not package_root.is_dir():
        raise ReleaseValidationError(f"release package root is unavailable: {package_root}")
    for source in sorted(package_root.rglob("*"), key=lambda item: item.as_posix()):
        if source.is_symlink():
            raise ReleaseValidationError(f"release source contains a symlink: {source}")
        if not source.is_file():
            continue
        if "__pycache__" in source.parts or source.name == ".DS_Store" or source.suffix == ".pyc":
            continue
        relative = source.relative_to(REPOSITORY_ROOT)
        if relative.as_posix() in CORE_SOURCE_ONLY_DOCUMENTS:
            continue
        _validate_release_source_name(relative.as_posix())
        files[relative.as_posix()] = source
    return dict(sorted(files.items()))


def _validate_release_source_name(relative: str) -> None:
    path = PurePosixPath(relative)
    if (
        not relative
        or "\0" in relative
        or path.is_absolute()
        or ".." in path.parts
        or "\\" in relative
    ):
        raise ReleaseValidationError(f"unsafe release source path: {relative!r}")
    if relative in {"README.md", "pyproject.toml", *CORE_LEGAL_SOURCE_FILES}:
        return
    if not relative.startswith("branespace/"):
        raise ReleaseValidationError(f"source is outside the release whitelist: {relative}")
    is_migration = path.suffix == ".sql" and any(
        path.is_relative_to(root) for root in CORE_MIGRATION_ROOTS
    )
    if (
        path.suffix != ".py"
        and not is_migration
        and relative not in CORE_DATABASE_PROFILE_FILES
        and relative not in CORE_ONBOARDING_POLICY_FILES
    ):
        raise ReleaseValidationError(f"unclassified package data in release source: {relative}")


def _git_bytes(*arguments: str, input_bytes: bytes | None = None) -> bytes:
    authority = git_object_authority_snapshot(REPOSITORY_ROOT)
    contents = run_captured_process_bytes(
        (
            trusted_git_executable(),
            "-C",
            str(REPOSITORY_ROOT),
            "--literal-pathspecs",
            *arguments,
        ),
        cwd=REPOSITORY_ROOT,
        environment=trusted_git_environment(),
        timeout_seconds=60,
        label="release Git object inspection",
        maximum_bytes=64 * 1024 * 1024,
        input_bytes=input_bytes,
    )
    require_git_object_authority_current(REPOSITORY_ROOT, authority)
    return contents


def _git_blob_payloads(object_ids: Sequence[str]) -> dict[str, bytes]:
    request = b"".join(f"{object_id}\n".encode("ascii") for object_id in object_ids)
    response = _git_bytes("cat-file", "--batch", input_bytes=request)
    payloads: dict[str, bytes] = {}
    cursor = 0
    for requested_id in object_ids:
        header_end = response.find(b"\n", cursor)
        if header_end < 0:
            raise ReleaseValidationError("Git returned a truncated release blob stream")
        try:
            found_id, object_type, encoded_size = (
                response[cursor:header_end].decode("ascii").split()
            )
            size = int(encoded_size)
        except (UnicodeError, ValueError) as exc:
            raise ReleaseValidationError("Git returned a malformed release blob header") from exc
        payload_start = header_end + 1
        payload_end = payload_start + size
        if (
            found_id != requested_id
            or object_type != "blob"
            or payload_end >= len(response)
            or response[payload_end : payload_end + 1] != b"\n"
        ):
            raise ReleaseValidationError("Git returned an invalid release blob")
        payloads[requested_id] = response[payload_start:payload_end]
        cursor = payload_end + 1
    if cursor != len(response):
        raise ReleaseValidationError("Git returned unexpected release blob bytes")
    return payloads


def _reject_excluded_package_payload(
    names: Sequence[str],
    *,
    prefix: str,
    archive_name: str,
) -> None:
    # The exact member and source-byte checks above bind every migration to the
    # inspected source revision; a historical migration count is not its source.
    excluded_prefixes = tuple(f"{prefix}{value}/" for value in ("tests", "plugins", "shell"))
    for name in names:
        if name.startswith(excluded_prefixes) or ".git/" in name:
            raise ReleaseValidationError(f"{archive_name} contains excluded source: {name}")
        if name.endswith((".pyc", ".DS_Store")) or "/__pycache__/" in name:
            raise ReleaseValidationError(f"{archive_name} contains a cache file: {name}")


def _validate_archive_names(names: Sequence[str], *, archive_name: str) -> None:
    if len(names) != len(set(names)):
        raise ReleaseValidationError(f"{archive_name} contains duplicate paths")
    for name in names:
        path = PurePosixPath(name)
        if not name or name.startswith("/") or "\\" in name or ".." in path.parts:
            raise ReleaseValidationError(f"{archive_name} contains an unsafe path: {name!r}")


def write_checksums(path: Path, artifacts: Sequence[Path]) -> None:
    lines = [f"{sha256_file(artifact)}  {artifact.name}\n" for artifact in sorted(artifacts)]
    path.write_text("".join(lines), encoding="ascii")


def validate_checksums(artifacts: ReleaseArtifacts) -> None:
    expected = "".join(
        f"{sha256_file(path)}  {path.name}\n"
        for path in sorted((artifacts.sdist, artifacts.wheel), key=lambda item: item.name)
    )
    try:
        found = artifacts.checksums.read_text(encoding="ascii")
    except (OSError, UnicodeError) as exc:
        raise ReleaseValidationError(f"cannot read {artifacts.checksums}: {exc}") from exc
    if found != expected:
        raise ReleaseValidationError("SHA256SUMS does not match the release artifacts")


def sha256_file(path: Path) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as stream:
        for chunk in iter(lambda: stream.read(1024 * 1024), b""):
            digest.update(chunk)
    return digest.hexdigest()
