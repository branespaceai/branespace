from __future__ import annotations

from collections.abc import Iterable
from pathlib import Path

from branespace.app.services.agent_runs.sequential.composition_option_values import (
    SequentialRunCompositionOptionsState,
    SequentialRunMemoryScopeCandidate,
)
from branespace.app.services.agent_runs.sequential.composition_options import (
    query_sequential_run_composition_options,
)
from branespace.app.services.plugin_runtime import MountedPluginRuntime
from branespace.kernel.domain.memory.memory_operations import (
    MEMORY_OBSERVE_CAPABILITY_NAME,
    MEMORY_RECALL_CAPABILITY_NAME,
)
from branespace.kernel.domain.models.model_inference import MODEL_INFER_CAPABILITY_NAME

from .dtos import (
    SEQUENTIAL_AGENT_RUN_COMPOSITION_PRESET_AVAILABLE,
    SEQUENTIAL_AGENT_RUN_COMPOSITION_PRESET_INDETERMINATE,
    SEQUENTIAL_AGENT_RUN_COMPOSITION_PRESET_UNAVAILABLE,
    SequentialAgentRunCompositionPresetAvailabilityResult,
    SequentialAgentRunCompositionPresetResult,
)

PRESET_DELETED_REASON = "The sequential composition preset is deleted."
OPTIONS_INDETERMINATE_REASON = "Current sequential composition options could not be inspected."
AGENT_PLUGIN_DRIFT_REASON = "The agent provider is owned by a different plugin."
MODEL_PLUGIN_DRIFT_REASON = "The model provider is owned by a different plugin."
MODEL_UNAVAILABLE_REASON = "The selected model is unavailable from the exact provider."
MEMORY_UNAVAILABLE_REASON = "The selected Memory binding is unavailable."
COMPUTER_UNAVAILABLE_REASON = "The selected computer resource is unavailable."


def inspect_sequential_agent_run_composition_preset_availability(
    preset: SequentialAgentRunCompositionPresetResult,
    *,
    home: Path | None,
    plugin_source_roots: Iterable[Path],
    mounted_runtime: MountedPluginRuntime,
) -> SequentialAgentRunCompositionPresetAvailabilityResult:
    if preset.status != "active":
        return _unavailable(PRESET_DELETED_REASON)
    candidates: tuple[SequentialRunMemoryScopeCandidate, ...] = ()
    if preset.memory_mode == "bound":
        try:
            candidates = (
                SequentialRunMemoryScopeCandidate(
                    memory_recall_provider_id=_required(preset.memory_recall_provider_id),
                    memory_observe_provider_id=_required(preset.memory_observe_provider_id),
                    memory_scope_id=_required(preset.memory_scope_id),
                ),
            )
        except ValueError:
            return _unavailable(MEMORY_UNAVAILABLE_REASON)
    result = query_sequential_run_composition_options(
        home=home,
        plugin_source_roots=tuple(plugin_source_roots),
        mounted_runtime=mounted_runtime,
        agent_provider_id=preset.agent_provider_id,
        memory_scope_candidates=candidates,
    )
    if result.state is not SequentialRunCompositionOptionsState.READY:
        return SequentialAgentRunCompositionPresetAvailabilityResult(
            state=SEQUENTIAL_AGENT_RUN_COMPOSITION_PRESET_INDETERMINATE,
            reason=OPTIONS_INDETERMINATE_REASON,
        )
    options = result.options
    if options is None:
        return SequentialAgentRunCompositionPresetAvailabilityResult(
            state=SEQUENTIAL_AGENT_RUN_COMPOSITION_PRESET_INDETERMINATE,
            reason=OPTIONS_INDETERMINATE_REASON,
        )
    runtime = mounted_runtime.loading_result
    if not _provider_owned_by(
        runtime,
        capability_name="agent.run",
        provider_id=preset.agent_provider_id,
        plugin_id=preset.agent_provider_plugin_id,
    ):
        return _unavailable(AGENT_PLUGIN_DRIFT_REASON)
    if not _provider_owned_by(
        runtime,
        capability_name=MODEL_INFER_CAPABILITY_NAME,
        provider_id=preset.model_provider_id,
        plugin_id=preset.model_provider_plugin_id,
    ):
        return _unavailable(MODEL_PLUGIN_DRIFT_REASON)
    if not any(
        option.model_provider_id == preset.model_provider_id and option.model_id == preset.model_id
        for option in options.model_options
    ):
        return _unavailable(MODEL_UNAVAILABLE_REASON)
    if preset.memory_mode == "bound":
        if not any(
            option.memory_plugin_id == preset.memory_plugin_id
            and option.memory_recall_provider_id == preset.memory_recall_provider_id
            and option.memory_observe_provider_id == preset.memory_observe_provider_id
            and option.memory_scope_id == preset.memory_scope_id
            for option in options.memory_bound_options
        ):
            return _unavailable(MEMORY_UNAVAILABLE_REASON)
        if not _provider_owned_by(
            runtime,
            capability_name=MEMORY_RECALL_CAPABILITY_NAME,
            provider_id=_required(preset.memory_recall_provider_id),
            plugin_id=_required(preset.memory_plugin_id),
        ) or not _provider_owned_by(
            runtime,
            capability_name=MEMORY_OBSERVE_CAPABILITY_NAME,
            provider_id=_required(preset.memory_observe_provider_id),
            plugin_id=_required(preset.memory_plugin_id),
        ):
            return _unavailable(MEMORY_UNAVAILABLE_REASON)
    if not any(
        option.resource_reference == preset.computer_resource_reference
        for option in options.computer_options
    ):
        return _unavailable(COMPUTER_UNAVAILABLE_REASON)
    return SequentialAgentRunCompositionPresetAvailabilityResult(
        state=SEQUENTIAL_AGENT_RUN_COMPOSITION_PRESET_AVAILABLE,
        reason=None,
    )


def _provider_owned_by(
    runtime,
    *,
    capability_name: str,
    provider_id: str,
    plugin_id: str,
) -> bool:
    try:
        descriptors = runtime.active_capabilities.descriptors_for(capability_name)
    except Exception:
        return False
    return any(
        descriptor.provider_id == provider_id and descriptor.provider_plugin_id == plugin_id
        for descriptor in descriptors
    )


def _required(value: str | None) -> str:
    if value is None:
        raise ValueError("required sequential preset field is missing.")
    return value


def _unavailable(
    reason: str,
) -> SequentialAgentRunCompositionPresetAvailabilityResult:
    return SequentialAgentRunCompositionPresetAvailabilityResult(
        state=SEQUENTIAL_AGENT_RUN_COMPOSITION_PRESET_UNAVAILABLE,
        reason=reason,
    )
