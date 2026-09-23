"""Exact target evidence for multimodal children of relevance operations."""

from collections.abc import Mapping
from dataclasses import dataclass, field
from typing import Any

from branespace.app.services.governance.connections.lifecycle.queries import (
    resolve_global_default_connection,
)
from branespace.app.services.models.provider_options import resolve_model_provider_option
from branespace.app.services.models.provider_options.embedding_metadata import (
    supports_image_documents,
)
from branespace.kernel.domain.governance.scoped_permissions import scoped_authority_scope_digest
from branespace.kernel.domain.models.model_embedding import (
    MODEL_EMBED_CAPABILITY_NAME,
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

from .binding_evidence import (
    ModelEmbeddingBindingError,
    ModelEmbeddingBindingResolution,
    _require_digest,
    _require_text,
    _resolve_model_embedding_static_evidence,
)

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
    *, home, plugin_source_roots, runtime_snapshot, caller_plugin_id, provider_id, model_id
):
    """Choose a contract using validated model evidence, never a provider name."""
    from .bindings import resolve_model_embedding_binding

    option = resolve_model_provider_option(
        home=home,
        plugin_source_roots=plugin_source_roots,
        runtime_snapshot=runtime_snapshot,
        provider_id=provider_id,
        model_id=model_id,
    )
    if type(option.vector_space) is ModelEmbeddingVectorSpace:
        return resolve_model_embedding_binding(
            home=home,
            plugin_source_roots=plugin_source_roots,
            runtime_snapshot=runtime_snapshot,
            caller_plugin_id=caller_plugin_id,
            provider_id=provider_id,
            model_id=model_id,
        )
    static = _resolve_model_embedding_static_evidence(
        plugin_source_roots=tuple(plugin_source_roots),
        runtime_snapshot=runtime_snapshot,
        caller_plugin_id=caller_plugin_id,
        provider_id=provider_id,
        profile_scoped=False,
        contract_id=MODEL_EMBED_MULTIMODAL_CONTRACT_ID,
        contract_digest=MODEL_EMBED_MULTIMODAL_CONTRACT_DIGEST,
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
