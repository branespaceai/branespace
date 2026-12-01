"""Immutable Git-object catalogs and contract coordinates for lock creation."""

from __future__ import annotations

import hashlib
import json
import os
from collections.abc import Mapping
from dataclasses import dataclass, replace
from pathlib import Path, PurePosixPath

from branespace.kernel.domain.capabilities.contract_manifests import (
    capability_contract_digest,
)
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
from tools.compatibility.compatibility_lock import (
    EXPECTED_CATALOG_PLUGIN_DIRECTORIES,
    CompatibilityLockError,
    catalog_tree_sha256,
)
from tools.release_foundation.process import run_captured_process_bytes
from tools.release_foundation.repository import (
    git_object_authority_snapshot,
    require_git_object_authority_current,
    verify_exact_pinned_worktree,
)
from tools.release_foundation.source_coordinates import (
    COMPACTION_PLUGIN_ID,
    COMPACTION_PROJECT,
    CORE_STEWARD_LAYOUT,
    SourcePin,
    compaction_source_subpath,
    locate_project_source,
)
from tools.release_foundation.trusted_tools import (
    trusted_git_environment,
    trusted_git_executable,
)
from tools.release_support.identity import ReleaseValidationError

MAX_GIT_CAPTURE_BYTES = 64 * 1024 * 1024
MAX_PINNED_FILE_BYTES = 16 * 1024 * 1024

CORE_PLUGIN_LAYOUT = CORE_STEWARD_LAYOUT
LOCKED_PLUGIN_IDS = {
    "ollama": "ai.branespace.provider.ollama",
    "openai": "ai.branespace.provider.openai",
    "public_text_link_filter": "ai.branespace.provider.public_text_link_filter",
    "agentic_engine": "ai.branespace.core.agentic_engine",
    "context_compaction": COMPACTION_PLUGIN_ID,
    "memory": "ai.branespace.memory.local_vector",
    "macos_computer_resource": "ai.branespace.provider.computer.local_macos",
    "spatial_local_lexical": "ai.branespace.spatial.local_lexical",
}
CATALOG_PATHS = {
    "core": "catalogs/core",
    "ollama_provider": "catalogs/ollama_provider",
    "openai_provider": "catalogs/openai_provider",
    "public_text_link_filter": "catalogs/public_text_link_filter",
    "agentic_engine": "catalogs/agentic_engine",
    "memory": "catalogs/memory",
    "macos_computer_resource": "catalogs/macos_computer_resource",
    "spatial_local_lexical": "catalogs/spatial_local_lexical",
}


@dataclass(frozen=True, slots=True)
class ExactRepository:
    role: str
    repository_id: str
    root: Path
    commit: str
    source_subpath: str = "."

    @property
    def project_root(self) -> Path:
        return self.root / self.source_subpath

    @property
    def source_pin(self) -> SourcePin:
        return SourcePin(self.repository_id, self.commit, self.source_subpath)


@dataclass(frozen=True, slots=True)
class PinnedFile:
    contents: bytes
    executable: bool


@dataclass(frozen=True, slots=True)
class PluginCapture:
    plugin_id: str
    version: str
    source_manifest_sha256: str
    activated_manifest_digest: str
    runtime_artifact_revision: str | None
    manifest: PluginManifest


@dataclass(frozen=True, slots=True)
class CatalogCapture:
    catalogs: dict[str, object]
    plugins: dict[str, object]
    sidecars: dict[str, object]


@dataclass(frozen=True, slots=True)
class _SidecarSpec:
    provider_id: str
    plugin_role: str
    capability_name: str
    steward_plugin_id: str
    contract_id: str


SIDECAR_SPECS = {
    "agent_run": _SidecarSpec(
        "ai.branespace.core.agentic_engine.agent_run.sequential_trusted_host",
        "agentic_engine",
        "agent.run",
        "ai.branespace.core.agent_runtime",
        "agent.run.sequential.trusted_host.v1",
    ),
    "leaf_model_infer": _SidecarSpec(
        "ai.branespace.provider.ollama.local",
        "ollama",
        "model.infer",
        "ai.branespace.core.models",
        "model.infer.v1",
    ),
    "model_embed": _SidecarSpec(
        "ai.branespace.provider.ollama.embedding",
        "ollama",
        "model.embed",
        "ai.branespace.core.models",
        "model.embed.v1",
    ),
    "sequential_response_transform": _SidecarSpec(
        "ai.branespace.provider.public_text_link_filter.default",
        "public_text_link_filter",
        "agent.run.sequential.response.transform",
        "ai.branespace.core.agent_runtime",
        "agent.run.sequential.response.transform.public_text.v1",
    ),
    "memory_recall": _SidecarSpec(
        "ai.branespace.memory.local_vector.recall",
        "memory",
        "memory.recall",
        "ai.branespace.core.memory",
        "memory.recall.v1",
    ),
    "memory_observe": _SidecarSpec(
        "ai.branespace.memory.local_vector.observe",
        "memory",
        "memory.observe",
        "ai.branespace.core.memory",
        "memory.observe.v1",
    ),
    "memory_revectorize": _SidecarSpec(
        "ai.branespace.memory.local_vector.revectorize",
        "memory",
        "memory.revectorize",
        "ai.branespace.core.memory",
        "memory.revectorize.v1",
    ),
    "computer_execute": _SidecarSpec(
        "ai.branespace.provider.computer.local_macos.current_user",
        "macos_computer_resource",
        "computer.execute",
        "ai.branespace.core.computer_resources",
        "computer.execute.trusted_host.posix_argv.v1",
    ),
    "spatial_semantic_neighborhood_rank": _SidecarSpec(
        "ai.branespace.spatial.local_lexical.default",
        "spatial_local_lexical",
        "spatial.semantic_neighborhood.rank",
        "ai.branespace.core.spatial_semantics",
        "spatial.semantic_neighborhood.rank.v1",
    ),
}


def exact_clean_repositories(
    projects: Mapping[str, tuple[Path, str]],
) -> dict[str, ExactRepository]:
    """Bind source projects, then verify every complete checkout once."""

    repositories = {}
    roots = {}
    for role, (project, commit) in projects.items():
        pin, root = locate_project_source(role, project, commit)
        if root in roots and roots[root] != commit:
            raise ReleaseValidationError("one source checkout has conflicting release pins")
        roots[root] = commit
        repositories[role] = ExactRepository(
            role,
            pin.repository_id,
            root,
            commit,
            pin.source_subpath,
        )
    for root, commit in roots.items():
        verify_exact_pinned_worktree(root, commit, "release source")
    return repositories


def capture_catalogs(
    repositories: Mapping[str, ExactRepository],
    *,
    workspace: Path,
    retained_files: dict[Path, PinnedFile] | None = None,
) -> CatalogCapture:
    """Stage the exact manifest whitelists and derive all locked coordinates."""

    if set(repositories) != {
        "core",
        "ollama_provider",
        "openai_provider",
        "public_text_link_filter",
        "agentic_engine",
        "memory",
        "macos_computer_resource",
        "spatial_local_lexical",
    }:
        raise ReleaseValidationError("release source repository inventory is invalid")
    if retained_files:
        raise ReleaseValidationError("retained catalog output must be empty")
    pending_files = {} if retained_files is not None else None
    captures: dict[str, PluginCapture] = {}
    catalog_roots: dict[str, Path] = {}
    for role in CATALOG_PATHS:
        root = workspace / role
        root.mkdir(mode=0o700, parents=True)
        os.chmod(root, 0o700)
        catalog_roots[role] = root
    for directory, expected_id in CORE_PLUGIN_LAYOUT:
        capture = _capture_plugin(
            repositories["core"],
            source_root=PurePosixPath("plugins") / directory,
            destination=catalog_roots["core"] / directory,
            expected_id=expected_id,
            retained_files=pending_files,
        )
        _add_capture(captures, capture)
    external = (
        ("ollama_provider", PurePosixPath("."), LOCKED_PLUGIN_IDS["ollama"]),
        ("openai_provider", PurePosixPath("."), LOCKED_PLUGIN_IDS["openai"]),
        (
            "public_text_link_filter",
            PurePosixPath("."),
            LOCKED_PLUGIN_IDS["public_text_link_filter"],
        ),
        ("agentic_engine", PurePosixPath("."), LOCKED_PLUGIN_IDS["agentic_engine"]),
        ("memory", PurePosixPath("."), LOCKED_PLUGIN_IDS["memory"]),
        (
            "macos_computer_resource",
            PurePosixPath("plugins/provider.computer.local_macos"),
            LOCKED_PLUGIN_IDS["macos_computer_resource"],
        ),
        (
            "spatial_local_lexical",
            PurePosixPath("."),
            LOCKED_PLUGIN_IDS["spatial_local_lexical"],
        ),
    )
    for role, source_root, expected_id in external:
        capture = _capture_plugin(
            repositories[role],
            source_root=source_root,
            destination=(catalog_roots[role] / EXPECTED_CATALOG_PLUGIN_DIRECTORIES[role][0]),
            expected_id=expected_id,
            retained_files=pending_files,
        )
        _add_capture(captures, capture)
    agentic = repositories["agentic_engine"]
    compaction = replace(agentic, source_subpath=compaction_source_subpath(agentic.source_subpath))
    _add_capture(
        captures,
        _capture_plugin(
            compaction,
            source_root=PurePosixPath("."),
            destination=catalog_roots["agentic_engine"] / COMPACTION_PROJECT,
            expected_id=COMPACTION_PLUGIN_ID,
            retained_files=pending_files,
        ),
    )
    if set(captures) != {
        COMPACTION_PLUGIN_ID,
        *(plugin_id for _directory, plugin_id in CORE_PLUGIN_LAYOUT),
        LOCKED_PLUGIN_IDS["ollama"],
        LOCKED_PLUGIN_IDS["openai"],
        LOCKED_PLUGIN_IDS["public_text_link_filter"],
        LOCKED_PLUGIN_IDS["agentic_engine"],
        LOCKED_PLUGIN_IDS["memory"],
        LOCKED_PLUGIN_IDS["macos_computer_resource"],
        LOCKED_PLUGIN_IDS["spatial_local_lexical"],
    }:
        raise ReleaseValidationError("release catalog plugin inventory is invalid")
    catalogs: dict[str, object] = {"digest_protocol": "branespace.release_catalog_tree.v1"}
    try:
        for role, root in catalog_roots.items():
            catalogs[role] = {
                "bundle_path": CATALOG_PATHS[role],
                "tree_sha256": catalog_tree_sha256(root),
            }
    except CompatibilityLockError as exc:
        raise ReleaseValidationError("release catalog digest derivation failed") from exc
    plugins = _locked_plugins(captures)
    result = CatalogCapture(
        catalogs=catalogs,
        plugins=plugins,
        sidecars=_derive_sidecars(captures, plugins),
    )
    if retained_files is not None and pending_files is not None:
        retained_files.update(pending_files)
    return result


def read_pinned_file(repository: ExactRepository, relative: PurePosixPath) -> PinnedFile:
    """Read one regular Git blob and retain its executable bit."""

    safe = _safe_relative(PurePosixPath(repository.source_subpath) / _safe_relative(relative))
    listing = git_bytes(
        repository.root,
        "ls-tree",
        "-z",
        repository.commit,
        "--",
        safe.as_posix(),
    )
    records = tuple(record for record in listing.split(b"\0") if record)
    if len(records) != 1:
        raise ReleaseValidationError("a manifest-declared release source is absent")
    try:
        metadata, encoded_path = records[0].split(b"\t", 1)
        mode, kind, object_id = metadata.split(b" ", 2)
        found_path = encoded_path.decode("utf-8")
        object_name = object_id.decode("ascii")
    except (UnicodeError, ValueError) as exc:
        raise ReleaseValidationError("Git returned malformed release source metadata") from exc
    if mode not in {b"100644", b"100755"} or kind != b"blob" or found_path != safe.as_posix():
        raise ReleaseValidationError("a manifest-declared source is not a regular Git blob")
    try:
        size = int(git_text(repository.root, "cat-file", "-s", object_name))
    except ValueError as exc:
        raise ReleaseValidationError("Git returned an invalid release blob size") from exc
    if not 0 <= size <= MAX_PINNED_FILE_BYTES:
        raise ReleaseValidationError("a manifest-declared release source is too large")
    contents = git_bytes(repository.root, "cat-file", "blob", object_name)
    if len(contents) != size:
        raise ReleaseValidationError("Git returned a truncated release blob")
    return PinnedFile(contents, mode == b"100755")


def git_text(repository: Path, *arguments: str) -> str:
    try:
        decoded = git_bytes(repository, *arguments).decode("utf-8")
    except UnicodeError as exc:
        raise ReleaseValidationError("Git returned non-UTF-8 release metadata") from exc
    return decoded.strip()


def git_bytes(repository: Path, *arguments: str) -> bytes:
    authority = git_object_authority_snapshot(repository)
    contents = run_captured_process_bytes(
        (
            trusted_git_executable(),
            "-C",
            str(repository),
            "--literal-pathspecs",
            *arguments,
        ),
        cwd=repository,
        environment=trusted_git_environment(),
        timeout_seconds=30,
        label="exact release Git inspection",
        maximum_bytes=MAX_GIT_CAPTURE_BYTES,
    )
    require_git_object_authority_current(repository, authority)
    return contents


def _capture_plugin(
    repository: ExactRepository,
    *,
    source_root: PurePosixPath,
    destination: Path,
    expected_id: str,
    retained_files: dict[Path, PinnedFile] | None = None,
) -> PluginCapture:
    manifest_source = read_pinned_file(repository, source_root / "plugin.json")
    manifest_mapping = _strict_json_object(manifest_source.contents)
    try:
        manifest = PluginManifest.from_source_mapping(manifest_mapping)
    except PluginManifestValidationError as exc:
        raise ReleaseValidationError("a pinned plugin manifest is invalid") from exc
    if manifest.id != expected_id:
        raise ReleaseValidationError("a pinned plugin manifest has the wrong identity")
    declared = ("plugin.json", *manifest.runtime_artifacts, *manifest.migrations)
    if len(declared) != len(set(declared)):
        raise ReleaseValidationError("a pinned plugin repeats a catalog artifact")
    if destination.is_symlink() or (destination.exists() and not destination.is_dir()):
        raise ReleaseValidationError("release catalog destination is unsafe")
    destination.mkdir(mode=0o700, parents=True, exist_ok=True)
    if any(destination.iterdir()):
        raise ReleaseValidationError("release catalog destination is not empty")
    os.chmod(destination, 0o700)
    pending_files: dict[Path, PinnedFile] = {}
    runtime_files: list[RuntimeArtifactFile] = []
    for relative_text in declared:
        relative = _safe_relative(PurePosixPath(relative_text))
        source = (
            manifest_source
            if relative == PurePosixPath("plugin.json")
            else read_pinned_file(repository, source_root / relative)
        )
        target = destination.joinpath(*relative.parts)
        if retained_files is not None:
            if target in retained_files:
                raise ReleaseValidationError("retained catalog file path is duplicated")
            pending_files[target] = source
        target.parent.mkdir(mode=0o700, parents=True, exist_ok=True)
        os.chmod(target.parent, 0o700)
        try:
            with target.open("xb") as stream:
                stream.write(source.contents)
            os.chmod(target, 0o600)
        except OSError as exc:
            raise ReleaseValidationError("release catalog staging failed") from exc
        if relative_text in manifest.runtime_artifacts:
            runtime_files.append(
                RuntimeArtifactFile(
                    path=relative_text,
                    executable=source.executable,
                    size_bytes=len(source.contents),
                    content_digest=_digest(source.contents),
                )
            )
    actual = {
        path.relative_to(destination).as_posix()
        for path in destination.rglob("*")
        if path.is_file()
    }
    if actual != set(declared):
        raise ReleaseValidationError("release catalog is not the exact manifest whitelist")
    try:
        runtime_revision = (
            derive_runtime_artifact_revision(plugin_id=manifest.id, artifacts=runtime_files)
            if runtime_files
            else None
        )
    except RuntimeArtifactValidationError as exc:
        raise ReleaseValidationError("plugin runtime artifact revision is invalid") from exc
    capture = PluginCapture(
        plugin_id=manifest.id,
        version=manifest.version,
        source_manifest_sha256=_digest(manifest_source.contents),
        activated_manifest_digest=manifest_contract_digest(manifest),
        runtime_artifact_revision=runtime_revision,
        manifest=manifest,
    )
    if retained_files is not None:
        retained_files.update(pending_files)
    return capture


def _locked_plugins(captures: Mapping[str, PluginCapture]) -> dict[str, object]:
    result: dict[str, object] = {}
    for role, plugin_id in LOCKED_PLUGIN_IDS.items():
        capture = captures[plugin_id]
        if capture.runtime_artifact_revision is None:
            raise ReleaseValidationError("a locked provider has no runtime artifact revision")
        result[role] = {
            "plugin_id": capture.plugin_id,
            "plugin_version": capture.version,
            "source_manifest_sha256": capture.source_manifest_sha256,
            "activated_manifest_digest": capture.activated_manifest_digest,
            "runtime_artifact_revision": capture.runtime_artifact_revision,
        }
    return result


def _derive_sidecars(
    captures: Mapping[str, PluginCapture],
    plugins: Mapping[str, object],
) -> dict[str, object]:
    result: dict[str, object] = {}
    for role, spec in SIDECAR_SPECS.items():
        provider = captures[LOCKED_PLUGIN_IDS[spec.plugin_role]]
        steward = captures[spec.steward_plugin_id]
        packages = tuple(
            package
            for package in steward.manifest.capabilities.contracts
            if package.contract_id == spec.contract_id
            and package.capability_name == spec.capability_name
        )
        if len(packages) != 1:
            raise ReleaseValidationError("a fixed capability contract is absent or ambiguous")
        contract_digest = capability_contract_digest(
            steward_plugin_id=spec.steward_plugin_id,
            package=packages[0],
        )
        declarations = tuple(
            provided
            for provided in provider.manifest.capabilities.provides
            if provided.name == spec.capability_name
        )
        references = tuple(
            reference
            for declaration in declarations
            for reference in declaration.contract_references
            if (
                reference.steward_plugin_id,
                reference.contract_id,
                reference.contract_digest,
            )
            == (spec.steward_plugin_id, spec.contract_id, contract_digest)
        )
        if len(declarations) != 1 or len(references) != 1:
            raise ReleaseValidationError("a provider does not claim its exact fixed contract")
        plugin = _mapping(plugins[spec.plugin_role])
        result[role] = {
            "provider_id": spec.provider_id,
            "provider_plugin_id": provider.plugin_id,
            "capability_name": spec.capability_name,
            "activated_manifest_digest": plugin["activated_manifest_digest"],
            "runtime_artifact_revision": plugin["runtime_artifact_revision"],
            "steward_plugin_id": spec.steward_plugin_id,
            "contract_id": spec.contract_id,
            "contract_digest": contract_digest,
        }
    return result


def _strict_json_object(contents: bytes) -> dict[str, object]:
    def unique(pairs: list[tuple[str, object]]) -> dict[str, object]:
        result: dict[str, object] = {}
        for key, value in pairs:
            if key in result:
                raise ValueError("duplicate key")
            result[key] = value
        return result

    try:
        value = json.loads(
            contents.decode("utf-8"),
            object_pairs_hook=unique,
            parse_constant=lambda _value: (_ for _ in ()).throw(ValueError("constant")),
        )
    except (UnicodeError, ValueError, json.JSONDecodeError, RecursionError) as exc:
        raise ReleaseValidationError("a pinned plugin manifest is not strict JSON") from exc
    if type(value) is not dict:
        raise ReleaseValidationError("a pinned plugin manifest must be one object")
    return value


def _safe_relative(path: PurePosixPath) -> PurePosixPath:
    value = path.as_posix()
    if (
        not value
        or value != value.strip()
        or path.is_absolute()
        or any(part in {"", ".", ".."} for part in path.parts)
    ):
        raise ReleaseValidationError("a manifest-declared path is unsafe")
    return path


def _add_capture(captures: dict[str, PluginCapture], capture: PluginCapture) -> None:
    if capture.plugin_id in captures:
        raise ReleaseValidationError("release catalogs repeat a plugin identity")
    captures[capture.plugin_id] = capture


def _mapping(value: object) -> Mapping[str, object]:
    if type(value) is not dict:
        raise ReleaseValidationError("derived lock coordinate is not an object")
    return value


def _digest(contents: bytes) -> str:
    return f"sha256:{hashlib.sha256(contents).hexdigest()}"


__all__ = (
    "CatalogCapture",
    "ExactRepository",
    "capture_catalogs",
    "exact_clean_repositories",
    "read_pinned_file",
)
