"""Exact child-model authority derivation for one bound sequential Memory pair."""

from __future__ import annotations

from collections.abc import Mapping
from dataclasses import dataclass
from pathlib import Path
from typing import Any

from branespace.app.services.extensions.runtime import PluginRuntimeLoadingResult
from branespace.app.services.extensions.runtime.mounted.mounted_currentness import (
    _capture_published_runtime_participant,
)
from branespace.app.services.memory.operation_contracts.bindings import (
    MemoryDocumentEmbeddingDependency,
    MemoryRetentionInferenceDependency,
)
from branespace.app.services.memory.operation_contracts.dtos import MemoryScopeProfile
from branespace.app.services.memory.operation_coordination.plans.models import (
    _observe_contract_identity,
    _recall_contract_identity,
)
from branespace.app.services.memory.operation_coordination.plans.retention_dependencies import (
    _exact_activation,
    _memory_model_selector,
    _resolve_memory_retention_dependency_from_settings,
)
from branespace.app.services.memory.operation_coordination.plans.runtime_evidence import (
    _resolve_memory_provider_prebinding_runtime_evidence,
    _source_evidence,
)
from branespace.app.services.models.embedding.bindings import (
    _resolve_profile_scoped_model_embedding_operation_binding,
    resolve_model_embedding_operation_binding,
)
from branespace.kernel.domain.governance.permissions import RiskClass
from branespace.kernel.domain.memory.memory_operations import (
    MEMORY_OBSERVE_CAPABILITY_NAME,
    MEMORY_RECALL_CAPABILITY_NAME,
)
from branespace.kernel.domain.models.model_embedding import MODEL_EMBED_CAPABILITY_NAME
from branespace.kernel.domain.models.model_embedding_authority import (
    ModelEmbeddingAuthorityScope,
)
from branespace.kernel.domain.models.model_inference import MODEL_INFER_CAPABILITY_NAME
from branespace.kernel.domain.models.model_inference_authority import (
    ModelInferenceAuthorityScope,
)


class SequentialMemoryChildAuthorityUnavailable(RuntimeError):
    """Raised when exact bound-Memory child authority cannot be derived."""


@dataclass(frozen=True, slots=True, repr=False)
class PreparedSequentialMemoryChildAuthorityRequirement:
    kind: str
    caller_plugin_id: str
    capability_name: str
    risk_class: RiskClass
    authority_scope_schema_id: str
    authority_scope: Mapping[str, Any]
    authority_scope_digest: str
    provider_id: str
    provider_plugin_id: str
    model_id: str
    provider_class: str
    data_egress_class: str
    connection_type_id: str | None


@dataclass(frozen=True, slots=True, repr=False)
class PreparedSequentialMemoryChildAuthority:
    memory_plugin_id: str
    requirements: tuple[PreparedSequentialMemoryChildAuthorityRequirement, ...]


def prepare_sequential_memory_child_authority(
    *,
    app_home: Path,
    source_roots: tuple[Path, ...],
    runtime_snapshot: PluginRuntimeLoadingResult,
    memory_plugin_id: str,
    memory_recall_provider_id: str,
    memory_observe_provider_id: str,
    memory_scope_id: str,
) -> PreparedSequentialMemoryChildAuthority:
    """Derive exact current child scopes without creating a semantic operation pin."""

    try:
        if type(runtime_snapshot) is not PluginRuntimeLoadingResult:
            raise ValueError
        MemoryScopeProfile(memory_scope_id)
        memory_activation = _exact_activation(runtime_snapshot, memory_plugin_id)
        publication = _capture_published_runtime_participant(
            home=app_home,
            plugin_source_roots=source_roots,
            runtime_snapshot=runtime_snapshot,
            selected_plugin_ids=(memory_plugin_id,),
        )

        def require_memory_current() -> None:
            if publication is not None:
                publication._require_current(
                    runtime_snapshot=runtime_snapshot,
                    home=app_home,
                    plugin_source_roots=source_roots,
                )

        source = _source_evidence(
            home=app_home,
            source_roots=source_roots,
            _source_discovery=None if publication is None else publication._source_discovery(),
        )
        recall = _resolve_memory_provider_prebinding_runtime_evidence(
            runtime_snapshot=runtime_snapshot,
            capability_name=MEMORY_RECALL_CAPABILITY_NAME,
            contract_identity=_recall_contract_identity(),
            provider_id=memory_recall_provider_id,
            source=source,
        )
        observe = _resolve_memory_provider_prebinding_runtime_evidence(
            runtime_snapshot=runtime_snapshot,
            capability_name=MEMORY_OBSERVE_CAPABILITY_NAME,
            contract_identity=_observe_contract_identity(),
            provider_id=memory_observe_provider_id,
            source=source,
        )
        if (
            recall.provider.provider_plugin_id != memory_plugin_id
            or observe.provider.provider_plugin_id != memory_plugin_id
            or recall.provider_activation != memory_activation
            or observe.provider_activation != memory_activation
            or not runtime_snapshot.active_capabilities.plugin_requires(
                memory_plugin_id,
                MODEL_EMBED_CAPABILITY_NAME,
            )
        ):
            raise ValueError

        retention = _resolve_memory_retention_dependency_from_settings(
            home=app_home,
            plugin_source_roots=source_roots,
            runtime_snapshot=runtime_snapshot,
            memory_observe_provider_id=memory_observe_provider_id,
        )
        if retention is None or retention.caller_activation != memory_activation:
            raise ValueError

        embedding_selector = _memory_model_selector(
            home=app_home,
            source_roots=source_roots,
            memory_activation=memory_activation,
            capability_name=MODEL_EMBED_CAPABILITY_NAME,
            runtime_snapshot=runtime_snapshot,
        )
        binding_inputs = dict(
            home=app_home,
            plugin_source_roots=source_roots,
            runtime_snapshot=runtime_snapshot,
            caller_plugin_id=memory_plugin_id,
            provider_id=embedding_selector.provider_id,
            model_id=embedding_selector.model_id,
        )
        if publication is None:
            embedding_binding = resolve_model_embedding_operation_binding(**binding_inputs)
        else:
            embedding_binding, _ = _resolve_profile_scoped_model_embedding_operation_binding(
                **binding_inputs,
                host_revalidate=require_memory_current,
            )
        embedding = MemoryDocumentEmbeddingDependency(embedding_binding)
        requirements = (
            _retention_requirement(retention),
            _embedding_requirement(embedding),
        )
        require_memory_current()
        return PreparedSequentialMemoryChildAuthority(
            memory_plugin_id=memory_plugin_id,
            requirements=requirements,
        )
    except SequentialMemoryChildAuthorityUnavailable:
        raise
    except Exception:
        raise SequentialMemoryChildAuthorityUnavailable(
            "sequential bound-Memory child authority is unavailable."
        ) from None


def _retention_requirement(
    dependency: MemoryRetentionInferenceDependency,
) -> PreparedSequentialMemoryChildAuthorityRequirement:
    scope = ModelInferenceAuthorityScope.from_payload(dependency.authority_scope.payload)
    provider = scope.payload["provider"]
    model = scope.payload["model"]
    return PreparedSequentialMemoryChildAuthorityRequirement(
        kind="memory_retention",
        caller_plugin_id=dependency.caller_activation.plugin_id,
        capability_name=MODEL_INFER_CAPABILITY_NAME,
        risk_class=dependency.provider.risk_class,
        authority_scope_schema_id=scope.schema_id,
        authority_scope=scope.payload,
        authority_scope_digest=scope.digest,
        provider_id=provider["provider_id"],
        provider_plugin_id=provider["provider_plugin_id"],
        model_id=model["model_id"],
        provider_class=provider["provider_class"],
        data_egress_class=scope.payload["data_egress"]["class"],
        connection_type_id=scope.payload["connection"]["connection_type_id"],
    )


def _embedding_requirement(
    dependency: MemoryDocumentEmbeddingDependency,
) -> PreparedSequentialMemoryChildAuthorityRequirement:
    scope = ModelEmbeddingAuthorityScope.from_payload(dependency.authority_scope.payload)
    binding = dependency.binding
    return PreparedSequentialMemoryChildAuthorityRequirement(
        kind="memory_embedding",
        caller_plugin_id=binding.caller_plugin_id,
        capability_name=MODEL_EMBED_CAPABILITY_NAME,
        risk_class=RiskClass(binding.risk_class),
        authority_scope_schema_id=scope.schema_id,
        authority_scope=scope.payload,
        authority_scope_digest=scope.digest,
        provider_id=binding.provider_id,
        provider_plugin_id=binding.provider_plugin_id,
        model_id=binding.model_id,
        provider_class=binding.provider_class,
        data_egress_class=binding.data_egress_class,
        connection_type_id=binding.connection_type_id,
    )


__all__ = (
    "PreparedSequentialMemoryChildAuthority",
    "PreparedSequentialMemoryChildAuthorityRequirement",
    "SequentialMemoryChildAuthorityUnavailable",
    "prepare_sequential_memory_child_authority",
)
