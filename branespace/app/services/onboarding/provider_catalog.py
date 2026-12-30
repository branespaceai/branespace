from __future__ import annotations

import functools
import json
import os
import re
import stat
import urllib.parse
from collections.abc import Mapping
from dataclasses import dataclass, replace
from pathlib import Path
from types import MappingProxyType
from typing import Any, Literal

from branespace.app.runtime.computer.platforms import resolve_local_computer_platform
from branespace.app.runtime.plugins.manifest_io import (
    _read_bounded_regular_manifest,
)
from branespace.kernel.domain.extensions.plugins import PluginManifest
from branespace.kernel.domain.extensions.runtime_artifacts import (
    RuntimeArtifactFile,
    derive_runtime_artifact_revision,
    validate_runtime_artifact_digest,
    validate_runtime_artifact_plugin_id,
)
from branespace.kernel.domain.substrate.json_values import json_object_without_duplicate_keys
from branespace.kernel.services.extensions.plugins.activation import manifest_contract_digest

AGENT_PLUGIN_ID = "ai.branespace.core.agentic_engine"
AGENT_PROVIDER_ID = "ai.branespace.core.agentic_engine.agent_run"
SEQUENTIAL_AGENT_PROVIDER_ID = "ai.branespace.core.agentic_engine.agent_run.sequential_trusted_host"
COMPACTION_STEWARD_PLUGIN_ID = "ai.branespace.core.context_assembly"
COMPACTION_PLUGIN_ID = "ai.branespace.context.compaction"
COMPACTION_PROVIDER_ID = "ai.branespace.context.compaction.default"
MEMORY_STEWARD_PLUGIN_ID = "ai.branespace.core.memory"
LOCAL_MEMORY_PLUGIN_ID = "ai.branespace.memory.local_vector"
LOCAL_MEMORY_RECALL_PROVIDER_ID = "ai.branespace.memory.local_vector.recall"
LOCAL_MEMORY_OBSERVE_PROVIDER_ID = "ai.branespace.memory.local_vector.observe"
DEFAULT_MEMORY_SCOPE_ID = "default"
COMPUTER_RESOURCES_STEWARD_PLUGIN_ID = "ai.branespace.core.computer_resources"
TOOLS_STEWARD_PLUGIN_ID = "ai.branespace.core.tools"
# Historical v4 lineage is macOS-specific; never derive it from the current host.
LOCAL_COMPUTER_PLUGIN_ID = "ai.branespace.provider.computer.local_macos"
LOCAL_COMPUTER_PROVIDER_ID = f"{LOCAL_COMPUTER_PLUGIN_ID}.current_user"
SPATIAL_SEMANTICS_STEWARD_PLUGIN_ID = "ai.branespace.core.spatial_semantics"
DOMAIN_RECORDS_STEWARD_PLUGIN_ID = "ai.branespace.core.domain_records"
RELEVANCE_STEWARD_PLUGIN_ID = "ai.branespace.core.relevance"
LOCAL_SCHEDULER_PLUGIN_ID = "ai.branespace.scheduler.local"
LOCAL_RELEVANCE_PLUGIN_ID = "ai.branespace.relevance.local_vector"
SOURCE_READINESS = "source"
RUNTIME_READINESS = "runtime"
ACTIVATION_READINESS = "activation"

PROVIDER_POLICY_RESOURCE_NAME = "provider_policy.json"
PROVIDER_POLICY_SCHEMA_ID = "branespace.onboarding_provider_policy.v1"
_MAX_PROVIDER_POLICY_BYTES = 262_144
_PROVIDER_KEY_PATTERN = re.compile(r"^[a-z][a-z0-9_-]{0,63}$")
_VERSION_PATTERN = re.compile(r"^(?:0|[1-9][0-9]{0,5})(?:\.(?:0|[1-9][0-9]{0,5})){2}$")


class OnboardingProviderPolicyError(ValueError):
    """Raised when the host onboarding provider policy cannot be verified."""


@dataclass(frozen=True, slots=True)
class OnboardingFoundationDefinition:
    plugin_id: str
    label: str
    readiness_requirement: Literal["source", "activation", "runtime"]


@dataclass(frozen=True, slots=True)
class OnboardingProviderDefinition:
    provider_key: str
    label: str
    kind: str
    support_state: str
    plugin_id: str
    model_provider_id: str | None
    embedding_provider_id: str | None
    connection_type_id: str
    required_secret_names: tuple[str, ...]
    suggested_model_ids: tuple[str, ...]
    suggested_embedding_model_ids: tuple[str, ...]
    suggested_base_url: str | None

    def supports(self, manifest: PluginManifest) -> bool:
        provided = {capability.name for capability in manifest.capabilities.provides}
        connection = next(
            (item for item in manifest.connection_types if item.id == self.connection_type_id), None
        )
        return (
            connection is not None
            and tuple(k for k, v in connection.secret_requirements.items() if v.required)
            == self.required_secret_names
            and (self.model_provider_id is None or "model.infer" in provided)
            and (self.embedding_provider_id is None or "model.embed" in provided)
        )


@dataclass(frozen=True, slots=True)
class OnboardingInitialPreferences:
    inference_provider_key: str
    embedding_provider_key: str
    embedding_fallback_provider_key: str


@dataclass(frozen=True, slots=True)
class ApprovedOnboardingProviderRelease:
    definition: OnboardingProviderDefinition
    tier: Literal["starter", "optional"]
    version: str
    manifest_contract_digest: str
    runtime_artifact_revision: str


@dataclass(frozen=True, slots=True)
class OnboardingProviderPolicy:
    schema_version: int
    initial_preferences: OnboardingInitialPreferences
    releases: tuple[ApprovedOnboardingProviderRelease, ...]
    by_key: Mapping[str, ApprovedOnboardingProviderRelease]
    by_plugin_id: Mapping[str, ApprovedOnboardingProviderRelease]
    starter_providers: tuple[OnboardingProviderDefinition, ...]
    catalog_providers: tuple[OnboardingProviderDefinition, ...]
    providers: tuple[OnboardingProviderDefinition, ...]

    def updates(self, session, records):
        from branespace.app.services.extensions.registry_acquisition.sources import (
            official_receipts,
        )

        return official_receipts(
            session,
            [
                r
                for r in records
                if r is not None
                and (base := self.by_plugin_id.get(r.plugin_id))
                and r.version != base.version
            ],
        )

    def release_for(self, manifest, path, home, storage_provider, history=None):
        base = self.by_plugin_id[manifest.id]
        if manifest.version == base.version:
            return base
        with storage_provider.session(readonly=True) as session, session.read_snapshot():
            if history is not None:
                session.history.require_current(history)
            updates = self.updates(session, (session.lifecycle.get(manifest.id),))
        return self.reviewed_release(manifest, path, home, updates)

    def reviewed_release(self, manifest, path, home, updates):
        """Check package custody after releasing the selected-store snapshot."""
        base = self.by_plugin_id[manifest.id]
        if path not in updates:
            return base
        from branespace.app.services.extensions.registry_acquisition.sources import (
            receipt_release,
            require_compatible,
        )

        source, receipt = updates[path]
        try:
            release = receipt_release(home, source, receipt)
            require_compatible(release, source)
        except OSError, ValueError:
            return base
        return self.verified_release(manifest, release)

    def verified_release(self, manifest, release):
        """Apply setup policy to an already custody-checked, compatible release."""
        base = self.by_plugin_id[manifest.id]
        if not _VERSION_PATTERN.fullmatch(manifest.version) or tuple(
            map(int, manifest.version.split("."))
        ) <= tuple(map(int, base.version.split("."))):
            return base
        return self.approved_package(manifest, release) or base

    def approved_package(self, manifest, release):
        """Read setup approval independently of the installed or bundled version."""
        from branespace.app.runtime.registry_acquisition.profile import PROFILE, digest, encode

        base = self.by_plugin_id[manifest.id]
        if not base.definition.supports(manifest) or manifest.type != "provider":
            return None
        contract = manifest_contract_digest(manifest)
        files = {f["path"]: f for f in release["files"]}
        if (
            release["profile"] != PROFILE
            or release["pluginId"] != manifest.id
            or release["version"] != manifest.version
            or files.get("SOURCE.json", {}).get("sha256")
            != digest(encode({**release["source"], "onboarding": contract}))
            or not manifest.runtime_artifacts
            or not set(manifest.runtime_artifacts).issubset(files)
            or any(
                name.casefold() == "source.json"
                for name in (*manifest.runtime_artifacts, *manifest.migrations)
            )
        ):
            return None
        # Registry archives materialize regular, non-executable files.
        revision = derive_runtime_artifact_revision(
            plugin_id=manifest.id,
            artifacts=[
                RuntimeArtifactFile(
                    name, False, files[name]["sizeBytes"], "sha256:" + files[name]["sha256"]
                )
                for name in manifest.runtime_artifacts
            ],
        )
        return replace(
            base,
            version=manifest.version,
            manifest_contract_digest=contract,
            runtime_artifact_revision=revision,
        )


ONBOARDING_COMMON_FOUNDATIONS = (
    OnboardingFoundationDefinition(
        COMPACTION_STEWARD_PLUGIN_ID, "Core context compaction contract", SOURCE_READINESS
    ),
    OnboardingFoundationDefinition(COMPACTION_PLUGIN_ID, "Context compaction", RUNTIME_READINESS),
    OnboardingFoundationDefinition(
        "ai.branespace.core.conversations", "Conversation message source", ACTIVATION_READINESS
    ),
    OnboardingFoundationDefinition(
        "ai.branespace.core.artifacts", "Core artifact contracts", SOURCE_READINESS
    ),
    OnboardingFoundationDefinition(
        "ai.branespace.core.models", "Core model contracts", SOURCE_READINESS
    ),
    OnboardingFoundationDefinition(
        "ai.branespace.core.agent_runtime", "Core agent runtime contracts", SOURCE_READINESS
    ),
    OnboardingFoundationDefinition(
        MEMORY_STEWARD_PLUGIN_ID, "Core Memory contracts", SOURCE_READINESS
    ),
    OnboardingFoundationDefinition(
        COMPUTER_RESOURCES_STEWARD_PLUGIN_ID, "Core computer-resource contracts", SOURCE_READINESS
    ),
    OnboardingFoundationDefinition(
        TOOLS_STEWARD_PLUGIN_ID, "Core image-generation and Web-search contracts", SOURCE_READINESS
    ),
    OnboardingFoundationDefinition(
        SPATIAL_SEMANTICS_STEWARD_PLUGIN_ID, "Core spatial semantics contract", SOURCE_READINESS
    ),
    OnboardingFoundationDefinition(
        DOMAIN_RECORDS_STEWARD_PLUGIN_ID, "Core domain-record contracts", SOURCE_READINESS
    ),
    OnboardingFoundationDefinition(
        RELEVANCE_STEWARD_PLUGIN_ID, "Core relevance contracts", SOURCE_READINESS
    ),
    OnboardingFoundationDefinition(AGENT_PLUGIN_ID, "Agentic engine", RUNTIME_READINESS),
    OnboardingFoundationDefinition(LOCAL_MEMORY_PLUGIN_ID, "Local Memory", RUNTIME_READINESS),
    OnboardingFoundationDefinition(LOCAL_SCHEDULER_PLUGIN_ID, "Local Scheduler", RUNTIME_READINESS),
    OnboardingFoundationDefinition(
        LOCAL_RELEVANCE_PLUGIN_ID, "Local vector relevance", RUNTIME_READINESS
    ),
)
ONBOARDING_ACTIVATION_ONLY_PLUGIN_IDS = frozenset(
    foundation.plugin_id
    for foundation in ONBOARDING_COMMON_FOUNDATIONS
    if foundation.readiness_requirement == ACTIVATION_READINESS
)
ONBOARDING_SOURCE_ONLY_PLUGIN_IDS = frozenset(
    foundation.plugin_id
    for foundation in ONBOARDING_COMMON_FOUNDATIONS
    if foundation.readiness_requirement == SOURCE_READINESS
)


def onboarding_foundations() -> tuple[OnboardingFoundationDefinition, ...]:
    computer = resolve_local_computer_platform()
    return (
        *ONBOARDING_COMMON_FOUNDATIONS[:-1],
        OnboardingFoundationDefinition(computer.plugin_id, computer.label, RUNTIME_READINESS),
        ONBOARDING_COMMON_FOUNDATIONS[-1],
    )


def _text(value: Any, max_bytes: int) -> str:
    if (
        type(value) is not str
        or not value
        or value.strip() != value
        or "\x00" in value
        or len(value.encode("utf-8")) > max_bytes
    ):
        raise OnboardingProviderPolicyError("invalid onboarding provider policy text.")
    return value


def _identifier(value: Any) -> str:
    return validate_runtime_artifact_plugin_id(_text(value, 255))


def _distinct(values: tuple[str, ...]) -> tuple[str, ...]:
    if len(set(values)) != len(values):
        raise OnboardingProviderPolicyError("duplicate onboarding policy value.")
    return values


def _strings(items: Any, count: int, max_bytes: int) -> tuple[str, ...]:
    if type(items) not in (list, tuple) or len(items) > count:
        raise OnboardingProviderPolicyError("invalid onboarding provider policy list.")
    return _distinct(tuple(_text(item, max_bytes) for item in items))


def _require_base_url(value: Any) -> str | None:
    if value is None:
        return None
    candidate = _text(value, 512)
    parsed = urllib.parse.urlsplit(candidate)
    if (
        parsed.scheme not in {"http", "https"}
        or not parsed.hostname
        or parsed.username is not None
        or parsed.password is not None
        or parsed.fragment
    ):
        raise OnboardingProviderPolicyError("invalid policy suggested_base_url.")
    return candidate


def _read_onboarding_provider_policy_bytes() -> bytes:
    """Read the fixed host resource from this trusted Core installation only."""
    try:
        path = Path(__file__).resolve(strict=True).with_name(PROVIDER_POLICY_RESOURCE_NAME)
        info = path.lstat()
        if (
            info.st_nlink != 1
            or getattr(info, "st_file_attributes", 0)
            & getattr(stat, "FILE_ATTRIBUTE_REPARSE_POINT", 0)
            or not 1 <= info.st_size <= _MAX_PROVIDER_POLICY_BYTES
            or (os.name != "nt" and not getattr(os, "O_NOFOLLOW", 0))
        ):
            raise ValueError
        raw = _read_bounded_regular_manifest(path, inspected=info)
        if len(raw) != info.st_size:
            raise ValueError
        return raw
    except (OSError, ValueError) as exc:
        raise OnboardingProviderPolicyError("onboarding provider policy is unavailable.") from exc


def _release(
    *,
    provider_key,
    label,
    tier,
    kind,
    plugin_id,
    version,
    manifest_contract_digest,
    runtime_artifact_revision,
    connection_type_id,
    model_provider_id,
    embedding_provider_id,
    required_secret_names,
    suggested_model_ids=(),
    suggested_embedding_model_ids=(),
    suggested_base_url=None,
) -> ApprovedOnboardingProviderRelease:
    key = _text(provider_key, 64)
    ver = _text(version, 64)
    if (
        not _PROVIDER_KEY_PATTERN.fullmatch(key)
        or not _VERSION_PATTERN.fullmatch(ver)
        or tier not in ("starter", "optional")
        or kind not in ("cloud", "local")
        or (model_provider_id is None and embedding_provider_id is None)
    ):
        raise OnboardingProviderPolicyError("invalid onboarding provider policy entry.")
    return ApprovedOnboardingProviderRelease(
        definition=OnboardingProviderDefinition(
            provider_key=key,
            label=_text(label, 128),
            kind=kind,
            support_state="supported",
            plugin_id=_identifier(plugin_id),
            model_provider_id=None if model_provider_id is None else _identifier(model_provider_id),
            embedding_provider_id=(
                None if embedding_provider_id is None else _identifier(embedding_provider_id)
            ),
            connection_type_id=_identifier(connection_type_id),
            required_secret_names=_strings(required_secret_names, 16, 64),
            suggested_model_ids=_strings(suggested_model_ids, 32, 512),
            suggested_embedding_model_ids=_strings(suggested_embedding_model_ids, 32, 512),
            suggested_base_url=_require_base_url(suggested_base_url),
        ),
        tier=tier,
        version=ver,
        manifest_contract_digest=validate_runtime_artifact_digest(manifest_contract_digest),
        runtime_artifact_revision=validate_runtime_artifact_digest(runtime_artifact_revision),
    )


def _policy(
    *, schema_id, schema_version, providers, initial_preferences
) -> OnboardingProviderPolicy:
    if (
        schema_id != PROVIDER_POLICY_SCHEMA_ID
        or type(schema_version) is not int
        or schema_version != 1
        or type(providers) is not list
        or not 1 <= len(providers) <= 256
        or any(type(row) is not dict for row in providers)
        or type(initial_preferences) is not dict
    ):
        raise OnboardingProviderPolicyError("onboarding provider policy header is invalid.")
    releases = tuple(_release(**row) for row in providers)
    by_key = {r.definition.provider_key: r for r in releases}
    by_plugin_id = {r.definition.plugin_id: r for r in releases}
    if len(by_key) != len(releases) or len(by_plugin_id) != len(releases):
        raise OnboardingProviderPolicyError("duplicate provider key or plugin identity.")
    _distinct(tuple(r.definition.connection_type_id for r in releases))
    _distinct(
        tuple(
            role
            for r in releases
            for role in (r.definition.model_provider_id, r.definition.embedding_provider_id)
            if role is not None
        )
    )

    prefs = OnboardingInitialPreferences(**initial_preferences)
    inference_pref = _text(prefs.inference_provider_key, 64)
    embedding_pref = _text(prefs.embedding_provider_key, 64)
    fallback_pref = _text(prefs.embedding_fallback_provider_key, 64)
    if (
        by_key[inference_pref].definition.model_provider_id is None
        or by_key[embedding_pref].definition.embedding_provider_id is None
        or by_key[fallback_pref].definition.embedding_provider_id is None
    ):
        raise OnboardingProviderPolicyError("initial preferences require role-capable providers.")

    starters = tuple(r.definition for r in releases if r.tier == "starter")
    catalog = tuple(r.definition for r in releases if r.tier == "optional")
    return OnboardingProviderPolicy(
        schema_version=1,
        initial_preferences=prefs,
        releases=releases,
        by_key=MappingProxyType(by_key),
        by_plugin_id=MappingProxyType(by_plugin_id),
        starter_providers=starters,
        catalog_providers=catalog,
        providers=starters + catalog,
    )


def parse_onboarding_provider_policy(raw_bytes: bytes) -> OnboardingProviderPolicy:
    if type(raw_bytes) is not bytes or not 1 <= len(raw_bytes) <= _MAX_PROVIDER_POLICY_BYTES:
        raise OnboardingProviderPolicyError("onboarding provider policy payload is invalid.")
    try:
        # Required keyword-only parameters close each JSON object to its declared fields.
        document = json.loads(
            raw_bytes.decode("utf-8"), object_pairs_hook=json_object_without_duplicate_keys
        )
        if type(document) is not dict:
            raise ValueError
        return _policy(**document)
    except OnboardingProviderPolicyError:
        raise
    except (ValueError, TypeError, KeyError, RecursionError) as exc:
        raise OnboardingProviderPolicyError("invalid onboarding provider policy.") from exc


@functools.lru_cache(maxsize=1)
def onboarding_provider_policy() -> OnboardingProviderPolicy:
    return parse_onboarding_provider_policy(_read_onboarding_provider_policy_bytes())


def starter_onboarding_providers() -> tuple[OnboardingProviderDefinition, ...]:
    return onboarding_provider_policy().starter_providers


def catalog_onboarding_providers() -> tuple[OnboardingProviderDefinition, ...]:
    return onboarding_provider_policy().catalog_providers


def onboarding_providers() -> tuple[OnboardingProviderDefinition, ...]:
    return onboarding_provider_policy().providers


def verify_approved_onboarding_manifest(
    manifest: PluginManifest,
    *,
    runtime_artifact_revision: str | None,
    approved: ApprovedOnboardingProviderRelease,
    manifest_digest: str | None = None,
) -> None:
    """Verify manifest release, contract, capabilities, connection secrets, and artifact digest."""
    expected = approved.definition
    actual_digest = (
        manifest_contract_digest(manifest) if manifest_digest is None else manifest_digest
    )
    if (
        manifest.id != expected.plugin_id
        or manifest.version != approved.version
        or actual_digest != approved.manifest_contract_digest
        or runtime_artifact_revision != approved.runtime_artifact_revision
        or not expected.supports(manifest)
    ):
        raise OnboardingProviderPolicyError(
            f"plugin release {manifest.id} is not approved for onboarding."
        )


def __getattr__(name: str) -> Any:
    if name == "STARTER_ONBOARDING_PROVIDERS":
        return starter_onboarding_providers()
    if name == "CATALOG_ONBOARDING_PROVIDERS":
        return catalog_onboarding_providers()
    if name == "ONBOARDING_PROVIDERS":
        return onboarding_providers()
    raise AttributeError(f"module {__name__!r} has no attribute {name!r}")


def onboarding_provider_definition(provider_key: str) -> OnboardingProviderDefinition:
    if type(provider_key) is not str or not provider_key or provider_key != provider_key.strip():
        raise ValueError("onboarding provider key must be non-empty and unpadded.")
    approved = onboarding_provider_policy().by_key.get(provider_key)
    if approved is None:
        raise ValueError("onboarding provider key is not supported.")
    return approved.definition
