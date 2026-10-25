"""Read the selected destination's ordinary authority before routed acceptance."""

from branespace.app.services.agents.runs.core.model_authority import (
    AgentRunModelAuthorityError,
    inspect_agent_run_model_authority,
)
from branespace.kernel.domain.agents.presets.sequential_composition_presets import (
    SEQUENTIAL_AGENT_RUN_COMPOSITION_PRESET_FAMILY_V5,
    SEQUENTIAL_AGENT_RUN_FUNCTION_TOOL_PRESET_FAMILY,
)
from branespace.kernel.domain.agents.runs.agent_run_primitives import (
    AGENT_RUN_SEQUENTIAL_CONVERSATION_CONTEXTUAL_TOOLS_TRUSTED_HOST_EXECUTION_PROFILE,
    AGENT_RUN_SEQUENTIAL_CONVERSATION_TOOLS_TRUSTED_HOST_EXECUTION_PROFILE,
    AGENT_RUN_SINGLE_MOVE_CONVERSATION_HISTORY_CONTEXTUAL_EXECUTION_PROFILE,
    AGENT_RUN_SINGLE_MOVE_CONVERSATION_HISTORY_MODEL_ONLY_EXECUTION_PROFILE,
)
from branespace.kernel.domain.governance.commands import LOCAL_HTTP_COMMAND_ORIGIN


class RoutingTargetAuthorityRequired(RuntimeError):
    """Known refusal before any ordinary destination submission begins."""


class RoutingTargetAuthorityUnavailable(RuntimeError):
    """The destination's current authority could not be inspected."""


def require_routed_destination_authority(
    *, home, plugin_source_roots, mounted_runtime, storage_provider, selected, has_attachments
):
    family = selected.family
    if family == SEQUENTIAL_AGENT_RUN_FUNCTION_TOOL_PRESET_FAMILY:
        # That family's ordinary initial review owns its exact tool admission.
        return
    document = selected.record.document
    extra = {}
    if family == SEQUENTIAL_AGENT_RUN_COMPOSITION_PRESET_FAMILY_V5:
        companion = selected.conversation_companion.document
        profile = (
            AGENT_RUN_SEQUENTIAL_CONVERSATION_CONTEXTUAL_TOOLS_TRUSTED_HOST_EXECUTION_PROFILE
            if has_attachments
            else AGENT_RUN_SEQUENTIAL_CONVERSATION_TOOLS_TRUSTED_HOST_EXECUTION_PROFILE
        )
        extra = {
            "conversation_authority_agent_provider_id": companion.agent_provider_id,
            "expected_conversation_authority_agent_provider_plugin_id": (
                companion.agent_provider_plugin_id
            ),
        }
        for name in (
            "memory_mode",
            "memory_plugin_id",
            "memory_recall_provider_id",
            "memory_observe_provider_id",
            "memory_scope_id",
            "image_generation_provider_id",
            "image_generation_provider_plugin_id",
            "image_generation_model_id",
            "web_search_provider_id",
            "web_search_provider_plugin_id",
            "web_search_model_id",
        ):
            extra[name] = getattr(document, name)
    elif family == "agent.run.composition_preset.model_only.v1":
        profile = (
            AGENT_RUN_SINGLE_MOVE_CONVERSATION_HISTORY_CONTEXTUAL_EXECUTION_PROFILE
            if has_attachments
            else AGENT_RUN_SINGLE_MOVE_CONVERSATION_HISTORY_MODEL_ONLY_EXECUTION_PROFILE
        )
    else:
        raise RoutingTargetAuthorityUnavailable()
    try:
        authority = inspect_agent_run_model_authority(
            home=home,
            plugin_source_roots=plugin_source_roots,
            runtime_snapshot=mounted_runtime,
            storage_provider=storage_provider,
            command_origin=LOCAL_HTTP_COMMAND_ORIGIN,
            agent_provider_id=document.agent_provider_id,
            expected_agent_provider_plugin_id=document.agent_provider_plugin_id,
            model_provider_id=document.model_provider_id,
            expected_model_provider_plugin_id=document.model_provider_plugin_id,
            model_id=document.model_id,
            execution_profile=profile,
            preset_id=selected.record.preset_id,
            expected_preset_revision=selected.record.revision,
            **extra,
        )
    except AgentRunModelAuthorityError as error:
        raise RoutingTargetAuthorityUnavailable() from error
    if not authority.conjunction_active:
        raise RoutingTargetAuthorityRequired()
