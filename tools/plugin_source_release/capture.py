"""Exact Git-object capture and compatibility correlation for plugin sources."""

from __future__ import annotations

import hashlib
import json
import re
import unicodedata
from collections.abc import Mapping
from pathlib import Path, PurePosixPath

from branespace.kernel.domain.extensions.plugins import (
    PluginManifest,
    PluginManifestValidationError,
)
from branespace.kernel.domain.extensions.runtime_artifacts import (
    RuntimeArtifactFile,
    RuntimeArtifactValidationError,
    derive_runtime_artifact_revision,
)
from branespace.kernel.services.extensions.plugins.activation import manifest_contract_digest
from tools.compatibility.compatibility_lock import EXPECTED_CATALOG_PLUGIN_DIRECTORIES
from tools.plugin_source_release.model import (
    CATALOG_TREE_DIGEST_PROTOCOL,
    ROLE_CONTRACTS,
    SOURCE_TREE_DIGEST_PROTOCOL,
    CapturedFile,
    PluginSourceReleaseError,
    PluginSourceRepository,
    RepositoryCapture,
    RoleContract,
)
from tools.plugin_source_release.runtime_dependencies import (
    corroborate_runtime_dependency_declaration,
)
from tools.release_foundation.bundle_io import git_bytes, git_text, read_pinned_file
from tools.release_foundation.errors import ReleaseValidationError
from tools.release_foundation.repository import verify_exact_pinned_worktree

_TREE_PATTERN = re.compile(r"[0-9a-f]{40}")
_SAFE_PATH_PATTERN = re.compile(r"[A-Za-z0-9._+@/-]+")
_MAX_SOURCE_FILES = 16_384
_MAX_SOURCE_BYTES = 60 * 1024 * 1024


def capture_repositories(
    repositories: tuple[PluginSourceRepository, ...],
    *,
    compatibility_lock: Mapping[str, object],
) -> tuple[RepositoryCapture, ...]:
    """Capture seven project trees and recheck their full checkouts in role order."""

    supplied = {repository.role: repository for repository in repositories}
    if len(supplied) != len(repositories) or set(supplied) != {
        contract.role for contract in ROLE_CONTRACTS
    }:
        raise PluginSourceReleaseError("plugin source repository inventory is incomplete")
    _verify_repositories(repositories)
    captures: list[RepositoryCapture] = []
    for contract in ROLE_CONTRACTS:
        repository = supplied[contract.role]
        captures.append(
            _capture_repository(
                contract,
                repository,
                compatibility_lock=compatibility_lock,
            )
        )
    if len({capture.plugin_record["plugin_id"] for capture in captures}) != len(captures):
        raise PluginSourceReleaseError("plugin source repositories repeat a plugin identity")
    _verify_repositories(repositories)
    return tuple(captures)


def _verify_repositories(repositories: tuple[PluginSourceRepository, ...]) -> None:
    for root, commit in dict.fromkeys((r.root, r.commit) for r in repositories):
        try:
            verify_exact_pinned_worktree(root, commit, "plugin source")
        except ReleaseValidationError as exc:
            raise PluginSourceReleaseError("repository failed exact source verification") from exc


def source_tree_sha256(files: tuple[CapturedFile, ...]) -> str:
    """Hash a sorted full source inventory using the frozen source-tree framing."""

    if not files or tuple(file.relative for file in files) != tuple(
        sorted(file.relative for file in files)
    ):
        raise PluginSourceReleaseError("plugin source tree inventory is not canonical")
    digest = hashlib.sha256()
    digest.update(SOURCE_TREE_DIGEST_PROTOCOL.encode("ascii") + b"\0")
    for file in files:
        relative = _safe_relative(file.relative)
        if file.mode not in {0o644, 0o755}:
            raise PluginSourceReleaseError("plugin source tree contains an unsupported file mode")
        relative_bytes = relative.encode("ascii")
        digest.update(len(relative_bytes).to_bytes(8, "big"))
        digest.update(relative_bytes)
        digest.update(file.mode.to_bytes(4, "big"))
        digest.update(len(file.contents).to_bytes(8, "big"))
        digest.update(file.contents)
    return f"sha256:{digest.hexdigest()}"


def catalog_tree_sha256_from_files(files: tuple[CapturedFile, ...]) -> str:
    """Apply the existing compatibility-lock catalog-tree v1 framing."""

    if not files or tuple(file.relative for file in files) != tuple(
        sorted(file.relative for file in files)
    ):
        raise PluginSourceReleaseError("plugin catalog inventory is not canonical")
    digest = hashlib.sha256()
    for file in files:
        relative = _safe_relative(file.relative)
        relative_bytes = relative.encode("ascii")
        digest.update(len(relative_bytes).to_bytes(8, "big"))
        digest.update(relative_bytes)
        digest.update(len(file.contents).to_bytes(8, "big"))
        digest.update(file.contents)
    return f"sha256:{digest.hexdigest()}"


def git_tree_sha1(files: tuple[CapturedFile, ...]) -> str:
    """Reconstruct Git's recursive tree object identity from archived paths and bytes."""

    if not files or tuple(file.relative for file in files) != tuple(
        sorted(file.relative for file in files)
    ):
        raise PluginSourceReleaseError("Git source tree inventory is not canonical")
    root: dict[str, object] = {}
    for file in files:
        parts = PurePosixPath(_safe_relative(file.relative)).parts
        node = root
        for component in parts[:-1]:
            existing = node.setdefault(component, {})
            if type(existing) is not dict:
                raise PluginSourceReleaseError("Git source tree has a file/directory overlap")
            node = existing
        if parts[-1] in node:
            raise PluginSourceReleaseError("Git source tree repeats a path")
        node[parts[-1]] = file
    return _git_tree_node_sha1(root)


def _git_tree_node_sha1(node: Mapping[str, object]) -> str:
    entries: list[tuple[bytes, bytes]] = []
    for name, value in node.items():
        encoded_name = name.encode("ascii")
        if type(value) is dict:
            object_id = _git_tree_node_sha1(value)
            mode = b"40000"
            sort_key = encoded_name + b"/"
        elif type(value) is CapturedFile:
            if value.mode not in {0o644, 0o755}:
                raise PluginSourceReleaseError("Git source tree contains an unsupported mode")
            blob = hashlib.sha1(usedforsecurity=False)
            blob.update(f"blob {len(value.contents)}\0".encode("ascii"))
            blob.update(value.contents)
            object_id = blob.hexdigest()
            mode = b"100755" if value.mode == 0o755 else b"100644"
            sort_key = encoded_name + b"\0"
        else:
            raise PluginSourceReleaseError("Git source tree node is invalid")
        entries.append(
            (
                sort_key,
                mode + b" " + encoded_name + b"\0" + bytes.fromhex(object_id),
            )
        )
    body = b"".join(entry for _key, entry in sorted(entries, key=lambda item: item[0]))
    tree = hashlib.sha1(usedforsecurity=False)
    tree.update(f"tree {len(body)}\0".encode("ascii"))
    tree.update(body)
    return tree.hexdigest()


def derive_catalog_from_source(
    contract: RoleContract,
    source_files: tuple[CapturedFile, ...],
) -> tuple[tuple[CapturedFile, ...], Mapping[str, object], Mapping[str, object]]:
    """Derive the exact installable manifest whitelist and locked plugin record."""

    by_path = {file.relative: file for file in source_files}
    manifest_relative = _source_relative(contract.source_root, "plugin.json")
    try:
        manifest_file = by_path[manifest_relative]
    except KeyError as exc:
        raise PluginSourceReleaseError("pinned plugin manifest is absent") from exc
    manifest_mapping = _strict_json_object(manifest_file.contents, label="plugin manifest")
    try:
        manifest = PluginManifest.from_source_mapping(manifest_mapping)
    except PluginManifestValidationError as exc:
        raise PluginSourceReleaseError("pinned plugin manifest is invalid") from exc
    if manifest.id != contract.plugin_id:
        raise PluginSourceReleaseError("pinned plugin manifest has the wrong identity")
    declared = ("plugin.json", *manifest.runtime_artifacts, *manifest.migrations)
    if len(declared) != len(set(declared)):
        raise PluginSourceReleaseError("pinned plugin repeats a catalog artifact")

    catalog_files: list[CapturedFile] = []
    runtime_files: list[RuntimeArtifactFile] = []
    for relative in declared:
        safe = _safe_relative(relative)
        source_relative = _source_relative(contract.source_root, safe)
        try:
            source_file = by_path[source_relative]
        except KeyError as exc:
            raise PluginSourceReleaseError("manifest-declared catalog source is absent") from exc
        catalog_relative = _safe_relative(f"{contract.catalog_directory}/{safe}")
        catalog_files.append(
            CapturedFile(
                relative=catalog_relative,
                mode=source_file.mode,
                contents=source_file.contents,
            )
        )
        if relative in manifest.runtime_artifacts:
            runtime_files.append(
                RuntimeArtifactFile(
                    path=relative,
                    executable=source_file.mode == 0o755,
                    size_bytes=len(source_file.contents),
                    content_digest=source_file.sha256,
                )
            )
    if not runtime_files:
        raise PluginSourceReleaseError("locked first-party plugin has no runtime artifact")
    runtime_import_corroboration = corroborate_runtime_dependency_declaration(
        contract,
        runtime_artifact_paths=manifest.runtime_artifacts,
        catalog_files=tuple(catalog_files),
    )
    try:
        runtime_revision = derive_runtime_artifact_revision(
            plugin_id=manifest.id,
            artifacts=runtime_files,
        )
    except RuntimeArtifactValidationError as exc:
        raise PluginSourceReleaseError("plugin runtime artifact revision is invalid") from exc
    plugin_record: Mapping[str, object] = {
        "plugin_id": manifest.id,
        "plugin_version": manifest.version,
        "source_manifest_sha256": manifest_file.sha256,
        "activated_manifest_digest": manifest_contract_digest(manifest),
        "runtime_artifact_revision": runtime_revision,
    }
    return (
        tuple(sorted(catalog_files, key=lambda file: file.relative)),
        plugin_record,
        runtime_import_corroboration,
    )


def _capture_repository(
    contract: RoleContract,
    repository: PluginSourceRepository,
    *,
    compatibility_lock: Mapping[str, object],
) -> RepositoryCapture:
    source_pin = _mapping(
        _mapping(compatibility_lock["source_pins"], "source_pins")[contract.role], "source pin"
    )
    if source_pin != repository.source_pin.as_dict():
        raise PluginSourceReleaseError("repository coordinate differs from the compatibility lock")
    try:
        root = repository.root
        tree = git_text(root, "rev-parse", repository.source_pin.tree_expression)
        if _TREE_PATTERN.fullmatch(tree) is None:
            raise PluginSourceReleaseError("Git returned an invalid repository tree identity")
        source_files = _capture_full_tree(repository, root=root)
        if git_tree_sha1(source_files) != tree:
            raise PluginSourceReleaseError("captured source bytes do not reproduce the Git tree")
        catalog_files, plugin_record, corroboration = derive_catalog_from_source(
            contract,
            source_files,
        )
    except ReleaseValidationError as exc:
        raise PluginSourceReleaseError(
            f"{contract.role} repository failed exact source verification"
        ) from exc

    locked_plugin = _mapping(
        _mapping(compatibility_lock["plugins"], "plugins")[contract.plugin_key],
        "plugin record",
    )
    if plugin_record != locked_plugin:
        raise PluginSourceReleaseError("plugin projection differs from the compatibility lock")
    catalogs = _mapping(compatibility_lock["catalogs"], "catalogs")
    if catalogs.get("digest_protocol") != CATALOG_TREE_DIGEST_PROTOCOL:
        raise PluginSourceReleaseError("compatibility lock catalog protocol is unsupported")
    catalog_record = _mapping(catalogs[contract.role], "catalog record")
    catalog_path = _safe_relative(catalog_record.get("bundle_path"))
    if not catalog_path.startswith("catalogs/"):
        raise PluginSourceReleaseError("plugin catalog path is outside the catalog namespace")
    expected_directories = EXPECTED_CATALOG_PLUGIN_DIRECTORIES[contract.role]
    if expected_directories != (contract.catalog_directory,):
        raise PluginSourceReleaseError("plugin catalog directory contract drifted")
    catalog_digest = catalog_tree_sha256_from_files(catalog_files)
    if catalog_record.get("tree_sha256") != catalog_digest:
        raise PluginSourceReleaseError(
            "plugin catalog projection differs from the compatibility lock"
        )
    return RepositoryCapture(
        contract=contract,
        repository=repository,
        git_tree_sha1=tree,
        source_tree_sha256=source_tree_sha256(source_files),
        source_files=source_files,
        catalog_path=catalog_path,
        catalog_tree_sha256=catalog_digest,
        catalog_files=catalog_files,
        plugin_record=plugin_record,
        runtime_import_corroboration=corroboration,
    )


def _capture_full_tree(
    repository: PluginSourceRepository,
    *,
    root: Path,
) -> tuple[CapturedFile, ...]:
    records = tuple(
        record
        for record in git_bytes(
            root,
            "ls-tree",
            "-r",
            "-z",
            "--full-tree",
            repository.source_pin.tree_expression,
        ).split(b"\0")
        if record
    )
    if not records or len(records) > _MAX_SOURCE_FILES:
        raise PluginSourceReleaseError("pinned plugin source tree inventory is invalid")
    files: list[CapturedFile] = []
    collision_keys: set[str] = set()
    aggregate = 0
    for record in records:
        try:
            metadata, encoded_path = record.split(b"\t", 1)
            mode, kind, encoded_object_id = metadata.split(b" ", 2)
            object_id = encoded_object_id.decode("ascii")
            relative = encoded_path.decode("ascii")
        except (UnicodeError, ValueError) as exc:
            raise PluginSourceReleaseError("Git returned malformed source tree metadata") from exc
        safe = _safe_relative(relative)
        collision = unicodedata.normalize("NFC", safe).casefold()
        if (
            kind != b"blob"
            or mode not in {b"100644", b"100755"}
            or _TREE_PATTERN.fullmatch(object_id) is None
            or collision in collision_keys
        ):
            raise PluginSourceReleaseError("pinned plugin source tree entry is unsupported")
        collision_keys.add(collision)
        contents = read_pinned_file(repository, PurePosixPath(repository.source_subpath) / safe)
        blob_identity = hashlib.sha1(usedforsecurity=False)
        blob_identity.update(f"blob {len(contents)}\0".encode("ascii"))
        blob_identity.update(contents)
        if blob_identity.hexdigest() != object_id:
            raise PluginSourceReleaseError("Git returned source bytes with a mismatched object ID")
        aggregate += len(contents)
        if aggregate > _MAX_SOURCE_BYTES:
            raise PluginSourceReleaseError("pinned plugin source tree exceeds the size limit")
        files.append(
            CapturedFile(
                relative=safe,
                mode=0o755 if mode == b"100755" else 0o644,
                contents=contents,
            )
        )
    ordered = tuple(sorted(files, key=lambda file: file.relative))
    if len({file.relative for file in ordered}) != len(ordered):
        raise PluginSourceReleaseError("pinned plugin source tree repeats a path")
    return ordered


def _strict_json_object(contents: bytes, *, label: str) -> dict[str, object]:
    def unique(pairs: list[tuple[str, object]]) -> dict[str, object]:
        value: dict[str, object] = {}
        for key, child in pairs:
            if key in value:
                raise ValueError("duplicate key")
            value[key] = child
        return value

    try:
        parsed = json.loads(
            contents.decode("utf-8"),
            object_pairs_hook=unique,
            parse_constant=lambda _value: (_ for _ in ()).throw(ValueError("constant")),
        )
    except (UnicodeError, ValueError, json.JSONDecodeError, RecursionError) as exc:
        raise PluginSourceReleaseError(f"{label} is not strict JSON") from exc
    if type(parsed) is not dict:
        raise PluginSourceReleaseError(f"{label} must be one JSON object")
    return parsed


def _source_relative(root: PurePosixPath, relative: str) -> str:
    return _safe_relative(relative if root == PurePosixPath(".") else (root / relative).as_posix())


def _safe_relative(value: object) -> str:
    if type(value) is not str or _SAFE_PATH_PATTERN.fullmatch(value) is None:
        raise PluginSourceReleaseError("plugin source path is not canonical ASCII")
    path = PurePosixPath(value)
    if (
        not value
        or value != value.strip()
        or path.is_absolute()
        or value != path.as_posix()
        or any(part in {"", ".", ".."} for part in path.parts)
    ):
        raise PluginSourceReleaseError("plugin source path is unsafe")
    return value


def _mapping(value: object, label: str) -> Mapping[str, object]:
    if type(value) is not dict:
        raise PluginSourceReleaseError(f"{label} is not an exact object")
    return value


__all__ = (
    "capture_repositories",
    "catalog_tree_sha256_from_files",
    "derive_catalog_from_source",
    "git_tree_sha1",
    "source_tree_sha256",
)
