"""Exact target evidence for multimodal children of relevance operations."""

from collections.abc import Mapping
from dataclasses import dataclass, field, replace
from typing import Any

from branespace.app.services.extensions.runtime import (
    ModelEmbeddingProviderAuthorityDescriptor,
    PluginRuntimeLoadingResult,
)
from branespace.app.services.extensions.runtime.facets.model_embedding_artifact_facets import (
    ModelEmbeddingProviderRuntimeArtifactFacet,
)
from branespace.app.services.governance.connections.lifecycle.queries import (
    resolve_global_default_connection,
)
from branespace.app.services.models.provider_options import resolve_model_provider_option
from branespace.app.services.models.provider_options.embedding_metadata import (
    supports_image_documents,
)
from branespace.bootstrap.home.paths import resolve_home
from branespace.kernel.domain.governance.scoped_permissions import scoped_authority_scope_digest
from branespace.kernel.domain.models.model_embedding import (
    MODEL_EMBED_CAPABILITY_NAME,
    MODEL_EMBED_CONTRACT_DIGEST,
    MODEL_EMBED_CONTRACT_ID,
    MODEL_EMBED_CONTRACT_STEWARD_PLUGIN_ID,
    MODEL_EMBED_REQUIRED_RISK_CLASS,
    ModelEmbeddingVectorSpace,
)
from branespace.kernel.domain.models.model_embedding_authority import (
    MODEL_EMBED_MULTIMODAL_PROJECTION_BINDING_SCHEMA_ID,
    ModelMultimodalProjectionAuthorityScope,
)
from branespace.kernel.domain.models.model_embedding_multimodal import (
    MODEL_EMBED_MULTIMODAL_CONTRACT_DIGEST,
    MODEL_EMBED_MULTIMODAL_CONTRACT_ID,
    MODEL_EMBED_MULTIMODAL_VECTOR_SPACE_SCHEMA_ID,
    ModelMultimodalEmbeddingVectorSpace,
)
from branespace.kernel.domain.substrate.json_values import freeze_json_like
from branespace.kernel.services.capabilities.registry import ActiveCapabilityProviderDescriptor

from .binding_evidence import (
    ModelEmbeddingBindingError,
    ModelEmbeddingBindingResolution,
    ModelEmbeddingOperationBindingContext,
    _binding_from_evidence,
    _exact_one,
    _model_embedding_vector_space_from_option,
    _ModelEmbeddingBindingEvidence,
    _require_digest,
    _require_text,
    _resolve_model_embedding_static_evidence,
)
from .provider_artifact_compatibility import resolve_compatible_model_embedding_vector_space

MULTIMODAL_PROJECTION_BINDING_SCHEMA_ID = MODEL_EMBED_MULTIMODAL_PROJECTION_BINDING_SCHEMA_ID


@dataclass(frozen=True, repr=False)
class MultimodalEmbeddingTargetBinding:
    caller_plugin_id: str
    caller_activated_manifest_digest: str
    provider_id: str
    provider_plugin_id: str
    provider_activated_manifest_digest: str
    provider_runtime_artifact_revision: str
    provider_class: str
    data_egress_class: str
    connection_type_id: str | None
    connection_digest: str | None
    model_id: str
    vector_space: ModelMultimodalEmbeddingVectorSpace
    _payload: Mapping[str, Any] = field(init=False, repr=False, compare=False)

    def __post_init__(self):
        for name in (
            "caller_plugin_id",
            "provider_id",
            "provider_plugin_id",
            "model_id",
            "provider_class",
            "data_egress_class",
        ):
            _require_text(name, getattr(self, name))
        for name in (
            "caller_activated_manifest_digest",
            "provider_activated_manifest_digest",
            "provider_runtime_artifact_revision",
        ):
            _require_digest(name, getattr(self, name))
        if (self.connection_type_id is None) != (self.connection_digest is None):
            raise ModelEmbeddingBindingError("multimodal connection evidence unavailable")
        if self.connection_type_id is not None:
            _require_text("connection_type_id", self.connection_type_id)
            _require_digest("connection_digest", self.connection_digest)
        if type(self.vector_space) is not ModelMultimodalEmbeddingVectorSpace:
            raise ModelEmbeddingBindingError("multimodal vector space unavailable")
        space = ModelMultimodalEmbeddingVectorSpace.from_payload(self.vector_space.payload)
        if not supports_image_documents(space) or any(
            space.payload[name] != getattr(self, name)
            for name in ("provider_id", "provider_plugin_id", "model_id")
        ):
            raise ModelEmbeddingBindingError("multimodal retrieval alignment unavailable")
        object.__setattr__(self, "vector_space", space)
        object.__setattr__(
            self,
            "_payload",
            freeze_json_like(
                {
                    "schema_id": self.schema_id,
                    "schema_version": 1,
                    "caller": {
                        "plugin_id": self.caller_plugin_id,
                        "activated_manifest_digest": self.caller_activated_manifest_digest,
                    },
                    "provider": {
                        "provider_id": self.provider_id,
                        "provider_plugin_id": self.provider_plugin_id,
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
                        "schema_id": MODEL_EMBED_MULTIMODAL_VECTOR_SPACE_SCHEMA_ID,
                        "digest": space.digest,
                    },
                    "connection_digest": self.connection_digest,
                }
            ),
        )
        ModelMultimodalProjectionAuthorityScope.from_binding_payload(self.payload)

    schema_id = MULTIMODAL_PROJECTION_BINDING_SCHEMA_ID
    schema_version = 1
    capability_name = MODEL_EMBED_CAPABILITY_NAME
    risk_class = MODEL_EMBED_REQUIRED_RISK_CLASS.value
    contract_steward_plugin_id = MODEL_EMBED_CONTRACT_STEWARD_PLUGIN_ID
    contract_id = MODEL_EMBED_MULTIMODAL_CONTRACT_ID
    contract_digest = MODEL_EMBED_MULTIMODAL_CONTRACT_DIGEST

    @property
    def payload(self):
        return self._payload

    @property
    def digest(self):
        return scoped_authority_scope_digest(self.payload)

    @property
    def vector_space_digest(self):
        return self.vector_space.digest


def resolve_projection_embedding_binding(
    *,
    home,
    plugin_source_roots,
    runtime_snapshot,
    caller_plugin_id,
    provider_id,
    model_id,
    _mounted_runtime=None,
    storage_provider=None,
    _before_current_read=None,
    _after_current_read=None,
):
    """Choose a contract using validated model evidence, never a provider name."""
    plugin_source_roots = tuple(plugin_source_roots)
    option = resolve_model_provider_option(
        home=home,
        plugin_source_roots=plugin_source_roots,
        runtime_snapshot=runtime_snapshot,
        provider_id=provider_id,
        model_id=model_id,
        _mounted_runtime=_mounted_runtime,
        storage_provider=storage_provider,
        **({} if _before_current_read is None else {"_before_current_read": _before_current_read}),
        **({} if _after_current_read is None else {"_after_current_read": _after_current_read}),
    )
    if type(option.vector_space) is ModelEmbeddingVectorSpace:
        contract_id, contract_digest = MODEL_EMBED_CONTRACT_ID, MODEL_EMBED_CONTRACT_DIGEST
    else:
        contract_id, contract_digest = (
            MODEL_EMBED_MULTIMODAL_CONTRACT_ID,
            MODEL_EMBED_MULTIMODAL_CONTRACT_DIGEST,
        )
    # Keep static caller/contract evidence on this runtime's loaded metadata,
    # including legal declarative callers with no executable entrypoint. The
    # existing option and execution owners retain their currentness checks.
    published_sources = runtime_snapshot._published_source_discovery
    static = _resolve_model_embedding_static_evidence(
        plugin_source_roots=plugin_source_roots,
        runtime_snapshot=runtime_snapshot,
        caller_plugin_id=caller_plugin_id,
        provider_id=provider_id,
        profile_scoped=False,
        contract_id=contract_id,
        contract_digest=contract_digest,
        _source_records=None if published_sources is None else published_sources.records,
    )
    if type(option.vector_space) is ModelEmbeddingVectorSpace:
        # The already validated option selected this contract. Resolving it
        # again repeats provider metadata I/O and can select a different view.
        vector_space = _model_embedding_vector_space_from_option(
            option=option, model_id=model_id, static=static
        )
        binding = _binding_from_evidence(
            caller_plugin_id=caller_plugin_id,
            model_id=model_id,
            evidence=_ModelEmbeddingBindingEvidence(
                provider_descriptor=static.provider_descriptor,
                authority=static.authority,
                caller_activation=static.caller_activation,
                provider_activation=static.provider_activation,
                package=static.package,
                caller_reference=static.caller_reference,
                provider_reference=static.provider_reference,
                sidecar=static.sidecar,
                vector_space=vector_space,
            ),
        )
        return ModelEmbeddingBindingResolution(
            static.provider_descriptor, static.authority, binding, binding.vector_space
        )
    authority = static.authority_snapshot
    if (
        option.provider_plugin_id != static.provider_descriptor.provider_plugin_id
        or option.provider_artifact_digest
        != static.provider_artifact_facet.provider_artifact_digest
        or option.provider_class != authority.provider_class
        or option.data_egress_class != authority.data_egress_class
        or option.connection_type_id != authority.connection_type_id
    ):
        raise ModelEmbeddingBindingError("multimodal model evidence changed")
    connection_digest = None
    if authority.connection_type_id is not None:
        resolved = resolve_global_default_connection(
            home=home,
            plugin_source_roots=plugin_source_roots,
            connection_type_id=authority.connection_type_id,
            storage_provider=storage_provider,
        )
        connection = resolved.connection
        if not resolved.available or connection is None:
            raise ModelEmbeddingBindingError("multimodal connection unavailable")
        # No secret values or references enter authority/evidence. Identity,
        # revision and non-secret settings seal the exact egress destination.
        connection_digest = scoped_authority_scope_digest(
            {
                "connection_id": connection.connection_id,
                "connection_type_digest": connection.connection_type_digest,
                "updated_at": connection.updated_at,
                "settings": connection.settings,
            }
        )
    binding = MultimodalEmbeddingTargetBinding(
        caller_plugin_id=caller_plugin_id,
        caller_activated_manifest_digest=static.caller_activation.manifest_digest,
        provider_id=provider_id,
        provider_plugin_id=option.provider_plugin_id,
        provider_activated_manifest_digest=static.provider_activation.manifest_digest,
        provider_runtime_artifact_revision=static.provider_activation.runtime_artifact_revision,
        provider_class=authority.provider_class,
        data_egress_class=authority.data_egress_class,
        connection_type_id=authority.connection_type_id,
        connection_digest=connection_digest,
        model_id=model_id,
        vector_space=option.vector_space,
    )
    return ModelEmbeddingBindingResolution(
        static.provider_descriptor, static.authority, binding, binding.vector_space
    )


def _resolve_compatible_projection_embedding_binding(
    *,
    home,
    runtime_snapshot: PluginRuntimeLoadingResult,
    resolution: ModelEmbeddingBindingResolution,
    expected_vector_space_digest: str,
    _history_reader=None,
) -> ModelEmbeddingBindingResolution:
    """Prove historical coordinates from fresh metadata, without resolving it again.

    This preserves current executable and egress evidence. It grants no model,
    source, generation or projection authority; each receiving owner keeps its
    currentness and permission checks.
    """
    try:
        if (
            type(runtime_snapshot) is not PluginRuntimeLoadingResult
            or type(resolution) is not ModelEmbeddingBindingResolution
            or type(resolution.provider_descriptor) is not ActiveCapabilityProviderDescriptor
            or type(resolution.authority) is not ModelEmbeddingProviderAuthorityDescriptor
            or type(resolution.binding)
            not in (ModelEmbeddingOperationBindingContext, MultimodalEmbeddingTargetBinding)
        ):
            raise ValueError
        binding = resolution.binding
        if (
            resolution.vector_space != binding.vector_space
            or any(
                getattr(resolution.provider_descriptor, name) != getattr(binding, name)
                for name in ("provider_id", "provider_plugin_id", "capability_name")
            )
            or any(
                getattr(resolution.authority, name) != getattr(binding, name)
                for name in (
                    "provider_id",
                    "provider_plugin_id",
                    "provider_class",
                    "data_egress_class",
                    "connection_type_id",
                )
            )
        ):
            raise ValueError
        facet = _exact_one(
            candidate
            for candidate in runtime_snapshot.model_embedding_runtime_artifact_facets
            if type(candidate) is ModelEmbeddingProviderRuntimeArtifactFacet
            and candidate.provider_id == binding.provider_id
            and candidate.provider_plugin_id == binding.provider_plugin_id
            and candidate.capability_name == MODEL_EMBED_CAPABILITY_NAME
        )
        if (
            facet.activated_manifest_digest != binding.provider_activated_manifest_digest
            or facet.runtime_artifact_revision != binding.provider_runtime_artifact_revision
        ):
            raise ValueError
        vector = resolve_compatible_model_embedding_vector_space(
            app_home=resolve_home(home),
            runtime_snapshot=runtime_snapshot,
            current_vector_space=binding.vector_space,
            artifact_facet=facet,
            expected_vector_space_digest=expected_vector_space_digest,
            _history_reader=_history_reader,
        )
        compatible = replace(binding, vector_space=vector)
        return replace(resolution, binding=compatible, vector_space=compatible.vector_space)
    except AttributeError, OSError, RuntimeError, TypeError, ValueError:
        raise ModelEmbeddingBindingError("projection embedding compatibility unavailable") from None
