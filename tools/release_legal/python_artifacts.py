"""Safe Python wheel and Core sdist compliance inspection."""

from __future__ import annotations

import hashlib
import io
import re
import stat
import tarfile
import unicodedata
import zipfile
from email import policy
from email.message import Message
from email.parser import BytesParser
from math import prod
from pathlib import PurePosixPath

from tools.release_legal.licenses import (
    canonical_project_license,
    declared_license,
    is_conventional_legal_path,
    legal_text,
    select_license,
)
from tools.release_legal.locks import canonical_distribution_name
from tools.release_legal.model import (
    CoreArtifact,
    LockCoordinate,
    ReleaseLegalError,
    WheelComponent,
)

_MAX_ARCHIVE_MEMBERS = 16_384
_MAX_MEMBER_BYTES = 64 * 1024 * 1024
_MAX_UNCOMPRESSED_BYTES = 512 * 1024 * 1024
_TAG_PART = re.compile(r"[A-Za-z0-9_]+(?:\.[A-Za-z0-9_]+)*")
_BUILD_TAG = re.compile(r"[0-9][A-Za-z0-9_]*")
_EXPECTED_CORE_REQUIREMENTS = frozenset(
    {
        'build<1.6.0,>=1.5.0; extra == "dev"',
        'fastapi<0.137.0,>=0.136.3; extra == "dev"',
        'httpx<0.29.0,>=0.28.1; extra == "dev"',
        'httpx2<2.4.0,>=2.3.0; extra == "dev"',
        'pydantic<2.14.0,>=2.13.4; extra == "dev"',
        'ruff<0.16.0,>=0.15.16; extra == "dev"',
        'setuptools<84.0.0,>=83.0.0; extra == "dev"',
        'starlette<1.3.0,>=1.2.1; extra == "dev"',
        'uvicorn<0.50.0,>=0.49.0; extra == "dev"',
        'fastapi<0.137.0,>=0.136.3; extra == "server"',
        'pydantic<2.14.0,>=2.13.4; extra == "server"',
        'starlette<1.3.0,>=1.2.1; extra == "server"',
        'uvicorn<0.50.0,>=0.49.0; extra == "server"',
    }
)
_REQUIREMENT_NAME = re.compile(r"[A-Za-z0-9](?:[A-Za-z0-9._-]*[A-Za-z0-9])?")


def inspect_locked_wheel(
    coordinate: LockCoordinate,
    contents: bytes,
    *,
    scope: str,
) -> WheelComponent:
    """Validate one lock-authenticated wheel and return its legal metadata."""

    return _inspect_wheel_component(
        coordinate,
        contents,
        scope=scope,
        project_license=False,
    )


def _inspect_wheel_component(
    coordinate: LockCoordinate,
    contents: bytes,
    *,
    scope: str,
    project_license: bool,
) -> WheelComponent:
    if scope not in {"runtime", "build"}:
        raise ReleaseLegalError("Python dependency scope is invalid")
    if hashlib.sha256(contents).hexdigest() != coordinate.sha256:
        raise ReleaseLegalError("dependency wheel bytes do not match their locked SHA-256")
    payloads = _wheel_payloads(contents)
    filename_tags = _wheel_filename_tags(coordinate)
    dist_info, metadata, wheel_metadata = _wheel_metadata(
        payloads,
        expected_name=coordinate.name,
        expected_version=coordinate.version,
    )
    tags = tuple(sorted(set(wheel_metadata.get_all("Tag", []))))
    # Equal cardinality plus membership proves exact coverage without expanding an
    # untrusted filename's potentially enormous Cartesian product.
    if len(tags) != prod(map(len, filename_tags)) or any(not _valid_tag(item) for item in tags):
        raise ReleaseLegalError("wheel filename tags do not match WHEEL metadata")
    for tag in tags:
        if any(
            value not in allowed
            for value, allowed in zip(tag.split("-"), filename_tags, strict=True)
        ):
            raise ReleaseLegalError("wheel filename tags do not match WHEEL metadata")
    declared = declared_license(metadata)
    selected = canonical_project_license(declared) if project_license else select_license(declared)
    legal = _wheel_legal_texts(payloads, dist_info=dist_info, metadata=metadata)
    embedded = _embedded_cyclonedx(payloads, dist_info=dist_info, name=coordinate.name)
    return WheelComponent(
        coordinate=coordinate,
        scope=scope,
        declared_license=declared,
        selected_license=selected,
        tags=tags,
        legal_texts=legal,
        embedded_cyclonedx=embedded,
    )


def inspect_core_wheel(filename: str, contents: bytes, *, strict_public: bool) -> CoreArtifact:
    """Inspect the exact Branespace Core wheel as a redistributed artifact."""

    coordinate = _core_wheel_coordinate(filename, contents)
    component = _inspect_wheel_component(
        coordinate,
        contents,
        scope="runtime",
        project_license=True,
    )
    if component.embedded_cyclonedx is not None:
        raise ReleaseLegalError("Core wheel contains an unowned embedded dependency SBOM")
    _validate_core_legal(component.legal_texts, strict_public=strict_public)
    payloads = _wheel_payloads(contents)
    _, metadata, _ = _wheel_metadata(
        payloads,
        expected_name=component.coordinate.name,
        expected_version=component.coordinate.version,
    )
    requires_python, provides_extra, requires_dist = _core_dependency_metadata(metadata)
    return CoreArtifact(
        kind="wheel",
        filename=filename,
        name=coordinate.name,
        version=coordinate.version,
        sha256=coordinate.sha256,
        size=len(contents),
        declared_license=component.declared_license,
        selected_license=component.selected_license,
        legal_texts=component.legal_texts,
        requires_python=requires_python,
        provides_extra=provides_extra,
        requires_dist=requires_dist,
    )


def inspect_core_sdist(filename: str, contents: bytes, *, strict_public: bool) -> CoreArtifact:
    """Inspect a bounded gzip Core source archive without extracting it."""

    if (
        type(filename) is not str
        or not filename.startswith("branespace-")
        or not filename.endswith(".tar.gz")
    ):
        raise ReleaseLegalError("Core sdist filename is invalid")
    version = filename.removeprefix("branespace-").removesuffix(".tar.gz")
    if not version or "/" in version or "\\" in version or "-" in version:
        raise ReleaseLegalError("Core sdist version coordinate is invalid")
    root = f"branespace-{version}"
    payloads = _sdist_payloads(contents, expected_root=root)
    metadata_path = f"{root}/PKG-INFO"
    metadata_bytes = payloads.get(metadata_path)
    if metadata_bytes is None:
        raise ReleaseLegalError("Core sdist is missing PKG-INFO")
    metadata = _metadata(metadata_bytes, expected_name="branespace", expected_version=version)
    declared = declared_license(metadata)
    selected = canonical_project_license(declared)
    legal = _sdist_legal_texts(payloads, root=root, metadata=metadata)
    _validate_core_legal(legal, strict_public=strict_public)
    requires_python, provides_extra, requires_dist = _core_dependency_metadata(metadata)
    return CoreArtifact(
        kind="sdist",
        filename=filename,
        name="branespace",
        version=version,
        sha256=hashlib.sha256(contents).hexdigest(),
        size=len(contents),
        declared_license=declared,
        selected_license=selected,
        legal_texts=legal,
        requires_python=requires_python,
        provides_extra=provides_extra,
        requires_dist=requires_dist,
    )


def validate_core_pair(wheel: CoreArtifact, sdist: CoreArtifact) -> None:
    """Bind both Core artifacts to one version and one exact project legal corpus."""

    if (
        wheel.kind != "wheel"
        or sdist.kind != "sdist"
        or wheel.name != "branespace"
        or sdist.name != wheel.name
        or sdist.version != wheel.version
        or sdist.declared_license != wheel.declared_license
        or sdist.selected_license != wheel.selected_license
        or _legal_digest_inventory(sdist.legal_texts) != _legal_digest_inventory(wheel.legal_texts)
        or sdist.requires_python != wheel.requires_python
        or sdist.provides_extra != wheel.provides_extra
        or sdist.requires_dist != wheel.requires_dist
    ):
        raise ReleaseLegalError("Core wheel and sdist project identities do not match exactly")


def validate_core_dependency_closure(
    artifact: CoreArtifact,
    runtime: tuple[WheelComponent, ...],
    build_only: tuple[WheelComponent, ...],
) -> None:
    """Cross-check exact Core direct extras against its qualified lock closures."""

    requirements = {_requirement_coordinate(value) for value in artifact.requires_dist}
    server_direct = {name for name, extra in requirements if extra == "server"}
    dev_direct = {name for name, extra in requirements if extra == "dev"}
    runtime_names = {item.coordinate.name for item in runtime}
    dev_names = runtime_names | {
        item.coordinate.name for item in build_only if item.coordinate.name != "pip"
    }
    if not server_direct <= runtime_names or not dev_direct <= dev_names:
        raise ReleaseLegalError("Core direct dependency metadata escapes its qualified locks")


def _core_wheel_coordinate(filename: str, contents: bytes) -> LockCoordinate:
    parts = _split_wheel_filename(filename)
    name = canonical_distribution_name(parts[0])
    version = parts[1]
    if name != "branespace":
        raise ReleaseLegalError("Core wheel distribution name is invalid")
    return LockCoordinate(
        name=name,
        version=version,
        filename=filename,
        sha256=hashlib.sha256(contents).hexdigest(),
        url=None,
    )


def _wheel_filename_tags(coordinate: LockCoordinate) -> tuple[frozenset[str], ...]:
    parts = _split_wheel_filename(coordinate.filename)
    if canonical_distribution_name(parts[0]) != coordinate.name or parts[1] != coordinate.version:
        raise ReleaseLegalError("locked wheel filename name/version does not match the lock")
    return tuple(frozenset(part.split(".")) for part in parts[-3:])


def _split_wheel_filename(filename: str) -> tuple[str, ...]:
    if (
        type(filename) is not str
        or filename != PurePosixPath(filename).name
        or "\\" in filename
        or not filename.endswith(".whl")
    ):
        raise ReleaseLegalError("wheel filename is invalid")
    parts = tuple(filename[:-4].split("-"))
    if len(parts) not in {5, 6}:
        raise ReleaseLegalError("wheel filename coordinate count is invalid")
    name, version = parts[:2]
    build = parts[2] if len(parts) == 6 else None
    python_tag, abi_tag, platform_tag = parts[-3:]
    if (
        not name
        or not version
        or (build is not None and _BUILD_TAG.fullmatch(build) is None)
        or any(_TAG_PART.fullmatch(item) is None for item in (python_tag, abi_tag, platform_tag))
    ):
        raise ReleaseLegalError("wheel filename tags are invalid")
    return parts


def _wheel_payloads(contents: bytes) -> dict[str, bytes]:
    try:
        archive = zipfile.ZipFile(io.BytesIO(contents))
    except (ValueError, zipfile.BadZipFile, zipfile.LargeZipFile) as exc:
        raise ReleaseLegalError("wheel is not a valid ZIP archive") from exc
    payloads: dict[str, bytes] = {}
    aliases: set[str] = set()
    aggregate = 0
    try:
        infos = archive.infolist()
        if not infos or len(infos) > _MAX_ARCHIVE_MEMBERS:
            raise ReleaseLegalError("wheel member count is invalid")
        for info in infos:
            path = _safe_archive_path(info.filename, directory=info.is_dir())
            folded = unicodedata.normalize("NFC", path).casefold()
            if path in payloads or folded in aliases or info.flag_bits & 0x1:
                raise ReleaseLegalError("wheel contains duplicate, aliased, or encrypted members")
            aliases.add(folded)
            _validate_zip_mode(info)
            if info.is_dir():
                continue
            if info.file_size < 0 or info.file_size > _MAX_MEMBER_BYTES:
                raise ReleaseLegalError("wheel member size is invalid")
            aggregate += info.file_size
            if aggregate > _MAX_UNCOMPRESSED_BYTES:
                raise ReleaseLegalError("wheel uncompressed size exceeds its bound")
            try:
                value = archive.read(info)
            except (OSError, RuntimeError, zipfile.BadZipFile) as exc:
                raise ReleaseLegalError("wheel member could not be authenticated") from exc
            if len(value) != info.file_size:
                raise ReleaseLegalError("wheel member size changed during inspection")
            payloads[path] = value
    finally:
        archive.close()
    return payloads


def _validate_zip_mode(info: zipfile.ZipInfo) -> None:
    mode = info.external_attr >> 16
    kind = stat.S_IFMT(mode)
    if info.compress_type not in {zipfile.ZIP_STORED, zipfile.ZIP_DEFLATED}:
        raise ReleaseLegalError("wheel uses an unsupported compression method")
    if info.is_dir():
        if kind not in {0, stat.S_IFDIR}:
            raise ReleaseLegalError("wheel directory has an unsafe type")
    elif kind not in {0, stat.S_IFREG}:
        raise ReleaseLegalError("wheel contains a symlink or non-regular member")


def _wheel_metadata(
    payloads: dict[str, bytes],
    *,
    expected_name: str,
    expected_version: str,
) -> tuple[str, Message, Message]:
    metadata_paths = [path for path in payloads if path.endswith(".dist-info/METADATA")]
    wheel_paths = [path for path in payloads if path.endswith(".dist-info/WHEEL")]
    if len(metadata_paths) != 1 or len(wheel_paths) != 1:
        raise ReleaseLegalError("wheel metadata inventory is invalid")
    dist_info = metadata_paths[0].removesuffix("/METADATA")
    expected_dist_info = f"{expected_name.replace('-', '_')}-{expected_version}.dist-info"
    if dist_info != expected_dist_info or wheel_paths[0] != f"{dist_info}/WHEEL":
        raise ReleaseLegalError("wheel dist-info identity does not match its locked coordinate")
    metadata = _metadata(
        payloads[metadata_paths[0]],
        expected_name=expected_name,
        expected_version=expected_version,
    )
    wheel_metadata = _parse_message(payloads[wheel_paths[0]], label="WHEEL metadata")
    wheel_versions = wheel_metadata.get_all("Wheel-Version", [])
    pure = wheel_metadata.get_all("Root-Is-Purelib", [])
    if (
        len(wheel_versions) != 1
        or not wheel_versions[0].startswith("1.")
        or pure
        not in [
            ["true"],
            ["false"],
        ]
    ):
        raise ReleaseLegalError("WHEEL metadata coordinates are invalid")
    return dist_info, metadata, wheel_metadata


def _metadata(contents: bytes, *, expected_name: str, expected_version: str) -> Message:
    metadata = _parse_message(contents, label="package METADATA")
    names = metadata.get_all("Name", [])
    versions = metadata.get_all("Version", [])
    if (
        len(names) != 1
        or canonical_distribution_name(names[0]) != expected_name
        or len(versions) != 1
        or versions[0] != expected_version
    ):
        raise ReleaseLegalError("package METADATA name/version is invalid")
    return metadata


def _parse_message(contents: bytes, *, label: str) -> Message:
    if type(contents) is not bytes or not contents or len(contents) > _MAX_MEMBER_BYTES:
        raise ReleaseLegalError(f"{label} bytes are invalid")
    try:
        message = BytesParser(policy=policy.compat32).parsebytes(contents)
    except (TypeError, ValueError) as exc:
        raise ReleaseLegalError(f"{label} could not be parsed") from exc
    if message.defects:
        raise ReleaseLegalError(f"{label} contains parser defects")
    return message


def _wheel_legal_texts(
    payloads: dict[str, bytes],
    *,
    dist_info: str,
    metadata: Message,
) -> tuple:
    declared_paths = _declared_legal_paths(metadata)
    selected: set[str] = set()
    for relative in declared_paths:
        candidates = [f"{dist_info}/{relative}"]
        if not relative.startswith("licenses/"):
            candidates.insert(0, f"{dist_info}/licenses/{relative}")
        found = [candidate for candidate in candidates if candidate in payloads]
        if len(found) != 1:
            raise ReleaseLegalError("wheel declared legal file is missing or aliased")
        selected.add(found[0])
    selected.update(
        path
        for path in payloads
        if path.startswith(f"{dist_info}/") and is_conventional_legal_path(path)
    )
    legal = tuple(legal_text(payloads[path], source_path=path) for path in sorted(selected))
    if not legal or not any("license" in item.kinds for item in legal):
        raise ReleaseLegalError("wheel has no exact embedded license text")
    return legal


def _embedded_cyclonedx(payloads: dict[str, bytes], *, dist_info: str, name: str) -> bytes | None:
    paths = sorted(path for path in payloads if path.startswith(f"{dist_info}/sboms/"))
    if name == "pydantic-core":
        expected = f"{dist_info}/sboms/pydantic-core.cyclonedx.json"
        if paths != [expected]:
            raise ReleaseLegalError("pydantic-core embedded CycloneDX inventory is invalid")
        return payloads[expected]
    return None


def _sdist_payloads(contents: bytes, *, expected_root: str) -> dict[str, bytes]:
    try:
        with tarfile.open(fileobj=io.BytesIO(contents), mode="r:gz") as archive:
            return _read_sdist_payloads(archive, expected_root=expected_root)
    except (tarfile.TarError, OSError) as exc:
        raise ReleaseLegalError("Core sdist is not a valid gzip tar archive") from exc


def _read_sdist_payloads(
    archive: tarfile.TarFile,
    *,
    expected_root: str,
) -> dict[str, bytes]:
    payloads: dict[str, bytes] = {}
    aliases: set[str] = set()
    aggregate = 0
    members = archive.getmembers()
    if not members or len(members) > _MAX_ARCHIVE_MEMBERS:
        raise ReleaseLegalError("Core sdist member count is invalid")
    for member in members:
        path = _safe_archive_path(member.name, directory=member.isdir())
        if path != expected_root and not path.startswith(f"{expected_root}/"):
            raise ReleaseLegalError("Core sdist archive root is invalid")
        folded = unicodedata.normalize("NFC", path).casefold()
        if folded in aliases or not (member.isdir() or member.isfile()):
            raise ReleaseLegalError("Core sdist contains aliases, links, or non-regular members")
        aliases.add(folded)
        if member.isdir():
            continue
        if member.size < 0 or member.size > _MAX_MEMBER_BYTES:
            raise ReleaseLegalError("Core sdist member size is invalid")
        aggregate += member.size
        if aggregate > _MAX_UNCOMPRESSED_BYTES:
            raise ReleaseLegalError("Core sdist uncompressed size exceeds its bound")
        stream = archive.extractfile(member)
        if stream is None:
            raise ReleaseLegalError("Core sdist regular member is unreadable")
        value = stream.read(_MAX_MEMBER_BYTES + 1)
        if len(value) != member.size:
            raise ReleaseLegalError("Core sdist member size changed during inspection")
        payloads[path] = value
    return payloads


def _sdist_legal_texts(
    payloads: dict[str, bytes],
    *,
    root: str,
    metadata: Message,
) -> tuple:
    declared_paths = _declared_legal_paths(metadata)
    selected: set[str] = set()
    for relative in declared_paths:
        path = f"{root}/{relative}"
        if path not in payloads:
            raise ReleaseLegalError("Core sdist declared legal file is missing")
        selected.add(path)
    selected.update(
        path
        for path in payloads
        if path.startswith(f"{root}/")
        and len(PurePosixPath(path).parts) <= 3
        and is_conventional_legal_path(path)
    )
    legal = tuple(legal_text(payloads[path], source_path=path) for path in sorted(selected))
    if not legal or not any("license" in item.kinds for item in legal):
        raise ReleaseLegalError("Core sdist has no exact project license text")
    return legal


def _declared_legal_paths(metadata: Message) -> tuple[str, ...]:
    result: set[str] = set()
    for value in metadata.get_all("License-File", []):
        path = _safe_archive_path(value, directory=False)
        if path in result:
            raise ReleaseLegalError("package declares a duplicate legal file")
        if not is_conventional_legal_path(path):
            raise ReleaseLegalError("package declares an unrecognized legal file")
        result.add(path)
    return tuple(sorted(result))


def _validate_core_legal(legal: tuple, *, strict_public: bool) -> None:
    if not any("license" in item.kinds for item in legal):
        raise ReleaseLegalError("Core artifact has no exact project license")
    if strict_public and not any("notice" in item.kinds for item in legal):
        raise ReleaseLegalError("public Core artifact is missing NOTICE")


def _legal_digest_inventory(legal: tuple) -> tuple[tuple[str, str], ...]:
    return tuple(sorted((kind, item.sha256) for item in legal for kind in item.kinds))


def _core_dependency_metadata(metadata: Message) -> tuple[str, tuple[str, ...], tuple[str, ...]]:
    metadata_versions = metadata.get_all("Metadata-Version", [])
    requires_python = metadata.get_all("Requires-Python", [])
    extras = tuple(metadata.get_all("Provides-Extra", []))
    requirements = tuple(metadata.get_all("Requires-Dist", []))
    if (
        metadata_versions != ["2.4"]
        or len(requires_python) != 1
        or {item.strip() for item in requires_python[0].split(",")} != {">=3.14", "<3.15"}
        or len(extras) != 2
        or set(extras) != {"dev", "server"}
        or len(requirements) != len(_EXPECTED_CORE_REQUIREMENTS)
        or frozenset(requirements) != _EXPECTED_CORE_REQUIREMENTS
    ):
        raise ReleaseLegalError("Core optional/direct dependency metadata is not exact")
    return requires_python[0], tuple(sorted(extras)), tuple(sorted(requirements))


def _requirement_coordinate(value: str) -> tuple[str, str]:
    name_match = _REQUIREMENT_NAME.match(value)
    extra_match = re.fullmatch(r'.+; extra == "(dev|server)"', value)
    if name_match is None or extra_match is None:
        raise ReleaseLegalError("Core direct dependency metadata is invalid")
    return canonical_distribution_name(name_match.group()), extra_match.group(1)


def _safe_archive_path(value: str, *, directory: bool) -> str:
    if type(value) is not str or not value or "\\" in value:
        raise ReleaseLegalError("archive member path is invalid")
    stripped = value[:-1] if directory and value.endswith("/") else value
    if not stripped or stripped != unicodedata.normalize("NFC", stripped):
        raise ReleaseLegalError("archive member path is not normalized")
    path = PurePosixPath(stripped)
    if path.is_absolute() or any(part in {"", ".", ".."} for part in path.parts):
        raise ReleaseLegalError("archive member path is unsafe")
    return path.as_posix()


def _valid_tag(value: str) -> bool:
    parts = value.split("-")
    return (
        len(parts) == 3
        and "." not in value
        and all(_TAG_PART.fullmatch(item) is not None for item in parts)
    )


__all__ = (
    "inspect_core_sdist",
    "inspect_core_wheel",
    "inspect_locked_wheel",
    "validate_core_dependency_closure",
    "validate_core_pair",
)
