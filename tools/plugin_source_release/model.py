"""Frozen coordinates and value objects for the first-party plugin source archive."""

from __future__ import annotations

import re
from collections.abc import Mapping
from dataclasses import dataclass
from pathlib import Path, PurePosixPath
from types import MappingProxyType

from tools.release_foundation.errors import ReleaseValidationError
from tools.release_foundation.source_coordinates import SourcePin
from tools.release_support.identity import SOURCE_DATE_EPOCH

SCHEMA_ID = "branespace.first_party_plugin_source_release.v1"
SCHEMA_VERSION = 1
PROJECTION_SCHEMA_ID = "branespace.public_plugin_compatibility_projection.v1"
PROJECTION_SCHEMA_VERSION = 1
ARCHIVE_PROFILE = "branespace.normalized_ustar_gzip.v1"
SOURCE_TREE_DIGEST_PROTOCOL = "branespace.plugin_source_tree.v1"
CATALOG_TREE_DIGEST_PROTOCOL = "branespace.release_catalog_tree.v1"
ARCHIVE_ROOT = "branespace-first-party-plugin-sources"
MANIFEST_PATH = "manifest.json"
PROJECTION_PATH = "compatibility-projection.json"
SPDX_PATH = "legal/sbom.spdx.json"
THIRD_PARTY_NOTICES_PATH = "legal/THIRD_PARTY_NOTICES.txt"
SPDX_NAMESPACE_BASE = "https://branespace.ai/spdx/first-party-plugin-sources"
RUNTIME_DEPENDENCY_DECLARATION_PROTOCOL = (
    "branespace.first_party_plugin_runtime_dependency_declaration.v1"
)
RUNTIME_IMPORT_CORROBORATION_PROTOCOL = "branespace.python_runtime_import_static_corroboration.v1"
RUNTIME_QUALIFICATION_PROTOCOL = "branespace.repo_owned_installed_core_verifier.v1"

AGPL_3_ONLY_LICENSE_SHA256 = (
    "sha256:57c8ff33c9c0cfc3ef00e650a1cc910d7ee479a8bc509f6c9209a7c2a11399d6"
)

_COMMIT_PATTERN = re.compile(r"[0-9a-f]{40}")
_SHA256_PATTERN = re.compile(r"sha256:[0-9a-f]{64}")


class PluginSourceReleaseError(RuntimeError):
    """Raised when plugin source release inputs or artifact bytes are invalid."""


@dataclass(frozen=True, slots=True)
class RoleContract:
    """One first-party project and its installable catalog projection."""

    role: str
    repository_id: str
    plugin_key: str
    plugin_id: str
    source_root: PurePosixPath
    catalog_directory: str
    external_prerequisites: tuple[Mapping[str, object], ...]
    declared_external_python_distributions: tuple[str, ...]
    declared_external_python_import_roots: tuple[str, ...]


def _prerequisite(identifier: str, kind: str, description: str) -> Mapping[str, object]:
    return MappingProxyType(
        {
            "id": identifier,
            "kind": kind,
            "description": description,
            "redistributed": False,
        }
    )


ROLE_CONTRACTS = (
    RoleContract(
        role="agentic_engine",
        repository_id="agentic_engine",
        plugin_key="agentic_engine",
        plugin_id="ai.branespace.core.agentic_engine",
        source_root=PurePosixPath("."),
        catalog_directory="agentic_engine",
        external_prerequisites=(),
        declared_external_python_distributions=(),
        declared_external_python_import_roots=(),
    ),
    RoleContract(
        role="memory",
        repository_id="memory",
        plugin_key="memory",
        plugin_id="ai.branespace.memory.local_vector",
        source_root=PurePosixPath("."),
        catalog_directory="memory",
        external_prerequisites=(),
        declared_external_python_distributions=(),
        declared_external_python_import_roots=(),
    ),
    RoleContract(
        role="macos_computer_resource",
        repository_id="agentic_computer_resource_local",
        plugin_key="macos_computer_resource",
        plugin_id="ai.branespace.provider.computer.local_macos",
        source_root=PurePosixPath("plugins/provider.computer.local_macos"),
        catalog_directory="provider.computer.local_macos",
        external_prerequisites=(
            _prerequisite(
                "macos_host",
                "operating_system",
                "A compatible macOS host; Apple platform software is not redistributed.",
            ),
        ),
        declared_external_python_distributions=(),
        declared_external_python_import_roots=(),
    ),
    RoleContract(
        role="ollama_provider",
        repository_id="provider.ollama",
        plugin_key="ollama",
        plugin_id="ai.branespace.provider.ollama",
        source_root=PurePosixPath("."),
        catalog_directory="provider.ollama",
        external_prerequisites=(
            _prerequisite(
                "ollama_service_and_models",
                "external_service_and_model",
                "An operator-provided Ollama service and models; neither is redistributed.",
            ),
        ),
        declared_external_python_distributions=(),
        declared_external_python_import_roots=(),
    ),
    RoleContract(
        role="openai_provider",
        repository_id="provider.openai",
        plugin_key="openai",
        plugin_id="ai.branespace.provider.openai",
        source_root=PurePosixPath("."),
        catalog_directory="provider.openai",
        external_prerequisites=(
            _prerequisite(
                "openai_api",
                "external_service",
                "An operator-provided OpenAI API account; the service is not redistributed.",
            ),
        ),
        declared_external_python_distributions=(),
        declared_external_python_import_roots=(),
    ),
    RoleContract(
        role="public_text_link_filter",
        repository_id="provider.public_text_link_filter",
        plugin_key="public_text_link_filter",
        plugin_id="ai.branespace.provider.public_text_link_filter",
        source_root=PurePosixPath("."),
        catalog_directory="provider.public_text_link_filter",
        external_prerequisites=(),
        declared_external_python_distributions=(),
        declared_external_python_import_roots=(),
    ),
    RoleContract(
        role="spatial_local_lexical",
        repository_id="spatial.local_lexical",
        plugin_key="spatial_local_lexical",
        plugin_id="ai.branespace.spatial.local_lexical",
        source_root=PurePosixPath("."),
        catalog_directory="spatial.local_lexical",
        external_prerequisites=(),
        declared_external_python_distributions=(),
        declared_external_python_import_roots=(),
    ),
)

ROLE_BY_NAME = MappingProxyType({contract.role: contract for contract in ROLE_CONTRACTS})
ROLE_NAMES = tuple(contract.role for contract in ROLE_CONTRACTS)
PLUGIN_KEYS = tuple(contract.plugin_key for contract in ROLE_CONTRACTS)


@dataclass(frozen=True, slots=True)
class PluginSourceRepository:
    """One project at a pinned commit; root always names the full Git checkout."""

    role: str
    repository_id: str
    root: Path
    commit: str
    source_subpath: str = "."

    @property
    def source_pin(self) -> SourcePin:
        value = {"repository_id": self.repository_id, "commit": self.commit}
        if self.source_subpath != ".":
            value["source_subpath"] = self.source_subpath
        return SourcePin.parse(self.role, value)

    def __post_init__(self) -> None:
        if type(self.role) is not str or self.role not in ROLE_BY_NAME:
            raise PluginSourceReleaseError("plugin source repository role is unsupported")
        try:
            _ = self.source_pin
        except ReleaseValidationError as exc:
            raise PluginSourceReleaseError("plugin source repository identity is invalid") from exc
        if not isinstance(self.root, Path):
            raise PluginSourceReleaseError("plugin source repository root must be a Path")
        if type(self.commit) is not str or _COMMIT_PATTERN.fullmatch(self.commit) is None:
            raise PluginSourceReleaseError("plugin source repository commit is invalid")


@dataclass(frozen=True, slots=True)
class PluginSourceReleasePolicy:
    """Owner-approved shared legal anchors for the aggregate source transport."""

    approved_notice_sha256: str | None
    approved_license_sha256: str | None = None
    approved_license_expression: str | None = None

    def __post_init__(self) -> None:
        if self.approved_notice_sha256 is not None and (
            type(self.approved_notice_sha256) is not str
            or _SHA256_PATTERN.fullmatch(self.approved_notice_sha256) is None
        ):
            raise PluginSourceReleaseError("approved NOTICE digest is invalid")
        license_values = (
            self.approved_license_sha256,
            self.approved_license_expression,
        )
        if license_values == (None, None):
            return
        if license_values != (AGPL_3_ONLY_LICENSE_SHA256, "AGPL-3.0-only"):
            raise PluginSourceReleaseError("shared license policy is unsupported or incomplete")


UNSET_STRICT_PUBLIC_POLICY = PluginSourceReleasePolicy(
    approved_notice_sha256=(
        "sha256:666ae43416381478c1aff5835178eb6bce932b82c66285886a669add436afc91"
    ),
)

STRICT_PUBLIC_POLICY = PluginSourceReleasePolicy(
    approved_notice_sha256=(
        "sha256:666ae43416381478c1aff5835178eb6bce932b82c66285886a669add436afc91"
    ),
    approved_license_sha256=AGPL_3_ONLY_LICENSE_SHA256,
    approved_license_expression="AGPL-3.0-only",
)


@dataclass(frozen=True, slots=True)
class PluginSourceReleaseSpec:
    """All local inputs needed to build one isolated candidate archive."""

    output: Path
    compatibility_lock: Path
    repositories: tuple[PluginSourceRepository, ...]
    shared_license: Path
    shared_notice: Path
    policy: PluginSourceReleasePolicy = STRICT_PUBLIC_POLICY

    def __post_init__(self) -> None:
        if any(
            not isinstance(path, Path)
            for path in (
                self.output,
                self.compatibility_lock,
                self.shared_license,
                self.shared_notice,
            )
        ):
            raise PluginSourceReleaseError("plugin source release filesystem inputs must be Paths")
        if type(self.repositories) is not tuple or len(self.repositories) != len(ROLE_NAMES):
            raise PluginSourceReleaseError(
                "plugin source release requires exactly seven source projects"
            )
        if any(type(repository) is not PluginSourceRepository for repository in self.repositories):
            raise PluginSourceReleaseError("plugin source release repository coordinate is invalid")
        if {repository.role for repository in self.repositories} != set(ROLE_NAMES):
            raise PluginSourceReleaseError("plugin source release repository roles are incomplete")
        if type(self.policy) is not PluginSourceReleasePolicy:
            raise PluginSourceReleaseError("plugin source release policy is invalid")


@dataclass(frozen=True, slots=True)
class PluginSourceArtifactIdentity:
    """Digest identity returned only after complete candidate validation."""

    path: Path
    archive_sha256: str
    manifest_sha256: str
    compatibility_projection_sha256: str
    full_compatibility_lock_sha256: str


@dataclass(frozen=True, slots=True)
class CapturedFile:
    """One immutable Git blob or derived catalog file."""

    relative: str
    mode: int
    contents: bytes

    @property
    def sha256(self) -> str:
        import hashlib

        return f"sha256:{hashlib.sha256(self.contents).hexdigest()}"


@dataclass(frozen=True, slots=True)
class RepositoryCapture:
    """Exact source tree plus its installable manifest-whitelist projection."""

    contract: RoleContract
    repository: PluginSourceRepository
    git_tree_sha1: str
    source_tree_sha256: str
    source_files: tuple[CapturedFile, ...]
    catalog_path: str
    catalog_tree_sha256: str
    catalog_files: tuple[CapturedFile, ...]
    plugin_record: Mapping[str, object]
    runtime_import_corroboration: Mapping[str, object]


__all__ = (
    "AGPL_3_ONLY_LICENSE_SHA256",
    "PluginSourceArtifactIdentity",
    "PluginSourceReleaseError",
    "PluginSourceReleasePolicy",
    "PluginSourceReleaseSpec",
    "PluginSourceRepository",
    "ROLE_NAMES",
    "SOURCE_DATE_EPOCH",
    "STRICT_PUBLIC_POLICY",
    "UNSET_STRICT_PUBLIC_POLICY",
)
