"""Private acquisition proof for one sequential Memory generation fence."""

from __future__ import annotations

from dataclasses import dataclass, field
from pathlib import Path

from branespace.app.services.agent_runs.memory_aware.outer_evidence import (
    _exact_activation,
    _exact_provider,
)
from branespace.app.services.agent_runs.memory_aware.outer_evidence_values import (
    _snapshot_activation,
)
from branespace.app.services.agent_runs.sequential.memory_outer_values import (
    _validate_sequential_selection_pair,
)
from branespace.app.services.memory.operation_contracts.active_generation_pin_values import (
    _MemoryObservePrebindingSelection,
    _MemoryRecallPrebindingSelection,
)
from branespace.app.services.memory.operation_contracts.bindings import (
    MemoryRetentionInferenceDependency,
)
from branespace.app.services.plugin_runtime import (
    ActivatedPluginManifestDigest,
    PluginRuntimeLoadingResult,
)
from branespace.data_layer.sqlite.plugins.active_generation_fences import (
    SQLiteMemoryActiveGenerationFenceCustody,
    acquire_memory_active_generation_shared_scope_fence,
)
from branespace.kernel.domain.models.model_inference import (
    MODEL_INFER_CAPABILITY_NAME,
)


@dataclass(frozen=True, slots=True, repr=False)
class _SequentialMemoryGenerationFenceEvidence:
    provider_ids: tuple[str, str]
    activation: ActivatedPluginManifestDigest = field(repr=False, compare=False)
    activation_snapshot: ActivatedPluginManifestDigest
    custody: SQLiteMemoryActiveGenerationFenceCustody = field(
        repr=False,
        compare=False,
    )


def _acquire_sequential_memory_generation_fence(
    *,
    app_home: Path,
    runtime: PluginRuntimeLoadingResult,
    recall_selections: tuple[_MemoryRecallPrebindingSelection, ...],
    observe_selections: tuple[_MemoryObservePrebindingSelection, ...],
    forbidden_provider_plugin_ids: tuple[str, str],
) -> _SequentialMemoryGenerationFenceEvidence:
    """Authenticate one pair, then fence it before either one-read preflight."""

    _validate_sequential_selection_pair(
        recall_selections=recall_selections,
        observe_selections=observe_selections,
    )
    recall_provider = _exact_provider(
        runtime=runtime,
        capability_name="memory.recall",
        provider_id=recall_selections[0].provider_id,
    )
    observe_provider = _exact_provider(
        runtime=runtime,
        capability_name="memory.observe",
        provider_id=observe_selections[0].provider_id,
    )
    provider_plugin_id = recall_provider.provider_plugin_id
    if (
        provider_plugin_id != observe_provider.provider_plugin_id
        or provider_plugin_id in forbidden_provider_plugin_ids
    ):
        raise RuntimeError("sequential Memory provider pair unavailable")
    recall_activation = _exact_activation(
        runtime,
        plugin_id=provider_plugin_id,
        require_artifact=True,
    )
    observe_activation = _exact_activation(
        runtime,
        plugin_id=provider_plugin_id,
        require_artifact=True,
    )
    if recall_activation is not observe_activation:
        raise RuntimeError("sequential Memory activation pair unavailable")
    retention_inference = observe_selections[0].retention_inference
    requires_retention_inference = runtime.active_capabilities.plugin_requires(
        provider_plugin_id,
        MODEL_INFER_CAPABILITY_NAME,
    )
    if (retention_inference is not None) is not requires_retention_inference:
        raise RuntimeError("sequential Memory retention dependency unavailable")
    if retention_inference is not None:
        if type(retention_inference) is not MemoryRetentionInferenceDependency:
            raise RuntimeError("sequential Memory retention dependency unavailable")
        retention_inference.__post_init__()
        if retention_inference.caller_activation is not recall_activation:
            raise RuntimeError("sequential Memory retention dependency unavailable")
    custody = acquire_memory_active_generation_shared_scope_fence(
        app_home=app_home,
        provider_plugin_id=provider_plugin_id,
        memory_scope_id=recall_selections[0].memory_scope.memory_scope_id,
    )
    return _SequentialMemoryGenerationFenceEvidence(
        provider_ids=(recall_provider.provider_id, observe_provider.provider_id),
        activation=recall_activation,
        activation_snapshot=_snapshot_activation(recall_activation),
        custody=custody,
    )


def _revalidate_sequential_memory_generation_evidence(
    *,
    runtime: PluginRuntimeLoadingResult,
    provider_ids: tuple[str, str],
    retained_activation: ActivatedPluginManifestDigest,
    activation_snapshot: ActivatedPluginManifestDigest,
) -> None:
    """Require the exact retained pair and activation object to remain mounted."""

    recall_provider = _exact_provider(
        runtime=runtime,
        capability_name="memory.recall",
        provider_id=provider_ids[0],
    )
    observe_provider = _exact_provider(
        runtime=runtime,
        capability_name="memory.observe",
        provider_id=provider_ids[1],
    )
    if recall_provider.provider_plugin_id != observe_provider.provider_plugin_id:
        raise RuntimeError("sequential Memory provider pair unavailable")
    recall_activation = _exact_activation(
        runtime,
        plugin_id=recall_provider.provider_plugin_id,
        require_artifact=True,
    )
    observe_activation = _exact_activation(
        runtime,
        plugin_id=observe_provider.provider_plugin_id,
        require_artifact=True,
    )
    if (
        recall_activation is not retained_activation
        or observe_activation is not retained_activation
        or _snapshot_activation(retained_activation) != activation_snapshot
    ):
        raise RuntimeError("sequential Memory activation pair unavailable")


__all__: tuple[str, ...] = ()
