"""Extract the exact four-role live coordinates from the canonical RC lock."""

from __future__ import annotations

import hashlib
from dataclasses import dataclass
from pathlib import Path

from tools.compatibility.compatibility_lock import (
    CompatibilityLockError,
    canonical_json_bytes,
    load_compatibility_lock,
)
from tools.four_role_acceptance_support.base import (
    AGENT_PROVIDER_ID,
    AGENTIC_PLUGIN_ID,
    COMPUTER_PLUGIN_ID,
    COMPUTER_PROVIDER_ID,
    INFERENCE_MODEL_DIGEST,
    INFERENCE_MODEL_ID,
    MEMORY_OBSERVE_PROVIDER_ID,
    MEMORY_PLUGIN_ID,
    MEMORY_RECALL_PROVIDER_ID,
    MEMORY_REVECTORIZE_PROVIDER_ID,
    OLLAMA_EMBEDDING_PROVIDER_ID,
    OLLAMA_INFERENCE_PROVIDER_ID,
    OLLAMA_PLUGIN_ID,
    PUBLIC_TEXT_LINK_FILTER_PLUGIN_ID,
    PUBLIC_TEXT_LINK_FILTER_PROVIDER_ID,
    SOURCE_EMBEDDING_MODEL_DIGEST,
    SOURCE_EMBEDDING_MODEL_ID,
    TARGET_EMBEDDING_DIMENSIONS,
    TARGET_EMBEDDING_MODEL_DIGEST,
    TARGET_EMBEDDING_MODEL_ID,
    CatalogEvidence,
    FourRoleAcceptanceError,
    require_loopback_root,
    required_mapping,
)
from tools.release_foundation.source_coordinates import COMPACTION_PLUGIN_ID, SourcePin
from tools.release_support.identity import BuildProfile

SOURCE_ROLES = (
    "core",
    "ollama_provider",
    "public_text_link_filter",
    "agentic_engine",
    "memory",
    "macos_computer_resource",
)
PLUGIN_ROLES = (
    "context_compaction",
    "ollama",
    "public_text_link_filter",
    "agentic_engine",
    "memory",
    "macos_computer_resource",
)
SIDECAR_ROLES = (
    "agent_run",
    "leaf_model_infer",
    "model_embed",
    "sequential_response_transform",
    "memory_recall",
    "memory_observe",
    "memory_revectorize",
    "computer_execute",
)


@dataclass(frozen=True, slots=True)
class LockedPlugin:
    role: str
    plugin_id: str
    plugin_version: str
    source_manifest_sha256: str
    activated_manifest_digest: str
    runtime_artifact_revision: str


@dataclass(frozen=True, slots=True)
class LockedProviderSidecar:
    role: str
    provider_id: str
    provider_plugin_id: str
    capability_name: str
    activated_manifest_digest: str
    runtime_artifact_revision: str
    steward_plugin_id: str
    contract_id: str
    contract_digest: str

    def public_mapping(self) -> dict[str, object]:
        return {
            "provider_id": self.provider_id,
            "provider_plugin_id": self.provider_plugin_id,
            "capability_name": self.capability_name,
            "activated_manifest_digest": self.activated_manifest_digest,
            "runtime_artifact_revision": self.runtime_artifact_revision,
            "steward_plugin_id": self.steward_plugin_id,
            "contract_id": self.contract_id,
            "contract_digest": self.contract_digest,
        }


@dataclass(frozen=True, slots=True)
class LockedModel:
    role: str
    provider_id: str
    capability_name: str
    model_id: str
    manifest_sha256: str
    dimensions: int | None


@dataclass(frozen=True, slots=True)
class FourRoleLock:
    sha256: str
    core_commit: str
    ollama_provider_commit: str
    public_text_link_filter_commit: str
    agentic_engine_commit: str
    memory_commit: str
    computer_commit: str
    catalog_tree_sha256: tuple[tuple[str, str], ...]
    plugins: tuple[LockedPlugin, ...]
    provider_sidecars: tuple[LockedProviderSidecar, ...]
    memory_plugin_id: str
    memory_recall_provider_id: str
    memory_observe_provider_id: str
    memory_scope_id: str
    ollama_base_url: str
    ollama_client_executable_path: str
    ollama_client_executable_sha256: str
    ollama_client_version: str
    ollama_server_version: str
    server_dependency_lock_path: str
    server_dependency_lock_sha256: str
    dev_dependency_lock_path: str
    dev_dependency_lock_sha256: str
    core_wheel_sha256: str
    inference_model: LockedModel
    source_embedding_model: LockedModel
    target_embedding_model: LockedModel
    source_coordinates: tuple[tuple[str, SourcePin], ...] = ()

    def catalog_digest(self, role: str) -> str:
        matches = tuple(value for key, value in self.catalog_tree_sha256 if key == role)
        if len(matches) != 1:
            raise FourRoleAcceptanceError("Compatibility lock catalog role is invalid.")
        return matches[0]


def load_four_role_lock(
    path: Path, *, build_profile: BuildProfile = BuildProfile.ORIGINAL
) -> FourRoleLock:
    try:
        value = load_compatibility_lock(path)
        validated_bytes = canonical_json_bytes(value)
    except CompatibilityLockError as exc:
        raise FourRoleAcceptanceError("Compatibility lock validation failed.") from exc
    source_pins = required_mapping(value.get("source_pins"), "source pins")
    catalogs = required_mapping(value.get("catalogs"), "catalog locks")
    plugins_value = required_mapping(value.get("plugins"), "plugin locks")
    sidecars_value = required_mapping(value.get("provider_sidecars"), "provider sidecars")
    probe = required_mapping(value.get("memory_candidate_probe"), "Memory candidate probe")
    host = required_mapping(value.get("qualified_host"), "qualified host")
    version, build = build_profile.macos
    if host != {
        "operating_system": "macos",
        "operating_system_version": version,
        "operating_system_build": build,
        "architecture": "arm64",
        "python_implementation": "CPython",
        "python_version": "3.14.5",
        "pip_version": "26.1.1",
    }:
        raise FourRoleAcceptanceError("Compatibility lock qualified host is invalid.")
    ollama = required_mapping(value.get("ollama"), "Ollama lock")
    models = required_mapping(value.get("models"), "model locks")
    dependency_locks = required_mapping(value.get("dependency_locks"), "dependency locks")
    server_lock = required_mapping(
        dependency_locks.get("server_macos_arm64_py314"),
        "server dependency lock",
    )
    dev_lock = required_mapping(
        dependency_locks.get("dev_macos_arm64_py314"),
        "development dependency lock",
    )
    artifacts = required_mapping(value.get("artifacts"), "artifact locks")
    core_wheel = required_mapping(artifacts.get("core_wheel"), "Core wheel lock")

    plugins = tuple(
        _locked_plugin(role, required_mapping(plugins_value.get(role), f"{role} plugin"))
        for role in PLUGIN_ROLES
    )
    sidecars = tuple(
        _locked_sidecar(
            role,
            required_mapping(sidecars_value.get(role), f"{role} provider sidecar"),
        )
        for role in SIDECAR_ROLES
    )
    inference = _locked_model(
        "inference",
        required_mapping(models.get("inference"), "inference model"),
    )
    source = _locked_model(
        "embedding_source",
        required_mapping(models.get("embedding_source"), "source embedding model"),
    )
    target = _locked_model(
        "embedding_target",
        required_mapping(models.get("embedding_target"), "target embedding model"),
    )
    lock = FourRoleLock(
        sha256="sha256:" + hashlib.sha256(validated_bytes).hexdigest(),
        source_coordinates=tuple(
            (role, SourcePin.parse(role, required_mapping(source_pins[role], role)))
            for role in SOURCE_ROLES
        ),
        core_commit=_commit(source_pins, "core"),
        ollama_provider_commit=_commit(source_pins, "ollama_provider"),
        public_text_link_filter_commit=_commit(
            source_pins,
            "public_text_link_filter",
        ),
        agentic_engine_commit=_commit(source_pins, "agentic_engine"),
        memory_commit=_commit(source_pins, "memory"),
        computer_commit=_commit(source_pins, "macos_computer_resource"),
        catalog_tree_sha256=tuple(
            (
                role,
                str(required_mapping(catalogs.get(role), f"{role} catalog")["tree_sha256"]),
            )
            for role in SOURCE_ROLES
        ),
        plugins=plugins,
        provider_sidecars=sidecars,
        memory_plugin_id=str(probe["memory_plugin_id"]),
        memory_recall_provider_id=str(probe["memory_recall_provider_id"]),
        memory_observe_provider_id=str(probe["memory_observe_provider_id"]),
        memory_scope_id=str(probe["memory_scope_id"]),
        ollama_base_url=require_loopback_root(ollama.get("base_url")),
        ollama_client_executable_path=str(ollama["client_executable_path"]),
        ollama_client_executable_sha256=str(ollama["client_executable_sha256"]),
        ollama_client_version=str(ollama["client_version"]),
        ollama_server_version=str(ollama["server_version"]),
        server_dependency_lock_path=str(server_lock["bundle_path"]),
        server_dependency_lock_sha256=str(server_lock["sha256"]),
        dev_dependency_lock_path=str(dev_lock["bundle_path"]),
        dev_dependency_lock_sha256=str(dev_lock["sha256"]),
        core_wheel_sha256=str(core_wheel["sha256"]),
        inference_model=inference,
        source_embedding_model=source,
        target_embedding_model=target,
    )
    _validate_four_role_coordinates(lock)
    return lock


def validate_catalog_evidence(lock: FourRoleLock, evidence: CatalogEvidence) -> None:
    validate_catalog_digests(lock, evidence.role_tree_sha256)
    for expected in lock.plugins:
        actual = evidence.plugin_source(expected.plugin_id)
        if (
            actual.plugin_version != expected.plugin_version
            or actual.source_manifest_sha256 != expected.source_manifest_sha256
        ):
            raise FourRoleAcceptanceError("Staged plugin source does not match the lock.")


def validate_catalog_digests(
    lock: FourRoleLock,
    role_digests: tuple[tuple[str, str], ...],
) -> None:
    actual = dict(role_digests)
    if len(actual) != len(role_digests) or set(actual) != set(SOURCE_ROLES):
        raise FourRoleAcceptanceError("Staged catalog role evidence is invalid.")
    if any(actual[role] != lock.catalog_digest(role) for role in SOURCE_ROLES):
        raise FourRoleAcceptanceError("Staged catalog tree does not match the lock.")


def _commit(source_pins: dict[str, object], role: str) -> str:
    return str(required_mapping(source_pins.get(role), f"{role} source pin")["commit"])


def _locked_plugin(role: str, value: dict[str, object]) -> LockedPlugin:
    return LockedPlugin(
        role=role,
        plugin_id=str(value["plugin_id"]),
        plugin_version=str(value["plugin_version"]),
        source_manifest_sha256=str(value["source_manifest_sha256"]),
        activated_manifest_digest=str(value["activated_manifest_digest"]),
        runtime_artifact_revision=str(value["runtime_artifact_revision"]),
    )


def _locked_sidecar(role: str, value: dict[str, object]) -> LockedProviderSidecar:
    return LockedProviderSidecar(role=role, **{key: str(item) for key, item in value.items()})


def _locked_model(role: str, value: dict[str, object]) -> LockedModel:
    dimensions = value.get("dimensions")
    return LockedModel(
        role=role,
        provider_id=str(value["provider_id"]),
        capability_name=str(value["capability_name"]),
        model_id=str(value["model_id"]),
        manifest_sha256=str(value["manifest_sha256"]),
        dimensions=dimensions if type(dimensions) is int else None,
    )


def _validate_four_role_coordinates(lock: FourRoleLock) -> None:
    if lock.server_dependency_lock_path != "locks/pylock.server-macos-arm64-py314.toml":
        raise FourRoleAcceptanceError("Compatibility lock server dependency path is invalid.")
    if lock.dev_dependency_lock_path != "locks/pylock.dev-macos-arm64-py314.toml":
        raise FourRoleAcceptanceError("Compatibility lock development dependency path is invalid.")
    if lock.ollama_client_executable_path != ("/Applications/Ollama.app/Contents/Resources/ollama"):
        raise FourRoleAcceptanceError("Compatibility lock Ollama executable path is invalid.")
    expected_plugins = {
        "context_compaction": COMPACTION_PLUGIN_ID,
        "ollama": OLLAMA_PLUGIN_ID,
        "public_text_link_filter": PUBLIC_TEXT_LINK_FILTER_PLUGIN_ID,
        "agentic_engine": AGENTIC_PLUGIN_ID,
        "memory": MEMORY_PLUGIN_ID,
        "macos_computer_resource": COMPUTER_PLUGIN_ID,
    }
    if {item.role: item.plugin_id for item in lock.plugins} != expected_plugins:
        raise FourRoleAcceptanceError("Compatibility lock plugin identities are invalid.")
    expected_sidecars = {
        "agent_run": (AGENT_PROVIDER_ID, AGENTIC_PLUGIN_ID, "agent.run"),
        "leaf_model_infer": (OLLAMA_INFERENCE_PROVIDER_ID, OLLAMA_PLUGIN_ID, "model.infer"),
        "model_embed": (OLLAMA_EMBEDDING_PROVIDER_ID, OLLAMA_PLUGIN_ID, "model.embed"),
        "sequential_response_transform": (
            PUBLIC_TEXT_LINK_FILTER_PROVIDER_ID,
            PUBLIC_TEXT_LINK_FILTER_PLUGIN_ID,
            "agent.run.sequential.response.transform",
        ),
        "memory_recall": (MEMORY_RECALL_PROVIDER_ID, MEMORY_PLUGIN_ID, "memory.recall"),
        "memory_observe": (MEMORY_OBSERVE_PROVIDER_ID, MEMORY_PLUGIN_ID, "memory.observe"),
        "memory_revectorize": (
            MEMORY_REVECTORIZE_PROVIDER_ID,
            MEMORY_PLUGIN_ID,
            "memory.revectorize",
        ),
        "computer_execute": (COMPUTER_PROVIDER_ID, COMPUTER_PLUGIN_ID, "computer.execute"),
    }
    actual_sidecars = {
        item.role: (item.provider_id, item.provider_plugin_id, item.capability_name)
        for item in lock.provider_sidecars
    }
    if actual_sidecars != expected_sidecars:
        raise FourRoleAcceptanceError("Compatibility lock provider identities are invalid.")
    probe_sidecars = {item.role: item for item in lock.provider_sidecars}
    if (
        lock.memory_plugin_id != MEMORY_PLUGIN_ID
        or lock.memory_recall_provider_id != MEMORY_RECALL_PROVIDER_ID
        or lock.memory_observe_provider_id != MEMORY_OBSERVE_PROVIDER_ID
        or probe_sidecars["memory_recall"].provider_id != lock.memory_recall_provider_id
        or probe_sidecars["memory_observe"].provider_id != lock.memory_observe_provider_id
    ):
        raise FourRoleAcceptanceError("Compatibility lock Memory probe is invalid.")

    expected_models = (
        (
            lock.inference_model,
            OLLAMA_INFERENCE_PROVIDER_ID,
            "model.infer",
            INFERENCE_MODEL_ID,
            f"sha256:{INFERENCE_MODEL_DIGEST}",
            None,
        ),
        (
            lock.source_embedding_model,
            OLLAMA_EMBEDDING_PROVIDER_ID,
            "model.embed",
            SOURCE_EMBEDDING_MODEL_ID,
            f"sha256:{SOURCE_EMBEDDING_MODEL_DIGEST}",
            lock.source_embedding_model.dimensions,
        ),
        (
            lock.target_embedding_model,
            OLLAMA_EMBEDDING_PROVIDER_ID,
            "model.embed",
            TARGET_EMBEDDING_MODEL_ID,
            f"sha256:{TARGET_EMBEDDING_MODEL_DIGEST}",
            TARGET_EMBEDDING_DIMENSIONS,
        ),
    )
    if lock.source_embedding_model.dimensions is None:
        raise FourRoleAcceptanceError("Compatibility lock source dimensions are invalid.")
    for model, provider, capability, model_id, digest, dimensions in expected_models:
        if (
            model.provider_id,
            model.capability_name,
            model.model_id,
            model.manifest_sha256,
            model.dimensions,
        ) != (provider, capability, model_id, digest, dimensions):
            raise FourRoleAcceptanceError("Compatibility lock model coordinates are invalid.")


__all__ = (
    "FourRoleLock",
    "LockedModel",
    "LockedPlugin",
    "LockedProviderSidecar",
    "load_four_role_lock",
    "validate_catalog_digests",
    "validate_catalog_evidence",
)
