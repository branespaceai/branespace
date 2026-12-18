"""Filesystem custody, normalized archive I/O, and validation for Web Shell artifacts."""

from __future__ import annotations

import gzip
import importlib.util
import io
import json
import os
import stat
import sys
import tarfile
import tempfile
import zlib
from dataclasses import dataclass
from pathlib import Path, PurePosixPath
from types import ModuleType
from typing import Any

from tools.release_foundation.errors import ReleaseValidationError
from tools.release_foundation.process import run_captured_process_bytes
from tools.release_foundation.repository import (
    git_object_authority_snapshot,
    require_git_object_authority_current,
    verify_exact_pinned_worktree,
)
from tools.release_foundation.trusted_tools import (
    trusted_git_environment,
    trusted_git_executable,
)
from tools.web_shell.artifact._web_shell_artifact_legal import (
    ArtifactLegalError,
    validate_captured_legal_bundle,
    validate_receipt_legal_correlations,
)
from tools.web_shell.artifact._web_shell_artifact_primitives import (
    reject_json_number as _reject_number,
)
from tools.web_shell.artifact._web_shell_artifact_primitives import (
    sha256,
    stable_state,
)
from tools.web_shell.artifact._web_shell_artifact_primitives import (
    unique_json_object as _unique_object,
)
from tools.web_shell.artifact._web_shell_artifact_source import (
    ArtifactSourceError,
    validate_source_package_input_bytes,
)
from tools.web_shell.artifact.web_shell_build_receipt import (
    QualifiedBuildReceiptError,
    validate_qualified_build_receipt_bytes,
)
from tools.web_shell.legal.web_shell_legal import _ProjectLegalPolicy
from tools.web_shell.legal.web_shell_legal_support import FileRecord, record_tree_digest

sys.dont_write_bytecode = True

REPOSITORY_ROOT = Path(__file__).resolve().parents[3]
SERVER_SOURCE_DIRECTORY = REPOSITORY_ROOT / "shell/runtime"
RUNTIME_CONTRACT_PATH = SERVER_SOURCE_DIRECTORY / "_web_shell_artifact.py"
INTEGRATION_CONTRACT_SOURCE_PATH = (
    REPOSITORY_ROOT / "docs/release/0.1.0rc1-web-shell-integration-v2.md"
)
SCHEMA_PATH = REPOSITORY_ROOT / "docs/release/schemas/web-shell-artifact-manifest-v1.schema.json"
ARCHIVE_ROOT = "branespace-web-shell"
SOURCE_DATE_EPOCH = 0
MAX_ARCHIVE_BYTES = 128 * 1024 * 1024
MAX_UNCOMPRESSED_ARCHIVE_BYTES = 384 * 1024 * 1024
MAX_ARCHIVE_MEMBERS = 8192
MAX_GIT_HEAD_BYTES = 128

LEGAL_PATHS = {
    "license": "legal/LICENSE",
    "copyright": "legal/COPYRIGHT",
    "licensing": "legal/LICENSING.md",
    "notice": "legal/NOTICE",
    "third_party_notices": "legal/THIRD_PARTY_NOTICES",
}
_RUNTIME = None


class WebShellArtifactError(RuntimeError):
    """Web Shell artifact inputs or archive bytes are not safe and exact."""


@dataclass(frozen=True, slots=True)
class ArtifactIdentity:
    path: Path | None
    artifact_sha256: str
    manifest_sha256: str
    asset_tree_sha256: str
    manifest_bytes: bytes


def capture_clean_git_source_commit(repository: Path) -> str:
    """Derive exact HEAD only after descriptor-anchored worktree verification."""

    try:
        commit = _trusted_git_head(repository)
        root = verify_exact_pinned_worktree(repository, commit, "Web Shell source")
        confirmed = _trusted_git_head(root)
    except ReleaseValidationError as exc:
        raise WebShellArtifactError(
            "Web Shell source repository must be an exact clean Git checkout"
        ) from exc
    if confirmed != commit:
        raise WebShellArtifactError("Web Shell source HEAD changed during verification")
    return commit


def capture_server_sources(repository: Path, commit: str) -> dict[str, bytes]:
    """Read the fixed runtime files as data from the selected, verified product commit."""
    runtime = runtime_module()
    try:
        return {
            name: _source_git_bytes(
                repository,
                "cat-file",
                "blob",
                f"{commit}:shell/runtime/{name}",
                maximum=runtime.MAX_ASSET_FILE_BYTES,
            )
            for name in runtime.SERVER_SOURCE_PATHS
        }
    except ReleaseValidationError as exc:
        raise WebShellArtifactError(
            "Web Shell server source is unavailable at the selected commit"
        ) from exc


def validate_manifest_bytes(contents: bytes) -> dict[str, object]:
    """Validate exact manifest bytes through the production runtime contract."""

    runtime = runtime_module()
    try:
        return runtime.load_manifest_bytes(contents)
    except runtime.ArtifactError as exc:
        raise WebShellArtifactError("Web Shell artifact manifest is invalid") from exc


def validate_artifact(
    path: Path,
    *,
    strict_public: bool = False,
    dependency_npm_cache: Path | None = None,
    dependency_node_modules: Path | None = None,
    _project_legal_policy: _ProjectLegalPolicy | None = None,
) -> ArtifactIdentity:
    """Validate one descriptor-read archive path and return its exact embedded identity."""

    compressed = read_regular_file(path, maximum=MAX_ARCHIVE_BYTES)
    identity = validate_artifact_bytes(
        compressed,
        strict_public=strict_public,
        dependency_npm_cache=dependency_npm_cache,
        dependency_node_modules=dependency_node_modules,
        _project_legal_policy=_project_legal_policy,
    )
    return ArtifactIdentity(
        path=path.resolve(),
        artifact_sha256=identity.artifact_sha256,
        manifest_sha256=identity.manifest_sha256,
        asset_tree_sha256=identity.asset_tree_sha256,
        manifest_bytes=identity.manifest_bytes,
    )


def validate_artifact_bytes(
    compressed: bytes,
    *,
    strict_public: bool = False,
    dependency_npm_cache: Path | None = None,
    dependency_node_modules: Path | None = None,
    _project_legal_policy: _ProjectLegalPolicy | None = None,
) -> ArtifactIdentity:
    """Validate already captured archive bytes without reopening a mutable path."""

    if _project_legal_policy is not None and not strict_public:
        raise WebShellArtifactError("project legal policy is only valid in strict-public mode")
    runtime = runtime_module()
    if type(compressed) is not bytes or not compressed or len(compressed) > MAX_ARCHIVE_BYTES:
        raise WebShellArtifactError("Web Shell artifact byte capture is invalid")
    raw_tar = _decompress_one_gzip_member(compressed)
    try:
        archive = tarfile.open(fileobj=io.BytesIO(raw_tar), mode="r:")  # noqa: SIM115
    except tarfile.TarError as exc:
        raise WebShellArtifactError("Web Shell artifact is not a valid tar archive") from exc
    with archive:
        members = archive.getmembers()
        if not members or len(members) > MAX_ARCHIVE_MEMBERS:
            raise WebShellArtifactError("Web Shell artifact member count is invalid")
        names = tuple(member.name for member in members)
        if names != tuple(sorted(names)) or len(set(names)) != len(names):
            raise WebShellArtifactError("Web Shell artifact member inventory is not canonical")
        payloads: dict[str, bytes] = {}
        directories: set[str] = set()
        for member in members:
            _validate_member(member)
            if member.isdir():
                directories.add(member.name)
                continue
            extracted = archive.extractfile(member)
            if extracted is None:
                raise WebShellArtifactError("Web Shell artifact file is unreadable")
            contents = extracted.read(runtime.MAX_ASSET_FILE_BYTES + 1)
            if len(contents) != member.size or len(contents) > runtime.MAX_ASSET_FILE_BYTES:
                raise WebShellArtifactError("Web Shell artifact file size is invalid")
            payloads[member.name] = contents
        if archive.offset > len(raw_tar) or len(raw_tar) - archive.offset < 1024:
            raise WebShellArtifactError("Web Shell tar termination is invalid")
        if any(raw_tar[archive.offset :]):
            raise WebShellArtifactError("Web Shell tar has nonzero trailing data")

    normalized = io.BytesIO()
    _write_tar_stream(normalized, files=payloads, directories=directories)
    if normalized.getvalue() != compressed:
        raise WebShellArtifactError("Web Shell archive bytes are not canonical")

    manifest_name = f"{ARCHIVE_ROOT}/manifest.json"
    try:
        manifest_bytes = payloads[manifest_name]
        manifest = runtime.load_manifest_bytes(manifest_bytes)
    except KeyError as exc:
        raise WebShellArtifactError("Web Shell artifact manifest is missing") from exc
    except runtime.ArtifactError as exc:
        raise WebShellArtifactError("Web Shell artifact manifest is invalid") from exc
    if strict_public and any(value is None for value in manifest["legal"].values()):
        raise WebShellArtifactError("public Web Shell artifacts require every legal-file slot")
    if strict_public and (dependency_npm_cache is None or dependency_node_modules is None):
        raise WebShellArtifactError(
            "public Web Shell artifact validation requires exact dependency npm cache "
            "and node_modules"
        )
    if strict_public and manifest["build"]["qualified_build_receipt"] is None:
        raise WebShellArtifactError("public Web Shell artifacts require a qualified-build receipt")

    records = runtime.manifest_asset_records(manifest)
    server_records = runtime.manifest_server_records(manifest)
    expected_files = {manifest_name}
    expected_files.update(f"{ARCHIVE_ROOT}/{record.path}" for record in server_records)
    expected_files.update(f"{ARCHIVE_ROOT}/dist/{record.path}" for record in records)
    build = manifest["build"]
    expected_files.add(f"{ARCHIVE_ROOT}/{build['package_json_path']}")
    expected_files.add(f"{ARCHIVE_ROOT}/{build['package_lock_path']}")
    expected_files.add(f"{ARCHIVE_ROOT}/{build['dependency_sbom']['path']}")
    qualified_receipt = build["qualified_build_receipt"]
    if qualified_receipt is not None:
        expected_files.add(f"{ARCHIVE_ROOT}/{qualified_receipt['path']}")
    for value in manifest["legal"].values():
        if value is not None and "path" in value:
            expected_files.add(f"{ARCHIVE_ROOT}/{value['path']}")
    license_texts = manifest["legal"]["license_texts"]
    if license_texts is not None:
        expected_files.update(
            f"{ARCHIVE_ROOT}/{license_texts['root']}/{record['path']}"
            for record in license_texts["files"]
        )
    if set(payloads) != expected_files or directories != parent_directories(expected_files):
        raise WebShellArtifactError("Web Shell artifact inventory does not match its manifest")

    observed_records = tuple(
        runtime.AssetRecord(
            path=record.path,
            size=len(payloads[f"{ARCHIVE_ROOT}/dist/{record.path}"]),
            sha256=sha256(payloads[f"{ARCHIVE_ROOT}/dist/{record.path}"]),
        )
        for record in records
    )
    assets = manifest["assets"]
    if (
        observed_records != records
        or runtime.asset_tree_sha256(observed_records) != assets["tree_sha256"]
    ):
        raise WebShellArtifactError("Web Shell asset payload does not match its manifest")

    server = manifest["server"]
    observed_server_records = tuple(
        runtime.FileRecord(
            path=record.path,
            size=len(payloads[f"{ARCHIVE_ROOT}/{record.path}"]),
            sha256=sha256(payloads[f"{ARCHIVE_ROOT}/{record.path}"]),
        )
        for record in server_records
    )
    if (
        observed_server_records != server_records
        or runtime.record_tree_sha256(observed_server_records) != server["tree_sha256"]
    ):
        raise WebShellArtifactError("Web Shell server source tree does not match its manifest")
    package_json = payloads[f"{ARCHIVE_ROOT}/{build['package_json_path']}"]
    if sha256(package_json) != build["package_json_sha256"]:
        raise WebShellArtifactError("Web Shell package.json does not match its manifest")
    package_lock = payloads[f"{ARCHIVE_ROOT}/{build['package_lock_path']}"]
    if sha256(package_lock) != build["package_lock_sha256"]:
        raise WebShellArtifactError("Web Shell package lock does not match its manifest")
    validate_package_lock(package_lock)
    try:
        validate_source_package_input_bytes(package_json, package_lock)
    except ArtifactSourceError as exc:
        raise WebShellArtifactError("Web Shell package source payloads are invalid") from exc
    dependency_sbom = build["dependency_sbom"]
    sbom_bytes = payloads[f"{ARCHIVE_ROOT}/{dependency_sbom['path']}"]
    if sha256(sbom_bytes) != dependency_sbom["sha256"]:
        raise WebShellArtifactError("Web Shell dependency SBOM does not match its manifest")
    normalize_spdx_sbom(sbom_bytes)

    receipt_value: dict[str, object] | None = None
    if qualified_receipt is not None:
        receipt_bytes = payloads[f"{ARCHIVE_ROOT}/{qualified_receipt['path']}"]
        if (
            len(receipt_bytes) != qualified_receipt["size"]
            or sha256(receipt_bytes) != qualified_receipt["sha256"]
        ):
            raise WebShellArtifactError(
                "Web Shell qualified-build receipt does not match its manifest"
            )
        receipt_value = validate_artifact_receipt(
            receipt_bytes,
            source_commit=manifest["source"]["commit"],
            package_json=package_json,
            package_lock=package_lock,
            command=tuple(build["command"]),
            node=build["node"],
            npm=build["npm"],
            assets=assets,
            label="artifact inputs",
        )

    for slot, value in manifest["legal"].items():
        if value is None or slot == "license_texts":
            continue
        contents = payloads[f"{ARCHIVE_ROOT}/{value['path']}"]
        if len(contents) != value["size"] or sha256(contents) != value["sha256"]:
            raise WebShellArtifactError("Web Shell legal file does not match its manifest")
    if license_texts is not None:
        observed_license_records = tuple(
            runtime.FileRecord(
                path=record["path"],
                size=len(payloads[f"{ARCHIVE_ROOT}/{license_texts['root']}/{record['path']}"]),
                sha256=sha256(payloads[f"{ARCHIVE_ROOT}/{license_texts['root']}/{record['path']}"]),
            )
            for record in license_texts["files"]
        )
        if (
            tuple(record.as_manifest_value() for record in observed_license_records)
            != tuple(license_texts["files"])
            or runtime.record_tree_sha256(observed_license_records) != license_texts["tree_sha256"]
        ):
            raise WebShellArtifactError("Web Shell license texts do not match their manifest")

    if strict_public:
        dependency_manifest = manifest["legal"]["dependency_bundle_manifest"]
        bundle_payloads = {
            "manifest.json": payloads[f"{ARCHIVE_ROOT}/{dependency_manifest['path']}"],
            "sbom.spdx.json": sbom_bytes,
            "THIRD_PARTY_NOTICES.txt": payloads[
                f"{ARCHIVE_ROOT}/{manifest['legal']['third_party_notices']['path']}"
            ],
            "project/LICENSE.txt": payloads[
                f"{ARCHIVE_ROOT}/{manifest['legal']['license']['path']}"
            ],
            "project/COPYRIGHT.txt": payloads[
                f"{ARCHIVE_ROOT}/{manifest['legal']['copyright']['path']}"
            ],
            "project/LICENSING.md": payloads[
                f"{ARCHIVE_ROOT}/{manifest['legal']['licensing']['path']}"
            ],
            "project/NOTICE.txt": payloads[f"{ARCHIVE_ROOT}/{manifest['legal']['notice']['path']}"],
            **{
                f"licenses/{record['path']}": payloads[
                    f"{ARCHIVE_ROOT}/{license_texts['root']}/{record['path']}"
                ]
                for record in license_texts["files"]
            },
        }
        dist_payloads = {
            record.path: payloads[f"{ARCHIVE_ROOT}/dist/{record.path}"] for record in records
        }
        try:
            bundle = validate_captured_legal_bundle(
                bundle_payloads,
                expected_package_json=package_json,
                expected_package_lock=package_lock,
                expected_project_license=bundle_payloads["project/LICENSE.txt"],
                expected_project_copyright=bundle_payloads["project/COPYRIGHT.txt"],
                expected_project_licensing=bundle_payloads["project/LICENSING.md"],
                expected_project_notice=bundle_payloads["project/NOTICE.txt"],
                expected_source_commit=manifest["source"]["commit"],
                expected_npm_cache=dependency_npm_cache,
                expected_node_modules=dependency_node_modules,
                expected_dist_payloads=dist_payloads,
                _project_legal_policy=_project_legal_policy,
            )
            assert receipt_value is not None
            validate_receipt_legal_correlations(receipt_value, bundle)
        except ArtifactLegalError as exc:
            raise WebShellArtifactError(
                "public Web Shell dependency legal evidence is invalid"
            ) from exc

    return ArtifactIdentity(
        path=None,
        artifact_sha256=sha256(compressed),
        manifest_sha256=sha256(manifest_bytes),
        asset_tree_sha256=assets["tree_sha256"],
        manifest_bytes=manifest_bytes,
    )


def validate_artifact_receipt(
    contents: bytes,
    *,
    source_commit: str,
    package_json: bytes,
    package_lock: bytes,
    command: tuple[str, ...],
    node: dict[str, str],
    npm: dict[str, str],
    assets: dict[str, object],
    label: str,
) -> dict[str, object]:
    """Bind the receipt to the sorted asset records measured in this pass."""

    try:
        receipt = validate_qualified_build_receipt_bytes(contents)
    except QualifiedBuildReceiptError as exc:
        raise WebShellArtifactError("Web Shell qualified-build receipt is invalid") from exc
    source = receipt["source"]
    toolchain = receipt["toolchain"]
    output = receipt["output"]
    if (
        "source_date_epoch" not in receipt
        or source["commit"] != source_commit
        or source["package_json"]["sha256"] != sha256(package_json)
        or source["package_json"]["size"] != len(package_json)
        or source["package_lock"]["sha256"] != sha256(package_lock)
        or source["package_lock"]["size"] != len(package_lock)
        or tuple(receipt["commands"][-1]["argv"]) != command
        or dict(node)
        != {
            "architecture": toolchain["architecture"],
            "implementation": toolchain["node"]["implementation"],
            "platform": toolchain["platform"],
            "version": toolchain["node"]["version"],
        }
        or dict(npm)
        != {
            "implementation": toolchain["npm"]["implementation"],
            "version": toolchain["npm"]["version"],
        }
        or output["files_count"] != assets["file_count"]
        or output["total_size"] != assets["total_bytes"]
        # The receipt uses the legal bundle's newline-terminated tree encoding.
        or output["tree_sha256"]
        != record_tree_digest(tuple(FileRecord(**item) for item in assets["files"]))
    ):
        raise WebShellArtifactError(f"Web Shell qualified-build receipt differs from {label}")
    return receipt


def capture_tree(root: Path) -> dict[str, bytes]:
    runtime = runtime_module()
    try:
        path_status = root.lstat()
        root_descriptor = os.open(root, os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW)
    except OSError as exc:
        raise WebShellArtifactError("Web Shell dist root is unavailable") from exc
    payloads: dict[str, bytes] = {}
    seen_inodes: set[tuple[int, int]] = set()
    total_bytes = 0

    def scan(directory_descriptor: int, prefix: PurePosixPath, depth: int) -> None:
        nonlocal total_bytes
        if depth > runtime.MAX_ASSET_DEPTH:
            raise WebShellArtifactError("Web Shell dist is too deep")
        initial = os.fstat(directory_descriptor)
        names = sorted(os.listdir(directory_descriptor))
        if not names and prefix.parts:
            raise WebShellArtifactError("Web Shell dist contains an empty directory")
        for name in names:
            try:
                runtime._safe_component(name)
                named = os.stat(name, dir_fd=directory_descriptor, follow_symlinks=False)
            except (OSError, runtime.ArtifactError) as exc:
                raise WebShellArtifactError("Web Shell dist contains an unsafe path") from exc
            relative = prefix / name
            if stat.S_ISDIR(named.st_mode):
                try:
                    child = os.open(
                        name,
                        os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW,
                        dir_fd=directory_descriptor,
                    )
                except OSError as exc:
                    raise WebShellArtifactError("Web Shell dist directory changed") from exc
                try:
                    if stable_state(os.fstat(child)) != stable_state(named):
                        raise WebShellArtifactError("Web Shell dist directory changed")
                    scan(child, relative, depth + 1)
                    if stable_state(os.fstat(child)) != stable_state(named):
                        raise WebShellArtifactError("Web Shell dist directory changed")
                finally:
                    os.close(child)
                continue
            if not stat.S_ISREG(named.st_mode) or named.st_nlink != 1:
                raise WebShellArtifactError("Web Shell dist contains a non-regular entry")
            inode = (named.st_dev, named.st_ino)
            if inode in seen_inodes:
                raise WebShellArtifactError("Web Shell dist contains aliased files")
            seen_inodes.add(inode)
            relative_text = relative.as_posix()
            try:
                runtime._safe_relative_asset_path(relative_text)
                contents = runtime._read_named_regular(
                    directory_descriptor,
                    name,
                    maximum=runtime.MAX_ASSET_FILE_BYTES,
                    expected=named,
                )
            except runtime.ArtifactError as exc:
                raise WebShellArtifactError("Web Shell dist file changed") from exc
            payloads[relative_text] = contents
            total_bytes += len(contents)
            if (
                len(payloads) > runtime.MAX_ASSET_FILES
                or total_bytes > runtime.MAX_ASSET_TREE_BYTES
            ):
                raise WebShellArtifactError("Web Shell dist exceeds its resource bounds")
        if stable_state(os.fstat(directory_descriptor)) != stable_state(initial):
            raise WebShellArtifactError("Web Shell dist directory changed")

    try:
        if stable_state(path_status) != stable_state(os.fstat(root_descriptor)):
            raise WebShellArtifactError("Web Shell dist root is unsafe")
        scan(root_descriptor, PurePosixPath(), 0)
        try:
            current_path_status = root.lstat()
        except OSError as exc:
            raise WebShellArtifactError("Web Shell dist root binding changed") from exc
        if stable_state(current_path_status) != stable_state(path_status):
            raise WebShellArtifactError("Web Shell dist root binding changed")
    finally:
        os.close(root_descriptor)
    return dict(sorted(payloads.items()))


def write_normalized_archive(path: Path, payloads: dict[str, bytes]) -> None:
    files = {f"{ARCHIVE_ROOT}/{name}": contents for name, contents in payloads.items()}
    directories = parent_directories(set(files))
    with path.open("wb") as raw:
        _write_tar_stream(raw, files=files, directories=directories)
        raw.flush()
        os.fsync(raw.fileno())


def _write_tar_stream(
    raw: Any,
    *,
    files: dict[str, bytes],
    directories: set[str],
) -> None:
    with (
        gzip.GzipFile(filename="", fileobj=raw, mode="wb", compresslevel=9, mtime=0) as zipped,
        tarfile.open(fileobj=zipped, mode="w", format=tarfile.USTAR_FORMAT) as archive,
    ):
        for name in sorted(directories | set(files)):
            info = tarfile.TarInfo(name)
            info.uid = 0
            info.gid = 0
            info.uname = ""
            info.gname = ""
            info.mtime = SOURCE_DATE_EPOCH
            if name in directories:
                info.type = tarfile.DIRTYPE
                info.mode = 0o755
                archive.addfile(info)
            else:
                contents = files[name]
                info.type = tarfile.REGTYPE
                info.mode = 0o644
                info.size = len(contents)
                archive.addfile(info, io.BytesIO(contents))


def read_regular_file(path: Path, *, maximum: int) -> bytes:
    try:
        named = path.lstat()
        descriptor = os.open(path, os.O_RDONLY | os.O_NOFOLLOW)
    except OSError as exc:
        raise WebShellArtifactError(f"Web Shell input file is unavailable: {path.name}") from exc
    try:
        opened = os.fstat(descriptor)
        if (
            not stat.S_ISREG(opened.st_mode)
            or opened.st_nlink != 1
            or stable_state(opened) != stable_state(named)
            or opened.st_size > maximum
        ):
            raise WebShellArtifactError(f"Web Shell input file is unsafe: {path.name}")
        chunks: list[bytes] = []
        remaining = opened.st_size
        while remaining:
            chunk = os.read(descriptor, min(64 * 1024, remaining))
            if not chunk:
                raise WebShellArtifactError(f"Web Shell input file ended early: {path.name}")
            chunks.append(chunk)
            remaining -= len(chunk)
        if os.read(descriptor, 1) or stable_state(os.fstat(descriptor)) != stable_state(opened):
            raise WebShellArtifactError(f"Web Shell input file changed: {path.name}")
        if stable_state(path.lstat()) != stable_state(opened):
            raise WebShellArtifactError(f"Web Shell input binding changed: {path.name}")
        return b"".join(chunks)
    finally:
        os.close(descriptor)


def safe_new_output(path: Path, *, dist_root: Path) -> Path:
    try:
        parent = path.parent.resolve(strict=True)
        dist = dist_root.resolve(strict=True)
    except OSError as exc:
        raise WebShellArtifactError("Web Shell artifact paths are unavailable") from exc
    output = parent / path.name
    if path.name in {"", ".", ".."} or output.exists() or output.is_symlink():
        raise WebShellArtifactError("Web Shell artifact output must be a new regular path")
    try:
        output.relative_to(dist)
    except ValueError:
        pass
    else:
        raise WebShellArtifactError("Web Shell artifact output cannot be inside dist")
    return output


def temporary_output(parent: Path) -> Path:
    descriptor, name = tempfile.mkstemp(prefix=".web-shell-artifact-", suffix=".tmp", dir=parent)
    os.close(descriptor)
    path = Path(name)
    os.chmod(path, 0o600)
    return path


def normalize_spdx_sbom(contents: bytes) -> bytes:
    try:
        value = json.loads(
            contents.decode("utf-8"),
            object_pairs_hook=_unique_object,
            parse_constant=_reject_number,
            parse_float=_reject_number,
        )
    except (RecursionError, UnicodeDecodeError, ValueError, json.JSONDecodeError) as exc:
        raise WebShellArtifactError("Web Shell dependency SBOM is not strict JSON") from exc
    if not isinstance(value, dict):
        raise WebShellArtifactError("Web Shell dependency SBOM must be an object")
    required = {
        "SPDXID": "SPDXRef-DOCUMENT",
        "dataLicense": "CC0-1.0",
        "spdxVersion": "SPDX-2.3",
    }
    if any(value.get(key) != expected for key, expected in required.items()):
        raise WebShellArtifactError("Web Shell dependency SBOM has invalid SPDX coordinates")
    if not isinstance(value.get("name"), str) or not value["name"]:
        raise WebShellArtifactError("Web Shell dependency SBOM name is invalid")
    namespace = value.get("documentNamespace")
    if not isinstance(namespace, str) or not (
        namespace.startswith("https://") or namespace.startswith("urn:uuid:")
    ):
        raise WebShellArtifactError("Web Shell dependency SBOM namespace is invalid")
    creation = value.get("creationInfo")
    if not isinstance(creation, dict) or not isinstance(creation.get("creators"), list):
        raise WebShellArtifactError("Web Shell dependency SBOM creation info is invalid")
    if not creation["creators"] or not all(
        isinstance(item, str) and item for item in creation["creators"]
    ):
        raise WebShellArtifactError("Web Shell dependency SBOM creators are invalid")
    if not isinstance(creation.get("created"), str) or not creation["created"].endswith("Z"):
        raise WebShellArtifactError("Web Shell dependency SBOM creation time is invalid")
    packages = value.get("packages")
    if not isinstance(packages, list) or not packages:
        raise WebShellArtifactError("Web Shell dependency SBOM package inventory is empty")
    package_ids: set[str] = set()
    for package in packages:
        if not isinstance(package, dict):
            raise WebShellArtifactError("Web Shell dependency SBOM package is invalid")
        package_id = package.get("SPDXID")
        if (
            not isinstance(package_id, str)
            or not package_id.startswith("SPDXRef-")
            or package_id in package_ids
            or not isinstance(package.get("name"), str)
            or not package["name"]
        ):
            raise WebShellArtifactError("Web Shell dependency SBOM package identity is invalid")
        package_ids.add(package_id)
    return json.dumps(
        value,
        allow_nan=False,
        ensure_ascii=False,
        separators=(",", ":"),
        sort_keys=True,
    ).encode("utf-8")


def validate_package_lock(contents: bytes) -> None:
    try:
        value = json.loads(
            contents.decode("utf-8"),
            object_pairs_hook=_unique_object,
            parse_constant=_reject_number,
            parse_float=_reject_number,
        )
    except (RecursionError, UnicodeDecodeError, ValueError, json.JSONDecodeError) as exc:
        raise WebShellArtifactError("Web Shell package lock is not strict JSON") from exc
    if (
        not isinstance(value, dict)
        or value.get("lockfileVersion") != 3
        or not isinstance(value.get("name"), str)
        or not value["name"]
        or not isinstance(value.get("packages"), dict)
        or "" not in value["packages"]
    ):
        raise WebShellArtifactError("Web Shell package lock coordinates are invalid")


def runtime_module() -> ModuleType:
    global _RUNTIME
    if _RUNTIME is not None:
        return _RUNTIME
    spec = importlib.util.spec_from_file_location("_web_shell_artifact", RUNTIME_CONTRACT_PATH)
    if spec is None or spec.loader is None:
        raise WebShellArtifactError("Web Shell runtime source cannot be loaded")
    module = importlib.util.module_from_spec(spec)
    sys.modules[spec.name] = module
    spec.loader.exec_module(module)
    _RUNTIME = module
    return module


def parent_directories(files: set[str]) -> set[str]:
    directories = {ARCHIVE_ROOT}
    for name in files:
        parent = PurePosixPath(name).parent
        while parent.as_posix() != ".":
            directories.add(parent.as_posix())
            parent = parent.parent
    return directories


def _source_git_bytes(repository: Path, *arguments: str, maximum: int) -> bytes:
    authority = git_object_authority_snapshot(repository)
    raw = run_captured_process_bytes(
        (trusted_git_executable(), "-C", str(repository), "--literal-pathspecs", *arguments),
        cwd=repository,
        environment=trusted_git_environment(),
        timeout_seconds=60,
        label="Web Shell source Git inspection",
        maximum_bytes=maximum,
    )
    require_git_object_authority_current(repository, authority)
    return raw


def _trusted_git_head(repository: Path) -> str:
    raw = _source_git_bytes(
        repository, "rev-parse", "--verify", "HEAD^{commit}", maximum=MAX_GIT_HEAD_BYTES
    )
    try:
        commit = raw.decode("ascii").strip()
    except UnicodeError as exc:
        raise ReleaseValidationError("trusted Git returned an invalid Web Shell HEAD") from exc
    if len(commit) != 40 or any(character not in "0123456789abcdef" for character in commit):
        raise ReleaseValidationError("trusted Git returned an invalid Web Shell HEAD")
    return commit


def _decompress_one_gzip_member(contents: bytes) -> bytes:
    if len(contents) < 18 or contents[:10] != b"\x1f\x8b\x08\x00\x00\x00\x00\x00\x02\xff":
        raise WebShellArtifactError("Web Shell gzip header is not normalized")
    inflater = zlib.decompressobj(wbits=16 + zlib.MAX_WBITS)
    try:
        uncompressed = inflater.decompress(contents, MAX_UNCOMPRESSED_ARCHIVE_BYTES + 1)
        if inflater.unconsumed_tail or len(uncompressed) > MAX_UNCOMPRESSED_ARCHIVE_BYTES:
            raise WebShellArtifactError("Web Shell gzip member exceeds its resource bound")
        uncompressed += inflater.flush(MAX_UNCOMPRESSED_ARCHIVE_BYTES + 1 - len(uncompressed))
    except zlib.error as exc:
        raise WebShellArtifactError("Web Shell gzip framing is invalid") from exc
    if (
        len(uncompressed) > MAX_UNCOMPRESSED_ARCHIVE_BYTES
        or not inflater.eof
        or inflater.unconsumed_tail
        or inflater.unused_data
    ):
        raise WebShellArtifactError("Web Shell gzip member is unsafe or unbounded")
    return uncompressed


def _validate_member(member: tarfile.TarInfo) -> None:
    expected_mode = 0o755 if member.isdir() else 0o644
    if (
        not (member.isdir() or member.isfile())
        or member.mode != expected_mode
        or member.mtime != SOURCE_DATE_EPOCH
        or member.uid != 0
        or member.gid != 0
        or member.uname != ""
        or member.gname != ""
        or member.pax_headers
    ):
        raise WebShellArtifactError("Web Shell artifact member metadata is unsafe")
    _safe_archive_name(member.name)


def _safe_archive_name(name: str) -> None:
    if not name.isascii() or "\\" in name or len(name.encode("ascii")) > 255:
        raise WebShellArtifactError("Web Shell artifact member path is invalid")
    path = PurePosixPath(name)
    if path.is_absolute() or not path.parts or path.parts[0] != ARCHIVE_ROOT:
        raise WebShellArtifactError("Web Shell artifact member path is invalid")
    if any(part in {"", ".", ".."} for part in path.parts) or path.as_posix() != name:
        raise WebShellArtifactError("Web Shell artifact member path is invalid")
