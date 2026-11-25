from __future__ import annotations

from collections.abc import Iterable
from pathlib import Path

from branespace.app.services.agents.runs.core import (
    AgentRunBindingError,
    prepare_agent_run_surface_binding,
)
from branespace.app.services.extensions.runtime import PluginRuntimeLoadingResult
from branespace.app.services.models.context.provider import compaction_configuration_error
from branespace.app.services.models.provider_options import (
    MODEL_PROVIDER_OPTION_INSPECTION_AVAILABLE,
    MODEL_PROVIDER_OPTION_INSPECTION_REJECTED,
    inspect_model_provider_option,
)
from branespace.kernel.domain.governance.commands import LOCAL_HTTP_COMMAND_ORIGIN
from branespace.kernel.domain.models.model_inference import MODEL_INFER_CAPABILITY_NAME

from .dtos import (
    AGENT_RUN_COMPOSITION_PRESET_AVAILABLE,
    AGENT_RUN_COMPOSITION_PRESET_INDETERMINATE,
    AGENT_RUN_COMPOSITION_PRESET_UNAVAILABLE,
    AgentRunCompositionPresetAvailabilityResult,
    AgentRunCompositionPresetResult,
)

PRESET_DELETED_REASON = "The composition preset is deleted."
RUNTIME_BINDING_UNAVAILABLE_REASON = "The exact agent and model runtime binding is unavailable."
AGENT_PLUGIN_DRIFT_REASON = "The agent provider is owned by a different plugin."
MODEL_PLUGIN_DRIFT_REASON = "The model provider is owned by a different plugin."
MODEL_REJECTED_REASON = "The selected model is unavailable from the exact provider."
MODEL_INSPECTION_INDETERMINATE_REASON = "Current model availability could not be inspected."


def inspect_agent_run_composition_preset_availability(
    preset: AgentRunCompositionPresetResult,
    *,
    home: Path | None,
    plugin_source_roots: Iterable[Path],
    runtime_snapshot: PluginRuntimeLoadingResult,
) -> AgentRunCompositionPresetAvailabilityResult:
    if preset.status != "active":
        return _unavailable(PRESET_DELETED_REASON)
    try:
        binding = prepare_agent_run_surface_binding(
            runtime_snapshot=runtime_snapshot,
            command_origin=LOCAL_HTTP_COMMAND_ORIGIN,
            agent_provider_id=preset.agent_provider_id,
            model_provider_id=preset.model_provider_id,
            model_id=preset.model_id,
        )
    except AgentRunBindingError:
        return _unavailable(RUNTIME_BINDING_UNAVAILABLE_REASON)
    if binding.agent_provider_plugin_id != preset.agent_provider_plugin_id:
        return _unavailable(AGENT_PLUGIN_DRIFT_REASON)
    if binding.model_provider_plugin_id != preset.model_provider_plugin_id:
        return _unavailable(MODEL_PLUGIN_DRIFT_REASON)
    if (reason := compaction_configuration_error(runtime_snapshot, preset)) is not None:
        return _unavailable(reason)

    inspection = inspect_model_provider_option(
        home=home,
        plugin_source_roots=plugin_source_roots,
        runtime_snapshot=runtime_snapshot,
        provider_id=preset.model_provider_id,
        model_id=preset.model_id,
        capability_name=MODEL_INFER_CAPABILITY_NAME,
    )
    if inspection.state == MODEL_PROVIDER_OPTION_INSPECTION_AVAILABLE:
        assert inspection.option is not None
        return AgentRunCompositionPresetAvailabilityResult(
            state=AGENT_RUN_COMPOSITION_PRESET_AVAILABLE,
            reason=None,
            supports_image_input=inspection.option.supports_image_input,
        )
    if inspection.state == MODEL_PROVIDER_OPTION_INSPECTION_REJECTED:
        return _unavailable(MODEL_REJECTED_REASON)
    return AgentRunCompositionPresetAvailabilityResult(
        state=AGENT_RUN_COMPOSITION_PRESET_INDETERMINATE,
        reason=MODEL_INSPECTION_INDETERMINATE_REASON,
    )


def _unavailable(reason: str) -> AgentRunCompositionPresetAvailabilityResult:
    return AgentRunCompositionPresetAvailabilityResult(
        state=AGENT_RUN_COMPOSITION_PRESET_UNAVAILABLE,
        reason=reason,
    )
