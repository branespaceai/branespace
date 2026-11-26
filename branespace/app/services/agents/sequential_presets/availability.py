from __future__ import annotations

from collections.abc import Iterable
from pathlib import Path

from branespace.app.services.agents.runs.sequential.inspection.option_values import (
    SequentialRunCompositionOptionsState,
    SequentialRunMemoryScopeCandidate,
)
from branespace.app.services.agents.runs.sequential.inspection.options import (
    query_sequential_run_composition_options,
)
from branespace.app.services.agents.runs.sequential.memory.preparation.child_authority import (
    SequentialMemoryChildAuthorityUnavailable,
    prepare_sequential_memory_child_authority,
)
from branespace.app.services.agents.tools import resolve_agent_tool_provider_option
from branespace.app.services.extensions.runtime import MountedPluginRuntime
from branespace.bootstrap.home.paths import resolve_home
from branespace.kernel.domain.agents.presets.sequential_composition_presets import (
    SEQUENTIAL_AGENT_RUN_COMPOSITION_PRESET_FAMILY_V4,
    SEQUENTIAL_AGENT_RUN_COMPOSITION_PRESET_FAMILY_V5,
)
from branespace.kernel.domain.memory.memory_operations import (
    MEMORY_OBSERVE_CAPABILITY_NAME,
    MEMORY_RECALL_CAPABILITY_NAME,
)
from branespace.kernel.domain.models.model_inference import MODEL_INFER_CAPABILITY_NAME
from branespace.kernel.domain.tools.capabilities.image_generation_v2 import (
    IMAGE_GENERATE_CAPABILITY_NAME,
)
from branespace.kernel.domain.tools.capabilities.web_search import WEB_SEARCH_CAPABILITY_NAME
from branespace.kernel.ports.substrate.secrets import SecretVault

from .dtos import (
    SEQUENTIAL_AGENT_RUN_COMPOSITION_PRESET_AVAILABLE,
    SEQUENTIAL_AGENT_RUN_COMPOSITION_PRESET_INDETERMINATE,
    SEQUENTIAL_AGENT_RUN_COMPOSITION_PRESET_UNAVAILABLE,
    SequentialAgentRunCompositionPresetAnyResult,
    SequentialAgentRunCompositionPresetAvailabilityResult,
)
from .storage import SequentialProfileStorage, select_sequential_profile_storage

PRESET_DELETED_REASON = "The sequential composition preset is deleted."
PRESET_RETAINED_REASON = "The sequential composition preset is retained for inspection only."
OPTIONS_INDETERMINATE_REASON = "Current sequential composition options could not be inspected."
AGENT_PLUGIN_DRIFT_REASON = "The agent provider is owned by a different plugin."
MODEL_PLUGIN_DRIFT_REASON = "The model provider is owned by a different plugin."
MODEL_UNAVAILABLE_REASON = "The selected model is unavailable from the exact provider."
MEMORY_UNAVAILABLE_REASON = "The selected Memory binding is unavailable."
COMPUTER_UNAVAILABLE_REASON = "The selected computer resource is unavailable."
COMPUTER_SELECTION_UPDATE_REQUIRED_REASON = "Computer selection needs updating."
IMAGE_GENERATION_UNAVAILABLE_REASON = "The selected image-generation provider is unavailable."
WEB_SEARCH_UNAVAILABLE_REASON = "The selected web-search provider is unavailable."


def inspect_sequential_agent_run_composition_preset_availability(
    preset: SequentialAgentRunCompositionPresetAnyResult,
    *,
    home: Path | None,
    plugin_source_roots: Iterable[Path],
    mounted_runtime: MountedPluginRuntime,
    vault: SecretVault | None = None,
    storage_context: SequentialProfileStorage | None = None,
) -> SequentialAgentRunCompositionPresetAvailabilityResult:
    if preset.status != "active":
        return _unavailable(PRESET_DELETED_REASON)
    if preset.family == SEQUENTIAL_AGENT_RUN_COMPOSITION_PRESET_FAMILY_V4:
        return _unavailable(COMPUTER_SELECTION_UPDATE_REQUIRED_REASON)
    if preset.family != SEQUENTIAL_AGENT_RUN_COMPOSITION_PRESET_FAMILY_V5:
        return _unavailable(PRESET_RETAINED_REASON)
    try:
        if storage_context is None:
            with select_sequential_profile_storage(home) as context:
                return inspect_sequential_agent_run_composition_preset_availability(
                    preset,
                    home=home,
                    plugin_source_roots=plugin_source_roots,
                    mounted_runtime=mounted_runtime,
                    vault=vault,
                    storage_context=context,
                )
        context = storage_context
        if type(context) is not SequentialProfileStorage:
            raise ValueError("Profile storage context is unavailable.")
    except Exception:
        return _indeterminate()
    if not context._legacy_local_reads_allowed and (
        preset.memory_mode == "bound"
        or getattr(preset, "image_generation_provider_id", None) is not None
        or getattr(preset, "web_search_provider_id", None) is not None
    ):
        return _indeterminate()
    roots = tuple(plugin_source_roots)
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
        storage_context=context,
        plugin_source_roots=roots,
        mounted_runtime=mounted_runtime,
        agent_provider_id=preset.agent_provider_id,
        memory_scope_candidates=candidates,
        exact_model_provider_id=preset.model_provider_id,
        exact_model_id=preset.model_id,
        exact_model_only=True,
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
    model_option = next(
        (
            option
            for option in options.model_options
            if (
                option.model_provider_id == preset.model_provider_id
                and option.model_id == preset.model_id
            )
        ),
        None,
    )
    if model_option is None:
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
        try:
            prepare_sequential_memory_child_authority(
                app_home=resolve_home(home),
                source_roots=roots,
                runtime_snapshot=runtime,
                memory_plugin_id=_required(preset.memory_plugin_id),
                memory_recall_provider_id=_required(preset.memory_recall_provider_id),
                memory_observe_provider_id=_required(preset.memory_observe_provider_id),
                memory_scope_id=_required(preset.memory_scope_id),
            )
        except SequentialMemoryChildAuthorityUnavailable:
            return _unavailable(MEMORY_UNAVAILABLE_REASON)
    matching_computer_options = tuple(
        option
        for option in options.computer_options
        if option.computer_selection_id.value == preset.computer_selection_id
    )
    if not matching_computer_options:
        return _unavailable(COMPUTER_UNAVAILABLE_REASON)
    if len(matching_computer_options) != 1:
        return SequentialAgentRunCompositionPresetAvailabilityResult(
            state=SEQUENTIAL_AGENT_RUN_COMPOSITION_PRESET_INDETERMINATE,
            reason=OPTIONS_INDETERMINATE_REASON,
        )
    if (
        getattr(preset, "image_generation_provider_id", None) is not None
        and resolve_agent_tool_provider_option(
            home=home,
            plugin_source_roots=roots,
            mounted_runtime=mounted_runtime,
            capability_name=IMAGE_GENERATE_CAPABILITY_NAME,
            provider_id=_required(preset.image_generation_provider_id),
            provider_plugin_id=_required(preset.image_generation_provider_plugin_id),
            model_id=_required(preset.image_generation_model_id),
            vault=vault,
        )
        is None
    ):
        return _unavailable(IMAGE_GENERATION_UNAVAILABLE_REASON)
    if (
        getattr(preset, "web_search_provider_id", None) is not None
        and resolve_agent_tool_provider_option(
            home=home,
            plugin_source_roots=roots,
            mounted_runtime=mounted_runtime,
            capability_name=WEB_SEARCH_CAPABILITY_NAME,
            provider_id=_required(preset.web_search_provider_id),
            provider_plugin_id=_required(preset.web_search_provider_plugin_id),
            model_id=_required(preset.web_search_model_id),
            vault=vault,
        )
        is None
    ):
        return _unavailable(WEB_SEARCH_UNAVAILABLE_REASON)
    return SequentialAgentRunCompositionPresetAvailabilityResult(
        state=SEQUENTIAL_AGENT_RUN_COMPOSITION_PRESET_AVAILABLE,
        reason=None,
        supports_image_input=model_option.supports_image_input,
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


def _indeterminate():
    return SequentialAgentRunCompositionPresetAvailabilityResult(
        state=SEQUENTIAL_AGENT_RUN_COMPOSITION_PRESET_INDETERMINATE,
        reason=OPTIONS_INDETERMINATE_REASON,
    )
