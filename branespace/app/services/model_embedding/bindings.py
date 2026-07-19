from __future__ import annotations

import re
from collections.abc import Callable, Iterable, Mapping
from dataclasses import dataclass, field, fields
from inspect import getattr_static
from pathlib import Path
from typing import Any

from branespace.app.runtime.plugin_runtime_artifacts import (
    verify_plugin_runtime_artifact_stage,
)
from branespace.app.runtime.plugin_sources import discover_source_plugins
from branespace.app.services.model_provider_options import (
    MODEL_PROVIDER_OPTION_AVAILABLE,
    MODEL_PROVIDER_OPTIONS_SCHEMA_ID,
    ModelProviderOption,
    resolve_model_provider_option,
)
from branespace.app.services.model_provider_options.queries import (
    _resolve_model_provider_option_with_captured_resolver,
)
from branespace.app.services.plugin_runtime import (
    ActivatedPluginManifestDigest,
    ModelEmbeddingProviderAuthorityDescriptor,
    ModelProviderOptionsResolverReference,
    PluginRuntimeLoadingResult,
    PluginRuntimeLoadResult,
    PluginRuntimeLoadState,
    ProviderContractSidecarResult,
)
from branespace.app.services.plugin_runtime.queries import (
    _ExactProviderRuntimeRouteSeal,
    _require_exact_provider_runtime_route_identity,
    _revalidate_exact_provider_runtime_route,
    _seal_exact_provider_runtime_route,
)
from branespace.bootstrap.home.paths import resolve_home
from branespace.kernel.domain.capability_contracts import (
    CapabilityContractPackage,
    CapabilityContractReferenceDirection,
    CapabilityContractSchema,
    CapabilityContractSchemaRole,
    CapabilityContractSemanticProfile,
    capability_contract_digest,
    capability_contract_schema_digest,
    capability_semantic_profile_digest,
)
from branespace.kernel.domain.json_values import freeze_json_like
from branespace.kernel.domain.model_embedding import (
    MODEL_EMBED_BINDING_SCHEMA_ID,
    MODEL_EMBED_BINDING_SCHEMA_VERSION,
    MODEL_EMBED_CAPABILITY_NAME,
    MODEL_EMBED_CONTRACT_DIGEST,
    MODEL_EMBED_CONTRACT_ID,
    MODEL_EMBED_CONTRACT_STEWARD_PLUGIN_ID,
    MODEL_EMBED_REQUIRED_RISK_CLASS,
    MODEL_EMBED_VECTOR_SPACE_SCHEMA_ID,
    ModelEmbeddingVectorSpace,
)
from branespace.kernel.domain.permissions import RiskClass
from branespace.kernel.domain.scoped_permissions import scoped_authority_scope_digest
from branespace.kernel.services.capabilities.registry import (
    ActiveCapabilityProviderDescriptor,
)
from branespace.kernel.services.plugins.activation import manifest_contract_digest
from branespace.kernel.services.plugins.capability_contract_catalog import (
    DeclaredCapabilityContractCatalog,
    DeclaredCapabilityContractPackage,
    DeclaredCapabilityContractReference,
)
from branespace.kernel.services.plugins.source_catalog import SourcePluginRecord

MODEL_EMBED_BINDING_UNAVAILABLE_REASON = "model embedding binding unavailable."

_SHA256_DIGEST_PATTERN = re.compile(r"^sha256:[0-9a-f]{64}$")


class ModelEmbeddingBindingError(RuntimeError):
    """Raised when exact model-embedding binding evidence is unavailable."""


@dataclass(frozen=True, repr=False)
class ModelEmbeddingOperationBindingContext:
    """Callable-free, content-free evidence sealed for one embedding operation."""

    caller_plugin_id: str
    caller_activated_manifest_digest: str
    provider_id: str
    provider_plugin_id: str
    provider_activated_manifest_digest: str
    provider_runtime_artifact_revision: str
    provider_class: str
    data_egress_class: str
    connection_type_id: str | None
    risk_class: str
    contract_steward_plugin_id: str
    contract_id: str
    contract_digest: str
    model_id: str
    vector_space: ModelEmbeddingVectorSpace
    _payload: Mapping[str, Any] = field(init=False, repr=False, compare=False)
    _digest: str = field(init=False, repr=False, compare=False)

    def __post_init__(self) -> None:
        for field_name in (
            "caller_plugin_id",
            "provider_id",
            "provider_plugin_id",
            "provider_class",
            "data_egress_class",
            "contract_steward_plugin_id",
            "contract_id",
            "model_id",
        ):
            _require_text(field_name, getattr(self, field_name))
        for field_name in (
            "caller_activated_manifest_digest",
            "provider_activated_manifest_digest",
            "provider_runtime_artifact_revision",
            "contract_digest",
        ):
            _require_digest(field_name, getattr(self, field_name))
        if self.connection_type_id is not None:
            _require_text("connection_type_id", self.connection_type_id)
        if self.risk_class != MODEL_EMBED_REQUIRED_RISK_CLASS.value:
            raise ModelEmbeddingBindingError(MODEL_EMBED_BINDING_UNAVAILABLE_REASON)
        try:
            ModelEmbeddingProviderAuthorityDescriptor(
                provider_id=self.provider_id,
                provider_plugin_id=self.provider_plugin_id,
                provider_class=self.provider_class,
                data_egress_class=self.data_egress_class,
                connection_type_id=self.connection_type_id,
            )
        except TypeError, ValueError:
            raise ModelEmbeddingBindingError(MODEL_EMBED_BINDING_UNAVAILABLE_REASON) from None
        if self.contract_steward_plugin_id != MODEL_EMBED_CONTRACT_STEWARD_PLUGIN_ID:
            raise ModelEmbeddingBindingError(MODEL_EMBED_BINDING_UNAVAILABLE_REASON)
        if self.contract_id != MODEL_EMBED_CONTRACT_ID:
            raise ModelEmbeddingBindingError(MODEL_EMBED_BINDING_UNAVAILABLE_REASON)
        if self.contract_digest != MODEL_EMBED_CONTRACT_DIGEST:
            raise ModelEmbeddingBindingError(MODEL_EMBED_BINDING_UNAVAILABLE_REASON)
        if type(self.vector_space) is not ModelEmbeddingVectorSpace:
            raise ModelEmbeddingBindingError(MODEL_EMBED_BINDING_UNAVAILABLE_REASON)
        vector_space = ModelEmbeddingVectorSpace.from_payload(self.vector_space.payload)
        vector_payload = vector_space.payload
        expected_vector_identity = (
            self.provider_id,
            self.provider_plugin_id,
            self.provider_runtime_artifact_revision,
            self.model_id,
        )
        actual_vector_identity = (
            vector_payload["provider_id"],
            vector_payload["provider_plugin_id"],
            vector_payload["provider_artifact_digest"],
            vector_payload["model_id"],
        )
        if actual_vector_identity != expected_vector_identity:
            raise ModelEmbeddingBindingError(MODEL_EMBED_BINDING_UNAVAILABLE_REASON)
        object.__setattr__(self, "vector_space", vector_space)

        payload = freeze_json_like(
            {
                "schema_id": MODEL_EMBED_BINDING_SCHEMA_ID,
                "schema_version": MODEL_EMBED_BINDING_SCHEMA_VERSION,
                "caller": {
                    "plugin_id": self.caller_plugin_id,
                    "activated_manifest_digest": self.caller_activated_manifest_digest,
                },
                "provider": {
                    "provider_id": self.provider_id,
                    "provider_plugin_id": self.provider_plugin_id,
                    "capability_name": MODEL_EMBED_CAPABILITY_NAME,
                    "risk_class": self.risk_class,
                    "activated_manifest_digest": self.provider_activated_manifest_digest,
                    "runtime_artifact_revision": self.provider_runtime_artifact_revision,
                    "provider_class": self.provider_class,
                    "data_egress_class": self.data_egress_class,
                    "connection_type_id": self.connection_type_id,
                },
                "contract": {
                    "steward_plugin_id": self.contract_steward_plugin_id,
                    "contract_id": self.contract_id,
                    "contract_digest": self.contract_digest,
                },
                "model": {"model_id": self.model_id},
                "vector_space": {
                    "schema_id": MODEL_EMBED_VECTOR_SPACE_SCHEMA_ID,
                    "digest": vector_space.digest,
                },
            }
        )
        object.__setattr__(self, "_payload", payload)
        object.__setattr__(self, "_digest", scoped_authority_scope_digest(payload))

    @property
    def schema_id(self) -> str:
        return MODEL_EMBED_BINDING_SCHEMA_ID

    @property
    def schema_version(self) -> int:
        return MODEL_EMBED_BINDING_SCHEMA_VERSION

    @property
    def capability_name(self) -> str:
        return MODEL_EMBED_CAPABILITY_NAME

    @property
    def vector_space_digest(self) -> str:
        return self.vector_space.digest

    @property
    def payload(self) -> Mapping[str, Any]:
        return self._payload

    @property
    def digest(self) -> str:
        return self._digest


@dataclass(frozen=True, repr=False)
class ModelEmbeddingBindingResolution:
    """Exact callable-free runtime evidence plus the sealed binding."""

    provider_descriptor: ActiveCapabilityProviderDescriptor
    authority: ModelEmbeddingProviderAuthorityDescriptor
    binding: ModelEmbeddingOperationBindingContext
    vector_space: ModelEmbeddingVectorSpace


@dataclass(frozen=True, repr=False)
class _ModelEmbeddingBindingEvidence:
    provider_descriptor: ActiveCapabilityProviderDescriptor
    authority: ModelEmbeddingProviderAuthorityDescriptor
    caller_activation: ActivatedPluginManifestDigest
    provider_activation: ActivatedPluginManifestDigest
    package: DeclaredCapabilityContractPackage
    caller_reference: DeclaredCapabilityContractReference
    provider_reference: DeclaredCapabilityContractReference
    sidecar: ProviderContractSidecarResult
    vector_space: ModelEmbeddingVectorSpace


@dataclass(frozen=True, repr=False)
class _ModelEmbeddingStaticEvidence:
    provider_descriptor: ActiveCapabilityProviderDescriptor
    authority: ModelEmbeddingProviderAuthorityDescriptor
    authority_snapshot: ModelEmbeddingProviderAuthorityDescriptor = field(repr=False)
    caller_activation: ActivatedPluginManifestDigest
    caller_activation_reference: ActivatedPluginManifestDigest = field(repr=False)
    provider_activation: ActivatedPluginManifestDigest
    package: DeclaredCapabilityContractPackage
    caller_reference: DeclaredCapabilityContractReference
    provider_reference: DeclaredCapabilityContractReference
    sidecar: ProviderContractSidecarResult
    source_records: tuple[SourcePluginRecord, ...] = field(repr=False)
    source_identities: tuple[tuple[str, str, str, str], ...] = field(repr=False)


@dataclass(frozen=True, slots=True, repr=False, eq=False)
class _ProfileScopedModelEmbeddingRouteCurrentness:
    app_home: Path
    caller_plugin_id: str
    provider_id: str
    model_id: str
    _source_roots: tuple[Path, ...] = field(repr=False)
    _runtime_route: _ExactProviderRuntimeRouteSeal = field(repr=False)
    _static: _ModelEmbeddingStaticEvidence = field(repr=False)
    options_resolver: ModelProviderOptionsResolverReference = field(repr=False)
    options_resolver_callable: Any = field(repr=False, compare=False)
    options_resolver_snapshot: ModelProviderOptionsResolverReference = field(repr=False)
    artifact_identities: tuple[tuple[str, str, tuple[str, ...]], ...] = field(repr=False)

    def __repr__(self) -> str:
        return "<profile-scoped model embedding route currentness>"


@dataclass(frozen=True, slots=True, repr=False, eq=False)
class _ProfileScopedModelEmbeddingBindingCurrentness:
    binding: ModelEmbeddingOperationBindingContext = field(repr=False)
    _route: _ProfileScopedModelEmbeddingRouteCurrentness = field(repr=False)

    def __repr__(self) -> str:
        return "<profile-scoped model embedding binding currentness>"


def resolve_model_embedding_binding(
    *,
    home: Path | None,
    plugin_source_roots: Iterable[Path],
    runtime_snapshot: PluginRuntimeLoadingResult,
    caller_plugin_id: str,
    provider_id: str,
    model_id: str,
) -> ModelEmbeddingBindingResolution:
    """Resolve exact runtime evidence without invoking the embedding handler."""
    try:
        evidence = _resolve_model_embedding_binding_evidence(
            home=home,
            plugin_source_roots=tuple(plugin_source_roots),
            runtime_snapshot=runtime_snapshot,
            caller_plugin_id=_require_text("caller_plugin_id", caller_plugin_id),
            provider_id=_require_text("provider_id", provider_id),
            model_id=_require_text("model_id", model_id),
        )
        binding = _binding_from_evidence(
            caller_plugin_id=caller_plugin_id,
            model_id=model_id,
            evidence=evidence,
        )
        return ModelEmbeddingBindingResolution(
            provider_descriptor=evidence.provider_descriptor,
            authority=evidence.authority,
            binding=binding,
            vector_space=binding.vector_space,
        )
    except ModelEmbeddingBindingError:
        raise
    except AttributeError, OSError, RuntimeError, TypeError, ValueError:
        raise ModelEmbeddingBindingError(MODEL_EMBED_BINDING_UNAVAILABLE_REASON) from None


def resolve_model_embedding_operation_binding(
    *,
    home: Path | None,
    plugin_source_roots: Iterable[Path],
    runtime_snapshot: PluginRuntimeLoadingResult,
    caller_plugin_id: str,
    provider_id: str,
    model_id: str,
) -> ModelEmbeddingOperationBindingContext:
    return resolve_model_embedding_binding(
        home=home,
        plugin_source_roots=plugin_source_roots,
        runtime_snapshot=runtime_snapshot,
        caller_plugin_id=caller_plugin_id,
        provider_id=provider_id,
        model_id=model_id,
    ).binding


def _resolve_profile_scoped_model_embedding_operation_binding(
    *,
    home: Path | None,
    plugin_source_roots: Iterable[Path],
    runtime_snapshot: PluginRuntimeLoadingResult,
    caller_plugin_id: str,
    provider_id: str,
    model_id: str,
    host_revalidate: Callable[[], None],
) -> tuple[
    ModelEmbeddingOperationBindingContext,
    _ProfileScopedModelEmbeddingBindingCurrentness,
]:
    """Resolve one binding while sealing its pre-callback runtime route."""

    try:
        if not callable(host_revalidate):
            raise ModelEmbeddingBindingError(MODEL_EMBED_BINDING_UNAVAILABLE_REASON)
        roots = _profile_scoped_source_roots(plugin_source_roots)
        route = _capture_profile_scoped_model_embedding_route_currentness(
            home=home,
            plugin_source_roots=roots,
            runtime_snapshot=runtime_snapshot,
            caller_plugin_id=_require_text("caller_plugin_id", caller_plugin_id),
            provider_id=_require_text("provider_id", provider_id),
            model_id=_require_text("model_id", model_id),
        )
        vector_space = _resolve_profile_scoped_model_embedding_vector_space(
            runtime_snapshot=runtime_snapshot,
            route=route,
            host_revalidate=host_revalidate,
        )
        binding = _binding_from_evidence(
            caller_plugin_id=caller_plugin_id,
            model_id=model_id,
            evidence=_ModelEmbeddingBindingEvidence(
                provider_descriptor=route._static.provider_descriptor,
                authority=route._static.authority_snapshot,
                caller_activation=route._static.caller_activation,
                provider_activation=route._static.provider_activation,
                package=route._static.package,
                caller_reference=route._static.caller_reference,
                provider_reference=route._static.provider_reference,
                sidecar=route._static.sidecar,
                vector_space=vector_space,
            ),
        )
        seal = _seal_profile_scoped_model_embedding_operation_binding(
            plugin_source_roots=roots,
            runtime_snapshot=runtime_snapshot,
            binding=binding,
            route=route,
        )
        return binding, seal
    except ModelEmbeddingBindingError:
        raise
    except AttributeError, OSError, RuntimeError, TypeError, ValueError:
        raise ModelEmbeddingBindingError(MODEL_EMBED_BINDING_UNAVAILABLE_REASON) from None


def _capture_profile_scoped_model_embedding_route_currentness(
    *,
    home: Path | None,
    plugin_source_roots: Iterable[Path],
    runtime_snapshot: PluginRuntimeLoadingResult,
    caller_plugin_id: str,
    provider_id: str,
    model_id: str,
) -> _ProfileScopedModelEmbeddingRouteCurrentness:
    """Capture the exact static route before any provider callback can run."""

    try:
        roots = _profile_scoped_source_roots(plugin_source_roots)
        return _resolve_profile_scoped_model_embedding_route_currentness(
            app_home=resolve_home(home),
            plugin_source_roots=roots,
            runtime_snapshot=runtime_snapshot,
            caller_plugin_id=_require_text("caller_plugin_id", caller_plugin_id),
            provider_id=_require_text("provider_id", provider_id),
            model_id=_require_text("model_id", model_id),
        )
    except ModelEmbeddingBindingError:
        raise
    except AttributeError, OSError, RuntimeError, TypeError, ValueError:
        raise ModelEmbeddingBindingError(MODEL_EMBED_BINDING_UNAVAILABLE_REASON) from None


def _seal_profile_scoped_model_embedding_operation_binding(
    *,
    plugin_source_roots: Iterable[Path],
    runtime_snapshot: PluginRuntimeLoadingResult,
    binding: ModelEmbeddingOperationBindingContext,
    route: _ProfileScopedModelEmbeddingRouteCurrentness,
) -> _ProfileScopedModelEmbeddingBindingCurrentness:
    """Join one returned binding to its pre-callback route without callbacks."""

    try:
        _revalidate_profile_scoped_model_embedding_route_currentness(
            plugin_source_roots=tuple(plugin_source_roots),
            runtime_snapshot=runtime_snapshot,
            route=route,
        )
        _require_profile_scoped_model_embedding_binding_matches_route(
            binding=binding,
            route=route,
        )
        return _ProfileScopedModelEmbeddingBindingCurrentness(
            binding=binding,
            _route=route,
        )
    except ModelEmbeddingBindingError:
        raise
    except AttributeError, OSError, RuntimeError, TypeError, ValueError:
        raise ModelEmbeddingBindingError(MODEL_EMBED_BINDING_UNAVAILABLE_REASON) from None


def _revalidate_profile_scoped_model_embedding_operation_binding(
    *,
    plugin_source_roots: Iterable[Path],
    runtime_snapshot: PluginRuntimeLoadingResult,
    seal: _ProfileScopedModelEmbeddingBindingCurrentness,
) -> None:
    """Revalidate a sealed embedding route without invoking plugin callbacks."""

    try:
        if type(seal) is not _ProfileScopedModelEmbeddingBindingCurrentness:
            raise ValueError
        route = seal._route
        if (
            type(route) is not _ProfileScopedModelEmbeddingRouteCurrentness
            or type(seal.binding) is not ModelEmbeddingOperationBindingContext
        ):
            raise ValueError
        _revalidate_profile_scoped_model_embedding_route_currentness(
            plugin_source_roots=tuple(plugin_source_roots),
            runtime_snapshot=runtime_snapshot,
            route=route,
        )
        _require_profile_scoped_model_embedding_binding_matches_route(
            binding=seal.binding,
            route=route,
        )
    except ModelEmbeddingBindingError:
        raise
    except AttributeError, OSError, RuntimeError, TypeError, ValueError:
        raise ModelEmbeddingBindingError(MODEL_EMBED_BINDING_UNAVAILABLE_REASON) from None


def _resolve_model_embedding_static_evidence(
    *,
    plugin_source_roots: tuple[Path, ...],
    runtime_snapshot: PluginRuntimeLoadingResult,
    caller_plugin_id: str,
    provider_id: str,
    profile_scoped: bool,
) -> _ModelEmbeddingStaticEvidence:
    if type(runtime_snapshot) is not PluginRuntimeLoadingResult or type(profile_scoped) is not bool:
        raise ModelEmbeddingBindingError(MODEL_EMBED_BINDING_UNAVAILABLE_REASON)
    if profile_scoped:
        _require_profile_scoped_runtime_health(
            runtime_snapshot,
            selected_plugin_id=caller_plugin_id,
        )
    registry = runtime_snapshot.active_capabilities
    if (
        not registry.sealed
        or not registry.has_plugin(caller_plugin_id)
        or not registry.plugin_requires(caller_plugin_id, MODEL_EMBED_CAPABILITY_NAME)
    ):
        raise ModelEmbeddingBindingError(MODEL_EMBED_BINDING_UNAVAILABLE_REASON)

    provider_descriptor_reference = _select_model_embedding_static_entry(
        registry.descriptors_for(MODEL_EMBED_CAPABILITY_NAME),
        identity=lambda candidate: (getattr(candidate, "provider_id", None),),
        identity_fields=("provider_id",),
        selected_identity=(provider_id,),
        expected_type=ActiveCapabilityProviderDescriptor,
        profile_scoped=profile_scoped,
    )
    if (
        type(provider_descriptor_reference) is not ActiveCapabilityProviderDescriptor
        or provider_descriptor_reference.capability_name != MODEL_EMBED_CAPABILITY_NAME
        or provider_descriptor_reference.risk_class is not MODEL_EMBED_REQUIRED_RISK_CLASS
    ):
        raise ModelEmbeddingBindingError(MODEL_EMBED_BINDING_UNAVAILABLE_REASON)
    provider_descriptor = ActiveCapabilityProviderDescriptor(
        provider_id=provider_id,
        provider_plugin_id=provider_descriptor_reference.provider_plugin_id,
        capability_name=MODEL_EMBED_CAPABILITY_NAME,
        risk_class=MODEL_EMBED_REQUIRED_RISK_CLASS,
    )
    if provider_descriptor_reference != provider_descriptor:
        raise ModelEmbeddingBindingError(MODEL_EMBED_BINDING_UNAVAILABLE_REASON)
    provider_plugin_id = provider_descriptor.provider_plugin_id
    if profile_scoped:
        _require_profile_scoped_runtime_health(
            runtime_snapshot,
            selected_plugin_id=provider_plugin_id,
        )

    authority = _select_model_embedding_static_entry(
        runtime_snapshot.model_embedding_authorities,
        identity=lambda candidate: (
            getattr(candidate, "provider_id", None),
            getattr(candidate, "provider_plugin_id", None),
        ),
        identity_fields=("provider_id", "provider_plugin_id"),
        selected_identity=(provider_id, provider_plugin_id),
        expected_type=ModelEmbeddingProviderAuthorityDescriptor,
        profile_scoped=profile_scoped,
    )
    if type(authority) is not ModelEmbeddingProviderAuthorityDescriptor:
        raise ModelEmbeddingBindingError(MODEL_EMBED_BINDING_UNAVAILABLE_REASON)
    authority_snapshot = ModelEmbeddingProviderAuthorityDescriptor(
        provider_id=provider_id,
        provider_plugin_id=provider_plugin_id,
        provider_class=authority.provider_class,
        data_egress_class=authority.data_egress_class,
        connection_type_id=authority.connection_type_id,
    )
    if authority != authority_snapshot or any(
        callable(getattr(authority, descriptor_field.name))
        for descriptor_field in fields(authority)
    ):
        raise ModelEmbeddingBindingError(MODEL_EMBED_BINDING_UNAVAILABLE_REASON)

    caller_activation_reference = _select_model_embedding_static_entry(
        runtime_snapshot.activated_manifest_digests,
        identity=lambda candidate: (getattr(candidate, "plugin_id", None),),
        identity_fields=("plugin_id",),
        selected_identity=(caller_plugin_id,),
        expected_type=ActivatedPluginManifestDigest,
        profile_scoped=profile_scoped,
    )
    provider_activation_reference = _select_model_embedding_static_entry(
        runtime_snapshot.activated_manifest_digests,
        identity=lambda candidate: (getattr(candidate, "plugin_id", None),),
        identity_fields=("plugin_id",),
        selected_identity=(provider_plugin_id,),
        expected_type=ActivatedPluginManifestDigest,
        profile_scoped=profile_scoped,
    )
    caller_activation = _snapshot_profile_scoped_activation(caller_activation_reference)
    provider_activation = _snapshot_profile_scoped_activation(provider_activation_reference)
    if (
        caller_activation_reference != caller_activation
        or provider_activation_reference != provider_activation
        or provider_activation.runtime_artifact_revision is None
    ):
        raise ModelEmbeddingBindingError(MODEL_EMBED_BINDING_UNAVAILABLE_REASON)

    sidecar_reference = _select_model_embedding_static_entry(
        runtime_snapshot.provider_contract_sidecars,
        identity=lambda candidate: (
            getattr(candidate, "provider_id", None),
            getattr(candidate, "provider_plugin_id", None),
            getattr(candidate, "capability_name", None),
            getattr(candidate, "steward_plugin_id", None),
            getattr(candidate, "contract_id", None),
            getattr(candidate, "contract_digest", None),
        ),
        identity_fields=(
            "provider_id",
            "provider_plugin_id",
            "capability_name",
            "steward_plugin_id",
            "contract_id",
            "contract_digest",
        ),
        selected_identity=(
            provider_id,
            provider_plugin_id,
            MODEL_EMBED_CAPABILITY_NAME,
            MODEL_EMBED_CONTRACT_STEWARD_PLUGIN_ID,
            MODEL_EMBED_CONTRACT_ID,
            MODEL_EMBED_CONTRACT_DIGEST,
        ),
        expected_type=ProviderContractSidecarResult,
        profile_scoped=profile_scoped,
    )
    if type(sidecar_reference) is not ProviderContractSidecarResult:
        raise ModelEmbeddingBindingError(MODEL_EMBED_BINDING_UNAVAILABLE_REASON)
    sidecar = _snapshot_profile_scoped_sidecar(sidecar_reference)
    if (
        sidecar_reference != sidecar
        or sidecar.activated_manifest_digest != provider_activation.manifest_digest
        or sidecar.runtime_artifact_revision != provider_activation.runtime_artifact_revision
    ):
        raise ModelEmbeddingBindingError(MODEL_EMBED_BINDING_UNAVAILABLE_REASON)

    plugin_ids = tuple(
        dict.fromkeys(
            (
                MODEL_EMBED_CONTRACT_STEWARD_PLUGIN_ID,
                caller_plugin_id,
                provider_plugin_id,
            )
        )
    )
    source_records_by_id = (
        _exact_profile_scoped_source_records(
            plugin_source_roots=plugin_source_roots,
            plugin_ids=plugin_ids,
        )
        if profile_scoped
        else _exact_source_records(
            plugin_source_roots=plugin_source_roots,
            plugin_ids=plugin_ids,
        )
    )
    caller_record = source_records_by_id[caller_plugin_id]
    provider_record = source_records_by_id[provider_plugin_id]
    if (
        manifest_contract_digest(caller_record.manifest) != caller_activation.manifest_digest
        or manifest_contract_digest(provider_record.manifest) != provider_activation.manifest_digest
    ):
        raise ModelEmbeddingBindingError(MODEL_EMBED_BINDING_UNAVAILABLE_REASON)

    source_records = tuple(source_records_by_id.values())
    catalog = DeclaredCapabilityContractCatalog.from_source_records(source_records)
    if not catalog.structurally_valid():
        raise ModelEmbeddingBindingError(MODEL_EMBED_BINDING_UNAVAILABLE_REASON)
    package = _exact_one(
        candidate
        for candidate in catalog.packages()
        if candidate.declared_steward_plugin_id == MODEL_EMBED_CONTRACT_STEWARD_PLUGIN_ID
        and candidate.contract_id == MODEL_EMBED_CONTRACT_ID
        and candidate.capability_name == MODEL_EMBED_CAPABILITY_NAME
        and candidate.contract_digest == MODEL_EMBED_CONTRACT_DIGEST
    )
    if not _contract_package_integrity_matches(package):
        raise ModelEmbeddingBindingError(MODEL_EMBED_BINDING_UNAVAILABLE_REASON)
    caller_reference = _exact_contract_reference(
        catalog=catalog,
        declaring_plugin_id=caller_plugin_id,
        direction=CapabilityContractReferenceDirection.REQUIRES,
    )
    provider_reference = _exact_contract_reference(
        catalog=catalog,
        declaring_plugin_id=provider_plugin_id,
        direction=CapabilityContractReferenceDirection.PROVIDES,
    )
    if (
        sidecar.steward_plugin_id != package.declared_steward_plugin_id
        or sidecar.contract_id != package.contract_id
        or sidecar.contract_digest != package.contract_digest
    ):
        raise ModelEmbeddingBindingError(MODEL_EMBED_BINDING_UNAVAILABLE_REASON)
    source_identities = tuple(
        (
            plugin_id,
            source_records_by_id[plugin_id].source_root,
            source_records_by_id[plugin_id].manifest_path,
            manifest_contract_digest(source_records_by_id[plugin_id].manifest),
        )
        for plugin_id in plugin_ids
    )
    return _ModelEmbeddingStaticEvidence(
        provider_descriptor=provider_descriptor,
        authority=authority,
        authority_snapshot=authority_snapshot,
        caller_activation=caller_activation,
        caller_activation_reference=caller_activation_reference,
        provider_activation=provider_activation,
        package=package,
        caller_reference=caller_reference,
        provider_reference=provider_reference,
        sidecar=sidecar,
        source_records=source_records,
        source_identities=source_identities,
    )


def _select_model_embedding_static_entry(
    values: Iterable[Any],
    *,
    identity: Callable[[Any], tuple[Any, ...]],
    identity_fields: tuple[str, ...],
    selected_identity: tuple[Any, ...],
    expected_type: type[Any],
    profile_scoped: bool,
) -> Any:
    if profile_scoped:
        return _exact_selected_route_entry(
            values,
            identity=identity,
            identity_fields=identity_fields,
            selected_identity=selected_identity,
            expected_type=expected_type,
        )
    return _exact_one(candidate for candidate in values if identity(candidate) == selected_identity)


def _require_profile_scoped_runtime_health(
    runtime_snapshot: PluginRuntimeLoadingResult,
    *,
    selected_plugin_id: str,
) -> None:
    if (
        runtime_snapshot.source_error_count > 0
        or runtime_snapshot.source_conflict_count > 0
        or runtime_snapshot.lifecycle_error is not None
        or runtime_snapshot.activation_error is not None
    ):
        raise ModelEmbeddingBindingError(MODEL_EMBED_BINDING_UNAVAILABLE_REASON)
    failed_states = {
        PluginRuntimeLoadState.FAILED_IMPORT,
        PluginRuntimeLoadState.FAILED_ENTRYPOINT,
        PluginRuntimeLoadState.FAILED_PROVIDER_VALIDATION,
    }
    for result in runtime_snapshot.plugin_results:
        if type(result) is PluginRuntimeLoadResult:
            if result.plugin_id == selected_plugin_id and result.state in failed_states:
                raise ModelEmbeddingBindingError(MODEL_EMBED_BINDING_UNAVAILABLE_REASON)
            continue
        if _static_route_identity(result, ("plugin_id",)) == (selected_plugin_id,):
            raise ModelEmbeddingBindingError(MODEL_EMBED_BINDING_UNAVAILABLE_REASON)


def _resolve_model_embedding_vector_space(
    *,
    home: Path | None,
    plugin_source_roots: tuple[Path, ...],
    runtime_snapshot: PluginRuntimeLoadingResult,
    model_id: str,
    static: _ModelEmbeddingStaticEvidence,
) -> ModelEmbeddingVectorSpace:
    provider_id = static.provider_descriptor.provider_id
    option = resolve_model_provider_option(
        home=home,
        plugin_source_roots=plugin_source_roots,
        runtime_snapshot=runtime_snapshot,
        provider_id=provider_id,
        model_id=model_id,
    )
    return _model_embedding_vector_space_from_option(
        option=option,
        model_id=model_id,
        static=static,
    )


def _resolve_profile_scoped_model_embedding_vector_space(
    *,
    runtime_snapshot: PluginRuntimeLoadingResult,
    route: _ProfileScopedModelEmbeddingRouteCurrentness,
    host_revalidate: Callable[[], None],
) -> ModelEmbeddingVectorSpace:
    def revalidate_callback_boundary() -> None:
        _revalidate_profile_scoped_model_embedding_route_currentness(
            plugin_source_roots=route._source_roots,
            runtime_snapshot=runtime_snapshot,
            route=route,
        )
        if host_revalidate() is not None:
            raise ModelEmbeddingBindingError(MODEL_EMBED_BINDING_UNAVAILABLE_REASON)

    option = _resolve_model_provider_option_with_captured_resolver(
        app_home=route.app_home,
        plugin_source_roots=route._source_roots,
        provider=route._static.provider_descriptor,
        resolver_reference=route.options_resolver,
        resolver_callable=route.options_resolver_callable,
        authority=route._static.authority_snapshot,
        activation=route._static.provider_activation,
        sidecar=route._static.sidecar,
        model_id=route.model_id,
        revalidate=revalidate_callback_boundary,
    )
    return _model_embedding_vector_space_from_option(
        option=option,
        model_id=route.model_id,
        static=route._static,
    )


def _model_embedding_vector_space_from_option(
    *,
    option: ModelProviderOption,
    model_id: str,
    static: _ModelEmbeddingStaticEvidence,
) -> ModelEmbeddingVectorSpace:
    provider_id = static.provider_descriptor.provider_id
    provider_plugin_id = static.provider_descriptor.provider_plugin_id
    if type(option) is not ModelProviderOption or option.vector_space is None:
        raise ModelEmbeddingBindingError(MODEL_EMBED_BINDING_UNAVAILABLE_REASON)
    vector_space = ModelEmbeddingVectorSpace.from_payload(option.vector_space.payload)
    if (
        option.provider_id != provider_id
        or option.provider_plugin_id != provider_plugin_id
        or option.capability_name != MODEL_EMBED_CAPABILITY_NAME
        or option.schema_id != MODEL_PROVIDER_OPTIONS_SCHEMA_ID
        or option.availability != MODEL_PROVIDER_OPTION_AVAILABLE
        or option.provider_class != static.authority_snapshot.provider_class
        or option.data_egress_class != static.authority_snapshot.data_egress_class
        or option.connection_type_id != static.authority_snapshot.connection_type_id
        or option.provider_artifact_digest != static.provider_activation.runtime_artifact_revision
        or option.model_id != model_id
    ):
        raise ModelEmbeddingBindingError(MODEL_EMBED_BINDING_UNAVAILABLE_REASON)
    return vector_space


def _resolve_model_embedding_binding_evidence(
    *,
    home: Path | None,
    plugin_source_roots: tuple[Path, ...],
    runtime_snapshot: PluginRuntimeLoadingResult,
    caller_plugin_id: str,
    provider_id: str,
    model_id: str,
) -> _ModelEmbeddingBindingEvidence:
    static = _resolve_model_embedding_static_evidence(
        plugin_source_roots=plugin_source_roots,
        runtime_snapshot=runtime_snapshot,
        caller_plugin_id=caller_plugin_id,
        provider_id=provider_id,
        profile_scoped=False,
    )
    vector_space = _resolve_model_embedding_vector_space(
        home=home,
        plugin_source_roots=plugin_source_roots,
        runtime_snapshot=runtime_snapshot,
        model_id=model_id,
        static=static,
    )
    return _ModelEmbeddingBindingEvidence(
        provider_descriptor=static.provider_descriptor,
        authority=static.authority,
        caller_activation=static.caller_activation,
        provider_activation=static.provider_activation,
        package=static.package,
        caller_reference=static.caller_reference,
        provider_reference=static.provider_reference,
        sidecar=static.sidecar,
        vector_space=vector_space,
    )


def _resolve_profile_scoped_model_embedding_route_currentness(
    *,
    app_home: Path,
    plugin_source_roots: tuple[Path, ...],
    runtime_snapshot: PluginRuntimeLoadingResult,
    caller_plugin_id: str,
    provider_id: str,
    model_id: str,
) -> _ProfileScopedModelEmbeddingRouteCurrentness:
    plugin_source_roots = _profile_scoped_source_roots(plugin_source_roots)
    static = _resolve_model_embedding_static_evidence(
        plugin_source_roots=plugin_source_roots,
        runtime_snapshot=runtime_snapshot,
        caller_plugin_id=caller_plugin_id,
        provider_id=provider_id,
        profile_scoped=True,
    )
    provider_plugin_id = static.provider_descriptor.provider_plugin_id
    runtime_route = _seal_exact_provider_runtime_route(
        runtime_snapshot=runtime_snapshot,
        provider_id=provider_id,
        provider_plugin_id=provider_plugin_id,
        capability_name=MODEL_EMBED_CAPABILITY_NAME,
        risk_class=MODEL_EMBED_REQUIRED_RISK_CLASS,
        contract_steward_plugin_id=MODEL_EMBED_CONTRACT_STEWARD_PLUGIN_ID,
        contract_id=MODEL_EMBED_CONTRACT_ID,
        contract_digest=MODEL_EMBED_CONTRACT_DIGEST,
        require_context=True,
    )

    options_resolver = _exact_selected_route_entry(
        runtime_snapshot.model_provider_option_resolvers,
        identity=lambda candidate: (
            getattr(candidate, "provider_id", None),
            getattr(candidate, "provider_plugin_id", None),
            getattr(candidate, "capability_name", None),
        ),
        identity_fields=("provider_id", "provider_plugin_id", "capability_name"),
        selected_identity=(provider_id, provider_plugin_id, MODEL_EMBED_CAPABILITY_NAME),
        expected_type=ModelProviderOptionsResolverReference,
    )
    if type(options_resolver) is not ModelProviderOptionsResolverReference:
        raise ModelEmbeddingBindingError(MODEL_EMBED_BINDING_UNAVAILABLE_REASON)
    options_resolver_callable = object.__getattribute__(options_resolver, "resolver")
    exact_options_resolver = ModelProviderOptionsResolverReference(
        provider_id=provider_id,
        provider_plugin_id=provider_plugin_id,
        capability_name=MODEL_EMBED_CAPABILITY_NAME,
        resolver=options_resolver_callable,
    )
    if options_resolver != exact_options_resolver:
        raise ModelEmbeddingBindingError(MODEL_EMBED_BINDING_UNAVAILABLE_REASON)

    source_records = {record.manifest.id: record for record in static.source_records}
    activations_by_id = {
        caller_plugin_id: static.caller_activation,
        provider_plugin_id: static.provider_activation,
    }
    artifact_identities = tuple(
        _profile_scoped_runtime_artifact_identity(
            app_home=app_home,
            record=source_records[plugin_id],
            activation=activations_by_id[plugin_id],
        )
        for plugin_id in dict.fromkeys((caller_plugin_id, provider_plugin_id))
    )
    options_resolver_snapshot = ModelProviderOptionsResolverReference(
        provider_id=options_resolver.provider_id,
        provider_plugin_id=options_resolver.provider_plugin_id,
        capability_name=options_resolver.capability_name,
        resolver=options_resolver_callable,
    )
    return _ProfileScopedModelEmbeddingRouteCurrentness(
        app_home=app_home,
        caller_plugin_id=caller_plugin_id,
        provider_id=provider_id,
        model_id=model_id,
        _source_roots=plugin_source_roots,
        _runtime_route=runtime_route,
        _static=static,
        options_resolver=options_resolver,
        options_resolver_callable=options_resolver_callable,
        options_resolver_snapshot=options_resolver_snapshot,
        artifact_identities=artifact_identities,
    )


def _exact_selected_route_entry(
    values: Iterable[Any],
    *,
    identity: Callable[[Any], tuple[Any, ...]],
    identity_fields: tuple[str, ...],
    selected_identity: tuple[Any, ...],
    expected_type: type[Any],
) -> Any:
    matches: list[Any] = []
    for candidate in values:
        if type(candidate) is expected_type:
            if identity(candidate) == selected_identity:
                matches.append(candidate)
            continue
        if _static_route_identity(candidate, identity_fields) == selected_identity:
            raise ModelEmbeddingBindingError(MODEL_EMBED_BINDING_UNAVAILABLE_REASON)
    if len(matches) != 1 or type(matches[0]) is not expected_type:
        raise ModelEmbeddingBindingError(MODEL_EMBED_BINDING_UNAVAILABLE_REASON)
    return matches[0]


def _exact_profile_scoped_source_records(
    *,
    plugin_source_roots: tuple[Path, ...],
    plugin_ids: tuple[str, ...],
) -> dict[str, SourcePluginRecord]:
    discovery = discover_source_plugins(plugin_source_roots)
    if discovery.errors or discovery.conflicts:
        raise ModelEmbeddingBindingError(MODEL_EMBED_BINDING_UNAVAILABLE_REASON)
    records: dict[str, SourcePluginRecord] = {}
    for plugin_id in dict.fromkeys(plugin_ids):
        matches = tuple(
            candidate
            for candidate in discovery.records
            if getattr(getattr(candidate, "manifest", None), "id", None) == plugin_id
        )
        if len(matches) != 1 or type(matches[0]) is not SourcePluginRecord:
            raise ModelEmbeddingBindingError(MODEL_EMBED_BINDING_UNAVAILABLE_REASON)
        records[plugin_id] = matches[0]
    return records


def _profile_scoped_source_roots(source_roots: Iterable[Path]) -> tuple[Path, ...]:
    if isinstance(source_roots, str | bytes | Path):
        raise ModelEmbeddingBindingError(MODEL_EMBED_BINDING_UNAVAILABLE_REASON)
    roots = tuple(Path(root).expanduser().resolve() for root in source_roots)
    if not roots or len(roots) != len(set(roots)) or any(not root.is_dir() for root in roots):
        raise ModelEmbeddingBindingError(MODEL_EMBED_BINDING_UNAVAILABLE_REASON)
    return roots


def _profile_scoped_runtime_artifact_identity(
    *,
    app_home: Path,
    record: SourcePluginRecord,
    activation: ActivatedPluginManifestDigest,
) -> tuple[str, str, tuple[str, ...]]:
    if (
        type(record) is not SourcePluginRecord
        or type(activation) is not ActivatedPluginManifestDigest
        or record.manifest.id != activation.plugin_id
        or manifest_contract_digest(record.manifest) != activation.manifest_digest
        or activation.runtime_artifact_revision is None
        or not record.manifest.runtime_artifacts
    ):
        raise ModelEmbeddingBindingError(MODEL_EMBED_BINDING_UNAVAILABLE_REASON)
    stage = verify_plugin_runtime_artifact_stage(
        app_home=app_home,
        plugin_id=activation.plugin_id,
        runtime_artifact_revision=activation.runtime_artifact_revision,
    )
    artifact_paths = tuple(artifact.path for artifact in stage.artifacts)
    if artifact_paths != record.manifest.runtime_artifacts:
        raise ModelEmbeddingBindingError(MODEL_EMBED_BINDING_UNAVAILABLE_REASON)
    return activation.plugin_id, activation.runtime_artifact_revision, artifact_paths


def _snapshot_profile_scoped_activation(
    activation: ActivatedPluginManifestDigest,
) -> ActivatedPluginManifestDigest:
    return ActivatedPluginManifestDigest(
        plugin_id=activation.plugin_id,
        manifest_digest=activation.manifest_digest,
        runtime_artifact_revision=activation.runtime_artifact_revision,
    )


def _snapshot_profile_scoped_sidecar(
    sidecar: ProviderContractSidecarResult,
) -> ProviderContractSidecarResult:
    return ProviderContractSidecarResult(
        provider_id=sidecar.provider_id,
        provider_plugin_id=sidecar.provider_plugin_id,
        capability_name=sidecar.capability_name,
        activated_manifest_digest=sidecar.activated_manifest_digest,
        runtime_artifact_revision=sidecar.runtime_artifact_revision,
        steward_plugin_id=sidecar.steward_plugin_id,
        contract_id=sidecar.contract_id,
        contract_digest=sidecar.contract_digest,
    )


def _revalidate_profile_scoped_model_embedding_route_currentness(
    *,
    plugin_source_roots: tuple[Path, ...],
    runtime_snapshot: PluginRuntimeLoadingResult,
    route: _ProfileScopedModelEmbeddingRouteCurrentness,
) -> None:
    plugin_source_roots = _profile_scoped_source_roots(plugin_source_roots)
    if (
        type(route) is not _ProfileScopedModelEmbeddingRouteCurrentness
        or type(route._runtime_route) is not _ExactProviderRuntimeRouteSeal
        or type(route._static) is not _ModelEmbeddingStaticEvidence
        or plugin_source_roots != route._source_roots
    ):
        raise ModelEmbeddingBindingError(MODEL_EMBED_BINDING_UNAVAILABLE_REASON)
    sealed_static = route._static
    _require_exact_provider_runtime_route_identity(
        seal=route._runtime_route,
        provider_id=sealed_static.provider_descriptor.provider_id,
        provider_plugin_id=sealed_static.provider_descriptor.provider_plugin_id,
        capability_name=MODEL_EMBED_CAPABILITY_NAME,
        risk_class=sealed_static.provider_descriptor.risk_class,
        contract_steward_plugin_id=sealed_static.sidecar.steward_plugin_id,
        contract_id=sealed_static.sidecar.contract_id,
        contract_digest=sealed_static.sidecar.contract_digest,
        require_context=True,
    )
    _revalidate_exact_provider_runtime_route(
        runtime_snapshot=runtime_snapshot,
        seal=route._runtime_route,
    )
    static = _resolve_model_embedding_static_evidence(
        plugin_source_roots=plugin_source_roots,
        runtime_snapshot=runtime_snapshot,
        caller_plugin_id=route.caller_plugin_id,
        provider_id=route.provider_id,
        profile_scoped=True,
    )
    options_resolver = _exact_selected_route_entry(
        runtime_snapshot.model_provider_option_resolvers,
        identity=lambda candidate: (
            getattr(candidate, "provider_id", None),
            getattr(candidate, "provider_plugin_id", None),
            getattr(candidate, "capability_name", None),
        ),
        identity_fields=("provider_id", "provider_plugin_id", "capability_name"),
        selected_identity=(
            route.provider_id,
            static.provider_descriptor.provider_plugin_id,
            MODEL_EMBED_CAPABILITY_NAME,
        ),
        expected_type=ModelProviderOptionsResolverReference,
    )
    options_resolver_callable = object.__getattribute__(options_resolver, "resolver")
    options_resolver_snapshot = ModelProviderOptionsResolverReference(
        provider_id=options_resolver.provider_id,
        provider_plugin_id=options_resolver.provider_plugin_id,
        capability_name=options_resolver.capability_name,
        resolver=options_resolver_callable,
    )
    source_records = {record.manifest.id: record for record in static.source_records}
    provider_plugin_id = static.provider_descriptor.provider_plugin_id
    activations_by_id = {
        route.caller_plugin_id: static.caller_activation,
        provider_plugin_id: static.provider_activation,
    }
    artifact_identities = tuple(
        _profile_scoped_runtime_artifact_identity(
            app_home=route.app_home,
            record=source_records[plugin_id],
            activation=activations_by_id[plugin_id],
        )
        for plugin_id in dict.fromkeys((route.caller_plugin_id, provider_plugin_id))
    )
    if (
        static.authority is not sealed_static.authority
        or static.caller_activation_reference is not sealed_static.caller_activation_reference
        or options_resolver is not route.options_resolver
        or options_resolver_callable is not route.options_resolver_callable
        or static.provider_descriptor != sealed_static.provider_descriptor
        or static.authority_snapshot != sealed_static.authority_snapshot
        or static.caller_activation != sealed_static.caller_activation
        or static.provider_activation != sealed_static.provider_activation
        or static.package != sealed_static.package
        or static.caller_reference != sealed_static.caller_reference
        or static.provider_reference != sealed_static.provider_reference
        or static.sidecar != sealed_static.sidecar
        or static.source_identities != sealed_static.source_identities
        or options_resolver_snapshot != route.options_resolver_snapshot
        or artifact_identities != route.artifact_identities
    ):
        raise ModelEmbeddingBindingError(MODEL_EMBED_BINDING_UNAVAILABLE_REASON)


def _static_route_identity(value: Any, field_names: tuple[str, ...]) -> tuple[Any, ...] | None:
    identity: list[Any] = []
    for field_name in field_names:
        try:
            field_value = getattr_static(value, field_name)
        except Exception:
            return None
        if type(field_value) not in {
            str,
            bool,
            int,
            type(None),
            RiskClass,
            PluginRuntimeLoadState,
        }:
            return None
        identity.append(field_value)
    return tuple(identity)


def _require_profile_scoped_model_embedding_binding_matches_route(
    *,
    binding: ModelEmbeddingOperationBindingContext,
    route: _ProfileScopedModelEmbeddingRouteCurrentness,
) -> None:
    if (
        type(binding) is not ModelEmbeddingOperationBindingContext
        or type(route._static) is not _ModelEmbeddingStaticEvidence
    ):
        raise ModelEmbeddingBindingError(MODEL_EMBED_BINDING_UNAVAILABLE_REASON)
    static = route._static
    exact = ModelEmbeddingOperationBindingContext(
        caller_plugin_id=binding.caller_plugin_id,
        caller_activated_manifest_digest=binding.caller_activated_manifest_digest,
        provider_id=binding.provider_id,
        provider_plugin_id=binding.provider_plugin_id,
        provider_activated_manifest_digest=binding.provider_activated_manifest_digest,
        provider_runtime_artifact_revision=binding.provider_runtime_artifact_revision,
        provider_class=binding.provider_class,
        data_egress_class=binding.data_egress_class,
        connection_type_id=binding.connection_type_id,
        risk_class=binding.risk_class,
        contract_steward_plugin_id=binding.contract_steward_plugin_id,
        contract_id=binding.contract_id,
        contract_digest=binding.contract_digest,
        model_id=binding.model_id,
        vector_space=binding.vector_space,
    )
    if (
        exact != binding
        or exact.digest != binding.digest
        or exact.vector_space_digest != binding.vector_space_digest
        or binding.caller_plugin_id != route.caller_plugin_id
        or binding.caller_activated_manifest_digest != static.caller_activation.manifest_digest
        or binding.provider_id != static.provider_descriptor.provider_id
        or binding.provider_plugin_id != static.provider_descriptor.provider_plugin_id
        or binding.provider_activated_manifest_digest != static.provider_activation.manifest_digest
        or binding.provider_runtime_artifact_revision
        != static.provider_activation.runtime_artifact_revision
        or binding.provider_class != static.authority_snapshot.provider_class
        or binding.data_egress_class != static.authority_snapshot.data_egress_class
        or binding.connection_type_id != static.authority_snapshot.connection_type_id
        or binding.risk_class != static.provider_descriptor.risk_class.value
        or binding.contract_steward_plugin_id != static.sidecar.steward_plugin_id
        or binding.contract_id != static.sidecar.contract_id
        or binding.contract_digest != static.sidecar.contract_digest
        or binding.model_id != route.model_id
    ):
        raise ModelEmbeddingBindingError(MODEL_EMBED_BINDING_UNAVAILABLE_REASON)


def _binding_from_evidence(
    *,
    caller_plugin_id: str,
    model_id: str,
    evidence: _ModelEmbeddingBindingEvidence,
) -> ModelEmbeddingOperationBindingContext:
    provider = evidence.provider_descriptor
    authority = evidence.authority
    return ModelEmbeddingOperationBindingContext(
        caller_plugin_id=caller_plugin_id,
        caller_activated_manifest_digest=evidence.caller_activation.manifest_digest,
        provider_id=provider.provider_id,
        provider_plugin_id=provider.provider_plugin_id,
        provider_activated_manifest_digest=evidence.provider_activation.manifest_digest,
        provider_runtime_artifact_revision=_require_digest(
            "provider_runtime_artifact_revision",
            evidence.provider_activation.runtime_artifact_revision,
        ),
        provider_class=authority.provider_class,
        data_egress_class=authority.data_egress_class,
        connection_type_id=authority.connection_type_id,
        risk_class=provider.risk_class.value,
        contract_steward_plugin_id=evidence.package.declared_steward_plugin_id,
        contract_id=evidence.package.contract_id,
        contract_digest=evidence.package.contract_digest,
        model_id=model_id,
        vector_space=evidence.vector_space,
    )


def _exact_activation(
    runtime_snapshot: PluginRuntimeLoadingResult,
    *,
    plugin_id: str,
) -> ActivatedPluginManifestDigest:
    activation = _exact_one(
        candidate
        for candidate in runtime_snapshot.activated_manifest_digests
        if candidate.plugin_id == plugin_id
    )
    if type(activation) is not ActivatedPluginManifestDigest:
        raise ModelEmbeddingBindingError(MODEL_EMBED_BINDING_UNAVAILABLE_REASON)
    exact_activation = ActivatedPluginManifestDigest(
        plugin_id=plugin_id,
        manifest_digest=activation.manifest_digest,
        runtime_artifact_revision=activation.runtime_artifact_revision,
    )
    if activation != exact_activation:
        raise ModelEmbeddingBindingError(MODEL_EMBED_BINDING_UNAVAILABLE_REASON)
    return exact_activation


def _exact_source_records(
    *,
    plugin_source_roots: tuple[Path, ...],
    plugin_ids: tuple[str, ...],
) -> dict[str, SourcePluginRecord]:
    discovery = discover_source_plugins(plugin_source_roots)
    records: dict[str, SourcePluginRecord] = {}
    for plugin_id in dict.fromkeys(plugin_ids):
        record = _exact_one(
            candidate for candidate in discovery.records if candidate.manifest.id == plugin_id
        )
        if type(record) is not SourcePluginRecord:
            raise ModelEmbeddingBindingError(MODEL_EMBED_BINDING_UNAVAILABLE_REASON)
        records[plugin_id] = record
    return records


def _exact_contract_reference(
    *,
    catalog: DeclaredCapabilityContractCatalog,
    declaring_plugin_id: str,
    direction: CapabilityContractReferenceDirection,
) -> DeclaredCapabilityContractReference:
    reference = _exact_one(
        candidate
        for candidate in catalog.references()
        if candidate.declaring_plugin_id == declaring_plugin_id
        and candidate.direction is direction
        and candidate.capability_name == MODEL_EMBED_CAPABILITY_NAME
        and candidate.declared_steward_plugin_id == MODEL_EMBED_CONTRACT_STEWARD_PLUGIN_ID
        and candidate.contract_id == MODEL_EMBED_CONTRACT_ID
    )
    if (
        type(reference) is not DeclaredCapabilityContractReference
        or reference.declared_contract_digest != MODEL_EMBED_CONTRACT_DIGEST
        or reference.available_contract_digest != MODEL_EMBED_CONTRACT_DIGEST
        or not reference.reference_resolved
        or reference.failure_codes != ()
    ):
        raise ModelEmbeddingBindingError(MODEL_EMBED_BINDING_UNAVAILABLE_REASON)
    return reference


def _contract_package_integrity_matches(
    package: DeclaredCapabilityContractPackage,
) -> bool:
    try:
        semantic_profile = CapabilityContractSemanticProfile(
            profile_id=package.profile_id,
            media_type=package.media_type,
            document=package.semantic_profile_document,
        )
        request_schema = CapabilityContractSchema(
            schema_id=package.request_schema_id,
            schema_language=package.request_schema_language,
            schema=package.request_schema,
        )
        response_schema = CapabilityContractSchema(
            schema_id=package.response_schema_id,
            schema_language=package.response_schema_language,
            schema=package.response_schema,
        )
        declared_package = CapabilityContractPackage(
            contract_id=package.contract_id,
            capability_name=package.capability_name,
            semantic_profile=semantic_profile,
            request_schema=request_schema,
            response_schema=response_schema,
        )
        return (
            package.semantic_profile_digest
            == capability_semantic_profile_digest(
                steward_plugin_id=package.declared_steward_plugin_id,
                capability_name=package.capability_name,
                profile=semantic_profile,
            )
            and package.request_schema_digest
            == capability_contract_schema_digest(
                steward_plugin_id=package.declared_steward_plugin_id,
                capability_name=package.capability_name,
                schema_role=CapabilityContractSchemaRole.REQUEST,
                schema=request_schema,
            )
            and package.response_schema_digest
            == capability_contract_schema_digest(
                steward_plugin_id=package.declared_steward_plugin_id,
                capability_name=package.capability_name,
                schema_role=CapabilityContractSchemaRole.RESPONSE,
                schema=response_schema,
            )
            and package.contract_digest
            == capability_contract_digest(
                steward_plugin_id=package.declared_steward_plugin_id,
                package=declared_package,
            )
        )
    except AttributeError, TypeError, ValueError:
        return False


def _exact_one(values: Iterable[Any]) -> Any:
    materialized = tuple(values)
    if len(materialized) != 1:
        raise ModelEmbeddingBindingError(MODEL_EMBED_BINDING_UNAVAILABLE_REASON)
    return materialized[0]


def _require_text(field_name: str, value: Any) -> str:
    if not isinstance(value, str) or not value or value != value.strip():
        raise ModelEmbeddingBindingError(MODEL_EMBED_BINDING_UNAVAILABLE_REASON)
    return value


def _require_digest(field_name: str, value: Any) -> str:
    if not isinstance(value, str) or _SHA256_DIGEST_PATTERN.fullmatch(value) is None:
        raise ModelEmbeddingBindingError(MODEL_EMBED_BINDING_UNAVAILABLE_REASON)
    return value
